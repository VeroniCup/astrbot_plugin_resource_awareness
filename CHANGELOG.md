# Changelog

## 0.2.2

- 完成本地部署及真实 QQ 验收；同步源码，不创建 Release。功能冻结，仅处理实际运行 Bug。MiniMax 套餐接口仍未完成真实验收。

- MiniMax 优先识别 API 显式币种，缺失时按已核实的官方区域推断 CNY/USD；无法判断时保留未知。
- 币种补全保留账户资源、事件及水位，不换算金额或生成虚假变化。
- 管理员使用本地时间，可配置 display_timezone；统一货币格式，精简重复说明。状态和记忆仍用 UTC。

## 0.2.1

- 补充 MiniMax 国内官方域名；严格区分现金余额与套餐额度，展示额度窗口、重置时间及明确的周倍率。
- 命令、上下文和记忆使用服务商名称或可读别名，移除内部指纹；不支持的来源按服务商归并。
- 新增 `/余额`、`/刷新余额`，英文别名 `/resource`、`/refresh`；兼容 `/resource_refresh`，共用原生 alias、权限和限频。
- 保留状态和记忆水位；倍率口径变化建立新基线，不生成虚假资源增加事件。
- 完成离线与真实宿主对象回归；本候选未部署、推送或发布。

## 0.2.0

- Reconcile host Provider credentials and routing before sampling; add selected/all monitoring scope and bounded concurrency.
- Split Chinese administrator summaries from AI context; show fresh exact values independent of AI detail.
- Port the locally accepted 0.1.0 command allowlist fix; reject unauthorized queries before discovery or refresh.
- Preserve legacy observations, memory watermarks and retry gates when duplicate Keys are removed; prevent concurrent duplicate memory tasks.

- Add standalone multi-account adapters for DeepSeek, Moonshot CN, ChatAnywhere and MiniMax CN/international; explicitly mark SiliconCloud's retired endpoint unavailable.
- Add trusted active-provider discovery, explicit provider/account selection and shared endpoint/credential throttling.
- Keep separate monetary units, quota windows, per-resource policy, freshness, errors and historical memory watermarks.
- Preserve compatible v0.1.0 observations and watermarks without deleting legacy state.
- Extend administrator current/all/selected commands and bound context/memory batches.
- Prepare documentation and installation package; real API/QQ/vector-store acceptance pending, no release published.

## 0.1.0

- Initial preview: one DeepSeek account, timed and manual queries, bounded cache and atomic persistence.
- Configurable balance thresholds with hysteresis and significant-increase events.
- Temporary current-state context scoped to explicit sessions.
- Optional Mnemosyne 2.6.x event writes, bounded and rate limited.
- Public source repository under the MIT license; no tagged release yet.
