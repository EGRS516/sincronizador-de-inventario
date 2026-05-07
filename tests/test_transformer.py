"""
Unit tests for the YAML-driven TransformEngine.

All tests are pure Python — no network, no database, no Redis.
The TransformEngine reads YAML files from disk (mappings/), which is
acceptable since it's a pure file read with no side effects.
"""

from __future__ import annotations

import pytest

from app.services.transformer import (
    TRANSFORM_REGISTRY,
    TransformEngine,
    _resolve_field,
)


# ─── Transform function registry ──────────────────────────────────────────────

class TestTransformFunctions:

    def test_to_float_string(self):
        assert TRANSFORM_REGISTRY["to_float"]("123.45") == 123.45

    def test_to_float_integer(self):
        assert TRANSFORM_REGISTRY["to_float"](42) == 42.0

    def test_to_float_invalid_returns_none(self):
        assert TRANSFORM_REGISTRY["to_float"]("not_a_number") is None

    def test_to_float_none_returns_none(self):
        assert TRANSFORM_REGISTRY["to_float"](None) is None

    def test_to_int_string(self):
        assert TRANSFORM_REGISTRY["to_int"]("7") == 7

    def test_to_int_float_string_truncates(self):
        assert TRANSFORM_REGISTRY["to_int"]("3.9") == 3

    def test_to_str_integer(self):
        assert TRANSFORM_REGISTRY["to_str"](42) == "42"

    def test_to_str_none_returns_none(self):
        assert TRANSFORM_REGISTRY["to_str"](None) is None

    def test_bool_to_yes_no_true(self):
        assert TRANSFORM_REGISTRY["bool_to_yes_no"](True) == "YES"

    def test_bool_to_yes_no_false(self):
        assert TRANSFORM_REGISTRY["bool_to_yes_no"](False) == "NO"

    def test_bool_invert_true(self):
        assert TRANSFORM_REGISTRY["bool_invert"](True) is False

    def test_bool_invert_false(self):
        assert TRANSFORM_REGISTRY["bool_invert"](False) is True

    def test_strip_html_removes_tags(self):
        assert TRANSFORM_REGISTRY["strip_html"]("<p>Hello <b>World</b></p>") == "Hello World"

    def test_strip_html_decodes_entities(self):
        assert TRANSFORM_REGISTRY["strip_html"]("&amp; &lt;") == "& <"

    def test_strip_html_empty_string(self):
        assert TRANSFORM_REGISTRY["strip_html"]("") == ""

    def test_strip_html_none_returns_empty(self):
        assert TRANSFORM_REGISTRY["strip_html"](None) == ""

    def test_shopify_tags_to_hs_status_vip(self):
        assert TRANSFORM_REGISTRY["shopify_tags_to_hs_status"]("vip, loyal") == "CUSTOMER"

    def test_shopify_tags_to_hs_status_wholesale(self):
        assert TRANSFORM_REGISTRY["shopify_tags_to_hs_status"]("wholesale") == "CUSTOMER"

    def test_shopify_tags_to_hs_status_prospect(self):
        assert TRANSFORM_REGISTRY["shopify_tags_to_hs_status"]("prospect") == "IN_PROGRESS"

    def test_shopify_tags_to_hs_status_unknown_is_new(self):
        assert TRANSFORM_REGISTRY["shopify_tags_to_hs_status"]("random_tag") == "NEW"

    def test_shopify_tags_to_hs_status_empty(self):
        assert TRANSFORM_REGISTRY["shopify_tags_to_hs_status"]("") == "NEW"

    def test_shopify_tags_to_hs_status_none(self):
        assert TRANSFORM_REGISTRY["shopify_tags_to_hs_status"](None) == "NEW"

    def test_shopify_status_to_bool_active(self):
        assert TRANSFORM_REGISTRY["shopify_status_to_bool"]("active") is True

    def test_shopify_status_to_bool_archived(self):
        assert TRANSFORM_REGISTRY["shopify_status_to_bool"]("archived") is False

    def test_shopify_status_to_bool_draft(self):
        assert TRANSFORM_REGISTRY["shopify_status_to_bool"]("draft") is False

    def test_iso_to_timestamp_utc(self):
        # 2024-01-01T00:00:00Z → 1704067200000 ms
        assert TRANSFORM_REGISTRY["iso_to_timestamp"]("2024-01-01T00:00:00Z") == 1704067200000

    def test_iso_to_timestamp_invalid_returns_none(self):
        assert TRANSFORM_REGISTRY["iso_to_timestamp"]("not-a-date") is None

    def test_iso_to_timestamp_none_returns_none(self):
        assert TRANSFORM_REGISTRY["iso_to_timestamp"](None) is None

    def test_iso_to_date_extracts_date(self):
        assert TRANSFORM_REGISTRY["iso_to_date"]("2024-03-15T10:30:00Z") == "2024-03-15"

    def test_iso_to_date_none_returns_none(self):
        assert TRANSFORM_REGISTRY["iso_to_date"](None) is None

    def test_sum_refund_transactions(self):
        txns = [{"amount": "10.00"}, {"amount": "5.50"}, {"amount": "2.25"}]
        assert TRANSFORM_REGISTRY["sum_refund_transactions"](txns) == 17.75

    def test_sum_refund_transactions_empty_list(self):
        assert TRANSFORM_REGISTRY["sum_refund_transactions"]([]) == 0.0

    def test_sum_refund_transactions_not_a_list(self):
        assert TRANSFORM_REGISTRY["sum_refund_transactions"](None) == 0.0

    def test_sum_refund_transactions_bad_string(self):
        assert TRANSFORM_REGISTRY["sum_refund_transactions"]("bad") == 0.0


