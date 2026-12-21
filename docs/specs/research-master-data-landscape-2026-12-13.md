# 主数据全景研究（商品之外）：业务伙伴 · 地点 · 组织 · 计量 · 价格 · 税 · 币种

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：G-B 由 EM-P0-2 补登记 `meta/schemas/org_functions.yaml` 闭合（复用 v073 既有表，不改表/服务；`tenancy: exempt`、`skip_generic_api: true`、枚举真源 `meta/core/org_function.py`）。

> 状态：**研究 v1.1（2026-12-13）**。v1.1：G-A 经深入分析**撤销**（供应商组织级条款由「合同头 → PO → 发票」逐级带出，不是规则引擎覆盖）；G-B 降为 P3 技术债；G-C 判为既定设计（归属随单据走）并关闭；新增 §3.4 取证链。
> 承接：[spec-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-item-master-data-2026-12-13.md)（商品域）。商品域已定「`items` 即 SKU、不建 SKU/SPU 对象」；本篇回答**商品之外还有哪些主数据域、头部怎么划、我们已有/半有/缺什么、要不要补**。
> 取证方式（重要）：本轮**未重新抓取外部官方文档**。结论分两级依据——① 直接读 `meta/schemas/*.yaml`（置信度高）；② 复用仓内既有研究（Oracle 当事人模型、SAP BP、HCM 主数据、供应商组织），外部结论标「中/中高」，无法回查原文的一律进 §7「未验证缺口」。
> 边界：不做产品评测、不写 DDL、不预估工时。建表仍由 `meta/schemas/*.yaml` 生成并走迁移。

---

## 0. 结论先行

1. **没有整域缺失**。商品之外的主数据域我们已覆盖 10/10：业务伙伴、地点、组织、计量、价格、税、币种、付款条件、人员/岗位、参考字典。**不需要新建主数据域**，只在域内补 3 个缺口。
2. **客户与供应商已是头部形态**：`party`（当事人锚）+ `party_relation.role ∈ {customer,vendor}`（一实例一角色）+ `customer_account/vendor_account`（商务层）+ `customer_sales_org`（销售组织级覆盖）。这与 SAP「BP + 角色 + 销售区域数据」同构，和 Oracle「单一当事人 + 账户 + 地点」同源。**不做合并改造，也不拆回 KNA1/LFA1 双表**——0 改动。
3. **地点保持单一实体**：`location` 一棵树（site / warehouse / zone / bin，`warehouse_role ∈ {plant,storage,dc,store}`）。头部三家（D365、Shopify、Oracle）都证明「地点是一个实体，靠类型/角色分化」。**不建 store 表**；门店经营属性落零售 R1 的 `store_profile`（1:1 扩展）。
4. **计量已是完整三层**：`uom`（字典 + `decimal_places`）→ `uom_group` + `uom_conversion`（类级换算）→ `item_uom_conversion`（物料级换算）。与 SAP「T006 单位 + T006D 类级换算 + MARM 物料级换算」一一对应。**商品侧缺的只是包装层级语义**，已由商品 spec M1 承接，不属本域。
5. **组织采用「单表多职能」而非 SAP 的分设实体**：`org` + `org_functions`（职能行）+ `org_legal_entity` / `org_sales_org` / `party_internal`（三个视图收窄候选集）。**保留该形态**：头部把公司代码/工厂/销售组织/采购组织分设，是 R/3 时代的历史包袱，视图方案能表达同样的候选集口径，且不产生 4 张孪生表。
6. **真缺口只有 1 个，且属便利性；另 2 项是技术债/既定设计**：
   - **G-A 供应商「采购组织级条款」——已被覆盖，撤销该缺口**：条款差异由 `purchase_contract` 承载（`supplier_account_id` + `purchase_org_id` + `purchase_legal_entity_id` + 付款条件/币种/贸易条款 + 生效期 + 金额上限），合同→采购订单由 `default_resolvers.resolve_purchase_contract_header` 自动带出 7 个字段；采购订单自身也持有 `purchase_org_id` / `payment_term_id` / `currency_id` / `incoterm_code`；发票侧再由 `VendorPaymentTermService` 按「显式 → PO → 供应商默认 → 即期」逐级回退；价格差异由 `rate_table.owner_org_id + party_id` 承载。**剩余只有「无合同、无显式值时的默认条款按组织覆盖」，属录单便利性，判 P3/不做**（详见 §3.4）。
   - **G-E 主数据缺「分发/生效范围」**：没有任何对象表达「一处维护、多组织/多门店生效」。这是「总部维护、门店消费」的必需能力，但零售 R1 的 `item_listings` 只覆盖商品×门店，未覆盖客户/价格。**判 P2 评估**，先不建通用分发框架。
   - **G-F～G-H 财务侧主数据不在本平台**：客户信用额度、催收（dunning）、供应商银行账户（现仅 `person_bank_account`）、成本中心/利润中心，均属应收/应付/总账域。**明确不做**，不补。
