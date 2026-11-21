# 客户寄售（Customer Consignment）设计说明

> 版本：v0.2（2026-11-21，按「单一事实 / 元数据 / 流程模型」审视后修正）
> 范围：**客户寄售**（我方把货放在客户现场，货权仍归我方，客户消耗时才确认收入并开票）。
> 依据：
> - `docs/specs/research-customer-consignment-2026-11-20.md`（v0.2，含 SAP / Oracle / Infor / 金蝶 / NetSuite / D365 / 用友）
> - `docs/specs/spec-supplier-consignment-2026-11-20.md`（供应商寄售，方向相反，只复用流程骨架）
>
> v0.1 → v0.2 的关键修正：
> 1. 补货 / 回收改为**复用 `transfer_order`**，不再新增 3 个发运类型（见 D2、§3）；
> 2. 补货 / 回收**不新增库存移动类型**，复用调拨既有事务类型（见 §7.2）；
> 3. 动作不再落头字段，统一由 `type_definitions.document_role` 派生（见 D10）；
> 4. 新增 §4「单一事实 / 元数据 / 流程模型审视」与 §18「与供应商寄售的对应边界」。

---

## 0. 结论与范围

### 0.1 一句话结论

平台当前**没有客户寄售的任何业务对象**。销售链路里真正冲突的只有两处：**发运即结转成本**、**发运行进开票池**。把补货 / 回收放到调拨域（不进 billing 池、不做 P&L）后，需要新造的只剩「客户现场库存位置 + 消耗确认事实 + 消耗驱动开票」三件套。

### 0.2 本期做 / 不做

| 做（P0） | 不做（P1/P2 或明确排除） |
|---|---|
| 客户现场库存位置（映射表，不改 `locations` 表结构） | 独立库存组织 / 独立成本中心（开放项 O1） |
| 补货 / 回收复用 `transfer_order`（调拨，不产生应收） | 新增 `SD_CONSIGN_*` 发运类型（v0.2 已取消） |
| 退货复用 `return_shipment` + 贷项（目标客户现场仓） | 供应商寄售对象 1:1 镜像（见 D8） |
| 客户消耗确认单（头 + 行，声明式状态机） | 客户门户 / 客户自助对账（P2） |
| 消耗行 → 销售发票的 doc_flow 与行来源策略 | 收款核销 / 客户支付对象（P2，平台当前无 AR 收款对象） |
| 寄售余额派生视图（客户 + 物料 + 地点） | 客户寄售 aging / 对账单（P1） |
| 拦截守卫 R1–R8 | ATP / MRP 是否计入（开放项 O2） |

### 0.3 判断「是不是客户寄售」的四条标准

1. 货物物理位置在客户处；
2. 货权与库存资产仍在我方账上；
3. 客户消耗/转售时才转移所有权并确认收入；
4. 补货与回收不产生应收，只有消耗产生应收。

---

## 1. 头部产品结论（详见研究文档）

| 产品 | 原生支持 | 标准做法 | 对本平台的关键启示 |
|---|---|---|---|
| SAP S/4HANA（SD） | 是 | 特殊库存 W + 四流程 KB/KE/KA/KR（631/633/632/634） | 四动作一一映射；补货/回收不开发票，消耗/退货才动钱 |
| Oracle Fusion SCM | 否（仅供应商寄售） | On-loan 销售订单 + 独立子库存 / 独立库存组织 | 用「位置」承载客户现场库存，不新增所有权维度 |
| Infor LN | 是（仓库类型 Consignment Owned） | 客户处寄售仓 + 消耗记录 → 发票行 / Consignment Invoicing | 补货零应收；唯一开票入口是消耗 |
| 金蝶云星空 | 是 | 客户属性仓（货主=企业、保管方=客户）+ 寄售结算单 → 应收 | 补货走**调拨**；结算单支持选单/自动匹配/导入 |
| NetSuite | 否（原生仅 vendor consignment） | 客户现场 Location + 转移单 + 手工/导入发票 | 反面案例：缺消耗对象与补货不开票守卫 |
| Dynamics 365 SCM | 否（原生仅 vendor consignment） | 客户站点/库位 + 转移单 + 消耗报表 → 销售订单开票 | 反面案例：消耗确认需接口定制 |
| 用友 YonSuite / U8 | 部分 | 客户寄售补货调拨 + 结算单/发货单开票 | 结算口径需实施确认 |

### 1.1 研究结论（与本文档决策的对应）

1. **库存载体**：Infor / 金蝶都是「库存仍在自有账上，只换保管方/存放地」→ D1、D9。
2. **开票唯一入口**：有原生能力的产品都只在消耗/结算环节开票 → D3、D4。
3. **补货走调拨**：金蝶「寄售直接调拨单」、Infor 补货订单 → D2（复用 transfer_order）。
4. **退货双路径**：未结算退回只动库存（SAP KA），已结算退回走贷项/负数应收（SAP KR）→ D7、R7。
5. **消耗来源三种**：选单匹配、自动匹配发货、批量导入 → §5.2 `source_type` 与 P1。
6. **对账报表刚需**：「客户处库存余额 + 已发未结数量」→ D5 与 P1。

---

## 2. 术语与边界

