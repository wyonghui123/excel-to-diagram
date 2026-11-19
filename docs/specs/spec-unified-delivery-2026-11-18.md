# Spec: 统一交付对象（Unified Delivery）

> 版本: v2.6（草案，2026-11-19，§34.3 T13a/T13b 已实现：在途配置/快照/超期扫描 + `inventory` 段 TRANSIT_OUT/IN 过账、残留断言、日结对账；T14–T21 细化待执行）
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
| `shipped` | 已发运、未到达 | 在途量（`transit` 位置，仅 `transit_mode=inventory` 时进余额；`memo` 只进在途报表，见 §19） | 视配置 |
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

**本轮建议结论（待 PM 确认后回填上表）**

- TBD-5：**已实质收敛**——`type_definitions` 已具备 `milestone_flow / asn_required / pod_required / rejection_enabled / carrier_required / putaway_required` 六列，继续扩展同一张表，不新建配置表。
- TBD-6：建议新增 `advance_rule`（`all_lines` 默认 / `any_line` / `first_event`），按 `doc_type` 配置，见 §12.2；报表口径必须读取同一配置，避免硬编码。
- TBD-7 / TBD-8：仍待财务确认，不影响 §12 状态机与 §13 服务层沉淀的落地。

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

---

## 12. 状态机实现契约（细化 §4.4 / §4.5）

> 正式枚举以 §4.4 为准：`draft / released / shipped / arrived / posted / closed` + `reversed / cancelled`。
> 讨论中出现的 `dispatched`、`received` 是口语别名，分别等价 `shipped`、`arrived`（或 `posted`），不落地为枚举值。

### 12.1 派生输入（唯一判定依据）

状态不再由各服务直接写字符串，而是由**里程碑事实**派生。需要的列：

| 里程碑 | 判定字段 | 现状 |
|---|---|---|
| `released` | `released_at` | **缺列**，需新增 |
| （非状态）备货 | `staged_at` | 已有 |
| `shipped` | `shipped_at` | 已有 |
| `arrived` | `arrived_at`（+ `pod_ref` / `pod_received_at`） | 已有 |
| `posted` | 出库 `posted_out_at` / 入库 `posted_in_at` | 已有 |
| `closed` | `closed_at` | **缺列**，需新增 |
| `cancelled` | `cancelled_at` | **缺列**，需新增 |
| `reversed` | `reversed_at` + `reversal_of_id` | 已有 |

补列规则：新增列一律可空、不回填历史；历史单仍由兼容视图按旧 `status` 映射。

### 12.2 派生算法（唯一实现）

```
def derive_status(delivery, cfg) -> str:
    if delivery.reversed_at:  return 'reversed'
    if delivery.cancelled_at: return 'cancelled'
    flow = cfg.milestone_flow or ['arrived', 'posted']
    reached = 'draft'
    for m in ['released', 'shipped', 'arrived', 'posted', 'closed']:
        if m in flow and milestone_reached(delivery, m, cfg):
            reached = m
    return reached
```

`milestone_reached` 的判定（头级）：

| 里程碑 | 判定 |
|---|---|
| `released` | `released_at IS NOT NULL` |
| `shipped` | `shipped_at IS NOT NULL` 且（`asn_required=1` ⇒ `asn_no` 非空） |
| `arrived` | `arrived_at IS NOT NULL` 且（`pod_required=1` ⇒ `pod_received_at` 非空） |
| `posted` | 按方向：outbound ⇒ `posted_out_at`；inbound ⇒ `posted_in_at`；internal 发运/接收各自判定 |
| `closed` | `closed_at IS NOT NULL` |

数量门槛（分批场景）由 `advance_rule` 决定，默认 `all_lines`：

| `advance_rule` | 含义 |
|---|---|
| `all_lines`（默认） | 全部有效行该里程碑数量达标 |
| `any_line` | 任一行达标即推进（快消/直发） |
| `first_event` | 首次该里程碑事件即推进（不做数量校验） |

### 12.3 迁移合法性

状态**单调不减**，无需完整迁移矩阵；用三条硬约束替代：

1. 目标状态在 `flow` 内，且**顺序不低于**当前状态；
2. 终态 `reversed` / `cancelled` 不可再迁出；
3. 回退只能通过**红字单**（新 `delivery`，`reversal_of_id` 指向原单），不允许原地回退。

| 当前 | 允许到达 | 触发动作 |
|---|---|---|
| `draft` | `released` / `shipped` / `arrived`（按 flow 跳跃）/ `cancelled` | 下达、发运、到货、取消 |
| `released` | `shipped` / `arrived` / `cancelled` | 发运、直接到货、取消 |
| `shipped` | `arrived` / `posted`（flow 合并时）/ `cancelled`（需未过账） | 到货、收货过账 |
| `arrived` | `posted` / `closed` | 过账、关闭 |
| `posted` | `closed` / `reversed` | 关闭、整单红冲 |
| `closed` | `reversed` | 红冲 |
| `reversed` / `cancelled` | — | 终态 |

### 12.4 并发与幂等

1. 推进必须用**条件更新**：`UPDATE deliveries SET ... WHERE id=? AND doc_type=? AND status=?`，`rowcount!=1` 即失败；
2. 视图 + `INSTEAD OF` 触发器路径 `rowcount` 恒为 0，按「目标状态是否落库」回查（`reversal_orchestrator._row_in_state` 已有实现，抽到通用层复用）；
3. 同一状态重复触发为 no-op 幂等返回；
4. 禁止「先 SELECT 判断 → 再 UPDATE」，一律条件更新。

### 12.5 配置契约与 lint

配置载体：`type_definitions`（`scope_bo='delivery'`），列已存在（`milestone_flow` / `asn_required` / `pod_required` / `rejection_enabled` / `carrier_required` / `putaway_required`，见 `document_type.yaml`）。

| 编号 | 规则 | 校验时机 |
|---|---|---|
| L1 | `milestone_flow` 只含 `released/shipped/arrived/posted/closed` 子集，且顺序固定 | 加载期 + 种子数据 |
| L2 | `milestone_flow` 至少含 `arrived` 或 `posted` 之一 | 加载期 |
| L3 | `asn_required=1` ⇒ `shipped ∈ flow` | 加载期 |
| L4 | `pod_required=1` ⇒ `arrived ∈ flow` | 加载期 |
| L5 | `putaway_required=1` ⇒ `posted ∈ flow` | 加载期 |
| L6 | `rejection_enabled=1` ⇒ `direction=inbound` | 加载期（警告） |
| L7 | 每个 `doc_type` 必须能派生唯一 `direction` | 加载期（既有校验） |

### 12.6 错误码与审计

- 统一错误码前缀 `DLV_*`：`DLV_STATE_INVALID` / `DLV_STATE_REGRESS` / `DLV_MILESTONE_NOT_IN_FLOW` / `DLV_POD_REQUIRED` / `DLV_ASN_REQUIRED` / `DLV_CONFIG_INVALID`；
- 每次状态推进写 `audit_logs`（`from_status` / `to_status` / `trigger` / `doc_id` / `operator`）；
- 灰度期：派生值与落库 `status` 不一致时打 `WARN` 并计数，不阻断。

---

## 13. 服务层沉淀（可通用化清单）

### 13.1 现状盘点

| 能力 | 现状实现 | 已有通用件 | 判断 |
|---|---|---|---|
| 取号 | `receipt.allocate_receipt_no`(L224) / `transfer_shipment.allocate_shipment_no`(L145) / `shipment._next_delivery_no`(L919) | `DocumentNumberService` | **不一致**：前两者走编号服务，shipment 仍自增 |
| 状态判定 | 三套常量 + 各服务 `if status ==` | 无 | **必须沉淀** |
| 状态迁移校验 | `receipt_guard_service.TRANSITION_TARGETS`(L41) + 各服务内联 | 无 | **必须沉淀** |
| 序列号前置/登记 | `receipt`(L1499-1529) / `shipment`(L867-900) | `SerialNumberService` | 已委托，重复的是「判断 + 错误映射」 |
| 载具装箱/发运 | `receipt._register_receipt_hus`(L1534) / `shipment._ship_hus`(L902) | `HandlingUnitService` | 已委托，重复的是错误映射 |
| 库存过账 | `receipt._post_receipt_inventory`(L1318) / `shipment._post_issue_inventory`(L325) | `InventoryPostingService` + `StockSegmentService` | 已委托，差异是 `txn_type` / `direction` / 时点 |
| 事实边 | `receipt._write_receipt_inbound_edges`(L1411) / `shipment._write_issue_edges`(L447) / `transfer._write_order_edges`(L249) | `doc_flow_attach.attach_edge` | 已委托，重复的是规则名选择与失败策略 |
| 整单冲销 | `receipt`(L947) / `shipment`(L690) / `transfer_order`(L895) | `reversal_orchestrator` | 已统一，无需再动 |
| 行号生成 | `transfer.LINE_NO_STEP`(L47) / `shipment._insert_line`(L1053) | 无 | 可沉淀 |
| 读写表解析 | `receipt._write_header_table`(L56) / `shipment._header_table`(L38) | `reversal_orchestrator._write_table` | 可复用 |

### 13.2 沉淀清单（按优先级）

| 优先级 | 新模块 | 职责 | 输入/输出 |
|---|---|---|---|
| **P0** | `meta/core/delivery/lifecycle.py` | `derive_status()` / `assert_transition()` / `applicable_milestones()` | 入：delivery 行 + doc_type 配置；出：状态、或抛 `DLV_*` |
| **P1** | `meta/core/delivery/posting_policy.py` | 决定「哪个里程碑过账、`txn_type`、`direction`、失败策略」 | 入：doc_type + 开关；出：过账计划（调用方注入 `InventoryPostingService`） |
| **P1** | `meta/core/delivery/line_rules.py` | 行号生成（步长）、同键合计、数量上下限校验 | 入：行列表 + 配置；出：规范化行 |
| **P2** | `meta/core/delivery/edge_writer.py` | 按 `doc_type × 方向` 选 rule_ids，统一 attach 失败策略 | 入：行 id 映射；出：边写入结果 |
| **P3** | `meta/core/delivery/numbering.py` | 统一取号（替换 `shipment._next_delivery_no` 自增） | 入：doc_type + 日期；出：单号 |
| **P3** | `meta/core/delivery/adapters.py` | 序列号 / HU 的「就绪判断 + 错误映射」薄封装 | 入：doc_id；出：统一 `DLV_*` 错误 |

沉淀层硬约束：`meta/core/delivery/*` **不得 import `meta.services.*`**；需要过账、序列号等能力时通过构造函数注入回调，避免循环依赖。

### 13.3 不沉淀（保留在场景服务）

| 能力 | 原因 |
|---|---|
| 采购计划行回写 / 分配（`_apply_schedule_receipt`、`_write_allocations`） | 跨聚合根（采购订单/计划行），属用例编排 |
| 工单收货的组件预留冲销（`_fulfill_component_reservations`） | 依赖生产域状态 |
| 调拨发货调用 `TransferOrderService.ship`（`post` L289） | 订单层协作 + 嵌套事务/容差守卫 |
| 销售订单履约重算（`_recompute_order_fulfillment`） | 订单层投影 |
| 退货可退量校验 | 依赖退货订单与原交付链，属跨单据规则 |
| 取号必须在事务外的调用顺序 | 属流程约束，用模板方法在场景服务内保证 |

### 13.4 目标结构

```
receipt_service ─┐
shipment_service ─┼─→ meta/core/delivery/{lifecycle, posting_policy, line_rules, edge_writer, numbering}
transfer_shipment_service ─┘           ↑ 依赖注入（不反向 import services）
```

三个场景服务保留：API 门面、旧 BO action 签名、事务边界、跨聚合编排；
通用层只承载「三方向同构」的判定与规则。

### 13.5 沉淀验收指标

1. 三个服务中「状态字符串常量」仅出现在旧值映射处，业务分支不再出现；
2. 新增第 4 类 `doc_type` 只需：配置一行 + 一个过账回调，`lifecycle` 零改动；
3. `python d:\filework\test.py --all` 无新增失败（并发假失败需 `--failed` 复跑确认）。

---

## 14. 遗漏与补充（本轮新增）

| # | 遗漏点 | 结论 / 动作 |
|---|---|---|
| 1 | 缺 `released_at` / `closed_at` / `cancelled_at` 列 | 补列（可空），否则状态无法派生、审计无时间点 |
| 2 | `reversed` 只改状态会丢证据 | 必须同时有 `reversal_of_id` + `reversed_at`；视图映射保持旧值 |
| 3 | 部分到达 / 多次到货如何推进头状态 | 引入 `advance_rule`（§12.2），解决 TBD-6 |
| 4 | 调拨「发运单 + 接收单」是两条记录，状态不联动 | 明确：两条 delivery 各自单调，联动只在 `transfer_order` 层（`qty_shipped` / `closed`） |
| 5 | 过账开关关闭时的 `posted` 语义 | `posted` 标记为「未启用」而非「未发生」；派生函数返回 `applicable` 标志，报表区分 `—` / `待完成` |
| 6 | 时区口径未定义 | 统一按组织时区落本地时间字符串；跨时区组织在 spec 附录声明口径 |
| 7 | 视图路径 `rowcount=0` 易误判并发 | 已实现状态回查，需在 `lifecycle` 中复用而非各处重写 |
| 8 | 租户过滤 | `deliveries` / `delivery_lines` 已入 `TENANT_SCOPED_TABLES`（v299），派生查询必须走带租户的数据源 |
| 9 | 权限点冲突 | 保留 `receipt:post` / `shipment:*` / `transfer_shipment:post`；新增统一动作需并行授予，不替换 |
| 10 | 报表把「不适用」计入分母 | `applicable_milestones()` 必须由配置派生，报表禁止硬编码 |
| 11 | 编号体系未统一（shipment 自增） | 统一走 `DocumentNumberService`，否则同表多类型会撞号 |
| 12 | 状态推进无事件/审计 | 状态推进写 `audit_logs`；`doc_flow` 边 ≠ 状态事件，两者都要 |
| 13 | 退货方向与 `rejection_*` 适用范围 | `rejection_*` 仅 inbound；`sales_return` 可用，`purchase_return` 不用（§4.5.1 已定） |
| 14 | 取消与红冲的边界 | `cancelled` 仅未发生过账时可用；已过账只能 `reversed` |
| 15 | 6 个交付配置字段只在只读视图 `document_type`，可写对象 `type_definition` 未声明 | UI 无法维护 `milestone_flow` 等配置；必须在 `type_definition` 补字段与表单分组 |
| 16 | 统一台账 `delivery_ledger` 的 `ui_view_config.skip_auto_menu=true` | 页面存在但无入口；需显式挂菜单并绑权限 |
| 17 | 前端没有「可用动作 / 适用里程碑」数据源 | 后端需提供 `applicable_milestones` 与 `available_actions`，禁止前端硬编码状态与按钮 |

---

## 15. 任务分解（本轮补充，按依赖排序）

| 编号 | 任务 | 依赖 | 验收 |
|---|---|---|---|
| T1 | `deliveries` 补 `released_at` / `closed_at` / `cancelled_at`（v300 迁移 + `delivery.yaml`） | — | `sync_schema --check` 无漂移；旧数据不受影响 |
| T2 | `delivery.yaml` 的 `status` 补统一枚举（含 category/color/initial/terminal） | T1 | 枚举三方向并集与 §4.4 一致 |
| T3 | 新建 `meta/core/delivery/lifecycle.py`（派生 + 迁移校验 + 适用里程碑） | T1/T2 | 单测覆盖：跳跃、终态、开关关闭、`advance_rule` 三档 |
| T4 | 三个服务改为「写时间戳 → 调 `derive_status`」；删除内联状态判断 | T3 | 旧状态字符串仅存于视图映射；`receipt/shipment/transfer_shipment` 测试全绿 |
| T5 | `document_type` 配置 lint（L1-L7）接入加载期校验 | T2 | 非法配置加载即失败，错误码 `DLV_CONFIG_INVALID` |
| T6 | 抽 `posting_policy` / `line_rules`，三服务改调用 | T4 | 过账时点/事务类型与现状一致；库存余额回归无差异 |
| T7 | 统一取号（`shipment` 自增改 `DocumentNumberService`） | T6 | 三类单据单号不再撞号；取号仍在事务外 |
| T8 | 灰度：派生值与落库值比对 + `WARN` 计数 | T4 | 连续观察期分歧为 0 后可关闭双写 |
| T9 | `type_definition` 补 6 个交付配置字段 + 表单「交付配置」分组（写面） | T2 | `scope_bo='delivery' && level='header'` 可编辑；`document_type` 保持只读 |
| T10 | 后端提供 `applicable_milestones` / `available_actions` 接口 | T3 | 未启用里程碑返回 `applicable=false`；动作含权限过滤 |
| T11 | 统一台账挂菜单 + 里程碑时间线 + 筛选（`direction` / `doc_type` / `status`） | T10 | 未启用节点灰显；`inbound` 筛选不混入出站 |
| T12 | 旧三页面状态/按钮适配（只改数据源与可见性，不改布局） | T4/T10 | 旧页面显示与改造前一致，无新增硬编码状态 |
| T13 | `transit_mode` 配置 + 在途段过账/清理（含 L8–L10、日结校验） | T6 | 三档模式行为符合 §19；`posted` 后 `transit` 段归零 |
| T14 | 签收差异处理：容差校验 + 检验段 + 五类处置 + 反向单 + 差异事件（细化见 §22.9 的 T14.1–T14.5） | T4/T6 | §21.9 与 §22.10 测试全过；差异不进入状态机 |

> 顺序理由：T1/T2 是纯元数据与 DDL，零行为变更；T3/T4 是核心；T5 防配置漂移；T6/T7 收敛实现；T8 保证可回退；T9–T12 是 UI 面，必须建立在 T2/T3/T10 的契约之上，先接口后页面。

---

## 16. UI 契约

> 原则：**UI 不解释业务规则，只渲染后端返回的「适用里程碑 + 可用动作」**。前端禁止硬编码状态数组、按钮列表与流转条件。

### 16.1 覆盖范围

| 类别 | 页面 | 本期动作 |
|---|---|---|
| 统一视图 | 交付台账（`delivery_ledger`） | 挂菜单、时间线、筛选；**只读** |
| 旧页面 | 收货 / 发货 / 调拨发货 列表与详情 | 仅状态展示适配 + 按钮可见性，**不改布局** |
| 配置 | 类型字典 `type_definition` 表单 | 新增「交付配置」分组（写面） |
| 场景 | POD 签收 / ASN 字段 / 扫码 | 按开关显隐，复用既有组件 |
| 不做 | 旧页面重构、菜单合并、原生移动端 App | 本期不覆盖 |

### 16.2 状态展示契约

1. 时间线节点来自后端 `applicable_milestones`，每个节点返回 `{code, label, applicable, reached, at}`；
2. 三态渲染：`reached=true` 实心、当前状态高亮、`applicable=false` 灰显并提示「该类型未启用」；
3. 颜色/图标取 `status` 枚举元数据的 `color`，前端不维护色表；
4. 旧页面继续显示**旧状态字符串**（由兼容视图映射），tooltip 才展示统一里程碑，保证用户习惯与外部截图不突变；
5. 终态 `reversed` / `cancelled` 时间线整体置灰，只显示终止原因与红字单链接。

### 16.3 动作按钮契约

1. 后端按「当前状态 × `doc_type` 配置 × 用户权限」返回 `available_actions`（含 `id / label / icon / confirm / permission`）；
2. 前端只渲染返回项，**不判断状态**；
3. 跳步动作（如 `arrived` 直接 `posted`）必须二次确认，并展示将跳过的里程碑；
4. `reversed` / `cancelled` 无任何推进动作；`reversed` 只保留「查看原单」；
5. 旧页面按钮文案与权限点保持不变（`receipt:post` / `shipment:*` / `transfer_shipment:post`）。

### 16.4 配置界面契约

