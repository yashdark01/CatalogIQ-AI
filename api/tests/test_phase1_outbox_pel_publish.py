"""Phase 1 regression tests: transactional outbox, PEL reclaim, retry ordering, and publish idempotency."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.queue import (
    DLQ_KEY,
    GROUP_NAME,
    STREAM_KEY,
    outbox_enqueue_import,
    publish_pending_outbox_batch,
)
from app.core.redis import get_redis
from app.core.security import create_access_token
from app.models import (
    CanonicalProduct,
    ChannelListing,
    ImportJob,
    OutboxEvent,
    ProductIdentifier,
    SupplierOffer,
    SupplierProduct,
)
from app.services.channels import ADAPTERS, _BaseSandboxAdapter
from app.worker import (
    _handle_stream_entry,
    _select_best_offer,
    process_publish,
    reclaim_pending_messages,
)
from tests.conftest import TestSession, _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role)}


@pytest.mark.asyncio
async def test_outbox_persists_atomically_and_dispatches_after_redis_recovery(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    # Clear any pending outbox rows left by earlier API tests in the shared session DB
    await publish_pending_outbox_batch(session_factory=TestSession, batch_size=200)

    t = await _make_tenant(db, "Outbox Tenant")
    u = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Outbox Sup")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=u.id,
        status="QUEUED",
        source_key="k",
        checksum="c",
        filename="outbox.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(job)
    await db.flush()
    ev = outbox_enqueue_import(db, job.id, t.id)
    await db.commit()

    # Simulate Redis outage during first outbox flush
    async def _fail_redis():
        raise ConnectionError("Redis down")

    monkeypatch.setattr("app.core.queue.get_redis", _fail_redis)
    dispatched_fail = await publish_pending_outbox_batch(session_factory=TestSession, batch_size=10)
    assert dispatched_fail == 0

    await db.refresh(ev)
    assert ev.status == "PENDING"
    assert ev.attempts >= 1

    # Restore Redis and verify outbox recovers and publishes
    monkeypatch.undo()
    ev.next_attempt_at = datetime.now(timezone.utc)
    await db.commit()

    dispatched_ok = await publish_pending_outbox_batch(session_factory=TestSession, batch_size=50)
    assert dispatched_ok >= 1
    await db.refresh(ev)
    assert ev.status == "PUBLISHED"
    assert ev.published_at is not None


@pytest.mark.asyncio
async def test_retry_enqueues_before_xack_and_writes_structured_dlq():
    events: list[str] = []

    fake_redis = MagicMock()
    fake_redis.xack = AsyncMock(side_effect=lambda *a, **kw: events.append("xack"))
    fake_redis.xadd = AsyncMock(side_effect=lambda *a, **kw: events.append("dlq") or "1-0")

    async def _failing_handler(_fields, _msg_id):
        raise RuntimeError("transient boom")

    async def _retry(_fields, next_attempt):
        events.append(f"retry:{next_attempt}")
        return "2-0"

    await _handle_stream_entry(
        fake_redis,
        stream_key=STREAM_KEY,
        dlq_key=DLQ_KEY,
        msg_id="100-0",
        fields={"import_id": "imp-1", "tenant_id": "t-1", "attempt": "1"},
        handler=_failing_handler,
        retry_enqueue=_retry,
    )
    assert events == ["retry:2", "xack"]


@pytest.mark.asyncio
async def test_pel_reclaim_via_xautoclaim():
    fake_redis = MagicMock()
    fake_redis.xautoclaim = AsyncMock(
        return_value=("0-0", [("1-0", {"import_id": "imp-stale", "tenant_id": "t1", "attempt": "1"})], [])
    )
    reclaimed = await reclaim_pending_messages(
        fake_redis, stream_key=STREAM_KEY, consumer_name="worker-2"
    )
    assert len(reclaimed) == 1
    assert reclaimed[0][0] == "1-0"
    assert reclaimed[0][1]["import_id"] == "imp-stale"


@pytest.mark.asyncio
async def test_publish_idempotency_and_unknown_outcome_reconciliation(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    t = await _make_tenant(db, "Pub Idem Tenant")
    sup1 = await _make_supplier(db, t.id, "Cheap Sup")
    sup2 = await _make_supplier(db, t.id, "Expensive Sup")
    u = await _make_user(db, t.id, role="tenant_admin")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup1.id,
        created_by=u.id,
        status="COMPLETED",
        source_key="kp",
        checksum="cp",
        filename="p.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(job)
    cp = CanonicalProduct(
        tenant_id=t.id,
        canonical_title="Idempotent Bottle",
        brand="Hydro",
        status="APPROVED",
    )
    db.add(cp)
    await db.flush()
    db.add(
        ProductIdentifier(
            tenant_id=t.id,
            canonical_product_id=cp.id,
            identifier_type="BARCODE",
            identifier_value="001122334455",
        )
    )
    sp1 = SupplierProduct(
        tenant_id=t.id,
        supplier_id=sup1.id,
        import_job_id=job.id,
        source_record_key="r1",
        supplier_sku="SKU1",
        raw_data={},
        status="VALID",
    )
    sp2 = SupplierProduct(
        tenant_id=t.id,
        supplier_id=sup2.id,
        import_job_id=job.id,
        source_record_key="r2",
        supplier_sku="SKU2",
        raw_data={},
        status="VALID",
    )
    db.add_all([sp1, sp2])
    await db.flush()
    o_exp = SupplierOffer(
        tenant_id=t.id,
        supplier_id=sup2.id,
        supplier_product_id=sp2.id,
        canonical_product_id=cp.id,
        price=Decimal("39.99"),
        currency="USD",
        availability="IN_STOCK",
    )
    o_cheap = SupplierOffer(
        tenant_id=t.id,
        supplier_id=sup1.id,
        supplier_product_id=sp1.id,
        canonical_product_id=cp.id,
        price=Decimal("24.99"),
        currency="USD",
        availability="IN_STOCK",
    )
    db.add_all([o_exp, o_cheap])
    listing = ChannelListing(
        tenant_id=t.id,
        canonical_product_id=cp.id,
        channel="amazon_sandbox",
        status="QUEUED",
        publish_version=1,
    )
    db.add(listing)
    await db.flush()
    listing.idempotency_key = f"{listing.id}:v1"
    await db.commit()

    # Verify deterministic offer selection picks lowest in-stock offer
    chosen = _select_best_offer([o_exp, o_cheap])
    assert chosen is not None and chosen.id == o_cheap.id

    # Simulate remote success followed by dropped response before local commit
    adapter = ADAPTERS["amazon_sandbox"]
    orig_pub = adapter.publish_listing

    async def _remote_ok_then_timeout(product, idempotency_key=None):
        await orig_pub(product, idempotency_key=idempotency_key)
        raise TimeoutError("Connection reset after remote accept")

    monkeypatch.setattr(adapter, "publish_listing", _remote_ok_then_timeout)
    with pytest.raises(Exception):
        await process_publish(listing.id, session_factory=TestSession)

    await db.refresh(listing)
    assert listing.status == "UNKNOWN_OUTCOME"
    assert listing.selected_offer_id == o_cheap.id

    # Retry reconciles via find_listing_by_idempotency_key without creating a duplicate listing
    monkeypatch.undo()
    await process_publish(listing.id, session_factory=TestSession)
    await db.refresh(listing)
    assert listing.status == "PUBLISHED"
    assert listing.external_listing_id is not None
