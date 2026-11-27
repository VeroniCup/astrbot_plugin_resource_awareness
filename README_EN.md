# AstrBot Resource Awareness

[中文](README.md)

Give an AI factual API resource observations and let its existing persona interpret them. **0.1.0 is a preview**, supporting one explicitly configured DeepSeek official account and optional historical event writes to Mnemosyne.

## Behavior

- Scheduled balance queries, cached observations and administrator refresh, sharing a minimum 60-second request interval.
- Currency-specific balances and differences between samples, threshold crossings with hysteresis, availability changes and significant increases.
- Temporary user content for current observations; no changes to the stable system prompt and no persistence of that temporary block in native AstrBot history.
- Optional dated historical memories of meaningful events, without routine snapshot writes or an extra summarization LLM call. Embedding may cost money.
- Failed queries retain the previous observation and a safe error category. Expired balances and availability are withheld from the AI.
- Explicit session allowlists and summary/exact visibility. No prescribed emotions, dialogue or simulated character needs.

Token accounting, pricing, proactive messages and other environmental sources are outside this release.

## Installation and setup

Requires Python 3.12+ and AstrBot `>=4.29.4,<5`. Isolated tests use the actual macOS Desktop 4.29.4 Python, request objects, history serializer and handler decorators. Live QQ conversations and authenticated DeepSeek calls remain to be validated; newer host versions are not yet verified.

Install the generated `astrbot_plugin_resource_awareness-0.1.0.zip` through AstrBot's plugin manager, or copy this directory into `data/plugins/astrbot_plugin_resource_awareness/` and reload. For repository installation, use `https://github.com/VeroniCup/astrbot_plugin_resource_awareness`. `aiohttp` and `packaging` are already supplied by the target host and declared in `requirements.txt`.

1. Enter a DeepSeek **official** API key in plugin settings. Requests go only to `https://api.deepseek.com/user/balance`, with redirects disabled. The plugin never scans other providers' keys or contacts a reseller endpoint.
2. Obtain the full session UMO with AstrBot's `/sid` command and add it to `allowed_sessions`. An empty list exposes nothing to AI conversations.
3. Select `CNY` or `USD`; configure thresholds and refresh frequency.
4. Save and reload the plugin. Administrators can run `/resource_refresh`, then send a normal message.

## Configuration

| Field | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Disable to stop collection and injection after reload |
| `api_key` | empty | One explicitly configured official DeepSeek key; empty means no network queries |
| `currency` | `CNY` | `CNY` or `USD`; a missing currency is an error, never a zero balance |
| `poll_seconds` | `900` | Query interval in seconds, minimum 60; failures back off exponentially |
| `max_age_seconds` | `1800` | Observation validity, minimum 60; normally at least the query interval |
| `thresholds` | `["10","30"]` | Up to eight nonnegative decimal thresholds; empty disables threshold events |
| `hysteresis` | `"2"` | Positive margin; enter at balance ≤ threshold, recover at balance ≥ threshold + margin |
| `significant_increase` | `"10"` | Positive minimum increase between consecutive samples for an event |
| `allowed_sessions` | `[]` | Up to 100 full session UMOs allowed to see resource context |
| `detail` | `summary` | Summary hides amounts and thresholds; exact shows fresh balance and historical threshold values |
| `memory_enabled` | `false` | Enable optional Mnemosyne event writes |
| `memory_sessions` | `[]` | Must also be in `allowed_sessions` |
| `memory_interval_seconds` | `3600` | Minimum per-session write/retry interval, at least 60 seconds |

The first successful sample establishes a baseline without inventing a change. Changing credentials, currency or threshold semantics resets the baseline. An observed increase does not prove a recharge or identify its actor. Balance changes cannot establish per-message costs or be summed across currencies.

## Mnemosyne integration

Supports the existing `remember_memory_tool` entry in **Mnemosyne 2.6.x stable releases**. Mnemosyne, its memory tool, Embedding provider and vector backend must be enabled. This is a deliberately isolated compatibility adapter, not a claimed public upstream API.

After a successful message send in an authorized session, a background task writes dated events: threshold entry/recovery, availability changes and significant increases. No synthetic chat events are created by the polling timer. Without subsequent conversation, events are not delivered. Retention is 24 hours / 128 events; each write coalesces the latest eight pending events and acknowledges the batch. Older excess events are intentionally discarded.

Each memory says it is historical, never the current balance. Current context directs the model to fresh observations. Summary-mode memories omit numeric balances and thresholds. The bridge respects Mnemosyne's tool and platform gates. Missing, disabled, unsupported or failing Mnemosyne does not interrupt balance awareness; `/resource` reports bridge status.

Successful writes advance a persistent per-session cursor; failed attempts wait for the configured interval. There is no cross-plugin transaction: a crash between remote success and local acknowledgement can duplicate a memory. Event numbers help identify duplicates. Turning the bridge off does not delete existing Mnemosyne memories.

## Commands and privacy

- `/resource`: administrator-only cached status, without a network query.
- `/resource_refresh`: administrator-only refresh, subject to the shared 60-second limit.

Both respect the configured visibility detail. Administrators may use commands outside the AI allowlist, so run exact-mode commands only in appropriate conversations. A group allowlist grants visibility to the whole conversation.

The plugin data directory contains `state.json`: observations, timestamps, bounded events, thresholds, delivery cursors and a one-way credential fingerprint. No key or raw HTTP response is stored there. AstrBot still stores its configuration key in plaintext; the secret setting only masks the UI. State files also contain sensitive account data.

Native history filtering cannot prevent another plugin from summarizing information the model repeats. Use session scope and summary mode accordingly. Corrupt or unsupported state disables collection and preserves the file. Back up then move the state file and reload to rebuild a baseline; doing so also removes local deduplication cursors. HTTP and memory calls time out after 10 and 30 seconds respectively. Unloading cancels tasks and closes the HTTP session.

## Development and release

```bash
python -m pip install -r requirements.txt ruff==0.15.22
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python scripts/build.py
```

Host compatibility tests run when AstrBot is importable and explicitly skip otherwise. Tests do not use real API keys or spend account credits. CI checks Python 3.12/3.13 core tests, formatting and the installation ZIP. See [development notes](DEVELOPMENT.md) for research, boundaries and provider extension guidance.

Source is available at [VeroniCup/astrbot_plugin_resource_awareness](https://github.com/VeroniCup/astrbot_plugin_resource_awareness) under the [MIT license](LICENSE). See [CONTRIBUTING.md](CONTRIBUTING.md). Live acceptance remains pending; this preview is not a stable release. The package workflow does not publish GitHub Releases automatically.
