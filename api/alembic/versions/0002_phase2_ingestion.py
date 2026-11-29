"""Phase 2 ingestion: mapping profiles, supplier products, and job counters

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE import_status ADD VALUE IF NOT EXISTS 'COMPLETED'")
        op.execute("ALTER TYPE import_status ADD VALUE IF NOT EXISTS 'PARTIALLY_COMPLETED'")

    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'supplier_product_status') THEN
                CREATE TYPE supplier_product_status AS ENUM ('VALID', 'REVIEW', 'FAILED');
            END IF;
        END $$;
    """)

    op.add_column("import_jobs", sa.Column("mapping_version", sa.Integer(), nullable=True))
    op.add_column("import_jobs", sa.Column("valid_rows", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("import_jobs", sa.Column("review_rows", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("import_jobs", sa.Column("failed_rows", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("import_jobs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("import_jobs", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("import_jobs", sa.Column("error_summary", sa.Text(), nullable=True))

    op.create_table(
        "supplier_mapping_profiles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("fields", JSONB, nullable=False, server_default="{}"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "supplier_id", "version", name="uq_mapping_version"),
    )
    op.create_index(
        "ix_mapping_profiles_tenant_supplier",
        "supplier_mapping_profiles",
        ["tenant_id", "supplier_id"],
    )

    op.create_table(
        "supplier_products",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("import_job_id", sa.String(36), sa.ForeignKey("import_jobs.id"), nullable=False),
        sa.Column("source_record_key", sa.String(255), nullable=False),
        sa.Column("supplier_sku", sa.String(150), nullable=True),
        sa.Column("raw_data", JSONB, nullable=False),
        sa.Column("normalized_data", JSONB, nullable=True),
        sa.Column(
            "status",
            sa.Enum("VALID", "REVIEW", "FAILED", name="supplier_product_status", create_type=False),
            nullable=False,
        ),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("import_job_id", "source_record_key", name="uq_import_source_record"),
    )
    op.create_index(
        "ix_supplier_products_job_status",
        "supplier_products",
        ["import_job_id", "status"],
    )
    op.create_index(
        "ix_supplier_products_tenant",
        "supplier_products",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_supplier_products_tenant", table_name="supplier_products")
    op.drop_index("ix_supplier_products_job_status", table_name="supplier_products")
    op.drop_table("supplier_products")
    op.drop_index("ix_mapping_profiles_tenant_supplier", table_name="supplier_mapping_profiles")
    op.drop_table("supplier_mapping_profiles")
    op.drop_column("import_jobs", "error_summary")
    op.drop_column("import_jobs", "completed_at")
    op.drop_column("import_jobs", "started_at")
    op.drop_column("import_jobs", "failed_rows")
    op.drop_column("import_jobs", "review_rows")
    op.drop_column("import_jobs", "valid_rows")
    op.drop_column("import_jobs", "mapping_version")
    op.execute("DROP TYPE IF EXISTS supplier_product_status")
