# Spec: 统一交付对象（Unified Delivery）

> 版本: v0.2（草案，2026-11-18，新增退货类型 §4.5.1）
> 定位: 把出站交货、入站交货、内部调拨三种方向收敛到同一个交付对象，方向由 from/to 派生，状态收敛为一条可选里程碑链。
> 现状: `shipments` / `receipts` / `transfer_shipments` 三套对象、三套状态机、三张行表。
> 关联: `meta/schemas/shipment.yaml`、`receipt.yaml`、`transfer_shipment.yaml`、`transfer_order.yaml`、`document_type.yaml`

---

## 1. 背景与目标

### 1.1 问题

同一件事（"一批货从 A 点移动到 B 点"）在系统里存在三份实现：

- 出站：`shipments` + `shipment_lines`，8 态物流过程
- 入站：`receipts` + `receipt_lines`，4 态过账制
- 内部：`transfer_shipments` + `transfer_shipment_lines`，3 态过账制

三者字段重合约 50%，状态语义同构但枚举各写一套，导致台账、报表、待办、权限都要写三遍；且内部调拨缺少在途与接收差异表达（靠 `transfer_order.closed` 倒推）。

### 1.2 目标

1. 用**一个交付对象**承载 outbound / inbound / internal 三种方向；
2. 方向由 `from`/`to` 派生，不作为独立业务维度分裂对象；
3. 状态收敛为**一条里程碑链**，节点是否启用由单据类型配置决定；
4. ASN 与签收（POD）视为里程碑节点，而非新增对象；
5. 保留订单层（销售/采购/调拨订单）不变，只统一执行层；
6. 在途库存有明确承载点：虚拟位置 + 货权归属，见 §4.9；
7. 退货同样用交付对象表达，不新增对象：它是"订单类型 × 方向"上的另外两个组合，见 §4.5.1。

### 1.3 非目标

- 不合并销售订单 / 采购订单 / 调拨订单（订单层与交付层是两层，见 §7.1）；
- 不重写现有库存过账与会计逻辑（只接入统一对象）；
- 不在本期改造前端全部页面，仅新增统一台账只读视图；
- 不引入新的状态机引擎，里程碑仍走既有状态机配置机制。

### 1.4 核心决策

```
delivery = (from, to, 里程碑链, 能力配置)
direction = f(from, to)      // 派生，不落库或仅作冗余校验
status    = 已达成的最远里程碑   // 单值，允许跳跃
```

方向只决定三件事：**谁推进该节点、谁可见、过账往哪边记**。方向不决定状态集合。

---

## 2. 现状盘点

### 2.1 头表字段对照

| 语义 | shipments | receipts | transfer_shipments |
|---|---|---|---|
| 单号 | `delivery_no` | `receipt_no` | `shipment_no` |
| 订单引用 | `order_id` | `source_doc_type/id/no` | `transfer_order_id` |
| 对手方 | `ship_to_party_id` | `received_from_party_id` / `supplier_party_id` | 无（内部） |
| 地点 | `ship_from_location_id` | `deliver_to_location_id` | 无（取订单） |
| 日期 | `planned_ship_date` / `actual_ship_date` | `receipt_date` | `ship_date` |
| 到达 | `actual_arrival_date` | `actual_arrival_date` | 无 |
| 承运 | `carrier_name` / `tracking_no` / `waybill_no` | 无 | `carrier_name` / `waybill_no` |
| 签收 | `signature_ref` | 无 | 无 |
| 供应商送货单 | 无 | `supplier_delivery_no` | 无 |
| 组织 | 无 | `org_id` / `purchase_org_id` / `inventory_org_id` | 无（取订单） |
| 冲销 | `reversed_at` / `reversal_reason` | `reversal_of_receipt_id` / `reversed_at` | 无 |
| 项目 | `project_id` | `project_id` | 无 |
| 备注/时间戳 | `remark` / `created_at` / `updated_at` | 同左 | 同左 |

**结论**：共同骨架 8 个字段，语义可映射 3 个，方向专属各 11~13 个。

### 2.2 状态枚举对照

| 对象 | 枚举 | 节点数 |
|---|---|---|
| shipments | draft / released / staged / shipped / delivered / closed / reversed / cancelled | 8 |
| receipts | draft / posted / reversed / cancelled | 4 |
| transfer_shipments | draft / posted / cancelled | 3 |

其中 `receipts` 与 `transfer_shipments` 的 `posted` 是过账节点；`shipments` 的 `delivered` 混含"送达 + 签收"，出库是否在 `shipped` 时过账待确认（TBD-3）。

### 2.3 行表字段对照

