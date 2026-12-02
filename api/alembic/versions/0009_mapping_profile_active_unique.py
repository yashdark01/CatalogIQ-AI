"""Add partial unique index for active supplier mapping profile

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision: str = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_supplier_mapping_profiles_active",
        "supplier_mapping_profiles",
        ["tenant_id", "supplier_id"],
        unique=True,
        postgresql_where=sa.text("is_active IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_supplier_mapping_profiles_active",
        table_name="supplier_mapping_profiles",
    )