7. **两个「看似缺口」已被现有结构闭合**，不要再建对象：
   - 员工 ↔ 系统账号：走 `user.party_id`（可空、不唯一、一人多账号），**已存在**，不需要 `user.employee_id`。
   - 组织 ↔ 法人：法人 = 「具备 `legal_entity` 职能的 org」，是同一实体而非映射行；`org_legal_entity` 视图强制候选集口径（已核验 `object_type: view`）。
8. **税与币种的边界已经写死**：`tax_code` 设计边界第 5 条明确不做「组合税 / 预提税 / 税务管辖区对象」；`currency_rate` 已有 `rate_type ∈ {spot,corporate,user,fixed}` + 日切片。**不要为了「对标 SAP」补管辖区**——那是 US sales tax 场景，与当前单/双税制业务不符。

---

## 1. 域清单：我们 vs 头部

| 主数据域 | 我们的对象（本轮已读 schema 核验） | SAP | D365 | Oracle | 判定 |
|---|---|---|---|---|---|
| 业务伙伴 | `party`（`party_type` / `source` / `merged_into_party_id` / `status`）、`party_relation`（`role` 双值、一实例一角色）、`party_group`（树）、`party_address`（`sold_to/ship_to/bill_to` 等角色）、`party_tax_registration`、`party_internal`（视图）、`party_attribute_values` | BP（`BUT000`）+ 角色（客户/供应商各两角色）+ 销售/采购区域数据；CVI 与传统 `KNA1`/`LFA1` 同步 | `DirPartyTable` 共享当事人，`CustTable`/`VendTable` 分角色表 | `HZ_PARTIES` + 账户 + 地点 + 关系（TCA） | **完整**，BP 形态 |
| 客户商务层 | `customer_account`（税分类/付款条件/贸易条款/默认价目表）、`customer_sales_org`（销售组织级 7 项覆盖 + `status`）、`customer_salesperson_assignment`、`territory_account_assignment`、`customer_consignment_site` | 客户主数据 + 销售区域（销售组织/分销渠道/产品组） | 客户 + 法人级设置 | 客户账户 + 站点 + 业务单元 | **完整**（缺信用，见 G-C） |
| 供应商商务层 | `vendor_account`（`supplier_type` / 税分类 / 付款条件 / 委外地点 / 发票匹配模式与容差）、`supplier_qualification` 族 | 供应商主数据 + 采购组织数据 | 供应商 + 法人级设置 | 供应商 + 供应商站点 + 业务单元 | **半有**（缺采购组织覆盖，G-A） |
| 地点 | `location`（树：site/warehouse/zone/bin；`warehouse_role ∈ {plant,storage,dc,store}`；`org_id`；`supplier_site`、寄售）+ `location_class` + `region` / `address` | 工厂 / 库存地点 / 门店分设 | 仓库 + 站点 + 地址 | 库存组织 + 子库存 | **完整**，单一实体 |
| 组织 | `org`（`org_type` / `org_scope` / `parent_id` / `manager_id` / `default_inventory_location_id`）+ `org_functions`（表）+ `org_legal_entity` / `org_sales_org` / `party_internal`（视图）+ `division` | 公司代码 / 工厂 / 销售组织 / 采购组织分设 | 法人 + 运营单位 | 业务单元 / 库存组织 / 法人 | **完整**，单表多职能 |
| HCM 组织与岗位 | `org_unit` + `org_hierarchy`（闭包）、`position`、`job_family`、`job_grade`、`employee`（`manager_employee_id` 不成环）、`person` / `person_profile` / `person_contact` / `person_bank_account` | SuccessFactors EC：foundation object + MDF + Position | — | Fusion HCM | **完整**（M0 已对标） |
| 计量 | `uom`（`decimal_places`）、`uom_group`、`uom_conversion`（类级）、`item_uom_conversion`（物料级，`(item,uom)` 唯一） | T006 单位 + T006D 类级换算 + MARM 物料级 | 产品级 + 全局两套 | 单位类 + 单位 | **完整** |
| 价格 | `rate_table` / `rate_record` / `rate_type` / `pricing_determination`（按销售组织 × 单据类型 × 基准日决定价目表与查找序列）/ `pricing_period` / `external_rate_source` | 条件技术（条件表/存取顺序/定价过程） | 价目表 + 定价优先级 | 价目表 / 价格事件（RPM） | **完整**，与头部同构 |
| 税 | `tax_code`（税种/方向/处理方式/取数/舍入，`tax_type` 为枚举不建对象）、`tax_rate`（半开区间不重叠）、`tax_classification`（按业务主体用途轴） | 税码 + 税分类（客户/物料/供应商各自分类） | 销售税组 / 物料税组 | 税分类码 + 税率 | **完整**（缺管辖区，明确不做） |
| 币种 | `currency`（`decimal_places`）、`currency_rate`（`rate_type` 四值 + `valid_from` 日切片） | 币种 + 汇率类型 | 币种 + 汇率类型 | 币种 + 汇率类型 | **完整** |
| 条款字典 | `payment_term`、`incoterm` | 付款条件 / Incoterms | 付款条件 / 交货条款 | 付款条件 | **完整**（无 `payment_method`，支付走支付域） |
| 项目 / 产品组 / 字典 | `project`、`division`、`item_group`、`attribute_definition` / `item_attribute_values` | 项目 / 产品组 / 类目 / 特性 | 类别层级 + 属性 | 项目 / 类目 | **完整** |

