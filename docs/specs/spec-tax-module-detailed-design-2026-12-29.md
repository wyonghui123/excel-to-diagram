# 税务模块细化设计（对象 / 关系 / 流程 / 逻辑）

> 日期：2026-12-29
> 状态：**v0.3（方案定稿；实现受门禁 G1 约束，不直接进入实施）**
> 元数据合入：§10（MD-R1…MD-R8）｜决策冻结：§11（RC-01…RC-11 / DM-1…DM-5 / A-1…A-7）
> 统一主清单：[plan-tax-module-master-tasks-2026-12-29.md](plan-tax-module-master-tasks-2026-12-29.md)
> 上游：[plan-tax-module-proposal-2026-12-29.md](plan-tax-module-proposal-2026-12-29.md)（初步方案建议）
> 对标依据：[research-fusion-tax-module-2026-12-19.md](research-fusion-tax-module-2026-12-19.md)、[research-sap-tax-module-2026-12-19.md](research-sap-tax-module-2026-12-19.md)、[research-other-head-products-tax-module-2026-12-29.md](research-other-head-products-tax-module-2026-12-29.md)
> 依赖契约：[spec-pricing-amount-layer-2026-12-28.md](spec-pricing-amount-layer-2026-12-28.md)（`tax_rounding_level`、`pricing-snapshot.v1`、`compute_document_tax`）；实施前以该规格实际落地接口为准。
> 性质：对象字段、关系、流程、判定逻辑的细化设计说明；所有表名/字段名/枚举值为设计建议，实施前按 schema 评审与平台约定（`type: number` + `decimal_places: 4`、`enum_values`、`relations`、`states/transitions/rules`）落地。

---

## 0. 范围与阶段标记

- 本文覆盖 **P0（地基与可解释）** 与 **P1（规则化与治理）** 的对象与逻辑，**P2（预扣税 / 进项回收 / 外部引擎路由 / 申报运行）** 给出对象骨架与关键口径，**P3** 仅在文末列扩展点。
- 标记说明：`[复用]` 现状对象不改造；`[扩展]` 现有对象 additive 字段；`[新增 P0/P1/P2]` 新对象。
- 设计前提（对应 proposal D-03）：税率解析只经 `meta/core/tax_rate_resolver.py`；金额/税额/舍入/聚合只经金额层（`amount_kernel`、`compute_document_tax`、`tax_rounding_level`、`pricing_snapshot`），税务模块不重复实现金额逻辑。
- 术语：
  - **交易锚点税码**：现有 `tax_code`（`tax_codes` 表），单据行通过 `tax_code_id` 引用，作为税率/处理方式/外部系统的稳定入口。
  - **确定（Determination）**：给定交易上下文，选出税制、辖区、税务登记、税状态、税率、税基、计算与回收配置并产出税行 + trace 的过程。
  - **税行（Tax Line）**：确定的结果单元，即「某税种 × 税率 × 税基 → 税额」；落库到单据行（`tax_amount` 等现有列）与税务事实表（`tax_transaction_lines`）。

---

## 1. 对象清单（增量总览）

| # | 对象 | 表名 | 阶段 | 变更方式 | 说明 |
|---|---|---|---|---|---|
| 1 | 税码 | `tax_codes` | 现有 | `[扩展]` | 增加 `regime_id` / `jurisdiction_id` / `tax_status_id` / `reporting_code`（均 nullable，保旧） |
| 2 | 税率 | `tax_rates` | 现有 | `[复用]` | 半开区间 `[effective_from, effective_to)`，唯一键 `(tax_code_id, effective_from)` |
| 3 | 税务分类 | `tax_classifications` | 现有 | `[扩展]` | `applicable_to ∈ {customer, supplier, item}`；新增 `default_tax_code_id`（nullable）用于推导默认税码 |
| 4 | 税务登记 | `party_tax_registrations` | 现有 | `[复用]` | 伙伴 × 国家 × 税种，主号唯一（守卫 G5） |
| 5 | 税制 | `tax_regimes` | 新增 P1 | 新对象 | 顶层容器：国家 + 税种 + 配置归属（全局 / 法人覆盖） |
| 6 | 税辖区 | `tax_jurisdictions` | 新增 P1 | 新对象 | 国家 / 省州 / 地市 / 特殊税区；可挂 `region` 节点 |
| 7 | 税状态 | `tax_statuses` | 新增 P1 | 新对象 | 应税 / 零税率 / 免税 / 不征税，决定是否生成税行与税行值 |
| 8 | 税规则 | `tax_rules` | 新增 P1 | 新对象 | 阶段 + 优先级 + 条件集 + 结果（多态引用）+ 生效期 |
| 9 | 条件集 | `tax_condition_sets` | 新增 P1 | 新对象 | 条件行容器，`match_mode = all / any` |
| 10 | 条件行 | `tax_condition_lines` | 新增 P1 | 新对象 | 因子 + 运算符 + 取值；因子限定固定枚举 |
| 11 | 豁免/例外 | `tax_exemptions` | 新增 P1 | 新对象 | 按客户 / 物料 / 分类 / 辖区 / 税码维度的有效期豁免与覆盖 |
| 12 | 确定轨迹 | `tax_determination_traces` | 新增 P1 | 新对象 | 完整 trace 落库（按开关/排障），按来源单据与行检索 |
| 13 | 税务事实行 | `tax_transaction_lines` | 新增 P1 | 新对象 | 税务数据底座；从各单据税行投影，供报表/对账/锁期 |
| 14 | 税务期间 | `tax_reporting_periods` | 新增 P1 | 新对象 | 法人级期间，状态机 `draft → preliminary → final → locked` |
| 15 | 报表运行 | `tax_report_runs` | 新增 P2 | 新对象 | 预报表/最终报表生成记录（输入条件、结果摘要、输出） |
| 16 | 预扣类型 | `withholding_tax_types` | 新增 P2 | 新对象 | 计算点（发票/付款）、基数口径（净额/含税/不含税）等 |
| 17 | 预扣代码 | `withholding_tax_codes` | 新增 P2 | 新对象 | 税率（半开区间）、收款人类别、官方申报键、减免标识 |
| 18 | 预扣证书 | `withholding_tax_certificates` | 新增 P2 | 新对象 | 客户/供应商减免证书、有效期、减按税率 |
| 19 | 回收类型 | `tax_recovery_types` | 新增 P2 | 新对象 | 主/次回收类型与默认回收率 |
| 20 | 回收率 | `tax_recovery_rates` | 新增 P2 | 新对象 | 按税码/辖区/日期/优先级的回收率 |
| 21 | 引擎路由 | `tax_engine_routes` | 新增 P2 | 新对象 | 按法人/国家/税种路由内部或外部税务引擎 |
| 22 | 快照税段 | `pricing-snapshot.v1.tax` | 新增 P0 | 内嵌 JSON | 不新增业务列，扩展金额层快照结构（见 §5.4） |

---

## 2. 复用对象与 additive 扩展

### 2.1 `tax_codes`（税码）— `[扩展]`

现有字段（不改变语义）：`id / code / name / country_id / tax_type(vat|gst|sales_tax|excise|customs_duty|other|none) / direction(sales|purchase|both) / tax_treatment(standard|zero_rated|exempt|out_of_scope) / rate_source(internal|external) / rounding / exemption_reason / external_tax_system / description / status(active|inactive) / created_at`。

新增字段（全部 nullable，旧数据零迁移）：

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `regime_id` | integer | FK→`tax_regimes.id`，nullable | 所属税制；为空表示未接入税制（沿用旧路径） |
| `jurisdiction_id` | integer | FK→`tax_jurisdictions.id`，nullable | 默认辖区；为空时由供应地/国家推导（或保持空） |
| `tax_status_id` | integer | FK→`tax_statuses.id`，nullable | 默认税状态；必须与 `tax_treatment` 一致（守卫 T2） |
| `reporting_code` | string(40) | nullable | 税务申报道具的报表代码（Fusion Reporting Type/Code 的轻量替代），事实表快照使用 |

兼容性口径：
- `tax_treatment` 仍是现有单据/金额层的读侧真源；`tax_status_id` 是新增确定引擎与报表侧的真源，二者一致性由守卫保证（见 §4 守卫清单 T2）。
- 新增字段不影响现有 `tax_rate_resolver`、`TaxGuardService`、金额层调用；旧代码不读新字段，行为不变。
- 现有 C1（免税/不征税须 `exemption_reason`）、C2（`rate_source=external` 须 `external_tax_system`）保持不变。

### 2.2 `tax_rates`（税率）— `[复用]`

- 现有字段：`id / tax_code_id / effective_from / effective_to(nullable) / rate_percent(0≤r<100，4 位小数) / is_provisional / legal_basis / description / created_at`；`temporal_semantics: half_open`；唯一键 `(tax_code_id, effective_from)`。
- 解析唯一入口：`resolve_tax_rate` / `resolve_required_tax_rate` / `resolve_tax_context`（`meta/core/tax_rate_resolver.py`）；按 `effective_from DESC, id DESC LIMIT 1`，缺税率抛 `TaxRateMissingError(code=TAX_RATE_MISSING)`。
- 本模块不修改其结构；规则引擎「直取税率」结果（`result_type=rate_row`）引用 `tax_rates.id`，必须校验该行所属税码与规则目标税码一致、且在业务日期有效（守卫 R4）。

### 2.3 `tax_classifications`（税务分类）— `[复用]`

- 现有字段：`id / code / name / applicable_to(customer|supplier|item) / country_id(nullable，通用分类为空) / description / status(active|inactive) / created_at`；业务键 `(code, applicable_to)`。
- 挂点现状（实施前已核对 YAML）：`items.tax_classification_id`、`vendor_accounts.tax_classification_id`、`customer_accounts.tax_classification_id`、`customer_sales_org.tax_classification_id` 均已存在，无需新增挂点字段。
- 新增字段（nullable，旧数据零迁移）：

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `default_tax_code_id` | integer | FK→`tax_codes.id`，nullable | 该分类的默认交易锚点税码；为空表示不提供默认（推导链继续下落或报缺失） |

- 守卫 T3：`default_tax_code_id` 非空时，税码必须 `status=active`；方向一致（`applicable_to=customer` 要求 `direction ∈ {sales, both}`，`supplier` 要求 `{purchase, both}`，`item` 不限）；若 `country_id` 非空则税码 `country_id` 必须一致或税码为通用（`country_id IS NULL`，若该列允许空）。违反抛 `TaxGuardError(rule='classification_default_tax_code_invalid')`。
- 默认税码推导只读 `default_tax_code_id`（见 §5.2），不在确定引擎中按名称/编码猜测匹配。

### 2.4 `party_tax_registrations`（税务登记）— `[复用]`

- 现有字段：`id / party_id / country_id / tax_type / registration_number(immutable) / is_primary / valid_from / valid_to / status(active|inactive) / created_at`；守卫 G5 主号唯一、G6 有效期自洽；`registration_number` 不可变（改号 = 停旧建新）。
- 确定引擎第 4 步读取：按 `(party_id, country_id, tax_type)` + `status=active` + 业务日期在 `[valid_from, valid_to)` 内筛选；优先 `is_primary=true`，其次 `valid_from DESC, id DESC`；命中结果写入 trace（`registration_id` 与号码快照）。

---

## 3. 新增对象字段定义（P1 主数据与数据底座）

> 约定：所有新增业务对象带 `id`（自增主键）、`status`（`active/inactive`，含对应 `states/transitions/rules`）、`created_at`（datetime）；审计段按平台默认模板。`[新增 P1]` 对象在 `meta/tests/layering_baseline.json` 与租户表注册中按平台脚本生成，不手写漂移。

### 3.1 `tax_regimes`（税制）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `code` | string(40) | 是 | — | 税制编码（租户内唯一，大写字母/数字/下划线） |
| `name` | string(120) | 是 | — | 名称，如「中国大陆增值税」「欧盟 VAT」「美国销售税」 |
| `country_id` | integer | 是 | — | 国家/地区（`region` 国家级节点，参数绑定 `level=country`） |
| `tax_type` | string | 是 | — | 枚举复用 `tax_codes.tax_type`（vat/gst/sales_tax/excise/customs_duty/other） |
| `owner_scope` | string | 是 | `global` | 配置归属：`global`（全局共享）/ `legal_entity`（法人覆盖） |
| `owner_org_id` | integer | 否 | null | `owner_scope=legal_entity` 时必填，引用 `orgs.id`（须为法人组织）；`global` 时必须为空（守卫 R1） |
| `effective_from` | date | 是 | — | 生效起始日（含） |
| `effective_to` | date | 否 | null | 生效截止日（不含；空=长期） |
| `description` | string(255) | 否 | null | 说明 |
| `status` | string | 是 | `active` | `active / inactive` |

约束与索引：
- 唯一 `(code)`；索引 `(country_id, tax_type, status)`、`(owner_scope, owner_org_id, status)`。
- 守卫：R1 归属自洽（`owner_scope=legal_entity ⇔ owner_org_id 非空` 且组织为法人）；R2 区间自洽（`effective_to > effective_from`，复用 `tax_rate_resolver.ranges_overlap` 判定同 `(code)` 不重叠——code 唯一已保证）；R3 `tax_type` 必须为合法枚举且非 `none`。
- 确定引擎候选集（§4.1 第 1 步）：按交易国家 + 候选税种 + 业务日期 + 归属过滤 `status=active` 且生效；法人覆盖条目优先于全局条目（`owner_scope` 排序：`legal_entity` > `global`），同级 `effective_from DESC, id DESC` 取唯一；命中写入 trace。

### 3.2 `tax_jurisdictions`（税辖区）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `code` | string(40) | 是 | — | 辖区编码（租户内唯一） |
| `name` | string(120) | 是 | — | 辖区名称 |
| `country_id` | integer | 是 | — | 国家/地区（`region` 国家级节点） |
| `region_id` | integer | 否 | null | 下级区划（`region` 省级/地市/区县节点；国家级辖区为空） |
| `jurisdiction_type` | string | 是 | `country` | `country / state / province / city / special_zone`（省与州统一用 `state` 或细分由实施评审；本文采用 `country/state/city/special_zone/province` 子集按国家语义二选一，枚举锁定后不得漂移） |
| `regime_id` | integer | 否 | null | 归属税制（为空表示跨税制通用辖区） |
| `effective_from` | date | 否 | null | 生效起始日（空=不限定） |
| `effective_to` | date | 否 | null | 生效截止日（不含） |
| `description` | string(255) | 否 | null | 说明 |
| `status` | string | 是 | `active` | `active / inactive` |

