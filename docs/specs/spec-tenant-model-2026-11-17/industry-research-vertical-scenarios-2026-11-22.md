# 头部产品研究：中央仓 / 合同 / 请购 / 服务中心 / 供应网络

> 2026-11-22。回答：这五类场景能否落在现有跨实例协作架构（S1–S11）上，头部产品各自怎么解。
> 前置：[roadmap §1 场景矩阵](./spec-cross-instance-roadmap-2026-11-22.md#1-场景矩阵15-类--5-要素)、
> [S1–S7 spec](./spec-cross-instance-collaboration-2026-11-21.md)、[S9 直连 spec](./spec-b2b-direct-connect-2026-11-22.md)。
> 复用仓内证据：[research-sap-intercompany-2026-11-19.md](../research-sap-intercompany-2026-11-19.md)（集采分收 / Central Procurement Hub）、
> [p6-serial-number-model/spec.md](../p6-serial-number-model/spec.md)（WMS 容器与序列号）。
> 证据分级沿用 [roadmap 研究 §1](./industry-research-cross-instance-roadmap-2026-11-22.md#1-研究方法与证据分级)：A 官方、B 二手、C `[待复核]`。

## 0. 结论先行

| # | 场景 | 结论 | 一句话理由 |
|---|---|---|---|
| P | **Central WMS** | ✅ 支持 | 头部 WMS 全部是「整单原子 + 发送方拆单」；行级部分受理在 WMS 内部完成，不回写 ERP 头 |
| Q | **Contract** | ✅ 支持 | 头部把修订做成**新版本/变更单 + 生效日期**，不覆盖原合同 |
| R | **Requisition** | ✅ 支持（合并需补链接） | 头部「多请购 → 一 PO」是显式聚合，必须有聚合关系 |
| S | **Service center** | ✅ 支持（显式转派） | 头部转派都是「新指派动作」，没有自动跨实例转发 |
| T | **Supply network** | ⚠️ 条件支持 | 两两直连与广播可做；跨层可视必须 hub 或显式中继，行业也没有免费午餐 |

三条最关键的行业事实：

1. **SAP「Central Procurement Hub」是流程集中，不是法人/数据集中**：中央系统只做集中请购、集中合同、集中 PO 的**流程编排**，实际 PO、收货、供应商发票仍在 connected system 本地执行（[research-sap-intercompany §4](../research-sap-intercompany-2026-11-19.md)）。这正好证明我方「伙伴不失自治、不共享库」的口径可行。
2. **WMS 的行级确认不等于 ERP 的行级部分受理**：WMS 内部按库位/批次行级确认，对外只回「整张发货确认」，拆单发生在发货单生成时（X12 940/945、SAP DELVRY）。若把行级部分受理做进跨实例头行同步，会同时破坏版本、幂等、回执三套语义。
3. **多层级供应网络没有「自动穿透」**：Catena-X 这类数据空间也只承诺 one-up / one-down 直连，跨层可视要么靠网络枢纽，要么靠逐层显式中继；EPCIS 2.0 解决的是事件格式与查询，不是路由。

## 1. 研究方法

- 每类场景取 4–6 个头部产品，只看**机制**（怎么建模、怎么交互、怎么对账、怎么失败），不引用易变配额。
- 与我方架构逐项映射：S1–S7（身份/入站/版本/策略）、S8（回执/暂存）、S9（直连签名）、S10（映射/对账）、S11（目录/路由）。
- 只对「影响契约」的结论下判断；纯行业差异写入待复核。

## 2. Central WMS（中央仓 / 3PL / 区域配送中心）

### 2.1 头部产品与部署形态

| 产品 | 形态 | 关键机制 |
|---|---|---|
| **SAP EWM** | 嵌入式（S/4 内）或**分散式**（独立 EWM，ERP 通过 CIF + qRFC 同步） | 交货单 ERP→EWM、确认 EWM→ERP；按 ERP 系统建串行队列 `[B]` |
| **Manhattan Active WM** | 独立 WMS，多货主（3PL） | 多 client 隔离、按 client 计费、批次/序列号全程跟踪 |
| **Blue Yonder WMS** | 独立 + 云 | 任务波次、库位级确认、按货主隔离 |
| **Infor WMS** | 独立 | 多租户、3PL 计费、与 ERP 通过标准消息 |
| **Oracle WMS Cloud** | 云 WMS | 收货→检验→上架前不增加 on-hand（与仓内质检口径一致） |

### 2.2 对外交互：全部是「整单 + 批量」

| 标准/机制 | 用途 | 粒度 |
|---|---|---|
| X12 **940** | 仓库发货订单 | 整单 |
| X12 **945** | 仓库发货通知（确认） | 整单 + 行明细 |
| X12 **943 / 944** | 库存调拨发运 / 接收 | 整单 |
| X12 **947** | 库存调整通知 | 批量流水 |
| X12 **846** | 库存查询/对账 | 快照 |
| SAP **DELVRY / WMMBID** | 交货与货物移动 `[B]` | 单据级 |
| ASN **856** | 预先发货通知 | 整单 |

**共性**：仓库对外只承诺「这张单据我收了/发了」，行级差异用**新的调整单据或差异行**表达，不会把「3 行收、2 行拒」写回同一张已确认单据。

### 2.3 对我方的映射

| 需求 | 我方支撑 | 结论 |
|---|---|---|
| 多货主/多组织 → 中央仓 | 每对「货主 ↔ 仓」一条连接（O 类多协议） | 直接支持 |
| 批量 ASN / 发货确认 | S10 批量 staging + `external_ref`（WMS 单号） | 需 S10；P0 可先逐单 |
| 拆单/并单 | **发送方拆单**，接收方整单原子 | 不加行级部分受理 |
| 库存快照对账 | M 类四类差异（`extra/missing/mismatch/dangling`） | 需 S10 对账 |
| 行级库位/批次确认 | WMS 内部事务，不回写跨实例头 | 不纳入 |
| 高吞吐 | 连接级限流 + 退避 + 死信 | S8 终态足够；不引入 MQ |

**结论**：P 类支持，前提是把「拆单」定为发送方责任，并在契约里写死「接收方不做行级部分受理」。

## 3. Contract（合同 / 合同变更）

### 3.1 头部产品

| 产品 | 修订模型 | 签名/存证 |
|---|---|---|
| **Icertis** | 合同版本栈 + 修订（amendment）+ 生效日期 + 条款库 | 审批留痕、外部 e-sign 集成 |
| **DocuSign CLM** | agreement versions、amendment、条款与义务 | 自身 e-sign 与审计轨迹 |
| **SAP Ariba Contracts** | contract workspace、版本、amendment | 与 Ariba 签名/审批集成 |
| **Coupa Contracts** | 版本与修订、条款库 | 审批 + e-sign |
| **Ironclad** | 版本化、审批流、义务跟踪 | e-sign 集成 |
| **Salesforce Contract** | Contract 记录 + 状态 + 关联 Order | 依赖外部 e-sign |

### 3.2 行业共性

1. **修订是新文档/新版本，不覆盖原合同**；旧版本保留，可按生效日期查询「当时有效的是哪一版」。
2. **生效日期与版本号分离**：版本回答「第几稿」，生效日期回答「何时算数」。这正是我方 S6 用单调整数版本会踩的坑。
3. **签名证据与合同正文分离**：正文哈希 + 签署事件 + 审计轨迹，而不是把签名塞进正文。
4. **条款/义务是结构化子对象**，但跨实例同步时只传「快照 + 引用」，不传可编辑结构。

### 3.3 对我方的映射

| 需求 | 建议 | 依据 |
|---|---|---|
| 合同主数据跨实例引用 | `exchangeable: true` + `uid`，已支持 | 头部合同都有稳定 ID |
| 合同修订 | **新增 `contract_change` 单据**，`source_doc_no` 指向原合同；原合同只读 | Icertis/DocuSign/Ariba 均为 amendment 文档 |
| 生效日期 | 作为普通字段 `effective_at`，**不参与版本比较** | 避免未来生效版本被 `stale_version` 误拒 |
| 合同附件 | 只传哈希 + 引用，正文走文件通道 | 头部 CLM 的正文与证据分离 |
| 法律级存证 | 不做（S9 已定企业级证据） | eIDAS/ESIGN 不在本期 |

**结论**：Q 类支持；唯一硬约束是「变更单 + 生效日期字段」，不允许改 `version` 语义。

## 4. Requisition（请购 / 集采）

### 4.1 头部产品

| 产品 | 请购 → PO | 合并能力 |
|---|---|---|
| **SAP Ariba** | requisition → sourcing → PO；中央可下发到 connected system | 「Central Procurement Hub」流程集中，实际 PO/收货/发票在本地 |
| **Coupa** | requisition → approval → PO | 支持按供应商/币种聚合 `[待复核]` |
| **Oracle iProcurement** | requisition → PO，PO 分组规则 | 明确有 grouping 规则 |
| **Workday Procurement** | requisition → sourcing → PO | 多请购合并细节 `[待复核]` |
| **SAP MM** | 请购（BANF）→ 分配/转 PO | 支持集中释放、按工厂拆分 |

### 4.2 三种「合并」形态

| 形态 | 机制 | 对我方含义 |
|---|---|---|
| **多请购 → 一 PO** | 显式聚合（按供应商/交期/成本中心） | 需要**多对多引用**，单值 `source_doc_no` 不够 |
| **一请购 → 多 PO**（拆分） | 按工厂/供应商拆行 | 反向一对多，同样需要链接表 |
| **集中请购 → 本地 PO** | 中央只做需求汇总，PO 在本地建 | 流程集中、数据不集中（SAP Hub 口径） |

### 4.3 对我方的映射

- 单请购 → 单 PO：S5–S7 直接支持（B/D 类场景）。
- 合并/拆分：需要 `collab_doc_link(from_uid, to_uid, relation)`，唯一键 `(from_uid, to_uid, relation)`；建议随 S10 落地。
- 审批、预算、供应商选择留在本地实例，不跨实例同步流程状态（与 SAP Hub「流程集中但执行分散」一致）。
- 请购单号对外用 `external_ref` 映射，不用本地自增 ID。

**结论**：R 类支持；合并是唯一必须新增数据结构的需求。

## 5. Service center（服务中心 / 共享服务）

### 5.1 头部产品

| 产品 | 转派/多方机制 | 备注 |
|---|---|---|
| **ServiceNow** | 案例转派（assignment group）、服务提供商模型 + 域隔离 | 服务商可服务多个客户域，但每域数据隔离 |
| **Salesforce Service Cloud** | Case 队列/转派、Entitlement + Milestones（SLA）、Salesforce-to-Salesforce Case Sharing | 跨 Org 共享是显式订阅，不是自动转发 |
| **Zendesk** | 多品牌、side conversations | 第三方参与靠显式会话，不转发工单 |
| **Dynamics 365 Customer Service** | 队列、转派、SLA | 跨实例 `[待复核]` |

### 5.2 行业共性

1. **转派 = 新的指派动作**，产生审计与 SLA 重算；不是把入站消息悄悄转给下游。
2. **多方协同靠显式共享/会话**（S2S case sharing、side conversations），不是链式自动转发。
3. **SLA 与权限留在各自实例**，跨实例只同步「工单状态 + 责任方」。
4. **附件是高频诉求**，但头部都走独立文件通道 + 引用，不塞进工单报文。

### 5.3 对我方的映射

| 需求 | 我方支撑 | 结论 |
|---|---|---|
| 工单转派 | 同 `uid`，`version +1`，责任方字段变更 | 直接支持 |
| 客户 → 经销商 → 服务中心 | 中间方**显式发起**新出站 | 符合单跳（禁的是自动再转发） |
| 自动跨实例流转 | 不做 | 与 S6 一致 |
| 附件 | 只传哈希/引用 | 文件通道不在范围 |
| SLA/权限 | 本地 | 不同步 |

**结论**：S 类支持；「三方 = 两次显式转派」必须在矩阵里写清，避免被误读为多跳。

## 6. Supply network（供应网络 / 多层级）

### 6.1 头部产品与模式

| 产品/生态 | 模式 | 数据路径 |
|---|---|---|
| **SAP Business Network（Ariba Network）** | 网络 hub | 报文过中心 |
| **Coupa Supplier Network / Tradeshift / Basware** | 网络 hub | 报文过中心 |
| **E2open / Infor Nexus（GT Nexus）** | 多层级网络可视 | 中心聚合 |
| **SupplyOn** | 汽车行业供应商网络 | 中心 |
| **project44 / FourKites** | 物流实时可视 | 中心聚合 |
| **Catena-X（EDC）** | **数据空间：直连 + 中心注册** | 对等连接，中心只存身份/目录/策略 |
| **GS1 EPCIS 2.0** | 事件标准 + 查询接口 | 仓库各自持有，可互查 |

### 6.2 Catena-X 是最接近的参照

- **EDC（Eclipse Dataspace Components）**：参与方之间点对点传输，携带使用策略（data sovereignty）。
- **BPDM**：业务伙伴主数据（含全局标识）由中心服务维护——解决「同一供应商对不同买方有不同代码」。
- **Digital Twin Registry + AAS**：资产身份与子模型，中心只存注册信息。
- **one-up / one-down**：默认只直连相邻层；跨层可视需要显式中继或网络服务。

这与我方「双方直连 + 轻目录」几乎同构；差别是 Catena-X 把**参与方身份**做成了中心服务，而我方目前只有 `partner_code`。

### 6.3 对我方的映射

| 需求 | 我方支撑 | 结论 |
|---|---|---|
| Tier1 ↔ Tier2 两两直连 | O 类多协议 + S9 签名 | 支持 |
| 预测/订单广播到 N 个供应商 | 每伙伴一条连接，调度器多投递 | 支持（N 条投递，不是组播） |
| 同一供应商多买方不同代码 | `partner_profile` 需加**全局参与方 ID**（税号/GLN） | 需补 |
| 跨层可视（OEM 看 Tier2） | 需 hub 或显式中继 | 不做（与直连口径冲突） |
| 供应商发现/网络效应 | 轻目录可存能力 | 部分支持，不做撮合 |
| 事件级可视（EPCIS） | 可作为单据扩展，不新建事件总线 | P2 再议 |

**结论**：T 类**条件支持**——mesh 与广播可以，跨层穿透不行；必须先回答「是否接受显式中继」。

## 7. 横向总表

| 场景 | 头部关键机制 | 我方支撑 | 缺口 | 结论 |
|---|---|---|---|---|
| P Central WMS | 整单 940/945、DELVRY、qRFC 串行队列、库存 846 对账 | S10 批量 + S8 回执 + M 对账 | 拆单责任、库存快照 | ✅ 支持 |
| Q Contract | amendment 文档 + 生效日期 + 正文/证据分离 | `uid` + 新单据 + `effective_at` | 附件通道（不做） | ✅ 支持 |
| R Requisition | 显式聚合/拆分、Central Procurement Hub | S5–S7 | 数量型关系复用 `doc_flow_edges` | ✅ 支持（补关系边） |
| S Service center | 转派 = 新指派、S2S 共享、SLA 本地 | S5–S7 + 显式转派 | 附件（不做） | ✅ 支持 |
| T Supply network | 网络 hub vs 数据空间（Catena-X） | mesh + 广播 | 全局参与方 ID、跨层可视 | ⚠️ 条件支持 |

## 8. 对 spec 的增量建议

| # | 落点 | 增量 |
|---|---|---|
| 1 | roadmap §1 | 追加 P–T 五行，阶段列填 S10 / S10 / S10 / S8 / S11 |
| 2 | roadmap §3.4 | 数量型关系（请购合并、WMS 拆单）复用 `doc_flow_edges`（`qty>0`、`pool='collab'`）；合同变更/工单转派走 `source_doc_no`，不建 `collab_doc_link` |
| 3 | roadmap §3（S10） | 文档化 `partner_profile.legal_id`（税号/GLN，JSON 键，无迁移），用于跨买方参与方匹配 |
| 4 | roadmap §2（S8） | 明确「接收方不做行级部分受理」；WMS 拆单由发送方完成 |
| 5 | roadmap §4（S11） | 写明 T 类只做 mesh/广播；跨层可视需显式中继，默认关闭 |
| 6 | roadmap §7 | 新增 AC-46～AC-50：合并边幂等且不影响数量视图、合同变更不误拒、WMS 拆单原子、别名表共表不串、映射键元数据校验 |

## 9. 证据与来源

**仓内（A/B）**

- [research-sap-intercompany-2026-11-19.md §4](../research-sap-intercompany-2026-11-19.md)：集采分收三种落法、Central Procurement Hub「流程集中不转移法人」。
- [p6-serial-number-model/spec.md](../p6-serial-number-model/spec.md)：SAP HU / Oracle LPN / 序列号与容器模型。
- [research-quality-post-inspection-2026-11-21.md §Oracle WMS](../research-quality-post-inspection-2026-11-21.md)：收货→检验→上架前不增加 on-hand。

**官方（A，实施前复核版本）**

- SAP EWM（分散式部署与 CIF/qRFC）：https://help.sap.com/docs/SAP_EWM
- SAP Ariba Contracts：https://help.sap.com/docs/ariba
- SAP Ariba / Business Network：https://support.ariba.com/
- Coupa Contracts / Procurement：https://docs.coupa.com/
- Icertis CLM：https://www.icertis.com/
- DocuSign CLM：https://www.docusign.com/products/clm
- Ironclad：https://www.ironcladapp.com/
- Oracle iProcurement：https://docs.oracle.com/cd/E18727_01/
- Workday Procurement：https://www.workday.com/
- ServiceNow Case Management / Domain Separation：https://www.servicenow.com/docs/
- Salesforce Service Cloud（Case Transfer / Entitlements）：https://help.salesforce.com/
- Zendesk side conversations：https://support.zendesk.com/
- X12 940/945/943/944/947/846：https://x12.org/
- GS1 EPCIS 2.0：https://www.gs1.org/standards/epcis
- Catena-X / Eclipse Dataspace Components：https://catena-x.net/ ｜ https://projects.eclipse.org/projects/technology.edc
- E2open：https://www.e2open.com/
- Infor Nexus：https://www.infor.com/products/nexus
- SupplyOn：https://www.supplyon.com/
- project44：https://www.project44.com/

## 10. 待复核

1. SAP EWM 分散式部署的具体队列/IDoc 名称与串行化范围。
2. Coupa / Workday 的「多请购合并」具体产品名与启用条件。
3. Salesforce-to-Salesforce Case Sharing 的当前许可与数据范围。
4. Catena-X BPDM 的全局参与方标识是否强制 GLN 或允许税号。
5. X12 947 与 846 在「库存调整 vs 快照对账」中的边界。