| 语义 | shipment_lines | receipt_lines | transfer_shipment_lines |
|---|---|---|---|
| 父引用 | `delivery_id` | `receipt_id` | `transfer_shipment_id` |
| 行号 | 无 | `line_no` | `line_no` |
| 计划行 | `schedule_id` | `schedule_id` | `transfer_order_line_id` |
| 订单行 | `order_line_id` | `order_line_id` | `transfer_order_line_id` |
| 物料/单位 | `item_id` / `uom_id` | `item_id` / `uom_id` | 取订单行 |
| 数量 | `qty` | `qty_received` / `qty_rejected` | `qty` |
| 批次/序列/包装 | `lot_no` / `serial_no` / `hu_no` | 同左 + `hu_type` | 无 |
| 上架库位 | 无 | `putaway_location_id` | 无 |
| 拒收 | 无 | `rejection_reason_code` / `rejection_disposition` | 无 |
| 冲销 | 无 | `reversal_of_line_id` | 无 |

---

## 3. 头部产品研究

### 3.1 两种流派

| 流派 | 产品 | 实现 |
|---|---|---|
| 单对象 + 类型 | SAP ECC/S/4HANA | `LIKP`/`LIPS` 一张表，`LFART`（TVLK 配置）区分出站 LF / 入站 EL |
| 单对象 + 类型 | Odoo | `stock.picking` + `picking_type_id`（incoming/outgoing/internal） |
| 半统一 | D365 SCM | `Load` 统一，Shipment 仍分 inbound/outbound 实体 |
| 分对象 | NetSuite | Item Fulfillment vs Item Receipt |
| 分对象 | D365 Business Central | Posted Sales Shipment vs Posted Purchase Receipt |
| 分对象 | Oracle EBS | Shipping Execution vs Purchasing Receiving |
| 分对象 | SAP Business One | Delivery Note vs Goods Receipt PO |
| 分对象 | 金蝶云星空 | 销售出库单 vs 采购入库单 |
| 分对象 | WMS 系 | Shipment/Wave vs ASN |

### 3.2 判定规律

- 统一的都是**装运 / 库存移动**语义：方向只是属性，不决定会计科目；
- 分开的都是**过账凭据**语义：方向直接决定借贷与成本层，因此必须是不同类型；
- 因此分界点是：**方向是否绑定独立的过账主体与凭证**。

本项目出 / 入 / 内部同属一个法人、同一套库存组织与凭证体系，方向不产生独立凭证类型，满足统一前提；SAP 与 Odoo 即为先例。

---

## 4. 统一模型

### 4.1 对象

| 对象 | 表名 | 说明 |
|---|---|---|
| `delivery` | `deliveries` | 交付头，覆盖 outbound / inbound / internal |
| `delivery_line` | `delivery_lines` | 交付行，数量按里程碑分段累加 |
| `delivery_type` | 复用 `document_types` 扩展 | 单据类型 + 里程碑序列配置 |

`delivery_type` 默认扩展 `document_type`（新增 `milestone_flow` 等配置字段），不新建配置表；若后续类型数量超过 20 且需独立维护界面，再单列（TBD-5）。

### 4.2 头表字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int PK | 是 | |
| `delivery_no` | string(40) | 是 | 业务号，三种方向共用；编号规则按 `doc_type` 生成 |
| `doc_type` | string(32) | 是 | 指向 `delivery_type`，如 `sales_delivery` / `purchase_delivery` / `internal_transfer` |
| `direction` | string(10) | 是 | `outbound` / `inbound` / `internal`；由 from/to 派生后冗余存储，用于索引与校验 |
| `order_id` | int FK | 否 | 统一订单引用（销售/采购/调拨订单） |
| `order_no` | string(40) | 否 | 冗余订单号，便于列表与检索 |
| `from_party_id` | int FK | 否 | 发出方（客户/供应商/内部组织） |
| `from_location_id` | int FK | 否 | 发出库位/地点 |
| `to_party_id` | int FK | 否 | 接收方 |
| `to_location_id` | int FK | 否 | 接收库位/地点 |
| `to_address_text` | string(200) | 否 | 收货地址快照 |
| `carrier_name` | string(80) | 否 | 承运商 |
| `tracking_no` | string(80) | 否 | 追踪号 |
| `waybill_no` | string(40) | 否 | 运单号 |
| `asn_no` | string(40) | 否 | 供应商 ASN 号（inbound 用；等价现状 `supplier_delivery_no`） |
| `title_transfer_point` | string(16) | 是 | 货权转移点：`pickup` / `departure` / `arrival` / `acceptance`，默认值由 `doc_type` 给出，见 §4.9.4 |
| `planned_date` | date | 否 | 计划交付日 |
| `shipped_at` | datetime | 否 | 发货时刻（本方或对方） |
| `arrived_at` | datetime | 否 | 到达/签收时刻 |
| `posted_at` | datetime | 否 | 过账时刻（outbound/inbound 单侧） |
| `posted_out_at` | datetime | 否 | 调拨发出过账（internal / 跨组织） |
| `posted_in_at` | datetime | 否 | 调拨接收过账（internal / 跨组织） |
| `pod_ref` | string(200) | 否 | 签收凭据（图片/签名/回单号），等价现状 `signature_ref` |
| `pod_received_at` | datetime | 否 | 签收回传时刻 |
| `status` | string(20) | 是 | 已达成的最远里程碑，见 §4.4 |
| `org_id` | int FK | 否 | 库存组织 |
| `purchase_org_id` | int FK | 否 | 采购组织（inbound） |
| `project_id` | int FK | 否 | 项目 |
| `source_doc_type` | string(32) | 否 | 来源单据类型 |
| `source_doc_id` | int | 否 | 来源单据 ID |
| `source_doc_no` | string(40) | 否 | 来源单据号 |
| `reversal_of_id` | int FK | 否 | 红字原单 |
| `reversed_at` | datetime | 否 | 冲销时刻 |
| `reversal_reason` | string(200) | 否 | 冲销原因 |
| `reason_code` | string(32) | 否 | 业务原因码（退货/差异等） |
| `received_by` | string(40) | 否 | 收货/签收人 |
| `linked_delivery_id` | int FK | 否 | 跨组织拆单时的配对单据 |
| `remark` | text | 否 | |
| `created_at` / `updated_at` | datetime | 是 | |

