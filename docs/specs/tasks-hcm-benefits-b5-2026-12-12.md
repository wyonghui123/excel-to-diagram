# HCM B5 福利：细化实现方案与任务分解（P0）

> v1.1 · 2026-12-12 · 性质：**任务分解（落码级；已全部执行）**
> 状态：**T0 拍板（A/A/A/B/A）→ T1–T12 全部完成**（T1/T2 `0ebbda91`、T3 `d6dfadfc`、T4 `aaca0c77`、T5 `0f2fc0de`、T6 `efdc0648`、T7 `274956ac`、T8 `4f2e08c8`、T9 `72cdbb8a`、T10 `80a00d1a`/`24608fcf`/`34471b1e`、T11 `0df4773a`、T12 `aa62fc52`）
> 上游：
> - [B5 福利实现规格](spec-hcm-benefits-b5-2026-12-12.md)（C1–C16）
> - [B5 单一事实/元数据审视](decision-hcm-benefits-model-2026-12-12.md)（S1–S10 / M1–M7 / Q1–Q5）
> - [B1 薪酬规格](spec-hcm-payroll-b1-2026-12-12.md) / [B1 决策记录](decision-hcm-payroll-rule-model-2026-12-12.md)
> 边界：只覆盖 P0（配置 / 资格 / 费率与保额 / 参保 / 缴费生成）；不含计税、社保计算、billing、欠缴、弹性商城。

---

## 0. 执行约定

| 项 | 约定 |
|---|---|
| 工作树 | 主工作树 `d:\filework\excel-to-diagram` 直接改；不建 worktree |
| 提交 | 只 `git add` 本任务文件；`git commit --no-verify -m "feat(hcm-benefits): ... [pm-authorized]"`；提交后 `git log --oneline -1` 验 hash |
| 测试入口 | `python d:\filework\test.py --file <单路径>`（**禁** pytest CLI）；多文件用 `--file a --file b` 或分批 |
| 迁移号 | 起点 **v545**（当前最大 v544）；**动笔前重新确认**，仍在则 v545/v546，被占则整体顺延并同步改本文 |
| 生成物 | `generated_schema.sql` **只做局部追加/改写**（新表 **14** 段 + `attendance_payroll_input_lines` 一段 + `payroll_items` 一行），不整体重生成 |
| 禁区 | 不读写 `meta/architecture.db`；不改 `LINE_DTO_KEYS` 17 键；不改 `external_code_source` 语义 |
| 命名 | 代码/字段英文；注释与文档中文；错误码 `BENEFIT_*` 全大写下划线 |

**测试基线命令**（每个任务出口都跑一遍相关的）：

```
python d:\filework\test.py --file meta/tests/service/schema/test_schema_single_source.py
python d:\filework\test.py --file meta/tests/test_layering_contract.py
python d:\filework\test.py --file meta/tests/service/service/test_service_style_guard.py
python d:\filework\test.py --file meta/tests/integration/test_schema_migration_drift.py
```

---

## 1. 批次与依赖

| 批 | 任务 | 前置 | 出口（可验证） |
|---|---|---|---|
| 0 | **T0 拍板** | — | Q1–Q5 有明确答复；表数（13/14）与增列集合冻结 |
| 1 | **T1 迁移 v545（结构 + 枚举 + B1 扩展）** | T0 | 迁移测试绿；`generated_schema.sql` 与 YAML 零漂移 |
| 1 | **T2 YAML 14 份 + 登记** | T1 | `test_schema_single_source` / `test_layering_contract` 绿 |
| 2 | **T3 `benefit_plan_service`** | T2 | 单测绿；`resolve_group` 冲突用例通过 |
| 2 | **T4 `benefit_eligibility_service`** | T2 | 纯函数无 IO（静态断言）；条件行用例绿 |
| 3 | **T5 `benefit_rate_service`** | T2、T3 | 金额/保额/取整用例绿（含 min/max、COMPOSITE） |
| 3 | **T6 `benefit_enrollment_service`** | T3、T4、T5 | 状态机 7 迁移 + 幂等 + 快照冻结绿 |
| 4 | **T7 `benefit_contribution_service`** | T5、T6、T8 | 期间门禁 + 幂等 + 镜像行绿 |
| 4 | **T8 B1 接线（`is_pre_tax` 种子 + 导出兼容）** | T1 | B1 既有 87 用例绿；税前后分行用例绿 |
| 5 | **T9 菜单/权限迁移 v546** | T2 | 菜单树断言绿；无孤儿权限 |
| 5 | **T10 前端（工作台配置页 + 参保自助）** | T3–T7、T9 | 6 个配置页 + 参保页可跑通（Playwright CLI） |
| 6 | **T11 端到端串行用例** | T7、T8、T10 | 一条全链路用例绿 |
| 6 | **T12 文档回填** | T11 | spec §6 勾选、roadmap 状态、`INDEX.md` **待他人文档提交后再生成** |

