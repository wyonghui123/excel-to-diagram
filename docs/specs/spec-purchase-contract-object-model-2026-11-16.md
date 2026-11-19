# 采购合同对象模型 Spec（Purchase Contract Object Model）

> 版本：v1.5 草案 ｜ 日期：2026-11-16 ｜ 状态：待评审（未写任何代码 / 迁移）
> v1.5：Fusion / SAP 双产品对照（§18）：确认付款四类款项落点、BPA 数量价格分段 + 累计口径 + 价格可覆盖/上限、SAP 阶梯类型（整量取档 / 分段累进）、合同税额只作快照。
> v1.4：计费计划 / 付款计划 / 定价 / 合同金额计算专项（§17）：确认平台**无采购计费计划与独立付款计划对象**，金额唯一内核 `compute_line_amounts`，取价复用 `PurchasePricingService._resolve`；新增行 `price_source`。
> v1.3：Oracle Fusion 深挖（§16.9）：补额度四件套、冻结开关、至少一行校验、法律合同与可执行协议边界。
> v1.2：深挖类型 / 行类型 / 规则模型 / 控制参数 / 服务合同（§4.1~§4.4、§7.3、§8、§16.8）。
> v1.1：补头部产品对标（SAP S/4HANA / Oracle Fusion / D365 / Coupa / Ariba / Infor LN），§12 六个 TBD 全部给出建议与依据，见 §16。
> 目标：与 [spec-sales-contract-object-model-2026-11-15.md](./spec-sales-contract-object-model-2026-11-15.md)（v1.15，已全量落地）**逐面对称**，差异只保留采购语义必然项。
> 上游契约：`spec-purchase-order-object-model-2026-11-01.md`（R-PO-0~18 / §6 审批 / §12 doc_flow）
> 平台基线：`document:` 六件套（G13）、`doc_flow_rule`（v215）、`v_doc_flow_consumed_qty/amount`、`type_definitions.scope_bo`（T-D20）、通用审批引擎（v178 + D5 销售合同接线）、`REVERSAL_PROFILES`
> 证据等级：`C` = 代码已核实；`P` = 采购域既有实现；`S` = SAP 对标；`D` = 本 Spec 决策

---

## 实现契约摘要（≤50 行，实现期只读本节）

- 新对象 3 个：`purchase_contract`(purchase_contracts) / `purchase_contract_line`(purchase_contract_lines) / `purchase_contract_schedule`(purchase_contract_schedules)。
- 复用零新机制：`document:` 六件套、`doc_flow_rule` + 新池常量 `POOL_PURCHASE_CONTRACT='purchase_contract'`、`type_definitions.scope_bo='purchase_contract'`、审批引擎、审计、逆向豁免。
- 接线：`purchase_orders.contract_id` + `purchase_order_lines.contract_line_id`（均 nullable，**不改 PO 既有行为**）。
- 法人：头含 nullable `purchase_legal_entity_id`（默认由 `purchase_org_id` 派生，非空时 G-PC-4 校验一致）。
- 规则编号：`C-PC-1~16`（头/行不变量，守卫服务）与 `G-PC-1~14`（跨对象引用，PO 侧拦截器）；与 `C-R*`/`G-*` 一一对应。
- 状态机：`draft → active → closed / terminated`（四态，无 submitted 中间态，与销售合同一致）；`closed → active` 受控重开（余量>0 + 原因 + 重走审批），`terminated` 为终态；审批命中时 `approval_status=pending` 且 `status` 回落 `draft`，写成功后建待办。
- 审批：BO YAML `approval: {table: purchase_contracts, amount_fields: [net_amount, gross_amount]}`；策略 `PC_APPROVAL_DEFAULT`；参数 `pc_approval_threshold`。
- doc_flow 规则：`purchase_contract_line_release`，`purchase_contract_line.contract_qty → purchase_order_line.qty`，`pool=purchase_contract`，`head_fk_field=order_id`，`display_fields=["line_no"]`。
- 控制参数（domain=`procurement`，target_bo=`purchase_contract`）：`pc_approval_threshold`(decimal,0)、`pc_over_release_mode`(enum,warn)；复用 `approval_enabled` / `price_break_cumulative` / `receipt_over_tolerance_percent`，合同侧不消费后两者。
- 类型体系：头 `PC`（standard）+ 行 `PCL_STD`（material）/ `PCL_SVC`（service）；行类型解析复用 `LineTypeResolver(scope_bo='purchase_contract')`（物料组→行类型，回落 `default_type_id`），不写新解析器。
- 参数快照：`pc_over_release_mode` 在激活时快照到合同头 `over_release_mode`，PO 侧读快照而非实时参数（防历史行为漂移）。
- 额度与冻结：头 `amount_limit`（Wave C）+ 头 `min_release_amount` + 行 `contract_amount` + 派生已释放额（Fusion 四件套）；`is_frozen` 布尔做修改锁，**不新增状态**，到期用 `effective_to` 派生。
- 计费 / 付款：**不新建** billing plan / payment plan 对象；合同只带 `payment_term_id`，到期日由 `PaymentTermScheduleService` 在**发票**生成时铺成 `vendor_invoice_schedule`；合同期次只表达承诺节奏、不落金额（§17.1~§17.2）。
- 定价：合同行 `unit_price` 走 `PurchasePricingService._resolve()` 解析链（agreement → quotation → rate_table → last_po → standard_cost → manual），只落 `price_source` 不落 `price_trace`；取价结果仍只作 PO 默认价（A8 不变）。
- 金额计算：唯一内核 `compute_line_amounts()`（net/tax/gross）+ `preview_line_values()`（按 `currency.decimal_places` 与 `tax_code.rounding`）；头金额按币种精度上卷；期次金额 = `ratio_percent × 行净额` 派生不落列。
- Fusion / SAP 对照（§18）：**付款条款与付款计划分离**（预付款 → 发票 Prepayment；进度款 → PO 计划；质保金 → PO 行 Retainage）；价格分段按数量且需区分「整量取档 / 分段累进」；合同税额快照仅供审批展示，开票以发票为准。
- 权限码（单段式）：`purchase_contract:create|read|update|delete|approve|reject`。
- 迁移：v286 建表 / v287 外键 / v288 类型编号参数 / v289 doc_flow / v290 审批列+策略+权限 / v291 期次表。
- 服务：`purchase_contract_guard_service.py` / `purchase_contract_guard_interceptor.py` / `purchase_contract_approval_decision.py`；注册 `purchase_contract.approve|.reject`。
- 测试：`meta/tests/test_purchase_contract_guard.py` + 扩 `test_document_approval.py` / `test_bo_action_contracts.py` / `test_permission_coverage`。

---

## 0. 结论先行

### 0.1 一句话结论

采购合同**不复用** `purchase_order`，而是新建 `purchase_contract` 头 / `purchase_contract_line` 行两张事实表，结构与销售合同**逐面对称**（同四态、同审批口径、同 doc_flow 释放模型、同 C-R*/G-* 规则分层），只把「客户/销售组织」换成「供应商/采购组织」、把释放目标换成 `purchase_order_line.qty`；`purchase_orders` / `purchase_order_lines` 仅各加一个 nullable 外键完成接线，**零新增机制、零回归**。

### 0.2 采纳 / 不采纳

| # | 结论 | 对称来源 | 本 Spec 落点 | 证据 |
|---|---|---|---|---|
| A1 | 合同是独立对象（独立编号 / 独立审批 / 独立终止 / 独立有效期） | 销售合同 A1（Infor LN） | §3.1 | P |
| A2 | 下游执行单据叫 release；累计 release ≤ 合同总量，差额为余量 | 销售合同 A2 | §6 | P |
| A3 | 余量**不落缓存列**，由 doc_flow 边聚合推导 | 销售合同 A3 / 平台视图 | §6.4 | C |
| A4 | 合同行直接作消耗源，PO 行作目标，池 = `purchase_contract` | 销售合同 A4 + v215 行级范式 | §6.1 | C |
| A5 | PO 挂合同用两个 nullable 外键（头 `contract_id` / 行 `contract_line_id`） | 销售合同 A5（`v278` 同款） | §3.4 | C/P |
| A6 | 类型落 `scope_bo='purchase_contract'`，编号走独立序列 `PC` | 销售合同 A6 + v280 | §4 | C |
| A7 | 合同**不声明逆向**：不产生库存/财务事实，终止 ≠ 冲销 | 销售合同 A7 | §5.3 | C |
| A8 | 合同价只作 PO 单价默认值（快照在 PO 确认时冻结），合同侧不做定价引擎 | 销售合同 A8 + PO R-PO-7 | §3.2 | P |
| A9 | 期次计划后置 Wave B，不阻塞 Wave A | 销售合同 A9 | §3.3 / §9 | D |
| A10 | 四态 `draft → active → closed / terminated`，不并入 PO 的五态 | 销售合同 A10 | §5 | C |
| A11 | 行参照状态（未/部分/全部释放）由 doc_flow 推导 | 销售合同 A11 | §3.2 / §6.4 | C |
| A12 | 不引入独立条款层 / 法务签署层（合并为单一商务对象） | 销售合同 A12 | §12 OQ-6 | D |
| A13 | 额度四件套：头 `amount_limit`、头 `min_release_amount`、行 `contract_amount`、派生已释放额 | Fusion BPA/CPA `Amount Limit / Minimum Release Amount / Amount Agreed / Amount Released` | §3.1 / §7 | S |
| A14 | 「冻结」是布尔开关、「到期」是派生视图态，都不做第五/第六个状态 | Fusion `Frozen` 标志 + `Expired` 状态由进程推进 | §5.1 | S |
| A15 | 不新建计费计划 / 付款计划对象；付款到期日只在发票期次（`vendor_invoice_schedule`）落地 | 平台现状：计费计划仅销售订单侧（`sales_order_schedule.schedule_kind='billing'`），采购侧 `purchase_order_schedule` 仅 delivery / service；付款条件 → `payment_term` + `payment_term_line`（C） | §17.1~§17.2 | C |
| A16 | 合同取价复用 `PurchasePricingService._resolve()` 解析链，不写第二套定价；只落 `price_source` | v179 `purchase_pricing_determinations` + `purchase_pricing_service`（C） | §17.3 | C |
| A17 | 金额计算唯一内核 = `compute_line_amounts()`；头金额按 `currency.decimal_places` 上卷；期次金额派生不落列 | `sales_order_amount_service` L99-143 / `meta/core/rounding.py`（C） | §17.4 | C |
| A18 | 付款四类款项分层落地：条款在合同头、预付款在发票、进度款在 PO 计划、质保金在 PO 行；合同不建付款计划 | Fusion Prepayment / Progress Payment Schedule / Retainage；SAP F-47/F-48 + T052（S） | §17.2 / §18.1 | S |
| A19 | 价格分段按**数量**（非金额），且需区分「整量取档 / 分段累进」；价格可覆盖与价格上限成对配置 | Fusion BPA Price Break（Cumulative / Noncumulative）；SAP `STFKZ`（A 基 / B 至）（S） | §17.3 / §18.2 | S |
| A20 | 合同税额快照仅用于审批/展示，**不作为开票依据**；发票按开票日重算 | Fusion 税在 PO/发票；SAP `EKPO-MWSKZ` 在 MIRO 计算（S） | §17.4 / §18.3 | S |

**不采纳**

| # | 不采纳项 | 理由 |
|---|---|---|
| N1 | 在 `purchase_orders` 内建 blanket（同表 + release 子行） | 触发 `relationship.source_not_equal_target` 破例；且 PO 五态 + 合同四态会合成 9 值并集，污染已上线单据 |
| N2 | 复用 `requisition` 当采购合同 | PR 是「需求」，无有效期 / 承诺量 / 终止语义；混表会让 PR 生命周期与合同冲突 |
| N3 | 复用 `purchase_order` 的 `type_definitions` 作用域 | T-D20 以 `scope_bo`（表）为作用域，混作用域会导致权限/菜单/编号串号（与销售合同 N2 同因） |
| N4 | 合同头落 `released_qty` / `remaining_qty` 缓存列 | 违反对 doc_flow 单一事实源；销售合同已否决同款 |
| N5 | 合同侧独立采购定价引擎 | 采购定价已由 `purchase_pricing_determinations`（v179）负责；合同只提供默认价 |
| N6 | 合同自带收货 / 发票字段（deliver_to_location_id / 付款计划） | 合同不交货、不过账；地址与收货点属 PO / 收货单，合同只带付款条件与贸易条款。**已证实**：平台无采购计费计划，付款到期日在发票期次（§17.1） |

### 0.3 与销售合同的一致性承诺（评审口径）

> 「尽量与销售合同相对一致」定义为：**对象层数、状态数、审批机制、doc_flow 形态、规则编号分层、参数命名风格、权限码风格、迁移拆分粒度**九项全部同构；差异只允许出现在 §13 差异表列出的 8 项，且每项必须有采购语义理由。

---

## 1. 范围与非目标

### 1.1 范围（Wave A）

