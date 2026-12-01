# AstrBot Resource Awareness

[English](README_EN.md) · [MIT](LICENSE)

**v0.2.2**：独立的多服务商、多账户资源感知插件。插件提供真实观测，AI 根据既有人格自主理解；不生成情绪、台词或模拟资源，不依赖 Balance Get。

## 服务商与事实边界

| 来源 | 支持内容 | 限制 |
| --- | --- | --- |
| DeepSeek | 官方账户余额，CNY/USD 独立资源 | 不跨币种汇总 |
| Moonshot AI | 国内 `api.moonshot.cn` 可用余额，CNY | 国际站暂不声称支持 |
| ChatAnywhere | 官方 POST 查询的 `balanceTotal`，CA 单位 | 不使用旧版“订阅上限减99天用量”估算；未返回账户可用性时为未知 |
| MiniMax 国内/国际 | `/account/query_balance` 按量余额；`/v1/token_plan/remains` Token/M Plan 窗口配额 | 详见下文；不查询网页私有账户接口 |
| SiliconCloud | 识别并明确报告 `endpoint_retired` | 官方已停止 `/user/info`，尚未核实替代账户接口，因此不联网请求旧接口、不返回假余额 |

余额是账户采样，差额可能来自多个客户端；余额增加不证明有人充值，也不能换算为单次对话或 Token 成本。Token 成本统计不在本版范围。

## 安装与配置

要求 AstrBot `>=4.29.4,<5`、Python 3.12+。0.2.2 已完成本地部署验收，目前仅提供源码，尚未创建 Release。源码仓库：

`https://github.com/VeroniCup/astrbot_plugin_resource_awareness`

可从仓库安装，或自行构建 `astrbot_plugin_resource_awareness-0.2.2.zip`，将完整插件目录放入 `data/plugins/astrbot_plugin_resource_awareness/`。只依赖目标 AstrBot 已有的 aiohttp、packaging。

1. 在授权会话运行 `/sid`，将完整 UMO 填入 `allowed_sessions`；空白名单禁止 AI 注入和管理员命令查询。
2. `auto_monitor_active=true` 自动识别当前会话 Provider，仅对严格允许的官方 HTTPS 主机复用当前 Key。默认从已授权会话的当前路由发现账户，无需再填写 Key；新账户等待后台首次采样，请求钩子本身不查询余额。
3. `monitored_provider_ids` 指定额外定时采样的 AstrBot Provider；`accounts` 可显式提供 Key，或按 `provider_id` 复用一个 Provider。额外账户只有在 `additional_accounts` 中授权后才进入普通对话上下文与记忆。
4. 保存配置并重载。管理员运行 `/刷新余额`，检查结果。

账户级策略示例（复用 AstrBot 已配置的 Provider，不填写 Key）：

