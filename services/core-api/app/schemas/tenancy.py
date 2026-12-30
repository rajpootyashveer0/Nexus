"""Pydantic v2 request and response schemas for Core API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.tenancy import OrgRole, ShareRole, WorkspaceRole

EmailAddress = Annotated[
    str,
    Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]


class UserResponse(BaseModel):
    """Authenticated user profile."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    oidc_subject: str
    email: str
    display_name: str
    created_at: datetime


class TenantQuotaResponse(BaseModel):
    """Per-organization quota limits."""

    model_config = ConfigDict(from_attributes=True)

    organization_id: uuid.UUID
    max_workspaces: int
    max_pages: int
    max_requests_per_minute: int
    monthly_ai_budget_usd: float
    updated_at: datetime


class TenantQuotaUpdate(BaseModel):
    """Update organization quotas (org owner only)."""

    max_workspaces: int | None = Field(default=None, ge=1, le=10000)
    max_pages: int | None = Field(default=None, ge=1, le=1000000)
    max_requests_per_minute: int | None = Field(default=None, ge=10, le=100000)
    monthly_ai_budget_usd: float | None = Field(default=None, ge=0.0, le=100000.0)


class OrganizationCreate(BaseModel):
    """Create a new organization tenant."""

    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class OrganizationResponse(BaseModel):
    """Organization summary with caller role."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    role: OrgRole | None = None
    created_at: datetime


class OrganizationMemberAdd(BaseModel):
    """Add or update a user's membership in an organization."""

    email: EmailAddress
    role: OrgRole = OrgRole.MEMBER


class OrganizationMemberResponse(BaseModel):
    """Organization member entry."""

    user_id: uuid.UUID
    email: str
    display_name: str
    role: OrgRole
    created_at: datetime


class WorkspaceCreate(BaseModel):
    """Create a workspace inside an organization."""

    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str | None = Field(default=None, max_length=500)


class WorkspaceResponse(BaseModel):
    """Workspace response with caller effective role."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    slug: str
    description: str | None
    role: WorkspaceRole | None = None
    created_at: datetime
    updated_at: datetime


class WorkspaceMemberAdd(BaseModel):
    """Add or update a workspace member's RBAC role."""

    email: EmailAddress
    role: WorkspaceRole


class WorkspaceMemberResponse(BaseModel):
    """Workspace member entry."""

    user_id: uuid.UUID
    email: str
    display_name: str
    role: WorkspaceRole
    created_at: datetime


class PageCreate(BaseModel):
    """Create a page inside a workspace."""

    title: str = Field(min_length=1, max_length=255)
    parent_id: uuid.UUID | None = None
    content_json: dict[str, Any] = Field(
        default_factory=lambda: {"type": "doc", "content": []}
    )
    content_text: str = ""


class PageUpdate(BaseModel):
    """Update page title, parent, content, or archive state."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    parent_id: uuid.UUID | None = None
    content_json: dict[str, Any] | None = None
    content_text: str | None = None
    is_archived: bool | None = None
    expected_version: int | None = Field(default=None, ge=1)


class PageResponse(BaseModel):
    """Page document response including caller effective role and ACL tags."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    parent_id: uuid.UUID | None
    title: str
    content_json: dict[str, Any]
    content_text: str
    version: int
    doc_epoch: int = 1
    yjs_state_b64: str | None = None
    is_archived: bool
    effective_role: WorkspaceRole | None = None
    acl_tags: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PageSnapshotUpdate(BaseModel):
    """Persist compacted Yjs binary state and derived content from collab service."""

    yjs_state_b64: str = Field(min_length=1)
    content_json: dict[str, Any] | None = None
    content_text: str | None = None
    create_version: bool = True
    snapshot_reason: str = Field(default="compaction", min_length=1, max_length=50)
    expected_doc_epoch: int | None = Field(default=None, ge=1)


