# HCM 基础主数据与入转调离：实施规格

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：`org`（安全/运营组织）与 `org_unit`（HCM 人事组织，经 `security_org_id` 映射）并存不合并、不双写；`skill` 为技能目录真源，`skill_requirement` 只服务 HCM 岗位/人员资格（不含工序 scope），MES 工序要求读 `operation_resource_requirement`。

> v1.4 · 2026-12-08 · 性质：**实现规格（以本文为准）**
> 状态：已评审（Q1–Q13 已于 2026-12-08 确认，可进入编码）
> 变更：v1.4 将 Q11–Q13 标记为已定，补 §11.7 组织映射（M1-0）与交接期只读字段，新增可执行任务分解 [权限投影与席位绑定任务分解](tasks-hcm-permission-projection-2026-12-08.md)，并修正影子比对验收口径（首轮按已知缺陷分类签认，之后新增差异为 0）与静态测试路径（`meta/tests/architecture/`）；v1.3 补 §9 Q11–Q13（安全成员派生 / 职位维度 / 席位绑定）与 C13「权限事实单一解析」，新增 §11.7 权限投影与绑定接线（P0 统一解析器 + 四段任务与验收），§12 增补 6 处权限重复事实与 3 条写入禁令；v1.2 新增 §11 实现方案细化（模块落点 / 四命令事务边界 / 读写路径 / 事件 / 灰度回滚 / 测试矩阵）与 §12 单一事实审计（16 处重复事实的权威源与写入禁令），并补 C11 / C12 与 §9 Q8–Q10；v1.1 回填 §10 头部产品对标结论，按研究建议修正 `position_budget` 字段（`period` / `budgeted_headcount` / `allow_overlap`）、`object_change_log` 补双时间戳、「组织级上限为二层软约束」；v1.0 首版基于既有人员 / 资质 / 外派 / 外部用工的落地盘点（`spec-hcm-person-qualification-mobility-outsourcing` v1.3）与头部产品对标，定义基础主数据、雇佣任职三层、试用期与入转调离的分期实现。
> 上游研究：
> - [入转调离对象与流程细化](research-hcm-object-model-hire-transfer-exit-2026-12-05.md)
> - [人员模型、组织模型与编制深度分析](research-hcm-person-org-headcount-deep-dive-2026-12-05.md)
> - [Oracle Fusion 与 Workday HCM 对标](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)
> - [基础主数据与入转调离头部产品对标](research-hcm-m0-core-master-data-benchmark-2026-12-08.md)
> 范围：组织 / 职位 / 职务族 / 职级 / 编制主数据，`employment` / `assignment` 三层，试用期，`hire / transfer / confirm_probation / terminate` 四命令与事件。
> 非范围：薪酬计税、招聘 ATS 全流程、排班算法、绩效、培训 LMS。
> 原则：单一事实、生效日唯一历史、事件驱动、旧表兼容迁移。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 契约 | 落地方式 |
|---|---|---|
| C1 | 人数四口径必须显式 | 自然人 `party(person)` / 雇佣 `employment` / 任职 `assignment` / 在岗职位 `position` 占用；报表与编制校验必须声明口径，禁止混用 |
| C2 | 人员三层 | `party(person)` → `employment`（法人雇佣关系，生效区间）→ `assignment`（任职：组织 + 职位 + 汇报 + FTE，可多段）；`employees` 降级为「主雇佣段」兼容投影 |
| C3 | 编制锚定职位 | 编制 / 预算挂 `position`（`org_unit` 级上限仅作二层软约束），占用由 active `assignment` 产生；禁止按人直接计编 |
| C4 | 生效日唯一历史 | `employment` / `assignment` / `probation` 均带 `effective_start_date` / `effective_end_date` / `effective_sequence`；禁止覆盖历史，更正走新序列 |
| C5 | 调动三形态 | 同法人 = 结束旧 assignment + 新建 assignment（同一 employment）；跨法人 = 结束旧 employment + 新建 employment；借调 = 新增 secondary / secondment assignment，不结束原任职 |
| C6 | 试用期挂任职 | `probation.assignment_id`；通过 → `passed`；延期 → 新 review 周期；不通过 → 结束该 assignment 并按需触发离职 |
| C7 | 变更全留痕 | `object_change_log` 记录实体 / 字段 / 前后值 / 生效日 / 序列 / 操作人 / 原因 / 流程实例 |
| C8 | 状态变更只写事件 | `employee.hired / transferred / terminated / probation_confirmed`、`assignment.created / ended`、`employment.ended`；下游只订阅，不做跨域双写 |
| C9 | 四命令幂等 | `hire / transfer / confirm_probation / terminate` 以 `process_instance_id` + 幂等键去重，重复调用返回首次结果 |
| C10 | 兼容迁移 | 先建新表并回填 → 双读校验 → 切换编制校验读路径 → `employees` 只读投影保留两个版本后下线 |
| C11 | 单一写入路径 | `employment` / `assignment` / `probation` / `object_change_log` 只由生命周期服务写；`employees` 投影、`assignment.probation_status`、`headcount_ledger`、`org_hierarchy` 均为派生，只有各自唯一生产者可刷新（见 §12） |
| C12 | 容量与强度单一解析 | 容量统一经 `resolve_position_capacity(position_id, as_of)`（有当期预算用预算，否则用职位字段）；强度先后 `headcount_check.mode` → `position_budget.allow_overlap`；调用方不得自行取值或再写第三套判断 |
| C13 | 权限事实单一解析 | 有效权限集只由 `permission_grant_resolver` 解析（user / org / position / assignment 四来源并集，按 as_of）；M2 起 `org_members` 是 assignment 投影，仅投影服务可写；行级维度只经 `dimension_object_mapping.yaml` 注册，禁止代码分支（见 §11.7 / §12） |

---

## 1. 范围、假设与非目标

### 1.1 范围内

| 子域 | 内容 |
|---|---|
| 组织主数据 | `org_unit` 多棵树（公司 / 事业部 / 部门 / 团队），法人归属，闭包表 `org_hierarchy`，按生效日重组 |
| 职位主数据 | `job_family` / `job_grade` / `position`，职位容量与招聘状态 |
| 雇佣与任职 | `employment`（法人雇佣段）、`assignment`（任职段，含主职 / 兼岗 / 借调） |
| 试用期 | `probation` 挂 assignment，评审 / 延期 / 不通过 |
| 入转调离 | `hire` / `transfer` / `confirm_probation` / `terminate` 四命令，流程实例与旅程编排 |
| 审计与口径 | `object_change_log`、四口径人数定义 |
| 编制账本（M3） | `position_budget` / `headcount_ledger`，超编告警与报表 |

### 1.2 关键假设

1. 「Offer 已接受」由外部招聘域提供，或以 `hire` 命令入参直接进入；本规格不实现招聘需求与 Offer 审批。
2. `party` / `person_profile` / `employees` / `org_legal_entity` / 码表 / `process_instance` / `journey` 已存在并稳定。
3. 薪酬、个税、社保由外部引擎；本文只输出口径、校验与事件。
4. 现有 `global_assignment`（外派）保留独立主记录；外派期间对任职的影响通过事件回写 `assignment`，不在外派域直接改任职表。

### 1.3 非目标

- 招聘需求、Offer 审批、ATS 全流程。
- 薪酬带宽计算、计税、社保公积金。
- 排班与工时算法（只提供「该任职是否允许排班 / 上岗」的校验接口）。
- 绩效、培训 LMS、继任与人才盘点（M3 之后再评估）。
- 组织重组审批流（仅做生效日 + 历史，不建 Reorg 审批）。

---

## 2. 领域模型

