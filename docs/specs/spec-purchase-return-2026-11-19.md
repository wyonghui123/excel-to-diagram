# 采购退货：逆向契约的第二个实例（`purchase_return`）

> 版本：v0.1 · 2026-11-19 · 状态：待评审
> 依据：`docs/specs/spec-sales-return-receipt-2026-11-18.md` §3.5/§3.6（逆向契约）、`meta/migrations/v227__purchase_return_object.py`、`D:\filework\excel-to-diagram\docs\specs\spec-unified-delivery-2026-11-18.md` §4.5.1
> 对标：Oracle Fusion（Return to Vendor：RTV → 出库）、SAP（退货 PO → 122/161 移动类型）、NetSuite（Vendor Return Authorization → Item Fulfillment）、D365（Return Order → Packing Slip）

---

## 0. 实现契约摘要

```
采购退货 = 退货采购单(RETURN_PO) + 一张逆向交付单(purchase_return, outbound)
方向     = outbound（与采购到货 inbound 相反）
库存     = RETURN_TO_VENDOR（出库），库存时点 = shipped
契约键   = (line_bo=delivery_line, doc_type=purchase_return)
可退量   = 原交付行净到货量（arrived_qty − rejected_qty）累计上限
红字     = 平台能力，0 契约；红冲只置原边失效，不新增 delivery
与销售   = 完全镜像：RETURN_IN(in) ↔ RETURN_TO_VENDOR(out)
```

**装配约定**：服务只调 `resolve_reverse_contract(line_bo, doc_type)`；代码中**禁止**出现 `if source_doc_type == 'purchase_order'` 或 `if document_category == 'return'` 这类实例分支。

---

## 1. 背景与目标

### 1.1 现状

采购退货已经跑通，但形态与销售退货不对称：

| 段 | 现状实现 | 问题 |
|---|---|---|
| 退货单 | `purchase_order` + `document_type=RETURN_PO`（`document_category='return'`），回指 `origin_receipt_id` | 合理，保留 |
| 出库单 | `receipt` + `document_type=VENDOR_RETURN`（`document_category='return'`），来源 `source_doc_type='purchase_order'` | **让 receipt 做出库**，方向由类别隐式推导 |
| 库存 | 过账 `RETURN_TO_VENDOR`（out），边规则 `receipt_line_to_return_out_txn` | 能力正确，但绑在 receipt 服务里 |
| 可退量 | `_assert_return_limit` 按 `(origin_receipt_id, item_id)` 聚合，只算 `posted` | 与销售 `_reverse_received_qty` 是两套实现 |

同时，并行工作正在把 `shipment` 与 `receipt` 统一为 `delivery` 对象（`doc_type` + `direction` + `milestone_flow`）。统一后，**退货不需要"收货段 + 出库段"两张单**，就是一张 `direction=outbound` 的交付单。

### 1.2 目标

1. 采购退货收敛为**逆向契约的一个实例**，与销售退货共用同一套字段与规则族；
2. 出库由交付对象承担，方向由 `direction` 声明，不再由 `document_category` 隐式推导；
3. 可退量、投影、原因、批次/序列继承全部由契约字段驱动，删除服务内的采购专用硬编码；
4. 红字保持平台能力，不在本规格内重复实现；
5. 与统一交付模型对齐命名，避免统一交付上线后再改一遍。

### 1.3 非目标

- 不改造退货采购单（`RETURN_PO`）的既有规则；
- 不做供应商 RMA 授权单据（见 §12）；
- 不做借项凭证 / 三单匹配的反向链路（财务域）；
- 不做换货（return + replacement 组合）；
- 不做跨组织退货；
- 不在统一交付上线前新建第二套写路径。

---

## 2. 方向与类型矩阵

采购退货是 2×2 里的一格，与销售退货互为镜像：

| | inbound | outbound |
|---|---|---|
| **销售** | `sales_return` → `RETURN_IN` | `sales_delivery` → `ISSUE_TO_SHIP` |
| **采购** | `purchase_delivery` → `RCV_PO` | **`purchase_return` → `RETURN_TO_VENDOR`** |

| 维度 | 采购到货（蓝字） | 采购退货（本规格） |
|---|---|---|
| 载体 | `delivery` | `delivery` |
| `doc_type` | `purchase_delivery` | `purchase_return` |
| `direction` | `inbound` | `outbound` |
| 库存事务 | `RCV_PO` | `RETURN_TO_VENDOR` |
| 边规则 | `delivery_line_to_rcv_txn` | `delivery_line_to_return_out_txn` |
| 库存时点 | `posted` | `shipped` |
| 来源 | 采购订单 | 退货采购订单（`RETURN_PO`） |
| from/to | from=供应商，to=本组织 | from=本组织，to=供应商 |

