"""Phase 5: multi-supplier catalog inspect, supplier external_code, SKIPPED status

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE import_status ADD VALUE IF NOT EXISTS 'AWAITING_APPROVAL'")
        op.execute("ALTER TYPE supplier_product_status ADD VALUE IF NOT EXISTS 'SKIPPED'")

    op.add_column("suppliers", sa.Column("external_code", sa.String(100), nullable=True))
    op.create_unique_constraint(
        "uq_supplier_tenant_code", "suppliers", ["tenant_id", "external_code"]
    )

    op.alter_column("import_jobs", "supplier_id", existing_type=sa.String(36), nullable=True)
    op.add_column("import_jobs", sa.Column("supplier_decisions", JSONB, nullable=True))

    op.alter_column("supplier_products", "supplier_id", existing_type=sa.String(36), nullable=True)


def downgrade() -> None:
    op.alter_column("supplier_products", "supplier_id", existing_type=sa.String(36), nullable=False)
    op.drop_column("import_jobs", "supplier_decisions")
    op.alter_column("import_jobs", "supplier_id", existing_type=sa.String(36), nullable=False)
    op.drop_constraint("uq_supplier_tenant_code", "suppliers", type_="unique")
    op.drop_column("suppliers", "external_code")
