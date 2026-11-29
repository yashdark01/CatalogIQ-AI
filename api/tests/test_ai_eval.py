"""3-Level AI Evaluation Tests: Node-Level, Workflow-Level, and Application-Level."""
from __future__ import annotations

from app.scripts.eval_ai import (
    evaluate_application_level,
    evaluate_node_level,
    evaluate_workflow_level,
    load_eval_dataset,
)
from tests.conftest import TestSession


async def test_level1_workflow_node_evaluations():
    ds = load_eval_dataset()
    res = await evaluate_node_level(ds)
    assert res["grounding_detection_precision"] == 1.0
    assert res["grounding_detection_recall"] == 1.0
    assert res["mapping_collision_detected"] is True
    assert res["mapping_profiler_gtin_preserved"] is True
    assert set(res["avg_node_latencies_ms"].keys()) == {
        "load_evidence",
        "extract_and_classify",
        "validate_output",
        "calculate_quality",
    }


async def test_level2_workflow_evaluations_enrichment_and_mapping():
    ds = load_eval_dataset()
    res = await evaluate_workflow_level(ds, use_live_llm=False)

    enrich = res["enrichment"]
    assert enrich["precision"] == 1.0
    assert enrich["recall"] == 1.0
    assert enrich["f1"] == 1.0
    assert enrich["route_accuracy"] == 1.0
    assert enrich["grounding_failures"] == 2  # eval-2 hallucination + eval-7 prompt injection
    assert enrich["estimated_cost_usd"] > 0

    mapping = res["schema_mapping"]
    assert mapping["target_accuracy"] >= 0.85
    assert mapping["incorrect_auto_approval_rate"] == 0.0


async def test_level3_application_end_to_end_evaluation():
    ds = load_eval_dataset()
    res = await evaluate_application_level(session_factory=TestSession, dataset=ds)
    assert res["enriched_count"] == len(ds)
    # 8 rows: 2 are duplicates of HydraPeak 750ml Black -> 7 unique canonical products
    assert res["dedup_exact_variant_match"] is True
    assert res["hitl_routing_accurate"] is True
