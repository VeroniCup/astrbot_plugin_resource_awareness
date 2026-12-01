"""Optional compatibility boundary for Mnemosyne 2.6.x's existing tool entry."""

import asyncio

from packaging.version import InvalidVersion, Version


async def remember(context, event, text):
    metadata = context.get_registered_star("astrbot_plugin_mnemosyne")
    if not metadata or not metadata.activated or metadata.star_cls is None:
        return "unavailable"
    try:
        version = Version(metadata.version or "0")
    except InvalidVersion:
        return "unsupported_version"
    if version.release[:2] != (2, 6) or version.is_prerelease:
        return "unsupported_version"
    method = getattr(metadata.star_cls, "remember_memory_tool", None)
    if not callable(method):
        return "unsupported_interface"
    config = getattr(metadata.star_cls, "config", {})
    try:
        limit = int(config.get("max_prompt_chars_for_embedding", 4000))
    except (TypeError, ValueError):
        return "unsupported_interface"
    if len(text) > (limit if limit > 0 else 4000):
        # Do not acknowledge a batch that the upstream tool would silently truncate.
        return "memory_input_too_large"
    try:
        result = await asyncio.wait_for(method(event, text), timeout=30)
    except Exception:
        # Never return/log exception strings from a plugin holding credentials.
        return "write_failed"
    if result in ("已写入长期记忆。", "该内容已写入当前轮次的长期记忆，无需重复写入。"):
        return "stored"
    return "declined_or_failed"
