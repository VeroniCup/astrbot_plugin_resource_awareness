# AstrBot Resource Awareness

[中文](README.md) · [MIT](LICENSE)

**v0.2.0 preview** provides independent multi-provider resource observations for AstrBot. Facts do not prescribe persona, emotions or dialogue. No Balance Get installation is required.

## Providers

| Provider | Resources | Boundaries |
| --- | --- | --- |
| DeepSeek | Available balances, separate CNY/USD resources | Never summed across currencies |
| Moonshot AI | Domestic api.moonshot.cn available balance in CNY | International endpoint not claimed |
| ChatAnywhere | Official POST balance query, reported balanceTotal in CA units | No legacy spending-window estimates; availability unknown when not provided |
| MiniMax CN / international | Pay-as-you-go balance and Token/M Plan quotas | See below |
| SiliconCloud | Recognition with endpoint_retired status | Official /user/info endpoint retired in August 2026; no verified replacement, no fabricated zero balance |

## Setup

Requires AstrBot `>=4.29.4,<5`, Python 3.12+, aiohttp and packaging already supplied by the target host. Install from `https://github.com/VeroniCup/astrbot_plugin_resource_awareness`, the prepared 0.2.0 ZIP, or the plugin directory.

Use `/sid` to obtain the full session UMO and add it to `allowed_sessions`. Empty means no AI injection. `auto_monitor_active` defaults to true: active providers are identified through the host, and credentials are reused only for strictly verified official HTTPS endpoints. New accounts initially report pending until the background collector samples them; request hooks do not issue account API calls.

Use `monitored_provider_ids` to monitor additional host providers. `accounts` supports explicit rows with `id`, optional `provider_id`, optional `base_url` and secret `api_key`, `kind` (auto/balance/quota), polling/threshold policy and `resource_rules`. Extra accounts enter normal AI context and memory only when their aliases are explicitly included in `additional_accounts`. Without an explicit key, overriding a host provider to a different hostname is rejected.

```json
{
  "accounts": [{
    "id": "minimax-plan",
    "base_url": "https://api.minimax.io",
    "api_key": "",
    "kind": "quota",
    "resource_rules": [{
      "resource": "quota:general:weekly",
      "thresholds": ["10", "25"],
      "hysteresis": "2",
      "poll_seconds": 1800,
      "max_age_seconds": 3600
    }]
  }],
  "additional_accounts": ["minimax-plan"]
}
```

Fill credentials through plugin settings, save and reload. Do not use the empty example key for real queries. `detail=summary` hides numeric amounts and thresholds; `exact` exposes fresh numeric observations. Both administrator output and memories follow the selected granularity. A group allowlist authorizes that whole conversation.

Defaults: poll_seconds=900, max_age_seconds=1800, thresholds=["10","30"], hysteresis="2", significant_increase="10". Intervals have a 60-second minimum; thresholds are nonnegative decimal values in each resource's own unit. A resource rule matches an exact ID such as balance:CNY or quota:general:weekly and has full policy defaults in the configuration form. Duplicate endpoint/key pairs share queries and policy, with the first definition winning. Different currencies, account credentials and resource windows stay independent.

## MiniMax semantics

The official CLI verifies both api.minimaxi.com (CN) and api.minimax.io (international): /account/query_balance for secret pay-as-you-go API keys and /v1/token_plan/remains for subscriptions. Auto mode uses its sk-api- key classification; administrators may explicitly select balance or quota. OAuth login/refresh is not implemented.

The monetary schema supplies available_amount without a currency, so the unit is account_currency, never a guessed CNY/USD. Subscription resources are separated by model and interval/weekly window. Only explicit remaining percentages are used; ambiguous usage_count fields are not interpreted as remaining Tokens. Missing percentages mean unknown quantities. Unlimited, absent-plan and exhausted/conflicting states are explicit. Raw weekly percentages are not multiplied by boost factors or converted to Token counts.

Reset boundaries retain server epoch milliseconds. Resources expire at the window end; a changed window establishes a new baseline without false increase/recovery events. Missing boundaries mean unknown reset times. Account sample differences do not establish per-message costs, recharge events or the actor causing an increase.

## Administrator commands

- `/resource [current|all|ID]`: cached resource status. Default current includes explicitly authorized additional accounts.
- `/resource all`: discover all configured host providers and report monitored, unsupported and unavailable sources.
- `/resource_refresh [current|all|ID]`: refresh selected accounts subject to shared endpoint/key throttling.

Administrators may query outside the AI allowlist. Do not run exact-mode commands in unauthorized groups. Background failures back off independently; one unsupported provider does not block the others. Internal provider IDs and raw responses are not placed in AI context.

## Memory, persistence and migration

Current observations are temporary user content, excluded from native AstrBot history, leaving System Prompt unchanged. At most 32 sources and 16 resources per source are rendered. Resource observations, thresholds, freshness, events and memory cursors are independent.

Optional Mnemosyne 2.6.x requires its tool, Embedding provider and vector backend enabled. `memory_enabled` defaults to false; `memory_sessions` must also belong to allowed_sessions. After a real message send, meaningful historical events from the current/authorized extra accounts are coalesced into one background write. No routine snapshots. The per-session write/retry interval defaults to 3600 seconds (minimum 60). Each batch includes up to eight resources and eight events per resource; retention is 24 hours / 128 events per resource. Embedding may cost money. Cross-plugin writes are not transactional, so a crash before local acknowledgement can duplicate a memory. Bridge failure does not disable resource observations.

All v0.1.0 root settings remain recognized. Legacy api_key/currency map to the explicit legacy DeepSeek account. When credential, currency and threshold semantics match, successful observations and memory watermarks migrate from state.json; the old file is preserved. Changed credentials/units/rules establish a new baseline. New state lives in resources/, queries/ and memory-attempts.json under the plugin data directory. Back up corrupt state before recovery.

Keys remain in AstrBot's plaintext configuration; secret only masks the UI. State contains one-way account fingerprints and derived facts, never keys or raw API responses. HTTPS host/path validation rejects userinfo, ports, query parameters and redirects. Other plugins can still summarize model-repeated facts: allowlists and granularity remain the privacy boundary.

## Development and validation

```bash
python -m pip install -r requirements.txt ruff==0.15.22
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python scripts/build.py
```

See [development/research](DEVELOPMENT.md), [contribution guide](CONTRIBUTING.md) and [release preparation](RELEASE_NOTES_0.2.0.md). Tests use mocked provider responses; optional host and Mnemosyne source probes are reported separately. No authenticated account query, live QQ conversation or actual vector write is claimed. Preparing a ZIP does not publish a Release.

Inspired by [Balance Get by SakuraChiyo0v0](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get). Its README and LICENSE disagree; this MIT project independently implements equivalent capabilities without copying its source.
