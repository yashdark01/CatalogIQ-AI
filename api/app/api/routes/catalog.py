from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import String, and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers import AIConfigError, is_provider_configured, resolve_provider_and_model
from app.api.deps import (
    get_accessible_supplier_ids,
    get_current_user,
    has_permission,
    require_permission,
    require_supplier_access,
)
from app.core.config import settings
from app.core.db import get_db
from app.core.queue import (
    flush_outbox_best_effort,
    import_events_channel,
    outbox_enqueue_enrichment,
    outbox_enqueue_import,
    outbox_enqueue_publish,
    outbox_enqueue_storage_delete,
    publish_import_event,
)
from app.core.redis import get_redis
from app.core.storage import put_object_stream, spool_upload_file
from app.models import (
    AuditEvent,
    CanonicalProduct,
    ChannelListing,
    EnrichmentRun,
    ImportJob,
    ProductMatch,
    ReviewTask,
    Supplier,
    SupplierFeedSchedule,
    SupplierMappingProfile,
    SupplierOffer,
    SupplierProduct,
    User,
)

router = APIRouter()

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".json"}
ALLOWED_CONTENT_TYPES = {
    "text/csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/json",
}


def _rid(request: Request) -> str:
    return request.headers.get("X-Request-Id", "")


def _envelope(data, request_id: str = "", meta: dict | None = None):
    res: dict = {"data": data, "request_id": request_id}
    if meta is not None:
        res["meta"] = meta
    return res


def _csv_safe_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR) on exported CSV cells."""
    s = "" if value is None else str(value)
    stripped = s.lstrip(" \t\r\n")
    if stripped and stripped[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    if s and s[0] in ("\t", "\r"):
        return "'" + s
    return s


def _parse_cursor(cursor: str | None) -> tuple[datetime, str | None] | None:
    if not cursor:
        return None
    raw = cursor
    if "|" not in raw and not (len(raw) >= 10 and raw[4] == "-" and raw[7] == "-"):
        try:
            padded = raw + "=" * (-len(raw) % 4)
            raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid cursor timestamp",
            ) from exc
    try:
        if "|" in raw:
            ts_str, item_id = raw.split("|", 1)
            return datetime.fromisoformat(ts_str), item_id or None
        return datetime.fromisoformat(raw), None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid cursor timestamp",
        ) from exc


def _format_cursor(created_at: datetime, item_id: str) -> str:
    token = f"{created_at.isoformat()}|{item_id}".encode("utf-8")
    return base64.urlsafe_b64encode(token).decode("ascii").rstrip("=")


def _apply_keyset_desc(stmt, model_cls, cursor_parsed: tuple[datetime, str | None] | None):
    if cursor_parsed is None:
        return stmt
    cur_dt, cur_id = cursor_parsed
    if cur_id:
        return stmt.where(
            or_(
                model_cls.created_at < cur_dt,
                and_(model_cls.created_at == cur_dt, model_cls.id < cur_id),
            )
        )
    return stmt.where(model_cls.created_at < cur_dt)


# ── Supplier schemas ──────────────────────────────────────────────────────────

class SupplierCreate(BaseModel):
    name: str


class SupplierOut(BaseModel):
    id: str
    tenant_id: str
    name: str
    created_at: str


def _supplier_out(s: Supplier) -> dict:
    return {
        "id": s.id,
        "tenant_id": s.tenant_id,
        "external_code": s.external_code,
        "name": s.name,
        "created_at": s.created_at.isoformat(),
    }


# ── Supplier routes ───────────────────────────────────────────────────────────

@router.get("/suppliers")
async def list_suppliers(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "suppliers.read")
    stmt = select(Supplier).where(Supplier.tenant_id == user.tenant_id)
    allowed_ids = await get_accessible_supplier_ids(user, db)
    if allowed_ids is not None:
        stmt = stmt.where(Supplier.id.in_(allowed_ids))
    result = await db.execute(stmt)
    suppliers = result.scalars().all()
    return _envelope([_supplier_out(s) for s in suppliers], _rid(request))


@router.post("/suppliers", status_code=status.HTTP_201_CREATED)
async def create_supplier(
    body: SupplierCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "suppliers.write")
    supplier = Supplier(tenant_id=user.tenant_id, name=body.name)
    db.add(supplier)
    await db.commit()
    await db.refresh(supplier)
    return _envelope(_supplier_out(supplier), _rid(request))


# ── Import schemas ────────────────────────────────────────────────────────────

def _import_out(job: ImportJob) -> dict:
    return {
        "id": job.id,
        "tenant_id": job.tenant_id,
        "supplier_id": job.supplier_id,
        "created_by": job.created_by,
        "status": job.status,
        "filename": job.filename,
        "content_type": job.content_type,
        "byte_size": job.byte_size,
        "checksum": job.checksum,
        "idempotency_key": job.idempotency_key,
        "mapping_version": job.mapping_version,
        "total_rows": job.total_rows,
        "processed_rows": job.processed_rows,
        "valid_rows": job.valid_rows,
        "review_rows": job.review_rows,
        "failed_rows": job.failed_rows,
        "error_rows": job.error_rows,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "error_summary": job.error_summary,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
    }


def _mapping_out(m: SupplierMappingProfile) -> dict:
    return {
        "id": m.id,
        "tenant_id": m.tenant_id,
        "supplier_id": m.supplier_id,
        "version": m.version,
        "fields": m.fields,
        "is_active": m.is_active,
        "created_at": m.created_at.isoformat(),
    }


def _product_row_out(p: SupplierProduct) -> dict:
    return {
        "id": p.id,
        "import_job_id": p.import_job_id,
        "source_record_key": p.source_record_key,
        "supplier_sku": p.supplier_sku,
        "raw_data": p.raw_data,
        "normalized_data": p.normalized_data,
        "status": p.status,
        "error_code": p.error_code,
        "error_detail": p.error_detail,
        "created_at": p.created_at.isoformat(),
    }


class MappingCreate(BaseModel):
    fields: dict[str, str]


class ImportUpdate(BaseModel):
    filename: str


# ── Supplier Mapping routes ───────────────────────────────────────────────────

@router.get("/suppliers/{supplier_id}/mappings")
async def list_supplier_mappings(
    supplier_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "mappings.read")
    await require_supplier_access(supplier_id, user, db)
    res = await db.execute(
        select(SupplierMappingProfile)
        .where(
            SupplierMappingProfile.tenant_id == user.tenant_id,
            SupplierMappingProfile.supplier_id == supplier_id,
        )
        .order_by(SupplierMappingProfile.version.desc())
    )
    return _envelope([_mapping_out(m) for m in res.scalars().all()], _rid(request))


@router.post("/suppliers/{supplier_id}/mappings", status_code=status.HTTP_201_CREATED)
async def create_supplier_mapping(
    supplier_id: str,
    body: MappingCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "supplier_mappings.write")

    sup_res = await db.execute(
        select(Supplier)
        .where(Supplier.id == supplier_id, Supplier.tenant_id == user.tenant_id)
        .with_for_update()
    )
    if sup_res.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found")

    max_ver = (
        await db.execute(
            select(func.coalesce(func.max(SupplierMappingProfile.version), 0)).where(
                SupplierMappingProfile.tenant_id == user.tenant_id,
                SupplierMappingProfile.supplier_id == supplier_id,
            )
        )
    ).scalar_one()
    next_version = int(max_ver) + 1
    await db.execute(
        update(SupplierMappingProfile)
        .where(
            SupplierMappingProfile.tenant_id == user.tenant_id,
            SupplierMappingProfile.supplier_id == supplier_id,
            SupplierMappingProfile.is_active.is_(True),
        )
        .values(is_active=False)
    )
    await db.flush()

    profile = SupplierMappingProfile(
        tenant_id=user.tenant_id,
        supplier_id=supplier_id,
        version=next_version,
        fields=body.fields,
        is_active=True,
    )
    db.add(profile)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent mapping profile version conflict; please retry.",
        ) from exc
    await db.refresh(profile)
    return _envelope(_mapping_out(profile), _rid(request))


@router.post("/suppliers/{supplier_id}/mappings/{profile_id}/activate")
async def activate_supplier_mapping_profile(
    supplier_id: str,
    profile_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Rollback/switch the active mapping profile version for a supplier atomically."""
    require_permission(user, "supplier_mappings.write")

    sup_res = await db.execute(
        select(Supplier)
        .where(Supplier.id == supplier_id, Supplier.tenant_id == user.tenant_id)
        .with_for_update()
    )
    if sup_res.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found")

    target = (
        await db.execute(
            select(SupplierMappingProfile).where(
                SupplierMappingProfile.id == profile_id,
                SupplierMappingProfile.supplier_id == supplier_id,
                SupplierMappingProfile.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping profile not found")

    await db.execute(
        update(SupplierMappingProfile)
        .where(
            SupplierMappingProfile.tenant_id == user.tenant_id,
            SupplierMappingProfile.supplier_id == supplier_id,
            SupplierMappingProfile.is_active.is_(True),
        )
        .values(is_active=False)
    )
    await db.flush()
    target.is_active = True
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="supplier_mapping_profile",
            entity_id=target.id,
            action="MAPPING_PROFILE_ACTIVATED",
            after_data={"supplier_id": supplier_id, "version": target.version},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    await db.refresh(target)
    return _envelope(_mapping_out(target), _rid(request))


# ── Import routes ─────────────────────────────────────────────────────────────

@router.post("/imports", status_code=status.HTTP_202_ACCEPTED)
async def create_import(
    request: Request,
    supplier_id: str = Form(...),
    file: UploadFile = File(...),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Role check
    require_permission(user, "imports.write")

    # Supplier access
    await require_supplier_access(supplier_id, user, db)

    # Supplier belongs to tenant
    result = await db.execute(
        select(Supplier).where(
            Supplier.id == supplier_id,
            Supplier.tenant_id == user.tenant_id,
        )
    )
    supplier = result.scalar_one_or_none()
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found")

    # Extension check before streaming payload
    filename = file.filename or "upload"
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Extension '{ext}' not allowed. Use one of {sorted(ALLOWED_EXTENSIONS)}",
        )

    # Stream upload in chunks into SpooledTemporaryFile while computing SHA-256
    try:
        spooled, byte_size, checksum = await spool_upload_file(file, settings.MAX_UPLOAD_BYTES)
    except ValueError as exc:
        if str(exc) == "PAYLOAD_TOO_LARGE":
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds {settings.MAX_UPLOAD_BYTES} bytes",
            ) from exc
        raise

    try:
        if byte_size == 0:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="File is empty")

        idem_key = idempotency_key or str(uuid.uuid4())

        # Idempotency check
        existing = await db.execute(
            select(ImportJob).where(
                ImportJob.tenant_id == user.tenant_id,
                ImportJob.idempotency_key == idem_key,
            )
        )
        existing_job = existing.scalar_one_or_none()
        if existing_job is not None:
            if existing_job.checksum != checksum:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency key already used with a different file",
                )
            return _envelope(_import_out(existing_job), _rid(request))

        # Stream upload to MinIO
        source_key = f"tenants/{user.tenant_id}/suppliers/{supplier_id}/imports/{idem_key}/source"
        content_type = file.content_type or "application/octet-stream"
        await put_object_stream(source_key, spooled, content_type)
    finally:
        spooled.close()

    # Persist job
    job = ImportJob(
        tenant_id=user.tenant_id,
        supplier_id=supplier_id,
        created_by=user.id,
        status="QUEUED",
        source_key=source_key,
        checksum=checksum,
        filename=filename,
        content_type=content_type,
        byte_size=byte_size,
        idempotency_key=idem_key,
    )
    tenant_id = user.tenant_id
    try:
        db.add(job)
        await db.flush()
        outbox_enqueue_import(db, job.id, tenant_id, correlation_id=_rid(request))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        winner_res = await db.execute(
            select(ImportJob).where(
                ImportJob.tenant_id == tenant_id,
                ImportJob.idempotency_key == idem_key,
            )
        )
        winner = winner_res.scalar_one_or_none()
        if winner is None:
            raise
        if winner.checksum != checksum:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency key already used with a different file",
            ) from exc
        return _envelope(_import_out(winner), _rid(request))
    await db.refresh(job)
    await flush_outbox_best_effort()
    return _envelope(_import_out(job), _rid(request))