```text
主数据域（M1）
  ├─ org_unit（多棵树，挂法人）+ org_hierarchy（闭包）
  ├─ job_family / job_grade
  └─ position（编制与预算锚点）

雇佣域（M1 / M2）
  ├─ 聚合根 employment（party × 法人 × 雇佣段）
  └─ 聚合 assignment（employment × 组织 × 职位 × 生效段）
        └─ probation（挂 assignment）

入转调离（M2）
  ├─ 命令：hire / transfer / confirm_probation / terminate
  ├─ 流程：process_instance + journey（入职 / 调动 / 离职旅程模板）
  └─ 事件：employee.* / assignment.* / employment.*

账本与报表（M3）
  ├─ position_budget
  └─ headcount_ledger（日快照）
```

**跨聚合写规则**

| 规则 | 说明 |
|---|---|
| R1 | 主数据只被引用不被复制：`assignment.position_id` → `position`，业务表不冗余职位名称。 |
| R2 | 编制校验只读 `position` / `assignment` / `global_assignment`，不落「编制上下文表」。 |
| R3 | 旧 `employees` 与新 `employment` / `assignment` 由生命周期服务在同一事务内同步，禁止业务方直写任一侧。 |
| R4 | 离职清场由 journey 任务执行，生命周期命令只负责对象收口与事件。 |
| R5 | 外派 / 借调只写 `assignment`（`secondment` / `global`）与占用口径，不复制外派包数据。 |

---

## 3. 数据模型

> 通用列（不再重复）：`id` UUID 主键、`tenant_id`、`created_at` / `created_by`、`updated_at` / `updated_by`、`version`。
> 生效型表额外带：`effective_start_date DATE NOT NULL`、`effective_end_date DATE NULL`、`effective_sequence INT NOT NULL DEFAULT 1`。

### 3.1 `org_unit`

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| code | varchar(64) | NOT NULL，`UNIQUE (tenant_id, code)` | 组织编码 |
| name | varchar(200) | NOT NULL | |
| org_type | varchar(32) | NOT NULL，码表 `org_unit_type` | `company / business_unit / division / department / team` |
| legal_entity_id | uuid | NULL；`company` 必填 | FK `org_legal_entity` |
| parent_id | uuid | NULL | 同一棵树内自关联 |
| manager_employee_id | uuid | NULL | 组织负责人 |
| status | varchar(16) | NOT NULL | `active / inactive` |

索引：`idx_org_unit_parent (parent_id)`、`idx_org_unit_legal (legal_entity_id)`。

### 3.2 `org_hierarchy`（闭包表）

| 字段 | 类型 | 约束 |
|---|---|---|
| ancestor_id / descendant_id | uuid | NOT NULL，`UNIQUE (ancestor_id, descendant_id)` |
| depth | int | NOT NULL，自身 depth = 0 |
| effective_start_date / effective_end_date / effective_sequence | date / date / int | 重组按生效日重建 |

### 3.3 `job_family` / `job_grade`

| 表 | 关键字段 | 约束 |
|---|---|---|
| `job_family` | code / name / status(`active/retired`) | `UNIQUE (tenant_id, code)` |
| `job_grade` | code / name / level(int) / status | `UNIQUE (tenant_id, code)`；`level` 用于排序与后续薪酬带宽 |

### 3.4 `position`

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| code | varchar(64) | `UNIQUE (tenant_id, code)` | 职位编码 |
| title | varchar(200) | NOT NULL | 职位名称 |
| org_unit_id | uuid | NOT NULL | 归属组织 |
| reports_to_position_id | uuid | NULL，FK `position`（自引用） | 汇报职位；M1 可空，Q12 职位维度启用前要求非空率 ≥ 95% |
| job_family_code / job_grade_code | varchar(64) | NULL | 职务族 / 职级 |
| location_id | uuid | NULL | 工作地 |
| fte_capacity | decimal(9,2) | NOT NULL DEFAULT 1.00 | 单位职位容量 |
| headcount_limit | int | NOT NULL DEFAULT 1 | 编制上限（M1 岗位驱动；M3 接预算） |
| hiring_status | varchar(16) | NOT NULL | `open / frozen / closed` |
| status | varchar(16) | NOT NULL | `active / retired` |

### 3.5 `employment`

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| person_id | uuid | NOT NULL | FK `party`（`party_type='person'`） |
| employee_id | uuid | NULL | 兼容旧 `employees` 主键，回填期使用 |
| legal_entity_id | uuid | NOT NULL | 法人雇主 |
| employment_type | varchar(32) | NOT NULL | `full_time / part_time / intern / fixed_term`；**合同工 / 外包必须走 `external_worker`** |
| service_start_date | date | NOT NULL | 工龄起算日（跨法人调动可延续） |
| status | varchar(16) | NOT NULL | `planned / active / ended` |

约束：`UNIQUE (tenant_id, employee_id)`（回填期）；同一 `person_id + legal_entity_id` 同时段至多一条 `active`（若允许一人多雇佣，见 §9 Q1，放宽为多段）。

### 3.6 `assignment`

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| employment_id | uuid | NOT NULL | FK `employment` |
| position_id | uuid | M1 回填期 NULL；M2 起入职 / 调动必填 | FK `position` |
| org_unit_id | uuid | NOT NULL | 任职组织（可不同于职位组织） |
| manager_employee_id | uuid | NULL | 汇报对象 |
| location_id | uuid | NULL | 任职工作地 |
| fte | decimal(5,2) | NOT NULL DEFAULT 1.00 | 任职 FTE |
| assignment_type | varchar(16) | NOT NULL | `primary / secondary / secondment / global` |
| is_primary | boolean | NOT NULL DEFAULT false | 主职标记 |
| status | varchar(16) | NOT NULL | `planned / active / ended` |
| probation_status | varchar(16) | NOT NULL DEFAULT 'none' | `none / pending / passed / extended / failed`（冗余用于查询） |
| source | varchar(16) | NOT NULL | `hire / transfer / mobility / backfill / migration` |
| legacy_position_title | varchar(200) | NULL | 迁移期保留旧字符串，清理后下线 |

约束：`UNIQUE (employment_id, effective_start_date)`；部分唯一索引保证每个 `employment` 同时段至多一条 `is_primary = true AND status = 'active'`。

### 3.7 `probation`

| 字段 | 类型 | 约束 |
|---|---|---|
| assignment_id | uuid | NOT NULL，FK `assignment`；`UNIQUE (assignment_id, effective_start_date)` |
| start_date | date | NOT NULL |
| review_date | date | NOT NULL（评审日） |
| end_date | date | NULL（试用期结束日） |
| outcome | varchar(16) | NOT NULL DEFAULT 'pending'：`pending / passed / extended / failed` |
| extended_count | int | NOT NULL DEFAULT 0 |
| reviewer_employee_id | uuid | NULL |
| process_instance_id | uuid | NULL |
| remark | varchar(512) | NULL |

### 3.8 `object_change_log`

| 字段 | 类型 | 说明 |
|---|---|---|
| entity_type | varchar(32) | `employment / assignment / position / org_unit / probation` |
| entity_id | uuid | |
| change_type | varchar(16) | `create / update / end / correct` |
| field_name | varchar(64) | create / end 时为 NULL |
| before_value / after_value | text | JSON 或标量文本 |
| effective_date | date | 业务生效日（`effective_on`） |
| effective_sequence | int | |
| applied_at | timestamp | **双时间戳**：变更被录入 / 批准的时刻，与 `effective_date` 分离，支持「当时所知」回放 |
| actor | varchar(64) | 操作人 |
| reason_code | varchar(32) | 码表 `change_reason` |
| process_instance_id | uuid | NULL |
| created_at | timestamp | 行写入时刻 |

索引：`idx_change_log_entity (entity_type, entity_id, effective_date, effective_sequence)`。

### 3.9 `position_budget` / `headcount_ledger`（M3）

