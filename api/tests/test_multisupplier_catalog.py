"""Integration tests for multi-supplier Catalog inspect, supplier approval/skip, and explorer."""
from __future__ import annotations

import io

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Supplier
from app.worker import process_import
from tests.conftest import TestSession, _login, _make_tenant, _make_user


@pytest.mark.asyncio
async def test_multisupplier_inspect_approve_skip_and_catalog_items(
    client: AsyncClient, db: AsyncSession
):
    tenant = await _make_tenant(db, "Catalog Tenant")
    user = await _make_user(db, tenant.id, email="cat@test.com", role="catalogue_manager")
    existing = Supplier(
        tenant_id=tenant.id, external_code="SUP-001", name="Northstar Home Goods"
    )
    db.add(existing)
    await db.commit()

    cookies = await _login(client, "cat@test.com")
    csv_body = (
        "supplier_id,supplier_name,supplier_sku,product_title,brand,price,currency\n"
        "SUP-001,Northstar Home Goods,NS-1,Water Bottle,Northstar,799.00,INR\n"
        "SUP-002,Urban Living Traders,ULT-1,Coffee Mug,Urban Living,249.00,INR\n"
        "SUP-003,Apex Fitness Supply,AF-1,Yoga Mat,Apex Fitness,\"1,199\",INR\n"
    ).encode("utf-8")

    inspect_res = await client.post(
        "/api/v1/catalog/inspect",
        cookies=cookies,
        files={"file": ("multi.csv", io.BytesIO(csv_body), "text/csv")},
    )
    assert inspect_res.status_code == 200
    data = inspect_res.json()["data"]
    assert data["status"] == "AWAITING_APPROVAL"
    assert len(data["existing_suppliers"]) == 1
    assert len(data["missing_suppliers"]) == 2
    import_id = data["import_id"]

    # Approve SUP-002, skip SUP-003
    confirm_res = await client.post(
        f"/api/v1/catalog/imports/{import_id}/confirm",
        cookies=cookies,
        json={
            "decisions": [
                {"code": "SUP-002", "name": "Urban Living Traders", "action": "CREATE"},
                {"code": "SUP-003", "name": "Apex Fitness Supply", "action": "SKIP"},
            ]
        },
    )
    assert confirm_res.status_code == 202
    assert confirm_res.json()["data"]["created_suppliers"] == 1
    assert confirm_res.json()["data"]["skipped_suppliers"] == 1

    # Run worker
    await process_import(import_id, session_factory=TestSession)

    # Verify SUP-002 was created and SUP-003 was not
    async with TestSession() as s:
        sup_res = await s.execute(select(Supplier).where(Supplier.tenant_id == tenant.id))
        codes = {sup.external_code for sup in sup_res.scalars().all()}
        assert codes == {"SUP-001", "SUP-002"}

    # Verify catalog-items endpoint
    items_res = await client.get("/api/v1/catalog/catalog-items", cookies=cookies)
    assert items_res.status_code == 200
    items = items_res.json()["data"]
    by_sku = {i["supplier_sku"]: i for i in items}
    assert by_sku["NS-1"]["status"] == "VALID"
    assert by_sku["ULT-1"]["status"] == "VALID"
    assert by_sku["AF-1"]["status"] == "SKIPPED"
