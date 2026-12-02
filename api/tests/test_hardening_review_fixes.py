"""Regression tests for the 7 prioritized production-hardening & code review fixes."""
from __future__ import annotations

import asyncio
import io
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.graph import EnrichmentOutput, EvidenceField, run_enrichment
from app.core.config import Settings, settings, validate_production_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.core.storage import spool_upload_file
from app.main import app, lifespan
from app.models import CanonicalProduct, SupplierMappingProfile
from app.services.matching import match_supplier_product
from tests.conftest import TestSession, _make_supplier, _make_tenant, _make_user
from tests.test_graph import _FakeChatModel


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role)}


@pytest.mark.asyncio
async def test_approve_mapping_rejects_invalid_fields(client: AsyncClient):
    """P0-1: Mapping approval must reject runs with invalid (e.g. type-incompatible) mapped fields."""
    async with TestSession() as db_session:
        tenant = await _make_tenant(db_session, "ApproveInvalidCo")
        admin = await _make_user(db_session, tenant.id, "admin@approve-invalid.test", "tenant_admin")
        sup = await _make_supplier(db_session, tenant.id, "ApproveInvalidSup")
        await db_session.commit()
    cookies = _cookie_for(admin)

    csv_bytes = b"product_name,available_qty\nBottle,many\n"
    sug = await client.post(
        "/api/v1/mappings/suggest",
        cookies=cookies,
        data={"supplier_id": sup.id, "use_saved_profile": "false"},
        files={"file": ("bad_qty.csv", io.BytesIO(csv_bytes), "text/csv")},
    )
    assert sug.status_code == 200
    run_id = sug.json()["data"]["mapping_run_id"]

    # Attempting to approve while available_qty -> stock_qty is invalid must return 422
    app_res = await client.post(
        f"/api/v1/mappings/{run_id}/approve",
        cookies=cookies,
        json={"save_profile": True, "profile_name": "ShouldFail"},
    )
    assert app_res.status_code == 422

    # Verify no active SupplierMappingProfile was created
    async with TestSession() as db_session:
        profiles = (
            await db_session.execute(
                select(SupplierMappingProfile).where(SupplierMappingProfile.supplier_id == sup.id)
            )
        ).scalars().all()
        assert profiles == []


@pytest.mark.asyncio
async def test_ai_category_prediction_validated_against_evidence():
    """P0-2: Unsupported category predictions must be stripped, flagged, and excluded from quality score."""
    fake_llm = _FakeChatModel(
        output=EnrichmentOutput(
            brand=EvidenceField(value="Acme", source="title", confidence=0.95),
            category_path=EvidenceField(
                value="Apparel > Winter Coats",
                source="title",
                confidence=0.92,
            ),
            warnings=[],
        )
    )
    res = await run_enrichment(
        raw_data={"title": "Acme Stainless Mug"},
        normalized_data={"supplier_sku": "M-1", "title": "Acme Stainless Mug", "attributes": {}},
        llm=fake_llm,
    )
    assert res["has_unsupported_ai_claim"] is True
    assert res["validated_output"]["category_path"] is None
    # Quality score must not include +15 for stripped category_path
    assert res["quality_score"] == 25  # 15 (title) + 10 (brand)
    assert res["route_decision"] == "NEEDS_REVIEW"


@pytest.mark.asyncio
async def test_reject_mapping_requires_supplier_access(client: AsyncClient):
    """P1-3: Unassigned supplier_operator must receive 403 when rejecting a supplier's mapping run."""
    async with TestSession() as db_session:
        tenant = await _make_tenant(db_session, "RejectAuthCo")
        admin = await _make_user(db_session, tenant.id, "admin@reject-auth.test", "tenant_admin")
        op = await _make_user(db_session, tenant.id, "op@reject-auth.test", "supplier_operator")
        sup = await _make_supplier(db_session, tenant.id, "RestrictedSup")
        await db_session.commit()

    sug = await client.post(
        "/api/v1/mappings/suggest",
        cookies=_cookie_for(admin),
        data={"supplier_id": sup.id, "use_saved_profile": "false"},
        files={"file": ("ok.csv", io.BytesIO(b"product_name,sku\nBottle,S1\n"), "text/csv")},
    )
    assert sug.status_code == 200
    run_id = sug.json()["data"]["mapping_run_id"]

    rej_res = await client.post(
        f"/api/v1/mappings/{run_id}/reject",
        cookies=_cookie_for(op),
    )
    assert rej_res.status_code == 403


@pytest.mark.asyncio
async def test_startup_validates_production_settings(monkeypatch: pytest.MonkeyPatch):
    """P1-4: App lifespan & validate_production_settings() fail fast on insecure production defaults."""
    prod_cfg = Settings(ENV="production", JWT_SECRET="dev_secret_change_me")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        validate_production_settings(prod_cfg)

    from app import main as main_mod

    monkeypatch.setattr(main_mod, "validate_production_settings", lambda: validate_production_settings(prod_cfg))
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        async with lifespan(main_mod.app):
            pass


