# HCM 劳动力主数据规格（盘点 · 对标差距 · 单一事实审视）

> 版本：v1.2 · 2026-12-19
> 状态：P0 已实现（§9.6 验收记录；§8 元数据模型驱动审视；§9 实现方案细化）
> 性质：主数据目录、实库取证、对标差距、SSOT 审视与实现方案；不替代既有业务规格。
> 变更：v1.1 追加 §8 元数据模型驱动审视与 §9 实现方案细化；复核代码后修正 SS-01/02/03/04/06/09（见 §7.3/§8.2）。
> 上游：
> - [HCM 后续模块路线图](roadmap-hcm-2026-12-10.md)（Phase A/B/C 与约束 C6/C7）
> - [HCM 考勤与假勤实施规格](spec-hcm-attendance-leave-2026-12-10.md)（对象定义、§11 单一事实、§12 元数据驱动）
> - [HCM 考勤/假期 Phase A 遗留项规格](spec-hcm-attendance-residuals-2026-12-11.md)（R1 请假原因字典）
> - [HCM 计件规格](spec-hcm-piece-rate-2026-12-11.md)
> - [HCM 薪酬输入规格](spec-hcm-payroll-b1-2026-12-12.md)（§10 单一事实）
> - [Workday 劳动力研究](research-workday-workforce-management-2026-12-05.md) / [Oracle Fusion 劳动力研究](research-fusion-workforce-management-2026-12-05.md) / [SAP 劳动力研究](research-sap-workforce-management-2026-12-05.md)
> - [业务对象关系元模型（单一事实规范）](spec-bo-relation-metamodel-single-fact-2026-11-12.md)
> - [HCM 合规子域](spec-hcm-compliance-subdomain-2026-12-09.md)（单一事实 / 日期权威 / 状态派生口径）
> 数据快照：主库 `meta/architecture.db` 只读盘点，2026-12-19；`schema_migrations` 最新记录 `v574`（2026-12-15）。
> 范围：HCM 劳动力模块（考勤、排班、假勤、计件/薪资关系）相关主数据；不含 Phase B/C 人才模块、不含相邻的项目成本/外部结算/WMS 效率域。

---

## 0. 结论先行

1. **模型覆盖广、运行数据薄**：Phase A 已落码的主数据对象（考勤组、成员、轮班模式、打卡规则、工时制度、假别、假期方案、应计规则、计件规则、员工薪资关系）在 `meta/schemas/*.yaml` 均有定义，但当前主库仅有基线种子：工时制度 1、打卡规则 1、假别 8、假期方案 8、应计规则 1；考勤组/成员/轮班模式/班次/工作中心/请假原因/计件规则/员工薪资关系均为 0。
2. **链路未实例化**：当前主库仅有 1 名演示员工且 `location_id=NULL`，岗位 21 条 `location_id=NULL`，位置 5 条坐标为空；现有种子无法端到端跑通“员工 → 考勤组 → 排班 → 打卡 → 日结果”。
3. **主要缺口集中在 5 类**：① 初始化数据与生效日期口径；② 菜单/权限可达性；③ 审批策略裸整数引用；④ 地点/围栏与考勤未接线；⑤ 对标基准中的模型对象缺口（资格 Profile、计划分型、时间录入码/成本维度、计算规则对象化、排班需求与技能资质）。
4. **P0/P1/P2 只是差距依赖排序**：不是 roadmap Phase 划分，也不是实施分包/排期；排期真源是 roadmap 与对应任务规格（见 §6、§7.2）。
5. **单一事实审视结论**：既有规格已裁定 16 条考勤口径与 9 条薪酬口径，本规格全部沿用；本次登记 `SS-01`–`SS-12`（复核后：SS-04/06/09/10 已收敛或已实现，SS-01 已有 B1 守卫，剩余为待裁定/目标项）。元数据模型驱动审视见 §8，实现方案见 §9。

---

## 1. 范围与判定口径

### 1.1 范围

| 分层 | 对象（表） | 说明 |
|---|---|---|
| 共享基础主数据 | `employee`（`employees`）、`person_profile`、`org`（`orgs`）、`org_unit`、`org_legal_entity`、`position`、`job_family`、`job_grade`、`location`、`calendar` / `calendar_day`、`shift`、`resource_group`（`group_kind=work_center`） | 被 HCM 劳动力及其他域共同引用；字段/唯一键真源在 `meta/schemas/*.yaml` |
| 考勤与排班配置 | `attendance_work_time_system`、`attendance_punch_rule`、`attendance_group`、`attendance_group_member`、`attendance_shift_pattern`、`employee_shift_assignment` | 考勤规则容器、人员范围、轮班与班次指派 |
| 假期配置 | `absence_type`、`absence_reason`、`absence_plan`、`absence_accrual_rule` | 假别政策、原因字典、额度账户、应计规则 |
| 计件/薪资关系 | `piece_rate_rule`、`piece_rate_rule_tier`、`employee_payroll_profile` | 计件单价规则与阶梯、员工薪资关系 |

### 1.2 边界

- **事实/台账不属主数据**：`attendance_schedule`、`attendance_punch_record`、`attendance_daily_result`、`attendance_period_summary`、`attendance_payroll_input(_line)`、`attendance_makeup_request`、`attendance_exception_appeal`、`attendance_shift_swap`、`overtime_request/record`、`comp_time_ledger`、`absence_request(_day)`、`absence_certification`、`absence_ledger`、`piece_rate_record`、`piece_rate_warning` 仅作为主数据的消费方/绑定对象引用。
- **相邻域按既有约束分离**：按 roadmap C6，`time_entry`（项目成本）、`timesheet`（外部结算）、考勤工时（payroll input）三套语义不合并；`resource`、`resource_rate`、`cost_allocation`、`work_definition`、`work_order`、`labor_standard` 等属项目/WMS/效率域，只在 §5 作为基准差距参照，不纳入 HCM 劳动力主数据目录。
- **已由 B1 归属薪资模块的主数据**：`payroll_item`（字典）、`payroll_period`、`payroll_export_profiles` 属薪酬模块（主库已有 `payroll_items` 17 行、`payroll_export_profiles` 5 行），本规格仅引用其边界，不重复定义。

### 1.3 判定口径（沿用单一事实规范 §1.1）

| 判定 | 含义 | 本文档用法 |
|---|---|---|
| 已覆盖 | 声明位存在且被消费 | 只引用，不重复要求 |
| 部分覆盖 | 声明位存在但未接线/仅部分链路消费 | 记为缺口事实 |
| 缺失 | 声明位/数据不存在 | 记为缺口事实 |
| 空转 | 声明位存在但无读取方 | 记为风险/待确认 |

- **现状 ≠ 目标**：§2/§4 只陈述当前声明与主库快照；§5 的基准对象和 §6 的缺口均为“目标/差距”，不得读作现有能力。
- **声明 → 运行可判定**：任何字段/枚举/约束判断均以 `meta/schemas/*.yaml`、枚举种子迁移、服务代码或数据库实况为准；本文档不声称替代它们。

---

## 2. 主数据目录

> 字段完整定义、枚举取值、校验规则、UI 三态以各对象 `meta/schemas/*.yaml` 为唯一真源；下表只列业务键/绑定关系/用途，不复制完整字段表。

### 2.1 共享基础主数据

| 对象（表） | Schema 真源 | 业务键/唯一键 | 绑定/消费关系 | 实库判定（2026-12-19） |
|---|---|---|---|---|
| 员工 `employee`（`employees`） | [employee.yaml](../../meta/schemas/employee.yaml) | `employee_no` | 被考勤组成员、排班、班次指派、请假、薪资关系引用 | 1 行；`location_id=NULL` |
| 自然人 `person_profile` | [person_profile.yaml](../../meta/schemas/person_profile.yaml) | — | 员工、证明/证件 | 1 行 |
| 组织 `org`（`orgs`） | [org.yaml](../../meta/schemas/org.yaml) | 组织编码 | 员工、岗位、工作中心、数据范围 | 180 行 |
| 组织单元 `org_unit` | `org_unit` schema | — | 岗位、考勤组 ORG 范围 | 2 行 |
| 法人实体 `org_legal_entity` | `org_legal_entity` schema | — | 组织/薪资归属 | 2 行 |
| 岗位 `position` | [position.yaml](../../meta/schemas/position.yaml) | `code` | 考勤组 POSITION 范围、员工 | 21 行；`location_id=NULL` |
| 职类/职级 `job_family` / `job_grade` | 对应 schema | `code` | 岗位分类、报表维度 | 0 / 0 行 |
| 位置 `location` | [location.yaml](../../meta/schemas/location.yaml) | 统一树 `parent_id`；`location_type ∈ site/warehouse/zone/bin` | 员工/岗位引用；schema 已含 `latitude` / `longitude` / `geo_precision` / `address_id` / `calendar_id`；**考勤对象当前无 `location_id` 引用** | 5 行（`SITE-SH`、2 仓库、zone、bin）；经纬度全空；仅 `SITE-SH` `calendar_id=4` |
| 日历 `calendar` / 例外日 `calendar_day` | [calendar.yaml](../../meta/schemas/calendar.yaml)、[calendar_day.yaml](../../meta/schemas/calendar_day.yaml) | `calendar.code`；`calendar_day (calendar_id, date)` | 被 `location.calendar_id`、`attendance_group.calendar_id` 引用；日结果/加班倍率按 `day_type`/`ot_rate` 派生 | 3 / 9 行；`CAL-000001/2/3` 演示日历；例外日仅 2027 年 |
| 班次模板 `shift`（`shifts`） | [shift.yaml](../../meta/schemas/shift.yaml) | `code` | 被 `attendance_group.default_shift_id`、`employee_shift_assignment.shift_id`、`pattern_json[].shift_id` 引用 | 0 行；菜单 `shift-list`（`/shifts`）不在 `time-attendance` 分组 |
| 工作中心 `resource_group` | `resource_group` schema | `code`；`group_kind=work_center` | 被 `employee_shift_assignment.resource_group_id` 引用；不与考勤组直接绑定 | 0 行 |

### 2.2 考勤与排班配置

