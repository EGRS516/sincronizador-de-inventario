"""
Unit tests for HMAC webhook signature verification and the webhook endpoint.

All tests are pure unit tests — no network, no database, no Redis.

Two fixtures are used:
  - `test_client`          : HMAC bypassed (tests routing, validation, status codes)
  - `test_client_real_hmac`: Real HMAC check active (tests signature rejection)
"""

from __future__ import annotations

import base64
import hashlib
import hmac

import pytest

from tests.conftest import (
    TEST_WEBHOOK_SECRET,
    make_shopify_signature,
    make_webhook_body,
)


# ─── HMAC algorithm unit tests (pure Python, no HTTP) ─────────────────────────

class TestMakeShopifySignature:
    """Verify our HMAC helper produces correct signatures (mirrors Shopify's algorithm)."""

    def test_signature_is_base64_encoded(self):
        body = b'{"id": 1}'
        sig = make_shopify_signature(body)
        decoded = base64.b64decode(sig)
        assert len(decoded) == 32   # SHA-256 = 32 bytes

    def test_same_body_same_secret_deterministic(self):
        body = b'{"test": true}'
        assert make_shopify_signature(body) == make_shopify_signature(body)

    def test_different_bodies_different_signatures(self):
        assert make_shopify_signature(b'{"id": 1}') != make_shopify_signature(b'{"id": 2}')

    def test_different_secrets_different_signatures(self):
        body = b'{"id": 1}'
        assert make_shopify_signature(body, "secret_a") != make_shopify_signature(body, "secret_b")

    def test_manual_calculation_matches_helper(self):
        body = b'{"shop": "test.myshopify.com"}'
        secret = "mysecret"
        expected = base64.b64encode(
            hmac.new(secret.encode(), body, hashlib.sha256).digest()
        ).decode()
        assert make_shopify_signature(body, secret) == expected


# ─── HMAC security unit tests (real signature check, isolated fixture) ─────────

@pytest.fixture()
def test_client_real_hmac():
    """
    TestClient that uses the REAL verify_shopify_webhook (no HMAC bypass).
    Only patches I/O that would block startup (mongo/redis connect calls).
    """
    from unittest.mock import AsyncMock, patch
    import app.api.routes.webhooks  # noqa: F401
    import app.core.database as db_module
    import app.core.redis as redis_module

    with (
        patch.object(db_module, "connect_to_mongo", new=AsyncMock()),
        patch.object(db_module, "close_mongo_connection", new=AsyncMock()),
        patch.object(redis_module, "init_redis", new=AsyncMock()),
        patch.object(redis_module, "close_redis", new=AsyncMock()),
        patch("app.core.config.settings.shopify_webhook_secret", TEST_WEBHOOK_SECRET),
    ):
        from app.main import create_app
        from fastapi.testclient import TestClient
        app = create_app()
        # raise_server_exceptions=False so 401 responses come back as HTTP, not exceptions
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client


class TestWebhookHMACRejection:
    """Tests that require the real HMAC check to be active."""

    def test_missing_hmac_header_returns_401(self, test_client_real_hmac):
        body = make_webhook_body({"id": 1})
        response = test_client_real_hmac.post(
            "/webhooks/shopify/customers-create",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 401

    def test_invalid_hmac_returns_401(self, test_client_real_hmac):
        body = make_webhook_body({"id": 1})
        response = test_client_real_hmac.post(
            "/webhooks/shopify/customers-create",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Hmac-SHA256": "aW52YWxpZHNpZ25hdHVyZQ==",  # tampered
            },
        )
        assert response.status_code == 401

    def test_valid_hmac_passes_signature_check(self, test_client_real_hmac):
        """A correct HMAC should NOT produce a 401 (may 500 later without DB, that's fine)."""
        body = make_webhook_body({"id": 1})
        sig = make_shopify_signature(body)
        response = test_client_real_hmac.post(
            "/webhooks/shopify/customers-create",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Hmac-SHA256": sig,
            },
        )
        assert response.status_code != 401


# ─── Webhook endpoint routing tests (HMAC bypassed) ───────────────────────────

class TestWebhookEndpoint:
    """Test routing, validation, and response shape — HMAC bypassed via fixture."""

    def test_valid_webhook_returns_202(self, test_client):
        payload = {"id": 123, "email": "test@example.com",
                   "first_name": "Ana", "last_name": "García"}
        body = make_webhook_body(payload)
        sig = make_shopify_signature(body)

        response = test_client.post(
            "/webhooks/shopify/customers-create?destination=hubspot",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Hmac-SHA256": sig,
                "X-Shopify-Shop-Domain": "test.myshopify.com",
            },
        )
        assert response.status_code == 202
        data = response.json()
        assert data["event_type"] == "customers/create"
        assert data["destination"] == "hubspot"
        assert data["status"] == "pending"
        assert "job_id" in data

    def test_unsupported_event_returns_422(self, test_client):
        body = make_webhook_body({"id": 1})
        sig = make_shopify_signature(body)
        response = test_client.post(
            "/webhooks/shopify/unknown-event",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Hmac-SHA256": sig,
            },
        )
        assert response.status_code == 422

    def test_invalid_destination_returns_422(self, test_client):
        body = make_webhook_body({"id": 1, "email": "x@example.com"})
        sig = make_shopify_signature(body)
        response = test_client.post(
            "/webhooks/shopify/customers-create?destination=invalid_crm",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Hmac-SHA256": sig,
            },
        )
        assert response.status_code == 422

    def test_salesforce_destination_accepted(self, test_client):
        body = make_webhook_body({"id": 1, "email": "x@example.com"})
        sig = make_shopify_signature(body)
        response = test_client.post(
            "/webhooks/shopify/customers-create?destination=salesforce",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Hmac-SHA256": sig,
            },
        )
        assert response.status_code == 202
        assert response.json()["destination"] == "salesforce"

    def test_all_11_supported_events_accepted(self, test_client):
        """Every one of the 11 Shopify events must return 202."""
        event_slugs = [
            "customers-create", "customers-update",
            "products-create", "products-update", "products-delete",
            "orders-create", "orders-updated", "orders-cancelled",
            "orders-fulfilled", "refunds-create", "checkouts-update",
        ]
        base_payload = {"id": 1, "order_id": 1, "transactions": []}
        body = make_webhook_body(base_payload)
        sig = make_shopify_signature(body)

        for slug in event_slugs:
            r = test_client.post(
                f"/webhooks/shopify/{slug}",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Shopify-Hmac-SHA256": sig,
                },
            )
            assert r.status_code == 202, (
                f"Event '{slug}' returned {r.status_code}: {r.text}"
            )

    def test_health_endpoint_returns_200(self, test_client):
        response = test_client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert "status" in data
        assert "services" in data
