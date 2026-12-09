# 人员信息、资质、外派与外部用工：实施规格

> v1.3 · 2026-12-08 · 性质：**实现规格（以本文为准）**
> 状态：P0 已实现（§11.1 全部勾选）；P1 除技能域独立服务/单测外已实现；P2 运维加固待启动
> 变更：v1.3 回流实现进度（§11.1 验收勾选、§16 派遣包发布服务落地、外派三形态端到端用例）；v1.2 依据 Oracle / Workday 头部产品研究，补齐外部人员身份锚、账号角色、人员查重合并与资质挂载；v1.1 完成单一事实审视（§14 SS1–SS23），修正 11 处双真源并新增接口契约（§15）。
> 上游研究：
> - [入转调离对象与流程细化](research-hcm-object-model-hire-transfer-exit-2026-12-05.md)（第 16–21 节：人员信息、资质、外派、外包、覆盖度、二次研究与 T1–T10）
> - [人员模型、组织模型与编制深度分析](research-hcm-person-org-headcount-deep-dive-2026-12-05.md)
> - [SAP Fieldglass 外部劳动力研究](research-sap-fieldglass-external-workforce-2026-12-05.md)
> 范围：在既有 `party → person_profile → employee`（薄雇佣）模型之上，补齐**人员档案扩展、资质合规、全球外派、外部劳动力**四个子域的表级/字段级/状态机/事件契约；`employment` / `assignment` 为规划中的雇佣/任职层，落地前由 `employee` 及其扩展字段承载，本文出现处均按此映射。
> 原则：不推翻既有人员模型；能扩展不新建；每个"事实"只允许一个真源；外部人员不得进入 `employee` / `employment`。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 契约 | 落地方式 |
|---|---|---|
| C1 | 人员档案分五层，字段归属固定 | 身份=`party(person)` + `person_profile`，联系=`person_contact`，家庭=`dependent`，支付=`person_bank_account`，雇佣=`employee`（薄雇佣；`employment` / `assignment` 为规划层），文档/资质=独立子域 |
| C2 | 证件与通用文档分表 | 护照/签证/工作许可 → `person_identification`（专用、强校验、带到期）；劳动合同/学历证明/背调 → `person_document`（通用、可配置类型、带附件） |
| C3 | 资质是"定义→要求→持有→证据→验证"闭环 | 5 张核心表 + `recertification_task`；法定资质过期即失效并硬阻断 |
| C4 | 外派有独立主记录与派遣包 | `global_assignment` 关联 home/host；`assignment_package` / `mobility_document` / `cost_allocation` / `repatriation_plan` 四张附表 |
| C5 | 外派编制口径必须显式 | `global_assignment.headcount_treatment ∈ {home_only, host_only, split, excluded}`，默认 `home_only` |
| C6 | 外部劳动力是独立域 | `external_worker` 无 `employment`；`person_id` **NOT NULL**（= `party(person)` 身份锚）；`supplier/engagement/work_order/timesheet/invoice` 自成闭环 |
| C7 | 编制校验是独立服务 + 六个校验点 | 招聘需求、Offer、入职、调动、外派、外包准入；强度 `block/warn/off` 可配 |
| C8 | 状态变更只写事件，下游只订阅 | `outbox_event` + 聚合版本号 + 幂等键；不做跨域同步双写 |
| C9 | 生效日期是唯一历史机制 | 所有人事事实表带 `effective_start_date` / `effective_end_date` / `effective_sequence`；禁止物理覆盖历史 |
| C10 | 敏感字段单独授权 | 证件号、银行账号、健康、生物特征、薪资包走字段级加密 + 独立权限码 + 访问审计 |
| C11 | 字段冲突以 §14 为准 | SS1–SS23 是字段级唯一真源清单；与本文其他表述冲突时以 SS 裁定为准 |

---

## 1. 范围、假设与非目标

### 1.1 范围内

| 子域 | 内容 |
|---|---|
| 人员档案 | 联系方式、地址、家庭成员、银行账户、通用文档、专用证件 |
| 资质合规 | 资质定义、岗位/职位要求、人员持有、证据、验证、到期与重训 |
| 全球外派 | 短期派驻、长期派遣/借调、本地化雇佣；派遣包、签证、成本分摊、回国 |
| 外部劳动力 | 供应商、外部人员、用工需求/SOW、工时、费率、开票、离场回收、分类复核 |

### 1.2 关键假设

1. 既有 `party` / `person_profile` / `employee` 已存在：`person` 指 `party_type='person'` 的 party，`person_profile` 与其 1:1，`employee` 承载在职唯一与法人雇主（薄雇佣）。`employment` / `assignment` 为规划层；在其落地前，本文的雇佣/任职约束由 `employee` 承担。
2. 已有统一码表机制（`code_table` / `code_value`），新增枚举优先入码表，不在业务表硬编码。
3. 已有附件存储（对象存储或文件服务），本 spec 只存 `document_ref`。
4. 薪酬/税务为外部引擎或独立域，本 spec 只存政策、金额与接口契约，不实现计税。

### 1.3 非目标

- 薪酬计算、个税、社保公积金计算（只做口径与事件输出）。
- 招聘流程与 Offer 审批（只消费"候选人已录用"事件）。
- 时间与排班算法（只提供"资质是否允许排班"的校验接口）。
- 全球移动性政策引擎（税负平衡估算、超政策审批流）——本期只存结果与政策引用。
- 电子签平台对接细节（只保留 `sign_status` 与回执引用）。

---

## 2. 领域划分与聚合根

```text
人员域（Person Domain）
  ├─ 聚合根 party(person)，person_profile 为 1:1 扩展
  ├─ 聚合 person_contact / person_bank_account / dependent / person_document / person_identification
  └─ 引用 employee、assignment（不拥有）

雇佣域（Employment Domain）        ← 既有
  ├─ 聚合根 employee（薄雇佣，在职唯一；employment 为规划层）
  └─ 聚合 assignment（规划层，含 probation、cost_allocation 的任职侧分摊）

资质域（Qualification Domain）
  ├─ 聚合根 qualification_def
  ├─ 聚合 qualification_requirement（按作用域）
  └─ 聚合根 qualification_holding（统一挂 party，内部员工与外部人员同表，含 evidence/verification）

外派域（Mobility Domain）
  ├─ 聚合根 global_assignment
  └─ 聚合 assignment_package / mobility_document / cost_allocation / repatriation_plan

外部劳动力域（External Workforce Domain）
  ├─ 聚合根 supplier
  ├─ 聚合根 external_worker
  ├─ 聚合根 engagement（含 work_order、rate_card）
  └─ 聚合 timesheet / invoice / security_access / asset / do_not_rehire / classification_review

流程域（Workflow Domain）          ← 既有，需补四态
  └─ 聚合根 process_instance，挂 journey / journey_task
```

**跨聚合写规则**

| 规则 | 说明 |
|---|---|
| R1 | 资质域只读 `employee` / `external_worker` 的状态用于准入判断，不写回；持有事实统一写 `qualification_holding(holder_party_id)`。 |
| R2 | 外派域只读 `employee`（及规划中的 `employment` / `assignment`），外派产生的任职变更通过事件由雇佣域执行。 |
| R3 | 外部劳动力域只读 `party(person)`（`person_id` NOT NULL），不得创建/修改 `employee` / `employment`；账号只按 worker type 授角色。 |
| R4 | 编制服务只读各域事实，校验结果以返回值 + 事件形式给出，不落"编制上下文表"。 |

---

## 3. 数据模型

> 通用列（下文不再重复）：`id` UUID 主键、`created_at` / `created_by`、`updated_at` / `updated_by`、`version`（乐观锁）、`tenant_id`（如多租户）。
> 生效型表额外带：`effective_start_date DATE NOT NULL`、`effective_end_date DATE NULL`、`effective_sequence INT NOT NULL DEFAULT 1`。

### 3.1 人员档案扩展

#### `person_contact`（联系层，多值）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| person_id | uuid | FK person, NOT NULL | |
| contact_type | varchar(32) | NOT NULL，码表 `contact_type` | 手机/邮箱/现居地址/户籍地址/通讯地址/紧急联系人电话 |
| value | varchar(512) | NOT NULL | 电话、邮箱或地址文本 |
| country_code | char(3) | NULL | 地址类必填 |
| is_primary | boolean | NOT NULL DEFAULT false | 同类型至多一条 primary（部分唯一索引） |
| is_verified | boolean | NOT NULL DEFAULT false | |
| effective_start_date / effective_end_date | date | NOT NULL / NULL | 多值历史 |