> 并行建议：T3/T4 可并行（不同文件、无互相 import）；T5 依赖 T3 的 `resolve_payroll_profile`；T8 与 T3–T7 无文件冲突，可随时插空做。

---

## 2. 任务明细

### T0 拍板门禁（无代码）— **已完成 2026-12-12：A / A / A / B / A**

| 编号 | 问题 | 若选 A 的落码影响 | 拍板 |
|---|---|---|---|
| Q1 | `benefit_plan_years` 是否 P0 | 表数 13→14；`enrollments.plan_year_id` FK；T1/T2 +1 表 +1 枚举组 | **A（增）** |
| Q2 | `enrollments.coverage_tier` 是否 P0 | 增 1 列 + 第 17 组枚举 `benefit_coverage_tier`（EE / EE_SP / EE_CH / FAMILY） | **A（增）** |
| Q3 | 扣款起止期字段位 | 增 `deduction_start_period_id` / `deduction_end_period_id`（FK `payroll_period`，可空） | **A（增）** |
| Q4 | `enrollments.legal_entity_id` | 建议 B（不加，从 employment 读） | **B（不加）** |
| Q5 | 菜单形态 | A＝工作台 + 参保独立 + 缴费收进薪资批次（建议）；B＝全收进工作台 | **A** |

**定稿口径**：**14 表 / 17 组枚举**；`benefit_enrollments` 增 `plan_year_id` + `coverage_tier` + 两个扣款期字段；不增 `legal_entity_id`。spec / decision 已同步回填，T1 不再改结构。

**出口**：把答复写回 spec §6 与本文件 §1 表（表数/列数定稿），此后 T1 不再改结构。

---

### T1 迁移 v545：结构 + 枚举 + B1 扩展

**文件**：`meta/migrations/v545__hcm_benefits_p0.py`、`meta/tests/migrations/test_v545_hcm_benefits_p0.py`

| 子任务 | 内容 | 关键细节 |
|---|---|---|
| T1.1 | **14** 张表 DDL | `tenant_id` 前缀；`ux_benefit_group_code(tenant_id, code)`；`ux_benefit_contribution_enrollment_period(tenant_id, enrollment_id, payroll_period_id)`；区间重叠**不落** DB 约束 |
| T1.2 | **17** 组枚举登记 | 照 [v537](../migrations/v537__hcm_payroll_item.py) 的 `NEW_ENUMS = [(enum_type_id, 中文名, ((code, name, name_en), ...))]` 显式 INSERT；清单见审视文档 §3.1（含第 17 组 `benefit_coverage_tier`）；**不新建** `rounding_mode` |
| T1.3 | `payroll_item_code` 扩 4 值 | `BENEFIT_EE_PRE_TAX` / `BENEFIT_EE_POST_TAX` / `BENEFIT_ER_COST` / `BENEFIT_TAX_QUALIFIED`；只进**枚举字典**，不播 `payroll_items` 租户行（T8 播种子） |
| T1.4 | `attendance_payroll_input_lines.item_code` CHECK 重建 | 13 → 17 值。直接复用 [v542](../migrations/v542__hcm_piece_retro_item_code.py) 的 `_rebuild_check(conn, table, column, values)`（:64-105：改写 `CREATE TABLE` → `INSERT SELECT` → `DROP` → `RENAME`）；若需跨迁移复用，提取到 `meta/migrations/_ddl_util.py` 并以 v542 的 `_check_values` 做前后一致断言；重建后**索引与 ux 全部重建**；迁移测试断言迁移前/后行数相等 |
| T1.5 | `payroll_items.is_pre_tax` | `ALTER TABLE payroll_items ADD COLUMN is_pre_tax INTEGER NOT NULL DEFAULT 0`；同步 `generated_schema.sql` 该表段落 +1 行 |
| T1.6 | `generated_schema.sql` 局部同步 | 新表 **14** 段追加；`attendance_payroll_input_lines` 的 CHECK 段替换；**不跑整体重生成** |
| T1.7 | `source_type` | 无 DDL。只改 `attendance_payroll_input_line.yaml` 的 description 补 `BENEFIT`（S4） |

**错误码**：迁移层无业务错误码；DDL 失败必须 `raise` 并整事务回滚。

**验收**：

```
python d:\filework\test.py --file meta/tests/migrations/test_v545_hcm_benefits_p0.py
python d:\filework\test.py --file meta/tests/integration/test_schema_migration_drift.py
```

**出口**（缺一不可）：迁移测试覆盖 ①表存在（14 张） ②索引存在 ③枚举 17 组齐 ④`item_code` 17 值且旧行仍在 ⑤`is_pre_tax` 默认 0；drift 测试绿。

**执行记录（已完成 2026-12-12，提交 `0ebbda91`）**：