| 对象（表） | Schema 真源 | 业务键/唯一键 | 绑定关系与口径要点 | 实库判定（2026-12-19） |
|---|---|---|---|---|
| 工时制度 `attendance_work_time_system` | [attendance_work_time_system.yaml](../../meta/schemas/attendance_work_time_system.yaml) | `code` | `system_type`、`cycle_type`、标准日/周期分钟、加班倍率、津贴规则、加班阈值/上限、生效区间；被考勤组引用 | 1 行：`STANDARD`（480/2400，加班 1.5/2/3，月上限 2160）；`effective_from/to=NULL` |
| 打卡规则 `attendance_punch_rule` | [attendance_punch_rule.yaml](../../meta/schemas/attendance_punch_rule.yaml) | `code` | `methods`、`gps_radius_m`、`wifi_bssids`、`device_ids`、接受窗口/取整/宽限/补签规则；被考勤组引用；**无 `location_id` 引用**；状态仅 active/inactive | 1 行：`DEFAULT`（GPS+WIFI，ACTIVE） |
| 考勤组 `attendance_group` | [attendance_group.yaml](../../meta/schemas/attendance_group.yaml) | 唯一 `(tenant_id, code)` | 考勤一级容器：`group_type`（FIXED/ROSTER/FREE/FIELD）、`work_time_system_id`、`default_shift_id`、`calendar_id`、`punch_rule_id`、`approval_policy_id`、生效区间、状态 DRAFT/ACTIVE/INACTIVE | 0 行；`approval_policy_id` 为裸整数引用（YAML 头部明确无关系） |
| 考勤组成员 `attendance_group_member` | [attendance_group_member.yaml](../../meta/schemas/attendance_group_member.yaml) | 唯一 `(group_id, scope_type, scope_id, effective_from)` | 范围 EMPLOYEE/ORG/POSITION/TAG；ORG/POSITION 运行时展开、不落成员明细；含 `employee_id` | 0 行 |
| 轮班模式 `attendance_shift_pattern` | [attendance_shift_pattern.yaml](../../meta/schemas/attendance_shift_pattern.yaml) | 同组内 `code` 唯一 | `cycle_days` + `pattern_json`（每项含 `day_index`、`shift_id`、`is_rest`，须覆盖 `0..cycle_days-1`）；状态 DRAFT/ACTIVE/INACTIVE | 0 行；`pattern_json` 仅引用 `shift_id`，不复制班次起止 |
| 员工班次指派 `employee_shift_assignment` | [employee_shift_assignment.yaml](../../meta/schemas/employee_shift_assignment.yaml) | — | 员工 + `shift_id` + `resource_group_id`（work_center）+ 生效区间；作为周循环排班生成器复用 | 0 行；菜单 `/employee-shift-assignment` 不在 `time-attendance` 分组 |

### 2.3 假期配置

| 对象（表） | Schema 真源 | 业务键/唯一键 | 绑定关系与口径要点 | 实库判定（2026-12-19） |
|---|---|---|---|---|
| 假别 `absence_type` | [absence_type.yaml](../../meta/schemas/absence_type.yaml) | `code` | 单位 DAY/HOUR（单位唯一真源，见考勤 spec §11 S10）、`is_paid`、`payroll_effect`、性别限制、单次上限、最小单位、证明要求/期限；状态 active/inactive；**无生效区间** | 8 行种子（年假、病假、事假、婚假、产假、育儿假、护理假、调休）；`org_id=NULL` |
| 请假原因 `absence_reason` | [absence_reason.yaml](../../meta/schemas/absence_reason.yaml) | `code` | 按 `absence_type_id` 归类、`sort_order`、状态；`absence_request.reason_id` 可空引用；R1 规格设 `skip_auto_menu: true`、不预置业务原因 | 0 行；`menus` 无独立菜单行 |
| 假期方案 `absence_plan` | [absence_plan.yaml](../../meta/schemas/absence_plan.yaml) | `code` | 绑 `absence_type_id` + `accrual_rule_id`；`ceiling`、`carryover_limit`、`carryover_expire_month`、`negative_limit`、`eligibility_scope`、生效区间 | 8 行；仅 `PLAN-ANNUAL` 挂应计规则 1；其余 7 行 `accrual_rule_id=NULL`；`org_id=NULL`；生效日期为空 |
| 假期额度规则 `absence_accrual_rule` | [absence_accrual_rule.yaml](../../meta/schemas/absence_accrual_rule.yaml) | — | `frequency`、`amount`、`basis`（FIXED/TENURE_BAND/SERVICE_DAYS/ATTENDANCE）、`tenure_source`、`tenure_bands`、`proration`、`rounding`、`max_per_year`、生效区间 | 1 行：年假工龄分档（5/10/15 天），TENURE_BAND + SENIORITY + BY_SERVICE_DAYS，年上限 15；生效日期为空 |

### 2.4 计件与薪资关系配置

| 对象（表） | Schema 真源 | 业务键/唯一键 | 绑定关系与口径要点 | 实库判定（2026-12-19） |
|---|---|---|---|---|
| 计件单价规则 `piece_rate_rule` | [piece_rate_rule.yaml](../../meta/schemas/piece_rate_rule.yaml) | `code`；`priority`/`version` | 匹配优先级与有效期；阶梯 MARGINAL；状态 DRAFT/ACTIVE/ARCHIVED；被计件记录引用并保存 `rule_version`/`rule_snapshot_json` | 0 行 |
| 计件阶梯 `piece_rate_rule_tier` | [piece_rate_rule_tier.yaml](../../meta/schemas/piece_rate_rule_tier.yaml) | — | `rule_id`、`from_qty`、`factor`、`sort_order` | 0 行 |
| 员工薪资关系 `employee_payroll_profile` | [employee_payroll_profile.yaml](../../meta/schemas/employee_payroll_profile.yaml) | 员工 × 雇佣 | 薪资频率、币种、`base_amount`/`hourly_rate`、社保参保城市、`payroll_export_profile_id`、`bank_account_id`、生效区间、状态 | 0 行 |

---

## 3. 绑定关系与既有单一事实口径

### 3.1 绑定链路

```text
共享主数据：org / org_unit / position / location / calendar / shift / resource_group(work_center)
        │
        ├── employee ──(scope EMPLOYEE/ORG/POSITION/TAG)──► attendance_group_member
        │                                                        │
        │                                                        ▼
        │                                attendance_group（考勤组）
        │                                  ├─ work_time_system_id
        │                                  ├─ punch_rule_id
        │                                  ├─ calendar_id
        │                                  ├─ default_shift_id
        │                                  ├─ approval_policy_id（裸整数引用）
        │                                  └─ effective_from/to
        │                                        │
        │                          ┌─────────────┴─────────────┐
        │                          ▼                           ▼
        │                attendance_shift_pattern      employee_shift_assignment
        │                (cycle_days + pattern_json)   (shift + resource_group_id)
        │                          └─────────────┬─────────────┘
        │                                        ▼
        │                              attendance_schedule（排班实例，唯一权威）
        │                                        ▼
        │                 punch_record → daily_result → period_summary → payroll_input(_line)
        │
        ├── absence_plan ──► absence_type + absence_accrual_rule
        │        │
        │        ▼
        │   absence_request(reason_id 可空) → absence_request_day → absence_ledger / certification
        │
        └── piece_rate_rule(+tier) ──► piece_rate_record（规则版本/快照）──► payroll_input

边界（不并入上述链路）：
  time_entry（项目成本）、timesheet（外部结算）、resource_rate/cost_allocation、work_definition/work_order
```

### 3.2 沿用既有单一事实裁定（本文档不重开）

| 事实 | 既有裁定摘要 | 真源位置 |
|---|---|---|
| 默认班次 / 排班字段 / 加班倍率 | `default_shift_id` 仅缺省；`attendance_schedule` 是权威；排班字段为发布快照；倍率优先级 `calendar_day.ot_rate`（非空）> `work_time_system.ot_rates`；`overtime_record.rate` 是认定快照 | 考勤 spec §11 S2/S3/S4/S11 |
| 加班/请假分钟与周期汇总 | 源事实在 `overtime_record` / `absence_request_day`，日结果是同版本投影；周期汇总是关账快照，重开生成新版本 | 考勤 spec §11 S5/S6 |
| 假期单位与负余额 | `absence_type.unit` 是单位唯一真源；plan 用单列 `ceiling`；负余额以 `absence_plan.negative_limit` 为准 | 考勤 spec §11 S1/S10 |
| 打卡归属与重复判定 | 打卡 `group_id` 为当时快照，当前归属按成员区间解析；`DUPLICATE` 由幂等键派生，禁止手工改 | 考勤 spec §11 S12/S16 |
| 津贴与薪资结果 | `allowance_rules` 是配置源，`item_code` 是结果；计算型 item 的 `amount` 必须为空，仅固定金额项可填 | 考勤 spec §11 S7/S14 |
| 三套工时口径与期间 | `time_entry` / `timesheet` / 考勤工时三套语义不合并；`payroll_period` 与 `attendance_period_summary` 明确不做映射/自动派生/加关联列 | roadmap C6；薪酬 spec §10 S8 |
| 薪资项字典 | `payroll_items` 字典是唯一可写源；枚举与代码常量只作历史回退/校验，不得新建第三份字典 | 薪酬 spec §10 S1（本文档发现 HCM 考勤行仍引用枚举，见 §7.3 SS-01） |
| 元数据驱动 | 表/字段/枚举/权限/UI 以 YAML + 枚举种子 + 迁移 + 生成物为真源；缺配置 fail-closed | 考勤 spec §12.1 MD-1–MD-8 |

---

## 4. 实库取证（2026-12-19 快照）

### 4.1 行数总览

| 分层 | 表 / 行数 |
|---|---|
| 共享主体与组织 | `orgs` 180、`org_unit` 2、`org_legal_entity` 2、`position` 21、`employees` 1、`person_profiles` 1 |
| 位置与日历 | `locations` 5、`calendars` 3、`calendar_days` 9 |
| 班次/工作中心/职类 | `shifts` 0、`resource_groups` 0、`job_family` 0、`job_grade` 0 |
| 考勤配置 | `attendance_work_time_systems` 1、`attendance_punch_rules` 1、`attendance_groups` 0、`attendance_group_members` 0、`attendance_shift_patterns` 0、`employee_shift_assignments` 0 |
| 假期配置 | `absence_types` 8、`absence_reasons` 0、`absence_plans` 8、`absence_accrual_rules` 1 |
| 计件/薪资关系 | `piece_rate_rules` 0、`piece_rate_rule_tiers` 0、`employee_payroll_profiles` 0 |
| 运行事实/台账 | `attendance_schedules`、`attendance_punch_records`、`attendance_daily_results`、`attendance_period_summaries`、`attendance_payroll_inputs(_lines)`、`attendance_makeup_requests`、`attendance_exception_appeals`、`attendance_shift_swaps`、`overtime_requests`、`overtime_records`、`comp_time_ledgers`、`absence_requests`、`absence_request_days`、`absence_certifications`、`absence_ledgers`、`piece_rate_records`、`piece_rate_warnings`、`time_entries`、`timesheets`、`timesheet_lines` **全部 0 行** |
| 相邻薪资模块（仅参照） | `payroll_items` 17、`payroll_export_profiles` 5、`payroll_periods` 0 |

