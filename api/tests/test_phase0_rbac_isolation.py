"""Phase 0 regression tests: supplier-level isolation, RBAC matrix, session hardening & ops endpoints."""
from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.main import _redact, _sanitize_request_id
from app.models import (
    AuditEvent,
    CanonicalProduct,
    ChannelListing,
    ImportJob,
    ReviewTask,
    SupplierMembership,
    SupplierOffer,
    SupplierProduct,
)
from tests.conftest import _make_supplier, _make_tenant, _make_user


def _cookie_for(user, cookie_name: str | None = None) -> dict[str, str]:
    name = cookie_name or settings.COOKIE_NAME
    token = create_access_token(
        user.id,
        user.tenant_id,
        user.role,
        token_version=getattr(user, "token_version", 1),
    )
    return {name: token}


@pytest.mark.asyncio
async def test_supplier_operator_cannot_access_tenant_wide_endpoints_or_other_supplier(
    client: AsyncClient, db: AsyncSession
):
    t = await _make_tenant(db, "Phase0 Isolation Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    op_a = await _make_user(db, t.id, role="supplier_operator")
    sup_a = await _make_supplier(db, t.id, "Supplier A")
    sup_b = await _make_supplier(db, t.id, "Supplier B")
    db.add(SupplierMembership(tenant_id=t.id, user_id=op_a.id, supplier_id=sup_a.id))

    job_a = ImportJob(
        tenant_id=t.id,
        supplier_id=sup_a.id,
        created_by=admin.id,
        status="COMPLETED",
        source_key="ka",
        checksum="ca",
        filename="a.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    job_b = ImportJob(
        tenant_id=t.id,
        supplier_id=sup_b.id,
        created_by=admin.id,
        status="COMPLETED",
        source_key="kb",
        checksum="cb",
        filename="b.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add_all([job_a, job_b])
    await db.flush()

    cp = CanonicalProduct(
        tenant_id=t.id,
        canonical_title="Secret Supplier B Widget",
        brand="Acme",
        status="APPROVED",
    )
    db.add(cp)
    await db.flush()

    sp_b = SupplierProduct(
        tenant_id=t.id,
        supplier_id=sup_b.id,
        import_job_id=job_b.id,
        source_record_key="1",
        supplier_sku="SECRET-B",
        raw_data={"title": "Secret B"},
        normalized_data={"title": "Secret B"},
        status="REVIEW",
    )
    db.add(sp_b)
    await db.flush()

    db.add(
        SupplierOffer(
            tenant_id=t.id,
            supplier_id=sup_b.id,
            supplier_product_id=sp_b.id,
            canonical_product_id=cp.id,
            supplier_sku="SECRET-B",
            price=99.99,
            currency="USD",
        )
    )
    rt_b = ReviewTask(
        tenant_id=t.id,
        supplier_product_id=sp_b.id,
        canonical_product_id=cp.id,
        reason="Low confidence",
    )
    db.add(rt_b)
    db.add(
        ChannelListing(
            tenant_id=t.id,
            canonical_product_id=cp.id,
            channel="amazon_sandbox",
            status="PUBLISHED",
            external_listing_id="AMZ-SECRET",
        )
    )
    db.add(
        AuditEvent(
            tenant_id=t.id,
            actor_id=admin.id,
            entity_type="canonical_product",
            entity_id=cp.id,
            action="APPROVED",
        )
    )
    await db.commit()

    op_cookies = _cookie_for(op_a)
    for path in (
        "/api/v1/catalog/reviews",
        "/api/v1/catalog/products",
        "/api/v1/catalog/listings",
        "/api/v1/catalog/audit",
    ):
        r = await client.get(path, cookies=op_cookies)
        assert r.status_code == 403, f"Expected 403 on {path}, got {r.status_code}"

    # Dashboard only counts operator's own suppliers & imports, and zeros tenant-wide totals
    dash = await client.get("/api/v1/catalog/dashboard", cookies=op_cookies)
    assert dash.status_code == 200
    d = dash.json()["data"]
    assert d["suppliers"] == 1
    assert d["imports"] == 1
    assert d["pending_reviews"] == 0
    assert d["canonical_products"] == 0
    assert d["approved_products"] == 0
    assert d["published_listings"] == 0

    # Admin retains full visibility
    assert (await client.get("/api/v1/catalog/reviews", cookies=_cookie_for(admin))).status_code == 200
    assert (await client.get("/api/v1/catalog/products", cookies=_cookie_for(admin))).status_code == 200
    assert (await client.get("/api/v1/catalog/listings", cookies=_cookie_for(admin))).status_code == 200
    assert (await client.get("/api/v1/catalog/audit", cookies=_cookie_for(admin))).status_code == 200


@pytest.mark.asyncio
async def test_role_permission_matrix_for_reviewer_analyst_and_integration(
    client: AsyncClient, db: AsyncSession
):
    t = await _make_tenant(db, "Phase0 Role Matrix Tenant")
    reviewer = await _make_user(db, t.id, role="reviewer")
    analyst = await _make_user(db, t.id, role="analyst")
    svc = await _make_user(db, t.id, role="integration_service")
    await db.commit()

    # Reviewer can read reviews & products, cannot create suppliers
    assert (await client.get("/api/v1/catalog/reviews", cookies=_cookie_for(reviewer))).status_code == 200
    assert (await client.post("/api/v1/catalog/suppliers", json={"name": "X"}, cookies=_cookie_for(reviewer))).status_code == 403

    # Analyst is strictly read-only
    assert (await client.get("/api/v1/catalog/products", cookies=_cookie_for(analyst))).status_code == 200
    assert (await client.get("/api/v1/catalog/metrics", cookies=_cookie_for(analyst))).status_code in (404,)
    assert (await client.get("/metrics", cookies=_cookie_for(analyst))).status_code == 403

    # Integration service cannot access reviews
    assert (await client.get("/api/v1/catalog/reviews", cookies=_cookie_for(svc))).status_code == 403
    assert (await client.get("/api/v1/catalog/listings", cookies=_cookie_for(svc))).status_code == 200


@pytest.mark.asyncio
async def test_custom_cookie_name_and_token_revocation(
    client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "COOKIE_NAME", "custom_cat_cookie")
    t = await _make_tenant(db, "Cookie Tenant")
    user = await _make_user(db, t.id, email="cookie@test.com", role="tenant_admin")
    await db.commit()

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "cookie@test.com", "password": "testpass123"},
    )
    assert login_res.status_code == 200
    assert "custom_cat_cookie" in login_res.cookies

    me_res = await client.get("/api/v1/auth/me", cookies=login_res.cookies)
    assert me_res.status_code == 200
    assert me_res.json()["data"]["email"] == "cookie@test.com"

    # Logout revokes the JTI in Redis
    out_res = await client.post("/api/v1/auth/logout", cookies=login_res.cookies)
    assert out_res.status_code == 200
    reused = await client.get("/api/v1/auth/me", cookies={"custom_cat_cookie": login_res.cookies["custom_cat_cookie"]})
    assert reused.status_code == 401


@pytest.mark.asyncio
async def test_operational_endpoints_and_redaction(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Ops Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    op = await _make_user(db, t.id, role="supplier_operator")
    await db.commit()

    live = await client.get("/livez")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}

    # Unauthenticated and non-admin denied on /metrics and /metrics/prometheus
    assert (await client.get("/metrics")).status_code == 401
    assert (await client.get("/metrics", cookies=_cookie_for(op))).status_code == 403
    assert (await client.get("/metrics", cookies=_cookie_for(admin))).status_code == 200
    assert (await client.get("/metrics/prometheus", cookies=_cookie_for(op))).status_code == 403
    assert (await client.get("/metrics/prometheus", cookies=_cookie_for(admin))).status_code == 200

    redacted = _redact({"groq_api_key": "gsk_123", "nested": {"Authorization": "Bearer abc", "ok": 1}})
    assert redacted["groq_api_key"] == "***"
    assert redacted["nested"]["Authorization"] == "***"
    assert redacted["nested"]["ok"] == 1

    # Invalid request id falls back to generated UUID
    assert _sanitize_request_id("bad\nheader\r\ninjection") != "bad\nheader\r\ninjection"
    assert _sanitize_request_id("valid-req.123") == "valid-req.123"
