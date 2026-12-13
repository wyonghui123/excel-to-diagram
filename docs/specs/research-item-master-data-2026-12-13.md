# 商品主数据头部产品研究（四）：变体 · 条码 · 包装换算 · 称重 · 可售范围

> 状态：**研究 v1.0（2026-12-13）**。承接 [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) §4.3——上一轮把商品主数据当作零售的「跨域三项扩展」，本篇把它独立成一个主题，只回答一个问题：**一件商品在系统里要能被识别（条码）、被计量（单位/称重）、被卖（可售范围）、被组合（变体/BOM），头部产品各做到什么粒度。**
> 目的：为独立 spec 提供裁决依据，不做产品评测。
> 方法：官方文档 / 标准组织原文优先（高置信度），厂商案例页与渠道文章补充并显式标注（中或中低）。

---

## 1. 结论总表

| # | 结论 | 对 spec 的影响 | 置信度 |
|---|---|---|---|
| P1 | SAP 零售用「**泛化商品（generic article）+ 变体**」：变体共用头部数据，**每个变体仍是独立可运营商品**（独立库存、独立销售） | 与我们 `structure_role='model'` + 物化变体同构，**不新建变体表** | 中高 |
| P2 | SAP 商品有**两条层级轴**：商品类目层级（merchandise category，分类）与商品层级（article hierarchy，顾客/陈列导向） | 我们只有 `item_group` 一条树；第二条轴一期不补，记为开放问题 | 中高 |
| P3 | SAP **listing（上架/配货）是可售的前提**，且支持按 assortment 等级、类目深度、布局做**规则化 listing** | 支撑新建 `item_listing`（商品 × 门店 + 时间窗 + 状态），不做 assortment 对象 | 中高 |
| P4 | D365 有**五个产品维度**：颜色 / 配置 / 尺寸 / 样式 / 版本；维度组挂主产品，物理维度（重量体积）全变体共享 | 变体维度上限取 **5**；物理属性留在 `items` 头，不随变体分裂 | 高 |
| P5 | D365 **类目层级上的属性由该类目下所有产品继承**，且用户自定义属性与系统属性都可在类目级定义 | 我们缺「类目属性模板」；补一张薄表只做默认值 + 必填校验，**不做读值继承** | 高 |
| P6 | D365 assortment = **渠道（门店）× 商品/类目 × 有效期**；商品还必须先 release 到法人，才能上渠道 | 支撑 `item_listing(item_id, location_id, status, valid_from/to)`；「release 到法人」属多组织，一期不做 | 高 |
| P7 | Shopify 单商品 **2,048 变体 / 最多 3 个 option**；**变体级支持多条 barcode**；变体可发布到指定渠道与目录 | 变体是「多码 + 可售」的最小承载单元；我们以变体 `items` 承载，天然满足 | 高 |
| P8 | Shopify 的「一 SKU 多 barcode」说明**一品多码不是国内特产**，而是电商/零售共同演进方向 | 条码子系统必须「1:N」，`items.barcode` 单列不成立 | 高 |
| P9 | GS1：EAN-13 **前缀 2 为店内码**；**20–29 为受控流通前缀**；变重（称重）商品 = 前缀 + 店内商品号 + **重量或金额** + 校验位；POS 已支持 DataBar/2D 承载变重商品 | **秤码不能硬编码 13 位**，解析规则必须参数化（前缀集 / 重量或金额 / 位数分配） | 高 |
| P10 | 常见秤码格式 `02-IIIII-PPPPP-C`（2 位前缀 + 5 位店内码 + 5 位金额 + 校验）只是**其中一种**，各国/各秤厂不同 | 秤码规则属门店/租户配置，不进商品主数据表；主数据只存 PLU 与码型 | 高 |
| P11 | 思迅：多包装在**商品档案**维护，单据输入多包装条码**自动折算实际数量**；三层换算进档案；**拆零走单据** | 与我们 `factor` 方向一致；只需补「包装层级 + 是否可售」两个声明 | 高 |
| P12 | 银豹：组装/拆包把**大包库存换算成小包统一记账**，大包可按大包价销售 | 「包装层级 ≠ 独立库存」；我们不做包装库存，正是该口径 | 高 |
| P13 | 海鼎零售云：**一品多码共用一份库存**、一品多供（同商品多供应商协议价）、生鲜称重与多包装 | 条码子表 + 复用 `item_xref` 已够；多供属采购域 | 中 |
| P14 | 头部共性：商品主数据只回答**可识别 / 可计量 / 可卖 / 可组合**四件事；价格、促销、库存作业都不在主数据里 | 本 spec 的边界（价格→零售 R3，库存→库存域） | 高 |

