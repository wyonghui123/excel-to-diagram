# 供应商寻源对象模型（谈判 / RFQ / RFI / 报价 / 授标）— 规格 v1.0

> 日期：2026-11-20　状态：草案（待评审）
> 依据：`spec-procurement-task-object-model-2026-10-31.md`（T-D19 归属与派生）、`spec-purchase-order-object-model-2026-11-01.md`（取价链 / `price_source`）、`spec-purchase-contract-object-model-2026-11-16.md`、`spec-sales-quotation-object-model-2026-11-17.md`（报价对象范式）、`meta/migrations/v179__purchase_pricing.py`
> 对标：SAP Ariba Sourcing、Oracle Fusion Cloud Procurement（Sourcing / Supplier Qualification）
> 结论：**新建单一 `supplier_negotiation` 聚合根（type=rfq/rfi），报价落 `supplier_response`，授标落响应行字段并产出 PO 草稿与 `rate_tables` 价格事实。**

---

## 0. 实现契约摘要（≤50 行）

1. 聚合根只有一个：`supplier_negotiation`（谈判文档）。RFQ / RFI 用 `negotiation_type` 枚举区分，Auction 仅占位。
2. 五个对象：`supplier_negotiation` / `supplier_negotiation_line` / `supplier_negotiation_supplier` / `supplier_response` / `supplier_response_line`。
3. 授标不是独立对象：真源在 `supplier_response_line.award_status / awarded_qty / award_reason`；谈判行不落汇总缓存，读取时聚合。
4. 状态：谈判 `draft → published → closed → evaluating → awarded / cancelled`；响应 `submitted → shortlisted → awarded / partially_awarded / lost / disqualified / withdrawn / expired`。
5. 可见性三档：`open / blind / sealed`。P0 实现 `open` 与 `sealed`；`sealed` 在 `due_at` 前任何业务角色都看不到响应。
6. 授标是独立审批动作（`approval_policies` scope=`supplier_negotiation`, action=`award`），审批通过才真正落字段。
7. 授标后写回两处：`rate_tables(type='quotation', scope_bo='purchase_order', supplier_party_id=中标供应商) + rate_records`（价格事实），以及按供应商生成 PO 草稿（`price_source='quotation'`、行上 `source_quotation_line_id`）。
8. 报价不消耗需求数量：**不建 `doc_flow` 规则、不占数量池**；只有授标生成的 PO 才通过既有采购链路消耗请购行。
9. P0 不建：供应商门户、反向拍卖、两阶段信封、资质域、Award 优化器、BPA 独立对象。
10. P0 报价录入方式：采购代录 + CSV 导入（无供应商门户）；此条为开放问题 Q1 的默认取舍。
11. 权限码：`supplier_negotiation:read|create|update|delete|publish|award`、`supplier_response:read|create|update`；管理员直通。
12. 新增配置全部走元数据：`type_definitions`、`number_sequences`、`approval_policies`、`control_parameters`、`ui_view_config`（列表标记/队列/阶段/活动）。
13. 新增列四处：`rate_tables.source_negotiation_id`（授标幂等）、`rate_tables.supplier_party_id`（供应商维度）、`rate_records.source_response_line_id`、`purchase_order_lines.source_quotation_line_id`（后两者为归属字段）；同时 `PurchasePricingService._scoped_tables` 增加供应商过滤（仅当订单提供供应商且表上供应商非空时命中）。
14. 测试入口：`python d:\filework\test.py --single meta/tests/test_supplier_sourcing.py`（禁 pytest）。
15. 授标产出由 `award_outcome` 配置决定：`po` / `contract` / `price_only`，默认 `po`；`price_only` 只写价格事实，不生成任何单据。
16. 报价表停用边界：只停用本寻源生成的旧表（`source_negotiation_id` 非空），采购员人工维护的报价表一律不动。
17. 授标审计：不建 Award 表，但逐行接受/拒绝、理由、审批任务 id 必须写入 `audit_logs.extra_data`，并作为比价页签的历史数据源。
18. 平台复用：审批、任务、状态机、编号、审计、附件、导入、调度、权限、列表/详情页全部复用现有能力，不新建同类机制；映射见 §15。

---

## 1. 结论先行

| 问题 | 结论 |
|---|---|
| RFQ 与 RFI 要不要两个对象？ | **不要**。同表 + `negotiation_type` 枚举，Oracle 的 `PON_AUCTION_HEADERS_ALL + DOCTYPE_ID` 已验证该模式。 |
| 要不要 Sourcing Project 层？ | **不要**。请购与寻源规则已经承担项目上下文；需要分组时用 `parent_negotiation_id`。 |
| 授标要不要独立表？ | **不要**。行级字段 + 产出单据，避免第六张表与第二份真相。 |
| 供应商资质要不要建域？ | **不要**。P0 只校验 `vendor_account` 状态；资质问卷 P2 再议。 |
| 供应商报价怎么进系统？ | P0 采购代录 / CSV 导入；门户 P2。 |
| 授标一定生成 PO 吗？ | 不一定。`award_outcome` 可配置为 `po` / `contract` / `price_only`，默认 `po`。 |
| 报价与取价引擎的关系？ | 报价是过程事实，`rate_tables` 是取价资产；授标后写回，引擎保持单一入口。 |
| 与销售报价的关系？ | 复用「独立编号 + 类型 + 审批 + 赢输状态」范式，但不共用表、不共用状态机。 |

---

## 2. 范围与非目标

### 2.1 范围（P0）

- 从已批准请购行创建询价（RFQ）
- 邀请供应商（手工 + 寻源规则建议）
- 发布、截止、迟到标记
- 报价录入/修订（内部代录 + CSV）
- 密封报价可见性控制
- 行级比价矩阵（价格 / 交期 / MOQ / 有效期）
- 行级授标、拆分授标、授标审批
- 授标写回：PO 草稿 + `rate_tables`
- 列表超期/状态标记、我的队列
- 审批任务挂 `tasks(doc_ref_type='supplier_negotiation')`

### 2.2 非目标

| 不做 | 原因 |
|---|---|
| 供应商自助门户 / Ariba Network 式协作 | 无外部账号体系；P2 评估 |
| 反向拍卖（English/Dutch/Japanese） | 实时竞价需要独立通道与风控，无运营场景 |
| 两阶段信封（技术标 / 商务标） | P2，先用需求项标注技术/商务 |
| Award 优化器 / 组合授标方案 | 依赖运筹模型，人工比价足够 |
| 供应商资质域（Initiative/Questionnaire/Rule Set） | 与寻源解耦，P2 |
| BPA / CPA 独立对象 | 用 `purchase_contract` 承载框架协议 |
| 多轮 BAFO | P1 用 `revision_no` + 短名单再报价实现 |
| 电子签章 / 合同文本生成 | 走采购合同既有能力 |

---

## 3. 产品对标结论

### 3.1 Ariba / Oracle 共识

