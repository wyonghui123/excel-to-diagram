# 供应链 · 销售相关主数据规格与实现方案（P0 真源回补 · P1 供应商物料信息记录与采购单位默认列）

> 版本：v1.4 · 2026-12-20
> 状态：已实现并合并 main 适配（P0 = `9fe098e2`，P1 = `dc1a2fb7`，合并 main = `fa102816`，合并适配提交见 §7；验收记录见 §7；P2 方向仅登记）
> 依据研究：[research-scm-sales-master-data-2026-12-19.md](research-scm-sales-master-data-2026-12-19.md)（SS-01~SS-08 / MD-01~MD-06 / P0-P1 建议）
> 变更：v1.1 追加 §8 审视并据其修正 D2/D3/D5，新增 D10~D13；移除 `supplier_item_info.supplier_part_no`（归 `item_xrefs`），补采购单位守卫、只读溯源列、解析冲突 fail-closed、客户销售组织消费契约表。
> 变更：v1.2 系统审视全部参数的「作用域」问题（SS-15）：`safety_stock_qty` / `lead_time_days` 属多作用域参数，不再落 `items` 物理列；T04 仅保留 `purchase_uom_id`；新增 §3.1 参数承载分层矩阵；P2 新增「作用域计划参数规则」方向；澄清 `items.min_order_qty/order_multiple`（销售口径）与 `supplier_item_infos` 同名字段（采购口径）分域并存。
> 变更：v1.3 实现收口：§3.4 勾选验收清单（T04 用例文件定名 `test_item_purchase_uom.py`）、§7 填写验收记录；实现中补充：`tenancy.py` 将 `purchase_pricing_determinations` 归平台层以保持 D1 无 `tenant_id`、`uid_type_codes.yaml` 登记 `supplier_item_infos: SII`、`drift_allowlist.json` 追加存量豁免。
> 变更：v1.4 合并 main（`2c229225` / `4f6c2d3e`）适配：main 已占用 `v624__package_deployments.py`，本 spec 迁移与测试重编号为 **v625**（`v625__scm_sales_master_data_p1.py` / `test_v625_scm_sales_master_data_p1.py`），并重生成 SQL/租户表/uid 类型码/索引与账本。
> 数据快照：主库 `meta/architecture.db` 只读盘点，2026-12-19；实现时最新迁移 `v623__hcm_labor_master_data_p1.py`（编号 v624），合并 main 后 main 已占用 `v624__package_deployments.py`，故本改动实际落 **v625**。
> 约束：YAML 是 DDL 唯一真源（先改 YAML → 重新生成 SQL/租户表清单）；禁直接 pytest（L1，统一 `test.py` / `scripts/test_entry.py`）；原生 SQL 必带 `tenant_id`；不修改既有迁移 v179/v325/v622/v623；不触碰主工作区其他 agent 的脏文件、不做主工作树 commit（无 PM 授权）。

---

## 0. 实现契约摘要

```text
目标：补齐「供应链 · 销售相关主数据」的元数据真源缺口（P0，零表结构变更）+
      两个高价值主数据能力（P1，新增 1 张租户表 + items 1 个物理列 + v625 迁移）。
范围：P0 = rate_tables / rate_records YAML 真源回补 + purchase_pricing_determination YAML 回补
          + 漂移护栏增强（DB 多余列）
      P1 = supplier_item_info（供应商-物料采购信息记录）新对象
          + items 采购单位默认列（仅 purchase_uom_id；多作用域计划参数不进 items，见 D4）
          + v625 迁移（建表/加列/回填/菜单/权限/授权）+ 生成物 + 账本 + 测试
      P2 = 仅登记（作用域计划参数规则、销售范围维度、税分类→税码、促销/返利接线、寻源联动、空表种子等）

关键决策（实现必须遵守）：
D1 purchase_pricing_determinations 以 YAML 回补为基线，字段类型/默认值严格对齐 v179 DDL；
   该表为 v179 历史表、无 tenant_id：YAML 不声明 tenancy（保持现状），不在 P0/P1 做租户化。
D2 协议对方标识层级与双列口径（SS-01）：
   - 伙伴/协议头层：rate_tables.party_id（通用：客户协议/承运商/内部通用）或
     supplier_party_id（仅 scope_bo='purchase_order'，必填 required_if）；
   - 账户/交易层：客户专属价继续由 rate_records.keys.customer_account_id 表达（既有 key_schema，不变）；
     不强制销售价目表填写 party_id；supplier_account_id 仅默认档案属性，不作 supplier_item_info 解析键；
   - 采购定价服务只按 scope_bo='purchase_order' + supplier_party_id 取数；
   - v625 幂等回填：scope_bo='purchase_order' 且 supplier_party_id 空时以 party_id 回填。
D3 采购价格事实只存 rate_tables / rate_records；supplier_item_info 不复制价格/阶梯/币种，
   仅以 rate_table_id 指针引用采购价目表（写入守卫校验同供应商 + scope/status；P2 消费优先级：
   info record 显式指针 > purchase_pricing_determinations 规则匹配，P1 不改采购取价链）；
   寻源优先级仍归 sourcing_rules，不在本对象加 is_preferred。
D4 参数按「作用域」分层承载（单一事实；不把多作用域参数钉进 items 物理列，也不进 item_attribute_values）：
   ① 物料内在/全局单值（含采购单位默认值）→ items 物理列；P1 仅新增 purchase_uom_id（可被②覆盖：SS-09）；
      采购单位默认值沿用「物料默认 > 供应商物料记录覆盖 > base_uom」权威链。
   ② 供应商×物料×采购组织（×有效期）执行参数 → supplier_item_infos（采购单位/提前期/MOQ/订单倍数/默认价目表指针）。
   ③ 多作用域计划参数（safety_stock_qty、再订货点、补货批量/批量规则、按组织/地点的计划提前期）
      → 不落 items 物理列；P2 由专用「作用域计划参数规则」承载（维度 item/item_group/org/location + 优先级 + 有效期 + 状态 + 类型化数值列），
      不复用 control_parameter_values（维度无 item/location）、不套 decision_table（无数值型 decision）、
      不复用 inventory_policies（全渠道可售安全缓冲语义）。
   ④ 既有 items 全局字段（min_order_qty/order_multiple/sales_uom/abc_class 等）不重复建、不改销售口径；
      其中 min_order_qty/order_multiple 已被 sales_order_guard_service 消费（按销售单位），与 supplier_item_infos 采购口径字段分域并存。
   items.yaml 头部旧注释同步修正；attribute_definition 边界（参与计算/需索引/被引用参数一律提为物理字段）+ 该表 tenancy exempt 维持不变。
D5 supplier_item_info 遵循采购域供应商身份口径：supplier_party_id 必填 + supplier_account_id 可空；
   purchase_org_id 可空（空=全组织通用）；tenancy: tenant，显式 org_scope: {mode: global}。
D6 v625 只种菜单/权限/授权，不塞演示主数据行；新菜单由迁移写入并登记 MIGRATION_OWNED_MENUS，
   YAML ui_view_config 仅 skip_auto_menu: true（不写 ui_view_config.menu，避免 YAML 菜单声明要求脚本侧存在）。
D7 漂移护栏增强：sync_schema.compare_schema 增加 extra_columns（DB 有、YAML 无的多余列），
   drift 测试同步 fail；历史存量多余列只允许进 meta/schemas/drift_allowlist.json 并写明原因，
   本次改动引入的多余列必须为 0。
D8 历史遗留列（scope_bo / qty_from / qty_to / ship_to_location_id / agreement_scope / status 等）
   YAML 只声明类型/约束，不新增 enum_values/CHECK，避免与既有迁移表结构产生 CHECK 漂移。
D9 既有单据行为零变化：P1 不改采购订单/销售订单/请购/寻源取价行为；新增 SupplierItemInfoService.resolve
   作为只读解析契约，真实接线放 P2。
D10 供应商料号单一事实归 item_xrefs（partner_type='vendor', partner_id=supplier_party_id）；
    supplier_item_info 不存 supplier_part_no，避免与 item_xrefs 双源（SS-10）。
D11 采购单位沿用换算守卫：items.purchase_uom_id / supplier_item_infos.purchase_uom_id 非空时须等于
    base_uom 或存在 item_uom_conversions 换算行；复用 uom_conversion_guard_service，并扩展换算行删除保护。
D12 SupplierItemInfoService.resolve：仅按 supplier_party_id + item_id + 采购组织优先级 + 业务日期解析，
    supplier_account_id 不进键；同优先级多条命中 fail-closed（SUPPLIER_ITEM_INFO_CONFLICT）；
    写入守卫校验 purchase_uom 可换算、rate_table 指针同供应商且 scope_bo='purchase_order' + approved。
D13 溯源列 rate_tables.source_negotiation_id / rate_records.source_response_line_id 声明
    semantics.readonly_always + ui.editable:false，通用 BO 不得直写（仅授标/寻源服务写入）。

任务索引：
T01 P0  rate_table.yaml / rate_record.yaml 回补 + 生成物
T02 P0  purchase_pricing_determination.yaml 新增 + 生成物
T03 P0  口径校验、客户销售组织消费契约、漂移护栏（extra_columns + allowlist）与 P0 回归
T04 P1  items.yaml 采购单位默认列（仅 purchase_uom_id）+ UI + 换算守卫
T05 P1  supplier_item_info.yaml + 只读解析服务
T06 P1  v625 迁移（建表/加列/回填/菜单/权限/授权/幂等/verify/rollback）+ 账本/生成物
T07 P1  测试矩阵、验收记录、文档索引与提交收口
P2  登记（不做）
```

---

## 1. 范围、基线与边界

### 1.1 本轮范围

| 层级 | 内容 | 是否改表结构 | 是否新增迁移 |
|---|---|---|---|
| P0 元数据真源回补 | `rate_tables` 3 列、`rate_records` 4 列、`purchase_pricing_determinations` 1 表回补进 YAML 基线 | 否（仅生成物基线补全） | 否 |
| P0 护栏 | DB 多余列漂移检测 + 存量 allowlist + 客户销售组织消费契约表 | 否 | 否 |
| P1 物料参数 | `items` 仅新增 `purchase_uom_id`（采购单位默认值）+ 采购单位换算守卫扩展；`safety_stock_qty` / `lead_time_days` 按 D4 不落 items | 是（ALTER ADD COLUMN ×1） | v625 |
| P1 新对象 | `supplier_item_info`（表 `supplier_item_infos`）+ `SupplierItemInfoService.resolve` + 写入守卫 | 是（CREATE TABLE） | v625 |
| P1 可访问性 | 菜单 `supplier-item-info-list`、权限 4 个、admin/采购经理授权、`MIGRATION_OWNED_MENUS` | 否（数据） | v625 |
| P2 方向 | 作用域计划参数规则（安全库存/再订货点/计划提前期）、销售范围、税分类→税码、促销返利接线、寻源联动、空表种子等 | — | — |

### 1.2 边界（不在本轮做）

- **不改价格引擎模型**：`rate_tables` / `rate_records` 仍是价格与阶梯条件唯一事实源；不新建供应商价目表或价格阶梯表。
- **不改寻源模型**：`sourcing_rule` / `sourcing_rule_line` 继续承担来源优先级、分配比例、供应商可选集；`supplier_item_info` 不重复定义优先级。
- **不补齐空表业务种子**：促销、返利、寻源规则、供应商资格、承运商、渠道门店等空表种子不在 P1 范围（P2，见 §5）。
- **不改既有迁移**：v179/v325 已建立的列/表/索引保持原样；v625 只做新增与幂等回填。
- **不新建计划参数规则对象**：`safety_stock_qty`、再订货点、按组织/地点的计划提前期属多作用域计划参数（D4/SS-15），P1 不建表、不落 `items` 列，P2 单独立项（§5 第 4 条）。
- **不改共享主库手工数据**：实现与测试使用 worktree 私有 DB/端口；迁移由测试夹具或服务启动链执行，不手工对 `meta/architecture.db` 做写操作。

