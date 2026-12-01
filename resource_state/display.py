"""Human-facing Chinese output; separate from model context and memory text."""

import re
from datetime import UTC, datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .providers import HOSTS
from .source import amount

SERVICES = {
    "deepseek": "DeepSeek",
    "moonshot": "Moonshot",
    "siliconcloud": "SiliconCloud",
    "chatanywhere": "ChatAnywhere",
    "minimax": "MiniMax",
}
ERRORS = {
    "unsupported_provider": "暂不支持该服务商或接入地址",
    "endpoint_retired": "官方余额接口已停用，暂不支持查询",
    "provider_not_found": "Provider 已停用、删除或更名",
    "credentials_unavailable": "无法取得 Provider 凭据",
    "not_configured": "未配置凭据",
    "authentication_failed": "凭据无效或权限不足",
    "rate_limited": "服务商限流，请稍后重试",
    "network_error": "网络请求失败",
    "http_error": "服务商请求失败",
    "provider_error": "服务商报告查询失败",
    "invalid_response": "服务商响应不完整或格式不符",
    "response_too_large": "服务商响应超出限制",
    "resource_unavailable": "该资源本次未返回",
    "state_invalid": "本地状态异常，已保留原文件",
    "invalid_account_configuration": "账户配置无效",
    "query_or_storage_failed": "查询或状态保存失败",
    "not_monitored": "未纳入监控范围",
    "account_id_conflict": "账户别名与其他 Provider ID 冲突，请修改配置",
    "resource_type_mismatch": "返回的资源类型与所选余额/套餐类型不符",
    "unsupported_resource_type": "不支持所选资源类型",
    "pending": "等待首次采样",
}
BRIDGE = {
    "disabled": "未启用",
    "stored": "已写入重要变化",
    "waiting_for_event": "等待重要变化",
    "unavailable": "Mnemosyne 不可用",
    "unsupported_version": "Mnemosyne 版本暂不兼容",
    "unsupported_interface": "记忆接口不可用",
    "write_failed": "记忆写入失败",
    "memory_input_too_large": "历史事件超出记忆输入限制",
    "write_or_storage_failed": "记忆写入或状态保存失败",
    "declined_or_failed": "写入未被接受",
}


def readable_alias(value):
    # A configured name is optional; digests and credential-like strings are never display names.
    value = " ".join(str(value).split())[:80]
    if re.search(r"[a-fA-F0-9]{12,}|sk-[A-Za-z0-9_-]+", value):
        return ""
    return value


def provider_name(base):
    try:
        host = urlsplit(base).hostname
    except (TypeError, ValueError):
        host = None
    service = HOSTS.get(host)
    if service:
        return SERVICES[service]
    return {
        "api.openai.com": "OpenAI",
        "api.anthropic.com": "Anthropic",
        "generativelanguage.googleapis.com": "Gemini",
        "api.openrouter.ai": "OpenRouter",
        "openrouter.ai": "OpenRouter",
    }.get(host, "未识别服务商")


def local_timestamp(value, zone=None):
    stamp = datetime.fromtimestamp(value, UTC).astimezone(zone)
    minutes = int(stamp.utcoffset().total_seconds() / 60)
    hours, remainder = divmod(abs(minutes), 60)
    offset = f"{'+' if minutes >= 0 else '-'}{hours}"
    if remainder:
        offset += f":{remainder:02d}"
    return stamp.strftime("%Y-%m-%d %H:%M:%S") + f" (UTC{offset})"


def money(value, unit):
    # Keep API precision while providing at least two decimal places.
    integer, _, fraction = format(amount(value), "f").partition(".")
    text = integer + "." + fraction.rstrip("0").ljust(2, "0")
    if unit in ("CNY", "USD"):
        return f"{'¥' if unit == 'CNY' else '$'}{text} ({unit})"
    return f"{text} CA" if unit == "CA" else f"{text}（币种未知）"


def resource_lines(engine, account_error, zone=None):
    snap = engine.state["snapshot"]
    error = engine.state["error"] or account_error
    lines = []
    if not snap:
        return ["  资源未知：" + ERRORS.get(error, "尚无有效观测")]
    if engine.freshness() != "fresh":
        lines.append("  当前余额或配额未知（观测已过期）。")
    elif snap["balance"] is None:
        status = {
            "unlimited": "服务商报告不限量",
            "not_in_plan": "未包含在套餐中",
            "exhausted_or_conflicting": "已耗尽或状态冲突",
        }.get(snap.get("quota_status"), "未返回剩余数量")
        label = "套餐额度" if snap.get("kind") == "quota" else "剩余资源未知"
        lines.append(f"  {label}：{status}")
    else:
        if snap.get("kind") == "quota":
            lines.append(f"  剩余配额：{snap['balance']} %")
        else:
            lines.append("  可用余额：" + money(snap["balance"], snap["currency"]))
            if snap.get("currency_source") == "region":
                lines.append("  币种依据：官方区域推断")
    if engine.freshness() == "fresh" and snap.get("window"):
        begin, end = (local_timestamp(float(value) / 1000, zone) for value in snap["window"])
        lines.append(f"  额度窗口：{begin} 至 {end}（重置）")
    lines.append("  观测时间：" + local_timestamp(snap["observed_at"], zone))
    if error and error != "pending":
        lines.append("  最近查询：" + ERRORS.get(error, "查询或状态处理失败"))
    return lines


def admin_summary(accounts, identities, memory_status=None, outcomes=None):
    lines = ["资源余额汇总"]
    get_config = getattr(accounts.context, "get_config", None)
    host_zone = get_config().get("timezone", "") if get_config else ""
    zone_name = accounts.config.get("display_timezone", "") or host_zone
    try:
        zone = ZoneInfo(zone_name) if zone_name else None
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        try:
            zone = ZoneInfo(host_zone) if host_zone else None
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            zone = None
        lines.append("显示时区无效，已回退默认本地时间。")
    for identity in identities[:32]:
        account = accounts.items.get(identity)
        if not account:
            continue
        lines.append(f"\n{accounts.label(identity)}")
        if outcomes and identity in outcomes:
            lines.append(
                "  "
                + {
                    "cached": "使用缓存",
                    "refreshed": "已刷新",
                    "failed": "刷新失败",
                    "unavailable": "暂不可刷新",
                }.get(outcomes[identity], "未刷新")
            )
        engines = list(account["engines"].items())[:16]
        if not engines:
            lines.append("  " + ERRORS.get(account["error"], "尚无有效观测"))
        for rid, engine in engines:
            if rid.startswith("quota:"):
                _, model, window = rid.split(":", 2)
                period = {"weekly": "每周", "interval": "当前周期"}.get(window, window)
                lines.append(f"  套餐配额：{model}（{period}）")
            lines.extend(resource_lines(engine, account["error"], zone))
    for (name, error), count in list(accounts.unavailable_groups(identities).items())[:32]:
        suffix = f"（{count} 个来源）" if count > 1 else ""
        lines.append(f"\n{name}{suffix}：{ERRORS.get(error, '暂不可查询')}")
    if not identities:
        lines.append("当前没有可查询的资源来源。请检查监控范围和 Provider 配置。")
    if memory_status not in (None, "disabled"):
        lines.append("\n记忆联动：" + BRIDGE.get(memory_status, "暂未成功写入"))
    if outcomes and "cached" in outcomes.values():
        lines.append("\n刷新间隔至少60秒。")
    return "\n".join(lines)