---

## 3. 逆向契约实例

### 3.1 契约字段（在销售规格 §3.6 基础上新增 4 项）

| 字段 | 取值 | 本实例 | 说明 |
|---|---|---|---|
| `mode` | `return` / `reversal` | `return` | 与销售一致 |
| `bo` / `line_bo` | BO 名 | `delivery` / `delivery_line` | 统一交付对象 |
| `doc_type` | 单据类型 | `purchase_return` | **判别键**，替代 `source_doc_type` |
| `direction` | `inbound` / `outbound` / `reverse` | `outbound` | 方向真源 |
| `txn_type` | 库存事务类型 | `RETURN_TO_VENDOR` | |
| `reference.required` | 布尔 | `true` | |
| `reference.header_field` | 列名 | `source_doc_id` | 指向退货采购单 |
| `reference.line_field` | 列名 | `source_line_id` | 指向原交付行 |
| `limit.source` | 路径 | `delivery_line.net_arrived_qty` | `arrived_qty − rejected_qty` |
| `limit.basis` **（新增）** | `posted` / `posted+draft` | `posted` | 草稿不占额度，过账时校验 |
| `limit.group_by` **（新增）** | 列名数组 | `[source_line_id, item_id]` | 取代手写 SQL 聚合 |
| `posting` | `independent` / `compensating` | `independent` | |
| `numbering` | `own` / `suffix` / `none` | `own`（`RTV`） | |
| `idempotency` | `repeatable` / `one_shot` | `repeatable` | |
| `edge.kind` / `edge.rule` | | `normal` / `delivery_line_to_return_out_txn` | |
| `single_source` | 布尔 | `true` | 一张单只挂一张来源单 |
| `consistency` | 列名数组 | `[item_id, uom_id]` | |
| `projections.run` **（新增）** | 投影名数组 | `[recompute_schedule_returned, recompute_purchase_fulfillment]` | 取代 `projections.exclude` 的排除语义 |
| `party.field` **（新增）** | 列名 | `to_party_id` | 供应商 |
| `reason.scope` | `header` / `line` | `header` | |
| `reason.field` | 列名 | `reason_code` | |
| `reason.required_when` | 条件 | `doc_type=purchase_return` | |
| `enabled` | 布尔 | Step 2 起为 `true` | 开关 |

### 3.2 种子（并入 `meta/seeds/reverse_policy.yaml`）

```yaml
- id: purchase_return
  mode: return
  role: vendor_return
  bo: delivery
  line_bo: delivery_line
  doc_type: purchase_return
  source_doc_type: purchase_order      # 退货采购单本身也是 purchase_order 类型
  direction: outbound
  txn_type: RETURN_TO_VENDOR
  reference:
    required: true
    header_field: source_doc_id
    line_field: source_line_id
  limit:
    source: delivery_line.net_arrived_qty
    basis: posted
    group_by: [source_line_id, item_id]
  posting: independent
  numbering: own
  idempotency: repeatable
  edge:
    kind: normal
    rule: delivery_line_to_return_out_txn
  single_source: true
  consistency: [item_id, uom_id]
  projections:
    run: [recompute_schedule_returned, recompute_purchase_fulfillment]
  party:
    field: to_party_id
  reason:
    scope: header
    field: reason_code
    required_when: "doc_type=purchase_return"
  enabled: true
```

---

## 4. 规则族（R-RV 续编，不新开编号）

| 编号 | 规则 | 失败文案要点 |
|---|---|---|
| **R-RV-15** | 仅当契约 `enabled=true` 时允许 `doc_type=purchase_return`；否则拒绝建单 | 当前模式不支持采购退货 |
| **R-RV-16** | 本单 `direction=outbound`、类别 `return`；来源单必须是蓝字（`category=standard`）的采购交付 | 来源单据不是蓝字到货单 |
| **R-RV-17** | 行 `source_line_id` 必填且属于本单来源单；`single_source=true` 时禁止混来源 | 退货行来源不合法 / 混单 |
| **R-RV-18** | `item_id` / `uom_id` 与来源行一致（`consistency[]` 驱动） | 物料或单位不一致 |
| **R-RV-19** | 同一 `group_by` 键的累计已过账退货量（含本单）≤ 原行净到货量；容差默认 0 | 退货数量超过可退量 |
| **R-RV-20** | 过账写 `RETURN_TO_VENDOR`（out），`source_event_key='delivery:{id}:post'`，`source_line_id=delivery_line.id` | — |
| **R-RV-21** | 批次/序列必须来自来源行且库存可用，不得新造批次 | 批次/序列与原到货不符 |
| **R-RV-22** | 过账后执行 `projections.run`：`recompute_schedule_returned` + `recompute_purchase_fulfillment` | — |
| **R-RV-23** | 退货**不写**需求分配，不调用 `_apply_schedule_receipt`（正向累加） | — |
| **R-RV-24** | 红冲退货单时，通过投影重算恢复 `returned_qty`，不做增量 ± | — |
| **R-RV-25** | 退货原因必填（`reason.required_when`）；抬头 `reason_code` 为空即拒绝 | 退货原因为空 |
| **R-RV-26** | `posted` 后数量/批次/序列不可改（沿用 R-RC-6） | — |

