# AstrBot Resource Awareness

[English](README_EN.md) · [MIT](LICENSE)

**v0.2.0 预览版**：独立的多服务商、多账户资源感知插件。插件提供真实观测，AI 根据既有人格自主理解；不生成情绪、台词或模拟资源，不依赖 Balance Get。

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

要求 AstrBot `>=4.29.4,<5`、Python 3.12+。可从仓库链接安装：

`https://github.com/VeroniCup/astrbot_plugin_resource_awareness`

也可安装本地构建的 `astrbot_plugin_resource_awareness-0.2.0.zip`，或将完整目录放入 `data/plugins/astrbot_plugin_resource_awareness/`。只依赖目标 AstrBot 已有的 aiohttp、packaging。

1. 在授权会话运行 `/sid`，将完整 UMO 填入 `allowed_sessions`；空白名单不向 AI 注入。
2. `auto_monitor_active=true` 自动识别当前会话 Provider，仅对严格允许的官方 HTTPS 主机复用当前 Key。首次出现的账户先报告待查询，后台随后采样；请求钩子本身不联网。
3. `monitored_provider_ids` 指定额外定时采样的 AstrBot Provider；`accounts` 可显式提供 Key，或按 `provider_id` 复用一个 Provider。额外账户只有在 `additional_accounts` 中授权后才进入普通对话上下文与记忆。
4. 保存配置并重载。管理员运行 `/resource_refresh current`，检查结果。

显式账户示例（示例 Key 不可用，必须在插件配置中填写自己的凭据）：

```json
{
  "accounts": [{
    "id": "minimax-plan",
    "base_url": "https://api.minimaxi.com",
    "api_key": "",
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

也可在 `accounts` 行设置 `provider_id`，省略 Key 与 base，以复用已配置凭据。国内与国际 Key 不互换；没有显式 Key 时，不允许覆盖成另一个主机来发送宿主凭据。

### 配置字段

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | true | 总开关，保存后重载 |
| `auto_monitor_active` | true | 识别并监测当前会话的受支持 Provider |
| `monitored_provider_ids` | [] | 预先监测的 Provider ID |
| `accounts` | [] | 显式账户：id、provider_id、base_url、api_key、kind 与策略 |
| `additional_accounts` | [] | 普通对话中额外允许展示的账户别名 |
| `allowed_sessions` | [] | 最多100个完整 UMO，可见白名单 |
| `detail` | summary | summary 仅定性，exact 展示新鲜数值；命令与记忆遵循同一粒度 |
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

- `https://api.minimaxi.com`（国内）与 `https://api.minimax.io`（国际）均使用第一方 CLI 核实的接口。`kind=auto` 按 CLI 的规则：`sk-api-` API Key 查询按量余额，其他 Key 查询订阅配额；可显式选 balance/quota。OAuth 登录和刷新不在本版范围。
- `available_amount` 的 CLI 返回结构不含币种，单位标为 `account_currency`，不按地区猜 CNY/USD。
- 订阅额度按模型、interval/weekly 窗口分别保存。只采用明确的剩余百分比，单位为 percent；不将含义有新旧差异的 `usage_count` 当成剩余 Token。缺失百分比时数量未知。
- 明确报告无限、无套餐和耗尽/冲突状态；不会把 `0/0` 自动说成100%可用。周配额百分比为服务端原始值，不自行应用 boost 倍率或推算 Token。
- 重置起止时间保留服务端 epoch 毫秒值。窗口结束即过期，窗口改变只建立新基线，不伪造资源恢复或充值事件。无窗口字段时重置时间未知。

## 命令

均为管理员权限，遵循 AstrBot 命令前缀：

- `/resource` 或 `/resource current`：当前 Provider 及显式允许的附加账户缓存。
- `/resource all`：识别全部已配置 Provider，显示监测账户及不支持/不可用的来源；普通注入仍只按当前会话选择。
- `/resource <ID>`：指定 Provider 或显式账户别名。
- `/resource_refresh current|all|<ID>`：手动刷新，所有触发方式共享每 endpoint/凭据至少60秒的间隔。

定时失败会独立退避，不阻断其他账户。管理员可在注入白名单外运行命令；精确模式不要在未经授权的群中使用。账户显示使用短指纹，避免向模型泄露内部 Provider ID；不会把多账户金额相加。

## 状态、记忆与升级

每个账户资源独立保存观测、有效期、阈值、事件及交付水位。当前状态为临时用户内容，不改 System Prompt，并从 AstrBot 原生历史中排除。最多展示32个来源、每来源16种资源；历史变化是有时间的观测，不是当前余额。

Mnemosyne 2.6.x 必须已启用记忆工具、Embedding 和向量库。成功发送消息后，只为当前 Provider 与授权附加账户异步写入重要变化；不写普通采样。每次最多合并8种资源，每资源最新8条事件，事件保留24小时/最多128条。Embedding 可能产生费用。成功写入后推进各资源水位；跨插件没有事务，崩溃窗口可能重复写入。Mnemosyne 缺失或失败时独立余额功能继续工作。

升级保留所有 v0.1.0 根配置项。旧 `state.json` 不删除；显式 legacy DeepSeek 的 Key、币种与阈值语义一致时，原成功观测和 Mnemosyne 水位迁移到对应资源。凭据、单位或规则改变则重新建立基线。新数据位于插件数据目录的 `resources/`、`queries/` 和 `memory-attempts.json`。损坏的旧数据须备份后处理，不会静默覆盖。

配置 Key 的 `secret` 只遮罩界面，不加密 AstrBot 配置文件。状态保存不可逆账户指纹、观测及水位，不保存 Key、原始响应或聊天原文。HTTPS主机严格匹配，禁止用户信息、显式端口、查询参数及重定向；不对名称中含服务商关键字的任意域名发送凭据。其他插件仍可能记住模型复述的事实，白名单及粒度是实际隐私边界。

## 开发与验证

```bash
python -m pip install -r requirements.txt ruff==0.15.22
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python scripts/build.py
```

[开发与调研](DEVELOPMENT.md) · [贡献](CONTRIBUTING.md) · [版本说明](RELEASE_NOTES_0.2.0.md)

测试使用模拟响应。真实宿主兼容测试与 Mnemosyne 源码探针仅在显式可用时运行；未调用真实账户或写入真实向量库。准备安装包不等于正式 Release，仍需真实环境验收。

灵感来自 SakuraChiyo0v0 的 [Balance Get](https://github.com/SakuraChiyo0v0/astrbot_plugin_balance_get)。其 README 与 LICENSE 的许可声明有冲突；本项目独立实现功能，不复制其源码，保留 MIT。
