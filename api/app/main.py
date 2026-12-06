from __future__ import annotations

import hmac
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.api.routes import admin, ai, auth, catalog, mappings
from app.core.config import settings, validate_production_settings
from app.core.db import get_db
from app.core.metrics import CONTENT_TYPE_LATEST, generate_latest
from app.core.storage import ensure_bucket

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-5s | %(name)s | %(message)s",
)
http_logger = logging.getLogger("catalogiq.http")

SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "token",
    "secret",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
)
_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _sanitize_request_id(raw: str | None) -> str:
    if raw and _REQ_ID_RE.fullmatch(raw.strip()):
        return raw.strip()
    return str(uuid.uuid4())


def _is_sensitive_key(key: str) -> bool:
    low = key.lower()
    return any(frag in low for frag in SENSITIVE_KEY_FRAGMENTS)


def _redact(obj):
    if isinstance(obj, dict):
        return {
            k: ("***" if _is_sensitive_key(str(k)) else _redact(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact(i) for i in obj]
    return obj


def _pretty_json(raw: bytes | str, limit: int = 1200) -> str:
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        parsed = _redact(json.loads(text))
        pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
    except Exception:
        return ""
    if len(pretty) > limit:
        return pretty[:limit] + "\n  ... (truncated)"
    return pretty


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_production_settings()
    await ensure_bucket()
    yield


app = FastAPI(
    title="CatalogIQ API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = _sanitize_request_id(request.headers.get("X-Request-Id"))
    request.state.request_id = request_id
    start = time.perf_counter()

    req_preview = ""
    ct = request.headers.get("content-type", "")
    is_prod = settings.ENV.lower() == "production"
    if not is_prod and "application/json" in ct:
        body_bytes = await request.body()
        req_preview = _pretty_json(body_bytes)

    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - start) * 1000
    response.headers["X-Request-Id"] = request_id

    resp_ct = response.headers.get("content-type", "")
    if "text/event-stream" in resp_ct:
        http_logger.info(
            "\n┌─ %s %s → %d (SSE stream opened, %.1f ms) [req=%s]\n└─",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            request_id[:8],
        )
        return response

    resp_preview = ""
    if not is_prod and "application/json" in resp_ct and hasattr(response, "body_iterator"):
        chunks = [chunk async for chunk in response.body_iterator]
        resp_bytes = b"".join(chunks)
        resp_preview = _pretty_json(resp_bytes)
        new_resp = Response(
            content=resp_bytes,
            status_code=response.status_code,
            headers=dict(response.headers),
            media_type=response.media_type,
        )
        response = new_resp

    lines = [
        f"\n┌─ {request.method} {request.url.path} → {response.status_code} ({elapsed_ms:.1f} ms) [req={request_id[:8]}]"
    ]
    if req_preview:
        lines.append(f"│ Request:\n{req_preview}")
    if resp_preview:
        lines.append(f"│ Response:\n{resp_preview}")
    lines.append("└─")
    http_logger.info("\n".join(lines))
    return response


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    request_id = request.headers.get("X-Request-Id", "")
    http_logger.exception("Unhandled exception [req=%s]: %s", request_id[:8], exc)
    err_msg = "Internal server error" if settings.ENV.lower() == "production" else str(exc)
    return JSONResponse(
        status_code=500,
        content={"error": err_msg, "request_id": request_id},
    )


app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(catalog.router, prefix="/api/v1/catalog", tags=["catalog"])
app.include_router(ai.router, prefix="/api/v1/ai", tags=["ai"])
app.include_router(mappings.router, prefix="/api/v1", tags=["mappings"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["admin"])


async def _authorize_metrics(request: Request, db: AsyncSession = Depends(get_db)):
    """Authorize internal Prometheus scrapers via Bearer token or authenticated tenant_admin."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer ") and settings.INTERNAL_METRICS_TOKEN:
        token = auth_header[7:].strip()
        if hmac.compare_digest(token, settings.INTERNAL_METRICS_TOKEN):
            return None
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid metrics token")
    user = await get_current_user(request=request, db=db, _cookie_doc=None)
    require_permission(user, "metrics.read")
    return user


@app.get("/livez")
async def livez():
    """Minimal public liveness probe."""
    return {"status": "ok"}


@app.get("/readyz")
@app.get("/health")
async def health(request: Request):
    from app.core.db import engine
    from app.core.redis import get_redis
    from app.core.storage import get_s3_client
    import sqlalchemy as sa

    request_id = getattr(request.state, "request_id", _sanitize_request_id(request.headers.get("X-Request-Id")))
    checks: dict[str, str] = {}

    # Postgres
    try:
        async with engine.connect() as conn:
            await conn.execute(sa.text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception:
        http_logger.warning("Readiness postgres check failed [req=%s]", request_id[:8], exc_info=True)
        checks["postgres"] = "unavailable"

    # Redis
    try:
        r = await get_redis()
        await r.ping()
        checks["redis"] = "ok"
    except Exception:
        http_logger.warning("Readiness redis check failed [req=%s]", request_id[:8], exc_info=True)
        checks["redis"] = "unavailable"

    # MinIO
    try:
        async with get_s3_client() as s3:
            await s3.head_bucket(Bucket=settings.S3_BUCKET)
        checks["minio"] = "ok"
    except Exception:
        http_logger.warning("Readiness minio check failed [req=%s]", request_id[:8], exc_info=True)
        checks["minio"] = "unavailable"

    all_ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={"data": checks, "request_id": request_id},
    )


@app.get("/metrics")
async def metrics(
    request: Request,
    db: AsyncSession = Depends(get_db),
    actor=Depends(_authorize_metrics),
):
    """Operational metrics snapshot (scoped to tenant for tenant_admin, global for internal token)."""
    from app.models import ChannelListing, ImportJob, ReviewTask
    import sqlalchemy as sa

    imp_stmt = sa.select(ImportJob.status, sa.func.count(ImportJob.id)).group_by(ImportJob.status)
    rev_stmt = sa.select(sa.func.count(ReviewTask.id)).where(ReviewTask.status == "PENDING")
    pub_stmt = sa.select(sa.func.count(ChannelListing.id)).where(ChannelListing.status == "PUBLISHED")
    if actor is not None:
        imp_stmt = imp_stmt.where(ImportJob.tenant_id == actor.tenant_id)
        rev_stmt = rev_stmt.where(ReviewTask.tenant_id == actor.tenant_id)
        pub_stmt = pub_stmt.where(ChannelListing.tenant_id == actor.tenant_id)

    imports_by_status = dict((await db.execute(imp_stmt)).all())
    pending_reviews = (await db.execute(rev_stmt)).scalar_one()
    published_listings = (await db.execute(pub_stmt)).scalar_one()

    dlq_depths: dict[str, int] = {}
    if actor is None:
        from app.core.queue import DLQ_KEY, ENRICH_DLQ_KEY, PUBLISH_DLQ_KEY
        from app.core.redis import get_redis

        try:
            r = await get_redis()
            for k in (DLQ_KEY, ENRICH_DLQ_KEY, PUBLISH_DLQ_KEY):
                dlq_depths[k] = int(await r.xlen(k))
        except Exception:
            dlq_depths = {}

    request_id = getattr(request.state, "request_id", _sanitize_request_id(request.headers.get("X-Request-Id")))
    return {
        "data": {
            "imports_by_status": imports_by_status,
            "pending_reviews": int(pending_reviews),
            "published_listings": int(published_listings),
            "dlq_depths": dlq_depths,
        },
        "request_id": request_id,
    }


@app.get("/metrics/prometheus")
async def prometheus_metrics(
    db: AsyncSession = Depends(get_db),
    _actor=Depends(_authorize_metrics),
):
    """Prometheus text-format metrics endpoint for scraping (refreshes queue/outbox gauges)."""
    import sqlalchemy as sa
    from app.core.db import engine
    from app.core.metrics import (
        DB_POOL_CHECKED_OUT,
        DB_POOL_OVERFLOW,
        DB_POOL_SIZE,
        OUTBOX_FAILED_COUNT,
        OUTBOX_OLDEST_PENDING_SECONDS,
        OUTBOX_PENDING_COUNT,
        QUEUE_DLQ_DEPTH,
        QUEUE_OLDEST_PENDING_SECONDS,
        QUEUE_PENDING_MESSAGES,
    )
    from app.core.queue import (
        DLQ_KEY,
        ENRICH_DLQ_KEY,
        ENRICH_STREAM_KEY,
        GROUP_NAME,
        PUBLISH_DLQ_KEY,
        PUBLISH_STREAM_KEY,
        STREAM_KEY,
    )
    from app.core.redis import get_redis
    from app.models import OutboxEvent

    try:
        from datetime import datetime, timezone

        pending_outbox = (
            await db.execute(
                sa.select(sa.func.count(OutboxEvent.id)).where(OutboxEvent.status == "PENDING")
            )
        ).scalar_one()
        failed_outbox = (
            await db.execute(
                sa.select(sa.func.count(OutboxEvent.id)).where(OutboxEvent.status == "FAILED")
            )
        ).scalar_one()
        oldest_pending = (
            await db.execute(
                sa.select(sa.func.min(OutboxEvent.created_at)).where(OutboxEvent.status == "PENDING")
            )
        ).scalar_one()
        OUTBOX_PENDING_COUNT.set(float(pending_outbox or 0))
        OUTBOX_FAILED_COUNT.set(float(failed_outbox or 0))
        if oldest_pending is not None:
            age_s = max(0.0, (datetime.now(timezone.utc) - oldest_pending).total_seconds())
            OUTBOX_OLDEST_PENDING_SECONDS.set(age_s)
        else:
            OUTBOX_OLDEST_PENDING_SECONDS.set(0.0)
    except Exception:
        pass

    try:
        r = await get_redis()
        for stream_key, dlq_key in (
            (STREAM_KEY, DLQ_KEY),
            (ENRICH_STREAM_KEY, ENRICH_DLQ_KEY),
            (PUBLISH_STREAM_KEY, PUBLISH_DLQ_KEY),
        ):
            QUEUE_DLQ_DEPTH.labels(stream_key).set(float(await r.xlen(dlq_key)))
            try:
                summary = await r.xpending(stream_key, GROUP_NAME)
                pending_cnt = int((summary or {}).get("pending", 0))
                QUEUE_PENDING_MESSAGES.labels(stream_key).set(float(pending_cnt))
                min_id = (summary or {}).get("min")
                if pending_cnt > 0 and min_id and "-" in str(min_id):
                    ts_ms = int(str(min_id).split("-", 1)[0])
                    age_s = max(0.0, time.time() - (ts_ms / 1000.0))
                    QUEUE_OLDEST_PENDING_SECONDS.labels(stream_key).set(age_s)
                else:
                    QUEUE_OLDEST_PENDING_SECONDS.labels(stream_key).set(0.0)
            except Exception:
                pass
    except Exception:
        pass

    try:
        pool = engine.pool
        if hasattr(pool, "size"):
            DB_POOL_SIZE.set(float(pool.size()))
        if hasattr(pool, "checkedout"):
            DB_POOL_CHECKED_OUT.set(float(pool.checkedout()))
        if hasattr(pool, "overflow"):
            DB_POOL_OVERFLOW.set(float(max(0, pool.overflow())))
    except Exception:
        pass

    return PlainTextResponse(content=generate_latest().decode("utf-8"), media_type=CONTENT_TYPE_LATEST)
