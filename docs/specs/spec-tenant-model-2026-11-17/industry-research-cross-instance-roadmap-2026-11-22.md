# 跨实例协作路线（S8–S11）头部产品研究

> 2026-11-22。研究对象：用户提出的推荐路线——
> ① 先固化场景矩阵与契约；② S8 回执消费 / 乱序暂存 / 冲突合并；③ S9 B2B 信任层；
> ④ S10 异构连接器框架；⑤ S11 路由与 hub；⑥ 贯穿项（断链演练 / 日结对账 / 可观测）。
>
> 已落地文档：[spec-b2b-direct-connect-2026-11-22.md](./spec-b2b-direct-connect-2026-11-22.md)（S9 细化）、
> [spec-cross-instance-collaboration-2026-11-21.md](./spec-cross-instance-collaboration-2026-11-21.md)（S1–S7）。
> 已有横向证据：[research-fusion-integration-2026-11-15.md](../research-fusion-integration-2026-11-15.md)（六家 ERP/iPaaS 集成架构）、
> [plan-integration-p1p2-2026-11-16.md](../plan-integration-p1p2-2026-11-16.md)（映射编辑器与重试/DLQ）、
> [industry-research.md](./industry-research.md)（租户模型与外部异构接入）。
> 本文**不重复**上述文档已取证的内容，只补它们没覆盖的三块：SaaS webhook 可靠性、路由/hub、对账与演练。

## 0. 结论先行

1. **没有任何头部产品承诺 exactly-once**。SaaS（Stripe / GitHub / Shopify）与 ERP（SAP / Salesforce / F&O）全部是「至少一次 + 幂等键 + 有界重试」，我方 S4–S7 的口径是对的（与 [research-fusion §6.4](../research-fusion-integration-2026-11-15.md) 一致）。
2. **乱序暂存不是标配，而是昂贵选项**。SAP PI 的 EOIO 队列会因一条消息阻塞整条通道；Salesforce 用 72h 事件日志 + ReplayId 让订阅者自己补；Azure Service Bus 用 session 保证单会话内有序。三种做法都需要「持久化 + 序号 + 游标」，这正是 S8 的成本所在。
3. **跨租户冲突几乎没有自动字段级合并**。Salesforce 跨 Org、Ariba 买卖双方、Peppol 四角模型都停在「整单受理 / 拒绝 / 争议」，字段级合并只存在于同一数据库内的 CRM 去重（如 Salesforce Duplicate Rules），不能跨信任边界。
4. **`external_ref` 是头部统一做法，且都做成唯一约束**：Salesforce External ID、NetSuite `externalId`、SAP CPI Partner Directory、Stripe `metadata` / `external_account`。没有一家让对端直接使用本地自增主键。
5. **字段映射的头部共识是「表单为主 + 样本预览」**，不是 DSL 优先：MuleSoft DataWeave（拖拽生成脚本）、Boomi Map（源/目标网格 + Cross Reference）、Workato（步骤面板 + Lookup tables）、SAP Integration Advisor（MIG + 类型系统）。我方 S10 应先做映射表 + 预览，后做表达式。
6. **hub 与直连不是二选一，而是分层**：Peppol 与 x-Road 都是「中心只存寻址与能力，报文双方直连」；Ariba / Tradeshift / Coupa 才是真正的网络 hub（报文过中心）。前者可借鉴，后者与「双方直连」冲突，不采纳。
7. **路由清单的头部形态是「注册表 + 声明式规则」**：Peppol SML/SMP（DNS 寻址）、x-Road 中央目录 + 安全服务器、GitLab Cells HTTP Router（按 claims 路由）、Consul + Envoy。没有一家把对端地址写进业务流程代码。
8. **断链演练是行业标准动作**（Chaos Monkey / AWS FIS / Gremlin / Azure Chaos Studio），但 ERP 集成场景更常见的是「game day + 对账核对」，而不是随机杀进程。
9. **对账必须双边**：Stripe / Adyen 的 reconciliation 都以「我方台账 vs 对方台账 vs 结算文件」三方比对；供应链侧对应 Ariba/Coupa 的发票对账。只有单边台账的集成，差异无法定位。
10. **S8/S10/S11 目前在我方只有边界声明**（S7 spec §12.18/§12.21、B2B spec §10-P2 一行、§13 不做 hub）。本文给出每项的行业基线与最小契约建议，供下一步固化。

