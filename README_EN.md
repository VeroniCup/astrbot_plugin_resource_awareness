# AstrBot Resource Awareness

[中文](README.md) · [MIT](LICENSE)

**v0.2.2** provides independent multi-provider resource observations for AstrBot. Facts do not prescribe persona, emotions or dialogue. No Balance Get installation is required.

## Providers

| Provider | Resources | Boundaries |
| --- | --- | --- |
| DeepSeek | Available balances, separate CNY/USD resources | Never summed across currencies |
| Moonshot AI | Domestic api.moonshot.cn available balance in CNY | International endpoint not claimed |
| ChatAnywhere | Official POST balance query, reported balanceTotal in CA units | No legacy spending-window estimates; availability unknown when not provided |
| MiniMax CN / international | Pay-as-you-go balance and Token/M Plan quotas | See below |
| SiliconCloud | Recognition with endpoint_retired status | Official /user/info endpoint retired in August 2026; no verified replacement, no fabricated zero balance |

## Setup

Requires AstrBot `>=4.29.4,<5`, Python 3.12+, aiohttp and packaging already supplied by the target host. Version 0.2.2 has passed local deployment acceptance. Install from the repository or build the 0.2.2 ZIP locally; no GitHub Release has been created.

Use `/sid` to obtain the full session UMO and add it to `allowed_sessions`. Empty denies both AI injection and administrator resource commands. `auto_monitor_active` defaults to true: active providers are identified through the host, and credentials are reused only for strictly verified official HTTPS endpoints. New accounts initially report pending until the background collector samples them; request hooks do not issue account API calls.

No duplicate Key entry is needed. Use `monitored_provider_ids` to monitor selected additional host providers, or `monitor_all_providers=true` for all configured text providers. `accounts` supports explicit rows with `id`, optional `provider_id`, optional `base_url` and secret `api_key`, `kind` (auto/balance/quota), polling/threshold policy and `resource_rules`. Extra accounts enter normal AI context and memory only when their aliases are explicitly included in `additional_accounts`. Without an explicit key, overriding a host provider to a different hostname is rejected.

