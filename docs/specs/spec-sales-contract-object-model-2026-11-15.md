# 销售合同对象模型 Spec（Sales Contract Object Model）

> 版本：v1.14 草案 ｜ 日期：2026-11-16 ｜ 状态：待评审（Wave A 已落地：两张 schema + v277 建表 + v278 外键接线 + v279 释放规则 + 合同/订单守卫拦截器；Wave B 已落地：v280~v283 + G-9/G-10 + OQ-2/4/5；Wave C 主体已落地：v284 + `measure`/`contract_amount` + G-11/G-12；v1.8 冻结 Wave C 剩余四项决策并新增 G-13 + 派生列虚拟字段契约；v1.9 新增 C-R11/G-14 收口「未定价不占额」；v1.10 细化类型字典 / 行类型解析 / 规则模型六源并新增 Wave D；v1.11 落地 Wave D1/D2；v1.12 决议 OQ-11 并完成 D4/D5 核实；v1.13 更正 D4a 结论并立项 D4b / D5；v1.14 落地 D4b（状态目录 + 编号序列进规则中心））
> 上游契约：[spec-sales-order-billing-object-model-2026-11-07.md](./spec-sales-order-billing-object-model-2026-11-07.md)（D20 / #2301 / #2365 / #3427）
> 平台基线：`document:` 六件套（G13）、`doc_flow_rule`（v215）、`v_doc_flow_consumed_qty`、`type_definitions.scope_bo`（T-D20）、逆向档位 `REVERSAL_PROFILES`
> 样板：[spec-vendor-invoice-object-model-2026-11-11.md](./spec-vendor-invoice-object-model-2026-11-11.md)（「新对象零新机制」落地范式）
> 证据等级：`C` = 代码已核实；`S` = SAP 对标；`F` = Fusion 对标；`N` = 本期新增对标（Infor / Epicor / D365 BC / NetSuite）；`D` = 本 Spec 决策

---

## 0. 结论先行

### 0.1 一句话结论

销售合同**不复用** `sales_order` 对象，而是新建 `sales_contract` 头 / `sales_contract_line` 行两张事实表（Wave A），**只复用 L1 元模型**——`document:` 六件套、`doc_flow_rule` + 新池常量 `sales_contract`、编号序列、审计、逆向豁免口径全部沿用，**零新增机制**；`sales_orders` 仅新增两个 nullable 外键列完成接线。

### 0.2 采纳 / 不采纳

| # | 结论 | 采纳自 | 本 Spec 落点 | 证据 |
|---|---|---|---|---|
| A1 | 合同是**独立对象**（独立编号 / 独立审批 / 独立终止 / 独立有效期） | Infor LN `Sales Contracts`（Normal / Special 两类） | §3.1 | N |
| A2 | 合同的下游执行单据叫 **release**；累计 release ≤ 合同总量，差额为余量 | Epicor Kinetic（blanket + releases）、Infor CSI（Customer Order Blanket Releases）、SAP（target qty vs released qty） | §2 / §6 | N/S |
| A3 | 余量**不落缓存列**，由 doc_flow 边聚合推导 | 平台 `v_doc_flow_consumed_qty`（SAP `EKBE` 等价物） | §6.4 | C |
| A4 | 合同行**直接作为消耗源**（source），订单行作为目标（target），池 = `sales_contract` | SAP Contract → Release Order 的 VBFA 关系 + 平台 v215 六条规则的行级范式 | §6.1 / §6.5 | C/S |
| A5 | 订单挂合同通过**两个 nullable 外键**（头 `contract_id` / 行 `contract_line_id`），不做「同表内建 blanket」 | Infor LN（订单行录入合同号带出合同默认值与地址） | §3.4 | N |
| A6 | 合同必须落在 `type_definitions.scope_bo='sales_contract'`，编号走独立序列 | 平台 T-D20 口径 + IN-LN 独立编号 | §4 | C/N |
| A7 | 合同**不声明逆向能力**：它不产生库存/财务事实，终止 ≠ 冲销 | 平台闸 2-2 双向闭包口径 | §5.3 | C/D |
| A8 | 合同价作为订单价的**默认值来源**（快照在订单侧冻结），不在合同侧做定价引擎 | 平台 W0-R9「确认时冻结 unit_price」 | §3.2 | C |
| A9 | 期次计划（`contract_schedule`）后置到 Wave B，不阻塞 Wave A | NetSuite Billing Schedule / 平台 `customer_invoice_schedule.ratio_percent` | §3.3 / §9 | N/C |
| A10 | 状态机四态 `draft → active → closed / terminated`，不并入订单的五态 | 平台单据骨架 + Infor LN 合同生命周期 | §5 | C/N |
| A11 | 合同行「参照状态」= 未释放 / 部分释放 / 全部释放，由 doc_flow **推导**而非落列 | SAP 合同项 reference status（Not / Partially / Fully Referenced） | §3.2 / §6.4 | S |
| A12 | 本期把「商务框架 + 法务合同」合并为一个对象，不引入独立条款/签署层 | Oracle Fusion 分两层（Order Management `Sales Agreement` + `Enterprise Contracts`） | §13.2 / OQ-8 | F/D |

**不采纳（含理由）**

| # | 不采纳项 | 出处 | 理由 |
|---|---|---|---|
| N1 | 在 `sales_orders` 表内建 blanket（同表 + release 子行） | Epicor / D365 BC / Infor CSI | 需破例修改 `relationship.source_not_equal_target`（见 §6.3），成本高于建表；且合同状态与订单状态会合成 9 值并集，污染 Wave A 已上线单据行为 |
| N2 | SAP 式「同表 + `VBTYP` 单据类别」 | SAP SD | `type_definitions` 以 `scope_bo`（表）为作用域，权限/菜单按 BO 绑定；同表两类单据无法分权，属元模型级改造，不在对象级决策内夹带 |
| N3 | 合同头落 `released_qty` / `remaining_qty` 缓存列 | 直觉设计 | 与 doc_flow 边冲突（违反单一事实源）；平台已明确「不做 open_qty 通用视图，由使用方相减」 |
| N4 | 合同侧独立定价引擎 | 直觉设计 | 平台 W0-R9 已把价格快照冻结在订单行；合同只提供默认价，避免双引擎 |
| N5 | 合同对象自带逆向档位（冲销/红字） | 采购发票范式误用 | 合同无库存移动、无金额过账；强行声明 `reversal: true` 会触发闸 2-2 要求档位，属伪需求 |

### 0.3 决策推翻记录（必须显式记录）

| 被推翻项 | 原文位置 | 原文 | 本次处置 |
|---|---|---|---|
| **D20 合同对象** | [s8-customer-invoice-wave-a/spec.md](./s8-customer-invoice-wave-a/spec.md) L52 | `| D20 合同对象 | 不做 | 无合同外键、无合同金额校验 |` | **推翻**。条件已变：本期为合同提供独立对象与外键，D20 的「无合同外键」不再成立；D20 的「无合同金额校验」在 Wave C 重新评估 |
| `#3427 不要在 Wave A 造合同对象` | spec-sales-order-billing L3427 | 同原文 | **不否定时点判断**。本次为独立 Wave（合同波），不是「回到 Wave A 重做」；Wave A 的「订单即承诺载体」结论继续有效 |
| `#2301 contract_effective_date 暂缓` | 同上 L2301 | 暂缓 | **部分解除**：`effective_from / effective_to` 落在合同头；订单侧 `basis_point` 的 `contract_effective_date` 扩值仍在 Wave B/C |
| `#1863 无独立合同对象，只能用 order_date 近似` | 同上 L1863 | 近似 | **解决**：新增真实基准日来源 |
| `#2365 basis_point 扩 contract_effective_date 不改表` | 同上 L2365 | 只扩枚举 | **保持**，本次只提供数据源，不改 `basis_point` 枚举 |

---

## 1. 范围与非目标

### 1.1 范围（Wave A）

1. 新增 `sales_contract` / `sales_contract_line` 两张表与其 schema、守卫、页面。
2. `sales_orders` 新增 `contract_id`（nullable）、`sales_order_lines` 新增 `contract_line_id`（nullable）。
3. 新增 doc_flow 规则 `contract_line_release` + 池常量 `sales_contract`。
4. 合同 → 订单的「引用取值」（合同价 / 付款条件 / 有效期）与超量/过期/客户不一致三类守卫。

### 1.2 非目标

- 不做合同期次计划（Wave B）。
- 不做合同级收款计划、合同级信用额度、price agreement（Wave C）。
- 不做报价单（quotation）→ 合同 → 订单的三级转化；报价单仍是独立未来对象。
- 不做采购侧协议（`purchase_agreement`），避免两侧同时开工。
- 不做**价值合同**（按金额上限而非数量上限的合同）：Wave A/B 仅支持数量合同；Wave C 按 OQ-7 落地（`measure` 二选一 + `contract_amount`），Wave A/B **不预留空列**，见 §13.1 / OQ-7。
- 不改 `basis_point` 枚举、不改订单状态机、不改现有 doc_flow 规则。

---

## 2. 术语对齐（先统一口径，再谈字段）

| 术语 | 定义 | 不是什么 |
|---|---|---|
| **Blanket / 框架** | 一次谈定的**总量或总额** + 有效期 + 价格，本身不发货、不开票、不占库存 | 不是「审批放行」，也不是「主数据」 |
| **Release / 释放** | 从框架里**分次提货**的执行单据：本次数量、交货日期、独立发货与开票。**本平台落点 = 销售订单行**（§6.5），不是发货行 | 与 PLM/变更管理里的 `release`（发布可用）**同词不同义** |
| **Call-off** | 同 release，英国/北欧系 ERP 常用词（IFS / SAP 计划协议 `Delivery Schedule`） | 不是独立对象 |
| **合同（本期）** | **重生命周期**的协议：独立编号、独立审批、可终止、有效期、合同级价格/付款条件 | 不是 blanket 的同义词（blanket 通常无审批与终止） |

**判定规则（贯穿全 Spec）**：

> 协议具备「独立编号 / 独立审批链 / 可终止 / 独立有效期 / 合同级收款或价格协议」任一项 → **独立对象**；
> 全部不具备（纯「量的框架」）→ 才可退化为订单内 blanket。

平台侧的现实约束把这条规则进一步收敛成单一答案，见 §6.3。

---

## 3. 对象模型

### 3.1 `sales_contract`（合同头）

