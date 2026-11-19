# 销售退货订单：逆向链路第一段（`return_order` / `return_delivery`）

> 版本：v1.0 · 2026-11-19 · 状态：已实现（7 组测试全绿）
> 依据：`docs/specs/spec-sales-return-receipt-2026-11-18.md`（§3.5 逆向契约 / §3.6 明细）、`docs/specs/spec-reversal-platform-2026-11-06.md`（D12 复用而非新建 BO）、`docs/specs/spec-doc-flow-end-to-end-2026-11-05.md` §531（退货复用 shipment）
> 对标：SAP Returns Order → Returns Delivery → Returns Receipt → Credit Memo；Oracle RMA → Return Delivery；D365 Return Order → Packing Slip
> 关联实现：`meta/services/sales_order_guard_service.py`（R-RET-1~9）、`meta/services/shipment_service.py`（退货发运）、`meta/services/receipt_actions.py`（采购退货建单参考实现）

---

## 0. 实现契约摘要

```
销售退货四段 = 退货销售订单(RE) → 退货交货(RETURN) → 退货收货(RCV_SALES_RETURN) → 贷项
载体         = 全部复用既有对象，不新建 BO
方向         = inbound（客户 → 本组织），库存由「发运确认」或「收货过账」其中一条路径写
可退量       = 原销售订单行 qty 的累计上限（R-RET-8，不含已取消行/单）
价格         = 退货行【复制】原行单价/税率/折扣，并按方向重算金额（R-RET-11，本规格新增）
契约         = `return_delivery` 启用（line_bo=shipment_line）；`return_order` 保持登记态
契约键       = (shipment_line, sales_return)；订单段无库存事实，不走交付契约
单价唯一真源 = 退货订单行（贷项金额从这里取，不再回原销售订单）
```

**装配约定**：服务层只调 `resolve_reverse_contract(line_bo, doc_type)`；禁止新增 `if document_category == 'return'` 之类的实例分支（`_is_return_shipment` 只保留为类别一致性守卫，不再作为方向真源）。

### 0.1 已定决策（实现期不再讨论）

| # | 决策 | 依据 / 影响 |
|---|---|---|
| D1 | 建单 action 权限用既有 `sales_order:create`，**不新增** `sales_order:create_return`，不加 v306 迁移 | 仓库无权限自动派生机制；新权限码无预置会直接 403。细粒度权限后续单独立项 |
| D2 | 退货订单**抬头**不写 `header_discount_amount / header_surcharge_amount` 快照，只写行级分摊额 | 现有 `validate_header_discount` H2 前置拒绝「抬头折扣额 > 0」，而退货语义要求行级折扣为正、附加费为负（`test_sales_order_header_discount.py::test_return_order_flips_adjustment_sign`）。写抬头快照会与守卫冲突 |
| D3 | 退货行金额**不手写公式**，统一走 `compute_line_amounts` 的 `sign=-1` 口径 | `SalesOrderAmountService.preview_line_values` 已按 `document_category='return'` 取 `sign=-1`；唯一算术真源 |
| D4 | 抬头净额/税额/含税额由 `sales_order_guard_interceptor.after_action` 自动 `recompute_order` 派生，action 不再重复调用 | 拦截器已在行 `crud_create` 后统一重算（R3），二次调用只会重复写 |
| D5 | 计划行 `plant_location_id` 从原行 `plant_location_id` 复制（缺省回落到原行 delivery 计划行） | `shipment_service._apply_header_defaults` 用交货行计划行取 `ship_from_location_id`，缺失会 `DN_LOCATION_REQUIRED` |
| D6 | R-RET-8 累计量**不在 action 里重算**，由 `sales_order_line` 守卫兜底 | spec §10「禁止第二套累计算术」；action 只做可读前置校验 |
| D7 | 退货原因只落**行级** `sales_order_lines.return_reason`；`params.return_reason` 作为每行缺省回落 | 抬头 schema 无 `return_reason` 列（`sales_order.yaml` 字段清单已核实） |