1. 新增 `purchase_contract` / `purchase_contract_line` 两张表与 BO YAML、守卫服务、拦截器、页面三态配置。
2. `purchase_orders.contract_id` + `purchase_order_lines.contract_line_id` 两个 nullable 外键。
3. `doc_flow_schema.POOL_PURCHASE_CONTRACT` + 规则 `purchase_contract_line_release`。
4. 审批接线：`approval_status` 列 + 策略 `PC_APPROVAL_DEFAULT` + 权限码 + 决策动作处理器。
5. 类型 / 编号 / 控制参数种子（`PC` / `PCL_STD` / `PCL_SVC` / `pc_approval_threshold` / `pc_over_release_mode`）。

### 1.2 非目标（明确不做）

- 期次计划（Wave B）、续签链之外的合同变更单（change order）。
- 计费计划 / 付款计划对象（平台无采购计费计划；付款到期日在发票期次，§17.1~§17.2）。
- 合同级价格协议 / 阶梯价（归 `rate_tables` + `purchase_pricing_determinations`；合同只复用取价解析链，§17.3）。
- 合同级收货计划下发（PO `purchase_order_schedule` 仍是收货唯一挂载点）。
- 文档型条款管理、电子签章、法务审批流（OQ-6）。
- 跨法人合同（一合同多 `purchase_legal_entity_id`）——Wave A 单法人。

---

## 2. 术语 / 上下游边界

```
需求侧                        承诺侧                        执行侧                       事实侧
requisition ──sourcing──▶ purchase_contract ──release──▶ purchase_order ──▶ receipt ──▶ vendor_invoice ──▶ 应付
(PR/IR 合一)              (本 Spec)                   (已有 v177)       (v186)        (v253~v275)      (后续波)
                                 ▲                                                                    │
                                 └──────────────── purchase_return (v227，退货回溯) ◀──────────────────┘
```

| 层 | 对象 | 角色 | 与合同的关系 |
|---|---|---|---|
| 上游 | `requisition` | 需求承诺（要什么/多少/何时/送到哪） | 不直接生成合同；`sourcing` 求值后由人工/规则转合同；合同**不**回写 PR 状态（同销售合同不回写订单） |
| 本层 | `purchase_contract` | 商务承诺（价格 / 总量 / 有效期 / 供应商） | 唯一「承诺」载体；只提供默认值与释放额度 |
| 下游 | `purchase_order` | 执行单据（确认后冻结价格、汇率） | 通过 `contract_id` / `contract_line_id` 引用；confirm 后不可改挂 |
| 下游 | `receipt` | 收货事实（挂 `purchase_order_schedule`） | 与合同无直接边；只经 PO 间接关联 |
| 下游 | `vendor_invoice` | 供应商来票（头带 `payment_term_id`） | 与合同无直接边；按 `PO schedule` 匹配 |
| 下游 | `vendor_invoice_schedule` | 应付期次（付款计划事实） | 由 `PaymentTermScheduleService` 按付款条件铺开；合同只传条件，不传到期日（§17.2） |
| 旁路 | `purchase_return` | 退货出库 | 与合同无直接边；退货不恢复合同余量（终止语义） |

**关键边界**：合同**不产生**库存移动、金额过账、付款计划；其唯一事实副作用是 doc_flow 边（释放量/金额）。「付款计划」在本平台由付款条件 + 发票期次两段构成（§17.1~§17.2）。

---

## 3. 对象模型

### 3.1 `purchase_contract`（合同头）

| 字段 | 类型 | 必填 | 说明 / 默认值来源 | 对称销售合同 |
|---|---|---|---|---|
| `id` | integer | ✔ | 自增主键 | 同 |
| `contract_no` | string(30) | ✔ | 业务键；取号后不可改（C-PC-1） | `contract_no` |
| `contract_title` | string(200) | | 合同名称 | 同 |
| `supplier_party_id` | integer | ✔ | 供应商 `party.id`，须具备有效 vendor 关系（G-PC-3 / PO R-PO-8 同源） | `customer_account_id` |
| `supplier_account_id` | integer | | 供应商账户，仅带默认值；与 PO 同口径 | 无（客户侧无此层） |
| `purchase_org_id` | integer | ✔ | 采购组织（须 `purchasing` 职能）；数据范围 / 取价主维度 | `sales_org_id` |
| `purchase_legal_entity_id` | integer | | 法人公司代码；空则按 `purchase_org_id` 派生（OQ-1 建议）；非空时须与 PO 法人一致（G-PC-4） | 无（销售侧无此层） |
| `org_id` | integer | ✔ | 业务实体（财务归属） | `org_id` |
| `project_id` | integer | | 整单归集项目（可空，与 PO 一致） | 无 |
| `document_type_id` | integer | ✔ | `type_definitions`（`scope_bo='purchase_contract'` + `level='header'`） | 同 |
| `contract_date` | date | ✔ | 业务日期；取号日期段基准 | 同 |
| `effective_from` | date | ✔ | 生效日；PO 承诺日早于它时拒绝（G-PC-2） | 同 |
| `effective_to` | date | ✔ | 失效日；不早于 `effective_from`（C-PC-2） | 同 |
| `currency_id` | integer | ✔ | 合同币种（金额精度来源） | 同 |
| `exchange_rate` | number(12,>0) | | 汇率快照；非 1 时 `exchange_rate_date` 必填 | 同 |
| `exchange_rate_type` | string(20) | | 汇率类型快照 | 同 |
| `exchange_rate_date` | date | | 汇率有效日快照 | 同 |
| `payment_term_id` | integer | | 合同级付款条件（缺省从供应商账户/采购组织取，可改）；**只带到 PO/发票**，不在合同内铺到期日（§17.2） | 同 |
| `incoterm_code` | string(20) | | 贸易条款（与 PO 同枚举） | 无 |
| `net_amount` | number(4) | | 行汇总快照，服务层回写（C-PC-4） | 同 |
| `tax_amount` | number(4) | | 同上 | 同 |
| `gross_amount` | number(4) | | 同上 | 同 |
| `status` | string | ✔ | `draft / active / closed / terminated`，默认 `draft` | 同 |
| `approved_by` | integer | | 审批人（C-PC-5） | 同 |
| `approved_at` | datetime | | 审批时间（C-PC-5） | 同 |
| `approval_status` | string(20) | ✔ | `not_required / pending / approved / rejected`，默认 `not_required`，只读缓存 | 同 |
| `terminated_reason` | string(200) | | `terminated` 时必填（C-PC-6） | 同 |
| `reopen_reason` | string(200) | | `closed → active` 时必填（C-PC-12） | 无（销售合同不支持重开） |
| `over_release_mode` | string(10) | ✔ | `warn / block`，激活时从参数 `pc_over_release_mode` 快照并冻结（G-PC-1/11 读此列） | 无（销售合同读实时参数） |
| `amount_limit` | number(4) | | 头级释放金额上限（Fusion Amount Limit）；Wave C 价值合同启用；不得低于已释放金额（C-PC-16） | 无 |
| `min_release_amount` | number(4) | | 单次释放最小金额，默认 0；与行 `min_release_qty` 并列，由 G-PC-5 判定 | 无 |
| `is_frozen` | boolean | ✔ | 冻结开关，默认 `false`；`true` 时禁改（C-PC-15），**不是第五状态** | 无 |
| `previous_contract_id` | integer | | 续签链自引用（C-PC-9） | 同 |
| `remark` | string(500) | | 备注 | 同 |
| `created_at/created_by/updated_at/updated_by` | | | 审计切面 | 同 |

> **刻意不落**：`deliver_to_location_id`、`receipt_status`、`fulfillment_status`、`released_qty/remaining_qty`、`division_code`（销售合同同款裁剪）。
>
> **额度四件套（Fusion 口径）**：头 `amount_limit`（绝对上限）/ 头 `min_release_amount`（单次下限）/ 行 `contract_amount`（行上限）/ 已释放额（派生，不落列）。**不单独落 `Amount Agreed`**：平台已用头 `net_amount`（行汇总）+ 行 `contract_amount` 表达议定金额，再加一列会形成三处重复（OQ-9）。

### 3.2 `purchase_contract_line`（合同行）

| 字段 | 类型 | 必填 | 说明 | 对称 |
|---|---|---|---|---|
| `id` | integer | ✔ | 主键 | 同 |
| `contract_id` | integer | ✔ | 父键（`parent_object=purchase_contract`） | 同 |
| `line_no` | string(6) | ✔ | 行号（父内唯一） | 同 |
| `line_type_id` | integer | ✔ | `scope_bo='purchase_contract'` + `level='line'` | 同 |
| `item_id` | integer | | 物料；为空时 `description` 必填 | 同 |
| `description` | string(200) | | 行描述 | 同 |
| `uom_id` | integer | ✔ | 单位（对齐 PO 行 W0-R6） | 同 |
| `measure` | string(20) | ✔ | `quantity / value` 二选一（C-PC-10），默认 `quantity` | 同 |
| `contract_qty` | number | ✔ | 承诺总量（不是本次释放量），恒 > 0 | 同 |
| `contract_amount` | number | | 价值上限（`measure='value'` 时必填） | 同 |
| `min_release_qty` | number | | 单次最小释放量，默认 0（G-PC-5） | 同 |
| `unit_price` | number | | 合同单价（PO 行默认值来源） | 同 |
| `price_source` | string(20) | | 取价来源快照：`manual / agreement / quotation / rate_table / last_po / standard_cost`；手工改价置 `manual`（§17.3） | 无 |
| `tax_code_id` | integer | | 税码 | 同 |
| `tax_rate_percent` | number | | 税率快照 | 同 |
| `net_amount / tax_amount / gross_amount` | number | | 行金额快照（C-PC-4 上卷） | 同 |
| `line_from / line_to` | date | | 行级有效期，空则继承头（C-PC-7） | 同 |
| `service_start_date / service_end_date` | date | | 服务行字段（C-PC-8） | 同 |
| `service_acceptance_required` | boolean | | 服务验收要求，默认 `true`；释放到 PO 服务行时带出（PO 已有同名字段） | 无（销售侧无验收） |
| `billing_method` | string | | 服务计费方式（枚举与订单行 W2-SVC-5 同口径） | 同 |
| `status` | string | ✔ | `open / closed / cancelled`，默认 `open` | 同 |
| `remark` | string(500) | | 备注 | 同 |

**派生项（禁止落列）**：`released_qty` / `remaining_qty` / `released_amount` / `remaining_amount` / `referenced_status`，由 `v_doc_flow_consumed_qty/amount` 聚合（§6.4）；BO YAML 可用 `computed_by: doc_flow_consumed` 虚拟字段（与销售合同 v1.8 同款）。

### 3.3 `purchase_contract_schedule`（期次计划，Wave B）

| 字段 | 说明 |
|---|---|
| `id` / `contract_line_id` / `line_no` | 主键 / 父键 / 期次号 |
| `period_from` / `period_to` | 期次区间（`period_to >= period_from`） |
| `planned_qty` / `ratio_percent` | 期次量或期次比例**二选一** |
| `status` | `open / closed / cancelled` |

口径：只表达承诺节奏，不复制释放事实；**不落金额列**（期次金额 = `ratio_percent × 行 net_amount`，由展示层/发票侧回算，§17.4）；不向 PO 下发（PO 的 `purchase_order_schedule` 才是收货挂载点）。G-PC-10 约束 Σ≤合同量。

### 3.4 与 `purchase_order` 的接线（两个 nullable 外键）

```sql
ALTER TABLE purchase_orders       ADD COLUMN contract_id INTEGER;       -- 头级溯源 / 默认值带出
ALTER TABLE purchase_order_lines  ADD COLUMN contract_line_id INTEGER;  -- 行级释放锚点（doc_flow 用）
```

- 头 `contract_id` 仅用于带默认值（供应商、付款条件、贸易条款、币种、价格、有效期）与溯源展示；
- 行 `contract_line_id` 是释放边的事实来源，**确认后不可改挂**（G-PC-6 / PO R-PO-2 同款冻结）；
- 两列均 nullable：存量 PO 不受影响，`NULL` 即「无合同直采」。

### 3.5 三层骨架对照

| 层 | 销售侧 | 采购侧（本 Spec） | 差异 |
|---|---|---|---|
| 头 | `sales_contract` | `purchase_contract` | 客户→供应商、销售组织→采购组织、加 `incoterm_code` |
| 行 | `sales_contract_line` | `purchase_contract_line` | 无（字段同构） |
| 期次 | `sales_contract_schedule` | `purchase_contract_schedule` | 无 |
| 释放目标 | `sales_order_line.qty` | `purchase_order_line.qty` | 目标对象不同 |
| 池常量 | `sales_contract`（v279） | `purchase_contract`（新增） | 新增一个常量 |

---

## 4. 编号与单据骨架

| 项 | 取值（与销售合同同风格） |
|---|---|
| 编号序列 code | `PC` |
| 编号 pattern | `PC-{DATE:yyyymm}-{SEQ:5}`，`date_field=contract_date`，`on_exhaust=error` |
| 头类型 | `PC`（`scope_bo='purchase_contract'`，`level='header'`，`document_category='standard'`） |
| 行类型 | `PCL_STD`（material，`delivery_relevant=1`）/ `PCL_SVC`（service，`delivery_relevant=0`） |
| 类型绑定 | `PC.number_sequence_id → PC`；`PC.default_type_id → PCL_STD` |
| 行类型解析 | `line_type_assignments`：`PC` + 通配物料组 → `PCL_STD`（rank 100 兜底）；服务物料组 → `PCL_SVC`（配置页维护，见 §4.2） |
| `document:` 六件套 | `number_field=contract_no` / `business_date_field=contract_date` / `state_field=status` / `line_object=purchase_contract_line` / `line_parent_field=contract_id` / `line_sequence_field=line_no` |

