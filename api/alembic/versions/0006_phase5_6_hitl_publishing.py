"""Phase 5 & 6: HITL review assignment, audit_events, and channel_listings

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("review_tasks", sa.Column("priority", sa.String(20), nullable=False, server_default="NORMAL"))
    op.add_column("review_tasks", sa.Column("assigned_to", sa.String(36), sa.ForeignKey("users.id"), nullable=True))

    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("entity_type", sa.String(50), nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("before_data", JSONB, nullable=True),
        sa.Column("after_data", JSONB, nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_events_tenant_created", "audit_events", ["tenant_id", "created_at"])

    op.create_table(
        "channel_listings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("canonical_product_id", sa.String(36), sa.ForeignKey("canonical_products.id"), nullable=False),
        sa.Column("channel", sa.String(50), nullable=False),
        sa.Column("status", sa.String(50), nullable=False, server_default="QUEUED"),
        sa.Column("external_listing_id", sa.String(255), nullable=True),
        sa.Column("payload", JSONB, nullable=True),
        sa.Column("response", JSONB, nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "canonical_product_id", "channel", name="uq_tenant_product_channel"),
    )
    op.create_index("ix_channel_listings_tenant_status", "channel_listings", ["tenant_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_channel_listings_tenant_status", table_name="channel_listings")
    op.drop_table("channel_listings")
    op.drop_index("ix_audit_events_tenant_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_column("review_tasks", "assigned_to")
    op.drop_column("review_tasks", "priority")