### 1.3 元数据真源与生成物

| 真源 | 生成物 | 生成命令 |
|---|---|---|
| `meta/schemas/*.yaml` | `meta/schemas/generated_schema.sql` | `python -m meta.tools.sync_schema --generate` |
| `meta/schemas/*.yaml`（PG） | `meta/schemas/generated_schema_pg.sql` | `python -m meta.tools.sync_schema --generate --source postgresql` |
| YAML `tenancy: tenant` 集合 | `meta/core/tenant_tables_generated.py` | `python tools/gen_tenant_tables.py` |
| 已跟踪 spec 文档 | `docs/specs/INDEX.md` | `python scripts/gen_specs_index.py` |

---

## 2. P0 实现方案（T01–T03）

### 2.1 T01：`rate_tables` / `rate_records` YAML 真源回补

**问题**：v179 与 v325 通过 `ALTER TABLE` 建了列，但未回补 YAML 真源；当前 `generated_schema.sql` 的 `rate_tables`/`rate_records` 缺少这些列，新库基线与实际迁移链不一致。

**涉及文件**：
- 修改 `meta/schemas/rate_table.yaml`
- 修改 `meta/schemas/rate_record.yaml`
- 重新生成 `meta/schemas/generated_schema.sql`、`meta/schemas/generated_schema_pg.sql`

**`rate_table.yaml` 新增字段（严格对齐 v179/v325 列定义）**：

| 字段 | YAML 类型 | DB 列（迁移出处） | 必填/默认 | 说明与校验 |
|---|---|---|---|---|
| `scope_bo` | string（max_length 200） | `scope_bo VARCHAR(200) NOT NULL DEFAULT 'sales_order'`（v179） | required, default `sales_order` | 价目表作用单据域；约定值 `sales_order` / `purchase_order`（`supplier_award_service` 写入 `purchase_order`）；**不声明 enum_values/CHECK**（D8）；可由维护入口编辑，但切换 scope 时须同步满足 D2 对方口径 |
| `supplier_party_id` | integer | `supplier_party_id INTEGER`（v325） | nullable | 仅 `scope_bo='purchase_order'` 使用的供应商 party；语义 association `party`，value_help `bo party`（`status: active`、strict、显示 name）；采购 scope 下必填（required_if） |
| `source_negotiation_id` | integer | `source_negotiation_id INTEGER`（v325） | nullable | 溯源：寻源谈判 id；弱引用、不建 FK、不配 value_help；`semantics.readonly_always: true` + `ui.editable: false` + `hidden_in_list: true`，仅 `supplier_award_service` 写入（D13） |

补充：
- 更新 `party_id` 字段 description/注释：明确“伙伴/协议头层通用对方（客户协议/承运商/内部通用）；**采购 scope 不使用 party_id，采购读 supplier_party_id**；客户专属价仍由 `rate_records.keys.customer_account_id` 表达，不强制价目表头填 party_id”（D2 / SS-01）。
- `validations` 增加（注意 `required_if` 仅在触发字段出现在 record 时生效，落地须保证默认值/部分更新时序，见 §6 风险）：
  ```yaml
  - field: supplier_party_id
    rule: required_if
    other_field: scope_bo
    value: purchase_order
    message: 采购价目表必须指定供应商（supplier_party_id）
  ```
- 写入口约束（MD-3）：`source_negotiation_id` 走 `readonly_always`，通用 BO create/update 不允许覆盖；`supplier_award_service` 的服务内写入不受影响（既有路径）。
- 不新增/修改 `deletion_policy`、`indexes`；v179/v325 已建索引（`idx_rate_table_scope` 等）由迁移链负责。若 YAML 补充索引声明，必须与迁移同名同列且幂等，不建议本轮加。
- 新字段的 `ui` 分组建议：`supplier_party_id` 与 `party_id` 同组；`scope_bo` 放入基本信息/作用域分组；不改变已有字段位置。

**`rate_record.yaml` 新增字段**：

| 字段 | YAML 类型 | DB 列（迁移出处） | 必填/默认 | 说明与校验 |
|---|---|---|---|---|
| `qty_from` | float | `qty_from REAL`（v179） | nullable | 数量阶梯下限（含）；`constraints: numeric_range gte 0` |
| `qty_to` | float | `qty_to REAL`（v179） | nullable | 数量阶梯上限（含）；`constraints: numeric_range gte 0`；跨字段 `validations: qty_to min qty_from`（数量上限不得小于下限） |
| `ship_to_location_id` | integer | `ship_to_location_id INTEGER`（v179） | nullable | 到货/收货位置（采购阶梯按地点分化）；语义 association `location`，value_help `bo location`（`status: active`、strict）；不建 FK |
| `source_response_line_id` | integer | `source_response_line_id INTEGER`（v325） | nullable | 溯源：寻源响应行 id；弱引用；`semantics.readonly_always: true` + `ui.editable: false` + `hidden_in_list: true`，仅授标/寻源服务写入（D13） |

**完成定义（DoD）**：
- YAML 单源生成后，`generated_schema.sql` / `generated_schema_pg.sql` 包含上述 7 列；
- `compare_schema`（P0 现有口径）+ 新增 extra_columns（T03）无漂移；
- 既有 `test_purchase_pricing_service.py`、`test_supplier_award_all.py`、`test_supplier_sourcing_all.py` 零回归。

### 2.2 T02：`purchase_pricing_determination` YAML 回补

**问题**：`purchase_pricing_determinations` 由 v179 建表且被 `purchase_pricing_service` 查询，但无对应 YAML schema，属于“DB/迁移独有表”。

**新增文件**：`meta/schemas/purchase_pricing_determination.yaml`

**头部口径**：
- `id: purchase_pricing_determination`，`table_name: purchase_pricing_determinations`，`display_name_field: code`；
- `tenancy`: 不声明（v179 历史表无 `tenant_id`，与 `pricing_determination` 同口径；D1）；
- `aspects: [audit_aspect]`（对应 created_by/updated_by/created_at/updated_at）；
- `semantics.business_key: [code]`；`deletion_policy: restrict`（无下游 FK，restrict_on 空）；
- `ui_view_config.skip_auto_menu: true`，提供 list/form/detail 基础配置；**不新增菜单**（P0 不动导航）。

**字段映射（严格对齐 v179 DDL）**：

| YAML 字段 | 类型 | DB 列 | 约束/默认 | UI/语义要点 |
|---|---|---|---|---|
| `id` | integer | `id INTEGER PRIMARY KEY AUTOINCREMENT` | required, unique | 自增主键 |
| `code` | string, max_length 200 | `code VARCHAR(200) UNIQUE NOT NULL` | required, unique, business_key | 规则编码；pattern 沿用现有 `^[A-Za-z][A-Za-z0-9_]*$`（对齐实际种子 `PP_*`） |
| `name` | string, max_length 200 | `name VARCHAR(200) NOT NULL` | required | 规则名称 |
| `purchase_org_id` | integer | `purchase_org_id INTEGER` | nullable | 关联 org，空=任意采购组织；value_help `bo org`（`status: active`） |
| `document_type_id` | integer | `document_type_id INTEGER` | nullable | 关联 type_definition；value_help 过滤 `scope_bo: purchase_order, level: header, status: active` |
| `supplier_party_id` | integer | `supplier_party_id INTEGER` | nullable | 供应商 party；value_help `bo party`（`status: active`） |
| `base_date_from` | datetime | `base_date_from DATETIME` | nullable | 基准日期起（含）；UI date |
| `base_date_to` | datetime | `base_date_to DATETIME` | nullable | 基准日期止（含）；UI date；validation `base_date_to min base_date_from` |
| `seq` | integer | `seq INTEGER NOT NULL DEFAULT 10` | required, default 10 | 匹配次序（小者优先，与 `pricing_determination_service` 排序口径一致） |
| `rate_table_id` | integer | `rate_table_id INTEGER` | nullable | 目标价目表；value_help `bo rate_table` 过滤 `scope_bo: purchase_order, status: approved` |
| `agreement_scope` | string, max_length 200 | `agreement_scope VARCHAR(200) NOT NULL DEFAULT 'local'` | required, default `local` | 协议范围 `local` / `global`；**不声明 enum_values/CHECK**（D8） |
| `status` | string, max_length 200 | `status VARCHAR(200) NOT NULL DEFAULT 'active'` | required, default `active` | 生命周期（服务按 `status='active'` 过滤）；不声明 enum_values/CHECK（D8） |
| `description` | text | `description TEXT` | nullable | 说明 |

**注意**：v179 建表还包含 4 条 `FOREIGN KEY` 与 4 条命名索引；YAML 不强制声明 FK/索引（`compare_schema` 不比较 FK/索引）。不要为对齐而修改 v179。

**DoD**：YAML 生成后与 v179 列名/类型/可空性一致；`purchase_pricing_service` 相关测试通过；drift 测试通过。

### 2.3 T03：口径校验 + 漂移护栏（DB 多余列）+ P0 回归

**1）协议对方与采购价目表校验**
- 在 `rate_table` 上落实 D2：`scope_bo='purchase_order'` 时 `supplier_party_id` 必填；销售/运输 scope 的协议头可用 `party_id`，客户专属价继续由 `rate_records.keys.customer_account_id` 表达（不强制销售价目表头填 party_id）；
- 在 `rate_record` 上落实 `qty_to >= qty_from`；空值跳过比较；
- 测试用例（建议放入 `meta/tests/service/purchase/test_purchase_pricing_service.py` 或新增相邻校验测试）：
  - `validate_record('rate_table', {...scope_bo:'purchase_order', supplier_party_id:None})` 返回必填错误；
  - 带 `supplier_party_id` 的同 scope 记录通过；
  - `scope_bo='sales_order'` 且仅 `party_id` 有值通过；`scope_bo` 缺省（默认 sales_order）且两列均空通过；
  - `rate_record` 的 `qty_to < qty_from` 被拒、`qty_to == qty_from` 通过、缺省通过。

**1.1）客户销售组织消费契约表（补研究 SS-03 的 P0 项）**

> 只固化契约与测试，不改既有服务行为；字段名真源 = `customer_sales_org.yaml` / `customer_sales_org_service.py`。

| 字段 | 现有消费者 | 优先级 / 回退链 | 处置 |
|---|---|---|---|
| `rate_table_id` | `sales_order_pricing_service._preferred_rate_table_id`（`resolve(fields=('rate_table_id',))`） | 组织差异行 `customer_sales_orgs.rate_table_id`（status=active）→ `customer_accounts.default_rate_table_id` | 已消费；补契约测试 |
| `payment_term_id` | 订单头默认 `default_resolvers.resolve_customer_sales_org`（`ORDER_DEFAULT_FIELDS`） | 组织差异行 → `customer_accounts.default_payment_term_id` → 单据类型控制参数兜底 | 已消费；补优先级测试 |
| `incoterm_code` | 同 `payment_term_id`（`ORDER_DEFAULT_FIELDS`） | 组织差异行 → `customer_accounts.default_incoterm_code` → 单据类型控制参数兜底 | 已消费；补优先级测试 |
| `tax_classification_id` | **无消费者**（仅 `OVERRIDE_FIELDS` / `_ACCOUNT_SOURCE` 声明） | 组织差异行 → `customer_accounts.tax_classification_id`（预留） | 标注“仅预留，不参与税码确定”（P2，SS-06） |
| `currency_id` | **无消费者**（`_ACCOUNT_SOURCE['currency_id']=None`） | 组织差异行（账户级无来源；预留） | 标注预留（P2 与税分类一并裁决） |