### 4.3 行表字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int PK | 是 | |
| `delivery_id` | int FK | 是 | 父单据 |
| `line_no` | int | 是 | 行号 |
| `schedule_id` | int FK | 否 | 计划行 |
| `order_line_id` | int FK | 否 | 订单行 |
| `item_id` | int FK | 是 | 物料 |
| `uom_id` | int FK | 是 | 单位 |
| `planned_qty` | decimal | 是 | 计划数量 |
| `shipped_qty` | decimal | 否 | 已发数量 |
| `arrived_qty` | decimal | 否 | 已到/已签数量 |
| `posted_qty` | decimal | 否 | 已过账数量 |
| `rejected_qty` | decimal | 否 | 拒收数量（inbound） |
| `rejection_reason_code` | string(32) | 否 | 拒收原因 |
| `rejection_disposition` | string(32) | 否 | 拒收处置（退货/换货/让步接收） |
| `lot_no` / `serial_no` / `hu_no` / `hu_type` | string | 否 | 批次/序列/包装 |
| `putaway_location_id` | int FK | 否 | 上架库位（inbound） |
| `reversal_of_line_id` | int FK | 否 | 行级冲销原行 |
| `status` | string(20) | 是 | 行级里程碑，取值同头表 |
| `created_at` / `updated_at` | datetime | 是 | |

### 4.4 里程碑枚举

只保留 5 个进度节点 + 3 个终态。备货、在途细分**不作为状态**，用时间戳与库存位置表达。

| # | 里程碑 | Stage | 含义 | 记录方 | 默认 |
|---|---|---|---|---|---|
| 1 | `draft` | preparation | 草稿 | 本方 | 是 |
| 2 | `released` | preparation | 已下达，等待执行 | 本方 | 否 |
| 3 | `shipped` | fulfillment | 已发运（inbound 即供应商 ASN 发货） | from 方 | 否 |
| 4 | `arrived` | fulfillment | 已到达 / 已签收（POD 记于此时） | to 方 | 是 |
| 5 | `posted` | settlement | 已过账（出库 / 入库 / 调拨双侧） | 本方 | 是 |
| 6 | `closed` | settlement | 已关闭 | 本方 | 是 |
| 7 | `reversed` | closure | 已红冲 | 本方 | 终态 |
| 8 | `cancelled` | closure | 已取消 | 本方 | 终态 |

规则：

- **默认最小链为 `draft → arrived → posted`**：只管到货、直送入库等场景不需要 `shipped`；
- `released` / `shipped` 按单据类型启用，未启用则不出现在状态与表单中；
- `status` = 已达成的最远里程碑，允许跳跃；
- 备货/装车只记 `staged_at` 时间戳；在途由「已 `shipped`」+ `transit` 库存位置表达，均不设状态；
- 调拨双侧过账不设两个状态：`posted` 表示双侧完成，时刻分别记 `posted_out_at` / `posted_in_at`；
- 进入终态后不可回退。

### 4.5 单据类型配置

核心只有一项：里程碑序列。其余是字段级必填开关。

| 配置项 | 含义 | sales_delivery | purchase_delivery | internal_transfer |
|---|---|---|---|---|
| `milestone_flow` | 本类型启用的里程碑（有序） | `released→shipped→arrived` | `arrived→posted` | `shipped→arrived` |
| `asn_required` | `shipped` 时必填 ASN 号 | 否 | 可配 | 否 |
| `pod_required` | `arrived` 时必填签收凭据 | 否（POD 落地后开启） | 否 | 否 |
| `rejection_enabled` | 允许拒收 | 否 | 是 | 否 |
| `carrier_required` | 承运信息必填 | 是 | 否 | 可配 |
| `putaway_required` | 需指定上架库位 | 否 | 是 | 否 |

`milestone_flow` 同时决定状态机可用节点、表单字段与报表口径（"不适用"与"未发生"必须区分，见 §8.3）。任何类型都从最小链起步，按需追加节点，不默认打开全部。

