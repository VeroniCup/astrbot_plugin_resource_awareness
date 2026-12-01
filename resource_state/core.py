"""Small persistent state machine. No AstrBot or memory database dependency."""

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from .source import QueryError, amount


@dataclass(frozen=True)
class Settings:
    key: str = field(repr=False)
    currency: str
    poll_seconds: int
    max_age: int
    thresholds: tuple[Decimal, ...]
    hysteresis: Decimal
    significant_increase: Decimal
    sessions: tuple[str, ...]
    detail: str
    memory_enabled: bool
    memory_sessions: tuple[str, ...]
    memory_interval: int

    @classmethod
    def from_config(cls, config):
        thresholds = tuple(sorted({amount(v) for v in config.get("thresholds", ["10", "30"])}))
        hysteresis = amount(config.get("hysteresis", "2"))
        increase = amount(config.get("significant_increase", "10"))
        currency = config.get("currency", "CNY")
        detail = config.get("detail", "summary")
        if (
            len(thresholds) > 8
            or any(v < 0 for v in thresholds)
            or hysteresis <= 0
            or increase <= 0
            or currency not in ("CNY", "USD", "CA", "account_currency", "percent")
            or detail not in ("summary", "exact")
        ):
            raise ValueError("invalid_resource_configuration")
        sessions = tuple(dict.fromkeys(config.get("allowed_sessions", [])))
        if len(sessions) > 100 or not all(
            isinstance(s, str) and 0 < len(s) <= 512 for s in sessions
        ):
            raise ValueError("invalid_sessions")
        return cls(
            key=str(config.get("api_key", "")).strip(),
            currency=currency,
            poll_seconds=max(60, int(config.get("poll_seconds", 900))),
            max_age=max(60, int(config.get("max_age_seconds", 1800))),
            thresholds=thresholds,
            hysteresis=hysteresis,
            significant_increase=increase,
            sessions=sessions,
            detail=detail,
            memory_enabled=bool(config.get("memory_enabled", False)),
            memory_sessions=tuple(s for s in config.get("memory_sessions", []) if s in sessions),
            memory_interval=max(60, int(config.get("memory_interval_seconds", 3600))),
        )

    def fingerprint(self):
        # Reset old account/rule state when credentials or threshold semantics change.
        value = [self.key, self.currency, list(map(str, self.thresholds)), str(self.hysteresis)]
        return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def timestamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds")


