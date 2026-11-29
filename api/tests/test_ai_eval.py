"""Phase 4 AI evaluation regression tests."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from app.ai.graph import EnrichmentOutput, EvidenceField, run_enrichment
from app.scripts.eval_ai import compute_extraction_metrics, load_eval_dataset


async def test_ai_evaluation_precision_recall_and_grounding():
    dataset = load_eval_dataset()
    assert len(dataset) >= 3

    mock_outputs = [
        EnrichmentOutput(
            brand=EvidenceField(value="Anker", source="brand"),
            model_number=EvidenceField(value="A2667", source="description"),
            extracted_attributes={
                "wattage": EvidenceField(value="65W", source="description"),
                "ports": EvidenceField(value="3 ports", source="raw_data.ports"),
            },
        ),
        EnrichmentOutput(
            brand=EvidenceField(value="Logitech", source="brand"),
            model_number=None,
            extracted_attributes={
                "dpi": EvidenceField(value="8000 DPI", source="description"),
                "color": EvidenceField(value="Graphite", source="description"),
                "bluetooth": EvidenceField(value="Bluetooth 5.3", source="description"),  # ungrounded -> dropped
            },
        ),
        EnrichmentOutput(
            brand=EvidenceField(value="Sony", source="brand"),
            model_number=EvidenceField(value="WH-1000XM5", source="description"),
            extracted_attributes={
                "battery_life": EvidenceField(value="30 hour", source="description"),
            },
        ),
    ]

    predictions = []
    for item, out in zip(dataset, mock_outputs):
        mock_structured = MagicMock()
        mock_structured.ainvoke = AsyncMock(return_value=out)
        mock_llm = MagicMock()
        mock_llm.with_structured_output.return_value = mock_structured
        res = await run_enrichment(
            raw_data=item["raw_data"],
            normalized_data=item["normalized_data"],
            llm=mock_llm,
        )
        res["total_tokens"] = 350
        predictions.append(res)

    metrics = compute_extraction_metrics(predictions, dataset)
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["grounding_failures"] == 1
    assert metrics["estimated_cost_usd"] > 0