| 术语 | 含义 | 本平台承载 |
|---|---|---|
| 客户现场仓 | 物理在客户处、货权属我方 | `locations` 的 site + `customer_consignment_sites` 映射 |
| 补货 Fill-Up | 自有仓 → 客户现场仓，不开发票 | **`transfer_order`（调拨）** |
| 消耗 Issue | 客户现场仓 → 客户，确认收入 + COGS | `customer_consignment_consumption`（新）+ 库存出库 |
| 回收 Pick-Up | 客户现场仓 → 自有仓，不开发票 | **`transfer_order`（反向调拨）** |
| 退货 Return | 已开票货物退回客户现场仓，冲销收入 | `return_shipment` + `customer_invoice` 贷项 |
| 寄售余额 | 补货 − 消耗 − 回收（退货 +） | 派生视图，不建余额真源 |

**明确不做的语义扭曲**：

- 不用 `stock_segment_type='customer_owned'` 表达客户寄售（语义相反且当前被禁用）；
- 不用供应商寄售的 `owner_party_id` 表达客户寄售（客户寄售 owner 恒为我方）；
- 不把补货调拨当收入确认依据；
- 不新增 `SD_CONSIGN_FILL/PICKUP/RETURN` 发运类型（调拨/退货域已覆盖）。

---

## 3. 现状与差距（平台证据）

| 编号 | 差距 | 现状证据 | v0.2 处理 |
|---|---|---|---|
| G1 | 无客户寄售单据身份 | `type_definitions.document_category` 已含 `consignment`，v323 只种了采购 `PO_CONSIGN` | 补种调拨/退货/消耗类型，**不扩枚举** |
| G2 | 无客户现场库存载体 | `location_type` 仅 site/warehouse/zone/bin（`meta/schemas/location.yaml` L128-L139）；`customer_owned` 段被拒（`meta/services/stock_segment_service.py` L156-L160） | 映射表，不改表结构（D9） |
| G3 | 消耗无事实对象 | 只有供应商方向 `consignment_consumption` | 新建客户侧消耗（D3） |
| G4 | 发运行默认进 billing 池 | `shipment_line` 登记 `POOL_INVENTORY_ISSUE / POOL_BILLING`（`meta/core/doc_flow_schema.py` L82-L83） | **补货/回收不走 shipment，改调拨**；该差距对客户寄售不再触发 |
| G5 | 发运类别派生只认 return/standard | `meta/schemas/shipment.yaml` L75-L79 | **不再需要改**（退货仍走 return_shipment） |
| G6 | 发票行来源不支持消耗 | `SOURCE_TYPES` 仅 shipment/order/manual（`meta/services/customer_invoice_service.py` L84-L92） | 新增消耗来源（§8） |
| G7 | 无寄售余额/账龄 | 无对应视图或报表 | 余额视图 P0，账龄 P1 |
| G8 | 无客户收款对象 | 仅 `customer_invoice_schedule`（`meta/schemas/customer_invoice.yaml` L961） | P2，不在本期 |
| G9 | 调拨类型的类别约束 | `meta/schemas/transfer_order.yaml` L11-L12 注释声明 `document_category` 只允许 standard；代码中未检索到该校验（实现前确认） | 补种 `consignment` 类型；若确认存在校验则放开 |

---

## 4. 单一事实 / 元数据 / 流程模型审视

### 4.1 单一事实源（S1–S7）

| 编号 | 事实 | 唯一真源 | 约束 |
|---|---|---|---|
| S1 | 客户现场库存余额 | `inventory_balance`（按 `location_id`）+ 库存事务流水 | 禁止新建余额表；余额视图只读 |
| S2 | 开票锚点 | `doc_flow_edges` | 消耗行不落 `invoice_line_id`（v0.2 已删） |
| S3 | 销售价 | `rate_record`（键：客户+物料+单位+日期） | 消耗行是**快照**（含 `price_ref_id/price_source`），不反向影响价表 |
| S4 | 补货/回收动作 | `type_definitions.document_role`（自由字符串，如 `consignment_fill/pickup`） | 头不落 `consignment_action` 字段，前端从类型元数据读（D10） |
| S5 | 消耗状态 | 头 `status` + YAML `rules: state_transition` | 红冲守卫挂在 transition 上，不在服务里加第二套状态判断 |
| S6 | 幂等 | `idempotency_key` 唯一索引（与供应商消耗同构） | 键 = `org + customer + source_type + source_ref`（源单为空时不生成） |
| S7 | 方向身份 | `consignment_consumption`（供应商方向）保持独占 | 客户侧必须用 `customer_consignment_consumption`，不共享表 |

### 4.2 元数据驱动（M1–M5）

| 编号 | 结论 | 落地 |
|---|---|---|
| M1 | 单据类型、编号、权限、菜单走元数据/种子 | v328 迁移 |
| M2 | `document_category='consignment'` 已存在，不扩枚举 | 复用 |
| M3 | 调拨类型类别约束先确认再动（G9）：当前只看到注释，未检索到代码校验 | 补类型种子；若存在校验则放开 |
| M4 | 守卫集中在命名注册表 + YAML transition 引用，避免散落 if/else | `customer_consignment_guard` 模块 |
| M5 | 规则中心必须能看到消耗状态机与守卫（不是“若可配置规则”的模糊表述） | 新增来源 `customer_consignment`，映射 `SOURCE_ORDER` / `rule_keys` / `_ADAPTERS` / 视图 YAML |

