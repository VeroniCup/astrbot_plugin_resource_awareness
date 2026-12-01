"""DeepSeek's documented balance endpoint; no model or persona assumptions."""

import json
from decimal import Decimal, InvalidOperation

import aiohttp

ENDPOINT = "https://api.deepseek.com/user/balance"


class QueryError(Exception):
    """A safe error code, never an upstream response or credential."""


def amount(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("invalid_amount")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid_amount") from exc
    if not result.is_finite() or abs(result) > Decimal("1e15"):
        raise ValueError("invalid_amount")
    return result


def parse_balance(data: dict, currency: str) -> dict:
    try:
        available = data["is_available"]
        if not isinstance(available, bool):
            raise ValueError("invalid_availability")
        infos = data["balance_infos"]
        matches = [row for row in infos if row["currency"] == currency]
        if len(matches) != 1:
            raise QueryError("currency_missing_or_duplicate")
        value = amount(matches[0]["total_balance"])
        return {"balance": str(value), "currency": currency, "available": available}
    except (KeyError, TypeError, ValueError) as exc:
        raise QueryError("invalid_response") from exc


async def fetch_balance(session: aiohttp.ClientSession, key: str, currency: str) -> dict:
    try:
        async with session.get(
            ENDPOINT,
            headers={"Authorization": f"Bearer {key}"},
            timeout=aiohttp.ClientTimeout(total=10),
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                code = (
                    "authentication_failed"
                    if response.status in (401, 403)
                    else "rate_limited"
                    if response.status == 429
                    else "http_error"
                )
                raise QueryError(code)
            # Bound the body without ever returning/logging it.
            body = bytearray()
            async for chunk in response.content.iter_chunked(8192):
                body.extend(chunk)
                if len(body) > 65536:
                    raise QueryError("response_too_large")
            return parse_balance(json.loads(body), currency)
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise QueryError("network_error") from exc
    except (ValueError, UnicodeError) as exc:
        raise QueryError("invalid_response") from exc