> `posting_state` 不声明：合同不过账（与销售合同一致）。编号独立于 PO 序列，避免跳号互相干扰。

### 4.1 类型体系（头类型 / 行类型 / 绑定）

| 项 | 采购订单（既有，C/P） | 销售合同（既有，C） | 采购合同（本 Spec） |
|---|---|---|---|
| 头类型 | `PO_STD`（`standard`） | `CT`（`standard`） | `PC`（`standard`） |
| 行类型 | 6 个：`PO_GOODS`(material)、`PO_SUBCONTRACT`(subcontract)、`PO_ASSET`(asset)、`PO_SERVICE`(service)、`PO_EXPENSE`(expense)、`PO_TEXT`(text) | 2 个：`CTL_STD`(material)、`CTL_SVC`(service) | 2 个：`PCL_STD`(material)、`PCL_SVC`(service) |
| 编号 | `PO_STD`，`PO-{yyyymm}-{SEQ:6}` | `CT`，`CT-{yyyymm}-{SEQ:5}` | `PC`，`PC-{yyyymm}-{SEQ:5}` |
| `document_category` 取值域 | standard / rush / return / credit_memo / debit_memo / consignment / loan / invoice / cancellation | standard | standard（Wave A 只开 standard） |
| `line_category` 取值域 | material / service / asset / expense / subcontract / text / return / free_of_charge / freight / misc | material / service | material / service（**粗粒度**） |

**关键判断：合同行类型比 PO 行类型粗一级。** `items.item_type` 只有 `goods / service` 二值（C），asset / expense / subcontract 是 PO 执行侧的分类，不是承诺侧身份；合同若照抄 6 类会导致同一物料在不同合同类型下重复建行、规则分叉。

### 4.2 行类型解析（复用，不新增代码）

- 解析器：`LineTypeResolver(data_source, scope_bo='purchase_contract')`（C：`meta/services/line_type_service.py` 的 scope 参数）。
- 命中顺序（C）：① 同一单据类型下取候选 → ② 物料组为空（通配）或等于行物料组 → ③ `(specificity_rank, id)` 升序首个命中 → ④ 全不命中回落头类型 `default_type_id` → ⑤ 未配置默认返回 `None`，由调用方决定报错或放行。
- Wave A 种子：`PC + NULL → PCL_STD`（rank 100 兜底）；服务物料组 → `PCL_SVC` 的 assignment 由「行类型配置页」维护（不在迁移里写死物料组 id）。
- 与物料主数据的关系：`items.item_type='service'` 应落 `PCL_SVC`；Wave A 靠 assignment 配置保证，Wave B 若需"item_type 优先"的自动判定，需扩展 `LineTypeResolver`（OQ-7）。

### 4.3 规则中心可见项（自动收录）

`RuleCatalogService` 从 7 类声明源派生目录（C：`_bo_yaml_descriptors` / `_control_parameter_descriptors` / `_line_type_descriptors` / `_doc_flow_descriptors` / `_approval_descriptors` / `_sourcing_descriptors` / `_numbering_descriptors`），rule_key 由 `meta/core/rule_keys.py` 统一生成 `{source}:{natural_key}`。上线后规则中心应自动出现：

| 来源（rule_type） | 条目 |
|---|---|
| `state_machine` | 4 条（activate / close / terminate / reopen） |
| `control_parameter` | 2 条（`pc_approval_threshold` / `pc_over_release_mode`） |
| `line_type_assignment` | 1~2 条（`PC→PCL_STD` 兜底；服务组→`PCL_SVC` 按配置） |
| `numbering` | 1 条（`PC` 序列） |
| `doc_flow` | 1 条（`purchase_contract_line_release`） |
| `approval` | 1 条（`PC_APPROVAL_DEFAULT`） |
| `sourcing` | 0 条（合同不参与寻源；寻源属 requisition 侧） |

`C-PC-*` / `G-PC-*` 是**代码级不变量，不进规则中心**（与销售合同同口径，避免业务误改）。BO YAML 的 `rules:` 必须按 `type: state_transition` 声明，否则状态迁移不会出现在目录（C：销售合同 4.3 节同款结构）。

### 4.4 服务合同模型

| 维度 | 设计 | 依据 |
|---|---|---|
| 行身份 | `PCL_SVC`（`line_category=service`，`delivery_relevant=0`） | 销售合同 `CTL_SVC` 同款；`PO_SERVICE` 的 `delivery_relevant=0`（C） |
| 服务期 | `service_start_date / service_end_date`，空则继承行有效期 | 销售合同行同款（C） |
| 计费方式 | `billing_method` 三枚举：`fixed_price` / `time_and_material` / `milestone` | `items.billing_method_default` 与 `sales_order_line.billing_method` 同枚举（C） |
| 验收 | `service_acceptance_required`（默认 `true`），释放到 PO 服务行时带出 | PO 行已有同名同义字段（C） |
| 数量/金额 | `measure='quantity'`（按次/人天）或 `'value'`（总额）；T&M 建议 `value` 且单价可空 | 与销售合同 `measure` 同款 |
| 释放映射 | `PCL_SVC → PO_SERVICE`；`PCL_STD → {PO_GOODS, PO_ASSET, PO_EXPENSE, PO_SUBCONTRACT}`；`PO_TEXT` 不可释放 | G-PC-9 粗→细映射（§7.2） |
| 不产生 | 库存移动、收货；服务验收入口在 PO / 发票侧 | `PO_SERVICE` 不参与库存（P） |

**Wave A 口径（回应 OQ-3）**：`fixed_price` 与 `time_and_material` 放开；`milestone` 依赖期次 / 付款计划，Wave B 才放开（C-PC-13）。依据：头部产品的里程碑计费都必须挂付款计划/期次，单行无期次时无法判定。

---

## 5. 状态机与审批

### 5.1 状态机（四态，仅正向三条）

| 迁移 | 名称 | 守卫 | 语义 |
|---|---|---|---|
| `draft → active` | 审批生效 | C-PC-5 | 激活后价格/税率冻结，可被 PO 引用 |
| `active → closed` | 关闭合同 | C-PC-6 | 全部行余量为 0 或手工强制；只读 |
| `active → terminated` | 终止合同 | C-PC-6 | 剩余承诺量报废（已释放部分不受影响），`terminated_reason` 必填 |
| `closed → active` | 重开合同 | C-PC-12 | 仅 closed、余量 > 0、原因必填，重走审批；terminated 不可恢复 |

不给 `draft→closed`、`closed→terminated`、`terminated→*` 等跨级/回退转换（`closed→active` 是唯一回退，受 C-PC-12 约束；D365 的 Closed→Effective 同款语义）。

> **冻结不是状态**：Fusion 的 Frozen 是标志位（"frozen and modifications aren't allowed"），不在状态表单列。本设计同口径 —— `is_frozen` 布尔 + C-PC-15，状态机仍四态。
>
> **到期不是状态**：Fusion 的 Expired 由后台进程从 `end_date` 推进；本设计用 `effective_to` 派生「已到期」视图态（列表筛选 + G-PC-2 释放校验判定），不新增 `expired` 状态（避免定时任务与状态迁移双写）。

### 5.2 审批（与 D5 销售合同接线逐条对称）

| 项 | 取值 |
|---|---|
| BO YAML 声明 | `approval: {table: purchase_contracts, amount_fields: [net_amount, gross_amount]}` |
| `approval_status` | 四枚举，默认 `not_required`，`ui.editable=false`，`audit.update.exclude` |
| 策略 code | `PC_APPROVAL_DEFAULT`；`scope_bo='purchase_contract'`，`trigger_action='submit'` |
| 策略条件 | `net_amount >= 0`（由 `pc_approval_threshold` 种子为金额下限，评审可调） |
| 策略步骤 | `step_no=1`，`approver_type='role'`，`approver_ref='purchase_manager'`，`approve_mode='any'` |
| 组织旁路 | 复用 `approval_enabled`（v178）；`false` 时不解析策略 |
| 命中处理 | 拦截器在 `draft→active` 前置解析：无命中 → `not_required` 直通；命中 → `approval_status=pending` 且 **`status` 回落 `draft`**，写成功后 `after_action` 建待办 |
| 决策动作 | `purchase_contract.approve` → `active` + `approved` + 盖 `approved_by/at`；`purchase_contract.reject` → 保持 `draft` + `rejected` |
| 事实源 | `tasks(type=approval)`；`approval_status` 只是只读缓存 |

**实现修正（沿用销售合同经验，避免重踩）**：合同没有 `submitted` 中间态，若命中审批时在 `before_action` 直接抛 C-PC-5，`after_action` 不会执行、待办建不出来 ⇒ 必须「回落到 draft + 置 pending + extra 标记」三段式。

### 5.3 逆向豁免

合同不声明 `reversal`，不注册 `REVERSAL_PROFILES`：无库存移动、无金额过账；`terminated` 只是剩余量报废，历史释放边不回滚（与销售合同 §5.3 同口径）。

---

## 6. doc_flow 消耗模型

### 6.1 规则定义（与 v279 同构，仅换源/目标/池）

| 列 | 取值 |
|---|---|
| `rule_id` | `purchase_contract_line_release` |
| `source_bo` | `purchase_contract_line` |
| `target_bo` | `purchase_order_line` |
| `source_qty_field` | `contract_qty` |
| `target_qty_field` | `qty` |
| `pool` | `purchase_contract` |
| `head_fk_field` | `order_id` |
| `target_line_bo` / `split_key` / `field_map` / `copied_fields` | 空 / `[]` / `{}` / `[]`（attach 模式：PO 行已存在，只写边） |
| `display_fields` | `["line_no"]` |

### 6.2 池常量

`meta/core/doc_flow_schema.py` 新增：

```python
POOL_PURCHASE_CONTRACT = "purchase_contract"
```

与 `POOL_SALES_CONTRACT` 并列；不修改既有三个常量。

### 6.3 为什么不会撞 `source_not_equal_target`

`purchase_contract_line`（承诺行）与 `purchase_order_line`（执行行）是不同 BO / 不同表，天然满足关系约束；不像「同表 blanket」需要破例（与销售合同 §6.3 同因）。

### 6.4 余量计算

```sql
-- 数量口径
SELECT COALESCE(SUM(consumed_qty), 0)
FROM v_doc_flow_consumed_qty
WHERE rule_id = 'purchase_contract_line_release'
  AND source_bo = 'purchase_contract_line'
  AND source_id = :contract_line_id;

-- 余量 = contract_qty - 上式（不落列）
-- 参照状态：0 → 未释放；0< x <contract_qty → 部分释放；>= contract_qty → 全部释放
```

金额型（`measure='value'`）用 `v_doc_flow_consumed_amount` 与 `contract_amount` 同法。**禁止**把 `released_*/remaining_*` 写成物理列。

### 6.5 为什么 release 落 PO 行

PO 行是价格/数量/税额的唯一快照层；落 PO 头无法表达多行释放，落 `purchase_order_schedule` 会把承诺量与交货计划混为一层（销售合同 §6.5 二次确认结论同款）。

---

## 7. 守卫与校验

### 7.1 `C-PC-*`（合同自身不变量，`purchase_contract_guard_service`）

| 规则 | 内容 | 对称 |
|---|---|---|
| C-PC-1 | `contract_no` 生成后不可改；取号失败不回退（允许跳号） | C-R1 |
| C-PC-2 | `effective_to >= effective_from` | C-R2 |
| C-PC-3 | `status != draft` 后禁删；禁改 `contract_no` / `supplier_party_id` / `currency_id` | C-R3 |
| C-PC-4 | 头金额 = Σ 行金额（任一行变更后重算回写） | C-R4 |
| C-PC-5 | `active` 前审批状态须为 `not_required` / `approved`；`approved` 时 `approved_by/at` 非空；`pending/rejected` 拒绝生效 | C-R5 |
| C-PC-6 | `closed` 仅「全部行余量为 0」或「手工强制关闭」；`terminated` 任意时点但原因必填 | C-R6 |
| C-PC-7 | 行 `line_from/line_to` 须落在头有效期内；非 draft 头禁增删行 | C-R7 |
| C-PC-8 | 服务字段：`service_end_date >= service_start_date`；`billing_method` 在枚举内 | C-R8 |
| C-PC-9 | 续签链不得自指 / 成环（最大回溯深度防脏数据） | C-R9 |
| C-PC-10 | `measure ∈ {quantity, value}` 二选一，禁止同行双上限 | C-R10 |
| C-PC-11 | `measure='value'` 时 `unit_price > 0`（否则金额上限无判据） | C-R11 |
| C-PC-12 | 重开：仅 `closed → active`；须「余量 > 0」+ `reopen_reason` 必填 + 重走审批；`terminated` 终态不可迁移 | 无（销售合同不支持重开，见 §16-6） |
| C-PC-13 | 服务计费分支：`fixed_price` 须 `unit_price > 0`；`time_and_material` 允许无单价但须 `contract_amount > 0`；`milestone` 须存在期次计划（Wave A 无期次表 ⇒ 拒绝） | 无（销售合同未做分支） |
| C-PC-14 | `active` 前至少一行（对齐 Fusion BPA「must have at least one line」）；零行合同只能停留 `draft` | 无 |
| C-PC-15 | `is_frozen=true` 时禁改头与行（备注除外）；解冻须走显式动作并落审计 | 无 |
| C-PC-16 | 头 `amount_limit` 非空时：不得低于已释放金额、不得低于 `min_release_amount`；且 `measure='value'` 行 Σ `contract_amount` ≤ 头 `amount_limit` | 无 |