约束与索引：
- 唯一 `(code)`；唯一 `(country_id, region_id, jurisdiction_type)`（`region_id` 为空时用 `country` 级唯一）；索引 `(country_id, status)`、`(regime_id, status)`。
- 守卫：J1 `region_id` 非空时其 `level` 必须低于 `country` 且所属国家等于 `country_id`（追溯 `region.parent_id` 树）；J2 有效期自洽；J3 `regime_id` 非空时其 `country_id` 必须等于本对象 `country_id`。
- 供应地 → 辖区解析（§4.1 第 2 步）：给定供应地国家 + 可选下级 region，按「`(country_id, region_id)` 精确 → `(country_id, region_id IS NULL)` 退一级 → 无匹配则无辖区」；多条命中按 `effective_from DESC, id DESC` 取一条并写入 trace；`jurisdiction_type` 与 `tax_code.jurisdiction_id` 无强绑定。

### 3.3 `tax_statuses`（税状态）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `code` | string(40) | 是 | — | 状态编码（租户内唯一，如 `STANDARD`/`ZERO`/`EXEMPT`/`OUT_OF_SCOPE`） |
| `name` | string(120) | 是 | — | 名称 |
| `regime_id` | integer | 否 | null | 归属税制（null=全局通用词表） |
| `tax_treatment` | string | 是 | — | 复用枚举 `standard / zero_rated / exempt / out_of_scope` |
| `line_behavior` | string | 是 | — | 税行行为：`taxable`（按税率计算并生成税行）/ `zero_line`（生成 0 税额税行，用于零税率、免税申报）/ `no_line`（不生成税行，不征税/未纳入范围） |
| `default_rate_required` | boolean | 是 | `true` | 是否要求税率存在（`taxable` 必须 true；`zero_line`/`no_line` 可为 false） |
| `description` | string(255) | 否 | null | 说明 |
| `status` | string | 是 | `active` | `active / inactive` |
| `created_at` | datetime | 是 | now | 创建时间 |

约束与索引：
- 唯一 `(code, regime_id)`（`regime_id` 为空的唯一性由守卫保证，避免 NULL 唯一语义差异）；索引 `(regime_id, status)`。
- 守卫：S1 `line_behavior` 与 `tax_treatment` 映射一致：`standard→taxable`；`zero_rated→zero_line`；`exempt→zero_line`；`out_of_scope→no_line`；S2 `tax_treatment=standard ⇔ default_rate_required=true`（其余必须 false）；S3 同 `(code, regime_id)` 不重复（含 `regime_id IS NULL` 的全局条目）。
- 税行行为口径（与 Fusion 适用性九步对齐）：`no_line` 在适用性阶段剔除税种、不产出税行，但 trace 记录淘汰原因 `not_applicable`；`zero_line` 产出 `rate_percent=0, tax_amount=0` 的税行并进入事实表与申报口径；`taxable` 生成正常税行。

### 3.4 `tax_rules`（税规则）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `code` | string(40) | 是 | — | 规则编码（租户内唯一） |
| `name` | string(120) | 是 | — | 名称 |
| `stage` | string | 是 | — | 阶段：`place_of_supply` / `applicability` / `registration` / `status` / `rate` / `basis` / `calculation` / `recovery`（`basis`/`calculation` 为预留，P1/P2 守卫拒收规则） |
| `priority` | integer | 是 | `100` | 优先级，**数值越小越先**；同优先级按 `effective_from DESC, id ASC` |
| `regime_id` | integer | 否 | null | 作用税制（null=跨税制；仅当不限定税制时允许） |
| `tax_code_id` | integer | 否 | null | 作用候选税码（null=税制下全部候选税）；设置时校验结果引用属于该税码（守卫 R5） |
| `condition_set_id` | integer | 否 | null | 条件集（null=无条件，恒匹配） |
| `result_type` | string | 是 | — | 结果类型：`place_basis` / `jurisdiction` / `tax_code` / `tax_status` / `registration_role` / `rate_row` / `skip` / `recovery_type` |
| `result_ref_id` | integer | 否 | null | 多态引用：`jurisdiction`→`tax_jurisdictions.id`、`tax_code`→`tax_codes.id`、`tax_status`→`tax_statuses.id`、`rate_row`→`tax_rates.id`、`recovery_type`→`tax_recovery_types.id`；其余为空 |
| `result_value` | string(40) | 否 | null | 枚举结果：`place_basis ∈ {ship_from, ship_to, sold_to, bill_to}`；`registration_role ∈ {first_party, counterparty}`；`skip` 固定 `skip`；其余为空 |
| `effective_from` | date | 是 | — | 生效起始日（含） |
| `effective_to` | date | 否 | null | 生效截止日（不含） |
| `description` | string(255) | 否 | null | 说明 |
| `status` | string | 是 | `active` | `active / inactive` |
| `created_at` | datetime | 是 | now | 创建时间 |

阶段 → 结果契约（守卫 R4 强制）：

| stage | 允许 result_type | 语义 |
|---|---|---|
| `place_of_supply` | `place_basis` / `jurisdiction` | 指定供应地取值依据，或直接钉住辖区 |
| `applicability` | `tax_code` / `tax_status` / `skip` | 替换候选税码 / 覆盖税状态 / 本候选不生成税行 |
| `registration` | `registration_role` | 决定取第一方还是对手方登记号 |
| `status` | `tax_status` | 覆盖税状态 |
| `rate` | `rate_row` | 直取指定税率行（对应 Fusion 直取税率规则） |
| `recovery`（P2） | `recovery_type` | 指定回收类型 |

约束与索引：
- 唯一 `(code)`；索引 `(stage, status, priority, effective_from)`、`(regime_id, stage, status)`、`(tax_code_id, stage, status)`。
- 守卫：R4 阶段-结果契约（含 `result_ref_id`/`result_value` 互斥与必填）；R5 结果引用目标存在、`status=active`；`rate_row` 的目标 `tax_rates.tax_code_id` 在规则 `tax_code_id` 非空时必须相等；`tax_code`→`tax_statuses`/`tax_codes` 的 `tax_treatment` 由目标对象自身保证；R6 `effective_to > effective_from`；R7 `condition_set_id` 存在且启用。运行时若结果目标已失效/不在有效期，按 §5.5.1「结果失效」处理并记录 trace。

### 3.5 `tax_condition_sets`（条件集）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `code` | string(40) | 是 | — | 条件集编码（租户内唯一） |
| `name` | string(120) | 是 | — | 名称 |
| `match_mode` | string | 是 | `all` | `all`（全部条件行命中）/ `any`（任一命中） |
| `description` | string(255) | 否 | null | 说明 |
| `status` | string | 是 | `active` | `active / inactive` |
| `created_at` | datetime | 是 | now | 创建时间 |

求值口径：`all` 且无条件行 = 恒真；`any` 且无条件行 = 恒假（trace 记 `empty_condition_set`）；停用条件集被规则引用时规则视为不匹配（trace 记 `condition_set_inactive`）。

### 3.6 `tax_condition_lines`（条件行）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `condition_set_id` | integer | 是 | — | 所属条件集（FK→`tax_condition_sets.id`，删除 restrict，随父级联删除由 `deletion_policy` 的 cascade 声明） |
| `seq` | integer | 是 | `10` | 求值顺序（仅用于 trace 展示） |
| `factor` | string | 是 | — | 因子，固定枚举见下表 |
| `operator` | string | 是 | — | 运算符：`in / not_in / eq / ne / gte / lte / between / is_null / is_not_null` |
| `value_text` | string(500) | 否 | null | 文本/枚举/ID 取值：`in/not_in/eq/ne` 使用，逗号分隔（如 `CN,JP` 或 `1001,1002`） |
| `value_num_min` | number | 否 | null | `between` 下限、`gte/lte` 对应边界 |
| `value_num_max` | number | 否 | null | `between` 上限 |
| `created_at` | datetime | 是 | now | 创建时间 |

因子枚举（P1 固定集合；实施时与上下文构建器同源注册）：

| 因子 | 取值类型 | 说明 |
|---|---|---|
| `party_country` | id（`region` 国家 id） | 第一方法人所在/登记国家 |
| `counterparty_country` | id（`region` 国家 id） | 对手方国家 |
| `ship_from_country` / `ship_from_region` | id | 发货地国家 / 区划节点 |
| `ship_to_country` / `ship_to_region` | id | 收货地国家 / 区划节点 |
| `jurisdiction_id` | id | 当前候选辖区（第 2 步之后可用；第 1 步规则不可用，求值按 null 处理） |
| `tax_type` | 枚举文本 | 候选税种（`vat/gst/sales_tax/...`） |
| `direction` | 枚举文本 | `sales / purchase` |
| `document_type` | 文本 | 来源单据类型（如 `customer_invoice`） |
| `business_process` | 文本 | 业务过程（如 `sales_invoice` / `purchase_invoice` / `expense`） |
| `item_tax_classification_id` | id | 物料税务分类 id |
| `party_tax_classification_id` | id | 对手方税务分类 id |
| `currency_id` | id | 单据币种 id |
| `amount` | 数值 | 行净额（不含税金额，Decimal） |
| `quantity` | 数值 | 行数量（Decimal） |
| `counterparty_is_registered` | 布尔 | 对手方在候选国家/税种下是否存在有效登记（按业务日期） |

条件行守卫：C4 运算符-值契约：`in/not_in/eq/ne` 必须 `value_text` 非空且数值型因子填数值字符串；`gte/lte` 必须对应边界（`gte` 用 `value_num_min`、`lte` 用 `value_num_max`）；`between` 必须 min≤max；`is_null/is_not_null` 不接受任何取值；C5 布尔因子仅允许 `eq/ne`，`value_text ∈ {true,false}`。

### 3.7 `tax_exemptions`（豁免/例外）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `code` | string(40) | 是 | — | 豁免编码（租户内唯一） |
| `name` | string(120) | 是 | — | 名称（如「某客户 2026 年度免税协议」） |
| `party_id` | integer | 否 | null | 适用客户/供应商（FK→`parties.id`） |
| `item_id` | integer | 否 | null | 适用物料（FK→`items.id`） |
| `party_tax_classification_id` | integer | 否 | null | 适用对手方税务分类（`applicable_to ∈ {customer, supplier}`） |
| `item_tax_classification_id` | integer | 否 | null | 适用物料税务分类（`applicable_to = item`） |
| `tax_jurisdiction_id` | integer | 否 | null | 适用辖区（null=不限） |
| `tax_code_id` | integer | 否 | null | 适用原税码（null=不限税码，按税制/其他维度） |
| `exemption_type` | string | 是 | — | `exempt / zero_rated / out_of_scope / reduced_rate` |
| `override_tax_code_id` | integer | 是 | — | 生效税码：命中后候选税码替换为该税码（见下方效果口径） |
| `certificate_no` | string(80) | 否 | null | 证明/证书编号（可后补） |
| `reason` | string(255) | 是 | — | 减免依据（必填，非空白） |
| `valid_from` | date | 是 | — | 生效起始日（含） |
| `valid_to` | date | 否 | null | 生效截止日（不含；空=长期） |
| `description` | string(255) | 否 | null | 备注 |
| `status` | string | 是 | `active` | `active / inactive` |
| `created_at` | datetime | 是 | now | 创建时间 |

效果口径：豁免命中后**直接替换候选税码**为 `override_tax_code_id`，后续登记/状态/税率步骤按替换后的税码继续；`exemption_type` 与覆盖税码的 `tax_treatment` 必须一致（`reduced_rate` 对应 `standard`，通过覆盖税码自身的税率表达减按）。trace 记录 `exemption_id`、`override_tax_code_id` 及压制候选列表。

约束、索引与守卫：
- 唯一 `(code)`；索引 `(status, valid_from, valid_to)`、`(party_id)`、`(item_id)`、`(tax_code_id)`。
- E1 `valid_to > valid_from`；E2 分类轴一致性（`party_tax_classification_id.applicable_to ∈ {customer, supplier}`、`item_tax_classification_id.applicable_to = item`）；E3 `override_tax_code_id` 的 `tax_treatment` 与 `exemption_type` 一致（`exempt→exempt`、`zero_rated→zero_rated`、`out_of_scope→out_of_scope`、`reduced_rate→standard`）；E4 至少一个限定维度非空（`party_id / item_id / party_tax_classification_id / item_tax_classification_id / tax_jurisdiction_id / tax_code_id`），禁止无条件全量豁免；E5 `reason` 非空白。
- 特异性排序（匹配多条时取第一条）：非空限定维度数量 `DESC` → `valid_from DESC` → `id DESC`；同分多条全部记入 trace 的 `matched_candidates`，仅第一条生效。

### 3.8 `tax_determination_traces`（确定轨迹）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `source_doc_type` | string(32) | 是 | — | 来源单据类型（白名单同事实表） |
| `source_doc_id` | integer | 是 | — | 来源单据 id |
| `source_line_id` | integer | 否 | null | 来源行 id（抬头级确定为 null） |
| `business_date` | date | 是 | — | 确定使用的业务日期 |
| `trace_version` | string(16) | 是 | `tax-trace.v1` | 轨迹结构版本 |
| `snapshot_hash` | string(64) | 否 | null | 对应行快照哈希（§5.4） |
| `trace_json` | json | 是 | — | 完整轨迹（§5.3 结构） |
| `created_at` | datetime | 是 | now | 落库时间 |

索引 `(source_doc_type, source_doc_id)`、`(snapshot_hash)`。写入策略：默认只把**摘要**写入行快照；控制参数 `tax.trace.persist`（`summary` 默认 / `full`）为 `full` 时落库完整轨迹，按来源单据行「追加版本」保留，查询取最新；模拟器不写表。

### 3.9 `tax_transaction_lines`（税务事实行）— 新增 P1

