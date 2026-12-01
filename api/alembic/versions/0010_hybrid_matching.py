"""Add hybrid matching indexes (pg_trgm + pgvector embedding column)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-01

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_canonical_products_title_trgm "
        "ON canonical_products USING gin (canonical_title gin_trgm_ops)"
    )
    op.execute(
        """
        DO $$
        BEGIN
            CREATE EXTENSION IF NOT EXISTS vector;
            ALTER TABLE canonical_products ADD COLUMN IF NOT EXISTS embedding vector(384);
            CREATE INDEX IF NOT EXISTS ix_canonical_products_embedding_hnsw
                ON canonical_products USING hnsw (embedding vector_cosine_ops);
        EXCEPTION WHEN OTHERS THEN
            ALTER TABLE canonical_products ADD COLUMN IF NOT EXISTS embedding jsonb;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_canonical_products_embedding_hnsw")
    op.execute("DROP INDEX IF EXISTS ix_canonical_products_title_trgm")
    op.drop_column("canonical_products", "embedding")