---

## 2. SAP（S/4HANA Retail）

| 事实 | 出处 / 置信度 | 对我们的含义 |
|---|---|---|
| 泛化商品（Sammelartikel）承载共用数据，**每个物理变体是独立运营商品**；变体模型由**特征（Merkmale）+ 特征值 + 分类**定义 | Qventra 案例（中高）、gicom 商品主数据页（中高） | 对应我们的 `structure_role='model'` + `item_structure_attribute` + `variant_of_item_id`；不需要第二套变体模型 |
| 商品主数据含**变体（尺码/颜色）、assortment 与门店相关数据**，服务门店管理、POS、定价与促销 | gicom（中高） | 印证「门店相关数据」是商品主数据的一部分，但**价格不在主数据**（在定价/促销模块） |
| 商品层级（article hierarchy）与类目层级并存；site（门店/配送中心）是独立主数据 | Negzel 服务页（中） | 我们 `location` 已承担 site；缺第二条层级轴（P2） |
| listing 支持按**类目逻辑、assortment 等级、分类、布局**组合出规则；listing 是采购/物流/销售/POS 执行的前提 | Qventra 规则化 listing（中高）、51CTO listing 说明（中） | 支撑 `item_listing` 单表 + 规则批生成（不建规则引擎） |
| 基本计量单位（base UoM）是**库存记账单位**，另有订单/销售/发货单位 | SAP 物料主数据视图说明（中高） | 与我们 `base_uom` + `sales_uom` + 换算表一致 |
| 商品可按计量单位维护 EAN/UPC，一商品可有多条码 | 行业通识（中，**本轮未取到官方原文**） | 记入缺口 G1；不影响「1:N」结论（P7/P8 已独立证明） |

---

## 3. Microsoft Dynamics 365（Commerce / SCM）

| 事实 | 出处 / 置信度 | 对我们的含义 |
|---|---|---|
| 五个产品维度：**颜色 / 配置 / 尺寸 / 样式 / 版本**；维度组分配给主产品；**物理维度不能建变体**，由全部变体共享 | MS Learn 产品维度（高） | 维度上限 5；净重/毛重/体积留头，不按变体分裂 |
| Commerce 产品要先定义**类别层级**，产品分配到类别；**类别级定义的属性被该类目下产品继承**；一个产品可属多个层级，但单层级内只能一个类别 | MS Learn 设置零售产品（高） | 支撑类目属性模板（P5）；我们 `item_group` 单亲树，与「单层级单类别」一致 |
| **assortment** 把渠道（或渠道组）映射到商品/类目，并带**有效期**；商品须先 release 到法人才能上渠道 | MS Learn assortment management（高） | `item_listing` 用单表表达，不做 assortment 对象；多组织 release 不做 |
| 变体独立维护条码（GTIN）与单位；变体建议可按维度组合批量生成 | MS Learn 创建产品变体（高） | 变体批量生成属 UI/服务层；表结构不变 |
| 单位换算支持产品级与全局两套（产品级换算优先） | 行业通识（中，本轮未取官方原文） | 我们只有产品级（`item_uom_conversion`），够用；记入缺口 G2 |

---

## 4. Shopify