> 数据底座：由来源单据税行投影；不反向依赖业务表；租户作用域与平台表一致。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `source_key` | string(120) | 是 | — | 幂等来源键：`{source_doc_type}:{source_doc_id}:{source_line_id}:{event_type}:{seq}`，唯一 |
| `source_doc_type` | string(32) | 是 | — | `customer_invoice` / `vendor_invoice`（P1）；预留 `retail_sale` / `rebate_settlement` 等 |
| `source_doc_id` | integer | 是 | — | 来源单据 id |
| `source_line_id` | integer | 是 | — | 来源行 id |
| `event_type` | string | 是 | `issue` | `issue`（正常）/ `reversal`（全额冲销）/ `correction`（差额更正）/ `adjustment`（手工调整） |
| `reversal_of_id` | integer | 否 | null | 被冲销的原事实行 id（`reversal`/`correction` 必填） |
| `adjustment_reason` | string(255) | 否 | null | `event_type=adjustment` 时必填 |
| `org_id` | integer | 是 | — | 法人组织（`orgs.id`，须具备法人资格） |
| `party_id` | integer | 否 | null | 对手方（客户/供应商） |
| `first_party_registration_id` | integer | 否 | null | 第一方（销方）税务登记 id（`party_tax_registrations.id`） |
| `counterparty_registration_id` | integer | 否 | null | 对手方税务登记 id（如买方税号/反向征收登记） |
| `country_id` | integer | 是 | — | 供应地国家（`region` 国家级节点） |
| `tax_regime_id` | integer | 否 | null | 税制 |
| `tax_jurisdiction_id` | integer | 否 | null | 辖区 |
| `tax_code_id` | integer | 是 | — | 最终税码 |
| `tax_status_id` | integer | 否 | null | 最终税状态 |
| `tax_rate_id` | integer | 否 | null | 使用的税率行 id |
| `rate_percent` | number | 是 | 0 | 税率快照（13=13%，4 位小数） |
| `tax_base_amount` | number | 是 | 0 | 税基（4 位小数） |
| `tax_amount` | number | 是 | 0 | 税额（4 位小数，含符号） |
| `currency_id` | integer | 是 | — | 单据币种（`currency` 引用） |
| `tax_date` | date | 是 | — | 税点日（申报/归期依据） |
| `accounting_date` | date | 否 | null | 记账日 |
| `reporting_period_id` | integer | 否 | null | 归属期间（未锁期前可空，锁期/最终报表时归属） |
| `reporting_code` | string(40) | 否 | null | 报表代码（税码 `reporting_code` 或规则覆盖） |
| `snapshot_hash` | string(64) | 否 | null | 对应行快照哈希 |
| `recoverable_amount` | number | 否 | null | 可回收税额（P2） |
| `non_recoverable_amount` | number | 否 | null | 不可回收税额（P2） |
| `recovery_type_id` | integer | 否 | null | 回收类型（P2） |
| `created_at` | datetime | 是 | now | 创建时间 |

约束与索引：
- 唯一 `(source_key)`；索引 `(org_id, tax_date)`、`(reporting_period_id)`、`(tax_code_id, tax_date)`、`(source_doc_type, source_doc_id)`、`(reversal_of_id)`。
- 守卫/服务不变量：F1 来源单据与行存在且金额与来源税行一致（投影服务校验，差异报错不静默）；F2 符号口径：`reversal` 金额为原行取反、`correction` 为差额（可正负）、`issue/adjustment` 按业务方向（红字发票允许负数，`tax_base_amount` 与 `tax_amount` 同号）；F3 `adjustment` 必填 `adjustment_reason`；F4 `reporting_period_id` 指向 `final/locked` 期间时拒绝写入（`TAX_PERIOD_LOCKED` / `TAX_PERIOD_FINALIZED`）；F5 `reversal_of_id` 必须指向同来源类型的 `issue` 行，且同一原行至多一条 `reversal`；F6 锁期后迟到/红冲：税点日落在已 `final/locked` 期间的税务变更，`tax_date` 保留真实日期、`reporting_period_id` 指向**下一开放期间**并在 `correction_of` 语义上标记（`event_type=reversal/correction` + `reversal_of_id` 指向原行）。

### 3.10 `tax_reporting_periods`（税务期间）— 新增 P1

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | — | 主键 |
| `code` | string(40) | 是 | — | 期间编码（如 `2026-12`、`2026-Q4`，法人内唯一） |
| `name` | string(120) | 是 | — | 期间名称 |
| `org_id` | integer | 是 | — | 所属法人组织（`orgs.id`，须为法人组织） |
| `period_type` | string | 是 | `month` | `month / quarter / year / custom` |
| `start_date` | date | 是 | — | 起始日（含） |
| `end_date` | date | 是 | — | 截止日（含） |
| `status` | string | 是 | `draft` | `draft / preliminary / final / locked` |
| `finalized_at` | datetime | 否 | null | 最终报表确认时间 |
| `finalized_by` | integer | 否 | null | 确认人（用户 id） |
| `locked_at` | datetime | 否 | null | 锁期时间 |
| `locked_by` | integer | 否 | null | 锁期操作人（用户 id） |
| `description` | string(255) | 否 | null | 说明 |
| `created_at` | datetime | 是 | now | 创建时间 |

状态与动作（`states/transitions/rules` 遵循平台动作级迁移单一真源）：

| 动作 | 迁移 | 校验/说明 |
|---|---|---|
| `mark_preliminary` | `draft → preliminary` | 进入预报表阶段，可多次生成预报表 |
| `finalize` | `preliminary → final` | 需存在一次 `completed` 的 `final` 报表运行（P2 前可由配置降级为仅状态校验）；之后事实行拒绝新写入 |
| `lock` | `final → locked` | 锁期；拒绝任何事实写入与期间字段修改 |
| `unlock` | `locked → final` | 需 `tax_period:unlock` 权限 + 审计；仅恢复可读/可解锁，不自动重开写入 |
| `reopen` | `final → preliminary` | 需权限 + 审计 + 工单原因（记录审计）；回到预报表阶段允许重出报表（已归属事实行的 `reporting_period_id` 不变，重算差异走下期更正或重新归属需显式操作） |

约束与守卫：唯一 `(org_id, code)`；索引 `(org_id, start_date)`；PD1 `end_date >= start_date`；PD2 同法人内期间区间不得重叠（闭区间比较）；PD3 `finalized_at/by` 仅 `final/locked` 非空、`locked_at/by` 仅 `locked` 非空；PD4 `locked` 期间禁止编辑日期/法人/编码。

### 3.11 P2 对象骨架（字段要点，评审后展开）

- `withholding_tax_types`：`code`（唯一）、`name`、`country_id`（必需）、`calculation_point ∈ {invoice, payment, both}`、`base_type ∈ {net_amount, gross_amount, payment_amount}`、`effective_from/to`、`status`、`created_at`。
- `withholding_tax_codes`：`type_id`（FK 必需）、`code`（`type_id + code` 唯一）、`name`、`rate_percent`（0≤r<100）、`effective_from/to`（半开区间，同 type 不重叠，复用 `ranges_overlap`）、`recipient_type ∈ {individual, company, government, other}`（可空）、`official_code`（官方申报键，可空）、`description`、`status`。
- `withholding_tax_certificates`：`party_id`、`withholding_tax_code_id`、`certificate_no`、`reduced_rate_percent`（可空）、`valid_from/to`、`reason`、`status`。命中有效证书时税率按 `reduced_rate_percent`（为空则用代码税率）并记 trace。
- `tax_recovery_types`：`code`（唯一）、`name`、`recovery_type ∈ {primary, secondary}`、`default_rate_percent`（0–100）、`effective_from/to`、`status`。
- `tax_recovery_rates`：`recovery_type_id`、`tax_code_id`（可空）、`tax_jurisdiction_id`（可空）、`rate_percent`（0–100）、`priority`（默认 100，越小越先）、`effective_from/to`、`status`。优先级：命中规则 → 税率关联（税码/辖区）→ `default_rate_percent` 默认。
- `tax_engine_routes`：`code`（唯一）、`org_id`（可空）、`country_id`（可空）、`tax_type`（可空）、`engine_type ∈ {internal, external}`、`provider_code`（`external` 必填，`internal` 必须为空）、`priority`（默认 100）、`description`、`status`。路由选择：按作用域匹配度（命中维度数多者优先：`org + country + tax_type` > … > 全空兜底）→ `priority ASC` → `id ASC`；无匹配默认 internal。
- `tax_report_runs`：`period_id`（必需 FK）、`run_type ∈ {preliminary, final, export}`、`report_code`（可空）、`filters_json`、`status ∈ {queued, running, completed, failed}`、`row_count`、`summary_json`、`output_ref`、`started_at`、`completed_at`、`created_at`、`created_by`。

## 4. 对象关系与不变量

### 4.1 关系总表

| # | 关系 | 源字段 → 目标 | 基数 | 删除策略 | 说明 |
|---|---|---|---|---|---|
| 1 | 税码→税制 | `tax_codes.regime_id` → `tax_regimes.id` | N:1 | restrict | 可空；空=未接入税制（走旧路径） |
| 2 | 税码→默认辖区 | `tax_codes.jurisdiction_id` → `tax_jurisdictions.id` | N:1 | restrict | 可空；为空按供应地解析 |
| 3 | 税码→默认税状态 | `tax_codes.tax_status_id` → `tax_statuses.id` | N:1 | restrict | 可空；与 `tax_treatment` 一致（T2） |
| 4 | 分类→默认税码 | `tax_classifications.default_tax_code_id` → `tax_codes.id` | N:1 | restrict | 新增；默认税码推导（T3） |
| 5 | 税码→税率 | `tax_rates.tax_code_id` → `tax_codes.id` | 1:N | restrict | 现有；不变 |
| 6 | 伙伴/物料→税务分类 | `items/vendor_accounts/customer_accounts/customer_sales_org.tax_classification_id` → `tax_classifications.id` | N:1 | restrict | 现有挂点；不变 |
| 7 | 登记号→伙伴 | `party_tax_registrations.party_id` → `parties.id` | N:1 | restrict | 现有；不变 |
| 8 | 税制→法人 | `tax_regimes.owner_org_id` → `orgs.id` | N:1 | restrict | `owner_scope=legal_entity` 必填，且须为法人组织（R1） |
| 9 | 税辖区→税制/区划 | `tax_jurisdictions.regime_id` → `tax_regimes.id`；`country_id/region_id` → `region.id` | N:1 | restrict | 可空；区划层级与归属（J1/J3） |
| 10 | 税状态→税制 | `tax_statuses.regime_id` → `tax_regimes.id` | N:1 | restrict | 可空（全局词表） |
| 11 | 税规则→税制/税码/条件集 | `tax_rules.regime_id` → `tax_regimes.id`；`tax_code_id` → `tax_codes.id`；`condition_set_id` → `tax_condition_sets.id` | N:1 | restrict | 三个维均可空（空=不限） |
| 12 | 税规则→结果对象 | `tax_rules.result_ref_id` → 多态（按 `result_type`：`tax_jurisdictions / tax_codes / tax_statuses / tax_rates / tax_recovery_types`） | N:1 | 应用层校验 | 多态无 DB FK；由 R4/R5 与运行时校验；`place_basis/registration_role/skip` 用 `result_value` |
| 13 | 条件集→条件行 | `tax_condition_lines.condition_set_id` → `tax_condition_sets.id` | 1:N | cascade（子行）/ restrict（被规则引用） | 条件集被规则引用时禁止删除，只能停用 |
| 14 | 豁免→维度对象 | `tax_exemptions.party_id → parties.id`；`item_id → items.id`；`party_tax_classification_id / item_tax_classification_id → tax_classifications.id`；`tax_jurisdiction_id → tax_jurisdictions.id`；`tax_code_id / override_tax_code_id → tax_codes.id` | N:1 | restrict | `override_tax_code_id` 必填；至少一个限定维度非空（E4） |
| 15 | 轨迹→来源单据 | `tax_determination_traces.(source_doc_type, source_doc_id[, source_line_id])` 多态 | N:1 | 不建 FK | 单据删除/作废不级联；轨迹为审计证据，只追加 |
| 16 | 事实行→组织/伙伴 | `tax_transaction_lines.org_id → orgs.id`；`party_id → parties.id` | N:1 | restrict | `org_id` 为税务归属法人 |
| 17 | 事实行→税务配置 | `tax_regime_id / tax_jurisdiction_id / tax_code_id / tax_status_id / tax_rate_id` | N:1 | restrict | 事实行保存 id + 关键快照（`rate_percent`、`reporting_code`） |
| 18 | 事实行→登记号 | `first_party_registration_id / counterparty_registration_id → party_tax_registrations.id` | N:1 | restrict | 可空；登记号号码经 id 反查（不可变） |
| 19 | 事实行→期间 | `tax_transaction_lines.reporting_period_id` → `tax_reporting_periods.id` | N:1 | restrict | 允许为空（未关账前待归属）；锁期后写入必须指向开放期间（F4/F6） |
| 20 | 事实行自引用 | `tax_transaction_lines.reversal_of_id` → `tax_transaction_lines.id` | 1:1 | restrict | 每条原行至多一条 reversal；仅 `event_type=reversal` 填写（F5） |
| 21 | 期间→法人 | `tax_reporting_periods.org_id` → `orgs.id` | N:1 | restrict | 期间唯一绑定一个法人组织 |
| 22 | 报表运行→期间 | `tax_report_runs.period_id` → `tax_reporting_periods.id` | N:1 | restrict | P2 |
| 23 | 预扣代码→预扣类型 | `withholding_tax_codes.type_id` → `withholding_tax_types.id` | N:1 | restrict | P2 |
| 24 | 预扣证书→伙伴/代码 | `withholding_tax_certificates.party_id → parties.id`；`withholding_tax_code_id → withholding_tax_codes.id` | N:1 | restrict | P2 |
| 25 | 回收率→回收类型/税码/辖区 | `tax_recovery_rates.recovery_type_id / tax_code_id / tax_jurisdiction_id` | N:1 | restrict | P2 |
| 26 | 引擎路由→组织/国家 | `tax_engine_routes.org_id → orgs.id`；`country_id → region.id` | N:1 | restrict | P2；两列均可空（空=通配） |

### 4.2 主数据主干关系（文字 ER）

