"""Workspace membership and workspace page collection endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.tenancy import User
from app.schemas.tenancy import (
    MarkdownImportRequest,
    PageCreate,
    PageResponse,
    WorkspaceMemberAdd,
    WorkspaceMemberResponse,
)
from app.services import tenancy as svc
from app.services.auth import get_current_user

router = APIRouter(prefix="/api/v1/workspaces", tags=["workspaces"])


@router.get("/{workspace_id}/members", response_model=list[WorkspaceMemberResponse])
async def list_members(
    workspace_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[WorkspaceMemberResponse]:
    """List members and roles for a workspace."""
    return await svc.list_workspace_members(db, workspace_id, current_user)


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_member(
    workspace_id: uuid.UUID,
    payload: WorkspaceMemberAdd,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceMemberResponse:
    """Add or update a member's RBAC role in a workspace."""
    return await svc.add_workspace_member(db, workspace_id, current_user, payload)


@router.get("/{workspace_id}/pages", response_model=list[PageResponse])
async def list_pages(
    workspace_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PageResponse]:
    """List active pages in a workspace."""
    return await svc.list_workspace_pages(db, workspace_id, current_user)


@router.post(
    "/{workspace_id}/pages",
    response_model=PageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_page(
    workspace_id: uuid.UUID,
    payload: PageCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageResponse:
    """Create a new page in a workspace (editor or owner only)."""
    return await svc.create_page(db, workspace_id, current_user, payload)


@router.post(
    "/{workspace_id}/pages/import",
    response_model=PageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_markdown(
    workspace_id: uuid.UUID,
    payload: MarkdownImportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageResponse:
    """Import a Markdown document as a new page in the workspace (editor or owner)."""
    return await svc.import_page_markdown(db, workspace_id, current_user, payload)