### 4.2 种子与数据质量

1. **种子仅覆盖基线字典/规则**：有工时制度、打卡规则、8 假别、8 假期方案、1 应计规则；无考勤组/成员、无轮班模式、无班次、无工作中心、无请假原因、无计件规则、无员工薪资关系。
2. **生效日期为空**：`STANDARD` 工时制度、8 个假期方案、年假应计规则的 `effective_from/to` 均为 `NULL`；`absence_type` / `absence_reason` / `attendance_punch_rule` / `calendar` 头部本身无生效区间字段。
3. **组织归属为空**：8 假别、8 方案、年假应计规则的 `org_id` 均为 `NULL`；除年假计划外其余 7 个方案未挂 `accrual_rule_id`。
4. **日历种子漂移**：`v491` 的 `CAL-CN-STD` 按“已有任一 `country_id=1` 日历即跳过”判断；主库已有 3 个演示日历（`CAL-000001/2/3`），故未创建 `CAL-CN-STD`；`calendar_days` 9 条均为 2027 演示数据。
5. **位置数据**：5 条位置记录的 `latitude`/`longitude` 全为空；仅 `SITE-SH` 绑定 `calendar_id=4`；员工与岗位 `location_id` 均为 `NULL`。
6. **枚举**：`v490` 注册的 39 个枚举类型在 `enum_types` 中 39/39 存在（`enum_types.id` 命中 39/39）；部分枚举值抽查一致。

### 4.3 菜单与权限

- `menus` 表 `time-attendance` 分组下 19 个菜单全部 `is_active=1`：7 个配置入口（工时制度、考勤组、班次模板、考勤规则、假别、假期额度规则、假期方案）+ 12 个事务/台账入口。
- 不在该分组的关联入口：`shift-list`（`/shifts`）、`employee_shift_assignment-list`（`/employee-shift-assignment`）；`location-list`、`calendar-list` 在平台主数据菜单。
- `absence_reason`、`piece_rate_rule`、`piece_rate_rule_tier` 在 `menus` 中 **无菜单行**：
  - `absence_reason`：R1 规格 T1 设 `skip_auto_menu: true`，但同为字典的 `absence_type` 有 `att-absence-type-list`；
  - 计件：`spec-hcm-piece-rate` T1.3 提到“菜单/视图”，主库暂无菜单注册行（见 `SS-12`）。
- 权限：主库定义了 131 个 `attendance% / absence% / piece_rate%` 权限码；`read` 授予 2 个权限集，`create/update` 授予 1 个权限集；动作权限（`absence_request:approve/submit/reject/cancel`、`absence_plan:carryover/expire`、`absence_accrual_rule:run` 等）授权数为 0。
- `permission_set_menu_permissions` 中 `att-%` 行数为 0（该表仅 5 个平台菜单授权）；考勤菜单可见性依赖 `menus/menu_permissions.required_permissions`（如 `attendance_group:read`）与权限集授权匹配。
- `menus` 与 `menu_permissions` 两表均存在 `att-*` 19 行，菜单存储/读取归属见 `SS-11`。

### 4.4 快照声明

- 行数、菜单、权限数字均为 **2026-12-19 主库只读快照**，不是运行期真源，也不代表 worktree/其他租户库；运行期真源是数据库表本身与 `menus`/`permissions` 读路径。
- 后续如再盘点，应重跑同口径只读查询并以 `schema_migrations` 最新记录标注基线。

---

## 5. 对标差距矩阵

> 基准证据来自 Workday / Oracle Fusion / SAP 研究文档；本表只保留结论，不复制基准对象清单。所有“当前载体”均指本仓库现有 schema/表，不含目标态。

| 主数据域 | 基准基线 | 当前载体 | 差距判定 |
|---|---|---|---|
| Worker / 主体 | 统一 Worker，时间/缺勤/排班/薪酬/成本共用；支持多 assignment | `employee` + `person_profile`；外部人员另有 `external_worker` / `party` / `resource` | 主体存在但未统一 worker 映射，缺多 assignment/多雇佣语义 |
| 组织 / 岗位 / 职类 | Organization、Job、Position 层级 | `org`、`org_unit`、`position`、`job_family`、`job_grade` | 模型具备；数据未初始化（职类职级 0、组织单元 2、岗位 location 空） |
| 地点与地理围栏 | Location 维护站点与地理围栏，打卡规则按地点校验 | `location` 已有 `latitude`/`longitude`/`geo_precision`/`calendar_id`；`attendance_punch_rule` 内嵌 `gps_radius_m`/`wifi_bssids`/`device_ids`；考勤对象无 `location_id` | schema 字段已有，但考勤未引用 location、无站点级围栏绑定；打卡规则与站点主数据事实分散（SS-03） |
| 日历与工作日程 | Work Schedule Calendar、Period Schedule、员工级 Time Profile | `calendar` + `calendar_day`、`shift`、`attendance_work_time_system`；`location.calendar_id` 与 `attendance_group.calendar_id` 均存在 | 日历模型较完整；缺 Period Schedule 统一与员工/岗位级工作日程绑定；默认日历优先级未定（SS-04） |
| 班次 / 排班 / 轮班 | Shift、Schedule、Shift Pattern、Labor Demand、Open Shift、Shift Preference、Schedule Score | `shift`、`attendance_shift_pattern`（`pattern_json`）、`employee_shift_assignment`、`attendance_schedule` | 缺需求/开放班次/偏好/评分；`pattern_json` 非结构化难查询；班次技能/资质要求未关联（§5 与 §7） |
| 时间录入模板与时间码 | Time Entry Template / Validation、Time Entry Code、Time Block / Calculated Time Block | `attendance_punch_rule`、`punch_record`、`daily_result`、`period_summary` | 缺 Time Entry Template/Time Entry Code；缺成本中心/项目/活动等 labor account 维度；原始/派生分离已有基础（punch vs daily_result） |
| 计算规则 / 累加器 / 确认 | Time Calculation Group / Rule / Accumulator、Attestation、违规积分 | `attendance_work_time_system`（阈值/倍率/上限/津贴）+ `punch_rule`（取整/宽限） | 规则单层：无规则组/优先级/资格/累加器对象；无独立用餐/休息规则；无员工确认（attestation）与工会/集体协议规则 |
| 假期类型 / 计划 / 应计 | Time Off Plan、Leave Type、Accrual、Carryover、Eligibility Rule/Profile、Qualification/Compensatory/Donation Plan、Rate Definition、LOA | `absence_type`、`absence_reason`、`absence_plan`、`absence_accrual_rule`、`request/day`、`certification`、`ledger` | 缺 Eligibility Profile（仅自由字段 `eligibility_scope`）、计划分型、Rate Definition、LOA/关联休假、应计 term/重置日、计划与假别单位换算规则 |
| 假期结转与批处理 | Carryover Limit + 过期规则；应计/结转批处理与结果 | `absence_plan.carryover_limit/carryover_expire_month`；`carryover_all/expire_all/run_all` 服务 | 字段/服务已有；种子生效日期空、多数方案未挂应计规则；缺结转/到期结果与提醒口径 |
| 薪酬交接与成本维度 | Calculated Time Block；Time Consumer Validation；Cost Center/Project/WBS | `attendance_payroll_input(_line)` + `employee_payroll_profile`；薪资模块 `payroll_items` 17 行；另域 `time_entry`/`timesheet`/`resource_rate`/`cost_allocation` | 有薪资输入载体；`attendance_payroll_input_line.item_code` 仍绑枚举而薪资项字典已存在（SS-01）；缺 labor account 维度与考勤↔成本维度绑定 |
| 生效日期与版本 | 全对象 date-effective + 快照 | 工时制度/考勤组/轮班模式/班次/假期方案/应计规则/计件规则有生效区间；假别/原因/打卡规则/日历头只有 active/inactive | 生效口径双机制（SS-07）；已有种子生效日期为空 |
| 配置迁移 / 多租户 | 租户配置快照/迁移工具 | 迁移种子固定 `tenant_id=1`；无配置模板/导出导入机制 | 缺租户配置模板与配置包能力 |

---

## 6. 差距优先级（仅为差距依赖排序）

> **术语边界**：本节 `P0/P1/P2` 只表示 HCM 劳动力主数据差距的依赖顺序，**不是** roadmap 的 Phase A/B/C，也不是实施分包或排期。路线图排期/交付阶段唯一真源是 [roadmap-hcm-2026-12-10.md](roadmap-hcm-2026-12-10.md) 及对应任务规格；本规格不创建“包/阶段”。

### P0：当前主数据基线的阻断项（先于其他差距）
1. **初始化数据缺失**：考勤组、成员、轮班模式、班次、工作中心、请假原因、计件规则、员工薪资关系均为 0；仅字典种子无法支撑业务链路。
2. **生效日期口径**：假别、原因、打卡规则、日历头无生效区间；现有种子生效日期为 `NULL`（SS-07）。
3. **菜单/权限可达性**：`absence_reason`、计件规则无菜单行；`att-%` 无权限集菜单映射；动作权限默认授权为 0；`menus` 与 `menu_permissions` 双表归属待确认（SS-11/SS-12）。
4. **审批策略引用**：`attendance_group.approval_policy_id` 为裸整数，与既有 `approval_policies` 表未建立约束/校验（SS-02）。
5. **地点未接入考勤**：`location` 已有经纬度/日历字段但实库为空、考勤侧无 `location_id`；打卡规则内嵌 GPS/WIFI 与站点主数据未形成单一事实（SS-03/SS-04/SS-05）。

### P1：对标基准中的关键主数据对象缺口
6. **假期资格与分型**：结构化 Eligibility Profile、Qualification/Compensatory/Donation 计划、Rate Definition、应计 term/重置日、单位换算规则。
7. **时间录入码与成本维度**：Time Entry Template/Code、项目/活动等劳动归集维度；薪资项保持 `payroll_items` 字典与静态枚举的集合相等守卫（B1 S1），支持租户自定义工资项前不改静态 CHECK（SS-01）。
8. **计算规则对象化**：Time Calculation Group/Rule/Accumulator、优先级/资格/生效日期、独立用餐休息规则、attestation。
9. **排班与技能/资质**：技能/资质要求与班次/岗位关联；Labor Demand、Open Shift、Shift Preference、Schedule Score。
10. **生效/版本与配置迁移**：统一生效日期机制；租户配置模板与导出导入。

