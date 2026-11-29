"""Integration tests for auth, suppliers, and imports."""
from __future__ import annotations

import io
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import _make_tenant, _make_user, _make_supplier, _login
from app.models import SupplierMembership


# ── Auth ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_login_success(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Auth Tenant")
    user = await _make_user(db, tenant.id, email="login@test.com")
    await db.commit()

    cookies = await _login(client, "login@test.com")
    assert "catalogue_session" in cookies


@pytest.mark.asyncio
async def test_login_bad_password(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Auth Tenant 2")
    user = await _make_user(db, tenant.id, email="badpw@test.com")
    await db.commit()

    r = await client.post("/api/v1/auth/login", json={"email": "badpw@test.com", "password": "wrong"})
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_me(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Me Tenant")
    user = await _make_user(db, tenant.id, email="me@test.com")
    await db.commit()

    cookies = await _login(client, "me@test.com")
    r = await client.get("/api/v1/auth/me", cookies=cookies)
    assert r.status_code == 200
    assert r.json()["data"]["email"] == "me@test.com"


# ── Supplier isolation ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cross_tenant_supplier_hidden(client: AsyncClient, db: AsyncSession):
    t1 = await _make_tenant(db, "Tenant One")
    t2 = await _make_tenant(db, "Tenant Two")
    u1 = await _make_user(db, t1.id, email="u1@t1.com")
    s2 = await _make_supplier(db, t2.id, "T2 Supplier")
    await db.commit()

    cookies = await _login(client, "u1@t1.com")
    r = await client.get("/api/v1/catalog/suppliers", cookies=cookies)
    ids = [s["id"] for s in r.json()["data"]]
    assert s2.id not in ids


# ── Supplier operator access ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_operator_blocked_from_unassigned_supplier(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Op Tenant")
    op = await _make_user(db, tenant.id, email="op@test.com", role="supplier_operator")
    supplier = await _make_supplier(db, tenant.id, "Unassigned")
    await db.commit()

    cookies = await _login(client, "op@test.com")
    idem = str(uuid.uuid4())
    r = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": idem},
        data={"supplier_id": supplier.id},
        files={"file": ("test.csv", io.BytesIO(b"a,b\n1,2"), "text/csv")},
    )
    assert r.status_code == 403


# ── File validation ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_bad_extension_rejected(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Ext Tenant")
    user = await _make_user(db, tenant.id, email="ext@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Ext Supplier")
    await db.commit()

    cookies = await _login(client, "ext@test.com")
    r = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": str(uuid.uuid4())},
        data={"supplier_id": supplier.id},
        files={"file": ("products.txt", io.BytesIO(b"col1,col2\n1,2"), "text/plain")},
    )
    assert r.status_code == 422


# ── Import idempotency ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_idempotency_replay(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Idem Tenant")
    user = await _make_user(db, tenant.id, email="idem@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Idem Supplier")
    await db.commit()

    cookies = await _login(client, "idem@test.com")
    idem = str(uuid.uuid4())
    file_bytes = b"id,name\n1,Widget"

    r1 = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": idem},
        data={"supplier_id": supplier.id},
        files={"file": ("products.csv", io.BytesIO(file_bytes), "text/csv")},
    )
    assert r1.status_code == 202
    job_id = r1.json()["data"]["id"]

    r2 = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": idem},
        data={"supplier_id": supplier.id},
        files={"file": ("products.csv", io.BytesIO(file_bytes), "text/csv")},
    )
    assert r2.status_code == 202
    assert r2.json()["data"]["id"] == job_id


@pytest.mark.asyncio
async def test_idempotency_conflict(client: AsyncClient, db: AsyncSession):
    tenant = await _make_tenant(db, "Conflict Tenant")
    user = await _make_user(db, tenant.id, email="conflict@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Conflict Supplier")
    await db.commit()

    cookies = await _login(client, "conflict@test.com")
    idem = str(uuid.uuid4())

    await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": idem},
        data={"supplier_id": supplier.id},
        files={"file": ("products.csv", io.BytesIO(b"id,name\n1,A"), "text/csv")},
    )

    r = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": idem},
        data={"supplier_id": supplier.id},
        files={"file": ("products.csv", io.BytesIO(b"id,name\n1,DIFFERENT"), "text/csv")},
    )
    assert r.status_code == 409


# ── MinIO object existence ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_object_exists_in_minio(client: AsyncClient, db: AsyncSession):
    from app.core.storage import head_object

    tenant = await _make_tenant(db, "Minio Tenant")
    user = await _make_user(db, tenant.id, email="minio@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Minio Supplier")
    await db.commit()

    cookies = await _login(client, "minio@test.com")
    idem = str(uuid.uuid4())

    r = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": idem},
        data={"supplier_id": supplier.id},
        files={"file": ("data.csv", io.BytesIO(b"id,name\n1,Product A"), "text/csv")},
    )
    assert r.status_code == 202
    source_key = r.json()["data"]["id"]

    # Reconstruct the key from the response
    job_data = r.json()["data"]
    key = f"tenants/{tenant.id}/suppliers/{supplier.id}/imports/{idem}/source"
    meta = await head_object(key)
    assert meta["ResponseMetadata"]["HTTPStatusCode"] == 200
