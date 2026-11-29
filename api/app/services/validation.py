"""Mapping, normalisation, and validation for supplier product rows."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
BARCODE_RE = re.compile(r"^\d{8,14}$")

KNOWN_CANONICAL_FIELDS = (
    "supplier_sku",
    "title",
    "description",
    "brand",
    "price",
    "currency",
    "barcode",
)


class SupplierProductInput(BaseModel):
    """Canonical supplier input contract (spec Layer 5)."""

    supplier_sku: str = Field(min_length=1, max_length=150)
    title: str = Field(min_length=1, max_length=500)
    description: str | None = None
    brand: str | None = None
    price: Decimal | None = None
    currency: str | None = None
    barcode: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


def _clean_str(val: Any) -> str | None:
    if val is None:
        return None
    s = unicodedata.normalize("NFC", str(val)).strip()
    return s if s != "" else None


FALLBACK_ALIASES: dict[str, tuple[str, ...]] = {
    "title": ("product_title", "product_name", "item_name", "name"),
    "barcode": ("gtin", "ean", "upc"),
    "description": ("product_description", "desc"),
}


def apply_mapping(raw_row: dict[str, Any], field_map: dict[str, str] | None) -> dict[str, Any]:
    """Map supplier columns to canonical keys; unmapped keys go into attributes."""
    mapping = field_map or {}
    mapped: dict[str, Any] = {}
    consumed_source_cols: set[str] = set()

    for canonical in KNOWN_CANONICAL_FIELDS:
        source_col = mapping.get(canonical, canonical)
        if source_col in raw_row:
            mapped[canonical] = raw_row[source_col]
            consumed_source_cols.add(source_col)
        elif canonical not in mapping:
            if canonical in raw_row:
                mapped[canonical] = raw_row[canonical]
                consumed_source_cols.add(canonical)
            else:
                for alias in FALLBACK_ALIASES.get(canonical, ()):
                    if alias in raw_row:
                        mapped[canonical] = raw_row[alias]
                        consumed_source_cols.add(alias)
                        break

    attributes = {
        str(k): v
        for k, v in raw_row.items()
        if k not in consumed_source_cols and v is not None and str(v).strip() != ""
    }
    mapped["attributes"] = attributes
    return mapped


def validate_and_normalise_row(
    raw_row: dict[str, Any],
    field_map: dict[str, str] | None = None,
) -> tuple[str, str | None, dict[str, Any] | None, str | None, str | None]:
    """
    Validate and normalise a raw row.

    Returns:
        (status, supplier_sku, normalized_data, error_code, error_detail)
        status is one of: 'VALID', 'REVIEW', 'FAILED'.
    """
    mapped = apply_mapping(raw_row, field_map)

    sku = _clean_str(mapped.get("supplier_sku"))
    title = _clean_str(mapped.get("title"))

    if not sku:
        return ("FAILED", None, None, "MISSING_SKU", "supplier_sku is required.")
    if len(sku) > 150:
        return ("FAILED", sku[:150], None, "INVALID_SKU", "supplier_sku exceeds 150 characters.")

    if not title:
        return ("FAILED", sku, None, "MISSING_TITLE", "title is required.")
    if len(title) > 500:
        return ("FAILED", sku, None, "INVALID_TITLE", "title exceeds 500 characters.")

    raw_price = _clean_str(mapped.get("price"))
    price: Decimal | None = None
    if raw_price is not None:
        try:
            price = Decimal(raw_price.replace(",", ""))
        except InvalidOperation:
            return ("FAILED", sku, None, "INVALID_PRICE", f"Invalid price '{raw_price}'.")
        if price < 0:
            return ("FAILED", sku, None, "NEGATIVE_PRICE", "Price cannot be negative.")

    raw_currency = _clean_str(mapped.get("currency"))
    currency: str | None = None
    if raw_currency is not None:
        currency = raw_currency.upper()
        if not ISO_CURRENCY_RE.match(currency):
            return (
                "FAILED",
                sku,
                None,
                "INVALID_CURRENCY",
                f"Currency '{raw_currency}' must be a 3-letter ISO 4217 code.",
            )

    brand = _clean_str(mapped.get("brand"))
    description = _clean_str(mapped.get("description"))
    barcode = _clean_str(mapped.get("barcode"))

    if barcode is not None and not BARCODE_RE.match(barcode):
        return (
            "FAILED",
            sku,
            None,
            "INVALID_BARCODE",
            f"Barcode/GTIN '{barcode}' must be 8-14 digits.",
        )

    attrs = mapped["attributes"]
    if "stock_quantity" in attrs:
        try:
            if Decimal(str(attrs["stock_quantity"])) < 0:
                return ("FAILED", sku, None, "NEGATIVE_STOCK", "stock_quantity cannot be negative.")
        except InvalidOperation:
            return ("FAILED", sku, None, "INVALID_STOCK", f"Invalid stock_quantity '{attrs['stock_quantity']}'.")

    if "weight_kg" in attrs:
        try:
            if Decimal(str(attrs["weight_kg"])) < 0:
                return ("FAILED", sku, None, "INVALID_WEIGHT", "weight_kg cannot be negative.")
        except InvalidOperation:
            return ("FAILED", sku, None, "INVALID_WEIGHT", f"Invalid weight_kg '{attrs['weight_kg']}'.")

    if "image_url" in attrs:
        img = str(attrs["image_url"]).strip()
        if img and not (img.startswith("http://") or img.startswith("https://")):
            return ("FAILED", sku, None, "INVALID_IMAGE_URL", f"Invalid image_url '{img}'.")

    validated = SupplierProductInput(
        supplier_sku=sku,
        title=title,
        description=description,
        brand=brand,
        price=price,
        currency=currency,
        barcode=barcode,
        attributes=mapped["attributes"],
    )

    normalized = validated.model_dump(mode="json")

    if brand is None:
        return ("REVIEW", sku, normalized, "MISSING_BRAND", "Brand is missing; flagged for review.")

    return ("VALID", sku, normalized, None, None)