### P2：相邻域边界（不属 HCM 劳动力主数据本体）
- `time_entry`、`timesheet`、`resource`、`resource_rate`、`cost_allocation`、`work_definition`、`work_order`、`labor_standard` 属项目/WMS/效率域，按 C6 与考勤工时语义分离；仅在跨域接口口径需对齐时引用，不计入本规格主数据清单。

---

## 7. 单一事实规范审视（SSOT Audit）

### 7.1 审视依据与判据

- 规范来源：[业务对象关系元模型（单一事实规范）](spec-bo-relation-metamodel-single-fact-2026-11-12.md) §0.3（声明→运行可判定）与 §1.1（已覆盖/部分覆盖/缺失/空转）；[HCM 合规子域](spec-hcm-compliance-subdomain-2026-12-09.md) §1.3（每个事实只允许一个权威源 + 一种写入者）；[考勤规格](spec-hcm-attendance-leave-2026-12-10.md) §11/§12.1（S1–S16、MD-1–MD-8）；[薪酬规格](spec-hcm-payroll-b1-2026-12-12.md) §10.1（S1–S9）。
- 判据：
  1. **一个事实一个权威源**；派生/投影/快照必须显式只读且可重算；
  2. **一个事实一个写入者**，其他模块只读；
  3. **文档不复制第二份**：字段/枚举/菜单/权限/基准清单只引用 owner；
  4. **现状与目标分离**：未落码的能力不得写成已存在；
  5. **可判定**：约束必须能落到 YAML、枚举种子、迁移、服务校验或审计测试；不能断言的规则不视为落地。

### 7.2 本文档 SSOT 声明

| 事实域 | 唯一真源（owner） | 本文档角色 | 约束 |
|---|---|---|---|
| 表/字段/唯一键/关系/状态 | `meta/schemas/*.yaml` + `sync_schema` + 生成 SQL/PG 快照 | 主数据目录与绑定摘要 | 不复制完整字段表；字段冲突以 YAML 为准 |
| 枚举类型/取值 | 枚举种子迁移（v490/v520/v526/v528 等）+ `enum_types`/`enum_values` | 仅记注册结果（39/39） | 不维护第二份枚举清单 |
| 菜单 | `menus` / `menu_permissions` + 菜单注册脚本/同步机制 | 仅记实库快照（19 行等） | 不维护独立菜单清单；两表归属见 SS-11 |
| 权限与角色授权 | `permissions` + `permission_set_permissions` + `permission_set_menu_permissions` | 仅记授权数量快照 | 权限码清单不入本文档；授权以运行库为准 |
| 业务规则与对象语义 | 考勤规格 §2/§11/§12、residuals、计件规格、薪酬规格 | 只引用既有裁定摘要（§3.2） | 不重新定义 S1–S16 / B1 S1–S9 |
| 基准对象模型 | Workday / Oracle / SAP 研究文档（见上游） | 只保留 §5 差距结论 | 不复制研究文档对象清单 |
| 排期/阶段 | `roadmap-hcm-2026-12-10.md` + 任务规格 | §6 的 P0/P1/P2 仅差距排序 | 不替代 Phase A/B/C，不作为实施承诺 |
| 实库行数/权限快照 | 运行数据库 | 2026-12-19 只读取证 | 带日期快照，过期需重取；不作为运行时真源 |
| 审批策略 | 规则中心 `approval_policies` / `approval_policy_steps` / `approval_policy_conditions` | 仅登记 `attendance_group` 引用缺口 | 不新建第二审批策略表 |
| 薪资项 | `payroll_items` 字典（B1 裁定） | 仅登记考勤输入行双源问题 | 不新建第三映射/字典表 |
| 站点/地点 | `location`（几何/地址/默认日历）+ `attendance_punch_rule`（策略） | 登记职责边界未接线 | 不新建平行 site/geofence 表 |
| 日历 | `calendar` / `calendar_day` | 登记默认日历双源 | 不新建节假日日历表（H1 已裁定复用） |

### 7.3 发现的双源/冲突与裁定口径

| 编号 | 发现 | 证据 | 风险 | 裁定/处置口径 | 状态 |
|---|---|---|---|---|---|
| **SS-01** | **薪资项双维护点（已有守卫）**：运行期唯一真源 = `payroll_items` 字典；YAML `item_code` 枚举生成列 CHECK 作为静态契约，由集合相等单测守卫 | [attendance_payroll_input_line.yaml](../../meta/schemas/attendance_payroll_input_line.yaml) L151-230；[payroll_item_service.py](../../meta/services/payroll_item_service.py) L10-16；薪酬规格 §10 S1；主库 `payroll_items` 17 行 | 新增/停用薪资项仍要同时改 YAML 枚举与字典种子；租户自定义项受限 | 保持 B1 现状（字典 + 静态契约 + 集合相等守卫），不新建第三映射；若未来支持租户自定义工资项，再由 B1 owner 决策改为引用 `payroll_item.source_item_code` 并调整列 CHECK | 已守卫（可选优化） |
| **SS-02** | **审批策略裸整数引用且未消费**：`attendance_group.approval_policy_id` 仅存整数、不建关系；`resolve_rules` 返回该值，但考勤审批链路没有读取方；库内已有 `approval_policies` 7 行/步骤 11 行 | [attendance_group.yaml](../../meta/schemas/attendance_group.yaml) L7、L323-328；[attendance_group_service.py](../../meta/services/attendance_group_service.py) L351；[approval_policy_admin_service.py](../../meta/services/approval_policy_admin_service.py) L326 | 悬空引用无校验；字段空转；与规则中心审批策略割裂 | 审批策略 owner = 规则中心 `approval_policies`；保存时声明式校验存在性，读取时 fail-closed；如需让考勤审批按组策略路由，接入既有审批流/策略服务，不新建第二审批策略表 | 现状缺口（空转） |
| **SS-03** | **地点/围栏事实分散且规则字段空转**：`location` 已有经纬度/精度字段但主库坐标全空；`attendance_punch_rule` 的 `gps_radius_m`/`wifi_bssids`/`device_ids` 已声明并校验 JSON，但打卡服务只校验 `methods` 白名单，未消费距离/WiFi/设备；考勤对象无 `location_id` | [location.yaml](../../meta/schemas/location.yaml) L646-677；主库 `locations` 5 行坐标 NULL；[attendance_punch_service.py](../../meta/services/attendance_punch_service.py) L127-160 | 多站点无法复用；站点几何与打卡策略混为一处；规则字段声明存在但无运行时效果 | `location` 为站点/几何唯一 owner；考勤组通过 `work_location_id` 引用站点，打卡规则负责策略并由打卡服务消费；不新建平行 site 表 | 现状缺口 |
| **SS-04** | **默认日历表现多源但运行时单源**：`location.calendar_id`（主库 `SITE-SH`=4）与 `attendance_group.calendar_id` 均存在；考勤日结只通过 `holiday_calendar_service._load_group_calendar` 读取考勤组日历，缺失即 fail-closed，`location.calendar_id` 在考勤域无读取方 | [location.yaml](../../meta/schemas/location.yaml) L567；[attendance_group.yaml](../../meta/schemas/attendance_group.yaml) L237；[holiday_calendar_service.py](../../meta/services/holiday_calendar_service.py) L193 | 仅在后续误加 fallback 时才产生冲突 | 明确考勤默认日历唯一真源 = `attendance_group.calendar_id`；不读取 `location.calendar_id`，不定义优先级回退；新增 `work_location_id` 只用于坐标/地点，不携带日历覆盖 | 已澄清（运行时单源） |
| **SS-05** | **工作地点来源多处**：`employee.location_id`、`position.location_id`（均空）与 `location` 树；考勤/排班无工作地点字段 | 主库 `employees`/`position` 样本；考勤 schema 无 `location_id` | 后续接入时无单一优先来源，易出现双源 | 考勤域只认 `attendance_group.work_location_id` 为唯一工作站点绑定（不回退员工/岗位地址）；打卡记录保存 `work_location_id` 快照；员工/岗位 location 仍属 HR 主数据，不进入考勤解析链 | 目标（方案见 §9） |
| **SS-06** | **`cycle_days` 与 `pattern_json` 双表示**：周期天数既落列又由数组覆盖长度表达；现有 `validate_pattern_json` 校验恰好覆盖 `[0, cycle_days)` 且不重复，排班生成器按 `cycle_days` 计算 `day_index` | [attendance_shift_pattern.yaml](../../meta/schemas/attendance_shift_pattern.yaml) L6、L150、L176-195；[attendance_schedule_generator.py](../../meta/services/attendance_schedule_generator.py) L41-68、L127-187 | 无一致性风险（已校验） | `cycle_days` 为权威声明；`pattern_json` 为受契约校验的明细快照，不新增第二排班模板 | 已实现（校验+使用） |
| **SS-07** | **时间有效性双机制**：部分对象用 `status=active/inactive`，部分用 `effective_from/to`；假别/原因/打卡规则/日历头无生效区间；种子生效日期为空 | 各 YAML 字段；主库种子样本（`effective_from/to=NULL`）；[absence_accrual_service.py](../../meta/services/absence_accrual_service.py) L228-257 | 历史追溯/补算时点有效性歧义；部分读路径只判状态 | 统一裁定：`effective_from/to` 决定时点适用性（`NULL` 表示不限，现有 accrual 查询已按此语义），`status` 表示生命周期/停用；假别/原因/打卡规则补生效区间字段；`calendar` 以 `calendar_day` 按日期表达，不改平台日历头 | 现状缺口（方案见 §9 T03） |
| **SS-08** | **日历种子身份判定漂移**：`v491` 以“任一 `country_id=1` 日历存在”为跳过条件，而非 `CALENDAR_CODE`；主库因此无 `CAL-CN-STD`（已有演示日历 `CAL-000001` 中国基准日历） | `v491__hcm_attendance_business_seeds.py` `_do_calendar` L275-283；主库 3 个演示日历 | 种子幂等键不唯一，结果随演示数据变化；重复补种可能造第二份基准日历 | 不修改已执行的历史迁移，不补建 `CAL-CN-STD` 以免与 `CAL-000001` 构成第二基准；后续租户初始化统一以 `calendar.code` 为幂等键；当前主库保留既有演示日历 | 已登记（方案见 §9 T05） |
| **SS-09** | **考勤组成员范围解析规则未在规格显式写优先级**：唯一键按 `(group_id, scope_type, scope_id, effective_from)`；服务展开 EMPLOYEE/ORG/POSITION 并集后按最终唯一组约束 | [attendance_group_member.yaml](../../meta/schemas/attendance_group_member.yaml) L9；[attendance_group_service.py](../../meta/services/attendance_group_service.py) L13、L172-224 | 无优先级冲突：服务对多组命中直接 fail-closed，不按“具体度”猜测 | 现有实现已采用规则：同一员工同日命中多个 ACTIVE 组 → `ATTENDANCE_GROUP_CONFLICT`；TAG 范围 → `ATTENDANCE_GROUP_SCOPE_UNSUPPORTED`；不新增优先级 | 已实现（fail-closed） |
| **SS-10** | **优先级术语冲突**：roadmap 使用 Phase A/B/C + P0/P1/P2；本文初稿使用同名 P0/P1/P2，易被误读为排期/分包 | roadmap-hcm-2026-12-10.md；本文档 §6 | 两套优先级语义叠加 | 已收敛：roadmap 是阶段/排期唯一真源；本规格 P0/P1/P2 仅差距依赖排序，且不称“包”；不再在其他文档复制 | 本文档已收敛 |
| **SS-11** | **菜单双表登记与授权机制待确认**：`menus` 与 `menu_permissions` 均含 19 条 `att-*`；`permission_set_menu_permissions` 无 `att-%` 授权行（仅 5 条平台菜单）；菜单可见性由 `required_permissions` 与权限集授权共同决定 | 主库快照（§4.3） | 菜单真源/显示路径不清，易误判“有菜单行=可见” | 菜单/权限 owner 为菜单与权限模块；本规格只记快照、不维护清单；需由 owner 确认显示读路径与默认角色授权口径 | 待确认（owner） |
| **SS-12** | **规格与实库 UI 登记差异**：`absence_reason` R1 设 `skip_auto_menu`，但同目录 `absence_type` 有菜单而原因无菜单行；计件规格 T1.3 提到“菜单/视图”，主库无菜单行 | residuals R1 T1；piece-rate T1.3；主库 `menus` 0 行 | 字典/规则对象无可见配置入口或“文档声称有入口”的漂移 | 以菜单注册脚本/主库为准核对是否设计为内嵌/隐藏入口；本规格只登记差异；不新建页面/菜单清单 | 待核对 |

