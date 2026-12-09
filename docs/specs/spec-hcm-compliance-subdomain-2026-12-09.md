# HCM 合规子域（背景调查 / 职业健康 / 安全许可）：实施规格

> v1.2 · 2026-12-09 · 性质：**实现规格（M3-3）**
> 状态：**已实现**（M3-3a/b/c 全部落地；Q1–Q4 已定稿于 §10；验收见 §9）
> 上游：
> - [HCM 基础主数据与入转调离](spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md) §8 M3-3、§12 单一事实审计
> - [人员资质 / 流动性 / 外部用工](spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md) §3.2 / §6.1
> - [PII 加密与访问审计](spec-hcm-pii-encryption-access-audit-2026-12-07.md)
> - 参照实现：`meta/schemas/supplier_qualification.yaml`（供应商资格结论投影）
> 范围：背景调查记录、职业健康检查记录、安全作业许可、合规要求层、上岗阻断评估。
> 非范围：背调服务商对接、体检机构对接、门禁硬件、职业病诊断与工伤认定流程、薪酬 / 排班算法。
> 变更：v1.2 收口 M3-3：Q1–Q4 定稿、§9 标记完成并登记验收证据；v1.1 按「单一事实 + 元数据模型驱动」重审：新增 `compliance_def` 单一码表；删除 `holder_ref_id` / `report_ref` / `evidence_ref` / `exposure_factors` 冗余；状态改为日期派生；报告统一入 `person_document`；补齐 6 个 yaml、枚举注册、v482 迁移与快照生成。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 契约 | 落地方式 |
|---|---|---|
| K1 | 合规是**事实记录**，不是投影 | 三张事实表由 `compliance_record_service` 写；供应商 `supplier_qualification` 的「流程定稿投影」形态不照搬（见 §1.3） |
| K2 | 统一挂 `holder_party_id`（party person） | 内部员工与外部人员同表；**不建** `holder_ref_id` 冗余列，employee / external_worker 实时 join |
| K3 | 类型码单一真源 = `compliance_def` | 背景调查类型、健康危害因素、许可类型全部落 `compliance_def`；事实表与要求表只存 `compliance_code` |
| K4 | 日期为权威、状态为派生 | 有效期 / 撤销 / 暂停时间戳是唯一事实；`expired` 永不落库，`effective_status(as_of)` 读时计算（§5） |
| K5 | 报告文件单一真源 = `person_document` | 事实表只存 `document_id`，不存报告编号 / 附件字符串；文件走既有 L4 掩码与审计 |
| K6 | 上岗阻断只经一个入口 | `compliance_record_service.evaluate_compliance` → 由 `hcm_downstream.staffing_gate` 合并资质 / 技能 / 合规 |
| K7 | 隐私最小暴露 | 闸门只返回结论码；诊断、限制说明、报告内容不出服务 |
| K8 | 状态变更只写事件 | 5 条 `compliance.*` 事件登记 `event_names`，排班订阅；HCM 不回写下游 |
| K9 | 元数据驱动 | 6 个 schema yaml + 枚举类型注册 + v482 迁移 + `sync_schema --generate` 快照；对象能力（CRUD / 审计 / 列表）均由元数据声明，不写旁路 |
| K10 | 要求层与事实层分离 | `compliance_requirements`（作用域 + 强制 / 放行开关）+ 事实表；无要求即放行，与 `qualification_requirements` 口径一致 |

---

## 1. 定位：与供应商 / 客户模型的关系

### 1.1 结论

| 参照对象 | 相似点 | 不能照搬的点 |
|---|---|---|
| `supplier_qualification` | scope 维度、生效区间、`next_review_at`、decision 三态、撤销 / 取代状态机、evidence 关联 | 它是**流程定稿投影**（`generic_api_mode: read_only`）；HCM 合规是原始事实（多次检查、可更正），必须由服务写 |
| `qualification_holding` | 统一挂 `party`、持有 + 有效期 + 状态、唯一索引防重复 | 合规多出「检查类型 / 危害因素 / 许可范围」维度；且其 `status=expired` 由定时任务写回，属既有状态缓存，新表不复制（K4） |
| `person_document` | 证明性文书统一入口、`document_ref`、L4 条件脱敏 | — 直接复用为报告 / 证据的唯一文件载体 |
| `customer_account` | 无 | 客户侧是结构占位，无合规 / 信用字段，不可参照 |