### 7.2 `G-PC-*`（跨对象引用校验，`purchase_contract_guard_interceptor` 在 PO 侧）

| 规则 | 内容 | 处置 | 对称 |
|---|---|---|---|
| G-PC-1 | 超量：Σ 已释放 + 本次 `qty` > `contract_qty` | 拦截，提示剩余量 | G-1 |
| G-PC-2 | 有效期：PO `requested_date`（无则 `order_date`）落在 `[line_from \|\| effective_from, line_to \|\| effective_to]` 外 | 拦截 | G-2 |
| G-PC-3 | 供应商一致：PO `supplier_party_id` ≠ 合同供应商 | 拦截 | G-3 |
| G-PC-4 | 组织 / 法人 / 业务实体一致：PO `purchase_org_id` 必须等于合同组织；双方 `purchase_legal_entity_id` 均非空时须相等；双方 `org_id` 均非空时须相等 | 拦截 | G-4 |
| G-PC-5 | 单次最小量 / 最小额：`qty < min_release_qty`，或本次释放金额低于头 `min_release_amount`（后者在头设值且本次金额可算时生效） | 拦截 | G-5 |
| G-PC-6 | 合同状态：仅 `active` 可被引用；confirm 后禁改挂 | 拦截 | G-6 |
| G-PC-7 | 行关闭：`status='closed'` 的合同行不可引用 | 拦截 | G-7 |
| G-PC-8 | 合同删除：非 `draft` 一律拒绝 | 拦截 | G-8 |
| G-PC-9 | 行类匹配：material 合同行只能释放为 goods/asset/expense PO 行；service 合同行只能释放为 service PO 行 | 拦截 | G-9 |
| G-PC-10 | 期次：同一合同行 Σ `planned_qty` ≤ `contract_qty`，Σ `ratio_percent` ≤ 100；已取消行不可排期 | 拦截 | G-10 |
| G-PC-11 | 金额超限（双控）：① Σ 已释放金额 + 本次 `net_amount` > 行 `contract_amount`；② 头 `amount_limit` 非空时，Σ 全合同已释放金额 + 本次 > 头 `amount_limit`。`pc_over_release_mode='warn'` 时脱钩放行 | 拦截 / 警告 | G-11 |
| G-PC-12 | 价值合同价格固定：`measure='value'` 时 PO 行 `unit_price` ≠ 合同行 `unit_price` | 拦截（改价即断链） | G-12 |
| G-PC-13 | 跨币种：PO 头币种 ≠ 合同币种 | 拦截；任一侧为空 fail-open | G-13 |
| G-PC-14 | 定价完整性：价值合同行释放时 PO 行 `unit_price` 为空 / ≤ 0 | 硬拦（不挂 warn） | G-14 |
| G-PC-15 | 单位一致：PO 行 `uom_id` ≠ 合同行 `uom_id`（双方非空才判；否则配额/超量/金额口径失真） | 硬拦（建立关联或改数量时） | 无 |
| G-PC-16 | 物料一致：PO 行 `item_id` ≠ 合同行 `item_id`（合同行无物料的服务/文本行只校验行类） | 硬拦（建立关联或改数量时） | 无 |

> 规则承载：`C-PC-*` 在 `purchase_contract_guard_service`（纯函数 + 上下文 `_effective_data`）；`G-PC-*` 在 `purchase_contract_guard_interceptor` 的 PO `before_action`（priority 48，先于 PO 守卫 50）。金额校验复用 `compute_line_amounts` 纯函数（D2 已纯函数化），避免与 PO 落库口径分裂。

### 7.3 规则模型分层（与平台一致）

| 层 | 载体 | 本对象内容 | 业务可改 | 生效时点 |
|---|---|---|---|---|
| L1 声明式 | BO YAML `rules:` + 参数 / 类型 / 编号 / doc_flow / 审批种子 | 4 状态迁移 + 2 参数 + 2 行类型 + 1 编号 + 1 doc_flow + 1 策略 | 部分（参数值 / 行类型配置 / 策略条件） | 规则中心热生效 |
| L2 代码不变量 | `purchase_contract_guard_service` | `C-PC-1~16` | 否 | 每次写动作 |
| L3 跨对象引用 | `purchase_contract_guard_interceptor` | `G-PC-1~16` | 仅 `warn / block` 开关 | PO 写动作 |
| L4 解析器 | `LineTypeResolver` / `ControlParameterResolver` / `DocumentApprovalResolver` / doc_flow | 行类型、参数值、审批策略、余量 | 否 | 调用时 |

- **rule_key 约定**（由 `rule_keys.py` 统一生成，C）：`state_machine:purchase_contract:<action>`、`control_parameter:<code>`、`line_type_assignment:<bo>:<doc_type>:<group>`、`doc_flow:purchase_contract_line_release`、`approval:PC_APPROVAL_DEFAULT`、`numbering:PC`。
- **优先级**：L2 > L3 > L1（不变量优先于声明与参数），与销售合同同口径。
- **禁止**：把 `C-PC-*` 做成可配置项（等于给守卫开后门）；`G-PC-3/6/9/14/15/16` 为硬规则不提供关闭开关，只有 `G-PC-1/11` 受 `warn / block` 控制。

---

## 8. 控制参数

| code | 类型 | 默认 | domain | target_bo | 用途 |
|---|---|---|---|---|---|
| `pc_approval_threshold` | decimal | `0` | `procurement` | `purchase_contract` | **免审上限**：`net_amount < 阈值` 免审；达到/超过阈值进入审批（默认 0 = 全量必审）。策略条件种子为 `net_amount >= 0`，改阈值须同步策略条件（见 §16-2） |
| `pc_over_release_mode` | enum(`warn`/`block`) | `warn` | `procurement` | `purchase_contract` | G-PC-1/G-PC-11 超量处置：warn=脱钩放行，block=硬控 |
| `approval_enabled` | bool | `true` | `procurement` | `purchase_order` | **复用 v178**：组织级审批旁路（合同同受此开关约束） |
| `price_break_cumulative` | bool | `null` | `procurement` | `purchase_order` | **复用 v179**：采购取价阶梯口径；合同侧**不消费** |
| `receipt_over_tolerance_percent` | number | `0` | `procurement` | `purchase_order` | **复用 v186**：收货容差；合同侧**不消费** |

命名口径：销售合同 `sc_*` → 采购合同 `pc_*`；`domain` 与既有采购参数一致用 `procurement`（不新开 domain）。

### 8.1 解析与维度（C）

- `ControlParameterResolver` 的覆盖维度来自 `rule_keys.DIMENSION_FIELDS`，共四维：`org_id / document_type_id / line_type_id / item_group_id`，**不含 `purchase_org_id`**。因此 `pc_approval_threshold` 只能按 `org_id`（+ 单据类型 / 行类型 / 物料组）覆盖；若业务要求"按采购组织差异化阈值"，须扩展维度（不在本次范围，OQ-8）。
- 取值优先级：最具体维度命中 > 全通配值 > 定义表 `default_value`；都未配置时由调用方决定报错或取默认。
- 合同参数不参与 `sourcing`（合同不是寻源对象），规则中心也不会出现 sourcing 条目。

### 8.2 参数快照（防历史行为漂移）

| 参数 | 快照方式 | 读取方 |
|---|---|---|
| `pc_over_release_mode` | 合同**激活时**写入 `purchase_contracts.over_release_mode` 并冻结 | G-PC-1/11 读合同快照 |
| `pc_approval_threshold` | 不快照列；审批命中时由 `approval_policy_snapshot` 固化策略 / 条件 / 步骤，等效快照 | `DocumentApprovalResolver` |
| `approval_enabled` | 不快照，实时读取（紧急旁路必须即时生效） | 审批解析入口 |

> 理由：平台的 `ControlParameterResolver` 只负责"当前值"，快照由写入方负责；否则事后调参会改变历史单据的执行结果（`control_parameter_service` 文档口径，C）。

---

## 9. 权限 / 菜单 / 类型

| 项 | 取值 |
|---|---|
| 权限码（单段式，v249 口径） | `purchase_contract:create` / `:read` / `:update` / `:delete` / `:approve` / `:reject` |
| 动作注册 | `purchase_contract.approve` / `purchase_contract.reject`（`governance='audit'`，`permission_required` 同上，`idempotent=True`，`requires_auth=True`） |
| 审批任务 spec | `APPROVAL_TASK_SPECS['purchase_contract'] = {table:'purchase_contracts', title_prefix:'采购合同审批', title_field:'contract_no', app_id:'purchasing', id_key:'purchase_contract_id'}` |
| 决策动作映射 | `DECISION_ACTIONS['purchase_contract'] = {approve:'purchase_contract.approve', reject:'purchase_contract.reject'}` |
| 菜单 | 采购根菜单下 `purchase-contract-management`（`primary_object_type='purchase_contract'`，`page_type='list'`）；行 / 期次不单独成菜单，走 `child_sections`（与销售合同一致） |
| 页面三态 | `ui_view_config` list / form / detail 全配（明细见 §14.3） |

---

## 10. 分期计划

| 波次 | 内容 | 出口判据 |
|---|---|---|
| **Wave A（本 Spec 主体）** | 两表 + 两外键 + `POOL_PURCHASE_CONTRACT` + 释放规则 + 守卫 C-PC-1~6 / 14 / 15 / G-PC-1~8 + `is_frozen` + `min_release_amount` + 审批接线 + 列表/详情页 | 合同可建、可审批、可被 PO 引用；零行合同不能激活；冻结合同禁改；超量/过期/供应商不一致/低于最小释放额全部拦截；存量 PO 回归零失败 |
| **Wave B** | `purchase_contract_schedule` + G-PC-10 + 服务合同落地（`PCL_STD`/`PCL_SVC` 数据行 + 行服务字段 + G-PC-9 行类匹配）+ 可选取价动作（§17.3） | 期次可维护并受约束；服务合同行可释放为服务 PO 行；可手工触发取价 |
| **Wave C** | 价值合同（`measure='value'` + `contract_amount` + 头 `amount_limit` + C-PC-16 + G-PC-11 双控 / 12 / 13 / 14）+ 派生列虚拟字段；可选 `rate_records.scale_type`（OQ-10） | 金额型合同可拦截行上限 / 头上限 / 改价 / 跨币种 |
| **Wave D** | 续签链（`previous_contract_id`，C-PC-9）+ 状态目录进规则中心 + 类型编号进规则中心（对齐销售合同 D4/D4b/D5） | 续签不继承旧合同余量 |

---

## 11. 验收标准与测试点

### 11.1 验收

1. `sync_schema --check --against snapshot` 零漂移。
2. 迁移链 `v178 → v285 → v286..v291` 在空库可一次跑通，二次执行全部 `[SKIP]`，`verify PASS`。
3. 合同守卫单测全绿；PO 守卫既有 113 例零回归。
4. 审批：无命中策略直通 `active`；命中 → `pending` + 建待办 + `status=draft`；approve → `active/approved` 且盖章；reject → `draft/rejected`。
5. 释放：PO 行挂 `contract_line_id` 后写边；超量 / 过期 / 供应商不一致 / 组织不一致 / 低于最小释放额全部拦截。
6. 额度与冻结：零行合同不可激活（C-PC-14）；`is_frozen=true` 时头/行写被拒（C-PC-15）；头 `amount_limit` 低于已释放额时保存被拒（C-PC-16）。

### 11.2 测试清单

| 文件 | 新增用例 |
|---|---|
| `meta/tests/test_purchase_contract_guard.py`（新） | C-PC-1~11 逐条 + C-PC-12~16 + G-PC-1~8（含豁免边界） |
| `meta/tests/test_purchase_order_guard.py`（扩） | 合同接线后 PO 行为不变（回归子集） |
| `meta/tests/test_document_approval.py`（扩） | `purchase_contract` approve/reject 4 例（盖章 / 缺审批人 / 非 pending / 同值 no-op） |
| `meta/tests/test_bo_action_contracts.py`（扩） | 两个新动作契约 |
| `meta/tests/test_permission_coverage.py`（扩） | 6 个权限码覆盖 |
| `meta/tests/test_purchase_contract_doc_flow.py`（新） | 规则 14 列取值 + 余量聚合 + 金额边 |

统一入口（禁 pytest）：

```powershell
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_purchase_contract_guard.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_purchase_order_guard.py
```

---

## 12. 风险与开放问题

