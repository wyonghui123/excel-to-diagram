# 供应链 · 销售相关主数据研究（研究 v1.0，2026-12-19）

> 状态：**研究 v1.0（只读盘点，未改代码）**。
> 实现规格：[spec-scm-sales-master-data-2026-12-19.md](spec-scm-sales-master-data-2026-12-19.md)（P0 真源回补 + P1 供应商物料信息 / 采购单位，v1.3 验收见其 §7）。
> 承接：[research-master-data-landscape-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-master-data-landscape-2026-12-13.md)（非商品域 10/10 覆盖结论）、[spec-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-item-master-data-2026-12-13.md)（商品主数据）、[research-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-item-master-data-2026-12-13.md)（商品对标）。
> 取证方式：① 只读查询 `meta/architecture.db`（`mode=ro`，2026-12-19，未写库）；② 直接读 `meta/schemas/*.yaml` / `meta/schemas/generated_schema.sql`；③ 读 `meta/services/*` 与既有 `docs/specs/*`。外部对标结论复用仓内既有研究（未重新抓取官方文档）。
> 边界：只回答「供应链销售相关主数据**已有什么、缺什么、口径冲突在哪、先补什么**」；不写 DDL、不预估工时。建表仍走 YAML 真源 → `sync_schema --generate` → 迁移。

---

## 0. 结论先行

1. **没有整域缺失**：物料、业务伙伴（客户/供应商）、地点/组织、计量、价格、税、币种、付款/贸易条款、寻源、促销、返利、库存/履约策略、承运商与运输主数据、渠道商品，均有 schema 落地；不需要另起主数据大域。
2. **真正「缺对象 / 缺参数」集中在 3 处**：
   - **供应商-物料信息记录**（供应商 × 物料 × 组织/地点：提前期、MOQ、采购单位、供应商料号、首选货源等）——目前只有询价响应行 `supplier_response_lines`（0 行）、寻源规则行 `sourcing_rule_lines`（0 行）与协议价 `rate_tables`，没有稳定的主数据载体。
   - **物料计划/补货参数**（提前期、安全库存、批量/再订货规则等）——`items` 只落 ABC 分类 / 最小起订量 / 订单倍数（且实库全空），`items.yaml` 注释明确把「采购/销售/库存/质量域参数」推到 `item_attribute_values`，但该分层值表 0 行、属性字典只有 1 条场景测试定义，**实际链路未启用**。
   - **销售范围维度**（销售组织 × 分销渠道 × 产品组）——`customer_sales_orgs` 仅按 `sales_org_id` 单维覆盖，`division` 只挂在订单行 `division_code`；是否补渠道/产品组需业务裁决（对标差距，非立即缺口）。
3. **建模完成度 ≠ 运行成熟度**。主库当前基本是演示/测试数据：物料 43（其中销售单位仅 3/43、税分类 0/43、ABC 分类 0/43、最小起订量 0/43、保质期 0/43）、客户 9、供应商 2、费率表 2 / 费率记录 11、定价确定规则 3、税码 6 / 税率 6、税分类 3、UOM 14、库位 5；而**寻源/供应商资质/采购合同/促销/返利/客户信用/库存策略/门店履约档案/承运商/运输/渠道上架全部 0 行**。同一库已有采购订单 23、销售订单 19 —— 单据在跑，但策略/协议类主数据尚未启用。
4. **最大的治理缺口是「元数据真源漂移」**（P0）：采购取价与寻源授标实际读写的
   `rate_tables.scope_bo / supplier_party_id / source_negotiation_id`、
   `rate_records.qty_from / qty_to / ship_to_location_id / source_response_line_id`
   只在 DB / 迁移（v179、v325）存在，**未在 `rate_table.yaml` / `rate_record.yaml` 声明、未进 `generated_schema*.sql`**；
   服务还读写一张**没有任何 YAML schema** 的 `purchase_pricing_determinations` 表。
   漂移测试只拦截 missing_columns / type_mismatch / check_missing，**不拦截 DB 多出来的列**，因此被静默放过。
