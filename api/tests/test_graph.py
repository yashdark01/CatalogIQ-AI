"""Unit tests for the LangGraph enrichment & quality-scoring pipeline (no network)."""
from __future__ import annotations

from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.ai.graph import EnrichmentOutput, EvidenceField, run_enrichment


class _FakeStructuredRunnable:
    def __init__(self, output: EnrichmentOutput):
        self._output = output

    async def ainvoke(self, _messages, **_kwargs) -> EnrichmentOutput:
        return self._output


class _FakeChatModel(BaseChatModel):
    output: EnrichmentOutput

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

    def with_structured_output(self, schema: Any, **kwargs):
        return _FakeStructuredRunnable(self.output)


@pytest.mark.asyncio
async def test_graph_enrichment_grounded_and_high_quality():
    fake_llm = _FakeChatModel(
        output=EnrichmentOutput(
            brand=EvidenceField(value="Acme", source="title", confidence=0.95),
            model_number=EvidenceField(value="AC-900", source="title", confidence=0.92),
            category_path=EvidenceField(value="Electronics > Kitchen > Kettles", source="title", confidence=0.9),
            extracted_attributes={
                "colour": EvidenceField(value="Black", source="description", confidence=0.9)
            },
            warnings=[],
        )
    )
    res = await run_enrichment(
        raw_data={"title": "Acme AC-900 Kettle", "description": "Black steel"},
        normalized_data={
            "supplier_sku": "SKU-1",
            "title": "Acme AC-900 Kettle",
            "brand": "Acme",
            "barcode": "1234567890123",
            "description": "Black steel",
            "attributes": {},
        },
        llm=fake_llm,
    )
    assert res["has_unsupported_ai_claim"] is False
    assert res["quality_score"] == 100
    assert res["route_decision"] == "READY_FOR_APPROVAL"


@pytest.mark.asyncio
async def test_graph_strips_unsupported_ai_claim():
    fake_llm = _FakeChatModel(
        output=EnrichmentOutput(
            brand=EvidenceField(value="HallucinatedBrand", source="invented_source", confidence=0.99),
            category_path=EvidenceField(value="Home", source="invented_source", confidence=0.8),
        )
    )
    res = await run_enrichment(
        raw_data={"title": "Plain Mug"},
        normalized_data={"supplier_sku": "M1", "title": "Plain Mug", "attributes": {}},
        llm=fake_llm,
    )
    assert res["has_unsupported_ai_claim"] is True
    assert res["validated_output"]["brand"] is None
    assert res["route_decision"] == "NEEDS_REVIEW"
