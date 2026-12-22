# DocFlow `create_from_*` 盘点与 CAP-10 试点（L25 S6）

> 日期：2026-12-22
> 范围：`meta/services/` 全部含 `def create_from_` 的 18 个服务文件（`grep -rl 'def create_from_' meta/services`）
> 依据：[spec-doc-flow-metadata-platform-2026-12-22.md](./spec-doc-flow-metadata-platform-2026-12-22.md) §4.7、[plan-doc-flow-metadata-platform-2026-12-22.md](./plan-doc-flow-metadata-platform-2026-12-22.md) S6
> 状态：S6-01 盘点完成；S6-02/03/04 销售履约试点已选域并落码（见 §3）

## 1. 分类判据

| 分类 | 判据 | 处理 |
|---|---|---|
| A 可声明化 | 纯字段映射/过滤/条件/数量/拆分合并/码表转换 | `doc_flow_rule` + 通用规则运行；service 留薄包装 |
| B 需代码 hook | 声明式主体 + 少量特殊业务规则/副作用（取号、金额/费率计算、特殊字段） | 声明式主体 + 注册代码 hook + service wrapper |
| C 永久专属 | 复杂状态机/跨聚合/非单据流语义/多来源金额调度 | 保留专属服务，必须复用 `doc_flow_conversion`/DocFlow 助手并登记 owner/原因 |

## 2. 全量盘点（18 服务文件）

