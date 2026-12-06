"""Marketplace transformation and sandbox publishing adapters (spec Layer 11)."""
from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

import httpx


class MarketplaceAdapter(Protocol):
    channel: str

    async def validate_listing(self, product: dict[str, Any]) -> list[str]:
        ...

    async def publish_listing(
        self, product: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        ...

    async def update_listing(
        self, external_id: str, product: dict[str, Any]
    ) -> dict[str, Any]:
        ...

    async def delete_listing(self, external_id: str) -> dict[str, Any]:
        ...

    async def get_listing_status(self, external_id: str) -> dict[str, Any]:
        ...

    async def find_listing_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        ...


class OAuthRateLimitedAdapter:
    """Reusable base for live marketplace connectors with OAuth token refresh & 429 Retry-After backoff."""

    channel: str

    def __init__(self, token_url: str = "", client_id: str = "", client_secret: str = "") -> None:
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._access_token: str | None = None
        self._token_expires_at: datetime | None = None

    async def _ensure_access_token(self) -> str:
        now = datetime.now(timezone.utc)
        if self._access_token and self._token_expires_at and self._token_expires_at > now + timedelta(seconds=30):
            return self._access_token
        if not self._token_url:
            raise RuntimeError(f"OAuth token_url not configured for {self.channel}")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                self._token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            self._access_token = data["access_token"]
            expires_in = int(data.get("expires_in", 3600))
            self._token_expires_at = now + timedelta(seconds=expires_in)
            return self._access_token

    async def _request_with_rate_limit(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        max_retries: int = 3,
    ) -> httpx.Response:
        token = await self._ensure_access_token()
        req_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
        async with httpx.AsyncClient(timeout=20.0) as client:
            for attempt in range(max_retries):
                resp = await client.request(method, url, json=json_body, headers=req_headers)
                if resp.status_code == 429 and attempt < max_retries - 1:
                    retry_after = float(resp.headers.get("Retry-After", 2**attempt))
                    await asyncio.sleep(min(retry_after, 30.0))
                    continue
                if resp.status_code == 401 and attempt < max_retries - 1:
                    self._access_token = None
                    token = await self._ensure_access_token()
                    req_headers["Authorization"] = f"Bearer {token}"
                    continue
                resp.raise_for_status()
                return resp
        raise RuntimeError(f"Rate-limit retries exhausted for {method} {url}")


class _BaseSandboxAdapter:
    channel: str

    def __init__(self) -> None:
        self._published_by_idem: dict[str, dict[str, Any]] = {}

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

    async def publish_listing(
        self, product: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        if idempotency_key and idempotency_key in self._published_by_idem:
            return self._published_by_idem[idempotency_key]
        if idempotency_key:
            suffix = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:10].upper()
        else:
            suffix = uuid.uuid4().hex[:10].upper()
        ext_id = f"{self.channel.split('_')[0].upper()}-{suffix}"
        res = {
            "external_listing_id": ext_id,
            "idempotency_key": idempotency_key,
            "status": "LIVE",
            "payload": self._base_payload(product),
            "published_at": datetime.now(timezone.utc).isoformat(),
            "sandbox": True,
        }
        if idempotency_key:
            self._published_by_idem[idempotency_key] = res
        return res

    async def find_listing_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        return self._published_by_idem.get(idempotency_key)

    async def update_listing(
        self, external_id: str, product: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "external_listing_id": external_id,
            "status": "UPDATED",
            "payload": self._base_payload(product),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "sandbox": True,
        }

    async def delete_listing(self, external_id: str) -> dict[str, Any]:
        return {
            "external_listing_id": external_id,
            "status": "DELETED",
            "deleted_at": datetime.now(timezone.utc).isoformat(),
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