## 1. 研究方法与证据分级

| 级别 | 含义 | 本文用法 |
|---|---|---|
| A | 官方文档 / 规范原文 | 直接作为结论依据，附链接 |
| B | 官方文档的二手转述 / 社区实践 | 标注 [B]，需在实施前复核 |
| C | 未取证推断 | 标 `[待复核]`，不作为验收依据 |

本文只对**能力形态**下结论（例如「有 replay」「有 DLQ」「有 external ID」），不引用易变的配额数字；确需数字时标 `[待复核]`。

## 2. 场景矩阵：行业如何切「信任 × 交互 × 失败」

### 2.1 三种信任拓扑

| 拓扑 | 数据路径 | 代表 | 适用 |
|---|---|---|---|
| **A 双方直连** | A ⇄ B，点对点 | AS2、Peppol 四角（报文不经中心）、x-Road 安全服务器 | 跨租户 B2B、强数据主权 |
| **B 轻目录 + 直连** | 中心只存寻址/能力/证书，报文直连 | Peppol SML/SMP、x-Road 中央目录、企业 SSO 元数据 | 伙伴多、需要发现但不允许数据过中心 |
| **C 网络 hub** | 报文经中心存储转发 | Ariba Network、Tradeshift、Coupa Supplier Network、VAN、Stedi/Orderful | 双边网络效应、供应商自助接入 |

**结论**：我方已定「双方直连」= A；如伙伴数量增长，演进顺序是 A → B，**不进入 C**。C 的商业模式要求中心持有报文与结算数据，与现有合规口径冲突。

### 2.2 矩阵建议列（每格 5 要素）

| 要素 | 取值来源 | 行业默认 |
|---|---|---|
| 信任模型 | 直连 / 轻目录 / hub；签名 or mTLS | 跨租户默认非对称签名 |
| 交互语义 | 单向 / 请求-响应 / 发布-订阅 / 批量 | 单据类默认请求-响应 + 业务回执 |
| 幂等键 | 传输 ID / 业务键 / 版本 | 传输 `message_id` + 业务 `(uid, doc_version, action)` |
| 失败处理 | 重试 / DLQ / 人工争议 / 丢弃 | 4xx 不重试、5xx 有界退避、超时进争议 |
| 验收断言 | 可观测结果 | 重放不改行、断链恢复不重复、对账差为零 |

这张表应作为**评审模板**：S8–S11 的每个场景都必须填满 5 格，空一格即视为未定义。

## 3. S8：回执消费 / 乱序暂存 / 冲突合并

### 3.1 头部做法对照

| 产品 | 回执/确认 | 重试边界 | 去重键 | 顺序 |
|---|---|---|---|---|
| **Stripe webhooks** | 2xx 即确认；非 2xx 重试 | 指数退避，约 3 天 `[待复核]` | `event.id` | 不保证 |
| **GitHub webhooks** | 10 s 内 2xx；失败不自动重试，可手动 redeliver | 手动 | `X-GitHub-Delivery` GUID | 不保证 |
| **Slack Events API** | 3 s 内 ack；超时重试 | 最多 3 次；带 `X-Slack-Retry-Num` | `event_id` | 不保证 |
| **Shopify webhooks** | 5 s 内 2xx | 多次重试（小时级）`[待复核]` | `X-Shopify-Webhook-Id` | 不保证 |
| **Salesforce Platform Events** | 订阅者自持游标 | 由订阅者决定 | `EventUuid`（**不用 ReplayId**） | 按事件日志顺序，可 replay 72h |
| **Azure Service Bus** | 完成/放弃/死信 | 投递计数 + DLQ | `MessageId` + duplicate detection 窗口 | session 内有序 |
| **Kafka** | offset 提交 | 由消费者决定 | 幂等生产者序列号 | 仅分区内有序 |
| **SAP PI/PO** | 同步/异步确认 | JMS 重试 + DLQ | IDoc 控制字段 | EO / EOIO 两种服务质量 |
| **Temporal** | 活动重试策略 | 有界重试 + 补偿 | workflow id + activity id | 事件历史决定重放 |

