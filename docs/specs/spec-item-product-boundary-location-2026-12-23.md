# 物品/产品边界与多态 location 对齐规格（细化）

> 状态：研究完成 / 待实施（v1.0，2026-12-23）
> 父规格：[spec-masterdata-domain-ssot-2026-12-22.md](spec-masterdata-domain-ssot-2026-12-22.md) §2.3（MD-ITEM-01 / MD-LOC-01 / MD-LOC-02）、§3 P1-2
> 上游依据：
> - [spec-item-master-data-2026-12-13.md](spec-item-master-data-2026-12-13.md)（item 命名三分、items 物理表、item_listing 门店可售、item_barcode 适用门店）
> - [spec-org-relation-alignment-2026-12-23.md](spec-org-relation-alignment-2026-12-23.md)（多态判别器 / target_constraint / 治理元数据做法）
> - [spec-relation-declaration-contract-2026-12-22.md](spec-relation-declaration-contract-2026-12-22.md)（REL-C-04/05/08/10/11 契约与覆盖）
> - [research-item-product-location-head-products-2026-12-23.md](research-item-product-location-head-products-2026-12-23.md)（SAP/Oracle/D365/Shopify/Odoo 头部产品对标）
> - 本轮全量 `meta/schemas/*.yaml`、`meta/config/masterdata_classification.yaml`、`meta/services/` 扫描（基线 commit `3cda8f9f`，2026-12-23）
> 范围：`product` 与 `item` 领域边界、item 引用完整性、location 角色多态约束、location 引用字段覆盖与快照、location 地址边界、配套门禁与 parity
> 非目标：不合并/重命名 `items`；不把平台 `products` 表改造成商品目录；不拆分 `location` 物理表；不新增 store/warehouse/site 主表；不新建第三套地址模型；不改变已有交易业务语义；不新增 DB FK（全部 application 元数据 + 守卫/parity）

---

## 0. 实现契约摘要（≤50 行）

```text
1. CO-4 决策落地 = 方案 B+「产品线隔离」：
   · item（items）是物品/物料/商品唯一 canonical；交易/库存/采购/零售只用 item_id（或 item_listing）。
   · product（products）是平台研发元模型「产品线」（product→version→domain→sub_domain→
     business_object/service_module），不是可售商品目录，不与 item 建 item_id/product_id 交叉关系。
   · 父规格 MD-ITEM-01 方案 A「product 作销售目录引用 item_id」前提不成立（扫描确认 product 无
     任何商品属性/交易引用，实际是平台产品树顶层）；本规格以 B+ 取代早期假设。
2. 命名收敛：product 展示名固定「产品线」，别名撤下裸「产品」；item 界面词可用 物料/商品/物品，
   技术标识统一 item / items，禁止新表新列使用 product 指代物品。
3. 引用白名单：target=product 的关系仅允许平台产品树（version.product_id，修正 relation 的
   source_field/target_field）；平台对象的 product_code 为产品线展示快照，声明 snapshot_source；
   业务/交易/库存/零售对象新增 target=product 或 product_id 一律 ITEM-BND-02/03 ERROR。
4. item 引用补齐：variant_of_item_id → item（application，自引用）；purchase_uom_id → uom
   （application）；删除这两条通用基线豁免；item 仍禁复制/并行物品主数据。
5. location 是「同表子类型/角色多态」（不是 org 的双目标表多态）：
   · 不新增 discriminator、不拆分表、不加 DB FK；所有 target=location 的角色关系用
     target_constraint 声明字段+允许值，且必须命中 location_domain.yaml 注册的 role profile。
   · store 建模决策（S1，平台选定、非行业普适）：本平台当前把 store 表达为
     location_type='warehouse' + warehouse_role='store'（D365 Commerce「channel/store↔warehouse
     1:1 映射」模式，门店可挂 zone/bin、复用统一库存台账）；这是**平台决策**而非「store 必然是
     warehouse」——Oracle RMS 为 Store/Warehouse 并列类型，SAP Retail 是 site/plant + storage
     location 细分，Shopify 是带类型的统一 Location，均不强制 store=warehouse。
     S1 下门店类约束写 warehouse_role=store；门店/配送中心写 warehouse_role in [store, dc]；
     工厂发货点写 warehouse_role=plant；泛仓库/库位写 location_type 值集。
   · S2 演进保留：若出现纯销售门店/店仓分离/无库存节点需求，新增 location_type='store'
     或 store↔stock warehouse 关系并单独立迁移规格；规则统一读 profile 配置，禁止硬编码
     store=warehouse 特判（详见 D-IPL-15 与头部产品研究）。
6. 基线扫描：65 条 target=location 关系分布在 60 个对象，0 条有 target_constraint；
   28 个 location 语义字段无关系/无豁免（含快照、投影、条件角色、业务弱引用）；
   52 个字段 value_help.target_bo=location 且 filter 未与角色 profile 对齐。
7. 角色 profile 单一真源 meta/config/location_domain.yaml：
   role_profiles（site/warehouse/store/store_dc/plant/stock_node/stock_tree/site_or_zone/
   workplace/delivery_destination/supplier_site/transit/tree_parent/tree...）、hierarchy_parent_rules、
   conditional_roles、serial_tracked 等；lint / guard / value_help / parity 全部读同一配置。
8. target_constraint 扩展可选 `when: {field, value|values}`（条件型角色，如
   inventory_issue_line.to_location_id 仅 issue_type=subcontract_issue 时要求 supplier_site；
   fulfillment_order_line.location_id 的单节点约束走配置/守卫）；不匹配 when 时守卫跳过，
   匹配时必须满足约束；不生成 DDL。
9. location 父树 parent_id：静态约束 location_type∈[site,warehouse,zone] + hierarchy_parent_rules
   守卫（禁止 bin/transit/supplier_site 作为父；禁止自引用/环）；父子类型兼容矩阵由配置驱动。
10. location 字段治理：每个 location 语义字段三选一（关系+profile / snapshot_source+精确豁免 /
    projection_source+只读声明）；组织相关 generic 基线理由继续禁止；28 个缺口全部在 P1 收口。
11. 地址边界：address 为共享地址实体，party_address 为 party 地址角色；location.address_id
    仅 site（location_type='site'）可填，新增守卫 + parity；禁止新建第三套地址表/地址列。
12. 门禁新增 item_location pack（不塞进 org pack）：ITEM-BND-01..05 + LOC-REL-01..06，
    全量 + fast 一致，规则元数据/结构化 issue，覆盖 target=product、store 写错枚举、
    缺 constraint、父树非法、条件角色缺失、通用豁免复活、value_help 失配、地址非 site。
13. parity 元数据扩展（org/org_unit/position/employee/assignment/employment 之外）：
    item_listing=store、store_profile=store、work_area/location_format=warehouse、
    customer_consignment=site、supplier_site 引用、plant_location=plant、
    location.address_id=site、product 入向引用白名单、item 零 product_id；
    ssot_lint --json 输出 item_location_parity。
14. DDL 零漂移：全部为 relation 元数据/target_constraint/when/snapshot/projection/守卫/parity，
    不新增/修改物理列与 FK；生成物由生成器重生；sync_schema --check --against snapshot
    --tracked-only 必须 0 漂移。
15. 行业校准：item≈SKU/物料主数据，product≈平台研发产品线（B+ 隔离）；location 头部产品均把
    「业务角色（store/warehouse/DC/plant…）」「库存/WMS 能力（持库存、启库区/库位）」「空间拓扑
    （site/facility/zone/bin）」分开表达；本平台 S1 的 location_type=warehouse+warehouse_role=store
    是零 DDL 下的历史合流映射（非行业普适、也不把它当目标终态）；P1 用 profile 分类隔离，目标演进
    按 D-IPL-16 三轴分离，不将平台产品线表误当商品主数据。
```

---

## 1. 研究方法与证据基线

1. 全量加载 `meta/schemas/*.yaml`（`relation_contract.load_schema_documents`），统计：
   - 目标为 `product` / `item` / `location` 的全部 relations；
   - id 含 `product` / `item` / `location` 的全部字段及其 `value_help.target_bo`、`relation_exempt_reason`、`semantic_role`；
   - `items`、`product`、`version`、`item_listing`、`item_barcode`、`location`、`store_profile` 的字段/关系/守卫。
2. 交叉核对 `meta/config/masterdata_classification.yaml`、`meta/services/{item_listing_service,store_profile_service,retail_availability_service,item_barcode_service}.py`、`meta/core/org_guards.py` 与 location 相关守卫。
3. 对照父规格 §2.3、§3 P1-2、附录 A.1/A.2/A.3，核实早期结论与现状差异（发现 MD-ITEM-01 方案 A 的前提与真实 schema 不符）。
4. 基线：commit `3cda8f9f`（ORG-ALIGN 实施后，ssot_lint full 11 checks 全绿、DDL 快照 0 漂移）。