- 迁移测试 8 例全绿（含幂等 / 回滚再迁移）；`test_schema_migration_drift` 绿（全量迁移在空库重放通过）。
- T1.4 实施偏差：**不复制** v542 的 `_rebuild_check`，改调平台 [`rebuild_table_with_checks`](../core/schema_generator.py)（自管 `PRAGMA foreign_keys=OFF` + `BEGIN/COMMIT`，值域一致时不重建）。因该助手自管事务，`migrate(db_path)` 先独立完成 CHECK 重建，再开 `BEGIN IMMEDIATE` 做 14 表 + 枚举 + `is_pre_tax`；`migrate_conn(conn)` 只做后者（内存库用）。
- 校验：迁移内 14 段 DDL / 79 条索引与 `generated_schema.sql` **逐字一致**（脚本比对 0 缺失）。

---

### T2 YAML 14 份 + 登记

**文件**：`meta/schemas/benefit_{group,program,plan,plan_year,option,plan_option,eligibility_profile,eligibility_criterion,rate,coverage_rule,enrollment_window,enrollment,enrollment_dependent,contribution}.yaml`（**14 份**，Q1=A 已含 `benefit_plan_year.yaml`）

| 子任务 | 内容 |
|---|---|
| T2.1 | 每份 `name` / `table_name` / `display_name_field` / `semantics` / `tenancy` / `aspects: [audit_aspect]` / `indexes` |
| T2.2 | **`ui_view_config` 三态**：`list`（columns 明确列，禁裸 ID）、`form`（sections 分组：基本信息 / 口径 / 金额 / 状态）、`detail`（facets 关联：计划→费率/保额/选项；参保→家属/缴费） |
| T2.3 | `skip_auto_menu: true` + `category_config.auto_menu: false` + skip 理由注释（6 个配置对象） |
| T2.4 | `display_name_field` 逐对象定（**不是**全 `code`）：配置对象 `code`；`enrollment` 用 `employee_name`（需在 YAML 定义投影/派生说明）；`enrollment_dependent` 用 `dependent_id`；`contribution` 用 `payroll_period_id` |
| T2.5 | `transitions`：enrollment / enrollment_window / contribution 三处（D13）；配置对象 `status` 显式声明「无状态机，主数据开关」 |
| T2.6 | `enum_values` 与 T1 的 **17 组**逐一对应；`value_help` 引枚举不写裸列表 |
| T2.7 | 登记三处（M7）：`meta/tests/layering_baseline.json` 的 `prefix_registry`（`benefit` → D10 / L1 / hcm）、`D10.module_patterns += ^benefit_`、`D10.schema_patterns += ^benefit_`；重生成 `tenant_tables_generated.py` |

**验收**：

```
python d:\filework\test.py --file meta/tests/service/schema/test_schema_single_source.py
python d:\filework\test.py --file meta/tests/test_layering_contract.py
```

**出口**：**14 份** YAML 全部加载通过；三态齐全（缺 `detail` 即失败）；枚举三处一致；`prefix_registry` + 域模式命中（G1/G3 绿）；`tenant_tables_generated` 与新表一致。

**执行记录（已完成 2026-12-12，提交 `0ebbda91`）**：

- 14 份 YAML 全部通过 `meta/tools/validate_ui_view_config.py`（438 文件 0 错）与 `test_ui_view_config_schema`（5 passed）；`test_schema_single_source` 绿。
- T2.4 偏差：`benefit_enrollment.display_name_field` 取 **`employee_id`**（非 `employee_name`）——平台既有 `attendance_punch_record` / `attendance_schedule` / `attendance_group_member` 同口径；`employee_name` 是关系投影，YAML `fields` 中不存在会被 discoverer 判 `not defined in fields`。是否需要派生投影字段留待 T10 前端接线时定。
- T2.7 偏差：`prefix_registry` 的 `benefit` 登记**延后到 T3**——`test_layering_contract` 会把「已登记但无顶层模块」判为陈旧登记；本批尚无 `benefit_*_service` 模块。已落 `D10.module_patterns += ^benefit_`、`D10.schema_patterns += ^benefit_`、`layers.L1.module_patterns += ^benefit_`；`tenant_tables_generated.py` 已重生成（+14 行，零外来改动）。
- `test_layering_contract` 当前红：`L4->L3 2>0`、`L3->L4 1>0`，来自**他会话未提交**的 `meta/services/fulfillment_orchestration_service.py` / `shipment_advice_actions.py`，与本批无关。

---

### T3 `benefit_plan_service`（配置 + 组解析）

**文件**：`meta/services/benefit_plan_service.py`、`meta/tests/service/benefit/test_benefit_plan_service.py`