来源：各产品官方文档（见 §11）。表格只描述形态，具体配额以官方为准。

### 3.2 乱序：三条路线的代价

| 路线 | 代表 | 需要什么 | 代价 |
|---|---|---|---|
| **通道内串行（EOIO）** | SAP PI/PO | 通道序列号 + 队列 + 阻塞策略 | 一条坏消息阻塞整条通道；需人工跳过 |
| **事件日志 replay** | Salesforce（72h）、Kafka | 持久化事件流 + 订阅者游标 | 存储成本 + 保留期；业务侧仍需幂等 |
| **会话内有序** | Azure Service Bus session | 会话 ID + 单会话单消费者 | 并发受会话数限制 |
| **暂存后重放** | 自研（我方 S8 候选） | 入站消息表 + 版本比较 + 重放动作 | 新增持久化与运维面（S7 已判定「单独立项」） |

关键事实：**没有任何一家用「自动暂存然后猜测合并」解决乱序**。SAP 的 EOIO 是发送方显式选择串行；Salesforce 是把顺序责任交给订阅者。因此 S8 若做暂存，必须同时定义：
- 暂存保留期与容量上限；
- 重放触发条件（新版本到达 / 人工重放 / 定时扫描）；
- 暂存期间对业务查询是否可见（默认不可见）；
- 暂存超时的终态（`disputed/expired` + 异常事件）。

### 3.3 冲突合并：行业停在「整单裁决」

| 场景 | 头部做法 |
|---|---|
| 跨 Org / 跨租户 | Salesforce-to-Salesforce 共享记录，冲突靠人工；不自动合并 |
| 买卖双方单据 | Ariba / Coupa 以「订单确认 / 变更单 / 争议」表达，不合并字段 |
| EDI | 997/999 功能确认 + 824 应用通知；业务差异走人工 |
| 同一库内重复 | 仅 CRM 去重规则（Salesforce Duplicate Rules）做字段级合并 |

**结论**：我方 S8 的「冲突合并」应收窄为「**版本裁决 + 争议队列**」，不做字段级自动合并。字段级合并需要单一权威数据源，跨信任边界不成立。

### 3.4 对 S8 的采纳建议

| 项 | 建议 | 理由 |
|---|---|---|
| 回执消费 | 采纳：发送方消费 `business_state` 回执并写回投递行 | 与 Stripe/AS2 MDN 一致，S9 已定义回执结构 |
| `ack=functional` | 采纳：功能确认与业务受理分离（对齐 997） | 避免「收到 ≠ 受理」混淆 |
| 乱序暂存 | **有条件采纳**：仅对 `ack_mode=signed` 且 `doc_version` 落后的报文暂存；TTL 默认 7 天；不做自动合并 | EOIO 的阻塞代价不可接受；暂存必须有 TTL 与终态 |
| 冲突合并 | 不采纳字段级合并；采纳「版本裁决 + 人工争议」 | 跨信任边界无单一权威 |
| 入站消息存储 | 采纳，但复用 `notification_deliveries` 的入站证据行 + 独立暂存表（仅存待重放报文） | 遵守「不新建回执表」的既有纪律；暂存是另一类事实 |

## 4. S9 信任层：横向印证（不重复 B2B spec）

[S9 spec](./spec-b2b-direct-connect-2026-11-22.md) 已给出伙伴、签名、回执、证据、密钥轮换的完整契约。本节只补三条横向证据，用于评审时回答「为什么这么定」：

| 设计点 | 头部印证 |
|---|---|
| `ack_mode=signed` 必须非对称签名 | AS2 signed MDN、AS4 signed Receipt、EBICS 三密钥分离：共享密钥无法构成不可否认 |
| 传输回执与业务受理分离 | AS2 MDN 只证明「收到并校验 MIC」；业务受理由 997/999 或应用层表达 |
| 证据行不可覆盖 | EBICS 协议报文存档、AS4 收据留存：审计证据与被审计业务数据分离存储 |

## 5. S10：异构连接器框架

### 5.1 `external_ref`：四种头部实现

