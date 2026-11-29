"""Unit & DB tests for product matching, deduplication, and variant protection."""
from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CanonicalProduct, ProductIdentifier
from app.services.matching import match_supplier_product
from tests.conftest import _make_tenant


@pytest.mark.asyncio
async def test_exact_barcode_match_auto_matches(db: AsyncSession):
    tenant = await _make_tenant(db, "Match Tenant")
    canon = CanonicalProduct(
        tenant_id=tenant.id,
        canonical_title="Acme Kettle Black",
        brand="Acme",
        model="K100",
        attributes={"colour": "Black"},
        quality_score=90,
        status="APPROVED",
    )
    db.add(canon)
    await db.flush()
    db.add(
        ProductIdentifier(
            tenant_id=tenant.id,
            canonical_product_id=canon.id,
            identifier_type="BARCODE",
            identifier_value="999000111222",
        )
    )
    await db.commit()

    cand_id, score, decision, _ = await match_supplier_product(
        db=db,
        tenant_id=tenant.id,
        title="Acme Kettle Black 1.7L",
        brand="Acme",
        model_number="K100",
        barcode="999000111222",
        attributes={"colour": "Black"},
    )
    assert decision == "AUTO_MATCH"
    assert cand_id == canon.id
    assert score == 1.0


@pytest.mark.asyncio
async def test_variant_conflict_prevents_auto_merge(db: AsyncSession):
    tenant = await _make_tenant(db, "Variant Tenant")
    canon = CanonicalProduct(
        tenant_id=tenant.id,
        canonical_title="Acme T-Shirt",
        brand="Acme",
        model="TS-1",
        attributes={"size": "Large", "colour": "Red"},
        quality_score=85,
        status="APPROVED",
    )
    db.add(canon)
    await db.commit()

    cand_id, score, decision, evidence = await match_supplier_product(
        db=db,
        tenant_id=tenant.id,
        title="Acme T-Shirt",
        brand="Acme",
        model_number="TS-1",
        barcode=None,
        attributes={"size": "Small", "colour": "Blue"},
    )
    assert decision != "AUTO_MATCH"
    assert decision == "REVIEW"
    assert any("Variant" in e for e in evidence)
