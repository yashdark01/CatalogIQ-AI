"""Phase 2 regression tests: AI cache versioning, truncation alignment, grounding precision, and unit-normalized matching."""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.embeddings import embed_product_text_with_meta
from app.ai.graph import (
    MAX_EVIDENCE_CHARS,
    PROMPT_VERSION,
    SCHEMA_VERSION,
    EnrichmentOutput,
    EvidenceField,
    run_enrichment,
)
from app.core.config import settings
from app.models import EnrichmentRun, ImportJob, SupplierProduct
from app.services.enrichment_service import _input_hash, enrich_import_job
from app.services.matching import (
    _attribute_similarity,
    _has_variant_conflict,
    normalize_attribute_value,
    score_candidate,
)
from tests.conftest import TestSession, _make_supplier, _make_tenant, _make_user
from tests.test_graph import _FakeChatModel


@pytest.mark.asyncio
async def test_truncated_evidence_beyond_budget_cannot_pass_validation():
    long_prefix = "x " * (MAX_EVIDENCE_CHARS // 2 + 200)
    fake_llm = _FakeChatModel(
        output=EnrichmentOutput(
            brand=EvidenceField(value="SecretHiddenBrand", source="description", confidence=0.95),
            warnings=[],
        )
    )
    res = await run_enrichment(
        raw_data={"title": "Widget", "extra": "SecretHiddenBrand"},
        normalized_data={
            "title": "Widget",
            "description": f"{long_prefix} SecretHiddenBrand",
            "attributes": {},
        },
        llm=fake_llm,
    )
    assert res["has_unsupported_ai_claim"] is True
    assert res["validated_output"]["brand"] is None


@pytest.mark.asyncio
async def test_scattered_tokens_and_misleading_category_overlap_are_rejected():
    # Scattered tokens: "bluetooth" and "5" and "3" appear separately in description, NOT "Bluetooth 5.3"
    # Misleading category: "wireless" appears in title, NOT "router"
    fake_llm = _FakeChatModel(
        output=EnrichmentOutput(
            brand=EvidenceField(value="Logitech", source="title", confidence=0.98),
            category_path=EvidenceField(
                value="Electronics > Networking > Routers",
                source="title",
                confidence=0.88,
            ),
            extracted_attributes={
                "bluetooth": EvidenceField(value="Bluetooth 5.3", source="description", confidence=0.9),
            },
            warnings=[],
        )
    )
    res = await run_enrichment(
        raw_data={},
        normalized_data={
            "title": "Logitech Wireless Mouse",
            "brand": "Logitech",
            "description": "Features bluetooth connectivity, 5 programmable buttons, 3 year warranty.",
            "attributes": {},
        },
        llm=fake_llm,
    )
    assert res["has_unsupported_ai_claim"] is True
    assert res["validated_output"]["category_path"] is None
    assert "bluetooth" not in res["validated_output"]["extracted_attributes"]
    assert res["route_decision"] == "NEEDS_REVIEW"


@pytest.mark.asyncio
async def test_enrichment_cache_respects_prompt_and_schema_versions(db: AsyncSession):
    t = await _make_tenant(db, "Cache Ver Tenant")
    u = await _make_user(db, t.id, role="tenant_admin")
    sup = await _make_supplier(db, t.id, "Cache Ver Sup")
    job = ImportJob(
        tenant_id=t.id,
        supplier_id=sup.id,
        created_by=u.id,
        status="COMPLETED",
        source_key="kc",
        checksum="cc",
        filename="cv.csv",
        content_type="text/csv",
        byte_size=10,
        idempotency_key=str(uuid.uuid4()),
    )
    db.add(job)
    await db.flush()

    raw = {"title": "Anker 735 Charger"}
    norm = {"title": "Anker 735 Charger", "brand": "Anker", "attributes": {}}
    sp = SupplierProduct(
        tenant_id=t.id,
        supplier_id=sup.id,
        import_job_id=job.id,
        source_record_key="row:1",
        supplier_sku="ANK-1",
        raw_data=raw,
        normalized_data=norm,
        status="VALID",
    )
    db.add(sp)
    await db.flush()

    # Insert stale EnrichmentRun with older prompt_version="1.0"
    stale_run = EnrichmentRun(
        tenant_id=t.id,
        supplier_product_id=sp.id,
        model_name=f"{settings.AI_DEFAULT_PROVIDER}/{settings.AI_DEFAULT_MODEL}",
        prompt_version="0.9",
        schema_version="0.9",
        input_hash=_input_hash(raw, norm),
        output={"validated_output": {"brand": {"value": "StaleCached", "source": "title"}}, "quality_score": 50},
        status="COMPLETED",
    )
    db.add(stale_run)
    await db.commit()

    fake_llm = _FakeChatModel(
        output=EnrichmentOutput(
            brand=EvidenceField(value="Anker", source="title", confidence=0.98),
            warnings=[],
        )
    )
    await enrich_import_job(job.id, session_factory=TestSession, llm=fake_llm)

    runs = list(
        (
            await db.execute(
                select(EnrichmentRun)
                .where(EnrichmentRun.supplier_product_id == sp.id)
                .order_by(EnrichmentRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    assert len(runs) == 2
    assert runs[0].prompt_version == PROMPT_VERSION
    assert runs[0].schema_version == SCHEMA_VERSION
    assert runs[0].output["validated_output"]["brand"]["value"] == "Anker"


@pytest.mark.asyncio
async def test_production_embedding_never_falls_back_to_hash_space(monkeypatch: pytest.MonkeyPatch):
    import app.ai.embeddings as emb_mod

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(emb_mod, "_embedder", None)
    monkeypatch.setattr(emb_mod, "_embedder_failed", True)

    vec, tag = await embed_product_text_with_meta("Anker 65W Charger", brand="Anker")
    assert vec is None
    assert tag == "unavailable"


def test_unit_normalization_and_attribute_value_scoring():
    assert normalize_attribute_value("1 kg") == normalize_attribute_value("1000 g")
    assert normalize_attribute_value("750 ml") == normalize_attribute_value("0.75 L")
    assert normalize_attribute_value("220 volts") == normalize_attribute_value("220 V")

    # Equivalent units must NOT trigger a variant conflict
    assert not _has_variant_conflict({"capacity": "750 ml"}, {"capacity": "0.75 L"})
    # Different values MUST trigger a variant conflict
    assert _has_variant_conflict({"capacity": "750 ml"}, {"capacity": "1 L"})

    # Identical keys with different values must score 0.0 (not 1.0!)
    assert _attribute_similarity({"color": "Black", "size": "Large"}, {"color": "White", "size": "Small"}) == 0.0
    # Equivalent unit values match
    assert _attribute_similarity({"weight": "1 kg", "color": "Black"}, {"weight": "1000 g", "color": "Black"}) == 1.0

    # Degraded lexical-only scoring remains bounded in [0, 1]
    assert score_candidate({"brand": 1.0, "model": 1.0, "title": 0.9, "attributes": 0.5}, degraded_lexical_only=True) > 0.85
