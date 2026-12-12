# HCM Phase B5 福利：细化实现规格（P0）

> v1.0 · 2026-12-12 · 性质：**实现规格（P0 已落码）**
> 状态：**P0 已落码并验收（T1–T12 完成，迁移 v545 / v546 / v547）**
> 上游：
> - [roadmap §5 Phase B / B5 福利](roadmap-hcm-2026-12-10.md)
> - [Oracle Fusion Benefits 深研](research-fusion-benefits-2026-12-12.md)（对象层级 / 资格 profile / 事件 / 费率-保额双配置）
> - [SAP 福利深研](research-sap-benefits-2026-12-12.md)（福利类型 / 福利薪资口径 / 额度模型）
> - [Workday Benefits 深研](research-workday-benefits-2026-12-12.md)（Benefit Group / 事件规则 / 费用三件套 / B5 定案 §10.4）
> - [B1 薪酬规格](spec-hcm-payroll-b1-2026-12-12.md)、[B1 决策记录](decision-hcm-payroll-rule-model-2026-12-12.md)
> - [B5 单一事实/元数据审视](decision-hcm-benefits-model-2026-12-12.md)（S1–S10 / M1–M7 / Q1–Q5）
> - [B5 任务分解（落码级）](tasks-hcm-benefits-b5-2026-12-12.md)（T0–T12）
> 边界：只做**计划配置 / 资格 / 费率与保额 / 参保（含家属）/ 缴费生成**；**不自研计税与社保计算**，不做 billing/COBRA、欠缴追缴、多任职组合参保、弹性商城。

---

## 0. 实现契约摘要（≤50 行，实现期只读本节 + §3）

| # | 契约 | 取值 / 规则 |
|---|---|---|
| C1 | 新增表 | **14 张**：`benefit_groups` / `benefit_programs` / `benefit_plans` / `benefit_plan_years` / `benefit_options` / `benefit_plan_options` / `benefit_eligibility_profiles` / `benefit_eligibility_criteria` / `benefit_rates` / `benefit_coverage_rules` / `benefit_enrollment_windows` / `benefit_enrollments` / `benefit_enrollment_dependents` / `benefit_contributions`（Q1=A 增 `benefit_plan_years`） |
| C2 | 服务模块（5 个） | `benefit_plan_service` / `benefit_eligibility_service` / `benefit_rate_service` / `benefit_enrollment_service` / `benefit_contribution_service`；layering `prefix_registry` 登记前缀 `benefit` |
| C3 | 组口径 | 一人一组（组互斥）；组 = 资格 + 等待期 + 薪资口径 + 可用计划集；冲突报 `BENEFIT_GROUP_AMBIGUOUS`，不静默择一 |
| C4 | 资格 | 单 profile + 1..n 条件行 + `combine_logic`（ALL/ANY）；`evaluate_profile()` 是**纯函数**，无 IO；IO 只在 `build_context()` |
| C5 | 费率 | `calc_method` ∈ {FLAT, PERCENT_OF_SALARY, COMPOSITE, MANUAL}（P0）；部分期折算**不在福利侧** |
| C6 | 保额 | `coverage_basis` ∈ {FLAT, MULTIPLE_OF_SALARY, MANUAL}；取整单点 `rounding_mode + rounding_unit` |
| C7 | 参保状态 | `DRAFT → SUBMITTED → APPROVED → ACTIVE → ENDED`；`SUBMITTED → REJECTED`；`DRAFT/SUBMITTED → CANCELLED`；`DRAFT/SUBMITTED → WAIVED`（终态） |
| C8 | 缴费落点 | `attendance_payroll_input_lines`，`source_type='BENEFIT'`，`source_id=benefit_contributions.id`；写入口 = 既有 `add_payroll_line(conn, tenant_id, batch_id, ...)` |
| C9 | 福利内部项 | `payroll_item_code` 扩 4 值：`BENEFIT_EE_PRE_TAX` / `BENEFIT_EE_POST_TAX` / `BENEFIT_ER_COST` / `BENEFIT_TAX_QUALIFIED`；计划用 `contribution_item_code` 选用其一 |
| C10 | 工资项声明 | `payroll_items` 增列 `is_pre_tax`（默认 0，仅福利税前种子语义置 1）；导出键不变 |
| C11 | 导出契约 | `LINE_DTO_KEYS` 17 键**不动**；`external_code_source` 语义不动；福利只贡献明细行 |
| C12 | 期间门禁 | 缴费只在 `payroll_period.status='OPEN'` 生成；LOCKED/EXPORTED/CLOSED 一律拒绝 `BENEFIT_PERIOD_NOT_OPEN` |
| C13 | 幂等 | `ux_benefit_contribution_enrollment_period(tenant_id, enrollment_id, payroll_period_id)` |
| C14 | 快照 | 参保生效时冻结 `calc_snapshot_json`（pay_basis / rate / coverage / rounding / 金额）；后续调价不改历史 |
| C15 | 权限码 | 对象级 `benefit_plan:*` / `benefit_enrollment:*` / `benefit_contribution:*`；家属 PII 沿用 `dependent:decrypt` |
| C16 | 菜单 | 6 个配置对象 `skip_auto_menu: true`（入口在「福利工作台」配置页签），参保/缴费对象独立菜单 |