```
tax_regimes (税制)
 ├─< tax_jurisdictions (辖区) ──< region (区划)
 ├─< tax_statuses (税状态)
 ├─< tax_rules (税规则) ──> tax_condition_sets ──< tax_condition_lines
 │                         └─> 结果对象（多态：jurisdiction / tax_code / tax_status / rate_row / recovery_type）
 ├─< tax_codes (税码，regime_id 可空)
 │     ├─< tax_rates (税率，半开区间)
 │     └─< tax_exemptions (豁免，override_tax_code_id 必填)
 ├─< tax_classifications (税务分类) ──> default_tax_code_id → tax_codes
 └─< tax_transaction_lines (税务事实行，只追加)

来源单据（customer_invoice / vendor_invoice 行）
 └── 确定引擎（tax_determination_service）
       ├─> 写回单据行 tax_code_id / tax_rate_percent / tax_amount
       ├─> pricing-snapshot.v1.tax（行快照内嵌）
       ├─> tax_determination_traces（摘要/完整轨迹）
       └─> tax_transaction_lines（按税行投影，幂等 source_key）
             ├──> tax_reporting_periods（期间归属）
             └──> tax_report_runs（P2 预报表/最终报表数据源）
```

### 4.3 引用完整性、删除与快照规则

1. **主数据禁止物理删除**：被引用对象统一 `deletion_policy: restrict`；退出使用只允许 `status=inactive`（保留历史可解析性）。事实行、轨迹只追加，不允许 UPDATE/DELETE（红冲/更正以新行表达，见 §5.7）。
2. **多态引用**：`tax_rules.result_ref_id` 与 `tax_determination_traces` 的来源单据引用不建 DB 外键；由守卫（R4/R5）与运行时校验（§5.5「结果失效」）保证。查询按 `result_type` 分发到对应表。
3. **快照原则**：事实行保存 `tax_code_id / tax_status_id / tax_rate_id / rate_percent / tax_base_amount / tax_amount / reporting_code / currency_id / snapshot_hash`，后续主数据被停用或改率不影响历史行的可读与重放；`rate_percent` 保留 4 位小数（与 `tax_rates.rate_percent` 口径一致）。
4. **组织口径**：`org_id` 一律引用 `orgs` 中的法人组织（`org_legal_entity` 视图），与现有单据 `org_id`、`tax_regimes.owner_org_id`、`tax_reporting_periods.org_id` 同一口径；`sales_org_id`（销售组织）不用于税务归属。
5. **租户口径**：所有新增表接入平台租户表注册（`gen_tenant_tables` 生成，不手写）；服务层 raw SQL 必须带租户谓词或走 `apply_tenant_scope`。
6. **删除豁免/规则/条件集**：被事实行或轨迹快照引用的历史配置禁止删除（事实行外键 restrict）；条件集被规则引用时 restrict；仅允许停用并保留审计。

### 4.4 守卫与不变量总表

> 落点统一在 `meta/services/tax_guard_service.py`（现有 `TaxGuardService` 扩展新 `validate_*_write` 方法），经 `tax_guard_interceptor` 绑定；查询失败 fail-closed 抛 `TaxGuardError`。错误响应走平台 `error_response`（含 `error_code` / `fix_hint`）。

| 编号 | 规则 | 作用对象 | 判定/触发 | rule 标识 |
|---|---|---|---|---|
| C1 | 免税/不征税须依据 | `tax_codes`（现有） | `tax_treatment ∈ {exempt, out_of_scope}` ⇒ `exemption_reason` 非空 | `exemption_reason_required` |
| C2 | 外部税系统标识 | `tax_codes`（现有） | `rate_source=external` ⇒ `external_tax_system` 非空 | `external_system_required` |
| G1 | 税率区间自洽 | `tax_rates`（现有） | `effective_to` 非空 ⇒ 晚于 `effective_from` | `window_inverted` |
| G2 | 税率区间不重叠 | `tax_rates`（现有） | 同税码任意两段半开区间不交叠（`ranges_overlap`） | `window_overlap` |
| G3 | 税率范围 | `tax_rates`（现有） | `0 ≤ rate_percent < 100` | `rate_out_of_range` |
| G4 | 税码存在 | `tax_rates`（现有） | `tax_code_id` 存在 | `tax_code_missing` |
| G5 | 主登记号唯一 | `party_tax_registrations`（现有） | 同 `(party_id,country_id,tax_type)` 至多一个 `is_primary=1` | `primary_duplicated` |
| G6 | 登记有效期自洽 | `party_tax_registrations`（现有） | `valid_to` 非空 ⇒ 晚于 `valid_from` | `validity_inverted` |
| T2 | 税码扩展字段一致性 | `tax_codes` | `tax_status_id` 非空 ⇒ `tax_statuses.tax_treatment = tax_codes.tax_treatment`；`regime_id` 非空 ⇒ `country_id` 一致（税码国家为空则跳过）；`jurisdiction_id` 非空 ⇒ 辖区国家与税码国家一致（税码国家为空则跳过） | `tax_code_extension_mismatch` |
| T3 | 分类默认税码合法 | `tax_classifications` | 见 §2.3：active、方向一致、国家一致 | `classification_default_tax_code_invalid` |
| R1 | 税制归属自洽 | `tax_regimes` | `owner_scope=legal_entity ⇔ owner_org_id 非空`，且组织为法人 | `regime_owner_invalid` |
| R2 | 税制有效期自洽 | `tax_regimes` | `effective_to` 非空 ⇒ 晚于 `effective_from` | `regime_window_inverted` |
| R3 | 税种枚举合法 | `tax_regimes` | `tax_type` 为合法枚举且 ≠ `none` | `regime_tax_type_invalid` |
| R4 | 阶段-结果契约 | `tax_rules` | 按 §3.4 映射表；`result_ref_id` / `result_value` 互斥且必填；`basis/calculation` 阶段在 P1/P2 拒收 | `rule_stage_result_mismatch` |
| R5 | 结果引用有效 | `tax_rules` | 目标存在且 `status=active`；`rate_row` 目标税率行所属税码在规则 `tax_code_id` 非空时须一致 | `rule_result_ref_invalid` |
| R6 | 规则有效期自洽 | `tax_rules` | `effective_to` 非空 ⇒ 晚于 `effective_from` | `rule_window_inverted` |
| R7 | 条件集可引用 | `tax_rules` | `condition_set_id` 非空 ⇒ 存在且 `status=active` | `rule_condition_set_invalid` |
| S1 | 状态行为映射一致 | `tax_statuses` | `standard→taxable`；`zero_rated→zero_line`；`exempt→zero_line`；`out_of_scope→no_line` | `status_behavior_mismatch` |
| S2 | 默认税率必需一致 | `tax_statuses` | `tax_treatment=standard ⇔ default_rate_required=true` | `status_rate_required_mismatch` |
| S3 | 状态编码唯一 | `tax_statuses` | 同 `(code, regime_id)` 不重复（含 `regime_id IS NULL`） | `status_code_duplicated` |
| J1 | 辖区区划层级与归属 | `tax_jurisdictions` | `region_id` 非空 ⇒ 节点 `level ≠ country` 且其国家祖先 = `country_id` | `jurisdiction_region_invalid` |
| J2 | 辖区有效期自洽 | `tax_jurisdictions` | `effective_to` 非空 ⇒ 晚于 `effective_from`（两值任一非空时两端均需自洽） | `jurisdiction_window_inverted` |
| J3 | 辖区税制国家一致 | `tax_jurisdictions` | `regime_id` 非空 ⇒ 税制 `country_id = 本对象 country_id` | `jurisdiction_regime_country_mismatch` |
| C4 | 条件运算符-值契约 | `tax_condition_lines` | 见 §3.6；ID 类型因子按整数字符串校验 | `condition_operator_value_invalid` |
| C5 | 布尔因子运算符限制 | `tax_condition_lines` | 布尔因子仅 `eq/ne` 且取值 `true/false` | `condition_boolean_invalid` |
| E1 | 豁免有效期自洽 | `tax_exemptions` | `valid_to` 非空 ⇒ 晚于 `valid_from` | `exemption_window_inverted` |
| E2 | 豁免分类轴一致 | `tax_exemptions` | 对手方分类 `applicable_to ∈ {customer,supplier}`；物料分类 `= item` | `exemption_classification_axis_invalid` |
| E3 | 豁免覆盖税码处理方式一致 | `tax_exemptions` | `exempt→exempt`、`zero_rated→zero_rated`、`out_of_scope→out_of_scope`、`reduced_rate→standard` | `exemption_override_treatment_mismatch` |
| E4 | 豁免限定维度非空 | `tax_exemptions` | 六个限定字段至少一个非空 | `exemption_scope_required` |
| E5 | 减免依据必填 | `tax_exemptions` | `reason` 非空白 | `exemption_reason_required` |
| PD1–PD4 | 期间约束 | `tax_reporting_periods` | 见 §3.10 | `period_*` |
| F1–F6 | 事实行不变量 | `tax_transaction_lines` | 见 §3.9 | `tax_fact_*`（运行时） |
| W1–W4 | 预扣/回收/路由守卫（P2） | P2 对象 | `rate_percent` 范围、同代码区间不重叠、路由 `engine_type=external ⇔ provider_code 非空`、`org_id` 空或法人存在 | `wht_*` / `route_*` |

---

## 5. 流程与判定逻辑

### 5.1 税确定主流程（Proposal → Snapshot → Projection）

触发时机：单据行保存/过账/重算前（`customer_invoice`、`vendor_invoice` 及后续销售订单、采购订单、费用等接入单据）。**确定是纯函数式步骤**：输入上下文 + 只读配置，输出确定的税行集合、可重放快照与 trace；写库由调用方在同一事务内完成（单据行 + 快照 + 事实行投影 + 条件写 trace）。

**输入上下文（TaxContext）**：来源单据类型/id/行、`org_id`（法人）、`direction ∈ {sales, purchase}`、`business_date`（必填，口径见下）、`party_id`（对手方）、第一方税号主体（通常为 `org_id` 对应法人）、`ship_from_country/region`、`ship_to_country/region`、`country_id`（交易国税，销售侧默认取需方/收货地、采购侧默认取供方国家，按单据类型固定口径）、`currency_id`、`item_id`、`item_tax_classification_id`、`party_tax_classification_id`、单据行净额与数量、`document_type`、`business_process`、行手工税码（如有）。

**业务日期口径（`business_date`）优先级**（从高到低，取第一个非空）：① 行级税点日（如 vendor_invoice 行 `tax_date`，如字段存在）→ ② 单据税点日（如 `tax_date` / `ship_date`）→ ③ 单据 `accounting_date` → ④ 单据 `invoice_date`/`document_date`。全部为空则抛 `TaxBusinessDateMissingError`（`TAX_BUSINESS_DATE_MISSING`），**不再调用 `resolve_tax_rate` 的 `on_date=None` 今天回落**（新确定路径强制显式日期；旧调用路径行为不变）。

步骤（每一步输出记入 trace，淘汰原因使用固定枚举）：

| 步 | 名称 | 输入 | 处理 | 输出 / 失败语义 |
|---|---|---|---|---|
| 0 | 前置校验 | TaxContext | `business_date`/`org_id`/`direction`/`currency_id` 必填；手工税码须存在且 `status=active`、方向匹配；否则抛 `TaxContextError` | 错误码 `TAX_CONTEXT_INCOMPLETE` / `TAX_CODE_INVALID` |
| 1 | 税制与候选税种 | 国家、`direction`、税种线索、`org_id`、`business_date` | 候选税种来源：显式传入的 `tax_type` 优先；否则由行/分类默认税码的 `tax_type` 推导。读 `tax_regimes`：匹配 `country_id` + `tax_type` + 归属（`owner_scope=legal_entity AND owner_org_id=org_id` 优先于 `global`）+ `status=active` + 有效期内；同级按 `effective_from DESC, id DESC` 取 1 | 命中 `regime_id`；未命中：若行已有手工税码则跳过税制步骤（旧路径兼容），否则 trace 记 `no_regime` 并按「无税制模式」继续（§5.5.4） |
| 2 | 供应地与辖区 | 步骤 1 结果、`place_basis`（可由 `place_of_supply` 阶段规则决定，默认销售=`ship_to`/采购=`ship_from`） | 按 basis 取国家 + 可选 region；匹配 `tax_jurisdictions`：`(country_id, region_id)` 精确 → `(country_id, region_id IS NULL)` 回落；`status=active` + 有效期内；同级 `effective_from DESC, id DESC` | `jurisdiction_id`（可空）；来源记 trace `place_basis_source=rule|default` |
| 3 | 候选税码解析 | 行手工税码 / 分类默认税码 / 豁免 `override_tax_code_id` | 推导优先级（§5.2）：L1 行显式税码 → L2 物料分类 → L3 对手方分类 → L4 税制-税种无默认则交由步骤 4 规则产出；再读 `tax_exemptions` 匹配（§5.6）：命中即替换候选税码并记录被压制候选 | 候选税码集合；若仍无候选且无规则产出 ⇒ 步骤 4 后无税码 → 抛 `TAX_CODE_NOT_DETERMINED`（可降级为「无税行 + trace」，由调用方按单据类型策略选择，默认报错） |
| 4 | 阶段规则求值 | 候选税码 + 上下文 + 阶段 | 依次 `applicability → registration → status → rate`（`place_of_supply` 在步骤 2 前求值），算法见 §5.5。`applicability=skip` ⇒ 候选移出；`tax_status=no_line` ⇒ 移出并记 `not_applicable`；`tax_code` 替换补入候选 | 确定税码、税状态、可选直取税率行；冲突/失效记 trace |
| 5 | 税务登记号 | `party_id`、国家、`tax_type`、`business_date`、`registration_role` | 按 §5.6 选择第一方/对手方登记号；`registration_role=first_party` 取法人主体、否则取对手方 | `first_party_registration_id` / `counterparty_registration_id`；缺失不阻断（见 §5.6） |
| 6 | 税状态与行行为 | 步骤 4/税码默认状态 | 税状态优先 `tax_status` 阶段规则 → `tax_codes.tax_status_id` → `tax_codes.tax_treatment` 派生（`standard→taxable` 等，与 §3.3 映射一致）；`no_line` 直接结束该候选（不产税行） | `line_behavior`、`tax_treatment` |
| 7 | 税率解析 | `tax_code_id`、`business_date` | 若步骤 4 有 `rate_row` 直取 → 校验其有效并取值；否则调 `resolve_required_tax_rate(ds, tax_code_id, business_date)`（唯一入口）；`zero_line` 且无税率行时取 `rate_percent=0`（`rate_source=external` 除外，需外部引擎）；缺率抛 `TaxRateMissingError` | `tax_rate_id`、`rate_percent`；记 `rate_missing` 错误 |
| 8 | 税基 | 行金额、税码/税状态、单据税口径（含税/不含税）、可用数量/金额 | 统一走金额层 `amount_kernel`：不含税口径 `base=net_amount`；含税口径经 `_inclusive_amounts` 倒算 `base=net_exclusive`；折扣/附加行按行符号取 `net_amount`（P1 仅支持不含税与含税倒算两种口径，口径表见 §5.4.1） | `tax_base_amount`（4 位小数）；`zero_line/no_line` 记 0 |
| 9 | 计算与舍入 | 税行集合、`tax_rounding_level` | 计算 `tax_amount = round_by_mode(tax_base_amount * rate_percent / 100, rounding)`，聚合按 `line / tax_group / document`（§5.4）；守恒校验：∑税行税额 = 单据税额，`gross = net + tax`（4 位小数容差 0） | `tax_lines[]`、`tax_total`、`snapshot_hash` |
| 10 | 写回与投影 | 税行结果 | 写单据行 `tax_code_id/tax_rate_percent/tax_amount/net_amount/gross_amount`；写 `pricing-snapshot.v1.tax`；投影 `tax_transaction_lines`（按 `source_key` 幂等）；按 `tax.trace.persist` 写轨迹 | 同事务提交；任一失败整体回滚 |
| 11 | 进项回收（P2） | 采购侧税行、税码/辖区/日期 | 按 §3.11 口径确定回收类型与比例，拆 `recoverable_amount` / `non_recoverable_amount` | P1 不执行，字段留空 |

