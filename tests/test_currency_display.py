"""Currency metadata migration and command-only local formatting."""

import copy
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from resource_state.accounts import Accounts
from resource_state.display import admin_summary, local_timestamp, money
from resource_state.providers import parse_resources, query


class CurrencyTests(unittest.TestCase):
    def parse(self, base=None, **fields):
        return parse_resources("minimax", {"available_amount": "47.00", **fields}, base_url=base)[
            "balance:account_currency"
        ]

    def test_official_regions_and_legacy_china_host(self):
        for host, unit in (
            ("api.minimax.cn", "CNY"),
            ("api.minimaxi.com", "CNY"),
            ("api.minimax.io", "USD"),
        ):
            result = self.parse("https://" + host + "/v1")
            self.assertEqual(result["currency"], unit)
            self.assertEqual(result["currency_source"], "region")
            self.assertEqual(result["balance"], "47.00")

    def test_explicit_valid_currency_wins_over_region(self):
        for field, value, unit in (
            ("currency", "USD", "USD"),
            ("currency_code", " cny ", "CNY"),
            ("currency", "RMB", "CNY"),
        ):
            result = self.parse("https://api.minimax.cn", **{field: value})
            self.assertEqual(result["currency"], unit)
            self.assertEqual(result["currency_source"], "api")

    def test_untrusted_missing_and_conflicting_currency_remain_unknown(self):
        for base in (
            None,
            "https://api.minimax.cn.evil.test",
            "http://api.minimax.cn",
            "https://key@api.minimax.cn",
            "https://api.minimax.io:443",
        ):
            self.assertEqual(self.parse(base)["currency"], "account_currency")
        for fields in (
            {"currency": "EUR"},
            {"currency": False},
            {"currency": []},
            {"currency": "CNY", "currency_code": "USD"},
        ):
            self.assertEqual(
                self.parse("https://api.minimax.cn", **fields)["currency"], "account_currency"
            )
        self.assertEqual(self.parse("https://api.minimax.io", currency=None)["currency"], "USD")


