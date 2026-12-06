"""Phase 5 production readiness tests: auth/secret hardening, observability, and channel validation."""
from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.core.config import Settings, settings, validate_production_settings
from app.services.channels import get_adapter


def test_production_settings_rejects_weak_jwt_and_insecure_cookie():
    weak_cfg = Settings(ENV="production", JWT_SECRET="dev_secret_change_me", COOKIE_SECURE=True)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        validate_production_settings(weak_cfg)

    insecure_cookie_cfg = Settings(
        ENV="production",
        JWT_SECRET="a" * 32,
        COOKIE_SECURE=False,
    )
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
        validate_production_settings(insecure_cookie_cfg)

    valid_prod = Settings(ENV="production", JWT_SECRET="x" * 40, COOKIE_SECURE=True)
    validate_production_settings(valid_prod)


async def test_metrics_and_request_id_observability(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "INTERNAL_METRICS_TOKEN", "internal-scraper-token-12345")
    unauth = await client.get("/metrics")
    assert unauth.status_code == 401

    resp = await client.get(
        "/metrics",
        headers={
            "X-Request-Id": "obs-req-123",
            "Authorization": "Bearer internal-scraper-token-12345",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-Id") == "obs-req-123"
    data = resp.json()["data"]
    assert "imports_by_status" in data
    assert "pending_reviews" in data
    assert "published_listings" in data


async def test_marketplace_publishing_validation():
    amz = get_adapter("amazon_sandbox")
    errs = await amz.validate_listing(
        {
            "canonical_title": "Valid Product",
            "brand": "Anker",
            "barcode": "0123456789012",
            "price": 19.99,
            "currency": "INVALID",
        }
    )
    assert any("Invalid ISO currency" in e for e in errs)

    shop = get_adapter("shopify_sandbox")
    errs_shop = await shop.validate_listing(
        {
            "canonical_title": "Valid Shirt",
            "category_path": "Apparel > Shirts",
            "price": 0,
            "currency": "USD",
        }
    )
    assert any("greater than 0" in e for e in errs_shop)