| 结论 | SAP Ariba | Oracle Fusion |
|---|---|---|
| RFQ/RFI 同一对象、类型区分 | Sourcing Event + Event Type | Negotiation + `DOCTYPE_ID` |
| 授标落响应行、可拆行 | Split Award | `AWARD_QUANTITY / AWARD_REASON` 在响应行 |
| 资质是独立域 | SLP qualification | Supplier Qualification Management |
| 密封报价是可见性规则 | Sealed bid 规则链 | Open / Blind / Sealed 三档 |
| 配置层与对象层分离 | Template / Library | Negotiation Style / Template |
| 授标是独立审批点 | Award 审批 | Approve Award |

### 3.2 采纳与简化

| 概念 | 采纳方式 |
|---|---|
| Negotiation | 采纳为唯一聚合根，`negotiation_type` 枚举 |
| Style / Template | 简化为 `style_code` + 模板字段（P1），不建对象 |
| Requirements | P0 用行备注 + 附件；P1 拆 `requirement` 子对象 |
| Response / Bid | 采纳为 `supplier_response` + 行 |
| Award | 采纳为响应行字段 + 审批动作，不建对象 |
| Outcome Document | 采纳：按 `award_outcome` 产出 PO / 采购合同 / 仅价格事实 |
| Visibility | 采纳三档枚举，P0 只实现两档 |
| Supplier Qualification | 不建；邀请时校验 `vendor_account` |
| Reverse Auction / Proxy Bid | 不采纳 |
| Two-stage / Envelope | P2 |
| Negotiation Project | 不采纳，用 `parent_negotiation_id` |

### 3.3 九家产品对标矩阵

| 产品 | RFQ/RFI 同对象 | RFQ 与报价 | 授标落点 | 价格回写 |
|---|---|---|---|---|
| SAP Ariba | 是（Event 类型） | 分开（Event / Response） | Award 方案 + 响应 | 合同 / 目录 |
| Oracle Fusion | 是（Negotiation 类型） | 分开（Negotiation / Bid） | 响应行字段 | PO / BPA / CPA |
| SAP S/4HANA | 否（RFI 走 Ariba） | 分开（两张单据，同 EKKO/EKPO 凭证族） | 报价行标志位 | 信息记录（可选）/ PO / 合同 |
| D365 SCM | 否 | 三层：RFQ case → 每供应商 RFQ → reply | 接受 reply 行（可拆分） | PO / 采购协议行 |
| Coupa | 是（event-type） | 分开（event / response） | 响应按行 award | 合同 / 目录 → PR/PO |
| NetSuite | 否 | 分开（RFQ / Vendor RFQ） | 行级 Award → 采购合同 | 合同继承阶梯价 |
| Infor LN | 否 | 分开（RFQ / Responses 分会话） | 响应行 Accepted + Convert | PO / 合同 / Price Book |
| Workday | 是（event_type） | 分开（Event / Bid） | Award Line Item | 授标价 → 请购行 |
| Odoo | 否 | **同一对象**（`purchase.order` 的 draft） | 确认某张 RFQ | 仅首次写 supplierinfo |

跨产品结论：

1. **报价独立于采购订单**是主流（9 家中 8 家）；Odoo 把 RFQ 做成 PO 草稿，无法支持一单多供应商、按行拆分授标与可追溯比价，是明确反模式。
2. **授标不是聚合根**（除 Ariba 的 Award 方案外均为响应行字段/标志位 + 接受拒绝日志），本规格保持无 Award 表。
3. **价格回写有两条路径**：过程 → 单据（SAP、D365），过程 → 价格资产（信息记录 / Price Book / 合同 / 目录）；主流不直接覆盖供应商主数据，本规格对应 `rate_tables` + `award_outcome`。
4. **供应商资质一律独立域**（Ariba SLP、Coupa SIM、Workday Onboarding、Infor ASL），确认 P0 只校验 `vendor_account`。

---

## 4. 对象模型

### 4.1 关系总览

```text
requisition (既有)
  └─ requisition_line (既有)
       └─ supplier_negotiation_line.requisition_line_id   [归属]

supplier_negotiation  1 ── N supplier_negotiation_line
                      1 ── N supplier_negotiation_supplier ── 1 parties / 0..1 vendor_account
                      1 ── N supplier_response ── 1 parties
                                  └─ 1 ── N supplier_response_line ── N ── 1 supplier_negotiation_line

supplier_response_line  1 ── 0..1 purchase_order_line.source_quotation_line_id   [归属]
supplier_response_line  1 ── 0..1 rate_records.source_response_line_id           [归属，新增]
supplier_negotiation    1 ── 0..N tasks(doc_ref_type='supplier_negotiation')
supplier_negotiation    1 ── 0..N case(source_object_type='supplier_negotiation')  [P1]
```

### 4.2 对象清单

| 对象 | 表名 | 定位 | 生命周期 |
|---|---|---|---|
| `supplier_negotiation` | `supplier_negotiations` | 谈判文档头（RFQ/RFI） | draft → published → closed → evaluating → awarded/cancelled |
| `supplier_negotiation_line` | `supplier_negotiation_lines` | 需求行 / 批次 | open → awarded / cancelled |
| `supplier_negotiation_supplier` | `supplier_negotiation_suppliers` | 受邀供应商 | invited → responded / declined / withdrawn |
| `supplier_response` | `supplier_responses` | 供应商应答头 | submitted → shortlisted → awarded / lost / disqualified / withdrawn / expired |
| `supplier_response_line` | `supplier_response_lines` | 应答行（含阶梯价） | none → awarded / rejected |

### 4.3 `supplier_negotiation`（头）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int PK | 是 | 主键 |
| `negotiation_no` | varchar(64) | 是 | 编号，唯一，发布后不可改；按类型取号 |
| `title` | varchar(200) | 是 | 标题 |
| `negotiation_type` | varchar(32) | 是 | `rfq` / `rfi` / `auction`（P0 仅前两者） |
| `status` | varchar(32) | 是 | 见 §6.1 |
| `purchase_org_id` | FK orgs | 是 | 采购组织 |
| `buyer_user_id` | FK users | 是 | 采购员；队列过滤依据 |
| `currency_id` | FK currencies | 条件 | RFQ 必填；RFI 可空 |
| `due_at` | datetime | 是 | 响应截止 |
| `published_at` | datetime | 否 | 发布时间 |
| `closed_at` | datetime | 否 | 关闭时间 |
| `awarded_at` | datetime | 否 | 授标完成时间 |
| `visibility_mode` | varchar(16) | 是 | `open` / `blind` / `sealed`，默认 `sealed` |
| `allow_late_response` | bool | 是 | 是否接受迟到报价，默认否 |
| `allow_over_award` | bool | 是 | 是否允许超量授标，默认否 |
| `allow_multi_currency` | bool | 是 | 是否允许供应商用不同币种报价，默认否 |
| `award_outcome` | varchar(16) | 是 | `po` / `contract` / `price_only`，默认 `po`；决定授标后产出 |
| `requisition_id` | FK requisitions | 否 | 单一来源请购（头级归属）；多请购时留空，行级记录 |
| `parent_negotiation_id` | FK self | 否 | 多轮 / RFI→RFQ 转化来源 |
| `revision_no` | int | 是 | 默认 1；多轮时递增 |
| `style_code` | varchar(64) | 否 | 配置样式（术语/字段显隐），P1 生效 |
| `approval_status` | varchar(32) | 是 | `none / pending / approved / rejected`（发布与企业授标共用） |
| `default_payment_term_id` | FK payment_terms | 否 | 默认付款条件，带入 PO |
| `incoterm_code` | varchar(16) | 否 | 贸易条款 |
| `remarks` | text | 否 | 备注 |
| `created_by` / `created_at` / `updated_at` / `tenant_id` | 通用 | 是 | 平台通用列 |

