"""0.2.1 quota facts and public text boundaries; all credentials are synthetic."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from resource_state.accounts import Accounts
from resource_state.display import admin_summary
from resource_state.providers import endpoint, parse_resources, query, recognize
from resource_state.source import QueryError
from tests.test_multi import quota


class MiniMaxPatchTests(unittest.IsolatedAsyncioTestCase):
    def test_official_origins_do_not_cross_regions_or_accept_lookalikes(self):
        for host in ("api.minimax.cn", "api.minimaxi.com", "api.minimax.io"):
            for path in ("", "/v1", "/anthropic", "/anthropic/v1"):
                self.assertEqual(recognize(f"https://{host}{path}"), "minimax")
                self.assertEqual(
                    endpoint(f"https://{host}{path}", "sk-cp-test")[1],
                    f"https://{host}/v1/token_plan/remains",
                )
        for base in (
            "https://api.minimax.cn.evil.test/v1",
            "https://api.minimax.cn:443",
            "https://key@api.minimax.cn",
            "https://api.minimax.cn/v1?region=global",
            "https://api.minimax.cn/v1/t2a_v2",
            "https://www.minimax.cn",
        ):
            self.assertIsNone(recognize(base))

    def test_money_and_quota_responses_cannot_be_confused(self):
        for kind, data in (
            ("quota", {"available_amount": "50"}),
            ("balance", quota()),
            (None, {**quota(), "available_amount": "50"}),
        ):
            with self.assertRaisesRegex(QueryError, "resource_type_mismatch"):
                parse_resources("minimax", data, kind=kind)
        money = parse_resources("minimax", {"available_amount": "12.50"}, kind="balance")
        self.assertEqual(money["balance:account_currency"]["currency"], "account_currency")

    def test_weekly_boost_is_explicit_ratio_not_cash_or_tokens(self):
        data = quota()
        data["model_remains"][0].update(
            current_weekly_remaining_percent=80, weekly_boost_permille=1500
        )
        result = parse_resources("minimax", data)["quota:general:weekly"]
        self.assertEqual(result["balance"], "120")
        self.assertEqual(result["kind"], "quota")
        self.assertEqual(result["currency"], "percent")
        data["model_remains"][0]["weekly_boost_permille"] = None
        self.assertEqual(parse_resources("minimax", data)["quota:general:weekly"]["balance"], "80")
        for changes in (
            {"weekly_boost_permille": -1},
            {"current_weekly_remaining_percent": 101},
            {"weekly_end_time": 999999999999999},
        ):
            broken = json.loads(json.dumps(data))
            broken["model_remains"][0].update(changes)
            with self.assertRaises(QueryError):
                parse_resources("minimax", broken)

    def test_zero_totals_alone_do_not_prove_absence_and_missing_percent_stays_unknown(self):
        data = quota(percent=None)
        row = data["model_remains"][0]
        row.update(current_interval_total_count=0, current_weekly_total_count=0)
        self.assertEqual(
            parse_resources("minimax", data)["quota:general:interval"]["quota_status"], "unknown"
        )
        row.update(
            current_interval_status=3,
            current_weekly_status=3,
            start_time=0,
            end_time=0,
            weekly_start_time=0,
            weekly_end_time=0,
        )
        self.assertEqual(
            parse_resources("minimax", data)["quota:general:interval"]["quota_status"],
            "not_in_plan",
        )

    async def test_transport_checks_actual_response_kind_and_errors_without_body_leak(self):
        for status, data, expected in (
            (200, {"available_amount": "50"}, "resource_type_mismatch"),
            (200, {"base_resp": {"status_code": 1004, "status_msg": "secret"}}, "provider_error"),
            (401, {}, "authentication_failed"),
            (302, {}, "http_error"),
        ):

            async def chunks(size):
                yield json.dumps(data).encode()

            response = SimpleNamespace(status=status, content=SimpleNamespace(iter_chunked=chunks))
            manager = AsyncMock()
            manager.__aenter__.return_value = response
            session = SimpleNamespace(get=Mock(return_value=manager))
            with self.assertRaisesRegex(QueryError, "^" + expected + "$"):
                await query(
                    session, "https://api.minimax.cn/v1/token_plan/remains", "sk-cp-test", "minimax"
                )
            self.assertFalse(session.get.call_args.kwargs["allow_redirects"])


class ReadabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.accounts = Accounts({}, SimpleNamespace(), None, Path(self.temp.name), lambda: 120000)

    async def test_context_commands_and_memory_exclude_ids_and_preserve_aliases(self):
        self.accounts.configured.add("日常账户")
        first = await self.accounts.add("日常账户", "https://api.deepseek.com", "fake-one", {})
        second = await self.accounts.add(
            "internal-provider-012345abcdef", "https://api.deepseek.com", "fake-two", {}
        )
        for identity in (first, second):
            engine = await self.accounts.engine(identity, "balance:CNY", "CNY")
            engine.observe({"balance": "50", "currency": "CNY", "available": True}, 119999)
            engine.observe({"balance": "5", "currency": "CNY", "available": True}, 120000)
        self.accounts.update_labels()
        context = self.accounts.render([first, second])
        command = admin_summary(self.accounts, [first, second])
        memory = "\n".join(
            e.memory_text(e.state["events"])
            for a in self.accounts.items.values()
            for e in a["engines"].values()
        )
        for text in (context, command, memory):
            self.assertIn("日常账户", text)
            self.assertIn("DeepSeek", text)
            for value in (
                first,
                first[:12],
                second,
                second[:12],
                "012345abcdef",
                "fake-one",
                "fake-two",
                "internal-provider",
                "resource-event:",
            ):
                self.assertNotIn(value, text)
        self.assertNotEqual(self.accounts.label(first), self.accounts.label(second))
        self.assertNotIn("Observed remaining resource:", context)
        self.assertIn("¥5.00 (CNY)", command)
        self.assertNotIn("persona", command)
        self.assertLess(len(context), 2500)

    async def test_unsupported_models_group_by_vendor_without_obtaining_keys(self):
        for name, base in (
            ("g1", "https://generativelanguage.googleapis.com/v1beta"),
            ("g2", "https://generativelanguage.googleapis.com/v1beta"),
            ("o1", "https://api.openai.com/v1"),
        ):
            key = Mock()
            await self.accounts.provider(
                SimpleNamespace(provider_config={"id": name, "api_base": base}, get_current_key=key)
            )
            key.assert_not_called()
        identities = ["g1", "g2", "g1", "o1"]
        for text in (self.accounts.render(identities), admin_summary(self.accounts, identities)):
            self.assertEqual(text.count("Gemini"), 1)
            self.assertEqual(text.count("OpenAI"), 1)
            self.assertIn("2 个来源", text)
            self.assertNotIn("g1", text)
            self.assertNotIn("o1", text)

    async def test_quota_command_and_context_show_reset_and_never_currency_amount(self):
        identity = await self.accounts.add("plan", "https://api.minimax.cn", "sk-cp-test", {})
        engine = await self.accounts.engine(identity, "quota:general:interval", "percent")
        engine.observe(parse_resources("minimax", quota())["quota:general:interval"], 120000)
        output = admin_summary(self.accounts, [identity])
        self.assertIn("剩余配额：40 %", output)
        self.assertIn("（重置）", output)
        self.assertNotIn("可用余额", output)
        self.assertIn("Quota window:", self.accounts.render([identity]))
        engine.clock = lambda: 200001
        output = admin_summary(self.accounts, [identity])
        self.assertIn("已过期", output)
        self.assertNotIn("40 %", output)

    async def test_exhausted_weekly_quota_retains_scale_and_availability_event(self):
        identity = await self.accounts.add("plan", "https://api.minimax.cn", "sk-cp-test", {})
        engine = await self.accounts.engine(identity, "quota:general:weekly", "percent")
        data = quota()
        row = data["model_remains"][0]
        row.update(current_weekly_remaining_percent=80, weekly_boost_permille=1500)
        engine.observe(parse_resources("minimax", data)["quota:general:weekly"], 119999)
        row.pop("current_weekly_remaining_percent")
        row["current_weekly_status"] = 2
        engine.observe(parse_resources("minimax", data)["quota:general:weekly"], 120000)
        self.assertEqual([e["kind"] for e in engine.state["events"]], ["availability_lost"])
        self.assertIsNone(engine.state["snapshot"]["balance"])

    async def test_upgrade_from_raw_weekly_ratio_does_not_create_false_event(self):
        identity = await self.accounts.add("plan", "https://api.minimax.cn", "sk-cp-test", {})
        engine = await self.accounts.engine(identity, "quota:general:weekly", "percent")
        engine.observe(
            {
                "balance": "20",
                "currency": "percent",
                "available": True,
                "kind": "quota",
                "window": ["100000000", "800000000"],
            },
            119999,
        )
        await engine.storage.save(engine.state)
        restored = Accounts({}, SimpleNamespace(), None, self.accounts.directory, lambda: 120000)
        await restored.add("plan", "https://api.minimax.cn", "sk-cp-test", {})
        engine = restored.items[identity]["engines"]["quota:general:weekly"]
        data = quota()
        data["model_remains"][0].update(
            current_weekly_remaining_percent=20, weekly_boost_permille=1500
        )
        engine.observe(parse_resources("minimax", data)["quota:general:weekly"], 120000)
        self.assertEqual(engine.state["snapshot"]["balance"], "30")
        self.assertEqual(engine.state["events"], [])
        self.assertNotIn("delta", engine.state["snapshot"])

    async def test_opaque_configured_alias_is_not_reintroduced_as_display_name(self):
        alias = "012345abcdef"
        self.accounts.configured.add(alias)
        identity = await self.accounts.add(alias, "https://api.deepseek.com", "fake", {})
        self.assertNotIn(alias, admin_summary(self.accounts, [identity]))
        self.assertNotIn(identity[:12], admin_summary(self.accounts, [identity]))