> 注：平台通用 BO（非 task 域）的 `guards` 注册表尚未证实全量支持；实现时先查 `yaml_loader.parse_state_transition_guards` 的消费方。若不支持，则在 action 内调用同一守卫模块，并在 YAML `description` 标注守卫名，保证语义仍可发现。

### 4.3 流程模型驱动（P1–P5）

| 编号 | 结论 | 落地 |
|---|---|---|
| P1 | 补货/回收本质是调拨，不是销售发运 | 复用 `transfer_order`（已有 `POOL_TRANSFER_*`、`ISSUE_TO_SHIP / TRANSIT_OUT / TRANSIT_IN`） |
| P2 | 退货本质是客户退货 + 贷项，不是新发运类型 | 复用 `return_shipment`，目标地点 = 客户现场仓 |
| P3 | 消耗是唯一“所有权转移”事件 | 新对象 + `POOL_BILLING` 边 + 库存出库 |
| P4 | 流程声明集中在 `rules:`（状态迁移）与 `doc_flow` 规则 | 不写隐式状态流转 |
| P5 | 四动作与 SAP 631/633/632/634 对齐，但载体按平台域拆分 | §6 |

### 4.4 与采购侧（供应商寄售）对应的必要性

**结论：需要「语义 / 元数据 / 规则」对应，不需要「表 / 对象合并」。**

理由：

1. 两边的所有权维度不同：供应商寄售用 `owner_party_id`（供应商拥有），客户寄售用 `location_id`（我方拥有、存放在客户处）。合并表会产生大量互斥字段与方向分支；
2. 财务方向相反：供应商侧进 AP 匹配池（`POOL_AP_MATCH`），客户侧进 AR 开票池（`POOL_BILLING`）；
3. 平台既有先例是买卖分离（`purchase_order / sales_order`、`supplier_invoice / customer_invoice`），寄售沿用同一惯例更一致。

应当对齐的部分见 §18。

---

## 5. 对象模型

### 5.1 `customer_consignment_site`（客户寄售地点，新）

| 字段 | 类型 | 说明 |
|---|---|---|
| id | integer | 主键 |
| org_id | integer | 库存组织 |
| customer_account_id | integer | 客户（售达方） |
| location_id | integer | 关联 `locations`（必须 `site`） |
| effective_from / effective_to | date | 生效期 |
| is_active | integer | 启用 |
| remark | string | 备注 |

约束：

- `unique(org_id, customer_account_id, location_id)`；
- `unique(location_id)`（一个地点只映射一个客户，避免串客户）；
- 服务/拦截器校验 `location_type='site'`。

### 5.2 `customer_consignment_consumption`（消耗确认头，新）

| 字段 | 类型 | 说明 |
|---|---|---|
| consumption_no | string | `CCC-{YYYYMM}-{SEQ:6}` |
| org_id | integer | 库存组织 |
| customer_account_id | integer | 客户 |
| site_id | integer | 客户现场仓（引用 `customer_consignment_site`） |
| consumption_date | date | 消耗日期（取价与开票期间依据） |
| period_start / period_end | date | 对账期间（可空） |
| source_type | enum | `manual / delivery_match / import` |
| source_ref | string | 客户对账单号/接口批次 |
| idempotency_key | string | 唯一键：`org:customer:source_type:source_ref`（源单为空时不写） |
| total_qty / total_amount | number | 头汇总（确认时冻结） |
| status | enum | `draft / confirmed / reversed` |
| confirmed_at / confirmed_by | datetime/int | 确认痕迹 |
| reversed_at / reversed_by / reverse_reason | — | 红冲痕迹（只追加） |
| remark | string | 备注 |

### 5.3 `customer_consignment_consumption_line`（消耗确认行，新）

| 字段 | 类型 | 说明 |
|---|---|---|
| consumption_id | integer | 头 |
| line_no | integer | 行号 |
| item_id / uom_id | integer | 物料 / 单位 |
| qty | number | 消耗数量（>0） |
| lot_no / batch_id | string/int | 批次（可空，按平台批次能力） |
| unit_price | number | 消耗时快照价 |
| price_source | enum | `rate_record / price_list / contract / manual` |
| price_ref_id | integer | 价源记录 ID |
| amount | number | qty × unit_price（4 位） |
| remark | string | 备注 |

行**不落** `invoice_line_id`：开票匹配进度由 `doc_flow_edges` 派生（与供应商寄售同一原则）。
行不复制 `customer_account_id / site_id`（由头唯一确定）。

### 5.4 复用对象

| 对象 | 用途 | 改造点 |
|---|---|---|
| `locations` | 客户现场仓 | 不改表结构，仅通过映射表标记 |
| `transfer_order` | 补货 / 回收 | 放开类型 `document_category=consignment`；种类型 `TO_CONSIGN_FILL / TO_CONSIGN_PICKUP`，`document_role` 区分动作 |
| `return_shipment` | 退货 | 目标地点 = 客户现场仓；关联原发票生成贷项 |
| `inventory_transaction_types` | 消耗出库 | 优先复用 `CONSIGN_CONSUME`；不可参数化时再新增（风险 O8） |
| `customer_invoice / line` | 消耗开票 | 新增来源类型与 doc_flow |
| `doc_flow_edges` | 开票锚定 | 新池登记与新规则 |
| `rate_record` | 销售价 | 新键维度（客户 + 物料 + 日期） |

