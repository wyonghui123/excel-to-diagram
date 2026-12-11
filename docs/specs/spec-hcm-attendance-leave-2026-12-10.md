# HCM 考勤与假勤（Attendance & Leave）：实施规格

> v1.6 · 2026-12-11 · 性质：**实现规格（Phase A / A1–A6）**
> 状态：草案（Q1–Q8 已定稿；P0 对标补充已回填；单一事实审视见 §11；元数据模型驱动审视与实现细化见 §12；实现后复核见 §12.9，未纳入缺口见 §12.10；P1 落地记录见 §12.11）
> 上游：
> - [HCM 后续模块路线图](roadmap-hcm-2026-12-10.md) §5 Phase A
> - [考勤假勤拍板建议](decision-hcm-attendance-2026-12-10.md)（Q1–Q8 决策依据）
> - [Oracle Fusion 考勤深研](research-fusion-attendance-2026-12-10.md)
> - [Workday 考勤深研](research-workday-attendance-2026-12-10.md)
> - [中国头部考勤产品研究](research-cn-attendance-products-2026-12-10.md)
> - [全球与亚洲头部考勤产品研究](research-global-attendance-products-2026-12-10.md)（P0 遗漏补充清单）
> - [HCM 合规子域](spec-hcm-compliance-subdomain-2026-12-09.md)（单一事实 / 日期权威 / 状态派生口径）
> 范围：考勤组、打卡采集、排班、假勤额度、请假审批、加班与调休、日/周期结果、薪资输入导出。
> 非范围：完整薪税引擎、社保/个税计算、需求预测与运筹排班、考勤硬件固件、门禁闸机控制。
> 变更：v1.6 落地 P1 缺口 H11–H14 与 S35 / S36（§12.11：批号核销 / 工龄口径 / 取整口径 / 作业状态归一与调休键对齐 / 资格范围未实现键拒绝 / remark 前缀受控）；v1.5 实现后复核补充 S28–S37 与 P1 缺口登记（§12.9 / §12.10）；v1.4 实现方案单一事实复核（§12.8，S17–S26）：调休状态改纯派生、`ot_type` 改映射快照、审批状态改回调投影、导出状态加原子不变量、启停枚举去重、请假数量与量纲单点收敛；v1.3 元数据模型驱动审视（§12，H1–H10）+ 实现方案细化（逐 schema / 枚举 / JSON 契约 / 种子 / 迁移 / fail-closed）+ 复用既有 `calendar`；v1.2 回填 P0 对标补充（补签限额 / 宽限与取整 / 周期轮班 / 离线与防作弊 / 加班上限 / 津贴）+ 单一事实审视（§11）；v1.1 收口 Q1–Q8（结论见 §10，依据见 decision-hcm-attendance-2026-12-10.md）；v1.0 首版，对象命名与边界按「复用既有班次资产 + 原始/派生事实分层」确定。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 契约 | 落地方式 |
|---|---|---|
| K1 | **考勤组是一级规则容器** | 人员范围、打卡方式、工时制度、班制、假期策略、审批策略全部挂 `attendance_group`，不逐人配置 |
| K2 | **原始打卡不可变** | `attendance_punch_record` 只追加；日结果、周期汇总可重算，薪资只读汇总 |
| K3 | **假勤是账户体系** | `absence_type`（政策）+ `absence_plan`（账户）+ `absence_ledger`（事实）+ `absence_request`（事件）；**不建可写余额表** |
| K4 | **调休独立台账** | `comp_time_ledger` 与加班费两条链；同一加班只能二选一 |
| K5 | **排班复用既有资产** | 复用 `shift` / `calendar_shift` / `employee_shift_assignment`；新增日实例 `attendance_schedule` 与非周循环模式 `attendance_shift_pattern` |
| K6 | **工时制度显式建模** | `attendance_work_time_system`：STANDARD / COMPREHENSIVE / NON_FIXED / FLEXIBLE / FIELD，规则参数化 |
| K7 | **节假日复用平台日历** | 复用 `calendar` + `calendar_day`；考勤侧按「周掩码 + 例外日」派生 WORKDAY / REST / HOLIDAY / MAKEUP_WORKDAY，不新建平行日历对象（§12 H1） |
| K8 | **薪资只做输入** | Phase A 产出 `attendance_payroll_input(_line)`，不自研薪税引擎 |
| K9 | **人脸合规** | 人脸仅作可选验证；`consent` 单独记录，必须提供定位/WiFi/设备等替代方式 |
| K10 | **日期为权威、状态为派生** | 日结果状态、假期余额、调休余额读时计算；过期由作业追加台账事实，不改历史行 |
| K11 | **状态变更只写事件** | `attendance.*` / `absence.*` / `overtime.*` 事件登记 `event_names`，下游订阅 |
| K12 | **多租户与数据范围** | 所有新表带 `tenant_id` + `org_id`；考勤组 + 主管链双重数据范围；raw SQL 零容忍 |
| K13 | **元数据驱动** | 新对象一律 `meta/schemas/*.yaml` + 枚举注册 + 迁移 + `sync_schema --generate` 快照 |

---

## 1. 模块划分

| 模块 | 名称 | 职责 | 核心对象 | 依赖 |
|---|---|---|---|---|
| M1 | 考勤组织与规则 | 考勤组、成员范围、打卡规则、工时制度、节假日 | `attendance_group` / `_member` / `_punch_rule` / `_work_time_system` + 复用 `calendar` / `calendar_day` | 组织、任职、员工 |
| M2 | 打卡采集 | 多端打卡、设备流水、去重、原始记录 | `attendance_punch_record` | M1、设备/开放接口 |
| M3 | 排班 | 周期排班、轮班模式、日实例、发布、换班（Phase A+） | `attendance_schedule` / `attendance_shift_pattern` + 既有 `shift` / `employee_shift_assignment` | M1、日历 |
| M4 | 假勤 | 假期类型、计划、应计、台账、申请、证明 | `absence_type` / `_plan` / `_accrual_rule` / `_ledger` / `_request` / `_request_day` / `_certification` | M1、审批流、`person_document` |
| M5 | 加班与调休 | 加班申请、认定、加班费/调休、调休台账 | `overtime_request` / `overtime_record` / `comp_time_ledger` | M3、M4、日历 |
| M6 | 结果与薪资 | 日结果、周期汇总、薪资输入批次 | `attendance_daily_result` / `_period_summary` / `_payroll_input` / `_payroll_input_line` | M2/M3/M4/M5 |
| M7 | 合规与审计 | 节假日合规、人脸同意、操作审计、异常申诉 | 复用 `audit_aspect` + `consent` 记录 | M1–M6 |
| M8 | 自助与审批 | 员工查班表/余额/打卡、主管审批、补签 | 复用自助门户与审批流 | M1–M5 |

**模块边界**：M1 只做配置；M2 只写原始事实；M3 只做计划；M4/M5 做账户与审批；M6 只做派生与导出。任何模块不得跨层直接改写上游事实。

---

## 2. 对象模型

> 字段为业务核心字段，完整 YAML 以 `meta/schemas/` 为准；所有对象默认含 `id / tenant_id / org_id / created_at / updated_at / created_by / updated_by`。

### 2.1 M1 考勤组织与规则

#### `attendance_group`（考勤组）

| 字段 | 类型 | 说明 |
|---|---|---|
| code | string | 组编码，租户内唯一 |
| name | string | 组名称 |
| group_type | enum | FIXED / ROSTER / FREE / FIELD |
| work_time_system_id | FK | 工时制度 |
| default_shift_id | FK | 默认班次（固定班制使用）；仅缺省值，实际排班以 `attendance_schedule` 为准（§11 S11） |
| calendar_id | FK | 节假日日历 |
| punch_rule_id | FK | 打卡规则 |
| approval_policy_id | FK | 审批策略 |
| effective_from / effective_to | date | 生效区间 |
| status | enum | DRAFT / ACTIVE / INACTIVE |

唯一键：`(tenant_id, code)`；同一员工同一日期只能属于一个 ACTIVE 组（服务层校验 + 成员区间约束）。

#### `attendance_group_member`（考勤组成员）

| 字段 | 类型 | 说明 |
|---|---|---|
| group_id | FK | 考勤组 |
| employee_id | FK | 员工 |
| scope_type | enum | EMPLOYEE / ORG / POSITION / TAG |
| scope_id | integer | 范围对象 ID（EMPLOYEE 时等于 employee_id） |
| effective_from / effective_to | date | 生效区间 |

唯一键：`(group_id, scope_type, scope_id, effective_from)`；ORG/POSITION 范围在运行时展开，不落成员明细。

#### `attendance_punch_rule`（打卡规则）

| 字段 | 类型 | 说明 |
|---|---|---|
| code / name | string | 规则标识 |
| methods | json | 允许方式：GPS / WIFI / BLE / FACE / DEVICE / REMOTE |
| gps_radius_m | integer | 定位半径（默认 100，参考 Workday 建议） |
| wifi_bssids | json | 允许的 WiFi BSSID 列表 |
| device_ids | json | 允许的考勤机 |
| allow_before_minutes | integer | 班次开始前允许打卡分钟数 |
| allow_after_minutes | integer | 班次结束后允许打卡分钟数 |
| is_face_required | boolean | 是否强制人脸（默认 false） |
| is_face_consent_required | boolean | 是否要求单独同意（默认 true） |
| rounding_mark_minutes / rounding_break_minutes | integer | 取整标记 / 断点 |
| is_round_to_schedule | boolean | 打卡先对齐班次边界再取整（默认 false；true 时忽略断点取整，见 §11 S8） |
| late_grace_minutes / early_grace_minutes | integer | 迟到 / 早退宽限（默认 0，见 §11 S9） |
| makeup_max_days_after | integer | 补签最晚可追溯天数（默认 3） |
| makeup_max_times_per_month | integer | 每人每月补签次数上限（默认 3） |
| makeup_max_minutes | integer | 补签累计分钟上限（按人/月） |
| makeup_escalate_after | integer | 超过次数上限后升级审批层级（0=不升级） |
| status | enum | ACTIVE / INACTIVE |

**约束**：`is_face_required=true` 时 `methods` 必须至少包含一个非人脸方式（合规替代）；`allow_before_minutes / allow_after_minutes` 是打卡**接受窗口**，与 `late_grace_minutes / early_grace_minutes` 的**判定容差**语义不同，不得互相替代。

#### `attendance_work_time_system`（工时制度）

| 字段 | 类型 | 说明 |
|---|---|---|
| code / name | string | 制度标识 |
| system_type | enum | STANDARD / COMPREHENSIVE / NON_FIXED / FLEXIBLE / FIELD |
| cycle_type | enum | DAY / WEEK / MONTH / QUARTER / YEAR（综合工时） |
| standard_daily_minutes | integer | 标准日工时（默认 480） |
| standard_weekly_minutes | integer | 标准周工时（默认 2400） |
| ot_daily_threshold_minutes | integer | 日加班阈值 |
| ot_weekly_threshold_minutes | integer | 周加班阈值 |
| ot_rates | json | 工作日/休息日/法定节假日倍率（1.5 / 2.0 / 3.0）；节假日日历可覆盖（§11 S2） |
| ot_cap_minutes_per_day / _week / _month / _quarter | integer | 加班上限，仅预警不阻断（默认 0=不限制；月上限参考 2160 分钟 = 36h） |
| allowance_rules | json | 班次/夜班/岗位津贴：`[{code, basis: HOUR/SHIFT/DAY, amount, effective_from}]` |
| day_start_time | time | 工作日起点（跨夜班定义，默认 00:00） |
| approval_no | string | 综合/不定时工时审批文号 |
| approval_valid_to | date | 审批有效期 |
| effective_from / effective_to | date | 生效区间 |

#### 节假日日历（复用 `calendar` / `calendar_day`）

