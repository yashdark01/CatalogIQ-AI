"""Phase 3 regression tests: streaming uploads, parser limits, CSV injection, strict confirm, composite FKs & N+1 elimination."""
from __future__ import annotations

import io
import json
import uuid
import zipfile

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.catalog import _csv_safe_cell
from app.core.config import settings
from app.core.security import create_access_token
from app.models import (
    AuditEvent,
    CanonicalProduct,
    ImportJob,
    OutboxEvent,
    ReviewTask,
    SupplierMembership,
    SupplierOffer,
    SupplierProduct,
)
from app.services.parser import FileParseError, read_stream_batches
from tests.conftest import _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role)}


def test_csv_formula_injection_neutralized():
    assert _csv_safe_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert _csv_safe_cell("  +1+1") == "'  +1+1"
    assert _csv_safe_cell("-2+3") == "'-2+3"
    assert _csv_safe_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert _csv_safe_cell("\t=1") == "'\t=1"
    assert _csv_safe_cell("SKU-100") == "SKU-100"


def test_parser_streams_json_arrays_and_enforces_magic_and_xlsx_limits():
    # Large JSON array streams cleanly in chunks
    items = [{"supplier_sku": f"S-{i}", "title": f"Item {i}"} for i in range(120)]
    buf = io.BytesIO(json.dumps(items).encode("utf-8"))
    batches = list(read_stream_batches(buf, "big.json", batch_size=25))
    assert sum(len(b) for b in batches) == 120
    assert batches[0][0] == (1, {"supplier_sku": "S-0", "title": "Item 0"})

    # Binary ZIP disguised as .csv -> rejected
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("a.txt", "hello")
    with pytest.raises(FileParseError, match="Binary payload"):
        list(read_stream_batches(io.BytesIO(zip_buf.getvalue()), "fake.csv"))

    # Plain CSV disguised as .xlsx -> rejected
    with pytest.raises(FileParseError, match="not a valid XLSX"):
        list(read_stream_batches(io.BytesIO(b"a,b\n1,2\n"), "fake.xlsx"))

    # Encrypted XLSX flag -> rejected (set encryption bit in ZIP central directory)
    enc_buf = io.BytesIO()
    with zipfile.ZipFile(enc_buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("xl/workbook.xml"), b"<workbook/>")
    raw_enc = bytearray(enc_buf.getvalue())
    cd_idx = raw_enc.find(b"PK\x01\x02")
    assert cd_idx != -1
    raw_enc[cd_idx + 8] |= 0x1
    with pytest.raises(FileParseError, match="Encrypted"):
        list(read_stream_batches(io.BytesIO(bytes(raw_enc)), "enc.xlsx"))


