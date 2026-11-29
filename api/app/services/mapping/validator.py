"""Deterministic mapping validation engine (independent of LLM)."""
from __future__ import annotations

from typing import Any

from app.services.mapping.canonical_schema import AMBIGUOUS_SOURCE_FIELDS, CANONICAL_SCHEMA
from app.services.mapping.header_normalizer import normalise_header

_TYPE_COMPATIBILITY: dict[str, set[str]] = {
    "string": {"string", "integer", "decimal", "url", "gtin", "currency"},
    "decimal": {"decimal", "integer"},
    "integer": {"integer"},
    "url": {"url", "string"},
    "gtin": {"gtin", "integer", "string"},
    "currency": {"currency", "string"},
}


def validate_mapping_suggestions(
    suggestions: list[dict[str, Any]],
    profiled_columns: list[dict[str, Any]],
    collisions: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str], str]:
    """
    Validate mapping suggestions for structural, type, duplicate, required, and ambiguity rules.

    Returns:
        (updated_suggestions, warnings, overall_status)
        overall_status is one of: 'ready', 'review_required', 'blocked'
    """
    warnings: list[str] = list(collisions or [])
    col_by_name = {c["source_field"]: c for c in profiled_columns}
    target_counts: dict[str, int] = {}
    for s in suggestions:
        t = s.get("target_field")
        if t and s.get("status") != "rejected":
            target_counts[t] = target_counts.get(t, 0) + 1

    has_invalid = False
    has_review = bool(collisions)

    for s in suggestions:
        src = s["source_field"]
        target = s.get("target_field")
        if s.get("status") == "rejected" or not target:
            s["validation"] = "compatible"
            continue

        if src not in col_by_name:
            s["validation"] = "invalid"
            s["status"] = "review_required"
            warnings.append(f"Source field '{src}' does not exist in uploaded file.")
            has_invalid = True
            continue

        spec = CANONICAL_SCHEMA.get(target)
        if spec is None:
            s["validation"] = "invalid"
            s["status"] = "review_required"
            warnings.append(f"Target field '{target}' does not exist in canonical schema.")
            has_invalid = True
            continue

        if target_counts.get(target, 0) > 1:
            s["validation"] = "warning"
            s["status"] = "review_required"
            warnings.append(f"Duplicate target mapping: multiple columns map to '{target}'.")
            has_review = True
            continue

        inferred_type = col_by_name[src]["inferred_type"]
        allowed_types = _TYPE_COMPATIBILITY.get(spec.data_type, {"string"})
        if inferred_type not in allowed_types:
            s["validation"] = "invalid"
            s["status"] = "review_required"
            warnings.append(
                f"Type incompatibility: '{src}' ({inferred_type}) cannot safely map to '{target}' ({spec.data_type})."
            )
            has_invalid = True
            continue

        norm_src = normalise_header(src)
        if norm_src in AMBIGUOUS_SOURCE_FIELDS and s.get("status") != "approved":
            s["validation"] = "warning"
            s["status"] = "review_required"
            warnings.append(f"Ambiguous field '{src}': {AMBIGUOUS_SOURCE_FIELDS[norm_src]}")
            has_review = True
            continue

        if float(s.get("confidence", 0.0)) < 0.95 and s.get("status") not in {"approved", "rejected"}:
            s["validation"] = "compatible"
            s["status"] = "review_required"
            has_review = True
        else:
            s["validation"] = "compatible"

    mapped_targets = {s.get("target_field") for s in suggestions if s.get("target_field") and s.get("status") != "rejected"}
    if "title" not in mapped_targets:
        warnings.append("Required canonical field 'title' is not mapped.")
        return (suggestions, warnings, "blocked")

    if has_invalid or has_review:
        return (suggestions, warnings, "review_required")
    return (suggestions, warnings, "ready")