### 1.2 与资质 / 技能的边界

| 对象 | 承载内容 | 判断依据 |
|---|---|---|
| `qualification_holding` | 证书类资格：学历、执业资格、特种作业操作证、法定从业资质 | 由发证机构签发、可验证、有证书编号 |
| `skill_service` | 能力等级，只做匹配与评分 | 无外部签发，无有效期硬约束 |
| **本子域** | 背景调查结论、职业健康检查结论、场站 / 作业安全许可 | 由雇主或场站发起，按岗位危害或入场要求控制 |

特种作业操作证归资质，不重复建许可；安全许可只覆盖「入场 / 高危作业授权」。

### 1.3 单一事实审视（v1.0 → v1.1 修正）

| # | v1.0 问题 | 违反 | v1.1 修正 |
|---|---|---|---|
| S1 | `check_type` / `permit_type` / 健康因子各自一套枚举 | 码表多处真源 | 统一 `compliance_def` 码表 + `compliance_code` |
| S2 | `status=expired` 与 `valid_to` 并存 | 状态与日期双真源（§12 #12） | 日期为权威，`expired` 派生，不落库 |
| S3 | `exposure_factors` 逗号串 | 不可查询、非第一范式 | 子表 `occupational_health_exam_factors`（头 + 行） |
| S4 | `report_ref` / `evidence_ref` 字符串挂事实表 | 文件引用双真源 | 统一 `person_document`，事实表只存 `document_id` |
| S5 | `holder_ref_id` 冗余 | 主体双真源 | 不建列，party 为唯一主体 |
| S6 | `is_occupational_disease` 与 `fitness` 都可能被当准入结论 | 结论双真源 | disease 仅医学事实；闸门只读 `fitness`，并加不变式（§4.3） |
| S7 | `requirement_type` 与 `compliance_def.type` 重复 | 类型双真源 | 要求表只存 `compliance_code`，类型经 def 读取 |
| S8 | reason code 散落 | 展示口径不一 | 服务模块常量 + 元数据枚举 `compliance_reason_code` 注册 |
| S9 | 到期扫描写回 `status` | 写放大、历史被改 | 扫描只读，返回清单；不修改事实行 |

单一生产者矩阵（§12 口径）：

| 数据 | 唯一生产者 |
|---|---|
| `compliance_defs` | 通用元数据 CRUD（无服务） |
| `compliance_requirements` | 通用元数据 CRUD |
| `background_checks` / `safety_permits` | `compliance_record_service` |
| `occupational_health_exams` + `_factors` | `compliance_record_service`（同一事务写头 + 行） |
| 有效状态（active / expired / revoked / suspended） | 无写入者，`evaluate_compliance` / `effective_status` 读时计算 |
| 报告附件 | `person_document`（既有文档服务） |

---

## 2. 领域模型

```text
compliance_defs（单一码表：background / health_factor / permit + 默认有效期）
        │
compliance_requirements（作用域要求：position / assignment / org_unit / site / project）
        │
        ├── background_checks
        ├── occupational_health_exams ──< occupational_health_exam_factors
        └── safety_permits

evaluate_compliance(person_id, scope_type, scope_id, as_of)
        └── staffing_gate = qualification.can_assign ∧ skill.evaluate_skill_match ∧ compliance
```

---

## 3. 数据模型

> 通用列：`id`、`tenant_id`、`created_at/created_by`、`updated_at/updated_by`、`version`。
> 6 张表全部落 `meta/schemas/*.yaml`，启用 `audit_aspect`，`deletion_policy.mode=restrict`。