以上全部为 `document_types` 的配置数据，不新增对象、不写死在任何代码分支里。节点是否单独存在、是否合并，**只由 `milestone_flow` 决定**，不再设独立开关。

#### 4.5.1 退货类型

退货**不新增对象**，它是交付层在"订单类型 × 方向"上的另外两个格子：

| doc_type | direction | 来源订单 | `milestone_flow` | 库存事务 | 库存时点 |
|---|---|---|---|---|---|
| `sales_delivery` | outbound | 销售订单 | `released→shipped→arrived→posted` | `ISSUE_TO_SHIP` | `shipped` |
| `sales_return` | inbound | 退货销售订单 | `arrived→posted` | `RETURN_IN` | `posted` |
| `purchase_delivery` | inbound | 采购订单 | `arrived→posted` | `RCV_PO` | `posted` |
| `purchase_return` | outbound | 退货采购订单 | `released→shipped→posted` | `RETURN_TO_VENDOR` | `shipped` |

对应配置：

| 配置项 | `sales_return` | `purchase_return` |
|---|---|---|
| `milestone_flow` | `arrived→posted` | `released→shipped→posted` |
| `asn_required` | 否 | 否 |
| `pod_required` | 可配 | 否 |
| `rejection_enabled` | 是（退回货可拒收/报废） | 否 |
| `carrier_required` | 否 | 可配 |
| `putaway_required` | 是 | 否 |

规则：

- **方向由 `doc_type` 给出默认值**，仍按 §5.1 由 from/to 校验；退货的 from/to 与蓝字相反（销售退货 from=客户，采购退货 to=供应商）。
- 退货的 `source_doc_*` 指向**退货订单**；原交付单的行通过行级 `source_line_id` 关联，作为 `planned_qty` 的可退量上限（累计退货量 ≤ 原行净到货量）。是否允许"无退货订单、直连原交付单"见 TBD-11。
- 退货原因：抬头 `reason_code` 记总体原因，行级 `rejection_reason_code` 记逐行原因；行级是否必填由 `doc_type` 配置。
- `rejection_*` 字段只对 inbound 有意义：`sales_return` 用它表达"客户退回的货不合格、不入可用库存"，`purchase_return` 不使用。
- **退货与红字是两件事**：退货是新建交付单与新边；红字是原交付单的边失效（`reversal_of_id` / `reversal_of_line_id`），不产生新的 `delivery`，只生成红字边与子边。红字是平台能力，对任意 `doc_type` 生效，不按类型重复实现。
- 退货的贷项/借项凭证属财务域，不在交付层表达。

> 依据：销售退货与采购退货在库存语义上完全镜像（入↔出、`RETURN_IN`↔`RETURN_TO_VENDOR`），可复用同一组过账与边规则机制，只需替换 `txn_type` 与边规则名，无需在交付对象上新增"退货专用"字段。

### 4.6 状态映射

| 旧对象 | 旧状态 | 新状态 | 说明 |
|---|---|---|---|
| shipments | draft | draft | |
| shipments | released | released | |
| shipments | staged | released | 备货不设状态，只写 `staged_at` |
| shipments | shipped | shipped | **同时过账**：`posted_at = shipped_at`（过账开关开启时） |
| shipments | delivered | arrived | 有 `signature_ref` 时同时置 `pod_ref` / `pod_received_at` |
| shipments | closed | closed | |
| shipments | reversed | reversed | |
| shipments | cancelled | cancelled | |
| receipts | draft | draft | |
| receipts | posted | posted | 置 `posted_at` |
| receipts | reversed | reversed | |
| receipts | cancelled | cancelled | |
| transfer_shipments | draft | draft | |
| transfer_shipments | posted | shipped | 出库过账，写 `posted_out_at`；接收侧由 TO 来源收货单承接（§5.2） |
| transfer_shipments | cancelled | cancelled | |

### 4.7 数量规则

- 头表不存数量，数量全部在行。
- 行级校验：`shipped_qty ≤ planned_qty`；`arrived_qty ≤ shipped_qty`；`posted_qty ≤ arrived_qty`（inbound 允许 `posted_qty ≤ arrived_qty - rejected_qty`）。
- 分批场景下同一条行的数量在各里程碑上累加，不在里程碑之间重置。
- 头表 `status` 推进条件：该里程碑对应数量在全部行上满足阈值（默认全量，按单据类型可配置为部分允许，TBD-6）。

### 4.8 库存时点与预记录

库存数量只在 `shipped` 之后产生。"预记录"必须分成两级，否则库存虚增。

| 阶段 | 业务含义 | 表达方式 | 是否进入 `inventory_balance` |
|---|---|---|---|
| `released` | 已下达、未发货 | 在单量 / 预计到货量 | 否 |
| `shipped` | 已发运、未到达 | 在途量（`transit` 位置） | 是 |
| `arrived` | 已到达、未入库 | 待检量（目的库位 `inspection`） | 是 |
| `posted` | 已过账 | 可用量（目的库位 `unrestricted`） | 是 |

