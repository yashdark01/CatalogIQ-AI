"""Scheduled HTTP/HTTPS supplier feed puller with SSRF protection and change detection."""
from __future__ import annotations

import ipaddress
import logging
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.core.queue import outbox_enqueue_import, publish_pending_outbox_batch
from app.core.security import sha256_hex
from app.core.storage import put_object
from app.models import ImportJob, SupplierFeedSchedule

logger = logging.getLogger("catalogiq.feed_sync")

_CONTENT_TYPE_BY_FMT = {
    "csv": "text/csv",
    "json": "application/json",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def validate_feed_url(url: str) -> str:
    """Validate feed URL scheme and reject private/loopback/link-local SSRF targets."""
    parsed = urlparse(url.strip())
    allowed_schemes = {"https"} if settings.ENV.lower() == "production" else {"http", "https"}
    if parsed.scheme.lower() not in allowed_schemes or not parsed.hostname:
        raise ValueError(f"Unsupported or invalid feed URL scheme '{parsed.scheme}'")

    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError("Feed URL cannot target local/internal hostnames")

    try:
        addr_infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror:
        # Defer resolution errors if DNS is offline during unit tests, but still reject raw private IPs
        addr_infos = []

    raw_ips = [ai[4][0] for ai in addr_infos] or [host]
    for ip_str in raw_ips:
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            raise ValueError(f"Feed URL resolves to non-public IP address '{ip}'")
    return url.strip()


async def _default_fetch_bytes(url: str, max_bytes: int) -> bytes:
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            buf = bytearray()
            async for chunk in resp.aiter_bytes(65536):
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise ValueError(f"Feed payload exceeds {max_bytes} bytes")
            return bytes(buf)


async def sync_due_supplier_feeds(
    session_factory: async_sessionmaker | None = None,
    fetcher: Callable[[str, int], Awaitable[bytes]] | None = None,
) -> int:
    """Poll enabled SupplierFeedSchedule rows that are due and enqueue changed feeds."""
    Session = session_factory or AsyncSessionLocal
    fetch_fn = fetcher or _default_fetch_bytes
    now = datetime.now(timezone.utc)
    enqueued = 0

    async with Session() as db:
        schedules = (
            await db.execute(
                select(SupplierFeedSchedule)
                .where(
                    SupplierFeedSchedule.is_enabled.is_(True),
                    SupplierFeedSchedule.next_run_at <= now,
                )
                .order_by(SupplierFeedSchedule.next_run_at.asc())
                .limit(20)
                .with_for_update(skip_locked=True)
            )
        ).scalars().all()

        for sched in schedules:
            sched.last_run_at = now
            sched.next_run_at = now + timedelta(minutes=max(5, int(sched.interval_minutes or 60)))
            try:
                validate_feed_url(sched.feed_url)
                data = await fetch_fn(sched.feed_url, settings.MAX_UPLOAD_BYTES)
                if not data:
                    sched.last_status = "EMPTY"
                    sched.last_error = "Remote feed returned 0 bytes"
                    continue
                checksum = sha256_hex(data)
                if sched.last_checksum == checksum:
                    sched.last_status = "UNCHANGED"
                    sched.last_error = None
                    continue

                idem_key = f"feed-{sched.id}-{checksum[:16]}"
                ext = sched.format.lower() if sched.format.lower() in _CONTENT_TYPE_BY_FMT else "csv"
                ct = _CONTENT_TYPE_BY_FMT[ext]
                source_key = f"tenants/{sched.tenant_id}/suppliers/{sched.supplier_id}/imports/{idem_key}/source"
                await put_object(source_key, data, ct)

                job = ImportJob(
                    tenant_id=sched.tenant_id,
                    supplier_id=sched.supplier_id,
                    created_by=sched.created_by,
                    status="QUEUED",
                    source_key=source_key,
                    checksum=checksum,
                    filename=f"scheduled_feed_{sched.id[:8]}.{ext}",
                    content_type=ct,
                    byte_size=len(data),
                    idempotency_key=idem_key,
                )
                db.add(job)
                await db.flush()
                outbox_enqueue_import(db, job.id, sched.tenant_id)
                sched.last_checksum = checksum
                sched.last_status = "QUEUED"
                sched.last_error = None
                enqueued += 1
            except Exception as exc:
                sched.last_status = "ERROR"
                sched.last_error = f"{type(exc).__name__}: {exc}"[:1000]
                logger.warning("Feed sync failed for %s: %s", sched.id, exc)
        await db.commit()

    if enqueued:
        await publish_pending_outbox_batch(session_factory=Session, batch_size=enqueued + 10)
    return enqueued