### 3.1 `compliance_defs`（合规定义 / 单一码表）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| code | varchar(64) | `UNIQUE (tenant_id, code)` | 稳定业务码 |
| name | varchar(200) | NOT NULL | 名称 |
| compliance_type | varchar(16) | NOT NULL | `background / health_factor / permit`（枚举 `compliance_def_type`） |
| default_validity_months | int | NULL | 默认有效期；空 = 长期 / 按记录指定 |
| evidence_required | boolean | NOT NULL DEFAULT 0 | 是否必须挂 `person_document` |
| is_legally_required | boolean | NOT NULL DEFAULT 0 | 法定强制（报表口径） |
| status | varchar(16) | NOT NULL | `active / retired`（枚举 `compliance_def_status`） |
| description | varchar(512) | NULL | |

### 3.2 `compliance_requirements`（要求层）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| compliance_code | varchar(64) | NOT NULL | 引用 `compliance_defs.code`（类型由 def 决定，不另存） |
| scope_type | varchar(16) | NOT NULL | `position / assignment / org_unit / site / project`（枚举 `compliance_requirement_scope_type`） |
| scope_id | int | NOT NULL | 作用域 ID（软引用，同 `qualification_requirements`） |
| is_mandatory | boolean | NOT NULL DEFAULT 1 | 非强制只提示 gap |
| allow_restriction | boolean | NOT NULL DEFAULT 0 | 体检 `fit_with_restriction` 是否放行 |
| allow_conditional | boolean | NOT NULL DEFAULT 1 | 背调 `conditional` 是否放行 |
| valid_required | boolean | NOT NULL DEFAULT 1 | 是否要求评估时点仍在有效期 |
| effective_start_date / effective_end_date / effective_sequence | date / date / int | 同资质要求 | 生效日历史 |
| reason_code | varchar(32) | NULL | 配置原因 |

唯一：`UNIQUE (tenant_id, compliance_code, scope_type, scope_id, effective_start_date)`。

### 3.3 `background_checks`（背景调查）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| holder_party_id | int | NOT NULL | 被调查人（party person） |
| compliance_code | varchar(64) | NOT NULL | 背调类型（def.compliance_type=background） |
| provider | varchar(128) | NULL | 服务商（仅留痕，不对接） |
| status | varchar(16) | NOT NULL | `requested / in_progress / completed / cancelled`（流程事实，枚举 `background_check_status`） |
| result | varchar(16) | NULL | `pass / conditional / fail`（completed 必填，枚举 `background_check_result`） |
| conditions | varchar(512) | NULL | conditional 附条件 |
| requested_at / completed_at | date | NULL | |
| valid_until | date | NULL | 结论有效期；空 = 长期 |
| document_id | int | NULL | 报告 → `person_documents.id` |
| process_instance_id | int | NULL | |
| remark | varchar(512) | NULL | |

唯一：`UNIQUE (tenant_id, holder_party_id, compliance_code, requested_at)`。
索引：`(holder_party_id, compliance_code, status)`、`(status, valid_until)`。

### 3.4 `occupational_health_exams`（职业健康检查头）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| holder_party_id | int | NOT NULL | |
| exam_type | varchar(16) | NOT NULL | `pre_employment / periodic / post_transfer / exit`（枚举 `health_exam_type`） |
| exam_date | date | NOT NULL | |
| valid_until | date | NOT NULL | 有效期止（按危害因素周期） |
| fitness | varchar(24) | NOT NULL | `fit / fit_with_restriction / unfit`（枚举 `health_exam_fitness`；**唯一准入结论**） |
| restriction_note | varchar(256) | NULL | L3，按权限裁剪 |
| institution | varchar(128) | NULL | 体检机构 |
| occupational_disease_flag | boolean | NOT NULL DEFAULT 0 | 医学事实，不作为准入判断 |
| document_id | int | NULL | 报告 → `person_documents.id` |
| process_instance_id | int | NULL | |
| remark | varchar(512) | NULL | |