| # | 问题 | 头部产品事实（详见 §16） | 建议结论 | 待你确认 |
|---|---|---|---|---|
| OQ-1 | 合同是否携带 `purchase_legal_entity_id` | SAP 采购合同头带 Company Code（EKKO-BUKRS）；D365 单据按法人隔离；Oracle 以 Procurement BU 为所有者并授权多个 BillTo BU | **落列但可空**：`purchase_legal_entity_id` nullable，空则按 `purchase_org_id` 派生；G-PC-4 对「采购组织 + 双方非空时的法人」双校验。既不丢法人，也不强制填 | 是 |
| OQ-2 | 审批阈值方向 | SAP 值型 release strategy 按金额区间判定；Oracle 金额「须超过」审批人额度才需其审批；D365 金额条件方向未证实 | **阈值 = 免审上限**：`net_amount < pc_approval_threshold` 免审，达到/超过进入审批；默认 `0` = 全量必审。策略条件种子 `net_amount >= 0`，改阈值须同步条件（平台条件不支持参数引用） | 是 |
| OQ-3 | 服务行是否 Wave A 放开 | SAP 合同行可用 item category D 服务行 + 服务规格；Oracle BPA 行可为 Fixed Price Services；D365 类别金额承诺覆盖服务类别 | **Wave A 放开服务行，限定 `fixed_price` + `time_and_material`**：建全字段 + 种 `PCL_SVC` + G-PC-9 service→service；`milestone` 依赖期次，Wave B 放开（C-PC-13） | 是 |
| OQ-4 | 是否分 blanket / scheduling agreement | SAP 数量/价值合同 + 计划协议（含交货计划行）；Oracle BPA（**必须有行**、可 release）与 CPA（**行校验关闭**、无行仅条款 + 金额，且不可 release）；D365 4 种 commitment；Coupa 自定义 contract-type + min/max commit | **单对象不拆**：`measure` 表达数量/价值，期次表表达计划协议；CPA 型「无行合同」用**单行 `measure='value'`** 表达，靠 C-PC-14「至少一行」保证 BPA 型合同合法；若对外确需区分，Wave B 只加 `PC_BLANKET` / `PC_SCHED` 两个 header type 数据行，**不改表结构** | 是 |
| OQ-5 | 终止/关闭后能否恢复 | D365 Closed 可随时回 Effective；SAP 无 terminated 状态，用删除标记/冻结，completed 后靠改目标量；Coupa terminated 为布尔 + status | **关闭可重开、终止不可恢复**：`closed → active` 需余量>0 + 原因 + 重走审批（C-PC-12）；`terminated` 终态，只能新建/续签 | 是 |
| OQ-6 | 条款库 / 电子签 | Ariba 有服务项层级与合同工作区；Oracle 有条款模板；Coupa 合同类型可自定义 | **Wave A 不做**：仅附件 + `remark`；条款库留 Wave D 独立域（`contract_clause`），电子签不在本对象范围 | 否（非目标） |
| OQ-7 | 行类型是否按 `items.item_type` 自动判定 | 物料主数据 `item_type` 仅 `goods/service`（C）；现有解析器只按「单据类型 × 物料组」 | **Wave A 不加**：靠 assignment 配置；Wave B 若服务物料组不稳定，再扩展 `LineTypeResolver` 的 item_type 优先规则 | 否（Wave B） |
| OQ-8 | 参数维度是否加 `purchase_org_id` | 现有 `DIMENSION_FIELDS` 四维不含采购组织（C）；销售侧无此需求 | **不加**：跨采购组织差异化用 `org_id` 承载（采购组织默认隶属单一法人/业务实体）；确有多组织差异化诉求再扩维度。**2026-11-17 补充（Wave B 实施）**：已把采购侧调用点由 `{}` 改为传单据业务组织 —— `pc_over_release_mode` / `pc_approval_threshold` / `price_break_cumulative` 传 `purchase_org_id`，`pc_req_autosource_mode` 传 `requester_org_id`（`tier_unit_price` 独立工具入口仍为全局口径）。若仍无法覆盖「同一 `org_id` 下多采购组织需不同参数值」，再扩第 5 维 `purchase_org_id`：改 `rule_scenarios.factor_keys` + 值表加列/索引/relation + 三态 UI + 审计键由 4 段变 5 段 + `specificity_rank` 重评 | 否（后续） |
| OQ-9 | 是否拆「法律合同（Procurement Contract）/ 可执行协议（BPA·CPA）」两对象 | Fusion 三对象分立：Procurement Contract 承载法律文本 + 条款库 + 电子签 + 可触发 BPA；BPA/CPA 才是可下单的商务协议 | **不拆**：Wave A 只做可执行协议（本对象）；法律文本能力用 `remark` + 附件承载。若后续要条款库 / 电子签，再建 `contract_clause` 独立域 + 可选合同模板，**不改本对象主结构**（OQ-6 同源） | 否（非目标） |
| OQ-10 | 阶梯取档算法是否区分「整量取档 / 分段累进」 | SAP 条件阶梯用 `STFKZ`（A = 基 / B = 至）区分；Fusion BPA 为落档取价（累计 / 非累计）；本项目 `rate_records` 仅有 `qty_from/qty_to` + `price_break_cumulative` | **Wave A 不改**：沿用整量取档；Wave C 若出现「阶梯电价式」分段累进诉求，加 `rate_records.scale_type`（默认 `base`），**不影响合同表** | 否（Wave C） |
| OQ-11 | 合同价是否可覆盖 / 是否设价格上限 | Fusion `Allow Price Override` + `Price Limit`（限额内可改）；SAP PO 参照合同后可改价，无标准硬锁 | **保持可覆盖（A8）**：合同价只作默认值；若业务要求硬锁，再加 `price_overridable` + `price_limit` 两列，**Wave 后置** | 否（后置） |

> 本版已按上述建议回写 §3.1（法人列 / 释放开关 / 额度三列）、§3.2（服务验收 / `price_source`）、§4.1~4.4（类型 / 行类型 / 服务合同）、§5.1（重开 / 冻结 / 到期）、§7.1（C-PC-13~16）、§7.2（G-PC-5 / 11 扩口径）、§7.3（规则分层）、§8（阈值语义与快照）、§16.9（Fusion 深挖）、§17（计费/付款/定价/金额）、§18（Fusion vs SAP）。你只需确认 OQ-1~5 的「是/否」；OQ-6~11 默认不做。

---

## 13. 与销售合同差异总表（评审重点）

| # | 维度 | 销售合同 | 采购合同 | 理由 |
|---|---|---|---|---|
| D1 | 相对方 | `customer_account_id` | `supplier_party_id` + `supplier_account_id` | 采购供应商主数据在 `party`，账户层可空（PO 既有口径） |
| D2 | 组织 | `sales_org_id` + `org_id` | `purchase_org_id` + `org_id` | 组织职能不同（sales / purchasing） |
| D3 | 额外头字段 | 无 | `incoterm_code`、`project_id` | 采购贸易条款与项目归集是 PO 既有必需要素 |
| D4 | 释放目标 | `sales_order_line` | `purchase_order_line` | 执行单据不同 |
| D5 | 池 | `sales_contract`（v279） | `purchase_contract`（新增） | 池隔离，互不串量 |
| D6 | 下游事实链 | 订单 → 发货 → 销售发票 | 订单 → 收货 → 采购发票 | 买卖方向镜像 |
| D7 | 法人 | 无（仅 `org_id`） | `purchase_legal_entity_id`（nullable，派生） | SAP 合同带 Company Code、D365 按法人隔离；采购对账/发票匹配需要法人 |
| D8 | 额度控制 / 修改锁 | 仅行级 `min_release_qty`，无头上限、无冻结 | 头 `amount_limit` + 头 `min_release_amount` + `is_frozen` + C-PC-14~16 | Fusion 用 Amount Limit / Minimum Release Amount / Frozen 三件套，采购侧金额风险更高 |

> 其余（三层结构、四态、审批、doc_flow 形态、C/G 规则编号分层、参数命名、权限码、迁移拆分）**完全一致**。
> 状态机唯一不对称项：新增 `closed → active` 受控重开（C-PC-12），依据 D365 `Closed→Effective` 语义（销售合同无此迁移）。

---

## 14. 实施步骤（decision-complete）

### 14.1 代码与迁移清单

| 序 | 文件 | 动作 |
|---|---|---|
| 1 | `meta/schemas/purchase_contract.yaml` | 新建（§3.1 字段 + states + approval + relations + ui_view_config 三态 + child_sections） |
| 2 | `meta/schemas/purchase_contract_line.yaml` | 新建（§3.2） |
| 3 | `meta/schemas/purchase_contract_schedule.yaml` | Wave B 新建 |
| 4 | `meta/core/doc_flow_schema.py` | 增 `POOL_PURCHASE_CONTRACT` |
| 5 | `meta/migrations/v286__purchase_contract.py` | 建两表 + 9 索引（DDL 与 `generated_schema.sql` 逐字一致） |
| 6 | `meta/migrations/v287__purchase_contract_links.py` | 两个 nullable 外键 + 索引 |
| 7 | `meta/migrations/v288__purchase_contract_type_seed.py` | `PC` 编号、`PC`/`PCL_STD`/`PCL_SVC` 类型、绑定、assignment、两个参数（幂等 `[SKIP]`） |
| 8 | `meta/migrations/v289__purchase_contract_doc_flow_rule.py` | `ON CONFLICT(rule_id) DO UPDATE` 写 `purchase_contract_line_release` |
| 9 | `meta/migrations/v290__purchase_contract_approval.py` | 加 `approval_status` + 策略/条件/步骤 + 两个权限码 |
| 10 | `meta/migrations/v291__purchase_contract_schedule.py` | Wave B 期次表 |
| 11 | `meta/services/purchase_contract_guard_service.py` | C-PC-1~16 |
| 12 | `meta/core/interceptors/purchase_contract_guard_interceptor.py` | G-PC-1~14 + `draft→active` 审批解析 + `after_action` 建待办（priority 48） |
| 13 | `meta/core/interceptors/__init__` 或注册点 | 注册拦截器（受管对象含 PO 头/行） |
| 14 | `meta/services/purchase_contract_approval_decision.py` | approve/reject 处理器（同 `sales_contract_approval_decision.py` 结构） |
| 15 | `meta/services/bo_action_registrations.py` | 注册两个动作 |
| 16 | `meta/services/approval_task_service.py` | `APPROVAL_TASK_SPECS` + `DECISION_ACTIONS` |
| 17 | `meta/tests/...` | §11.2 测试 |

### 14.2 执行顺序

1. YAML + `sync_schema --generate` → 迁移 DDL 落 `generated_schema.sql`。
2. v286 → v287（建表、外键）。
3. v288（类型/编号/参数）→ v289（doc_flow）→ v290（审批）。
4. 守卫服务 → 拦截器 → 决策处理器 → 动作注册。
5. 测试 → 回归 → spec 回写。

### 14.3 页面配置要点（`ui_view_config`）

- list：`contract_no` / `supplier_party_id`（association） / `contract_date` / `effective_from` / `effective_to` / `currency_id` / `gross_amount` / `status` / `approval_status`；`searchFields=[contract_no, contract_title]`；`defaultSort=contract_date desc`。
- form：基本信息 / 有效期 / 金额 / 审批四段，字段分组抄销售合同 §3.1 顺序，仅替换相对方与组织。
- detail：`showChangeHistory` / `showRelations` + `child_sections` 挂合同行（`useMetaList`）。
- 行对象：`measure` / `contract_qty` / `contract_amount` 三者同屏；派生列只读。

### 14.4 验证命令

```powershell
# schema 零漂移
python -m meta.tools.sync_schema --check --against meta/schemas/generated_schema.sql

# 迁移冒烟（临时库）
python -c "from pathlib import Path; import tempfile, sqlite3; ..."   # 由 test.py --file meta/tests/test_migration_contracts.py 覆盖

# 测试
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_purchase_contract_guard.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_purchase_order_guard.py
```

### 14.5 完成判据（DoD）

- [ ] 六件套 / 类型 / 编号 / 池常量 / 规则 / 审批 / 权限 全部落库且 `verify PASS`
- [ ] C-PC-1~16、G-PC-1~14 全部有用例
- [ ] PO 既有测试零失败
- [ ] spec 回写实际落地记录（迁移号 / 用例数 / 修正）

---

## 15. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-11-16 | 初版：以销售合同 v1.15 为基线做采购侧对称研究（对象/关系/流程/上下游/参数/规则/分期/差异表） |
| v1.1 | 2026-11-16 | 补头部产品对标（SAP / Oracle / D365 / Coupa / Ariba / Infor LN）：OQ-1~6 全部给出建议并回写；新增 `purchase_legal_entity_id`、`closed → active` 重开（C-PC-12）、阈值语义明确为「免审上限」；差异表增至 7 项 |
| v1.2 | 2026-11-16 | 深挖类型 / 行类型 / 规则模型 / 控制参数 / 服务合同：新增 §4.1~4.4（头/行类型、解析器复用、规则中心 11 类条目、服务合同模型）、§7.3（规则四层）、§8.1~8.2（参数维度与快照）；新增 C-PC-13、`over_release_mode` 快照列、`service_acceptance_required`；OQ 扩至 8 项 |
| v1.3 | 2026-11-16 | 深挖 Oracle Fusion Procurement：新增 §16.9（BPA / CPA / Procurement Contract 三对象、额度四件套、释放硬拦、Procurement BU、BPM 审批、服务行、Closed→Reopen）；据此新增 `amount_limit` / `min_release_amount` / `is_frozen` 三列与 C-PC-14~16，扩 G-PC-5 / G-PC-11 口径，补 §5.1 冻结/到期说明、D8 差异项、OQ-9 |
| v1.4 | 2026-11-16 | 计费计划 / 付款计划 / 定价 / 金额计算专项：新增 §17（平台现状、付款链路、定价链路、金额链路、上下游、裁定、缺口）；确认无采购计费计划与独立付款计划对象（A15）、取价复用 `PurchasePricingService._resolve`（A16）、金额唯一内核 `compute_line_amounts`（A17）；行新增 `price_source`，期次金额改为派生口径 |
| v1.5 | 2026-11-16 | Fusion / SAP 双产品对照：新增 §18（付款四类款项落点、数量价格分段与累计口径、取档算法、覆盖开关、三层额度与释放台账、税延后）；新增 A18~A20、OQ-10/11；补 §17.2 四类款项表、§17.3 价格差距表、§17.4 税额口径、§17.7 缺口 |

