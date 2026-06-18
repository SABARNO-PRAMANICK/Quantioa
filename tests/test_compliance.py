"""
Tests for compliance infrastructure.
"""

from __future__ import annotations

import time
import uuid

import pytest

from quantioa.compliance.kill_switch import KillSwitch
from quantioa.compliance.rate_monitor import RateMonitor


# ── Kill Switch Tests ────────────────────────────────────────────────────────


class TestKillSwitch:
    def setup_method(self):
        self.ks = KillSwitch()

    def test_initially_not_halted(self):
        assert self.ks.is_trading_halted() is False
        assert self.ks.get_halt_reason() is None

    def test_global_halt(self):
        self.ks.activate_global(reason="Market crash")
        assert self.ks.is_trading_halted() is True
        assert "GLOBAL" in self.ks.get_halt_reason()
        assert "Market crash" in self.ks.get_halt_reason()

        self.ks.deactivate_global()
        assert self.ks.is_trading_halted() is False

    def test_user_halt(self):
        uid = str(uuid.uuid4())
        other_uid = str(uuid.uuid4())

        self.ks.activate_user(uid, reason="Loss limit breach")
        assert self.ks.is_trading_halted(user_id=uid) is True
        assert self.ks.is_trading_halted(user_id=other_uid) is False
        assert self.ks.is_trading_halted() is False  # Global is fine

        self.ks.deactivate_user(uid)
        assert self.ks.is_trading_halted(user_id=uid) is False

    def test_algo_halt(self):
        self.ks.activate_algo("momentum_v1", reason="Anomalous behavior")
        assert self.ks.is_trading_halted(strategy_id="momentum_v1") is True
        assert self.ks.is_trading_halted(strategy_id="other_strat") is False

        self.ks.deactivate_algo("momentum_v1")
        assert self.ks.is_trading_halted(strategy_id="momentum_v1") is False

    def test_global_overrides_all(self):
        """Global halt should affect all users and algos."""
        uid = str(uuid.uuid4())
        self.ks.activate_global(reason="Maintenance")
        assert self.ks.is_trading_halted(user_id=uid) is True
        assert self.ks.is_trading_halted(strategy_id="any_strat") is True

    def test_status_report(self):
        uid = str(uuid.uuid4())
        self.ks.activate_global(reason="Test")
        self.ks.activate_user(uid, reason="Breach")
        self.ks.activate_algo("strat1", reason="Bug")

        status = self.ks.status()
        assert status["global_halt"] is True
        assert status["total_halts"] == 3
        assert uid in status["user_halts"]
        assert "strat1" in status["algo_halts"]


# ── Rate Monitor Tests ───────────────────────────────────────────────────────


class TestRateMonitor:
    def setup_method(self):
        self.monitor = RateMonitor(max_ops=5)  # Low limit for testing

    def test_normal_rate(self):
        uid = str(uuid.uuid4())
        assert self.monitor.check_and_record(uid) is True

    def test_exceeds_limit(self):
        uid = str(uuid.uuid4())
        # Place 5 orders (at limit)
        for _ in range(5):
            self.monitor.check_and_record(uid)

        # 6th should exceed
        result = self.monitor.check_and_record(uid)
        assert result is False

    def test_per_user_isolation(self):
        uid1 = str(uuid.uuid4())
        uid2 = str(uuid.uuid4())

        for _ in range(5):
            self.monitor.check_and_record(uid1)

        # User 2 should still be fine
        assert self.monitor.check_and_record(uid2) is True

    def test_stats(self):
        uid = str(uuid.uuid4())
        for _ in range(3):
            self.monitor.check_and_record(uid, strategy_id="strat_a")

        stats = self.monitor.get_user_stats(uid)
        assert stats["total_orders"] == 3
        assert stats["violations"] == 0

    def test_strategy_stats(self):
        uid = str(uuid.uuid4())
        self.monitor.check_and_record(uid, strategy_id="strat_x")
        self.monitor.check_and_record(uid, strategy_id="strat_x")

        stats = self.monitor.get_strategy_stats(uid, "strat_x")
        assert stats["total_orders"] == 2

    def test_approaching_limit(self):
        uid = str(uuid.uuid4())
        # 80% of 5 = 4
        for _ in range(4):
            self.monitor.check_and_record(uid)
        assert self.monitor.approaching_limit(uid) is True

    def test_reset_user(self):
        uid = str(uuid.uuid4())
        for _ in range(3):
            self.monitor.check_and_record(uid, strategy_id="s1")
        self.monitor.reset_user(uid)
        stats = self.monitor.get_user_stats(uid)
        assert stats["total_orders"] == 0

    def test_violations_tracked(self):
        uid = str(uuid.uuid4())
        for _ in range(7):  # 5 okay, 2 violations
            self.monitor.check_and_record(uid)
        stats = self.monitor.get_user_stats(uid)
        assert stats["violations"] == 2
