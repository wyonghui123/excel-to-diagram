# 销售退货收货复用 receipt 对象（中期方案）

> 版本：v1.1 · 2026-11-18 · 状态：待评审
> 依据：`docs/specs/spec-receipt-object-model-2026-11-01.md`、`docs/specs/spec-reversal-platform-2026-11-06.md` §11/§12 D6
> 对标：Oracle Fusion（Return Order → Receiving，source=RMA）、NetSuite（RA → Item Receipt）、Epicor（RMA Receipt → RMA Disposition）、SAP（LR → 651/PGR）
>
> v1.1 变更：新增 §3.5「逆向的两类语义（冲销 / 退货）」与 §3.6「逆向契约」，规则族由 R-SR 更名为 R-RV；
> 明确“红字默认具备、退货需声明”的判定原则，并把 §5.2 改为契约装配而非来源分支。

---

## 0. 决策摘要

| 项 | 结论 |
|---|---|
| 退货收货载体 | **复用 `receipt` + `receipt_line`**，来源 `source_doc_type='sales_return'` |
| 退货运输载体 | 保持 `shipment`（`document_category=return`），只承载“在途”，不再过账库存 |
| 库存事实 | 统一 `inventory_transaction`，退货收货过账 `RETURN_IN`（category=receipt, direction=in） |
| 方向真源 | **契约显式 `direction`**；`source_doc_type` 只决定装配哪个契约实例，不推导方向 |
| 逆向语义 | **冲销（红字）= 边的反向，默认具备；退货 = 边的新建，需声明**（§3.5） |
| 新增列 | **1 列**：`sales_order_line.return_reason`（收货单 / 收货行零新增列） |
| 新增对象 | **0 个**（只加一个收货单类型 + 一个序列） |
| 退货原因 | **落退货订单行**（`return_reason`）；收货单头 `reason_code` 仅展示，不覆盖 |
| 上线方式 | 控制参数 `sales_return_receipt_mode`（`shipment` 默认 / `receipt` 新），可回退 |

---

## 1. 背景与目标

### 1.1 现状

退货链路已存在两段：

- 退货订单：`sales_order`（`document_category=return`）+ `reference_line_id` + R-RET-1~9；
- 退货发运：`shipment`（`document_category=return`）→ 发运确认时直接过账 `RETURN_IN`（v222，池 `inventory_return`）。

问题：**发运确认即入库**，缺少“在途 → 到货 → 收货”的分段。客户刚寄出，库存已增加；也无法记录“仓库实收多少、少了多少”。

### 1.2 目标

1. 退货发运只承载在途事实，**不写库存**；
2. 仓库收货时用 `receipt` 记账，过账 `RETURN_IN`；
3. 复用现有收货单的批次/序列/货位/拒收能力，不新建对象；
4. 与行业主流一致（Fusion/NetSuite/Epicor 均为“退货收货复用收货对象”）。

### 1.3 非目标

- 不做退货检验单与处置单（`disposition`）—— 见 §11；
- 不改退货订单的 R-RET 规则；
- 不做退货收货的审批流（沿用 `document_profile` 现状）；
- 不改贷项凭证链路；
- **跨组织退货（收货库位 ≠ 发运库位）本期不定义**，后续单独评估。

---

## 2. 现状资产盘点（复用依据）

