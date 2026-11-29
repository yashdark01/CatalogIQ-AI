"""Versioned canonical product schema registry for schema mapping."""
from __future__ import annotations

from dataclasses import dataclass

CANONICAL_SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class CanonicalFieldSpec:
    name: str
    data_type: str  # string | decimal | integer | url | gtin | currency
    required: bool
    description: str


CANONICAL_SCHEMA: dict[str, CanonicalFieldSpec] = {
    "title": CanonicalFieldSpec("title", "string", True, "Product display name"),
    "supplier_sku": CanonicalFieldSpec("supplier_sku", "string", True, "Supplier's product identifier"),
    "brand": CanonicalFieldSpec("brand", "string", False, "Product brand or manufacturer"),
    "mpn": CanonicalFieldSpec("mpn", "string", False, "Manufacturer part number"),
    "gtin": CanonicalFieldSpec("gtin", "gtin", False, "Global Trade Item Number (GTIN/EAN/UPC/barcode)"),
    "category": CanonicalFieldSpec("category", "string", False, "Supplier or mapped category"),
    "description": CanonicalFieldSpec("description", "string", False, "Product description"),
    "price": CanonicalFieldSpec("price", "decimal", False, "Product price; currency must be known"),
    "currency": CanonicalFieldSpec("currency", "currency", False, "3-letter ISO 4217 currency code"),
    "stock_quantity": CanonicalFieldSpec("stock_quantity", "integer", False, "Available inventory quantity"),
    "weight": CanonicalFieldSpec("weight", "decimal", False, "Product weight; unit must be known"),
    "weight_unit": CanonicalFieldSpec("weight_unit", "string", False, "Weight unit (g, kg, lb)"),
    "image_url": CanonicalFieldSpec("image_url", "url", False, "Product image URL"),
    "color": CanonicalFieldSpec("color", "string", False, "Product colour"),
    "size": CanonicalFieldSpec("size", "string", False, "Product size or dimensions"),
    "material": CanonicalFieldSpec("material", "string", False, "Product material"),
}

AMBIGUOUS_SOURCE_FIELDS: dict[str, str] = {
    "product_code": "Could mean supplier_sku, mpn, or internal code — review using context.",
    "price": "Confirm whether wholesale, retail, or sale price.",
    "quantity": "Could mean stock_quantity, order quantity, or pack size.",
    "weight": "Confirm net weight vs. shipping weight and unit.",
    "size": "Could mean product dimensions, apparel size, or pack size.",
    "code": "Could mean gtin/barcode, supplier_sku, or category code.",
}