索引：`uk_person_contact_primary (person_id, contact_type) WHERE is_primary`；`idx_person_contact_person (person_id)`。

#### `dependent`（家庭层）

| 字段 | 类型 | 约束 |
|---|---|---|
| person_id | uuid | FK person |
| dependent_person_id | uuid | NULL，FK person（同一自然人可为他人受抚养人） |
| full_name | varchar(200) | NOT NULL（无 person 记录时） |
| relationship_code | varchar(32) | 码表 `relationship` |
| birth_date | date | NULL |
| gender_code | varchar(16) | NULL |
| nationality_code | char(3) | NULL |
| is_tax_dependent / is_benefit_eligible | boolean | 默认 false |
| effective_start_date / effective_end_date | date | 福利资格历史 |

#### `person_bank_account`（支付层，多值 + 历史）

| 字段 | 类型 | 约束 |
|---|---|---|
| person_id | uuid | FK person |
| bank_country | char(3) | NOT NULL |
| bank_name | varchar(200) | NOT NULL |
| account_no_encrypted | text | NOT NULL（加密存储，检索用 `account_no_hash`） |
| account_no_hash | char(64) | 唯一辅助索引 |
| routing_no / iban / swift | varchar(64) | NULL |
| currency_code | char(3) | NOT NULL |
| account_purpose | varchar(16) | `salary / reimbursement / allowance` |
| is_primary | boolean | 同币种至多一条 primary |
| effective_start_date / effective_end_date | date | 历史不可覆盖 |

⚠ 权限：`account_no_encrypted` 仅薪酬角色可解密；其他角色只读末四位。

#### `person_document`（通用文档）

| 字段 | 类型 | 约束 |
|---|---|---|
| person_id | uuid | FK person |
| document_type_id | uuid | FK `document_type`（可配置：劳动合同、学历证明、背调报告、体检报告、离职证明…） |
| document_no | varchar(128) | NULL |
| issue_date / expiry_date | date | NULL / NULL |
| issuing_authority | varchar(200) | NULL |
| document_ref | varchar(512) | NOT NULL，附件引用 |
| status | varchar(16) | `draft / active / expired / revoked` |
| approval_instance_id | uuid | NULL，如需审批 |
| is_sensitive | boolean | 触发字段级安全 |

> 边界（SS2）：护照、签证、工作/居留许可、驾照、身份证等**证件**不得存入本表，统一存 `person_identification`；本表只承载"证明性文书"（合同、学历、背调、体检）。

#### `person_identification`（专用证件）

| 字段 | 类型 | 约束 |
|---|---|---|
| person_id | uuid | FK person |
| id_type | varchar(32) | NOT NULL：`national_id / passport / driver_license / work_permit / residence_permit / visa` |
| id_number_encrypted | text | NOT NULL（加密 + hash 检索） |
| id_number_hash | char(64) | 唯一索引（同类型不重复） |
| issuing_country | char(3) | NOT NULL |
| issue_date / expiry_date | date | NOT NULL / NULL |
| issue_place | varchar(200) | NULL |
| multi_entry_flag | boolean | 签证类 |
| status | varchar(16) | `active / expired / revoked / lost` |
| verified_at / verified_by | timestamp / uuid | 验证留痕 |

> 校验：`id_type in ('passport','visa','work_permit','residence_permit')` 时 `expiry_date` 必填；过期由定时任务置 `expired` 并发事件。

### 3.2 资质合规

#### `qualification_def`（定义）

| 字段 | 类型 | 约束 |
|---|---|---|
| code | varchar(64) | 全局唯一 |
| skill_id | varchar(64) | NULL，FK `skills.code`；资质与技能目录一对一关联，不重复维护（SS9） |
| name | varchar(200) | NOT NULL |
| category | varchar(32) | `education / professional_license / certification / safety / language / skill_cert` |
| issuing_authority | varchar(200) | NULL |
| country_code | char(3) | NULL |
| validity_months | int | NULL（NULL=长期有效） |
| reverification_cycle_months | int | NULL（法定资质默认 12/24） |
| renewal_rule | varchar(32) | `none / exam / training / ceu / employer_attest` |
| is_legally_required | boolean | 决定硬阻断 |
| level_model | json | NULL，等级定义（如初级/中级/高级） |
| status | varchar(16) | `active / retired` |

#### `qualification_requirement`（要求）

| 字段 | 类型 | 约束 |
|---|---|---|
| qualification_code | varchar(64) | FK `qualification_def.code` |
| scope_type | varchar(16) | `job / position / assignment / org / project / external_engagement` |
| scope_id | uuid | 与 `scope_type` 组合 |
| is_mandatory | boolean | 强制/可选 |
| min_level | varchar(32) | NULL |
| require_valid | boolean | 默认 true |
| effective_start_date / effective_end_date | date | 要求本身可随时间变化 |

唯一约束：`(qualification_code, scope_type, scope_id, effective_start_date)`。

#### `qualification_holding`（统一持有：只挂 party）

| 字段 | 类型 | 约束 |
|---|---|---|
| holder_party_id | uuid | NOT NULL，FK `party`；内部员工与外部人员共用同一持有表（SS9） |
| holder_ref_id | uuid | NULL，冗余关联 `employee_id` / `external_worker_id`，仅供查询，不参与唯一性 |
| qualification_code | varchar(64) | FK def |
| certificate_no | varchar(128) | NULL |
| level | varchar(32) | NULL |
| issue_date / expiry_date | date | issue NOT NULL；有效期资质 expiry NOT NULL |
| status | varchar(16) | `unverified / valid / expiring / expired / revoked / suspended` |
| verification_status | varchar(16) | `not_verified / pending / verified / failed` |
| verification_source | varchar(16) | `self / hr / issuer / third_party` |
| verified_at / verified_by | timestamp / uuid | |
| next_review_date | date | = 到期日或复核周期 |
| source | varchar(16) | `self_report / recruiting / training / interface / migration` |

索引：`idx_qh_holder_status (holder_party_id, status)`、`idx_qh_expiry (expiry_date)`。
唯一约束：`(holder_party_id, qualification_code, issue_date)`，防止同人同证重复录入。

#### `qualification_evidence`

| 字段 | 类型 | 说明 |
|---|---|---|
| holding_id | uuid | FK holding |
| evidence_type | varchar(16) | `certificate_scan / verification_letter / exam_result / attendance` |
| document_ref | varchar(512) | 附件引用 |
| captured_at | timestamp | |

#### `qualification_verification`

| 字段 | 类型 | 说明 |
|---|---|---|
| holding_id | uuid | FK holding |
| method | varchar(16) | `self / hr / issuer / third_party` |
| result | varchar(16) | `pass / fail / inconclusive` |
| verifier_org | varchar(200) | 第三方或发证机构 |
| verified_at | timestamp | |
| evidence_ref | varchar(512) | 核验回执 |
| notes | text | |

#### `recertification_task`

| 字段 | 类型 | 说明 |
|---|---|---|
| holding_id | uuid | FK holding |
| due_date | date | 到期前 N 天生成 |
| task_type | varchar(16) | `remind / renew / retrain / block` |
| status | varchar(16) | `open / in_progress / done / waived / escalated` |
| assignee_id | uuid | |
| completed_at | timestamp | |

### 3.3 外派

#### `global_assignment`（派遣主记录）

| 字段 | 类型 | 约束 |
|---|---|---|
| person_id | uuid | FK person |
| home_employment_id | uuid | FK employment，NOT NULL |
| host_employment_id | uuid | FK employment，NULL（本地化才有） |
| assignment_type | varchar(16) | `short_term / long_term / localization / commuter` |
| host_legal_entity_id | uuid | NOT NULL |
| host_country | char(3) | NOT NULL |
| host_org_id / host_position_id | uuid | 可空 |
| start_date / expected_end_date / actual_end_date | date | start NOT NULL |
| status | varchar(16) | 见 §5.3 |
| headcount_treatment | varchar(16) | `home_only / host_only / split / excluded`，默认 `home_only` |
| keep_home_payroll | boolean | 是否保留 home 发薪 |
| currency_code | char(3) | 派遣包结算币种 |
| policy_ref | varchar(128) | 政策包标识（外部系统引用） |
| tax_equalization_flag | boolean | 是否启用税负平衡（只存开关与结果引用） |
| shadow_payroll_flag | boolean | 是否启用影子工资 |