---

## 1. 现状基线（事实，非提案）

- **福利零对象**：`meta/schemas/` 内无任何 `benefit_*`；B5 是纯新建。
- **可复用**：`person_profile` / `employee` / `employment`（`person_id` / `legal_entity_id` / `employment_type` / `service_start_date` / `status`）、`dependents`（`relationship_code` / `birth_date` / `is_benefit_eligible` / PII `dependent:decrypt`）、`employee_payroll_profiles`（`base_amount` / `pay_frequency` / `currency_id` / `social_insurance_city_id`）、`social_insurance_city`、`rate_type` / `rate_record`、`absence_request` 的 `approval:` + action handler 范式。
- **B1 已落码**：`payroll_items`（`code` / `category` / `calc_type` / `is_taxable` / `is_si_base`，**无 `is_pre_tax`**）、`payroll_periods`（`OPEN → LOCKED → EXPORTED → CLOSED`）、`attendance_payroll_inputs` / `_lines`、导出服务 `add_payroll_line()` / `generate_payroll_batch()` / `build_payroll_export_payload()`、`_assert_period_editable()`。
- **输入行现状**：`source_type` 为代码串（`DAILY_RESULT` / `PERIOD_SUMMARY` / `OVERTIME` / `ABSENCE` / `MANUAL` / `PIECE_RECORD`），**无 `BENEFIT`**；`item_code` 受 `payroll_item_code` CHECK 约束（13 值）。
- **迁移号现状**：最新 `v544__work_order_completion_tolerance.py`（他会话）；B5 自 **v545** 起，落码时按当时最大号 +1 重新确认。

---

## 2. 对象模型（14 表）

> 统一约定：`aspects: [audit_aspect]`；`display_name_field` **逐对象指定**（配置对象用 `code`；`benefit_enrollment` 用 `employee_name` 派生；`benefit_enrollment_dependent` 用 `dependent_id` 派生；`benefit_contribution` 用 `payroll_period_id` 派生 —— 三者**无 `code` 列**，统一写 `code` 会导致列表整列空白，见 M3/D12）；`semantics.category`：配置对象用 `master_data`，参保/缴费用 `transactional`；索引在 YAML `indexes` 声明（`tenant_id` 前缀）；区间不重叠一律**服务校验**，不落 DB 触发器。

### 2.1 `benefit_group`（人群口径，一等公民）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` / `name` | VARCHAR(64) / VARCHAR(200) | 是 | 租户内唯一 code |
| `legal_entity_id` | int FK `legal_entity` | 否 | 空 = 全法人 |
| `waiting_period_value` | int | 否 | 等待期数值，默认 0 |
| `waiting_period_unit` | enum `benefit_waiting_unit` | 否 | `DAY/WEEK/MONTH/YEAR`，默认 `DAY` |
| `waiting_start_rule` | enum `benefit_waiting_start` | 否 | `HIRE_DATE/PERIOD_START/FIRST_OF_MONTH`，默认 `HIRE_DATE` |
| `pay_basis` | enum `benefit_pay_basis` | 是 | `BASE_SALARY/FIXED_AMOUNT/CUSTOM`，默认 `BASE_SALARY`（福利薪资口径） |
| `effective_from` / `effective_to` | DATE / DATE | 是 / 否 | 口径有效期 |
| `status` | enum `active_status` | 是 | `ACTIVE` 默认；无状态机 |

索引：`ux_benefit_group_code(tenant_id, code)`、`idx_benefit_group_status(tenant_id, status)`。

### 2.2 `benefit_program` / 2.3 `benefit_plan` / 2.4 `benefit_option` / 2.5 `benefit_plan_option`