> 兼容口径：P0 未上线规则引擎前，新确定入口只走步骤 0/3（L1–L3 默认链）/5/6/7/8/9/10；未配置税制/规则时与现状 `pricing_determination_service._resolve_tax_for_line` + `tax_rate_resolver` 行为一致（同税码、同税率、同金额）。

### 5.2 默认税码推导优先级

候选税码来源（从高到低，命中即用，但**豁免仍可覆盖**）：

| 层级 | 来源 | 读取方式 | trace 标记 |
|---|---|---|---|
| L1 | 行显式 `tax_code_id` | 单据行字段（手工录入或上游带入） | `source=line_explicit`、`manual_override=true` |
| L2 | 物料税务分类默认税码 | `item.item_tax_classification_id → tax_classifications.default_tax_code_id` | `source=item_classification` |
| L3 | 对手方税务分类默认税码 | 销售：`customer_accounts.tax_classification_id`（优先）或 `customer_sales_org.tax_classification_id`；采购：`vendor_accounts.tax_classification_id` → `default_tax_code_id` | `source=party_classification` |
| L4 | 税制规则产出（P1） | 步骤 4 `applicability` 阶段 `result_type=tax_code` 规则 | `source=rule_<rule_code>` |
| L5 | 税制默认（P1，可选配置） | `tax_rules` 中 `regime_id` + `stage=applicability` + 无条件 + `result_type=tax_code`（即 L4 的无条件特例） | `source=rule_default` |

规则：
- L1 手工税码存在时，仍执行步骤 4 的 `registration/status/rate` 规则与豁免匹配吗？——**豁免不覆盖手工税码**（手工即最终意图）；**status/rate 规则仅在税码匹配时**可覆盖税率直取；trace 记 `manual_override=true` 且如果引擎建议的候选与手工不同，写入 `suggested_tax_code_id` 供审计，不改变结果。
- L2/L3 默认税码必须通过 T3 校验；分类默认税码已停用/不可用时视为未命中并记 `classification_default_invalid`，继续下落。
- L2 与 L3 同时存在时取 L2（物料比对手方更具体）；若业务希望仅按对手方，则以规则（L4）显式覆盖。
- 全部未命中且无规则产出 ⇒ 抛 `TAX_CODE_NOT_DETERMINED`（`[P1]` 可配置单据类型开关允许空税码过账，默认不允许）。

### 5.3 Trace 结构（`tax-trace.v1`）

每次确定输出一个 JSON 对象；`tax_determination_traces.trace_json` 存完整结构或摘要（`tax.trace.persist=summary` 时 `steps` 保留结论行，其余同结构）。

```json
{
  "trace_version": "tax-trace.v1",
  "context": {
    "source_doc_type": "customer_invoice",
    "source_doc_id": 1024,
    "source_line_id": 88,
    "org_id": 1,
    "direction": "sales",
    "business_date": "2026-12-29",
    "country_id": 156,
    "currency_id": 1,
    "party_id": 501,
    "item_id": 9001,
    "item_tax_classification_id": 3,
    "party_tax_classification_id": 7,
    "document_type": "customer_invoice",
    "business_process": "sales_invoice",
    "net_amount": "1000.0000",
    "quantity": "10.0000",
    "manual_tax_code_id": null
  },
  "result": {
    "tax_code_id": 12,
    "tax_status_id": 2,
    "line_behavior": "taxable",
    "tax_rate_id": 44,
    "rate_percent": "13.0000",
    "tax_base_amount": "1000.0000",
    "tax_amount": "130.0000",
    "tax_rounding_level": "line",
    "snapshot_hash": "sha256:...",
    "line_behavior_reason": "standard"
  },
  "steps": [
    {"step": "regime", "status": "matched", "regime_id": 1, "candidates": [1, 4], "chosen": 1, "reason": "legal_entity_override"},
    {"step": "place_of_supply", "status": "matched", "basis": "ship_to", "source": "default", "jurisdiction_id": 10},
    {"step": "candidate_tax_code", "status": "matched", "source": "item_classification", "candidates": [12, 15], "chosen": 12},
    {"step": "exemption", "status": "none", "matched_candidates": []},
    {"step": "rules", "status": "applied", "applied_rules": [{"rule_id": 3, "stage": "status", "result": "STANDARD"}], "skipped_rules": [{"rule_id": 4, "reason": "condition_not_matched"}]},
    {"step": "registration", "status": "matched", "first_party_registration_id": 2, "counterparty_registration_id": 9, "role": "both"},
    {"step": "status", "status": "resolved", "tax_status_id": 2, "line_behavior": "taxable", "source": "rule"},
    {"step": "rate", "status": "resolved", "tax_rate_id": 44, "rate_percent": "13.0000", "source": "resolver"},
    {"step": "basis", "status": "resolved", "basis": "net_amount", "tax_base_amount": "1000.0000"},
    {"step": "calculation", "status": "resolved", "tax_amount": "130.0000", "rounding": "half_up", "rounding_level": "line"}
  ],
  "warnings": [],
  "manual_override": false
}
```

固定枚举（trace 内 `status`）：`matched / none / skipped / applied / resolved / not_applicable / result_invalid / empty_condition_set / condition_set_inactive / no_regime / rate_missing`。完整轨迹落库时 `steps[].skipped_rules[].reason` 统一取值：`inactive / out_of_window / condition_not_matched / condition_set_inactive / empty_condition_set / result_invalid / lower_priority_shadowed`。

### 5.4 计算逻辑与快照

#### 5.4.1 税基口径

统一经 `meta/core/amount_kernel.py` 与金额层规格（`spec-pricing-amount-layer-2026-12-28.md`）；税务模块只决定「基数取哪一列」，不自行做舍入。

| 行口径 | 判定来源 | 税基公式 | 说明 |
|---|---|---|---|
| 不含税（默认） | 单据/行 `price_includes_tax=false` | `tax_base_amount = net_amount`（已扣行折扣后的不含税净额） | 现有 `compute_line` 输出 `net_amount` |
| 含税倒算 | `price_includes_tax=true` | 由金额层 `_inclusive_amounts` 得 `net_amount = gross / (1 + rate/100)`，`tax_base_amount = net_amount`，`tax_amount = gross - net_amount`（按税码 `rounding` 舍入后回填） | 倒算结果必须满足 `net + tax = gross`（4 位小数） |
| 折扣/附加行 | 行类型（如折扣行、附加费行） | `tax_base_amount = signed net_amount`（折扣为负、附加为正，沿用金额层行符号） | 不单独发明「税基列」，不进入 `no_line` 税种 |
| 零税行（`zero_line`） | 税状态 `line_behavior=zero_line` | `rate_percent=0`，`tax_base_amount=net_amount`，`tax_amount=0` | 生成税行并投影事实表，供申报 |
| 不征税（`no_line`） | 税状态 `line_behavior=no_line` | 不生成税行，不写事实表；单据行 `tax_amount=0` | trace 记 `not_applicable` |

多税并行（如增值税 + 消费税）在 P1 仅支持「单行单税种」：同一税行至多一个税种；若未来一张单据行需多税种，由单据行拆行或 P3 多税行扩展，不在 P1 留隐式逻辑（`tax_transaction_lines` 已按行 + 税种建模，可承接多税种但不启用）。

#### 5.4.2 税额与舍入

- 舍入函数由金额层提供（`round_by_mode`），舍入方式取 `tax_code.rounding`（`none / round / ceil / floor / half_up / half_even / toward_zero / away_from_zero`），精度按币种小数位（`currency_id` 对应币种 `decimal_places`，单行金额默认 4 位小数存储与比较）。
- `tax_rounding_level`（来自金额层规格）：
  - `line`（默认）：逐税行计算并舍入：`tax_amount_i = round(base_i × rate_i / 100)`；单据税额 = ∑ `tax_amount_i`。
  - `tax_group`：按（税码/税种 + 税率）分组汇总基数后一次舍入，再按行分摊尾差（分摊规则由金额层 `allocate` 提供：最大余数法/末行吸收，按金额层冻结口径）。
  - `document`：按单据全部应税行汇总基数 × 加权税率后舍入，尾差按金额层分摊到行。
- 含税倒算在 `tax_group/document` 下先按未舍入税率汇总 `gross` 反算 `net_total`，再按金额层分摊回行。
- 守恒不变量（D-03 冻结口径）：`sum(line.tax_amount) = document.tax_total`（4 位小数、容差 0）；`sum(line.net_amount) + document.tax_total = sum(line.gross_amount)`（同一舍入层级内）。
- 双轨试算（`compute_line_dual_run`）：迁移期允许新旧算法同时计算并记录差异（trace/trace 摘要中 `dual_run` 字段），差额进入告警，不改变主结果。

#### 5.4.3 `pricing-snapshot.v1.tax` 结构

快照落在既有 `price_snapshot` / `config_snapshot` / trace JSON 中（不新增业务列，遵循金额层规格）。扩展段：

```json
{
  "tax": {
    "version": "tax-snapshot.v1",
    "trace_version": "tax-trace.v1",
    "business_date": "2026-12-29",
    "rounding_level": "line",
    "regime_id": 1,
    "jurisdiction_id": 10,
    "first_party_registration_id": 2,
    "counterparty_registration_id": 9,
    "lines": [
      {
        "source_line_id": 88,
        "tax_code_id": 12,
        "tax_status_id": 2,
        "line_behavior": "taxable",
        "tax_rate_id": 44,
        "rate_percent": "13.0000",
        "tax_base_amount": "1000.0000",
        "tax_amount": "130.0000",
        "rounding": "half_up",
        "exemption_id": null,
        "manual_override": false,
        "reporting_code": "VAT_OUT_STD"
      }
    ],
    "totals": {"tax_base_amount": "1000.0000", "tax_amount": "130.0000"}
  }
}
```

回放口径：给定快照 + 金额层 `replay_pricing_snapshot`，重算结果必须与快照锁定值一致（不重新查主数据/税率）；`snapshot_hash = sha256(canonical_json(tax 段))`，写事实行与轨迹时引用同一 hash。若需以「当前配置」模拟历史单据，走模拟器并注明 `as_of=system`（§6.1）。

### 5.5 规则求值算法（顺序阶段 + 优先级短路）

#### 5.5.1 规则选择

对每个阶段 `stage`（按 §5.1 步骤顺序，`place_of_supply` 最先）：

1. 取候选规则集：`status=active` ∧ `effective_from ≤ business_date` ∧ (`effective_to IS NULL` ∨ `business_date < effective_to`) ∧ 作用域匹配（`regime_id IS NULL` 或 `= 当前 regime_id`；`tax_code_id IS NULL` 或 `= 当前候选税码`）。
2. 排序：`priority ASC, effective_from DESC, id ASC`。
3. 逐条求值（短路求值：命中第一条即停，后续记 `lower_priority_shadowed`）：
   - 若 `condition_set_id` 非空：取条件集；不存在/停用 → 不匹配并记 `condition_set_inactive`；条件集求值见 5.5.2，不匹配记 `condition_not_matched`；空集且 `any` 记 `empty_condition_set`。
   - 结果应用见 5.5.3；若结果引用的对象在运行时失效（目标 `status != active`、或 `rate_row` 在 `business_date` 不生效、或无权限读取目标）→ 不应用，记 `result_invalid` 并继续下一条规则（不抛错，除非该阶段声明为 required 且最终无任何结果 → 按缺省行为处理）。

#### 5.5.2 条件集求值

- `match_mode=all`：所有条件行都必须命中（AND）；空条件集恒真。
- `match_mode=any`：任一条件行命中（OR）；空条件集恒假，记 `empty_condition_set`。
- 单条件行求值：从 `TaxContext` 取因子值（不存在的因子取 null；第 1 步时 `jurisdiction_id` 为 null），按运算符判定：
  - `in / not_in`：因子字符串化后与 `value_text` 逗号分割集合比较（去空白、区分大小写按文本字面；ID 型因子转整数字符串）；因子为 null 时 `in → false`、`not_in → true`。
  - `eq / ne`：文本/枚举按字符串比较；数值型因子（`amount/quantity`）按 Decimal 比较；`value_text` 解析失败视为 `false` 并写 trace 警告。
  - `gte / lte / between`：仅数值型因子（`amount/quantity`）允许；用 Decimal 比较，边界闭区间。
  - `is_null / is_not_null`：判定因子是否为 null（空字符串视为 null）。
  - 布尔因子（`counterparty_is_registered`）：仅 `eq/ne`，`value_text ∈ {true,false}`。
