"""Phase D: Intelligent schema mapping profile columns & import_mapping_runs table

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "supplier_mapping_profiles",
        sa.Column("profile_name", sa.String(255), nullable=False, server_default="Default Profile"),
    )
    op.add_column(
        "supplier_mapping_profiles",
        sa.Column("source_schema", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "supplier_mapping_profiles",
        sa.Column("source_schema_fingerprint", sa.String(128), nullable=False, server_default=""),
    )
    op.add_column(
        "supplier_mapping_profiles",
        sa.Column("canonical_schema_version", sa.String(64), nullable=False, server_default="1.0"),
    )
    op.add_column(
        "supplier_mapping_profiles",
        sa.Column("status", sa.String(32), nullable=False, server_default="approved"),
    )

    op.create_table(
        "import_mapping_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=True),
        sa.Column("import_id", sa.String(36), sa.ForeignKey("import_jobs.id"), nullable=True),
        sa.Column(
            "profile_id",
            sa.String(36),
            sa.ForeignKey("supplier_mapping_profiles.id"),
            nullable=True,
        ),
        sa.Column("source_schema", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("suggestions", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("warnings", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("status", sa.String(32), nullable=False, server_default="review_required"),
        sa.Column("reviewed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("import_mapping_runs")
    op.drop_column("supplier_mapping_profiles", "status")
    op.drop_column("supplier_mapping_profiles", "canonical_schema_version")
    op.drop_column("supplier_mapping_profiles", "source_schema_fingerprint")
    op.drop_column("supplier_mapping_profiles", "source_schema")
    op.drop_column("supplier_mapping_profiles", "profile_name")