```yaml
id: sales_contract
name: 销售合同
document:
  number_field: contract_no
  business_date_field: contract_date
  state_field: status
  line_object: sales_contract_line
  line_parent_field: contract_id
  line_sequence_field: line_no
table_name: sales_contracts
display_name_field: contract_no
aspects: [audit_aspect]
semantics:
  meaning: 销售合同
  category: business_document
  business_key: [contract_no]
org_scope:
  mode: direct
  field: sales_org_id
  function: sales
  write_check: true
# 编号：平台无 schema 级 numbering 键，取号走 type_definitions.number_sequence_id
deletion_policy:
  mode: restrict           # 仅 draft 可删；非草稿一律 restrict
  cascade_delete:
    - sales_contract_lines
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 技术主键 |
| `contract_no` | string | 是 | 合同号，由 `type_definitions` 序列取号，生成后不可改 |
| `contract_title` | string | 否 | 合同名称（LN 的 `Description`） |
| `customer_account_id` | integer | 是 | 客户主数据（`target_bo: customer_account`，对齐 `sales_orders`）；`customer_sales_org` 提供组织级付款条件/币种覆盖 |
| `sales_org_id` | integer | 是 | 销售组织（数据范围 + 取价） |
| `org_id` | integer | 是 | 财务归属法人，与 `sales_org_id` 分列（对齐 `sales_orders`） |
| `document_type_id` | integer | 是 | `type_definitions`（`scope_bo='sales_contract'` + `level='header'`）；命名对齐 `sales_orders.document_type_id`，由该类型的 `number_sequence_id` 取号 |
| `contract_date` | date | 是 | 签订日（business date） |
| `effective_from` | date | 是 | 生效日；订单承诺日早于它则拒 |
| `effective_to` | date | 是 | 失效日；订单承诺日晚于它则拒 |
| `currency_id` | integer | 是 | 合同币种 |
| `exchange_rate` / `exchange_rate_type` / `exchange_rate_date` | float/string/date | 否 | 同 `sales_orders` 口径；rate≠1 时日期必填 |
| `payment_term_id` | integer | 否 | 合同级付款条件，缺省从 `customer_sales_org` 取 |
| `net_amount` / `tax_amount` / `gross_amount` | float | 否 | 行汇总**快照**（服务层回写，界面只读），对齐 W0-R7 |
| `status` | enum | 是 | `draft / active / closed / terminated`（§5） |
| `approved_by` / `approved_at` | integer/datetime | 否 | 审批落点；`active` 前必须填写 |
| `terminated_reason` | string | 否 | 终止原因（`terminated` 时必填） |
| `remark` | string | 否 | 备注 |

**服务层不变量（YAML 表达不了的部分）**

| 编号 | 不变量 |
|---|---|
| C-R1 | `contract_no` 生成后不可改；取号失败不回退（允许跳号） |
| C-R2 | `effective_to >= effective_from` |
| C-R3 | `status != draft` 后禁止删除；禁止改 `contract_no / customer_id / currency_id` |
| C-R4 | 合同总额 = Σ 行金额（任一行变更后重算回写头） |
| C-R5 | `active` 前必须存在审批记录（Wave A 最小实现：`approved_by/at` 非空） |
| C-R6 | `closed` 仅在「全部行余量为 0」或「手工强制关闭」时允许；`terminated` 允许任意时点，但记原因 |
| C-R10 | **（Wave C 契约冻结）** `measure ∈ {quantity, value}` **二选一**：`quantity`（默认）校验 `contract_qty`；`value` 校验 `contract_amount`（必填且 > 0）。**禁止同一合同行同时受两个上限约束**——SAP 按合同类型二分、D365 commitment 二选一、Fusion 只有金额，三家均无双控 |
| C-R11 | **（v1.9）** `measure='value'` 时 `unit_price` **必填且 > 0**：金额上限必须有定价判据，否则 G-11/G-12 失效、金额边静默记 0（对标 SAP 强制定价条件 / V1801「pricing incomplete」） |

### 3.2 `sales_contract_line`（合同行）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 技术主键 |
| `contract_id` | integer | 是 | 父键，`document.line_parent_field`；`hierarchy.parent_field` 同值 |
| `line_no` | string(6) | 是 | 行号，`document.line_sequence_field`，`^[0-9]{1,6}$`（对齐 `sales_order_line.line_no`，非 integer） |
| `line_type_id` | integer | 是 | 行类型（`type_definitions` `level='line'`），决定行表现；口径见 §14.8 |
| `item_id` | integer | 否 | 物料；为空时 `description` 必填（对齐 W0-R6） |
| `description` | string(200) | 否 | 说明 |
| `uom_id` | integer | 是 | 单位（恒必填，对齐 W0-R6） |
| `contract_qty` | number | 是 | **承诺总量**（框架量），`numeric_range: {gt: 0}` |
| `min_release_qty` | number | 否 | 单张 release（订单行）最小起订量，缺省 0 = 不限 |
| `unit_price` | number | 否 | 合同价；订单行未手工改价时作为默认值。**（v1.9）`measure='value'` 时必填且 > 0**（C-R11） |
| `tax_code_id` | integer | 否 | 税码（与订单行同源），带出 `tax_rate_percent` |
| `tax_rate_percent` | number | 否 | 税率快照，缺省由 `tax_code_id` 带出 |
| `net_amount` / `tax_amount` / `gross_amount` | number | 否 | 行金额快照（服务层计算），上卷合同头 |
| `line_from` / `line_to` | date | 否 | 行级有效期；为空继承头 |
| `status` | enum | 是 | `open / closed / cancelled`，默认 `open`（不用布尔 `closed`，对齐 `sales_order_line`） |
| `remark` | string | 否 | 行备注 |
| `contract_amount` | number | 否 | **（Wave C 契约冻结）** 价值合同上限，对齐 SAP `VBAP-ZWERT`；`measure='value'` 时必填、`numeric_range: {gt: 0}`，累计按**合同币种** |
| `measure` | enum | 是 | **（Wave C 契约冻结）** `quantity`（默认）/ `value`；一个合同行只能一种口径（C-R10） |

**`contract_amount` 与 `net_amount` 允许不等（v1.8 冻结）**：两者口径不同，不做相等校验。

| 字段 | 语义 | 来源 | 谁在使用 |
|---|---|---|---|
| `contract_amount` | **价值上限**：累计释放金额的天花板 | 手工录入（商务谈判结果） | G-11 唯一判据 |
| `net_amount` | **合同估值**：Σ 行金额快照上卷到头（C-R4） | 服务层计算 | 审批阈值（OQ-2） / 报表 |

原因：SAP `VBAP-ZWERT`（合同目标值）与行净值 `NETWR` 并列存在，超限消息 `06042` 只比较「目标值 vs 已释放值」，从不用净值充当上限。若把二者强制相等，等于要求「合同估值 = 承诺上限」，会让「先按 100 万签、实际只承诺 80 万额度」这类正常商务场景无法录入。**G-11 只认 `contract_amount`，禁止用 `net_amount` 兜底。**

**派生字段（不落列）**

| 派生项 | 口径 | 对齐 |
|---|---|---|
| `released_qty` | Σ 已释放（`pool='sales_contract'`） | SAP 合同项「已释放量」 |
| `remaining_qty` | `contract_qty − released_qty` | SAP「未释放量」 |
| `referenced_status` | `none`（=0）/ `partial`（>0 且 < 总量）/ `full`（=总量） | SAP 参照状态 Not / Partially / Fully Referenced |
| `released_amount` | **（Wave C）** Σ 已释放金额（`v_doc_flow_consumed_amount`，按合同币种） | SAP 价值合同「已释放金额」 |
| `remaining_amount` | **（Wave C）** `contract_amount − released_amount` | D365 `Max is enforced` |

以上派生项全部由 doc_flow 聚合推导（§6.4），**禁止**写成物理列——SAP 的合同目标量同样不被释放量覆盖，正是这一口径的原型（§13.1）。

**虚拟字段契约（v1.8 落地，`semantics.computed_by = doc_flow_consumed`）**

4 个派生项以 **虚拟字段**（`semantics: {virtual: true, computed_by: doc_flow_consumed}`）声明在 `sales_contract_line.yaml` 中，写路径按平台既有机制自动剥离，**不落列、不进 `sync_schema` DDL**：

| 虚拟字段 | 类型 | 取值 | 生效行 |
|---|---|---|---|
| `released_qty` | number | `v_doc_flow_consumed_qty.consumed_qty`（`source_bo='sales_contract_line'`、`pool='sales_contract'`） | 全部行（无释放时为 0） |
| `remaining_qty` | number | `contract_qty − released_qty` | 仅 `measure='quantity'`；value 行返回 null |
| `released_amount` | number | `v_doc_flow_consumed_amount.consumed_amount`（同 source/pool） | 全部行（无释放时为 0） |
| `remaining_amount` | number | `contract_amount − released_amount` | 仅 `measure='value'`；quantity 行返回 null |

计算由 `meta/services/computation_service.py` 的 `computed_by` 分发统一处理：对当前页的合同行 id 做**一次** `IN (...)` 批量查询，禁止 N+1。列表排序 / 过滤复用既有 virtual 字段机制（`query_service` 的 virtual sort / computed 分支），前端不再需要 `customFetcher` 自行拼接口。

### 3.3 `sales_contract_schedule`（期次计划，Wave B）

契约先冻结、实现后置，避免 Wave A 有机而无数据；**Wave B 已落地**（`v283` 建表 + G-10 守卫）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `contract_line_id` | integer | 父键 |
| `period_from` / `period_to` | date | 期次区间（`period_to >= period_from`，且落在合同行 `line_from` / `line_to` 内） |
| `planned_qty` | float | 期次计划量（与 `ratio_percent` 二选一，> 0） |
| `ratio_percent` | float | 期次比例（0, 100]，落点对齐 [`customer_invoice_schedule.ratio_percent`](file:///d:/filework/w12w14-worktree/meta/schemas/customer_invoice_schedule.yaml#L129) |

G-10：同一合同行的 Σ `planned_qty` ≤ `contract_qty`，Σ `ratio_percent` ≤ 100；已取消行不可计划期次。

超期次释放的处置（拦截 / 警告 / 允许顺延）按 OQ-4 统一收敛到 `sc_over_release_mode`（默认 `warn` 放行、超量即脱钩），期次对象本身不再单开开关。

**语义边界（2026-11-16 对标核实）**：本对象是**数量交付期次**（计划量 / 计划比例），与 Oracle Fusion 的 `bill plan`（**金额计费期次**，位于 Enterprise Contracts 合同侧、合同级创建且可跨行复用）**不是同一物**；计费期次仍由订单侧 `customer_invoice_schedule` 承载。因此**本期不做期次归属下发**（订单行不落 `schedule_id`、不按 `requested_date` 归期），超期次只走总量口径的 `sc_over_release_mode` 处置。「期次归属口径 + 期次余量对账」列为 Wave C 明确工作项（§12 R5）。

### 3.4 与 `sales_order` 的接线（两个 nullable 外键）

| 位置 | 新列 | 语义 | 是否必填 |
|---|---|---|---|
| `sales_orders` | `contract_id` | 订单所属合同头 | 否（无合同订单行为完全不变） |
| `sales_order_lines` | `contract_line_id` | 订单行对应合同行 | 否 |

**取数方向**：订单行保存 `contract_line_id` 后，由服务层「引用取值」带出 `unit_price / tax_rate_percent / uom_id / payment_term_id / 地址默认值`——与 Infor LN「订单行输入合同号后带出合同头默认值与地址」同构。带出后**仍是快照**，后续合同改价不回写订单（对齐 W0-R9）。

**为什么不加 `released_qty` 到合同行**：见 §6.4。

```mermaid
erDiagram
    sales_contract ||--o{ sales_contract_line : "1:N"
    sales_contract_line ||--o{ sales_order_line : "release (doc_flow)"
    sales_order ||--o{ sales_order_line : "1:N"
    sales_contract ||--o{ sales_order : "contract_id (nullable)"
    sales_contract_line ||--o{ sales_order_schedule : "间接：订单行再分批次"
```

### 3.5 三层骨架对照（与既有对象一致）

| 层 | 合同域 | 订单域 |
|---|---|---|
| 头 | `sales_contract`（承诺） | `sales_order`（执行） |
| 行 | `sales_contract_line`（承诺量） | `sales_order_line`（本次量） |
| 计划行 | `sales_contract_schedule`（期次，Wave B） | `sales_order_schedule`（交期批次） |

---

## 4. 编号与单据骨架

- 编号：`type_definitions`（`scope_bo='sales_contract'`，`level='header'`）→ `number_sequence_id`；**独立序列**，不与订单共用，避免跳号互相干扰。
- `contract_type` 的取值由 `document_type.document_role` + `document_category` 承载。**是否新增 `document_category='contract'` 值待评审（OQ-1）**；若不新增，Wave A 只用 `type_definitions` 分类，不参与发票侧方向判定。
- 审计：`aspects: [audit_aspect]`，`create: all` / `update: changed_only` / `delete: business_only`，与 `sales_order` 同口径。

---

## 5. 状态机与逆向

### 5.1 状态机

```
draft ──提交+审批──▶ active ──余量=0 或期满──▶ closed
                      │
                      └──强制终止(记原因)──▶ terminated
draft ──丢弃删除──▶ (物理删除，仅 draft)
```

| 转换 | 前置条件 | 副作用 |
|---|---|---|
| `draft → active` | 至少 1 行；`effective_to >= effective_from`；审批人非空 | 行冻结 `unit_price / tax_rate_percent` 默认值；开放「可被订单引用」 |
| `active → closed` | 全部行余量 = 0（自动）或手工关闭（需权限） | 拒绝新订单引用 |
| `active → terminated` | 任意时点 + `terminated_reason` 必填 | 拒绝新订单引用；**已释放的订单/发货/发票不受影响** |
| `draft → 删除` | `deletion_policy.mode=restrict` 的草稿例外 | 级联删行 |

### 5.2 与订单状态机的关系

合同状态**不下传**到订单状态。订单仍是自己的五态（`draft/submitted/confirmed/closed/cancelled`）。这是拒绝 N1「同表」的直接原因：混表会把两套状态机合成 9 值并集。

### 5.3 逆向豁免（重要）

合同**不产生**库存移动与金额过账，因此：

- schema **不声明** `reversal: true`；
- 不登记 `REVERSAL_PROFILES` 档位，也不进 `ORCHESTRATOR_ONLY_REVERSAL` 白名单；
- 闸 2-2 双向闭包因此不会要求合同提供逆向档位（这正是「不加伪逆向」的正确形态）；
- `terminated` 的语义是「剩余量报废」，**不是**「冲销已释放量」；已释放部分各自在原对象（订单/发货/发票）里走自己的逆向流程。

---

## 6. doc_flow 消耗模型

### 6.1 规则定义

| 项 | 值 |
|---|---|
| `rule_id` | `contract_line_release` |
| `source_bo` | `sales_contract_line`（被消耗方 = 合同**行**，与既有规则一致：source 一律是行 BO） |
| `source_id` / `source_item` | 合同行 `id` / `''`（`source_item` 仅用于「同源多目标」的物料维度，本规则留空） |
| `target_bo` | `sales_order_line` |
| `target_id` / `target_item` | 订单行 `id` / `''` |
| `quantity` | 订单行 `qty`（下单即视为一次 release） |
| `source_qty_field` | `contract_qty`（引擎当作**额度上限**做 Σ 校验，已核实） |
| `target_qty_field` | `qty` |
| `head_fk_field` | `order_id`（target 行所属单头；本规则不新建行，仅作溯源） |
| `pool` | `sales_contract` |
| `quantity_sign` | `normal`（红字由订单自身的反向派生，合同侧仅聚合） |

### 6.2 池常量

在 [`meta/core/doc_flow_schema.py`](file:///d:/filework/w12w14-worktree/meta/core/doc_flow_schema.py#L43-L47) 与 `POOL_BILLING / POOL_AP_MATCH` 并列新增：

```python
POOL_SALES_CONTRACT = "sales_contract"
```

命名理由：既有池名全部是**业务域名词**（`purchasing` / `inventory_receipt` / `sales_delivery` / `transfer` / `transfer_move` / `billing` / `ap_match`），`release` 是动词且与「释放 / 冲销」动作混淆，故取 `sales_contract`。禁止在服务/迁移里写字面量 `"sales_contract"`（沿用该文件的唯一事实源约束）。

### 6.3 为什么本方案不会撞 `source_not_equal_target`

`relationship.yaml` 的 `source_not_equal_target` 规则会真实阻断 `source_bo_id == target_bo_id`（见 [test_migrations_contracts.py](file:///d:/filework/w12w14-worktree/meta/tests/test_migrations_contracts.py#L242-L257)）。本方案中：

```
source_bo = sales_contract ≠ target_bo = sales_order
```

**天然满足**该规则，**无需破例**。这正是「独立对象」相对「订单内建 blanket」（`source_bo == target_bo == sales_order`，必须删规则）的成本优势。

### 6.4 余量计算

```
行余量 = contract_lines.contract_qty
        − v_doc_flow_consumed_qty(source_bo='sales_contract_line',
                                  source_id=<contract_line_id>,
                                  source_item='',
                                  pool='sales_contract')
```

- `v_doc_flow_consumed_qty` 口径 = `SUM(quantity WHERE status='active' AND quantity_sign='normal') − SUM(quantity WHERE status='active' AND quantity_sign='red')`；
- 不建 `v_contract_line_open_qty` 通用视图（平台已明确不做通用 open_qty 视图，源行数量在异构业务表，无法通用 JOIN）；
- 前端列表的「已释放 / 余量」列走 `customFetcher` 聚合，不落物理列。

> 与 SAP 的字段对应：`contract_qty` 是 `target quantity`，上述聚合结果就是 `released quantity`。

### 6.5 为什么 release 落订单行、不落发货行（二次确认结论）

平台既有 6 条 doc_flow 规则（[v215__doc_flow_stage2_rules.py](file:///d:/filework/w12w14-worktree/meta/migrations/v215__doc_flow_stage2_rules.py#L97-L150)）给出了直接证据：

| 既有规则 | source → target | `source_qty_field` | `pool` |
|---|---|---|---|
| `requisition_line_to_po_line` | `requisition_line` → `purchase_order_line` | `qty` | `purchasing` |
| `po_schedule_to_receipt_line` | `purchase_order_schedule` → `receipt_line` | `promised_qty` | `purchasing` |
| `receipt_line_to_inventory_txn` | `receipt_line` → `inventory_transaction` | `qty_received` | `inventory_receipt` |
| `so_schedule_to_shipment_line` | `sales_order_schedule` → `shipment_line` | `promised_qty` | `sales_delivery` |
| `allocation_to_transfer_line` | `demand_allocation` → `transfer_order_line` | `qty` | `transfer` |
| `transfer_order_line_to_issue_txn` | `transfer_order_line` → `inventory_transaction` | `qty` | `transfer_move` |

三条判定：

1. **订单行是销售侧唯一的空位**。6 条规则里没有任何一条消耗到 `sales_order_line`；销售侧只有「计划行 → 发货行」这一段，缺「上游协议 → 订单行」。合同恰好补这一环，形成与采购侧对称的两段链：请购行 →(`purchasing`)→ 采购订单行 / 合同行 →(`sales_contract`)→ 销售订单行。
2. **发货行挂的是计划行，不是订单行**。`shipment_line.schedule_id` 是唯一挂载点（`schedule_kind='delivery'`），`order_line_id` 只是冗余字段（[shipment_line.yaml](file:///d:/filework/w12w14-worktree/meta/schemas/shipment_line.yaml#L146-L161)）；合同若消耗发货行，`head_fk_field` 无法同时表达「订单 + 计划行」两层归属。
3. **落在发货等于放弃订单层约束**。订单层若不校验合同量，客户可反复下单且全部通过，直到发货才失败 —— 典型超卖。

对应实现调用点（与 `shipment_service._write_so_edges` 同构，[shipment_service.py](file:///d:/filework/w12w14-worktree/meta/services/shipment_service.py#L180-L192)）：

```python
# sales_order_service：订单行保存/确认后
if line.get('contract_line_id'):
    attach_edge(
        self.ds, self.platform_ds, 'contract_line_release',
        line['contract_line_id'], line_id, float(line['qty']),
        target_item=str(line_id),
        unit=str(line.get('uom_id') or ''),
        derived_by='sales_order_service',
    )
```

**结论：release = 销售订单行**。订单 → 发货沿用既有 `so_schedule_to_shipment_line`（池 `sales_delivery`），合同余量与发货余量是两套独立口径，不会双重消耗。

---

## 7. 守卫与校验（服务层不变量）

新增 `meta/services/sales_contract_guard_service.py`，形态对齐 `purchase_order_guard_service.py` / `sales_order_guard_service.py`。

| 编号 | 守卫 | 触发点 | 失败行为 |
|---|---|---|---|
| G-1 | 超量：Σ 已释放 + 本次 `qty` > `contract_qty` | 订单行创建/改量 | 拦截，提示剩余量 |
| G-2 | 有效期：订单 `requested_date` 落在 `[line_from \|\| effective_from, line_to \|\| effective_to]` 外 | 订单保存 | 拦截 |
| G-3 | 客户一致：订单 `customer_account_id` ≠ 合同 `customer_account_id` | 订单保存 | 拦截 |
| G-4 | 组织一致：订单 `sales_org_id` 必须在合同允许范围（Wave A：必须相等） | 订单保存 | 拦截 |
| G-5 | 单张 release 最小量：`qty < min_release_qty` | 订单行保存 | 拦截 |
| G-6 | 合同状态：仅 `active` 可被引用 | 订单保存 | 拦截 |
| G-7 | 行关闭：`status='closed'` 的合同行不可再引用（余量 0 自动关闭） | 订单保存 | 拦截 |
| G-8 | 合同删除：非 `draft` 一律拒绝 | 删除 Action | 拦截 |
| G-11 | **（Wave C）** 金额超限：Σ 已释放金额 + 本次 `net_amount` > `contract_amount` | 订单行创建 / 改量 / 改价 | 拦截；`sc_over_release_mode='warn'` 时脱钩放行 |
| G-12 | **（Wave C）** 金额型强制价格固定：`measure='value'` 时订单行 `unit_price` ≠ 合同行 `unit_price` | 订单行保存 | 拦截（对齐 D365 `Price and discount is fixed`）；改价即断链 |
| G-13 | **（v1.8）** 跨币种：订单头 `currency_id` ≠ 合同头 `currency_id` | 订单保存（新挂合同 / 订单币种变化） | 拦截；任一侧币种为空时 **fail-open** |
| G-14 | **（v1.9）** 定价完整性：`measure='value'` 的合同行释放时订单行 `unit_price` 为空 / ≤ 0 | 订单行保存 | 硬控拦截（与 G-12 同级，不挂 `sc_over_release_mode`）；单价 0 通常先被 G-12 拦 |

守卫全部走「拦截」而非「警告」，与平台既有 `sales_order_guard_service` 一致；如需软提醒，另开 OQ。

**金额型口径的两条已知限制（Wave C 实现必读）**

1. **未定价行不占额**：`net_amount = 0` 时不写金额边、同时跳过 G-11（降级为 warn 且 `logger.debug`），否则每张新建订单行都会误判超限。**（v1.9 已收口）** C-R11 要求价值合同行必须有 > 0 的单价，G-14 要求释放该合同行的订单行必须有有效单价——两道闸保证「价值合同链路」不存在未定价行；`net_amount=0` 仅剩免费行 / 数量合同的合法场景。
2. **改价必须反冲**：`sync_release_edge` 当前只检测 `qty` / 链接 / 取消变化（[sales_contract_guard_service.py](file:///d:/filework/w12w14-worktree/meta/services/sales_contract_guard_service.py#L524-L526)），不检测金额变化。价值合同上线前**必须先补** `amount_changed` 判定，否则改价后旧金额边不反冲 → **静默错账**（余额永久偏低且无报错）。

> 上述 ② 已由 `cd63fb09` 补 `amount_changed` 修复；③「跨币种不可比」已由 **G-13** 前置拦截（不再靠文档约定）；①「未定价不占额」已由 **C-R11 + G-14**（v1.9）在价值合同链路上收口。

---

## 8. 权限 / 菜单 / 类型定义

| 项 | 值 |
|---|---|
| 权限码 | `sales_contract:read` / `sales_contract:write` / `sales_contract:approve`（双段式） |
| 角色 | 审批人角色独立于订单录入人——这是「独立 BO」的直接收益（同表方案无法分权） |
| 菜单 | 独立菜单项，挂在销售域下；不复用订单菜单 |
| `ui_view_config` | list / form / detail 三态必填；「已释放 / 余量」4 列直接绑定虚拟字段（`released_qty` / `remaining_qty` / `released_amount` / `remaining_amount`，`computed_by: doc_flow_consumed`），**不再走 `customFetcher`** |
| 类型定义 | `scope_bo='sales_contract'`，`level in (header, line)`，与订单互不共享 |

### 8.1 类型字典落地明细（v1.10 回写 v280 实际种子）

| 层级 | `code` | `name` | 关键属性 | 用途 |
|---|---|---|---|---|
| header | `CT` | 标准销售合同 | `scope_bo='sales_contract'`、`document_category='standard'`、`number_sequence_id→CT`、`default_type_id→CTL_STD` | 合同头唯一头类型；取号 `CT-{DATE:yyyymm}-{SEQ:5}`（按年重置） |
| line | `CTL_STD` | 标准物料行 | `line_category='material'`、`delivery_relevant=1` | 可释放为物料 / 免费 / 交货型订单行（G-1 行类匹配） |
| line | `CTL_SVC` | 服务行 | `line_category='service'`、`delivery_relevant=0` | 只能释放为服务订单行；交货型订单行直接拒 |

配套种子（同一迁移 v280）：

| 类别 | 内容 | 用途 |
|---|---|---|
| `line_type_assignments` | `CT + 通配物料组 → CTL_STD`（rank 1 兜底） | 行类型未显式指定时的保底命中 |
| `control_parameter_defs/values` | `sc_over_release_mode`（enum，默认 `warn`）/ `sc_approval_threshold`（decimal，默认 0 = 全量必审，OQ-2） | G-1 超量处置 / C-R5 审批门槛 |

> 合同**不启用** `free_of_charge` 行类型：承诺额不应由赠品行释放（与 G-14 / §9 P2 的免费行排除建议同向）。

### 8.2 行类型解析（Wave D / D1，v1.11 已接线）

`LineTypeResolver` 的解析链（单类型候选 → 物料组匹配 → `specificity_rank` → 回落 `default_type_id`）此前**未接入 `sales_contract_line` 创建流程**：`line_type_id` 在 schema 中 `required: true` 且无默认值，前端不传即报必填缺失。v280 已种好 `line_type_assignments`，缺的只是一次接线调用。**（v1.11 已接线）** 拦截器在合同行创建且未传 `line_type_id` 时调用 `SalesContractGuardService.default_line_type_id(contract_id, item_group_id)`，按 `CT` 的 `document_type_id` × 物料组解析；解析失败抛 `ValidationFailedError(rule='line_type_missing', field_name='line_type_id')`，不再退化为裸必填错误。


---

## 9. 分期计划

| 波次 | 内容 | 交付判据 |
|---|---|---|
| **Wave A** | 两张表 + 两个 nullable 外键 + `POOL_SALES_CONTRACT` + `contract_line_release` 规则 + 守卫 G-1~G-8 + 列表/详情页 | 合同可建、可审批、可被订单引用；超量/过期/客户不一致全部拦截 |
| **Wave B** | `sales_contract_schedule` + 期次校验 + 续签（新合同，池不复用）；**服务合同落地**：`CTL_STD` / `CTL_SVC` 行类型数据行、合同行 3 个服务字段、G-9 + G-1 行类匹配（§13.5 / §14.8） | 期次计划可维护并受 G-10 约束（**不下发**到订单行，见 §3.3 语义边界）；续签不继承旧合同余量；服务合同行可建、可释放为服务订单行、不可释放为交货行 |
| **Wave C** | **价值合同**（`measure='value'` + `contract_amount` + G-11/G-12/G-13，OQ-7，已落地）+ **派生列虚拟字段**（`computed_by: doc_flow_consumed`，v1.8）+ 合同级收款计划（B1）+ price agreement（B2）+ 期次归属 / 对账（B3）+ `basis_point=contract_effective_date`（B4） | 金额型合同可拦截超上限、改价与跨币种；余量/已释放列可直接排序过滤 |

**Wave C 剩余四项决策冻结（v1.8）**

| # | 事项 | 决议 | 理由 |
|---|---|---|---|
| B1 | 合同级收款计划 | **先模板派生，不建表**：订单挂合同时由合同头 `payment_term_id` 带出，期次由订单侧 `customer_invoice_schedule` 按付款条件生成；出现「合同级覆盖期次」的真实需求再建 `contract_payment_schedule` | `customer_invoice_schedule` 是**发票应收期次**（过账时按付款条件生成、只读），不是计费计划；合同侧再建一张同构表属双事实源 |
| B2 | price agreement | **不做独立对象**：合同行 `unit_price` 即协议价，订单行引用时快照（W0-R9） | 独立 price agreement 需要「协议→物料→价格表」三层，平台无对应元模型；合同价已能覆盖 |
| B3 | 期次归属 | **先累计量对账，不加外键**：查 `v_doc_flow_consumed_qty` 按合同行汇总，业务日期取订单行 `requested_date`；暂不加 `contract_schedule_id` | 复用 doc_flow 单一事实源，零新机制；绑定式归属需要期次外键 + 归期算法，收益低于复杂度 |
| B4 | `basis_point=contract_effective_date` | **被计费波阻塞**：`payment_schedule` / `basis_point` 仅存在于 [spec-sales-order-billing-object-model-2026-11-07.md](./spec-sales-order-billing-object-model-2026-11-07.md)，schema 未落地 | 合同侧已提供真实数据源（`effective_from`），扩枚举与生成逻辑随计费波一起做；本轮只加依赖标注 |


**Wave D 工作项（v1.10 新增，均为「已发现但未接线 / 双事实源」类问题）**

> **v1.15 收尾状态**：D1 / D2 / D4b / D5 已全部落地（含审批决策动作）；D3 已决（维持旁路，OQ-11=B）；D4a 已完成（v1.13 复核：声明早已存在）。D5 无遗留（前端徽标由 `enum_values` 颜色经通用详情页渲染，无需额外前端代码）。

| # | 事项 | 现状 | 交付判据 | 依赖 / 备注 |
|---|---|---|---|---|
| D1 | 合同行类型解析接线 | **已落地（v1.11）**：拦截器创建合同行时按「`CT` × 物料组」兜底解析，失败抛 `line_type_missing` | 合同行创建（UI / API / 导入）未传类型时按「`CT` × 物料组」解析出 `CTL_STD` / `CTL_SVC`；无命中时报明确错误而非裸必填失败 | v280 已种 `line_type_assignments`，零 schema 改动 |
| D2 | 金额内核纯函数化 | **已落地（v1.11）**：`_line_amounts` 下沉为模块级 `compute_line_amounts`，G-11 改调 `preview_line_values`（含税倒算 / 币种舍入 / 抬头分摊与落库同源） | 把 `_line_amounts` 函数体下沉为模块级纯函数，金额服务与 G-11 共用；新增「含税价 / JPY 舍入 / 清空价格」三用例 | 修复 G-11 对含税价订单的误拦；不改落库行为 |
| D3 | `doc_flow_rule` 补金额字段对 | 规则模型只有 `source_qty_field` / `target_qty_field`，金额边由守卫旁路 `attach_edge(amount=...)` 写 | **已决（v1.12）：维持现状**，不扩元模型；见 OQ-11 决议与复查触发条件 | 元模型级改动，需单独立项；当前无第二金额口径需求 |
| D4 | 规则中心 `state_machine` 读取入口 | 合同 YAML **已声明** `states` 目录（四态）+ 3 条 `state_transition`（开启/关闭/终止，均带 `ui_hints`）；`state_transition` 场景已 instrumented，规则中心 `bo_yaml` 来源已可见。真正缺口：`state_machine`（状态目录）与 `numbering`（取号序列）两个来源标 `not_instrumented` | **D4a 已完成**（v1.13 核实，无需改动）；**D4b 已落地**（v1.14：`states` 行 + numbering 只读适配器 + 视图页签） | 平台级已收口，`not_instrumented` 清零 |
| D5 | 审批接 `approval` 声明 | **已落地（v1.15）**：YAML `approval:` + `approval_status` 字段 + `v285` 迁移（列 + `SC_APPROVAL_DEFAULT` 策略）+ C-R5 真实审批 + 拦截器 `draft→active` 接线 | 按 PO 范式接线：YAML 声明 + 策略种子 + draft→active 解析 + 任务；评估见下 | 含 schema 变更 + 迁移；前端徽标待补（非阻塞） |

**D4 / D5 技术核实（v1.13 复核，证据等级 B）**

**D4 拆两件**

- **D4a（已完成，v1.13 复核）**：`sales_contract.yaml` 第 647-684 行已声明三条正向迁移（`activate_sales_contract` / `close_sales_contract` / `terminate_sales_contract`，均带 `ui_hints`），与 §5.1「只给正向三条」一致；`state_transition` 场景在 `rule_scenarios.py` 已 instrumented，`_bo_yaml_descriptors` 全量输出 → 规则中心 `bo_yaml` 来源已可见。**v1.12 文中「缺 `state_transition` 规则」为误判，已更正**。
- **D4a 的行为边界**：合同未声明 `requires_state_machine`，平台写入守卫（`task_state_machine.require_transition`）不生效——本项只提供「声明 + UI 动作 + 规则中心可见」，不改现有写路径。若要把四态迁移变成硬校验，需显式声明并评估与 C-R5/C-R6 的重叠（`closed` 的「余量为 0」判定在守卫里，平台状态机表达不了）。
- **D4b（平台级，不在本合同波）**：`state_machine` / `numbering` 在 `meta/core/rule_scenarios.py` 既无 ScenarioSpec、也不在 `SOURCE_CARRIERS` → 落入 `NOT_INSTRUMENTED_SOURCES`，且 `rule_center_view` 校验禁止其出现在表格页签。合同侧 `CT` 取号真源是 `type_definitions.number_sequence_id` + `number_sequences`（`document_number_service._read_numbering`），合同无专属改动。立项见下。

**D5 审批接线**

- **机制已存在，无需新造**：`meta/services/document_approval_service.py` 的 `DocumentApprovalResolver`（多条件 AND、多策略取 priority 最大、金额分段在步骤、无命中 = 免审批、`approval_enabled` 组织级旁路）；注册唯一真源是 BO YAML `approval:`（`meta/core/approval_meta_loader.py`）。PO 范式：`purchase_order_guard_interceptor._resolve_submit_approval` 在 `draft→submitted` 解析策略 → `approval_status=pending` → after 建待办任务。
- **合同缺口**：无 `approval:` 声明、无 `approval_status` 字段；C-R5 只校验 `approved_by/at` 非空，属形式审批。
- **接线清单（5 步）**：① YAML 加 `approval: {table: sales_contracts, amount_fields: [net_amount, gross_amount]}`；② 迁移种 `approval_policy`（`scope_bo='sales_contract'`，门槛与 `sc_approval_threshold` 对齐）；③ 合同拦截器在 `draft→active` 调 resolver，命中置 `approval_status=pending` 并建待办，未命中按 `no_policy` 直通；④ 新增 `approval_status` 字段，C-R5 改为「pending 不可 active、approved 才可」；⑤ 测试覆盖免审批 / 命中阈值 / 驳回三例。
- **结论**：零新机制，但含 schema 变更 + 迁移 + 前端审批状态展示，建议「确有审批流需求」时单独立项（D5），不阻塞现有能力。

**立项 ①：D4b — 规则中心状态目录 + 取号序列可见（v1.14 已落地）**

- **目标**：规则中心 `sources` 中不再出现 `not_instrumented`；任意 BO 的 `states` 目录与 `number_sequences` 号段可在表格页签检视。
- **非目标**：不接 trace 求值（不新增 `ScenarioSpec` / handler，避免 `rule_trace_service` 连锁）；不改号段生成 / 占用逻辑。
- **交付物**：
  1. `meta/core/rule_scenarios.py`：`SOURCE_CARRIERS` 增 `'state_machine': 'bo_yaml'`（载体必须是 instrumented 场景）；新增 `READ_ONLY_SOURCES = ('numbering',)` 并计入 `_covered_sources()`——numbering 不接 trace，故单列只读来源。两者据此退出 `NOT_INSTRUMENTED_SOURCES`，`SOURCE_ORDER` 不动。
  2. `meta/services/rule_catalog_service.py`：① `_bo_yaml_descriptors` 追加 `states` 目录行（`rule_type='state_machine'`、`rule_key='bo_yaml:<bo>.state.<code>'`、`scope_bo=<bo>`、`detail={code, label, category, seq}`，与 validation 同范式挂 `bo_yaml`）；② 新增 `_numbering_descriptors(include_draft)` 读 `number_sequences` + `type_definitions`（`scope_bo` / `level='header'` / `number_sequence_id`），产出 `rule_type='numbering'`、`rule_key='numbering:<code>'`、`scope_bo=<单据类型 code>`、`detail={pattern, scope_fields, date_field, start_value, on_exhaust, document_types}`，注册进 `_ADAPTERS`；读取异常抛 `RuleCatalogError`，由 `_collect` 记 `error` 状态。
  3. `meta/schemas/rule_center_view.yaml`：追加 `state_machine`、`numbering` 两个表格页签，并把它们纳入 `all` 页签来源；`trace.scenarios` 不变。
  4. 测试：`test_rule_scenarios_registry.py`（两者已离开 `not_instrumented`）、`test_rule_center_view_contract.py`（页签与列标签覆盖）、新增 `test_rule_catalog_states_numbering.py`（内存库断言合同 4 条 state 行 + `CT` 号段 1 行 + 读取失败降级）。
- **验收**：`GET /api/rule-center/catalog` 的 `not_instrumented` 为空；合同页签可见 4 条状态、`CT` 号段可见；上述 3 个测试文件全绿。
- **风险 / 回滚**：视图校核对 `TRACE_SCENARIOS` 闭合要求严格，新增页签不得触碰 trace；回滚 = 还原 3 文件 + 1 YAML。无 DB 迁移。
- **落地记录（v1.14）**：`rule_scenarios.py` 增 `SOURCE_CARRIERS['state_machine']` 与 `READ_ONLY_SOURCES`；`rule_keys.py` 增 `numbering_key`，`DERIVED_RULE_TYPES` 补 `state_machine` / `numbering`；`rule_catalog_service.py` 的 `_bo_yaml_descriptors` 追加 `states` 行（`rule_type='state_machine'`、`source_tags=['state_machine']`、rule_key 沿用 `bo_yaml` 前缀）、新增 `_numbering_descriptors` 并注册进 `_ADAPTERS`、`_collect` 为 `state_machine` 记录读取状态；`rule_center_view.yaml` 增「状态机 / 编号规则」两个页签并纳入 `all`；`test_rule_center_view_contract.py` 把 not_instrumented 负例换成未知来源负例（该断言在 `not_instrumented` 清零后不再可触发）。测试：新增 `test_rule_catalog_states_numbering.py` 3 例通过、注册表 13 例通过、视图契约 37/38（唯一失败 `test_editable_items_expose_links` 为 worktree 库缺 `doc_flow_rule` 等表的环境问题，主工作树同一测试 38/38 通过）。

**立项 ②：D5 — 合同审批接线（v1.15 已落地）**

- **目标**：合同 `draft→active` 走平台审批策略——命中即 `approval_status=pending` + 待办任务，审批通过后才可生效；未命中一键生效。
- **非目标**：不做多级会签 UI；不改 `approval_policy*` 表结构；不改 PO 审批链。
- **交付物**：
  1. `meta/schemas/sales_contract.yaml`：加 `approval: {table: sales_contracts, amount_fields: [net_amount, gross_amount]}`；新增字段 `approval_status`（`not_required / pending / approved / rejected`，默认 `not_required`）。
  2. 迁移 `v285__sales_contract_approval.py`：`ALTER TABLE sales_contracts ADD COLUMN approval_status TEXT DEFAULT 'not_required'`；种 `approval_policy`（`scope_bo='sales_contract'`，步骤金额段默认对齐 `sc_approval_threshold`）。
  3. `sales_contract_guard_service.validate_contract_write`：C-R5 改为「`status=active` 时 `approval_status ∈ {not_required, approved}` 且 `approved_by/at` 非空」，`pending / rejected` 拒绝并回 `rule='C-R5'`。
  4. `sales_contract_guard_interceptor`：`draft→active` 调 `DocumentApprovalResolver`；命中置 pending 并在 after 建待办（复用 PO `_create_approval_task` 范式）；未命中置 `not_required` 直通。
  5. 前端合同详情展示 `approval_status` 徽标（沿用 PO 样式）。
  6. 测试：免审批（无策略）/ 命中阈值（pending 拦 active）/ 通过后 active 成功 / 驳回拒绝，共 4 例；回归合同守卫 35 例 + 订单守卫 113 例。
- **验收**：4 例新增 + 两套回归全绿；审批中心可见合同任务；`approval_enabled=false`（组织级旁路）时行为与现状一致。
- **风险 / 回滚**：C-R5 由「形式审批」变「真实审批」属行为变更——历史 `active` 数据因迁移默认 `not_required` 不受影响；`approved_by/at` 需在审批回调同步；回滚 = 撤拦截器分支 + 保留字段（向后兼容）。
- **落地记录（v1.15）**：
  1. `sales_contract.yaml`：增 `approval: {table: sales_contracts, amount_fields: [net_amount, gross_amount]}` 与 `approval_status` 字段（四枚举，默认 `not_required`，`ui.editable=false`，入审计 `update.exclude`）；`generated_schema.sql` 已 `sync_schema --generate` 重生成（`--check --against snapshot` 零漂移）。
  2. `v285__sales_contract_approval.py`：加列 `TEXT DEFAULT 'not_required'`；种策略 `SC_APPROVAL_DEFAULT`（`scope_bo='sales_contract'`、`trigger_action='submit'`、priority=100）+ 条件 `net_amount >= sc_approval_threshold 默认值` + 步骤 1（`role:sales_manager`，`any`）；播种 `sales_contract:approve/.reject` 权限码。幂等；回滚删策略、条件 / 步骤与权限码、保留列。临时库冒烟：`v178 → v285` 建种、二次执行全 `[SKIP]`、`verify OK`。
  3. `sales_contract_guard_service`：C-R5 改为——`active` 时 `approval_status` 有值则必须 ∈ `{not_required, approved}`；`approved` 另需 `approved_by/at` 非空（`not_required` 即免审批直通）；无 `approval_status` 的存量写路径（manage_api / Excel 导入）沿用 `sc_approval_threshold` 金额口径，旧 35 例行为不变。
  4. `sales_contract_guard_interceptor`：`crud_update` 且 `draft→active` 时先解析策略；**实现修正确认**——合同无 `submitted` 中间态，命中时把本次写入的 `status` 回落为 `draft`、仅置 `approval_status=pending`，否则 before 抛错会让 after 无法建待办。`after_action` 复用 PO 范式建 `tasks(type=approval)`（失败仅告警）。`approval_status=approved` 的决策回调不再重复解析（否则永远 pending）。
  5. `approval_task_service`：`APPROVAL_TASK_SPECS['sales_contract']`（表 `sales_contracts`、标题字段 `contract_no`、app `sales`）与 `DECISION_ACTIONS['sales_contract']`（`sales_contract.approve/.reject`）。新增 `meta/services/sales_contract_approval_decision.py`（照 PO 同款）：approve `draft→active` + `approved_by/approved_at`（审批人取 `approved_by` 参数 / 决策上下文 `actor`，缺失返回 `APPROVER_REQUIRED`），reject 保持 `draft` + `rejected`；重复决策同值 no-op，非 pending 返回 `INVALID_STATUS`；在 `bo_action_registrations` 注册两个 Action（`sales_contract:approve/.reject`），`v285` 同步播种对应权限码。
  6. 测试：合同守卫新增 4 例（免审批直通 / 命中 pending + 建待办 + pending 拦 active / approved 生效且缺审批人拒绝、回调不重解析 / rejected 拒绝），`test_sales_contract_guard.py` 39 通过；审批决策新增 5 例（approve 生效并盖章 / 缺审批人拒绝 / reject 保持 draft / 非 pending 拒绝 / 同值 no-op），`test_document_approval.py` 30 通过；回归 `test_sales_order_guard.py` 113、`test_purchase_order_guard.py` 39、`test_bo_action_contract.py` 36、`test_permission_sync_coverage.py` 5、`test_migrations_contracts.py` 17、`test_rule_catalog_states_numbering.py` 3 全绿。
  7. 前端合同详情徽标：由 `approval_status.enum_values`（label + color）经通用详情页渲染，无需额外前端代码（`src/` 无 `approval_status` 硬编码，与 PO 同一条渲染通路）。仅遗留：策略条件阈值是种子时快照，调整 `sc_approval_threshold` 需同步维护策略条件（仅影响存量写路径的兜底口径，不影响已种策略的命中判断）。

**Wave A 的迁移与配置清单**

1. `meta/schemas/sales_contract.yaml`、`sales_contract_line.yaml`
2. `meta/migrations/v2xx__sales_contract_tables.py`（建表 + 两个 nullable 列 + 索引）
3. `meta/migrations/v2xx__sales_contract_doc_flow_rule.py`（插 `doc_flow_rules` 行，范式对齐 `v254__vendor_invoice_doc_flow.py`）
4. `meta/services/sales_contract_guard_service.py` + 订单侧引用钩子
5. `meta/tests/test_sales_contract.py`、`test_sales_contract_guard.py`、`test_sales_contract_doc_flow.py`
6. 前端：`ui_view_config` + 菜单 + 权限码种子

---

## 10. 验收标准与测试点

| 编号 | 用例 | 期望 |
|---|---|---|
| T-1 | 建合同 3 行，总量 1000；开 2 张订单共释放 240 | 余量 760；`v_doc_flow_consumed_qty` = 240 |
| T-2 | 再释放 800（累计 1040） | G-1 拦截 |
| T-3 | 订单客户 ≠ 合同客户 | G-3 拦截 |
| T-4 | 订单承诺日 > `effective_to` | G-2 拦截 |
| T-5 | 合同 `terminated` 后建订单 | G-6 拦截 |
| T-6 | 订单行 `contract_line_id` 为空 | 通过（不强制挂合同） |
| T-7 | 订单行挂**数量合同行**后改价 | 允许；合同价不回写（W0-R9） |
| T-7b | 订单行挂**价值合同行**（`measure='value'`）后改价 | G-12 拦截（价格固定）；确需改价则先断链 |
| T-8 | 同一订单行重复派生 | 7 元组幂等键拦重复（`uq_doc_flow_idem`） |
| T-9 | 合同行 `closed=true` 后再引用 | G-7 拦截 |
| T-10 | 非 draft 合同删除 | G-8 拦截 |
| T-11 | 反向派生（订单取消）后余量 | 红字边生效，余量回补 |
| T-12 | 订单币种 ≠ 合同币种（挂合同时 / 后续改币种） | G-13 拦截；任一侧缺币种时不拦 |
| T-13 | 合同行列表读取 `released_qty` / `remaining_qty` / `released_amount` / `remaining_amount` | 虚拟字段按 doc_flow 聚合返回；quantity 行 `remaining_amount` 为 null，value 行 `remaining_qty` 为 null |
| T-14 | 价值合同行无单价 / 释放它的订单行无单价 | C-R11（合同行保存）与 G-14（订单行保存）分别拦截；数量合同行不受影响 |
| T-15 | 创建合同行不传 `line_type_id` | 按 `CT` × 物料组解析出 `CTL_STD`；配置缺失时报 `line_type_missing`（D1） |
| T-16 | JPY（0 位小数）价值合同：3 × 12.5 = 37.5、上限 37.8 | G-11 按内核舍入为 38 并拦截（旧估算公式会放行）（D2） |

> 测试唯一入口：`python d:\filework\test.py --file meta/tests/test_sales_contract.py`（禁 pytest）。

---

## 11. 风险与开放问题

**风险**

| # | 风险 | 缓解 |
|---|---|---|
| R1 | `sales_orders` 新增列影响既有 400+ 订单用例 | 两列均 nullable 且默认 NULL；守卫仅在 `contract_id` 非空时生效 |
| R2 | 合同价与订单价口径漂移 | 合同价只作默认值；订单确认即冻结（W0-R9），不做双引擎 |
| R3 | 合同终止后已释放量无法追回 | 明确写入语义：终止只关剩余量；已释放走各自对象逆向 |
| R4 | 一个订单行跨多合同行（拆分） | Wave A 禁止（一行一合同行）；如需拆分在 Wave B 讨论 |
| R5 | 期次计划后置导致 Wave A 无节奏约束 | Wave A 只做总量约束；Wave B 已交付期次维护 + G-10 静态约束（Σ 量 / Σ 比例上限），但**期次归属下发**与**期次余量对账**仍未做 → **Wave C 工作项**：① 定归属口径（期次绑定 vs SAP 计划协议式**累计量对账**；后者可复用 `v_doc_flow_consumed_qty`，零新机制，优先）；② 若采用绑定，订单行补 nullable 期次外键；③ 对账口径必须与 `customer_invoice_schedule`（**计费**期次）显式区分，禁止与 §3.3 **数量交付期次**混用（**v1.8 决议：采用方案 ① 的累计量对账，见 §9 B3**） |
| R6 | 价值合同的三个静默风险（Wave C 准入） | ① **未定价行不占额**：`net_amount=0` 时不写金额边且跳过 G-11 → **v1.9 由 C-R11 + G-14 在价值合同链路收口**（不再静默）；② **改价不反冲**：须先补 `amount_changed` 判定（现仅检测 qty / 链接 / 取消）→ 否则余额永久偏低且无报错（已修）；③ **跨币种不可比**：v1.8 起由 **G-13** 强制「合同币种 = 订单币种」，折算与四舍五入口径仍后置 |

**开放问题（OQ-1~OQ-11 全部决议完毕）**

| # | 问题 | 候选 / 决议 |
|---|---|---|
| OQ-1 | `document_category` 是否新增 `contract` 值 | **已定：B**（不新增枚举，仅用 `type_definitions`）。依据：SAP / Oracle / D365 均不以类别枚举判方向；零元模型改动 |
| OQ-2 | 审批是否强制 | **已定：B（按金额阈值可配）**。SAP 标准 SD 合同无内置审批（灵活工作流可选触发）、Oracle Enterprise Contracts 按 `estimatedAmount` 阈值、D365 无审批仅 Confirm 留痕。落地：低于阈值 `draft → active` 直通；`approved_by/at` 仅在阈值触发或人工审批后必填（Wave B 调整 C-R5，Wave A 保持全量必审） |
| OQ-3 | 有 active 合同时，订单是否**必须**挂合同 | **已定：A**（不强制）。SAP release order 参照合同可选、Oracle 协议属性可选、D365 允许同一订单混合有/无协议行 |
| OQ-4 | 超期次 / 超量释放的处置（Wave B） | **已定：B（默认警告放行，可按合同类型升级为硬控）**，并对齐 D365「超量即脱钩」：超出部分行断开 `contract_line_id` 转普通行。SAP 参考：V1501 默认警告、message control 可改错误（价值合同 06042） |
| OQ-5 | 续签模型（Wave B） | **已定：A（新合同 + `previous_contract_id` 链）**。NetSuite 到期自动生成新单、原合同保留；SAP 无标准前序链（复制新合同）。Wave B 补列 `previous_contract_id`，不改原合同有效期 |
| OQ-6 | 合同是否允许跨销售组织 | **已定：B（禁止）**。SAP 合同头单一 `VKORG`、Oracle 单一 Business Unit + Legal Entity、D365 按法人隔离；跨组织走合同副本 |
| OQ-7 | 是否支持价值合同（按金额上限而非数量） | **已定：分阶段**——Wave A/B 只做数量合同，**Wave C** 补 `contract_amount` + `measure` + G-11/G-12。**「复用同一累计释放模型」成立且比预期更省**：`doc_flow_edges` 已有 `quantity` / `amount` / `currency` 三列（v215）、`v_doc_flow_consumed_amount` 已存在（v254）、`attach_edge` 已支持 `amount` 参数；**无需新 rule / 新视图**，缺口只有「`_attach` 未传 amount/currency」与「改价不反冲」两处。**类型码纠偏**：SAP **SD 销售侧** `WK` = 价值合同（目标值 `VBAP-ZWERT`，超限消息 `06042`）；MM 采购侧 `WK` 才是数量合同、`MK` 为价值合同——两侧相反，勿混引；`QC` 非标准 SD 类型码，原表述作废 |
| OQ-8 | 是否引入独立「条款 / 签署」层 | **已定：A**（合并进 `sales_contract`）。Fusion 两层中的法务层（Enterprise Contracts）平台无法务域；未来另起 `contract_term`，不往本对象堆字段 |
| OQ-9 | 一个订单行是否允许多条候选合同行 | **已定：A**（允许候选、只能选一条）。Fusion 多协议行由用户择一；与 R4「一行一合同行」互为正证 |
| OQ-10 | **已定：方案 A（2026-11-15 已实现）** 订单行改量 / 删行 / 订单取消时按目标行反冲 | A. 补 `reverse_edges_by_target`（已采纳，§14.11）／B. 锁定 `qty` 只能取消重建／C. 不处理（不推荐） |
| OQ-11 | **已定：B（维持现状，守卫旁路写金额边）** | A. 扩规则模型两列（`source_amount_field` / `target_amount_field`）：金额与量同源，代价是元模型级改动 + 存量规则迁移／**B. 维持现状**（采纳）：守卫已保证边与金额一致，成本最低／C. 金额完全交给计费波（依赖 [billing spec](./spec-sales-order-billing-object-model-2026-11-07.md) 落地）。**复查触发条件**（任一出现再评估 A）：① 出现第二种金额口径（如折扣额、成本额）需要与量同源累计；② 需要按金额边做规则中心试算 / trace；③ 计费波落地后要求把金额边纳入统一规则模型 |

---

## 12. 附录：对标证据速查

| 产品 | 形态 | 本 Spec 的取舍 |
|---|---|---|
| Infor LN | 独立 `Sales Contracts`（Normal / Special）；订单可从 Contract / Quotation / EDI 自动生成；订单行录合同号带出合同默认值与地址 | 采纳 A1 / A5 |
| Infor CSI | `Customer Order Blanket Releases`（订单内释放） | 只取 A2 的「release」语义，不取实现形态 |
| Epicor Kinetic | Blanket Order + 每行多 releases（firm / non-firm） | 取 A2；不取「同对象」 |
| D365 Business Central | Blanket Sales Order + Recurring Groups 生成周期订单 | 取 A2 的「周期释放」概念，与 Wave B 期次对应 |
| NetSuite | 无合同单据：Sales Order + Billing Schedule + Renewals SuiteApp | 取 A9（期次后置）；续签对齐 OQ-5 |
| SAP SD | 同表 VBAK/VBAP + `VBTYP` 单据类别；合同有 target qty / released qty | 取 A4 / A3；**不取**同表（N2） |
| Odoo | 仅采购侧 blanket order，销售侧缺位 | 无采纳 |
| 用友 / 金蝶 | 独立销售合同对象 | 采纳 A1（与本方案同派） |

**关键判断**：头部产品两派并存（独立对象 vs 订单内 blanket），分界线是**协议生命周期强度**；在平台侧，`relationship.source_not_equal_target` 的强制校验把「订单内自引用」的代价抬高到「破例改规则」，因此本平台的收敛答案是**独立对象**。

---

## 13. 深度对标：Oracle Fusion 与 SAP（2026-11-15 二次研究）

### 13.1 SAP：三条更细的口径，正好补上本 Spec 的空白

**① 合同分两个正交类型**

| 类型 | 上限口径 | 本 Spec 处置 |
|---|---|---|
| 数量合同（Quantity Contract） | 目标量 `VBAP-ZMENG` | **Wave A 唯一支持** |
| 价值合同（Value Contract） | 目标值 `VBAP-ZWERT`；累计释放金额按**合同币种**折算（超限消息 `06042`） | Wave A/B 不支持；Wave C 按 OQ-7 补 `contract_amount` + `measure`。D365 为「数量或金额二选一 + `Max is enforced` + `Price and discount is fixed`」，Fusion 为头级 `commitment amount` + List Price ± Adjustment，两家均**强制价格固定** |

**② 释放量不覆盖目标量，靠文档流推导**

- 释放订单（Release Order）本身是**普通销售订单**，不是合同行下的子行；
- 释放量记在文档流（VBFA，等价平台的 `doc_flow_edges`）；
- 合同项参照状态：`Not Referenced → Partially Referenced → Fully Referenced`；
- **合同自身的目标量字段不被改动**。

→ 这是 §6.4「余量由 `v_doc_flow_consumed_qty` 推导、不落 `released_qty` 列」的直接原型，也是新增 `referenced_status` 派生三态（A11）的依据。

**③ 同表派的成立条件比想象中更严**

VBAK/VBAP 同时承载订单、报价、合同、计划协议，但每种都是**正式单据类别**（`VBTYP`），且共享同一套 SD 框架（定价、ATP、交货、开票、信用）。这是 SAP 能同表的**前提**。平台不具备：`type_definitions.scope_bo` 以表为作用域，权限/菜单按 BO 绑定。故 N2 继续不采纳。

**④ 计划协议是第三个独立概念（对 Wave B 有直接参考）**

Scheduling Agreement（LZ）走 delivery schedule / JIT schedule，用**累计量**（cumulative target / cumulative received）对账，而不是「期次余量」。Wave B 若采用「累计量对账」而非「期次余量」，可复用该口径，避免期次切换时的跨期归属争议。

### 13.2 Oracle Fusion：商务框架与法务合同是两层

| 层 | 产品能力 | 承载内容 | 与订单同域 |
|---|---|---|---|
| 商务框架 | Order Management **Sales Agreement** | 协议量/价、释放方式、被订单行引用 | 是（订单行保存所选协议行） |
| 法务合同 | **Enterprise Contracts** | 条款库、审批、签署、合规、义务跟踪 | 否（独立 offering） |

关键行为：订单行「选择 sales agreement」；**多条协议行同时适用时由用户择一**，不是系统自动匹配。

**两条影响**

1. **A12 / OQ-8**：Fusion 的「独立」其实是**两个对象**（商务 + 法务），我们只建一层是**主动简化**。必须记录：条款/签署/审批义务跟踪在 Wave A 不在本对象内；未来若要，另起 `contract_term`，不要往 `sales_contract` 里堆字段。
2. **OQ-9**：「允许候选、只能选一条」是 Fusion 既有口径，可作为 R4（禁止一行跨多合同行）的正面依据。

### 13.3 三派重新表述（含平台可移植性）

| 派别 | 代表 | 成立前提 | 平台可移植性 |
|---|---|---|---|
| A. 独立商务对象 | Infor LN、Fusion Sales Agreement、用友、金蝶 | 协议有独立生命周期 | **可移植**（本 Spec 采纳） |
| B. 订单内 blanket | Epicor、D365 BC、Infor CSI、NetSuite | 协议仅为量的框架，无审批/终止 | 不可移植（§6.3 规则阻断自引用） |
| C. 同表 + 单据类别 | SAP | 正式 `VBTYP` 类别 + 统一 SD 框架 | 不可移植（`scope_bo` 以表为作用域） |

**结论不变，但依据升级**：前一轮靠「生命周期强度」这一商业判断；本轮补上 SAP「目标量不被覆盖」与 Fusion「两层结构」两条**可验证实现口径**，分别固化 §6.4 与 OQ-8。

### 13.4 本轮对 Spec 的实际修订

| # | 位置 | 修订 |
|---|---|---|
| 1 | §0.2 | 新增 A11（参照状态派生）、A12（两层合并决策） |
| 2 | §1.2 | 明确「不做价值合同」 |
| 3 | §3.2 | 「不落列」升级为「派生字段」表，新增 `referenced_status` 三态 |
| 4 | §11 | 新增 OQ-7 / OQ-8 / OQ-9 |
| 5 | 本节 | 新增深度对标与三派可移植性判定 |

**证据说明**：SAP 侧「目标量 `VBAP-ZMENG`」「释放量记于文档流、目标量不被覆盖」「合同项三态参照状态」来自公开 SD 学习资料与表结构资料（`S` 级）；Fusion 侧「Sales Agreement 位于 Order Management」「Enterprise Contracts 为独立 offering」「多协议行择一」来自 Oracle 官方文档（`F` 级）。未逐一验证到具体表名/字段名的部分（如 Fusion 协议行表），本文只写行为不写表名，避免伪精确。

### 13.5 服务合同边界（SO = Solution Order 定位；2026-11-15 三次研究）

**定位前提**：我方 `sales_order` 对齐 SAP Solution Order——异构行编排单据（sales item / service item / service contract item / expense / spare part），释放后生成 follow-up 单据。`sales_contract` 是独立承诺对象，既可作为 SO 服务合同行（`CTL_SVC`）的生成目标，也可作为普通订单行的释放来源（§6）。

**头部产品的服务合同字段口径**

| 产品 | 服务期 | 计费方式 / 开票计划 | 执行 | SLA |
|---|---|---|---|---|
| SAP S/4HANA Service Contract | **行级** Duration / 日期 | **合同行**带 billing plan（periodic + ad-hoc），合同自行周期开票 | 经 contract determination 挂服务订单项 | 服务订单侧 |
| Oracle Service Contracts | 头存期限，行 / covered level 可独立 | **行级** billing frequency + invoicing rule（advance / arrears） | 不生成服务订单，按覆盖集走服务请求 | 覆盖行 milestone |
| D365 Field Service Agreement | **头级** start / end（一地点一合同） | 独立 `Agreement Invoice Setup` 周期开票 | 合同预生成工单 | 挂工单 |
| NetSuite | 无独立服务合同对象（SO + Billing Schedule / SuiteBilling） | 计费计划挂 SO 或行 | 无 | 无合同级 SLA |

**四条结论**

1. 服务期 + 计费方式落在**合同行**（三家一致）；开票计划是独立子对象；SLA 永远挂工单，不挂合同。
2. Wave B 落 `sales_contract_line.service_start_date` / `service_end_date` / `billing_method`，**不落** `billing_relevance`（Fusion Sales Agreement 行仅有 item / 价格 / 折扣 / 起止日，无任何计费开关；`billing_relevance` 是订单侧的计费执行语义 `delivery` / `plan`，由订单行自行判定），**不落**期次参数（`billing_period_count` / `billing_interval_months` / `billing_anchor_date` / `billing_proration`）——计费期次实例归订单侧 `sales_order_schedules`（A9 / N3）。此处「期次」专指**计费期次**，与 §3.3 的**数量交付期次** `sales_contract_schedule` 是两套东西。
3. **架构差异显式记录**：SAP 的服务合同在**合同行**带 billing plan 自行开票；Oracle Fusion 把计费外移到 **Enterprise Contracts 内的 bill plan**（合同级创建、可关联一条或多条 contract line）后自行开票；两者都**不经销售订单**。我方走「服务合同 → 释放服务订单行（`CTL_SVC` 只能释放为服务行）→ 订单期次开票」。这是 D365「合同预生成执行单据」的变体，Wave B 保持；`billing_method` 落合同行是**粒度下沉后的简化**（Fusion 为合同级 bill plan 共享多行，我方收敛为行级单枚举），Wave C 做合同级收款计划时需重新评估是否上移到头。若将来做纯订阅 / 纯服务合同，另起对象，不回填 `sales_contract`。
4. `CTL_STD` / `CTL_SVC` 为 Wave B 必落数据行；G-1 增加行类匹配（`delivery_relevant` 对齐，§14.8），并新增 G-9：`contract_line_id` 仅允许销售类订单行（服务合同项行用于生成合同，不消耗额度）。

**证据说明**：SAP S/4 Service Contract 行级 billing plan、Oracle 行级 billing frequency、D365 Agreement 的 invoice setup 与预生成工单、NetSuite 无独立服务合同对象均来自公开官方文档（`S` / `F` / `N` 级）。SAP 服务合同是否定义 visit、SLA 是否挂合同行等细节**未核实**，本文只写已验证部分。

---

## 14. 字段结构落地：六个元模型面逐一核对（2026-11-15 深度核对）

> 本节把 §3 的业务字段表翻译为平台真实可加载的结构，并记录本轮核对发现的 10 处口径偏差。证据等级 `C` = 已读代码核实（schema / store / DDL / migration），`D` = 本 Spec 决策。

### 14.1 六面清单（对象 / 关系 / 流程 / 类型 / 行类型 / 规则）

| 面 | 平台载体 | 合同侧落点 | 是否新增 |
|---|---|---|---|
| 对象 | `meta/schemas/<bo>.yaml`：`document` 六件套、`aspects`、`hierarchy`、`org_scope`、`deletion_policy`、`audit`、`semantics`、`fields`、`relations`、`indexes`、`ui_view_config`、`category_config` | 2 个新 yaml（头 / 行） | **是** |
| 关系 | schema `relations:` 段（`type: reference` + `cardinality`）+ `ui.relation` 父键推断 + `value_help` | 头→客户、行→头、订单行→合同行 | 是（只声明，不建表） |
| 流程 | `document:` 六件套（G13）+ `doc_flow_rule` 表（14 列）+ 池常量 | 六件套 + 1 条 `contract_line_release` | 是（1 条规则） |
| 类型 | `type_definitions`（`level='header'`：`document_category` / `document_role` / `number_sequence_id` / `default_type_id`），只读切片 BO `document_type` | 合同类型数据行 | 数据行，不建表 |
| 行类型 | `type_definitions`（`level='line'`：`line_category` / `delivery_relevant`），只读切片 BO `line_type`；确定表 `line_type_assignment`（单据类型 × 物料组 → 行类型，`specificity_rank` 小优先，未命中回落 `document_type.default_type_id`） | 合同行 `line_type_id` + 确定规则 | **否**（整面复用） |
| 规则 | ① YAML `constraints` / `enum_values` ② guard interceptor ③ doc_flow 引擎（幂等键 / 池消耗 / 冲销） | C-R1~C-R6 + G-1~G-8 | 否（复用机制） |

**落地结论**：新增只有「2 个 schema 文件 + 1 条 doc_flow 规则 + 若干类型数据行 + 1 个 guard interceptor」；对象/关系/流程/类型/行类型/规则六面里，有四面是纯复用。

### 14.2 本轮核对发现的 10 处口径偏差（已回写 §3 / §6）

| # | 原写法（本 Spec v1.0 初稿） | 平台真实口径 | 依据（`C`） |
|---|---|---|---|
| 1 | `customer_id` | `customer_account_id`，`target_bo: customer_account` | `sales_order.yaml` 客户字段 |
| 2 | `contract_type_id` | `document_type_id`（`document:` + `type_definitions` 统一命名） | `customer_invoice.yaml` / `purchase_order.yaml` |
| 3 | schema 级 `numbering:` 键 | **平台不存在此键**；取号 = `type_definitions.number_sequence_id` → `number_sequences` | `document_type.yaml` / metadata validator |
| 4 | `line_no` 为 integer | `string(6)` + `^[0-9]{1,6}$`（字符串保序，避免补零丢失） | `sales_order_line.yaml` |
| 5 | 行关闭用布尔 `closed` | 行用 `status` 枚举 `open / closed / cancelled`（默认 `open`） | `sales_order_line.yaml` |
| 6 | 裸 `tax_rate_percent` | `tax_code_id` 为主，`tax_rate_percent` 为其快照 | `sales_order_line.yaml` |
| 7 | 假设 schema 有 `validations:` | **不存在**：YAML 只表达 `constraints`（如 `numeric_range`）/ `enum_values` / `max_length`；业务规则必须在 guard interceptor | metadata schema 校验器 + 既有 `*_guard_service` |
| 8 | 行对象未声明 `org_scope` | 行走 `org_scope: {mode: chain, via: contract_id, host: sales_contract, field: sales_org_id, function: sales, write_check: true}` | `sales_order_line.yaml` |
| 9 | doc_flow 规则用**头 BO** 作 source（`sales_contract` + `line_no` 当 item） | 平台 6 条既有规则**一律以行 BO 作 source**；`source_item` 只用于同源多目标 | `v215__doc_flow_stage2_rules.py` |
| 10 | 池名 `release` | 既有池名全是业务域名词，`release` 是动词且与「释放/冲销」动作混淆 → 改 `sales_contract` | `doc_flow_schema.py` / v215 |

### 14.3 合同头字段矩阵（含默认值来源）

| 分组 | 字段 | 类型 | 必填 | 默认 / 取值 |
|---|---|---|---|---|
| 单据身份 | `id` / `contract_no` / `document_type_id` / `contract_date` / `status` | int / string(30) / int / date / enum | 是 | `contract_no` 由类型序列取号、`immutable`；`status` 默认 `draft`；`contract_date` 默认今天 |
| 组织与客户 | `customer_account_id` / `sales_org_id` / `org_id` | int | 是 | `sales_org_id` 取自当前用户默认组织；`org_id` 默认 = 销售组织对应法人 |
| 有效期 | `effective_from` / `effective_to` | date | 是 | 建议默认 `contract_date` / `+1 年`（可改，OQ-5） |
| 币种金额 | `currency_id` / `exchange_rate` / `exchange_rate_type` / `exchange_rate_date` / `net_amount` / `tax_amount` / `gross_amount` | int / number / string / date / number | 币种必填，其余可空 | 币种默认取 `customer_sales_org` 或组织本位币；rate≠1 时 `exchange_rate_date` 必填；三金额由行汇总回写、界面只读 |
| 商务条款 | `payment_term_id` / `contract_title` / `remark` | int / string / string | 否 | 付款条件默认取 `customer_sales_org` |
| 审批与终止 | `approved_by` / `approved_at` / `terminated_reason` | int / datetime / string | 否 | `active` 前两者必须非空（C-R5）；`terminated` 时原因必填（C-R6） |
| 审计 | `created_at` / `created_by` / `updated_at` / `updated_by` | datetime / int | 是 | `audit_aspect` 自动维护 |

**界面配置（三处必配，缺一校验不过）**：`ui_view_config.list`（合同号/客户/有效期/状态/总金额）、`.form`（按上表分组）、`.detail`（行子表 + 审批与终止卡片）；行对象 `ui_view_config` 配 `skip_auto_menu: true`；`category_config` 权限码 `sales_contract:create|update|delete`，不允许 `contract` 目录外的菜单项。

### 14.4 合同行与订单行逐字段对照（决定「接线能带出什么」）

| 语义 | 合同行 `sales_contract_line` | 订单行 `sales_order_line` | 引用取值方向 |
|---|---|---|---|
| 父键 | `contract_id` | `order_id` | — |
| 行类型 | `line_type_id` | `line_type_id` | 合同 → 订单（仅默认值，可改） |
| 物料 | `item_id` / `description` | `item_id` / `description` | 合同 → 订单 |
| 单位 | `uom_id` | `uom_id` | 合同 → 订单（订单改单位须换算校验） |
| 数量 | `contract_qty`（承诺总量） | `qty`（本次释放量） | 逐次累加到 `contract_qty` 上限（G-1） |
| 价格 | `unit_price` | `unit_price` | 合同 → 订单（订单侧冻结，A8） |
| 税 | `tax_code_id` / `tax_rate_percent` | 同左 | 合同 → 订单 |
| 金额 | `net/tax/gross_amount` | 同左 | 各自独立计算，合同金额不做订单校验（D20 保留该条） |
| 交期 | 无（`line_from/line_to` 是有效期，不是交期） | `requested_date` + `sales_order_schedule.promised_qty` | 订单独立排期 |
| 状态 | `status`（open/closed/cancelled） | `status` + `fulfillment_status` | 合同无履约状态 |
| 合同引用 | — | `contract_line_id`（nullable） | 订单 → 合同（反向） |

**关键细节**：合同行**不复制**订单的地址角色（`ship_to` / `bill_to`）、发货点、仓库、履约状态——合同不发货。这几类字段只存在于订单，避免「合同上填了但没人用」的假字段。

### 14.5 一个完整字段样例（订单行接线，可直接落 yaml）

```yaml
- id: contract_line_id
  name: 合同行
  type: integer
  db_column: contract_line_id
  nullable: true
  description: 引用的销售合同行（可空；空 = 非合同订单行）
  semantics:
    meaning: 所属合同行
    display:
      type: association
      target_type: sales_contract_line
      display_field: line_no
  value_help:
    source:
      type: bo
      target_bo: sales_contract_line
      value_field: id
      display_field: line_no
      code_field: contract_no
      apply_target_permissions: true
    behavior:
      multiple: false
      validation: true
      binding_strength: strict      # 合同行被删时阻断，配合行删除 restrict
      min_search_length: 0
    presentation:
      result_type: dropdown
      display_format: "{contract_no} / 行 {line_no}"
  ui:
    widget: select
    relation: sales_contract_line
    multiple: false
    clearable: true
```

`binding_strength: strict` 与合同行 `deletion_policy.restrict_on: [sales_order_lines.contract_line_id]` 成对使用：只有两处都配，才真正挡住「删合同行留下悬空引用」。

### 14.6 关系面（3 条 `relations` 声明）

```yaml
relations:
  - id: sales_contract_to_customer_account
    type: reference
    target: customer_account
    source_field: customer_account_id
    target_field: id
    cardinality: N:1
    description: 合同客户（客户删除 restrict）
  - id: sales_contract_line_to_contract
    type: reference
    target: sales_contract
    source_field: contract_id
    target_field: id
    cardinality: N:1
    description: 行属于合同（随头 cascade_delete）
  - id: sales_order_line_to_contract_line
    type: reference
    target: sales_contract_line
    source_field: contract_line_id
    target_field: id
    cardinality: N:1
    description: 订单行引用合同行（可空；引用失效 strict）
```

注意 `relations` 只描述**引用完整性**，不表达「合同行释放出订单行」的业务关系——后者归 doc_flow（§6），二者不要混写。

### 14.7 流程面：`doc_flow_rule` 真实 14 列取值

| 列 | `contract_line_release` 取值 | 说明 |
|---|---|---|
| `rule_id` | `contract_line_release` | 规则唯一键 |
| `source_bo` / `target_bo` | `sales_contract_line` / `sales_order_line` | 两端不同 BO，天然满足 `source_not_equal_target` |
| `source_qty_field` | `contract_qty` | 源侧额度字段 |
| `target_qty_field` | `qty` | 目标侧消耗量字段 |
| `pool` | `sales_contract` | 新增池常量（`POOL_SALES_CONTRACT`，§6.2） |
| `status` | `active` | — |
| `check_hook` | 空 | 引擎自带 Σ 校验（`active normal − active red ≤ contract_qty`），不需要 hook |
| `map_hook` / `create_hook` | Wave A 均为空 | 不做自动建单（release 由用户手工建订单） |
| `field_map` | `{}` | 不做字段自动搬运 |
| `copied_fields` | `[]` | 源行 `sales_contract_line` 无 `customer_account_id`（在合同头）；引擎要求声明字段同时存在于源/目标 BO，否则抛 `COPY_FIELD_MISSING` ⇒ 留空，客户一致性由守卫 G-3 在合同头层面校验 |
| `split_key` / `target_line_bo` | 空 | 无边拆分、无多行目标 |
| `head_fk_field` | `order_id` | 目标头外键（仅溯源，attach 模式不写目标行） |
| `display_fields` | `[line_no]` | 溯源展示取源行自有字段（`contract_no` 属合同头，不在源行） |

**已核实的两条引擎行为**（`C`，见 [doc_flow_derive_engine.py](file:///d:/filework/w12w14-worktree/meta/core/doc_flow_derive_engine.py#L312-L320)）：

1. `source_qty_field` 确实是**额度上限字段**：引擎读 `source_qty` 后在第 5 步做 `Σ(active normal) − Σ(active red) ≤ source_qty` 校验，违反整体回滚 —— 与 `contract_qty` 语义完全匹配，无需 `check_hook`。
2. **attach 模式不写目标行**：当 `target_data.id` 存在时，走 `target_id = attach_target_id` 分支，只 INSERT 边，不 UPDATE 订单行 —— 所以用户填的订单行 `qty` 不会被引擎覆盖。

### 14.8 类型面与行类型面

**类型（`type_definitions` 数据行，`level='header'`）**

```yaml
- code: CT
  name: 销售合同
  scope_bo: sales_contract
  level: header
  document_category: standard   # 是否新增 service 类别见 OQ-1
  document_role: contract
  number_sequence_id: <CT 独立序列>
  default_type_id: <CTL_STD>
```

**行类型（复用 `type_definitions` `level='line'`，不新建表）**：合同行 `line_type_id` 必填，取值由 `line_type_assignment` 按「单据类型 × 物料组」确定（`specificity_rank` 小者优先），未命中回落 `document_type.default_type_id`。Wave A 建议只启用 2 个行类型，不把订单的 7 类行整体搬入合同：

| 行类型 | `line_category` | `delivery_relevant` | 用途 |
|---|---|---|---|
| `CTL_STD` | `material` | 1 | 标准物料合同行（可释放为交货型订单行） |
| `CTL_SVC` | `service` | 0 | 服务合同行（只能释放为服务行，不建交货计划） |

`delivery_relevant` 是释放时 G-1 之外的第二道闸：订单行若为交货型而合同行为 `CTL_SVC`，直接拒。

> **v1.10 核实（缺口）**：上述解析链与兜底分配（`CT + 通配 → CTL_STD`）均已就绪，但 `LineTypeResolver` **尚未接入合同行创建流程**，`line_type_id` 必填且无默认值 → 目前依赖前端/调用方显式传值。修复项见 §8.2 与 §9 Wave D1。

**Wave B 落地清单（OQ 决议后，2026-11-15 确认）**：

1. 补 `CTL_STD` / `CTL_SVC` 两行 `type_definitions` 数据行（当前迁移 0 条，`scope_bo='sales_contract'`）+ `line_type_assignment` 至少一条兜底；`CT` 头类型的 `default_type_id` 指向 `CTL_STD`。
2. `sales_contract_line` 补 3 个服务字段（§13.5）：`service_start_date` / `service_end_date` / `billing_method`（枚举同订单：`fixed_price` / `time_and_material` / `milestone`），**不落** `billing_relevance`（订单侧计费执行语义，由订单行自行判定，§13.5 第 2 条）；**不补**期次参数。
3. 守卫：G-1 增加行类匹配（`CTL_SVC` ⇔ 订单行 `line_category=service`；`CTL_STD` ⇔ 交货 / 物料行），G-9 限制 `contract_line_id` 仅销售类行。
4. OQ-2 阈值审批、OQ-4 超量脱钩警告、OQ-5 `previous_contract_id` 三处一并排入 Wave B（§9）。
5. `sales_contract_schedule` 期次计划（§3.3）：`v283` 建表 + 2 索引；守卫 G-10（区间倒置 / 量比二选一 / Σ 超合同量与 100% / 期次越出合同行有效期）。
6. 合同行服务字段守卫 C-R8（`service_end_date >= service_start_date`、`billing_method` 枚举）与续签链 C-R9（`previous_contract_id` 自指 / 成环）随 Wave B 补齐。

### 14.9 规则面：三层承载（为什么 G-1~G-9 必须写代码）

| 层 | 能表达 | 不能表达 | 合同侧落点 |
|---|---|---|---|
| YAML `constraints` | `numeric_range` / `max_length` / `pattern` / `enum_values` / `required` | 跨表、跨行、状态迁移、聚合 | `contract_qty > 0`、`line_no` 格式、`status` 枚举 |
| guard interceptor | 任意查询 + 跨对象校验 + 状态机迁移 | 边的幂等与池消耗 | C-R1~C-R6、G-1~G-8 |
| doc_flow 引擎 | 幂等键、池消耗、冲销、来源追溯 | 业务准入（客户/组织/有效期） | §6 全部 |

> Wave A 真正要写的**新代码**只有 `sales_contract_guard_interceptor.py`（G-1~G-8 与 C-R1~C-R6）；其余六面都是声明或数据。这也解释了为什么本 Spec 坚持「零新增机制」。

**规则模型六源映射（v1.10 核实 `rule_catalog_service` 实际来源）**

| 来源 | 载体 | 合同落点 | 状态 |
|---|---|---|---|
| `bo_yaml / validation` | YAML `MetaRule` + 字段约束 | `measure` 枚举、`contract_qty > 0`、`line_no` 格式、`status` 枚举 | 已用 |
| `control_parameter` | `control_parameter_defs / values`（可按组织 / 单据类型 / 行类型 / 物料组特化） | `sc_over_release_mode`、`sc_approval_threshold` | 已用 |
| `line_type` | `line_type_assignments` | `CT × 物料组 → CTL_STD` | **配置有、调用未接**（D1） |
| `doc_flow` | `doc_flow_rule` + 池 `sales_contract` | `contract_line_release`：`contract_qty → qty`、`head_fk_field=order_id`、`display_fields=['line_no']`；`field_map / copied_fields / split_key / target_line_bo` 均空 | 已用（仅量；金额旁路，见 D3） |
| `approval` | BO `approval` 声明 | 仅 `approved_by / approved_at` 字段（C-R5） | 半落地（D5） |
| `state_machine / numbering` | 暂无统一读取入口 | 四态由 YAML 枚举 + 守卫实现；取号走 `number_sequences(CT)` | 规则中心不可见（D4，标 `not_instrumented`） |

> **规则模型的不对称**：`doc_flow_rule` 只有量字段对，金额（`amount` / `currency`）靠守卫 `attach_edge` 旁路写入。这是 G-11/G-12/G-13/G-14、`amount_changed` 反冲与跨币种校验整条复杂度的根源；是否把金额提升为规则模型一等公民，见 OQ-11 / D3。

### 14.10 刻意不落字段的清单（裁剪决策）

| 不加的字段 | 原因 | 关联 |
|---|---|---|
| `released_qty` / `remaining_qty` / `referenced_status` | 派生，落列即与 doc_flow 冲突 | §3.2 / §6.4 |
| 定价过程 / `pricing_*` | 合同只提供默认价，引擎在订单侧 | A8 / N4 |
| 地址角色（`ship_to` / `bill_to`） | 合同不发货，地址从客户档案带出 | §14.4 |
| `fulfillment_status` / 发货点 / 仓库 | 合同不履约 | §14.4 |
| `contract_amount`（价值上限） | Wave A/B 不加；Wave C 按 OQ-7 随 `measure` 一起落（§3.2），不提前预留空列 | §1.2 / §3.2 / OQ-7 |
| 条款库 / 签署状态 | 条款层留给独立对象 | A12 / OQ-8 |
| 逆向档位字段（`reversal_*`） | 合同无库存/财务事实，终止 ≠ 冲销 | A7 / N5 |

### 14.11 边一致性：写边时机与「订单行改量」缺口（实现必读）

`attach_edge` 的口径是**失败降级**（规则缺失 / 派生失败 → 只 WARN，返回 `False`，不阻断业务，见 [doc_flow_attach.py](file:///d:/filework/w12w14-worktree/meta/core/doc_flow_attach.py#L28-L70)）。由此推出两条实现要求：

1. **G-1 不能依赖引擎报错**。引擎的 Σ 校验抛 `DocFlowDeriveError` 会被 `attach_edge` 吞掉；因此 guard 必须自己查 `v_doc_flow_consumed_qty` 算余量并拒绝，引擎只作最后一道兜底。
2. **写边时机**：订单行保存且 `contract_line_id` 非空 → 立即 `attach_edge`；订单行 `qty` 变更 / 订单行删除 / 订单取消 → 必须有对应的**反冲**，否则余量永久失真。

反冲能力现状（`C`）：

| 工具 | 方向 | 状态 |
|---|---|---|
| `reverse_edges_by_source(rule_id, source_bo, source_id)` | 按**源行**反冲 | 已有 |
| `reverse_edges_by_target(rule_id, target_bo, target_id)` | 按**目标行**反冲 | **已补齐（2026-11-15，OQ-10 方案 A）** |

合同边是「合同行（源）→ 订单行（目标）」，所以「订单行改量 / 删行 / 订单取消」必须按**目标行**反冲。

**已落地（2026-11-15，OQ-10 方案 A）**：

| 项 | 内容 |
|---|---|
| 新增函数 | [`reverse_edges_by_target(app_ds, rule_id, target_bo, target_id, *, ref_id, derived_by='')`](file:///d:/filework/w12w14-worktree/meta/core/doc_flow_attach.py#L141-L177) |
| 共用实现 | 与 source 版共享私有 `_compensate_active_edges`（含历史红字子边补偿），行为完全对称 |
| 不变的部分 | 仍只用 `compensate_edge` 追加 `edge_kind='reversal'` 的补偿边；不改任何边 `status`；边表缺失 / 单边失败只告警返回 0 |
| 测试 | [test_doc_flow_stage3_reversal.py](file:///d:/filework/w12w14-worktree/meta/tests/test_doc_flow_stage3_reversal.py#L149-L183) 新增 2 例：幂等归零、边表缺失降级；本文件 5 passed |
| 回归 | `test_shipment_single_fact` / `test_doc_flow_stage2_edges` / `test_doc_flow_reversal` / `test_doc_flow_cancel` 共 33 passed，0 失败 |

调用范式（订单行改量）：

```python
# 1) 先归还旧占用
reverse_edges_by_target(ds, 'contract_line_release', 'sales_order_line',
                        line_id, ref_id='SO-EDIT-{0}-{1}'.format(line_id, version),
                        derived_by='sales_order_service')
# 2) 再按新数量重新占用（target_item 必须带版本号，见下方实现修正）
attach_edge(ds, platform_ds, 'contract_line_release', contract_line_id,
            line_id, new_qty, target_item='{0}#{1}'.format(line_id, version),
            unit=str(uom_id), derived_by='sales_order_service')
```

**`ref_id` 必须逐次不同**（拼版本号 / 时间戳）：补偿边幂等键是 `rev:<原边id>:<ref_id>`，同一 `ref_id` 重放会被判为幂等而不生效 —— 这是连续改量场景的唯一坑。

**实现修正（2026-11-15，代码落地时发现）**：`reverse_edges_by_target` 只追加补偿边、**不改原边 `status`**，而 `attach_edge` 的 7 元组幂等键包含 `target_item`。若重新占用仍用 `target_item=str(line_id)`，会被 `_find_edge_by_key` 判为重放 → 不写新边，净额变成「原边 + 红字补偿 = 0」。因此**重新占用时 `target_item` 必须带上本次占用的版本号**（实现取「该目标行已有正常边数 + 1」，即 `'{line_id}#{n}'`），保证每次重占用都是新边；G-1 排除自身与反冲均按 `target_id` 聚合，不受 `target_item` 影响。

---

## 15. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-11-15 | 初稿：13 章（含 §13 Fusion / SAP 深度对标） |
| v1.1 | 2026-11-15 | ① 新增 §14 六面字段结构核对（10 处口径偏差回写）；② 二次确认 release 落订单行（§6.5）；③ 池名 `release` → `sales_contract`；④ doc_flow source 由合同头改为合同行；⑤ OQ-10 采纳方案 A 并落地 `reverse_edges_by_target` + 2 例测试 |
| v1.2 | 2026-11-15 | 落地 Wave A 骨架：`meta/schemas/sales_contract.yaml`（头 23 字段 / 四状态 / UI 三态 + 行子表分区）、`meta/schemas/sales_contract_line.yaml`（行 19 字段 / 三状态）、`meta/migrations/v277__sales_contract.py`（两表 + 9 索引，DDL 与 `generated_schema.sql` 逐字一致，`sync_schema --generate` 已重生成快照）；头→行关系用平台已注册的 `parent_child`（`one_to_many` 未注册会静默降级为 reference）；派生项 `released_qty / remaining_qty / referenced_status` 未落列 |
| v1.3 | 2026-11-15 | 落地 Wave A 接线：`v278__sales_contract_links.py`（`sales_orders.contract_id` / `sales_order_lines.contract_line_id` 两个 nullable 列 + 2 索引；schema yaml 补字段/关系/表单/索引后重生成快照）、`POOL_SALES_CONTRACT` 常量、`v279__sales_contract_doc_flow_rule.py`（`contract_line_release` 规则种子：`contract_qty → qty`，pool=sales_contract，head_fk_field=order_id）；§14.7 `copied_fields` 改为 `[]`、`display_fields` 改为 `[line_no]`（源行无合同头字段，引擎要求 copied 字段两端存在） |
| v1.4 | 2026-11-15 | 落地 Wave A 守卫：`sales_contract_guard_service.py`（G-1~G-8 + C-R2/R3/R5/R6/R7 + 释放边 attach/反冲）、`sales_contract_guard_interceptor.py`（P48）、订单守卫接线（默认值 + G-1~G-7 + 行后 `sync_release_edge`）；§14.11 补「重新占用 `target_item` 必须带版本号」实现修正（反冲不改原边 status，裸 id 会被幂等判定为重放） |
| v1.5 | 2026-11-15 | OQ-1~OQ-9 全部决议回填（头部产品三次核实：SAP / Oracle Fusion / D365 / NetSuite）；新增 §13.5 服务合同边界（SO=Solution Order 定位、`CTL_SVC` 只能释放为服务行、与 SAP/Oracle「合同自行开票」的架构差异）；§9 / §14.8 补 Wave B 服务合同落地清单（`CTL_STD` / `CTL_SVC` 数据行、合同行 3 个服务字段、G-9 + G-1 行类匹配、`previous_contract_id`）；OQ-7 由「不支持」改为「Wave C 支持」 |
| v1.6 | 2026-11-16 | Fusion 官方文档第四次核实（Sales Agreement 行属性 / 一条订单行只引一条协议 / commitment amount 上限 / Enterprise Contracts 合同级 bill plan）。据此修正三处口径：① §3.3 增加「数量交付期次 ≠ Fusion 计费期次 bill plan」语义边界，明确本期不下发期次归属；② §9 Wave B 判据由「期次计划可下发」改为「可维护 + G-10 约束（不下发）」；③ §12 R5 由风险陈述升级为 Wave C 三项明确工作项（归属口径 / 可选外键 / 与计费期次显式区分）；④ §13.5 `billing_relevance` 由「可选」改为「不落」、补 Fusion 合同级 bill plan 与行级 `billing_method` 的简化关系 |
| v1.7 | 2026-11-16 | **价值合同研究回写**（三方核实：SAP SD `WK` / `VBAP-ZWERT` / `06042`、Fusion 头级 `commitment amount`、D365「数量或金额二选一 + `Max is enforced` + `Price and discount is fixed`」）：① §3.2 契约冻结 `contract_amount` / `measure` 与 `released_amount` / `remaining_amount` 两个派生项；② §3.1 新增 C-R10（口径二选一、禁止双上限）；③ §7 新增 G-11 金额超限 / G-12 金额型价格固定 + 两条已知限制（未定价不占额、改价必反冲）；④ §11 OQ-7 纠正 SAP 类型码（SD `WK`=价值、MM `WK`=数量，`QC` 作废）并确认「无需新 rule / 新视图」；⑤ §12 新增 R6 三项静默风险；⑥ §13.1 / §14.10 同步 |
| v1.8 | 2026-11-16 | **Wave C 剩余决策冻结 + 单一事实源审视回写**：① §3.2 明确 `contract_amount`（价值上限）与 `net_amount`（合同估值）**允许不等**，G-11 只认前者；② §3.2 新增「虚拟字段契约」，`released_qty` / `remaining_qty` / `released_amount` / `remaining_amount` 以 `computed_by: doc_flow_consumed` 声明、不落列、批量一次 `IN (...)` 查询；③ §7 新增 **G-13 跨币种守卫**（订单头币种 ≠ 合同头币种拦截、缺币种 fail-open），R6 ③ 风险关闭；④ §9 Wave C 回写 B1~B4 决议（收款计划模板派生不建表 / price agreement 不做独立对象 / 期次先累计量对账不加外键 / `basis_point` 被计费波阻塞）；⑤ §10 T-7 拆为数量行（允许改价）与 T-7b 价值行（G-12 断链），新增 T-12 / T-13；⑥ §8 列表列由 `customFetcher` 改为虚拟字段 |
| v1.9 | 2026-11-16 | **「未定价不占额」收口**（头部产品研究结论：SAP 用强制定价条件 V1801 让单据「pricing 不完整」不可保存；Fusion 免费品是独立 0 价行；D365 行金额由单一内核派生）：① §3.1 新增 **C-R11**（`measure='value'` 时 `unit_price` 必填 > 0）；② §7 新增 **G-14** 定价完整性守卫（价值合同行释放时订单行必须有有效单价），硬控不挂 `sc_over_release_mode`；③ §3.2 `unit_price` 行同步；④ §7 已知限制 ① 与 §12 R6① 标记为已收口；⑤ §10 新增 T-14 |
| v1.10 | 2026-11-16 | **类型 / 行类型 / 规则模型细化**（基于 `type_definitions` v280 种子、`LineTypeResolver` 调用点、`rule_catalog_service` 六源核实）：① §8 新增 8.1 类型字典落地明细（`CT`/`CTL_STD`/`CTL_SVC` + 序列 + 控制参数种子）与 8.2 行类型解析缺口；② §9 新增 **Wave D** 五项工作项（D1 行类型解析接线 / D2 金额内核纯函数化 / D3 金额进规则模型 / D4 规则中心 state_machine 入口 / D5 approval 接线）；③ §14.8 补缺口核实；④ §14.9 新增「规则模型六源映射」并点明「量是一等公民、金额靠旁路」的不对称；⑤ §11 新增 OQ-11（金额是否提升为规则模型一等公民，推荐先维持旁路） |
| v1.11 | 2026-11-16 | **Wave D1 / D2 落地**：① D1 合同行创建时由拦截器按 `CT` × 物料组兜底解析 `line_type_id`，解析失败抛 `line_type_missing`（§8.2 同步）；② D2 把 `_line_amounts` 下沉为模块级 `compute_line_amounts`，新增 `preview_line_values(line, order)`，G-11 改用它预演净额（含税倒算 / 币种精度 / 抬头分摊与落库同源，删除 `_line_net_amount` 估算公式）；③ §10 新增 T-15/T-16；④ Wave D 表 D1/D2 标记已落地 |
| v1.12 | 2026-11-16 | **Wave D 收尾与 D4/D5 核实**：① **OQ-11 决议 B**（维持旁路，附三条复查触发条件），D3 标记「已决：维持现状」；② **D4 拆 D4a / D4b**：D4a 合同补 `state_transition` 声明，D4b numbering 可见属平台工程（`rule_scenarios` / `rule_catalog_service` / `rule_center_view`）；③ **D5 接线清单**（机制已存在：`DocumentApprovalResolver` + `approval_policy*` + PO 范式；缺口为 `approval:` 声明、`approval_status` 字段与 C-R5 改造）；④ 复核结论：`state_machine` 硬校验需显式 `requires_state_machine`，与 C-R6「余量为 0」判定重叠，暂不打开 |
| v1.13 | 2026-11-16 | **D4a 结论更正 + D4b / D5 立项**：① 复核发现 `sales_contract.yaml` 第 647-684 行早已声明三条 `state_transition`（带 `ui_hints`），`state_transition` 场景已 instrumented、规则中心 `bo_yaml` 已可见——v1.12「缺 `state_transition`」为误判，D4a 标「已完成」；② D4 缺口收敛为 `states` 目录 + `numbering` 两个 `not_instrumented` 来源；③ **立项 ① D4b**：状态目录 + 取号可见（无 DB 迁移、不接 trace）；④ **立项 ② D5**：YAML `approval:` 声明 + `approval_status` 字段 + v285 迁移（列 + 策略种子）+ C-R5 改真实审批 + 拦截器 draft→active 接线 + 4 例测试；⑤ 顺序建议：D4b 先（无业务行为变更），D5 待业务确认 |
| v1.14 | 2026-11-16 | **D4b 落地**：① `rule_scenarios.py` 增 `SOURCE_CARRIERS['state_machine']='bo_yaml'` 与 `READ_ONLY_SOURCES=('numbering',)`，`not_instrumented` 清零；② `rule_keys.py` 增 `numbering_key`、`DERIVED_RULE_TYPES` 补两项；③ `rule_catalog_service.py` 的 `_bo_yaml_descriptors` 输出 `states` 行（`source_tags=['state_machine']`），新增 `_numbering_descriptors`（`number_sequences` + `type_definitions`）并注册；④ `meta/schemas/rule_center_view.yaml` 增「状态机 / 编号规则」页签并纳入 `all`；⑤ 测试：新增 `test_rule_catalog_states_numbering.py`（3 例）、注册表 13 例、视图契约 37/38（唯一失败为 worktree 库缺表的环境问题，主工作树 38/38） |
| v1.15 | 2026-11-16 | **D5 落地（合同真实审批）**：① `sales_contract.yaml` 增 `approval:` 声明与 `approval_status` 字段（四枚举，默认 `not_required`），`generated_schema.sql` 重生成；② 新增 `v285__sales_contract_approval.py`（加列 + `SC_APPROVAL_DEFAULT` 策略：`net_amount >= sc_approval_threshold` 默认值，步骤 `role:sales_manager`；幂等 / 回滚删策略保列）；③ C-R5 改「active 须 `approval_status ∈ {not_required, approved}`，approved 另需审批人 / 时间」，无字段的存量写路径保留阈值兜底；④ 拦截器 `draft→active` 解析策略：命中回落 `status=draft` + `pending` 并在 after 建待办，未命中 `not_required` 直通，approved 回调不重解析；⑤ `approval_task_service` 注册 `sales_contract` 任务规格与决策动作映射（处理器留待后续）；⑥ 新增 4 例测试，合同 39 / 订单 113 / PO 39 / 审批 25 / 迁移契约 17 全绿。遗留：前端审批徽标、决策动作处理器 |