@pytest.mark.asyncio
async def test_candidate_retrieval_beyond_100_products():
    """P1-5: Matching must still find a canonical product even when >100 products exist in the tenant."""
    async with TestSession() as db_session:
        tenant = await _make_tenant(db_session, "LargeCatalogCo")
        # Insert 120 unrelated products sharing the same brand first
        for i in range(120):
            db_session.add(
                CanonicalProduct(
                    tenant_id=tenant.id,
                    canonical_title=f"Acme Generic Accessory Item {i}",
                    brand="Acme",
                    model=f"GEN-{i:04d}",
                    attributes={},
                )
            )
        target = CanonicalProduct(
            tenant_id=tenant.id,
            canonical_title="Acme TurboMax Espresso Machine",
            brand="Acme",
            model="TM-9000",
            attributes={},
        )
        db_session.add(target)
        await db_session.commit()

        cand_id, score, decision, _ = await match_supplier_product(
            db=db_session,
            tenant_id=tenant.id,
            title="Acme TurboMax Espresso Machine",
            brand="Acme",
            model_number="TM-9000",
            barcode=None,
            attributes={},
        )
        assert cand_id == target.id
        assert decision == "AUTO_MATCH"
        assert score >= 0.85


@pytest.mark.asyncio
async def test_concurrent_mapping_profile_version_creation():
    """P1-6: Concurrent approvals for the same supplier serialize cleanly with 1 active profile."""
    async with TestSession() as db_session:
        tenant = await _make_tenant(db_session, "ConcurrentProfileCo")
        admin = await _make_user(db_session, tenant.id, "admin@concurrent.test", "tenant_admin")
        sup = await _make_supplier(db_session, tenant.id, "ConcurrentSup")
        await db_session.commit()
    cookies = _cookie_for(admin)

    async def _override_get_db():
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            run_ids = []
            for idx in range(2):
                sug = await ac.post(
                    "/api/v1/mappings/suggest",
                    cookies=cookies,
                    data={"supplier_id": sup.id, "use_saved_profile": "false"},
                    files={"file": (f"f{idx}.csv", io.BytesIO(b"product_name,sku\nBottle,S1\n"), "text/csv")},
                )
                assert sug.status_code == 200
                run_ids.append(sug.json()["data"]["mapping_run_id"])

            r1, r2 = await asyncio.gather(
                ac.post(
                    f"/api/v1/mappings/{run_ids[0]}/approve",
                    cookies=cookies,
                    json={"save_profile": True, "profile_name": "P1"},
                ),
                ac.post(
                    f"/api/v1/mappings/{run_ids[1]}/approve",
                    cookies=cookies,
                    json={"save_profile": True, "profile_name": "P2"},
                ),
            )
        assert r1.status_code == 200
        assert r2.status_code == 200
    finally:
        app.dependency_overrides.clear()

    async with TestSession() as verify_db:
        all_profiles = (
            await verify_db.execute(
                select(SupplierMappingProfile)
                .where(SupplierMappingProfile.supplier_id == sup.id)
                .order_by(SupplierMappingProfile.version.asc())
            )
        ).scalars().all()
        assert [p.version for p in all_profiles] == [1, 2]
        active = [p for p in all_profiles if p.is_active]
        assert len(active) == 1


@pytest.mark.asyncio
async def test_streaming_upload_spools_and_enforces_limit():
    """P1-7: spool_upload_file streams chunks, computes SHA-256, and aborts early when > max_bytes."""
    class _ChunkedUpload:
        def __init__(self, chunks: list[bytes]):
            self._chunks = iter(chunks)

        async def read(self, size: int = -1) -> bytes:
            return next(self._chunks, b"")

    spooled, byte_size, digest = await spool_upload_file(
        _ChunkedUpload([b"a" * 1024, b"b" * 1024]),
        max_bytes=4096,
        max_in_memory=512,  # force disk spill
        chunk_size=1024,
    )
    try:
        assert byte_size == 2048
        assert len(digest) == 64
        assert spooled.read() == (b"a" * 1024 + b"b" * 1024)
    finally:
        spooled.close()

    with pytest.raises(ValueError, match="PAYLOAD_TOO_LARGE"):
        await spool_upload_file(
            _ChunkedUpload([b"x" * 1024, b"y" * 1024]),
            max_bytes=1500,
            chunk_size=1024,
        )


@pytest.mark.asyncio
async def test_export_import_rows_csv_returns_all_failed_rows(client: AsyncClient):
    """P0-4: GET /catalog/imports/{id}/rows/export streams all matching rows as CSV."""
    from app.models import ImportJob, SupplierProduct

    async with TestSession() as db_session:
        tenant = await _make_tenant(db_session, "ExportCsvCo")
        admin = await _make_user(db_session, tenant.id, "admin@exportcsv.test", "tenant_admin")
        sup = await _make_supplier(db_session, tenant.id, "ExportCsvSup")
        job = ImportJob(
            tenant_id=tenant.id,
            supplier_id=sup.id,
            created_by=admin.id,
            status="PARTIALLY_COMPLETED",
            source_key="tenants/t/export.csv",
            checksum="0" * 64,
            filename="export.csv",
            content_type="text/csv",
            byte_size=100,
            idempotency_key=str(uuid.uuid4()),
            total_rows=60,
            processed_rows=60,
            failed_rows=60,
        )
        db_session.add(job)
        await db_session.flush()
        for i in range(60):
            db_session.add(
                SupplierProduct(
                    tenant_id=tenant.id,
                    supplier_id=sup.id,
                    import_job_id=job.id,
                    source_record_key=f"row:{i+1}",
                    supplier_sku=f"SKU-{i+1}",
                    raw_data={},
                    status="FAILED",
                    error_code="INVALID_PRICE",
                    error_detail="Negative price",
                )
            )
        await db_session.commit()

    res = await client.get(
        f"/api/v1/catalog/imports/{job.id}/rows/export?status=FAILED",
        cookies=_cookie_for(admin),
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    lines = [l for l in res.text.strip().splitlines() if l]
    assert len(lines) == 61  # header + all 60 failed rows (not capped at 50)

