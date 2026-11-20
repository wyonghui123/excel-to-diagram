# 内部交易单一事实源决策表

> 版本 v1.8 · 2026-11-20 · 状态：**生效**（P0 / P2-1 已实施；D15/D16 二次核查修正；D18-D21 补充，D19 排入 P2.5）
> 性质：**决策层唯一真源**。Fusion / Workday / SAP 三份对标与 2026-10-04 两篇建模研究只作证据，不再承载裁决。
> 依据：`docs/ARCHITECTURE_PRINCIPLES.md` §1 单一事实源（引用而非复制）。

---

## 0. 适用范围

内部交易 = 跨法人购销、同法人跨组织调拨、集采分收。覆盖四类事实：主数据判定、单据归属、镜像结算、对账匹配。

---

## 1. 判据：四类事实各有一个 owner

| 事实类 | 例 | 唯一真源 | 只能做投影 |
|---|---|---|---|
| 判定事实 | 是否内部交易、是否服务行 | `party_relation.internal_mark`、`items.item_type` | 单据字段、行类型编码、前端标记 |
| 归属事实 | 收货法人、采购职能方 | `org_id` + `org_functions` 上溯 | `purchase_legal_entity_id` 等快照 |
| 交易事实 | 数量、单价、金额、税额 | 单据行（一次固化） | 镜像单据、汇总字段、状态派生 |
| 派生事实 | 履约状态、匹配状态、余额 | 服务按固定顺序重算 | 任何手工维护的副本 |

检验三问：新增字段是事实还是投影？该事实是否已有 owner？改动是否只需改一处？任一答不上来则不加字段。

---

## 2. 决策表

| # | 事实域 | 唯一真源 | 允许的投影 | 禁止 |
|---|---|---|---|---|
| D1 | 内部/外部判定 | `party_relation.internal_mark` | 列表筛选缓存 | 任何单据表声明 `is_internal` / `internal_mark` / `external` |
| D2 | 内部对手表示 | `party.source='org'` + party_relation 行 | 单据上的 `supplier_party_id` / `customer_party_id` | 在 `customer_account` / `vendor_account` 重建内外部枚举 |
| D3 | 服务行判定 | `items.item_type='service'` | 界面 tag | 用 `line_type.code='SVC'` 做第二真源 |
| D4 | 收货法人 | `org_id` 沿 `parent_id` 上溯 `legal_entity` 职能组织 | `purchase_orders.purchase_legal_entity_id`（仅展示与解析失败回退） | 用快照单独做拦截依据 |
| D5 | 采购职能方 | `purchase_orders.purchase_org_id` | 报表主维度 | 与 `org_id` 互相推导 |
| D6 | 跨法人实物移动 | 内部 PO + 内部 SO 成对（PO 为配对源与价格唯一 owner） | 交货、收货、AR / AP 各自从本侧履约派生 | 给 `transfer_order` 加跨法人能力；给 `purchase_order` 加 `deliver_to_org_id` |
| D7 | 收货单据语义 | `receipt` + 行 `item_type` | 界面分组 | 新增 `receipt_type` 枚举区分货物/服务 |
| D8 | 退货路径 | 实物：退货单；服务：红字票据 | 退货原因说明 | 服务行进入退货单（形成双金额路径） |
| D9 | 内部结算匹配 | `pair_id`（内部 PO 头 / 行） | 对账报表 | 以「金额 + 日期」模糊匹配作为主路径 |
| D10 | 配对粒度 | 头 1:1 + 行 1:1 | 部分交货 / 收货多张履约单 | 一 PO 拆多 SO；多卖方共用一个 pair |
| D11 | 内部单据类型 | `INTERNAL_PO` / `INTERNAL_SO`（仅治理） | 编号、审批、权限、打印 | 用单据类型判定「是否内部」 |
| D12 | 服务行 AR 锚点 | SO 服务行（`order_line_id`），交货行留空 | 服务验收触发开票 | 为服务行新建交货单据 |
| D13 | AP 匹配模式 | 强制 `gr_based`（收货后开票） | 服务验收行视为收货事实 | 提供 `po_based` 预开票 |
| D14 | 收货法人校验基准 | `purchase_order.org_id`（采购方法人） | 快照仅作上溯失败回退 | 用 `purchase_org_id` 的法人拦截（会误杀集采代采） |
| D15 | 所有权转移时点 | 系统参数 `iso_title_transfer_point`（默认 `departure`），ISO 仅开放 `departure` / `arrival` | 建履约单时落 `delivery.title_transfer_point` | 配在单据类型（type_definitions 无扩展属性）；`pickup` / `acceptance`（与现网视图分流冲突） |
| D16 | 跨法人直发 | 供货方建交货，销售方不建；AP 用 `shipment_based`（需在 `vendor_invoice_match_service._match_line` 新增分支）；直发由 `to_party_id` 推导 | 发货行、发票行 | 直发布尔字段；销售方建空交货 |
| D17 | 退货 / 折让联动 | 实物退货买方发起、价格调整卖方发起；红字必须成对 | 退货单、红字票据 | 单边红字默认平账 |
| D18 | 多方贸易结构 | 多 pair 串联，每 pair 恒 1 卖方 + 1 买方 | 拆单、链式单据 | 单 pair 多卖方；跨 pair 共享价格；编排引擎 |
| D19 | 链式直发（中间商不落地） | 桥接锚点：AP 锚上游发货行、AR 锚下游收货行；链接 `purchase_order_line.demand_sales_order_line_id`；上游发货 ≥ 下游收货 ≥ 下游开票 | 上游发货行 / 下游收货行 | 虚增出入库凑链；P2 即实现（P2.5 才做） |
| D20 | 财务边界 | 本系统只负责数量 + 单据金额；成本核算、收入确认、GR/IR 暂估外置 | 入库成本取 PO 行价；收入时点跟随 `title_transfer_point` | 本系统算 COGS；无暂估却出应付 |
| D21 | 供应商门户对象映射 | 内部供应商复用 SO / outbound delivery / 出库 / AR；外部供应商用 PO + inbound delivery（ASN）+ receipt + vendor_invoice；统一在 delivery | 门户视图与动作白名单 | 为外部供应商建 SO / 影子 org；门户直接过账；门户改价 |