---

## 1. 背景与现状核查

### 1.1 结论先行：SO → 退货交货**已有流程**

| 段 | 载体 | 类型种子 | 实现 | 测试 |
|---|---|---|---|---|
| 退货订单 | `sales_order` | `RE`（`document_category='return'`）+ 行 `RET`（`line_category='return'`） | `init_sales_config_seed.py` L41/L105；R-RET-1~9 守卫 | `test_sales_order_guard.py` / `test_sales_contract_guard.py` |
| 退货编号 | `number_sequences` | `SO_RET`（`SR-{DATE:yyyymm}-{SEQ:6}`） | `v120__sales_order_wave0_seed.py` | 同上 |
| 退货交货 | `shipment` | `RETURN`（`document_category='return'`） | `shipment_service.create_shipment` + `_is_return_shipment` + `_assert_return_reasons` + `RETURN_IN` 过账 | `test_shipment_return_doc_flow.py`（AC-19/AC-20） |
| 退货收货 | `receipt` | `RCV_SALES_RETURN` | `v304__sales_return_receipt.py` + `return_receipt` 契约（已启用） | `test_sales_return_receipt.py` |
| 退货贷项 | `customer_invoice` | — | `customer_invoice.create_credit_from_return_shipment` | `test_customer_invoice_service.py`（R-RET-10） |

即：**退货订单 → 退货交货 → 退货收货 → 贷项这条链在服务层是通的**，且有测试覆盖；退货交货的方向、退货原因校验、`RETURN_IN` 过账、类别不一致拒绝（`DN_CATEGORY_MISMATCH`）都已实现。

### 1.2 真正的缺口

| # | 缺口 | 影响 |
|---|---|---|
| G1 | 没有退货订单建单入口（无 action / 无价格复制 / 不自动建计划行） | 用户只能手工建 RE 单并自己填价、自己建计划行，否则退货交货建不出来（`DN_SCHEDULE_INVALID`） |
| G2 | `return_delivery` 契约 `enabled: false`，`shipment_service` 仍按 `document_category` 推导方向 | 与「写路径只走契约」的收敛目标不一致；契约文件与代码两套真源 |
| G3 | `return_order` 契约 `enabled: false` 且缺 `source_doc_type` / `txn_type` / `edge.rule` | 直接启用会 lint 失败；且订单段没有库存事务，不该套交付契约字段 |
| G4 | 退货发运建单入口只有 `shipment.pick`（无单时 `create_shipment`） | 未区分「正向订单发运」与「退货订单发运」，UI 上缺少从退货订单发起的选择 |
| G5 | 入库存在两条路径（发运确认直入库 / 收货单过账入库） | 由 `sales_return_receipt_mode` 单开关控制，当前**无双写**，但需要把口径写死并禁止绕过 |

### 1.3 「SO → return delivery 是否合理」的判断

**合理**，理由：

1. 与 SAP / Oracle / D365 同构：退货订单（RMA）承载「可退授权、原因、审批」，退货交货只承载物流，退货收货承载入库事实，贷项承载金额。缺退货订单会导致可退量与退货原因没有稳定锚点（现在只能落在发运行上，而发运行不属于订单履约链）。
2. 本仓库已有 R-RET-1~9 + R-RET-10 累计校验，退货订单是这些规则的**既有设计前提**，不建反而让规则悬空。
3. 复用 `sales_order` + `shipment`，不新建 BO，符合既有「复用对象 + 类别表达方向」的决策（D12）。

**当前不合理的点**（本规格要解决）：

1. 退货订单与退货交货之间靠人手对齐（价格、计划行、类型），缺建单入口；
2. 方向判定同时存在「类别推导」与「契约声明」两套；
3. 入库两条路径没有在规格层写死切换边界。

---

## 2. 目标 / 非目标

### 2.1 目标

