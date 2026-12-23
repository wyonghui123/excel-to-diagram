# 头部产品研究：物品/产品边界与多态 location（2026-12-23）

> 服务规格：[spec-item-product-boundary-location-2026-12-23.md](spec-item-product-boundary-location-2026-12-23.md)
> 目的：校准两个关键建模假设——①`product` 与 `item` 的边界；②`store` 是否等价于 `warehouse`（location 多态角色）。
> 方法：查阅主流 ERP/PIM/零售/电商/库存产品的公开文档（SAP S/4HANA Retail、Oracle Retail RMS、Microsoft Dynamics 365 Commerce/SCM、Shopify、Odoo），只提取官方文档或可核验文档表述。
> 日期：2026-12-23

---

## 1. 结论先行

1. **`store` 不一定有 warehouse，也不是天然属于 warehouse**。行业存在两种主流模型：
   - **模式 A（分离型）**：`store` 与 `warehouse` 是并列的 location 类型（Oracle RMS 的 `S`/`W`；SAP Retail 中 store/DC 都是 site/plant，storage location 只是 plant 下的库存细分；Shopify 的 Location 统一但显式区分 retail store/warehouse/popup/dropshipper，库存条目按 location 存）。
   - **模式 B（映射/统一型）**：每个销售渠道/门店强制关联一个 warehouse；Microsoft Dynamics 365 Commerce 文档明确「每个 Commerce channel 需要一个 warehouse」，且允许「warehouse 与 store 1:1 映射」；仓库下再建 aisle/inventory location，Store=Yes 标记门店属性。
   - 结论：**「store 必须是 warehouse_role=store 且 location_type=warehouse」只是本平台当前采用的 D365 式统一库存方案（S1），不是行业普适真理**。规格必须把 S1 标为目标模型决策（显式约束/边界），并提供 S2 演进口，避免代码把 store=warehouse 写死。
2. **产品线 ≠ 商品/物料**。头部产品把「产品层级/型号/款式」和「可交易 SKU/物料」分层：
   - SAP：Material Master（经典模块）/ Article（Retail）是物料主数据；产品层级用于分类；DC/store 是 site/plant。
   - Oracle Retail：商品层级为 Department→Class→Subclass→Style→Color→Size(SKU)，SKU 是库存/交易粒度；Location 是 Store 或 Warehouse。
   - D365：Product master（通用产品定义/维度）→ Product variant（具体产品/可发布到法人 Released product）；产品不是物品主数据的替代。
   - Shopify：Product（父商品/展示）→ Variants（1:1 InventoryItem，SKU 物理库存）；InventoryLevel 是 InventoryItem×Location。
   - Odoo：product.template（模板/型号）→ product.product（变体/SKU）；库存按 Location 树/仓库管理。
   - 结论：本平台 `product`（products）实际是**平台研发产品线元模型**，既不是零售 Product 父商品，也不是 SAP 产品层级；与 `item`（items，物料/SKU canonical）分属不同有界上下文。规格方案 B+「产品线隔离 + 命名收敛 + 引用白名单」与行业分层方向一致；但需明确「产品线」不可充当商品目录/可交易产品。

---

## 2. 头部产品模型对照

### 2.1 物品/产品模型