---

## 2. 现状分析（研究发现）

### 2.1 物品 / 产品边界

| 维度 | `product`（products） | `item`（items） | `item_listing`（items×location） |
|---|---|---|---|
| 名称/别名 | 产品线；`semantics.aliases` 含裸「产品」 | 物料；界面可用 物料/物品/商品 | 门店可售商品 |
| 角色定位 | 平台研发元模型顶层（产品线→version→domain→sub_domain→business_object/service_module） | 业务物品主数据 canonical（基础资料 foundation） | 物品在门店/仓的可售配置（零售） |
| 治理画像 | 无 `master_data_profile`（core_entity） | 有 MDP / 主数据分类（item 域） | 交易/配置扩展对象（跟随 item） |
| 关键引用 | `version.product_id`（+ 平台对象 `product_code` 快照）；自引用仅 composition version | `item_group/base_uom/sales_uom/uom/tax_classification/storage_condition` 等；`variant_of_item_id`、`purchase_uom_id` 当前通用豁免 | `item_id`、`location_id`（门店） |
| 交易/库存引用 | **0**（无销售/采购/库存/零售对象以 product_id 指代物品） | 采购、库存、BOM、制造、零售、条码等以 `item_id` 引用 | 以 `item_id`+`location_id` 供零售 |
| UI/权限 | 产品树可见性、owner、版本/域/业务对象树 | 签发冻结 `code/item_type/base_uom`、变体、条码、单位换算 | 门店范围 |

**发现 P-01（前提纠偏）**：父规格 MD-ITEM-01 方案 A 假设 `product` 是「销售目录/展示层」，应加 `item_id` 引用 item。实际 `product` 承载平台自身的产品线→版本→领域→业务对象元模型，没有任何商品属性（uom/规格/条码/税分类）与交易引用；按方案 A 建 `product→item` 会把平台产品树和业务商品目录混为一体，破坏版本/权限/维度绑定语义。

**发现 P-02（命名歧义）**：`product` 的显示名已是「产品线」，但 `semantics.aliases` 保留裸「产品」「Product」，与业务口语「产品=商品」冲突；`item` 在零售语境被称「商品」、基础资料称「物料」，父规格已确立「界面词物料/技术标识 item/物理表 items，禁用 product」。歧义来源是 product 别名而非 item。

**发现 P-03（平台内部快照）**：`version.product_id` 为产品线引用，但 `version_to_product` 关系 `enforcement: virtual` 且缺 `source_field`/`target_field`；`business_object`、`domain`、`relationship`、`service_module`、`sub_domain`、`version` 均有 `product_code` 字段但无 `snapshot_source`，是平台树内冗余展示快照。另 `product.yaml` 重复声明两次 `aspects`（第 12、79 行），后者覆盖前者导致 `owner_aspect` 丢失。

**发现 P-04（item 引用欠账）**：`item.variant_of_item_id`（自引用变式来源）与 `item.purchase_uom_id`（→uom）仍挂通用基线豁免「存量主数据引用字段未建模关系…」；`item` 其余关系（item_group/base_uom/sales_uom/tax_classification/storage_condition）已建模。这两条不属于需长期豁免项，应在 P1 建 application 关系。

**发现 P-05（边界结论）**：`product` 与 `item` 是 **两个不同有界上下文**（平台研发元模型 vs 业务主数据），既不能合并（语义/生命周期/引用方完全不同），也不应交叉引用（`product` 不能挂 item_id 变销售目录；`item` 也不能挂 product_id 当分类/款式）。CO-4 应定案为 **方案 B+：产品线隔离 + 命名收敛 + 入向引用白名单**。

### 2.2 location 多态与角色约束

`location` 单表通过 `location_type`（6 值：`site/warehouse/zone/bin/supplier_site/transit`）与 `warehouse_role`（4 值，仅 `location_type='warehouse'` 可填：`plant/storage/dc/store`，空按 storage 读）表达多角色，形成 site→warehouse(role)→zone→bin 层级；`supplier_site`、`transit` 为特殊角色。

**发现 L-01（约束全空缺）**：全库 65 条 `target=location` 的关系分布在 60 个对象，**0 条**声明 `target_constraint`；60 个对象全部是 N:1 关系但仅靠描述/服务层/零散守卫约束角色。典型：
- 强角色：`item_listing.location_id`（必须 store）、`store_profile.location_id`（必须 store）、`customer_consignment_site.location_id`（必须 site）、`work_area.warehouse_id`/`location_format.warehouse_id`（必须 warehouse）、`vendor_account.default_outsourcing_location_id`（必须 supplier_site）、`inspection_plan.supplier_site_id`；
- 角色组合：`delivery_slot.location_id`（门店/配送中心 → warehouse_role in [store,dc]）、`sales_order_line/schedule` + `sales_quotation_line.plant_location_id`（发货点 → warehouse_role=plant）、`channel_shop.default_location_id/default_return_location_id`（发货仓/退货仓 → location_type=warehouse）；
- 库存节点：`inventory_*`、`handling_unit`、`consignment_consumption_line`、`receipt_line.putaway_location_id`、`serial_number.current_location_id`、`serial_transaction.from/to`、`transfer_order.from/to`、`sourcing_rule_*`、`work_area_location.location_id` 等（仓库/区域/库位或含 site/供应商地点/在途）；
- 收货地点：`purchase_order/_line/_schedule`、`receipt`、`requisition/_line`、`service_request_line` 的 `deliver_to_location_id`；
- 工作地点：`employee/resource/resource_group/resource_rate/assignment/engagement` 的 `location_id`；
- 树自引用：`location.parent_id` 不能静态只写一种类型，必须配合父子类型矩阵。

**发现 L-02（父规格示例错误）**：父规格 MD-LOC-01 示例写 `target_constraint: {field: location_type, values: [warehouse, store]}`；本平台 `store` 不是 `location_type` 枚举值，而是 `warehouse_role='store'`（且守卫强制 `warehouse_role` 仅 `location_type='warehouse'` 可填）。若照抄会把 store 约束变成永不命中（或校验报非法枚举）。本规格修正：门店约束写 `{field: warehouse_role, value: store}`；门店/DC 写 `{field: warehouse_role, values: [store, dc]}`；泛仓/库位写 `location_type` 值集。

**发现 L-02a（store 建模是平台决策，非普适真理）**：头部产品对标（见研究文档）显示：Oracle RMS 的 Location 明确二选一 Store/Warehouse（store 做销售/盘点，warehouse 做存储/越库，互不隶属）；SAP Retail 中 store/DC 都是 site/plant，storage location 是 plant 下的库存细分；Shopify 的 Location 统一但显式区分 retail store/warehouse/popup/dropshipper；只有 Microsoft D365 Commerce 强制每个 channel/store 关联一个 warehouse 并支持 1:1 映射（Store=Yes），与本平台 `location_type='warehouse'+warehouse_role='store'` 最接近。因此本平台 S1 属于 D365 式「统一库存映射」选择（为了门店可挂 zone/bin、统一库存台账与零 DDL 迁移），并非 store 天然等于 warehouse；若业务出现无库存门店/店仓分离，应按 D-IPL-16 三轴分离演进而不是继续叠加 warehouse 语义。

**发现 L-02b（角色/能力/拓扑三轴被合流）**：当前 `location_type` 同时承担三类语义——`warehouse/zone/bin/site` 是空间拓扑层级，`warehouse` 又隐含「可持库存、可挂库区/库位」的 WMS 能力，`supplier_site/transit` 是特殊角色；同时 `warehouse_role` 又把 store/dc/plant/storage 挂在 `location_type='warehouse'` 上。后果：①store 被迫是 warehouse 拓扑节点；②popup 等临时业态无角色值可表达，只能伪装 warehouse+store；③「有库存但不用库位」(bulk/yard) 与「无库存的纯销售门店」无法用能力区分；④「warehouse 角色」和「warehouse 能力/层级」混称。头部产品均把维度拆开：SAP 的 site/plant（store/DC）与 storage location（stock 细分）是不同对象；D365 的 channel/store 与 warehouse/site/aisle/inventory location 分属不同实体并显式映射（Warehouse.Store=Yes）；Odoo 的 `stock.warehouse` 配置、`stock.location` usage 与 POS/门店配置分离；Shopify 的 Location kind（store/warehouse/popup/dropshipper）与库存/库位能力（InventoryItem×Location、bins）分离。结论：三轴应分离（目标见 D-IPL-16）；P1 为保 DDL 零漂移不改物理列，只约束/文档化三轴语义并让后续 profile 可切换。

**发现 L-03（库位角色语义枚举缺口）**：现存 role 约束在描述/守卫/服务中各自实现（`work_area_warehouse_is_warehouse`、`location_format_warehouse_is_warehouse`、`location_class_requires_bin`、`customer_consignment_site` 守卫、`warehouse_role_requires_warehouse`、`omni_inventory_policy_channel_location` 等），无统一 profile 名；新增模块无批判据可依。`location.parent_id` 仅 W12 描述，无父子类型矩阵配置。

