# 供应商寄售（Supplier Consignment）方案增量

> 版本：v0.2 · 2026-11-20 · 状态：**待实施（§12 有 3 项待拍板）**
> 关联研究：[供应商寄售研究](research-supplier-consignment-2026-11-20.md) · [客户寄售研究](research-customer-consignment-2026-11-20.md)
> 关联现状：`stock_segment_service` / `receipt_service` / `vendor_invoice_match_service` / `doc_flow_schema` / `pricing_service`
> 口径决策：D1 双层粒度、D2 结算与建议合一、D3 支持直接消耗、D4 消耗时点协议价
> 执行规则：不改无关文件、不新增路由、不新增 `is_consignment` 头字段、测试走 `python d:\filework\test.py`
> v0.2 变更：按 SSOT / 元数据驱动重审——删除 `consignment_indicator`、`owner_party_id`（收货行）、`period_key`、`settled` 状态、`invoice_id`、`consignment_price` 表；寄售身份改用已有 `document_category='consignment'`；取价复用 `rate_table/rate_record`；新增 §13 任务拆解、§14 审视。

---

## 0. 实现契约摘要（实现期只读这一节）

**四条口径（已确认）**

| 编号 | 口径 | 决策 |
|---|---|---|
| D1 | 消耗粒度 | 消耗确认按**事件**，结算按**期间**（供应商级频率，默认月结） |
| D2 | 结算单与消耗建议 | **合一**为一个 `consignment_settlement`，对外兼作 advice |
| D3 | 直接消耗 | 支持 `owned / scrap`（阶段 1）；`work_order / cost_center` 待目标 handler 就绪（§12.7） |
| D4 | 价格来源 | **协议价，消耗时点快照**；无协议回退 PO 价并标记来源 |

**对象**

- 复用：`items`、`purchase_order(_line)`、`receipt(_line)`、`inventory_transactions`、`inventory_balances`、`vendor_invoice_line`、`type_definitions`（`document_category`）、`rate_table / rate_record / key_schema`、`doc_flow_edges`、`control_parameter_*`；
- 新增：`consignment_consumption(_line)`、`consignment_settlement(_line)`；
- 新增字段：**仅** `vendor_invoice_line.consignment_settlement_line_id`；
- 新增元数据行：PO 头类型 `PO_CONSIGN`（`document_category='consignment'`）、编号序列、移动类型 `CONSIGN_CONSUME`、参数 5 条、池登记 1 条、取价 `rate_type` / `key_schema` 各 1 条。

**三条不变式**

1. 寄售身份**只**来自单据类型元数据（PO 头 `document_category='consignment'`），`items.consignment_enabled` 只做白名单；
2. 所有权只允许三类转移：`consume`、`return_to_vendor`、`transfer_to_owned`；其余事务跨 owner 一律拒绝；
3. 应付只锚定结算行，寄售收货行**永不**进入 AP 匹配池。

**接线点**

- 身份解析：新 `consignment_service.resolve_po_consignment()`，由 `receipt_service` 调用（替换物料开关判定）；
- 库存执行：`target=owned` 复用 `stock_segment_service.consume_consignment()`；`target=scrap` 单边 `CONSIGN_CONSUME`；
- 结算锚点：`vendor_invoice_match_service` 新增 `consignment_based`；`doc_flow_schema.POOLS_BY_SOURCE_BO` 登记 `consignment_settlement_line → POOL_AP_MATCH`；
- 动作：`bo_action_registry` 注册 8 个动作（消耗 3 + 结算 5），不新增路由；
- 守卫：新建 `meta/core/interceptors/consignment_guard_interceptor.py`，`app_builder.py` 与 `server.py` 各挂一次；
- 状态机：新对象 YAML 写 `rules: state_transition`，由 `state_machine_guard` 自动校验，服务内不写 if 判断。

**验收**

- T1–T24 全绿；迁移连跑两次终态一致；`sync_schema --check` 0 差异；Ruff `E9,F821,F401` 通过。

---

## 1. 范围与现状

### 1.1 范围

- 供应商把货放在我方工厂/仓库，所有权归供应商，我方**消耗时**才转移所有权并产生负债；
- 覆盖：寄售收货、消耗（转自有/报废）、期间结算、退供应商、应付匹配；
- 不含：客户寄售（`customer_owned`）、VMI 补货策略、供应商门户前端。

### 1.2 现状与差距

