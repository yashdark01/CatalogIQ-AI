"""Async Redis Streams worker for reliable import ingestion, AI enrichment, and publishing."""
from __future__ import annotations

import asyncio
import json
import logging
import random
import signal
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from redis.exceptions import ResponseError, TimeoutError as RedisTimeoutError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import validate_production_settings
from app.core.db import AsyncSessionLocal, engine
from app.core.metrics import (
    IMPORT_ROWS_PROCESSED_TOTAL,
    IMPORT_STAGE_DURATION_SECONDS,
    WORKER_HEARTBEAT_TIMESTAMP,
    WORKER_RETRIES_TOTAL,
)
from app.core.queue import (
    DLQ_KEY,
    ENRICH_DLQ_KEY,
    ENRICH_STREAM_KEY,
    GROUP_NAME,
    PUBLISH_DLQ_KEY,
    PUBLISH_STREAM_KEY,
    STREAM_KEY,
    claim_processed_event,
    enqueue_enrichment,
    enqueue_import,
    enqueue_publish,
    ensure_consumer_group,
    outbox_enqueue_enrichment,
    outbox_enqueue_import,
    outbox_enqueue_publish,
    publish_import_event,
    publish_pending_outbox_batch,
    send_to_dlq,
)
from app.core.redis import close_redis, get_redis
from app.core.storage import download_to_temp_file
from app.models import (
    AuditEvent,
    CanonicalProduct,
    ChannelListing,
    ImportJob,
    ProductIdentifier,
    SupplierMappingProfile,
    SupplierOffer,
    SupplierProduct,
)
from app.services.parser import FileParseError, read_stream_batches
from app.services.validation import validate_and_normalise_row

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("catalogiq.worker")

MAX_RETRIES = 3
MAX_LEASE_DEFERS = 6
BATCH_SIZE = 500
LEASE_TTL_SECONDS = 180
LEASE_RENEW_INTERVAL_SECONDS = 60
PEL_RECLAIM_IDLE_MS = 60_000
SHUTDOWN_GRACE_SECONDS = 25.0

_LUA_RENEW_LEASE = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("expire", KEYS[1], tonumber(ARGV[2]))
end
return 0
"""

_LUA_RELEASE_LEASE = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


class RetryableError(Exception):
    """Transient infrastructure/network error that should be retried with backoff."""


class PermanentJobError(Exception):
    """Non-retryable business/input error."""


class UnknownOutcomeError(RetryableError):
    """External side effect may have succeeded remotely before local commit."""


class LeaseBusyError(Exception):
    """Raised when an active worker still holds the distributed lease for an aggregate."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _backoff_with_jitter(attempt: int) -> float:
    base = float(min(60, 2**attempt))
    return base + random.uniform(0.0, min(1.0, base * 0.25))


async def _renew_lease_loop(
    redis,
    lease_key: str,
    lease_token: str,
    interval: float = LEASE_RENEW_INTERVAL_SECONDS,
    lease_lost: asyncio.Event | None = None,
) -> None:
    """Periodically extend Redis lease TTL while this worker owns the token."""
    consecutive_failures = 0
    while True:
        await asyncio.sleep(interval)
        try:
            res = await redis.eval(_LUA_RENEW_LEASE, 1, lease_key, lease_token, str(LEASE_TTL_SECONDS))
            if int(res or 0) == 0:
                logger.error("Lease ownership lost for %s; signalling abort.", lease_key)
                if lease_lost is not None:
                    lease_lost.set()
                return
            consecutive_failures = 0
        except Exception as exc:
            consecutive_failures += 1
            logger.warning("Failed to renew lease %s (%d): %s", lease_key, consecutive_failures, exc)
            if consecutive_failures >= 3 and lease_lost is not None:
                lease_lost.set()
                return


async def recover_stale_jobs(
    session_factory: async_sessionmaker | None = None,
    stale_after_seconds: int = LEASE_TTL_SECONDS,
) -> int:
    """Reset stale PROCESSING imports, ENRICHING imports, and PUBLISHING/UNKNOWN_OUTCOME listings via outbox."""
    Session = session_factory or AsyncSessionLocal
    redis = await get_redis()
    cutoff = _now() - timedelta(seconds=stale_after_seconds)
    recovered = 0
    async with Session() as db:
        # 1. Stale ingestion jobs
        res = await db.execute(
            select(ImportJob).where(
                ImportJob.status == "PROCESSING",
                (ImportJob.heartbeat_at.is_(None) | (ImportJob.heartbeat_at < cutoff)),
            )
        )
        for job in res.scalars().all():
            if not await redis.exists(f"lock:import:{job.id}"):
                job.status = "QUEUED"
                job.error_summary = "Recovered from stale worker lease; re-queued."
                outbox_enqueue_import(db, job.id, job.tenant_id)
                await db.commit()
                recovered += 1

        # 2. Stale enrichment jobs
        enr_res = await db.execute(
            select(ImportJob).where(
                ImportJob.enrichment_status == "ENRICHING",
                (
                    ImportJob.enrichment_heartbeat_at.is_(None)
                    | (ImportJob.enrichment_heartbeat_at < cutoff)
                ),
            )
        )
        for job in enr_res.scalars().all():
            if not await redis.exists(f"lease:enrich:{job.id}"):
                job.enrichment_status = "QUEUED"
                job.enrichment_error = "Recovered from stale enrichment worker lease; re-queued."
                outbox_enqueue_enrichment(db, job.id, job.tenant_id)
                await db.commit()
                recovered += 1

        # 3. Stale publishing listings
        pub_res = await db.execute(
            select(ChannelListing).where(
                ChannelListing.status.in_(["PUBLISHING", "UNKNOWN_OUTCOME"]),
                (ChannelListing.heartbeat_at.is_(None) | (ChannelListing.heartbeat_at < cutoff)),
            )
        )
        for listing in pub_res.scalars().all():
            if not await redis.exists(f"lock:publish:{listing.id}"):
                if listing.status == "PUBLISHING":
                    listing.status = "QUEUED"
                outbox_enqueue_publish(db, listing.id, listing.tenant_id)
                await db.commit()
                recovered += 1

    if recovered:
        await publish_pending_outbox_batch(session_factory=Session, batch_size=recovered + 10)
    return recovered