索引：
- `UNIQUE(negotiation_no)`
- `INDEX(status, due_at)`
- `INDEX(requisition_id)`
- `INDEX(parent_negotiation_id)`
- `INDEX(tenant_id, buyer_user_id, status)`

### 4.4 `supplier_negotiation_line`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int PK | 是 | |
| `negotiation_id` | FK | 是 | 级联删除仅限 draft |
| `line_no` | int | 是 | 行号，对象内唯一 |
| `line_type` | varchar(16) | 是 | `goods` / `service` |
| `item_id` | FK items | 否 | 服务行可空 |
| `description` | varchar(500) | 是 | 物料描述 / 服务说明 |
| `uom_id` | FK uoms | 是 | 计量单位 |
| `qty` | decimal(18,6) | 是 | 需求数量 |
| `need_date` | date | 否 | 需求日期 |
| `lot_code` | varchar(32) | 否 | 批次/分组，近似 Ariba Lot；同 code 可作为整体授标单位 |
| `target_price` | decimal(18,6) | 否 | 目标价（建议值，只读展示，不参与授标计算） |
| `requisition_line_id` | FK requisition_lines | 否 | 来源请购行，归属字段 |
| `status` | varchar(16) | 是 | 生命周期状态：`open` / `cancelled`；授标完成度由响应行聚合派生，不落字段 |
| `remarks` | text | 否 | |

索引：`UNIQUE(negotiation_id, line_no)`、`INDEX(requisition_line_id)`、`INDEX(negotiation_id, lot_code)`。

### 4.5 `supplier_negotiation_supplier`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int PK | 是 | |
| `negotiation_id` | FK | 是 | |
| `supplier_party_id` | FK parties | 是 | 供应商主体 |
| `vendor_account_id` | FK vendor_accounts | 否 | 供应商账户（同一主体多账户时指定） |
| `invitation_status` | varchar(16) | 是 | `invited` / `declined` / `withdrawn`；`responded` 由响应存在性派生 |
| `invited_at` | datetime | 是 | 邀请时间 |
| `invitation_source` | varchar(16) | 是 | `manual` / `sourcing_rule` |
| `sourcing_rule_line_id` | FK sourcing_rule_lines | 否 | 来源规则行，回答"为什么邀请它" |
| `decline_reason` | varchar(200) | 否 | |
| `remarks` | text | 否 | |

约束：`UNIQUE(negotiation_id, supplier_party_id)`；`INDEX(supplier_party_id)`。`responded_at` 不落字段，由该供应商最早一份 `supplier_response.submitted_at` 派生。

### 4.6 `supplier_response`（应答头）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int PK | 是 | |
| `negotiation_id` | FK | 是 | |
| `supplier_party_id` | FK parties | 是 | |
| `revision_no` | int | 是 | 默认 1；重新报价递增，旧版保留 |
| `status` | varchar(24) | 是 | 见 §6.2 |
| `submitted_at` | datetime | 否 | 服务端时间 |
| `currency_id` | FK currencies | 是 | 报价币种 |
| `fx_rate` | decimal(18,8) | 否 | 提交时对本位币汇率快照；比价用 |
| `incoterm_code` | varchar(16) | 否 | |
| `payment_term_id` | FK payment_terms | 否 | |
| `valid_from` / `valid_to` | date | 否 | 报价有效期 |
| `awarded_at` | datetime | 否 | 授标时间 |
| `remarks` | text | 否 | |
| `created_by` / `created_at` / `updated_at` / `tenant_id` | 通用 | 是 | |

约束：`UNIQUE(negotiation_id, supplier_party_id, revision_no)`；`INDEX(negotiation_id, status)`。响应金额由响应行实时汇总，授标完成度由 `status` 表达，两者都不落缓存列。

### 4.7 `supplier_response_line`（应答行）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int PK | 是 | |
| `response_id` | FK | 是 | |
| `negotiation_line_id` | FK | 是 | 应答的询价行 |
| `qty` | decimal(18,6) | 是 | 可供应数量（默认等于询价数量） |
| `unit_price` | decimal(18,6) | 是 | 不含税单价 |
| `qty_from` / `qty_to` | decimal(18,6) | 否 | 阶梯区间；一对响应行代表一档 |
| `uom_id` | FK uoms | 是 | 报价单位（须可换算到询价单位） |
| `lead_time_days` | int | 否 | 交期 |
| `moq` | decimal(18,6) | 否 | 最小起订量 |
| `valid_from` / `valid_to` | date | 否 | 行级有效期，覆盖头 |
| `tax_code_id` | FK tax_codes | 否 | 税码 |
| `award_status` | varchar(16) | 是 | `none` / `awarded` / `rejected` |
| `awarded_qty` | decimal(18,6) | 是 | **授标数量真源**，默认 0 |
| `award_reason` | varchar(200) | 否 | 授标/落选理由 |
| `awarded_at` | datetime | 否 | |
| `remarks` | text | 否 | |

约束：`UNIQUE(response_id, negotiation_line_id, qty_from)`；`INDEX(negotiation_line_id)`。

> 阶梯价不使用 JSON：同一询价行、同一响应下按 `qty_from` 拆多行，与 `rate_records` 的 `qty_from/qty_to` 口径一致。

### 4.8 P1/P2 才考虑的对象

| 对象 | 阶段 | 理由 |
|---|---|---|
| `supplier_negotiation_requirement` | P1 | 问卷/技术要求独立成行，支持权重与评分；P0 用行备注 + 附件 |
| `supplier_negotiation_attachment` | P1 | 若平台尚无通用附件表再建 |
| `supplier_qualification_*` | P2 | 独立资质域，不在本规格内 |
| `supplier_auction_*` | 不建 | 反向拍卖超范围 |

---

## 5. 关系与基数

| 关系 | 基数 | 实现 | 删除策略 |
|---|---|---|---|
| negotiation → line | 1:N | `line.negotiation_id` | 仅 draft 可删；其余级联禁止 |
| negotiation → invited supplier | 1:N | `supplier.negotiation_id` | draft 可删；发布后只能 `withdrawn` |
| negotiation → response | 1:N | `response.negotiation_id` | 响应不可删，只能 `withdrawn` / 归档 |
| response → response_line | 1:N | `response_line.response_id` | 随响应归档 |
| response_line → negotiation_line | N:1 | `response_line.negotiation_line_id` | 禁止跨谈判引用 |
| negotiation_line → requisition_line | N:1 | `requisition_line_id` | 请购行不可删；询价行可取消 |
| invited supplier → party | N:1 | `supplier_party_id` | 主体不可删 |
| response_line → PO line | 1:0..1 | `purchase_order_lines.source_quotation_line_id` | 归属字段，PO 取消不影响响应 |
| response_line → rate_record | 1:0..1 | `rate_records.source_response_line_id` | 归属字段，价格历史永久保留 |
| negotiation → task | 1:N | `tasks.doc_ref_type/doc_ref_id` | 任务终态保留 |
| negotiation → case | 1:N | `cases.source_object_type/source_object_id` | P1 |

