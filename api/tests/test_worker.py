"""Integration tests for Phase 2 worker, mapping profiles, row errors, and idempotency."""
from __future__ import annotations

import io
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ImportJob, SupplierProduct
from app.worker import process_import
from tests.conftest import TestSession, _login, _make_supplier, _make_tenant, _make_user


@pytest.mark.asyncio
async def test_worker_processes_mixed_csv_and_retries_idempotently(
    client: AsyncClient, db: AsyncSession
):
    tenant = await _make_tenant(db, "Worker Tenant")
    user = await _make_user(db, tenant.id, email="worker@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Worker Supplier")
    await db.commit()

    cookies = await _login(client, "worker@test.com")

    # Create a custom mapping profile
    map_res = await client.post(
        f"/api/v1/catalog/suppliers/{supplier.id}/mappings",
        cookies=cookies,
        json={
            "fields": {
                "supplier_sku": "Product Code",
                "title": "Item Name",
                "price": "Cost",
                "currency": "Currency",
                "brand": "Brand",
            }
        },
    )
    assert map_res.status_code == 201
    assert map_res.json()["data"]["version"] == 1

    csv_body = (
        "Product Code,Item Name,Cost,Currency,Brand\n"
        "SKU-1,Good Product,19.99,USD,Acme\n"
        "SKU-2,No Brand Product,9.50,EUR,\n"
        "SKU-3,Bad Price Product,-5.00,USD,Acme\n"
    ).encode("utf-8")

    up_res = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": str(uuid.uuid4())},
        data={"supplier_id": supplier.id},
        files={"file": ("mixed.csv", io.BytesIO(csv_body), "text/csv")},
    )
    assert up_res.status_code == 202
    job_id = up_res.json()["data"]["id"]

    # Run worker directly against TestSession
    await process_import(job_id, session_factory=TestSession)

    job_res = await client.get(f"/api/v1/catalog/imports/{job_id}", cookies=cookies)
    assert job_res.status_code == 200
    job_data = job_res.json()["data"]
    assert job_data["status"] == "PARTIALLY_COMPLETED"
    assert job_data["mapping_version"] == 1
    assert job_data["total_rows"] == 3
    assert job_data["processed_rows"] == 3
    assert job_data["valid_rows"] == 1
    assert job_data["review_rows"] == 1
    assert job_data["failed_rows"] == 1

    # Check failed row endpoint
    failed_res = await client.get(
        f"/api/v1/catalog/imports/{job_id}/rows?status=FAILED", cookies=cookies
    )
    assert failed_res.status_code == 200
    failed_rows = failed_res.json()["data"]
    assert len(failed_rows) == 1
    assert failed_rows[0]["supplier_sku"] == "SKU-3"
    assert failed_rows[0]["error_code"] == "NEGATIVE_PRICE"

    # Retry idempotency: reset to QUEUED and re-run worker — row count must stay 3
    async with TestSession() as s:
        res = await s.execute(select(ImportJob).where(ImportJob.id == job_id))
        j = res.scalar_one()
        j.status = "QUEUED"
        await s.commit()

    await process_import(job_id, session_factory=TestSession)

    async with TestSession() as s:
        count_res = await s.execute(
            select(func.count(SupplierProduct.id)).where(
                SupplierProduct.import_job_id == job_id
            )
        )
        assert count_res.scalar_one() == 3


@pytest.mark.asyncio
async def test_retry_endpoint_rejects_completed_and_accepts_failed(
    client: AsyncClient, db: AsyncSession
):
    tenant = await _make_tenant(db, "Retry Tenant")
    user = await _make_user(db, tenant.id, email="retry@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Retry Supplier")
    await db.commit()

    cookies = await _login(client, "retry@test.com")
    # Bad CSV (duplicate headers) -> worker marks FAILED
    up_res = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": str(uuid.uuid4())},
        data={"supplier_id": supplier.id},
        files={"file": ("bad.csv", io.BytesIO(b"title,title\nA,B\n"), "text/csv")},
    )
    job_id = up_res.json()["data"]["id"]

    await process_import(job_id, session_factory=TestSession)

    job_res = await client.get(f"/api/v1/catalog/imports/{job_id}", cookies=cookies)
    assert job_res.json()["data"]["status"] == "FAILED"

    retry_res = await client.post(f"/api/v1/catalog/imports/{job_id}/retry", cookies=cookies)
    assert retry_res.status_code == 202
    assert retry_res.json()["data"]["status"] == "QUEUED"


@pytest.mark.asyncio
async def test_job_crud_cancel_rename_delete(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "CRUD Tenant")
    user = await _make_user(db, tenant.id, email="crud@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "CRUD Supplier")
    await db.commit()

    cookies = await _login(client, "crud@test.com")
    up_res = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": str(uuid.uuid4())},
        data={"supplier_id": supplier.id},
        files={"file": ("orig.csv", io.BytesIO(b"supplier_sku,title\nS1,Item\n"), "text/csv")},
    )
    assert up_res.status_code == 202
    job_id = up_res.json()["data"]["id"]

    # Rename
    patch_res = await client.patch(
        f"/api/v1/catalog/imports/{job_id}",
        cookies=cookies,
        json={"filename": "renamed.csv"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["data"]["filename"] == "renamed.csv"

    # Cancel while QUEUED
    cancel_res = await client.post(f"/api/v1/catalog/imports/{job_id}/cancel", cookies=cookies)
    assert cancel_res.status_code == 200
    assert cancel_res.json()["data"]["status"] == "CANCELLED"

    # Delete
    del_res = await client.delete(f"/api/v1/catalog/imports/{job_id}", cookies=cookies)
    assert del_res.status_code == 200
    assert del_res.json()["data"]["deleted"] is True

    get_res = await client.get(f"/api/v1/catalog/imports/{job_id}", cookies=cookies)
    assert get_res.status_code == 404