---

## 6. 流程与单据流

```mermaid
flowchart LR
    A[自有仓<br/>owned] -- "补货：调拨单<br/>无发票/无 P&L" --> B[客户现场仓<br/>owned + customer site]
    B -- "回收：调拨单<br/>无发票/无 P&L" --> A
    B -- "消耗确认<br/>收入+COGS+AR" --> C[客户]
    C -- "退货：退货单+贷项<br/>已结算退回" --> B
```

单据链：

```
补货：transfer_order(TO_CONSIGN_FILL)  → transfer_shipment/receipt → 库存位置转移
回收：transfer_order(TO_CONSIGN_PICKUP) → 反向调拨 → 库存位置转移
消耗：customer_consignment_consumption → 库存出库(CONSIGN_CONSUME) → 销售发票 → 应收期次
退货：return_shipment(目标=客户现场仓) → 库存入库 + 贷项凭证
```

关键点：

- **补货与消耗之间没有强制 1:1**，可以期初寄售库存直接消耗；
- 消耗确认不由调拨单派生，客户对账单/接口可直接生成；
- 补货/回收天然不进 `POOL_BILLING`，不需要改 `shipment_line` 池登记。

---

## 7. 库存与财务口径

### 7.1 库存事务

| 动作 | 事务 | 影响 on_hand | 财务 |
|---|---|---|---|
| 补货（自有仓 → 客户现场仓） | 调拨既有事务（`ISSUE_TO_SHIP / TRANSIT_*`，按调拨履约） | 总额不变，位置变化 | 无 |
| 消耗（客户现场仓 → 客户） | `CONSIGN_CONSUME`（复用） | 减少 | COGS（移动平均） |
| 回收（客户现场仓 → 自有仓） | 调拨既有事务 | 总额不变 | 无 |
| 退货（客户 → 客户现场仓） | 退货入库既有事务 | 增加 | 贷项冲销收入/COGS |

### 7.2 不新增移动类型

v0.1 计划新增的 `CC_FILL_OUT/IN`、`CC_PICKUP_OUT/IN`、`CC_RETURN_IN` **全部取消**：

- 补货/回收复用调拨域事务类型（与供应商寄售的 `SEG_TRANSFER_OUT/IN` 处理同一思路：能复用就不新增）；
- 消耗优先复用 `CONSIGN_CONSUME`（语义 = 寄售库存消耗出库）；若现有实现写死供应商方向，则改为参数化，仍不新增类型；
- 退货复用退货入库事务。

### 7.3 财务口径

| 事件 | 库存科目 | P&L / AR |
|---|---|---|
| 补货 | 自有仓 → 客户现场仓（仍在我方资产） | 无 |
| 消耗确认 | 客户现场仓减少 + COGS | 收入（开票过账）+ 应收 |
| 回收 | 客户现场仓 → 自有仓 | 无 |
| 退货 | 客户现场仓增加 | 贷项冲销收入/COGS；不开新票 |

---

## 8. 开票与 doc_flow

### 8.1 行来源策略

`customer_invoice.yaml` 的 `line_source_policy` 增加：

```yaml
invoice: [shipment_line, order_line, plan, service_confirmation, manual,
          consignment_consumption_line]
```

服务层新增 `SOURCE_CONSIGNMENT_CONSUMPTION = 'consignment_consumption'`，纳入 `SOURCE_TYPES`；行血缘支持消耗行。

### 8.2 池与规则

```python
# doc_flow_schema.py
"customer_consignment_consumption_line": (POOL_BILLING,)
```

新规则（seeds）：

- `id: consignment_consumption_line_to_customer_invoice_line`
- `source_bo: customer_consignment_consumption_line`
- `target_bo: customer_invoice_line`
- `pool: POOL_BILLING`
- 字段：`qty`、`amount`，attach 模式 `target_id = 发票行 ID`

### 8.3 补货 / 回收不产生发票

v0.2 口径变化：补货/回收是调拨，`transfer_order_line` **本来就不在** `POOLS_BY_SOURCE_BO` 的 billing 池中（见 `doc_flow_schema.py` L76-L92），因此不需要给 shipment 加类别守卫。仍保留防御性校验：任何由调拨行发起开票的请求一律拒绝。

### 8.4 退货与贷项

- `return_shipment` 生成贷项时，目标库存地点 = 客户现场仓；
- 退货必须关联原发票（R7）；未结算退回走回收调拨（无财务），不走贷项。

---

## 9. 价格

| 项 | 口径 |
|---|---|
| 价源参数 | `inventory.customer_consignment_price_source`，默认 `rate_record,price_list` |
| 取价时点 | 消耗确认（不是补货、不是开票） |
| 键维度 | `customer_account_id + item_id + uom_id + consumption_date` |
| 回退 | `rate_record` → `price_list` → 手工价（`price_source=manual` 留痕） |
| 快照 | 行级 `unit_price / amount / price_source / price_ref_id`，开票不重算 |
| 回溯调价 | 不做；确需调价走独立调价单/贷项，不改历史消耗 |

---

## 10. 守卫（拦截器）

