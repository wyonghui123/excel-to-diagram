# 销售报价单对象模型 Spec（Sales Quotation Object Model）

> 版本：v1.4 草案 ｜ 日期：2026-11-17 ｜ 状态：待评审
> 上游契约：[spec-sales-order-billing-object-model-2026-11-07.md](./spec-sales-order-billing-object-model-2026-11-07.md)、[spec-sales-contract-object-model-2026-11-15.md](./spec-sales-contract-object-model-2026-11-15.md)、[定价引擎 Spec](../superpowers/specs/2026-10-05-pricing-engine-spec.md)、[类型对象泛化 Spec](../superpowers/specs/2026-10-25-type-definition-generalization-spec.md)
> 平台基线：`document:` 六件套（G13）、`type_definitions`（`scope_bo` + `level` + `document_role` + `default_type_id`）、`line_type` 只读视图、`control_parameter_def/value`、`pricing_determination` + `calc_procedure` + `calc_result`、`approval` + `approval_policy`、`doc_flow_edges`（VBFA 模型）、`revision_no`
> 证据等级：`C` = 代码已核实；`S` = SAP 对标；`F` = Oracle Fusion 对标；`M` = 其他头部产品对标；`D` = 本 Spec 决策

---

## 0. 结论先行

### 0.1 一句话结论

销售报价单**不复用** `sales_order`、也不并入 `sales_contract`，新建 `sales_quotation`（头）/ `sales_quotation_line`（行）两张事实表；**零新增定价机制**（完全复用价目表 / 查找序列 / 定价过程 / 结果回放）；新增两个平台级能力——**复制式单据转化**（报价→订单，含映射 / 回链 / 幂等 / 可配多次）与**单据有效期**（`valid_from/valid_to` + 惰性过期 + 延期）。

### 0.2 采纳 / 不采纳

| # | 结论 | 采纳自 | 本 Spec 落点 | 证据 |
|---|---|---|---|---|
| A1 | 报价是**独立对象**（独立编号 / 类型 / 审批 / 有效期 / 赢输状态） | SAP `VBTYP=B`；D365 / Salesforce / NetSuite / 金蝶 | §3 / §4 | S/M |
| A2 | **不复用 `sales_order` 表**：权限、菜单、类型按 `scope_bo` 分权 | 平台 `type_definitions.scope_bo`（T-D20） | §0.3 / §3 | C/D |
| A3 | 定价**完整复用**（价目表 / 条件类型 / 存取序列 / 定价过程 / 排斥 / 回放） | 平台定价引擎 | §6 | C |
| A4 | 报价→订单采用**复制式转化 + 参考回链**，不占用 `doc_flow` 数量池 | SAP `VTAA`；Fusion Convert to Order；金蝶下推 | §7 | S/F/M |
| A5 | 转化默认 `price_mode=carry`（搬运报价价），显式重定价才 `repricing` | 定价引擎 FR-012；金蝶“按转换规则字段映射，不重新取价” | §7.4 | C/M |
| A6 | **有效期双日期** + 提交 / 接受 / 转化三处守卫 + `renew` 延期出口 | SAP `ANGDT/BNDDT`；Fusion `ExpirationDate`；NetSuite `Expires` | §5.2 | S/F/M |
| A7 | **不建版本链**；改价用 **Revise 语义**（旧单关闭 + 新单 + 修订号） | D365 Revise | §5.4 | M/D |
| A8 | 赢单 / 输单与审批状态**正交**（`status` × `approval_status`） | Fusion `WinStatusCode`；平台缓存范式 | §5 | F/C |
| A9 | 转化基数：**默认一次，可配置多次**；多次时可选累计数量控制 | 金蝶（有效期内不限次下推 + BOS 数量控制）；SAP 复制控制 | §3.3 / §7.3 | M/S |
| A10 | 头类型**不新增** `document_category`：用 `document_category=standard` + `document_role=quotation`；行类型走 `type_definitions.line` | 平台类型模型；同 `v280` 销售合同口径（不扩枚举） | §4.3 | C/D |
| A11 | 行为开关一律走**控制参数**，不进类型表 | `line_type.yaml` 设计边界；SAP 配置表思路 | §4.7 | C/S |
| A12 | 报价**不注册** `doc_flow_edges`；上下游用“转化记录 + 外键”表达 | `doc_flow_edges` 语义 = 数量消耗（VBFA）；报价不消耗 | §3.4 / §7.1 | C/S |
| A13 | 报价→合同**不建模**；合同免于三级转化 | 销售合同 §1.2 | §1.2 | C/D |

**不采纳（含理由）**

| # | 不采纳项 | 出处 | 理由 |
|---|---|---|---|
| N1 | 报价做成 `sales_order` 的一个状态 | SAP / Odoo 同表方案 | 同表两类单据无法按 `scope_bo` 分权、无法独立菜单/编号/审批，属元模型级改造 |
| N2 | 报价占用 `doc_flow` 池做部分转化 | 平台 doc_flow | 报价转订单是整单复制，无“余量”概念；混用会污染池口径 |
| N3 | Fusion 式多版本链（`is_active_version` + 版本对比） | Oracle Fusion | 版本链需“唯一生效版 + 历史只读 + 对比 UI”三件套；D365 的 Revise 已覆盖 90% 场景 |
| N4 | 自建 CPQ / 促销 / 返利 | Oracle CPQ | 配置求解已有 `configuration_price_service`；其余无需求 |
| N5 | SAP 式行类别多维确定表 | SAP 行类别确定 | 不做多维表；改用 `items.item_type` 驱动 + 头类型兜底（OQ-5 关闭） |
| N6 | 独立定价引擎 | 直觉设计 | 平台定价引擎已完整，再建一套会造成双真源 |

### 0.3 与既有对象的关系（先划清边界）

```
sales_quotation ──(转化记录)──> sales_order ──(doc_flow 释放)──> sales_contract
      │                              │
      └── 不产生库存/财务/逆向        └── contract_id（可空）
```

- 报价 **不是** 合同的前置必经环节：合同可独立创建，也可挂订单（现状）。
- 报价 **不是** 订单的状态：转化后是两张独立单据，靠转化记录 + 外键回链。
- 报价 **不参与** `doc_flow`：不占池、不写边、不影响合同余量。

---

## 1. 范围与非目标

### 1.1 范围

1. `sales_quotation` / `sales_quotation_line` 两张 schema + 转化记录表。
2. 单据骨架：编号、类型、状态机（含 revised）、审批、审计、组织范围、金额快照。
3. 有效期、过期判定与延期（renew）。
4. 取价与金额回写（复用定价引擎）。
5. 报价→订单复制式转化（映射 / 条件 / 回链 / 幂等 / 可配多次 / 数量控制）。
6. Revise 修订链（旧单关闭 + 新单 + `revised_from_id`）。
7. 类型、行类型、控制参数、关系模型与种子。
8. 测试与验收标准。

### 1.2 非目标

| # | 非目标 | 理由 / 去向 |
|---|---|---|
| NG1 | 报价→合同、合同→报价的转化 | 销售合同已否定三级转化（合同 §1.2） |
| NG2 | 按行部分转化（同一行拆成多张订单） | P1 不做；多次整单转化 ≠ 部分转化，后者需扩 doc_flow 池 |
| NG3 | Fusion 式多方案版本链、版本对比 | 由 Revise + 复制报价覆盖；OQ-1 关闭（不做） |
| NG4 | CPQ 配置求解、促销、返利、赠品 | 配置求解复用 `configuration_price_service` |
| NG5 | 提案 / PDF / 邮件输出模板 | 归输出中心，P4 |
| NG6 | 商机 / 销售漏斗建模 | 不建 CRM；P2 预留 `opportunity_id` / `source_inquiry_no`；OQ-10 已关闭 |
| NG7 | 行类别自动确定（物料类别组 + 行用途多维表） | 仍不做多维表；行类型改由 `items.item_type` 驱动（OQ-5 关闭） |
| NG8 | 报价审批阈值默认值 | 由 `approval_policy` 配置，种子只给“免审批” |

---

## 2. 术语对齐

