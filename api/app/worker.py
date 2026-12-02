"""Async Redis Streams worker for Phase 2 reliable import ingestion."""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone

from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import validate_production_settings
from app.core.db import AsyncSessionLocal
from app.core.queue import (
    ENRICH_DLQ_KEY,
    ENRICH_STREAM_KEY,
    GROUP_NAME,
    PUBLISH_DLQ_KEY,
    PUBLISH_STREAM_KEY,
    STREAM_KEY,
    enqueue_enrichment,
    enqueue_import,
    enqueue_publish,
    ensure_consumer_group,
    publish_import_event,
    send_to_dlq,
)
from app.core.redis import get_redis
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
BATCH_SIZE = 500
LEASE_TTL_SECONDS = 180
LEASE_RENEW_INTERVAL_SECONDS = 60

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


async def _renew_lease_loop(redis, lease_key: str, lease_token: str, interval: float = LEASE_RENEW_INTERVAL_SECONDS) -> None:
    """Periodically extend Redis lease TTL while this worker owns the token."""
    while True:
        await asyncio.sleep(interval)
        try:
            await redis.eval(_LUA_RENEW_LEASE, 1, lease_key, lease_token, str(LEASE_TTL_SECONDS))
        except Exception:
            logger.warning("Failed to renew lease %s", lease_key)


async def recover_stale_jobs(session_factory: async_sessionmaker | None = None) -> int:
    """Reset PROCESSING jobs whose Redis lease no longer exists back to QUEUED."""
    Session = session_factory or AsyncSessionLocal
    redis = await get_redis()
    recovered = 0
    async with Session() as db:
        res = await db.execute(select(ImportJob).where(ImportJob.status == "PROCESSING"))
        for job in res.scalars().all():
            if not await redis.exists(f"lock:import:{job.id}"):
                job.status = "QUEUED"
                job.error_summary = "Recovered from stale worker lease; re-queued."
                await db.commit()
                await enqueue_import(job.id, job.tenant_id)
                recovered += 1
    return recovered