| 编号 | 守卫 | 触发 | 错误码 |
|---|---|---|---|
| R1 | 客户现场仓只能被寄售动作触碰 | 普通销售出库/非寄售调拨的来源或目标是客户现场仓 | `CC_SITE_ACTION_DENIED` |
| R2 | 消耗必须客户匹配 | 消耗头客户 ≠ site 映射客户 | `CC_CUSTOMER_MISMATCH` |
| R3 | 消耗必须有库存 | 确认时客户现场仓余额不足 | `CC_STOCK_INSUFFICIENT` |
| R4 | 调拨不得开票 | 由 `transfer_order_line` 发起开票 | `INVOICE_SOURCE_NOT_BILLABLE` |
| R5 | 已开票消耗不可红冲 | 消耗行存在发票边且红冲会破坏已开票数量 | `CC_INVOICED_LOCKED` |
| R6 | 红冲只追加（已确认后单据冻结） | 红冲写反向事务不改原行；父单非 draft 时禁止增改明细行 / 删除单据 | `CC_STATE_INVALID` |
| R7 | 退货必须有原票 | 退货未关联原发票/贷项 | `INVOICE_RETURN_ORIGIN_MISSING`（复用） |
| R8 | 地点映射唯一 | 同一 location 多客户 / `location_type != site` | `CC_SITE_INVALID` |

实现分布（v0.3）：

| 守卫 | 落点 |
|---|---|
| R1 | `InventoryGuardService._assert_consignment_site_action`（来源白名单，仅出库方向） |
| R2 / R8 | `meta/core/interceptors/customer_consignment_guard_interceptor.py`（P48，写前） |
| R3 / R5 / R6 | `CustomerConsignmentService.confirm / reverse` + 拦截器行只读 / 禁删 |
| R4 | `CustomerInvoiceService.create_from_transfer` 一律拒绝 |
| R7 | `CustomerInvoiceService.create_credit_from_return_shipment`（R-INV-22，`INVOICE_RETURN_ORIGIN_MISSING`） |

`server.py` / `app_builder.py` 双路径挂载拦截器；状态迁移守卫在 YAML `state_transition` 中声明，动作层走同一服务。

---

## 11. 元数据、规则中心与权限

### 11.1 单据类型种子

| scope_bo | code | 名称 | document_category | document_role |
|---|---|---|---|---|
| transfer_order | `TO_CONSIGN_FILL` | 客户寄售补货调拨 | consignment | consignment_fill |
| transfer_order | `TO_CONSIGN_PICKUP` | 客户寄售回收调拨 | consignment | consignment_pickup |
| transfer_shipment | `TRS_CONSIGN` | 寄售调拨发运 | consignment | consignment_transfer |
| customer_consignment_consumption | `CCC_STD` | 客户寄售消耗确认 | standard | consumption |
| return_shipment | `RS_CONSIGN` | 客户寄售退货 | return | consignment_return |

动作唯一来源 = `document_role`，**头表不新增 `consignment_action` 字段**（S4/D10）。

### 11.2 规则中心

v0.3 修正：**不新增 source，也不改 `rule_scenarios.SOURCE_ORDER` / `_ADAPTERS` / `rule_center_view.yaml`**。

- 状态机：新 BO 的 `state_transition` 由 `bo_yaml` 适配器**自动收录**（扫描 registry，无白名单）；
- 单据流：`doc_flow_rule` 由 `doc_flow` 适配器从 DB 读取，v328 种子写入即可见；
- 采购侧与销售侧寄售共用既有来源，靠 `scope_bo` 区分（§18），不引入 `customer_consignment` 伪来源；
- 验证：`test_customer_consignment_rule_center.py`（2 passed）断言上述自动收录；
- 不做只读伪规则。

### 11.3 权限与菜单

| BO | 权限码 |
|---|---|
| `customer_consignment_site` | `{bo}:read/create/update/delete` |
| `customer_consignment_consumption` | `{bo}:read/create/update/delete` + action `confirm/reverse` |
| 菜单 | 库存 → 寄售 → 客户寄售（地点 / 消耗确认 / 余额）；**P1 未实现**（`skip_auto_menu: true`，待定父菜单与前端路由后补种子） |

---

## 12. 迁移与种子

新增 `meta/migrations/v328__customer_consignment_core.py`（v324–v327 已被占用）：

1. 建表：`customer_consignment_sites`、`customer_consignment_consumptions`、`customer_consignment_consumption_lines`；
2. 单据类型：`TO_CONSIGN_FILL / TO_CONSIGN_PICKUP / TRS_CONSIGN / CCC_STD / RS_CONSIGN`；
3. 编号序列：`CCC-{yyyymm}-{SEQ:6}`；
4. 参数：`inventory.customer_consignment_price_source`；
5. 权限/菜单种子；
6. **不新增**库存移动类型；
7. 确认调拨类型的类别校验：若存在则放开 `consignment`，不存在则只补类型种子；
8. 幂等：重复执行不重复插入；验证表/类型/序列存在且 `document_role` 正确。

---

## 13. API 与动作

| 端点/动作 | 说明 |
|---|---|
| BO CRUD（通用） | `customer_consignment_site`、`customer_consignment_consumption` |
| action `confirm` | 校验余额、写库存出库、冻结汇总、快照价 |
| action `reverse` | 仅无发票边可红冲；写反向事务；`reversed` |
| action `generate_invoice` | 已实现：由消耗行生成草稿发票（`customer_invoice.create_from_consumption`），复用 `create_from_consumption` 与 doc_flow 边 |
| 余额查询 | `GET /api/v1/customer-consignment/balance?customer_id=&item_id=&site_id=` |