**T-D19 判定**
- 请购 → 谈判：归属（字段 `requisition_id / requisition_line_id`）
- 谈判 → 响应：归属（`response.negotiation_id`）
- 响应行 → PO 行：归属（`source_quotation_line_id`）
- 报价 → 数量消耗：**不建立派生边**。报价不是承诺，不参与 `doc_flow_edges`。

---

## 6. 状态机与审批点

### 6.1 谈判状态

```text
draft ──publish──▶ published ──close/due──▶ closed ──start_eval──▶ evaluating
  │                    │                                              │
  │                    └────────────cancel──────────────┐            ├──award──▶ awarded
  └────────cancel──▶ cancelled                          ▼            │
                                                   cancelled         └──cancel──▶ cancelled
```

| 转换 | 触发 | 守卫 |
|---|---|---|
| draft → published | `publish` 动作 | ≥1 行、≥1 受邀供应商、`due_at > now`、发布审批通过（若配置） |
| published → closed | 定时器或 `close` 动作 | 到达 `due_at` 或人工提前关闭 |
| closed → evaluating | `start_evaluation` 动作 / 自动 | 至少一份有效响应 |
| evaluating → awarded | `award` 审批通过 | 至少一行有授标 |
| draft/published/closed/evaluating → cancelled | `cancel` 动作 | 记录原因；已授标禁止取消 |

授标完成度由响应行聚合派生（部分/全部），不落头字段。状态 `awarded` 表示授标动作已完结，不表示每行都满额。

### 6.2 响应状态

```text
submitted ──shortlist──▶ shortlisted ──award──▶ awarded / partially_awarded
    │                         │                        │
    ├──disqualify──▶ disqualified                     └──re-award──▶ ...
    ├──withdraw──▶ withdrawn
    └──过期扫描──▶ expired（valid_to < today 且未被授标）
```

| 转换 | 触发 | 守卫 |
|---|---|---|
| submitted → shortlisted | `shortlist` | 谈判处于 closed/evaluating |
| submitted/shortlisted → awarded | `award` 审批通过 | 该响应至少一行获得 `awarded_qty > 0` 且全部行满额 |
| → partially_awarded | 同上 | 部分行获授标 |
| → lost | 同批授标完成 | 未获任何授标 |
| → disqualified | `disqualify` | 记录理由；不可再授标 |
| → withdrawn | 供应商撤回（P0 由采购代操作） | 未授标 |
| → expired | 每日扫描 | `valid_to < today`，未授标 |

### 6.3 审批点

| 审批点 | 是否默认启用 | 载体 |
|---|---|---|
| 发布审批 | 否（可按金额/组织开启） | `approval_policies(scope_bo='supplier_negotiation', action='publish')` |
| 授标审批 | 是 | `approval_policies(..., action='award')` |
| PO 审批 | 沿用采购订单既有规则 | 不新增 |

审批任务统一写 `tasks(type='approval', doc_ref_type='supplier_negotiation', doc_ref_id=<id>)`；审批通过回调执行 `publish` / `award` 的服务端动作（幂等）。

---

## 7. 业务逻辑

### 7.1 从请购创建谈判

输入：`requisition_line_ids[]`、`negotiation_type='rfq'`、`due_at`、`buyer_user_id`。

1. 校验请购行状态为「已批准 / 可寻源」，且未被其他未关闭谈判引用（防重复询价）。
2. 复制 `item_id / description / uom_id / qty / need_date` 到询价行；`requisition_line_id` 归属。
3. 若所有行同属一张请购，写头 `requisition_id`；否则留空。
4. `target_price` 取 `PurchasePricingService` 的建议价（最近采购价 / 标准成本），只作展示。
5. 按 `sourcing_rule` 评估候选供应商，生成 `supplier_negotiation_supplier(invitation_status='invited', invitation_source='sourcing_rule')`；采购员可增删。
6. 生成编号、状态 `draft`。

### 7.2 邀请供应商

- 手工邀请：选择 `parties` 中 `party_type` 含供应商的主体；如有 `vendor_account`，默认带出。
- 规则邀请：调用 `sourcing_rule` 解析，命中的 `sourcing_rule_line_id` 写入邀请记录。
- 校验：`vendor_account.status` 为 `blocked/inactive` 时禁止邀请（字段不存在则跳过校验，不阻断）。
- 去重：`(negotiation_id, supplier_party_id)` 唯一。

### 7.3 发布、截止与迟到

- 发布时快照 `published_at`，`due_at` 必须晚于当前时间至少 1 小时（可配）。
- 截止由调度器每分钟扫描 `status='published' AND due_at <= now` → `close`。
- 迟到：`submitted_at > due_at` 且 `allow_late_response=false` → 拒绝提交（409 `NEGOTIATION_CLOSED`）；允许时标记 `late=true`（响应行备注/审计，不新增列）。
- 关闭后供应商不可再提交；采购可人工 reopen（P1）。

### 7.4 响应录入与修订

- P0 无门户：采购代录，`created_by` 记录操作人，`remarks` 记录"代录供应商 X"。
- CSV 导入：列 = 询价行号、单价、阶梯起止、交期、MOQ、有效期、税码；失败整批回滚并返回行级错误。
- 提交校验：
  - 所有必填行至少一个阶梯价；单价 ≥ 0；
  - `qty_from < qty_to`；阶梯区间不得重叠；
  - 报价单位必须能换算到询价单位；
  - 响应行只能引用同一谈判的行。
- 修订：提交后不可改，只能新建 `revision_no + 1` 的响应；旧版保留，比价默认取最新有效版本。
- 多币种：`allow_multi_currency=false` 时强制谈判币种；开启时写 `fx_rate` 快照，比价折算为本位币。

### 7.5 开标与可见性

| 模式 | 截止前 | 截止后 |
|---|---|---|
| `open` | 采购可见全部；供应商可见他人（P2 门户） | 全部可见 |
| `blind` | 采购可见；供应商互相不可见（P2） | 全部可见 |
| `sealed` | **任何业务角色不可见**（仅系统管理员/审计可查） | 全部可见 |

- 实现位置：响应查询服务统一走 `visible_responses(negotiation, user)`，禁止各接口自行判断。
- `sealed` 下比价接口返回 409 `NEGOTIATION_NOT_OPENED`；审计写入 `audit_logs`。

### 7.6 比价与评审