---

## 16. 头部产品对标附录（v1.1 证据）

> 取证方式：公开文档 + 产品帮助页（2026-11-16 检索）。「未证实」项不用于决策。

### 16.1 法人 / 组织层级

| 产品 | 事实 | 对本设计的含义 |
|---|---|---|
| SAP S/4HANA | 采购合同头带 Company Code（`EKKO-BUKRS`），另有采购组织 / 采购组 | 合同必须能落到法人 ⇒ OQ-1 建议落列 |
| Microsoft D365 | 采购协议记录按法人（company-specific）隔离；界面不强制再选法人 | 法人是单据隐含维度 ⇒ 允许「派生默认」而非必填 |
| Oracle Fusion | 采购协议以 Procurement BU 为所有者，可授权多个 Requisitioning / BillTo BU；不是法人维度 | 组织与法人可解耦 ⇒ 用 nullable + 校验，而非双必填 |

### 16.2 审批阈值

| 产品 | 事实 | 含义 |
|---|---|---|
| SAP | 值型合同的 release strategy 以金额特征（如 `CEKKO-GNETWR`）区间判定，落入区间才要求审批 | 阈值是「金额矩阵/区间」，方向为达到即升级 |
| Oracle | 金额须超过审批人额度才需其审批（Purchasing 审批设置） | 方向一致：低于额度免审 |
| D365 | 金额条件可配置，方向未证实 | 不作决策依据 |

**结论**：阈值统一按「免审上限」解释，与销售合同 v280 的 C-R5 存量兜底语义一致。

### 16.3 合同类型

| 产品 | 类型 | 关键差异 |
|---|---|---|
| SAP | 数量合同（目标量）/ 价值合同（目标值，`WK`）/ 计划协议（含交货计划行） | 数量 vs 价值是「计量口径」，计划协议是「节奏」 |
| Oracle | BPA（有物料价格行，可 release）/ CPA（无行项目，仅条款） | 有行 / 无行是结构差异 |
| D365 | 4 种 commitment；classification 仅用于分组报表 | 类型不改变结构 |
| Coupa | contract-type 可自定义，另有 min/max commit、Master/Amendment | 类型是标签 + 参数 |
| Ariba | 采购 / 销售 / 内部工作区，含 master/sub、amendment | 版本与主从关系独立于类型 |
| Infor LN | 仅「特殊/普通」合同，行内含价格/物流/数量协议 | 类型极简 |

**结论**：自研侧用 `measure`（数量/价值）+ 期次表（节奏）表达，不为类型开新表；类型差异用 `type_definitions` 数据行承载（OQ-4）。

### 16.4 服务类合同

| 产品 | 事实 | 含义 |
|---|---|---|
| SAP | 合同行可用 item category D（服务）+ 服务规格 | 服务是一等行类型 |
| Oracle | BPA 行可为 Fixed Price Services；CPA 本身不是「服务专用」，而是无行项目条款合同 | 服务可走有行协议 |
| D365 | 类别金额承诺可覆盖服务采购类别 | 服务按类别承诺 |
| Ariba | 支持服务项层级（service item hierarchy） | 复杂服务可分层 |

**结论**：Wave A 放开「固定价服务」行与释放校验，工时/里程碑计费后置（OQ-3）。

### 16.5 释放控制

| 产品 | 事实 | 含义 |
|---|---|---|
| SAP | PO 引用合同带条款但**不强制**；超目标量仅消息 `MW456` | 默认软控（警告）为主 |
| D365 | Min/Max release amount 偏离仅提示；`Max is enforced` 才硬拦 | 硬/软由开关决定 |
| Oracle | BPA 有 `Amount Limit` / `Minimum Release Amount` 字段，**超额或低于最小额在 Validate / 提交审批时报错（硬拦）** | 字段存在且默认硬拦 |
| Coupa | `stop-spend-based-on-max-value` 开关 | 商业开关控制硬停 |

**结论**：`pc_over_release_mode`（`warn` / `block`）与头部一致，默认 `warn`；定价完整性（G-PC-14）仍硬拦，避免无价释放。

### 16.6 终止 / 恢复

| 产品 | 事实 | 含义 |
|---|---|---|
| D365 | Closed 可随时回 Effective | 关闭是业务完成，可重开 |
| SAP | 无 `terminated` 状态，用删除标记 / 冻结；completed 后靠改目标量 | 终止语义弱，偏「冻结」 |
| Coupa | terminated 为布尔 + status，撤销未证实 | 终止偏终态 |
| Ariba | Draft / Expired / Closed，恢复未证实 | 未证实不作依据 |

**结论**：把「业务完成（closed，可重开）」与「法律终止（terminated，不可恢复）」分离（OQ-5）。

### 16.7 来源

- SAP CDS `I_PurchaseContract` / `PURCHASECTR_D` 字段说明（Company Code）
- SAP 消息 `MW456`（超合同目标量）
- Microsoft Learn《Purchase agreements》（D365）
- Oracle《What's the difference between a purchase order, a purchase agreement, and a contract agreement》《Create Blanket Purchase Agreements》、Purchasing 审批额度文档
- Coupa Contracts API 文档（min/max commit、terminated、stop-spend）
- Infor LN `tdpur3100m000` Purchase Contracts 帮助页
- SAP Ariba 合同工作区 / 服务项层级帮助页

### 16.8 代码级事实（类型 / 解析 / 参数 / 规则中心，C）

| 项 | 已核实事实 | 对本设计的含义 |
|---|---|---|
| 类型主数据 | `type_definitions` 以 `scope_bo + level` 隔离；`document_category` 9 值、`line_category` 10 值 | 采购合同只需种 1 头 + 2 行，共 3 行数据 |
| 行类型解析 | `LineTypeResolver` 支持 `scope_bo` 入参；按 `(specificity_rank, id)` 首个命中，全不命中回落 `default_type_id` | 不写新解析器，只种 assignment |
| 物料身份 | `items.item_type` 仅 `goods / service`，签发后冻结 | 合同行类型取粗粒度 2 类，细分类留给 PO |
| 计费方式 | `items.billing_method_default` 与 `sales_order_line.billing_method` 三枚举一致（`fixed_price / time_and_material / milestone`） | 合同行直接复用枚举，不新造 |
| 服务验收 | `purchase_order_line.service_acceptance_required` 已存在 | 合同行同名带出，释放即继承 |
| 参数解析 | `ControlParameterResolver` 四维、无快照；快照责任在写入方 | 合同自建 `over_release_mode` 快照列 |
| 规则中心 | 7 类描述源（BO YAML / 参数 / 行类型 / doc_flow / 审批 / 寻源 / 编号）；rule_key 统一生成 | 上线后 11 类条目自动出现，无需手工登记 |

### 16.9 Oracle Fusion Procurement 深挖（v1.3，C）

> 取证：Oracle 官方帮助（Create Blanket Purchase Agreements / Purchase Agreement vs Contract Agreement / Enterprise Contracts / Procurement BU 授权 / BPM 审批 / Work Confirmation）。

| # | 事实 | 对设计的含义 |
|---|---|---|
| F1 | 三对象分立：**Blanket Purchase Agreement（BPA）** 有行、可议价、可按价格分段；**Contract Purchase Agreement（CPA）** 无行、仅条款 + 金额；**Procurement Contract**（Enterprise Contracts）承载法律文本、条款库、电子签，可触发 BPA | 只做「可执行协议」一层（OQ-9 不拆）；法律文本用附件 + 备注，不建条款表 |
| F2 | BPA「必须有行」是文档级校验（must have at least one line = Yes）；CPA 行校验 = No，可无行 | 落 C-PC-14「`active` 前至少一行」；CPA 型无行合同的诉求用**单行 `measure='value'`** 表达 |
| F3 | 金额四件套：`Amount Agreed`（议定总额）/ `Amount Limit`（绝对上限）/ `Amount Released`（已释放，派生）/ `Minimum Release Amount`（单次下限） | 落 `amount_limit`（头）+ `min_release_amount`（头）+ 行 `contract_amount` + 派生已释放额；**不落 Amount Agreed**（头 `net_amount` 已是汇总，避免三处重复） |
| F4 | `Amount Limit` 不得低于已释放额；超额 / 低于最小额在 **Validate 与提交审批时报错（硬拦）**，不是软提示 | 落 C-PC-16（保存侧校验）+ G-PC-11 ②（释放侧双控）+ G-PC-5（最小额） |
| F5 | Frozen 是**标志位**（"frozen and modifications aren't allowed"），不在状态列表；Expired 由后台进程从 `end_date` 推进 | 落 `is_frozen` 布尔 + C-PC-15；到期用 `effective_to` 派生视图态，不新增状态（§5.1） |
| F6 | 协议归 **Procurement BU** 所有，可授权多个 Requisitioning / Bill-To BU；协议**无 Legal Entity 字段**；PO 的 Sold-to Legal Entity 来自请购 BU 所属账簿 | 落 `purchase_legal_entity_id` nullable + 派生 + G-PC-4 双方非空比对（与 OQ-1 一致），不强制双必填 |
| F7 | BPA / CPA 与 PO 同走 **BPM 审批**（条件 + 审批人序列，可按金额），Pending Approval → Approved / Open；Procurement Contract 另有独立合同审批 → Active / Pending Signature | 复用 `DocumentApprovalResolver` + `approval_policies`，不新造审批引擎（与 §5.2 一致） |
| F8 | 服务：BPA 行可为 **Fixed Price Services / Rate Based Services**；工作量确认（work confirmation）在 PO 侧（complex work PO + progress payment schedule） | Wave A 放开 `fixed_price` / `time_and_material`；`milestone` 依赖期次，Wave B（C-PC-13 / OQ-3 不变） |
| F9 | Procurement Contract 状态含 Draft / Pending approval / Pending signature / Sent for signature / Active / Under amendment / Hold / Canceled / Closed / Expired，且 **Closed 可 Reopen → Draft**；BPA/CPA 的 Closed 能否重开**未证实** | 落 `closed → active` 受控重开（C-PC-12）；电子签状态与 amendment 版本链不在本对象范围 |

**由此产生的 4 条设计调整**（其余与 v1.2 一致）：
1. 头加 `amount_limit` / `min_release_amount`，行保留 `contract_amount`，已释放额继续派生（F3/F4）。
2. `is_frozen` 布尔做修改锁，不新增第五状态；到期派生（F5）。
3. 新增「至少一行」校验（F2），避免空合同激活后被 PO 引用却无释放锚点。
4. 额度上限采用**硬拦 + 与 `pc_over_release_mode` 解耦**：`amount_limit` 超限恒拦（C-PC-16 保存侧 / G-PC-11 ② 释放侧），warn 只作用于「行 `contract_amount` / `contract_qty` 超量」（F4 与 §16.5 结论的分层）。

---

## 17. 计费计划 / 付款计划 / 定价 / 金额计算（v1.4 代码级研究）

> 取证方式：直接读工作树代码（`meta/schemas/`、`meta/services/`、`meta/migrations/`、`meta/core/rounding.py`）。标 `C` 的行为均为代码已核实；未定位到的写「未证实」。

### 17.1 平台现状：能力都在「订单 / 发票」层，不在合同层

| 能力 | 平台实现 | 挂载对象 | 状态枚举 | 生成方式 | 证据 |
|---|---|---|---|---|---|
| 计费计划（billing plan） | `billing_plan_service.py` 写 `sales_order_schedule`（`schedule_kind='billing'`） | **销售订单（仅销售侧）** | `planned / confirmed / completed / cancelled` | 订单确认时自动；已确认订单可 `sales_order.generate_billing_plan` 补生成 | `billing_plan_service.py` L8-23 / `billing_plan_actions.py` L47-63 |
| 到货 / 服务计划 | `purchase_order_schedule` | 采购订单 | 同上 | 手工 / 确认 | `purchase_order_schedule.yaml` L10-14：**kind 只有 `delivery` / `service`，无 billing** |
| 付款条件 | `payment_term` + `payment_term_line`（占比 / 偏移月 / 固定日 / 折扣天） | 主数据 | active | 手工维护 | `payment_term.yaml` / `payment_term_line.yaml` |
| 应付期次 | `vendor_invoice_schedule`（`invoice_id` / `payment_term_line_id` / `ratio_percent` / `due_date` / `amount` / `amount_applied` / `status`） | **应付发票** | 期次状态机（计划→到期→核销） | 发票生成时按付款条件铺开 | `vendor_invoice_schedule.yaml` L13-190 |
| 应收期次 | `customer_invoice_schedule` | 应收发票 | 同构 | 同上 | 同名 schema |
| 合同期次 | `sales_contract_schedule`（`period_from/to` / `planned_qty` / `ratio_percent`） | 销售合同行 | `open / closed / cancelled` | 手工 | `sales_contract_schedule.yaml` L14-18；**无金额列** |