读法：**「完整」= 域内不需要新增对象**；「半有」= 有主体、缺某个对称轴；「缺」= 连主体都没有。

---

## 2. 五个结构性问题的对照与裁决

### Q1 客户与供应商是否合并为 Business Partner？

| 产品 | 做法 | 置信度 |
|---|---|---|
| SAP S/4 | 统一 BP（`BUT000`），客户/供应商是 BP 的角色（FLVN/FLCU 四角色）；`KNA1`/`LFA1` 由 CVI 同步保留 | 中高（仓内研究记载，未本轮回查原文） |
| Oracle Fusion | `HZ_PARTIES` 单一当事人，客户账户、供应商、地点、关系分别挂载；同一 party 可多角色 | 高（仓内已核验） |
| D365 | `DirPartyTable` 共享当事人，但 `CustTable` / `VendTable` 分角色表，各自字段独立 | 中（未本轮核验） |
| 国内 POS/ERP | 客户档案、供应商档案完全独立，无 party 概念 | 中 |

**裁决：维持现有四层（party → relation → account → sales_org 覆盖）**。理由：① 已经是 BP 语义（同一实体多角色 = 两条 relation）；② 若改成「一张 bp 表带 customer+vendor 两组字段」，会把 vendor 的发票容差、customer 的价目表塞进同一行，回到 `KNA1`/`LFA1` 并表的反模式；③ 若拆成「customer 实体 + vendor 实体」两张独立主表，则丢失「同一家公司既是客户又是供应商」的净额结算与合并视图。**默认值：0 改动。**

### Q2 地点是否单一实体？

| 产品 | 做法 | 置信度 |
|---|---|---|
| D365 | 仓库（warehouse）+ 站点（site）+ 地址，门店是站点的一种使用方式 | 中 |
| Shopify | `location` 单一实体，库存按 location 分仓，门店即 location | 中高（仓内商品研究已核验） |
| Oracle Retail | 库存组织 + 子库存；门店是独立组织类型 | 中高 |
| SAP | 工厂 / 库存地点 / 门店分属不同对象 | 中高 |

