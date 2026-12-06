"""Add remaining composite tenant foreign keys across mapping runs, identifiers, offers, matches, enrichments, reviews, and listings

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-03

"""
from __future__ import annotations

from alembic import op

revision: str = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_mapping_run_tenant_supplier",
        "import_mapping_runs",
        "suppliers",
        ["tenant_id", "supplier_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_mapping_run_tenant_import",
        "import_mapping_runs",
        "import_jobs",
        ["tenant_id", "import_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_mapping_run_tenant_profile",
        "import_mapping_runs",
        "supplier_mapping_profiles",
        ["tenant_id", "profile_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_supplier_product_tenant_supplier",
        "supplier_products",
        "suppliers",
        ["tenant_id", "supplier_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_identifier_tenant_canonical",
        "product_identifiers",
        "canonical_products",
        ["tenant_id", "canonical_product_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_offer_tenant_canonical",
        "supplier_offers",
        "canonical_products",
        ["tenant_id", "canonical_product_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_match_tenant_supplier_product",
        "product_matches",
        "supplier_products",
        ["tenant_id", "supplier_product_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_match_tenant_canonical",
        "product_matches",
        "canonical_products",
        ["tenant_id", "canonical_product_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_enrichment_tenant_supplier_product",
        "enrichment_runs",
        "supplier_products",
        ["tenant_id", "supplier_product_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_review_tenant_canonical",
        "review_tasks",
        "canonical_products",
        ["tenant_id", "canonical_product_id"],
        ["tenant_id", "id"],
    )
    op.create_foreign_key(
        "fk_listing_tenant_canonical",
        "channel_listings",
        "canonical_products",
        ["tenant_id", "canonical_product_id"],
        ["tenant_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_listing_tenant_canonical", "channel_listings", type_="foreignkey")
    op.drop_constraint("fk_review_tenant_canonical", "review_tasks", type_="foreignkey")
    op.drop_constraint("fk_enrichment_tenant_supplier_product", "enrichment_runs", type_="foreignkey")
    op.drop_constraint("fk_match_tenant_canonical", "product_matches", type_="foreignkey")
    op.drop_constraint("fk_match_tenant_supplier_product", "product_matches", type_="foreignkey")
    op.drop_constraint("fk_offer_tenant_canonical", "supplier_offers", type_="foreignkey")
    op.drop_constraint("fk_identifier_tenant_canonical", "product_identifiers", type_="foreignkey")
    op.drop_constraint("fk_supplier_product_tenant_supplier", "supplier_products", type_="foreignkey")
    op.drop_constraint("fk_mapping_run_tenant_profile", "import_mapping_runs", type_="foreignkey")
    op.drop_constraint("fk_mapping_run_tenant_import", "import_mapping_runs", type_="foreignkey")
    op.drop_constraint("fk_mapping_run_tenant_supplier", "import_mapping_runs", type_="foreignkey")