| 产品 | 机制 | 约束 |
|---|---|---|
| **Salesforce** | External ID 字段（可 `upsert`） | 每对象可多外部 ID；大小写敏感性需按字段配置 `[待复核]` |
| **NetSuite** | 记录 `externalId` | upsert 键；重复即报错，不静默覆盖 |
| **SAP CPI** | Partner Directory（PIDs） | 伙伴级参数与接收方标识集中存放，流内按 PID 取值 |
| **Stripe** | `metadata` + 外部账户 ID | 元数据不做业务主键；对账靠报告 |

**共性**：外部标识是**独立命名空间**，与本地主键并存；`(partner_code, external_ref)` 唯一；冲突必须报错，不能「后者覆盖」。

**对我方**：`external_ref` 应落在对象层（`uid` 之外的第二身份），不要改造 `uid`；映射表 `external_ref(partner_code, object_type, external_ref, uid)`，唯一键 `(partner_code, object_type, external_ref)`，并区分大小写策略（建议统一 `NOCASE` 但保存原值）。

### 5.2 字段映射：头部都是「表单 + 预览」

| 产品 | 形态 | 可借鉴点 |
|---|---|---|
| **MuleSoft DataWeave** | 拖拽连线即时生成脚本，可切源码 | 低门槛入口 + 专业出口 |
| **Boomi Map** | 源/目标网格 + Function 列 + Cross Reference Table | 码表作为一等公民 |
| **Workato** | 线性步骤 + 配置面板 + Lookup tables | 配置即文档 |
| **SAP Integration Advisor** | MIG（消息实现指南）+ 类型系统 + 建议映射 | 标准报文先建模再映射 |
| **n8n / Zapier** | 字段 pill + 表达式切换 | 表达式是逃生口，不是主路径 |

**对我方**：S10 先做「声明式映射表（YAML）+ 样本预览 + 码表（lookup）」，表达式留到 P2；不要把字段映射做成第二套 DSL。

### 5.3 批量对账与 staging

- 头部 4/6 有 staging（Fusion FBDI / SAP IDoc / Dataverse DIXF / Workday EIB），Salesforce 与 NetSuite 走「直接 API + 客户端批」；详见 [research-fusion §6.1](../research-fusion-integration-2026-11-15.md)。
- 批量失败模型与事件失败模型必须分开：行级错误、可重投、staging 可见。
- 对账输出应以「差异分类」为单位：多发 / 漏发 / 值不一致 / 悬空引用。

**对我方**：S10 的批量对账不应复用 `notification_deliveries` 的重试状态机，应输出独立对账结果（可先做只读报表，不落新表）。

## 6. S11：路由与 hub

### 6.1 注册表与寻址

| 产品/规范 | 中心存什么 | 数据路径 | 可借鉴 |
|---|---|---|---|
| **Peppol SML/SMP** | 参与者 → SMP 地址（DNS）；SMP 存能力与证书 | 双方直连 | 轻目录最小集：谁、在哪、支持什么 |
| **x-Road** | 中央目录（成员、服务、权限） | 安全服务器之间直连 | 目录与数据面彻底分离；每笔调用都有双方签名 |
| **GitLab Cells** | Topology Service（claims 路由） | 路由到目标 Cell | 路由键是 claims，不是地址 |
| **Consul + Envoy** | 服务注册 + 健康检查 | sidecar 转发 | 声明式路由清单 + 健康门禁 |
| **Ariba / Tradeshift / Coupa** | 伙伴、目录、报文 | 报文过中心 | 网络效应，但需中心持有数据（不采纳） |
| **IBM Sterling / VAN** | 邮箱 + 伙伴档案 | 存储转发 | 传统 EDI 可靠性，但中心化 |

### 6.2 转发策略与多跳

- 头部多跳只存在于 hub/VAN 模式；直连模式（Peppol、x-Road、AS2）**不转发**，S6 的单跳约束与行业一致。
- 若未来做集团内部路由（D/I 场景），转发的是「寻址结论」，不是报文：A 查到 B 的地址后自己发，不经过中间实例。
- 转发策略应为**声明式三元组**（`from_scope, object_type, to_partner`），而非「允许转发」开关；S7 spec §12.21 已预留 `hub_for` 三元组方向。

### 6.3 对 S11 的采纳建议