约束：`host_employment_id IS NOT NULL` 仅当 `assignment_type='localization'`；同一 `person_id` 同一时间段只允许一条 `status in ('active','pending_start')` 的 `global_assignment`（部分唯一索引）。

#### `assignment_package`（派遣包）

| 字段 | 类型 | 说明 |
|---|---|---|
| global_assignment_id | uuid | FK |
| component_code | varchar(32) | `housing / transport / education / cola / hardship / relocation / home_leave` |
| amount | numeric(18,4) | |
| currency_code | char(3) | |
| frequency | varchar(16) | `monthly / one_time / annual` |
| taxable_flag | boolean | 是否应税（供薪酬引擎） |
| effective_start / effective_end | date | |

唯一：`(global_assignment_id, component_code, effective_start)`。

#### `mobility_document`

| 字段 | 类型 | 说明 |
|---|---|---|
| global_assignment_id | uuid | FK |
| doc_type | varchar(16) | `secondment_letter / assignment_letter / tax_clearance / permit_receipt`（签证/许可的证件事实不在本表，见 SS3） |
| country_code | char(3) | |
| doc_no | varchar(128) | |
| issue_date / expiry_date | date | |
| status | varchar(16) | `pending / valid / expiring / expired / rejected` |

#### `cost_allocation`

| 字段 | 类型 | 说明 |
|---|---|---|
| global_assignment_id | uuid | FK |
| cost_bearer | varchar(16) | `home / host / shared` |
| host_share_pct | numeric(5,2) | 0–100；home = 100 − host，不存第二列（SS6） |
| home_cost_center_id / host_cost_center_id | uuid | |
| settlement_currency | char(3) | |
| settlement_cycle | varchar(16) | |

#### `repatriation_plan`

| 字段 | 类型 | 说明 |
|---|---|---|
| global_assignment_id | uuid | FK |
| planned_return_date | date | |
| target_position_id | uuid | |
| placement_mode | varchar(16) | `same_position / new_position / localize / exit` |
| non_compete_end_date / confidentiality_end_date | date | |

### 3.4 外部劳动力

#### `supplier`

| 字段 | 类型 | 说明 |
|---|---|---|
| code / name | varchar | 唯一 |
| supplier_type | varchar(16) | `staffing_agency / consulting / sow_vendor / individual` |
| tax_id | varchar(64) | |
| country_code | char(3) | |
| status | varchar(16) | `active / suspended / blacklisted` |
| qualification_summary | varchar(16) | **只读投影**，源自 `supplier_qualification`（采购域，含 decision/validity/evidence）；禁止直接写入（SS18） |
| performance_score | numeric(5,2) | |

#### `external_worker`

| 字段 | 类型 | 约束 |
|---|---|---|
| supplier_id | uuid | FK supplier，NOT NULL |
| person_id | uuid | **NOT NULL**，= `party(person)` 身份锚；建 worker 前必须先查重/建人（C6/SS21/SS22） |
| user_id | uuid | NULL，外部人员账号；入场默认创建，只授"外部人员"权限集（SS23） |
| external_worker_no | varchar(64) | 全局唯一（对应 VNDLY Unique Worker ID） |
| full_name / gender / birth_date | — | 最小身份集 |
| id_type / id_number_encrypted | — | 证件 |
| worker_category | varchar(16) | `contractor / consultant / intern / volunteer / student / seasonal` |
| engagement_id | uuid | 当前主用工 |
| work_location_id | uuid | |
| start_date / end_date | date | |
| status | varchar(16) | `onboarding / active / offboarding / inactive / blocked` |
| classification_status | varchar(16) | `employee_like / contractor / pending_review / reclassified` |
| classification_basis | varchar(32) | `abc / economic_realities / irs_20_factor / local_law` |
| classification_review_date | date | |
| classification_evidence_ref | varchar(512) | |
| do_not_rehire | boolean | **只读投影**，源自 `do_not_rehire` 表；禁止直接写入（SS8） |

> 红线：`external_worker` 表**不允许**存在 `employment_id` 列。
> 身份锚（SS21）：`person_id` NOT NULL；建 worker 前必须调用 `person_match_check`，命中则复用已有 party，禁止为同一人新建第二个 party。
> 账号规则（SS23）：`OnboardExternalWorker` 默认创建 `user` 并绑定 `person_id`；角色只来自 `external_worker` 权限集，不得授予员工自助、经理或薪酬角色；`OffboardExternalWorker` 停用 `user`、保留 `person_id` 与历史记录。

#### `engagement`（用工需求 / SOW）

| 字段 | 类型 | 说明 |
|---|---|---|
| supplier_id | uuid | FK |
| engagement_type | varchar(16) | `staff_aug / sow / milestone` |
| title / description | — | |
| start_date / end_date | date | |
| location_id | uuid | |
| budget_amount / currency | numeric / char(3) | |
| billing_model | varchar(16) | `time_material / fixed_fee / milestone` |
| status | varchar(16) | `draft / approved / active / completed / terminated` |
| headcount_limit | int | 外部用工不占内部编制，仅限自身 |

#### `work_order`（对外部人员的派工）

| 字段 | 类型 | 说明 |
|---|---|---|
| engagement_id / external_worker_id | uuid | |
| start_date / end_date | date | |
| rate_card_id | uuid | |
| max_hours_per_week | numeric(5,2) | 触发超工时预警 |
| status | varchar(16) | `open / active / closed / cancelled` |

#### `rate_card` / `rate_card_line`

`rate_card`：`supplier_id`、`currency`、`valid_from / valid_to`、`status`。
`rate_card_line`：`rate_card_id`、`job_role`、`skill_level`、`rate_amount`、`rate_unit ∈ {hour, day, milestone}`、`ot_multiplier`。

#### `timesheet` / `timesheet_line`

`timesheet`：`work_order_id`、`period_start / period_end`、`status ∈ {draft, submitted, approved, rejected, invoiced}`、`total_hours`（**派生投影**，由行聚合，不参与校验，见 SS11）。
`timesheet_line`：`timesheet_id`、`work_date`、`hours`、`ot_hours`、`task_desc`、`approver_id`。

#### `invoice`（外部用工结算）

> 命名冲突提示：若已存在对供应商的应付发票对象，本对象应命名为 `external_worker_invoice`，并只做**结算单**角色，最终应付走既有应付发票。

| 字段 | 类型 | 说明 |
|---|---|---|
| supplier_id / engagement_id | uuid | |
| invoice_no | varchar(64) | 供应商发票号（唯一键含 supplier） |
| period_start / period_end | date | |
| amount / tax_amount / currency | numeric / char(3) | |
| match_status | varchar(16) | `unmatched / matched / variance / approved` |
| payment_status | varchar(16) | `pending / scheduled / paid / disputed` |
| source_timesheet_ids | json | 关联工时单 |

#### `security_access` / `asset` / `do_not_rehire` / `classification_review`

| 表 | 关键字段 |
|---|---|
| `security_access` | external_worker_id、access_type、granted_at、revoked_at、status |
| `asset` | external_worker_id、asset_type、asset_no、issued_at、returned_at |
| `do_not_rehire` | person_id 或 external_worker_id、reason_code、scope、created_by、review_date |
| `classification_review` | external_worker_id、trigger_type（新签/续签/工作条件变化/随机抽查）、result、reviewer、evidence_ref |
| `qualification_holding`（复用） | 以 `holder_party_id` 承载，**不建** `external_qualification`（SS9） |

### 3.5 流程与旅程（对既有流程域的扩展）

| 对象 | 字段 | 说明 |
|---|---|---|
| `process_instance`（扩展） | 新增 `state`：`approved_waiting / processing / failed / reactivated` | 补齐等待、执行中、失败、恢复四态 |
| `journey` | journey_type（onboarding / offboarding / transfer / mobility）、owner_id、status、due_date | 跨部门任务容器 |
| `journey_task` | journey_id、task_code、assignee_role、due_date、status、blocking_flag | 账号、资产、培训、知识转移、结算 |

### 3.6 人员查重与合并（跨域规则）