| 表 | 关键字段 |
|---|---|
| `position_budget` | `position_id`、`period`（如 `2026` / `2026H1`，替代单一 `fiscal_year`）、`budgeted_fte`、`budgeted_headcount`、`allow_overlap`（职位级是否允许超编）、`budgeted_amount`、`currency_code`、`status`；`UNIQUE (tenant_id, position_id, period)`。对齐 Oracle Position Budget 的「FTE + Headcount + Allow Overlap」三维，超编校验的执行点与强度由 `headcount_check` 统一解释 |
| `headcount_ledger` | `snapshot_date`、`org_unit_id`、`position_id`（NULL 表示组织汇总）、`natural_person_count`、`employment_count`、`assignment_count`、`fte`、`source`；`UNIQUE (tenant_id, snapshot_date, org_unit_id, position_id)` |

---

## 4. 状态机与生效日规则

### 4.1 任职生命周期

```text
planned → active → ended
                ↑
        probation_status: none / pending → passed | extended → failed
```

- 入职生效日到达前 `planned`，到达后 `active`；离职生效日后 `ended`。
- 同一 `employment` 的主职切换必须保证「任一日期恰有一条 active 主职」。

### 4.2 调动算法（`transfer`）

1. 判定 `transfer_type`：目标法人 = 当前法人 → `same_legal`；不同 → `cross_legal`；显式传 `secondment` → 借调。
2. 校验目标 `position`：存在、`hiring_status != closed`、占用 + FTE ≤ `headcount_limit`；调用 `headcount_check('transfer')`，强度按配置。
3. **同法人**：结束当前 active 主职 assignment（`effective_end_date` 按生效日前一日或同日序列切分），新建 assignment（`effective_sequence = 旧 + 1`），`employment` 不变。
4. **跨法人**：结束旧 employment + 其全部 assignments；新建 employment（新法人）+ 主职 assignment；`service_start_date` 按配置 `service_years_carry_over`（默认延续）。
5. **借调**：原 employment / 主职不变，新增 `assignment_type='secondment'` 的 secondary assignment（目标组织 / 职位），到期结束；编制按外派 `headcount_treatment` 同口径解释。
6. 写 `object_change_log`，发 `employee.transferred` 与 `assignment.*` 事件（同一事务）。

### 4.3 离职（`terminate`）两段式

1. 对象收口（命令内）：校验 `last_working_date`，结束全部 assignments 与 employment，`employees` 投影置 `terminated`。
2. 清场（journey）：创建离职旅程（账号、资产、门禁、排班、交接）；未完成任务不阻止对象收口，但阻止「离职结算完成」并进入升级队列。
3. 生效日发 `employee.terminated` 与 `employment.ended`。
4. 更正：以新 `effective_sequence` 追加反向记录恢复（`change_type='correct'`），不物理删除。

### 4.4 试用期

- `hire` 时按试用期政策生成 `probation`（`pending`，计算 `review_date`）。
- `confirm_probation(outcome=passed)`：`probation.outcome=passed`，`assignment.probation_status=passed`，发 `employee.probation_confirmed`。
- `extend`：`outcome=extended`，`extended_count+1`，重算 `review_date`；次数上限由政策配置。
- `failed`：`outcome=failed`，结束该 assignment；是否同时发起 `terminate` 由 §9 Q5 决定。

---

## 5. 事件契约

| 事件 | 触发 | 最小 payload |
|---|---|---|
| `employee.hired` | 入职生效 | `person_id, employment_id, assignment_id, employee_id, legal_entity_id, org_unit_id, position_id, effective_date` |
| `employee.transferred` | 调动生效 | `person_id, from_assignment_id, to_assignment_id, transfer_type, effective_date` |
| `employee.probation_confirmed` | 试用期结论 | `assignment_id, outcome, review_date, extended_count` |
| `employee.terminated` | 离职生效 | `person_id, employment_id, assignment_id, termination_type, last_working_date, reason_code` |
| `assignment.created` / `assignment.ended` | 任职段变化 | `assignment_id, employment_id, position_id, org_unit_id, effective_date` |
| `employment.ended` | 雇佣段结束 | `employment_id, person_id, legal_entity_id, end_date, reason_code` |

规则：事件走 `outbox_event`，含聚合版本号与幂等键；下游（编制、权限、排班、薪酬）只订阅，不回写本域。

v1.2 增补可选字段（跨法人 / 更正场景必填）：`process_instance_id`、`effective_sequence`、`applied_at`、`previous_employment_id`（仅 `transfer` 跨法人）、`reversal_of_event_id`（撤销 / 更正）。事件名与必填字段在 `meta/core/event_names.py` 注册为契约，payload 缺字段由契约校验直接拒绝，不允许「先发再补」。

---

## 6. 服务契约

统一入口 `meta/services/employee_lifecycle_service.py`，复用 `external_worker_account_service` 的 `_tenant_scoped_query / _tenant_scoped_execute`。

```python
hire(data_source, *, person_id, legal_entity_id, org_unit_id, position_id,
     employment_type, effective_date, probation_policy=None,
     actor='system', process_instance_id=None, request_id=None) -> dict

transfer(data_source, *, person_id, to_org_unit_id, to_position_id,
         effective_date, to_legal_entity_id=None, transfer_type=None,
         reason_code=None, actor='system',
         process_instance_id=None, request_id=None) -> dict

confirm_probation(data_source, *, assignment_id, outcome, review_date=None,
                  reviewer_employee_id=None, remark=None,
                  actor='system', process_instance_id=None) -> dict

terminate(data_source, *, person_id, last_working_date, termination_type,
          reason_code, actor='system',
          process_instance_id=None, request_id=None) -> dict
```

校验顺序（全部先于写入）：
1. 幂等命中（`process_instance_id` / `request_id`）→ 返回首次结果。
2. 对象存在与状态可执行（person / position / assignment / employment）。
3. 主数据引用有效（组织、职位、法人、码表）。
4. 生效日与序列冲突（同日同实体序列唯一）。
5. 编制校验（`headcount_check` 对应校验点）。
6. 事务内写：对象 + `employees` 投影 + `object_change_log` + 事件。

错误统一为 `LifecycleError(code, message)`，code 例：`person_not_found`、`position_closed`、`employment_conflict`、`effective_date_invalid`、`headcount_blocked`、`probation_outcome_invalid`。

---

## 7. 迁移方案（`employees` → `employment` / `assignment`）

1. **建表与 DQ**：新增 §3 各表与 YAML schema（`org_hierarchy` / `job_family` / `job_grade` / `probation` / `object_change_log`），由 `meta/migrations/v480__hcm_m1_master_data_rollout.py` 建表并注册 `hcm_job_master_status` / `hcm_change_entity` / `hcm_change_type` 枚举；M1 既有四表（`org_unit` / `position` / `employment` / `assignment`）在同一迁移做存在性兜底，不回收、不改列。对 `org_unit.code`、`position.code`、`assignment` 主职唯一等加 DQ 规则。
2. **回填作业** `meta/jobs/backfill_employment_assignment.py`：每条 `employees` 生成 1 条 `employment` + 1 条主职 `assignment`；`org_id → org_unit` 映射优先走 `position.org_unit_id`，其次 `security_org_id` 唯一映射，最后 `--default-legal-entity-id`；旧 `position` 字符串写入 `legacy_position_title`；contractor / dispatched 走 external_worker 计入 `excluded`；默认 dry-run，`--apply` 才写。
3. **双读校验**：报告 `employees` / `employment` / `assignment` 计数与逐员工缺口（`employees_without_employment`），差异必须为 0 才进入下一步。
4. **切换读路径**：`headcount_check_service` 的容量改读 `position.headcount_limit`、占用改读 active `assignment`；无职位时回退入参 `budgeted_fte`（兼容）。
5. **投影期**：`employees` 仅由生命周期服务写入，业务方只读；保留两个版本后评估下线。