### 7.4 已遵循单一事实的既有先例（不需要重做）

- **复用既有对象，不建平行表**：节假日复用 `calendar` / `calendar_day`（H1）；班次复用 `shift`（C7）；工时不建第二套模板；排班实例唯一权威 `attendance_schedule`（S3/S11）。
- **原始/派生/快照分层**：punch 原始不可变；daily_result 投影；period_summary 关账快照；payroll_input 导出快照；假期余额/调休余额由台账事实推导（K2/K3/K10、S5/S6/S12）。
- **枚举与元数据驱动**：39 个枚举注册在 `enum_types`；权限码 `{bo}:{action}` 与 UI 三态由 YAML 派生（MD-2/MD-8）；不在文档另立枚举表。
- **跨域口径**：三套工时语义分离（C6）；`payroll_period` 与 `attendance_period_summary` 不做映射/派生（薪酬 S8）。

### 7.5 固化规则（后续修改必须遵守）

1. **字段/枚举/菜单/权限只引用 owner**：本规格新增/修改时，只更新目录、差距与 SSOT 声明，不复制第二份字段表/枚举值/菜单码/权限码清单。
2. **现状与目标显式标注**：未落码的字段/对象必须写“目标/待裁定”；不得用实现规格中的引用口吻描述为已存在。
3. **快照必须带基线**：实库数字注明库路径、日期、最新迁移；运行期以数据库为真源，快照不得作为业务判定输入。
4. **P0/P1/P2 语义固定**：仅差距依赖排序；不替代 roadmap 阶段与排期，不称实施包。
5. **改动 owner 先行**：涉及表/字段/枚举改动走 `meta/schemas/*.yaml` → 生成 SQL/PG 快照 → 迁移 → 校验；涉及规则裁定先改对应 owner spec（考勤/薪酬/计件/菜单权限），本规格只回写引用与状态。
6. **单一事实优先级**：当本文档与 owner 规格/代码冲突时，以 **代码 owner / schema YAML / 对应实现规格** 为准，本文档仅作派生盘点视图。

### 7.6 待 owner 裁定清单（登记，不展开方案）

- **SS-01** 薪资项：当前保留 B1 字典+静态契约+集合相等守卫；是否支持租户自定义工资项由薪酬 owner 决定；
- **SS-02** `attendance_group.approval_policy_id` 的声明式校验与审批流消费接线（考勤 + 规则中心）；
- **SS-03 / SS-05** 站点几何引用、打卡规则字段消费、考勤组工作地点单一来源（考勤 + 位置主数据，方案见 §9 T01）；
- **SS-07** 生效日期字段与读路径过滤统一（HCM 合规/考勤，方案见 §9 T03）；
- **SS-08** 后续租户初始化种子按 `code` 幂等（考勤迁移，方案见 §9 T05）；
- **SS-11 / SS-12** 菜单真源/默认授权与原因/计件入口确认（菜单权限 owner + 考勤/计件规格，方案见 §9 T04）。

---

## 8. 元数据模型驱动审视（MD Review）

### 8.1 审视判据（沿用考勤规格 §12.1）

| 维度 | 判据 | 不达标表现 |
|---|---|---|
| MD-1 | 每类事实只有一个写入口 | 同字段既有 API 写入又有服务旁路 |
| MD-2 | 业务枚举在 YAML `enum_values` 声明并挂 `value_help.source.enum_type_id`；`enum_types`/`enum_values` 有幂等种子 | service 内硬编码字符串集合 |
| MD-3 | 派生/投影/快照字段带 `semantics.readonly_always: true` | 只靠前端置灰，直连 API 可改 |
| MD-4 | JSON 字段有结构契约，在服务边界校验，非法即拒 | 任意 dict 入库，日结时才崩 |
| MD-5 | 缺配置 fail-closed，错误码可诊断 | 缺组/缺制度时静默走默认值 |
| MD-6 | YAML 是 DDL 唯一真源；迁移只做 YAML 表达不了的内容 | 迁移里手写建表，与 YAML 漂移 |
| MD-7 | 同义对象复用既有资产，不平行新建 | 另建一套日历/组织/班次/站点 |
| MD-8 | UI 三态与权限码 `{bo}:{action}` 声明在 YAML | 页面/按钮靠手工登记、权限码多段 |

### 8.2 现有实现的逐项评估

| 判据 | 现有证据 | 判定 | 元数据缺口 |
|---|---|---|---|
| MD-1 单写入口 | 配置对象走通用 BO 写入口；考勤成员唯一写路径为 `attendance_group_service.transfer_group_member`；`resolve_group_id` 多组命中抛 `ATTENDANCE_GROUP_CONFLICT`；`resolve_rules` 缺工时制度/打卡规则抛 `WORK_TIME_SYSTEM_MISSING`/`PUNCH_RULE_MISSING` | 部分覆盖 | `approval_policy_id` 只返回未消费；打卡规则除 `methods` 外的 GPS/WiFi/设备/模拟定位字段未消费（MG-1/MG-2/MG-6） |
| MD-2 枚举声明 | v490 的 39 个枚举类型在 `enum_types` 39/39；`methods`/`wifi_bssids`/`device_ids` 均声明 `json_contract`；薪资项枚举与 `payroll_items` 字典由集合相等单测守卫（B1 S1） | 已覆盖（存量） | P1 新增对象/字段（计划分型、应计周期、时间录入码分类/单位）需在 YAML 声明 `enum_values` 并由迁移 `ensure_enum_types` 播种（MG-7） |
| MD-3 派生/快照只读 | `attendance_punch_record.group_id` 声明 `semantics.readonly_always: true` 与 `ui.editable: false`；排班生成器校验 `pattern_json` 与 `cycle_days` 一致性 | 已覆盖 | 新增 `attendance_punch_record.work_location_id` 必须沿用只读快照声明；`pattern_json` 保持受契约校验的 JSON，不转第二套存储（T01） |
| MD-4 JSON 契约 | `methods`/`wifi_bssids`/`device_ids`/`ot_rates`/`pattern_json` 均有 `json_contract`；`meta/core/json_contract.py` 在统一写入口 `meta/api/bo/common.py:_validate_value_helps` 调用 | 已覆盖 | 新增配置禁止自由 JSON（如资格范围/成本维度用独立字段或引用，不再复制 `eligibility_scope` 式自由串） |
| MD-5 缺配置 fail-closed | 缺工时制度/打卡规则/日历均有错误码（`WORK_TIME_SYSTEM_MISSING`/`PUNCH_RULE_MISSING`/`CALENDAR_MISSING`）；成员 TAG 范围 `ATTENDANCE_GROUP_SCOPE_UNSUPPORTED` | 部分覆盖 | `approval_policy_id` 悬空无校验；站点坐标/围栏未参与打卡判定；`effective_from/to` 为空在部分路径无时点过滤（MG-2/MG-3） |
| MD-6 YAML 为 DDL 真源 | `meta/schemas/generated_schema.sql` 存在并由 `sync_schema` 维护；HCM 迁移采用“表列探测 + 枚举/权限/菜单/种子”模式（如 v599） | 已覆盖（流程约束） | 新增字段/对象必须先改 YAML 并生成 SQL 快照；迁移只做旧库 ALTER/枚举/权限/菜单/种子，不手写与 YAML 漂移的建表语句（MG-7） |
| MD-7 复用既有资产 | 节假日复用 `calendar`/`calendar_day`（H1）；班次复用 `shift`（C7）；`location` 已有 `latitude`/`longitude`/`geo_precision`/`calendar_id`/`address_id`；薪资项复用 `payroll_item` 字典；项目复用 `project` | 部分覆盖 | 考勤配置未引用 `location`（无 `work_location_id`）；P1 不得新建第二站点/日历/班次/薪资项表，只引用既有对象（MG-1/MG-7） |
| MD-8 UI 三态与权限/菜单 | `attendance_group` 等 YAML 已声明 list/form/detail 与动作权限；`time-attendance` 下 19 个菜单启用；权限码 `{bo}:{action}` 已派生；菜单展示字段可由 `ui_view_config.menu` 覆盖脚本默认值 | 部分覆盖 | `absence_reason`、计件规则/记录无菜单行；`permission_set_menu_permissions` 无 `att-%` 授权行、动作权限默认授权 0；新增菜单需同时进 `MIGRATION_OWNED_MENUS` 防 7.5 清理（MG-4/MG-8） |

### 8.3 元数据驱动缺口 → 任务映射

