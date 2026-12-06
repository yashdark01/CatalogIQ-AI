"""Add Phase 5 platform enhancement columns (tenant AI budget/retention, product family, offer lifecycle)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-03

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision: str = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("ai_monthly_budget_usd", sa.Numeric(12, 4), nullable=True))
    op.add_column(
        "tenants",
        sa.Column("source_retention_days", sa.Integer(), nullable=False, server_default=sa.text("90")),
    )
    op.add_column("canonical_products", sa.Column("family_id", sa.String(length=36), nullable=True))
    op.add_column("supplier_offers", sa.Column("landed_cost", sa.Numeric(18, 4), nullable=True))
    op.add_column("supplier_offers", sa.Column("moq", sa.Integer(), nullable=True))
    op.add_column("supplier_offers", sa.Column("lead_time_days", sa.Integer(), nullable=True))
    op.add_column(
        "supplier_offers",
        sa.Column("is_preferred", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    for col in ("is_preferred", "lead_time_days", "moq", "landed_cost"):
        op.drop_column("supplier_offers", col)
    op.drop_column("canonical_products", "family_id")
    op.drop_column("tenants", "source_retention_days")
    op.drop_column("tenants", "ai_monthly_budget_usd")
