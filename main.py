"""AstrBot adapter; polling, current facts, and optional historical event delivery."""

import asyncio
from contextlib import suppress

import aiohttp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.agent.message import TextPart

from .resource_state.core import ResourceState, Settings
from .resource_state.memory import remember
from .resource_state.source import fetch_balance
from .resource_state.storage import JsonStorage


class ResourceAwareness(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.settings = Settings.from_config(config)
        self.http = None
        self.engine = None
        self.poller = None
        self.memory_tasks = {}
        self.memory_status = "disabled"
        self.ready = False
        self.closing = False

    async def initialize(self):
        if not self.config.get("enabled", True):
            return
        path = StarTools.get_data_dir("astrbot_plugin_resource_awareness") / "state.json"
        self.http = aiohttp.ClientSession(trust_env=False)

        async def fetch():
            return await fetch_balance(self.http, self.settings.key, self.settings.currency)

        self.engine = ResourceState(self.settings, JsonStorage(path), fetch)
        try:
            await self.engine.load()
        except Exception:
            logger.error(
                "[resource_awareness] Cannot load state; collection disabled. Preserve state.json for recovery."
            )
            await self.http.close()
            return
        self.ready = True
        if self.settings.memory_enabled:
            self.memory_status = "waiting_for_event"
        self.poller = asyncio.create_task(self._poll())

    async def _poll(self):
        failures = 0
        while True:
            try:
                await self.engine.refresh()
                failures = failures + 1 if self.engine.state["error"] else 0
            except Exception:
                failures += 1
                logger.warning("[resource_awareness] Collection/storage failed; will retry.")
            delay = min(
                self.settings.poll_seconds * (2 ** min(failures, 4)),
                max(self.settings.poll_seconds, 86400),
            )
            await asyncio.sleep(delay)

    @filter.on_llm_request(priority=-50)
    async def inject(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.ready or event.unified_msg_origin not in self.settings.sessions:
            return
        # Track per request, not per event: tool loops may construct a new request.
        if getattr(req, "_resource_awareness_injected", False):
            return
        req.extra_user_content_parts.append(TextPart(text=self.engine.render()).mark_as_temp())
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
        events = self.engine.pending(session)
        if not events:
            return
        task = asyncio.create_task(self._write_memory(event, session, events))
        self.memory_tasks[session] = task
        task.add_done_callback(lambda _: self.memory_tasks.pop(session, None))

    async def _write_memory(self, event, session, events):
        try:
            await self.engine.mark_attempt(session)
            self.memory_status = await remember(
                self.context, event, self.engine.memory_text(events)
            )
            if self.memory_status == "stored":
                await self.engine.mark_delivered(session, events[-1]["id"])
        except Exception:
            self.memory_status = "write_or_storage_failed"
            logger.warning("[resource_awareness] Historical event delivery failed.")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("resource")
    async def status(self, event: AstrMessageEvent):
        """管理员查看资源缓存与记忆联动状态；不会触发联网。"""
        if not self.ready:
            yield event.plain_result("Resource awareness is disabled or initialization failed.")
            return
        yield event.plain_result(self.engine.render() + f"\nMemory bridge: {self.memory_status}.")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("resource_refresh")
    async def manual_refresh(self, event: AstrMessageEvent):
        """管理员刷新资源缓存；与定时任务共享至少 60 秒的请求间隔。"""
        if not self.ready:
            yield event.plain_result("Resource awareness is disabled or initialization failed.")
            return
        try:
            refreshed = await self.engine.refresh()
        except Exception:
            yield event.plain_result(
                "Resource refresh/storage failed; no upstream details exposed."
            )
            return
        prefix = "Refresh attempted." if refreshed else "Using cache (60-second request limit)."
        yield event.plain_result(prefix + "\n" + self.engine.render())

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
