"""Regression tests for Phases R1, R2, and R3 (remaining FKs, telemetry, mapping preview/rollback, offers, family, row rerun, feeds, reset tokens, OpenAPI)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.models import (
    CanonicalProduct,
    ChannelListing,
    ImportJob,
    ProductIdentifier,
    SupplierFeedSchedule,
    SupplierOffer,
    SupplierProduct,
)
from app.services.feed_sync import sync_due_supplier_feeds, validate_feed_url
from tests.conftest import TestSession, _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role, token_version=user.token_version)}


@pytest.mark.asyncio
async def test_remaining_composite_tenant_fks_enforced(db: AsyncSession):
    t1 = await _make_tenant(db, "R1 FK Tenant 1")
    t2 = await _make_tenant(db, "R1 FK Tenant 2")
    cp2 = CanonicalProduct(tenant_id=t2.id, canonical_title="T2 Product", status="APPROVED")
    db.add(cp2)
    await db.commit()
    t1_id = t1.id
    cp2_id = cp2.id

    # Cross-tenant ProductIdentifier under t1 pointing to t2's CanonicalProduct -> IntegrityError
    db.add(
        ProductIdentifier(
            tenant_id=t1_id,
            canonical_product_id=cp2_id,
            identifier_type="BARCODE",
            identifier_value="1234567890123",
        )
    )
    with pytest.raises(IntegrityError):
        await db.commit()
    await db.rollback()

    # Cross-tenant ChannelListing under t1 pointing to t2's CanonicalProduct -> IntegrityError
    db.add(
        ChannelListing(
            tenant_id=t1_id,
            canonical_product_id=cp2_id,
            channel="amazon_sandbox",
            status="QUEUED",
        )
    )
    with pytest.raises(IntegrityError):
        await db.commit()
    await db.rollback()


@pytest.mark.asyncio
async def test_mapping_preview_and_profile_rollback_activation(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "R2 Mapping Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "R2 Sup")
    await db.commit()
    cookies = _cookie_for(admin)

    # Suggest & preview mapping run
    sug = await client.post(
        "/api/v1/mappings/suggest",
        cookies=cookies,
        data={"supplier_id": sup.id, "use_saved_profile": "false"},
        files={"file": ("sample.csv", b"sku,product_name,price,currency\nS1,Kettle,29.99,USD\n", "text/csv")},
    )
    assert sug.status_code == 200
    run_id = sug.json()["data"]["mapping_run_id"]

    prev = await client.post(f"/api/v1/mappings/{run_id}/preview", cookies=cookies)
    assert prev.status_code == 200
    assert prev.json()["data"]["preview_rows"][0]["supplier_sku"] == "S1"

    # Create v1 and v2, then rollback to v1
    p1 = (
        await client.post(
            f"/api/v1/catalog/suppliers/{sup.id}/mappings",
            json={"fields": {"supplier_sku": "sku", "title": "product_name"}},
            cookies=cookies,
        )
    ).json()["data"]
    p2 = (
        await client.post(
            f"/api/v1/catalog/suppliers/{sup.id}/mappings",
            json={"fields": {"supplier_sku": "code", "title": "name"}},
            cookies=cookies,
        )
    ).json()["data"]
    assert p2["is_active"] is True

    act = await client.post(
        f"/api/v1/catalog/suppliers/{sup.id}/mappings/{p1['id']}/activate",
        cookies=cookies,
    )
    assert act.status_code == 200
    assert act.json()["data"]["version"] == 1
    assert act.json()["data"]["is_active"] is True


@pytest.mark.asyncio
async def test_offer_update_product_family_and_bulk_row_rerun(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "R2 Catalog Ops Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "R2 Ops Sup")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="PARTIALLY_COMPLETED",
        source_key="k",
        checksum="c",
        filename="r.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
        total_rows=1,
        processed_rows=1,
        failed_rows=1,
    )
    db.add(job)
    await db.flush()

    cp1 = CanonicalProduct(tenant_id=t.id, canonical_title="Bottle 500ml", status="APPROVED")
    cp2 = CanonicalProduct(tenant_id=t.id, canonical_title="Bottle 1L", status="APPROVED")
    db.add_all([cp1, cp2])
    await db.flush()

    sp = SupplierProduct(
        tenant_id=t.id,
        supplier_id=sup.id,
        import_job_id=job.id,
        source_record_key="row:1",
        supplier_sku=None,
        raw_data={"sku": "SKU-FIXED", "title": "Bottle 500ml", "brand": "Hydro", "price": "19.99", "currency": "USD"},
        status="FAILED",
        error_code="MISSING_SKU",
    )
    db.add(sp)
    await db.flush()
    offer = SupplierOffer(
        tenant_id=t.id,
        supplier_id=sup.id,
        supplier_product_id=sp.id,
        canonical_product_id=cp1.id,
        price=19.99,
        currency="USD",
    )
    db.add(offer)
    await db.commit()
    cookies = _cookie_for(admin)

    # Update offer lifecycle metadata
    r_off = await client.patch(
        f"/api/v1/catalog/offers/{offer.id}",
        json={"is_preferred": True, "landed_cost": 22.5, "moq": 10, "lead_time_days": 5},
        cookies=cookies,
    )
    assert r_off.status_code == 200
    assert r_off.json()["data"]["is_preferred"] is True
    assert r_off.json()["data"]["moq"] == 10

    # Assign product family and filter by family_id
    r_fam = await client.post(
        "/api/v1/catalog/products/family",
        json={"canonical_product_ids": [cp1.id, cp2.id], "family_id": "fam-hydro"},
        cookies=cookies,
    )
    assert r_fam.status_code == 200
    r_list = await client.get("/api/v1/catalog/products?family_id=fam-hydro", cookies=cookies)
    assert len(r_list.json()["data"]) == 2

    # Save active mapping and rerun failed row -> becomes VALID
    await client.post(
        f"/api/v1/catalog/suppliers/{sup.id}/mappings",
        json={"fields": {"supplier_sku": "sku", "title": "title", "brand": "brand", "price": "price", "currency": "currency"}},
        cookies=cookies,
    )
    r_rerun = await client.post(
        f"/api/v1/catalog/imports/{job.id}/rows/rerun",
        json={"row_status": "FAILED"},
        cookies=cookies,
    )
    assert r_rerun.status_code == 200
    assert r_rerun.json()["data"]["status_counts"].get("VALID") == 1


@pytest.mark.asyncio
async def test_ssrf_feed_validation_scheduled_sync_and_reset_token(
    client: AsyncClient, db: AsyncSession
):
    # SSRF private IP/localhost rejection
    with pytest.raises(ValueError, match="local|private|non-public"):
        validate_feed_url("http://127.0.0.1/feed.csv")
    with pytest.raises(ValueError, match="non-public|private"):
        validate_feed_url("https://169.254.169.254/latest/meta-data/")

    t = await _make_tenant(db, "R3 Feeds & Reset Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    op = await _make_user(db, t.id, email="resetop@test.com", role="supplier_operator")
    sup = await _make_supplier(db, t.id, "R3 Sup")
    sched = SupplierFeedSchedule(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        feed_url="https://93.184.216.34/catalog.csv",
        format="csv",
        interval_minutes=60,
        is_enabled=True,
        next_run_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    db.add(sched)
    await db.commit()

    # Sync due feed once -> QUEUED; sync again with same bytes -> UNCHANGED
    async def _mock_fetch(_url: str, _max_bytes: int) -> bytes:
        return b"supplier_sku,title\nF1,Feed Item\n"

    assert await sync_due_supplier_feeds(session_factory=TestSession, fetcher=_mock_fetch) == 1
    await db.refresh(sched)
    assert sched.last_status == "QUEUED"
    sched.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await db.commit()
    assert await sync_due_supplier_feeds(session_factory=TestSession, fetcher=_mock_fetch) == 0
    await db.refresh(sched)
    assert sched.last_status == "UNCHANGED"

    # Single-use password reset token flow
    cookies = _cookie_for(admin)
    r_tok = await client.post(
        f"/api/v1/admin/users/{op.id}/reset-token",
        cookies=cookies,
    )
    assert r_tok.status_code == 200
    raw_tok = r_tok.json()["data"]["token"]

    r_reset = await client.post(
        "/api/v1/auth/reset-password",
        json={"token": raw_tok, "new_password": "new_strong_password_99"},
    )
    assert r_reset.status_code == 200

    # Reusing single-use token fails
    r_reuse = await client.post(
        "/api/v1/auth/reset-password",
        json={"token": raw_tok, "new_password": "another_password_99"},
    )
    assert r_reuse.status_code == 400

    # New password works for login
    r_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "resetop@test.com", "password": "new_strong_password_99"},
    )
    assert r_login.status_code == 200


def test_openapi_schema_deterministic():
    s1 = json.dumps(app.openapi(), sort_keys=True)
    s2 = json.dumps(app.openapi(), sort_keys=True)
    assert s1 == s2
    assert "/api/v1/admin/users" in s1
    assert "/api/v1/catalog/offers/{offer_id}" in s1