| 规则 | 内容 |
|---|---|
| 合并单位 | `party(person)`；`employee` / `external_worker` 是类型记录，只改挂、不参与记录合并（对齐 Workday 不支持 employee-to-employee merge） |
| 强匹配 | `(tenant_id, id_type, id_number_hash)` 完全一致 → 视为同一人，禁止新建 party |
| 弱匹配 | 邮箱 + 出生日期；仅提示候选，不自动合并 |
| 建人前置 | 建 `employee` / `external_worker` 前必须调用 `person_match_check`；命中则复用 party，只新建类型记录 |
| 合并迁移 | `person_profile`、`person_contact`、`person_identification`、`dependent`、`qualification_holding`、`do_not_rehire`、`external_worker`、`employee` 全部改挂目标 party；历史雇佣/外部用工记录保留，不删除 |
| 源记录处置 | 源 party 置 `status=merged` 并记录 `merged_into_party_id`（新增列，待 schema 评审）；禁止物理删除，保留可追溯映射 |
| 禁止 | 禁止 `employee` 之间合并；禁止无审批的自动合并；合并必须双人授权并写审计 |

---

## 4. 枚举码表（新增）

| 码表 | 取值 |
|---|---|
| `contact_type` | mobile, email, current_address, registered_address, mailing_address, emergency_contact |
| `relationship` | spouse, child, parent, sibling, other |
| `id_type` | national_id, passport, driver_license, work_permit, residence_permit, visa |
| `document_type` | labor_contract, education_cert, background_check, medical, termination_letter, other |
| `qualification_category` | education, professional_license, certification, safety, language, skill_cert |
| `qualification_status` | unverified, valid, expiring, expired, revoked, suspended |
| `verification_status` | not_verified, pending, verified, failed |
| `assignment_type`（外派） | short_term, long_term, localization, commuter |
| `headcount_treatment` | home_only, host_only, split, excluded |
| `mobility_doc_status` | pending, valid, expiring, expired, rejected |
| `external_worker_category` | contractor, consultant, intern, volunteer, student, seasonal |
| `billing_model` | time_material, fixed_fee, milestone |
| `classification_status` | employee_like, contractor, pending_review, reclassified |
| `process_state`（扩展） | draft, in_progress, pending_approval, approved, approved_waiting, processing, failed, completed, rejected, withdrawn, reactivated, corrected, reversed |

码表治理：所有枚举统一走 `code_table` / `code_value`，业务表存 `code` 字符串，禁止数据库原生 enum（可移植性 + 客户可扩展）。

---

## 5. 状态机

### 5.1 `person_identification` / `person_document`

```text
active ──(到期任务)──→ expired ──(换新件)──→ active
   │                      │
   └──(吊销/挂失)──→ revoked / lost ──(补办)──→ active
```

规则：
- 到期前 90/60/30 天生成提醒任务（`recertification_task` 同构，或复用统一提醒服务）。
- `expired` 的签证/工作许可 → 触发外派域校验失败事件。
- 物理删除禁止；错误数据走 `revoked` + 新建。

### 5.2 `qualification_holding`

```text
unverified ──验证通过──→ valid ──到期前──→ expiring ──到期──→ expired
    │                      │                                   │
    └──验证失败──→ (status=revoked, verification=failed)         └──续证──→ valid
```

| 迁移 | 触发 | 守卫 |
|---|---|---|
| → valid | 验证通过 | 必须有 evidence；法定资质必须有 `verification_source != self` |
| → expiring | 到期前 90 天 | 定时任务 |
| → expired | `expiry_date < today` | 定时任务；发 `QualificationExpired` |
| → revoked | 吊销/发现造假 | 必须填 `revocation_reason` + 审批 |

硬约束：`is_legally_required=true` 的资质为 `expired` / `revoked` 时，排班、派工、上岗、外派四个接口返回拒绝（例外需 `exception_approval_id`）。

### 5.3 `global_assignment`

```text
draft → pending_approval → approved → pending_start → active → pending_return → completed
             │                  │            │             │
             └→ rejected        └→ cancelled └→ failed      └→ extended → active
```

| 状态 | 含义 | 进入条件 |
|---|---|---|
| pending_start | 已批准，等生效日 | `start_date > today` |
| active | 生效 | 到达 `start_date` 且签证/许可有效 |
| pending_return | 已提交回国 | 有 `repatriation_plan` 且 `planned_return_date` 临近 |
| completed | 结束 | `actual_end_date` 填写 |
| extended | 延期 | 修改 `expected_end_date`，回 `active` |

守卫：`active` 前必须存在有效 `mobility_document`（跨境时）；`headcount_treatment='host_only'` 时 host 侧职位必须标记为占用。

### 5.4 `external_worker`

```text
onboarding → active → offboarding → inactive
     │          │            │
     └→ blocked └→ blocked   └→ blocked（再录用检查命中 do_not_rehire）
```

| 守卫 | 说明 |
|---|---|
| onboarding → active | 供应商 `status='active'`；资质满足 `external_engagement` 要求；分类评估未过期 |
| active → offboarding | 触发资产回收、权限回收、结算封账 |
| 任意 → blocked | 命中 `do_not_rehire`、供应商黑名单、资质过期（法定） |

红线：任何状态都不得创建 `employment` 记录。

### 5.5 `engagement` / `timesheet` / `invoice`

```text
engagement: draft → approved → active → completed
                     │           └→ terminated

timesheet: draft → submitted → approved → invoiced
                      │           └→ rejected → draft

invoice: unmatched → matched → approved → paid
             │           └→ variance → disputed
```

规则：
- `timesheet.approved` 才允许生成 `invoice` 行；`invoiced` 后禁止改工时。
- `invoice.match_status='variance'` 必须挂差异原因码，不允许自由文本。
- 一张 `invoice` 可关联多张 `timesheet`，通过 `source_timesheet_ids` 反查。

### 5.6 流程实例（扩展）

```text
draft → in_progress → pending_approval → approved → approved_waiting → processing → completed
                            │                │              │              │
                            └→ rejected      └→ withdrawn   └→ failed      └→ corrected / reversed
                                                                  │
                                                                  └→ reactivated → processing
```

`approved_waiting` = 已批准但未到生效日；`processing` = 生效日到达，下游子流程执行中；`failed` 必须记录失败步骤与可重试标记。

---

## 6. 关键流程

### 6.1 资质采集 → 验证 → 到期阻断

```text
① 采集：员工自报 / 招聘带入 / 培训结业 / 接口同步
   → 写 qualification_holding(status=unverified, verification=not_verified, source=...)
② 验证：HR 核验或第三方 PSV
   → 写 qualification_verification；通过则 status=valid
   → 法定资质要求 verification_source ∈ {issuer, third_party, hr}
③ 到期：定时任务每天扫描
   → expiry-90d 置 expiring，发提醒
   → expiry<today 置 expired，发 QualificationExpired
④ 匹配：岗位/职位/任职/外部工单要求 vs 持有
   → 输出 satisfied / gap / expiring
⑤ 阻断：排班、派工、上岗、外派接口调用校验
   → 法定资质缺失/过期 → 拒绝；非强制 → 警告
```

伪代码（校验接口）：

```text
can_assign(person_id, scope_type, scope_id, as_of_date) -> {allowed, reasons[]}
  reqs = qualification_requirement where scope matches and effective at as_of_date
  for req in reqs where req.is_mandatory:
      h = latest holding('person', person_id, req.qualification_code) effective at as_of_date
      if h is null or h.status in (expired, revoked, suspended): return false
      if req.require_valid and h.expiry_date < as_of_date: return false
      if req.min_level and level_rank(h.level) < level_rank(req.min_level): return false
      if def.is_legally_required and h.verification_status != verified: return false
  return true
```

### 6.2 外派启动 → 执行 → 回国

```text
① 申请：选择 home employment、host 法人/国家、类型、起止、headcount_treatment
② 校验：签证/许可齐备（查 `person_identification`，见 SS3）；host 职位可用；编制口径已确认；派遣包已配置
③ 审批：跨法人会签（home HR + host HR + 财务）
④ 生效：start_date 到达
   - assignment_type in (short_term, long_term) → home employment 下新增/标记 host assignment
   - assignment_type = localization → 结束 home employment，新建 host employment，写 host_employment_id
   - headcount_treatment=host_only → 通知编制服务把 host 职位标记占用、home 不占
   - 派遣包按 frequency 生成应付/津贴计划（交薪酬引擎）
⑤ 期间：签证到期提醒；延期走 extended；成本按 cost_allocation 分摊
⑥ 回国：repatriation_plan 执行；关闭 global_assignment；恢复编制口径
```

