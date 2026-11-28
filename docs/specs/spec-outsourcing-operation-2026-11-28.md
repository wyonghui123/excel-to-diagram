# 工序委外（工序外协）实现规格

> v1.3 · 2026-11-28 · 性质：实现规格（本文为准）
> 变更：v1.1 主数据实现方案（§15）；v1.2 第二轮单一事实（§2.3 SS13–SS18）与元数据模型驱动符合性（§16）；v1.3 事务层审视（SS19–SS24、§3.9 移动类型、R-OS-15..17、§6.1 两段式回冲、§17 细化实现方案）
> 上游：[采购订单对象模型](file:///d:/filework/excel-to-diagram/docs/specs/spec-purchase-order-object-model-2026-11-01.md)（D-PO-16）· [工艺路线/流程制造对标](file:///d:/filework/excel-to-diagram/docs/specs/spec-routing-process-manufacturing-benchmark-2026-11-01.md)（§57 外协工序口径）· [MES 主数据规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-mes-masterdata-2026-11-24.md)
> 范围：整单委外之外的**工序级委外**（把制造/维修工单的某几道工序外发给供应商加工，本厂供料，付加工费）。
> 原则：不新建委外单据对象（保持 D-PO-16）；能扩展现有对象就不建新表；不引入第二套库存组织。

---

## 0. 结论与影响面

| 类别 | 数量 | 对象 |
|---|---|---|
| 扩展 | 10 | `purchase_order_line`、`work_order_operation`、`work_order_component`、`inventory_transaction`、`inventory_balance`、`location`、`inventory_issue` / `inventory_issue_line`、`receipt_line`、`work_definition_operation`、`vendor_account` |
| 复用（不新建） | 10 | `purchase_order`、`work_order`（仅枚举 + 既有 `source_demand_*`）、`party`、`vendor_invoice` / `vendor_invoice_line`、`rate_table` / `rate_record` / `key_schema` / `rate_type`、`tasks`（工序状态唯一真源）、`rejection_reason_code` / `rejection_disposition`（缺陷原因与处置） |
| 明确不建 | 8 | 委外工序单（Outside Processing Order）、委外用料清单（Subcontract BOM）、虚拟库存组织、供应商寄存仓（Warehouse-as-location）、索赔单（Claim）、返工工单专用对象/字段、供应商工序能力表（`supplier_operation`）、货源清单（Source List） |
| 枚举扩展 | 6 | `purchase_order_line.subcontract_scope`、`work_order.source_demand_type`（+`rework`）、`inventory_transaction` / `inventory_balance.stock_segment_type`（+`supplier_custody`）、`location.location_type`（+`supplier_site`）、`inventory_issue.issue_type`（+`subcontract_issue`）、`rate_table.type`（+`subcontract`） |

**一句话模型**：一条外协工序 = 一行 `work_order_operation`（`is_outside_processing=true` 快照）+ 一张 PO 的 `subcontract` 行（`subcontract_scope='operation'`，`work_order_operation_id` 回指）；组件经 `inventory_issue(subcontract_issue)` 发到 `location_type='supplier_site'` 的供应商地点，库存事实仍记 `owner=本组织` + `custodian=供应商`；收货按 `receipt_line.defect_type` 拆行（合格/工废/料废），回冲供应商处库存，按三档价结算。

**三个待定问题的裁定**（详见 §1）：

| 问题 | 裁定 |
|---|---|
| Q1 是否需要独立「委外工序单」对象 | **不需要**。载体 = `work_order_operation` + PO 行，头部产品无一建独立单据。 |
| Q2 料废/工废是否要「责任判定 + 索赔」闭环 | **本期做三档价结算 + 超耗扣款行；索赔单/贷项通知后置**。 |
| Q3 返工委外是否单独计价 | **不新增 `order_type`、不新增自引用列**：用既有 `work_order.source_demand_type='rework'` + `source_demand_id=原工单id` 表达；默认不收加工费，返工价目表存在时按价目表计价。 |

---

## 1. 头部产品对标（针对 3 个待定问题）

### 1.1 Q1：工序外协的载体对象

| 产品 | 载体 | 是否建独立「委外工序单」 |
|---|---|---|
| SAP（PP02 + MM） | 工艺路线工序 + 控制码 → 自动 PR → PO；组件 541 发供应商特殊库存 `O`，收货 101 + 543 回冲 | 否（采购申请/采购订单即费用载体） |
| Oracle Fusion（OSP） | 离散工单工序 `outside_processing` + 工序外协 PO（CM 走合同制造） | 否（工单工序 + PO） |
| D365 SCM | 工艺路线工序 + `Vendor` 类型资源 + 服务物料 PO 行 + vendor-managed warehouse | 否 |
| Business Central | 工艺路线工序 + `Subcontractor` 工作中心 + 采购行 | 否 |
| Infor LN | 四类委外（operation / item / unplanned / service）；material supply lines 由工序估计用料派生，**不可手工改** | 否（工序 → 采购订单行） |
| IFS | contractor 采购行 + 组件走 customer order（charge / no charge） | 否 |
| NetSuite | 工单 Outsourcing：`Outsourced` + `Vendor` + `Outsourcing Charge` + `Linked PO`；也支持 PO-first 反建 WO | 否 |
| 金蝶 | 工序计划 + 委外标识 + 工序委外商 + 工序委外价目表 → 工序转移单 → 工序加工结算单 | 有「工序转移单/结算单」，但那是**收发与结算凭证**，不是工单主体 |
| 用友 U9 | 生产订单 / 工序作业计划 / 工序流转卡三入口下推委外订单 | 否（委外订单即采购订单） |

**结论**：工单工序实例是唯一行业共识载体；金蝶的两张单只是「收发凭证 + 结算凭证」，可分别用库存出库单与发票解决。
**采纳**：`work_order_operation`（业务载体）+ `purchase_order_line`（费用载体）+ `inventory_issue`/`receipt_line`（物流凭证）+ `vendor_invoice_line`（结算凭证）。不新建委外单据对象。

### 1.2 Q2：料废 / 工废的责任判定与索赔

| 产品 | 缺陷分类 | 结算方式 | 索赔 |
|---|---|---|---|
| 金蝶 | 合格品 / 工废品 / 料废品 三档 | 工序委外价目表维护三档单价 → 工序加工结算单；委外超耗单处理超领料 | 超耗扣款 / 不良品处理单 |
| SAP | 收货批次 + 检验批 + 质量通知（QM） | 按收货量结算，不良走退货/免费返工 | 借项通知（Debit Memo）后期 |
| Oracle | 接收 + 检验 + 退货 | 按接收量结算 | 借项通知 / 供应商索赔模块 |
| Infor LN | 拒收数量 + 原因 | 按合格量结算 | 质量扣款 |
| D365 / BC / NetSuite / IFS | 拒收数量 + 处置码 | 按接收量结算，无三档价 | 走贷项通知 |

**结论**：三档价只有金蝶做成主数据（可配置），其余产品用「拒收 + 贷项通知」。三档价对代工厂/离散加工业是刚需（料废按料价赔、工废按废品折价），且实现成本低（一次价目表 + 收货行一个枚举）。
**采纳**：
- `receipt_line.defect_type ∈ {good, process_defect, material_defect}`，一行一种缺陷，不混行。
- 三档单价落 `rate_record`（复用既有定价引擎），缺档回落 `good` 价。
- 超耗（发料量 − 理论耗用）先出「超耗扣款行」（负向 `vendor_invoice_line`）；独立索赔单/贷项通知单 P3。

### 1.3 Q3：返工委外

| 产品 | 做法 |
|---|---|
| 金蝶 | 返工委外：用料清单默认只含返工品，可追加材料；可收加工费 |
| D365 | 建议新建返工生产订单，消耗原半成品（原单不回收） |
| SAP | 返工工单（`order_type=返修`）+ 重新发料 |
| NetSuite / BC | 新建返工 WO，原 WO 关闭 |

**结论**：所有产品都倾向「新建一张返工单」而不是复活原单（成本归集与追溯更干净），但都不新增「返工」为独立单据类型。
**采纳**：**不新增列**，复用既有需求来源机制——`work_order.source_demand_type` 增加枚举值 `rework`，`source_demand_id` = 原工单 id（沿用「前三值必填 `source_demand_id`」的既有 P-1 规则）。返工单：`order_type` 保持 `production`；BOM 只含返工品 + 追加料；工序可再次包含同一外协工序（生成新 PO 行，不复用原 PO 行）；默认加工费为 0，存在返工价目表（`rate_type=subcontract_rework_fee`）时计价；材料损失按 §7.3 责任扣款。

---

## 2. 领域模型裁定

### 2.1 三条所有权建模流派与选择

| 流派 | 代表 | 机制 | 平台适配性 |
|---|---|---|---|
| A 供应商保管仓 / 虚拟库存 | D365 vendor-managed warehouse、NetSuite vendor location、Oracle CM 虚拟组织 | 建一个「供应商仓」 | 需伪造 location 或 org，污染库存树/组织树 |
| B 卖料（客户订单） | IFS customer order charge/no charge | 发料开销售单，所有权转移 | 需开票、需应收，财务口径变重 |
| C 特殊库存标识 | SAP `O` 特殊库存、金蝶委外用料清单 | 库存段打标，仍属本组织 | 与既有 `stock_segment_type` 天然同构 |

**采纳 C，并补保管权维度**：`stock_segment_type='supplier_custody'` + `custodian_party_id`（供应商）。所有权不变（`owner_party_id` 仍为本组织），只在**保管地**变化。理由：
- 不需要虚拟组织/虚拟仓，`location` 树只加一个类型；
- 成本仍在工单上，不产生应收；
- 与既有 `owner_party_id` 正交，不形成第二套所有权真源。

### 2.2 与 D-PO-16 的关系

D-PO-16 原文：委外不新建单据对象，用 PO + 行类型 + 组件发料清单表达。本 spec **不修改**该决策，只把 `subcontract` 行细分为两个作用域：

| `subcontract_scope` | 含义 | 物料 | 组件发料 |
|---|---|---|---|
| `whole_order`（默认） | 整单委外：整个成品外发 | 可为 `goods` | `component_issue_required=true` |
| `operation`（新增） | 工序委外：本厂半成品外发加工费 | 必须 `service` | `component_issue_required=false`（组件由工序用料驱动，不走 PO 行） |

---

### 2.3 单一事实审视（SS1–SS12）

对 v1.0 逐字段做「是否出现第二真源 / 同义字段 / 竞争状态列」审计，结论如下（正文已按此修订）：

| # | 冲突 | 裁定（唯一真源） |
|---|---|---|
| SS1 | 工序 ↔ PO 行双向指针 | 删 `work_order_operation.subcontract_po_line_id`；真源 = `purchase_order_line.work_order_operation_id` |
| SS2 | PO 行冗余 `work_order_id` | 删除；工单经工序反查，按 `work_order_operation_id` 建索引 |
| SS3 | 工序供应商 vs PO 头 `vendor_id` | 供应商事实只认 PO 头；工单侧改名 `planned_subcontractor_party_id`（计划意图），PO 建行后强校验一致 |
| SS4 | `qty_scrapped` vs `qty_rejected` + `rejection_disposition` | 删 `qty_scrapped`；报废 = `qty_rejected` + `rejection_disposition='scrap'`（既有枚举） |
| SS5 | `defect_type` vs `rejection_reason_code` | 分工：`defect_type` 定价格档位，`rejection_reason_code` 记原因，`rejection_disposition` 记处置；不互为替代 |
| SS6 | `consume_operation_id` vs 发料行工序 | 删 `consume_operation_id`；按工序耗用一律由 `inventory_issue_line.work_order_operation_id` / 事务聚合 |
| SS7 | 三档价用 4 个 rate_type 又用 `defect_type` 作 key | 收敛为 1 个 `subcontract_processing_fee` + `defect_type` key；返工单列 `subcontract_rework_fee` |
| SS8 | `location.party_id` vs `custodian_party_id` | 前者是地点主数据归属，后者是库存事实；不同步回写，仅过账前校验一致 |
| SS9 | `rework_of_work_order_id` vs `source_demand_type/source_demand_id` | 删新列；新增枚举 `source_demand_type='rework'`，`source_demand_id`=原工单 |
| SS10 | `stock_segment_type='supplier_custody'` vs `custodian_party_id>0` | 等价约束成对写入；`supplier_consignment`（反向）时 custodian 必须为 0 |
| SS11 | 投影列被当作校验依据 | 投影只用于展示，可重建；R-OS-05/07/08/09/12 一律用事实表在事务内聚合 |
| SS12 | 成本「写入」`work_order_cost` | 该对象是只读视图且 `outsourced_actual_amount` 硬编码 0；改为改视图聚合口径，不新增可写列 |

第二轮审视针对 §15 主数据方案（SS13–SS18）：

| # | 冲突 | 裁定（唯一真源） |
|---|---|---|
| SS13 | 两个「默认供应商地点」：`vendor_account.default_outsourcing_location_id` 与 `work_definition_operation.default_supplier_location_id` | 删工序级地点列；默认地点唯一真源 = `vendor_account`；例外由发料人手工改 `to_location_id`。跨工厂刚需的扩展方向是给 `vendor_account` 加组织维度，不是加第二个默认字段 |
| SS14 | 供应商三层表达：`party`（主数据）→ 工序/工单（计划）→ PO 头（订单事实） | 单向：工单下达时快照 `default_subcontractor_party_id → planned_subcontractor_party_id`；PO 建行后只校验 `planned == purchase_order.vendor_id`，**禁止回写工单**，也禁止从工单反推 PO。订单期事实只认 PO 头 |
| SS15 | `party.status` 与 `party_relation.status` 双状态 | AND 语义，判定式唯一：`vendor_usable(p) := party.status='active' AND ∃relation(role='vendor', party2_id=p, status='active')`。不新增 `vendor_status` 列；关系停用不影响该 party 的其他角色，也不改 `party.status` |
| SS16 | `defect_type` 枚举在多处重复定义 | 定义处唯一 = `receipt_line.defect_type`（`good/process_defect/material_defect`）；`rate_record.keys.defect_type` 只引用同一字符串集合，`rate_type` / `key_schema` 不另立缺陷枚举 |
| SS17 | `key_schema` 键「item 或 operation」二选一 | 统一为 `supplier_party_id + item_id + defect_type`；工序维度由「一外协工序一加工费物料」承载（§15.4），不引入 `operation` 键 |
| SS18 | 给 `supplier_site` 加 `(org_id, party_id, code)` 复合唯一键 | 不加。`location.code` 已是全局唯一索引，复合键冗余且语义冲突；跨组织供货按组织各建一条、编码序号递增，隔离靠 `org_id` 过滤 |

第三轮审视针对**事务层**（发料 / 收货 / 回冲 / 退料 / 报废 / 冲销），SS19–SS24：

| # | 冲突 | 裁定（唯一真源） |
|---|---|---|
| SS19 | 「余料退回」与「超耗」对同一差额给出两种解释；若同时在 PO 行/投影上各记一份，等于三套账 | 差额只有一种分解：**实发 − 理论耗用 = 余料退回 + 超耗**，且只在事务层表达（`RETURN_FROM_SUBCONTRACTOR` 与 `CONSUME` 的差额），投影与报表一律由事务推导 |
| SS20 | `receipt_line.qty_rejected` + `rejection_disposition` 是「结果标签」，易被当成库存事实 | 处置是标签，**库存事实唯一 = `inventory_transaction`**（报废走 `SCRAP_AT_SUPPLIER`）；禁止用 `qty_rejected` 反推余额或成本 |
| SS21 | `work_order_component.qty_consumed` 与 `CONSUME` 事务并存 | 事务是唯一真源，投影只能由过账结果派生；**禁止只改投影不改账**（否则 R-OS-08/12 破） |
| SS22 | 补料（有审批任务）与超发（容差内）同属「多发」，边界模糊 | 补料 = 已有 `over_issue_task_id` 的事实，计入发料上限；超耗 = **实发 − 理论耗用 − 已退料**，只做扣款不追加发料；同一数量不得重复计价 |
| SS23 | 发票行「按 `work_order_operation_id` 聚合」的措辞暗示存在该列 | 该列不存在也不新增；唯一路径 = `vendor_invoice_line.order_line_id/receipt_line_id` → `purchase_order_line.work_order_operation_id` JOIN |
| SS24 | `inventory_issue.issue_type` 枚举与 `inventory_transaction_types.code` 两处表达同一动作 | 移动类型唯一真源 = `inventory_transaction_types.code`；`issue_type` 只做 1:1 映射（映射表写在 `inventory_issue.yaml` 头注），不另立第二套编码语义 |

保留的「不视为双源」项：`work_order_operation.is_outside_processing` 快照（主数据可变，历史工单必须冻结口径，快照为准、引用仅溯源）；`inventory_issue_line.work_order_operation_id` 与头 `source_doc_*`（层级不同：头指工单、行指工序）；`receipt_line.defect_type` 与 PO 行 `subcontract_scope`（一个是结果档位、一个是委外范围）。

---

## 3. 对象与字段 delta

> 字段命名遵循平台约定：布尔用 `is_*`；快照列 `*_snapshot` 不建；金额 `*_amount`、数量 4 位小数、工时整数。
> 本章只列**事务对象** delta；主数据（供应商 / 地点 / 物料 / 工序 / 价目表）delta 统一见 §15，避免两处各写一份。

### 3.1 `purchase_order_line`（扩展）

| 字段 | 类型 | 说明 |
|---|---|---|
| `subcontract_scope` | string(20)，nullable | `whole_order` / `operation`；仅 `line_type=subcontract` 可填，空按 `whole_order` |
| `work_order_operation_id` | integer，nullable | 工序委外专用，回指 `work_order_operation.id`；`scope=operation` 时必填，`whole_order` 时必须为空。**本列是「工序 ↔ PO 行」关系的唯一真源** |

> 审视裁定（SS2）：v1.0 的冗余列 `work_order_id` 已删除——工单可经 `work_order_operation_id` 反查，重复列会与工序归属漂移。按工单查 PO 行改走 `(work_order_operation_id)` 索引 JOIN。

不改 `subcontract_fee_basis`（`per_unit` / `per_batch` 继续沿用，`operation` 场景两者都允许）。

### 3.2 `work_order`（仅枚举，不加字段）

`source_demand_type` 增加枚举值 `rework`（label「返工来源」）；该值下 `source_demand_id` 必填且指向原工单，`order_id` / `order_line_id` / `schedule_id` 必须为空（与既有 `manual` 约束同构）。

> 审视裁定（SS9）：v1.0 曾提议新增 `rework_of_work_order_id`，与既有「需求来源（类型 + id）」机制同义，属第二真源，已删除。

### 3.3 `work_order_operation`（扩展）

| 字段 | 类型 | 说明 |
|---|---|---|
| `is_outside_processing` | boolean，default false | 外协标记**快照**（源：`work_definition_operation.is_outside_processing`；手填工序可直接置 true）。快照为准，`work_definition_operation_id` 仅溯源 |
| `planned_subcontractor_party_id` | integer，nullable | **计划**委外商（意图，不是事实）；`is_outside_processing=true` 时必填。PO 行建立后校验其等于 PO 头 `vendor_id`（R-OS-02），**只校验不回写**（SS14）；供应商事实真源是 PO 头 |
| `qty_subcontracted` | number(4)，default 0 | 已下委外数量（投影，可重建；不作校验权威，SS11） |
| `qty_sent` | number(4)，default 0 | 已发料对应的加工对象数量（投影，来源 `inventory_transaction`；不作校验权威） |

> 审视裁定（SS1/SS3）：v1.0 的 `subcontract_po_line_id` 与 `purchase_order_line.work_order_operation_id` 构成双向指针，已删除；`subcontractor_party_id` 与 PO 头 `vendor_id` 竞争，已改名并降级为计划意图。

**不新增竞争性状态列**：工序状态继续由 `tasks.status` 投影（`meta/core/status_projection.py`）；委外进度用派生视图（§6.2），不落列。

### 3.4 `work_order_component`（扩展）

| 字段 | 类型 | 说明 |
|---|---|---|
| `operation_seq` | integer，nullable | 计划所属工序号快照，源 `item_structure_line.operation_seq`；NULL = 首道工序（行业默认）。用于回冲匹配，不表达实际耗用 |
| `qty_consumed` | number(4)，default 0 | 已耗用数量（投影；唯一来源 = `inventory_transaction` 的 `CONSUME` 记录，**必须先过账再派生**，禁止只改投影；按工序明细取自 `inventory_issue_line.work_order_operation_id`，不作校验权威） |

> 审视裁定（SS6）：v1.0 的 `consume_operation_id` 与发料行 `work_order_operation_id` 重复表达「实际耗用工序」，已删除；按工序耗用一律从发料行/事务聚合。

> `qty_required` 公式不变：`(qty_per × 工单数量 + fixed_qty) × (1 + scrap_rate)`。外协工序的组件需求仍由 BOM 派生，**不建「委外用料清单」独立对象**（对 lnfor LN material supply lines / 金蝶委外用料清单的等价表达）。

### 3.5 库存事实表（扩展）

| 对象 | 字段 | 说明 |
|---|---|---|
| `inventory_transaction` | `stock_segment_type` 新增值 `supplier_custody` | 供应商保管段 |
| `inventory_transaction` | `custodian_party_id` | integer，default 0（0 = 本组织自管）；`supplier_custody` 时必填 > 0 |
| `inventory_balance` | 同上两列 | 余额按 `(item, location, lot, stock_segment_type, owner_party_id, custodian_party_id)` 聚合 |
| — | `location`（`supplier_site` + `party_id`） | 主数据定义与规则见 §15.2；本节不再重复字段口径（唯一说明处） |

> 不新增 `custodian_party_id` 到 `owner_party_id` 之外的第二套「所有权」；`custodian` 只表达保管地责任，不参与成本归属。
> `inventory_reservation` **不加** `custodian_party_id`、也不新增 `supplier_custody` 枚举值（元数据核对结论，§16.4）：委外段库存是先发料后耗用，不走预约；若同时加 `supplier_custody` 却无 custodian 维度，会产生一个无法区分保管方的「半维度」库存段。

### 3.6 `inventory_issue` / `inventory_issue_line`（扩展）

| 对象 | 字段 | 说明 |
|---|---|---|
| `inventory_issue` | `issue_type` 新增值 `subcontract_issue` | 委外发料（映射新移动类型 `ISSUE_TO_SUBCONTRACTOR`） |
| `inventory_issue_line` | `to_location_id` | integer，nullable；`subcontract_issue` 时必填且必须 `location_type='supplier_site'` |
| `inventory_issue_line` | `work_order_operation_id` | integer，nullable；委外发料必填，用于按工序归集与回冲匹配 |

> 现有 `from_location_id` + 新增 `to_location_id` 构成一次调拨语义；不建「委外发料单」独立对象，也不走 `inventory_transfer`（transfer 是自有仓间移动，语义不同）。

### 3.7 `receipt_line`（扩展）

| 字段 | 类型 | 说明 |
|---|---|---|
| `work_order_operation_id` | integer，nullable | 工序委外收货回指（与 `order_line_id` 二选一必填） |
| `defect_type` | string(20)，default `good` | **结算档位**：`good` / `process_defect`（工废）/ `material_defect`（料废）；非工序委外行只能 `good`。`!= good` 时 `rejection_reason_code` 必填 |

> 现有 `qty_received` / `qty_rejected` / `rejection_disposition` 继续使用，**不新增 `qty_scrapped`**：报废量 = `qty_rejected` + `rejection_disposition='scrap'`（该枚举值已存在）。
> 分工裁定（SS4/SS5）：`defect_type` 只承担「取哪一档价」，`rejection_reason_code` 承担「具体原因」，`rejection_disposition` 承担「实物处置」，三者职责不同、不互为替代。

### 3.8 结算（不改对象，只加约束）

`vendor_invoice_line` 复用 `order_line_id` + `receipt_line_id` + `line_type_id` + `net_amount`，新增约束：`receipt_line.defect_type != good` 的行，`unit_price` 必须等于对应档位价（§4.3）。超耗扣款用 `line_type_id = 扣款行类型` 的负向行。

### 3.9 事务类型种子（新增 4 个 code）

`inventory_transaction_types` 是移动类型的唯一真源（SS24）。事务层依赖以下 4 个 code，当前**均未播种**，必须在服务层之前补齐：

| code | name | category | direction | 语义 |
|---|---|---|---|---|
| `ISSUE_TO_SUBCONTRACTOR` | 委外发料 | issue | out | 本厂自有库位 → 供应商地点，`supplier_custody` + `custodian_party_id>0` |
| `CONSUME` | 委外消耗 | issue | out | 收货时按理论耗用消耗供应商处材料 |
| `RETURN_FROM_SUBCONTRACTOR` | 委外退料 | receipt | in | 余料退回本厂（`ISSUE_TO_SUBCONTRACTOR` 的反向） |
| `SCRAP_AT_SUPPLIER` | 供应商处报废 | issue | out | 料废/工废实物核销（`qty_rejected` + `disposition='scrap'` 的库存侧） |

> 不复用 `ISSUE_TO_SHIP`（调拨语义）、`RCV_PO`（采购入库语义）、`REVERSAL`（只用于冲销凭证本身）。4 条均 `affects_on_hand=1`。

---

## 4. 价格主数据：复用定价引擎，不建 `subcontract_price`

平台已有完整定价元模型：[rate_table](file:///d:/filework/excel-to-diagram/meta/schemas/rate_table.yaml)（容器）+ [rate_record](file:///d:/filework/excel-to-diagram/meta/schemas/rate_record.yaml)（条件记录：`keys` + `rate` / `value` + `valid_from/to` + `priority` + `scale`）+ [key_schema](file:///d:/filework/excel-to-diagram/meta/schemas/key_schema.yaml) + [rate_type](file:///d:/filework/excel-to-diagram/meta/schemas/rate_type.yaml)。

### 4.1 裁定

- 委外价目表 = `rate_table.type = 'subcontract'`（枚举新增值），`party_id` = 供应商。
- 取价键（`key_schema`）：`supplier_party_id` + `item_id`（加工费服务物料）+ `defect_type`；有效期与优先级由 `rate_record` 自身列承担，不入 keys。**不含 `operation`**——工序维度由「一外协工序一加工费物料」表达（§15.4），否则 `item` 与 `operation` 并存会出现两套同义键（SS17）。
- 费率类型（`rate_type`）：**只新增 2 个**——`subcontract_processing_fee`（加工费）、`subcontract_rework_fee`（返工费）。三档缺陷价不建独立 rate_type，而是同一 `subcontract_processing_fee` 下 `defect_type` 作为 `rate_record.keys` 的一个维度（`good` / `process_defect` / `material_defect`）。
- 缺档回落：`process_defect` / `material_defect` 无记录时回落 `good` 档；`rework` 无记录时取 0。
- 审视裁定（SS7）：v1.0 同时用「4 个 rate_type」与「`defect_type` 作 key」双重表达缺陷档位，属双维度真源，已收敛为单一 rate_type + key 维度。
- **不复用 `pricing_determination`**：该表维度是「销售组织 + 销售单据类型」，把采购场景塞进去会产生两套语义（见其 yaml 头注）。委外取价由 `subcontract_pricing_service` 直接按 `rate_record` 匹配，命中结果写入发票行。
- 本节只论证「为什么复用定价引擎」；具体配置项（type / key_schema / rate_type / 取价顺序）见 **§15.7**，以 §15.7 为唯一配置清单。

### 4.2 为什么不用 `purchase_contract_line.unit_price`

合同行有 `unit_price` / `rate_table_id`，但一个合同行无法表达「同一工序 × 三种缺陷 × 三个价」。三档价必须是有独立键的条件记录，否则只能拆三行合同，与合同的商务含义冲突。裁定：**合同管商务条款，价目表管价格条件**，二者经 `rate_table_id` 关联（合同行已具备该字段，无需改）。

---

## 5. 关系与基数

```
work_definition_operation (1) ──< work_order_operation (N)   # 展开，is_outside_processing 快照
work_order (1) ──< work_order_operation (N)                  # 既有
work_order_operation (1) ──< purchase_order_line (N)          # 历史 N 行，开放态最多 1 行（R-OS-03）；唯一真源在行侧
purchase_order (1) ──< purchase_order_line (N)                # 同供应商多工序可合一张 PO；按工单查行经工序 JOIN
work_order_component (N) ──> work_order_operation            # operation_seq 计划匹配（软引用，可空）
inventory_issue_line (N) ──1 work_order_operation            # 发料按工序归集
receipt_line (N) ──1 work_order_operation                    # 收货按工序归集，多缺陷多行
receipt_line (1) ──< vendor_invoice_line (N)                 # 结算
work_order (1) ──< work_order (N)                             # source_demand_type='rework' + source_demand_id
```

关键基数约束：
1. 一工序 × 一供应商 = 1 张开放 PO 行；换供应商需先关闭/取消原行（R-OS-03）。
2. 一张 PO 可含多工序多工单的行，但同一 PO 只能一个供应商（PO 头既有约束）。
3. 一次发料可跨多组件行，但只能属于一个工单工序。

---

## 6. 主流程与状态

### 6.1 主流程（工序委外）

1. **工序标记**：工艺路线工序 `is_outside_processing=true` → 下达工单时快照到 `work_order_operation`，并带出默认供应商（`work_definition_operation` 无供应商字段时留空，由计划员补）。
2. **建委外 PO 行**：按工序批量生成 `subcontract` 行（`scope=operation`、服务物料、`per_unit`），`qty` = 工序计划量 − 已委外量。
3. **发料**：按 `work_order_component`（`operation_seq` 匹配工序）生成 `inventory_issue(subcontract_issue)`，**行级** `to_location_id` = 供应商地点（`inventory_issues` 头无此列，仅在行侧）；过账 `ISSUE_TO_SUBCONTRACTOR`（`direction='out'`、`supplier_custody`、`custodian_party_id=供应商`）。**发料不产生消耗**，只更新 `qty_sent`。
4. **收货**：`receipt_line` 按缺陷拆行（合格/工废/料废），报废量记 `qty_rejected` + `rejection_disposition='scrap'`；`putaway_location_id` 指向本厂收货库位。
5. **回冲（消耗）**：按 **理论用量 × 合格量** 生成 `CONSUME` 事务（`supplier_custody` 出），同步派生 `component.qty_consumed`；料废/工废对应的材料损失另记 `SCRAP_AT_SUPPLIER`。实发与耗用的差额走余料退回或超耗，二者互斥（R-OS-16）。
6. **余料退回**：生成 `RETURN_FROM_SUBCONTRACTOR`（`supplier_custody` 入本厂），回填 `component.qty_returned`；退料后供应商处余额应为 0 或等于未收部分的在制量。
7. **结算与成本**：`vendor_invoice_line` 按 `defect_type` 取档位价；超耗生成扣款行。加工费**不落成本表列**——`work_order_cost` 是只读视图且 `outsourced_actual_amount` 当前硬编码 0，本期改视图定义（经 PO 行 JOIN 聚合），见 §9；材料成本不变（本就记在工单）。

### 6.2 委外进度（派生，不落列）

`pending_po` → `po_open` → `material_sent` → `partially_received` → `received` → `settled` → `closed`

推导规则（只在 API 返回值/视图层计算）：
- `pending_po`：`is_outside_processing=true` 且不存在 `line_type=subcontract AND subcontract_scope='operation'` 的 PO 行
- `po_open`：PO 行状态为开放，`qty_sent=0`
- `material_sent`：`qty_sent > 0` 且无收货
- `partially_received`：累计收货 < `qty_subcontracted`
- `received`：累计收货 ≥ `qty_subcontracted`
- `settled`：对应发票行已匹配
- `closed`：工序 `tasks.status=completed`

### 6.3 返工流程

原工单发现外协不良 → 新建工单（`source_demand_type='rework'`、`source_demand_id=原单`）→ 仅含返工工序与返工品组件 → 重新生成 PO 行（若是供应商责任，`subcontract_fee_basis` 对应价目表价为 0 或走扣款）。

---

## 7. 校验规则

| 编号 | 规则 | 错误码 |
|---|---|---|
| R-OS-01 | 外协标识唯一真源在 `work_definition_operation.is_outside_processing`，工单侧只做快照，不得反向回写 | `OS_SOURCE_FLAG_READONLY` |
| R-OS-02 | `is_outside_processing=true` 时 `planned_subcontractor_party_id` 必填且供应商 `status=active`；已建 PO 行时必须等于 PO 头 `vendor_id`（供应商事实只认 PO 头） | `OS_SUPPLIER_REQUIRED` / `OS_SUPPLIER_INACTIVE` / `OS_SUPPLIER_MISMATCH` |
| R-OS-03 | 同一 `work_order_operation` 最多 1 张开放 PO 行（`scope=operation` 且状态非 closed/cancelled） | `OS_OPEN_PO_EXISTS` |
| R-OS-04 | `scope=operation` 时：`item.item_type='service'`、`component_issue_required=false`、`work_order_operation_id` 必填且工序 `is_outside_processing=true` | `OS_LINE_SCOPE_INVALID` |
| R-OS-05 | 累计发料（含补料）≤ `qty_required × (1 + over_issue_tolerance_pct)`；补料必须携带已审批的 `over_issue_task_id`；超容差一律**不追加发料**，只走超耗扣款（R-OS-16） | `OS_ISSUE_OVER_LIMIT` |
| R-OS-06 | `subcontract_issue` 行 `to_location_id.location_type` 必须为 `supplier_site`，且该地点 `party_id` = 工序 `planned_subcontractor_party_id` = 库存事实 `custodian_party_id`（三方一致） | `OS_ISSUE_LOCATION_INVALID` |
| R-OS-07 | 回冲口径（两段式）：耗用量 = 理论用量 × 合格量，落 `CONSUME` 事务；实发 − 耗用 − 退料 = 超耗（≥0）；料废/工废的材料损失另记 `SCRAP_AT_SUPPLIER` | `OS_CONSUME_MISMATCH` |
| R-OS-08 | 供应商处库存余额不得为负（`stock_segment_type='supplier_custody'` 且 `custodian_party_id>0`） | `OS_CUSTODY_NEGATIVE` |
| R-OS-09 | 结算量 ≤ 该工序对应缺陷类型的累计收货量；`defect_type != good` 行单价必须取对应档位价 | `OS_SETTLE_QTY_EXCEEDED` / `OS_PRICE_MISMATCH` |
| R-OS-10 | 已发料不可直接减量；只能退料（反向发料）或库存调整 | `OS_ISSUE_IMMUTABLE` |
| R-OS-11 | 取消工序前必须：PO 行已取消 + 供应商处余额为 0（退料/冲销完毕） | `OS_CANCEL_HAS_CUSTODY_BALANCE` |
| R-OS-12 | 对账恒等式：Σ发料 − Σ耗用 − Σ退料 − Σ报废 + Σ调整 = 供应商处库存余额 | `OS_CUSTODY_RECONCILE_FAIL` |
| R-OS-13 | 返工单 `source_demand_type='rework'` 时 `source_demand_id` 必须指向非自身工单且不得成环 | `OS_REWORK_CYCLE` |
| R-OS-14 | `location_type='supplier_site'` 必须 `party_id` 非空；其他类型 `party_id` 必须为空 | `LOCATION_PARTY_INVALID` |
| R-OS-15 | 余料退回必须落 `RETURN_FROM_SUBCONTRACTOR` 事务（`supplier_custody` 入本厂），且退料量 ≤ 发料量 − 已耗用量 − 已报废量；禁止直接减投影 | `OS_RETURN_EXCEEDS_BALANCE` |
| R-OS-16 | 补料与超耗互斥：`over_issue_task_id` 非空的数量计入发料上限、不参与超耗扣款；超耗基数 = 实发 − 理论耗用 − 已退料，同一数量不得同时出现在两处 | `OS_OVERISSUE_DOUBLE_COUNT` |
| R-OS-17 | 冲销只允许按原凭证生成反向事务（`reversal_of_transaction_id` 唯一）；冲销收货必须联动冲销其 `CONSUME`/`SCRAP_AT_SUPPLIER` 子事务，存在下游结算行时拒绝 | `OS_REVERSAL_CONFLICT` |

---

## 8. 异常流

| 场景 | 处理 |
|---|---|
| 发料后发现数量错 | 不允许改已过账发料 → 反向发料（红字 `subcontract_issue`）后重新发料 |
| 供应商处材料损坏 | 库存调整：`adjustment` 从 `supplier_custody` 减，成本计入工单；若供应商责任，另出扣款行 |
| 料废 / 工废 | 收货行 `defect_type` 区分（只决定**加工费档位**）；材料损失侧记 `SCRAP_AT_SUPPLIER` 事务并计入工单；材料赔款另出扣款行，责任方由 `defect_type` 推定（§13 OQ-3） |
| 余料退回 | 实发 − 理论耗用 − 报废 > 0 且实物退回：生成 `RETURN_FROM_SUBCONTRACTOR`（R-OS-15），回填 `qty_returned`；未退回的差额按超耗扣款处理，二者不得重复 |
| 超耗 | 实发 > 理论耗用且未退回：超耗部分出负向发票行（按材料成本，与 `subcontract_fee_basis` 无关）；与料废赔款互斥（R-OS-16），同期记 `deviation_reason` |
| 供应商拒收/退回 | `receipt_line.qty_rejected` + `rejection_disposition=return_to_vendor`，组件退回 `supplier_custody` |
| 工序取消 | 先退料至余额 0 → 取消 PO 行 → 工序 `tasks.status=cancelled` |
| 部分收货后终止 | 已收部分正常结算；余量走 PO 行关闭（`closed`），尾料退料 |
| 返工 | 新建返工单（§6.3），原单不复活 |

---

## 9. 成本与结算

| 成本项 | 落点 | 说明 |
|---|---|---|
| 加工费 | `work_order_cost.outsourced_actual_amount`（只读视图） | 由 `vendor_invoice_line` 经 `order_line_id`/`receipt_line_id` → `purchase_order_line.work_order_operation_id` **JOIN 聚合**（发票行无该列，也不新增，SS23）；`line_type` ∈ 加工费/扣款；**本期改视图定义**，不写表列 |
| 材料成本 | 既有材料成本科目 | 所有权未转移，发料即计入工单，不重复计 |
| 料废损失 | 工单差异（`scrap`） | 料废材料按成本价计入损失（库存侧 = `SCRAP_AT_SUPPLIER`）；供应商责任部分另出扣款行冲回 |
| 超耗 | 工单差异 + 发票扣款行 | 超耗材料成本先入工单，再按责任扣款；已退料部分不计入超耗基数（R-OS-16） |
| 返工 | 返工单成本 | 默认仅材料 + 内部工时；外协费按返工价目表（可为 0） |

**估价与差异**：PO 行单价 = 建行时价目表取价（快照到 `unit_price`）；发票价 ≠ PO 价时按既有采购价格差异流程处理，不在本 spec 增加逻辑。

---

## 10. 分期落地

| 期 | 内容 | 依赖 |
|---|---|---|
| P1（本期） | **主数据 M1–M6**（§15）：供应商地点、供应商默认委外地点、工序默认委外商/地点、加工费物料分组、BOM 工序号启用；事务侧：工序标记快照 + `subcontract_scope` / `work_order_operation_id`；`work_order_operation` 4 列；`work_order_component.operation_seq` / `qty_consumed`；`location(supplier_site, party_id)`；`inventory_transaction/balance(custodian_party_id, supplier_custody)`；`inventory_issue(subcontract_issue, to_location_id, work_order_operation_id)`；`receipt_line(work_order_operation_id, defect_type)`；`work_order.source_demand_type` +`rework`；R-OS-01..09、R-OS-14、R-MD-01..10；**事务前置**：v397 补 4 个移动类型（§3.9）、回冲必须落 `CONSUME` 事务（G13） | 无 |
| P1.5（事务闭环） | 发料 → 回冲 → 余料退回（R-OS-15）→ 补料/超耗互斥（R-OS-16）→ 冲销级联（R-OS-17）；`subcontract_service` 全方法 + 事务层测试 | P1 |
| P2 | 三档价目表（`rate_table.type=subcontract` + `rate_type=subcontract_processing_fee`，`defect_type` 作为 `rate_record.keys` 维度）+ 取价服务 + 发票价格校验（R-OS-09 严格版）；超耗扣款行；`work_order_cost` 视图改造 | P1.5 |
| P3 | R-OS-10..12 对账报表；返工（`source_demand_type='rework'`）+ `subcontract_rework_fee` 价目表；检验单与处置状态机（G6）；责任判定/索赔单（G11）；供应商处库存账龄（G15） | P2 |
| 不做 | 独立委外工序单、委外用料清单对象、虚拟库存组织、供应商寄存仓实体、工序转移单 | — |

---

## 11. 验收标准

1. 下达含外协工序的生产工单，工序自动带 `is_outside_processing=true` 与供应商；未指定供应商时报 `OS_SUPPLIER_REQUIRED`。
2. 一工序生成 1 张 `subcontract` PO 行，`component_issue_required=false`；重复生成报 `OS_OPEN_PO_EXISTS`。
3. 委外发料过账后：`inventory_transaction.stock_segment_type='supplier_custody'`、`custodian_party_id=供应商`、本组织可用库存减少、供应商处余额增加。
4. 收货三行（合格 8 / 工废 1 / 料废 1）：供应商处余额按理论耗用清零；发票按三档价计算，合计 = 8×P_good + 1×P_process + 1×P_material。
5. 超发 1 件超出容差时报 `OS_ISSUE_OVER_LIMIT`。
6. 取消工序时供应商处余额非 0 报 `OS_CANCEL_HAS_CUSTODY_BALANCE`。
7. 对账恒等式成立（R-OS-12）：任意时点 Σ发料 − Σ耗用 − Σ退料 − Σ报废 + Σ调整 = 供应商处余额。
8. 返工单 `source_demand_type='rework'` + `source_demand_id` 指向原单，工序可再次委外，且不复用原 PO 行。
9. 全量回归：`python d:\filework\test.py --failed` 与新增 `meta/tests/` 用例全绿。
10. 主数据：新建 `supplier_site` 地点并配置为供应商默认委外地点后，工序下达工单、建 PO 行、发料全链路无需手工选地点；地点 `party_id` 与供应商不一致时保存报 `OS_LOCATION_PARTY_MISMATCH`。
11. 主数据：外协工序未配默认委外商时，工艺路线可保存（lint 警告）但工单下达报 `OS_SUPPLIER_REQUIRED`。
12. 元数据：`schema_sync_guard` 对全部新增列/索引重建无漂移；6 处枚举的 YAML `enum_values` 与 DB CHECK 逐值一致；`rates`/`location`/`vendor_account` 的选择器能按 §16.3 过滤（停用供应商不出现）。

---

## 12. 跨文档修订

| 文档 | 修订 |
|---|---|
| [spec-purchase-order-object-model-2026-11-01.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-purchase-order-object-model-2026-11-01.md) | §5.1 行类型补 `subcontract_scope` / `work_order_operation_id`；D-PO-16 追注「工序外协 = 同对象不同 scope」 |
| `work_order.yaml` 头注 | P-1 的来源枚举补 `rework`（`source_demand_id` 必填、禁 `order_id`/`order_line_id`/`schedule_id`） |
| `work_order_cost` 视图定义 | `outsourced_actual_amount` 由固定 0 改为按 `vendor_invoice_line` 聚合（P2） |
| [spec-routing-process-manufacturing-benchmark-2026-11-01.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-routing-process-manufacturing-benchmark-2026-11-01.md) | §57「P1 仅标记不建链」改为「P1 标记 + 快照；工序委外链见 spec-outsourcing-operation-2026-11-28」 |
| `work_definition_operation.yaml` | `is_outside_processing` description 去掉「P1 仅标记，不建外协链」 |
| `inventory_issue.yaml` 头注 | `issue_type` 映射表补 `subcontract_issue → ISSUE_TO_SUBCONTRACTOR` |
| [MULTI_PRODUCT_PLATFORM_ROADMAP.md](file:///d:/filework/excel-to-diagram/docs/platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md) | 委外能力条目下增加工序委外链接（若已在册） |

---

## 13. 待决项

| # | 待决 | 建议 | 影响 |
|---|---|---|---|
| OQ-1 | 加工费服务物料是「一工序一物料」还是「一供应商一通用物料」 | 一工序一物料（便于价目表 `item` 键与成本归集），编码规则 `SVC-OS-<工序号>` | 主数据规划 |
| OQ-2 | `qty_sent` 的口径是「发出组件所对应的加工对象数」还是「实际发出组件件数」 | 前者（与 `qty_subcontracted` 同量纲，便于进度比对） | 投影实现 |
| OQ-3 | 料废材料损失的责任分摊比例是否需要主数据 | P2 先按「供应商责任 100% / 非责任 0%」二值；比例化 P3 | 结算精度 |
| OQ-4 | 委外价目表是否按 `org_id` 隔离 | 是（`rate_table.owner_org_id` 已有），跨组织共享走总部表 | 多组织 |
| OQ-5 | 返工是否允许跨供应商 | 允许（返工单重新指定供应商），不做供应商锁定 | 流程 |

---

## 14. 元数据实现约定

1. **YAML 优先**：全部 delta 落在 `meta/schemas/*.yaml`，DDL 由 `schema_generator.py` 推导，**不为「加列/加索引/建视图」手写 DDL**。唯一例外见 §16.4：存量表的枚举 CHECK 扩展无法由 `sync_schema --apply` 修复（`rebuild_table_with_checks` 对已有 CHECK 一律跳过），必须配一条版本化迁移重建约束。
2. **布尔命名**：`is_outside_processing`；`custodian_party_id` 用 `default: 0`（0 哨兵），避免 SQLite NULL 索引问题。
3. **枚举扩展**：新增枚举值只能追加在末尾，不改既有值名（`stock_segment_type` / `location_type` / `issue_type` / `subcontract_scope` / `source_demand_type` / `rate_table.type`），且 YAML 与迁移必须同批提交（§16.4）。
4. **投影字段**：`qty_subcontracted` / `qty_sent` / `qty_consumed` 标记 `readonly_always`，只经 `apply_projection(...)` 写，reducer 注册到 `meta/services/status_reducers.py`；禁止 service 内手写 `UPDATE ... qty_*`。**投影不得作为校验依据**：R-OS-05/07/08/09/12 一律以事实表（`inventory_transaction`、`purchase_order_line`、`receipt_line`）在事务内聚合计算，投影只用于展示。
5. **服务分层**：新建 `meta/services/subcontract_service.py`（工序委外编排：建 PO 行 / 发料 / 收货 / 回冲）与 `meta/services/subcontract_pricing_service.py`（取价）；库存事实只经 `InventoryPostingService.post` 写。
6. **菜单**：不新增菜单。委外 PO 行在采购订单行列表按 `subcontract_scope` 过滤；工序委外进度作为 `work_order_operation` 的详情分区（`ui_view_config` 关联分区），不建独立列表页。
7. **权限**：复用 `purchase_order:*` 与 `work_order:*`；发料复用 `inventory_issue:issue`。
8. **只读视图**：`work_order_cost` 是视图不是表，任何「成本写入」表述一律改为「改视图聚合口径」；本期不在其上新增可写列。
9. **等价约束（SS8/SS10）**：`stock_segment_type='supplier_custody'` ⇔ `custodian_party_id > 0`；`supplier_consignment`（供应商寄售，方向相反：货在本厂由我保管）时 `custodian_party_id` 必须为 0。两条由服务层在过账前强校验，禁止只写一半。`location.party_id` 是主数据归属，`custodian_party_id` 是库存事实，二者不同步回写，只在发料/收货时校验一致。
10. **测试**：`meta/tests/` 新增 `test_subcontract_operation.py`（R-OS-01..17 逐条 + 四剧本余额终态）+ `test_subcontract_pricing.py`（三档价与回落）；走 `python d:\filework\test.py --failed`。

---

## 15. 主数据实现方案

> 本章细化「谁可以被委外、货发到哪里、按什么价、哪道工序外协」四类主数据的落地方式。原则：**全部复用既有主数据对象**（party / party_relation / vendor_account / location / items / item_group / work_definition_operation / rate_table / rate_record / key_schema / rate_type），只做字段与枚举的增量。

### 15.0 现状核实结论（决定方案的事实）

| 主数据 | 现有实现 | 缺口 |
|---|---|---|
| 供应商主体 | `party`（`party_type` = organization / person，`source` 治理分域，`status`） | 无（不新建 supplier 表） |
| 供应商准入关系 | `party_relation`（`party1_id` 我方 / `party2_id` 对方、`role`、`le_org_id`、`status`）；`role='vendor'` + `status='active'` 即「有效 vendor 关系」（与 PO 的 R-PO-8 同口径） | 无 |
| 供应商商务档案 | `vendor_account`（1:1 挂在 `party_relation(role='vendor')` 上：付款条件、税分类等） | 缺「默认委外地点」 |
| 地点 | `location`（`location_type`、`parent_id`、`org_id`、`location_class_id`、`warehouse_role`、`status`）；`object_level` 是按父级 +1 派生的深度（1–8） | 缺 `party_id`、缺 `supplier_site` 类型 |
| 物料 | `items`（`item_type` = goods / service、`item_group_id`、`base_uom`、`valuation_relevant`） | 无（加工费走 service + 物料分组，不加字段） |
| 工序 | `work_definition_operation`（`seq`、`operation_name`、`resource_group_id`、工时、`is_outside_processing`） | 缺默认委外商、默认供应商地点 |
| 委外组件归属 | `item_structure_line.operation_seq`（已有占位字段） | 需从「占位」升级为「外协工序必填」 |
| 价目表 | `rate_table`（`type` ∈ standard/contract/promotion/quotation/quote/agreement/bpa，`owner_org_id`、`party_id`、`currency`）+ `rate_record`（`keys`、`rate_type_id`、`rate`/`value`、`valid_from/to`、`rate_unit`、`scale`、`priority`）+ `key_schema`（`key_fields`）+ `rate_type`（`rate_class`、`calc_type`、`rate_source`、`sign`、`lookup_sequence_id`） | `type` 缺 `subcontract`；缺 1 个 key_schema、2 个 rate_type |

**头部产品对照（回答「要不要建供应商能力主数据」）**：SAP 用采购信息记录 + 货源清单，D365 用 `Vendor` 类型资源，金蝶用「工序委外商 + 工序委外价目表」，Infor LN 用工序委外费率。除 D365 外均以「价目表/信息记录的存在」隐式表达「该供应商会做该工序」。**裁定：不建 `supplier_operation` 能力表、不建货源清单（source list），本期用「工序默认委外商 + 委外价目表命中」表达能力**；source list 留 P3 评估。

### 15.1 M1 供应商准入（零新增字段）

- 委外供应商 = `party.status='active'` **且** 存在 `party_relation(role='vendor', party2_id=party.id, status='active')`（SS15 双 active）；不新增 `vendor_status` 列，判定式只此一处。
- 组织隔离：若启用多组织，要求 `party_relation.le_org_id` = 工单/采购组织对应 org；未配置 `le_org_id` 视为集团级通用供应商。
- 默认币种与付款条件取 `vendor_account`；工序/PO 行不冗余这些列，建立 PO 时带默认值。
- 停用：`party.status='inactive'` 或 `party_relation.status='inactive'` 即不可新建 PO 行；已存在开放 PO 行时禁止停用（R-MD-03）。

### 15.2 M2 供应商地点（`location` 扩展）

| 字段 | 类型 | 说明 |
|---|---|---|
| `party_id` | integer，nullable | 地点归属身份主体；`location_type='supplier_site'` 时必填；其他类型必须为空（R-MD-02） |

`location_type` 新增枚举值 `supplier_site`（供应商地点 / 外协收货点）。规则：

1. `supplier_site` 是**虚拟节点**：`parent_id` 为空（顶层，`object_level` 派生为 1），不参与本厂仓储层级；`warehouse_role` 为空，`serials_allowed=false`。
2. `org_id` = 采购组织（委外发料的发出组织），用于组织隔离与权限过滤。
3. 一个供应商可有多个地点（多工厂/多收货点）；**默认地点**记在 `vendor_account.default_outsourcing_location_id`（见 15.3），不在 location 上加 `is_default`（避免同组织多默认）。
4. 编码规则：`VS-<供应商编码>-<两位序号>`（如 `VS-V00123-01`）。平台 `location.code` 已有**全局唯一索引**，故不再加 `(org_id, party_id, code)` 复合唯一键（冗余，且与全局唯一冲突）；同一供应商跨多个采购组织供货时按组织各建一条、序号递增（`VS-V00123-01` / `VS-V00123-02`），组织隔离靠 `org_id` 过滤，不靠编码（SS18）。
5. 该类型地点**只能作为发料去向**（`inventory_issue_line.to_location_id`），不得作为本厂发料来源、不得配置货架/库区子节点（R-MD-04）。
6. 停用前校验：该地点 `supplier_custody` 余额为 0 且无开放委外 PO 行（R-MD-05）。

### 15.3 M3 供应商档案（`vendor_account` 扩展）

| 字段 | 类型 | 说明 |
|---|---|---|
| `default_outsourcing_location_id` | integer，nullable | 默认委外地点；必须 `location_type='supplier_site'` 且 `location.party_id` = 本档案所属 party |

**默认地点只有一个真源**（SS13）：`vendor_account.default_outsourcing_location_id`。发料时解析顺序：`vendor_account.default_outsourcing_location_id` → 手工选择（必填）。解析结果**不落工单列**，只落发料行 `to_location_id`（事实唯一）。

不在工序主数据上再放一个「默认地点」——同一供应商在同一组织出现两个默认值时必须裁决冲突，而工序级默认并不改变「发给谁」，只是省一次点击；跨工厂的例外由发料人手工改。若后续确有按工厂区分的刚需，扩展方向是 `vendor_account` 加 `org_id` 维度（一档案一组织一默认），而不是引入第二个默认字段。

### 15.4 M4 加工费物料（`items` + `item_group`，零新增字段）

- `item_type='service'`；`item_group_id` 指向种子分组「委外加工费」（`item_group` 新增一条，非新对象）。
- `base_uom` = 件（EA）；`valuation_relevant=false`（加工费不形成存货价值，只进工单成本）；`inspection_required` 默认 false。
- 粒度：**一外协工序一物料**（OQ-1 的默认建议），编码 `SVC-OS-<工序号或工序标识>`；便于价目表以 `item_id` 为键、成本按工序归集。
- 不建 `subcontract_item` 子类型字段；若需报表区分，走 `item_group` 过滤。

### 15.5 M5 工序主数据（`work_definition_operation` 扩展 1 列）

| 字段 | 类型 | 说明 |
|---|---|---|
| `default_subcontractor_party_id` | integer，nullable | 默认委外商（party）；`is_outside_processing=true` 时建议必填 |

- **schema 层保持 nullable**：避免存量 `is_outside_processing=true`（P1 仅标记）的历史数据无法保存；必填校验放在**工单下达**时（R-MD-06，`OS_SUPPLIER_REQUIRED` 复用 R-OS-02）。
- 展开快照：工单下达时 `is_outside_processing` → `work_order_operation.is_outside_processing`，`default_subcontractor_party_id` → `planned_subcontractor_party_id`；地点不快照，运行时解析（§15.3）。
- **本表不放地点列**（SS13）：默认地点唯一真源在 `vendor_account`（§15.3）；工序只声明「默认发给谁」，不声明「默认发到哪个收货点」。

### 15.6 M6 BOM 工序归属（`item_structure_line.operation_seq` 启用）

- 字段已存在，不新增；语义从「占位」升级为「组件所属工序号」。
- 规则：工单展开后，若存在外协工序 `seq=S`，则该工序应耗用的组件行必须 `operation_seq=S`（`NULL` 仅视为首道工序，R-MD-08）。
- 校验时点：① 工艺路线保存（lint，警告）；② 工单下达（阻断：`OS_COMPONENT_OPERATION_MISSING`，仅当该外协工序 `component_issue_required` 等价为需要发料时）。
- 与 `work_order_component.operation_seq` 的关系：后者是前者在工单上的快照（既有设计），唯一真源仍是 BOM 行。

### 15.7 M7 委外价目表（配置，不改对象）

| 配置项 | 取值 |
|---|---|
| `rate_table.type` | 新增枚举值 `subcontract`（追加末尾） |
| `rate_table` 头 | `owner_org_id` = 采购组织；`party_id` = 供应商；`currency` 必填；`status='active'` |
| `key_schema` | 新建 1 条 `code='SC_OS_KEYS'`，`key_fields` = `supplier_party_id`、`item_id`、`defect_type` |
| `rate_type` | 新建 2 条：`subcontract_processing_fee`（`sign='+'`、`calc_type='fixed'` 按件/按批、`rate_source='rate_record'`、`manual_allowed=1`）、`subcontract_rework_fee`（同上，可 0）。注：`rate_source` CHECK 仅允许 `rate_record / external_quote / formula`，手工改价由 `manual_allowed` 表达 |
| `rate_record.keys` | `{"supplier_party_id":"<party>","item_id":"<加工费物料>","defect_type":"good|process_defect|material_defect"}` |
| 有效期 | `valid_from` / `valid_to`；同键多记录按 `priority` 降序、`valid_from` 降序取第一条 |
| 阶梯 | 用既有 `scale` / `scale_semantic`（如按数量阶梯降价），不新增字段 |

取价规则：只查 `type='subcontract'` 且 `status='active'` 且有效期覆盖业务日期的表；`process_defect` / `material_defect` 未命中回落 `good`；`good` 未命中 → PO 行禁止保存（`OS_PRICE_NOT_FOUND`），返工场景除外（缺省 0）。

### 15.8 数据初始化与校验

初始化（随迁移播种）：

1. `item_group`「委外加工费」；
2. `rate_type` × 2、`key_schema` × 1；
3. 存量 `is_outside_processing=true` 的工序：`default_subcontractor_party_id` 置空，纳入 lint 清单（不阻断）。

校验清单：

| 编号 | 规则 | 错误码 |
|---|---|---|
| R-MD-01 | 委外供应商必须 `party.status='active'` **且** 存在 `party_relation(role='vendor', status='active')`（双 active，SS15），且 `le_org_id` 为空或等于业务组织 | `OS_SUPPLIER_NOT_VENDOR` |
| R-MD-02 | `location_type='supplier_site'` ⇔ `party_id` 非空；其他类型 `party_id` 必须为空 | `LOCATION_PARTY_INVALID` |
| R-MD-03 | 存在开放委外 PO 行或供应商处余额 > 0 时，禁止停用供应商 / 关系 / 地点 | `OS_PARTY_IN_USE` |
| R-MD-04 | `supplier_site` 不得作为发料来源库位，不得有子地点，`serials_allowed=false` | `OS_SUPPLIER_SITE_INVALID` |
| R-MD-05 | 停用供应商地点前，该地点 `supplier_custody` 余额必须为 0 | `OS_SUPPLIER_SITE_HAS_STOCK` |
| R-MD-06 | `is_outside_processing=true` 的工序下达工单时，`default_subcontractor_party_id` 必填（schema 层不强制） | `OS_SUPPLIER_REQUIRED` |
| R-MD-07 | `vendor_account.default_outsourcing_location_id` 必须指向 `supplier_site` 且 `location.party_id` = 档案所属 party | `OS_LOCATION_PARTY_MISMATCH` |
| R-MD-08 | 外协工序需发料时，必须存在 `operation_seq` = 该工序 seq（或 NULL 首道）的组件行 | `OS_COMPONENT_OPERATION_MISSING` |
| R-MD-09 | 加工费物料必须 `item_type='service'` 且 `valuation_relevant=false` | `OS_FEE_ITEM_INVALID` |
| R-MD-10 | 委外价目表 `party_id` 必须为有效供应商，`currency` 非空，同键记录有效期不得重叠 | `OS_PRICE_TABLE_INVALID` |

### 15.9 落地顺序

`M1 供应商准入（复用，无改动）` → `M4 加工费物料 + 物料分组` → `M2 供应商地点 + M3 默认地点` → `M5 工序默认值` → `M6 BOM 工序号启用` → `M7 价目表配置`。

M2/M3 与 M5 可并行；M4 必须先于 M7（价目表以 item 为键）。主数据未就绪时的降级：允许手工在 PO 行选供应商并手工填地点（发料时强制），不阻断试运行。

---

## 16. 元数据模型驱动符合性核对

> 对照平台既有规范：[元数据体系](file:///d:/filework/excel-to-diagram/docs/architecture/07-metadata-system.md)、[BO 元数据单一事实](file:///d:/filework/excel-to-diagram/docs/specs/spec-bo-metadata-single-source-2026-11-11.md)、[关系元模型](file:///d:/filework/excel-to-diagram/docs/specs/spec-bo-relation-metamodel-single-fact-2026-11-12.md)、[Schema 治理](file:///d:/filework/excel-to-diagram/docs/specs/spec-m13-schema-governance.md)、[元数据完备性](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-metadata-completeness-2026-11-17.md)、[schema 演进能力](file:///d:/filework/excel-to-diagram/docs/research/schema-evolution-capability.md)。逐条核对本 spec 的 delta 是否能由 YAML 推导，不依赖手写 DDL。

### 16.1 迁移方式与列约束（SQLite 硬约束）

- 加列 / 加索引 / 建视图：全部落 `meta/schemas/*.yaml`，DDL 由 `schema_generator.py` 推导，**不手写 DDL**（§14.1）。
- **例外（必须写迁移）**：存量表的枚举 CHECK 扩展。已核实 `rebuild_table_with_checks` 对「已有 CHECK」的列一律跳过，`sync_schema --apply` 不会放宽约束 → 追加枚举值若不配迁移，写入新值会 `CHECK constraint failed`（先例：v266 / v267）。本 spec 需 1 条版本化迁移（约 v3xx）：读取 `sqlite_master` 原文 → 仅替换对应 CHECK 子句 → 建 `__new` → `INSERT SELECT` → `DROP`/`RENAME` → 重建索引/触发器/依赖视图，单事务、幂等、含 downgrade。覆盖 6 张表：`work_orders`、`inventory_transactions`、`inventory_balances`、`locations`、`inventory_issues`、`rate_tables`。
- 存量表加列走 `ALTER TABLE ... ADD COLUMN`，SQLite 要求新列 **nullable 或带 default**，且不能加真 FK。本 spec 新增列全部满足：

| 对象 | 新列 | 约束形态 | 说明 |
|---|---|---|---|
| `purchase_order_line` | `subcontract_scope` | nullable | 空按 `whole_order` |
| `purchase_order_line` | `work_order_operation_id` | nullable | 跨域引用，不加 FK，服务层校验 |
| `work_order_operation` | `planned_subcontractor_party_id` | nullable | 同上 |
| `work_order_operation` | `qty_subcontracted` / `qty_sent` | `default: 0` | 投影列 |
| `work_order_component` | `operation_seq` | nullable | NULL = 首道工序 |
| `work_order_component` | `qty_consumed` | `default: 0` | 投影列 |
| `inventory_transaction` / `inventory_balance` | `custodian_party_id` | `default: 0`（0 哨兵） | 避免 NULL 索引问题 |
| `inventory_issue_line` | `to_location_id` / `work_order_operation_id` | nullable | 仅 `subcontract_issue` 必填 |
| `receipt_line` | `work_order_operation_id` | nullable | 与 `order_line_id` 二选一 |
| `receipt_line` | `defect_type` | `default: 'good'` | 存量行自动落 `good` |
| `location` | `party_id` | nullable | 仅 `supplier_site` 必填 |
| `vendor_account` | `default_outsourcing_location_id` | nullable | — |
| `work_definition_operation` | `default_subcontractor_party_id` | nullable | 下达时强校验 |

- **FK 不是「加列」的产物**：`ALTER TABLE ADD COLUMN` 不能带 FK。要真 FK 只能**声明 `relations`**（平台 `_sync_missing_fks` 会对存量表整表重建补 FK，且先跑 `PRAGMA foreign_key_check` 拦截脏数据）。因此「是否声明 relations」= 「是否要数据库级引用完整性」，按 §16.3 分两类处理，不一律声明。
- 只声明 `value_help`（不声明 `relations`）不会产生任何 DDL，仅影响选择器与联查。

### 16.2 索引声明（必须显式写 `indexes:`）

`schema_generator.py` 支持从 YAML `indexes:` 生成（`source=SCHEMA`），无需手写。本 spec 必须补 6 条，否则按工单/工序反查会全表扫：

| 对象 | 索引字段 | 用途 |
|---|---|---|
| `purchase_order_line` | `[work_order_operation_id]` | 工序 → PO 行反查（SS1 删除双向指针后的唯一路径） |
| `inventory_issue_line` | `[work_order_operation_id]` | 按工序归集发料 |
| `receipt_line` | `[work_order_operation_id]` | 按工序归集收货 |
| `location` | `[party_id]` | 供应商地点列表 / value_help 过滤 |
| `work_definition_operation` | `[default_subcontractor_party_id]` | 供应商 → 适用工序反查 |
| `inventory_balance` | `[stock_segment_type, custodian_party_id]` | 供应商处余额查询（与既有余额索引口径一致） |

### 16.3 关系与值帮助（`relations` / `value_help`）

已核实平台语义：`relations`（`reference` / `parent_child`，`N:1` 或 `1:1`）会触发**真 FK**（存量表整表重建）；`value_help` 只影响选择器与联查，无 DDL。故按「引用完整性是否必须」分两类。

**A. 声明 `relations`（要真 FK）**——主数据/单据主体引用，被引用行删除应被阻止：

| 引用 | 目标 | 备注 |
|---|---|---|
| `location.party_id` | `party` | 有子地点/被引用时不可删；展示面用 `party_archive` |
| `work_definition_operation.default_subcontractor_party_id` | `party` | 供应商选择器走 `vendor_account`（已过滤 `role='vendor'`），不新增 `party.is_vendor` 冗余列 |
| `vendor_account.default_outsourcing_location_id` | `location` | 被引用为默认地点的 `supplier_site` 不可删 |
| `purchase_order_line.work_order_operation_id` | `work_order_operation` | 已下委外的工序不可删（阻止删工序导致 PO 行失联） |

**B. 只声明 `value_help`（不建 FK）**——高流水事务表，避免整表重建与热路径 FK 校验开销：

| 引用 | 目标 | 过滤 |
|---|---|---|
| `inventory_issue_line.work_order_operation_id` | `work_order_operation` | 只列本工单内 `is_outside_processing=true` 的工序 |
| `inventory_issue_line.to_location_id` | `location` | `{location_type: supplier_site, status: active}` |
| `receipt_line.work_order_operation_id` | `work_order_operation` | 同上 |
| `work_order_operation.planned_subcontractor_party_id` | `party` | 经 `vendor_account`（`party_relation.role='vendor'`）选择 |

> 说明：`value_filter` 仅支持目标 BO 自身列的平铺条件（`eq/in/not_in/like/ge/le/is_null`），不支持 EXISTS / 关联子查询；供应商地点的 party 维度过滤由前端上下文（当前 PO 供应商）带入。

**发现两处既有配置与 R-MD-01 不一致**（写入本章修订清单，不在本期 YAML 改动中顺手改）：

1. `vendor_account.relation_id.value_help.value_filter` 当前只有 `role: vendor`，未过滤 `status` → 停用关系仍出现在下拉。补 `status: active`。已核实 `resolve`（回显）不读 `value_filter`，故停用关系的历史档案仍能正常展示，只有新建/重存校验生效。
2. `purchase_order.supplier_party_id` 的选择器只过滤 `party.status='active'`，**无法表达「存在 active vendor 关系」**。方案：把该字段 `value_help.source` 改为 `target_bo: party_relation`、`value_field: party2_id`、`value_filter: {role: vendor, status: active}`（零新增 BO，`party_relation.party2_id` 即供应商 party）；服务层 R-MD-01 仍强校验，防 API 直调绕过。

### 16.4 枚举扩展的三处同步

| 枚举 | 落点 | 同步要求 |
|---|---|---|
| `purchase_order_line.subcontract_scope` | 新字段 | YAML `enum_values`（label/color）+ DB CHECK（新表列随 CREATE 生成） |
| `work_order.source_demand_type` | 追加 `rework` | YAML 追加末尾 + **版本化迁移重建 CHECK**（`rebuild_table_with_checks` 对已有 CHECK 跳过，不能靠 `sync_schema --apply`） |
| `inventory_transaction.stock_segment_type`、`inventory_balance.stock_segment_type` | 追加 `supplier_custody` | 同上，两张表各自重建；`inventory_reservation` **不加**（§3.5 注） |
| `location.location_type` | 追加 `supplier_site` | 同上 |
| `inventory_issue.issue_type` | 追加 `subcontract_issue` | 同上 |
| `rate_table.type` | 追加 `subcontract` | 同上 |
| `receipt_line.defect_type` | 新字段 | 随 CREATE 生成 CHECK；同时是 `defect_type` 枚举的**唯一定义处**（SS16） |

- 非状态枚举只需 `label` + `color`，不需要 `category` / `is_initial`（那是 status 列的约定）。
- 枚举值只追加末尾、不改既有值名（§14.3）。
- **「同上」= 一条迁移内批量重建**：5 张存量表（`work_orders` / `inventory_transactions` / `inventory_balances` / `locations` / `inventory_issues` / `rate_tables`，共 6 张，`stock_segment_type` 占两张）按 v266 模式逐个替换 CHECK 子句后整表重建；迁移先于应用代码上线，YAML 与迁移同批提交。
- 新增的枚举列（`subcontract_scope`、`defect_type`）随 `ADD COLUMN` 直接带 CHECK（`_generate_column_definition` 内含 `_sql_check`），无需重建。
- 一致性防线：新增 `test_schema_enum_consistency`（§16.8）逐表比对 YAML `enum_values` 与 DB CHECK 值集合。

### 16.5 `org_scope` 口径

| 对象 | 现状 | 本 spec 结论 |
|---|---|---|
| `location` | `mode: direct`（有 `org_id`） | `supplier_site` 沿用 `org_id` = 采购组织，不新增 scope 模式 |
| `vendor_account` | 未声明 `org_scope`（全局档案） | 保持不动；组织归属经 `relation_id → party_relation.le_org_id` 表达（R-MD-01 已用 `le_org_id` 约束） |
| `work_definition_operation` | 未声明（经 `definition_id` 继承） | 保持不动；权限随工艺路线 |
| `rate_table` | 有 `owner_org_id` | 委外价目表按 `owner_org_id` 隔离，不新增维度 |

### 16.6 种子与初始化（禁止运行期手工建）

随迁移播种、且**幂等**（按 `code` upsert），四处：

1. `item_group`「委外加工费」1 条；
2. `rate_type` × 2（`subcontract_processing_fee` / `subcontract_rework_fee`）；
3. `key_schema` × 1（`SC_OS_KEYS`，`key_fields` 三项）；
4. `type_definitions` 的 `subcontract`（`scope_bo=purchase_order`, `level=line`）——**若已存在则跳过**（D-PO-16 已建）。

> 已核实：`purchase_order_line.line_type_id` 指向 `type_definitions` 数据行（非 YAML 枚举），因此「工序委外」**不新增行类型**、只加 `subcontract_scope` 列——若新增第二个行类型 code，`purchase_order_guard_service` 中既有 `category != 'subcontract'` 判断会漏判（多一处代码分支），而列方案只需在既有分支内加条件。

### 16.7 明确不改的元数据项

- **不新增 BO** → 无需 `permissions`、`number_sequences`、`doc_flow`、`params` 种子，也无新菜单（§14.6/14.7）。
- **不改端口/服务拓扑**；不动 `ports.json`。
- **不新增可写视图字段**（`work_order_cost` 仍只读，§14.8）。

### 16.8 lint 与测试对齐

- 新增引用列必须同时具备 `semantics` + `value_help`/`relations`，否则元数据完备性 lint 报缺（`party_id`、`work_order_operation_id`、`default_*_id` 四类）。
- 新增 `test_schema_enum_consistency` 覆盖：上述 6 处枚举的 YAML `enum_values` 与 DB CHECK 逐值相等（枚举扩展回归的主要防线）。
- 测试入口：`python d:\filework\test.py --failed`（禁 pytest，L1）。

---

## 17. 事务层细化实现方案（T1–T9）

> 前置状态：S1–S10 已完成（YAML delta / `generated_schema.sql` / v395 枚举重建 / v396 种子）。本章只覆盖**服务层与事务层**，按 T1→T9 顺序落地，每步可独立验证。

### 17.1 四种剧本的事务序列

| 剧本 | 事务序列 | 余额终态 |
|---|---|---|
| 正常（发 100 组件，收 10 件成品，单耗 9.5） | `ISSUE_TO_SUBCONTRACTOR 100` → `CONSUME 95`（9.5×10） | 供应商处 5 |
| 余料退回 | 上例 + `RETURN_FROM_SUBCONTRACTOR 5` | 0 |
| 含废品（合格 8 / 工废 1 / 料废 1，单耗 9.5） | `ISSUE 100` → `CONSUME 95` → `SCRAP_AT_SUPPLIER 4` | 1（待退或转超耗） |
| 冲销收货 | 反向 `CONSUME 95` + 反向 `SCRAP`（`reversal_of_transaction_id`） | 回到发料态 |

> 恒等式始终成立：Σ发料 − Σ耗用 − Σ退料 + Σ调整 − Σ报废 = `supplier_custody` 余额（R-OS-12 需按此补报废项，见 17.10）。

### 17.2 T1 移动类型种子（v397，阻塞项）

- 新文件 `meta/migrations/v397__subcontract_transaction_types.py`，结构照 v396：`TRANSACTION_TYPES` 常量 + 幂等 `_do_types`（按 `code` 先查后写）+ `rollback()`（删本迁移自建 4 条）。
- 4 条记录见 §3.9，`sort_order` 70–73，`affects_on_hand=1`。
- 验证：`python d:\filework\test.py --file test_schema_enum_consistency,test_inventory_schema`。

### 17.3 T2 服务骨架

`meta/services/subcontract_service.py`（新建；门面 ≤ 400 行，重活下沉同目录 helper）：

| 方法 | 职责 | 事务边界 |
|---|---|---|
| `create_po_line(operation_id, ...)` | R-OS-02/03/04 + 取价快照 + 建 PO 行 | 单事务 |
| `issue_materials(operation_id, lines)` | R-OS-05/06 + `inventory_issue` + 过账 | 单事务（过账内嵌） |
| `receive_and_consume(receipt_lines)` | 拆行 + `CONSUME`/`SCRAP` + R-OS-07/08 | 单事务 |
| `return_materials(operation_id, lines)` | R-OS-15 + `RETURN_FROM_SUBCONTRACTOR` | 单事务 |
| `reverse_transaction(tx_id)` | R-OS-17 级联冲销 | 单事务 |

硬约束：单表增改走 `ds.insert/ds.update`，跨表/聚集才 `ds.execute`；`qty_*` 只经 `apply_projection` 写（§14.4）；校验一律用事实表聚合，不用投影（SS11）。

### 17.4 T3 发料

1. 读 `work_order_operation`（`is_outside_processing=true`）与 `vendor_account.default_outsourcing_location_id`。
2. 校验：R-OS-02（供应商 active）、R-OS-05（累计发料按 `inventory_transaction` 聚合）、R-OS-06（地点 `party_id` = 计划供应商）。
3. 写 `inventory_issues`（`issue_type='subcontract_issue'`）+ 行（`from_location_id` / `to_location_id` / `work_order_operation_id` / `batch_id`）。
4. 调 `InventoryPostingService.post(entry)`：`transaction_type_code='ISSUE_TO_SUBCONTRACTOR'`、`direction='out'`、`stock_segment_type='supplier_custody'`、`custodian_party_id=party_id`、`owner_party_id=0`、`source_doc_type='inventory_issue'`、`source_event_key='subcontract_issue:{issue_id}'`。
5. 投影 `qty_sent`。

### 17.5 T4 收货 + 回冲

1. 写 `delivery_lines`（`receipt_line` 为视图）：`work_order_operation_id`、`defect_type`、`qty_received`/`qty_rejected`、`putaway_location_id`。
2. 计算 `qty_consume = round(qty_per × qty_good, 4)`（`qty_per` 取 `work_order_component`，`qty_good` 取本次合格量）。
3. 过账 `CONSUME`（out / `supplier_custody` / 同一 `custodian_party_id`），`source_event_key='subcontract_consume:{receipt_line_id}'`（依赖 `uq_inv_tx_source_line` 防重复回冲）。
4. `defect_type != good` 且 `rejection_disposition='scrap'` → 过账 `SCRAP_AT_SUPPLIER`。
5. 事务内校验 R-OS-08（余额 ≥ 0），不满足整单回滚。
6. 投影 `qty_consumed`。

### 17.6 T5/T6 退料与冲销

- 退料：`RETURN_FROM_SUBCONTRACTOR`（in / `supplier_custody`），`source_event_key='subcontract_return:{issue_line_id}:{seq}'`；校验 R-OS-15 与 R-OS-08。
- 冲销：读原事务 → 生成反向事务并写 `reversal_of_transaction_id`；原事务为收货类时，按 `source_event_key` 前缀反查并级联冲销其 `CONSUME`/`SCRAP`；已存在 `vendor_invoice_line` 关联时拒绝（R-OS-17）。

### 17.7 T7 取价

`meta/services/subcontract_pricing_service.py`：`resolve(supplier_party_id, item_id, defect_type, on_date)` → 按 `priority` 命中 `rate_record`；未命中 `defect_type` 回落 `good`；返工未命中返回 0。返回 `{unit_price, rate_record_id, matched_keys, fallback}`，由调用方快照到 PO 行/发票行。

### 17.8 T8 成本视图（P2）

`work_order_cost` 视图：`outsourced_actual_amount = COALESCE(SUM(vil.net_amount), 0)`，`vil` 经 `purchase_order_line.work_order_operation_id = work_order_operation.id` 关联，仅取 `line_type` ∈ {加工费, 扣款}。

### 17.9 T9 测试与门禁

| 测试文件 | 覆盖 |
|---|---|
| `meta/tests/service/test_subcontract_operation.py` | R-OS-01..17 逐条 + 17.1 四剧本余额终态 |
| `meta/tests/service/test_subcontract_pricing.py` | 三档命中 / 缺档回落 / 返工 0 价 |
| `meta/tests/service/test_inventory_posting.py`（补） | custodian 维度过账、余额唯一键、反向冲销 |

门禁：`python d:\filework\test.py --failed` 全绿；`python scripts/sync_schema.py --check --against snapshot` 无漂移。

### 17.10 本期不做（记录以免重复讨论）

- **检验单 / 处置状态机（G6）**：本期以「收货前人工判定 + 填 `defect_type`」替代，P3 建检验批。
- **收货容差（G7）**：`purchase_order_lines` 无 tolerance 列，本期超收一律追加 PO 行，不建容差。
- **责任判定 / 索赔单（G11）**：本期由 `defect_type` 推定责任方（工废=供应商、料废=我方），P3 建索赔单纠正。
- **R-OS-12 报废项**：现式缺 `− Σ报废`，随 T1 一并修订为 `Σ发料 − Σ耗用 − Σ退料 − Σ报废 + Σ调整 = 余额`。