| 事实 | 出处 / 置信度 | 对我们的含义 |
|---|---|---|
| 单商品上限 **2,048 变体**，**最多 3 个 option**；option 可以是尺码/颜色/材质/重量等任意维度 | Shopify Help（高）、Shopify 2026 公告（高） | 3 个 option 是 Shopify 的简化；我们取 5（对齐 D365），不取 3 |
| **变体级支持多条 barcode**；变体可发布到特定渠道与目录（catalog） | Shopify 2026 变体重构公告（高） | 「一 SKU 多码 + 按渠道发布」是电商侧的同一结论 |
| 每个变体有独立 SKU / 条码 / 价格 / 库存数量；库存按地点（location）分仓 | Shopify 商品目录管理指南（高） | 变体 = 我们物化后的 `items`；库存按 `location` 已由 `inventory_balance` 承担 |

---

## 5. 国内产品（海鼎 / 思迅 / 银豹）

| 事实 | 出处 / 置信度 | 对我们的含义 |
|---|---|---|
| 海鼎零售云支持**一品多码（多口味共用一份库存）**与**一品多供**；HDPOS 支持生鲜称重、散称、多包装规格 | 产品页 / 渠道测评（中） | 条码子表 + 复用 `item_xref`；多供属采购域 |
| 银豹「组装/拆包」：大小包**都建档**，绑定对应商品并填换算比；系统**把大包库存换算成小包统一记账**；大包可按大包价销售 | 银豹帮助中心（高） | 包装层级不产生第二份库存；`factor` 只做折算 |
| 银豹有 **PLU manager + 标签秤模板**（拼盘、包装类型），秤侧按模板打码 | 银豹标签秤操作说明 PDF（中高） | 秤模板/标签打印属门店设备域，商品侧只提供 PLU 与码型 |
| 思迅「多包装」：商品档案维护多包装单位；单据输入**多包装条码自动转为实际商品**，包装数量填 1、实际数量按比例折算；三层换算进档案；**拆零走单据** | 思迅帮助中心（高）、思迅 eShop 多单位（中高） | 与我们换算模型同向；补 `level_no` 与 `is_sales_uom` 即达同等表达力 |

---

## 6. 条码与秤码标准（GS1）

| 事实 | 出处 / 置信度 | 对我们的含义 |
|---|---|---|
| EAN-13 中**前缀 2 保留给店内码**；11 位由零售商自定，常用于**变重商品**（生鲜按固定单价随机称重） | GS1 General Specifications（高） | 店内码只在闭环内唯一 → 条码唯一约束必须允许「按门店」维度 |
| **20–29 为受控流通前缀**；变重商品 = 前缀 + 店内商品号 + **重量或金额** + 校验位；各国有差异（如 2X 中 X 表示重量/价格口径） | GS1 GSCN / GS1 Sweden / GS1 Latvia（高） | 秤码解析必须参数化；不能用固定切片 |
| 常见格式 `02-IIIII-PPPPP-C`（前缀 02 + 5 位店内码 + 5 位金额 + 校验） | Casscale POS 配置文档（中高） | 作为默认模板之一，不作唯一实现 |
| 变重商品可用 DataBar Expanded / DataMatrix / QR 在 POS 扫描（含 GTIN） | GS1 GSCN 18-346（高） | 解析入口按「码制 + 规则」分派，不只 EAN-13 |

---

## 7. 维度对照（我们 vs 头部）

| 维度 | SAP | D365 | Shopify | 国内（海鼎/思迅/银豹） | 我们现状 |
|---|---|---|---|---|---|
| 变体 | 泛化商品 + 特征/分类，变体独立 | 5 维度组 + 变体 | 3 option / 2048 变体 | 部分有（服装/鞋） | `model` + 物化 + 结构特征（复用） |
| 条码 | 多 EAN（按单位） | 变体 GTIN | 变体多 barcode | **一品多码** | 单列 `barcode`（缺） |
| 包装换算 | 多 UoM + 换算因子 | 产品级单位换算 | 无包装概念（变体） | 三层换算进档案 + 拆零走单据 | `factor` 有，层级/可售声明缺 |
| 称重 | PLU / 变重商品 | 单位 + 变体 | option（重量） | PLU + 秤码 + 精度 | 无标识、无 PLU（缺） |
| 类目 | 类目层级 + 商品层级 | 类别层级 + 属性继承 | 产品类别/集合 | 商品分类树 | `item_group` 单树（够） |
| 可售范围 | listing / assortment + 等级 | assortment + release | 发布到渠道/目录 | 门店商品上下架 | **无**（缺） |
| 组合商品 | BOM / 组合品 | 套件/捆绑 | 捆绑应用 | 拼盘/礼盒 + 组装拆包 | `item_structure(usage=sales)`（够，缺口径） |
| 效期 | 批次 + 保质期 | 批次 + 效期 | 无 | 批次 + 临期 | `batch_tracked` + `shelf_life_days` + `batches.expiry_date`（够，缺阈值） |