| # | 服务文件 | 入口（行号） | 调用方入口 | 共用助手/规则现状 | 核心逻辑（映射/条件/拆分合并/数量/取号/边/幂等/副作用） | 分类 | 理由 |
|---|---|---|---|---|---|---|---|
| 1 | `meta/services/transfer_order_from_allocation.py` | `create_from_allocation` L100 / handler L468 | 调拨 Action | 使用转换边/取号助手 | 校需求分配→过滤可转分配→建调拨单头行→写回分配状态→写转换边 | B | 映射可声明；分配状态回写与取号需 hook |
| 2 | `meta/services/supplier_negotiation_service.py` | `create_from_requisition` L403 | 寻源 Action | 无规则；行关联字段回写 | 请购单/行状态校验、防重复占用、按请购行生成询价行、写 `requisition_line_id` | B | 主体可声明；状态门禁与防重复占用需 hook |
| 3 | `meta/services/service_invoice_service.py` | `create_from_work_order` L267 | 服务发票 Action | 调 CustomerInvoiceService.create_manual | 工单终算快照→发票草稿；保修减免、运费行、重复开票校验、客户账户推导 | C | 复用发票金额/优惠/行规则体系，非简单抄单；待发票域整体收敛 |
| 4 | `meta/services/requisition_po_conversion.py` | `create_from_requisition_handler` L440（核心 `RequisitionToPoService.convert`） | 请购转采购 Action | 服务内转换主流程 | 组装采购单头与行；转单主逻辑在 `RequisitionToPoService`，含状态与取号 | B | 声明式主体 + 状态/取号 hook |
| 5 | `meta/services/receipt_actions.py` | `create_from_schedule_handler` L141 | 收货 Action | 调 `ReceiptService`、写计划行边 | 从采购订单计划行生成收货草稿：`source_doc_id`/`lines`，写计划行边 | B | 入口薄；计划行约束/边写入沿用既有 helper |
| 6 | `meta/services/receipt/creation_mixin.py` | `create_from_transfer_order` L146（`_write_transfer_edges` L184） | ReceiptService | `attach_edge` 写调拨收货边 | 调拨单发运余量 = `qty_shipped - qty_received`，建收货头行并写边，失败降级 | B | 数量差与建头行可 hook；边已用统一助手 |
| 7 | `meta/services/quality_inspection_service.py` | `create_from_receipt` L973 | 质检 Action | 行级幂等键 | 收货行转质检：幂等键去重、跳过非检验项/数量异常/服务项、来源关联 | B | 条件过滤可声明；幂等键与跳过规则需 hook |
| 8 | `meta/services/inventory_issue_service.py` | `create_from_allocation`（入口委托） | 出库 Action | 委托 `inventory_issue_from_allocation` | 出库单来源于需求分配的入口包装（校验/响应） | B | 当前为薄封装；与 #9 同域收敛 |
| 9 | `meta/services/inventory_issue_from_allocation.py` | `create_from_allocation` L113/L202 | InventoryIssueService | 使用 `allocate_conversion_number`、`write_conversion_edge` | 需求分配→出库单：active 校验、幂等回放、分配量≤需求行、charge_basis 推出库类型、事务外取号 | B | CAP-10 一期已抽共用助手；声明主体 + 取号/校验 hook |
| 10 | `meta/services/inventory_issue_actions.py` | `create_from_allocation_handler` L59 | 出库 Action | 调 InventoryIssueService | 收敛 `allocation_id`/`demand_allocation_id`，注入用户上下文并调服务 | B | 入口 wrapper，跟随 #9 |
| 11 | `meta/services/freight_order_service.py` | `create_from_delivery` L187 | FreightOrder Action | **S6 试点**：规则 `delivery_to_freight_order_line` + map_hook（flag 控制） | 发运估算→draft 运费单：数量=重量×趟次(缺省 1)、单价=估算÷数量、金额 0 待 rate；取号 FRT；承运商解析；建头+行 | **B（试点已迁移）** | 低风险单一来源、无金额即冻结副作用；见 §3 |
| 12 | `meta/services/freight_order_actions.py` | `create_from_delivery_handler` L49 | 运费单 Action | 调 FreightOrderService | 校验 `delivery_id`，透传 payload，统一成功/失败响应 | B | 入口 wrapper，跟随 #11 |
| 13 | `meta/services/customer_invoice_actions.py` | `create_from_shipment_handler` L65 / `create_from_schedule_handler` L94 / `create_from_service_confirmation_handler` L130 | 销售发票 Action | 调 CustomerInvoiceService 对应 mixin | 三个开票入口：参数校验、默认日期、透传 lines/schedule_ids、领域错误码映射 | C | 跟随发票域（#14/#15/#16）；动作层本身薄但依赖复杂发票引擎 |
| 14 | `meta/services/customer_invoice/schedule_mixin.py` | `create_from_schedule` L158 / `create_from_service_confirmation` L242 | CustomerInvoiceService | 边写入在过账 `_write_doc_flow_edges`（规则 `billing_schedule_to_customer_invoice` / `service_confirmation_to_invoice_line`） | 期次→发票：一期分次/多期合并，累计开票金额上限、订单匹配、净额计算 | C | 计划期次累计额度/合并拆分与金额分摊属发票域复杂语义；需 S7 表单服务后再评估 |
| 15 | `meta/services/customer_invoice/creation_mixin.py` | `create_from_shipment` L38 | CustomerInvoiceService | 规则 `shipment_to_customer_invoice`（过账时 `attach_edge`） | 发货→发票草稿：退货禁开、状态校验、arrival basis（收货量/锚 SO 行）、可开票量、订单行金额基数按比例拆、发票取号、头行插入与重算 | C（后续 B） | 行映射可声明，但金额分摊/发票头取号/arrival basis/部分开票依赖发票金额引擎；当前保留专属路径，待 S7 表单服务后按 B 迁 |
| 16 | `meta/services/customer_invoice/consumption_mixin.py` | `create_from_consumption` L40 | CustomerInvoiceService | 规则 `consignment_settlement_line_to_vendor_invoice_line` 同域；边在过账写 | 寄售消耗行→发票：剩余可开票量查边聚合、来源校验、金额计算、建头行 | C | 依赖边消耗聚合 + 发票金额引擎，非纯映射 |
| 17 | `meta/services/asset_lifecycle_service.py` | `create_from_receipt` L450 / `create_from_inventory_issue` L538 | 资产 Action | 无规则；直接写 `equipment` | 收货/领用→设备卡：按 ASSET 行拆分建卡、设备编号分配、发 `ASSET_REGISTERED` 事件 | C | 目标是资产卡（非单据流行），含编号/事件/拆分副作用，登记永久专属 |
| 18 | `meta/services/asset_lifecycle_actions.py` | `create_from_receipt` / `create_from_inventory_issue` 入口 | 资产 Action | 调 AssetLifecycleService | 资产建卡动作入口与响应封装 | C | 跟随 #17 |

