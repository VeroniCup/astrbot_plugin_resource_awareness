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
from .resource_state.core import Settings, timestamp
from .resource_state.display import admin_summary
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
            saved_attempts = await self.memory_storage.load()
            if saved_attempts is None:
                # Preserve the old per-session retry gate when upgrading single-account state.
                for account in self.accounts.items.values():
                    for engine in account["engines"].values():
                        for session, delivery in engine.state["deliveries"].items():
                            self.memory_attempts[session] = max(
                                self.memory_attempts.get(session, 0), delivery.get("attempt_at", 0)
                            )
            else:
                if not isinstance(saved_attempts, dict):
                    raise ValueError("invalid_memory_attempts")
                for session, attempt in saved_attempts.items():
                    if not isinstance(session, str) or type(attempt) not in (int, float):
                        raise ValueError("invalid_memory_attempt")
                    timestamp(attempt)
                self.memory_attempts = saved_attempts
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
        last_sync = 0
        semaphore = asyncio.Semaphore(3)

        async def refresh(identity):
            async with semaphore:
                try:
                    await self.accounts.refresh(identity)
                except Exception:
                    logger.warning("[resource_awareness] Account refresh failed; will retry.")

        while True:
            now = self.accounts.clock()
            identities = self.accounts.monitored_identities()
            if (
                now - last_sync >= 30
                or now < last_sync
                or any(self.accounts.items[key]["due"] <= now for key in identities)
            ):
                try:
                    await self.accounts.sync()
                except Exception:
                    logger.warning(
                        "[resource_awareness] Provider discovery unavailable; will retry."
                    )
                    await asyncio.sleep(30)
                    continue
                last_sync = now
            await asyncio.gather(*(refresh(key) for key in self.accounts.monitored_identities()))
            await asyncio.sleep(1)

    @filter.on_llm_request(priority=-50)
    async def inject(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.ready or event.unified_msg_origin not in self.settings.sessions:
            return
        if getattr(req, "_resource_awareness_injected", False):
            return
        alias = await self.accounts.active(event)
        if not self.ready or self.closing:
            return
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
        # Provider resolution yields: another send or unload may have arrived meanwhile.
        if not self.ready or self.closing or session in self.memory_tasks:
            return
        if (
            self.accounts.clock() - self.memory_attempts.get(session, 0)
            < self.settings.memory_interval
        ):
            return
        self.accounts.update_labels()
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
        await self.accounts.sync(discover_all=target == "all")
        if target == "monitored":
            return list(
                dict.fromkeys(
                    self.accounts.aliases.get(name, name)
                    for name in sorted(self.accounts.monitored)
                )
            )
        if target not in ("all", "current") and target not in self.accounts.configured:
            getter = getattr(self.context, "get_provider_by_id", None)
            provider = getter(target) if getter else None
            if provider:
                await self.accounts.provider(provider, monitor=False)
        alias = await self.accounts.active(event) if target == "current" else target
        return self.accounts.selected(
            alias, all_accounts=target == "all", extras=target == "current"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("余额", alias={"resource"})
    async def status(self, event: AstrMessageEvent, target: str = "monitored"):
        """余额 / resource：查看监控范围；可选 current、all 或账户别名。"""
        if event.unified_msg_origin not in self.settings.sessions:
            yield event.plain_result("此会话未获授权查询资源状态。")
            return
        if not self.ready:
            yield event.plain_result("资源感知未启用或初始化失败。")
            return
        selected = await self._selection(event, target)
        yield event.plain_result(
            admin_summary(self.accounts, selected, memory_status=self.memory_status)
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("刷新余额", alias={"refresh", "resource_refresh"})
    async def manual_refresh(self, event: AstrMessageEvent, target: str = "monitored"):
        """刷新余额 / refresh：刷新监控范围；可选 current、all 或账户别名，限频60秒。"""
        if event.unified_msg_origin not in self.settings.sessions:
            yield event.plain_result("此会话未获授权查询资源状态。")
            return
        if not self.ready:
            yield event.plain_result("资源感知未启用或初始化失败。")
            return
        selected = await self._selection(event, target)
        outcomes = {}
        for identity in selected:
            if identity in self.accounts.items:
                try:
                    outcomes[identity] = await self.accounts.refresh(identity, manual=True)
                except Exception:
                    outcomes[identity] = "failed"
        yield event.plain_result(admin_summary(self.accounts, selected, outcomes=outcomes))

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
