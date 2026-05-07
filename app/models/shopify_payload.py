"""Pydantic models for all Shopify webhook payloads (11 event types)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field


# ─── Shared sub-models ────────────────────────────────────────────────────────

class ShopifyAddress(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    address1: str | None = None
    city: str | None = None
    province: str | None = None
    country: str | None = None
    country_code: str | None = None
    zip: str | None = None
    phone: str | None = None
    company: str | None = None

    model_config = {"extra": "allow"}


class ShopifyVariant(BaseModel):
    id: int
    title: str | None = None
    price: str = "0.00"
    sku: str | None = None
    inventory_quantity: int = 0
    compare_at_price: str | None = None
    weight: float | None = None
    weight_unit: str | None = None

    model_config = {"extra": "allow"}


class ShopifyLineItem(BaseModel):
    id: int
    title: str | None = None
    quantity: int = 1
    price: str = "0.00"
    sku: str | None = None
    variant_id: int | None = None
    product_id: int | None = None

    model_config = {"extra": "allow"}


class ShopifyTransaction(BaseModel):
    id: int
    amount: str = "0.00"
    currency: str = "USD"
    kind: str | None = None  # "refund", "sale", etc.
    status: str | None = None

    model_config = {"extra": "allow"}


# ─── Customer events ──────────────────────────────────────────────────────────

class ShopifyCustomerPayload(BaseModel):
    """Shared model for customers/create and customers/update."""

    id: int
    email: EmailStr | None = None
    first_name: str | None = None
    last_name: str | None = None
    phone: str | None = None
    tags: str = ""
    total_spent: str = "0.00"
    orders_count: int = 0
    accepts_marketing: bool = False
    default_address: ShopifyAddress | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"extra": "allow"}


# ─── Product events ───────────────────────────────────────────────────────────

class ShopifyProductPayload(BaseModel):
    """Shared model for products/create, products/update, products/delete."""

    id: int
    title: str | None = None
    body_html: str | None = None
    vendor: str | None = None
    product_type: str | None = None
    tags: str = ""
    status: str = "active"
    variants: list[ShopifyVariant] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"extra": "allow"}


# ─── Order events ─────────────────────────────────────────────────────────────

class ShopifyCustomerSummary(BaseModel):
    id: int | None = None
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None

    model_config = {"extra": "allow"}


class ShopifyOrderPayload(BaseModel):
    """Shared model for orders/create, orders/updated, orders/cancelled, orders/fulfilled."""

    id: int
    name: str | None = None          # e.g. "#1001"
    email: str | None = None
    total_price: str = "0.00"
    subtotal_price: str = "0.00"
    total_tax: str = "0.00"
    currency: str = "USD"
    financial_status: str | None = None
    fulfillment_status: str | None = None
    line_items: list[ShopifyLineItem] = Field(default_factory=list)
    customer: ShopifyCustomerSummary | None = None
    billing_address: ShopifyAddress | None = None
    shipping_address: ShopifyAddress | None = None
    cancelled_at: datetime | None = None
    fulfilled_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"extra": "allow"}


# ─── Refund events ────────────────────────────────────────────────────────────

class ShopifyRefundPayload(BaseModel):
    """Model for refunds/create."""

    id: int
    order_id: int
    note: str | None = None
    transactions: list[ShopifyTransaction] = Field(default_factory=list)
    created_at: datetime | None = None

    model_config = {"extra": "allow"}


# ─── Checkout events ──────────────────────────────────────────────────────────

class ShopifyCheckoutPayload(BaseModel):
    """Model for checkouts/update (abandoned cart tracking)."""

    id: str | int  # Shopify uses a token string for checkout IDs
    email: str | None = None
    total_price: str = "0.00"
    currency: str = "USD"
    line_items: list[ShopifyLineItem] = Field(default_factory=list)
    billing_address: ShopifyAddress | None = None
    abandoned_checkout_url: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"extra": "allow"}


# ─── Discriminated payload union ──────────────────────────────────────────────

# Maps Shopify event_type → the Pydantic model that parses its payload
EVENT_PAYLOAD_MAP: dict[str, type[BaseModel]] = {
    "customers/create":   ShopifyCustomerPayload,
    "customers/update":   ShopifyCustomerPayload,
    "products/create":    ShopifyProductPayload,
    "products/update":    ShopifyProductPayload,
    "products/delete":    ShopifyProductPayload,
    "orders/create":      ShopifyOrderPayload,
    "orders/updated":     ShopifyOrderPayload,
    "orders/cancelled":   ShopifyOrderPayload,
    "orders/fulfilled":   ShopifyOrderPayload,
    "refunds/create":     ShopifyRefundPayload,
    "checkouts/update":   ShopifyCheckoutPayload,
}

SUPPORTED_EVENTS: set[str] = set(EVENT_PAYLOAD_MAP.keys())


def parse_shopify_payload(event_type: str, raw: dict[str, Any]) -> BaseModel:
    """Parse a raw Shopify webhook body into the appropriate typed model."""
    model_cls = EVENT_PAYLOAD_MAP.get(event_type)
    if model_cls is None:
        raise ValueError(f"Unsupported Shopify event: {event_type!r}")
    return model_cls.model_validate(raw)
