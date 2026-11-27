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
                "astrbot_plugin_resource_awareness.main.fetch_balance",
                new=AsyncMock(
                    return_value={
                        "balance": "50",
                        "currency": "CNY",
                        "available": True,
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
        self.assertEqual(metadata.version, "0.1.0")

    async def test_disabled_initialization_does_not_create_client(self):
        plugin = ResourceAwareness(SimpleNamespace(), {"enabled": False})
        await plugin.initialize()
        self.assertFalse(plugin.ready)
        self.assertIsNone(plugin.http)
        await plugin.terminate()