规则：

1. 库存动作只在 `shipped` 之后触发；`released` 阶段不得写入 `inventory_balance`。
2. ATP / 可用量计算可读"在单量 + 在途量"，但平衡表只含在途及之后。
3. `stock_status` 只表达可用性（unrestricted / inspection / blocked），在途位置上的库存恒为 `unrestricted`。
4. `milestone_flow` 未启用某节点时，其动作并入最近的后续节点：
   - 未启用 `shipped`：无在途段，`arrived` 时直接从发出方落到目的库位；
   - 未启用 `posted`：过账动作并入 `arrived`，同时写 `posted_at = arrived_at`。

### 4.9 在途：位置表达与过账规则

#### 4.9.1 三个维度分工

| 维度 | 字段 | 回答的问题 | 在途取值 |
|---|---|---|---|
| 位置 | `location_id` / `location_type` | 货在哪 | `transit` 虚拟位置 |
| 可用性 | `stock_status` | 能不能用 | `unrestricted` |
| 货权 | `stock_segment_type` + `owner_party_id` | 算谁的 | `owned` + 货权组织 |

在途**用位置表达，不用 `stock_status`**，理由：

1. 语义错位：`stock_status` 表达可用性，在途表达位置；
2. 账实不符：用状态表达会让数量仍记在仓库库位，盘点时账实对不上；
3. 报表失效：在途量需按位置聚合、按运输段统计；
4. 与头部一致：SAP Stock in Transit、Odoo transit location、D365 in-transit warehouse、NetSuite in-transit location、Oracle intransit inventory 均为虚拟位置。

#### 4.9.2 树归属与账务归属分离

| 归属 | 字段 | 指向 | 语义 |
|---|---|---|---|
| 树归属 | `parent_id` | 目的仓库 | 这批货要去哪（destination 语义） |
| 账务归属 | `org_id` | 货权所属组织 | 这笔库存记在谁账上 |

`inventory_balance` 按 `org_id` 汇总，因此 `org_id` 必须跟货权；位置树跟目的走。两者分离，跨组织场景才不会错账。

#### 4.9.3 位置预置

`location_type` 新增 `transit`（在途）。每个库存组织只预置两个，不按来源或客户逐个建：

```
org=1000
└─ 在途仓 (transit)
   ├─ in_transit        parent_id → 目的仓库
   └─ outbound_transit  parent_id → 发货仓库
```

跨组织调拨时，在途位置建在**收货组织**下（`org_id` = 收货组织，`parent_id` = 收货仓库），与 SAP Stock in Transit 记在收货工厂一致。
单据追溯靠 `delivery.id`，不靠位置命名，避免位置爆炸。

#### 4.9.4 货权转移点

`title_transfer_point`（见 §4.2）决定何时触发库存动作：

| 取值 | 含义 | 典型条款 |
|---|---|---|
| `pickup` | 发货方门口交货 | EXW / FCA / 自提 |
| `departure` | 起运地交货 | FOB 装运港 |
| `arrival` | 目的地交货 | FOB 目的港 / 到港 |
| `acceptance` | 到货验收后交货 | DDP / 验收合格付款 |

#### 4.9.5 过账规则

| 方向 | `title_transfer_point` | `shipped` 时的库存动作 | `arrived` 时的库存动作 |
|---|---|---|---|
| inbound | `pickup` | 供应商 → `in_transit`（我方，owned） | `in_transit` → 目标库位 |
| inbound | `arrival` | 供应商 → `in_transit`（我方，owned） | `in_transit` → 目标库位 |
| inbound | `acceptance` | 无库存动作 | 供应商 → 目标库位（直接入库） |
| outbound | `departure` | 我方库位 → 外部（直接出账） | 无库存动作（只记签收凭据） |
| outbound | `arrival` | 我方库位 → `outbound_transit`（owned，挂发出商品） | `outbound_transit` → 外部（清零） |
| internal | 任意 | 发货库位 → `in_transit`（收货组织） | `in_transit` → 收货库位 |

未启用 `shipped` 的类型跳过第一列：`arrived` 时直接从发出库位落到收货库位，`posted_out_at` / `posted_in_at` 同刻写入。

#### 4.9.6 与库存段的关系

`stock_segment_type` 已有 `supplier_consignment` / `customer_owned`，表达"货在我库但不属于我"；`transit` + `owned` 表达"货不在我库但仍属于我"。两者正交，不新增维度。

### 4.10 与任务、工序模型的关系

交付对象只表达单据事实，不承担作业执行。三层进度概念分工如下。

| 层 | 对象 | 回答什么 | 特征 |
|---|---|---|---|
| 单据生命周期 | `delivery.status` | 这张单走到哪一步 | 事件驱动、单值、不可并行、有终态 |
| 作业进度 | `work_order_operation` | 要做什么工序、做到哪 | 有 `seq` 顺序、耗资源与工时 |
| 任务分解 | `project_task` | 谁负责、何时完成、完成度 | 树形、有依赖、有 `percent_complete` |

