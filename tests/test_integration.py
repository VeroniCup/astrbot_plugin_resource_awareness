"""Provider lifecycle, source boundaries, migration and human-facing output."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from resource_state.accounts import Accounts
from resource_state.core import ResourceState, Settings
from resource_state.display import admin_summary
from resource_state.providers import query, recognize
from resource_state.storage import JsonStorage


def provider(name, key="shared-key", base="https://api.deepseek.com/v1"):
    return SimpleNamespace(
        provider_config={"id": name, "api_base": base}, get_current_key=Mock(return_value=key)
    )


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.p0, self.p1 = provider("flash"), provider("pro")
        self.providers = [self.p0, self.p1]
        self.context = SimpleNamespace(
            get_all_providers=lambda: self.providers,
            get_provider_by_id=lambda name: next(
                (p for p in self.providers if p.provider_config["id"] == name), None
            ),
            get_using_provider_async=AsyncMock(return_value=self.p0),
        )
        self.config = {"allowed_sessions": ["test:FriendMessage:user"]}
        self.accounts = Accounts(self.config, self.context, None, self.path, lambda: 120000)

    async def test_default_reuses_credentials_and_models_share_one_sample(self):
        await self.accounts.configure()
        await self.accounts.sync(discover_all=True)
        self.assertEqual(self.accounts.aliases["flash"], self.accounts.aliases["pro"])
        identity = self.accounts.aliases["flash"]
        with patch(
            "resource_state.accounts.query",
            new=AsyncMock(
                return_value={
                    "balance:CNY": {"balance": "18.12345", "currency": "CNY", "available": True}
                }
            ),
        ) as fetch:
            for key in self.accounts.monitored_identities():
                await self.accounts.refresh(key)
            await self.accounts.refresh(identity, manual=True)
            fetch.assert_awaited_once()
        self.assertIn("¥18.12345 (CNY)", admin_summary(self.accounts, [identity]))
        self.assertNotIn("18.12345", self.accounts.render([identity]))
        persisted = "".join(p.read_text() for p in self.path.rglob("*.json"))
        self.assertNotIn("shared-key", persisted)

    async def test_sync_key_rotation_removes_old_identity_without_a_chat_event(self):
        await self.accounts.configure()
        old = self.accounts.aliases["flash"]
        self.p0.get_current_key.return_value = "rotated-key"
        await self.accounts.sync()
        self.assertNotEqual(old, self.accounts.aliases["flash"])
        self.assertNotIn(old, self.accounts.items)

    async def test_shared_explicit_policy_survives_key_rotation_seen_by_current_model_first(self):
        self.config["accounts"] = [{"id": "wallet", "provider_id": "pro", "thresholds": ["3"]}]
        await self.accounts.configure()
        self.p0.get_current_key.return_value = "new-shared-key"
        self.p1.get_current_key.return_value = "new-shared-key"
        await self.accounts.active(
            SimpleNamespace(unified_msg_origin=self.config["allowed_sessions"][0])
        )
        await self.accounts.sync()
        identity = self.accounts.aliases["flash"]
        self.assertEqual(identity, self.accounts.aliases["wallet"])
        self.assertEqual(
            list(map(str, self.accounts.items[identity]["settings"].thresholds)), ["3"]
        )
        engine = await self.accounts.engine(identity, "balance:CNY", "CNY")
        engine.observe({"balance": "5", "currency": "CNY", "available": True}, 120000)
        self.assertEqual(engine.state["low"], {"3": False})

    async def test_removed_provider_stops_sampling_and_unsupported_never_reads_key(self):
        await self.accounts.configure()
        self.providers = []
        self.context.get_using_provider_async.return_value = None
        await self.accounts.sync()
        self.assertFalse(self.accounts.monitored_identities())
        self.assertFalse(self.accounts.items)
        self.assertEqual(self.accounts.errors["flash"], "provider_not_found")
        for base in [
            "https://api.deepseek.com.evil.test",
            "https://api.siliconflow.cn/v1",
            "https://api.deepseek.com/anthropic",
            "https://api.deepseek.com:0",
            "https://@api.deepseek.com",
            "https://api.deepseek.com:",
        ]:
            p = provider("blocked", base=base)
            await self.accounts.provider(p)
            p.get_current_key.assert_not_called()

    async def test_provider_replacement_and_address_change_rebind_to_current_object(self):
        await self.accounts.configure()
        self.p0 = provider("flash", "moon-key", "https://api.moonshot.cn/v1")
        self.providers = [self.p0]
        self.context.get_using_provider_async.return_value = self.p0
        await self.accounts.sync()
        identity = self.accounts.aliases["flash"]
        self.assertEqual(self.accounts.items[identity]["service"], "moonshot")
        self.assertEqual(len(self.accounts.items), 1)
        self.p0.provider_config["api_base"] = "https://gateway.invalid/v1"
        self.p0.get_current_key.reset_mock()
        await self.accounts.sync()
        self.p0.get_current_key.assert_not_called()
        self.assertNotIn("flash", self.accounts.aliases)

    async def test_selected_and_all_scope_do_not_turn_status_discovery_into_polling(self):
        self.config.update(auto_monitor_active=False, monitored_provider_ids=["flash"])
        await self.accounts.configure()
        self.p1.get_current_key.assert_not_called()
        await self.accounts.sync(discover_all=True)
        self.assertEqual(self.accounts.monitored, {"flash"})
        self.config["monitor_all_providers"] = True
        await self.accounts.sync()
        self.assertEqual(self.accounts.monitored, {"flash", "pro"})

    async def test_routing_change_stops_monitoring_previous_active_provider(self):
        await self.accounts.configure()
        self.context.get_using_provider_async.return_value = self.p1
        await self.accounts.sync()
        self.assertEqual(self.accounts.monitored, {"pro"})

    async def test_inherited_key_cannot_be_redirected_to_another_trusted_service(self):
        for base in ["https://api.moonshot.cn", "https://api.chatanywhere.org"]:
            p = provider("source", base="https://api.chatanywhere.tech/v1")
            await self.accounts.provider(p, options={"base_url": base})
            p.get_current_key.assert_not_called()
            self.assertNotIn("source", self.accounts.aliases)

    async def test_explicit_policy_survives_automatic_resolution_of_same_provider_id(self):
        self.config["accounts"] = [{"id": "flash", "provider_id": "flash", "thresholds": ["3"]}]
        await self.accounts.configure()
        await self.accounts.sync()
        account = self.accounts.items[self.accounts.aliases["flash"]]
        self.assertEqual(list(map(str, account["settings"].thresholds)), ["3"])
        self.assertEqual(self.accounts.bindings["flash"][1]["thresholds"], ["3"])

    async def test_legacy_state_migrates_with_provider_key_after_clearing_duplicate_key(self):
        old_config = {
            **self.config,
            "api_key": "shared-key",
            "memory_sessions": self.config["allowed_sessions"],
        }
        engine = ResourceState(
            Settings.from_config(old_config),
            JsonStorage(self.path / "state.json"),
            None,
            lambda: 120000,
        )
        engine.observe({"balance": "50", "currency": "CNY", "available": True}, 119998)
        engine.observe({"balance": "5", "currency": "CNY", "available": True}, 119999)
        await engine.mark_attempt(self.config["allowed_sessions"][0])
        await engine.mark_delivered(self.config["allowed_sessions"][0], 2)
        original = (self.path / "state.json").read_bytes()
        self.config["memory_sessions"] = self.config["allowed_sessions"]
        await self.accounts.configure()
        resource = self.accounts.items[self.accounts.aliases["flash"]]["engines"]["balance:CNY"]
        self.assertEqual(resource.state["snapshot"]["balance"], "5")
        self.assertEqual(
            resource.state["deliveries"][self.config["allowed_sessions"][0]]["cursor"], 2
        )
        self.assertEqual((self.path / "state.json").read_bytes(), original)

    async def test_alias_conflict_cannot_redirect_current_provider_to_another_account(self):
        self.config["accounts"] = [{"id": "flash", "provider_id": "pro"}]
        with self.assertRaisesRegex(ValueError, "account_id_conflicts_with_provider"):
            await self.accounts.configure()
        self.p0.get_current_key.assert_not_called()

    async def test_invalid_query_checkpoint_disables_only_its_account(self):
        self.config["monitored_provider_ids"] = ["pro"]
        self.p1.get_current_key.return_value = "other-key"
        await self.accounts.configure()
        identity = self.accounts.aliases["flash"]
        path = self.path / "queries" / f"{identity}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text('{"attempt":120000,"due":"tomorrow","failures":0}')
        original = path.read_bytes()
        replacement = Accounts(self.config, self.context, None, self.path, lambda: 120000)
        await replacement.configure()
        self.assertTrue(replacement.items[identity]["disabled"])
        self.assertNotIn(identity, replacement.monitored_identities())
        self.assertEqual(len(replacement.monitored_identities()), 1)
        self.assertEqual(path.read_bytes(), original)

    async def test_legacy_policy_keeps_precedence_when_credentials_are_shared(self):
        self.config["api_key"] = "shared-key"
        self.config["accounts"] = [{"id": "wallet", "provider_id": "pro", "thresholds": ["3"]}]
        await self.accounts.configure()
        identity = self.accounts.aliases["legacy"]
        self.assertEqual(identity, self.accounts.aliases["wallet"])
        self.assertEqual(identity, self.accounts.aliases["flash"])
        self.assertEqual(
            list(map(str, self.accounts.items[identity]["settings"].thresholds)), ["10", "30"]
        )

    async def test_legacy_id_collision_does_not_silently_replace_old_account(self):
        self.config["api_key"] = "legacy-key"
        self.p0.provider_config["id"] = "legacy"
        with self.assertRaisesRegex(ValueError, "legacy_account_id_conflicts_with_provider"):
            await self.accounts.configure()
        self.p0.get_current_key.assert_not_called()

    async def test_old_state_is_not_migrated_to_another_credential(self):
        engine = ResourceState(
            Settings.from_config({**self.config, "api_key": "different"}),
            JsonStorage(self.path / "state.json"),
            None,
            lambda: 120000,
        )
        engine.observe({"balance": "99", "currency": "CNY", "available": True}, 119999)
        await engine.storage.save(engine.state)
        await self.accounts.configure()
        resource = self.accounts.items[self.accounts.aliases["flash"]]["engines"]["balance:CNY"]
        self.assertIsNone(resource.state["snapshot"])
        self.assertEqual(resource.state["events"], [])

    async def test_admin_does_not_display_stale_money_or_model_instructions(self):
        await self.accounts.configure()
        identity = self.accounts.aliases["flash"]
        engine = await self.accounts.engine(identity, "balance:CNY", "CNY")
        engine.observe({"balance": "123.45", "currency": "CNY", "available": True}, 110000)
        output = admin_summary(self.accounts, [identity])
        self.assertIn("已过期", output)
        self.assertNotIn("123.45", output)
        self.assertNotIn("persona", output)
        self.assertNotIn("[resource_awareness:", output)
        self.assertNotIn("Do not", output)

    async def test_official_adapters_use_fixed_method_and_disable_redirects(self):
        fixtures = [
            (
                "deepseek",
                "https://api.deepseek.com/user/balance",
                {
                    "is_available": True,
                    "balance_infos": [{"currency": "CNY", "total_balance": "0"}],
                },
            ),
            (
                "moonshot",
                "https://api.moonshot.cn/v1/users/me/balance",
                {"code": 0, "status": True, "data": {"available_balance": 0}},
            ),
            ("chatanywhere", "https://api.chatanywhere.tech/v1/query/balance", {"balanceTotal": 0}),
        ]
        for service, url, data in fixtures:

            async def chunks(size):
                yield json.dumps(data).encode()

            response = SimpleNamespace(status=200, content=SimpleNamespace(iter_chunked=chunks))

            # Special methods must be on a type to implement the async context protocol.
            class Response:
                async def __aenter__(self):
                    return response

                async def __aexit__(self, *args):
                    return False

            session = SimpleNamespace(
                get=Mock(return_value=Response()), post=Mock(return_value=Response())
            )
            result = await query(session, url, "fake-key", service)
            call = session.post if service == "chatanywhere" else session.get
            self.assertFalse(call.call_args.kwargs["allow_redirects"])
            self.assertEqual(call.call_args.args[0], url)
            self.assertEqual(next(iter(result.values()))["balance"], "0")
            if service == "chatanywhere":
                self.assertEqual(call.call_args.kwargs["json"], {})
        self.assertIsNone(recognize("https://api.deepseek.com/anthropic"))


class PrecisionTests(unittest.IsolatedAsyncioTestCase):
    async def test_numeric_balance_keeps_decimal_precision(self):
        async def chunks(size):
            yield b'{"code":0,"status":true,"data":{"available_balance":12345678.123456789123}}'

        class Response:
            status = 200
            content = SimpleNamespace(iter_chunked=chunks)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        session = SimpleNamespace(get=Mock(return_value=Response()))
        result = await query(
            session, "https://api.moonshot.cn/v1/users/me/balance", "fake-key", "moonshot"
        )
        self.assertEqual(result["balance:CNY"]["balance"], "12345678.123456789123")