```python
create_group(conn, tenant_id, payload) -> dict
update_group(conn, tenant_id, group_id, payload) -> dict
create_program(conn, tenant_id, payload) -> dict
create_plan(conn, tenant_id, payload) -> dict
create_option(conn, tenant_id, payload) -> dict
link_plan_option(conn, tenant_id, plan_id, option_id, *, is_default=False, sort_order=100) -> dict
resolve_payroll_profile(conn, tenant_id, employment_id, as_of) -> dict      # S7 单点
resolve_group(conn, tenant_id, employee_id, employment_id, as_of) -> dict  # S9 唯一入口
list_group_plans(conn, tenant_id, group_id, as_of) -> list[dict]
```

| 子任务 | 要点 |
|---|---|
| T3.1 | 主数据 CRUD 只走 `meta.core` 通用能力（不手写 INSERT）；`code` 唯一冲突 → `BENEFIT_CODE_DUPLICATE` |
| T3.2 | `resolve_payroll_profile`：`status='ACTIVE'` 且 `effective_from <= as_of`（无 to 或 to >= as_of）；多行覆盖 → `BENEFIT_PAYROLL_PROFILE_AMBIGUOUS`；零行 → `BENEFIT_PAYROLL_PROFILE_MISSING` |
| T3.3 | `resolve_group`：候选 = 覆盖 as_of 的组，撞 `legal_entity_id`（空=全法人，具体法人优先）→ 仍多于 1 个则 `BENEFIT_GROUP_AMBIGUOUS`；**禁止** `limit 1` |
| T3.4 | `list_group_plans`：组 → 计划集只由 `program_id` 关联合成；`plan.program_id` 空 = Plan Not In Program（仅当组无 program 时可见） |

**错误码**：`BENEFIT_GROUP_NOT_FOUND` / `BENEFIT_GROUP_AMBIGUOUS` / `BENEFIT_PLAN_NOT_FOUND` / `BENEFIT_CODE_DUPLICATE` / `BENEFIT_PLAN_OPTION_DUPLICATE` / `BENEFIT_PAYROLL_PROFILE_MISSING` / `BENEFIT_PAYROLL_PROFILE_AMBIGUOUS`

**出口**：≥12 用例；含「两组合法区间重叠 → 歧义」「组无 program → 只见 Plan Not In Program」。

---

### T4 `benefit_eligibility_service`（纯函数 + IO 分离）

**文件**：`meta/services/benefit_eligibility_service.py`、`meta/tests/service/benefit/test_benefit_eligibility_service.py`

```python
build_context(conn, tenant_id, employee_id, employment_id, as_of) -> dict   # 唯一 IO
evaluate_profile(profile, criteria, context) -> dict                         # 纯函数，无 conn
evaluate_plan_eligibility(conn, tenant_id, employee_id, employment_id, plan_id, option_id, as_of) -> dict
evaluate_dependent_eligibility(conn, tenant_id, dependent_id, plan_id, as_of) -> dict
compute_waiting_end(group, start_date) -> date                               # 纯函数
```

| 子任务 | 要点 |
|---|---|
| T4.1 | `build_context` 取：`employment_type` / `job_grade` / `legal_entity_id` / `service_start_date` / `birth_date` / `currency_id` / `pay_frequency` / `social_insurance_city_id` / `base_amount`；**派生因子即时算**（AGE / SERVICE_YEARS / BASE_AMOUNT）不落库 |
| T4.2 | `evaluate_profile`：`combine_logic=ALL/ANY`，逐行 `operator` 匹配，`is_negated` 取反；`BETWEEN` 用 `value_number..value_to`；`IN` 用 `value_text` 逗号分隔并 `strip` |
| T4.3 | 等待期：`compute_waiting_end` 按 `waiting_unit` + `waiting_start_rule`（`HIRE_DATE` / `PERIOD_START` / `FIRST_OF_MONTH`）算出起保日；**不参与资格打分**（S8） |
| T4.4 | 静态断言：模块内 `evaluate_profile` 不得出现 `conn` / `_query` / `cursor` |

**错误码**：`BENEFIT_ELIGIBILITY_PROFILE_NOT_FOUND` / `BENEFIT_DEPENDENT_NOT_ELIGIBLE` / `BENEFIT_ELIGIBILITY_FIELD_INVALID`

**出口**：≥15 用例（ALL/ANY、否定、BETWEEN、IN、派生因子、等待期三口径）；纯函数可无 DB 单测。

---

### T5 `benefit_rate_service`（金额 + 保额 + 取整）

**文件**：`meta/services/benefit_rate_service.py`、`meta/tests/service/benefit/test_benefit_rate_service.py`

```python
round_amount(value, mode, unit) -> Decimal                 # 复用 rounding_mode，单点
compute_coverage(coverage_rule, base_amount, pay_basis) -> Decimal
compute_amount(rate, coverage, base_amount, pay_basis) -> dict   # {employee, employer, currency?}
calculate(conn, tenant_id, plan_id, option_id, employee_id, employment_id, as_of) -> dict
```