| 事项 | 落法 |
|---|---|
| 日历头 | 复用 `calendar`（`code` / `name` / `country_id` / `day_mask_*`），考勤组 `calendar_id` 指向它 |
| 法定节假日 | `calendar_day.day_type=statutory_holiday`（本期追加的附加枚举值，用于区分 3.0 倍率） |
| 其他非工作日 | `calendar_day.day_type=holiday`（企业停产日 / 额外休息，沿用既有语义） |
| 调休上班日 | `calendar_day.day_type=workday`（沿用既有语义） |
| 倍率覆盖 | `calendar_day` 新增可空列 `ot_rate`；空时按派生日类型取 `attendance_work_time_system.ot_rates`（§11 S2） |
| 派生日类型 | 服务派生 `WORKDAY / REST / HOLIDAY / MAKEUP_WORKDAY`，不新增存储枚举（§12 H1） |

唯一键：`(calendar_id, date)`（沿用 `idx_calendar_day_unique`）。本期只给既有对象加 1 个可空列 + 1 个附加枚举值，不新建表；启用前用幂等数据迁移把既有 `holiday` 中的法定节假日订正为 `statutory_holiday`。

### 2.2 M2 打卡采集

#### `attendance_punch_record`（原始打卡）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id | FK | 员工 |
| punch_time | datetime | 打卡时间（带时区） |
| punch_type | enum | IN / OUT / UNKNOWN |
| method | enum | GPS / WIFI / BLE / FACE / DEVICE / REMOTE / MANUAL |
| group_id | FK | 当时命中的考勤组（冗余快照，不作为当前归属依据，§11 S12） |
| location_lat / location_lng | decimal | 定位（可空） |
| wifi_bssid | string | WiFi 标识（可空） |
| device_id | string | 考勤机/设备 |
| device_fingerprint | string | 客户端设备指纹（防代打卡，可空） |
| ip_address | string | 打卡来源 IP（审计/风控，可空） |
| is_mock_location | boolean | 定位是否被识别为模拟/篡改（默认 false） |
| photo_document_id | FK | 现场照片，复用 `person_document`（可空） |
| source | enum | APP / KIOSK / DEVICE / API / MANUAL |
| external_id | string | 外部流水号，用于幂等 |
| client_uuid | string | 客户端本地唯一号，离线补传时保证幂等（可空） |
| is_offline | boolean | 是否离线采集后补传（默认 false） |
| synced_at | datetime | 补传到服务端时间（可空） |
| consent_id | FK | 人脸/定位同意记录 |
| raw_payload | json | 原始报文（审计用） |
| status | enum | VALID / INVALID / DUPLICATE |

去重键按**优先级短路**（命中任一即判 `DUPLICATE`，不继续比对）：① `(tenant_id, source, external_id)` → ② `(tenant_id, client_uuid)`（非空时）→ ③ `(employee_id, punch_time, method)`。①② 为数据库唯一索引（硬约束，§6.4），③ 为服务层短窗校验（无唯一索引，容忍离线迟到补传）。`status` 在写入路径一次性固化，落库后因 append-only 不再变更（§11 S16 / §12.8 S24）。

### 2.3 M3 排班

#### `attendance_schedule`（日排班实例）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id | FK | 员工 |
| work_date | date | 工作日期（按 `day_start_time` 归属） |
| group_id | FK | 考勤组 |
| shift_id | FK | 复用 `shift` |
| seq | integer | 同日多班次序号 |
| pattern_id | FK | 生成来源轮班模式（可空，§2.3.1） |
| planned_start / planned_end | datetime | 计划起止（含跨夜）；发布时从 `shift` 快照，模板变更不回溯（§11 S3） |
| break_minutes | integer | 计划休息；同样为发布快照 |
| source | enum | PATTERN / MANUAL / TEMPLATE / IMPORT / SWAP |
| status | enum | DRAFT / PUBLISHED / CANCELLED / COMPLETED |
| published_at | datetime | 发布时间 |

唯一键：`(employee_id, work_date, seq)`。

#### `attendance_shift_pattern`（周期轮班模式，新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| group_id | FK | 考勤组 |
| code / name | string | 模式标识 |
| cycle_days | integer | 循环天数（如 4 班 3 运转 cycle_days=4；做二休二 cycle_days=4） |
| pattern_json | json | 每循环日班次：`[{day_index, shift_id, is_rest}]` |
| anchor_date | date | 循环起点（用于推算某人某日落在第几个循环日） |
| effective_from / effective_to | date | 生效区间 |
| status | enum | DRAFT / ACTIVE / INACTIVE |

唯一键：`(group_id, code)`；同一员工同一日期只能命中一个 ACTIVE 模式。

#### 复用关系

- `shift`：班次时段模板（起止、休息、跨夜）；
- `calendar_shift`：日历侧产能班次，不用于人员排班；
- `employee_shift_assignment`：周期性排班规则（星期掩码 + 生效区间），只能表达「每周固定星期」；**无法表达四班三运转/做二休二等非周循环**，此类由 `attendance_shift_pattern` 生成；
- `attendance_shift_pattern`：循环日模式（`cycle_days` + `anchor_date`），由服务按 `work_date` 推算 `day_index = (work_date - anchor_date) mod cycle_days` 生成日实例；
- 换班/开放班次在 Phase A+ 新增 `attendance_shift_swap`，本期仅预留 `source=SWAP`。

### 2.4 M4 假勤

#### `absence_type`（假期类型）

| 字段 | 类型 | 说明 |
|---|---|---|
| code / name | string | 类型标识（年假/病假/事假/婚假/产假/育儿假/护理假/调休） |
| unit | enum | DAY / HOUR |
| is_paid | boolean | 是否带薪 |
| is_certification_required | boolean | 是否需证明 |
| certification_due_days | integer | 证明提交期限 |
| max_days_per_request | decimal | 单次上限 |
| min_unit | decimal | 最小申请单位（0.5 天 / 1 小时） |
| payroll_effect | enum | NONE / PAY / DEDUCT |
| gender_limit | enum | ANY / MALE / FEMALE |
| status | enum | ACTIVE / INACTIVE |

#### `absence_plan`（假期计划/账户）

| 字段 | 类型 | 说明 |
|---|---|---|
| code / name | string | 计划标识 |
| absence_type_id | FK | 假期类型 |
| accrual_rule_id | FK | 应计规则 |
| ceiling | decimal | 余额上限（单位同 `absence_type.unit`，§11 S10） |
| carryover_limit | decimal | 结转上限（单位同上） |
| carryover_expire_month | integer | 结转失效月份（如次年 3 月） |
| negative_limit | decimal | 允许负余额上限（0=不允许负余额；单位同上） |
| eligibility_scope | json | 资格范围（组织/职位/雇佣类型/工龄） |
| effective_from / effective_to | date | 生效区间 |

#### `absence_accrual_rule`（应计规则）

| 字段 | 类型 | 说明 |
|---|---|---|
| frequency | enum | MONTHLY / SEMI_MONTHLY / BIWEEKLY / PAYROLL_PERIOD / YEARLY |
| amount | decimal | 每周期授予量 |
| basis | enum | FIXED / TENURE_BAND / SERVICE_DAYS / ATTENDANCE |
| tenure_bands | json | 工龄分档：`[{min_years, amount}]`（5/10/15 天） |
| proration | enum | NONE / BY_SERVICE_DAYS / BY_CALENDAR_DAYS |
| max_per_year | decimal | 年度上限 |
| effective_from / effective_to | date | 生效区间 |

`basis` 是**声明域**（配置可预先选择的合法取值）；实现域另记能力矩阵（§12.9 S30）：当前只实现 `FIXED` / `TENURE_BAND`。`SERVICE_DAYS` / `ATTENDANCE` **不写台账、不臆造算法**，运行期计入 `skipped(UNSUPPORTED_BASIS)` 并汇总 `unsupported[{rule_id, basis}]`，由动作 / 作业回执提示「口径待定」。

#### `absence_ledger`（假期事实台账，append-only）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id | FK | 员工 |
| plan_id | FK | 假期计划 |
| event_type | enum | GRANT / USE / ADJUST / EXPIRE / ENCASH / REVERSE |
| quantity | decimal | 数量（正负号表达方向） |
| unit | enum | DAY / HOUR |
| effective_date | date | 生效日期 |
| expire_date | date | 过期日期（授予时） |
| source_type | enum | ACCRUAL_JOB / REQUEST / OVERTIME / MANUAL / MIGRATION |
| source_id | integer | 来源单据 ID |
| remark | string | 备注 |

唯一键（真源见 §12.4.2）：`(source_type, source_id, event_type, employee_id, plan_id, effective_date, batch_id)`。**3 列不足**：应计 / 到期为批量作业，一次写多员工、多计划且 `source_id=0`（无来源单据），3 列会互相覆盖（§12.9 S28）。`batch_id`（H11）：GRANT 行 = 自身 id（授予即批号，0 表示池化/无批号），USE / EXPIRE / ENCASH / REVERSE 记录所核销的 GRANT id；幂等键含批号才能支持同日同员工同计划多批授予。余额 = `SUM(quantity)` 派生，不落表。

#### `absence_request` / `absence_request_day`

| 对象 | 关键字段 | 说明 |
|---|---|---|
| `absence_request` | employee_id / absence_type_id / plan_id / start_at / end_at / total_quantity / unit / reason / status / approver_id / approved_at | 一次请假申请 |
| `absence_request_day` | request_id / work_date / quantity / day_type / is_holiday / schedule_id | 按日拆分，用于余额扣减与考勤判定 |

`absence_request.status`：DRAFT → SUBMITTED → APPROVED → CANCELLED / REJECTED；APPROVED 后写 `absence_ledger(USE)`，取消写 `REVERSE`。

- **审批为外部真源**：`status` / `approver_id` / `approved_at` 是审批实例的本地投影，**唯一写者**是审批回调处理器（提交动作只写 DRAFT→SUBMITTED），通用 CRUD 更新一律拒绝（§12.8 S19）。
- **数量真源在明细**：`absence_request_day.quantity` 是真源，`total_quantity` 是同事务回填的只读汇总，任何写入前后须满足 `total_quantity = Σ quantity`（§12.8 S22）。
- **量纲换算单点**：明细的 DAY / HOUR 只在 `attendance_calc_service` 折算为分钟（HOUR → ×60；DAY → × `standard_daily_minutes`），`attendance_daily_result.leave_minutes` 不自行换算（§12.8 S25）。

#### `absence_certification`（证明）

| 字段 | 类型 | 说明 |
|---|---|---|
| request_id | FK | 请假申请 |
| required | boolean | 是否必需 |
| due_date | date | 提交期限 |
| document_id | FK | 复用 `person_document` |
| status | enum | PENDING / SUBMITTED / OVERDUE / WAIVED |

### 2.5 M5 加班与调休

#### `overtime_request`（加班申请）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id | FK | 员工 |
| work_date | date | 加班日期 |
| planned_minutes | integer | 申请时长 |
| ot_type | enum | WEEKDAY / REST_DAY / HOLIDAY；**由 `attendance_day_type` 映射后服务写入，不可申请时手选**（§12.8 S18） |
| reason | string | 事由 |
| comp_type | enum | PAY / COMP_TIME |
| status | enum | DRAFT / SUBMITTED / APPROVED / REJECTED / CANCELLED（审批实例投影，唯一写者为回调，§12.8 S19） |

#### `overtime_record`（加班认定）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id / work_date | FK/date | 人员与日期 |
| request_id | FK | 来源申请（可空，自动认定时为空） |
| approved_minutes | integer | 认定时长 |
| ot_type | enum | WEEKDAY / REST_DAY / HOLIDAY（同申请快照，§12.8 S18） |
| rate | decimal | 认定时倍率快照（1.5 / 2.0 / 3.0）；取值优先级 `calendar_day.ot_rate` > `ot_rates[映射键]`，认定后不随制度变更回溯（§11 S4 / §12.8 S23） |
| comp_type | enum | PAY / COMP_TIME |
| source | enum | REQUEST / AUTO |
| status | enum | CONFIRMED / REVERSED |

唯一键：`(employee_id, work_date, source, request_id)`。