| 项 | 建议 |
|---|---|
| 实例注册表 | 采纳轻目录：`instance_code → endpoint + capabilities + 公钥/证书指纹`；只存元数据 |
| 路由清单 | 采纳本地声明式清单（部署期），运行期按 `(tenant, object_type, partner)` 查；查不到回落本地 |
| hub | 不采纳报文 hub；若做，只做寻址与能力目录，且必须可整体关闭（直连独立性 AC-30） |
| 多跳 | 维持 S6 单跳；hub_for 三元组留到确有集团路由需求时再启用 |

## 7. 贯穿项

### 7.1 断链演练

| 实践 | 代表 | 我方对应 |
|---|---|---|
| 随机故障注入 | Chaos Monkey、AWS FIS、Gremlin、Azure Chaos Studio | 可先做「断网 30 分钟」手工演练，不引入工具 |
| Game day | 行业通用 | 每季度一次：断链 → 恢复 → 对账 → 断言无重复 |
| 恢复核对 | 双方台账比对 | 复用 S9 AC-28 + 日结对账 |

**建议**：把 AC-28 从「一条断言」升级为**演练脚本 + 记录模板**（断链时长、积压条数、恢复耗时、重复行数、对账差异数）。

### 7.2 日结对账

| 产品 | 对账口径 |
|---|---|
| Stripe / Adyen | 内部台账 vs 对方报告 vs 结算文件，三方比对 |
| Ariba / Coupa | 订单-收货-发票三单匹配，差异进争议 |
| 传统 EDI | 997/999 计数 + 824 应用通知 |

**对我方**：对账输出四类差异（多发 / 漏发 / 值不一致 / 悬空引用），每类给「自动修复 or 人工裁决」；`ack_timeout` 单独成类。

### 7.3 可观测

- 头部基线：投递事实可查、失败可归因、DLQ 可重放、trace 可串（OpenTelemetry 已成为跨厂商标准）。
- 我方现状：只有 `collab.inbound_exception` 事件（S7）。建议补三项指标：回执超时率、验签失败率、对账差异数；告警阈值按伙伴维度。

## 8. 横向总表（能力 × 我方状态 × 建议）

| 能力 | 头部基线 | 我方现状 | 建议 |
|---|---|---|---|
| 幂等 | 至少一次 + 幂等键 | ✅ S4–S7 + S9 | 保持 |
| 有界重试 / DLQ | 全部有界；DLQ 常见 | ⚠️ 有界重试，无 DLQ | S8 补死信终态 |
| 回执消费 | 发送方消费并写回 | ⚠️ 仅 S9 定义 | S8 实现 |
| 乱序处理 | EOIO / replay / session 三选一 | ❌ 不做（stale_version） | S8 有条件暂存 |
| 冲突合并 | 整单裁决 | ❌ 未定义 | 收窄为版本裁决 + 争议 |
| external_ref | 独立命名空间 + 唯一 | ❌ 未定义 | S10 落映射表 |
| 字段映射 | 表单 + 预览 + 码表 | ❌ 未定义 | S10 声明式映射 |
| 批量 staging | 4/6 有 staging | ❌ 未定义 | S10 只读对账先行 |
| 轻目录 | SML/SMP、x-Road | ❌ 未定义 | S11 元数据目录 |
| 报文 hub | Ariba/VAN | ❌ 明确不做 | 维持不做 |
| 断链演练 | game day | ⚠️ 一条 AC | 升级为 runbook |
| 日结对账 | 三方比对 | ⚠️ 一句 + AC-29 | 四类差异 |
| 可观测 | OTel + DLQ 面板 | ⚠️ 异常事件 | 三项指标 |

## 9. 对我方 spec 的修订清单

| # | 文档 / 章节 | 修订 |
|---|---|---|
| 1 | （新增）`spec-cross-instance-roadmap-2026-11-22.md` §1 | 固化场景矩阵：15 类 × 5 要素，空一格视为未定义 |
| 2 | S7 spec §12.18 / §12.21 | 将「留 S8」升级为 S8 契约：暂存表、TTL、重放条件、终态、AC |
| 3 | B2B spec §10 `S9-P2` | 把「external_ref 映射 + 字段映射」拆出为 S10，给出映射表唯一键与冲突语义 |
| 4 | B2B spec §13「不做 hub」 | 补一句边界：不做报文 hub；轻目录（寻址/能力/证书）可做，且可整体关闭 |
| 5 | S7 spec §9 AC-28 | 升级为断链演练 runbook + 记录模板 |
| 6 | 对账（S9-P1） | 明确四类差异与修复动作；`ack_timeout` 单列 |

