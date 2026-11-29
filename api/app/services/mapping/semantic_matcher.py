"""Semantic similarity matcher for unresolved supplier columns."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from app.services.mapping.canonical_schema import CANONICAL_SCHEMA


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def match_column_semantically(
    col_profile: dict[str, Any],
    already_used_targets: set[str],
) -> tuple[str | None, float, str]:
    """
    Rank canonical targets by header token overlap, sequence similarity, and type compatibility.
    Returns (target_field, confidence, reason).
    """
    src = col_profile["source_field"]
    norm = col_profile["normalised_field"]
    inferred = col_profile["inferred_type"]
    src_toks = _tokens(norm.replace("_", " "))

    best_target: str | None = None
    best_score = 0.0

    for target, spec in CANONICAL_SCHEMA.items():
        if target in already_used_targets:
            continue
        desc_toks = _tokens(f"{target.replace('_', ' ')} {spec.description}")
        jacc = len(src_toks & desc_toks) / max(len(src_toks | desc_toks), 1)
        seq = SequenceMatcher(None, norm, target).ratio()
        type_bonus = 0.15 if spec.data_type == inferred else 0.0
        score = round(min(1.0, 0.50 * jacc + 0.35 * seq + type_bonus), 4)
        if score > best_score:
            best_score = score
            best_target = target

    if best_target and best_score >= 0.55:
        conf = round(min(0.92, max(0.70, best_score)), 2)
        return (
            best_target,
            conf,
            f"Semantic similarity ({conf:.2f}) between '{src}' ({inferred}) and '{best_target}'.",
        )
    return (None, 0.0, "No strong semantic match found.")
