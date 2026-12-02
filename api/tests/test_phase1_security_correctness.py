"""Phase 1 regression tests: fuzzy matching thresholds, AI evidence grounding, and supplier-level authorization."""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.graph import EnrichmentOutput, EvidenceField, run_enrichment
from app.core.config import settings
from app.core.security import create_access_token
from app.models import CanonicalProduct, ImportJob, SupplierMembership, SupplierProduct
from app.services.matching import match_supplier_product
from tests.conftest import _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role)}


# ── 1. Fuzzy Matching Threshold Regression Tests ──────────────────────────────


async def test_fuzzy_match_without_barcode_or_model_flags_review(db: AsyncSession):
    t = await _make_tenant(db, "Fuzzy Match Tenant")
    cp = CanonicalProduct(
        tenant_id=t.id,
        canonical_title="Logitech MX Master 3S Wireless Mouse",
        brand="Logitech",
        model=None,
        attributes={"dpi": "8000", "color": "Graphite"},
        status="READY_FOR_APPROVAL",
    )
    db.add(cp)
    await db.commit()

    cand_id, score, decision, evidence = await match_supplier_product(
        db=db,
        tenant_id=t.id,
        title="Logitech MX Master 3S Wireless Mouse Ergonomic",
        brand="Logitech",
        model_number=None,
        barcode=None,
        attributes={"dpi": "8000", "color": "Graphite"},
    )
    assert cand_id == cp.id
    assert decision == "REVIEW"
    assert score >= 0.60


async def test_fuzzy_match_unrelated_product_is_new_product(db: AsyncSession):
    t = await _make_tenant(db, "Fuzzy Unrelated Tenant")
    cp = CanonicalProduct(
        tenant_id=t.id,
        canonical_title="Logitech MX Master 3S Wireless Mouse",
        brand="Logitech",
        model="MX3S",
        attributes={"color": "Graphite"},
        status="READY_FOR_APPROVAL",
    )
    db.add(cp)
    await db.commit()

    cand_id, score, decision, _ = await match_supplier_product(
        db=db,
        tenant_id=t.id,
        title="Stainless Steel Insulated Water Bottle 1L",
        brand="HydroFlask",
        model_number="HF-1L",
        barcode=None,
        attributes={"capacity": "1L"},
    )
    assert cand_id is None
    assert decision == "NEW_PRODUCT"
    assert score < 0.60


# ── 2. AI Evidence Value Grounding Regression Tests ───────────────────────────


async def test_ai_evidence_drops_fabricated_value_even_with_valid_source_key():
    fake_output = EnrichmentOutput(
        brand=EvidenceField(value="Anker", source="brand", confidence=0.95),
        model_number=EvidenceField(value="A2667", source="description", confidence=0.9),
        category_path=EvidenceField(value="Electronics > Chargers", source="title", confidence=0.9),
        extracted_attributes={
            "wattage": EvidenceField(value="65W", source="description", confidence=0.95),
            "bluetooth": EvidenceField(value="Bluetooth 5.3", source="description", confidence=0.9),
        },
        warnings=[],
    )
    mock_structured = MagicMock()
    mock_structured.ainvoke = AsyncMock(return_value=fake_output)
    mock_llm = MagicMock()
    mock_llm.with_structured_output.return_value = mock_structured

    res = await run_enrichment(
        normalized_data={
            "title": "Anker 735 Nano II Charger",
            "brand": "Anker",
            "description": "Compact 65W GaN fast charger model A2667",
        },
        raw_data={},
        llm=mock_llm,
    )
    validated = res["validated_output"]
    assert validated["brand"]["value"] == "Anker"
    assert validated["extracted_attributes"]["wattage"]["value"] == "65W"
    assert "bluetooth" not in validated["extracted_attributes"]
    assert res["has_unsupported_ai_claim"] is True
    assert res["route_decision"] == "NEEDS_REVIEW"
    assert any("ungrounded claim" in w.lower() for w in validated["warnings"])


# ── 3. Supplier-Level Authorization Regression Tests ──────────────────────────


async def test_supplier_operator_scoped_to_assigned_suppliers(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Sup Auth Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    op = await _make_user(db, t.id, role="supplier_operator")
    sup_a = await _make_supplier(db, t.id, "Assigned Supplier A")
    sup_b = await _make_supplier(db, t.id, "Unassigned Supplier B")

    db.add(SupplierMembership(tenant_id=t.id, user_id=op.id, supplier_id=sup_a.id))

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

    db.add_all([
        SupplierProduct(
            tenant_id=t.id,
            supplier_id=sup_a.id,
            import_job_id=job_a.id,
            source_record_key="1",
            supplier_sku="SKU-A",
            raw_data={"title": "Item A"},
            normalized_data={"title": "Item A"},
            status="VALID",
        ),
        SupplierProduct(
            tenant_id=t.id,
            supplier_id=sup_b.id,
            import_job_id=job_b.id,
            source_record_key="1",
            supplier_sku="SKU-B",
            raw_data={"title": "Item B"},
            normalized_data={"title": "Item B"},
            status="VALID",
        ),
    ])
    await db.commit()

    cookies = _cookie_for(op)

    # List endpoints only return Supplier A
    sups = (await client.get("/api/v1/catalog/suppliers", cookies=cookies)).json()["data"]
    assert [s["id"] for s in sups] == [sup_a.id]

    imps = (await client.get("/api/v1/catalog/imports", cookies=cookies)).json()["data"]
    assert [j["id"] for j in imps] == [job_a.id]

    cat_items = (await client.get("/api/v1/catalog/catalog-items", cookies=cookies)).json()["data"]
    assert [i["supplier_sku"] for i in cat_items] == ["SKU-A"]

    # Direct access to Supplier B's import/rows/events/catalog-items -> 403
    assert (await client.get(f"/api/v1/catalog/imports/{job_b.id}", cookies=cookies)).status_code == 403
    assert (await client.get(f"/api/v1/catalog/imports/{job_b.id}/rows", cookies=cookies)).status_code == 403
    assert (await client.get(f"/api/v1/catalog/imports/{job_b.id}/events", cookies=cookies)).status_code == 403
    assert (
        await client.get(f"/api/v1/catalog/catalog-items?supplier_id={sup_b.id}", cookies=cookies)
    ).status_code == 403

    # Direct access to Supplier A's import/rows -> 200
    assert (await client.get(f"/api/v1/catalog/imports/{job_a.id}", cookies=cookies)).status_code == 200
    assert (await client.get(f"/api/v1/catalog/imports/{job_a.id}/rows", cookies=cookies)).status_code == 200
