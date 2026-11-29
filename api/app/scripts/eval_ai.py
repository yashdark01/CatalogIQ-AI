"""Phase 4 AI evaluation: precision, recall, evidence grounding, latency, and estimated cost."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


def compute_extraction_metrics(
    predictions: list[dict[str, Any]],
    dataset: list[dict[str, Any]],
) -> dict[str, Any]:
    tp = fp = fn = 0
    grounding_failures = 0
    total_latency_ms = 0.0
    total_tokens = 0

    for pred, item in zip(predictions, dataset):
        exp = item["expected"]
        val_out = pred.get("validated_output") or {}

        # Brand & model_number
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

        # Extracted attributes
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
        total_latency_ms += float(pred.get("latency_ms") or 0.0)
        total_tokens += int(pred.get("total_tokens") or 0)

    precision = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    est_cost_usd = round((total_tokens / 1_000_000) * 0.59, 6)
    return {
        "samples": len(dataset),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "grounding_failures": grounding_failures,
        "avg_latency_ms": round(total_latency_ms / max(len(dataset), 1), 2),
        "total_tokens": total_tokens,
        "estimated_cost_usd": est_cost_usd,
    }


def load_eval_dataset(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or (Path(__file__).resolve().parents[2] / "tests" / "evals" / "catalog_eval_dataset.json")
    return json.loads(p.read_text(encoding="utf-8"))
