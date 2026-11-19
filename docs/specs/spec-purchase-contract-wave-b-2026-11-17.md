# 采购合同 Wave B 细化方案（价格阶梯 / 请购直连合同 / 期次计划 / 预付款与里程碑）

版本：v1.0（2026-11-17）
父 Spec：[spec-purchase-contract-object-model-2026-11-16.md](./spec-purchase-contract-object-model-2026-11-16.md)（v1.5，Wave A 已实施）
状态：已实施（阶段 9~12 全部完成）

---

## 0. 范围与继承

### 0.1 本 Spec 覆盖

| # | 能力 | Wave A 结论 | 本 Spec 决策 |
|---|---|---|---|
| 1 | 价格阶梯（Price Breaks） | §17.3 已有 `rate_tables.rate_records.qty_from/qty_to`，但合同行无入口 | 合同行挂 `rate_table_id`，释放/取价按数量档位解析 |
| 2 | 请购直连合同 | §17.5 仅有请购→PO 转单，无协议寻源 | 转单时按参数自动寻源，写 `contract_id` / `contract_line_id` |
| 3 | 期次计划 | §4.2 已设计字段、§7.2 已有 G-PC-10，未落对象 | 新建 `purchase_contract_schedule` + G-PC-10 实现 |
| 4 | 预付款 / 里程碑付款落发票 | §18.1：四类款项不放合同层 | 合同期次驱动生成**采购发票草稿**（新增预付款类型） |

### 0.2 继承的不变量（不得违反）

- **A8**：合同价只是 PO 行默认价，PO 确认时按既有链路重新取价/快照——本 Spec **不加价格硬锁**。
- **A15 / A18**：合同不建 billing plan / payment plan；付款事实在发票与付款域。
- **§17.6 #5**：定价/付款不新增"锁价"类守卫规则；本 Spec 仅新增 1 条数据有效性规则 **C-PC-18**，以及把已声明的 **G-PC-10** 落地。
- **契约单一真源**：所有金额仍走 `compute_line_amounts()` / `preview_line_values()`；列口径真源 `currency.decimal_places`。

### 0.3 迁移编号

Wave A 末位迁移 `v290`，本 Spec 使用 `v291` ~ `v294`。每个迁移都必须同步 YAML + 重新生成 `meta/schemas/generated_schema.sql`（schema-drift 门禁）。

---

## 1. 价格阶梯（Price Breaks）

### 1.1 决策

1. **不新建阶梯表**：复用 `rate_tables` / `rate_records`（`qty_from` / `qty_to` / `rate` 已存在），阶梯口径沿用控制参数 `price_break_cumulative`（累计量 vs 单行量）。
2. 合同行新增可选列 `rate_table_id`：为空 ⇒ 行为与 Wave A 完全一致；非空 ⇒ 该行的阶梯价来源。
3. 阶梯只作用于 **数量型行**（`measure='quantity'`）；价值型行填 `rate_table_id` 直接拒绝（C-PC-18）。
4. 价格仍是"默认价"：PO 行可覆盖，不触发任何硬锁（A8）。
5. 不引入 SAP `STFKZ=B`（分段累进），维持 §17.3 的 OQ-10 结论。

### 1.2 数据模型

| 对象 | 变更 | 说明 |
|---|---|---|
| `purchase_contract_line` | 新增 `rate_table_id`（integer，nullable，value_help → `rate_table`） | 行级阶梯价表；与 `unit_price` 并存，`price_source` 区分来源 |
| `rate_tables` / `rate_records` | 不改 | 档位字段 `qty_from` / `qty_to` / `rate`；`qty_to` 为空表示无上限 |
| `purchase_contract_yaml` | 字段加 `ui.widget: value_help`，`semantics.filterable: false` | 只读展示表名/编码 |

档位有效性（C-PC-18，行写时校验）：
- `rate_table.status='active'`，且其币种（若有）与合同币种一致；
- 档位按 `qty_from` 升序：`qty_from ≥ 0`、`qty_to > qty_from`、相邻档 `prev.qty_to = next.qty_from`（允许首档 0 起、末档 `qty_to` 为空）；
- 档位不得重叠；`rate ≥ 0`；
- 违反时抛 `C-PC-18`，`field_name='rate_table_id'`。