> 注意：跨法人"双雇佣"时，`global_assignment` 是唯一外派主记录；两段 `employment` 通过 `home_employment_id` / `host_employment_id` 关联，不允许再建"外派关系表"。

### 6.3 外部用工：需求 → 派工 → 工时 → 结算 → 离场

```text
① 需求：engagement(draft) → 审批 → approved
② 派工：指定 external_worker + rate_card → work_order(active)
③ 入场：onboarding 检查（供应商有效、资质、分类评估、门禁/资产）
④ 工时：timesheet 提交 → 经理审批 → approved
⑤ 结算：按 rate_card 计算 → invoice(unmatched) → 与工时/费率匹配 → approved → 应付
⑥ 离场：offboarding → 回收权限/资产 → 资质归档 → 结算封账 → inactive
⑦ 复核：工作条件变化或到期 → classification_review → 必要时 reclassified
```

### 6.4 转正（内部 ↔ 外部桥）

```text
external_worker(active) 
  → HR 发起"外部转内部"
  → person_match_check 查重；复用 person_id（仅在无记录时新建 party(person)）
  → 新建 employee（标准入职；employment/assignment 为规划层）
  → 默认开通 user（员工角色）；停用原外部人员账号或改授员工角色
  → external_worker.status = inactive（reason=converted_to_employee）
  → 保留 external_worker.person_id 关联，工龄按 T5 口径合并
```

守卫：转换前必须完成背景调查与资质核验；`do_not_rehire` 命中则拒绝；禁止为同一人新建第二个 party（SS22）。

---

## 7. 事件与契约

### 7.1 事件表（outbox）

| 字段 | 类型 | 说明 |
|---|---|---|
| event_id | uuid | 幂等键 |
| aggregate_type / aggregate_id | varchar / uuid | |
| aggregate_version | int | 乐观并发 |
| event_type | varchar(64) | 见下表 |
| payload | json | 只带 id 与必要的状态/日期 |
| occurred_at / published_at | timestamp | |
| status | varchar(16) | `pending / published / failed` |

### 7.2 事件清单

| 事件 | 触发 | 主要消费者 |
|---|---|---|
| `PersonContactChanged` | 联系方式新增/失效 | 通讯录、通知服务 |
| `PersonIdentificationExpiring` / `Expired` | 证件到期扫描 | 外派域、合规看板 |
| `QualificationAcquired` / `Verified` / `Expiring` / `Expired` / `Revoked` | 资质状态变更 | 排班、派工、外派、外部用工准入 |
| `GlobalAssignmentApproved` / `Started` / `Extended` / `Completed` | 外派状态变更 | 薪酬、税务、编制、权限 |
| `MobilityDocumentExpiring` / `Expired` | 签证扫描 | 外派域、合规 |
| `ExternalWorkerOnboarded` / `Offboarded` / `Blocked` | 外部人员状态 | 门禁、IT、采购 |
| `PersonMerged` | 人员合并完成 | 全域、账号、报表 |
| `WorkerAccountProvisioned` / `Suspended` | 账号开通/停用 | IT、门禁、审计 |
| `TimesheetApproved` | 工时审批通过 | 结算 |
| `ExternalInvoiceApproved` | 结算单审批通过 | 应付 |
| `ClassificationReviewDue` / `Reclassified` | 分类复核 | 法务、采购 |
| `HeadcountRequested` / `HeadcountGranted` / `HeadcountReleased` | 编制变动 | 编制服务、报表 |

### 7.3 契约约束

1. **事件只带 id 与状态/日期**，消费者自行回查，避免事件体膨胀与不一致。
2. **幂等**：消费者按 `event_id` 去重；生产端按 `aggregate_id + aggregate_version` 防重。
3. **顺序**：同一聚合保证版本单调；跨聚合不保证，消费者不得依赖全局顺序。
4. **重放**：支持按 `occurred_at` 区间重放；重放不得产生副作用（下游用幂等键）。

---

## 8. 权限、PII 与字段级安全

### 8.1 权限模型

| 资源 | 权限码 | 默认角色 |
|---|---|---|
| 人员档案基础 | `person.profile.read` / `.write` | HR 专员、直线经理（本组织） |
| 证件 | `person.identification.read` / `.write` | HR 合规、外派专员 |
| 银行账户 | `person.bank.read` / `.write` | 薪酬专员（解密另需 `person.bank.decrypt`） |
| 资质持有 | `qualification.holding.read` / `.verify` | HR、合规、用人经理（只读） |
| 外派 | `mobility.assignment.read` / `.write` / `.approve` | 外派专员、home/host HR、财务 |
| 外部人员 | `external.worker.read` / `.write` | 采购、用人经理、门禁管理员（只读） |
| 外部人员账号 | `external.worker.account.manage` | 采购、IT 管理员 |
| 人员合并 | `person.merge.request` / `.approve` | HR 数据治理（双人授权） |
| 结算 | `external.invoice.read` / `.approve` | 财务、采购 |

### 8.2 PII 分级

| 级别 | 字段 | 处理 |
|---|---|---|
| L1 公开 | 姓名、工号、组织、职位 | 常规 |
| L2 内部 | 手机、邮箱、地址 | 按组织范围授权 |
| L3 敏感 | 证件号、银行账号、薪资包、家庭成员 | 字段加密 + 独立权限 + 访问审计 |
| L4 高敏 | 健康/体检、生物特征、背景调查结论、分类评估证据 | 加密 + 双人授权 + 不可导出 |

### 8.3 访问审计

所有 L3/L4 读取写 `access_audit_log`（谁、何时、看了哪个对象的哪个字段、用途码）。导出必须走审批，导出文件带水印与有效期。

---

## 9. 审计、保留与数据质量

### 9.1 保留矩阵（默认值，可按国家覆盖）

| 对象 | 保留期 | 依据 |
|---|---|---|
| `party` / `person_profile` / `employee` | 离职后 30 年（可按法域缩短） | 劳动法、社保追溯 |
| `person_identification` | 有效期结束后 5 年 | 移民/税务 |
| `qualification_holding` / evidence | 失效后 6 年 | 行业合规 |
| `global_assignment` / 派遣包 | 结束后 10 年 | 跨境税务 |
| `external_worker` / timesheet / invoice | 结算完成后 7 年 | 税务、审计 |
| `access_audit_log` | 3 年（可配置） | 安全审计 |

### 9.2 数据质量规则

| # | 规则 | 级别 |
|---|---|---|
| DQ1 | 有效期类字段 `expiry_date >= issue_date` | 阻断 |
| DQ2 | 法定资质必须有 evidence 且 `verification_source != self` | 阻断 |
| DQ3 | 同一租户同类型证件号码 hash 全历史不重复（SS19） | 阻断 |
| DQ4 | `global_assignment` 日期区间不重叠 | 阻断 |
| DQ5 | `cost_allocation.host_share_pct ∈ [0,100]`（home 自动补足，SS6） | 阻断 |
| DQ6 | `external_worker` 无 `employment_id` | 结构约束 |
| DQ7 | 外部人员资质到期 → 工单状态不得为 `active` | 定时巡检 |
| DQ8 | 银行账户同币种仅一条 primary | 唯一索引 |
| DQ9 | 资质等级必须存在于 `qualification_def.level_model` | 校验 |
| DQ10 | 离职人员不得有 `status='active'` 的外派记录 | 阻断 |

---

## 10. 与既有模型的边界

| 既有对象 | 本 spec 的处理 | 说明 |
|---|---|---|
| `party` / `person_profile` | 不新建；`party` 扩展 `service_start_date`、`merged_into_party_id`（可空）；`person_profile` 不改结构 | 人员合并与跨法人司龄的唯一锚（SS15/SS22） |
| `employee` | 不改结构；外部人员禁止写入 | 外部劳动力不建 employee（C6） |
| `assignment` | 扩展 `assignment_type`、`host_org_id`、`host_manager_id`（规划层） | 短期派驻用 |
| `position` / `position_budget` | 不改；由编制服务读取 | 外派通过 `headcount_treatment` 参与 |
| `user` / `org_member` | 不改；外部人员入场默认建账号，角色按 worker type 授 | 账号不等于雇佣（SS23） |
| `resource` | 不改；`person_ref` 继续指向 `person_profile` | 资源与账号解耦，不因外部人员改口径 |
| `supplier_qualification` | 不改；作为供应商资质唯一真源 | 与人员资质分域（SS18） |
| 流程实例 | 扩展四态 + `journey` / `journey_task` | 对应修正 2、3 |
| 薪酬 | 不改；新增事件出口 | 对应修正 4 |
| 编制校验 | 新增独立服务 + 六校验点 | 对应修正 5 |
| 内部机会 | 新增 `internal_opportunity` / `gig_assignment` | 对应修正 6，本期 P2 |