| 资产 | 位置 | 复用方式 |
|---|---|---|
| `receipt.source_doc_type` 枚举已含 `sales_return` | `meta/schemas/receipt.yaml` L184-L213 | 直接启用（当前无实现分支） |
| `receipt.received_from_party_id` | `receipt.yaml` L259 | 存退货客户；`supplier_party_id` 置空 |
| `receipt.reason_code` | `receipt.yaml` L272 | 存退货原因（可选） |
| `receipt_line.schedule_id` 已 `nullable: true` | `receipt_line.yaml` L121-L127 | 销售退货来源留空，**无需改表** |
| `receipt_line.source_line_id / order_id / order_line_id` | `receipt_line.yaml` L175-L249 | `source_line_id` = 退货发运行；后两者回填原销售订单 |
| `receipt_line.qty_received / qty_rejected / rejection_reason_code` | `receipt_line.yaml` L302-L347 | 实收/短收/拒收原样复用 |
| `inventory_transaction_types.RETURN_IN` | v222 | category=receipt、direction=in，直接复用 |
| 边规则 `receipt_line_to_inventory_txn` | `receipt_service.py` L74 | 收货行 → 库存事务（attach），直接复用 |
| 红冲 `inventory_reverse_by_event` | `receipt.yaml` doc_effect L717-L726 | 按 `receipt:{id}:post` 事件键回退，直接复用 |

---

## 3. 方向与类型矩阵

`receipt` 的 `document_category` 只有 standard / return / red，而 `return` 在收货单上已被占用为“采购退货出库”。因此销售退货必须走 **standard + source=sales_return**；**方向由契约声明给出**，不由 `document_category` 或 `source_doc_type` 推导（§3.5）。

| source_doc_type | document_category | 方向 | 库存类型 | 边规则 |
|---|---|---|---|---|
| `purchase_order` | standard | in | `RCV_PO` | `receipt_line_to_inventory_txn` |
| `transfer_order` | standard | in | 现状 | 现状 |
| `work_order` | standard | in | 现状 | 现状 |
| `unordered` | standard | in | 现状 | 现状 |
| —（采购退货） | **return** | out | `RETURN_TO_VENDOR` | `receipt_line_to_return_out_txn` |
| **`sales_return`** | **standard** | **in** | **`RETURN_IN`** | **`receipt_line_to_inventory_txn`** |
| —（红冲） | red | — | 反向冲销 | `inventory_reverse_by_event` |

> **硬约束**：`source_doc_type='sales_return'` 时，`document_category` 必须为 `standard`。若为 `return`，现有分支会走“退供应商出库”，方向反转。

---

## 3.5 逆向的两类语义：冲销（默认）与退货（声明）

### 3.5.1 判定原则

**新单据的全部业务输入能否从蓝字推导？**

- **能** → 冲销（红字）：平台的默认能力，**0 条 BO 级声明**；
- **不能** → 退货：**1 份 BO 契约 + N 条段间 `doc_flow_rule`**。

| 输入 | 红字 | 退货 | 可否推导 |
|---|---|---|---|
| 参与方 | 继承蓝字 | 可继承或不同 | 红字 ✅ / 退货 ❌ |
| 价格 | 继承蓝字 | 可重定价（退货费/折旧） | 红字 ✅ / 退货 ❌ |
| 数量上限 | 蓝字已过账 − 已冲销 | 需选基准：原单 / 已发运 / 已开票 / 已收货 | 红字 ✅ / 退货 ❌（**基准是业务决策**） |
| 方向 | 恒为蓝字反向 | 显式声明 | 红字 ✅ / 退货 ❌ |
| 可否无源 | 否（必须挂原单） | 是（`unordered`） | 红字 ✅ / 退货 ❌ |

### 3.5.2 两种边语义（同一张 `doc_flow_edges`）

| | 红字 | 退货 |
|---|---|---|
| 边 | **反向边**（`reverses_edge_id` 指向原边） | **新建正向边** |
| `edge_kind` | `red_ink` / `reversal` | `normal` / `counter` |
| 声明量 | 0 条 BO 级 + 策略（是否允许部分、是否取号、原因必填） | 1 份契约 + 段间规则 |
| 库存 | 冲销原事务（`reversal_of_transaction_id`） | 独立过账新事务 |

### 3.5.3 红字“默认具备”的三个前置条件（**自动检测，不需声明**）

1. 该 BO 有 posting（库存事务或会计分录）；
2. 该 BO 已注册 `doc_flow`（没有边就无从冲销）；
3. 该 BO 有原单引用/唯一业务键。

