"""Comprehensive API CRUD & Failure Permutation Matrix across all 32 endpoints."""
from __future__ import annotations

import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.core.config import settings
from app.models import (
    CanonicalProduct,
    ChannelListing,
    EnrichmentRun,
    ImportJob,
    ProductMatch,
    ReviewTask,
    SupplierMembership,
    SupplierOffer,
    SupplierProduct,
)
from tests.conftest import _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    token = create_access_token(user.id, user.tenant_id, user.role)
    return {settings.COOKIE_NAME: token}


# ── 1. Health & Auth Permutations ─────────────────────────────────────────────


async def test_health_endpoint(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert "data" in body
    assert body["data"]["postgres"] == "ok"


@pytest.mark.parametrize(
    "email,password,expected_status,expected_detail",
    [
        ("nobody@test.com", "wrong", 401, "Invalid credentials"),
        ("admin@matrix.test", "wrongpassword", 401, "Invalid credentials"),
    ],
)
async def test_auth_login_failure_permutations(
    client: AsyncClient,
    db: AsyncSession,
    email: str,
    password: str,
    expected_status: int,
    expected_detail: str,
):
    t = await _make_tenant(db, "Auth Matrix Tenant")
    await _make_user(db, t.id, email="admin@matrix.test", password="correctpass123")
    await db.commit()

    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == expected_status
    assert resp.json()["detail"] == expected_detail


async def test_auth_login_missing_fields_422(client: AsyncClient):
    resp = await client.post("/api/v1/auth/login", json={"email": "only@email.com"})
    assert resp.status_code == 422
    assert "detail" in resp.json()


async def test_auth_login_me_logout_cycle(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Auth Cycle Tenant")
    u = await _make_user(db, t.id, email=f"cycle_{uuid.uuid4().hex[:6]}@test.com", password="pw123456")
    await db.commit()

    login_resp = await client.post("/api/v1/auth/login", json={"email": u.email, "password": "pw123456"})
    assert login_resp.status_code == 200
    assert login_resp.json()["data"]["email"] == u.email

    me_resp = await client.get("/api/v1/auth/me", cookies=login_resp.cookies)
    assert me_resp.status_code == 200
    assert me_resp.json()["data"]["id"] == u.id

    logout_resp = await client.post("/api/v1/auth/logout", cookies=login_resp.cookies)
    assert logout_resp.status_code == 200
    assert logout_resp.json()["data"]["message"] == "logged out"


# ── 2. Unauthenticated (401) Across All Protected Endpoints ───────────────────


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/v1/auth/me"),
        ("GET", "/api/v1/ai/models"),
        ("GET", "/api/v1/catalog/suppliers"),
        ("POST", "/api/v1/catalog/suppliers"),
        ("GET", "/api/v1/catalog/suppliers/00000000-0000-0000-0000-000000000000/mappings"),
        ("POST", "/api/v1/catalog/suppliers/00000000-0000-0000-0000-000000000000/mappings"),
        ("GET", "/api/v1/catalog/imports"),
        ("POST", "/api/v1/catalog/imports"),
        ("GET", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000"),
        ("PATCH", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000"),
        ("DELETE", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000"),
        ("POST", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000/retry"),
        ("POST", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000/cancel"),
        ("GET", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000/rows"),
        ("GET", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000/events"),
        ("POST", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000/enrich"),
        ("POST", "/api/v1/catalog/inspect"),
        ("POST", "/api/v1/catalog/imports/00000000-0000-0000-0000-000000000000/confirm"),
        ("GET", "/api/v1/catalog/catalog-items"),
        ("GET", "/api/v1/catalog/products"),
        ("POST", "/api/v1/catalog/products/00000000-0000-0000-0000-000000000000/approve"),
        ("POST", "/api/v1/catalog/products/00000000-0000-0000-0000-000000000000/publish"),
        ("GET", "/api/v1/catalog/reviews"),
        ("POST", "/api/v1/catalog/reviews/00000000-0000-0000-0000-000000000000/assign"),
        ("POST", "/api/v1/catalog/reviews/00000000-0000-0000-0000-000000000000/decide"),
        ("GET", "/api/v1/catalog/audit"),
        ("GET", "/api/v1/catalog/listings"),
        ("POST", "/api/v1/catalog/listings/00000000-0000-0000-0000-000000000000/reconcile"),
        ("GET", "/api/v1/catalog/dashboard"),
    ],
)
async def test_unauthenticated_401(client: AsyncClient, method: str, path: str):
    resp = await client.request(method, path)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Not authenticated"

    bad_resp = await client.request(method, path, cookies={settings.COOKIE_NAME: "not-a-jwt"})
    assert bad_resp.status_code == 401
    assert bad_resp.json()["detail"] == "Invalid token"


# ── 3. AI Models Endpoint ─────────────────────────────────────────────────────


async def test_ai_models_endpoint(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "AI Tenant")
    u = await _make_user(db, t.id, role="analyst")
    await db.commit()

    resp = await client.get("/api/v1/ai/models", cookies=_cookie_for(u))
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["default_provider"] == "groq"
    assert len(data["models"]) >= 1


# ── 4. Suppliers & Mappings CRUD + RBAC + 404 Permutations ────────────────────


async def test_suppliers_and_mappings_crud_and_failures(client: AsyncClient, db: AsyncSession):
    t1 = await _make_tenant(db, "Sup T1")
    t2 = await _make_tenant(db, "Sup T2")
    admin1 = await _make_user(db, t1.id, role="tenant_admin")
    viewer1 = await _make_user(db, t1.id, role="analyst")
    op1 = await _make_user(db, t1.id, role="supplier_operator")
    admin2 = await _make_user(db, t2.id, role="tenant_admin")
    await db.commit()

    # RBAC: viewer & supplier_operator cannot create suppliers
    for u in (viewer1, op1):
        r = await client.post("/api/v1/catalog/suppliers", json={"name": "Blocked"}, cookies=_cookie_for(u))
        assert r.status_code == 403
        assert r.json()["detail"] == "Not permitted"

    # Validation: missing name -> 422
    r_bad = await client.post("/api/v1/catalog/suppliers", json={}, cookies=_cookie_for(admin1))
    assert r_bad.status_code == 422

    # Create & Read supplier
    r_create = await client.post(
        "/api/v1/catalog/suppliers",
        json={"name": "Matrix Supplier"},
        cookies=_cookie_for(admin1),
    )
    assert r_create.status_code == 201
    sup_id = r_create.json()["data"]["id"]

    r_list = await client.get("/api/v1/catalog/suppliers", cookies=_cookie_for(admin1))
    assert r_list.status_code == 200
    assert any(s["id"] == sup_id for s in r_list.json()["data"])

    # Cross-tenant isolation: admin2 does not see sup_id
    r_list2 = await client.get("/api/v1/catalog/suppliers", cookies=_cookie_for(admin2))
    assert all(s["id"] != sup_id for s in r_list2.json()["data"])

    # Mappings RBAC & 404
    r_map_403 = await client.post(
        f"/api/v1/catalog/suppliers/{sup_id}/mappings",
        json={"fields": {"title": "Item Name"}},
        cookies=_cookie_for(op1),
    )
    assert r_map_403.status_code == 403
    assert r_map_403.json()["detail"] == "Not permitted"

    r_map_404 = await client.post(
        "/api/v1/catalog/suppliers/missing-sup-id/mappings",
        json={"fields": {"title": "Item Name"}},
        cookies=_cookie_for(admin1),
    )
    assert r_map_404.status_code == 404
    assert r_map_404.json()["detail"] == "Supplier not found"

    # Cross-tenant mapping create -> 404
    r_map_cross = await client.post(
        f"/api/v1/catalog/suppliers/{sup_id}/mappings",
        json={"fields": {"title": "Item Name"}},
        cookies=_cookie_for(admin2),
    )
    assert r_map_cross.status_code == 404
    assert r_map_cross.json()["detail"] == "Supplier not found"

    # Create mapping v1 and v2 -> v1 becomes inactive
    r_m1 = await client.post(
        f"/api/v1/catalog/suppliers/{sup_id}/mappings",
        json={"fields": {"supplier_sku": "SKU", "title": "Name"}},
        cookies=_cookie_for(admin1),
    )
    assert r_m1.status_code == 201
    assert r_m1.json()["data"]["version"] == 1
    assert r_m1.json()["data"]["is_active"] is True

    r_m2 = await client.post(
        f"/api/v1/catalog/suppliers/{sup_id}/mappings",
        json={"fields": {"supplier_sku": "Code", "title": "Title"}},
        cookies=_cookie_for(admin1),
    )
    assert r_m2.status_code == 201
    assert r_m2.json()["data"]["version"] == 2

    r_m_list = await client.get(
        f"/api/v1/catalog/suppliers/{sup_id}/mappings",
        cookies=_cookie_for(admin1),
    )
    assert r_m_list.status_code == 200
    versions = {m["version"]: m["is_active"] for m in r_m_list.json()["data"]}
    assert versions == {2: True, 1: False}


# ── 5. Imports Full CRUD, Lifecycle & Failure Permutations ────────────────────


async def test_imports_crud_validation_and_state_failures(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Import Matrix Tenant")
    t_other = await _make_tenant(db, "Other Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    viewer = await _make_user(db, t.id, role="analyst")
    op_unassigned = await _make_user(db, t.id, role="supplier_operator")
    other_admin = await _make_user(db, t_other.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Imp Sup")
    await db.commit()

    # 1. Upload failures: viewer -> 403, unassigned operator -> 403, missing supplier -> 404, empty -> 422, bad ext -> 422
    r_viewer = await client.post(
        "/api/v1/catalog/imports",
        data={"supplier_id": sup.id},
        files={"file": ("a.csv", b"supplier_sku,title\nS1,T1\n", "text/csv")},
        cookies=_cookie_for(viewer),
    )
    assert r_viewer.status_code == 403
    assert r_viewer.json()["detail"] == "Role not permitted"

    r_op = await client.post(
        "/api/v1/catalog/imports",
        data={"supplier_id": sup.id},
        files={"file": ("a.csv", b"supplier_sku,title\nS1,T1\n", "text/csv")},
        cookies=_cookie_for(op_unassigned),
    )
    assert r_op.status_code == 403

    r_nosup = await client.post(
        "/api/v1/catalog/imports",
        data={"supplier_id": "nonexistent-sup"},
        files={"file": ("a.csv", b"supplier_sku,title\nS1,T1\n", "text/csv")},
        cookies=_cookie_for(admin),
    )
    assert r_nosup.status_code == 404
    assert r_nosup.json()["detail"] == "Supplier not found"

    r_empty = await client.post(
        "/api/v1/catalog/imports",
        data={"supplier_id": sup.id},
        files={"file": ("empty.csv", b"", "text/csv")},
        cookies=_cookie_for(admin),
    )
    assert r_empty.status_code == 422
    assert r_empty.json()["detail"] == "File is empty"

    r_ext = await client.post(
        "/api/v1/catalog/imports",
        data={"supplier_id": sup.id},
        files={"file": ("bad.txt", b"hello", "text/plain")},
        cookies=_cookie_for(admin),
    )
    assert r_ext.status_code == 422
    assert "not allowed" in r_ext.json()["detail"]

    # 2. Create valid import
    r_create = await client.post(
        "/api/v1/catalog/imports",
        data={"supplier_id": sup.id},
        files={"file": ("valid.csv", b"supplier_sku,title\nSKU-1,Mouse\n", "text/csv")},
        headers={"Idempotency-Key": "matrix-idem-1"},
        cookies=_cookie_for(admin),
    )
    assert r_create.status_code == 202
    job_id = r_create.json()["data"]["id"]

    # 3. Read single & cross-tenant 404
    assert (await client.get(f"/api/v1/catalog/imports/{job_id}", cookies=_cookie_for(admin))).status_code == 200
    r_cross = await client.get(f"/api/v1/catalog/imports/{job_id}", cookies=_cookie_for(other_admin))
    assert r_cross.status_code == 404
    assert r_cross.json()["detail"] == "Import job not found"

    # 4. PATCH rename validation & success
    r_empty_name = await client.patch(
        f"/api/v1/catalog/imports/{job_id}",
        json={"filename": "   "},
        cookies=_cookie_for(admin),
    )
    assert r_empty_name.status_code == 422
    assert r_empty_name.json()["detail"] == "Filename cannot be empty"

    r_rename = await client.patch(
        f"/api/v1/catalog/imports/{job_id}",
        json={"filename": "renamed.csv"},
        cookies=_cookie_for(admin),
    )
    assert r_rename.status_code == 200
    assert r_rename.json()["data"]["filename"] == "renamed.csv"

    # 5. State machine failures: retry QUEUED -> 409; enrich QUEUED -> 409
    r_retry_q = await client.post(f"/api/v1/catalog/imports/{job_id}/retry", cookies=_cookie_for(admin))
    assert r_retry_q.status_code == 409
    assert "Cannot retry" in r_retry_q.json()["detail"]

    r_enrich_q = await client.post(f"/api/v1/catalog/imports/{job_id}/enrich", json={}, cookies=_cookie_for(admin))
    assert r_enrich_q.status_code == 409
    assert "must finish ingestion" in r_enrich_q.json()["detail"]

    # 6. Cancel QUEUED -> 200, then cancel CANCELLED -> 409
    r_cancel = await client.post(f"/api/v1/catalog/imports/{job_id}/cancel", cookies=_cookie_for(admin))
    assert r_cancel.status_code == 200
    assert r_cancel.json()["data"]["status"] == "CANCELLED"

    r_cancel2 = await client.post(f"/api/v1/catalog/imports/{job_id}/cancel", cookies=_cookie_for(admin))
    assert r_cancel2.status_code == 409
    assert "Cannot cancel" in r_cancel2.json()["detail"]

    # 7. Rows & Events 404 for nonexistent import
    assert (await client.get("/api/v1/catalog/imports/no-such-job/rows", cookies=_cookie_for(admin))).status_code == 404
    assert (await client.get("/api/v1/catalog/imports/no-such-job/events", cookies=_cookie_for(admin))).status_code == 404

    # 8. Delete PROCESSING import -> 409
    job_obj = await db.get(ImportJob, job_id)
    job_obj.status = "PROCESSING"
    await db.commit()
    r_del_proc = await client.delete(f"/api/v1/catalog/imports/{job_id}", cookies=_cookie_for(admin))
    assert r_del_proc.status_code == 409
    assert r_del_proc.json()["detail"] == "Cancel the running job before deleting it"

    # 9. Delete COMPLETED import that has dependent SupplierOffer, ProductMatch, EnrichmentRun, ReviewTask -> 200 (cascade clean)
    job_obj.status = "COMPLETED"
    sp = SupplierProduct(
        tenant_id=t.id,
        supplier_id=sup.id,
        import_job_id=job_id,
        source_record_key="row-1",
        supplier_sku="SKU-1",
        raw_data={"title": "Mouse"},
        normalized_data={"title": "Mouse"},
        status="VALID",
    )
    db.add(sp)
    await db.flush()
    db.add(SupplierOffer(tenant_id=t.id, supplier_id=sup.id, supplier_product_id=sp.id, supplier_sku="SKU-1", price=10.0, currency="USD"))
    db.add(ProductMatch(tenant_id=t.id, supplier_product_id=sp.id, decision="NEW", evidence=[]))
    db.add(EnrichmentRun(tenant_id=t.id, supplier_product_id=sp.id, model_name="m", prompt_version="1", schema_version="1", input_hash="h", output={}, status="SUCCEEDED"))
    db.add(ReviewTask(tenant_id=t.id, supplier_product_id=sp.id, reason="Test"))
    await db.commit()

    r_del_ok = await client.delete(f"/api/v1/catalog/imports/{job_id}", cookies=_cookie_for(admin))
    assert r_del_ok.status_code == 200
    assert r_del_ok.json()["data"] == {"deleted": True, "id": job_id}


async def test_enrich_provider_validation_failures(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Enrich Val Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Enrich Sup")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="COMPLETED",
        source_key="k",
        checksum="c",
        filename="f.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(job)
    await db.commit()

    r_bad_prov = await client.post(
        f"/api/v1/catalog/imports/{job.id}/enrich",
        json={"provider": "unknown_ai"},
        cookies=_cookie_for(admin),
    )
    assert r_bad_prov.status_code == 422
    assert "detail" in r_bad_prov.json()


# ── 6. Multi-Supplier Inspect, Confirm & Catalog Items Permutations ───────────


async def test_multisupplier_inspect_confirm_failures(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Inspect Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    viewer = await _make_user(db, t.id, role="analyst")
    await db.commit()

    # Viewer forbidden
    r_v = await client.post(
        "/api/v1/catalog/inspect",
        files={"file": ("cat.csv", b"supplier_code,supplier_sku,title\nSUP1,S1,Item\n", "text/csv")},
        cookies=_cookie_for(viewer),
    )
    assert r_v.status_code == 403

    # Empty file -> 422
    r_empty = await client.post(
        "/api/v1/catalog/inspect",
        files={"file": ("empty.csv", b"", "text/csv")},
        cookies=_cookie_for(admin),
    )
    assert r_empty.status_code == 422
    assert r_empty.json()["detail"] == "File is empty"

    # Bad extension -> 422
    r_bad_ext = await client.post(
        "/api/v1/catalog/inspect",
        files={"file": ("cat.txt", b"hello", "text/plain")},
        cookies=_cookie_for(admin),
    )
    assert r_bad_ext.status_code == 422
    assert "not allowed" in r_bad_ext.json()["detail"]

    # Confirm on nonexistent job -> 404
    r_c404 = await client.post(
        "/api/v1/catalog/imports/missing-id/confirm",
        json={"decisions": []},
        cookies=_cookie_for(admin),
    )
    assert r_c404.status_code == 404
    assert r_c404.json()["detail"] == "Import job not found"

    # Inspect with missing supplier -> AWAITING_APPROVAL, then confirm
    r_ok = await client.post(
        "/api/v1/catalog/inspect",
        files={"file": ("cat.csv", b"supplier_code,supplier_sku,title\nNEW_SUP,S1,Item\n", "text/csv")},
        cookies=_cookie_for(admin),
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["data"]["status"] == "AWAITING_APPROVAL"
    imp_id = r_ok.json()["data"]["import_id"]

    # Missing name in confirm decision -> 422
    r_confirm_bad = await client.post(
        f"/api/v1/catalog/imports/{imp_id}/confirm",
        json={"decisions": [{"code": "NEW_SUP", "action": "CREATE"}]},
        cookies=_cookie_for(admin),
    )
    assert r_confirm_bad.status_code == 422

    r_confirm = await client.post(
        f"/api/v1/catalog/imports/{imp_id}/confirm",
        json={"decisions": [{"code": "NEW_SUP", "name": "New Supplier", "action": "CREATE"}]},
        cookies=_cookie_for(admin),
    )
    assert r_confirm.status_code == 202

    # Confirming again when no longer AWAITING_APPROVAL -> 409
    r_confirm_again = await client.post(
        f"/api/v1/catalog/imports/{imp_id}/confirm",
        json={"decisions": []},
        cookies=_cookie_for(admin),
    )
    assert r_confirm_again.status_code == 409
    assert "not AWAITING_APPROVAL" in r_confirm_again.json()["detail"]

    # Catalog items explorer returns list envelope
    r_items = await client.get("/api/v1/catalog/catalog-items", cookies=_cookie_for(admin))
    assert r_items.status_code == 200
    assert isinstance(r_items.json()["data"], list)


# ── 7. Products, Reviews, Audit, Listings & Dashboard Permutations ────────────


async def test_products_reviews_listings_dashboard_permutations(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Full Flow Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    viewer = await _make_user(db, t.id, role="analyst")
    sup = await _make_supplier(db, t.id, "Flow Sup")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="COMPLETED",
        source_key="k2",
        checksum="c2",
        filename="f2.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(job)
    await db.flush()

    cp = CanonicalProduct(
        tenant_id=t.id,
        canonical_title="USB-C Hub",
        brand="Anker",
        status="NEEDS_REVIEW",
    )
    db.add(cp)
    await db.flush()

    sp = SupplierProduct(
        tenant_id=t.id,
        supplier_id=sup.id,
        import_job_id=job.id,
        source_record_key="r1",
        supplier_sku="HUB-1",
        raw_data={"title": "USB-C Hub"},
        normalized_data={"title": "USB-C Hub"},
        status="VALID",
    )
    db.add(sp)
    await db.flush()

    rt = ReviewTask(
        tenant_id=t.id,
        supplier_product_id=sp.id,
        canonical_product_id=cp.id,
        reason="Low confidence",
    )
    db.add(rt)
    await db.commit()

    # Review assign/decide failures
    assert (await client.post(f"/api/v1/catalog/reviews/{rt.id}/assign", cookies=_cookie_for(viewer))).status_code == 403
    assert (await client.post("/api/v1/catalog/reviews/missing/assign", cookies=_cookie_for(admin))).status_code == 404

    r_bad_dec = await client.post(
        f"/api/v1/catalog/reviews/{rt.id}/decide",
        json={"decision": "INVALID_DECISION"},
        cookies=_cookie_for(admin),
    )
    assert r_bad_dec.status_code == 422
    assert "Decision must be" in r_bad_dec.json()["detail"]

    r_stale = await client.post(
        f"/api/v1/catalog/reviews/{rt.id}/decide",
        json={"decision": "APPROVED", "expected_version": 999},
        cookies=_cookie_for(admin),
    )
    assert r_stale.status_code == 409
    assert "Stale version" in r_stale.json()["detail"]

    # Approve & Publish failures
    assert (await client.post(f"/api/v1/catalog/products/{cp.id}/approve", cookies=_cookie_for(viewer))).status_code == 403
    assert (await client.post("/api/v1/catalog/products/missing/approve", cookies=_cookie_for(admin))).status_code == 404

    # Publish unapproved -> 409
    r_pub_409 = await client.post(
        f"/api/v1/catalog/products/{cp.id}/publish",
        json={"channel": "amazon_sandbox"},
        cookies=_cookie_for(admin),
    )
    assert r_pub_409.status_code == 409
    assert "must be APPROVED" in r_pub_409.json()["detail"]

    # Publish unsupported channel -> 422
    r_pub_422 = await client.post(
        f"/api/v1/catalog/products/{cp.id}/publish",
        json={"channel": "invalid_channel"},
        cookies=_cookie_for(admin),
    )
    assert r_pub_422.status_code == 422

    # Approve -> Publish -> Reconcile failure (no external_listing_id yet -> 409)
    r_app = await client.post(f"/api/v1/catalog/products/{cp.id}/approve", cookies=_cookie_for(admin))
    assert r_app.status_code == 200
    assert r_app.json()["data"]["status"] == "APPROVED"

    r_pub = await client.post(
        f"/api/v1/catalog/products/{cp.id}/publish",
        json={"channel": "amazon_sandbox"},
        cookies=_cookie_for(admin),
    )
    assert r_pub.status_code == 202
    listing_id = r_pub.json()["data"]["listing_id"]

    r_rec_409 = await client.post(
        f"/api/v1/catalog/listings/{listing_id}/reconcile",
        cookies=_cookie_for(admin),
    )
    assert r_rec_409.status_code == 409
    assert r_rec_409.json()["detail"] == "Listing has no external_listing_id to reconcile"

    r_rec_404 = await client.post(
        "/api/v1/catalog/listings/missing/reconcile",
        cookies=_cookie_for(admin),
    )
    assert r_rec_404.status_code == 404

    # Reconcile success when external_listing_id is present
    listing_obj = await db.get(ChannelListing, listing_id)
    listing_obj.external_listing_id = "AMZ-EXT-123"
    listing_obj.status = "PUBLISHED"
    await db.commit()

    r_rec_ok = await client.post(
        f"/api/v1/catalog/listings/{listing_id}/reconcile",
        cookies=_cookie_for(admin),
    )
    assert r_rec_ok.status_code == 200

    # List endpoints: products, reviews, audit, listings, dashboard
    for ep in ("products", "reviews", "audit", "listings", "dashboard"):
        r_ep = await client.get(f"/api/v1/catalog/{ep}", cookies=_cookie_for(admin))
        assert r_ep.status_code == 200
        assert "data" in r_ep.json()