**裁决：保留单一 `location` 树 + `warehouse_role` 分化**。门店经营属性（营业时间、加盟类型、价格管控档、负库存开关、日切点）落零售 R1 的 `store_profile`（1:1 挂 `location`，已在校验 `warehouse_role='store'`）。**不建 `store` 主数据表**——那会形成第二个地点实体，库存/调拨/收货都要双写。

### Q3 计量单位是否独立主数据？

**是，且我们已做到位**：类级换算（`uom_group` + `uom_conversion`）解决「kg↔g」这种跨商品恒定换算；物料级换算（`item_uom_conversion`）解决「这箱啤酒 24 瓶」这种商品特有换算。SAP 同构（T006/T006D + MARM），D365 也是「产品级优先、全局兜底」。**裁决：不新增对象**；商品侧缺的「包装层级 `level_no` + `is_sales_uom`」已由商品 spec M1 补列，不重复立域。

### Q4 组织与法人如何分层？

| 产品 | 做法 | 置信度 |
|---|---|---|
| SAP | 公司代码（法人）/ 工厂 / 销售组织 / 采购组织分设，各有独立表与主数据 | 高 |
| Workday | Company、Cost Center、Region、Location 是独立 worktag，不等于汇报组织树 | 高（仓内 HCM 研究已核验） |
| D365 | 法人（Legal entity）+ 运营单位（Operating unit）两类 | 中 |
| 我们 | 一张 `org` + `org_functions` 职能行；法人/销售组织是**视图**（谓词 = 具备对应职能） | 高（直接读 schema） |

**裁决：保留单表多职能，不拆四张实体表**。理由：① 视图能强制候选集口径（`org_legal_entity` / `org_sales_org` 的 `view_definition` 已核验）；② 拆分会产生「同一组织既是工厂又是销售组织」时的多行同步问题；③ 头部分设是历史演进结果，不是建模最优。**唯一要补的是职能口径的可校验性**：`org_functions` 表存在但**不是 yaml 声明**（`meta/schemas/` 无 `org_functions.yaml`），删除组织的级联与孤儿职能目前靠注释提示 —— 这是**技术债，不是建模缺口**，判 P2 收敛进 schema。

### Q5 价格、税、币种是否独立主数据？

三家头部全部独立成模块（SAP 条件技术 / D365 价目表 / Oracle RPM），**我们已独立**：价格走 `rate_table` + `pricing_determination`（取价过程与主数据分离），税走 `tax_code` + `tax_rate`（**税不进定价引擎**，`tax_code` 边界第 4 条写死），币种带汇率类型与日切片。**裁决：结构不动**；零售侧的门店价与促销（R3）是「价格事件」，不是新主数据，不回流到 `rate_table` 以外再造一套。

---

## 3. 缺口清单（已有 / 半有 / 缺）

### 3.1 已有（本轮核验，不需要动）

`party`、`party_relation`、`party_group`、`party_address`、`party_tax_registration`、`party_internal`、`party_attribute_values`、`customer_account`、`customer_sales_org`、`customer_salesperson_assignment`、`territory_account_assignment`、`customer_consignment_site`、`vendor_account`、`location`、`location_class`、`region`、`address`、`org`、`org_functions`、`org_legal_entity`、`org_sales_org`、`org_unit`、`org_hierarchy`、`position`、`job_family`、`job_grade`、`employee`、`person`、`person_profile`、`person_contact`、`person_bank_account`、`uom`、`uom_group`、`uom_conversion`、`item_uom_conversion`、`currency`、`currency_rate`、`tax_code`、`tax_rate`、`tax_classification`、`rate_table`、`rate_record`、`rate_type`、`pricing_determination`、`pricing_period`、`external_rate_source`、`payment_term`、`incoterm`、`project`、`division`、`item_group`、`attribute_definition`、`item_attribute_values`。

### 3.2 半有 / 技术债 / 已关闭（有主体，缺一个对称轴或登记）