**明确不新建**：委外/劳务的"第二套员工表"（外部人员用 `external_worker`）、外派"关系表"（用 `global_assignment`）、资质"技能目录"（复用 `skills`，以 `qualification_def.skill_id` 关联）、人员"第二套身份表"（合并单位为 `party`）。

---

## 11. 验收清单

### 11.1 P0 验收

- [x] `person_contact` / `person_bank_account` / `dependent` / `person_document` / `person_identification` 建表并通过 DQ 规则。
  - 2026-12-07 落地：`meta/quality/rules/` 新增五份规则（required / unique / regex / referential_exists），人员外键统一校验 `party.id`；`test_data_quality.py` 已纳入五个真实 schema 做加载校验。
- [x] 证件到期扫描任务可生成 `PersonIdentificationExpiring/Expired`，外派校验能读到。
  - 2026-12-08 落地：`meta/jobs/person_credential_jobs.py::run_expire` 扫描 `person_identifications`（active + expiry_date）发 `person.identification_expiring` / `person.identification_expired`；外派合规 `employee_compliance_service` 的 `_MOBILITY_ID_TYPES`（visa / work_permit / residence_permit）读取同表到期日做阻断。
- [x] 资质五张核心表 + `recertification_task`；`can_assign` 对法定资质过期返回 false。
  - 2026-12-07 落地：`qualification_recertification_service.generate_recertification_tasks` 按 90/30 天窗口生成 remind / renew / block 任务并推进持有状态（幂等）；`can_assign` 已按法定资质过期阻断。
- [x] `global_assignment` + 四张附表；short_term / long_term / localization 三种形态各跑通一条。
  - 2026-12-08 落地：`assignment_package` / `mobility_document` / `cost_allocation` / `repatriation_plan` 四附表彰本在 `meta/schemas/`；三形态端到端用例 `meta/tests/service/test_mobility_forms_e2e.py`（发布派遣包 → 临近回国 → 完结 + 编制恢复 + 事件）。
- [x] `headcount_treatment` 四种取值均能被编制服务正确解释（不重复计数）。
  - 2026-12-08 落地：`meta/services/headcount_check_service.py` 以 `TREATMENTS = (home_only, host_only, split, excluded)` + `HOME_EXCLUDING_TREATMENTS` / `HOST_ADDING_TREATMENTS` 解释占用，避免重复计数。
- [x] `external_worker` 无 `employment` 结构约束；engagement → work_order → timesheet → invoice 全链路可跑。
  - 2026-12-08 落地：`external_worker` 为独立聚合根（无 `employment` FK）；结算链路 `meta/services/external_worker_settlement_service.py`，用例 `meta/tests/service/test_external_worker_settlement.py`。
- [x] `external_worker.person_id NOT NULL` 生效；无 `party(person)` 不得建 worker。
  - 2026-12-08 落地：`meta/schemas/external_worker.yaml` 中 `person_id` 为必填 db 列；`party_type='person'` 类型守卫在服务层校验（同 `person_profile`）。
- [x] 外部人员入场默认建 `user`，只授外部人员权限集；离场停用账号、保留 party。
  - 2026-12-08 落地：`meta/services/external_worker_account_service.py::provision_worker_account` 按 worker type 授角色；`offboard_worker_account` 停用账号并校验安全访问/资产回收，party 保留。
- [x] 建 `employee` / `external_worker` 前调用 `person_match_check`；重复证件不得新建 party。
  - 2026-12-07 落地：`ActionExecutor._do_create` → `check_create_person_duplicate`，强匹配（同证件已挂其它 party）阻断创建并提示复用已有人员。
- [x] `MergePerson` 可迁移联系、证件、资质与类型记录；`employee` 之间不可合并。
  - 2026-12-08 落地：`meta/core/master_data_merge.py` 迁移 party 子表（联系/证件/资质等），`PERSON_DIRECT_MERGE_FORBIDDEN_TABLES = {employees, external_workers}` 拒绝类型记录直合；单测 `test_master_data_merge.py` / `test_person_merge_event.py`。
- [x] 事件 outbox 支持幂等消费与按区间重放。
  - 2026-12-07 落地：幂等消费沿用 `dedupe_key` 唯一索引；按区间重放由 `event_outbox.replay_dead_range` / `replay_dead_range_any` 提供（口径 `COALESCE(dead_at, created_at)` 左闭右开），并暴露 `POST /api/v2/jobs/outbox/replay`（`job_admin` 权限，至少一个时间边界，limit 1–1000，逐行审计）。
- [ ] L3/L4 字段加密与访问审计生效。
  - 2026-12-07 细化：拆为独立子规格 [L3/L4 字段加密与 PII 访问审计](./spec-hcm-pii-encryption-access-audit-2026-12-07.md)（密钥体系、`enc:v1` 信封、HMAC 归一化、`PiiFieldGuard`、`access_audit_logs`、L4 双人授权、导出闸门、AC1–AC12）。验收仍以本项为准，实施后勾选。

### 11.2 P1 验收

- [x] `skill` / `person_skill` / `skill_requirement` 与资质分表且可关联。
  - 2026-12-08 状态：三张 schema 已建（`meta/schemas/skill.yaml` / `person_skill.yaml` / `skill_requirement.yaml`），`qualification_def.skill_id → skills` 可关联。
  - 2026-12-09 落地：新增独立技能域服务 `meta/services/skill_service.py`（技能生命周期 / 层级≤3 与防环、人员技能持有与唯一键错误码、技能要求作用域存在性校验、`evaluate_skill_match` 按 mandatory/等级/过期分类），单测 `meta/tests/service/test_skill_service.py`（9 passed）。
- [x] `classification_review` 能在工作条件变化时自动生成任务。
  - 2026-12-07 落地：`ActionExecutor._do_update` 检测 `external_worker` / `engagement` 条件字段变化后调用 `handle_work_condition_change`（best-effort，失败不阻断保存）。
- [x] `repatriation_plan` 与回国流程联动，编制口径恢复。
  - 2026-12-08 落地：`meta/services/employee_mobility_service.py` 的 `mark_pending_return` / `complete_global_assignment` 以回国计划为完结前置，`headcount_restore` 随 `global_assignment.completed` 事件输出；单测 `test_employee_mobility_service.py`。
- [x] `security_access` / `asset` 在离场时强制回收校验。
  - 2026-12-08 落地：`offboard_worker_account` 校验未回收的 `security_accesses` / 资产后才能停用（终态幂等），单测 `test_external_worker_account.py`。

### 11.3 回归验证

| 场景 | 期望 |
|---|---|
| 法定资质过期仍在岗排班 | 排班接口拒绝，工单无法下达 |
| 外派签证过期 | 外派状态不得为 active；发阻断事件 |
| 外部人员被误建 employment | 数据库约束拒绝 |
| 同一证件重复建外部人员 | `person_match_check` 命中，复用 party，不新建 |
| 外部人员被授予员工自助角色 | 授权校验拒绝 |
| 尝试合并两条 employee | 命令拒绝（只允许 party 级合并） |
| 跨法人本地化调动 | 两条 employment + 一条 global_assignment，司龄连续 |
| 同一人重复证件 | 唯一 hash 索引拒绝 |
| 派遣包分摊比例不等于 100 | 保存失败 |

---

## 12. 待定项（承接研究报告 T1–T10）

