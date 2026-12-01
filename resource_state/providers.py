"""Verified endpoint adapters. Independent implementation; no Balance Get imports."""

import json
import re
from decimal import Decimal
from urllib.parse import urlsplit

import aiohttp

from .source import QueryError, amount, parse_balance

HOSTS = {
    "api.deepseek.com": "deepseek",
    "api.moonshot.cn": "moonshot",
    "api.siliconflow.cn": "siliconcloud",
    "api.chatanywhere.tech": "chatanywhere",
    "api.chatanywhere.org": "chatanywhere",
    "api.minimaxi.com": "minimax",
    "api.minimax.cn": "minimax",
    "api.minimax.io": "minimax",
}


def recognize(base):
    try:
        url = urlsplit(base)
        if (
            url.scheme != "https"
            or url.netloc.lower() != url.hostname
            or url.query
            or url.fragment
            or url.path.rstrip("/")
            not in (
                ("", "/v1", "/anthropic", "/anthropic/v1")
                if HOSTS.get(url.hostname) == "minimax"
                else ("", "/v1")
            )
        ):
            return None
        return HOSTS.get(url.hostname)
    except (ValueError, TypeError):
        return None


def endpoint(base, key, kind="auto"):
    service = recognize(base)
    if not service:
        raise QueryError("unsupported_provider")
    host = urlsplit(base).hostname
    if service == "siliconcloud":
        raise QueryError("endpoint_retired")
    if service == "minimax":
        if kind == "auto":
            kind = "balance" if key.startswith("sk-api-") else "quota"
        if kind not in ("balance", "quota"):
            raise QueryError("unsupported_resource_type")
        path = "/account/query_balance" if kind == "balance" else "/v1/token_plan/remains"
    else:
        if kind not in ("auto", "balance"):
            raise QueryError("unsupported_resource_type")
        path = {
            "deepseek": "/user/balance",
            "moonshot": "/v1/users/me/balance",
            "chatanywhere": "/v1/query/balance",
        }[service]
    return service, f"https://{host}{path}"


def monetary(value, unit, available=None):
    value = amount(value)
    if available is not None and not isinstance(available, bool):
        raise ValueError("invalid_availability")
    return {
        "balance": str(value),
        "currency": unit,
        "available": available,
        "kind": "money",
        "window": None,
    }


def minimax_currency(data, base_url):
    values = [
        data.get(key) for key in ("currency", "currency_code") if data.get(key) not in (None, "")
    ]
    if values:
        units = {
            value.strip().upper().replace("RMB", "CNY")
            for value in values
            if isinstance(value, str)
        }
        if len(units) == 1 and len(values) == sum(isinstance(v, str) for v in values):
            unit = units.pop()
            if unit in ("CNY", "USD"):
                return unit, "api"
        # An unfamiliar or conflicting declaration must not be overwritten by a regional guess.
        return "account_currency", "unknown"
    if recognize(base_url) == "minimax":
        unit = {"api.minimax.cn": "CNY", "api.minimaxi.com": "CNY", "api.minimax.io": "USD"}.get(
            urlsplit(base_url).hostname
        )
        if unit:
            return unit, "region"
    return "account_currency", "unknown"