| # | 缺口 | 现状证据 | 影响 | 判定 |
|---|---|---|---|---|
| G-A | **供应商「采购组织级条款」已覆盖（本轮撤销）** | 条款：`purchase_contract` 同时持 `supplier_account_id` + `purchase_org_id` + `purchase_legal_entity_id` + `payment_term_id`/`currency_id`/`incoterm_code` + `effective_from/to` + `amount_limit`；`default_resolvers.resolve_purchase_contract_header` 在合同→PO 时带出 7 字段；`purchase_order` 自带 `purchase_org_id`/`payment_term_id`；`VendorPaymentTermService` 回退链「显式 → PO → `vendor_account.default_payment_term_id` → 即期」；价格：`rate_table.owner_org_id + party_id` | 仅剩「无合同、无显式值时的默认条款按组织覆盖」 | **P3/不做**：录单便利性，不是能力缺口；**不建** `vendor_purchasing_org`（详见 §3.4） |
| G-B | **`org_functions` 未登记进 `meta/schemas/`（技术债）** | 迁移 `v073__create_org_functions` 已建表；`org_function_service` 提供多职能/主职能唯一/生效期，`meta/api/org_function_api.py` 暴露接口，且**有意绕过 CRUD 管线**（授予主体职能时需同步建 party 内部表示） | 对象清单/审计/规则中心看不到该表；删除级联无声明 | **P3**：补 `org_functions.yaml` 登记（含 `deletion_policy`），不改表结构与服务 |
| G-C | **`org` 无「法人归属」列——不是缺口（关闭）** | 法人归属实际由单据/雇佣承载：`purchase_contract.purchase_legal_entity_id`、`purchase_order.purchase_legal_entity_id`、`employment.legal_entity_id`、资产 `legal_entity_org_id`；`org_legal_entity` 视图只负责候选集 | 按法人归集报表需沿单据链，不能只看组织树 | **P3/关闭**：「归属随单据走」是既定设计，加列会与视图口径冲突 |
| G-D | **门店经营属性未落地** | `location` 只有通用地点字段；`store_profile` 尚在零售 R1 草案 | 无营业时间/价格管控档/负库存开关/日切点，POS 无法定营业日 | **已排期**（零售 R1），不重复立项 |

### 3.3 缺（无主体）

| # | 缺口 | 判定 |
|---|---|---|
| G-E | **主数据分发 / 生效范围**（一处维护、多组织/多门店生效） | **P2 评估**。零售 R1 的 `item_listings` 只解决商品×门店；客户、价格、条款的「总部下发」尚无载体。不建通用分发框架，先按域补薄表 |
| G-F | 客户信用额度 / 催收（dunning） | **不做**（应收域；仓内已明确 D1 延后） |
| G-G | 成本中心 / 利润中心 | **不做**（财务域；HCM 的 `position` 已带组织与职级，成本归集走 `dimension_bindings`） |
| G-H | 供应商银行账户 / 付款指令 | **不做**（应付域；付款执行在外部，平台只登记） |
| G-I | 税务管辖区（place of supply / US sales tax） | **不做**（`tax_code` 边界第 5 条已写死；多国税改由外部税务引擎） |
| G-J | 通用「主数据治理」对象（数据责任人 / 质量评分 / 清洗工单） | **不做**。已有 `audit_log` / `change_request` / `approval_policy` / `revision_policy` 覆盖变更留痕；供应商 `performance_score` 是业务绩效，不是数据质量分 |

### 3.4 G-A 取证链：为什么不是「规则模型」覆盖，而是单据层覆盖

**先回答「规则模型」这一问**：平台里叫得上「规则」的三个对象都不管供应商条款——

| 对象 | 实际职责 | 能否承载「供应商 × 采购组织 → 条款」 |
|---|---|---|
| `config_rule` / `config_rule_term` | 商品**配置规则**（挂 `item_structure`，做选配约束/互斥/必选） | 不能：主体是物料结构，不是业务伙伴 |
| `pricing_determination` | **销售侧**取价过程（`sales_org_id` × 单据类型 × 基准日 → 价目表 + 查找序列） | 不能：无 `purchase_org_id` 轴，无条款字段 |
| `rule_center_view` | 只读汇总视图（把 BO 校验、单据流、审批、控制参数、行类型、状态机、编号、校验默认值、寻源、通知、集成、反向合同、合同条款等规则源聚合展示） | 不能：视图不承载数据，也不提供「条件 → 条款赋值」的执行入口 |