回滚：新表与回填作业均可重复执行（幂等）；切换前保留开关 `HCM_ASSIGNMENT_READ_MODE=legacy|shadow|new`。

### 7.1 M2 落地补充（2026-12-08）

落地文件：

- `meta/services/employee_lifecycle_service.py`：`hire / transfer / confirm_probation /
  terminate / expire_due_assignments` 编排。
- `meta/services/employee_lifecycle_support.py`：读写、幂等、事件、旅程、主数据工具，
  避免单文件超 800 行棘轮。
- `meta/services/headcount_check_service.py`：新增 `resolve_position_capacity` /
  `count_position_occupancy`，`headcount_check` 增加可选 `occupied_override`；旧调用路径不变。
- `meta/core/event_names.py`：登记 `employee.hired/transferred/terminated/probation_confirmed`、
  `assignment.created/ended`、`employment.ended`。

与 §6 / §11 的实现期差异：

1. 新表未登记 `_tenant_scoped_*` 白名单，支撑件按表列自适应追加 `tenant_id`（有列才加），
   未直接复用 `external_worker_account_service`。
2. 编制校验由生命周期服务先算岗位容量与 active/planned 占用，再以 `occupied_override`
   注入 `headcount_check`，保持存量函数默认行为不变。
3. 旅程为尽力而为：流程实例 / 旅程创建失败不回滚主数据事务，返回 `journey_id=None`。
4. 幂等以 `request_id` 为准（`build_key` + `task_idempotency`），重放返回首次结果。
5. `hire` 以 `probation_months` 表达试用期（0 表示不启用），未实现 §6 的
   `probation_policy` 对象；`confirm_probation` 延期仅递增 `extended_count`，不新建周期行。

---

## 8. 分期与验收

### M1 基础主数据地基

状态：**已完成（2026-12-08）** — 5 张新表 + YAML 已建（v480 迁移 migrate / verify / rollback 与幂等性已验证）；回填作业 dry-run / apply / 幂等 / 双读报告已验证；核心 4 个验收测试全通过（未提交）。

交付：§3.1–3.8 表 + YAML schema + 回填作业 + 双读报告 + DQ 规则。

验收：
- `test_org_hierarchy_closure.py`（重组后按生效日查询正确）。
- `test_position_master_data.py`（唯一约束、招聘状态）。
- `test_employment_assignment_model.py`（主职唯一、序列）。
- `test_backfill_employment_assignment.py`（回填幂等、双读零差异）。
- `test_membership_reconcile.py`（成员对账只读、幂等、差异可复现；见 §11.7 M1-1）。
- `test_org_unit_security_org_mapping.py`（`security_org_id` 非空率 100%、映射值有效；见 §11.7 M1-0）。
- `test_security_member_exception.py`（到期失效、无权限码 403；见 §11.7 M1-2）。
- `python d:\filework\test.py --file meta/tests/service/test_employment_assignment_model.py` 通过。

### M2 入转调离编排

状态：**已完成（2026-12-08）** — `employee_lifecycle_service.py`（652 行门面）+
`employee_lifecycle_support.py`（402 行工具）落地，7 个生命周期事件已登记；6 个新增 E2E
用例全部通过（未提交）。`test_code_size_ratchet.py` 中本模块已合规，剩余失败项均为他人
in-flight 文件。

交付：四命令 + 生命周期事件 + 入职 / 调动 / 离职 journey 模板 + 编制校验接线。

验收（端到端）：
- `test_hire_flow.py`：Offer 已录用 → pre-hire → 生效日激活 → `employee.hired`。
- `test_transfer_same_legal.py`：同法人调动，旧任职结束、新任职生效、历史可回放。
- `test_transfer_cross_legal.py`：跨法人，旧 employment 结束、新 employment 建立、工龄规则生效。
- `test_secondment.py`：借调不结束原主职，到期自动结束。
- `test_probation_confirm.py`：通过 / 延期 / 不通过三条路径。
- `test_terminate_offboarding.py`：离职收口 + journey 清场阻断。
- `test_membership_projection.py`：hire / transfer / terminate 同事务投影；回滚无残留；交接期新旧组织成员交替正确（见 §11.7 M2-1/M2-2）。
- 所有用例走 `python d:\filework\test.py --file <相对路径>`。

### M3 后续重点能力

1. 技能域独立服务与单测（补齐现有 schema + gig 消费的缺口）。**（2026-12-09 已完成：`meta/services/skill_service.py` + 9 项单测）**
2. `position_budget` / `headcount_ledger` 与四口径人数报表，超编告警与阻断分离。**（2026-12-08 调整：预算与账本随财务模块规划，HCM 不建表，只消费只读预算）**
3. 合规子域：背景调查、职业健康、安全许可。**（2026-12-09 已完成 M3-3a/b/c：[合规子域实施规格](spec-hcm-compliance-subdomain-2026-12-09.md) 标「已实现」，34 项服务单测通过）**
4. 员工自助与审批门户（复用 `process_instance` 与统一审批收件箱）。**（2026-12-09 已评审：[员工自助与审批门户实施规格](spec-hcm-employee-self-service-portal-2026-12-09.md) v1.3，Q1–Q7 已定，实现方案见该文 §10，任务分解见 [tasks-hcm-self-service-portal](tasks-hcm-self-service-portal-2026-12-09.md)；边界为「复用 service_request / tasks / 消息，仅新增档案变更明细表」）**
5. 下游适配：薪酬、排班、权限中心（只给契约与事件）。**（2026-12-09 已完成：`meta/core/contracts/hcm_downstream.py`；排班 `staffing_gate` 合并资质与技能，强制技能缺失阻断上岗；薪酬 `payroll_snapshot` 只读快照；权限中心订阅事件声明；`validate_event_payload` 按 §5 校验；13 项契约单测）**

验收：技能匹配校验可阻断上岗；编制账本可按日回放且能解释差额；报表口径与 §0 C1 一致；权限侧 `test_position_scope_readonly.py`（只读、与 org 交集）与 `test_position_permission_binding.py`（人走权限留、到期失效、transfer 不继承）通过（见 §11.7 M3-1/M3-2）。

---

## 9. 决策待定项（阻塞编码）

| # | 决策 | 选项 | 影响 |
|---|---|---|---|
| Q1 | 是否允许一人多法人同时任职 | **已定（2026-12-08）：允许**；`employment` 多段 | 三层模型成立；报表按 `employment` 口径 |
| Q2 | 是否支持兼岗 / 多任职（含按任职授权） | **已定（2026-12-08）：支持**；`assignment` 多段 + 权限按 assignment | `assignment_type` 区分 primary/secondary/secondment；主职唯一 |
| Q3 | 编制是预算驱动还是岗位驱动 | **已定（2026-12-08）：随财务模块规划**；HCM M1 走岗位驱动（`headcount_limit`），不建 `position_budget` / `headcount_ledger` | HCM 范围收缩；预算由财务模块提供，HCM 保留 `resolve_position_capacity` 只读契约 |
| Q4 | 跨法人调动语义 | **已定（2026-12-08）：历史分段**（终止旧 employment + 新建）；工龄连续性放人员级字段 | 保留合同与审计历史；不合并 `employment` |
| Q5 | 试用期不通过是否自动发起离职 | **已定（2026-12-08）：仅结束 assignment**，不自动 terminate；由流程显式触发 | 发 `probation.failed` 事件；terminate 可带原因 |
| Q6 | 招聘 / Offer 是否纳入自建 | **已定（2026-12-08）：不纳入**；只消费已录用数据 | `hire` 以已录用数据为输入，保留事件订阅口 |
| Q7 | `employees` 长期保留为投影还是迁移后下线 | **已定（2026-12-08）：保留只读投影**，不设硬下线日期 | 写入口收敛；引用清零后再评审 |
| Q8 | 职位控制运行模式 | **已定（2026-12-08）：默认 `optional`**，租户可配 `required`；`disabled` 仅降级软警告 | 存量 `position_id` 缺失兼容；G5 要求非 `disabled` |
| Q9 | 编制预算是否允许外部来源 | **已定（2026-12-08）：随财务模块规划**；HCM 只读消费财务预算，不建 `source` / `external_ref` | 不在 HCM 建预算表，避免双写 |
| Q10 | 外派编制口径的载体 | **已定（2026-12-08）：沿用 `global_assignment.headcount_treatment`**，不新增 `headcount_primary` | 避免双写；报表层统一解析 |
| Q11 | 安全成员（`org_members`）是否由 primary assignment 派生 | 否（保持手工） / M1 只对账、M2 派生 + 例外 | 不派生则 Q12/Q13 建在漂移数据上；派生则 `org_members` 降为投影，写入收敛到生命周期事务 |
| Q12 | 是否引入 `position` 行级 scope 维度 | 不引入 / 只读维度、与 org 取交集（M2） | 依赖 Q8 ≠ `disabled` 与 `position.reports_to_position_id`；维度注册走 `dimension_object_mapping.yaml` |
| Q13 | 权限是否绑定任职 | 绑定 assignment / 绑定 position（席位） / 不绑定 | 绑定 position 才能「人走权限留」；assignment 只承载带到期日的临时授权 |

