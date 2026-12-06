"""Scheduled HTTP/HTTPS supplier feed puller with DNS-pinned SSRF protection and non-blocking claims."""
from __future__ import annotations

import ipaddress
import logging
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable
from urllib.parse import urljoin, urlparse, urlunparse

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.core.metrics import FEED_SYNC_LAST_SUCCESS_TIMESTAMP, FEED_SYNC_RUNS_TOTAL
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
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_MAX_REDIRECTS = 3
_CLAIM_LEASE_MINUTES = 5


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_disallowed_ip(ip.ipv4_mapped)
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return False


def resolve_and_validate_feed_url(
    url: str,
    *,
    allow_unresolved: bool | None = None,
) -> tuple[str, list[str], int, str]:
    """Validate feed URL and resolve DNS once, rejecting local/private/CGNAT/link-local targets."""
    clean = url.strip()
    parsed = urlparse(clean)
    is_prod = settings.ENV.lower() == "production"
    allowed_schemes = {"https"} if is_prod else {"http", "https"}
    scheme = parsed.scheme.lower()
    if scheme not in allowed_schemes or not parsed.hostname:
        raise ValueError(f"Unsupported or invalid feed URL scheme '{parsed.scheme}'")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Feed URL must not embed credentials")

    port = parsed.port or (443 if scheme == "https" else 80)
    allowed_ports = {443} if is_prod else {80, 443}
    if port not in allowed_ports:
        raise ValueError(f"Unsupported feed URL port '{port}'")

    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal")):
        raise ValueError("Feed URL cannot target local/internal hostnames")

    if allow_unresolved is None:
        allow_unresolved = not is_prod

    resolved_ips: list[str] = []
    # Check if host itself is already an IP literal
    try:
        literal_ip = ipaddress.ip_address(host)
        if _is_disallowed_ip(literal_ip):
            raise ValueError(f"Feed URL targets non-public IP address '{literal_ip}'")
        resolved_ips = [str(literal_ip)]
    except ValueError as exc:
        if "non-public" in str(exc):
            raise
        try:
            addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as gai_exc:
            if not allow_unresolved:
                raise ValueError(f"Unable to resolve feed hostname '{host}': {gai_exc}") from gai_exc
            addr_infos = []

        for ai in addr_infos:
            raw_ip = str(ai[4][0]).split("%", 1)[0]
            try:
                ip = ipaddress.ip_address(raw_ip)
            except ValueError:
                continue
            if _is_disallowed_ip(ip):
                raise ValueError(f"Feed URL resolves to non-public IP address '{ip}'") from None
            ip_s = str(ip)
            if ip_s not in resolved_ips:
                resolved_ips.append(ip_s)

        if not resolved_ips and not allow_unresolved:
            raise ValueError(f"Feed hostname '{host}' returned no valid public IP addresses") from None

    return clean, resolved_ips, port, host


def validate_feed_url(url: str) -> str:
    """Validate feed URL scheme, ports, credentials, and resolved public IP addresses."""
    clean, _ips, _port, _host = resolve_and_validate_feed_url(url)
    return clean


async def _default_fetch_bytes(url: str, max_bytes: int) -> bytes:
    """Fetch feed bytes using DNS-pinned IP connections and manual redirect validation."""
    current_url = url
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
        for _hop in range(_MAX_REDIRECTS + 1):
            clean, ips, port, host = resolve_and_validate_feed_url(
                current_url, allow_unresolved=False
            )
            parsed = urlparse(clean)
            target_ip = ips[0]
            ip_netloc = f"[{target_ip}]" if ":" in target_ip else target_ip
            if (parsed.scheme == "https" and port != 443) or (parsed.scheme == "http" and port != 80):
                ip_netloc = f"{ip_netloc}:{port}"
            pinned_url = urlunparse(parsed._replace(netloc=ip_netloc))
            headers = {"Host": parsed.netloc}
            extensions = {"sni_hostname": host} if parsed.scheme == "https" else {}

            async with client.stream("GET", pinned_url, headers=headers, extensions=extensions) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    loc = resp.headers.get("location")
                    if not loc:
                        raise ValueError("Redirect response missing Location header")
                    current_url = urljoin(clean, loc)
                    continue
                resp.raise_for_status()
                buf = bytearray()
                async for chunk in resp.aiter_bytes(65536):
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise ValueError(f"Feed payload exceeds {max_bytes} bytes")
                return bytes(buf)
    raise ValueError(f"Exceeded maximum redirects ({_MAX_REDIRECTS})")