5. **单一事实冲突/边界 6 处**（详见 §4）：协议对方三套标识（`party_id` / `supplier_party_id` / 费率记录 JSON 键 `customer_account_id`）；销售单位双源（`items.sales_uom` vs `item_uom_conversions.is_sales_uom`，已有 I-10 守卫）；「安全缓冲」双概念（全渠道 `inventory_policies.safety_buffer_*` vs 渠道上架 `channel_listings.safety_stock_buffer`）；促销/返利不接入销售订单取价；`tax_classification_id` 无人消费（税码仍手选）；`item_attribute_values` 无 `tenant_id`（PG RLS phase0 待拍板）。
6. **建议优先级**：
   - **P0（口径/真源治理）**：回补采购定价 YAML 真源列与 `purchase_pricing_determinations`（或将迁移扩展显式白名单化）；统一 `rate_tables` 协议对方字段语义；补客户销售组织字段「消费方契约表」。
   - **P1（真缺口）**：供应商-物料采购信息记录；物料采购/销售/计划参数启用（含 `item_attribute_values` 租户化与字典种子）；主数据种子补齐（让定价/寻源/税分类有可验证样例）。
   - **P2（按业务触发）**：销售范围（渠道×产品组）维度；补货/MRP 计划主数据；促销/返利与订单取价边界裁决；税分类→税码确定；主数据分发/生效范围（landscape G-E）。
   - **明确不重做**：客户信用（`customer_credit_profiles / check_logs / release_requests` 已建，0 行，另有专项 spec）；供应商信用（在途研究）；税务管辖区不做；多组织 release 不做。

---

## 1. 范围与判定口径

**纳入（供应链与销售业务共同引用的主数据）**

| 分组 | 对象 |
|---|---|
| 物料 | `items`、`item_groups`、`item_structure*`、`item_uom_conversions`、`item_xrefs`、`item_barcodes`、`item_listings`、`item_attribute_values`、`attribute_definitions` |
| 业务伙伴 / 销售组织 | `parties`、`party_relations`、`parties`、`customer_accounts`、`customer_sales_orgs`、`vendor_accounts`、`customer_credit_profiles`、`salespersons`、`territories`、`*_assignments`、`divisions` |
| 价格 / 促销 / 返利 | `rate_tables`、`rate_records`、`rate_types`、`pricing_determinations`、`pricing_periods`、`external_rate_sources`、`rate_cards`、`promotions`、`promotion_rules`、`promotion_scopes`、`benefit_rates`、`rebate_contract*`、`rebate_condition`、`rebate_eligibility` |
| 采购寻源 / 供应商 | `sourcing_mode_policies`、`sourcing_rules`、`sourcing_rule_assignments`、`sourcing_rule_lines`、`supplier_qualification`、`supplier_lifecycle_process`、`supplier_negotiations*`、`supplier_responses*`、`purchase_contracts*`、`purchase_pricing_determinations`（DB-only） |
| 库存 / 履约 / 物流 / 渠道 | `inventory_policies`、`location_fulfillment_profiles`、`batch_selection_policies`、`delivery_restrictions`、`locations`、`location_classes`、`carriers*`、`transport_*`、`channel_shops`、`channel_listings`、`member_channel_capabilities`、`store_profiles`、`delivery_slots` |
| 基础字典 | `uoms`、`uom_groups`、`uom_conversions`、`currencies`、`currency_rates`、`tax_codes`、`tax_rates`、`tax_classifications`、`payment_terms`、`incoterms` |

**不纳入**：库存余额/流水、订单/收货等交易单据、质量检验执行、财务凭证（仅作为主数据消费方观察）。

---

## 2. 实库盘点（`meta/architecture.db` 只读，2026-12-19）

### 2.1 行数快照（关键对象）

