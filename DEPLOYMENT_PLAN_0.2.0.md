# 0.2.0 Provider 集成：配置变更及部署计划

状态：本地候选，未部署、未推送、未创建 Release。运行中的 0.1.0 及其验收修复保持原样。

## 配置及命令变化

| 项目 | 0.1.0 / 旧 0.2.0 | 本轮候选 |
| --- | --- | --- |
| API Key | 0.1.0 必填独立 Key | 新配置默认复用 AstrBot 当前 Provider；无须再次填写 |
| 监控范围 | 0.2.0 已有当前及指定 Provider | 沿用 auto_monitor_active、monitored_provider_ids，新增 monitor_all_providers=false；账户策略仍用 accounts |
| `/resource` | 当前来源，复用 AI 渲染 | 默认监控范围的中文汇总；始终显示新鲜精确值，没有模型提示词 |
| `/resource_refresh` | current 默认，输出不自然 | 默认刷新监控范围；每个 endpoint/凭据共享至少60秒限频并提示缓存、失败或已刷新 |
| 命令目标 | current / all / ID | 保留，另有默认 monitored；all 为一次性全来源查看/刷新，不自动打开持续全量采样 |
| detail | 命令与模型共用 | 只控制 AI 上下文和历史记忆的 summary/exact |
| 会话边界 | 已验收的 0.1.0 修复 | 两个命令与注入同样受 allowed_sessions 限制；命令还要求管理员身份 |

新配置最少只需填写 allowed_sessions。默认监控该白名单各会话当前的受支持 Provider。只监控指定来源时关闭 auto_monitor_active 并设置 monitored_provider_ids；全部来源用 monitor_all_providers。additional_accounts 决定普通对话额外可见的账户，不代替持续监控选择。

accounts 行的 provider_id 选择宿主已配置 Provider；省略 api_key/base_url 复用该来源。显式 Key 仅用于独立账户。别名不能重复、不能使用 current/all/monitored/legacy，也不能与另一个 Provider ID 冲突；同名策略行必须绑定同一 Provider。存在旧版 Key 时，宿主 Provider 也不能使用 legacy 这一保留 ID。

管理员在授权群聊运行命令会显示精确值，即使 AI detail=summary；按整个群的可见范围决定授权。

## 迁移原则

- 所有旧根配置保留；旧 api_key 不会自动清空或复制进其他字段，旧 state.json 不修改、不删除。
- 旧 Key 生成 legacy 兼容来源，继续在原授权会话可见；与 Provider 的规范化查询 endpoint 和 Key 相同则去重。
- 若希望清空旧 Key，先确认宿主 Provider 使用同一凭据和受支持的官方地址。匹配 Key、币种、阈值及回差的旧观测、事件和记忆水位仍可迁移；全局重试间隔从已保存的交付时间恢复。
- 不同 Key 或规则不继承旧余额；Key 轮换视为新的凭据观测基线，不据此制造余额下降、充值或恢复事件。不同 Key 可能属于同一钱包，不能合计。
- 保留旧 0.2.0 的 resources/、queries/、memory-attempts.json 路径及资源结构。检查点或状态损坏会保留原文件；受损账户停止采样，其他账户继续。全局记忆检查点无效时初始化停止，避免失去限频后重复写入。
- 普通上下文仍为临时 TextPart，并排除原生历史。Mnemosyne 2.6.x 工具入口、人格和会话归属机制不变。

## 服务商范围

DeepSeek、Moonshot 国内、ChatAnywhere 使用已核实的官方接口。沿用已有 MiniMax 国内/国际余额和配额适配，不增加 OAuth 或估算成本。SiliconCloud 的旧接口已被官方停用，显示 unsupported，不读取其 Key 或调用旧接口。未核实的服务商/中转地址同样 unsupported，不输出零余额占位。

## 后续部署步骤（本轮不执行）

1. 审核本地提交、测试结果和安装包校验和。0.1.0 的 QQ/Chroma 实测不能替代本候选的验收。
2. 退出 Desktop 并等待后台停止。冷备份当前插件源码、对应配置、独立 plugin_data 目录及必要的宿主/Mnemosyne 数据，限制备份权限。保留已部署的 Mnemosyne 人格补丁；不覆盖其他插件。
3. 在获得授权后安装本轮 ZIP，保留原配置与 state.json。先使用现有 QQ 私聊白名单、AI summary、关闭记忆桥接。
4. 不再次粘贴 Key：先验证宿主 Provider 发现、当前/指定/全部监控范围、两个共享同凭据模型只采样一次。若宿主使用中转地址，预期 unsupported；不得为了查询而把中转 Key 发送到官方平台。
5. 验证 `/resource` 中文精确余额、`/resource_refresh` 缓存/限频，和非授权命令拒绝。对照服务商控制台核实 Moonshot、ChatAnywhere 及已有 MiniMax 字段/单位；无对应账号时标为未实测，不冒称通过。
6. 检查实际 QQ ProviderRequest 和原生历史；测试 Provider 切换、Key 轮换、停用、配置热重载、冷重启、失败与过期。使用临时测试 Provider 或受控传输，不修改正式凭据或刻意耗费余额。
7. 基础通过后，沿用已验收方法，用明确标记的模拟事件测试真实 Mnemosyne 写入/检索、去重和限频；保留人格补丁。不得为测试恢复旧记忆。
8. 结束时恢复真实数据源、配置和日志级别，移除临时探针，检查没有凭据或原始响应出现在日志/交付文件，再决定是否推送或发布。

## 回滚

停止 Desktop，先保留候选运行产生的独立文件，再恢复部署前的 0.1.0 源码和插件配置。恢复备份中的该插件 state.json，可保留 0.2.0 新增 resources/、queries/ 和 memory-attempts.json 的私有副本，避免下次迁移意外复用。两种版本的元数据文件不要混用。

不要整库覆盖 AstrBot 历史或 Chroma；本候选没有修改它们的存储格式。若测试写入了明确标记的模拟记忆，按记录 ID 单独管理。回滚配置可能含 Key，不能上传。
