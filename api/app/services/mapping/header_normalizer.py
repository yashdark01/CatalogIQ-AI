"""Header normalisation and collision detection."""
from __future__ import annotations

import re
import unicodedata


def normalise_header(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value))
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    return value.strip("_")


def normalise_headers_with_collisions(headers: list[str]) -> tuple[dict[str, str], list[str]]:
    """
    Map each original header -> normalised key and report collisions.

    Returns:
        (original_to_normalised, collision_warnings)
    """
    mapping: dict[str, str] = {}
    seen: dict[str, list[str]] = {}
    for raw in headers:
        norm = normalise_header(raw)
        mapping[raw] = norm
        seen.setdefault(norm, []).append(raw)

    collisions = [
        f"Header collision: {originals} all normalise to '{norm}'."
        for norm, originals in seen.items()
        if len(originals) > 1
    ]
    return mapping, collisions
