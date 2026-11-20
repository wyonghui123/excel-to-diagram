# 跨法人内部购销（SO-PO 成对）闭环 Spec

> 版本 v1.7 · 2026-11-20 · 状态：**设计稿（P2-1 已实施；§1.4 / §2 / §11 经二次代码核查修正；§13 财务边界；§14 多方贸易 + §14.4 P2.5 桥接草案；§15 遗漏项补充）**
> 外部校验：D365 / NetSuite / Acumatica / Odoo 均为 SO-PO 成对，见 [`research-other-erps-intercompany-2026-11-20.md`](research-other-erps-intercompany-2026-11-20.md)
> 决策依据：[`spec-internal-trade-ssot-2026-11-19.md`](spec-internal-trade-ssot-2026-11-19.md) D6 / §4
> 定位：跨法人（不同 legal entity）的内部购销闭环；同法人调拨仍由 `transfer_order` 承担，不在本文范围。

---

## 0. 实现契约摘要（≤50 行）

1. **单据链**：内部 PO（需求方，pair 源与价格 owner）→ 内部 SO（供货方，只读引用）→ 交货 → AR；内部 PO → 收货 → AP。
2. **不改收货来源语义**：收货仍以 `purchase_order` 为来源，不新增 `iso` 来源。
3. **价格唯一 owner**：转移价只写在 `purchase_order_line.unit_price`；`sales_order_line.unit_price` 由配对服务复制并锁定，`price_source='internal_po'`。
4. **配对单向**：只新增 `sales_order.source_purchase_order_id` 与 `sales_order_line.source_purchase_order_line_id`；PO 侧不加反向字段。
5. **数量双事实**：发货数量（交货）与收货数量（收货）各自独立，不强制相等；差异进匹配清单。
6. **发票锚点复用现有字段**：AR 行锚 `sales_order_line` / `shipment_line`；AP 行锚 `purchase_order_schedule` / `receipt_line`。
7. **内部判定零新增字段**：一律由 `party_relation.internal_mark='internal'` 推导。
8. **变更单向传播**：PO 为源，SO 跟随；已履约部分只能红字，禁止单边取消。
9. **金额规则**：两侧净额均为「数量 × PO 行转移价」；仅税额与数量差（在途/短收）允许不同。
10. **验收红线**：INV-IT-5~10 全绿，且不新增第三个收货来源。

---

## 1. 目标与非目标

### 1.1 目标

- 跨法人实物 / 服务交易可闭环：内部 PO → 内部 SO → 交货 / 收货 → AR / AP → 匹配。
- 每个事实只有一个 owner，AR 与 AP 互不复制。
- 完全复用现有采购、销售、收货、开票链路，不新建并行对象。

### 1.2 非目标

- 不做 Fusion 式编排引擎（Financial Orchestration Flow / Primary Route）。
- 不做转移价规则引擎与 markup 自动加成（P2 仅支持价目表 / 手工价一次快照）。
- 不做多中间节点（一个 pair 只允许 1 卖方 + 1 买方）。
- 不做跨币种自动结算（P2 要求 SO / PO 同币种）。
- 不改造 `transfer_order` 支持跨法人。

### 1.3 评审已定（2026-11-20）

1. **配对粒度**：头 1:1 + 行 1:1。部分交货 / 部分收货只产生多张履约单据，不拆分 pair、不派生第二张 SO。
2. **单据类型**：新增 `INTERNAL_PO` / `INTERNAL_SO`，只承载编号、审批、权限与打印；「是否内部」仍由 `party_relation.internal_mark` 判定。
3. **服务行 AR 锚点**：锚 SO 服务行（`order_line_id`），`shipment_line_id` 为空，由服务验收触发开票，不新增发票字段。
4. **AP 匹配模式**：强制 `gr_based`（收货后开票），不提供 `po_based` 预开票；服务行以服务验收行作为收货事实。
5. **收货法人校验基准**：以 `purchase_order.org_id`（采购方法人 / 财务归属）为准，`purchase_org_id`（采购职能组织）不参与拦截，避免集采代采被误拦；`purchase_legal_entity_id` 仅作上溯失败回退。

### 1.4 P2-0 必补设计（2026-11-20）

#### A. 所有权转移时点

- **复用现有字段**：`delivery.title_transfer_point`（默认 `departure`），不新增字段。
- **配置载体（2026-11-20 二次核查修正）**：`type_definitions` 现无 attributes/JSON 扩展字段，也无 `title_transfer_point`，
  原「配在 `INTERNAL_PO` / `INTERNAL_SO` 单据类型属性」当前落不了地。P2 改为**系统参数 `iso_title_transfer_point`**
  （默认 `departure`），由配对服务在创建履约单时写入 delivery。若后续要按单据类型分策略，再给 type_definitions 加字段（需迁移）。