- 比价矩阵：行 × 供应商，展示折算单价、交期、MOQ、有效期、是否迟到、是否超期。
- 排序：默认按「折算总价」升序；支持切换交期/单价；不自动推荐中标。
- 评分（P1）：需求项权重 + 人工打分；P0 只做价格/交期排序，不落分数表。
- 比价数据只读，不落快照表；导出 CSV 由前端生成。

### 7.7 授标

输入：`[{negotiation_line_id, response_line_id, awarded_qty, reason}]`。

1. 校验谈判处于 `closed/evaluating`；响应为 `submitted/shortlisted`；响应未过期（或人工 override + 理由）。
2. 校验行归属、数量：
   - `awarded_qty > 0`；
   - 同一询价行累计授标 ≤ `qty`（`allow_over_award=true` 时放行但记录审计）；
   - 同一响应行只能被授标一次；
   - `lot_code` 非空且配置 `lot_award_whole=true` 时，同批次必须一起授标给同一供应商。
3. 生成授标批次日志到 `audit_logs`（不建表）：`action='award'`，`extra_data` 保存逐行明细（询价行、响应行、接受/拒绝、数量、理由）与审批任务 id；该日志同时作为比价页签的历史数据源。
4. 若配置授标审批 → 状态保持 `evaluating`，创建审批任务；审批通过后执行第 5 步（幂等键：谈判 id + 审批任务 id）。
5. 落字段：`response_line.award_status='awarded'`、`awarded_qty`、`award_reason`、`awarded_at`；未选中行 `rejected`。
6. 回写响应状态（awarded / partially_awarded / lost）；头表不存 `award_status`，完成度由行聚合。
7. 不写行级汇总缓存：行授标数量按 `SUM(supplier_response_line.awarded_qty)` 实时聚合。
8. 谈判 `status='awarded'`、`awarded_at`；按 `award_outcome` 调用 §7.8 写回（`po` / `contract` / `price_only`）。

### 7.8 授标后写回

**A. 价格事实 → `rate_tables`**

- 每个「供应商 + 币种 + 有效期」生成一张 `rate_tables`：
  - `type='quotation'`、`scope_bo='purchase_order'`、`status='approved'`（取价引擎只读 approved）、`supplier_party_id=中标供应商`、`owner_org_id=采购组织`、`currency=报价币种`；
  - `source_negotiation_id` 新增归属列，唯一索引 `(source_negotiation_id, supplier_party_id)` 保证幂等；
  - 每条获授标响应行写一条 `rate_records`（`keys` 写 `item_id`、`rate_unit` 写单位、`qty_from/qty_to`、`rate=unit_price`、`valid_from/to`、`source_response_line_id`）；
  - 停用边界：新表生效时，只把**本寻源生成**的旧表（`source_negotiation_id IS NOT NULL`）置 `inactive`；采购员人工维护的报价表、其他来源的表一律不动。
- **取价引擎需同步扩展**：`PurchasePricingService._scoped_tables` 在订单带 `supplier_party_id` 时，优先取该供应商的报价表；表上供应商为空时仍可作为通用报价表命中。这是本规格唯一改既有服务逻辑的地方，必须配回归测试。
- 报价表是授标事实的派生投影，可由响应行重放重建；不得成为唯一真相。
- 定价引擎其余顺序不改：`PurchasePricingService._resolve` 继续按既有优先级读取。

**B. 采购订单草稿（`award_outcome='po'`）**

- 按供应商分组生成 PO：调用既有 `PurchaseOrderService`，不复制实现。
- PO 行：`qty=awarded_qty`、`unit_price`、`tax_code_id`、`requested_date=need_date`、`price_source='quotation'`、`source_quotation_line_id=response_line.id`；
- `price_trace` 快照：`negotiation_no / response_id / revision_no / awarded_at`；
- 幂等：同一 `source_quotation_line_id` 只生成一次 PO 行（唯一索引）。
- 请购行消耗走既有采购链路（T-D3 合并采购 + `doc_flow`），本规格不新增规则。
- 未被授标的请购行保持可寻源状态，回到采购员队列。

**C. 框架协议（`award_outcome='contract'`，P1 实施）**

- 生成 `purchase_contract`（类型=框架协议），行引用 `source_quotation_line_id`；
- 不新建 BPA 对象。

**D. 仅价格事实（`award_outcome='price_only'`）**

- 只执行 A，不生成 PO 或合同；适用于仅维护供应商报价、后续由采购员手工下单的场景；
- 授标仍落响应行字段并写审计，保证可追溯。

### 7.9 RFI 专有流程

- RFI 不要求价格：响应行允许 `unit_price` 为空，改填 `remarks` / 附件（P0 用 `supplier_response.remarks`）。
- RFI 关闭后状态 `closed`，可执行 `convert_to_rfq`：
  - 复制谈判行与受邀供应商；
  - 新谈判 `negotiation_type='rfq'`、`parent_negotiation_id=原 id`、`status='draft'`、新编号；
  - RFI 本身 `status='awarded'`（表示已得出结论，不产生价格/PO）。
- P1 增加「资质结论」字段与问题库引用。

### 7.10 取消、删除与过期

- 取消：`draft/published/closed/evaluating` 可取消；已产生授标禁止取消（只能走 PO 取消/退货链路）。
- 删除：仅 `draft` 且无响应；软删除写入 `audit_logs`。
- 过期扫描：每日将 `valid_to < today` 且未授标的响应置 `expired`；授标时二次校验，过期响应默认拒绝。

---

## 8. 规则清单

