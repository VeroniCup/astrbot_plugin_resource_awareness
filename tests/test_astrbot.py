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
        self.assertEqual(metadata.version, "0.2.0")

    async def test_new_configuration_schema_loads_on_actual_host(self):
        import json

        from astrbot.api import AstrBotConfig

        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "_conf_schema.json").read_text())
        config = AstrBotConfig(str(self.path / "config.json"), schema=schema)
        self.assertEqual(config["accounts"], [])
        self.assertTrue(config["auto_monitor_active"])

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
        self.assertIn("unsupported_provider", output[0])
        self.assertIn("Selected IDs", output[0])
        self.assertIn("unsupported", output[0])
        unsupported.get_current_key.assert_not_called()
        self.plugin.accounts.config["additional_accounts"] = ["p1"]
        self.assertEqual(len(await self.plugin._selection(event, "p0")), 1)
        self.assertEqual(len(await self.plugin._selection(event, "current")), 2)
        with patch(
            "astrbot_plugin_resource_awareness.resource_state.accounts.query",
            new=AsyncMock(
                return_value={"balance:CNY": {"balance": "8", "currency": "CNY", "available": True}}
            ),
        ) as fetch:
            output = [v async for v in self.plugin.manual_refresh(event, "p0")]
            self.assertEqual(fetch.await_count, 1)
        self.assertIn("fresh", output[0])