**真正的覆盖方式是三层逐级带出（已核验）**：

```
purchase_contract（supplier_account_id + purchase_org_id + purchase_legal_entity_id
                   + payment_term_id + currency_id + incoterm_code
                   + effective_from/to + amount_limit + status）
        │  default_resolvers.resolve_purchase_contract_header
        ▼
purchase_order（自带 purchase_org_id / payment_term_id / currency_id / incoterm_code / contract_id）
        │  VendorPaymentTermService
        ▼
vendor_invoice（显式 → PO.payment_term_id → vendor_account.default_payment_term_id → 即期）
```

价格轴另有一条：`rate_table` 带 `owner_org_id` + `party_id`，采购价目表本身就能按「采购组织 × 供应商」建行，`rate_record` 再按生效期切片。

**因此「同一供应商在两个采购组织下条款不同」是今天的既有能力**：建两份合同（各自 `purchase_org_id` + 条款 + 生效期），PO 自动带出，无需改主数据。

**剩余缺口收窄为一条**：`vendor_account` 只有单一 `default_payment_term_id`，所以「**无合同、且录单人不手工选条款**」时，两个采购组织会拿到同一默认值。这是默认值便利性，不是表达力缺口——用户始终可以在合同或 PO 上显式给值。

**为什么不建 `vendor_purchasing_org`**（与客户侧 `customer_sales_org` 的差异）：

1. 客户侧建覆盖表，是因为「同一客户在不同销售组织下价目表/税/条款不同」是**分销常态**，且没有合同必然存在；供应商侧条款差异几乎总是**合同驱动**（有合同才有价格和账期谈判）。
2. 发票匹配模式与容差归 `vendor_account` 单层，是**风控口径**：容差按组织分化会让同一次三单匹配在不同 BU 得出不同结论，破坏对账一致性。
3. 建空表的成本是永久的（表单、权限、校验、迁移、报表口径），收益只是省一次录单选择。

---

## 4. 建议（可直接落为默认值）

| # | 建议 | 头部依据 | 置信度 | 待确认方 |
|---|---|---|---|---|
| R1 | **不新建主数据域**；本文件只用于回答「有没有漏域」，不产出新 spec | 10/10 域已覆盖（schema 核验） | 高 | — |
| R2 | 客户/供应商**维持 party + relation + account + sales_org 四层**，0 改动 | SAP BP + 销售区域 / Oracle TCA | 中高 | 客户域 owner |
| R3 | 地点**维持单一 `location` 树**，门店属性走 `store_profile`（零售 R1） | D365 site+warehouse / Shopify location | 中高 | 零售 R1 owner |
| R4 | 计量**不新增对象**；包装层级语义归商品 spec M1 | SAP T006/T006D/MARM | 高 | 商品 spec owner |
| R5 | 组织**维持单表多职能**；不为对标 SAP 拆公司代码/工厂/销售组织/采购组织 | Workday worktag / SAP 分设对比 | 高 | 平台架构 owner |
| R6 | **撤销 G-A**：供应商组织级条款由「合同头 → PO → 发票」逐级带出，**不建** `vendor_purchasing_org`；仅「按组织默认条款」保留为 P3 | `purchase_contract` + `default_resolvers` + `VendorPaymentTermService`（已核验） | 高 | 采购域 owner（待你确认无「必须默认」用例） |
| R7 | `org_functions` 补进 schema 真源（技术债） | 直接读 schema 缺失 | 高 | 平台架构 owner |
| R8 | 税**不补管辖区**、币种**不补三角换算**；两者边界已写死 | `tax_code` 边界注释 / `currency_rate` 四值 | 高 | 财务/税务 owner |
| R9 | 主数据分发**不建通用框架**，按域补薄表（商品已由 `item_listings` 起步） | 无头部通用对象；均为按域实现 | 中 | 零售/商品 owner |

---

## 5. 与其它 spec 的边界