| 级别 | 现状 | 差距 |
|---|---|---|
| P0 | [receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L2127-L2131) 仅凭「物料开关 + 供应商」判定寄售 | 同一物料的普通采购收货会被误记为寄售；寄售 PO 未开物料开关则进自有 |
| P0 | 无消耗业务对象 | `consume_consignment` 仅测试调用（[test_mto_consignment_flow.py](file:///d:/filework/excel-to-diagram/meta/tests/test_mto_consignment_flow.py#L154-L190)），无价格、无来源行、无结算锚点 |
| P0 | [vendor_invoice_match_service.py](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L135-L138) 只有 `po_based / gr_based / shipment_based` | 无 `consignment_based`，寄售收货可能被 `gr_based` 误用 |
| P1 | [shipment_service.py](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L484-L523) 读取 `header.owner_party_id` | `deliveries` 表无该列（[generated_schema.sql](file:///d:/filework/excel-to-diagram/meta/schemas/generated_schema.sql#L1103-L1163)），分支不可达，且无守卫阻止销售出库取寄售段 |
| P1 | 无退货携带 owner | 采购退货可能退错段或失败 |
| P1 | 寄售 + 项目任务/销售订单行硬报错 | 项目采购/领用与寄售无法共存（见 §12.1） |

---

## 2. 口径决策与依据

### D1 消耗粒度：事件 + 期间

| 产品 | 事实粒度 | 结算粒度 |
|---|---|---|
| SAP | 每笔物料凭证（201 K / 261 K / 411 K / 551 K） | MRKO 用户选期间，按供应商合并 |
| Oracle | 每笔库存事务（显式/隐式消耗） | Consumption Advice 按 Daily/Weekly/Monthly 汇总 |

**决策**：`consignment_consumption_line` 按事件一行；`consignment_settlement` 按供应商 + 期间汇总；频率走控制参数，默认月结。

### D2 结算单与消耗建议：合一

| 产品 | 对外开票依据 |
|---|---|
| SAP | MRKO 结算单（发票等价凭证），无独立 advice |
| Oracle | Consumption Advice 既是消耗证据，也是发票匹配依据，一对一 |

**决策**：只建一个 `consignment_settlement`；`issued` 后对供应商可见并作为发票唯一锚点；供应商确认用 `supplier_confirmed_at` 表达，不建第二张单据。

### D3 直接消耗：支持

| 产品 | 直接消耗 |
|---|---|
| SAP | 201 K 成本中心/内部订单、261 K 生产订单、551 K 报废 |
| Oracle | 隐式消耗覆盖 WIP 投料、销售出库、子库存/组织间调拨 |

**决策**：`consumption_line.target_type` 用**目标 handler 注册表**（`CONSUME_TARGET_HANDLERS`）；阶段 1 只注册 `owned / scrap`（平台已有段转移与单边出库能力），`work_order / cost_center` 在对应投料事务类型 / 成本中心对象就绪后按 handler 增量开放，不改表结构。

### D4 价格：消耗时点协议价

| 产品 | 取价规则 |
|---|---|
| SAP | 寄售信息记录（类别 K），取**物料凭证日期**对应价，不是结算日价、不是 PO 价 |
| Oracle | 寄售协议/BPA 价，取**消耗日期**生效价；支持 Retroactive Price Update |

**决策**：复用平台价目体系（`rate_table` + `rate_record` + `key_schema`），价源顺序由参数 `inventory.consignment_price_source` 决定（默认 `rate_record,po`）；消耗时快照，结算不重新取价；追溯调价默认关闭。

---

## 3. 对象模型

### 3.1 复用对象与字段增量

| 对象 | 增量 | 说明 |
|---|---|---|
| `type_definitions` | 新增行 `PO_CONSIGN`（`scope_bo=purchase_order`, `level=header`, `document_category='consignment'`） | **寄售身份唯一来源**；枚举值 `consignment` 已存在（[document_type.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/document_type.yaml#L129-L135)） |
| `purchase_orders` | 无结构变更 | 身份由 `document_type_id` 派生；需新编号序列 `PO_CNS-{DATE:yyyymm}-{SEQ:6}` |
| `purchase_order_lines` | 无结构变更 | 阶段 1 要求寄售 PO 只含物料行；不新增行级布尔 |
| `receipt` / `receipt_lines` | 无结构变更 | 寄售身份由 `receipt.order_id → purchase_orders.document_type_id` 派生；owner 取 `receipt.supplier_party_id`，不落行级快照 |
| `inventory_transactions` | 新增移动类型行 `CONSIGN_CONSUME`（`out`，category=`issue`） | 只用于 `target=scrap`；`target=owned` 复用 `SEG_TRANSFER_OUT/IN` |
| `inventory_balances` | 无结构变更 | 余额仍是事务投影，10 列唯一键 |
| `vendor_invoice_line` | `consignment_settlement_line_id` | 寄售发票唯一锚点；与 `receipt_line_id` 互斥（守卫 + 唯一索引） |
| `items` | 无结构变更 | `consignment_enabled` 降级为白名单校验 |
| `rate_table` / `rate_record` / `key_schema` / `rate_type` | 各新增 1 条种子 | 供应商寄售价目：key_schema=`(supplier_party_id, item_id, org_id)`；不自建价格表 |
| `control_parameter_defs` | 新增 5 条 | 见 §3.3 |

### 3.2 新增对象

#### `consignment_consumption`

| 字段（头） | 类型 | 说明 |
|---|---|---|
| `consumption_no` | string | `CNS-{DATE:yyyymm}-{SEQ:6}` |
| `org_id` / `supplier_party_id` | int | 组织 + 供应商（**唯一 owner 来源**） |
| `consumption_date` | datetime | 消耗日期，取价与期间归属基准 |
| `status` | enum | `draft / confirmed / reversed`（`settled` 由结算行派生，不落状态） |
| `source_doc_type` / `source_doc_id` | string/int | 通用来源三元组，沿用 `receipt` 口径 |
| `idempotency_key` | string | 唯一索引，替代 `(source_event_key, source_line_id)` 隐式约定 |
| `remark` | text | — |

| 字段（行） | 类型 | 说明 |
|---|---|---|
| `item_id` / `uom_id` / `qty` | — | 业务事件数量（正数）；确认时必须与库存事务量相等 |
| `lot_no` / `serial_no` / `location_id` | — | 库存定位 |
| `target_type` | string | `owned / scrap`（阶段 1；枚举由代码常量约束） |
| `target_ref_id` | int | 目标引用；`scrap` 为空，`owned` 为空 |
| `unit_price` / `price_source` / `price_ref_id` / `amount` | decimal/string/int | 消耗时点快照（`price_ref_id` = `rate_record.id`） |
| `transaction_out_id` / `transaction_in_id` | int | 库存执行结果（0 = 无） |

> 不设行级 `status`、`owner_party_id`、`period_key`、`purchase_order_line_id`。

#### `consignment_settlement`

| 字段（头） | 类型 | 说明 |
|---|---|---|
| `settlement_no` | string | `CSL-{DATE:yyyymm}-{SEQ:6}` |
| `org_id` / `supplier_party_id` / `currency_id` | int | 结算范围 |
| `period_start` / `period_end` | date | 期间（唯一期间事实，不存 `period_key`） |
| `frequency` | string | 生成时快照（来源：控制参数） |
| `total_qty` / `total_amount` | decimal | **issue 时冻结**；draft 期由行实时汇总 |
| `status` | enum | `draft / issued / closed / reversed`（`invoiced` 由匹配量派生，不落状态） |
| `issued_at` / `supplier_confirmed_at` | datetime | 对供应商可见 / 确认 |

| 字段（行） | 类型 | 说明 |
|---|---|---|
| `settlement_id` / `line_no` | int | — |
| `consumption_line_id` | int | **1:1 唯一**；不复制数量/单价/金额 |

> 不设 `invoice_id`（发票关系走 `doc_flow_edges`，支持分次开票）。

### 3.3 控制参数（`control_parameter_defs`，点号命名与现有 `inventory.*` 一致）

| code | 类型 | 默认 | 用途 |
|---|---|---|---|
| `inventory.consignment_identity_mode` | string | `legacy` | `legacy` = 物料开关旧判定；`document_type` = 按 PO 类型 |
| `inventory.consignment_settlement_frequency` | string | `monthly` | `daily / weekly / monthly` |
| `inventory.consignment_price_source` | string | `rate_record,po` | 取价顺序 |
| `inventory.consignment_repricing_enabled` | bool | `0` | 追溯调价总开关 |
| `inventory.consignment_negative_allowed` | bool | `0` | 是否允许寄售段负库存（默认沿用库存守卫） |

> 数量/价格容差复用现有发票容差参数（与 `vi_price_tolerance` 同前缀），不新造 `vi_qty_tolerance_consignment` 之外的命名；新增项按现有前缀落库。

### 3.4 关系

```mermaid
flowchart LR
    TD[type_definitions<br/>document_category=consignment] --> PO[purchase_orders<br/>document_type_id]
    PO --> POL[purchase_order_line]
    POL --> RL[receipt_line]
    RL --> TX[inventory_transactions<br/>supplier_consignment + owner]
    TX --> BAL[inventory_balances]
    TX -->|target=owned| CC[consignment_consumption_line]
    TX -->|target=scrap| CC
    CC --> CH[consignment_consumption<br/>事件级]
    CH --> SL[consignment_settlement_line<br/>1:1]
    SL --> SH[consignment_settlement<br/>期间级]
    SL -->|doc_flow_edges| VI[vendor_invoice_line<br/>consignment_settlement_line_id]
    RR[rate_record<br/>供应商寄售价] -.消耗时取价.-> CC
```

---

## 4. 状态机（YAML 声明，服务不硬编码）

### 4.1 消耗确认（`consignment_consumption.yaml`）

```
draft --confirm--> confirmed --reverse--> reversed
```

| 边 | `from_states` | `to_state` | `action_ref` |
|---|---|---|---|
| 确认 | `[draft]` | `confirmed` | `consignment_consumption.confirm` |
| 红字 | `[confirmed]` | `reversed` | `consignment_consumption.reverse` |

- `draft → confirmed`：唯一允许写库存的转换；事务内完成「库存分录 + 行金额快照 + 幂等键」；
- `confirmed → reversed`：仅未被结算行引用；生成反向库存分录，不改原行；
- 已结算的红字：先红字结算，再红字消耗（服务返回 `CONSIGN_SETTLED_LOCKED`，不做静默调整）。

### 4.2 结算单（`consignment_settlement.yaml`）

```
draft --issue--> issued --close--> closed
  |                 |
  +--reverse--------+--> reversed
```

| 边 | `from_states` | `to_state` | `action_ref` |
|---|---|---|---|
| 发布 | `[draft]` | `issued` | `consignment_settlement.issue` |
| 关闭 | `[issued]` | `closed` | `consignment_settlement.close` |
| 红字 | `[draft, issued]` | `reversed` | `consignment_settlement.reverse` |

- 同一 `(from, to)` 只声明一条边，避免 `state_machine_guard._evaluate` 首条命中歧义；
- `close` 前置：匹配量 ≥ `total_qty` 或人工强制关闭（需权限）；
- `STATE_MACHINE_GUARD_MODE=shadow` 先跑一周再 `enforce`。

---

## 5. 动作与注册

| action_id | 对象 | 前置条件 | 幂等 |
|---|---|---|---|
| `consignment_consumption.create` | consumption | 物料白名单、供应商非空、qty>0、来源单有效 | `idempotency_key` |
| `consignment_consumption.confirm` | consumption | `status=draft`、寄售段可用量足够、价格可解析 | 重复调用返回既有结果 |
| `consignment_consumption.reverse` | consumption | `status=confirmed` 且无结算行引用 | 反向 `idempotency_key` |
| `consignment_settlement.generate` | settlement | 供应商 + 期间；存在 `confirmed` 未结算行 | `(supplier, period_start, period_end)` 唯一 |
| `consignment_settlement.issue` | settlement | `status=draft` 且行数>0 | 重复 issue 返回既有 |
| `consignment_settlement.reverse` | settlement | `status in (draft, issued)` 且匹配量为 0 | 红字单唯一 |
| `consignment_settlement.close` | settlement | `status=issued` 且匹配量 ≥ 总量（或强制） | 写关闭时间 |
| `consignment_settlement.confirm_supplier` | settlement | `status=issued` | 写确认时间 |

全部走 `bo_action_registry.register()`（`permission_required` 用单段式 `{bo}:{action}`），**不新增路由**、不改 `server.py` 业务逻辑。

---

## 6. 流程

### 6.1 寄售收货

1. PO 头 `document_type_id` 指向 `document_category='consignment'`（且 `items.consignment_enabled=1`）；
2. 收货过账：`owner_party_id = receipt.supplier_party_id`，段 = `supplier_consignment`；
3. 库存分录进寄售段；**不生成应付、不进入 AP 匹配池**；
4. `inventory.consignment_identity_mode=legacy` 时保留旧判定，切换后新单走新逻辑。

### 6.2 消耗

| target_type | 库存动作 | 业务结果 |
|---|---|---|
| `owned` | `SEG_TRANSFER_OUT` + `SEG_TRANSFER_IN`（`consume_consignment`） | 自有库存增加 |
| `scrap` | 单边 `CONSIGN_CONSUME` | 视为消耗，按 D4 取价并计提负债 |

所有目标共用同一 `consignment_consumption` 事实、同一价格快照、同一幂等键；目标扩展 = 注册 handler，不改 if/elif。

### 6.3 结算

1. `generate`：按供应商 + 期间收集 `confirmed` 且无结算行的消耗行，生成 1:1 结算行（只写引用）；
2. `issue`：汇总行数量/金额冻结到表头，发布给供应商；
3. 供应商开票（或 Pay on Use 代建票）→ 发票匹配 `consignment_based`；
4. 匹配产生 `doc_flow_edges`（source=`consignment_settlement_line`），UI 按匹配比例显示「已开票」，不写 `invoice_id`。

### 6.4 退货三分支

| 分支 | 条件 | 处理 |
|---|---|---|
| A 未消耗 | 只有寄售收货 | 反向收货/退供应商，从寄售段出库，**无财务** |
| B 已消耗未结算 | 消耗行 `confirmed`，无结算行 | 先红字消耗（恢复寄售段），再退货 |
| C 已结算/已开票 | 存在匹配边 | 红字结算 + 红字发票，再退货；禁止静默调整 |

### 6.5 转自有 / 报废

- 转自有：`target=owned`，成对段转移，进入自有库存；
- 报废：`target=scrap`，单边出库并按 D4 取价，形成对供应商负债（是否付款见 §12.2）。

---

## 7. 守卫与不变式

| 守卫 | 位置 | 规则 | 错误码 |
|---|---|---|---|
| 寄售类型守卫 | PO 头/行保存 | `document_category='consignment'` 的头只允许物料行；非寄售头禁止寄售专用行类型 | `CONSIGN_TYPE_INVALID` |
| 寄售白名单守卫 | PO 行 / 收货过账 | 寄售标识要求 `items.consignment_enabled=1` + 供应商非空 | `CONSIGN_ITEM_NOT_ENABLED` |
| 寄售库存守卫 | 库存过账前 | `supplier_consignment` 段只允许：寄售收货、`SEG_TRANSFER_OUT/IN`、`CONSIGN_CONSUME`、退货、盘点调整；禁止 SO 预留/销售出库 | `CONSIGN_SEGMENT_FORBIDDEN` |
| Owner 一致性守卫 | 消耗/退货 | 消耗头 `supplier_party_id` 必须等于来源收货/寄售余额 owner | `CONSIGN_OWNER_MISMATCH` |
| 结算锚点守卫 | 发票行保存/匹配 | 寄售发票必须锚定结算行；锚定收货行直接拒绝 | `CONSIGN_ANCHOR_INVALID` |
| 期间守卫 | 结算 issue | 期间已关账/已结算 → 拒绝；不允许跨供应商合并 | `CONSIGN_PERIOD_CLOSED` |
| 负库存守卫 | 库存过账 | 复用现有负库存校验 | `INV_NEGATIVE_STOCK` |

**三条不变式**（同 §0）：

1. 寄售身份只来自单据类型元数据；
2. 所有权只允许 `consume / return_to_vendor / transfer_to_owned`；
3. 应付只锚定结算行，寄售收货不入 AP 池。

---

## 8. 应付匹配

- `_resolve_match_mode` 白名单增加 `consignment_based`（模式来源仍由 `doc_flow_schema` / 规则决定，不写死在发票头）；
- `_open_qty`：`consumption_line.qty − consumed_qty('consignment_settlement_line', id, POOL_AP_MATCH)`；
- `_match_line`：校验供应商、物料、UOM、单价（容差参数）、数量（寄售容差参数，默认 0）；
- 红字/调整/反查：复用现有 `reverse` 链路，池键为结算行；
- `doc_flow_schema.POOLS_BY_SOURCE_BO` 增加 `"consignment_settlement_line": (POOL_AP_MATCH,)`（`ALL_POOLS` 不变，复用已有池）；
- 规则种子 `consignment_settlement_line_to_vendor_invoice_line`。

---

## 9. 接线点（现有代码）

| 文件 | 位置 | 改动 |
|---|---|---|
| [receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L2127-L2131) | 收货过账 | 改为调用 `consignment_service.resolve_receipt_consignment()`；物料开关降级为白名单 |
| [stock_segment_service.py](file:///d:/filework/excel-to-diagram/meta/services/stock_segment_service.py#L593-L603) | `consume_consignment` | 保留为 `target=owned` 执行器，由消耗确认事务调用 |
| [stock_segment_service.py](file:///d:/filework/excel-to-diagram/meta/services/stock_segment_service.py#L403-L520) | `transfer_segment` | 不新增移动类型；仅确保 `reason` 由常量传入 |
| [shipment_service.py](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L484-L523) | 段解析 | 删除不可达 `owner_party_id` 分支；加守卫：寄售段禁止销售出库 |
| [vendor_invoice_match_service.py](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L135-L138) | `_resolve_match_mode` | 增加 `consignment_based` |
| [doc_flow_schema.py](file:///d:/filework/excel-to-diagram/meta/core/doc_flow_schema.py#L76-L90) | `POOLS_BY_SOURCE_BO` | 登记 `consignment_settlement_line` |
| `meta/services/bo_action_registrations.py` | 注册 | 8 个动作（§5） |
| `meta/core/interceptors/consignment_guard_interceptor.py` | 新建 | 类型/锚点/段三类守卫 |
| `app_builder.py` / `server.py` | 拦截器挂载 | 新守卫两处登记 |

---

## 10. 迁移与兼容

迁移 `v322__consignment_core.py`（当前最大为 `v321`，已核实）：

1. 变更表结构：
   - 新建 `consignment_consumptions` / `consignment_consumption_lines` / `consignment_settlements` / `consignment_settlement_lines`；
   - `vendor_invoice_lines` 加 `consignment_settlement_line_id` + 唯一索引（非空唯一）；
   - 索引：`(supplier_party_id, consumption_date)`、`(source_doc_type, source_doc_id)`、唯一 `idempotency_key`、唯一 `consumption_line_id`、`(supplier_party_id, period_start, period_end)`。
2. 元数据种子：
   - 头类型 `PO_CONSIGN` + 编号序列 `PO_CNS-{DATE:yyyymm}-{SEQ:6}`；
   - 编号序列 `CNS` / `CSL`；
   - 移动类型 `CONSIGN_CONSUME`（out/issue，`SEG_TRANSFER_*` 已在 `v205` 存在）；
   - 参数 5 条（§3.3）；
   - `rate_type`（寄售协议价）+ `key_schema`（supplier/item/org）+ `rate_table` 各 1 条；
   - `doc_flow_rule` 1 条 + `POOLS_BY_SOURCE_BO` 代码登记；
   - 权限 `consignment_consumption:*` / `consignment_settlement:*`。
3. 兼容：
   - **不回填历史数据**；`inventory.consignment_identity_mode=legacy` 默认保持旧判定；
   - 切换前跑差异报表（现有 `supplier_consignment` 余额 vs 寄售类型 PO 行）；
   - 迁移必须幂等（连跑两次终态一致），并重新生成 `generated_schema.sql`。

---

## 11. 测试矩阵

| # | 场景 | 期望 |
|---|---|---|
| T1 | 寄售类型 PO 收货 | 入 `supplier_consignment`，owner=供应商，无应付 |
| T2 | 普通采购 PO 收货（同物料） | 入 `owned`（P0 回归） |
| T3 | 寄售 PO 但物料未开白名单 | `CONSIGN_ITEM_NOT_ENABLED` |
| T4 | 消耗 target=owned | 成对分录，寄售减、自有增 |
| T5 | 消耗 target=scrap | 单边 `CONSIGN_CONSUME`，金额按协议价 |
| T6 | 未注册 target_type | 明确拒绝（handler 缺失） |
| T7 | 超量消耗 | `INV_NEGATIVE_STOCK` |
| T8 | 重复 confirm | 幂等，不重复扣减 |
| T9 | 未结算红字消耗 | 余额恢复，可再次消耗 |
| T10 | 已结算红字消耗 | `CONSIGN_SETTLED_LOCKED` |
| T11 | 期间结算生成 | 只收 confirmed 无结算行；头合计=行合计 |
| T12 | 重复生成同期间 | 幂等，返回既有结算单 |
| T13 | issue 后修改行 | 拒绝 |
| T14 | `consignment_based` 匹配 | 余量=消耗量−已匹配；超量/超价按容差 |
| T15 | 发票锚定收货行 | `CONSIGN_ANCHOR_INVALID` |
| T16 | 销售出库取寄售段 | `CONSIGN_SEGMENT_FORBIDDEN` |
| T17 | 未消耗退货 | 无财务，寄售余额恢复 |
| T18 | 已消耗未结算退货 | 红字消耗后可用量正确 |
| T19 | 已结算退货 | 必须红字结算 + 红字发票 |
| T20 | 消耗后价格变更 | 已结算金额不变；新消耗用新价 |
| T21 | 跨供应商结算 | `CONSIGN_OWNER_MISMATCH` |
| T22 | 期间已关账再结算 | `CONSIGN_PERIOD_CLOSED` |
| T23 | `state_transition` 非法边 | `STATE_MACHINE_VIOLATION` |
| T24 | 文档模式关闭（legacy） | 旧判定不变，新对象不参与 |

契约测试：迁移幂等（连跑两次）、`sync_schema --check`、Ruff `E9,F821,F401`。

---

## 12. 开放项（需拍板）

1. **寄售 + 项目任务**：当前 [validate_segment](file:///d:/filework/excel-to-diagram/meta/services/stock_segment_service.py#L224-L302) 禁止 owner 与 project_task 共存。建议允许「owner + project_task」、继续禁止「owner + sales_order_line」；需评估对段唯一键与报表的影响。
2. **报废是否计提负债**：SAP 551 K 视同消耗；若业务判定报废不付款，需要 `scrap_no_charge` 口径。
3. **供应商确认**：是否强制 `issued → supplier_confirmed` 才允许开票；默认不阻断。
4. **追溯调价**：Oracle 支持 Retroactive Price Update；本期默认关闭，开启时只生成 delta 行。
5. **寄售库存的计划口径**：是否作为供给参与 MRP、是否与自有 ATP 隔离展示。
6. **客户寄售**：本期不做；`customer_owned` 保持拒绝。
7. **阶段 1 目标范围（已采纳）**：仅 `owned / scrap`；`work_order / cost_center` 缺投料事务类型与成本中心对象，延后到 handler 注册，避免先造空壳字段。

---

## 13. 实施任务拆解（按依赖顺序，文件级）

> 每项完成后跑对应单文件测试；`P0-*` 全部完成后再跑一次 `--failed` 串行确认。

### P0-1 寄售身份与收货（阻断项）

| 编号 | 文件 | 改动 | 依赖 | 验证 |
|---|---|---|---|---|
| S1 | `meta/services/consignment_service.py`（新） | `resolve_po_consignment(order_id=None, document_type_id=None) -> {is_consignment, supplier_party_id, document_category}`；`resolve_receipt_consignment(receipt_row) -> bool`；读 `type_definitions.document_category`，带进程内缓存 | — | 单测直接注入 SQLite |
| M1 | `meta/migrations/v322__consignment_core.py`（新） | 建 4 张表 + `vendor_invoice_lines` 加列 + 索引；种子 `PO_CONSIGN` / 编号 / `CONSIGN_CONSUME` / 参数 / 池规则 / 权限 | — | 连跑两次终态一致 |
| S2 | `meta/services/receipt_service.py` L2127-L2131 | 判定改为 `resolve_receipt_consignment()`；`legacy` 模式保留旧分支；白名单校验 | S1, M1 | T1/T2/T3/T24 |
| Y1 | `meta/schemas/consignment_consumption.yaml` / `consignment_settlement.yaml`（新） | 字段 + 动作 + `rules: state_transition`（§4） | M1 | `sync_schema --check` |

### P0-2 消耗确认

| 编号 | 文件 | 改动 | 依赖 | 验证 |
|---|---|---|---|---|
| S3 | `meta/services/consignment_consumption_service.py`（新） | `create / confirm / reverse`；`CONSUME_TARGET_HANDLERS = {'owned': ..., 'scrap': ...}`；confirm 内按 handler 过账、写行快照、校验 `qty == 事务量` | S1, M1, Y1 | T4–T10, T20 |
| S4 | `meta/services/inventory_guard_service.py` + 过账服务 | `supplier_consignment` 段放行 `CONSIGN_CONSUME`；单边 out 校验 | S3 | T5/T16 |
| S5 | `meta/services/bo_action_registrations.py` | 注册 `consignment_consumption.*`（3 个） | S3 | 动作可调用 |
| T2 | `meta/tests/test_consignment_consumption.py`（新） | T4–T10, T20 | S3, S4 | `test.py --single` |

### P0-3 结算与应付

| 编号 | 文件 | 改动 | 依赖 | 验证 |
|---|---|---|---|---|
| S6 | `meta/services/consignment_settlement_service.py`（新） | `generate / issue / reverse / close / confirm_supplier`；issue 时冻结表头合计；频率读控制参数 | S3, Y1 | T11–T13, T22 |
| S7 | `meta/services/vendor_invoice_match_service.py` L135-L138 | `_resolve_match_mode` + `_open_qty` + `_match_line` 增加 `consignment_based` | S6 | T14/T21 |
| S8 | `meta/core/doc_flow_schema.py` L76-L90 | `POOLS_BY_SOURCE_BO['consignment_settlement_line'] = (POOL_AP_MATCH,)` | S6 | 池登记校验通过 |
| T3 | `meta/tests/test_consignment_settlement_match.py`（新） | T11–T14, T21, T22 | S6, S7, S8 | `test.py --single` |

### P1 守卫、退货、死分支清理

| 编号 | 文件 | 改动 | 依赖 | 验证 |
|---|---|---|---|---|
| S9 | `meta/core/interceptors/consignment_guard_interceptor.py`（新） | 类型守卫 / 锚点守卫 / owner 一致性 | S2, S6 | T3/T15/T17–T19 |
| S10 | `app_builder.py` / `server.py` | 挂载拦截器（两处各一次） | S9 | 启动无异常 + 拦截生效 |
| S11 | `meta/services/shipment_service.py` L484-L523 | 删除不可达 `owner_party_id` 分支；加寄售段禁出库守卫 | — | T16 |
| T4 | `meta/tests/test_consignment_guards.py`（新） | T3, T15–T19, T23 | S9–S11 | `test.py --single` |

### P2（本期可不做）

| 编号 | 内容 | 现状（2026-11-20） |
|---|---|---|
| S12 | 追溯调价 delta 行 | 参数 `inventory.consignment_repricing_enabled` 已种默认 `0`；服务不含调价逻辑，消耗价确认即快照 ⇒ 关闭态即现行行为 |
| S13 | 供应商门户 / advice 导出 | **advice 导出已做（2026-11-21）**：`GET /api/v1/consignment-settlements/<id>/advice` 输出单 sheet xlsx（`issued/closed` 可导，draft 拒绝）；供应商门户仍随一期做 |
| S14 | `work_order / cost_center` 目标 handler | `CONSUME_TARGET_HANDLERS` 仅 `owned / scrap`，其余目标返回 `CONSIGN_TARGET_UNSUPPORTED` |

> 三项已确认顺延到 P2，不阻塞 P0/P1 验收；P2 开工前无需改动现有代码。

### 收尾验证（一次性）

```
python d:\filework\test.py --single meta/tests/test_consignment_receipt_identity.py
python d:\filework\test.py --single meta/tests/test_consignment_consumption.py
python d:\filework\test.py --single meta/tests/test_consignment_settlement_match.py
python d:\filework\test.py --single meta/tests/test_consignment_guards.py
python d:\filework\test.py --failed
python scripts/service_manager.py doctor
```

另需：`sync_schema --check` 0 差异、迁移连跑两次、Ruff `E9,F821,F401`、`generated_schema.sql` 重新生成。

---

## 14. 单一事实 / 元数据模型驱动审视

### 14.1 事实归属表（每个事实只有一个写入点）

| 事实 | 唯一归属 | 其它位置的角色 |
|---|---|---|
| 寄售身份 | `type_definitions.document_category`（PO 头类型） | PO 行 / 收货行只读派生，不落字段 |
| 供应商（owner） | `purchase_orders.supplier_party_id` / `receipt.supplier_party_id` | 库存事务 `owner_party_id` 为投影；消耗头引用，不复制到行 |
| 数量（业务事件） | `consignment_consumption_lines.qty` | 库存事务量由确认时派生写入并校验相等 |
| 库存余额 | `inventory_balances`（事务投影） | 任何服务不得直接改余额 |
| 消耗价格 | `consignment_consumption_lines.unit_price`（快照） | 结算不重新取价；价目表只读 |
| 结算归属 | `consignment_settlement_lines.consumption_line_id`（1:1） | 结算行不复制数量/单价/金额 |
| 期间 | `consignment_settlements.period_start/period_end` | 消耗表不存 `period_key` |
| 开票进度 | `doc_flow_edges`（匹配量） | 结算头不存 `invoice_id`，无 `invoiced` 状态 |
| 消耗是否已结算 | 结算行存在性 | 消耗表无 `settled` 状态 |
| 退货/报废财务 | 库存事务 + 结算红字 | 不新增第三方状态 |

### 14.2 已识别重复事实与修正

| # | 重复事实（v0.1） | 问题 | 修正（v0.2） |
|---|---|---|---|
| 1 | PO 行 + 收货行 `consignment_indicator` | 与 `document_category='consignment'` 重复，且是新增内部布尔 | 删除；身份派生自单据类型 |
| 2 | 收货行 `owner_party_id` 快照 | 与 `receipt.supplier_party_id` 重复 | 删除；过账时取头字段 |
| 3 | `consumption_line.owner_party_id` | 与消耗头 `supplier_party_id` 重复 | 删除；行级不存 owner |
| 4 | `consumption.period_key` | 由 `consumption_date` 可派生 | 删除；结算按日期区间查询 |
| 5 | `consumption.status='settled'` | 与结算行关系重复 | 删除；派生 |
| 6 | `settlement_line` 复制 qty/price/amount | 与消耗行重复 | 只存 `consumption_line_id`；头合计 issue 时冻结 |
| 7 | `settlement.invoice_id` 单值 | 与 `doc_flow_edges` 重复，且不支持分次开票 | 删除；发票关系走 `doc_flow_edges` |
| 8 | `settlement.status='invoiced'` | 与匹配量派生重复 | 删除；UI 按匹配比例显示 |
| 9 | `consumption_line.source_receipt_line_id` + `purchase_order_line_id` | 双来源引用，且 PO 行可由收货行反查 | 合并为 `(source_doc_type, source_doc_id)` + 行 `source_line_id` |
| 10 | `consignment_price` 独立价格表 | 与 `rate_table/rate_record/key_schema` 重复 | 删除；用价目体系 + 供应商 key_schema |
| 11 | `target_ref_type` + `target_type` | 语义重复 | 只保留 `target_type` + `target_ref_id` |
| 12 | 表头 `total_qty/total_amount` | 与行合计重复 | 保留为 **issue 时冻结快照**，draft 期实时汇总（明确派生规则） |

### 14.3 硬编码清单与替代

| 位置 | 硬编码 | 替代（元数据/参数/注册表） |
|---|---|---|
| `receipt_service` 寄售判定 | `consignment_enabled` + `supplier_id` | `document_category` + `inventory.consignment_identity_mode` 灰度 |
| 消耗目标 | `if target == 'owned' / 'work_order' / ...` | `CONSUME_TARGET_HANDLERS` 注册表 |
| 结算频率 | `monthly` 字面量 | `inventory.consignment_settlement_frequency` |
| 取价顺序 | 代码内固定「先协议价后 PO」 | `inventory.consignment_price_source` |
| 状态迁移 | 服务内 `if old == 'draft' and new == 'confirmed'` | YAML `rules: state_transition`（`state_machine_guard`） |
| 发票匹配模式 | 服务内白名单 | 保留白名单常量，但模式选择走 `doc_flow_schema` 规则 |
| 结转池 | 字面量 `'ap_match'` | `POOL_AP_MATCH` 常量 + `POOLS_BY_SOURCE_BO` |
| 错误码 | 散落字符串 | 模块级常量集中（沿用 `InventoryError` 口径） |

### 14.4 阶段边界（避免过度设计）

- **阶段 1**：身份（document_category）+ 收货 + 消耗（owned/scrap）+ 结算 + `consignment_based` + 守卫；
- **不进入阶段 1**：行级 `procurement_mode`、`work_order/cost_center` 目标、追溯调价、供应商门户、寄售参与 ATP/MRP；
- 每个"未进入"项都已在 §12 留出扩展位（参数 / handler / 状态边），不需要改表结构即可增量开放。

---

## 15. Fusion 对齐细化：对象 / 关系 / 流程 / 逻辑

> 对照口径：Oracle Fusion Cloud SCM — Consigned Inventory（供应商寄售）、Consumption Advice、Pay on Use / Self-Billing、Transfer to Owned、Consigned Return、Physical Inventory、Consignment Aging。只对齐**事实与流程骨架**，不照搬其对象数量。

### 15.1 对象对照

| Fusion 对象 / 概念 | 平台落点 | 状态 | 说明 |
|---|---|---|---|
| Consignment agreement（含价格、币种、频率、Pay on Use） | `rate_table` + `rate_record`（价）+ `control_parameter`（频率/代建票） | 部分 | 不新建协议表；频率按供应商维度取值 |
| Consigned purchase order | `purchase_orders` + 头类型 `PO_CONSIGN` | 已有载体 | 身份由 `document_category` 派生 |
| Receipt（ownership 不转移） | `receipt(_line)` + `inventory_transactions` | 已有载体 | 段=`supplier_consignment`，owner=收货头供应商 |
| On-hand by owner | `inventory_balances`（10 列唯一键含 owner） | 已有 | 余额仍是事务投影 |
| Consumption transaction | `consignment_consumption(_line)` | **新增** | 业务事件事实；库存侧由事务投影 |
| Consumption advice | `consignment_settlement(_line)` | **新增** | D2 合一；`issued` 即对外可见 |
| Advice line → invoice line | `vendor_invoice_line.consignment_settlement_line_id` + `doc_flow_edges` | 部分 | 支持分次开票 |
| Consigned return | 采购退货 / 反向收货（携带 owner） | 部分 | 需补守卫，见 §15.3 P7 |
| Transfer to owned | `consumption_line.target_type='owned'` | 新增 | 成对段转移 + 价格快照 |
| Physical inventory（寄售段） | `inventory_count(_line)` | 已有载体 | 需补 owner 维度守卫 |
| Consignment aging / reconciliation | 余额 + 消耗未结算视图 | 缺失 | 阶段 2 报表，不建表 |

### 15.2 对象关系（基数）

| 关系 | 基数 | 约束 |
|---|---|---|
| `type_definitions(PO_CONSIGN)` → `purchase_orders` | 1 : n | 仅 `document_category='consignment'` 的头允许寄售行 |
| `purchase_orders` → `purchase_order_lines` | 1 : n | 阶段 1 只允许物料行 |
| `purchase_order_lines` → `receipt_lines` | 1 : n | 部分收货 |
| `receipt_lines` → `inventory_transactions` | 1 : n | 每次过账一组（含红字） |
| `receipt_lines` → `consignment_consumption_lines` | 1 : n | 经 `(source_doc_type, source_doc_id, source_line_id)` 弱引用，不建强外键 |
| `consignment_consumptions` → `consignment_consumption_lines` | 1 : n | 头存供应商/日期，行不重复 |
| `consignment_consumption_lines` → `consignment_settlement_lines` | 1 : 0..1 | 唯一索引；未结算 = 无行 |
| `consignment_settlements` → `consignment_settlement_lines` | 1 : n | 同供应商 + 同期间 |
| `consignment_settlement_lines` → `vendor_invoice_lines` | 1 : n | 分次开票，累计量受 `qty` 约束 |
| `rate_records`（key_schema=supplier/item/org） → 消耗行 | 1 : n（只读） | 消耗时快照，结算不再取价 |

### 15.3 流程（逐条：触发 → 动作 → 副作用 → 失败）

| # | 流程 | 触发 | 动作 | 副作用 | 关键失败 |
|---|---|---|---|---|---|
| P1 | 协议与价目 | 人工维护 | 写 `rate_record`（有效期/优先级/币种）、设供应商频率 | 无库存、无财务 | 同 `(supplier,item,org,valid_from)` 重复；币种与 PO 不一致 |
| P2 | 寄售 PO | 采购下单 | 选 `PO_CONSIGN` 头类型 + 物料行 | 无库存、无财务 | 物料未开白名单；混入非物料行 |
| P3 | 寄售收货 | `receipt.post` | 解析 `order_id → document_type`；owner=收货头供应商；写寄售段事务 | 寄售余额增加；**无 AP、无凭证** | 身份解析失败；owner 与 PO 供应商不一致；负库存 |
| P4 | 消耗确认 | 人工/来源单 | create(draft) → confirm：取价 → 锁段可用量 → target handler 过账 → 写事务 id/金额 | 寄售余额减少；`owned` 增加自有；`scrap` 无入库；产生负债事实 | 无可用量；无价且禁用回退；target handler 未注册 |
| P5 | 期间结算 | 人工/定时 | generate → issue：按供应商 + 日期区间收 `confirmed` 且无结算行；issue 冻结头合计 | 结算单对供应商可见；消耗行变为「已结算」 | 期间已关账；跨供应商；重复生成 |
| P6 | 发票与匹配 | 供应商开票/代建票 | 发票行锚结算行 → `consignment_based` 匹配 | `doc_flow_edges` 累计匹配量；应付确认 | 锚定收货行；超量/超价超容差；币种不符 |
| P7 | 退货三分支 | 退货申请 | A 未消耗：反向收货；B 已消耗未结算：红字消耗；C 已结算：红字结算 + 红字发票 | 对应余额/负债回滚 | 跳过红字直接退；已开票仍改结算 |
| P8 | 盘点调整 | `inventory_count` 过账 | 仅寄售段内按 owner 调整 | 余额修正，不产生 AP | 未带 owner；差异被误计入自有 |
| P9 | 月末对账 | 月末 | 寄售余额账龄 + 未结算消耗 + 未匹配结算 | 只读报表 | 无（阶段 2） |

### 15.4 逻辑规则（实现必须遵守）

| 编号 | 规则 | 校验点 |
|---|---|---|
| L1 | 所有权守恒：任一 `(item, location, lot, owner, segment)` 余额不得为负（参数可放行） | 过账层 |
| L2 | 段互斥：`owner` 与 `project_task / sales_order_line` 不共存 | `validate_segment`（§12.1 若放开需改唯一键） |
| L3 | 取价：`rate_record` 满足 `valid_from ≤ consumption_date ≤ valid_to`、`status='active'`、币种一致，按 `priority` 降序取第一条；无命中回退最近有效 PO 价并标记 `price_source='po_fallback'` | 消耗 confirm |
| L4 | 期间归属取 `consumption_date`，不取过账时间；关账后滞后期二选一（拒绝 / 顺延并标 `late`）——待 §15.5 G4 拍板 | 结算 generate |
| L5 | 幂等键 = `source_doc_type:source_doc_id:source_line_id:target_type`，重复调用返回既有结果 | create/confirm |
| L6 | 红字只追加反向事务与反向单据，**不修改**原记录；已结算消耗必须先红字结算 | reverse |
| L7 | 可开票量 = 消耗行 `qty` − `consumed_qty('consignment_settlement_line', id, POOL_AP_MATCH)`；价格按消耗快照比对，容差走参数 | 发票匹配 |
| L8 | 一张结算单单币种；多币种消耗按币种拆单 | 结算 generate |
| L9 | confirm 后 `consumption_line.qty` 必须等于 `|transaction_out.qty|`，不一致即失败 | 消耗 confirm |
| L10 | 结算行不存价格/金额，只能读消耗行快照；issue 后结算不可增删行 | 结算 issue |

### 15.5 与 Fusion 的差距（需决策或排期）

| 编号 | 差距 | 影响 | 建议 |
|---|---|---|---|
| G1 | 缺独立「寄售协议」对象（Fusion 协议同时承载价格、币种、频率、Pay on Use） | 频率/代建票只能按控制参数配置，无法按协议差异化 | 阶段 1 用控制参数（供应商维度）；阶段 2 若签多份协议，再评估用 `purchase_contract` 承载 |
| G2 | 寄售库存是否参与 ATP / MRP 未定义 | 计划口径不一致 | 默认**不参与**（与 Fusion 需显式配置一致），§12.5 拍板 |
| G3 | `inventory_count` 无 owner 维度守卫 | 盘点差异可能记到自有段 | P1 补守卫（S9） |
| G4 | 关账后滞后期消耗策略未定 | 可能跨期改数 | 建议：拒绝入已关账期间，顺延到下一开期间并写 `late_consumption` 标记 |
| G5 | 多币种消耗合并结算 | 汇率/金额不一致 | 按币种拆单（L8） |
| G6 | 供应商门户 / advice 导出缺失 | 对账靠线下 | advice 导出已补专用端点（单 sheet，不带元数据列）；门户交互随一期做 |
| G7 | 追溯调价（Retroactive Price Update） | 已结算金额不可回溯 | 参数关闭；开启时只生成 delta 消耗行，不改历史 |
| G8 | Consignment Aging 报表缺失 | 长账龄寄售不可见 | 阶段 2 只读视图，不建表 |

### 15.6 落地顺序（与 §13 对应）

1. P3 收货（S1/S2/M1）→ 先保证「普通采购不被误记为寄售」；
2. P4 消耗（S3/S4/S5）→ 先 `owned / scrap`，价格回退可观测；
3. P5/P6 结算与匹配（S6/S7/S8）→ 结算行只存引用，发票走 `doc_flow_edges`；
4. P7/P8 退货与盘点守卫（S9/S10/S11）→ 堵住跨段与错 owner；
5. P1 协议/价目维护界面与 P9 报表留到阶段 2。

### 15.7 组织 / 往来方 / 所有权建模确认（实现前置）

| 概念 | 平台对象 | 约束 |
|---|---|---|
| 我方库存组织 | `orgs`（`org_type` + inventory 职能 + `default_inventory_location_id`） | 寄售库存的 `org_id` **始终是我方 org** |
| 往来方（供应商/客户） | `parties`（`party_type=organization/person`）+ `party_relations.role=customer/vendor` | **不把外部 party 建成 org**（org 参与组织树与 `org_data_permission`） |
| 内部组织表示 | `parties.source='org'` + `parties.org_id` 1:1 | 内部法人/管理单元以 party 身份参与 owner、往来与内部购销 |
| 库存所有权 | `inventory_transactions.owner_party_id` → `party`，`0 = 自有` | 已覆盖供应商，无需新增 `supplier_id` / `owner_type` |

三条实现约束：

1. **owner 角色校验**：寄售场景 `owner_party_id` 必须满足 `party_relation.role='vendor'`（内部主体按内部规则判定），不能只看 `party_type`；守卫错误码沿用 `CONSIGN_OWNER_MISMATCH`。
2. **org 不扩展 party**：供应商/客户永远不进 `orgs`；「供应商库存组织」在寄售场景不存在（SAP / Oracle 的寄售库存都落在**买方**库存组织内）。
3. **外部地点属于 location 维度**：`location` 现有 site / warehouse / zone / bin + `org_id`，无 party 字段；客户寄售 / 供应商现场库存需给 location 补 `party_id` + 场地角色，**不新建 org**。
