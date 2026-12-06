"""Add enrichment/publish fencing & heartbeats, feed schedule claim lease, atomic budgets, and processed events

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-06

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_jobs", sa.Column("enrichment_status", sa.String(length=32), nullable=True))
    op.add_column(
        "import_jobs",
        sa.Column("enrichment_fencing_token", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "import_jobs",
        sa.Column("enrichment_attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "import_jobs",
        sa.Column("enrichment_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("import_jobs", sa.Column("enrichment_error", sa.Text(), nullable=True))

    op.add_column(
        "channel_listings",
        sa.Column("fencing_token", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "channel_listings",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.add_column("enrichment_runs", sa.Column("provider", sa.String(length=50), nullable=True))
    op.add_column("enrichment_runs", sa.Column("prompt_tokens", sa.Integer(), nullable=True))
    op.add_column("enrichment_runs", sa.Column("completion_tokens", sa.Integer(), nullable=True))
    op.add_column("enrichment_runs", sa.Column("cached_tokens", sa.Integer(), nullable=True))
    op.add_column("enrichment_runs", sa.Column("estimated_cost_usd", sa.Numeric(12, 6), nullable=True))

    op.add_column("supplier_feed_schedules", sa.Column("claim_token", sa.String(length=64), nullable=True))
    op.add_column(
        "supplier_feed_schedules",
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_feed_schedules_due",
        "supplier_feed_schedules",
        ["is_enabled", "next_run_at", "claimed_until"],
    )

    op.create_table(
        "tenant_budget_usage",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("month_key", sa.String(length=7), nullable=False),
        sa.Column("reserved_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("spent_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "month_key", name="uq_budget_tenant_month"),
    )

    op.create_table(
        "processed_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("consumer_group", sa.String(length=64), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("aggregate_type", sa.String(length=50), nullable=False),
        sa.Column("aggregate_id", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("consumer_group", "event_id", name="uq_processed_consumer_event"),
    )


def downgrade() -> None:
    op.drop_table("processed_events")
    op.drop_table("tenant_budget_usage")
    op.drop_index("ix_feed_schedules_due", table_name="supplier_feed_schedules")
    op.drop_column("supplier_feed_schedules", "claimed_until")
    op.drop_column("supplier_feed_schedules", "claim_token")
    op.drop_column("enrichment_runs", "estimated_cost_usd")
    op.drop_column("enrichment_runs", "cached_tokens")
    op.drop_column("enrichment_runs", "completion_tokens")
    op.drop_column("enrichment_runs", "prompt_tokens")
    op.drop_column("enrichment_runs", "provider")
    op.drop_column("channel_listings", "heartbeat_at")
    op.drop_column("channel_listings", "fencing_token")
    op.drop_column("import_jobs", "enrichment_error")
    op.drop_column("import_jobs", "enrichment_heartbeat_at")
    op.drop_column("import_jobs", "enrichment_attempt_count")
    op.drop_column("import_jobs", "enrichment_fencing_token")
    op.drop_column("import_jobs", "enrichment_status")