- 测试：在 `meta/tests/service/customer/test_customer_sales_org.py` / `meta/tests/service/sales/test_sales_order_defaults.py` 固化覆盖字段、回退顺序与预留字段；不改既有 resolve 逻辑。

**2）DB 多余列漂移护栏（D7）**
- 修改 `meta/tools/sync_schema.py`：
  - `compare_schema` 报告新增 `"extra_columns"`：对 `expected` 中存在的每个表，`actual` 有而 `expected` 无的列，记为 `"{table}.{column}"`；
  - `print_schema_report` 增加 `【多余列】` 分组并计入 total；
  - `apply_drift_allowlist` 继续按 `table.column` 键过滤（同一清单同时覆盖存量豁免与多余列豁免）。
- 修改 `meta/tests/integration/test_schema_migration_drift.py`：
  - `_drift_lines` 纳入 `extra_columns`；
  - 迁移链漂移测试须通过（无新增多余列）。
- 存量治理（只做一次）：
  - 运行 `sync_schema --check --strict` / drift 测试枚举全部既有 DB 多余列；
  - 全部逐个写入 `meta/schemas/drift_allowlist.json`，键 `table.column`，值写明原因（例：`uoms.uom_type` 为物理残留列，YAML 不再声明；`*` 为历史迁移遗留列，待单独租户化/退役评估）；
  - 禁止把本次 T01/T02 应回补的列或表写进 allowlist 掩盖。

**3）P0 回归**
- `python -m meta.tools.sync_schema --generate` + `--generate --source postgresql` 后无未提交生成差异；
- `test_schema_migration_drift.py` 通过；
- `test_purchase_pricing_service.py`、`test_supplier_award_all.py`、`test_supplier_sourcing_all.py` 通过；
- 人工/单测确认销售定价链（`pricing_determination_service`）不受 `supplier_party_id`/`scope_bo` 新声明影响。

**DoD**：三组相关测试绿；故意在 YAML 删掉一个已有列时，单测/`compare_schema` 能报 `extra_columns`（由新增单测覆盖 `compare_schema` 纯函数行为）。

---

## 3. P1 实现方案（T04–T07）

### 3.1 T04：`items` 采购单位默认列（物理列）

**决策**：按 D4，P1 的 `items` 只新增 `purchase_uom_id`（物料级默认采购单位，可由 `supplier_item_infos.purchase_uom_id` 覆盖）；`lead_time_days` / `safety_stock_qty` 属多作用域参数（供应商×物料×组织 / 物料×组织 / 物料×地点），不落 `items` 物理列：供应商承诺采购提前期由 T05 `supplier_item_infos.lead_time_days` 承载；安全库存、再订货点、按组织/地点的计划提前期由 P2 作用域计划参数规则承载（SS-15）。同时修正 `items.yaml` 第 12 行旧注释（原写“采购单位/提前期/安全库存/批次控制等落 item_attribute_values”），改为“采购单位默认落 items 物理列；供应商级参数落 supplier_item_infos；组织/地点级计划参数落 P2 作用域计划参数规则；描述性属性才落 item_attribute_values”。

**参数承载分层矩阵（新增/涉及参数的统一裁决，SS-15）**：

| 参数 | 作用域轴 | 承载对象 | 优先级 / 兜底 | 本轮裁决 |
|---|---|---|---|---|
| `base_uom` | 物料内在 | `items.base_uom`（既有） | — | 不变 |
| `purchase_uom_id` | 物料默认；供应商×物料×采购组织 | `items.purchase_uom_id`（默认）+ `supplier_item_infos.purchase_uom_id`（覆盖） | 供应商物料记录 > `items.purchase_uom_id` > `base_uom`；非空须可换算（D11） | P1（两处各 1 列） |
| `lead_time_days` | 供应商×物料×采购组织（承诺）；物料 / 组织×物料 / 地点×物料（计划） | `supplier_item_infos.lead_time_days`（P1，供应商承诺）；P2 作用域计划参数规则（计划假设） | 有供应商上下文取 info record；计划计算取规则（供应商承诺 > 计划假设）；均无值 fail-closed，不默认 0 | P1 只建 supplier_item_infos 列；**items 不建列** |
| `safety_stock_qty` | 物料 / 物料组 × 组织 / 地点 | P2 作用域计划参数规则 | 最具体作用域优先；同级多条或有效期重叠 fail-closed | **不落 items、不进 inventory_policies**；P2 |
| `min_order_qty` / `order_multiple` | 销售：物料全局（按销售单位）；采购：供应商×物料×采购组织（按采购单位） | `items`（既有，销售口径，`sales_order_guard_service` 已消费）+ `supplier_item_infos`（P1，采购口径） | 两域独立，不互相覆盖/不跨域 fallback | 既有 items 字段不动；P1 仅建 supplier_item_infos 列 |
| `rate_table_id` | 供应商×物料×采购组织 | `supplier_item_infos.rate_table_id`（指针） | 价格事实只在 rate_tables/rate_records（D3） | P1 |
| `abc_class` / `sales_uom` / `tax_classification_id` / `shelf_life_days` | 现有 items 全局单值 | `items`（既有） | 组织级化需求另行评估 | 本轮不动（P2 若业务触发再议） |
| 客户销售组织覆盖字段（付款条件/贸易条款/税率分类/价目表/币种） | 客户×销售组织 / 客户账户 | `customer_sales_orgs` + `customer_accounts`（既有） | 组织差异行 → 账户默认 → 控制参数兜底（§2.3-1.1） | 既有回退链固化契约，不改 |
| 采购价目表选择（`purchase_pricing_determinations`） | 采购组织 / 单据类型 / 供应商 / 基准日期 / seq | 既有 v179 规则表 | 按 `seq` 升序匹配；缺物料维度 | P0 仅回补 YAML；物料维度 P2 评估 |
| 销售价格条件（`rate_tables` / `rate_records`） | 协议头（scope_bo/party/owner_org）+ `keys`（item/customer_account）+ 数量阶梯 + `ship_to_location_id` | 既有价格引擎 | `pricing_determination_service` | P0 仅回补 YAML 真源，不重构作用域表达 |

**涉及文件**：
- 修改 `meta/schemas/items.yaml`（字段 + `ui_view_config.form.sections` + `ui_view_config.detail.tabs.basic.fields` + 第 12 行注释）
- 修改 `meta/services/uom_conversion_guard_service.py` / `uom_conversion_guard_interceptor.py`（采购单位换算守卫，D11）
- 重新生成 `generated_schema.sql`、`generated_schema_pg.sql`

**新增字段（仅 1 个）**：

| 字段 | 名称 | 类型 | DB 列 | 必填/默认 | 约束/校验/候选 | UI 分组 |
|---|---|---|---|---|---|---|
| `purchase_uom_id` | 采购单位 | integer | `purchase_uom_id INTEGER` | nullable | 空=使用基本单位；`semantics.display` association `uom`；value_help `bo uom`（`status: active`、strict、多值否，展示 `{code} - {name}`）；非空须 = base_uom 或存在换算行（D11 守卫，见下）；description 注明“物料级默认采购单位，供应商物料记录（supplier_item_infos.purchase_uom_id）可覆盖” | 并入既有 `计量信息` / 110 |

> `lead_time_days` / `safety_stock_qty` 不在此处新增：前者由 `supplier_item_infos.lead_time_days`（P1）与 P2 计划参数规则分层承载，后者由 P2 作用域计划参数规则承载（见上表与 §5 第 4 条）。

**采购单位换算守卫（D11 / SS-09，复用既有资产）**：
- 在 `uom_conversion_guard_service.py` 增加与 `validate_item_sales_uom` 对称的 `validate_item_purchase_uom(item_id, purchase_uom_id, base_uom=None, data_source=...)`：空值/等于 `base_uom` 通过；否则要求 `item_uom_conversions` 存在可换算到 `base_uom` 的换算链（复用既有换算查询，不新建第二套换算逻辑）；
- 在 `uom_conversion_guard_interceptor.py` 的 items 写路径校验 `purchase_uom_id`；同步扩展**换算行删除/变更保护**（现保护 `sales_uom` 引用，追加 `items.purchase_uom_id` 与 `supplier_item_infos.purchase_uom_id` 引用检查，防删除后破坏可换算性）；
- 不改既有 `sales_uom` I-10 守卫语义，仅并列扩展；`supplier_item_infos.purchase_uom_id` 的写入守卫见 T05。

**UI 配置修改**：
- `ui_view_config.form.sections` 的 `计量信息` 调整为：
  ```yaml
  - title: 计量信息
    columns:
      - fields: [base_uom, sales_uom]
      - fields: [purchase_uom_id, is_weighted]
      - fields: [barcode]
      - fields: [net_weight, gross_weight]
  ```
- `ui_view_config.detail.tabs[0].fields`（basic）追加 `purchase_uom_id`；
- 新字段**不加 `freeze_on_issue`**（与 `min_order_qty` / `order_multiple` 同口径，可维护/调整）。

**v625 加列 DDL**（在 T06 迁移中）：`ALTER TABLE items ADD COLUMN purchase_uom_id INTEGER`（列存在则跳过）；**不加** `lead_time_days` / `safety_stock_qty`。

**DoD**：生成物含 `purchase_uom_id` 1 列且不含 `lead_time_days` / `safety_stock_qty`；采购单位不可换算被守卫拒绝、删除被引用换算行被拒；已有 items 测试零回归。

### 3.2 T05：新对象 `supplier_item_info`（供应商-物料采购信息记录）

**业务定位**：按“供应商 × 物料（× 采购组织 × 有效期）”维护采购执行所需的最小参数，作为后续请购/采购订单/寻源（P2）统一读取的主数据；供应商料号归既有 `item_xrefs`（D10），价格仍由 `rate_tables`/`rate_records` 承载（D3）。

**新增文件**：
- `meta/schemas/supplier_item_info.yaml`
- `meta/services/supplier_item_info_service.py`（只读解析 `resolve`，不改单据行为）
- `meta/services/supplier_item_info_guard_service.py` + `supplier_item_info_guard_interceptor.py`（写入守卫：采购单位可换算、rate_table 指针一致性；按既有 guard interceptor 模式注册到 `meta/api/wiring.py`）
- `meta/tests/service/purchase/test_supplier_item_info.py`（T07）

#### 3.2.1 YAML 头部口径

```yaml
id: supplier_item_info
name: 供应商物料信息
table_name: supplier_item_infos
tenancy: tenant
display_name_field: code
aspects: [audit_aspect]
org_scope:
  mode: global
semantics:
  meaning: 供应商-物料采购信息记录
  category: core_entity
  business_key: [code]
  aliases: [供应商物料信息, 采购信息记录, supplier item info, purchasing info record]
deletion_policy:
  id: restrict
  mode: restrict
  restrict_on: []
  cascade_delete: []
```
- 显式 `org_scope: {mode: global}`（`purchase_org_id` 为业务范围，空=全组织通用；租户隔离由 `tenant_id` 承担；D5）；
- `audit` 配置同 `absence_eligibility_profile.yaml`（create all / update changed_only / delete business_only）。

#### 3.2.2 字段清单

