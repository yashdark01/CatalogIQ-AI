"""Phase 3 & 4: canonical products, identifiers, offers, matches, enrichment runs, review tasks

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "canonical_products",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("canonical_title", sa.Text(), nullable=False),
        sa.Column("brand", sa.String(255), nullable=True),
        sa.Column("model", sa.String(255), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category_path", sa.String(512), nullable=True),
        sa.Column("attributes", JSONB, nullable=False, server_default="{}"),
        sa.Column("quality_score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(50), nullable=False, server_default="NEEDS_REVIEW"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_canonical_products_tenant", "canonical_products", ["tenant_id"])

    op.create_table(
        "product_identifiers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("canonical_product_id", sa.String(36), sa.ForeignKey("canonical_products.id"), nullable=False),
        sa.Column("identifier_type", sa.String(50), nullable=False),
        sa.Column("identifier_value", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "identifier_type", "identifier_value", name="uq_tenant_identifier"),
    )

    op.create_table(
        "supplier_offers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("supplier_product_id", sa.String(36), sa.ForeignKey("supplier_products.id"), nullable=False),
        sa.Column("canonical_product_id", sa.String(36), sa.ForeignKey("canonical_products.id"), nullable=True),
        sa.Column("supplier_sku", sa.String(150), nullable=True),
        sa.Column("price", sa.Numeric(18, 4), nullable=True),
        sa.Column("currency", sa.String(10), nullable=True),
        sa.Column("availability", sa.String(50), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="supplier_offers_currency_iso"),
        sa.UniqueConstraint("supplier_product_id", name="uq_offer_supplier_product"),
    )
    op.create_index("ix_supplier_offers_tenant_canonical", "supplier_offers", ["tenant_id", "canonical_product_id"])

    op.create_table(
        "product_matches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_product_id", sa.String(36), sa.ForeignKey("supplier_products.id"), nullable=False),
        sa.Column("canonical_product_id", sa.String(36), sa.ForeignKey("canonical_products.id"), nullable=True),
        sa.Column("score", sa.Numeric(5, 4), nullable=True),
        sa.Column("decision", sa.String(50), nullable=False),
        sa.Column("evidence", JSONB, nullable=False, server_default="[]"),
        sa.Column("algorithm_version", sa.String(50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("score IS NULL OR (score >= 0 AND score <= 1)", name="product_matches_score_range"),
    )

    op.create_table(
        "enrichment_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_product_id", sa.String(36), sa.ForeignKey("supplier_products.id"), nullable=False),
        sa.Column("model_name", sa.String(150), nullable=False),
        sa.Column("prompt_version", sa.String(50), nullable=False),
        sa.Column("schema_version", sa.String(50), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("output", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_enrichment_runs_lookup", "enrichment_runs", ["tenant_id", "input_hash", "model_name"])

    op.create_table(
        "review_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_product_id", sa.String(36), sa.ForeignKey("supplier_products.id"), nullable=False),
        sa.Column("canonical_product_id", sa.String(36), sa.ForeignKey("canonical_products.id"), nullable=True),
        sa.Column("status", sa.String(50), nullable=False, server_default="PENDING"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(50), nullable=True),
        sa.Column("resolved_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_review_tasks_tenant_status", "review_tasks", ["tenant_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_review_tasks_tenant_status", table_name="review_tasks")
    op.drop_table("review_tasks")
    op.drop_index("ix_enrichment_runs_lookup", table_name="enrichment_runs")
    op.drop_table("enrichment_runs")
    op.drop_table("product_matches")
    op.drop_index("ix_supplier_offers_tenant_canonical", table_name="supplier_offers")
    op.drop_table("supplier_offers")
    op.drop_table("product_identifiers")
    op.drop_index("ix_canonical_products_tenant", table_name="canonical_products")
    op.drop_table("canonical_products")
