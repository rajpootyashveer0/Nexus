"""Business logic for organizations, quotas, workspaces, pages, and shares."""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.tenancy import (
    Organization,
    OrganizationMembership,
    OrgRole,
    Page,
    PageComment,
    PageShare,
    PageVersion,
    ShareRole,
    TenantQuota,
    User,
    Workspace,
    WorkspaceMembership,
    WorkspaceRole,
)
from app.permissions.checker import (
    ROLE_RANK,
    build_page_acl_tags,
    check_page_quota,
    check_workspace_quota,
    get_page_effective_role,
    require_org_role,
    require_page_role,
    require_workspace_role,
)
from app.schemas.tenancy import (
    MarkdownExportResponse,
    MarkdownImportRequest,
    OrganizationCreate,
    OrganizationMemberAdd,
    OrganizationMemberResponse,
    OrganizationResponse,
    PageCommentCreate,
    PageCommentResponse,
    PageCommentUpdate,
    PageCreate,
    PageResponse,
    PageShareCreate,
    PageShareResponse,
    PageSnapshotUpdate,
    PageUpdate,
    PageVersionCreate,
    PageVersionResponse,
    TenantQuotaUpdate,
    WorkspaceCreate,
    WorkspaceMemberAdd,
    WorkspaceMemberResponse,
    WorkspaceResponse,
)
from app.services.events import event_bus

MENTION_PATTERN = re.compile(r"@([A-Za-z0-9._%+-]+(?:@[A-Za-z0-9.-]+)?)")


async def list_user_organizations(db: AsyncSession, user: User) -> list[OrganizationResponse]:
    """Return organizations the user belongs to along with their role."""
    stmt = (
        select(Organization, OrganizationMembership.role)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(OrganizationMembership.user_id == user.id)
        .order_by(Organization.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        OrganizationResponse(
            id=org.id,
            name=org.name,
            slug=org.slug,
            role=role,
            created_at=org.created_at,
        )
        for org, role in rows
    ]


async def create_organization(
    db: AsyncSession, user: User, payload: OrganizationCreate, settings: Settings
) -> OrganizationResponse:
    """Create an organization, default tenant quotas, and owner membership for caller."""
    org = Organization(name=payload.name, slug=payload.slug)
    db.add(org)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Organization slug already exists",
        ) from exc

    membership = OrganizationMembership(
        organization_id=org.id, user_id=user.id, role=OrgRole.OWNER
    )
    quota = TenantQuota(
        organization_id=org.id,
        max_workspaces=settings.default_max_workspaces,
        max_pages=settings.default_max_pages,
        max_requests_per_minute=settings.default_max_requests_per_minute,
    )
    db.add_all([membership, quota])
    await db.commit()
    await db.refresh(org)

    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        role=OrgRole.OWNER,
        created_at=org.created_at,
    )


async def add_organization_member(
    db: AsyncSession,
    organization_id: uuid.UUID,
    caller: User,
    payload: OrganizationMemberAdd,
) -> OrganizationMemberResponse:
    """Add or update an existing user's membership in an organization."""
    await require_org_role(db, organization_id, caller.id, OrgRole.ADMIN)

    target_user = await db.scalar(select(User).where(User.email == str(payload.email)))
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    existing = await db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == target_user.id,
        )
    )
    if existing is None:
        existing = OrganizationMembership(
            organization_id=organization_id,
            user_id=target_user.id,
            role=payload.role,
        )
        db.add(existing)
    else:
        existing.role = payload.role

    await db.commit()
    await db.refresh(existing)
    return OrganizationMemberResponse(
        user_id=target_user.id,
        email=target_user.email,
        display_name=target_user.display_name,
        role=existing.role,
        created_at=existing.created_at,
    )


async def get_organization_quota(
    db: AsyncSession, organization_id: uuid.UUID, caller: User
) -> TenantQuota:
    """Return quota record for an organization."""
    await require_org_role(db, organization_id, caller.id, OrgRole.MEMBER)
    quota = await db.scalar(
        select(TenantQuota).where(TenantQuota.organization_id == organization_id)
    )
    if quota is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quota not found")
    return quota


