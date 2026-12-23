"""Business logic for organizations, quotas, workspaces, pages, and shares."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.tenancy import (
    Organization,
    OrganizationMembership,
    OrgRole,
    Page,
    PageShare,
    ShareRole,
    TenantQuota,
    User,
    Workspace,
    WorkspaceMembership,
    WorkspaceRole,
)
from app.permissions.checker import (
    build_page_acl_tags,
    check_page_quota,
    check_workspace_quota,
    get_page_effective_role,
    require_org_role,
    require_page_role,
    require_workspace_role,
)
from app.schemas.tenancy import (
    OrganizationCreate,
    OrganizationMemberAdd,
    OrganizationMemberResponse,
    OrganizationResponse,
    PageCreate,
    PageResponse,
    PageShareCreate,
    PageShareResponse,
    PageUpdate,
    TenantQuotaUpdate,
    WorkspaceCreate,
    WorkspaceMemberAdd,
    WorkspaceMemberResponse,
    WorkspaceResponse,
)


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
    return PageResponse(
        id=page.id,
        workspace_id=page.workspace_id,
        parent_id=page.parent_id,
        title=page.title,
        content_json=page.content_json,
        content_text=page.content_text,
        version=page.version,
        is_archived=page.is_archived,
        effective_role=effective_role,
        acl_tags=build_page_acl_tags(page.workspace_id, share_user_ids),
        created_at=page.created_at,
        updated_at=page.updated_at,
    )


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
    await db.commit()
    await db.refresh(page)
    return await _to_page_response(db, page, role)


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
    return await _to_page_response(db, page, role)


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

