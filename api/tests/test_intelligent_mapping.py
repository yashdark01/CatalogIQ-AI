"""Phase F tests for Intelligent Schema Mapping Engine, API routes, schema drift, and eval metrics."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.services.mapping.engine import detect_schema_drift, generate_mapping_suggestions
from app.services.mapping.header_normalizer import normalise_headers_with_collisions
from app.services.mapping.profiler import profile_file_bytes
from tests.conftest import _make_supplier, _make_tenant, _make_user


def _cookie_for(user) -> dict[str, str]:
    return {settings.COOKIE_NAME: create_access_token(user.id, user.tenant_id, user.role)}


def test_header_normalisation_and_collision_detection():
    norm_map, collisions = normalise_headers_with_collisions(["Name", " name ", "Product Name"])
    assert norm_map["Name"] == "name"
    assert norm_map[" name "] == "name"
    assert norm_map["Product Name"] == "product_name"
    assert len(collisions) == 1
    assert "collision" in collisions[0].lower()


def test_file_profiler_preserves_gtin_with_leading_zeroes():
    csv_bytes = b"product_name,barcode_number,available_qty,selling_price\nBottle,0890123450001,10,599.00\n"
    prof = profile_file_bytes(csv_bytes, "test.csv")
    by_field = {c["source_field"]: c for c in prof["columns"]}
    assert by_field["barcode_number"]["inferred_type"] == "gtin"
    assert by_field["available_qty"]["inferred_type"] == "integer"
    assert by_field["selling_price"]["inferred_type"] == "decimal"


async def test_mapping_engine_handles_aliases_ambiguity_and_type_errors():
    # Invalid type for available_qty ("many") + ambiguous product_code -> review_required
    csv_bytes = (
        b"product_name,product_code,manufacturer_name,available_qty\n"
        b"Water Bottle,SKU-1,HydraPeak,many\n"
    )
    res = await generate_mapping_suggestions(csv_bytes, "test.csv", use_llm=False)
    assert res["status"] == "review_required"
    by_src = {m["source_field"]: m for m in res["mappings"]}
    assert by_src["product_name"]["target_field"] == "title"
    assert by_src["manufacturer_name"]["target_field"] == "brand"
    assert by_src["product_code"]["status"] == "review_required"
    assert by_src["available_qty"]["validation"] == "invalid"


async def test_llm_timeout_falls_back_cleanly():
    csv_bytes = b"product_name,weird_custom_col\nBottle,abc\n"

    async def _slow(*args, **kwargs):
        import asyncio
        await asyncio.sleep(5)

    mock_structured = MagicMock()
    mock_structured.ainvoke = _slow
    mock_llm = MagicMock()
    mock_llm.with_structured_output.return_value = mock_structured

    from app.services.mapping.llm_mapper import suggest_mappings_with_llm

    items, warnings = await suggest_mappings_with_llm(
        [{"source_field": "weird_custom_col", "inferred_type": "string", "sample_values": ["abc"]}],
        [],
        llm=mock_llm,
        timeout_seconds=0.05,
    )
    assert items == []
    assert any("timed out" in w.lower() for w in warnings)


def test_mapping_evaluation_dataset_accuracy_and_zero_unsafe_auto_approvals():
    dataset = json.loads(
        (Path(__file__).resolve().parent / "evals" / "mapping_eval_dataset.json").read_text()
    )
    from app.services.mapping.alias_matcher import match_header_by_alias
    from app.services.mapping.canonical_schema import AMBIGUOUS_SOURCE_FIELDS
    from app.services.mapping.header_normalizer import normalise_header

    correct = 0
    unsafe_auto = 0
    for row in dataset:
        target, _, conf, _ = match_header_by_alias(row["source_field"])
        if target == row["expected_target"]:
            correct += 1
        if row["ambiguous"] and normalise_header(row["source_field"]) not in AMBIGUOUS_SOURCE_FIELDS and conf >= 0.95:
            unsafe_auto += 1

    assert correct / len(dataset) == 1.0
    assert unsafe_auto == 0


async def test_mappings_api_suggest_patch_approve_and_drift(client: AsyncClient, db: AsyncSession):
    t = await _make_tenant(db, "Map API Tenant")
    admin = await _make_user(db, t.id, role="tenant_admin")
    op_unassigned = await _make_user(db, t.id, role="supplier_operator")
    sup = await _make_supplier(db, t.id, "Map Sup")
    await db.commit()

    csv_bytes = (
        b"product_name,supplier_sku,manufacturer_name,gtin,price,currency\n"
        b"Bottle,SKU-1,HydraPeak,8901234500012,599,INR\n"
    )
    cookies = _cookie_for(admin)

    # Unassigned operator blocked -> 403
    r_403 = await client.post(
        "/api/v1/mappings/suggest",
        data={"supplier_id": sup.id},
        files={"file": ("cat.csv", csv_bytes, "text/csv")},
        cookies=_cookie_for(op_unassigned),
    )
    assert r_403.status_code == 403

    # Suggest -> 200
    r_sug = await client.post(
        "/api/v1/mappings/suggest",
        data={"supplier_id": sup.id, "use_saved_profile": "true", "use_llm": "false"},
        files={"file": ("cat.csv", csv_bytes, "text/csv")},
        cookies=cookies,
    )
    assert r_sug.status_code == 200
    run = r_sug.json()["data"]
    run_id = run["mapping_run_id"]

    # Patch -> 200
    r_patch = await client.patch(
        f"/api/v1/mappings/{run_id}",
        json={"mappings": run["mappings"]},
        cookies=cookies,
    )
    assert r_patch.status_code == 200

    # Approve & save profile -> 200
    r_app = await client.post(
        f"/api/v1/mappings/{run_id}/approve",
        json={"save_profile": True, "profile_name": "Northstar V1"},
        cookies=cookies,
    )
    assert r_app.status_code == 200
    app_data = r_app.json()["data"]
    assert app_data["fields"]["title"] == "product_name"
    profile_id = app_data["profile_id"]

    # Schema drift detection on changed CSV -> detects added & removed columns
    drifted_csv = b"product_name,supplier_sku,new_extra_col\nBottle,SKU-1,hello\n"
    r_drift = await client.post(
        f"/api/v1/suppliers/{sup.id}/mapping-profiles/{profile_id}/validate",
        files={"file": ("drift.csv", drifted_csv, "text/csv")},
        cookies=cookies,
    )
    assert r_drift.status_code == 200
    drift = r_drift.json()["data"]["schema_drift"]
    assert drift["has_drift"] is True
    assert "new_extra_col" in drift["added"]
    assert "manufacturer_name" in drift["removed"]