class ResourceState:
    def __init__(self, settings, storage, fetch, clock=time.time):
        self.settings = settings
        self.storage = storage
        self.fetch = fetch
        self.clock = clock
        self.lock = asyncio.Lock()
        self.state = {
            "schema": 1,
            "fingerprint": settings.fingerprint(),
            "snapshot": None,
            "last_attempt": 0,
            "error": None,
            "low": {},
            "sequence": 0,
            "events": [],
            "deliveries": {},
        }

    async def load(self):
        saved = await self.storage.load()
        if saved is not None:
            if not isinstance(saved, dict) or saved.get("schema") != 1:
                raise ValueError("unsupported_state_schema")
            if saved.get("fingerprint") == self.settings.fingerprint():
                if not self.state.keys() <= saved.keys():
                    raise ValueError("incomplete_state")
                if not isinstance(saved["events"], list) or len(saved["events"]) > 128:
                    raise ValueError("invalid_events")
                if not isinstance(saved["low"], dict) or any(
                    not isinstance(v, bool) for v in saved["low"].values()
                ):
                    raise ValueError("invalid_threshold_state")
                if type(saved["sequence"]) is not int or saved["sequence"] < 0:
                    raise ValueError("invalid_sequence")
                timestamp(saved["last_attempt"])
                if not isinstance(saved["deliveries"], dict):
                    raise ValueError("invalid_deliveries")
                for delivery in saved["deliveries"].values():
                    timestamp(delivery.get("attempt_at", 0))
                    if type(delivery.get("cursor", 0)) is not int:
                        raise ValueError("invalid_cursor")
                for event in saved["events"]:
                    if event["kind"] not in EVENT_LABELS:
                        raise ValueError("invalid_event")
                    if type(event["id"]) is not int or not 0 < event["id"] <= saved["sequence"]:
                        raise ValueError("invalid_event_id")
                    if event["threshold"] is not None:
                        amount(event["threshold"])
                    timestamp(event["at"])
                if saved["snapshot"]:
                    if saved["snapshot"]["balance"] is not None:
                        amount(saved["snapshot"]["balance"])
                    timestamp(saved["snapshot"]["observed_at"])
                    if (
                        saved["snapshot"]["available"] is not None
                        and not isinstance(saved["snapshot"]["available"], bool)
                        or saved["snapshot"]["currency"] != self.settings.currency
                    ):
                        raise ValueError("invalid_snapshot")
                    if "delta" in saved["snapshot"]:
                        amount(saved["snapshot"]["delta"])
                        timestamp(saved["snapshot"]["previous_observed_at"])
                self.state = saved
        # Do not retain delivery identifiers for removed sessions.
        self.state["deliveries"] = {
            s: v for s, v in self.state["deliveries"].items() if s in self.settings.memory_sessions
        }

    async def refresh(self):
        async with self.lock:
            now = self.clock()
            # Applies to manual refreshes too, and coalesces concurrent callers.
            if 0 <= now - self.state["last_attempt"] < 60 and self.state["last_attempt"]:
                return False
            self.state["last_attempt"] = now
            if not self.settings.key:
                self.state["error"] = "not_configured"
            else:
                try:
                    observation = await self.fetch()
                except QueryError as exc:
                    self.state["error"] = str(exc)
                else:
                    self.observe(observation, now)
            await self.storage.save(self.state)
            return True

    def observe(self, observation, now):
        previous = self.state["snapshot"]
        if (
            previous
            and previous.get("window") == observation.get("window")
            and previous.get("quota_scale", "1000") == observation.get("quota_scale", "1000")
            and observation["available"] is not None
            and previous["available"] is not None
            and observation["available"] != previous["available"]
        ):
            self.add_event(
                "availability_restored" if observation["available"] else "availability_lost", now
            )
        value = amount(observation["balance"]) if observation["balance"] is not None else None
        if previous and (
            previous.get("window") != observation.get("window")
            or previous.get("quota_scale", "1000") != observation.get("quota_scale", "1000")
            or previous["balance"] is None
            or value is None
        ):
            previous = None
            self.state["low"] = {}
        if previous:
            delta = value - amount(previous["balance"])
            if delta >= self.settings.significant_increase:
                self.add_event("balance_increased", now)
        for threshold in self.settings.thresholds if value is not None else ():
            key = str(threshold)
            was_low = self.state["low"].get(key, value <= threshold)
            low = value < threshold + self.settings.hysteresis if was_low else value <= threshold
            if previous and low != was_low:
                self.add_event("threshold_entered" if low else "threshold_recovered", now, key)
            self.state["low"][key] = low
        self.state["snapshot"] = {**observation, "observed_at": now}
        if previous:
            self.state["snapshot"]["delta"] = str(value - amount(previous["balance"]))
            self.state["snapshot"]["previous_observed_at"] = previous["observed_at"]
        self.state["error"] = None
        self.state["events"] = [e for e in self.state["events"] if now - e["at"] <= 86400][-128:]

    def add_event(self, kind, now, threshold=None):
        self.state["sequence"] += 1
        self.state["events"].append(
            {
                "id": self.state["sequence"],
                "kind": kind,
                "at": now,
                "threshold": threshold,
            }
        )

    def freshness(self):
        snap = self.state["snapshot"]
        if not snap:
            return "unknown"
        window = snap.get("window")
        if window and self.clock() * 1000 >= float(window[1]):
            return "stale"
        age = self.clock() - snap["observed_at"]
        return "fresh" if 0 <= age <= self.settings.max_age else "stale"

    def render(self, exact=None):
        exact = self.settings.detail == "exact" if exact is None else exact
        snap = self.state["snapshot"]
        lines = [
            "[resource_awareness: current account observation]",
            getattr(self, "source_label", "Source: DeepSeek official balance API."),
        ]
        query_status = self.state["error"] or ("ok" if snap else "pending")
        lines.append(f"Freshness: {self.freshness()}; last_query: {query_status}.")
        if snap:
            lines.append(f"Observed at: {timestamp(snap['observed_at'])}.")
            if self.freshness() == "fresh":
                lines.append(f"Reported resource availability: {snap['available']}.")
                lines.append(
                    f"Resource type: {snap.get('kind', 'money')}; unit: {snap['currency']}; quota status: {snap.get('quota_status', 'n/a')}."
                )
                if snap.get("currency_source") == "region":
                    lines.append("Currency inferred from the verified official API region.")
                if snap.get("window"):
                    lines.append(
                        f"Quota window: {timestamp(float(snap['window'][0]) / 1000)} to "
                        f"{timestamp(float(snap['window'][1]) / 1000)} (reset)."
                    )
                low = any(self.state["low"].values()) if snap["balance"] is not None else "unknown"
                lines.append(f"Below configured threshold (with recovery hysteresis): {low}.")
                if exact and snap["balance"] is not None:
                    lines.append(
                        f"Observed remaining resource: {snap['balance']} {snap['currency']}."
                    )
                if "delta" in snap:
                    delta = amount(snap["delta"])
                    change = "increased" if delta > 0 else "decreased" if delta < 0 else "unchanged"
                    value = f" ({snap['delta']} {snap['currency']})" if exact else ""
                    lines.append(
                        f"Observed resource {change}{value} since sample at "
                        f"{timestamp(snap['previous_observed_at'])}; not a per-message cost."
                    )
            else:
                lines.append(
                    "Current resources and availability are unknown; cached observation has expired."
                )
        recent = [e for e in self.state["events"] if 0 <= self.clock() - e["at"] <= 86400]
        for event in recent[-4:]:
            lines.append(
                f"Historical change at {timestamp(event['at'])}: {EVENT_LABELS[event['kind']]}."
            )
        lines.append(
            "Historical memories are not current observations. Changes do not establish recharge "
            "or per-message cost. Do not memorize routine snapshots."
        )
        return "\n".join(lines)

    def pending(self, session):
        delivery = self.state["deliveries"].get(session, {})
        now = self.clock()
        if now - delivery.get("attempt_at", 0) < self.settings.memory_interval:
            return []
        return [
            e.copy()
            for e in self.state["events"]
            if e["id"] > delivery.get("cursor", 0) and 0 <= now - e["at"] <= 86400
        ]

    async def mark_attempt(self, session):
        async with self.lock:
            delivery = self.state["deliveries"].setdefault(session, {})
            delivery["attempt_at"] = self.clock()
            await self.storage.save(self.state)

    async def mark_delivered(self, session, cursor):
        async with self.lock:
            self.state["deliveries"].setdefault(session, {})["cursor"] = cursor
            await self.storage.save(self.state)

    def memory_text(self, events):
        lines = [
            getattr(self, "source_label", "DeepSeek API")
            + " historical resource events (not current account state)."
        ]
        for event in events[-8:]:
            line = f"{timestamp(event['at'])}: {EVENT_LABELS[event['kind']]}"
            if self.settings.detail == "exact" and event["threshold"] is not None:
                line += f" (threshold {event['threshold']} {self.settings.currency})"
            lines.append(f"{line}.")
        lines.append(
            "These observations do not establish a recharge, its actor, or a per-message cost. "
            "For current resources use a fresh resource_awareness observation."
        )
        return "\n".join(lines)


EVENT_LABELS = {
    "balance_increased": "a significant resource increase was observed; cause unknown",
    "availability_lost": "the API reported this resource unavailable",
    "availability_restored": "the API reported this resource available again",
    "threshold_entered": "resource crossed into a configured low-resource range",
    "threshold_recovered": "resource recovered beyond a configured threshold and hysteresis",
}