- **取值收敛**：`delivery.title_transfer_point` 已被 v297–v302 兼容视图用于分流（`departure`=发货单、`arrival`=收货单），
  因此 ISO 只开放 `departure` / `arrival` 两值；`pickup` / `acceptance` 暂不启用，避免履约单落不进发货视图。
- **口径**：
  - `departure`：AR 数量 = 发货量，买方承担在途库存；AP 仍 `gr_based`，在途差异进入对账清单。
  - `arrival`：AR 数量 = 收货量，卖方承担在途；AR 锚 SO 行，`shipment_line_id` 留空。
- 政策变更只影响新履约单，已发货单据不重算。

#### B. 跨法人直发（drop ship）

- **无需新增布尔字段**：直发由 `delivery.to_party_id != pair 买方 party` 推导；地址走 `to_address_text`。
- **角色分工**：供货法人（B）建交货并发货过账；销售法人（A）**不建物理交货**。
- **A 的 AR**：发票行 `shipment_line_id` 指向 B 的交货行（同一库可跨组织引用），数量上限 = 该发货行；守卫校验「发货行 → 内部 SO → pair」链路。
- **A 的 AP**：`vendor_invoice_line` 新增 `shipment_line_id`（nullable），匹配模式新增 `shipment_based`（无收货事实时的唯一合法模式）。
  **实现缺口（二次核查）**：`vendor_invoice_match_service._match_line` 当前仅支持 `po_based` / `gr_based`，
  `shipment_based` 需在 P2-3 新增分支并放行 `_resolve_match_mode`，不能按「已支持」估算。
- **收入时点**：A 对最终客户的收入确认必须与 B 发货一致；提前开票需人工例外审批。

#### C. 退货 / 折让的 pair 联动

- **实物退货**：以买方退货收货为源（`document_category='return'`、`return_to`、`reversal_of_receipt_id` 已有），联动卖方销售退货与红字 AR；AP 侧红字走 `vendor_invoice.reverse` / `create_adjustment(decrease)`。
- **服务退货**：不建退货单，直接红字（见 `spec-service-return-2026-11-19.md`）。
- **价格调整 / 折让**：以卖方红字贷项为源，买方生成借项 / 调整单；金额只引用原交易价，不重新定价。
- **数量守卫**：累计退货 ≤ 累计收货 − 累计已退；累计红字 ≤ 累计开票 − 累计已红字。
- **禁止单边**：任一侧红字必须能解析到 pair 内对手单；解析失败进入 exception 清单并标记，不阻断也不默认平账。
- **发起方向**：实物退货由买方发起；价格调整由卖方发起。每个方向只有一个源。

---

## 2. 现状核查

| 能力 | 位置 | 结论 |
|---|---|---|
| SO 头无来源字段 | `meta/schemas/sales_order.yaml` 字段清单 | **缺** `source_purchase_order_id` |
| SO 行已有取价快照 | `sales_order_line.yaml` `price_source` L998 / `price_trace` L1022 | 可复用，需加 `internal_po` 枚举 |
| PO 行已有取价快照 | `purchase_order_line.yaml` `price_source` L686 / `price_trace` L722 / `sourcing_rule_line_id` L734 | 可复用，转移价落在此 |
| PO 头只有退货来源 | `purchase_order.yaml` `origin_purchase_order_id` L1261 / `origin_delivery_id` L1279 | 与内部配对无关，不复用 |
| 收货来源固定四类 | `receipt_service.py` `SOURCE_*` 常量 | 不支持 `iso`，**不应新增** |
| AR 行已有来源锚点 | `customer_invoice_line.yaml` `source_doc_type` L144 / `source_doc_id` L186 / `source_line_id` L196 / `order_line_id` L246 | 可直接锚 SO 行 / 交货行 |
| AP 行已有匹配锚点 | `vendor_invoice_line.yaml` `schedule_id` / `order_line_id` L173 / `receipt_line_id` L191 / `price_trace` L519 | 可直接锚 PO 计划行 / 收货行 |
| 内部往来表示 | `party_relation.yaml` `internal_mark` + 四元组唯一索引 L392-398 | 已具备 |
| 内部客户 / 供应商镜像 | `org_party_mirror_service.py` `SUBJECT_FUNCTIONS` | 已具备 |
| 单据类型无扩展属性 | `type_definition.yaml` 字段清单（tolerance / milestone 等业务属性，无 attributes JSON） | **缺** 时点配置载体，改用系统参数 |
| AP 匹配模式仅两类 | `vendor_invoice_match_service.py` `_match_line` L1741-1744 | 仅 `po_based` / `gr_based`，`shipment_based` 需新增分支 |
| 改价守卫接入点 | `sales_order_guard_interceptor.py` L360-383 / `sales_order_pricing_service.py` L107-220 | 可挂 `internal_po` 只读守卫 |
| 派单动作注册 | `bo_action_registrations.py` | 「内部 PO 派 SO」需注册动作 |

