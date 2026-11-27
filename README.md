# AstrBot Resource Awareness

[English](README_EN.md)

为 AI 提供真实的 API 资源状态，由当前人格自主理解和表达。当前版本为 **0.1.0 预览版**，先支持一个 DeepSeek 官方账户，可选将重要变化写入 Mnemosyne。

## 功能

- 配置定时采样、缓存有效期及管理员手动刷新，所有查询共享最少 60 秒间隔。
- 按币种读取可用余额与相邻采样差额，检测阈值进入与恢复、账户可用性变化，以及显著余额增加。
- 当前状态通过临时用户内容注入，保留稳定 System Prompt；不将临时块保存到 AstrBot 原生历史。
- 可选把最近的重要变化写入 Mnemosyne，包含 UTC 观测时间和“历史事件”说明；普通采样不写记忆。
- 查询失败保留上次观测并显示错误类别；超过有效期不再给模型提供旧金额和旧可用性。
- 白名单决定可见会话，可选择定性摘要或精确余额。插件不定义情绪、角色生活或台词。

不统计 Token 或成本，不发送主动消息，不修改其他插件或 AstrBot 核心。扩展服务商时只需新增查询实现，不需要通用环境框架。

## 安装

要求 Python 3.12+、AstrBot `>=4.29.4,<5`。已在 macOS AstrBot Desktop 4.29.4 的真实 Python、请求对象、历史序列化和插件装饰器上做隔离测试；QQ 对话及真实付费 API 尚未端到端验证。更高版本需继续验证。

在 AstrBot 插件管理页选择从 ZIP 安装，使用本地生成的 `astrbot_plugin_resource_awareness-0.1.0.zip`。也可将本目录完整放入 `data/plugins/astrbot_plugin_resource_awareness/` 后重载插件。从链接安装时填写 `https://github.com/VeroniCup/astrbot_plugin_resource_awareness`。

运行依赖为 `aiohttp` 与 `packaging`，目标 AstrBot 已自带；`requirements.txt` 同时声明这两项。无需另起数据库或使用 LLM 做状态计算。

## 最小配置

1. 在插件配置中填写 DeepSeek 官方 API Key。Key 只发送至固定的 `https://api.deepseek.com/user/balance`，不跟随重定向，不读取其他 Provider 的 Key。
2. 在授权会话运行 AstrBot 的 `/sid`，把返回的完整 UMO 放入 `allowed_sessions`。默认空白名单，不向任何会话注入。
3. 选择账户的 `currency`，设置阈值。默认每 900 秒查询一次，成功观测在 1800 秒内有效。
4. 保存配置并重载插件。管理员运行 `/resource_refresh`，再发送普通消息验证。命令查询失败时显示安全错误类别，不打印上游响应。

首次配置示例（只展示非敏感字段）：

```json
{
  "currency": "CNY",
  "poll_seconds": 900,
  "max_age_seconds": 1800,
  "thresholds": ["10", "30"],
  "hysteresis": "2",
  "significant_increase": "10",
  "allowed_sessions": ["平台实例:FriendMessage:完整会话标识"],
  "detail": "summary",
  "memory_enabled": false
}
```

此处 UMO 是占位示例；以 `/sid` 返回值为准，不手工拼接 QQ 号。白名单授权的是整个会话，群聊需按整个群可见来评估。管理员命令可在白名单外查询，因此不要在未经授权的群中执行精确余额命令。

## 配置项

| 字段 | 默认值 | 行为 |
| --- | --- | --- |
| `enabled` | `true` | 关闭后不创建采集任务或 HTTP 客户端 |
| `api_key` | 空 | 显式配置一个 DeepSeek 官方账户；留空不联网 |
| `currency` | `CNY` | `CNY` / `USD`；缺失所选币种视为未知，不跨币种加总 |
| `poll_seconds` | `900` | 定时查询秒数，最小 60；失败会指数退避，手动刷新仍受 60 秒限制 |
| `max_age_seconds` | `1800` | 观测有效期秒数，最小 60；建议不小于正常查询间隔 |
| `thresholds` | `["10","30"]` | 所选币种的非负阈值，最多 8 个；空列表关闭阈值事件 |
| `hysteresis` | `"2"` | 正数；进入条件为余额 ≤ 阈值，恢复条件为余额 ≥ 阈值加回差 |
| `significant_increase` | `"10"` | 正数；相邻采样增加达到此值才记录增加事件 |
| `allowed_sessions` | `[]` | 完整 UMO 白名单，最多 100 个 |
| `detail` | `summary` | `summary` 不透露具体金额或阈值；`exact` 提供新鲜金额与历史事件阈值 |
| `memory_enabled` | `false` | 开启 Mnemosyne 历史事件桥接 |
| `memory_sessions` | `[]` | 允许写入记忆的 UMO，必须同时在可见白名单中 |
| `memory_interval_seconds` | `3600` | 每会话记忆写入或重试的最小间隔，最少 60 秒 |