唯一：`UNIQUE (tenant_id, holder_party_id, exam_type, exam_date)`。
索引：`(holder_party_id, fitness, valid_until)`、`(valid_until)`。

### 3.5 `occupational_health_exam_factors`（检查危害因素行）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| exam_id | int | NOT NULL | FK 头表 |
| factor_code | varchar(64) | NOT NULL | 引用 `compliance_defs.code`（type=health_factor） |
| result | varchar(16) | NULL | 单因素结论（可选，缺省继承头 `fitness`） |

唯一：`UNIQUE (tenant_id, exam_id, factor_code)`。

### 3.6 `safety_permits`（安全作业许可）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| holder_party_id | int | NOT NULL | |
| compliance_code | varchar(64) | NOT NULL | 许可类型（def.compliance_type=permit） |
| permit_no | varchar(64) | NULL | 机构签发编号 |
| scope_type | varchar(16) | NOT NULL | `site / org_unit / position`（枚举 `safety_permit_scope_type`） |
| scope_id | int | NOT NULL | |
| valid_from / valid_to | date | NOT NULL | 左闭右开 |
| revoked_at | date | NULL | 撤销事实 |
| revoked_reason | varchar(256) | NULL | |
| suspended_at / resumed_at | date | NULL | 暂停 / 恢复事实 |
| document_id | int | NULL | 证据 → `person_documents.id` |
| process_instance_id | int | NULL | |
| remark | varchar(512) | NULL | |

**无 status 列**：状态由日期派生（§5.3）。
唯一：`UNIQUE (tenant_id, holder_party_id, compliance_code, scope_type, scope_id, valid_from)`。
索引：`(holder_party_id, compliance_code)`、`(scope_type, scope_id)`、`(valid_to)`。

---

## 4. 评估语义

### 4.1 入口

```python
evaluate_compliance(conn, person_id, scope_type, scope_id, as_of=None)
# -> {'allowed': bool, 'reasons': [{code, domain:'compliance', compliance_code,
#      requirement_type, message, blocking, mandatory}]}
```

流程：

1. 取 `as_of` 生效的 `compliance_requirements`，join `compliance_defs` 得类型；
2. 按类型取事实：
   - background：`completed_at <= as_of` 且（`valid_until` 空或 `>= as_of`）的最新一条；
   - health：头 `exam_date <= as_of <= valid_until`，且因子行包含要求 `compliance_code`；
   - permit：`valid_from <= as_of < valid_to`，无撤销 / 暂停，且 scope 匹配（§4.4）；
3. 生成 reason；`allowed = 无 blocking`。

### 4.2 Reason code

| 场景 | code | blocking |
|---|---|---|
| 背调缺失 / 未完成 | `BACKGROUND_CHECK_MISSING` | 强制时是 |
| 背调失败 | `BACKGROUND_CHECK_FAILED` | 是 |
| 背调过期 | `BACKGROUND_CHECK_EXPIRED` | `valid_required=1` 时是 |
| 背调有条件通过 | `BACKGROUND_CHECK_CONDITIONAL` | `allow_conditional=1` 时否 |
| 体检缺失 | `HEALTH_EXAM_MISSING` | 强制时是 |
| 体检不适宜 | `HEALTH_UNFIT` | 是 |
| 体检带限制 | `HEALTH_RESTRICTED` | `allow_restriction=1` 时否 |
| 体检过期 | `HEALTH_EXPIRED` | `valid_required=1` 时是 |
| 许可缺失 | `SAFETY_PERMIT_MISSING` | 强制时是 |
| 许可过期 / 撤销 / 暂停 | `SAFETY_PERMIT_EXPIRED` / `_REVOKED` / `_SUSPENDED` | 是 |

服务以模块常量返回；同时注册元数据枚举 `compliance_reason_code` 供 UI 展示，两处以 §8 测试锁定一致。

### 4.3 不变式

