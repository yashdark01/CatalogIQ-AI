"""Marketplace transformation and sandbox publishing adapters (spec Layer 11)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Protocol


class MarketplaceAdapter(Protocol):
    channel: str

    async def validate_listing(self, product: dict[str, Any]) -> list[str]:
        ...

    async def publish_listing(self, product: dict[str, Any]) -> dict[str, Any]:
        ...

    async def get_listing_status(self, external_id: str) -> dict[str, Any]:
        ...


class _BaseSandboxAdapter:
    channel: str

    def _validate_common_fields(self, product: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        price = product.get("price")
        if price is None or float(price) <= 0:
            errors.append("Listing price must be greater than 0.")
        currency = str(product.get("currency") or "").strip().upper()
        if currency and (len(currency) != 3 or not currency.isalpha()):
            errors.append(f"Invalid ISO currency code '{currency}'.")
        return errors

    def _base_payload(self, product: dict[str, Any]) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "title": product.get("canonical_title"),
            "brand": product.get("brand"),
            "model": product.get("model"),
            "category": product.get("category_path"),
            "price": product.get("price"),
            "currency": product.get("currency"),
            "barcode": product.get("barcode"),
            "attributes": product.get("attributes") or {},
        }

    async def publish_listing(self, product: dict[str, Any]) -> dict[str, Any]:
        ext_id = f"{self.channel.split('_')[0].upper()}-{uuid.uuid4().hex[:10].upper()}"
        return {
            "external_listing_id": ext_id,
            "status": "LIVE",
            "payload": self._base_payload(product),
            "published_at": datetime.now(timezone.utc).isoformat(),
            "sandbox": True,
        }

    async def get_listing_status(self, external_id: str) -> dict[str, Any]:
        return {
            "external_listing_id": external_id,
            "remote_status": "ACTIVE",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "sandbox": True,
        }


class AmazonSandboxAdapter(_BaseSandboxAdapter):
    channel = "amazon_sandbox"

    async def validate_listing(self, product: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        title = str(product.get("canonical_title") or "").strip()
        if not title:
            errors.append("Title is required.")
        elif len(title) > 200:
            errors.append("Amazon title must be <= 200 characters.")
        if not product.get("brand"):
            errors.append("Amazon requires a brand.")
        if not product.get("barcode"):
            errors.append("Amazon requires a GTIN/UPC/EAN barcode.")
        errors.extend(self._validate_common_fields(product))
        price = product.get("price")
        if price is None or float(price) <= 0:
            errors.append("Amazon requires price > 0.")
        return errors


class ShopifySandboxAdapter(_BaseSandboxAdapter):
    channel = "shopify_sandbox"

    async def validate_listing(self, product: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        if not str(product.get("canonical_title") or "").strip():
            errors.append("Shopify requires a title.")
        if not product.get("category_path"):
            errors.append("Shopify requires a category_path.")
        price = product.get("price")
        if price is None or float(price) <= 0:
            errors.append("Shopify requires price > 0.")
        errors.extend(self._validate_common_fields(product))
        return errors


class FlipkartSandboxAdapter(_BaseSandboxAdapter):
    channel = "flipkart_sandbox"

    async def validate_listing(self, product: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        if not str(product.get("canonical_title") or "").strip():
            errors.append("Flipkart requires a title.")
        if not product.get("brand"):
            errors.append("Flipkart requires a brand.")
        price = product.get("price")
        if price is None or float(price) <= 0:
            errors.append("Flipkart requires price > 0.")
        if product.get("currency") != "INR":
            errors.append("Flipkart requires currency to be INR.")
        return errors


ADAPTERS: dict[str, MarketplaceAdapter] = {
    "amazon_sandbox": AmazonSandboxAdapter(),
    "shopify_sandbox": ShopifySandboxAdapter(),
    "flipkart_sandbox": FlipkartSandboxAdapter(),
}


def get_adapter(channel: str) -> MarketplaceAdapter:
    adapter = ADAPTERS.get(channel)
    if adapter is None:
        raise ValueError(
            f"Unsupported channel '{channel}'. Available: {', '.join(sorted(ADAPTERS))}."
        )
    return adapter
