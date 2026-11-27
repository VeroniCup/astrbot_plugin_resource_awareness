# Development and focused research

Review date: 2026-11-25. This project supersedes the earlier Dynamic State exploration. Only balance awareness and Mnemosyne event integration are implemented. No unrelated plugin audit is required to configure it.

## Evidence and implementation decisions

1. [DeepSeek balance API](https://api-docs.deepseek.com/api/get-user-balance/) supplies currency-specific available balances and a separate account availability flag. The parser keeps insufficient resources distinct from HTTP/authentication errors and requires the selected currency. Decimal arithmetic avoids binary floating-point threshold errors.
2. [Balance Get manager](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get/blob/master/manager.py), [models](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get/blob/master/models.py) and [DeepSeek fetcher](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get/blob/master/fetchers/deepseek.py) were inspected. The current v0.5.1 code exposes internal query helpers, rather than a versioned inter-plugin cache contract. Its DeepSeek fetcher treats unavailable accounts as errors and selects the first currency. This plugin independently implements the documented official endpoint; it neither copies that implementation nor imports another plugin's package. A few lines of endpoint handling avoid a runtime dependency and preserve the required semantics.
3. [Mnemosyne main.py](https://github.com/lxfight/astrbot_plugin_mnemosyne/blob/main/main.py) and [memory operations](https://github.com/lxfight/astrbot_plugin_mnemosyne/blob/main/core/memory_operations.py) were inspected at metadata version 2.6.0. `remember_memory_tool(event, content)` respects the tool enable switch and platform gate, then writes through `store_manual_memory` without LLM summarization. Embedding and a connected vector backend are still required. The adapter calls the active instance through AstrBot metadata and recognizes the inspected success responses. It avoids direct vector database access, private backend imports and bypassing the upstream gate. Because there is no promised public API, only stable 2.6.x is accepted; future versions require a deliberate compatibility review.
4. AstrBot v4.29.4 provides [active plugin metadata lookup](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/star/context.py), [temporary ContentPart serialization](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/agent/message.py), [ProviderRequest extra user content](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/provider/entities.py), and plugin data directories. The plugin does not patch the host. `TextPart` uses the 4.29.4 import path; current documentation also discusses newer public agent imports, which must not be assumed on the target host.
5. [Token cost control](https://github.com/leafliber/astrbot_plugin_cost_control) was considered as a future summary source, not a runtime dependency. Actual costs, provider usage and balance samples have different scopes. Token accounting and pricing are intentionally deferred.

Documentation references are [event hooks](https://docs.astrbot.app/dev/star/guides/listen-message-event.html), [configuration](https://docs.astrbot.app/dev/star/guides/plugin-config.html), and [publication](https://docs.astrbot.app/dev/star/plugin-publish.html). Repository default branches can change; the local test report records the host version actually exercised. Before expanding Mnemosyne compatibility, inspect and pin the upstream revision used for that test.

## Small module boundaries

- `main.py`: AstrBot lifecycle, authorized context injection, administrator commands and background event delivery.
- `resource_state/source.py`: fixed official endpoint and strict response parsing. Future providers can implement a similar async function returning the same three fields; do not introduce a registry until a second provider exists.
- `core.py`: immutable settings, balance observations, threshold hysteresis, bounded historical events and per-session delivery cursors.
- `storage.py`: one atomic JSON document in the host data directory; no new database or migration framework.
- `memory.py`: a narrow optional upstream compatibility adapter. It does not own a memory database.

The polling timer never holds a fabricated conversation event. Real events from authorized sessions are passed to Mnemosyne only after a message is sent. Background work is rate limited, bounded by the allowlist, timed out and cancelled during termination. No balance network request or embedding write blocks the request hook.

## Test boundaries

Core tests use fake account observations and fake transport, not a real Key. They cover insufficient resources, malformed/missing currencies, bounded response bodies, fixed endpoint redirects, query coalescing, expiry, clock rollback, threshold hysteresis, baseline resets, retention, memory scope, failure/retry and atomic persistence.

`tests/test_astrbot.py` runs against real AstrBot objects when the host is importable. It exercises plugin initialization/termination, registered administrator filters, scoped request injection, temporary native-history filtering and asynchronous memory acknowledgement. External account queries and Mnemosyne storage are mocked in this test. It does not prove live QQ delivery or actual vector writes. Do not report these tests as a full end-to-end run.

`tests/test_mnemosyne_source.py` can additionally read an explicitly supplied installed 2.6.x source directory through `MNEMOSYNE_SOURCE_DIR`. It executes the upstream tool entry and manual-write functions in an isolated harness with fake embedding/storage, verifying session/persona propagation and tool-disable behavior without reading user configuration or touching actual memories. No upstream source is bundled. The local installed metadata was verified as 2.6.0; no versions of unrelated plugins were collected.

Remaining live acceptance checks:

1. Install the ZIP in a separate or backed-up Desktop instance, enter a Key through its settings, authorize a private UMO and compare `/resource_refresh` with the account dashboard.
2. Send a QQ message and inspect that the model sees the current resource observation and that the next native history omits the temporary block.
3. With Mnemosyne 2.6.x enabled, use a clearly labeled test account or mocked source to cross a configured threshold. Send a message in the memory allowlist; inspect the resulting memory and its date. Routine samples must not create new records. Do not spend funds merely to trigger a test.
4. Disable Mnemosyne, its tool and its Embedding provider in separate runs. Confirm balance awareness continues and memory status reports failure/unavailability; restore and verify rate-limited retry.
5. Restart, reload and resume Desktop after sleep. Confirm no burst of requests, old balance assertions or routine memory flood. Native-history exclusion does not prevent unrelated summary plugins from learning model-repeated facts.

## Versioning and publication

Keep metadata version and CHANGELOG aligned. The build script produces a deterministic, bounded installation archive and SHA-256 file, excluding tests, credentials, caches and local runtime data. GitHub Actions checks Python 3.12/3.13, Ruff, core tests and packaging; host-specific tests explicitly skip when AstrBot is not installed. The workflow uploads CI artifacts, never publishes a release automatically.

The source repository is public at https://github.com/VeroniCup/astrbot_plugin_resource_awareness under MIT, as confirmed by the owner. Before a tagged release, complete live acceptance, create a matching version tag and draft Release with ZIP/checksum, then review before publication and market submission. Use the current AstrBot Cloud publication rules rather than an outdated Issue template. Creating the public source repository does not automatically publish a GitHub Release or submit to the plugin market.