默认建议（未拍板前按此实现 M1，仅建表不接线）：Q1 允许、Q2 支持、Q3 岗位驱动 + M3 补预算、Q4 历史分段、Q5 仅结束 assignment、Q6 不纳入、Q7 保留投影两版本；Q8 `optional`（M1 允许 `position_id` 为空）、Q9 M3 增列并支持外部源（外部源只读）、Q10 沿用现有 `headcount_treatment`，不新增 `headcount_primary`；**Q11 M1 对账 / M2 派生 + 例外；Q12 默认不引入，触发条件满足后只读且与 org 取交集；Q13 绑定 position 而非 assignment（M3 试点），assignment 仅承载临时授权**。

以上默认建议与 §10 头部产品对标结论一致（Oracle/SAP 均以「结束旧雇佣 + 新建雇佣」表达跨法人；Oracle Position Budget 同时管 FTE 与 Headcount；试用期均挂任职侧）。Q3 若选「预算驱动」，`position_budget` 需提前到 M1，并按 §3.9 的 `period` / `budgeted_headcount` / `allow_overlap` 三维建表；组织级上限始终只是第二层软约束。Q10 若改为由 `assignment` 承载外派口径，必须整列迁移并删除 `global_assignment` 侧字段，禁止两边同时可写。

**2026-12-08 已确认**：Q1–Q13 全部拍板——Q1 允许、Q2 支持、Q3/Q9 预算随财务模块、Q4 历史分段 + 人员级连续工龄、Q5 仅结束 assignment、Q6 不纳入、Q7 保留只读投影、Q8 默认 `optional`、Q10 沿用 `headcount_treatment`；Q11 M1 对账 / M2 派生 + 例外；Q12 默认不引入、触发后只读且与 org 取交集；Q13 席位绑定 + 临时授权。可进入编码，实现顺序见 §11.7 及 [任务分解](tasks-hcm-permission-projection-2026-12-08.md)。

---

## 10. 头部产品对标摘要

> 详细拆解与参考链接见 [基础主数据与入转调离头部产品对标](research-hcm-m0-core-master-data-benchmark-2026-12-08.md)。本节只沉淀对契约有影响的结论。

| # | 对标结论 | 对本规格的落点 |
|---|---|---|
| 1 | **三层模型是必需的**。Oracle 用 Person → Work Relationship → Employment Terms → Assignment 承载法人；SAP 用多段 Employment 承载法人；Workday 无独立雇佣对象、跨法人靠改 Company worktag，是省略这一层的反例（研究 §4-1） | C2、§3.5 / §3.6；`employees` 不再承载雇佣事实 |
| 2 | **编制必须锚定 position，不能只锚 job 或组织**。Oracle Position Budget 同时校验 FTE 与 Headcount，并可配警告 / 阻断；SAP Position 携带 FTE 与在岗人；Workday 仅 Position Management 能报开放 / 已填；飞书、北森、金蝶编制均落到岗位维度（研究 §4-2） | C3、§3.9：`position_budget(position_id, period, budgeted_fte, budgeted_headcount, allow_overlap)`；组织级上限降为二层软约束 |
| 3 | **跨法人调动 = 结束旧雇佣段 + 新开雇佣段**。Oracle 全球调动结束旧 Work Relationship 并新建；SAP 国际调动为旧法人终止 + 新法人 Rehire with New Employment；借调新增临时 Assignment、不关原雇佣（研究 §4-3） | C5、§4.2 第 3–5 步 |
| 4 | **试用期挂 assignment，不挂 employment**。Oracle Start/End Probation 是 Change Assignment 动作；Workday 为 Worker 级独立对象；SAP 仅是 Job Information 日期字段（研究 §4-4） | C6、§3.7；`employment` 只留 `service_start_date` 与试用汇总标记 |
| 5 | **`employees` 应保留为只读投影**。被测产品均只有一个「人」的写入口，历史由生效日版本表承载；双写两套人员表必然口径漂移（研究 §4-5） | C10、§7 投影期与下线路径 |
| 6 | **`org_unit` 独立成树，法人是维度而非树节点**。Workday 把 Sup Org 与 Company/Cost Center 分开；SAP Legal Entity 只是组织链首段；国内产品多为多维组织（研究 §4-6） | §3.1；与现有安全组织 `org` 通过映射关联，不做物理合并 |
| 7 | **生效日要同时记「何时生效」与「何时录入」**。Rippling 明确 `applied_on` 与 `effective_on` 双时间戳，可拼完整时间线（研究 §4-7） | §3.8 `object_change_log.applied_at` |
| 8 | **流程壳与业务命令分离**。各厂商均以流程 / Action 框架承载审批与待办，业务变更本身是独立动作（研究 §4-8） | §6 校验顺序；命令只写对象与事件，审批与待办留给 `process_instance` / `journey` |
| 9 | **职位级硬阻断、组织级软警告**是主流默认。Oracle 双层校验可警告或阻断；国内产品多为超编预警 + 可配置阻断（研究 §4-9） | §4.2 第 2 步；强度仍由 `headcount_check` 的 `block / warn / off` 统一解释 |
| 10 | **职族 / 职级 / 岗位拆三表**。SAP Job Function → Job Family → Job Classification、Workday Job Catalog 均分层（研究 §4-10） | §3.3 / §3.4 保持三表，`position` 只引用不内联名称 |
| 11 | **M0 预留电子签与证明开具扩展点**。北森等把电子签嵌入入职合同、调动函、离职证明（研究 §4-11） | M2 / M3 范围外延：`e_sign` / `certificate_request` 作为事件订阅方接入，不进入本规格对象模型 |

**与 v1.0 的差异（已按研究修正）**

1. `position_budget` 由 `fiscal_year + budgeted_fte` 扩为 `period + budgeted_fte + budgeted_headcount + allow_overlap`（Oracle 三维口径）。
2. `object_change_log` 增加 `applied_at`，与 `effective_date` 构成双时间戳。
3. 明确 `org_unit` 与安全组织 `org` 只做映射、不合并；组织级编制上限仅作二层软约束。
4. Q1 / Q2 / Q4 / Q5 / Q7 的默认建议得到对标支持，维持不变。

---

## 11. 实现方案细化

> §0–§10 定「是什么」；本节定「落在哪、按什么顺序写、怎么灰度」。实现期以本节为施工图，与 §6 冲突时以 §0 契约为准。

### 11.1 模块落点