**通用性映射**：R-RV-15 ← `enabled`；R-RV-16 ← `direction` + `category.expected`；R-RV-17 ← `reference` + `single_source`；R-RV-18 ← `consistency[]`；R-RV-19 ← `limit.*`；R-RV-20 ← `posting` + `txn_type`；R-RV-22 ← `projections.run`；R-RV-25 ← `reason.*`。

---

## 5. 过账与 doc_flow

### 5.1 过账六步（复用统一交付的过账骨架）

| 步 | 动作 | 契约字段 |
|---|---|---|
| 1 | 行校验（来源、一致性、批次、数量） | `reference` / `consistency` / `limit` |
| 2 | 可退量校验（`limit.basis=posted`，按 `group_by` 聚合） | `limit` |
| 3 | 库存过账 `RETURN_TO_VENDOR`，`direction=out` | `txn_type` / `direction` |
| 4 | 写边 `delivery_line_to_return_out_txn` | `edge.rule` |
| 5 | 执行投影 `recompute_schedule_returned` + `recompute_purchase_fulfillment` | `projections.run` |
| 6 | 状态置 `posted`，写 `posted_at` | — |

### 5.2 池与事件键

- 库存池：复用 `inventory_return`（与销售退货同池，方向由事务类型区分）；
- 事件键：`delivery:{id}:post`，行级 `source_line_id=delivery_line.id`；
- 红冲定位：`reversal_of_id` + 边级 `reverses_edge_id`，两者只做导航，不产生第二张单据。

### 5.3 与销售退货的镜像校验

| 项 | 销售退货 | 采购退货 |
|---|---|---|
| `direction` | inbound | outbound |
| 库存事务 | `RETURN_IN` | `RETURN_TO_VENDOR` |
| 边规则 | `delivery_line_to_return_in_txn` | `delivery_line_to_return_out_txn` |
| 对手方字段 | `from_party_id`（客户） | `to_party_id`（供应商） |
| 库存时点 | `posted` | `shipped` |

---

## 6. 数据与迁移

### 6.1 目标态

| 旧形态 | 新形态 | 迁移归属 |
|---|---|---|
| `receipt` + `VENDOR_RETURN`（`document_category='return'`） | `delivery` + `doc_type=purchase_return` | 统一交付 Step 2 |
| `purchase_order` + `RETURN_PO` | 不变（订单层不合并） | — |
| `origin_receipt_id` | `origin_delivery_id` | Step 2 |
| `qty_received / qty_rejected` | `arrived_qty / rejected_qty` | Step 2 |
| `reversal_of_receipt_id` | `reversal_of_id` | Step 2 |

### 6.2 过渡态

- Step 2 已完成：`deliveries` / `delivery_lines` 上线，契约种子 `enabled: true`；
- 旧 `VENDOR_RETURN` 执行路径已退役（单据类型种子保留，作为 `document_category` 判别来源）；

### 6.3 迁移契约

`migrate(db_path)` / `verify(db_path)` / `rollback(db_path)` 三件套，幂等（先 `PRAGMA table_info` 后 `ALTER`）；`verify` 至少校验：类型配置存在、序列绑定存在、契约种子可解析、`delivery_lines` 有 `source_line_id` 列。

---

## 7. 接口与前端

| 动作 | 入口 | 说明 |
|---|---|---|
| 发起退货 | `delivery.create_vendor_return`（沿用现有 action 名） | 输入原交付单 + 行 + 数量，输出退货 PO 与退货交付单草稿 |
| 过账 | `delivery.post` | 统一过账入口，按 `doc_type` 装配契约 |
| 红冲 | `delivery.reverse` | 平台能力，不变 |

前端只读 `direction` 与 `status`，不读 `document_category`；退货单表单隐藏 `putaway_required` 相关字段。

---

## 8. 验收用例