@router.get("/imports")
async def list_imports(
    request: Request,
    supplier_id: Optional[str] = Query(default=None),
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.read")
    stmt = select(ImportJob).where(ImportJob.tenant_id == user.tenant_id)
    allowed_ids = await get_accessible_supplier_ids(user, db)
    if allowed_ids is not None:
        stmt = stmt.where(ImportJob.supplier_id.in_(allowed_ids))
    if supplier_id:
        if not has_permission(user.role, "suppliers.read_all"):
            await require_supplier_access(supplier_id, user, db)
        stmt = stmt.where(ImportJob.supplier_id == supplier_id)
    cursor_dt = _parse_cursor(cursor)
    if cursor_dt is not None:
        stmt = stmt.where(ImportJob.created_at < cursor_dt)
    stmt = stmt.order_by(ImportJob.created_at.desc()).limit(limit)
    res = await db.execute(stmt)
    return _envelope([_import_out(j) for j in res.scalars().all()], _rid(request))


@router.get("/imports/{import_id}")
async def get_import(
    import_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.read")
    result = await db.execute(
        select(ImportJob).where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    if not has_permission(user.role, "suppliers.read_all"):
        if not job.supplier_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No access to this supplier")
        await require_supplier_access(job.supplier_id, user, db)
    return _envelope(_import_out(job), _rid(request))


@router.post("/imports/{import_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_import(
    import_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.write")

    result = await db.execute(
        select(ImportJob).where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")

    if job.supplier_id:
        await require_supplier_access(job.supplier_id, user, db)
    elif not has_permission(user.role, "suppliers.read_all"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")
    if job.status not in {"FAILED", "PARTIALLY_COMPLETED", "CANCELLED"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot retry job in status '{job.status}'",
        )

    redis = await get_redis()
    await redis.delete(f"cancel:import:{import_id}")
    job.status = "QUEUED"
    job.error_summary = None
    outbox_enqueue_import(db, job.id, user.tenant_id, correlation_id=_rid(request))
    await db.commit()
    await db.refresh(job)
    await flush_outbox_best_effort()
    return _envelope(_import_out(job), _rid(request))


@router.post("/imports/{import_id}/cancel")
async def cancel_import(
    import_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.write")

    result = await db.execute(
        select(ImportJob)
        .where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
        .with_for_update()
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")

    if job.supplier_id:
        await require_supplier_access(job.supplier_id, user, db)
    elif not has_permission(user.role, "suppliers.read_all"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")
    if job.status not in {"QUEUED", "PROCESSING", "AWAITING_APPROVAL"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel job in status '{job.status}'",
        )

    redis = await get_redis()
    await redis.set(f"cancel:import:{import_id}", "1", ex=3600)
    if job.status == "PROCESSING" and await redis.exists(f"lock:import:{import_id}"):
        job.status = "CANCEL_REQUESTED"
        job.error_summary = "Cancellation requested by user."
    else:
        job.status = "CANCELLED"
        job.error_summary = "Cancelled by user."
    await db.commit()
    await db.refresh(job)
    await publish_import_event(
        import_id,
        {
            "step": job.status,
            "status": job.status,
            "message": job.error_summary or "Import cancelled by user.",
            "total_rows": job.total_rows,
            "processed_rows": job.processed_rows,
            "valid_rows": job.valid_rows,
            "review_rows": job.review_rows,
            "failed_rows": job.failed_rows,
            "mapping_version": job.mapping_version,
        },
    )
    return _envelope(_import_out(job), _rid(request))


@router.patch("/imports/{import_id}")
async def update_import(
    import_id: str,
    body: ImportUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.write")

    result = await db.execute(
        select(ImportJob).where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")

    if job.supplier_id:
        await require_supplier_access(job.supplier_id, user, db)
    elif not has_permission(user.role, "suppliers.read_all"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")
    cleaned = body.filename.strip()
    if not cleaned:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Filename cannot be empty")
    job.filename = cleaned
    await db.commit()
    await db.refresh(job)
    return _envelope(_import_out(job), _rid(request))


@router.delete("/imports/{import_id}")
async def delete_import(
    import_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.write")

    result = await db.execute(
        select(ImportJob)
        .where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
        .with_for_update()
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")

    if job.supplier_id:
        await require_supplier_access(job.supplier_id, user, db)
    elif not has_permission(user.role, "suppliers.read_all"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")
    redis = await get_redis()
    if job.status in {"PROCESSING", "CANCEL_REQUESTED"} or await redis.exists(f"lock:import:{import_id}"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cancel the running job before deleting it",
        )

    source_key_to_delete = job.source_key
    before_snapshot = {
        "filename": job.filename,
        "status": job.status,
        "supplier_id": job.supplier_id,
        "source_key": source_key_to_delete,
    }

    sp_ids_res = await db.execute(
        select(SupplierProduct.id).where(
            SupplierProduct.import_job_id == import_id,
            SupplierProduct.tenant_id == user.tenant_id,
        )
    )
    sp_ids = list(sp_ids_res.scalars().all())
    if sp_ids:
        for model in (ReviewTask, EnrichmentRun, ProductMatch, SupplierOffer):
            await db.execute(
                delete(model).where(
                    model.supplier_product_id.in_(sp_ids),
                    model.tenant_id == user.tenant_id,
                )
            )
        await db.execute(
            delete(SupplierProduct).where(
                SupplierProduct.id.in_(sp_ids),
                SupplierProduct.tenant_id == user.tenant_id,
            )
        )
    await db.delete(job)
    if source_key_to_delete:
        outbox_enqueue_storage_delete(db, user.tenant_id, import_id, source_key_to_delete)
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="import_job",
            entity_id=import_id,
            action="IMPORT_DELETED",
            before_data=before_snapshot,
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    await flush_outbox_best_effort()
    return _envelope({"deleted": True, "id": import_id}, _rid(request))


@router.get("/imports/{import_id}/rows")
async def list_import_rows(
    import_id: str,
    request: Request,
    row_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.read")
    job_res = await db.execute(
        select(ImportJob).where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
    )
    job = job_res.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    if not has_permission(user.role, "suppliers.read_all"):
        if not job.supplier_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No access to this supplier")
        await require_supplier_access(job.supplier_id, user, db)

    stmt = select(SupplierProduct).where(
        SupplierProduct.import_job_id == import_id,
        SupplierProduct.tenant_id == user.tenant_id,
    )
    if row_status:
        stmt = stmt.where(SupplierProduct.status == row_status.upper())
    stmt = stmt.order_by(SupplierProduct.created_at.asc()).limit(limit).offset(offset)
    res = await db.execute(stmt)
    return _envelope([_product_row_out(p) for p in res.scalars().all()], _rid(request))


@router.get("/imports/{import_id}/rows/export")
async def export_import_rows_csv(
    import_id: str,
    row_status: Optional[str] = Query(default="FAILED", alias="status"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.read")
    job_res = await db.execute(
        select(ImportJob).where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
    )
    job = job_res.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    if not has_permission(user.role, "suppliers.read_all"):
        if not job.supplier_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No access to this supplier")
        await require_supplier_access(job.supplier_id, user, db)

    stmt = select(SupplierProduct).where(
        SupplierProduct.import_job_id == import_id,
        SupplierProduct.tenant_id == user.tenant_id,
    )
    if row_status:
        stmt = stmt.where(SupplierProduct.status == row_status.upper())
    stmt = stmt.order_by(SupplierProduct.created_at.asc())
    res = await db.execute(stmt)
    items = res.scalars().all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["row_key", "supplier_sku", "status", "error_code", "error_detail"])
    for p in items:
        writer.writerow([
            _csv_safe_cell(p.source_record_key),
            _csv_safe_cell(p.supplier_sku),
            _csv_safe_cell(p.status),
            _csv_safe_cell(p.error_code),
            _csv_safe_cell(p.error_detail),
        ])
    buf.seek(0)
    filename = f"import_{import_id[:8]}_{(row_status or 'all').lower()}_rows.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/imports/{import_id}/events")
async def stream_import_events(
    import_id: str,
    watch: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Server-Sent Events stream of live workflow steps and row counts."""
    require_permission(user, "imports.read")
    job_res = await db.execute(
        select(ImportJob).where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
    )
    job = job_res.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    if not has_permission(user.role, "suppliers.read_all"):
        if not job.supplier_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No access to this supplier")
        await require_supplier_access(job.supplier_id, user, db)

    terminal_statuses = {"COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED", "FAILED", "DONE"}
    terminal_steps = terminal_statuses | {"ENRICHMENT_COMPLETED", "ENRICHMENT_FAILED"}
    initial_payload = {
        "import_id": job.id,
        "step": job.status,
        "status": job.status,
        "message": job.error_summary or f"Current status: {job.status}",
        "total_rows": job.total_rows,
        "processed_rows": job.processed_rows,
        "valid_rows": job.valid_rows,
        "review_rows": job.review_rows,
        "failed_rows": job.failed_rows,
        "mapping_version": job.mapping_version,
        "error_summary": job.error_summary,
    }

    async def event_generator():
        yield f"data: {json.dumps(initial_payload)}\n\n"
        if job.status in terminal_statuses and watch != "enrich":
            return

        redis = await get_redis()
        pubsub = redis.pubsub()
        channel = import_events_channel(import_id)
        await pubsub.subscribe(channel)
        try:
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
                if msg is None:
                    yield ": heartbeat\n\n"
                    continue
                data_str = msg["data"]
                yield f"data: {data_str}\n\n"
                try:
                    parsed = json.loads(data_str)
                    step = parsed.get("step")
                    if watch == "enrich":
                        if step in {"ENRICHMENT_COMPLETED", "ENRICHMENT_FAILED"}:
                            return
                    elif parsed.get("status") in terminal_statuses or step in terminal_steps:
                        return
                except json.JSONDecodeError:
                    pass
        except asyncio.CancelledError:
            return
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ── AI Enrichment, Canonical Products & Review Queue ──────────────────────────

class EnrichRequest(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None


class ReviewDecisionRequest(BaseModel):
    decision: str  # APPROVED | REJECTED | EDIT_APPROVE | MERGE
    note: Optional[str] = None
    expected_version: Optional[int] = None
    field_overrides: dict = {}
    target_canonical_id: Optional[str] = None


class PublishRequest(BaseModel):
    channel: str  # amazon_sandbox | shopify_sandbox | flipkart_sandbox


@router.post("/imports/{import_id}/enrich", status_code=status.HTTP_202_ACCEPTED)
async def trigger_enrichment(
    import_id: str,
    request: Request,
    body: EnrichRequest = EnrichRequest(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "imports.write")

    job_res = await db.execute(
        select(ImportJob).where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
    )
    job = job_res.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")

    if job.supplier_id:
        await require_supplier_access(job.supplier_id, user, db)
    elif not has_permission(user.role, "suppliers.read_all"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")
    if job.status not in {"COMPLETED", "PARTIALLY_COMPLETED"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Import job must finish ingestion before enrichment",
        )

    try:
        prov, mod = resolve_provider_and_model(body.provider, body.model)
    except AIConfigError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if not is_provider_configured(prov):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"API key for provider '{prov}' is not configured in .env",
        )

    outbox_enqueue_enrichment(db, job.id, user.tenant_id, provider=prov, model=mod, correlation_id=_rid(request))
    await db.commit()
    await flush_outbox_best_effort()
    return _envelope(
        {"import_id": job.id, "provider": prov, "model": mod, "queued": True},
        _rid(request),
    )


@router.get("/products")
async def list_products(
    request: Request,
    q: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    product_status: Optional[str] = Query(default=None, alias="status"),
    category_path: Optional[str] = Query(default=None),
    family_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    cursor: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "products.read")
    stmt = select(CanonicalProduct).where(CanonicalProduct.tenant_id == user.tenant_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            CanonicalProduct.canonical_title.ilike(like)
            | CanonicalProduct.brand.ilike(like)
            | CanonicalProduct.model.ilike(like)
            | CanonicalProduct.category_path.ilike(like)
        )
    if brand and brand.strip():
        stmt = stmt.where(CanonicalProduct.brand.ilike(brand.strip()))
    if product_status and product_status.strip():
        stmt = stmt.where(CanonicalProduct.status == product_status.strip().upper())
    if category_path and category_path.strip():
        stmt = stmt.where(CanonicalProduct.category_path == category_path.strip())
    if family_id and family_id.strip():
        stmt = stmt.where(CanonicalProduct.family_id == family_id.strip())
    cursor_parsed = _parse_cursor(cursor)
    if cursor_parsed is not None:
        stmt = _apply_keyset_desc(stmt, CanonicalProduct, cursor_parsed)
    stmt = stmt.order_by(CanonicalProduct.created_at.desc(), CanonicalProduct.id.desc()).limit(limit + 1)
    if cursor_parsed is None:
        stmt = stmt.offset(offset)
    rows = (await db.execute(stmt)).scalars().all()
    has_more = len(rows) > limit
    products = rows[:limit]
    if not products:
        return _envelope([], _rid(request), meta={"next_cursor": None, "has_more": False})

    product_ids = [p.id for p in products]
    all_offers = (
        await db.execute(
            select(SupplierOffer).where(
                SupplierOffer.canonical_product_id.in_(product_ids),
                SupplierOffer.tenant_id == user.tenant_id,
            )
        )
    ).scalars().all()
    offers_by_cp: dict[str, list[SupplierOffer]] = {}
    for o in all_offers:
        if o.canonical_product_id:
            offers_by_cp.setdefault(o.canonical_product_id, []).append(o)

    items = []
    for p in products:
        offers = offers_by_cp.get(p.id, [])
        items.append(
            {
                "id": p.id,
                "family_id": p.family_id,
                "canonical_title": p.canonical_title,
                "brand": p.brand,
                "model": p.model,
                "category_path": p.category_path,
                "attributes": p.attributes,
                "quality_score": p.quality_score,
                "status": p.status,
                "offer_count": len(offers),
                "offers": [
                    {
                        "id": o.id,
                        "supplier_id": o.supplier_id,
                        "supplier_sku": o.supplier_sku,
                        "price": str(o.price) if o.price is not None else None,
                        "currency": o.currency,
                    }
                    for o in offers
                ],
                "created_at": p.created_at.isoformat(),
            }
        )
    next_cursor = _format_cursor(products[-1].created_at, products[-1].id) if has_more and products else None
    return _envelope(items, _rid(request), meta={"next_cursor": next_cursor, "has_more": has_more})


class OfferUpdateRequest(BaseModel):
    is_preferred: Optional[bool] = None
    landed_cost: Optional[float] = Field(default=None, ge=0.0)
    moq: Optional[int] = Field(default=None, ge=1)
    lead_time_days: Optional[int] = Field(default=None, ge=0)
    availability: Optional[Literal["IN_STOCK", "OUT_OF_STOCK", "PREORDER", "DISCONTINUED"]] = None


class ProductFamilyAssignRequest(BaseModel):
    canonical_product_ids: list[str] = Field(min_length=1)
    family_id: Optional[str] = None


class RerunRowsRequest(BaseModel):
    supplier_product_ids: list[str] = Field(default_factory=list)
    row_status: Optional[Literal["FAILED", "REVIEW"]] = None
    trigger_enrichment: bool = False


@router.patch("/offers/{offer_id}")
async def update_supplier_offer(
    offer_id: str,
    body: OfferUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Update supplier offer lifecycle metadata (preferred flag, landed cost, MOQ, lead time, availability)."""
    require_permission(user, "products.approve")
    offer = (
        await db.execute(
            select(SupplierOffer).where(
                SupplierOffer.id == offer_id,
                SupplierOffer.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if offer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offer not found")

    if body.is_preferred is True and offer.canonical_product_id:
        await db.execute(
            update(SupplierOffer)
            .where(
                SupplierOffer.tenant_id == user.tenant_id,
                SupplierOffer.canonical_product_id == offer.canonical_product_id,
                SupplierOffer.id != offer.id,
            )
            .values(is_preferred=False)
        )

    if body.is_preferred is not None:
        offer.is_preferred = body.is_preferred
    if body.landed_cost is not None:
        offer.landed_cost = body.landed_cost
    if body.moq is not None:
        offer.moq = body.moq
    if body.lead_time_days is not None:
        offer.lead_time_days = body.lead_time_days
    if body.availability is not None:
        offer.availability = body.availability

    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="supplier_offer",
            entity_id=offer.id,
            action="OFFER_UPDATED",
            after_data={
                "is_preferred": offer.is_preferred,
                "landed_cost": str(offer.landed_cost) if offer.landed_cost is not None else None,
                "moq": offer.moq,
                "lead_time_days": offer.lead_time_days,
                "availability": offer.availability,
            },
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope(
        {
            "id": offer.id,
            "is_preferred": offer.is_preferred,
            "landed_cost": str(offer.landed_cost) if offer.landed_cost is not None else None,
            "moq": offer.moq,
            "lead_time_days": offer.lead_time_days,
            "availability": offer.availability,
        },
        _rid(request),
    )


@router.post("/products/family")
async def assign_product_family(
    body: ProductFamilyAssignRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Group multiple canonical products under a shared product family identifier."""
    require_permission(user, "products.approve")
    fam_id = (body.family_id or str(uuid.uuid4())).strip()
    ids = list(dict.fromkeys(body.canonical_product_ids))
    rows = (
        await db.execute(
            select(CanonicalProduct).where(
                CanonicalProduct.tenant_id == user.tenant_id,
                CanonicalProduct.id.in_(ids),
            )
        )
    ).scalars().all()
    if len(rows) != len(ids):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or more products not found")
    for cp in rows:
        cp.family_id = fam_id
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="product_family",
            entity_id=fam_id,
            action="PRODUCT_FAMILY_ASSIGNED",
            after_data={"canonical_product_ids": ids},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope({"family_id": fam_id, "updated_count": len(rows)}, _rid(request))


@router.post("/imports/{import_id}/rows/rerun")
async def rerun_import_rows(
    import_id: str,
    body: RerunRowsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Re-validate selected supplier product rows against active mapping profile (and optionally enrich)."""
    require_permission(user, "imports.write")
    job = (
        await db.execute(
            select(ImportJob).where(ImportJob.id == import_id, ImportJob.tenant_id == user.tenant_id)
        )
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    if job.supplier_id:
        await require_supplier_access(job.supplier_id, user, db)
    elif not has_permission(user.role, "suppliers.read_all"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")

    from app.services.validation import validate_and_normalise_row

    stmt = select(SupplierProduct).where(
        SupplierProduct.import_job_id == import_id,
        SupplierProduct.tenant_id == user.tenant_id,
    )
    if body.supplier_product_ids:
        stmt = stmt.where(SupplierProduct.id.in_(body.supplier_product_ids))
    elif body.row_status:
        stmt = stmt.where(SupplierProduct.status == body.row_status)
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide supplier_product_ids or row_status",
        )

    rows = (await db.execute(stmt)).scalars().all()
    if not rows:
        return _envelope({"updated": 0, "status_counts": {}, "enrichment_queued": False}, _rid(request))

    # Load active mapping profiles per supplier
    sup_ids = list({r.supplier_id for r in rows if r.supplier_id})
    profile_map: dict[str, dict[str, str]] = {}
    if sup_ids:
        profiles = (
            await db.execute(
                select(SupplierMappingProfile).where(
                    SupplierMappingProfile.tenant_id == user.tenant_id,
                    SupplierMappingProfile.supplier_id.in_(sup_ids),
                    SupplierMappingProfile.is_active.is_(True),
                )
            )
        ).scalars().all()
        for prof in profiles:
            profile_map[prof.supplier_id] = prof.fields

    counts = {"VALID": 0, "REVIEW": 0, "FAILED": 0}
    for sp in rows:
        fmap = profile_map.get(sp.supplier_id) if sp.supplier_id else None
        r_status, sku, normalized, err_code, err_detail = validate_and_normalise_row(
            sp.raw_data or {}, fmap
        )
        sp.status = r_status
        sp.supplier_sku = sku
        sp.normalized_data = normalized
        sp.error_code = err_code
        sp.error_detail = err_detail
        sp.version += 1
        counts[r_status] = counts.get(r_status, 0) + 1

    # Recompute exact job counters
    all_rows_statuses = (
        await db.execute(
            select(SupplierProduct.status).where(
                SupplierProduct.import_job_id == import_id,
                SupplierProduct.tenant_id == user.tenant_id,
            )
        )
    ).scalars().all()
    job.valid_rows = sum(1 for s in all_rows_statuses if s == "VALID")
    job.review_rows = sum(1 for s in all_rows_statuses if s == "REVIEW")
    job.failed_rows = sum(1 for s in all_rows_statuses if s == "FAILED")
    job.error_rows = job.failed_rows
    if job.status in {"COMPLETED", "PARTIALLY_COMPLETED"}:
        job.status = "COMPLETED" if (job.failed_rows == 0 and job.review_rows == 0) else "PARTIALLY_COMPLETED"

    if body.trigger_enrichment:
        outbox_enqueue_enrichment(db, job.id, user.tenant_id, correlation_id=_rid(request))

    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="import_job",
            entity_id=job.id,
            action="IMPORT_ROWS_RERUN",
            after_data={"updated": len(rows), "counts": counts, "trigger_enrichment": body.trigger_enrichment},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    if body.trigger_enrichment:
        await flush_outbox_best_effort()
    return _envelope(
        {"updated": len(rows), "status_counts": counts, "enrichment_queued": body.trigger_enrichment},
        _rid(request),
    )


@router.get("/suppliers/{supplier_id}/feeds")
async def list_supplier_feeds(
    supplier_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "suppliers.read")
    await require_supplier_access(supplier_id, user, db, verify_exists=True)
    feeds = (
        await db.execute(
            select(SupplierFeedSchedule)
            .where(
                SupplierFeedSchedule.tenant_id == user.tenant_id,
                SupplierFeedSchedule.supplier_id == supplier_id,
            )
            .order_by(SupplierFeedSchedule.created_at.desc())
        )
    ).scalars().all()
    return _envelope(
        [
            {
                "id": f.id,
                "supplier_id": f.supplier_id,
                "feed_url": f.feed_url,
                "format": f.format,
                "interval_minutes": f.interval_minutes,
                "is_enabled": f.is_enabled,
                "last_status": f.last_status,
                "last_error": f.last_error,
                "last_run_at": f.last_run_at.isoformat() if f.last_run_at else None,
                "next_run_at": f.next_run_at.isoformat() if f.next_run_at else None,
            }
            for f in feeds
        ],
        _rid(request),
    )


class FeedScheduleCreate(BaseModel):
    feed_url: str = Field(min_length=8, max_length=2000)
    format: Literal["csv", "json", "xlsx"] = "csv"
    interval_minutes: int = Field(default=60, ge=5, le=10080)
    is_enabled: bool = True


class FeedScheduleUpdate(BaseModel):
    feed_url: Optional[str] = Field(default=None, min_length=8, max_length=2000)
    interval_minutes: Optional[int] = Field(default=None, ge=5, le=10080)
    is_enabled: Optional[bool] = None


@router.post("/suppliers/{supplier_id}/feeds", status_code=status.HTTP_201_CREATED)
async def create_supplier_feed(
    supplier_id: str,
    body: FeedScheduleCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "suppliers.write")
    await require_supplier_access(supplier_id, user, db, verify_exists=True)

    from app.services.feed_sync import validate_feed_url

    try:
        clean_url = validate_feed_url(body.feed_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    sched = SupplierFeedSchedule(
        tenant_id=user.tenant_id,
        supplier_id=supplier_id,
        created_by=user.id,
        feed_url=clean_url,
        format=body.format,
        interval_minutes=body.interval_minutes,
        is_enabled=body.is_enabled,
    )
    db.add(sched)
    await db.commit()
    await db.refresh(sched)
    return _envelope(
        {
            "id": sched.id,
            "supplier_id": sched.supplier_id,
            "feed_url": sched.feed_url,
            "format": sched.format,
            "interval_minutes": sched.interval_minutes,
            "is_enabled": sched.is_enabled,
        },
        _rid(request),
    )


@router.patch("/feeds/{feed_id}")
async def update_supplier_feed(
    feed_id: str,
    body: FeedScheduleUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "suppliers.write")
    sched = (
        await db.execute(
            select(SupplierFeedSchedule).where(
                SupplierFeedSchedule.id == feed_id,
                SupplierFeedSchedule.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if sched is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feed schedule not found")

    if body.feed_url is not None:
        from app.services.feed_sync import validate_feed_url

        try:
            sched.feed_url = validate_feed_url(body.feed_url)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    if body.interval_minutes is not None:
        sched.interval_minutes = body.interval_minutes
    if body.is_enabled is not None:
        sched.is_enabled = body.is_enabled
    await db.commit()
    return _envelope({"id": sched.id, "is_enabled": sched.is_enabled}, _rid(request))


@router.delete("/feeds/{feed_id}")
async def delete_supplier_feed(
    feed_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "suppliers.write")
    sched = (
        await db.execute(
            select(SupplierFeedSchedule).where(
                SupplierFeedSchedule.id == feed_id,
                SupplierFeedSchedule.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if sched is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feed schedule not found")
    await db.delete(sched)
    await db.commit()
    return _envelope({"deleted": True, "id": feed_id}, _rid(request))


@router.get("/taxonomy")
async def get_controlled_taxonomy(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Return the controlled canonical taxonomy paths and leaf concept keywords."""
    require_permission(user, "catalog.read")
    from app.ai.taxonomy import CANONICAL_CATEGORY_TAXONOMY

    return _envelope(
        [
            {"category_path": path, "keywords": list(kws)}
            for path, kws in sorted(CANONICAL_CATEGORY_TAXONOMY.items())
        ],
        _rid(request),
    )


@router.get("/reviews")
async def list_reviews(
    request: Request,
    review_status: str = Query(default="PENDING", alias="status"),
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "reviews.read")
    stmt = select(ReviewTask).where(
        ReviewTask.tenant_id == user.tenant_id,
        ReviewTask.status == review_status.upper(),
    )
    cursor_parsed = _parse_cursor(cursor)
    if cursor_parsed is not None:
        stmt = _apply_keyset_desc(stmt, ReviewTask, cursor_parsed)
    raw_tasks = (
        await db.execute(
            stmt.order_by(ReviewTask.created_at.desc(), ReviewTask.id.desc()).limit(limit + 1)
        )
    ).scalars().all()
    has_more = len(raw_tasks) > limit
    tasks = raw_tasks[:limit]
    if not tasks:
        return _envelope([], _rid(request), meta={"next_cursor": None, "has_more": False})

    sp_ids = list({t.supplier_product_id for t in tasks})
    cp_ids = list({t.canonical_product_id for t in tasks if t.canonical_product_id})

    sp_map = {
        sp.id: sp
        for sp in (
            await db.execute(
                select(SupplierProduct).where(
                    SupplierProduct.id.in_(sp_ids),
                    SupplierProduct.tenant_id == user.tenant_id,
                )
            )
        ).scalars().all()
    }
    er_map: dict[str, EnrichmentRun] = {}
    for er in (
        await db.execute(
            select(EnrichmentRun)
            .where(
                EnrichmentRun.supplier_product_id.in_(sp_ids),
                EnrichmentRun.tenant_id == user.tenant_id,
            )
            .order_by(EnrichmentRun.created_at.desc())
        )
    ).scalars().all():
        er_map.setdefault(er.supplier_product_id, er)

    pm_map: dict[str, ProductMatch] = {}
    for pm in (
        await db.execute(
            select(ProductMatch)
            .where(
                ProductMatch.supplier_product_id.in_(sp_ids),
                ProductMatch.tenant_id == user.tenant_id,
            )
            .order_by(ProductMatch.is_current.desc(), ProductMatch.created_at.desc())
        )
    ).scalars().all():
        pm_map.setdefault(pm.supplier_product_id, pm)

    cp_map: dict[str, CanonicalProduct] = {}
    if cp_ids:
        cp_map = {
            cp.id: cp
            for cp in (
                await db.execute(
                    select(CanonicalProduct).where(
                        CanonicalProduct.id.in_(cp_ids),
                        CanonicalProduct.tenant_id == user.tenant_id,
                    )
                )
            ).scalars().all()
        }

    out = []
    for t in tasks:
        sp = sp_map.get(t.supplier_product_id)
        er = er_map.get(t.supplier_product_id)
        pm = pm_map.get(t.supplier_product_id)
        cp = cp_map.get(t.canonical_product_id) if t.canonical_product_id else None

        out.append(
            {
                "id": t.id,
                "status": t.status,
                "priority": t.priority,
                "assigned_to": t.assigned_to,
                "reason": t.reason,
                "decision": t.decision,
                "supplier_product_id": t.supplier_product_id,
                "supplier_product_version": sp.version if sp else 1,
                "canonical_product_id": t.canonical_product_id,
                "canonical_product": (
                    {
                        "id": cp.id,
                        "canonical_title": cp.canonical_title,
                        "brand": cp.brand,
                        "model": cp.model,
                        "category_path": cp.category_path,
                    }
                    if cp
                    else None
                ),
                "supplier_sku": sp.supplier_sku if sp else None,
                "raw_data": sp.raw_data if sp else None,
                "normalized_data": sp.normalized_data if sp else None,
                "enrichment": er.output if er else None,
                "model_name": er.model_name if er else None,
                "match": (
                    {
                        "score": float(pm.score) if pm.score is not None else 0.0,
                        "decision": pm.decision,
                        "evidence": pm.evidence,
                        "feature_scores": pm.feature_scores,
                        "canonical_product_id": pm.canonical_product_id,
                    }
                    if pm
                    else None
                ),
                "created_at": t.created_at.isoformat(),
            }
        )
    next_cursor = _format_cursor(tasks[-1].created_at, tasks[-1].id) if has_more and tasks else None
    return _envelope(out, _rid(request), meta={"next_cursor": next_cursor, "has_more": has_more})


@router.post("/reviews/{review_id}/assign")
async def assign_review(
    review_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "reviews.write")

    task = (
        await db.execute(
            select(ReviewTask).where(
                ReviewTask.id == review_id,
                ReviewTask.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review task not found")

    task.assigned_to = user.id
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="review_task",
            entity_id=task.id,
            action="ASSIGNED",
            after_data={"assigned_to": user.id},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope({"id": task.id, "assigned_to": task.assigned_to}, _rid(request))


@router.post("/reviews/{review_id}/decide")
async def decide_review(
    review_id: str,
    body: ReviewDecisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "reviews.write")

    decision = body.decision.upper()
    if decision not in {"APPROVED", "REJECTED", "EDIT_APPROVE", "MERGE"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Decision must be APPROVED, EDIT_APPROVE, MERGE, or REJECTED",
        )

    task = (
        await db.execute(
            select(ReviewTask).where(
                ReviewTask.id == review_id,
                ReviewTask.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review task not found")

    sp = (
        await db.execute(
            select(SupplierProduct).where(SupplierProduct.id == task.supplier_product_id)
        )
    ).scalar_one_or_none()
    if sp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier product not found")

    # Optimistic concurrency check
    if body.expected_version is not None and sp.version != body.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stale version {body.expected_version}; current version is {sp.version}. Reload and retry.",
        )

    before_snapshot: dict = {"status": task.status, "version": sp.version}
    sp.version += 1
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    task.status = "REJECTED" if decision == "REJECTED" else "APPROVED"
    task.decision = decision
    task.resolved_by = user.id
    task.resolution_note = body.note
    task.resolved_at = now

    if decision == "MERGE":
        target_id = body.target_canonical_id or task.canonical_product_id
        if not target_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="target_canonical_id is required for MERGE",
            )
        target_cp = (
            await db.execute(
                select(CanonicalProduct).where(
                    CanonicalProduct.id == target_id,
                    CanonicalProduct.tenant_id == user.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if target_cp is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target canonical product not found")

        offer = (
            await db.execute(
                select(SupplierOffer).where(SupplierOffer.supplier_product_id == sp.id)
            )
        ).scalar_one_or_none()
        if offer is not None:
            offer.canonical_product_id = target_cp.id
        target_cp.status = "APPROVED"
        task.canonical_product_id = target_cp.id

    elif task.canonical_product_id:
        cp = (
            await db.execute(
                select(CanonicalProduct).where(
                    CanonicalProduct.id == task.canonical_product_id,
                    CanonicalProduct.tenant_id == user.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if cp is not None:
            before_snapshot["canonical"] = {
                "canonical_title": cp.canonical_title,
                "brand": cp.brand,
                "model": cp.model,
                "category_path": cp.category_path,
                "status": cp.status,
            }
            if decision == "EDIT_APPROVE" and body.field_overrides:
                for field_name in ("canonical_title", "brand", "model", "category_path", "description"):
                    if field_name in body.field_overrides and body.field_overrides[field_name] is not None:
                        setattr(cp, field_name, str(body.field_overrides[field_name]))
                cp.version += 1
            cp.status = "REJECTED" if decision == "REJECTED" else "APPROVED"
    elif decision in {"APPROVED", "EDIT_APPROVE"}:
        # No canonical product existed yet (e.g., ambiguous match); create one now
        norm = sp.normalized_data or {}
        ov = body.field_overrides or {}
        cp = CanonicalProduct(
            tenant_id=user.tenant_id,
            canonical_title=str(ov.get("canonical_title") or norm.get("title") or sp.supplier_sku or "Untitled"),
            brand=ov.get("brand") or norm.get("brand"),
            model=ov.get("model"),
            category_path=ov.get("category_path"),
            attributes=dict(norm.get("attributes") or {}),
            quality_score=80,
            status="APPROVED",
        )
        db.add(cp)
        await db.flush()
        task.canonical_product_id = cp.id
        offer = (
            await db.execute(
                select(SupplierOffer).where(SupplierOffer.supplier_product_id == sp.id)
            )
        ).scalar_one_or_none()
        if offer is not None:
            offer.canonical_product_id = cp.id

    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="review_task",
            entity_id=task.id,
            action=decision,
            before_data=before_snapshot,
            after_data={
                "status": task.status,
                "decision": decision,
                "field_overrides": body.field_overrides,
                "canonical_product_id": task.canonical_product_id,
                "version": sp.version,
            },
            reason=body.note,
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope(
        {
            "id": task.id,
            "status": task.status,
            "decision": task.decision,
            "canonical_product_id": task.canonical_product_id,
            "version": sp.version,
        },
        _rid(request),
    )


@router.get("/audit")
async def list_audit_events(
    request: Request,
    entity_id: Optional[str] = Query(default=None),
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "audit.read")
    stmt = select(AuditEvent).where(AuditEvent.tenant_id == user.tenant_id)
    if entity_id:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    cursor_parsed = _parse_cursor(cursor)
    if cursor_parsed is not None:
        stmt = _apply_keyset_desc(stmt, AuditEvent, cursor_parsed)
    stmt = stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(limit + 1)
    raw_events = (await db.execute(stmt)).scalars().all()
    has_more = len(raw_events) > limit
    events = raw_events[:limit]
    next_cursor = _format_cursor(events[-1].created_at, events[-1].id) if has_more and events else None
    return _envelope(
        [
            {
                "id": e.id,
                "actor_id": e.actor_id,
                "entity_type": e.entity_type,
                "entity_id": e.entity_id,
                "action": e.action,
                "before_data": e.before_data,
                "after_data": e.after_data,
                "reason": e.reason,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
        _rid(request),
        meta={"next_cursor": next_cursor, "has_more": has_more},
    )


@router.post("/products/{product_id}/approve")
async def approve_product(
    product_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "products.approve")

    cp = (
        await db.execute(
            select(CanonicalProduct).where(
                CanonicalProduct.id == product_id,
                CanonicalProduct.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if cp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    prev_status = cp.status
    cp.status = "APPROVED"
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="canonical_product",
            entity_id=cp.id,
            action="APPROVED",
            before_data={"status": prev_status},
            after_data={"status": "APPROVED"},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope({"id": cp.id, "status": cp.status}, _rid(request))


@router.post("/products/{product_id}/publish", status_code=status.HTTP_202_ACCEPTED)
async def publish_product(
    product_id: str,
    body: PublishRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "products.publish")

    from app.services.channels import get_adapter

    try:
        get_adapter(body.channel)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    cp = (
        await db.execute(
            select(CanonicalProduct).where(
                CanonicalProduct.id == product_id,
                CanonicalProduct.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if cp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    if cp.status != "APPROVED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Product must be APPROVED before publishing (current status: '{cp.status}')",
        )

    existing = (
        await db.execute(
            select(ChannelListing).where(
                ChannelListing.tenant_id == user.tenant_id,
                ChannelListing.canonical_product_id == cp.id,
                ChannelListing.channel == body.channel,
            )
        )
    ).scalar_one_or_none()

    if existing is None:
        listing = ChannelListing(
            tenant_id=user.tenant_id,
            canonical_product_id=cp.id,
            channel=body.channel,
            status="QUEUED",
            publish_version=1,
        )
        db.add(listing)
        await db.flush()
    else:
        listing = existing
        listing.publish_version = (listing.publish_version or 1) + 1
        listing.status = "QUEUED"
        listing.error_message = None

    listing.idempotency_key = f"{listing.id}:v{listing.publish_version}"
    outbox_enqueue_publish(db, listing.id, user.tenant_id, correlation_id=_rid(request))
    await db.commit()
    await db.refresh(listing)
    await flush_outbox_best_effort()
    return _envelope(
        {
            "listing_id": listing.id,
            "channel": listing.channel,
            "status": listing.status,
            "idempotency_key": listing.idempotency_key,
        },
        _rid(request),
    )


@router.get("/listings")
async def list_listings(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "listings.read")
    rows = (
        await db.execute(
            select(ChannelListing, CanonicalProduct.canonical_title, CanonicalProduct.brand)
            .join(CanonicalProduct, ChannelListing.canonical_product_id == CanonicalProduct.id)
            .where(ChannelListing.tenant_id == user.tenant_id)
            .order_by(ChannelListing.updated_at.desc())
            .limit(100)
        )
    ).all()
    return _envelope(
        [
            {
                "id": listing.id,
                "canonical_product_id": listing.canonical_product_id,
                "canonical_title": title,
                "brand": brand,
                "channel": listing.channel,
                "status": listing.status,
                "external_listing_id": listing.external_listing_id,
                "error_message": listing.error_message,
                "published_at": listing.published_at.isoformat() if listing.published_at else None,
                "updated_at": listing.updated_at.isoformat(),
            }
            for listing, title, brand in rows
        ],
        _rid(request),
    )


@router.post("/listings/{listing_id}/reconcile")
async def reconcile_listing(
    listing_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "listings.write")
    from app.services.channels import get_adapter

    listing = (
        await db.execute(
            select(ChannelListing).where(
                ChannelListing.id == listing_id,
                ChannelListing.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if listing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Listing not found")
    if not listing.external_listing_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Listing has no external_listing_id to reconcile",
        )

    adapter = get_adapter(listing.channel)
    remote = await adapter.get_listing_status(listing.external_listing_id)
    listing.response = remote
    await db.commit()
    return _envelope({"id": listing.id, "status": listing.status, "remote": remote}, _rid(request))


@router.get("/dashboard")
async def get_dashboard(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "dashboard.read")
    tid = user.tenant_id
    allowed_ids = await get_accessible_supplier_ids(user, db)
    if allowed_ids is not None:
        if not allowed_ids:
            return _envelope(
                {
                    "suppliers": 0,
                    "imports": 0,
                    "pending_reviews": 0,
                    "canonical_products": 0,
                    "approved_products": 0,
                    "published_listings": 0,
                },
                _rid(request),
            )
        suppliers_total = (
            await db.execute(
                select(func.count(Supplier.id)).where(
                    Supplier.tenant_id == tid, Supplier.id.in_(allowed_ids)
                )
            )
        ).scalar_one()
        imports_total = (
            await db.execute(
                select(func.count(ImportJob.id)).where(
                    ImportJob.tenant_id == tid, ImportJob.supplier_id.in_(allowed_ids)
                )
            )
        ).scalar_one()
        return _envelope(
            {
                "suppliers": suppliers_total,
                "imports": imports_total,
                "pending_reviews": 0,
                "canonical_products": 0,
                "approved_products": 0,
                "published_listings": 0,
            },
            _rid(request),
        )

    imports_total = (
        await db.execute(select(func.count(ImportJob.id)).where(ImportJob.tenant_id == tid))
    ).scalar_one()
    suppliers_total = (
        await db.execute(select(func.count(Supplier.id)).where(Supplier.tenant_id == tid))
    ).scalar_one()
    reviews_pending = (
        await db.execute(
            select(func.count(ReviewTask.id)).where(
                ReviewTask.tenant_id == tid, ReviewTask.status == "PENDING"
            )
        )
    ).scalar_one()
    products_total = (
        await db.execute(
            select(func.count(CanonicalProduct.id)).where(CanonicalProduct.tenant_id == tid)
        )
    ).scalar_one()
    products_approved = (
        await db.execute(
            select(func.count(CanonicalProduct.id)).where(
                CanonicalProduct.tenant_id == tid, CanonicalProduct.status == "APPROVED"
            )
        )
    ).scalar_one()
    listings_published = (
        await db.execute(
            select(func.count(ChannelListing.id)).where(
                ChannelListing.tenant_id == tid, ChannelListing.status == "PUBLISHED"
            )
        )
    ).scalar_one()

    return _envelope(
        {
            "suppliers": suppliers_total,
            "imports": imports_total,
            "pending_reviews": reviews_pending,
            "canonical_products": products_total,
            "approved_products": products_approved,
            "published_listings": listings_published,
        },
        _rid(request),
    )


# ── Multi-Supplier Catalog Inspect, Confirm & Explorer ────────────────────────

def _extract_supplier_ref(raw_row: dict) -> tuple[str, str]:
    """Return (supplier_code, supplier_name) from a catalogue row."""
    code = str(
        raw_row.get("supplier_id") or raw_row.get("supplier_code") or ""
    ).strip()
    name = str(raw_row.get("supplier_name") or code or "").strip()
    if not code and name:
        code = name
    return code, name


class SupplierDecisionItem(BaseModel):
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(max_length=255)
    action: Literal["CREATE", "SKIP"]


class CatalogConfirmRequest(BaseModel):
    decisions: list[SupplierDecisionItem] = []


@router.post("/inspect")
async def inspect_multisupplier_catalog(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Inspect a multi-supplier catalogue file with bounded streaming and detect missing suppliers."""
    require_permission(user, "suppliers.write")

    from app.services.parser import FileParseError, read_stream_batches

    filename = file.filename or "catalog.csv"
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Extension '{ext}' not allowed.",
        )

    try:
        spooled, byte_size, checksum = await spool_upload_file(file, settings.MAX_UPLOAD_BYTES)
    except ValueError as exc:
        if str(exc) == "PAYLOAD_TOO_LARGE":
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds {settings.MAX_UPLOAD_BYTES} bytes",
            ) from exc
        raise

    try:
        if byte_size == 0:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="File is empty")

        # Parse distinct suppliers from the spooled stream in bounded batches
        counts: dict[str, dict] = {}
        total_rows = 0
        try:
            for batch in read_stream_batches(spooled, filename, batch_size=500):
                for _row_num, raw_row in batch:
                    total_rows += 1
                    code, name = _extract_supplier_ref(raw_row)
                    if not code:
                        continue
                    if code not in counts:
                        counts[code] = {"code": code, "name": name, "row_count": 0}
                    counts[code]["row_count"] += 1
        except FileParseError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

        # Match against existing tenant suppliers
        sup_res = await db.execute(select(Supplier).where(Supplier.tenant_id == user.tenant_id))
        suppliers = sup_res.scalars().all()
        by_code = {s.external_code.lower(): s for s in suppliers if s.external_code}
        by_name = {s.name.strip().lower(): s for s in suppliers}

        existing_suppliers = []
        missing_suppliers = []
        decisions_map: dict[str, str] = {}

        for code, info in counts.items():
            match = by_code.get(code.lower()) or by_name.get(info["name"].lower())
            if match is not None:
                decisions_map[code] = match.id
                existing_suppliers.append(
                    {
                        "code": code,
                        "name": info["name"],
                        "supplier_id": match.id,
                        "supplier_name": match.name,
                        "row_count": info["row_count"],
                    }
                )
            else:
                missing_suppliers.append(info)

        idem_key = str(uuid.uuid4())
        source_key = f"tenants/{user.tenant_id}/catalog/imports/{idem_key}/source"
        content_type = file.content_type or "application/octet-stream"
        await put_object_stream(source_key, spooled, content_type)
    finally:
        spooled.close()

    initial_status = "AWAITING_APPROVAL" if missing_suppliers else "QUEUED"
    job = ImportJob(
        tenant_id=user.tenant_id,
        supplier_id=None,
        created_by=user.id,
        status=initial_status,
        source_key=source_key,
        checksum=checksum,
        filename=filename,
        content_type=content_type,
        byte_size=byte_size,
        idempotency_key=idem_key,
        supplier_decisions=decisions_map,
        missing_supplier_codes=[info["code"] for info in missing_suppliers],
    )
    db.add(job)
    await db.flush()
    if not missing_suppliers:
        outbox_enqueue_import(db, job.id, user.tenant_id, correlation_id=_rid(request))
    await db.commit()
    await db.refresh(job)

    if not missing_suppliers:
        await flush_outbox_best_effort()

    return _envelope(
        {
            "import_id": job.id,
            "status": job.status,
            "total_rows": total_rows,
            "existing_suppliers": existing_suppliers,
            "missing_suppliers": missing_suppliers,
        },
        _rid(request),
    )


@router.post("/imports/{import_id}/confirm", status_code=status.HTTP_202_ACCEPTED)
async def confirm_multisupplier_import(
    import_id: str,
    body: CatalogConfirmRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Apply user CREATE / SKIP decisions for all missing suppliers and enqueue the import."""
    require_permission(user, "suppliers.write")

    res = await db.execute(
        select(ImportJob)
        .where(
            ImportJob.id == import_id,
            ImportJob.tenant_id == user.tenant_id,
        )
        .with_for_update()
    )
    job = res.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    if job.status != "AWAITING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Job is in status '{job.status}', not AWAITING_APPROVAL",
        )

    expected_missing = {c.strip() for c in (job.missing_supplier_codes or []) if c and c.strip()}
    seen_codes: set[str] = set()
    normalized_decisions: list[tuple[str, str, str]] = []
    for item in body.decisions:
        norm_code = item.code.strip()
        low_code = norm_code.lower()
        if low_code in seen_codes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Duplicate supplier decision for code '{norm_code}'",
            )
        seen_codes.add(low_code)
        if expected_missing and norm_code not in expected_missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown supplier code '{norm_code}' not present in inspected file",
            )
        normalized_decisions.append((norm_code, item.name.strip(), item.action))

    if expected_missing:
        provided_exact = {c for c, _n, _a in normalized_decisions}
        missing_decisions = sorted(expected_missing - provided_exact)
        if missing_decisions:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Missing decisions for supplier code(s): {', '.join(missing_decisions)}",
            )

    decisions_map = dict(job.supplier_decisions or {})
    sup_res = await db.execute(select(Supplier).where(Supplier.tenant_id == user.tenant_id))
    suppliers = sup_res.scalars().all()
    by_code = {s.external_code.lower(): s for s in suppliers if s.external_code}

    created_count = 0
    skipped_count = 0
    for norm_code, norm_name, act in normalized_decisions:
        if act == "CREATE":
            existing = by_code.get(norm_code.lower())
            if existing is None:
                sup = Supplier(
                    tenant_id=user.tenant_id,
                    external_code=norm_code,
                    name=norm_name or norm_code,
                )
                db.add(sup)
                await db.flush()
                decisions_map[norm_code] = sup.id
                by_code[norm_code.lower()] = sup
                created_count += 1
            else:
                decisions_map[norm_code] = existing.id
        else:
            decisions_map[norm_code] = "SKIP"
            skipped_count += 1

    job.supplier_decisions = decisions_map
    job.status = "QUEUED"
    outbox_enqueue_import(db, job.id, user.tenant_id, correlation_id=_rid(request))
    await db.commit()
    await db.refresh(job)
    await flush_outbox_best_effort()

    return _envelope(
        {
            "import_id": job.id,
            "status": job.status,
            "created_suppliers": created_count,
            "skipped_suppliers": skipped_count,
        },
        _rid(request),
    )


@router.get("/catalog-items")
async def list_catalog_items(
    request: Request,
    supplier_id: Optional[str] = Query(default=None),
    row_status: Optional[str] = Query(default=None, alias="status"),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Unified multi-supplier catalog view across all ingested supplier products."""
    require_permission(user, "catalog.read")
    stmt = (
        select(SupplierProduct, Supplier.name, Supplier.external_code)
        .outerjoin(Supplier, SupplierProduct.supplier_id == Supplier.id)
        .where(SupplierProduct.tenant_id == user.tenant_id)
    )
    allowed_ids = await get_accessible_supplier_ids(user, db)
    if allowed_ids is not None:
        stmt = stmt.where(SupplierProduct.supplier_id.in_(allowed_ids))
    if supplier_id:
        if not has_permission(user.role, "suppliers.read_all"):
            await require_supplier_access(supplier_id, user, db)
        stmt = stmt.where(SupplierProduct.supplier_id == supplier_id)
    if row_status:
        stmt = stmt.where(SupplierProduct.status == row_status.upper())
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            SupplierProduct.supplier_sku.ilike(like)
            | SupplierProduct.raw_data.cast(String).ilike(like)
        )
    stmt = stmt.order_by(SupplierProduct.created_at.desc()).limit(limit).offset(offset)
    rows = (await db.execute(stmt)).all()

    items = []
    for sp, sup_name, sup_code in rows:
        norm = sp.normalized_data or {}
        raw = sp.raw_data or {}
        items.append(
            {
                "id": sp.id,
                "import_job_id": sp.import_job_id,
                "supplier_id": sp.supplier_id,
                "supplier_name": sup_name or raw.get("supplier_name") or "—",
                "supplier_code": sup_code or raw.get("supplier_id") or "—",
                "supplier_sku": sp.supplier_sku,
                "title": norm.get("title") or raw.get("product_title") or raw.get("title") or "—",
                "brand": norm.get("brand") or raw.get("brand"),
                "price": norm.get("price") or raw.get("price"),
                "currency": norm.get("currency") or raw.get("currency"),
                "status": sp.status,
                "error_code": sp.error_code,
                "error_detail": sp.error_detail,
                "created_at": sp.created_at.isoformat(),
            }
        )
    return _envelope(items, _rid(request))