### 1.3 取价与默认价

| 触点 | 文件 | 变更 |
|---|---|---|
| 合同行取价 | `meta/services/purchase_contract_price_action.py` | 接受可选 `qty`（默认 `contract_qty`）：命中阶梯时按档取价并写 `unit_price` / `price_source='rate_table'`；无 `rate_table_id` 时走现有链路 |
| 档位解析 | `meta/services/purchase_pricing_service.py` | 新增纯函数 `tier_unit_price(ds, rate_table_id, qty) -> float \| None`：按 `price_break_cumulative` 决定口径，返回命中档 `rate`；无命中返回 `None` |
| PO 行默认价 | `meta/services/purchase_contract_guard_service.py::line_defaults` | 合同行有 `rate_table_id` 且入参 `qty` 非空、`unit_price` 为空时，用 `tier_unit_price` 填默认价；手工价不覆盖 |
| 文档 | 父 Spec §17.3 | 增补"合同行 `rate_table_id` 为阶梯入口" |

> 说明：`_ContractLinePricingAdapter` 已把 `contract_qty` 映射为 `qty`；本 Spec 不改变其 `_resolve` 链，只在阶梯命中时短路到 `tier_unit_price`。

### 1.4 验收

- [ ] 行无 `rate_table_id` ⇒ 行为与 Wave A 完全一致（回归 guard 54 例全绿）。
- [ ] 档位 [0,100)=>10、[100,∞)=>9：`price_line(qty=50)` 写 10；`qty=150` 写 9。
- [ ] `price_break_cumulative=true` 时按累计已释放量 + 本次量取档。
- [ ] 档位重叠/缺档/非升序 ⇒ C-PC-18 拦截；价值型行填 `rate_table_id` ⇒ C-PC-18 拦截。
- [ ] PO 行释放时 `unit_price` 为空 ⇒ 带出对应档价；已填 ⇒ 不覆盖。

---

## 2. 请购直连合同（Requisition → Contract Auto-Sourcing）

### 2.1 决策

1. 落点是**转单时刻**（`purchase_order.create_from_requisition`），不新增请购状态、不加请购表列。
2. 新增控制参数 `pc_req_autosource_mode`：`off`（默认）/ `auto`。`off` 时转单行为与现状完全一致。
3. `auto` 时：匹配到合同的请购行写 `contract_line_id`；若全部匹配行同属一个合同 ⇒ 头写 `contract_id`；供应商 / 币种 / 付款条款缺省从该合同头带出（显式入参优先）。
4. 多合同混排（不同合同）⇒ **不写头 `contract_id`**，仅写行级 `contract_line_id`，供应商仍要求人工指定（保持 G-PC-3 单供应商口径）。
5. 转单后仍走采购合同拦截器：G-PC-1~16 / 默认值 / 释放边全部生效——不复制第二套校验。

### 2.2 匹配算法（新服务 `meta/services/requisition_contract_sourcing.py`）

```
match_lines(ds, req, req_lines, header) -> [{line_id, contract_id, contract_line_id, unit_price}]
```

逐行过滤合同行（JOIN `purchase_contracts` + `purchase_contract_lines`）：

| 条件 | 口径 |
|---|---|
| 状态 | 合同 `status='active'`；合同行 `status='active'` |
| 有效期 | `need_date` 落在 `[line.effective_from \|\| contract.effective_from, line.effective_to \|\| contract.effective_to]` |
| 物料 / 单位 | `item_id` 相等且非空；`uom_id` 相等且非空（与 G-PC-15/16 同口径） |
| 余量（数量型） | `remaining_qty ≥ req.qty`（`remaining_qty` 走 `v_doc_flow_consumed_qty`，池 `purchase_contract`） |
| 余量（价值型） | `remaining_amount ≥ req.qty × line.unit_price`（池 `v_doc_flow_consumed_amount`） |
| 组织 | 合同 `purchase_org_id` = 转单 `purchase_org_id` |
| 供应商 | 头已指定供应商时，合同 `supplier_party_id` 必须相等 |

