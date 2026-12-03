"""API routes for Intelligent Schema Mapping Engine & 6-step wizard."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_user,
    require_permission,
    require_supplier_access,
)
from app.core.config import settings
from app.core.db import get_db
from app.core.storage import download_to_temp_file, spool_upload_file
from app.models import (
    AuditEvent,
    ImportJob,
    ImportMappingRun,
    Supplier,
    SupplierMappingProfile,
    User,
)
from app.services.mapping.canonical_schema import CANONICAL_SCHEMA, CANONICAL_SCHEMA_VERSION
from app.services.mapping.engine import detect_schema_drift, generate_mapping_suggestions
from app.services.mapping.validator import validate_mapping_suggestions

router = APIRouter()


def _rid(request: Request) -> str:
    return request.headers.get("X-Request-Id", "")


def _envelope(data: Any, request_id: str = "") -> dict:
    return {"data": data, "request_id": request_id}


def _run_out(run: ImportMappingRun) -> dict:
    return {
        "mapping_run_id": run.id,
        "supplier_id": run.supplier_id,
        "import_id": run.import_id,
        "profile_id": run.profile_id,
        "status": run.status,
        "canonical_schema_version": CANONICAL_SCHEMA_VERSION,
        "profile": run.source_schema,
        "mappings": run.suggestions,
        "warnings": run.warnings,
        "unmapped_fields": [s["source_field"] for s in (run.suggestions or []) if not s.get("target_field")],
        "canonical_fields": [
            {"name": k, "type": v.data_type, "required": v.required, "description": v.description}
            for k, v in CANONICAL_SCHEMA.items()
        ],
    }


class MappingPatchRequest(BaseModel):
    mappings: list[dict[str, Any]]


class MappingApproveRequest(BaseModel):
    save_profile: bool = True
    profile_name: str = "Default Profile"


@router.post("/mappings/suggest")
async def suggest_mappings(
    request: Request,
    file: Optional[UploadFile] = File(default=None),
    supplier_id: Optional[str] = Form(default=None),
    import_id: Optional[str] = Form(default=None),
    use_saved_profile: bool = Form(default=True),
    use_llm: bool = Form(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "mapping_runs.write")
    if supplier_id:
        await require_supplier_access(supplier_id, user, db, verify_exists=True)

    spooled = None
    filename: str
    if file is not None:
        try:
            spooled, byte_size, _ = await spool_upload_file(file, settings.MAX_UPLOAD_BYTES)
        except ValueError as exc:
            if str(exc) == "PAYLOAD_TOO_LARGE":
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail=f"File exceeds {settings.MAX_UPLOAD_BYTES} bytes",
                ) from exc
            raise
        if byte_size == 0:
            spooled.close()
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="File is empty")
        filename = file.filename or "upload.csv"
    elif import_id:
        job = (
            await db.execute(
                select(ImportJob).where(ImportJob.id == import_id, ImportJob.tenant_id == user.tenant_id)
            )
        ).scalar_one_or_none()
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
        if job.supplier_id:
            await require_supplier_access(job.supplier_id, user, db)
            supplier_id = supplier_id or job.supplier_id
        spooled = await download_to_temp_file(job.source_key)
        filename = job.filename
    else:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Provide file or import_id")

    try:
        saved_profile = None
        if use_saved_profile and supplier_id:
            saved_profile = (
                await db.execute(
                    select(SupplierMappingProfile)
                    .where(
                        SupplierMappingProfile.tenant_id == user.tenant_id,
                        SupplierMappingProfile.supplier_id == supplier_id,
                        SupplierMappingProfile.is_active.is_(True),
                    )
                    .order_by(SupplierMappingProfile.version.desc())
                )
            ).scalar_one_or_none()

        result = await generate_mapping_suggestions(
            data=spooled,
            filename=filename,
            saved_profile_fields=saved_profile.fields if saved_profile else None,
            saved_source_schema=saved_profile.source_schema if saved_profile else None,
            use_llm=use_llm,
        )
    finally:
        if spooled is not None:
            spooled.close()

    run = ImportMappingRun(
        tenant_id=user.tenant_id,
        supplier_id=supplier_id,
        import_id=import_id,
        profile_id=saved_profile.id if saved_profile else None,
        source_schema=result["profile"],
        suggestions=result["mappings"],
        warnings=result["warnings"],
        status=result["status"],
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    out = _run_out(run)
    out["schema_drift"] = result["schema_drift"]
    return _envelope(out, _rid(request))


@router.get("/mappings/{mapping_run_id}")
async def get_mapping_run(
    mapping_run_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "mapping_runs.read")
    run = (
        await db.execute(
            select(ImportMappingRun).where(
                ImportMappingRun.id == mapping_run_id,
                ImportMappingRun.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping run not found")
    if run.supplier_id and user.role == "supplier_operator":
        await require_supplier_access(run.supplier_id, user, db)
    return _envelope(_run_out(run), _rid(request))


@router.patch("/mappings/{mapping_run_id}")
async def update_mapping_run(
    mapping_run_id: str,
    body: MappingPatchRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "mapping_runs.write")
    run = (
        await db.execute(
            select(ImportMappingRun).where(
                ImportMappingRun.id == mapping_run_id,
                ImportMappingRun.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping run not found")
    if run.supplier_id:
        await require_supplier_access(run.supplier_id, user, db)

    cols = (run.source_schema or {}).get("columns", [])
    collisions = (run.source_schema or {}).get("collisions", [])
    updated, warnings, next_status = validate_mapping_suggestions(body.mappings, cols, collisions)
    run.suggestions = updated
    run.warnings = warnings
    run.status = next_status
    await db.commit()
    await db.refresh(run)
    return _envelope(_run_out(run), _rid(request))


@router.post("/mappings/{mapping_run_id}/approve")
async def approve_mapping_run(
    mapping_run_id: str,
    body: MappingApproveRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "mapping_runs.write")
    run = (
        await db.execute(
            select(ImportMappingRun).where(
                ImportMappingRun.id == mapping_run_id,
                ImportMappingRun.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping run not found")
    if run.supplier_id:
        await require_supplier_access(run.supplier_id, user, db)

    cols = (run.source_schema or {}).get("columns", [])
    collisions = (run.source_schema or {}).get("collisions", [])
    updated, warnings, val_status = validate_mapping_suggestions(run.suggestions, cols, collisions)
    invalid_mapped = [
        s
        for s in updated
        if s.get("target_field")
        and s.get("status") != "rejected"
        and s.get("validation") == "invalid"
    ]
    if val_status == "blocked" or invalid_mapped:
        detail_parts = list(warnings)
        if invalid_mapped and not detail_parts:
            detail_parts = [
                f"Invalid mapping '{s.get('source_field')}' -> '{s.get('target_field')}'"
                for s in invalid_mapped
            ]
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="; ".join(detail_parts) or "Mapping contains blocked or invalid fields",
        )

    fields_map: dict[str, str] = {}
    for s in updated:
        if s.get("target_field") and s.get("status") != "rejected" and s.get("validation") != "invalid":
            s["status"] = "approved"
            fields_map[s["target_field"]] = s["source_field"]

    run.suggestions = updated
    run.warnings = warnings
    run.status = "approved"
    run.reviewed_by = user.id
    run.reviewed_at = datetime.now(timezone.utc)

    saved_profile_id = run.profile_id
    if body.save_profile and run.supplier_id:
        # Serialize concurrent profile version creation per supplier
        await db.execute(
            select(Supplier.id)
            .where(Supplier.id == run.supplier_id, Supplier.tenant_id == user.tenant_id)
            .with_for_update()
        )
        max_ver = (
            await db.execute(
                select(func.coalesce(func.max(SupplierMappingProfile.version), 0)).where(
                    SupplierMappingProfile.tenant_id == user.tenant_id,
                    SupplierMappingProfile.supplier_id == run.supplier_id,
                )
            )
        ).scalar_one()
        next_ver = int(max_ver) + 1
        await db.execute(
            update(SupplierMappingProfile)
            .where(
                SupplierMappingProfile.tenant_id == user.tenant_id,
                SupplierMappingProfile.supplier_id == run.supplier_id,
                SupplierMappingProfile.is_active.is_(True),
            )
            .values(is_active=False)
        )
        await db.flush()
        profile = SupplierMappingProfile(
            tenant_id=user.tenant_id,
            supplier_id=run.supplier_id,
            version=next_ver,
            profile_name=body.profile_name,
            source_schema=run.source_schema,
            source_schema_fingerprint=(run.source_schema or {}).get("source_schema_fingerprint", ""),
            fields=fields_map,
            canonical_schema_version=CANONICAL_SCHEMA_VERSION,
            status="approved",
            is_active=True,
        )
        db.add(profile)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Concurrent mapping profile version conflict; please retry.",
            ) from exc
        saved_profile_id = profile.id
        run.profile_id = saved_profile_id

    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="import_mapping_run",
            entity_id=run.id,
            action="APPROVED",
            after_data={"fields": fields_map, "profile_id": saved_profile_id},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    out = _run_out(run)
    out["fields"] = fields_map
    return _envelope(out, _rid(request))


@router.post("/mappings/{mapping_run_id}/reject")
async def reject_mapping_run(
    mapping_run_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "mapping_runs.write")
    run = (
        await db.execute(
            select(ImportMappingRun).where(
                ImportMappingRun.id == mapping_run_id,
                ImportMappingRun.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping run not found")
    if run.supplier_id:
        await require_supplier_access(run.supplier_id, user, db)
    run.status = "rejected"
    run.reviewed_by = user.id
    run.reviewed_at = datetime.now(timezone.utc)
    await db.commit()
    return _envelope(_run_out(run), _rid(request))


@router.post("/suppliers/{supplier_id}/mapping-profiles/{profile_id}/validate")
async def validate_saved_profile_against_file(
    supplier_id: str,
    profile_id: str,
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "mapping_runs.read")
    await require_supplier_access(supplier_id, user, db)
    profile = (
        await db.execute(
            select(SupplierMappingProfile).where(
                SupplierMappingProfile.id == profile_id,
                SupplierMappingProfile.supplier_id == supplier_id,
                SupplierMappingProfile.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping profile not found")

    from app.services.mapping.profiler import profile_file_stream

    try:
        spooled, byte_size, _ = await spool_upload_file(file, settings.MAX_UPLOAD_BYTES)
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
        inc_profile = profile_file_stream(spooled, file.filename or "upload.csv")
    finally:
        spooled.close()
    drift = detect_schema_drift(profile.source_schema, inc_profile["columns"])
    return _envelope({"profile_id": profile.id, "schema_drift": drift}, _rid(request))


@router.post("/mappings/{mapping_run_id}/preview")
async def preview_mapping_run(
    mapping_run_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Dry-run current mapping suggestions on stored sample rows before approval."""
    require_permission(user, "mapping_runs.read")
    run = (
        await db.execute(
            select(ImportMappingRun).where(
                ImportMappingRun.id == mapping_run_id,
                ImportMappingRun.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping run not found")
    if run.supplier_id and user.role == "supplier_operator":
        await require_supplier_access(run.supplier_id, user, db)

    from app.services.validation import validate_and_normalise_row

    fields_map = {
        s["target_field"]: s["source_field"]
        for s in (run.suggestions or [])
        if s.get("target_field") and s.get("status") != "rejected"
    }
    sample_rows = (run.source_schema or {}).get("sample_rows") or []
    preview_rows = []
    counts = {"VALID": 0, "REVIEW": 0, "FAILED": 0}
    for idx, raw_row in enumerate(sample_rows, start=1):
        row_status, sku, normalized, err_code, err_detail = validate_and_normalise_row(
            raw_row, fields_map
        )
        counts[row_status] = counts.get(row_status, 0) + 1
        preview_rows.append(
            {
                "row": idx,
                "status": row_status,
                "supplier_sku": sku,
                "normalized_data": normalized,
                "error_code": err_code,
                "error_detail": err_detail,
            }
        )
    return _envelope(
        {
            "mapping_run_id": run.id,
            "fields": fields_map,
            "counts": counts,
            "preview_rows": preview_rows,
        },
        _rid(request),
    )