- 求值异常（缺因子注册、类型不符）一律按 `false` 处理并记录 `condition_eval_error` 到 trace warnings，不抛错阻断单据（除非控制参数 `tax.rule.strict=true`，此时抛 `TAX_RULE_EVAL_ERROR`）。

#### 5.5.3 结果应用（按 stage）

| stage | result_type | 应用动作 |
|---|---|---|
| `place_of_supply` | `place_basis` | 设置 `place_basis` 为 `ship_from/ship_to/sold_to/bill_to`，影响步骤 2；`sold_to`=对手方国家，`bill_to`=账单国家（若上下文无则回退 `sold_to`） |
| `place_of_supply` | `jurisdiction` | 直接钉住 `jurisdiction_id`（跳过步骤 2 解析） |
| `applicability` | `tax_code` | 替换/补充候选税码；若规则限定 `tax_code_id` 且不相等，不匹配；结果税码须 active 且方向一致 |
| `applicability` | `tax_status` | 覆盖税状态（用于「该税种不适用」场景，如 `out_of_scope`） |
| `applicability` | `skip` | 将当前候选税码移出候选集（trace `skipped_by_rule`） |
| `registration` | `registration_role` | 设置登记号角色 `first_party` / `counterparty`（可多次命中则最后一次生效？——**只取排序第一条**，不叠加） |
| `status` | `tax_status` | 覆盖税状态；若为 `no_line` 则不生成税行 |
| `rate` | `rate_row` | 直取 `tax_rates.id`；运行时校验其 `effective_from ≤ business_date < effective_to(或空)` 且所属税码与当前候选税码一致，否则 `result_invalid` |
| `recovery`（P2） | `recovery_type` | 指定回收类型，进入回收计算 |

#### 5.5.4 未命中缺省

- 无税制（`no_regime`）：跳过 `place_of_supply/registration/status/rate` 规则；税状态按 `tax_codes.tax_status_id` 或 `tax_treatment` 派生；税率仍走 `resolve_required_tax_rate`。
- 某阶段无规则命中：`place_of_supply` 用默认 basis（销售 `ship_to`、采购 `ship_from`）；`registration_role` 默认双方均取（第一方 + 对手方，能取到就取）；`status` 用税码默认状态；`rate` 用解析器；`applicability` 不改候选。
- 无候选税码且 `applicability` 规则均未产出：抛 `TaxCodeNotDeterminedError`（`TAX_CODE_NOT_DETERMINED`），错误详情含 trace 摘要。

### 5.6 登记号选择与豁免流程

#### 5.6.1 登记号选择

- 第一方：`party_id = org_id` 对应法人主体（`orgs` 关联的 party，若平台未直接关联则以 `org_id` 的法人 party 映射为准，实施前在 `org_legal_entity` 上确认 party 关联字段；无关联时登记号留空并在 trace 记 `first_party_not_mapped`）。
- 对手方：`party_id = 上下文 party_id`（销售为客户、采购为供应商）。
- 查询条件：`party_id` + `country_id`（上下文交易国家）+ `tax_type` + `status=active` + `valid_from ≤ business_date` + (`valid_to IS NULL` ∨ `business_date < valid_to`)。
- 排序：`is_primary DESC, valid_from DESC, id DESC`，取第一条；一方可同时保留第一方与对手方两个登记号（`first_party_registration_id`、`counterparty_registration_id`），`registration_role=first_party` 规则只影响「税号打印/申报取哪一个」的标记（写入 trace `effective_registration_role`），不丢弃另一个。
- 同一方多条有效非主号并存：按排序取一条并记 `multiple_registrations` 警告；不报错。
- 登记号缺失不阻断确定流程（税额不依赖登记号）；除非 `tax_engine_routes`/外部引擎适配器要求（P2 外部引擎返回缺登记号错误时透传）。

#### 5.6.2 豁免匹配

1. 取候选：`status=active` ∧ `valid_from ≤ business_date` ∧ (`valid_to IS NULL` ∨ `business_date < valid_to`) ∧ 维度匹配：
   - 非空维度必须全部相等：`party_id`、`item_id`、`party_tax_classification_id`、`item_tax_classification_id`、`tax_jurisdiction_id`（步骤 2 已解析出的辖区）、`tax_code_id`（当前候选税码，未定时用推导得到的税码）。
   - 维度为空视为通配（不限制）。
2. 排序（特异性）：非空限定维度数 `DESC` → `valid_from DESC` → `id DESC`；取第一条生效，全部写入 trace `matched_candidates`。
3. 生效：将候选税码替换为 `override_tax_code_id`（替换前的税码记 `suppressed_tax_code_ids`），并按替换后税码继续步骤 4 的 status/rate 规则与税率解析；`exemption_type` 仅作为语义标签（由 E3 保证与覆盖税码 treatment 一致）。
4. 手工税码（L1）：跳过豁免匹配（不压制手工意图），trace 记 `exemption_skipped_manual`。
5. 维护校验：保存时执行 E1–E5 守卫；停用豁免不影响历史事实行与快照。

### 5.7 单据保存、重算、红冲与事实投影

#### 5.7.1 保存/重算

- 保存触发：单据行新增/修改（数量、单价、税码、收货地等影响税上下文的变化）→ 重新确定并重算；**重算按行粒度**：只重算受影响行，但若 `tax_rounding_level ∈ {tax_group, document}` 则必须重算整单（尾差依赖全局）。
- 幂等：重算不新增事实行，而是按 `source_key` upsert 当前有效行的投影（见 5.7.3）；`event_type=correction` 只在已关账/已开票后变更时产生（5.7.2）。
- 手工改税码：UI 行税码字段支持手工选择；保存时标记 `manual_override=true`（行级标记写入快照 `manual_override`），并保留引擎建议到 trace（`suggested_tax_code_id`），但以手工为准；手工税码仍校验存在/启用/方向一致（`TAX_CODE_INVALID`）。
- 锁定期间：来源单据所属税务期间为 `final`/`locked` 时，拒绝改税码/改金额重算（`TAX_PERIOD_LOCKED` / `TAX_PERIOD_FINALIZED`），必须先按 5.7.2 走红冲/更正归下期。

#### 5.7.2 红冲 / 更正 / 调整

| 事件 | 触发 | 事实行生成规则 |
|---|---|---|
| `issue` | 单据过账/开票（首次确认） | 每张税行一条：`source_key={doc_type}:{doc_id}:{line_id}:issue:1`；`tax_amount` 正负同原行 |
| `reversal` | 整张/整行红冲（作废原单或红字发票） | 按原行生成取反行：`tax_base_amount`、`tax_amount` 取负；`reversal_of_id=原行 id`；`source_key=...:reversal:1`；每条原行至多一条 reversal（F5） |
| `correction` | 原单已确认后更正数量/金额/税码（如补开差额） | 生成差额行：`tax_base_amount = 新值 - 原值`、`tax_amount = 新值 - 原值`（允许负数）；`adjustment_reason` 必填（F3）；`seq` 递增（1 起，按来源行内最大 seq +1） |
| `adjustment` | 手工税务调整（如跨期差调整） | 须 `adjustment_reason`；`tax_date` 为调整业务日期；可正可负 |

期间归属（F4/F6）：事件发生时确定归属期间 = 按 `(org_id, tax_date)` 落入的该法人期间中 `status ∈ {draft, preliminary}` 的唯一期间；若 `tax_date` 落入 `final`/`locked` 期间：保留 `tax_date` 为真实业务日期，但 `reporting_period_id` 指向**下一个开放的期间**（按 `start_date` 顺延最近的 draft/preliminary 期间），并在 trace/事实行 `adjustment_reason` 或扩展审计中记录「锁期后归属调账期」。无任何开放期间 → 拒绝写入 `TAX_NO_OPEN_PERIOD`（或允许 `reporting_period_id=null` 待归属，按控制参数 `tax.period.require_open`，默认 true 拒绝）。

#### 5.7.3 事实投影与幂等

- `source_key` 唯一键格式：`{source_doc_type}:{source_doc_id}:{source_line_id}:{event_type}:{seq}`；`seq` 为该来源行同事件的递增序号。重复投影同一 `source_key` 为幂等 upsert（仅当内容变更时更新，并保留 `created_at`）。
- 投影字段同 §3.9；`reporting_code` 优先取税码 `reporting_code`，为空时回退税码 `code`。
- 投影发生时机：与单据保存/过账同事务（失败回滚）；P1 不允许异步补偿写入，避免单据与事实行漂移。
- 追溯：事实行必须能通过 `(source_doc_type, source_doc_id, source_line_id)` 反查单据行；单据作废不删除事实行，以 `reversal` 行抵消。

### 5.8 期间流程

```
draft ──mark_preliminary──> preliminary ──finalize──> final ──lock──> locked
  ^                              ^                        │               │
  └──────── reopen（需权限+原因）─┴────────────────────────┘               │
                                                           unlock ─────────┘
```

- `preliminary`：可生成预报表（P2 `tax_report_runs.run_type=preliminary`），事实行仍可写入。
- `finalize`：需至少一次 `completed` 的 `final` 报表（P2 前可通过配置 `tax.period.finalize_require_report=false` 降级为仅状态校验），之后事实行对 `reporting_period_id=本期间` 的写入拒绝（`TAX_PERIOD_FINALIZED`）。
- `lock`：进一步冻结，拒绝任何字段修改；`unlock` 需 `tax_period:unlock` 权限与审计日志；`reopen` 需 `tax_period:reopen` 权限 + 原因，将 `final → preliminary`（已归属事实行不改 `reporting_period_id`，重出报表体现差异）。
- 期间重叠与归属唯一：同法人期间区间不重叠（PD2），事实行按 `(org_id, tax_date)` 查找唯一归属期间；跨年/跨组织边界按法人分别维护期间。
- 迟到发票：`tax_date` 早于当前开放期间 ⇒ 按 5.7.2 锁期规则归下一开放期间（F6），不修改原期间。

### 5.9 外部引擎路由与适配器口径（P2）

- 路由匹配：`tax_engine_routes` 按命中维度数（`org_id`、`country_id`、`tax_type` 非空匹配数）`DESC` → `priority ASC` → `id ASC`；无匹配默认 `engine_type=internal`。
- `engine_type=external`：由适配器调用外部税引擎（provider_code 注册表：如 `avalara` / `vertex` / `onesource`，实现 `TaxProvider` 接口：`determine(context) → {lines, trace, provider_ref}`）；外部返回结果转换为内部 `tax_lines` + trace（`source=external`，`provider_ref` 入快照），金额计算与舍入仍由金额层统一复核（外部税额不得绕过守恒校验）。
- 外部失败：默认 fail-closed 抛 `TAX_EXTERNAL_ENGINE_ERROR`（不回落到内部）；控制参数 `tax.engine.fallback_to_internal=false` 可显式开启回退并记 trace `external_fallback`。
- 外部引擎配置（provider 凭证、端点）不入本 spec，按平台密钥/集成配置约定管理，不落明文表。
- `rate_source=external` 的税码在 P1 未接外部引擎时：确定期直接报 `TAX_EXTERNAL_RATE_UNSUPPORTED`（避免用内部过期税率误算）。

### 5.10 错误码与 HTTP 映射

错误基类沿用 `meta/core/exceptions.py` 与平台 `error_response` 约定（参考 `meta/api/customer_credit_api.py`）；新增错误码在 `meta/core/error_codes.py` 与 `error_mapping.py` 登记，HTTP 状态遵循下表（具体以平台统一映射为准，不散落硬编码）。

| 错误码 | 触发场景 | HTTP | 可重试 |
|---|---|---|---|
| `TAX_CONTEXT_INCOMPLETE` | 上下文缺必填（org/date/direction/currency） | 400 | 否 |
| `TAX_BUSINESS_DATE_MISSING` | 业务日期全空 | 400 | 否 |
| `TAX_CODE_INVALID` | 手工税码不存在/停用/方向不符 | 422 | 否 |
| `TAX_CODE_NOT_DETERMINED` | 推导链与规则均未产出税码 | 422 | 否 |
| `TAX_RATE_MISSING` | 有效期内无税率（沿用现有 `TaxRateMissingError`） | 422 | 否 |
| `TAX_RULE_EVAL_ERROR` | 规则求值异常且 `tax.rule.strict=true` | 500 | 否 |
| `TAX_EXTERNAL_RATE_UNSUPPORTED` | `rate_source=external` 但未接外部引擎 | 422 | 否 |
| `TAX_EXTERNAL_ENGINE_ERROR` | 外部引擎失败且未允许回退 | 502 | 可（人工/重试） |
| `TAX_PERIOD_FINALIZED` / `TAX_PERIOD_LOCKED` | 向 final/locked 期间写事实行或改锁期单据 | 409 | 否 |
| `TAX_NO_OPEN_PERIOD` | 无开放期间可归属 | 409 | 否 |
| `TAX_FACT_SOURCE_CONFLICT` | `source_key` 冲突且内容不一致 | 409 | 否 |
| `TAX_GUARD_*`（由 `TaxGuardError.rule` 透传） | 守卫拒写（§4.4 表） | 400/422（按字段校验） | 否 |
| `MASTER_DATA_GUARD_UNAVAILABLE` | 守卫查询基础设施失败（现有 fail-closed） | 503 | 可 |
| `TAX_REPORT_RUN_INVALID` | 报表运行前置状态不满足（非 preliminary/final、期间无事实等） | 409 | 否 |

字段级守卫错误响应体沿用 `error_response(message, error_code='TAX_GUARD_REJECTED', details={'rule': ..., 'field': ...})` 形态，便于前端定位字段。

### 5.11 控制参数、租户、审计与权限

- 控制参数（`control_parameters`，经 `parameter_reader` 读取，代码内不硬编码默认值之外的行为）：
  - `tax.trace.persist`：`summary`（默认）/ `full`，控制轨迹是否完整落库；
  - `tax.rule.strict`：`false`（默认，求值异常按不匹配）/ `true`（抛 `TAX_RULE_EVAL_ERROR`）；
  - `tax.period.finalize_require_report`：`true`（默认）/ `false`（P2 前降级）；
  - `tax.period.require_open`：`true`（默认）/ `false`（允许事实行 `reporting_period_id` 为空待归属）；
  - `tax.engine.fallback_to_internal`：`false`（默认）/ `true`；
  - `AMOUNT_TAX_ROUNDING_LEVEL`（金额层已有规格口径，优先级：显式参数 > 单据策略 > `tax_code.tax_rounding_level` > 本参数）。
