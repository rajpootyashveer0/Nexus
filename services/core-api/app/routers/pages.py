"""Page read, update, and page-level sharing endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.tenancy import User
from app.schemas.tenancy import PageResponse, PageShareCreate, PageShareResponse, PageUpdate
from app.services import tenancy as svc
from app.services.auth import get_current_user

router = APIRouter(prefix="/api/v1/pages", tags=["pages"])


@router.get("/shared", response_model=list[PageResponse])
async def list_shared_pages(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PageResponse]:
    """List pages explicitly shared with the caller."""
    return await svc.list_shared_pages_for_user(db, current_user)


@router.get("/{page_id}", response_model=PageResponse)
async def get_page(
    page_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageResponse:
    """Retrieve a page with caller effective role and ACL tags."""
    return await svc.get_page(db, page_id, current_user)


@router.patch("/{page_id}", response_model=PageResponse)
async def update_page(
    page_id: uuid.UUID,
    payload: PageUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageResponse:
    """Update a page (editor or owner only)."""
    return await svc.update_page(db, page_id, current_user, payload)


@router.post(
    "/{page_id}/shares",
    response_model=PageShareResponse,
    status_code=status.HTTP_201_CREATED,
)
async def share_page(
    page_id: uuid.UUID,
    payload: PageShareCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageShareResponse:
    """Share a page directly with another user in the same organization."""
    return await svc.share_page(db, page_id, current_user, payload)

