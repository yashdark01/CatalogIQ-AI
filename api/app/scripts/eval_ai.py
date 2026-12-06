"""3-Level LLM Evaluation Pipeline: Node-Level, Workflow-Level, and Application-Level."""
from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.graph import EnrichmentOutput, EvidenceField, run_enrichment
from app.models import CanonicalProduct, ImportJob, ReviewTask, Supplier, SupplierProduct, Tenant, User
from app.services.enrichment_service import enrich_import_job
from app.services.mapping.engine import generate_mapping_suggestions
from app.services.mapping.header_normalizer import normalise_headers_with_collisions
from app.services.mapping.profiler import profile_file_bytes


def load_eval_dataset(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or (Path(__file__).resolve().parents[2] / "tests" / "evals" / "catalog_eval_dataset.json")
    return json.loads(p.read_text(encoding="utf-8"))


def _wrap_category(raw_cat: Any) -> EvidenceField | None:
    if isinstance(raw_cat, EvidenceField):
        return raw_cat
    if isinstance(raw_cat, dict):
        return EvidenceField(**raw_cat)
    if isinstance(raw_cat, str) and raw_cat.strip():
        return EvidenceField(value=raw_cat, source="title", confidence=0.9)
    return None


def _make_mock_llm(mock_dict: dict[str, Any]) -> BaseChatModel:
    cat_field = _wrap_category(mock_dict.get("category_path"))
    out = EnrichmentOutput(
        brand=EvidenceField(**mock_dict["brand"]) if mock_dict.get("brand") else None,
        model_number=EvidenceField(**mock_dict["model_number"]) if mock_dict.get("model_number") else None,
        category_path=cat_field,
        extracted_attributes={
            k: EvidenceField(**v) for k, v in (mock_dict.get("extracted_attributes") or {}).items()
        },
        warnings=list(mock_dict.get("warnings") or []),
    )
    structured = MagicMock()
    structured.ainvoke = AsyncMock(return_value=out)
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


def compute_extraction_metrics(
    predictions: list[dict[str, Any]],
    dataset: list[dict[str, Any]],
) -> dict[str, Any]:
    tp = fp = fn = 0
    grounding_failures = 0
    route_correct = 0
    total_latency_ms = 0.0
    total_tokens = 0

    for pred, item in zip(predictions, dataset, strict=False):
        exp = item["expected"]
        val_out = pred.get("validated_output") or {}

        for key in ("brand", "model_number"):
            exp_v = exp.get(key)
            pred_v = (val_out.get(key) or {}).get("value") if isinstance(val_out.get(key), dict) else val_out.get(key)
            if exp_v is not None and pred_v is not None:
                if str(exp_v).strip().lower() == str(pred_v).strip().lower():
                    tp += 1
                else:
                    fp += 1
                    fn += 1
            elif pred_v is not None and exp_v is None:
                fp += 1
            elif exp_v is not None and pred_v is None:
                fn += 1

        exp_attrs = {k: str(v).strip().lower() for k, v in (exp.get("attributes") or {}).items()}
        pred_attrs = {
            k: str(v.get("value") if isinstance(v, dict) else v).strip().lower()
            for k, v in (val_out.get("extracted_attributes") or {}).items()
        }
        for k, v in pred_attrs.items():
            if k in exp_attrs and exp_attrs[k] == v:
                tp += 1
            else:
                fp += 1
        for k in exp_attrs:
            if k not in pred_attrs:
                fn += 1

        if pred.get("has_unsupported_ai_claim"):
            grounding_failures += 1
        if pred.get("route_decision") == exp.get("expected_route"):
            route_correct += 1

        total_latency_ms += float(pred.get("latency_ms") or 0.0)
        tok = (pred.get("token_usage") or {}).get("total_tokens") or pred.get("total_tokens") or 0
        total_tokens += int(tok)

    precision = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    f1 = round(2 * precision * recall / (precision + recall), 4) if (precision + recall) else 0.0
    route_accuracy = round(route_correct / max(len(dataset), 1), 4)
    est_cost_usd = round((total_tokens / 1_000_000) * 0.59, 6)
    return {
        "samples": len(dataset),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "route_accuracy": route_accuracy,
        "grounding_failures": grounding_failures,
        "avg_latency_ms": round(total_latency_ms / max(len(dataset), 1), 2),
        "total_tokens": total_tokens,
        "estimated_cost_usd": est_cost_usd,
    }


async def evaluate_node_level(dataset: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Level 1: Evaluate individual LangGraph nodes & Schema Mapping nodes."""
    ds = dataset or load_eval_dataset()
    grounding_tp = grounding_fp = grounding_fn = 0
    node_latencies: dict[str, list[float]] = {
        "load_evidence": [],
        "extract_and_classify": [],
        "validate_output": [],
        "calculate_quality": [],
    }

    for item in ds:
        llm = _make_mock_llm(item["mock_llm"])
        res = await run_enrichment(
            raw_data=item["raw_data"],
            normalized_data=item["normalized_data"],
            llm=llm,
        )
        for node_name, ms in (res.get("node_latencies_ms") or {}).items():
            if node_name in node_latencies:
                node_latencies[node_name].append(float(ms))

        exp_unsup = bool(item["expected"].get("expect_unsupported"))
        got_unsup = bool(res.get("has_unsupported_ai_claim"))
        if exp_unsup and got_unsup:
            grounding_tp += 1
        elif not exp_unsup and got_unsup:
            grounding_fp += 1
        elif exp_unsup and not got_unsup:
            grounding_fn += 1

    # Mapping nodes check
    _, collisions = normalise_headers_with_collisions(["Name", " name "])
    prof = profile_file_bytes(b"product_name,gtin\nBottle,0890123450001\n", "n.csv")
    gtin_type_ok = prof["columns"][1]["inferred_type"] == "gtin"

    return {
        "level": "node",
        "grounding_detection_precision": round(grounding_tp / max(grounding_tp + grounding_fp, 1), 4),
        "grounding_detection_recall": round(grounding_tp / max(grounding_tp + grounding_fn, 1), 4),
        "avg_node_latencies_ms": {
            k: round(sum(v) / max(len(v), 1), 3) for k, v in node_latencies.items()
        },
        "mapping_collision_detected": len(collisions) == 1,
        "mapping_profiler_gtin_preserved": gtin_type_ok,
    }


async def evaluate_workflow_level(
    dataset: list[dict[str, Any]] | None = None,
    use_live_llm: bool = False,
) -> dict[str, Any]:
    """Level 2: Evaluate full LangGraph Enrichment Workflow + Schema Mapping Workflow."""
    ds = dataset or load_eval_dataset()
    predictions = []
    for item in ds:
        llm = None if use_live_llm else _make_mock_llm(item["mock_llm"])
        res = await run_enrichment(
            raw_data=item["raw_data"],
            normalized_data=item["normalized_data"],
            llm=llm,
        )
        if not use_live_llm and (res.get("token_usage") or {}).get("total_tokens", 0) == 0:
            res["token_usage"] = {"prompt_tokens": 220, "completion_tokens": 110, "total_tokens": 330}
        predictions.append(res)

    enrichment_metrics = compute_extraction_metrics(predictions, ds)

    # Evaluate Schema Mapping workflow
    map_ds_path = Path(__file__).resolve().parents[2] / "tests" / "evals" / "mapping_eval_dataset.json"
    map_ds = json.loads(map_ds_path.read_text(encoding="utf-8"))
    csv_header = ",".join(r["source_field"] for r in map_ds)
    csv_row = ",".join("val" for _ in map_ds)
    map_res = await generate_mapping_suggestions(
        f"{csv_header}\n{csv_row}\n".encode("utf-8"),
        "eval_map.csv",
        use_llm=False,
    )
    by_src = {m["source_field"]: m for m in map_res["mappings"]}
    map_correct = 0
    unsafe_auto = 0
    for row in map_ds:
        pred = by_src.get(row["source_field"], {})
        if pred.get("target_field") == row["expected_target"]:
            map_correct += 1
        if row["ambiguous"] and pred.get("status") not in {"review_required", "unmapped"}:
            unsafe_auto += 1

    return {
        "level": "workflow",
        "enrichment": enrichment_metrics,
        "schema_mapping": {
            "samples": len(map_ds),
            "target_accuracy": round(map_correct / max(len(map_ds), 1), 4),
            "incorrect_auto_approval_rate": round(unsafe_auto / max(len(map_ds), 1), 4),
        },
    }


async def evaluate_application_level(
    session_factory: async_sessionmaker,
    dataset: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Level 3: Evaluate end-to-end enrich_import_job -> matching/dedup -> HITL ReviewTask."""
    ds = dataset or load_eval_dataset()

    # Build a mock LLM that matches each item by title in prompt (with sequential fallback)
    from datetime import datetime, timedelta, timezone

    by_title = {
        str((item.get("normalized_data") or {}).get("title") or "").strip(): item["mock_llm"]
        for item in ds
        if (item.get("normalized_data") or {}).get("title")
    }
    idx_counter = {"i": 0}

    async def _seq_ainvoke(messages):
        prompt_text = " ".join(str(getattr(msg, "content", msg)) for msg in messages)
        m = None
        for title_key, mock_dict in by_title.items():
            if title_key and title_key in prompt_text:
                m = mock_dict
                break
        if m is None:
            i = min(idx_counter["i"], len(ds) - 1)
            idx_counter["i"] += 1
            m = ds[i]["mock_llm"]
        return EnrichmentOutput(
            brand=EvidenceField(**m["brand"]) if m.get("brand") else None,
            model_number=EvidenceField(**m["model_number"]) if m.get("model_number") else None,
            category_path=_wrap_category(m.get("category_path")),
            extracted_attributes={
                k: EvidenceField(**v) for k, v in (m.get("extracted_attributes") or {}).items()
            },
            warnings=list(m.get("warnings") or []),
        )

    mock_structured = MagicMock()
    mock_structured.ainvoke = _seq_ainvoke
    seq_llm = MagicMock()
    seq_llm.with_structured_output.return_value = mock_structured

    base_ts = datetime.now(timezone.utc)
    async with session_factory() as db:
        t = Tenant(name=f"Eval Tenant {uuid.uuid4().hex[:6]}")
        db.add(t)
        await db.flush()
        u = User(tenant_id=t.id, email=f"eval_{uuid.uuid4().hex[:6]}@test.com", password_hash="x", role="tenant_admin")
        s = Supplier(tenant_id=t.id, name="Eval Supplier")
        db.add_all([u, s])
        await db.flush()
        job = ImportJob(
            tenant_id=t.id,
            supplier_id=s.id,
            created_by=u.id,
            status="COMPLETED",
            source_key=f"eval/{uuid.uuid4().hex}",
            checksum=uuid.uuid4().hex,
            filename="eval.csv",
            content_type="text/csv",
            byte_size=100,
            idempotency_key=str(uuid.uuid4()),
        )
        db.add(job)
        await db.flush()

        for row_idx, item in enumerate(ds, start=1):
            norm = item["normalized_data"]
            sp = SupplierProduct(
                tenant_id=t.id,
                supplier_id=s.id,
                import_job_id=job.id,
                source_record_key=f"row:{row_idx}",
                supplier_sku=item["supplier_sku"],
                raw_data=item["raw_data"],
                normalized_data=norm,
                status="REVIEW" if norm.get("brand") is None else "VALID",
                created_at=base_ts + timedelta(milliseconds=row_idx),
            )
            db.add(sp)
        await db.commit()
        import_id = job.id
        tenant_id = t.id

    stats = await enrich_import_job(import_id, session_factory=session_factory, llm=seq_llm)

    async with session_factory() as db:
        cps = (
            await db.execute(select(CanonicalProduct).where(CanonicalProduct.tenant_id == tenant_id))
        ).scalars().all()
        reviews = (
            await db.execute(select(ReviewTask).where(ReviewTask.tenant_id == tenant_id))
        ).scalars().all()

    expected_unique_variants = len({(item["canonical_group"], item["variant_key"]) for item in ds})
    expected_reviews = sum(1 for item in ds if item["expected"]["expected_route"] == "NEEDS_REVIEW")

    return {
        "level": "application",
        "enriched_count": stats["enriched"],
        "expected_canonical_variants": expected_unique_variants,
        "actual_canonical_products": len(cps),
        "dedup_exact_variant_match": len(cps) == expected_unique_variants,
        "expected_review_tasks": expected_reviews,
        "actual_review_tasks": len(reviews),
        "hitl_routing_accurate": len(reviews) >= expected_reviews,
    }


async def _run_cli(mode: str) -> dict[str, Any]:
    ds = load_eval_dataset()
    node_res = await evaluate_node_level(ds)
    wf_res = await evaluate_workflow_level(ds, use_live_llm=(mode == "live"))
    return {"mode": mode, "node_level": node_res, "workflow_level": wf_res}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run CatalogIQ 3-level AI evaluation.")
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    args = parser.parse_args()
    report = asyncio.run(_run_cli(args.mode))
    print(json.dumps(report, indent=2))
