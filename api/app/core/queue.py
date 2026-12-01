from __future__ import annotations

import json
from datetime import datetime, timezone

from redis.exceptions import ResponseError

from app.core.redis import get_redis

STREAM_KEY = "catalog:imports"
ENRICH_STREAM_KEY = "catalog:enrich"
PUBLISH_STREAM_KEY = "catalog:publish"
DLQ_KEY = "catalog:imports:dlq"
ENRICH_DLQ_KEY = "catalog:enrich:dlq"
PUBLISH_DLQ_KEY = "catalog:publish:dlq"
GROUP_NAME = "import_workers"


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


async def enqueue_import(import_id: str, tenant_id: str, attempt: int = 1) -> str:
    """Push an import job onto the Redis Stream."""
    r = await get_redis()
    await ensure_consumer_group()
    return await r.xadd(
        STREAM_KEY,
        {"import_id": import_id, "tenant_id": tenant_id, "attempt": str(attempt)},
    )


async def enqueue_enrichment(
    import_id: str,
    tenant_id: str,
    provider: str | None = None,
    model: str | None = None,
    attempt: int = 1,
) -> str:
    """Push an AI enrichment + matching job onto the Redis Stream."""
    r = await get_redis()
    await ensure_consumer_group()
    return await r.xadd(
        ENRICH_STREAM_KEY,
        {
            "import_id": import_id,
            "tenant_id": tenant_id,
            "provider": provider or "",
            "model": model or "",
            "attempt": str(attempt),
        },
    )


async def enqueue_publish(listing_id: str, tenant_id: str, attempt: int = 1) -> str:
    """Push a marketplace publishing job onto the Redis Stream."""
    r = await get_redis()
    await ensure_consumer_group()
    return await r.xadd(
        PUBLISH_STREAM_KEY,
        {"listing_id": listing_id, "tenant_id": tenant_id, "attempt": str(attempt)},
    )


async def send_to_dlq(
    import_id: str,
    tenant_id: str,
    error: str,
    dlq_key: str = DLQ_KEY,
) -> str:
    """Record an exhausted job in the dead-letter stream."""
    r = await get_redis()
    return await r.xadd(
        dlq_key,
        {
            "import_id": import_id,
            "tenant_id": tenant_id,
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