结论：**无需新增交易对象**，只补 2 个外键字段 + 2 个枚举值 + 1 个配对服务 + 1 个匹配分支 + 1 个动作注册。

---

## 3. 单据与对象关系

```mermaid
graph TB
  PO[内部采购订单 PO<br/>需求方 · pair 源 · 价格 owner]
  POL[PO 行<br/>unit_price / price_source / price_trace]
  SO[内部销售订单 SO<br/>供货方 · 只读引用]
  SOL[SO 行<br/>unit_price 复制锁定 · price_source=internal_po]
  DLV[交货 / 发货]
  RCV[收货<br/>来源=purchase_order]
  AR[客户发票 AR<br/>行锚 SO 行 / 发货行]
  AP[供应商发票 AP<br/>行锚 PO 计划行 / 收货行]
  MATCH[匹配清单<br/>pair = PO 行]

  PO --> POL
  POL -->|source_purchase_order_line_id| SOL
  SO --> SOL
  SOL --> DLV --> AR
  POL --> MATCH
  RCV --> AP
  MATCH --- AR
  MATCH --- AP
```

---

## 4. 数据模型改动（最小集）

| 对象 | 改动 | 约束 |
|---|---|---|
| `sales_order` | 新增 `source_purchase_order_id`（integer, nullable） | 头 1:1 + 行 1:1；部分唯一索引（非空）；部分履约不拆分 pair；归属 org 的法人必须等于 PO 买卖双方中的供货法人 |
| `sales_order_line` | 新增 `source_purchase_order_line_id`（integer, nullable） | 与 SO 行 1:1；非空时唯一；必须与头 `source_purchase_order_id` 所属 PO 一致 |
| `sales_order_line.price_source` | 枚举新增 `internal_po` | 该值出现时 `unit_price` 只读，且 `price_trace` 必须含 `po_id / po_line_id / snapshot_at` |
| `purchase_order_line` | 不改结构 | 内部 PO 仍用 `manual` 或 `rate_table` 定价；`price_trace` 记录内部价目表命中 |
| `receipt` / `delivery` | 不改结构 | 收货来源仍为 `purchase_order` |
| 单据类型 | 新增 `INTERNAL_PO` / `INTERNAL_SO`（数据配置） | 仅承载编号 / 审批 / 权限，不承载「是否内部」语义 |

禁止项：不加 `is_internal`、`internal_mark`、`deliver_to_org_id`、`iso_source`。

---

## 5. 定价规则（价格唯一 owner）

1. **定价时点**：内部 PO 确认（`status=confirmed`）时冻结行价；确认后行价只读（沿用 R-PO-7）。
2. **复制时点**：配对服务创建 SO 时，逐行复制 `unit_price`、`tax_code_id`、`uom_id`，写 `price_source='internal_po'` 与 `price_trace`。
3. **只读守卫**：`price_source='internal_po'` 的 SO 行，任何 `crud_update` / 行编辑动作拒绝改价（规则 `SO_INTERNAL_PRICE_READONLY`）。
4. **差异**：禁止两侧价差；需要调整时改 PO 并重新下发，或对已履约部分开红字。
5. **快照**：`price_trace` 只写不改，记录 `{po_id, po_line_id, po_unit_price, snapshot_at}`。

---

## 6. 数量与状态传播

### 6.1 数量事实

| 事实 | owner | 用途 |
|---|---|---|
| PO 订购量 | `purchase_order_line.qty` / 计划行 `promised_qty` | 双方承诺上限 |
| 发货量 | 交货行 | AR 开票数量 |
| 收货量 | `receipt_lines.qty_received` / `rejected_qty` | AP 匹配数量 |
| 开票量 | AR / AP 行 | 与各自上游对账 |

允许：发货量 ≠ 收货量（在途、短收、拒收）。禁止：任何一侧累计超过 PO 订购量。

### 6.2 变更传播矩阵（PO 为源）

| 触发 | 未履约 | 已部分履约 | 已全部履约 |
|---|---|---|---|
| PO 减量 | SO 同步减量 | SO 减未履约部分，已履约部分走红字 | 禁止，只能红字 |
| PO 取消 | 联动取消 SO | 禁止，先红字 | 禁止 |
| PO 关闭 | SO 同步关闭 | 允许关闭未履约余量 | 允许 |
| SO 单方取消 | 拒绝（`SO_INTERNAL_PAIR_LOCKED`） | 拒绝 | 拒绝 |
| SO 加行 / 加量 | 拒绝（只能由 PO 发起） | 拒绝 | 拒绝 |

