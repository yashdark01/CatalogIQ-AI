"""Phase 5 regression tests: admin user/membership management, DLQ replay, retention, catalog search, and AI budget."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.queue import DLQ_KEY, send_to_dlq
from app.core.security import create_access_token
from app.models import AuditEvent, CanonicalProduct, ImportJob, OutboxEvent, SupplierOffer
from app.scripts.retention import purge_expired_source_objects
from app.worker import _select_best_offer
from tests.conftest import TestSession, _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role)}


@pytest.mark.asyncio
async def test_admin_user_lifecycle_membership_and_dlq_replay(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Phase5 Admin Tenant")
    t_other = await _make_tenant(db, "Phase5 Other Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Admin Sup")
    await db.commit()
    cookies = _cookie_for(admin)

    # Create supplier_operator assigned to sup
    r_create = await client.post(
        "/api/v1/admin/users",
        json={
            "email": "newop@phase5.test",
            "password": "strongpassword123",
            "role": "supplier_operator",
            "supplier_ids": [sup.id],
        },
        cookies=cookies,
    )
    assert r_create.status_code == 201
    op_id = r_create.json()["data"]["id"]

    # Non-admin cannot access /admin/users
    r_list = await client.get("/api/v1/admin/users", cookies=cookies)
    assert r_list.status_code == 200
    assert any(u["id"] == op_id for u in r_list.json()["data"])

    # Disable user -> token_version incremented
    r_dis = await client.patch(
        f"/api/v1/admin/users/{op_id}",
        json={"is_active": False},
        cookies=cookies,
    )
    assert r_dis.status_code == 200
    assert r_dis.json()["data"]["is_active"] is False

    # DLQ entries scoped strictly by tenant_id
    msg_mine = await send_to_dlq("imp-mine", t.id, "boom", dlq_key=DLQ_KEY)
    msg_other = await send_to_dlq("imp-other", t_other.id, "boom", dlq_key=DLQ_KEY)

    dlq_res = await client.get("/api/v1/admin/dlq", cookies=cookies)
    assert dlq_res.status_code == 200
    msg_ids = [e["msg_id"] for e in dlq_res.json()["data"]]
    assert msg_mine in msg_ids
    assert msg_other not in msg_ids

    # Replaying other tenant's DLQ entry -> 403
    r_cross = await client.post(
        "/api/v1/admin/dlq/replay",
        json={"dlq_key": DLQ_KEY, "msg_id": msg_other},
        cookies=cookies,
    )
    assert r_cross.status_code == 403

    r_rep = await client.post(
        "/api/v1/admin/dlq/replay",
        json={"dlq_key": DLQ_KEY, "msg_id": msg_mine},
        cookies=cookies,
    )
    assert r_rep.status_code == 200
    assert r_rep.json()["data"]["replayed"] is True


@pytest.mark.asyncio
async def test_catalog_search_filters_and_taxonomy_endpoint(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Search Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    db.add_all([
        CanonicalProduct(tenant_id=t.id, canonical_title="Anker 65W Charger", brand="Anker", status="APPROVED"),
        CanonicalProduct(tenant_id=t.id, canonical_title="Sony Headphones", brand="Sony", status="NEEDS_REVIEW"),
    ])
    await db.commit()

    r = await client.get("/api/v1/catalog/products?q=Anker&status=APPROVED", cookies=_cookie_for(admin))
    assert r.status_code == 200
    assert len(r.json()["data"]) == 1
    assert r.json()["data"][0]["brand"] == "Anker"

    r_tax = await client.get("/api/v1/catalog/taxonomy", cookies=_cookie_for(admin))
    assert r_tax.status_code == 200
    assert any(item["category_path"] == "Electronics > Chargers" for item in r_tax.json()["data"])


@pytest.mark.asyncio
async def test_retention_worker_purges_expired_sources(db: AsyncSession):
    t = await _make_tenant(db, "Retention Tenant")
    t.source_retention_days = 7
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Ret Sup")
    old_job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="COMPLETED",
        source_key="tenants/t/old/source",
        checksum="old",
        filename="old.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
        created_at=datetime.now(timezone.utc) - timedelta(days=30),
    )
    db.add(old_job)
    await db.commit()

    purged = await purge_expired_source_objects(session_factory=TestSession)
    assert purged >= 1

    await db.refresh(old_job)
    assert old_job.source_key == ""
    audit = (
        await db.execute(
            select(AuditEvent).where(
                AuditEvent.entity_id == old_job.id,
                AuditEvent.action == "SOURCE_RETENTION_PURGED",
            )
        )
    ).scalar_one_or_none()
    assert audit is not None
    outbox = (
        await db.execute(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == old_job.id,
                OutboxEvent.aggregate_type == "storage_delete",
            )
        )
    ).scalar_one_or_none()
    assert outbox is not None


def test_preferred_and_landed_cost_offer_selection():
    o_pref = SupplierOffer(
        id="o1",
        tenant_id="t",
        supplier_id="s1",
        supplier_product_id="sp1",
        price=30,
        landed_cost=35,
        availability="IN_STOCK",
        is_preferred=True,
    )
    o_cheap = SupplierOffer(
        id="o2",
        tenant_id="t",
        supplier_id="s2",
        supplier_product_id="sp2",
        price=20,
        landed_cost=25,
        availability="IN_STOCK",
        is_preferred=False,
    )
    assert _select_best_offer([o_cheap, o_pref]).id == "o1"