```json
{
  "accounts": [{
    "id": "minimax-plan",
    "provider_id": "AstrBot中已有的MiniMaxProviderID",
    "kind": "quota",
    "poll_seconds": 900,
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

也可在 `accounts` 行设置 `provider_id`，省略 Key 与 base，以复用已配置凭据。账户别名不能重复，不能占用另一个 Provider 的 ID；同名 Provider 的策略行须绑定该 Provider。国内与国际 Key 不互换；没有显式 Key 时，不允许覆盖成另一个主机来发送宿主凭据。

### 配置字段

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | true | 总开关，保存后重载 |
| `auto_monitor_active` | true | 识别并监测当前会话的受支持 Provider |
| `monitored_provider_ids` | [] | 额外持续监测的 Provider ID；关闭自动识别可只监控此列表 |
| `monitor_all_providers` | false | 持续监控全部文本 Provider；不扩大 AI 可见范围 |
| `accounts` | [] | 显式账户：id、provider_id、base_url、api_key、kind 与策略 |
| `additional_accounts` | [] | 普通对话中额外允许展示的账户别名 |
| `allowed_sessions` | [] | 最多100个完整 UMO；同时限制命令、上下文及记忆 |
| `display_timezone` | 空 | 管理员显示时区，默认跟随 AstrBot 时区（未配置时使用系统时区）；可填 Asia/Shanghai、Europe/London、UTC；状态和记忆仍用 UTC |
| `detail` | summary | 仅作用于 AI 上下文与记忆；管理员命令独立显示新鲜精确值 |
| `poll_seconds` | 900 | 默认采样秒数，最少60 |
| `max_age_seconds` | 1800 | 成功观测有效期，最少60 |
| `thresholds` | ["10","30"] | 最多8个非负阈值；以各资源自己的单位解释，不是统一金额 |
| `hysteresis` | "2" | 正数；余额≤阈值进入低资源，≥阈值加回差恢复 |
| `significant_increase` | "10" | 相邻同窗口采样的显著增量阈值，正数 |
| `memory_enabled` | false | 可选 Mnemosyne 2.6.x 历史事件写入 |
| `memory_sessions` | [] | 必须同时在可见白名单内 |
| `memory_interval_seconds` | 3600 | 每会话写入或重试的最小间隔，最少60 |
| `api_key`、`currency` | 空、CNY | 保留 v0.1.0 的显式 DeepSeek 配置，映射为 `legacy` 账户 |

账户行可覆盖采样和阈值策略；`resource_rules` 通过精确资源 ID 进一步覆盖，例如 `balance:CNY`、`balance:account_currency`、`quota:general:interval`。规则表单有完整默认值，检查后保存。数值来源使用十进制，缺字段或业务失败不补零。相同查询 endpoint 与 Key 共享一次请求、缓存与策略，重复定义以首个配置为准；不同币种和窗口始终独立。

### MiniMax

- `https://api.minimax.cn`（国内）、兼容旧地址 `https://api.minimaxi.com` 与 `https://api.minimax.io`（国际）均使用第一方 CLI 核实的接口。`kind=auto` 按 CLI 的规则：`sk-api-` API Key 查询按量余额，其他 Key 查询订阅配额；可显式选 balance/quota。OAuth 登录和刷新不在本版范围。
- `available_amount` 优先采用 API 明确的 CNY/USD（RMB 归一为 CNY）。币种缺失时，仅按严格校验的官方国内/国际地址推断 CNY/USD，并标明依据；异常或冲突值保留未知。未知币种补全保留事件和记忆水位，不换算金额、不产生虚假变化。
- 订阅额度按模型、interval/weekly 窗口分别保存。只采用明确的剩余百分比，单位为 percent；不将含义有新旧差异的 `usage_count` 当成剩余 Token。缺失百分比时数量未知。
- 明确报告无限、无套餐和耗尽/冲突状态；不会把 `0/0` 自动说成100%可用。若服务端明确返回周额度倍率 `weekly_boost_permille`，按原始剩余比例乘以倍率展示，可能超过100%；不推算 Token 或现金价值。倍率口径变化重新建立比较基线。
- 重置起止时间按服务端 epoch 毫秒保存，并显示为带时区的可读时间；不硬编码5小时或一周的长度。窗口结束即过期，窗口改变只建立新基线，不伪造资源恢复或充值事件。无窗口字段时重置时间未知。

国内现金余额已完成真实查询及 QQ 展示验收；套餐接口尚未完成有效套餐凭据的真实验收，不能将自动化模拟结果视为真实套餐验证。当前测试凭据的套餐查询返回业务错误，窗口、剩余比例与重置时间未取得，不补零，也不能据此断言账户未订阅。国际账户及 API 显式币种字段目前由自动化测试覆盖。