### 2.1 统计

- 合计 **18** 服务文件全覆盖（无遗漏）。
- A：0；B：11（#1–#2、#4–#12）；C：7（#3、#13–#18）。
- 说明：#13 为发票域动作入口，按「跟随所属域」与 #14–#16 一并归 C；#8/#10/#12 为 wrapper，跟随其核心服务分类。

## 3. S6-02/03/04 试点冻结：销售履约域 `freight_order.create_from_delivery`

### 3.1 选域理由（高频/低风险/可声明化）

- 销售领域内 `customer_invoice.create_from_*` 三条主链路当前均依赖发票金额分摊/期次累计/编号引擎（C），直接迁移风险高；
- `freight_order.create_from_delivery` 位于销售发运下游履约计费，输入全部来自 `delivery` + payload，输出为 draft 头+单行，无状态机/金额冻结副作用（金额恒 0，rate 才冻结），规则可声明且仅需一个 map_hook 表达公式，适合作为第一个 A/B 试点；
- 旧路径保留，通过 feature flag `DOC_FLOW_PILOT_FREIGHT_FROM_DELIVERY`（默认 false）切换；回滚 = 置 false，无需改库。

### 3.2 实现

- 规则声明：[platform_baseline.yaml](../config/doc_flow_rules/platform_baseline.yaml) 新增 `delivery_to_freight_order_line`（`source_bo=delivery`、`target_bo=freight_order_line`、`source_qty_field=chargeable_weight`、`target_qty_field=qty`、`pool=billing`、`map_hook=doc_flow.hook.delivery_freight_line_map`）；`delivery.yaml` 声明 `doc_flow.pools: [billing]`。
- 注册 hook：[doc_flow_runtime_hooks.py](../core/doc_flow_runtime_hooks.py) 内置 `doc_flow.hook.delivery_freight_line_map`（kind=`doc_flow_map_hook`，平台代码 callable，非租户脚本）：
  - `qty = round(weight × trips, 4)`（任一 ≤0 退化为 1.0）；
  - `unit_price = round(estimate / qty, 4)`（estimate ≤0 为 0）；
  - `description = 发运 {delivery_no} 运费（估算 {estimate|未给}）`；payload 给定 `rate_record_id` 时映射。
- 服务薄包装：[freight_order_service.py](../services/freight_order_service.py) `_map_delivery_line_via_pilot_rule` 复用 `build_mapping_plan` / `build_row_data` + `run_map_hook` 产出 line 字段；头/取号/建单/响应保持原逻辑不变；规则缺失或 hook 不可用 fail-closed `FRT_RULE_UNAVAILABLE`（不静默回落）。
- 迁移与种子：[v675__doc_flow_pilot_freight_rule.py](../migrations/v675__doc_flow_pilot_freight_rule.py) 幂等 upsert 平台基线规则（verify/rollback/migrate_pg 6 契约）；声明目录与 DB 基线一致（24 条）。

### 3.3 验证（golden / parity）

- 新测试：[test_doc_flow_pilot_freight_parity.py](../tests/service/freight/test_doc_flow_pilot_freight_parity.py) **8 passed**：
  - 默认 payload、payload 覆盖（重量/趟次/估算/日期/承运商）、零估算退化：flag off/on 新旧响应与 DB 行字段逐项一致（单号前缀、行数量/单价/金额/说明、头估算快照）；
  - 未发运交付单：新旧同报 `FRT_DELIVERY_STATE`；
  - 回滚演练：flag 置 false 后输出与旧路径一致且默认值为 false；
  - 规则缺失 fail-closed：`FRT_RULE_UNAVAILABLE`；
  - v675 迁移 verify/幂等/rollback。
- 既有回归：`test_freight_order_p2b.py` 全通过（旧路径默认行为不变）。

### 3.4 后续（不在 S6）

- `customer_invoice.create_from_shipment` 等发票域链路待 S7 表单服务/聚合能力落地后按 B 类缩减为「声明式 + hook」；
- 其余 B 类域（调拨/出库/收货/质检等）按同一协议逐域灰度，先补 parity 再切 flag。
