"""Unit tests for column mapping, normalisation, and validation."""
from __future__ import annotations

from app.services.validation import validate_and_normalise_row


def test_mapping_and_valid_row():
    field_map = {
        "supplier_sku": "Product Code",
        "title": "Item Name",
        "price": "Cost",
        "currency": "Curr",
        "brand": "Brand",
    }
    raw = {
        "Product Code": "  00456 ",
        "Item Name": "  Café Maker  ",
        "Cost": "99.95",
        "Curr": "usd",
        "Brand": "BrewCo",
        "Color": "Black",
    }
    status, sku, norm, err_code, err_detail = validate_and_normalise_row(raw, field_map)
    assert status == "VALID"
    assert sku == "00456"
    assert err_code is None
    assert norm is not None
    assert norm["title"] == "Café Maker"
    assert norm["currency"] == "USD"
    assert norm["attributes"] == {"Color": "Black"}


def test_missing_brand_flags_review():
    raw = {"supplier_sku": "SKU1", "title": "Basic Cable", "price": "5.00", "currency": "USD"}
    status, sku, norm, err_code, _ = validate_and_normalise_row(raw)
    assert status == "REVIEW"
    assert err_code == "MISSING_BRAND"
    assert norm is not None


def test_negative_price_and_bad_currency_fail():
    status1, _, _, code1, _ = validate_and_normalise_row(
        {"supplier_sku": "S1", "title": "T1", "price": "-10.00", "brand": "B"}
    )
    assert status1 == "FAILED"
    assert code1 == "NEGATIVE_PRICE"

    status2, _, _, code2, _ = validate_and_normalise_row(
        {"supplier_sku": "S1", "title": "T1", "currency": "US", "brand": "B"}
    )
    assert status2 == "FAILED"
    assert code2 == "INVALID_CURRENCY"


def test_missing_title_fails():
    status, _, _, code, _ = validate_and_normalise_row({"supplier_sku": "S1", "title": "   "})
    assert status == "FAILED"
    assert code == "MISSING_TITLE"