1. 新增 `sales_order.create_return`：按原销售订单（或已发运行）生成退货订单，**复制价格**、自动建计划行、取 `SO_RET` 号；
2. 启用 `return_delivery` 契约，`shipment_service` 改为契约解析方向，类别只做一致性守卫；
3. 明确退货交货建单入口（复用 `shipment.pick`，补 `order_id` 为退货订单时的分支）；
4. 写死入库单路径边界：`sales_return_receipt_mode` 是唯一开关，任一时刻只有一条路径写库存；
5. 补齐测试，保证与采购退货（`purchase_return`）语义镜像。

### 2.2 非目标

- 不改贷项单算法（`create_credit_from_return_shipment` 已按 `reference_line_id` 追溯）；
- 不做 RMA 审批流 / 换货 / 跨组织退货 / 退货物流费用；
- 不新建销售退货独立 BO，不新建 UI 页面（沿用 `sales_order` 的 MetaListPage / DetailPage）；
- 不改 `receipt` 侧的 `return_receipt` 契约（已启用）；
- 不把 `return_order` 强行启用为交付契约（见 §7.1 决策）。

---

## 3. 全链路模型

```
原销售订单 TA（standard）
   │  行 id = L1，qty = 100，unit_price = 20
   ▼  sales_order.create_return（本规格新增）
退货订单 RE（return，SO_RET 取号）
   │  行：reference_line_id = L1，qty = 3，unit_price = 20（复制），return_reason 必填
   │  计划行：promised_qty = 3，status = confirmed
   ▼  shipment.pick / shipment.create（复用既有）
退货交货 RETURN（shipment，return 类别）
   │  行：schedule_id = 退货订单计划行，order_line_id = 退货订单行
   │  发运确认：mode=receipt → 仅承载在途；mode=shipment → 写 RETURN_IN
   ▼  receipt.create / receipt.post（v304 已启用）
退货收货 RCV_SALES_RETURN（source_doc_type=sales_return）
   │  过账写 RETURN_IN（mode=receipt 时）
   ▼
贷项通知单（customer_invoice，按 reference_line_id 追溯原行）
```

| 维度 | 退货订单 | 退货交货 | 退货收货 | 贷项 |
|---|---|---|---|---|
| 对象 | `sales_order` | `shipment` | `receipt` | `customer_invoice` |
| 类型 | `RE` / 行 `RET` | `RETURN` | `RCV_SALES_RETURN` | 贷项类型 |
| 方向 | 计划（无库存） | 在途 / 入库 | 入库事实 | 金额 |
| 回指字段 | `sales_order_lines.reference_line_id` | `shipment_lines.order_line_id` → 退货订单行 | `source_doc_id` → 退货交货 | `order_line_id` → 退货订单行 |
| 可退量 | R-RET-8（原行累计） | 计划行 `promised_qty` | 交货行 qty | 已开票量（R-RET-10） |
| 价格 | **复制原行** | 不带价 | 不带价 | 取退货订单行 |

---

## 4. 退货订单建单：`sales_order.create_return`

### 4.1 注册

```python
register_bo_action(
    'sales_order.create_return',
    sales_order_create_return_handler,
    object_type='sales_order',
    permission_required='sales_order:create_return',
)
```

- 权限码用既有 `sales_order:create`（决策 D1；不新增权限行、不加迁移）；
- 若后续需要区分「建单」与「建退货单」的授权，再单独立项新增权限码与迁移。

### 4.2 入参

| 字段 | 必填 | 说明 |
|---|---|---|
| `source_order_id` | 是 | 原销售订单 id（`document_category != 'return'`） |
| `return_date` | 否 | 默认当天 |
| `lines[]` | 是 | `{ source_line_id, qty, return_reason, unit_price? }` |
| `lines[].qty` | 是 | > 0，且不超过可退量 |
| `lines[].return_reason` | 是 | R-RV-13/14；缺省时回落到头级 `return_reason` |
| `lines[].unit_price` | 否 | 仅当 `price_override=true` 时生效；默认复制原行 |
| `price_override` | 否 | 默认 `false`（禁止改价） |
| `ship_to_party_id` / `ship_from_location_id` | 否 | 默认从原订单/原行计划行带出 |