async def update_organization_quota(
    db: AsyncSession,
    organization_id: uuid.UUID,
    caller: User,
    payload: TenantQuotaUpdate,
) -> TenantQuota:
    """Update quota limits for an organization (owner only)."""
    await require_org_role(db, organization_id, caller.id, OrgRole.OWNER)
    quota = await db.scalar(
        select(TenantQuota).where(TenantQuota.organization_id == organization_id)
    )
    if quota is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quota not found")

    if payload.max_workspaces is not None:
        quota.max_workspaces = payload.max_workspaces
    if payload.max_pages is not None:
        quota.max_pages = payload.max_pages
    if payload.max_requests_per_minute is not None:
        quota.max_requests_per_minute = payload.max_requests_per_minute

    await db.commit()
    await db.refresh(quota)
    return quota


async def list_workspaces(
    db: AsyncSession, organization_id: uuid.UUID, caller: User
) -> list[WorkspaceResponse]:
    """List workspaces in an organization that the caller is a member of."""
    await require_org_role(db, organization_id, caller.id, OrgRole.MEMBER)
    stmt = (
        select(Workspace, WorkspaceMembership.role)
        .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
        .where(
            Workspace.organization_id == organization_id,
            WorkspaceMembership.user_id == caller.id,
        )
        .order_by(Workspace.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        WorkspaceResponse(
            id=ws.id,
            organization_id=ws.organization_id,
            name=ws.name,
            slug=ws.slug,
            description=ws.description,
            role=role,
            created_at=ws.created_at,
            updated_at=ws.updated_at,
        )
        for ws, role in rows
    ]


async def create_workspace(
    db: AsyncSession,
    organization_id: uuid.UUID,
    caller: User,
    payload: WorkspaceCreate,
) -> WorkspaceResponse:
    """Create a workspace inside an organization and assign caller as owner."""
    await require_org_role(db, organization_id, caller.id, OrgRole.MEMBER)
    await check_workspace_quota(db, organization_id)

    workspace = Workspace(
        organization_id=organization_id,
        name=payload.name,
        slug=payload.slug,
        description=payload.description,
        created_by_id=caller.id,
    )
    db.add(workspace)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace slug already exists in this organization",
        ) from exc

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=caller.id,
        role=WorkspaceRole.OWNER,
    )
    db.add(membership)
    await db.commit()
    await db.refresh(workspace)

    return WorkspaceResponse(
        id=workspace.id,
        organization_id=workspace.organization_id,
        name=workspace.name,
        slug=workspace.slug,
        description=workspace.description,
        role=WorkspaceRole.OWNER,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


async def add_workspace_member(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    caller: User,
    payload: WorkspaceMemberAdd,
) -> WorkspaceMemberResponse:
    """Add or update a user's workspace RBAC role (workspace owner only)."""
    workspace, _ = await require_workspace_role(db, workspace_id, caller.id, WorkspaceRole.OWNER)

    target_user = await db.scalar(select(User).where(User.email == str(payload.email)))
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Ensure user belongs to the parent organization (tenant boundary)
    org_membership = await db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == workspace.organization_id,
            OrganizationMembership.user_id == target_user.id,
        )
    )
    if org_membership is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User must be an organization member before joining a workspace",
        )

    existing = await db.scalar(
        select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == target_user.id,
        )
    )
    if existing is None:
        existing = WorkspaceMembership(
            workspace_id=workspace_id,
            user_id=target_user.id,
            role=payload.role,
        )
        db.add(existing)
    else:
        existing.role = payload.role

    await db.commit()
    await db.refresh(existing)
    return WorkspaceMemberResponse(
        user_id=target_user.id,
        email=target_user.email,
        display_name=target_user.display_name,
        role=existing.role,
        created_at=existing.created_at,
    )