| 对象（表） | 行数 | 备注 |
|---|---:|---|
| `items` / `item_groups` / `item_structures` / `item_uom_conversions` | 43 / 3 / 14 / 4 | 物料域有数据；分组仅 `FEIG1`（前端验证）、`TEST`、`SUBCONTRACT_FEE`（委外加工费） |
| `item_xrefs` / `item_barcodes` / `item_listings` / `item_attribute_values` | 0 / 0 / 0 / 0 | 客/供/造件号、条码、门店上架、分层参数全部未启用 |
| `attribute_definitions` | 1 | 仅 `scn_finish`（场景-表面处理），无采购/销售/计划参数字典 |
| `parties` / `party_relations` / `party_groups` | 19 / 16 / 4 | 含个人客户·李明、个人供应商·王芳、场景客户 A~D |
| `customer_accounts` / `customer_sales_orgs` / `vendor_accounts` | 9 / 2 / 2 | 2 条客户销售组织差异行（客户 20/22 × 销售组织 318），覆盖字段为空 |
| `customer_credit_profiles` | 0 | 信用主数据已建模未用（另有专项 spec） |
| `salespersons` / `territories` / `customer_salesperson_assignments` / `territory_account_assignments` / `salesperson_territory_assignments` | 3 / 7 / 5 / 4 / 0 | 区域-人员分配尚未建立 |
| `divisions` | 3 | `DEFAULT` + 场景启用/停用各 1 |
| `rate_tables` / `rate_records` / `rate_types` / `pricing_determinations` | 2 / 11 / 8 / 3 | `PL_STD`、`CP_CONSIGN_2026`；规则 `PD_STD` / `PD_SQ_STD` / `PD_SQ_SVC` |
| `pricing_periods` / `external_rate_sources` / `rate_cards` / `rate_card_lines` | 0 | 价格附加组件均未启用 |
| `promotions` / `promotion_rules` / `promotion_scopes` / `benefit_rates` | 0 / 0 / 0 / 0 | 零售促销主数据未启用 |
| `rebate_contract` / `rebate_contract_type` / `rebate_condition` / `rebate_eligibility` | 0 / 1 / 0 / 0 | 仅 1 条返利类型字典 |
| `sourcing_mode_policies` / `sourcing_rules` / `sourcing_rule_assignments` / `sourcing_rule_lines` | 0 / 0 / 0 / 0 | 供应方式与寻源规则未启用 |
| `supplier_qualification` / `supplier_lifecycle_process` / `supplier_negotiations*` / `supplier_responses*` / `purchase_contracts*` | 0（全组） | 供应商准入、谈判询价、采购合同均未启用 |
| `purchase_pricing_determinations` | 0 | **DB 有表，无 YAML schema** |
| `purchase_orders` / `purchase_order_lines` / `sales_orders` / `sales_order_lines` | 23 / 22 / 19 / 20 | 交易单据已有演示数据 |
| `inventory_policies` / `location_fulfillment_profiles` / `batch_selection_policies` / `delivery_restrictions` | 0 / 0 / 0 / 0 | 全渠道库存策略、门店履约档案未启用 |
| `locations` / `location_classes` | 5 / 1 | `SITE-SH`、`WH-SH-01`、`WH-SH-02`、`ZONE-A`、`BIN-A-01`；`warehouse_role` 全部为空 |
| `carriers` / `carrier_capability` / `carrier_transport_modes` / `transport_services` | 0（全组） | 承运商/运输主数据未启用 |
| `channel_shops` / `channel_listings` / `member_channel_capabilities` / `store_profiles` / `delivery_slots` | 0（全组） | 渠道/门店扩展未启用 |
| `uoms` / `uom_groups` / `uom_conversions` | 14 / 4 / 9 | 含 `FEA`（测试夹具）、`pallet` 等 |
| `currencies` / `currency_rates` | 39 / 2 | 汇率仅 2 条 |
| `tax_codes` / `tax_rates` / `tax_classifications` | 6 / 6 / 3 | 税分类：`VAT_STD_CUST`（客户）、`VAT_STD_SUPP`（供应商）、`VAT_ITEM_STD`（物料） |
| `payment_terms` / `incoterms` | 1 / 11 | 付款条件仅 `NET30` |

菜单/权限侧：`menus` 共 453 条，其中匹配物料/客户/供应商/价格/促销/返利/寻源/库存/履约/信用/税/币种/承运/渠道等关键词的 120 条（如 `item-list`、`customer_account-list`、`vendor_account-list`、`rate_table-list`、`rate_record-list`、`pricing-price`、`promotion-list`、`rebate_contract-list`、`customer_credit_profile-list`、`sourcing-rule-list`、`sourcing_mode_policy-list`、`supplier_qualification-list`、`carrier-list`、`transport_service-list`、`inventory_policy` 关联菜单等）；`permissions` 共 2838 条。**「建表有、菜单有、数据空」是当前主数据的主要矛盾。**

### 2.2 物料主数据字段质量（`items` 43 行）

