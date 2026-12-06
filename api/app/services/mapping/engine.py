"""Orchestrates Profiling -> Alias -> Semantic -> LLM fallback -> Validation -> Schema Drift."""
from __future__ import annotations

from typing import Any, BinaryIO

from langchain_core.language_models.chat_models import BaseChatModel

from app.services.mapping.alias_matcher import match_header_by_alias
from app.services.mapping.canonical_schema import CANONICAL_SCHEMA_VERSION
from app.services.mapping.llm_mapper import suggest_mappings_with_llm
from app.services.mapping.profiler import profile_file_bytes, profile_file_stream
from app.services.mapping.semantic_matcher import match_column_semantically
from app.services.mapping.validator import validate_mapping_suggestions


def detect_schema_drift(
    saved_source_schema: dict[str, Any] | list[dict[str, Any]] | None,
    incoming_columns: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare incoming profiled columns against a saved profile's source_schema."""
    if not saved_source_schema:
        return {"has_drift": False, "added": [], "removed": [], "type_changed": []}

    saved_cols = (
        saved_source_schema.get("columns", [])
        if isinstance(saved_source_schema, dict)
        else saved_source_schema
    )
    saved_by_norm = {c.get("normalised_field"): c for c in saved_cols if c.get("normalised_field")}
    inc_by_norm = {c["normalised_field"]: c for c in incoming_columns}

    added = [c["source_field"] for norm, c in inc_by_norm.items() if norm not in saved_by_norm]
    removed = [c.get("source_field", norm) for norm, c in saved_by_norm.items() if norm not in inc_by_norm]
    type_changed = [
        f"{c['source_field']} ({saved_by_norm[norm].get('inferred_type')} -> {c['inferred_type']})"
        for norm, c in inc_by_norm.items()
        if norm in saved_by_norm and saved_by_norm[norm].get("inferred_type") != c["inferred_type"]
    ]
    return {
        "has_drift": bool(added or removed or type_changed),
        "added": added,
        "removed": removed,
        "type_changed": type_changed,
    }


async def generate_mapping_suggestions(
    data: bytes | BinaryIO,
    filename: str,
    saved_profile_fields: dict[str, str] | None = None,
    saved_source_schema: dict[str, Any] | None = None,
    use_llm: bool = False,
    llm: BaseChatModel | None = None,
) -> dict[str, Any]:
    """Run the full 5-stage mapping pipeline on an uploaded file or stream."""
    if isinstance(data, (bytes, bytearray)):
        profile = profile_file_bytes(bytes(data), filename)
    else:
        profile = profile_file_stream(data, filename)
    columns = profile["columns"]

    # Reverse saved_profile_fields (canonical -> source_col) to source_col -> canonical
    saved_rev = {v: k for k, v in (saved_profile_fields or {}).items()}
    used_targets: set[str] = set()
    suggestions: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []

    for col in columns:
        src = col["source_field"]
        if src in saved_rev:
            target = saved_rev[src]
            used_targets.add(target)
            suggestions.append(
                {
                    "source_field": src,
                    "target_field": target,
                    "method": "alias",
                    "confidence": 1.0,
                    "status": "suggested",
                    "reason": "Reused from saved supplier mapping profile.",
                    "validation": "compatible",
                }
            )
            continue

        alias_target, method, conf, reason = match_header_by_alias(src)
        if alias_target and alias_target not in used_targets:
            used_targets.add(alias_target)
            suggestions.append(
                {
                    "source_field": src,
                    "target_field": alias_target,
                    "method": method,
                    "confidence": conf,
                    "status": "suggested" if conf >= 0.95 else "review_required",
                    "reason": reason,
                    "validation": "compatible",
                }
            )
            continue

        sem_target, sem_conf, sem_reason = match_column_semantically(col, used_targets)
        if sem_target:
            used_targets.add(sem_target)
            suggestions.append(
                {
                    "source_field": src,
                    "target_field": sem_target,
                    "method": "semantic",
                    "confidence": sem_conf,
                    "status": "review_required",
                    "reason": sem_reason,
                    "validation": "compatible",
                }
            )
        else:
            unresolved.append(col)
            suggestions.append(
                {
                    "source_field": src,
                    "target_field": None,
                    "method": "manual",
                    "confidence": 0.0,
                    "status": "unmapped",
                    "reason": "No deterministic or semantic match.",
                    "validation": "compatible",
                }
            )

    llm_warnings: list[str] = []
    if use_llm and unresolved:
        llm_items, llm_warnings = await suggest_mappings_with_llm(unresolved, suggestions, llm=llm)
        by_src = {m.source_field: m for m in llm_items}
        for s in suggestions:
            if s["source_field"] in by_src:
                item = by_src[s["source_field"]]
                s["target_field"] = item.target_field
                s["method"] = "llm"
                s["confidence"] = item.confidence
                s["status"] = "review_required" if (item.requires_review or item.target_field) else "unmapped"
                s["reason"] = item.reason or "Suggested by LLM."

    validated, val_warnings, status = validate_mapping_suggestions(
        suggestions, columns, collisions=profile["collisions"]
    )
    drift = detect_schema_drift(saved_source_schema, columns)
    if drift["has_drift"]:
        val_warnings.append("Schema drift detected compared to saved supplier profile.")
        if status == "ready":
            status = "review_required"

    return {
        "canonical_schema_version": CANONICAL_SCHEMA_VERSION,
        "status": status,
        "profile": profile,
        "mappings": validated,
        "unmapped_fields": [s["source_field"] for s in validated if not s.get("target_field")],
        "warnings": val_warnings + llm_warnings,
        "schema_drift": drift,
    }