| 编号 | 规则 | 违反时 |
|---|---|---|
| N-01 | `negotiation_no` 全局唯一且发布后不可改 | 400 `NEGOTIATION_NO_IMMUTABLE` |
| N-02 | `negotiation_type` 发布后不可改 | 400 |
| N-03 | 仅 `draft` 可增删行/邀请供应商 | 409 `NEGOTIATION_NOT_DRAFT` |
| N-04 | 发布前 ≥1 行、≥1 受邀供应商、`due_at > now` | 400 `NEGOTIATION_PUBLISH_INVALID` |
| N-05 | 同一供应商在同一谈判同一修订号只能一份响应 | 409 `DUPLICATE_RESPONSE` |
| N-06 | 已提交响应不可改，只能新建修订 | 409 `RESPONSE_IMMUTABLE` |
| N-07 | 截止后提交按 `allow_late_response` 决定拒绝或标记 | 409 `NEGOTIATION_CLOSED` |
| N-08 | `sealed` 截止前任何业务角色不可见响应 | 409 `NEGOTIATION_NOT_OPENED` |
| N-09 | 只有 `submitted/shortlisted` 响应可授标 | 409 `RESPONSE_NOT_AWARDABLE` |
| N-10 | 同一询价行累计授标 ≤ 需求数量（除非 `allow_over_award`） | 400 `AWARD_QTY_EXCEEDED` |
| N-11 | 同一响应行只能被授标一次 | 409 `RESPONSE_LINE_ALREADY_AWARDED` |
| N-12 | 授标必须走审批（若配置），未批准不得落字段 | 409 `AWARD_PENDING_APPROVAL` |
| N-13 | 已过期响应默认不可授标，人工 override 必须填理由 | 400 `RESPONSE_EXPIRED` |
| N-14 | 授标生成 PO 必须幂等（`source_quotation_line_id` 唯一） | 直接跳过已生成行 |
| N-15 | 报价不消耗数量池，不写 `doc_flow_edges` | 代码评审拦截 |
| N-16 | 报价单位必须可换算到询价单位 | 400 `UOM_NOT_CONVERTIBLE` |
| N-17 | 阶梯区间不得重叠、`qty_from < qty_to` | 400 `PRICE_TIER_INVALID` |
| N-18 | 多币种关闭时响应币种必须等于谈判币种 | 400 `CURRENCY_MISMATCH` |
| N-19 | 已授标谈判禁止取消 | 409 `NEGOTIATION_AWARDED` |
| N-20 | 删除仅限 `draft` 且无响应 | 409 `NEGOTIATION_DELETE_FORBIDDEN` |
| N-21 | 邀请供应商不得跨租户 | 403 |
| N-22 | 所有状态转换只经服务层，禁止通用 CRUD 直接改 `status` | 403 `FIELD_POLICY` |
| N-23 | 授标写回的报价表必须绑定 `supplier_party_id`；取价时不得用 A 供应商的报价命中 B 供应商的订单 | 400 `QUOTATION_SUPPLIER_MISMATCH` |
| N-24 | 同一供应商多份修订时，有效版本 = `revision_no` 最大且未撤回；比价与授标只读有效版本 | 400 `RESPONSE_REVISION_AMBIGUOUS` |
| N-25 | 禁止写入派生汇总列（行授标数量、响应金额）；读取时聚合 | 代码评审拦截 |

---

## 9. 配置

### 9.1 类型与编号

| 配置 | 值 |
|---|---|
| `type_definitions.scope_bo` | `supplier_negotiation` |
| 头类型 codes | `rfq`（询价）、`rfi`（信息征询）、`auction`（停用占位） |
| 行类型 | 复用 `goods` / `service` |
| `number_sequences` | `rfq_no` → `RFQ-{YYYY}-{0001}`；`rfi_no` → `RFI-{YYYY}-{0001}` |

### 9.2 审批策略

| 配置 | 默认 |
|---|---|
| `approval_policies(scope_bo='supplier_negotiation', action='publish')` | 关闭；可按 `purchase_org` 或金额开启 |
| `approval_policies(scope_bo='supplier_negotiation', action='award')` | 开启；按金额分级 |
| 审批任务 | `tasks(approval, doc_ref_type='supplier_negotiation')` |

### 9.3 控制参数

| key | 默认 | 说明 |
|---|---|---|
| `sn_default_visibility` | `sealed` | 新建默认可见性 |
| `sn_allow_late_response` | `false` | 组织级默认 |
| `sn_allow_over_award` | `false` | 组织级默认 |
| `sn_min_notice_hours` | `1` | 发布到截止的最小时长 |
| `sn_min_suppliers` | `1` | 发布所需最少受邀供应商 |
| `sn_award_approval_threshold` | 空 | 超过金额走审批（空=全部审批） |
| `sn_lot_award_whole` | `false` | 同 `lot_code` 是否必须整体授标 |
| `sn_award_outcome_default` | `po` | 新建谈判的默认产出模式：`po` / `contract` / `price_only` |
| `sn_response_reminder_days` | `3` | 截止前提醒（P1） |

### 9.4 权限

| 权限码 | 授予 |
|---|---|
| `supplier_negotiation:read` | 采购员 / 采购主管 / 财务只读 |
| `supplier_negotiation:create` | 采购员 |
| `supplier_negotiation:update` | 采购员（仅本人草稿；主管可全部） |
| `supplier_negotiation:publish` | 采购员 |
| `supplier_negotiation:award` | 采购主管 |
| `supplier_negotiation:delete` | 采购主管 |
| `supplier_response:read` | 与谈判读权限一致；`sealed` 另受开标规则约束 |
| `supplier_response:create` | 采购员代录 |
| `supplier_response:update` | 采购员（未提交前） |

数据范围：P0 按 `tenant_id` 隔离；`buyer_user_id` 只用于队列过滤，不做硬隔离。主管看全组织（后续如引入采购组织数据权限再扩展）。

### 9.5 UI 配置（`ui_view_config`）

**列表**
- 列：编号、标题、类型、状态、采购组织、采购员、截止时间、受邀数、响应数、授标状态
- 标记：`due_at < now` 且未关闭 → 超期；`status='evaluating'` → 待授标
- 队列：`all`、`mine`（`buyer_user_id=$current_user`）、`pending_award`（`status=evaluating`）、`overdue`
- 行内动作：发布、关闭、取消、比价、授标

**详情**
- 阶段指示：`stage_indicator`（draft/published/closed/evaluating/awarded）
- 页签：概览、需求行、受邀供应商、响应、比价、活动时间线
- 比价页签：`type: custom` 页签 + 只读端点 `GET /api/v2/bo/supplier_negotiation/<id>/compare`（复用 DetailPage 既有 custom 分支，不新增页签类型）
- 活动时间线：`audit_logs` + `task_events`（复用 K10e 能力）

### 9.6 任务与 case 集成

| 场景 | 载体 |
|---|---|
| 发布审批 / 授标审批 | `tasks(type='approval', doc_ref_type='supplier_negotiation')` |
| 截止前提醒（P1） | 调度器建 `tasks(type='follow_up', doc_ref_type='supplier_negotiation')` |
| 供应商未响应（P1） | case：`source_object_type='supplier_negotiation'`，`case_type` 由配置声明 |
| 授标后未生成 PO（P1） | case：同上 |

### 9.7 通知（P1）

- 邀请、截止提醒、授标结果三类；无门户时仅站内任务 + 邮件模板。
- 通知失败不阻断主流程，写 `audit_logs` 告警。

### 9.8 状态机与 BO Action 声明

| 项 | 声明方式 |
|---|---|
| 状态转换 | YAML `rule_type: state_transition`，`state_field`、`from_states`、`to_state`、`validation_expression`、`side_effects`（平台既有 `MetaStateTransition`） |
| 写动作 | YAML `actions` + `handler: <模块>:<函数>`，复用 `action_executor` 的自定义 handler，不自建路由 |
| 写面收口 | `generic_api_mode: read_only`，只允许 BO Action 写入（K8 既有语义） |
| 只读比价 | 自定义只读端点，不开放通用 CRUD |
| 审批 | `approval_policies` + `approval_task_service` + `task_decision_api`，不写审批引擎 |
| 调度 | `platform_scheduler` 注册截止关闭与过期扫描任务，不自建线程 |

---

## 10. 上下游流程

### 10.1 上游

