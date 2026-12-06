"""Phase 2 tests: renewable leases, DB-backed idempotency, stale recovery, and concurrent imports."""
from __future__ import annotations

import asyncio
import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.redis import get_redis
from app.core.security import create_access_token
from app.core.storage import put_object
from app.main import app
from app.models import ImportJob
from app.worker import LeaseBusyError, _renew_lease_loop, process_import, recover_stale_jobs
from tests.conftest import TestSession, _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role)}


async def test_concurrent_import_requests_share_idempotency(db: AsyncSession):
    t = await _make_tenant(db, "Concurrent Imp Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Concurrent Sup")
    await db.commit()

    async def _override_get_db():
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        idem_key = f"concurrent-{uuid.uuid4().hex[:8]}"
        csv_bytes = b"supplier_sku,title,brand,price,currency\nCON-1,Concurrent Mouse,Logitech,29.99,USD\n"
        cookies = _cookie_for(admin)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            async def _send():
                return await ac.post(
                    "/api/v1/catalog/imports",
                    data={"supplier_id": sup.id},
                    files={"file": ("concurrent.csv", csv_bytes, "text/csv")},
                    headers={"Idempotency-Key": idem_key},
                    cookies=cookies,
                )

            r1, r2 = await asyncio.gather(_send(), _send())
        assert r1.status_code == 202
        assert r2.status_code == 202
        assert r1.json()["data"]["id"] == r2.json()["data"]["id"]
    finally:
        app.dependency_overrides.clear()


async def test_lease_renewal_and_stale_job_recovery(db: AsyncSession):
    t = await _make_tenant(db, "Lease Recovery Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Lease Sup")

    # 1. Stale PROCESSING job with no Redis lock -> recovered to QUEUED
    stale_job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="PROCESSING",
        source_key="stale/k",
        checksum="stale_cs",
        filename="stale.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(stale_job)
    await db.commit()

    redis = await get_redis()
    await redis.delete(f"lock:import:{stale_job.id}")
    recovered = await recover_stale_jobs(session_factory=TestSession)
    assert recovered >= 1

    await db.refresh(stale_job)
    assert stale_job.status == "QUEUED"

    # 2. Lease renewal loop extends TTL when token matches
    lease_key = f"lock:import:test-renew-{uuid.uuid4().hex[:6]}"
    token = str(uuid.uuid4())
    await redis.set(lease_key, token, nx=True, ex=5)
    task = asyncio.create_task(_renew_lease_loop(redis, lease_key, token, interval=0.05))
    await asyncio.sleep(0.12)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    ttl = await redis.ttl(lease_key)
    assert ttl > 10
    await redis.delete(lease_key)

    # 3. Concurrent process_import calls: only one executes, second raises LeaseBusyError so stream consumer defers
    csv_bytes = b"supplier_sku,title,brand,price,currency\nLCK-1,Locked Keyboard,Keychron,99.00,USD\n"
    s3_key = f"tenants/{t.id}/suppliers/{sup.id}/imports/locktest/source"
    await put_object(s3_key, csv_bytes, "text/csv")
    locked_job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="QUEUED",
        source_key=s3_key,
        checksum="lock_cs",
        filename="lock.csv",
        content_type="text/csv",
        byte_size=len(csv_bytes),
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(locked_job)
    await db.commit()

    results = await asyncio.gather(
        process_import(locked_job.id, session_factory=TestSession),
        process_import(locked_job.id, session_factory=TestSession),
        return_exceptions=True,
    )
    busy_errors = [r for r in results if isinstance(r, LeaseBusyError)]
    unexpected_errors = [r for r in results if isinstance(r, Exception) and not isinstance(r, LeaseBusyError)]
    assert unexpected_errors == []
    assert len(busy_errors) == 1
    await db.refresh(locked_job)
    assert locked_job.status == "COMPLETED"
    assert locked_job.processed_rows == 1