| 对象 | 关键字段 |
|---|---|
| `benefit_program` | `code` / `name` / `legal_entity_id` / `effective_from` / `effective_to` / `status` |
| `benefit_plan` | `code` / `name` / `program_id`（**可空 = Plan Not In Program**）/ `benefit_type`（enum）/ `contribution_item_code`（enum，C9，**唯一工资项引用**，S1/D1）/ `requires_employee_contribution`（bool）/ `allows_dependent`（bool）/ `is_mandatory`（bool）/ `sort_order` / `effective_from` / `effective_to` / `status` |
| `benefit_option` | `code` / `name` / `coverage_target`（enum `benefit_coverage_target`）/ `sort_order` / `status` |
| `benefit_plan_option` | `plan_id` / `option_id` / `is_default`（bool）/ `sort_order`；`ux(tenant_id, plan_id, option_id)` |

`benefit_type` 枚举：`INSURANCE / ALLOWANCE / REIMBURSEMENT / PENSION / SAVINGS / OTHER`（吸收 SAP 的"类型即分类"，避免只按医疗/寿险分）。
`coverage_target` 枚举组：`benefit_coverage_target` = `EMPLOYEE / EMPLOYEE_SPOUSE / EMPLOYEE_CHILD / FAMILY / CUSTOM`（加 `benefit_` 前缀，S6）。

### 2.6 `benefit_eligibility_profile` / 2.7 `benefit_eligibility_criterion`

| 字段 | 说明 |
|---|---|
| `code` / `name` | profile 标识 |
| `benefit_group_id` / `benefit_plan_id` | **二选一必填**（服务层 CHECK，不落 DB 触发器）；组级资格收窄人群，计划级资格收窄计划 |
| `combine_logic` | enum `benefit_combine_logic`：`ALL`（默认）/ `ANY` |
| `effective_from` / `effective_to` / `status` | 口径有效期与开关 |

criterion 行（子表）：

| 字段 | 说明 |
|---|---|
| `profile_id` | FK，必填 |
| `field_code` | enum `benefit_eligibility_field`：`EMPLOYMENT_TYPE / JOB_GRADE / LEGAL_ENTITY / SERVICE_YEARS / AGE / BASE_AMOUNT / SOCIAL_INSURANCE_CITY / PAY_FREQUENCY` |
| `operator` | enum `benefit_operator`：`EQ / NE / GT / GE / LT / LE / IN / BETWEEN` |
| `value_text` / `value_number` / `value_to` | 值域（按 operator 用其一；BETWEEN 用 number + to） |
| `is_negated` | bool，默认 false |
| `sort_order` | int |

派生因子（`AGE` / `SERVICE_YEARS` / `BASE_AMOUNT`）**读时计算**，不落库。

### 2.8 `benefit_rate`

| 字段 | 类型 | 说明 |
|---|---|---|
| `plan_id` | FK | 必填 |
| `option_id` | FK | 可空 = 计划级费率 |
| `calc_method` | enum `benefit_calc_method` | `FLAT / PERCENT_OF_SALARY / COMPOSITE / MANUAL` |
| `flat_amount` | DECIMAL(14,2) | `FLAT` 必填；`COMPOSITE` 选填 |
| `percent_rate` | DECIMAL(9,6) | `PERCENT_OF_SALARY` 必填；`COMPOSITE` 选填（如 0.015000 = 1.5%） |
| `employer_share_percent` | DECIMAL(5,2) | 雇主承担比例（0–100），默认 0 |
| `min_amount` / `max_amount` | DECIMAL(14,2) | 单期金额上下限，可空 |
| `rounding_mode` | enum `rounding_mode`（**复用平台既有枚举，不新建**，S3/D3） | `NONE / HALF_UP / FLOOR / CEIL`，默认 `HALF_UP` |
| `rounding_unit` | DECIMAL(6,2) | 默认 `0.01` |
| `effective_from` / `effective_to` / `status` | — | 同区间规则 |

分档（年龄/司龄/城市）**P1** 启用，复用 `rate_record`（`keys` + `scale` + `hit_policy` + `priority` + `valid_from/to`）+ `rate_type` 新增 `BENEFIT_RATE` 类目；P0 只做单值费率。

### 2.9 `benefit_coverage_rule`

| 字段 | 说明 |
|---|---|
| `plan_id` / `option_id` | 同费率（option 可空） |
| `coverage_basis` | enum `benefit_coverage_basis`：`FLAT / MULTIPLE_OF_SALARY / MANUAL` |
| `flat_amount` / `salary_multiple`（DECIMAL(6,2)） | 按 basis 用其一 |
| `min_amount` / `max_amount` | 保额上下限 |
| `rounding_mode` / `rounding_unit` | 与费率同一取整实现（单点函数） |
| `effective_from` / `effective_to` / `status` | — |

