"""Shopify webhook HMAC-SHA256 signature verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging

from fastapi import HTTPException, Request

from app.core.config import settings

logger = logging.getLogger(__name__)


async def verify_shopify_webhook(request: Request) -> bytes:
    """
    Validate the ``X-Shopify-Hmac-SHA256`` header on incoming webhooks.

    Shopify signs the raw request body with the webhook secret using
    HMAC-SHA256 and base64-encodes the result.  We recompute the digest
    and use ``hmac.compare_digest`` (constant-time) to prevent timing attacks.

    Returns the raw body bytes so the caller does not need to read it twice.
    Raises ``HTTP 401`` if the signature is absent or invalid.
    """
    signature_header = request.headers.get("X-Shopify-Hmac-SHA256", "")
    body = await request.body()

    if not signature_header:
        logger.warning("Webhook received without HMAC header")
        raise HTTPException(status_code=401, detail="Missing webhook signature")

    computed_digest = hmac.new(
        settings.shopify_webhook_secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).digest()
    computed_b64 = base64.b64encode(computed_digest).decode("utf-8")

    if not hmac.compare_digest(computed_b64, signature_header):
        logger.warning("Webhook HMAC mismatch — possible replay or spoofing attempt")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    return body