| 编号 | 元数据驱动缺口 | 关联 SS | 对应任务 |
|---|---|---|---|
| MG-1 | 站点/围栏未接线：`attendance_group` 无 `work_location_id`；考勤对象不引用 `location` | SS-03/SS-05 | T01 |
| MG-2 | 审批策略字段“有声明无校验无消费”：`approval_policy_id` 既无写入校验，也无审批流读取 | SS-02 | T02 |
| MG-3 | 时点有效性声明不完整：假别/原因/打卡规则无生效区间；种子 `effective_from/to=NULL` 语义未写死 | SS-07 | T03 |
| MG-4 | 菜单/权限缺口：原因字典与计件无菜单；权限集无默认授权；动作权限授权为 0 | SS-11/SS-12 | T04 |
| MG-5 | 种子/初始化缺口：无默认班次/工作中心/考勤组/成员；日历种子判断按国家而非 `code` | P0-1/SS-08 | T05 |
| MG-6 | 空转字段：打卡规则 `gps_radius_m`/`wifi_bssids`/`device_ids` 已声明但打卡服务只校验 `methods`；`is_mock_location` 只落库不拦截 | SS-03 | T01 |
| MG-7 | P1 新对象缺完整元数据合同：枚举、唯一键、关系、权限、UI 三态、失效策略未定 | P1 | T07/T08（实施前单独评审） |
| MG-8 | 菜单展示字段与脚本默认值的单一事实：新菜单须以 YAML `ui_view_config.menu` 提供展示字段并在 `MIGRATION_OWNED_MENUS`/迁移登记，防 `init_menu_permissions` 7.5 清理 | SS-12 | T04 |

### 8.4 本轮保持不改的元数据口径

- `pattern_json` 维持 JSON + `validate_pattern_json` 契约，不拆明细子表（排班生成/校验已覆盖；若后续有强查询需求另立 P2 spec）；
- `location.calendar_id` 不进入考勤解析链：考勤默认日历只读 `attendance_group.calendar_id`（SS-04）；
- 薪资项保持 B1 的“字典 + YAML 静态枚举/列 CHECK + 集合相等守卫”，不在 P0 改动态字典（SS-01）；
- 考勤组成员多范围冲突保持服务 fail-closed（`ATTENDANCE_GROUP_CONFLICT`），不引入具体度优先级（SS-09）；
- 不修改已执行的 v491 迁移，不补建第二个 `CAL-CN-STD` 基准日历（SS-08）。

---

## 9. 实现方案细化

### 9.1 原则与约束

1. **YAML 先行**：涉及字段/对象先改 `meta/schemas/*.yaml` → 生成 SQL/PG 快照 → 迁移只做旧库 ALTER/枚举/权限/菜单/种子；表/字段/枚举不得在文档或服务内另立第二定义。
2. **迁移取号**：当前 `meta/migrations` 最大编号为 `v621`，本方案 P0 迁移占 `v622__hcm_labor_master_data_p0.py`，P1 占 `v623__hcm_labor_master_data_p1.py`；落码前再次核对最大编号，被占用则顺延；不修改已执行迁移。
3. **租户隔离**：所有原生 SQL 带 `tenant_id`；新种子仅作用于租户 1 演示数据且按业务键幂等，不跨租户写。
4. **测试入口**：一律走 `python d:\filework\test.py --file <path>` / `--failed`，禁止直接 pytest（L1）。
5. **范围**：T01–T06 为 P0 可直接落码；T07–T08 为 P1 对象合同（实施前需按本节合同补对应实现 spec 后再落码）；T09 仅登记方向，不在本轮开表。

### 9.2 任务总览

| 任务 | 对应缺口 | 优先级 | 改动面 | 依赖 |
|---|---|---|---|---|
| T01 | P0-5/SS-03/SS-05/MG-1/MG-6 | P0 | `attendance_group`、`attendance_punch_record`、`attendance_punch_rule` YAML；`attendance_group_service`、`attendance_punch_service`；测试 | 无 |
| T02 | P0-4/SS-02/MG-2 | P0 | `record_validations`（声明式 `exists_in`）、`bo/common` 等写入口传 datasource、`attendance_group.yaml`、`attendance_group_service`、测试 | 无（核心校验扩展） |
| T03 | P0-2/SS-07/MG-3 | P0 | `absence_type`、`absence_reason`、`attendance_punch_rule` YAML；`attendance_group_service`、`absence_reason_service`；迁移 ALTER；测试 | T01（同批迁移） |
| T04 | P0-3/SS-11/SS-12/MG-4/MG-8 | P0 | `absence_reason`、`piece_rate_rule`、`piece_rate_record` YAML `ui_view_config.menu`；`init_menu_permissions.py`；v622 菜单/权限/授权；测试 | 无 |
| T05 | P0-1/SS-08/MG-5 | P0 | v622 演示租户种子（班次/工作中心/考勤组/成员）；日历幂等约定文档化；测试 | T01/T03（字段先存在） |
| T06 | 回归与守卫 | P0 | 迁移幂等/verify、schema drift、`test.py --failed`、INDEX 索引 | T01–T05 |
| T07 | P1-6 | P1 | `absence_eligibility_profile` 新对象、`absence_plan` 扩展、枚举/权限/UI；eligibility 服务；测试 | 先补设计 spec |
| T08 | P1-7 | P1 | `time_entry_code` 新对象、`attendance_payroll_input_line` 成本/时间码维度扩展 | 先补设计 spec |
| T09 | P1-8/9 | P1 | 计算规则/累加器/attestation、排班技能/需求等方向登记 | 独立 spec，不在本轮 |

### 9.3 P0 任务细化

#### T01 地点主数据接入考勤与打卡规则消费

**改动文件**
- `meta/schemas/attendance_group.yaml`
- `meta/schemas/attendance_punch_record.yaml`
- `meta/schemas/attendance_punch_rule.yaml`（仅描述/边界，不加字段）
- `meta/services/attendance_group_service.py`
- `meta/services/attendance_punch_service.py`
- 迁移 `v622`（新增列）
- 测试：`meta/tests/service/attendance/test_attendance_group_service.py`、`meta/tests/service/attendance/test_attendance_punch_service.py`

**字段与元数据**
1. `attendance_group.yaml` 新增字段 `work_location_id`：
   - `type: integer`、`nullable: true`、`db_column: work_location_id`；
   - 描述：考勤组工作站点（复用 `location`，只用于位置/围栏；默认日历仍以本对象 `calendar_id` 为准）；
   - `value_help.source`: `{type: bo, target_bo: location, value_field: id, display_field: name, code_field: code}` + `behavior.validation: true`；
   - `semantics.display`: `{type: association, target_type: location, display_field: name}`；UI `widget: select`、`relation: location`、`clearable: true`、放入「规则引用」或新增「工作地点」分组、`hidden_in_list: true`；
   - form/detail 同步加入该字段；对象头部边界注释补充“考勤域只认本字段为工作站点，不回退员工/岗位 location，不读取 `location.calendar_id`”。
2. `attendance_punch_record.yaml` 新增字段 `work_location_id`：
   - `type: integer`、`nullable: true`、`description: 打卡时工作站点快照（写入后只读）`；
   - `semantics.readonly_always: true`、`ui.editable: false`、归属快照分组；作为打卡时考勤组 `work_location_id` 的快照，不改写历史。
3. `attendance_punch_rule.yaml` 仅更新 `gps_radius_m`/`wifi_bssids`/`device_ids` 描述，明确“在考勤组绑定站点坐标/配置白名单时由打卡服务消费”；不改 JSON 契约。

**服务逻辑**
1. `attendance_group_service.resolve_group` / `resolve_group_by_id` 的 SELECT 增加 `g.work_location_id`；`resolve_rules` 返回：
   - `work_location_id`、`work_location`（`{id, code, name, latitude, longitude}` 或 `None`）；
   - `work_location_id` 非空但 `locations` 查无/跨租户 → 抛 `WORK_LOCATION_MISSING`（fail-closed）；
   - `latitude`/`longitude` 仅有一个 → 抛 `WORK_LOCATION_GEO_INVALID`；两者均为 `NULL` 时允许（仅不做距离校验）；
   - `calendar_id` 仍只取 `group.calendar_id`，不做 location 日历回退。
2. `attendance_punch_service` 将 `_validate_method_in_punch_rule` 扩展为规则合规校验（保持现有返回结构与状态枚举）：
   - 无 `group_id`（MANUAL/未绑定）保持现有行为（默认放行，仅方法合法性校验）；
   - 有 `group_id`：先校验 `method ∈ punch_rule.methods`（现有逻辑）；
   - 若考勤组绑定的站点经纬度成对存在：
     - `is_mock_location=true` → `INVALID`；
     - `method=GPS`：缺少 `location_lat/lng` → `INVALID`；Haversine 距离 > `gps_radius_m` → `INVALID`；
     - 站点未配置坐标：不启用距离校验，保持历史兼容（不做静默放行以外的额外判断）；
   - `method=WIFI` 且 `wifi_bssids` 非空：`payload.wifi_bssid` 不在白名单 → `INVALID`；空列表不限制；
   - `method=DEVICE` 且 `device_ids` 非空：`payload.device_id` 不在白名单 → `INVALID`；空列表不限制；
   - 落库 `attendance_punch_records.work_location_id` = 解析到的考勤组 `work_location_id`（快照；无组则为空）。

**验收**
- 绑定 `SITE-SH` 且站点坐标存在：半径内 GPS → VALID，半径外/模拟定位/缺坐标 → INVALID；
- 绑定站点但坐标为空：GPS 仅做方法校验（兼容既有行为）；
- WiFi/设备白名单：命中 VALID、不命中 INVALID、名单为空不限制；
- 缺站点记录：`WORK_LOCATION_MISSING`；半坐标：`WORK_LOCATION_GEO_INVALID`；
- `GET` 考勤组详情返回 `work_location_id` 与展示名；打卡记录写入 `work_location_id` 快照；
- 指定测试文件通过，且 `--failed` 无新增失败。

#### T02 审批策略声明式校验与读取 fail-closed

**改动文件**
- `meta/core/record_validations.py`（新增 `exists_in` 规则）
- `meta/api/bo/common.py`、`meta/services/manage_service.py`、`meta/api/bo/actions.py`（写入口传递 `data_source`）
- `meta/schemas/attendance_group.yaml`（`validations` 声明 + 注释更正）
- `meta/services/attendance_group_service.py`（读侧 fail-closed）
- 测试：`meta/tests/service/record/test_record_validations.py`、`meta/tests/service/attendance/test_attendance_group_service.py`

**元数据声明**
- 扩展 `meta/core/record_validations.py`：`RULES` 增加 `exists_in`；`validate_record(..., data_source=None)` 支持：
  - `table`（正则 `^[a-z_][a-z0-9_]*$` 白名单）、`value_column`（默认 `id`）、`tenant_scoped`（默认 true，追加 `tenant_id = ?`）；
  - 使用参数化 SQL；`data_source` 缺失时不静默放行——写入口必须传入；查无行返回声明 message。
