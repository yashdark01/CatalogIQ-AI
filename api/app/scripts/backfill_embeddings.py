"""Backfill canonical product embeddings when embedding model or version changes."""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.embeddings import (
    EMBEDDING_VERSION,
    build_product_embedding_text,
    embed_texts_batch_with_meta,
    get_active_embedding_model_tag,
    warmup_embedder,
)
from app.core.db import AsyncSessionLocal
from app.models import CanonicalProduct

logger = logging.getLogger("catalogiq.backfill_embeddings")


async def backfill_canonical_embeddings(
    session_factory: async_sessionmaker | None = None,
    batch_size: int = 100,
) -> int:
    Session = session_factory or AsyncSessionLocal
    active_tag = warmup_embedder()
    if active_tag == "unavailable":
        raise RuntimeError("No embedding model available for backfill.")

    updated = 0
    async with Session() as db:
        while True:
            res = await db.execute(
                select(CanonicalProduct)
                .where(
                    or_(
                        CanonicalProduct.embedding.is_(None),
                        CanonicalProduct.embedding_model.is_(None),
                        CanonicalProduct.embedding_model != active_tag,
                        CanonicalProduct.embedding_version != EMBEDDING_VERSION,
                    )
                )
                .order_by(CanonicalProduct.created_at.asc())
                .limit(batch_size)
            )
            rows = list(res.scalars().all())
            if not rows:
                break
            texts = [
                build_product_embedding_text(
                    r.canonical_title,
                    brand=r.brand,
                    model=r.model,
                    attributes=r.attributes or {},
                )
                for r in rows
            ]
            vecs, tag = await embed_texts_batch_with_meta(texts)
            if tag == "unavailable":
                raise RuntimeError("Embedding inference failed during backfill.")
            for row, vec in zip(rows, vecs, strict=False):
                row.embedding = vec
                row.embedding_model = tag
                row.embedding_version = EMBEDDING_VERSION
                updated += 1
            await db.commit()
    logger.info("Backfilled %d canonical product embeddings with model=%s", updated, get_active_embedding_model_tag())
    return updated


if __name__ == "__main__":
    count = asyncio.run(backfill_canonical_embeddings())
    print(f"Backfilled {count} canonical product embeddings.")