| 字段 | 名称 | 类型 | DB 列 | 必填/默认 | 说明/候选/校验 |
|---|---|---|---|---|---|
| `id` | ID | integer | `id INTEGER PRIMARY KEY AUTOINCREMENT` | required, unique | 主键 |
| `code` | 记录编码 | string, max_length 64, pattern `^[A-Z][A-Z0-9_-]*$` | `code VARCHAR(64) NOT NULL` | required, unique, business_key；`semantics.immutable: true` | 租户内唯一业务编码（`immutable` 声明在 `semantics` 下，与 rate_table.code 同口径） |
| `supplier_party_id` | 供应商 | integer | `supplier_party_id INTEGER NOT NULL` | required | 供应商往来单位 party（与 `purchase_order.supplier_party_id` 同口径：`bo party`，非 `party_archive`）；value_help `bo party`（`status: active`，strict，显示 name）；语义 association `party` |
| `supplier_account_id` | 供应商档案 | integer | `supplier_account_id INTEGER` | nullable | 空=该供应商默认 vendor 档案；**非解析键**（仅默认档案属性，D5/D12）；value_help `bo vendor_account`（strict）；归属供应商一致性守卫按实现核对 `vendor_accounts.relation_id → party_relations` 后补入，无法稳定判定则登记 P2 |
| `item_id` | 物料 | integer | `item_id INTEGER NOT NULL` | required | value_help `bo item`（`status: active`，strict，显示 `{code} - {name}`）；语义 association `item` |
| `purchase_org_id` | 采购组织 | integer | `purchase_org_id INTEGER` | nullable | 空=全组织通用；value_help `bo org`（`status: active`，strict）；采购职能校验由采购单据服务（R-PO-8）承担，本对象不强校验 |
| `purchase_uom_id` | 采购单位 | integer | `purchase_uom_id INTEGER` | nullable | 空=物料基本单位；value_help `bo uom`（`status: active`，strict）；非空须可换算到该物料 `base_uom`（写入守卫复用 `validate_item_purchase_uom`，D11） |
| `lead_time_days` | 采购提前期(天) | integer | `lead_time_days INTEGER` | nullable | `constraints: numeric_range gte 0`；自然日，空=未维护；口径=供应商承诺采购提前期，与 P2 作用域计划参数规则（计划假设）分层，消费优先级见 SS-11/SS-15 |
| `min_order_qty` | 最小起订量（采购） | float | `min_order_qty REAL` | nullable | `constraints: numeric_range gt 0, decimal_places 6`；按采购单位（空则按物料采购单位/基本单位）；空=不限；与 `items.min_order_qty`（销售口径、按销售单位、`sales_order_guard_service` 已消费）分域并存，不互相覆盖 |
| `order_multiple` | 采购倍数 | float | `order_multiple REAL` | nullable | `constraints: numeric_range gt 0, decimal_places 6`；按采购单位；空=不限；与 `items.order_multiple`（销售口径）分域并存 |
| `rate_table_id` | 默认采购价目表（指针） | integer | `rate_table_id INTEGER` | nullable | value_help `bo rate_table` 过滤 `scope_bo: purchase_order, status: approved`；写入守卫校验 `rate_tables.supplier_party_id = 本记录 supplier_party_id`（value_help 无法动态按供应商过滤）；**价格事实仍只在 rate_tables/rate_records；本对象不存 currency/价格/阶梯**（D3） |
| `valid_from` | 有效期起 | date | `valid_from DATETIME` | nullable | 含当日；空=不限起点；UI date |
| `valid_to` | 有效期止 | date | `valid_to DATETIME` | nullable | 含当日；空=不限终点；UI date |
| `status` | 状态 | string, max_length 16, default `active` | `status VARCHAR(16) NOT NULL DEFAULT 'active'` | required, default active | enum_values `active` / `inactive`（+ `active_status` enum value_help）；新表 DDL 带 `CHECK (status IN ('active','inactive'))` |
| `description` | 说明 | text | `description TEXT` | nullable | 备注 |
| `created_at` / `updated_at` | 审计时间 | datetime | `created_at DATETIME` / `updated_at DATETIME` | audit_field | `audit_aspect` 另含 `created_by`/`updated_by`；YAML 不重复声明 |

**校验（`validations`）**：
```yaml
validations:
  - field: valid_to
    rule: min
    other_field: valid_from
    message: 结束日期不得早于开始日期
```
- `code` 租户内唯一；同 `(supplier_party_id, item_id, purchase_org_id)` 允许有效期分段，不建数据库唯一约束；同一业务日期同一组织优先级命中多条 active 记录时由解析器 **fail-closed** 抛冲突错误（D12，不是静默取 id 最大）。
- 字段候选校验由 value_help strict 承担（供应商/物料/组织/单位/价目表/档案必须存在，否则校验失败）。
- 供应商料号**不在本对象存储**：统一读 `item_xrefs`（`partner_type='vendor'`, `partner_id=supplier_party_id`, `item_id` → `part_no`，唯一键 `(item_id, partner_type, partner_id)`；D10）。前端列表/详情如需展示供件号，走既有 `item_xref` 关联或后续聚合，不在本表建冗余列。
- 写入守卫（`supplier_item_info_guard_service` + interceptor，D12）：
  - `purchase_uom_id` 非空 → 调用 `UomConversionGuardService.validate_item_purchase_uom(item_id, purchase_uom_id)`；
  - `rate_table_id` 非空 → 校验目标价目表 `scope_bo='purchase_order'`、`status='approved'`、`supplier_party_id == 记录.supplier_party_id`，不满足抛 `SUPPLIER_ITEM_INFO_RATE_TABLE_INVALID`；
  - 守卫只做引用一致性与可换算性，不改写字段、不自动生成价目表。

**索引（YAML `indexes`，与 v625 DDL 同名同列）**：
- `uq_supplier_item_infos_code`：`unique: true`，`fields: [code]` → 生成 `UNIQUE (tenant_id, code)` + `CREATE UNIQUE INDEX ... (tenant_id, code)`（与 HCM v623 同口径）；
- `idx_supplier_item_infos_supplier_item`：`fields: [supplier_party_id, item_id]`；
- `idx_supplier_item_infos_item`：`fields: [item_id]`；
- `idx_supplier_item_infos_status`：`fields: [status]`。

**`ui_view_config`（`skip_auto_menu: true`，不写 `menu`）**：
- `list`：`detail_mode: drawer`；列：`code`、`supplier_party_id`（association/party，value_help 过滤）、`item_id`（association/item）、`purchase_org_id`（association/org）、`purchase_uom_id`、`lead_time_days`、`rate_table_id`、`valid_from`、`valid_to`、`status`（select 过滤）；`searchFields: [code]`；`actions: create`（权限 `supplier_item_info:create`）+ `export`；`defaultSort: {field: code, order: asc}`；
- `form`：sections `基本信息`（`[code, status]`、`[supplier_party_id, supplier_account_id]`、`[item_id]`、`[purchase_org_id]`）、`采购参数`（`[purchase_uom_id, lead_time_days]`、`[min_order_qty, order_multiple]`、`[rate_table_id]`）、`有效期`（`[valid_from, valid_to]`、`[description]`）；
- `detail`：tabs `basic`（基本信息 + 采购参数字段）、`validity`（有效期/状态/说明）。
- `category_config: {create_permission: supplier_item_info:create}`（与 HCM 新对象一致；权限本体由 v625 `PERMISSION_SEEDS` 写入）。

#### 3.2.3 只读解析契约 `SupplierItemInfoService.resolve`

文件：`meta/services/supplier_item_info_service.py`

```python
class SupplierItemInfoService:
    @staticmethod
    def resolve(ds, *, supplier_party_id: int, item_id: int,
                purchase_org_id: int | None = None, on_date: str | None = None,
                tenant_id: int | None = None) -> dict | None:
        """按供应商+物料+组织+业务日期解析唯一启用记录；无记录返回 None。"""
```

- 过滤条件：`status='active'`、`supplier_party_id`、`item_id`；`supplier_account_id` 不参与过滤/键（D5/D12）；
- 有效期：`(valid_from IS NULL OR valid_from <= on_date) AND (valid_to IS NULL OR valid_to >= on_date)`（`on_date` 缺省取当天；格式 `YYYY-MM-DD`）；
- 组织优先级：精确 `purchase_org_id` 命中优先于 `purchase_org_id IS NULL` 通用；仅在更高优先级集合内取数；
- 冲突 fail-closed：同一优先级内命中 >1 条 active 有效记录 → 抛冲突异常（错误码 `SUPPLIER_ITEM_INFO_CONFLICT`），不静默取 id 最大（D12 / MD-5）；
- 返回字段：`id, code, supplier_party_id, supplier_account_id, item_id, purchase_org_id, purchase_uom_id, lead_time_days, min_order_qty, order_multiple, rate_table_id, valid_from, valid_to, status`（**不含供应商料号**；供件号从 `item_xrefs` 取）；
- 安全：原生 SQL 必须通过 `tenant_condition('supplier_item_infos', ...)` / `tenant_scoped_query` 带租户条件（按仓库既有封装；不得裸 SQL 无 tenant 谓词）；
- 不修改任何单据/价格行为（D9）；P2 再由请购/采购订单/寻源接入。

**DoD**：YAML lint/生成通过；generic BO API 可创建/查询/更新/删除记录（写入守卫拦截非法采购单位/价目表指针）；`resolve` 在组织优先、有效期、停用、**重复冲突 fail-closed**、租户隔离上的单测通过。

### 3.3 T06：v625 迁移、菜单权限授权、账本与生成物

**新增文件**：`meta/migrations/v625__scm_sales_master_data_p1.py`

结构沿用 `v623__hcm_labor_master_data_p1.py`：
- 常量：`NEW_TABLES`（`supplier_item_infos` 建表 + 4 个索引）、`EXTEND_COLUMNS`（`items` 1 列 `purchase_uom_id`）、`MENUS`、`PERMISSION_SEEDS`、`ALL_CODES`、`ROLE_GRANTS`、`MENU_GRANT_ROLES`、`GROUP_CODE = 'procurement'`；
- 函数：`migrate_conn`、`migrate`、`verify`、`rollback`、`migrate_pg`（`run_pg_migration_conn`）。

**1）建表 `supplier_item_infos`（与 YAML 生成基线严格一致）**：

```sql
CREATE TABLE IF NOT EXISTS supplier_item_infos (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    item_id INTEGER NOT NULL,
    purchase_org_id INTEGER,
    purchase_uom_id INTEGER,
    lead_time_days INTEGER,
    min_order_qty REAL,
    order_multiple REAL,
    rate_table_id INTEGER,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)
```
索引（`CREATE ... IF NOT EXISTS`，与 YAML 索引名一致）：
- `uq_supplier_item_infos_code` UNIQUE ON `(tenant_id, code)`；
- `idx_supplier_item_infos_supplier_item` ON `supplier_item_infos(supplier_party_id, item_id)`；
- `idx_supplier_item_infos_item` ON `supplier_item_infos(item_id)`；
- `idx_supplier_item_infos_status` ON `supplier_item_infos(status)`。

**2）`items` 加列（幂等）**：仅 `purchase_uom_id INTEGER`（D4：不加 `lead_time_days` / `safety_stock_qty`）；列存在则 skip；rollback 尝试 `DROP COLUMN`（SQLite 不支持时忽略，与 v623 同策略）。

**3）幂等回填（D2，可选但纳入迁移）**：
```sql
UPDATE rate_tables
   SET supplier_party_id = party_id
 WHERE scope_bo = 'purchase_order'
   AND supplier_party_id IS NULL
   AND party_id IS NOT NULL
```
仅当 `rate_tables` 存在且两列均存在时执行；rollback 不回滚此数据回填（前向修复，不删业务数据）。