| 术语 | 定义 | 不混淆项 |
|---|---|---|
| 报价单 | 对客户的**要约邀请**：给定条件与有效期内可转订单 | 不是合同（无法律约束），不是订单（不占库存） |
| 有效期 | `valid_from` ~ `valid_to`，期内价格与交期承诺有效 | 合同 `effective_*` 是法律生效 |
| 修订（revise） | 旧单关闭（`revised`）+ 新单复制 + `revised_from_id`，修订号继承 +1 | 不是“同单原地改版”，也不是多版本并存 |
| 修订号（`revision_no`） | 单据内容变更计数（平台乐观锁语义），Revise 时继承 | 不等于版本号 |
| 延期（renew） | 延长 `valid_to`，不复制单据、不改金额、不重置审批 | 不是 Revise |
| 转化（conversion） | 以报价为源**复制**生成订单，写转化记录并回链 | 不是 doc_flow 的“释放” |
| 复制控制 | 声明式描述“源→目标”复制哪些头/行字段、带哪些条件 | SAP `VTAA` |
| 控制参数 | 按组织 / 单据类型 / 行类型 / 物料组分化的行为开关或默认值 | 不是行类型，不进类型表 |
| 订单概率 | 报价行赢单可能性（0-100），用于销售预测 | SAP `VBAP-AWAHR`；P2 |

---

## 3. 对象模型

### 3.1 `sales_quotation`（报价头）

| 字段 | 类型 | 必填 | 默认 | 说明 | 复用来源 |
|---|---|---|---|---|---|
| `id` | integer | Y | 自增 | 主键 | 平台 |
| `quote_no` | string(30) | Y | 取号 | 业务键，生成后不可改 | sales_order `order_no` |
| `document_type_id` | integer | Y | — | 头类型（`scope_bo='sales_quotation'`, `level='header'`） | `document_type_aspect` |
| `quote_date` | date | Y | 今天 | 报价日期；取号日期段 / 汇率基准 | sales_order `order_date` |
| `valid_from` | date | N | 空 | 价格生效日；**空 = 等于 `quote_date`（读取时派生，不落重复值）**，仅当生效日 ≠ 报价日时才落值 | 新增（S/F/M） |
| `valid_to` | date | Y | `quote_date + 30`（服务补） | 报价失效日；过期判定唯一依据 | 新增（S/F/M） |
| `status` | string | Y | `draft` | `draft/submitted/accepted/rejected/expired/cancelled/revised` | 新增七态（§5.1） |
| `approval_status` | string | Y | `not_required` | `not_required/pending/approved/rejected`，只读缓存 | purchase_order |
| `customer_account_id` | integer | Y | — | 售达方 | sales_order |
| `contact_party_id` | integer | N | — | 联系人 | sales_order |
| `salesperson_id` | integer | N | — | 销售员 | sales_order |
| `territory_id` | integer | N | — | 销售区域 | sales_order |
| `org_id` | integer | Y | — | 业务组织 | sales_order |
| `sales_org_id` | integer | Y | — | 销售组织（`org_scope` 承载列） | sales_order |
| `division_code` | string | N | — | 产品组 / 事业部 | sales_order |
| `currency_id` | integer | Y | — | 币种 | sales_order |
| `exchange_rate` | decimal | Y | 1 | 汇率快照 | sales_order |
| `exchange_rate_type` | string | N | — | 汇率类型 | sales_order |
| `exchange_rate_date` | date | N | — | 汇率日期 | sales_order |
| `payment_term_id` | integer | N | — | 付款条件 | sales_order |
| `incoterm_code` | string | N | — | 贸易术语 | sales_order |
| `project_id` | integer | N | — | 整单归集项目 | sales_order |
| `customer_reference_no` | string(40) | N | — | 客户询价单号 | sales_order `customer_po_no` |
| `opportunity_id` | integer | N | — | P2：CRM 商机预留（暂不建 FK，空 = 无商机） | 新增（OQ-10） |
| `source_inquiry_no` | string(40) | N | — | P2：上游询价单号（SAP `VA11` 口径） | 新增（OQ-10） |
| `price_date` | date | N | `quote_date` | 取价基准日 | sales_order |
| `price_list_id` | integer | N | 规则解析 | 价目表 | sales_order |
| `pricing_procedure_id` | integer | N | 规则解析 | 定价过程 | sales_order |
| `pricing_status` | string | Y | `pending` | `pending/determined/manual/failed` | sales_order |
| `header_discount_percent` | decimal | N | 0 | 头折扣 | sales_order |
| `header_surcharge_percent` | decimal | N | 0 | 头附加 | sales_order |
| `net_amount` | decimal | Y | 0 | 未税金额（行汇总快照） | sales_order |
| `tax_amount` | decimal | Y | 0 | 税额（行汇总快照） | sales_order |
| `gross_amount` | decimal | Y | 0 | 价税合计（行汇总快照） | sales_order |
| `revision_no` | integer | Y | 1 | 内容修订号；Revise 继承 +1 | sales_order |
| `revised_from_id` | integer | N | — | 修订来源报价（Revise 时写） | 新增（D365） |
| `revised_at` | datetime | N | — | 修订时间 | 新增 |
| `description` | text | N | — | 备注 | sales_order |
| `created_at` / `updated_at` | datetime | Y | — | 审计时间 | 平台 |

> 转化订单不再在头上冗余 `converted_order_id`：统一由 `sales_quotation_conversions` 记录承载（§3.3），避免“多次转化”时字段只能存最后一次。

### 3.2 `sales_quotation_line`（报价行）

| 字段 | 类型 | 必填 | 默认 | 说明 | 复用来源 |
|---|---|---|---|---|---|
| `id` | integer | Y | 自增 | 主键 | 平台 |
| `quote_id` | integer | Y | — | 父报价 | 新增 |
| `line_no` | string(6) | Y | 服务生成 | 行号（同单唯一） | sales_order_line |
| `line_type_id` | integer | Y | 头类型 `default_type_id` | 行类型 | sales_order_line |
| `item_id` | integer | N | — | 物料；为空时 `description` 必填 | sales_order_line |
| `description` | string | N | — | 行描述 | sales_order_line |
| `qty` | decimal | Y | — | 数量（> 0） | sales_order_line |
| `uom_id` | integer | Y | — | 计量单位 | sales_order_line |
| `unit_price` | decimal | Y | 取价写回 | 单价（报价冻结价） | sales_order_line |
| `net_amount` | decimal | Y | 计算 | 未税金额 | sales_order_line |
| `tax_code_id` | integer | N | — | 税码 | sales_order_line |
| `tax_base_amount` | decimal | N | 计算 | 计税基数 | sales_order_line |
| `tax_rate_percent` | decimal | N | 计算 | 税率快照 | sales_order_line |
| `tax_amount` | decimal | Y | 计算 | 税额 | sales_order_line |
| `gross_amount` | decimal | Y | 计算 | 价税合计 | sales_order_line |
| `requested_date` | date | N | — | 客户要求交期 | sales_order_line |
| `plant_location_id` | integer | N | — | 发货地点 | sales_order_line |
| `service_start_date` | date | N | — | 服务开始 | sales_order_line |
| `service_end_date` | date | N | — | 服务结束 | sales_order_line |
| `configuration_id` | integer | N | — | 配置实例（只读追溯） | sales_order_line |
| `parent_line_id` | integer | N | — | 备选行 / 成套父行 | sales_order_line |
| `price_transfer_mode` | string | N | `carry` | 报价价向订单传递策略（`carry/recompute_amount/repricing`）；**不是**订单行的 `pricing_mode`（后者语义 = 配置展开的金额归属：`standalone/bundle_price/...`） | 新增（复用 `calc_result.price_mode` 枚举） |
| `price_source` | string | N | — | 取价来源（`rate_table` / `manual`，与订单行同枚举；空 = 未定价） | sales_order_line |
| `order_probability` | integer | N | — | 赢单概率 0-100（P2） | SAP `AWAHR` |
| `status` | string | Y | `open` | `open/closed/cancelled` | sales_order_line |
| `created_at` / `updated_at` | datetime | Y | — | 审计时间 | 平台 |

### 3.3 报价 → 订单：外键 + 转化记录

**权威源**：`sales_quotation_conversions`（一次转化一行，`price_mode` 快照）。`quote_id` / `quote_line_id` 是**同事务写入的派生回链列**，只服务于列表/详情查询；“是否已转化 / 转化几次 / 累计数量”一律读转化记录表，不读回链列。