#### `comp_time_ledger`（调休台账，append-only）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id | FK | 员工 |
| event_type | enum | EARN / USE / EXPIRE / ADJUST / REVERSE |
| minutes | integer | 分钟（正负号表达方向） |
| effective_date | date | 生效日期 |
| expire_date | date | 过期日期 |
| source_type | enum | OVERTIME / REQUEST / JOB / MANUAL |
| source_id | integer | 来源单据 |

余额 = `SUM(minutes)` 派生；`EARN` 与 `USE` 必须成对可追溯。`status`（ACTIVE / EXPIRED / USED）**不落库、无存储列**，读时按 `expire_date` 与已核销额度派生（与 `attendance_day_type` 同口径，§12.8 S17）；到期只追加 `EXPIRE` 事件，不回写历史行。

### 2.6 M6 结果与薪资

#### `attendance_daily_result`（日结果）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id / work_date | FK/date | 人员与日期 |
| group_id / schedule_id | FK | 考勤组与排班 |
| first_in_at / last_out_at | datetime | 首末打卡 |
| worked_minutes | integer | 净工时（扣除休息、取整后） |
| late_minutes / early_leave_minutes | integer | 迟到/早退 |
| absent_minutes | integer | 旷工/缺勤 |
| ot_minutes | integer | 加班（引用 `overtime_record`） |
| leave_minutes | integer | 请假（引用 `absence_request_day`） |
| result_status | enum | NORMAL / LATE / EARLY / ABSENT / MISSING_PUNCH / LEAVE / HOLIDAY / REST / FIELD |
| calc_version | integer | 计算版本，重算递增 |
| calc_at | datetime | 计算时间 |

唯一键：`(employee_id, work_date)`；重算不删行，更新 + `calc_version` 递增。`ot_minutes` 只从 `overtime_record.approved_minutes` 聚合，`leave_minutes` 只从 `absence_request_day` 按 §2.4 单点换算，二者均不在本表二次录入（§12.8 S25 / S26）。

#### `attendance_period_summary`（周期汇总）

| 字段 | 类型 | 说明 |
|---|---|---|
| employee_id | FK | 员工 |
| period_start / period_end | date | 周期 |
| period_type | enum | MONTHLY / PAYROLL_PERIOD / CUSTOM |
| scheduled_days / attended_days | integer | 应出勤/实际出勤 |
| worked_minutes / ot_minutes | integer | 工时/加班 |
| late_count / early_count / absent_days | integer | 异常统计 |
| leave_days | decimal | 请假天数 |
| comp_time_earned / comp_time_used | integer | 调休 |
| is_ot_cap_exceeded | boolean | 是否有周期加班超上限（只预警，§5.2） |
| status | enum | OPEN / CLOSED / EXPORTED |
| closed_at | datetime | 关账时间 |

唯一键：`(employee_id, period_start, period_end)`；CLOSED 后只允许通过重开流程修正。本表是**关账快照**，只由关账服务写，不由日结果实时同步（§11 S6）。

#### `attendance_payroll_input` / `_line`

| 对象 | 关键字段 | 说明 |
|---|---|---|
| `attendance_payroll_input` | period_start / period_end / group_id / version / status / exported_at / exported_by | 薪资输入批次 |
| `attendance_payroll_input_line` | batch_id / employee_id / item_code / quantity / unit / amount / source_type / source_id | 薪资输入行 |

`item_code` 示例：`ATT_WORK_MINUTES` / `ATT_OT_WEEKDAY` / `ATT_OT_REST_DAY` / `ATT_OT_HOLIDAY` / `ATT_NIGHT_SHIFT_ALLOWANCE` / `ATT_SHIFT_ALLOWANCE` / `ATT_FULL_ATTENDANCE` / `LEAVE_PAID_DAYS` / `LEAVE_UNPAID_DAYS` / `LATE_DEDUCTION`。

> 津贴类 `item_code` 由 `attendance_work_time_system.allowance_rules` 展开（规则 → 结果），**不新增 `earning_code` 字段**：单一事实是 `item_code`（§11 S14）。`amount` 仅固定金额项可填，计算型（分钟/天/次 × 费率）必须为空（§11 S7）。

---

## 3. 对象关系

```text
attendance_group 1 ──< attendance_group_member >── 1 employee
       │ 1
       ├── 1 attendance_punch_rule
       ├── 1 attendance_work_time_system
       ├── 1 calendar（复用）1 ──< calendar_day（例外日）
       ├── 1 ──< attendance_shift_pattern 1 ──< attendance_schedule
       └── 1 ──< attendance_schedule >── 1 shift
                       │
employee 1 ──< attendance_punch_record
employee 1 ──< attendance_daily_result 1 ── 1 attendance_schedule
employee 1 ──< attendance_period_summary 1 ──< attendance_payroll_input_line

absence_type 1 ──< absence_plan 1 ──< absence_accrual_rule
absence_plan 1 ──< absence_ledger >── 1 employee
employee 1 ──< absence_request 1 ──< absence_request_day
absence_request 1 ── 1 absence_certification ── 1 person_document
absence_request 1 ──< absence_ledger（USE / REVERSE）

employee 1 ──< overtime_request 1 ── 1 overtime_record
overtime_record 1 ──< comp_time_ledger（EARN）
absence_request 1 ──< comp_time_ledger（USE / REVERSE）
```

### 3.1 关系约束

| # | 约束 |
|---|---|
| R1 | 同一员工同一日期仅一个 ACTIVE 考勤组；跨组调岗按生效日期切分 |
| R2 | `attendance_schedule` 唯一 `(employee_id, work_date, seq)`；同日多班次用 seq 区分 |
| R3 | `attendance_punch_record` 唯一 `(tenant_id, source, external_id)`；`client_uuid` 非空时 `(tenant_id, client_uuid)` 唯一（离线补传）；两者皆空时按人员 + 时间 + 方式去重 |
| R4 | `attendance_daily_result` 唯一 `(employee_id, work_date)`；重算递增 `calc_version` |
| R5 | 台账幂等键 = `(source_type, source_id, event_type, employee_id, plan_id, effective_date, batch_id)`（§12.4.2 为真源），保证审批重试与批量作业重跑不重复记账；仅 3 列不足以区分同批多员工（§12.9 S28/S29；`batch_id` 见 H11 / §12.11） |
| R6 | `absence_request_day` 唯一 `(request_id, work_date)`；按日数量之和必须等于申请总量 |
| R7 | `ot_minutes` 权威在 `overtime_record`，`attendance_daily_result.ot_minutes` 只是同版本投影（§11 S5）；投影值与源不一致视为计算缺陷 |
| R8 | 已 CLOSED 的 `attendance_period_summary` 不允许直接改行，只能重开生成新版本 |
| R9 | 假期余额、调休余额均为派生值，**禁止**新增可写 `balance` 列或汇总表 |
| R10 | `attendance_shift_pattern` 唯一 `(group_id, code)`；同一员工同一日期只能命中一个 ACTIVE 模式；`pattern_json` 覆盖 `[0, cycle_days)` 全部 `day_index` |

---

## 4. 业务流程

### 4.1 考勤组配置与人员入组

1. HR 创建考勤组，选择工时制度、默认班次、节假日日历、打卡规则、审批策略；
2. 配置成员范围（员工/组织/职位/标签）与生效区间；
3. 服务校验：同一员工同一日期不得命中两个 ACTIVE 组；
4. 发布后产生 `attendance.group.published` 事件，排班与打卡服务刷新缓存；
5. 调岗/离职时按生效日期关闭旧组成员区间，不物理删除。

### 4.2 排班

1. 主管按周期选择班次模板，手工或按 `employee_shift_assignment`（周循环）/ `attendance_shift_pattern`（非周循环）生成 `attendance_schedule` 日实例；
2. `pattern` 生成口径：`day_index = (work_date − anchor_date) mod cycle_days`，命中 `pattern_json[day_index]`；`is_rest=true` 不生成实例；
3. 系统校验：班次时间合法、跨夜标记正确、同日 seq 不冲突、员工在考勤组内；
4. 发布排班，员工在自助端可见；
5. 换班（Phase A+）：发起 → 对方确认 → 主管审批 → 更新两条 `attendance_schedule.source=SWAP`；
6. 已批准休假的日期不生成排班，或在生成时自动排除。

### 4.3 打卡与日结

1. 员工通过 App/Kiosk/考勤机/接口打卡，写 `attendance_punch_record`（幂等）；离线时本地缓存，联网后带 `client_uuid` 补传，入库标 `is_offline=true`；
2. 采集端做基础风控：模拟定位（`is_mock_location`）、设备指纹（`device_fingerprint`）、IP（`ip_address`）留档，供异常复核；
3. 日结作业按 `work_date` 归集打卡：以 `day_start_time` 确定归属日；
4. 匹配 `attendance_schedule`，计算首末打卡、迟到、早退、缺卡、旷工、净工时；
5. 叠加请假与加班事实，写 `attendance_daily_result`；
6. 异常进入待处理列表，员工可补签/申诉，主管审批后重算日结果。

### 4.4 补签

1. 员工发起补签（日期、时间、事由、证明）；
2. 系统按 `attendance_punch_rule` 校验限额：`makeup_max_days_after`（可追溯天数）、`makeup_max_times_per_month`（月次数）、`makeup_max_minutes`（月累计分钟）；超限阻断，或按 `makeup_escalate_after` 升级审批层级；
3. 主管审批（升级时由更高层级审批）；
4. 审批通过写 `attendance_punch_record(source=MANUAL, method=MANUAL)`，并重算日结果；
5. 补签必须留痕：原记录、审批人、事由、附件。

### 4.5 请假

1. 员工选择假期类型与时间，系统按 `absence_request_day` 拆分到日；
2. 校验：类型与计划匹配、最小单位、单次上限、余额可用（含在途申请）、排班冲突；
3. 提交审批；审批中申请计入“在途占用”，不写台账；
4. 审批通过：写 `absence_ledger(USE)`，更新日结果 `leave_minutes`，触发 `absence.request.approved`；
5. 取消/驳回：已扣减的写 `REVERSE`，未扣减的直接关闭；
6. 证明：按类型要求生成 `absence_certification`，到期未交转 OVERDUE 并通知。

### 4.6 加班

1. 员工事前申请或事后补录 `overtime_request`，选择 `comp_type`；
2. 主管审批；
3. 审批通过生成 `overtime_record`，按 `ot_type` 取倍率快照；
4. `comp_type=PAY` → 进入薪资输入；`comp_type=COMP_TIME` → 写 `comp_time_ledger(EARN)`；
5. 同一加班不得同时产生加班费与调休（R5/R7 保证）。

### 4.7 调休

1. 加班认定产生 `EARN`，带 `expire_date`；
2. 员工请假选择“调休”类型，审批通过写 `comp_time_ledger(USE)`；
3. 过期作业扫描到期 `EARN`，追加 `EXPIRE`，幂等；不改历史；
4. 离职流程按规则对剩余调休做清零或折现（`ADJUST` / `ENCASH`），需 HR 审批。

### 4.8 周期结算与薪资导出

1. 周期结束，M6 汇总日结果生成 `attendance_period_summary`；
2. HR 复核异常（缺卡、旷工、加班未审批、余额不足）；
3. 关账（CLOSED），生成 `attendance_payroll_input` 批次与行；
4. 导出文件/接口给薪资系统，回执写 `exported_at`；
5. 需要修正时重开周期，生成新版本批次，旧批次标记 SUPERSEDED。

### 4.9 异常与申诉

| 异常 | 处理 |
|---|---|
| 缺卡 | 补签或说明，主管审批 |
| 迟到/早退 | 规则判定；可申诉，附证明 |
| 旷工 | 无打卡且无请假/排班；HR 复核 |
| 加班未审批 | 进入待确认，逾期不计薪 |
| 余额不足 | 阻断提交；允许负余额的类型按配置放行 |

### 4.10 组织变动