### 2.10 `benefit_enrollment_window`

| 字段 | 说明 |
|---|---|
| `code` / `name` | 窗口标识 |
| `window_type` | `NEW_HIRE / OPEN_ENROLLMENT / EVENT` |
| `benefit_group_id` | 可空 = 全组 |
| `starts_at` / `ends_at` | datetime |
| `allow_changes` | bool（窗口内是否允许改选） |
| `status` | `PLANNED / OPEN / CLOSED`（有 `transitions:`） |

### 2.11 `benefit_enrollment`

| 字段 | 说明 |
|---|---|
| `employee_id` / `employment_id` | 员工 / 任职（P0 必填一人一任职） |
| `payroll_profile_id` | FK `employee_payroll_profile`，必填（冻结口径；只经 `resolve_payroll_profile()` 解析，S7/D7） |
| `benefit_group_id` / `plan_id` / `option_id` | 参保口径与选项 |
| `plan_year_id` | FK `benefit_plan_year`，可空 = 不绑定年度（Q1=A 新增） |
| `coverage_tier` | enum `benefit_coverage_tier`：`EE / EE_SP / EE_CH / FAMILY`，默认 `EE`（Q2=A 新增，第 17 组枚举） |
| `deduction_start_period_id` / `deduction_end_period_id` | FK `payroll_period`，可空；空 = 当期满起扣 / 无预定止扣（Q3=A 新增，表达「生效 ≠ 起扣」） |
| `coverage_amount` | 保额（由 `coverage_rule` 算出后冻结） |
| `employee_contribution` / `employer_contribution` | 单期金额（由 `rate` 算出后冻结） |
| `currency_id` | 取自薪资关系，不做换算 |
| `calc_snapshot_json` | 冻结计算依据：`pay_basis / base_amount / rate_method / rate_value / coverage_basis / multiple / rounding / amounts` |
| `status` | `benefit_enrollment_status`（C7） |
| `source` | `SELF_SERVICE / ADMIN / AUTO_ENROLL` |
| `window_id` | 可空 |
| `eoi_status` | `NOT_REQUIRED` 默认 / `PENDING / APPROVED / REJECTED`（P0 仅字段位） |
| `billing_required` | bool，默认 false（P0 仅字段位） |
| `effective_from` / `effective_to` | DATE |
| `change_reason` | VARCHAR(200) |

约束：`ux_benefit_enrollment_employee_plan_option_from(tenant_id, employee_id, plan_id, option_id, effective_from)`；区间不重叠与"一人一组"由服务校验；索引 `idx_benefit_enrollment_employee(tenant_id, employee_id, effective_from)`、`idx_benefit_enrollment_status(tenant_id, status)`。

### 2.12 `benefit_enrollment_dependent` / 2.13 `benefit_contribution`

| 对象 | 关键字段 |
|---|---|
| `benefit_enrollment_dependent` | `enrollment_id` / `dependent_id`（FK `dependents`）/ `coverage_from` / `coverage_to` / `status`；`ux(tenant_id, enrollment_id, dependent_id)` |
| `benefit_contribution` | `enrollment_id` / `payroll_period_id` / `employee_amount` / `employer_amount` / `currency_id` / `status`（`PENDING/POSTED/VOID`）/ `payroll_batch_id`（可空）/ `input_line_id`（可空）/ `generated_at` / `void_reason`；`ux(tenant_id, enrollment_id, payroll_period_id)` |

### 2.14 `benefit_plan_year`（保障年度锚点，Q1=A 新增）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` / `name` | VARCHAR(64) / VARCHAR(200) | 是 | 年度标识（如 `2027`），租户内唯一 |
| `legal_entity_id` | int FK `legal_entity` | 否 | 空 = 全法人 |
| `start_date` / `end_date` | DATE / DATE | 是 | 保障年度起止（不要求等于自然年） |
| `status` | enum `active_status` | 是 | `ACTIVE` 默认；无状态机（主数据开关） |

约束：`ux_benefit_plan_year_code(tenant_id, code)`、`idx_benefit_plan_year_status(tenant_id, status)`；同一 `legal_entity_id` 内年度区间不重叠由**服务校验**（不落 DB 触发器）。
定位：`benefit_plan_year` 只做**年度锚点**（年度开放期、跨年调价的时间基准），不承载金额；金额仍只在 `benefit_rates` / `benefit_coverage_rules`（避免第二真源）。