| 对象 | 列 / 约束 | 说明 |
|---|---|---|
| `sales_quotation_conversions` | `id, quote_id, order_id, converted_at, converted_by, price_mode` | **转化事实（权威源）**；一单一行，同一报价可多行（配置开启时） |
| 唯一索引 | `uq_conversion_order ON (order_id)` | 一张订单只能来自一个报价 |
| 普通索引 | `idx_conversion_quote ON (quote_id)` | 反查报价的转化历史 |
| `sales_orders.quote_id` | integer, nullable | **派生回链**（冗余；由转化服务同事务写入，空 = 非转化单；`ON DELETE SET NULL`） |
| `sales_order_lines.quote_line_id` | integer, nullable | **派生回链**（行级追溯；累计数量的 JOIN 键） |
| 订单删除 | 转化记录 `order_id` 为 `NOT NULL` + `ON DELETE CASCADE` | 订单草稿被删 → 转化记录随之消失，报价恢复“未转化”，可按参数重新转化 |
| 累计数量 | `SUM(order_lines.qty) WHERE quote_line_id = ?`（排除已取消订单） | 可选上限 = 报价行数量 × 容差 |

> 与合同接线（`contract_id` / `contract_line_id`）完全对称；同一订单可同时有 `quote_id` 与 `contract_id`（报价来源 + 合同依据），互不排斥。

### 3.4 上下游关系模型

| 关系类型 | 承载 | 报价是否使用 | 说明 |
|---|---|---|---|
| 引用关系（FK） | schema `relations:` | 是 | 类型、客户、往来单位、地址、付款条件、币种、项目、销售员（与 sales_order 同构） |
| 单据链（复制转化） | `sales_quotation_conversions`（权威）+ `quote_id` / `quote_line_id`（派生回链） | 是 | 报价 → 订单，一对多（可配） |
| 数量流（doc_flow 边） | `doc_flow_edges`（`source_bo/source_item/target_bo/target_item/quantity/pool/rule_id/edge_kind`） | **否** | 边语义是“源行被消耗多少”，报价不消耗余量 |
| 逆向边 | `edge_kind ∈ normal/counter/red_ink/reversal` | 否 | 报价不产生逆向事实 |
| 与合同 | `sales_orders.contract_id` | 间接 | 转化出的订单可再挂合同，报价本身不直连合同 |

**上游**：当前无内部上游；P2 预留 `opportunity_id`（商机）与 `source_inquiry_no`（询价），不建 CRM（OQ-10）。

**下游**：订单 → 计划行 → 发货 / 开票（走既有 `doc_flow` 池：`sales_order_schedule` = `sales_delivery` + `billing`）。

**为何不注册 `doc_flow_edges`**：

1. 边模型必须给 `quantity` 与 `pool`，且同池规则共享上限校验；报价转订单不产生“已消耗数量”。
2. 边的幂等键是 7 元组（源单/行 + 目标单/行 + 规则）；多次整单转化会产生多组边，语义上等价于“复制”，用边表反而丢失“转化批次”信息。
3. 将来若做“按行部分转化”，正确做法是新增 `POOL_SALES_QUOTATION` 并把 `sales_quotation_line` 注册进 `POOLS_BY_SOURCE_BO`，而不是复用现有边。

### 3.5 三层骨架对照

| 层 | 报价 | 销售订单 | 销售合同 |
|---|---|---|---|
| 头 | `sales_quotation` | `sales_orders` | `sales_contracts` |
| 行 | `sales_quotation_line` | `sales_order_lines` | `sales_contract_lines` |
| 单元 | 无（P2 可加期次） | 无（服务期在行） | `sales_contract_schedule` |
| 下游 | 订单（复制转化） | 发货 / 开票（doc_flow 释放） | 订单（数量池释放） |

---

## 4. 类型 / 行类型 / 控制参数

### 4.1 平台类型模型（现状核实）

| 能力 | 现状 | 报价沿用方式 |
|---|---|---|
| 头类型 | `type_definitions`（`scope_bo` + `level='header'`），含 `document_category` / `document_role` / `direction` / `is_default` / `number_sequence_id` / `default_type_id` | 新增 `scope_bo='sales_quotation'` 两条头类型 |
| 行类型 | 同一张表的 `level='line'`；`line_category`（material/service/return/free_of_charge/text/freight/misc）+ `delivery_relevant` | 新增三条行类型 |
| 行类型默认 | 头类型 `default_type_id`（兜底）+ 手工切换 | 直接复用，不建确定表 |
| 行为开关 | `control_parameter_def/value`（维度：组织 / 单据类型 / 行类型 / 物料组 + `specificity_rank`；未命中回落 `default_value`） | 复用 + 新增 4~5 个 |
| 只读切片 | `line_type` 视图（`level='line'`） | 自动包含新行类型，无需改视图 |

**关键约束**（来自 [line_type.yaml](../../meta/schemas/line_type.yaml) 设计边界）：`pricing_relevant / billing_relevance / inventory_effect / cost_relevant` 等行为参数**不得**放进类型表，统一走控制参数。本 Spec 遵守。

### 4.2 单据骨架（`document:` 六件套）

```yaml
document:
  number_field: quote_no
  business_date_field: quote_date
  state_field: status
  posting_state: accepted        # 接受即“承诺价”，转单默认搬运；要求 §5.1 已声明 states
  document_type_field: document_type_id
  line_object: sales_quotation_line
  line_parent_field: quote_id
  line_sequence_field: line_no
  snapshot_fields:               # 只放真正的业务快照；quote_no/document_type_id 由 posting 派生锁覆盖，不重复列
    - customer_account_id
    - quote_date
    - valid_to
    - currency_id
    - exchange_rate
    - net_amount
    - tax_amount
    - gross_amount
```

> `snapshot_fields` 是“接受后不可再改”的唯一事实源之一；`accepted` 状态的其余字段策略见 §5.3。不要再写 `readonly: [all]`（状态矩阵校验会把它当字段 id 报错）。

### 4.3 头类型种子（零平台枚举改动）

**决策（A10）**：**不新增** `document_category`。沿用 `standard`，用 `document_role='quotation'` 表达“这是报价”的身份：

- `document_category` 是跨 BO 的全局 CHECK 枚举（`standard / rush / return / ... / cancellation`），扩一个值要同时改 `type_definition.yaml`、`generated_schema.sql` 的 CHECK、迁移重建、冻结映射 artifact 四个面，且与 `v280` 销售合同“不扩枚举”的既定口径冲突。
- `document_role` 是自由串，L1 身份 = `(document_category, document_role)`，`is_default` 唯一索引口径 = `(scope_bo, level, document_role)`，天然支持新增角色。
- `document_role` 的消费面只有两处：红冲类型映射（报价无红冲，`reversal_type_id` 留空）与行来源策略（`line_source_policy` 为空 = 不校验），两者都不受影响。

| scope_bo | level | code | name | document_category | document_role | direction | is_default | number_sequence | default_type_id |
|---|---|---|---|---|---|---|---|---|---|
| `sales_quotation` | `header` | `SQ_STD` | 标准报价 | `standard` | `quotation` | 1 | 1 | `SQ` | `SQL_STD` |
| `sales_quotation` | `header` | `SQ_SVC` | 服务报价 | `standard` | `quotation` | 1 | 0 | `SQ` | `SQL_SVC` |

> `is_default` 的唯一约束是 `(scope_bo, level, document_role)`，两条头类型同角色，只能一条默认。

### 4.4 行类型种子

| scope_bo | level | code | name | line_category | delivery_relevant | 说明 |
|---|---|---|---|---|---|---|
| `sales_quotation` | `line` | `SQL_STD` | 标准行 | `material` | 1 | 默认物料行 |
| `sales_quotation` | `line` | `SQL_SVC` | 服务行 | `service` | 0 | 不建交货计划 |
| `sales_quotation` | `line` | `SQL_TXT` | 文本行 | `text` | 0 | 不定价、不计量 |
| `sales_quotation` | `line` | `SQL_ALT` | 备选行（P2） | `material` | 1 | 配合 `parent_line_id` |

**行类型确定（v1）**：

1. 行上 `item_id` 非空 → 由物料主数据带出：`items.item_type='goods' → SQL_STD`、`'service' → SQL_SVC`（P0 静态常量映射）；
2. 无物料 / 文本行 → 头类型 `default_type_id` 兜底；
3. 用户可手工切换；
4. `qty_required` / `price_required` 由控制参数按 `line_type_id` 维度覆盖（文本行 false、免费行 false），**不写进类型表**。