三者纳入 `gen_capability_matrix` 的 `reversible` 行：缺项报缺口，**禁止静默降级**。有 posting 但未注册 doc_flow 的 BO，红字属“看似可用、实际无处落”，必须由矩阵暴露。

### 3.5.4 红字仍需要的策略（非 BO 级，不放进 `reverse_policy`）

| 策略 | 层级 | 取值 |
|---|---|---|
| 是否允许部分冲销 | 全局 | 是 / 否 |
| 红字是否取新号 | 文档策略 | `own` / `suffix` / `none` |
| 原因是否必填 | 类别级 | 按 `document_category=red` 统一 |
| 是否需审批 | 文档策略 | 走既有 `document_profile` |

> 红字的“默认具备”不等于无治理：原单锁（防并发双冲）、幂等键、下游已消耗校验必须由平台统一实现——这正说明它不该 per-BO 声明。

---

## 3.6 逆向契约（`reverse_policy`）字段

本期**只实例化 `mode=return`**；`mode=reversal` 的字段先定义并纳入 lint 校验，不新增独立引擎（红字沿用现状）。

| 字段 | 取值 | 本期 return 实例 |
|---|---|---|
| `mode` | `return` / `reversal` | `return` |
| `role` | `return_order` / `return_delivery` / `return_receipt` / `vendor_return` | 每段各一个 |
| `direction` | `inbound` / `outbound` / `reverse` | `return_receipt` → `inbound` |
| `reference.required` | `true` / `false` | `true`（无单退货后续放开） |
| `reference.line_field` / `header_field` | 列名 | `source_line_id` / — |
| `limit.source` | `reference_line.qty` / `posted_qty` / `invoiced_qty` / `received_qty` | `shipment_line.qty` |
| `posting` | `independent` / `compensating` | `independent` |
| `numbering` | `own` / `suffix` / `none` | `own`（`SRR`） |
| `idempotency` | `repeatable` / `one_shot` | `repeatable` |
| `edge.kind` | `normal` / `counter` / `red_ink` / `reversal` | `normal` |
| `reason.field` / `required_when` | 列名 / 条件 | `sales_order_line.return_reason` / `category=return` |

**装配约定**：服务通过 `resolve_reverse_contract(bo)` 读取契约，**禁止出现 `if source_doc_type == 'sales_return'` 这类实例分支**（可验证判据见 T13）。

---

## 4. 规则（R-RV 家族，本期实例化 mode=return）

规则族按**逆向契约**命名（R-RV），`sales_return` 只是它的一个装配实例；不得为每个来源新增一套规则编号。新增规则由 `receipt_guard_service` 强制，编号顺延 R-RC 之后。

| 编号 | 规则 | 失败文案要点 |
|---|---|---|
| **R-RV-0** | 仅当 `sales_return_receipt_mode='receipt'` 时允许 `source_doc_type='sales_return'`；否则拒绝建单 | 当前模式不支持销售退货收货 |
| **R-RV-1** | `source_doc_type='sales_return'` ⇒ `document_category='standard'`、`schedule_id IS NULL`、`source_line_id` 必填 | 销售退货收货不得挂采购计划行 |
| **R-RV-2** | `source_line_id` 必须指向 `shipment_line`，且其所属 `shipment.document_category='return'`、`status='posted'` | 退货发运行不存在或未发运 |
| **R-RV-3** | `receipt_line.item_id / uom_id` 必须与退货发运行一致 | 物料/单位不一致 |
| **R-RV-4** | `receipt.received_from_party_id` 必须等于原销售订单客户 | 收货客户与原单不一致 |
| **R-RV-5** | 同一 `source_line_id` 累计实收（含本单）≤ 退货发运行 `qty`；容差取控制参数，默认 0 | 超收 |
| **R-RV-6** | 一张收货单内 `source_doc_type` 必须唯一（禁止 PO/TO/SR 混单） | 同一收货单混用来源类型 |
| **R-RV-7** | 过账写 `RETURN_IN`，`source_doc_type='receipt'`、`source_event_key='receipt:{id}:post'`、`source_line_id=receipt_line.id` | —（保证幂等与红冲可定位） |
| **R-RV-8** | 批次/序列：若退货发运行有批次或序列，收货必须落同一批次/序列；无序列商品走无序列路径 | 批次/序列与原发运不符 |
| **R-RV-9** | `qty_rejected > 0` 时 `rejection_reason_code`、`rejection_disposition` 必填（沿用 R-RC-3 语义） | 拒收缺原因/处置 |
| **R-RV-10** | 收货不落金额（沿用 D-RC-9）；posted 后数量/批次/序列不可改（沿用 R-RC-6） | — |
| **R-RV-11** | 销售退货收货**不得**触发 `recompute_purchase_fulfillment` / `recompute_schedule_returned` | — |
| **R-RV-12** | 库存状态本期固定 `unrestricted`；“待检”需后续处置流程，不在本期 | — |
| **R-RV-13** | 退货订单（`document_category=return`）每行 `return_reason` 必填；为空时拒绝发运确认 | 退货原因为空 |
| **R-RV-14** | 收货单头 `reason_code` 不得覆盖订单行 `return_reason`；头为空时前端只读展示订单行值 | — |

