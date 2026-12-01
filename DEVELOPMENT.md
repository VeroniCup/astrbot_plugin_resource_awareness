# v0.2.0 implementation and evidence

Review date: 2026-11-28. MIT remains unchanged. No Balance Get source was copied: its README's MIT claim conflicts with its AGPL-3.0 LICENSE. Functional inspiration is credited to SakuraChiyo0v0 in both READMEs.

## Verified interfaces

- [DeepSeek balance](https://api-docs.deepseek.com/api/get-user-balance/): explicit currencies and account availability. Each currency remains separate.
- [Moonshot domestic balance](https://platform.kimi.com/docs/api/balance): GET api.moonshot.cn/v1/users/me/balance, code=0/status=true, data.available_balance in CNY. International keys are independent; international balance support is not claimed.
- [ChatAnywhere balance](https://chatanywhere.apifox.cn/api-538258731): POST api.chatanywhere.tech/v1/query/balance with an empty JSON object; report balanceTotal directly in CA units, never derive it from a partial historical spending query. The documented alternate API host is api.chatanywhere.org. Account availability is not inferred from a numeric balance alone.
- [SiliconFlow official retirement notice](https://docs.siliconflow.cn/docs/release-notes/overview?release=api-service-adjustment-userinfo-endpoint-deprecation): /user/info stopped service on 2026-08-14. This release recognizes the provider but explicitly reports endpoint_retired without sending credentials. No verified replacement was found; implementing a fake or retired balance query would violate factual awareness.
- [MiniMax first-party endpoint selectors](https://github.com/MiniMax-AI/cli/blob/main/src/client/endpoints.ts) and [quota SDK](https://github.com/MiniMax-AI/cli/blob/main/src/sdk/quota/index.ts): API-key sk-api- credentials use /account/query_balance; subscription credentials use /v1/token_plan/remains. [CLI API types](https://github.com/MiniMax-AI/cli/blob/main/src/types/api.ts) and [quota renderer](https://github.com/MiniMax-AI/cli/blob/main/src/output/quota-table.ts) establish monetary available_amount, per-model interval/weekly quota windows, explicit remaining percentages, status codes and epoch-millisecond boundaries. The CLI supports api.minimaxi.com and api.minimax.io. [Domestic plan documentation](https://platform.minimaxi.com/subscribe/token-plan) and [international plan documentation](https://www.minimax.io/m-plan) also document the subscription usage interface on their www hosts. This implementation deliberately uses the verified CLI API hosts rather than permitting arbitrary URLs.

MiniMax available_amount has no currency in the inspected schema; label account_currency instead of guessing. The CLI documents ambiguous usage_count semantics: this implementation deliberately reports explicit raw percentages only, leaving counts unknown. Weekly boost is not converted into extra Tokens. Status 3 may represent unlimited resources, but zero totals for both windows indicate a model absent from the plan. Status 2 with a positive percentage is reported as exhausted/conflicting with unknown numeric quota. No provider body or account identifiers are retained wholesale.

## Module boundaries

`providers.py` recognizes strict HTTPS origins, chooses documented endpoints and parses responses into resource observations. It has no plugin imports or billing estimates. Query requests revalidate the exact destination before adding Authorization and disable redirects.

`accounts.py` binds administrator-selected providers and explicit accounts to deduplicated endpoint/credential identities. The first policy definition wins for duplicate identities. Different endpoint paths, regions and credentials never aggregate. Each resource has its own engine and file; endpoint queries are shared while resource polling policies remain independent. New observations from a missing resource invalidate that resource rather than retaining a fresh number. Unsupported provider errors stay isolated. Credential rotation detaches the previous identity from the provider; old identities are not polled unless still referenced by another monitored alias.

`core.py` retains the original state engine, now accepting unknown amounts/availability and quota windows. Changing a window resets the comparison baseline; its end expires the observation even before TTL. Thresholds, hysteresis, events and memory watermarks are per resource. It does not infer recharge actors or per-message costs.

`main.py` uses official AstrBot 4.29.4 get_using_provider_async(umo=...), get_all_providers(), get_provider_by_id(), provider_config and get_current_key(). Credentials are accessed only after host validation. Background polling and manual commands share endpoint locks and minimum 60-second throttling. Request hooks resolve local provider bindings and read caches without account network calls. Extra accounts require additional_accounts authorization; all-account administrator output does not widen normal AI visibility. Context is bounded by max_context_chars (default 6000; 1000–20000), retaining whole resource blocks.

The existing Mnemosyne 2.6.x bridge still honors tool/platform gates. Writes use real authorized message events, group only relevant resource histories and acknowledge separate cursors only after confirmed success. A per-session persistent attempt gate limits writes across different resources, including failures. Batches are bounded to roughly 3000 characters by dropping whole trailing resource groups; the bridge rejects messages exceeding the upstream configured embedding text limit rather than acknowledging silently truncated text. Group selection is capped at eight resources, each with eight events. This is bounded retention/coalescing, not a promise to archive every resource fluctuation.

## Migration and persistence

All legacy root schema fields remain present. A nonempty legacy api_key creates a DeepSeek legacy account; matching currency, key and threshold semantics permit copying the original snapshot, events and delivery watermarks from state.json without deleting it. No observations are transferred to a different credential, unit or resource type. New resource files include explicit resource ID and unit, making restart discovery deterministic. Endpoint query attempt/due/backoff checkpoints live separately. An incompatible rule fingerprint rebuilds that resource baseline. Atomic JSON persistence and cancellation handling are retained.

New files: resources/<account-digest>/<resource-digest>.json, queries/<account-digest>.json and memory-attempts.json in the plugin data directory. Credentials remain only in memory/host configuration, never these files or injected/memory text. Paths and reported account names use irreversible fingerprints. The old file remains a recovery source, not a second active write target. Actual host schema parsing is covered by compatibility tests; template lists use the host's built-in configuration model.

## Validation categories

Offline tests use synthetic observations and mocked HTTP/embedding/storage, including all five provider identities, trusted-host rejection, parsing, currency/unit separation, MiniMax monetary versus subscription resources, window expiry/reset, missing percentages, unlimited/absent/conflicting quota states, deduplication, key rotation, independent policies, restart throttling, state/config migration, memory gates, errors and context budgets.

Host tests load actual AstrBot Desktop 4.29.4 request, schema, metadata and handler objects in an isolated ASTRBOT_ROOT. They validate temporary native-history filtering and administrator commands; account API requests remain mocked. The optional installed Mnemosyne 2.6.0 source harness executes inspected tool/manual-write functions with fake embedding/storage, not real vector writes. CI without the host explicitly skips those probes.

No authenticated API validation, actual MiniMax quota sampling, QQ end-to-end conversation or real Mnemosyne vector insertion has been performed for v0.2.0. Before release, test representative pay-as-you-go and subscription keys in both MiniMax regions, verify displayed values and window timestamps against the account console, exercise failures/rotation/restart and check actual memory recall. Do not drain or recharge a real account just to trigger a threshold test.

## Release preparation

Run core/host tests, Ruff checks, formatting and scripts/build.py. Metadata and CHANGELOG version must agree. The deterministic ZIP includes documentation, configuration, MIT license and runtime modules; credentials, runtime state, tests and caches are excluded. GitHub Actions runs offline checks on Python 3.12/3.13. Prepared notes and package are for review: no v0.2.0 Release, tag or market submission is automatic.

## 2026-11-29 Provider integration and UX review

This round starts from the existing v0.2.0 `d79120a` tree, incorporating the session-command visibility rule from locally accepted v0.1.0 `464dc18`. The running plugin is not replaced. New code stays in a separate local worktree.

Reference audit pinned [Balance Get at 866bbc2](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get/tree/866bbc22e66fa2a14278a2d20ecaba6d587d0994): main.py resolves the current/all host providers, uses get_current_key with a configured-key fallback, and deduplicates raw base/key pairs. Manager chooses four fetchers. The fetchers use permissive name matching; DeepSeek takes the first currency and treats unavailable as failure; ChatAnywhere estimates remaining funds from subscription limits minus a limited usage window. Those mechanisms were studied, not copied. The pinned README says MIT while LICENSE contains AGPL-3.0; this project retains its existing independently authored MIT implementation and credits the reference.

Rechecked first-party balance docs: [DeepSeek](https://api-docs.deepseek.com/api/get-user-balance/), [Moonshot CN](https://platform.kimi.com/docs/api/balance), [ChatAnywhere query](https://chatanywhere.apifox.cn/api-538258731) and [CA unit guide](https://chatanywhere.apifox.cn/doc-2694962). Moonshot international credentials are separate; support is not inferred. ChatAnywhere reports balanceTotal directly, without the reference's historical subtraction. Numeric JSON amounts are parsed with Decimal before normalization so exact output does not lose precision. [SiliconFlow's official retirement notice](https://docs.siliconflow.cn/docs/release-notes/overview?release=api-service-adjustment-userinfo-endpoint-deprecation) confirms /user/info ceased service on 2026-08-14; no verified successor was found in this review, so unsupported remains explicit.

Other common sources were checked against [OpenAI Usage/Costs](https://platform.openai.com/docs/api-reference/usage), [Anthropic Usage and Cost](https://platform.claude.com/docs/en/manage-claude/usage-cost-api) and [Gemini billing](https://ai.google.dev/gemini-api/docs/billing). These document usage/cost reports or console billing, rather than a verified current-credit API suitable for the ordinary model credential used here. This is a scoped integration conclusion, not a claim that a vendor can never offer other billing APIs. They remain unsupported; no console scraping, extra privileged billing credentials or fabricated zero balances are introduced. Existing MiniMax adapters are retained from the prior reviewed implementation.

Provider objects are resolved with official AstrBot 4.29.4 Context APIs. Reconciliation runs before due sampling and periodically for newly configured providers (about 30 seconds), with immediate active routing resolution in request hooks. Missing/deleted providers lose their aliases; rotations get a new endpoint/credential identity, and unreferenced identities are discarded from memory. Credentials are obtained only after destination and endpoint support checks; no inherited credential crosses a host override. Account alias conflicts fail closed. Ad hoc all-source commands do not add ongoing monitoring. Sampling uses at most three concurrent endpoint queries; cancellation is awaited before HTTP close.

`display.py` only renders Chinese administrator output. Default commands select the monitoring scope and show fresh exact observations, independent of AI detail. Expired observations do not expose old numeric values. The original AI renderer and temporary serialization stay separate. Both administrator commands reject non-allowlisted sessions before provider discovery or refresh. The memory hook rechecks its per-session gate after asynchronous provider resolution, preventing duplicate writes from concurrent sends. Compatible legacy state can migrate through the reused provider even after the redundant plugin Key is cleared; legacy per-session retry times seed the new persistent gate. The source file is preserved.

See DEPLOYMENT_PLAN_0.2.0.md for configuration changes, deferred live checks and rollback. Mocked provider/Embedding tests and real host-object tests do not demonstrate authenticated v0.2.0 API or QQ/vector-store acceptance.

Implementation and final local validation completed on 2026-11-30. Legacy policy precedence is assigned before account registration, preserving the documented first-definition rule even when explicit rows share the legacy credential.


## 0.2.1 Provider 与可读性补丁（2026-11-30）

基于已验收的 `e3315ae`，本轮不部署、不推送。上述 0.2.0 调研记录保留为版本历史，当前行为以此节及 README 为准。

[MiniMax 官方 M Plan](https://www.minimax.cn/m-plan) 与 [CLI 区域配置](https://github.com/MiniMax-AI/cli/blob/main/src/config/schema.ts) 确认当前国内 API 主机为 `api.minimax.cn`、国际为 `api.minimax.io`；保留旧国内主机兼容，不跨主机转发凭据。端点选择、返回字段与状态依据同仓库 `src/client/endpoints.ts`、`src/types/api.ts` 和 `src/output/quota-table.ts` 复核。本地只读配置审计不等于真实接口验收，不通过 Key 前缀断言套餐权益。

补充国内域名；传输层按请求类型校验 MiniMax 响应，现金金额与套餐额度不混用。仅明确的剩余百分比参与阈值判断，不推算 usage_count 的含义。周倍率明确时按千分比折算剩余比例，不做界面上限裁剪，也不换算 Token 或钱。倍率或窗口变化重新建立比较基线，避免升级和重置产生虚假增长。两个窗口总数为零且状态均为3才认定未包含在套餐；无限或套餐未包含可没有重置窗口，不能以0/0伪造百分比。

修复账户摘要与 engine.source_label 两处指纹输出；后者也被 memory_text 复用，是指纹进入长期记忆正文的路径。内部账户/事件 ID 和交付水位仍用于程序去重，正文只使用服务商、可读别名、资源名称及时间。自动编号随发现范围变化，稳定历史命名建议使用显式账户别名。不会修改既有历史记忆。未知来源按可识别的官方主机名称与错误原因归并；名称识别仅用于展示，不放宽凭据发送白名单。

命令采用 `filter.command(..., alias={...})`，仍只有两个注册函数。真实宿主对象测试验证全部五个名字经同一 CommandFilter 解析，并保留管理员过滤器、会话拒绝、缓存和60秒限频。运行环境的其他插件、内置命令源码及保存的命令覆盖另作只读冲突审计；候选不加载到运行宿主。

新增回归覆盖地址/区域隔离、金额/额度响应错配、倍率、重置时间、未知值、零窗口、旧百分比状态基线、内部标识隔离、中文输出、unsupported 分组及原生别名。完整测试、lint、安装包与实际环境只读证据分开记录；真实 MiniMax 套餐调用和 QQ 命令仍待另行授权部署后验收。四条模拟记忆的精确定位清单属于本机验收交付，不放入公开源码或安装包。

## 0.2.2 币种与管理员展示（2026-11-30）

当前国内余额接口实际响应只有金额、提醒和 base_resp 字段，没有 currency；仅保存字段名与类型，没有记录 Key 或金额。官方 CLI 的 [余额类型](https://github.com/MiniMax-AI/cli/blob/main/src/types/api.ts) 和 [展示](https://github.com/MiniMax-AI/cli/blob/main/src/output/balance.ts) 也未声明币种。区域由 [官方 CLI 配置](https://github.com/MiniMax-AI/cli/blob/main/src/config/schema.ts) 核实；国内人民币依据 [官方 API 公告](https://www.minimax.cn/news/mini-pricemax-performance%E5%85%B3%E4%BA%8Eapi%E7%BC%96%E7%A8%8B%E5%A5%97%E9%A4%90%E5%92%8Cagent)，国际美元依据 [国际站条款](https://platform.minimax.io/protocol/terms-of-service)。这是区域推断，并非 API 显式字段或登录账单页对照。

解析优先取明确的 CNY/USD（RMB 归一为 CNY）；字段缺失才允许严格匹配的官方主机推断。异常、冲突和不支持的显式值保留未知，不用地区覆盖。保留 balance:account_currency 资源标识；未知单位确认后只补元数据和规则指纹，保留数值、事件和水位。已知单位真正改变则建立新基线，不跨币种比较。ResourceState.observe 和记忆桥接逻辑未改。

显示时区只由 display.py 使用。默认使用 Context.get_config() 的 timezone；未配置时按每个观测时刻调用系统本地时区；覆盖值采用标准库 ZoneInfo，避免固定当前偏移导致 DST 错误。UTC 时间、状态指纹、采样与事件计算不受展示时区影响。金额至少两位小数并保留有效精度。