**4）菜单/权限/授权**（对齐 v623 写法，`GROUP_CODE = 'procurement'`）：
- 菜单：
  ```python
  {
      'menu_code': 'supplier-item-info-list',
      'menu_name': '供应商物料信息',
      'menu_path': '/procurement/supplier-item-infos',
      'page_type': 'object_list',
      'object_types': json.dumps(['supplier_item_info'], ensure_ascii=False),
      'primary_object_type': 'supplier_item_info',
      'required_permissions': json.dumps(['supplier_item_info:read']),
      'icon': 'List',
      'color': '#409EFF',
      'description': '供应商-物料采购信息记录（采购单位/提前期/起订量/有效期）',
      'sort_order': 74,   # procurement 分组现有 sourcing 72/73 之后
  }
  ```
  （落地时对照既有 `sourcing-rule-management` 的 `menu_path` 前缀风格；若现有 procurement 路径非 `/procurement/...` 则以现有风格为准。）
- 权限 4 个：`supplier_item_info:read` / `:create` / `:update` / `:delete`；
- 授权：`ROLE_GRANTS = {'admin': ALL_CODES, 'purchase_manager': ALL_CODES}`（`_resolve_set_ids` 对不存在的权限集跳过；admin 必授）；`MENU_GRANT_ROLES = tuple(ROLE_GRANTS)`；
- 在 `meta/scripts/init_menu_permissions.py` 的 `MIGRATION_OWNED_MENUS` 登记 `supplier-item-info-list`（避免再次踩 HCM“YAML 菜单声明要求脚本存在”的坑；D6）。

**5）verify / rollback**：
- `verify`：表存在且含 `tenant_id`、核心列齐全、4 条索引存在（或至少唯一索引/命名索引存在）、`items` 仅 `purchase_uom_id` 1 列存在且不含 `lead_time_days` / `safety_stock_qty`；`verify_menu`、`verify_permissions`、admin 授权校验（mirror v623）；
- `rollback`：删除菜单、`permission_set_permissions`、`permission_set_menu_permissions`、权限、`items` 扩展列（忽略不支持）、`DROP TABLE IF EXISTS supplier_item_infos`（索引随表删除）；幂等；
- 迁移头部注释写清依据本 spec §3.3、幂等策略与回滚边界。

**6）生成物与租户账本**：
- `python -m meta.tools.sync_schema --generate`；
- `python -m meta.tools.sync_schema --generate --source postgresql`；
- `python tools/gen_tenant_tables.py`（新增 `supplier_item_infos` 进入 tenant 集合）；
- 更新 `meta/tests/service/tenant/tenant_raw_sql_baseline.json`：
  - 按 `_fingerprint_note` 重新计算 `tenant_scope_fingerprint`（sha256(TENANT_SCOPED_TABLES 排序后换行拼接)）；
  - 在 `series.business` 与 `series.meta_other` 各追加一条 2026-12-19 `rebaseline: true` 记录，数值 = 实测（不得抬高；若新增服务未引入裸 SQL 则维持原值），reason 写明“供应链销售主数据 P1 新增 supplier_item_infos（tenancy: tenant）导致租户表集合指纹变化；新增服务 raw SQL 均带 tenant_id 谓词，未新增绕过，按当前口径保持基线”；
  - 若 `SupplierItemInfoService` 的 SQL 已被租户护栏统计覆盖且无债务，不新增豁免；若出现误报，仅允许按既有受控全局查询模式最小修复，不扩豁免面。

**DoD**：新库/旧库迁移均幂等成功；verify 通过；rollback 后表/列/菜单/权限清理干净；重复 migrate 2 次无唯一键冲突、记录数不翻倍；生成物与租户账本一致。

### 3.4 T07：测试矩阵、验收记录与收口

**执行方式（L1/L3/L7/L11）**：
- 实施在独立 worktree（`scripts/agent_bootstrap.ps1 -AgentName scm-master-p1 -Port <空闲端口>`；避开 3018 集成专用端口，先 `python scripts/service_manager.py doctor` 确认端口/slot）；不在主工作区 `excel-to-diagram` 做 commit/stash/reset；
- 测试唯一入口：
  - 目标文件：`python scripts/test_entry.py --root <worktree> --port <AGENT_PORT> --file <comma-separated>`
  - 单用例：`python scripts/test_entry.py --root <worktree> --port <AGENT_PORT> --single <path::func>`
  - `--all` 后如出现并发假失败，按 `--failed` 串行确认；禁直接 `pytest`。

**测试文件与用例矩阵**：

| 测试文件 | 关键用例 | 覆盖任务 |
|---|---|---|
| `meta/tests/migrations/test_v625_scm_sales_master_data_p1.py` | ① migrate 建表/加列/索引/菜单/权限；② 再 migrate 幂等；③ verify 通过；④ rollback 清理表/列/菜单/权限；⑤ admin 授权存在；⑥ rate_tables 回填在空值场景幂等 | T06 |
| `meta/tests/service/purchase/test_supplier_item_info.py` | ① 必填缺失拒绝（code/supplier_party_id/item_id）；② 日期倒挂拒绝；③ `lead_time_days<0`、`min_order_qty<=0`、`order_multiple<=0` 拒绝；④ `status` 枚举校验；⑤ 新建/查询/更新/删除（generic BO，含 tenant_id）；⑥ `resolve` 组织精确优先 > 全局、有效期边界（含当日）、停用不命中、无记录返回 None、租户隔离；⑦ 同优先级重复命中抛 `SUPPLIER_ITEM_INFO_CONFLICT`；⑧ 写入守卫：不可换算采购单位拒绝、跨供应商/非 approved/非 purchase_order 的 rate_table 指针拒绝；⑨ 表列不含 `supplier_part_no`（供件号走 `item_xrefs` 测试） | T05/T06 |
| `meta/tests/service/item/test_item_purchase_uom.py`（新增，实现时命名；守卫用例覆盖 ①②③） | ① `purchase_uom_id` 可创建/回填；② `purchase_uom_id` 非空须 = base_uom 或可换算（不可换算拒绝，与 `sales_uom` I-10 对称）；③ 删除被 `purchase_uom_id`（items / supplier_item_infos）引用的换算行被拒；④ `items` YAML/DDL 不含 `lead_time_days` / `safety_stock_qty`（D4 分层守卫，见 v625 用例）；⑤ 既有 items 字段与冻结行为不受影响（`test_item_sales_uom.py` 零回归） | T04 |
| `meta/tests/service/purchase/test_purchase_pricing_service.py`（扩展现有） | ① `rate_table` 采购 scope 缺 `supplier_party_id` 被 `required_if` 拒；② 销售 scope 仅 `party_id` 通过、`scope_bo` 缺省且两列空通过；③ `rate_record` `qty_to<qty_from` 被拒/相等通过；④ 溯源列 `source_negotiation_id` / `source_response_line_id` 通用 BO 直写被拒或忽略（readonly_always）；⑤ 既有采购取价用例全绿 | T01/T03 |
| `meta/tests/service/customer/test_customer_sales_org.py` / `meta/tests/service/sales/test_sales_order_defaults.py`（扩展现有） | 固化 §2.3 消费契约：`payment_term_id`/`incoterm_code` 组织→账户→控制参数，`rate_table_id` 组织→账户，`tax_classification_id`/`currency_id` 预留不消费 | T03 |
| `meta/tests/integration/test_schema_migration_drift.py` + compare_schema 单测 | ① 迁移链与 YAML 无漂移；② 新增多余列检测（构造 expected/actual 纯函数单测，不污染真实数据）；③ 存量多余列仅 allowlist 命中 | T03 |
| `meta/tests/service/tenant/test_tenant_*.py`（账本/指纹/裸 SQL 护栏相关） | 指纹与 baseline 账本校验通过；新增租户表被识别；服务无新增裸 SQL 债务 | T05/T06 |
| `meta/tests/architecture/test_permission_single_source.py` 等权限单源守卫 | 菜单/权限种子单源、MIGRATION_OWNED_MENUS 校验通过 | T06 |

**验收清单（实现完成后逐项打勾并写入 §7）**：
- [x] P0：`rate_tables` 3 列、`rate_records` 4 列、`purchase_pricing_determinations` 表已在 YAML 真源中存在；`generated_schema.sql` / `generated_schema_pg.sql` 重生成且与 YAML 一致；
- [x] P0：多余列护栏生效；`drift_allowlist.json` 仅含存量历史多余列且每条有原因；
- [x] P1：`items.purchase_uom_id` 1 个新列 YAML + DDL 一致（且不含 `lead_time_days` / `safety_stock_qty`）；`supplier_item_info.yaml` 与 v625 DDL/索引一致；
- [x] P1：v625 `migrate` ×2 幂等、`verify` 通过、`rollback` 干净；
- [x] P1：菜单 `supplier-item-info-list` 在 `MIGRATION_OWNED_MENUS` 中；4 个权限与 admin 授权验证通过；
- [x] 生成物：`tenant_tables_generated.py` 含 `supplier_item_infos`；租户账本指纹更新并追加 2 条 rebaseline；
- [x] 测试：上表全部测试文件通过（记录命令与通过数；`--all` 假失败已用 `--failed` 确认）；
- [x] 文档：本 spec §7 追加验收记录；研究文档顶部/相关章节补指向本 spec 的链接；`python scripts/gen_specs_index.py` 更新 `docs/specs/INDEX.md`；不改写其它 agent 的脏文件；
- [x] 收口：独立 worktree 分 P0 / P1 两次提交（conventional commit），merge 后按 L9 两端验证 `git log -S supplier_item_info` / `git log -S purchase_pricing_determination` 与 `git worktree list`；worktree ≤7 天清理。

---

## 4. 文件变更清单与执行顺序

| 顺序 | 任务 | 新增/修改文件 |
|---|---|---|
| 1 | T01 P0 | 改 `meta/schemas/rate_table.yaml`、`meta/schemas/rate_record.yaml`；生成 `meta/schemas/generated_schema.sql` / `generated_schema_pg.sql` |
| 2 | T02 P0 | 新增 `meta/schemas/purchase_pricing_determination.yaml`；再生成 SQL 快照 |
| 3 | T03 P0 | 改 `meta/tools/sync_schema.py`（extra_columns）、`meta/tests/integration/test_schema_migration_drift.py`、`meta/schemas/drift_allowlist.json`；扩展采购定价校验与客户销售组织消费契约测试 |
| 4 | T04 P1 | 改 `meta/schemas/items.yaml`、`meta/services/uom_conversion_guard_service.py`、`meta/services/uom_conversion_guard_interceptor.py`；生成 SQL 快照 |
| 5 | T05 P1 | 新增 `meta/schemas/supplier_item_info.yaml`、`meta/services/supplier_item_info_service.py`、`meta/services/supplier_item_info_guard_service.py`、`meta/services/supplier_item_info_guard_interceptor.py`；改 `meta/api/wiring.py`（守卫注册）；生成 SQL 快照 |
| 6 | T06 P1 | 新增 `meta/migrations/v625__scm_sales_master_data_p1.py`；改 `meta/scripts/init_menu_permissions.py`；生成 `meta/core/tenant_tables_generated.py`；改 `meta/tests/service/tenant/tenant_raw_sql_baseline.json` |
| 7 | T07 P1 | 新增/扩展 §3.4 测试文件；更新本 spec §7、研究文档链接、`docs/specs/INDEX.md` |

> 说明：T01/T02/T04/T05 的 YAML 改动可先批量完成后再一次性生成 SQL 快照；但 P0 与 P1 分两次提交，便于回滚与评审。

---

## 5. P2 方向登记（本轮不实现）