| 字段 | 非空行数 | 判读 |
|---|---:|---|
| `item_group_id` | 43 | 有值；但分组字典只有 3 条测试/委外分组 |
| `base_uom` | 43 | 有值（`FEA` 等） |
| `sales_uom` | 3 | 销售单位基本未维护 |
| `tax_classification_id` | 0 | 税分类未绑定（3 条税分类种子未被引用） |
| `abc_class` | 0 | ABC 分类未维护 |
| `min_order_qty` | 0 | 全局最小起订量未维护 |
| `order_multiple` | 0 | 订单倍数未维护 |
| `shelf_life_days` | 0 | 保质期未维护；`batch_tracked` / `serial_tracked` 字段存在 |
| `status` | 43 | 有值 |

### 2.3 价格主数据样本（证明链路可用）

- `rate_tables`：2 条（`PL_STD`、`CP_CONSIGN_2026`），`type=standard`，`scope_bo='sales_order'`，`party_id` / `supplier_party_id` / `owner_org_id` 均为空；DB 存在 YAML 未声明的 3 列：`scope_bo`、`supplier_party_id`、`source_negotiation_id`。
- `rate_records`：11 条，`keys` 为 JSON，可同时表达物料级与客户-物料级价目，以及行折扣/附加费：
  - `keys={"item_id":2}` → `rate=12.5`（`RT_LIST_PRICE`）
  - `keys={"customer_account_id":4,"item_id":2}` → `rate=10.0`（`RT_LIST_PRICE`，客户专属价）
  - `rate_type_id=2`（`RT_DISC_LINE`）→ `5.0`；`rate_type_id=3`（`RT_SURCHARGE_LINE`）→ `2.0`
  - DB 存在 YAML 未声明的 4 列：`qty_from`、`qty_to`、`ship_to_location_id`、`source_response_line_id`
- `pricing_determinations`：3 条（`PD_STD` / `PD_SQ_STD` / `PD_SQ_SVC`）。

---

## 3. 对标差距（复用仓内既有 benchmark 结论）

