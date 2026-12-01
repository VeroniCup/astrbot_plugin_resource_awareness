import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from resource_state.accounts import Accounts
from resource_state.core import ResourceState, Settings
from resource_state.providers import endpoint, parse_resources, query, recognize
from resource_state.source import QueryError
from resource_state.storage import JsonStorage


def quota(percent=40, end=200000000, status=1):
    return {
        "model_remains": [
            {
                "model_name": "general",
                "start_time": 100000000,
                "end_time": end,
                "weekly_start_time": 100000000,
                "weekly_end_time": 800000000,
                "current_interval_total_count": 100,
                "current_weekly_total_count": 1000,
                "current_interval_usage_count": 99,
                "current_weekly_usage_count": 500,
                "current_interval_remaining_percent": percent,
                "current_interval_status": status,
            }
        ]
    }


class ProviderTests(unittest.TestCase):
    def test_recognition_rejects_credentials_port_query_and_suffix(self):
        for host in (
            "http://api.deepseek.com",
            "https://api.deepseek.com.evil.test",
            "https://key@api.deepseek.com",
            "https://api.deepseek.com:443",
            "https://api.deepseek.com/v1?key=x",
            "https://api.deepseek.com/evil",
        ):
            self.assertIsNone(recognize(host))
        self.assertEqual(recognize("https://api.minimaxi.com/anthropic/v1"), "minimax")

    def test_minimax_regions_and_key_kinds(self):
        for host in ("api.minimax.cn", "api.minimaxi.com", "api.minimax.io"):
            self.assertEqual(
                endpoint(f"https://{host}/v1", "sk-api-test")[1],
                f"https://{host}/account/query_balance",
            )
            self.assertEqual(
                endpoint(f"https://{host}", "subscription")[1],
                f"https://{host}/v1/token_plan/remains",
            )
            self.assertTrue(
                endpoint(f"https://{host}", "sk-api-test", "quota")[1].endswith(
                    "/token_plan/remains"
                )
            )

    def test_minimax_money_is_not_quota_or_inferred_currency(self):
        resources = parse_resources(
            "minimax", {"available_amount": "98.20", "base_resp": {"status_code": 0}}
        )
        self.assertEqual(resources["balance:account_currency"]["balance"], "98.20")
        self.assertEqual(resources["balance:account_currency"]["kind"], "money")

    def test_quota_uses_reported_percentage_not_ambiguous_usage_count(self):
        resources = parse_resources("minimax", quota())
        self.assertEqual(resources["quota:general:interval"]["balance"], "40")
        self.assertIsNone(resources["quota:general:weekly"]["balance"])
        self.assertEqual(resources["quota:general:interval"]["currency"], "percent")

    def test_quota_unlimited_and_not_in_plan_do_not_fake_zero_or_full(self):
        data = quota(status=3)
        self.assertIsNone(parse_resources("minimax", data)["quota:general:interval"]["balance"])
        data["model_remains"][0].update(
            current_interval_total_count=0, current_weekly_total_count=0, current_weekly_status=3
        )
        row = parse_resources("minimax", data)["quota:general:interval"]
        self.assertFalse(row["available"])
        self.assertEqual(row["quota_status"], "not_in_plan")

    def test_exhausted_status_does_not_report_positive_available_quota(self):
        row = parse_resources("minimax", quota(100, status=2))["quota:general:interval"]
        self.assertFalse(row["available"])
        self.assertIsNone(row["balance"])

    def test_currency_separation_and_missing_data(self):
        data = {
            "is_available": True,
            "balance_infos": [
                {"currency": "CNY", "total_balance": "3"},
                {"currency": "USD", "total_balance": "4"},
            ],
        }
        self.assertEqual(set(parse_resources("deepseek", data)), {"balance:CNY", "balance:USD"})
        with self.assertRaises(QueryError):
            parse_resources("minimax", {"available_amount": "NaN"})
        with self.assertRaises(QueryError):
            parse_resources("moonshot", {"code": 0, "status": True, "data": {}})

    def test_chatanywhere_and_moonshot_report_direct_fields(self):
        self.assertEqual(
            parse_resources("chatanywhere", {"balanceTotal": 30, "balanceUsed": 20})["balance:CA"][
                "balance"
            ],
            "30",
        )
        self.assertEqual(
            parse_resources(
                "moonshot", {"code": 0, "status": True, "data": {"available_balance": 9}}
            )["balance:CNY"]["balance"],
            "9",
        )

    def test_siliconcloud_retired_endpoint_is_explicit(self):
        with self.assertRaisesRegex(QueryError, "endpoint_retired"):
            endpoint("https://api.siliconflow.cn/v1", "key")


class AccountTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.now = 120000
        self.context = SimpleNamespace()
        self.accounts = Accounts({}, self.context, None, self.path, lambda: self.now)

    async def add(self, name="one", key="key", **policy):
        return await self.accounts.add(name, "https://api.deepseek.com/v1", key, policy)

    async def test_duplicate_accounts_share_one_request_and_different_keys_do_not(self):
        first = await self.add()
        second = await self.add("two")
        third = await self.add("three", "another")
        self.assertEqual(first, second)
        self.assertNotEqual(first, third)
        with patch(
            "resource_state.accounts.query",
            new=AsyncMock(
                return_value={
                    "balance:CNY": {"balance": "50", "currency": "CNY", "available": True}
                }
            ),
        ) as fetch:
            await self.accounts.refresh(first, True)
            await self.accounts.refresh(second, True)
            await self.accounts.refresh(third, True)
            self.assertEqual(fetch.await_count, 2)
        self.assertEqual(len(self.accounts.selected(None, True)), 2)

    async def test_credentials_are_not_obtained_for_untrusted_provider(self):
        get_key = Mock(return_value="secret")
        provider = SimpleNamespace(
            provider_config={"id": "untrusted", "api_base": "https://example.org"},
            get_current_key=get_key,
        )
        await self.accounts.provider(provider)
        get_key.assert_not_called()
        self.assertEqual(self.accounts.errors["untrusted"], "unsupported_provider")

    async def test_active_provider_and_key_rotation_do_not_reuse_old_account(self):
        provider = SimpleNamespace(
            provider_config={"id": "active", "api_base": "https://api.deepseek.com/v1"},
            get_current_key=Mock(return_value="old-key"),
        )
        self.context.get_using_provider_async = AsyncMock(return_value=provider)
        event = SimpleNamespace(unified_msg_origin="test:FriendMessage:user")
        self.assertEqual(await self.accounts.active(event), "active")
        old = self.accounts.aliases["active"]
        provider.get_current_key.return_value = "new-key"
        await self.accounts.active(event)
        self.assertNotEqual(old, self.accounts.aliases["active"])
        provider.provider_config["api_base"] = "https://untrusted.example"
        await self.accounts.active(event)
        self.assertNotIn("active", self.accounts.aliases)

    async def test_state_and_resource_rules_are_independent(self):
        identity = await self.add(
            resource_rules=[{"resource": "balance:USD", "thresholds": ["1"], "poll_seconds": 120}]
        )
        cny = await self.accounts.engine(identity, "balance:CNY", "CNY")
        usd = await self.accounts.engine(identity, "balance:USD", "USD")
        cny.observe({"balance": "50", "currency": "CNY", "available": True}, self.now)
        cny.observe({"balance": "5", "currency": "CNY", "available": True}, self.now + 1)
        self.assertTrue(cny.state["events"])
        self.assertEqual(usd.state["events"], [])
        self.assertEqual(usd.settings.poll_seconds, 120)

    async def test_legacy_migration_preserves_observation_and_memory_cursor(self):
        cfg = {
            "api_key": "legacy-key",
            "memory_sessions": ["session"],
            "allowed_sessions": ["session"],
        }
        original = ResourceState(
            Settings.from_config(cfg), JsonStorage(self.path / "state.json"), None, lambda: self.now
        )
        original.observe({"balance": "5", "currency": "CNY", "available": True}, self.now)
        original.state["deliveries"]["session"] = {"cursor": 4, "attempt_at": self.now}
        await original.storage.save(original.state)
        self.accounts.config = cfg
        await self.accounts.configure()
        engine = self.accounts.items[self.accounts.aliases["legacy"]]["engines"]["balance:CNY"]
        self.assertEqual(engine.state["snapshot"]["balance"], "5")
        self.assertEqual(engine.state["deliveries"]["session"]["cursor"], 4)
        self.assertTrue((self.path / "state.json").exists())

    async def test_quota_window_reset_is_baseline_and_expires(self):
        identity = await self.add()
        engine = await self.accounts.engine(identity, "quota:general:interval", "percent")
        a = parse_resources("minimax", quota(5))["quota:general:interval"]
        engine.observe(a, self.now)
        b = {**a, "balance": "90", "window": ["200000000", "300000000"]}
        engine.observe(b, self.now + 1)
        self.assertEqual(engine.state["events"], [])
        self.now = 300001
        self.assertEqual(engine.freshness(), "stale")

    async def test_reported_exhaustion_is_event_even_without_numeric_quota(self):
        identity = await self.add()
        engine = await self.accounts.engine(identity, "quota:general:interval", "percent")
        engine.observe(parse_resources("minimax", quota())["quota:general:interval"], self.now)
        engine.observe(
            parse_resources("minimax", quota(100, status=2))["quota:general:interval"], self.now + 1
        )
        self.assertEqual([e["kind"] for e in engine.state["events"]], ["availability_lost"])

    async def test_failure_isolated_and_shared_throttle_survives_restart(self):
        identity = await self.add()
        with patch(
            "resource_state.accounts.query",
            new=AsyncMock(side_effect=QueryError("authentication_failed")),
        ) as fetch:
            await self.accounts.refresh(identity, True)
            other = Accounts({}, self.context, None, self.path, lambda: self.now)
            await other.add("one", "https://api.deepseek.com", "key", {})
            await other.refresh(identity, True)
            self.assertEqual(fetch.await_count, 1)
        saved = "".join(p.read_text() for p in self.path.rglob("*.json"))
        self.assertNotIn('"key"', saved)

    async def test_query_rejects_redirect_destination_before_using_credentials(self):
        with self.assertRaises(QueryError):
            await query(None, "https://example.org/user/balance", "secret", "deepseek")

    async def test_context_budget_omits_whole_resource_blocks(self):
        identity = await self.add()
        engine = await self.accounts.engine(identity, "balance:CNY", "CNY")
        engine.observe({"balance": "42.12345", "currency": "CNY", "available": True}, self.now)
        rendered = self.accounts.render([identity], limit=200)
        self.assertLessEqual(len(rendered), 200)
        self.assertNotIn("42.12", rendered)
        self.assertIn("omitted", rendered)

    async def test_corrupt_persisted_account_does_not_disable_another(self):
        identity = await self.add()
        path = self.path / "queries" / f"{identity}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("broken")
        other = Accounts({}, self.context, None, self.path, lambda: self.now)
        broken = await other.add("broken", "https://api.deepseek.com", "key", {})
        healthy = await other.add("healthy", "https://api.deepseek.com", "different", {})
        self.assertTrue(other.items[broken]["disabled"])
        self.assertFalse(other.items[healthy].get("disabled", False))


if __name__ == "__main__":
    unittest.main()