---

## 3. 服务契约

### 3.1 `benefit_plan_service`

```text
create_group(payload) -> dict
create_program(payload) -> dict
create_plan_year(payload) -> dict
create_plan(payload) -> dict
create_option(payload) -> dict
link_plan_option(plan_id, option_id, is_default=False, sort_order=100) -> dict
resolve_payroll_profile(employee_id, employment_id, as_of) -> dict   # 薪资关系单点（S7/D7）
resolve_group(employee_id, employment_id, as_of) -> dict | None       # 组互斥解析（S9 唯一入口）
list_group_plans(group_id, as_of=None) -> list[dict]                 # 组内可用计划 + 选项
```

错误码：`BENEFIT_GROUP_NOT_FOUND` / `BENEFIT_GROUP_AMBIGUOUS` / `BENEFIT_PLAN_NOT_FOUND` / `BENEFIT_CODE_DUPLICATE` / `BENEFIT_PLAN_OPTION_DUPLICATE` / `BENEFIT_PAYROLL_PROFILE_MISSING` / `BENEFIT_PAYROLL_PROFILE_AMBIGUOUS` / `BENEFIT_STATE_INVALID`。

### 3.2 `benefit_eligibility_service`

```text
build_context(employee_id, employment_id, as_of) -> dict
    # 唯一 IO 入口：employment / employee_payroll_profile / dependents / social_insurance_city
evaluate_profile(profile: dict, criteria: list[dict], context: dict) -> dict
    # 纯函数：{'passed': bool, 'reasons': [{'criterion_id':…, 'field_code':…, 'passed':…, 'actual':…}]}
is_eligible(employee_id, employment_id, plan_id, option_id, as_of) -> dict
    # = 组级 profile + 计划级 profile + 窗口可见性；返回 passed + reasons
is_dependent_eligible(dependent_id, plan_id, as_of) -> dict
```

规则：`is_benefit_eligible=false` 的家属直接不通过（不进入条件行）；未命中**必须**返回具体 criterion，禁止只返回 bool。

### 3.3 `benefit_rate_service`

```text
compute_amounts(rate: dict, coverage: dict, pay_basis: str, base_amount: Decimal,
                rounding_mode: str, rounding_unit: Decimal) -> dict
    # 纯函数：{'coverage_amount', 'employee_amount', 'employer_amount'}
calculate(plan_id, option_id, employee_id, employment_id, as_of) -> dict
    # 组合 coverage_rule + rate + context → 金额 + calc_snapshot
```

口径：`FLAT` → 金额 = flat_amount；`PERCENT_OF_SALARY` → 金额 = base_amount × percent_rate；`COMPOSITE` → flat + base × percent；`MANUAL` → 必须显式传金额。雇主/员工分摊：`employer = 金额 × employer_share_percent / 100`，`employee = 金额 − employer`；取整只在最后一步、按 `rounding_mode + rounding_unit` 单点执行。

### 3.4 `benefit_enrollment_service`

```text
submit_request(payload) -> dict            # 校验资格 + 窗口 + 组互斥 + 家属资格 → SUBMITTED
approve(enrollment_id) -> dict             # SUBMITTED → APPROVED
activate(enrollment_id) -> dict            # APPROVED → ACTIVE；写 calc_snapshot_json（冻结）
waive(enrollment_id, reason) -> dict       # DRAFT/SUBMITTED → WAIVED（终态，不产生缴费）
terminate(enrollment_id, effective_to, reason) -> dict   # ACTIVE → ENDED
add_dependent(enrollment_id, dependent_id) -> dict
remove_dependent(enrollment_id, dependent_id) -> dict
list_by_employee(employee_id, as_of=None) -> list[dict]
```

错误码：`BENEFIT_ELIGIBILITY_FAILED` / `BENEFIT_WINDOW_CLOSED` / `BENEFIT_ENROLLMENT_OVERLAP` / `BENEFIT_ENROLLMENT_STATE_INVALID` / `BENEFIT_DEPENDENT_NOT_ELIGIBLE` / `BENEFIT_PAYROLL_PROFILE_MISSING`。

### 3.5 `benefit_contribution_service`

```text
generate_for_period(payroll_period_id, batch_id=None) -> dict
    # {'created': n, 'skipped': n, 'warnings': [...]}
void(contribution_id, reason) -> dict
list_by_period(payroll_period_id) -> list[dict]
```