- `occupational_disease_flag=1 ⇒ fitness ∈ {fit_with_restriction, unfit}`（服务写入时校验）；
- `result` 仅在 `status=completed` 时非空；
- `allow_*` / `valid_required` 只在要求层判断，服务内不得再写第二套开关。

### 4.4 许可 scope 匹配

| 要求 scope | 许可可覆盖范围 |
|---|---|
| `site` / `position` / `assignment` | 精确匹配 `scope_type + scope_id` |
| `org_unit` | 同 `org_unit_id`，或经 `org_hierarchy` 为该组织祖先（生效日窗口内） |

不引入「职位 → 场站」的隐式映射；需要场站许可时，要求直接挂 `site`。

### 4.5 与 `staffing_gate` 合并

`hcm_downstream.staffing_gate` 增加第三段（沿用 `_table_exists` 防御，表缺失自动跳过）：

```python
result['allowed'] = qualification['allowed'] and skill['allowed'] and compliance['allowed']
reasons += [{**r, 'domain': 'compliance'} for r in compliance['reasons']]
```

返回结构向后兼容，只新增 `domain='compliance'` 的 reason。

---

## 5. 派生状态与到期

### 5.1 `effective_status(record_type, row, as_of)`

| 类型 | 判定顺序 |
|---|---|
| background | `cancelled` → cancelled；`completed_at` 空 → requested / in_progress；`valid_until` 空或 ≥ as_of → completed；否则 expired |
| health | `exam_date > as_of` → planned；`as_of > valid_until` → expired；否则 valid |
| permit | `revoked_at` 非空且 ≤ as_of → revoked；`suspended_at` 非空且 `resumed_at` 空或 > as_of → suspended；`as_of < valid_from` → planned；`as_of >= valid_to` → expired；否则 active |

`expired` 只出现在返回值，不写入任何表。

### 5.2 更正

检查结论录错：新增一行（同检查日则先作废后补，作废走 `person_documents` 状态或新增 `superseded_by_id` 字段的方案，Q4）；不原地改历史结论。

### 5.3 到期扫描

`scan_expiring(conn, as_of, within_days=30)` 返回三类的到期清单（纯查询，只读）。
提醒节奏与 `qualification_recertification_service` 一致：90 天预警、30 天催办、到期后阻断。本轮不建任务表。

---

## 6. 事件与下游契约

新增事件（登记 `meta/core/event_names.py`）：

| 事件 | payload 字段 |
|---|---|
| `compliance.background_check_completed` | `person_id, check_id, compliance_code, result, completed_at, valid_until` |
| `compliance.health_exam_completed` | `person_id, exam_id, exam_type, fitness, exam_date, valid_until` |
| `compliance.permit_issued` | `person_id, permit_id, compliance_code, scope_type, scope_id, valid_from, valid_to` |
| `compliance.permit_revoked` | `person_id, permit_id, compliance_code, revoked_at, reason_code` |
| `compliance.permit_expired` | `person_id, permit_id, compliance_code, expired_at` |

`hcm_downstream.EVENT_PAYLOAD_FIELDS` 同步补齐；`SCHEDULING_EVENTS` 追加 5 条；`PAYROLL_EVENTS` / `PERMISSION_EVENTS` 不追加。

---

## 7. 元数据驱动落地清单