| 上游 | 连接方式 | 说明 |
|---|---|---|
| 请购 `requisition / requisition_line` | 字段归属 `requisition_id / requisition_line_id` | 仅「已批准」行可询价；同一行不允许同时挂在两个未关闭谈判 |
| 寻源规则 `sourcing_rule / sourcing_rule_line` | 邀请记录 `sourcing_rule_line_id` | 产生初始候选供应商，可人工增删 |
| 供应商主数据 `parties / vendor_account` | FK | 邀请时校验状态；付款条件默认带出 |
| 物料 / 单位 / 税码 / 币种 / 汇率 | FK | 行与报价的取值域；汇率在提交时报快照 |
| 项目 / 需求（可选） | 经请购行间接关联 | 本规格不新增项目字段 |
| 控制参数 / 审批策略 | 运行时解析 | 默认可见性、迟到、超量、授标审批 |

### 10.2 下游

| 下游 | 连接方式 | 说明 |
|---|---|---|
| `rate_tables / rate_records` | 授标写回；`source_negotiation_id` / `source_response_line_id` | 价格事实，定价引擎唯一入口 |
| `purchase_order / purchase_order_line` | 授标生成草稿（`award_outcome='po'`）；`source_quotation_line_id` | `price_source='quotation'`；走既有 PO 服务 |
| `purchase_contract`（P1） | 框架协议（`award_outcome='contract'`），行引用响应行 | 不建 BPA |
| `tasks` | `doc_ref_type='supplier_negotiation'` | 审批与提醒 |
| `case`（P1） | `source_object_type='supplier_negotiation'` | 超期/异常；复用 K10 平台能力 |
| `audit_logs` | 状态、金额、授标明细 | 活动时间线数据源 |

### 10.3 端到端时序

```text
请购批准
  → 采购员选行建谈判（draft）
  → 规则建议 + 手工邀请（invited）
  → 发布（审批可选）→ 供应商收到（P2 门户；P0 线下）
  → 截止关闭 → 开标（sealed 解锁）
  → 录入/导入报价（submitted，可多修订）
  → 比价矩阵 → 选择授标行/数量 → 授标审批
  → 授标落字段 → 写 rate_tables → 按 award_outcome 生成 PO / 合同 / 仅价格
  → PO 审批/下达 → 收货/发票（既有链路）
  → 未授标请购行回到寻源队列
```

---

## 11. 数据范围与审计

- 所有对象带 `tenant_id`；跨租户引用一律 403。
- 审计事件：创建、发布、关闭、提交、修订、开标、授标、取消、删除、导出比价。
- 授标明细写 `audit_logs.extra_data`（JSON）：行 id、响应行 id、数量、理由、审批任务 id。
- 派生列不落库：行授标数量与响应金额读取时聚合；`approval_status` 是唯一允许的冗余门闩，由审批回调维护。

---

## 12. 分阶段与验收

### 12.1 P0（本规格实施范围）

1. 迁移：5 张表 + 索引 + `rate_tables.source_negotiation_id`、`rate_tables.supplier_party_id`、`rate_records.source_response_line_id`、`purchase_order_lines.source_quotation_line_id`
2. 元数据：5 个 YAML、类型/编号/审批/控制参数种子
3. 服务：`supplier_negotiation_service`、`supplier_response_service`、`supplier_award_service`、`supplier_compare_service`；`purchase_pricing_service._scoped_tables` 增加供应商过滤
4. API：BO Action（publish/close/start_evaluation/award/cancel/convert_to_rfq）+ 比价只读端点
5. UI：列表（队列/标记）、详情（阶段/时间线/比价）、授标弹窗、CSV 导入
6. 测试：服务契约、API、状态机、授标幂等、定价回归

P0 的 `award_outcome` 仅开放 `po` / `price_only`；`contract` 在 P1 启用。

平台复用：审批、任务、状态机、编号、审计、附件、导入、调度、权限、列表/详情页均走既有能力（§15），不自建同类机制。

### 12.2 P1

- RFI 问题库/问卷、评分权重
- 多轮报价 / 短名单 BAFO
- 提醒任务、case 集成
- 模板与样式配置
- 框架协议产出

### 12.3 P2

- 供应商门户（注册、投标、澄清）
- 两阶段信封
- 资质域
- 反向拍卖（如业务确需）

### 12.4 验收用例（至少）

| 用例 | 断言 |
|---|---|
| 从请购建谈判 | 行复制正确；`requisition_line_id` 归属；重复询价被拒 |
| 发布校验 | 无行/无供应商/截止时间非法 → 400 |
| 密封 | 截止前响应查询 409；关闭后可读 |
| 报价阶梯 | 重叠区间被拒；按 `qty_from` 排序 |
| 拆分授标 | 同一行两家供应商，累计数量不超需求 |
| 超量授标 | 默认拒绝；开启参数后放行并审计 |
| 授标审批 | 未批不落字段；批准后幂等写回 |
| 写回 rate_tables | 一供应商一表；`rate_records` 阶梯正确；重复授标不重复建表 |
| 取价供应商过滤 | A 供应商报价不被 B 供应商订单命中；无供应商通用表仍可命中 |
| 生成 PO | 按供应商分组；行 `price_source='quotation'`；重复授标不重复建行 |
| 授标产出模式 | `po` 生成 PO；`contract` 生成采购合同（P1）；`price_only` 不生成单据 |
| 人工报价表保护 | 停用旧表时仅停用 `source_negotiation_id` 非空的表；人工维护表保持 active |
| 授标审计 | `audit_logs` 含逐行接受/拒绝、数量、理由与审批任务 id |
| 取消/删除 | 已授标禁止取消；非 draft 禁止删除 |
| 权限 | 无 `award` 权限 403；跨租户 403 |

### 12.5 测试入口

```powershell
python d:\filework\test.py --single meta/tests/test_supplier_sourcing.py
python d:\filework\test.py --single meta/tests/test_supplier_award.py
```

禁止直接 `pytest`（铁律 L1）。

---

## 13. 开放问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | P0 无供应商门户，报价由采购代录是否可接受？ | 建议接受；Portal 放 P2 |
| Q2 | 框架协议用 `purchase_contract` 还是新建 BPA？ | 已定：复用 `purchase_contract`（`award_outcome='contract'`），不建 BPA |
| Q3 | `rate_tables.type` 枚举缺 `quotation`，与取价代码不一致 | 建议先行独立小修，补枚举值 |
| Q4 | 多币种折算基准日 | 建议报价提交日 + `fx_rate` 快照 |
| Q5 | 授标审批是否默认开启 | 建议开启，可按金额阈值关闭 |
| Q6 | 采购组织是否需要硬数据隔离 | P0 不做；有集团多组织需求再引入数据权限 |
| Q7 | RFI 是否需要评分与资质结论 | P1 再定，P0 只留备注/附件 |
| Q8 | 报价附件存放位置 | 复用平台附件能力；若无可 P1 建轻量表 |

---

## 14. 实施清单（文件级）