首次成功采样只建立基线，不伪造余额下降或恢复事件。相邻采样跨越多个阈值会生成多个事件；频繁小额消耗不会逐笔写入。余额增加不等于充值，账户余额变化也不能归因为某一条对话。Key、币种或阈值语义改变后旧采样基线作废；首次新查询前当前余额未知。

## Mnemosyne 联动

当前兼容 Mnemosyne **2.6.x 正式版**的现有 `remember_memory_tool` 入口。需要 Mnemosyne 已启用，记忆工具已开启，并配置好 Embedding 和向量库。该路径无需 LLM 总结，但 Embedding 可能产生费用。

启用 `memory_enabled` 并填写 `memory_sessions`。本插件在该会话成功发送消息后异步尝试写入，查询定时器不会伪造聊天事件或跨会话写记忆。无后续对话时不写入；事件保留 24 小时，最多 128 条，单次合并最新 8 条。超出这些限制的旧事件会被裁剪，以控制写入成本与记忆污染。

只记录：低余额区间进入/恢复、账户调用可用性变化、显著余额增加。历史记忆带观测时间并明确不代表当前余额。当前上下文每轮强调应以新鲜资源观测为准。`summary` 模式的历史记忆不保存具体余额或阈值。

接口不属于 Mnemosyne 承诺稳定的公共 API，因此桥接单独隔离、限制兼容版本；未安装、停用、工具关闭、版本不支持或写入失败时，余额功能继续运行，可通过 `/resource` 查看状态。只在确认成功时推进持久化水位；失败按配置间隔重试。外部记忆提交和本地确认不是同一事务，崩溃窗口可能重复写入，文本中的事件编号可用于人工识别。一次合并超过 8 条时，只保留最新 8 条并确认本次批次。

临时注入能阻止本插件的状态块进入原生历史，但无法保证模型复述的信息不会被其他插件总结。不要把精确余额暴露给不应获知的会话；已有记忆不会因关闭开关自动删除，需在 Mnemosyne 中管理。

## 命令与数据

- `/resource`：管理员查看缓存观测与记忆桥接状态，不联网。
- `/resource_refresh`：管理员请求刷新；同一账户 60 秒内多次调用使用缓存。

命令遵循 AstrBot 的命令前缀和权限配置。两者都遵循所选信息粒度。

状态保存在 AstrBot 独立插件数据目录的 `state.json`，更新插件代码不覆盖数据。文件包含采样金额、观测时间、阈值状态、有限事件、会话交付水位及不可逆凭据指纹，不保存 Key 或原始 HTTP 响应。Key 在 AstrBot 配置文件中仍是明文；`secret` 只遮罩管理界面。备份和诊断分享前检查配置及状态文件。

损坏或不支持版本的状态文件会停止采集并保留原文件。备份后移走 `state.json` 再重载可重建基线，但会失去本地去重水位。HTTP 请求超时 10 秒，记忆调用超时 30 秒；卸载会取消任务并关闭 HTTP 客户端。

## 开发与发布

```bash
python -m pip install -r requirements.txt ruff==0.15.22
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python scripts/build.py
```

有 AstrBot 可导入时会额外运行真实宿主对象的兼容测试；未安装时这些测试明确跳过。测试不联网，不消耗真实 API 额度。[开发与调研说明](DEVELOPMENT.md) 说明证据、验收边界及新增服务商的方法。

CI 在 Python 3.12/3.13 上检查核心测试、Ruff 与 ZIP；打包不会自动创建 Release。项目采用 [MIT 许可证](LICENSE)，源码仓库为 [VeroniCup/astrbot_plugin_resource_awareness](https://github.com/VeroniCup/astrbot_plugin_resource_awareness)。贡献方式见 [CONTRIBUTING.md](CONTRIBUTING.md)。真实环境验收仍待完成，当前不代表稳定发布。
