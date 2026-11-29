"""Add CANCELLED to import_status enum

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op

revision: str = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE import_status ADD VALUE IF NOT EXISTS 'CANCELLED'")


def downgrade() -> None:
    pass