| 能力 | 头部做法（SAP MM/SD、Oracle Fusion SCM/OM、D365 SCM） | 我们的现状 | 判定 / 建议 |
|---|---|---|---|
| 物料多视图参数 | 物料主数据按采购/销售/计划/库存/会计视图维护（采购单位、提前期、MOQ、安全库存、批量、销售组织级数据） | `items` 锚 + 少量全局字段（ABC、min_order_qty、order_multiple）；采购/销售/库存/质量参数设计落 `item_attribute_values` 但字典未建、值 0 行；`items` 注释声明多组织 release 不做（`org_scope: global`） | **缺口 P1**：先定义物料计划参数字典 + 读写链路；仓库/组织级计划参数按业务触发再评估 |
| 供应商-物料信息记录 / 货源清单 | SAP 采购信息记录（EINA/EINE）+ 货源清单/配额；Oracle Approved Supplier List / Supplier Item；D365 贸易协议 + 供应商物料 | `sourcing_rules` / `sourcing_rule_lines`（优先级/配额/资格）已建模但 0 行；`supplier_response_lines` 有 `lead_time_days` / `moq` / `unit_price`，但只属询价/核价中间结果；`rate_tables` 承载协议价/报价（字段未入 YAML）；`item_xrefs` 可放供件号但 0 行 | **缺口 P1**：增加稳定的「供应商-物料采购信息」主数据（或明确以「寻源规则行 + 合同 + 费率表 + item_attribute_values」组合替代，并补齐提前期/MOQ 的存放处） |
| 客户/销售范围管理 | SAP 客户主数据销售范围（销售组织 × 分销渠道 × 产品组）；Oracle 客户账户 + 站点/业务单元；D365 客户 + 法人设置 | `party → party_relation → customer_account → customer_sales_org` 四层已同构 BP；`customer_sales_org` 仅按 `sales_org_id` 覆盖 5 个字段；`division` 存在但只落订单行 `division_code`；无分销渠道对象 | **P2 评估**：不要为对标硬加维度；先补齐既有组织覆盖字段的消费与校验，渠道/产品组按真实业务触发 |
| 价目表 / 定价条件 | SAP 条件记录 + 存取顺序；Oracle 价目表；D365 价目表/贸易协议 | `rate_tables` / `rate_records` / `rate_types` / `pricing_determinations` 完整（价目表、行折扣/附加、阶梯、销售组织作用域、草稿-审批发布）；采购买方侧依赖迁移列与 DB-only 表 | **结构完整**；P0 修元数据真源漂移与协议对方字段口径 |
| 促销 / 返利 | SAP 促销/返利协议；Oracle 促销与返利 | `promotions/promotion_rules/promotion_scopes` + `promotion_evaluator` 服务零售 POS；`rebate_contract/condition/eligibility` + 计提结算独立；**均不写 rate_record，也未接入销售订单取价**（订单定价只走 `pricing_determination_service` / `rate_table`） | **P2 边界裁决**：明确促销/返利是否作用于 B2B 销售订单，以及叠加顺序与留痕；否则同一让利存在两套口径 |
| 计划 / 补货 | SAP MRP 视图（安全库存、再订货点、批量、提前期）；Oracle Min-Max / planning parameters | 无物料计划参数主数据；零售侧仅控制参数 `retail.restock_lead_days` / `retail.auto_replenish`；`inventory_policies` 是全渠道展示锁/安全缓冲/可售比例策略，不是采购补货策略 | **缺口 P1/P2**：与「供应商-物料提前期」一并设计；不要复用全渠道安全缓冲冒充 MRP 安全库存 |
| 客户信用 | SAP 信用管理；Oracle 信用检查 | `customer_credit_profiles / check_logs / release_requests` 已建模（0 行），另有 2026-12-18 spec | **已有模型，不重复立项**；种子与启用按信用专项推进 |
| 库存 / 履约 / 承运 / 渠道 | 仓储/门店履约档案、承运商与运输服务、渠道商品映射 | `inventory_policies`、`location_fulfillment_profiles`、`batch_selection_policies`、`delivery_restrictions`、`carriers*`、`transport_*`、`channel_listings` 等 schema 齐全但 0 行；WMS 主数据另有专项 spec | **模型完整，P2 种子/启用**；先补演示种子再谈流程验证 |
| 税收 / 币种 / 条款 / 计量 | 税分类 + 税码 + 税率；币种 + 汇率类型；付款/贸易条款；单位三层换算 | 模型完整（税分类 3 条、税码/率 6/6、币种 39、UOM 14）；税分类字段无任何消费者；付款条件仅 `NET30` | 已建；**税分类接线（P2）/ 种子补齐（P1）** |

---

## 4. 单一事实审视（SS）