1. 写面唯一入口 = `type_definition` 表单，新增「交付配置」分组：`milestone_flow`（有序多选）、`asn_required`、`pod_required`、`rejection_enabled`、`carrier_required`、`putaway_required`、`advance_rule`；
2. 仅当 `scope_bo='delivery' && level='header'` 时显示该分组；
3. `document_type` 保持只读投影，**不新增写动作**；
4. L1–L7 校验错误在表单字段级提示（如 `pod_required=1` 但 `arrived ∉ flow`）；
5. 修改后无需重启：配置读取走缓存失效或请求级读取（与现有配置一致）。

### 16.5 列表 / 筛选 / 列

- 筛选：`direction`、`doc_type`、`status`、计划/实际日期区间、对方（供应商/客户/组织）、库存组织；
- 列：单号、类型、方向、来源单号、对方、计划日期、实际发运/到达、状态、过账标记（出/入）、POD；
- 「不适用」的里程碑不计入筛选命中与统计分母；
- 排序默认按实际日期倒序，空值排后。

### 16.6 场景化显隐

| 开关 | UI 行为 |
|---|---|
| `pod_required=1` | 详情页显示签收卡片（POD 附件、签收人、签收时间），未签收时 `arrived` 不可达 |
| `asn_required=1` | 显示 ASN 号与发运通知区块 |
| `putaway_required=1` | 收货详情显示上架状态 |
| `rejection_enabled=1` | 行级显示拒收数量（仅 inbound） |
| `carrier_required=1` | 显示承运商/运单号字段 |

扫码录入（批号/序列号/载具）沿用现有组件，不新增交互形态。

### 16.7 错误与文案

- 后端 `DLV_*` 错误码统一映射 i18n 文案（如 `DLV_POD_REQUIRED` → 「该交付类型要求客户签收后才能收货」）；
- 空态：无适用里程碑时显示「当前类型未配置流程」而不是空白；
- 配置非法时页面顶部提示并禁用保存。

### 16.8 UI 验收清单

1. `pod_required=0` 的 `doc_type` 不出现签收卡片；
2. 关闭 `arrived` 的流，时间线不出现该节点（灰显「未启用」），筛选也不命中；
3. 台账 `direction=inbound` 不混入出站与调拨发运；
4. 配置页修改 `milestone_flow` 后，按钮与时间线随刷新变化，无需改前端代码；
5. 旧三页面的状态显示、按钮文案、权限行为与改造前完全一致；
6. 终点单据（`reversed` / `cancelled`）无推进按钮，只显示原单链接。

---

## 17. 目标方收货确认（POD / 收货）统一模型

### 17.1 结论

**是同一个模型。** 出站客户签收（POD）与入站收货，本质都是「目标方确认收到了什么、收了多少、差异多少、凭什么确认」，对应同一个里程碑 `arrived`。二者的差异不在确认动作，而在**确认之后的后果**（是否过账、是否开票、走哪条差异流程）。

换句话说：`POD` 是 inbound 收货在出站方向上的同义事件，不是另一套逻辑。

### 17.2 统一事实字段（现有结构已支持）

| 事实 | 字段 | 现状 |
|---|---|---|
| 确认时间 | 头 `pod_received_at` + `arrived_at` | 已有 |
| 确认人 | 头 `received_by` | 已有 |
| 确认凭证 | 头 `pod_ref`（签名/照片/PDF；入库放收货单） | 已有 |
| 确认数量 | 行 `arrived_qty` | 已有 |
| 拒收数量 | 行 `rejected_qty` | 已有 |
| 差异原因 | 行级 `variance_reason` | **缺**，需新增（或复用 `reason_code`） |

### 17.3 后果差异由 `direction` + `posting_policy` 决定

| 方向 | 确认前库存状态 | 确认后动作 |
|---|---|---|
| `inbound`（采购收货 / 客户退货） | 未过账 | 过账入库（`posted_in_at`、`posted_qty`）→ 上架/质检 |
| `outbound`（销售发货） | `shipped` 时已出库过账 | **不再过账**；只触发开票/收入确认/关单，差异生成退货或索赔 |
| `internal`（调拨接收） | 调拨发运单已出库过账 | 接收单确认后过账入库 |

这说明「确认」是统一动作，「过账」是方向相关的派生行为——两者必须在实现上分开。

### 17.4 统一逻辑（一个入口）

```
confirm_received(doc_id, lines, evidence):
    1. 校验 flow 含 arrived；pod_required=1 时 evidence 必填
    2. 写行 arrived_qty / rejected_qty，写头 pod_received_at / received_by / pod_ref
    3. 调 lifecycle.derive_status()（不直接写状态字符串）
    4. 交 posting_policy：
         inbound  → 库存入账 + 上架/质检
         outbound → 仅发布「已交付」事件（开票/收入/关单）
         internal → 接收组织库存入账
    5. 写 audit_logs（含差异数量）
```

三个方向的差异只出现在第 4 步，前三步完全共用。

### 17.5 不能统一的差异点（保留在场景层）

| 差异 | inbound | outbound |
|---|---|---|
| 数量校验基准 | 采购订单容差、超收策略 | 销售订单数量、退货可退量 |
| 凭证要求 | 收货单即可 | 客户签名/照片（POD）必需 |
| 差异处理 | 检验/让步接收/退供应商 | 退货单/索赔/开票调整 |
| 触发后续 | 库存可用、上架任务 | 计费事件、订单履约关闭 |

### 17.6 落地影响

- `lifecycle` 增加 `confirm_received()`；`posting_policy` 增加 `outbound → event only` 分支；
- 现有 `receipt.post` 与 `shipment.receive` 收敛为对同一方法的调用，差异通过参数与回调注入；
- 新增行级 `variance_reason`（补充 §14 遗漏）；
- UI 复用同一「确认收货」卡片，按 `direction` 切换凭证要求与后续提示（见 §16.6）；
- 单测统一覆盖三方向：同一输入（收 90 / 拒 10），inbound 入库 90、outbound 不动库存、internal 入接收组织仓。

---

## 18. 源头发运确认（ASN / 发货）统一模型

### 18.1 结论

**是同一个模型。** inbound 的 ASN 与 outbound 的发货都表示「源头发运确认」，同属里程碑 `shipped`，事实结构一致；差异只在**谁执行**与**是否过账**。

从对称视角看：

| 角色 | 我方视角 | 对方视角 |
|---|---|---|
| 源头发运 | 我方发货（outbound） | 供应商 ASN（inbound） |
| 目标收货 | 采购收货（inbound） | 客户 POD（outbound） |

`ASN` 与「发货」是同一条事件链的两端视角，正如 `POD` 与「收货」是同一确认的两端视角。

### 18.2 统一事实字段（现有结构已支持）

| 事实 | 字段 | 现状 |
|---|---|---|
| 发运时间 | 头 `shipped_at` | 已有 |
| 发运数量 | 行 `shipped_qty` | 已有 |
| 计划日期 | 头 `planned_date` | 已有 |
| 承运商 | 头 `carrier_name` | 已有 |
| 运单号 | 头 `tracking_no` | 已有 |
| ASN 号 | 头 `asn_no` | 已有 |
| 发运执行方 | 头 `dispatch_source`（`self` / `counterparty`） | **缺**，需新增 |
| 执行人 | 头 `shipped_by` | **缺**，需新增 |

### 18.3 后果差异由 `posting_policy` 决定

| 方向 | 发运确认后的动作 |
|---|---|
| `outbound` | **出库过账**（`posted_out_at`，库存减少）+ 计费里程碑 |
| `inbound`（ASN） | 默认**不产生库存事务**（`transit_mode=memo`）；登记在途状态、预计到货，用于预约收货与「ASN vs 实收」差异比对；`transit_mode=inventory` 时记「在途物资」段，见 §19 |
| `internal`（调拨发运） | 调出组织**出库过账**，接收组织等待到货确认 |

关键：`asn_required=1` 只要求「发运确认」这一事实存在，并不意味着 inbound 要过账——过账仍由 `direction` 决定。

### 18.4 统一入口

```
confirm_dispatched(doc_id, lines, evidence):
    1. 校验 flow 含 shipped；asn_required=1 时 asn_no 必填
    2. 写行 shipped_qty，写头 shipped_at / carrier_name / tracking_no / dispatched_by
    3. 调 lifecycle.derive_status()
    4. 交 posting_policy：
         outbound / internal departure → 出库过账
         inbound（ASN）               → 只登记在途，不过账
    5. 写 audit_logs
```

### 18.5 与 §17 的对称性

| 里程碑 | 统一动作 | 场景层差异 |
|---|---|---|
| `shipped` | 源头发运确认（`confirm_dispatched`） | inbound 为外部通知、outbound 为我方执行 |
| `arrived` | 目标方收货确认（`confirm_received`） | inbound 要过账、outbound 只触发计费 |

两条链完全同构，四个端点（ASN / 发货 / 收货 / POD）共用两套事实字段与两个入口方法。

### 18.6 不能统一的差异点

| 差异 | inbound ASN | outbound 发货 |
|---|---|---|
| 数据来源 | EDI/API 导入或人工录入，需幂等去重 | 我方操作，拣配/分配/序列号校验 |
| 数量语义 | 供应商预告数量，允许与实收有差异 | 我方实际出库数量，须与订单/库存一致 |
| 差异归属 | 供应商责任（短装/错发） | 我方责任（错发/漏发） |
| 凭证 | 装箱单/ASN 报文 | 发运单/装箱单/物流面单 |

### 18.7 新增字段与遗漏

1. 头 `dispatch_source`（`self` / `counterparty`）：否则报表无法区分「我方发出」与「对方通知」；
2. 头 `shipped_by`：与 `received_by` 对称；
3. ASN 幂等唯一键：`(tenant_id, from_party_id, asn_no)` 唯一，防重复导入；
4. 在途库存口径：inbound ASN 是否计入「在途库存」报表，需与库存域确认（不影响状态机）。

---

## 19. 在途配置（`transit_mode`）

### 19.1 先修正一处口径冲突

原稿 §4.9 写「`shipped` 阶段的在途量进入 `inventory_balance`」，而 §18.3 写「inbound ASN 不产生库存事务」——两者只在「是否启用真实在途库存」时才同时成立。

结论：**在途不是固定结论，而是一档配置**。按单据类型声明 `transit_mode`，由状态机与 `posting_policy` 读取。

### 19.2 三档配置

| `transit_mode` | 语义 | 进 `inventory_balance` | 报表 | 典型场景 |
|---|---|---|---|---|
| `none` | 不跟踪在途 | 否 | 只看 `shipped_at` | 短途、即时交付、厂内直送 |
| `memo`（默认） | 只做数量参考，不动库存 | 否 | 在途量 = `Σ(shipped_qty - arrived_qty)` | 绝大多数采购 ASN、销售发货 |
| `inventory` | 真实「在途物资」库存段 | 是（虚拟 `transit` 库位） | 同 `memo`，且参与可用量与金额 | 跨组织调拨、FOB/CFR 采购、VMI/寄售 |

默认值矩阵（可按单据类型覆盖）：

| 方向 | 默认 | 可切换为 |
|---|---|---|
| `inbound` | `memo`（供应商在途，非我方库存） | `inventory`（在途物资，货权已转移） |
| `outbound` | `memo`（客户在途） | `inventory`（我方仍承担在途风险，如寄售/VMI 发出） |
| `internal` | `inventory`（两组织均为我方库存） | `memo`（短途直送可关闭） |

### 19.3 货权归属（谁的在途）

由既有字段 `title_transfer_point` 决定：

| 取值 | 含义 | 在途段归属 |
|---|---|---|
| `departure` | 发出即转移货权 | 目标方（`to_org`） |
| `arrival` | 到达才转移货权 | 源方（`from_org`） |

要求：`inventory` 模式下在途段必须有明确货主与虚拟库位，**不允许出现无主在途**；`memo` 模式不受此约束。

### 19.4 配置项与校验

`type_definition`（`scope_bo='delivery' && level='header'`）新增：

| 配置 | 说明 |
|---|---|
| `transit_mode` | `none` / `memo` / `inventory` |
| `transit_location_id` | `inventory` 时必填（虚拟在途库位） |
| `transit_org_id` | 跨组织在途必填 |
| `transit_overdue_days` | 可选，超期在途告警阈值 |

lint 追加：

| 编号 | 规则 |
|---|---|
| L8 | `transit_mode=inventory` ⇒ `transit_location_id` 非空 |
| L9 | `direction=internal` 且 `inventory` ⇒ `transit_org_id` 非空 |
| L10 | `transit_mode=none` ⇒ 运行期断言不得出现 `transit` 库存事务 |

### 19.5 与状态机 / `posting_policy` 的联动

| 里程碑 | `memo` | `inventory` |
|---|---|---|
| `shipped` | 只更新在途视图 | 写 `transit` 段库存事务（方向由 `direction` 决定） |
| `arrived` | 在途量减少 | 从 `transit` 转入目的 `inspection` 库位；`outbound` 按货权结转 |
| `posted` | 无库存动作 | **断言 `transit` 段归零** |
| `reversed` / `cancelled` | 无 | 冲销 `transit` 段，且必须与状态推进同事务 |

在途清理必须与状态推进在同一事务内，禁止出现「状态已推进、在途段残留」的幽灵库存。

### 19.6 UI

- 台账「在途」列：`memo` 只读数量；`inventory` 显示数量 + 库位/组织；
- 详情页「在途」卡片：承运商、运单号、预计到货、超期标记；
- 配置页显示 `transit_mode` 与 `transit_location_id`（`inventory` 时必填）；
- `none` 模式不显示在途区块（与 §16.6 显隐规则一致）。

### 19.7 口径补充

1. 在途量**派生**为 `Σ(shipped_qty) - Σ(arrived_qty)`，不单独存列，避免双写；
2. 多次发运时按累计差计算，不按单次事件；
3. 日结校验：`transit` 段余额 = 在途派生量，不平即告警；
4. 超期在途只告警、不自动关闭单据，保持状态单调。

---

## 20. 粒度归属：表头 vs 行

### 20.1 判断准则

不要按「方便」决定，按**事实的天然粒度**决定，四问即可：

| 问题 | 归表头 | 归行 |
|---|---|---|
| 这个事实描述的是「一类单据怎么运作」吗？ | ✅ 策略/开关 | ❌ |
| 这个事实必须精确到物料/批次/序列号/库位吗？ | ❌ | ✅ |
| 这个事实是「一份凭证/一个承运商/一个人/一个时间」吗？ | ✅ | ❌ |
| 这个事实是「总量/进度展示」吗？ | ✅ 派生聚合 | 行是明细来源 |

一句话：**策略在头，实物在行，证据在头，进度两头都有但只有行是事实源。**

### 20.2 归属矩阵

| 事实 | 归属 | 现有字段 | 说明 |
|---|---|---|---|
| `milestone_flow` / `asn_required` / `pod_required` / `transit_mode` 等配置 | **表头（doc_type 级）** | `type_definitions` | 同一单内不允许混用两套策略 |
| 承运商 / 运单号 / ASN 号 | **表头** | `carrier_name` / `tracking_no` / `asn_no` | 一次发运一份运单；多运单需拆单或建包装层 |
| 签收人 / 签收时间 / POD 凭证 | **表头** | `received_by` / `pod_received_at` / `pod_ref` | 一份签收单对应整单 |
| 发运人 / 发运时间 | **表头** | `shipped_by`（待补） / `shipped_at` | |
| 计划/实际日期 | **表头** | `planned_date` / `arrived_at` | |
| 发运/到货/过账/拒收数量 | **行** | `shipped_qty` / `arrived_qty` / `posted_qty` / `rejected_qty` | 必须按物料/批次计量 |
| 差异原因 | **行** | `variance_reason`（待补） | 同一单不同行可不同原因 |
| 批次 / 序列号 / 计量单位 | **行** | `lot_no` / `serial_no` / `uom_id` | |
| 在途库存段（`inventory` 模式） | **行** | 库存事务按行 + 虚拟 `transit` 库位 | 库存永远不能只有总额 |
| 在途数量展示 | **表头派生** | `Σ(shipped_qty - arrived_qty)` | 不落列，避免双写 |
| 单号 / 来源单 / 方向 / 组织 / 库位 | **表头** | `delivery_no` / `source_doc_id` / `direction` / `from_*` / `to_*` | 一单一个流向 |

### 20.3 状态为什么必须双级

| 层级 | 值 | 来源 | 用途 |
|---|---|---|---|
| 行 `status` | 该行自身里程碑 | 由行数量派生 | 支撑部分发运/部分收货、行级关闭 |
| 头 `status` | 整单最远里程碑 | 由**行状态 + 头事件**按 `advance_rule` 聚合 | 列表、筛选、看板、对外 API |

约束：

1. **行状态是唯一事实源**（实际由数量派生，不是独立维护的字符串）；
2. 头状态是**聚合结果**，不是第二个事实源；
3. 禁止头行各写一套状态而没有派生关系——这是三套服务历史问题的复现；
4. `advance_rule=all_lines` 时头状态 = 所有有效行的最小公共里程碑；`any_line` 时取最远。

### 20.4 「在途」的具体归属（回答本轮问题）

| 维度 | 归属 |
|---|---|
| 是否跟踪、跟踪到什么深度（`transit_mode`） | **表头**（doc_type 配置） |
| 在途数量 | **行**（`shipped_qty - arrived_qty` 逐行派生） |
| 在途库存段 | **行**（item/lot/serial/location 维度） |
| 在途总额展示 | **表头**（行汇总） |
| 货权归属（`title_transfer_point`） | **表头**（整单一个贸易条款） |

错误放置的后果：把 `transit_mode` 放行级 → 同单混合语义、配置爆炸；把在途数量放表头 → 丢失批次维度，无法部分到货与过账。

### 20.5 ASN / POD 的归属

- **ASN**：号、发运时间、承运商、运单 = 表头；发运数量 = 行。
- **POD**：签收人、签收时间、凭证 = 表头；签收/拒收数量、差异原因 = 行。

即「一份凭证 + 多行数量」，两者都不能只存在于一侧。

### 20.6 实现约束

1. 数量字段是唯一事实源，`status` 与「在途量」都**派生**，不单独维护；
2. 禁止在表头重复存行级汇总列（如头 `total_shipped_qty`），需要时用视图或查询聚合；
3. 行级配置只允许「适用性标记」（如 `is_stockable`），不允许「策略值」；
4. 多运单/多包装场景不靠行级承运商解决，而是拆单或引入包装层（后续扩展）。

---

## 21. 签收差异处理：Oracle Fusion / SAP 对标与统一设计

### 21.1 对标总览

| 场景 | Oracle Fusion | SAP | 共同范式 |
|---|---|---|---|
| 采购收货 | 超收容差（None/Warning/Reject）+ 早/晚到天数容差；`Inspection Required` 时收货→检验（可整行或部分接受/拒收）→上架；`Corrections` 纠正；`Return to Supplier`；`Receipt Exceptions` 集中查看 | 超交货/欠交货容差（% 或数量，警告或报错）；GR 进非限制或冻结库存；GR-based IV；退货交货（MIGO 122）；「交货完成」标记 | **容差 + 检验 + 差异单据** 三件套 |
| 销售签收 | 签收确认（POD）差异 | POD 数量确认；系统内置正/负差异过账，原因码驱动纠正；**以 POD 数量开票**，避免事后贷项 | 差异**不重复过账库存**，只影响计费与索赔 |
| 调拨收货 | 预期量 vs 实收（+破损）比对，列差异项 | 工厂级「在途库存」；超/欠收容差；重复收货会报「在途库存超量」 | **在途必须清零**，差异要明确归属 |

### 21.2 差异分四类，落点不同

| 类型 | 示例 | 落点 |
|---|---|---|
| 数量差 | 短装、超收 | 行：`arrived_qty` 与订单/发运量比对 |
| 质量差 | 破损、不合格 | 行：`rejected_qty` + 处置 |
| 时间差 | 早到、迟到 | 头：`arrived_at` vs `planned_date`，容差按天 |
| 单据差 | 无单、错单、重复收货 | 头：`source_doc_id` 缺失/重复，直接拒绝 |