动作注册：`meta/services/customer_consignment_actions.py` 提供 4 个动作；注册调用放在
`register_all_bo_actions()` 末尾（元数据契约 `C1_ACTION_MISSING` 要求 YAML 声明的
action 必须在同一 registry 可解析），`app_builder` / `server` 不再重复注册。

---

## 14. 测试（唯一入口 `python d:\filework\test.py`）

| 编号 | 测试 | 断言 |
|---|---|---|
| T1 | `test_customer_consignment_site.py` | 映射唯一；location 必须 site；客户/组织一致 |
| T2 | `test_customer_consignment_fill.py` | 补货调拨只做位置转移，总库存不变，无发票边 |
| T3 | `test_customer_consignment_transfer_guard.py` | 调拨行发起开票被拒；非寄售动作触碰客户现场仓被拒 |
| T4 | `test_customer_consignment_consumption.py` | 确认后客户现场仓减少、COGS 发生、价快照 |
| T5 | `test_customer_consignment_idempotent.py` | 同一 `source_ref` 重复提交不重复扣减 |
| T6 | `test_customer_consignment_pickup.py` | 回收无财务影响，余额正确 |
| T7 | `test_customer_consignment_return.py` | 退货入库 + 贷项；无原票退货被拒 |
| T8 | `test_customer_consignment_guard.py` | R1–R8 |
| T9 | `test_customer_consignment_invoice_flow.py` | 消耗行开票、doc_flow 边、红冲锁定 |
| T10 | `test_customer_consignment_balance.py` | 余额 = 补货 − 消耗 − 回收 + 退货 |
| T11 | `test_migration_v328.py` | 幂等、类型/序列/`document_role` 正确 |

回归：`test_transfer_order_*`、`test_return_shipment_*`、`test_customer_invoice_guard.py`、`test_doc_flow_*`。

---

## 15. 验收标准

1. 补货调拨过账后：库存总额不变、客户现场仓余额增加、**不产生任何应收/发票**；
2. 消耗确认后：客户现场仓减少、销售发票可从消耗行创建、有 doc_flow 边；
3. 回收后：客户现场仓减少、自有仓增加、无财务凭证；
4. 退货后：客户现场仓增加、贷项冲销原票、不产生新应收；
5. 寄售余额视图与库存事务账实一致；
6. 普通销售出库/非寄售调拨无法触碰客户现场仓；
7. 全部测试通过且 Ruff 无新增告警。

---

## 16. 分阶段任务

### P0（打通主链路）

| 编号 | 文件 | 改动 | 依赖 |
|---|---|---|---|
| S1 | `meta/schemas/customer_consignment_site.yaml`（新） | 客户寄售地点对象 | — |
| S2 | `meta/schemas/customer_consignment_consumption{,_line}.yaml`（新） | 消耗确认头/行 + `rules: state_transition` | S1 |
| S3 | `meta/migrations/v328__customer_consignment_core.py`（新） | 表 / 类型 / 序列 / 权限菜单 / 参数；确认调拨类别约束 | S1, S2 |
| S4 | `meta/services/transfer_order_service.py`（如存在类别校验） | 允许 `document_category=consignment`；仅补类型种子时此项可跳过 | S3 |
| S5 | `meta/services/customer_consignment_service.py`（新） | confirm / reverse / balance | S1–S3 |
| S6 | `meta/services/customer_invoice_service.py` L84-L92、L402-L420 | 新增消耗来源；拒绝调拨行开票 | S2, S5 |
| S7 | `meta/core/doc_flow_schema.py` L76-L92 | 登记消耗行池 + 新规则 | S6 |
| S8 | `meta/services/customer_consignment_actions.py`（新） | BO action 注册 | S5 |
| S9 | `meta/core/interceptors/customer_consignment_guard_interceptor.py`（新） | R2 / R8（R1、R3–R7 落点见 §10） | S3, S5 |
| S10 | `server.py` / `app_builder.py` | 拦截器 + action 挂载（双路径） | S8, S9 |
| S11 | 余额视图 / API（新） | 余额派生 | S5 |
| S12 | 规则中心接线 | **无需改动**：`bo_yaml` / `doc_flow` 适配器自动收录（已由测试验证） | S2 |

### P1

- 客户寄售 aging / 对账单；
- 「客户处库存余额 + 已发未结数量」标准报表；
- 消耗来源补齐：选单匹配、自动匹配发货、批量导入（P0 只做手工 + 导入）；
- 价格参数与 `rate_record` 客户键种子；
- 退货审批与部分贷项；
- 客户现场仓盘点（`inventory_count` 支持外部地点）。

### P2

- 客户门户 / 客户自助消耗上报；
- 客户收款与核销（依赖 AR 收款对象立项）；
- 多币种结算与汇兑；
- ATP/MRP 可用量口径（O2）。

---

## 17. 风险与开放项