#### 4.10.1 Stage 与 Step

- Step = 里程碑节点，即 `status` 的取值（见 §4.4）；
- Stage = 里程碑分组，只用于看板与报表聚合，**不新建对象、不落库**。

| Stage | 包含 Step |
|---|---|
| preparation | draft / released |
| fulfillment | shipped / arrived |
| settlement | posted / closed |
| closure | reversed / cancelled |

#### 4.10.2 三种关联方式

| 方式 | 实现 | 用例 |
|---|---|---|
| Pegging | `delivery_lines.project_task_id`（现有字段可迁移） | 该行交付服务于哪个项目任务 |
| 作业驱动 | `task.source_doc_type = 'delivery'` + `source_doc_id`，`task_type ∈ {pick, load, inspect}` | 拣货/装车/检验完成后推进 `shipped` |
| 产物回写 | 交付完成回写 `project_task.percent_complete` | 项目阶段交付物为一批货物 |

规则：

1. 交付节点只能由单据动作或作业完成事件推进，**不得**由工序进度直接改写；
2. 一个 Step 可由多个 task 共同完成；一个 task 也可服务多张 delivery（合并拣货）；
3. `work_order_operation` 不进入交付模型；自制件路径为 `work_order` 完工 → 入库 delivery → 出站 delivery。

#### 4.10.3 task 与 project_task 的边界

- `task`：平台任务（含审批、通知、异步作业），有 `task_run` / `task_event`，适合一次性可重试的仓储作业；
- `project_task`：项目 WBS，有层级与完成度，适合项目交付里程碑；
- 两者不得互相替代，也不合并为一张表。

### 4.11 仓储作业：pick 与 staging

不新建单据。三个概念分别用已有对象承载。

| 概念 | 承载 | 说明 |
|---|---|---|
| staging（暂存/集货位） | `location`，`location_type=staging` | 已拣待发的物理位置 |
| pick（拣货） | `task`，`task_type=pick` | 一次性作业，可重试、可分配 |
| wave（波次） | `task.batch_no` | 初期只做分组，不建表 |

#### 4.11.1 位置类型

| `location_type` | 用途 | 挂载位置 |
|---|---|---|
| `bin` | 存货 | warehouse / zone |
| `staging` | 已拣待发 | warehouse |
| `dock` | 装车 / 收货月台 | warehouse |
| `transit` | 在途 | 目的仓库（树）/ 货权组织（账） |

#### 4.11.2 作业关联

```
delivery (1) ──< delivery_line (N)
                      │ 1..N
                      ▼
        task (task_type = pick
              source_doc_type = 'delivery'
              source_doc_id   = delivery.id
              batch_no        = 波次/批次)
```

#### 4.11.3 库存三步

| 步骤 | 触发 | 库存移动 | 单据写入 |
|---|---|---|---|
| 拣货 | pick task 完成 | `bin` → `staging` | `staged_at`、行 `shipped_qty` |
| 装车/交接 | 发运动作 | `staging` → `transit` / 外部 | `shipped`、`shipped_at` |
| 到货/签收 | arrived | `transit` → 目的库位 | `arrived`、`arrived_at`、`pod_ref` |

规则：

1. pick 不改变 `delivery.status`，只写 `staged_at` 与数量；
2. 未启用 `shipped` 的类型，`staging` 直接到目的库位；
3. wave 仅在需要释放策略或跨单合并时升级为独立表（TBD-10）。

---

## 5. 方向派生

### 5.1 规则

```
if from_location.org 属于本方 且 to_location.org 属于本方:  internal
elif from_location.org 属于本方:                              outbound
elif to_location.org   属于本方:                              inbound
else:                                                         拒绝（两端均外部）
```

- `direction` 落库作冗余，写入时校验与派生结果一致；
- 后续若调整库位归属，历史单据的 `direction` 不重算（快照语义）。

### 5.2 跨组织拆单

`delivery` 只跨一个过账边界（一个库存组织的一次库存变动）：

- 同组织内库位间移动：一张 `internal` 单据，双侧过账；
- 跨两个库存组织：拆为两张 `internal` 单据，各自过账，用 `linked_delivery_id` 互相引用；
- 判据：两端 `org_id` 不同即拆；
- 拆单时用 `link_role ∈ {out, in}` 标注角色，`linked_delivery_id` 双向引用。

现状核实：调拨本就是两张单——`transfer_shipment`（出，`post` 时过账）+ `transfer_order.receive` 生成的 TO 来源收货单（入，收货单 `posted` 时过账）；`transfer_order.close` 只是短收结案，不过账。迁移时分别映射为 `internal` 的 out / in 侧。

---

## 6. 分批与节点落地