**发现 L-04（条件型角色）**：
- `inventory_issue_line.to_location_id`：`subcontract_issue` 时必填且必须 `location_type='supplier_site'`（R-OS-06），其他 issue 类型语义不同；静态约束会误伤其他场景；
- `fulfillment_order_line.location_id`：描述明示「单节点约束由服务层保证」；
- `equipment_installation.location_id`：仅 `site/zone` 且 `serials_allowed=true`；
- `store_profile/location_fulfillment_profile` 等存在跨字段/角色守卫。
现有 `target_constraint` 仅支持单字段 `{field,value|values}`，无法表达「源字段条件满足时才生效」及跨字段条件。

**发现 L-05（引用字段未建模）**：28 个 location 语义字段既无 relation 也无 `relation_exempt_reason`（不满足 MD-REL-05/REL-C-10 的覆盖要求），其中含：
- 真业务引用未声明：`assignment.location_id`、`engagement.location_id`、`attendance_group.work_location_id`、`external_worker.work_location_id`、`position.location_id`、`purchase_receipt_delivery.deliver_to_location_id`、`purchase_receipt_delivery_line.putaway_location_id`、`delivery.from/to/transit_location_id`、`delivery_ledger.putaway_location_id`、`purchase_receipt_delivery*`、`shipment_delivery.ship_from_location_id`、`sales_quotation_line.plant_location_id`、`rate_record.ship_to_location_id`、`inventory_issue_line.to_location_id`、`equipment_installation.location_id`、`case_line.location_id`、`warehouse_task.from/to`、`hu_transaction.from/to`、`asset_task.from/to`；
- 投影/快照：`equipment.location_id`（当前安装位置投影，只由安装服务回写）；`equipment.location_id`、`position.location_id`、`rate_record.ship_to_location_id` 仍挂通用基线豁免；
- 组织弱引用：`org.default_inventory_location_id`（默认库存过账库位，exception 理由为「库存域弱引用…」，需升级为可解析关系或带语义的显式弱引用/快照）；
- 考勤快照：`attendance_punch_record.work_location_id`（打卡时工作站点快照，只读）；
- 地点类型配置：`type_definition.transit_location_id`（inventory 模式虚拟在途库位）。

**发现 L-06（value_help 未对齐）**：52 个字段 `value_help.source.target_bo=location`，但候选过滤未与角色 profile 对齐；有些字段已声明 relation/target_constraint 后，候选面仍展示全部 location，造成「选择非法后提交被拒」体验与双口径风险。需统一 value_help 过滤与 profile 一致（单字段 eq 可沿用 filter；role 组合/条件角色需 profile 引用）。

**发现 L-07（地址边界）**：`location.address_id` 已建模 `location_to_address`（target=address），但仅描述「site 场地地址（非 site 类型留空）」，未见守卫/parity 强制 site；`party_address` 承担 party 地址角色，`address` 为共享地址库（只被引用，不承载用途/角色），符合 MD-LOC-02 目标；需补 location.address_id 的 site 限制守卫/parity，并持续禁止新地址表/地址列。

### 2.3 契约 / 门禁能力缺口

| 缺口 | 现状 | 细化要求 |
|---|---|---|
| 角色 profile 无单一真源 | target_constraint 直接内联枚举值，无注册表 | 新增 `meta/config/location_domain.yaml` `role_profiles`，lint 要求约束命中注册 profile |
| 条件约束无法表达 | target_constraint 单字段静态 | 扩展 target_constraint 可选 `when: {field, value|values}`（源字段条件） |
| item/product 边界无规则 | 无任何 lint 禁止 product 用于商品引用/交叉引用 | ITEM-BND-01..05 进新 pack |
| location 字段覆盖无门禁 | relation_contract 只覆盖 *_id + 豁免合规，业务对象普遍缺关系/豁免 | LOC-REL-02 扫描「location 语义字段」三选一强制覆盖 |
| location 无 parity 执行项 | 无角色一致率报告 | 新增 item_location parity entries（metadata 驱动） |
| 树父规则无配置 | 仅描述/W12 | hierarchy_parent_rules 配置 + 守卫 + 环检测 |
| 地址 site-only 无门禁 | 仅字段描述 | location.address_id site-only 守卫/parity |
| product 内部 hygiene | version_to_product 缺 source_field；product_code 无 snapshot_source；product aspects 重复 | ITEM-BND-02/05 修复 |

---

## 3. 决策记录（D-IPL）

- **D-IPL-01（CO-4 定案）**：采用 **方案 B+「产品线隔离」**：`item` 是物品/物料/商品唯一 canonical；`product` 保留为平台研发元模型「产品线」，与 item 分属不同有界上下文；不合并表、不建 `product↔item` 关系、不将 product 用作销售目录。早期 MD-ITEM-01 方案 A 前提与真实 schema 不符，予以纠偏并在父规格留注。
- **D-IPL-02（物品引用口径）**：交易、库存、采购、制造、零售、条码等业务引用物品只能使用 `item_id`（或 `item_listing.item_id`）；禁止新增 `product_id` 作为物品引用；禁止在 `product` 新增 uom/规格/条码/税分类等物品主数据字段。
- **D-IPL-03（产品线入向白名单）**：`target=product` 的关系仅允许平台产品树（基线仅 `version.product_id`，修正 relation 元数据为 `source_field: product_id,target_field: id,application`）；平台对象 `product_code` 为产品线展示快照，逐字段声明 `snapshot_source`（object=product, field=code, via=product_code, sync=snapshot）；其他对象新增 target=product/product_code 关系一律 ERROR（白名单配置化，不写死 Python 对象清单）。
- **D-IPL-04（item 引用补齐）**：`item.variant_of_item_id` → `item`（application 自引用 N:1，用于变式来源，与 `variant_config_hash` 幂等键并存）；`item.purchase_uom_id` → `uom`（application，可空，语义空=使用 base_uom）；删除这两条通用基线豁免；不新增 DDL。
- **D-IPL-05（命名收敛）**：`product` 展示名保持「产品线」，`semantics.aliases` 移除裸「产品」「Product」，改为「产品线」「业务系统产品线」；描述/meaning 增加边界说明「平台研发产品线元模型，非可售物品/商品；物品见 item」；`item` 界面词允许 物料/物品/商品，技术标识只允许 item/items（新表/新列禁用 product 指代物品）。
- **D-IPL-06（location 多态类型判定）**：location 多态 = 同表子类型/角色多态，通过 `target_constraint`（字段+允许值/值集）表达，**不引入 discriminator、不拆表、不建伪 FK**；与 org 的双目标表多态（`discriminator` + 双目标）区分。角色约束优先使用语义最窄字段：
  1. 门店/仓库角色：`warehouse_role`（`store`、`store_dc=[store,dc]`、`plant`）；说明：这是本平台 S1 决策（store-as-warehouse，D365 式 1:1 映射）下的约束形状，不是行业普适建模；由 `location_domain.yaml` profile 间接引用，禁止代码硬编码 store=warehouse 特判（见 D-IPL-15）；
  2. 泛仓库：`location_type=warehouse`（含 store/dc/plant/storage 各角色）；
  3. 库位/库区：`location_type` 值集（`bin`、`zone/bin`、`warehouse/zone/bin`、含 site 的 `stock_tree`）；
  4. 特殊位置：`site`、`site_or_zone`、`supplier_site`、`transit`；
  5. 工作地点：`workplace=[site,warehouse]`；
  6. 收货目的地：`delivery_destination=[site,warehouse]`。
  依据 MD-30 守卫 `warehouse_role_requires_warehouse` 保证 warehouse_role 仅出现在 warehouse 类型，故 `warehouse_role` 约束等价于「warehouse 且角色」；同时以 parity 保证存量无违规。
- **D-IPL-07（profile 单一真源）**：新增 `meta/config/location_domain.yaml`：
  - `role_profiles`: profile 名 → `{field, values}`（含 store/store_dc/plant/warehouse/stock_node/stock_tree/site/site_or_zone/workplace/delivery_destination/supplier_site/transit/tree_parent/serial_tracked 等）；
  - `role_aliases`?: 不再引入同义别名（每个 profile 唯一规范名）；
  - `hierarchy_parent_rules`: 子类型 → 允许父类型集合（site 必须无父；warehouse 父可为 site/warehouse；zone 父可为 warehouse/zone；bin 父可为 zone/warehouse；supplier_site 父可为 site 或空；transit 无父；禁止环/自引用；以守卫+parity 落地，具体矩阵由领域 owner 复核）；
  - `condition_profiles` / `field_profiles` 不写对象清单；schema 内 `target_constraint` 内联必须等于某注册 profile（按 field+values 精确匹配；集合顺序无关），lint 不维护对象/字段白名单。
  - 角色 profile 与 location 字段 enum 双向校验（field 存在、values ⊆ enum/policy；禁止 `store` 进 `location_type`）。