**不做**：SAP 式“物料类别组 + 行用途 + 单据类型”多维确定表。OQ-5 关闭——物料主数据驱动 + 头类型兜底，与 NetSuite item type / Odoo product type / D365 product type 同构。

### 4.5 编号

| 项 | 值 |
|---|---|
| 序列 code | `SQ` |
| pattern | `SQ-{DATE:yyyymm}-{SEQ:5}` |
| date_field | `quote_date` |
| 挂接 | 两条头类型的 `number_sequence_id` 都指向 `SQ` |
| 规则 | 生成后不可改；允许跳号；取号失败不回退（与订单 R-PO-1 同源） |

### 4.6 组织范围与删除策略

```yaml
org_scope:
  mode: direct
  field: sales_org_id
  function: sales
  write_check: true

deletion_policy:
  mode: cascade                # 仅草稿可删（R-SQ-13），非草稿 restrict
  cascade_delete: [sales_quotation_lines]
```

### 4.7 控制参数（行为开关，不进类型表）

复用现有 `control_parameter_def` / `control_parameter_value`（解析器：`get_control_parameter_resolver().resolve_many`，一次装载、按 `specificity_rank` 升序首命中、未命中回落默认值）。

| code | value_type | 默认 | 维度 | 用途 | 状态 |
|---|---|---|---|---|---|
| `qty_required` | bool | true | 组织 / 单据类型 / 行类型 | 行数量必录（文本行 false） | 复用 |
| `price_required` | bool | true | 组织 / 单据类型 / 行类型 | 行单价必录（文本/免费行 false） | 复用 |
| `default_incoterm` | string | 空 | 组织 / 单据类型 | 贸易术语兜底 | 复用 |
| `quote_default_validity_days` | int | 30 | 组织 / 单据类型 | 新建报价默认有效期天数 | 新增 |
| `quote_allow_multiple_conversion` | bool | false | 组织 / 单据类型 | 是否允许多次转化 | 新增 |
| `quote_conversion_qty_tolerance` | decimal | 100 | 组织 / 单据类型 | 累计转化数量上限（%，100 = 不可超） | 新增 |
| `quote_min_margin_percent` | decimal | 空 | 组织 / 行类型 | 最低毛利（P2，未配不校验） | 新增（P2） |
| `quote_accept_requires_proof` | bool | false | 组织 / 单据类型 | 接受前必须存在 `customer_acceptance` 类别附件（P2；语义不是布尔开关，电子签也走附件） | 新增（P2） |

**门槛**：sales 域参数总数保持 ≤ 12（[control_parameter_def.yaml](../../meta/schemas/control_parameter_def.yaml) 明确门槛）；超出应建专用对象。

### 4.8 审批声明

```yaml
approval:
  table: sales_quotations
  amount_fields: [gross_amount, net_amount, total_amount, amount]
```

- 策略仍由 DB `approval_policy` 维护；种子只保证“未配置时免审批”。
- `approval_status` 只读缓存，事实源 = `tasks(type=approval)`。

---

### 4.9 Determination 规则清单

| 确定项 | 平台对象 | 报价侧要求 | 缺口 |
|---|---|---|---|
| 头类型 | `type_definitions.is_default`（`scope_bo+level+document_role`） | `SQ_STD` 标默认 | 无 |
| 行类型 | `default_type_id` + `items.item_type` 映射 | goods→`SQL_STD`、service→`SQL_SVC` | 无（静态映射） |
| 编号 | `type_definitions.number_sequence_id → number_sequence` | 种 `SQ`；同号方案另种 `SQ_REV` | 无 |
| 定价过程 | `pricing_determination`（组织 / 单据类型 / 币种 / 优先级 / 有效期） | **必须补报价兜底规则**（`order_type_id` 指向 `SQ_STD` / `SQ_SVC`） | **是：v299 种一条** |
| 取价顺序 | `rate_type / rate_record / lookup_sequence / calc_procedure` | 复用；客户维度走 `rate_record.key_schema` | 无 |
| 审批 | `approval_policy`（单据类型 + 金额阈值） | 默认免审批 + 阈值 | 种一条 |
| 有效期 | `control_parameter_def` | `quote_default_validity_days` | 无 |
| 多次转化 | `control_parameter_def` | `quote_allow_multiple_conversion` / 数量容差 | 无 |

> **不使用 `line_type_assignment`**：该表按 `document_type_id + item_group` 确定行类型，报价维度是 `items.item_type`（goods/service），`default_type_id` + 静态映射更直接。将来若要按物料组确定，直接启用该表并把报价头类型登记进去，不需要新对象。
>
> 定价兜底规则缺失会导致报价行取不到 `calc_procedure`，是上线前唯一的**阻塞性种子**。

## 5. 状态机与有效期

### 5.1 状态机（七态）

```
draft ──提交──> submitted ──接受──> accepted
  │               │  ├──拒绝──> rejected
  │               │  ├──撤回──> draft
  │               │  └──过期──> expired
  │               └──修订──> revised（旧单终态）
  └──取消─────────────────> cancelled
```

| 状态 | category | 说明 |
|---|---|---|
| `draft` | `initial` | 可编辑；可删除 |
| `submitted` | `normal` | 已发出（提交触发审批） |
| `accepted` | `normal` | 客户接受；只读；可转化；**不随 `valid_to` 过期**（接受即承诺价） |
| `rejected` | `terminal` | 客户拒绝（终态） |
| `expired` | `normal` | 仅由 `submitted` 过期而来（可 renew 复活，故非终态） |
| `revised` | `terminal` | 被新修订单取代（终态） |
| `cancelled` | `terminal` | 内部取消（终态） |

`category` 必须用平台状态词表 `initial / normal / terminal / system`（**不是**字段枚举的 `draft/success/danger/inactive`）。`posting_state: accepted` 要求顶层 `states:` 非空：

```yaml
states:
  - {code: draft,     label: 草稿,     category: initial,  seq: 10}
  - {code: submitted, label: 已提交,   category: normal,   seq: 20}
  - {code: accepted,  label: 已接受,   category: normal,   seq: 30}
  - {code: rejected,  label: 已拒绝,   category: terminal, seq: 40}
  - {code: expired,   label: 已过期,   category: normal,   seq: 50}
  - {code: revised,   label: 已修订,   category: terminal, seq: 60}
  - {code: cancelled, label: 已取消,   category: terminal, seq: 70}
```

> `status` 字段的 `enum_values` 必须与 `states:` 的 code 集合一致（平台不自动派生，靠 `test_schema_enum_consistency` 兜底）。

状态迁移（语义摘要；实现按 `sales_order` 的 `rules:` 结构落 YAML：`type: state_transition` / `state_field: status` / `from_states` / `to_state` / `triggers`）：

| 规则 id | 迁移 | 触发 | 守卫 |
|---|---|---|---|
| `submit_quotation` | draft → submitted | `before_update` | R-SQ-5 / R-SQ-7 |
| `accept_quotation` | submitted → accepted | `before_update` | R-SQ-7 / R-SQ-8 |
| `reject_quotation` | submitted → rejected | `before_update` | — |
| `withdraw_quotation` | submitted → draft | action | 审批未通过 |
| `expire_quotation` | submitted → expired | 系统 / 批量（仅 `submitted`） | `valid_to < today` |
| `cancel_quotation` | draft / submitted → cancelled | `before_update` | — |
| `revise_quotation` | draft / submitted / accepted → revised | action | R-SQ-14（未转化） |
| `renew_quotation` | submitted / accepted / expired → 原状态或 submitted | action | R-SQ-15 |

> `rules:` 只表达“谁能在什么状态下迁移”，**不承载权限**；动作可见性与角色由详情页 action 的 `permission` + `permission_sets` 控制（见 §15 UI）。
>
> `accepted` 不参与过期归档：`valid_to < today` 只提示“已超期”，转化仍允许（接受价已承诺）；判定依据是状态而非日期。
>
> `status` 的 `enum_values` 需带 `color`：草稿 default / 已提交 warning / 已接受 success / 已拒绝 danger / 已过期 warning / 已修订 info / 已取消 danger。

> 转化不是状态迁移：只写 `sales_quotation_conversions`，状态保持 `accepted`。

### 5.2 有效期（SAP `ANGDT/BNDDT` + Fusion `ExpirationDate` + NetSuite `Expires`）

