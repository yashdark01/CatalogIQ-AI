"""Phase 3: Database indexes for candidate retrieval and catalog queries

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op

revision: str = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_supplier_products_tenant_job",
        "supplier_products",
        ["tenant_id", "import_job_id"],
    )
    op.create_index(
        "ix_supplier_products_tenant_sup_status",
        "supplier_products",
        ["tenant_id", "supplier_id", "status"],
    )
    op.create_index(
        "ix_canonical_products_tenant_brand",
        "canonical_products",
        ["tenant_id", "brand"],
    )
    op.create_index(
        "ix_canonical_products_tenant_model",
        "canonical_products",
        ["tenant_id", "model"],
    )
    op.create_index(
        "ix_product_identifiers_tenant_val",
        "product_identifiers",
        ["tenant_id", "identifier_value"],
    )


def downgrade() -> None:
    op.drop_index("ix_product_identifiers_tenant_val", table_name="product_identifiers")
    op.drop_index("ix_canonical_products_tenant_model", table_name="canonical_products")
    op.drop_index("ix_canonical_products_tenant_brand", table_name="canonical_products")
    op.drop_index("ix_supplier_products_tenant_sup_status", table_name="supplier_products")
    op.drop_index("ix_supplier_products_tenant_job", table_name="supplier_products")