| 类型 | 文件 |
|---|---|
| 迁移 | `meta/migrations/v<next>__supplier_sourcing.py` |
| 元数据 | `meta/schemas/supplier_negotiation.yaml`、`supplier_negotiation_line.yaml`、`supplier_negotiation_supplier.yaml`、`supplier_response.yaml`、`supplier_response_line.yaml` |
| 既有元数据修改 | `rate_table.yaml`（`source_negotiation_id`、`supplier_party_id`）、`rate_record.yaml`（`source_response_line_id`）、`purchase_order_line.yaml`（`source_quotation_line_id`） |
| 既有服务修改 | `meta/services/purchase_pricing_service.py`（`_scoped_tables` 供应商过滤） |
| 服务 | `meta/services/supplier_negotiation_service.py`、`supplier_response_service.py`、`supplier_award_service.py`、`supplier_compare_service.py` |
| API | `meta/api/supplier_sourcing_api.py`（比价只读端点）；写面走 BO Action 声明 |
| 前端 | 复用 `MetaResourcePage` / `MetaListPage` / `DetailPage`（`type: custom` 页签）；新增通用 `BidComparison.vue`、`AwardDialog.vue`（非 Case 专属） |
| 测试 | `meta/tests/test_supplier_sourcing.py`、`test_supplier_award.py`、`test_supplier_compare_api.py` |
| 文档 | 本规格 + `tasks.md` 任务拆解 |

---

## 15. 平台能力复用与单一事实审查

### 15.1 复用矩阵

| 规格需求 | 平台既有能力 | 入口 | 结论 |
|---|---|---|---|
| 写动作（发布/关闭/授标/取消） | BO Action + 自定义 handler | `meta/core/action_executor.py`、`meta/core/action_models.py` | 直接复用，YAML 声明 |
| 写面收口 | `generic_api_mode: read_only` | `meta/api/bo_api.py` | 直接复用，不开放通用 CRUD |
| 审批 | `approval_policies` + `approval_task_service` + `task_decision_api` | `meta/api/task_decision_api.py` | 直接复用，不写审批引擎 |
| 待办与事件 | `tasks` / `task_events` / `task_inbox_api` | `meta/api/task_inbox_api.py` | 复用，`doc_ref_type='supplier_negotiation'` |
| 状态机 | `MetaStateTransition`（`state_field/from_states/to_state/validation_expression/side_effects`） | `meta/core/models.py`、`meta/docs/WORKFLOW_STATE_MACHINE.md` | 复用，YAML 声明转换 |
| 编号 | `type_definitions` + `number_sequence_engine` | `meta/core/number_sequence_engine.py` | 复用，按类型取号 |
| 审计 | `audit_logs` + `_audit_helper`（支持 `extra_data`） | `meta/api/_audit_helper.py` | 复用，授标明细写 extra_data |
| 附件 | `attachment_service`（target_type/target_id 关联） | `meta/services/attachment_service.py` | 复用，不建附件表 |
| 导入 | `ImportExportService`（批量校验与错误行） | `meta/services/import_export_service.py` | 复用，报价 CSV 导入 |
| 调度 | `platform_scheduler` | `meta/services/platform_scheduler.py` | 复用，截止关闭与过期扫描 |
| 权限 | `declare_permission` / `permission_gate` / `field_policy_engine` | `meta/core/permission_gate.py` | 复用，动作与字段级鉴权 |
| 租户 | `apply_tenant_scope` | `meta/core/tenant_sql_guard.py` | 复用，所有查询带租户谓词 |
| 列表（队列/标记） | `list.queues` / `list.markers` / `rowClassName` | `MetaResourcePage.vue`、`MetaListPage.vue` | 复用 K10e 能力，不写新列表页 |
| 详情（阶段/时间线/历史） | `DetailPage` 的 `stage_indicator` / `activity_timeline` / `history` / `custom` | `DetailPage.vue` | 复用，不新增页签类型 |
| 关联与比价 | `AssociationSection` 的 `customFetcher` + `type: custom` | `AssociationSection.vue` | 复用扩展点，只新增取数与组件 |
| case | K10 case 平台（来源对象、反向相关案例、活动） | `meta/services/case_service.py` | 复用，`source_object_type='supplier_negotiation'` |
| 文档修订 | `revision_service`（对象修订 diff） | `meta/api/bo_api.py` | **不复用**：报价修订是业务新版本，不是审计修订 |
| 数量池 | `doc_flow` 规则 | `meta/core/doc_flow_schema.py` | **不注册**：报价不消耗需求 |

### 15.2 单一事实审查（已修正）

| 原设计 | 问题 | 处理 |
|---|---|---|
| `negotiation_line.awarded_qty` | 与响应行双份真相 | 删除，读取时 `SUM(response_line.awarded_qty)` |
| `negotiation_line.status='awarded'` | 与聚合重复 | 状态只保留 `open` / `cancelled`，完成度派生 |
| `response.total_amount` | 汇总额缓存 | 删除，读取时实时汇总 |
| `response.award_status` | 与 `status` 重复 | 删除，用 `status` 表达 |
| `supplier.responded_at` / `invitation_status='responded'` | 与响应存在性重复 | 派生，不落字段；仅存 declined/withdrawn |
| `negotiation.award_status` | 与行级聚合重复 | 不落字段，派生 |
| `revision_no` + `parent_negotiation_id` | 两套"版本"语义 | 明确：`revision_no` = 同文档轮次；`parent` 仅 RFI→RFQ / 重新寻源 |
| 多份响应修订 | 无法判断有效版本 | N-24：有效版本 = 最大 `revision_no` 且未撤回，不新增 `is_current` |
| `negotiation.approval_status` | 理论上与审批任务重复 | **保留**：平台既有授权门闩，由审批回调维护，是唯一允许的冗余 |
| `rate_tables` / PO | 可能被当成唯一真相 | 定义为派生投影，可由响应行重放重建 |

### 15.3 结论

1. 不自建：审批、任务、状态机、编号、审计、附件、导入、调度、权限、列表/详情页。
2. 新增代码收敛为：4 个业务服务 + 1 个只读比价端点 + 2 个通用前端组件（`BidComparison.vue`、`AwardDialog.vue`）。
3. 唯一修改的既有服务：`purchase_pricing_service._scoped_tables` 增加供应商过滤。
4. 唯一新增列：`rate_tables.source_negotiation_id`、`rate_tables.supplier_party_id`、`rate_records.source_response_line_id`、`purchase_order_lines.source_quotation_line_id`。
5. 新增表只有 5 张业务表；不新增审批、任务、审计、附件、调度类表。

---

## 16. CHANGELOG

| 日期 | 版本 | 内容 |
|---|---|---|
| 2026-11-20 | v1.2 | 新增 §15 平台能力复用矩阵与单一事实审查；删除 5 个汇总缓存/冗余状态字段、2 处状态改为派生，补充有效修订规则 N-24、禁止派生列规则 N-25；明确状态机与 BO Action 的声明方式 |
| 2026-11-20 | v1.1 | 并入九家产品对标矩阵；新增 `award_outcome`（po/contract/price_only）、报价表停用边界（仅本寻源生成的表）、授标审计明细与比价历史 |
| 2026-11-20 | v1.0 | 首版：单一 Negotiation 聚合根、5 对象、授标行级、供应商绑定的报价表写回（含取价过滤）、配置与上下游；Ariba/Oracle 对标结论 |