| 规则 | 内容 |
|---|---|
| 创建 | `valid_from` 留空（读取时 = `quote_date`）；`valid_to` 缺省 = `quote_date + quote_default_validity_days`（默认 30，服务层补） |
| 校验 | `valid_to ≥ COALESCE(valid_from, quote_date)`（R-SQ-4） |
| 提交 | `valid_to ≥ today`（R-SQ-7） |
| 接受 / 转化 | 接受时校验 `valid_to ≥ today`；**转化不校验日期**（`accepted` 已承诺），仅按 R-SQ-10 校验次数/数量 |
| 过期流转 | **惰性判定只作用于 `submitted`**：读 / 写 / 转化发现 `submitted` 且 `valid_to < today` → `expired`；`accepted` 永不自动过期；P2 可选每日幂等任务同上口径（不参与业务判定，不碰 `accepted` / `revised`） |
| 延期（renew） | `submitted / accepted / expired` 可延期；`valid_to` 必须 > today；`expired → submitted`；不重置金额与审批（R-SQ-15） |
| 与合同区别 | 合同 `effective_*` 是法律生效；报价 `valid_*` 是报价承诺期 |

### 5.3 状态 × 字段策略

```yaml
state_field_policies:
  submitted:
    readonly: &quote_business_locked   # valid_to 故意不在列内：仅 renew 动作可写，其余路径由 R-SQ-15 守卫拦截
      - quote_no
      - document_type_id
      - customer_account_id
      - currency_id
      - exchange_rate
      - quote_date
      - valid_from
      - payment_term_id
      - sales_org_id
      - net_amount
      - tax_amount
      - gross_amount
  accepted:
    readonly: *quote_business_locked
  rejected:
    readonly: *quote_business_locked
  expired:
    readonly: *quote_business_locked
  revised:
    readonly: *quote_business_locked
  cancelled:
    readonly: *quote_business_locked
```

> 平台状态矩阵校验要求每个条目都是**真实字段 id**，`readonly: [all]` 会直接抛错。行级写保护不在此表达，由守卫 R-SQ-12 统一拒绝（`accepted` 起禁止增删改行）。

### 5.4 Revise 语义（替代版本链）

采用 D365 的修订模型：

```
旧单（draft/submitted/accepted） ──revise──> 旧单置 revised（只读）
                                              └── 复制生成新单 draft（revision_no +1，revised_from_id = 旧单）
```

| 规则 | 内容 |
|---|---|
| 复制范围 | 头字段 + 全部行（含价格快照与配置）；不复制 `status` / `approval_status` / 转化记录 / 取价回放 |
| 修订号 | `revision_no = 旧单.revision_no + 1`；`revised_from_id` **唯一**（一旧单至多一个新修订单，防分叉） |
| 旧单 | `status='revised'`，只读，不再可转化 / 延期 |
| 新单 | `draft`，重新走提交 + 审批；`valid_from/valid_to` 继承旧单，可改 |
| 定价 | 单价搬运为行快照；`calc_result` 不复制，新单首次取价/提交时重新落盘（回放唯一事实源） |
| 禁止 | 已转化（存在转化记录）的报价不可修订（R-SQ-14） |
| 对比能力 | 本期不做版本对比 UI；靠两单并排 + 审计 |

> 相比 Fusion 版本链，省掉“唯一生效版 / 版本列表 / 版本对比”三件套；相比“同单审计留痕”，又保证历史报价作为不可变单据可追溯。

---

## 6. 定价与金额（零新增引擎）

### 6.1 复用矩阵

| SAP 条件技术 | 平台实现 | 报价是否使用 |
|---|---|---|
| 价目表 / 条件表 | `rate_table` + `key_schema` | 是 |
| 条件类型 | `rate_type` | 是 |
| 条件记录 | `rate_record`（`hit_policy` / 阶梯 / 有效期 / 币种 / UoM） | 是 |
| 存取序列 | `lookup_sequence` | 是 |
| 定价过程 | `calc_procedure` + `calc_procedure_step` | 是 |
| 计算基 / 小计 | `calc_base` / `subtotal_key` | 是 |
| 排斥 / 加权 | 排斥组 / `weighted` | 是 |
| 过程确定 | `pricing_determination` | 是（新增一条兜底规则） |
| 结果回放 | `calc_result` + `calc_detail` | 是 |
| 单据链传价 | `calc_result.price_mode / qty_basis` | 转化时使用 |
| 成本 / 毛利 | `result_semantic=cost` | P2（权限控制） |

> OQ-4 关闭：**不新增**定价过程的客户维度。客户差异价由 `rate_record.key_schema`（客户 / 客户组）或客户默认价目表表达；过程确定保持现有维度，避免把主数据复杂度压进引擎。

### 6.2 取价时机

| 时点 | 行为 |
|---|---|
| 草稿保存行 | 可自动取价（`determined`）；失败可手工填价（`manual`） |
| 提交 | 强制 `determined` 或 `manual`，否则拒绝 |
| 接受 | 单价冻结（整单只读） |
| 转化 | 默认搬运冻结价；显式 `repricing` 才重取 |
| 修订（revise） | 搬运旧单价（行快照）；不搬运取价回放，新单按需重取并写新的 `calc_result` |

### 6.3 金额写回

- 行：`unit_price → net_amount → tax_amount → gross_amount`，金额服务回写。
- 头：`net/tax/gross` 恒等于行汇总（R-SQ-5），界面只读。
- 价税分离口径与销售订单一致。

### 6.4 定价过程确定

`pricing_determinations` 新增种子 `PD_SQ_DEFAULT`：

| 字段 | 值 |
|---|---|
| `sales_org_id` | NULL（兜底） |
| `order_type_id` | NULL |
| `effective_from` | `2000-01-01` |
| `rate_table_id` | NULL（按组织 + 币种选 approved） |
| `calc_procedure_id` / `lookup_sequence_id` | 与销售订单同一默认过程 / 序列 |
| `seq` | 900（低于订单规则） |

> 客户维度（SAP 客户定价过程）本期不做（OQ-4）。

---

## 7. 报价 → 订单：复制式转化

### 7.1 为什么不用 `doc_flow`

| 维度 | `doc_flow`（合同→订单） | 复制转化（报价→订单） |
|---|---|---|
| 语义 | 消耗数量池，支持分期 / 分批 | 整单复制，可重复 |
| 余量 | 必须维护（累计 ≤ 总量） | 无余量；仅可选“累计转化数量”上限 |
| 回链 | 订单行 `contract_line_id` | 转化记录（权威）+ 订单头 `quote_id` / 行 `quote_line_id`（派生） |
| 幂等 | 边 7 元组幂等 | 转化记录 `order_id` 唯一 |
| 复用 | 已有 14 池 | 新能力，与池并存 |

### 7.2 复制控制（声明式映射）

```python
QUOTE_TO_ORDER_HEADER_MAP = {
    'customer_account_id': 'customer_account_id',
    'contact_party_id': 'contact_party_id',
    'salesperson_id': 'salesperson_id',
    'territory_id': 'territory_id',
    'org_id': 'org_id',
    'sales_org_id': 'sales_org_id',
    'division_code': 'division_code',
    'currency_id': 'currency_id',
    'exchange_rate': 'exchange_rate',
    'exchange_rate_type': 'exchange_rate_type',
    'exchange_rate_date': 'exchange_rate_date',
    'payment_term_id': 'payment_term_id',
    'incoterm_code': 'incoterm_code',
    'project_id': 'project_id',
    'price_list_id': 'price_list_id',
    'pricing_procedure_id': 'pricing_procedure_id',
    'header_discount_percent': 'header_discount_percent',
    'header_surcharge_percent': 'header_surcharge_percent',
    'description': 'description',
    'quote_id': None,              # 目标头派生回链（权威源 = 转化记录；同事务写入）
}
QUOTE_TO_ORDER_LINE_MAP = {
    'line_no': 'line_no',
    'item_id': 'item_id',
    'description': 'description',
    'qty': 'qty',
    'uom_id': 'uom_id',
    'unit_price': 'unit_price',    # price_mode=carry 时直接搬运
    'tax_code_id': 'tax_code_id',
    'plant_location_id': 'plant_location_id',
    'requested_date': 'requested_date',
    'service_start_date': 'service_start_date',
    'service_end_date': 'service_end_date',
    'configuration_id': 'configuration_id',
    'quote_line_id': None,         # 目标行回链源报价行
}
```