- `attendance_group.yaml` 增加：
  ```yaml
  validations:
    - field: approval_policy_id
      rule: exists_in
      table: approval_policies
      value_column: id
      tenant_scoped: true
      message: 审批策略不存在或不属于当前租户
  ```
- 字段描述/头部注释从“无 approval_policy 对象，仅存整数引用”更正为“引用规则中心 `approval_policies` 主键；保存时校验存在性；不另建审批策略表”；字段仍为 `integer nullable`，不新增关系/第二表。

**服务逻辑**
- `attendance_group_service.resolve_rules`：当 `approval_policy_id` 非空时校验 `approval_policies`（当前租户 + id + status='active'，沿用 owner 表口径），缺失抛 `APPROVAL_POLICY_MISSING`；返回结构不变（仍返回 `approval_policy_id`）。
- 审批流消费（T02b，分开验收）：若 `attendance_approval_service` 当前提交链路不读取 `approval_policy_id`，本轮先保留字段返回与校验，不盲改审批路由；后续确认 `approval_workflow_service`/`document_approval_service` 支持按策略 id 指定后再接线，并在 YAML 描述标注“当前仅校验与返回”。

**验收**
- 新建/更新考勤组：`approval_policy_id` 指向本租户 active 策略 → 通过；指向不存在/他租户/非 active → 返回声明错误；
- `record_validations` 单测覆盖 `exists_in` 的正向、缺失、跨租户、无数据源；既有 `validations` 规则零回归；
- 现有考勤组测试夹具补齐审批策略行（或调整断言）；读取悬空引用抛 `APPROVAL_POLICY_MISSING`。

#### T03 生效日期与状态生命周期统一

**范围**：`absence_type`、`absence_reason`、`attendance_punch_rule` 增加 `effective_from`/`effective_to`；`attendance_group`/`absence_plan`/`absence_accrual_rule`/`piece_rate_rule` 已有字段不动；`calendar` 不改头字段（按日期由 `calendar_day` 表达）。

**字段与元数据**
- 三个对象新增 `effective_from`、`effective_to`（`type: date`、`nullable: true`、`db_column` 同名、`ui.fieldGroup: 有效期`、`hidden_in_list: true` 或列表可选）；
- 字段描述写死语义：`NULL` = 不限（不设起点/终点），与 `absence_accrual_service` 现有查询语义一致；
- 三个对象增加 `validations: [{field: effective_to, rule: min, other_field: effective_from, message: 结束日期不得早于开始日期}]`；form/detail 加入有效期区域；
- 顶部注释统一：“时点有效性 = status=active 且 (effective_from 为空或 <= 业务日期) 且 (effective_to 为空或 >= 业务日期)；status 只表生命周期/停用”。

**服务逻辑**
- `attendance_group_service.resolve_rules`：加载 `attendance_punch_rule` 的 `effective_from/to`，`resolve_rules(conn, tenant_id, group_id, work_date=None)` 按 `work_date`（默认今日）判定，失效抛 `PUNCH_RULE_NOT_EFFECTIVE`；调用方（排班/打卡/日结）传业务日期或保持默认；
- `absence_reason_service.validate_reason_reference`：增加可选 `work_date` 参数，校验状态与生效区间；`attendance_approval_service` 请假提交 `pre_check` 传申请日期；
- 不新增第二套规则引擎；复用各服务现有 SQL 条件。

**验收**
- `effective_to < effective_from` 在写入口被拒；`NULL` 起始/结束合法；
- 过期原因在请假提交时被拒（`ABSENCE_REASON_INACTIVE` 或新增 `ABSENCE_REASON_NOT_EFFECTIVE`，错误码在 owner 常量定义）；过期打卡规则 `resolve_rules` 抛 `PUNCH_RULE_NOT_EFFECTIVE`；
- 存量种子 `effective_from=NULL` 行为不变（长期有效），现有测试零回归。

#### T04 菜单与默认权限补齐

**改动文件**
- `meta/schemas/absence_reason.yaml`、`meta/schemas/piece_rate_rule.yaml`、`meta/schemas/piece_rate_record.yaml`（补 `ui_view_config.menu` 与三态）
- `meta/scripts/init_menu_permissions.py`（`MIGRATION_OWNED_MENUS` 登记）
- 迁移 `v622`（菜单行 + `menu_permissions` 行 + 权限存在性 + 默认授权）
- 测试：新增迁移/菜单权限测试（按现有迁移测试目录规范）

**菜单定义（parent 均为 `time-attendance`）**

| menu_code | menu_name | menu_path | required_permissions | sort_order |
|---|---|---|---|---|
| `att-absence-reason-list` | 请假原因 | `/time-attendance/absence-reasons` | `["absence_reason:read"]` | 55（假别之后） |
| `att-piece-rate-rule-list` | 计件单价规则 | `/time-attendance/piece-rate-rules` | `["piece_rate_rule:read"]` | 200 |
| `att-piece-rate-record-list` | 计件记录 | `/time-attendance/piece-rate-records` | `["piece_rate_record:read"]` | 210 |

- 三个 YAML 的 `ui_view_config.menu` 声明展示字段（`code/label/route/icon/color/sort_order/parent`）；`absence_reason` 保持 `skip_auto_menu: true` 并显式声明 menu（与 `absence_type` 对齐，解决 SS-12）；
- `MIGRATION_OWNED_MENUS` 追加上述 3 个 code，防步骤 7.5 清理；
- v622 使用 `_seed_helper.ensure_menu(..., group_code='time-attendance')` 幂等写 `menus`+`menu_permissions`；使用 `ensure_permissions` 补齐缺失权限码（只补库中不存在的 owner 权限码，不删除既有权限）；
- 默认授权：按 `permission_sets.code` 查找系统管理员/HR 权限集（不写死 id；查不到则跳过并在 verify 输出告警），幂等授予：
  - 菜单读权限：`absence_reason:read`、`piece_rate_rule:read`、`piece_rate_record:read`；
  - 配置写权限：对应 `create/update`；
  - 动作权限：`absence_request:submit/approve/reject/cancel`、`absence_plan:carryover/expire`、`absence_accrual_rule:run`（按角色拆分：员工角色仅 submit/cancel，管理者/HR 才给 approve/reject/carryover/expire/run；若当前库无角色定义则只登记权限不强制授权）。

**验收**
- 迁移后 `menus` 与 `menu_permissions` 各新增 3 行且 `is_active=1`；再跑 `init_menu_permissions` 后菜单不消失（7.5/7.6 清理不命中）；
- 管理员角色菜单可见，普通配置角色按授权可见；权限集菜单/动作授权有测试断言；
- 不预置 `absence_reasons` 业务数据（遵守 R1 T3）。

#### T05 演示租户初始化种子与日历幂等约定

**改动文件**
- 迁移 `v622`（演示租户初始化块）
- 测试：迁移幂等/verify 测试

**种子内容（仅 tenant_id=1，按 code 幂等）**
- 前提探测：存在至少 1 个 `orgs`、1 个 active `employees`、1 个 active `calendar`；任一不存在则整块 SKIP 并打印原因（不失败）。
- `shift`：`DAY-STD`（标准白班，08:30–17:30，`break_minutes=60`，`shift_type=regular`，`org_id` 取首个组织，`valid_from='2000-01-01'`）；
- `resource_group`：`WC-DEFAULT`（`group_kind=work_center`，`org_id` 取首个组织）；
- `attendance_group`：`GRP-DEFAULT`（`group_type=FIXED`、`work_time_system_id` 指向 `STANDARD`、`punch_rule_id` 指向 `DEFAULT`、`default_shift_id` 指向 `DAY-STD`、`calendar_id` 优先 `CAL-000001` 否则首个 active 日历、`work_location_id` 指向 `SITE-SH`（坐标为空允许）、`effective_from='2000-01-01'`、`status=ACTIVE`、`org_id` 取首个组织）；
- `attendance_group_member`：`group_id=GRP-DEFAULT`、`scope_type=EMPLOYEE`、`employee_id/scope_id=首个 active 员工`、`effective_from='2000-01-01'`；
- 不预置 `absence_reasons`、不修改 `absence_plans` 既有种子、不新建 `CAL-CN-STD`（主库已有 `CAL-000001` 中国基准日历，避免第二份基准；未来租户初始化统一按 `calendar.code` 幂等，不回改已执行 v491）。

**验收**
- 空库/缺基础数据：迁移 SKIP 不报错；演示库：迁移后 `attendance_groups` ≥1、考勤组成员 ≥1、`attendance_schedule_generator`/`resolve_group_id` 可解析演示员工；
- 连跑迁移两次无重复（按 `code`/业务键判重）；`verify` 通过；
- `resolve_rules` 返回 `STANDARD`/`DEFAULT`/`DAY-STD`/首个日历，且 `work_location_id=SITE-SH`。

#### T06 迁移登记、回归与文档收尾

- v622 迁移头部声明 `ALLOW_RAW_SQL`（如既有迁移规范要求）+ 幂等/rollback/verify；
- 重新生成/校验 schema 快照（`sync_schema --generate` 或项目既有等价命令），跑 migration drift 测试；
- 回归命令：
  - `python d:\filework\test.py --file meta/tests/service/attendance/test_attendance_group_service.py`
  - `python d:\filework\test.py --file meta/tests/service/attendance/test_attendance_punch_service.py`
  - `python d:\filework\test.py --file meta/tests/service/test_absence_reason_reference.py`
  - `python d:\filework\test.py --file meta/tests/service/record/test_record_validations.py`
  - `python d:\filework\test.py --file meta/tests/test_schema_migration_drift.py`
  - `python d:\filework\test.py --failed`
- 文档：更新本 spec 状态/验收记录；`python scripts/gen_specs_index.py` 校验索引；不在文档内复制菜单/权限/枚举清单。

### 9.4 P1 对象合同（实施前单独补实现 spec）

> 下列为对象级合同与元数据登记要求，不直接在本轮进迁移；落码前先补对应实现 spec 并评审枚举/权限/UI/服务 owner。

#### T07 假期资格 Profile 与计划分型

- 新对象 `absence_eligibility_profile`（表 `absence_eligibility_profiles`，按 `meta/schemas` 全量元数据）：
  - `code`（租户内唯一）、`name`、`org_id`、`min_service_days`/`max_service_days`、`min_weekly_hours`/`max_weekly_hours`、`gender_limit`（复用 `absence_gender_limit`）、`status`（复用 `active_status`）、`effective_from`/`effective_to`、审计字段；
  - UI list/form/detail 三态；权限 `{bo}:{action}` 由 YAML 动作/派生通道生成；新增菜单 `att-absence-eligibility-profile-list`（`time-attendance` 分组，`MIGRATION_OWNED_MENUS` 登记）。