| 层 | 落点 | 职责 | 复用 / 依赖 |
|---|---|---|---|
| 命令层 | `meta/services/employee_lifecycle_service.py` | 四命令入口、P1–P5 编排、唯一人员写入口 | `meta/core/idempotency.py`、`meta/core/event_outbox.py` |
| 生效日规则 | lifecycle 内私有函数（先内聚，出现第二处复用再抽模块） | 区间闭合、`effective_sequence` 分配、前后夹逼 | 纯函数，不做 IO |
| 主数据服务 | `meta/services/hcm_master_data_service.py` | `org_unit` / `org_hierarchy` / `job_family` / `job_grade` / `position` 维护与闭包重建 | `_tenant_scoped_query` / `_tenant_scoped_execute` |
| 编制校验 | `meta/services/headcount_check_service.py`（改造） | 新增 `resolve_position_capacity(position_id, as_of)`；占用由 `employees` 切到 active `assignment` | 现有 `headcount_check`、`TREATMENTS`、checkpoint 配置 |
| 投影刷新 | lifecycle 内私有 `_refresh_employees_projection` | 同事务刷新 `employees`，字段映射见 §12 第 1–2 行 | 不独立成服务（避免第二个写入口） |
| 事件发布 | `meta/core/event_outbox.enqueue_event` + `meta/core/event_names.py` | 事件名 / payload 契约注册、同事务去重 | `PublisherContract` |
| 回填 | `meta/jobs/hcm_backfill_employment_assignment.py` | 幂等回填 + 双读报告 | §7 |
| 账本快照 | `meta/jobs/hcm_ledger_snapshot.py`（M3） | 日快照写 `headcount_ledger` | 只读 active `assignment` |
| 平台审计 | `meta/core/audit_service.py`（现有） | API 操作审计 | 与 `object_change_log` 分工，不合并 |

约定：M1 不搬迁现有 `_tenant_scoped_*`（多服务已从同一模块导入，搬迁只会扩大影响面）；新增代码沿用现有导入方式。编制校验过渡期保留 `budgeted_fte` 入参供 `legacy` 模式使用，`new` 模式下改由 `resolve_position_capacity` 内部提供，调用方不再传容量。

### 11.2 四命令事务边界与校验流水线

统一流水线（全命令共用）：

| 步 | 动作 | 失败行为 |
|---|---|---|
| P1 | 幂等领取：`idempotency.check_client_key` 或 `process_instance_id` 唯一索引 | 命中即返回首次结果，不开事务 |
| P2 | 引用加载与状态校验（person / legal_entity / org_unit / position / assignment / probation） | 业务错误，无写入 |
| P3 | 生效日夹逼：`prev.effective_start_date < effective_date ≤ next.effective_start_date`；同日按 `effective_sequence` 递增 | `effective_date_invalid` |
| P4 | 编制校验：`resolve_position_capacity` → `headcount_check`（checkpoint = `onboarding` / `transfer`） | block 强度下 `headcount_blocked` |
| P5 | 单事务写：业务表 + `object_change_log` + `employees` 投影 + `enqueue_event` | 任一步失败整体回滚 |
| P6 | 提交后异步：journey 任务行在 P5 同事务落表，由 worker 消费 | 不影响对象收口，只影响清场完成 |

外部系统（薪酬、账号、门禁）一律不在 P5 内同步调用；journey 不参与命令事务。

| 命令 | 事务内写入 | 事务外 |
|---|---|---|
| `hire` | `employment`×1 + 主职 `assignment`×1 + `probation`(0..1) + change_log + 投影 + `employee.hired` / `assignment.created` | 入职 journey |
| `transfer`（同法人） | 闭合旧 assignment + 新建 assignment + change_log×2 + `employee.transferred` / `assignment.ended` / `assignment.created` | 调动 journey |
| `transfer`（跨法人） | 闭合旧 `employment` 及其全部 assignment + 新建 `employment` + 新主职 assignment + change_log + `employment.ended` 等；`service_start_date` 继承在事务内完成 | 调动 journey |
| `transfer`（借调） | 新增 `secondment` secondary assignment（不动主职）+ change_log + `assignment.created` | 到期结束任务 |
| `confirm_probation` | `probation` 结论（延期则新周期 + `extended_count`）+ 派生 `assignment.probation_status` + change_log + `employee.probation_confirmed` | `failed` 时按 Q5 决定是否发起 `terminate` |
| `terminate` | 闭合全部 assignment + `employment` + 投影置 `terminated` + change_log + `employee.terminated` / `employment.ended` | 离职 journey（未完成阻止结算，不阻止收口） |

### 11.3 读写路径

| 场景 | 读 | 写 | 约束 |
|---|---|---|---|
| 当前在岗 | `employment` / `assignment`（as-of 今天） | 新表 | `status` 只作过滤辅助，判定仍以日期区间为准 |
| 历史回放 | `assignment` 区间 + `object_change_log` | 不写 | 必须带 `as_of`；禁止按 `created_at` 回放 |
| 兼容消费者 | `employees` 投影 | 仅 lifecycle 刷新 | `HCM_ASSIGNMENT_READ_MODE=legacy/shadow/new` |
| 编制校验 | `resolve_position_capacity` + active assignment | 不写 | shadow 期与 legacy 结果双读比对 |
| 人数报表 | 历史用 `headcount_ledger`；当日用实时聚合 | 仅快照 job 写账本 | 必须声明 C1 四口径之一 |

### 11.4 事件契约补充

- 事件名与 payload 在 `meta/core/event_names.py` 注册；`enqueue_event` 以 `(event_name, entity_id, transaction_id)` 做同事务去重，`transaction_id` 取 `process_instance_id` 或命令 `request_id`。
- 下游按 `(entity_id, effective_on, effective_sequence)` 幂等 upsert；乱序到达时只接受不早于已处理序列的写入，旧序列丢弃并记指标。
- 更正 / 撤销不删事件，追加反向记录并携带 `reversal_of_event_id`；`replay_dead` 沿用现有 outbox 能力。

### 11.5 灰度与回滚

1. 开关三档：`legacy`（读旧表）→ `shadow`（新旧双读、以旧为准）→ `new`（以新为准）。
2. 切换门槛：shadow 期人数 / 法人 / 组织 / 职位 / FTE 五维差异连续 7 个工作日为 0（阈值可配），且无 `employment_conflict` 类错误。
3. 回滚：开关回 `legacy` 即可；新表与新写入保留，投影继续刷新，不物理删除。
4. 数据修复：一律追加新序列（`change_type='correct'`），禁止 UPDATE 历史行；跨法人更正需整段重算（恢复旧 employment、关闭新 employment）。

### 11.6 测试矩阵

| 层 | 用例 | 关键断言 |
|---|---|---|
| 单元 | 生效日夹逼 / 序列分配 | 同日重复拒绝；倒序拒绝；闭合日 = 新起始日前一日或同日切分 |
| 单元 | 容量解析优先级 | 有当期预算用预算；无预算用 `headcount_limit` / `fte_capacity`；`allow_overlap=true` 把 block 降为 warn |
| 契约 | 事件 payload / 幂等 | 必填字段齐全；同 `transaction_id` 只入队 1 条；缺字段被契约拒绝 |
| 服务 | 四命令成功 + 错误码矩阵 | `person_not_found` / `position_closed` / `employment_conflict` / `effective_date_invalid` / `headcount_blocked` / `probation_outcome_invalid` |
| 迁移 | 回填幂等 + 双读 | 重复执行不新增行；五维 0 差异 |
| 投影 | `employees` 与新表一致 | 主雇佣段字段逐项一致 |
| 权限 | 解析器影子比对 / 成员投影 / 职位维度 | 旧实现差异按已知缺陷分类签认、之后新增差异为 0；投影随生命周期同事务；position 维度只读且与 org 交集 |
| E2E | §8 M2 六条 + 更正用例 | 更正不倒序、不级联；跨法人工龄延续 |