---

## 8. 对现有 schemas 的裁决

| 对象 | 现状能力 | 裁决 |
|---|---|---|
| `items` | 单条码、净/毛重、批次、保质期、结构角色、变体溯源、服务属性 | **补 3 列**：`is_weighted`、`near_expiry_days`、`min_remaining_shelf_life_days` |
| `item_uom_conversions` | `(item_id,uom_id)` 唯一，`factor` = 1 个 uom 折合多少 base_uom，方向写死、经 base 中转 | **补 2 列**：`level_no`、`is_sales_uom`；不建第二套换算 |
| `item_barcodes` | 不存在 | **新建**（1:N，含 PLU / 箱码 / 供应商码 / 店内码） |
| `item_listings` | 不存在 | **新建**（商品 × 门店 + 时间窗 + 状态） |
| `item_group_attributes` | 不存在；`attribute_definition` + `item_attribute_values` 有值无模板 | **P2 新建薄表**（默认值 + 必填校验，不做读值继承） |
| `item_structures` / `_lines` | usage 含 `sales`，含 `bundle_fulfillment_policy` / `bundle_ship_mode` / 版本有效期 / 组件用量 | **复用**，只补口径与快照要求 |
| `item_structure_attributes` | 模型声明可配置特征（平台层属性、必填、默认值） | **复用**，作为变体维度定义 |
| `item_attribute_values` | `(item_id, attr_code[, org])` 唯一，类型化值列 | **复用**；多值属性无承载（既有缺口） |
| `item_xrefs` | 客户/供应商/制造商件号，`(item_id,partner_type,partner_id)` 唯一 | **复用**（一品多供的外部标识面） |
| `item_groups` | 树形分类，`code` 唯一，含费用/资产默认值 | **复用** |
| `uom` | `decimal_places` 控制数量精度 | **复用**，作为称重精度真源 |
| `batches` | `produced_at` / `expiry_date` / 质量状态 | **复用**；临期阈值放 `items`，不放批次 |

---

## 9. 不采纳（研究层面的结论，不是架构缺陷）

1. **SAP 的第二条商品层级轴（article hierarchy）**：一期不补。理由：无顾客导向陈列/分析用例，`item_group` 树 + 属性足够。
2. **D365 的「版本」产品维度**：不采纳。版本是主数据版本（我们 `revision_policy`），不是可售维度；混用会让库存按版本分裂。
3. **Shopify 的「最多 3 个 option」**：不采纳。取 D365 的 5 维上限，不自我设限。
4. **D365 的 assortment 独立对象（渠道组 + 等级 + 排除项）**：一期不做。`item_listing` 明细表已能表达结果，规则化批量生成放服务层。
5. **SAP 的「按布局/陈列规则 listing」**：不做。陈列属门店运营域，不在主数据。
6. **包装层级独立库存（大包、小包各记一份账）**：不做。银豹/思迅都是统一折算到最小单位记账。
7. **秤模板 / 标签打印 / PLU manager**：不做。属门店设备与打印域；商品侧只提供 PLU、码型、计价标识。
8. **多组织 release（D365 法人级发布）**：不做。平台多组织能力在组织域，商品主数据 `org_scope: global`。

---

## 10. 缺口与置信度

