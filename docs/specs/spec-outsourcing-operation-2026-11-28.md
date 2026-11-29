# 工序委外（工序外协）实现规格

> v1.15 · 2026-11-29 · 性质：实现规格（本文为准）
> 变更：v1.1 主数据实现方案（§15）；v1.2 第二轮单一事实（§2.3 SS13–SS18）与元数据模型驱动符合性（§16）；v1.3 事务层审视（SS19–SS24、§3.9 移动类型、R-OS-15..17、§6.1 两段式回冲、§17 细化实现方案）；v1.4 检验单与收货容差提前落地（§18、R-OS-18..20）；v1.5 对 §18 做单一事实审视（SS25–SS31），修正结算量基数、幂等键前缀、容差基数与参数维度；v1.6 依据 [头部产品对标研究](file:///d:/filework/excel-to-diagram/docs/research/head-products-quality-claim-rework-2026-11-28.md) 补 SS32–SS34、§4.3（三档价公式与符号约定）与 §19（责任判定 / 索赔单 / 返工计价），仅定口径，不改代码与 schema；v1.7 实现状态对账（§20 GAP-01..15 / S-01..06 / R-OS-23..26），统一 R-OS-17 错误码与「有效发票」解锁口径，补 OQ-7/OQ-8；v1.8 数量投影通用化设计（§21 `aggregate_projection`），§14 第 5 条为其入口；v1.9 边表/单据复用边界（§22），修正 R-OS-25 原因承载列；v1.10 汇总视图通用化提案与三机制分工（§23），结论为**不新增 `summary_view`**；v1.11 补 §23.6–23.12（声明式汇总的自动化缺口与「自然具备」三处改造）；v1.12 补 §23.13（两层模型结论）并把 `computed` 的过滤边界放宽到单表 AND 谓词（=、!=、>、>=、<、<=、like）；v1.13 关闭 §20 P2 余项：GAP-11 供应商处盘盈盘亏（§22 方案 A 落地 + v402 移动类型）、GAP-13 拒收倒冲门禁（R-OS-26）、GAP-14 超耗扣款负向发票行（R-OS-16）、GAP-02 委外收货行接入发票匹配与 R-OS-09 价格校验；v1.14 执行面落地设计（§24 头部产品对标、§25 动作声明化 / 只读视图 / 守卫 / 测试，新增 GAP-16..GAP-21），并订正三处口径：R-OS-16 超耗基数含「已报废」、R-OS-14 错误码统一为 `LOCATION_PARTY_INVALID`、GAP-12 方法名订正为 `reconcile_custody`；v1.15 对执行面做单一事实审视（§2.3 SS35–SS44、§26 实施细化），据此订正 §25.3 参数注入边界与动作挂载对象、§25.5 守卫落地机制（拦截器 + 声明式校验，不新建 guards 模块）、§25.6/25.7 验证口径，并新增 P4-0 前置收敛段
> 上游：[采购订单对象模型](file:///d:/filework/excel-to-diagram/docs/specs/spec-purchase-order-object-model-2026-11-01.md)（D-PO-16）· [工艺路线/流程制造对标](file:///d:/filework/excel-to-diagram/docs/specs/spec-routing-process-manufacturing-benchmark-2026-11-01.md)（§57 外协工序口径）· [MES 主数据规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-mes-masterdata-2026-11-24.md)
> 范围：整单委外之外的**工序级委外**（把制造/维修工单的某几道工序外发给供应商加工，本厂供料，付加工费）。
> 原则：不新建委外单据对象（保持 D-PO-16）；能扩展现有对象就不建新表；不引入第二套库存组织。

---

## 0. 结论与影响面

| 类别 | 数量 | 对象 |
|---|---|---|
| 扩展 | 11 | `purchase_order_line`、`work_order_operation`、`work_order_component`、`inventory_transaction`、`inventory_balance`、`location`、`inventory_issue`、`inventory_issue_line`、`receipt_line`、`work_definition_operation`、`vendor_account` |
| 复用（不新建） | 14 | `purchase_order`、`work_order`（仅枚举 + 既有 `source_demand_*`）、`party`、`vendor_invoice` / `vendor_invoice_line`、`rate_table` / `rate_record` / `key_schema` / `rate_type`、`tasks`（工序状态唯一真源）、`rejection_reason_code` / `rejection_disposition`（缺陷原因与处置）、`inspection` / `inspection_line`（P0 质检，v1.4 判定载体）、`control_parameter_def` / `control_parameter_value`（v1.4 收货容差参数） |
| 明确不建 | 8 | 委外工序单（Outside Processing Order）、委外用料清单（Subcontract BOM）、虚拟库存组织、供应商寄存仓（Warehouse-as-location）、索赔单（Claim，本期不建；P3 形态见 §19.2，不另建账务通道）、返工工单专用对象/字段、供应商工序能力表（`supplier_operation`）、货源清单（Source List） |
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
- **档位 ≠ 责任**：`defect_type` 只决定取哪一档价，责任归属是派生判断（§19.1），不落收货行列。
- **三档价 = 逐行「到货量 × 该档应付单价」**，价目表存的是单价而非扣款率；与金蝶扣款公式的换算见 §4.3。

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

第四轮审视针对 **§18（G6 检验单 / G7 收货容差）新增方案**，SS25–SS31：

| # | 冲突 | 裁定（唯一真源） |
|---|---|---|
| SS25 | 结算量有三个候选：`arrived_qty`、净收、`inspection` 合格数 | 结算量按行计算：`arrived_qty × 该行 defect_type 档位价`，且仅当该行 UD 终态 ∈ {`accept`,`use_as_is`,`scrap`}；净收只用于回冲 / 容差 / 库存；检验样本的合格 / 不合格数不参与结算，也不回写收货行 |
| SS26 | 同一行既有 `defect_type`（档位）又有 `qty_rejected`（数量），可推出两套计价量 | 一行一档位：`defect_type != 'good'` 时 `arrived_qty == qty_rejected`（整行判废）；让步接收 = `defect_type='good'` + `rejection_disposition='concession'`；禁止 good 行同时 `qty_rejected>0`。判退 / 返修行档位不变，但结算量为 0（由 R-OS-18 门禁决定，不由档位决定） |
| SS27 | 建检幂等键 `receipt_line:{line_id}` 同时落在 `receipt_lines` 与 `delivery_lines` 两个 id 空间，会串单 | 委外收货行使用独立前缀 `subcontract_receipt_line:{delivery_line_id}`；禁止裸用 `line_id` 拼键 |
| SS28 | 容差基数有三个候选：`delivery_lines.planned_qty`（当前被落成实收量）、`work_order_operation.qty_subcontracted`、`purchase_order_lines.qty` | 唯一基数 = `purchase_order_lines.qty`；**禁止**用 `delivery_lines.planned_qty`（委外收货把它写成实收量，用作基数会使容差恒成立）；累计净收按 `delivery_lines.order_line_id` 聚合，排除冲销 / 红字行 |
| SS29 | 容差参数维度是 `org_id + document_type_id`，但 `_create_delivery` 未写 `document_type_id`（落库为 NULL） | 委外收货头必须写入 `document_type_id`，否则按单据类型配置的容差永远取不到（静默 0%）；未配置时仍回落 0%，与现状一致 |
| SS30 | `defect_type` / `rejection_disposition` 有两个写入口（收货人工 + UD） | 有检验单：人工值只是初值，**UD 是唯一终态写者**；无检验单（免检）：人工值即终值，UD 不得介入。二者按「是否存在检验单」互斥，不并存 |
| SS31 | 建检要求批次或序列落点；`inspection_required=1` 但非批次物料被静默跳过，R-OS-18 门禁随之失效 | 建检与门禁同生共死：**无检验单 ⇒ 视为免检，直接可结算**；`inspection_required=1` 且无批次 / 序列落点时按 `no_plan_policy` 显式处理（block 报错或 skip 记日志），禁止静默产生「永远冻结」的收货行 |

第五轮审视针对 **责任判定 / 索赔单 / 返工计价（P3）**，SS32–SS34（口径细化见 §19）：

| # | 冲突 | 裁定（唯一真源） |
|---|---|---|
| SS32 | `defect_type` 同时被当作「价格档位」与「责任认定」，客户会误以为系统已定责 | **档位 ≠ 责任**：`defect_type` 唯一职责是选价档；责任方按 `process_defect→供应商`、`material_defect→我方` 派生，仅用于报表与索赔依据；争议走 MRB，**不新增 `responsibility` 列、不改 `defect_type`** |
| SS33 | 三档价有两种数学表达：金蝶「合格×合格价 − 工废×工废价 + 料废×料废价」vs 本项目「到货量 × 档位价」 | 唯一口径 = 逐行「`arrived_qty` × 该档**应付单价**」（§4.3）；`rate_records.rate` 只存单价，禁止填扣款率；符号关系 `P_process ≤ P_good` 在价目表保存期校验，R-OS-09 只复核单价一致性；**责任映射不参与计价** |
| SS34 | 返工「默认 0 价、有价目表才计价」把「缺价」隐式解释为「供应商责任 + 免费」 | 返工 PO 行必须显式带责任方 `rework_responsibility ∈ {supplier, internal, customer}`（P3 新增列，唯一真源）；只有 `supplier` 才允许 0 价，其余责任缺价报 `OS_PRICE_MISSING`（R-OS-21/§19.3）。**禁止**把责任塞进 `price_trace`（该字段语义 = 取价轨迹，R-PO-18 已要求非 manual 必填） |

第六轮审视针对 **执行面（P4：动作 / 视图 / 守卫）**，SS35–SS44（证据与实施步骤见 §26，本节只定裁定）：

| # | 冲突 | 裁定（唯一真源） |
|---|---|---|
| SS35 | 同一「保管净额」有 5 处实现：`operation_custody_net`（按 `source_doc_type='work_order_operation'` 归属）、`work_order_custody_net`（按 `source_line_id ∈ work_order_components` 归属）、`operation_custody_breakdown`、`reconcile_custody`、`_custody_balance` | 唯一事实查询 = `custody_facts(scope)`，一次产出五分量（发料 / 耗用 / 退料 / 报废 / 调整）+ 净额；工序级、工单级、分组级只是 scope 不同。工单级 = Σ 工序级（含调整），**禁止**另写归属 SQL |
| SS36 | 调整量符号两处表述相反：`operation_custody_net` 注释写「+ Σ调整」，代码为 `- adjust`；`operation_custody_breakdown` 注释写「净出库，已在净额中扣减」 | `adjusted_qty` 唯一语义 = **净出库**（盘亏 − 盘盈）；净额公式统一写 `发料 − 耗用 − 退料 − 报废 − 调整`，三处注释同式 |
| SS37 | 「发料量」被两处都叫 `issued`：`_assert_issue_limit` 的 `issued` = 净发料（发料上限口径），`resolve_over_issue` 的 `issued` = 超耗基数项 | 两名两义：`net_issued_qty`（R-OS-05 上限口径，不减耗用/退料/报废、不加调整）与 `over_issue_qty`（R-OS-16 超耗口径）；超耗唯一实现 = `resolve_over_issue`，扣款行只消费其结果 |
| SS38 | 到货净收两处实现：`computation_service._compute_subcontract_progress` 内联 `SUM(arrived_qty − rejected_qty)`，注释自述「与 `_received_net_qty` 一致」 | 净收唯一定义 = `_received_net_qty`；进度计算改调同一 helper，**禁止**再内联 SQL；V-3 只读 computed 字段，API 不重算 |
| SS39 | 进度枚举三处字面量：服务分支（真源）、`work_order_operation.yaml` 头注、`ui_actions.visible_when` | 枚举唯一真源 = 服务常量 `SUBCONTRACT_PROGRESS_STATES`（有序元组）；YAML 只引用；lint 断言 YAML 出现的状态名 ⊆ 常量集 |
| SS40 | 权限码 5 处声明：`authorization.permissions`、`actions[].authorization.permission`、`action_runtime[].permission`、`ui_actions[].permission`、菜单 `required_permissions` | 唯一登记处 = BO YAML 顶层 `authorization.permissions`；其余只引用；菜单由 YAML `ui` 声明驱动，脚本不手写字面量；lint 断言引用 ⊆ 清单 |
| SS41 | 守卫机制选型：新建 `subcontract_guards.py` + YAML `triggers`（原 §25.5）vs 既有拦截器链 | 跨表/依赖事实的守卫（G1/G2）用**单个 `SubcontractGuardInterceptor`** 注册于 `app_builder`（优先级 52，早于持久化 95）；同对象同行校验（G3）用声明式 `validation` 规则（`disposition: block`）；**不新建 guards 模块、不扩展 `rules[].triggers` 语义**（该字段只服务 `state_transition`） |
| SS42 | 动作参数注入的声明写法超出运行时能力：`receipt_lines[{work_order_operation_id: {id}, ...}]` 无法解析 | `arg_map` 只允许顶层整串占位（`{id}` / `{actor}` / `{run_as}` / `{params.x}`），其余原样透传；收货物料行改由服务统一回填/校验工序归属（缺省取 `operation_id`，冲突报 `OS_OPERATION_MISMATCH`）；**禁止**在声明层加第二套模板渲染 |
| SS43 | 动作挂载对象与事实主体不一致：`reverse` 挂工序但以事务为键；`create_po_line` 挂尚不存在的 PO 行（取不到 `{id}`） | 动作挂「请求体里已存在的对象」：`reverse` 保留挂工序并加 `expect_operation_id` 校验；`create_po_line` 改挂 `purchase_order`（`po_id={id}`）；`over_issue_deduction` 挂 `vendor_invoice`（`operation_id={params.operation_id}`） |
| SS44 | 幂等验证点选错：验收以 HTTP 409 断言「不重复过账」，而失败统一映射 400/403/404，重复提交实际撞 DB 唯一键 | 事实唯一性以 DB 为准：T4 断言「`success=false` 且 `error_code` ∈ 声明集」+「`inventory_transactions` 计数不增」；**不绑定 HTTP 409** |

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

不改 `subcontract_fee_basis`（`per_unit` / `per_batch` 继续沿用，`operation` 场景两者都允许）；P3 返工追加 `per_hour` 见 §19.3。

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

### 4.3 三档价的计价公式与符号约定（SS33）

唯一口径 = **逐行「到货量 × 该行档位应付单价」求和**（与 §11 验收第 4 条一致）：

```
应付加工费(某工序) = Σ 行( arrived_qty × unit_price(行.defect_type) )
```

- `unit_price(档位)` 是**该档实际应付单价**，不是扣款率、不是与合格价的差额。
- 与金蝶「合格×合格价 − 工废×工废价 + 料废×料废价」的等价关系：令 `P_good` = 合同合格单价，则 `P_process = −工废扣款单价`、`P_material = +料废赔偿单价`。因此工废档通常为 0 或负值，料废档可正可负——具体净额由合同对该档的约定决定，**不表示责任归属**。
- **禁止**把「扣款率（%）」直接录入 `rate_records.rate`：`rate_type=subcontract_processing_fee` 的 `calc_type='fixed'`，`rate` 语义就是单价。合同以扣款率约定时，P2 初始化价目表须先换算成单价（如 `P_process = P_good × (1 − 工废扣款率)`）再落库，换算依据留在 `rate_record` 描述/附件。
- **责任不参与计价**：结算只认 `defect_type` 命中档的应付单价；责任映射（§19.1）只用于责任报表与索赔发起。因此 `material_defect` 档位价为负 ≠「料废由供应商赔」，它只表示「该合同约定料废行净应付为负」，两个事实不得互相推导。
- 符号校验（双层，P2）：价目表保存期校验 `process_defect` 档位价 ≤ `good` 档位价（主数据校验）；结算期 R-OS-09 只复核「`unit_price` = 命中档位价」。缺档仍回落 `good` 价（§17.7）。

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

原工单发现外协不良 → 新建工单（`source_demand_type='rework'`、`source_demand_id=原单`）→ 仅含返工工序与返工品组件 → 重新生成 PO 行（若是供应商责任，按 §19.3 责任开关定价：原供应商返工置 0 价，我方/第三方返工走 `rework` 索赔）。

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
| R-OS-12 | 对账恒等式：Σ发料 − Σ耗用 − Σ退料 − Σ报废 − Σ调整 = 供应商处库存余额（`adjust` = 净出库 = 盘亏 − 盘盈；与 R-OS-24 同一公式，仅 scope 不同） | `OS_CUSTODY_RECONCILE_FAIL` |
| R-OS-13 | 返工单 `source_demand_type='rework'` 时 `source_demand_id` 必须指向非自身工单且不得成环 | `OS_REWORK_CYCLE` |
| R-OS-14 | `location_type='supplier_site'` 必须 `party_id` 非空；其他类型 `party_id` 必须为空 | `LOCATION_PARTY_INVALID` |
| R-OS-15 | 余料退回必须落 `RETURN_FROM_SUBCONTRACTOR` 事务（`supplier_custody` 入本厂），且退料量 ≤ 发料量 − 已耗用量 − 已报废量；禁止直接减投影 | `OS_RETURN_EXCEEDS_BALANCE` |
| R-OS-16 | 补料与超耗互斥：`over_issue_task_id` 非空的数量计入发料上限、不参与超耗扣款；超耗基数 = 实发 − 理论耗用 − 已退料 − 已报废（报废已在库存侧计入损失，不得重复计入超耗），同一数量不得同时出现在两处 | `OS_OVERISSUE_DOUBLE_COUNT` |
| R-OS-17 | 冲销只允许按原凭证生成反向事务（`reversal_of_transaction_id` 唯一，冲销分录不可再冲销）；冲销收货必须联动冲销其 `CONSUME`/`SCRAP_AT_SUPPLIER` 子事务；**仅当收货行存在「有效」发票行（所属发票状态非 `cancelled`/红冲）时拒绝**，发票作废或红冲后自动解锁 | `OS_TX_NOT_FOUND` / `OS_TX_IS_REVERSAL` / `OS_INVOICE_LINKED` |
| R-OS-18 | 结算前置：收货行存在检验单时必须 UD 终态为 `accept`/`use_as_is`/`scrap` 才可计结算量；`pending_mrb`/`return`/`rework` 不计价（§18.2） | `OS_SETTLE_INSPECTION_PENDING` |
| R-OS-19 | UD 回写单向且锁定：`defect_type`/`rejection_disposition` 只能由 UD 写一次（撤销 UD 后重写）；免检行沿用收货人工填写值（§18.2） | `OS_RECEIPT_QUALITY_DECIDED` |
| R-OS-20 | 委外收货沿用 R-RC-5 与 `receipt_over_tolerance_percent`：累计净收 ≤ `promised_qty × (1 + 容差)`；判退量不占额度；超限只可追加 PO 行或改计划量（§18.3） | `RC_OVER_RECEIPT` |
| R-OS-21 | **P3** 返工 PO 行必须带责任方 `rework_responsibility`；`supplier` 才允许 0 价，其余责任缺价拒绝（规则文本真源 = §19.3） | `OS_REWORK_RESPONSIBILITY_REQUIRED` / `OS_PRICE_MISSING` |
| R-OS-22 | **P3** 索赔单幂等与开票上限：来源行 + `claim_type` 唯一；累计负向发票金额 ≤ 索赔金额（规则文本真源 = §19.2） | `OS_CLAIM_DUPLICATE` / `OS_CLAIM_OVER_INVOICED` |
| R-OS-23 | 委外 PO 行关闭/取消**不单独校验库存净额**：`inventory_transactions` 的耗用/退料只归集到 `work_order_component`，无法精确归属到单张 PO 行（多行共用组件与供应商地点）。行级不做近似校验，统一由 R-OS-24 在工单关闭时执行 | —（不新增错误码） |
| R-OS-24 | 工单关闭前，**工单级**委外事实净额必须为 0：净额 = 发料净额（`ISSUE_TO_SUBCONTRACTOR`）− 耗用（`CONSUME`）− 报废（`SCRAP`）− 退料（`supplier_custody` 的 `TRANSFER_OUT`）− 调整（净出库）；与 R-OS-12 同一公式，**工单级 = Σ 工序级**，禁止另写归属；差异只能先经退料（R-OS-15）或超耗核销（R-OS-16）清零 | `OS_WO_CLOSE_CUSTODY_BALANCE` |
| R-OS-25 | 供应商处库存调整（损坏/盘亏/盘盈）必须落 `adjustment` 事务（`stock_segment_type='supplier_custody'`、`custodian_party_id>0`）并**回指调整单**（`source_doc_type='inventory_issue'`、`issue_type='subcontract_issue'`）；原因必填于 `inventory_issues.remark`（`inventory_transactions` 无原因列）。禁止直接改投影或余额 | `OS_CUSTODY_ADJUST_INVALID` |
| R-OS-26 | 委外拒收（`rejection_disposition='return_to_supplier'`）的退货过账必须反向倒冲原收货行对应的 `CONSUME`/`SCRAP_AT_SUPPLIER` 子事务；未倒冲的拒收行禁止结算 | `OS_REJECT_NOT_REVERSED` |
| R-OS-27 | 动作入口的工序归属唯一：以挂载对象 `{id}` 为准；请求行内显式给出 `work_order_operation_id` 时必须与之一致，冲销事务必须属于该工序 | `OS_OPERATION_MISMATCH` / `OS_TRANSACTION_NOT_IN_OPERATION` |

---

## 8. 异常流

| 场景 | 处理 |
|---|---|
| 发料后发现数量错 | 不允许改已过账发料 → 反向发料（红字 `subcontract_issue`）后重新发料 |
| 供应商处材料损坏 | 库存调整：`adjustment` 从 `supplier_custody` 减（判据与承载见 R-OS-25），成本计入工单；若供应商责任，另出扣款行 |
| 料废 / 工废 | 收货行 `defect_type` 区分（只决定**加工费档位**）；材料损失侧记 `SCRAP_AT_SUPPLIER` 事务并计入工单；材料赔款另出扣款行；责任归属是派生视图，映射口径唯一真源在 §19.1（不由 `defect_type` 直接推定金额） |
| 余料退回 | 实发 − 理论耗用 − 报废 > 0 且实物退回：生成 `RETURN_FROM_SUBCONTRACTOR`（R-OS-15），回填 `qty_returned`；未退回的差额按超耗扣款处理，二者不得重复 |
| 超耗 | 实发 > 理论耗用且未退回：超耗部分出负向发票行（按材料成本，与 `subcontract_fee_basis` 无关）；与料废赔款互斥（R-OS-16），同期记 `deviation_reason` |
| 供应商拒收/退回 | `receipt_line.qty_rejected` + `rejection_disposition=return_to_supplier`，退货收货单（红字）过账时按 R-OS-26 反向倒冲组件；判退量不占超收容差（§18.3） |
| 超收 | 累计净收 ≤ `promised_qty × (1 + receipt_over_tolerance_percent)`；超限拒绝（`RC_OVER_RECEIPT`），放行只能追加 PO 行或改计划量（R-OS-20） |
| 质检判退 / 报废 | UD 只回写 `defect_type` 与 `rejection_disposition`，不改数量；未 UD 或非 `accept`/`use_as_is`/`scrap` 不计结算量（R-OS-18） |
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
| P2 | 三档价目表（`rate_table.type=subcontract` + `rate_type=subcontract_processing_fee`，`defect_type` 作为 `rate_record.keys` 维度）+ 取价服务 + 发票价格校验（R-OS-09）；超耗扣款行；`work_order_cost` 视图改造；**实现状态对账的 P2 项**：GAP-02/07/09/11/13/14，落地 R-OS-23/24/25/26 | P1.5 |
| P3 | R-OS-10..12 对账报表；返工（`source_demand_type='rework'`）+ `subcontract_rework_fee` 价目表 + 责任开关（§19.3）；检验单与处置状态机（G6）；责任判定/索赔单（G11，复用 case 体系，仅配置 + 1 列，方案见 §19）；供应商处库存账龄（G15） | P2 |
| P4（执行面落地） | **动作声明化**（`actions` / `action_runtime` / `ui_actions`，GAP-16）；只读查询 API 与四个视图（GAP-17）；R-OS-01/10/14 三条守卫 + R-OS-02 下达校验（GAP-18）；R-OS-16 双计门禁 + R-OS-12 严格校验（GAP-19）；零测试错误码补齐 + 动作契约测试（GAP-20/21）。**前端零新增页面框架**：复用通用动作运行时与既有 BO 列表页，方案见 §25 | P3 |
| 不做 | 独立委外工序单、委外用料清单对象、虚拟库存组织、供应商寄存仓实体、工序转移单 | — |

---

## 11. 验收标准

1. 下达含外协工序的生产工单，工序自动带 `is_outside_processing=true` 与供应商；未指定供应商时报 `OS_SUPPLIER_REQUIRED`。
2. 一工序生成 1 张 `subcontract` PO 行，`component_issue_required=false`；重复生成报 `OS_OPEN_PO_EXISTS`。
3. 委外发料过账后：`inventory_transaction.stock_segment_type='supplier_custody'`、`custodian_party_id=供应商`、本组织可用库存减少、供应商处余额增加。
4. 收货三行（合格 8 / 工废 1 / 料废 1）：供应商处余额按理论耗用清零；发票按三档价计算，合计 = 8×P_good + 1×P_process + 1×P_material。
5. 超发 1 件超出容差时报 `OS_ISSUE_OVER_LIMIT`。
6. 取消工序时供应商处余额非 0 报 `OS_CANCEL_HAS_CUSTODY_BALANCE`（P3，见 GAP-08）。
7. 对账恒等式成立（R-OS-12，P3 提供校验/报表，见 GAP-12）：任意时点 Σ发料 − Σ耗用 − Σ退料 − Σ报废 − Σ调整 = 供应商处余额（`调整` = 净出库）。
8. 返工单 `source_demand_type='rework'` + `source_demand_id` 指向原单，工序可再次委外，且不复用原 PO 行。
9. 全量回归：`python d:\filework\test.py --failed` 与新增 `meta/tests/` 用例全绿。
10. 主数据：新建 `supplier_site` 地点并配置为供应商默认委外地点后，工序下达工单、建 PO 行、发料全链路无需手工选地点；地点 `party_id` 与供应商不一致时保存报 `LOCATION_PARTY_INVALID`。
11. 主数据：外协工序未配默认委外商时，工艺路线可保存（lint 警告）但工单下达报 `OS_SUPPLIER_REQUIRED`。
12. 元数据：`schema_sync_guard` 对全部新增列/索引重建无漂移；6 处枚举的 YAML `enum_values` 与 DB CHECK 逐值一致；`rates`/`location`/`vendor_account` 的选择器能按 §16.3 过滤（停用供应商不出现）。
13. 执行面：工序详情可直接发起发料 / 收货 / 退料 / 调整 / 冲销，返回 2xx 且带单据号（`SCO` / `SCA` / `subcontract_receipt`）；同参重复提交不重复过账（幂等或明确 409），无权限时报 403（GAP-16）。
14. 视图：供应商处库存、委外执行监控、委外事务凭证三个视图可查询且口径与事实表一致；`reconcile_custody(strict=True)` 差异超容差报 `OS_CUSTODY_RECONCILE_FAIL`（GAP-17/19）。
15. 守卫：`supplier_site` 缺 `party_id` 或非该类型带 `party_id` 时保存报 `LOCATION_PARTY_INVALID`；已发料行改量报 `OS_ISSUE_IMMUTABLE`；工单侧回写源表外协标识报 `OS_SOURCE_FLAG_READONLY`（GAP-18）。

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
| OQ-3 | 料废材料损失的责任分摊比例是否需要主数据 | P2 先按「供应商责任 100% / 非责任 0%」二值；比例化 P3。责任认定口径见 §19.1（档位只是默认映射，可被 MRB 推翻，且不参与计价） | 结算精度 |
| OQ-6 | 返工工艺清单与 `rejection_reason_code` 的映射如何承载 | P3 二选一：`rejection_reason_code` 增 json 映射列，或新增「缺陷→返工工艺」关系表；本期只要求清单来自主数据（§19.3） | G11 返工可执行性 |
| OQ-4 | 委外价目表是否按 `org_id` 隔离 | 是（`rate_table.owner_org_id` 已有），跨组织共享走总部表 | 多组织 |
| OQ-5 | 返工是否允许跨供应商 | 允许（返工单重新指定供应商），不做供应商锁定 | 流程 |
| OQ-7 | 委外数量变更（工艺/ECN 改量）如何承载 | P2 先「关闭原行 + 新建行」，不做行改量；若需原地改量，另立子项（S-03/§20.5） | 流程 |
| OQ-8 | 同供应商连续外协工序的材料能否直接转移 | P2 先「退回本厂再发出」（余额清晰、对账简单）；直转另立子项（S-04/§20.5） | 流程/库存 |

---

## 14. 元数据实现约定

1. **YAML 优先**：全部 delta 落在 `meta/schemas/*.yaml`，DDL 由 `schema_generator.py` 推导，**不为「加列/加索引/建视图」手写 DDL**。唯一例外见 §16.4：存量表的枚举 CHECK 扩展无法由 `sync_schema --apply` 修复（`rebuild_table_with_checks` 对已有 CHECK 一律跳过），必须配一条版本化迁移重建约束。
2. **布尔命名**：`is_outside_processing`；`custodian_party_id` 用 `default: 0`（0 哨兵），避免 SQLite NULL 索引问题。
3. **枚举扩展**：新增枚举值只能追加在末尾，不改既有值名（`stock_segment_type` / `location_type` / `issue_type` / `subcontract_scope` / `source_demand_type` / `rate_table.type`），且 YAML 与迁移必须同批提交（§16.4）。
4. **投影字段**：`qty_subcontracted` / `qty_sent` / `qty_consumed` 标记 `readonly_always`。数量投影**不走 `status_reducers` 框架**——该框架的 reducer 只做「子表状态集合 → 父表状态」归约，不支持数值聚合；数量投影口径为：
   - 唯一增量写入口 = `SubcontractService._add_projection()`，禁止绕过它手写 `UPDATE ... qty_*`；
   - 可全量重算处一律全量重算（`_recalc_operation`、冲销后的 `_refresh_projections_after_reversal`），以事实表净额覆盖，保证可自愈；
   - 新增数量投影必须同时提供全量重算路径，不得只做增量。
   **投影不得作为校验依据**：R-OS-05/07/08/09/12 一律以事实表（`inventory_transaction`、`purchase_order_line`、`receipt_line`）在事务内聚合计算，投影只用于展示。
5. **数量投影通用化（P3，见 §21）**：数量投影的「聚合 + 回写」由内核 `aggregate_projection` 承担，「事实 → 父键」的归集由领域命名单元 `stream` 承担。§21 落地前，维持第 4 条现状（`_add_projection` 增量 + `_recalc_operation` 全量重算），不得另起写法；**§21 落地后，覆盖写取代 `_add_projection` 的增量写，两者不得并存**。
5. **服务分层**：新建 `meta/services/subcontract_service.py`（工序委外编排：建 PO 行 / 发料 / 收货 / 回冲）与 `meta/services/subcontract_pricing_service.py`（取价）；库存事实只经 `InventoryPostingService.post` 写。
6. **菜单**：不新增菜单。委外 PO 行在采购订单行列表按 `subcontract_scope` 过滤；工序委外进度作为 `work_order_operation` 的详情分区（`ui_view_config` 关联分区），不建独立列表页。
7. **权限**：复用 `purchase_order:*` 与 `work_order:*`；发料复用 `inventory_issue:issue`。
8. **只读视图**：`work_order_cost` 是视图不是表，任何「成本写入」表述一律改为「改视图聚合口径」；本期不在其上新增可写列。
9. **等价约束（SS8/SS10）**：`stock_segment_type='supplier_custody'` ⇔ `custodian_party_id > 0`；`supplier_consignment`（供应商寄售，方向相反：货在本厂由我保管）时 `custodian_party_id` 必须为 0。两条由服务层在过账前强校验，禁止只写一半。`location.party_id` 是主数据归属，`custodian_party_id` 是库存事实，二者不同步回写，只在发料/收货时校验一致。
10. **测试**：`meta/tests/` 新增 `test_subcontract_operation.py`（R-OS-01..20 逐条 + 四剧本余额终态 + 容差三档）、`test_subcontract_pricing.py`（三档价与回落）、`test_subcontract_receipt_quality.py`（§18.2 质检回写与结算门禁）；走 `python d:\filework\test.py --failed`。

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
| R-MD-03 | 供应商停用**不阻断**：停用前返回存量影响清单（开放委外 PO 行 + 供应商处 `supplier_custody` 余额），由人工转单 / 退料（GAP-15 口径：只告警、不改数据） | —（无错误码） |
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

> 恒等式始终成立：Σ发料 − Σ耗用 − Σ退料 − Σ报废 − Σ调整 = `supplier_custody` 余额（`调整` = 净出库 = 盘亏 − 盘盈；R-OS-12 需按此补报废项，见 17.10）。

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

硬约束：单表增改走 `ds.insert/ds.update`，跨表/聚集才 `ds.execute`；`qty_*` 只经 `_add_projection` / `_recalc_operation` 写（§14 第 4 条）；校验一律用事实表聚合，不用投影（SS11）。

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
| `meta/tests/service/test_subcontract_operation.py` | R-OS-01..20 逐条 + 17.1 四剧本余额终态 + 18.3 容差三档 |
| `meta/tests/service/test_subcontract_receipt_quality.py`（v1.4 新增） | 18.2 五种使用决策回写、R-OS-18 结算门禁、R-OS-19 二次手改拒绝 |
| `meta/tests/service/test_subcontract_pricing.py` | 三档命中 / 缺档回落 / 返工 0 价 |
| `meta/tests/service/test_inventory_posting.py`（补） | custodian 维度过账、余额唯一键、反向冲销 |

门禁：`python d:\filework\test.py --failed` 全绿；`python scripts/sync_schema.py --check --against snapshot` 无漂移。

### 17.10 范围外项（本期不做 / v1.4 已提前项）

- **检验单 / 处置状态机（G6）**：**已提前到本期**，方案见 §18.2（复用 P0 `inspection`，不建新对象；UD 只回写档位与处置，数量真源仍是收货行）。
- **收货容差（G7）**：**已提前到本期**，方案见 §18.3（复用 `receipt_over_tolerance_percent`，净收口径，默认 0%，不新增列）。
- **责任判定 / 索赔单（G11）**：本期不建索赔单；责任归属仅为派生视图（映射表唯一真源 = §19.1），**不落收货行列、不参与计价**；P3 形态（依据单 + 负向应付行）与返工责任开关见 §19。
- **R-OS-12 报废项**：现式缺 `− Σ报废`，随 T1 一并修订为 `Σ发料 − Σ耗用 − Σ退料 − Σ报废 − Σ调整 = 余额`（`调整` = 净出库）。

---

## 18. 检验单与收货容差（G6 / G7）实现方案

> v1.4 新增：两项从 P3 提前到本期。结论：**不新增单据对象、不新增表、不新增容差列**，全部落在既有 P0 质检模块与既有收货容差参数上；本 spec 只定接线、口径与门禁。

### 18.1 既有能力盘点（先复用，后新增）

| 能力 | 现成落点 | 现状 |
|---|---|---|
| 检验单对象 | `inspection` / `inspection_line`（`spec-quality-inspection-p0-2026-11-21.md`） | `inspection_type` 已含 `receiving`；`source_doc_type='receipt'` + `source_line_id` 已能回指收货行 |
| 收货建检 | `meta/services/receipt/quality_mixin.py` → `quality_inspection_service.create_from_receipt()` | 收货过账同事务内按 `items.inspection_required` 建单；无落点（服务类物料 / 无批次）跳过 |
| 使用决策（UD） | `meta/services/quality_decision.py` | 处置 `accept` / `use_as_is` / `return` / `scrap` / `rework` / `pending_mrb`；释放类处置驱动批次质量状态 |
| 收货容差 | 控制参数 `receipt_over_tolerance_percent`（`ControlParameterResolver` 按 `org_id + document_type_id` 解析）→ `receipt/line_mixin._tolerance_ratio` → `receipt/posting_mixin` | 默认 0%；**委外收货路径未接** |
| 委外收货 | `meta/services/subcontract_service.py::receive_and_consume` → `_create_delivery_line`（写 `delivery_lines`，即 `receipt_line` 视图底座） | 人工填 `defect_type` / `qty_rejected`，无建检、无容差 |

结论：G6 = 4 处接线 + 2 条规则；G7 = 2 处接线 + 1 条规则。**零 schema 变更、零迁移。**

### 18.2 G6：检验结论 → 结算档位

**执行顺序**（与 §6.1 两段式回冲一致）：

1. 收货过账：`receive_and_consume` 按人工初判数量落 `delivery_lines`（`arrived_qty` / `rejected_qty` / `defect_type`，一行一档位，SS26），组件按**净收**倒冲；
2. 同事务建检：`items.inspection_required=1` 时调用 `create_from_receipt(delivery_id)`，`inspection_type='receiving'`（**不新增枚举**：检验对象仍是收进来的物料，抽样与判定逻辑无差异，差异只在处置与结算档位）；
3. 使用决策：按下表**单向回写**收货行；批次 `stock_status` 流转仍由 P0 质检模块负责，本 spec 不重复实现；
4. 结算：仅 `accept` / `use_as_is` / `scrap` 三种终态可进入结算。

| 质检处置 | `receipt_line.defect_type` | `qty_rejected` | `rejection_disposition` | 结算量（SS25） |
|---|---|---|---|---|
| `accept` | `good` | 不改 | 清空 | `arrived_qty` × `good` 价 |
| `use_as_is`（让步接收） | `good` | 不改 | `concession` | `arrived_qty` × `good` 价（让步不降价，责任另走扣款行） |
| `scrap`（工废 / 料废） | `process_defect` / `material_defect`（UD 入参选定） | 不改 | `scrap` | `arrived_qty` × 对应档位价（整行判废，`arrived_qty == qty_rejected`） |
| `return`（判退） | 原档不变 | 不改 | `return_to_supplier` | 0，且不计入容差额度（净收 = 0） |
| `rework`（返修） | 原档不变 | 不改 | `rework` | 0；按 §6.3 返工后重收 |
| `pending_mrb` | 不写 | 不改 | 不写 | 0（冻结，R-OS-18） |

**行内口径（SS25 / SS26）**：结算量只由「行档位 + UD 终态」决定，与净收**分离**——净收只服务回冲、容差与库存扣减，不再兼作结算基数。一行只允许一个档位：废品必须整行（`defect_type != 'good'` ⇒ `arrived_qty == qty_rejected`），good 行不得同时出现 `qty_rejected > 0`（让步接收用 `good + concession` 表达）；否则同批货会被 good 价与废品价各算一次。

**关键裁定（数量真源）**：`qty_received` / `qty_rejected` 的数量真源**永远是收货行**（仓管收货时填写），UD 只写「档位 + 处置」两个标签，**不回写数量、不重跑组件倒冲**。理由：

- 避免二次倒冲：判退/报废部分在收货时已按 `qty_rejected` 处理，`SCRAP_AT_SUPPLIER` 已按该数量计提；
- 与 SS20 一致（处置是标签，库存事实唯一 = `inventory_transaction`）；
- 判退的实物退回走既有退货收货单（红字），过账时自然反向倒冲，不在 UD 内做库存动作。

**接线点**：

| 文件 | 改动 |
|---|---|
| `meta/services/subcontract_service.py::receive_and_consume` | 建 `delivery_line` 后按 `items.inspection_required` 调 `create_from_receipt(delivery_id, lines=...)`（同事务，失败回滚）；建单即无检验单 ⇒ 按免检处理（SS31） |
| `meta/services/quality_inspection_service.py::create_from_receipt` | 幂等键改用 `subcontract_receipt_line:{delivery_line_id}` 前缀（SS27）；`source_doc_type` 仍写 `receipt`（`source_doc_id=delivery_id`），不改枚举；行由调用方显式传入，不走 `_receipt_rows` |
| `meta/services/quality_decision.py`（UD 入口） | 新增回写方法：按上表写 `defect_type` / `rejection_disposition`，同事务校验 R-OS-19；收货人工填写仅作初值（SS30） |
| 结算侧（`vendor_invoice_line` 创建 / `SubcontractService` 计价入口） | 结算前校验 R-OS-18；未 UD 或非终态抛 `OS_SETTLE_INSPECTION_PENDING` |

**不改**：`inspection_type` 枚举（复用 `receiving`）、`receipt_line` / `delivery_lines` 表结构、批次质量状态流转、检验单建单时机。

### 18.3 G7：收货容差（复用 `receipt_over_tolerance_percent`）

**口径**（与金蝶「合格数 = 接收 + 让步接收」一致，不采用用友「到货 = 实收 + 拒收」）：

```
Σ净收(该 PO 行) ≤ promised_qty × (1 + receipt_over_tolerance_percent / 100)
净收 = qty_received − qty_rejected
promised_qty = purchase_order_lines.qty（SS28）
```

- **基数唯一 = PO 行 `qty`**：禁止用 `delivery_lines.planned_qty`（委外收货当前把它落成实收量，用作基数会让容差恒成立）、禁止用工序 `qty_subcontracted`（计划意图，可被改）；累计净收按 `delivery_lines.order_line_id` 聚合，排除冲销 / 红字行（SS28）；
- 容差基数用**净收**：判退部分不占超收额度，供应商需补交（委外加工损耗 + 判退补交是常态）；
- 参数维度仍为 `org_id + document_type_id`（现有解析器），因此委外收货头必须写入 `document_type_id`，否则按单据类型配置的容差静默失效（SS29）；**不做** PO 行 / 供应商 / 物料级覆盖——逐单放宽走「追加 PO 行」或「改计划量」，保持单一放行路径；
- 默认 0% ⇒ 与现状一致（严格按量，超收追加 PO 行），**零回归**；
- 欠收不设容差：委外欠收由超耗扣款（R-OS-16）+ 部分收货结案（§8）处理，硬约束会阻断合法结案。

**接线点**：

| 文件 | 改动 |
|---|---|
| `meta/services/subcontract_service.py::receive_and_consume` | 建行前取该 PO 行累计净收 + 本次净收比对容差；超限抛 `RC_OVER_RECEIPT`（带 `promised_qty` / `cumulative` / `ratio` 明细） |
| `meta/services/subcontract_service.py::_create_delivery` | 补写 `document_type_id`（SS29），让 `org_id + document_type_id` 维度可配 |
| `meta/core/`（抽公共解析） | 把 `receipt/line_mixin._tolerance_ratio` 的解析逻辑抽成 `resolve_receipt_tolerance_ratio(ds, org_id, document_type_id)`，收货与委外共用，避免两套参数读取 |

### 18.4 测试与验收

| 测试 | 覆盖 |
|---|---|
| `meta/tests/service/test_subcontract_receipt_quality.py`（新增） | 五种 UD 回写（含工废 / 料废各 1）；R-OS-18 未 UD 拒结算；R-OS-19 二次手改报错；good 行 `qty_rejected>0` 被拒（SS26）；同一收货行重复过账不生成第二张检验单（SS27）；非批次物料免检不冻结结算（SS31） |
| `meta/tests/service/test_subcontract_operation.py`（补） | 容差 0% 超收拒绝；10% 内放行；超 10% 拒绝；判退量不占容差；`document_type_id` 维度配置能生效（SS29） |
| `meta/tests/service/test_quality_inspection.py`（补） | `doc_type='subcontract_receipt'` 能建检；免检物料跳过；委外行幂等键不与其他收货行串单（SS27） |

验收：`python d:\filework\test.py --failed` 全绿；`python scripts/sync_schema.py --check --against snapshot` 无新增漂移（本期预期 **0 处 schema 变更**）。

### 18.5 本期仍不做

- 判退自动过账（只生成退货草稿，人工确认）；
- MRB 评审工作流（`pending_mrb` 只冻结，不建评审单）；
- PO 行 / 供应商级容差覆盖与「warn 放行 + override 轨迹」（`asset.production.*` 的 off/warn/block 三态未移植到收货）；
- 供应商质量评分、索赔单（G11）、供应商处库存账龄（G15）。

---

## 19. 责任判定 / 索赔单 / 返工计价（G11 细化，P3）

> v1.6 新增：依据 [头部产品对标研究](file:///d:/filework/excel-to-diagram/docs/research/head-products-quality-claim-rework-2026-11-28.md) 定口径（SAP QM/QM Order、Oracle QM、Siemens Opcenter、Plex、Epicor Kinetic、D365、金蝶云星空、用友 BIP）。
> 性质：**P3 设计口径**，本期不实施（本期仍零 schema 变更）。**P3 也不新建对象**：复用既有 `case` / `case_line` / `case_action` / `case_link` / `case_type`，只需 1–3 行 `case_types` 配置（索赔类型）+ 1 个发票行类型配置（`claim_deduction`）+ 1 个新列 `purchase_order_line.rework_responsibility` + 1 个枚举值（`subcontract_fee_basis=per_hour`）+ 1 个待定项（OQ-6 返工工艺映射形态）。G11 仍在范围外（§17.10）。

### 19.1 责任判定：档位是价格事实，责任是派生判断（SS32）

- `receipt_line.defect_type` 只回答「按哪一档价结算」，**不作为责任认定**，不新增 `responsibility` 列。
- 责任方按「档位 + 举证」派生，仅用于报表分组与生成索赔依据：

| 档位 | 默认责任方 | 依据来源 | 可否推翻 |
|---|---|---|---|
| `good` | — | — | — |
| `process_defect`（工废） | 供应商 | 检验记录 + 缺陷原因（`rejection_reason_code`） | 可（我方图纸 / 材料 / 工艺指令错误） |
| `material_defect`（料废） | 我方 | 本厂供料缺陷 | 可（供应商混料、保管或使用不当） |

- 推翻一律走 MRB：`inspection` 处置 `pending_mrb` → 结论落 `rejection_reason_code` + 附件，**不改 `defect_type`**（改档位只能由 UD 写一次，R-OS-19）。
- 报表口径：责任归属统计 = `defect_type` 默认映射 **减去** MRB 已推翻行；禁止把映射结果持久化到收货行。
- **映射不参与计价**：MRB 推翻只改变「是否发起索赔 + 责任报表」，不改变 `defect_type` 与结算金额。若商务上确需调价，只能在 UD 定档前重判，或事后用贷项/借项调整，禁止改收货行历史。

### 19.2 索赔单：依据单 + 负向凭证，不新造账务通道

**结论：本期不需要；P3 也**不新建对象**——复用既有 `case` 案件体系，只加 1 行 `case_types` 配置。**

既有能力（已实现，无需新表）：`case`（头，含 `case_no`/`currency`/`total_qty`/`total_amount`/`stage`/`liability_party_type`/`liability_party_id`/`resolution_note`/`close_code`）、`case_line`（行，含 `source_line_type`/`source_line_id`/`item_id`/`uom_id`/`qty_affected`/`amount`/`currency`/`defect_code`）、`case_action`（处置动作，含 `action_code`/`status`/`amount`/`external_ref`/责任方枚举）、`case_link`（关联，`relation` 已含 `claim: 索赔`、`finance_document: 财务凭证`）、`case_type`（类型配置，含 `liability_mode`/`liability_party_types`/`approval_rules`/`workflow_key`/`stages`/`allowed_action_codes`），以及内置执行器 `credit_only`（只写 `case_links(relation='finance_document')`，不动库存，需 `external_ref`）。

建单判断（满足任一才建案，否则直接走负向发票行）：

| 场景 | 处理 |
|---|---|
| 单行、金额当期确认、随发票直接扣款 | **不开案**：`vendor_invoice`(`direction=-1`) + 行 `line_type_id=索赔扣款` + `description` 标注来源行，`price_trace` 记 `source_line_id`（本期能力已覆盖） |
| 多收货行 / 多缺陷汇总、需跨部门会签、需挂 8D/SCAR、索赔先成立后分期开票 | **开案**：`case`（`case_type_code` = 索赔类型）+ `case_line`，审批通过后才生成负向发票行 |
| 仅内部责任认定、无对外扣款 | 不开案、不开票：只走 §19.1 责任报表 |

**19.2.1 与既有 case 体系的映射（零新表）**

| 原设想的索赔字段 | 落既有字段 | 说明 |
|---|---|---|
| 索赔单号 | `case.case_no` | 走既有 `CASE_NO` 序列，创建即分配 |
| `claim_type` | `case.case_type_code` | 建议 3 个类型：`SUPPLIER_CLAIM_QUALITY` / `SUPPLIER_CLAIM_OVERUSE` / `SUPPLIER_CLAIM_REWORK`，**一单一型由类型天然保证**；也可 1 类型 + `reason_enum_type_id` 区分 |
| 供应商 | `case.liability_party_type='supplier'` + `liability_party_id` | `case_type.liability_mode='required'` 时 lint L6 强制必填 |
| 币种 / 总金额 | `case.currency` / `case.total_amount` | 由 `case_line.amount` 汇总，派生只读 |
| 已开票金额 | 派生：Σ `case_link(relation='finance_document')` 对应发票行金额 | **不新增列**；也可用 `case_action.amount`（已执行）合计 |
| `status` | `case.status` + `case.stage` | 见 19.2.2 |
| `external_ref`（8D/SCAR） | `case_action.external_ref`（`credit_only` 必填）+ `case_type.workflow_key` | 8D/CAPA 任务由既有 workflow 引擎生成 |
| `resolution_note` | `case.resolution_note` | 既有字段 |
| 行：来源 | `case_line.source_line_type` + `source_line_id` | **已是行级 id**，覆盖收货行 / 超耗事实 / 返工工单 |
| 行：数量 / 单位 / 金额 | `case_line.qty_affected` / `uom_id` / `amount` | 无独立 `price` 列：单价由 `amount ÷ qty_affected` 派生，或从来源行取，不落库 |
| 行：缺陷说明 | `case_line.defect_code` / `defect_text` | 取值 `case_types.defect_enum_type_id` 的枚举 |

- 幂等：`case(source_object_type, source_object_id, case_type_code)` 应用层唯一校验（重复开案返回既有 `case_no`，`OS_CLAIM_DUPLICATE`）；若需 DB 级兜底，P3 评估加 partial unique index（`cancelled` 不占位）。
- **`case_type` 配置 1 行即可**（以 `SUPPLIER_CLAIM_QUALITY` 为例）：`domain='quality'`、`source_object_types=['receipt_line','work_order']`、`liability_mode='required'`、`liability_party_types=['supplier']`、`allowed_action_codes=['accept','credit_only','verification']`、`approval_rules=[{"action_code":"credit_only","min_amount":500}]`、`workflow_key='8D'`（可空）、`due_days`/`action_due_days`/`verification_days`、`close_evidence_required=1`。
- 新增对象数 = **0**；新增表列 = **0**（如坚持发票行可反查，再加 1 列 `vendor_invoice_line.case_line_id`，属可选增强）。

**19.2.2 状态机（复用 case 固定状态 + 配置阶段）**

`case.status` 固定：`draft → open → in_progress → resolved → closed`，另有 `cancelled`；`case.stage` 由 `case_types.stages` 配置且只前进（如 `['登记','审批','待开票','部分开票','已开票','关闭']`）。二者正交，**不新增状态枚举**。

| 业务语义 | 表达方式 | 守卫 |
|---|---|---|
| 草稿 | `status='draft'` | 至少 1 行且行金额 > 0 |
| 已提交待审 | `status='open'` + `stage='审批'` | 每行有来源证据（检验记录或附件） |
| 已批准 | `case_action(action_code='credit_only', status='approved')` | `approval_rules` 命中金额阈值时须审批；审批人由既有动作权限控制 |
| 已开票 | `credit_only` 执行 → `status='executed'` 且 `case_link(finance_document)` 存在 | 累计开票 ≤ 行金额 |
| 部分开票 | 派生：`0 < 已开票 < total_amount` | 不回退 `stage`（stage 只前进） |
| 关闭 | `status='closed'` + `stage='关闭'` | `close_evidence_required` 时须给证据引用 |
| 驳回 | `case_action.status='rejected'` | `resolution_note` 必填 |
| 作废 | `status='cancelled'` | 已开票须先红冲（`已开票金额=0`） |

- **审批前不得生成发票行**：`credit_only` 未达 `approved` 前，执行器拒绝执行（既有 fail-closed 语义）。
- 作废不物理删除；`cancelled` 释放幂等占位。

**19.2.3 开票联动（金额唯一落点）**

1. `credit_only` 动作审批通过后，按「行」勾选生成一张 `vendor_invoice`：`direction=-1`（由单据类型派生），供应商与币种取 `case` 头。
2. 每条 `case_line` 生成一条 `vendor_invoice_line`：`line_type_id = type_definitions(scope_bo='vendor_invoice', level='line', code='claim_deduction')`（**纯数据配置，零 schema**）；`qty=qty_affected`、金额取 `case_line.amount`；`description` 带 `case_no/line_no`；`price_trace` 仅作审计快照。
3. 执行器写 `case_link(relation='finance_document', object_type='finance_document', object_id=<发票或发票行 id>)`→ 回写业务事实；累计超行金额即拒绝（R-OS-22 `OS_CLAIM_OVER_INVOICED`）。
4. 发票作废或红冲：金额回退靠派生（`case_link` 标记失效 / 发票状态过滤），**不回退 stage**；已开票金额重新计算。
5. 一张索赔可分期开票；一张发票也可合并多张索赔的行，但每行必须能经 `case_link` 追溯 `case_line`。

**19.2.4 金额与税务口径**

- 只计**直接可举证成本**：材料（料价 / 标准成本）、返工与挑选人工（工时 × 费率）、运费、合同约定管理费；停线、客户索赔、商誉损失不自动计算，人工录入时 `resolution_note` 必填。
- 含税口径跟随 `vendor_invoice_line.price_includes_tax`，索赔行创建时固定；税额按 `tax_code_id` 在发票侧计算，索赔侧不重复算税。
- 一案一个币种（`case.currency`），跨币种拆案；索赔侧只记原币金额，汇率取开票日（发票侧决定）。

**19.2.5 报表与查询**

- 未开票余额 = `case.total_amount − Σ case_link(finance_document)`；支持按供应商 / 期间 / `case_type_code` 汇总。
- 账龄从 `case.opened_at` 起算，阈值沿用应收/应付账龄配置。
- 供应商对账口径：以 `case_no` 为对账单元，不用发票行零散解释。

**19.2.6 验收条件（P3）**

1. 同来源对象 + 同 `case_type_code` 重复开案 → 返回既有 `case_no`（`OS_CLAIM_DUPLICATE`）。
2. `credit_only` 未 `approved` 即执行 → 拒绝（`CASE_ACTION_NOT_SUPPORTED` / 执行器 fail-closed）。
3. 累计开票超行金额 → `OS_CLAIM_OVER_INVOICED`。
4. 发票作废后 `case_link` 失效、未开票余额正确回升。
5. 同一供应商、同一索赔类型的多来源行可合并在同一 `case`。
6. `rejected` 缺 `resolution_note` → 拒绝。
7. 已开票的 `case` 不可直接 `cancelled`，必须先红冲。
8. `liability_mode='required'` 时缺责任方 → lint L6 拦截。
9. 一个 `case` 不得混用 `case_type_code`。

**与既有规则的关系**：`material_overuse` 的金额来源 = R-OS-16 超耗基数，不重复计价；`quality` 对应让步接收后的商务折让（§18.2 `concession`），但 concession 行默认只按 `good` 价结算、不自动生成索赔——只有合同明确「让步需折价」时才开案，且金额不得与该行档位价差额重复；`rework` 对应 §19.3「供应商责任 + 我方/第三方执行返工」的成本。**同一返工事实不得同时用「加工费 0」与「rework 索赔」双重补偿**：原供应商免费返工只做 0 价，不再开案。

### 19.3 返工计价：先定责任，再定价格（SS34）

1. **责任开关必填**：返工 PO 行建立时必须确定 `rework_responsibility ∈ {supplier, internal, customer}`（P3 新增列，唯一真源；缺失直接拒绝，R-OS-21）。`price_trace` 只记录取价过程（如「责任=supplier → 单价置 0」），**不承载责任字段**；与索赔单的关联通过索赔单 `source_doc_id` 反向获得，PO 行不冗余 `claim_ref`。
2. **按责任定价**：

| 责任方 | 返工执行 | 加工费 | 连带动作 |
|---|---|---|---|
| `supplier` | 原供应商免费返工 | 单价 = 0 | **不生成**索赔（免费返工已是补偿） |
| `supplier` | 我方 / 第三方返工 | 单价 = 0（不付该供应商） | 生成 `claim_type='rework'` 索赔，金额 = 实际发生成本（§19.2） |
| `internal` | 任意 | 按 `subcontract_rework_fee` 价目表；缺档回落 `subcontract_processing_fee` 的 `good` 档 | 缺价报 `OS_PRICE_MISSING`，**禁止静默 0** |
| `customer` | 任意 | 按 `subcontract_rework_fee` 价目表 | 仅记录，本期不实现向销售侧转嫁 |

> 过渡口径：P3 上线前保持现行行为（默认 0、有价目表才计价）；P3 上线责任开关后收敛为上表，缺责任直接拒绝。

3. **计价基数复用既有字段**：`purchase_order_line.subcontract_fee_basis`（现枚举 `per_unit` / `per_batch`）是唯一真源，P3 增 `per_hour`；**不新增 `basis` 字段、不写 `price_trace`**。
   - `per_unit`：`金额 = 返工合格数 × 返工单价`（按件，金蝶式）；
   - `per_hour`：`金额 = 工时 × 工时费率`，费率取 `rate_record` 且 `rate_unit` 指向「工时」单位（`rate_records.rate_unit` 是 `uom` 引用，P3 建 uom 时确认「工时」可用）；
   - `per_batch`：`金额 = 批次数 × 批次单价`，仅整批返工允许；
   - 基数在下达时确定，同一行不得混用。
4. **返工工艺受缺陷约束**（对标 Opcenter）：返工单可选工序 = 由 `rejection_reason_code` 映射的返工工艺清单；清单外工艺需 MRB 审批。映射承载形态（`rejection_reason_code` 增 json 映射列 / 新增关系表）列入 OQ-6，P3 评审二选一；本期只约束「工艺清单来自主数据、不得自由输入」。

### 19.4 范围与不做清单

| 既有条款 | 本章影响 |
|---|---|
| SS25 / §4.3 | 三档价仍按行独立单价；本章不改结算公式，只补责任与索赔口径 |
| R-OS-16 | 超耗金额可作 `material_overuse` 索赔金额来源，不重复计价 |
| R-OS-18 / R-OS-19 | 责任推翻走 MRB，不改 `defect_type`，不绕过 UD 单写入口 |
| §17.10 / §18.5 | G11 本期仍不做；本章仅为 P3 设计口径 |

不做：收货行新增 `responsibility` / `claim_id` 列；把责任写入 `price_trace`；新增 `basis` 字段（复用 `subcontract_fee_basis`）；按售价倍数自动估算索赔；8D 表单与供应商门户（仅留 `external_ref` 与附件位）；税务自动判定（红字票 / 进项转出由财务前置确认）。

---

## 20. 遗留与缺口清单（spec ↔ 代码对账，2026-11-28）

> **性质**：本章只记录「§7/§8 已定义的语义」与「代码已实现」的差异，**不新增业务语义**。
> **单一事实约束**：规则的唯一真源在 §7（校验）与 §8（异常处置）；本章 GAP 仅引用规则编号，**禁止在此重写判据文本**。若发现规则本身缺失，先补 §7 再登记 GAP。
> **对账基准**：GAP 状态以 2026-11-28 的代码 grep 结果为准；关闭后必须回改本表状态，不得只改代码。

### 20.1 分级

| 级别 | 定义 | 处置 |
|---|---|---|
| **B（阻断）** | 主链无法启动或闭环断裂 | 当期必做 |
| **M（重要）** | 死锁 / 数据不一致 / 无法追责 | 当期或次期必做 |
| **L（改善）** | 报表、进度、可观测性 | 排期 |
| **S（建议）** | spec 未覆盖的新需求 | 先立 OQ，不进当期 |

### 20.2 正向链路缺口

| GAP | 现象（代码事实） | 规则真源 | 级别 | 归属 |
|---|---|---|---|---|
| GAP-01 | 未找到 `work_definition_operation` → `work_order_operation` 的外协快照写入路径：`is_outside_processing` 可能随通用字段复制，但 `planned_subcontractor_party_id` 需按 `default_subcontractor_party_id` 映射，该映射无实现（`meta/services` 无 `INSERT INTO work_order_operations`） | R-OS-01、§6.1-1 | **B** | **P1 ✅ 已实现**：`SubcontractService.ensure_operation_snapshot()` 幂等补齐两列且不覆盖已有值，`create_po_line` 前置兜底 |
| GAP-02 | `vendor_invoice*.py` 无 `subcontract` 引用；`resolve_settlement` 只算金额不落发票行，R-OS-09 在真实开票路径不生效 | R-OS-09、§9 | **B** | **P2 ✅ 已实现**：`_match_subcontract_line` 以 `receipt_line_id = delivery_lines.id` 锚定，复用 `resolve_settlement` 取可结算量/档位价；超量 `OS_SETTLE_QTY_EXCEEDED`、非 good 档价不符 `OS_PRICE_MISMATCH`；`_write_edges` 不写标准收货消耗边。测试：`test_subcontract_settlement_invoice.py` |
| GAP-03 | §6.2 委外进度七态（`pending_po`…`closed`）零实现 | §6.2 | L | **P2 ✅ 已实现**：`resolve_operation_progress()` 七态派生（有效发票口径见 R-OS-17）。测试：`test_subcontract_progress.py` |
| GAP-04 | `qty_subcontracted` / `qty_sent` / `qty_consumed` 由服务内手写 `ds.update` 回写，未注册 `apply_projection` reducer；冲销靠手工补刷 | §14 第 4/5 条（投影字段） | L | **P3 ✅ 已实现**：按 §21 落地 `meta/core/aggregate_projection`，`subcontract_operation_qty` / `subcontract_component_qty` 由事实流覆盖写（含报废计入消耗、退料/冲销后重算）；`qty_issued` 无组件事实键，保留 `_add_projection`。测试：`test_aggregate_projection.py`、`test_subcontract_projection.py` |

### 20.3 逆向流程缺口

| GAP | 现象（代码事实） | 规则真源 | 级别 | 归属 |
|---|---|---|---|---|
| GAP-05 | `_assert_not_invoiced` 只查 `vendor_invoice_lines` 是否存在引用，**不看发票状态** → 发票作废/红冲后收货行永久禁止冲销（死锁） | R-OS-17（有效发票口径） | M | **P1.5 ✅ 已实现**：查询 JOIN `vendor_invoices`，排除 `cancelled`/`reversed` 与红冲单（`reversal_of_invoice_id` 非空） |
| GAP-06 | 冲销实现用 `OS_INVOICE_LINKED`，§7 原文写 `OS_REVERSAL_CONFLICT` | R-OS-17 | — | **已关闭**（v1.7 已把 §7 统一为 `OS_TX_NOT_FOUND`/`OS_TX_IS_REVERSAL`/`OS_INVOICE_LINKED`） |
| GAP-07 | PO 行关闭/取消无净额守卫 | R-OS-23 | — | **已澄清**：行级不校验（数据不可归集），由 GAP-09 工单级兜底 |
| GAP-08 | `OS_CANCEL_HAS_CUSTODY_BALANCE` 全库零实现（工序取消守卫） | R-OS-11 | M | **P3 ✅ 已实现**：工序取消前置校验供应商处净额与开放 PO 行。测试：`test_subcontract_cancel_guard.py` |
| GAP-09 | `work_order_closure_service` 无任何外协校验，净额未清仍可关单 | R-OS-24 | M | **P2 ✅ 已实现**：`close`/`cancel` 均调 `_assert_subcontract_cleared`，判据 = `SubcontractService.work_order_custody_net()` 事实聚合；旧库缺表降级跳过。**P4-0 订正**：该聚合漏「调整」且归属按 `source_line_id` 反查，改为 `custody_facts(work_order_id)`（§26.3 R1/R5） |
| GAP-10 | 返工单 `source_demand_type='rework'` + 责任开关未实现 | §6.3 / §19.3 | — | **P3 ✅ 已实现**（2aca7410）：返工来源 + 成环守卫 + 三档责任方取价（R-OS-21，`purchase_order_line.rework_responsibility`，v404 迁移）。测试：`test_work_order_rework.py`、`test_subcontract_rework_pricing.py` |

### 20.4 异常流程缺口

| GAP | 现象（代码事实） | 规则真源 | 级别 | 归属 |
|---|---|---|---|---|
| GAP-11 | 供应商处材料损坏/盘亏无调整入口（`adjustment` 针对 `supplier_custody` 的代码不存在） | §8「供应商处材料损坏」、R-OS-25 | M | **P2 ✅ 已实现**：`SubcontractService.adjust_custody()` 复用 `inventory_issues(issue_type='subcontract_issue')` + v402 两条移动类型，原因必填于 `remark`；非法方向/超量报 `OS_CUSTODY_ADJUST_INVALID`。测试：`test_subcontract_operation.py` |
| GAP-12 | R-OS-12 对账恒等式无校验、无报表 | R-OS-12 | M | **P3 ✅ 已实现**：`reconcile_custody()` 按供应商库位对账保管段余额与事实净额，输出差异明细。测试：`test_subcontract_reconcile.py` |
| GAP-13 | 拒收 `return_to_supplier` 的退货过账是否反向倒冲 `CONSUME`/`SCRAP` 未验证 | §8「供应商拒收/退回」、R-OS-26 | M | **P2 ✅ 已实现**：`reject_return()` 按 `reversal_of_transaction_id` 倒冲收货子事务；未倒冲不得结算，报 `OS_REJECT_NOT_REVERSED`。测试：`test_subcontract_receipt_quality.py` |
| GAP-14 | 超耗扣款行未实现（P2）；无独立超耗单（设计选择：只出负向发票行） | R-OS-16、§9 | — | **P2 ✅ 已实现**：`resolve_over_issue()` 按「实发 − 耗用 − 报废 − 已退料」计超耗（补料行跳过），`create_over_issue_deduction_lines()` 以负向 `VI_LINE_DISCOUNT` 行写入草稿发票并重算。测试：`test_subcontract_settlement_invoice.py` |
| GAP-15 | 供应商在使用中停用 → 存量开放 PO 行无处置口径（R-OS-02 只校验新建） | R-OS-02 | L | **✅ 已实现（告警口径）**：`supplier_deactivation_impact()` 只读返回开放委外 PO 行 + 供应商处保管余额 + 人读告警，不阻断、不改数据。测试：`test_subcontract_supplier_deactivation.py` |

### 20.5 补充建议（S 级，需先立 OQ）

| # | 建议 | 理由 | 关联 |
|---|---|---|---|
| S-01 | 供应商处库存盘点单 + 定期对账任务 | `supplier_custody` 余额长期无核对机制 | G15、R-OS-12 |
| S-02 | 外协在制（WIP at supplier）视图，区分「在制中 / 丢失」 | 当前余额把二者混在一起，无法追责 | §19.1 |
| S-03 | 委外数量变更流程（ECN / 改量） | R-OS-03 一工序一开放行，改动无路径 | OQ-7 |
| S-04 | 同供应商连续外协工序的材料直接转移 | 现状必须先退回本厂再发出 | OQ-8 |
| S-05 | PO 行交期与外协工序计划完工联动 + 逾期预警 | 当前无关联 | — |
| S-06 | 委外发料的批次/序列号追溯 | 已带 `batch_id`，序列号未覆盖 | — |

### 20.6 分期归属汇总

> **分期唯一真源 = §10**；本表只用于确认每个 GAP 有落期，不重复定义期内容。两处不一致时以 §10 为准并回改本表。

| 期 | 必做 GAP | 新增规则 |
|---|---|---|
| P1 | GAP-01（✅ 已实现） | — |
| P1.5 | GAP-05（✅ 已实现）、GAP-04（✅ 已实现） | — |
| P2 | GAP-02（✅ 已实现）、GAP-09（✅ 已实现）、GAP-11（✅ 已实现）、GAP-13（✅ 已实现）、GAP-14（✅ 已实现） | R-OS-25、R-OS-26（R-OS-23 已澄清为不校验；R-OS-24 已实现） |
| P3 | GAP-08（✅ 已实现）、GAP-10（✅ 已实现）、GAP-12（✅ 已实现）、GAP-15（✅ 已实现） | — |
| P4 | GAP-16、GAP-17、GAP-18、GAP-19、GAP-20、GAP-21 | R-OS-01/10/14 守卫落地、R-OS-16 基数订正（§25.5） |

> 验收口径：每个 GAP 关闭时，必须在 `meta/tests/` 增加对应错误码的正向 + 反向用例；B/M 级 GAP 未关闭不得发布该期。

### 20.7 执行面缺口（接口 / 视图 / 守卫，2026-11-29 审计）

> 专项审计结论：**服务层已闭环，执行面未接通**。五个事务方法、派生（进度/对账/成本视图）与外部接线（发票匹配、质检 UD、取消守卫、关单净额）均已就位；但 `meta/schemas/work_order_operation.yaml` 无动作声明、`meta/api/` 无委外路由、`src/` 与 `tests/e2e/` 零命中，能力只能由单元测试调用。落地方案见 §25。

| GAP | 现象（代码事实） | 规则真源 | 级别 | 归属 |
|---|---|---|---|---|
| GAP-16 | `work_order_operation.yaml` 无 `actions` / `action_runtime` / `ui_actions`；`meta/api/` 无 `subcontract` 路由；前端无入口。事务方法仅被 `meta/tests/service/test_subcontract_*.py` 调用 | §17.3 | **B** | **P4**（§25.3） |
| GAP-17 | 无供应商处库存视图、无工序执行监控入口、无委外事务凭证列表；`reconcile_custody` / `supplier_deactivation_impact` 无 HTTP 出口 | R-OS-12、S-01/S-02 | M | **P4**（§25.4） |
| GAP-18 | R-OS-01/10/14 三条守卫零实现：`OS_SOURCE_FLAG_READONLY`、`OS_ISSUE_IMMUTABLE`、`LOCATION_PARTY_INVALID` 全库 0 命中 | R-OS-01/10/14 | **B** | **P4**（§25.5） |
| GAP-19 | R-OS-16 双计门禁 `OS_OVERISSUE_DOUBLE_COUNT` 零实现；R-OS-12 对账只返回差异、不抛 `OS_CUSTODY_RECONCILE_FAIL` | R-OS-16/12 | M | **P4**（§25.5） |
| GAP-20 | 7 个错误码零测试：`OS_SUPPLIER_REQUIRED` / `OS_SUPPLIER_INACTIVE` / `OS_SUPPLIER_MISMATCH` / `OS_OPEN_PO_EXISTS` / `OS_LINE_SCOPE_INVALID` / `OS_TX_NOT_FOUND` / `OS_TX_IS_REVERSAL`；`OS_WO_CLOSE_CUSTODY_BALANCE` 亦零测试 | §20.6 验收口径 | M | **P4**（§25.6） |
| GAP-21 | 无动作层 / E2E 链路用例；验收 1（工单下达报 `OS_SUPPLIER_REQUIRED`）无实现路径 —— 该错误码只出现在 `subcontract_service` 内部 | §11-1/13/14 | M | **P4**（§25.5 G6、§25.6） |

---

## 21. 数量投影通用化设计（`aggregate_projection`，P3）

> 定位：§14 第 5 条的落地设计。**本章只定义接口与边界，不改当期实现**——当期仍是 `_add_projection` + `_recalc_operation`；本章落地前禁止另起写法。

### 21.1 问题

现有两套设施都接不上「多源净额」：

| 设施 | 现有能力 | 缺口 |
|---|---|---|
| `status_projection.recompute` | 子表状态单列 → 父表状态列；reducer 为 `List[str] → str` | 不处理数值；归集键只支持单列 fk / json list，无法表达两级 JOIN |
| `analytical_model` + `AggregateManager` | `fact_table` 单表 + `MeasureDef(field, aggregation)` | measure 不能写表达式；事实侧不能多源合并与符号化 |

### 21.2 分层边界（不可跨越）

```
内核 aggregate_projection：(parent_id, value) 流 → sum/count → 覆盖写父列
领域 stream（Python 命名单元）：事实表 → (parent_id, {列: 净额})
```

- 内核**只做**聚合与覆盖写，不感知业务表、不解析 SQL、不做 JOIN；
- 领域 `stream` 负责 JOIN、符号、排除红冲、多源合并；
- 两者通过「命名单元引用」连接，**禁止在投影定义里内联表达式或 SQL 字符串**（否则重演 Odoo Server Action：逻辑藏配置、无法单测与 diff）。

### 21.3 接口草案

```python
register_aggregate_projection('subcontract_operation_qty', {
    'parent_table': 'work_order_operations',
    'parent_id_col': 'id',
    'target_cols': ['qty_subcontracted', 'qty_sent'],
    'stream': 'meta.services.subcontract_service.operation_qty_stream',
    'updated_at_col': 'updated_at',
})

# 组件级同构（承载表不同，见 21.5）：
# parent_table='work_order_components', target_cols=['qty_consumed', 'qty_returned']

def operation_qty_stream(ds, parent_ids):
    """领域命名单元：事实 → (parent_id, {列: 净额})。"""
```

内核契约：

1. **覆盖写**而非增量——任意时刻可全量重建，天然幂等、可自愈；
2. 失败不阻断落账（沿用 `status_projection` 哲学），派生列可重算；
3. `stream` 必须覆盖全部 `parent_ids`，未返回的父行写 0；
4. 事务边界由调用方持有。

### 21.4 读路径（报表）

- 新增派生列（生成列或视图）`inventory_transactions.signed_qty = CASE direction WHEN 'out' THEN -qty ELSE qty END`；
- `analytical_model` 以 `inventory_transactions` 为 `fact_table`，`measures = SUM(signed_qty)`；
- **仅用于展示**：R-OS-05/07/08/24 仍走事务内事实聚合。

### 21.5 委外映射（域内实现，不进内核）

**承载表必须与现状一致**：`qty_subcontracted` / `qty_sent` 在 `work_order_operations`；`qty_consumed` / `qty_returned` 在 `work_order_components`。§21 不隐含模型变更。

| 目标列 | 承载表 | 事实来源 | 符号口径 |
|---|---|---|---|
| `qty_subcontracted` | `work_order_operations` | `purchase_order_lines`（`line_type=subcontract`） | 正向累加 |
| `qty_sent` | `work_order_operations` | `inventory_transactions` JOIN `inventory_issue_lines` → `work_order_operation_id` | `direction=out` 为正，红冲为负 |
| `qty_consumed` | `work_order_components` | `CONSUME` + `SCRAP`（`stock_segment_type='supplier_custody'`）→ `source_line_id` | 同上 |
| `qty_returned` | `work_order_components` | `TRANSFER_OUT`（`supplier_custody`）→ `source_line_id` | 同上 |

> 是否把 `qty_consumed` / `qty_returned` 上移到工序级，属 P3 独立决策（涉及 schema 与报表口径），本章不预设。

### 21.6 不做（反模式护栏）

- 不在投影定义里写 SQL / 表达式 / lambda；
- 不支持声明式多源 `UNION`（需要多源就写 `stream`）；
- 不做增量投影（增量无法自愈，且与「事实为准」冲突）；
- 不修改 `status_projection.recompute` 签名（状态与数量是两种范式，不合并）；
- 不把 `AggregateManager` 改造成事务内写回器（它是报表物化层，不是业务写路径）。

### 21.7 验收

1. 同一 `stream` 连续执行两次结果一致（全量覆盖幂等）；
2. 冲销任一事实分录后重算，四个 `qty_*` 与事实净额一致；
3. 投影定义引用不存在的 `stream` 时加载期 fail-closed；
4. 投影失败不影响主流程提交（可观测告警，不抛错）。

---

## 22. 边表与单据复用边界（2026-11-28）

> 回答「委外的调整 / 拒收 / 退料 / 盘点能否复用既有对象」。核心判据：**结构可复用 ≠ 单据可复用**。

### 22.1 判定表

| 层 | 对象 | 可否复用 | 依据 |
|---|---|---|---|
| 账实流水 | `inventory_transactions` | ✅ | 已有 `stock_segment_type` / `custodian_party_id` / `reversal_of_transaction_id` / `source_doc_type` / `source_line_id` |
| 余额 | `inventory_balances` | ✅ | 同维度可承载 `supplier_custody` |
| 发料 / 退料 / 调整单 | `inventory_issues` + `_lines`（`issue_type='subcontract_issue'`） | ✅ | 枚举已存在；原因写 `remark` |
| 移动类型字典 | `inventory_transaction_types` | ✅ | **加行即可**（seed），不是新表 |
| 冲销 | `reversal_of_transaction_id` | ✅ | 级联冲销既有子事务，零新增 |
| 索赔 | `case` + `case_line` + `case_link` | ✅ | 见 §19.2 |
| **盘点单** | `inventory_counts` / `_lines` | ❌ | 仅有 `location_id`，无 `stock_segment_type` / `custodian_party_id`；硬复用会把供应商处与自有库存混算 |
| 原因字段 | `inventory_transactions` | ❌ | 无 `reason_code` / `description` 列，原因只能挂在单据头 |

### 22.2 GAP-11 的两条路

| 方案 | 做法 | 代价 | 结论 |
|---|---|---|---|
| **A（采用）** | 直接调整：`inventory_issues(subcontract_issue)` 头 + 2 条移动类型（盘盈 `in` / 盘亏 `out`） | 2 条 seed 数据，零 schema | P2 |
| B | 复用盘点单 | 盘点单扩 `stock_segment_type` / `custodian_party_id` 两列 + 盘点流程 | 不采用（本期） |

> 采用 A 的前提：允许在 `inventory_transaction_types` 新增 2 行（迁移 seed）。若坚持「零数据变更」，只能复用 `SCRAP_AT_SUPPLIER`（盘亏）与 `RETURN_FROM_SUBCONTRACTOR`（盘盈），但会把「调整」误报为「报废/退料」，破坏对账与审计口径——**不推荐**。

### 22.3 GAP-13 复用结论

拒收倒冲完全复用 `reversal_of_transaction_id` 冲销既有 `CONSUME` / `SCRAP_AT_SUPPLIER`，**不新增类型、不新增表**。校验点：退货过账行必须带 `reversal_of_transaction_id`，否则报 `OS_REJECT_NOT_REVERSED`（R-OS-26）。

### 22.4 护栏（不做）

- 不新建「委外调整单」「委外盘点单」独立对象；
- 不给 `inventory_transactions` 加 `reason_code` / `description` 列（原因挂单据头 `remark`）；
- 不把 `inventory_counts` 改造成多头库存对象（自有/供应商/寄售共用一张盘点单）；
- 不为调整新增「调整单号」序列——复用 `inventory_issues.issue_no`。

---

## 23. 汇总视图通用化提案与三机制分工（P3 提案，暂不实现）

> 回答「是否要从业务对象汇总边表、构建通用视图（`summary_view`）」。
> **结论：不新增 `summary_view`。** 平台已有三套汇总机制，`summary_view` 与其语义重叠。
> 但真实缺口有两处：① 列表按汇总值排序/过滤（见 23.2，用 `analytical_model` 解决）；② **既有 `computed:` 自动化程度不足，导致每个新 BO 都要手写统计**（见 23.6–23.12）。

### 23.1 已有三机制（代码事实，非设想）

| 机制 | 声明位置 | 实现 | 计算时机 | 落库 | 能力边界 |
|---|---|---|---|---|---|
| `computed:` | [consignment_settlement.yaml#L52-L62](../../meta/schemas/consignment_settlement.yaml#L52-L62) | [computed_fields.py#L40](../../meta/core/computed_fields.py#L40) `apply_computed(obj, lines)` | 服务层显式调用，请求内内存计算 | 否 | 父 + 单明细集合；`sum/count/min/max/avg`；需调用方先把 lines 查出来 |
| `analytical_model:` | [business_object.yaml#L125](../../meta/schemas/business_object.yaml#L125) | `AggregateManager` 物化 + 刷新 | 定时/触发刷新 | 是（聚合表） | 单 `fact.table` + `measures[{field,aggregation}]` + `dimensions[{field,join_path}]`；measure 不能写表达式 |
| `object_type: view` | [work_order_cost.yaml#L25-L74](../../meta/schemas/work_order_cost.yaml#L25-L74) | `SchemaGenerator` 生成手写 `view_definition` | 查询时展开 | 否 | 任意 SQL，含多跳 JOIN / 多源 / 过滤；但每加一个都要手写 |

### 23.2 能力缺口矩阵

| 场景 | `computed` | `analytical_model` | 手写 `view` | 是否有缺口 |
|---|---|---|---|---|
| 单服务内算父实体合计（如价格单总金额） | ✅ | 过重 | 过重 | 无 |
| 跨请求 / 跨服务展示汇总 | ❌（需自行查 lines） | ✅ | ✅ | 无 |
| **列表按汇总值排序 / 过滤 / 分页** | ❌ | ✅（物化表可直接 SQL） | ✅ | **无**（用 `analytical_model`） |
| 多跳 JOIN（发票→收货→PO→工序） | ❌ | ❌ | ✅ | 无（手写） |
| 多源带符号（发料−耗用−退料+调整） | ❌ | ❌ | ⚠️ 可写但易错 | 见 §21 `stream` |

> 结论：**没有任何一行是「三套都不覆盖」**。`summary_view` 想解决的「父+明细+单列聚合」已由 `computed` 覆盖，DB 侧排序需求已由 `analytical_model` 覆盖。

### 23.3 决策：不新增 `summary_view`

1. **语义重叠**：`summary_view` 的声明形态（`parent` + `from` + `foreign_key` + `column` + `fn`）与 `computed:` 几乎同构，新增即制造第二套「父+明细聚合」语言。
2. **平台级扩散风险**：`object_type` 是全局声明，一旦开放即对所有 BO 生效；委外手写视图时隐含成立的租户隔离、软删除、币种、权限、单层聚合，通用化后全都要显式兜住，任一条漏掉就是全系统静默错误源。
3. **性能**：SQLite 的 view 查询时展开，`work_order_cost` 已 4 层子查询；通用化会鼓励视图数量增长，报表变慢。
4. **DSL 滑坡**：一旦有人要求「加 `where`」「加 `CASE`」，就退化成配置里的 SQL。
5. **现有设施够用**：见 23.2，五个场景无一落空。

**替代路径**：

| 需求 | 落地方式 |
|---|---|
| 单服务内合计 | `computed:`（现状） |
| 列表排序 / 过滤 | `analytical_model` 物化聚合表 |
| 多跳 / 多源汇总 | 手写 `view_definition`（如 `work_order_cost`），并在迁移 `verify()` 中断言关键片段 |
| 数量净额（委外） | §21 `aggregate_projection` + `stream` |

### 23.4 若未来仍要通用化，五条硬约束（缺一不可）

1. **租户隔离**：生成的视图必须含 `tenant_id`，列表查询自动注入过滤。
2. **软删除**：明细表有 `deleted_at` / `is_active` 时，聚合子查询必须排除。
3. **币种**：金额汇总必须声明 `currency_group`，跨币种直接拒绝生成。
4. **权限**：自动推导 `read`/`list` action 与权限码（现状靠手写声明）。
5. **单层不嵌套**：禁止 `summary_view` 引用另一个 `summary_view`；聚合只能直接落在基表。

### 23.5 重新评估的触发条件（同时满足才立项）

- 出现 **≥5 个**「父 + 单明细 + 单列聚合」的视图，且手写 SQL 有明显重复；
- 这些视图**全部**满足「单来源表、单列、单函数、单外键、单币种」；
- 且 `analytical_model` 的物化延迟在业务上不可接受（需要强实时）。

未同时满足前，按 23.3 的替代路径处理，不启动通用化。

### 23.6 自动化程度缺口（2026-11-29 补充盘点）

23.2 只证明了「能力覆盖」，未证明「使用成本可接受」。实际盘点：

| 机制 | 全库使用数 | 用在何处 |
|---|---|---|
| `computed:` | **1 处** | `consignment_settlement` |
| `analytical_model:` | 5 处 | 全部是元数据自身浏览（`business_object` / `domain` / `relationship` / `service_module` / `sub_domain`），无一个业务汇总 |
| `object_type: view` | 16 处 | 手写 SQL（`work_order_cost` / `receipt` / `shipment` / `delivery_ledger` …） |

结论：业务汇总 **16:1 靠手写**，声明式机制基本闲置。根因是链条五步只自动了第 3 步：

| 步骤 | 现状承担者 |
|---|---|
| 1. 确定明细来源（表 + 外键 + 过滤） | 服务层手写 SQL |
| 2. 查询明细 | 服务层手写 SQL |
| 3. 聚合 | ✅ `computed_fields.apply_computed` |
| 4. 结果映射到表头字段 | 服务层硬编码取键 |
| 5. 写回 / 展示 | 服务层手写 |

证据：[consignment_settlement_service.py#L239-L259](../../meta/services/consignment_settlement_service.py#L239-L259) —— 多表 JOIN 手写 SQL 查明细，`apply_computed` 仅省掉一行 `sum()`，随后又硬编码 `computed['total_qty']`。

> 因此「每次新 BO 都要写统计」不是开发者偏好，是**用了只省 1 行、反而多一层间接**。

### 23.7 「自然具备」的技术基础（已存在，零新增元数据）

每个 BO 的 YAML 都有 `relations:` 段，且明细关系**已在子表侧声明**：

```yaml
# consignment_settlement_line.yaml#L150-L158
relations:
  - id: consignment_settlement_line_to_header
    type: reference
    target: consignment_settlement      # 父 BO
    source_field: settlement_id         # 子表外键
    target_field: id
    cardinality: N:1
```

而父表 [consignment_settlement.yaml#L421-L437](../../meta/schemas/consignment_settlement.yaml#L421-L437) **只有 org / supplier 两个 reference，没有反向声明明细**。

所以自动推导需要**加载期反向索引**：遍历全部 schema，建立 `target_bo → [(source_object, source_field, target_field, cardinality, type)]`。此索引为派生数据，不落库、不进 YAML。

### 23.8 三处最小改造（让既有机制生效，不新增第 4 套语言）

| # | 改造 | 落点 | 影响面 |
|---|---|---|---|
| 1 | `computed.from` 由字面量 `lines` 升级为**对象引用**（如 `from: consignment_settlement_line`），加载期解析为 `(child_table, source_field, target_field)` | `computed_fields._declared` + `declaration_schema` | 声明侧，向后兼容（`lines` 保留为「取第一个明细候选」的别名） |
| 2 | **通用读路径自动套用**：BO 的 list/detail 返回时自动 `apply_computed`，结果放 `__computed`，服务层不再手写 | 通用 BO 读服务（`MetaRepository`/API list） | 全局读路径，需回归 |
| 3 | **view 型 BO 生成聚合子查询**：`SchemaGenerator` 对 `computed` 声明生成 `LEFT JOIN (SELECT fk, SUM(col) … GROUP BY fk)` | `schema_generator.py` | 仅影响声明了 `computed` 的视图 |

改造 1 必须先于 2/3；改造 3 可独立。

### 23.9 明细判定规则（防误判，按优先级）

| 优先级 | 判据 | 行为 |
|---|---|---|
| 1 | 子关系 `type` 为 `parent_child`（组合语义，显式） | 直接认定 |
| 2 | 子对象名以 `_line` 结尾 且 `source_field == <父对象 id>_id` | 认定，记 warn「建议补 `parent_child`」 |
| 3 | 仅 `target == 父BO` 的普通 `reference`（如 `party_archive` 引用 `party`） | **不认定**，须显式声明 |

禁止把「任意引用父 BO 的表」当明细。当前 `consignment_settlement_line` 属优先级 2，可自动推导；若未来要严格，将其关系 `type` 改为 `parent_child` 即可升为优先级 1。

### 23.10 fail-closed 与覆盖边界

- **推导失败必须报错**：`COMPUTED_SOURCE_UNRESOLVED`，禁止静默返回 0（否则是新的静默错误源）。
- **可自动**：父 + 单明细 + 单列 + **单表 AND 谓词过滤**（`=`、`!=`、`>`、`>=`、`<`、`<=`、`like`，无子查询、无 OR 嵌套、无 `CASE`）的 `sum/count/min/max/avg`。
- **不可自动**（仍须手写）：多跳 JOIN、子查询 / OR 嵌套 / `CASE` / `COALESCE`、多源带符号、多币种换算。
- **过滤字段必须落在明细上**：`filter.field` 不是明细列 → 加载期 `COMPUTED_SOURCE_UNRESOLVED`（fail-closed），不做静默忽略。
- **自动结果只读**：`__computed` 仅用于展示/校验参考，**写库金额仍由服务层显式决定**，避免隐式落账。

### 23.11 验收条件

1. `computed.from` 指向对象 id 时，加载期能解析出唯一的 `child_table + source_field`；解析出多个候选则 fail-closed。
2. 父 BO 的 detail 返回含 `__computed`，且数值与手写 SQL 一致（同一 fixture 下逐字段比对）。
3. 引用父 BO 但非明细的表（如 `party_archive`）**不会**被误当明细。
4. `computed` 声明指向不存在的对象/字段时，加载期拒绝注册（`declaration_consumers` 报错），不进入运行期。
5. view 型 BO 生成的 SQL 含 `GROUP BY <source_field>`，且 `verify()` 断言关键片段存在。
6. 未声明 `computed` 的 BO，读路径行为与改造前完全一致（零回归）。
7. **过滤语义一致**：同一 fixture 下，带 `filter` 的 `__computed` 与手写 `WHERE` 聚合结果逐字段相等；view 生成的聚合子查询含 `WHERE <field> <op> <literal>`，且位于 `GROUP BY` 之前。
8. **非法过滤 fail-closed**：`filter.op` 不在白名单、`filter.field` 不在明细上，加载期报 `COMPUTED_SOURCE_UNRESOLVED`，不进入运行期。

### 23.12 分期

| 项 | 期 | 理由 |
|---|---|---|
| 改造 1（`from` 关系引用 + 反向索引） | P3 | 需先有反向索引与判定规则 |
| 改造 2（读路径自动套用） | P3 | 全局读路径，需全量回归 |
| 改造 3（view 生成聚合子查询） | P3 | 可与 1 并行 |
| 改造 4（`filter` 单表 AND 谓词，§23.13） | P3 | 依赖 1；读路径与 view 生成同批落地 |

> 本期（委外 P1/P2）不依赖此改造：委外成本走 §9 手写视图，数量净额走 §21 `stream`。§23.6–23.13 仅为平台级提案，不与委外实现耦合。

### 23.13 两层模型结论：语义层声明化，物理层代码化（2026-11-29 对标结论）

**结论**：汇总能力不是「声明 vs 手写」二选一，而是**两层分工**——语义/汇总层声明化，物理/兼容视图层代码化。要求所有视图都用声明表达，会逼出一个小型 SQL 方言（UNION/CASE/子查询），维护成本高于收益；反过来全手写则重复劳动、口径漂移。

| 层 | 承载什么 | 本平台落点 | 行业证据 |
|---|---|---|---|
| 语义 / 汇总层 | 业务口径：汇总哪个明细、聚合哪列、过滤哪些行 | `computed` 声明（`from` / `aggregate` / `source_field` / `filter`）+ `apply_computed*` + view 聚合子查询 | BC FlowField、NetSuite Saved Search 汇总列、SAP Analytical CDS `@Aggregation` |
| 物理 / 兼容层 | 把异构事实（过滤投影、UNION 台账、写锚）拼成一个可查询对象 | `view_config` / `view_definition` / `write_anchor`，**保持 SQL/代码表达** | SAP CDS 投影与 UNION、Oracle VO、D365 AOT 视图 |

**存量 view 型 BO 形态裁定**（25 个，按形态而非逐个迁移）：

| 形态 | 占比 | 能否由 `computed` 替代 | 裁定 |
|---|---|---|---|
| 过滤投影（单表 + 条件裁剪行集） | 多数 | 不能（是行集裁剪，不是列聚合） | 保留 `view_config` |
| UNION 台账（多源合并） | 少数 | 不能（声明语言不支持 UNION，也不该支持） | 保留 `view_definition` |
| 写锚（`write_anchor`，承载写回映射） | 少数 | 不能（不是汇总） | 保留 |
| 聚合视图（含 `SUM`） | 1（`work_order_cost`：3 个 SUM，其中 1 个需多跳 + 过滤） | **可**（单明细 + 单列；需过滤的那 1 个用 `filter`） | 不迁移，新对象优先用 `computed` |

**不照搬清单**（明确不做，避免语言膨胀）：

- 不做通用 `UNION` / `CASE` / `COALESCE` 声明 DSL；
- 不做子查询、OR 嵌套、多跳 JOIN 的过滤语言；
- 不做多币种换算、含税 / 折扣公式（属领域算法，留在服务层）；
- 不批量迁移存量投影视图（迁移收益低于回归风险）。

**定位**：`view_config` 是兼容面实现细节，不追求表达 UNION / 聚合；新对象的汇总口径一律先看 `computed` 能否表达，表达不了才写视图 SQL。

**落地映射（本期已实现）**：

| 落点 | 变更 |
|---|---|
| `meta/core/declaration_schema.py` | `computed.item` 白名单加 `filter`；新增 `computed.filter` 键集 `{field, op, value}` |
| `meta/core/computed_fields.py` | `ComputedFilter` / `FILTER_OPS` / `resolve_computed_filters`（操作符白名单 + 字段落点校验）/ `filter_sql`（参数化与字面量两态）/ `apply_computed*` Python 侧过滤 |
| `meta/api/bo_api.py` | `_attach_computed` 的 `fetch_rows(source, filters)` 把谓词下推为 `AND ...`，并补取过滤列 |
| `meta/core/schema_generator.py` | 聚合子查询在 `GROUP BY` 前追加 `WHERE <filter>` |
| `meta/core/declaration_consumers.py` | `computed.filter.field/op/value` 登记消费者，声明闸门可校验 |

---

## 24. 头部产品对标：委外执行的事务入口与界面形态（2026-11-29 研究）

> 研究目标：不复制对方数据模型（§1 已裁定「不建独立委外单据」），只回答**执行面怎么做**——入口挂在哪、发料/收货/退料/冲销各以什么载体出现、供应商处库存怎么查、结算挂在哪。
> 方法：官方帮助中的事务/操作名对照 + §1.1 / §1.2 已有对标结论；只保留可稳定复述的操作名，不抄录具体菜单路径。

### 24.1 对标表

| 产品 | 执行入口（聚合根） | 发料 | 收货与组件倒冲 | 退料 | 供应商处库存查询 | 执行监控 | 结算载体 |
|---|---|---|---|---|---|---|---|
| SAP S/4HANA | 生产订单工序 + 采购订单行（L 类） | MIGO 541 → 供应商特殊库存 `O` | MIGO 101 收成品 + 543 倒冲组件 | MIGO 542 / 特殊库存转移 | MBLB（Stocks at Subcontractor） | COOIS 生产订单信息系统 | 发票校验 MIRO，凭证流水 MB51 |
| Oracle Fusion SCM | 离散工单工序 Outside Processing | 工单发料 / 转至供应商地点 | Receiving 收货 + 检验，收货时倒冲 | Return from Subcontractor | Subcontractor Inventory 查询 | Outside Processing 工序工作台 | 应付发票匹配 PO / 接收 |
| D365 SCM | 生产订单工序（Vendor 型资源）→ Subcontracting | Item requirements 自动生成 → 转 vendor 仓 | Report as finished + 领料消耗 | 反向转移 | Materials at vendor 报表 | Subcontracting 工作区（按供应商/工序） | Vendor invoice 对 PO |
| NetSuite | 制造工单 Outsourced Manufacturing | Issue Components（转供应商） | Receive（收成品 + 倒冲） | Return Components | 工单组件在供应商处余额 | Outsourced WO 列表 | Vendor Bill（Outsourcing Charge 行） |
| IFS Cloud | 车间订单工序 Outside Operation | Subcontractor Material Issue | Outside Operation Receipt / Shop Order Receipt | Subcontractor Material Return | Subcontractor Inventory | 车间订单工序进度 | 供应商发票匹配 PO |
| Infor LN | 生产订单工序（分包） | Transfer to Subcontractor（估计/实际用料） | Report Operations Complete + 收货 | Transfer from Subcontractor | Subcontractor Inventory 会话 | Subcontracting 监控会话 | 采购发票匹配 |
| 金蝶云·星空 | 工序计划 / 委外订单 | 委外发料单 | 委外入库单（检验后） | 委外退料单 | 委外材料库存报表 | 委外订单执行情况表 | 委外结算单 → 应付 |
| 用友 U9 | 生产订单工序 / 委外订单 | 委外发料单 | 委外收货单 | 委外退料单 | 委外材料余额表 | 委外订单执行明细表 | 委外结算 → 应付发票 |

### 24.2 五条共性（本方案的设计依据）

1. **执行入口一律挂在「工序」上**（SAP 生产订单工序、Oracle/D365/NetSuite/IFS/Infor 的工单工序、金蝶工序计划）。没有一家把委外执行做成独立单据的入口 —— 与 §1.1 结论一致。
2. **发料/收货/退料都单据化**（有单号、可打印、可红冲）。裸事务在头部产品里不存在。我方已具备：发料 `SCO`、调整 `SCA`、收货 `subcontract_receipt` 均由现有实现生成单号。
3. **组件倒冲绑定在收货动作上**，不给"单独报耗用"的独立入口；SAP 543、Oracle 收货倒冲、D365 Report as finished、NetSuite Receive 均如此。我方 `receive_and_consume` 的语义与之一致，**不需要新增"报耗用"动作**。
4. **供应商处库存有独立查询**（SAP MBLB、Oracle Subcontractor Inventory、D365 Materials at vendor、金蝶委外材料库存报表），且与"执行监控"是两个视图：前者看物料，后者看工序/订单进度。
5. **冲销按原凭证驱动**（MIGO 冲销、Red Storno），不提供"改数量"。与我方 R-OS-10「已发料不可减量」同构。

### 24.3 差异项与不照搬清单

| 差异项 | 头部产品做法 | 我方裁定 |
|---|---|---|
| 同供应商连续外协工序直接转移 | SAP 541→543 串联、Oracle 工序间转移 | **不做**（S-04 后置）；现状必须先退回本厂 |
| 委外专用工作台（含异常告警看板） | D365 Subcontracting 工作区、SAP COOIS | **只做列表 + 七态过滤**，不做看板（避免新增页面框架） |
| 委外专用报表引擎 | SAP MB51/MBLB 标准报表 | 用既有列表页 + 薄查询 API，不复刻报表引擎 |
| 委外执行独立单据 | 金蝶「工序转移单」等凭证型单据 | **不建**（§1.1 已裁定）；用 `inventory_issue` + 收货单承载 |

---

## 25. 落地细化方案（P4，GAP-16..GAP-21）

### 25.1 关键事实：通用动作运行时已存在，缺的只是声明

| 事实 | 证据 |
|---|---|
| 通用动作入口已就绪，**无需新增路由** | `POST /api/v2/action/{action_id}`（`meta/api/bo_action_api.py`）与 `POST /api/v1/<object_type>/<id>/actions/<action_id>`（`meta/api/bo_api.py`） |
| 动作由 BO YAML 声明驱动 | `actions[]`（`id` / `type: api` / `path`）+ `action_runtime[]`（`action_ref` / `service: "module:Class"` + `method` + `arg_map` / `handler` / `permission` / `governance` / `idempotent` / `input_schema`）+ `ui_actions[]`（`action_ref` / `permission` / `visible_when`） |
| 已有两份可直接照抄的模板 | `meta/schemas/inventory_issue.yaml`（`issue_from_allocation`、`quarantine_cancel`）、`meta/schemas/consignment_consumption.yaml`（`action_runtime`） |
| 只读报表有薄 API 先例 | `meta/api/consignment_settlement_api.py`、`meta/api/inventory_aging_api.py` |
| 列表页配置落点 | 各 BO 的 `ui_view_config.list.columns`；**无 `default_filters` 机制**，固定条件由前端传参或视图 SQL 承担 |
| 菜单播种 | `meta/scripts/init_menu_permissions.py`（`menus` 表行） |
| 单据号已具备 | 发料 `SCO`、调整 `SCA`、收货 `subcontract_receipt`（`delivery_lines.doc_type`） |

**结论**：GAP-16 不是"写 API"，而是"补声明"；GAP-17 才是新增薄 API。两者都不触碰事务语义。

### 25.2 机制选择

| 需求 | 选定机制 | 理由 |
|---|---|---|
| 五个事务动作暴露 | `action_runtime` + `service`/`method`/`arg_map` | 纯声明，零路由代码；复用既有权限/治理/幂等框架 |
| 需要多步编排的动作（建 PO 行前先补快照） | `SubcontractService.create_po_line` 内部已有 `ensure_operation_snapshot` 兜底 → 仍用 `service` | 不在声明层编排，保持单一入口 |
| 只读查询（对账 / 库存 / 监控 / 停用影响） | 新增 `meta/api/subcontract_api.py`（薄 API） | 只读不走动作，避免为查询造"假按钮" |
| 按钮可见性 | `ui_actions[].visible_when` 绑 `subcontract_progress` | 与头部产品「按钮随单据状态出现」一致 |
| 权限 | 唯一登记：BO YAML 顶层 `authorization.permissions`（**映射结构**，按动作键登记，如 `issue: subcontract:issue`）；`actions[].authorization.permission` / `action_runtime[].permission` / `ui_actions[].permission` / 菜单只引用该值（SS40）；执行期由既有 `ActionPermissionInterceptor` 校验 | 既有 BO 的声明形态（`inventory_issue.yaml#L47-L60`） |

### 25.3 事务动作清单（声明到 BO YAML）

| action_id | 挂载 BO | 服务方法 | 主要入参（`arg_map`） | 权限码 | 可见条件 | 产出 |
|---|---|---|---|---|---|---|
| `subcontract.issue` | `work_order_operation` | `issue_materials` | `operation_id={id}`, `lines`, `issue_date`, `from_location_id`, `remark` | `subcontract:issue` | `subcontract_progress ∈ {po_open, material_sent, partially_received}` | `inventory_issue`（`SCO`） |
| `subcontract.receive` | `work_order_operation` | `receive_and_consume` | `operation_id={id}`, `receipt_lines`（行内工序归属由服务回填/校验，SS42）, `receipt_date` | `subcontract:receive` | `∈ {material_sent, partially_received}` | 收货单 + 检验单 + `CONSUME`/`SCRAP` |
| `subcontract.return` | `work_order_operation` | `return_materials` | `operation_id={id}`, `lines`, `return_date` | `subcontract:return` | `qty_sent > 0` 且未全退 | `RETURN_FROM_SUBCONTRACTOR` + `ISSUE_TO_SHIP` |
| `subcontract.adjust` | `work_order_operation` | `adjust_custody` | `operation_id={id}`, `lines[{component_id, qty, direction}]`, `reason`, `adjust_date` | `subcontract:adjust` | 保管余额 ≠ 0 | `inventory_issue`（`SCA`） |
| `subcontract.reverse` | `work_order_operation` | `reverse_transaction` | `transaction_id={params.transaction_id}`, `transaction_date`, `remark`（服务校验事务属于该工序，SS43） | `subcontract:reverse` | 事务存在且非红字 | 红字分录 |
| `subcontract.create_po_line` | `purchase_order` | `create_po_line` | `po_id={id}`, `operation_id={params.operation_id}`, `item_id`, `qty`, `unit_price`, `uom_id` | `subcontract:create` | 工序 `is_outside_processing=1`、无开放行 | PO 行（`line_category='subcontract'`） |
| `subcontract.reject_return` | `delivery_line` | `reject_return` | `delivery_line_id={id}` | `subcontract:reject_return` | `status='received'`、`rejection_disposition='return_to_supplier'`、未倒冲 | 反向分录 |
| `subcontract.over_issue_deduction` | `vendor_invoice` | `create_over_issue_deduction_lines` | `invoice_id={id}`, `operation_id={params.operation_id}` | `subcontract:deduct` | 草稿发票、工序有超耗 | 负向 `VI_LINE_DISCOUNT` 行 |

声明样例（以发料为例，实施时键集以模板文件为准）：

```yaml
authorization:                       # 唯一登记处（SS40）
  permissions:
    issue: subcontract:issue
actions:
  - id: subcontract.issue
    name: 委外发料
    type: api
    path: /api/v1/work_order_operations/{id}/actions/subcontract.issue
    authorization: { permission: subcontract:issue }
action_runtime:
  - action_ref: subcontract.issue
    service: "meta.services.subcontract_service:SubcontractService"
    method: issue_materials
    arg_map:
      operation_id: "{id}"
      lines: "{params.lines}"
      issue_date: "{params.issue_date}"
      from_location_id: "{params.from_location_id}"
      remark: "{params.remark}"
    permission: subcontract:issue
    idempotent: false
    input_schema:
      required: [lines]
ui_actions:
  - action_ref: subcontract.issue
    label: 发料
    permission: subcontract:issue
    visible_when: "subcontract_progress in ['po_open','material_sent','partially_received']"
```

> 三条运行时事实（决定声明怎么写，SS42/SS44）：
> 1. **参数占位**：`arg_map` 只支持整串占位 `{id}` / `{actor}` / `{run_as}` / `{params.x}`；`{params.x}` 缺失时传 `None`（服务侧默认值生效），只有 `{id}` 会因取不到目标而失败。列表元素内部字段**不能**用占位注入（原 `receipt_lines[{work_order_operation_id: {id}}]` 写法不可实现）。
> 2. **错误透传**：`SubcontractError.rule` 被 `_mapped_code` 直接采用，未命中 `error_map` 也原样返回，因此**默认不写 `error_map`**；仅在需要改码时声明。
> 3. **幂等**：`idempotent: false` 是声明层取值；真正防重由 `uq_inv_tx_source_line(tenant, source_event_key, source_line_id)` 保证。同参重复提交撞唯一键 → 返回 `success=false` + 码，**不新增**库存事务。T4 以 DB 计数为准，不断言 HTTP 409（失败统一 400/403/404）。

**不新增动作**（避免双入口）：`resolve_settlement` / `resolve_over_issue` 属发票侧内部解析，由 `vendor_invoice_match_service` 调用；`ensure_operation_snapshot` 由 `create_po_line` 内部兜底；`apply_quality_decision` 复用检验单既有 UD 动作（`inspection.yaml` 已声明），委外只补 `defect_type` 入参。

### 25.4 只读查询与视图（GAP-17）

| # | 视图 | 实现 | 说明 |
|---|---|---|---|
| V-1 | 供应商处库存 | `GET /api/v1/subcontract/custody?party_id=` → `reconcile_custody` | 对标 SAP MBLB；返回按物料汇总的保管段余额 + 差异。台账侧必须复用 `custody_facts(group_by=location,item,party)`，不得另写聚合（SS35） |
| V-2 | 工序余料明细 | `GET /api/v1/subcontract/custody/{operation_id}` → `operation_custody_breakdown` | 单工序在制/余料，供收货前确认；五分量与净额来自同一 `custody_facts(scope=operation)`（SS35） |
| V-3 | 委外执行监控 | `GET /api/v1/subcontract/progress?work_order_id=&party_id=` | 七态列表；前端复用 `work_order_operation` 列表并加 `subcontract_progress` 列（computed 已存在）。API 只读 computed 字段，**不重算**（SS38） |
| V-4 | 委外事务凭证 | `GET /api/v1/subcontract/transactions?operation_id=` | 对标 SAP MB51；过滤唯一依据 = `stock_segment_type='supplier_custody'` + 4 个委外移动类型码；`source_event_key` 只用于幂等，**不得**再用作查询归属条件 |
| V-5 | 停用影响 | `GET /api/v1/subcontract/parties/{party_id}/deactivation-impact` | 复用 GAP-15 的 `supplier_deactivation_impact`，作为供应商详情页「停用前影响」面板 |

落点：`meta/api/subcontract_api.py`（薄 API，不含业务逻辑、不写 SQL）+ `meta/scripts/init_menu_permissions.py` 增补 1 个「委外执行」菜单组（V-1/V-3/V-4），V-2/V-5 嵌入既有详情页。五个视图的数据必须来自 §26.3 收敛后的单一事实层；若某视图需要新口径，先加 `custody_facts` 维度，**不得**在 API 内另起聚合。

### 25.5 守卫与口径订正（GAP-18 / GAP-19）

| # | 规则 | 落点 | 判据 | 错误码 |
|---|---|---|---|---|
| G1 | R-OS-01 | 新增 `meta/core/interceptors/subcontract_guard_interceptor.py`，在 `app_builder` 注册（优先级 52，早于持久化 95）；只处理 `work_definition_operation` | `is_outside_processing` 变化且写入来源标记为 `work_order_snapshot` | `OS_SOURCE_FLAG_READONLY` |
| G2 | R-OS-10 | 同一拦截器，处理 `inventory_issue_line`（按父单事实判定，不读行内冗余字段） | 父单 `issue_type='subcontract_issue'` 且 `status='issued'` 且修改 `qty` | `OS_ISSUE_IMMUTABLE` |
| G3 | R-OS-14 | `location.yaml` 声明 2 条 `validation` 规则（`before_save`、`disposition: block`），不写代码 | `location_type='supplier_site'` ⇒ `party_id` 非空；`party_id` 非空 ⇒ `location_type='supplier_site'`（双向） | `LOCATION_PARTY_INVALID` |
| G4 | R-OS-16 | `create_over_issue_deduction_lines` 内（超耗基数只调 `resolve_over_issue`） | 同一 `over_issue_task_id` 已存在扣款行 | `OS_OVERISSUE_DOUBLE_COUNT` |
| G5 | R-OS-12 | `reconcile_custody` **新增 `strict: bool = False` 形参**（现状无此参数），差异阈值复用模块常量 `_EPS` | `strict=True` 且任一分组差异绝对值 > `_EPS` | `OS_CUSTODY_RECONCILE_FAIL` |
| G6 | R-OS-02 | 工单下达路径（`meta/services/work_order_service.py`，与 GAP-10 `_prepare_rework` 同入口） | 外协工序 `planned_subcontractor_party_id` 为空 / 供应商停用 | `OS_SUPPLIER_REQUIRED` / `OS_SUPPLIER_INACTIVE` |

> 机制边界（SS41）：跨表/依赖既有事实的守卫只能走拦截器；`rules[].triggers` 当前仅由 `state_transition` 消费，扩展其语义属内核变更，不在 P4 范围。拦截器只覆盖 API 写入路径，`manage_api` 与 Excel 导入绕过（与既有 guard 一致，§26.5 记录为已知边界，不新增第二道校验）。

口径订正（本版已回改正文）：R-OS-16 基数补「− 已报废」（否则报废件被重复扣款）；R-OS-14 统一 `LOCATION_PARTY_INVALID`（原 §11-10 写作 `OS_LOCATION_PARTY_MISMATCH`）；GAP-12 方法名订正为 `reconcile_custody`。G5 默认 `strict=False`，保持现有只读报表行为不变。

### 25.6 测试补齐（GAP-20 / GAP-21）

| 组 | 用例 | 覆盖 |
|---|---|---|
| T1 守卫 | G1–G3 各 2 例（命中 / 不命中） | R-OS-01/10/14 |
| T2 口径 | 超耗基数含报废、`OS_OVERISSUE_DOUBLE_COUNT`、`strict=True` 抛错；**工单净额 = Σ 工序净额**（含调整，锁 R5 行为变更） | R-OS-16/12、SS35/SS36 |
| T3 错误码 | 7 个零测试码 + `OS_WO_CLOSE_CUSTODY_BALANCE`，每码正反各 1 | GAP-20 |
| T4 动作契约 | `/api/v2/action/subcontract.{issue,receive,return}`：成功断言单据号；无权限断言 `success=false` + `error_code`；同参重复提交断言「`inventory_transactions` 计数不增」（**不绑 409**，SS44） | GAP-16 |
| T5 E2E | `tests/e2e/` 一条最小链路：发料 → 收货（含报废）→ 退料 → 冲销 | GAP-21 |
| T6 单源 lint | ① `visible_when` 中状态名 ⊆ `SUBCONTRACT_PROGRESS_STATES`；② 动作/运行时/UI 的权限码 ⊆ 顶层 `authorization.permissions`；③ `subcontract_service.py` 内不得新增 `ty.code IN (` 字面量（必须用 `CUSTODY_*_CODES`）；④ `computation_service` 不得再出现 `arrived_qty - ` 内联净收 | SS38–SS41 |

### 25.7 分期（P4 内部顺序，每段可独立发布）

| 段 | 内容 | 依赖 | 完成判据 |
|---|---|---|---|
| P4-0 | 单源收敛（§26.3 R1–R5，纯内部重构，不改对外契约） | — | characterization 测试先锁现状，T2/T6 全绿 |
| P4-A | 动作声明（§25.3 八条 + 权限清单 + `ui_actions` + A1 服务回填/校验） | P4-0 | 动作入口可调，T4 全绿 |
| P4-B | 薄 API + 五个视图 + 菜单（§25.4） | P4-0、P4-A | V-1..V-5 可查，验收 14 成立 |
| P4-C | 六条守卫（§25.5） | P4-0 | T1/T2 全绿，验收 15 成立 |
| P4-D | 测试补齐 + E2E（§25.6） | P4-A/B/C | T3/T5 全绿 |

### 25.8 明确不做

- 不新建委外执行单据对象，不建独立前端页面框架/新路由文件（走 `action_runtime` + 既有列表页）；
- 不做同供应商连续工序直转（S-04）、不做索赔单（R-OS-22 维持 P3 未实现）、不改造既有投影与事务语义；
- 不做委外专用报表引擎或看板（V-1..V-5 即为查询上限）。

---

## 26. 单一事实审视下的执行面实施细化（P4）

> 本节只回答「怎么改」。规则内容以 §1–§24 为准，口径裁定见 §2.3 SS35–SS44。原则：**先收敛事实，再加出口**；出口只依赖一个方法。

### 26.1 三类问题与影响

| 类型 | 条目 | 现状 | 若不处理的后果 |
|---|---|---|---|
| 事实多实现 | SS35 / SS36 / SS37 / SS38 | 保管净额 5 处聚合、净收 2 处、调整符号 2 种表述、`issued` 一码两义 | 新增 5 个只读出口 × 5 处实现 = 25 种不一致组合；「供应商处库存」与「工序余料」对不上账 |
| 声明多副本 | SS39 / SS40 / SS42 / SS43 | 状态枚举 3 处、权限码 5 处、参数注入越界、挂载对象错位 | 改一个状态/权限要改 5 个文件；`receive` 动作按原文声明**无法解析**；`create_po_line` 取不到 `{id}` |
| 机制与验证选错 | SS41 / SS44 | 守卫拟新建模块 + YAML `triggers`；幂等拟断 HTTP 409 | `triggers` 只服务 `state_transition`，守卫形同虚设；409 不存在，测试永远红 |

### 26.2 证据（均为只读核查，行号为当前工作树）

| 结论 | 证据 |
|---|---|
| 净额归属两套 | `subcontract_service._operation_custody_qty`（`_operation_custody_qty` L1555，按 `source_doc_type='work_order_operation'`）vs `work_order_custody_net`（L1686，按 `source_line_id ∈ work_order_components`），后者且未计调整 |
| 调整符号自相矛盾 | `operation_custody_net`（L1742）注释「+ Σ调整」，代码 `− adjust`；`operation_custody_breakdown`（L1755）注释「净出库，已扣减」 |
| 发料量一码两义 | `_assert_issue_limit`（L1609）局部 `issued` = `_issued_qty()`（净发料，不扣耗用/退料/报废、不加调整）；`resolve_over_issue`（L1433）同名项为超耗基数 |
| 超耗基数代码已含报废 | `resolve_over_issue` 现式为 `发料 − 耗用 − 退料 − 报废`，与 v1.14 订正后的 R-OS-16 一致，**代码无需改**，只需统一命名与注释 |
| 净收两套实现 | `computation_service._compute_subcontract_progress` 内联 `SUM(arrived_qty − rejected_qty)`，注释自述「与 `_received_net_qty` 一致」；真源为 `SubcontractService._received_net_qty`（L1189） |
| 参数注入能力边界 | `meta/core/service_action.py::_resolve` 只认整串占位 `{id}/{actor}/{run_as}/{params.x}`，其余原样透传；`{params.x}` 缺失传 `None`，仅 `{id}` 会失败 |
| 错误码无需映射 | `service_action._mapped_code`（L168）依次取 `rule`/`code`/`error_code`，未命中映射即返回原码；`SubcontractError`（L197）带 `rule`，故默认不写 `error_map` |
| 守卫机制只有拦截器 | `meta/core/app_builder.py` 已注册 20+ `*GuardInterceptor`（含 `ActionPermissionInterceptor`）；`rules[].triggers` 仅被 `state_transition` 消费；`document_invariants` 只管本对象过账态只读 |
| `reconcile_custody` 无 strict | L1780 签名为 `(supplier_location_id, custodian_party_id)`，G5 需新增形参 |
| 移动类型组合重复 | `(TXN_CONSUME, TXN_SCRAP, TXN_TRANSFER_OUT)` 在净额、明细、超耗三处各写一遍，无 `CUSTODY_*_CODES` 常量 |

### 26.3 P4-0：单源收敛（先做，纯内部重构）

**R1 提取 `custody_facts`（唯一事实查询）**

```python
def _custody_facts(self, *, operation_id=None, work_order_id=None, item_id=None,
                   location_id=None, party_id=None, group_by=None) -> dict:
    """返回五分量 + 净额；所有保管口径的唯一实现。"""
    # 发料 / 调整：inventory_issue_lines.work_order_operation_id
    # 耗用 / 退料 / 报废：inventory_transactions.source_doc_type='work_order_operation'
    #                     AND source_doc_id = :operation_id
    # 共同限定：stock_segment_type='supplier_custody'
    # 工单级：source_doc_id IN (SELECT id FROM work_order_operations WHERE work_order_id=:wo)
    return {'issued_qty': ..., 'consumed_qty': ..., 'returned_qty': ...,
            'scrapped_qty': ..., 'adjusted_qty': ..., 'net_qty': ...}
```

替换清单（改完这 4 处，`grep` 结果里不应再有第二种归属写法）：

| 调用方 | 改法 |
|---|---|
| `operation_custody_net` | `return self._custody_facts(operation_id=op_id)['net_qty']` |
| `operation_custody_breakdown` | 同一方法取五分量，只做展示整形 |
| `work_order_custody_net` | `self._custody_facts(work_order_id=wo_id)['net_qty']`；**删除**两条自写 SQL |
| `reconcile_custody` | 台账侧 `group_by=('location','item','party')`；余额侧仍读投影（对账两端，不算双源） |

**R2 常量收敛**：在 `TXN_*` 同处新增

```python
CUSTODY_OUTFLOW_CODES = (TXN_CONSUME, TXN_SCRAP, TXN_TRANSFER_OUT)
CUSTODY_ADJUST_CODES = (TXN_ADJUST_IN, TXN_ADJUST_OUT)
```

替换三处字面量；`T6` lint 断言不再出现 `ty.code IN (` 直接枚举。

**R3 符号与命名订正（不改行为）**：三处注释统一为 `净额 = 发料 − 耗用 − 退料 − 报废 − 调整`（`adjusted_qty` 语义固定为「净出库 = 盘亏 − 盘盈」）；`_assert_issue_limit` 局部变量改名 `net_issued`，并在 docstring 标注「R-OS-05 发料上限口径，不是超耗」。

**R4 净收下沉**：把净收实现收敛为一个可复用函数（`received_net_qty(ds, po_line_id)`，置于 `SubcontractService` 静态方法或 `meta/services/subcontract_metrics.py`），`computation_service` 与 `_received_net_qty` 同源调用；V-3 只读 computed 字段。

**R5 唯一的行为变更**：`work_order_custody_net` 计入调整后，关单守卫 `OS_WO_CLOSE_CUSTODY_BALANCE` 判据变严（此前盘亏/盘盈不影响关单）。执行顺序固定为：
1. 先写 characterization 测试，记录旧工单净额；
2. 改 R1；
3. T2 断言「新工单净额 = Σ 各工序净额」且含调整；
4. 若某历史工单由可关变不可关，属**修正**，在 §23 变更记录中列明，不回退。

### 26.4 P4-A/B/C 依赖收敛结果的具体落点

| 段 | 依赖的收敛项 | 说明 |
|---|---|---|
| P4-A 动作声明 | R3（命名）、A1 服务小改 | `receive_and_consume` 增 `operation_id=None`：行内 `work_order_operation_id` 缺省时回填，存在且 ≠ 该工序 → `OS_OPERATION_MISMATCH`；`reverse_transaction` 增 `expect_operation_id=None`，传入时必须等于事务所属工序 |
| P4-B 只读出口 | R1、R4 | 五个视图只调 `custody_facts` / `resolve_over_issue` / computed 字段 / `supplier_deactivation_impact`；API 内 0 条 SQL |
| P4-C 守卫 | R1（G4 基数） | G1/G2 一个拦截器类、一次注册；G3 两条声明式规则；G5 只加 `strict` 形参与错误抛出；G6 复用下达入口 |
| P4-D 测试 | 全部 | T2 锁 R5；T6 锁 SS38–SS41；T4 锁 SS42/SS44 |

### 26.5 已知边界（审视后确认「不视为问题」）

- 拦截器只覆盖 API 写入，`manage_api` 与 Excel 导入绕过 —— 与既有 `customer_invoice_guard_interceptor` 同等强度，不为此新增第二道校验。
- `reconcile_custody` 的余额侧读 `inventory_balances` 投影、台账侧读事务 —— 这是对账的两端，不是双源；判定阈值统一用模块常量 `_EPS`。
- `OS_*` 域码不迁入 `meta/core/error_codes.py`（该层只有平台码）；域码真源 = §7 规则表 + 服务内 `rule` 字符串。P4 只新增 R-OS-27 的两个码（`OS_OPERATION_MISMATCH`、`OS_TRANSACTION_NOT_IN_OPERATION`），并为 R-OS-12 已定义的 `OS_CUSTODY_RECONCILE_FAIL` 补实现（当前代码 0 命中）。
- 不重构 `apply_quality_decision` 的既有入参，委外只通过 `defect_type` 透传。

### 26.6 验证入口（统一）

```powershell
python d:\filework\test.py --file <用例文件路径>    # 单文件；--failed 复跑，禁 pytest
```

| 段 | 最小验证 |
|---|---|
| P4-0 | `custody_facts` 单测 5 例（空 / 仅发料 / 含退料 / 含报废 / 含调整）+ 工单=Σ工序 1 例 + T6 lint |
| P4-A | 8 个 action 各 1 次成功 + 1 次无权限；`receive` 行归属缺省/冲突各 1 例 |
| P4-B | 5 个 `GET` 返回结构与 §25.4 列一致；V-3 与列表 computed 值逐行相等 |
| P4-C | G1–G6 命中/不命中各 1；`strict=True` 抛 `OS_CUSTODY_RECONCILE_FAIL` |
| P4-D | 一条 E2E：发料 → 收货（含报废）→ 退料 → 冲销，单据号与事务数断言 |