async def list_workspace_members(
    db: AsyncSession, workspace_id: uuid.UUID, caller: User
) -> list[WorkspaceMemberResponse]:
    """List workspace members and roles (any workspace member)."""
    await require_workspace_role(db, workspace_id, caller.id, WorkspaceRole.VIEWER)
    stmt = (
        select(WorkspaceMembership, User)
        .join(User, User.id == WorkspaceMembership.user_id)
        .where(WorkspaceMembership.workspace_id == workspace_id)
        .order_by(WorkspaceMembership.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        WorkspaceMemberResponse(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=membership.role,
            created_at=membership.created_at,
        )
        for membership, user in rows
    ]


async def _to_page_response(
    db: AsyncSession, page: Page, effective_role: WorkspaceRole
) -> PageResponse:
    share_user_ids = list(
        (await db.scalars(select(PageShare.user_id).where(PageShare.page_id == page.id))).all()
    )
    yjs_b64 = (
        base64.b64encode(page.yjs_state).decode("ascii")
        if page.yjs_state is not None
        else None
    )
    return PageResponse(
        id=page.id,
        workspace_id=page.workspace_id,
        parent_id=page.parent_id,
        title=page.title,
        content_json=page.content_json,
        content_text=page.content_text,
        version=page.version,
        doc_epoch=page.doc_epoch,
        yjs_state_b64=yjs_b64,
        is_archived=page.is_archived,
        effective_role=effective_role,
        acl_tags=build_page_acl_tags(page.workspace_id, share_user_ids),
        created_at=page.created_at,
        updated_at=page.updated_at,
    )


async def _next_version_number(db: AsyncSession, page_id: uuid.UUID) -> int:
    current_max = await db.scalar(
        select(func.max(PageVersion.version_number)).where(PageVersion.page_id == page_id)
    )
    return int(current_max or 0) + 1


def _extract_mentions(body: str, explicit_mentions: list[str]) -> list[str]:
    found = set(MENTION_PATTERN.findall(body))
    for item in explicit_mentions:
        cleaned = item.strip().lstrip("@")
        if cleaned:
            found.add(cleaned)
    return sorted(found)


async def list_workspace_pages(
    db: AsyncSession, workspace_id: uuid.UUID, caller: User
) -> list[PageResponse]:
    """List non-archived pages in a workspace."""
    _, role = await require_workspace_role(db, workspace_id, caller.id, WorkspaceRole.VIEWER)
    pages = (
        await db.scalars(
            select(Page)
            .where(Page.workspace_id == workspace_id, Page.is_archived.is_(False))
            .order_by(Page.created_at.asc())
        )
    ).all()
    return [await _to_page_response(db, page, role) for page in pages]


async def create_page(
    db: AsyncSession, workspace_id: uuid.UUID, caller: User, payload: PageCreate
) -> PageResponse:
    """Create a page inside a workspace (editor or owner only)."""
    workspace, role = await require_workspace_role(
        db, workspace_id, caller.id, WorkspaceRole.EDITOR
    )
    await check_page_quota(db, workspace)

    if payload.parent_id is not None:
        parent = await db.get(Page, payload.parent_id)
        if parent is None or parent.workspace_id != workspace_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Parent page must belong to the same workspace",
            )

    page = Page(
        workspace_id=workspace_id,
        parent_id=payload.parent_id,
        title=payload.title,
        content_json=payload.content_json,
        content_text=payload.content_text,
        created_by_id=caller.id,
        updated_by_id=caller.id,
    )
    db.add(page)
    await db.flush()
    db.add(
        PageVersion(
            page_id=page.id,
            version_number=1,
            title=page.title,
            yjs_state=None,
            content_json=page.content_json,
            content_text=page.content_text,
            snapshot_reason="initial",
            created_by_id=caller.id,
        )
    )
    await db.commit()
    await db.refresh(page)
    resp = await _to_page_response(db, page, role)
    await event_bus.emit_page_updated(
        organization_id=workspace.organization_id,
        workspace_id=page.workspace_id,
        page_id=page.id,
        title=page.title,
        content_text=page.content_text,
        version=page.version,
        is_archived=page.is_archived,
        acl_tags=resp.acl_tags,
        actor_id=caller.id,
    )
    return resp