国内 CNY 的区域推断依据 [官方 API 公告](https://www.minimax.cn/news/mini-pricemax-performance%E5%85%B3%E4%BA%8Eapi%E7%BC%96%E7%A8%8B%E5%A5%97%E9%A4%90%E5%92%8Cagent)，国际 USD 依据 [国际站条款](https://platform.minimax.io/protocol/terms-of-service)；官方区域地址见 [CLI 配置](https://github.com/MiniMax-AI/cli/blob/main/src/config/schema.ts)。币种推断不等于 API 明确返回或账单页核验。

## 命令

均为管理员权限，遵循 AstrBot 命令前缀。`/resource` 是 `/余额` 的英文别名；`/refresh` 是 `/刷新余额` 的英文别名。旧 `/resource_refresh` 继续兼容。所有别名使用原生 alias，共用处理、权限及限频：

- `/余额`（默认 `monitored`）：监控范围内的中文余额汇总，显示新鲜精确值、币种、观测时间及错误，不含模型提示词。
- `/余额 current`：当前 Provider 及授权附加账户缓存；`/余额 monitored` 回到监控范围汇总。
- `/余额 all`：识别全部已配置 Provider，显示监测账户及不支持/不可用的来源；只读取缓存，不因此启用持续采样；普通注入仍只按当前会话选择。
- `/余额 <ID>`：指定 Provider 或显式账户别名。
- `/刷新余额 [monitored|current|all|<ID>]`：默认刷新监控范围；手动刷新，所有触发方式共享每 endpoint/凭据至少60秒的间隔。

定时失败会独立退避，不阻断其他账户。两个命令同时要求管理员身份和 `allowed_sessions` 授权；管理员不能绕过会话白名单。管理员输出不受 `detail` 限制，因此群聊授权须考虑精确余额对全群可见。账户显示使用服务商名称或显式账户别名；同一服务商的多个账户使用当前发现范围的编号，长期记忆需稳定命名时建议设置 `accounts.id`。内部指纹不进入命令、AI 上下文或记忆正文；不支持的来源按服务商和原因归并，不展开模型清单。不会把多账户金额相加。

Provider 对象和 Key 在采样前重新解析；新增 Provider 最迟约30秒被发现，正常请求会即时解析当前路由。Key 轮换、停用或删除会解绑旧采样账户，不用新旧余额生成虚假变化。不同凭据可能仍属于同一钱包，未确认独立性时也不会合计。多账户采样最多3路并发。

管理员金额统一为 `¥47.00 (CNY)`、`$14.47 (USD)`，至少两位小数并保留 API 有效精度；未知币种明确提示。观测和额度窗口使用带 UTC 偏移的本地时间，例如 `2026-11-30 23:32:32 (UTC+8)`。时区不影响采样、事件和历史记忆；无效配置回退宿主时间并提示。

## 状态、记忆与升级

每个账户资源独立保存观测、有效期、阈值、事件及交付水位。当前状态为临时用户内容，不改 System Prompt，并从 AstrBot 原生历史中排除。最多展示32个来源、每来源16种资源；历史变化是有时间的观测，不是当前余额。

Mnemosyne 2.6.x 必须已启用记忆工具、Embedding 和向量库。成功发送消息后，只为当前 Provider 与授权附加账户异步写入重要变化；不写普通采样。每次最多合并8种资源，每资源最新8条事件，事件保留24小时/最多128条。Embedding 可能产生费用。成功写入后推进各资源水位；跨插件没有事务，崩溃窗口可能重复写入。Mnemosyne 缺失或失败时独立余额功能继续工作。

升级保留所有 v0.1.0 根配置项。旧 `state.json` 不删除；显式 legacy DeepSeek 的 Key、币种与阈值语义一致时，原成功观测和 Mnemosyne 水位迁移到对应资源。凭据、单位或规则改变则重新建立基线。旧显式 Key 保留时，legacy 账户继续作为授权对话的兼容来源；同凭据自动去重。确认 Provider 凭据相同后可以清空旧 Key，匹配指纹仍可迁移观测、水位和记忆重试间隔；不会向其他服务商或不同 Key 迁移。

新数据位于插件数据目录的 `resources/`、`queries/` 和 `memory-attempts.json`。损坏的旧数据须备份后处理，不会静默覆盖。

配置 Key 的 `secret` 只遮罩界面，不加密 AstrBot 配置文件。状态保存不可逆账户指纹、观测及水位，不保存 Key、原始响应或聊天原文。HTTPS主机严格匹配，禁止用户信息、显式端口、查询参数及重定向；不对名称中含服务商关键字的任意域名发送凭据。其他插件仍可能记住模型复述的事实，白名单及粒度是实际隐私边界。

## 开发与验证

```bash
python -m pip install -r requirements.txt ruff==0.15.22
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python scripts/build.py
```

[部署与配置变更计划](DEPLOYMENT_PLAN_0.2.2.md) · [开发与调研](DEVELOPMENT.md) · [贡献](CONTRIBUTING.md) · [版本说明](RELEASE_NOTES_0.2.2.md)

自动化测试使用模拟响应，不查询真实账户或写入真实向量库；宿主兼容测试与 Mnemosyne 源码探针仅在依赖可用时运行。另行完成的本地验收覆盖 DeepSeek、MiniMax 国内现金查询、QQ 命令、临时注入及历史排除；Mnemosyne 联动以受控模拟事件验证真实写入和检索，测试记忆已清理。准备安装包不等于创建 Release。

0.2.2 起冻结功能开发，进入日常运行观察，仅修复实际发现的 Bug。

灵感来自 SakuraChiyo0v0 的 [Balance Get](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get)。其 README 与 LICENSE 的许可声明有冲突；本项目独立实现功能，不复制其源码，保留 MIT。