### 4.3 校验顺序（fail-fast）

1. 原订单存在、`status ∈ {confirmed, closed}`（R-RET-5）；
2. 原订单类型 `document_category != 'return'`（R-RET-4）；
3. 每个 `source_line_id` 属于原订单；物料一致（R-RET-7）；
4. `qty > 0`；累计退货量（历史退货行，排除已取消行/单）+ 本次 ≤ 原行 `qty`（R-RET-8）；
5. `return_reason` 非空（R-RET-13）；
6. 头类型取 `RE`、行类型取 `RET`；缺失即 `RETURN_TYPE_MISSING`；
7. 客户与收货方从原订单复制，不接受与来源不一致的覆盖（R-RET-6）。

> 说明：R-RET-1~9 已在 `sales_order_guard_service` 中实现，action 正常走 `bo_framework.execute('sales_order_line', 'crud_create', ...)` 即可由守卫兜底；§4.3 只用于提前给出可读错误。

### 4.4 价格与金额复制（R-RET-11，新增规则）

| 字段 | 取值 |
|---|---|
| `unit_price` | 复制原行；`price_override=true` 时取入参 |
| `tax_code_id` / `tax_rate_percent` | 复制原行 |
| `qty` | 本次退货量（不是原行 qty） |
| `net_amount` | `round(qty × unit_price × (-1) + header_discount_amount + header_surcharge_amount)`（`sign=-1` 来自单据类别，见 D3） |
| `header_discount_amount` | 原行分摊额 × (本次 qty / 原行 qty)，**符号翻转**（原负 → 返正） |
| `header_surcharge_amount` | 原行分摊额 × (本次 qty / 原行 qty)，**符号翻转**（原正 → 返负） |
| `tax_base_amount` | 等于 `net_amount` |
| `tax_amount` | `round(tax_base_amount × tax_rate_percent / 100)`（用复制来的税率，不按退货日期重取） |
| `gross_amount` | `net_amount + tax_amount` |
| `item_id` / `uom_id` | 复制原行 |

> 符号约定已与 `test_sales_order_header_discount.py::test_return_order_flips_adjustment_sign` 对齐：
> 退货行 `net_amount < 0`，行级折扣额 `> 0`，行级附加费额 `< 0`；三者相加仍得净额（`-1000 + 50 - 30 = -980`）。
> 抬头不写折扣/附加费快照（D2），抬头合计由 `recompute_order` 汇总（D4）。

细则：

- 原行 `unit_price` 为空/0（赠品行）时，退货行同样为 0，不拦截；
- 折扣/附加费符号翻转与 `sales_order_line.yaml` 现有注释一致（`test_sales_order_header_discount.py::test_return_order_flips_adjustment_sign` 已覆盖）；
- **与采购退货的差异**：采购退货行金额置 0（`receipt_actions.py` L262-283，D-RC-9「收货不落金额」）；销售退货必须复制，因为贷项金额以退货订单行为唯一真源；
- 改价需显式 `price_override=true`，并在审计日志记录原价 → 新价。

### 4.5 计划行

每条退货行同步建一条 `sales_order_schedules`：

```
order_id      = 退货订单 id
line_id       = 退货订单行 id
schedule_no   = '%04d' % seq
schedule_kind = 'delivery'
promised_date = return_date
promised_qty  = qty
status        = 'confirmed'
plant_location_id = 原行 plant_location_id（缺省取原行 delivery 计划行，D5）
```

原因：`shipment_service._validate_line` 要求交货行必须挂 `schedule_kind='delivery'` 的计划行（`DN_SCHEDULE_INVALID`），退货交货才能建单。

### 4.6 事务与取号