排序：`effective_to` 升序 → 命中档价升序 → `id` 升序，取第一条。无命中返回空（保留人工处理）。

### 2.3 代码触点

| 文件 | 变更 |
|---|---|
| `meta/services/requisition_po_conversion.py::_build_header` | 进入现有"缺 supplier 即报错"之前调用 `match_lines`（mode=auto）；单合同时补 `contract_id` + 供应商/币种/付款条款缺省；多合同时不补头 |
| 同文件 `::_build_line` | 命中行的 `contract_line_id` 写入；`unit_price` 由 0 改为命中价（档价或合同行价），其余金额仍由拦截器回写 |
| `meta/services/requisition_contract_sourcing.py` | 新增；纯查询 + 参数读取，不写库 |
| `meta/services/bo_action_registrations.py` | `purchase_order.create_from_requisition` 增加可选入参 `autosource`（布尔，缺省读参数），`input_schema` 同步 |

### 2.4 参数种子（v292）

| code | domain | value_type | target_bo | default | 说明 |
|---|---|---|---|---|---|
| `pc_req_autosource_mode` | procurement | enum(`off`,`auto`) | `purchase_contract` | `off` | 请购转单自动寻源合同 |

### 2.5 行为矩阵

| 场景 | off | auto |
|---|---|---|
| 无匹配 | 现状（人工写 PO） | 与 off 相同 |
| 单合同全行命中 | 不引用 | 头 `contract_id` + 行 `contract_line_id` + 供应商带入 |
| 多合同命中 | 不引用 | 仅行级引用；头无 `contract_id`；供应商须显式 |
| 合同余量不足 / 过期 / 单位不符 | 不引用 | 该行不引用（其余行照常），返回 `skipped[{line_id, reason}]` |

### 2.6 验收

- [ ] mode=off ⇒ 转单结果与现状逐字段一致（现有转单用例全绿）。
- [ ] mode=auto：单合同命中 ⇒ 头/行引用正确，合同供应商/币种缺省生效，显式值优先。
- [ ] 多合同命中 ⇒ 头无 `contract_id`，行引用各自正确，缺 supplier 时仍报 `INVALID_ARGUMENT`。
- [ ] 单位/物料不符不命中（与 G-PC-15/16 同口径）。
- [ ] 转单成功后合同释放边被写入（doc_flow 池 `purchase_contract`），余量减少。
- [ ] 请求幂等：同一请购重复转单仍受既有重复转单保护，不产生二次释放。

---

## 3. 期次计划（`purchase_contract_schedule`）

### 3.1 对象定义（对父 Spec §4.2 的增量）

| 列 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | ✔ | 主键 |
| `contract_line_id` | integer | ✔ | 引用合同行（N:1）；行状态 `cancelled/closed` 不可排期 |
| `period_from` | date | ✔ | 期次开始；`period_to ≥ period_from` |
| `period_to` | date |  | 期次结束 |
| `planned_qty` | float |  | 数量型行的计划量；与 `ratio_percent` **恰填一个** |
| `ratio_percent` | float |  | 比例（0,100]；期次金额 = 比例 × 行 `net_amount`（不落列） |
| `milestone_type` | string |  | `advance` / `milestone` / `final`；驱动 §4 发票类型 |
| `status` | string | ✔ | `planned` → `invoiced` →（`cancelled`）；默认 `planned` |
| `invoice_id` | integer |  | 生成发票后回写，作幂等键 |
| `created_at` / `updated_at` | datetime | ✔ | 审计 |

索引：`uq_purchase_contract_schedule_period(contract_line_id, period_from)`；`idx_purchase_contract_schedule_line(contract_line_id)`。
UI：`skip_auto_menu: true`，抽屉列表（镜像 `sales_contract_schedule`）。

### 3.2 校验（G-PC-10 落地）

`PurchaseContractGuardService.validate_schedule_write(data, old_data=None, is_create=True)`：

