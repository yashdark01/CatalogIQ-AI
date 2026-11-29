"""Curated deterministic alias matcher for supplier headers."""
from __future__ import annotations

from app.services.mapping.canonical_schema import CANONICAL_SCHEMA
from app.services.mapping.header_normalizer import normalise_header

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "title": ("title", "product_name", "product_title", "item_name", "name", "product"),
    "supplier_sku": ("supplier_sku", "sku", "supplier_item_code", "item_code", "product_code", "vendor_sku", "item_ref"),
    "brand": ("brand", "brand_name", "manufacturer", "manufacturer_name"),
    "mpn": ("mpn", "manufacturer_part_number", "part_number"),
    "gtin": ("gtin", "barcode", "barcode_number", "ean", "upc"),
    "category": ("category", "category_path", "product_category"),
    "description": ("description", "product_description", "item_description", "long_description", "desc"),
    "price": ("price", "selling_price", "unit_price", "retail_price", "cost"),
    "currency": ("currency", "currency_code"),
    "stock_quantity": ("stock_quantity", "available_qty", "inventory", "quantity_in_stock", "qty"),
    "weight": ("weight", "weight_kg", "net_weight"),
    "weight_unit": ("weight_unit", "unit"),
    "image_url": ("image_url", "image", "product_image", "main_image_url"),
    "color": ("color", "colour"),
    "size": ("size", "dimensions"),
    "material": ("material", "fabric"),
}

_ALIAS_TO_CANONICAL: dict[str, str] = {}
for _target, _aliases in COLUMN_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_TO_CANONICAL.setdefault(_alias, _target)


def match_header_by_alias(raw_header: str) -> tuple[str | None, str, float, str]:
    """
    Match a single supplier header against exact canonical names or curated aliases.

    Returns:
        (target_field, method, confidence, reason)
    """
    norm = normalise_header(raw_header)
    if norm in CANONICAL_SCHEMA:
        return (norm, "exact", 1.0, f"Exact canonical header match for '{norm}'.")
    if norm in _ALIAS_TO_CANONICAL:
        target = _ALIAS_TO_CANONICAL[norm]
        return (target, "alias", 0.96, f"Matched curated alias '{norm}' -> '{target}'.")
    return (None, "unmapped", 0.0, "No exact or alias match found.")
