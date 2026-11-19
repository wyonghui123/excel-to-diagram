# 服务退货：不走退货单 / 退货交货，红字票据足够（销售 ↔ 采购对称）

> 版本：v1.0 · 2026-11-19 · 状态：已实施（单测全绿）
> 前置：`docs/specs/spec-sales-return-order-2026-11-19.md`（实物退货四段链路）
> 关联：`meta/seeds/reverse_policy.yaml`（`return_order` / `return_delivery`）、`docs/specs/spec-vendor-invoice-*.md` §10.1（收货单双语义）

---

## 0. 实现契约摘要

```
实物退货 = 退货订单 → 退货交货 → 退货收货 → 红字发票     （四段，已实现）
服务退货 = 红字票据（贷项 / 借项调整）                    （无物流段、无库存事务）
服务判定 = items.item_type = 'service'                    （唯一口径，禁看 line_type.code）
销售侧   = customer_invoice.create_credit_from_invoice     （按原发票行开贷项，含剩余可贷额度校验）
采购侧   = vendor_invoice.reverse / create_adjustment(decrease)（红字采购贷项）
混合单   = 只退实物行；服务行不进退货单，走红字或工单返工
现状缺口 = create_return / create_vendor_return 均未区分服务行 → 会造出假物流段
```

**一句话**：服务没有实物可退，退货单（RE）/ 退货交货（RETURN）/ 退货收货（RCV_RETURN）三段对它都是空壳；金额纠正的唯一载体是红字票据。因此服务退货**不建退货单**，只开红字。

### 0.1 已定决策

| # | 决策 | 理由 / 影响 |
|---|---|---|
| D1 | 不为服务退货新建 BO，也不启用 `return_order` 的服务分支 | 订单段本身无库存事务；`reverse_policy.return_order.enabled=false` 保持不变 |
| D2 | `sales_order.returnable_lines` 与 `create_return` 均按 `items.item_type='service'` 排除服务行 | 与 `sales_order_guard` W2-SVC / `sales_order_expand_service` E6 同一口径 |
| D3 | 纯服务订单（全部行都是服务）建退货单 → 直接拒绝 | 无实物可退，退货单无业务意义；红字贷项已足够 |
| D4 | 混合单允许建退货单，但**只为非服务行**建 `delivery` 计划行 | 修复 `sales_order_return_actions.py` 无条件 `schedule_kind='delivery'`（L347） |
| D5 | 采购侧 `receipt.create_vendor_return` 同样排除服务收货行 | 采购收货单承担「货物收货 / 服务验收」双语义，服务验收行不能走退运 |
| D6 | 服务退货金额只走红字票据，禁止写库存 / 序列号 / HU / 容器 | `receipt_service` 服务行本就不写库存（L2053-2058），退货链路必须同口径 |

---

## 1. 现状核查

### 1.1 销售侧

| 能力 | 载体 | 证据 |
|---|---|---|
| 服务行不排交期、不指定发货点 | `sales_order*_line` | `sales_order_expand_service.py` L333 / L368-371 / L390（`is_service` → `requested_date=None`、`plant_location_id=None`、落 `SVC`） |
| 服务确认走开票期次，不走交货 | `customer_invoice` | `customer_invoice_service.py` L237 / L550（期次 `schedule_kind='service'`） |
| 服务履约走工单 | `work_order` | `work_order_service.py` L1338（工单只能挂 `schedule_kind='service'`） |
| 贷项（红字） | `customer_invoice` | `customer_invoice_service.py` L71 `DOCUMENT_CATEGORY_CREDIT_MEMO`、L133 `customer_invoice_to_credit_memo`、L783 `create_credit_from_invoice`、L870 `create_credit_from_return_shipment` |
| 计划行类型枚举 | `sales_order_schedule` | `sales_order_guard_service.py` L251 `SCHEDULE_KINDS = ('delivery','billing','service')` |

**缺陷（销售）**

1. `create_return_handler` 不判服务行：任何 confirmed/closed 订单行都能进退货单（`sales_order_return_actions.py` L249-289）。
2. 退货行**无条件**建 `schedule_kind='delivery'` 计划行（L342-352）。服务行因此获得一条 delivery 计划，随后可被 `shipment` 选中 → 产生一条假出/入库。
3. `returnable_lines_handler` 不排除服务行、也不返回 `is_service`（L396-427），前端弹窗无法置灰。

### 1.2 采购侧（与销售侧对称）

