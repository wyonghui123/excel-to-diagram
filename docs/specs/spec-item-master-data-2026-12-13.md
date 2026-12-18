# 商品主数据（零售口径）Spec — 变体 · 条码 · 包装换算 · 称重 · 可售范围

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：`item_listings` 只表达渠道 listing；门店经营属性真源为 `store_profiles`，履约策略真源为 `location_fulfillment_profile`（均以 `location_id` 引用 `location`，互不复制）；Q2/Q4/Q9/Q10 保持待决。

> 状态：**草案 v0.18（2026-12-13，待裁决）**。字段级设计，不是 DDL；建表仍由 `meta/schemas/*.yaml` 生成并走迁移。
> v0.3：新增 §4.9 SKU / 款式层判定（不建 SKU/SPU 对象，`items` 即 SKU，补 `style_code` 软聚合键）；§9 验收已按 §11.2 默认值写死；Q1 由代码验证闭合。
> v0.4：新增 §5.1 单一事实矩阵（13 项事实 → 唯一可写真源）、冲突裁决顺序、变更通道矩阵，并补 I-33…I-40；`items.barcode` 明确降级为派生只读列；补 3 条不采纳。
> v0.5：按「元数据模型驱动」取证校正换算两层语义（§5.1.1 / F7 / I-34）；新增 §11.3 六项缺口核验（含平台部分唯一索引、`freeze_on_issue` 无运行时消费）；新增 §12 平台约束 7 条 + 15 个实现任务。
> v0.6：§11.3 补 V7–V9（条件必填 / 只读平台原生可用且服务端拦截、物化服务落点、命名无冲突）；C7、T7、T10、T13 由「待验证」改为可执行；T7 标注字段策略与内部派生写的实测点。
> v0.7：T1 落地并取证（`items.yaml` 4 字段 + 三态 UI 已写入，生成 DDL 内存建库 3003 条语句 0 失败）；新增 C8（`sync_schema --check` 的 lint 阶段有 22 处**存量**违规，与商品改动无关，判漂移须用 `--no-lint`）；LINT-1/LINT-6 的具体触发口径补进 T1 / T7。
> v0.8：T2 落地并取证（`item_barcodes.yaml` 新建 + `items.yaml` 挂 `child_sections`；三条部分唯一索引生成后均为 `(tenant_id, …) WHERE …`，内存库实测唯一行为全部符合）；新增平台约束「`tenancy` 必须显式声明 `tenant`，否则按 `semantics.category` 推断为 `platform`（无 `tenant_id`）」；`idx_item_barcode_item` 因 `_deduplicate_indexes` 被主码唯一索引取代（沿用 `item_attribute_values` 先例）；枚举种子挪入 T8（M-0）。
> v0.9：T3 落地并取证（`item_uom_conversion.yaml` 补 `level_no` / `is_sales_uom` + `deletion_policy: restrict` + `unique(item_id, level_no)`；内存库实测层级重复被拒、跨商品同层级放行）；新增平台事实：`DeletionPolicy` 数据类**无 `mode` 字段**，`deletion_policy.mode` 仅为声明，运行时删除拦截靠 `restrict_on` / 反向 FK / 服务层守卫（I-13 的「被库存/未结单据引用」守卫仍需后续落点）。
> v0.10：T4 落地并取证（新建 [item_barcode_service.py](file:///d:/filework/excel-to-diagram/meta/services/item_barcode_service.py)：create/update/deactivate/delete 同事务同步派生列 + 审计；`resolve_by_barcode` 固定顺序 PLU → 店内码 → 全局码；14 项单测通过）；新增测试基建事实：`schema_subset.create_tables(with_indexes=True)` 解析索引时在列括号处截断，**会丢掉 `WHERE`**，使部分唯一索引在测试里退化为全表唯一（条码测试改为按快照行原样建索引）。
> v0.11：T5 落地并取证（`UomConversionGuardService.validate_item_immutable_fields`：`code` / `item_type` / `base_uom` / `is_weighted` 在「已签发（非 `draft`）且有过账库存事务或非零库存」时拒改并指引 `change_request`；拦截器 `item.crud_update` 前置接线；同文件 58 passed）。
> v0.12：T6 落地并取证（`validate_item_levels`：同商品 `level_no` 重复拒存 + 与相邻层级比较 `factor` 严格递增；更新时 `exclude_id` 排除自身；存量乱序不阻断无关写入；查询失败 fail-open）；拦截器 `item_uom_conversion` 创建/更新接线；同文件 71 passed、租户路径 13 passed / 4 skipped。
> v0.13：T7 / T8 / T13 落地并取证（`items.barcode` 降级派生只读且旧唯一索引消失；迁移 v549–v553 建表 / 补列 / 回填，7 passed；物化服务补写 `item_attribute_values`，21 passed）。
> v0.14：T10 / T11 / T14 落地并取证（`item_listings` 服务 + v554/v555 建表与枚举 + 17 passed；v557 门店可售回填 N=90 幂等 + 11 passed；`item_group_attributes` 模板服务 + v556 建表 + 14 passed；并修正 `item_listings.yaml` 索引缩进导致整份文件不参与生成的问题）。
> v0.15：T9 / T12 / T15 落地并取证（条码 23 passed + 换算守卫 71 passed；条码解析统一入口 `GET /api/v1/items/resolve-barcode` 注册到两处 app，WMS `_validate_item` 与导入 `_resolve_bo_lookup` 均改走 `ItemBarcodeService.resolve_by_barcode`；款式聚合只读服务 + 5 passed，不建表 / 不建外键）。
> v0.16：主线遗漏审计补齐（T16 商品主数据不变量守卫 I-01 / I-02 / I-10 / I-30 + Listing I-06 + T15 查询接口；26 + 14 + 2 passed，既有换算守卫 71 / 销售单位 / 导入解析 / 款式服务回归全绿，分层守卫仍为存量 2 项失败且无新增边）。
> v0.17：两项未闭合收口（T17 换算行删除守卫 I-13 / Q7 口径落地 + T7 `items.barcode` BO 直写实证）；T17 新增 12 项用例，同文件 38 passed，换算守卫 71 / 销售单位 11 回归全绿。
> v0.18：C8 记录的 22 处跨域 schema lint 存量违规清零（非商品域改动）：LINT-1 11 处补 `semantics.readonly_always`；LINT-2 6 处补 `value_help.source`（`stocking_type` / `freight_order_status` / `piece_rate_warning_severity` 由 v559 播种，`stock_segment_type` 追加 `supplier_custody`）；LINT-6 5 个存量布尔字段按 lint 口径入 `schema_lint_baseline.json`；`sync_schema --check` 与 `schema_lint --fail-on-stale` 均 exit 0。
> 上游研究：[research-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-item-master-data-2026-12-13.md)（SAP / D365 / Shopify / 国内 / GS1）。
> 下游：[spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) §4.3 的字段级职责由本 spec 接管，零售侧只保留引用约束。
> 底座：`meta/schemas/` 下 `items` / `item_uom_conversion` / `item_structure` / `item_structure_line` / `item_structure_attribute` / `item_attribute_values` / `item_xref` / `item_group`，以及 `uom`、`batches`。
> 边界：本 spec 只定义「商品是什么」；不定义「门店怎么卖」（零售域）、「库存怎么记」（库存域）、「价怎么算」（定价域）、「秤怎么打」（设备域）。

---

## 0. 结论先行

1. **底座比预期完整**：变体、组合商品/BOM、类目树、属性值、外部料号、批次效期、单位精度都已存在，**不需要第二套商品模型**。
2. **真缺口只有 4 类**：① 称重标识与 PLU；② 一品多码（`items.barcode` 是单列）；③ 包装层级与可售单位声明（`factor` 只有算术，没有语义）；④ 门店可售范围（listing）。
3. **变更面收敛为 5 处**：`items` 补 3 列 + 1 个软键 `style_code`（§4.9）、`item_uom_conversions` 补 2 列、新建 `item_barcodes`、新建 `item_listings`、P2 新建 `item_group_attributes`。其余 8 张表**零改动**。
4. **三个硬口径**：条码不是库存维度（多码共用一份余额）；换算只经 `base_uom` 中转（不可能成环）；拆零/组装走库存单据，不改换算率（银豹/思迅同口径）。
5. **分期按「能不能开单」切**：M1 = 称重 + 多码 + 层级声明；M2 = 门店可售；M3 = 类目模板 + 变体维度值可读。
6. **迁移最大风险不在新表，在存量数据**：`items.barcode` 回填可能撞唯一键；存量称重商品**无法自动识别**，只能给候选清单人工确认。
7. **SKU 不需要独立主数据对象**：`items` 一行就是一个 SKU（可开单单元），头部只有 D365 因法人级 release 才拆可售副本；缺的是「同款聚合」，用 `style_code` 软键补，不建 SPU 父行（§4.9，研究依据见 research §11）。
8. **单一事实已逐项核对**（§5.1）：13 项事实中 11 项只有一个可写真源，2 项属「有生命周期的派生 / 快照」（`items.barcode` 过渡派生列、`batches.expiry_date`）；据此补 8 条不变量（I-33…I-40）与「一个字段一条变更通道」矩阵，禁止「版本化 + 审批」双轨。
9. **平台约束会改变实施方式**（§12.1）：`freeze_on_issue` 全仓无运行时消费 ⇒ 冻结必须写守卫；部分唯一索引可用但同字段组合只能声明一条；子表必须走 `child_sections`（`nested:` 是死声明）。据此把实现拆成 15 个可验收任务（§12.2）。

---

## 1. 范围

| 在范围 | 不在范围 |
|---|---|
| 商品身份（编码/条码/PLU/外部料号） | 门店价格与促销（零售 R3） |
| 计量（基本单位/包装层级/换算/称重精度） | 库存记账与分段（库存域 + 零售 R2） |
| 可售性（门店 listing、状态） | POS 前端、扫码枪、电子秤、价签（设备域） |
| 组合（结构/BOM/组合商品） | 采购价格、供应商协议（采购域） |
| 属性（类目、属性值、变体维度） | 会员、储值（会员域） |
| 效期（批次/保质期/临期阈值） | 多组织法人级发布（组织域） |

---

## 2. 现状盘点与复用判定

| 能力 | 现有对象 | 判定 |
|---|---|---|
| 商品锚 | `items`（`code` 唯一、`item_type`、`base_uom`、`sales_uom`、`status ∈ {draft,active,frozen,inactive}`、`revision_policy`） | 复用 |
| SKU / 款式层 | `items` 即 SKU（一条 = 一个可开单单元）；款式聚合无独立对象，仅 `variant_of_item_id`（且限定物化变体） | 复用 + 补 1 个软键 `style_code`（§4.9） |
| 单位精度 | `uom.decimal_places` | 复用，称重精度真源 |
| 换算 | `item_uom_conversions`：`(item_id,uom_id)` 唯一，`factor` = 1 个 uom 折合多少 `base_uom`，`>0` 且 ≤10 位小数，方向写死、经 base 中转 | 补 2 列 |
| 条码 | `items.barcode` 单列 + 全局唯一 | 不足，改 1:N |
| 称重 | `net_weight` / `gross_weight`（包装规格重量） | 不足（无计价标识） |
| 效期 | `batch_tracked` / `shelf_life_days` / `storage_condition_id`；`batches.produced_at` / `expiry_date` | 复用，缺阈值 |
| 变体 | `structure_role ∈ {none,model,option_class}` + `config_*_policy` + `variant_of_item_id` / `variant_config_hash`（唯一）+ `item_structure_attributes`（可配置特征）+ `attribute_definition.is_configurable` + `item_attribute_values` | 复用 |
| 组合商品 | `item_structures`（`usage ∈ {production,engineering,sales,costing}`、`bundle_fulfillment_policy`、`bundle_ship_mode`、`valid_from/to`）+ `item_structure_lines`（`qty_per`/`optional_flag`/`scrap_rate`） | 复用，补口径 |
| 类目 | `item_groups`（树、`code` 唯一、`parent_id`） | 复用；属性模板缺 |
| 外部料号 | `item_xrefs`（`partner_type ∈ {customer,vendor,manufacturer}`，`(item_id,partner_type,partner_id)` 唯一） | 复用 |
| 可售范围 | 无 | 新建 |

---

## 3. 目标模型

```
item_groups（类目树）
  └─ items（SKU 锚；每个可售单元一条）
       ├─ item_attribute_values      属性值 / 变体维度值（1:N）
       ├─ item_barcodes              条码（1:N；GTIN / 店内码 / PLU / 供应商码）
       ├─ item_uom_conversions       包装层级（1:N；经 base_uom 折算）
       ├─ item_xrefs                 客/供/制造商料号（1:N）
       ├─ item_structures            结构版本（1:N；usage=sales ⇒ 组合商品）
       │     └─ item_structure_lines 组件与用量
       └─ item_listings              门店可售（1:N）
batches（1:N 挂 items；仅 batch_tracked）
```

读法：**一条 `items` 记录 = 一个可开单单元**（散称商品、单瓶、箱装单卖品、变体、组合品各算一条）。包装层级不产生新 `items` 行；变体与组合品产生新 `items` 行（变体由物化生成）。

---

## 4. 字段级设计

> 只列「会改变行为」的字段；`id` / `created_at` / `updated_at` / `revision_no` 等通用列不重复。枚举写 `{a,b,c}`；数值精度按平台惯例 `numeric(18,4)`，重量/数量精度由 `uom.decimal_places` 决定。

### 4.1 `items` 补 3 列

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `is_weighted` | boolean | not null，默认 `false` | 散称/按重（按量）计价销售。影响 POS 必须录数量、条码可缺省、序列号禁用 |
| `near_expiry_days` | integer | 可空，> 0 | 临期阈值（天）。`expiry_date − today ≤ 该值` 即临期，供零售 R3 折价/下架判定 |
| `min_remaining_shelf_life_days` | integer | 可空，≥ 0 | 收货时剩余保质期下限（天），低于则拒收或审批放行 |

不变量：

- **I-01** `is_weighted=true` ⇒ `base_uom` 对应 `uom.decimal_places ≥ 1`（数量必须能表达小数）；`serial_tracked=false`；`structure_role='none'`。
- **I-02** `near_expiry_days` / `min_remaining_shelf_life_days` 仅在 `shelf_life_days` 非空（或 `batch_tracked=true`）时可填；`near_expiry_days < shelf_life_days`；`min_remaining_shelf_life_days ≤ shelf_life_days`。
- **I-03** 已签发（`status='active'`）且已有 posted 交易或非零库存时，修改 `is_weighted` 必须走审批（`change_request`），并从生效时点起对新交易生效；历史行不复算。
- **I-04** `is_weighted` 属建议新增的签发冻结字段（见 §7.1），冻结后修改一律拒绝。

### 4.2 `item_barcodes`（新建，1:N 挂 `items`）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `item_id` | FK | not null | 所属商品 |
| `barcode` | text(30) | not null | 码值。`barcode_type='plu'` 时 `^\d{4,5}$`；GTIN 时长度 ∈ {8,12,13,14} 且校验位正确 |
| `barcode_type` | enum | `{gtin,internal,plu,supplier}`，默认 `gtin` | 厂商码 / 自编店内码 / 生鲜 PLU / 供应商码 |
| `uom_id` | FK | 可空 | 该码对应的销售包装单位；空 = `base_uom`；非空必须已存在于该商品的 `item_uom_conversions` |
| `location_id` | FK | 可空 | 空 = 连锁全局码；非空 = 门店店内码（仅该门店可扫），location 必须 `warehouse_role='store'` |
| `is_primary` | boolean | not null，默认 `false` | 仅用于展示/打印；**不参与解析优先级** |
| `status` | enum | `{active,inactive}`，默认 `active` | 停用码不可新扫，历史 `barcode_used` 保留 |
| `description` | text | 可空 | 备注（如「12 瓶/箱」「2026 春节装」） |

索引与唯一：

| 索引 | 定义 | 目的 |
|---|---|---|
| `uq_item_barcode_global` | unique(`barcode`) where `location_id is null` | 全局码跨商品唯一 |
| `uq_item_barcode_store` | unique(`location_id`,`barcode`) where `location_id is not null` | 店内码只在店内唯一（GS1 2x 前缀口径） |
| `uq_item_barcode_primary` | unique(`item_id`) where `is_primary=true` | 每商品至多一个主码 |
| `idx_item_barcode_item` | (`item_id`) | 商品详情/列表 |
| `idx_item_barcode_uom` | (`uom_id`) | 按包装解析 |

码型语义：

| 码型 | 用途 | 典型场景 | 校验 |
|---|---|---|---|
| `gtin` | 厂商码，一品多码的主力 | 多规格、多包装、季节包装 | 校验位；同商品可多条 |
| `internal` | 自编店内码（EAN-13 前缀 2 / 20–29） | 散装自封袋、临时商品 | 校验位；可 `location_id` 限定 |
| `plu` | 4–5 位 PLU | 生鲜、烘焙、熟食 | 仅 `item_type='goods'`；同码全局唯一 |
| `supplier` | 供应商侧码 | 一品多供、到货扫码收货 | 不做校验位强校验 |

不变量：

- **I-05** 条码**不是库存维度**：`inventory_balance` 不出现 `barcode`；同商品多码共用一份余额。
- **I-06** 任一门店存在有效 `item_listings`（`listed`）时，该商品至少 1 条 `active` 条码；`is_weighted=true` 可用 `plu` 满足。
- **I-07** `barcode` 变更（新增/停用）不写商品版本、不触发 `revision_policy`；但停用主码需审计。
- **I-08** 秤码（动态生成、含重量/金额）**不入表**；只存 PLU，解析规则见 §6.1。

### 4.3 `item_uom_conversions` 补 2 列

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `level_no` | integer | not null，默认 `1` | 相对 `base_uom` 的包装深度。1 = 第一层包装（如 1 盒 = 10 个），2 = 第二层（1 箱 = 12 盒） |
| `is_sales_uom` | boolean | not null，默认 `false` | 是否允许按该单位销售（POS 选单位 / 扫箱码按箱卖） |

不变量：

- **I-09** unique(`item_id`,`level_no`)；同商品内按 `level_no` 升序，`factor` **严格递增**（高一层必须更大，否则拒存）。
- **I-10** `items.sales_uom` 非空时，必须等于 `base_uom` 或指向 `is_sales_uom=true` 的换算行。
- **I-11** 换算恒经 `base_uom` 中转，**禁止** uom↔uom 直连（图深恒 1，结构上不可能成环）；`factor` 方向不新增「反向」写法。
- **I-12** 拆零（箱 → 个）与组装（个 → 箱）走库存单据（`inventory_adjustment` / 组装拆包），**不改 `factor`**；包装层级不产生第二份库存。
- **I-13** 已有非零库存或未结单据引用某 `uom` 时，删除该换算行 **restrict**。`mode: restrict` 已在 T3 声明（`item_uom_conversion.yaml`）；平台 `DeletionPolicy` 无 `mode` 字段、该声明不产生运行时拦截，故由 T17 在拦截器 `crud_delete` 前置落守卫（Q7 口径见 §11）。拒绝条件三条：① 该「商品 + 单位」已有过账库存事务（`inventory_transactions.item_id + uom_id`）；② 该单位是商品当前 `items.sales_uom`（删掉会破坏 I-10）；③ 该「商品 + 单位」仍出现在未结单据行（`inventory_issue_line` `line_status ∈ {draft, issued}`、`purchase_order_line` / `sales_order_line` `status='open'`）。三条均为行级精确匹配、缺表 / 查询失败 fail-open；「非零库存」不单独作为条件——`inventory_balance` 只有 `item_id` 无 `uom_id`，按库存余额判单位不可表达，由①的过账事务与③的未结行覆盖。

### 4.4 `item_listings`（新建，商品 × 门店）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `item_id` | FK | not null | 商品（必须 `status='active'` 且 `structure_role='none'`） |
| `location_id` | FK | not null | 门店；必须 `warehouse_role='store'` |
| `status` | enum | `{listed,delisted,blocked}`，默认 `listed` | 可售 / 停售 / 禁售（质量或合规） |
| `valid_from` | date | 可空 | 生效起；空 = 立即 |
| `valid_to` | date | 可空 | 生效止；空 = 长期；必须 ≥ `valid_from` |
| `source` | enum | `{manual,rule}`，默认 `manual` | 手工维护或按类目/门店组批量生成 |
| `block_reason` | text | 可空 | `blocked` 时必填 |

索引：unique(`item_id`,`location_id`)；(`location_id`,`status`)；(`item_id`)。

不变量：

- **I-14** 有效 listing = `status='listed'` 且 `today ∈ [valid_from, valid_to]`（空视为不限）。无有效 listing ⇒ POS 拒绝新单；**退货不受限**（引用历史交易行）。
- **I-15** `blocked` 优先于 `listed`：`blocked` 期间即使窗口有效也禁止开单，`block_reason` 必填。
- **I-16** 父商品（`structure_role='model'`）禁止建 listing；变体必须各自建 listing。组合商品（`usage='sales'` 的父）可以建。
- **I-17** 停售/禁售**不动库存**：余额仍可调拨、退货回架、报损；只是不能新卖。
- **I-18** 批量生成走服务层（按类目 × 门店组展开成行），不建批次表、不在表内存规则。

### 4.5 `item_group_attributes`（P2 新建，类目属性模板）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `item_group_id` | FK | not null | 类目 |
| `attribute_code` | text(60) | not null | 指向 `attribute_definition`（`status='active'`） |
| `required_flag` | boolean | not null，默认 `false` | 该类别商品必填 |
| `default_value_text` | text | 可空 | 新建商品时带出的默认值（按 `data_type` 解析，须落在值域内） |
| `display_order` | integer | not null，默认 100 | 表单/详情排序 |

unique(`item_group_id`,`attribute_code`)；(`attribute_code`)。

语义边界：

- **I-19** 模板**只做「默认值 + 必填校验」**，不做读值继承：属性值仍只存在 `item_attribute_values`（单一真源）。
- **I-20** 父类目模板对子类目**可继承**（校验时合并，子类目同 `attribute_code` 覆盖父项），但不产生行的复制。

### 4.6 变体（复用，不加表）

| 角色 | 承载 | 约束 |
|---|---|---|
| 父（模型） | `items.structure_role='model'` + `config_materialize_policy ∈ {manual,auto}` + 结构版本 `item_structures` | 维度由 `item_structure_attributes` 声明；`attribute_definition.is_configurable=true` |
| 子（变体） | 物化生成的 `items` 行：`variant_of_item_id` 指向父，`variant_config_hash` 与父组成幂等键 | 独立 `code` / 条码 / 价格 / listing / 库存；`structure_role='none'` |
| 维度值 | `item_attribute_values`（`attr_code` = 结构特征编码） | 变体行必须可读出维度值，否则列表无法显示「红/XL」 |

不变量：

- **I-21** 变体维度数 ≤ **5**（对齐 D365 五维）；单模型变体数不设硬限（2,048 仅作性能参考），物化必须是显式动作（`manual` 或 `auto`）。
- **I-22** 父商品不可售：不建 listing、不开单；父的行只用于定义结构与配置。
- **I-23** 变体维度值写入 `item_attribute_values` 是物化服务的**新增交付项**（现状未验证，见 §11 G1）；未写入前变体可卖但不可读，不允许上线。

### 4.7 组合商品 / BOM（复用 `item_structures`）

口径：

| `bundle_fulfillment_policy` | 语义 | 库存扣减 | 适用 |
|---|---|---|---|
| `explode_only` | 组合无库存，卖即拆 | 按结构行扣组件 | 现制拼盘、临时礼盒 |
| `pre_packed_or_explode` | 先扣组合自身库存，不足拆组件 | 先组合后组件 | 礼盒（可预先组装） |
| `pre_packed_or_backorder` | 先扣组合，不足欠单 | 只扣组合，不拆 | 不可拆的高价套装 |

不变量：

- **I-24** 组合商品自身是一条 `items`（可独立定价、独立 listing）；组件价不参与组合取价（取价走 `rate_table`）。
- **I-25** `explode` 过账时，交易行必须快照 `structure_id` + `revision` + `base_qty`，并逐行展开库存流水；否则不可复算（对零售 §4.4.5 的交付项）。
- **I-26** 结构行 `valid_to` 必须随组件停用而切断；已发生交易的组合不回算历史结构。
- **I-27** 组合促销（买组合减价、捆绑价）属零售 R3 `promotion_rule(bundle_price)`，不在结构表表达。

### 4.8 效期（复用）

- 到期日 = `batches.produced_at + items.shelf_life_days`，收货时写入 `batches.expiry_date`（既有权威）。
- 临期判定：`expiry_date − today ≤ items.near_expiry_days`；折价/下架动作由零售 R3 执行。
- 收货校验：`expiry_date − 收货日 ≥ items.min_remaining_shelf_life_days`，否则拒收（可配审批放行）。
- **I-28** 不新建效期表；`shelf_life_days` 变更不改历史批次的 `expiry_date`（批次落库即冻结）。

### 4.9 SKU / 款式（SPU）层（复用 + 1 个软键）

**结论：不新建 SKU 表，也不建 SPU 父行。** `items` 的一行就是一个 SKU（可开单单元）；头部所谓「SKU 主数据」在本平台已由 `items` 承担。缺的是**同款聚合**，用一个软键补，不动模型。依据见 [research-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-item-master-data-2026-12-13.md) §11。

| 层 | 承载 | 可售 | 说明 |
|---|---|---|---|
| SKU | `items` 一行 | 是 | `code` 唯一；条码 / 换算 / listing / 库存余额都挂这一行 |
| 款式（SPU） | `items.style_code` 同值聚合 | — | 只做展示聚合、按款促销、报表；不产生库存、不参与取价、不参与扫码解析 |
| 可配置模型 | `structure_role='model'` + 物化 | 否（I-22） | 仅用于「需要配置器 + 结构版本」的场景；普通多规格**不走这条路** |

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `style_code` | text(40) | 可空 | 同款聚合键。单规格商品留空（自身即一款）；普通多规格各 SKU 填同值。不做唯一约束、不建外键 |

不变量：

- **I-29** `style_code` 只做聚合：不参与扫码解析、不参与取价、不产生库存行；为空时聚合退化为「自身」。
- **I-30** 同一 `style_code` 下各 SKU 必须同 `item_group_id`、同 `base_uom`；由服务层校验（软键无 DB 约束兜底）。
- **I-31** 普通多规格**不得**用 `structure_role='model'` 当款式层：模型意味着可配置与物化，会额外产生结构与变体行，且父不可售（I-22）。
- **I-32** 不引入第二套 SKU 编码：`code` 即 SKU 码；不复制 D365 的 item number（那是法人级 release 的产物，§10-7 已否）。

**与 D365 的差别（需说明）**：D365 的 Released product 是「定义 × 法人」的可售记录，属组织域；我们的 `items.org_scope: global` + listing 已覆盖「哪些门店可售」，不引入法人级 SKU 副本。

---

## 5. 不变量汇总（按拦截层）

| 编号 | 不变量 | 拦截层 |
|---|---|---|
| I-01 / I-02 | 称重与阈值的字段级前提 | schema constraints + 服务层校验 |
| I-03 / I-04 | `is_weighted` 变更审批 / 签发冻结 | `change_request` + 守卫（`freeze_on_issue` 仅声明级） |
| I-05 / I-06 | 条码非库存维度 / 有效 listing 必须有码 | 设计约束 + listing 校验守卫 |
| I-07 / I-08 | 条码变更不触发版本 / 秤码不入表 | 服务层 |
| I-09…I-13 | 层级唯一、factor 递增、经 base 中转、拆零走单据、删除 restrict | schema 唯一索引 + 服务层 + 库存域守卫 |
| I-14…I-18 | listing 有效期、blocked 优先、父不可 listing、不动库存、批量不落规则 | POS 入口校验 + 服务层 |
| I-19 / I-20 | 模板不做读值继承、可继承用于校验 | 服务层 |
| I-21…I-23 | 维度 ≤5、父不可售、维度值必须可读 | 物化服务 + listing 守卫 |
| I-24…I-27 | 组合独立定价、结构快照、valid_to 切断、促销外置 | 库存过账 + 交易行快照 |
| I-28 | 效期不改历史批次 | 批次域守卫 |
| I-29 / I-30 | `style_code` 只聚合 / 同款字段一致 | 服务层 |
| I-31 / I-32 | 普通多规格不用 model / 不建第二套 SKU 编码 | 服务层 + 设计约束 |
| I-33 / I-34 | 维度值唯一真源 / 有效换算率解析序 | 物化服务 + 换算解析 |
| I-35 / I-36 | 条码解析唯一入口 / 可售性交集口径 | 解析函数 + POS 入口 |
| I-37 / I-38 | 库存只按 `base_uom` / 批次到期日一次生成 | 库存域 + 批次域 |
| I-39 / I-40 | 临期阈值单点 / `style_code` 只作标签 | 零售 R3 只读 + 服务层 |

### 5.1 单一事实矩阵（Single Source of Truth）

> 判定口径：**可写**载体才算真源。同一事实若出现两个可写载体 ⇒ 先裁决唯一真源，其余降级为「派生只读」或「不可复算的快照」，并写明生命周期。派生成分必须由真源在同一事务 / 同一动作内生成；快照只允许出现在交易行与批次行。

| # | 事实 | 唯一可写真源 | 其余载体与角色 | 生命周期 |
|---|---|---|---|---|
| F1 | 商品身份（是什么） | `items`（`code` / `item_type` / `item_group_id`） | `item_xrefs` 只存外部料号映射，不是身份 | 长期 |
| F2 | 维度值（红 / XL） | `item_attribute_values` | `items.name` 仅兜底展示，**禁止被解析或反推维度**（I-33） | 长期 |
| F3 | 维度轴（哪些特征可配置） | `item_structure_attributes` + `attribute_definition.is_configurable` | 类目模板 `item_group_attributes` 只给默认值与必填校验（I-19） | 结构版本内 |
| F4 | 条码 → 商品 | `item_barcodes` | `items.barcode` 过渡派生只读列（同事务同步，V3 删列）；秤模板 / POS 缓存里的码表是**下发副本**，不可回写 | 过渡期（至 V3） |
| F5 | PLU | `item_barcodes.barcode_type='plu'` | 秤模板中的 PLU 是下发副本；改 PLU 须先改主数据再下发（§7.1） | 长期 |
| F6 | 商品特有换算率 | `item_uom_conversions.factor` | `level_no` 只是排序标签，不承载算术；交易行 `uom_factor_snapshot` 是快照 | 长期（变更受 §7.1 守卫） |
| F7 | 类级（同组）标准换算 | `uom_conversions`（`uom_group_id` + `uom_id`） | 只覆盖**同一计量组内**单位；商品级未命中且两端点同组时才用；不与商品级相乘（I-34 已按 `uom_quantity_service` 实际两层序校正） | 长期 |
| F8 | 库存记账单位 | `items.base_uom`（冻结） | 交易行 `uom_id` + `uom_factor_snapshot` 是快照；不可由 `sales_uom` 反推（I-37） | 商品生命周期 |
| F9 | 门店可售 | `item_listings` 有效行 | `items.status` 只管全局生命周期，二者取**交集**（I-36） | 行级有效期 |
| F10 | 商品全局生命周期 | `items.status` | listing 的 `delisted` 只是门店级停售，**不得回写** `items.status` | 长期 |
| F11 | 临期阈值 | `items.near_expiry_days` | 零售 R3 促销规则只**读**该值，不得复制第二份天数（I-39） | 长期 |
| F12 | 批次到期日 | `batches.expiry_date` | `items.shelf_life_days` 只在**生成批次时**计算一次；改保质期不回算历史批次（I-38） | 批次生命周期（冻结） |
| F13 | 款式（同款聚合） | `items.style_code`（text(40)，可空） | 标签非实体：不建 style 表 / 不走 `item_group` 子节点 / 不作外键（I-40） | 长期 |

**结论**：13 项事实中 F1–F3、F5–F11、F13 共 11 项是单点可写；F4（条码冗余列）与 F12（批次到期日）属「有生命周期的派生 / 快照」，已在矩阵里写明退出条件与冻结语义。

#### 5.1.1 冲突裁决顺序（固定，不允许场景自行决定）

| 场景 | 固定顺序 | 冲突处理 |
|---|---|---|
| 扫码 → 商品（F4） | ① 本店店内码（`location_id`=当前门店，`active`）→ ② 全局码（`location_id is null`，`active`） | 命中不同 `item_id` ⇒ **拒扫并告警**，不做「后写覆盖」，由主数据侧裁决 |
| 扫码 → 销售单位（F6/F8） | ① 条码行 `uom_id` → ② `items.sales_uom` → ③ `items.base_uom` | **不得**按 `level_no` 或 `factor` 大小反推销售单位 |
| 有效换算率（F6/F7） | ① 商品级 `item_uom_conversions`（两端点都能折到 `base_uom`）→ ② 组内级 `uom_conversions`（两端点同 `uom_group` 且都能折到组基本单位） | 命中即用，禁止两级相乘；跨组（如 KG↔PC）只有商品级能连，未命中 ⇒ 拒单（不猜）。实现已在 `uom_quantity_service` 落地，本 spec 只固定顺序 |
| 可售性（F9/F10） | `items.status='active'` **且** 存在有效 listing；`blocked` 优先级高于 `listed` | 任一不满足 ⇒ 拒单；退货不受此限（I-14/I-17） |
| 效期（F11/F12） | ① `batches.expiry_date` → ② 无批次时 `produced_at + shelf_life_days` 兜底 | 二者都有且不等 ⇒ 记数据异常，以 `expiry_date` 为准 |
| 维度展示（F2） | ① `item_attribute_values` → ② `items.name` 兜底 | 兜底只影响展示，**不得**被解析、促销条件或外部接口当作维度值 |

#### 5.1.2 变更通道矩阵（一个字段一条通道）

> **判据：一个字段不得同时「版本化」又「审批」。** 双轨会产生两个历史真源（`revision` 里一份、`change_request` 里一份），对账与追溯无法收敛。

| 字段 | 通道 | 守卫 / 例外 |
|---|---|---|
| `items.code` / `item_type` / `base_uom` / `is_weighted` | **冻结**（`freeze_on_issue`） | 不版本化；例外一律走审批 + 审计，且不回写历史交易（I-04） |
| `items.barcode`（冗余列） | **禁止直写** | 只由 `item_barcodes` 同事务派生；任何直写视为缺陷（I-35） |
| `item_barcodes.barcode` / `barcode_type` / `uom_id` / `location_id` / `status` | **直改** | 不写商品版本（I-07）；停用主码需审计 |
| PLU（`barcode_type='plu'` 的新增 / 改名） | **直改 + 审批** | 审批点只在 PLU（影响外部秤模板下发），不在所有码 |
| `item_uom_conversions.factor` / `level_no` / `is_sales_uom` | **直改 + 守卫** | 有库存或未结单据引用 ⇒ 审批；历史靠行快照（§6.3） |
| `item_listings.*` | **直改** | 不触发商品版本；批量生成走服务层（I-18） |
| `items.style_code` | **直改 + 一致性校验** | 同款内 `item_group_id` / `base_uom` 必须一致（I-30） |
| `items.near_expiry_days` / `min_remaining_shelf_life_days` | **直改 + 守卫** | 已影响在途下架 / 折价动作 ⇒ 审批 |
| `items` 其余内容字段（`name` / `spec` / 描述等） | **直改 + 版本化**（`revision_policy` 已开） | 此路径**不再叠加审批**，否则双轨 |
| 生命周期 `items.status` | **直改 + 审批**（停用 / 冻结需审批） | 不版本化；状态是当前事实，不是内容版本 |

#### 5.1.3 补充不变量

- **I-33** 维度值的唯一真源是 `item_attribute_values`；`items.name` 只能做展示兜底，任何解析、匹配、促销条件、对外接口都**不得**以 `name` 推断维度值。物化变体必须写入维度值（与 I-23 同一交付）。
- **I-34** 有效换算率解析固定两级（已按 `uom_quantity_service` 现状校正）：① 商品级 `item_uom_conversions`（两端点都能折到该商品 `base_uom`）→ ② 组内级 `uom_conversions`（两端点同 `uom_group` 且都能折到组基本单位）。禁止两级相乘、禁止按 `factor` 大小推断单位；两级都未命中（尤其跨组）⇒ 拒单，不做模糊兜底。
- **I-35** 解析与唯一性判定只走 `item_barcodes`；`items.barcode` 是派生只读列——不得独立更新、不得作为唯一性判据、不得进入解析顺序（§5.1.1 第 1 行）。
- **I-36** 可售性 = `items.status='active'` **∩** 有效 listing；两个载体各管一层，禁止一方写入连带改另一方（listing 停售不改 `items.status`，全局停用不改 listing 状态）。
- **I-37** 库存记账恒按 `items.base_uom` 折算后的数量；交易行保留原销售单位并带 `uom_factor_snapshot`。禁止以 `sales_uom` / `level_no` 推断记账单位。
- **I-38** `batches.expiry_date` 在批次生成时计算一次即冻结；修改 `items.shelf_life_days` 不得回算已存在批次（与 I-28 同口径）。
- **I-39** 临期阈值只有一个载体（`items.near_expiry_days`）；零售 R3 折价 / 下架规则只读该值，禁止在规则或门店参数里复制第二份天数。
- **I-40** `style_code` 是标签而非实体：不建 style 主数据表、不把款式建成 `item_group` 子节点、不建立到款式的任何外键；同款聚合只允许「按等值分组查询」，禁止写入派生的款式父行。

---

## 6. 解析与开单契约

### 6.1 扫码解析（纯函数，无副作用）

```
resolve(code, location_id) -> {item, uom, quantity?, amount?, source}
1. 若 code 命中门店秤码规则（前缀 ∈ 配置集，长度匹配）
     → 剥离：prefix + 店内号/PLU + 重量或金额 + 校验位
     → 校验位失败 ⇒ REJECT；成功 ⇒ 查 item_barcodes(type ∈ {plu,internal}, location 匹配)
     → 返回 quantity（按 base_uom 精度）或 amount（按价格反算数量，取配置口径）
2. 若 code 为 4–5 位纯数字且存在 plu 码
     → 返回该 item + base_uom，quantity 由收银员录入
3. 否则查 item_barcodes（status='active'，location 为空或等于当前门店）
     → 命中返回 item + uom_id（空则 base_uom / sales_uom）
4. 未命中 ⇒ REJECT（提示「未建档」），不得回退模糊匹配
```

- 秤码规则（前缀集、长度、重量/金额位数分配、校验算法、金额或重量口径）属**门店/租户参数**，本 spec 不建表；交接给零售 R2 的门店参数与设备模板（研究结论 P9/P10）。
- 解析只读，不写商品、不写库存；结果进入交易行快照。

### 6.2 单位与精度

- 扫码命中带 `uom_id` ⇒ 用该单位；否则 `sales_uom`，再否则 `base_uom`。
- 数量按 `uom.decimal_places` 四舍五入；金额按 `numeric(18,4)` 计算，行金额 **half-up 到分**（抹零在支付层进 `rounding_amount`，不进商品主数据）。
- 库存记账恒按 `base_uom` 折算后的数量；交易行保留原销售单位与数量。

### 6.3 快照要求（对零售 spec 的交付项）

`retail_transaction_line` 已存 `barcode_used` / `uom_id` / `quantity` / `unit_price`，本 spec 追加要求：

| 字段 | 理由 |
|---|---|
| `uom_factor_snapshot` | 换算率可变（I-03/审批），历史必须可复算 |
| `structure_id` / `structure_revision` / `base_qty` | 组合商品 explode 过账必须可复算（I-25） |
| `is_weighted_snapshot`（可选） | 退货/换货判断原交易是否称重 |

### 6.4 开单校验顺序（POS 五道门）

1. 商品 `status='active'`；
2. 门店 listing 有效（I-14/I-15）；
3. 条码 `active` 且在有效范围（全局或本店）；
4. `is_weighted=true` ⇒ 数量 > 0（不接受空数量、不接受 0.000）；
5. 取价命中（零售 R3 / `pricing_determination`），未命中走缺省价或拒单（零售策略）。

---

## 7. 冻结、审批与变更

### 7.1 冻结字段集

| 字段 | 现状 | 建议 |
|---|---|---|
| `code` / `item_type` / `base_uom` | 仅**声明**冻结（`freeze_on_issue: true`，全仓无运行时消费，见 §11.3 V6） | 不变；**已由 T5 补服务层守卫**（`validate_item_immutable_fields` + 拦截器前置），声明本身仍不产生行为 |
| `is_weighted` | — | **建议纳入冻结集**（改动等于改变交易语义；已发生交易须先下线再建新商品） |
| `barcode`（主码） | 未冻结 | 不冻结；停用/换码需审计 |
| `item_uom_conversions.factor` | 未冻结 | 有库存或未结单据时变更需审批，并从生效时点起生效（历史靠快照） |
| `item_barcodes.plu` | — | 变更需审批（影响秤模板下发，设备域异步生效） |

### 7.2 复用既有机制

- 审批：`approval_policy` + `change_request`，不新增审批对象。
- 留痕：`audit_log`（条码增删、listing 变更、factor 变更、`is_weighted` 变更）。
- 版本：`revision_policy` 已对 `items` 开启（`content_update` 触发）；**条码与换算表不启用版本**（1:N 明细，版本化会膨胀）。
- 通道口径：每个字段只允许一条变更通道，**以 §5.1.2 为唯一真源**；禁止同一字段同时走「版本化 + 审批」（双历史真源）。

---

## 8. 迁移与兼容

| # | 动作 | 风险 | 处理 |
|---|---|---|---|
| M-1 | `items.barcode` → `item_barcodes` 回填（`is_primary=true`） | **重复码冲突**：单列唯一但可能跨组织/历史脏数据 | 先跑重复审计，冲突清单人工裁决；禁止自动改码 |
| M-2 | 码型判定：校验位合法 ⇒ `gtin`；否则 ⇒ `internal` | 误判影响解析优先级（不影响唯一性） | 回填写 `description='migrated'`，业务复核后可改型 |
| M-3 | `items.barcode` 明确为**派生只读列**（由 `item_barcodes` 同事务派生），不允许任何独立更新 | 若有直写入口即出现第二真源，双写漂移 | 写入只走 `item_barcodes` 服务；解析与唯一性判定也只走 `item_barcodes`（I-35）；V3 删列，删前把导入模板 / POS 接口 / 列表筛选改为读 `item_barcodes` |
| M-4 | 换算表回填：`level_no` = 按 `factor` 升序的秩；`is_sales_uom` = (`uom_id = items.sales_uom`) | factor 相等导致秩冲突 | 相等视为同一层，冲突清单人工确认 |
| M-5 | 存量称重商品识别 | **无法自动推断** | 仅给候选清单（`base_uom` 为重量/容积单位 且 无有效 GTIN），人工确认后置 `is_weighted=true` |
| M-6 | `item_listings` 回填 | 默认全部 listed 会放大可售范围 | 只对「当前有库存 或 近 **90 天**有销售」生成 `listed`，其余不建行（=不可售）；N=90 取 §11.2 默认值，业务可调 |
| M-7 | 新列全部可空/有默认值 | 加列锁表 | 按既有 `schema_sync` 迁移惯例，分批执行 |

**不做的兼容**：不为旧 `barcode` 维护第二套解析逻辑；解析只走 `item_barcodes`（冗余列仅展示/导出）。

---

## 9. 分期与验收

> 本节验收已按 §11.2 默认值写死（`is_weighted` 冻结、listing 回填 90 天、half-up、组合默认 `pre_packed_or_explode`）。业务若否决某项默认值，只改对应条目，不影响其他条目。

### M1 — 能开单（称重 / 多码 / 层级）

交付：`items` 3 列、`item_barcodes`、`item_uom_conversions` 2 列、扫码解析、快照 3 字段、M-1…M-5 迁移。

验收：

1. 散称商品无 GTIN、只有 PLU，可扫码开单并落 `quantity`（0.001 kg 级）。
2. 同一商品 3 条条码（GTIN ×2 + 箱码）扫任一码得到同一 `item_id`，库存只减一份。
3. 扫箱码按箱价成交，库存按 `factor` 折算为基本单位。
4. 换算行 `level_no` 与 `factor` 乱序录入被拒。
5. `is_weighted` 在 `active` 后被修改一律拒绝（须停用旧商品、建新商品），审批只作为例外放行通道。
6. `items.barcode` 派生列不可独立写：直改该列被拦截或回滚；条码解析与唯一性判定只走 `item_barcodes`（I-35）。

### M2 — 门店可售（listing）

交付：`item_listings`、POS 五道门校验、批量生成（类目 × 门店组）、M-6 回填。

验收：

1. 无 listing 的商品在门店扫码被拒；同商品在已 listing 门店可卖。
2. `blocked` 商品即使 `listed` 也拒单，且 `block_reason` 必填。
3. 停售商品库存仍可调拨与退货回架。
4. 父商品（model）建 listing 被拒；变体各自 listing 生效。
5. 回填只对「当前有库存 或 近 90 天有销售」生成 `listed`；其余门店扫该商品被拒（可售面不放大）。

### M3 — 类目模板 / 变体可读 / 款式聚合 / 临期阈值

交付：`item_group_attributes`、变体维度值写入 `item_attribute_values`（I-23 前置核查通过后）、`style_code`（I-29/I-30）、`near_expiry_days` / `min_remaining_shelf_life_days` 生效。

验收：

1. 新建某类目商品自动带出模板属性与默认值；必填属性缺失被拒。
2. 变体列表显示「红 / XL」，且与配置值一致（`item_attribute_values` 可读出，不只是 `name` 拼接）。
3. 临期商品（`expiry_date − today ≤ near_expiry_days`）可被 R3 折价规则命中。
4. 同款 3 个 SKU 填同一 `style_code`，列表可按款聚合、各自独立开单；同款内 `item_group_id` / `base_uom` 不一致被拒。

---

## 10. 不采纳

| # | 不采纳 | 理由 |
|---|---|---|
| 1 | 第二套商品/变体模型（SAP generic article 另起一套） | 现有 `model` + 物化 + 属性值已同构，再建会双写 |
| 2 | 包装层级独立库存（大包、小包各记一份账） | 银豹/思迅都统一折算到最小单位记账，双账必然对不平 |
| 3 | 换算 uom↔uom 直连 / 反向 factor | 经 base 中转即可，直连会成环、会让「1 箱=12 盒、1 盒=10 个」出现三处真源 |
| 4 | 拆零写进换算表 | 拆零是库存作业（组装/拆包单据），不是计量关系 |
| 5 | 秤码 / 秤模板 / 标签打印 | 设备域；主数据只给 PLU、码型、计价标识 |
| 6 | assortment 独立对象（渠道组 + 等级 + 排除） | `item_listings` 明细 + 服务层批量生成已够；无规则引擎需求 |
| 7 | 多组织法人级 release（D365） | 组织域能力；商品 `org_scope: global` |
| 8 | 多值属性重构（`item_attribute_values` 唯一键限制） | 既有缺口，本期不动；触发条件记入开放问题 |
| 9 | 皮重/毛重计价（连包装称重扣皮） | 秤侧已去皮，落库即净重；无业务用例 |
| 10 | 组合商品独立表 | `item_structures(usage='sales')` + bundle 策略已覆盖 |
| 11 | 独立 SKU 主数据表 / SPU 父行 | `items` 一行即 SKU，头部仅 D365 因法人级 release 才拆出可售副本；建 SKU 表会双写库存与价格。款式聚合用 `style_code` 软键（§4.9） |
| 12 | 款式建成 `item_group` 子节点或独立 style 实体 | 款式是标签不是实体；建成实体后同款字段会出现「款式行 + 商品行」两处真源，且类目树会被款式污染（I-40） |
| 13 | 在秤模板 / 门店配置 / POS 缓存维护第二份条码或 PLU 表 | 这些只能是下发副本；可写的第二份码表会让「扫到什么」与主数据分叉（F4/F5） |
| 14 | listing 上存价格或库存数量 | 价格属零售 R3、库存属库存域；listing 只回答「这家店卖不卖」，存数即复制真源 |

---

## 11. 开放问题

| # | 问题 | 影响 | 置信度 / 验证方式 |
|---|---|---|---|
| Q1 | ~~物化服务是否已把变体维度值写入 `item_attribute_values`~~ **已验证：未写入** | M3 交付量与 I-23 是否成立 | 高；`_build_item_row` 只写 `items`（继承模型字段 + provenance），维度值仅从 configuration 值表读出拼 `name`；目标表零写入 |
| Q2 | listing 回填口径（「有库存或有销售」的 N 与边界） | M2 迁移会改变门店可售范围 | 中高；已定默认 N=90（§11.2），业务可调 |
| Q3 | listing 是否需要**时间窗历史**（追溯「当时是否上架」） | 现设计 unique(item,location) 只存当前；审计在 `audit_log`，不能按日期查询 | 中；若财务/合规需追溯，改「有效期分段」模型 |
| Q4 | 条码唯一性范围：全局 vs 租户 vs 门店 | 已用「全局 + 门店」双层唯一覆盖 GS1；若未来同租户多连锁并存需再加维度 | 中高；取客户样例验证 |
| Q5 | 金额取整规则（四舍五入 vs 去尾）与税额计算顺序 | 称重商品分位差直接影响对账 | 高；已定默认 half-up（§11.2），财务可调 |
| Q6 | `shelf_life_days` 变更是否允许 | 现设计不改历史批次；若允许，新批次按新值，旧批次不变 | 高（设计已定）；业务确认是否需要「按类目覆盖」 |
| Q7 | ~~删除被引用的换算行是否 restrict~~ **已闭合（v0.17 / T17）** | 影响「改包装」流程能否走通 | 高；`item_uom_conversion.yaml` 已声明 `deletion_policy: restrict`（仅声明），运行时守卫落在 `UomConversionGuardService.validate_item_conversion_delete` + 拦截器 `crud_delete`；**口径**＝过账事务 `(item_id, uom_id)` / `items.sales_uom` 指向 / 未结单据行（`inventory_issue_line` draft+issued、`purchase_order_line` / `sales_order_line` open）三条，缺表 fail-open |
| Q8 | 活鲜「按只卖、按 kg 计价」是否需要独立计价单位 | 现设计只有 `sales_uom` 一个销售单位 | 中；出现真实用例再评估 `pricing_uom` |
| Q9 | 组合商品 explode 的组件行是否要独立交易行 | 影响小票打印与退货粒度 | 中；与零售 R4/R5 联合裁决 |
| Q10 | 是否需要 `style_code` 款式聚合键（M3） | 同款聚合展示、按款促销、报表；不做则只能按 `name` 模糊匹配 | 中高；零售 R3 若出现「同款/同系列」促销用例即为必需 |

### 11.1 研究结论 → 默认建议（可直接落为默认值）

> 上一版只列问题、没给结论，是把「研究」与「裁决」断开。头部事实已足够支撑下列默认值；标 ★ 的两条只是参数取值需业务点头，不是方向待定。

| # | 建议 | 头部依据 | 置信度 | 谁确认 |
|---|---|---|---|---|
| Q1 | 已核查：**确未写入**。M3 必须先补写 `item_attribute_values` 再上线变体列表；`name` 拼接只作兜底展示 | SAP 特征值 / D365 维度值必须可读，否则变体不可运营 | 高（代码已验证） | 研发实施 |
| Q2 ★ | **不全量 listed**：只对「当前有库存 或 近 90 天有销售」生成 `listed`，其余不建行；N 可调 | SAP listing 是**显式动作**、D365 assortment 是**显式映射**，都没有「默认全上架」 | 中高 | 业务确认 N |
| Q3 | 一期**不做**时间窗分段；若合规需「按日回溯可售性」，在**交易行加 listing 快照**，不改 listing 模型 | 头部可售性有效期在 assortment，历史回溯一般由交易快照/审计承担 | 中高 | 合规/财务 |
| Q4 | 维持「全局码全局唯一 + 店内码按门店唯一」，**不加租户维度**；同库多连锁时再把 `org_id` 并入唯一键 | GS1 店内码只在闭环内唯一，跨连锁不保证 | 中高 | 架构 |
| Q5 ★ | 行金额 **half-up 到分**；税额按行金额；抹零只进 `rounding_amount`（零售 §4.4.4 已有该字段） | 头部 POS 均把「行金额」与「支付抹零」分离，不在商品侧引入第二种取整 | 高 | 财务确认 half-up / half-even |
| Q6 | **允许**改 `shelf_life_days`，只对新批次生效，历史批次 `expiry_date` 冻结；不做类目级覆盖（用 `item_group_attributes` 默认值带出） | D365/SAP 批次效期落库即冻结，改主数据不回溯批次 | 高 | 无 |
| Q7 | 明确要求 **restrict**：`deletion_policy.mode: restrict`（T3 已补，仅声明）+ 服务层守卫（T17 已落：过账事务 / `sales_uom` 指向 / 未结单据行三条，缺表 fail-open） | 平台主数据禁物理删除的既有惯例；`DeletionPolicy` 无 `mode` 运行时消费，故守卫必须落拦截器 | 高（代码已验证并收口） | 已收口 |
| Q8 | 一期**不做** `pricing_uom`；用「销售单位 + 单价」或拆两个 SKU 表达，出现真实用例再评估 | SAP 价格单位属定价条件，不在商品主数据 | 中 | 业务触发 |
| Q9 | explode **不拆**组件交易行：行保留组合 SKU + 结构快照，库存流水按组件展开 | 小票/退货应按顾客购买单元；拆行会让退货必须还原组件 | 中高 | 零售 R5 联审 |

### 11.2 四项待裁决的默认值

| 事项 | 建议默认 | 依据 | 若否决的影响 |
|---|---|---|---|
| `is_weighted` 是否冻结 | **纳入冻结**；改称重属性 = 停用旧建新 | 称重与计件混在一份库存，退货核销与成本不可复算 | 每次变更走审批，历史靠行快照兜底 |
| listing 回填 N | **90 天**（季度口径，覆盖季节品） | 显式上架原则下，宁可少上不可错上 | N 越小可售面越窄，风险越低 |
| 金额取整 | **half-up**（.5 进位） | 与既有 `rounding_amount` 分工一致，不产生第二套取整 | half-even 改变分位分布，需同步对账口径 |
| 组合默认策略 | **`pre_packed_or_explode`** | 礼盒可预组装；纯 explode 让组合库存恒 0，纯 backorder 不适合生鲜 | 改 explode_only 则组合不能预包装 |

### 11.3 未验证缺口核验结果（v0.5，schema / 代码取证）

| # | 上轮缺口 | 取证 | 结论 | 对 spec 的修正 |
|---|---|---|---|---|
| V1 | `uom_conversion` 类级表是否存在、解析是否已按「商品级优先」 | `meta/schemas/uom_conversion.yaml`（表 `uom_conversions`，`uom_group_id + uom_id` 唯一，`factor` = 1 该单位折合多少**组基本单位**）；`meta/services/uom_quantity_service.py` L12-15 注释给出两层：①两端点都能折到**商品**基本单位 ②两端点同组且都能折到**组**基本单位 | **存在且已实现**；但不是「整行覆盖」，而是「商品级可行就用，否则同组用组标准」 | 已改 F7 / §5.1.1 / I-34；跨组（KG↔PC）只能靠商品级，未命中必须拒单（置信度：高） |
| V2 | `items.barcode` 外部引用面有多大 | `items.yaml`：L110-113 `alternative_keys.barcode`（**unique + lookup**）、L958-961 字段定义、L1268 `searchFields`、L1310 `form`、L1347 `detail`；`meta/api/wms_mobile_api.py` L333 / L524 用 `_scalar(ds,'items','barcode',item_id)` | **1 个唯一键 + 1 个字段 + 3 处 UI + 2 处后端读**；`alternative_keys.barcode` 本身就是第二个唯一性真源，必须随降级一并删除 | M1 删 `alternative_keys.barcode`、UI 改只读、WMS 改读子表；唯一性只由 `item_barcodes` 承担（I-35）（置信度：高） |
| V3 | 秤模板 / POS 缓存是否有第二份码表 | 全量 `meta/schemas/*.yaml` 对 `\bplu\b` **零命中**；`meta/**/*scale*` 只命中灰度发布测试 | **现状不存在**第二份码表，也没有 PLU 载体；§10-13 是防御性约束而非现存双真源 | M1 新建 `item_barcodes` 是该事实的**唯一**新增点，无迁移冲突（置信度：高） |
| V4 | `item_attribute_values` 唯一键是否限制多值属性 | `meta/schemas/item_attribute_values.yaml` L283-294 唯一键 = (`item_id`,`attr_code`)；多值需额外 `value_index` | 缺口成立（与 §10-8 一致）；变体维度值按单值使用不受影响 | 保持「多值属性不采纳」；I-23 写入前必须校验命中即更新、不新增（置信度：高） |
| V5 | 平台是否支持部分唯一索引（`... where location_id is null`） | `item_attribute_values.yaml` L278-282：`type: partial` + `condition:` → `CREATE UNIQUE INDEX ... WHERE`，并注明 `_deduplicate_indexes` 按**字段组合**去重 | 支持；但同字段组合的部分唯一索引与普通索引只能声明一条 | §4.2 的 `uq_item_barcode_primary`(item_id) 与 `idx_item_barcode_item`(item_id) 必须合并声明（置信度：高） |
| V6 | `freeze_on_issue` 是否由平台运行时强制 | 全仓只有 `items.yaml` L143 / L209 / L536 三处**声明**，`*.py / *.vue / *.ts / *.js` 零消费 | **无运行时强制**；现有「已冻结」只是声明 | §7.1 改为「声明级」；M1 补守卫 `validate_item_immutable_fields`（**已由 T5 落地**，置信度：高） |
| V7 | 条件必填 / 字段只读是否有平台原生能力 | 条件必填：`meta/core/constraint_engine.py` L89 / L212（字段 `constraints: [{type: conditional_required, condition: ...}]`）+ `meta/api/bo/meta_v2.py` L368-398 下发前端。只读：`meta/services/field_policy_engine.py` + `meta/core/interceptors/field_policy_interceptor.py`（服务端拦截），前端 `src/composables/useFieldPolicy.js` L47-49 注明「唯一判定源是后端」 | **都支持，且不只靠前端**：条件必填走 constraints，只读走 FieldPolicyEngine + 拦截器 | C7 由「未验证」改为「可用」；`block_reason` 用 `conditional_required` 声明，`items.barcode` 用 `semantics.immutable`（置信度：高） |
| V8 | 变体物化服务落点 | `meta/services/variant_item_materialize_service.py` 存在；测试 `meta/tests/service/variant/test_variant_item_materialize_service.py` | 落点明确，T13 可直接定位 | T13 落点写实（置信度：高） |
| V9 | `item_barcode_service.py` 命名是否冲突 | `meta/services/item_*.py` 现有 7 个均为 `item_structure_*` | 无冲突，可用 | T4 命名保留（置信度：高） |

---

## 12. 实现任务分解（元数据驱动）

### 12.1 平台约束（取证结论，实施前必须遵守）

| # | 约束 | 取证 | 对实施的影响 |
|---|---|---|---|
| C1 | 表结构唯一真源 = `meta/schemas/*.yaml`；禁手写 DDL、禁从 DB 反推 migrations | 平台惯例 | 所有任务第一步都是改 YAML 再生成 |
| C2 | 部分唯一索引 `type: partial` + `condition` 可用；索引按字段组合去重 | `item_attribute_values.yaml` L278-282 | 见 V5，同字段只声明一条 |
| C3 | 子表挂载用 `child_sections` + `parent_field`；`detail.tabs` 的 `nested:` 是死声明 | `items.yaml` L1360-1364 | 商品详情的条码 / listing 子表按此接线，不要写 `nested` |
| C4 | 新 BO 必须有 `ui_view_config`（list/form/detail）+ `menu`；`import_export` 字段清单决定导入模板 | `items.yaml` L1240-1359；`meta/scripts/init_menu_permissions.py` | 新表不是「建表即完成」，还要三态 UI + 菜单 + 权限 |
| C5 | `freeze_on_issue` 只有声明，无运行时消费 | V6 | 冻结 = 写守卫，不是写字段属性 |
| C6 | `change_request` 用通用 `target_object_type` + `target_object_id` + `target_revision_no` | `change_request.yaml` L5 / L39 | 审批可复用，不新建审批对象（§7.2 成立） |
| C7 | 条件必填 / 字段只读：**支持**，但不是 `required_when` 字段属性 | 条件必填 `constraint_engine.py` L89 / L212（`constraints[type=conditional_required]`）；只读 `meta/services/field_policy_engine.py` + `meta/core/interceptors/field_policy_interceptor.py`；前端 `useFieldPolicy.js` L47-49 声明后端为唯一判定源 | `block_reason` 用字段 `constraints: [{type: conditional_required, condition: "status == 'blocked'"}]`；`items.barcode` 只读用 `semantics.immutable`，服务端拦截生效 |
| C8 | 原 22 处 lint 存量违规**已清零（v0.18）**：LINT-1 11 处补 `semantics.readonly_always`；LINT-2 6 处补 `value_help.source`（枚举种子见 v559）；LINT-6 5 处按「存量字段进 baseline」口径豁免 | 2026-12-13 复验：`sync_schema --check --against snapshot --tracked-only` exit 0；`schema_lint --fail-on-stale` exit 0（无死豁免）；v559 迁移测试 3 passed；运费 13 / 计件 70 / MES 34 passed | 新增 schema 后仍须确认违规清单里没有本域对象；新布尔字段继续以 `is_` 开头 |
| C9 | 新对象未显式写 `tenancy` 时按 `semantics.category` 推断：`business*` → `tenant`，其余 → `platform`（**不注入 `tenant_id`**，唯一索引也不前置租户列） | `meta/core/schema_generator.py` `resolve_tenancy` L56-72；2026-12-13 实测：`item_barcodes.yaml` 未声明时生成的表无 `tenant_id`，三索引也无租户前缀 | 业务子表一律显式 `tenancy: tenant`（本次已加）；生成后用 DDL 断言 `tenant_id` 存在 |

### 12.2 任务清单（按里程碑归属）

| # | 阶段 | 任务 | 落点 | 完成判据（可验证） |
|---|---|---|---|---|
| T1 | M1 | `items` 补 4 字段（`is_weighted` / `near_expiry_days` / `min_remaining_shelf_life_days` / `style_code`）+ 列表 / 表单 / 详情三态声明 | `meta/schemas/items.yaml` | `PRAGMA table_info(items)` 含 4 列；生成脚本零报错。**已完成（2026-12-13）**：快照 DDL 内存建库 3003 条语句 0 失败，`items` 54 列含 4 新列 + `idx_item_style_code`；`--check --against snapshot` 漂移 `0/0/0/0`、lint 无 `items.*` 违规；`test_schema_single_source.py` 26 passed、`test_ui_view_config_schema.py` 5 passed |
| T2 | M1 | 新建 `item_barcodes` + 2 条部分唯一索引 + 1 条主码唯一 + 三态 UI + 挂载 | `meta/schemas/item_barcodes.yaml`（+ `items.yaml` `child_sections`） | `sqlite_master` 能看到 `WHERE location_id IS NULL`；菜单对 `item:view` 可见。**已完成（2026-12-13）**：生成 DDL 三条部分唯一均为 `(tenant_id, …) WHERE …`，内存库实测「全局码重复拦 / 他租户放行 / 同店重复拦 / 他店放行 / 第二主码拦」全部符合；`child_sections` 已挂 `item_barcode` tab；`--check` 漂移 `0/0/0/0`、lint 无 `item_barcode.*` 违规；两测试 26 + 5 passed |
| T3 | M1 | `item_uom_conversion` 补 `level_no` / `is_sales_uom` + `deletion_policy: restrict` + `unique(item_id, level_no)` | 同 yaml | 删被引用换算行被拒；`level_no` 重复被拒。**已完成（2026-12-13）**：生成 DDL `item_uom_conversions` 9 列含 `level_no INTEGER NOT NULL DEFAULT 1` / `is_sales_uom INTEGER NOT NULL DEFAULT 0`，新增 `idx_item_uom_conv_level_unique ON (tenant_id, item_id, level_no)`；内存库实测「同商品同层级重复被 UNIQUE 拦 / 跨商品同层级放行 / 同商品不同层级不同单位放行」符合；`--check` 漂移 `0/0/0/0`、lint 22 处存量无本域；两测试 26 + 5 passed。**v0.17 闭合**：`deletion_policy.mode` 在平台仅声明（`DeletionPolicy` 无 `mode` 字段），「删被库存/未结单据引用的换算行」由 T17 服务层守卫 + 拦截器 `crud_delete` 落地 |
| T4 | M1 | `ItemBarcodeService`：增删停用 + 审计 + 派生列同事务同步 + `resolve_by_barcode(code, location_id)` 固定顺序 | `meta/services/item_barcode_service.py`（新建） | 单测：店内码优先、冲突拒扫、派生列与子表一致、`items.barcode` 直写被剥离。**已完成（2026-12-13）**：`create/update/deactivate/delete` 均在同一事务内同步 `items.barcode` 并写审计；`resolve_by_barcode` 顺序 = 4–5 位 PLU（店内→全局）→ 店内码 → 全局码，`quantity/amount` 留空；冲突（同码指向不同商品）抛 `BARCODE_CONFLICT`。单测 14 passed。**保留**：条码的 GTIN 校验位 / PLU 格式 / 门店地点 / 换算单位 / 重复码 / 第二主码 均服务层校验；`items.barcode` 的**BO 级直写剥离**（含 WMS 扫码入口改造）仍属 T7 |
| T5 | M1 | 冻结守卫 `validate_item_immutable_fields`（`code` / `item_type` / `base_uom` / `is_weighted`；`active` 且已有 posted 交易 ⇒ 拒） | 扩 `meta/services/uom_conversion_guard_service.py` 或新建 `item_guard_service.py` | 单测：改 `base_uom` 被拒并提示审批通道。**已完成（2026-12-13）**：选择扩 `uom_conversion_guard_service.py`（避免新建服务再走一遍归层/归域）；守卫口径为「已签发（非 `draft`，与 `_UNISSUED_STATUS` 一致）且 `inventory_transactions` 有条目或 `inventory_balances.qty_on_hand != 0`」⇒ 抛 `item_immutable_after_posting`，消息含 `change_request` 审批指引；值未变 / 非冻结字段 / `draft` / 取不到行 均放行（fail-open）；`uom_conversion_guard_interceptor` 在 `item.crud_update` 中前置调用。同文件 58 passed（新增 7 项：4 个冻结字段各拒、非零库存无事务也拒、draft 放行、无交易放行、值未变与 `is_weighted='false'` 视为未变、非冻结字段忽略、缺行 fail-open、拦截器转 `ValidationFailedError`）。**未闭合**：`frozen` / `inactive` 物料同样受拦（属「已签发」口径，若将来需要「停用后可改编码」须另立例外） |
| T6 | M1 | 换算守卫扩 `validate_item_levels`（`level_no` 唯一 + `factor` 严格递增）；复用既有 `validate_item_sales_uom` | 同上 | 单测：`level_no` 重复 / `factor` 倒序拒存；I-10 由既有方法覆盖。**已完成（2026-12-13）**：扩 `uom_conversion_guard_service.py` 新增 `validate_item_levels(item_id, level_no, factor, exclude_id=None)`——同商品 `level_no` 重复抛 `level_no_duplicate`；只与上下相邻层级比较，`factor` 未严格递增抛 `factor_not_increasing`（存量其他层级之间已乱序不阻断无关写入）；更新时按 `exclude_id` 排除自身；参数缺失 / 非法 / 查询失败 fail-open；新增 `_fetch_item_conversions` 带 `tenant_id` 谓词（未抬高 raw SQL 存量）；`uom_conversion_guard_interceptor` 在 `item_uom_conversion` 创建/更新调用。单测新增 13 项（重复层级、上下界倒序、严格递增放行、更新排除自身、存量乱序放行、4 组缺参、查询失败、拦截器重复层级、拦截器更新排除自身），同文件 71 passed；`test_tenant_paths_all.py` 13 passed / 4 skipped。**v0.16 闭合 I-10 严格化**：`validate_item_master_fields` 要求非基本单位的 `sales_uom` 必须指向 `is_sales_uom=true` 的换算行（`sales_uom_flag_required`；行 / 列取不到 fail-open，可换算性仍由 `validate_item_sales_uom` 判定） |
| T7 | M1 | `items.barcode` 降级：删 `alternative_keys.barcode`（unique）、`semantics.immutable: true`、三态改只读、服务层剥离入参、WMS 两处改读子表 | `items.yaml` + `meta/api/wms_mobile_api.py` L333 / L524 | `sqlite_master` 中 `items` 无 barcode 唯一索引；update 上下文 `editable=false`；WMS 扫码仍通。**注**：字段策略拦截器对「服务内部派生写」的作用需实测，若被拦则派生写走内部上下文；`ui.editable: false` 会触发 LINT-1，须同时声明 `semantics.readonly_always: true`（或 `import_visible: false` + `ui.readonly: true`）。**已完成（2026-12-13）**：`items.yaml` L1004-1019 `barcode` 改 `semantics: {meaning, searchable, derived: true, readonly_always: true}` + `ui.editable: false`，`alternative_keys` 仅保留 `code`；生成 SQL 已无 `uidx_items_barcode`（grep 零命中）；`test_field_policy_single_source.py` 5 passed（`readonly_always` 在 create/update 两态均 `editable=false`，含 `items.barcode`）；`wms_mobile_api.py` 新增 `_primary_barcode`（`item_barcodes` 启用态 `ORDER BY is_primary DESC, id ASC LIMIT 1`）替换 L351 / L542 两处 `_scalar(ds,'items','barcode',…)`。**保留**：`searchFields` 仍含 `barcode`（派生列仍在表上，按列检索可接受）；「派生写不被剥离」依赖 `ItemBarcodeService` 走 `ds.update` 内部路径（不经 `action_executor`）。**v0.17 补 BO 直写实证**：从真实 `meta/schemas/items.yaml` 加载字段进全局 `MetaRegistry`，断言 ① `barcode.semantics.readonly_always is True`；② `ActionExecutor._prepare_data(..., for_update=True)` 丢弃 `barcode` 且保留 `name`；③ `for_create=True` 同样丢弃 `barcode`（`TestBarcodeDerivedDirectWrite` 3 项），证明 `/api/v1/bo/item` 传 `barcode` 不落库 |
| T8 | M1 | 迁移 M-0…M-4：`enum_types` 种子（`item_barcode_type` / `item_barcode_status`）、建表、`barcode` 回填（冲突清单人工裁决）、`style_code` 留空 | `meta/migrations/`（按现有编号续） | 种子后枚举下拉可用；回填后 `count(items.barcode)` = `count(item_barcodes where is_primary)`；冲突清单为空或已裁决。**已完成（2026-12-13）**：新增 v549（`item_barcode_type` 4 值 / `item_barcode_status` 2 值幂等播种）、v550（`item_barcodes` 建表 DDL 与生成 SQL 逐字一致 + 8 条索引，`DROP INDEX IF EXISTS uidx_items_barcode`）、v551（`items` 加 `is_weighted` / `near_expiry_days` / `min_remaining_shelf_life_days` / `style_code`，`item_uom_conversions` 加 `level_no` / `is_sales_uom`，建 `idx_item_style_code`，逐列 PRAGMA 判存在）、v552（按非空 `items.barcode` 回填 `is_primary=1`，GTIN 校验位判型 gtin/internal；已有主码或码被子表占用 ⇒ `[CONFLICT]` 跳过不自动改码）、v553（同商品 `factor` 升序去重秩写 `level_no`，`is_sales_uom = (uom_id == items.sales_uom)`，同 factor 同层 `[WARN]` 并跳过建 `idx_item_uom_conv_level_unique`）。`meta/tests/service/item/test_item_master_data_migrations.py` 7 passed（枚举幂等 6 值、建表/索引/旧索引删除、6 列新增、GTIN 判型、回填冲突 `[CONFLICT]`、层级回填 + 唯一索引、同层 `[WARN]` 不中断）。**保留**：`[CONFLICT]` 清单需人工裁决后重跑 v552（不自动改码）；`style_code` 按设计留空 |
| T9 | M1 | 测试扩展：换算守卫既有用例 + 条码解析 / 冻结 / 派生一致性新用例 | `meta/tests/service/` | `python d:\filework\test.py --single <file>` 全绿。**已完成（2026-12-13）**：`test_item_barcode_service.py` 由 14 扩到 23 passed（新增 9 项：改码 / 改主码标志 / 停用后派生列重算、停用码不可解析、店内 PLU 仅本店可见、全局 PLU 跨店可见、解析优先条码单位、解析回退 `sales_uom`、派生列与全局解析一致）；冻结由 T5 的 7 项覆盖（`test_uom_conversion_guard.py` 71 passed），并含「非冻结字段（如条码）不拦」。条码服务补 `apply_tenant_scope` 消除新增 raw SQL 违规；租户路径测试 13 passed / 4 skipped |
| T10 | M2 | 新建 `item_listings` + 三态 UI + 菜单 + `ItemListingService`（批量生成、窗口判定、`blocked` 优先）；`block_reason` 用 `constraints[type=conditional_required]` 声明 | `meta/schemas/item_listings.yaml` + 服务 | 单测：`items.status='inactive'` 时即使 listed 也拒单（I-36 交集）；`blocked` 缺 `block_reason` 被拒。**已完成（2026-12-13）**：新建 `item_listings.yaml`（`status` listed/delisted/blocked、`source` manual/rule，均带 `value_help.source type=enum`；`block_reason` 走 `conditional_required`（`status == 'blocked'`）；`location_id` 值帮助按 `warehouse_role = 'store'` 过滤；`uq_item_listing_scope` 唯一）；`ItemListingService`（`create/update/deactivate/block/is_sellable/list_for_item/batch_generate`，业务键不可改、审计同事务、raw SQL 全走 `apply_tenant_scope`）；`is_sellable` = listing 状态 ∩ 商品 `status='active'`（I-36），blocked 优先于 delisted / 窗口外；批量生成只展开 active 非 model 商品、跳过既有 scope。迁移 v554（建表 DDL 与生成 SQL 逐列一致 + 7 索引）、v555（`item_listing_status` 3 值 / `item_listing_source` 2 值幂等播种）；菜单 `item_listing-list` → `/item-listings`。`test_item_listing_service.py` 17 passed、迁移测试同文件累计 11 passed。**修正**：`item_listings.yaml` 的 `indexes:` 曾误缩进进 `fields:` 使整份文件被 `gen_tenant_tables` / 生成器跳过，修正后重新生成 DDL / 索引 / `SCHEMA_TENANT_TABLES`，v554 DDL 同步移除多余 `updated_at` 并与生成 SQL 对齐。**v0.16 补 I-06**：`_has_active_barcode` / `_require_active_barcode`——`create` / `update` 的生效状态为 `listed` 时要求商品至少 1 条 `status='active'` 条码（`LISTING_BARCODE_REQUIRED`），`batch_generate` 跳过无 active 条码商品并计入 `skipped`；缺表 / 查询异常 fail-open；新增 4 项测试（同文件 21 passed） |
| T11 | M2 | 回填 N=90（有库存或近 90 天有销售 ⇒ `listed`） | 迁移脚本（SQL 落迁移，禁手写诊断脚本） | 回填前后门店可售范围差异清单归档。**已完成（2026-12-13）**：新增 `v557__item_listing_backfill.py`——库存来源 `inventory_balances.qty_on_hand > 0`，销售来源 `inventory_transactions.direction='out' AND sales_order_line_id > 0 AND date(transaction_date) >= date(as_of, '-90 days')`（本仓无 POS 流水表，取销售订单驱动出库为口径），两者都限 `warehouse_role='store'` + `items.status='active'` + `structure_role <> 'model'`，写 `status='listed'/source='rule'/created_by='migration:v557'`；`INSERT OR IGNORE` 靠 `uq_item_listing_scope` 幂等；`rollback` 只删本迁移行。测试 `test_item_listing_backfill_n90`：库存 1 行 / 销售 1 行 / 重跑 0 行，模型、停用、非门店、超 90 天、非销售驱动出库全部排除（同文件 11 passed）；`verify` 输出总行数 / rule 行数并校验 rule 行 100% 落在门店（违规即 FAIL） |
| T12 | M2 | POS / WMS / 导入三个解析入口统一走 `resolve_by_barcode` | `meta/api/` | 三入口同一码返回同一商品与单位。**已完成（2026-12-13）**：新增 `meta/api/item_barcode_api.py` —— `GET /api/v1/items/resolve-barcode?code=&location_id=`，只做参数 / 错误契约转换，解析顺序、店内码覆盖、PLU 优先、单位回退全部复用 `ItemBarcodeService.resolve_by_barcode`，注册进 `meta/core/app_builder.py` 与 `meta/server.py`（POS 入口统一走该 API）；WMS 扫码 `_validate_item` 改为「商品编码命中 → 条码解析命中」，不再读派生列 `items.barcode`；导入 `_resolve_bo_lookup` 在 items 引用查不到 code/name 时调用同一解析入口（经 `meta.core.hook_registry` 的 `item.barcode_service` 端口延迟解析，组合根 `meta/api/wiring.py` 登记，L0 导入框架不直连 L2 商品服务；缺表 / 脏码降级不阻断导入）。测试：API 4 passed（命中 / 缺参 400 / 未建档 404 / 冲突 409）、导入 3 passed、WMS 确认 55 passed（既有按条码扫的盘点用例继续通过）、WMS 移动端 55 passed |
| T13 | M3 | 变体物化服务补写 `item_attribute_values`（Q1 缺口）；`(item_id, attr_code)` 命中即更新 | `meta/services/variant_item_materialize_service.py`（测试 `meta/tests/service/variant/`） | 变体列表可读出「红 / XL」；重复物化不产生重复行。**已完成（2026-12-13）**：`_create_variant` 在 `ds.insert` 得 `item_id` 后同事务调用 `_sync_attribute_values`（按 `configuration_values` 的 `attribute_code, seq` 读值，按 `(item_id, attr_code, org_id IS NULL)` upsert，L0 行 `org_id` 为空）；`_attribute_id` 经 `attribute_definitions.code` 桥接字典 id，缺表 / 缺定义 / 值转换失败均降级不阻断物化。测试 21 passed（新增：物化写入属性值、复用变体不产生重复行、无字典定义降级） |
| T14 | M3 | 新建 `item_group_attributes` + 模板校验（默认值 / 必填，不继承读值） | `meta/schemas/item_group_attributes.yaml` | 父类目模板对子类目生效且不复制行（I-20）。**已完成（2026-12-13）**：新建 `item_group_attributes.yaml`（`nested` 子表挂 `item_group`、`skip_auto_menu`、`uq_item_group_attribute(tenant_id, item_group_id, attribute_code)`）；布尔字段按 LINT-6 改名 `required_flag → is_required`；新建 `ItemGroupAttributeService`——`upsert` 校验属性存在且 `status='active'`、默认值按 `data_type` 解析并校验 `value_domain`（range / enum list）、`resolve_template` 沿 `parent_id` 根→叶合并且子类目同 code 覆盖父项（不复制行，I-20）、`validate_values` 必填缺失抛 `ATTRIBUTE_REQUIRED`、`apply_defaults` 不覆盖已有值、父链成环 / 超深守卫；迁移 v556（DDL 与生成 SQL 逐字一致 + 5 索引）；`test_item_group_attribute_service.py` 14 passed、迁移测试 +1。**偏差**：`attribute_code → attribute_definitions.code` 为逻辑引用，若声明 relation 会生成 `FOREIGN KEY (attribute_code) REFERENCES attribute_definitions(id)`（编码列对主键列的类型错配），故只保留 `value_help` + 服务层校验（同 `item_structure_attribute` 先例） |
| T15 | M3 | 款式聚合只读查询（按 `style_code` 等值分组） | 列表 / 查询接口 | 同款聚合不产生父行、不建外键（I-40）。**已完成（2026-12-13）**：新建 `meta/services/item_style_service.py` —— `ItemStyleService.list_variants(style_code)` 只读投影 `items`（不含派生列 `barcode`），按 `style_code` 等值过滤 + `code, id` 稳定排序，返回 `{style_code, variants, variant_count}`；空款式编码抛 `STYLE_CODE_REQUIRED`，未命中返回空列表；SQL 走 `apply_tenant_scope`。`test_item_style_service.py` 5 passed：仅同款入组、空码拒绝、未命中空结果、查询前后 `items` 行数不变且无 style 表 / `style_code` 外键、空标签商品不入组。**v0.16 补查询接口**：新增 `meta/api/item_style_api.py` —— `GET /api/v1/items/style-variants?style_code=`，注册进 `meta/core/app_builder.py` 与 `meta/server.py`（与条码解析 API 并列），只做参数 / 错误契约转换；`test_item_style_api.py` 2 passed（正常分组返回、空码 400 `STYLE_CODE_REQUIRED`） |
| T16 | M1 | 商品主数据不变量守卫：I-01（称重 ⇒ 小数单位 / 禁序列号 / `structure_role='none'`）、I-02（临期与最小剩余保质期前提及大小关系）、I-30（同款式 `item_group_id` / `base_uom` 一致）、I-10（`sales_uom` 必须指向 `is_sales_uom=true` 换算行） | 扩 `meta/services/uom_conversion_guard_service.py` + `uom_conversion_guard_interceptor.py` | 单测：违反各不变量被拒并带 `field_name` / `rule`；查询失败 fail-open。**已完成（2026-12-13）**：新增 `validate_item_master_fields(item_id, changes, old_data)`——按字段分组只对本次涉及的字段做查询（`_fetch_uom_decimal_places` / `_fetch_style_peers`（带 `tenant_id` + `id <> 自身`）/ `_fetch_conversion_sales_flag`），规则 `weighted_uom_precision` / `weighted_serial_tracking` / `weighted_structure_role` / `near_expiry_requires_shelf_life` / `near_expiry_exceeds_shelf_life` / `min_remaining_requires_shelf_life` / `min_remaining_exceeds_shelf_life` / `style_group_mismatch` / `style_base_uom_mismatch` / `sales_uom_flag_required`；`_fetch_item` 扩 8 列（`item_group_id` / 效期四字段 / `serial_tracked` / `structure_role` / `style_code`）；拦截器 `item.crud_create` 与 `item.crud_update` 接线；fail-open 口径同既有守卫。`test_item_master_guard.py` 26 passed（含拦截器 create / update 转 `ValidationFailedError`、查询故障放行）；既有 `test_uom_conversion_guard.py` 71 passed、`test_item_sales_uom.py` 回归全绿；分层守卫无新增边（源码仅改已归层服务，未新增跨层 import） |
| T17 | M1 | 换算行删除守卫（I-13 / Q7 口径落地）：`deletion_policy.mode` 无运行时消费 ⇒ 拦截器 `crud_delete` 前置校验 | 扩 `meta/services/uom_conversion_guard_service.py` + `uom_conversion_guard_interceptor.py` | 单测：被过账事务 / 销售单位 / 未结单据引用时拒删并带 `field_name` / `rule`；缺表 / 查询失败 fail-open。**已完成（2026-12-13）**：新增 `validate_item_conversion_delete(row)`——① `_count_uom_transactions(item_id, uom_id)`（`inventory_transactions`，带 `tenant_id`）抛 `conversion_in_use_by_stock`；② `_fetch_item(item_id).sales_uom` 指向该 `uom_id` 抛 `conversion_is_sales_uom`（提示先改 `items.sales_uom`，护住 I-10）；③ `_count_open_document_refs(item_id, uom_id)` 遍历 `_OPEN_DOC_UOM_REFS`（`inventory_issue_line` `line_status IN ('draft','issued')` / `purchase_order_line` / `sales_order_line` `status='open'`）抛 `conversion_in_use_by_open_doc`，缺表 / 查询失败按 0 计。**口径取舍**：不把「非零库存」单列为条件——`inventory_balance` 无 `uom_id`，按单位不可表达，由①（过账事务）与③（未结行）覆盖；不做全仓单据表遍历（仅三张行级带 `item_id + uom_id` 的主入口单据）。拦截器 `should_execute` 对 `item_uom_conversion` 放开 `crud_delete`、其余对象删除仍零开销短路；`before_action` 直取 `context.old_data` 判引用。测试：`test_item_master_guard.py` 新增 12 项（3 条拒绝口径、采购 + 销售双表计数、无引用放行、缺行 / 缺字段 / 查询故障 fail-open、`should_execute` 仅换算对象放开删除、删除转 `ValidationFailedError`、无引用删除放行），同文件 38 passed；`test_uom_conversion_guard.py` 71 passed、`test_item_sales_uom.py` 11 passed 回归全绿 |

---

## CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-13 | 初稿：从零售 spec §4.3 独立；盘点 8 张 item* + `uom` + `batches`；裁决 5 处变更（`items` 3 列、换算 2 列、`item_barcodes`、`item_listings`、`item_group_attributes`）；I-01…I-28 不变量；扫码解析与五道门；M1–M3 分期与验收；10 条不采纳；9 条开放问题 |
| v0.2 | 2026-12-13 | 补 §11.1 / §11.2：把 9 条开放问题逐条给「研究建议 + 头部依据 + 置信度 + 确认方」，四项待裁决给出默认值（`is_weighted` 冻结、listing 回填 90 天、half-up 取整、组合默认 `pre_packed_or_explode`） |
| v0.3 | 2026-12-13 | ① 新增 §4.9 SKU / 款式层判定：不建 SKU 表、不建 SPU 父行，`items` 即 SKU，补 `style_code` 软聚合键（I-29…I-32）；② §9 验收按 §11.2 默认值写死（M1 加 is_weighted 冻结、M2 加 90 天回填、M3 加款式聚合）；③ Q1 由代码验证闭合（物化服务未写 `item_attribute_values`）；④ §6.2 明确 half-up；⑤ 研究文档补 §11 SKU/SPU 分层与 §10 G6 验证结论；⑥ Q7 由 schema 核查闭合（`item_uom_conversion` 未声明 deletion_policy，M1 补 restrict） |
| v0.4 | 2026-12-13 | ① 新增 §5.1 单一事实矩阵（F1–F13 → 唯一可写真源，11 项单点 / 2 项派生快照）；② 新增 §5.1.1 冲突裁决顺序（扫码、销售单位、换算率、可售性、效期、维度展示）；③ 新增 §5.1.2 变更通道矩阵，禁止「版本化 + 审批」双轨；④ 补 I-33…I-40 并进 §5 汇总表；⑤ `items.barcode` 正式降级为派生只读列（M-3 改写、M1 验收第 6 条）；⑥ §10 补 3 条不采纳（款式实体化、第二份码表、listing 存价格/库存） |
| v0.5 | 2026-12-13 | ① §11.3 六项缺口核验：`uom_conversions` 类级表存在且解析为两层（V1）、`items.barcode` 引用面 4 声明 + 2 后端读（V2）、PLU / 秤模板零命中（V3）、`item_attribute_values` 单值唯一键（V4）、部分唯一索引支持与去重规则（V5）、`freeze_on_issue` 无运行时消费（V6）；② 据此校正 F7 / §5.1.1 / I-34 换算表述与 §7.1 冻结语义；③ 新增 §12 平台约束 C1–C7 + 实现任务 T1–T15（含完成判据）；④ §0 加第 9 条 |
| v0.6 | 2026-12-13 | ① §11.3 补 V7–V9：条件必填走 `constraints[conditional_required]`（ConstraintEngine）、字段只读走 FieldPolicyEngine + 服务端拦截器（非仅前端）、物化服务落点为 `variant_item_materialize_service.py`、`item_barcode_service.py` 无命名冲突；② C7 由「未验证」改「可用」；③ V2 修正为「1 唯一键 + 1 字段 + 3 UI + 2 后端读」；④ T7 增 `semantics.immutable` 与内部派生写实测点；⑤ T10 增 `block_reason` 条件必填判据；⑥ T13 落点写实 |
| v0.7 | 2026-12-13 | ① T1 落地并取证：`items.yaml` 4 字段 + 列表 / 表单 / 详情三态声明写入，生成 DDL 内存建库 3003 条语句 0 失败（`items` 54 列 + `idx_item_style_code`），漂移 `0/0/0/0`，两个 schema 测试 26+5 passed；② 新增 C8：`sync_schema --check` 的 lint 阶段有 22 处存量违规（7 张非商品表），exit 1 与本次改动无关，判漂移须看统计行或用 `--no-lint`；③ T7 补 LINT-1 触发口径（`ui.editable: false` ⇒ 需 `semantics.readonly_always` 或 `import_visible=false` + `ui.readonly=true`）；④ 修正头部状态行版本号（原滞留 v0.4） |
| v0.8 | 2026-12-13 | ① T2 落地并取证：新建 `item_barcodes.yaml`（8 字段 + 三态 UI + 审计）并在 `items.yaml` 挂 `child_sections`；② 生成 DDL 三条部分唯一均为 `(tenant_id, …) WHERE …`，内存库实测 6 组插入（全局码重复拦 / 他租户放行 / 同店重复拦 / 他店放行 / 第二主码拦 / 他商品主码放行）全部符合；③ 新增 C9：未声明 `tenancy` 时按 `semantics.category` 推断为 `platform`（无 `tenant_id`），业务子表须显式 `tenancy: tenant`；④ LINT-2 触发面确认（有 `enum_values` 即要求 `value_help.source` type=enum），`item_barcode_type` / `item_barcode_status` 种子挪入 T8 的 M-0；⑤ `idx_item_barcode_item` 因 `_deduplicate_indexes` 被主码唯一索引取代（沿用 `item_attribute_values` 先例） |
| v0.9 | 2026-12-13 | ① T3 落地并取证：`item_uom_conversion.yaml` 补 `level_no`（integer，`gte:1`，默认 1）、`is_sales_uom`（boolean，默认 false）、`deletion_policy: {mode: restrict, restrict_on: [], cascade_delete: []}`、`unique(item_id, level_no)`，三态 UI（列表列 / 表单 / 详情）同步；② 生成 DDL `item_uom_conversions` 9 列，索引 `idx_item_uom_conv_level_unique ON (tenant_id, item_id, level_no)`（tenant_id 为该表既有列，非本次新增）；③ 内存库实测层级重复被拒、跨商品放行；④ 新增平台事实：`DeletionPolicy` 数据类无 `mode` 字段，`mode: restrict` 仅声明，运行时删除拦截依赖 `restrict_on` / 反向 FK / 服务层守卫 |
| v0.10 | 2026-12-13 | ① T4 落地并取证：新建 `meta/services/item_barcode_service.py`（create/update/deactivate/delete 同事务同步 `items.barcode` + 审计；`resolve_by_barcode` 顺序 PLU → 店内码 → 全局码；冲突抛 `BARCODE_CONFLICT`）；② 14 项单测通过（店内码只在店内解析、冲突拒扫、主码优先派生、停用/删除重算派生列、传入 `items_barcode` 被剥离、GTIN 校验位/PLU 格式/非门店地点/非换算单位/第二主码均被拒）；③ 新增测试基建事实：`schema_subset.create_tables(with_indexes=True)` 索引解析在列括号处截断、丢失 `WHERE`，部分唯一在测试中退化为全表唯一，条码测试改为按快照行原样建索引；④ `items.barcode` 的 BO 级直写剥离与 WMS 扫码入口改造仍属 T7；⑤ 架构回归：`layering_baseline.json` 登记 `item` 前缀（domain D09 / layer L2）并把 `^item_` 补入 L2 `module_patterns`，`item_barcode_service` 的归层/归域/前缀三项断言转绿（仅依赖 `audit_service`（L0），未新增 L3↔L4 边） |
| v0.11 | 2026-12-13 | ① T5 落地并取证：扩 `uom_conversion_guard_service.py` 新增 `validate_item_immutable_fields`（冻结 `code` / `item_type` / `base_uom` / `is_weighted`；「已签发（非 draft）且有过账库存事务或非零库存」⇒ 拒并指引 `change_request`；值未变/非冻结字段/缺行 fail-open），`uom_conversion_guard_interceptor` 在 `item.crud_update` 前置接线；② 7 项新单测（4 个字段各拒、非零库存无事务也拒、draft 放行、无交易放行、值未变与 `'false'` 视为未变、非冻结字段忽略、缺行 fail-open、拦截器转 `ValidationFailedError`），同文件 58 passed；③ `test_tenant_paths_all.py` 13 passed / 4 skipped（新增两条 COUNT 台账查询带 `tenant_id`，未抬高 raw SQL 存量）；④ §7.1 与 §11.3 V6 标注「声明级 + T5 已补守卫」；⑤ 未闭合：`frozen` / `inactive` 同属「已签发」口径一并受拦 |
| v0.12 | 2026-12-13 | ① T6 落地并取证：扩 `validate_item_levels`（`level_no` 重复 ⇒ `level_no_duplicate`；与上下相邻层级比较，`factor` 未严格递增 ⇒ `factor_not_increasing`；更新 `exclude_id` 排除自身；存量乱序不阻断无关写入；fail-open），`item_uom_conversion` 创建/更新接线；② 新增 `_fetch_item_conversions`（`WHERE item_id = ? AND tenant_id = ?`）与 `_rows`（查询失败返回 None 以区分空行）；③ 13 项新单测，同文件 71 passed；`test_tenant_paths_all.py` 13 passed / 4 skipped；④ 未闭合：I-10 仅覆盖「可换算」，不校验 `is_sales_uom=true` 标志 |
| v0.13 | 2026-12-13 | ① T7 落地并取证：`items.barcode` 降级为派生只读（`derived` + `readonly_always` + `ui.editable: false`），删除 `alternative_keys.barcode`，生成 SQL 无 `uidx_items_barcode`；`test_field_policy_single_source.py` 5 passed（create/update 两态均不可编辑）；WMS 两处响应改经 `_primary_barcode` 读 `item_barcodes`（`is_primary DESC, id ASC LIMIT 1`）；② T8 落地并取证：新增迁移 v549（枚举种子）/ v550（建表 + 8 索引 + 删旧唯一索引）/ v551（6 列 + `idx_item_style_code`）/ v552（barcode 回填 + GTIN 判型 + `[CONFLICT]` 跳过）/ v553（`level_no` 按 factor 秩回填 + `is_sales_uom` + 层级唯一索引，同层 `[WARN]` 不中断），测试 7 passed；③ T13 落地并取证：物化服务 `_sync_attribute_values` 写 `item_attribute_values`（L0 行 `org_id` 空、按 `(item_id, attr_code)` upsert、字典缺失降级），测试 21 passed；④ 未闭合：v552 `[CONFLICT]` 清单待人工裁决后重跑 |
| v0.14 | 2026-12-13 | ① T10 落地并取证：`item_listings.yaml`（三态 + `source` 枚举 + `block_reason` 条件必填 + 门店值帮助）、`ItemListingService`（`is_sellable` = listing 状态 ∩ 商品 active，blocked 优先；批量生成只展开 active 非 model 并跳过既有 scope）、v554 建表 + v555 枚举种子，17 passed；**修正** `item_listings.yaml` 的 `indexes:` 误缩进导致整份 schema 不参与生成（生成 DDL / 租户表缺失），修正后重新生成并让 v554 DDL 与生成 SQL 逐列对齐；② T11 落地并取证：v557 回填 N=90（库存 + 销售订单驱动出库两个来源，限门店 / active / 非 model），`INSERT OR IGNORE` 幂等，重跑 0 新增，11 passed；③ T14 落地并取证：`item_group_attributes.yaml`（nested 子表 + `is_required` 过 LINT-6）、`ItemGroupAttributeService`（默认值按 data_type/值域解析、`resolve_template` 沿 parent_id 合并且子覆盖父不复制行、必填校验），v556 建表，14 passed；`attribute_code` 为编码逻辑引用，不落真外键 |
| v0.16 | 2026-12-13 | ① 新增 T16 `validate_item_master_fields`：I-01（称重 ⇒ 基本单位 `decimal_places ≥ 1`、禁 `serial_tracked`、`structure_role='none'`）、I-02（临期 / 最小剩余保质期需保质期天数或批次管理，且 `near < shelf`、`min_remaining ≤ shelf`）、I-30（同 `style_code` 的 `item_group_id` / `base_uom` 一致，软键无 DB 约束故落服务层）、I-10（非基本单位 `sales_uom` 必须 `is_sales_uom=true`），拦截器 `item.crud_create` / `crud_update` 接线，`test_item_master_guard.py` 26 passed；② T10 补 I-06：`ItemListingService` 在生效状态 `listed` 时要求 active 条码（`LISTING_BARCODE_REQUIRED`），`batch_generate` 跳过无码商品，缺表 / 查询异常 fail-open，新增 4 项测试（21 passed）；③ T15 补查询接口 `GET /api/v1/items/style-variants`（注册两处 app），API 2 passed；④ 回归：换算守卫 71、销售单位、导入条码解析 3、款式服务 5 全绿；分层守卫仍为存量 2 项失败（`work_order_fulfillment_actions → receipt_service`、`fulfillment_* → work_order_completion`，HEAD 已存在）且本轮无新增边；⑤ 未闭合：I-13 / Q7 换算行删除守卫（口径需先定「库存 / 未结单据」表集合）、`items.barcode` BO 级直写实证仍依赖 T7 字段策略 |
| v0.15 | 2026-12-13 | ① T9 落地并取证：条码服务新增 9 项（改码 / 主码 / 停用重算派生、停用不可解析、店内 vs 全局 PLU、条码单位优先与 `sales_uom` 回退、派生与解析一致），23 passed；冻结 7 项沿用 T5，换算守卫 71 passed；② T12 落地并取证：新增 `GET /api/v1/items/resolve-barcode`（注册 `app_builder` + `server`），WMS `_validate_item` 与导入 `_resolve_bo_lookup` 全部改走 `resolve_by_barcode`（导入经 `hook_registry` 的 `item.barcode_service` 端口，L0 不直连 L2，分层守卫无新增边），API 4 / 导入 3 / WMS 确认 55 / 移动端 55 passed；③ T15 落地并取证：`ItemStyleService.list_variants` 只读等值分组，5 passed，断言不新增父行、无 style 表与 `style_code` 外键（I-40） |
| v0.17 | 2026-12-13 | ① T17 闭合 I-13 / Q7：新增 `validate_item_conversion_delete(row)`（① `inventory_transactions` 按 `(item_id, uom_id)` 计数 → `conversion_in_use_by_stock`；② `items.sales_uom` 指向该单位 → `conversion_is_sales_uom`；③ `inventory_issue_line` draft/issued + `purchase_order_line` / `sales_order_line` open 行 → `conversion_in_use_by_open_doc`），拦截器 `should_execute` 对 `item_uom_conversion.crud_delete` 放行、`before_action` 取 `context.old_data` 判引用，缺表 / 查询失败 fail-open；口径上「非零库存」不单列（`inventory_balance` 无 `uom_id`），`test_item_master_guard.py` 26→38 passed；② T7 补 `items.barcode` BO 级直写实证：真实 `items.yaml` 字段进 `MetaRegistry`，断言 `readonly_always is True` 且 `ActionExecutor._prepare_data` 在 update / create 两态均剥离 `barcode`；③ 回归：换算守卫 71、销售单位 11 全绿；④ 遗留（非本域）：pre-commit 的 schema lint 22 处存量违规（`benefit_*` / `freight_order*` / `inventory_count` / `location` / `piece_rate*` / `stock_segment_stocking_policy`，全为 LINT-1/2/6）仍会阻断普通 commit，与本域改动无关 |