---

## 7. 开票与匹配

| 侧 | 来源 | 锚点 | 数量 | 金额 |
|---|---|---|---|---|
| AR | 交货行（服务行为服务验收） | `customer_invoice_line.order_line_id` = SO 行 | 发货量 | 数量 × PO 行价 |
| AP | 收货行 | `vendor_invoice_line.receipt_line_id` / `schedule_id` | 净收量 | 数量 × PO 行价 |

规则：
- 同一 pair 内，AP 行的 `order_line_id` 必须是该 PO 行派生 SO 行对应的 PO 行；跨 pair 引用直接拒绝（`PAIR_ANCHOR_MISMATCH`）。
- `match_mode`：AR 侧不参与；AP 侧**强制** `gr_based`（收货后开票），不提供 `po_based` 预开票；服务行以服务验收行作为收货事实。不新增枚举。
- 匹配状态沿用 `unmatched / matched / exception / overridden`，由服务按「PO 量、发货量、收货量、开票量」重算。
- 期末清单三类：在途（发货 > 收货）、短收（收货 < 发货且已完结）、超开（开票 > 履约）。
- **净额等式边界**（对标 D365「内部客户发票净额 = 内部供应商发票净额」）：等式仅在数量口径一致时成立；发货 ≠ 收货时，AR 与 AP 的差额必须能由在途 / 短收解释，禁止为凑等式虚增单据。
- **开票载体**：若目标市场要求内部发票合规，可增设「内部结算单」作为开票载体，但其金额只能引用 SO / PO 事实，不得独立编辑。

---

## 8. 服务行

- 服务行（`items.item_type='service'`）不产生交货，AR 锚 SO 服务行（`order_line_id`），`shipment_line_id` 留空，由服务验收触发开票（沿用现有收货单双语义，服务行不写库存）。
- AP 仍锚 `receipt_lines` 的服务验收行，匹配模式同为 `gr_based`。
- 服务退货走红字（已有结论，不在本文重复）。

---

## 9. 不变式

| 编号 | 不变式 | 实现位置 |
|---|---|---|
| INV-IT-5 | SO 行价 = 对应 PO 行价；`internal_po` 行禁改价 | 配对服务 + 行守卫 |
| INV-IT-6 | 配对单向：仅 SO 侧持有 `source_purchase_order_id`，且唯一 | 唯一索引 + 守卫 |
| INV-IT-7 | 发票行锚点必须落在同一 pair 内 | AR / AP 行守卫 |
| INV-IT-8 | 取消 / 红字必须双侧联动，禁止单边 | 单据取消服务 |
| INV-IT-9 | 匹配状态任意时刻可重算且与现库一致 | 匹配重算服务 |
| INV-IT-10 | 单据表不出现内部标志，内部性由 party_relation 推导 | schema 扫描测试 |
| INV-IT-11 | 批次 / 序列号在 pair 两侧可追溯；不一致进 exception，不阻断 | P2-3 校验 |
| INV-IT-12 | pair 双方必须是不同法人；同法人禁止走 ISO | P2-2 守卫 |
| INV-IT-13 | 任一发票行最多解析到一个 pair；解析失败进 exception | P2-3 解析函数 |
| INV-IT-14 | 数量比较统一 `base_uom`，展示单位仅作投影 | P2-2 / P2-4 |
| INV-IT-15 | 存量 `source_*` 为 NULL 的历史单据不参与 pair 解析、不回填 | P2-1 迁移 |

---

## 10. 测试计划

| 编号 | 用例 | 文件 |
|---|---|---|
| T1 | 内部 PO 派 SO：行价复制、`price_source=internal_po`、`price_trace` 完整 | `meta/tests/test_internal_iso_pairing.py` |
| T2 | 改 SO 行价被拒（`SO_INTERNAL_PRICE_READONLY`） | 同上 |
| T3 | 同一 PO 重复派 SO 被拒（唯一性） | 同上 |
| T4 | SO 单方取消被拒；PO 取消未履约时联动 | 同上 |
| T5 | 发货 80 / 收货 70 → 匹配清单出现在途 10，状态 `exception` 可解释 | `meta/tests/test_internal_iso_match.py` |
| T6 | AP 行引用非本 pair 的 PO 行被拒 | 同上 |
| T7 | AR 由交货派生、AP 由收货派生，两侧金额均 = 数量 × PO 价 | 同上 |
| T8 | schema 扫描：SO 新字段存在、无内部标志、无 `deliver_to_org_id` | `meta/tests/test_internal_trade_ssot.py` |
| T9 | `arrival` 模式：AR 数量取收货量，`shipment_line_id` 留空 | `meta/tests/test_internal_iso_fulfillment.py` |
| T10 | 直发：B 交货 `to_party_id` = 外部客户，A 的 AR 锚 B 发货行，AP `shipment_based` | 同上 |
| T11 | 直发越权：AR 引用非本 pair 的发货行被拒 | 同上 |
| T12 | 退货联动：买方退货 → 卖方红字 AR + 买方红字 AP；单边红字进 exception | `meta/tests/test_internal_iso_returns.py` |
| T16 | 同法人派 SO 被拒（`PAIR_SAME_LEGAL_ENTITY`） | `meta/tests/test_internal_iso_pairing.py` |
| T17 | 发货批次与收货批次不一致 → exception，不阻断 | `meta/tests/test_internal_iso_match.py` |
| T18 | 并发重复派 SO 只生成一张（唯一索引 + 事务） | 同上 |
| T19 | 存量 NULL 数据不参与匹配重算，结果与现库一致 | `meta/tests/test_internal_iso_match.py` |