class PageVersionCreate(BaseModel):
    """Create an explicit version checkpoint for a page."""

    snapshot_reason: str = Field(default="manual", min_length=1, max_length=50)


class PageVersionResponse(BaseModel):
    """Immutable page version snapshot."""

    id: uuid.UUID
    page_id: uuid.UUID
    version_number: int
    title: str
    content_json: dict[str, Any]
    content_text: str
    has_yjs_state: bool
    snapshot_reason: str
    created_by_id: uuid.UUID
    created_by_email: str
    created_at: datetime


class PageCommentCreate(BaseModel):
    """Create a comment or threaded reply on a page."""

    body: str = Field(min_length=1, max_length=5000)
    parent_comment_id: uuid.UUID | None = None
    anchor_json: dict[str, Any] | None = None
    mentions: list[str] = Field(default_factory=list)


class PageCommentUpdate(BaseModel):
    """Edit a comment body or resolve/reopen a comment thread."""

    body: str | None = Field(default=None, min_length=1, max_length=5000)
    is_resolved: bool | None = None


class PageCommentResponse(BaseModel):
    """Page comment with author details and resolution state."""

    id: uuid.UUID
    page_id: uuid.UUID
    parent_comment_id: uuid.UUID | None
    author_id: uuid.UUID
    author_email: str
    author_name: str
    body: str
    anchor_json: dict[str, Any] | None
    mentions: list[str]
    is_resolved: bool
    resolved_by_id: uuid.UUID | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PageShareCreate(BaseModel):
    """Grant explicit page-level access to a user."""

    email: EmailAddress
    role: ShareRole = ShareRole.VIEWER


class PageShareResponse(BaseModel):
    """Explicit page share grant."""

    id: uuid.UUID
    page_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    role: ShareRole
    created_at: datetime


class MarkdownImportRequest(BaseModel):
    """Import a Markdown document into a workspace as a new page."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    markdown: str = Field(min_length=1)
    parent_id: uuid.UUID | None = None


class MarkdownExportResponse(BaseModel):
    """Markdown export representation of a page."""

    page_id: uuid.UUID
    title: str
    markdown: str
    version: int


class AiUsageModelBreakdown(BaseModel):
    """Per-model AI usage summary."""

    model: str
    request_count: int
    cache_hits: int
    prompt_tokens: int
    completion_tokens: int
    total_cost_usd: float
    avg_latency_ms: float


class AiUsageSummaryResponse(BaseModel):
    """Monthly AI budget and cost/latency dashboard metrics for an organization."""

    organization_id: uuid.UUID
    monthly_budget_usd: float
    current_month_spend_usd: float
    remaining_budget_usd: float
    total_requests: int
    cache_hits: int
    cache_hit_rate: float
    avg_latency_ms: float
    by_model: list[AiUsageModelBreakdown]


class AiUsageRecordCreate(BaseModel):
    """Record an AI usage event into daily aggregates."""

    model: str = Field(min_length=1, max_length=120)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0.0)
    latency_ms: float = Field(ge=0.0)
    cached: bool = False


class AgentProposalCreate(BaseModel):
    """Create a pending AI agent edit proposal (never applied until approved)."""

    instruction: str = Field(min_length=1, max_length=2000)
    proposed_title: str = Field(min_length=1, max_length=255)
    proposed_content_text: str
    proposed_content_json: dict[str, Any]
    rationale: str = ""
    prompt_version: str = Field(default="agent_edit@v1", max_length=64)
    model: str = Field(default="local-extractive-v1", max_length=120)


class AgentProposalResponse(BaseModel):
    """Agent edit proposal record."""

    id: uuid.UUID
    page_id: uuid.UUID
    organization_id: uuid.UUID
    proposed_by_id: uuid.UUID
    proposed_by_email: str
    instruction: str
    base_version: int
    proposed_title: str
    proposed_content_text: str
    proposed_content_json: dict[str, Any]
    rationale: str
    prompt_version: str
    model: str
    status: str
    reviewed_by_id: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime

