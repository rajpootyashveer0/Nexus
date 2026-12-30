"""Page read, update, and page-level sharing endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.tenancy import User
from app.schemas.tenancy import (
    AgentProposalCreate,
    AgentProposalResponse,
    MarkdownExportResponse,
    PageCommentCreate,
    PageCommentResponse,
    PageCommentUpdate,
    PageResponse,
    PageShareCreate,
    PageShareResponse,
    PageSnapshotUpdate,
    PageUpdate,
    PageVersionCreate,
    PageVersionResponse,
)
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


@router.put("/{page_id}/snapshot", response_model=PageResponse)
async def save_snapshot(
    page_id: uuid.UUID,
    payload: PageSnapshotUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageResponse:
    """Persist compacted Yjs binary state for a page (editor or owner only)."""
    return await svc.save_page_snapshot(db, page_id, current_user, payload)


@router.get("/{page_id}/versions", response_model=list[PageVersionResponse])
async def list_versions(
    page_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PageVersionResponse]:
    """List version history snapshots for a page."""
    return await svc.list_page_versions(db, page_id, current_user)


@router.post(
    "/{page_id}/versions",
    response_model=PageVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_version(
    page_id: uuid.UUID,
    payload: PageVersionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageVersionResponse:
    """Create a manual checkpoint version for a page."""
    return await svc.create_page_version(db, page_id, current_user, payload)


@router.post("/{page_id}/versions/{version_id}/restore", response_model=PageResponse)
async def restore_version(
    page_id: uuid.UUID,
    version_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageResponse:
    """Restore a page to a historical snapshot version."""
    return await svc.restore_page_version(db, page_id, version_id, current_user)


@router.get("/{page_id}/comments", response_model=list[PageCommentResponse])
async def list_comments(
    page_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PageCommentResponse]:
    """List threaded comments on a page."""
    return await svc.list_page_comments(db, page_id, current_user)


@router.post(
    "/{page_id}/comments",
    response_model=PageCommentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_comment(
    page_id: uuid.UUID,
    payload: PageCommentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageCommentResponse:
    """Create a comment or reply on a page (editor or owner only)."""
    return await svc.create_page_comment(db, page_id, current_user, payload)


@router.patch("/{page_id}/comments/{comment_id}", response_model=PageCommentResponse)
async def update_comment(
    page_id: uuid.UUID,
    comment_id: uuid.UUID,
    payload: PageCommentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PageCommentResponse:
    """Edit comment text or resolve/reopen a thread."""
    return await svc.update_page_comment(db, page_id, comment_id, current_user, payload)


@router.delete("/{page_id}/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
    page_id: uuid.UUID,
    comment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Delete a comment (author or workspace owner only)."""
    await svc.delete_page_comment(db, page_id, comment_id, current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{page_id}/reindex")
async def reindex_page(
    page_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """Queue asynchronous re-indexing of a page via Kafka."""
    return await svc.request_page_reindex(db, page_id, current_user)


@router.get("/{page_id}/export", response_model=MarkdownExportResponse)
async def export_page(
    page_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MarkdownExportResponse:
    """Export a page as Markdown."""
    return await svc.export_page_markdown(db, page_id, current_user)


@router.get("/{page_id}/proposals", response_model=list[AgentProposalResponse])
async def list_proposals(
    page_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[AgentProposalResponse]:
    """List AI agent edit proposals for a page."""
    return await svc.list_page_proposals(db, page_id, current_user)


@router.post(
    "/{page_id}/proposals",
    response_model=AgentProposalResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_proposal(
    page_id: uuid.UUID,
    payload: AgentProposalCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AgentProposalResponse:
    """Create a pending AI agent edit proposal (requires approval before applying)."""
    return await svc.create_page_proposal(db, page_id, current_user, payload)


@router.post("/{page_id}/proposals/{proposal_id}/approve", response_model=AgentProposalResponse)
async def approve_proposal(
    page_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AgentProposalResponse:
    """Approve and apply an AI agent edit proposal to the page."""
    return await svc.approve_page_proposal(db, page_id, proposal_id, current_user)


@router.post("/{page_id}/proposals/{proposal_id}/reject", response_model=AgentProposalResponse)
async def reject_proposal(
    page_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AgentProposalResponse:
    """Reject an AI agent edit proposal without modifying the page."""
    return await svc.reject_page_proposal(db, page_id, proposal_id, current_user)

