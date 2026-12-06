"""Add tenant slug and user session/activation security columns

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-03

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision: str = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("slug", sa.String(length=100), nullable=True))
    op.create_unique_constraint("uq_tenants_slug", "tenants", ["slug"])

    op.add_column(
        "users",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )


def downgrade() -> None:
    op.drop_column("users", "token_version")
    op.drop_column("users", "is_active")
    op.drop_constraint("uq_tenants_slug", "tenants", type_="unique")
    op.drop_column("tenants", "slug")