| 场景 | 表达方式 |
|---|---|
| 供应商分批送货 | 一张采购订单对应 N 张 `inbound` 单据，每张一个 `asn_no`，各自 shipped |
| 客户分批签收 | 一张 `outbound` 单据对应多次 `arrived`，行上 `arrived_qty` 累加，`pod_ref` 记最新凭据 |
| 调拨分批 | 一张调拨订单对应 N 张 `internal` 单据 |
| 部分到货差异 | `arrived_qty` 与 `shipped_qty` 不等，差额记 `reason_code`，不自动拆单 |

ASN 不是独立对象：它就是 `direction=inbound` 且已到 `shipped` 的单据本身。签收也不是独立对象：它是 `direction=outbound` 且已到 `arrived` 的单据本身。

---

## 7. 与既有对象的关系

### 7.1 分层

```
订单层：sales_orders / purchase_orders / transfer_orders     保留不动
交付层：deliveries（outbound / inbound / internal）           本期建设
行层：  delivery_lines
```

订单层承载业务意图与定价，交付层承载物理执行。两者不合并，与 SAP（订单 → 交货单）、Odoo（SO/PO → picking）一致。

### 7.2 旧对象替换

三个对象退役，顺序按风险从低到高：

| 顺序 | 旧对象 | 新 `doc_type` | 替换方式 |
|---|---|---|---|
| 1 | `transfer_shipment` | `internal_transfer` | 适配 → 迁移 → 冻结 → 删除 |
| 2 | `receipt` + `receipt_lines` | `purchase_delivery` | 同上 |
| 3 | `shipment` + `shipment_lines` | `sales_delivery` | 同上 |

退货不是独立的旧对象，而是 `receipt` / `shipment` 上 `document_category='return'` 的变体，随各自 Step 一并迁移：

| 旧形态 | 新 `doc_type` | 迁移归属 |
|---|---|---|
| `receipt` + `document_category='return'`（现 `VENDOR_RETURN`） | `purchase_return` | Step 2 |
| `shipment` + `document_category='return'` | `sales_return` | Step 3 |

迁移时按 `document_category` 与来源类型决定目标 `doc_type` 和 `direction`；`reversal_of_receipt_id → reversal_of_id` 在 Step 2 一并完成。

`transfer_order` 及订单层对象保持原状。

替换期间**写入口唯一**：旧接口签名不变，内部改为读写 `deliveries`；不允许新旧双写形成两个真源。

---

## 8. 落地路径

### 8.0 替换原则

1. 写入口唯一：旧接口签名不变，内部改为读写 `deliveries`，调用方零改动；
2. 每个对象走同一条流水线：建表 → 迁历史 → 只读比对 → 切写入 → 旧表冻结 → 观察 2 周 → 删除；
3. 比对标准：条数、数量合计、按状态分布三项全部一致才允许切写入；
4. 任一步异常可回退到旧表，不回滚新表数据。

### 8.1 阶段一：只读统一

1. 建 `v_delivery_unified`，按 §4.2 / §4.3 映射三张旧表；
2. 新增只读台账页面，支持按 `direction` / `doc_type` / 日期 / 状态筛选；
3. 报表统一口径：交付及时率、在途量、到货差异率；
4. 不改任何写入路径。

验收：三张旧表数据在台账中条数与合计数量与旧页面一致。

### 8.2 阶段二：逐对象替换

**Step 1 — `transfer_shipment`（风险最低）**

- 建 `deliveries` / `delivery_lines`；
- `document_types` 增加 `milestone_flow` 等配置字段（§4.5）；
- CRUD 适配为 `doc_type=internal_transfer`，`milestone_flow=[shipped, arrived]`；
- **TO 来源收货单一并迁移**：`transfer_order.receive` 生成的是 receipt，需同步映射为 `link_role=in` 的 internal 单据；
- `transfer_order.close`（短收结案，不过账）保留在订单层，不迁移；
- 迁历史 → 比对 → 切写 → 冻结。

**Step 2 — `receipt`**

- `doc_type=purchase_delivery`，`milestone_flow=[arrived, posted]`；
- 字段映射：`supplier_delivery_no → asn_no`、`qty_received → arrived_qty`、拒收字段 → `rejected_qty` / `rejection_*`、`reversal_of_receipt_id → reversal_of_id`；
- 迁历史 → 比对 → 切写 → 冻结。

**Step 3 — `shipment`**

- `doc_type=sales_delivery`，`milestone_flow=[released, shipped, arrived, posted]`；
- 字段映射：`signature_ref → pod_ref`、`document_category` → `doc_type` 映射；
- 迁历史 → 比对 → 切写 → 冻结。

验收：每步完成时新旧页面数据一致、旧接口返回兼容、库存余额无差异。

### 8.3 阶段三：能力补齐

1. 入站 ASN：`asn_no` + `shipped_at` 落地；
2. 调拨在途：按 §4.9 引入 `transit` 位置与两级过账，分别写 `posted_out_at` / `posted_in_at`；
3. 仓储作业：按 §4.11 启用 `staging` 位置与 pick task；
4. 报表区分"不适用"（配置未启用）与"未发生"（已启用未达成），分别显示 `—` 与 `待完成`；
5. **出站签收（POD）**：最后实施，启用 `arrived` 的 `pod_ref` 采集并把 `pod_required` 打开。

