from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from redis.exceptions import ResponseError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import AsyncSessionLocal
from app.core.redis import get_redis
from app.core.storage import delete_object
from app.models import OutboxEvent, ProcessedEvent

logger = logging.getLogger("catalogiq.queue")

STREAM_KEY = "catalog:imports"
ENRICH_STREAM_KEY = "catalog:enrich"
PUBLISH_STREAM_KEY = "catalog:publish"
DLQ_KEY = "catalog:imports:dlq"
ENRICH_DLQ_KEY = "catalog:enrich:dlq"
PUBLISH_DLQ_KEY = "catalog:publish:dlq"
GROUP_NAME = "import_workers"
PAYLOAD_SCHEMA_VERSION = "1"
MAX_OUTBOX_ATTEMPTS = 10


def import_events_channel(import_id: str) -> str:
    """Return the Redis Pub/Sub channel name for an import job's live updates."""
    return f"import:events:{import_id}"


async def ensure_consumer_group() -> None:
    """Create the Redis Stream consumer groups if they do not already exist."""
    r = await get_redis()
    for key in (STREAM_KEY, ENRICH_STREAM_KEY, PUBLISH_STREAM_KEY):
        try:
            await r.xgroup_create(key, GROUP_NAME, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise


async def enqueue_import(
    import_id: str,
    tenant_id: str,
    attempt: int = 1,
    event_id: str | None = None,
    defer_count: int = 0,
    correlation_id: str = "",
) -> str:
    """Push an import job onto the Redis Stream."""
    r = await get_redis()
    await ensure_consumer_group()
    return await r.xadd(
        STREAM_KEY,
        {
            "event_id": event_id or str(uuid.uuid4()),
            "import_id": import_id,
            "tenant_id": tenant_id,
            "attempt": str(attempt),
            "defer_count": str(defer_count),
            "correlation_id": correlation_id,
            "schema_version": PAYLOAD_SCHEMA_VERSION,
        },
    )


async def enqueue_enrichment(
    import_id: str,
    tenant_id: str,
    provider: str | None = None,
    model: str | None = None,
    attempt: int = 1,
    event_id: str | None = None,
    defer_count: int = 0,
    correlation_id: str = "",
) -> str:
    """Push an AI enrichment + matching job onto the Redis Stream."""
    r = await get_redis()
    await ensure_consumer_group()
    return await r.xadd(
        ENRICH_STREAM_KEY,
        {
            "event_id": event_id or str(uuid.uuid4()),
            "import_id": import_id,
            "tenant_id": tenant_id,
            "provider": provider or "",
            "model": model or "",
            "attempt": str(attempt),
            "defer_count": str(defer_count),
            "correlation_id": correlation_id,
            "schema_version": PAYLOAD_SCHEMA_VERSION,
        },
    )


async def enqueue_publish(
    listing_id: str,
    tenant_id: str,
    attempt: int = 1,
    event_id: str | None = None,
    defer_count: int = 0,
    correlation_id: str = "",
) -> str:
    """Push a marketplace publishing job onto the Redis Stream."""
    r = await get_redis()
    await ensure_consumer_group()
    return await r.xadd(
        PUBLISH_STREAM_KEY,
        {
            "event_id": event_id or str(uuid.uuid4()),
            "listing_id": listing_id,
            "tenant_id": tenant_id,
            "attempt": str(attempt),
            "defer_count": str(defer_count),
            "correlation_id": correlation_id,
            "schema_version": PAYLOAD_SCHEMA_VERSION,
        },
    )


def add_outbox_event(
    db: AsyncSession,
    *,
    tenant_id: str,
    aggregate_type: str,
    aggregate_id: str,
    stream_key: str,
    payload: dict[str, Any],
) -> OutboxEvent:
    """Insert an OutboxEvent in the caller's active DB transaction."""
    ev = OutboxEvent(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        stream_key=stream_key,
        payload=payload,
        status="PENDING",
    )
    db.add(ev)
    return ev


def outbox_enqueue_import(
    db: AsyncSession,
    import_id: str,
    tenant_id: str,
    attempt: int = 1,
    correlation_id: str = "",
) -> OutboxEvent:
    return add_outbox_event(
        db,
        tenant_id=tenant_id,
        aggregate_type="import_job",
        aggregate_id=import_id,
        stream_key=STREAM_KEY,
        payload={
            "import_id": import_id,
            "tenant_id": tenant_id,
            "attempt": str(attempt),
            "correlation_id": correlation_id,
        },
    )


def outbox_enqueue_enrichment(
    db: AsyncSession,
    import_id: str,
    tenant_id: str,
    provider: str | None = None,
    model: str | None = None,
    attempt: int = 1,
    correlation_id: str = "",
) -> OutboxEvent:
    return add_outbox_event(
        db,
        tenant_id=tenant_id,
        aggregate_type="enrichment",
        aggregate_id=import_id,
        stream_key=ENRICH_STREAM_KEY,
        payload={
            "import_id": import_id,
            "tenant_id": tenant_id,
            "provider": provider or "",
            "model": model or "",
            "attempt": str(attempt),
            "correlation_id": correlation_id,
        },
    )


def outbox_enqueue_publish(
    db: AsyncSession,
    listing_id: str,
    tenant_id: str,
    attempt: int = 1,
    correlation_id: str = "",
) -> OutboxEvent:
    return add_outbox_event(
        db,
        tenant_id=tenant_id,
        aggregate_type="channel_listing",
        aggregate_id=listing_id,
        stream_key=PUBLISH_STREAM_KEY,
        payload={
            "listing_id": listing_id,
            "tenant_id": tenant_id,
            "attempt": str(attempt),
            "correlation_id": correlation_id,
        },
    )


async def claim_processed_event(
    db: AsyncSession,
    *,
    tenant_id: str,
    consumer_group: str,
    event_id: str,
    aggregate_type: str,
    aggregate_id: str,
) -> bool:
    """Record event_id atomically; returns True if newly claimed, False if already processed."""
    if not event_id:
        return True
    stmt = (
        pg_insert(ProcessedEvent)
        .values(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            consumer_group=consumer_group,
            event_id=event_id,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            created_at=datetime.now(timezone.utc),
        )
        .on_conflict_do_nothing(constraint="uq_processed_consumer_event")
    )
    res = await db.execute(stmt)
    return bool(res.rowcount and res.rowcount > 0)


def outbox_enqueue_storage_delete(
    db: AsyncSession,
    tenant_id: str,
    aggregate_id: str,
    source_key: str,
) -> OutboxEvent:
    return add_outbox_event(
        db,
        tenant_id=tenant_id,
        aggregate_type="storage_delete",
        aggregate_id=aggregate_id,
        stream_key="",
        payload={"source_key": source_key},
    )


async def publish_pending_outbox_batch(
    session_factory: async_sessionmaker | None = None,
    batch_size: int = 50,
) -> int:
    """Dispatch pending outbox events to Redis Streams / storage with FOR UPDATE SKIP LOCKED."""
    Session = session_factory or AsyncSessionLocal
    now = datetime.now(timezone.utc)
    published_count = 0
    async with Session() as db:
        res = await db.execute(
            select(OutboxEvent)
            .where(
                OutboxEvent.status == "PENDING",
                OutboxEvent.next_attempt_at <= now,
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        events = list(res.scalars().all())
        if not events:
            return 0

        for ev in events:
            try:
                if ev.aggregate_type == "storage_delete":
                    source_key = (ev.payload or {}).get("source_key")
                    if source_key:
                        await delete_object(source_key)
                else:
                    r = await get_redis()
                    await ensure_consumer_group()
                    fields = {k: str(v) for k, v in (ev.payload or {}).items()}
                    fields["event_id"] = ev.id
                    fields["schema_version"] = PAYLOAD_SCHEMA_VERSION
                    await r.xadd(ev.stream_key, fields)
                ev.status = "PUBLISHED"
                ev.published_at = datetime.now(timezone.utc)
                ev.last_error = None
                published_count += 1
            except Exception as exc:
                ev.attempts += 1
                ev.last_error = f"{type(exc).__name__}: {exc}"[:1000]
                if ev.attempts >= MAX_OUTBOX_ATTEMPTS:
                    ev.status = "FAILED"
                else:
                    delay_s = min(60, 2 ** min(ev.attempts, 6))
                    ev.next_attempt_at = datetime.now(timezone.utc) + timedelta(seconds=delay_s)
        await db.commit()
    return published_count


async def flush_outbox_best_effort(session_factory: async_sessionmaker | None = None) -> int:
    """Best-effort immediate outbox flush after API commit; never fails the HTTP response."""
    try:
        return await publish_pending_outbox_batch(session_factory=session_factory, batch_size=25)
    except Exception as exc:
        logger.warning("Best-effort outbox flush deferred to worker (%s: %s)", type(exc).__name__, exc)
        return 0


async def send_to_dlq(
    import_id: str,
    tenant_id: str,
    error: str,
    dlq_key: str = DLQ_KEY,
    *,
    stream_msg_id: str = "",
    attempt: int = 1,
    error_class: str = "Error",
    correlation_id: str = "",
    last_state: str = "",
    payload: dict[str, Any] | None = None,
) -> str:
    """Record an exhausted job in the dead-letter stream with replay context."""
    r = await get_redis()
    return await r.xadd(
        dlq_key,
        {
            "import_id": import_id,
            "aggregate_id": import_id,
            "tenant_id": tenant_id,
            "stream_msg_id": stream_msg_id,
            "attempt": str(attempt),
            "error_class": error_class,
            "correlation_id": correlation_id,
            "last_state": last_state,
            "payload_schema_version": PAYLOAD_SCHEMA_VERSION,
            "payload": json.dumps(payload or {}, default=str),
            "error": error[:1000],
            "failed_at": datetime.now(timezone.utc).isoformat(),
        },
    )


async def publish_import_event(import_id: str, payload: dict) -> None:
    """Publish a workflow step or progress event for SSE subscribers."""
    r = await get_redis()
    event = {
        "import_id": import_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    await r.publish(import_events_channel(import_id), json.dumps(event))