| 产品 | 产品/物品概念分层 | 关键事实（来源） | 对本平台的启示 |
|---|---|---|---|
| **SAP S/4HANA Retail** | Material（经典 ERP/S4 模块）、Article（Retail 环境）、Product 用于 PIM/营销语境 | gicom：Materials 用于经典 SAP ERP/S/4HANA（MM/SD/PP），Articles 用于 SAP Retail；Plant 是常存放/制造地点，示例含 DC、stores、制造设施；Plant 可细分为 storage locations | 物品主数据只应有一个 canonical（本平台 item），不要用「Product」再建一套可编辑物品主数据 |
| **Oracle Retail RMS** | 商品层级：Division→Group→Department→Class→Subclass→Style→Color→Size(SKU)；SKU 是库存/交易粒度 | Oracle Merchandising 文档：SKU 进一步定义 item，例 base item 9201 + RED SML/…；Oracle Retail AI 文档：Merchandise hierarchy 例 Chain→…→Style→Color→Size(SKU)，Location hierarchy 例 Chain→Country→Region→District→Store | 款式/型号与 SKU 分层不等于「独立产品主数据」；本平台 item + variant_of_item_id 对应 SKU/变体，product 不应抢占该角色 |
| **Microsoft Dynamics 365 SCM** | Product master（通用定义/产品维度）→ Product variant（具体产品）；Release 到法人形成 Released product | MS Learn Product information：product master 定义规则，生成 distinct product variants，维度如 Color/Size/Style/Configuration；Unified product experience：T-shirt 是 product master，Small Blue T-shirt 是 variant | 「产品」作为父定义可行，但必须与可交易 item 有明确关系/边界；本平台 product 连商品属性都没有，证明其不是商品父定义，而是平台产品线 |
| **Shopify** | Product（父/展示）→ ProductVariant（1:1 InventoryItem）；InventoryItem 承载 SKU/库存，InventoryLevel 按 Location | Shopify Dev：ProductVariant 含价格/描述/图片等展示信息，所有 variant 与 InventoryItem 1:1；InventoryItem 含 SKU 等物理产品信息，每个 location 有 inventory 数量，bins 下再分数量 | 展示层/交易 SKU/物理库存可分层；本平台 item_listing 对应渠道/门店售卖配置，product 不应拿来做展示层库存主数据 |
| **Odoo** | product.template（模板）→ product.product（变体）；stock.warehouse 包住 stock.location 树 | Odoo 19 文档：产品模板生成变体（T恤 vs 蓝色 S 码）；Routes 在 locations（internal/external）间移动产品，默认位置按产品/仓库配置 | 模板/变体分层是常见模式；但本平台 product 是平台产品线，与业务 SKU 不相干；item 已有 variant_of_item_id，不应再引 product |
| **Akeneo PIM（参考性）** | PIM 管可售内容/分类/渠道，ERP/库存管物料/库存；PIM 产品模型→变体 | 本轮未抓取 Akeneo 官方页面，仅作行业常识列出，不作为结论依据 | 展示内容/渠道与库存主数据应解耦；印证 item_listing 作为门店售卖层 |

### 2.2 store / warehouse / location 模型

| 产品 | 模型 | 关键事实（来源） | 对「store 是否 warehouse」的回答 |
|---|---|---|---|
| **Oracle Retail RMS** | Location 类型二选一：Store 或 Warehouse（另有 Finisher）；Location 层级 Store→District→Region→Area→Chain 等 | Oracle RMS Foundation Data：A location is either a store or a warehouse；store 是通常的零售物理门店，是销售/收货/调整/盘点等交易层；warehouse 是物理仓储/越库/配送设施，具备 store 全部交易能力（除销售和变价）。ItemLoc loc_type 取值 S=Store / W=Warehouse / E=Finisher | **否**。store 与 warehouse 是并列类型，不是 warehouse 的子角色 |
| **SAP S/4HANA Retail** | Site（门店 Store、配送中心 DC，对应 Plant）；Plant 下可细分 Storage Location | 二手资料与 SAP 文档摘要：SAP Retail 中 site 是用于记录 DC 与 store 库存管理与业务流程（收货/盘点/发货）的组织单元；plant 是存储/制造地点，示例含 DC、stores；storage location 是 plant 内库存细分 | **否（概念上）**。store 与 DC 是同类 site/plant，但 store 不必然拥有/等同于 warehouse；storage location 是 plant 的库存细分，不是 store 的前置条件 |
| **Microsoft Dynamics 365 Commerce** | Channel（含门店 Store）必须关联 Warehouse；Warehouse 挂在 Site 下；Warehouse 下建 aisle / inventory location；Warehouse 可设 Store=Yes | MS Learn Warehouse set up：每个 Commerce channel 需要配置一个 warehouse；warehouse 字段若与 store 1:1 映射，可用门店名；配置 warehouse site、aisles、warehouse inventory locations、Store=Yes、default receipt/issue/return location；Store inventory 文档：store 与 warehouse/store 间可转调 | **在 D365 中「门店对应一个 warehouse 配置」是产品约束/推荐映射**，但 D365 仍将 Store 作为零售渠道/门店属性（Warehouse.Store=Yes），且需显式映射，不是概念上 store 天然就是 warehouse |
| **Shopify** | Location 是统一实体，可为 retail store、warehouse、popup、dropshipper 或 App；库存按 InventoryItem×Location，location 下可有 bins | Shopify Help（Locations）：location 是任何销售/发货/存库的物理地点或 App，可为零售店、仓库、快闪店、代发货商等；Dev 文档：InventoryLocationItem 是某 inventory item 在某 location 的 on_hand/available/committed，inventoryBinItems 给 bins 数量 | **否**。统一 Location 类型化，store 与 warehouse 并列可选；store 可有库存/ bins，但不是 warehouse 类型 |
| **Odoo** | stock.warehouse（仓库配置，含默认 location 树 WH/Stock 等）；stock.location 可建内/外/虚拟位置；POS/门店可关联 location | Odoo 19 Routes 文档：路线在 internal/external locations 间移动产品，可设默认位置；仓库配置创建默认 location 树（WH/Stock） | **否**。warehouse 是配置概念包裹 location 树；门店可只是某个 location，不必然是一个完整 warehouse |