- **D-IPL-08（target_constraint 扩展 `when`）**：为处理条件型/跨字段角色，`target_constraint` 增加可选 `when: {field: <source 字段>, value|values: ...}`（仅源对象字段、值域校验、与 relation 组合 AND）。语义：
  - relation 命中断言（源数据 `when.field` ∈ when values）时，必须满足 target_constraint；
  - `when` 不命中时该约束不生效（不阻断源场景）；`when` 不生成 DDL/FK；
  - 守卫 `relation_target_exists` 读取 `when`；schema 生成器忽略 discriminator/when；声明/图/覆盖校验同口径。
  - 基线用例：`inventory_issue_line.to_location_id` → `target_constraint {field: location_type, value: supplier_site, when: {field: issue_type, value: subcontract_issue}}`；`fulfillment_order_line.location_id` 单节点约束通过 `condition_profiles`/声明式守卫（`location_role_condition`）声明，不留在服务层隐式口径。
- **D-IPL-09（location 引用字段三选一）**：所有 location 语义字段（`value_help.target_bo=location` 或命名匹配 `*_location_id/*_store_id/*_warehouse_id` 或 relation target=location）必须：
  1. 建模关系（application，target=location + 命中 role profile 的 target_constraint）；或
  2. 声明 `snapshot_source` + 具体 `relation_exempt_*`（owner/expiry/非通用理由）；或
  3. 投影字段声明 `projection_source` + deprecated/只读守卫，且 canonical 对象声明 `write_owners`。
  组织/主数据对象继续禁止通用基线理由「存量主数据引用字段未建模关系…」；28 个存量字段按附录 C 分类收口。
- **D-IPL-10（value_help 候选面与 profile 同源）**：已声明角色 profile 的 location 字段，其 `value_help` 过滤必须与 profile 一致：
  - 单字段 profile（location_type 或 warehouse_role 单值/值集）→ `value_help.source.filter` 同字段同值/IN（沿用现有能力）；
  - 多条件/条件角色（如 site+serials_allowed、when 条件）→ value_help 引用 profile 名（`source.profile: <name>`）由 provider 解析；缺失/不一致 LOC-REL-06 ERROR（值集比较统一 canonical 化）。
- **D-IPL-11（父树规则）**：`location.parent_id` 的 `target_constraint` 使用 `tree_parent` profile（`location_type ∈ [site,warehouse,zone]`）；父子类型兼容与禁环由 `hierarchy_parent_rules` + 声明式守卫（`location_hierarchy_parent`）主导；`parent_id` 仅在目标为树上层类型时生效。
- **D-IPL-12（地址边界）**：`address` 仅共享地址库；`party_address` 仅 party 地址角色；`location.address_id` 仅允许 `location_type='site'`（字段语义 catch-all，守卫 `location_address_site_only` + parity）；禁止新增 `*_address_text/*_city/*_country` 等第三套地址列/表；party（客户/供应商/员工等）地址只能经 `party_address`。
- **D-IPL-13（门禁位置）**：新增 `item_location` pack（`meta/core/item_location_contract.py` 单一实现 + 对应规则元数据），不与 org pack 混合；`ssot_lint` full/fast 一致执行；新增 `item_location_parity` 检查；`metadata_model_lint` 不重复实现规则，仅复用同一函数或保持独立 pack，禁止双份逻辑。
- **D-IPL-14（DDL 稳定）**：所有变更均为元数据/配置/守卫/parity/测试；不新增/删除列与 FK；`schema_generator` 对 `target_constraint.when`/`discriminator` 均不生成 DDL；生成物（legacy_registry、masterdata_registry、规则目录、字段矩阵等）必须由生成器重生并通过 artifact 检查。
- **D-IPL-15（store 建模决策与演进）**：
  - **S1（当前实施口径，已选定）**：沿用本平台现状 `location_type='warehouse' + warehouse_role='store'` 表示门店仓（等价于 D365 Commerce channel/store 与 warehouse 的 1:1 映射）。理由：门店可挂 zone/bin 参与统一库存树/台账/分配/履约；现有 `warehouse_role_requires_warehouse`、`store_profile`、`item_listing` 与 65 条关系全部按此建立，零 DDL 迁移成本最低。
  - **S1 边界**：不得将 S1 写成「所有行业 store 都有 warehouse」的普适规则；所有强门店约束只能引用 `role_profiles.store`，不得在守卫/parity/lint 中绕过 profile 直接判断 `location_type='warehouse'`+`warehouse_role='store'`；`store_dc` 仅用于允许门店或配送中心的场景（如 delivery_slot），不得替代强门店 profile；门店仓必须可与 DC/工厂仓区分（warehouse_role 枚举 + 报表/UI 可识别）。
  - **S2（演进，暂不实施，按 D-IPL-16 三轴分离执行；原「仅新增 location_type='store'」草案作废）**：若出现「门店不存库存/纯销售渠道」「门店销售与后仓独立（店仓分离）」「门店不得作为 warehouse 级库存过账节点」「popup 等多业态需独立表达」等明确需求：按 D-IPL-16 一次性分离 role / capability / topology（新增 `location_role` 与库存能力 `stock_managed`/`bin_managed` 配置，拓扑层级独立；popup 为独立角色；store/popup 可无 stock 或启用 bins；不再把 store/popup 塞入 warehouse 拓扑）。届时迁移存量 `warehouse_role` → role、`location_type=warehouse` → facility + 默认能力、`zone/bin` → 拓扑节点；`role_profiles.store`/`store_profile`/`item_listing` 等由 store role 约束，库存/库位类约束改为 capability profile。触发条件未出现前不做 S2，避免破坏统一库存模型与现有数据。
- **D-IPL-16（role / capability / topology 三轴分离）**：
  - **原则**：location 的三个维度必须概念正交，不得用一个字段/一个枚举值互相强制：
    1. **业务角色 role（是什么）**：store、popup、warehouse、dc、plant、site、supplier_site、transit、virtual 等业态/身份；
    2. **库存/WMS 能力 capability（能做什么）**：`stock_managed`（是否持库存/过账）、`bin_managed`（是否启用 zone/bin 库位管理）、`sellable`/`fulfillable`/`receiveable`/`allow_negative_stock` 等行为配置；默认可按角色模板派生，但可独立覆盖；
    3. **空间拓扑 topology（摆在哪层）**：node_level∈{site, facility, zone, bin} 或等价 parent 树层级；warehouse 不是拓扑层，而是 facility 级角色的一种；store/popup 同为 facility 级角色，可 bin_managed 也可无 bin；供应商地点/在途是外部/虚拟角色节点，不应混作空间层级。
  - **头部产品依据**：SAP site/plant（store/DC 角色）vs storage location（库存细分能力）分对象；D365 channel/store（角色）vs warehouse/site/aisle/inventory location（库存设施与能力）分实体并显式 1:1 映射（Warehouse.Store=Yes）；Odoo stock.warehouse 配置 vs stock.location usage vs POS 门店配置分离；Shopify location kind vs inventory/bins 能力分离。详见研究文档 §3.4。
  - **P1 兼容映射（S1，不改 DDL）**：
    - `location_type='warehouse'` 在 P1 语义 = 「facility 级且可承载库存结构的节点（拓扑+能力载体）」，**不得**解释为业务角色“仓库/门店”；`warehouse_role` 才是业务角色（store/dc/plant/storage）；
    - `location_type=zone/bin` 是拓扑/库位能力层；`site` 是拓扑场地；`supplier_site/transit` 是特殊角色/能力节点；
    - `location_domain.yaml` 的 profile 按语义分类标注：**role profile**（store/store_dc/plant/site/supplier_site/transit）、**capability profile**（stock_node/stock_tree/bin/zone_bin/stock_managed?）、**usage/topology profile**（workplace/delivery_destination/tree_parent/serial_tracked）。P1 YAML 暂保留统一 `role_profiles` 键只为兼容最小改动，但 lint/守卫/文档必须按类别引用，禁止把 capability 约束当 role 约束（D-IPL-07 注释）；
    - 缺口登记：popup 等业态暂无角色值（当前只能映射视为 warehouse_role=store 的临时门店仓；强需求触发 S2）；「无库存门店/无 bin 仓库」在 P1 无法表达（触发 S2）；`warehouse_role_requires_warehouse` 是 S1 兼容守卫，S2 时随角色分离移除/重写。
  - **S2/S3 目标（单独立迁移规格）**：新增 role（`location_role` 或角色主数据/配置）与 capability 配置（`stock_managed`/`bin_managed` 等，建议走声明式 capability profile 而非散落布尔列），拓扑 `node_level`/parent 规则独立；store/popup 作为 role 约束，库存操作按 capability 约束，库位父子按 topology 约束；不再要求 store 具 warehouse 类型。P1 的 `location_domain.yaml` profile 抽象就是为这次切换预留的单一改动点。触发条件出现前不实施 S2/S3。