| 规则 | 条件 | 结果 |
|---|---|---|
| 行状态 | 合同行 `status ∈ {cancelled, closed}` | 拒绝（G-PC-10） |
| 二选一 | `planned_qty` 与 `ratio_percent` 同时为空或同时有值 | 拒绝 |
| 数量型 | `measure='quantity'`：`planned_qty > 0` | 否则拒绝；**允许**用 `ratio_percent` 表达 |
| 价值型 | `measure='value'`：**只允许** `ratio_percent`，填 `planned_qty` 即拒绝 | 避免价值合同误用数量 |
| 比例范围 | `0 < ratio_percent ≤ 100` | 否则拒绝 |
| 行合计（数量） | Σ 非取消期次 `planned_qty` ≤ `contract_qty + ε` | 超出拒绝 |
| 行合计（比例） | Σ 非取消期次 `ratio_percent` ≤ `100 + ε` | 超出拒绝 |
| 日期 | `period_to` 非空且 `< period_from`；期次超出合同行有效期 | 拒绝 |

拦截器：`PurchaseContractGuardInterceptor` 的受管对象追加 `purchase_contract_schedule`（create/update/delete 三个动作统一走 `validate_schedule_write`；delete 无额外限制）。

### 3.3 上下游

- **不下发 PO**：`purchase_order_schedule` 仍是收货/服务确认唯一挂载点（父 Spec §17.2）。
- 不建 doc_flow 边：期次是承诺节奏，不消耗释放池。
- `status='invoiced'` 只能由 §4 动作推进；手工改为 `invoiced` 时若 `invoice_id` 为空 ⇒ 拒绝（G-PC-10）。
- 期次金额一律派生：`ratio_percent/100 × line.net_amount` 或 `planned_qty × line.unit_price`，不落库。

### 3.4 迁移与注册（v293）

- 建表 `purchase_contract_schedules` + 上述索引；
- 新增 `meta/schemas/purchase_contract_schedule.yaml`（含 `relations.purchase_contract_schedule_to_line`）；
- 权限由启动时 `permission_sync` 自动生成（`purchase_contract_schedule:create/read/update/delete`），菜单因 `skip_auto_menu` 不生成，挂合同行详情页子表。

### 3.5 验收

- [ ] 数量型行：`planned_qty` 与 `ratio_percent` 互斥；Σ 超出合同量/100% 被拒。
- [ ] 价值型行：填 `planned_qty` 被拒，`ratio_percent` 正常。
- [ ] 已取消行不可新增期次；`period_to < period_from` 被拒。
- [ ] 同 `(contract_line_id, period_from)` 重复插入触发唯一约束并由拦截器转成友好错误。
- [ ] 手工置 `invoiced` 且无 `invoice_id` 被拒。

---

## 4. 预付款 / 里程碑付款落发票

### 4.1 决策

1. 合同层**不建付款计划对象**（A15/A18 不变）；期次只表达"承诺 + 里程碑类型"。
2. 付款事实落**采购发票**：新增头类型 `VENDOR_PREPAYMENT`；里程碑/尾款用标准 `VENDOR_INVOICE`。
3. 合同动作 `purchase_contract.generate_invoice` 由期次生成**草稿发票**；审批、过账、付款核销全部复用发票域既有能力。
4. 不做预付冲抵（发票域 `prepayment applied` 后续 Wave），本期只保证"期次 → 发票"可追溯、不重复。

### 4.2 数据模型（v294）

| 对象 | 变更 |
|---|---|
| `type_definitions` | 新增 `VENDOR_PREPAYMENT`：`scope_bo='vendor_invoice'`、`level='header'`、`document_category='prepayment'`、`document_role='invoice'`、`direction=1`、`sequence='VPI'`、`is_default=0` |
| `vendor_invoices` | 新增 `contract_id`（integer，nullable） |
| `vendor_invoice_lines` | 新增 `contract_line_id`（integer，nullable）、`contract_schedule_id`（integer，nullable） |
| 序列 | 新增 `VPI`：`VPI-{DATE:yyyymm}-{SEQ:5}` |

### 4.3 动作 `purchase_contract.generate_invoice`