- 租户：所有新增表进租户表注册；查询走 `apply_tenant_scope`/`data_access.scoped_query`；跨租户不可见；守卫查询同样带租户。
- 审计：新增主数据对象开启 `audit_aspect`（create/update/delete 默认模板，与 `tax_rate` 同款）；事实行、轨迹只追加不删改，写入审计级别事件；豁免与期间状态变化记录操作人与原因。
- 权限（单段式 `{bo}:{action}`）：`tax_regime:*`、`tax_jurisdiction:*`、`tax_status:*`、`tax_rule:*`、`tax_exemption:*`、`tax_period:read/preliminary/finalize/lock/unlock/reopen`、`tax_fact:read`、`tax_trace:read`、`tax_simulate`、`tax_report:run/export`（P2）。菜单归属：税务配置与报表归财务域（masterdata.finance / finance），具体菜单层级评审确认。
- 时区与日期：业务日期、期间起止统一按租户/法人时区下的 `YYYY-MM-DD` 日期比较（半开区间统一 `[from, to)`），不进行跨时区换算。
- 并发：单据保存与重算使用事务 + 单号锁（沿用单据服务现有锁）；期间 `finalize/lock` 与事实行写入交叉时以 DB 事务串行化（事实行写入前再次校验期间状态，避免 TOCTOU）。

---

## 6. API 与事件草案

> 统一前缀 `/api/v1/tax/...`（如平台新接口统一走 `/api/v2` 则按平台约定平移）；响应遵循 `ok(data)` / `error_response(message, error_code=..., details=...)`；认证沿用 httpOnly cookie 会话。主数据 CRUD 不新写专用接口，统一走元数据平台通用 BO CRUD（新 schema 注册 + 权限码 + `ui_view_config`）。

### 6.1 模拟器（dry-run，无副作用）

`POST /api/v1/tax/simulate`（权限 `tax_simulate`）

- 请求体：`TaxContext` 字段（`direction`、`business_date`、`org_id`、`country_id`、`party_id`、`item_id`、`item_tax_classification_id`、`party_tax_classification_id`、`ship_from_country/region`、`ship_to_country/region`、`currency_id`、`document_type`、`business_process`、`net_amount`、`quantity`、`price_includes_tax`、可选 `manual_tax_code_id`、可选 `as_of ∈ {business_date(默认), system}`）。
- 行为：执行 §5.1 全流程，**不写**单据/快照/事实/轨迹表；`as_of=system` 时忽略 `business_date` 仅用于「如果今天开票」演示，响应带 `as_of=system` 标记。
- 响应：`{result, trace, snapshot}`（结构同 §5.3 / §5.4.3），错误按 §5.10 返回。

### 6.2 轨迹查询

- `GET /api/v1/tax/traces?source_doc_type=&source_doc_id=&source_line_id=`（分页，权限 `tax_trace:read`）：按来源单据查询轨迹列表，返回摘要（不含 `steps` 全量）。
- `GET /api/v1/tax/traces/{id}`：返回完整 `trace_json`；`tax.trace.persist=summary` 时返回摘要并标注 `persist=summary`。
- 不提供修改/删除轨迹接口。

### 6.3 主数据（元数据平台 CRUD）

新增 BO（`tax_regime`、`tax_jurisdiction`、`tax_status`、`tax_rule`、`tax_condition_set`、`tax_condition_line`、`tax_exemption`；P2 各对象）走平台 `batch_save` / 通用列表接口，权限码按 §5.11。`tax_code`、`tax_classification` 通过现有更新动作支持新字段（旧字段不变）。`tax_determination_trace`、`tax_transaction_line` 不开放通用写入（只读 + 专用动作）。

### 6.4 事实行与期间接口（P1）

- `GET /api/v1/tax/transaction-lines`：过滤 `org_id`、`reporting_period_id`、`tax_code_id`、`party_id`、`event_type`、`tax_date` 区间、`source_doc_type/id`；分页；权限 `tax_fact:read`。
- `GET /api/v1/tax/transaction-lines/{id}`：明细（含 `reversal_of_id`、`snapshot_hash`）。
- `POST /api/v1/tax/transaction-lines/adjust`：手工调整行（`event_type=adjustment`，`adjustment_reason` 必填；权限 `tax_fact:adjust`；按 §5.7.2/5.7.3 校验期间与幂等）。
- `GET /api/v1/tax/reporting-periods?org_id=&status=`；`POST /api/v1/tax/reporting-periods/{id}/actions/{mark_preliminary|finalize|lock|unlock|reopen}`（权限按 §5.11；`reopen` 需 `reason`）。
- 期间新建/编辑走平台 CRUD；`locked` 期间拒绝编辑（PD4）。

### 6.5 P2 接口骨架

- `POST /api/v1/tax/report-runs`（创建预报表/最终报表运行）、`GET /api/v1/tax/report-runs?period_id=`、`GET /api/v1/tax/report-runs/{id}`。
- 预扣与回收计算不单独开 HTTP 端点：由确定引擎在单据流程内计算并落单据行/事实行；主数据维护走元数据 CRUD。
- 外部引擎回调/重试：P2 细节评审（至少保证 `provider_ref` 可追溯、失败可重试且不重复投影）。

### 6.6 内部钩子与事件

- 单据服务（`customer_invoice_service`、`vendor_invoice_service`，以及 P1/P2 接入的订单、费用、退货等）在行保存/过账前调用 `tax_determination_service.determine_lines(tax_contexts, write_mode=...)`（服务层 Python 调用，不经过 HTTP）；返回税行结果、快照与 trace，由单据服务在同一事务写库。
- 不引入消息队列；P2 如需异步报表运行，复用平台任务/作业框架（按现有规范评估，不在本 spec 冻结实现）。
- 事件命名（供日志/审计检索）：`tax.determined`、`tax.trace.persisted`、`tax.fact.projected`、`tax.period.state_changed`、`tax.report_run.completed`。

---

## 7. 验收与测试矩阵

测试入口唯一：`python d:\filework\test.py --single <path>` / `--file <spec>` / `--all`（禁 pytest，L1；`--all` 有并发假失败，以 `--failed` 串行确认）。新增测试文件放 `meta/tests/service/tax/` 与 `meta/tests/core/` 对应目录，按平台 L0–L3 分层与 `env_flags` 规范登记。

| 编号 | 阶段 | 层级 | 验收点 | 关联守卫/规则 |
|---|---|---|---|---|
| T0-01 | P0 | 回归 | 现有税码/税率/登记/税守卫测试全部通过，旧字段行为零变化；`resolve_tax_rate` 缺率仍抛 `TaxRateMissingError` | C1–G6 |
| T0-02 | P0 | 单元 | 默认税码优先级 L1 > L2 > L3；手工税码 `manual_override=true` 且不被豁免覆盖 | §5.2 |
| T0-03 | P0 | 单元 | 业务日期优先级与缺失抛 `TAX_BUSINESS_DATE_MISSING`（不走今天回落） | §5.1 |
| T0-04 | P0 | 单元 | 不含税 / 含税倒算税额守恒 `net + tax = gross`；`zero_line` 生成 0 税行、`no_line` 不生成税行 | §5.4.1 |
| T0-05 | P0 | 单元 | 舍入方式（half_up/half_even/floor/ceil/toward_zero…）与 `tax_rounding_level ∈ {line,tax_group,document}` 尾差分摊一致；跨行总和守恒 | §5.4.2 |
| T0-06 | P0 | 单元 | `pricing-snapshot.v1.tax` 生成与 `replay_pricing_snapshot` 回放结果一致、`snapshot_hash` 稳定 | §5.4.3 |
| T0-07 | P0 | 单元 | `tax-trace.v1` 必填字段与枚举校验（JSON schema 级单测） | §5.3 |
| T1-01 | P1 | 单元 | 守卫正反例全表：T2/T3/R1–R7/S1–S3/J1–J3/C4–C5/E1–E5；查询失败 fail-closed | §4.4 |
| T1-02 | P1 | 单元 | 条件集求值：all/any、空集语义、`in/not_in/eq/ne/gte/lte/between/is_null/is_not_null`、布尔因子限制 | §5.5.2 |
| T1-03 | P1 | 单元 | 规则优先级短路、有效期窗口、停用条件集、`result_invalid` 续跑、`skip`/`tax_code`/`tax_status`/`rate_row` 结果应用 | §5.5.1/5.5.3 |
| T1-04 | P1 | 单元 | 辖区解析：精确 region → country 回落；`place_basis` 规则生效；法人税制覆盖优先于全局 | §3.1/3.2、§5.1 |
| T1-05 | P1 | 单元 | 豁免匹配：维度全等 + 特异性排序（非空维度数 → valid_from → id）；覆盖税码替换；`matched_candidates` 落 trace | §5.6.2 |
| T1-06 | P1 | 单元 | 登记号选择：主号优先、业务日期有效期、双角色登记号保留、缺号不阻断 | §5.6.1 |
| T1-07 | P1 | 集成 | 单据保存/重算幂等投影（`source_key` 唯一，重复调用不增行）；`reversal` 至多一条；`correction` 差额可负且 reason 必填 | §5.7.1–5.7.3、F1–F5 |
| T1-08 | P1 | 集成 | 期间状态机：`draft→preliminary→final→locked`、`unlock`/`reopen` 权限与审计；`final/locked` 拒写 `TAX_PERIOD_FINALIZED/LOCKED`；迟到/红冲归下一开放期间且保留真实 `tax_date` | §5.8、PD1–PD4、F4/F6 |
| T1-09 | P1 | 集成 | 模拟器无副作用（不写单据/事实/轨迹/快照）且结果与真实调用一致 | §6.1 |
| T1-10 | P1 | 集成 | 租户隔离：跨租户不可读/不可写；raw SQL 带租户谓词校验通过 | §5.11 |
| T1-11 | P1 | 集成 | 权限：动作权限码命中与越权拒绝（期间 finalize/lock/unlock/reopen、trace read、simulate） | §5.11 |
| T1-12 | P1 | 回归 | 未配置税制/规则的环境下，P0 新路径与旧 `pricing_determination_service` 结果一致（同税码、同税率、同金额、trace 标 `no_regime`） | §5.1 兼容口径 |
| T2-01 | P2 | 单元/集成 | 预扣计算点（invoice/payment）、证书减免；回收率优先级与拆分进可回收/不可回收；外部引擎路由匹配与失败 fail-closed | §3.11、§5.9 |
| T2-02 | P2 | 集成 | 报表运行状态机、最终报表与期间 finalize 联动、导出内容与事实行合计守恒 | §3.10、§6.5 |

---

## 8. 风险、依赖与待确认问题

### 8.1 依赖（实施前必须满足）

1. **金额层规格落地**：`tax_rounding_level`（`tax_codes` additive）、`meta/core/pricing_snapshot.py`、`compute_document_tax`、`replay_pricing_snapshot` 的接口冻结（`spec-pricing-amount-layer-2026-12-28.md`）。当前 spec 与其接口名对齐；若实施时签名不同，以金额层实际接口为准且不改税模块语义。
2. **单据税务日期字段确认**：`customer_invoice` / `vendor_invoice` 及其行表实际可用于 `business_date` 的字段名（`tax_date` / `ship_date` / `accounting_date` / `invoice_date` 等）需按 YAML 逐一核对后把 §5.1 优先级写死到实现。
3. **法人主体与 party 的映射**：`orgs`/`org_legal_entity` 上第一方税号主体字段确认（`first_party` 登记号查询依赖）。
4. **平台分层与租户注册**：新增服务/对象注册 `meta/tests/layering_baseline.json`（layers + domains 各一段）、`gen_tenant_tables`、`meta/services/INDEX.md`；schema 变更走 metadata gate 与 consistency-gate（提交时 `docs/specs/INDEX.md` 同步）。

### 8.2 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 规则/条件配置膨胀、难以理解 | 税算错且难排查 | 模拟器 + `tax-trace.v1` 每步结论与淘汰原因 + 生效期版本化 + 守卫防错配 |
| 新路径与现有直连路径并存导致两套真值 | 单据金额不一致 | P0 先用统一入口包裹旧行为（回归等价 T1-12）；旧服务改为调用新入口，旧字段继续作为读侧真源 |
| trace/快照写放大 | 单据保存变慢、DB 膨胀 | 默认 `summary` 持久化，完整 trace 按控制参数开启；快照内嵌不新增列 |
| 锁期/并发竞争（写到一半期间被 finalize） | 事实行归属错误 | 同事务校验期间状态 + 期间动作串行化（§5.11） |
| 历史数据无税制/无状态 | 新字段 NULL 引发空指针 | 全链路 nullable 兼容 + trace `no_regime` + 回归测试 T0-01/T1-12 |
| 外部引擎结果与内部金额守恒冲突 | 单据不平 | 金额层统一复核，不一致按外部错误处理（不静默修正） |
| 修改 `meta/schemas/tax_codes.yaml` 等触发守卫/漂移 | 影响其他 Agent | 只做 nullable additive；同步 `models_annotations`/metadata gate；按仓库流程提交 |

### 8.3 待确认问题（评审输入）