| # | 问题 | 本 spec 的暂定口径 | 需谁定 |
|---|---|---|---|
| T1 | 试用期不通过是否自动生成离职 | 生成离职草稿，不自动执行 | HR 政策 |
| T2 | 转正是否改任职状态 | 不改，用 `probation.status` | 架构 |
| T3 | Job Management 是否设硬上限 | 不设硬上限，用报表预警 | HR 治理 |
| T4 | 合同工是否占编制 | 双口径：内部编制 / 总劳动力 | 财务 + HR |
| T5 | 跨法人司龄是否连续 | `person.service_start_date` + `employment_group_id` | HR 政策 |
| T6 | 事件是否保证顺序 | outbox + 版本号 + 幂等 + replay | 架构 |
| T7 | 数据保留期 | 按对象保留矩阵 | 法务 |
| T8 | 是否自研薪酬引擎 | 不自研，接专业引擎 | 管理层 |
| T9 | 中国本地化优先级 | 电子签、合同到期、社保公积金、劳务人员、资质备案 | 产品 |
| T10 | 买还是建 | 买核心 HR，自建治理/编排/分析 | 管理层 |
| T11 | `do_not_rehire` 生效范围（租户/集团/法人） | 暂定租户级，跨法人共享 | HR + 法务 |

另有 3 个本 spec 新引入、需在评审中确认的问题：

| # | 问题 | 影响 |
|---|---|---|
| S1 | 外部用工结算单是否复用既有应付发票对象 | 影响 `invoice` 命名与对账链路 |
| S2 | 资质验证是否要求接入第三方 PSV 服务商 | 影响 `verification_source` 的实现与成本 |
| S3 | 外派编制 `split` 模式是否需要按 FTE 拆分 | 影响编制服务精度与报表口径 |
| S4 | 外部人员账号开通范围（全员 / 仅需自助者） | 影响 `OnboardExternalWorker` 默认行为与许可成本 |
| S5 | 人员合并的审批层级与不可逆策略 | 影响 `MergePerson` 权限与审计 |

---

## 13. 分阶段落地建议

| 阶段 | 内容 | 依赖 |
|---|---|---|
| P0-1 | 人员档案扩展五表 + 证件到期任务 | 无 |
| P0-2 | 资质五表 + `can_assign` 校验接口 | P0-1 |
| P0-3 | 外派主记录 + 四附表 + 编制口径 | P0-2（签证校验） |
| P0-4 | 外部人员身份锚：`person_id NOT NULL` + `person_match_check` + `MergePerson` | P0-1 |
| P0-5 | 外部劳动力域 + 账号开通 + 结算闭环 | P0-4、供应商主数据、应付 |
| P1-1 | 技能域 + 分类复核 + 回国计划 | P0 |
| P1-2 | Journey / 流程四态 / 编制六校验点 | 流程引擎 |
| P2 | 内部机会 / Gig / 技能图谱 | P1 |

---

## 14. 单一事实审视（SS1–SS23）

对 v1.0 逐字段做「是否出现第二真源 / 同义字段 / 竞争状态列」审计。判定原则：同一事实只允许一张表可写，其余只能是读视图或派生投影；投影不得作为校验依据。

| # | 冲突点 | 裁定（唯一真源） |
|---|---|---|
| SS1 | 联系方式可能同时存于 `person_profiles.mobile/email` 与 `person_contact` | 唯一真源 = `person_contact`；`person_profiles` 两列为废弃列，迁移期只读，禁止新写入 |
| SS2 | 证件既可进 `person_document` 又可进 `person_identification` | 证件类（身份证/护照/签证/许可/驾照）只进 `person_identification`；`person_document` 只放证明性文书 |
| SS3 | 签证同时出现在 `person_identification` 与 `mobility_document` | 证件事实唯一真源 = `person_identification`；`mobility_document` 只存派遣函、任命函、完税凭证、许可回执；外派校验按「人 + 类型 + 国家」取最新有效件 |
| SS4 | 外派期间的经理/组织有两个写入口 | 唯一真源 = `employee`（`manager_employee_id`、`org_id`；规划层为 `assignment`）；外派域只读，不得自行维护经理信息 |
| SS5 | 「同人同时只一条」被 `employee` 与 `global_assignment` 各约束一次 | 雇佣唯一性只由 `employee`（在职唯一）约束；`global_assignment` 的重叠约束只作用于外派记录本身，不得替代雇佣约束 |
| SS6 | 成本分摊同时存 Home% / Host% 两列 | 只存 `host_share_pct`，home 由 100 补足；双列必然出现互相矛盾 |
| SS7 | 编制口径与成本分摊被混用 | `headcount_treatment` 只影响编制服务；`cost_allocation` 只影响财务结算；二者不互相推导 |
| SS8 | `external_worker.do_not_rehire` 与 `do_not_rehire` 表双写 | 唯一真源 = `do_not_rehire` 表（主体支持 person / external_worker）；worker 上字段仅只读投影 |
| SS9 | 内部资质 `qualification_holding` 与外部 `external_qualification` 两套同构表 | 唯一真源 = `qualification_holding.holder_party_id`（只挂 party）；内部员工与外部人员同表；供应商资质走 `supplier_qualification`；不建 `external_qualification` |
| SS10 | `is_legally_required`（定义）与 `is_mandatory`（要求）被当成一个概念 | 法定性属 `qualification_def`，强制性属 `qualification_requirement`；阻断判定见 §14.2 矩阵 |
| SS11 | `timesheet.total_hours`、发票金额既是存储值又可由明细计算 | 都是派生投影：工时由 `timesheet_line` 聚合，发票金额是供应商账单事实；校验一律用明细聚合，不得用投影反推 |
| SS12 | `qualification_holding.status` / `next_review_date` 被业务直写 | 二者为派生字段，唯一写入方 = 资质状态机与定时任务；业务只能改原始事实（有效期、验证结果） |
| SS13 | 外部人员、合同、派工三层状态互相回写 | 分层定责：`work_order` = 当前是否在岗；`engagement` = 合同是否有效；`external_worker` = 生命周期；禁止跨层回写 |
| SS14 | `worker_category`（承包商/实习生）被当作用工性质定论 | `worker_category` 是业务分类，`classification_status` 是法律定性；两者正交，禁止互推 |
| SS15 | 司龄用 `MIN(employee.hire_date)` 近似 | 司龄唯一真源 = `party.service_start_date`（跨法人连续口径，T5，建议新增列）；`employee.hire_date` 只是本段雇佣起点 |
| SS16 | 流程状态机在研究报告与 spec 两处描述 | 实现唯一真源 = `process_instance.state`（含新增四态）；研究报告 §5.5 为设计期描述 |
| SS17 | 离场阻断既由流程 gate 又由任务标记表达 | 唯一真源 = `journey_task.blocking_flag`；不另建 gate 表 |
| SS18 | `supplier.qualification_summary` 与供应商资质表双写 | 唯一真源 = `supplier_qualification`（采购域，含 decision/validity/evidence）；`supplier.qualification_summary` 仅只读投影 |
| SS19 | 证件唯一性只在「在职」范围校验，离职后可重复录入 | 唯一键作用域 = `(tenant_id, id_type, id_number_hash)` 覆盖全历史；号码复用须走显式白名单流程 |
| SS20 | 三个外派开关语义重叠 | `keep_home_payroll`（home 是否继续发薪）/ `shadow_payroll_flag`（host 影子计税）/ `tax_equalization_flag`（税负平衡政策）相互独立；税务计算只属外部引擎 |
| SS21 | 外部人员身份锚可空（`person_id` NULL），与"独立域仍需身份"目标不一致 | 身份锚唯一真源 = `party(person)`；`external_worker.person_id` **NOT NULL**；禁止新建第二套人员身份表；不建 `employee` |
| SS22 | 人员合并既想合并 party 又想合并 employee | 合并单位 = `party(person)`；`employee` / `external_worker` 只改挂、不合并记录；禁止 employee-to-employee 合并 |
| SS23 | 账号角色可能按"人"授成员工权限 | 账号角色只由 worker type 决定；外部人员账号只授外部人员权限集，不授员工自助/经理/薪酬角色 |

### 14.1 v1.0 → v1.1 修订清单

| 位置 | 修订 |
|---|---|
| §3.1 `person_document` | 增加证件边界声明（SS2） |
| §3.2 `qualification_holding` | `person_id` → `holder_type` + `holder_id`；索引改名（SS9） |
| §3.3 `mobility_document` | 删除 visa / work_permit / residence_permit（SS3） |
| §3.3 `cost_allocation` | 删除 `home_share_pct`（SS6） |
| §3.4 `external_worker` | `do_not_rehire` 降为只读投影（SS8） |
| §3.4 资格表 | 删除 `external_qualification`，复用持有表（SS9） |
| §3.4 `timesheet` | `total_hours` 标注派生投影（SS11） |
| §6.2 外派校验 | 签证校验改为查 `person_identification`（SS3） |
| §9 DQ5 | 改为校验 `host_share_pct` 区间（SS6） |
| §3.4 `supplier` | `qualification_status` → `qualification_summary` 只读投影（SS18） |