| 项 | 落点 |
|---|---|
| Schema（6 个） | `compliance_def.yaml`、`compliance_requirement.yaml`、`background_check.yaml`、`occupational_health_exam.yaml`、`occupational_health_exam_factor.yaml`、`safety_permit.yaml` |
| 表名 | `compliance_defs` / `compliance_requirements` / `background_checks` / `occupational_health_exams` / `occupational_health_exam_factors` / `safety_permits` |
| 枚举注册 | `compliance_def_type`、`compliance_def_status`、`compliance_requirement_scope_type`、`background_check_status`、`background_check_result`、`health_exam_type`、`health_exam_fitness`、`safety_permit_scope_type`、`compliance_reason_code` |
| 对象能力 | `aspects: [audit_aspect]`；`semantics.category`：def / requirement = `reference_data`，事实表 = `core_entity`；`deletion_policy: restrict`；`ui_view_config` 按平台规范补 list / form / detail |
| PII | 事实表不落报告正文；`document_id` 指向 `person_documents`，其 `document_ref` / `document_no` 已声明 L4；`restriction_note` 标 L3 |
| 迁移 | 新建 `v482__hcm_compliance_subdomain.py`：`SchemaGenerator` 建 6 表 + 注册 9 个枚举；`migrate` / `verify` 幂等 |
| 快照 | `python -m meta.tools.sync_schema --generate`；`--check --against snapshot` 必须无漂移 |
| 分层 | `layering_baseline.json`：L1 `module_patterns` + `^compliance_`；D10 `module_patterns` + `^compliance_`；`prefix_registry` 增 `compliance`(D10/L1/hcm)；D10 `schema_patterns` 增 `^compliance_`、`^background_check`、`^occupational_health`、`^safety_permit` |
| 服务 | `meta/services/compliance_record_service.py`（L1 / D10）：`request_background_check` / `complete_background_check` / `record_health_exam` / `issue_safety_permit` / `revoke_safety_permit` / `suspend_safety_permit` / `resume_safety_permit` / `effective_status` / `evaluate_compliance` / `scan_expiring` |

---

## 8. 测试矩阵

### 8.1 元数据 / 结构（先绿）

| 文件 | 断言 |
|---|---|
| `meta/tests/service/test_schema_enum_consistency.py` | YAML 期望 CHECK ↔ 快照一致（`--generate` 后） |
| `meta/tests/service/test_schema_single_source.py` | DDL 单源、类型 / CHECK / 漂移 |
| `meta/tests/architecture/test_layering_contract.py` | 分层与 schema 域归类通过 |
| `meta/tests/integration/test_schema_migration_drift.py` | v482 与实际库无漂移 |

### 8.2 功能（`meta/tests/service/test_compliance_record_service.py`）

| # | 用例 | 断言 |
|---|---|---|
| 1 | 无要求 | `allowed=True`，reasons 空 |
| 2 | 强制背调缺失 | `BACKGROUND_CHECK_MISSING` |
| 3 | 背调 fail | `BACKGROUND_CHECK_FAILED` |
| 4 | conditional + `allow_conditional=1` | allowed，非阻断 |
| 5 | 背调过期（as_of 在 valid_until 后） | `BACKGROUND_CHECK_EXPIRED` |
| 6 | 体检 unfit | `HEALTH_UNFIT` |
| 7 / 8 | 体检 restricted，`allow_restriction=0 / 1` | 阻断 / 放行 |
| 9 | 因子不匹配（要求 noise，检查 dust） | `HEALTH_EXAM_MISSING` |
| 10 | 许可过期 / 撤销 / 暂停 | 三种 code |
| 11 | 许可 scope：org_unit 许可覆盖子组织 | 放行；跨树不覆盖 |
| 12 | 非强制要求缺失 | reason 存在但 `allowed=True` |
| 13 | as_of 历史回放 | 按当时有效记录判定 |
| 14 | 外部人员同表 | holder_party 指向 external worker 的 party 同样生效 |
| 15 | 隐私 | 返回体不含 `document_id` / `restriction_note` / 诊断字段 |
| 16 | 事件 | 完成背调 / 签发许可写 outbox，payload 过 `validate_event_payload` |
| 17 | 闸门合并 | `staffing_gate` 同时返回 qualification / skill / compliance 三类 reason |
| 18 | 派生状态 | 同一记录在 as_of 前后返回 valid / expired，库内无状态列变化 |

运行：`python d:\filework\test.py --file meta/tests/service/test_compliance_record_service.py`；回归 `test_hcm_downstream_contracts.py`、`test_layering_contract.py`。

---

## 9. 分期任务（已全部完成）