1. **销售范围维度**：`customer_sales_orgs` 当前仅覆盖有限字段；分销渠道/产品组/销售范围到客户与价目的映射需单独立项，避免与现有客户销售组织覆盖表重复。
2. **税分类 → 税码**：`tax_code_id` 未消费 `tax_classification_id`；需在税务规则服务中定义派生与 fail-closed 策略（不复制税码主数据）。
3. **促销/返利接入销售订单定价**：促销目前走独立评估入口、不写 `rate_record`；返利独立。接线需单独立项评审计算顺序与快照口径。
4. **作用域计划参数规则（新增；承接 `safety_stock_qty` / 再订货点 / 计划提前期）**：新建专用规则对象（建议 `planning_parameter_rule` / `item_planning_policy`，`tenancy: tenant`）：
   - 维度：`item_id` / `item_group_id` / `org_id` / `location_id`（可空=通配）+ `priority` + `valid_from/to` + `status` + 类型化数值列（安全库存、再订货点、提前期天数、补货批量等，按基本单位/天）；
   - 解析优先级（最具体作用域优先）：location+item > org+item > location+item_group > org+item_group > item > item_group > 全局默认；同级多条命中或有效期重叠 fail-closed；返回 `{value, matched_rule_id, matched_scope}` 供单据/计划 trace 留痕；
   - 明确不复用：`control_parameter_values`（维度 `org/document_type/line_type/item_group`，无 item/location，`read_parameter` 未知维度直接抛错）、`decision_table`（`DECISION_TYPES` 无数值型 decision，场景维度无 item/location）、`inventory_policies`（全渠道可售安全缓冲 `safety_buffer_*`，语义不同）；
   - 消费优先级（提前期）：`supplier_item_infos.lead_time_days`（供应商承诺）> 计划参数规则（组织/地点/物料计划假设），均无值 fail-closed（不默认 0）；
   - 治理：可复用 `rule_config_publish_service` 的 draft → active → inactive/rollback 发布流与 `rule_keys` 来源登记；P1 不建此对象。
   - 关联：`inventory_policies` / `location_fulfillment_profiles` 的种子与消费者单独按 P2 补齐，不与本规则混用字段。
5. **寻源/请购/采购订单消费 `supplier_item_info`**：`SupplierItemInfoService.resolve` 接入选购、交期、起订量、采购单位换算与默认价目表；保持价格源唯一。
6. **既有空表种子与菜单可达性**：寻源规则/策略、供应商资格/生命周期、采购合同、承运商/运输服务、渠道门店、客户信用档案等零行表补齐演示种子；`salespersons` / `territories` / `customer_salesperson_assignments` 维度接线；`location.warehouse_role` 补齐。
7. **租户化/残留列治理**：`item_attribute_values` 并入租户表（PG RLS phase0 待拍板）；`purchase_pricing_determinations` 若拍板租户化则另立迁移加 `tenant_id`；`rate_tables.party_id` 与 `supplier_party_id` 长期是否归并需单独数据治理（本轮双列口径 D2 冻结）。
8. **描述性属性治理**：`items` 注释修正后，`attribute_definitions` / `item_attribute_values` 仅承接描述性/变体属性；`attribute_promotion` 作为提升为物理字段的正式通道补充回归。

---

## 6. 风险与注意事项

| 风险/坑 | 规避 |
|---|---|
| 对 v179 历史列加 YAML `enum_values` 生成 CHECK，迁移链实际缺 CHECK → drift `check_missing` | D8：历史列不加 enum_values；新表 `supplier_item_infos.status` 才带 CHECK |
| `required_if` 依赖默认值先落库再校验 | `record_validations.validate_record` 仅当 `other_field` 出现在 record 时才触发 required_if；落地必须保证创建前预填 `scope_bo` 默认值（或校验前合并默认值），并用 T03 用例覆盖“缺省 scope_bo 且无 supplier/party 通过”和“显式 purchase_order 缺 supplier 拒绝” |
| `compare_schema` 新增 extra_columns 误报大量存量残留列 | 先跑 `--strict` 全量收集并逐条写 `drift_allowlist.json` 原因；只允许存量，本次改动引入的多余列必须修 YAML |
| 新租户表导致 `tenant_raw_sql_baseline` 指纹测试失败 | 按 §3.3 第 6 步用生成工具更新 `tenant_tables_generated.py`、重算指纹并追加 2 条 rebaseline；不手工改表名清单 |
| `resolve` 裸 SQL 触发租户护栏新增债务 | 统一使用 `tenant_condition` / `tenant_scoped_query`；跑 tenant 护栏测试确认不抬高基线 |
| YAML `ui_view_config.menu` 触发脚本菜单声明校验失败 | 新对象 `skip_auto_menu: true`，菜单只由 v625 `MENUS` + `MIGRATION_OWNED_MENUS` 管理（D6） |
| 主工作区存在其他 agent 脏文件/暂存 | 在独立 worktree 实施；不对主工作区 commit/stash/reset；合并后按 L9 两端核对 |
| `items` 日期/数值类型差异（YAML `date` 生成 DATETIME） | 迁移 DDL 用 `DATETIME` 与生成基线一致；`numeric_range` 键为 `gte`/`gt`，避免写成 `ge` |
| 既有销售/采购订单行为受影响 | P1 只增主数据与解析服务，不接入单据；回归 `test_purchase_pricing_service.py`、销售取价、采购订单关键用例 |
| 新增写入守卫未注册到 `meta/api/wiring.py` 或只拦 BO 不拦转移/动作写入口 | 按既有 `UomConversionGuardInterceptor`/`customer_credit_guard_interceptor` 模式注册并写「直连 BO API + 动作入口」负向用例；`SupplierItemInfoService.resolve` 只读不写 |
| 供应商料号被再次加回新表或从 `item_xrefs` 复制一份 | `supplier_item_infos` 列清单/迁移 DDL 明确无 `supplier_part_no`；供件号只走 `item_xrefs`（`partner_type='vendor'`、`partner_id=supplier_party_id`，视图面 `party_archive` 与 `supplier_party_id` 同源 `parties.id`） |
| 采购单位/供应商物料重复或跨供应商错配 | `purchase_uom_id` 守卫复用 `validate_item_purchase_uom`（=base_uom 或可换算）；`rate_table_id` 守卫校验同供应商 + `scope_bo='purchase_order'` + `status='approved'`；冲突记录 `SUPPLIER_ITEM_INFO_CONFLICT` fail-closed |
| 角色权限集缺失导致验收误判 | 基线 `permission_sets` 仅 `admin`/`editor`；`purchase_manager` 不存在时跳过授权，P1 验收以 admin 为准并登记 P2 角色种子，不私造角色集 |
| 把多作用域参数钉进 `items` 物理列（v1.1 曾拟加 `safety_stock_qty` / `lead_time_days`） | D4 分层矩阵 + SS-15：`items` 只放物料内在/默认值（P1 仅 `purchase_uom_id`）；供应商承诺提前期落 `supplier_item_infos`；安全库存/再订货点/计划提前期由 P2 作用域计划参数规则承载；测试断言 `items` 不含这两列 |
| 同名参数跨域误接（`items.min_order_qty/order_multiple` 为销售口径，`supplier_item_infos` 同名列为采购口径；安全库存/缓冲多概念同名） | description/语义写明单位与消费域；两域不互相覆盖、不跨域 fallback；P2 计划参数规则不复用 `inventory_policies.safety_buffer_*` / `channel_listings.safety_stock_buffer` |

---

## 7. 验收记录（实现后填写）

> 执行日期：2026-12-19。实施环境：独立 worktree `D:\filework\scm-master-p1-worktree`（分支 `agent/scm-master-p1`，源自 `main`），测试端口 `AGENT_PORT=3011`；未改动主工作区脏文件、未对 `meta/architecture.db` 写操作（仅 `mode=ro` 只读盘点菜单风格）。

### 7.1 提交记录

| 提交 | 说明 |
|---|---|
| P0 `9fe098e2` | `feat(scm): backfill purchase pricing metadata truth source and drift guard (P0)` —— T01/T02/T03 + `tenancy.py` 平台层归类 |
| P1 `dc1a2fb7` | `feat(scm): add supplier item info and item purchase uom (P1)` —— T04/T05/T06/T07 + 生成物/账本/文档 |
| 合并 `fa102816` | `Merge branch 'main' into agent/scm-master-p1`（吸收 `2c229225` CD-4 / `4f6c2d3e` PG 白名单） |
| 合并适配（本分支顶端） | 迁移 `v624 → v625` 重编号（main 占用 `v624__package_deployments.py`）+ 生成物重生成（SQL/PG 快照、租户表、uid 类型码、specs 索引）+ 账本指纹重算 + 合并后回归 |

### 7.2 迁移与生成物

- YAML 真源：`rate_table.yaml`（+`scope_bo` / `supplier_party_id` / `source_negotiation_id` + `required_if`）、`rate_record.yaml`（+`qty_from` / `qty_to` / `ship_to_location_id` / `source_response_line_id` + `min` 校验）、新增 `purchase_pricing_determination.yaml`（对齐 v179 DDL；无 tenant_id，`tenancy.py` 归平台层，D1/P2 再租户化）、`items.yaml`（仅 `purchase_uom_id` + UI + 注释修正）、新增 `supplier_item_info.yaml`。
- 生成命令与结果（worktree 根目录执行）：
  - `python tools/gen_tenant_tables.py` → `meta/core/tenant_tables_generated.py` 含 `supplier_item_infos`（tenancy: tenant）；
  - `python -m meta.tools.sync_schema --generate` 与 `--generate --source postgresql` → 两份快照均含 7 个回补列、`purchase_pricing_determinations`（无 tenant_id）、`items.purchase_uom_id`、`supplier_item_infos` + 4 索引；
  - `python tools/gen_uid_type_codes.py` → `uid_type_codes.yaml` 登记 `supplier_item_infos: "SII"`（同时补齐 main 既有 HCM 两张表的类型码）；
  - `python scripts/gen_specs_index.py` → `docs/specs/INDEX.md` 纳入本 spec 与研究文档。
- 迁移 `v625__scm_sales_master_data_p1.py`：建表 `supplier_item_infos`（含 `tenant_id`/`uid`/`UNIQUE(tenant_id, code)` + 4 条命名索引）、`items ADD COLUMN purchase_uom_id`（不含 `lead_time_days`/`safety_stock_qty`，`verify` 反向断言）、幂等回填 `rate_tables(scope_bo='purchase_order' AND supplier_party_id IS NULL).supplier_party_id = party_id`、菜单 `supplier-item-info-list`（`procurement` 组，`/supplier-item-infos`，sort 74）、4 权限码、admin（及存在时的 purchase_manager）默认授权；`init_menu_permissions.py` 已登记 `MIGRATION_OWNED_MENUS`。`migrate` ×2 幂等、`verify` 通过、`rollback` 干净（见 7.4 用例）。
- 漂移护栏：`sync_schema.compare_schema` 新增 `extra_columns`；`drift_allowlist.json` 追加 387 条存量多余列（其中 337 条 `uid` 合成列）、8 条存量 type/CHECK 漂移、`parties.uid` 与 `supplier_item_infos.uid`（生成器合成列）豁免并逐条写明原因；`test_schema_migration_drift.py` 恢复通过并移出 `quarantine.json`。
- 租户账本：`tenant_raw_sql_baseline.json` 指纹更新为 `4e70a22957817e870b48c5331c0f899e786867507225393a398ade056126f202`（新增 `supplier_item_infos` 租户表 + `purchase_pricing_determinations` 归平台层），business / meta_other 各追加 1 条（日期 2026-12-19）rebaseline 记录；新增两个服务均走 `tenant_condition`/`tenant_scoped_query`，per-file 扫描零新增绕过。

### 7.3 测试执行（唯一入口 `python scripts/test_entry.py --root <worktree> --port 3011 --file ...`）