**三条结论**：
1. **采购侧不存在「计费计划」对象**——`purchase_order_schedule` 只有到货与服务两种 kind；供应商来票由 `vendor_invoice` 驱动，不需要我方排计费。
2. **「付款计划」不是独立对象**——它 = `payment_term`（条件）+ `PaymentTermScheduleService.compute_schedule()`（按基准日推算到期日）+ 发票侧 `*_invoice_schedule`（期次事实）。合同层只携带 `payment_term_id`。
3. 合同期次（销售/采购）**只表达承诺节奏**，不落金额、不驱动发票——与 §3.3 口径一致。

### 17.2 付款计划的真实链路（采购侧）

```
purchase_contract.payment_term_id
        ↓（带默认值）
purchase_order.payment_term_id
        ↓（收货/服务确认后开票）
vendor_invoice（头带 payment_term_id）
        ↓ PaymentTermScheduleService.compute_schedule(base_date, amount, term_id)
vendor_invoice_schedules（ratio_percent / due_date / amount）
        ↓ 付款核销写 amount_applied + status
```

- 生成规则：分期占比合计必须 = 100%，按 `seq` 排序，按「偏移月 / 固定日 / 折扣天」推算 `due_date`（`payment_term_schedule_service.py` L116-144，C）。
- 快照语义：**已生成的期次不因付款条件修改而重算**；改条件只影响之后新开的发票（否则历史到期日漂移）。
- 对合同的含义：合同**不落** `due_date` / 分期金额；合同改 `payment_term_id` 只影响尚未开票的释放（G-PC 不拦，属业务正常调整）。

**四类款项的产品落点（Fusion / SAP 交叉验证，S）**：

| 款项 | Fusion | SAP | 本项目落点 |
|---|---|---|---|
| 付款条款 | 协议头 Payment Terms | `EKKO-ZTERM`（头，行无） | 合同头 `payment_term_id` |
| 预付款 | Payables **Prepayment 发票**（可冲销后续发票） | `F-47` 预付款请求 / `F-48` 实际预付款（特别总账） | 不落合同；后续由发票/付款域承载 |
| 进度款 | **PO 的 Progress Payment Schedule**（`lump sum` 按阶段 / `rate` 按工作量，需 complex work PO） | PO 行/分期付款条件 | 不落合同；PO 计划层（Wave 后） |
| 质保金 | **PO 行 / PO 计划的 Retainage Rate + Maximum Retainage Amount**，发票匹配时扣留 | 无标准合同字段（FI 侧处理） | 不落合同；PO 行字段（Wave 后） |

> 结论：**没有任何一家把预付款/进度款/质保金做在合同层**；合同只承载条款，四类款项各有落点（A18）。这与本项目「合同不建付款计划」一致。

### 17.3 定价链路（可复用，但不复用对外入口）

| 层 | 实现 | 关键点 |
|---|---|---|
| 规则表 | `purchase_pricing_determinations` | 维度 = `purchase_org_id` + `document_type_id` + `supplier_party_id` + 有效期，按 `seq` 命中 → `rate_table_id` + `agreement_scope`（local / global）（v179，C） |
| 价目表 | `rate_tables` / `rate_records` | 阶梯列 `qty_from` / `qty_to`；`price_break_cumulative` 参数控制「累计量」还是「分段量」口径（v179，C） |
| 解析顺序 | `PurchasePricingService._resolve()` L192-213 | local agreement → global agreement → quotation → rate_table → last_po → standard_cost → 无命中（C） |
| 来源常量 | L29-34 | `manual / agreement / quotation / rate_table / last_po / standard_cost`（C） |

**合同接线方式**：
- `_resolve(order, line, qty, price_date, location_id, currency, trace)` **只依赖头 dict 的 6 个维度**（`purchase_org_id` / `document_type_id` / `supplier_party_id` / `currency_id` / `price_date|order_date` / `deliver_to_location_id`），合同头可直接构造这些键 → **不写第二套定价**（A16）。
- **不复用 `price_line()` 对外入口**：它强绑 PO 表（`_load_line` / `_write_line`）且要求 `order.status='draft'`（L99-110，C）。
- 写回合同行：`unit_price` + `price_source`；**不落 `price_trace`**（合同无重取需求，避免大 JSON 列）。`price_source='manual'` 时取价不覆盖（与 PO 同口径）。
- 取价结果仍是「PO 行默认价」，PO 确认时按 R-PO-7 重新取价/快照（A8 不变）。
- 触发方式：合同行本地动作 `purchase_contract.price_line`（手工点「取价」），Wave B 可选；Wave A 允许直接录价并置 `price_source='manual'`，不阻塞。

**与 Fusion / SAP 的价格模型差距（S）**：

| 能力 | Fusion BPA | SAP 合同条件 | 本项目现状 | 处置 |
|---|---|---|---|---|
| 分段基数 | 数量（最小数量 + 价格/折扣 + ship-to + 有效期） | 数量/金额阶梯，`KSTBM`/`KSTBW` + `KBETR` | `rate_records.qty_from/qty_to` | 已有，够用 |
| 累计口径 | Cumulative（含历史已释放量）/ Noncumulative（仅本行） | `KZBZG` 阶梯基数 | `price_break_cumulative` 参数 | 已有，够用 |
| 取档方式 | 分段档位（落到某档取该档价） | `STFKZ`：A = 整量取档 / B = 分段累进 | **未区分** | OQ-10；Wave C 可加 `scale_type` 列，默认整量取档 |
| 价格覆盖 | `Allow Price Override` + `Price Limit`（限额内可改） | PO 参照合同后可改价，无标准硬锁 | 合同价仅作 PO 默认值（A8） | 一致；若需硬锁，新增 `price_overridable` + `price_limit`（OQ-11，后置） |
| 优先级 | 协议价 > 目录/供应商价目表（完整序列未证实） | 合同条件复制到 PO > 信息记录；货源清单不参与定价 | 已有 6 级解析链 | 一致 |

### 17.4 金额计算链路（唯一内核 + 币种精度）

| 环节 | 实现 | 口径 |
|---|---|---|
| 行算术 | `compute_line_amounts()`（`sales_order_amount_service.py` L99-143） | 入参 `qty` / `unit_price` / `tax_rate_percent` / `net_adjustment` → 出参 `net_amount` / `tax_amount` / `gross_amount`；两条路径（不含税价正向 / 含税价倒算）；`net_adjustment` 承接头折扣与附加费分摊（C） |
| 行精度 | `preview_line_values()`（L181-226） | 读 `currency_id → decimal_places` 与 `tax_code.rounding`；行级先舍入（C） |
| 舍入真源 | `meta/core/rounding.py` | 精度唯一真源 = `currency.decimal_places`（默认 2，上限 8）；方向唯一真源 = 字典 `rounding_mode`（`none/round/ceil/floor`，后三者映射 HALF_UP / CEILING / FLOOR）（C） |
| 头上卷 | `_header_amounts()`（L230-307） | 汇总行 `net/tax/gross` 后**再按币种精度舍入一次**；头金额 = 行汇总（对应 C-PC-4）（C） |
| 汇率 | `exchange_rate` / `exchange_rate_type` / `exchange_rate_date` | **只做快照，行金额函数内不换算**；统一换算入口未定位（未证实），合同与 PO 同口径处理 |

**合同复用方式**：守卫内已按销售合同样板调用 `compute_line_amounts`（`sales_contract_guard_service.py` L938-950，C）——合同照抄：行净额用于 G-PC-11 预演，头金额由服务层在写成功后回写 `net/tax/gross`，前端不参与计算。

**期次金额**：`ratio_percent × 行 net_amount`，派生不落列；若期次用 `planned_qty`，则 `planned_qty × unit_price`。二者都不写入 DB。

**税额口径（A20）**：Fusion 在协议层**不计税**（税在 PO 生成税行、发票按发票日重算）；SAP 合同/PO 只存净价 + `MWSKZ` 税码，税额在 `MIRO` 计算。本项目为与销售合同对称，合同仍落 `tax_amount` / `gross_amount` 快照（C-PC-4），但**明确标注「仅审批与展示，不作为开票依据」**；发票域按开票日重算，不读合同税额。

### 17.5 上下游完整链路（采购侧）

```
purchase_requisition ──(转单)──> purchase_order
                                    ▲
purchase_contract ──(doc_flow: contract_line_release)──┘
purchase_order ──> receipt ──> vendor_invoice ──(PaymentTermScheduleService)──> vendor_invoice_schedule ──> 付款核销
                    ▲
purchase_order_schedule(kind=delivery/service)   ← 收货 / 服务确认唯一挂载点

purchase_contract_schedule  ← 只做承诺节奏，不下发 PO
```

### 17.6 最终裁定

1. **不建** billing plan / payment plan 对象；合同只带 `payment_term_id`（A15）。
2. 期次**不落金额**，`milestone` 计费需「合同期次 + 发票期次」两层，Wave B 才放开（C-PC-13 不变）。
3. 行新增 `price_source`；不新增 `price_trace`（A16）。
4. 金额统一走 `compute_line_amounts` + `preview_line_values`，头金额服务层回写（A17 / C-PC-4）。
5. **不新增守卫规则**：付款、定价、金额均为复用现有能力，不产生新不变量；`price_source` 只在取价动作写，手工改价置 `manual`。

### 17.7 缺口与处置

| 缺口 | 现状 | 处置 |
|---|---|---|
| 采购侧计费计划 | 无对象 | **不做**（供应商来票，无需我方排计费） |
| 合同级付款计划（预付 / 按进度付款） | 无对象；Fusion 放 PO 计划 / 发票 Prepayment，SAP 放 FI 特别总账 | **不做**（与两产品一致）；若业务强制，Wave D 建 `purchase_contract_payment_plan`（仅预付/进度款） |
| 质保金（Retainage） | 无字段；Fusion 在 PO 行 | **不做**（属 PO/发票域）；Wave 后若需要，加 PO 行 `retainage_rate` + `retainage_max` |
| 阶梯类型（整量取档 / 分段累进） | 仅有 `price_break_cumulative`；SAP 用 `STFKZ` 区分 | **Wave C 可选**：`rate_records.scale_type`（默认整量取档），OQ-10 |
| 合同价不可覆盖 / 价格上限 | 无；Fusion 用 `Allow Price Override` + `Price Limit` | **后置**：`price_overridable` + `price_limit`，OQ-11 |
| 合同金额 → 发票金额联动 | 无直接边（经 PO / 收货） | **不做**（三单匹配属发票域） |
| 统一汇率换算入口 | 未定位 | 不做（与 PO 同口径，保持快照语义） |

---

## 18. Fusion vs SAP：计费 / 付款 / 定价 / 金额（v1.5）

> 取证：Oracle 官方帮助（Purchase Agreements / BPA Lines / Prepayments / Progress Payment Schedules / Retainage）与 SAP 帮助 + 表结构（EKKO / EKPO / KONP / EKAB / EKET / T052）。标 S 为产品事实，标「未证实」的不作为设计依据。

### 18.1 付款：四类款项，没有一家放在合同层

| 维度 | Oracle Fusion | SAP S/4HANA | 本项目 |
|---|---|---|---|
| 付款条款位置 | 协议头 `Payment Terms` | 抬头 `EKKO-ZTERM`（**行无**） | 合同头 `payment_term_id` |
| 分期推算 | 发票生成时按条款铺 `payment_schedule` | 分期付款条件在**主数据** `T052`，到期日 = 基准日 + 各期天数/比例，发票过账拆多条 `BSEG` | `PaymentTermScheduleService` 在发票侧铺 `vendor_invoice_schedule` |
| 预付款 | Payables `Prepayment` 发票（可冲销） | `F-47` / `F-48` 特别总账 | 不落合同（发票/付款域） |
| 进度款 | PO 的 `Progress Payment Schedule`（lump sum / rate，需 complex work PO） | PO 行 / 分期条件 | 不落合同（PO 计划层，Wave 后） |
| 质保金 | PO 行 / PO 计划的 `Retainage Rate` + `Maximum Retainage Amount` | 无标准字段（FI 处理） | 不做（PO 行，Wave 后） |

**含义**：A15/A18 成立——合同只存条款；期次/预付/进度/质保都在下游对象，避免合同成为「付款事实」的第二真源。

### 18.2 定价：数量分段 + 累计口径 + 覆盖开关

| 维度 | Fusion BPA | SAP 合同条件 | 本项目 |
|---|---|---|---|
| 分段基数 | 数量（最小数量 / 价格或折扣 / ship-to / 有效期） | 数量或金额阶梯（`KSTBM`/`KSTBW`） | `rate_records.qty_from/qty_to` |
| 累计口径 | `Cumulative` / `Noncumulative` | `KZBZG` 阶梯基数 | `price_break_cumulative` 参数 |
| 取档算法 | 落档取价 | `STFKZ`：A 整量取档 / B 分段累进 | **未区分（OQ-10）** |
| 覆盖控制 | `Allow Price Override` + `Price Limit` | PO 参照后可改价，无标准硬锁 | 合同价仅默认值；硬锁后置（OQ-11） |
| 到订单的传递 | 协议价 → PO（可覆盖） | 条件复制到 PO（`KONNR`/`KTPNR` 记来源） | 合同价 → PO 行默认价（A8） |