注册：`meta/services/bo_action_registrations.py`（`object_type='purchase_contract'`、`operation_type='action'`、`permission_required='purchase_contract:invoice'`、`governance='audit'`、`requires_auth=True`、`idempotent=True`）。

| 项 | 规则 |
|---|---|
| 入参 | `schedule_id`（必填）、`invoice_date`（可选，默认今天）、`dry_run`（可选） |
| 前置 | 合同 `status='active'`；期次 `status='planned'`；`milestone_type ∈ {advance, milestone, final}` |
| 幂等 | `schedule.invoice_id` 非空 ⇒ 直接返回该发票（`code='ALREADY_INVOICED'`） |
| 类型映射 | `advance` ⇒ `VENDOR_PREPAYMENT`；其余 ⇒ 默认 `VENDOR_INVOICE` |
| 金额 | `ratio_percent/100 × line.net_amount`；无比例时 `planned_qty × line.unit_price`；`preview_line_values()` 按合同币种精度舍入 |
| 发票头 | 供应商 / 币种 / `org_id` / `purchase_org_id` / 法人 / 付款条款取合同头；`contract_id` 写头；`settlement_mode='supplier_invoice'` |
| 发票行 | `item_id` / `description` / `uom_id` / `unit_price` 取合同行；写 `contract_line_id` + `contract_schedule_id`；税额按发票域既有规则重算（不读合同税额，A20） |
| 回写 | 单事务内 `schedule.status='invoiced'`、`schedule.invoice_id=<id>`；任一步失败整体回滚 |
| 审批 | 发票创建后走既有 `vendor_invoice` 审批接线（父 Spec D5 同款）；动作本身不推进合同状态 |
| dry_run | 只返回将生成的类型与金额，不落库 |

### 4.4 边界（明确不做）

- 不做预付款冲抵 / 核销（无 payment 对象，后续 Wave）。
- 不做质保金（Retainage）：父 Spec §17.7 维持"PO/发票域"结论。
- 不做合同级付款计划对象（A15/A18）。
- 不把合同税额作为开票依据（A20）。

### 4.5 验收

- [ ] `advance` 期次生成 `VENDOR_PREPAYMENT` 草稿，金额 = 比例 × 行净额（按币种精度）。
- [ ] `milestone`/`final` 生成标准 `VENDOR_INVOICE`。
- [ ] 同一期次重复调用返回同一 `invoice_id`，不产生第二张发票。
- [ ] 合同非 `active` / 期次非 `planned` / 缺 `milestone_type` ⇒ 明确错误码，不落库。
- [ ] 发票头 `contract_id`、行 `contract_line_id` / `contract_schedule_id` 全部可回查。
- [ ] `dry_run` 不产生任何写操作。

---

## 5. 代码触点总表

| 层 | 文件 | 变更 |
|---|---|---|
| Schema | `meta/schemas/purchase_contract_line.yaml` | `rate_table_id` |
| Schema | `meta/schemas/purchase_contract_schedule.yaml` | 新建 BO |
| Schema | `meta/schemas/vendor_invoice.yaml` / `vendor_invoice_line.yaml` | `contract_id` / `contract_line_id` / `contract_schedule_id` |
| 生成物 | `meta/schemas/generated_schema.sql` | `sync_schema --generate` 重生成 |
| 迁移 | `v291` ~ `v294` | 见 §1.2 / §2.4 / §3.4 / §4.2 |
| 守卫 | `purchase_contract_guard_service.py` | C-PC-18、G-PC-10、`line_defaults` 档价、`validate_schedule_write` |
| 拦截器 | `purchase_contract_guard_interceptor.py` | 受管对象加 `purchase_contract_schedule` |
| 取价 | `purchase_contract_price_action.py` / `purchase_pricing_service.py` | `qty` 入参、`tier_unit_price` |
| 转单 | `requisition_po_conversion.py` + 新 `requisition_contract_sourcing.py` | 自动寻源 |
| 动作 | `purchase_contract_price_action.py`（扩展）+ 新 `purchase_contract_invoice_action.py` | `generate_invoice` |
| 注册 | `bo_action_registrations.py` | 新动作 + 转单入参 |
| 审批/权限 | `approval_task_service.py` / permission_sync | 无需新增（复用发票审批与自动权限） |