---

## 11. 分期与验收

> 2026-11-20 二次代码核查后调整执行顺序：时点载体先决策，T9 提前，P2-4 复用现成 `match()`，退货成对编排放最后。

| 顺序 | 阶段 | 内容 | 验收 |
|---|---|---|---|
| 0 | P2-1（已完成） | SO 两个来源字段 + `internal_po` / `shipment_based` 枚举 + AP 直发锚点；迁移 v317 | T8 绿，存量数据无重复 |
| 1 | 前置决策 | 时点载体改为系统参数 `iso_title_transfer_point`；ISO 仅开放 `departure` / `arrival` | 决策记录，无代码 |
| 2 | P2-2 | 动作注册（`bo_action_registrations`）+ 配对服务（创建 / 校验 / 价格复制 / 单向传播）+ 守卫（guard / interceptor / pricing） | T1-T4 绿 |
| 3 | P2-3 | AR / AP 行锚点与 pair 守卫；`match_service` 新增 `shipment_based` 分支 | T6 / T7 / T10 / T11 绿 |
| 3.5 | P2-0 验证（T9） | `arrival` 口径：AR 取收货量、`shipment_line_id` 留空 | T9 绿（不必等 P2-4） |
| 4 | P2-4 | 复用 `vendor_invoice_match_service.match()` 全量重算 + 在途 / 短收 / 超开清单 | T5 绿，INV-IT-9 通过 |
| 5 | 退货联动（原 P2-0-C） | pair 成对编排，复用 `receipt.reverse` / `vi.reverse` / `ci.reverse` / `sales_order_return_actions` | T12 绿 |
| 6 | P2.5（草案） | 链式直发桥接锚点：`purchase_order_line.demand_sales_order_line_id` + 两端发票锚点 + 数量守卫 | T13-T15 绿 |

单据类型 `INTERNAL_PO` / `INTERNAL_SO` 的数据配置可与其他阶段并行，不阻塞代码。

---

## 12. 场景覆盖矩阵

图例：✅ 现网已覆盖 / 🟡 本 spec 已设计（未实现） / ⚠️ 部分覆盖或缺口 / ❌ 明确非目标

