from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes import ai, auth, catalog, mappings
from app.core.config import settings, validate_production_settings
from app.core.db import get_db
from app.core.metrics import CONTENT_TYPE_LATEST, generate_latest
from app.core.storage import ensure_bucket

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-5s | %(name)s | %(message)s",
)
http_logger = logging.getLogger("catalogiq.http")

SENSITIVE_KEYS = {"password", "password_hash", "token", "secret"}


def _redact(obj):
    if isinstance(obj, dict):
        return {
            k: ("***" if k.lower() in SENSITIVE_KEYS else _redact(v))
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
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-Id", str(uuid.uuid4()))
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


@app.get("/health")
async def health(request: Request):
    from app.core.db import engine
    from app.core.redis import get_redis
    from app.core.storage import get_s3_client
    from app.core.config import settings
    import sqlalchemy as sa

    checks: dict[str, str] = {}

    # Postgres
    try:
        async with engine.connect() as conn:
            await conn.execute(sa.text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception as e:
        checks["postgres"] = f"error: {e}"

    # Redis
    try:
        r = await get_redis()
        await r.ping()
        checks["redis"] = "ok"
    except Exception as e:
        checks["redis"] = f"error: {e}"

    # MinIO
    try:
        async with get_s3_client() as s3:
            await s3.head_bucket(Bucket=settings.S3_BUCKET)
        checks["minio"] = "ok"
    except Exception as e:
        checks["minio"] = f"error: {e}"

    all_ok = all(v == "ok" for v in checks.values())
    request_id = request.headers.get("X-Request-Id", "")
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={"data": checks, "request_id": request_id},
    )


@app.get("/metrics")
async def metrics(request: Request, db: AsyncSession = Depends(get_db)):
    """Operational metrics snapshot for monitoring & observability."""
    from app.models import ChannelListing, ImportJob, ReviewTask
    import sqlalchemy as sa

    imports_by_status = dict(
        (
            await db.execute(
                sa.select(ImportJob.status, sa.func.count(ImportJob.id)).group_by(ImportJob.status)
            )
        ).all()
    )
    pending_reviews = (
        await db.execute(
            sa.select(sa.func.count(ReviewTask.id)).where(ReviewTask.status == "PENDING")
        )
    ).scalar_one()
    published_listings = (
        await db.execute(
            sa.select(sa.func.count(ChannelListing.id)).where(ChannelListing.status == "PUBLISHED")
        )
    ).scalar_one()

    from app.core.queue import DLQ_KEY, ENRICH_DLQ_KEY, PUBLISH_DLQ_KEY
    from app.core.redis import get_redis

    dlq_depths: dict[str, int] = {}
    try:
        r = await get_redis()
        for k in (DLQ_KEY, ENRICH_DLQ_KEY, PUBLISH_DLQ_KEY):
            dlq_depths[k] = int(await r.xlen(k))
    except Exception:
        dlq_depths = {}

    return {
        "data": {
            "imports_by_status": imports_by_status,
            "pending_reviews": int(pending_reviews),
            "published_listings": int(published_listings),
            "dlq_depths": dlq_depths,
        },
        "request_id": request.headers.get("X-Request-Id", ""),
    }


@app.get("/metrics/prometheus")
async def prometheus_metrics():
    """Prometheus text-format metrics endpoint for scraping."""
    return PlainTextResponse(content=generate_latest().decode("utf-8"), media_type=CONTENT_TYPE_LATEST)
