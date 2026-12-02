"""Integration test for end-to-end enrichment, canonical creation, and review decision."""
from __future__ import annotations

import io
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.graph import EnrichmentOutput, EvidenceField
from app.services.enrichment_service import enrich_import_job
from app.worker import process_import
from tests.conftest import TestSession, _login, _make_supplier, _make_tenant, _make_user
from tests.test_graph import _FakeChatModel


@pytest.mark.asyncio
async def test_enrich_import_creates_products_offers_and_reviews(
    client: AsyncClient, db: AsyncSession
):
    tenant = await _make_tenant(db, "Enrich Tenant")
    user = await _make_user(db, tenant.id, email="enrich@test.com", role="catalogue_manager")
    supplier = await _make_supplier(db, tenant.id, "Enrich Supplier")
    await db.commit()

    cookies = await _login(client, "enrich@test.com")
    csv_body = (
        "supplier_sku,title,brand,price,currency,barcode,description\n"
        "E-1,Acme Smart Toaster,Acme,49.99,USD,111222333444,2-slice stainless toaster\n"
        "E-2,Generic Cable,,5.99,USD,,USB-C cable\n"
    ).encode("utf-8")

    up_res = await client.post(
        "/api/v1/catalog/imports",
        cookies=cookies,
        headers={"Idempotency-Key": str(uuid.uuid4())},
        data={"supplier_id": supplier.id},
        files={"file": ("enrich.csv", io.BytesIO(csv_body), "text/csv")},
    )
    assert up_res.status_code == 202
    job_id = up_res.json()["data"]["id"]

    await process_import(job_id, session_factory=TestSession)

    fake_llm = _FakeChatModel(
        output=EnrichmentOutput(
            brand=EvidenceField(value="Acme", source="title", confidence=0.95),
            model_number=EvidenceField(value="ST-200", source="title", confidence=0.9),
            category_path=EvidenceField(value="Kitchen > Toasters", source="title", confidence=0.9),
            extracted_attributes={},
            warnings=[],
        )
    )
    stats = await enrich_import_job(
        import_id=job_id,
        provider="groq",
        model="llama-3.3-70b-versatile",
        session_factory=TestSession,
        llm=fake_llm,
    )
    assert stats["enriched"] == 2
    assert stats["created"] == 2
    assert stats["review_tasks"] >= 1

    # Check canonical products endpoint
    prod_res = await client.get("/api/v1/catalog/products", cookies=cookies)
    assert prod_res.status_code == 200
    assert len(prod_res.json()["data"]) >= 2

    # Check review queue & approve one
    rev_res = await client.get("/api/v1/catalog/reviews?status=PENDING", cookies=cookies)
    assert rev_res.status_code == 200
    reviews = rev_res.json()["data"]
    assert len(reviews) >= 1

    dec_res = await client.post(
        f"/api/v1/catalog/reviews/{reviews[0]['id']}/decide",
        cookies=cookies,
        json={"decision": "APPROVED", "note": "Looks good"},
    )
    assert dec_res.status_code == 200
    assert dec_res.json()["data"]["status"] == "APPROVED"
