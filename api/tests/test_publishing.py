"""Tests for Phase 6 Marketplace channel validation, publishing, and reconciliation."""
from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    CanonicalProduct,
    ImportJob,
    ProductIdentifier,
    SupplierOffer,
    SupplierProduct,
)
from app.worker import process_publish
from tests.conftest import TestSession, _login, _make_supplier, _make_tenant, _make_user


@pytest.mark.asyncio
async def test_publish_requires_approved_and_publishes_to_amazon_sandbox(
    client: AsyncClient, db: AsyncSession
):
    tenant = await _make_tenant(db, "Pub Tenant")
    user = await _make_user(db, tenant.id, email="pub@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Pub Supplier")
    await db.flush()

    cp = CanonicalProduct(
        tenant_id=tenant.id,
        canonical_title="Northstar Bottle 750ml",
        brand="Northstar",
        model="NS-750",
        category_path="Kitchen > Drinkware",
        status="READY_FOR_APPROVAL",
        quality_score=100,
    )
    db.add(cp)
    await db.flush()

    db.add(
        ProductIdentifier(
            tenant_id=tenant.id,
            canonical_product_id=cp.id,
            identifier_type="BARCODE",
            identifier_value="8901234567890",
        )
    )
    job = ImportJob(
        tenant_id=tenant.id,
        supplier_id=supplier.id,
        created_by=user.id,
        status="COMPLETED",
        source_key="kp",
        checksum="cp",
        filename="fp.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key="idem-pub-1",
    )
    db.add(job)
    await db.flush()

    sp = SupplierProduct(
        tenant_id=tenant.id,
        supplier_id=supplier.id,
        import_job_id=job.id,
        source_record_key="row:1",
        supplier_sku="P-1",
        raw_data={"title": "Northstar Bottle 750ml"},
        normalized_data={"title": "Northstar Bottle 750ml"},
        status="VALID",
    )
    db.add(sp)
    await db.flush()

    db.add(
        SupplierOffer(
            tenant_id=tenant.id,
            supplier_id=supplier.id,
            supplier_product_id=sp.id,
            canonical_product_id=cp.id,
            supplier_sku="P-1",
            price=799,
            currency="INR",
        )
    )
    await db.commit()

    cookies = await _login(client, "pub@test.com")

    # Cannot publish before APPROVED
    blocked = await client.post(
        f"/api/v1/catalog/products/{cp.id}/publish",
        cookies=cookies,
        json={"channel": "amazon_sandbox"},
    )
    assert blocked.status_code == 409

    # Approve first
    app_res = await client.post(f"/api/v1/catalog/products/{cp.id}/approve", cookies=cookies)
    assert app_res.status_code == 200
    assert app_res.json()["data"]["status"] == "APPROVED"

    # Enqueue publish
    pub_res = await client.post(
        f"/api/v1/catalog/products/{cp.id}/publish",
        cookies=cookies,
        json={"channel": "amazon_sandbox"},
    )
    assert pub_res.status_code == 202
    listing_id = pub_res.json()["data"]["listing_id"]

    await process_publish(listing_id, session_factory=TestSession)

    # Check listings & reconcile
    list_res = await client.get("/api/v1/catalog/listings", cookies=cookies)
    assert list_res.status_code == 200
    listings = list_res.json()["data"]
    assert len(listings) == 1
    assert listings[0]["status"] == "PUBLISHED"
    assert listings[0]["external_listing_id"].startswith("AMAZON-")

    rec_res = await client.post(
        f"/api/v1/catalog/listings/{listing_id}/reconcile", cookies=cookies
    )
    assert rec_res.status_code == 200
    assert rec_res.json()["data"]["remote"]["remote_status"] == "ACTIVE"