**不复制**：`status`、`approval_status`、`revision_no`、`revised_*`、`pricing_status`、`price_transfer_mode`、`pricing_mode`（订单行语义 = 配置展开归属，由订单按行类型默认）、`created_at/updated_at`、行 `status`。

**行类型映射**（P1 落配置表，P0 内置常量；目标 code 以订单库 `type_definitions WHERE scope_bo='sales_order' AND level='line'` 实值为准）：

| 报价行类型 | 订单行类型 |
|---|---|
| `SQL_STD` | `SOL_STD` |
| `SQL_SVC` | `SOL_SVC` |
| `SQL_TXT` | `SOL_TXT` |
| `SQL_ALT` | `SOL_STD`（默认不带；需显式 include） |

### 7.3 接口、事务与多次转化

```python
def convert_to_order(quote_id: int, *, order_date: date | None = None,
                     price_mode: str | None = None) -> dict:
    """复制报价生成订单；返回 {order_id, order_no, conversion_id}。

    前置：status=accepted、未过期、通过转化次数/数量策略校验。
    事务：建订单头 → 建行 → 写转化记录（权威） → 同事务回写 quote_id / quote_line_id（派生） → 提交。
    失败：整单回滚，报价保持 accepted。
    """
```

| 场景 | 行为 |
|---|---|
| `quote_allow_multiple_conversion=false`（默认） | 已有转化记录则拒绝（提示已转订单号） |
| `quote_allow_multiple_conversion=true` | 允许再次转化；每行累计数量 ≤ 报价数量 × `quote_conversion_qty_tolerance`% |
| 重复提交同一请求 | 以 `order_id` 唯一索引兜底，不产生重复转化记录 |
| 并发 | 事务内复核转化次数与累计数量；冲突回滚 |

- 权限：`sales_quotation:update`（P1 再拆 `:convert`）。
- 入口：报价详情页「转订单」+ API action `convert`。
- 数量控制只做“上限校验”，不做行拆分；部分转化仍是 NG2。

### 7.4 价格传递

| `price_mode` | 行为 | 默认 |
|---|---|---|
| `carry` | 行 `unit_price` 原样搬运，金额按订单量重算 | 是 |
| `recompute_amount` | 单价搬运，按订单实际量重算金额 | 否 |
| `repricing` | 丢弃报价价，走订单定价引擎重取 | 否（需显式传参 / 权限） |

结果写入订单 `calc_result.price_mode` / `qty_basis`，便于回放。

### 7.5 边界

| 场景 | 处置 |
|---|---|
| 缺价行（`pricing_status != determined/manual`） | 转化前校验，拒绝并列出缺价行 |
| 订单类型必须是“订单类” | 校验类型语义，拒绝自转化 |
| 转化后报价被改 | `accepted` 只读；改价走 Revise（新单）或 renew（仅延期） |
| 订单草稿被删 | 转化记录 `order_id` 为 `NOT NULL` + `ON DELETE CASCADE`，随订单一起消失；订单头 `quote_id`（派生）`ON DELETE SET NULL`；报价恢复“未转化”，按参数可重新转化 |
| 已修订报价 | `revised` 不可转化（R-SQ-14） |

---

## 8. 守卫不变量（服务层）

| # | 不变量 | 承载 |
|---|---|---|
| R-SQ-1 | 创建时 `document_type_id` 必填且 `scope_bo='sales_quotation'` / `level='header'` | 守卫 |
| R-SQ-2 | `quote_no` 生成后不可改；取号失败不回退 | 平台取号 |
| R-SQ-3 | 离开 draft 后 `customer_account_id / currency_id / exchange_rate / document_type_id / quote_date / valid_from` 不可改 | 守卫 |
| R-SQ-4 | `valid_to ≥ COALESCE(valid_from, quote_date)`；缺省由服务补 | 守卫 |
| R-SQ-5 | 头金额三项恒等于行汇总 | 金额服务 |
| R-SQ-6 | 行 `qty > 0`（文本行按参数豁免）；`item_id` 空时 `description` 必填 | 守卫 + 参数 |
| R-SQ-7 | 提交 / 接受 / 转化时 `valid_to ≥ today`，否则先置 `expired` | 守卫 |
| R-SQ-8 | 接受前 `approval_status ∈ {not_required, approved}` | 守卫 |
| R-SQ-9 | 仅 `accepted` 可转化 | 转化服务 |
| R-SQ-10 | 转化次数与累计数量符合控制参数 | 转化服务 |
| R-SQ-11 | 一张订单最多来自一个报价（转化记录 `order_id` 唯一）；`quote_id` 是派生回链，不作为判定依据 | 唯一索引 + 守卫 |
| R-SQ-12 | `accepted/rejected/expired/revised/cancelled` 头字段只读 + 行禁止增删改 | 状态策略 + 守卫 |
| R-SQ-13 | 仅 `draft` 可删除；级联行 | deletion_policy |
| R-SQ-14 | 已转化（有转化记录）的报价不可修订；`revised` 不可转化 | 修订 / 转化服务 |
| R-SQ-15 | `renew` 仅改有效期；新 `valid_to > today`；不重置金额与审批 | 守卫 |
| R-SQ-16 | Revise 生成的新单必须 `revised_from_id` 指向旧单，且旧单行数 = 新单初始行数；`revised_from_id` 唯一（一旧单至多一个新修订单） | 修订服务 + 唯一索引 |
| R-SQ-17 | 撤回仅允许 `submitted` 且审批未通过（`approval_status ∈ {not_required, pending, rejected}`）；撤回回 `draft` 并作废审批实例 | 守卫 |

### 8.2 校验承载矩阵（配置 vs 代码）

| 承载方式 | 覆盖的 R-SQ | 说明 |
|---|---|---|
| 字段约束 / CHECK / 唯一索引 | 1、2、4、11 | 声明式，随 YAML 生成 |
| `rules:` 状态迁移 | 7、12、13 | 只表达迁移，不带权限 |
| `state_field_policies` | 3、12 | 只读字段枚举 |
| 控制参数 | 6、10、15 | `qty_required` / `price_required` / `quote_*` |
| `approval_policy` | 8 | 免审批判定 |
| `deletion_policy` + 守卫 | 13 | 非草稿禁删必须靠守卫 |
| 守卫 `sales_quotation_guard_service` | 3、4、6、7、8、12、14、15、16、17 | 跨字段 / 跨表 / 时序校验 |
| 转化 / 修订服务 | 5、9、10、14、16 | 金额汇总、状态前置、累计量、版本链 |

- 错误码统一前缀 `SQ_ERR_*`（如 `SQ_ERR_QTY_LE_ZERO`、`SQ_ERR_CONVERSION_LIMIT`），守卫与动作共用，前端按 code 定位行。
- 客户信用 / 超额阻塞转化时用平台 `rule_hold` 挂起（`object_type='sales_quotation'`、`rule_key='conversion_hold'`），不自建挂起表。
- 详情页 `rule_trace` 挂 `control_parameter / approval / pricing` 三个 scenario，解释“为什么免审批 / 为什么这个价”。

---

## 9. 权限 / 菜单 / 种子

| 项 | 值 |
|---|---|
| 权限码 | `sales_quotation:read` / `:create` / `:update` / `:delete` |
| 菜单 | 销售管理 → 报价单（`/sales-quotations`，仓库惯例复数路径） |
| 角色默认 | `admin` 全量；`editor` 读写（无 delete）；`viewer` 只读 |
| 类型种子 | 头 2 条 + 行 4 条（§4.3 / §4.4） |
| 编号种子 | `SQ`（§4.5） |
| 定价种子 | `PD_SQ_DEFAULT`（§6.4） |
| 控制参数种子 | 复用 3 条 + 新增 3 条 + 2 条 P2（§4.7） |
| 审批种子 | 默认免审批，阈值由业务配置 |
| 转化记录对象 | `sales_quotation_conversions` 声明为 BO（`aspects: [audit_aspect]`、无菜单、动作只读、`ui_view_config` 三态） |
| UI 视图 | 三个对象各配 `ui_view_config` 三态（list / form / detail），避免裸 ID 列与空编辑态 |
| 完整性声明 | `bo_completeness.py` 增加 `sales_quotation` / `sales_quotation_line`；`doc_flow_rules: []`（空集，不是 EXEMPTIONS 豁免） |

---

## 10. 迁移与兼容