# ─── Field resolver ────────────────────────────────────────────────────────────

class TestResolveField:

    def test_top_level_field(self):
        assert _resolve_field({"email": "x@y.com"}, "email") == "x@y.com"

    def test_nested_two_levels(self):
        data = {"default_address": {"city": "Madrid"}}
        assert _resolve_field(data, "default_address.city") == "Madrid"

    def test_nested_three_levels(self):
        data = {"a": {"b": {"c": 42}}}
        assert _resolve_field(data, "a.b.c") == 42

    def test_array_index_zero(self):
        data = {"variants": [{"price": "9.99"}, {"price": "19.99"}]}
        assert _resolve_field(data, "variants.0.price") == "9.99"

    def test_array_index_one(self):
        data = {"variants": [{"price": "9.99"}, {"price": "19.99"}]}
        assert _resolve_field(data, "variants.1.price") == "19.99"

    def test_missing_top_level_returns_none(self):
        assert _resolve_field({}, "email") is None

    def test_missing_nested_key_returns_none(self):
        data = {"address": {"city": "Madrid"}}
        assert _resolve_field(data, "address.zip") is None

    def test_out_of_range_index_returns_none(self):
        data = {"variants": [{"price": "5.00"}]}
        assert _resolve_field(data, "variants.99.price") is None

    def test_none_intermediate_node_returns_none(self):
        assert _resolve_field({"default_address": None}, "default_address.city") is None

    def test_non_dict_leaf_returns_value(self):
        assert _resolve_field({"count": 7}, "count") == 7


# ─── TransformEngine — full pipeline (HubSpot) ────────────────────────────────

class TestTransformEngineHubSpot:
    """Full pipeline tests using real YAML files — no mocking needed."""

    def test_customers_create_maps_basic_fields(self, transformer):
        raw = {
            "id": 12345,
            "email": "ana@example.com",
            "first_name": "Ana",
            "last_name": "García",
            "phone": "+34600000000",
            "total_spent": "150.75",
            "accepts_marketing": True,
            "tags": "vip",
            "default_address": {"city": "Madrid", "country_code": "ES"},
        }
        result = transformer.transform("customers/create", "hubspot", raw)
        assert result.target_object == "contact"
        assert result.data["email"] == "ana@example.com"
        assert result.data["firstname"] == "Ana"
        assert result.data["lastname"] == "García"
        assert result.data["lifetimevalue"] == 150.75
        assert result.data["hs_marketable_status"] == "YES"
        assert result.data["hs_lead_status"] == "CUSTOMER"
        assert result.data["city"] == "Madrid"
        assert result.data["country"] == "ES"

    def test_customers_update_sets_upsert_key(self, transformer):
        raw = {"id": 1, "email": "a@b.com", "first_name": "X", "last_name": "Y",
               "total_spent": "0.00"}
        result = transformer.transform("customers/update", "hubspot", raw)
        assert result.upsert_key == "email"

    def test_product_create_converts_price_to_float(self, transformer):
        raw = {
            "id": 55, "title": "Camiseta Premium",
            "body_html": "<p>Calidad superior</p>", "vendor": "MarcaTop",
            "product_type": "Ropa",
            "variants": [{"id": 1, "price": "29.99", "inventory_quantity": 100}],
        }
        result = transformer.transform("products/create", "hubspot", raw)
        assert result.data["name"] == "Camiseta Premium"
        assert result.data["price"] == 29.99
        assert result.data["quantity_available"] == 100
        assert result.data["description"] == "Calidad superior"

    def test_product_create_strips_html_from_description(self, transformer):
        raw = {
            "id": 1, "title": "Test",
            "body_html": "<h1>Title</h1><p>Body &amp; more</p>",
            "variants": [{"id": 1, "price": "10.00", "inventory_quantity": 5}],
        }
        result = transformer.transform("products/create", "hubspot", raw)
        assert "<" not in result.data["description"]
        assert "Body & more" in result.data["description"]

    def test_orders_create_sets_stage(self, transformer):
        raw = {
            "id": 1001, "name": "#1001", "total_price": "89.50",
            "currency": "EUR",
            "customer": {"email": "buyer@example.com"},
            "created_at": "2024-06-01T12:00:00Z",
        }
        result = transformer.transform("orders/create", "hubspot", raw)
        assert result.stage == "appointmentscheduled"
        assert result.data["amount"] == 89.50
        assert result.data["dealname"] == "#1001"
        assert result.data["deal_currency_code"] == "EUR"

    def test_orders_cancelled_maps_to_closedlost(self, transformer):
        raw = {"id": 1001, "name": "#1001"}
        result = transformer.transform("orders/cancelled", "hubspot", raw)
        assert result.stage == "closedlost"

    def test_orders_fulfilled_maps_to_closedwon(self, transformer):
        raw = {"id": 1001, "name": "#1001", "fulfilled_at": "2024-06-02T15:00:00Z"}
        result = transformer.transform("orders/fulfilled", "hubspot", raw)
        assert result.stage == "closedwon"
        assert result.data.get("closedate") is not None

    def test_refund_sums_all_transaction_amounts(self, transformer):
        raw = {
            "id": 77, "order_id": 1001,
            "transactions": [{"id": 1, "amount": "20.00"}, {"id": 2, "amount": "5.00"}],
        }
        result = transformer.transform("refunds/create", "hubspot", raw)
        assert result.data["refund_amount"] == 25.0
        assert result.action == "adjust_value"

    def test_checkout_update_maps_abandoned_cart(self, transformer):
        raw = {
            "id": "abc123", "email": "lost@example.com", "total_price": "45.00",
            "billing_address": {
                "first_name": "Juan", "last_name": "Pérez", "phone": "+34611111111"
            },
        }
        result = transformer.transform("checkouts/update", "hubspot", raw)
        assert result.data["email"] == "lost@example.com"
        assert result.data["firstname"] == "Juan"
        assert result.data["hs_predictedrevenue"] == 45.0

    def test_products_delete_is_archive_action(self, transformer):
        result = transformer.transform("products/delete", "hubspot", {"id": 55})
        assert result.action == "archive"
        assert result.data["hs_product_id"] == "55"

    def test_unsupported_event_raises_value_error(self, transformer):
        with pytest.raises(ValueError, match="No mapping defined"):
            transformer.transform("unknown/event", "hubspot", {})