| 阶段 | 内容 | 完成标准 | 状态 |
|---|---|---|---|
| M3-3a 元数据与准入（P0） | 6 个 yaml + 9 个枚举 + v482 迁移 + 快照 + 服务骨架 + `evaluate_compliance` + `staffing_gate` 合并 + 测试 1–12、8.1 | 快照无漂移；闸门可阻断缺失 / 不合格 / 过期 | ✅ 已完成 |
| M3-3b 事件与到期（P1） | 5 个事件 + outbox 校验 + `scan_expiring` + `person_document` 接线 + 测试 13–18 | 事件 payload 契约通过；报告统一入文档表 | ✅ 已完成 |
| M3-3c 外部人员与覆盖（P1） | external worker 覆盖 + `org_hierarchy` 许可覆盖 + 合规总览查询 | 内部 / 外部同口径；覆盖规则有测试 | ✅ 已完成 |

验收证据（2026-12-09）：

| 命令 | 结果 |
|---|---|
| `python d:\filework\test.py --file meta/tests/service/test_compliance_record_service.py` | 34 passed（覆盖测试矩阵 1–18 及事件 / 总览 / 外部人员用例） |
| `python d:\filework\test.py --file meta/tests/service/test_hcm_downstream_contracts.py` | 13 passed |
| `python d:\filework\test.py --file meta/tests/test_layering_contract.py` | 33 passed |
| `python d:\filework\test.py --file meta/tests/service/test_platform_contracts_all.py` | passed |

依赖：仅依赖 `party`、`person_document`、`qualification_holding`、`org_hierarchy` 与 PII 基础设施；不依赖财务预算与排班算法。

---

## 10. 已定稿决策（Q1–Q4）

| # | 决策 | 定稿结论 | 落地方式 |
|---|---|---|---|
| Q1 | 背调是否每次转岗 / 续签重做 | 否。不自动重做，不自动建单；是否要求背调只由 `compliance_requirements` 作用域配置决定，转岗后按新岗位要求重新评估既有记录 | `evaluate_compliance` 只读要求 + 事实，无自动创建逻辑；缺失时输出 `BACKGROUND_CHECK_MISSING` |
| Q2 | 体检有效期 | 默认 12 个月；危害因素按 `compliance_defs.default_validity_months`；服务不做隐式推算 | `record_health_exam` 要求显式 `valid_until`，为空或早于 `exam_date` 直接报错；默认值由录入侧按 def 配置给出 |
| Q3 | 许可 scope 覆盖 | 精确匹配 + `org_unit` 经 `org_hierarchy` 祖先覆盖；不做职位→场站隐式映射 | `_permit_scope_covers` + `_org_covers`；用例 `test_org_unit_permit_covers_descendant_via_hierarchy` |
| Q4 | 错误结论更正方式 | 本期**只追加**：不原地覆盖历史，不新增 `superseded_by_id`；更正录新行，历史结论按 `as_of` 回放自然区分；同业务键重复由唯一索引拒绝（背调按 `requested_at`、体检按 `exam_type + exam_date`、许可按 `valid_from`） | 唯一索引拦截同键重录；`effective_status` 读时派生，不改库内状态。显式接管链（`superseded_by_id`）不在 M3-3 范围，后续按需迁移 |

---

## 11. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-09 | v1.2 | 收口：状态改「已实现」；§9 M3-3a/b/c 标记完成并登记验收命令与结果；§10 Q1–Q4 定稿（Q4 定为只追加、不新增接管字段） |
| 2026-12-09 | v1.1 | 按单一事实 + 元数据模型驱动重审：统一 `compliance_def` 码表；状态日期派生；因子子表；报告入 `person_document`；删除 `holder_ref_id` / `report_ref` / `evidence_ref`；补 6 yaml + 9 枚举 + v482 迁移 + 快照与测试矩阵 |
| 2026-12-09 | v1.0 | 首版：对齐供应商资格骨架，确定「事实记录 + 要求层」形态 |