def _counts_payload(job: ImportJob, step: str, message: str, extra: dict | None = None) -> dict:
    payload = {
        "step": step,
        "status": job.status,
        "message": message,
        "total_rows": job.total_rows,
        "processed_rows": job.processed_rows,
        "valid_rows": job.valid_rows,
        "review_rows": job.review_rows,
        "failed_rows": job.failed_rows,
        "mapping_version": job.mapping_version,
    }
    if extra:
        payload.update(extra)
    return payload


async def process_import(
    import_id: str,
    session_factory: async_sessionmaker | None = None,
    *,
    event_id: str = "",
    correlation_id: str = "",
) -> None:
    """Process a single import job end-to-end with renewable lease, fencing token, and idempotent upserts."""
    Session = session_factory or AsyncSessionLocal
    redis = await get_redis()
    lease_key = f"lock:import:{import_id}"
    lease_token = str(uuid.uuid4())

    acquired = await redis.set(lease_key, lease_token, nx=True, ex=LEASE_TTL_SECONDS)
    if not acquired:
        logger.info("Lease already held for import %s (corr=%s); deferring.", import_id, correlation_id)
        raise LeaseBusyError(f"Lease already held for import {import_id}")

    lease_lost = asyncio.Event()
    renew_task = asyncio.create_task(
        _renew_lease_loop(redis, lease_key, lease_token, lease_lost=lease_lost)
    )
    try:
        async with Session() as db:
            res = await db.execute(select(ImportJob).where(ImportJob.id == import_id))
            job = res.scalar_one_or_none()
            if job is None or job.status in {
                "AWAITING_APPROVAL",
                "COMPLETED",
                "PARTIALLY_COMPLETED",
                "CANCELLED",
                "DONE",
            }:
                return
            if event_id and not await claim_processed_event(
                db,
                tenant_id=job.tenant_id,
                consumer_group=f"{GROUP_NAME}:import",
                event_id=event_id,
                aggregate_type="import_job",
                aggregate_id=import_id,
            ):
                await db.rollback()
                logger.info(
                    "Duplicate import delivery ignored (event_id=%s, import=%s, corr=%s).",
                    event_id,
                    import_id,
                    correlation_id,
                )
                return

            # Load active supplier mapping profile if single-supplier job
            profile = None
            if job.supplier_id:
                map_res = await db.execute(
                    select(SupplierMappingProfile)
                    .where(
                        SupplierMappingProfile.tenant_id == job.tenant_id,
                        SupplierMappingProfile.supplier_id == job.supplier_id,
                        SupplierMappingProfile.is_active.is_(True),
                    )
                    .order_by(SupplierMappingProfile.version.desc())
                    .limit(1)
                )
                profile = map_res.scalar_one_or_none()
            field_map = profile.fields if profile else None

            # Atomically bump monotonic fencing_token & mark PROCESSING
            my_token = int(job.fencing_token or 0) + 1
            fence_res = await db.execute(
                update(ImportJob)
                .where(
                    ImportJob.id == import_id,
                    ImportJob.fencing_token == int(job.fencing_token or 0),
                )
                .values(
                    fencing_token=my_token,
                    attempt_count=int(job.attempt_count or 0) + 1,
                    status="PROCESSING",
                    started_at=_now(),
                    heartbeat_at=_now(),
                    completed_at=None,
                    error_summary=None,
                    mapping_version=profile.version if profile else None,
                    total_rows=0,
                    processed_rows=0,
                    valid_rows=0,
                    review_rows=0,
                    failed_rows=0,
                    error_rows=0,
                )
            )
            if fence_res.rowcount == 0:
                await db.rollback()
                logger.info("Fencing token superseded for import %s; aborting.", import_id)
                return
            await db.commit()
            await db.refresh(job)

            await publish_import_event(
                import_id,
                _counts_payload(job, "ACQUIRING_LEASE", "Worker acquired lease and started job."),
            )
            logger.info(
                "\n┌─ [IMPORT %s] STEP: ACQUIRING_LEASE (fence=%d)\n│  File: %s (%d bytes)\n└─",
                import_id[:8],
                my_token,
                job.filename,
                job.byte_size,
            )

            spooled_file = None
            t_job_start = time.perf_counter()
            try:
                await publish_import_event(
                    import_id,
                    _counts_payload(job, "DOWNLOADING_FILE", f"Downloading {job.filename} from storage…"),
                )
                t_dl = time.perf_counter()
                try:
                    spooled_file = await download_to_temp_file(job.source_key)
                except Exception as exc:
                    raise RetryableError(f"Failed to download source file: {exc}") from exc
                finally:
                    IMPORT_STAGE_DURATION_SECONDS.labels("download").observe(time.perf_counter() - t_dl)

                await publish_import_event(
                    import_id,
                    _counts_payload(job, "PARSING_BATCH", "Parsing and validating file in batches…"),
                )

                t_parse = time.perf_counter()
                batch_num = 0
                for batch in read_stream_batches(spooled_file, job.filename, batch_size=BATCH_SIZE):
                    if lease_lost.is_set():
                        raise RetryableError("Worker lease lost during batch ingestion")
                    cur_status = (
                        await db.execute(select(ImportJob.status).where(ImportJob.id == import_id))
                    ).scalar_one_or_none()
                    if await redis.get(f"cancel:import:{import_id}") or cur_status == "CANCEL_REQUESTED":
                        job.status = "CANCELLED"
                        job.completed_at = _now()
                        job.heartbeat_at = _now()
                        job.error_summary = "Cancelled by user."
                        await db.commit()
                        await publish_import_event(
                            import_id,
                            _counts_payload(job, "CANCELLED", "Import cancelled by user."),
                        )
                        return

                    batch_num += 1
                    rows_to_upsert = []
                    b_valid = 0
                    b_review = 0
                    b_failed = 0

                    decisions = job.supplier_decisions or {}
                    for row_num, raw_row in batch:
                        row_supplier_id = job.supplier_id
                        if row_supplier_id is None:
                            code = str(
                                raw_row.get("supplier_id")
                                or raw_row.get("supplier_code")
                                or raw_row.get("supplier_name")
                                or ""
                            ).strip()
                            resolved = decisions.get(code)
                            if resolved == "SKIP" or resolved is None:
                                safe_raw = json.loads(json.dumps(raw_row, default=str))
                                rows_to_upsert.append(
                                    {
                                        "id": str(uuid.uuid4()),
                                        "tenant_id": job.tenant_id,
                                        "supplier_id": None,
                                        "import_job_id": job.id,
                                        "source_record_key": f"row:{row_num}",
                                        "supplier_sku": str(raw_row.get("supplier_sku") or "")[:150] or None,
                                        "raw_data": safe_raw,
                                        "normalized_data": None,
                                        "status": "SKIPPED",
                                        "error_code": "SUPPLIER_SKIPPED",
                                        "error_detail": f"Supplier '{code or 'unknown'}' was skipped.",
                                        "version": 1,
                                        "created_at": _now(),
                                    }
                                )
                                b_review += 1
                                continue
                            row_supplier_id = resolved

                        row_status, sku, normalized, err_code, err_detail = validate_and_normalise_row(
                            raw_row, field_map
                        )
                        if row_status == "VALID":
                            b_valid += 1
                        elif row_status == "REVIEW":
                            b_review += 1
                        else:
                            b_failed += 1

                        safe_raw = json.loads(json.dumps(raw_row, default=str))
                        rows_to_upsert.append(
                            {
                                "id": str(uuid.uuid4()),
                                "tenant_id": job.tenant_id,
                                "supplier_id": row_supplier_id,
                                "import_job_id": job.id,
                                "source_record_key": f"row:{row_num}",
                                "supplier_sku": sku,
                                "raw_data": safe_raw,
                                "normalized_data": normalized,
                                "status": row_status,
                                "error_code": err_code,
                                "error_detail": err_detail,
                                "version": 1,
                                "created_at": _now(),
                            }
                        )

                    if rows_to_upsert:
                        stmt = pg_insert(SupplierProduct).values(rows_to_upsert)
                        stmt = stmt.on_conflict_do_update(
                            constraint="uq_import_source_record",
                            set_={
                                "supplier_id": stmt.excluded.supplier_id,
                                "supplier_sku": stmt.excluded.supplier_sku,
                                "raw_data": stmt.excluded.raw_data,
                                "normalized_data": stmt.excluded.normalized_data,
                                "status": stmt.excluded.status,
                                "error_code": stmt.excluded.error_code,
                                "error_detail": stmt.excluded.error_detail,
                            },
                        )
                        await db.execute(stmt)

                    job.total_rows += 0
                    IMPORT_ROWS_PROCESSED_TOTAL.labels("VALID").inc(b_valid)
                    IMPORT_ROWS_PROCESSED_TOTAL.labels("REVIEW").inc(b_review)
                    IMPORT_ROWS_PROCESSED_TOTAL.labels("FAILED").inc(b_failed)
                    next_total = job.total_rows + len(batch)
                    next_processed = job.processed_rows + len(batch)
                    next_valid = job.valid_rows + b_valid
                    next_review = job.review_rows + b_review
                    next_failed = job.failed_rows + b_failed

                    # Fenced progress update
                    prog_res = await db.execute(
                        update(ImportJob)
                        .where(ImportJob.id == import_id, ImportJob.fencing_token == my_token)
                        .values(
                            total_rows=next_total,
                            processed_rows=next_processed,
                            valid_rows=next_valid,
                            review_rows=next_review,
                            failed_rows=next_failed,
                            error_rows=next_failed,
                            heartbeat_at=_now(),
                        )
                    )
                    if prog_res.rowcount == 0:
                        await db.rollback()
                        raise RetryableError("Fencing token superseded mid-import")
                    await db.commit()
                    await db.refresh(job)

                    await publish_import_event(
                        import_id,
                        _counts_payload(
                            job,
                            "PERSISTING_BATCH",
                            f"Processed batch {batch_num} ({job.processed_rows} rows).",
                            {"current_batch": batch_num},
                        ),
                    )

                IMPORT_STAGE_DURATION_SECONDS.labels("parse_and_persist").observe(time.perf_counter() - t_parse)
                IMPORT_STAGE_DURATION_SECONDS.labels("total").observe(time.perf_counter() - t_job_start)

                final_status = (
                    "COMPLETED"
                    if job.failed_rows == 0 and job.review_rows == 0
                    else "PARTIALLY_COMPLETED"
                )
                fin_res = await db.execute(
                    update(ImportJob)
                    .where(ImportJob.id == import_id, ImportJob.fencing_token == my_token)
                    .values(
                        status=final_status,
                        completed_at=_now(),
                        heartbeat_at=_now(),
                    )
                )
                if fin_res.rowcount == 0:
                    await db.rollback()
                    raise RetryableError("Fencing token superseded before completion")
                await db.commit()
                await db.refresh(job)

                await publish_import_event(
                    import_id,
                    _counts_payload(
                        job,
                        job.status,
                        f"Import finished ({job.valid_rows} valid, {job.review_rows} review, {job.failed_rows} failed).",
                    ),
                )

            except FileParseError as exc:
                await db.rollback()
                job.status = "FAILED"
                job.completed_at = _now()
                job.last_error_code = "FILE_PARSE_ERROR"
                job.last_error_at = _now()
                job.error_summary = str(exc)
                await db.commit()
                await publish_import_event(
                    import_id,
                    _counts_payload(job, "FAILED", str(exc), {"error_summary": str(exc)}),
                )
            except RetryableError:
                await db.rollback()
                raise
            except (SQLAlchemyError, RedisTimeoutError, ConnectionError, TimeoutError) as exc:
                await db.rollback()
                raise RetryableError(f"Transient infrastructure error: {exc}") from exc
            except Exception as exc:
                await db.rollback()
                logger.exception("Unexpected error processing import %s", import_id)
                job.status = "FAILED"
                job.completed_at = _now()
                job.last_error_code = type(exc).__name__
                job.last_error_at = _now()
                job.error_summary = "Unexpected processing failure."
                await db.commit()
                await publish_import_event(
                    import_id,
                    _counts_payload(
                        job,
                        "FAILED",
                        job.error_summary,
                        {"error_summary": job.error_summary},
                    ),
                )
            finally:
                if spooled_file is not None:
                    spooled_file.close()
    finally:
        renew_task.cancel()
        try:
            await renew_task
        except asyncio.CancelledError:
            pass
        await redis.eval(_LUA_RELEASE_LEASE, 1, lease_key, lease_token)


