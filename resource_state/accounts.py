"""Account discovery and independent resource engines, with shared endpoint throttling."""

import asyncio
import hashlib
import time
from dataclasses import replace
from urllib.parse import urlsplit

from .core import ResourceState, Settings
from .providers import endpoint, query, recognize
from .source import QueryError
from .storage import JsonStorage


class Accounts:
    def __init__(self, config, context, session, directory, clock=time.time):
        self.config, self.context, self.session, self.directory = (
            config,
            context,
            session,
            directory,
        )
        self.clock = clock
        self.items = {}
        self.aliases = {}
        self.errors = {}
        self.lock = asyncio.Lock()

    async def configure(self):
        legacy = self.config.get("api_key", "")
        if legacy:
            identity = await self.add("legacy", "https://api.deepseek.com", legacy, self.config)
            try:
                await self.engine(
                    identity,
                    f"balance:{self.config.get('currency', 'CNY')}",
                    self.config.get("currency", "CNY"),
                )
            except Exception:
                self.items[identity].update(error="state_invalid", disabled=True)
        for row in self.config.get("accounts", []):
            alias = row.get("id", "")
            if not isinstance(alias, str) or not alias or alias in ("all", "current", "legacy"):
                raise ValueError("invalid_account_id")
            try:
                provider_id = row.get("provider_id", "")
                provider = self.context.get_provider_by_id(provider_id) if provider_id else None
                if provider:
                    await self.provider(provider, alias, row)
                else:
                    await self.add(alias, row.get("base_url", ""), row.get("api_key", ""), row)
            except Exception:
                self.aliases.pop(alias, None)
                self.errors[alias] = "invalid_account_configuration"
        for provider_id in self.config.get("monitored_provider_ids", []):
            provider = self.context.get_provider_by_id(provider_id)
            if provider:
                await self.provider(provider)
            else:
                self.errors[provider_id] = "provider_not_found"

    async def provider(self, provider, alias=None, options=None):
        cfg = provider.provider_config
        alias = alias or cfg.get("id", "unknown")
        options = options or {}
        base = options.get("base_url") or cfg.get("api_base", "")
        # Never obtain credentials for unknown hosts or a different explicit service host.
        if not recognize(base) or (
            options.get("base_url")
            and not options.get("api_key")
            and urlsplit(base).hostname != urlsplit(cfg.get("api_base", "")).hostname
        ):
            self.aliases.pop(alias, None)
            self.errors[alias] = "unsupported_provider"
            return None
        key = options.get("api_key") or provider.get_current_key()
        return await self.add(alias, base, key, options)

    async def add(self, alias, base, key, options):
        try:
            service, url = endpoint(base, key, options.get("kind", "auto"))
        except QueryError as exc:
            self.aliases.pop(alias, None)
            self.errors[alias] = str(exc)
            return None
        identity = hashlib.sha256((url + "\0" + key).encode()).hexdigest()
        async with self.lock:
            if alias in self.aliases and self.aliases[alias] != identity:
                # Credential rotation detaches the old account from this provider immediately.
                self.aliases.pop(alias)
            self.aliases[alias] = identity
            self.errors.pop(alias, None)
            if identity not in self.items:
                merged = {
                    **self.config,
                    **{k: v for k, v in options.items() if k not in ("api_key",)},
                }
                merged["api_key"] = key
                self.items[identity] = {
                    "service": service,
                    "url": url,
                    "key": key,
                    "settings": Settings.from_config(merged),
                    "options": options,
                    "engines": {},
                    "lock": asyncio.Lock(),
                    "attempt": None,
                    "due": 0,
                    "failures": 0,
                    "error": "pending",
                    "initializing": True,
                }
                try:
                    # Discover persisted resources, but do not issue a query on a request hook.
                    prefix = self.directory / "resources" / identity
                    for path in sorted(prefix.glob("*.json")):
                        saved = await JsonStorage(path).load()
                        rid = saved.get("resource_id")
                        unit = saved.get("unit")
                        if isinstance(rid, str) and isinstance(unit, str):
                            await self.engine(identity, rid, unit)
                    checkpoint = await JsonStorage(
                        self.directory / "queries" / f"{identity}.json"
                    ).load()
                    if checkpoint:
                        for field in ("attempt", "due", "failures"):
                            self.items[identity][field] = checkpoint[field]
                except Exception:
                    self.items[identity]["error"] = "state_invalid"
                    self.items[identity]["disabled"] = True
                    self.items[identity]["engines"].clear()
                finally:
                    self.items[identity]["initializing"] = False
        return identity

    async def active(self, event):
        method = getattr(self.context, "get_using_provider_async", None)
        if not method:
            return "legacy" if "legacy" in self.aliases else None
        try:
            provider = await method(umo=event.unified_msg_origin)
            if not provider:
                return None
            alias = provider.provider_config.get("id", "unknown")
            if self.config.get("auto_monitor_active", True) or alias in self.aliases:
                await self.provider(provider)
            return alias
        except Exception:
            return None

    def selected(self, alias, all_accounts=False, extras=True):
        names = list(self.aliases) + list(self.errors) if all_accounts else [alias]
        if not all_accounts and extras:
            names += self.config.get("additional_accounts", [])
        result = []
        seen = set()
        for name in names:
            identity = self.aliases.get(name)
            item = identity or name
            if item and item not in seen:
                seen.add(item)
                result.append(item)
        return result

    async def engine(self, identity, rid, unit):
        account = self.items[identity]
        if rid not in account["engines"]:
            overrides = account["options"].get("resource_rules", [])
            rule = next((r for r in overrides if r.get("resource") == rid), {})
            settings = replace(account["settings"], currency=unit)
            if rule:
                values = {
                    **self.config,
                    **account["options"],
                    **rule,
                    "api_key": account["key"],
                    "currency": unit,
                }
                settings = Settings.from_config(values)
            path = (
                self.directory
                / "resources"
                / identity
                / (hashlib.sha256(rid.encode()).hexdigest() + ".json")
            )
            engine = ResourceState(settings, JsonStorage(path), None, self.clock)
            await engine.load()
            if (
                not path.exists()
                and identity == self.aliases.get("legacy")
                and rid == f"balance:{self.config.get('currency', 'CNY')}"
            ):
                old = ResourceState(
                    settings, JsonStorage(self.directory / "state.json"), None, self.clock
                )
                await old.load()
                engine.state = old.state
            engine.source_label = (
                f"Source: {account['service']}; account {identity[:12]}; resource {rid}"
            )
            engine.state.update(resource_id=rid, unit=unit)
            account["engines"][rid] = engine
            if engine.state["last_attempt"]:
                account["attempt"] = max(account["attempt"] or 0, engine.state["last_attempt"])
        return account["engines"][rid]

    async def refresh(self, identity, manual=False):
        account = self.items[identity]
        async with account["lock"]:
            if account.get("disabled") or account.get("initializing"):
                return
            now = self.clock()
            if account["attempt"] is not None and 0 <= now - account["attempt"] < 60:
                return
            if not manual and now < account["due"]:
                return
            account["attempt"] = now
            try:
                if not account["key"]:
                    raise QueryError("not_configured")
                resources = await query(
                    self.session, account["url"], account["key"], account["service"]
                )
                if not resources:
                    raise QueryError("resource_unavailable")
                for rid, observation in resources.items():
                    engine = await self.engine(identity, rid, observation["currency"])
                    last = engine.state["last_attempt"]
                    if not manual and last and 0 <= now - last < engine.settings.poll_seconds:
                        continue
                    engine.state["last_attempt"] = now
                    engine.observe(observation, now)
                    await engine.storage.save(engine.state)
                for rid, engine in account["engines"].items():
                    if rid not in resources:
                        engine.state["error"] = "resource_unavailable"
                        engine.state["snapshot"] = None
                        await engine.storage.save(engine.state)
                account["error"], account["failures"] = None, 0
            except Exception as exc:
                account["error"] = (
                    str(exc) if isinstance(exc, QueryError) else "query_or_storage_failed"
                )
                account["failures"] += 1
                for engine in account["engines"].values():
                    engine.state["error"] = account["error"]
                    await engine.storage.save(engine.state)
            periods = [e.settings.poll_seconds for e in account["engines"].values()]
            interval = min(periods or [account["settings"].poll_seconds])
            account["due"] = now + min(
                interval * 2 ** min(account["failures"], 4), max(86400, interval)
            )
            await JsonStorage(self.directory / "queries" / f"{identity}.json").save(
                {field: account[field] for field in ("attempt", "due", "failures")}
            )

    def render(self, identities, limit=None, admin=False):
        lines = []
        for identity in identities[:32]:
            if admin:
                aliases = [name for name, key in self.aliases.items() if key == identity]
                lines.append(f"Selected IDs: {aliases or [identity]!r}")
            account = self.items.get(identity)
            if not account:
                lines.append("Resource source: " + self.errors.get(identity, "not_monitored"))
            else:
                lines.append(
                    f"Account {identity[:12]} ({account['service']}): {account['error'] or 'ok'}"
                )
                lines.extend(e.render() for e in list(account["engines"].values())[:16])
        if limit is not None:
            bounded = []
            size = 0
            for block in lines:
                if size + len(block) + 1 > limit - 100:
                    bounded.append("[Additional resource blocks omitted by context budget.]")
                    break
                bounded.append(block)
                size += len(block) + 1
            lines = bounded
        return "\n".join(lines) or "Current provider resources: unsupported or not monitored."