### 21.3 处置动作（行级 `disposition`，五选一）

| 动作 | 含义 | 后续单据 |
|---|---|---|
| `accept` | 正常接受 | 无 |
| `concession` | 让步接收（降级使用/折价） | 价格调整事件 |
| `return` | 退回对方 | 生成反向交付单（`purchase_return` / `sales_return` / 内部反向调拨） |
| `scrap` | 报废 | 库存调整单 |
| `replace` | 要求补发 | 新建交付单，关联原单 |

财务后果（借项/贷项/索赔）由**事件**驱动，交付单不直接生成会计凭证——与 SAP 的「差异过账」和 Fusion 的「Receipt Exception 后续处理」保持同一分工。

### 21.4 采购收货差异

流程：容差判定 →（可选盲收）→ 收货库位 →（可选检验）→ 接受/拒收 → 上架 → 差异单据。

1. **超收**：容差内按配置放行（`warning` 提示或直接允许）；超出则 `reject`（SAP 报 Excess delivery，Fusion 直接阻止）。
2. **欠收**：不阻塞收货，但影响订单行「交货完成」判定（SAP `Delivery Completed`；Fusion 关闭订单行）。
3. **检验拒收**：`Inspection Required` 时先进收货库位，检验后部分接受/部分拒收，拒收部分生成 `purchase_return`。
4. **纠正**：未过账可直接改数量（Fusion `Corrections`）；已过账只能冲销后重开（SAP reversal + 重新收货）。
5. **无单收货**：Fusion 有 unordered receipt；本系统要求 `source_doc_id` 必填，否则走例外审批，不进三单匹配。

### 21.5 销售签收差异

1. **POD 数量是开票基数**（SAP 标准做法），不是发运数量；
2. 负差异（短少/破损）→ 贷项凭证或索赔；正差异（客户多收）→ 借项或退回；
3. **库存不重复过账**：出库已在 `shipped` 完成，签收差异只影响应收与索赔；
4. 客户退货走 `sales_return` 反向单，**不回改原交付单数量**（保持事实不可变）；
5. `pod_required=1` 时凭证必填（§17）。

### 21.6 调拨收货差异

1. **在途段**：`transit_mode=inventory` 时是真实库存段，`memo` 时只在途报表（§19）；
2. **接收差异**：按调拨单行容差判定超/欠收；
3. **归属三选一**：发出方短装 / 运输损失 / 接收方错收——决定由谁承担，不决定状态；
4. **处理**：接收确认 → 差异行 → 退回发出方（反向 `internal_transfer`）或盘盈盘亏调整；
5. **在途清零校验**：接收过账后 `transit` 段必须归零，否则报「在途超量」（对应 SAP `stock in transit is exceeded`，常见于重复收货）；
6. **调拨价差**属库存估值层，交付单不承担。

### 21.7 落到本系统的字段与单据

| 项 | 设计 |
|---|---|
| 行字段 | `disposition`（新增）、`variance_reason`（新增）、`rejected_qty`（已有）、`arrived_qty`（已有） |
| 头字段 | 无新增；容差不落交付单，做**校验时读取**订单/配置 |
| 容差来源 | 优先级：来源订单行 → `type_definition` 默认值 |
| 差异单据 | 复用已有 `doc_type`：`purchase_return` / `sales_return` / 内部反向 `internal_transfer` |
| 检验段 | `inspection` 库位，检验中数量不计入可用量 |
| 差异事件 | 发布 `delivery.discrepancy`，由计费/索赔/质检订阅，不直接写凭证 |
| 状态机 | **差异不进状态机**：`arrived` 照常推进，差异是并行事实，靠反向单/调整单闭环 |

### 21.8 采纳与不采纳

采纳：三档容差动作、盲收、检验段、原因码、五类处置、反向交付单、POD 开票基数、在途清零断言。

不采纳：
- 交付单内直接生成财务凭证（应走事件与凭证域）；
- 每行独立审批流（默认单头审批，配置可开）；
- 用状态值表达差异（会产生状态爆炸，违反 §12 单调性）。

补充的遗漏字段：`disposition`、`variance_reason`；可选 `tolerance_snapshot`（记录收货时使用的容差，便于追溯）。

### 21.9 测试要点

1. 超收容差三档（none / warning / reject）行为正确；
2. 部分签收 + 拒收：头状态 `arrived`，行 `rejected_qty` 正确，生成反向单；
3. outbound POD 差异不改库存，只发 `discrepancy` 事件；
4. 调拨接收后 `transit` 归零；重复收货被拒并提示在途超量；
5. 已过账单据的纠正被拒，提示走冲销重开。

---

## 22. T14 细化：处置动作 / 方向单 / 差异事件

### 22.1 头部产品的处置模型对标

| 产品 | 原因 | 处置 | 关键机制 |
|---|---|---|---|
| Dynamics 365 SCM | 退货原因码（return reason code） | **处置代码 + 处置动作**（Credit only / Credit / Replace and credit / Replace and scrap / Scrap / Return to customer / Quarantine） | 原因与处置**分离**；处置可在建单、到货登记、装箱单更新、隔离单结束时指定；每个动作有明确财务 + 物流影响 |
| Oracle Fusion | 退货原因 | **Return Type**（Cancel the Item / Return for Credit / Return for Replacement / Repair / Receipt and No Credit） | 退货必须**针对原销售订单**创建；不同类型决定是否收货、是否贷项、是否换货 |
| SAP | 退货原因（`MSR_C_RET_REASON`） | **后续活动 / 退款码**（入库、报废、换货、维修、贷项请求；退款由 BAdI 决定） | 标准退货交货 + 高级退货管理（多步退货）；检验后再决定去向，支持部分处置 |

三条共同结论：

1. **原因码与处置动作必须分离**（原因解释「为什么」，处置决定「怎么办」）；
2. **处置可以有多个结果**：同一行可一部分退回、一部分报废；
3. **处置决定后有独立的执行生命周期**（审批→执行→完成），不是收货动作的附属字段。

### 22.2 处置动作枚举（7 个，封闭集合）

| `action` | 库存后果 | 财务后果 | 生成单据 | 典型场景 |
|---|---|---|---|---|
| `accept` | 入可用库存 | 无 | 无 | 差异在容差内 |
| `credit_only` | 不入库（货不退回） | 贷项/退款 | 无 | 小额短装、客户保留货物 |
| `return_credit` | 退入良品或隔离库存 | 贷项/借项 | 方向单 | 客户退货、采购退货退款 |
| `replace` | 原货按 restock 或 scrap 处理 | 视合同（可免费） | 补发交付单 | 质量换货 |
| `repair` | 入维修库位，修后返还 | 维修费 | 方向单 + 返还单 | 保修维修 |
| `scrap` | 入报废库位 | 损失过账/索赔 | 库存调整单 | 破损不可用 |
| `return_to_party` | 不入库 | 无（或运费） | 反向交付单 | 拒收、错发 |

方向映射：

| 方向 | `return_credit` 生成 | `replace` 生成 |
|---|---|---|
| `inbound`（采购） | `purchase_return`（退供应商） | 新的 inbound 交付单（供应商补发） |
| `outbound`（销售） | `sales_return`（客户退货入库） | 新的 outbound 交付单（补发） |
| `internal`（调拨） | 反向 `internal_transfer` | 反向调拨 + 新调拨 |

### 22.3 处置记录落表：用子表，不塞行字段

同一行差异可拆成多个处置（如拒收 10 = 报废 6 + 退回 4），塞进行字段无法表达。因此新增轻量子表：

```
delivery_dispositions
  id, tenant_id, delivery_id, delivery_line_id
  qty                 -- 本处置数量（Σ 行内处置量 ≤ rejected_qty）
  reason_code         -- 原因码（字典可配，按 doc_type/direction 限定）
  action              -- 22.2 的 7 值枚举
  status              -- pending / approved / executed / cancelled
  return_delivery_id  -- 生成的方向单（可空）
  finance_ref         -- 贷项/借项/索赔引用（可空）
  decided_by / decided_at / executed_by / executed_at / note
```

约束：

- `Σ delivery_dispositions.qty ≤ delivery_lines.rejected_qty`；
- 只有 `status=executed` 才允许产生库存/财务副作用；
- 同一 `(delivery_line_id, reason_code, action, batch_key)` 唯一，保证幂等。

### 22.4 处置生命周期

```
pending → approved → executed
   ↓          ↓
cancelled  cancelled
```

- `pending`：确认收货时自动生成（按原因码默认动作）；
- `approved`：`scrap`、超过金额阈值的 `credit_only` 必须审批；其余可配置免审；
- `executed`：库存动作 + 方向单 + 财务引用全部落地后置位；
- 取消只能发生在 `executed` 之前；已执行只能靠反向单冲销。

### 22.5 方向单（反向交付单）模型

| 项 | 设计 |
|---|---|
| 引用 | 头 `return_against_id` 指向原交付单；行 `source_line_id` 指向原行 |
| 数量 | 方向单行 `qty` = 本处置数量；**原单数量永不修改** |
| 方向 | `purchase_return` 为出站；`sales_return` 为入站；内部退回为反向调拨 |
| 生命周期 | `draft → released → shipped / received → closed`，独立于原单状态 |
| 幂等 | 主键 = `(variance_id, source_line_id)`，重复执行返回既有单 |
| 部分 | 一个差异可生成 0..N 张方向单；一张方向单可含多行 |
| 完成 | 方向单 `closed` 后回写处置为 `executed` |

### 22.6 差异事件契约

采用 CloudEvents 1.0 信封 + 事务性 outbox 投递。

**事件类型（v1）**

| 事件 | 触发点 | 主要订阅者 |
|---|---|---|
| `delivery.discrepancy.detected.v1` | `confirm_received` 检出 `rejected_qty>0` 或超容差 | 质检、供应商评分、告警 |
| `delivery.disposition.decided.v1` | 处置审批通过 | 计费、索赔、库存 |
| `delivery.disposition.executed.v1` | 库存/单据动作完成 | 财务、对账 |
| `delivery.return.created.v1` | 方向单创建 | 仓储、运输 |
| `delivery.return.completed.v1` | 方向单关闭 | 索赔、供应商评分 |

**信封**

```
specversion: "1.0"
id: uuid                       # 消费幂等键
source: "meta/delivery"
type: "delivery.discrepancy.detected.v1"
subject: "delivery/{delivery_id}/line/{line_id}"
time: ISO8601
datacontenttype: "application/json"
data:
  tenant_id, delivery_id, delivery_no, doc_type, direction
  line_id, item_id, lot_no, uom_id
  shipped_qty, arrived_qty, rejected_qty
  reason_code, action, disposition_id
  actor_id, doc_version
```

**投递与一致性**

| 项 | 规则 |
|---|---|
| 事务性 | outbox 行与业务写入同一事务提交，回滚不产生事件 |
| 语义 | 至少一次（at-least-once），消费方按 `id` 去重 |
| 顺序 | 按 `delivery_id` 分区有序；`doc_version` 单调，旧版本丢弃 |
| 重试 | 指数退避 + 死信队列；事件失败不阻塞收货/处置主流程 |
| 事实源 | 交付单与处置表是事实源，事件只是通知；订阅方**不得**回写交付单 |

### 22.7 与现有能力的关系

| 现有能力 | 用法 |
|---|---|
| `reversal_orchestrator` | 方向单取消/冲销复用；差异事件不参与冲销编排 |
| `doc_flow_rule` | 原单 → 方向单的流转边继续由元数据声明，不硬编码 |
| `posting_policy` | 处置执行时的库存副作用走同一入口（入良品/隔离/报废库位） |
| `audit_logs` | 处置状态每次变更写审计，含原因码与数量 |
| 既有 `purchase_return` / `sales_return` | 直接复用，不新建单据类型 |

### 22.8 配置与权限

| 配置 | 说明 |
|---|---|
| `reason_code` 字典 | 按 `doc_type × direction` 限定可用集合 |
| 原因码 → 默认动作 | 可配置映射，执行时可覆盖（需权限） |
| 动作 → 审批要求 | `scrap` 必审；`credit_only` 超阈值必审 |
| 动作 → 权限点 | 沿用 object_type 权限，新增 `delivery:dispose`、`delivery:approve_disposition` |
| 容差 | 与处置解耦：容差决定「是否阻断收货」，处置决定「差异怎么处理」 |

### 22.9 任务拆分（T14 子任务）

| 子任务 | 内容 | 验收 |
|---|---|---|
| T14.1 | 枚举与字典：7 动作 + 原因码 + 默认映射 | 配置校验通过；未知原因码被拒 |
| T14.2 | `delivery_dispositions` 子表 + 读写 API | 拆分处置（6 报废 + 4 退回）可落库 |
| T14.3 | 处置编排：审批 → 库存动作 → 方向单 → 回写 | 幂等：重复执行不产生第二张方向单 |
| T14.4 | outbox + 5 类事件发布 + 订阅示例 | 事务回滚不产生事件；消费去重生效 |
| T14.5 | UI 处置面板（行级拆分、审批、执行状态） | 见 §16 显隐规则；执行后按钮禁用 |
| T14.6 | 待收余量：`open_qty` 派生 + `backorder_policy`（create/close/ask） | §22.11.4 四条新增测试通过 |

### 22.10 测试要点

1. 一行拆多处置（6 报废 + 4 退回）数量守恒；
2. 同一处置重复执行只生成一张方向单；
3. outbox 与业务同事务：回滚后无事件；
4. 消费方按 `id` 去重，重复投递无副作用；
5. `scrap` 未授权被拒；超阈值 `credit_only` 进入审批；
6. `credit_only` 库存不变、只发财务事件；
7. `return_credit` 原单数量不变，方向单可独立完成；
8. 旧版本事件（`doc_version` 较小）被丢弃。

---

## 22.11 第二轮对标：NetSuite / Odoo / Infor / Epicor / Manhattan

### 22.11.1 对标结果

| 产品 | 关键机制 | 对我们的含义 |
|---|---|---|
| NetSuite | 调拨单状态：`Pending Fulfillment → Pending Receipt（在途，仍计源仓库存）→ Partially Received → Received`；收货时从源仓 `Inventory In Transit` 科目转出、转入目标仓存货科目 | 在途必须有**科目语义**，不只是库位；「部分收货」是正规状态 |
| NetSuite | 客户退货状态：`Pending Approval → Pending Receipt → Partially Received → Pending Refund → Refunded`；供应商退货：`Pending Return → Partially Returned → Pending Credit` | **退货与退款/贷项解耦**，先退后贷；方向单独立生命周期 |
| Odoo | 部分收货时强制选择：`Create Backorder / No Backorder / Discard`，欠收自动生成补收单 | 欠收余量必须有一等公民机制，不能当处置 |
| Infor WMS | 退货原因代码化：`RPRTV`（退供应商）/`RPINT`（内部维修）/`RPMNT`（保养）/`RCGVT`（召回）/`COOUT`（呆滞）/`SHDOR`（重复订单） | 原因码应是**代码化枚举**，不是自由文本 |
| Epicor | 检验不合格 → 转 **DMR**（Discrepancy Material Report）→ 带原因码的借/贷项 | 差异要**单据化**，与财务动作分离 |
| Manhattan SCALE | 逆向物流按处置代码路由：`RTV` / `SCRAP` / `REFURB`，照片验证，自动回写 ERP | 处置代码可与行业缩写对齐，便于集成 |

### 22.11.2 被确认的设计（无需改）

1. 原因与处置分离（Infor 原因码、Manhattan 处置码、D365 处置动作）；
2. 处置/退货有独立生命周期（NetSuite 的 `Partially Returned → Pending Credit`）；
3. 退货与财务解耦（先退后贷），我们的 `finance_ref` 可空并异步回填正确；
4. 处置代码化、可映射外部系统（建议增加 `external_code` 映射字段）。

### 22.11.3 需要修正的五点

**R1｜补「待收余量（backorder）」，它不属于处置动作**

- 定义：`open_qty = planned_qty - arrived_qty`（inbound）/ `planned_qty - shipped_qty`（outbound），**派生不落列**；
- 策略 `backorder_policy`：`create`（生成后续交付单）/ `close`（关闭余量）/ `ask`（确认时询问，对应 Odoo 三选项）；
- 与处置的区别：backorder 处理「还没到的货」，disposition 处理「已到但不合格的货」；
- UI：`open_qty > 0` 时显示「部分收货」标签，不新增状态值。

**R2｜原因码改为代码化枚举**

- 标准集建议：`SHORT`（短装）/ `OVER`（超收）/ `DAMAGE`（破损）/ `QUALITY`（质量）/ `WRONG_ITEM`（错发）/ `LATE`（迟到）/ `DOC_MISMATCH`（单据不符）/ `OTHER`；
- 支持按租户扩展，但必须带 `code` + `name` + 适用 `doc_type/direction`；
- 禁止自由文本写库，`note` 才是自由文本。

**R3｜在途段只带「段标识」，不带会计科目**

- 本系统**没有总账/凭证引擎**：`expense_account_code` 只是行上的费用归集属性（见 `inventory_adjustment_line`、采购行），库存事务不生成借贷分录；
- 因此事件只携带 `transit_segment`（tenant / org / location / stock_status）+ 数量，**不携带科目代码**；
- 若后续接入估值，可加 `valuation_class`（估值类），科目仍由财务侧按「估值类 → 科目」映射；
- **撤销上一版提出的 `transit_account_code` 配置项**，不新增该字段——避免交付域与会计政策耦合。

**R4｜方向单增加 `external_code` 与部分退货支持**

- 处置动作保留 7 个内部枚举，另加 `external_code`（如 `RTV` / `SCRAP` / `REFURB`）便于对接 WMS/财务；
- 方向单必须支持部分退货（NetSuite `Partially Returned`），现有设计已满足，补测试。

**R5｜差异单据化确认**

- Epicor 的 DMR 表明：差异记录本身应是可查询、可审批、可统计的单据；
- 我们的 `delivery_dispositions` 承担该角色，需补「按原因码/供应商/物料统计」的视图，但不新建 DMR 单据类型。

### 22.11.4 对任务与测试的影响

| 项 | 变更 |
|---|---|
| T14.1 | 原因码改为代码化枚举（R2），补 `external_code`（R4） |
| T14.2 | 子表补 `external_code`；`open_qty` 走派生视图（R1） |
| T14.3 | 处置编排增加 `backorder_policy` 分支（R1） |
| 新增 T14.6 | 待收余量：`open_qty` 派生 + `backorder_policy=create` 生成后续交付单 |
| 新增测试 | ① 短收 10 → `create` 生成 10 的后续单；② `close` 后 `open_qty` 归零且不生成单；③ `ask` 分支需返回待确认标记；④ 在途接收事件携带 `transit_segment` + 数量，**不含科目字段** |
| 统计视图 | 按 `reason_code / item / from_party` 聚合处置量与金额（R5） |

---

## 23. 异常与逆向流程：补充清单

### 23.1 异常分类（先分类，再逐项查漏）

| 类别 | 典型异常 | 已有覆盖 |
|---|---|---|
| 数量 | 短装、超收、部分收货 | ✅ §21 / §22.11 |
| 质量 | 破损、不合格、召回 | ⚠️ 有检验与拒收，缺「收货后召回」 |
| 时间 | 迟到、在途超期、RMA 超期 | ⚠️ 有告警，缺处置闭环 |
| 单据 | 重复过账、无单收货、错单 | ⚠️ 仅 ASN 有幂等 |
| 运输 | 丢失、破损、事故 | ❌ 只有索赔事件，无核销流程 |
| 授权 | 代签、越权处置、超额退款 | ⚠️ 有处置审批，缺退款风控 |
| 系统 | 并发确认、事件重复/丢失 | ⚠️ 有状态回查，缺版本锁与对账 |

### 23.2 遗漏清单（按优先级）