async def sync_due_supplier_feeds(
    session_factory: async_sessionmaker | None = None,
    fetcher: Callable[[str, int], Awaitable[bytes]] | None = None,
) -> int:
    """Claim due feeds in a short TX, fetch/upload outside DB locks, then persist in a short TX."""
    Session = session_factory or AsyncSessionLocal
    fetch_fn = fetcher or _default_fetch_bytes
    now = datetime.now(timezone.utc)
    claim_token = uuid.uuid4().hex
    claim_expiry = now + timedelta(minutes=_CLAIM_LEASE_MINUTES)
    claimed_items: list[dict] = []

    # Short TX 1: Claim due schedules and commit immediately so row locks never span network I/O
    async with Session() as db:
        schedules = (
            await db.execute(
                select(SupplierFeedSchedule)
                .where(
                    SupplierFeedSchedule.is_enabled.is_(True),
                    SupplierFeedSchedule.next_run_at <= now,
                    (
                        SupplierFeedSchedule.claimed_until.is_(None)
                        | (SupplierFeedSchedule.claimed_until < now)
                    ),
                )
                .order_by(SupplierFeedSchedule.next_run_at.asc())
                .limit(20)
                .with_for_update(skip_locked=True)
            )
        ).scalars().all()

        for sched in schedules:
            sched.claim_token = claim_token
            sched.claimed_until = claim_expiry
            sched.last_run_at = now
            sched.next_run_at = now + timedelta(minutes=max(5, int(sched.interval_minutes or 60)))
            claimed_items.append(
                {
                    "id": sched.id,
                    "tenant_id": sched.tenant_id,
                    "supplier_id": sched.supplier_id,
                    "created_by": sched.created_by,
                    "feed_url": sched.feed_url,
                    "format": sched.format,
                    "last_checksum": sched.last_checksum,
                }
            )
        await db.commit()

    if not claimed_items:
        return 0

    enqueued = 0
    for item in claimed_items:
        sid = item["id"]
        status_val = "ERROR"
        err_val: str | None = None
        new_checksum: str | None = None
        source_key = ""
        ct = "text/csv"
        ext = "csv"
        byte_size = 0
        idem_key = ""
        should_create_job = False

        # Phase 2: Network fetch & S3/MinIO upload completely outside DB transactions
        try:
            validate_feed_url(item["feed_url"])
            data = await fetch_fn(item["feed_url"], settings.MAX_UPLOAD_BYTES)
            if not data:
                status_val = "EMPTY"
                err_val = "Remote feed returned 0 bytes"
                FEED_SYNC_RUNS_TOTAL.labels("empty").inc()
            else:
                checksum = sha256_hex(data)
                if item["last_checksum"] == checksum:
                    status_val = "UNCHANGED"
                    err_val = None
                    FEED_SYNC_RUNS_TOTAL.labels("unchanged").inc()
                    FEED_SYNC_LAST_SUCCESS_TIMESTAMP.set(datetime.now(timezone.utc).timestamp())
                else:
                    idem_key = f"feed-{sid}-{checksum[:16]}"
                    fmt = (item["format"] or "csv").lower()
                    ext = fmt if fmt in _CONTENT_TYPE_BY_FMT else "csv"
                    ct = _CONTENT_TYPE_BY_FMT[ext]
                    source_key = (
                        f"tenants/{item['tenant_id']}/suppliers/{item['supplier_id']}/imports/{idem_key}/source"
                    )
                    await put_object(source_key, data, ct)
                    new_checksum = checksum
                    byte_size = len(data)
                    status_val = "QUEUED"
                    err_val = None
                    should_create_job = True
        except Exception as exc:
            status_val = "ERROR"
            err_val = f"{type(exc).__name__}: {exc}"[:1000]
            FEED_SYNC_RUNS_TOTAL.labels("error").inc()
            logger.warning("Feed sync failed for %s: %s", sid, exc)

        # Short TX 3: Persist outcome and release claim (matching claim_token)
        async with Session() as db:
            sched = (
                await db.execute(
                    select(SupplierFeedSchedule).where(
                        SupplierFeedSchedule.id == sid,
                        SupplierFeedSchedule.claim_token == claim_token,
                    )
                )
            ).scalar_one_or_none()
            if sched is None:
                continue

            if should_create_job and new_checksum:
                existing_job = (
                    await db.execute(
                        select(ImportJob).where(
                            ImportJob.tenant_id == item["tenant_id"],
                            ImportJob.idempotency_key == idem_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing_job is None:
                    job = ImportJob(
                        tenant_id=item["tenant_id"],
                        supplier_id=item["supplier_id"],
                        created_by=item["created_by"],
                        status="QUEUED",
                        source_key=source_key,
                        checksum=new_checksum,
                        filename=f"scheduled_feed_{sid[:8]}.{ext}",
                        content_type=ct,
                        byte_size=byte_size,
                        idempotency_key=idem_key,
                    )
                    try:
                        db.add(job)
                        await db.flush()
                        outbox_enqueue_import(db, job.id, item["tenant_id"])
                        enqueued += 1
                        FEED_SYNC_RUNS_TOTAL.labels("queued").inc()
                        FEED_SYNC_LAST_SUCCESS_TIMESTAMP.set(datetime.now(timezone.utc).timestamp())
                    except IntegrityError:
                        await db.rollback()
                        sched = (
                            await db.execute(
                                select(SupplierFeedSchedule).where(
                                    SupplierFeedSchedule.id == sid,
                                    SupplierFeedSchedule.claim_token == claim_token,
                                )
                            )
                        ).scalar_one_or_none()
                        if sched is None:
                            continue
                sched.last_checksum = new_checksum

            sched.last_status = status_val
            sched.last_error = err_val
            sched.claim_token = None
            sched.claimed_until = None
            await db.commit()

    if enqueued:
        await publish_pending_outbox_batch(session_factory=Session, batch_size=enqueued + 10)
    return enqueued