| 能力 | 载体 | 证据 |
|---|---|---|
| 收货单双语义：货物收货 / 服务验收 | `receipt` | `receipt_service.py` L2053-2058（`schedule_kind='service'` 不写库存）、L2622（收货行只允许挂 delivery / service 计划行） |
| 服务采购匹配走 2-way（订单 + 发票，不要求验收入库） | `vendor_invoice` | `vendor_invoice_match_service.py` L573-597 `_service_two_way` |
| 红字类别 | `vendor_invoice` | `vendor_invoice.yaml` L157-180（`invoice / prepayment / credit_memo / debit_memo / cancellation / adjustment`） |
| 红冲生成红字贷项 | `vendor_invoice.reverse` | `bo_action_registrations.py` L2250；`vendor_invoice_match_service.py` L2264-2337 `create_red_document`（方向必须相反，金额镜像取反） |
| 正向调整（增加 / 减少） | `vendor_invoice.create_adjustment` | `bo_action_registrations.py` L2272；`vendor_invoice_match_service.py` L2338+ |
| 收货红冲（撤销验收） | `receipt.reverse` | `bo_action_registrations.py` L1338 |
| 采购退货建单 | `receipt.create_vendor_return` | `receipt_actions.py` L151-347 |

**缺陷（采购）**

1. `receipt_actions.py` L39 `SCHEDULE_KINDS = ('delivery','service')` 用于 `create_from_schedule`（服务验收确实需要，**不改**）；但 `create_vendor_return_handler` 从 `receipt_lines` 取源行时**没有排除服务行**（L176-203）。
2. 退货采购单计划行**无条件** `schedule_kind='delivery'`（L292-303），而 `receipt_service` 只在 `schedule_kind='service'` 时跳过库存（L2056）→ 服务行的退货会写出**真实出库分录**（假库存）。
3. 退货采购单行 `service_acceptance_required=False` 写死（L279），进一步掩盖服务属性。

> 结论：**采购侧完全同理**——服务采购退货不需要退货采购单 + 退货收货，红字采购贷项（`credit_memo` / `adjustment decrease`）就是唯一正确载体；现有代码缺陷形态也与销售侧一一对应。

---

## 2. 决策矩阵

| 场景 | 销售侧动作 | 采购侧动作 | 建退货单？ | 红字？ | 库存事务 |
|---|---|---|---|---|---|
| 未开票、未履约 | 取消订单行 / 关闭计划行 | 取消 PO 行 / 关闭计划行 | 否 | 无 | 无 |
| 已开票、服务未确认 | `create_credit_from_invoice` | `vendor_invoice.reverse` 或 `create_adjustment(decrease)` | 否 | 是 | 无 |
| 已确认服务、未开票 | 不适用（销售侧确认即开票期次） | `receipt.reverse` 撤销验收 | 否 | 无 | 无 |
| 已开票、部分服务已确认 | 贷项 + 期次红冲 | 调整单（按行 decrease） | 否 | 是 | 无 |
| 实物 + 服务混合单 | 只对实物行 `create_return` | 只对货物收货行 `create_vendor_return` | 是（仅实物行） | 实物走贷项，服务走红字 | 仅实物行 |
| 纯服务订单 | 拒绝建退货单 | 拒绝建退货单 | 否 | 是 | 无 |
| 返工 / 重做 | 工单（`schedule_kind='service'`） | 工单 / 服务合同变更 | 否 | 无 | 无 |

---

## 3. 规则

### 3.1 销售侧（S-RET）

| # | 规则 | 错误码 |
|---|---|---|
| S-RET-20 | 服务行判定唯一口径 = `items.item_type='service'`；不得复制 `line_type.code='SVC'` 作第二真源 | — |
| S-RET-21 | `sales_order.returnable_lines` 返回 `is_service` 并置 `returnable_qty=0`（前端灰行，不可勾选） | — |
| S-RET-22 | `sales_order.create_return` 收到服务行 → 整单拒绝（fail-closed，不做静默跳过） | `RET_SERVICE_LINE` |
| S-RET-23 | 未指定 `lines` 时，若可退行全部为服务行 → 拒绝 | `RET_NO_GOODS_LINE` |
| S-RET-24 | 计划行只对非服务行创建；服务行即便保留在退货单中也**不得**建 `delivery` 计划行 | `RET_SCHEDULE_SERVICE_LINE` |
| S-RET-25 | 第二道防线：`shipment_service` 继续只认 `schedule_kind='delivery'`，服务行无 delivery 计划即无法发运 | `DN_SCHEDULE_INVALID`（既有） |

### 3.2 采购侧（P-RET）

