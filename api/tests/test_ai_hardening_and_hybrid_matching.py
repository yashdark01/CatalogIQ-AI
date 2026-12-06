"""Regression tests for AI pipeline hardening, hybrid matching, and observability."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient

from app.ai.embeddings import cosine_similarity, embed_product_text
from app.ai.graph import EnrichmentOutput, EvidenceField, run_enrichment
from app.core.config import settings
from app.services.matching import score_candidate


@pytest.mark.asyncio
async def test_include_raw_captures_token_usage():
    """P0-1: with_structured_output(include_raw=True) captures prompt & completion tokens."""
    parsed = EnrichmentOutput(
        brand=EvidenceField(value="Acme", source="title", confidence=0.95),
        warnings=[],
    )
    raw_msg = MagicMock()
    raw_msg.usage_metadata = {"input_tokens": 120, "output_tokens": 35, "total_tokens": 155}

    structured = MagicMock()
    structured.ainvoke = AsyncMock(return_value={"raw": raw_msg, "parsed": parsed})
    llm = MagicMock()
    llm.with_structured_output.return_value = structured

    res = await run_enrichment(
        raw_data={"title": "Acme Bottle"},
        normalized_data={"title": "Acme Bottle", "attributes": {}},
        llm=llm,
    )
    assert res["llm_error"] is False
    assert res["token_usage"]["prompt_tokens"] == 120
    assert res["token_usage"]["completion_tokens"] == 35
    assert res["token_usage"]["total_tokens"] == 155


@pytest.mark.asyncio
async def test_transient_llm_error_sets_llm_error_flag():
    """P0-2: Exhausted LLM retries mark llm_error=True so enrichment_runs cache is not poisoned."""
    structured = MagicMock()
    structured.ainvoke = AsyncMock(side_effect=RuntimeError("429 rate limit"))
    llm = MagicMock()
    llm.with_structured_output.return_value = structured

    res = await run_enrichment(
        raw_data={"title": "Acme Bottle"},
        normalized_data={"title": "Acme Bottle", "attributes": {}},
        llm=llm,
    )
    assert res["llm_error"] is True
    assert res["route_decision"] == "NEEDS_REVIEW"
    assert res["token_usage"]["total_tokens"] == 0


@pytest.mark.asyncio
async def test_attributes_source_does_not_bypass_provenance():
    """P1-2: Claiming source='attributes' cannot ground a value that only exists in title."""
    parsed = EnrichmentOutput(
        brand=EvidenceField(value="Acme", source="attributes", confidence=0.95),
        warnings=[],
    )
    structured = MagicMock()
    structured.ainvoke = AsyncMock(return_value=parsed)
    llm = MagicMock()
    llm.with_structured_output.return_value = structured

    res = await run_enrichment(
        raw_data={"title": "Acme Bottle"},
        normalized_data={"title": "Acme Bottle", "attributes": {"color": "Blue"}},
        llm=llm,
    )
    assert res["has_unsupported_ai_claim"] is True
    assert res["validated_output"]["brand"] is None


@pytest.mark.asyncio
async def test_hybrid_embeddings_and_scorer():
    """Phase 3: Embeddings + hybrid vector/lexical scorer produce higher similarity for matching items."""
    v_a = await embed_product_text("HydraPeak Insulated Water Bottle 750ml", brand="HydraPeak")
    v_b = await embed_product_text("HydraPeak Insulated Water Bottle 750ml", brand="HydraPeak")
    v_c = await embed_product_text("Sony Wireless Over-Ear Headphones", brand="Sony")

    assert len(v_a) == 384
    assert cosine_similarity(v_a, v_b) > 0.99
    assert cosine_similarity(v_a, v_c) < cosine_similarity(v_a, v_b)

    high = score_candidate(
        {"identifier": 0.0, "brand": 1.0, "model": 1.0, "title": 0.8, "vector": 0.9, "attributes": 0.5}
    )
    low = score_candidate(
        {"identifier": 0.0, "brand": 0.0, "model": 0.0, "title": 0.2, "vector": 0.3, "attributes": 0.0}
    )
    assert high >= 0.85
    assert low < 0.30


@pytest.mark.asyncio
async def test_prometheus_metrics_endpoint_and_prod_error_redaction(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    """Phase 4: /metrics/prometheus requires auth, returns Prometheus text, and production 500s redact details."""
    unauth = await client.get("/metrics/prometheus")
    assert unauth.status_code == 401

    monkeypatch.setattr(settings, "INTERNAL_METRICS_TOKEN", "internal-prom-token-12345")
    res = await client.get(
        "/metrics/prometheus",
        headers={"Authorization": "Bearer internal-prom-token-12345"},
    )
    assert res.status_code == 200
    assert "text/plain" in res.headers["content-type"]

    monkeypatch.setattr(settings, "ENV", "production")
    from app.main import generic_exception_handler
    from starlette.requests import Request

    req = Request({"type": "http", "headers": []})
    err_resp = await generic_exception_handler(req, RuntimeError("secret postgres dsn"))
    assert err_resp.status_code == 500
    assert b"secret postgres dsn" not in err_resp.body
    assert b"Internal server error" in err_resp.body