def _select_best_offer(offers: list[SupplierOffer]) -> SupplierOffer | None:
    """Deterministic business policy: preferred -> in-stock -> lowest landed_cost/price -> newest."""
    if not offers:
        return None
    return sorted(
        offers,
        key=lambda o: (
            0 if getattr(o, "is_preferred", False) else 1,
            0 if o.availability == "IN_STOCK" else 1,
            0 if (getattr(o, "landed_cost", None) is not None or o.price is not None) else 1,
            float(o.landed_cost)
            if getattr(o, "landed_cost", None) is not None
            else (float(o.price) if o.price is not None else float("inf")),
            -(o.updated_at.timestamp() if o.updated_at else 0.0),
            o.id,
        ),
    )[0]


async def process_publish(
    listing_id: str,
    session_factory: async_sessionmaker | None = None,
    *,
    event_id: str = "",
    correlation_id: str = "",
) -> None:
    """Validate and idempotently publish a ChannelListing through its MarketplaceAdapter."""
    from app.services.channels import get_adapter

    Session = session_factory or AsyncSessionLocal
    redis = await get_redis()
    lease_key = f"lock:publish:{listing_id}"
    lease_token = str(uuid.uuid4())
    if not await redis.set(lease_key, lease_token, nx=True, ex=LEASE_TTL_SECONDS):
        logger.info("Lease already held for publish %s (corr=%s); deferring.", listing_id, correlation_id)
        raise LeaseBusyError(f"Lease already held for publish {listing_id}")

    lease_lost = asyncio.Event()
    renew_task = asyncio.create_task(
        _renew_lease_loop(redis, lease_key, lease_token, lease_lost=lease_lost)
    )
    try:
        async with Session() as db:
            res = await db.execute(select(ChannelListing).where(ChannelListing.id == listing_id))
            listing = res.scalar_one_or_none()
            if listing is None or listing.status == "PUBLISHED":
                return
            if event_id and not await claim_processed_event(
                db,
                tenant_id=listing.tenant_id,
                consumer_group=f"{GROUP_NAME}:publish",
                event_id=event_id,
                aggregate_type="channel_listing",
                aggregate_id=listing_id,
            ):
                await db.rollback()
                logger.info(
                    "Duplicate publish delivery ignored (event_id=%s, listing=%s, corr=%s).",
                    event_id,
                    listing_id,
                    correlation_id,
                )
                return

            prev_fence = int(listing.fencing_token or 0)
            my_fence = prev_fence + 1

            cp_res = await db.execute(
                select(CanonicalProduct).where(CanonicalProduct.id == listing.canonical_product_id)
            )
            cp = cp_res.scalar_one_or_none()
            if cp is None:
                listing.status = "FAILED"
                listing.error_message = "Canonical product not found."
                listing.last_error_at = _now()
                await db.commit()
                return

            offers = list(
                (
                    await db.execute(
                        select(SupplierOffer).where(SupplierOffer.canonical_product_id == cp.id)
                    )
                )
                .scalars()
                .all()
            )
            offer = _select_best_offer(offers)
            ident = (
                await db.execute(
                    select(ProductIdentifier)
                    .where(ProductIdentifier.canonical_product_id == cp.id)
                    .order_by(ProductIdentifier.created_at.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()

            idem_key = listing.idempotency_key or f"{listing.id}:v{listing.publish_version or 1}"
            listing.idempotency_key = idem_key
            listing.selected_offer_id = offer.id if offer else None

            product_payload = {
                "canonical_title": cp.canonical_title,
                "brand": cp.brand,
                "model": cp.model,
                "category_path": cp.category_path,
                "attributes": cp.attributes or {},
                "price": float(offer.price) if offer and offer.price is not None else None,
                "currency": offer.currency if offer else None,
                "barcode": ident.identifier_value if ident else None,
                "selected_offer_id": offer.id if offer else None,
            }

            adapter = get_adapter(listing.channel)
            errors = await adapter.validate_listing(product_payload)
            if errors:
                listing.status = "VALIDATION_FAILED"
                listing.error_message = "; ".join(errors)
                listing.last_error_at = _now()
                listing.payload = product_payload
                db.add(
                    AuditEvent(
                        tenant_id=listing.tenant_id,
                        entity_type="channel_listing",
                        entity_id=listing.id,
                        action="PUBLISH_VALIDATION_FAILED",
                        after_data={
                            "channel": listing.channel,
                            "selected_offer_id": listing.selected_offer_id,
                            "errors": errors,
                        },
                        reason=listing.error_message,
                    )
                )
                await db.commit()
                return

            prev_status = listing.status
            fence_res = await db.execute(
                update(ChannelListing)
                .where(
                    ChannelListing.id == listing_id,
                    ChannelListing.fencing_token == prev_fence,
                )
                .values(
                    status="PUBLISHING",
                    fencing_token=my_fence,
                    attempt_count=int(listing.attempt_count or 0) + 1,
                    heartbeat_at=_now(),
                    payload=product_payload,
                )
            )
            if fence_res.rowcount == 0:
                await db.rollback()
                logger.info("Fencing token superseded for publish %s; aborting.", listing_id)
                return
            await db.commit()
            await db.refresh(listing)

            try:
                result = None
                if prev_status == "UNKNOWN_OUTCOME" and hasattr(adapter, "find_listing_by_idempotency_key"):
                    result = await adapter.find_listing_by_idempotency_key(idem_key)
                if result is None:
                    result = await adapter.publish_listing(product_payload, idempotency_key=idem_key)
            except Exception as exc:
                await db.rollback()
                async with Session() as err_db:
                    await err_db.execute(
                        update(ChannelListing)
                        .where(
                            ChannelListing.id == listing_id,
                            ChannelListing.fencing_token == my_fence,
                        )
                        .values(
                            status="UNKNOWN_OUTCOME",
                            error_message=f"{type(exc).__name__}: {exc}"[:1000],
                            last_error_at=_now(),
                            heartbeat_at=_now(),
                        )
                    )
                    await err_db.commit()
                raise UnknownOutcomeError(f"Publish outcome unknown: {exc}") from exc

            if lease_lost.is_set():
                raise RetryableError("Publish lease lost before final commit")

            fin_res = await db.execute(
                update(ChannelListing)
                .where(
                    ChannelListing.id == listing_id,
                    ChannelListing.fencing_token == my_fence,
                )
                .values(
                    status="PUBLISHED",
                    external_listing_id=result["external_listing_id"],
                    payload=result.get("payload") or product_payload,
                    response=result,
                    error_message=None,
                    published_at=_now(),
                    heartbeat_at=_now(),
                )
            )
            if fin_res.rowcount == 0:
                await db.rollback()
                raise RetryableError("Publish fencing token superseded before commit")
            db.add(
                AuditEvent(
                    tenant_id=listing.tenant_id,
                    entity_type="channel_listing",
                    entity_id=listing.id,
                    action="PUBLISHED",
                    correlation_id=correlation_id or None,
                    after_data={
                        "channel": listing.channel,
                        "external_listing_id": result["external_listing_id"],
                        "idempotency_key": idem_key,
                        "selected_offer_id": listing.selected_offer_id,
                        "fencing_token": my_fence,
                    },
                )
            )
            await db.commit()
            logger.info(
                "\n┌─ [PUBLISH %s] Channel=%s → PUBLISHED (%s)\n└─",
                listing.id[:8],
                listing.channel,
                listing.external_listing_id,
            )
    finally:
        renew_task.cancel()
        try:
            await renew_task
        except asyncio.CancelledError:
            pass
        await redis.eval(_LUA_RELEASE_LEASE, 1, lease_key, lease_token)


async def _handle_stream_entry(
    redis,
    *,
    stream_key: str,
    dlq_key: str,
    msg_id: str,
    fields: dict,
    handler: Callable[[dict, str], Awaitable[None]],
    retry_enqueue: Callable[[dict, int], Awaitable[str]],
    on_exhausted: Callable[[dict, Exception], Awaitable[None]] | None = None,
) -> None:
    """Execute one stream message with retry-enqueue-before-XACK and structured DLQ context."""
    attempt = int(fields.get("attempt", "1"))
    agg_id = fields.get("import_id") or fields.get("listing_id") or ""
    tenant_id = fields.get("tenant_id", "")
    correlation_id = fields.get("correlation_id", "")

    try:
        await handler(fields, msg_id)
        await redis.xack(stream_key, GROUP_NAME, msg_id)
    except LeaseBusyError as exc:
        defer_count = int(fields.get("defer_count", "0"))
        if defer_count < MAX_LEASE_DEFERS:
            delay = min(15.0, 2.0 + defer_count * 2.0 + random.uniform(0.0, 1.0))
            logger.info(
                "Lease busy for %s %s (defer=%d/%d, corr=%s); deferring %.1fs: %s",
                stream_key,
                agg_id,
                defer_count + 1,
                MAX_LEASE_DEFERS,
                correlation_id,
                delay,
                exc,
            )
            await asyncio.sleep(delay)
            deferred = dict(fields)
            deferred["defer_count"] = str(defer_count + 1)
            deferred["event_id"] = str(uuid.uuid4())
            await retry_enqueue(deferred, attempt)
            await redis.xack(stream_key, GROUP_NAME, msg_id)
        else:
            logger.warning(
                "Max lease deferrals reached for %s %s (corr=%s); leaving pending in PEL.",
                stream_key,
                agg_id,
                correlation_id,
            )
    except PermanentJobError as exc:
        logger.error("Permanent error on %s (%s, corr=%s): %s", stream_key, agg_id, correlation_id, exc)
        await send_to_dlq(
            agg_id,
            tenant_id,
            str(exc),
            dlq_key=dlq_key,
            stream_msg_id=msg_id,
            attempt=attempt,
            error_class=type(exc).__name__,
            correlation_id=correlation_id,
            last_state="PERMANENT_FAILURE",
            payload=fields,
        )
        if on_exhausted is not None:
            await on_exhausted(fields, exc)
        await redis.xack(stream_key, GROUP_NAME, msg_id)
    except Exception as exc:
        if attempt < MAX_RETRIES:
            WORKER_RETRIES_TOTAL.labels(stream_key, type(exc).__name__).inc()
            delay = _backoff_with_jitter(attempt)
            logger.warning(
                "Retrying %s %s (attempt %d/%d, corr=%s) in %.2fs: %s",
                stream_key,
                agg_id,
                attempt + 1,
                MAX_RETRIES,
                correlation_id,
                delay,
                exc,
            )
            await asyncio.sleep(delay)
            # Enqueue retry with fresh event_id BEFORE acknowledging original message so crash never loses work
            retried = dict(fields)
            retried["defer_count"] = "0"
            retried["event_id"] = str(uuid.uuid4())
            await retry_enqueue(retried, attempt + 1)
            await redis.xack(stream_key, GROUP_NAME, msg_id)
        else:
            logger.error("Exhausted retries on %s (%s, corr=%s); sending to DLQ.", stream_key, agg_id, correlation_id)
            await send_to_dlq(
                agg_id,
                tenant_id,
                str(exc),
                dlq_key=dlq_key,
                stream_msg_id=msg_id,
                attempt=attempt,
                error_class=type(exc).__name__,
                correlation_id=correlation_id,
                last_state="RETRY_EXHAUSTED",
                payload=fields,
            )
            if on_exhausted is not None:
                await on_exhausted(fields, exc)
            await redis.xack(stream_key, GROUP_NAME, msg_id)


async def reclaim_pending_messages(
    redis,
    *,
    stream_key: str,
    consumer_name: str,
    min_idle_ms: int = PEL_RECLAIM_IDLE_MS,
    count: int = 10,
) -> list[tuple[str, dict]]:
    """Reclaim idle pending entries from crashed consumers via XAUTOCLAIM."""
    try:
        res = await redis.xautoclaim(
            stream_key,
            GROUP_NAME,
            consumer_name,
            min_idle_time=min_idle_ms,
            start_id="0-0",
            count=count,
        )
        # redis-py returns (next_start_id, [(msg_id, fields), ...], [deleted_ids...])
        if isinstance(res, (list, tuple)) and len(res) >= 2:
            return list(res[1] or [])
    except ResponseError as exc:
        if "NOGROUP" not in str(exc):
            logger.warning("XAUTOCLAIM failed on %s: %s", stream_key, exc)
    except Exception as exc:
        logger.warning("XAUTOCLAIM error on %s: %s", stream_key, exc)
    return []


async def _consume_stream(
    *,
    stream_key: str,
    dlq_key: str,
    consumer_name: str,
    handler: Callable[[dict, str], Awaitable[None]],
    retry_enqueue: Callable[[dict, int], Awaitable[str]],
    on_exhausted: Callable[[dict, Exception], Awaitable[None]] | None = None,
    stop_event: asyncio.Event | None = None,
) -> None:
    redis = await get_redis()
    last_reclaim = 0.0
    loop = asyncio.get_running_loop()
    while stop_event is None or not stop_event.is_set():
        try:
            now_mono = loop.time()
            if now_mono - last_reclaim >= 15.0:
                last_reclaim = now_mono
                reclaimed = await reclaim_pending_messages(
                    redis, stream_key=stream_key, consumer_name=consumer_name
                )
                for msg_id, fields in reclaimed:
                    if stop_event is not None and stop_event.is_set():
                        return
                    await _handle_stream_entry(
                        redis,
                        stream_key=stream_key,
                        dlq_key=dlq_key,
                        msg_id=msg_id,
                        fields=fields,
                        handler=handler,
                        retry_enqueue=retry_enqueue,
                        on_exhausted=on_exhausted,
                    )

            try:
                messages = await redis.xreadgroup(
                    GROUP_NAME,
                    consumer_name,
                    {stream_key: ">"},
                    count=1,
                    block=2000,
                )
            except RedisTimeoutError:
                continue
            if not messages:
                continue
            for _stream_name, entries in messages:
                for msg_id, fields in entries:
                    await _handle_stream_entry(
                        redis,
                        stream_key=stream_key,
                        dlq_key=dlq_key,
                        msg_id=msg_id,
                        fields=fields,
                        handler=handler,
                        retry_enqueue=retry_enqueue,
                        on_exhausted=on_exhausted,
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Consumer loop error on %s; sleeping 2s…", stream_key)
            await asyncio.sleep(2)


async def _consume_imports(consumer_name: str, stop_event: asyncio.Event | None = None) -> None:
    async def _handle(fields: dict, _msg_id: str) -> None:
        await process_import(
            fields.get("import_id", ""),
            event_id=fields.get("event_id", ""),
            correlation_id=fields.get("correlation_id", ""),
        )

    async def _retry(fields: dict, next_attempt: int) -> str:
        return await enqueue_import(
            fields.get("import_id", ""),
            fields.get("tenant_id", ""),
            attempt=next_attempt,
            event_id=fields.get("event_id") or None,
            defer_count=int(fields.get("defer_count", "0")),
            correlation_id=fields.get("correlation_id", ""),
        )

    async def _exhausted(fields: dict, _exc: Exception) -> None:
        import_id = fields.get("import_id", "")
        async with AsyncSessionLocal() as db:
            res = await db.execute(select(ImportJob).where(ImportJob.id == import_id))
            job = res.scalar_one_or_none()
            if job is not None:
                job.status = "FAILED"
                job.completed_at = _now()
                job.last_error_code = "MAX_RETRIES_EXHAUSTED"
                job.last_error_at = _now()
                job.error_summary = f"Failed after {MAX_RETRIES} attempts."
                await db.commit()
                await publish_import_event(
                    import_id,
                    _counts_payload(job, "FAILED", job.error_summary, {"error_summary": job.error_summary}),
                )

    await _consume_stream(
        stream_key=STREAM_KEY,
        dlq_key=DLQ_KEY,
        consumer_name=consumer_name,
        handler=_handle,
        retry_enqueue=_retry,
        on_exhausted=_exhausted,
        stop_event=stop_event,
    )


async def _consume_enrichments(consumer_name: str, stop_event: asyncio.Event | None = None) -> None:
    from app.services.enrichment_service import BudgetExceededError, enrich_import_job

    redis = await get_redis()

    async def _handle(fields: dict, _msg_id: str) -> None:
        import_id = fields.get("import_id", "")
        prov = fields.get("provider") or None
        mod = fields.get("model") or None
        event_id = fields.get("event_id", "")
        correlation_id = fields.get("correlation_id", "")
        lease_key = f"lease:enrich:{import_id}"
        lease_token = uuid.uuid4().hex
        acquired = await redis.set(lease_key, lease_token, nx=True, ex=LEASE_TTL_SECONDS)
        if not acquired:
            logger.info("Enrichment lease already held for %s (corr=%s); deferring.", import_id, correlation_id)
            raise LeaseBusyError(f"Enrichment lease already held for {import_id}")

        lease_lost = asyncio.Event()
        renew_task = asyncio.create_task(
            _renew_lease_loop(redis, lease_key, lease_token, lease_lost=lease_lost)
        )
        my_fence: int | None = None
        try:
            async with AsyncSessionLocal() as db:
                job = (
                    await db.execute(select(ImportJob).where(ImportJob.id == import_id))
                ).scalar_one_or_none()
                if job is None:
                    return
                if event_id and not await claim_processed_event(
                    db,
                    tenant_id=job.tenant_id,
                    consumer_group=f"{GROUP_NAME}:enrich",
                    event_id=event_id,
                    aggregate_type="enrichment",
                    aggregate_id=import_id,
                ):
                    await db.rollback()
                    logger.info(
                        "Duplicate enrichment delivery ignored (event_id=%s, import=%s, corr=%s).",
                        event_id,
                        import_id,
                        correlation_id,
                    )
                    return

                prev_fence = int(job.enrichment_fencing_token or 0)
                my_fence = prev_fence + 1
                fence_res = await db.execute(
                    update(ImportJob)
                    .where(
                        ImportJob.id == import_id,
                        ImportJob.enrichment_fencing_token == prev_fence,
                    )
                    .values(
                        enrichment_status="ENRICHING",
                        enrichment_fencing_token=my_fence,
                        enrichment_attempt_count=int(job.enrichment_attempt_count or 0) + 1,
                        enrichment_heartbeat_at=_now(),
                        enrichment_error=None,
                    )
                )
                if fence_res.rowcount == 0:
                    await db.rollback()
                    logger.info("Enrichment fencing token superseded for %s; aborting.", import_id)
                    return
                await db.commit()

            try:
                await enrich_import_job(
                    import_id,
                    provider=prov,
                    model=mod,
                    lease_lost=lease_lost,
                    fencing_token=my_fence,
                )
            except BudgetExceededError as exc:
                async with AsyncSessionLocal() as db:
                    await db.execute(
                        update(ImportJob)
                        .where(
                            ImportJob.id == import_id,
                            ImportJob.enrichment_fencing_token == my_fence,
                        )
                        .values(
                            enrichment_status="FAILED",
                            enrichment_heartbeat_at=_now(),
                            enrichment_error=str(exc)[:1000],
                        )
                    )
                    await db.commit()
                raise PermanentJobError(str(exc)) from exc

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(ImportJob)
                    .where(
                        ImportJob.id == import_id,
                        ImportJob.enrichment_fencing_token == my_fence,
                    )
                    .values(
                        enrichment_status="COMPLETED",
                        enrichment_heartbeat_at=_now(),
                    )
                )
                await db.commit()
        finally:
            renew_task.cancel()
            try:
                await renew_task
            except asyncio.CancelledError:
                pass
            await redis.eval(_LUA_RELEASE_LEASE, 1, lease_key, lease_token)

    async def _retry(fields: dict, next_attempt: int) -> str:
        return await enqueue_enrichment(
            fields.get("import_id", ""),
            fields.get("tenant_id", ""),
            provider=fields.get("provider") or None,
            model=fields.get("model") or None,
            attempt=next_attempt,
            event_id=fields.get("event_id") or None,
            defer_count=int(fields.get("defer_count", "0")),
            correlation_id=fields.get("correlation_id", ""),
        )

    async def _exhausted(fields: dict, exc: Exception) -> None:
        import_id = fields.get("import_id", "")
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(ImportJob)
                .where(ImportJob.id == import_id)
                .values(
                    enrichment_status="FAILED",
                    enrichment_heartbeat_at=_now(),
                    enrichment_error=str(exc)[:1000],
                )
            )
            await db.commit()
        await publish_import_event(
            import_id,
            {
                "step": "ENRICHMENT_FAILED",
                "status": "PARTIALLY_COMPLETED",
                "message": f"AI enrichment error: {exc}",
            },
        )

    await _consume_stream(
        stream_key=ENRICH_STREAM_KEY,
        dlq_key=ENRICH_DLQ_KEY,
        consumer_name=f"{consumer_name}-enrich",
        handler=_handle,
        retry_enqueue=_retry,
        on_exhausted=_exhausted,
        stop_event=stop_event,
    )


async def _consume_publishes(consumer_name: str, stop_event: asyncio.Event | None = None) -> None:
    async def _handle(fields: dict, _msg_id: str) -> None:
        await process_publish(
            fields.get("listing_id", ""),
            event_id=fields.get("event_id", ""),
            correlation_id=fields.get("correlation_id", ""),
        )

    async def _retry(fields: dict, next_attempt: int) -> str:
        return await enqueue_publish(
            fields.get("listing_id", ""),
            fields.get("tenant_id", ""),
            attempt=next_attempt,
            event_id=fields.get("event_id") or None,
            defer_count=int(fields.get("defer_count", "0")),
            correlation_id=fields.get("correlation_id", ""),
        )

    async def _exhausted(fields: dict, exc: Exception) -> None:
        listing_id = fields.get("listing_id", "")
        async with AsyncSessionLocal() as db:
            listing = (
                await db.execute(select(ChannelListing).where(ChannelListing.id == listing_id))
            ).scalar_one_or_none()
            if listing is not None and listing.status != "PUBLISHED":
                listing.status = "FAILED"
                listing.error_message = f"Failed after {MAX_RETRIES} attempts: {exc}"[:1000]
                listing.last_error_at = _now()
                await db.commit()

    await _consume_stream(
        stream_key=PUBLISH_STREAM_KEY,
        dlq_key=PUBLISH_DLQ_KEY,
        consumer_name=f"{consumer_name}-pub",
        handler=_handle,
        retry_enqueue=_retry,
        on_exhausted=_exhausted,
        stop_event=stop_event,
    )


async def _run_outbox_publisher(
    worker_name: str = "worker", stop_event: asyncio.Event | None = None
) -> None:
    """Continuously drain PostgreSQL outbox_events into Redis Streams and object deletions."""
    while stop_event is None or not stop_event.is_set():
        try:
            WORKER_HEARTBEAT_TIMESTAMP.labels(worker_name).set(datetime.now(timezone.utc).timestamp())
            dispatched = await publish_pending_outbox_batch()
            if dispatched == 0:
                await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Outbox publisher error; sleeping 1s…")
            await asyncio.sleep(1.0)


async def _run_feed_scheduler(stop_event: asyncio.Event | None = None) -> None:
    """Periodically poll due SupplierFeedSchedule rows."""
    from app.services.feed_sync import sync_due_supplier_feeds

    while stop_event is None or not stop_event.is_set():
        try:
            await sync_due_supplier_feeds()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Feed scheduler error")
        for _ in range(60):
            if stop_event is not None and stop_event.is_set():
                return
            await asyncio.sleep(1.0)


async def run_worker() -> None:
    """Long-running Redis Streams consumer + outbox publisher + feed scheduler loop with graceful shutdown."""
    validate_production_settings()
    consumer_name = f"worker-{uuid.uuid4().hex[:8]}"
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await ensure_consumer_group()
    await publish_pending_outbox_batch()
    recovered = await recover_stale_jobs()
    if recovered:
        logger.info("Recovered %d stale job(s)/listing(s).", recovered)
    logger.info(
        "Worker %s listening on streams '%s', '%s', '%s' + outbox…",
        consumer_name,
        STREAM_KEY,
        ENRICH_STREAM_KEY,
        PUBLISH_STREAM_KEY,
    )

    tasks = [
        asyncio.create_task(_run_outbox_publisher(consumer_name, stop_event), name="outbox"),
        asyncio.create_task(_run_feed_scheduler(stop_event), name="feeds"),
        asyncio.create_task(_consume_imports(consumer_name, stop_event), name="imports"),
        asyncio.create_task(_consume_enrichments(consumer_name, stop_event), name="enrichments"),
        asyncio.create_task(_consume_publishes(consumer_name, stop_event), name="publishes"),
    ]
    try:
        await stop_event.wait()
        logger.info("Worker %s received shutdown signal; draining in-flight work…", consumer_name)
        done, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_GRACE_SECONDS)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await close_redis()
        await engine.dispose()
        logger.info("Worker %s shutdown complete.", consumer_name)


if __name__ == "__main__":
    asyncio.run(run_worker())
