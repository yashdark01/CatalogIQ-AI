"""Tests for Phase 5 HITL review: optimistic concurrency, edit overrides, merge, and audit log."""
from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CanonicalProduct, ImportJob, ReviewTask, SupplierOffer, SupplierProduct
from tests.conftest import _login, _make_supplier, _make_tenant, _make_user


@pytest.mark.asyncio
async def test_hitl_optimistic_concurrency_edit_approve_and_audit(
    client: AsyncClient, db: AsyncSession
):
    tenant = await _make_tenant(db, "HITL Tenant")
    user = await _make_user(db, tenant.id, email="rev@test.com", role="reviewer")
    supplier = await _make_supplier(db, tenant.id, "HITL Supplier")
    await db.flush()

    job = ImportJob(
        tenant_id=tenant.id,
        supplier_id=supplier.id,
        created_by=user.id,
        status="COMPLETED",
        source_key="k",
        checksum="c",
        filename="f.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key="idem-hitl-1",
    )
    db.add(job)
    await db.flush()

    sp = SupplierProduct(
        tenant_id=tenant.id,
        supplier_id=supplier.id,
        import_job_id=job.id,
        source_record_key="row:1",
        supplier_sku="H-1",
        raw_data={"title": "Raw Mug", "brand": "OldBrand"},
        normalized_data={"title": "Raw Mug", "brand": "OldBrand"},
        status="REVIEW",
        version=1,
    )
    db.add(sp)
    await db.flush()

    cp = CanonicalProduct(
        tenant_id=tenant.id,
        canonical_title="Raw Mug",
        brand="OldBrand",
        status="NEEDS_REVIEW",
        quality_score=65,
    )
    db.add(cp)
    await db.flush()

    rt = ReviewTask(
        tenant_id=tenant.id,
        supplier_product_id=sp.id,
        canonical_product_id=cp.id,
        status="PENDING",
        reason="Quality < 70",
    )
    db.add(rt)
    await db.commit()

    cookies = await _login(client, "rev@test.com")

    # Stale expected_version -> 409 Conflict
    stale_res = await client.post(
        f"/api/v1/catalog/reviews/{rt.id}/decide",
        cookies=cookies,
        json={"decision": "EDIT_APPROVE", "expected_version": 99},
    )
    assert stale_res.status_code == 409

    # Valid EDIT_APPROVE
    ok_res = await client.post(
        f"/api/v1/catalog/reviews/{rt.id}/decide",
        cookies=cookies,
        json={
            "decision": "EDIT_APPROVE",
            "expected_version": 1,
            "note": "Fixed brand and title",
            "field_overrides": {"canonical_title": "Ceramic Mug 350ml", "brand": "Urban Living"},
        },
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["data"]["version"] == 2
    assert ok_res.json()["data"]["status"] == "APPROVED"

    # Audit event recorded
    audit_res = await client.get(f"/api/v1/catalog/audit?entity_id={rt.id}", cookies=cookies)
    assert audit_res.status_code == 200
    events = audit_res.json()["data"]
    assert len(events) == 1
    assert events[0]["action"] == "EDIT_APPROVE"
    assert events[0]["reason"] == "Fixed brand and title"


@pytest.mark.asyncio
async def test_hitl_merge_relinks_offer(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Merge Tenant")
    user = await _make_user(db, tenant.id, email="merge@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Merge Supplier")
    await db.flush()

    target_cp = CanonicalProduct(
        tenant_id=tenant.id,
        canonical_title="Northstar Bottle 750ml",
        brand="Northstar",
        status="APPROVED",
        quality_score=100,
    )
    db.add(target_cp)

    job = ImportJob(
        tenant_id=tenant.id,
        supplier_id=supplier.id,
        created_by=user.id,
        status="COMPLETED",
        source_key="k2",
        checksum="c2",
        filename="f2.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key="idem-hitl-2",
    )
    db.add(job)
    await db.flush()

    sp = SupplierProduct(
        tenant_id=tenant.id,
        supplier_id=supplier.id,
        import_job_id=job.id,
        source_record_key="row:1",
        supplier_sku="M-2",
        raw_data={"title": "Bottle 750ml"},
        normalized_data={"title": "Bottle 750ml"},
        status="VALID",
    )
    db.add(sp)
    await db.flush()

    offer = SupplierOffer(
        tenant_id=tenant.id,
        supplier_id=supplier.id,
        supplier_product_id=sp.id,
        canonical_product_id=None,
        supplier_sku="M-2",
        price=799,
        currency="INR",
    )
    db.add(offer)

    rt = ReviewTask(
        tenant_id=tenant.id,
        supplier_product_id=sp.id,
        canonical_product_id=target_cp.id,
        status="PENDING",
        reason="Ambiguous match",
    )
    db.add(rt)
    await db.commit()

    cookies = await _login(client, "merge@test.com")
    res = await client.post(
        f"/api/v1/catalog/reviews/{rt.id}/decide",
        cookies=cookies,
        json={"decision": "MERGE", "target_canonical_id": target_cp.id},
    )
    assert res.status_code == 200
    assert res.json()["data"]["canonical_product_id"] == target_cp.id
