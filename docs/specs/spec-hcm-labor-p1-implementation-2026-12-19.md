# HCM 劳动力主数据 P1 实现规格（T07 / T08）

> 版本：v1.0 · 2026-12-19
> 上游：[HCM 劳动力主数据规格 §9.4](spec-hcm-labor-master-data-2026-12-19.md)（T07/T08 对象合同）
> 迁移：`v623__hcm_labor_master_data_p1.py`
> 范围：T07 假期资格 Profile 与计划分型；T08 时间录入码与成本维度。T09 仅登记方向，不建表。

## 1. 共同约束

1. YAML 先行：新对象/字段/枚举先落 `meta/schemas/*.yaml`，再 `sync_schema --generate`（SQLite + PG）。
2. 迁移只做旧库建表/ALTER/枚举/菜单/权限/默认授权；表/字段/枚举不在迁移另立第二定义。
3. 原生 SQL 一律带 `tenant_id`；迁移幂等（表/列/菜单/权限/授权/枚举按业务键判重），提供 `verify` / `rollback`。
4. 不改 v491/v622 已执行迁移；不新建第二套站点/日历/审批策略/薪资项表。
5. 测试唯一入口 `python d:\filework\test.py --file ...`（worktree 内走 `scripts/test_entry.py --root ...`）。

## 2. T07 假期资格 Profile 与计划分型

### 2.1 新对象 `absence_eligibility_profile`

- 表 `absence_eligibility_profiles`，`tenancy: tenant`（默认），`aspects: [audit_aspect]`，`org_scope: direct`。
- 字段：`code`（租户内唯一，`^[A-Z][A-Z0-9_]*$`，≤40）、`name`（≤128）、`org_id`（可空，组织范围）、
  `min_service_days`/`max_service_days`（integer，可空，司龄天数上下限）、
  `min_weekly_hours`/`max_weekly_hours`（decimal(8,2)，可空，周工时上下限）、
  `gender_limit`（复用 `absence_gender_limit`，默认 `ANY`）、`effective_from`/`effective_to`（date，NULL=不限）、
  `status`（复用 `active_status`，默认 `active`）、`created_at`/`updated_at`。
- 校验：`effective_to >= effective_from`、`max_service_days >= min_service_days`、`max_weekly_hours >= min_weekly_hours`。
- UI 三态齐全；YAML 只声明 `ui_view_config.skip_auto_menu: true`（与 v501 HCM 菜单一致，不写 `ui_view_config.menu`，
  否则 init 脚本 `_apply_yaml_menu_declarations` 因 system_menus 无该条目而启动报错）。
  菜单 `att-absence-eligibility-profile-list`（label 假期资格条件，route `/time-attendance/absence-eligibility-profiles`，
  parent `time-attendance`，sort_order 60）由 v623 迁移写入 `menus`/`menu_permissions`，并登记 `MIGRATION_OWNED_MENUS`；
  权限 `absence_eligibility_profile:read/create/update/delete`。

### 2.2 `absence_plan` 扩展

- 新增 `plan_kind`（默认 `STANDARD`；枚举组 `absence_plan_kind`：`STANDARD/QUALIFICATION/DONATION/COMPENSATORY`）。
- 新增 `eligibility_profile_id`（integer 可空，`value_help` bo `absence_eligibility_profile`；
  `validations.exists_in` 指向本租户 `status=active` 行）。
- 新增 `accrual_term`（默认 `CALENDAR_YEAR`；枚举组 `absence_accrual_term`：`CALENDAR_YEAR/ANNIVERSARY/PLAN_YEAR/FIXED`）
  与 `plan_year_start_month`（integer 1–12，可空）。
- `eligibility_scope` 标为 deprecated：仅保留列与服务兜底读取；UI 隐藏/只读，form/detail 不再展示；
  清理旧列另开迁移，本版不做双写。

### 2.3 服务 `absence_eligibility_service.py`

- `load_profile(conn, tenant_id, profile_id)`：查本租户行，不存在抛 `ABSENCE_ELIGIBILITY_PROFILE_NOT_FOUND`。
- `load_employee_facts(conn, tenant_id, employee_id, as_of)`：员工 `hire_date/work_start_date/org_id` +
  生效任职 `org_unit_id`/`fte`（`assignment` 表不存在时仅用员工主表）。
