"""Add composite tenant foreign keys, missing_supplier_codes, CANCEL_REQUESTED status, and query indexes

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-03

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE import_status ADD VALUE IF NOT EXISTS 'CANCEL_REQUESTED'")
    op.add_column("import_jobs", sa.Column("missing_supplier_codes", JSONB(), nullable=True))

    # Composite unique parent keys (tenant_id, id)
    op.create_unique_constraint("uq_users_tenant_id", "users", ["tenant_id", "id"])
    op.create_unique_constraint("uq_suppliers_tenant_id", "suppliers", ["tenant_id", "id"])
    op.create_unique_constraint("uq_import_jobs_tenant_id", "import_jobs", ["tenant_id", "id"])
    op.create_unique_constraint(
        "uq_mapping_profiles_tenant_id", "supplier_mapping_profiles", ["tenant_id", "id"]
    )
    op.create_unique_constraint("uq_supplier_products_tenant_id", "supplier_products", ["tenant_id", "id"])
    op.create_unique_constraint("uq_canonical_products_tenant_id", "canonical_products", ["tenant_id", "id"])

    # Composite tenant foreign keys
    op.create_foreign_key(
        "fk_membership_tenant_user",
        "supplier_memberships",
        "users",
        ["tenant_id", "user_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_membership_tenant_supplier",
        "supplier_memberships",
        "suppliers",
        ["tenant_id", "supplier_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_import_job_tenant_supplier",
        "import_jobs",
        "suppliers",
        ["tenant_id", "supplier_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_mapping_profile_tenant_supplier",
        "supplier_mapping_profiles",
        "suppliers",
        ["tenant_id", "supplier_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_supplier_product_tenant_import",
        "supplier_products",
        "import_jobs",
        ["tenant_id", "import_job_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_offer_tenant_supplier",
        "supplier_offers",
        "suppliers",
        ["tenant_id", "supplier_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_offer_tenant_supplier_product",
        "supplier_offers",
        "supplier_products",
        ["tenant_id", "supplier_product_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_review_tenant_supplier_product",
        "review_tasks",
        "supplier_products",
        ["tenant_id", "supplier_product_id"],
        ["tenant_id", "id"],
    )

    # Composite query indexes
    op.create_index(
        "ix_review_tasks_tenant_status_created",
        "review_tasks",
        ["tenant_id", "status", "created_at"],
    )
    op.create_index(
        "ix_supplier_products_tenant_supplier_created",
        "supplier_products",
        ["tenant_id", "supplier_id", "created_at"],
    )
    op.create_index(
        "ix_supplier_offers_tenant_canonical",
        "supplier_offers",
        ["tenant_id", "canonical_product_id"],
    )
    op.create_index(
        "ix_audit_events_tenant_entity_created",
        "audit_events",
        ["tenant_id", "entity_id", "created_at"],
    )
    op.create_index(
        "ix_channel_listings_tenant_status_updated",
        "channel_listings",
        ["tenant_id", "status", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_channel_listings_tenant_status_updated", table_name="channel_listings")
    op.drop_index("ix_audit_events_tenant_entity_created", table_name="audit_events")
    op.drop_index("ix_supplier_offers_tenant_canonical", table_name="supplier_offers")
    op.drop_index("ix_supplier_products_tenant_supplier_created", table_name="supplier_products")
    op.drop_index("ix_review_tasks_tenant_status_created", table_name="review_tasks")

    op.drop_constraint("fk_review_tenant_supplier_product", "review_tasks", type_="foreignkey")
    op.drop_constraint("fk_offer_tenant_supplier_product", "supplier_offers", type_="foreignkey")
    op.drop_constraint("fk_offer_tenant_supplier", "supplier_offers", type_="foreignkey")
    op.drop_constraint("fk_supplier_product_tenant_import", "supplier_products", type_="foreignkey")
    op.drop_constraint("fk_mapping_profile_tenant_supplier", "supplier_mapping_profiles", type_="foreignkey")
    op.drop_constraint("fk_import_job_tenant_supplier", "import_jobs", type_="foreignkey")
    op.drop_constraint("fk_membership_tenant_supplier", "supplier_memberships", type_="foreignkey")
    op.drop_constraint("fk_membership_tenant_user", "supplier_memberships", type_="foreignkey")

    op.drop_constraint("uq_canonical_products_tenant_id", "canonical_products", type_="unique")
    op.drop_constraint("uq_supplier_products_tenant_id", "supplier_products", type_="unique")
    op.drop_constraint("uq_mapping_profiles_tenant_id", "supplier_mapping_profiles", type_="unique")
    op.drop_constraint("uq_import_jobs_tenant_id", "import_jobs", type_="unique")
    op.drop_constraint("uq_suppliers_tenant_id", "suppliers", type_="unique")
    op.drop_constraint("uq_users_tenant_id", "users", type_="unique")

    op.drop_column("import_jobs", "missing_supplier_codes")