| # | 用例 | 期望 |
|---|---|---|
| 1 | 契约 lint | `purchase_return` 必填项齐全，枚举合法 |
| 2 | `resolve_reverse_contract('delivery_line', 'purchase_return')` | 返回该实例；`enabled=false` 时装配为空 |
| 3 | 蓝字到货单发起退货 | 生成 `RETURN_PO` + `purchase_return` 草稿，`direction=outbound` |
| 4 | 来源为退货单（非蓝字） | 拒绝，R-RV-16 |
| 5 | 超可退量 | 拒绝，文案含可退量/已退量/本次数量 |
| 6 | 草稿不占额度 | 同源两张草稿可共存；先过账的一张占用额度 |
| 7 | 过账 | 写 `RETURN_TO_VENDOR`（out），边规则正确，库存减少 |
| 8 | 投影 | `returned_qty` 与履约状态同步更新 |
| 9 | 红冲 | 原单 `reversed`、边失效、`returned_qty` 恢复、**不新增 delivery** |
| 10 | 与销售退货镜像 | 两个实例除方向/事务/对手方外，契约字段完全同构 |

---

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| 统一交付未落地就写实现 | 本规格只在契约与迁移层前置，写路径等 Step 2 |
| 过期草稿锁死可退量 | `limit.basis=posted`，草稿不占额度 |
| 同一物料跨多次到货，按行还是按物料聚合 | `group_by` 显式声明，默认 `[source_line_id, item_id]` |
| 退货单与红字混用 | 红字不新增 delivery；退货必须新建 |
| 与销售退货两套实现漂移 | 规则族共用 R-RV，校验输入全部取自契约字段 |
| 统一交付字段改名后二次返工 | 契约与种子直接使用 `delivery/delivery_line` 命名 |

---

## 10. 实施顺序（前置 / 后置）

### 10.1 现在可做（不依赖统一交付）

1. 契约字段扩展：`limit.basis` / `limit.group_by` / `projections.run` / `party.field` / `reason.scope`，并纳入 lint；
2. `purchase_return` 种子（`enabled: false`）；
3. 把 `_reverse_received_qty` 抽成通用"源行已消费量"查询，供销售/采购共用；
4. 原因值域与必填规则（订单层，不涉交付对象）；
5. 统一交付规格 §4.5.1 的退货类型（已提交，见该文档）；
6. 红字能力矩阵 `reversible` 行与部分冲销入口（平台能力，与交付对象无关）。

### 10.2 必须等（依赖统一交付）

1. `deliveries` / `delivery_lines` 建表与 `doc_type` 配置（Phase 2 Step 1）；
2. `receipt` → `purchase_delivery` 迁移（Step 2），退货随同一并迁移；
3. 契约种子置 `enabled: true` 并接入统一过账服务（`prepare_reverse_delivery_header` / `_post_reverse_delivery`，2026-11-19 完成）；
4. `origin_receipt_id → origin_delivery_id` 等字段迁移（**暂缓**：被 action / 测试 / vendor invoice 间接引用，且 schema 版本号与并行开发冲突风险高）；
5. 旧 `VENDOR_RETURN` 类型与 `receipt_service` 逆向路径退役。

### 10.3 需要与统一交付作者约定

1. 边规则命名统一为 `delivery_line_to_*_txn`；
2. `source_doc_*` 指向退货订单还是原交付单（TBD-11）；
3. 退货原因字段与值域（TBD-12）；
4. 过账入口是 `delivery.post` 单入口还是按 `doc_type` 分派。

---

## 11. 后续（不属于本期）

- 供应商 RMA 授权单；
- 借项凭证与三单匹配反向；
- 换货（退货 + 补发组合）；
- 跨组织退货；
- 退货费用与退款定价；
- 退货审批流。

---

## 12. 已定与暂缓

### 12.1 已定

| 项 | 结论 |
|---|---|
| 退货单载体 | `purchase_order` + `RETURN_PO`，保留不动 |
| 出库载体 | `delivery` + `doc_type=purchase_return`，`direction=outbound` |
| 库存事务 | `RETURN_TO_VENDOR`，库存时点 `shipped` |
| 红字 | 平台能力，0 契约 |
| 可退量基础 | 原交付行净到货量，`basis=posted` |
| 原因层级 | 抬头 `reason_code`；行级是否必填由 `doc_type` 配置 |

### 12.2 暂缓

| 项 | 原因 |
|---|---|
| 三张到货单合并退货 | 需先有跨单可退量视图 |
| 退货自动补货 | 属计划域 |
| 退货库位与在途位置细分 | 随统一交付 §4.9 一起做 |