**含义**：A19 成立——价格表已覆盖分段与累计；缺的只有「取档算法」与「覆盖开关」，两者都是**配置增强**，不影响合同主结构。

### 18.3 金额：三层额度 + 释放台账 + 税延后

| 维度 | Fusion | SAP | 本项目 |
|---|---|---|---|
| 框架值 | `Amount Agreed` ≤ `Amount Limit`；`Minimum Release Amount` | 数量合同 `KTMNG`；价值合同 `KTWRT` / `ZWERT` | `measure` 二选一；`amount_limit` / `min_release_amount` |
| 释放台账 | `Amount Released`（滚动汇总） | `EKAB`（KONNR / KTPNR / EBELN / EBELP / MENGE / NETWR） | doc_flow 边 + 池视图 |
| 超限控制 | 超 `Amount Limit` **不能再创建 release**（硬拦） | 消息 `06042`，可由 `T160M` 配警告/错误，**逐行判断可能漏判** | 池级聚合 + `over_release_mode`（warn/block）+ `amount_limit` 恒拦 |
| 税额 | 协议层不计税；PO 生成税行，发票重算 | 只存净价 + `MWSKZ`；`MIRO` 计算 | 合同存快照（C-PC-4），标注**仅供审批展示**（A20） |
| 舍入 | 币种小数位（具体规则未证实） | 条件金额 + 货币小数位 | `currency.decimal_places` + `rounding_mode`（C） |

**含义**：A17/A20 成立——本项目在「超限控制」上优于 SAP 的逐行判断（池级聚合不漏判），但需保持与 Fusion 一致的「硬拦」语义；税额保留快照只为对称与审批可读。

### 18.4 五条最终结论

1. **付款归属**：合同只带条款；预付款/进度款/质保金分别落发票/PO 计划/PO 行（A18）。
2. **价格模型**：数量分段 + 累计/非累计已够；缺 `scale_type`、`price_overridable`、`price_limit` 三个配置项，后置（OQ-10/11）。
3. **额度模型**：Fusion 的 `Agreed ≤ Limit`、`超 Limit 禁 release` 与本项目 `amount_limit` + C-PC-16 + G-PC-11 双控同构；不需新增字段。
4. **税**：合同税额只作快照，开票重算（A20）；禁止发票读合同税额。
5. **释放台账**：doc_flow 边等价 Fusion Released / SAP EKAB，且天然避免 SAP 逐行漏判；保持现方案。

---

## 19. 实现记录（2026-11-16 执行，Wave A 完成）

### 19.1 迁移与文件清单（实际值）

| 项 | 落点 | 说明 |
|---|---|---|
| v286 | `meta/migrations/v286__purchase_contract.py` | 建 `purchase_contracts` / `purchase_contract_lines` + **11** 个索引（原计划 9，补 `idx_pc_supplier` / `idx_pc_document_type`） |
| v287 | `meta/migrations/v287__purchase_contract_links.py` | PO 头 `contract_id` / 行 `contract_line_id` + 2 索引，幂等 |
| v288 | `meta/migrations/v288__purchase_contract_type_seed.py` | 编号 `PC`、类型 `PC`/`PCL_STD`/`PCL_SVC`、兜底行类型分配、2 控制参数 |
| v289 | `meta/migrations/v289__purchase_contract_doc_flow_rule.py` | `purchase_contract_line_release`（14 列） |
| v290 | `meta/migrations/v290__purchase_contract_approval.py` | 策略 `PC_APPROVAL_DEFAULT` + 条件 + 步骤 + 2 权限码 |
| 守卫 | `meta/services/purchase_contract_guard_service.py` | C-PC-1~16 / G-PC-1~14 + 释放边 attach/reverse |
| 拦截器 | `meta/core/interceptors/purchase_contract_guard_interceptor.py` | priority=48，两处注册（server.py / app_builder.py） |
| 决策 | `meta/services/purchase_contract_approval_decision.py` | approve / reject 处理器 |
| Schema | `meta/schemas/purchase_contract.yaml`、`purchase_contract_line.yaml` | 6 个派生虚拟字段（`computed_by: doc_flow_consumed`） |

### 19.2 实现修正（与 v1.5 设计的差异）

1. **审批命中不强制回落 `draft`**：`closed→active` 重开同样要重走审批；命中时保持**原状态**并置 `approval_status=pending`，approve 处理器因此接受 `draft` 与 `closed` 两种起点（否则重开合同无法审批生效）。
2. **`closed` 允许手工关闭**：C-PC-6 的「余量为 0 或强制关闭」取后者实现——`closed` 不强制余量为 0，否则 C-PC-12「重开需余量 > 0」不可达。
3. **C-PC-5 阈值口径**：低于 `pc_approval_threshold` 免审；达到/超过时要求 `approved_by/at`（与销售合同 C-R5 一致）。阈值 0 表示全部需审批。
4. **G-PC-6 / G-PC-7 仅在建立或更换关联时判定**（`link_changed`）：合同关闭后不得卡死已关联 PO 的后续状态流转，与销售合同 G-6/G-7 同口径。
5. **超量/最小量仅在数量变化时判定**：避免改备注等无关字段触发 G-PC-1/G-PC-5。
6. **释放边 attach 参数修正**：`attach_edge(app_ds, platform_ds, rule_id, source_id, target_id, qty, target_item=..., unit=..., amount=..., currency=..., derived_by=...)`；`target_item` 带版本号（`行id#版本`）防止改量重放吞边；守卫支持注入 `platform_ds`（单测用）。
7. **C-PC-16 / G-PC-11 金额口径**：头 `amount_limit` 恒拦；行 `contract_amount` 按 `pc_over_release_mode` 快照决定 warn/block。
8. **派生余量按 BO 选池**：`computation_service._compute_doc_flow_consumed` 原写死 `sales_contract_line` + `POOL_SALES_CONTRACT`；现按 `object_type` 选择 `purchase_contract_line` + `POOL_PURCHASE_CONTRACT`，否则采购合同行 4 个余量字段会读销售池恒为「未释放」。

### 19.3 测试结果（2026-11-16）

| 文件 | 用例 | 结果 |
|---|---|---|
| `meta/tests/test_purchase_contract_guard.py` | 48 | 全绿 |
| `meta/tests/test_purchase_contract_doc_flow.py` | 5 | 全绿 |
| `meta/tests/test_document_approval.py` | 34（新增 4） | 全绿 |
| `meta/tests/test_bo_action_contract.py` | 39（新增 3） | 全绿 |
| `meta/tests/test_permission_coverage.py` | 3（覆盖 6 个采购合同权限码） | 全绿 |
| `meta/tests/test_purchase_order_guard.py`（回归） | 39 | 全绿 |
| `meta/tests/test_sales_contract_guard.py`（回归） | 39 | 全绿 |

### 19.4 Wave B 实施情况

- **已实施**：T5.4 合同行取价动作 `purchase_contract.price_line`（`meta/services/purchase_contract_price_action.py`）。`_ContractLinePricingAdapter` 继承 `PurchasePricingService`，把合同行映射为「订单行 + 订单头」形状（`contract_qty → qty`、`contract_date → order_date/price_date`），复用完整取价链路；写回仅 `unit_price` + `price_source`（合同行无 `price_trace` 列，写回时过滤），合同头无 `price_list_id` 故 `_write_order` 为空实现。仅草稿合同可取价（复用 `price_line` 的 draft 门禁，与 C-PC-7 一致）；手工行默认跳过，`force=true` 覆盖；无命中回落 `manual` 并保留原单价。
- **仍未实施**：期次计划（`purchase_contract_schedule`）、预付款/里程碑付款落发票、质保金，仍按 §18.1 留在下游对象。

## 20. agreement 类型 / 行类型 / 上下游复核（2026-11-17）

### 20.1 对标结论（只列差异维度）

| 维度 | Fusion | SAP | 本模型 | 结论 |
|---|---|---|---|---|
| 协议分层 | BPA（数量/金额，有行）/ CPA（金额，无行）/ 采购合同（法律文本） | 合同（数量合同 / 价值合同）+ 计划协议 | 单一可执行协议层，行级 `measure=quantity\|value` | 一致于 OQ-9（不拆 BPA/CPA），法律文本走附件 |
| 释放方式 | BPA → blanket release；CPA → 标准 PO 引用 | 对合同下达采购订单 | 普通 PO 头 `contract_id` + 行 `contract_line_id` | 一致；不引入独立 release 单据类型 |
| 行类型 | Goods / Services / Rate | 物料行 / 服务行 | `PCL_STD` / `PCL_SVC`，PO 侧 6 类按 category 映射（G-PC-9） | 一致（粗粒度） |
| 数量/金额控制 | 协议头/行 Amount、Quantity、价格阶梯 | 合同目标数量 / 目标价值 | 行 `contract_qty` + `contract_amount`；头 `amount_limit` / `min_release_amount` | 一致；价格阶梯未做（非目标） |
| 上游 | 请购 → 协议（自动寻源） | 采购申请 → 合同 | 请购 → PO 已有；请购 → 合同未做 | 已知差异，非本期目标（§1） |
| 下游 | 协议 → PO → 收货 → 发票 → 付款 | 合同 → PO → 收货 → 发票(ERS) | 合同 → PO → 收货/服务确认 → 发票；付款计划在 Wave B 下游 | 一致 |

### 20.2 复核发现的缺口（decision-complete）

**D-1 释放未校验计量单位一致（高危）**
- 现象：G-PC-1/5/11 直接比较数值，PO 行 `uom_id` 与合同行不同（如 箱 vs 件）时配额、超量、金额判定全部失真，且不报错。
- 决策：不引入 UOM 换算（平台无统一换算接入点），改为**同单位强校验**：合同行 `uom_id` 与 PO 行 `uom_id` 均非空且不等 ⇒ 抛 `G-PC-15`。
- 落点：`purchase_contract_guard_service.py::validate_line_write`，紧跟 G-PC-9；门禁 `link_changed or qty_changed`。

**D-2 释放未校验物料一致（高危）**
- 现象：PO 行可挂 `contract_line_id` 但 `item_id` 任意（行类相同即通过），承诺可被挪用到其他物料。
- 决策：合同行 `item_id` 非空且 PO 行 `item_id` 非空且不等 ⇒ 抛 `G-PC-16`；合同行 `item_id` 为空（服务/文本行）只校验行类。
- 落点：同函数、同门禁；`_load_contract_line` 的 SELECT 增补 `item_id`。

**D-3 服务行释放不带出服务期（中）**
- 现象：`line_defaults` 只带 uom/unit_price/tax_code/tax_rate/service_acceptance_required；PO 行有 `service_start_date`/`service_end_date` 却全丢。
- 决策：`line_defaults` 追加 `('service_start_date','service_start_date')`、`('service_end_date','service_end_date')`，仍「只填空不覆盖」。

**D-4 订单未继承/未校验业务实体（中）**
- 现象：`order_defaults` 带 `purchase_org_id`/`purchase_legal_entity_id` 但不带 `org_id`；G-PC-4 也不校验 `org_id`，合同与 PO 可跨业务实体。
- 决策：(a) `order_defaults` 追加 `('org_id','org_id')`；(b) G-PC-4 增加「`org_id` 双方非空且不等 ⇒ 抛错」，与组织/法人同口径（`link_changed`）。

**D-5 行类型自动分配依赖 `item_group_id`（低，不改）**
- 拦截器 `data.get('item_group_id')` 传入解析器，但 `purchase_contract_line` 无该列，正常 CRUD 恒为 None ⇒ 恒落默认 `PCL_STD`；与销售合同同款约定（前端可传瞬时参数）。如需按物料组自动分服务行，另立 OQ（按 `item_id` 反查 `items.item_group_id`）。

**D-6 价值型行仍强制 `contract_qty>0`（低，spec 既有决策）**
- 符合 C-PC-10「恒 > 0」；Fusion CPA 无数量概念，本模型以 1 占位。不改，仅文档标注。

### 20.3 确认不改动

- agreement 类型不拆 BPA/CPA/计划协议（OQ-9）；不新增 blanket release 单据类型。
- 价格阶梯、请购直连合同、预付款/里程碑、期次计划：维持 §1、§18.1 结论；Wave B 细化方案见 [spec-purchase-contract-wave-b-2026-11-17.md](./spec-purchase-contract-wave-b-2026-11-17.md)。
- `billing_method` 仅合同侧；PO 行无该列，服务计费由 `service_confirmation` 承接（既有链路）。

### 20.4 验证口径

- 新增：`test_purchase_contract_guard.py` +6（G-PC-15 正/反、G-PC-16 正/反、服务期带出、`org_id` 继承 + 不一致拦截）⇒ 54 例（实测 54 passed）。
- 回归：`test_purchase_contract_doc_flow.py` 5、`test_purchase_order_guard.py` 39、`test_sales_contract_guard.py` 39。
- 无新列、无迁移，不触发 `sync_schema` 漂移。