def parse_resources(service, data, currency="CNY", kind=None, base_url=None):
    try:
        if not isinstance(data, dict):
            raise ValueError("invalid_response")
        if "base_resp" in data and data["base_resp"]["status_code"] != 0:
            raise QueryError("provider_error")
        if service == "deepseek":
            # Preserve currency-specific values. The old currency selection remains migratable.
            result = {}
            for row in data["balance_infos"]:
                unit = row["currency"]
                if unit not in ("CNY", "USD") or f"balance:{unit}" in result:
                    raise ValueError("invalid_currency")
                result[f"balance:{unit}"] = {
                    **parse_balance(data, unit),
                    "kind": "money",
                    "window": None,
                }
            return result
        if service == "moonshot":
            if data["code"] != 0 or data["status"] is not True:
                raise QueryError("provider_error")
            return {"balance:CNY": monetary(data["data"]["available_balance"], "CNY")}
        if service == "chatanywhere":
            # The documented query result is denominated in CA credits, not USD.
            return {"balance:CA": monetary(data["balanceTotal"], "CA")}
        if service == "minimax":
            money = "available_amount" in data
            quota = "model_remains" in data
            if money == quota or (kind == "quota" and money) or (kind == "balance" and quota):
                raise QueryError("resource_type_mismatch")
            if money:
                unit, basis = minimax_currency(data, base_url)
                # Keep the resource ID stable when the previously unknown unit is resolved.
                return {
                    "balance:account_currency": {
                        **monetary(data["available_amount"], unit),
                        "currency_source": basis,
                    }
                }
            result = {}
            for row in data["model_remains"]:
                model = row["model_name"]
                if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", model):
                    raise ValueError("invalid_model")
                absent = (
                    row.get("current_interval_total_count") == 0
                    and row.get("current_weekly_total_count") == 0
                    and row.get("current_interval_status") == 3
                    and row.get("current_weekly_status") == 3
                )
                for window, prefix, start, end in (
                    ("interval", "current_interval", "start_time", "end_time"),
                    ("weekly", "current_weekly", "weekly_start_time", "weekly_end_time"),
                ):
                    rid = f"quota:{model}:{window}"
                    status = row.get(f"{prefix}_status")
                    percent = row.get(f"{prefix}_remaining_percent")
                    observation = {
                        "balance": None,
                        "currency": "percent",
                        "available": None,
                        "kind": "quota",
                        "window": None,
                        "quota_status": "unknown",
                    }
                    if window == "weekly":
                        boost = row.get("weekly_boost_permille")
                        boost = amount(1000 if boost is None else boost)
                        if boost < 0:
                            raise ValueError("invalid_boost")
                        observation["quota_scale"] = str(boost)
                    if absent:
                        observation.update(available=False, quota_status="not_in_plan")
                    elif status == 3:
                        observation["quota_status"] = "unlimited"
                    elif status == 2 and (percent is None or amount(percent) != 0):
                        observation.update(available=False, quota_status="exhausted_or_conflicting")
                    elif percent is not None:
                        value = amount(percent)
                        if not 0 <= value <= 100:
                            raise ValueError("invalid_percent")
                        if window == "weekly":
                            value = value * boost / 1000
                        observation.update(
                            balance=str(value), available=value > 0, quota_status="reported_percent"
                        )
                    if not absent and row.get(start) is not None and row.get(end) is not None:
                        begin, finish = amount(row[start]), amount(row[end])
                        # Unlimited buckets may have no reset boundary (both timestamps zero).
                        if not (status == 3 and begin == finish == 0):
                            if begin < 0 or finish <= begin or finish > 253402300799000:
                                raise ValueError("invalid_window")
                            # First-party CLI interprets these values as epoch milliseconds.
                            observation["window"] = [str(begin), str(finish)]
                    if rid in result:
                        raise ValueError("duplicate_resource")
                    result[rid] = observation
            return result
        raise QueryError("unsupported_provider")
    except (KeyError, TypeError, ValueError) as exc:
        raise QueryError("invalid_response") from exc


async def query(session, url, key, service):
    # URL must be produced by endpoint(); validate again at the credential boundary.
    expected_service, expected_url = endpoint(
        "https://" + urlsplit(url).netloc,
        key,
        "quota" if url.endswith("/token_plan/remains") else "balance",
    )
    if (service, url) != (expected_service, expected_url):
        raise QueryError("untrusted_endpoint")
    kwargs = {
        "headers": {"Authorization": f"Bearer {key}"},
        "timeout": aiohttp.ClientTimeout(total=10),
        "allow_redirects": False,
    }
    if service == "chatanywhere":
        kwargs["json"] = {}
    try:
        call = session.post if service == "chatanywhere" else session.get
        async with call(url, **kwargs) as response:
            if response.status != 200:
                raise QueryError(
                    "authentication_failed"
                    if response.status in (401, 403)
                    else "rate_limited"
                    if response.status == 429
                    else "http_error"
                )
            body = bytearray()
            async for chunk in response.content.iter_chunked(8192):
                body.extend(chunk)
                if len(body) > 65536:
                    raise QueryError("response_too_large")
            return parse_resources(
                service,
                json.loads(body, parse_float=Decimal),
                kind="quota" if url.endswith("/token_plan/remains") else "balance",
                base_url="https://" + urlsplit(url).hostname,
            )
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise QueryError("network_error") from exc
    except (ValueError, UnicodeError) as exc:
        raise QueryError("invalid_response") from exc