| 编号 | 风险/开放项 | 说明 | 建议 |
|---|---|---|---|
| O1 | 是否独立库存组织 | 影响成本、科目、MRP | P0 不做；用 location 维度 |
| O2 | 寄售库存是否参与 ATP/MRP | 客户现场库存不可承诺 | 默认不参与，参数化后置 |
| O3 | 映射表与 `location_type` 双校验 | 只靠映射表可能被绕过 | 拦截器 + 测试覆盖 |
| O4 | 补货与消耗数量不闭环 | 允许期初寄售库存 | 只卡非负，不强制来源匹配 |
| O5 | 批次追溯 | 补货批次是否必须原批次消耗 | P0 允许批次为空 |
| O6 | 共享文件冲突 | `bo_action_registrations.py` 被多会话使用 | 动作实现仍独立成模块；仅在 `register_all_bo_actions()` 末尾追加 5 行注册（元数据契约要求），冲突已消化 |
| O7 | 财务凭证 | 平台无 GL | 只到应收期次 |
| O8 | `CONSIGN_CONSUME` 是否可复用 | 现有实现可能写死供应商方向 | 先参数化；不可行才新增类型，并记录决策 |
| O9 | 调拨两步履约成本 | 调拨有 ship/receive 两段，客户现场仓收货需操作 | 评估是否提供单步“直送客户仓”快捷动作 |
| O10 | 通用 BO 的 `guards` 引擎支持范围 | 目前只在 task 域确认 | 实现前查 `parse_state_transition_guards` 消费方 |

---

## 18. 与供应商寄售的对应边界

### 18.1 对应矩阵（语义对齐，对象不合并）

| 能力 | 供应商寄售（采购侧） | 客户寄售（销售侧） | 对齐方式 |
|---|---|---|---|
| 身份 | PO 类型 `PO_CONSIGN`（`document_category=consignment`） | 调拨类型 `TO_CONSIGN_FILL/PICKUP`（同 category） | 同一枚举、同一身份语义 |
| 库存载体 | `owner_party_id` + 供应商寄售段 | `location_id`（客户现场 site）+ 映射表 | 都表达“货权与位置分离”，维度不同 |
| 消耗 | `consignment_consumption`（CNS-） | `customer_consignment_consumption`（CCC-） | 状态机同构：draft → confirmed → reversed |
| 幂等 | `idempotency_key` 唯一 | 同名字段 + 同构键规则 | 同一实现口径 |
| 结算/对账 | `consignment_settlement` + advice xlsx | 销售发票 + 对账单（P1） | AP 与 AR 分离，报表形态对齐 |
| 红冲 | 反向事务 + `reversed`，不删原行 | 同 | 同一原则 |
| 补货 | 采购收货（PO 类别） | 调拨单 | 各自域内最自然载体 |
| 取价 | `rate_record`（供应商键） | `rate_record`（客户键） | 同价源，不同键维度 |
| 守卫/规则中心 | 寄售守卫 | 客户寄售守卫 | 同一来源、`factors.direction` 区分 |

### 18.2 可共享的 5 件事

1. `document_category='consignment'` 枚举与类型身份语义；
2. 消耗单状态机模板（draft/confirmed/reversed + 红冲追加）；
3. `idempotency_key` 生成与唯一索引口径；
4. 价格快照字段（`unit_price / price_source / price_ref_id`）；
5. 规则中心展示来源与报表骨架（advice ↔ statement）。

### 18.3 明确不共享的 4 件事

1. 消耗/结算业务表（方向、party、AP/AR 语义不同）；
2. 库存所有权维度（`owner_party_id` vs `location_id`）；
3. doc_flow 池（`POOL_AP_MATCH` vs `POOL_BILLING`）；
4. 单据类型与编号序列（CNS/CSL vs CCC）。

---

## 19. P0 实现契约（执行摘要）

> 本节省略设计论证，只放落地必须对齐的字段、种子、方法与验证命令。

### 19.1 表结构（3 张，均含 `tenant_id / created_at / updated_at`）

`customer_consignment_sites`：

```
id, tenant_id, org_id, customer_account_id, location_id,
effective_from, effective_to, is_active, remark, created_at, updated_at
UNIQUE(tenant_id, org_id, customer_account_id, location_id)
UNIQUE(tenant_id, location_id)
INDEX(org_id), INDEX(customer_account_id), INDEX(location_id)
```

`customer_consignment_consumptions`：

```
id, tenant_id, consumption_no, org_id, customer_account_id, site_id,
consumption_date, period_start, period_end, source_type, source_ref,
idempotency_key, total_qty, total_amount, status,
confirmed_at, confirmed_by, reversed_at, reversed_by, reverse_reason,
remark, created_at, updated_at
UNIQUE(tenant_id, consumption_no)
UNIQUE(tenant_id, idempotency_key)
INDEX(org_id, status), INDEX(customer_account_id), INDEX(site_id), INDEX(consumption_date)
```

`customer_consignment_consumption_lines`：

```
id, tenant_id, consumption_id, line_no, item_id, uom_id, qty,
lot_no, batch_id, unit_price, price_source, price_ref_id, amount,
remark, created_at, updated_at
UNIQUE(tenant_id, consumption_id, line_no)
INDEX(item_id), INDEX(uom_id), INDEX(consumption_id)
```

### 19.2 BO YAML 声明要点

- 三个 BO 均 `aspects: [audit_aspect]`；`display_name_field` 分别为 `customer_account_id`（地点用 code 更合适，实现时补 `code`）、`consumption_no`；
- `semantics.category: business_object`；`business_key`：地点 `[org_id, customer_account_id, location_id]`，消耗 `[consumption_no]`；
- 消耗头 `rules:` 声明 `state_transition`：`draft → confirmed`（confirm）、`confirmed → reversed`（reverse），服务层不再写状态 if；
- 字段 `status` 枚举 `draft/confirmed/reversed` 默认 draft；`source_type` 枚举 `manual/delivery_match/import`；
- 消耗行 `qty > 0`、`unit_price >= 0`，`amount` 由服务计算（前端只读）。