---

## 3. 不变式（INV-IT）

| 编号 | 不变式 | 校验方式 | 状态 |
|---|---|---|---|
| INV-IT-1 | 交易事实单据不声明内部/外部判定字段 | `meta/tests/test_internal_trade_ssot.py` 扫描 schema | 已实施 |
| INV-IT-2 | 收货法人由组织树上溯，快照仅回退 | `test_receipt_service.py`（派生优先 / 派生不一致 / 回退快照 三条） | 已实施 |
| INV-IT-3 | 服务行不进退货单、不进库存过账，唯一判据 `items.item_type` | `test_sales_return_order.py` / `test_receipt_service.py` | 已实施 |
| INV-IT-4 | 跨法人只有 ISO 一条路径；`transfer_order.legal_entity_id` 恒等于收货 org 的法人 | 调拨守卫 `resolve_legal_entity` | 已实施（同法人） |
| INV-IT-5 | AR / AP 净额均 = 数量 × PO 行转移价；SO 行价只读复制，仅税额与在途/短收差异允许 | 待 P2 落地 | 未实施 |
| INV-IT-6 | 任意时刻重算匹配状态与现库一致 | 待 P2 落地（照 fulfillment_status INV-5 模式） | 未实施 |

---

## 4. 跨法人边界（P2 蓝本，不实现）

```
内部 PO（需求方，pair 源 + 转移价唯一 owner）
  ├─ 内部 SO（供货方，只读引用 PO 行价）→ 交货 → AR（数量 = 发货）
  └─ 收货（沿用 purchase_order 来源）→ AP（数量 = 收货）
        └─ 匹配清单（pair = PO 行）：在途 / 短收 / 超开 / 红字
```