流程（单事务）：① `payroll_period.status == 'OPEN'`（否则 `BENEFIT_PERIOD_NOT_OPEN`）；② 取该期 ACTIVE 且有效的参保；③ 幂等检查（`ux_enrollment_period`）；④ 落 `benefit_contributions`（`PENDING`）；⑤ 对每个缴费方调用 `add_payroll_line(conn, tenant_id, batch_id, employee_id, item_code, quantity=1, unit='AMOUNT', amount=…, source_type='BENEFIT', source_id=contribution.id)`；⑥ 回写 `input_line_id` 与 `status='POSTED'`。

`item_code` 由 `benefit_plan.contribution_item_code` 决定；员工方用该值，雇主方强制 `BENEFIT_ER_COST`。`payroll_items` 无对应外码时会得到 `PAYROLL_ITEM_UNMAPPED` 告警（B1 既有语义），不阻断。

错误码：`BENEFIT_PERIOD_NOT_OPEN` / `BENEFIT_CONTRIBUTION_DUPLICATE` / `BENEFIT_CONTRIBUTION_STATE_INVALID` / `BENEFIT_ITEM_UNMAPPED`（告警级）。

---

## 4. 与 B1 的联动

| # | 变更点 | 具体 | 兼容性 |
|---|---|---|---|
| L1 | `attendance_payroll_input_lines.source_type` | **无 CHECK**（`generated_schema.sql:683` 是裸列）→ **不重建表**；只改 YAML description 补 `BENEFIT`、服务侧常量 `SOURCE_BENEFIT='BENEFIT'` 与 `add_payroll_line()` 白名单登记（S4/D4） | 只增不改，历史行不受影响 |
| L2 | `payroll_item_code`（枚举 + **列级 CHECK 重建**） | 增 `BENEFIT_EE_PRE_TAX / BENEFIT_EE_POST_TAX / BENEFIT_ER_COST / BENEFIT_TAX_QUALIFIED`；`attendance_payroll_input_lines.item_code` 的 13 值 CHECK 须**整表重建**为 17 值（照 v542 `_rebuild_check`，S5/D5） | 只增；B1 现有 13 值不动，迁移测试断言重建前后行数相等 |
| L3 | `payroll_items` 增列 `is_pre_tax` | BOOLEAN 默认 0；仅福利税前语义行置 1 | 默认值保持既有导出口径不变 |
| L4 | 导出 payload | `LINE_DTO_KEYS` 17 键不动；`external_code_source` 不动 | 福利行与考勤行同构 |
| L5 | 期间门禁 | 复用 `_assert_period_editable()` + 显式 `OPEN` 断言 | 拒绝路径有单测 |
| L6 | 行写入 | 复用 `add_payroll_line()`，禁止直写 INSERT | 单一入口 |

**不做**：不为福利新增薪资侧对象；不改 `payroll_items.category` 枚举；不改导出列白名单逻辑。

---

## 5. 迁移与快照

| 迁移 | 内容 |
|---|---|
| `v545__hcm_benefits_p0` | **14 张表** + 索引 + **17 组枚举**注册 + 福利内部项 4 值 + `attendance_payroll_input_lines.item_code` CHECK 整表重建（13→17 值）+ `payroll_items.is_pre_tax` |
| `v546__hcm_benefits_menu` | 「福利工作台」父菜单 + 参保独立菜单 + 缴费 `skip_auto_menu` + 按钮权限（Q5=A / M5） |
| `v547__hcm_benefits_rate_basis`（P1） | `rate_record` / `rate_type` 接入分档（`BENEFIT_RATE` 类目） |
| `v548__hcm_benefits_allowance`（P1） | `benefit_allowance` 额度/报销账户 |

- 迁移必须**只增不改**；`generated_schema.sql` 按既有流程增量生成，不整体重生成。
- 迁移号在落码前重新确认（他会话可能占用 v545+）。
- 种子：`payroll_item_code` 只扩枚举值；`payroll_items` 行由实施按外部系统外码配置（不硬编码外部外码）。

---

## 6. 任务拆解（每批独立提交，`[pm-authorized]`）

