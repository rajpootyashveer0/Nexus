"""Add AI budgets, daily usage metrics, and approval-gated agent edit proposals.

Revision ID: 0004_ai_budgets_usage_proposals
Revises: 0003_doc_chunks_pgvector
Create Date: 2026-12-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_ai_budgets_usage_proposals"
down_revision: str | None = "0003_doc_chunks_pgvector"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add monthly_ai_budget_usd, ai_usage_daily, and agent_edit_proposals."""
    op.add_column(
        "tenant_quotas",
        sa.Column("monthly_ai_budget_usd", sa.Float(), nullable=False, server_default="25.0"),
    )

    op.create_table(
        "ai_usage_daily",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("usage_date", sa.Date(), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("cache_hits", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_cost_usd", sa.Float(), nullable=False),
        sa.Column("total_latency_ms", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "usage_date", "model", name="uq_ai_usage_org_day_mod"
        ),
    )
    op.create_index("ix_ai_usage_daily_organization_id", "ai_usage_daily", ["organization_id"])
    op.create_index("ix_ai_usage_daily_usage_date", "ai_usage_daily", ["usage_date"])

    op.create_table(
        "agent_edit_proposals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("proposed_by_id", sa.Uuid(), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("proposed_title", sa.String(length=255), nullable=False),
        sa.Column("proposed_content_text", sa.Text(), nullable=False),
        sa.Column("proposed_content_json", sa.JSON(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reviewed_by_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["page_id"], ["pages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposed_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_agent_edit_proposals_organization_id", "agent_edit_proposals", ["organization_id"]
    )
    op.create_index("ix_agent_edit_proposals_page_id", "agent_edit_proposals", ["page_id"])


def downgrade() -> None:
    """Drop Phase 4 AI budget, usage, and proposal structures."""
    op.drop_index("ix_agent_edit_proposals_page_id", table_name="agent_edit_proposals")
    op.drop_index("ix_agent_edit_proposals_organization_id", table_name="agent_edit_proposals")
    op.drop_table("agent_edit_proposals")
    op.drop_index("ix_ai_usage_daily_usage_date", table_name="ai_usage_daily")
    op.drop_index("ix_ai_usage_daily_organization_id", table_name="ai_usage_daily")
    op.drop_table("ai_usage_daily")
    op.drop_column("tenant_quotas", "monthly_ai_budget_usd")
