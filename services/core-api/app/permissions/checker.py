"""Centralized RBAC, page-share resolution, quota checks, and ACL tag builder."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenancy import (
    OrganizationMembership,
    OrgRole,
    Page,
    PageShare,
    TenantQuota,
    Workspace,
    WorkspaceMembership,
    WorkspaceRole,
)

ROLE_RANK: dict[WorkspaceRole, int] = {
    WorkspaceRole.VIEWER: 1,
    WorkspaceRole.EDITOR: 2,
    WorkspaceRole.OWNER: 3,
}

ORG_ROLE_RANK: dict[OrgRole, int] = {
    OrgRole.MEMBER: 1,
    OrgRole.ADMIN: 2,
    OrgRole.OWNER: 3,
}


async def get_org_role(
    db: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID
) -> OrgRole | None:
    """Return user's role in an organization, or None if not a member."""
    stmt = select(OrganizationMembership.role).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == user_id,
    )
    return await db.scalar(stmt)


async def require_org_role(
    db: AsyncSession,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    min_role: OrgRole = OrgRole.MEMBER,
) -> OrgRole:
    """Ensure caller belongs to the organization with at least min_role."""
    role = await get_org_role(db, organization_id, user_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not a member of this organization",
        )
    if ORG_ROLE_RANK[role] < ORG_ROLE_RANK[min_role]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires organization role {min_role.value} or higher",
        )
    return role


async def get_workspace_role(
    db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> WorkspaceRole | None:
    """Return user's role in a workspace, or None if not a member."""
    stmt = select(WorkspaceMembership.role).where(
        WorkspaceMembership.workspace_id == workspace_id,
        WorkspaceMembership.user_id == user_id,
    )
    return await db.scalar(stmt)


async def require_workspace_role(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    min_role: WorkspaceRole = WorkspaceRole.VIEWER,
) -> tuple[Workspace, WorkspaceRole]:
    """Ensure workspace exists and caller has at least min_role."""
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")

    role = await get_workspace_role(db, workspace_id, user_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not a member of this workspace",
        )
    if ROLE_RANK[role] < ROLE_RANK[min_role]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires workspace role {min_role.value} or higher",
        )
    return workspace, role


async def get_page_effective_role(
    db: AsyncSession, page: Page, user_id: uuid.UUID
) -> WorkspaceRole | None:
    """Resolve effective role on a page from workspace membership and explicit page shares."""
    ws_role = await get_workspace_role(db, page.workspace_id, user_id)
    share_stmt = select(PageShare.role).where(
        PageShare.page_id == page.id,
        PageShare.user_id == user_id,
    )
    share_role = await db.scalar(share_stmt)

    mapped_share = WorkspaceRole(share_role.value) if share_role is not None else None
    if ws_role is None:
        return mapped_share
    if mapped_share is None:
        return ws_role
    return ws_role if ROLE_RANK[ws_role] >= ROLE_RANK[mapped_share] else mapped_share


async def require_page_role(
    db: AsyncSession,
    page_id: uuid.UUID,
    user_id: uuid.UUID,
    min_role: WorkspaceRole = WorkspaceRole.VIEWER,
) -> tuple[Page, WorkspaceRole]:
    """Ensure page exists and caller has at least min_role via workspace or explicit share."""
    page = await db.get(Page, page_id)
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")

    role = await get_page_effective_role(db, page, user_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied to this page",
        )
    if ROLE_RANK[role] < ROLE_RANK[min_role]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires {min_role.value} permission on this page",
        )
    return page, role


async def check_workspace_quota(db: AsyncSession, organization_id: uuid.UUID) -> None:
    """Raise 403 if the organization has reached its workspace quota."""
    quota = await db.scalar(
        select(TenantQuota).where(TenantQuota.organization_id == organization_id)
    )
    if quota is None:
        return
    count = await db.scalar(
        select(func.count(Workspace.id)).where(Workspace.organization_id == organization_id)
    )
    if (count or 0) >= quota.max_workspaces:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Organization workspace quota exceeded",
        )


async def check_page_quota(db: AsyncSession, workspace: Workspace) -> None:
    """Raise 403 if the containing organization has reached its page quota."""
    quota = await db.scalar(
        select(TenantQuota).where(TenantQuota.organization_id == workspace.organization_id)
    )
    if quota is None:
        return
    count = await db.scalar(
        select(func.count(Page.id))
        .join(Workspace, Page.workspace_id == Workspace.id)
        .where(Workspace.organization_id == workspace.organization_id)
    )
    if (count or 0) >= quota.max_pages:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Organization page quota exceeded",
        )


def build_page_acl_tags(
    workspace_id: uuid.UUID, shared_user_ids: list[uuid.UUID] | None = None
) -> list[str]:
    """Build deterministic ACL tags for Phase 3 search indexing."""
    tags = [f"ws:{workspace_id}"]
    if shared_user_ids:
        for uid in sorted({str(u) for u in shared_user_ids}):
            tags.append(f"user:{uid}")
    return tags