- `evaluate_profile(profile, employee_facts, as_of) -> {eligible, reasons}`：
  - 状态非 active → `PROFILE_INACTIVE`；不在生效区间 → `PROFILE_NOT_EFFECTIVE`；
  - `org_id` 非空：员工 `org_id` 或生效任职组织均不匹配 → `OUT_OF_ORG`；
  - 司龄以 `hire_date`（缺失回落 `work_start_date`）至 `as_of` 天数；缺失日期 → `SERVICE_DATE_UNKNOWN`；
    低于/高于上下限 → `SERVICE_DAYS_BELOW_MIN` / `SERVICE_DAYS_ABOVE_MAX`；
  - 周工时 = 生效主任职（无主任职取首个生效任职）`fte × 40`；`fte` 缺失 → `WEEKLY_HOURS_UNKNOWN`；
    v1 固定常量 40h/FTE，独立工时来源落地后替换；
  - `gender_limit != ANY`：员工主数据暂无性别字段（person_profile 一期收缩）→ fail-closed `GENDER_UNKNOWN`。
- `evaluate_eligibility(conn, tenant_id, profile_id, employee_id, as_of_date=None)`：组合上述两步，
  返回 `{employee_id, profile_id, as_of, eligible, reasons, profile}`。
- `evaluate_plan_eligibility(conn, tenant_id, plan_id, employee_id, work_date=None, absence_type_id=None, unit=None)`：
  - 计划不存在 → `ABSENCE_PLAN_NOT_FOUND`；
  - 传入 `absence_type_id` 与计划不一致 → `ABSENCE_PLAN_TYPE_MISMATCH`；
  - 传入 `unit` 与计划所属假别 `absence_types.unit` 不一致 → `ABSENCE_UNIT_MISMATCH`；
  - 计划不在生效区间 → `eligible=false`, `reasons=['PLAN_NOT_EFFECTIVE']`；
  - 优先 `eligibility_profile_id`（`source=PROFILE`）；未设置时回落 `eligibility_scope`（`source=LEGACY_SCOPE`）；
    都为空则全员适用（`source=NONE`）。

### 2.4 接线

- `attendance_approval_service._validate_reason`（提交 `pre_check`）：额外读取 `plan_id/employee_id/unit`，
  `plan_id` 非空时调用 `evaluate_plan_eligibility`，不满足抛 `ABSENCE_ELIGIBILITY_REJECTED: ...`；
  计划类型/单位不一致抛对应错误码（与审批通过时 `ABSENCE_UNIT_MISMATCH` 口径一致）。
- `absence_accrual_service._load_plans` 增加 `eligibility_profile_id`；`run_accrual` 对设置了 profile 的计划调用
  同一评估函数，不满足时 skip（`reason=OUT_OF_SCOPE` + `eligibility_reasons`）；未设置 profile 时保持
  `eligibility_scope` 原逻辑。结转/到期不重复做资格过滤（沿用既有台账归属）。

### 2.5 验收

- 新对象 CRUD/校验/菜单/权限：菜单与权限行存在且管理员默认授权，`MIGRATION_OWNED_MENUS` 含新 code；
- profile 正/负向：状态、有效期、组织、司龄上下限、周工时上下限、性别 fail-closed；
- 计划写入：`eligibility_profile_id` 指向不存在/非 active → exists_in 拒绝；计划类型/单位不一致 → 提交拒绝；
- 请假提交：不满足资格被拒（`ABSENCE_ELIGIBILITY_REJECTED`）；存量 `plan_id=NULL` 与 `eligibility_scope` 计划零回归；
- 应计作业：profile 不满足者跳过，满足者正常发放；无 profile 的存量计划行为不变。

## 3. T08 时间录入码与成本维度

### 3.1 新对象 `time_entry_code`

- 表 `time_entry_codes`，字段：`code`（租户内唯一）、`name`、`category`（枚举 `time_entry_category`：`WORK/OVERTIME/ABSENCE/MANUAL`）、
  `unit`（枚举 `time_entry_unit`：`DAY/HOUR/MINUTE`）、`status`（复用 `active_status`，默认 `active`）、
  `effective_from`/`effective_to`、`org_id`、`created_at`/`updated_at`。