---

## 4. 契约与规则设计

### 4.1 配置结构（`meta/config/location_domain.yaml` 草案）

```yaml
version: 1
role_profiles:
  site: {field: location_type, values: [site]}
  warehouse: {field: location_type, values: [warehouse]}
  stock_node: {field: location_type, values: [warehouse, zone, bin]}
  stock_tree: {field: location_type, values: [site, warehouse, zone, bin]}
  bin: {field: location_type, values: [bin]}
  zone_bin: {field: location_type, values: [zone, bin]}
  store: {field: warehouse_role, values: [store]}
  store_dc: {field: warehouse_role, values: [store, dc]}
  plant: {field: warehouse_role, values: [plant]}
  site_or_zone: {field: location_type, values: [site, zone]}
  workplace: {field: location_type, values: [site, warehouse]}
  delivery_destination: {field: location_type, values: [site, warehouse]}
  supplier_site: {field: location_type, values: [supplier_site]}
  transit: {field: location_type, values: [transit]}
  tree_parent: {field: location_type, values: [site, warehouse, zone]}
  serial_tracked: {field: location_type, values: [site, warehouse, zone, bin, supplier_site, transit]}
hierarchy_parent_rules:
  site: []
  warehouse: [site, warehouse]
  zone: [warehouse, zone]
  bin: [zone, warehouse]
  supplier_site: [site]
  transit: []
  forbid_cycles: true
  forbid_self: true
conditional_guard_profiles:
  fulfillment_single_node:
    guard: location_role_condition
    field: location_id
    note: 履约节点同单唯一性（服务/守卫共用配置）
```

> 说明：profile 定义的是「约束形状（field+values）」的注册表，不枚举对象/字段；单个 relation 用 `target_constraint` 内联内容匹配 profile。集合比较按 enum canonical 值无序比较；`values` 必须按 `location_type` / `warehouse_role` 字段的实际枚举校验（`store` 只能出现在 `warehouse_role` profile）。
>
> **三轴分类（D-IPL-16）**：P1 草案为兼容沿用 `role_profiles` 一个键，但实现/评审须按语义分为：
> - **role profile**（业务角色）：`store`、`store_dc`、`plant`、`site`、`supplier_site`、`transit`；
> - **capability profile**（库存/WMS 能力）：`stock_node`、`stock_tree`、`bin`、`zone_bin`（S2 另行引入 `stock_managed`/`bin_managed` 能力维度）；
> - **usage/topology profile**（用途/拓扑）：`warehouse`（S1 仅表示可库存 facility 载体，非 role）、`workplace`、`delivery_destination`、`tree_parent`、`serial_tracked`。
> 禁止把 `warehouse`（facility 能力载体）当仓库角色；仓库角色在 S1 为 `warehouse_role=storage`（空值亦按 storage 读）；store/popup 角色不从 `location_type` 推断。

### 4.2 ITEM-BND 规则（物品/产品边界）

| 规则 | 级别 | 要求 | 违例示例 |
|---|---|---|---|
| **ITEM-BND-01** | ERROR | item 是物品唯一 canonical；禁止新增/保留与 items 平行的物品主数据表/对象（含物品身份、uom、规格、条码、税分类、变体键且无 item 关系）；新表名/字段名用 product 指代物品一律拒绝 | 新对象 `retail_product` 无 item 引用；`sales_order_line.product_id` 指向 product 当货物 |
| **ITEM-BND-02** | ERROR | `target=product` 的关系必须命中 `product_boundary.yaml` 的 `allowed_inbound`（基线仅 `version.product_id`）；平台树外对象新增 target=product / product_code 引用报错；平台对象 `product_code` 字段必须声明 `snapshot_source` | `inventory_balance` 加 `product_id → product`；`customer.product_id` |
| **ITEM-BND-03** | ERROR | 禁止 `item` 与 `product` 互加跨界引用字段（`product.item_id` / `item.product_id` / 业务对象同时挂两者作为并列物品引用） | `product.yaml` 增 `item_id`；`sales_order_line` 同时 Product/Item |
| **ITEM-BND-04** | ERROR | item 自身引用完整性：`variant_of_item_id` → item、`purchase_uom_id` → uom 必须有 application 关系；item 相关字段不得使用通用基线豁免；`item_listing.location_id` 必须命中 store profile | 两字段仍挂通用豁免；item_listing 约束写 `location_type=store` |
| **ITEM-BND-05** | WARN/ERROR | 命名与语义边界：`product` 展示名=产品线，aliases 不得含裸「产品」/“Product”；双份 `aspects` 禁止；description/meaning 必须声明「非可售物品，物品见 item」；item 展示词含物料/物品/商品但技术标识禁用 product | product aliases 仍含裸「产品」 |

### 4.3 LOC-REL 规则（多态 location）

| 规则 | 级别 | 要求 | 违例示例 |
|---|---|---|---|
| **LOC-REL-01** | ERROR | 所有持久化 `target=location` 关系必须声明 `target_constraint`，其 `{field, value/values[,when]}` 必须精确匹配 `location_domain.yaml` 注册的 role profile（field 存在于 location、values ⊆ 字段枚举、store 不得作为 location_type）；不得用无约束/非法约束/自造值域 | 65 条中任意缺约束；`location_type=[warehouse,store]`；`warehouse_role` 值 `store_dc` 不在枚举 |
| **LOC-REL-02** | ERROR | 所有 location 语义字段三选一：关系（且约束合规）/ `snapshot_source`+精确豁免 / `projection_source`+只读声明；禁止通用基线理由；28 个缺口全部覆盖 | `assignment.location_id` 无关系无豁免；`equipment.location_id` 挂通用豁免 |
| **LOC-REL-03** | ERROR | 角色语义强约束与 parity 一致：store 类字段（item_listing/store_profile/store_* / member_* / promotion_scope / item_barcode）用 store profile；门店/DC 用 store_dc；plant 用 plant；warehouse 类用 warehouse；supplier_site/transit/site 各用对应 profile；禁止用更宽 profile 代替强角色 | item_listing 用 warehouse（放过非门店仓）；store_profile 用 stock_node |
| **LOC-REL-04** | ERROR | 父树 `parent_id` 使用 tree_parent profile；父子类型必须满足 `hierarchy_parent_rules`；禁止 self/环；bin/transit/supplier_site 不得作为父类型；违反由声明式守卫 `location_hierarchy_parent` 强制 | bin.parent_id=bin；两节点互指成环；parent=transit |
| **LOC-REL-05** | ERROR | 条件型角色必须用 `target_constraint.when` 或 `conditional_guard_profiles` 显式声明并由守卫执行；禁止仅服务层隐含约束；`when` 字段/值域校验、命中时强制执行、不命中跳过；`inventory_issue_line.to_location_id`、`fulfillment_order_line.location_id`、`equipment_installation` 可审计 | 条件字段只有中文描述无 when/守卫；when 引用不存在字段 |
| **LOC-REL-06** | ERROR | value_help 与地址边界：location 字段 value_help 过滤必须与目标 profile 一致（单字段 filter 或 profile 引用）；`location.address_id` 仅 `location_type=site` 可填；禁止新增第三套地址表/列；location_to_address 关系保持 target=address | value_help 无过滤/过滤与 profile 不同；非 site 写 address_id；新表 `location_address` |

> 规则实现要求：LOC/ITEM 规则为泛化元数据扫描（字段/关系/配置驱动），不得在 Python 中维护对象/字段/查询硬编码白名单；允许的唯一白名单是配置元数据（带 owner/expiry）。`metadata_model_lint` org pack 不重复实现同规则（避免双口径）。

### 4.4 元数据契约变更

1. `target_constraint` 允许键扩展：`field` / `value` / `values` / `when`；`when` 结构 `{field, value|values}`，`field` 必须在源对象字段存在，值域校验源字段 enum；`when` 与 `field` 互斥或允许同字段？规定 `when.field` 与约束 `field` 可不同（条件字段与目标字段），禁止空。
2. `relation_contract`：本地结构/枚举校验、图校验重复约束互斥、覆盖分析仍按 source_field；`when` 不改变覆盖；`resolve_enforcement` 约束关系仍缺省 application（要求新增约束显式写 enforcement: database 才保 FK，沿用 ORG 规则）。
3. `guard_registry.relation_target_exists`：解析 target_constraint（单字段/值集/`when`），`when` 不命中直接 pass；命中则按字段+值校验目标存在；DB/SQLite/API 数据源一致；约束字段值使用参数化；
4. `declarative_guard_interceptor` 自动绑定 location 关系守卫（application enforce）；新增 `location_hierarchy_parent`、`location_address_site_only`、`location_role_condition` 守卫注册并和 `guards` 声明绑定。
5. `schema_generator`：忽略 `when`/`discriminator`，不生成 DDL；`sync_schema` 快照 0 漂移。
6. 生成物：`masterdata_registry.json`、规则目录、字段矩阵等由工具重生；`docs/specs/INDEX.md` 由 hook 同步。