| 版本 | 内容 | 回滚 |
|---|---|---|
| `v296__sales_quotation_tables.py` | 建 `sales_quotations` / `sales_quotation_lines` + 索引（**不改 `type_definitions` 枚举**，`document_category=standard` + `document_role=quotation`） | 空表可 drop |
| `v297__sales_quotation_conversion.py` | 建 `sales_quotation_conversions`（YAML 元对象 + `ui_view_config` 三态）；`sales_orders.quote_id`（派生回链，`SET NULL`）、`sales_order_lines.quote_line_id`；`order_id` 唯一索引 + `revised_from_id` 唯一索引 | 删索引 → 删表/列 |
| `v298__sales_quotation_seed.py` | 类型 / 编号 / 菜单 / 权限 / 定价规则 / 默认审批 | 按 code 删除 |
| `v299__sales_quotation_control_params.py` | 新增 3 个控制参数定义（P0/P1）+ 2 个 P2 定义（取值留空） | 按 code 删除 |

- **新库**：YAML → `python -m meta.tools.sync_schema --generate`，报价表自动进入基线；`test_schema_enum_consistency` 自动覆盖。
- **枚举面**：本方案不新增 `document_category`，因此 **无需**改 `type_definition.yaml` / `generated_schema.sql` CHECK / 冻结映射 artifact；`test_schema_single_source` 不受影响（`quotation` 只出现在 `document_role` 数据里）。
- **存量库**：逐版本演进，禁止跳版；`migration_runner` 记录版本。
- **零行为变更**：`quote_id` / `quote_line_id` 为空时，订单 / 合同路径行为不变。

---

## 11. 测试策略

| 层级 | 文件 | 覆盖 |
|---|---|---|
| L0 | `test_sales_quotation_guard.py` | R-SQ-1/3/4/6/7/8/12/13/15 |
| L0 | `test_sales_quotation_conversion.py` | 字段映射、行类型映射、`price_mode` 三档、缺价拒绝、一次 / 多次、数量上限、`order_id` 唯一 |
| L0 | `test_sales_quotation_revise.py` | Revise 复制范围、`revision_no +1`、旧单 `revised`、已转化禁修订、行数一致 |
| L1 | `test_sales_quotation_pricing.py` | 取价写回、`pricing_status` 汇总、提交前置 |
| L2 | `integration/test_sales_quotation_flow.py` | 临时库（YAML 基线 + `run_all_migrations`）→ 建报价 → 取价 → 提交 → 接受 → 转单 → 回链 → 二次转化（配置前后）→ Revise → 过期 renew |
| 契约 | `test_schema_enum_consistency.py` | 自动覆盖新表；`document_role='quotation'` 不在枚举内，无需扩 CHECK |
| 完整性 | `test_bo_completeness.py` | `sales_quotation` 种子要求 + `doc_flow_rules: []` 空集通过 |
| 回归 | `test_sales_order_*` / `test_sales_contract_*` | 空 `quote_id` 行为不变 |

测试入口统一 `python d:\filework\test.py --root d:\filework\w12w14-worktree --file <path>`；禁 pytest。

---

## 12. 分期计划与验收标准

### P0 报价单主体

交付：v296 / v298 / v299、两张 schema、类型与参数种子、状态机、审批、有效期、金额回写、守卫。

验收：
1. 新建报价自动取号（`SQ-YYYYMM-00001`），`quote_no` 不可改。
2. 保存行自动取价，`pricing_status` 汇总正确；手工价标 `manual`。
3. 提交前有效期校验生效；过期单提交被拒并落 `expired`。
4. 审批通过前不能接受。
5. 头金额三项恒等于行汇总。
6. 文本行按 `qty_required/price_required` 豁免。
7. 存量订单 / 合同回归全绿。
8. 行上有物料时按 `items.item_type` 自动带出行类型（`goods→SQL_STD`、`service→SQL_SVC`）；无物料回退头类型 `default_type_id`。

### P1 转化 + 修订 + 延期

交付：v297、转化服务、Revise 服务、renew 动作、`copy_quotation` 动作、`price_mode` 三档、多次转化配置。

验收：
1. `accepted` 报价可转订单，头行字段按映射复制；写转化记录（权威）并回写 `quote_id` / `quote_line_id`（派生）。
2. 默认配置下二次转化被拒；开启 `quote_allow_multiple_conversion` 后允许，且累计数量 ≤ 报价数量 × 容差。
3. 重复请求不产生重复转化记录（`order_id` 唯一）。
4. `repricing` 仅在显式传参时生效。
5. Revise：旧单 `revised`、新单 `revision_no+1`、行数一致、已转化单被拒。
6. renew：`expired → submitted`，金额与审批状态不变。
7. 复制报价：新号、行与价格完整复制；不复制转化记录、审批状态、`revised_from_id`。

### P2 销售过程增强

- 行级拒绝原因（`ABGRU`）、`order_probability`（`AWAHR`）、备选行 `SQL_ALT`、批量过期提醒、成本 / 毛利字段与权限、接受凭证附件（`customer_acceptance`，OQ-9）、商机 / 询价预留字段（OQ-10）。

### P3 多方案（已关闭）

- OQ-1 关闭：不再做“同根多方案 + 唯一生效版”；比价诉求由 P1 `copy_quotation` 覆盖，CPQ 式版本链不进入本期。

### P4 外部 CPQ / 提案输出

- `external_quote_no` / `external_system`、状态回写、PDF / 邮件模板、文档生成状态对象（参考 Salesforce `QuoteDocument`）。

---

## 13. 风险与开放问题

| # | 结论（决策） | 依据（头部产品） | 落地 |
|---|---|---|---|
| OQ-1 | **不做**多方案版本链；比价诉求由 P1 `copy_quotation` 覆盖 | 多版本是 CPQ 能力（Salesforce CPQ / Fusion 版本链）；SAP / D365 / NetSuite / Odoo / 金蝶均用“复制 + 修订” | NG3、§12 P1 |
| OQ-2 | **默认关**，按组织可开 | D365 / Salesforce / NetSuite / Fusion 的 Convert 会关闭或占用报价；SAP 靠 reference status 收口；金蝶可配不限次 | §4.7、R-SQ-10 |
| OQ-3 | **维持非目标**（不做报价→合同） | 七家均无 quote→contract；合同独立建或从订单起 | NG1 |
| OQ-4 | **不加**过程客户维度；客户差异价走 `rate_record.key_schema` + 客户默认价目表 | SAP KALKS 在客户主数据；Fusion / D365 / NetSuite / Odoo / Salesforce 均价目表 / 贸易协议按客户 | §6.1 备注 |
| OQ-5 | 行类型由 `items.item_type` 驱动（goods→SQL_STD、service→SQL_SVC）+ 头类型兜底 | NetSuite item type、Odoo product type、D365 product type、Fusion item category 均由物料主数据决定；SAP 的 item category determination 也是配置表 | §4.4、P0 验收 8 |
| OQ-6 | 保持 **P2**；不落成本列，读 `calc_result(result_semantic=cost)`，`field_policies` 按角色隐藏 | SAP VPRS 按权限显示；D365 field security；Salesforce CPQ FLS；NetSuite 权限 | §4.7 / P2 |
| OQ-7 | 惰性判定为正确性主路径；**P2 可选**每日幂等归档任务 | Fusion 有 Expire Quotes 定时进程；SAP / NetSuite / Odoo / D365 以惰性校验 + 报表为主 | §5.2 |
| OQ-8 | **新号 + `revision_no` + `revised_from_id`**；要同号用独立类型 + 独立序列（`SQ_REV`） | D365 / NetSuite Revise 是新单 + 修订号；SAP / 金蝶同单变更 | §5.4、§4.5 |
| OQ-9 | **P2**；语义 = 必须存在 `customer_acceptance` 类别附件（非布尔开关） | Fusion / Salesforce 用 e-sign；Odoo 在线签名；SAP / D365 用附件 | §4.7 |
| OQ-10 | **不建 CRM**；P2 预留 `opportunity_id` + `source_inquiry_no` | Fusion / D365 / Salesforce / NetSuite / Odoo / 金蝶均有商机或询价上游 | §3.1、NG6 |

风险：
- **双真源**：报价不得回写价目表 / 条件记录。
- **转化后改单**：`accepted` 只读 + Revise/new 单，避免订单与报价不一致。
- **审批策略缺失**：未配置即免审批，种子需显式说明。

---

## 14. 附录 A：头部产品对标

### A.1 报价对象形态