| ID | 场景 | 现状 | 补充设计 | 优先级 |
|---|---|---|---|---|
| X1 | **部分冲销**（收 10 只退 5） | 冲销按整单设计 | 红字单支持行/数量小于原单，钩稽原行；累计冲销量 ≤ 原数量 | P0 |
| X2 | **重复过账** | 仅 ASN 有唯一键 | 过账幂等键 `(delivery_id, action, doc_version)` + 唯一索引；重复调用返回既有结果 | P0 |
| X3 | **并发确认** | 状态回查 | 头 `doc_version` 乐观锁 + 条件更新 `WHERE version=?`，冲突返回 `DLV_CONFLICT` | P0 |
| X4 | **可退量超限** | 未定义 | `returnable = shipped_qty - returned_qty - in_return_qty`，超限拒绝；退货在途占用可退量 | P0 |
| X5 | **责任方缺失** | 只有 `variance_reason` | 新增 `liability_party`（supplier / carrier / customer / internal）+ `claim_window_days`；由责任方驱动 §24 的 `claim_type` | P0 |
| X6 | 序列号/批次逆向 | 有序列跟踪 | 逆向必须逐序列回写，状态不可跳变；过期批次禁止 restock，强制 scrap | P0（序列/效期件） |
| X7 | 在途超期与丢失 | 仅告警 | 分级（提醒 → 升级 → 自动理赔事件）+ 丢失核销（走 disposition `scrap`/`credit_only`） | P1 |
| X8 | 退货在途 | 只考虑正向在途 | 逆向也在途（客户已发未收），共用 `transit` 段，计数不影响可用量 | P1 |
| X9 | 整单拒收 | 只有行级 | 头级拒绝：所有行置处置后关闭原单，允许部分行接受 | P1 |
| X10 | 取消语义 | 只有 `cancelled` 终态 | 矩阵：draft 可改可删；released 可取消；shipped 只能冲销或退货 | P1 |
| X11 | 重开 | 终态不可迁出 | 不回退状态，用新单重开并关联 `reopen_of_id` | P1 |
| X12 | 收货后召回/隔离 | 有 `holds` 表 | 召回：hold → 通知已发运 → 退回或报废；复用 `holds` 不新建表 | P1 |
| X13 | 无单收货 | 要求 `source_doc_id` 必填 | 例外通道：临时单 + 后续匹配；超期未匹配转异常清单 | P1 |
| X14 | RMA 超期未到 | 无 | 到期自动关闭并释放可退量，或升级催收 | P2 |
| X15 | 换货双向流 | `replace` 单向 | 支持「先回后出」与「交叉发货」两种策略，配置化 | P2 |
| X16 | 跨期冲销 | 无期间概念 | 事件携带 `period`；已关账期间禁止回写，只能下期红字 | P2 |
| X17 | 逆向钩稽链 | 有 `return_against_id` | 原单 → 方向单 → 换货单 → 退款 的链路查询视图 | P2 |
| X18 | 事件对账 | 有 outbox/DLQ | 日对账：单据处置数 vs 事件数，差异补偿任务 | P2 |

### 23.3 四个必须补强的设计点

**A. 部分冲销与钩稽链**

- 红字单行必须引用原行（`source_line_id`）并携带数量；
- 校验 `Σ反向行数量 ≤ 原行已过账数量`；
- 一张原单可对应多张红字单（分批退），禁用「一单只能全冲」的隐含假设；
- 禁止对红字单再冲销（只能新开正向单），避免链式回滚。

**B. 幂等与并发（三重防护）**

| 层 | 机制 |
|---|---|
| 请求层 | `Idempotency-Key` 头，重复请求返回首次结果 |
| 数据层 | `(delivery_id, action, doc_version)` 唯一索引 |
| 状态层 | 条件更新 + 目标状态回查（复用 `_row_in_state`） |

**C. 责任方与索赔时效**

- `liability_party` 决定索赔对象：supplier → 供应商索赔；carrier → 运输索赔；customer → 客户承担；internal → 内部损耗；
- `claim_window_days` 到期后自动 `accept` 并记录「逾期未索赔」，避免长期挂账；
- 事件载荷增加 `liability_party`、`claim_deadline`，供索赔域订阅。

**D. 逆向在途与可退量**

- 逆向在途 = 客户/供应商已发运、我方未收货，计入 `transit` 段但不计可用量；
- 可退量在任何时刻都要扣除「已退 + 在退中」，防止超退；
- 退货收货后释放/核销在途量，差异走 §22 处置。

### 23.4 取消语义矩阵

| 当前状态 | 能否取消 | 正确做法 |
|---|---|---|
| `draft` | ✅ | 直接删除或置 `cancelled` |
| `released` | ✅ | 置 `cancelled`，释放预留 |
| `staged` | ✅（需回库） | 取消备货，库存回可用 |
| `dispatched` 及以后 | ❌ | 只能冲销或走退货（`reversed` / 方向单） |
| `closed` | ❌ | 新开单，`reopen_of_id` 关联 |

### 23.5 新增事件

| 事件 | 触发 |
|---|---|
| `delivery.discrepancy.overdue.v1` | 差异超过处理时限未闭环 |
| `delivery.transit.overdue.v1` | 在途超期分级触发 |
| `delivery.transit.loss.v1` | 在途确认丢失/损毁 |
| `delivery.return.overdue.v1` | RMA/退货超期未到 |
| `delivery.hold.applied.v1` | 收货后召回/隔离 |

### 23.6 测试补充

1. 部分冲销：收 10 退 5，原单保留 5，红字单数量 5；
2. 对红字单再次冲销被拒；
3. 重复过账请求只有一次库存副作用；
4. 并发确认只有一个成功，另一个返回 `DLV_CONFLICT`；
5. 超退被拒（可退量含在退中占用）；
6. 过期批次强制 `scrap`；
7. 责任方=carrier 时索赔事件携带 `claim_deadline`；
8. 逆向在途不影响可用量，收货后归零。

### 23.7 任务增补

| 任务 | 内容 | 依赖 |
|---|---|---|
| T15 | 部分冲销 + 钩稽链 + 三重幂等 | T3/T6 |
| T16 | 责任方/索赔时效 + 可退量与逆向在途 | T14 |
| T17 | 取消矩阵 + 重开 + 召回（复用 `holds`） | T3 |
| T18 | 异常看板与事件对账 | T14/T15 |

---

## 24. 索赔（Claims）：Oracle Fusion 对标与设计

### 24.1 Fusion 的索赔不是一个对象，而是四类

| 场景 | 所属模块 | 机制 | 结算产物 |
|---|---|---|---|
| 供应商退货索赔 | Receiving + Payables | Return to Supplier；已开票则自动生成 **unmatched debit memo**（invoice source=`Return for Credit`），需跑 Import Payables Invoices；编号 `RFC-<退货事务ID>-<PO>`；站点需勾选「Create Debit Memo from RTS」 | 借项凭证 + 供应商信用 |
| 质量不合格 | Quality Management | 检验超限 → quality issue / NCR → 处置（accept as-is / rework / scrap / RTV）→ **CAR** 跟踪根因 | 报废、返工、退货 |
| 运输货损 | Transportation Management | **Damage Claim 独立单据**：登记 → 通知相关方 → 提交承运商 → 跟踪 → 结案；支持外部系统建单；可判断货物能否继续发运 | 承运商赔付 |
| 客户扣款索赔 | Channel Revenue Mgmt | customer claim 生命周期：Open → Settlement Pending → Settled / Canceled（含 Netting）；lockbox 短付自动建 claim；**Settle Customer Claims 批量**生成 credit memo | 贷项、抵扣（netting） |

**结论**：Fusion 的共性是「**独立索赔单据 + 状态机 + 结算方式 + 批量结算 + 证据**」，这五点我们目前只有 `liability_party` 和 `claim_deadline`，缺索赔单据本身。

### 24.2 统一 Claim 对象

**头**

```
claims
  id, tenant_id, claim_no, claim_type        -- supplier / carrier / customer / quality
  source_type, source_id                      -- delivery / disposition / transit / hold
  counterparty_type, counterparty_id           -- 供应商 / 承运商 / 客户
  liability_party                              -- 与 §23 一致
  currency, claimed_amount, approved_amount, settled_amount
  settlement_method                            -- debit_memo / credit_memo / netting / replacement / write_off
  status, claim_deadline
  owner_id, approver_id
  submitted_at, decided_at, settled_at, closed_at
```

**行**

```
claim_lines
  claim_id, delivery_id, delivery_line_id, disposition_id
  item_id, qty, uom_id, reason_code, claim_amount, evidence_ref
```

约束：

- 一张 claim 可跨多张交付单（批量索赔），但每行必须指向具体交付行或处置；
- `Σ claim_lines.qty ≤ 该交付行可索赔数量`（= 已处置数量 − 已索赔数量）；
- `settled_amount ≤ approved_amount ≤ claimed_amount`。

### 24.3 状态机

```
draft → submitted → under_review → approved → settlement_pending → settled → closed
                          ↓            ↓
                       rejected     cancelled
```

- `rejected` 后可修订重提（新版本号），不原地回退；
- `settled` 由结算流程置位，**不因为方向单完成而自动置位**；
- `closed` 表示对账完成，不可再改。

### 24.4 与交付、处置、方向单的关系

| 对象 | 管什么 | 边界 |
|---|---|---|
| 交付单 + 处置 | 货物怎么处理（入库/报废/退回/换货） | 不管钱 |
| 方向单 | 物流反向（退货/换货运输） | 完成 ≠ 索赔结案 |
| Claim | 钱谁赔、赔多少、怎么结算 | 不影响库存 |

三者解耦：**方向单完成不自动结案 claim；claim 结案也不要求方向单完成**（例如 credit_only 无退货）。

### 24.5 结算方式

| 方式 | 适用 | 说明 |
|---|---|---|
| `debit_memo` | 供应商索赔 | 对应 Fusion 的 RTS → 借项；系统只发布事件与引用，不生成凭证 |
| `credit_memo` | 客户索赔 | 客户扣款/短少，生成贷项请求 |
| `netting` | 客户/供应商 | 与应收/应付净额抵扣，不产生单独凭证 |
| `replacement` | 换货 | 以货抵赔，无资金流 |
| `write_off` | 小额 | 低于阈值直接核销，需审批 |

**批量结算**：按 `counterparty + 期间 + settlement_method` 批量执行（对齐 Fusion 的 Settle Customer Claims），逐条幂等，结果回填 `finance_ref`。

### 24.6 时效与证据

| 规则 | 设计 |
|---|---|
| 索赔窗口 | `claim_window_days`（默认 30，可配）；到期前提醒，逾期自动 `rejected(expired)` 并记录 |
| 金额阈值 | 超过阈值必须审批；阈值按 `claim_type` 配置 |
| 证据 | carrier claim 必须有 POD/照片；supplier claim 必须有检验单；`evidence_ref` 必填 |
| 批量上限 | 单次 settle 记录数与金额上限，防误操作 |

### 24.7 事件

| 事件 | 触发 |
|---|---|
| `delivery.claim.created.v1` / `submitted.v1` | 建单 / 提交 |
| `delivery.claim.approved.v1` / `rejected.v1` | 审批结果 |
| `delivery.claim.settled.v1` | 结算完成，携带 `finance_ref` |
| `delivery.claim.expired.v1` | 超过索赔窗口自动关闭 |

### 24.8 测试要点

1. RTS 且已开票 → 自动生成 `supplier` claim 草稿；
2. 一张 claim 跨两张交付单，行级钩稽正确；
3. `netting` 结算不产生资金凭证，只更新 claim 状态；
4. 超过 `claim_window_days` 自动 `expired`；
5. 金额超阈值进入审批，未审不能 settle；
6. carrier claim 缺 POD 证据被拒；
7. 方向单完成但 claim 未结，两者状态互不影响；
8. 批量 settle 重跑幂等，不重复回填。

### 24.9 任务

| 任务 | 内容 | 依赖 |
|---|---|---|
| T19 | 统一 Claim 对象（头/行/状态机/API） | T14/T16 |
| T20 | 结算方式 + 批量 settle + 4 类事件 | T19 |
| T21 | 质量 CAR 轻量跟踪（新增字段关联 claim，不建独立系统） | T19 |

---

## 25. 交叉验证：SAP / NetSuite / D365 / Ariba

### 25.1 对标

| 产品 | 单据链 | 关键机制 |
|---|---|---|
| SAP SD/MM | 退货订单（RE）→ 退货交货（LR）→ 收货 → **贷项申请（Credit Memo Request，带 billing block 08）** → 贷项凭证 | **申请与凭证两段**；申请未释放被冻结，不能开票 |
| SAP QM | Quality Notification（含任务、8D 报告） | **未完成任务可阻止供应商继续发运** |
| NetSuite | 供应商退货授权（VRA）→ 发货（Item Fulfillment）→ **Bill Credit**（或 Replacement） | 物流先行、贷项后置；VRA 有 `Partially Returned → Pending Credit` |
| Dynamics 365 | 退货单两类：**physical return** / **credit only**；后者直接出 credit note 并关单 | 无物流也能结案 |
| SAP Ariba | QN + 8D 任务；未完成任务触发发货阻断（safeguard） | 质量状态反向约束供应 |

### 25.2 被确认、无需改动的五点

1. 货 / 物流 / 钱三分（四家一致）；
2. 「申请 → 审批 → 凭证」两段式（SAP、NetSuite）；
3. 无物流的 `credit_only` 合法（D365）；
4. 部分退货（NetSuite `Partially Returned`）；
5. 职责分离：建单、审批、结算不能同一人（NetSuite 的 Approver/AP/Controller 分工）。

### 25.3 需要补充的三点

**R6｜索赔是两级单据，不是一级**

- `claim`：申请与审批（对应 Credit Memo Request），增加 `blocked` 标志；
- `settlement_doc_ref`：结算凭证引用（对应 Credit Memo / Bill Credit / Debit Memo），由结算流程回填；
- `blocked=1` 时禁止 settle（对齐 SAP 的 billing block）；
- 两级的好处：审批与资金凭证的节奏天然不同（月结批量结算）。

**R7｜质量闭环可阻断后续收货**

- 配置 `block_future_receipt`：存在未闭环的 quality claim 时，该供应商/物料的后续收货被拦截；
- 拦截返回 `DLV_BLOCKED_BY_CLAIM`，并给出可跳转的 claim 号（对齐 Ariba safeguard）；
- 解除条件：claim 进入 `settled` 或 `closed`，或人工豁免（需权限并留痕）。

**R8｜8D/纠正措施分阶段，不能只记一条备注**

- 简化为 4 阶段：`立项(D1-D2) → 根因(D4) → 措施(D5-D6) → 验证(D7-D8)`；
- 每阶段：责任人、截止日、结论文本、附件；必填阶段未完成不允许 claim `closed`；
- 阶段记录挂在 claim 下（`claim_phases`），不新建独立系统。

### 25.4 对 §24 的影响

| 项 | 变更 |
|---|---|
| `claims` | 增加 `blocked`、`settlement_doc_ref`、`phase`、`block_future_receipt` |
| 状态机 | `approved` 后若 `blocked=1` 不允许进入 `settlement_pending` |
| 收货校验 | 增加 claim 阻断检查（与 §12 状态机同层） |
| T19 | 表结构补上述字段 |
| T21 | 由「CAR 备注」升级为 4 阶段任务 |

### 25.5 测试补充

1. `blocked=1` 的 claim 调用 settle 被拒；
2. `block_future_receipt=1` 且存在未闭环 claim → 收货返回 `DLV_BLOCKED_BY_CLAIM`；
3. 8D 必填阶段未完成 → claim 不能 `closed`；
4. 建单人与审批人相同 → 被拒（职责分离）；
5. 结算凭证回填后 `settlement_doc_ref` 非空且格式正确。

---

## 26. Block / 冻结控制：统一控制面模型

### 26.1 现状：至少五处各自为政

| 位置 | 形态 | 问题 |
|---|---|---|
| 库存 `holds` | 独立表（数量/原因/状态） | 只覆盖库存 |
| claim 阻断（§25 R7） | 收货代码里的 `if` | 硬编码，新增场景就要改代码 |
| 审批冻结（SAP billing block 思路） | 单据上的 `blocked` 字段 | 每个模块一个字段 |
| 客户信用冻结 | 客户/订单字段 | 无统一放行入口 |
| 召回 / 隔离 | 复用 `holds` | 语义模糊，难区分质量与库存 |

### 26.2 结论：可以统一，但它是「控制对象」，不是业务单据

- 业务单据承载数量、金额、参与方；**block 只承载「禁止某个动作」的约束**；
- 可以复用单据壳：编号、状态、审批、审计、时效；
- 关键边界：**block 不进入业务状态机**，只在动作前置校验层生效。

### 26.3 三层模型

**① 定义层（元数据/配置）**

```
block_definitions
  code            -- 唯一码，如 RECEIPT_QUALITY_HOLD
  name
  scope_type      -- delivery / stock / supplier / partner / invoice / production
  stage           -- release / stage / ship / post / receive / pay / close
  effect          -- hard / soft / warn
  release_role    -- 允许释放的角色
  auto_expire_days
  allow_partial   -- 是否支持数量级冻结
  allow_posting   -- 冻结期间是否允许过账/记账（对齐 Oracle Accounting Allowed）
  manual_release_allowed  -- 是否允许人工释放（系统自动 block 通常为 false）
  release_reason_required -- 释放是否必须填原因码
```

**② 实例层**

```
blocks
  id, tenant_id, block_no
  definition_code
  object_type, object_id            -- header/line 级
  dimension_key                     -- 维度级：supplier_id+item_id+lot_no
  scope_level                       -- header / line / lot / qty / dimension
  blocked_qty                       -- 支持部分冻结（可空=全部）
  stage_mask                        -- 生效阶段集合
  effect                            -- 冗余定义快照，防配置漂移
  source_type, source_id            -- manual / claim / hold / ncr / credit / recon
  status                            -- active / released / expired / superseded
  applied_by, applied_at
  released_by, released_at, release_note
  expires_at
```

**③ 校验层（唯一入口）**

```
BlockService.check(object_type, object_id, stage, context) -> [BlockHit]
BlockService.assert_not_blocked(...)  -> 命中 hard 直接抛错
```

统一错误契约：

| effect | 行为 |
|---|---|
| `hard` | 拒绝动作，返回 `BLK_HARD_BLOCKED` + `block_no` + 释放入口 |
| `soft` | 需 `override_token`（授权人签发），记录覆盖审计 |
| `warn` | 放行并写提示，`warn` 命中计入异常看板 |

### 26.4 五维模型（统一的关键）

| 维度 | 取值 | 例子 |
|---|---|---|
| 作用域 | header / line / lot / qty / dimension | 整单冻结、某批次冻结、供应商维度冻结 |
| 阶段 | release / stage / ship / post / receive / pay / close | 只拦收货不拦开票 |
| 等级 | hard / soft / warn | 质量问题 hard，信用问题 soft |
| 来源 | manual / claim / hold / ncr / credit / recon | 质量问题来自 claim，对账差异来自 recon |
| 时效 | 永久 / `expires_at` / 自动释放 | 索赔窗口 30 天 |

**同一条阵可以同时存在多个 block，取最严者生效。**

### 26.5 与状态机的边界

- block 不写 `deliveries.status`，也不阻止状态派生；
- 只拦截「动作」：下达、备货、发运、过账、收货、结算、关单；
- 状态可以推进到「需要人来放行」的位置，但动作被拦。

### 26.6 迁移路径：`holds` → `blocks`（复用统一交付的手法）

1. 新建 `block_definitions` + `blocks`；
2. `holds` 降级为兼容视图（stock 域 block 的投影），旧 API/字段名不变；
3. 写入统一到 `blocks`，视图提供写穿透（与 v298 同套路）；
4. §25 R7 的收货阻断改为「写一条 block + 校验层拦截」，不再写业务 `if`；
5. 质量模块后续的 NCR / 隔离 / 召回直接复用，不再建表。