| 子任务 | 要点 |
|---|---|
| T5.1 | `calc_method`：`FLAT` 用 `flat_amount`；`PERCENT_OF_SALARY` = `base_amount × percent_rate`；`COMPOSITE` = 两者之和；`MANUAL` 必须由调用方传金额，否则 `BENEFIT_RATE_MANUAL_AMOUNT_REQUIRED` |
| T5.2 | `coverage_basis`：`FLAT` / `MULTIPLE_OF_SALARY` / `MANUAL`；`min_amount` / `max_amount` 夹取 |
| T5.3 | 取整在**最后一步**且只调 `round_amount`；`HALF_UP` 用 `ROUND_HALF_UP`，禁用 `round()` 内置 |
| T5.4 | 雇主份额 `employer_share_percent`（0–100）：`employer = 金额 × pct`，`employee = 金额 − employer`；**先取整总额再拆分**，保证 EE+ER == 总额 |
| T5.5 | 费率/保额缺失按 `effective_from/to` 区间取唯一行；多行重叠 → `BENEFIT_RATE_AMBIGUOUS` / `BENEFIT_COVERAGE_RULE_AMBIGUOUS` |
| T5.6 | 不再做部分期折算（A12）；不在本服务写任何行 |

**错误码**：`BENEFIT_RATE_NOT_FOUND` / `BENEFIT_RATE_AMBIGUOUS` / `BENEFIT_COVERAGE_RULE_NOT_FOUND` / `BENEFIT_RATE_MANUAL_AMOUNT_REQUIRED` / `BENEFIT_ROUNDING_INVALID`

**出口**：≥15 用例（四种 calc_method、三种 coverage_basis、min/max、EE+ER 拆分不加总误差、取整边界 0.005）。

---

### T6 `benefit_enrollment_service`（参保状态机 + 快照）

**文件**：`meta/services/benefit_enrollment_service.py`、`meta/tests/service/benefit/test_benefit_enrollment_service.py`

```python
create_draft(conn, tenant_id, payload) -> dict
submit(conn, tenant_id, enrollment_id) -> dict
approve(conn, tenant_id, enrollment_id) -> dict
reject(conn, tenant_id, enrollment_id, reason) -> dict
activate(conn, tenant_id, enrollment_id) -> dict      # 冻结 calc_snapshot_json
terminate(conn, tenant_id, enrollment_id, effective_to, reason) -> dict
cancel(conn, tenant_id, enrollment_id, reason) -> dict
waive(conn, tenant_id, enrollment_id, reason) -> dict
add_dependent(conn, tenant_id, enrollment_id, dependent_id) -> dict
remove_dependent(conn, tenant_id, enrollment_id, dependent_id, coverage_to) -> dict
list_by_employee(conn, tenant_id, employee_id, as_of=None) -> list[dict]
```

| 子任务 | 要点 |
|---|---|
| T6.1 | 状态迁移**一律** `apply_state`（照 `payroll_period_service._apply`）；服务不直接写 `status` |
| T6.2 | `create_draft` 前置：`resolve_group`（歧义即失败）→ `evaluate_plan_eligibility` → 窗口校验（`window_id` 非空时 `status='OPEN'` 且在 `starts_at..ends_at` 内且 `allow_changes` 允许） |
| T6.3 | 区间重叠：同 `employee_id + plan_id + option_id` 与既有非 `CANCELLED/ENDED` 行区间相交 → `BENEFIT_ENROLLMENT_OVERLAP`；一人一组再校验 `resolve_group` 结果与既有 ACTIVE 参保组一致 |
| T6.4 | `activate`：调 `benefit_rate_service.calculate` → 写 `coverage_amount` / `employee_contribution` / `employer_contribution` / `currency_id` / `calc_snapshot_json`（含 `pay_basis`、`base_amount`、`rate_method`、`rate_value`、`coverage_basis`、`multiple`、`rounding`、`amounts`）|
| T6.5 | 幂等：`ux_benefit_enrollment_employee_plan_option_from` 冲突 → `BENEFIT_ENROLLMENT_DUPLICATE` |
| T6.6 | `waive` 为终态，**不产生**缴费；`AUTO_ENROLL` 只体现在 `source`，不新增状态（D6 修正） |
| T6.7 | 家属：只存 `dependent_id` FK，不复制 PII；`evaluate_dependent_eligibility` 失败 → `BENEFIT_DEPENDENT_NOT_ELIGIBLE`；读取 PII 由 `dependent:decrypt` 把关 |

**错误码**：`BENEFIT_ENROLLMENT_NOT_FOUND` / `BENEFIT_ENROLLMENT_STATE_INVALID` / `BENEFIT_ENROLLMENT_OVERLAP` / `BENEFIT_ENROLLMENT_DUPLICATE` / `BENEFIT_WINDOW_CLOSED` / `BENEFIT_GROUP_AMBIGUOUS` / `BENEFIT_DEPENDENT_NOT_ELIGIBLE` / `BENEFIT_ELIGIBILITY_FAILED`