| # | 场景 | 状态 | 负责机制 / 缺口 |
|---|---|---|---|
| 1 | 同法人跨库存组织调拨 | ✅ | `transfer_order`（不产生 AR/AP） |
| 2 | 跨法人标准买断购销 | 🟡 | 本 spec SO-PO 闭环 |
| 3 | 跨法人按成本价转移（无加价） | ⚠️ | 需成本取价来源；P2 仅手工价 / 价目表 |
| 4 | 集采分收·同法人（集中采购组织，PO 归属收货法人） | ✅ | `purchase_org_id` 与 `org_id` 分离 |
| 5 | 集采分收·跨法人买断内销 | 🟡 | 本 spec SO-PO；外部采购腿走标准 PO |
| 6 | 集采分收·跨法人代采（供应商直开票给收货法人） | ✅ | PO 归属收货法人；采购组织不参与法人校验（本次修正） |
| 7 | 跨法人直发（卖方仓库直发外部客户） | 🟡 | §1.4-B：`to_party_id` 推导直发；AP 用 `shipment_based` |
| 8 | 跨法人服务共享（服务 PO + 服务验收） | 🟡 | 本 spec §8 |
| 9 | 跨法人费用行（`line_type=expense`） | ⚠️ | 非库存行的内部结算未定义 |
| 10 | 跨法人资产行（`line_type=asset`，收货转固） | ⚠️ | 同上 |
| 11 | 跨法人退货（AR 贷项 + AP 借项） | 🟡 | §1.4-C：买方发起，红字 pair 联动 |
| 12 | 跨法人价格调整 / 折让 | 🟡 | §1.4-C：卖方发起，金额只引用原交易价 |
| 13 | 多中间节点 A→B→C | ❌ | 非目标（一个 pair 仅一卖一买） |
| 14 | 跨法人委外 / 分包 | ❌ | 非目标 |
| 15 | 跨法人寄售 / consignment | ❌ | 非目标 |
| 16 | 跨法人资金拆借 / 管理费分摊 | ❌ | 非目标（非供应链单据） |
| 17 | 内部交易合规开票（中国增值税结算单） | ⚠️ | 载体待定，金额只能引用 SO/PO 事实 |
| 18 | 内部往来主数据唯一性（每 LE 唯一内部客户/供应商） | ⚠️ | J8 索引待存量数据体检 |
| 19 | 内部交易抵销 / 合并对账（ICMR 级） | ⚠️ | 仅 pair 清单，无合并抵销 |
| 20 | 所有权转移时点（发货 vs 收货） | 🟡 | §1.4-A：复用 `delivery.title_transfer_point`，默认 `departure` |
| 21 | 在途 / 短收 / 超开异常 | 🟡 | 本 spec §7 匹配清单 |
| 22 | 部分交货 / 部分收货（多次履约） | 🟡 | pair 1:1，多张履约单 |
| 23 | 三方直发（单段：供货方直发外部客户） | 🟡 | §1.4-B，`to_party_id` 推导 |
| 24 | 多段内部链（集采 / 集销：A→B→C） | 🟡 | 多 pair 串联，每段独立单据与价格 |
| 25 | 链式直发（中间商不收货不发货） | 🟡 | P2.5 草案：§14.4 桥接锚点 |
| 26 | 转口贸易（货物不入境、无实物移动） | ❌ | `delivery` 必须过账库存，不适用 |
| 27 | 代理 / 佣金（只收服务费） | ✅ | 服务行 SO + AR，不建货物 pair |
| 28 | 多边净额结算（pair 间轧差） | ❌ | 财务结算层 / 报表，不建单据 |

**P2 建议范围**：P2-0 先补 7 / 11 / 12 / 20；首批实现 1-8、21-24；9-10 纳入 P2.5；17-19 由合规 / 主数据 / 合并报表专题承接；13-16、26、28 保持非目标；25 纳入 P2.5 草案；27 走既有服务链路。

---

## 13. 财务边界（2026-11-20 补充）

本系统不承担总账与存货成本核算，只保证「数量 + 单据金额」两层事实正确。落地前必须确认以下口径，否则会出现「单据对、账不平」。

| 事项 | 本系统现状 | P2 口径 | 缺口 / 后续 |
|---|---|---|---|
| 价格 | PO 行唯一 owner，SO 行只读复制 | 成立 | 成本价转移无自动取价，仅手工价 / 价目表 |
| 金额 | SO 行 `qty × unit_price`；AR/AP 行含 `unit_price` / `tax_amount` | 两侧不含税金额 = 数量 × PO 价；税额随各自税码 | 无 |
| 存货成本 | `inventory_posting_service` 只过账数量，无成本层 / 移动加权 | 买方入库成本按转移价派生；卖方 COGS 不由本系统计算 | 需接成本引擎，或明确成本外置 |
| 收入确认 | 无收入过账；AR 只是开票事实 | 时点策略必须与收入政策一致（departure=发货确认，arrival=到货确认） | 收入与开票解耦，需财务确认 |
| 应付暂估 | 无 GR/IR 暂估；`gr_based` 仅是匹配状态 | P2 不做暂估；若要做，暂估金额锚 PO 行价 | 直发场景锚发货行 |
| 合并抵销 | 不做 | 内部加价形成的未实现利润由合并层抵销 | 转移价 ≠ 合并口径成本 |

约束：

1. 入库价值不落 `receipt_line`（无金额字段），只能从 PO 行派生；接入成本引擎时须以 PO 行价为入库成本来源。
2. 直发 `shipment_based` 无收货事实，暂估 / 成本口径统一锚发货行。
3. 任何「为凑净额等式」而补录金额的行为禁止（沿用 §7）。

---

## 14. 多方贸易（2026-11-20 研究补充）

### 14.1 类型与映射

多方贸易不是新交易对象，而是**多个一对一对 pair 的组合**。