- 校验：`effective_to >= effective_from`。
- UI 三态；菜单 `att-time-entry-code-list`（label 时间录入码，route `/time-attendance/time-entry-codes`，
  parent `time-attendance`，sort_order 220）由 v623 迁移写入并登记 `MIGRATION_OWNED_MENUS`，YAML 只保留 `skip_auto_menu: true`；
  权限 `time_entry_code:read/create/update/delete`。

### 3.2 `attendance_payroll_input_line` 扩展与导出透传

- 新增字段 `time_entry_code_id`（integer 可空，`value_help` bo `time_entry_code`）、
  `project_id`（integer 可空，`value_help` bo `project`）；UI 新增「维度」分组，form/detail 同步展示。
- `attendance_payroll_export_service`：
  - `add_payroll_line` 增加可选参数 `time_entry_code_id` / `project_id` 并落列（默认 NULL）；
  - `LINE_DTO_KEYS` 末尾追加 `time_entry_code_id`、`project_id`，导出报文与导出方案白名单自动派生；
  - 现有 build 逻辑不自动填维度，保持 NULL（由调用方/后续维度接入传入）。

### 3.3 迁移 v623

- 新建 `absence_eligibility_profiles`、`time_entry_codes`（`IF NOT EXISTS` + 索引）；
- ALTER：`absence_plans` 增加 `plan_kind/eligibility_profile_id/accrual_term/plan_year_start_month`；
  `attendance_payroll_input_lines` 增加 `time_entry_code_id/project_id`；
- 枚举组 4 个：`absence_plan_kind`、`absence_accrual_term`、`time_entry_category`、`time_entry_unit`；
- 2 个菜单 + 权限码 + 管理员默认授权（按 `permission_sets.code='admin'`，查不到输出告警）；
- 不预置业务数据（不播种 profile / time_entry_code 行）。

### 3.4 验收

- 迁移幂等、verify 通过、表/列/枚举/菜单/权限/授权齐全；
- `add_payroll_line` 透传两个维度字段；未传时导出 DTO 两键为 `None`；导出方案白名单与 `LINE_DTO_KEYS` 集合相等（既有测试保持通过）。

## 4. 合并前补充校验（2026-12-19）

- **菜单声明修正**：v622/v623 的 5 个菜单（`att-absence-reason-list`、`att-piece-rate-rule-list`、
  `att-piece-rate-record-list`、`att-absence-eligibility-profile-list`、`att-time-entry-code-list`）统一按 v501 口径：
  YAML 仅 `skip_auto_menu: true`，菜单展示字段由迁移 `MENUS` + `ensure_menu(group_code='time-attendance')` 落库，
  并登记 `MIGRATION_OWNED_MENUS`。修正前 YAML 的 `ui_view_config.menu` 会让 `init_menu_permissions`
  的 `_apply_yaml_menu_declarations` 在 `create_app()` 抛 ValueError（启动失败）。
- **表/列探测走 SSOT**：`absence_eligibility_service`、`attendance_group_service`、`attendance_payroll_export_service`
  改用 `meta.core.repository_support.column_exists`，移除自写 `PRAGMA table_info`（PRAGMA 棘轮不再含我方文件）。
- **租户护栏账本**：新增 2 张租户表使 `TENANT_SCOPED_TABLES` 指纹变化，已更新
  `meta/tests/service/tenant/tenant_raw_sql_baseline.json` 的指纹并追加 business / meta_other 两条 rebaseline 记录
  （新增 raw SQL 均带 `tenant_id`，基线数值不变）。
- **补充验证**：P0/P1 受影响 8 个测试文件 204 passed；`test_tenant_scope_fingerprint_matches_ledger` passed；
  `test_bo_api_value_help_guard.py` 7 passed（启动路径恢复）；`test_permission_single_source.py`、
  `test_hcm_menu_coverage.py`、`test_schema_migration_drift.py` 通过；`test_ui_view_config_schema.py` 仅剩存量
  `decision_variant.yaml` 失败；分层/状态写/投影写/PRAGMA/租户路径等棘轮失败均为既有存量，未由本轮引入。
