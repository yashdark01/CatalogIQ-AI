"""Add transactional outbox_events table and worker durability/publish idempotency columns

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-03

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_jobs", sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")))
    op.add_column("import_jobs", sa.Column("fencing_token", sa.BigInteger(), nullable=False, server_default=sa.text("0")))
    op.add_column("import_jobs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("import_jobs", sa.Column("last_error_code", sa.String(length=100), nullable=True))
    op.add_column("import_jobs", sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column("channel_listings", sa.Column("publish_version", sa.Integer(), nullable=False, server_default=sa.text("1")))
    op.add_column("channel_listings", sa.Column("idempotency_key", sa.String(length=128), nullable=True))
    op.add_column("channel_listings", sa.Column("selected_offer_id", sa.String(length=36), nullable=True))
    op.add_column("channel_listings", sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")))
    op.add_column("channel_listings", sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("aggregate_type", sa.String(length=50), nullable=False),
        sa.Column("aggregate_id", sa.String(length=100), nullable=False),
        sa.Column("stream_key", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("payload", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_outbox_events_pending",
        "outbox_events",
        ["next_attempt_at", "created_at"],
        postgresql_where=sa.text("status = 'PENDING'"),
    )


def downgrade() -> None:
    op.drop_index("ix_outbox_events_pending", table_name="outbox_events")
    op.drop_table("outbox_events")
    for col in ("last_error_at", "attempt_count", "selected_offer_id", "idempotency_key", "publish_version"):
        op.drop_column("channel_listings", col)
    for col in ("last_error_at", "last_error_code", "heartbeat_at", "fencing_token", "attempt_count"):
        op.drop_column("import_jobs", col)
