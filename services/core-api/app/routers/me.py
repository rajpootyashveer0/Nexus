"""Current authenticated user profile and ACL principal tags endpoints."""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.tenancy import User, WorkspaceMembership
from app.schemas.tenancy import UserResponse
from app.services.auth import get_current_user

router = APIRouter(prefix="/api/v1", tags=["identity"])


class CallerAclResponse(BaseModel):
    """Authoritative ACL principal tags for the authenticated caller."""

    user_id: uuid.UUID
    acl_tags: list[str]


@router.get("/me", response_model=UserResponse)
async def read_me(current_user: User = Depends(get_current_user)) -> User:
    """Return the authenticated user's profile."""
    return current_user


@router.get("/authz/acl-tags", response_model=CallerAclResponse)
async def read_caller_acl_tags(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CallerAclResponse:
    """Return all workspace and explicit user ACL tags for search query filtering."""
    ws_ids = (
        await db.scalars(
            select(WorkspaceMembership.workspace_id).where(
                WorkspaceMembership.user_id == current_user.id
            )
        )
    ).all()
    tags = [f"user:{current_user.id}"]
    tags.extend(f"ws:{ws_id}" for ws_id in sorted({str(w) for w in ws_ids}))
    return CallerAclResponse(user_id=current_user.id, acl_tags=tags)