### 26.7 质量模块与其他流程的复用

| 场景 | 配置 |
|---|---|
| 供应商质量索赔未闭环 | `scope=delivery, stage=receive, effect=hard` |
| 批次隔离 | `scope=stock, scope_level=lot, stage=ship, effect=hard` |
| 客户信用超限 | `scope=delivery, stage=release, effect=soft` |
| 发票差异待核 | `scope=invoice, stage=pay, effect=hard` |
| 召回 | `scope=stock+delivery, scope_level=lot, stage=ship, effect=hard` |

### 26.8 护栏（防止变成大杂烩）

1. `definition_code` 必须配置化，业务代码不得自造；
2. 一条 block 只表达一个约束（不得同时冻结发运和付款）；
3. 必须有 `source_type` 与 `release_role`，禁止无来源、无释放路径；
4. 维度级 block 必须带 `dimension_key`，禁止全表扫描；
5. 统一索引 `(object_type, object_id, status, stage_mask)`；
6. 释放必须审计；批量释放需二次审批；
7. 单对象 active block 数量设上限并告警。

### 26.9 任务与测试

| 任务 | 内容 |
|---|---|
| T22 | `block_definitions` + `blocks` + `BlockService` 校验入口 |
| T23 | `holds` 降级为视图 + claim 阻断改造 + 统一冻结面板 |

测试：

1. hard block 拦截收货并返回 `BLK_HARD_BLOCKED`；
2. soft block 无 `override_token` 被拒，有 token 放行且留痕；
3. 同一对象多 block 取最严；
4. 数量级冻结只拦部分数量；
5. `holds` 旧接口仍可用（视图穿透）；
6. 释放人无权限被拒。

### 26.10 交叉验证：Oracle Payables / SAP / D365 / NetSuite

| 产品 | 机制 | 对我们的启示 |
|---|---|---|
| Oracle Payables | Hold 六要素：`Hold Name` + `Hold Reason` + **Hold Placement（阶段）** + **Accounting Allowed** + **Manual Release Allowed** + **Hold Removal**；可加在发票头或行；支持多张发票批量释放 | 我们缺 `allow_posting` 与 `manual_release_allowed` 两个属性 |
| SAP | 按阶段各自独立 block 码：delivery block（LIFSK）/ billing block（FAKSP）/ purchasing block / payment block；另有 **blocked stock / quality inspection stock** 属库存状态 | 块与阶段一对一绑定是对的；但要显式区分「库存状态」与「阻断」 |
| Dynamics 365 | **Inventory blocking** 按 item + batch + location 冻结，有 blocking cause + reason；库存状态与 blocking 分离，且**明确不能把库存状态当作销售/调拨/项目单据的阻断**；质检单按抽样计划自动冻结数量 | 确立「库存状态 ≠ 阻断」；部分数量冻结成立 |
| NetSuite | Inventory Status 以「是否可用于承诺/分配」标志位表达可用性；`可用量 = 在库 − 已承诺` | 库存状态是可用性维度，不是控制维度 |

### 26.11 据此补充的四点

**C1｜库存状态与阻断分离（重要）**

- `stock_status`（unrestricted / quality / blocked / returns / in_transit）表达「数量归属与可用性」；
- `blocks` 表达「哪个动作被禁止」；
- D365 明确二者不可互相替代：**改变库存状态不等于阻断单据，释放阻断也不自动恢复库存状态**；
- 两者用策略绑定：质量冻结可配置「同时置 stock_status=quality + 生成 block」，释放时按同一策略反向执行。

**C2｜block 定义补两个独立布尔**

| 属性 | 语义 |
|---|---|
| `allow_posting` | 冻结期间是否允许过账（对应 Oracle Accounting Allowed）；为 false 时 `stage=post` 硬拦 |
| `manual_release_allowed` | 是否允许人工释放；系统自动 block（信用、质量）应设为 false，只能通过消除源头释放 |

**C3｜释放必须可追溯**

- 释放需 `release_reason_code`（可配置必填）+ `release_note`；
- 支持按筛选条件批量释放，但批量必须具备二次确认与数量上限；
- 释放与原始 block 的关系保留，状态为 `released` 而非删除。

**C4｜UI 按阶段分组展示**

同一单据可同时被多条 block 拦截（不同阶段），冻结面板必须按 `stage` 分组显示，并标注「可人工释放 / 仅源头消除」；禁止只显示一条最严重的，否则用户无法判断要解哪个。

### 26.12 补充测试

1. `allow_posting=false` 时过账被拒，但发运不受影响（阶段隔离）；
2. `manual_release_allowed=false` 的信用 block 人工释放被拒，付款后可自动释放；
3. 释放未填原因码（配置必填时）被拒；
4. 质检冻结同时置 `stock_status=quality` 并生成 block，释放后两者同步恢复；
5. 同一单据两条不同阶段 block，UI 分组显示两条。

---

## 27. 跨域统一与条件化粒度：行业对照

### 27.1 行业事实：没有「跨域统一 block 数据模型」

主流产品只在三个层面做局部统一，block 本身仍按域各自维护：

| 统一层面 | 代表产品 | 统一的是什么 |
|---|---|---|
| **域内统一** | Oracle Order Management Holds | Hold 分「Generic（可加在编排任意步骤）」与「Activity-Specific（绑具体任务）」，可加在订单头或行；`Hold Code` 绑定编排应用（`DOO_ORCHESTRATION_APPLICATIONS`）；定义时指定生效步骤与可 apply/release 的职责 |
| **规则引擎统一** | SAP BRFplus | Decision Table / Decision Tree / Ruleset 是通用规则引擎，block 只是其输出之一；各模块的 block 码仍独立 |
| **流程引擎统一** | SAP Workflow、Workday Business Process Framework | 统一的是审批与流程路由，不是 block 数据模型 |
| **分域各自实现** | SAP（LIFSK/FAKSP/payment block）、D365（inventory blocking / credit hold / quarantine）、NetSuite（状态标志位） | 每域一套表与字段 |

**结论**：跨域统一 block 没有先例。我们把 `blocks` 收窄到交付域（§26.13），等价于 Oracle 的「域内统一」——与行业同级别，不是落后。

### 27.2 条件化粒度：行业都用「受限条件 + 事件时求值」

| 产品 | 条件化方式 | 求值时机 |
|---|---|---|
| D365 Quality associations | 按 `item + vendor + site + 日期区间 + 事件` 触发；`Event blocking = End` 表示关联质检单关闭前阻断单据；`Quarantine upon validation failure` 自动建隔离单 | **事件发生时**（收货/检验） |
| Oracle Retail OMS | 在 System Control / Customer / Pay Type 表中配置欺诈与持单判据，系统按条件自动分配 hold reason code | 订单进入时 |
| SAP | 复杂条件放 BRFplus 决策表，不在 block 表里写表达式 | 规则执行时 |

共同点：**条件只负责「是否生成 block」，不负责「每次动作时动态判断」**。block 一旦生成就是静态快照，可审计。

### 27.3 我们的条件化设计：`block_rules`

```
block_rules
  id, tenant_id, name, definition_code   -- 命中后生成哪类 block
  scope_type                              -- 本期仅 delivery
  event                                   -- receipt_created / inspection_failed / discrepancy_registered / ship_requested
  condition_json                          -- 受限条件（见下）
  block_action                            -- create_block / set_stock_status / both
  priority, enabled
```

**受限条件 DSL**（刻意不通用）：

- 单层 `AND` / `OR`，最多 8 个条件项；
- 字段白名单：`doc_type`、`direction`、`from_party_type`、`to_party_type`、`item_category`、`org_id`、`carrier_id`、`qty_threshold`、`amount_threshold`；
- 操作符白名单：`eq / ne / gt / ge / lt / le / in`；
- **不支持**跨表 join、子查询、脚本、公式；
- 单个规则条件求值复杂度上界固定，可解释、可模拟。

示例（D365 风格）：

```json
{"all": [
  {"field": "doc_type", "op": "eq", "value": "purchase_delivery"},
  {"field": "item_category", "op": "in", "value": ["ELECTRONIC"]},
  {"field": "qty_threshold", "op": "ge", "value": 100}
]}
```

### 27.4 求值时机与快照

| 时机 | 做法 |
|---|---|
| 事件发生（收货创建、检验失败、差异登记） | 跑 `block_rules` → 命中则**生成 `blocks` 实例**，写入 `rule_id` 与 `matched_context` |
| 动作执行（发运、过账、收货） | **只查 `blocks` 实例**，不跑规则 |

好处：动作路径性能恒定；审计可回答「谁、何时、因哪条规则被冻结」；规则改动不影响已生成的 block（不追溯）。

### 27.5 能力边界（防止变成第二个规则引擎）

1. 规则只处理「生成 block / 改库存状态」，不处理审批流、通知、任务；
2. 单条规则命中即停止同 `definition_code` 的后续低优先级规则（可配置 `stop_on_match`）；
3. 规则改版需留版本号，历史 block 记录命中的规则版本；
4. 规则数量与条件数设上限并监控；
5. 提供「模拟」接口：输入上下文返回将命中的规则，不生成 block。

### 27.6 任务与测试

| 任务 | 内容 |
|---|---|
| T25 | `block_rules` + 受限 DSL 求值器 + 模拟接口 |

测试：

1. 命中规则生成 block，且记录 `rule_id` + 规则版本；
2. 未命中不生成；
3. 动作执行不触发规则求值（只查实例）；
4. 修改规则不影响已生成 block；
5. 超过 8 个条件项被拒绝（DSL 边界）；
6. 模拟接口不产生副作用。

---

## 28. 单一事实边界、跨域传播、触发审核与实时规则

### 28.1 单一事实的正确边界：定义跨域，实例分域

单一事实的判据是「同一个事实是否被多处存储」，不是「同一个概念是否只有一张表」。各域的 block 事实本来就不同：

| 域 | block 的事实内容 | 事实源 |
|---|---|---|
| 库存 | 这批货不可用 | 库存状态 + 可用量 |
| 交付 | 这个动作被禁止 | 交付单据的流程控制 |
| 应付 | 这笔账暂不成立 | AP hold 记录（与记账耦合） |

强行一张大表 = **一个表多种语义**，反而违反单一事实（各域约束不同：是否允许部分数量、是否影响记账、谁有权释放）。

因此按三层划分：

| 层 | 是否跨域统一 | 理由 |
|---|---|---|
| **定义层** `block_definitions` | ✅ 统一 | 原因码、阶段、释放权限、会计影响是**同一份配置事实**，复制即漂移 |
| **契约层** `BlockService.assert_not_blocked` + 错误码 + 审计格式 | ✅ 统一 | 调用方需要一致行为，否则每域各写一套判断 |
| **实例层** `blocks` | ⚠️ 同表但按 `scope_type` 强分区，`domain_owner` 必填 | 语义归域，避免一个实例被多域同时解释 |

结论：定义与契约现在就跨域设计（本期只实现 `delivery` 实例），比事后复制定义更省。

### 28.2 跨域传播：一个来源生成多条域内实例

真实需求是「一次质量问题同时拦收货、冻库存、暂付款」，而不是一张大表。用传播声明表达：

```
block_propagation
  rule_id / source_block_id
  targets: [{scope_type, stage, effect}]   -- 如 delivery/receive/hard、stock/ship/hard
```

- 每条目标各自生成独立实例，**独立释放**（库存解冻不代表允许付款）；
- 源实例关闭时不自动释放目标（需策略 `cascade_release: none | on_clear`）；
- 传播失败（某域不可用）不得阻塞主流程，记录待补偿。

### 28.3 触发审核：block 与审批解耦

`block_rules.block_action` 扩展为四值：

| 取值 | 效果 |
|---|---|
| `create_block` | 直接生成 block（保留原语义） |
| `set_stock_status` | 只改库存状态 |
| `create_review` | 生成审核任务，同时生成 `effect=soft` 的 block（审核期间可覆盖） |
| `both` | 以上组合 |

三条边界：

1. **block 不承载审批流**：审批走既有 `tasks` / `workflow_runs`，block 只记录「审核中禁止动作」；
2. **审批结果与 block 释放是两个事实**：用 `resolution_ref` 关联，是否自动释放由 `release_requires_approval` / `auto_release_on_approve` 配置，不默认联动；
3. 释放审批复用现有审批能力，不新建审批引擎。

### 28.4 实时查询规则模型是否合理

三种模式对比：

| 模式 | 优点 | 缺点 |
|---|---|---|
| **快照**（事件时求值生成实例，动作时只查实例） | 性能恒定、可审计、可重现 | 数据后变不生效，需巡检补偿 |
| **实时**（每次动作跑规则） | 规则即改即生效、不漏判 | 性能、不可重现、审批 override 冲突、跨域实时查询耦合 |
| **混合**（推荐） | 兼顾 | 需明确哪些条件走哪条 |

行业事实：D365、Oracle 都是「事件时生成实例」，SAP BRFplus 实时求值但主要用于流程分支，合规阻断仍落单据字段。

**建议默认混合模式**：

| 条件依赖 | 模式 |
|---|---|
| 单据自身字段（创建时已定） | 快照 |
| 随时间/外部数据变化（信用余额、供应商评级、库存水位） | 实时 或 定时重算 |
| 合规/财务冻结（需追溯） | 快照 + 审计 |
| 低风险提示（warn） | 实时即可 |

实现上：`evaluation_mode: snapshot | live | hybrid`，默认 `hybrid`；`live` 命中必须记录规则版本 + 命中时间 + 上下文摘要，且释放需 `override_token`。

### 28.5 求值上下文必须唯一

无论哪种模式，条件求值只能读 `build_block_context()` 产出的统一上下文，禁止各调用方自带参数——否则同一动作不同入口结果不一致。上下文只允许白名单字段（§27.3），并记录上下文哈希用于复现。

### 28.6 任务与测试

| 任务 | 内容 |
|---|---|
| T26 | `block_propagation` + 多域实例传播与独立释放 |
| T27 | `block_action=create_review` + `resolution_ref` + live/hybrid 模式 + 上下文构建器 |

测试：

1. 一条质量问题传播出交付/库存两条实例，分别释放互不影响；
2. `cascade_release=none` 时源关闭不释放目标；
3. `create_review` 生成 soft block + 审核任务，审批通过后按配置决定是否释放；
4. `live` 模式命中记录规则版本与上下文哈希；
5. 上下文越权字段被拒绝；
6. 定义表仅一份，两个域引用同一 `definition_code`。

### 28.7 为什么不用 `task` 承载 block

`tasks` 是统一任务实例（11 态唯一状态列、executor 为维度、对业务对象仅弱引用），本质是「谁在何时做什么」；block 是「什么动作被禁止」。六点不可合并：

| 维度 | task | block |
|---|---|---|
| 核心事实 | 执行责任（executor / 指派 / 优先级 / 工时） | 动作约束（stage / scope / effect） |
| 状态语义 | 11 态，其中 `blocked` 表示**任务自身被依赖阻塞** | `active / released / expired / superseded`，单调 |
| 生命周期 | 可认领、转派、重跑、skip、dead | 只有生成与释放，不可"完成" |
| 基数 | 一个审核动作一个任务 | 一个冻结可派生多个审核任务；一个任务可解多条冻结 |
| 校验成本 | 走状态机、带 11 态语义 | 一次索引查询 |
| 部分冻结 | 无 `blocked_qty` 语义 | 支持数量级冻结 |

关键风险：若用 task 承载，**「释放」会退化成「标记完成」**，绕过 `release_role` 与释放原因审计；且 `tasks.status=blocked` 与业务冻结同名不同义，报表必然串味。

正确关系（§28.3 已定）：

```
block_rules 命中
  ├─ create_block      → blocks 实例（事实）
  └─ create_review     → tasks 实例（执行） + effect=soft 的 block
task 完成 → 回写 resolution_ref → 按策略决定是否释放 block
```

**唯一例外**：纯提示类（`effect=warn` 且不做动作拦截）可以不建 block，只建 task；一旦需要拦截动作（hard/soft），必须落 `blocks`。

---

## 29. 总体实施方案（汇总）

### 29.1 六层架构

| 层 | 组成 | 单一事实 | 本期 |
|---|---|---|---|
| 1 存储 | `deliveries` / `delivery_lines` + 旧视图 + 写锚 | 只写这两张表 | ✅ |
| 2 生命周期 | `derive_status` / `assert_transition` / `confirm_dispatched` / `confirm_received` | 唯一状态派生实现 | ✅ |
| 3 规则配置 | `type_definition`（里程碑/开关/容差/`transit_mode`/`backorder_policy`） | 配置一处维护 | ✅ |
| 4 控制 | `block_definitions` / `blocks` / `block_rules` / `block_propagation` | 定义跨域、实例分域 | ✅ 交付域 |
| 5 差异与结算 | `delivery_dispositions` / `claims` / `claim_phases` / 反向交付单 | 货 / 物流 / 钱三解耦 | ✅ |
| 6 事件与集成 | `event_outbox` + CloudEvents 契约 + 编号/适配器 | 事务性 outbox | ✅ |

层间硬约束：2–6 层只依赖 1 层的表；`meta/core/delivery/*` 不得 import `meta/services/*`（回调注入）。

### 29.2 范围分级（MoSCoW）

| 级别 | 内容 | 任务 |
|---|---|---|
| **MUST（主线）** | DDL 补列、状态枚举与派生、统一发运/收货入口、服务沉淀、兼容视图 | T1–T8 |
| **SHOULD** | 配置表单、台账与时间线、旧页面适配、在途 UI、差异处置（含子表与方向单） | T9–T14 系列 |
| **COULD** | 异常逆向（部分冲销/幂等/责任方/可退量/取消矩阵）、索赔、block 控制面 | T15–T27 |
| **WON'T（本期）** | `holds` 迁移、六域 block、维度级冻结、通用规则引擎、会计凭证 | — |

COULD 组均可独立上线，不阻塞 MAIN 验收。

### 29.3 数据变更总清单

**新增表（9）**

| 表 | 用途 | 节 |
|---|---|---|
| `delivery_dispositions` | 行级差异处置（多行拆分） | §22 |
| `claims` | 索赔单据（四类来源统一） | §24 |
| `claim_phases` | 8D 四阶段 | §25 |
| `blocks` | 冻结实例（`scope_type` 分区） | §26 |
| `block_definitions` | 冻结定义（跨域配置） | §26 |
| `block_rules` | 受限条件 DSL | §27 |
| `block_propagation` | 跨域传播声明 | §28 |
| `event_outbox` | 事务性事件 | §22 |
| `delivery_idempotency` | 动作幂等键 | §23 |

**`deliveries` 新增列**：`released_at` / `closed_at` / `cancelled_at` / `doc_version` / `dispatch_source` / `shipped_by` / `transit_mode` / `transit_location_id` / `transit_org_id` / `reopen_of_id` / `reversal_of_id`

**`delivery_lines` 新增列**：`shipped_qty` / `arrived_qty` / `rejected_qty` / `variance_reason`（处置明细只在 `delivery_dispositions`，行上不冗余，见 §30.2 S2）

**唯一索引**：`(delivery_id, action, doc_version)`（幂等）、`(tenant_id, from_party_id, asn_no)`（ASN）、`(line_id, reason_code, action)`（处置）

**派生量（不存储）**：`open_qty`、在途量、可退量、头状态

### 29.4 分批路线与出口标准

| 批 | 任务 | 出口标准 |
|---|---|---|
| **A 基座** | T1 DDL、T2 元数据、T3 lifecycle | 迁移幂等；快照 0 drift；**存量测试全绿，行为零变更** |
| **B 统一入口** | T4–T8 | 三方向入口测试通过；旧视图行数/状态分布与迁移前一致；并发与幂等测试通过 |
| **C UI** | T9–T13 | §16.8 六条验收；接口返回适用里程碑；页面无硬编码状态 |
| **D 差异逆向** | T14 系列、T15–T21 | §21.9 / §22.10 / §23.9 测试集全绿；事件可重放 |
| **E 控制面** | T22–T27 | block 校验、规则模拟、传播独立释放、live 模式审计 |