| 编号 | 问题 | 建议默认 | 影响面 |
|---|---|---|---|
| Q-01 | `orgs`/`org_legal_entity` 如何取第一方税务主体（party_id）？是否已有字段 | 实施前核对 YAML，无则补 additive `tax_party_id` 或按 `org_legal_entity` 规则映射 | §5.6.1 |
| Q-02 | `tax_codes.country_id` 是否允许为空（通用税码）？ | 保持现状（按 YAML 实际 nullable 判定）；T2 在国家为空时跳过一致性校验 | T2 |
| Q-03 | `tax_classifications.default_tax_code_id` additive 是否需在分类维护界面同时提供 | 提供（表单下拉，筛选 active 且方向匹配的税码） | §2.3、T3 |
| Q-04 | `zero_line` 在无 0 税率行时按 0 计算是否可接受（vs 必须有显式 0 税率行） | 允许缺省 0，且记 trace `rate_absent_zero_default`；外部申报如要求显式 0 税率则改为强制配置 | §5.1 步骤 7 |
| Q-05 | 单据类型多选是否需要（当前 `document_type` 因子为单值文本） | 用多个条件行 `in` 表达多单据类型；不引入多选字段 | §3.6 |
| Q-06 | P1 是否必须支持一张单据行多税种并行（如增值税 + 消费税 + 附加费） | P1 单行单税种，多税种通过行拆分或 P3 扩展；`tax_transaction_lines` 表结构已可承接 | §5.4.1 |
| Q-07 | 期间维度：仅按法人 `org_id`，还是按 `(org_id, tax_type/country)` 分账（多税种申报周期不同）？ | 本 spec 取法人级单期间（简化）；若需按税种分期间，期间表加 `tax_type`/`country_id` 维度并改 PD2 唯一口径 | §3.10、§5.8 |
| Q-08 | 外部引擎优先对接哪一家（Avalara / Vertex / ONESOURCE / Sovos）及开通时间 | P2 仅定义适配器接口与路由，不绑定实现；优先级由业务/采购确认 | §5.9 |
| Q-09 | 申报报关单/发票号码打印取哪一方登记号（`registration_role` 缺省口径） | 缺省：开票方为销售侧第一方（org 法人）、采购侧打印对手方（供应商）税号；以规则覆盖 | §5.6.1 |
| Q-10 | 豁免命中后是否还需校验「原税码」`tax_code_id` 维度（当前为空=通配） | 保持通配；若要求必须限定税码，加 E 守卫，但会增加配置量 | §3.7 |

---

## 9. P3 扩展点（仅登记，不设计）

- 税种组合（tax group / 一税多率组合，Fusion Tax 的 Tax Group、Workday 可组合税码）；
- 多税行单据（一行多税种）与复杂税基公式（`basis` / `calculation` 阶段的 DSL 化，当前仅预留 stage 枚举）；
- 电子发票/法定申报直连（数电票、乐企、SAF-T / ELSTER / DRC）与外部合规查核；
- 地址级辖区（经纬度/地址清洗）与跨境供应地智能规则；
- 税引擎 AI 辅助配置与自动化回归比对。

---

---

## 10. 元数据契约合入（MD-R1…MD-R8，v0.3 生效）

> 本章为规范条款，由 [plan-tax-module-metadata-driven-2026-12-29.md](plan-tax-module-metadata-driven-2026-12-29.md) §3 合入；与前文表述不一致处以本章为准，其余细节（完整 YAML 骨架、画像、守卫清单）以该文 §4 为唯一落点。

| 编号 | 合入条款（normative） | 落点 |
|---|---|---|
| **MD-R1** | §3 顶部加「元数据契约总则」：每个新增/扩展 BO 必须写齐元数据模板 12 类块（`states/transitions/rules/audit/deletion_policy/temporal_semantics/indexes/relations/ui_view_config/category_config/master_data_profile/authorization` 及守卫/枚举声明）；§3 字段表只是摘要，**以 YAML 为唯一模型**；新数值列统一 `type: number` + `constraints.numeric_range.decimal_places: 4` | §3 顶部 |
| **MD-R2** | `tax_rules` 的 `result_ref_id` 拆为 4 个显式引用列（按 `result_type`：`tax_code_id/rate_id/tax_status_id/jurisdiction_id`，全部 nullable + 守卫校验恰好一个匹配）；`tax_conditions` 条件行统一 predicate `{factor_key, operator, value_json}`，`operator` 域 = `rule_predicate.OPERATOR_SPECS` 白名单，`factor_key` 由 fact provider 声明；`value_json` 形态见 §11 DM-2 | §3.6–3.8 |
| **MD-R3** | `tax_statuses.line_behavior` 枚举 `tax_line_behavior`（`taxable/zero_line/no_line`）；`tax_rules.stage` 枚举 `tax_rule_stage`；`tax_rules.result_type` 枚举 `tax_rule_result_type`；全部枚举经 `value_help.enum` 三处同步（YAML/seed/DDL CHECK + 一致性测试），清单见元数据方案 §4.4 | §2.1、§3.1–3.8、§4.4 |
| **MD-R4** | §5.8 期间状态机以元数据 `states/transitions` 为唯一真源（`draft→preliminary→final→locked` + `unlock/reopen`）；动作权限码 `tax_reporting_period:{preliminary,finalize,lock,unlock,reopen}`；服务禁止直写 `status`（走状态投影/转换框架），`rules[state_transition]` 由 `sync_transition_rules --write` 派生 | §5.8、§5.11 |
| **MD-R5** | §5.11 权限码改**双段式**：`tax_determination:simulate`（替代 `tax_simulate`）、`tax_determination_trace:read`（替代 `tax_trace:read`）、补充 `tax_transaction_line:read/adjust`；无独立菜单的子表不建菜单；其余对象权限 `{object}:{action}` 两段式不变 | §5.11、§6 |
| **MD-R6** | §5.1 规则求值复用 `rule_predicate` 语义 + `rule_decisions` typed envelope；新增 `TaxDeterminationDecision` 并登记 `rule_type_registry` / `rule_action_matrix`；`tax-trace.v1` 降为 `steps` 载荷 schema，外层复用平台 `rule_trace` 信封；模拟器参照 `rule_dry_run` 只读契约（只读、无副作用、`explain` 摘要），**入口自建、不接入平台 `rule_dry_run` 执行**（DM-1=A）；不登记 `RULE_TARGETS`、不登记 `rule_change_reports.json`，改轻量变更治理（审计 + diff 试算 + 只读 `tax_rule_projection` 预留） | §5.1、§5.5、§6 |
| **MD-R7** | §3 所有带有效期对象声明 `temporal_semantics: half_open`；主数据对象声明 `master_data_profile` 并在 `meta/config/masterdata_classification.yaml` 登记（`tax_code` 在 reference/finance/tenant 组）；交易/日志类对象（trace/transaction_line/report_run）**不纳主数据**、不写 `master_data_profile` | §3 |
| **MD-R8** | `tax_codes` additive 列（`regime_id/jurisdiction_id/tax_status_id/reporting_code`）与 `tax_classifications.default_tax_code_id` 必须带完整四件套（`value_help` / `ui.widget` / `ui.relation` / `semantics`）；枚举/字段引用以 `validate_ui_view_config.py` + `schema_lint` 校验 | §2.1、§2.3 |

**权限与端点命名冻结（§10.1）**：权限一律双段式（`tax_determination:simulate`、`tax_determination_trace:read`、`tax_transaction_line:read/adjust` 等）；端点保持 `POST /api/v1/tax/simulate`、`GET /api/v1/tax/traces`（前缀 `/api/v1/tax` 冻结）；前文 §5.11/§6.1 中出现的旧权限名 `tax_simulate`/`tax_trace:read` 以本章为准废止。

---

## 11. 决策冻结（v0.3，2026-12-29）

### 11.1 RC-01…RC-11（冻结）

| 编号 | 冻结口径 |
|---|---|
| RC-01 | 业务日期优先级：行 `tax_date` → 单据 `tax_date` → `posting_date` → `invoice_date` → 抛 `TAX_BUSINESS_DATE_MISSING`（不取系统日兜底） |
| RC-02 | 逻辑顺序：`applicability → 豁免 → registration → status → rate`（步骤编号仍按 §5.1 的 0–11；豁免命中细节见 §11.3 A-7） |
| RC-03 | 税状态主从：`tax_statuses` 为唯一状态源，税码默认 `tax_status_id`，规则可覆盖，行行为由 `tax_statuses` 派生 |
| RC-04 | 舍入层级控制参数 `AMOUNT_TAX_ROUNDING_LEVEL` 归金额层定义与解析，税模块只读；税码列 `tax_rounding_level` 按金额层 additive 方案新增 |
| RC-05 | `draft/preliminary` 期间内 issue 同 `source_key` 原地 upsert；`final/locked` 后仅追加（更正/冲销事件） |
| RC-06 | `source_key = {source_doc_type}:{source_doc_id}:{source_line_id}:{tax_code_id}:{event_type}:{seq}` |
| RC-07 | `tax.determination.mode ∈ {legacy, default, rules}`，默认 `legacy` |
| RC-08 | 税模块控制参数集中读取于 `meta/services/tax/tax_settings.py`，禁止散读 |
| RC-09 | 期间归属唯一入口 `resolve_reporting_period(ds, org_id, tax_date)` |
| RC-10 | 权限码按 §10.1 双段式（MD-R5 覆盖旧名） |
| RC-11 | `customer_invoice_line` 无 `price_includes_tax` 列：由单据头标志下推（`inclusive_source=document`），无则按不含税（`default_false`）；来源写 trace |

### 11.2 DM-1…DM-5（全部确认）

| 编号 | 结论 |
|---|---|
| DM-1 | **A**：复用平台规则原语（`rule_predicate`/`extension_provider`/typed decision/`rule_trace` 信封），不登记 `RULE_TARGETS`、不纳入平台 `rule_dry_run`；附 3 条治理补丁（ID 命名对齐、轻量变更治理+diff 试算、只读 `tax_rule_projection` 预留）；改判 B 触发条件见元数据方案 §6 |
| DM-2 | `value_json`（text）+ `rule_predicate` 解析校验；多值 JSON 数组，守卫 C4 校验类型/一致性/长度（默认 ≤50）；不建子表 |
| DM-3 | 新建「税务配置」「税务工作台」两组菜单（财务域）；子表不建菜单 |
| DM-4 | `tax_exemption` 单表多 nullable 引用列 + 守卫（`exemption_type` 恰好一个主维度非空） |
| DM-5 | 7 个新主数据对象按 `masterdata_confirmations --check --strict-overdue` 逐项登记，不遗漏不逾期 |

### 11.3 A-1…A-7 核对裁决（附代码/规格证据）

| 编号 | 裁决 | 依据 |
|---|---|---|
| A-1 | 分摊口径已冻结为 `amount_kernel.allocate`：总额先按 `decimals/rounding` 规整，份额向零截断，余数按「份额小数绝对值降序 + 原始索引升序」逐最小单位补足；权重须非负、允许 0（零权重行恒 0）、权重和须 >0（否则 `AMOUNT_ALLOCATION_WEIGHT_ZERO`）。税引擎传入权重 `abs(tax_base_amount)`；全零权重且组税为 0 → 直接全 0 不调 `allocate`；全零权重而组税 ≠0 → `TAX_ALLOCATION_INVARIANT_BROKEN` | 已核实 `meta/core/amount_kernel.py` 的 `allocate`（行 373 起） |
| A-2 | `amount_kernel._inclusive_amounts`（v1/v2）与 `compute_line_dual_run` 已存在；`rounding.py` 的 8 值中 `none/round→half_up`、`down→floor` 为旧别名，**`none` 不表示“不舍入”**；落账税额一律舍入到 `currency_decimals`，高精度值仅入 trace `tax_amount_pre_round`。`amount_types` 已有 `tax_rounding_level` 字段与控制参数映射；`tax_code.yaml` 仍缺 `tax_rounding_level` 列（G1 待新增） | 已核实 `rounding.py` L148/L170、`amount_kernel.py` L151/L230、`amount_types.py` L139/L160/L297、`tax_code.yaml` L292–298 |
| A-3 | 快照只写 `pricing-snapshot.v1` 冻结字段；附加诊断（`round_adjustment`、聚合 `adjustments`、`bundle_hash`、`dual_run`）进 trace `ext`；若金额层 schema 允许扩展则固定放 `snapshot.tax.ext`，不得新增顶层键；`meta/core/pricing_snapshot.py` 未落地（G1） | `spec-pricing-amount-layer` §4.2.10 接口定义；仓库文件核实不存在 |
| A-4 | P1 `line_behavior` 仅 `taxable/zero_line/no_line`；免税通过 `tax_treatment=exempt + zero_line` 表达，不新增行为值 | §3.3、MD-R3 |
| A-5 | API 前缀冻结 `/api/v1/tax`（模拟器 `POST /api/v1/tax/simulate`、轨迹 `GET /api/v1/tax/traces`）；权限按 §10.1 双段式 | §6.1、MD-R5 |
| A-6 | 轨迹表 `tax_determination_trace`：JSON 存 TEXT 列 `trace_json` + `trace_mode(summary|full)` + `trace_hash`；正式单据默认 summary，试算/诊断 `full`；`full` 序列化 > 1 MiB 时降级 summary 落库并记 warning `trace_fallback_summary`，**禁止截断 JSON**；脱敏规则见引擎 spec §5.1 | 详细设计 §3/M3-1、引擎 spec §5 |
| A-7 | 顺序冻结：`applicability → 豁免 → registration → status → rate`；豁免命中即用 `override_tax_code_id` 替换候选并**不再复核 applicability**，仅继续 registration（party 维度）/status/rate 规则与税率解析；手工税码跳过豁免；trace 记 `suppressed_tax_code_ids`、`matched_candidates`、`exemption_override`（或无匹配原因） | §5.6.2、RC-02、L1 决策 |

### 11.4 G1 现状（核实 2026-12-29，详见引擎 spec §0 与主清单 Wave 0）

- **已有**：`rounding.resolve_rounding_mode/round_by_mode`（8 值 + 旧别名）、`amount_kernel._inclusive_amounts`（v1/v2）、`compute_line_dual_run`、`compute_line`、`allocate`、`amount_types.TaxContext.tax_rounding_level` 与 `AMOUNT_TAX_ROUNDING_LEVEL` 映射。
- **缺失（Wave 0 关闸项）**：`amount_kernel.compute_document_tax`、`meta/core/pricing_snapshot.py`（build/validate/replay/diff）、`tax_code.yaml` + DDL + seed + 枚举的 `tax_rounding_level` 列、税侧新增文件（`tax_determination.py`/`tax_calculation.py` 为 Wave 2 任务）。

---

> 变更记录：v0.2（2026-12-29）细化对象字段、关系、确定流程、规则求值、计算与快照、期间与事实投影、API/测试/风险；v0.3（2026-12-29）合入 MD-R1…MD-R8（§10）、冻结 RC/DM/A 决策（§11）、权限改双段式、补 G1 核实结论；v0.1 为初步方案建议（另文档）。