| 批次 / 文件 | 结果 |
|---|---|
| P0 批次：`test_sync_schema_drift_allowlist.py`、`test_schema_single_source.py`、`test_schema_migration_drift.py`、`test_customer_sales_org.py`、`test_purchase_pricing_service.py` | 85 passed |
| P1 新增/相关：`test_item_purchase_uom.py`、`test_supplier_item_info.py`、`test_v625_scm_sales_master_data_p1.py`、`test_item_sales_uom.py`、`test_uom_conversion_guard.py` | 119 passed |
| `test_supplier_item_info.py`（补齐 YAML 契约 + 通用 BO CRUD 后） | 26 passed |
| `test_schema_migration_drift.py::test_migrations_do_not_drift_from_yaml`（allowlist 最终态） | passed |
| `test_tenant_core_all.py`（表分类/集合互斥/租户表登记） | passed |
| `test_tenant_paths_all.py::test_tenant_scope_fingerprint_matches_ledger` / `::test_baseline_ledger_never_increases` | passed |
| `test_permission_single_source.py` | passed |
| 合并 main 后回归（2026-12-20）：`test_v625_scm_sales_master_data_p1.py`、`test_supplier_item_info.py`、`test_item_purchase_uom.py`、`test_schema_migration_drift.py`、`test_customer_sales_org.py`、`test_purchase_pricing_service.py`、`test_schema_single_source.py` | 122 用例：初跑 1 failed（main `v624__package_deployments.py` 的 `created_at/updated_at` 建成 `TEXT` 与 YAML `DATETIME` 漂移）→ 修为 `DATETIME` 后 `test_schema_migration_drift.py` + `test_v625_*.py` + `test_rule_package_delivery_service.py` 复跑 15 passed |
| 合并 main 后生成物 | `gen_tenant_tables.py` / `sync_schema --generate`（SQL + PG）/ `gen_uid_type_codes.py` / `gen_specs_index.py` 重跑一致；`generated_schema_pg.sql` 保留 main `4f6c2d3e` 对 `cs_case_view` 的 `datetime()` 手工修正（不回退他人 PG 适配）；租户指纹维持 `4e70a229…` |

**与本次改动无关的 main 既有失败（未在本改动引入，未修改他人代码/夹具，仅登记）**：
- `test_supplier_award_all.py`（14 failed/6 passed）、`test_supplier_sourcing_all.py`（3 failed）：main 分支 `type_definitions` 已租户化（CD-2）但两测试夹具仍为旧表结构（缺 `tenant_id` / 旧 `ON CONFLICT`），与本次改动无关。
- `test_schema_enum_consistency.py::test_yaml_schema_matches_generated_snapshot`：`doc_flow_rule` 为 runtime-managed 表（不入生成快照），`build_expected_schema` 未排除该表，main 既有漂移。
- `test_tenant_paths_all.py` 全局预算/快照用例：main 分支未提交工作量导致实测基线（893/579/181）远高于账本 334/288/37，per-file 快照落后于 main 新增文件；本次新增文件逐文件扫描为 0 绕过。
- `test_menu_auto_generator.py::TestMenuAPI::test_get_menu_tree`：main 测试 App 夹具 500。

### 7.4 结论

P0（真源回补 + 多余列护栏 + 消费契约）与 P1（`supplier_item_info` + `items.purchase_uom_id` + v625 + 解析/守卫/拦截器）均按 D1–D13 落地；P2 方向（作用域计划参数规则、销售范围维度、税分类→税码、促销/返利接线、寻源联动、空表种子、`purchase_pricing_determinations` 租户化、`purchase_manager` 角色种子）按 §5 仅登记不实现。合并后按 L9 在 main 与 worktree 两端核对 `git log -S supplier_item_info` / `git log -S purchase_pricing_determination`，worktree 7 天内清理。

---

## 8. 单一事实规范与元数据模型驱动审视（SS / MD Review）

> 判据来源：[spec-bo-relation-metamodel-single-fact-2026-11-12.md](spec-bo-relation-metamodel-single-fact-2026-11-12.md)、[spec-bo-metadata-single-source-2026-11-11.md](spec-bo-metadata-single-source-2026-11-11.md)、[spec-hcm-labor-master-data-2026-12-19.md](spec-hcm-labor-master-data-2026-12-19.md) §8.1 的 MD-1~MD-8 判据。
> 审视对象：本 spec v1.0；审视后修正已回写 §0/§2/§3/§4/§6（版本 v1.1）；v1.2 追加 SS-15「多作用域参数承载」审视并回写 §0/§1/§3/§5/§6/§8。

### 8.1 审视判据

| 维度 | 判据 | 不达标表现 |
|---|---|---|
| 单一事实 | 同一业务事实只有一个权威字段/表/写入口；其他位置只能是引用、快照或派生，并有优先级/覆盖规则 | 两个表都能维护同一事实（如供件号、价格、单位换算），消费方各读各的 |
| MD-1 | 每类事实只有一个写入口；系统/溯源字段不可被通用 CRUD 改写 | 同字段既有 API 写入又有服务旁路；YAML 回补后把内部列暴露成可随意编辑 |
| MD-2 | 业务枚举在 YAML `enum_values` 声明并挂 `value_help.source.enum_type_id`，枚举有幂等种子 | service 内硬编码字符串集合、取值不受约束 |
| MD-3 | 派生/投影/快照/溯源字段带 `semantics.readonly_always: true` + `ui.editable: false` | 只靠前端置灰，直连 API 可改 |
| MD-4 | JSON 字段有 `json_contract`，在服务边界校验，非法即拒 | 任意 dict 入库 |
| MD-5 | 缺配置/冲突 fail-closed，错误码可诊断 | 重复有效记录静默取一条、非法引用静默放行 |
| MD-6 | YAML 是 DDL 唯一真源；迁移只做 YAML 表达不了的内容（旧库 ALTER/数据），且与 YAML 基线等价 | 迁移手写 DDL 漂移；DB 多余列无人发现 |
| MD-7 | 同义对象复用既有资产，不平行新建 | 为供件号/采购单位换算/价格另建一套表或字段 |
| MD-8 | UI 三态与权限码 `{bo}:{action}` 声明在 YAML；菜单/权限/授权单源且可达 | 页面/按钮靠手工登记；角色无权限导致菜单不可达 |

### 8.2 单一事实（SS）逐项复核

| 编号 | 事实点 | 风险/证据 | 本轮裁决 | 任务 |
|---|---|---|---|---|
| SS-01 | 协议对方与客户/供应商标识层级 | `rate_tables.party_id`（YAML）vs `supplier_party_id`（迁移）并存；`rate_records.keys.customer_account_id` 另走条件键；容易误读为“销售价目表必须填 party_id” | 三层口径：① 协议头/伙伴层 `party_id` 或采购专用 `supplier_party_id`（必填 required_if）；② 交易/账户层 `customer_account_id`（`keys` 条件键，不变）/`supplier_account_id`（默认档案）；③ 客户专属价不改走 party_id。双列长期归并留 P2 | T01/T03/P2 |
| SS-02 | 物料销售单位双源（`items.sales_uom` vs `item_uom_conversions.is_sales_uom`） | 既有 I-10 守卫；本轮不触碰 | 保持不变；P1 的采购单位不复用/不新增 `is_purchase_uom` 标记，按 SS-09 以“可换算”判定 | — |
| SS-03 | 客户销售组织覆盖字段消费契约 | 研究列为 P0，但 v1.0 漏写；`currency_id` / `tax_classification_id` 无消费者 | v1.1 补 §2.3-1.1 契约表与测试：`payment_term_id`/`incoterm_code` 订单默认三阶回退；`rate_table_id` 定价二阶回退；`currency_id`/`tax_classification_id` 标预留（P2） | T03 |
| SS-04 | “安全库存/缓冲”多概念同名 | v1.0 曾拟新增 `items.safety_stock_qty`，成为第 4 个近似概念，且实际作用域可能是 item / org+item / location+item（v1.2 修正） | **不落 items 物理列**（D4/SS-15）：安全库存属多作用域计划参数，P2 由作用域计划参数规则承载（物料/物料组 × 组织/地点）；与 `inventory_policies.safety_buffer_*`（全渠道可售缓冲）、`channel_listings.safety_stock_buffer`（渠道上架保留）、`retail.restock_lead_days`（零售补货控制参数）保持语义隔离，不互相复用 | P2 |
| SS-05 | 促销/返利 vs 费率记录 | 既有边界；本轮不动 | 保持 P2 裁决，不改变销售订单取价链，不在 P1 引入第二套让利事实 | P2 |
| SS-06 | 税分类无消费者 | 既有字段全空；本轮不接线 | `customer_sales_orgs.tax_classification_id` 标注预留；`items.tax_classification_id` 既有不动；P2 再接规则 | T03/P2 |
| SS-07 | `item_attribute_values` 租户隔离与属性边界 | 研究 MD-03 曾建议 EAV 字典；但 `attribute_definition.yaml` 明确“参与计算/需索引/被引用参数一律提物理字段”，且该表 tenancy exempt | 采纳边界（D4）：计算型参数不落 EAV 字典、不写 `item_attribute_values`；按作用域分派到 items 物理列 / supplier_item_infos / P2 作用域计划参数规则；租户化仍留 P2（PG RLS phase0） | T04/T05/P2 |
| SS-08 | 币种双口径（code vs id） | `rate_tables.currency` / `rate_records.currency` 为 code；主数据货币引用为 id | 不改既定零主数据依赖；新对象不在 `supplier_item_infos` 存 currency（避免双重事实），只保留 `rate_table_id` 指针，币种由 rate_table 承担 | T05/P2 |
| SS-09 | 采购单位单一事实链（新） | v1.0 新加 `items.purchase_uom_id` / `supplier_item_infos.purchase_uom_id`，但只有 value_help 存在性校验，无换算守卫；且存在 `sales_uom` I-10 可类比 | 权威链：供应商物料记录覆盖 > 物料全局 `purchase_uom_id` > `items.base_uom`；换算事实唯一在 `item_uom_conversions`。非空值须 = base_uom 或存在换算链（D11），守卫复用 `uom_conversion_guard_service`，并扩展换算行删除保护；P1 不新增 `is_purchase_uom` 列 | T04/T05/T07 |
| SS-10 | 供应商料号（新） | v1.0 在 `supplier_item_infos` 建 `supplier_part_no`，与既有 `item_xrefs`（明确“客户/供应商/制造商件号一律 xref 化”，唯一键 `(item_id, partner_type, partner_id)`）**双源冲突** | 删除 `supplier_item_info.supplier_part_no`；供件号唯一归 `item_xrefs`（`partner_type='vendor'`, `partner_id=supplier_party_id`）。本对象 UI 如需展示走既有 xref 关联，不落冗余列 | T05/T07 |
| SS-11 | 供应商-物料参数 vs 寻源/询价/价格/计划 | 多个对象都有 `lead_time_days`/`moq`/价格相关字段，且同名参数作用域不同（v1.2 补） | 事实分工：`supplier_item_infos` = 供应商×物料×组织执行主数据（采购单位/供应商承诺提前期/采购口径起订量/采购倍数/默认价目表**指针**）；`items` = 物料内在默认（`purchase_uom_id` 默认值；`min_order_qty`/`order_multiple` 为销售口径，已被销售订单守卫消费，不与采购域互相覆盖）；`supplier_response_lines` = 寻源报价**证据**（快照，不反向覆盖主数据）；`sourcing_rule_lines` = 选谁/比例/优先级；`purchase_pricing_determinations` = 采购价目表选择规则；`rate_tables`/`rate_records` = 价格与阶梯唯一事实；P2 作用域计划参数规则 = 物料/物料组 × 组织/地点的计划假设（安全库存/再订货点/计划提前期），提前期消费优先级 info record > 计划规则。P1 不做自动同步 | T05/P2 |
| SS-12 | 有效期与状态生命周期 | `supplier_item_infos.valid_from/to`、`items.status`、`rate_tables.status` + `rate_records.valid_from/to`、`sourcing_rule.effectivity_*` 各自独立 | 各对象只裁决自身有效期；`resolve` 仅用 `supplier_item_infos` 有效期 + `status='active'`；价目表指针消费时（P2）必须另行核对 rate_table approved/valid，不互相传播；交易行快照仍由既有单据域负责 | T05/P2 |
| SS-13 | 供应商身份/档案口径（新） | `supplier_party_id`（采购订单用 `bo party`）vs `item_xrefs.partner_id`（`party_archive` 视图）；`supplier_account_id` 可选档案 | 同一底层 `parties.id`，`party` 与 `party_archive` 是访问面差异；`supplier_item_info.supplier_party_id` 沿用采购订单口径 `bo party`；`supplier_account_id` 非解析键、仅默认档案（归属校验视 `vendor_accounts.relation_id` 链路实现核对，不确定则 P2） | T05/T07/P2 |
| SS-14 | 溯源列写入口（新） | v1.0 回补 YAML 后 `source_negotiation_id` / `source_response_line_id` 对新通用 BO 可见 | 标 `semantics.readonly_always: true` + `ui.editable: false`，仅授标/寻源服务写入，通用 BO 直写忽略/拒绝（D13） | T01/T07 |
| SS-15 | 多作用域参数承载（新，v1.2） | `safety_stock_qty` 可能按 item / org+item / location+item 维护；`lead_time_days` 有供应商承诺 / 物料 / 组织 / 地点多种作用域；`purchase_uom_id` / `min_order_qty` / `order_multiple` 也有物料全局与供应商物料两层 | 统一按作用域分层（§3.1 矩阵 / D4）：① 物料内在/默认 → items 物理列（P1 仅 `purchase_uom_id`）；② 供应商×物料×采购组织 → `supplier_item_infos`；③ 多作用域计划参数 → P2 专用「作用域计划参数规则」（item/item_group/org/location + 优先级 + 有效期 + 状态 + 类型化数值列，同级冲突/有效期重叠 fail-closed）；④ 既有 items 全局字段（`abc_class`/`sales_uom`/`tax_classification_id`/`shelf_life_days`）本轮不动，组织级需求 P2 评估。不复用控制参数（维度不足）、decision_table（无数值决策类型）、inventory_policies（语义不同） | T04/T05/P2 |