| # | 规则 | 错误码 |
|---|---|---|
| P-RET-10 | `create_from_schedule` 保留 `delivery + service`（服务验收需要），**不收窄** `SCHEDULE_KINDS` | — |
| P-RET-11 | `receipt.create_vendor_return` 源行（`receipt_lines`）排除 `items.item_type='service'`；全为服务行 → 拒绝 | `RET_SERVICE_LINE` |
| P-RET-12 | 退货采购单计划行只允许 `schedule_kind='delivery'`，且物料必须非服务 | `RET_SCHEDULE_SERVICE_LINE` |
| P-RET-13 | 服务采购退货只走 `vendor_invoice.reverse` / `create_adjustment(decrease)`；不建退货 PO、不建退货收货 | — |
| P-RET-14 | `_post_receipt_inventory` 的跳过条件补 `item_type='service'` 兜底（不只依赖计划行 kind） | — |

### 3.3 公共

- 错误码统一新增两个：`RET_SERVICE_LINE`、`RET_NO_GOODS_LINE`；`RET_SCHEDULE_SERVICE_LINE` 为防御性断言。
- 红字额度沿用既有校验：销售 `INVOICE_CREDIT_EXCEEDED` / `INVOICE_CREDIT_AMOUNT_INVALID`；采购 `VI_*` 系列。

---

## 4. 与既有契约的关系

| 契约 / 机制 | 服务退货是否经过 | 说明 |
|---|---|---|
| `reverse_policy.return_delivery` | **否** | 服务行没有 delivery 计划，不进入发运 |
| `reverse_policy.return_order` | **否**（保持 `enabled:false`） | 订单段无库存事务；服务退货连订单段都不建 |
| `reverse_policy.return_receipt` | 销售：否；采购：否 | 销售服务确认走开票期次；采购撤销验收走 `receipt.reverse`（单票红冲，不是退货收货） |
| `customer_invoice_to_credit_memo` | **是**（销售唯一路径） | `create_credit_from_invoice` 已按原发票行开贷项 |
| `vendor_invoice` 红字边（C 档 red_ink_edge） | **是**（采购唯一路径） | `create_red_document` / `create_adjustment` 写红字冲减边 |

---

## 5. 测试计划

| 编号 | 用例 | 断言 |
|---|---|---|
| T1 | 纯服务销售订单调用 `create_return` | 返回 `RET_NO_GOODS_LINE`，无 RE 单、无计划行 |
| T2 | 混合单只选实物行 | 成功；计划行数 = 实物行数；无服务行 delivery 计划 |
| T3 | 混合单显式传入服务行 | 返回 `RET_SERVICE_LINE`，事务整体回滚 |
| T4 | `returnable_lines` 对服务行 | `is_service=true`、`returnable_qty=0` |
| T5 | 纯服务采购收货行调用 `create_vendor_return` | `plan_vendor_return_lines` 返回 `RET_SERVICE_LINE` |
| T6 | 混合采购收货行 | 只保留货物行，服务行被排除 |
| T7 | 服务行采购退货走 `vendor_invoice.reverse` | 生成红字贷项，`net_amount` 取反，无库存事务 |
| T8 | 库存兜底 | 代码断言（`test doubles` 无 `items.item_type` 列，生产库生效） |

回归范围（已有测试，不改断言）：`test_sales_return_order.py`、`test_shipment_return_doc_flow.py`、`test_sales_return_receipt.py`、`test_receipt_service.py`、`test_receipt_reversal.py`、`test_vendor_invoice_reversal_platform.py`、`test_vendor_invoice_adjustment.py`、`test_customer_invoice_service.py`。

---

## 6. 非目标

- 不新建服务退货 BO、不做 RMA / 服务工单退单。
- 不改红字引擎、不改 `reverse_policy.yaml` 的启用状态。
- 不改前端退货弹窗的交互结构（仅增加服务行灰显与不可勾选）。
- 不做跨期的服务退款分摊（贷项按发票行额度校验已覆盖）。

---

## 7. 实施清单（待批准后执行）

| # | 文件 | 改动 |
|---|---|---|
| 1 | `meta/services/sales_order_return_actions.py` | `returnable_lines` 增 `is_service` 并归零可退量；`create_return` 加 S-RET-22/23/24 |
| 2 | `meta/services/receipt_actions.py` | `create_vendor_return` 排除服务行，加 P-RET-11/12 |
| 3 | `meta/services/receipt_service.py` | `_post_receipt_inventory` 补 `item_type='service'` 兜底 |
| 4 | `src/components/business/SalesReturn/ReturnOrderDialog.vue` | 服务行灰显、不可勾选 |
| 5 | `meta/tests/...` | 已加 6 条用例（销售 3 条 + 采购 3 条） |

> 当前状态：**已按清单实施**。验证：`test_sales_return_order.py` 16 passed、`test_receipt_service.py` 33 passed、关联回归 6 个文件 157 passed。