- `absence_plan.yaml` 扩展：
  - `plan_kind` 枚举 `STANDARD/QUALIFICATION/DONATION/COMPENSATORY`（默认 `STANDARD`）；
  - `eligibility_profile_id` 引用新对象（`value_help` bo，写入校验）；
  - `accrual_term` 枚举 `CALENDAR_YEAR/ANNIVERSARY/PLAN_YEAR/FIXED`（默认 `CALENDAR_YEAR`）与 `plan_year_start_month`（integer，1–12）；
  - `eligibility_scope` 标注 deprecated：从 UI 隐藏/只读，服务优先读取 `eligibility_profile_id`；清理旧列另开迁移，避免同版本双源。
- 枚举：`absence_plan_kind`、`absence_accrual_term` 写入 YAML `enum_values` + 迁移 `ensure_enum_types`（v623）。
- 服务：新增 `absent_eligibility_service.py` 或在 `absence_ops_service` 之前 `pre_check` 评估（按雇佣/工龄/工时/组织范围匹配）；请假提交 pre_check 与应计作业调用同一评估函数；单位一致性先做“计划/假别单位必须一致”硬校验，换算公式对象后置。

#### T08 时间录入码与成本维度

- 新对象 `time_entry_code`（表 `time_entry_codes`）：
  - `code`（唯一）、`name`、`category` 枚举（`WORK/OVERTIME/ABSENCE/MANUAL`）、`unit` 枚举（`DAY/HOUR/MINUTE`）、`status`、`effective_from/to`、审计字段；
  - UI 三态 + 菜单 `att-time-entry-code-list`（`time-attendance` 分组，`MIGRATION_OWNED_MENUS` 登记）；权限派生 `{bo}:{action}`。
- `attendance_payroll_input_line.yaml` 扩展：
  - `time_entry_code_id`（integer nullable，`value_help` bo `time_entry_code`）；
  - `project_id`（integer nullable，`value_help` bo `project`）；
  - UI 分组与 detail tab 增加字段；`attendance_payroll_export_service` 透传可选字段；未填时保持现状 null。
- 薪资项：`attendance_payroll_input_line.item_code` 保持 B1 静态枚举+字典集合相等守卫，不改动态字典；若业务要求租户自定义工资项，先由薪酬 owner 决策是否解除列级 CHECK 并改引用 `payroll_item.source_item_code`。

#### T09 计算规则对象化与排班进阶（仅登记，需独立 spec）

- `time_calculation_group` / `time_calculation_rule` / `time_accumulator` 与 attestation：涉及多政策、优先级、累加器、工会/集体协议规则，必须独立 spec 定义规则表达式与执行引擎，不在本轮建表；
- `shift_skill_requirement`（复用 `person_skill`/`qualification_holding`）与 `labor_demand` / `open_shift` / `shift_preference` / `schedule_score`：属排班需求/供给方向，独立 spec 评审后再落；
- 以上对象不得以“顺手加表”方式并入 v622/v623。

### 9.5 本方案明确不做

- 不新建第二套站点/地址/日历/班次/审批策略/薪资项/排班模板表；
- 不改历史已执行迁移 v491；不补种第二个中国基准日历；
- 不把 `location.calendar_id` 接入考勤默认日历；
- 不修复/重构审批流引擎本身，仅做策略引用校验与读取 fail-closed；审批流按组策略路由待确认接口后再单独接线；
- 不预置 `absence_reason` 业务原因（租户自维护，遵循 R1）；
- P2 相邻域（项目成本/WMS 效率）不进入本实现方案。

### 9.6 P0 验收记录（2026-12-19）

- 实现分支：`agent/hcm-labor-p0`（worktree `../hcm-labor-p0-worktree`），迁移 `v622__hcm_labor_master_data_p0.py`。
- T01：考勤组/打卡记录新增 `work_location_id`；`resolve_rules` 装载并 fail-closed 校验站点与坐标完整性；打卡服务消费站点坐标（Haversine + `gps_radius_m`）、`is_mock_location`、`wifi_bssids`、`device_ids`，并写入站点快照。
- T02：`record_validations` 新增 `exists_in`（表/列/过滤/租户隔离，缺 `data_source` fail-closed），所有写入口传递数据源；`attendance_group.yaml` 声明 `approval_policy_id exists_in`，`resolve_rules` 读取时校验 active 策略。
- T03：`absence_types` / `absence_reasons` / `attendance_punch_rules` 增加 `effective_from/to`（NULL=不限）与 `effective_to >= effective_from` 校验；打卡规则装载、请假原因提交（按申请开始日期）接入时点有效性判定。
- T04：补齐 `att-absence-reason-list` / `att-piece-rate-rule-list` / `att-piece-rate-record-list` 菜单（由 v622 迁移 `ensure_menu(group_code='time-attendance')` 写入，YAML 只保留 `skip_auto_menu: true`，与 v501 HCM 菜单口径一致）、`MIGRATION_OWNED_MENUS` 登记与 v622 菜单/权限/默认授权（按 `permission_sets.code` 查找）。
- T05：v622 幂等播种演示租户（tenant 1）`DAY-STD` / `WC-DEFAULT` / `GRP-DEFAULT` / 首个 active 员工成员；前置数据缺失时跳过；不预置 `absence_reasons`，不新增第二个基准日历。
- T06：受影响单测（4 个服务/校验测试文件 + v622 迁移测试）全部通过；`test_schema_migration_drift.py` 3 通过 1 跳过（隔离项）；Schema 快照已重新生成。

### 9.7 P1 验收记录（2026-12-19）

- 实现规格：[spec-hcm-labor-p1-implementation-2026-12-19.md](spec-hcm-labor-p1-implementation-2026-12-19.md)；提交 `a66aa639`（分支 `agent/hcm-labor-p0`），迁移 `v623__hcm_labor_master_data_p1.py`。
- **T07**：新增 `absence_eligibility_profile` 对象（表/枚举/菜单/权限齐全；菜单由 v623 迁移写入 + `MIGRATION_OWNED_MENUS` 登记，YAML 只 `skip_auto_menu: true`）；`absence_plan` 增加 `plan_kind / eligibility_profile_id / accrual_term / plan_year_start_month`，`eligibility_scope` 标记废弃并保持服务兜底；新增 `absence_eligibility_service`（`evaluate_profile` / `evaluate_eligibility` / `evaluate_plan_eligibility`），接入请假提交 `pre_check` 与应计作业过滤（同一评估函数）。
- **T08**：新增 `time_entry_code` 对象（表/枚举/菜单/权限齐全；菜单同 T07 口径）；`attendance_payroll_input_line` 增加 `time_entry_code_id / project_id`，导出服务 `add_payroll_line` 透传、`LINE_DTO_KEYS` 与导出 DTO 追加两键（未填为 None）。
- **T09**：方向仅在 §9.4 登记，本轮未建表。
- 验证：P1 受影响单测 6 个文件 148 passed；`test_schema_migration_drift.py` 3 passed 1 skipped；`test_permission_single_source.py` 2 passed；schema / PG 快照与 `tenant_tables_generated.py` 已重生成；`gen_specs_index.py` 已更新 `INDEX.md`。
- 已知非本轮问题：`test_ui_view_config_schema.py` 因存量 `decision_variant.yaml` 的 `inputNumber` widget 失败（基线已存在，未改）。

### 9.8 合并前补充校验（2026-12-19）

- **菜单声明修正（P0/P1 共用）**：5 个 HCM 菜单（请假原因 / 计件规则 / 计件记录 / 假期资格条件 / 时间录入码）原先在 YAML 写 `ui_view_config.menu`，而 `init_menu_permissions._apply_yaml_menu_declarations` 要求该 menu_code 必须存在于脚本 `system_menus`，否则 `create_app()` 启动抛 `ValueError`（由 `test_bo_api_value_help_guard.py` 触发暴露）。按 v501 HCM 口径修正：YAML 仅保留 `skip_auto_menu: true`，菜单展示字段由 v622/v623 迁移 `MENUS` + `ensure_menu` 落库，`MIGRATION_OWNED_MENUS` 保留登记。
- **表/列探测走 SSOT**：移除 `absence_eligibility_service` / `attendance_group_service` / `attendance_payroll_export_service` 的 `PRAGMA table_info`，改用 `meta.core.repository_support.column_exists`（PRAGMA 棘轮新增文件列表不再含我方文件）。
- **租户护栏账本同步**：新增 `absence_eligibility_profiles` / `time_entry_codes` 两张 `tenancy: tenant` 表导致 `TENANT_SCOPED_TABLES` 指纹变化；已更新 `tenant_raw_sql_baseline.json` 指纹，并在 business / meta_other 序列各追加一条 `rebaseline` 记录（新增 raw SQL 均带 `tenant_id`，基线数值不变）。
- **补充验证**：P0/P1 受影响 8 个测试文件 204 passed；v622/v623 迁移测试通过；`test_tenant_scope_fingerprint_matches_ledger`、`test_bo_api_value_help_guard.py`（7 passed，启动路径恢复）、`test_permission_single_source.py`、`test_hcm_menu_coverage.py`、`test_schema_migration_drift.py` 通过；`test_ui_view_config_schema.py` 仅剩存量 `decision_variant.yaml` 失败；分层/状态写/投影写/PRAGMA/租户路径等棘轮失败均为既有存量，未由本轮引入（核对了新增文件列表与新 import 行）。

---

## 10. 参考文档

- [HCM 后续模块路线图](roadmap-hcm-2026-12-10.md)
- [HCM 考勤与假勤实施规格](spec-hcm-attendance-leave-2026-12-10.md)
- [HCM 考勤/假期 Phase A 遗留项规格](spec-hcm-attendance-residuals-2026-12-11.md)
- [HCM 计件规格](spec-hcm-piece-rate-2026-12-11.md)
- [HCM 薪酬输入规格](spec-hcm-payroll-b1-2026-12-12.md)
- [业务对象关系元模型（单一事实规范）](spec-bo-relation-metamodel-single-fact-2026-11-12.md)
- [HCM 合规子域](spec-hcm-compliance-subdomain-2026-12-09.md)
- [Workday 劳动力管理研究](research-workday-workforce-management-2026-12-05.md)
- [Oracle Fusion 劳动力管理研究](research-fusion-workforce-management-2026-12-05.md)
- [SAP 劳动力管理研究](research-sap-workforce-management-2026-12-05.md)
- [Oracle Fusion 考勤深度研究](research-fusion-attendance-2026-12-10.md)