**通用性映射**（每条规则的判定输入取自契约字段，不取自业务名）：

| 规则 | 契约字段 |
|---|---|
| R-RV-0 | `enabled` |
| R-RV-1 | `reference.required` + `category.expected` |
| R-RV-2 | `reference.line_field` |
| R-RV-4 | `consistency[]` |
| R-RV-5 | `limit.source` |
| R-RV-6 | `single_source` |
| R-RV-7 / R-RV-10 | `posting` + `txn_type` |
| R-RV-8 | `uom` / `lot` 继承策略 |
| R-RV-11 | `projections.exclude` |
| R-RV-13 | `reason.required_when` |

实现约定：`sales_return` **只出现在契约实例（`reverse_policy.yaml`）里**，不出现在规则代码中。

### 4.1 超收口径（避免双计）

- `mode='shipment'`（旧）：发运确认已过账，收货侧拒绝建单（R-RV-0）；
- `mode='receipt'`（新）：发运确认不过账，累计口径 = 本来源 `receipt_line.qty_received` 之和；
- **切换时点存在已过账的在途单**：这类退货发运行不再允许收货（其库存已由旧路径记账）；判定方式 = 该 `shipment_line` 已存在 `RETURN_IN` 事务即视为已入库。

---

## 5. 过账与 doc_flow

### 5.1 shipment 侧改动

`shipment_service.confirm_ship`（退货分支）：

```
if mode == 'shipment':
    过账 RETURN_IN + 写 shipment_line_to_return_in_txn 边   # 现状，保留
else:
    仅置状态为 posted（在途），不写库存、不写边
```

### 5.2 receipt 侧改动（契约装配，非来源分支）

`receipt_service.post` 判定来源后，从契约解析器取实例，**不写死 `sales_return` 分支**：

```
contract = resolve_reverse_contract('receipt_line', source_doc_type)
if contract:                                   # mode=return 的实例
    txns = self._post_receipt_inventory(header, checked, contract.txn_type)
    self._write_receipt_inbound_edges(checked, txns, INBOUND_EDGE_RULE)
```

- `contract` 为空 → 走原有来源分支（PO / TO / WO / unordered），行为不变；
- `txn_type` 由契约 `direction` 映射（本期 `inbound` → `RETURN_IN`），**代码不写业务名**；
- 不调用 `recompute_schedule_returned` / `recompute_purchase_fulfillment`（R-RV-11）；
- 序列登记复用 `_register_receipt_serials`，来源改为发运序列。

### 5.3 doc_flow 池

| 边 | 池 | 说明 |
|---|---|---|
| `shipment_line_to_return_in_txn` | `inventory_return` | 仅 `mode='shipment'` 使用 |
| `receipt_line_to_inventory_txn` | `inventory_receipt` | `mode='receipt'` 使用，**无需新建规则** |