---

## 5. 实施任务

### P0：契约与门禁基线

1. **P0-1 location_domain.yaml + 加载校验**：新增 `meta/core/location_domain.py`（加载/校验 role_profiles、hierarchy_parent_rules、枚举双向校验，导出 profile 查询），`meta/config/location_domain.yaml` 落地；缺 profile/非法值/枚举不一致报错。
2. **P0-2 target_constraint.when 契约**：`models.py`/`yaml_loader.py`（MetaRelation 加 constraint 内 when 透传）/`declaration_schema.py`（已知键与结构、consumers）/`relation_contract.py`（本地+图+值域校验）/`guard_registry.py`（守卫执行 when）/`schema_generator.py`（忽略不生成 DDL）/声明门禁测试。
3. **P0-3 item_product_boundary.yaml**：新增配置（`allowed_inbound` 白名单、平台快照字段策略、命名/别名规则、禁用引用方向）；`meta/core/item_location_contract.py` 实现 ITEM-BND-01..05 与 LOC-REL-01..06（纯元数据扫描），统一 issue 结构（rule/code/severity/object/field/relation/path/message/hint）。
4. **P0-4 门禁接线**：新 pack `item_location` 注册 ssot_lint（full/fast 同口径），规则元数据入 `RULE_META`；`item_location_parity` 检查读 schema `parity_registry` 输出稳定字段（executed/database/results/skipped/errors/warnings）；规则目录 artifact 重生；单测 + 故障注入。

### P1：schema 实施（物品/产品 + location）

1. **P1-1 product 边界清理**：
   - `product.yaml`：aliases 去除裸「产品」/“Product”，description/meaning 增加边界说明；合并重复 `aspects`（保留 audit/naming/owner 中实际需要项，修复 owner_aspect 覆盖问题）；
   - `version.yaml`：`version_to_product` 关系补 `source_field: product_id`、`target_field: id`、`enforcement: application`（保持无 DDL）；
   - `business_object/domain/relationship/service_module/sub_domain/version` 的 `product_code` 补 `snapshot_source {object: product, field: code, via: product_code, sync: snapshot}`；
   - 核验无任何业务/交易/库存对象以 product_id 指代物品（扫描应为 0；若发现例外按 ITEM-BND-02 纠正）。
2. **P1-2 item 引用补齐**：
   - `items.yaml`：`variant_of_item_id` → `item`（application，自引用 N:1，target_constraint 无）；`purchase_uom_id` → `uom`（application，N:1）；删除两条通用基线豁免；必要时补 write_owners/semantics；保持既有 DB FK 不变（如涉及显式 database 需保持 DDL 零漂移，扫描确认无 FK 则 application）。
3. **P1-3 65 条 location 关系补约束**：
   - 按附录 B 分组为每条关系写 `target_constraint`（引用 role profile 形状），`enforcement: application` 保持（现有 DB FK 如有需显式保留 database 并在文档记录 DDL 不变）；
   - 强角色（item_listing/store_profile/store_* 等）逐条核对 store profile；`delivery_slot` store_dc；`plant_location_id` plant；supplier_site/transit/site/stock_node/stock_tree/workplace/delivery_destination 按附录 B；
   - `location_to_parent` 使用 tree_parent profile + 守卫 `location_hierarchy_parent`。
4. **P1-4 28 个缺口字段收口**（按附录 C）：
   - 真业务引用补 application 关系 + profile（如 assignment/engagement/position/external_worker/attendance_group work_location、purchase_receipt_delivery*、delivery*、delivery_ledger、hu_transaction、warehouse_task、case_line、shipment_delivery、sales_quotation_line、rate_record、equipment_installation、inventory_issue_line.to_location_id、type_definition.transit_location_id）；
   - 快照（attendance_punch_record.work_location_id、asset_task.from/to_location_id、retail_return.original_store_id 如需快照化）补 `snapshot_source` + 精确豁免；
   - 投影 `equipment.location_id` 补 `projection_source`（canonical equipment_installation.location_id，writer EquipmentService，mode projection）并在 UI 只读；不再挂通用豁免；
   - 组织弱引用 `org.default_inventory_location_id` 升级为 application 关系（profile stock_node 或按语义确认）+ 精确说明/豁免；
   - 条件角色：`inventory_issue_line.to_location_id` 加 `when: {field: issue_type, value: subcontract_issue}`；`fulfillment_order_line.location_id` 以 `location_role_condition` 守卫声明单节点约束；`equipment_installation.location_id` profile site_or_zone + `serials_allowed` 守卫条件。
5. **P1-5 value_help 与地址边界**：
   - 52 个 value_help target=location 字段：已补 relation 的字段将 value_help filter 对齐 target_constraint/profile；多条件/条件角色引入 `source.profile` 解析；无关系的快照/投影字段按语义过滤；
   - `location.address_id` 增语义（仅 site）与守卫 `location_address_site_only`；审计现有可能绕过；禁止新增第三套地址列/表。
6. **P1-6 parity 元数据项**（P2-4 口径延续）：在 schema `parity_registry` 增补：
   - item_listing 可售门店必须 warehouse_role=store；store_profile location 必须 store；store_* 门店类一致率；
   - work_area/location_format 必须 warehouse；customer_consignment 必须 site；supplier_site 类必须 supplier_site；plant_location 必须 plant；
   - location.parent 类型合法 && 无环；`location.address_id` 非 site 必须为空；
   - product 入向引用白名单（非 version 的 target=product 计 0）；业务对象 product_id 计 0；item 交叉 product_id 计 0；
   - `threshold: 0`、error/warn 按业务；SQL 走 schema 元数据，不在 lint 硬编码。

### P2：收口与回归

1. **P2-1** 清理残留重复实现：将 `location_format_warehouse_is_warehouse`、`work_area_warehouse_is_warehouse` 等与 relation_target_exists 重复的临时判断收敛到统一元数据/守卫（保留必要跨字段规则，引用同一 profile 配置），确保服务层无非元数据隐藏约束。
2. **P2-2** 历史估算/报表/前端文案同步：产品线页面/下拉不再出现裸「产品」歧义（或加边界说明）；location 选择器按角色 profile 过滤；`item_listing` 门店选择、`plant_location` 发货点选择、`supplier_site` 选择均显示/过滤一致。
3. **P2-3** 回归与故障注入：参考 §7 矩阵逐条构造，新增测试文件 `meta/tests/declaration/test_item_location_alignment.py`；现有 relation/metadata/ssot/org 测试不得回归；`ssot_lint` full/fast、declaration_gate、metadata_model_lint、masterdata_relation_lint、sync_schema snapshot、legacy_registry、artifact 检查全绿。
4. **P2-4** 文档收口：更新父规格 MD-ITEM-01 纠偏注（链接本规格）与 P1-2 状态；docs/specs INDEX 由 hook 生成；清理临时脚本。

---

## 6. DDL / 兼容性 / 生成物

1. **DDL 零变更**：新增/修改均为 relation 元数据、target_constraint、when、snapshot_source、projection_source、guards、parity_registry、config 与测试；不新增列/表/FK；若存量条款为 database FK（如可能已存在）必须显式 `enforcement: database`，不改 DDL；`sync_schema --check --against snapshot --tracked-only` 必须 0 漂移。
2. **写入兼容**：应用层校验先以守卫/服务并行校验方式上线；已有数据可能不满足新 profile 的边界（如历史 location 角色/门店字段异常）必须先用 parity 报告（warn/error 阈值可配置），回填/纠偏后再切 error；禁止静默改数据。
3. **接口兼容**：不改变已有 API 路径/字段；仅新增元数据与校验错误；`target_constraint.when` 对旧 schema 无影响（缺省不存在 = 总是生效）。
4. **ID/引用兼容**：item/product 不做 ID 迁移；`product` 保持 id/table/API 路径不变，仅语义/别名/描述/边界约束收紧；`version.product_id` 仅修正 relation 元数据不改变字段值。
5. **生成物**：`legacy_registry.json`、`masterdata_registry.json`、规则/字段矩阵、`docs/specs/INDEX.md` 由生成器/hook 更新；禁止手改生成文件；提交前所有 `--check` 通过。

---

## 7. 故障注入与测试矩阵