入口统一 `python d:\filework\test.py --file <相对路径>`；`--all` 存在并发假失败，须再跑 `--failed` 串行确认。

### 11.7 权限投影与绑定接线（Q11–Q13）

> 证据与产品取舍见 [职位、组织与权限关系研究](research-hcm-m0-position-org-permission-2026-12-08.md) §8；本节只定落点、顺序与验收。
> 文件级改动、函数清单、依赖闸门、验收命令与回滚见 [权限投影与席位绑定任务分解](tasks-hcm-permission-projection-2026-12-08.md)，本文不重复细项。

**P0 前置（独立于 Q11–Q13 决策，必须先做）**：统一「用户有效权限集」解析。现状有 5 份实现且语义不一致（`auth_provider` 含用户直授、`runtime_dimension_resolver` 不含祖先链，见 §12.1 第 17 行）。不先收敛，Q11/Q13 每加一个来源就会多出一份实现。

- 落点 `meta/core/permission_grant_resolver.py`（L0，interceptor 可直接依赖，避免 L0 反向依赖服务层）。
- 唯一入口：`resolve_permission_set_ids(ds, user_id, *, as_of=None, include=('user','org','position','assignment')) -> list[int]`。
- 来源：`user` = `user_permission_sets`；`org` = `org_permission_sets` 经成员有效组织（含祖先链）；`position` = primary assignment → `position_permission_sets`（按 as_of）；`assignment` = `assignment_permission_grant`（`expires_at > as_of`）。
- 语义：并集去重，不做「拒绝优先」的隐式覆盖；生效过滤必须在 SQL 内完成，不在 Python 二次筛。
- 灰度：`PERMISSION_RESOLVER_MODE=legacy` / `shadow` / `new`；shadow 期对 5 个旧调用点逐用户比对，首轮差异按已知缺陷（用户直授、祖先链、运行时无祖先）分类签认，之后新增差异必须为 0 才允许切 `new`。

**Q11 安全成员投影**

| 项 | 决策 |
|---|---|
| 权威源 | `assignment`（primary，as_of）为逻辑权威；`org_members` 降为投影；例外以 `security_member_exception` 为唯一声明 |
| 组织映射 | `org_unit.security_org_id`（FK `orgs.id`）是投影唯一换算依据；M2-2 前非空率必须 100%；`org_unit` 只映射、不挂权限 |
| 表增量 | `org_members` 增 `source`（derived/manual/exception）、`source_assignment_id`、`effective_from`、`effective_to`、`access_mode`（read/write，承载交接期只读）；`security_member_exception(user_id, org_id, reason, expires_at, created_by)` |
| 写入者 | 唯一写入者 `meta/services/org_membership_projection_service.py`，由 hire / transfer / terminate 在 P5 同事务调用；M2 起禁止 `org_service.add_member`、`user_api` 直写 |
| 对账 | M1 `meta/jobs/membership_reconcile.py` 只输出差异 JSON + 指标，不改数据；M2 后改为巡检告警 |
| 过渡期 | 交接期提前 N 天授新组织只读、旧组织保留到生效日 +1 天；N 进租户配置，不写死 |

**Q12 职位维度（只读）**

| 项 | 决策 |
|---|---|
| 注册 | `dimension_object_mapping.yaml` 新增 `position` 行：`value_table=positions`、`filter_through_hierarchy=true`、`parent_field=reports_to_position_id`、`read_only=true`；禁止代码里 `if dimension_code == 'position'` |
| 引擎 | `permission_dimension_engine.expand_generic_dimension_subtree` 增加 `parent_field` 参数（白名单校验，默认 `parent_id`），由 mapping 配置透传 |
| 交集 | position 条件与 org 条件 AND；`read_only=true` 时写作用域拦截器忽略该维度 |
| 准入 | Q8 ≠ `disabled`；`positions.reports_to_position_id` 非空率 ≥ 95% 才允许启用 |

**Q13 席位绑定 + 临时授权**

| 项 | 决策 |
|---|---|
| 席位绑定 | `position_permission_sets(position_id, permission_set_id, created_at, created_by)`：在 `position.yaml` 以 forward `many_to_many` 声明，由 schema 生成器出 DDL；禁止手写建表、禁止在 `position` 表内联权限集字段 |
| 临时授权 | `assignment_permission_grant(assignment_id, permission_set_id, expires_at, reason, approved_by, created_at)`：一等 BO（YAML），仅 primary assignment 可申请，到期自动失效、不物化 |
| 调动 | 旧 position 绑定不随人走；新 assignment 默认不继承；不提供「按人复制角色」默认动作（需要时做显式动作） |
| 权限码 | `security:member:exception`、`assignment_permission_grant:grant / revoke` 进权限元数据，不散落为代码字符串 |

**任务与验收**

| 阶段 | 任务 | 产物 | 验收 |
|---|---|---|---|
| P0-1 | 建统一解析器 + 影子比对工具 | `meta/core/permission_grant_resolver.py`、`meta/tests/core/test_permission_grant_resolver.py` | 旧实现差异按已知缺陷分类签认，签认后新增差异为 0 |
| P0-2 | 切换调用点 + 静态禁令 | 5 个调用点改造、`meta/tests/architecture/test_permission_single_source.py` | 除解析器外无 `org_permission_sets` / `user_permission_sets` 授权查询；白名单限期清零 |
| M1-0 | `org_unit` → `orgs` 映射 | `org_unit.security_org_id` + 回填校验作业 | 非空率 100%、映射值全部有效；缺失时不得启动投影 |
| M1-1 | 成员对账作业 | `meta/jobs/membership_reconcile.py` | 差异可复现、只读、不产生写事务 |
| M1-2 | 例外 BO + API | `meta/schemas/security_member_exception.yaml` | 到期自动失效；无权限码时 403 |
| M2-1 | 成员投影服务 | `meta/services/org_membership_projection_service.py` | 事务回滚无残留；跨法人调动交接期成员正确 |
| M2-2 | 成员来源切换 | `HCM_MEMBERSHIP_SOURCE=legacy / shadow / projection` | shadow 连续 7 个工作日差异为 0 |
| M3-1 | position 维度 | `dimension_object_mapping.yaml` + 引擎 `parent_field` | 与 org 交集正确；写路径不受该维度影响 |
| M3-2 | 席位绑定 + 临时授权 | `position.yaml` association + `assignment_permission_grant.yaml` | 人走权限留；到期失效；transfer 不继承 |

依赖顺序固定：P0 → Q11（M1-0 组织映射 → M1-1 对账 → M2 投影）→ Q12 / Q13（M3）。Q12、Q13 均以 M1 的 `position` / `assignment` 表存在为前提，不得先于主数据建表接线。逐任务的文件级改动、依赖闸门与回滚见 [任务分解](tasks-hcm-permission-projection-2026-12-08.md)。

---

## 12. 单一事实审计

> 判据：同一事实只允许一个权威源 + 一个写入者；其余载体只能是派生，且必须说明刷新时机与校验方式。

### 12.1 重复事实清单