```json
{
  "accounts": [{
    "id": "minimax-plan",
    "provider_id": "existing-MiniMax-Provider-ID",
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

The example inherits credentials from the selected host provider. Save and reload after configuration. Explicit keys remain optional for separate accounts. `detail=summary` hides numeric amounts and thresholds; `exact` exposes fresh numeric observations. Only AI context and historical memories follow this granularity; administrator commands show fresh exact values in Chinese without model instructions. A group allowlist authorizes that whole conversation.

Defaults: poll_seconds=900, max_age_seconds=1800, thresholds=["10","30"], hysteresis="2", significant_increase="10". Intervals have a 60-second minimum; thresholds are nonnegative decimal values in each resource's own unit. A resource rule matches an exact ID such as balance:CNY or quota:general:weekly and has full policy defaults in the configuration form. Duplicate endpoint/key pairs share queries and policy, with the first definition winning. Different currencies, account credentials and resource windows stay independent.

## MiniMax semantics

The official CLI verifies api.minimax.cn (CN) and api.minimax.io (international); the previous api.minimaxi.com origin remains supported: /account/query_balance for secret pay-as-you-go API keys and /v1/token_plan/remains for subscriptions. Auto mode uses its sk-api- key classification; administrators may explicitly select balance or quota. OAuth login/refresh is not implemented.

Monetary responses prefer explicit CNY/USD (RMB normalizes to CNY). Missing currency is inferred only from verified official CN/global origins and marked as regional inference. Invalid or conflicting declarations stay unknown. Resolving an unknown currency preserves resource IDs, events and memory watermarks without conversion or artificial changes. Subscription resources are separated by model and interval/weekly window. Only explicit remaining percentages are used; ambiguous usage_count fields are not interpreted as remaining Tokens. Missing percentages mean unknown quantities. Unlimited, absent-plan and exhausted/conflicting states are explicit. An explicit weekly_boost_permille multiplies the reported weekly percentage, which can exceed 100%. It is never converted to Tokens or money. A changed multiplier establishes a new comparison baseline.

Reset boundaries retain server epoch milliseconds and display readable timezone-qualified times. Window lengths are not hardcoded. Resources expire at the window end; a changed window establishes a new baseline without false increase/recovery events. Missing boundaries mean unknown reset times. Account sample differences do not establish per-message costs, recharge events or the actor causing an increase.

CN cash-balance queries and QQ output have been validated live. Token/M Plan queries have not passed live acceptance with an entitled subscription credential. The tested credential returned a business error, leaving quota windows, remaining percentages and reset times unknown. This does not prove that the account lacks a subscription. International accounts and explicit currency fields are covered by automated fixtures only.

Regional inference follows the [official CN API announcement](https://www.minimax.cn/news/mini-pricemax-performance%E5%85%B3%E4%BA%8Eapi%E7%BC%96%E7%A8%8B%E5%A5%97%E9%A4%90%E5%92%8Cagent), [global terms](https://platform.minimax.io/protocol/terms-of-service) and [CLI region configuration](https://github.com/MiniMax-AI/cli/blob/main/src/config/schema.ts). It is not an explicit API currency field or a billing-console check.

## Administrator commands

Use `/余额` (English alias `/resource`) and `/刷新余额` (English alias `/refresh`). The legacy `/resource_refresh` remains compatible. Native AstrBot aliases share the same handlers, permissions and throttling.

- `/resource [monitored|current|all|ID]`: Chinese cached summary. Default `monitored` covers the configured monitoring scope; `current` includes authorized extra accounts.
- `/resource all`: discover all configured host providers and report cached, unsupported and unavailable sources without starting ongoing monitoring.
- `/刷新余额 [monitored|current|all|ID]`: default to the monitoring scope; refresh selected accounts subject to shared endpoint/key throttling.

Both commands require administrator permission AND an allowlisted session. Group authorization exposes precise balances to the group, even when AI detail is summary. Background failures back off independently; one unsupported provider does not block the others. Commands, AI context and memory bodies show vendor names or explicit account aliases, never account digests or credential fingerprints. Multiple automatic accounts use numbers within the currently discovered accounts; configure readable accounts.id aliases for stable historical names. Unsupported models are grouped by vendor and reason, without listing individual model IDs.

`display_timezone` is optional (empty = AstrBot timezone, then system local; e.g. Asia/Shanghai, Europe/London, UTC). Command timestamps include their UTC offset and respect DST; invalid zones fall back with a notice. Money uses ¥47.00 (CNY) / $14.47 (USD), preserving extra API precision. State, calculations, AI context and historical memories retain UTC timestamps.

## Memory, persistence and migration

Current observations are temporary user content, excluded from native AstrBot history, leaving System Prompt unchanged. At most 32 sources and 16 resources per source are rendered. Resource observations, thresholds, freshness, events and memory cursors are independent.

Optional Mnemosyne 2.6.x requires its tool, Embedding provider and vector backend enabled. `memory_enabled` defaults to false; `memory_sessions` must also belong to allowed_sessions. After a real message send, meaningful historical events from the current/authorized extra accounts are coalesced into one background write. No routine snapshots. The per-session write/retry interval defaults to 3600 seconds (minimum 60). Each batch includes up to eight resources and eight events per resource; retention is 24 hours / 128 events per resource. Embedding may cost money. Cross-plugin writes are not transactional, so a crash before local acknowledgement can duplicate a memory. Bridge failure does not disable resource observations.

All v0.1.0 root settings remain recognized. Legacy api_key/currency map to the explicit legacy DeepSeek account. The legacy account remains visible for backward compatibility while the old root Key is present, deduplicated against matching providers. Clearing that duplicate Key does not prevent migration via the matching provider credential. When credential, currency and threshold semantics match, successful observations and memory watermarks migrate from state.json; the old file is preserved, including its memory retry gate. Changed credentials/units/rules establish a new baseline. New state lives in resources/, queries/ and memory-attempts.json under the plugin data directory. Back up corrupt state before recovery.

Keys remain in AstrBot's plaintext configuration; secret only masks the UI. State contains one-way account fingerprints and derived facts, never keys or raw API responses. HTTPS host/path validation rejects userinfo, ports, query parameters and redirects. Other plugins can still summarize model-repeated facts: allowlists and granularity remain the privacy boundary.

## Development and validation

```bash
python -m pip install -r requirements.txt ruff==0.15.22
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python scripts/build.py
```

Provider bindings are resolved again before sampling; background discovery runs at most about 30 seconds apart, and requests resolve current routing immediately. Rotated/deleted providers stop referring to old identities. Different credentials may still belong to one wallet: they are never summed. Sampling is limited to three concurrent requests. Account IDs must be unique and cannot shadow a different provider ID.

See [deployment/configuration plan](DEPLOYMENT_PLAN_0.2.2.md), [development/research](DEVELOPMENT.md), [contribution guide](CONTRIBUTING.md) and [release preparation](RELEASE_NOTES_0.2.2.md). Automated tests mock provider responses and storage; optional host and Mnemosyne source probes run only when available. Separate local acceptance covered DeepSeek and MiniMax CN cash queries, QQ commands, temporary injection and history exclusion. Controlled synthetic events exercised real Mnemosyne writes and retrieval; test memories were removed. Preparing a ZIP does not publish a Release.

Inspired by [Balance Get by SakuraChiyo0v0](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get). Its README and LICENSE disagree; this MIT project independently implements equivalent capabilities without copying its source.

Feature development is frozen at 0.2.2. Routine operation will continue, with fixes limited to bugs found in actual use. No Release or plugin-market submission is part of this source update.