- 取号必须在事务之外（R-RC-8 同类约束）：`DocumentNumberService.allocate_for('sales_order', {...})`，类型挂 `SO_RET`；
- 事务内：建头 → 建行（守卫校验 + 拦截器重算行金额）→ 建计划行；抬头合计由拦截器派生（D4）；
- 任一行失败整体回滚，返回 `RETURN_CREATE_FAILED`。

### 4.7 输出

```json
{
  "order_id": 123, "order_no": "SR-202611-000001",
  "lines": [{"source_line_id": 11, "order_line_id": 456,
             "schedule_id": 789, "qty": 3, "unit_price": 20}]
}
```

### 4.8 幂等与重复退货

- 契约 `return_order.idempotency: repeatable`：同一原单可多次退货，累计量由 R-RET-8 控制；
- 不提供 `idempotency_key`；重复提交会产生第二张退货单（与采购退货一致）。

---

## 5. 退货交货段

### 5.1 现状（已实现，不改结构）

- 建单：`shipment_service.create_shipment({'order_id': 退货订单 id, 'document_type_id': RETURN 类型}, lines[{schedule_id, qty}])`；
- 行校验：计划行属于该退货订单、`schedule_kind='delivery'`、状态 planned/confirmed、qty ≤ 计划行剩余；
- 发运确认：`_is_return_shipment` 判定 return → `_assert_return_reasons`（R-RV-13）→ 方向 inbound；
- 过账：`mode=shipment` 写 `RETURN_IN`（`shipment_line_to_return_in_txn`）；`mode=receipt` 返回 `inventory_mode='deferred'`，不写库存；
- 入口：`shipment.pick`（无 `shipment_id` 时用 `order_id` + `lines` 自动建单，见 `fulfillment_action_registrations.py` L206-242）。

### 5.2 契约变更：启用 `return_delivery`

```yaml
- id: return_delivery
  mode: return
  role: return_delivery
  bo: shipment
  line_bo: shipment_line
  doc_type: sales_return              # 契约判别键（并入 deliveries 后保持不变）
  source_doc_type: sales_return_order # 来源 = 退货销售订单（登记语义）
  direction: inbound
  txn_type: RETURN_IN
  reference:
    required: true
    line_field: order_line_id          # 退货交货行 → 退货订单行
  limit:
    source: reference_line.qty         # 退货订单行 qty（原行累计已由 R-RET-8 控制）
    basis: posted
    group_by: [order_line_id, item_id]
  posting: independent
  numbering: own
  idempotency: repeatable
  edge:
    kind: normal
    rule: shipment_line_to_return_in_txn
  enabled: true
```

### 5.3 `shipment_service` 改造

| 现状 | 目标 |
|---|---|
| `_is_return_shipment()` 用 `document_category` 推导方向 | `resolve_reverse_contract('shipment_line', 'sales_return')` 为方向真源；`_is_return_shipment` 仅保留类别一致性校验（`DN_CATEGORY_MISMATCH`） |
| 契约关闭时静默按正向处理 | 若退货类别但契约未启用 → `RV_CONTRACT_DISABLED`（与 `receipt_service._reverse_contract_disabled` 同口径） |
| 过账时 `service._post_issue_inventory(..., is_return=...)` | `is_return` 只由契约 `direction=inbound` 得出 |

### 5.4 可退量口径（避免双重扣减）

- 退货交货只受**计划行 `promised_qty`** 约束（`_assert_not_exceed`）；
- 原销售订单行的累计退货量已在建单时由 R-RET-8 校验，交货段不再二次累计原行，避免「退货订单 3 + 退货交货 3 各扣一次」。
- `return_delivery.limit.source = reference_line.qty` 中的 `reference_line` 指**退货订单行**，不是原销售订单行。

### 5.5 建单入口

不新增 action，复用 `shipment.pick`：