# ─── TransformEngine — full pipeline (Salesforce) ─────────────────────────────

class TestTransformEngineSalesforce:

    def test_customers_create_maps_to_contact(self, transformer):
        raw = {
            "id": 99, "email": "carlos@example.com",
            "first_name": "Carlos", "last_name": "López",
            "total_spent": "300.00", "accepts_marketing": False,
        }
        result = transformer.transform("customers/create", "salesforce", raw)
        assert result.target_object == "Contact"
        assert result.data["Email"] == "carlos@example.com"
        assert result.data["Lifetime_Value__c"] == 300.0
        assert result.data["HasOptedOutOfEmail"] is True   # bool_invert(False) = True
        assert result.data["Shopify_Customer_ID__c"] == "99"

    def test_customers_update_sets_upsert_key(self, transformer):
        raw = {"id": 42, "email": "a@b.com", "first_name": "X", "last_name": "Y",
               "total_spent": "50.00"}
        result = transformer.transform("customers/update", "salesforce", raw)
        assert result.upsert_key == "Shopify_Customer_ID__c"
        assert result.data["Shopify_Customer_ID__c"] == "42"

    def test_orders_create_maps_to_opportunity(self, transformer):
        raw = {
            "id": 555, "name": "#555", "total_price": "199.99",
            "currency": "USD",
            "customer": {"email": "buyer@sf.com"},
            "created_at": "2024-09-01T00:00:00Z",
        }
        result = transformer.transform("orders/create", "salesforce", raw)
        assert result.target_object == "Opportunity"
        assert result.stage == "Prospecting"
        assert result.data["Amount"] == 199.99
        assert result.data["Shopify_Order_ID__c"] == "555"

    def test_orders_cancelled_stage_closed_lost(self, transformer):
        raw = {"id": 1, "name": "#1"}
        result = transformer.transform("orders/cancelled", "salesforce", raw)
        assert result.stage == "Closed Lost"

    def test_orders_fulfilled_stage_closed_won(self, transformer):
        raw = {"id": 1, "name": "#1"}
        result = transformer.transform("orders/fulfilled", "salesforce", raw)
        assert result.stage == "Closed Won"

    def test_products_delete_archive_action(self, transformer):
        result = transformer.transform("products/delete", "salesforce", {"id": 9})
        assert result.action == "archive"
        assert result.data["Shopify_Product_ID__c"] == "9"

    def test_checkout_update_maps_to_lead(self, transformer):
        raw = {
            "id": "tok_abc", "email": "lead@sf.com", "total_price": "80.00",
            "billing_address": {"first_name": "Laura", "last_name": "Gómez"},
        }
        result = transformer.transform("checkouts/update", "salesforce", raw)
        assert result.target_object == "Lead"
        assert result.data["Email"] == "lead@sf.com"
        assert result.data["AnnualRevenue"] == 80.0