| 编号 | 事实点 | 现状证据 | 风险 | 建议 |
|---|---|---|---|---|
| **SS-01** | 「协议对方」引用口径 | `rate_tables` 同时有 `party_id`（YAML）与 `supplier_party_id`（迁移列）；采购取价/授标按 `supplier_party_id` 匹配，写入亦用 `supplier_party_id`；销售价目通过 `rate_records.keys` 中的 `customer_account_id` 引用客户；`rates` 无外键（C-T0-6 零主数据依赖） | 同一客户/供应商在系统里有 party / customer_account / supplier_party 三种标识，双列并存且无判据；主数据合并、改名、失效时引用校验缺口 | 统一并写入规格：交易与客户价采用 `customer_account_id` / `supplier_account_id`，伙伴/协议层采用 `party_id`；`rate_tables` 只保留一列协议对方或明确 `party_id` 与 `supplier_party_id` 的语义与优先级；服务层补存在性校验 |
| **SS-02** | 物料销售单位双源 | `items.sales_uom`（主表）+ `item_uom_conversions.is_sales_uom`（换算行）；既有 I-10：`sales_uom` 非空必须等于 `base_uom` 或指向 `is_sales_uom=true` 的换算行；M-4 有回填口径 | 双写漂移（改一侧不改另一侧会破 I-10）；数据侧 `sales_uom` 仅 3/43、换算仅 4 行，守卫覆盖与存量回填需核对 | 保留现有单一裁决（I-10 守卫 + 服务层写路径强制），补「存量/导入/BO 直写」统一校验与数据体检；不新增第三处销售单位字段 |
| **SS-03** | 客户销售组织默认值层级 | `CustomerSalesOrgService.resolve`：组织差异行（`customer_sales_orgs`）→ 账户默认（`customer_accounts`）；`default_resolvers.resolve_customer_sales_org` 再以单据类型 `control_parameters` 兜底。实际消费：订单头只取 `payment_term_id` / `incoterm_code`（`ORDER_DEFAULT_FIELDS`）；定价服务单独以 `fields=('rate_table_id',)` 读取；`currency_id`、`tax_classification_id` 无消费者 | 同一字段被不同服务以不同 fields 读取，回退链容易被各自实现改写；客户价目表/税分类/币种「维护了不生效」 | 形成「字段 → 消费方 → 优先级」契约表并入规格与测试：客户销售组织 → 客户账户 → 控制参数；补齐 `currency_id` / `tax_classification_id` 的消费或明确标注仅预留 |
| **SS-04** | 「安全缓冲 / 安全库存」多概念同名 | 全渠道：`inventory_policies.safety_buffer_qty / safety_buffer_ratio / safety_buffer_days`（`location_fulfillment_profiles.default_safety_buffer_qty` 兜底）；B2C 渠道：`channel_listings.safety_stock_buffer`（`omni_atp_service` 用于平台可售扣减）；零售补货：`retail.restock_lead_days` 控制参数 | 「安全库存」一词覆盖三种语义（全渠道可售缓冲 / 渠道上架保留 / 补货提前期），新建 MRP 参数时极易误接到 `inventory_policies` | 命名与文档区分三层语义，并在 `inventory_policy.yaml` / `channel_listing.yaml` / 控制参数说明中互相引用；MRP 安全库存若建，必须是独立字段并写明关系 |
| **SS-05** | 促销 / 返利 vs 费率记录 | `promotion_service` 明确「唯一求值入口 `evaluate_line`」且「不写 `rate_record`」；`promotion_evaluator` 仅被 `retail_price_quote` / `retail_actions` 等零售路径引用；`pricing_determination_service` 与 `sales_order_pricing_service` 均不引用 promotion；返利走 `rebate_contract → accrual → settlement`，不进订单取价 | 销售订单（B2B）与零售 POS 的让利口径分裂；同一商品同一时间在 POS 有促销价、订单无促销；返利成本不进入价格留痕 | 由产品/规格明确：① 促销是否只限零售；② 是否将促销/返利作为定价过程步骤；若纳入，固定顺序（价目 → 折扣/附加 → 促销 → 返利）并在 `price_trace` 留痕 |
| **SS-06** | 税分类字段无消费者 | `items.tax_classification_id`、`customer_accounts.tax_classification_id`、`vendor_accounts.tax_classification_id`、`customer_sales_orgs.tax_classification_id` 均有列；`tax_classifications` 有 3 条种子（客户/供应商/物料）；`tax_guard_service` 只校验 `tax_rates` 与 `tax_code_id`；实库这些字段全空 | 「税分类」是假主数据（维护后不影响税码），与「税不进定价」的边界叠加后容易误解为已有自动税码确定 | 明确二选一：实现 `税分类 × 商品/客户/供应商 → 税码` 的确定规则并接订单/发票默认；或在 schema 注释标「仅预留，当前不参与税码确定」，并补消费约定 |
| **SS-07** | `item_attribute_values` 租户隔离与分层 | `item_attribute_values.yaml`：`tenancy: exempt`、无 `tenant_id`、`org_scope: global`、L0/L2（`org_id` 为空/非空）两因子；`attribute_provider` 对 item 形状用 `tenant_condition`，但表无 `tenant_id` 可加；`docs/specs/spec-tenant-pg-rls-2026-12-16/phase0-decisions.md` 已建议「并入租户表」待拍板 | 作为「采购/销售/计划参数」落点启用后，主数据值表无直接租户列，隔离依赖父表与应用层；跨租户风险与 PG RLS 迁移阻塞 | 启用前先拍板租户化（补 `tenant_id` + 复合唯一，迁移回填）或在规格中明确平台级限制与访问守卫；与 PG RLS phase0 一起收口 |
| **SS-08** | 币种引用双口径 | `rate_tables.currency`（文本 code，刻意零外键 C-T0-6）与 `customer_sales_orgs.currency_id` / `customer_accounts.default...` 体系（id 引用）并存；`currencies` 同时有 id 与 code；`rate_records.currency` 亦为 code | 价格主数据写 `USD`、客户主数据写 `currency_id`，两个入口都合法但校验面不同；多币种取价与折算链需要转换 | 不改定价元模型零主数据依赖的决策，但约定「引用主数据的一律 id；标识性字段（价格/费率表）允许 code，并在服务层校验 code 存在」；写测试固化 |