| 类型 | 典型链条 | 单据表达 | 状态 |
|---|---|---|---|
| 三方直发（背靠背） | 供应商 → 外部客户；A 销售、B 供货 | 外部 SO（A→客户）+ pair（A 买、B 卖）；B 交货 `to_party_id` = 外部客户 | 🟡 §1.4-B 已覆盖单段 |
| 多段内部链（集采 / 集销） | 供应商 → B（集采）→ A（需求） | pair1(A,B) + pair2(B,上游)；每段 PO / SO / 履约 / AR / AP 独立 | 🟡 每段独立，不做编排引擎 |
| 链式直发（中间商不落地） | 供应商 → C，B 中间商不收货不发货 | pair 之间需「桥接锚点」：B 的 AP 锚上游发货行、AR 锚下游收货行 | ❌ 缺口，P2 非目标 |
| 转口贸易（货物不入境） | A 买 B、卖 C，实物不移动 | 无库存移动，`delivery` 不适用 | ❌ 非目标 |
| 代理 / 佣金 | A 代理 B 销售，只收佣金 | 不建 pair；走服务行 SO + AR | ✅ 走服务链路 |
| 一单多供应商 | 客户订单拆给多个供货法人 | 拆分为多个 pair，每 pair 1:1 | 🟡 需拆单规则 |
| 多边净额结算 | 期末 pair 间轧差 | 报表投影，不建单据 | ❌ 非目标（财务结算层） |

### 14.2 硬约束

1. 一个 pair 永远只有 1 卖方 + 1 买方；多方 = 多 pair。
2. 不允许一个 SO 行锚多个 PO 行（或反之）；拆单在订单层完成。
3. pair 间不共享价格：每段用自己的 PO 行价；上下游价差是该段毛利，不做自动 markup。
4. 链式直发若要做，必须新增「桥接锚点」规则与数量守卫（上游发货 ≥ 下游发货），不得用虚增出入库凑；P2 不做。
5. 代理 / 佣金不产生货物 AR/AP，只有服务收入，禁止伪装成购销 pair。

### 14.3 与金蝶对比

金蝶 V7.0.10 的集采 / 集销方案支持一次生成多段 SO/PO，并用虚单 + 业务流控制「组织间先出后入、组织内先入后出」。我们 P2 不做编排引擎与虚单，靠多个 pair 串联；差异集中在链式直发与顺序控制，需人工或后续编排补足。

### 14.4 链式直发桥接锚点（P2.5 草案，未实施）

**场景**：C（上游供货法人）→ A（最终需求法人），B 为中间商，B 不收货、不发货。B 同时是 pair1(A,B) 的卖方与 pair2(B,C) 的买方。

**不建虚单**：B 不创建 delivery / receipt，避免虚增库存与第二套履约事实。桥接靠「链接 + 两端锚点」。

**数据模型（草案）**

| 对象 | 改动 | 约束 |
|---|---|---|
| `purchase_order_line` | 新增 `demand_sales_order_line_id`（nullable） | 表示该采购行是为满足哪条销售行而建；普通索引；允许 1:N 拆分 |
| `customer_invoice_line` | 不改结构 | B 的 AR 用 `source_doc_type='receipt'` + `source_line_id` 锚下游收货行（需确认枚举可扩展） |
| `vendor_invoice_line` | 复用 `shipment_line_id` + `shipment_based` | B 的 AP 锚上游发货行 |
| `delivery` / `receipt` | 不改结构 | 只有 C 建发货、A 建收货；B 无履约单 |

**链路解析**：`下游收货行 → 下游 PO 行 → pair1 → B 的 SO 行 → demand_sales_order_line_id → B 的 PO 行 → pair2 → 上游发货行`。解析失败进 exception，不阻断、不默认平账。

**守卫**

1. 链接必须同租户、同 B，且 SO 行与 PO 行的物料 / 币种一致。
2. 数量：下游开票 ≤ 下游收货；上游开票（B 的 AP）≤ 上游发货；对每条 B 的销售行，上游发货 ≥ 下游收货 ≥ 下游开票。
3. 价格：每段用自己的 PO 行价；B 的毛利 = pair1 价 − pair2 价，不做自动 markup。
4. 顺序：上游发货与下游收货都发生后 B 才可开票；缺一侧进 exception。
5. 退货：下游退货 → B 红字 AR → 上游红字 AP，桥接守卫反向递减。

**测试（草案）**

| 编号 | 用例 |
|---|---|
| T13 | 采购行链接销售行；重复链接 / 跨 pair 链接被拒 |
| T14 | 上游发货 100、下游收货 90 → B 最多开 90；上游 AP 最多 100 |
| T15 | 链式退货：下游退 10 → B 红字 AR 10 → 上游红字 AP 10；单边进 exception |

**未决问题**：1:N 拆分是否需要行级比例；跨 org 引用权限；B 的开票时点（发货即可 vs 收货后）继承哪一段的时点策略。

---

## 15. 遗漏项补充（Gap Review，2026-11-20）