上发货行与收货行之间**不建边**，用 `receipt_line.source_line_id` 直接聚合；理由：避免同一 `inventory_return` 池被两条规则重复消耗。

---

## 6. 迁移 v304

新增 `meta/migrations/v304__sales_return_receipt.py`，幂等、先查后插：

1. `type_definitions` 新增：
   - `code=RCV_SALES_RETURN`、`name=销售退货收货`、`scope_bo='receipt'`、`level='header'`、`document_category='standard'`
2. `number_sequences` 新增 `SRR`（前缀 `SRR`），绑定上述类型
3. `control_params` 新增 `sales_return_receipt_mode='shipment'`（默认保持现状，验证后切换）
4. `meta/seeds/reverse_policy.yaml` 新增三个契约实例（`return_order` / `return_delivery` /
   `return_receipt`），启动时加载并 lint 校验；`mode=reversal` 仅登记字段、**不启用装配**
5. `sales_order_line.return_reason`：新增列（TEXT，nullable，幂等守卫）；同步修改
   `meta/schemas/sales_order_line.yaml` 并执行 `python -m meta.tools.sync_schema --generate`
   重生成 `generated_schema.sql`
6. 其余字段**无需 DDL**：`schedule_id` 已 nullable，`source_line_id` / `order_id` /
   `order_line_id` / `received_from_party_id` / `reason_code` 均已存在
7. `verify`：类型/序列/参数存在且唯一；`sales_return` 枚举未被移除；`return_reason` 列存在；
   三个契约实例通过 lint
8. `rollback`：删除类型绑定与序列（若无单据引用）；参数改回 `shipment`；
   `return_reason` 列保留（清空值，不删列，避免 SQLite 重建风险）

> 迁移不修改 `shipment_line_to_return_in_txn` 规则状态；是否过账由控制参数在服务层决定，避免“规则停用”造成存量单据不可回放。

---

## 7. 接口与前端

| 位置 | 改动 |
|---|---|
| 收货单列表 | 增加“来源类型”列与筛选（PO / TO / WO / 无单 / 销售退货） |
| 新建入口 | 退货发运单详情增加“生成收货单”动作（预填来源、客户、行、批次/序列） |
| 收货单详情 | 显示原退货订单号、原销售订单号、客户、**退货原因（只读，取退货订单行）**；`document_category` 显示为“销售退货收货”（由 source 映射，不改枚举） |
| 权限 | 复用 `receipt:create` / `receipt:post`，不新增权限码 |
| 单据类型 | 新建收货单时可选 `RCV_SALES_RETURN`，选中后来源锁定为 `sales_return` |

---

## 8. 验收用例

| # | 场景 | 预期 |
|---|---|---|
| T1 | mode=receipt，退货发运 10 件，收货 10 件 | 生成 `RETURN_IN` 事务；`source_doc_type='receipt'`；库存 +10 |
| T2 | 收货 12 件（发运 10） | 拒绝，R-RV-5 |
| T3 | 同一收货单混入 PO 行与退货行 | 拒绝，R-RV-6 |
| T4 | 收货客户与原销售订单客户不一致 | 拒绝，R-RV-4 |
| T5 | 收货单红冲 | 库存回退、边补偿、状态 reversed |
| T6 | mode=shipment 时建销售退货收货单 | 拒绝，R-RV-0 |
| T7 | 切换 mode 前已过账的退货发运行 | 再次收货被拒（已存在 RETURN_IN） |
| T8 | 发运确认（mode=receipt） | 不发库存事务、不发边，状态为 posted |
| T9 | 批次/序列商品部分退回 | 批次/序列与发运一致；不一致拒绝 |
| T10 | 退货发运行未过账（draft） | 拒绝，R-RV-2 |
| T11 | 退货订单行 `return_reason` 为空 | 发运确认被拒，R-RV-13 |
| T12 | 收货单头填写了与订单行不同的原因 | 头值不覆盖订单行；详情仍显示订单行原因，R-RV-14 |
| T13 | **通用性判据**：新增一种逆向单据（如退货调拨）只加契约与类型 | 不改 `receipt_service` / `shipment_service` 分支即可装配 |