### 8.4 阶段四：旧表删除

1. 确认无代码引用（含报表、导出、定时任务）；
2. 最后删除 `shipment_lines` / `receipt_lines` / `transfer_shipment`；
3. 删除前归档快照到 `meta/backups`。

验收：`python d:\filework\test.py --all` 无新增失败。

---

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| 状态跳跃导致业务校验失效 | 每个节点仍保留独立校验钩子，按 `doc_type` 装配 |
| 旧数据 `status` 语义丢失（如 `delivered` 混含签收） | 迁移时按 `signature_ref` 是否存在决定是否置 `pod_received_at` |
| 过度统一导致方向分支散落 | 所有方向差异集中在 `delivery_type` 配置与过账服务，业务代码只读 `direction` |
| 迁移期双写不一致 | 阶段二每切一个对象，先只读比对 3 天，再切换写入 |
| 报表把"不适用"计入分母 | 报表层强制读取能力开关，见 §8.3 第 4 条 |
| 在途位置按来源/客户逐建导致位置爆炸 | 每个组织只建 `in_transit` / `outbound_transit` 两个位置，追溯靠单据 |
| `released` 阶段误记在途导致库存虚增 | 库存动作只在 `shipped` 之后触发，见 §4.8 |
| 把工序（operation）当成交付节点 | 工序只在 `work_order_operation` 维护，交付节点只由 `delivery.status` 表达，见 §4.10 |
| 仓储作业与交付状态双写不一致 | task 完成事件为唯一推进入口，交付动作幂等，见 §4.10.2 |

---

## 10. 待确认项

TBD-1 / TBD-3 / TBD-4 已确定：POD 排在最后实施（§8.3），`shipped` 同时过账（§4.6），调拨接收走 TO 来源收货单且 `close` 不过账（§5.2）。

| 编号 | 问题 | 影响 |
|---|---|---|
| TBD-2 | ASN 是否只保留单号，还是需要供应商侧明细预到货 | 决定是否引入 `asn_lines` |
| TBD-5 | `delivery_type` 扩展 `document_types` 还是独立表 | 影响配置界面的实现方式 |
| TBD-6 | 里程碑推进是否允许部分行达成即推进头状态 | 影响分批场景与报表口径 |
| TBD-7 | 跨组织调拨拆两张单据，是否影响现有月度结算口径 | 需财务确认 |
| TBD-8 | 目的地交货条款下，在途期间是否挂"发出商品"科目、何时结转成本 | 财务口径，影响 `outbound_transit` 的启用节点 |
| TBD-9 | 仓储作业（pick / load / inspect）本期是否纳入，还是只预留 `task_type` 字段 | 影响阶段三范围与 WMS 对接方式 |
| TBD-10 | wave 是否长期停留在 `task.batch_no` 分组，还是升级为独立表 | 决定是否需要波次释放策略与跨单合并 |
| TBD-11 | 退货是否必须挂退货订单，还是允许直连原交付单（无退货订单） | 决定 `source_doc_*` 的取值域与可退量校验的入口 |
| TBD-12 | 退货原因用抬头 `reason_code`（32 字符）够不够，是否需要行级 `return_reason` 与枚举值域 | 决定是否新增字段与原因字典 |

---

## 11. 验收标准

1. 三方向单据在同一台账可见，字段与筛选一致；
2. 统一视图条数、金额、数量与三张旧表合计一致（差异为 0）；
3. 任一单据可通过 `from/to` 正确派生 `direction`，与落库值一致；
4. 配置关闭的里程碑不出现在状态与表单中，报表显示 `—`；
5. 分批到货/分批签收的数量累加正确，`arrived_qty` 与 `shipped_qty` 差额可追溯原因；
6. 调拨单据可看到在途量与双侧过账时刻；
7. 在途数量只出现在 `shipped` 之后的单据上，`released` 阶段不写入 `inventory_balance`；
8. 在途库存的 `org_id`（货权组织）与 `parent_id`（目的仓库）与单据条款一致；
9. 每个里程碑可映射到唯一 Stage，看板按 Stage 聚合的数量与按 `status` 统计一致；
10. 仓储 task 全部完成后能推进对应 Step，task 取消不改变已推进的 Step；
11. 项目交付完成时 `project_task.percent_complete` 按交付数量回写，且不重复累计；
12. 新建单据默认只出现 `draft → arrived → posted` 三个节点，启用其余节点需显式配置 `milestone_flow`；
13. `sales_return` 过账产生 `RETURN_IN` 入库、`purchase_return` 过账产生 `RETURN_TO_VENDOR` 出库，两者方向相反且库存余额变动符号正确；
14. 累计退货量不超过原交付行净到货量，超出时拒绝过账并给出可退量、已退量与本次数量；
15. 红字不新增 `delivery` 记录：红冲后原单 `status='reversed'`，边置失效，子系统不出现第二张同号单据。
