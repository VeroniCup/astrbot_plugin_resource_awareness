"""AstrBot adapter for independent, selected provider/account resources."""

import asyncio
from contextlib import suppress

import aiohttp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.agent.message import TextPart

from .resource_state.accounts import Accounts
from .resource_state.core import Settings
from .resource_state.memory import remember
from .resource_state.storage import JsonStorage


class ResourceAwareness(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.settings = Settings.from_config(config)
        self.http = self.poller = self.accounts = None
        self.memory_tasks = {}
        self.memory_status = "disabled"
        self.ready = self.closing = False
        self.memory_attempts = {}

    @property
    def engine(self):
        # Compatibility for the original single-account diagnostic/test callers.
        for account in self.accounts.items.values():
            for engine in account["engines"].values():
                return engine
        return None

    async def initialize(self):
        if not self.config.get("enabled", True):
            return
        directory = StarTools.get_data_dir("astrbot_plugin_resource_awareness")
        self.http = aiohttp.ClientSession(trust_env=False)
        self.accounts = Accounts(self.config, self.context, self.http, directory)
        try:
            await self.accounts.configure()
            self.memory_storage = JsonStorage(directory / "memory-attempts.json")
            self.memory_attempts = await self.memory_storage.load() or {}
        except Exception:
            logger.error(
                "[resource_awareness] Account configuration/state invalid; initialization stopped."
            )
            await self.http.close()
            return
        self.ready = True
        if self.settings.memory_enabled:
            self.memory_status = "waiting_for_event"
        self.poller = asyncio.create_task(self._poll())

    async def _poll(self):
        while True:
            identities = set(self.accounts.aliases.values())
            for identity in identities:
                try:
                    await self.accounts.refresh(identity)
                except Exception:
                    logger.warning(
                        "[resource_awareness] Account refresh failed; other accounts continue."
                    )
            await asyncio.sleep(1)

    @filter.on_llm_request(priority=-50)
    async def inject(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.ready or event.unified_msg_origin not in self.settings.sessions:
            return
        if getattr(req, "_resource_awareness_injected", False):
            return
        alias = await self.accounts.active(event)
        limit = max(1000, min(20000, int(self.config.get("max_context_chars", 6000))))
        text = self.accounts.render(self.accounts.selected(alias), limit=limit)
        req.extra_user_content_parts.append(TextPart(text=text).mark_as_temp())
        req._resource_awareness_injected = True

    @filter.after_message_sent()
    async def after_sent(self, event: AstrMessageEvent):
        session = event.unified_msg_origin
        if (
            not self.ready
            or self.closing
            or not self.settings.memory_enabled
            or session not in self.settings.memory_sessions
            or session in self.memory_tasks
        ):
            return
        now = self.accounts.clock()
        if now - self.memory_attempts.get(session, 0) < self.settings.memory_interval:
            return
        alias = await self.accounts.active(event)
        batches = []
        for identity in self.accounts.selected(alias):
            account = self.accounts.items.get(identity)
            if account:
                for engine in account["engines"].values():
                    events = engine.pending(session)
                    if events:
                        batches.append((engine, events))
        if batches:
            task = asyncio.create_task(self._write_memory(event, session, batches))
            self.memory_tasks[session] = task
            task.add_done_callback(lambda _: self.memory_tasks.pop(session, None))

    async def _write_memory(self, event, session, batches):
        # One bounded write per session, with independent watermarks for included resources.
        batches = batches[:8]
        while (
            len(batches) > 1
            and len("\n".join(e.memory_text(events) for e, events in batches)) > 3000
        ):
            batches.pop()
        try:
            self.memory_attempts[session] = self.accounts.clock()
            self.memory_attempts = {
                k: v for k, v in self.memory_attempts.items() if k in self.settings.memory_sessions
            }
            await self.memory_storage.save(self.memory_attempts)
            for engine, _ in batches:
                await engine.mark_attempt(session)
            text = "\n".join(engine.memory_text(events) for engine, events in batches)
            self.memory_status = await remember(self.context, event, text)
            if self.memory_status == "stored":
                for engine, events in batches:
                    await engine.mark_delivered(session, events[-1]["id"])
        except Exception:
            self.memory_status = "write_or_storage_failed"
            logger.warning("[resource_awareness] Historical event delivery failed.")

    async def _selection(self, event, target):
        if target == "all":
            for provider in getattr(self.context, "get_all_providers", lambda: [])():
                try:
                    await self.accounts.provider(provider)
                except Exception:
                    continue
        alias = await self.accounts.active(event) if target == "current" else target
        return self.accounts.selected(
            alias, all_accounts=target == "all", extras=target == "current"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("resource")
    async def status(self, event: AstrMessageEvent, target: str = "current"):
        """管理员查看 current、all 或指定 provider/account ID 的资源缓存。"""
        if not self.ready:
            yield event.plain_result("Resource awareness is disabled or initialization failed.")
            return
        selected = await self._selection(event, target)
        yield event.plain_result(
            self.accounts.render(selected, admin=True) + f"\nMemory bridge: {self.memory_status}."
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("resource_refresh")
    async def manual_refresh(self, event: AstrMessageEvent, target: str = "current"):
        """管理员刷新 current、all 或指定 provider/account ID；共享60秒限频。"""
        if not self.ready:
            yield event.plain_result("Resource awareness is disabled or initialization failed.")
            return
        selected = await self._selection(event, target)
        for identity in selected:
            if identity in self.accounts.items:
                await self.accounts.refresh(identity, manual=True)
        yield event.plain_result(self.accounts.render(selected, admin=True))

    async def terminate(self):
        self.closing = True
        self.ready = False
        tasks = list(self.memory_tasks.values())
        if self.poller:
            tasks.append(self.poller)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        if self.http and not self.http.closed:
            await self.http.close()