| # | 注入场景 | 期望规则/行为 |
|---|---|---|
| 1 | 业务对象（如 `inventory_balance`）新增 `product_id` 关系 target=product | ITEM-BND-02 ERROR（非白名单入向） |
| 2 | `product` 新增 `item_id` 或 `item` 新增 `product_id` | ITEM-BND-03 ERROR（跨界引用禁止） |
| 3 | 新建 `retail_product` 含 uom/条码/税分类但无 item 关系 | ITEM-BND-01 ERROR（并行物品主数据） |
| 4 | `items.variant_of_item_id`/`purchase_uom_id` 挂通用基线豁免或删关系 | ITEM-BND-04 ERROR；关系补齐后通过 |
| 5 | `product.semantics.aliases` 含裸「产品」或重复 `aspects` | ITEM-BND-05 ERROR/WARN |
| 6 | 任意 target=location 关系删掉 target_constraint | LOC-REL-01 ERROR |
| 7 | 约束写 `location_type: [warehouse, store]` 或 values 不在枚举 | LOC-REL-01 ERROR（store 必须是 warehouse_role） |
| 8 | `item_listing.location_id` 用 `warehouse` profile 替代 `store` | LOC-REL-03 ERROR（强角色降宽） |
| 9 | `assignment.location_id` 无关系且无豁免；`equipment.location_id` 挂通用豁免 | LOC-REL-02 ERROR |
| 10 | `inventory_issue_line.to_location_id` 只有描述无 when/守卫；when 引用不存在字段 | LOC-REL-05 ERROR |
| 11 | `location.parent_id` 指向 bin/self/成环；父子类型矩阵外 | LOC-REL-04 ERROR（守卫 reject） |
| 12 | store 角色提交 location_type=warehouse & warehouse_role=storage 到 item_listing | 守卫 `relation_target_exists` 按 target_constraint（warehouse_role=store）拒绝；parity 注入阈值越界使 ssot_lint 失败 |
| 13 | location 字段 value_help 无过滤/过滤与 profile 不一致；非 site 写 address_id | LOC-REL-06 ERROR；守卫 `location_address_site_only` 拒绝 |
| 14 | 平台对象 `product_code` 未声明 snapshot_source；version_to_product 缺 source_field | ITEM-BND-02 ERROR/元数据校验失败 |
| 15 | 合成新对象/新字段（未列入代码清单）带 location 语义未建模/带 product 引用 | 泛化扫描自动检出（LOC-REL-02 / ITEM-BND-02），验证无硬编码清单 |
| 16 | parity 执行器：schema `parity_registry` 注入阈值越界 SQL / metadata 缺 owner / 非 SELECT | execute_parity 返回 errors / skipped；ssot_lint item_location_parity 失败或稳定跳过；稳定 JSON 字段 |
| 17 | DDL/生成物：全量修改后 sync_schema snapshot、legacy_registry、artifact checks | 0 漂移、全部 --check 通过 |

---

## 8. 验收标准

```text
python -m meta.tools.ssot_lint --json                  # 全绿，含 item_location pack 与 item_location_parity
python -m meta.tools.ssot_lint --fast --json           # 与 full 口径一致
python -m meta.tools.declaration_gate --json           # exit 0
python -m meta.tools.metadata_model_lint --json        # 原有 org pack 绿
python -m meta.tools.masterdata_relation_lint --json   # exit 0
python -m meta.tools.sync_schema --check --against snapshot --tracked-only  # 0 漂移
python -m meta.tools.legacy_registry --check           # OK
python d:\filework\test.py --root <worktree> --file meta/tests/declaration/test_item_location_alignment.py
```

另需满足：
- 65/65 location 关系均带合法 profile 约束；28/28 缺口字段三选一覆盖；强角色/条件角色/父树/地址规则均有守卫或 parity 可证；
- item/product 无交叉引用；product 入向仅平台树白名单；item 两项通用豁免归零；
- 泛化扫描测试（合成未列入代码的对象/字段）全部检出；故障注入 17 项全部通过。

---

## 9. 行业口径校准（头部产品研究摘要）

> 完整对标、引用与原文摘录见 [research-item-product-location-head-products-2026-12-23.md](research-item-product-location-head-products-2026-12-23.md)。

### 9.1 物品/产品

| 头部产品 | 物品/产品分层 | 对本平台结论 |
|---|---|---|
| SAP S/4HANA Retail | Material（经典 ERP/S4）/ Article（Retail）是物料主数据；Plant（工厂/DC/门店 site）下细分 storage location；Product 多用于 PIM/营销 | 物品 canonical 唯一（item），不再造第二套可编辑物品主数据 |
| Oracle Retail RMS | 商品层级 Department→…→Style→Color→Size(SKU)，SKU 是库存/交易粒度 | 款式/型号层级不等于独立物品主数据；本平台变体用 `item.variant_of_item_id` |
| D365 SCM | Product master（维度/配置定义）→ Product variant（具体产品）→ Released product | 父级产品必须有商品定义/配置能力；本平台 `product` 仅是平台产品线，不具备该能力 |
| Shopify | Product（父/展示）→ Variant（1:1 InventoryItem/SKU）；InventoryLevel 按 Location | 展示/渠道售卖层 != 库存主数据；本平台用 `item_listing`，不是 product |
| Odoo | product.template → product.product（变体）；warehouse 包 location 树 | 模板/变体在业务商品域；不要与平台元模型 product 混用 |

**结论**：方案 B+（item canonical、product 平台产品线隔离、命名收敛、`version.product_id` 入向白名单、业务禁用 product_id 指代物品）得到头部产品分层实践支持；`product` 不改造为销售目录（早期方案 A 前提不成立）。

### 9.2 store / warehouse / location

| 头部产品 | Location 模型 | store 是否 warehouse |
|---|---|---|
| Oracle Retail RMS | Location 二选一 Store(S) / Warehouse(W)（另有 Finisher E）；Store 做销售/收货/盘点，Warehouse 做存储/越库（除销售/变价） | **否**，并列类型 |
| SAP S/4HANA Retail | Site（门店 store / DC，对应 plant）→ storage location 细分；store 与 DC 同级 site | **否（概念上）**，store 非必为 warehouse；storage location 是 plant 库存细分 |
| Microsoft D365 Commerce | 每个 channel/store 必须配置关联 Warehouse；warehouse site→aisle→inventory location；Warehouse 可设 Store=Yes；支持 store↔warehouse 1:1 映射 | **产品约束下映射**：store 有对应 warehouse 配置，但 store 仍是零售渠道属性（Store=Yes），是模式 B |
| Shopify | 统一 Location 实体，类型可为 retail store/warehouse/popup/dropshipper/app；InventoryItem×Location；location 下可建 bins | **否**，统一带类型 Location |
| Odoo | stock.warehouse 是配置（含默认 WH/Stock location 树）；stock.location 可分层；route 在 internal/external locations 间移动 | **否**，warehouse 是配置包裹 location 树 |

**结论**：
- 行业存在模式 A（store/warehouse 并列：Oracle/SAP/Shopify，概念分离）与模式 B（store 映射/配置为 warehouse：D365）两类；本平台 S1 `warehouse_role=store + location_type=warehouse` 属于 **D365 式模式 B**，是平台为统一库存树/台账的显式决策（D-IPL-15），不是行业必然。
- 角色/能力/拓扑三轴分离（D-IPL-16）：头部产品把业务角色（SAP site/plant store/DC、D365 channel/store、Shopify location kind）、库存/WMS 能力（SAP storage location、D365 warehouse/site/aisle/inventory location、Shopify inventory/bins、Odoo stock.location usage）与空间拓扑分开；本平台 S1 是零 DDL 合流映射，**不宜作为终态**。P1 用 profile 分类隔离（role/capability/topology），S2 按三轴分离迁移：store/popup 归 role，stock_managed/bin_managed 归 capability，node_level/parent 归 topology；不再用新增 `location_type='store'` 叠加角色语义。
- 规格要求：所有规则经 profile 间接引用并配置化（门店角色→role profile；库存节点/库位→capability profile；parent→topology）；若业务确认门店不应作为库存 warehouse 节点或出现 popup 等新业态，按 D-IPL-16 触发条件单独立迁移规格，不改 P1 DDL。
- 多态 location 用「显式 profile 分类 + target_constraint」与头部产品显式类型/能力/层级分离的做法一致；不拆表、不建伪 FK、不硬编码对象/字段。

---

## 10. 附录

### 附录 A：role profile 与取值来源