class RetryableError(Exception):
    """Transient error that should be retried with backoff."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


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
) -> None:
    """Process a single import job end-to-end with lease lock and idempotent upserts."""
    Session = session_factory or AsyncSessionLocal
    redis = await get_redis()
    lease_key = f"lock:import:{import_id}"
    lease_token = str(uuid.uuid4())

    acquired = await redis.set(lease_key, lease_token, nx=True, ex=LEASE_TTL_SECONDS)
    if not acquired:
        logger.info("Lease already held for import %s; skipping.", import_id)
        return

    renew_task = asyncio.create_task(_renew_lease_loop(redis, lease_key, lease_token))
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

            # Mark PROCESSING and reset counters so retries are exact
            job.status = "PROCESSING"
            job.started_at = _now()
            job.completed_at = None
            job.error_summary = None
            job.mapping_version = profile.version if profile else None
            job.total_rows = 0
            job.processed_rows = 0
            job.valid_rows = 0
            job.review_rows = 0
            job.failed_rows = 0
            job.error_rows = 0
            await db.commit()

            await publish_import_event(
                import_id,
                _counts_payload(job, "ACQUIRING_LEASE", "Worker acquired lease and started job."),
            )
            logger.info(
                "\n┌─ [IMPORT %s] STEP: ACQUIRING_LEASE\n│  File: %s (%d bytes)\n└─",
                import_id[:8],
                job.filename,
                job.byte_size,
            )

            spooled_file = None
            try:
                await publish_import_event(
                    import_id,
                    _counts_payload(job, "DOWNLOADING_FILE", f"Downloading {job.filename} from storage…"),
                )
                try:
                    spooled_file = await download_to_temp_file(job.source_key)
                except Exception as exc:
                    raise RetryableError(f"Failed to download source file: {exc}") from exc

                await publish_import_event(
                    import_id,
                    _counts_payload(job, "PARSING_BATCH", "Parsing and validating file in batches…"),
                )

                batch_num = 0
                for batch in read_stream_batches(spooled_file, job.filename, batch_size=BATCH_SIZE):
                    if await redis.get(f"cancel:import:{import_id}"):
                        job.status = "CANCELLED"
                        job.completed_at = _now()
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

                    job.total_rows += len(batch)
                    job.processed_rows += len(batch)
                    job.valid_rows += b_valid
                    job.review_rows += b_review
                    job.failed_rows += b_failed
                    job.error_rows = job.failed_rows
                    await db.commit()

                    await publish_import_event(
                        import_id,
                        _counts_payload(
                            job,
                            "PERSISTING_BATCH",
                            f"Processed batch {batch_num} ({job.processed_rows} rows).",
                            {"current_batch": batch_num},
                        ),
                    )
                    logger.info(
                        "\n┌─ [IMPORT %s] STEP: PERSISTING_BATCH #%d\n│  %s\n└─",
                        import_id[:8],
                        batch_num,
                        json.dumps(
                            {
                                "processed": job.processed_rows,
                                "valid": job.valid_rows,
                                "review": job.review_rows,
                                "failed": job.failed_rows,
                            },
                            indent=2,
                        ),
                    )

                job.status = (
                    "COMPLETED"
                    if job.failed_rows == 0 and job.review_rows == 0
                    else "PARTIALLY_COMPLETED"
                )
                job.completed_at = _now()
                await db.commit()

                await publish_import_event(
                    import_id,
                    _counts_payload(
                        job,
                        job.status,
                        f"Import finished ({job.valid_rows} valid, {job.review_rows} review, {job.failed_rows} failed).",
                    ),
                )
                logger.info(
                    "\n┌─ [IMPORT %s] STEP: %s\n│  Summary: valid=%d, review=%d, failed=%d\n└─",
                    import_id[:8],
                    job.status,
                    job.valid_rows,
                    job.review_rows,
                    job.failed_rows,
                )

            except FileParseError as exc:
                job.status = "FAILED"
                job.completed_at = _now()
                job.error_summary = str(exc)
                await db.commit()
                await publish_import_event(
                    import_id,
                    _counts_payload(job, "FAILED", str(exc), {"error_summary": str(exc)}),
                )
            except RetryableError:
                raise
            except Exception as exc:
                logger.exception("Unexpected error processing import %s", import_id)
                job.status = "FAILED"
                job.completed_at = _now()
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


async def process_publish(
    listing_id: str,
    session_factory: async_sessionmaker | None = None,
) -> None:
    """Validate and publish a ChannelListing through its MarketplaceAdapter."""
    from app.services.channels import get_adapter

    Session = session_factory or AsyncSessionLocal
    async with Session() as db:
        res = await db.execute(select(ChannelListing).where(ChannelListing.id == listing_id))
        listing = res.scalar_one_or_none()
        if listing is None:
            return

        cp_res = await db.execute(
            select(CanonicalProduct).where(CanonicalProduct.id == listing.canonical_product_id)
        )
        cp = cp_res.scalar_one_or_none()
        if cp is None:
            listing.status = "FAILED"
            listing.error_message = "Canonical product not found."
            await db.commit()
            return

        offer = (
            await db.execute(
                select(SupplierOffer).where(SupplierOffer.canonical_product_id == cp.id).limit(1)
            )
        ).scalar_one_or_none()
        ident = (
            await db.execute(
                select(ProductIdentifier).where(ProductIdentifier.canonical_product_id == cp.id).limit(1)
            )
        ).scalar_one_or_none()

        product_payload = {
            "canonical_title": cp.canonical_title,
            "brand": cp.brand,
            "model": cp.model,
            "category_path": cp.category_path,
            "attributes": cp.attributes or {},
            "price": float(offer.price) if offer and offer.price is not None else None,
            "currency": offer.currency if offer else None,
            "barcode": ident.identifier_value if ident else None,
        }

        adapter = get_adapter(listing.channel)
        errors = await adapter.validate_listing(product_payload)
        if errors:
            listing.status = "VALIDATION_FAILED"
            listing.error_message = "; ".join(errors)
            listing.payload = product_payload
            db.add(
                AuditEvent(
                    tenant_id=listing.tenant_id,
                    entity_type="channel_listing",
                    entity_id=listing.id,
                    action="PUBLISH_VALIDATION_FAILED",
                    after_data={"channel": listing.channel, "errors": errors},
                    reason=listing.error_message,
                )
            )
            await db.commit()
            logger.warning("[PUBLISH %s] VALIDATION_FAILED: %s", listing.id[:8], listing.error_message)
            return

        result = await adapter.publish_listing(product_payload)
        listing.status = "PUBLISHED"
        listing.external_listing_id = result["external_listing_id"]
        listing.payload = result.get("payload")
        listing.response = result
        listing.error_message = None
        listing.published_at = _now()
        db.add(
            AuditEvent(
                tenant_id=listing.tenant_id,
                entity_type="channel_listing",
                entity_id=listing.id,
                action="PUBLISHED",
                after_data={
                    "channel": listing.channel,
                    "external_listing_id": listing.external_listing_id,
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


async def _consume_publishes(consumer_name: str) -> None:
    redis = await get_redis()
    while True:
        try:
            try:
                messages = await redis.xreadgroup(
                    GROUP_NAME,
                    f"{consumer_name}-pub",
                    {PUBLISH_STREAM_KEY: ">"},
                    count=1,
                    block=2000,
                )
            except RedisTimeoutError:
                continue
            if not messages:
                continue
            for _stream_name, entries in messages:
                for msg_id, fields in entries:
                    listing_id = fields.get("listing_id", "")
                    tenant_id = fields.get("tenant_id", "")
                    attempt = int(fields.get("attempt", "1"))
                    try:
                        await process_publish(listing_id)
                        await redis.xack(PUBLISH_STREAM_KEY, GROUP_NAME, msg_id)
                    except Exception as exc:
                        await redis.xack(PUBLISH_STREAM_KEY, GROUP_NAME, msg_id)
                        if attempt < MAX_RETRIES:
                            await asyncio.sleep(2**attempt)
                            await enqueue_publish(listing_id, tenant_id, attempt=attempt + 1)
                        else:
                            logger.error("Publish %s exhausted retries; sending to DLQ.", listing_id)
                            await send_to_dlq(listing_id, tenant_id, str(exc), dlq_key=PUBLISH_DLQ_KEY)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Publish loop error; sleeping 2s…")
            await asyncio.sleep(2)


async def _consume_enrichments(consumer_name: str) -> None:
    from app.services.enrichment_service import enrich_import_job

    redis = await get_redis()
    while True:
        try:
            try:
                messages = await redis.xreadgroup(
                    GROUP_NAME,
                    f"{consumer_name}-enrich",
                    {ENRICH_STREAM_KEY: ">"},
                    count=1,
                    block=2000,
                )
            except RedisTimeoutError:
                continue
            if not messages:
                continue
            for _stream_name, entries in messages:
                for msg_id, fields in entries:
                    import_id = fields.get("import_id", "")
                    tenant_id = fields.get("tenant_id", "")
                    prov = fields.get("provider") or None
                    mod = fields.get("model") or None
                    attempt = int(fields.get("attempt", "1"))
                    lease_key = f"lease:enrich:{import_id}"
                    lease_token = uuid.uuid4().hex
                    acquired = await redis.set(lease_key, lease_token, nx=True, ex=LEASE_TTL_SECONDS * 2)
                    if not acquired:
                        await redis.xack(ENRICH_STREAM_KEY, GROUP_NAME, msg_id)
                        continue
                    try:
                        await enrich_import_job(import_id, provider=prov, model=mod)
                        await redis.xack(ENRICH_STREAM_KEY, GROUP_NAME, msg_id)
                    except Exception as exc:
                        await redis.xack(ENRICH_STREAM_KEY, GROUP_NAME, msg_id)
                        if attempt < MAX_RETRIES:
                            logger.warning("Retrying enrichment %s (attempt %d/%d): %s", import_id, attempt + 1, MAX_RETRIES, exc)
                            await asyncio.sleep(2**attempt)
                            await enqueue_enrichment(import_id, tenant_id, provider=prov, model=mod, attempt=attempt + 1)
                        else:
                            logger.exception("Enrichment failed permanently for %s: %s", import_id, exc)
                            await send_to_dlq(import_id, tenant_id, str(exc), dlq_key=ENRICH_DLQ_KEY)
                            await publish_import_event(
                                import_id,
                                {
                                    "step": "ENRICHMENT_FAILED",
                                    "status": "PARTIALLY_COMPLETED",
                                    "message": f"AI enrichment error: {exc}",
                                },
                            )
                    finally:
                        await redis.eval(_LUA_RELEASE_LEASE, 1, lease_key, lease_token)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Enrichment loop error; sleeping 2s…")
            await asyncio.sleep(2)


async def _consume_imports(consumer_name: str) -> None:
    redis = await get_redis()
    while True:
        try:
            try:
                messages = await redis.xreadgroup(
                    GROUP_NAME,
                    consumer_name,
                    {STREAM_KEY: ">"},
                    count=1,
                    block=2000,
                )
            except RedisTimeoutError:
                continue
            if not messages:
                continue

            for _stream_name, entries in messages:
                for msg_id, fields in entries:
                    import_id = fields.get("import_id", "")
                    tenant_id = fields.get("tenant_id", "")
                    attempt = int(fields.get("attempt", "1"))
                    try:
                        await process_import(import_id)
                        await redis.xack(STREAM_KEY, GROUP_NAME, msg_id)
                    except RetryableError as exc:
                        await redis.xack(STREAM_KEY, GROUP_NAME, msg_id)
                        if attempt < MAX_RETRIES:
                            delay = 2**attempt
                            logger.warning(
                                "Retrying import %s (attempt %d/%d) in %ds: %s",
                                import_id,
                                attempt + 1,
                                MAX_RETRIES,
                                delay,
                                exc,
                            )
                            await asyncio.sleep(delay)
                            await enqueue_import(import_id, tenant_id, attempt=attempt + 1)
                        else:
                            logger.error("Import %s exhausted retries; sending to DLQ.", import_id)
                            await send_to_dlq(import_id, tenant_id, str(exc))
                            async with AsyncSessionLocal() as db:
                                res = await db.execute(
                                    select(ImportJob).where(ImportJob.id == import_id)
                                )
                                job = res.scalar_one_or_none()
                                if job is not None:
                                    job.status = "FAILED"
                                    job.completed_at = _now()
                                    job.error_summary = f"Failed after {MAX_RETRIES} attempts."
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
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Worker loop error; sleeping 2s…")
            await asyncio.sleep(2)


async def run_worker() -> None:
    """Long-running Redis Streams consumer loop with isolated stream workers."""
    validate_production_settings()
    consumer_name = f"worker-{uuid.uuid4().hex[:8]}"
    await ensure_consumer_group()
    recovered = await recover_stale_jobs()
    if recovered:
        logger.info("Recovered %d stale PROCESSING import job(s).", recovered)
    logger.info("Worker %s listening on streams '%s', '%s', '%s'…", consumer_name, STREAM_KEY, ENRICH_STREAM_KEY, PUBLISH_STREAM_KEY)

    await asyncio.gather(
        _consume_imports(consumer_name),
        _consume_enrichments(consumer_name),
        _consume_publishes(consumer_name),
    )


if __name__ == "__main__":
    asyncio.run(run_worker())