### 19.3 种子（v328）

| 类别 | code | 说明 |
|---|---|---|
| 类型 | `TO_CONSIGN_FILL` / `TO_CONSIGN_PICKUP`（transfer_order） | document_category=consignment，document_role=consignment_fill/pickup |
| 类型 | `TRS_CONSIGN`（transfer_shipment） | consignment |
| 类型 | `CCC_STD`（customer_consignment_consumption） | standard |
| 类型 | `RS_CONSIGN`（return_shipment） | return |
| 序列 | `CCC` | `CCC-{DATE:yyyymm}-{SEQ:6}`，date_field=consumption_date |
| 绑定 | `CCC_STD → CCC` | |
| 参数 | `inventory.customer_consignment_price_source` | 默认 `rate_record,price_list` |
| 权限 | `customer_consignment_consumption:confirm / :reverse` | 动作权限 |
| 移动类型 | **无新增** | 复用 `CONSIGN_CONSUME` 与调拨/退货既有类型 |

### 19.4 服务契约（`meta/services/customer_consignment_service.py`）

```python
class CustomerConsignmentError(ValueError):
    message: str; field_name: str; rule: str

class CustomerConsignmentService:
    def confirm(self, consumption_id, operator=None) -> dict
        # 1 头存在且 draft；2 行非空；3 site 有效（org/customer/日期）
        # 4 逐行校验收货地点余额；5 取价快照；6 写 CONSIGN_CONSUME 出库
        # 7 冻结 total_qty/total_amount；8 status=confirmed
        # 错误码: CC_NOT_FOUND / CC_STATE_INVALID / CC_SITE_INVALID
        #         CC_CUSTOMER_MISMATCH / CC_STOCK_INSUFFICIENT / CC_PRICE_MISSING
    def reverse(self, consumption_id, reason, operator=None) -> dict
        # 仅 confirmed；有发票边 -> CC_INVOICED_LOCKED；写反向事务；status=reversed
    def balance(self, *, customer_id=None, item_id=None, site_id=None) -> list
        # 只读：customer + item + location 聚合，金额按移动平均或快照成本
```

幂等：`idempotency_key` 唯一索引；`source_ref` 为空时不生成键。取价：`ControlParameterResolver` 读参数，`rate_record` 优先，未命中报 `CC_PRICE_MISSING`（允许 `price_source=manual` 绕过）。

### 19.5 开票与 doc_flow

- `customer_invoice_service`：新增 `SOURCE_CONSIGNMENT_CONSUMPTION`；`line_source_policy.invoice` 增加 `consignment_consumption_line`；`create_from_transfer` 一律拒绝；
- `doc_flow_schema.py`：`"customer_consignment_consumption_line": (POOL_BILLING,)`；
- 规则种子：`consignment_consumption_line_to_customer_invoice_line`（qty/qty，`target_id` attach）。

### 19.6 动作与守卫

- `meta/services/customer_consignment_actions.py`：`create / confirm / reverse / generate_invoice` 四个动作，均声明 `governance='audit'`；注册在 `register_all_bo_actions()` 末尾调用（元数据契约 `C1_ACTION_MISSING`），实现仍独立成模块；
- 消耗 YAML `ui_view_config.detail.actions` 声明 `customer_invoice.create_from_consumption`（`visible_when: status == 'confirmed'`）；三个 BO 的 `ui_view_config` 均补齐 `list / form / detail` 三态；
- 守卫模块 `meta/core/interceptors/customer_consignment_guard_interceptor.py`：R2 / R8 + R6 行只读 / 禁删（R1、R3–R5、R7 落点见 §10）；`server.py` 与 `app_builder.py` 双路径挂载；
- 余额 API：`GET /api/v1/customer-consignment/balance`，权限 `customer_consignment_consumption:read`。

### 19.7 执行批次与验证

| 批次 | 内容 | 状态 | 验证结果 |
|---|---|---|---|
| A | S1/S2/S3：3 个 YAML + v328 迁移 + 迁移测试 + schema 测试 | 完成 | schema 5 passed / v328 6 passed |
| B | S5–S8：服务 + 开票来源 + doc_flow + action | 完成 | consumption 12 passed / invoice_flow 11 passed |
| C | S9–S12：守卫 + 双路径挂载 + 余额 + 规则中心 | 完成 | guard 23 passed / balance 5 passed / actions 7 passed / rule_center 2 passed / v329 4 passed |
| 补漏 | UI 三态 + `generate_invoice` 动作 + R6 行冻结 | 完成 | metadata_contract 7 passed / action_contract 39 / governance 8 / openapi 9 / ui_actions 31 |
| 回归 | 开票守卫 + 行来源策略 + 规则中心 API + UI 契约 | 完成 | invoice_guard 41 / line_source_policy 9 / rule_center_api 32 / case_ui_contracts 8 / lifecycle 16 |

每批结束跑 Ruff（`--select E9,F821,F401`）与相关回归；测试唯一入口为 `python d:\filework\test.py`（禁直接 pytest）。