回归：`test_receipt_*`、`test_shipment_return_doc_flow.py`、`test_purchase_return*` 全绿。

---

## 9. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 双过账（发运与收货各记一次） | 库存虚增 | 控制参数单点决定；R-RV-0/5 + 已过账判定 |
| receipt 变成双参与方对象 | 采购报表把客户当供应商 | `supplier_party_id` 置空、用 `received_from_party_id`；报表按 source 分流 |
| 采购投影误触发 | 采购履约被污染 | R-RV-11 + `projections.enabled_when` 排除 sales_return |
| `document_category` 语义错位 | 用户看到“标准收货” | 前端按 source 映射显示名，不改枚举 |
| 切换时点在途单据 | 新旧路径并存 | 以“是否已存在 RETURN_IN”判定，不按时间切 |
| 红冲规则漏列 | 红冲不回退库存 | 红冲已按 `receipt:{id}:post` 事件键回退，与规则无关；补一条回归用例 |
| 退货无“检验”段 | 不合格品直接入可用库存 | 本期明确入 unrestricted；检验与处置见 §11 |
| 红字双表达（单据级 `reversal_of_*` 与边级 `reverses_edge_id`） | “单一事实”不成立，长期漂移 | 红字收敛单独立项：**边为唯一事实**，单据字段降级为导航；本期不改 |
| 红字前置条件未检测 | 有 posting 无 `doc_flow` 的 BO“看似可用、实际无处落” | `gen_capability_matrix` 增 `reversible` 行，lint 报缺口 |

---

## 10. 实施顺序

1. **v304 迁移**（类型 / 序列 / 参数 / 契约实例 / `return_reason` 列）；
2. `resolve_reverse_contract` 解析器 + `reverse_policy` lint（字段存在、`direction` 必填、`limit.source` 合法）；
3. `receipt_guard_service` 补 R-RV-0~14（读契约参数，不读业务名）；
4. `receipt_service.post` 按契约装配；
5. `shipment_service` 退货分支按模式分流；
6. 前端来源筛选与“生成收货单”动作；
7. 用例 T1-T13 + 回归；
8. 切换 `sales_return_receipt_mode='receipt'`（需在测试库验证 T7 后执行）。

---

## 11. 后续（不属于本期）

- **红字收敛（独立里程碑）**：把单据级 `reversal_of_*` 降级为导航字段，**边为唯一事实**；
  补原单锁（防并发双冲）、幂等键、下游已消耗校验；存量数据“边优先、字段兜底 + 双源告警”过渡；
- **退货检验与处置**：Epicor 的 `RMA Receipt → RMA Disposition` 两段式，建议新增独立“退货处置单”（或库存调整单），而不是在收货行加枚举；
- **待检库存**：SAP 用 653/655 入冻结/QM 库存，我们可用 `inventory_transaction.stock_status=inspection`，需配套处置动作；
- **退货审批**：NetSuite 的 RA 授权审批，可挂 `document_profile` 状态机；
- **无单退货**：`source_doc_type='unordered'` 已有，退货侧可后续对齐。

---

## 12. 已定事项与暂缓事项

### 12.1 已定

1. **退货原因落退货订单行**（`sales_order_line.return_reason`），退货订单发运前必填；
   收货单头 `reason_code` 仅展示，不覆盖、不替代；
2. 部分收货 + 剩余不再退：按 `qty_rejected` 记录，**不自动关闭**退货发运行，由人工结案。

### 12.2 暂缓（本期不做）

- **跨组织退货**（收货库位 ≠ 发运库位）：后续单独评估，可能引入调拨单衔接；
- 退货检验与处置单、待检库存、退货收货审批：见 §11。