## 10. 明确不采纳

| 不采纳项 | 原因 |
|---|---|
| exactly-once 中间件 | 头部无一承诺；成本高、收益低 |
| 字段级自动冲突合并 | 跨信任边界无单一权威；头部只做整单裁决 |
| EOIO 式全局串行 | 一条坏消息阻塞整链；SAP 自身也要求人工跳过 |
| 报文 hub / VAN 模式 | 中心持有业务数据，与数据主权和「双方直连」冲突 |
| 映射 DSL 优先 | 头部都是表单 + 预览，DSL 是逃生口 |
| 无界自动重试 | 头部全部有界（次数 / 时间 / DLQ） |

## 11. 证据与来源

**仓内已有研究（A/B 级）**

- [research-fusion-integration-2026-11-15.md](../research-fusion-integration-2026-11-15.md)：六家 ERP/iPaaS 的对象槽位、五种架构范式、可靠性横向对比。
- [plan-integration-p1p2-2026-11-16.md](../plan-integration-p1p2-2026-11-16.md)：映射编辑器形态（Mule/Boomi/Workato/n8n/Zapier）、重试与 DLQ 终态表达。
- [industry-research.md](./industry-research.md)：租户模型、外部异构系统接入（Named Credential / External Object 等）。

**官方文档（A 级，链接需实施前复核版本）**

- Stripe Webhooks：https://docs.stripe.com/webhooks
- GitHub Webhooks best practices：https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks
- Slack Events API：https://api.slack.com/events-api
- Shopify Webhooks：https://shopify.dev/docs/apps/build/webhooks
- Salesforce Platform Events（ReplayId / EventUuid）：https://developer.salesforce.com/docs/platform/pub-sub-api/guide/relay-events.html
- Azure Service Bus duplicate detection：https://learn.microsoft.com/en-us/azure/service-bus-messaging/duplicate-detection
- Kafka idempotent producer：https://kafka.apache.org/documentation/#producerconfigs_enable.idempotence
- SAP PI/PO QoS（EO/EOIO）：https://help.sap.com/docs/SAP_NETWEAVER_750
- Temporal Workflow：https://docs.temporal.io/workflow-execution
- MuleSoft DataWeave：https://docs.mulesoft.com/dataweave/latest/
- Boomi Cross Reference Tables：https://help.boomi.com/
- Workato Lookup Tables：https://docs.workato.com/features/lookup-tables.html
- SAP Integration Advisor：https://help.sap.com/docs/integration-suite
- Salesforce External ID / Upsert：https://developer.salesforce.com/docs/atlas.en-us.api_rest.meta/api_rest/
- NetSuite externalId：https://docs.oracle.com/en/cloud/saas/netsuite/
- Peppol SML/SMP：https://docs.peppol.eu/edelivery/
- x-Road 架构：https://docs.x-road.global/
- GitLab Cells HTTP Router：https://handbook.gitlab.com/handbook/architecture/cells/
- Consul Service Discovery：https://developer.hashicorp.com/consul/docs
- SAP Business Network（Ariba）：https://support.ariba.com/
- IBM Sterling B2B Integrator：https://www.ibm.com/docs/en/sterling-b2b-integrator
- Netflix Chaos Monkey：https://netflix.github.io/chaosmonkey/
- AWS Fault Injection Service：https://docs.aws.amazon.com/fis/
- OpenTelemetry：https://opentelemetry.io/docs/

## 12. 待复核（不作为验收依据）

1. Stripe / Shopify 重试的具体时长与次数（官方文档随版本调整）。
2. Salesforce External ID 的大小写敏感性（按字段配置，需以当前版本为准）。
3. Camunda / Zeebe 的消息暂存与关联窗口细节（本文未采用其结论）。
4. 各产品「DLQ 可重放」的具体权限模型（是否允许批量 redrive）。
5. Peppol SMP 的证书与能力字段完整清单（S11 只取其最小集）。