| 文档 | 关系 |
|---|---|
| [spec-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-item-master-data-2026-12-13.md) | 商品域字段级权威；本篇不重复商品域结论，只确认「除商品外无整域缺失」 |
| [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) | 零售 R1 `store_profile`（G-D）、R3 价格促销、R2 `item_listings` 分属其域，本篇只做引用 |
| `research-customer-lifecycle-fusion-2026-12-04.md` | 客户当事人/账户/站点模型的原始取证（Oracle TCA） |
| `research-customer-master-data-object-model-2026-11-21.md` | 客户 BP 四层建模的来源 |
| `research-hcm-m0-core-master-data-benchmark-2026-12-08.md` | 组织/岗位/职级/编制的对标依据（Workday / SuccessFactors / 北森） |
| `research-supplier-org-approval-2026-12-04.md` | 供应商组织与审批链的原始取证 |

---

## 6. 关键判断的推理摘要（便于复核）

- **为什么说「无整域缺失」**：按「身份 / 地点 / 组织 / 计量 / 价格 / 税 / 币种 / 条款 / 人员 / 字典」十个域逐一在 `meta/schemas/` 找到承载对象，且都有写入路径（非只读投影）。唯一未落 yaml 的是 `org_functions`（G-B）。
- **为什么不做 vendor_purchasing_org（v1.1 更新）**：客户侧的 `customer_sales_org` 是分销常态所需（同一客户在不同销售组织下价目表/税/条款不同，且无合同必然存在）；供应商侧条款差异几乎总是合同驱动——`purchase_contract` 已能按「供应商 × 采购组织 × 生效期」表达并自动带到 PO，价格由 `rate_table(owner_org_id, party_id)` 表达。剩下只有「无合同时的默认值」，属便利性。详见 §3.4。
- **为什么「门店不是地点域的新对象」**：`location.warehouse_role` 已含 `store`，库存余额键已含 `location_id`。再建 `store` 会让「门店收货」同时出现 `location_id` 与 `store_id` 两个外键，破坏单一地点口径。
- **为什么法人不建映射表**：`org_legal_entity` 是视图且谓词为「存在 legal_entity 职能」，说明平台已选定「法人即组织」，映射表会与视图冲突（同一事实两种表达）。

---

## 7. 未验证缺口（本轮限制，需后续取证）

| # | 未验证项 | 影响 | 建议核验方式 |
|---|---|---|---|
| U1 | SAP BP 四个角色（客户/供应商各两个）的技术标识与「一实体多角色」的官方原文 | Q1 的 SAP 依据强度 | 查 SAP Help「Business Partner / Roles」原文 |
| U2 | D365 `DirPartyTable` / `CustTable` / `VendTable` 的表名与「party 共享」的官方表述 | Q1 的 D365 依据 | 查 MS Learn「Party and party roles」 |
| U3 | Shopify 是否把 UOM 作为一等主数据（当前判断：不是，UOM 只是商品字段） | Q3 的 Shopify 侧依据 | 查 Shopify Help「Units」 |
| U4 | 国内 3 家（银豹/思迅/海鼎）是否提供「供应商按组织差异化条款」 | R6 的国内依据 | 查帮助中心「供应商档案 / 采购组织」 |
| U5 | ~~`org_functions` 建表位置与级联现状~~ | ✅ 已核验：`v073__create_org_functions` 迁移建表 + `org_function_service` + `meta/api/org_function_api.py`，有意绕过 CRUD 管线 | 已闭合 | — |
| U6 | 是否存在未发现的「客户信用」草案（`customer_credit*` 已确认无 schema） | G-F 的边界 | 检索 `docs/specs/` 关键词「信用 / credit」 |
| U7 | 门店可售（`item_listings`）是否已覆盖「总部下发、门店不可改」的治理语义 | G-E 的范围 | 对照零售 R2 草案 |
| U8 | 「按采购组织默认条款」是否真的无业务诉求（决定 G-A 剩余缺口是 P3 还是关闭） | R6 的唯一未决项 | 询问采购业务：是否存在「大量无合同小额采购、且不同 BU 账期必须不同」的场景 |

> 以上 U1–U4 属外部取证，不影响本轮「做/不做」的裁决方向（结论均可在置信度降一级后成立）。U5 已闭合；U6/U7 属仓内取证，进入 P2 前补齐。U8 是 R6 的唯一未决项，等你确认。