- 入参 `order_id` 为退货订单时，读取该订单类型类别为 return，`document_type_id` 默认取 `RETURN`；
- 若前端需要「从退货订单发起」，在 `shipment.pick` 的 `order_id` 上放开候选过滤即可（现有实现已支持，只是未在 UI 暴露退货订单）。

---

## 6. 入库路径唯一性（`sales_return_receipt_mode`）

| 取值 | 发运确认 | 收货过账 | 写库存的地方 |
|---|---|---|---|
| `shipment`（默认） | 写 `RETURN_IN` + 边 | 拒绝（`RV_MODE_DISABLED`） | 仅发运确认 |
| `receipt` | 仅承载在途（`inventory_mode='deferred'`） | 写 `RETURN_IN` + 边 | 仅收货过账 |

要求：

1. 开关只允许 `shipment` / `receipt` 两个值，非法值回落 `shipment`；
2. 任一时刻只有一个路径写库存（现有实现已满足，不得新增绕过开关的直接过账）；
3. 切换前必须确认在途退货单已清空或已收货，避免同一批货「发运时未入库、切换后又被收货入库」；
4. 本规格**不改默认值**，只把边界写死；是否把默认值切到 `receipt` 由部署决策单独发起。

---

## 7. 契约与种子变更清单

### 7.1 决策：`return_order` 不启用

- `return_order` 是订单段，**没有库存事务**，套 `txn_type` / `edge.rule` 会产生死配置；
- 启用校验（`reverse_policy_service.py` L213-219）要求 `enabled` 契约必须有 `source_doc_type` / `txn_type` / `edge.rule`，强填即造假；
- 订单段规则真源保持为 `sales_order_guard_service` 的 R-RET-1~9（已实现、已测试）；
- 契约文件中把注释从「仅登记」改为「订单段登记，不参与交付过账」，并保留 `enabled: false`。

### 7.2 变更文件

| 文件 | 变更 |
|---|---|
| `meta/seeds/reverse_policy.yaml` | `return_delivery` 补 `source_doc_type` / `txn_type`，`enabled: true`；`return_order` 注释明确不启用原因 |
| `meta/services/shipment_service.py` | 方向真源改契约解析；契约关闭守卫；`_is_return_shipment` 降级为类别一致性校验 |
| `meta/services/sales_order_return_actions.py`（新建） | `sales_order.create_return` handler（§4） |
| `meta/services/bo_action_registrations.py` | 注册 `sales_order.create_return` |
| `meta/tests/test_sales_return_order.py`（新建） | 建单 / 价格复制 / R-RET 校验 / 计划行 |
| `meta/tests/test_shipment_return_doc_flow.py` | 补契约解析用例（关闭 → `RV_CONTRACT_DISABLED`） |
| `meta/tests/test_purchase_return_contract.py` | 补 `return_delivery` 启用 + lint 断言 |

### 7.3 已存在、无需新建

- 类型：`RE` / `RET`（`init_sales_config_seed.py`）、`RETURN`（`v222`）、`RCV_SALES_RETURN`（`v304`）；
- 编号：`SO_RET`（`v120`）、`SRR`（`v304`）；
- 库存事务：`RETURN_IN`（`v222._do_return_in_type`）；
- 规则：`shipment_line_to_return_in_txn`（`v222`）、R-RET-1~10。

---

## 8. 数据迁移

**本规格不新增表 / 列，原则上无 schema 迁移。**

仅当权限表需要预置 `sales_order:create_return` 时，加一条幂等迁移（v306）：

```python
PERMISSION = ('sales_order:create_return', 'sales_order', 'create_return',
              '从原销售订单生成退货订单')
# 幂等：按 code 判存在；rollback 删除该权限行与角色绑定
```

若 action 注册已能自动派生权限，则跳过迁移，并在发布说明标注。

---

## 9. 测试计划

