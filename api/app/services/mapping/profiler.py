"""Bounded file profiler: samples values, infers types, and computes schema fingerprints."""
from __future__ import annotations

import hashlib
import io
import json
import re
from typing import Any, BinaryIO

from app.services.mapping.header_normalizer import normalise_headers_with_collisions
from app.services.parser import read_stream_batches

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_GTIN_RE = re.compile(r"^\d{8,14}$")
_INT_RE = re.compile(r"^-?\d+$")
_DEC_RE = re.compile(r"^-?\d[\d,]*(\.\d+)?$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def infer_column_type(values: list[str]) -> str:
    if not values:
        return "string"
    if all(_URL_RE.match(v) for v in values):
        return "url"
    if all(_CURRENCY_RE.match(v) for v in values):
        return "currency"
    # Check GTIN before integer so leading zeroes / 8-14 digit barcodes stay gtin
    if all(_GTIN_RE.match(v) for v in values) and any(len(v) in (8, 12, 13, 14) for v in values):
        return "gtin"
    if all(_INT_RE.match(v) for v in values):
        return "integer"
    if all(_DEC_RE.match(v) for v in values):
        return "decimal"
    return "string"


def profile_file_stream(
    stream: BinaryIO,
    filename: str,
    sample_limit: int = 20,
) -> dict[str, Any]:
    """
    Safely profile an uploaded CSV, XLSX, or JSON stream using bounded sampling.
    Never loads or sends the entire file.
    """
    sample_rows: list[dict[str, Any]] = []
    total_sampled = 0
    for batch in read_stream_batches(stream, filename, batch_size=sample_limit):
        for _, row in batch:
            sample_rows.append(row)
            total_sampled += 1
            if total_sampled >= sample_limit:
                break
        if total_sampled >= sample_limit:
            break

    headers: list[str] = list(sample_rows[0].keys()) if sample_rows else []
    norm_map, collisions = normalise_headers_with_collisions(headers)

    columns: list[dict[str, Any]] = []
    for h in headers:
        raw_vals = [row.get(h) for row in sample_rows]
        non_null = [str(v).strip() for v in raw_vals if v is not None and str(v).strip() != ""]
        null_ratio = round(1.0 - (len(non_null) / max(len(raw_vals), 1)), 4)
        unique_ratio = round(len(set(non_null)) / max(len(non_null), 1), 4) if non_null else 0.0
        avg_len = round(sum(len(v) for v in non_null) / max(len(non_null), 1), 1) if non_null else 0.0
        inferred = infer_column_type(non_null)

        columns.append(
            {
                "source_field": h,
                "normalised_field": norm_map[h],
                "sample_values": non_null[:5],
                "inferred_type": inferred,
                "null_ratio": null_ratio,
                "unique_ratio": unique_ratio,
                "average_length": avg_len,
            }
        )

    fp_payload = json.dumps(
        [{"h": c["normalised_field"], "t": c["inferred_type"]} for c in columns],
        sort_keys=True,
    ).encode("utf-8")
    fingerprint = hashlib.sha256(fp_payload).hexdigest()

    return {
        "filename": filename,
        "sampled_rows": len(sample_rows),
        "headers": headers,
        "collisions": collisions,
        "columns": columns,
        "sample_rows": sample_rows[:5],
        "source_schema_fingerprint": fingerprint,
    }


def profile_file_bytes(
    data: bytes,
    filename: str,
    sample_limit: int = 20,
) -> dict[str, Any]:
    """Profile raw bytes by wrapping in BytesIO and delegating to profile_file_stream."""
    return profile_file_stream(io.BytesIO(data), filename, sample_limit=sample_limit)