| 任务 | 内容 | 出口 | 状态（2026-12-12） |
|---|---|---|---|
| T1 | 迁移 `v545` + 14 份 YAML（骨架 + 17 组枚举 + skip_auto_menu 理由 + 权限码） | 迁移测试 + `schema_single_source` 绿 | ✅ `0ebbda91`（tasks T1/T2） |
| T2 | `benefit_plan_service`：group/program/plan/option/关联 + `resolve_group` | 服务单测：组互斥、code 唯一、Plan Not In Program | ✅ `d6dfadfc`（tasks T3） |
| T3 | `benefit_eligibility_service`：`build_context` + `evaluate_profile`（纯函数）+ `is_eligible` | 单测：8 类 field_code × 8 operator × ALL/ANY；未命中原因可读 | ✅ `aaca0c77`（tasks T4） |
| T4 | `benefit_rate_service`：`compute_amounts` + `calculate` + 快照 | 单测：4 种 calc_method × 3 种 coverage_basis × 4 种取整 | ✅ `0f2fc0de`（tasks T5） |
| T5 | `benefit_enrollment_service`：提交/审批/生效/弃保/终止 + 家属 | 单测：状态机全路径 + 区间不重叠 + 家属资格 | ✅ `efdc0648`（tasks T6） |
| T6 | `benefit_contribution_service`：生成/幂等/门禁/`add_payroll_line` | 单测：OPEN 通过、LOCKED/EXPORTED 拒绝、重复幂等 | ✅ `274956ac`（tasks T7） |
| T7 | `payroll_items.is_pre_tax` + 枚举扩展 + 导出兼容 | 既有导出测试全绿 + 福利行用例 | ✅ `4f2e08c8`（tasks T8） |
| T8 | 前端：福利工作台配置页签（计划/选项/资格/费率）+ 参保自助 | 组件测试 / 手工冒烟 | ✅ `80a00d1a` `24608fcf` `34471b1e`（tasks T10，含 Playwright CLI 冒烟） |
| T9 | 决策文档 [decision-hcm-benefits-model-2026-12-12.md](decision-hcm-benefits-model-2026-12-12.md) + roadmap 状态回填 + INDEX（待他人文档提交后再生成） | 文档一致 | ✅ 本次回填（INDEX 按 T12.3 暂缓） |
| T10 | 端到端单测：参保 → 缴费 → 导出 payload（断言外码/税前税后/金额） | 一条串行用例 | ✅ `0df4773a`（tasks T11，12 步全绿） |

> **落码前必读**：本表是粗粒度里程碑；子任务、文件路径、函数签名、错误码与验收命令见 [tasks-hcm-benefits-b5-2026-12-12.md](tasks-hcm-benefits-b5-2026-12-12.md)。其中 6 处单一事实冲突（S1–S6）与 7 处元数据缺口（M1–M7）会改变本 spec 的表/列口径，**以审视文档的裁定为准**；**Q1–Q5 已于 2026-12-12 拍板（A/A/A/B/A）→ T1 按 14 表 / 17 组枚举执行**，不再有「按 13 表执行」的过渡口径。

---

## 7. 验收（B5-P0 出口条件）

| # | 口径 | 验证 |
|---|---|---|
| A1 | 同一 (employee, plan, option) 有效期间不重叠 | 服务单测 |
| A2 | 资格判定为纯函数，未命中返回具体 criterion | 单测（无 DB 依赖） |
| A3 | 参保 ACTIVE 即冻结 `calc_snapshot_json`，改费率不影响历史 | 改价后复算历史不变 |
| A4 | 4 种 `calc_method` 金额可复算，取整单点 | 单测逐类 |
| A5 | 缴费只在 OPEN 生成，幂等，重复调用不新增行 | 单测 + 行数断言 |
| A6 | 导出契约不变：`LINE_DTO_KEYS` 17 键、`external_code_source` 语义 | 既有导出测试全绿 |
| A7 | 状态只经 `transitions`，弃保/终止留审计 | 状态守卫 + audit 断言 |
| A8 | 家属 PII 沿用 `dependent:decrypt`；掩码用例通过 | 权限/掩码测试 |
| A9 | 不同 `pay_basis` 下保额可解释（快照含基数与口径） | 两条用例对比断言 |
| A10 | `WAIVED` / `AUTO_ENROLL` 只读语义成立：不产生缴费行 | 单测 |
| A11 | 一人多组冲突报 `BENEFIT_GROUP_AMBIGUOUS`，不静默择一 | 单测 |
| A12 | 福利侧不做部分期折算（整期金额），折算由薪资侧 | 代码审查 + 单测（无折算分支） |

---

## 8. 守卫与测试