**出口**：≥18 用例（7 条合法迁移 + 5 条非法迁移、重叠、窗口关闭、快照冻结后改费率不改历史、waive 无缴费）。

---

### T7 `benefit_contribution_service`（缴费生成 → 薪资镜像）

**文件**：`meta/services/benefit_contribution_service.py`、`meta/tests/service/benefit/test_benefit_contribution_service.py`

```python
generate_for_period(conn, tenant_id, payroll_period_id, batch_id=None) -> dict
void(conn, tenant_id, contribution_id, reason) -> dict
list_by_period(conn, tenant_id, payroll_period_id) -> list[dict]
```

| 子任务 | 要点 |
|---|---|
| T7.1 | 门禁：`payroll_period.status != 'OPEN'` → `BENEFIT_PERIOD_NOT_OPEN`（LOCKED/EXPORTED/CLOSED 全拒） |
| T7.2 | 取数：`benefit_enrollments.status='ACTIVE'` 且区间覆盖周期首日；`WAIVED/ENDED/CANCELLED` 不生成 |
| T7.3 | 金额：**读参保快照**（不重算），写 `benefit_contributions`（`PENDING`），`ux_benefit_contribution_enrollment_period` 冲突 → `BENEFIT_CONTRIBUTION_DUPLICATE` |
| T7.4 | 镜像：每行调 `add_payroll_line(conn, tenant_id, batch_id, employee_id, item_code=plan.contribution_item_code, quantity=1, unit='EACH', amount=..., source_type='BENEFIT', source_id=contribution_id)`；重复 → `DUPLICATE_PAYROLL_LINE` 映射为 `BENEFIT_CONTRIBUTION_DUPLICATE` |
| T7.5 | 雇主成本：`BENEFIT_ER_COST` 行金额为 `employer_amount`；`BENEFIT_TAX_QUALIFIED` 仅当计划 `is_tax_qualified`（P0 用 `contribution_item_code` 表达，不新增列） |
| T7.6 | `void`：`apply_state`（`PENDING/POSTED → VOID`），同一事务内删除该贡献已写的薪资输入行（P0 不写反向行） |
| T7.7 | 不在本服务结算补差/拖欠（A12）；`arrears` 只留字段位（P2） |

**错误码**：`BENEFIT_PERIOD_NOT_OPEN` / `BENEFIT_CONTRIBUTION_DUPLICATE` / `BENEFIT_CONTRIBUTION_STATE_INVALID` / `BENEFIT_CONTRIBUTION_NOT_FOUND` / `BENEFIT_ENROLLMENT_NOT_ACTIVE`

**出口**：≥14 用例（非 OPEN 四态、幂等重跑、VOID 冲销、WAIVED 不出行、多计划同员工多行）。

---

### T8 B1 接线（`is_pre_tax` 种子 + 导出兼容）

**文件**：`meta/migrations/v545__hcm_benefits_p0.py`（种子段）、`meta/services/payroll_item_service.py`、`meta/tests/service/payroll/test_payroll_item_service.py`

| 子任务 | 要点 |
|---|---|
| T8.1 | 种子：每租户 4 个福利工资项（`category` 取 `payroll_item_category` 既有值：员工扣款 `DEDUCTION`、雇主成本 `EMPLOYER_COST`），`is_pre_tax` 仅 `BENEFIT_EE_PRE_TAX=1`；**幂等**（exists 判断或 `ON CONFLICT DO NOTHING`） |
| T8.2 | `ITEM_CODES` 与 YAML 枚举集合相等断言（B1 D4 范式）：13 旧 + 4 新 = 17 |
| T8.3 | `is_pre_tax` 与 `BENEFIT_EE_PRE_TAX` 一致性断言（S10）：`is_pre_tax=1` 的行集合 == `{BENEFIT_EE_PRE_TAX}`；其余福利项为 0 |
| T8.4 | 导出：`add_payroll_line` 的 `source_type` 白名单加 `BENEFIT`；`build_payroll_export_payload` **不改**（17 键不动）；跑既有导出与字典用例确认零回归 |

**验收**：

```
python d:\filework\test.py --file meta/tests/service/payroll/test_payroll_item_service.py
python d:\filework\test.py --file meta/tests/service/attendance/test_attendance_payroll_export_service.py
```

**出口**：B1 既有用例全绿；新增 4 用例（17 值集合、种子幂等、税前一致性、`BENEFIT` 来源行可导出）。

---

### T9 菜单 / 权限迁移 v546

**文件**：`meta/migrations/v546__hcm_benefit_menu.py`、`meta/tests/migrations/test_v546_hcm_benefit_menu.py`

