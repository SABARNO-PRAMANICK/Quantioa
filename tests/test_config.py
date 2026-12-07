"""
Unit tests for the config module.

Tests: UserLimits, Settings defaults, environment variable override.
"""

import pytest

from quantioa.config import UserLimits, Settings


class TestUserLimits:
    def test_get_limits(self):
        limits = UserLimits.get()
        assert limits["live_trading"] is True
        assert limits["max_strategies"] == 10
        assert limits["llm_calls_per_day"] == 5_000
        assert limits["max_concurrent_positions"] == 10


class TestSettingsDefaults:
    def test_default_ai_model(self):
        s = Settings()
        assert s.ai_model in ("moonshotai/kimi-k2.5", "alpha-generator-primary", "alpha-generator")

    def test_default_perplexity_model(self):
        s = Settings()
        assert s.perplexity_model == "perplexity/sonar-pro"

    def test_default_redis_url(self):
        s = Settings()
        assert s.redis_url == "redis://localhost:6379/0"

    def test_default_kafka_bootstrap_servers(self):
        s = Settings()
        assert s.kafka_bootstrap_servers in ("localhost:9092", "localhost:9093")

    def test_default_risk_params(self):
        s = Settings()
        assert s.default_stop_loss_pct == 2.0
        assert s.max_daily_loss_pct == 2.0

    def test_default_kelly_fraction(self):
        s = Settings()
        assert 0 < s.default_kelly_fraction <= 1.0