async def get_page(db: AsyncSession, page_id: uuid.UUID, caller: User) -> PageResponse:
    """Fetch a single page if caller has viewer+ access via workspace or explicit share."""
    page, role = await require_page_role(db, page_id, caller.id, WorkspaceRole.VIEWER)
    return await _to_page_response(db, page, role)


async def update_page(
    db: AsyncSession, page_id: uuid.UUID, caller: User, payload: PageUpdate
) -> PageResponse:
    """Update a page if caller has editor+ access."""
    page, role = await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)

    if payload.expected_version is not None and page.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Version conflict: expected {payload.expected_version}, got {page.version}",
        )

    if payload.parent_id is not None:
        if payload.parent_id == page.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Page cannot be its own parent",
            )
        parent = await db.get(Page, payload.parent_id)
        if parent is None or parent.workspace_id != page.workspace_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Parent page must belong to the same workspace",
            )
        page.parent_id = payload.parent_id

    if payload.title is not None:
        page.title = payload.title
    if payload.content_json is not None:
        page.content_json = payload.content_json
    if payload.content_text is not None:
        page.content_text = payload.content_text
    if payload.is_archived is not None:
        page.is_archived = payload.is_archived

    page.version += 1
    page.updated_by_id = caller.id
    await db.commit()
    await db.refresh(page)
    resp = await _to_page_response(db, page, role)
    workspace = await db.get(Workspace, page.workspace_id)
    assert workspace is not None
    await event_bus.emit_page_updated(
        organization_id=workspace.organization_id,
        workspace_id=page.workspace_id,
        page_id=page.id,
        title=page.title,
        content_text=page.content_text,
        version=page.version,
        is_archived=page.is_archived,
        acl_tags=resp.acl_tags,
        actor_id=caller.id,
    )
    return resp


async def share_page(
    db: AsyncSession, page_id: uuid.UUID, caller: User, payload: PageShareCreate
) -> PageShareResponse:
    """Grant or update explicit page-level access (workspace owner only)."""
    page, _ = await require_page_role(db, page_id, caller.id, WorkspaceRole.OWNER)

    target_user = await db.scalar(select(User).where(User.email == str(payload.email)))
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    workspace = await db.get(Workspace, page.workspace_id)
    assert workspace is not None
    org_membership = await db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == workspace.organization_id,
            OrganizationMembership.user_id == target_user.id,
        )
    )
    if org_membership is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot share page outside the organization tenant boundary",
        )

    share = await db.scalar(
        select(PageShare).where(PageShare.page_id == page_id, PageShare.user_id == target_user.id)
    )
    if share is None:
        share = PageShare(
            page_id=page_id,
            user_id=target_user.id,
            role=ShareRole(payload.role.value),
            granted_by_id=caller.id,
        )
        db.add(share)
    else:
        share.role = ShareRole(payload.role.value)

    await db.commit()
    await db.refresh(share)
    share_user_ids = list(
        (await db.scalars(select(PageShare.user_id).where(PageShare.page_id == page.id))).all()
    )
    await event_bus.emit_page_shared(
        organization_id=workspace.organization_id,
        workspace_id=page.workspace_id,
        page_id=page.id,
        shared_with_user_id=target_user.id,
        share_role=share.role.value,
        acl_tags=build_page_acl_tags(page.workspace_id, share_user_ids),
        actor_id=caller.id,
    )
    return PageShareResponse(
        id=share.id,
        page_id=share.page_id,
        user_id=share.user_id,
        email=target_user.email,
        role=share.role,
        created_at=share.created_at,
    )


async def list_shared_pages_for_user(db: AsyncSession, caller: User) -> list[PageResponse]:
    """List pages explicitly shared with the caller."""
    stmt = (
        select(Page, PageShare.role)
        .join(PageShare, PageShare.page_id == Page.id)
        .where(PageShare.user_id == caller.id, Page.is_archived.is_(False))
        .order_by(Page.updated_at.desc())
    )
    rows = (await db.execute(stmt)).all()
    results: list[PageResponse] = []
    for page, _ in rows:
        role = await get_page_effective_role(db, page, caller.id)
        assert role is not None
        results.append(await _to_page_response(db, page, role))
    return results