### 8.3 元数据模型驱动（MD-1~MD-8）逐项评估

| 判据 | 本 spec 对应证据/设计 | 判定 | 缺口/处置 |
|---|---|---|---|
| MD-1 单写入口 | P0 只补 YAML 真源不改写入链；溯源列 readonly_always；`supplier_item_infos` 写入口唯一为通用 BO + `supplier_item_info_guard_interceptor`，`resolve` 纯只读；价格写入口保持 `rate_tables` 发布动作/`supplier_award_service` | 部分覆盖 | `rate_tables.supplier_party_id/scope_bo` 仍可由通用 BO 维护且授标也写（既有双入口）；P0 仅加 required_if，不在本轮重构写入口；`supplier_account_id` 归属守卫待实现核对（P2 候选） |
| MD-2 枚举声明 | 新对象 `supplier_item_infos.status` 使用 `enum_values(active/inactive)` + CHECK + `active_status` value_help 种子；历史 `rate_tables.scope_bo`、`purchase_pricing_determinations.agreement_scope/status` 属 D8 例外（不加 enum_values/CHECK，保持迁移链一致） | 部分覆盖（有意例外） | 历史列取值仍由服务硬编码（`sales_order`/`purchase_order`、`local`/`global`、`active`）——登记为债务，P2 若做表重建/租户化时再补 CHECK 与枚举单源 |
| MD-3 派生/快照只读 | 无新增派生计算列/JSON；溯源列 `source_negotiation_id`/`source_response_line_id` 声明 `readonly_always` + `ui.editable:false`；`items` 新参数为可维护主数据，不冻结（与 min_order_qty 同口径），交易快照由单据行承担 | 已覆盖（补声明后） | 测试需验证通用 BO/直线 API 不能改写溯源列；`supplier_item_infos.status` 仅 active/inactive 生命周期，不做状态机 |
| MD-4 JSON 契约 | 不新增 JSON 字段；`rate_records.keys` 既有 `json_contract`/key_schema 不变；`supplier_item_infos` 全为标量列；`purchase_pricing_determination` 全标量 | 已覆盖 | 无需新增；若未来把“供应商物料扩展属性”塞本对象 JSON，必须先补 `json_contract`，本轮禁止 |
| MD-5 fail-closed | `supplier_item_info.resolve` 同优先级多条 active → `SUPPLIER_ITEM_INFO_CONFLICT`；采购单位不可换算被守卫拒绝；`rate_table_id` 指针不满足同供应商/approved/purchase_order 抛 `SUPPLIER_ITEM_INFO_RATE_TABLE_INVALID`；缺省 `scope_bo` 时序有测试覆盖 | 部分覆盖（修正后） | `required_if` 只在 `other_field` 出现在 record 时触发——落地必须保证默认值先应用或测试覆盖“缺省 scope_bo”，否则存在静默绕过；`supplier_account_id` 归属一致性按实现核对 |
| MD-6 YAML 为 DDL 真源 | P0 回补 7 列 + 1 表进 YAML 并重生成 SQL/PG 快照；T03 用 `extra_columns` 堵 DB 多余列盲区；P1 YAML 先行；v625 只做旧库 ALTER/CREATE + 权限菜单种子，DDL 与生成基线逐列对齐并由 drift 测试守护；不修改 v179/v325 | 已覆盖（流程约束） | 迁移手写 DDL 是既有 HCM v623 同模式，靠 drift 测试 + verify 保证等价；若后续平台提供“从 YAML 生成迁移片段”工具再统一替换 |
| MD-7 复用既有资产 | 供件号复用 `item_xrefs`（SS-10）；单位换算/守卫复用 `item_uom_conversions` + `uom_conversion_guard_service`（SS-09）；价格复用 `rate_tables`/`rate_records`；伙伴/档案复用 `party`/`vendor_account`；不新建第二套价目表/换算表/供件号表；`item_attribute_values` 因属性边界不用于计算型参数（SS-07） | 已覆盖（修正后） | `item_uom_conversions` 不新增 `is_purchase_uom`；若未来需“采购可用单位白名单/换算因子按采购视图区分”另立 P2 评估 |
| MD-8 UI 三态与权限/菜单 | 新对象 YAML 声明 list/form/detail + `actions.create` 权限 `supplier_item_info:create` + `category_config.create_permission`；菜单不写 YAML `menu`，由 v625 `MENUS` 写库并登记 `MIGRATION_OWNED_MENUS`（避免 HCM 踩过的 YAML 菜单声明校验问题）；权限 4 个由 `PERMISSION_SEEDS` 写入并授 admin | 部分覆盖 | 基线 `permission_sets` 只有 `admin` / `editor`，无 `purchase_manager`；`ROLE_GRANTS` 中 `purchase_manager` 不存在即跳过，实际可用角色只有 admin。不在迁移里私造角色集（权限扩散风险）；验收以 admin 为准，采购业务角色种子登记 P2 |

### 8.4 审视结论：v1.1 / v1.2 修正与遗留缺口

**已在 v1.1 修正（本轮不实现代码）**：
1. 移除 `supplier_item_info.supplier_part_no`（SS-10 → D10，避免与 `item_xrefs` 双源）；
2. 补采购单位换算守卫与换算行删除保护（SS-09 → D11）；
3. 解析契约明确 `supplier_account_id` 非键 + 同优先级多条 fail-closed（SS-13/MD-5 → D12）；
4. 溯源列声明只读，阻止通用 BO 直写（SS-14 → D13）；
5. 澄清 `party_id` / `supplier_party_id` / `customer_account_id` 三层口径，避免误改销售价目表（SS-01 → D2）；
6. 补齐客户销售组织消费契约表与测试（SS-03）；
7. 明确计划安全库存与全渠道安全缓冲的语义隔离（SS-04；v1.2 进一步改为不落 items 列）；
8. `supplier_item_info` 显式 `org_scope: {mode: global}` 并补写入守卫与测试矩阵。

**v1.2 追加修正（多作用域参数，SS-15）**：
9. 移除 `items.safety_stock_qty`：改为 P2 作用域计划参数规则承载（item / org+item / location+item）；
10. 移除 `items.lead_time_days`：供应商承诺提前期由 `supplier_item_infos.lead_time_days` 承载（P1），计划假设提前期由 P2 作用域计划参数规则承载，消费优先级 info record > 计划规则；
11. T04 仅保留 `items.purchase_uom_id`（可被 `supplier_item_infos.purchase_uom_id` 覆盖），并补 §3.1 参数承载分层矩阵；
12. 澄清 `items.min_order_qty/order_multiple`（销售口径，已被 `sales_order_guard_service` 消费）与 `supplier_item_infos` 同名字段（采购口径）分域并存、不互相覆盖、不跨域 fallback。

**仍为缺口/债务（已登记，不阻塞 P0/P1 实现）**：
- `rate_tables.party_id` / `supplier_party_id` 双列长期归并（SS-01）；P1 只冻结口径 + 回填；
- 历史价格列无 YAML CHECK/enum（D8/MD-2）——需表重建类迁移才可解，留 P2；
- `purchase_manager` 等采购角色权限集缺失（MD-8）——只有 admin 可用，P2 角色种子；
- `supplier_account_id` 归属供应商的跨表守卫依赖 `vendor_accounts.relation_id → party_relations` 链路确认（SS-13）；
- `item_attribute_values` 租户化与描述性属性治理（SS-07）、`purchase_pricing_determinations` 租户化（D1）、销售范围/税分类/促销返利/补货计算接线（SS-05/SS-06/P2）；
- 多作用域计划参数无载体（SS-15）：`safety_stock_qty`、再订货点、组织/地点级计划提前期须等 P2 作用域计划参数规则立项，P1 不落 items 列；
- 既有 items 全局字段（`abc_class`/`sales_uom`/`tax_classification_id`/`shelf_life_days`）是否需要组织级作用域，留 P2 按业务触发评估；
- `purchase_pricing_determinations` 缺物料/物料组维度（SS-15 矩阵）、`rate_records` 作用域表达分散在协议头 + `keys` + 阶梯列 + `ship_to_location_id`，均不在本轮重构。

### 8.5 明确保持不改的元数据口径

- 历史迁移 v179/v325/v622/v623 不改；`purchase_pricing_determinations` 不加 `tenant_id`、不改 `scope_bo`/`agreement_scope`/`status` 列 CHECK；
- 不改价格引擎零主数据依赖（currency/rate_unit 仍 code/无 FK）；不改 `sales_uom` I-10 守卫与 `item_uom_conversions` 结构（不加 `is_purchase_uom`）；
- 不写 `item_attribute_values`、不启用 `attribute_definitions` 新字典；
- 不把 `safety_stock_qty` / `lead_time_days` 落 `items` 物理列；P1 不新建作用域计划参数规则对象（P2 单独立项）；
- 不在 `supplier_item_infos` 存价格/阶梯/币种/供件号/优先级；不改寻源规则语义；不改 `items.min_order_qty/order_multiple` 的销售口径；
- 不改既有单据取价/寻源/订单行为；`SupplierItemInfoService.resolve` 仅作只读契约，P2 再接线；
- 菜单展示字段单源 = 迁移 `MENUS` + `MIGRATION_OWNED_MENUS`（YAML 仅 `skip_auto_menu: true`），不双写 `ui_view_config.menu`。