---

## 5. 元数据模型驱动审视（MD）

| 编号 | 审视点 | 证据 | 建议 |
|---|---|---|---|
| **MD-01** | YAML 声明 ≠ DB 实际列（真源漂移） | 对比 `meta/schemas/generated_schema.sql` 与 DB：`rate_tables` 多 `scope_bo / supplier_party_id / source_negotiation_id`；`rate_records` 多 `qty_from / qty_to / ship_to_location_id / source_response_line_id`；`purchase_pricing_determinations` 表在 DB 存在、**无 YAML schema、无 generated DDL**；`purchase_pricing_service` 明确查询这 4 张/列（`scope_bo='purchase_order'`、`supplier_party_id`、`qty_from/qty_to/ship_to_location_id`、`purchase_pricing_determinations.agreement_scope/base_date_*`）；`supplier_award_service` 写入这些列；`test_schema_migration_drift.py` 只查 `missing_columns` / `type_mismatches` / `check_missing` / `missing_tables`，**不查 DB 多余列** | P0：把这 7 列回写 `rate_table.yaml` / `rate_record.yaml`，补 `purchase_pricing_determination.yaml`（或明确归为「迁移扩展白名单」并补文档/测试）；重新生成 `generated_schema.sql` / `generated_schema_pg.sql`；drift 测试加「DB 多余列 ∈ 白名单」校验，防止再次静默漂移 |
| **MD-02** | 迁移-only 历史列 | `uoms.uom_type`、`customer_accounts.customer_type`、`vendor_accounts.vendor_type` 为 DB 有、YAML 无的旧迁移遗留列 | 低优先：在 YAML 注释标注遗留或补字段后退役；纳入同一波 drift 白名单治理 |
| **MD-03** | 属性字典与参数初始化缺失 | `items.yaml` 头部声明「采购/销售/库存/质量域参数落 `item_attribute_values`」；但 `attribute_definitions` 仅 1 条场景定义、`item_attribute_values` 0 行；无 `lead_time` / `safety_stock` / `purchase_uom` 等字典码；`item_structure_line` 等变体/结构链路依赖属性值（见 item spec I-23） | P1：定义物料供应链/销售参数字典（编码、类型、单位、分层规则、必填场景），补种子与 `attribute_value_service` 读写路径；若需要「组织/地点/供应商」级参数，先评估 `item_attribute_values` 仅支持 org 的 L0/L2 能力上限，再决定扩展因子或独立对象 |
| **MD-04** | 定价元模型「零主数据依赖」边界 | `rate_table.yaml` / `rate_record.yaml` 明确 currency、rate_unit、sales_org 不建外键（C-T0-6，便于配置随包交付）；但主数据引用完整性依赖服务层校验 | 保留设计；把「引用完整性校验清单」（currency code、sales_org、rate_unit、party/account、item）补到定价服务守卫与测试；不要用 DB 外键破坏配置包迁移顺序 |
| **MD-05** | 菜单/权限可达性 | 453 菜单中 120 条命中该域，关键对象均有 `*-list` 菜单（物料、客户、供应商、价目表/费率记录、促销、返利、信用、寻源、承运、运输、库存策略等）；`permissions` 2838 条 | 菜单侧无明显缺口；优先补「演示/默认租户种子」，否则页面全空无法验收（可参考 HCM v622 的演示租户种子模式：前置缺失则跳过、不造脏数据） |
| **MD-06** | 主数据变更与交易快照边界 | 交易行已有快照字段（如 `sales_order_lines` 的单价/税率/单位快照由既有订单域承担）；主数据侧 `items.status`、`rate_tables.status(draft/approved/inactive)`、促销状态机均明确生效/审批 | 新补的主数据对象（供应商-物料信息、计划参数）需明确「生效期 + 停用/删除策略 + 交易行快照口径」，避免回改历史订单成本/价格 |

---

## 6. 建议优先级（供后续细化 spec）

### P0（口径与真源，先行收敛、零新表）