async def save_page_snapshot(
    db: AsyncSession, page_id: uuid.UUID, caller: User, payload: PageSnapshotUpdate
) -> PageResponse:
    """Persist compacted Yjs CRDT state and optionally record a page version."""
    page, role = await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)

    if payload.expected_doc_epoch is not None and page.doc_epoch != payload.expected_doc_epoch:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Document epoch mismatch: expected {payload.expected_doc_epoch}, "
                f"got {page.doc_epoch}"
            ),
        )

    try:
        raw_state = base64.b64decode(payload.yjs_state_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid base64 yjs_state_b64",
        ) from exc

    page.yjs_state = raw_state
    if payload.content_json is not None:
        page.content_json = payload.content_json
    if payload.content_text is not None:
        page.content_text = payload.content_text
    page.version += 1
    page.updated_by_id = caller.id

    if payload.create_version:
        next_num = await _next_version_number(db, page.id)
        db.add(
            PageVersion(
                page_id=page.id,
                version_number=next_num,
                title=page.title,
                yjs_state=raw_state,
                content_json=page.content_json,
                content_text=page.content_text,
                snapshot_reason=payload.snapshot_reason,
                created_by_id=caller.id,
            )
        )

    await db.commit()
    await db.refresh(page)
    resp = await _to_page_response(db, page, role)
    workspace = await db.get(Workspace, page.workspace_id)
    assert workspace is not None
    await event_bus.emit_page_updated(
        organization_id=workspace.organization_id,
        workspace_id=page.workspace_id,
        page_id=page.id,
        title=page.title,
        content_text=page.content_text,
        version=page.version,
        is_archived=page.is_archived,
        acl_tags=resp.acl_tags,
        actor_id=caller.id,
    )
    return resp


async def list_page_versions(
    db: AsyncSession, page_id: uuid.UUID, caller: User
) -> list[PageVersionResponse]:
    """List immutable version snapshots for a page (newest first)."""
    await require_page_role(db, page_id, caller.id, WorkspaceRole.VIEWER)
    stmt = (
        select(PageVersion, User.email)
        .join(User, User.id == PageVersion.created_by_id)
        .where(PageVersion.page_id == page_id)
        .order_by(PageVersion.version_number.desc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        PageVersionResponse(
            id=ver.id,
            page_id=ver.page_id,
            version_number=ver.version_number,
            title=ver.title,
            content_json=ver.content_json,
            content_text=ver.content_text,
            has_yjs_state=ver.yjs_state is not None,
            snapshot_reason=ver.snapshot_reason,
            created_by_id=ver.created_by_id,
            created_by_email=email,
            created_at=ver.created_at,
        )
        for ver, email in rows
    ]


async def create_page_version(
    db: AsyncSession, page_id: uuid.UUID, caller: User, payload: PageVersionCreate
) -> PageVersionResponse:
    """Create a manual checkpoint version from the current page state."""
    page, _ = await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)
    next_num = await _next_version_number(db, page.id)
    ver = PageVersion(
        page_id=page.id,
        version_number=next_num,
        title=page.title,
        yjs_state=page.yjs_state,
        content_json=page.content_json,
        content_text=page.content_text,
        snapshot_reason=payload.snapshot_reason,
        created_by_id=caller.id,
    )
    db.add(ver)
    await db.commit()
    await db.refresh(ver)
    return PageVersionResponse(
        id=ver.id,
        page_id=ver.page_id,
        version_number=ver.version_number,
        title=ver.title,
        content_json=ver.content_json,
        content_text=ver.content_text,
        has_yjs_state=ver.yjs_state is not None,
        snapshot_reason=ver.snapshot_reason,
        created_by_id=ver.created_by_id,
        created_by_email=caller.email,
        created_at=ver.created_at,
    )