---

## 3. 对本规格的影响与修订建议

### 3.1 store 建模

当前平台事实（扫描 `meta/schemas/location.yaml` 与守卫）：
- `location_type` 枚举：`site/warehouse/zone/bin/supplier_site/transit`，**没有 store**；
- `warehouse_role` 枚举：`plant/storage/dc/store`，且守卫 `warehouse_role_requires_warehouse` 强制仅 `location_type='warehouse'` 可填；
- `store_profile.location_id`、`item_listing.location_id` 等描述要求 `warehouse_role='store'`；守卫 `work_area_warehouse_is_warehouse` 等也以 `location_type='warehouse'` 判仓库。

因此：
- **现状/规格 S1（当前决策）**：`store` 在本平台是 `location_type='warehouse'` 的一个 `warehouse_role`；好处是门店可直接作为库存树节点（store→zone→bin），复用统一库存台账/分配/履约和现有守卫，等价于 D365「channel/store ↔ warehouse 1:1」模式。这是**平台选定的统一库存模型（模式 B）**，必须在规格中明确标注为决策，不能写成“store 不是 location_type、必然是 warehouse”的普适陈述。
- **风险**：如果业务存在「纯销售渠道门店（无库存节点）」「店仓分离（门店销售 + 独立后仓/前置仓）」「门店不参与 warehouse 级补货/越库」等场景，S1 会强迫所有门店成为 warehouse 类型；此时 `warehouse_role` 与 `location_type` 的绑定会限制表达。
- **建议**：
  1. 规格保留 S1 作为当前实施口径（改造成本最低、现有 65 条关系/守卫/DDL 零漂移），但在 D-IPL-06 旁新增 **D-IPL-15（store 建模决策与演进）**：明确 S1 为 D365 式统一映射；所有规则通过 `location_domain.yaml` 的 `role_profiles.store = {field: warehouse_role, values: [store]}` 间接引用，禁止代码硬编码 `location_type='warehouse'`/`warehouse_role='store'` 的 store 特判，便于未来切换。
  2. 定义 **S2（三轴分离型，暂不实施；原「仅新增 location_type='store'」草案作废）**：按主规格 D-IPL-16 分离业务角色（`location_role`：store/popup/warehouse/dc/plant/site/supplier_site/transit）、库存/WMS 能力（`stock_managed`/`bin_managed`/sellable/fulfillable 等 capability 配置）、空间拓扑（`node_level`：site/facility/zone/bin 或 parent 树）。届时将 `role_profiles.store` 改为引用 store role，库存节点/库位类约束引用 capability，`warehouse_role` 迁移为 role；触发条件：出现「无库存门店」「店仓分离」「store 不能作为库存过账/补货节点」「popup 等新业态需独立表达」的明确业务需求，单独立数据迁移规格，不在 P1 切换。
  3. `store_profile`/`item_listing` 等强约束写 store profile，不写死 `location_type=warehouse`；由此 `LOC-REL-03` 与 parity 均通过 profile 校验，S1/S2 切换只改配置与数据映射。
  4. 补充 guardrail：若采用 S1，必须确保门店 warehouse 的 `Store=Yes` 语义等价字段（`warehouse_role=store`）在 UI/报表/权限上可识别；门店不得被误当成 DC/工厂（`store_dc` 仅用于允许门店或 DC 的场景如 delivery_slot，不能用于强门店字段）。

### 3.2 item/product 边界

头部产品均支持「父级/层级/模板」与「可交易 SKU/物料」分层，但归属与边界清晰：
- 本平台 `item` 已承担 SKU/物料 canonical（且 `variant_of_item_id` 支持变体），`product` 实际是平台研发产品线（不是 Shopify Product 父商品，也不是 D365 Product master——D365 product master 至少携带产品维度/配置规则与业务发布能力，本平台 product 只有 name/code/visibility/owner 与 version 树）。
- 因此保持 **方案 B+**：
  - 不把 product 当商品/物品主数据，不给 product 加 item_id 变销售目录；
  - 不给 item 加 product_id；
  - 命名从「产品」收敛为「产品线」；
  - 引入 `product_boundary.yaml` 入向白名单（version.product_id）与平台 `product_code` 快照声明；
  - 若未来需要「业务商品父模型/款式」，应基于 `item.variant_of_item_id`（或独立商品模型）扩展，而不是复用平台 product 对象；与 D365/Shopify 的「其次 product/variant 层级」对齐方式是在 item 域内扩展，不与平台元模型混用。

