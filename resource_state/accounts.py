"""Account discovery and independent resource engines, with shared endpoint throttling."""

import asyncio
import hashlib
import time
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import urlsplit

from .core import ResourceState, Settings, timestamp
from .display import SERVICES, provider_name, readable_alias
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
        self.source_names = {}
        self.bindings = {}
        self.monitored = set()
        self.configured = set()
        self.policy_order = {}
        self.lock = asyncio.Lock()

    async def configure(self):
        legacy = str(self.config.get("api_key", "")).strip()
        if legacy:
            self.configured.add("legacy")
            self.policy_order["legacy"] = 0
            identity = await self.add("legacy", "https://api.deepseek.com", legacy, self.config)
            try:
                await self.engine(
                    identity,
                    f"balance:{self.config.get('currency', 'CNY')}",
                    self.config.get("currency", "CNY"),
                )
            except Exception:
                self.items[identity].update(error="state_invalid", disabled=True)
        explicit = set()
        listing = getattr(self.context, "get_all_providers", lambda: [])
        provider_ids = {p.provider_config["id"] for p in listing()}
        if legacy and "legacy" in provider_ids:
            raise ValueError("legacy_account_id_conflicts_with_provider")
        for row in self.config.get("accounts", []):
            alias = row.get("id", "")
            if (
                not isinstance(alias, str)
                or not alias
                or alias in ("all", "current", "monitored", "legacy")
            ):
                raise ValueError("invalid_account_id")
            if alias in provider_ids and row.get("provider_id") != alias:
                raise ValueError("account_id_conflicts_with_provider")
            if alias in explicit:
                raise ValueError("duplicate_account_id")
            explicit.add(alias)
            self.configured.add(alias)
            self.policy_order[alias] = len(explicit)
            try:
                provider_id = row.get("provider_id", "")
                provider = self.context.get_provider_by_id(provider_id) if provider_id else None
                if provider:
                    await self.provider(provider, alias, row)
                elif provider_id:
                    self.bindings[alias] = (provider_id, row)
                    self.errors[alias] = "provider_not_found"
                else:
                    await self.add(alias, row.get("base_url", ""), row.get("api_key", ""), row)
            except Exception:
                self.aliases.pop(alias, None)
                self.errors[alias] = "invalid_account_configuration"
        await self.sync()

    async def sync(self, discover_all=False):
        """Rebind live provider objects before sampling; never make account API calls."""
        listing = getattr(self.context, "get_all_providers", None)
        providers = {p.provider_config["id"]: p for p in listing()} if listing else None
        wanted = set(self.configured) | set(self.config.get("monitored_provider_ids", []))
        if self.config.get("monitor_all_providers", False) and providers is not None:
            wanted.update(providers)
        for alias in wanted - self.configured:
            self.bindings.setdefault(alias, (alias, {}))
        if discover_all and providers is not None:
            for alias in providers:
                self.bindings.setdefault(alias, (alias, {}))
        if self.config.get("auto_monitor_active", True):
            for umo in self.config.get("allowed_sessions", []):
                alias = await self.active(SimpleNamespace(unified_msg_origin=umo))
                if alias:
                    wanted.add(alias)
        self.monitored = wanted
        getter = getattr(self.context, "get_provider_by_id", None)
        for alias, (provider_id, options) in list(self.bindings.items()):
            if providers is not None and alias in providers and provider_id != alias:
                self.aliases.pop(alias, None)
                self.errors[alias] = "account_id_conflict"
                continue
            if providers is None and getter is None:
                continue
            provider = providers.get(provider_id) if providers is not None else getter(provider_id)
            if provider is None:
                self.aliases.pop(alias, None)
                self.errors[alias] = "provider_not_found"
                continue
            try:
                await self.provider(provider, alias, options, monitor=alias in wanted)
            except Exception:
                self.aliases.pop(alias, None)
                self.errors[alias] = "credentials_unavailable"
        referenced = set(self.aliases.values())
        self.items = {key: value for key, value in self.items.items() if key in referenced}

    def monitored_identities(self):
        return {
            self.aliases[name]
            for name in self.monitored
            if name in self.aliases and not self.items[self.aliases[name]].get("disabled")
        }

    async def provider(self, provider, alias=None, options=None, monitor=True):
        cfg = provider.provider_config
        if alias is None:
            name = cfg.get("id", "unknown")
            if name == "legacy" and name in self.configured:
                self.aliases.pop(name, None)
                self.errors[name] = "account_id_conflict"
                return None
            if name in self.configured and name in self.bindings and self.bindings[name][0] != name:
                self.aliases.pop(name, None)
                self.errors[name] = "account_id_conflict"
                return None
        alias = alias or cfg.get("id", "unknown")
        if options is None and alias in self.bindings and self.bindings[alias][0] == cfg.get("id"):
            options = self.bindings[alias][1]
        options = options or {}
        self.bindings[alias] = (cfg.get("id", alias), options)
        base = options.get("base_url") or cfg.get("api_base", "")
        self.source_names[alias] = provider_name(base)
        # Never obtain credentials for unknown hosts or a different explicit service host.
        if not recognize(base) or (
            options.get("base_url")
            and not options.get("api_key")
            and urlsplit(base).hostname != urlsplit(cfg.get("api_base", "")).hostname
        ):
            self.aliases.pop(alias, None)
            self.errors[alias] = "unsupported_provider"
            return None
        try:
            # Retired/unsupported endpoints must not even obtain a provider credential.
            endpoint(base, "", options.get("kind", "auto"))
            key = options.get("api_key") or provider.get_current_key()
            if not isinstance(key, str):
                raise QueryError("credentials_unavailable")
        except QueryError as exc:
            self.aliases.pop(alias, None)
            self.errors[alias] = str(exc)
            return None
        except Exception:
            self.aliases.pop(alias, None)
            self.errors[alias] = "credentials_unavailable"
            return None
        return await self.add(alias, base, key.strip(), options, monitor=monitor)

    async def add(self, alias, base, key, options, monitor=True):
        if not isinstance(key, str):
            raise ValueError("invalid_credential_type")
        key = key.strip()
        self.source_names[alias] = provider_name(base)
        try:
            service, url = endpoint(base, key, options.get("kind", "auto"))
        except QueryError as exc:
            self.aliases.pop(alias, None)
            self.errors[alias] = str(exc)
            return None
        if monitor:
            self.monitored.add(alias)
        identity = hashlib.sha256((url + "\0" + key).encode()).hexdigest()
        async with self.lock:
            if alias in self.aliases and self.aliases[alias] != identity:
                # Credential rotation detaches the old account from this provider immediately.
                self.aliases.pop(alias)
            self.aliases[alias] = identity
            self.errors.pop(alias, None)
            priority = self.policy_order.get(alias, len(self.config.get("accounts", [])) + 1)
            merged = {
                **self.config,
                **{k: v for k, v in options.items() if k != "api_key"},
                "api_key": key,
            }
            if identity in self.items and priority < self.items[identity]["policy_priority"]:
                # Explicit policies keep precedence even if an active-provider hook saw a new Key first.
                account = self.items[identity]
                resources = [
                    (rid, engine.settings.currency) for rid, engine in account["engines"].items()
                ]
                account.update(
                    settings=Settings.from_config(merged),
                    options=options,
                    policy_priority=priority,
                    engines={},
                )
                for rid, unit in resources:
                    await self.engine(identity, rid, unit)
            if identity not in self.items:
                self.items[identity] = {
                    "policy_priority": priority,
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
                    if (
                        service == "deepseek"
                        and not self.items[identity]["engines"]
                        and (self.directory / "state.json").exists()
                    ):
                        await self.engine(
                            identity,
                            f"balance:{self.config.get('currency', 'CNY')}",
                            self.config.get("currency", "CNY"),
                        )
                    checkpoint = await JsonStorage(
                        self.directory / "queries" / f"{identity}.json"
                    ).load()
                    if checkpoint:
                        for field in ("attempt", "due"):
                            value = checkpoint[field]
                            if value is None and field == "attempt":
                                continue
                            if type(value) not in (int, float):
                                raise ValueError("invalid_query_checkpoint")
                            timestamp(value)
                        if type(checkpoint["failures"]) is not int or checkpoint["failures"] < 0:
                            raise ValueError("invalid_query_failures")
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
                await self.provider(
                    provider,
                    monitor=self.config.get("auto_monitor_active", True)
                    or alias in self.configured
                    or alias in self.config.get("monitored_provider_ids", []),
                )
            return alias
        except Exception:
            return None

    def selected(self, alias, all_accounts=False, extras=True):
        names = list(self.aliases) + list(self.errors) if all_accounts else [alias]
        if not all_accounts and extras:
            names += self.config.get("additional_accounts", [])
            if self.config.get("api_key"):
                names.append("legacy")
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
                and account["service"] == "deepseek"
                and rid == f"balance:{self.config.get('currency', 'CNY')}"
            ):
                old = ResourceState(
                    settings, JsonStorage(self.directory / "state.json"), None, self.clock
                )
                await old.load()
                engine.state = old.state
            engine.state.update(resource_id=rid, unit=unit)
            account["engines"][rid] = engine
            if engine.state["last_attempt"]:
                account["attempt"] = max(account["attempt"] or 0, engine.state["last_attempt"])
        engine = account["engines"][rid]
        if (
            account["service"] == "minimax"
            and rid == "balance:account_currency"
            and engine.settings.currency != unit
        ):
            old_unit = engine.settings.currency
            settings = replace(engine.settings, currency=unit)
            if old_unit == "account_currency" and unit in ("CNY", "USD"):
                # Same raw amount/unit, now identified. Preserve events, thresholds and watermarks.
                engine.settings = settings
                engine.state["fingerprint"] = settings.fingerprint()
                if engine.state["snapshot"]:
                    engine.state["snapshot"]["currency"] = unit
            else:
                # Different known units are not comparable; keep the normal fresh-baseline policy.
                engine = ResourceState(settings, engine.storage, None, self.clock)
                account["engines"][rid] = engine
            engine.state.update(resource_id=rid, unit=unit)
        engine.source_label = self.source_label(identity, rid)
        return engine

    async def refresh(self, identity, manual=False):
        account = self.items.get(identity)
        if account is None:
            return "not_monitored"
        async with account["lock"]:
            if account.get("disabled") or account.get("initializing"):
                return "unavailable"
            now = self.clock()
            if account["attempt"] is not None and 0 <= now - account["attempt"] < 60:
                return "cached"
            if not manual and now < account["due"]:
                return "cached"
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
            return "failed" if account["error"] else "refreshed"

    def label(self, identity):
        account = self.items[identity]
        service = SERVICES[account["service"]]
        aliases = sorted(name for name, key in self.aliases.items() if key == identity)
        explicit = [name for name in aliases if name in self.configured and name != "legacy"]
        if explicit:
            alias = readable_alias(explicit[0])
            if alias:
                return f"{service} · {alias}"
        peers = sorted(
            (key for key, item in self.items.items() if item["service"] == account["service"]),
            key=lambda key: sorted(name for name, value in self.aliases.items() if value == key),
        )
        return service if len(peers) == 1 else f"{service} · 账户 {peers.index(identity) + 1}"

    def source_label(self, identity, rid):
        account = self.items[identity]
        if rid.startswith("quota:"):
            _, model, window = rid.split(":", 2)
            resource = f"{model} 套餐{'周' if window == 'weekly' else '周期'}额度"
        else:
            engine = account["engines"].get(rid)
            unit = engine.settings.currency if engine else rid.removeprefix("balance:")
            resource = "余额 " + unit
            if engine and (engine.state["snapshot"] or {}).get("currency_source") == "region":
                resource += "（按官方区域推断币种）"
        return f"Source: {self.label(identity)}; {resource}"

    def update_labels(self):
        for identity, account in self.items.items():
            for rid, engine in account["engines"].items():
                engine.source_label = self.source_label(identity, rid)

    def unavailable_groups(self, identities):
        groups = {}
        for identity in dict.fromkeys(identities):
            if identity not in self.items:
                group = (
                    self.source_names.get(identity, "未识别服务商"),
                    self.errors.get(identity, "not_monitored"),
                )
                groups[group] = groups.get(group, 0) + 1
        return groups

    def render(self, identities, limit=None):
        self.update_labels()
        lines = []
        for identity in identities[:32]:
            account = self.items.get(identity)
            if account:
                lines.append(f"{self.label(identity)}: {account['error'] or 'ok'}")
                lines.extend(e.render() for e in list(account["engines"].values())[:16])
        for (name, error), count in list(self.unavailable_groups(identities).items())[:32]:
            lines.append(f"{name}: {error} ({count} 个来源); current resources unknown.")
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