- 调岗：关闭旧组成员区间，新组从生效日生效；历史日结果不回改；
- 离职：停止排班、结算假期与调休、生成末期薪资输入；
- 跨法人/跨地区：按考勤组与日历分别计算，不共享倍率配置。

---

## 5. 功能逻辑

### 5.1 打卡匹配与日结果判定

```text
for each employee, work_date:
  schedule = attendance_schedule(employee, work_date) or group.default_shift
  punches = attendance_punch_record(employee, work_date)  # 按 day_start_time 归属
  first_in = min(punch_time where type=IN or first punch)
  last_out = max(punch_time where type=OUT or last punch)
  late = max(0, first_in - planned_start - late_grace)
  early = max(0, planned_end - last_out - early_grace)
  worked = max(0, last_out - first_in - break - rounding_adjust)
  absent = schedule_minutes - worked - leave_minutes（不小于 0）
  status = 依次判定 LEAVE > HOLIDAY > REST > ABSENT > MISSING_PUNCH > LATE > EARLY > NORMAL
```

规则编号：

| # | 规则 |
|---|---|
| R-ATT-1 | 无排班且无打卡 → NO_SCHEDULE，不判旷工 |
| R-ATT-2 | 有排班无打卡且无请假 → ABSENT |
| R-ATT-3 | 只有一次打卡 → MISSING_PUNCH，按实际单边计算 |
| R-ATT-4 | 跨夜班以 `day_start_time` 归属，不按自然日 0 点切 |
| R-ATT-5 | 取整按 `rounding_mark_minutes` + `rounding_break_minutes`，≤断点向下、>断点向上 |
| R-ATT-6 | 法定节假日打卡优先按 HOLIDAY 倍率，不重复计休息日 |
| R-ATT-7 | 请假与出勤同日时，按时间重叠扣减，不重复计算 |
| R-ATT-8 | `is_round_to_schedule=true` 时先把打卡对齐到最近班次边界，再跳过断点取整（`rounding_mark/break` 不生效，§11 S8） |

### 5.2 工时与加班计算

| 场景 | 逻辑 |
|---|---|
| 标准工时 | 日超 8h 部分按 1.5；周超 40h 部分按 2.0（按配置） |
| 综合工时 | 周期内总工时超标准部分按 1.5；法定节假日按 3.0 |
| 不定时 | 只记出勤，不自动产生加班 |
| 休息日 | 全天按 2.0（或调休） |
| 法定节假日 | 全天按 3.0，且“另外支付” |
| 跨夜班 | 按 `day_start_time` 与班次切分，跨节假日按 0 点拆分 |
| 加班上限 | 超 `ot_cap_minutes_per_day/_week/_month/_quarter` 只预警不阻断（`attendance_period_summary.is_ot_cap_exceeded=true`）；未审批默认不计薪 |

### 5.3 假期额度

```text
balance(plan, as_of) = Σ ledger.quantity where effective_date <= as_of
available = balance - Σ pending_requests(quantity) - Σ approved_not_posted
```

| 规则 | 说明 |
|---|---|
| R-LEV-1 | 类型单位与计划单位必须一致；不一致需换算系数 |
| R-LEV-2 | 年假按累计工龄分档：<10 年 5 天、10–20 年 10 天、≥20 年 15 天 |
| R-LEV-3 | 入职/离职当年按服务天数折算（proration） |
| R-LEV-4 | 结转不超过 `carryover_limit`，到期由作业追加 `EXPIRE` |
| R-LEV-5 | 负余额仅在 `negative_limit > 0` 时允许，且不超过 `negative_limit`（`allow_negative` 已删除，§11 S1） |
| R-LEV-6 | 审批通过才写 `USE`；提交时只做预校验，不预扣 |
| R-LEV-7 | 同一申请重复审批幂等：台账唯一键（§12.4.2，含 `employee_id` / `plan_id` / `effective_date`）唯一 |
| R-LEV-8 | 应计基数为「已声明但未实现」取值（`SERVICE_DAYS` / `ATTENDANCE`）时**不写台账**：计入 `skipped(UNSUPPORTED_BASIS)` 并汇总 `unsupported[]` 由回执提示；禁止静默跳过或臆造算法（§12.9 S30） |
| R-LEV-9 | 全量动作 / 作业同日重跑为 no-op：由台账事实（已发放量、已过期量差值）收敛，不依赖「只跑一次」的运维约束 |

### 5.4 调休

| 规则 | 说明 |
|---|---|
| R-CT-1 | 只有 `comp_type=COMP_TIME` 的加班认定才产生 `EARN` |
| R-CT-2 | `EARN` 必须带 `expire_date`；到期追加 `EXPIRE` |
| R-CT-3 | `USE` 不得超过可用余额；跨多笔 `EARN` 按先到期先使用 |
| R-CT-4 | 加班费与调休互斥，已支付加班费的记录不得再生成 `EARN` |
| R-CT-5 | 离职时剩余调休按配置清零或折现，必须留审批痕迹 |

### 5.5 并发、幂等与重算

| 场景 | 方案 |
|---|---|
| 重复打卡 | 唯一键 `(tenant_id, source, external_id)`，离线补传按 `(tenant_id, client_uuid)`；冲突标记 DUPLICATE |
| 重复审批 | 台账唯一键 + 状态机 CAS（仅 SUBMITTED 可 APPROVED） |
| 余额并发扣减 | 事务内 `SELECT ... FOR UPDATE` 锁申请行 + 台账唯一键兜底 |
| 日结果重算 | 不删旧行，`calc_version+1`；下游只读最新版本 |
| 周期关账 | 状态 CAS；关账后写入拒绝，重开生成新版本 |
| 批量导入 | 外部批次号幂等，失败行可重试 |

### 5.6 权限与数据范围

| 角色 | 范围 | 能力 |
|---|---|---|
| 员工 | 本人 | 打卡、补签、请假、加班申请、查余额/班表 |
| 主管 | 直接下属 | 审批、排班、异常处理、看板 |
| HR | 考勤组范围 | 配置、调整、关账、导出 |
| 薪资专员 | 周期批次 | 查看/导出薪资输入，不可改考勤事实 |
| 审计 | 只读 | 查台账、审批链、操作日志 |

### 5.7 事件清单

| 事件 | 触发 |
|---|---|
| `attendance.group.published` | 考勤组发布 |
| `attendance.punch.recorded` | 打卡写入 |
| `attendance.daily.closed` | 日结果生成/重算完成 |
| `attendance.period.closed` | 周期关账 |
| `absence.request.submitted` | 请假提交 |
| `absence.request.approved` | 请假批准 |
| `absence.request.cancelled` | 请假取消 |
| `absence.balance.changed` | 台账变化 |
| `overtime.request.approved` | 加班批准 |
| `comp_time.expired` | 调休过期 |

---

## 6. 数据与实现落点

### 6.1 新增 schema 清单（21 个）

| 模块 | schema yaml | 表名 |
|---|---|---|
| M1 | `attendance_group.yaml` | `attendance_groups` |
| M1 | `attendance_group_member.yaml` | `attendance_group_members` |
| M1 | `attendance_punch_rule.yaml` | `attendance_punch_rules` |
| M1 | `attendance_work_time_system.yaml` | `attendance_work_time_systems` |
| M2 | `attendance_punch_record.yaml` | `attendance_punch_records` |
| M3 | `attendance_schedule.yaml` / `attendance_shift_pattern.yaml` | `attendance_schedules` / `attendance_shift_patterns` |
| M4 | `absence_type.yaml` / `absence_plan.yaml` / `absence_accrual_rule.yaml` | 对应复数表 |
| M4 | `absence_ledger.yaml` / `absence_request.yaml` / `absence_request_day.yaml` / `absence_certification.yaml` | 对应复数表 |
| M5 | `overtime_request.yaml` / `overtime_record.yaml` / `comp_time_ledger.yaml` | 对应复数表 |
| M6 | `attendance_daily_result.yaml` / `attendance_period_summary.yaml` | 对应复数表 |
| M6 | `attendance_payroll_input.yaml` / `attendance_payroll_input_line.yaml` | 对应复数表 |

复用：`shift` / `calendar` / `calendar_day` / `calendar_shift` / `employee_shift_assignment` / `time_entry` / `timesheet` / `person_document` / 审批流 / 事件总线。日历不新建（§12 H1）。

### 6.2 服务模块

| 服务 | 职责 |
|---|---|
| `attendance_group_service` | 考勤组、成员范围、规则解析 |
| `attendance_punch_service` | 打卡写入、去重、设备/API 接入 |
| `attendance_schedule_service` | 排班生成、发布、换班 |
| `attendance_calc_service` | 日结、加班/请假叠加、重算 |
| `absence_service` | 类型/计划/应计/台账/申请/证明 |
| `absence_accrual_service` | 应计 / 结转 / 到期**算法单点**（被单据动作、批量动作、作业共同复用） |
| `absence_batch_ops_service` | 全量应计 / 全量到期的**批编排与回执**（不含算法，不内嵌 cron；§12.9 S31） |
| `overtime_service` | 加班申请、认定、调休生成 |
| `attendance_payroll_service` | 周期汇总、关账、薪资输入导出 |
| `holiday_calendar_service` | 基于 `calendar` / `calendar_day` 解析日期类型与倍率覆盖（不新建日历表） |

分层：归入 HCM 域；写操作必须经服务，通用 CRUD 只对配置类对象开放。

### 6.3 枚举注册

`attendance_group_type`、`attendance_group_scope_type`、`attendance_group_status`、`punch_type`、`punch_method`、`punch_source`、`punch_record_status`、`work_time_system_type`、`work_time_cycle_type`、`attendance_day_type`（派生，无存储字段）、`schedule_source`、`schedule_status`、`shift_pattern_status`、`absence_unit`、`absence_payroll_effect`、`absence_gender_limit`、`absence_accrual_frequency`、`absence_accrual_basis`、`absence_proration`、`absence_event_type`、`absence_source_type`、`absence_request_status`、`absence_day_type`、`absence_certification_status`、`overtime_type`、`overtime_comp_type`、`overtime_source`、`overtime_request_status`、`overtime_record_status`、`comp_time_event_type`、`comp_time_source_type`、`comp_time_ledger_status`（派生，无存储字段）、`attendance_result_status`、`period_type`、`period_status`、`payroll_input_status`、`payroll_item_code`、`payroll_line_unit`、`active_status`。

> 上述 type id 必须在 `enum_types` / `enum_values` 落种子（迁移幂等插入），字段侧用 `enum_values` + `value_help.source.enum_type_id` 引用；前端下拉走 `value_help`，不得写死选项。完整缺口见 §12 H3。
>
> **枚举不重复原则**（§12.8 S21）：二元启停统一用 `active_status`（ACTIVE / INACTIVE）；含 DRAFT 或更多阶段的生命周期用各自 `*_status`（`attendance_group_status` / `schedule_status` / `shift_pattern_status` / `period_status` 等），不为二元启停再开同义枚举。`attendance_day_type` 与 `comp_time_ledger_status` 为纯派生值，不建存储列。

### 6.4 迁移与快照