四条硬约束：
1. **价格唯一 owner**：转移价只在 PO 行定价一次，SO 行只读复制（`price_source='internal_po'`）。
2. **配对单向**：仅 SO 侧持有 `source_purchase_order_id`，PO 侧不加反向字段。
3. **数量双事实**：发货量与收货量各自独立，不强制相等，差异进匹配清单。
4. **集采分收零新增字段**：集中采购组织形态下 PO 归属收货法人，天然无 ICO；跨法人代采必须走上述成对链路。

细化设计见 [`spec-intercompany-iso-so-po-2026-11-20.md`](spec-intercompany-iso-so-po-2026-11-20.md)。

---

## 5. 文档分级

| 层 | 文档 | 职责 |
|---|---|---|
| 决策层 | 本文 | 唯一裁决与禁止项 |
| 证据层 | `research-fusion-intercompany-2026-11-19.md` / `research-workday-intercompany-2026-11-19.md` / `research-sap-intercompany-2026-11-19.md` | 外部对标取证 |
| 证据层 | `d:/filework/docs/superpowers/specs/2026-10-04-org-party-internal-transaction-research.md` / `...-palantir-sap-research.md` | 主数据建模取证 |
| 实施层 | `spec-transfer-order-object-model-2026-11-02.md` / `spec-service-return-2026-11-19.md` / `spec-intercompany-iso-so-po-2026-11-20.md` / `spec-supplier-portal-2026-11-20.md` | 具体对象与流程细则 |

证据层文档头部均带「→ 本文」横幅，新增对标不再修改裁决。

---

## 6. 落地状态

| 项 | 结论 |
|---|---|
| 收货法人校验 | `receipt_service._legal_entity_of` + `_apply_header_defaults` 改为组织树上溯，快照仅回退 |
| party_relation 唯一约束 | **已存在**：`idx_party_relation_unique`（`party1_id, party2_id, role, le_org_id` 部分唯一，`meta/schemas/party_relation.yaml` §indexes） |
| 内部专项唯一索引（J8） | 暂缓：需先做存量重复数据体检，避免唯一索引创建失败阻塞启动 |
| INV-IT-1/2 测试 | 已实施，43 passed |
| 跨法人闭环 | 设计稿完成：`spec-intercompany-iso-so-po-2026-11-20.md`（SO-PO 成对，未实施） |
| P2-1 数据层 | 已实施：三个外键字段 + `internal_po` / `shipment_based` 枚举 + 迁移 v317；T8 绿 |
| 二次核查修正 | v1.5：时点载体改系统参数、ISO 仅 departure/arrival；`shipment_based` 需新增匹配分支 |

---

## 7. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-19 | v1.0 创建：D1-D9 裁决、INV-IT-1~6、P0 实施记录、P2 蓝本 |
| 2026-11-20 | v1.1：D6 与 §4 改为 SO-PO 成对（PO 为配对源与价格 owner）；INV-IT-5 改为双事实口径；新增闭环 spec |
| 2026-11-20 | v1.2：补 D10-D13（配对粒度 1:1、内部单据类型、服务行 AR 锚点、AP 强制 gr_based）；D9 匹配键改为 pair_id |
| 2026-11-20 | v1.3：补 D14（收货法人以 PO.org_id 为准）；闭环 spec 增场景覆盖矩阵 |
| 2026-11-20 | v1.4：补 D15-D17（所有权转移时点、直发、退货联动），对应闭环 spec P2-0 |
| 2026-11-20 | v1.5：二次代码核查修正 D15（载体改系统参数、仅 departure/arrival）与 D16（`shipment_based` 需新增匹配分支）；补 P2-1 落地状态 |
| 2026-11-20 | v1.6：补 D18-D20（多方贸易多 pair 串联、链式直发桥接锚点、财务边界外置） |
| 2026-11-20 | v1.7：D19 细化桥接链接字段与数量阶梯，排入 P2.5 草案 |
| 2026-11-20 | v1.8：补 D21（门户对象映射：内部复用销售对象、外部用 PO + inbound delivery、统一在 delivery）；实施层补门户 spec |