@pytest.mark.asyncio
async def test_inspect_enforces_max_upload_bytes_and_strict_confirm(
    client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    t = await _make_tenant(db, "Inspect Strict Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    await db.commit()
    cookies = _cookie_for(admin)

    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 80)
    oversized = b"supplier_code,supplier_sku,title\n" + (b"SUP1,SKU1,A Very Long Product Name\n" * 5)
    r_big = await client.post(
        "/api/v1/catalog/inspect",
        files={"file": ("big.csv", oversized, "text/csv")},
        cookies=cookies,
    )
    assert r_big.status_code == 413

    monkeypatch.undo()
    csv_bytes = (
        b"supplier_code,supplier_name,supplier_sku,title\n"
        b"SUP_NEW_1,New One,S1,Widget 1\n"
        b"SUP_NEW_2,New Two,S2,Widget 2\n"
    )
    r_ok = await client.post(
        "/api/v1/catalog/inspect",
        files={"file": ("multi.csv", csv_bytes, "text/csv")},
        cookies=cookies,
    )
    assert r_ok.status_code == 200
    imp_id = r_ok.json()["data"]["import_id"]

    # Typo in action -> 422
    r_typo = await client.post(
        f"/api/v1/catalog/imports/{imp_id}/confirm",
        json={
            "decisions": [
                {"code": "SUP_NEW_1", "name": "New One", "action": "CREAT"},
                {"code": "SUP_NEW_2", "name": "New Two", "action": "SKIP"},
            ]
        },
        cookies=cookies,
    )
    assert r_typo.status_code == 422

    # Missing decision for SUP_NEW_2 -> 422
    r_partial = await client.post(
        f"/api/v1/catalog/imports/{imp_id}/confirm",
        json={"decisions": [{"code": "SUP_NEW_1", "name": "New One", "action": "CREATE"}]},
        cookies=cookies,
    )
    assert r_partial.status_code == 422

    # Unknown code -> 422
    r_unknown = await client.post(
        f"/api/v1/catalog/imports/{imp_id}/confirm",
        json={
            "decisions": [
                {"code": "SUP_NEW_1", "name": "New One", "action": "CREATE"},
                {"code": "UNKNOWN", "name": "Unknown", "action": "SKIP"},
            ]
        },
        cookies=cookies,
    )
    assert r_unknown.status_code == 422

    # Complete valid confirmation -> 202
    r_valid = await client.post(
        f"/api/v1/catalog/imports/{imp_id}/confirm",
        json={
            "decisions": [
                {"code": "SUP_NEW_1", "name": "New One", "action": "CREATE"},
                {"code": "SUP_NEW_2", "name": "New Two", "action": "SKIP"},
            ]
        },
        cookies=cookies,
    )
    assert r_valid.status_code == 202


@pytest.mark.asyncio
async def test_composite_tenant_fk_rejects_cross_tenant_corruption(db: AsyncSession):
    t1 = await _make_tenant(db, "FK Tenant 1")
    t2 = await _make_tenant(db, "FK Tenant 2")
    u1 = await _make_user(db, t1.id, role="supplier_operator")
    sup2 = await _make_supplier(db, t2.id, "T2 Sup")
    await db.commit()

    # Linking user from t1 with supplier from t2 under tenant t1 must fail at DB FK level
    db.add(SupplierMembership(tenant_id=t1.id, user_id=u1.id, supplier_id=sup2.id))
    with pytest.raises(IntegrityError):
        await db.commit()
    await db.rollback()


@pytest.mark.asyncio
async def test_delete_import_enqueues_s3_cleanup_and_writes_audit(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Del Audit Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Del Sup")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="COMPLETED",
        source_key=f"tenants/{t.id}/suppliers/{sup.id}/imports/del/source",
        checksum="abc",
        filename="del.csv",
        content_type="text/csv",
        byte_size=12,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(job)
    await db.commit()

    res = await client.delete(f"/api/v1/catalog/imports/{job.id}", cookies=_cookie_for(admin))
    assert res.status_code == 200

    audit = (
        await db.execute(
            select(AuditEvent).where(
                AuditEvent.tenant_id == t.id,
                AuditEvent.entity_id == job.id,
                AuditEvent.action == "IMPORT_DELETED",
            )
        )
    ).scalar_one_or_none()
    assert audit is not None

    outbox = (
        await db.execute(
            select(OutboxEvent).where(
                OutboxEvent.tenant_id == t.id,
                OutboxEvent.aggregate_id == job.id,
                OutboxEvent.aggregate_type == "storage_delete",
            )
        )
    ).scalar_one_or_none()
    assert outbox is not None


@pytest.mark.asyncio
async def test_list_products_and_reviews_constant_query_count(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Scale Query Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Scale Sup")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=admin.id,
        status="COMPLETED",
        source_key="ks",
        checksum="cs",
        filename="s.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(job)
    await db.flush()

    for i in range(15):
        cp = CanonicalProduct(tenant_id=t.id, canonical_title=f"Scale Prod {i}", status="NEEDS_REVIEW")
        db.add(cp)
        await db.flush()
        sp = SupplierProduct(
            tenant_id=t.id,
            supplier_id=sup.id,
            import_job_id=job.id,
            source_record_key=f"r:{i}",
            supplier_sku=f"SKU-{i}",
            raw_data={},
            normalized_data={},
            status="REVIEW",
        )
        db.add(sp)
        await db.flush()
        db.add(
            SupplierOffer(
                tenant_id=t.id,
                supplier_id=sup.id,
                supplier_product_id=sp.id,
                canonical_product_id=cp.id,
                price=10 + i,
                currency="USD",
            )
        )
        db.add(ReviewTask(tenant_id=t.id, supplier_product_id=sp.id, canonical_product_id=cp.id, reason="check"))
    await db.commit()

    sql_count = 0

    def _count_queries(_conn, _cursor, _stmt, _params, _ctx, _many):
        nonlocal sql_count
        sql_count += 1

    sync_engine = db.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", _count_queries)
    try:
        sql_count = 0
        r_p = await client.get("/api/v1/catalog/products?limit=15", cookies=_cookie_for(admin))
        assert r_p.status_code == 200
        assert len(r_p.json()["data"]) == 15
        assert sql_count <= 5  # auth + 1 products query + 1 batched offers query

        sql_count = 0
        r_r = await client.get("/api/v1/catalog/reviews?limit=15", cookies=_cookie_for(admin))
        assert r_r.status_code == 200
        assert len(r_r.json()["data"]) == 15
        assert sql_count <= 8  # auth + 1 tasks + 4 batched queries (no 4*15 N+1!)
    finally:
        event.remove(sync_engine, "before_cursor_execute", _count_queries)