| # | 未验证缺口 | 影响 | 验证方式 |
|---|---|---|---|
| G1 | SAP 是否严格「按计量单位」挂多 EAN（官方原文未取到，中） | 影响 `item_barcodes.uom_id` 是否必填 | SAP 官方帮助 / 客户样例 |
| G2 | D365 产品级单位换算与全局换算的优先级细节（中） | 我们只有产品级，基本无影响 | MS Learn 单位换算页 |
| G3 | 海鼎 PLU、称重精度、换算方向的字段级定义（中） | 影响称重精度是否要独立字段 | 需要接口文档或客户数据模型 |
| G4 | 国内「门店自定义店内码」普及度（中） | 影响 `item_barcodes.location_id` 是否必留 | 连锁客户调研 |
| G5 | 秤码位数分配的地区/设备差异分布（高：差异存在；中：具体分布） | 影响解析规则的默认模板 | 取 3 家秤厂模板比对 |
| G6 | ~~变体维度值是否已有物化写入 `item_attribute_values`~~ **已验证：未写入** | 影响变体列表能否显示「红/XL」 | `meta/services/variant_item_materialize_service.py` 的 `_build_item_row` 只写 `items` 字段（继承模型 + `structure_role='none'` + provenance 两列），维度值仅从 configuration 值表读来拼 `name`；目标表无写入 |

---

## 11. SKU / 款式（SPU）层：要不要独立 SKU 主数据

> 问题来源：头部产品普遍有「SKU 主数据」这一说法。需要判定我们是**缺一个 SKU 对象**，还是**已有 SKU、缺的是款式聚合**。

### 11.1 头部实际怎么分层

| 产品 | 分层形态 | SKU 是独立对象吗 | 关键事实 |
|---|---|---|---|
| SAP S/4HANA（离散/流程） | Material Master 单层 + 组织级视图（销售视图按销售组织 × 分销渠道） | 否 | 「SKU」是 material + 销售区域的组合，不是一个实体；物料号即 SKU 号 |
| SAP Retail（时尚/零售） | Generic article（款式/泛化商品）→ Variant（变体 article，独立物料号） | 否，但变体是独立 article | 变体可独立采购/定价/库存；泛化商品只承载共享属性与结构 |
| D365 SCM / Commerce | Product（定义）→ Product master（维度组）→ Released product / Distinct variant（item number） | 是（Released product） | 「产品定义」与「法人可售产品」分实体；变体在 release 后才有 item number |
| Shopify | Product → Variant（`sku` / `barcode` / `price`） | 否 | SKU 只是 variant 的字符串字段；每个 Product 至少 1 个 variant，商品标题/描述/类目在 Product 层共享 |
| Oracle Retail RMS | Item（transaction level）+ Parent/Diff item | 否 | Item 本身即 SKU；Parent/Diff 用于聚合与差异维度，不产生第二套库存 |
| 国内电商（淘宝/京东） | SPU（商品/款式）→ SKU（销售属性组合，含价格/库存/商家编码） | 是（业务概念） | SKU 是库存与价格的最小单元；SPU 是展示与搜索单元 |
| 国内 POS（海鼎/思迅/银豹） | 商品档案（可选多规格）→ 规格/条码 | 否 | 单规格商品一条档案即一个可售单元；多规格才展开子行 |

### 11.2 结论

1. **「SKU 主数据」在头部不是一个独立表**：SAP、Shopify、Oracle Retail、国内 POS 都没有第二张 SKU 表，SKU 语义落在「可开单单元」这一行上。只有 D365 因为「法人级 release」才拆出 Released product，而那是组织域能力，我们已决定不做（§9-8）。
2. **我们的 `items` 已经是 SKU**：`code` 唯一、`base_uom`、`barcode`、`listing`、库存余额键都挂在 `items.id` 上，一条 `items` = 一个可开单单元。**不需要新建 SKU 对象，也不需要给 SKU 另起编码。**
3. **真正缺的是「款式聚合」**：Shopify 的 Product 层、SAP 的 Generic article、国内电商的 SPU 都承担三件事——同款聚合展示、共享属性/类目、按款促销。我们只有 `variant_of_item_id`，而它被限定为「物化产生的变体 → 可配置模型」，普通多规格商品（同款不同口味/颜色/尺码，但不需要配置器）**没有聚合键**，只能靠 `name` 模糊匹配。
4. **不建议建 SPU 父行**：建父行会把「单规格商品」逼成两层，且与 I-22（父不可售）、物化服务、`structure_role` 语义纠缠，等于第二套商品模型（§9-1 已否）。**最小方案是软聚合键**：`items.style_code`（可空文本），同款各 SKU 填同值，只用于聚合/促销/报表，不建外键、不产生库存、不影响开单。
5. **置信度**：高（SAP/D365/Shopify/Oracle 的分层形态）；中高（国内电商 SPU/SKU 为行业通称，未逐家取官方文档）；未验证（国内 POS 是否存在「款号」字段级定义，G3 同源）。