| 子任务 | 要点（Q5=A 时） |
|---|---|
| T9.1 | 父菜单 `benefit-workbench`（「福利工作台」）+ 子页签：计划配置 / 资格 / 费率与保额 / 开放窗口 / 参保记录 |
| T9.2 | 独立菜单：`benefit-enrollment`（参保）；缴费建议 `skip_auto_menu: true` 收进薪资批次页（Q5=A） |
| T9.3 | `menu_permissions` 绑 `benefit_plan:*` / `benefit_enrollment:*` / `benefit_contribution:read`；`tenant_menu` 每租户播一份 |
| T9.4 | 断言：无孤儿 `menu_permissions`（引用不存在的 menu）；6 个配置对象无自动菜单行 |

**出口**：迁移测试覆盖菜单树层数、权限绑定、幂等重跑；`test_schema_single_source` 仍绿（菜单不入 schema）。

---

### T10 前端（工作台配置页 + 参保自助）

**文件**：`web/src/views/benefit/*`（按现有 HCM 页面目录惯例落位）、`web/src/router/*`

| 子任务 | 要点 |
|---|---|
| T10.1 | 工作台 5 页签：计划（含选项绑定）、资格（profile + 条件行可编辑）、费率/保额（同一页两 tab）、窗口、参保查询 |
| T10.2 | 参保自助：员工可见「仅符合资格的计划」（调 `evaluate_plan_eligibility` 批量，**不逐个 N+1**）、家属选择、提交 / 放弃（WAIVED） |
| T10.3 | 错误码中文化：至少覆盖 `BENEFIT_GROUP_AMBIGUOUS` / `BENEFIT_ENROLLMENT_OVERLAP` / `BENEFIT_PERIOD_NOT_OPEN` / `BENEFIT_WINDOW_CLOSED` |
| T10.4 | 冒烟用 Playwright CLI（**禁** MCP 浏览器工具）：登录 → 建组 → 建计划 → 配费率 → 参保 → 缴费生成 |

**出口**：5 页签可操作；参保只展示符合资格项；冒烟截图存档。

---

### T11 端到端串行用例

**文件**：`meta/tests/integration/test_benefit_p0_flow.py`

链路（单事务串行，断言每步状态）：

1. 建组（`BASE_SALARY`，等待期 30 天）→ 2. 建 program / plan / option → 3. 绑费率（`COMPOSITE`：500 + 1.5%，ER 60%）→ 4. 保额（`MULTIPLE_OF_SALARY=2`，min 50k）→ 5. 资格 profile（`EMPLOYMENT_TYPE=REGULAR` AND `SERVICE_YEARS>=1`）→ 6. 建 `OPEN` 周期 → 7. 员工参保（DRAFT→SUBMITTED→APPROVED→ACTIVE，快照冻结）→ 8. `generate_for_period` → 9. 断言：`benefit_contributions` 1 行 `PENDING` + 输入行 2 行（EE 税前 / ER 成本）且 `source_type='BENEFIT'` → 10. 周期 `lock` → 重跑 `generate_for_period` 报 `BENEFIT_PERIOD_NOT_OPEN` → 11. 改费率后重新读参保，金额**不变**（快照）→ 12. `void` 冲销 → 输入行消失。

**验收**：`python d:\filework\test.py --file meta/tests/integration/test_benefit_p0_flow.py`

**出口**：一条用例内 12 步全绿；金额断言精确到分。

---

### T12 文档回填

| 子任务 | 内容 |
|---|---|
| T12.1 | spec `spec-hcm-benefits-b5-2026-12-12.md`：补齐上游链接（decision / tasks）、§6 T1–T10 勾选状态、口径修正（S1 / S4 / S6 / M3） |
| T12.2 | `roadmap-hcm-2026-12-10.md` B5 行状态 → 已落码并链接 tasks |
| T12.3 | `docs/specs/INDEX.md`：**暂不重新生成**（含他人未提交文档）；待他人提交后再跑索引脚本 |
| T12.4 | 如有决策偏差（Q1–Q5 最终选项与建议不同），在 decision 文档 §5 记录实际裁定 |

**出口**：文档链接可达（`Glob` 验证文件存在）；spec 无「待扩」自述残留（除 Q 项已定稿）。

**执行记录（已完成 2026-12-12，提交 `aa62fc52`）**：

- T12.1 spec §6 新增「状态（2026-12-12）」列，T1–T10 逐行标注 ✅ + commit hash。
- T12.2 roadmap B5 行状态改「P0 已落码（2026-12-12），迁移 v545 / v546 / v547」，并追加回填段（范围口径 + 三文档互链）。
- T12.3 `INDEX.md` 按约定**未重新生成**（工作区与他人未提交文档并存）。
- T12.4 decision §5 新增 **5.1 实施偏差与实裁定 D1–D11**：D1 CHECK 重建改调平台助手、D2 参保 `display_name_field` 取 `employee_id`、D3 `prefix_registry` 延后 T3、D4 缴费 COMPOSITE=AMOUNT/quantity=1/POSTED、D5 撞唯一显式报错、D6 菜单迁移不写 `tenant_menu`、D7 v547 补 2 个动作码、D8 参保菜单只读、D9 自助页入口、**D10 `/api/v1/self/*` 被 v1 日落中间件 410（既有缺陷，已补白名单）**、D11 无生效组返回 200 空清单 + `notice`。
- 收尾复跑：`test_benefit_p0_flow` 1 passed、`test_benefit_self_service` 11 passed；`test_v545` / `v546` / `v547` 与 B1 相关用例本会话此前均已绿。