A 批是唯一高风险点（动 DDL），B 批是唯一会改行为的批次。C–E 均可回退。

### 29.5 决策台账（本轮全部结论）

| # | 决策 | 结论 | 依据 |
|---|---|---|---|
| D1 | 状态如何统一 | 里程碑派生，非并集 | §12、§29.1 |
| D2 | 三个 Service 是否合并 | 不合并，只抽内核 | §13 |
| D3 | 在途默认 | `memo`；internal 用 `inventory` | §19 |
| D4 | 粒度 | 策略/证据在头，实物/数量在行，状态双级行优先 | §20 |
| D5 | 差异是否进状态机 | 不进 | §21 |
| D6 | 索赔是否绑定退货 | 不绑定，三解耦 | §22、§24 |
| D7 | 在途事件是否带科目 | 不带，只带 `transit_segment` | §22.11 |
| D8 | block 是否跨域 | 定义跨域、实例分域 | §28.1 |
| D9 | task 能否承载 block | 不能 | §28.7 |
| D10 | 规则求值模式 | 快照为主，`hybrid` 默认 | §28.4 |
| D11 | 条件化粒度 | 受限 DSL，≤8 项、白名单字段 | §27.3 |
| D12 | 本期 block 范围 | 仅交付域，六域与 `holds` 迁移推迟 | §26.13 |

### 29.6 验收矩阵

| 维度 | 判据 |
|---|---|
| Schema | `sync_schema --check` 0 drift；新旧视图行数/合计/状态分布一致 |
| 行为 | 存量测试全绿；旧 API 签名与返回键不变 |
| 状态 | 派生值 = 服务写入值（灰度期零分歧） |
| 数据 | `deliveries` 之外无写入（全仓 grep 旧表写 SQL 为 0，`reversal_primitives` 除外且走视图） |
| 并发 | 同单并发确认只成功一次；重复提交幂等命中 |
| 控制 | hard/soft 按 `effect` 生效；释放留痕；`live` 命中可复现 |
| 事件 | 至少一次 + 去重；顺序按 `doc_version`；失败进死信不阻塞主流程 |

### 29.7 风险与回滚

| 风险 | 缓解 | 回滚 |
|---|---|---|
| DDL 迁移损坏存量 | A 批单事务 + 迁移前后行数断言 + `--verify` | 迁移文件提供 down；DB 快照 |
| 视图写穿透静默失败 | `lastrowid=0` 回查业务键；状态回查 | 切回写锚直写 |
| 并发状态错乱 | `doc_version` 乐观锁 | 无 |
| 多会话冲突 | 只改本 spec 涉及文件；`holds`/inventory 不碰 | 分支隔离 |
| 条件 DSL 膨胀 | 硬上限 + 模拟接口 + lint | 关闭 `block_rules` 仅用手工 block |
| COULD 批拖慢主线 | A/B 批先合入，C–E 独立 PR | 按批回退 |

### 29.8 起步建议

先做 **T1（补列）+ T2（状态枚举与配置）**：纯 DDL 与元数据，零行为变更，可立即验证 schema 一致性与迁移可回滚；确认无误后再进 T3 派生实现。

---

## 30. 单一事实与元数据驱动复审

### 30.1 事实源归属表（唯一权威）

| 事实 | 唯一权威 | 派生 / 缓存 | 明令禁止 |
|---|---|---|---|
| 交付物理数据 | `deliveries` / `delivery_lines` | 旧三套视图 | 任何旧表写入 |
| 单据状态 | **里程碑时间戳** | `status` 列（缓存，可重算） | 手写 status、绕过 derive |
| 行进度 | 行数量列 | 头状态聚合 | 头单独存数量 |
| 在途（`memo`） | 行 `shipped_qty - arrived_qty` | 列表展示 | 新增在途余量列 |
| 在途（`inventory`） | `inventory_balance`（transit 段） | 派生量仅展示 | 与台账各算一套 |
| 类型配置 | `type_definitions`（6 列 + 容差等） | `document_types` 视图 | 在 delivery/旧对象写默认值 |
| 状态与迁移定义 | delivery 元数据 `transitions` | — | 三份枚举、Python 常量 |
| 旧↔新字段映射 | **写锚定义一份** | 视图 DDL 生成 | 视图与锚各写一遍 |
| 动作能力 | 元数据 `actions` + lifecycle | 接口返回 | 前端硬编码状态/按钮 |
| 冻结 | `blocks` 实例 | 看板聚合 | 用 `tasks.status=blocked` 当冻结 |
| 规则 | `block_rules` + 命中记录 | 模拟接口 | 代码里写 `if` 规则 |
| 事件 | `event_outbox` | 消费方投影 | 事件里放派生状态当事实 |
| 错误码 / 文案 | 错误码注册表 + i18n key | 前端渲染 | 前端硬编码中文 |

**判据**：任一新列/新表落地前，先回答「它是不是某条已有事实的第二份」。

### 30.2 发现的 7 处双源