### 3.3 多态 location 角色约束

- 头部产品用**显式类型/角色**（Oracle `LOC_TYPE=S/W`、D365 channel/store 与 warehouse 分离 + Store=Yes、SAP site/plant 与 storage location 分离、Shopify 带 kind 的 Location）表达角色，没有产品用「同一张表但关系不声明角色约束」的做法。
- 本规格的 `location_domain.yaml` profile 与 `target_constraint` 是「显式类型化」在声明式元数据层的等价物；但 P1 需按 D-IPL-16 区分 role / capability / topology 三类 profile，若未来 S2 三轴分离，profile 表可自然切换，不需要改 lint 逻辑。
- Shopify 的 InventoryItem/InventoryLevel (`item×location×bin`) 与 Oracle ItemLoc、SAP plant/storage location 均显示「库存粒度 = item × location（可到 bin）」；对应本平台 `item_listing`（item×store role）、库存台账 `inventory_balance`（item×location）、库位约束 profile `store`(role)/`stock_node`(capability) 的方向正确。

### 3.4 角色 / 库存能力 / 空间拓扑应当分离

**结论：应分离。** 「是不是仓/门店/popup」是业务角色（role）；「是否持库存、是否启用库区/库位、能否销售/履约/过账」是库存/WMS 能力（capability）；「处在 site/facility/zone/bin 哪层、父节点是谁」是空间拓扑（topology）。三者相互独立，不能用一个 `location_type='warehouse'` 或「store 必须是 warehouse_role」硬绑定。

| 产品 | 角色（是什么） | 库存/WMS 能力（能做什么） | 拓扑/层级（在哪层） | 是否分离 |
|---|---|---|---|---|
| SAP S/4HANA | Site/Plant（store/DC 角色，工厂/配送中心） | Storage Location（plant 内的库存细分/库位；plant 可无库位级管理；DC/store 按需启用） | Plant→Storage Location；地址挂 plant/site | **角色与库位能力分属不同对象**（storage location 隶属于 plant 而非 plant 的类型） |
| D365 Commerce/SCM | Channel/Store（零售渠道/门店；Store=Yes 只是 Warehouse 的零售属性） | Warehouse + Site + Aisle + Inventory Location（默认收货/发货/退货位等库存设施能力） | Site→Warehouse→Aisle→Inventory Location；store↔warehouse 可 1:1 映射 | **渠道/门店角色与库存设施实体分离**，映射是显式配置而非类型等同 |
| Shopify | Location 可为 retail store / warehouse / popup / dropshipper / App | InventoryItem×Location 库存、InventoryLocationItem、bins（inventoryBinItems）；location 可只履约不存货等 | Location→bins； fulfillment 由 location 能力决定 | **kind 与库存/bins 能力分离** |
| Odoo | 门店/POS/warehouse 配置是不同的业务配置 | `stock.location` usage（internal/external/transit/inventory 等）表示库存流转能力 | `stock.warehouse` 配置包裹默认 location 树（WH/Stock 等），location 可父子分层 | **配置/角色、location usage 能力、层级分离** |
| Oracle RMS | Location 类型 Store(S)/Warehouse(W)/Finisher(E)；Store 与 Warehouse 交易能力不同（Warehouse 不能销售/变价） | 库存/收发/盘点等交易能力部分按类型内置；storeholding 是 location/item_loc 数据 | Store 挂 District/Region/…；Warehouse 可在组织树；ItemLoc 按 item×location | 较早期单体模型：类型与能力部分耦合（正好说明本平台 S1 是同类合流老模型，不宜作为多业态终态） |

**对本平台的落地结论（写入规格 D-IPL-16）**：
1. **P1 零 DDL 兼容**：`location_type='warehouse'` 只能解释为「facility 级且可承载库存结构的拓扑/能力载体」，不是业务角色“仓库”；业务角色由 `warehouse_role`（store/dc/plant/storage）承载。`zone/bin` 是拓扑/库位能力，`site` 是场地拓扑，`supplier_site/transit` 是外部/虚拟特殊角色。
2. **P1 profile 分类**：`role_profiles` 内按语义分 role（store/store_dc/plant/site/supplier_site/transit）、capability（stock_node/stock_tree/bin/zone_bin）、usage/topology（warehouse 作为 facility 载体、workplace/delivery_destination/tree_parent/serial_tracked）；禁止把 capability 约束当 role 约束，禁止用 `location_type=warehouse` 推断“仓库角色”。
3. **已知缺口**：popup 无角色值（当前只能临时映射为 store 类门店仓）；「无库存门店」「无 bin 仓库」「店仓分离」无法在 P1 表达；`warehouse_role_requires_warehouse` 是 S1 兼容守卫，不是行业规则。
4. **S2 目标**：一次性拆成 `location_role`（角色）+ capability 配置（`stock_managed`/`bin_managed`/sellable/fulfillable 等）+ `node_level`/parent 规则（拓扑）；store/popup 是 facility 级 role，可按 capability 决定是否持库存/启用 bins；warehouse 是 role 且可用 capability=bin_managed false 表达无库位仓/堆场；供应商/在途为外部/虚拟角色。原「仅加 location_type='store'」方案作废，避免再次把角色塞进拓扑/能力枚举。