| 层 | 用例 | 断言 |
|---|---|---|
| 单元 | 建单复制价格 | 退货行 `unit_price` / `tax_rate_percent` / `net_amount` / `tax_amount` / `gross_amount` 与原行口径一致，`qty` 为退货量 |
| 单元 | 折扣符号翻转 | 退货行 `header_discount_amount > 0`、`header_surcharge_amount < 0`，`net_amount` 相应减少 |
| 单元 | 计划行自动创建 | 每行一条 `schedule_kind='delivery'`、`promised_qty=qty`、`status='confirmed'` |
| 单元 | R-RET-5 | 原单 draft → `RET_ORIGIN_STATUS_INVALID` |
| 单元 | R-RET-7 | 物料不一致 → 拒绝 |
| 单元 | R-RET-8 | 累计退货超原行 qty → 拒绝 |
| 单元 | 原因必填 | `return_reason` 为空 → `RV_REASON_REQUIRED` |
| 契约 | lint | `lint_reverse_policies() == []`；`resolve_reverse_contract('shipment_line','sales_return')` 返回启用契约 |
| 契约 | 关闭守卫 | monkeypatch 契约 `enabled=false` → 发运确认抛 `RV_CONTRACT_DISABLED` |
| 集成 | mode=shipment | 退货订单 → 退货交货 → 发运确认写 `RETURN_IN`，收货物料库存 +qty |
| 集成 | mode=receipt | 发运确认 `inventory_mode='deferred'` 且不写事务；收货过账写 `RETURN_IN` |
| 集成 | 贷项 | `create_credit_from_return_shipment` 金额取退货订单行，累计不超已开票（R-RET-10） |
| 回归 | 采购退货 | `test_purchase_return*`、`test_purchase_return_write_path` 全绿 |
| 回归 | 销售退货收货 | `test_sales_return_receipt.py` 全绿（含红冲） |
| 回归 | 退货发运 | `test_shipment_return_doc_flow.py` AC-19/AC-20 全绿 |

执行入口：`python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_return_order.py`（禁 pytest 直跑）。

---

## 10. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 退货交货改契约解析后，存量退货交货单方向判断变化 | 类别只做一致性守卫；退货类别但契约未启用 → `RV_CONTRACT_DISABLED`（与收货侧同口径，不做静默回落） |
| 价格复制与折扣分摊口径不一致 | 行净额/税额只走 `compute_line_amounts(sign=-1)`；分摊额按 qty 比例单点计算并翻转符号（D2/D3），抬头合计只走 `recompute_order` |
| 建单与守卫规则重复实现 | action 只做前置可读校验，最终以 `crud_create` 触发的 R-RET 守卫为准，禁止第二套累计算术 |
| 双路径入库切换 | 只允许改控制参数，不改代码；切换前置检查在途退货单 |
| `return_delivery` 启用导致 lint 失败 | 先补 `source_doc_type` / `txn_type`，再改 `enabled`；CI 跑 `lint_reverse_policies` |

回滚：

- 契约：`return_delivery.enabled` 改回 `false`（YAML，无需迁移）；
- action：注销注册项即可，存量退货订单不受影响；
- 权限：迁移 `rollback` 删权限行（仅当新增了迁移）。

---

## 11. 验收标准

1. 从一张 `confirmed` 原销售订单可一键生成退货订单：价格复制正确、计划行齐全、取号 `SR-` 前缀；
2. 退货订单可直接发起退货交货（`shipment.pick` 传退货订单 `order_id`），无需手工建计划行；
3. `mode=shipment` 与 `mode=receipt` 两种模式下库存只在一条路径增加，无重复入库；
4. 退货贷项金额与退货订单行一致，R-RET-10 累计校验生效；
5. `lint_reverse_policies()` 通过，`return_delivery` 为启用契约；
6. 采购退货 / 销售退货收货 / 退货发运三组回归全绿。

---

## 12. 暂不做（后续单独立项）

- RMA 审批流与退货授权单；
- 换货（return + replacement）与补发；
- 退货物流费用（运费、关税）与退款结算；
- 跨组织退货与公司间退货；
- 把 `return_order` 平台化为真正的订单契约（需扩展 lint 的 `posting: none` 语义）。

