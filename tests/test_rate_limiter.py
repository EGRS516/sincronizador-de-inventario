"""
Unit tests for the token-bucket RateLimiter.

All tests are pure unit tests — Redis is mocked with AsyncMock.
We test the math and flow logic without any real network connections.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.services.rate_limiter import BUCKET_CONFIGS, RateLimiter, RateLimitExceeded


class TestBucketConfigs:
    """Verify the pre-configured bucket parameters are sane."""

    def test_all_services_have_configs(self):
        for service in ("shopify", "hubspot", "salesforce"):
            assert service in BUCKET_CONFIGS

    def test_shopify_bucket_defaults(self):
        cfg = BUCKET_CONFIGS["shopify"]
        assert cfg.capacity == 40
        assert cfg.refill_rate == 2.0
        assert cfg.max_wait_s > 0

    def test_hubspot_bucket_defaults(self):
        cfg = BUCKET_CONFIGS["hubspot"]
        assert cfg.capacity == 100
        assert cfg.refill_rate > 0

    def test_all_capacities_positive(self):
        for name, cfg in BUCKET_CONFIGS.items():
            assert cfg.capacity > 0, f"{name} capacity must be > 0"
            assert cfg.refill_rate > 0, f"{name} refill_rate must be > 0"
            assert cfg.max_wait_s > 0, f"{name} max_wait_s must be > 0"


class TestRateLimiterAcquire:
    """Test RateLimiter.acquire() logic with mocked Redis."""

    @pytest.mark.asyncio
    async def test_acquire_succeeds_when_tokens_available(self, mock_redis):
        """evalsha returns positive float → allowed, no sleep."""
        mock_redis.evalsha = AsyncMock(return_value="39.0")
        limiter = RateLimiter(mock_redis)

        # Should complete without raising or sleeping
        await limiter.acquire("shopify")
        mock_redis.evalsha.assert_called_once()

    @pytest.mark.asyncio
    async def test_acquire_sleeps_then_succeeds(self, mock_redis):
        """evalsha returns negative (throttled) on first call, positive on second."""
        # First call: throttled for 50 ms; second call: allowed
        mock_redis.evalsha = AsyncMock(side_effect=["-50", "38.0"])

        limiter = RateLimiter(mock_redis)

        with patch("asyncio.sleep", new=AsyncMock()) as mock_sleep:
            await limiter.acquire("shopify")

        mock_sleep.assert_called_once_with(pytest.approx(0.05, abs=1e-3))
        assert mock_redis.evalsha.call_count == 2

    @pytest.mark.asyncio
    async def test_acquire_raises_when_max_wait_exceeded(self, mock_redis):
        """If throttle wait exceeds max_wait_s the limiter raises RateLimitExceeded."""
        # Return a wait of 9999 seconds (way over any max_wait_s)
        mock_redis.evalsha = AsyncMock(return_value="-9999000")

        limiter = RateLimiter(mock_redis)

        with pytest.raises(RateLimitExceeded):
            await limiter.acquire("shopify")

    @pytest.mark.asyncio
    async def test_acquire_unknown_service_raises_key_error(self, mock_redis):
        limiter = RateLimiter(mock_redis)
        with pytest.raises(KeyError):
            await limiter.acquire("unknown_service")

    @pytest.mark.asyncio
    async def test_script_sha_cached_after_first_load(self, mock_redis):
        """Script SHA is loaded once and reused on subsequent calls."""
        mock_redis.evalsha = AsyncMock(return_value="40.0")
        limiter = RateLimiter(mock_redis)

        await limiter.acquire("hubspot")
        await limiter.acquire("hubspot")

        # script_load should only be called once
        assert mock_redis.script_load.call_count == 1

    @pytest.mark.asyncio
    async def test_acquire_with_cost_greater_than_one(self, mock_redis):
        """Acquire should pass the cost parameter correctly to evalsha."""
        mock_redis.evalsha = AsyncMock(return_value="35.0")
        limiter = RateLimiter(mock_redis)

        await limiter.acquire("shopify", cost=5.0)

        call_args = mock_redis.evalsha.call_args
        # ARGV[3] is cost — it's the 5th positional arg (sha, 1, key, cap, rate, cost, now)
        assert 5.0 in call_args.args


class TestRateLimiterGetBucketState:
    """Test the monitoring endpoint helper."""

    @pytest.mark.asyncio
    async def test_returns_capacity_when_bucket_uninitialised(self, mock_redis):
        """hmget returns [None, None] → default to full capacity."""
        mock_redis.hmget = AsyncMock(return_value=[None, None])
        limiter = RateLimiter(mock_redis)

        state = await limiter.get_bucket_state("shopify")

        assert state["tokens"] == BUCKET_CONFIGS["shopify"].capacity
        assert state["capacity"] == BUCKET_CONFIGS["shopify"].capacity
        assert state["refill_rate"] == BUCKET_CONFIGS["shopify"].refill_rate

    @pytest.mark.asyncio
    async def test_returns_current_tokens_when_bucket_exists(self, mock_redis):
        mock_redis.hmget = AsyncMock(return_value=["25.5", "1700000000.0"])
        limiter = RateLimiter(mock_redis)

        state = await limiter.get_bucket_state("hubspot")

        assert state["tokens"] == 25.5
        assert state["last_refill"] == 1700000000.0