---

## 4. 规格修订落点（已合入主规格）

1. 主规格摘要/§2.2/§3 增加：store 建模为平台选定 S1（store-as-warehouse，D365 式 1:1），非行业普适；补充 D-IPL-15（S1 vs S2 演进条件与配置化切换要求）与 D-IPL-16（role / capability / topology 三轴分离，含 P1 兼容映射与 S2 目标）。
2. 主规格 §9 行业口径校准改写为基于本研究的对照表，并链接本研究。
3. 附录 A `store` profile 标注「S1 平台决策；若切 S2 改为 location_type=store」；附录 B 分组按 S1 保持；实施时禁止在 Python/守卫/parity 中绕过 profile 硬编码 store=warehouse。
4. 其余 ITEM-BND-01..05 / LOC-REL-01..06 规则与任务维持不变（item/product 方案 B+ 得到头部产品印证）。

---

## 5. 参考来源

- Oracle Retail RMS Foundation Data（location is either a store or a warehouse；store 交易能力、warehouse 除销售/变价外具备交易能力）：https://docs.oracle.com/cd/E12448_01/rms/pdf/141/html/user_guide/foundation_data.htm
- Oracle Retail Integration ItemLoc（loc_type: S=Store, W=Warehouse, E=Finisher）：http://docs.oracle.com/cd/E82085_01/16021/EnterpriseIntegration/ApiMappingReports/rms/ItemLocDesc.html
- Oracle Retail Merchandising SKU/商品层级：http://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/26.1.101.0/romtg/c_merchandising.htm
- Oracle Retail AI Foundation Inventory Optimization（Location hierarchy 与 Merchandise hierarchy 示例）：http://docs.oracle.com/en/industries/retail/ai-foundation-cloud-service/25.1.101.0/aifim/inventory-optimization.htm
- Shopify Help Center Locations（retail stores, warehouses, popups, dropshippers…）：https://help.shopify.com/manual/locations
- Shopify Dev Manage inventory quantities（ProductVariant 1:1 InventoryItem；InventoryLocationItem；inventoryBinItems）：https://shopify.dev/docs/apps/build/inventory-management-apps/manage-quantities-states
- Microsoft Learn D365 Commerce Warehouse set up（每个 commerce channel 需 warehouse；store 1:1 映射；warehouse site/aisle/inventory locations；Store=Yes）：https://learn.microsoft.com/en-us/dynamics365/commerce/channels-setup-warehouse
- Microsoft Learn D365 Commerce Store inventory management（store↔warehouse/store 调拨）：https://learn.microsoft.com/en-us/dynamics365/commerce/work-with-store-inventory
- Microsoft Learn D365 SCM Product information（Product master → variants；产品维度）：https://learn.microsoft.com/en-us/dynamics365/supply-chain/pim/product-information
- Microsoft Learn Unified product experience（T-shirt product master / variant 例子）：https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/data-entities/dual-write/product-mapping
- SAP S/4HANA Material / Article 术语差异（gicom group 行业资料）：https://www.gicom-group.com/en/fokusthemen/stammdaten/article-master/
- SAP Plant / Storage Location 与 Retail site（stores/DCs）行业资料：https://techconsultinghub.com/2022/02/18/sap-s4-hana-organization-structure-overview-for-mdm/ 、https://itcanvass.com/sap-plant
- Odoo 19 Routes/Locations 与产品模板/变体（官方文档与镜像）：https://www.odoo.com/documentation/19.0/applications/inventory_and_mrp/inventory/shipping_receiving/daily_operations/use_routes.html 、https://www.chinaodoo.com/en/documentation/zh_CN/applications/sales/sales/products_prices/products/variants.html

> 注：SAP/Odoo 部分页面使用公开社区/区域镜像，用于交叉验证概念；涉及本平台实施的硬约束仍以主规格与仓库内 schema/配置为准。