class DisplayTests(unittest.TestCase):
    def test_money_symbols_padding_precision_negative_and_unknown(self):
        for value, unit, expected in (
            ("47", "CNY", "¥47.00 (CNY)"),
            ("14.4700", "USD", "$14.47 (USD)"),
            ("0.000123", "CNY", "¥0.000123 (CNY)"),
            ("-1.2", "USD", "$-1.20 (USD)"),
            ("1", "CA", "1.00 CA"),
            ("9", "account_currency", "9.00（币种未知）"),
        ):
            self.assertEqual(money(value, unit), expected)

    def test_display_override_dst_and_non_hour_offset(self):
        value = datetime(2026, 11, 30, 15, 32, 32, tzinfo=UTC).timestamp()
        self.assertEqual(
            local_timestamp(value, ZoneInfo("Asia/Shanghai")), "2026-11-30 23:32:32 (UTC+8)"
        )
        self.assertEqual(
            local_timestamp(value, ZoneInfo("Asia/Kolkata")), "2026-11-30 21:02:32 (UTC+5:30)"
        )
        self.assertTrue(local_timestamp(value, ZoneInfo("America/New_York")).endswith("(UTC-5)"))
        summer = datetime(2026, 7, 1, 12, tzinfo=UTC).timestamp()
        self.assertIn("13:00:00 (UTC+1)", local_timestamp(summer, ZoneInfo("Europe/London")))

    @unittest.skipUnless(hasattr(time, "tzset"), "requires POSIX host timezone override")
    def test_default_uses_host_timezone_at_observation_time(self):
        try:
            with patch.dict(os.environ, {"TZ": "Europe/London"}):
                time.tzset()
                summer = datetime(2026, 7, 1, 12, tzinfo=UTC).timestamp()
                self.assertIn("13:00:00 (UTC+1)", local_timestamp(summer))
        finally:
            time.tzset()


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.now = datetime(2026, 11, 30, 15, 32, 32, tzinfo=UTC).timestamp()
        self.config = {"detail": "exact", "memory_sessions": ["s"], "allowed_sessions": ["s"]}
        self.accounts = Accounts(
            self.config, SimpleNamespace(), None, self.directory, lambda: self.now
        )
        self.identity = await self.accounts.add("cash", "https://api.minimax.cn", "sk-api-fake", {})
        self.engine = await self.accounts.engine(
            self.identity, "balance:account_currency", "account_currency"
        )

    async def test_currency_resolution_preserves_history_cursor_and_no_false_change(self):
        old = self.engine
        old.observe(
            {"balance": "50", "currency": "account_currency", "available": None}, self.now - 60
        )
        old.observe({"balance": "5", "currency": "account_currency", "available": None}, self.now)
        await old.mark_delivered("s", old.state["sequence"])
        before = copy.deepcopy(old.state)
        self.now += 60
        result = parse_resources(
            "minimax", {"available_amount": "5"}, base_url="https://api.minimax.cn"
        )
        with patch("resource_state.accounts.query", new=AsyncMock(return_value=result)):
            self.assertEqual(await self.accounts.refresh(self.identity, True), "refreshed")
        current = self.accounts.items[self.identity]["engines"]["balance:account_currency"]
        self.assertIs(current, old)
        self.assertEqual(current.state["events"], before["events"])
        self.assertEqual(current.state["deliveries"], before["deliveries"])
        self.assertEqual(current.state["low"], before["low"])
        self.assertEqual(current.state["snapshot"]["delta"], "0")
        self.assertEqual(current.settings.currency, "CNY")
        self.assertEqual(current.state["unit"], "CNY")
        self.accounts.update_labels()
        self.assertIn("余额 CNY", current.memory_text(current.state["events"]))
        self.assertIn("threshold 10 CNY", current.memory_text(current.state["events"]))
        self.assertIn("+00:00", current.memory_text(current.state["events"]))
        self.assertIn("按官方区域推断", current.memory_text(current.state["events"]))
        self.assertIn("5 CNY", self.accounts.render([self.identity]))
        restart = Accounts(self.config, SimpleNamespace(), None, self.directory, lambda: self.now)
        await restart.add("cash", "https://api.minimax.cn", "sk-api-fake", {})
        engine = restart.items[self.identity]["engines"]["balance:account_currency"]
        self.assertEqual(engine.settings.currency, "CNY")
        self.assertEqual(engine.state["deliveries"], before["deliveries"])
        self.assertEqual(len(restart.items[self.identity]["engines"]), 1)

    async def test_changed_known_currency_is_new_baseline_without_false_events(self):
        first = await self.accounts.engine(self.identity, "balance:account_currency", "CNY")
        first.observe({"balance": "5", "currency": "CNY", "available": None}, self.now)
        second = await self.accounts.engine(self.identity, "balance:account_currency", "USD")
        second.observe({"balance": "500", "currency": "USD", "available": None}, self.now + 1)
        self.assertEqual(second.state["events"], [])
        self.assertNotIn("delta", second.state["snapshot"])

    async def test_timezone_is_presentation_only_invalid_falls_back_and_cache_is_concise(self):
        self.engine.observe(
            {"balance": "47", "currency": "account_currency", "available": None}, self.now
        )
        before = copy.deepcopy(self.engine.state)
        self.config["display_timezone"] = "Asia/Shanghai"
        text = admin_summary(
            self.accounts,
            [self.identity],
            memory_status="disabled",
            outcomes={self.identity: "cached"},
        )
        self.assertIn("2026-11-30 23:32:32 (UTC+8)", text)
        self.assertIn("币种未知", text)
        self.assertNotIn("记忆联动", text)
        self.assertEqual(text.count("刷新间隔至少60秒"), 1)
        self.assertNotIn("不合计", text)
        self.assertEqual(self.engine.state, before)
        self.config["display_timezone"] = "invalid/timezone"
        self.assertIn("显示时区无效", admin_summary(self.accounts, [self.identity]))

    async def test_default_follows_astrbot_timezone_before_system_timezone(self):
        self.engine.observe(
            {"balance": "47", "currency": "account_currency", "available": None}, self.now
        )
        self.accounts.context.get_config = lambda: {"timezone": "Asia/Shanghai"}
        self.assertIn("23:32:32 (UTC+8)", admin_summary(self.accounts, [self.identity]))
        self.config["display_timezone"] = "Europe/London"
        self.assertIn("15:32:32 (UTC+0)", admin_summary(self.accounts, [self.identity]))
        self.config["display_timezone"] = "invalid/timezone"
        self.assertIn("23:32:32 (UTC+8)", admin_summary(self.accounts, [self.identity]))

    async def test_transport_passes_verified_origin_to_parser(self):
        class Content:
            async def iter_chunked(self, size):
                yield b'{"available_amount":"47.00"}'

        manager = AsyncMock()
        manager.__aenter__.return_value = SimpleNamespace(status=200, content=Content())
        session = SimpleNamespace(get=lambda *a, **k: manager)
        result = await query(
            session, "https://api.minimax.cn/account/query_balance", "sk-api-fake", "minimax"
        )
        self.assertEqual(result["balance:account_currency"]["currency"], "CNY")
