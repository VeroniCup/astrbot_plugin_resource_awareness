import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from resource_state.core import ResourceState, Settings
from resource_state.memory import remember
from resource_state.source import QueryError, fetch_balance, parse_balance
from resource_state.storage import JsonStorage


def config(**changes):
    return Settings.from_config({"api_key": "test-secret", **changes})


def observation(value, available=True):
    return {"balance": str(value), "currency": "CNY", "available": available}


def payload(value="50.00", available=True):
    return {
        "is_available": available,
        "balance_infos": [
            {"currency": "USD", "total_balance": "7"},
            {"currency": "CNY", "total_balance": value},
        ],
    }


class MemoryStorage:
    def __init__(self):
        self.saved = None

    async def load(self):
        return copy.deepcopy(self.saved)

    async def save(self, value):
        self.saved = copy.deepcopy(value)


class BalanceTests(unittest.TestCase):
    def test_currency_selected_without_summing(self):
        self.assertEqual(parse_balance(payload(), "CNY")["balance"], "50.00")
        self.assertEqual(parse_balance(payload(), "USD")["balance"], "7")

    def test_insufficient_is_valid_observation(self):
        result = parse_balance(payload("0", False), "CNY")
        self.assertEqual(result["balance"], "0")
        self.assertFalse(result["available"])

    def test_reject_missing_duplicate_and_invalid_values(self):
        for data in (
            {},
            [],
            payload("NaN"),
            payload("Infinity"),
            payload(True),
            {"is_available": True, "balance_infos": []},
            {"is_available": True, "balance_infos": payload()["balance_infos"] * 2},
            payload(available="false"),
        ):
            with self.subTest(data=data), self.assertRaises(QueryError):
                parse_balance(data, "CNY")

    def test_configuration_rejects_bad_thresholds(self):
        for options in (
            {"thresholds": ["-1"]},
            {"hysteresis": "0"},
            {"significant_increase": "NaN"},
            {"currency": "EUR"},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                config(**options)

    def test_memory_scope_is_intersection(self):
        settings = config(allowed_sessions=["a"], memory_sessions=["a", "b"])
        self.assertEqual(settings.memory_sessions, ("a",))


class StateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 100000.0
        self.storage = MemoryStorage()
        self.fetch = AsyncMock(return_value=observation("50"))
        self.engine = ResourceState(config(), self.storage, self.fetch, lambda: self.now)

    async def test_refresh_coalesces_and_enforces_manual_rate_limit(self):
        await asyncio.gather(*(self.engine.refresh() for _ in range(10)))
        self.assertEqual(self.fetch.await_count, 1)
        self.now += 59
        self.assertFalse(await self.engine.refresh())
        self.now += 1
        self.assertTrue(await self.engine.refresh())
        self.assertEqual(self.fetch.await_count, 2)

    async def test_failure_keeps_last_value_and_expires_without_zero(self):
        await self.engine.refresh()
        self.now += 61
        self.fetch.side_effect = QueryError("authentication_failed")
        await self.engine.refresh()
        self.assertEqual(self.engine.state["snapshot"]["balance"], "50")
        self.assertIn("authentication_failed", self.engine.render())
        self.now += 2000
        rendered = self.engine.render(exact=True)
        self.assertIn("stale", rendered)
        self.assertNotIn("50 CNY", rendered)
        self.assertNotIn("balance: 0", rendered)

    async def test_no_key_never_calls_source(self):
        engine = ResourceState(config(api_key=""), self.storage, self.fetch, lambda: self.now)
        await engine.refresh()
        self.fetch.assert_not_awaited()
        self.assertEqual(engine.freshness(), "unknown")
        self.assertIn("not_configured", engine.render())

    async def test_threshold_hysteresis_and_significant_changes(self):
        self.engine.observe(observation("11"), self.now)
        self.assertEqual(self.engine.state["events"], [])
        for value in ("10", "11.9", "10.1", "12", "9", "50"):
            self.now += 60
            self.engine.observe(observation(value), self.now)
        kinds = [e["kind"] for e in self.engine.state["events"]]
        self.assertEqual(kinds.count("threshold_entered"), 2)
        # Recovery at 12 for threshold 10, then recovery at 50 for 10 and 30.
        self.assertEqual(kinds.count("threshold_recovered"), 3)
        self.assertEqual(kinds.count("balance_increased"), 1)
        self.assertIn("Historical change", self.engine.render())

    async def test_initial_low_is_baseline_then_availability_recovery(self):
        self.engine.observe(observation("0", False), self.now)
        self.assertEqual(self.engine.state["events"], [])
        self.engine.observe(observation("50", True), self.now + 60)
        kinds = [e["kind"] for e in self.engine.state["events"]]
        self.assertIn("availability_restored", kinds)
        self.assertNotIn("availability_lost", kinds)

    async def test_routine_consumption_visible_without_memory_event(self):
        self.engine.observe(observation("50"), self.now)
        self.now += 60
        self.engine.observe(observation("49.90"), self.now)
        self.assertEqual(self.engine.state["events"], [])
        self.assertIn("decreased", self.engine.render())
        self.assertNotIn("-0.10 CNY", self.engine.render())
        self.assertIn("-0.10 CNY", self.engine.render(exact=True))

    async def test_restart_and_changed_key(self):
        await self.engine.refresh()
        again = ResourceState(config(), self.storage, self.fetch, lambda: self.now)
        await again.load()
        self.assertEqual(again.state["snapshot"], self.engine.state["snapshot"])
        changed = ResourceState(config(api_key="another"), self.storage, self.fetch)
        await changed.load()
        self.assertIsNone(changed.state["snapshot"])
        self.assertNotIn("test-secret", json.dumps(self.storage.saved))

    async def test_memory_rate_dedup_and_expiry(self):
        self.engine.observe(observation("50"), self.now)
        self.now += 1
        self.engine.observe(observation("5"), self.now)
        events = self.engine.pending("a")
        self.assertEqual(len(events), 2)
        self.assertNotIn("threshold 10", self.engine.memory_text(events))
        self.assertIn("not current", self.engine.memory_text(events))
        await self.engine.mark_attempt("a")
        self.assertEqual(self.engine.pending("a"), [])
        self.now += 3601
        self.assertEqual(len(self.engine.pending("a")), 2)
        await self.engine.mark_delivered("a", events[-1]["id"])
        self.assertEqual(self.engine.pending("a"), [])
        self.assertEqual(len(self.engine.pending("b")), 2)
        self.now += 86401
        self.assertEqual(self.engine.pending("b"), [])

    async def test_event_retention_is_bounded(self):
        for i in range(200):
            self.engine.observe(observation("50" if i % 2 else "5"), self.now)
        self.assertLessEqual(len(self.engine.state["events"]), 128)

    async def test_clock_rollback_makes_snapshot_unknown(self):
        await self.engine.refresh()
        self.now -= 100
        self.assertEqual(self.engine.freshness(), "stale")

    async def test_atomic_storage_and_corruption_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            storage = JsonStorage(path)
            await storage.save(self.engine.state)
            self.assertEqual(await storage.load(), self.engine.state)
            self.assertFalse(path.with_suffix(".tmp").exists())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.write_text("invalid", encoding="utf-8")
            with self.assertRaises(ValueError):
                await storage.load()
            self.assertEqual(path.read_text(), "invalid")

    async def test_invalid_persisted_structure_rejected_before_use(self):
        await self.engine.refresh()
        self.storage.saved["low"] = []
        with self.assertRaises(ValueError):
            await ResourceState(config(), self.storage, self.fetch).load()
        self.assertIsInstance(self.storage.saved["low"], list)


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_response_and_no_credential_redirect(self):
        class Content:
            async def iter_chunked(self, size):
                body = json.dumps(payload()).encode()
                yield body[:10]
                yield body[10:]

        response = AsyncMock()
        response.status = 200
        response.content = Content()
        manager = AsyncMock()
        manager.__aenter__.return_value = response
        session = SimpleNamespace(get=unittest.mock.Mock(return_value=manager))
        result = await fetch_balance(session, "private-key", "CNY")
        self.assertEqual(result["balance"], "50.00")
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])
        response.status = 401
        with self.assertRaisesRegex(QueryError, "^authentication_failed$"):
            await fetch_balance(session, "private-key", "CNY")

    async def test_body_limit(self):
        class Content:
            async def iter_chunked(self, size):
                yield b"x" * 65537

        response = SimpleNamespace(status=200, content=Content())
        manager = AsyncMock()
        manager.__aenter__.return_value = response
        session = SimpleNamespace(get=unittest.mock.Mock(return_value=manager))
        with self.assertRaisesRegex(QueryError, "response_too_large"):
            await fetch_balance(session, "private-key", "CNY")


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def context(self, version="2.6.0", activated=True, result="已写入长期记忆。"):
        plugin = SimpleNamespace(remember_memory_tool=AsyncMock(return_value=result))
        metadata = SimpleNamespace(version=version, activated=activated, star_cls=plugin)
        return SimpleNamespace(get_registered_star=lambda _: metadata), plugin

    async def test_success_and_disabled_bridge(self):
        context, plugin = self.context()
        self.assertEqual(await remember(context, "event", "text"), "stored")
        plugin.remember_memory_tool.assert_awaited_once_with("event", "text")
        context, plugin = self.context(activated=False)
        self.assertEqual(await remember(context, "event", "text"), "unavailable")
        plugin.remember_memory_tool.assert_not_awaited()

    async def test_unknown_version_and_decline_are_not_success(self):
        context, plugin = self.context(version="3.0.0")
        self.assertEqual(await remember(context, "event", "text"), "unsupported_version")
        plugin.remember_memory_tool.assert_not_awaited()
        context, _ = self.context(result="长期记忆工具已禁用。")
        self.assertEqual(await remember(context, "event", "text"), "declined_or_failed")

    async def test_exception_does_not_expose_upstream_details(self):
        context, plugin = self.context()
        plugin.remember_memory_tool.side_effect = RuntimeError("secret upstream body")
        self.assertEqual(await remember(context, "event", "text"), "write_failed")
        missing = SimpleNamespace(get_registered_star=lambda _: None)
        self.assertEqual(await remember(missing, "event", "text"), "unavailable")


if __name__ == "__main__":
    unittest.main()