| profile | constraint | 适用语义 | 说明 |
|---|---|---|---|
| `site` | `{location_type: site}` | 场地、客户寄存现场、安装目标（与 zone 组合另见 site_or_zone） | site 根节点 |
| `warehouse` | `{location_type: warehouse}` | 泛仓库/门店/DC/工厂（含所有 warehouse_role） | 用于「门店/仓」「发货仓/退货仓」「仓库约束」 |
| `store` | `{warehouse_role: store}` | 门店仓（item_listing、store_profile、store_*、会员归属等） | S1 平台决策：store 映射为 warehouse_role=store（D365 式 1:1）；非行业普适，S2 演进见 D-IPL-15；规则只引用 profile，禁止硬编码 store=warehouse |
| `store_dc` | `{warehouse_role: [store, dc]}` | 门店或配送中心（delivery_slot） | 角色组合 |
| `plant` | `{warehouse_role: plant}` | 工厂发货点（sales_order_line/schedule、sales_quotation_line） | plant_location_id |
| `stock_node` | `{location_type: [warehouse, zone, bin]}` | 仓库及以下库存操作节点（库位/库区/仓） | 库存台账、库位操作、入库库位、调拨、来源位置 |
| `stock_tree` | `{location_type: [site, warehouse, zone, bin]}` | 允许站点级过账的库存树节点（inventory_transaction、sourcing_rule dest） | 不包含 supplier_site/transit |
| `site_or_zone` | `{location_type: [site, zone]}` | 设备安装位置（equipment_installation） | 另含 serials_allowed 条件守卫 |
| `workplace` | `{location_type: [site, warehouse]}` | 员工/资源/任职/考勤工作地点 | 岗位/人员工作地点 |
| `delivery_destination` | `{location_type: [site, warehouse]}` | 采购/领料/服务请求收货地点 | 收货目的地 |
| `supplier_site` | `{location_type: supplier_site}` | 供应商地点（检验计划、委外收货、委外发料 to_location） | 条件场景配 when |
| `transit` | `{location_type: transit}` | 虚拟在途库位（type_definition） | 不参与常规选择 |
| `tree_parent` | `{location_type: [site, warehouse, zone]}` | location.parent_id | 配合 hierarchy_parent_rules |
| `serial_tracked` | `{location_type: [site, warehouse, zone, bin, supplier_site, transit]}` | 序列号当前位置/流转位置 | 仅保证枚举合法（全位置可追踪） |
| `bin` / `zone_bin` | `{location_type: [bin]}` / `[zone, bin]` | 明确库位/库区场景（实施时按具体字段语义择一，能映射 stock_node 则优先 stock_node） | 保留 profile 以便强约束 |

> 注：上表 profile 名与字面值域最终以 `location_domain.yaml` 为准；`role_profiles` 与 location 字段枚举必须双向校验，新增 profile 必须同步 enum 变更评审。

### 附录 B：65 条 target=location 关系基线分组（实施时以 lint 输出全量核对）

- **store**（17）：`cash_drawer_session.store_id`、`item_barcode.location_id`、`item_listing.location_id`、`member_account.home_location_id`、`member_attribution.shop_id`、`promotion_scope.store_id`、`retail_return.store_id`、`retail_return.original_store_id`、`retail_transaction.store_id`、`store_calendar.store_id`、`store_cash_register.store_id`、`store_day_close.store_id`、`store_profile.location_id`、`store_receipt_note.store_id`、`store_shift.store_id`、`store_stock_clearance.store_id`、`fulfillment_pickup.pickup_location_id`
- **store_dc**（1）：`delivery_slot.location_id`
- **plant**（2）：`sales_order_line.plant_location_id`、`sales_order_schedule.plant_location_id`（`sales_quotation_line.plant_location_id` 无关系基线，见附录 C）
- **warehouse**（8）：`channel_shop.default_location_id`、`channel_shop.default_return_location_id`、`inventory_policy.location_id`、`location_format.warehouse_id`、`location_fulfillment_profile.location_id`、`location_fulfillment_profile.return_to_location_id`、`work_area.warehouse_id`、`fulfillment_order_line.location_id`（+ 单节点守卫）
- **site**（1）：`customer_consignment_site.location_id`
- **supplier_site**（2）：`inspection_plan.supplier_site_id`、`vendor_account.default_outsourcing_location_id`
- **workplace**（4）：`employee.location_id`、`resource.location_id`、`resource_group.location_id`、`resource_rate.location_id`
- **delivery_destination**（7）：`purchase_order.deliver_to_location_id`、`purchase_order_line.deliver_to_location_id`、`purchase_order_schedule.deliver_to_location_id`、`receipt.deliver_to_location_id`、`requisition.deliver_to_location_id`、`requisition_line.deliver_to_location_id`、`service_request_line.deliver_to_location_id`
- **stock_node**（17）：`consignment_consumption_line.location_id`、`handling_unit.location_id`、`inventory_adjustment.location_id`、`inventory_adjustment_line.location_id`、`inventory_balance.location_id`、`inventory_count.location_id`、`inventory_count_line.location_id`、`inventory_issue.location_id`、`inventory_issue_line.from_location_id`、`inventory_lock.location_id`、`inventory_reservation.location_id`、`receipt_line.putaway_location_id`、`shipment.ship_from_location_id`、`sourcing_rule_line.source_location_id`、`transfer_order.from_location_id`、`transfer_order.to_location_id`、`work_area_location.location_id`
- **stock_tree**（2）：`inventory_transaction.location_id`、`sourcing_rule_assignment.dest_location_id`
- **serial_tracked**（3）：`serial_number.current_location_id`、`serial_transaction.location_from_id`、`serial_transaction.location_to_id`
- **tree_parent**（1）：`location.parent_id`

> 合计 17+1+2+8+1+2+4+7+17+2+3+1=65 条关系、60 个对象；`equipment_installation.location_id`（site_or_zone）等 28 个缺口字段见附录 C；列表为语义分组基线，实施时以 LOC-REL-01 lint 全量输出逐条核对（不要求人工维护清单与 lint 完全同一文本）。

### 附录 C：28 个 location 语义缺口字段处置

| 处置 | 字段 |
|---|---|
| 补 application 关系 + profile（工作地点） | `assignment.location_id`、`engagement.location_id`、`position.location_id`、`attendance_group.work_location_id`、`external_worker.work_location_id`（5） |
| 补 application 关系 + profile（收货/履约/发货/发货点） | `purchase_receipt_delivery.deliver_to_location_id`、`shipment_delivery.ship_from_location_id`、`sales_quotation_line.plant_location_id`（plant）、`rate_record.ship_to_location_id`（4） |
| 补 application 关系 + profile（库位/节点/条件） | `purchase_receipt_delivery_line.putaway_location_id`、`delivery_line.putaway_location_id`、`delivery.from_location_id`、`delivery.to_location_id`、`delivery.transit_location_id`（transit profile）、`delivery_ledger.putaway_location_id`、`hu_transaction.from_location_id`、`hu_transaction.to_location_id`、`warehouse_task.from_location_id`、`warehouse_task.to_location_id`、`case_line.location_id`、`equipment_installation.location_id`（site_or_zone + serials_allowed 条件守卫）、`inventory_issue_line.to_location_id`（when issue_type=subcontract_issue → supplier_site）（13） |
| 补关系 + snapshot_source（只读快照） | `attendance_punch_record.work_location_id`、`asset_task.from_location_id`、`asset_task.to_location_id`（3） |
| 补关系 + 投影声明 | `equipment.location_id`（projection canonical equipment_installation.location_id，writer EquipmentService）（1） |
| 补关系 + 精确弱引用/豁免 | `org.default_inventory_location_id`（application profile stock_node 或经 owner 复核后精确豁免）、`type_definition.transit_location_id`（transit profile，配置虚拟库位）（2） |

> 说明：表内 5+4+13+3+1+2=28 个字段来自基线扫描；`fulfillment_order_line.location_id` 已有关系（见附录 B warehouse，另需单节点条件守卫）。实施时以 LOC-REL-02 lint 输出核对；如某字段实际为纯展示/历史且业务确认无需引用校验，可降级为 `snapshot_source` + 精确 `relation_exempt_*`（owner/expiry），但不得使用通用基线理由。

### 附录 D：item/product 基线引用证据

- `product` 定义：`meta/schemas/product.yaml`（名称「产品线」，`resource.type=independent`，`hierarchy_id=biz_hierarchy`，子对象 `version`；`master_data_profile` 缺失；`aspects` 重复声明）。
- 平台引用：`version.yaml` 的 `version.product_id/product_code/product_name`；`relations: version_to_product`（virtual、无 source_field/target_field）；`business_object/domain/relationship/service_module/sub_domain/version` 的 `product_code`（6 处）。
- `item` 定义：`meta/schemas/items.yaml`（名称「物料」，`table_name=items`，`item_type` 含 goods/service，`base_uom`/`sales_uom`/`item_group_id`/`tax_classification_id`/`storage_condition_id` 等关系已齐；`variant_of_item_id`/`purchase_uom_id` 通用豁免 2 处）。
- 零售：`item_listing`（`item_id`+`location_id`），`item_barcode`（`item_id`+`location_id` 可空），`store_profile`（`location_id` 必须 store）。
- 全库 `product_id` 字段仅出现在 `version`；业务/交易/库存对象无 `product_id`（扫描 0）。