---

## 13. 实施任务（文件级，按序执行）

### T1 新建建单模块

新建 `meta/services/sales_order_return_actions.py`：

| 函数 | 职责 |
|---|---|
| `create_sales_return_handler(params, ctx=None)` | action 入口；取号在事务外，`bo_framework.execute` 建头/行/计划行（行金额由拦截器重算） |
| `_load_source_order(ds, source_order_id)` | 校验原单存在、`status ∈ {confirmed, closed}`、`document_type.document_category != 'return'` |
| `_resolve_type_id(ds, level, code)` | `type_definitions` 查 `RE`（header）/ `RET`（line），缺失抛 `RETURN_TYPE_MISSING` |
| `_build_return_line(source_line, qty, unit_price, price_override, reason, plant_location_id)` | 纯函数：产出 `line_data`（复制 item/uom/tax、翻转分摊额、`compute_line_amounts(sign=-1)`） |
| `_allocate_schedule_no(seq)` | `'%04d' % seq` |

校验顺序按 §4.3，但 R-RET-8 累计量不重算（D6）。

### T2 注册 action

`meta/services/bo_action_registrations.py`：新增

```python
registry.register(
    'sales_order.create_return', sales_order_create_return_handler,
    governance='audit', object_type='sales_order', category='business',
    permission_required='sales_order:create', requires_auth=True,
    idempotent=False)
```

### T3 启用 `return_delivery` 契约

`meta/seeds/reverse_policy.yaml`：

- `return_delivery` 增加 `doc_type: sales_return`、`source_doc_type: sales_return_order`、`txn_type: RETURN_IN`，`enabled: true`；
- `return_order` 保持 `enabled: false`，注释写明「订单段无库存事务，lint 需 `posting: none` 语义，启用单独立项」；
- 文件头注释「本期只装配 return_receipt」改为「本期装配 return_receipt + return_delivery」。

### T4 `shipment_service` 契约驱动

`meta/services/shipment_service.py`：

| 改动点 | 内容 |
|---|---|
| 新增 `_return_delivery_contract(self)` | `resolve_reverse_contract('shipment_line', 'sales_return')`；`None` 时返回 `None` |
| `_is_return_shipment()` | 类别一致性判定保留；判定为退货但 `_return_delivery_contract()` 为 `None` → 抛 `ShipmentError(..., rule='RV_CONTRACT_DISABLED')` |
| 过账 | `txn_type` 取契约 `txn_type`（默认 `RETURN_IN`）、方向取契约 `direction == 'inbound'`、边规则取 `edge.rule`；常量仅作契约字段缺失兜底 |
| 旧路径 | 不新增 `document_category` 分支；`REVERSE_MODE_PARAM` 保持收货侧开关 |

### T5 测试

| 文件 | 用例 |
|---|---|
| `meta/tests/test_sales_return_order.py`（新建） | 价格复制、折扣/附加费符号翻转、净额/税额/含税额、计划行字段、`price_override=false` 忽略入参价、退货原因必填、原单类型为 return 被拒、物料不一致被拒（用假 `ds` + monkeypatch `bo_framework.execute`，断言 payload） |
| `meta/tests/test_shipment_return_doc_flow.py` | 新增：monkeypatch `resolve_reverse_contract` 返回 `None` → `RV_CONTRACT_DISABLED`；既有 AC-19/AC-20 保持绿 |
| `meta/tests/test_purchase_return_contract.py` | 新增 `return_delivery` 断言：`lint_reverse_policies()` 通过、`resolve('shipment_line','sales_return')` 返回启用契约、字段齐全 |

### T6 回归与提交

```
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_return_order.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_shipment_return_doc_flow.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_purchase_return_contract.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_return_receipt.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_order_guard.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_order_header_discount.py
```

全绿后在 worktree 内提交，提交后用 `git log --oneline -1` 验证。
