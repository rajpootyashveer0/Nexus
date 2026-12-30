"""Organization, membership, and tenant quota endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import get_db
from app.models.tenancy import TenantQuota, User
from app.schemas.tenancy import (
    AiUsageRecordCreate,
    AiUsageSummaryResponse,
    OrganizationCreate,
    OrganizationMemberAdd,
    OrganizationMemberResponse,
    OrganizationResponse,
    TenantQuotaResponse,
    TenantQuotaUpdate,
    WorkspaceCreate,
    WorkspaceResponse,
)
from app.services import tenancy as svc
from app.services.auth import get_current_user

router = APIRouter(prefix="/api/v1/orgs", tags=["organizations"])


@router.get("", response_model=list[OrganizationResponse])
async def list_orgs(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[OrganizationResponse]:
    """List organizations the caller belongs to."""
    return await svc.list_user_organizations(db, current_user)


@router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
async def create_org(
    payload: OrganizationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> OrganizationResponse:
    """Create a new organization tenant."""
    return await svc.create_organization(db, current_user, payload, settings)


@router.post(
    "/{org_id}/members",
    response_model=OrganizationMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_org_member(
    org_id: uuid.UUID,
    payload: OrganizationMemberAdd,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OrganizationMemberResponse:
    """Add or update a member in the organization."""
    return await svc.add_organization_member(db, org_id, current_user, payload)


@router.get("/{org_id}/quota", response_model=TenantQuotaResponse)
async def get_org_quota(
    org_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TenantQuota:
    """Get tenant quotas for an organization."""
    return await svc.get_organization_quota(db, org_id, current_user)


@router.patch("/{org_id}/quota", response_model=TenantQuotaResponse)
async def update_org_quota(
    org_id: uuid.UUID,
    payload: TenantQuotaUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TenantQuota:
    """Update tenant quotas (organization owner only)."""
    return await svc.update_organization_quota(db, org_id, current_user, payload)


@router.get("/{org_id}/ai-usage", response_model=AiUsageSummaryResponse)
async def get_org_ai_usage(
    org_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AiUsageSummaryResponse:
    """Get monthly AI spend, budget remaining, cache hit rate, and latency breakdown."""
    return await svc.get_ai_usage_summary(db, org_id, current_user)


@router.post("/{org_id}/ai-usage", response_model=AiUsageSummaryResponse)
async def record_org_ai_usage(
    org_id: uuid.UUID,
    payload: AiUsageRecordCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AiUsageSummaryResponse:
    """Record an AI usage metric entry for the organization."""
    return await svc.record_ai_usage(db, org_id, current_user, payload)


@router.get("/{org_id}/workspaces", response_model=list[WorkspaceResponse])
async def list_org_workspaces(
    org_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[WorkspaceResponse]:
    """List workspaces inside an organization that the caller can access."""
    return await svc.list_workspaces(db, org_id, current_user)


@router.post(
    "/{org_id}/workspaces",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_org_workspace(
    org_id: uuid.UUID,
    payload: WorkspaceCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> WorkspaceResponse:
    """Create a workspace inside an organization."""
    return await svc.create_workspace(db, org_id, current_user, payload)