---

## 6. 测试矩阵

| 文件 | 用例数 | 覆盖 |
|---|---|---|
| `meta/tests/test_purchase_contract_price_break.py`（新） | 8 | 档位边界、累计口径、C-PC-18 四种非法、`price_line(qty)`、`line_defaults` 档价 |
| `meta/tests/test_requisition_contract_sourcing.py`（新） | 10 | off/auto、单/多合同、余量/过期/单位/物料不符、供应商缺省与显式优先、释放边与余量 |
| `meta/tests/test_purchase_contract_schedule.py`（新） | 10 | G-PC-10 全分支、唯一约束、价值型拒绝、取消行、`invoiced` 保护 |
| `meta/tests/test_purchase_contract_prepayment.py`（新） | 8 | 三种里程碑、幂等、非 active、金额精度、dry_run、引用回查 |
| 回归 | 既有 | guard 54、doc_flow 5、PO guard 39、SC guard 39、requisition 转单、vendor invoice 全量 |

运行口径：`python d:\filework\test.py --root d:\filework\w12w14-worktree --file <path>`（禁 pytest）。

---

## 7. 实施阶段

### 阶段 9：价格阶梯（v291）

- [x] 9.1 YAML `rate_table_id` + `sync_schema --generate`
- [x] 9.2 v291 迁移（加列 + 索引）
- [x] 9.3 `tier_unit_price` + `price_line(qty)` + `line_defaults` 档价
- [x] 9.4 C-PC-18 校验 + 8 例测试 + 回归

### 阶段 10：请购直连合同（v292）

- [x] 10.1 `pc_req_autosource_mode` 种子（v292）
- [x] 10.2 `requisition_contract_sourcing.py` 匹配服务
- [x] 10.3 转单 `_build_header` / `_build_line` 接线 + 动作入参
- [x] 10.4 10 例测试 + 转单回归

### 阶段 11：期次计划（v293）

- [x] 11.1 BO YAML + v293 建表 + 索引
- [x] 11.2 `validate_schedule_write`（G-PC-10）+ 拦截器受管对象
- [x] 11.3 行详情子表接线 + 权限同步验证
- [x] 11.4 10 例测试 + 回归

### 阶段 12：预付款 / 里程碑发票（v294）

- [x] 12.1 `VENDOR_PREPAYMENT` 类型 + `VPI` 序列 + 三列（v294）
- [x] 12.2 `generate_invoice` 动作 + 注册
- [x] 12.3 发票审批/过账回归
- [x] 12.4 8 例测试 + 全量回归 + Spec 回写 + commit

实施补充（阶段 12）：

- `vendor_invoices.document_category` 的 CHECK 原不含 `prepayment`；v294 按 SQLite
  官方 12 步在迁移内重建表（保留数据 / 索引），并把 `prepayment` 加入 YAML 枚举，
  `generated_schema.sql` 同步。
- 发票域最小接线：`line_source_policy.prepayment = [manual]`；匹配服务对
  `prepayment` 跳过量价匹配与 doc_flow 消耗边；外部供应商发票号校验豁免。

每阶段关闸：`test.py` 全绿 + `sync_schema` 无漂移 + `git status` 干净 + 提交信息带阶段号。

---

## 8. 明确不做

| 项 | 原因 |
|---|---|
| SAP 分段累进（`STFKZ=B` / `scale_type`） | OQ-10，父 Spec §17.3 维持 |
| 价格不可覆盖 / 价格上限（`price_overridable` / `price_limit`） | OQ-11，A8 维持"默认价"语义 |
| 合同级付款计划对象 | A15 / A18；发票与付款域承载 |
| 预付款冲抵 / 核销 | 无 payment 对象；后续 Wave |
| 质保金 Retainage | 父 Spec §17.7：PO / 发票域 |
| 统一汇率换算 | 未定位入口；维持快照语义 |
| 请购状态机 / 请购表新增列 | 自动寻源在转单时刻完成，零侵入 |
