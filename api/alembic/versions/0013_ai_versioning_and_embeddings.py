"""Add AI/embedding versioning columns, match feature scores, and current-match uniqueness

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-03

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("canonical_products", sa.Column("embedding_model", sa.String(length=100), nullable=True))
    op.add_column("canonical_products", sa.Column("embedding_version", sa.String(length=50), nullable=True))

    op.add_column("enrichment_runs", sa.Column("embedding_model", sa.String(length=100), nullable=True))
    op.add_column(
        "enrichment_runs", sa.Column("matching_algorithm_version", sa.String(length=50), nullable=True)
    )
    op.create_index(
        "ix_enrichment_runs_cache_lookup",
        "enrichment_runs",
        ["tenant_id", "input_hash", "model_name", "prompt_version", "schema_version", "status"],
    )

    op.add_column("product_matches", sa.Column("feature_scores", JSONB(), nullable=True))
    op.add_column(
        "product_matches",
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index(
        "uq_product_matches_current",
        "product_matches",
        ["tenant_id", "supplier_product_id"],
        unique=True,
        postgresql_where=sa.text("is_current IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index("uq_product_matches_current", table_name="product_matches")
    op.drop_column("product_matches", "is_current")
    op.drop_column("product_matches", "feature_scores")

    op.drop_index("ix_enrichment_runs_cache_lookup", table_name="enrichment_runs")
    op.drop_column("enrichment_runs", "matching_algorithm_version")
    op.drop_column("enrichment_runs", "embedding_model")

    op.drop_column("canonical_products", "embedding_version")
    op.drop_column("canonical_products", "embedding_model")
