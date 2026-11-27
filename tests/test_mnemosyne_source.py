"""Opt-in test of installed upstream functions without loading user config or databases.

Set MNEMOSYNE_SOURCE_DIR to an inspected 2.6.x source directory. Upstream source is
read locally, never copied into the distribution. Embedding and storage are fakes.
"""

import __future__

import ast
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from resource_state.memory import remember


def extract(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == name
    )
    function.decorator_list = []
    return ast.Module(body=[function], type_ignores=[])


@unittest.skipUnless(
    os.environ.get("MNEMOSYNE_SOURCE_DIR"), "Optional installed Mnemosyne source probe"
)
class MnemosyneSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_tool_and_manual_write_path_preserve_scope(self):
        root = Path(os.environ["MNEMOSYNE_SOURCE_DIR"])
        backend = AsyncMock(return_value=True)
        embedding = AsyncMock(return_value=[0.1, 0.2])
        namespace = {
            "logger": SimpleNamespace(warning=lambda *a: None, error=lambda *a, **k: None),
            "_check_summary_prerequisites": AsyncMock(return_value=True),
            "validate_session_id": lambda value: value == "test:FriendMessage:alice",
            "_get_persona_id": AsyncMock(return_value="test-persona"),
            "request_embedding": embedding,
            "_build_lightweight_graph_metadata": lambda *a, **k: {},
            "_build_speaker_metadata": lambda *a: {},
            "_resolve_sender_identity": lambda *a: (None, "test-sender"),
            "pack_memory_content": lambda content, metadata: json.dumps([content, metadata]),
            "_store_summary_to_vector_db": backend,
        }
        tree = extract(root / "core/memory_operations.py", "store_manual_memory")
        exec(
            compile(
                tree,
                "<installed Mnemosyne manual-write probe>",
                "exec",
                flags=__future__.annotations.compiler_flag,
            ),
            namespace,
        )

        async def tool_store(plugin, event, content):
            stored = await namespace["store_manual_memory"](
                plugin, event, content, source="llm_tool"
            )
            return "已写入长期记忆。" if stored else "长期记忆写入失败，请检查插件日志。"

        namespace["memory_operations"] = SimpleNamespace(store_memory_from_tool=tool_store)
        tree = extract(root / "main.py", "remember_memory_tool")
        exec(
            compile(
                tree,
                "<installed Mnemosyne tool probe>",
                "exec",
                flags=__future__.annotations.compiler_flag,
            ),
            namespace,
        )
        plugin = SimpleNamespace(
            config={"enable_llm_memory_tool": True},
            embedding_provider=object(),
            _is_memory_disabled_for_event=lambda event: False,
        )
        plugin.remember_memory_tool = lambda event, text: namespace["remember_memory_tool"](
            plugin, event, text
        )
        context = SimpleNamespace(
            get_registered_star=lambda _: SimpleNamespace(
                version="2.6.0",
                activated=True,
                star_cls=plugin,
            )
        )
        event = SimpleNamespace(unified_msg_origin="test:FriendMessage:alice")
        self.assertEqual(
            await remember(context, event, "Historical test event, not current balance."), "stored"
        )
        args = backend.call_args.kwargs
        self.assertEqual(args["session_id"], event.unified_msg_origin)
        self.assertEqual(args["persona_id"], "test-persona")
        self.assertIn("Historical test event", args["summary_text"])
        embedding.assert_awaited_once()
        plugin.config["enable_llm_memory_tool"] = False
        self.assertEqual(await remember(context, event, "disabled test"), "declined_or_failed")
        backend.assert_awaited_once()