---

## 3. 错误码总表

| 服务 | 错误码 |
|---|---|
| plan | `BENEFIT_GROUP_NOT_FOUND` `BENEFIT_GROUP_AMBIGUOUS` `BENEFIT_PLAN_NOT_FOUND` `BENEFIT_CODE_DUPLICATE` `BENEFIT_PLAN_OPTION_DUPLICATE` `BENEFIT_PAYROLL_PROFILE_MISSING` `BENEFIT_PAYROLL_PROFILE_AMBIGUOUS` |
| eligibility | `BENEFIT_ELIGIBILITY_PROFILE_NOT_FOUND` `BENEFIT_ELIGIBILITY_FIELD_INVALID` `BENEFIT_DEPENDENT_NOT_ELIGIBLE` |
| rate | `BENEFIT_RATE_NOT_FOUND` `BENEFIT_RATE_AMBIGUOUS` `BENEFIT_COVERAGE_RULE_NOT_FOUND` `BENEFIT_COVERAGE_RULE_AMBIGUOUS` `BENEFIT_RATE_MANUAL_AMOUNT_REQUIRED` `BENEFIT_ROUNDING_INVALID` |
| enrollment | `BENEFIT_ENROLLMENT_NOT_FOUND` `BENEFIT_ENROLLMENT_STATE_INVALID` `BENEFIT_ENROLLMENT_OVERLAP` `BENEFIT_ENROLLMENT_DUPLICATE` `BENEFIT_WINDOW_CLOSED` `BENEFIT_ELIGIBILITY_FAILED` |
| contribution | `BENEFIT_PERIOD_NOT_OPEN` `BENEFIT_CONTRIBUTION_DUPLICATE` `BENEFIT_CONTRIBUTION_STATE_INVALID` `BENEFIT_CONTRIBUTION_NOT_FOUND` `BENEFIT_ENROLLMENT_NOT_ACTIVE` |

复用 B1 既有：`DUPLICATE_PAYROLL_LINE`（映射为 `BENEFIT_CONTRIBUTION_DUPLICATE`）、`PAYROLL_PERIOD_LOCKED`（福利侧统一用 `BENEFIT_PERIOD_NOT_OPEN`）。

---

## 4. 测试文件清单

| 任务 | 文件 | 预估用例 |
|---|---|---|
| T1 | `meta/tests/migrations/test_v545_hcm_benefits_p0.py` | 8 |
| T2 | `meta/tests/service/schema/test_benefit_metadata.py`（三态/枚举/`display_name_field`） | 6 |
| T3 | `meta/tests/service/benefit/test_benefit_plan_service.py` | 12 |
| T4 | `meta/tests/service/benefit/test_benefit_eligibility_service.py` | 15 |
| T5 | `meta/tests/service/benefit/test_benefit_rate_service.py` | 15 |
| T6 | `meta/tests/service/benefit/test_benefit_enrollment_service.py` | 18 |
| T7 | `meta/tests/service/benefit/test_benefit_contribution_service.py` | 14 |
| T8 | `meta/tests/service/payroll/test_payroll_item_service.py`（追加）；导出回归跑 `meta/tests/service/attendance/test_attendance_payroll_export_service.py` | +4 |
| T9 | `meta/tests/migrations/test_v546_hcm_benefit_menu.py` | 4 |
| T11 | `meta/tests/integration/test_benefit_p0_flow.py` | 1（12 步） |

> 新增目录 `meta/tests/service/benefit/` 与同层 `payroll/` 保持一致（该层无 `__init__.py`，无需补）。

---

## 5. 风险与规避

| # | 风险 | 规避 |
|---|---|---|
| R1 | `item_code` CHECK 重建丢行 | `INSERT SELECT` 后断言行数；单事务；禁用并发写（测试串行） |
| R2 | 迁移号被抢（v545/v546） | T1 动笔前 `Glob meta/migrations/v5*` 再确认；被占整体顺延 |
| R3 | 枚举裸名撞名 | S6 前缀强制 + `test_schema_single_source` 断言 |
| R4 | 参保列表 `display_name_field` 空白 | T2.4 逐对象指定 + T2 出口元数据断言 |
| R5 | 快照被重算覆盖（改费率影响历史） | T6.4 只在 `activate` 写快照；T7.3 只读快照；T11 第 11 步反证 |
| R6 | Q1/Q2 拖到 T1 后 | **已关闭**：T0 已于 2026-12-12 拍板（A/A/A/B/A）→ T1 按 14 表落码 |