---

## Sources

- [SAP Retail generic articles & variants (Qventra case)](https://qventra.com/de/insights/case-studies/sap-retail-generic-articles-variants/)
- [Article master in SAP Retail (gicom)](https://www.gicom-group.com/en/fokusthemen/stammdaten/article-master/)
- [SAP Retail: article, variant, hierarchy, site, assortment (Negzel)](https://negzel.net/tr/sap-danismanlik/sap-retail-perakende-ve-magazacilik/)
- [Rule-based listing in SAP Retail (Qventra)](https://www.qventra.com/en/insights/case-studies/sap-retail-rule-based-listing/)
- [SAP Retail Listing – how it works (51CTO)](https://blog.51cto.com/u_15282017/3770453)
- [Retail material master views in SAP S/4HANA](https://sapeclub.com/portal.php?aid=294&mobile=no&mod=view)
- [Product dimensions – Dynamics 365 Supply Chain (Microsoft Learn)](https://learn.microsoft.com/zh-cn/dynamics365/supply-chain/pim/product-dimensions)
- [Set up retail products – Dynamics 365 Commerce (Microsoft Learn)](https://learn.microsoft.com/en-us/dynamics365/commerce/set-up-retail-products)
- [Assortment management – Dynamics 365 Commerce (Microsoft Learn)](https://learn.microsoft.com/en-us/dynamics365/commerce/assortments)
- [Create a new product in Commerce (Microsoft Learn)](https://learn.microsoft.com/en-nz/dynamics365/commerce/create-new-product-commerce)
- [Shopify Help: Adding variants (2,048 variants / 3 options)](https://help.shopify.com/en/manual/products/variants/add-variants)
- [Shopify: Introducing 2,048 product variants](https://www.shopify.com/blog/2048-variants)
- [Shopify: Variants redesigned – multiple barcodes per variant](https://www.shopify.com/ie/blog/variant-redesign)
- [Shopify: ecommerce catalog management (variant-level SKU/barcode/inventory)](https://www.shopify.com/in/blog/ecommerce-catalog-management)
- [GS1 General Specifications: EAN in-store number](https://ref.gs1.org/standards/genspecs/1987/)
- [GS1 Sweden: how to create variable-weight numbers](https://gs1.se/en/support/how-do-i-create-my-variable-weight-numbers/)
- [GS1 GSCN 18-346: 2D at POS for variable measure trade items](https://www.gs1.org/docs/barcodes/GSCN_18_346_2d_at_POS.pdf)
- [GS1 Latvia: bar coding variable measure trade items](https://gs1lv.org/upload/2024-ENG_Noteikumi_LV.mainigais-svars-2024.pdf)
- [EAN-13 format 02-IIIII-PPPPP-C (Casscale POS guide)](https://www.casscale.com.au/wp-content/uploads/Scanning-Setting-Up-Barcodes-for-POS.pdf)
- [银豹：如何给商品组装/拆包](http://www.pospal.cn/html/help_81.html)
- [思迅：多包装设置](http://service.sixun.com.cn/KB/KBShareDetail.aspx?Faq_no=35202503060037)
- [思迅 eShop：多单位转换设置](http://www.sixuneshop.com/FooterDetail/eshopNews?newsId=1485)