"""
Shared pytest fixtures — all external dependencies are mocked.

Design decisions:
  - We patch functions at the CALL SITE (inside the route modules), not at
    the definition site, to avoid import order issues.
  - verify_shopify_webhook is patched in app.api.routes.webhooks (call site).
  - get_database and get_redis are patched in app.api.routes.webhooks and
    app.api.routes.health (where they're called).
  - Lifespan startup/shutdown are patched out entirely so TestClient works
    without real MongoDB/Redis connections.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ─── HMAC helpers ─────────────────────────────────────────────────────────────

TEST_WEBHOOK_SECRET = "test_secret_key_123"


def make_shopify_signature(body: bytes, secret: str = TEST_WEBHOOK_SECRET) -> str:
    """Generate a valid Shopify HMAC-SHA256 signature for a given body."""
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def make_webhook_body(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


# ─── Mock builders ────────────────────────────────────────────────────────────

def _make_mock_collection():
    col = MagicMock()
    col.insert_one = AsyncMock(
        return_value=MagicMock(inserted_id="507f1f77bcf86cd799439011")
    )
    col.find_one = AsyncMock(return_value=None)
    col.count_documents = AsyncMock(return_value=0)
    # Chain: .find().sort().skip().limit().to_list()
    col.find.return_value.sort.return_value.skip.return_value.limit.return_value.to_list = AsyncMock(
        return_value=[]
    )
    return col


def _make_mock_db(collection):
    db = MagicMock()
    db.__getitem__ = MagicMock(return_value=collection)
    db.command = AsyncMock(return_value={"ok": 1})
    return db


# ─── App client fixture ───────────────────────────────────────────────────────

@pytest.fixture()
def test_client():
    """
    FastAPI TestClient with all I/O dependencies mocked at the call site.
    """
    # Force module imports before patching (resolves attribute path)
    import app.api.routes.health     # noqa: F401
    import app.api.routes.webhooks   # noqa: F401
    import app.api.routes.sync       # noqa: F401
    import app.core.database as db_module
    import app.core.redis as redis_module

    mock_collection = _make_mock_collection()
    mock_db = _make_mock_db(mock_collection)

    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)

    # Fake verify: just return the raw body, skip HMAC check
    async def _fake_verify(request):
        return await request.body()

    with (
        # Patch lifespan I/O so TestClient starts without real connections
        patch.object(db_module, "connect_to_mongo", new=AsyncMock()),
        patch.object(db_module, "close_mongo_connection", new=AsyncMock()),
        patch.object(redis_module, "init_redis", new=AsyncMock()),
        patch.object(redis_module, "close_redis", new=AsyncMock()),
        # Patch call sites in route modules
        patch("app.api.routes.webhooks.get_database", return_value=mock_db),
        patch("app.api.routes.webhooks.verify_shopify_webhook", new=_fake_verify),
        patch("app.api.routes.webhooks._enqueue_job", new=AsyncMock()),
        patch("app.api.routes.health.get_database", return_value=mock_db),
        patch("app.api.routes.health.get_redis", return_value=mock_redis),
        patch("app.api.routes.sync.get_database", return_value=mock_db),
    ):
        from app.main import create_app
        application = create_app()
        from fastapi.testclient import TestClient
        with TestClient(application, raise_server_exceptions=True) as client:
            yield client


# ─── Rate limiter fixtures ────────────────────────────────────────────────────

@pytest.fixture()
def mock_redis():
    """Fake async Redis client for rate limiter unit tests."""
    r = AsyncMock()
    r.script_load = AsyncMock(return_value="faksha1234")
    r.evalsha = AsyncMock(return_value="39.0")
    r.hmget = AsyncMock(return_value=[None, None])
    return r


@pytest.fixture()
def rate_limiter(mock_redis):
    from app.services.rate_limiter import RateLimiter
    return RateLimiter(mock_redis)


# ─── Transformer fixture ───────────────────────────────────────────────────────

@pytest.fixture()
def transformer():
    from app.services.transformer import TransformEngine
    return TransformEngine()