- **YAML 是 DDL 唯一真源**：新增 21 个 schema → `python -m meta.tools.sync_schema --generate`（刷新 `meta/schemas/generated_schema.sql`）→ `--diff` 审阅 → `--execute` 落库；CI 加 `--check --against db` 与 `--check --against snapshot`（工具参数见 [sync_schema.py](file:///d:/filework/excel-to-diagram/meta/tools/sync_schema.py#L750-L770)）。
- 既有 `calendar_day` 的新增项走 `--check --against db --apply`：可空列 `ot_rate` + `day_type` CHECK 重建（追加 `statutory_holiday`），不改类型、不 DROP。
- **迁移脚本只做 YAML 表达不了的内容**：`enum_types` / `enum_values` 种子、菜单、权限、业务种子、数据订正；不得在迁移里重复建表。
- 索引（`indexes` 声明）：
  - `attendance_punch_records(tenant_id, employee_id, punch_time)`；`(tenant_id, source, external_id)` 唯一；`(tenant_id, client_uuid)` 唯一（SQLite 唯一索引允许多个 NULL，可直接 `unique: true`）；
  - `attendance_daily_results(employee_id, work_date)` 唯一；
  - `absence_ledgers(tenant_id, employee_id, plan_id, effective_date)`；`(source_type, source_id, event_type, employee_id, plan_id, effective_date, batch_id)` 唯一；`idx_absence_ledgers_batch(batch_id)` 支撑按批核销；
  - `comp_time_ledgers(tenant_id, employee_id, expire_date)`；`(source_type, source_id, event_type, employee_id, expire_date)` 唯一（与假勤台账同形，理由见 §12.9 S29）；
  - `attendance_schedules(tenant_id, work_date, group_id)`；`(employee_id, work_date, seq)` 唯一；
  - `attendance_shift_patterns(tenant_id, group_id, code)` 唯一；
  - `attendance_period_summaries(tenant_id, employee_id, period_start, period_end)` 唯一。

### 6.5 UI 落点

| 页面 | 内容 |
|---|---|
| 考勤组配置 | 基本信息、成员范围、打卡规则、工时制度、日历、审批策略 |
| 排班看板 | 周/月视图、批量排班、发布、冲突提示 |
| 打卡与异常 | 打卡流水、缺卡/迟到/早退、补签审批 |
| 假勤管理 | 类型/计划/额度、申请审批、余额查询、证明 |
| 加班与调休 | 申请、认定、调休余额、过期提醒 |
| 周期结算 | 汇总、异常清单、关账、薪资导出 |
| 员工自助 | 打卡、我的班表、我的余额、请假/加班、申诉 |

---

## 7. 与既有资产的边界

| 既有对象 | 关系 | 处理 |
|---|---|---|
| `shift` | 班次模板 | 直接复用，不复制时段字段 |
| `calendar_shift` | 日历侧产能班次 | 不用于人员排班，避免语义混淆 |
| `calendar` / `calendar_day` | 节假日日历 | 直接复用；只给 `calendar_day` 增可空 `ot_rate` 与 `statutory_holiday` 枚举值，日期类型由周掩码 + 例外日派生（§12 H1） |
| `employee_shift_assignment` | 周期排班规则 | 作为生成器输入（仅星期掩码）；非周循环用 `attendance_shift_pattern`，二者都生成 `attendance_schedule` |
| `time_entry` | 项目工时 | 保持项目成本口径，不与考勤工时合并 |
| `timesheet` | 外部用工结算 | 保持结算口径，不共享状态机 |
| `person_document` | 证明/附件 | 病假证明、补签证明统一入此 |
| 审批流 | 审批引擎 | 请假/加班/补签/换班复用，不新建审批 |

---

## 8. 非功能与合规

| # | 要求 |
|---|---|
| N1 | 多租户：所有表 `tenant_id`，查询强制隔离；raw SQL 守卫零容忍 |
| N2 | 数据范围：考勤组 + 主管链；HR 跨组需显式授权 |
| N3 | 隐私：定位、WiFi、人脸属敏感信息，最小必要采集；人脸单独同意、可撤回、非唯一方式 |
| N4 | 审计：配置变更、补签、人工调整、关账、导出全部留痕 |
| N5 | 性能：打卡写入按日分区/索引；日结支持批量与增量重算 |
| N6 | 时区：按员工工作地点时区存储与计算，跨时区不共享“今天” |
| N7 | 保留：打卡与审批记录按法规/合同保留；导出文件加密 |
| N8 | 可用性：打卡入口支持离线缓存与补传，服务端幂等 |

---

## 9. 验收标准

| # | 场景 | 预期 |
|---|---|---|
| AC1 | 配置考勤组并加入 100 名员工 | 同一天不会命中两个组；调岗按生效日切换 |
| AC2 | 五种打卡方式各打一次 | 均写原始记录；重复流水被去重 |
| AC3 | 固定班 9:00–18:00，9:07 打卡 | 按取整规则判迟到，日结果可查 |
| AC4 | 22:00–次日 06:00 跨夜班 | 按 `day_start_time` 归为同一工作日，不拆两天 |
| AC5 | 年假 5/10/15 天三档员工 | 按工龄自动授予，余额正确 |
| AC6 | 余额 1 天时申请 2 天年假 | 提交被阻断，提示可用余额 |
| AC7 | 上年结转 3 天，次年 3 月到期 | 到期追加 EXPIRE，余额归零且历史可追溯 |
| AC8 | 法定节假日加班 8 小时 | 按 3.0 倍生成薪资输入，且不与休息日重复 |
| AC9 | 加班选择调休 | 生成 EARN；请假使用后 USE；余额正确 |
| AC10 | 周期关账并导出 | 汇总与明细可对平；重复导出幂等 |
| AC11 | 开启人脸打卡 | 必须同时提供非人脸方式；同意记录可撤回 |
| AC12 | 跨租户查询 | 无法读到其他租户数据 |
| AC13 | 同一员工当月第 4 次补签（上限 3 次） | 超出 `makeup_max_times_per_month` 被阻断或按 `makeup_escalate_after` 升级审批 |
| AC14 | 员工离线打卡 3 条后联网补传 | 按 `client_uuid` 幂等入库，不重复；`is_offline=true`、`synced_at` 有值 |
| AC15 | 配置做二休二（cycle_days=4）模式生成一个月排班 | 按 `anchor_date` 推算循环，休息日不生成实例 |
| AC16 | 综合工时月加班超 2160 分钟 | 不阻断结算，`attendance_period_summary.is_ot_cap_exceeded=true` 并提示 |
| AC17 | 直连 API 写派生字段（`attendance_daily_result.ot_minutes` / `attendance_period_summary.worked_minutes` / `overtime_record.rate`） | 均被拒（`semantics.readonly_always`），只有对应服务可写 |
| AC18 | 扫描全部新增 schema | 每个业务枚举都有 `enum_values` + `enum_type_id`，且 `enum_types` 种子存在；service 内 0 处硬编码字符串集合 |
| AC19 | `pattern_json` 缺 `day_index` / `allowance_rules.basis` 非法 | 保存被拒，返回 `SHIFT_PATTERN_INVALID` / `ALLOWANCE_RULE_INVALID` 并指出位置 |
| AC20 | 员工无 ACTIVE 考勤组或工时制度仍打卡 | 打卡可入库，但日结 fail-closed：`ATTENDANCE_GROUP_MISSING` / `WORK_TIME_SYSTEM_MISSING`，不落默认配置 |
| AC21 | 空库执行 `--generate` + 迁移脚本 | 21 张新表、索引、枚举、7 类种子齐备；重复执行幂等；`--check --against db` 0 漂移 |
| AC22 | 日期类型派生 | `calendar_day(statutory_holiday)` → HOLIDAY（3.0）；`calendar_day(holiday)` → REST（2.0）；`calendar_day(workday)` → MAKEUP_WORKDAY；无记录按周掩码 → WORKDAY / REST；库中不存在 `holiday_calendars` 表 |
| AC23 | `calendar_day.ot_rate=3.0` 覆盖制度 2.0 | 加班认定快照取 3.0；清空覆盖后取制度值（§11 S2） |
| AC24 | 对 `attendance_punch_records` / `absence_ledgers` / `comp_time_ledgers` 执行 update/delete | 被拒（append-only + `deletion_policy=restrict`） |
| AC25 | 批次已 EXPORTED 后重复导出；关账后改日结果 | 导出幂等返回同批次；关账后写入被拒 `PAYROLL_PERIOD_CLOSED` |
| AC26 | 检查 `comp_time_ledgers` 表结构；查询某员工调休状态 | 无 `status` 存储列；返回值按 `expire_date` + 核销额度派生 ACTIVE / EXPIRED / USED |
| AC27 | 申请加班时手动传 `ot_type=REST_DAY`，当日派生类型为 HOLIDAY | 入参被忽略，落库 `ot_type=HOLIDAY`，`rate=3.0`（`calendar_day.ot_rate` 优先） |
| AC28 | 批次 `status=EXPORTED` 但 `exported_at` 为空 | 写入校验失败；反向清空 `exported_at` 也被拒（原子不变量） |
| AC29 | 请假明细由 1 天改为 0.5 天；直连 API 改 `total_quantity` | 明细变更后 `total_quantity` 与 `leave_minutes` 同事务重算；直连改 `total_quantity` 被拒 |
| AC30 | 直连 API 把 `absence_request.status` 改为 APPROVED | 被拒；仅审批回调可写，且 `approved_at` 与审批实例一致 |
| AC31 | 同一条打卡分别命中 `external_id` / `client_uuid` / 短窗三键 | 按 ①→②→③ 短路判定，三种情况均 `status=DUPLICATE` 且不新增行 |

---

## 10. 已定稿问题（v1.1）

> Q1–Q8 已定稿，论证与对标依据见 [decision-hcm-attendance-2026-12-10.md](file:///d:/filework/excel-to-diagram/docs/specs/decision-hcm-attendance-2026-12-10.md)。本节只保留结论；字段级回填见该文档 §10。

| # | 问题 | 结论 | 影响 |
|---|---|---|---|
| Q1 | Phase A 是否覆盖小时工/计件工 | 覆盖月薪 + 标准/综合工时小时工；计件后置 | M3/M5/M6 |
| Q2 | 假期扣减按自然日还是工作日 | 默认 WORKDAY；连续日历日类按 `deduction_basis=CALENDAR_DAY` | M4 余额与日结果 |
| Q3 | 综合工时审批信息维护与有效期 | HR 合规维护文号+有效期；到期阻断新增加班，可审计覆盖 | M1/M5 |
| Q4 | 薪资导出目标格式 | 中间表 + 版本化文件；API 放 Phase B | M6 |
| Q5 | 人脸考勤是否进入 Phase A | 不自研；仅设备接入 + 单独同意 + 替代方式 | M2/M7 |
| Q6 | 排班是否需要需求预测 | 只做规则排班；预测放 Phase C | M3 |
| Q7 | 多地社保/个税是否进入 Phase B 薪资输入 | 不做计算；只做参保地字段与导出配置 | M6 |
| Q8 | 历史考勤数据迁移范围 | 期初余额 + 未结申请 + 近 3 个月原始打卡；日结果重算不迁移 | 全部 |

---

## 11. 单一事实审视（v1.2）

> 口径参照 [HCM 合规子域](spec-hcm-compliance-subdomain-2026-12-09.md) §1.3：每个业务事实只允许**一个权威源 + 一种写入者**；派生字段只读、可重算；快照字段不回溯。下表为本次审视发现与处置。

| # | 事实 | 冲突/风险 | 裁定（单一事实） |
|---|---|---|---|
| S1 | 是否允许负余额 | `absence_type.allow_negative` 与 `absence_plan.negative_limit` 双源 | **删 `allow_negative`**；以 `negative_limit` 为准（>0 即允许） |
| S2 | 加班倍率 | `calendar_day.ot_rate`（既有对象新增可空列）与 `attendance_work_time_system.ot_rates` | 制度为默认；日历仅**可空覆盖**；优先级 `日历非空 > 制度` |
| S3 | 排班计划起止/休息 | `attendance_schedule.planned_*` 与 `shift` | `shift` 是模板；排班字段是**发布快照**，模板变更不回溯已发布排班 |
| S4 | 加班倍率落地值 | `overtime_record.rate` 与当前 `ot_rates` | `overtime_record.rate` 为**认定时快照**，不随配置重算 |
| S5 | 加班/请假分钟 | `attendance_daily_result.ot_minutes/leave_minutes` 与源单据 | 权威在 `overtime_record` / `absence_request_day`；日结果只是**同版本投影** |
| S6 | 周期汇总 | `attendance_period_summary` 与日结果 | 周期汇总为**关账快照**，只由关账服务写；重开生成新版本 |
| S7 | 薪资金额 | `attendance_payroll_input_line.amount` 与 `quantity × 规则` | 计算型 item 的 `amount` 必须为空；仅固定金额项可填 |
| S8 | 取整方式 | `is_round_to_schedule` 与 `rounding_mark/break` | 前者 true 时**忽略**断点取整（R-ATT-8） |
| S9 | 时间容差 | `allow_before/after_minutes` 与 `late/early_grace_minutes` | 前者是打卡**接受窗口**，后者是判定**容差**，语义分离、不可互替 |
| S10 | 假期单位 | `absence_type.unit` / `absence_plan.ceiling` / `absence_ledger.unit` | 单位唯一真源 = `absence_type.unit`；plan 用单列 `ceiling`；ledger.unit 仅校验相等 |
| S11 | 默认班次 | `attendance_group.default_shift_id` 与 `attendance_schedule.shift_id` | 前者仅缺省值；后者为权威 |
| S12 | 打卡归属组 | `attendance_punch_record.group_id` 与 `attendance_group_member` | 打卡上的 group_id 为**当时快照**；当前归属按成员区间解析 |
| S13 | 加班阈值 vs 上限 | `ot_daily_threshold_minutes` 与 `ot_cap_minutes_*` | 语义不同：前者判“算不算加班”，后者判“是否超上限”，不合并 |
| S14 | 津贴 | `allowance_rules` 与薪资行 `amount` | 规则是配置源，`item_code` 是结果；不得手工维护金额 |
| S15 | 综合工时审批 | `attendance_work_time_system.approval_no` 与 `compliance_*` | 审批文号**只留 HCM 本表**，不写入合规表，避免双源 |
| S16 | 重复打卡状态 | `status=DUPLICATE` 与幂等键 | DUPLICATE 由幂等冲突**派生**，禁止手工改 |

### 11.1 单一生产者矩阵

| 事实类别 | 唯一写入口 | 其他模块 |
|---|---|---|
| 原始打卡 | `attendance_punch_service`（含离线补传） | 只读 |
| 日结果 | `attendance_calc_service` | 只读 |
| 假期台账 | `absence_service`（审批生效后） | 只读 |
| 加班认定 | `overtime_service` | 日结只读投影 |
| 调休台账 | `overtime_service` / `absence_service`（按事件） | 只读 |
| 周期汇总 | `attendance_payroll_service`（关账） | 只读 |
| 薪资输入 | `attendance_payroll_service`（导出） | 下游薪资只读 |
| 排班实例 | `attendance_schedule_service` | 打卡/日结只读 |

### 11.2 本次未纳入（后续单列）

- 跨域 `time_entry` 的 `source_system` / `origin_key` 幂等契约（属履约域 §13.11，需跨文档同步，不在本篇 P0 回填范围）；
- 换班市场、occurrence、排班遵从、多法人日历（P1）；
- LOA、疲劳硬约束、需求预测、外协考勤（P2/不做）。

---

## 12. 元数据模型驱动审视与实现细化（v1.3–v1.4）

> §11 回答「谁写谁读」；本节回答「这些约束靠代码纪律维持，还是靠 YAML 声明 + 加载期校验维持」。判据：**能被一行 YAML 改变的，不应新增一个 `if`**。结构对标 [履约执行 spec](spec-oms-generic-fulfillment-execution-2026-12-10.md) §13.14。

### 12.1 审视判据

| 维度 | 判据 | 不达标表现 |
|---|---|---|
| MD-1 | 每类事实只有一个写入口（§11.1） | 同字段既有 API 写入又有服务旁路 |
| MD-2 | 业务枚举在 YAML `enum_values` 声明并挂 `value_help.source.enum_type_id`；`enum_types` / `enum_values` 有幂等种子 | service 内硬编码字符串集合 |
| MD-3 | 派生 / 投影 / 快照字段带 `semantics.readonly_always: true` | 只靠前端置灰，直连 API 可改 |
| MD-4 | JSON 字段有结构契约，在服务边界校验，非法即拒 | 任意 dict 入库，日结时才崩 |
| MD-5 | 缺配置 fail-closed，错误码可诊断 | 缺组 / 缺制度时静默走默认值 |
| MD-6 | YAML 是 DDL 唯一真源；迁移只做 YAML 表达不了的内容 | 迁移里手写建表，与 YAML 漂移 |
| MD-7 | 同义对象复用既有资产，不平行新建 | 另建一套日历 / 组织 / 班次 |
| MD-8 | UI 三态与权限码 `{bo}:{action}` 声明在 YAML | 页面 / 按钮靠手工登记、权限码多段 |

### 12.2 已达标项与证据

| 项 | 现有载体 | 证据 |
|---|---|---|
| 班次时段复用 | 既有 `shift` | 只引 `shift_id`，不复制起止 / 休息字段 |
| 周循环复用 | 既有 `employee_shift_assignment` | 作为生成器；非周循环才补 `attendance_shift_pattern` |
| 派生字段只读有先例 | `semantics.readonly_always` | [delivery_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/delivery_line.yaml#L218)、[engineering_change.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/engineering_change.yaml#L255) |
| 枚举声明式有先例 | `enum_values` + `enum_type_id` | [shift.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shift.yaml#L199) |
| JSON 字段可承载 | `type: json` | [change_event.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/change_event.yaml#L62) |
| UI / 权限有先例 | `ui_view_config.actions.permission` | [shift.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shift.yaml#L343-L388) |
| Schema 工具链 | `--generate / --diff / --execute / --check / --apply` | [sync_schema.py](file:///d:/filework/excel-to-diagram/meta/tools/sync_schema.py#L750-L770) |
| 枚举种子有先例 | `enum_types` / `enum_values` 幂等插入 | [v176__resource_domain_p2b.py](file:///d:/filework/excel-to-diagram/meta/migrations/v176__resource_domain_p2b.py#L13) |

### 12.3 缺口与裁定（H1–H10）

| # | 问题 | 证据 | 裁定 |
|---|---|---|---|
| **H1** | 节假日日历与平台既有日历重复 | 正文原设 `holiday_calendar(_day)`；但 `meta/schemas/calendar.yaml` / `calendar_day.yaml` 已存在，且 `calendar_day` 已支持 `day_type=holiday/workday` + 唯一 `(calendar_id,date)` | **不新建日历表**：复用 `calendar`（周掩码）+ `calendar_day`（例外日）；`day_type` 追加 `statutory_holiday`（既有 `holiday` 语义不变）、`calendar_day` 增可空 `ot_rate`；节假日名称用既有 `note`；4 类日类型派生，不落存储枚举；启用前一次性订正法定节假日数据。已同步 §2.1 / §3 / §6.1 / §6.3 / §7 / §11 S2 |
| **H2** | 派生 / 投影 / 快照字段未声明只读 | `attendance_daily_result` 全部计算列、`attendance_period_summary` 全部指标、`overtime_record.rate`、`attendance_schedule.planned_*`、`attendance_punch_record.status` 等只在正文说明 | 逐字段加 `semantics.readonly_always: true`，清单见 §12.4；仅对应服务在插入 / 重算路径写；`comp_time_ledger.status` 不落库、读时派生，到期只追加 EXPIRE 事件不回写（§12.8 S17） |
| **H3** | 枚举登记不完整、未逐字段落位 | 原 §6.3 仅 16 个且缺 `scope_type` / `unit` / `payroll_effect` / `gender_limit` / `accrual_*` / `proration` / `comp_type` / `source` / `line_unit` 等；部分字段正文写死取值 | §6.3 已补全为 39 个 type id；每个枚举字段在 schema 内用 `enum_values` 声明并挂 `enum_type_id`，前端走 `value_help` |
| **H4** | JSON 字段无结构契约 | `methods` / `wifi_bssids` / `device_ids` / `ot_rates` / `allowance_rules` / `pattern_json` / `eligibility_scope` / `tenure_bands` / `raw_payload` 仅文字描述 | 服务边界校验（见下表），非法即拒；`raw_payload` 限 64KB 并脱敏证件号 / 手机号 |
| **H5** | 种子数据缺失，空库不可用 | 工时制度、打卡规则、8 类假期、薪资项均为「示例」，无种子 | 迁移落 7 类种子：STANDARD 工时制度、DEFAULT 打卡规则、8 假期类型 + 应计 + 计划、CN 日历、`payroll_item_code` 取值；全部幂等 |
| **H6** | §6.4 迁移口径与元数据驱动冲突 | 原文「迁移脚本建表 + 索引 + 枚举」，与 YAML 生成 DDL 双源 | 已改：YAML → `--generate` / `--execute`；迁移只做枚举种子、菜单、权限、业务种子、数据订正 |
| **H7** | 缺配置时行为未定义 | 日结、打卡、请假均未写失败路径 | 12.6 定义 12 个错误码；缺失即拒，禁止默认值兜底 |
| **H8** | 只追加 / 审计 / 删除策略未逐对象声明 | 仅 K2 一句「原始打卡不可变」 | 21 个对象统一 `aspects: [audit_aspect]`；`punch_record` / `absence_ledger` / `comp_time_ledger` 用 `deletion_policy.mode: restrict` + 不开放 update/delete 权限 |
| **H9** | UI 三态与权限未落 YAML | §6.5 只有页面清单，无 `ui_view_config` / 权限码 | 每个对象给 list/form/detail；动作权限 `{bo}:{action}`；手工菜单用 `skip_auto_menu` |
| **H10** | 跨文档依赖未登记 | `person_document`、审批流、`event_names`、枚举前缀无契约 | 证明 / 照片统一 `person_document`；请假 / 加班 / 补签走既有审批流；事件名登记 `event_names`；枚举统一 `attendance_*` / `absence_*` / `overtime_*` 前缀 |

**H4 JSON 结构契约**

| 字段 | 契约 | 校验点 |
|---|---|---|
| `attendance_punch_rule.methods` | `array<enum punch_method>`，非空；`is_face_required=true` 时至少含 1 个非 FACE 值 | 保存时 |
| `attendance_punch_rule.wifi_bssids` / `device_ids` | `array<string>`，去重，单值 ≤ 64 字符 | 保存时 |
| `attendance_work_time_system.ot_rates` | `{WEEKDAY: number>0, REST_DAY: number>0, HOLIDAY: number>0}` | 保存时 |
| `attendance_work_time_system.allowance_rules` | `array<{code, basis∈HOUR\|SHIFT\|DAY, amount>0, effective_from}>`，`code` 唯一 | 保存时 |
| `attendance_shift_pattern.pattern_json` | `array<{day_index∈[0,cycle_days), shift_id, is_rest}>`，须覆盖全部 `day_index` 且不重复 | 保存 + 生成排班时 |
| `absence_plan.eligibility_scope` | `{org_ids[], position_ids[], employment_types[], min_service_days}`，空对象=不限 | 保存时 |
| `absence_accrual_rule.tenure_bands` | `array<{min_years: number≥0, amount: number>0}>`，按 `min_years` 升序且不重复 | 保存时 |
| `attendance_punch_record.raw_payload` | JSON ≤ 64KB；证件号 / 手机号脱敏后存 | 写入时 |

### 12.4 逐 schema 落地清单

> `readonly_always` 列出的字段由服务层写入；通用 CRUD 更新路径跳过，直连 API 写返回 400。未列出的配置字段可 CRUD。
> **唯一键真源**：逐 schema 的唯一键以本表为准；§6.4 只补充跨表查询用的普通索引与需在 DDL 特别注明的唯一索引，两处同现时必须列集等价（恒有的 `tenant_id` 前缀可省略，不一致即缺陷，§12.8 S27）。

#### 12.4.1 M1–M3（配置 / 打卡 / 排班）

| schema | 表 | 关键约束 | `readonly_always` | 枚举 | 种子 |
|---|---|---|---|---|---|
| `attendance_group` | `attendance_groups` | U(tenant_id, code)；R1 | — | group_type, group_status | — |
| `attendance_group_member` | `attendance_group_members` | U(group_id, scope_type, scope_id, effective_from) | — | scope_type | — |
| `attendance_punch_rule` | `attendance_punch_rules` | U(tenant_id, code)；JSON 契约 H4 | — | punch_method, active_status | DEFAULT 规则 |
| `attendance_work_time_system` | `attendance_work_time_systems` | U(tenant_id, code)；JSON 契约 H4 | — | system_type, cycle_type | STANDARD 480/2400 |
| `calendar_day`（既有，加列） | `calendar_days` | U(calendar_id, date) 既有 | — | day_type（statutory_holiday / holiday / workday） | CN 2026 例外日 |
| `attendance_punch_record` | `attendance_punch_records` | U(tenant_id, source, external_id)；U(tenant_id, client_uuid)；append-only | status, group_id | punch_type, punch_method, punch_source, punch_record_status | — |
| `attendance_schedule` | `attendance_schedules` | U(employee_id, work_date, seq) | planned_start, planned_end, break_minutes, published_at, group_id | schedule_source, schedule_status | — |
| `attendance_shift_pattern` | `attendance_shift_patterns` | U(group_id, code)；pattern_json 全覆盖 | — | shift_pattern_status | — |

#### 12.4.2 M4–M6（假勤 / 加班 / 结果 / 薪资）

| schema | 表 | 关键约束 | `readonly_always` | 枚举 | 种子 |
|---|---|---|---|---|---|
| `absence_type` | `absence_types` | U(tenant_id, code) | — | absence_unit, absence_payroll_effect, absence_gender_limit, active_status | 8 类假期 |
| `absence_plan` | `absence_plans` | U(tenant_id, code)；单位随 type（S10） | — | — | 与 8 类配套 |
| `absence_accrual_rule` | `absence_accrual_rules` | tenure_bands JSON 契约；`basis` 声明域与实现能力矩阵分离（S30） | — | absence_accrual_frequency, absence_accrual_basis, absence_proration | 默认规则 |
| `absence_ledger` | `absence_ledgers` | **U(source_type, source_id, event_type, employee_id, plan_id, effective_date, batch_id)**；append-only | — | absence_event_type, absence_unit, absence_source_type | — |
| `absence_request` | `absence_requests` | 状态机 CAS；`total_quantity = Σ days` 校验 | total_quantity, status, approver_id, approved_at | absence_request_status, absence_unit | — |
| `absence_request_day` | `absence_request_days` | U(request_id, work_date)；Σquantity=total | — | absence_day_type | — |
| `absence_certification` | `absence_certifications` | — | — | absence_certification_status | — |
| `overtime_request` | `overtime_requests` | — | status, ot_type | overtime_type, overtime_comp_type, overtime_request_status | — |
| `overtime_record` | `overtime_records` | U(employee_id, work_date, source, request_id) | rate, approved_minutes, ot_type, comp_type | overtime_source, overtime_record_status | — |
| `comp_time_ledger` | `comp_time_ledgers` | **U(source_type, source_id, event_type, employee_id, expire_date)**；append-only；status 派生不落库 | — | comp_time_event_type, comp_time_source_type, comp_time_ledger_status（派生） | — |
| `attendance_daily_result` | `attendance_daily_results` | U(employee_id, work_date)；重算递增版本 | first_in_at, last_out_at, worked_minutes, late_minutes, early_leave_minutes, absent_minutes, ot_minutes, leave_minutes, result_status, calc_version, calc_at | attendance_result_status | — |
| `attendance_period_summary` | `attendance_period_summaries` | U(employee_id, period_start, period_end) | 全部指标（scheduled_days … comp_time_used）+ is_ot_cap_exceeded + status + closed_at | period_type, period_status | — |
| `attendance_payroll_input` | `attendance_payroll_inputs` | U(period_start, period_end, group_id, version)；`status=EXPORTED ⇔ exported_at≠null` | status, exported_at, exported_by | payroll_input_status | — |
| `attendance_payroll_input_line` | `attendance_payroll_input_lines` | U(batch_id, employee_id, item_code) | amount（计算型必须空，服务校验） | payroll_item_code, payroll_line_unit | — |

### 12.5 迁移、种子与实施顺序

| 阶段 | 内容 | 完成判据 |
|---|---|---|
| S0 元数据前置 | 枚举种子迁移（`v490`）+ 21 个 YAML + `--generate` / `--diff` | `--check --against snapshot` 0 漂移；39 个枚举全部可解析 |
| S1 配置域 | group / member / punch_rule / work_time_system / `calendar_day`（`statutory_holiday` + `ot_rate` + 数据订正）+ 业务种子（`v491`） | AC1 / AC11 / AC22 / AC23 |
| S2 打卡 | punch_record + 幂等 / 离线补传 | AC2 / AC14 / AC24 / AC31 |
| S3 排班 | shift_pattern + schedule 生成 / 发布 | AC4 / AC15 |
| S4 假勤与加班 | absence_* + overtime_* + comp_time_* | AC5–AC9 / AC13 / AC26 / AC27 / AC30 |
| S5 结果与薪资 | daily / period / payroll + UI + 负向用例 | AC3 / AC10 / AC16–AC21 / AC25 / AC28 / AC29 |

- 版本号紧接当前最大迁移（v489）之后：`v490`（枚举种子）/ `v491`（业务种子 + 日历订正）；两脚本均用「存在即跳过」幂等写法。
- 每个 schema 的 PR 同时带：YAML + 枚举种子 + `ui_view_config` + 权限声明，**不允许先加字段后补声明**。

### 12.6 fail-closed 错误码

| 错误码 | 触发 | 返回 |
|---|---|---|
| `ATTENDANCE_GROUP_MISSING` | 日结时员工无 ACTIVE 考勤组 | 422 + employee_id / work_date |
| `WORK_TIME_SYSTEM_MISSING` | 组未挂制度或制度失效 | 422 + group_id |
| `PUNCH_RULE_MISSING` | 组无 ACTIVE 打卡规则 | 422 + group_id |
| `CALENDAR_MISSING` | 组未挂日历或日期超出日历范围 | 422 + group_id / date |
| `SHIFT_PATTERN_INVALID` | `pattern_json` 未覆盖 `[0, cycle_days)` 或 `day_index` 越界 | 422 + pattern_id |
| `SHIFT_PATTERN_CONFLICT` | 同日命中多个 ACTIVE 模式 | 409 + pattern_ids |
| `ALLOWANCE_RULE_INVALID` | `basis` / `amount` / `effective_from` 非法 | 422 + rule index |
| `ABSENCE_PLAN_MISSING` | 假期类型无可用计划 | 422 + absence_type_id |
| `ABSENCE_UNIT_MISMATCH` | type / plan / ledger 单位不一致 | 422 + 三处单位 |
| `PAYROLL_PERIOD_CLOSED` | 已关账后写日结果 / 汇总 / 批次 | 409 + period |
| `PAYROLL_AMOUNT_FORBIDDEN` | 计算型 `item_code` 填了 `amount` | 422 + item_code |
| `PUNCH_DUPLICATE` | 幂等键命中 | 200 + 既有记录（不报错，派生 `status=DUPLICATE`） |

### 12.7 对实施阶段的影响

- Phase A 增加 **S0**；S0 未完成不得进入 S1，否则枚举 / 只读 / 种子会返工。
- 只追加对象（`attendance_punch_record` / `absence_ledger` / `comp_time_ledger`）不生成 update / delete 权限；配置对象删除一律 `restrict`。
- 静态扫描并入现有 lint：① 服务层内不得出现考勤枚举字符串比较分支；② 派生字段名出现在 `INSERT` / `UPDATE` 语句即失败；③ YAML `enum_values` 与代码硬编码集合不一致即失败。
- 本节的 21 个 schema 与 §6.1 一一对应；§6.1 的「21 个新增 schema」不含 `calendar` / `calendar_day`（复用，仅加列）。

### 12.8 实现方案单一事实复核（S17–S27）

> 复核对象是 §12 实现清单本身（不是 §2 业务模型）。判据沿用 §12.1，每条给「双源现象 → 单一事实裁定 → 落点」。

| # | 双源现象 | 裁定（单一事实） | 落点 |
|---|---|---|---|
| **S17** | `comp_time_ledger.status` 既声明为存储列，又写「读时派生」 | **派生值不落库**：删除该存储列，读时按 `expire_date` + 已核销额度给出 ACTIVE / EXPIRED / USED；到期只追加 `EXPIRE` 事件 | §2.5 / §6.3 / §12.4.2 |
| **S18** | `ot_type` 独立枚举与派生日类型 `attendance_day_type` 语义重叠 | `ot_type` **不是独立配置**，是日类型映射后的快照：服务写入，申请人不可选；映射见下表 | §2.5 / §12.4.2 |
| **S19** | `absence_request` / `overtime_request` 的 `status` / `approver_id` / `approved_at` 与外部审批实例 | **审批实例为真源**，业务字段为回调投影；唯一写者是审批回调处理器（含 `status`），通用 CRUD 与直连 API 一律拒绝 | §2.4 / §2.5 / §12.4.2 |
| **S20** | `attendance_payroll_input.status=EXPORTED` 与 `exported_at` | **`status` 为生命周期唯一事实**；`exported_at` 与 EXPORTED 同事务原子写入；不变量 `EXPORTED ⇔ exported_at≠null` | §12.4.2 |
| **S21** | `attendance_group_status` 与 `active_status` 疑似同义重复 | 非重复：**二元启停统一 `active_status`**；含 DRAFT 的生命周期保留各自 `*_status`；补齐 `attendance_punch_rule` 缺失的 `active_status` | §6.3 / §12.4.1 |
| **S22** | `absence_request.total_quantity`（只读缓存）与 Σ`absence_request_day.quantity` | **明细为真源**；`total_quantity` 同事务回填，写前写后校验等式，不等即拒 | §2.4 / §12.4.2 |
| **S23** | `ot_rates` 的 WEEKDAY / REST_DAY / HOLIDAY 与派生日类型 4 值无映射 | 先映射再取倍率：**`calendar_day.ot_rate` 非空优先，否则 `ot_rates[映射键]`**；`ot_rates` 的键即 `overtime_type` 枚举值，不另立集合；认定时快照进 `overtime_record.rate` | §2.4 / §2.5 |
| **S24** | 打卡三键（`source+external_id` / `client_uuid` / `employee+punch_time+method`）无优先级 | **短路优先级**：①② 为唯一索引硬约束，③ 为服务短窗兜底；`status` 写入时固化，落库后只读 | §2.2 / §6.4 |
| **S25** | `absence_request_day.quantity`（DAY / HOUR）与 `attendance_daily_result.leave_minutes`（分钟）量纲无换算口径 | **`attendance_calc_service` 为唯一换算点**：HOUR → ×60；DAY → × `standard_daily_minutes`；日结果不自行换算 | §2.4 / §2.6 |
| **S26** | `attendance_daily_result.ot_minutes` 与 `overtime_record.approved_minutes` | **`overtime_record` 为真源**；日结果 / 周期汇总 / 薪资行均为派生只读，不二次录入 | §2.6 / §12.4.2 |

| **S27** | 同一唯一键在 §6.4（索引）与 §12.4（逐 schema）两处声明，`tenant_id` 前缀写法不一致 | **§12.4 为逐 schema 唯一键真源，§6.4 只补充索引落地**；两处同现必须列集等价（省略恒有 `tenant_id` 前缀），不一致即视为缺陷 | §6.4 / §12.4 |

**S18 / S23 映射表**

| 派生 `attendance_day_type` | `ot_type` | `ot_rates` 键 | 默认倍率 |
|---|---|---|---|
| WORKDAY | WEEKDAY | WEEKDAY | 1.5 |
| MAKEUP_WORKDAY | WEEKDAY | WEEKDAY | 1.5 |
| REST | REST_DAY | REST_DAY | 2.0 |
| HOLIDAY | HOLIDAY | HOLIDAY | 3.0 |

**结论**：S17–S27 全部是「同一事实两处可写 / 两处可读 / 两处声明」，已在 §2 / §6 / §12.4 双向对齐；不新增对象、不新增枚举（仅补 1 处 `active_status` 引用、2 处派生标注、1 处原子不变量、1 条唯一键真源声明）。

### 12.9 实现后单一事实复核（S28–S37）

> 复核对象 = 已落地的假勤额度实现（`absence_accrual_service` / `absence_batch_ops_service` / `v507`–`v512` / 灰名单菜单 `v511`）。
> 与 §12.8 的区别：§12.8 审**声明之间**，本节审**声明与实现之间**。判据仍为 §12.1，每条给「双源现象 → 单一事实裁定 → 落点」。
> 收敛方向统一为两条：实现侧**只保留一个可写点**，声明侧**只保留一个读者集合**。

| # | 双源现象 | 裁定（单一事实） | 落点 |
|---|---|---|---|
| **S28** | 台账幂等键声明 3 列 `(source_type, source_id, event_type)`，实现为 7 列（多 `tenant_id` 与 `employee_id` / `plan_id` / `effective_date`） | **以实现为准**：应计 / 到期批量作业一次写多员工、多计划且 `source_id=0`（无来源单据），3 列会互相覆盖 ⇒ 真源键 = `(source_type, source_id, event_type, employee_id, plan_id, effective_date)`（`tenant_id` 恒有，按 S27 省略）。**批次 D 结论取 6 列**；PM 若否决须同时回滚 `v507` 索引与 YAML，不允许「声明 3、实现 6」并存 | §2.4 / §3.1 R5 / §5.3 R-LEV-7 / §6.4 / §12.4.2 |
| **S29** | `comp_time_ledger` 仍声明 3 列，与假勤台账同属「台账幂等」却是两种形状 | **同一事实同一形状**：R-CT-2 到期作业一旦落地，`EXPIRE` 无来源单据、一次写多员工（`source_id=0`）同样会碰撞；当前只是「到期作业未实现」而未暴露。随 R-CT-2 一并改为 `(source_type, source_id, event_type, employee_id, expire_date)` | §5.4 / §6.4 / §12.4.2 |
| **S30** | `absence_accrual_basis` 枚举 4 值，实现只有 2 值 | **声明域 ≠ 实现域**：枚举是配置可选的合法域，不得为对齐实现而裁值（裁值会让既有配置失效）；实现侧另记能力矩阵。未实现值**不写台账、不臆造算法**，计入 `skipped(UNSUPPORTED_BASIS)` 并汇总 `unsupported[{rule_id,basis}]`，由动作 / 作业回执提示「口径待定」；禁止静默跳过 | §2.4 / §5.3 R-LEV-8 / §12.6 |
| **S31** | 同一能力三个入口：单据动作 `run` / `expire`、全量动作 `run_all` / `expire_all`、后台作业 | **算法单点** = `absence_accrual_service`（应计 / 结转 / 到期）；`absence_batch_ops_service` 只做批编排与回执；作业只是触发器（`job_definitions` + `job_triggers` **元数据播种**，cron 与算法均不得内嵌代码）。全量动作声明 `visibility: backend`：不生成按钮、不进 `detail.actions`，避免同一能力出现两个 UI 入口 | §6.2 / §6.4 |
| **S32** | 作业状态三个值：迁移播种 `disabled`、调度器只认 `active`、管理 API 白名单 `active\|paused` | **状态域收敛为 `active\|paused`**；`disabled` 仅作历史值按 `paused` 解释；播种默认 `paused`（只建能力、不改变现网调度）；迁移对已存在作业**只补触发器、不改状态**，不得覆盖运维启停 | §6.4 / §12.10 H14 |
| **S33** | 菜单有两个写者：迁移写 `menus`，init 脚本按白名单重建 `menu_permissions` | **`menus` 行的唯一写者是迁移；`menu_permissions` 的唯一写者是 init**（步骤 7.5 对白名单外无差别 DELETE，漏登记 = 真实删数据）。迁移新增菜单必须同步登记 `MIGRATION_OWNED_MENUS`，并以守卫测试固化 `v501.DEACTIVATED_MENUS ⊆ MIGRATION_OWNED_MENUS`；`parent_menu` 由 `menu_layering.group_for` 派生，**迁移禁止手写分组码** | §6.5 / 菜单覆盖测试 |
| **S34** | `group_for` 的兜底 `platform-integration` 被当成合法归位 | **兜底 = 缺陷信号**：新增 BO 必须在 layering 规则显式登记，落兜底即视为归位缺失（`engagement` 已补 `hr-core`）；未登记的新 BO 应在评审阶段拦截，而不是靠兜底静默可看 | §6.5 / 菜单覆盖测试 |
| **S35** | `eligibility_scope` 契约声明 4 键，实现只读 2 键（`org_ids` / `min_service_days`） | **契约即读者集合**：未实现的键不得允许写入（保存即拒），否则形成「存了不生效」的静默配置。P0 只声明已实现键；`position_ids` / `employment_types` 随实现一起放开 | §2.4 / §12.4.2 |
| **S36** | 事件子类型寄居 `remark` 前缀，其中两个前缀同时承担幂等判据 | **前缀是受控枚举，不是自由文本**：仅允许下表 4 个，集中为常量并断言，**禁止新增**；幂等判据优先走台账唯一键，`remark LIKE` 只作过渡。同时明确口径：`expire_ledger` **只处理 `source_type=ACCRUAL_JOB` 授予的到期**，结转额到期由 `apply_carryover` 当年处理——这是有意收窄，不是遗漏（批号方案见 H11） | §2.4 / §5.3 / §12.9 |
| **S37** | 数量精度与单位无声明 | **单位唯一真源 = `absence_type.unit`**（S10）；运算与落库统一 4 位小数（`round(x, 4)`），不引入第二套取整；`tenure_source` / `rounding` 当前**无列**，故配置侧也不得出现这两个键（只加列不实现的键一律禁止，见 H12/H13） | §2.4 / §12.10 |

**S36 remark 前缀表**（全部实现只允许在这 4 个前缀内比较；出现第 5 个即违反单一事实）

| 前缀 | 写入方 | 语义 | 是否承担幂等 |
|---|---|---|---|
| `accrual:{rule}:{plan}:{date}` | 周期应计发放 | 周期授予 | 是（重复发放判据） |
| `expire:{plan}:{employee}:{date}` | 到期作业 | 授予到期 | 是（已过期量统计） |
| `carryover:{plan}:{employee}:{year}` | 年度结转 | 结转授予 | 是（已结转判据） |
| `carryover-expire:{plan}:{employee}:{year}` | 年度结转 | 上年余额整笔到期 | 是（与上行联合判据） |

### 12.10 未纳入缺口（H11–H14，P1 登记）

| # | 缺口 | 影响 | 前置 / 触发条件 |
|---|---|---|---|
| **H11** | 到期与扣减无批号：`expire_ledger` 用 `SUM(expiring) − SUM(expired)` 反推应过期量，等于用聚合再算一遍余额（第二账本） | 跨年多次授予与结转并行时，「先到期先核销」无法表达，只能按日期聚合近似 | P1：`absence_ledger.source_id` 指向 GRANT 行 id（批号），`EXPIRE` / `USE` 核销批号；届时删除 S36 的 `LIKE` 分支 |
| **H12** | 无法定年假工龄口径：仅按 `hire_date`（司龄）计算，法定年假应按**累计工龄**（含前雇主） | 法定年假天数偏差（R-LEV-2） | 前置：HCM 主数据补 `work_start_date`，再加 `tenure_source` 列（SENIORITY / WORK_YEARS） |
| **H13** | 无取整口径：`rounding`（按天 / 半天 / 小时）未声明，当前只保留 4 位小数 | 与「请半天假」类规则对不齐 | P1：先定口径再落列，禁止只加列不实现 |
| **H14** | 作业 `disabled` 历史值未归一；`comp_time_ledger` 键未对齐 | 见 S29 / S32：前者影响运维能否回到「不可执行态」，后者在 R-CT-2 落地时暴露 | 合并为一次结构迁移（状态归一 + 索引重建），不拆两次 |

**结论**：S28–S37 全部是「声明与实现之间」的双源，已按「实现只留一个可写点、声明只留一个读者集合」双向对齐；不新增对象、不新增枚举、不新增配置键。H11–H14 登记为 P1，**落地前不得在配置中提前暴露字段**（避免第二轮「存了不生效」）。

### 12.11 P1 落地记录（H11–H14 / S35 / S36）

> 本轮（v1.6）已把 §12.10 的 4 项 P1 与 S35 / S36 全部落码；H15（批号模型通用化）不做，触发条件见 [roadmap §5.2](roadmap-hcm-2026-12-10.md)。

| # | 落点 | 实现 |
|---|---|---|
| **H14** | `v514__hcm_ledger_key_and_job_status.py`；`comp_time_ledger.yaml` | 作业 `disabled → paused` 归一（`v512.verify` 放宽为 `disabled|paused`）；`comp_time_ledgers` 唯一键重建为 `(tenant_id, source_type, source_id, event_type, employee_id, expire_date)`；重复组硬失败 |
| **H12** | `employee.yaml`、`absence_accrual_rule.yaml`、`v515`、`absence_accrual_service._tenure_anchor` | `employees.work_start_date`；`absence_accrual_rules.tenure_source`（SENIORITY=入职日 / WORK_YEARS=参加工作日期，空则回退入职日，不臆造） |
| **H13** | `absence_accrual_rule.yaml`、`v515`、`absence_accrual_service._apply_rounding` | `rounding` = NONE / HALF_DAY / FULL_DAY；**按步长向下取整（不超发）**，作用于折算后、封顶裁剪前；不足一步归零即跳过（ZERO_AMOUNT） |
| **H11** | `absence_ledger.yaml`、`v516__hcm_absence_ledger_batch.py`、`absence_calc_service`、`absence_accrual_service` | `batch_id NOT NULL DEFAULT 0`：GRANT 行=自身 id，USE/EXPIRE/ENCASH/REVERSE 记录核销批号；FEFO `(expire_date IS NULL, expire_date, effective_date, id)`；跨批扣减自动拆多行；取消按批次 LIFO 回补（quantity 负数）；`v516` 历史回填（按确定性重放）+ 对账（批次剩余≥0、批号必须指向 GRANT）+ 前后余额相等断言；幂等键扩为 8 列并补 `idx_absence_ledgers_batch` |
| **S35** | `json_contract.ELIGIBILITY_SCOPE_SUPPORTED / _UNSUPPORTED`、`absence_plan.yaml` | 契约只声明 `org_ids` / `min_service_days`；`position_ids` / `employment_types` 保存即拒（`ELIGIBILITY_SCOPE_INVALID: 未实现键`），随实现一起放开 |
| **S36** | `absence_accrual_service.REMARK_* / _marker` | 4 个前缀集中为常量 + 受控构造（第 5 个前缀直接失败）；按批到期后批号落 `batch_id` 列，**`remark LIKE` 幂等分支已删除**，判据回到「前缀精确匹配 + 唯一键」 |

**测试**：`test_hcm_ledger_key_and_job_status_migration.py`、`test_hcm_absence_tenure_and_rounding_migration.py`、`test_hcm_absence_ledger_batch_migration.py`、`test_absence_calc_service.py`、`test_absence_accrual_service.py`、`test_attendance_approval_service.py`、`test_json_contract.py`。

---

## 13. 参考

1. [HCM 后续模块路线图](roadmap-hcm-2026-12-10.md)
2. [Oracle Fusion 考勤深研](research-fusion-attendance-2026-12-10.md)
3. [Workday 考勤深研](research-workday-attendance-2026-12-10.md)
4. [中国头部考勤产品研究](research-cn-attendance-products-2026-12-10.md)
5. [HCM 合规子域](spec-hcm-compliance-subdomain-2026-12-09.md)
6. [HCM 基础主数据与入转调离](spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md)
7. 既有 schema：[shift.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shift.yaml)、[calendar_shift.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/calendar_shift.yaml)、[employee_shift_assignment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/employee_shift_assignment.yaml)、[time_entry.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/time_entry.yaml)、[timesheet.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/timesheet.yaml)