async def restore_page_version(
    db: AsyncSession, page_id: uuid.UUID, version_id: uuid.UUID, caller: User
) -> PageResponse:
    """Restore a historical page version, bumping version and doc_epoch."""
    page, role = await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)
    ver = await db.scalar(
        select(PageVersion).where(
            PageVersion.id == version_id, PageVersion.page_id == page_id
        )
    )
    if ver is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Page version not found"
        )

    page.title = ver.title
    page.content_json = ver.content_json
    page.content_text = ver.content_text
    page.yjs_state = ver.yjs_state
    page.version += 1
    page.doc_epoch += 1
    page.updated_by_id = caller.id

    next_num = await _next_version_number(db, page.id)
    db.add(
        PageVersion(
            page_id=page.id,
            version_number=next_num,
            title=page.title,
            yjs_state=page.yjs_state,
            content_json=page.content_json,
            content_text=page.content_text,
            snapshot_reason=f"restore:v{ver.version_number}",
            created_by_id=caller.id,
        )
    )
    await db.commit()
    await db.refresh(page)
    resp = await _to_page_response(db, page, role)
    workspace = await db.get(Workspace, page.workspace_id)
    assert workspace is not None
    await event_bus.emit_page_updated(
        organization_id=workspace.organization_id,
        workspace_id=page.workspace_id,
        page_id=page.id,
        title=page.title,
        content_text=page.content_text,
        version=page.version,
        is_archived=page.is_archived,
        acl_tags=resp.acl_tags,
        actor_id=caller.id,
    )
    return resp


async def list_page_comments(
    db: AsyncSession, page_id: uuid.UUID, caller: User
) -> list[PageCommentResponse]:
    """List comments and threads on a page (viewer+ access)."""
    await require_page_role(db, page_id, caller.id, WorkspaceRole.VIEWER)
    stmt = (
        select(PageComment, User)
        .join(User, User.id == PageComment.author_id)
        .where(PageComment.page_id == page_id)
        .order_by(PageComment.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        PageCommentResponse(
            id=comment.id,
            page_id=comment.page_id,
            parent_comment_id=comment.parent_comment_id,
            author_id=comment.author_id,
            author_email=author.email,
            author_name=author.display_name,
            body=comment.body,
            anchor_json=comment.anchor_json,
            mentions=comment.mentions,
            is_resolved=comment.is_resolved,
            resolved_by_id=comment.resolved_by_id,
            resolved_at=comment.resolved_at,
            created_at=comment.created_at,
            updated_at=comment.updated_at,
        )
        for comment, author in rows
    ]


async def create_page_comment(
    db: AsyncSession, page_id: uuid.UUID, caller: User, payload: PageCommentCreate
) -> PageCommentResponse:
    """Create a comment or reply on a page (editor+ access)."""
    await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)

    if payload.parent_comment_id is not None:
        parent = await db.scalar(
            select(PageComment).where(
                PageComment.id == payload.parent_comment_id,
                PageComment.page_id == page_id,
            )
        )
        if parent is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Parent comment must belong to the same page",
            )

    mentions = _extract_mentions(payload.body, payload.mentions)
    comment = PageComment(
        page_id=page_id,
        parent_comment_id=payload.parent_comment_id,
        author_id=caller.id,
        body=payload.body,
        anchor_json=payload.anchor_json,
        mentions=mentions,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return PageCommentResponse(
        id=comment.id,
        page_id=comment.page_id,
        parent_comment_id=comment.parent_comment_id,
        author_id=comment.author_id,
        author_email=caller.email,
        author_name=caller.display_name,
        body=comment.body,
        anchor_json=comment.anchor_json,
        mentions=comment.mentions,
        is_resolved=comment.is_resolved,
        resolved_by_id=comment.resolved_by_id,
        resolved_at=comment.resolved_at,
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )


async def update_page_comment(
    db: AsyncSession,
    page_id: uuid.UUID,
    comment_id: uuid.UUID,
    caller: User,
    payload: PageCommentUpdate,
) -> PageCommentResponse:
    """Update comment body (author or owner) or resolve/reopen thread (editor+)."""
    _, role = await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)
    comment = await db.scalar(
        select(PageComment).where(
            PageComment.id == comment_id, PageComment.page_id == page_id
        )
    )
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found")

    if payload.body is not None:
        if comment.author_id != caller.id and ROLE_RANK[role] < ROLE_RANK[WorkspaceRole.OWNER]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only comment author or workspace owner can edit comment text",
            )
        comment.body = payload.body
        comment.mentions = _extract_mentions(payload.body, [])

    if payload.is_resolved is not None:
        comment.is_resolved = payload.is_resolved
        if payload.is_resolved:
            comment.resolved_by_id = caller.id
            comment.resolved_at = datetime.now(UTC)
        else:
            comment.resolved_by_id = None
            comment.resolved_at = None

    await db.commit()
    await db.refresh(comment)
    author = await db.get(User, comment.author_id)
    assert author is not None
    return PageCommentResponse(
        id=comment.id,
        page_id=comment.page_id,
        parent_comment_id=comment.parent_comment_id,
        author_id=comment.author_id,
        author_email=author.email,
        author_name=author.display_name,
        body=comment.body,
        anchor_json=comment.anchor_json,
        mentions=comment.mentions,
        is_resolved=comment.is_resolved,
        resolved_by_id=comment.resolved_by_id,
        resolved_at=comment.resolved_at,
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )


async def delete_page_comment(
    db: AsyncSession, page_id: uuid.UUID, comment_id: uuid.UUID, caller: User
) -> None:
    """Delete a comment (author or workspace owner only)."""
    _, role = await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)
    comment = await db.scalar(
        select(PageComment).where(
            PageComment.id == comment_id, PageComment.page_id == page_id
        )
    )
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found")

    if comment.author_id != caller.id and ROLE_RANK[role] < ROLE_RANK[WorkspaceRole.OWNER]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only comment author or workspace owner can delete comment",
        )
    await db.delete(comment)
    await db.commit()


async def request_page_reindex(
    db: AsyncSession, page_id: uuid.UUID, caller: User, reason: str = "manual"
) -> dict[str, str]:
    """Emit an index.requested event for a page (editor+ access)."""
    page, _ = await require_page_role(db, page_id, caller.id, WorkspaceRole.EDITOR)
    workspace = await db.get(Workspace, page.workspace_id)
    assert workspace is not None
    await event_bus.emit_index_requested(
        organization_id=workspace.organization_id,
        workspace_id=page.workspace_id,
        page_id=page.id,
        reason=reason,
        actor_id=caller.id,
    )
    return {"status": "queued", "page_id": str(page.id)}


async def export_page_markdown(
    db: AsyncSession, page_id: uuid.UUID, caller: User
) -> MarkdownExportResponse:
    """Export a page as Markdown (viewer+ access)."""
    page, _ = await require_page_role(db, page_id, caller.id, WorkspaceRole.VIEWER)
    body = page.content_text.strip()
    markdown = f"# {page.title}\n\n{body}\n" if body else f"# {page.title}\n"
    return MarkdownExportResponse(
        page_id=page.id,
        title=page.title,
        markdown=markdown,
        version=page.version,
    )


async def import_page_markdown(
    db: AsyncSession, workspace_id: uuid.UUID, caller: User, payload: MarkdownImportRequest
) -> PageResponse:
    """Import Markdown text into a workspace as a new page."""
    lines = payload.markdown.strip().splitlines()
    title = payload.title
    body_lines = lines
    if title is None:
        if lines and lines[0].startswith("# "):
            title = lines[0][2:].strip()[:255] or "Imported Page"
            body_lines = lines[1:]
        else:
            title = "Imported Page"

    content_text = "\n".join(body_lines).strip()
    paragraphs = [
        {"type": "paragraph", "content": [{"type": "text", "text": line}]}
        for line in content_text.splitlines()
        if line.strip()
    ]
    content_json = {"type": "doc", "content": paragraphs or [{"type": "paragraph"}]}
    return await create_page(
        db,
        workspace_id,
        caller,
        PageCreate(
            title=title,
            parent_id=payload.parent_id,
            content_json=content_json,
            content_text=content_text,
        ),
    )