| ID | 严重度 | 问题 | 证据 | 修正 |
|---|---|---|---|---|
| S1 | P0 | `status` 既存又派生，未定义谁是权威 | §12 派生 + 存储列并存 | 明确「时间戳=事实，status=缓存」；写路径只经 derive；提供 `delivery:recalc-status` 重算命令；灰度由「双写对比」改为「定期校验一致」 |
| S2 | P0 | 行上 `disposition` 汇总与子表明细双写 | 曾列入 §29.3 | **删除该列**，只保留 `delivery_dispositions`，需要汇总用视图 |
| S3 | P0 | 物理列 `type_definitions.milestone_flow` 等 6 列未在 `type_definition.yaml` 声明，`generated_schema.sql` 里也没有 | [v296#L199](file:///d:/filework/excel-to-diagram/meta/migrations/v296__delivery_unified_model.py#L199) 建列；[type_definition.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/type_definition.yaml) 无声明；`--check` 只比 YAML↔snapshot，**不比对 DB，存在盲区** | 6 列回写 YAML；新增 DB↔YAML 双向校验（§30.4 L1） |
| S4 | P1 | 旧视图 DDL 与写锚映射各写一遍 | v298 SQL + `shipment.yaml` 的 `view_definition` + `shipment_delivery.yaml` 映射 | 映射只留写锚一份，视图 DDL 由生成器产出（§30.4 L3） |
| S5 | P1 | 状态枚举三份（receipt 4 值 / shipment 8 值 / delivery 全集） | 三个 YAML 各自 `enum_values` | 全集在 delivery 定义，旧对象 `enum_ref` 引用 |
| S6 | P2 | 幂等双保险：唯一索引 + `delivery_idempotency` 表 | §29.3 | 唯一索引为权威，表仅审计留痕 |
| S7 | P2 | `inventory` 在途与派生在途量口径两处 | §19 + §20 | 台账为事实源，派生仅展示，同一规则产出 |

### 30.3 元数据驱动 6 项缺口

| ID | 缺口 | 修正 |
|---|---|---|
| M1 | 状态与迁移硬编码为 Python 常量与 `if` | 迁移表进 delivery 元数据 `transitions`，代码只做通用求值 |
| M2 | `derive_status` 的里程碑顺序/判定字段硬编码 | 元数据 `milestones[]`（`code` + `fact_field` + `order`），算法通用化 |
| M3 | `block_rules` 字段白名单硬编码 | 从元数据字段注册表派生白名单 |
| M4 | 新增 9 表未做租户/平台分类 | 同步 `tenancy.py` 与分类测试（deliveries 前车之鉴） |
| M5 | UI 的 `applicable_milestones / available_actions` 可能被二次维护 | 接口直接从元数据 + lifecycle 生成，禁止第二份动作表 |
| M6 | 错误码与提示存在前后端各写 | 错误码注册表 + i18n key，前端只渲染 |

### 30.4 生成链与强制 lint

生成链唯一方向：**YAML → `generated_schema.sql` → 迁移**。迁移只允许做数据回填与触发器，禁止手写列定义；确需手写时必须在同 PR 回写 YAML。

| Lint | 规则 | 接入 |
|---|---|---|
| L1 | 每个物理列必须在 YAML 声明（DB ↔ YAML 双向） | `sync_schema --check --against db` |
| L2 | 每个状态值必须在 `enum_types` 注册 | 元数据测试 |
| L3 | 每个旧视图列必须在写锚映射中有对应项，且视图 DDL 由映射生成 | 生成器测试 |
| L4 | 每个新增表必须在 `tenancy.py` 分类 | 既有 `test_tenant_classification` |
| L5 | 元数据里声明的默认值不得在代码重复 | 静态检查（grep 默认常量） |
| L6 | 每个 block 规则字段必须在字段白名单 | 规则装载时校验 |

### 30.5 任务

| 任务 | 内容 |
|---|---|
| T28 | 状态机与里程碑元数据化（`milestones` + `transitions`），代码改通用求值 |
| T29 | `sync_schema` 增加 DB↔YAML 双向校验（补 L1 盲区） |
| T30 | 写锚映射单源 + 视图 DDL 生成（消 S4） |
| T31 | 新表租户分类 + 枚举注册 + 错误码注册表 |

### 30.6 结论

方向成立：存储、状态、配置、控制、事件五类事实都有唯一归属；但**当前设计仍有 3 个 P0 双源**（S1 状态、S2 disposition、S3 YAML 缺列），必须在 T1 之前修掉，否则后续每加一个功能都会在双源上叠加。

---

## 31. 平台能力归属（BO 平台级 vs 交付域）

### 31.1 项目已有一套 BO 能力模型

`meta/tools/gen_capability_matrix.py` 定义并生成 6 项能力矩阵（产物 `meta/generated/bo_capability_matrix.yaml`）：

| 能力 | YAML 声明段 |
|---|---|
| `audit` | `audit.enabled` |
| `numbering` | `numbering` |
| `state_machine` | `requires_state_machine` / `states` |
| `posting` | `doc_effect` |
| `soft_delete` | `deletion_policy.soft_delete` |
| `revision` | `revision_policy` |

配套已有实现：`meta/core/task_state_machine.py`（`TASK_ACTIONS` / `require_transition` / `TransitionContext`）、`meta/core/bo_action_executor.py`（动作 + 守卫 + 迁移）、`meta/tools/lint_metamodel.py`（能力声明的分层约束）。

**结论：§12–§29 设计的大部分机制属于该模型内已有能力，不能另起一套。**

### 31.2 能力归属矩阵

| 本 spec 机制 | 平台已有 | 本期动作 | 落点 |
|---|---|---|---|
| 状态与迁移（§12） | `state_machine` + `task_state_machine` + `bo_action_executor` | **复用 + 扩展派生规则** | `meta/core` 通用，交付只声明 `states` |
| 里程碑派生 | 无（状态机只校验迁移） | **扩展能力**：`milestones[]` 作为 state_machine 的可选输入 | `meta/core` |
| 编号（§13 P3） | `numbering` + `DocumentNumberService` | 复用（shipment 自增编号属偏离，回归） | `meta/core` |
| 过账（§13 P1） | `posting` = `doc_effect` | 复用声明，代码只做 handler 注册 | 交付域 handler |
| 冲销（§22） | `revision_policy` + `reversal_orchestrator` | 复用 | 平台 |
| 审计（§12） | `audit`（缺省 true） | 复用 | 平台 |
| 取消/软删（§23） | `soft_delete` | 复用声明 | 平台 |
| 动作与权限（§16） | `bo_action_executor` + `bo_action_registrations` | 复用注册表 | 平台 |
| 审核（§28.3） | `tasks`（`waiting_approval`）+ `workflow_runs` | 复用 | 平台 |
| 规则条件（§27） | `config_rules` / `config_rule_terms` + `config_rule_guard_service` | **复用，不新建 `block_rules`** | 平台 |
| 冻结/阻断（§26） | `holds`（雏形） | **新增平台能力 `blocking`** | `meta/core` |
| 幂等/乐观锁（§23） | 无 | **新增平台能力 `concurrency`** | `meta/core` |
| 事件 outbox（§22） | 无统一 outbox | **新增平台能力 `event_outbox`** | `meta/core` |
| 错误码（§16） | 无注册表 | 新增能力 `error_catalog`（可复用 `enum_types`） | 平台 |

### 31.3 三项必须修正

1. **不新造状态机**：`lifecycle.py` 改为对 `task_state_machine` 的薄封装或抽出共用内核；`STATUS_*` 常量与 `if status ==` 全部由 `states` + `transitions` 声明取代（原 T28 改写）。
2. **不新建 `block_rules`**：条件规则复用 `config_rules`（增加 `rule_kind=blocking`），DSL 白名单由字段注册表约束；`block_definitions` 保留（它是冻结定义，不是规则）。
3. **能力必须有声明**：`delivery.yaml` 显式声明 `requires_state_machine` / `numbering` / `doc_effect` / `audit` / `revision_policy` / `deletion_policy`，并进入能力矩阵；禁止只写代码不声明。

### 31.4 仅新增 3 项平台能力

| 能力 | 建议位置 | 说明 |
|---|---|---|
| `blocking` | `meta/core/blocking/` | 定义 + 实例 + 校验入口 + 传播；`holds` 后续降级为视图（不在本期） |
| `concurrency` | `meta/core/concurrency.py` | `doc_version` 乐观锁 + 动作幂等键（唯一索引为准） |
| `event_outbox` | `meta/core/event_outbox.py` | 事务性 outbox + CloudEvents 发布器 |

三者都以「新能力」方式加入，**不改现有 6 项能力的语义**，避免影响其他 BO。

### 31.5 任务调整

| 原任务 | 调整后 |
|---|---|
| T28 状态机与里程碑元数据化 | 改为「接入 `state_machine` 能力 + 里程碑扩展点」，不新建引擎 |
| T25 `block_rules` | 改为「`config_rules` 增加 `rule_kind=blocking`」 |
| T32（新增） | 6 项能力声明补齐 + 能力矩阵纳入 delivery + lint 校验 |
| T33（新增） | 新增 `blocking` / `concurrency` / `event_outbox` 三项平台能力骨架与注册 |

### 31.6 结论

约七成设计确实是 BO 平台级能力，但项目已有对应实现与能力矩阵；正确做法是**复用 + 扩展点 + 能力声明**，只新增 3 项平台能力，交付域只保留编排与语义配置。这样其他 BO（销售订单、调拨单、工单、发票）后续可直接复用，不会出现第二套状态机、第二套规则、第二套事件。

---

## 32. BO 服务与 UI 适配复审

### 32.1 平台已有的适配能力（无需自建）

| 能力 | 实现 | 对交付的意义 |
|---|---|---|
| 写锚转发 | [bo_api.py#L184](file:///d:/filework/excel-to-diagram/meta/api/bo_api.py#L184) `resolve_write_anchor`；[action_executor.py#L1069-L1110](file:///d:/filework/excel-to-diagram/meta/core/action_executor.py#L1069-L1110) 视图面写转发（校验/规则/审计/写库全按锚） | 旧对象 CRUD 自动落到锚，无需另写 |
| API 档位 | `generic_api_mode` + `skip_generic_api`（`bo_api` / `manage_api` / `meta_api` 统一拒绝机制对象） | 新表可精确控制暴露面 |
| 动作注册 | `bo_action_registrations` + `bo_action_executor` | 旧动作保留、新动作登记 |
| Schema / Meta API | `meta_api.py#L110` 仅暴露 persistent 且非 skip 对象 | 新对象自动出现在元数据页 |
| 导入导出 | `import_export.auto_crud` + 行级 sensitivity | 需逐对象声明 |
| 菜单 | `ui_view_config.skip_auto_menu` + `menu_permissions` | 台账需显式挂菜单 |

### 32.2 P0：写锚存在两条写入路径（S8）

| 路径 | 触发方式 | 结果差异 |
|---|---|---|
| **面 → 锚（平台）** | 通用 BO API / 动作执行器 | 有锚侧校验、规则、审计 |
| **面 → 触发器（DB）** | 领域 Service 直接 SQL 写视图 | 无平台审计、`lastrowid=0`、错误信息来自触发器 |

同一张 `deliveries` 由两条路径写入，行为不一致——这是我们此前必须做 `lastrowid` 回查的根因。

**修正**：领域 Service 也通过 `resolve_write_anchor` 解析写表（写锚存在的就写锚），INSTEAD OF 触发器只保留为「外部直连 SQL（报表/工具）」的兜底，并在迁移注释中标注为技术债；新增测试断言两条路径写入结果一致（字段、审计、返回 id）。

### 32.3 面 → 锚字段映射（P1）

API 面字段（`shipments.qty`）与锚字段（`shipment_delivery_line.planned_qty`）并不同名，平台转发后若用锚字段集校验，会出现 required/类型误判。要求：

1. 写锚定义必须覆盖面的全部可写字段（已在 M2/M3 完成）；
2. 转发时按锚字段映射转换，错误信息回写**面字段名**；
3. `required` 校验在锚侧执行，避免视图上判空失效。

### 32.4 审计口径变化（P1）

写锚转发后审计的 `object_type` 记录为锚对象（`action_executor` 注释明确「审计按锚」），旧报表按 `shipments` 过滤会查不到。

修正：审计同时记录 `object_type=锚` 与 `surface_object_type=面`（或用 `source_object` 字段），旧报表改为按 `surface_object_type` 过滤；迁移期提供映射视图。

### 32.5 新对象的 API 档位与声明清单（必填）

| 对象 | generic_api_mode | 菜单 | 导入导出 | 说明 |
|---|---|---|---|---|
| `delivery_ledger` | read_only | 显式挂 | export only | 只读台账 |
| `delivery_dispositions` | normal | 子表 | 关闭 | 经头/行进入 |
| `claims` / `claim_phases` | normal | 显式挂 | 关闭 | — |
| `block_definitions` / `blocks` / `block_propagation` | 平台机制 → `skip_generic_api` | 独立冻结面板 | 关闭 | 走专用 API |
| `event_outbox` / `delivery_idempotency` | `skip_generic_api` | 无 | 关闭 | 纯机制表 |

未声明者一律按默认暴露，属安全隐患，需 lint 拦截。

### 32.6 虚拟字段必须有 filter / sort transform

`open_qty`、在途量、可退量若只做展示，列表页无法过滤排序。项目元数据已支持 `filter_transform` / `sort_transform`（见 `models_annotations.py`），必须声明：

| 虚拟字段 | 转换目标 |
|---|---|
| `open_qty` | `planned_qty - COALESCE(arrived_qty,0)` |
| `in_transit_qty` | `shipped_qty - arrived_qty` |
| `returnable_qty` | `shipped_qty - returned_qty - in_return_qty` |

### 32.7 UI 适配清单

| 面 | 适配内容 | 风险 |
|---|---|---|
| 旧三页面（发货/收货/调拨） | 数据源指向视图，状态字符串不变，按钮可见性走 `available_actions` | 布局不改 |
| 统一台账 | 挂菜单、时间线（三态含"不适用"）、在途列、差异标记 | 无入口 = 白做 |
| 配置页 | `type_definitions` 新增「交付配置」分组（6 列 + 容差 + 在途 + backorder） | `document_types` 保持只读 |
| 冻结面板 | 按阶段分组、显示来源与释放权限、批量释放需二次确认 | 只显示最严重一条会误导 |
| 动作按钮 | 由 `available_actions` 渲染，禁止前端硬编码状态 | 配置改了 UI 不跟 |
| 错误提示 | `DLV_*` 错误码 + i18n key，字段名用面字段 | 硬编码中文 |
| 扫码收货 | **WON'T（本期）** | 明确排除，避免范围蔓延 |

### 32.8 任务与验收

| 任务 | 内容 |
|---|---|
| T34 | Service 统一走写锚 + 双路径一致性测试 + 触发器标注技术债 |
| T35 | 面→锚字段映射与错误回写、审计 `surface_object_type` |
| T36 | 新对象 API 档位/菜单/导入导出声明 + lint 拦截未声明 |

验收：同一单分别经 BO API 与领域 Service 写入，`deliveries` 字段、审计记录、返回 id 完全一致。

---

## 33. 实现任务细化（v2.4，可执行）

### 33.0 前置发现：退货交货被误分类（T0，最高优先）

已合入的退货能力（`v222` 退货交货方案 A + `v273` 供应商退货贷项）用 **`type_definitions.document_category='return'`** 标记退货，而 `v298` 的 `shipments` 视图/触发器**硬编码** `doc_type='sales_delivery'`、`direction='outbound'`、`title_transfer_point='departure'`：

- 退货交货单在台账里会被当成正向销售发货
- 库存方向靠 `RETURN_IN` 事务类型兜住，但统一交付的 `doc_type/direction` 语义已错
- 必须在 T1 之前修，否则后续里程碑派生全部建立在错误方向上

### 33.1 任务清单（按执行顺序）

| # | 任务 | 主要文件 | 验收 |
|---|---|---|---|
| **T0** | 退货分类修复：新增 `v300` 重建 `shipments` / `shipment_lines` 视图与触发器，`doc_type` 按 `document_category` 派生（`return → sales_return`，direction=`inbound`，title_transfer_point=`arrival`）；回填存量退货行；同步 `shipment.yaml` 的 `view_definition` | `meta/migrations/v300__*.py`、`meta/schemas/shipment.yaml` | 退货单在视图中文档类型正确；正向单单据类型不变；`test_shipment_return_doc_flow` 全绿 |
| **T1** | 里程碑列补齐：`deliveries` 加 `released_at/closed_at/cancelled_at/doc_version/dispatch_source/shipped_by/transit_mode/transit_location_id/transit_org_id/reopen_of_id`；`delivery_lines` 加 `shipped_qty/arrived_qty/rejected_qty/variance_reason` | 新迁移 + `delivery.yaml` / `delivery_line.yaml` | `sync_schema --check` 0 drift；存量测试全绿 |
| **T2** | 元数据声明：`status` 统一枚举（`draft/released/staged/dispatched/arrived/received/closed/cancelled/reversed`）+ `milestones[]` + `transitions` + 6 项能力声明；`type_definition.yaml` 回写 `milestone_flow` 等 6 列（消 S3） | `delivery.yaml`、`type_definition.yaml` | 元数据测试 + 能力矩阵生成通过；DB↔YAML 双向一致 |
| **T3** | 生命周期接入：`derive_status` / `assert_transition` 复用 `task_state_machine`，不新建引擎；三服务改调用 | `meta/core/delivery/lifecycle.py` | 派生值 = 旧服务写入值；迁移非法返回 `DLV_INVALID_TRANSITION` |
| **T4** | 写锚统一（S8）：`shipment/receipt/transfer_shipment` 服务经 `resolve_write_anchor` 写锚，触发器降级为兜底 | 三个 service | BO API 与 Service 写入结果一致（字段/审计/返回 id） |
| **T5** | 面→锚映射与审计：错误字段回写面字段名；审计补 `surface_object_type` | `bo_api` 适配层、审计写入 | 旧报表按面对象可查到记录 |
| **T6** | 新对象 API 档位：`blocks`/`event_outbox`/`delivery_idempotency` = `skip_generic_api`；台账 `read_only`；菜单与导入导出逐项声明 + lint | 各 YAML | lint 拦截未声明对象 |
| **T7** | 虚拟字段：`open_qty`/`in_transit_qty`/`returnable_qty` 声明 `filter_transform` + `sort_transform` | `delivery.yaml` / 行对象 | 列表页可过滤排序 |
| **T8** | 回归与取证：`test.py --single` 跑 shipment/receipt/transfer/schema/tenant 相关集 | — | 全绿 + 快照 0 drift + 视图分布一致 |

### 33.2 执行约束

- 迁移只新增（不改 `v297/v298`），单事务 + 前后行数断言 + `--verify`
- 不触碰其他会话文件（当前工作区 `meta/services/chain_owner_resolver.py` 有未提交改动）
- 每完成一批跑对应 `python d:\filework\test.py --single <path>`，禁止直接 pytest
- 提交带 `[pm-authorized]` 前缀，只 add 本任务涉及文件

> §33 的 T0–T8 只覆盖「底座接线」。T13–T21 的业务语义细化见 §34，两者编号不重叠、不互相替代。

---

## 34. T13–T21 实施细化（v2.5，2026-11-19）

> 本章把 §19（在途）、§21–§22（签收差异/处置）、§23（异常与逆向）、§24（索赔）从「设计意图」落到「可执行任务」。
> 每条给出：迁移编号、DDL、服务与 API、状态与校验、错误码、事件名、权限点、测试文件、验收断言。
> **口径优先级**：本章 > §33 > §22/§23/§24 正文；与代码冲突时以本章 §34.0 的裁定为准。

### 34.0 先消 6 处内部冲突（实现前必须定稿）

| # | 冲突 | 事实 | 裁定（本章执行口径） |
|---|---|---|---|
| C1 | 状态枚举 | §33 T2 写 `draft/released/staged/dispatched/arrived/received/...`，但 [delivery.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/delivery.yaml#L41-L66) 注释明确「`staged` 不是状态」，枚举只有 `draft/released/shipped/arrived/posted/closed/reversed/cancelled` | **以 delivery.yaml 为准**。`staged/dispatched/received` 只是口语别名，分别落到 `staged_at` 时间戳、`shipped`、`arrived`；§33 T2 的表述作废 |
| C2 | `transit_mode` 默认值 | [delivery.yaml#L585-L593](file:///d:/filework/excel-to-diagram/meta/schemas/delivery.yaml#L585-L593) 列默认 `none`；§19.2 规定方向默认 `memo`（internal 为 `inventory`） | **列默认保持 `none`**（存量兼容、不重建表）；**类型配置按方向给默认值**，建单时写入头字段；lint 要求「头字段非空且 ∈ 配置允许集」 |
| C3 | 事件名 | `EVENT_NAME_PATTERN`（[event_names.py#L19](file:///d:/filework/excel-to-diagram/meta/core/event_names.py#L19)）只允许 **一个点**，`delivery.claim.created.v1` 会被 `validate_event_name` 直接拒绝 | **全部改两段式**：`delivery.<snake_case>`；版本号不进事件名，放载荷 `schema_version`。完整清单见 §34.11 |
| C4 | 取消矩阵 | [shipment_service.py#L808-L816](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L808-L816) 只允许 `draft/released` 取消；§23.4 要求 `staged` 也可取消（需回库） | **以 §23.4 为准**：`staged` 允许取消并回滚备货预占；`shipped` 及以后只能冲销/退货 |
| C5 | 可退量 | [sales_order_return_actions.py#L446-L461](file:///d:/filework/excel-to-diagram/meta/services/sales_order_return_actions.py#L446-L461) 用 `qty - returned_qty`（订单量口径，未扣在退中、未用已发运量） | **改为** `shipped_qty - returned_qty - in_return_qty`，且全部用交付行口径聚合（§34.6） |
| C6 | 死字段处置 | `doc_version` / `transit_mode` / `transit_location_id` / `transit_org_id` / `reopen_of_id` / `variance_reason` 全仓只有 schema/迁移定义，无业务读写 | **随任务激活，不标 reserved**：`doc_version`→T15，`transit_*`→T13，`reopen_of_id`→T17，`variance_reason`→T14。激活前在 YAML 加 `semantics.status: active` 说明 |

### 34.1 现状取证（T13 起点，避免重复开发）

| 能力 | 现状 | 证据 |
|---|---|---|
| 里程碑派生 / 迁移校验 | 已实现，配置驱动 | [lifecycle.py#L363-L445](file:///d:/filework/excel-to-diagram/meta/core/delivery/lifecycle.py#L363-L445) |
| 配置 lint | 仅 L1–L6（L7 由 category→direction 校验承担），**无 L8–L10** | [lifecycle.py#L220-L272](file:///d:/filework/excel-to-diagram/meta/core/delivery/lifecycle.py#L220-L272) |
| 兼容视图 | `shipments/receipts/transfer_shipments` 已是 `deliveries` 视图 | `v294/v297/v298/v305` |
| 处置子表 | **不存在**（`delivery_dispositions` 零命中） | 全仓 grep |
| Claim | **不存在**（`claims` / `claim_lines` 零命中） | 全仓 grep |
| 交付事件 | **零发布**（`delivery.*` 无 outbox 入队） | 全仓 grep + `event_outbox` 调用点 |
| 在途字段 | 列已建、无读写 | `v303__delivery_milestone_columns` |
| 幂等表 | **不存在**（`delivery_idempotency` 零命中） | 全仓 grep |

结论：T13–T21 **不是补丁，是新增能力**；但全部落在既有 `deliveries` / `delivery_lines` / `event_outbox` / `holds` / `type_definitions` 之上，不新增主对象。

### 34.2 迁移与数据模型总表

> 编号从 **v309** 起（v300–v308 已占用，且存在同号不同名文件，`schema_migrations` 按**完整文件名**记录，故不得复用号段）。

| 编号 | 文件 | 内容 | 必带断言 |
|---|---|---|---|
| v309 | `v309__delivery_transit_config.py` | `type_definitions` 加交付配置列 `transit_mode / transit_location_id / transit_org_id / transit_overdue_days`；交付类型种子统一 `memo`（`internal_transfer` 待配置在途库位后再切 `inventory`，否则 L8 立即拒绝加载）；枚举 `delivery_transit_mode` 登记（`enum_types` 不存在时跳过） | 列存在幂等；交付类型 `transit_mode` 无 NULL；不改业务行；`document_types` 视图由 schema sync 自动带上新列，迁移内不重建 |
| v310 | `v310__delivery_disposition.py` | 新建 `delivery_dispositions`；`type_definitions` 加 `tolerance_qty / tolerance_pct / backorder_policy / claim_window_days`；登记枚举 `disposition_action / reason_code / backorder_policy` | 新表行数 0；配置列默认值回填；`(delivery_line_id, reason_code, action, batch_key)` 唯一索引存在 |
| v311 | `v311__delivery_idempotency.py` | 新建 `delivery_idempotency`；`deliveries.doc_version` 建默认值 0 的回填（`UPDATE ... WHERE doc_version IS NULL`） | 唯一索引 `(delivery_id, action, doc_version)`；`doc_version` 无 NULL |
| v312 | `v312__delivery_line_liability.py` | `delivery_lines` 加 `liability_party`（CHECK 四值）、`source_line_id` 若缺则补；建派生视图 `delivery_line_ledger`（含 `returned_qty / in_return_qty / returnable_qty / in_transit_qty / open_qty`） | 视图列可 `filter/sort`；CHECK 含既有 NULL |
| v313 | `v313__claims.py` | 新建 `claims` / `claim_lines`（含 CAR 字段 `root_cause_code / car_ref`）；`claim_settlements` 不建表，用 `claims.settlement_batch_no` 唯一索引实现批量幂等 | 行数 0；`settled_amount ≤ approved_amount ≤ claimed_amount` 由 CHECK 表达 |
| v314 | `v314__delivery_permissions.py` | 权限点 + 菜单（台账/异常看板/索赔）+ 枚举 `claim_state / settlement_method / liability_party` | 缺权限点则不建菜单（先查 `permissions` 实际值，单段式 `object:action`） |
| v315 | `v315__delivery_transit_txn_types.py` | **[T13b 追加]** 向 `inventory_transaction_types` 登记 `TRANSIT_OUT / TRANSIT_IN`（不新建库存表） | 两类型存在且 `direction / affects_on_hand / status` 正确；表不存在时跳过；编号避开 T14–T21 预占段 |

统一约束：

- 全部 `IF NOT EXISTS` / 先查后用，连跑两次终态一致（幂等）；
- 每个迁移自带 `verify(conn)`，断言「列存在 / 索引存在 / CHECK 含新值 / 业务行数前后一致」；
- 迁移内 **不写业务数据**（除 `doc_version` 回填与枚举 INSERT）；
- 不触碰 `v294/v297/v298/v303/v305/v306/v307`。

### 34.3 T13 在途（拆两批，先配置后库存）

#### T13a 配置、派生量与期校验（无库存副作用）

1. **配置**（`type_definitions`，`scope_bo='delivery' && level='header'`）：

| 列 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `transit_mode` | TEXT | 种子统一 `memo`；`internal` 配好在途库位后再切 `inventory`（实现口径，见 v309） | 与 `deliveries.transit_mode` 同名，前者是配置、后者是单据快照 |
| `transit_location_id` | INTEGER | NULL | `inventory` 必填（虚拟在途库位） |
| `transit_org_id` | INTEGER | NULL | 跨组织在途必填 |
| `transit_overdue_days` | INTEGER | NULL | 超期告警阈值，空=不告警 |

2. **建单填充**：`shipment_service.create_shipment`、`receipt_service.create_receipt` / `create_from_transfer_order`、`transfer_shipment_service.create` 在插入头时写入 `transit_mode` 等三列；显式传参可覆盖，覆盖需 `delivery:configure_transit` 权限。

3. **lint L8–L10**（扩展 [lifecycle.py#L220](file:///d:/filework/excel-to-diagram/meta/core/delivery/lifecycle.py#L220)，签名改为 `lint_config(cfg, direction=None, transit=None)`）：

| 编号 | 规则 | 错误码 |
|---|---|---|
| L8 | `transit_mode=inventory` ⇒ 配置或单据 `transit_location_id` 非空 | `DLV_TRANSIT_CONFIG_INVALID` |
| L9 | `direction=internal` 且 `inventory` ⇒ `transit_org_id` 非空 | `DLV_TRANSIT_CONFIG_INVALID` |
| L10 | `transit_mode=none` ⇒ 单据不得出现 `transit` 库存事务（运行期断言，配置期只登记） | `DLV_TRANSIT_UNEXPECTED` |

4. **派生量**（不落列，全部走 `delivery_line_ledger` / 头级聚合视图）：

```
in_transit_qty = COALESCE(SUM(shipped_qty),0) - COALESCE(SUM(arrived_qty),0)
open_qty       = planned_qty - arrived_qty            -- inbound
open_qty       = planned_qty - shipped_qty            -- outbound / internal
```

5. **超期任务**：`meta/core/delivery/transit.py` 提供 `scan_overdue` / `enqueue_overdue`（按 `transit_overdue_days` 分级：`warning` → `critical`），只发事件、不改状态（保持状态单调）；作业定义（调度频率、重试）随 T18 作业面板一并登记。

6. **事件**：`delivery.transit_overdue`（载荷 `delivery_id / delivery_no / doc_type / direction / transit_mode / transit_segment / shipped_at / overdue_days / level`；幂等键 `(delivery_id, level)`；**不含科目**，遵循 §22.11.3 R3）。

#### T13b `inventory` 段的真实库存事务

| 里程碑 | 动作 | 实现点 |
|---|---|---|
| `shipped` | 出站 / 内部：`TRANSIT_OUT`（发货库位出）+ `TRANSIT_IN`（在途库位入） | 出站 `shipment_service._post_transit_ship`；内部调拨 `transfer_order_service._post_transit_ship`（`transfer_shipment_service.post` 传 `delivery_id` 触发） |
| `arrived` | 出站：`TRANSIT_OUT`（在途 → 外部，清零）；内部：`TRANSIT_OUT`（在途 → 收货库位，随后 `RCV_TO` 入账）；入库：按 §4.9.5 直接入库 | 出站 `shipment_service._post_transit_arrival`；内部 `receipt_service._post_transit_arrival`；**入库无 `shipped` 动作**（收货单 draft→posted 一次动作），按 §4.9.5 第 389 行「未启用 shipped 的类型跳过第一列」直接 `RCV_PO` 入账，不产生 transit 分录 |
| `posted` | **断言 transit 段余额 = 0**，否则 `DLV_TRANSIT_RESIDUAL` | `transit.assert_cleared`（已实现；出站无 posted 里程碑、内部到货即清零，暂未挂载调用点） |
| `reversed` / `cancelled` | 按事件键反向冲销在途段 | `shipment.yaml` 3 个面（`ship` / `ship_in` / `arrive`）；`receipt.yaml` 1 个面（`transit_arrive`）；调拨发货侧由 `transfer_order.yaml` 的 `inventory_reverse_by_source` 按 `source_doc_id` 全量覆盖 |

实现口径（v2.6 落地）：

1. **事件键拆分**：出站 `shipment:{id}:transit:ship` / `:ship_in` / `:arrive`；内部调拨 `transfer_order:{id}:transit_ship:{seq}` / `:in`；内部到货 `receipt:{id}:transit_arrive`。原因：`inventory_transactions` 唯一键是 `(source_event_key, source_line_id)`，同一行在同一事件键下只能有一条分录；拆键后既满足幂等，也让红冲面能按键精确冲销。
2. **移动类型种子**：`v315__delivery_transit_txn_types.py` 向 `inventory_transaction_types` 写入 `TRANSIT_OUT`（out / affects_on_hand=1）与 `TRANSIT_IN`（in / affects_on_hand=1）；不新增事务表。
3. **开关**：`InventoryGuardService.posting_enabled()` 关闭时**显式失败**（`DN_ISSUE_NOT_POSTED`），不允许"静默降级"为 memo 模式；`result['skipped']` 同样视为失败。
4. **日结校验**（不依赖 T18）：`transit.reconcile` 按 `(org, 在途库位, 物料)` **聚合派生量后再与余额比较**（避免同物料多单并存误判），不平写告警日志；`transit.enqueue_mismatch` 写 `delivery.transit_mismatch` 事件（幂等键 `(org, 库位, 物料, 对账日)`）。
5. **内部调拨口径**：发货段 `TRANSIT_OUT`（`from_org_id/from_location_id`）+ `TRANSIT_IN`（`transit_org_id`，缺省回退调出组织；在途库位取发货单快照）；到货段 `TRANSIT_OUT`（在途）+ `RCV_TO`（收货组织/收货库位）。两段库位一致性由发货单与收货单的 `transit_location_id` 配置保证，跨单配错会在日结 `reconcile` 暴露。
6. **入库口径**：收货单没有 `shipped` 动作（§4.9.5 第 389 行），采购到货按直接入库处理，不写 transit 分录；若将来接入 ASN / 供应商发运事件，再按「供应商 → 在途」补发货段，届时到货段按内部调拨同样方式冲在途。
7. **遗留（未做）**：`posted` 前的 `assert_cleared` 调用点（出站/内部到货已自然清零）、作业调度登记（`delivery_transit_overdue_scan` / `delivery_transit_reconcile`）随 T18 作业面板处理。

**测试**：`meta/tests/test_delivery_transit.py`（26 passed；T13a 16 + T13b 10）
1. 配置装载 / L8 / L9 / 快照（显式优先、缺列降级）；
2. 超期扫描：`none` 跳过、阈值缺失跳过、`warning`/`critical` 分级、已到达忽略；
3. 在途余额按物料聚合、缺表降级、`assert_cleared` 残留抛 `DLV_TRANSIT_RESIDUAL`、只校验本单物料；
4. 日结对账按 `(org, 库位, 物料)` 聚合比较（delta 计算、平衡组忽略、缺失维度跳过）；
5. 事件名 `delivery.transit_overdue` / `delivery.transit_mismatch` 通过 `validate_event_name`。

**回归证据（T13b-2）**：`test_transfer_order_service` 28、`test_inventory_transfer_bridge` 9、`test_transfer_ship_reversal` 3、`test_receipt_service` 33、`test_doc_effect_declarations` 9、`test_delivery_transit` 26、`test_shipment_service` 34，全部通过。

**未覆盖（需真实库存夹具）**：`ship_confirm` / 调拨发货 / 收货到货的 transit 全链路过账与红冲面幂等尚无端到端用例；当前 `post/reverse` 原语由库存模块既有测试保障，交付侧只做单测。

### 34.4 T14 签收差异（处置动作 / 方向单 / backorder）

> **实现状态（2026-11-20）**：本节数据模型**不再新建 `delivery_dispositions` 表**，
> 统一由平台级 Case 内核承载（`cases` + `case_lines` + `case_actions`），
> 见 `docs/specs/spec-platform-case-2026-11-19/spec.md` §11；
> 八条验收由 `meta/tests/test_case_delivery_discrepancy.py` 覆盖，
> 签收确认入口为 `meta/services/delivery_discrepancy_confirm.py::confirm_received`。

#### 数据模型

```sql
delivery_dispositions
  id, tenant_id, delivery_id, delivery_line_id,
  qty REAL NOT NULL CHECK (qty > 0),
  reason_code TEXT NOT NULL,            -- SHORT/OVER/DAMAGE/QUALITY/WRONG_ITEM/LATE/DOC_MISMATCH/OTHER
  action TEXT NOT NULL CHECK (action IN (
    'accept','credit_only','return_credit','replace','repair','scrap','return_to_party')),
  external_code TEXT,                   -- RTV / SCRAP / REFURB，对接 WMS/财务
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','approved','executed','cancelled')),
  return_delivery_id INTEGER, finance_ref TEXT,
  batch_key TEXT NOT NULL DEFAULT '',
  decided_by, decided_at, executed_by, executed_at, note
```

- 唯一索引 `(delivery_line_id, reason_code, action, batch_key)`；
- 应用层校验 `Σ qty ≤ delivery_lines.rejected_qty`（越界 `DLV_DISPOSITION_OVER_QTY`）；
- **只有 `executed` 才允许副作用**；`executed` 之后不可取消（只能反向单）；
- 处置**不写 `delivery_lines.rejection_disposition`**：该列降级为「最近一次处置动作」的只读冗余，由服务回写，禁止前端直写（消双源）。

#### 配置

`type_definitions` 新增：`tolerance_qty`（绝对容差）、`tolerance_pct`（百分比）、`backorder_policy`（`create/close/ask`）、`claim_window_days`（默认 30）。

- 容差只决定「是否阻断收货」，与处置解耦；
- `backorder_policy=ask` 时 `confirm_received` 返回 `pending_decision` 标记，不自动建单。

#### 服务与 API

新文件 `meta/services/delivery_disposition_service.py`：

| 函数 | 职责 | 关键校验 |
|---|---|---|
| `propose(delivery_id, line_id, items, actor)` | 按原因码默认动作批量建 `pending` | 数量守恒；原因码属允许集 |
| `approve(disposition_id, actor)` | `pending→approved` | `scrap` 必审；`credit_only` 超阈值必审 |
| `execute(disposition_id, actor)` | `approved→executed`：库存 + 方向单 + 财务引用 | 幂等（主键 `variance_id+source_line_id`）；重放返回既有单 |
| `cancel(disposition_id, actor)` | 仅 `pending/approved` | `executed` 拒绝 `DLV_DISPOSITION_STATE` |
| `decide_backorder(delivery_id, policy, lines)` | `create` 建后续交付单 / `close` 余量归零 / `ask` 落待确认 | 后续单数量 = `open_qty` |

API 按 §34 动作约定：`POST /bo/delivery_disposition/<id>/actions/{approve|execute|cancel}`、`POST /bo/delivery/<id>/actions/decide_backorder`。

#### 与逆向契约的接线

- `return_credit` → 调既有逆向契约创建 `purchase_return` / `sales_return` 方向单，头 `return_against_id` = 原交付，行 `source_line_id` = 原行，`qty` = 本处置量；
- `replace` → 新正向交付单（`replacement_of_id` 复用 `source_doc_id` 或 `reopen_of_id` 语义，二者不混用：换货用 `source_doc_id` 指向原交付）；
- `scrap` → 走 `inventory_adjustment`，不生成方向单；
- 方向单 `closed` 后回写处置 `executed`（单向回写，禁止反向改方向单）。

**测试**：`meta/tests/test_delivery_disposition.py`（新）
① 一行拆 6 报废 + 4 退回，守恒；② 重复 `execute` 只生成一张方向单；③ `scrap` 未审批被拒；④ 超阈值 `credit_only` 进审批；⑤ `credit_only` 无库存事务；⑥ 处置越界 `DLV_DISPOSITION_OVER_QTY`；⑦ `backorder create` 生成 10 的后续单、`close` 后 `open_qty=0`、`ask` 返回待确认；⑧ 事务回滚后无事件、无处置行。

### 34.5 T15 部分冲销 + 三重幂等

| 层 | 实现 |
|---|---|
| 数据层 | `delivery_idempotency(id, tenant_id, delivery_id, action, doc_version, idempotency_key, result_json, created_at)`，`UNIQUE(delivery_id, action, doc_version)` + `UNIQUE(idempotency_key)` |
| 请求层 | `Idempotency-Key` 头；命中返回首次 `result_json`（含原返回 id） |
| 状态层 | `UPDATE deliveries SET status=?, doc_version=doc_version+1 WHERE id=? AND doc_version=?`，`rowcount=0` → `DLV_CONFLICT` |

- `doc_version` 每次成功推进 +1（所有里程碑动作统一走 `advance_milestone`，禁止旁路 UPDATE）；
- 退化为部分冲销：`shipment_service.reverse` / `receipt_service.reverse` 接受 `lines=[{source_line_id, qty}]`，校验 `Σ qty ≤ 原行 posted_qty - 已冲销量`；
- 红字不可再冲（`DLV_REVERSE_OF_REVERSE`）；
- 原单数量永不修改；累计冲销量由 `delivery_line_ledger` 派生。

**测试**：`meta/tests/test_delivery_reversal_partial.py`
① 收 10 退 5，原单 5 不变；② 再冲红字被拒；③ 重复过账只一次库存副作用且返回同一 id；④ 并发确认一成一败（`DLV_CONFLICT`）；⑤ 跨单多次部分冲销累计不超原量。

### 34.6 T16 责任方 / 可退量 / 逆向在途

1. `delivery_lines.liability_party`（`supplier/carrier/customer/internal`，可空=未定），由差异确认时写入，驱动 §34.8 的 `claim_type`；
2. `claim_window_days` 取类型配置，头/行按 `confirmed_at + claim_window_days` 算 `claim_deadline`（派生不落列）；
3. 可退量统一口径（替换 C5）：

```sql
returnable_qty = shipped_qty
               - COALESCE(returned_qty, 0)      -- 已完成的退货（方向单 posted）
               - COALESCE(in_return_qty, 0)     -- 在退中（方向单 shipped 未收）
```

- 全部在 `delivery_line_ledger` 中聚合，**不新增 `returned_qty` 列**；
- 退货创建时校验 `qty ≤ returnable_qty`，越界 `DLV_RETURNABLE_EXCEEDED`；
- 逆向在途计入 `transit` 段、不计可用量；收货后释放；
- 索赔窗口到期由 job `delivery_claim_window_expired_scan` 处理：置 `expired` 并释放挂账，发 `delivery.claim_expired`。

**测试**：`meta/tests/test_delivery_returnable.py`
① 发 10 退 3 在途 → 可退 7；② 收货后 7 不变；③ 超退被拒；④ 逆向在途不动可用量；⑤ 窗口到期自动 `expired` 且不重复。

### 34.7 T17 取消矩阵 / 重开 / 召回

| 状态 | 取消 | 实现 |
|---|---|---|
| `draft` | ✅ | 直接 `cancelled` |
| `released` | ✅ | 释放预留（`holds`/预占） |
| `staged` | ✅（新） | 回滚备货预占、清 `staged_at`，置 `cancelled` |
| `shipped` 及以后 | ❌ | `DLV_CANCEL_FORBIDDEN`，只能 `reverse` 或方向单 |
| `closed` | ❌ | 新单 + `reopen_of_id` |

- **重开**：`POST /bo/delivery/<id>/actions/reopen` → 新建 `draft` 单，复制行与计划量，`reopen_of_id=原单`；原单状态不变；
- **召回/隔离**：复用既有 `holds`（[rule_hold.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/rule_hold.yaml)），`object_type='delivery'`、`record_id=delivery_id`、`rule_key='delivery_recall'`；**不引入 `blocks` 表**（统一控制面属 T26 后续，不在 T17 范围）；
- 召回只对 `posted/closed` 生效，发 `delivery.hold_applied`；解除通过 `holds.released_at`。

**测试**：`meta/tests/test_delivery_cancel_reopen.py`
① `staged` 取消后预占归零；② `shipped` 取消被拒；③ 重开单 `reopen_of_id` 正确且原单状态不变；④ 召回 hold 生效/释放幂等。

### 34.8 T19/T20/T21 索赔（Claim）

#### 表

```sql
claims
  id, tenant_id, claim_no UNIQUE, claim_type CHECK IN ('supplier','carrier','customer','quality'),
  source_type, source_id, counterparty_type, counterparty_id, liability_party,
  currency, claimed_amount, approved_amount, settled_amount,
  settlement_method CHECK IN ('debit_memo','credit_memo','netting','replacement','write_off'),
  status, claim_deadline, owner_id, approver_id,
  root_cause_code, car_ref,                      -- T21 轻量 CAR
  settlement_batch_no, finance_ref,
  submitted_at, decided_at, settled_at, closed_at, created_at, updated_at
  CHECK (settled_amount <= approved_amount AND approved_amount <= claimed_amount)

claim_lines
  id, tenant_id, claim_id, delivery_id, delivery_line_id, disposition_id,
  item_id, qty, uom_id, reason_code, claim_amount, evidence_ref
```

- `Σ claim_lines.qty ≤ 该行已处置量 − 已索赔量`（`DLV_CLAIM_OVER_QTY`）；
- 唯一索引 `(claim_id, delivery_line_id, disposition_id)`；批量结算幂等键 `(claim_no, settlement_batch_no)`。

#### 状态机（动作 id 即 API）

| 迁移 | 动作 | 守卫 |
|---|---|---|
| `draft→submitted` | `submit` | 证据齐全（carrier 需 POD，supplier 需检验单） |
| `submitted→under_review` | `review` | — |
| `under_review→approved` | `approve` | 超阈值需 `claim:approve` |
| `under_review→rejected` | `reject` | 记录拒绝原因 |
| `approved→settlement_pending` | `request_settlement` | — |
| `settlement_pending→settled` | `settle` | **不因方向单完成而自动置位** |
| `settled→closed` | `close` | 对账完成 |
| `draft/submitted/under_review→cancelled` | `cancel` | — |
| 到期 | `expire`（job） | 超 `claim_deadline` |

#### T20 批量结算

`POST /bo/claim/actions/batch_settle`，入参 `{counterparty, period, settlement_method, batch_no, claim_ids[]}`：

- 逐条幂等（`(claim_no, batch_no)` 唯一），重跑不重复回填；
- 单次条数/金额上限（配置），超限 `DLV_CLAIM_BATCH_LIMIT`；
- `netting` / `replacement` 不写资金凭证，只改状态与 `finance_ref`。

**测试**：`meta/tests/test_claim.py`
① RTS 且已开票 → 自动生成 `supplier` 草稿；② 一 claim 跨两单行级钩稽；③ 未审不能 settle；④ 缺 POD 被拒；⑤ `netting` 无凭证；⑥ 批量重跑幂等；⑦ 方向单完成 claim 仍 `approved`（互不影响）；⑧ 到期 `expired`；⑨ `approved_amount` 超 `claimed_amount` 被 CHECK 拒绝。

### 34.9 T18 异常看板与事件对账

- 只读视图 `delivery_exception_view`：未闭环处置、超期在途、超期未到 RMA、超窗口 claim，统一 `exception_type` 列；
- 日对账 job `delivery_event_reconcile`：`executed` 处置数 vs outbox `delivery.disposition_executed` 事件数，差异写 `reconcile_diff` 日志并发 `delivery.reconcile_mismatch`；
- DLQ 重放沿用 [job_admin_api.py#L765-L799](file:///d:/filework/excel-to-diagram/meta/api/job_admin_api.py#L765-L799)，不新建重放入口。

**测试**：`meta/tests/test_delivery_exception_dashboard.py`（视图口径 + 对账差异告警）。

### 34.10 错误码注册表（`DLV_*` / `CLM_*`）

| 错误码 | 含义 | HTTP |
|---|---|---|
| `DLV_INVALID_TRANSITION` | 非法里程碑迁移 | 409 |
| `DLV_STATE_INVALID` / `DLV_STATE_REGRESS` | 状态非法 / 回退 | 409 |
| `DLV_MILESTONE_NOT_IN_FLOW` | 节点未在本类型启用 | 400 |
| `DLV_CONFIG_INVALID` | 类型配置违规（L1–L7） | 500（加载期） |
| `DLV_TRANSIT_CONFIG_INVALID` | L8/L9 违规 | 400 |
| `DLV_TRANSIT_RESIDUAL` | 过账时在途段残留 | 409 |
| `DLV_TRANSIT_UNEXPECTED` | `none` 模式出现 transit 事务 | 500 |
| `DLV_CONFLICT` | `doc_version` 乐观锁冲突 | 409 |
| `DLV_DISPOSITION_OVER_QTY` | 处置量 > 拒收量 | 400 |
| `DLV_DISPOSITION_STATE` | 处置状态不允许该动作 | 409 |
| `DLV_RETURNABLE_EXCEEDED` | 超可退量 | 400 |
| `DLV_REVERSE_OF_REVERSE` | 对红字再冲销 | 409 |
| `DLV_CANCEL_FORBIDDEN` | 当前状态不可取消 | 409 |
| `DLV_CLAIM_OVER_QTY` | 索赔量超可索赔量 | 400 |
| `DLV_CLAIM_EVIDENCE_MISSING` | 证据缺失 | 400 |
| `DLV_CLAIM_WINDOW_EXPIRED` | 超索赔窗口 | 409 |
| `DLV_CLAIM_BATCH_LIMIT` | 批量结算超上限 | 400 |

注册方式：沿用现有 `enum_types` 机制登记，**不新建错误码表**；前端只消费错误码 + i18n key。

### 34.11 事件名与契约（与 `EVENT_NAME_PATTERN` 兼容）

全部为**两段式**（等价 `domain.snake_case`），`schema_version` 放载荷。

| 事件 | 触发 | entity / 幂等指纹 |
|---|---|---|
| `delivery.discrepancy_detected` | `confirm_received` 检出 `rejected_qty>0` 或超容差 | `deliveries/{id}/detected/{doc_version}` |
| `delivery.disposition_decided` | 处置审批通过 | `delivery_dispositions/{id}/approved` |
| `delivery.disposition_executed` | 库存/方向单/财务引用全部落地 | `delivery_dispositions/{id}/executed` |
| `delivery.return_created` | 方向单创建 | `deliveries/{return_id}/created` |
| `delivery.return_completed` | 方向单关闭 | `deliveries/{return_id}/closed` |
| `delivery.transit_overdue` | 在途超期分级 | `deliveries/{id}/overdue/{level}` |
| `delivery.transit_loss` | 在途确认丢失/损毁 | `deliveries/{id}/loss` |
| `delivery.return_overdue` | RMA 超期未到 | `deliveries/{id}/rma_overdue` |
| `delivery.hold_applied` | 收货后召回/隔离 | `holds/{id}/applied` |
| `delivery.claim_created` / `_submitted` / `_approved` / `_rejected` / `_settled` / `_expired` | 索赔生命周期 | `claims/{id}/{状态}` |
| `delivery.reconcile_mismatch` | 日对账差异 | `{date}/reconcile` |

- 发布方式：`enqueue_event(..., dedupe_key=build_dedupe_key(event, entity, entity_id, fingerprint))`，与业务写**同事务**；
- 主系统无平台级 `app.yaml`：交付事件以 `PublisherContract`（`app_id='platform'`，`trigger='manual'`）在业务模块内声明，并登记到 `meta/core/event_names.py` 的 `ALL_EVENTS`；`apps/warehouse/app.yaml` 只是 PoC 应用，不作为主系统声明位；
- 载荷字段：`tenant_id, delivery_id, delivery_no, doc_type, direction, line_id, item_id, lot_no, uom_id, shipped_qty, arrived_qty, rejected_qty, reason_code, action, disposition_id, liability_party, claim_deadline, transit_segment, actor_id, doc_version, schema_version`（**不含会计科目**）；
- 旧版本事件按 `doc_version` 丢弃，消费端按 `id` 去重。

### 34.12 权限点（单段式 `object:action`）

| 权限点 | 授予对象 |
|---|---|
| `delivery:configure_transit` | 覆盖在建单时传 `transit_mode` |
| `delivery:dispose` | 建/改处置 |
| `delivery:approve_disposition` | 审批处置 |
| `delivery:recall` | 发起召回/隔离 |
| `delivery:reopen` | 重开 |
| `claim:create` / `claim:submit` | 建单 / 提交 |
| `claim:approve` / `claim:reject` | 审批 |
| `claim:settle` | 结算（含批量） |

存量 `shipment:release` / `receipt:post` 不改名；新动作统一 `POST /bo/<object_type>/<id>/actions/<action_id>`。

### 34.13 测试与验收（DoD）

| 任务 | 测试文件（`test.py --single <path>`） | 必须断言 |
|---|---|---|
| T13a | `meta/tests/test_delivery_transit.py` | L8–L10；派生量；超期扫描幂等 |
| T13b | 同上 | transit 段开/关/清零；残留拒绝；回滚无事务 |
| T14 | `meta/tests/test_delivery_disposition.py` | §34.4 八条 |
| T15 | `meta/tests/test_delivery_reversal_partial.py` | §34.5 五条 |
| T16 | `meta/tests/test_delivery_returnable.py` | §34.6 五条 |
| T17 | `meta/tests/test_delivery_cancel_reopen.py` | §34.7 四条 |
| T19/T20/T21 | `meta/tests/test_claim.py` | §34.8 九条 |
| T18 | `meta/tests/test_delivery_exception_dashboard.py` | 视图口径 + 对账告警 |
| 全量回归 | `test_delivery_action` / `test_shipment_service` / `test_receipt_service` / `test_migrations_contracts` | 全绿；`sync_schema --check --against db` 0 drift |

**统一 DoD**：每个任务完成后必须同时满足 ① 新测试全绿；② 相关存量测试全绿；③ `sync_schema` 0 drift；④ 迁移连跑两次终态一致；⑤ 事件可在 outbox 查到且回滚后为 0 条。

### 34.14 执行顺序与约束

```
T13a（配置/派生/超期）
  → T14（处置/方向单/backorder）
  → T13b（inventory 段，依赖 T14 的拒收量口径）
  → T15（部分冲销 + 幂等）
  → T16（责任方/可退量/逆向在途）
  → T17（取消/重开/召回）
  → T19（Claim 对象）→ T20（批量结算）→ T18（看板与对账）→ T21（CAR 字段）
```

- 每个任务独立迁移号，**不合并迁移**，便于单条回滚；
- 迁移只新增，不改已执行文件；单事务 + 前后行数断言 + `--verify`；
- 新文件只落在 `meta/core/delivery/`、`meta/services/`、`meta/migrations/`、`meta/tests/`、`meta/schemas/` 与 `apps/warehouse/app.yaml`；
- 不触碰其他会话文件（提交前 `git status --short` 确认只含本任务文件）；
- 测试唯一入口 `python d:\filework\test.py --single <path>`，禁止 pytest；
- 提交带 `[pm-authorized]` 前缀，只 add 本任务文件。

### 34.15 本章明确不做（防范围蔓延）

| 不做 | 原因 |
|---|---|
| 扫码收货 / 移动端 | §32.7 已列 WON'T |
| 统一 `blocks` 控制面 | 属 T26/T33，本批召回复用 `holds` |
| 总账凭证 / 会计科目映射 | 系统无凭证引擎（§22.11.3 R3） |
| `delivery_dispositions` 独立 DMR 单据类型 | Epicor 对标结论：差异单据化不新增对象 |
| 修改 `v294–v308` 已执行迁移 | 迁移只新增 |

