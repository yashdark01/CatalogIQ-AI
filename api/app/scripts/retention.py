"""Data lifecycle retention worker for purging expired import source files."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.db import AsyncSessionLocal
from app.core.queue import outbox_enqueue_storage_delete, publish_pending_outbox_batch
from app.models import AuditEvent, ImportJob, Tenant

logger = logging.getLogger("catalogiq.retention")


async def purge_expired_source_objects(
    session_factory: async_sessionmaker | None = None,
) -> int:
    """Queue S3 deletion for terminal import source files older than tenant retention window."""
    Session = session_factory or AsyncSessionLocal
    purged = 0
    now = datetime.now(timezone.utc)
    async with Session() as db:
        tenants = (await db.execute(select(Tenant))).scalars().all()
        for t in tenants:
            cutoff = now - timedelta(days=max(1, int(t.source_retention_days or 90)))
            jobs = (
                await db.execute(
                    select(ImportJob).where(
                        ImportJob.tenant_id == t.id,
                        ImportJob.source_key != "",
                        ImportJob.status.in_(["COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "CANCELLED", "DONE"]),
                        ImportJob.created_at < cutoff,
                    )
                )
            ).scalars().all()
            for job in jobs:
                outbox_enqueue_storage_delete(db, t.id, job.id, job.source_key)
                db.add(
                    AuditEvent(
                        tenant_id=t.id,
                        entity_type="import_job",
                        entity_id=job.id,
                        action="SOURCE_RETENTION_PURGED",
                        before_data={"source_key": job.source_key},
                    )
                )
                job.source_key = ""
                purged += 1
        if purged:
            await db.commit()
    if purged:
        await publish_pending_outbox_batch(session_factory=Session, batch_size=purged + 10)
    logger.info("Retention pass purged %d expired import source object(s).", purged)
    return purged


if __name__ == "__main__":
    count = asyncio.run(purge_expired_source_objects())
    print(f"Purged {count} expired import source object(s).")
