"""Run with a real AstrBot installation on PYTHONPATH; no server or real API calls."""

import asyncio
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

HAS_ASTRBOT = importlib.util.find_spec("astrbot") is not None
if HAS_ASTRBOT:
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "astrbot_plugin_resource_awareness", root / "__init__.py"
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = package
    spec.loader.exec_module(package)
    from astrbot.api.provider import ProviderRequest
    from astrbot.core.agent.message import Message, dump_messages_with_checkpoints
    from astrbot.core.star.star_handler import star_handlers_registry

    from astrbot_plugin_resource_awareness.main import ResourceAwareness


@unittest.skipUnless(HAS_ASTRBOT, "AstrBot not installed; run optional host compatibility tests")
class AstrBotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.plugin = ResourceAwareness(
            SimpleNamespace(),
            {
                "api_key": "fake-key",
                "allowed_sessions": ["test:FriendMessage:alice"],
                "memory_enabled": True,
                "memory_sessions": ["test:FriendMessage:alice"],
            },
        )
        with (
            patch(
                "astrbot_plugin_resource_awareness.main.StarTools.get_data_dir",
                return_value=self.path,
            ),
            patch(
                "astrbot_plugin_resource_awareness.resource_state.accounts.query",
                new=AsyncMock(
                    return_value={
                        "balance:CNY": {"balance": "50", "currency": "CNY", "available": True},
                    }
                ),
            ),
        ):
            await self.plugin.initialize()
            await asyncio.sleep(0.02)
        self.event = SimpleNamespace(unified_msg_origin="test:FriendMessage:alice")

    async def asyncTearDown(self):
        await self.plugin.terminate()
        self.assertTrue(self.plugin.http.closed)
        self.assertTrue(self.plugin.poller.done())

    async def test_real_request_injection_scope_dedup_and_history_filter(self):
        req = ProviderRequest(prompt="hello")
        req.system_prompt = "stable persona"
        await self.plugin.inject(self.event, req)
        await self.plugin.inject(self.event, req)
        self.assertEqual(len(req.extra_user_content_parts), 1)
        self.assertEqual(req.system_prompt, "stable persona")
        self.assertTrue(req.extra_user_content_parts[0]._no_save)
        message = Message.model_validate(await req.assemble_context())
        history = dump_messages_with_checkpoints([message])
        self.assertNotIn("resource_awareness", str(history))
        other = ProviderRequest(prompt="hello")
        await self.plugin.inject(
            SimpleNamespace(unified_msg_origin="test:FriendMessage:bob"), other
        )
        self.assertEqual(other.extra_user_content_parts, [])

    async def test_background_memory_acknowledges_only_success(self):
        now = self.plugin.engine.clock()
        self.plugin.engine.observe({"balance": "5", "currency": "CNY", "available": True}, now)
        with patch(
            "astrbot_plugin_resource_awareness.main.remember", new=AsyncMock(return_value="stored")
        ) as writer:
            await self.plugin.after_sent(self.event)
            await asyncio.gather(*list(self.plugin.memory_tasks.values()))
            writer.assert_awaited_once()
        self.assertEqual(self.plugin.engine.pending(self.event.unified_msg_origin), [])
        self.assertEqual(self.plugin.memory_status, "stored")
        await self.plugin.after_sent(self.event)
        self.assertEqual(self.plugin.memory_tasks, {})

    async def test_commands_deny_unauthorized_sessions_before_discovery_or_refresh(self):
        event = SimpleNamespace(
            unified_msg_origin="test:FriendMessage:bob", plain_result=lambda text: text
        )
        with (
            patch.object(self.plugin, "_selection", new=AsyncMock()) as selection,
            patch.object(self.plugin.accounts, "refresh", new=AsyncMock()) as refresh,
        ):
            for command in (self.plugin.status, self.plugin.manual_refresh):
                self.assertEqual(
                    [r async for r in command(event, "all")], ["此会话未获授权查询资源状态。"]
                )
            selection.assert_not_awaited()
            refresh.assert_not_awaited()

    async def test_admin_output_is_chinese_exact_without_model_instructions(self):
        self.event.plain_result = lambda text: text
        output = [r async for r in self.plugin.status(self.event, "legacy")]
        self.assertIn("¥50.00 (CNY)", output[0])
        self.assertIn("资源余额汇总", output[0])
        self.assertNotIn("resource_awareness:", output[0])
        self.assertNotIn("persona", output[0])
        req = ProviderRequest(prompt="hello")
        await self.plugin.inject(self.event, req)
        self.assertNotIn("Observed remaining resource:", req.extra_user_content_parts[0].text)

    async def test_concurrent_message_sends_share_one_memory_delivery(self):
        self.plugin.engine.observe(
            {"balance": "5", "currency": "CNY", "available": True}, self.plugin.engine.clock()
        )

        async def active(event):
            await asyncio.sleep(0)
            return "legacy"

        with (
            patch.object(self.plugin.accounts, "active", side_effect=active),
            patch(
                "astrbot_plugin_resource_awareness.main.remember",
                new=AsyncMock(return_value="stored"),
            ) as writer,
        ):
            await asyncio.gather(
                self.plugin.after_sent(self.event), self.plugin.after_sent(self.event)
            )
            await asyncio.gather(*self.plugin.memory_tasks.values())
            writer.assert_awaited_once()

    async def test_terminate_cancels_inflight_sampling_before_closing_http(self):
        self.plugin.poller.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.plugin.poller
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def blocked(identity):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        with patch.object(self.plugin.accounts, "refresh", side_effect=blocked):
            self.plugin.poller = asyncio.create_task(self.plugin._poll())
            await asyncio.wait_for(started.wait(), 1)
            await self.plugin.terminate()
        self.assertTrue(cancelled.is_set())
        self.assertTrue(self.plugin.http.closed)

    async def test_shared_aliases_do_not_duplicate_multi_account_memory(self):
        from unittest.mock import Mock

        providers = [
            SimpleNamespace(
                provider_config={"id": name, "api_base": "https://api.deepseek.com"},
                get_current_key=Mock(return_value=key),
            )
            for name, key in [("flash", "fake-key"), ("other", "other-key")]
        ]
        self.plugin.context.get_using_provider_async = AsyncMock(return_value=providers[0])
        self.plugin.accounts.config["additional_accounts"] = ["other", "flash"]
        for provider in providers:
            identity = await self.plugin.accounts.provider(provider)
            engine = await self.plugin.accounts.engine(identity, "balance:CNY", "CNY")
            engine.observe({"balance": "50", "currency": "CNY", "available": True}, engine.clock())
            engine.observe({"balance": "5", "currency": "CNY", "available": True}, engine.clock())
        with patch(
            "astrbot_plugin_resource_awareness.main.remember", new=AsyncMock(return_value="stored")
        ) as writer:
            await self.plugin.after_sent(self.event)
            await asyncio.gather(*self.plugin.memory_tasks.values())
            writer.assert_awaited_once()
            text = writer.await_args.args[2]
            for identity in set(self.plugin.accounts.aliases.values()):
                self.assertNotIn(identity[:12], text)
                self.assertFalse(
                    self.plugin.accounts.items[identity]["engines"]["balance:CNY"].pending(
                        self.event.unified_msg_origin
                    )
                )

    async def test_default_command_summarizes_monitored_scope(self):
        from unittest.mock import Mock

        providers = [
            SimpleNamespace(
                provider_config={"id": name, "api_base": "https://api.deepseek.com"},
                get_current_key=Mock(return_value=key),
            )
            for name, key in [("active", "active-key"), ("selected", "selected-key")]
        ]
        self.plugin.context.get_all_providers = lambda: providers
        self.plugin.context.get_using_provider_async = AsyncMock(return_value=providers[0])
        self.plugin.accounts.config["monitored_provider_ids"] = ["selected"]
        self.event.plain_result = lambda text: text
        output = [text async for text in self.plugin.status(self.event)]
        self.assertEqual(output[0].count("DeepSeek · 账户"), 3)

    async def test_upgrade_preserves_global_memory_retry_gate(self):
        import time

        now = time.time()
        self.plugin.engine.state["last_attempt"] = now
        await self.plugin.engine.mark_attempt(self.event.unified_msg_origin)
        # Use the legacy serialized document, without v0.2.0 resource wrapper fields.
        import json

        old = dict(self.plugin.engine.state)
        old.pop("resource_id", None)
        old.pop("unit", None)
        migration_path = self.path / "upgrade"
        migration_path.mkdir()
        (migration_path / "state.json").write_text(json.dumps(old))
        plugin = ResourceAwareness(SimpleNamespace(), dict(self.plugin.config))
        try:
            with patch(
                "astrbot_plugin_resource_awareness.main.StarTools.get_data_dir",
                return_value=migration_path,
            ):
                await plugin.initialize()
            self.assertGreaterEqual(plugin.memory_attempts[self.event.unified_msg_origin], now)
        finally:
            await plugin.terminate()

    async def test_commands_registered_with_admin_filter(self):
        for name in ("status", "manual_refresh"):
            found = [
                m
                for m in star_handlers_registry
                if m.handler_module_path == ResourceAwareness.__module__ and m.handler_name == name
            ]
            self.assertEqual(len(found), 1)
            filters = found[0].event_filters
            self.assertTrue(any(type(f).__name__ == "PermissionTypeFilter" for f in filters))

    async def test_native_aliases_share_handlers_permissions_and_rate_limit(self):
        expected = {
            "status": {"余额", "resource"},
            "manual_refresh": {"刷新余额", "refresh", "resource_refresh"},
        }
        for name, aliases in expected.items():
            found = [
                m
                for m in star_handlers_registry
                if m.handler_module_path == ResourceAwareness.__module__ and m.handler_name == name
            ]
            self.assertEqual(len(found), 1)
            command = next(f for f in found[0].event_filters if type(f).__name__ == "CommandFilter")
            self.assertEqual(set(command.get_complete_command_names()), aliases)
            for alias in aliases:
                extras = {}
                event = SimpleNamespace(
                    is_at_or_wake_command=True,
                    get_message_str=lambda alias=alias: alias + " current",
                    set_extra=lambda key, value: extras.update({key: value}),
                )
                self.assertTrue(command.filter(event, {}))
                self.assertEqual(extras["parsed_params"], {"target": "current"})
        self.event.plain_result = lambda text: text
        with patch(
            "astrbot_plugin_resource_awareness.resource_state.accounts.query", new=AsyncMock()
        ) as fetch:
            output = [r async for r in self.plugin.manual_refresh(self.event)]
            self.assertIn("使用缓存", output[0])
            fetch.assert_not_awaited()

    async def test_failure_does_not_acknowledge_memory(self):
        now = self.plugin.engine.clock()
        self.plugin.engine.observe({"balance": "5", "currency": "CNY", "available": True}, now)
        with patch(
            "astrbot_plugin_resource_awareness.main.remember",
            new=AsyncMock(return_value="write_failed"),
        ):
            await self.plugin.after_sent(self.event)
            await asyncio.gather(*list(self.plugin.memory_tasks.values()))
        delivery = self.plugin.engine.state["deliveries"][self.event.unified_msg_origin]
        self.assertNotIn("cursor", delivery)
        self.assertEqual(self.plugin.engine.pending(self.event.unified_msg_origin), [])

    async def test_metadata_accepted_by_actual_host_loader(self):
        from astrbot.core.star.star_manager import PluginManager

        metadata = PluginManager._load_plugin_metadata(str(Path(__file__).resolve().parents[1]))
        self.assertEqual(metadata.name, "astrbot_plugin_resource_awareness")
        self.assertEqual(metadata.version, "0.2.2")

    async def test_new_configuration_schema_loads_on_actual_host(self):
        import json

        from astrbot.api import AstrBotConfig

        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "_conf_schema.json").read_text())
        config = AstrBotConfig(str(self.path / "config.json"), schema=schema)
        self.assertEqual(config["accounts"], [])
        self.assertTrue(config["auto_monitor_active"])
        self.assertEqual(config["display_timezone"], "")

    async def test_disabled_initialization_does_not_create_client(self):
        plugin = ResourceAwareness(SimpleNamespace(), {"enabled": False})
        await plugin.initialize()
        self.assertFalse(plugin.ready)
        self.assertIsNone(plugin.http)
        await plugin.terminate()

    async def test_all_and_selected_commands_use_real_host_handlers(self):
        from unittest.mock import Mock

        providers = [
            SimpleNamespace(
                provider_config={"id": f"p{i}", "api_base": "https://api.deepseek.com/v1"},
                get_current_key=Mock(return_value=f"fake-{i}"),
            )
            for i in range(2)
        ]
        unsupported = SimpleNamespace(
            provider_config={"id": "unsupported", "api_base": "https://example.org"},
            get_current_key=Mock(),
        )
        self.plugin.context.get_all_providers = lambda: [*providers, unsupported]
        self.plugin.context.get_using_provider_async = AsyncMock(return_value=providers[0])
        event = SimpleNamespace(
            unified_msg_origin="test:FriendMessage:alice", plain_result=lambda text: text
        )
        output = [v async for v in self.plugin.status(event, "all")]
        self.assertIn("暂不支持", output[0])
        self.assertIn("资源余额汇总", output[0])
        self.assertNotIn("unsupported_provider", output[0])
        unsupported.get_current_key.assert_not_called()
        self.plugin.accounts.config["additional_accounts"] = ["p1"]
        self.assertEqual(len(await self.plugin._selection(event, "p0")), 1)
        self.assertEqual(len(await self.plugin._selection(event, "current")), 3)
        with patch(
            "astrbot_plugin_resource_awareness.resource_state.accounts.query",
            new=AsyncMock(
                return_value={"balance:CNY": {"balance": "8", "currency": "CNY", "available": True}}
            ),
        ) as fetch:
            output = [v async for v in self.plugin.manual_refresh(event, "p0")]
            self.assertEqual(fetch.await_count, 1)
        self.assertIn("观测时间", output[0])