1. **采购定价元数据回补**：`rate_table.yaml` / `rate_record.yaml` 补声明迁移列；新增 `purchase_pricing_determinations` schema（或正式登记为迁移扩展并文档化）；重生成 schema 与漂移测试增强（DB 多余列白名单）。
2. **协议对方字段统一**：明确 `rate_tables.party_id` 与 `supplier_party_id` 的语义/去留；若合并，迁移回填 + 服务改造；补充引用校验。
3. **客户销售组织消费契约表**：`customer_sales_orgs` 5 个覆盖字段逐一列「是否有消费者、回退优先级、是否测试覆盖」，据此决定 `currency_id / tax_classification_id` 接线或标注预留。

### P1（主数据缺口与可用性）

1. **供应商-物料采购信息（采购信息记录）**：建议建模 `supplier_item`（或 `item_supplier_info`）；建议至少包含：`supplier_account_id/party_id`、`item_id`、`purchase_org_id`、`site/location_id`（可空）、`supplier_part_no`（或复用 `item_xrefs` 并定唯一口径）、`purchase_uom_id`、`currency_id`、`lead_time_days`、`moq`、`order_multiple`、`min_pack_qty`、`valid_from/to`、`status`、`is_preferred`；**价格与阶梯不进新表**（继续用 `rate_tables`/`rate_records`，`scope_bo='purchase_order'` + `supplier_party_id`），本表只承载非价格参数并通过 `rate_table_id` 或键关联价格；与 `sourcing_rule_lines` 的分工：规则行管「选谁/比例/优先级」，信息记录管「这家供什么、多久、起订多少」。
2. **物料供应链/销售参数**：优先采用既定落点 `item_attribute_values` + `attribute_definitions`：
   - 字典建议：`lead_time_days`（提前期）、`safety_stock_qty`（安全库存）、`purchase_uom_id`（采购单位）、`sales_tax_classification_id`（若不做分类→税码则缓）、`abc_class` 已有全局列不重复；
   - 先决定租户化（补 `tenant_id`）与 L0/L2 是否足够；服务层补读写校验与回退顺序（item 级 > item_group 级，如适用）。
3. **主数据种子补齐（演示/默认租户）**：至少给 `rate_tables` 关联客户价目表、`customer_sales_orgs` 覆盖示例、税分类绑定示例、`sourcing_rules` + `sourcing_rule_lines` 示例、`supplier_qualification` 示例、`inventory_policies` / `location_fulfillment_profiles` 示例各 1 组，使定价/寻源/税分类/履约验证有据可测；采用 v622 的「前置缺失则跳过、幂等 upsert」模式。

### P2（按业务触发）

1. **销售范围维度**（分销渠道 × 产品组）：先确认业务是否有客户级渠道/产品组差异需求；无则不建（`division` 现有订单行口径保持）。
2. **计划/补货主数据**：提前期/MOQ 落 P1 后，再评估安全库存、再订货点、批量规则是否落 `item_attribute_values` 或独立 `item_planning_param`；与全渠道 `inventory_policies` 的安全缓冲、零售控制参数明确隔离。
3. **促销/返利接订单定价**：产品裁决后，作为定价过程步骤或保持零售专属；统一 `price_trace` 留痕；返利计提不混入单价。
4. **税分类 → 税码确定**：若实现，明确按「客户/供应商税分类 + 物料税分类 + 税种」匹配或作为默认带出；否则在字段描述中标注仅预留。
5. **其他既定项**：`item_attribute_values` 租户化随 PG RLS phase0 收口；主数据分发/生效范围（landscape G-E）保持 P2 评估；`uoms.uom_type` / `customer_type` / `vendor_type` 遗留列清理。

---

## 7. 本轮未覆盖 / 置信度

- 只读盘点基于 dev 主库（演示/测试数据为主），行数反映**当前演示成熟度**，不代表生产数据分布。
- 外部产品对标（SAP/Oracle/D365/国内产品）复用仓内既有 research 结论，未重新抓取官方原文。
- 未展开：信用专项（另有 2026-12-18 specs）、WMS 主数据专项、MES 主数据专项、供应商信用（研究在途）、具体实现 DDL/迁移编号。
- 下一步若立项：建议按 P0（元数据回补 + 字段口径）→ P1（供应商-物料信息记录 + 物料参数 + 种子）拆 spec 与迁移；每一步执行前先核对 `git status` 与主库只读快照口径。