| 产品 | 定位 | 修订 / 版本 | 有效期 | 转化 | 审批 |
|---|---|---|---|---|---|
| Oracle Fusion | 订单同构资源（`salesOrders`） | 有版本链（`ActiveVersionFlag`） | `ExpirationDate` | Convert to Order | 有 |
| SAP SD | 单据框架 `VBTYP=B`（`QT`） | 无版本，参考链 + 变更日志 | `ANGDT/BNDDT` | 复制控制 `VTAA` | 灵活工作流 |
| Dynamics 365 | 独立 `Quote` + `QuoteProduct` | **Revise（旧单关闭 + 新单 + 修订号）** | `effectivefrom/to` | Create Order（复制产品 / 价目表 / 币种） | 有 |
| Salesforce | 独立 `Quote` + `QuoteLineItem` | 标准版无；CPQ 有 | `ExpirationDate` | Create Order | 审批流程 |
| NetSuite | `Estimate` | 无（复制） | `Expires`（默认天数可配） | Convert to Order | 工作流 |
| Odoo | `sale.order` 的 `draft/sent` 状态 | 无 | `validity_date` | Confirm 原地变订单 | 折扣审批 |
| 金蝶云星空 | 独立「销售报价单」 | 无 | 生效 / 失效日期 | 下推销售订单（有效期内不限次，可配数量控制） | 审批流 |

### A.2 平台定价资产对照

| SAP | 平台 |
|---|---|
| 条件表 / 价目表 | `rate_table` + `key_schema` |
| 条件类型 | `rate_type` |
| 条件记录 | `rate_record` |
| 存取序列 | `lookup_sequence` |
| 定价过程 | `calc_procedure` + `calc_procedure_step` |
| 计算基 / 小计 | `calc_base` / `subtotal_key` |
| 排斥 / 加权 | 排斥组 / `weighted` |
| 结果回放 | `calc_result` + `calc_detail` |
| 单据链传价 | `calc_result.price_mode` / `qty_basis` |

### A.3 平台类型 / 参数资产对照

| SAP | 平台 |
|---|---|
| 单据类型 `AUART` | `type_definitions`（`scope_bo` + `level='header'`） |
| 行类别 / 行类型 | `type_definitions`（`level='line'`）+ `line_type` 只读视图 |
| 行类别确定 | 头类型 `default_type_id` 兜底 + 手工（不做多维确定） |
| 配置表（TVARV 等） | `control_parameter_def/value`（组织 / 单据类型 / 行类型 / 物料组） |
| 单据流 `VBFA` | `doc_flow_edges`（报价不注册） |
| 参考单据 `VGBEL/VGPOS` | 转化记录 `sales_quotation_conversions`（权威）+ `quote_id` / `quote_line_id`（派生回链） |

---

## 15. UI 方案

全部走 `ui_view_config` 三态 + `detail.actions`（支持 `input_fields` / `visible_when` / `confirm_message`），不硬编码前端。

### 15.1 列表页

| 项 | 配置 |
|---|---|
| 菜单 | 销售 > 报价单（转化记录不进菜单，详情内嵌） |
| 列 | 报价号、客户、报价日期、有效期至、状态、金额、币种、销售员、转化标记、修订标记 |
| 筛选 | 状态（多选）、客户、日期区间、即将过期（7/30 天）、已转化 / 未转化 |
| 搜索 | 报价号、客户询价号 |
| 排序 | `quote_date desc`；状态 chip 用 §5.1 的 color |
| 行操作 | 查看、复制；编辑 / 删除仅 `draft` |

### 15.2 表单页

| 分区 | 字段 |
|---|---|
| 基本信息 | 单据类型、报价号（只读）、报价日期、销售员、销售组织 |
| 客户 | 客户、联系人（快照）、客户询价号 |
| 有效期 | `valid_from`（可空）、`valid_to`、付款条件、贸易条款 |
| 金额 | 币种、汇率、净额 / 税额 / 总额（只读汇总）、价格日期 |
| 行网格 | 行号、物料、描述、数量、单位、单价、折扣、税码、净额、行类型、取价来源、服务期 |
| 备注 | 内部备注、客户备注 |

### 15.3 详情页动作

| 状态 | 动作 | 输入（`input_fields`） | 权限 |
|---|---|---|---|
| draft | 提交 / 复制 / 删除 | — | editor |
| submitted | 接受 / 拒绝 / 撤回 / 复制 | 拒绝原因（必填） | manager |
| accepted | 转订单 / 修订 / 延期 / 复制 | 转订单：`price_mode`、目标订单类型、订单日期、是否含备选行；修订：原因；延期：新 `valid_to` | manager |
| expired | 延期 / 修订 / 复制 | 同上 | manager |
| rejected / revised / cancelled | 复制 | — | editor |

> 转订单按钮的 `visible_when` 需同时满足：`status='accepted'`、未达转化上限、数量未超容差；不满足时按钮置灰，并通过 `confirm_message` 展示 `SQ_ERR_*` 原因。

### 15.4 详情分区

| 分区 | 来源 |
|---|---|
| 转化记录 | `sales_quotation_conversions`（订单号、数量、金额、转化人、时间） |
| 审批历史 | 审批实例 |
| 规则推导 | `rule_trace`：control_parameter / approval / pricing |
| 金额回溯 | `amount_trace` |
| 变更历史 | 审计 |
| 关联 | 客户、订单（含合同） |

### 15.5 权限与异常态

- viewer：金额只读、无动作；editor：可编辑与复制，不可接受 / 转化；manager：接受、转化、修订、延期；admin 全量。
- 成本 / 毛利（OQ-6，P2）：`field_policies` 对非 manager 隐藏。
- 异常提示：缺数量 / 单价行内红框；`expired` 顶部横幅（可延期）；`accepted` 超期提示“已超期，仍可转化”；不可转化原因展示 `SQ_ERR_*` 文案。

## 16. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-11-17 | v1.0 | 首版：综合 Oracle Fusion / SAP 对标与平台现状，明确独立对象、复制式转化、有效期 |
| 2026-11-17 | v1.1 | 采纳 R1–R3：转化记录表 + 可配多次 + 数量容差；Revise 修订语义（替代版本链）；`renew` 延期出口。补充类型模型（`document_category=quotation`、`default_type_id`）、行类型种子、控制参数清单、上下游关系与 `doc_flow` 边界。新增 5 家头部产品对标 |
| 2026-11-17 | v1.2 | 元数据驱动/单一事实审视整改：① `document_category` 不扩枚举，改用 `standard` + `document_role=quotation`（对齐 v280）；② 转化记录为权威源，`quote_id`/`quote_line_id` 降为派生回链并定义级联语义；③ 报价行 `pricing_mode` → `price_transfer_mode`（避开订单行同名字段），删除 `price_trace`（回放唯一源 = `calc_result/calc_detail`）；④ `valid_from` 改派生、`revised_from_id` 唯一、`states:` 补齐且 category 用平台词表；⑤ `readonly: [all]` 改显式字段；⑥ `snapshot_fields` 去重补全；⑦ 转化记录声明为 BO + `ui_view_config` 三态 + `doc_flow_rules: []` |
| 2026-11-17 | v1.3 | OQ 全部收口（对照七家头部产品）：OQ-1 不做多方案版本，改 P1 `copy_quotation`；OQ-2 默认关；OQ-3 维持非目标；OQ-4 定价过程不加客户维度（走 `rate_record.key_schema`）；OQ-5 行类型改由 `items.item_type` 驱动 + 头类型兜底；OQ-6 P2 不落成本列；OQ-7 惰性 + P2 可选归档任务；OQ-8 新号 + 修订链（同号走独立序列）；OQ-9 改为附件类别语义；OQ-10 P2 预留商机/询价字段 |
| 2026-11-17 | v1.4 | 状态/校验/确定项/UI 细化：① 补 `withdraw_quotation`；`accepted` 永不自动过期（转化不校验日期），过期只作用于 `submitted`；`status` 枚举补 color，状态规则不承载权限；② 新增 §8.2 校验承载矩阵（配置 vs 守卫）、`SQ_ERR_*` 错误码、`rule_hold` 与 `rule_trace` 用法；③ 新增 §4.9 Determination 清单，明确 `pricing_determination` 报价兜底规则为阻塞性种子、`line_type_assignment` 为将来扩展点；④ 新增 §15 UI 方案（列表/表单/详情动作与输入/分区/权限/异常态）；原 §15 变更记录顺延为 §16 |