- **分层**：`meta/tests/layering_baseline.json` 的 `prefix_registry` 增前缀 `benefit`（5 个模块同前缀）；服务只允许 L1→L1 与既有允许层的边。
- **风格**：`test_service_style_guard.py`（模块常量收敛、无裸 SQL 拼接、错误码大写）。
- **元数据单一来源**：`test_schema_single_source.py`（枚举值必须在 6 份 YAML 中唯一定义；`benefit_*` 对象不得出现重复枚举组）。
- **漂移**：`test_schema_migration_drift.py`（YAML 变更须有对应迁移）。
- **测试入口**：`python d:\filework\test.py --file <单文件>`，一次一个路径；禁 pytest CLI。
- **计划测试路径**：`meta/tests/service/benefit/test_benefit_plan_service.py`、`test_benefit_eligibility_service.py`、`test_benefit_rate_service.py`、`test_benefit_enrollment_service.py`、`test_benefit_contribution_service.py`、`meta/tests/migrations/test_v545_hcm_benefits_p0.py`。

---

## 9. 风险与未决

| # | 风险 | 处置 |
|---|---|---|
| R1 | 组互斥与"一人多任职"冲突 | P0 一人一任职一参保；`employment_id` 必填，多任职 P2 |
| R2 | 福利薪资口径与 B1 `base_amount` 口径漂移 | `pay_basis` 显式声明 + 快照冻结；`CUSTOM` P1 才允许 |
| R3 | 税前/税后由工资项决定，计划配错导致税额错 | `contribution_item_code` 受控枚举 + 配置页提示 + 导出用例 |
| R4 | 期间已 EXPORTED 后补缴 | 明确拒绝；补缴走下一期间 + 追溯备注（P2 才做自动追溯） |
| R5 | 资格条件行膨胀成规则引擎 | 固定 8 个 field_code，新增须走规格评审；不做表达式 |
| R6 | 家属数据质量（无 `is_benefit_eligible` 或关系码缺失） | 参保时阻断并给可读原因，不静默通过 |
| R7 | 迁移号被其他会话占用 | 落码前 `Glob` 确认最大号 |

---

## 10. 非目标（明确不做）

不做生活事件批量作业与事件驱动改选（P1）、不做 billing/COBRA、不做欠缴追缴、不做多任职组合参保、不做弹性商城与积分定价、不做 EOI 外链审批（P2）、不做计税与社保计算、不做工资条、不做规则表达式编辑器、不做按计划级外码映射（P0 用 4 个固定内部项）。

---

## 11. 单一事实 / 元数据驱动自审

### 11.1 单一事实（SSOT）

| # | 事实 | 唯一可写源 | 说明 |
|---|---|---|---|
| S1 | 谁适用哪套口径 | `benefit_groups` | 不复制到 plan |
| S2 | 计划是否可用 | `benefit_plan_options` | 不在代码里硬编码 |
| S3 | 资格判据 | `benefit_eligibility_criteria` | 无代码分支 |
| S4 | 费率数值 | `benefit_rates` | 参保只存快照，不改源 |
| S5 | 保额 | `benefit_coverage_rules` → `enrollments.coverage_amount` | 快照冻结 |
| S6 | 应缴金额 | `benefit_contributions` | 输入行只镜像 |
| S7 | 工资项外码 | `payroll_items`（B1） | 福利不建第二张外码表 |
| S8 | 缴费是否税前 | `payroll_items.is_pre_tax`（**唯一判定源**） | `BENEFIT_EE_PRE_TAX` 只是分类标签，二者必须一致（迁移种子 + 断言，S10） |

### 11.2 元数据驱动（MD）

| # | 项 | 落点 |
|---|---|---|
| M1 | **17 组**枚举（全部 `benefit_` 前缀；清单见审视文档 §3.1） | 迁移 `enum_type` 注册，YAML `enum_values` 引用 |
| M2 | 参保状态机 | `benefit_enrollment.yaml` 的 `transitions:` |
| M3 | 窗口状态机 | `benefit_enrollment_window.yaml` 的 `transitions:` |
| M4 | 列表/表单/详情 | `ui_view_config`（list/form/detail 三态） |
| M5 | 菜单 | 配置对象 `skip_auto_menu: true` + `category_config.auto_menu: false` |
| M6 | 权限 | `semantics` 权限码 + `pii.reveal_permission`（家属引用既有） |

### 11.3 判定不改（避免过度设计）

- 不做 `benefit_relationship` 独立表（`employment_id` 足够）。
- 不做 `benefit_group` 多组叠加（组互斥是刻意约束）。
- 不做独立"覆盖层级"枚举表（`coverage_target` 用码表）。
- 不做福利侧折算/欠缴（P2）。
- 不做 `benefit_rate_tier` 新表（P1 复用 `rate_record`）。