| # | 事实 | 载体（现状 / 拟） | 冲突点 | 权威源（唯一） | 派生与写入禁令 | 校验方式 |
|---|---|---|---|---|---|---|
| 1 | 雇佣事实 | `employees` ↔ `employment` | 两套人员表并存 | `employment` | `employees` 仅主雇佣段投影，仅 lifecycle 同事务刷新；禁止业务方 SQL 写 | 双读五维比对 |
| 2 | 任职事实 | `employees.org_id/position` ↔ `assignment.org_unit_id/position_id` | 旧字段为单值 + 字符串 | `assignment` | `legacy_position_title` 只读展示；切读后禁止用 `employees.position` 计编 | 投影一致性 |
| 3 | 试用期结论 | `probation.outcome` ↔ `assignment.probation_status` | 双写易漂移 | `probation.outcome`（最新序列） | `probation_status` 为派生缓存，仅 lifecycle 同事务刷新；禁止业务更新 | 派生一致性用例 |
| 4 | 职位编制容量 | `position.headcount_limit` ↔ `position_budget.budgeted_headcount` | 两个上限 | 有当期预算行用预算，否则用职位字段 | 只能经 `resolve_position_capacity` 取值；禁止调用方自算 | 优先级单测 |
| 5 | 职位 FTE 容量 | `position.fte_capacity` ↔ `position_budget.budgeted_fte` | 同上 | 同上 | 同上 | 同上 |
| 6 | 编制占用 | active `assignment` ↔ `employees` 计数 ↔ `headcount_ledger` | 三个数 | 实时 = active assignment（按 treatment 口径）；历史 = `headcount_ledger` | 账本只由快照 job 写；报表必须声明 as_of 与口径 | 账本与实时差异可解释 |
| 7 | 外派编制口径 | `global_assignment.headcount_treatment` ↔ 拟新增 `assignment.headcount_primary` | 新增即重复，且丢 `split` 语义 | 现有 `headcount_treatment`（`home_only/host_only/split/excluded`） | 不新增 `headcount_primary`；`assignment` 只存类型引用 | 见 §9 Q10 |
| 8 | 法人归属 | `org_unit.legal_entity_id` ↔ `employment.legal_entity_id` | 同名不同义 | 合同 / 发薪 / 编制法人 = `employment`；组织归属 = `org_unit` | 不得由组织法人推导雇佣法人；两者不一致时调动告警 | 调动入参校验 |
| 9 | 汇报线 | `assignment.manager_employee_id` ↔ `org_unit.manager_employee_id` ↔ 职位树 | 三个候选 | `assignment.manager_employee_id` | 组织负责人只做流程路由；职位树只做展示，均不参与汇报链计算 | 汇报链查询只走 assignment |
| 10 | 工龄与入职日 | `employment.service_start_date` ↔ `employees.hire_date` | 跨法人后两者不等 | 工龄 = `service_start_date`；入职日 = `hire_date` | 调动不得改写 `hire_date`；`service_start_date` 按策略继承 | 跨法人用例 |
| 11 | 生效历史 | 生效行 ↔ `object_change_log` ↔ 平台审计 | 三处留痕 | 业务历史 = 生效行 + `object_change_log`；操作审计 = `audit_service` | 禁止用平台审计重建业务历史；禁止按 `created_at` 回放 | 抽查前后值 |
| 12 | 状态与日期 | `assignment.status` ↔ 生效区间 | `status` 可漂移 | 生效区间 | `status` 为派生；历史查询必须带 as_of，禁止仅 `status='active'` | 区间回放测试 |
| 13 | 编制强度 | `headcount_check.mode` ↔ `position_budget.allow_overlap` | 两个开关语义重叠 | 先 `mode` 后 `allow_overlap` | `off` 直接跳过；`allow_overlap=true` 把 block 降为 warn；禁止第三套判断 | 优先级单测 |
| 14 | 组织树 | `org_unit.parent_id` ↔ `org_hierarchy` | 父子链与闭包 | `parent_id` | 闭包为派生索引，只能由主数据服务重建；禁止手工插闭包 | 闭包与 parent 一致性 job |
| 15 | 主数据引用 | `position.job_family_code/job_grade_code` ↔ 两表 `code` | 名称内联风险 | `job_family` / `job_grade` 表 | code 不可改名，变更 = `retired` + 新建；`position` 不内联名称 | 码表校验 |
| 16 | 安全组织 | `org` ↔ `org_unit` | 两套组织并行 | `org` = 安全域；`org_unit` = 人事组织 | 只建映射表，不合并、不互写 | 映射完整性检查 |
| 17 | 有效权限集 | `auth_provider` / `permission_service` / `data_permission_interceptor` / `write_scope_interceptor` / `runtime_dimension_resolver` | 5 份实现，来源与继承语义不一致 | `permission_grant_resolver` | 任何模块不得直查 `org_permission_sets` / `user_permission_sets` / `org_members` 求授权；仅解析器可查 | 影子逐用户比对；静态禁令测试 |
| 18 | 安全成员 | `org_members`（手工） ↔ primary `assignment` | 手工维护与任职事实漂移 | M1 期 `org_members`；M2 起 `assignment` + 例外 | `org_members` 降为投影，仅投影服务可写；禁止 `add_member` 直写 | 对账 job；投影一致性 |
| 19 | 成员例外 | `org_members.manual` ↔ `security_member_exception` | 若例外也直接加成员则形成双事实 | `security_member_exception` | 例外唯一声明源，`org_members` 中对应行只是投影；禁止旁路加人 | 到期重算；审计核对 |
| 20 | 职位权限 | `position_permission_sets` ↔ 任何 "岗位角色" 内联字段 | 重复绑定 | `position_permission_sets` | 禁止在 `position` 表内联 `permission_set_id`；绑定只走 association 动作 | schema 审查 |
| 21 | 临时授权 | `assignment_permission_grant` ↔ 临时加入 `org_members` | 两条临时授权路径 | `assignment_permission_grant` | 禁止用「临时加组织」模拟代理/项目授权；必须有到期日与审批人 | 到期与审计检查 |
| 22 | 行级维度注册 | `dimension_object_mapping.yaml` ↔ 代码硬编码 `'org'` | `org_scope_service` 已硬编码单维度 | `dimension_object_mapping.yaml` | 新维度必须走 mapping + 引擎配置；禁止 `if dimension_code == 'x'` 分支 | 配置驱动测试 |

### 12.2 写入禁令（评审 checklist）

1. 除 lifecycle 服务外，任何模块不得直接写 `employees`、`assignment.probation_status`、`headcount_ledger`、`org_hierarchy`。
2. 不得新增与 §12.1 权威源并行的第二字段（如 `assignment.headcount_primary`）。
3. 不得用 `status` 单独判定历史在岗，必须带日期区间。
4. 不得在调用方自行计算编制容量或强度；只能走 `resolve_position_capacity` + `headcount_check`。
5. 不得修改主数据 `code`；不得写入 `9999-12-31` 哨兵，无限远统一 `NULL`。
6. 不得删除或原地改历史行；更正一律新序列 + `change_type='correct'`。
7. 不得用平台操作审计替代 `object_change_log`，反之亦然。
8. 不得在 `permission_grant_resolver` 之外查询 `org_permission_sets` / `user_permission_sets` / `org_members` 求授权；遗留点必须进白名单并限期清零。
9. M2 起不得直接调用 `org_service.add_member` 或 SQL 写 `org_members`；例外只能经 `security_member_exception` API。
10. 不得为 `position` 维度写代码分支或在 `position` 表内联权限集；维度注册与绑定必须走 YAML 元数据。

### 12.3 深挖报告三项建议的处置

| 建议 | 结论 | 落点 | 理由 |
|---|---|---|---|
| `position_mode`（required / optional / disabled） | 建议采纳，进 §9 Q8 | §3.4 / §11.1 容量解析 | 对标 SF implicit position management 与 Workday 两种 staffing model；默认 `optional`，不阻塞 M1 |
| `position_budget.source` + `external_ref` | 建议采纳，进 §9 Q9、M3 | §3.9 | 客户已有财务预算系统时预算必须外部只读，否则形成第二套金额事实 |
| `assignment.headcount_primary` | 建议不采纳，进 §9 Q10 | §12.1 第 7 行 | 与现有 `global_assignment.headcount_treatment` 重复，且布尔值无法表达 `split` 口径；若要迁移须整列搬走、删除旧字段 |