| # | 遗漏项 | 结论 | 归属 |
|---|---|---|---|
| 1 | 批次 / 序列号追溯 | 发货批次必须传递到收货行；不一致进 exception，无批次商品不校验 | P2-3（INV-IT-11） |
| 2 | UOM / 数量精度 | 数量比较统一 `base_uom`；SO 复制 `uom_id` 与换算率；展示单位仅投影 | P2-2（INV-IT-14） |
| 3 | 在途库存 | 不建在途库存对象；`departure` 差异只在匹配清单体现 | P2-4 |
| 4 | 折扣 / 运费 / 关税 | 行折扣随价复制；运费 / 关税 / 费用行不进入转移价，单独费用行结算 | P2.5 |
| 5 | 并发 / 幂等 | 派 SO 用唯一索引 + `BEGIN IMMEDIATE`；重复请求返回既有 SO | P2-2 |
| 6 | 权限 / 职责分离 | 派 SO 需跨法人权限；创建人与审批人分离；门户身份只做动作白名单 | P2-2 |
| 7 | 存量数据 | 历史单据 `source_*` 为 NULL，不参与 pair 解析、不回填；索引保持部分唯一 | P2-1（INV-IT-15） |
| 8 | pair 解析 | 统一解析函数（发票行 → pair），失败进 exception；不在发票行冗余 `pair_id` | P2-3（INV-IT-13） |
| 9 | 同法人边界 | pair 双方法人必须不同；同法人必须走 `transfer_order` | P2-2（INV-IT-12） |
| 10 | 关闭 / 重开 | PO 关闭联动 SO 关闭；reopen 不自动恢复已关闭 SO；已履约只能红字 | P2-2 |
| 11 | 审计 | 派单、拒改价、红字成对失败、override 均写审计 | P2-2 / P2-3 |
| 12 | 删除策略 | `source_*` 外键 `restrict`，禁止删除已配对的 PO 行 / SO 行 | P2-1 |
| 13 | 数据可见性 | 门户 / 报表按 org 隔离，禁止跨 pair 聚合价格 | 门户 S1 |
| 14 | 汇率差异 | P2 强制同币种；跨币种另立专题，汇兑差异 owner 为财务 | 非目标 |

补充说明：

- 批次追溯不新增字段，复用发货行 / 收货行现有批次字段；差异只影响匹配状态，不阻断履约。
- 权限与职责分离属于服务层守卫，不新增单据字段；门户侧见 [`spec-supplier-portal-2026-11-20.md`](spec-supplier-portal-2026-11-20.md) §5 / §6。
- 运费 / 关税不进入转移价，避免价格 owner 被第二来源污染；费用行结算放在 P2.5。

---

## 16. 与既有文档的关系

- 裁决：`spec-internal-trade-ssot-2026-11-19.md`（本文只实现 D6 / §4，不新增裁决）。
- 同法人：`spec-transfer-order-object-model-2026-11-02.md`（不变）。
- 服务退货：`spec-service-return-2026-11-19.md`（不变）。
- 门户：`spec-supplier-portal-2026-11-20.md`（视图层与动作白名单，不新增交易对象）。
- 对标证据：Fusion / Workday / SAP 三份研究（证据层，不承载裁决）。

## 17. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-20 | v1.0 创建：SO-PO 成对闭环、价格唯一 owner、单向配对、数量双事实、测试计划与分期 |
| 2026-11-20 | v1.1：补净额等式边界与开票载体；头部产品对标校验（D365 / NetSuite / Acumatica / Odoo） |
| 2026-11-20 | v1.2：新增 §12 场景覆盖矩阵（22 个场景）；收货法人校验基准改为 PO.org_id（集采代采不被误拦） |
| 2026-11-20 | v1.3：新增 §1.4 / P2-0（所有权转移时点、直发、退货 pair 联动）与 T9-T12 |
| 2026-11-20 | v1.4：二次代码核查修正——时点载体改系统参数、ISO 仅 departure/arrival；`shipment_based` 需新增匹配分支；调整 §11 执行顺序 |
| 2026-11-20 | v1.5：补 §13 财务边界（成本 / 收入 / 应付暂估 / 合并）；补 §14 多方贸易与场景 23-28；链式直发与转口贸易列为非目标 |
| 2026-11-20 | v1.6：补 §14.4 链式直发桥接锚点（P2.5 草案，含数据模型 / 守卫 / T13-T15）；场景 25 改 🟡，执行顺序加 P2.5 |
| 2026-11-20 | v1.7：补 §15 遗漏项（批次追溯、UOM 精度、在途、费用行、并发、权限、存量数据、pair 解析、同法人边界、关闭重开、审计、删除策略、可见性、汇率）；新增 INV-IT-11~15、T16-T19；门户拆为独立 spec |