### 14.2 法定 × 强制 阻断矩阵（SS10）

| `def.is_legally_required` | `req.is_mandatory` | 缺失/过期后果 |
|---|---|---|
| true | true | **硬阻断**：排班、派工、上岗、外派、外部入场全部拒绝 |
| true | false | 警告 + 记录豁免原因；进入合规看板 |
| false | true | 警告；可按组织配置升级为阻断 |
| false | false | 不校验，仅提示 |

### 14.3 投影与事实的判定规则

1. 投影列必须能以事实表在单事务内重算，且不参与任何守卫判断。
2. 投影列变更不产生业务事件；事实表变更才产生事件。
3. 任何「两列必须相等」的约束，一律改为「删一列」，不写触发器维持一致。

### 14.4 v1.1 → v1.2 修订清单

| 位置 | 修订 |
|---|---|
| 头部 / §1.2 | 假设改为既有 `party` / `person_profile` / `employee`；`employment` / `assignment` 标为规划层 |
| §3.2 `qualification_def` | 增加 `skill_id → skills`，资质目录不重复维护（SS9） |
| §3.2 `qualification_holding` | 删除 `holder_type` / `holder_id`，统一 `holder_party_id`（SS9，取代 14.1 中的过渡方案） |
| §3.4 `external_worker` | `person_id` 可空 → NOT NULL；新增 `user_id`、查重与账号规则（SS21/SS23） |
| §3.4 `supplier` | `qualification_summary` 来源改为 `supplier_qualification`（SS18） |
| §3.6（新增） | 人员查重与合并规则（SS22） |
| §6.4 转正 | 复用 party、新建 employee、账号切换（SS22/SS23） |
| §7.2 | 新增 `PersonMerged`、`WorkerAccountProvisioned` / `Suspended` 事件 |
| §8.1 | 新增 `person.merge.*`、`external.worker.account.manage` 权限码 |
| §9.1 | 保留矩阵对象名对齐 `party` / `person_profile` / `employee` |
| §10 | 补 `party` / `person_profile` / `employee` / `user` / `resource` / `supplier_qualification` 边界 |
| §11 | 增加身份锚、账号、查重合并的验收与回归 |
| §12 | 新增 T11、S4、S5 |
| §13 | 拆分 P0-4 身份锚 / P0-5 外部域 |
| §15 | 新增 `MergePerson`、`ProvisionWorkerAccount`、`person_match_check` |

---

## 15. 接口契约

### 15.1 命令接口（写）

| 命令 | 聚合 | 关键守卫 | 产出事件 |
|---|---|---|---|
| `RegisterQualification` | qualification_holding | `holder_party_id` 存在；`qualification_def.status='active'` | `QualificationAcquired` |
| `VerifyQualification` | qualification_holding | 必须有 evidence；法定资质验证方 ≠ self | `QualificationVerified` |
| `RenewQualification` | qualification_holding | 新有效期 > 旧有效期 | `QualificationVerified` |
| `StartGlobalAssignment` | global_assignment | `mobility_readiness` 通过；编制口径已确认；无重叠 | `GlobalAssignmentStarted` |
| `ExtendGlobalAssignment` | global_assignment | 延期后不与他人外派重叠 | `GlobalAssignmentExtended` |
| `CompleteGlobalAssignment` | global_assignment | `repatriation_plan` 已执行或显式豁免 | `GlobalAssignmentCompleted` |
| `OnboardExternalWorker` | external_worker | `person_match_check` 已通过；供应商有效、资质满足、分类评估未过期 | `ExternalWorkerOnboarded` / `WorkerAccountProvisioned` |
| `OffboardExternalWorker` | external_worker | 资产与权限已回收；工时结算已封账 | `ExternalWorkerOffboarded` / `WorkerAccountSuspended` |
| `ReclassifyExternalWorker` | external_worker | 必须有 `classification_review` 与证据 | `Reclassified` |
| `MergePerson` | party | 双记录已确认同一人；目标 party 有效；禁止 employee-to-employee | `PersonMerged` |
| `ProvisionWorkerAccount` | user / party | party 存在；角色集由 worker type 决定 | `WorkerAccountProvisioned` |
| `ApproveTimesheet` | timesheet | 工时行完整；周上限校验 | `TimesheetApproved` |
| `ApproveExternalInvoice` | invoice | 与已审批工时匹配或差异已说明 | `ExternalInvoiceApproved` |
| `ExpireCredentials`（定时） | person_identification / qualification | 扫描到期；按日分区保证幂等 | `*Expiring` / `*Expired` |

### 15.2 校验接口（只读）

| 接口 | 输入 | 输出 | 调用方 |
|---|---|---|---|
| `can_assign` | person_id、scope_type、scope_id、as_of_date | `{allowed, reasons[]}` | 排班、派工、上岗 |
| `headcount_check` | org/position、delta、as_of_date | `{ok, mode(block/warn/off), detail}` | 招聘、Offer、入职、调动、外派、外包准入 |
| `mobility_readiness` | global_assignment_id | `{ready, blockers[]}` | 外派提交与生效 |
| `external_onboarding_check` | external_worker_id | `{ready, blockers[]}` | 外部入场 |
| `supplier_eligible` | supplier_id、as_of_date | `{eligible, reasons[]}` | 派工、结算 |
| `person_match_check` | id_type、id_number_hash、email、birth_date | `{matched, candidates[], strength}` | 建 employee / external_worker、转正、导入 |

### 15.3 关键时序（外派启动）

```text
命令 StartGlobalAssignment
  → 聚合校验（重叠、日期、headcount_treatment 取值）
  → mobility_readiness（签证/许可、host 职位、派遣包）
  → 审批（home HR + host HR + 财务）
  → 生效任务（start_date 到达）
      → 雇佣域执行任职变更（若需）
      → 编制服务按 headcount_treatment 占位
      → 薪酬引擎接收派遣包计划
  → 发布 GlobalAssignmentStarted（outbox）
```

### 15.4 幂等与并发

- 所有命令带 `request_id`，重复提交返回首次结果，不重复执行。
- 聚合写入用 `version` 乐观锁；冲突返回 `409` 并提示刷新。
- 跨域只通过事件协作；命令处理链内禁止调用其他域的写接口。

### 15.5 禁止事项

1. 禁止在 BPM / 流程配置里直接写业务表。
2. 事件体禁止携带业务明细（只带 id、状态、日期）。
3. 第三方 PSV 核验禁止放在事务内，必须异步回填 `qualification_verification`。
4. 禁止用投影列做准入判断（违反 §14.3）。
5. 禁止给外部人员账号授予员工自助、经理或薪酬角色（SS23）。
6. 禁止 employee-to-employee 合并；人员合并只允许 party 级（SS22）。

---

## 16. 实施待办

- [x] 派遣包成本分摊校验（§11.3 / SS6）：已由 `meta/services/assignment_package_service.py::publish_package` 落地——写入 `assignment_packages`（按 `global_assignment_id + component_code + effective_start` 幂等 upsert），并在保存前校验各分摊行：`host_share_pct ∈ [0,100]`、`home⇒0` / `host⇒100` / `shared⇒(0,100)`、多行合计必须 = 100（单行允许 0–100，本国自动补足）；不满足抛 `PackageError`（`cost_share_not_100` 等）且不落任何行。单测 `meta/tests/service/test_assignment_package_service.py`（9 例）。

## 17. 参考

- [入转调离对象与流程细化](research-hcm-object-model-hire-transfer-exit-2026-12-05.md)（§16 人员信息、§17 资质、§18 外派、§19 外包、§20 覆盖度、§21 二次研究）
- [人员模型、组织模型与编制深度分析](research-hcm-person-org-headcount-deep-dive-2026-12-05.md)
- [SAP Fieldglass 外部劳动力研究](research-sap-fieldglass-external-workforce-2026-12-05.md)
- 行业事实来源见研究报告第 22 节（Workday VNDLY、Workday 国际/国内调派、Oracle Document Records、Oracle Enhanced Talent Profiles、SAP SuccessFactors GA、Dayforce、北森、INEO、AMA/HRSA credentialing 等）。

---

*本规格为实施基线草案，字段与状态在评审后冻结；冻结前不得据此建表。*