# 供应商生命周期 — 对象 / 关系 / 流程 / 逻辑（细化设计）

> 日期：2026-12-03　版本：v0.7　状态：设计分析稿（待评审，不含实现）
> 依据：`research-supplier-lifecycle-ariba-2026-12-03.md`、`research-supplier-lifecycle-fusion-2026-12-03.md`、`meta/schemas/vendor_account.yaml`、`spec-supplier-sourcing-object-model-2026-11-20.md` 的平台约定。
> 目标：把 Ariba / Fusion 的生命周期能力收敛成一套与现有主数据、审批、状态机、权限体系一致的对象模型，明确对象边界、关系基数、状态迁移与业务不变量。

---

## 0. 实现契约摘要（≤50 行）

1. **不新建供应商主档**。复用现有三层：`party`（身份锚）→ `party_relation(role='vendor', le_org_id)`（法人级关系）→ `vendor_account`（1:1 商务档案）。
2. **生命周期只建一个流程聚合根**：`supplier_lifecycle_process`，用 `process_type` 区分 `request / registration / qualification / preferred / disqualification / change`，不建 6 套头表。
3. 流程共享：模板版本、问卷应答、参与人、审批、任务、附件、审计、状态机；类型差异通过模板、守卫与字段扩展表达。
4. 流程**只产结论**；“当前生效结论”落独立投影：`supplier_qualification`（按 scope 的有效资格）、`supplier_preferred`（按 scope 的首选认定）、`supplier_hold`（临时采购阻断，P1 起）。不把结论回写 `vendor_account`。
5. 资格 scope = `relation_id + category_id + org_id(+ 可选 site)`；同一 scope 的有效期**不允许重叠**，由 DB 排他约束 + 应用守卫双重保证。
6. **淘汰是独立流程**（`process_type='disqualification'`）：必须带 scope；有明确目标资格时引用该资格，审批后置为 `revoked`；全品类淘汰则级联撤销该 scope 下全部有效资格。不允许绕过流程直接改资格状态。
7. 停用仍由既有 `party_relation.status` 表达（BO Action，不建流程）；重启走 `change(reactivate)` 流程重新审核后恢复，不重复建供应商启停字段。
8. 问卷采用最小模型：`supplier_form_template` / `_version` / `supplier_form_response` / `supplier_form_answer`；P0 支持文本、数字、日期、单选、多选、附件，不建通用 BPM。
9. 绩效与风险独立于生命周期：`supplier_performance_evaluation` + `supplier_performance_score`；`supplier_risk_assessment` + `supplier_risk_issue`。P2 才建。
10. **门禁只读投影**：寻源邀请读 `supplier_qualification`；采购下单读 `party_relation.status` + `supplier_hold`（hold 自 P1 起生效，P0 仅读关系状态）；不读流程中间态。
11. P0 不做跨租户网络身份（Ariba ANID 类）；供应商登录沿用现有 `user` 与 `party` 关联，P3 再评估。
12. 复用平台能力：BO Action、`MetaStateTransition`、`approval_policies`、`tasks`、`number_sequences`、`audit_logs`、`attachment_service`、租户守卫、权限与列表/详情扩展点；不自建审批、任务、审计、编号、附件机制。
13. **SSOT**：流程/应答 = 事件真源（终态不可变）；投影 = 当前结论（只读、可由事件重放）；`approval_status`、`expired`、总分等缓存列只允许单一写入方维护；投影禁止任何 CRUD 直写（裁定与落点见 §19）。
14. **元数据驱动**：字段、枚举、索引、状态、迁移边、守卫、编号、类型、审批一律先写 BO YAML（唯一真源）；迁移只承载 YAML 不能表达的部分；门禁 = `declaration_gate` + `sync_schema --diff` + `transition_conformance` + schema drift（§20）。

---

## 1. 结论先行

| 设计问题 | 结论 | 理由 |
|---|---|---|
| 要不要新建 `supplier` 主档？ | **不建** | 已有 `party + party_relation + vendor_account` 三层，重建会产生第二份身份真相 |
| 请求/注册/资格/首选/淘汰要不要 5 张头表？ | **不建，单根 + `process_type`** | 五者共享模板、问卷、审批、任务、附件；差异在模板与守卫，不在表结构 |
| 资格结论放流程里还是独立对象？ | **独立投影 `supplier_qualification`** | 资格有 scope、有效期、排他性，是查询与门禁的高频入口 |
| 淘汰能不能直接改资格状态？ | **不能，必须独立流程** | 淘汰需要理由、审批、影响评估与留痕；Ariba 也将其作为独立工作流 |
| 首选供应商是不是布尔字段？ | **不是，`supplier_preferred` 投影 + 认定流程** | 要回答“谁认定、什么范围、何时失效” |
| 绩效/风险要不要写回主档？ | **不写回** | 评估是周期性事件，主档只保留稳定事实；避免每次评分破坏历史 |
| 注册批准前能不能先建供应商？ | **不能** | 注册单保存申请数据；批准事务内才创建 party/relation/vendor_account |
| 供应商门户账号要不要跨租户？ | **P0 不做** | 现有体系是单租户；跨租户网络身份是独立工程 |
| 资格到期怎么办？ | **定时任务置 `expired` 并生成再认证流程** | 资格有时效，不能永久有效 |
| 下单门禁读什么？ | `party_relation.status` + `supplier_hold` | 资格用于寻源准入；下单硬门禁不应依赖问卷流程中间态 |

---

## 2. 分层模型

```
L0 身份层      party（法人身份：名称/税号/注册号）
                 │ 1:N（按法人）
L1 关系层      party_relation(role='vendor', le_org_id)  ← 启停、内外标记
                 │ 1:1
L2 档案层      vendor_account + party_address + party_tax_registration
                 │ 1:N
L3 流程层      supplier_lifecycle_process（request/registration/qualification/preferred/disqualification/change）
                 │  ├─ supplier_process_participant
                 │  ├─ supplier_form_response → supplier_form_answer
                 │  └─ tasks / approvals / attachments / audit
                 │ 产出
L4 结论投影    supplier_qualification（按 scope 的有效资格）
                 supplier_preferred（按 scope 的首选认定）
                 supplier_hold（临时采购阻断，可选）
                 │
L5 评价层      supplier_performance_evaluation → supplier_performance_score
                 supplier_risk_assessment → supplier_risk_issue
                 │
L6 消费层      寻源邀请 / 采购下单 / 合同 / 门户 / 报表
```

```mermaid
erDiagram
  party ||--o{ party_relation : "按法人建立关系"
  party_relation ||--|| vendor_account : "1:1 商务档案"
  party_relation ||--o{ supplier_lifecycle_process : "生命周期流程"
  supplier_lifecycle_process ||--o{ supplier_process_participant : "参与人"
  supplier_lifecycle_process ||--o{ supplier_form_response : "问卷应答"
  supplier_form_response ||--o{ supplier_form_answer : "答案"
  supplier_form_template ||--o{ supplier_form_template_version : "版本"
  supplier_form_template_version ||--o{ supplier_form_response : "实例化"
  supplier_lifecycle_process ||--o| supplier_qualification : "资格流程产出"
  supplier_lifecycle_process ||--o| supplier_preferred : "首选流程产出"
  party_relation ||--o{ supplier_performance_evaluation : "绩效评估"
  supplier_performance_evaluation ||--o{ supplier_performance_score : "KPI 得分"
  party_relation ||--o{ supplier_risk_assessment : "风险评估"
  supplier_risk_assessment ||--o{ supplier_risk_issue : "风险问题"
```

**分层原则**

1. L0–L2 是“稳定事实”，只由主数据维护或注册批准写入；生命周期流程不直接改档案字段。
2. L3 是“过程事实”，允许一个供应商同时存在多条进行中的流程（例如 A 品类资格复评 + B 品类注册）。
3. L4 是“当前结论”，可重放重建；门禁、列表、报表只读 L4，不读 L3 中间态。
4. L5 是“周期性评价”，保留每次评估历史，主档不保存评分。

---

## 3. 对象清单

| # | 对象 | 类型 | 作用 | 关键键 | 基数 | 阶段 |
|---|---|---|---|---|---|---|
| 1 | `supplier_lifecycle_process` | 聚合根 | 一次生命周期流程实例 | `process_no` | N / relation | P0 |
| 2 | `supplier_process_participant` | 子对象 | 流程参与人（供应商联系人/评审/审批/负责人） | `(process_id, party_id, role)` | N / process | P0 |
| 3 | `supplier_form_template` | 配置实体 | 问卷/表单模板（注册、资格、变更） | `template_code` | N / 类型 | P0 |
| 4 | `supplier_form_template_version` | 配置实体 | 模板版本（题目、规则、评分项） | `(template_id, version_no)` | N / template | P0 |
| 5 | `supplier_form_response` | 业务对象 | 一次问卷应答（草稿/提交/退回） | `response_no` | N / process | P0 |
| 6 | `supplier_form_answer` | 子对象 | 单题答案（值、附件、评分） | `(response_id, question_code)` | N / response | P0 |
| 7 | `supplier_qualification` | 结论投影 | 某 scope 下当前有效/历史资格 | `qualification_no` | N / relation | P0 |
| 8 | `supplier_preferred` | 结论投影 | 某 scope 下的首选认定 | `preferred_no` | N / relation | P1 |
| 9 | `supplier_hold` | 结论投影 | 临时采购阻断（质量/合规/风险） | `hold_no` | N / relation | P1 |
| 10 | `supplier_performance_evaluation` | 业务对象 | 一次绩效评估周期 | `evaluation_no` | N / relation | P2 |
| 11 | `supplier_performance_score` | 子对象 | 单 KPI 得分与权重 | `(evaluation_id, kpi_code)` | N / evaluation | P2 |
| 12 | `supplier_risk_assessment` | 业务对象 | 一次风险评估/尽调 | `assessment_no` | N / relation | P2 |
| 13 | `supplier_risk_issue` | 子对象 | 风险问题与行动计划 | `issue_no` | N / assessment | P2 |

**不建的对象（明确边界）**

| 不建 | 原因 |
|---|---|
| `supplier` 新主档 | 与 `party` 重复 |
| `supplier_site` | 现无采购业务单元概念；`org_id` 先落在流程/资格 scope |
| `supplier_contact` | 复用 `party_relation` + `person_profile` / 现有联系人机制 |
| `supplier_registration` 独立头 | 由 `process_type='registration'` 承载 |
| `supplier_qualification_process` 独立头 | 由 `process_type='qualification'` 承载 |
| 通用 BPM / 工作流引擎 | 复用 BO Action + `MetaStateTransition` + 审批任务 |

## 4. 核心对象字段草案

### 4.1 `supplier_lifecycle_process`（聚合根）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | 技术主键 |
| `process_no` | string | 流程编号；按 `type_definitions.number_sequence_id` 取号（`document.numbering` 声明，§20.6） |
| `process_type` | int | 子类型逻辑名；实际列名 `document_type_id`（FK `type_definitions.id`，`scope_bo='supplier_lifecycle_process'`）。六个 code 由 YAML `seeds.types` 唯一维护，正文出现的 `process_type` 均指该 code（§20.6） |
| `status` | enum | 流程状态，见 §8；只能经 BO Action 迁移 |
| `subject_party_id` | int | 供应商身份锚；注册前可为空或指向申请主体 |
| `relation_id` | int | `party_relation(role='vendor')`；注册批准后必填 |
| `vendor_account_id` | int | 1:1 档案；注册批准后必填 |
| `category_id` | int | 本次流程针对的品类（资格/首选/绩效建议必填） |
| `org_id` | int | 采购组织/法人口径；与 `relation.le_org_id` 必须一致或为其子集 |
| `site_id` | int | 可选；未来接入供应商站点时使用 |
| `parent_process_id` | int | 再认证、变更、重提时指向上一次流程 |
| ~~`template_version_id`~~ | — | **不建列**：实际应答版本以 `supplier_form_response.template_version_id` 为唯一真源（§19 A-08） |
| `source` | enum | `internal / supplier_self / import / system`（系统=到期自动发起） |
| `owner_user_id` | int | 流程负责人 |
| `reason` | text | 发起原因/业务 justification |
| `reason_code` | enum | 原因分类：`quality / compliance / risk / fraud / performance / supplier_exit / other`（§6.6；停用/淘汰共用） |
| `change_type` | enum | 仅 `process_type='change'` 必填：`contact / address / bank / tax / legal_name / category_add / category_remove / reactivate`（§6.8） |
| `decision` | enum | `none / registered / qualified / conditionally_qualified / not_qualified / preferred / disqualified / approved / rejected` |
| `decision_note` | text | 结论说明；必填于拒绝/淘汰/有条件通过 |
| `valid_from` | date | 结论生效日（资格/首选） |
| `valid_to` | date | 结论失效日；空表示长期有效（需配置允许） |
| `approval_status` | enum | `not_required / pending / approved / rejected`；审批回调维护 |
| `submitted_at` / `decided_at` / `closed_at` | datetime | 关键时间戳 |
| `created_by` / `created_at` / `updated_at` | — | 审计字段 |

**约束**

- `process_type`（`document_type_id`）创建后不可改：由 YAML `state_field_policies` 在全部状态声明 `readonly`，不靠 Python 守卫（§20.3）。
- `decision` 只允许在 `status` 进入终态时写入，且只能写入一次；修正必须走新流程。
- `valid_to > valid_from`（允许空 `valid_to`，但需 `control_parameters` 开启）。
- `qualified / preferred` 类流程在 `status=completed` 前必须存在对应投影。

### 4.2 `supplier_process_participant`

| 字段 | 说明 |
|---|---|
| `process_id` | 流程 |
| `party_id` | 参与方（供应商联系人或内部用户所属 party） |
| `user_id` | 可空；门户登录用户 |
| `role` | `supplier_contact / reviewer / owner / observer`（**不含 approver**：审批人真源=`tasks`/`task_participations`，§19 A-06） |
| `is_primary` | 是否主联系人 |
| `notified_at` | 最近通知时间 |

**规则**：同一流程至少一个 `owner`；注册/资格流程至少一个 `supplier_contact`；审批人来自 `approval_policies`，不在此表硬编码。

### 4.3 表单模板与应答

**`supplier_form_template`**

| 字段 | 说明 |
|---|---|
| `template_code` | 唯一编码 |
| `template_type` | `registration / qualification / change / performance_survey` |
| `name` / `description` | 名称与说明 |
| `category_id` / `country_code` | 适用范围；空=通用 |
| `status` | `draft / published / retired` |

**`supplier_form_template_version`**

| 字段 | 说明 |
|---|---|
| `template_id` / `version_no` | 版本 |
| `schema_json` | 题目、类型、必填、选项、显示条件、评分项、权重 |
| `scoring_mode` | `none / sum / weighted` |
| `published_at` / `published_by` | 发布信息 |

**`supplier_form_response`**

| 字段 | 说明 |
|---|---|
| `response_no` | 编号 |
| `process_id` | 所属流程 |
| `template_version_id` | 固定版本（提交后不随模板升级） |
| `status` | `draft / submitted / returned / accepted / rejected` |
| `submitted_at` / `accepted_at` | 时间戳 |
| `total_score` | 可空；仅评分型模板 |
| `revision_no` | 退回重填轮次 |

**`supplier_form_answer`**

| 字段 | 说明 |
|---|---|
| `response_id` / `question_code` | 唯一 |
| `answer_text` / `answer_number` / `answer_date` / `answer_json` | 按题型落值 |
| `attachment_id` | 可空；复用附件服务 |
| `score` | 可空；人工/自动评分 |
| `is_knockout` | 是否命中淘汰项（P1） |

**规则**

- 模板一旦被流程引用，只能发新版本，不能改旧版本。
- 应答提交时按模板版本做完整性校验；退回后 `revision_no+1`，历史答案保留。
- 评分型模板在 `accepted` 时计算 `total_score`；人工覆盖必须记录操作人、时间、原因。

### 4.4 `supplier_qualification`（结论投影）

| 字段 | 说明 |
|---|---|
| `qualification_no` | 编号 |
| `relation_id` / `vendor_account_id` | 供应商 |
| `category_id` / `org_id` / `site_id` | 资格 scope（矩阵） |
| `decision` | `qualified / conditionally_qualified / not_qualified` |
| `score` | 可空；评分型资格 |
| `valid_from` / `valid_to` | 有效期，左闭右开 |
| `status` | `active / expired / revoked / superseded` |
| `source_process_id` | 产生该结论的流程 |
| `evidence_ref` | 评审证据引用（附件 id / 外部报告编号），P1 |
| `next_review_at` | 下次复核时点，供调度提前发起再认证；`valid_to` 前 N 天计算 |
| `revoked_by_process_id` | 淘汰流程（可空） |
| `conditions` | 有条件通过时的条件说明 |

**排他约束（SQLite 实现口径，§19 A-03）**

平台库为 SQLite，无 `EXCLUDE USING gist`，采用「写锁事务内校验 + 普通索引」：

1. 定稿事务显式 `BEGIN IMMEDIATE`（先拿写锁，消灭检查-写入竞态）。
2. 事务内执行重叠查询，命中即抛 `SUPPLIER_QUALIFICATION_OVERLAP`（返回冲突区间）：

```sql
SELECT id, valid_from, valid_to FROM supplier_qualification
WHERE tenant_id = ? AND relation_id = ? AND category_id = ? AND org_id = ?
  AND COALESCE(site_id, 0) = ?
  AND status IN ('active', 'expired')
  AND valid_from < :new_valid_to
  AND :new_valid_from < COALESCE(valid_to, '9999-12-31');
```

3. 索引：`(tenant_id, relation_id, category_id, org_id, site_id, valid_from)` 支撑上述查询；
   另建部分唯一索引防同起点重复：
   `UNIQUE(tenant_id, relation_id, category_id, org_id, COALESCE(site_id,0), valid_from) WHERE status IN ('active','expired')`。

> `expired` 也参与排他（历史区间不可重叠）；`revoked/superseded` 以 `valid_to` 截断后不参与。

### 4.5 `supplier_preferred`（结论投影）

| 字段 | 说明 |
|---|---|
| `preferred_no` | 编号 |
| `relation_id` / `vendor_account_id` | 供应商 |
| `category_id` / `org_id` / `site_id` | 认定 scope |
| `status` | `active / expired / revoked / superseded` |
| `priority` | 同 scope 排序，`0` = 默认位；唯一排序真源（不设 `is_default`，§19 A-07） |
| `valid_from` / `valid_to` | 有效期 |
| `source_process_id` | 认定流程 |
| `basis_qualification_id` | 依据的资格结论（建议必填） |
| `criteria_snapshot` | 认定时的评分/排名快照（JSON） |

**规则**：同一 scope 可有多条 `active`（按 `priority` 排序，`0` 为默认位）；`priority` 是唯一排序真源；首选失效不自动删除资格。

### 4.6 `supplier_hold`（P1；P2 扩展绩效/风险来源）

| 字段 | 说明 |
|---|---|
| `hold_no` | 编号 |
| `relation_id` / `category_id` / `org_id` | 阻断范围；空品类=全局 |
| `reason_code` | `quality / compliance / risk / payment / other` |
| `status` | `active / released` |
| `source_type` / `source_id` | 来源（风险问题/绩效/人工） |
| `started_at` / `released_at` | 时间 |
| `released_by` / `release_note` | 解除信息 |

**规则**：`active` 的 hold 阻断新 PO/合同；解除必须留痕；hold 不等同于停用关系。

### 4.7 `supplier_performance_evaluation` / `supplier_performance_score`（P2）

**`supplier_performance_evaluation`**

| 字段 | 类型 | 说明 |
|---|---|---|
| `evaluation_no` | string | 编号，唯一 |
| `relation_id` / `vendor_account_id` | FK | 被评估供应商 |
| `period_start` / `period_end` | date | 评估周期；`period_end >= period_start` |
| `category_id` / `org_id` | FK | 评估 scope；`category_id` 空表示全品类 |
| `model_code` / `model_version` | string | 评分模型与版本，模型配置外置 |
| `status` | enum | `draft / in_review / finalized` |
| `total_score` | decimal(6,2) | 加权总分，定稿时计算 |
| `grade` | varchar(8) | `A / B / C / D`，由分段映射 |
| `parent_evaluation_id` | FK self | 补充评估/复评来源 |
| `summary` | text | 结论摘要 |
| `finalized_at` / `finalized_by` | — | 定稿信息 |

**`supplier_performance_score`**

| 字段 | 说明 |
|---|---|
| `evaluation_id` / `kpi_code` | 唯一键 |
| `kpi_name` | 指标名称（快照，避免模型改名影响历史） |
| `weight` | 权重（0–100，定稿校验合计 100±0.01） |
| `raw_score` / `weighted_score` | 原始分与加权分 |
| `comment` / `evidence_attachment_id` | 评语与证据 |

**约束**：`finalized` 后禁改分；同 `relation + period + category` 只允许一条 `finalized`。

### 4.8 `supplier_risk_assessment` / `supplier_risk_issue`（P2）

**`supplier_risk_assessment`**

| 字段 | 说明 |
|---|---|
| `assessment_no` | 编号，唯一 |
| `relation_id` / `vendor_account_id` | 供应商 |
| `risk_domain` | `financial / compliance / sanctions / cyber / esg / operational` |
| `source_type` | `manual / third_party / internal_event` |
| `external_ref` | 第三方报告/数据源引用；P0 不接，仅预留 |
| `risk_level` | `low / medium / high / critical` |
| `exposure_amount` / `currency_id` | 风险敞口，可空 |
| `status` | `draft / in_review / completed / cancelled` |
| `assessed_at` / `assessed_by` / `valid_until` | 评估与有效期 |
| `summary` | 结论摘要 |

**`supplier_risk_issue`**

| 字段 | 说明 |
|---|---|
| `issue_no` | 编号 |
| `assessment_id` | 所属评估 |
| `issue_type` / `severity` | 问题类型与严重度 |
| `description` / `action_plan` | 问题描述与行动计划 |
| `owner_user_id` / `due_date` | 责任人与期限 |
| `status` | `open / in_progress / resolved / accepted_risk`；超期派生 `overdue` 标记 |
| `resolved_at` / `evidence_attachment_id` | 关闭信息与证据 |

**约束**：风险等级不直接阻断交易；阻断只能经 `supplier_hold` 或淘汰流程（R-24）。

## 5. 关系与基数

| 关系 | 基数 | 规则 |
|---|---|---|
| `party` → `party_relation(role='vendor')` | 1:N（按 `le_org_id`） | 同一 party 在同一法人下最多一条 vendor 关系 |
| `party_relation` → `vendor_account` | 1:1 | 档案必须挂在 role=vendor 的关系上 |
| `party_relation` → `supplier_lifecycle_process` | 1:N | 同一供应商可并行多条流程（不同品类/类型） |
| `supplier_lifecycle_process` → `supplier_process_participant` | 1:N | 至少一个 owner；注册/资格至少一个 supplier contact |
| `supplier_lifecycle_process` → `supplier_form_response` | 1:N | 一次流程可有多次退回重填；同一时刻只有一个有效应答 |
| `supplier_form_response` → `supplier_form_answer` | 1:N | `(response_id, question_code)` 唯一 |
| `supplier_form_template` → `_version` | 1:N | 已引用版本不可修改 |
| `supplier_lifecycle_process` → `supplier_qualification` | 1:0..1 | 仅 `process_type=qualification` 且 `decision` 为合格类 |
| `supplier_lifecycle_process` → `supplier_preferred` | 1:0..1 | 仅 `process_type=preferred` |
| `supplier_qualification` → `supplier_preferred` | 1:N | 首选应引用一条有效资格作为依据 |
| `supplier_lifecycle_process(disqualification)` → `supplier_qualification` | N:1 | 淘汰必须指定目标资格；一条资格可被多次尝试淘汰，但只能成功一次 |
| `party_relation` → `supplier_performance_evaluation` | 1:N | 按周期/项目产生，保留历史 |
| `party_relation` → `supplier_risk_assessment` | 1:N | 按评估/尽调产生，保留历史 |
| `supplier_risk_assessment` → `supplier_risk_issue` | 1:N | 问题/行动计划挂在评估下 |

**删除策略**：主数据 `restrict`；流程与投影禁止物理删除，只能 `cancelled / revoked / superseded`；表单模板 `retired`。

---

## 6. 流程逻辑

### 6.1 端到端主流程

```mermaid
flowchart LR
  A[供应商自请求] --> C[Supplier Request]
  B[采购方代发起] --> C
  C -->|审批通过| D[Registration]
  C -->|审批拒绝| X[关闭]
  D -->|邀请/填写/提交/审批| E{注册通过?}
  E -->|否| D
  E -->|是| F[创建 party/relation/vendor_account]
  F --> G[Qualification 按品类]
  G -->|合格| H[supplier_qualification 投影]
  G -->|不合格| X
  H --> I[Preferred 认定]
  I --> J[supplier_preferred 投影]
  H --> K[Performance 评估]
  H --> L[Risk 评估]
  K --> M{触发复评/淘汰?}
  L --> M
  M -->|复评| G
  M -->|淘汰| N[Disqualification 流程]
  N -->|审批通过| O[资格 revoked]
  O --> P[首选级联 revoke]
```

### 6.2 供应商请求（`process_type='request'`）

**触发**：采购方内部代发起；或供应商通过自助入口提交（受 `allow_supplier_self_request` 控制）。

**步骤**

1. 创建请求：填写企业名称、税号/注册号、国家、品类、预计支出、联系人、发起原因。
2. 查重（提交前）：
   - 按税号 + 法人查 `party_tax_registration`；
   - 按名称模糊匹配 `party`；
   - 命中有效 vendor 关系 → 拒绝并提示走“变更/新增品类”；
   - 命中停用关系 → 提示走“重启”流程。
3. 提交审批：`approval_policies(scope='supplier_lifecycle_process', action='approve', process_type='request')`。
4. 审批通过：创建 `registration` 流程（`parent_process_id=request.id`），向联系人发邀请；请求流程 `completed`。
5. 审批拒绝：请求 `rejected`，保留申请数据与审批意见；允许复制新建。

**守卫**

- 申请数据只落表单应答，**不创建** `party/party_relation/vendor_account`。
- 同一租户内同一邮箱/税号存在进行中的请求 → 阻止重复提交。
- 自助请求必须校验邮箱验证码/邀请令牌，防止匿名灌入。

### 6.3 注册（`process_type='registration'`）

**状态链**

`draft → invited → in_progress → submitted → in_review → approved / rejected`

- `rejected` 可退回 `in_progress` 重填（`revision_no+1`）；也可直接关闭。
- 邀请超时由调度任务置 `expired`，允许重新邀请。

**步骤**

1. 邀请：生成供应商侧访问令牌；供应商登录/注册账号，绑定 `supplier_contact`。
2. 填写注册问卷：企业信息、地址、联系人、税务、银行、认证、品类、附件。
3. 提交：完整性校验 + 查重 + 银行账户格式校验。
4. 审核：采购方逐项审核，可退回补充；敏感字段（银行、税号）变更必须重新审批。
5. 批准事务（单事务）：
   - 若 party 不存在 → 创建 `party` 与税号；
   - 创建 `party_relation(role='vendor', le_org_id)`；
   - 创建 `vendor_account`（1:1）；
   - 写地址/联系人/认证；税号写 `party_tax_registration`；银行写 `supplier_bank_account`（P1；P0 银行仅存活于应答、不参与付款/门禁，§19 A-09）；
   - 流程 `approved`，`decision='registered'`；
   - 按模板决定是否自动创建 `qualification` 流程。
6. 拒绝：`rejected`，不创建任何主数据；保留申请快照。

**关键规则**

- **主档只能由已批准的注册流程创建**（迁移导入标记 `source='import'` 例外）。
- 批准事务失败 → 整体回滚，流程停留在 `pending_approval` 并记录错误。
- 注册更新：P1 用 `process_type='change'`，不直接改已批准注册单。
- 同一 party 在同一法人下重复注册 → 阻止；跨法人允许新建 relation。

### 6.4 资格认证（`process_type='qualification'`）

**触发**

- 注册批准后自动；
- 采购方手工发起；
- 到期前 N 天由调度任务自动发起再认证；
- 风险事件/绩效不达标触发的复评（人工确认后发起）。

**步骤**

1. 选择 scope：`category_id + org_id(+site)`；同一 scope 已有进行中流程 → 阻止重复发起。
2. 选择模板：按品类/国家匹配 `supplier_form_template` 的最新已发布版本。
3. 供应商应答（或采购代录）；可复用上一次应答预填。
4. 评审：
   - 评分型：按模板权重计算 `total_score`；
   - 淘汰项（P1）：命中即建议 `not_qualified`，人工覆盖必须记录原因；
   - 人工结论：`qualified / conditionally_qualified / not_qualified`。
5. 审批：`approval_policies(process_type='qualification')`。
6. 定稿（finalize）：
   - 写 `supplier_qualification`；
   - 同 scope 旧记录 `valid_to = 新 valid_from`，状态 `superseded`；
   - 新记录 `active`；
   - 流程 `completed`，`decision` 写入。
7. 到期：调度任务将 `active` 且 `valid_to <= today` 的记录置 `expired`；按配置自动创建再认证流程。

**守卫**

- `valid_from < valid_to`；同一 scope 有效期不重叠。
- `conditionally_qualified` 必须填写 `conditions`。
- 资格定稿后不可改分/改结论；修正走新流程或淘汰。
- 关系已停用 → 不允许新建资格（除非流程为“重启”子流程）。

### 6.5 首选供应商认定（`process_type='preferred'`）

**触发**

- 采购方在已合格供应商中手工发起；
- 资格定稿后由模板/控制参数建议发起（`auto_preferred_after_qualification`）；
- 绩效周期结果达标，人工确认后发起（P2）。

**状态链**

`draft → in_review → approved / rejected / cancelled`

**步骤**

1. 选择 `relation_id` 与 scope（`category_id + org_id(+site)`）。
2. 选择资格依据：必须存在同 scope、`decision in (qualified, conditionally_qualified)`、`status='active'`、且有效期覆盖本次首选有效期的 `supplier_qualification`。
3. 填写 `priority`（同 scope 排序，`0` = 默认位）、`valid_from / valid_to`、业务理由。
4. 审批：`approval_policies(process_type='preferred')`。
5. 定稿（单事务）：
   - 写 `supplier_preferred`，`status='active'`；
   - 若 `priority=0`，同 scope 旧默认位记录置 `superseded`（`superseded_by_id`）；
   - 流程 `completed`，`decision='preferred'`。
6. 到期：调度任务将 `valid_to <= today` 的 `active` 记录置 `expired`。

**规则**

- **允许多供应商并存**：同 scope 可有多条 `active` 首选（与 Ariba 一致）；`priority` 唯一。
- 唯一约束：`UNIQUE(category_id, org_id, COALESCE(site_id,0), priority) WHERE status='active'`；默认位 = 最小 `priority`（`0`）。
- 资格被淘汰/到期 → 级联把依据该资格的 `supplier_preferred` 置 `revoked`（`revoke_reason='qualification_lost'`），并写 `audit_logs.extra_data` 记录来源流程。
- 首选不改变 `vendor_account` 任何字段；它是独立投影，不是主数据属性。
- 关系 `status` 非 `active` 时不允许新建首选。

### 6.6 淘汰（`process_type='disqualification'`）

**触发**

- 绩效严重不达标、重大质量事故；
- 风险事件（合规、制裁、欺诈、财务异常）；
- 供应商主动申请退出某品类；
- 合规审计结论。

**状态链**

`draft → in_review → approved / rejected / cancelled`

**关键字段**

| 字段 | 说明 |
|---|---|
| `relation_id` | 被淘汰供应商（必填） |
| `category_id` / `org_id` | 淘汰 scope；`category_id` 为空表示全品类淘汰 |
| `target_qualification_id` | 被撤销的具体资格；全品类时可为空 |
| `reason_code` | `quality / compliance / risk / fraud / performance / supplier_exit / other` |
| `decision_note` | 证据说明（必填） |
| `effective_at` | 生效时点；默认审批通过即生效，可预约 |

**步骤**

1. 创建流程，指定 scope 与 `reason_code`，上传证据附件（复用附件服务）。
2. 可选临时阻断：`supplier_hold`（`hold_reason='disqualification_pending'`），立即阻断新单据，避免审批期间继续下单。
3. 通知供应商（P1；P0 仅内部通知 owner 与品类采购）。
4. 审批：`approval_policies(process_type='disqualification')`，淘汰为高风险动作，要求双人审批。
5. 生效事务（单事务）：
   - `target_qualification.status='revoked'`，写 `revoked_reason / revoked_at / revoked_by`；
   - 级联同 scope 的 `supplier_preferred` → `revoked`；
   - 若为全品类淘汰 → 经 `VendorRelationStatusService` 置 `party_relation.status='inactive'`（平台仅 `active/inactive` 两态，不新增 `suspended`；淘汰语义由本流程 `reason_code` 承载）；同时关闭 `active` hold 或在 hold 上标记来源；
   - 流程 `completed`，`decision='disqualified'`；
   - 写审计，含证据附件 id 与来源流程。
6. 拒绝：流程 `rejected`，解除第 2 步的临时 hold（仅解除由本流程创建的 hold）。

**规则**

- **淘汰不删数据**：资格置 `revoked` 保留历史，可追溯；不允许手动改回 `active`。
- 同一资格同一时刻只能有一条成功的淘汰流程；重复提交在审批前被守卫拦截。
- 冷却期：`control_parameters.requalification_cooldown_days`（默认 180）；冷却期内同 scope 不允许新建资格流程，除非 `override_reason` 并走双人审批。
- 淘汰不阻断已存在的 PO/合同履约，但阻断新建；存量单据由采购员按业务处理（必要时人工终止）。
- 解除淘汰只能通过「重新认证」：新资格流程引用淘汰流程，`parent_process_id` 指向它，并在审批中显式确认冷却期豁免。

### 6.7 停用与重启

**停用（不建流程，复用关系状态）**

- 动作：BO Action `deactivate_vendor`，作用于 `party_relation(role='vendor')`。
- 校验：至少一条理由；二次确认；可选审批（`approval_policies(scope='party_relation', action='deactivate')`）。
- 生效：`party_relation.status` → `inactive`（两态瞬时开关，沿用既有语义）。
- 级联：不撤销资格与首选（保留历史结论），门禁读取关系状态时直接阻断；`active` hold 保留。
- 提示（不阻断）：存在未结 PO、未到期合同、进行中流程时，返回告警清单要求确认。
- 审计：`audit_logs` 记录操作人、理由、影响单据数量。

**重启（`process_type='change'` + `change_type='reactivate'`）**

- 前置：关系 `status='inactive'`；无进行中的同类变更流程。
- 步骤：发起变更流程 → 复核关键信息（银行、税号、联系人）→ 审批 → 生效事务：
  - `party_relation.status='active'`；
  - 若同 scope 无 `active` 资格或资格已 `expired` → 自动创建 `qualification` 流程（`parent_process_id` 指向本变更流程）；
  - 流程 `completed`。
- 拒绝：关系保持 `inactive`。
- 若存在未解除的 `supplier_hold`，重启成功后仍保持阻断，需单独解除。

### 6.8 变更（`process_type='change'`）

**用途**：已注册供应商的信息与范围变更，不修改已定稿的注册/资格流程实例。

**`change_type` 与风险分级**

| `change_type` | 内容 | 风险 | 审批 |
|---|---|---|---|
| `contact` | 联系人、电话、邮箱 | 低 | 免审批，提交即生效 + 审计 |
| `address` | 地址、收货地址 | 低 | 免审批，提交即生效 + 审计 |
| `bank` | 银行账户 | 高 | 必须审批 + 双人 + 独立验证（P1）；不得与其他变更合并 |
| `tax` | 税号新增/失效 | 高 | 必须审批 + 重新查重 |
| `legal_name` | 法定名称 | 高 | 必须审批 + 保留更名历史 |
| `category_add` | 新增供应品类 | 中 | 审批后自动创建对应 `qualification` 流程 |
| `category_remove` | 移除供应品类 | 中 | 审批后对应资格置 `revoked`（`reason='scope_removed'`） |
| `reactivate` | 重启 | 高 | 见 §6.7 |

**状态链**

`draft → submitted → in_review → approved / rejected / cancelled`

低风险类型允许 `submitted → approved`（跳过 `in_review`），由 `change_type` 配置驱动。

**步骤**

1. 选择目标关系与 `change_type`，加载当前值作为基线（只读展示）。
2. 填写变更后值 + 理由 + 附件（如银行开户证明、更名批文）。
3. 提交；`tax` 类型触发查重，`legal_name` 类型校验名称非空且不与同租户其他 party 完全重名（重名允许但需备注）。
4. 审批（按 `change_type` 匹配 `approval_policies` 的 `change_type` 条件）。
5. 生效事务（单事务）：
   - 写目标字段（`party` / `party_relation` / `vendor_account` 按类型分派）；
   - `tax`：新增 `party_tax_registration` 行，旧行置失效日期，禁止原地改号；
   - `legal_name`：更新 `party` 名称，写审计 `extra_data` 保留旧名、批文附件、审批任务 id；
   - `category_add`：创建 `qualification` 流程；
   - `category_remove`：目标资格 `revoked`，级联首选 `revoked`；
   - 流程 `completed`。

**规则**

- 变更流程只写「差异」，不复制整份档案；空值表示不变更，清空需显式 `clear_fields`。
- 一单只允许一个 `change_type`；**银行变更禁止与其他字段合并提交**，必须独立一单、独立双人审批、独立验证，避免低风险字段借道高风险流程。
- 同一关系同一 `change_type` 同时只允许一条进行中流程。
- 变更不触发重新注册；法定主体实质变更（合并/分立）按新 party 重新注册，旧关系停用并记录 `merged_into_party_id`（P2）。

### 6.9 绩效评估（`supplier_performance_evaluation`）

**定位**：评价事实记录，不直接改资格；结论只作为「建议」，必须经人工/流程转化为资格或淘汰动作。

**状态链**

`draft → in_review → finalized`

- `finalized` 后不可改分；修正走新周期或补充评估（`parent_evaluation_id`）。

**步骤**

1. 选择关系与评估范围：`period_start / period_end` + `category_id`（空=全品类）+ 可选项目/合同引用。
2. 选择评分模型：`model_code`（权重与 KPI 定义放 `control_parameters` 或配置表，P2）。
3. 逐 KPI 打分：写 `supplier_performance_score`（`kpi_code / weight / raw_score / weighted_score / comment`）。
4. 计算 `total_score = Σ weighted_score`；`grade` 由分段映射（A/B/C/D）。
5. 复核（`in_review`）→ 定稿（`finalized`）。
6. 定稿后：若 `grade <= threshold`（控制参数）且品类有资格 → 生成「建议复评/淘汰」待办任务，**不自动执行**。

**规则**

- 权重合计必须 = 100（允许 ±0.01 误差）。
- 同一关系同一周期同一品类只允许一条 `finalized` 评估。
- 评估数据只读消费：寻源比价、合同续签页签展示历史得分；不得写回 `vendor_account`。

### 6.10 风险评估（`supplier_risk_assessment` / `supplier_risk_issue`）

**定位**：外部/内部风险尽调与问题闭环；P2 阶段，P0 只预留表与门禁读取位。

**状态链**

`draft → in_review → completed / cancelled`

**步骤**

1. 发起评估：选择关系、风险域（财务/合规/制裁/网络安全/ESG）、数据来源（人工、第三方报告、内部事件）。
2. 记录 `risk_level`（`low / medium / high / critical`）与 `exposure_amount`（可选）。
3. 对高风险项创建 `supplier_risk_issue`：`issue_type / severity / owner / due_date / action_plan`。
4. 问题闭环：`open → in_progress → resolved / accepted_risk`；超期由调度任务标记 `overdue` 并提醒。
5. 评估完成：`completed`；若 `risk_level in (high, critical)` → 生成建议动作（`hold` / 复评 / 淘汰），由人工确认后落对应对象。

**规则**

- 风险等级不直接阻断交易；阻断只能通过 `supplier_hold` 或淘汰流程，保证「一个阻断入口」。
- `critical` 可在评估未完成时先建 `supplier_hold`（`hold_reason='critical_risk'`），评估完成后再决定保留或解除。
- 第三方数据（如 Ariba 的 60 万+ 数据源）P0 不接入；表结构预留 `external_ref` 与 `source_type`。

### 6.11 门禁与外部消费（只读投影）

所有下游模块**只读投影，不读流程实例**，避免流程重构影响交易系统。

| 消费方 | 读取对象 | 判定 | 不通过时行为 |
|---|---|---|---|
| 请购 / PO 创建 | `party_relation.status` + `supplier_hold` | 关系 `active` 且无 `active` hold | 阻止选择该供应商 |
| 寻源邀请（`supplier_negotiation_supplier`） | `supplier_qualification`（按品类） | 存在覆盖品类的 `active` 资格 | 可选强控：`control_parameters.require_qualification_for_sourcing` |
| 合同创建 / 续签 | 资格 + 首选 + hold | 资格有效、无 hold | 阻止或仅告警（按合同类型配置） |
| 供应商主档页面 | 全部投影 | — | 只读展示当前结论与历史 |
| 报表 / 分析 | 全部投影 | — | 直连投影表，不联流程 |

**实现约束**

- 门禁封装为单一 `VendorEligibilityService.check(relation_id, category_id, org_id, purpose)`，返回 `{allowed, reasons[], qualification_id, preferred, holds[]}`，禁止各模块自行拼 SQL。
- `purpose` 枚举：`purchasing / sourcing / contracting / payment`；不同 purpose 的强控级别由控制参数决定。
- 门禁结果为只读快照，审计记录 `extra_data.gate_result`，便于事后追溯「当时为何允许」。

---

## 7. 业务规则与不变量

> 编号即实现与测试的断言清单；每条都能落成一条 `validation_expression`、DB 约束或服务守卫。

### 7.1 主数据边界

| 编号 | 不变量 | 落地方式 |
|---|---|---|
| R-01 | 供应商主档只能由 `registration` 流程批准事务创建；`import` 来源例外且必须标记 | 服务守卫 + `source` 校验 |
| R-02 | `party` 是唯一身份锚；任何流程/投影不得自建供应商身份表 | 表清单审查 |
| R-03 | 同一 `party + le_org_id` 只允许一条 `role='vendor'` 关系 | 现有唯一键 |
| R-04 | `vendor_account` 与 vendor 关系 1:1，不经流程不得单独创建 | 服务守卫 |
| R-05 | 主数据禁止物理删除；停用只改 `party_relation.status` | `deletion_policy=restrict` |

### 7.2 流程与结论

| 编号 | 不变量 | 落地方式 |
|---|---|---|
| R-06 | `process_type` 创建后不可变 | 字段只读 + 更新守卫 |
| R-07 | `decision` 只在终态写入一次，不可覆盖 | 更新守卫 + 审计 |
| R-08 | 结论类流程（qualification / preferred / disqualification）在 `completed` 前必须落对应投影，同一事务 | 事务内校验 |
| R-09 | 同一 scope 同一时刻只允许一条进行中的 qualification / preferred / disqualification（按 target） | 部分唯一索引或服务锁 |
| R-10 | `valid_from < valid_to`；同一资格 scope 的有效期区间不重叠 | SQLite：`BEGIN IMMEDIATE` 事务内重叠查询 + 部分唯一索引（§4.4 / §19 A-03） |
| R-11 | 资格必须引用一条 `completed` 的 qualification 流程作为来源 | `source_process_id` 非空约束 |
| R-12 | 首选必须引用同 scope、`active`、有效期覆盖的资格 | 服务守卫 |
| R-13 | 同 scope 至多一条 `priority=0` 的 `active` 首选（默认位） | 唯一索引 `(scope, priority) WHERE status='active'` |
| R-14 | 淘汰只能由 disqualification 流程触发；资格 `revoked` 后不可恢复为 `active` | 状态机 + 服务守卫 |
| R-15 | 淘汰级联撤销同 scope 首选；级联必须同事务 | 事务内更新 |
| R-16 | 重新认证受冷却期约束，豁免需双人审批并记录 | 控制参数 + 审批策略 |

### 7.3 表单与审批

| 编号 | 不变量 | 落地方式 |
|---|---|---|
| R-17 | 模板版本一旦被引用不可修改，只能发新版本 | `status=published` 后禁写 `schema_json` |
| R-18 | 应答提交后不可改；退回生成新 `revision_no`，历史保留 | 服务守卫 |
| R-19 | 提交前必须完整校验（必填、类型、条件显隐、附件） | 模板驱动校验器 |
| R-20 | 所有审批必须经 `approval_policies`，不得在流程内硬编码审批人 | 代码审查 + 守卫 |
| R-21 | 审批回调必须幂等：重复回调不得重复执行副作用 | `process.status` 终态短路 + 审计去重 |
| R-22 | 敏感字段（银行、税号、法定名称）变更必须留证据附件 | 表单必填 + 审批守卫 |

### 7.4 门禁与租户

| 编号 | 不变量 | 落地方式 |
|---|---|---|
| R-23 | 交易侧只读投影，不读流程实例，不写投影 | 依赖方向 + 代码审查 |
| R-24 | 唯一阻断入口：`supplier_hold`；唯一范围终止：淘汰流程 / 关系停用 | 门禁实现 |
| R-25 | 流程 `org_id` 必须是 `party_relation.le_org_id` 或其子集 | 创建守卫 |
| R-26 | 所有查询强制 `apply_tenant_scope`；跨租户数据不可见 | 平台中间件 |
| R-27 | 门禁判定结果必须写入审计快照，支持事后追溯 | `audit_logs.extra_data` |

---

## 8. 状态机与审批点

### 8.1 通用迁移定义（`MetaStateTransition`）

所有流程类型共用以下骨架，差异只在 `validation_expression` 与 `side_effects`。

> 实现真源：状态集合与迁移边写在 BO YAML 的 `states:` + `transitions:`（`action/from/to` 短式）+ `rules[type=state_transition]`；本节文字只做语义说明，执行侧用例由 `transition_conformance` 按声明生成（§20.4）。

```text
draft ──submit──▶ in_review ──approve──▶ approved ──(事务内执行)──▶ completed
  │                  │  ▲                 │
  │                  │  └──return─────────┘（仅 registration / change）
  │                  └──reject──▶ rejected
  └──cancel──▶ cancelled        approve 失败 ──▶ in_review（记录错误，可重试）
```

| 迁移 | Action | 守卫 | 副作用 |
|---|---|---|---|
| `draft → in_review` | `submit` | 表单完整、必填附件齐、查重通过 | 生成审批任务、通知审批人 |
| `in_review → in_progress` | `return` | 填写退回意见 | 通知供应商/提交人、`revision_no+1` |
| `in_review → approved` | `approve` | 审批人合法、无未决评审 | 执行生效事务（见各流程） |
| `in_review → rejected` | `reject` | 填写拒绝意见 | 通知发起人、不产生任何主数据 |
| `draft/in_review → cancelled` | `cancel` | 仅发起人/管理员 | 释放临时 hold、关闭待办 |
| `approved → completed` | 系统 | 生效事务成功 | 写投影、审计、通知 |

**状态命名映射**（YAML 中按类型细化，语义一致）

| process_type | 中间态命名 | 终态 |
|---|---|---|
| `request` | `submitted` | `completed`（转注册）/ `rejected` |
| `registration` | `invited / in_progress / submitted / in_review` | `approved` / `rejected` |
| `qualification` | `in_progress / in_review` | `completed`（含 `decision`）/ `rejected` |
| `preferred` | `in_review` | `completed` / `rejected` |
| `disqualification` | `in_review` | `completed` / `rejected` |
| `change` | `submitted / in_review` | `completed` / `rejected` |

### 8.2 审批点矩阵

| process_type | action | 审批策略 scope 匹配键 | 是否必须 | 备注 |
|---|---|---|---|---|
| `request` | `approve` | `process_type` + `category_id` | 必须 | 可配置为免审批（自助入口不推荐） |
| `registration` | `approve` | `process_type` + `country_code` | 必须 | 银行/税号变更重新触发 |
| `qualification` | `approve` | `process_type` + `category_id` + `org_id` | 必须 | 评分型可两级 |
| `preferred` | `approve` | `process_type` + `category_id` | 必须 | 高价值品类可加签 |
| `disqualification` | `approve` | `process_type` | 必须 | **双人审批**（单阶段 `approve_mode='all'`，审批人池=2） |
| `change` | `approve` | `process_type` + `change_type` | 按类型 | 低风险类型可 `not_required` |
| `party_relation` | `deactivate` | — | 可选 | 停用动作，非流程 |

### 8.3 幂等与重试

- 审批回调以 `(process_id, action, approval_task_id)` 去重；终态流程收到重复回调直接返回成功，不重复执行。
- 生效事务失败 → 流程回退 `in_review`，`error_log` 写审计；同一次审批允许重试，但重试必须携带同一 `approval_task_id`。
- 调度任务（到期、冷却期、超期提醒）以 `(job_code, target_id, run_date)` 幂等。

---

### 8.4 BO Action 清单

> 所有动作经 BO Action 暴露，前端不直改 `status`；每个动作一个权限码。

| Action | 适用 `process_type` | 迁移 | 关键入参 | 守卫 | 副作用 |
|---|---|---|---|---|---|
| `create_process` | 全部 | — → `draft` | type、relation/party、category、org、template | 类型合法；scope 无冲突；关系状态允许 | 取号、绑定模板（版本在应答时锁定，§19 A-08）、写审计 |
| `submit` | request/registration/qualification/preferred/disqualification/change | `draft → in_review`（registration 为 `submitted`） | 应答 id、意见 | 表单完整；查重通过；必填附件齐 | 生成审批任务、通知审批人 |
| `return_for_revision` | registration/change | `in_review → in_progress` | 退回意见、退回项 | 意见非空 | `revision_no+1`、通知供应商、保留历史答案 |
| `approve` | 全部 | `in_review → approved` | 审批意见 | 审批人合法；无未决评审；双人审批满足 | 执行生效事务；成功转 `completed`，失败回退并记审计 |
| `reject` | 全部 | `in_review → rejected` | 拒绝理由 | 理由非空 | 通知发起人；不产生主数据/投影 |
| `cancel` | 全部 | `draft/in_review → cancelled` | 取消理由 | 发起人/管理员；无已生效副作用 | 释放本流程创建的 hold、关闭待办 |
| `deactivate_vendor` | —（`party_relation`） | `active → inactive` | 关系 id、理由 | 二次确认；可选审批 | 改 `party_relation.status`、审计、通知 |
| `reactivate_vendor` | change(`reactivate`) | 走变更流程 | 关系 id、复核项 | 关系为 `inactive`；无未决变更 | 恢复 `active`；必要时自动建资格流程 |
| `release_hold` | —（`supplier_hold`，P1） | `active → released` | hold id、解除理由、附件 | 解除人有权；若来源于淘汰流程需指向审批 | 恢复门禁、审计、通知 |
| `finalize_evaluation` | —（绩效，P2） | `in_review → finalized` | 评估 id | 权重合计 100±0.01；KPI 全填 | 计算总分/等级、写审计、生成建议任务 |
| `complete_assessment` | —（风险，P2） | `in_review → completed` | 评估 id、结论 | 高风险必须有行动计划 | 写审计；生成 hold/复评/淘汰建议 |

**约束**

- Action 名称与 `MetaStateTransition` 一一对应；新增动作必须同时补权限码与 `ui_view_config` 按钮。
- 任何 Action 的副作用失败 → 整个 Action 回滚，状态不前进；错误写入 `audit_logs.extra_data.error`。
- `approve` 是唯一允许写投影的动作；其他动作不得直接写 `supplier_qualification / supplier_preferred / supplier_hold`。

## 9. 权限与角色

### 9.1 角色定义

| 角色 | 定位 | 典型职责 |
|---|---|---|
| `supplier_admin` | 供应商管理专员 | 发起注册/资格/首选/淘汰，维护模板 |
| `category_manager` | 品类经理 | 品类资格与首选的业务负责人，参与审批 |
| `buyer` | 采购员 | 查看投影、在采购/寻源中选择供应商 |
| `quality_engineer` | 质量工程师 | 资格评分、绩效评估（P2） |
| `risk_compliance` | 合规/风控 | 风险尽调、淘汰发起（P2 强化） |
| `approver` | 审批人 | 由 `approval_policies` 指派，不直接建单 |
| `viewer` | 只读 | 报表与查询 |
| `supplier_contact` | 外部联系人（P1 门户） | 填写注册/资格问卷、查看自身状态 |
| `system` | 调度/集成 | 到期、自动化任务，无 UI 权限 |

### 9.2 权限矩阵

> 权限码遵循平台双段式：`对象:动作`。`supplier_lifecycle_process` 的动作型权限与数据范围由 `permission_gate` + `apply_tenant_scope` 共同约束。

| 能力 | supplier_admin | category_manager | buyer | quality_engineer | risk_compliance | approver | viewer |
|---|---|---|---|---|---|---|---|
| 流程查看 `supplier_lifecycle_process:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 发起请求/注册 `:create` | ✓ | — | — | — | — | — | — |
| 编辑草稿 `:update` | ✓ | 仅本人品类 | — | 资格评分 | — | — | — |
| 提交 `:submit` | ✓ | ✓ | — | ✓ | ✓ | — | — |
| 审批 `:approve` | — | ✓ | — | — | ✓（淘汰） | ✓ | — |
| 取消 `:cancel` | ✓ | 本人品类 | — | — | — | — | — |
| 资格查看 `supplier_qualification:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 首选维护 `supplier_preferred:manage` | ✓ | ✓ | — | — | — | — | — |
| 阻断查看 `supplier_hold:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 阻断创建/解除 `supplier_hold:manage` | ✓ | — | — | ✓（质量） | ✓（风险） | — | — |
| 模板维护 `supplier_form_template:manage` | ✓ | — | — | — | — | — | — |
| 停用关系 `party_relation:deactivate` | ✓ | — | — | — | — | — | — |

**规则**

- 数据范围：`category_manager` / `buyer` 默认只能看本人负责品类与组织；跨品类需显式授权。
- 外部联系人只能访问 `supplier_process_participant` 关联的流程与自己的应答，禁止列表全量查询。
- 管理员直通，但所有越权操作（如强制解除淘汰）仍写审计。
- 字段级：银行账号、税号在列表中脱敏，详情页按权限显示；脱敏规则复用平台字段脱敏能力。

---

## 10. 配置清单（全部走元数据）

### 10.1 枚举与子类型（均为 YAML 声明，不另建表）

**子类型**（`process_type`）：不建 `supplier_process_type_defs`，使用平台类型注册表 `type_definitions`（`scope_bo='supplier_lifecycle_process'`），由 `supplier_lifecycle_process.yaml` 的 `seeds.types` 唯一维护；每行绑定 `seeds.numbering` 中的一个序号。

| `seeds.types.code` | `name` | `numbering` |
|---|---|---|
| `request` | 供应商引入申请 | `SR` |
| `registration` | 供应商注册 | `RG` |
| `qualification` | 资格认定/复评 | `QL` |
| `preferred` | 首选认定 | `PF` |
| `disqualification` | 淘汰 | `DQ` |
| `change` | 变更/重激活 | `CH` |

**枚举值域**（状态、结论、原因、变更类型）：一律写对应字段的 `enum_values`（含 `category / is_initial / color`），这是唯一真源；禁止在 `type_definitions` 或迁移里再存一份枚举。

| 字段 | 值域 |
|---|---|
| `process.status` | draft / invited / in_progress / submitted / in_review / approved / rejected / completed / cancelled / expired |
| `process.decision` | none / registered / qualified / conditionally_qualified / not_qualified / preferred / disqualified / approved / rejected |
| `process.change_type` | contact / address / bank / tax / legal_name / category_add / category_remove / reactivate |
| `process.reason_code` | quality / compliance / risk / fraud / performance / supplier_exit / other |
| `qualification.status` | active / expired / revoked / superseded |
| `preferred.status` | active / expired / revoked / superseded |
| `hold.status` | active / released |
| `hold.reason_code` | quality / compliance / risk / disqualification_pending / payment / other（P1） |

### 10.2 `number_sequences`

序号不是独立配置对象：在 BO YAML 的 `seeds.numbering` 声明（`code / pattern / reset`），由 `seeds.types[].numbering` 绑定到子类型；`document.numbering` 声明 `no_field / date_field / type_table / type_field`（与 `document.number_field` 同块，禁止在顶层再写一份 `numbering`）。

| 前缀 | 对象 | 示例 |
|---|---|---|
| `SR` | request | SR-2026-000001 |
| `RG` | registration | RG-2026-000001 |
| `QL` | qualification | QL-2026-000001 |
| `PF` | preferred | PF-2026-000001 |
| `DQ` | disqualification | DQ-2026-000001 |
| `CH` | change | CH-2026-000001 |
| `EV` | performance（P2） | EV-2026-000001 |
| `RA` | risk（P2） | RA-2026-000001 |

### 10.3 `approval_policies`

| scope | action | 匹配条件 | 审批人来源 | 完成模式（平台实际字段） |
|---|---|---|---|---|
| `supplier_lifecycle_process` | `approve` | `process_type='request'` | 品类经理 + 采购负责人 | `approve_mode='any'`，`stage_no=1` |
| `supplier_lifecycle_process` | `approve` | `process_type='registration'` | 供应商管理员 + 财务（银行/税号） | 单阶段 `approve_mode='all'`（池=2）；池>2 用 `routing_json={"quorum":{"required":2}}` |
| `supplier_lifecycle_process` | `approve` | `process_type='qualification'` | 品类经理 + 质量 | `approve_mode='any'`，`stage_no=1` |
| `supplier_lifecycle_process` | `approve` | `process_type='preferred'` | 品类总监 | `approve_mode='any'`，`stage_no=1` |
| `supplier_lifecycle_process` | `approve` | `process_type='disqualification'` | 采购负责人 + 合规 | 单阶段 `approve_mode='all'`（池=2，即两人会签） |
| `supplier_lifecycle_process` | `approve` | `process_type='change'` + `change_type in (bank,tax,legal_name,reactivate)` | 财务 + 供应商管理员 | 单阶段 `approve_mode='all'`（池=2）；跨角色各 1 票用 `stage_no=1/2` 串行 |
| `party_relation` | `deactivate` | — | 采购负责人 | `approve_mode='any'`，1 人 |

> 上表是 `approval_policies` 的**数据行**（运行期配置，管理后台维护）；条件里的 `process_type` 由 `document_type_id` 解析为 `type_definitions.code`，不新增文本列（§20.7）。

> **平台能力已核实（2026-12-04 代码核对，非假设）**：同一 `stage_no` 的多条 `approval_policy_steps` 聚合成**一个**审批任务，候选池内每人一条 `task_participations` 流水，因此**并行审批原生支持**；完成模式 = `approve_mode`（`any/all`；`serial` 为预留枚举但按 `any` 处理）+ `routing_json.quorum.required`（N 中 M，达标即将其余 pending 置 `skipped`，见 `TC-PART-014`）；`stage_no` 递进实现串行阶段。逐人决策落在 `task_participations.outcome`（含 `decided_by` / `on_behalf_of`），effect 任务禁止提交人代投票（SoD）。
>
> **明确不支持**：① 按步骤/角色「各需 1 票」的 AND-of-OR（quorum 只按人数计，不校验角色覆盖）；② 可配置 `reject_policy`（当前任一拒绝即终止）；③ 投票权重/百分比；④ 审批策略管理 UI 未暴露 quorum，需直接写 `routing_json`。
>
> 因此基线固定为「单阶段 + 池=2 + `all`」；跨角色会签若要求每角色至少 1 票，用 `stage_no` 串行（平台已支持），不新增引擎能力。

### 10.4 `control_parameters`

| key | 默认 | 说明 |
|---|---|---|
| `supplier.allow_self_request` | false | 是否允许供应商自助提交请求 |
| `supplier.allow_open_ended_qualification` | false | 是否允许资格无到期日 |
| `supplier.qualification_validity_months` | 24 | 资格默认有效期 |
| `supplier.requalification_lead_days` | 60 | 到期前提前发起再认证 |
| `supplier.requalification_cooldown_days` | 180 | 淘汰后重新认证冷却期 |
| `supplier.require_qualification_for_sourcing` | false | 寻源邀请是否强控资格 |
| `supplier.require_qualification_for_contracting` | true | 合同是否强控资格 |
| `supplier.auto_preferred_after_qualification` | false | 资格后是否自动建首选流程 |
| `supplier.performance_review_threshold` | C | 触发复评建议的等级阈值（P2） |
| `supplier.registration_invite_valid_days` | 14 | 注册邀请有效期 |

> 上表是 `seeds.control_parameters` 的默认定义（写入 `control_parameter_defs`）；取值由管理后台维护，代码不写常量。

### 10.5 `ui_view_config`

- 列表：`MetaResourcePage.vue`，列 = 编号 / 类型 / 供应商 / 品类 / 组织 / 状态 / 决策 / 负责人 / 截止；标记 = 超期、待我审批、退回。
- 队列：我的待办（owner）、我的审批、即将到期资格、冷却期中。
- 阶段条：按 `process_type` 配置阶段节点，状态值映射复用 `MetaStateTransition`。
- 详情：`DetailPage.vue` + `detail.facets` 分区——基本 / 表单应答 / 参与方 / 审批历史 / 结论与有效期 / 相关投影 / 审计。
- 供应商主档详情新增只读分区「供应商资质与首选」，直连投影表，不新建页面。

### 10.6 调度作业（scheduler）

| job_code | 频率 | 动作 |
|---|---|---|
| `supplier.qualification.expire` | 每日 | `active` 且 `valid_to <= today` → `expired` |
| `supplier.preferred.expire` | 每日 | 同上 |
| `supplier.qualification.requalify` | 每日 | 到期前 N 天自动建 qualification 流程（`source='system'`） |
| `supplier.registration.invite_expire` | 每日 | 超期未填写 → `expired`，允许重发 |
| `supplier.hold.overdue_notify` | 每日 | 超期未解除 hold 提醒（P1） |
| `supplier.risk_issue.overdue` | 每日 | 问题超期标记 `overdue`（P2） |

---

## 11. 平台能力复用矩阵

| 能力 | 复用对象/机制 | 不新建 |
|---|---|---|
| 主数据身份 | `party` / `party_relation` / `vendor_account` | 供应商主档、供应商站点表 |
| 状态机 | `MetaStateTransition`（BO Action + 声明式迁移） | 通用 BPM 引擎、自定义状态表 |
| 审批 | `approval_policies` + `tasks` + `task_events` | 自建审批表 |
| 编号 | `number_sequences` | 自建序列表 |
| 审计 | `audit_logs`（含 `extra_data`） | 自建操作日志表 |
| 附件 | `attachment_service` | 自建文件表 |
| 模板配置 | `control_parameters` / `type_definitions` | 硬编码常量 |
| 列表/详情 | `MetaResourcePage.vue` / `DetailPage.vue` + `ui_view_config` | 新页面框架 |
| 权限 | `permission_gate` + `apply_tenant_scope` | 自定义鉴权 |
| 导入导出 | `import_export_service` | 自建导入 |
| 通知 | 平台通知/任务提醒 | 自建消息表 |
| 调度 | 现有 scheduler / job registry | 自建定时器 |

**形态判定**：`supplier_lifecycle_process` 用 YAML schema + 服务层；结论投影用 YAML + 只读列表；模板/应答用 YAML + 自定义校验器；门禁用单一服务类。

---

## 12. 上下游集成

### 12.1 寻源（`supplier_negotiation`）

| 场景 | 读取 | 行为 |
|---|---|---|
| 邀请供应商 | `supplier_qualification`（品类/组织） | 无有效资格时：默认告警可选，`require_qualification_for_sourcing=true` 时硬阻断 |
| 邀请供应商 | `party_relation.status` | 非 `active` 一律不可选 |
| 报价页签 | `supplier_performance_evaluation`（P2） | 只读展示历史绩效，辅助比价 |
| 授标后 | — | 不写生命周期对象；若中标供应商无资格，提示发起资格流程 |

**不改造 `supplier_negotiation` 表结构**；资格约束只在邀请动作的服务守卫中实现。

### 12.2 采购订单 / 合同

| 场景 | 读取 | 行为 |
|---|---|---|
| PO 选择供应商 | `VendorEligibilityService.check(purpose='purchasing')` | 关系非 `active` 或存在 `active` hold → 阻止 |
| 合同创建/续签 | `check(purpose='contracting')` | 无有效资格 → 按 `require_qualification_for_contracting` 阻断或告警 |
| 付款 | 银行信息来自 `supplier_bank_account`（P1；`vendor_account` 不含财务字段） | 银行变更必须经 `change(change_type='bank')` 审批后才生效 |

### 12.3 供应商门户（P1）

- 复用现有登录体系，`supplier_contact` 绑定 `party` + `user`。
- 只暴露：自己的流程、自己的应答、自己的资格结论与有效期；不暴露内部评分明细与他供应商数据。
- 邀请令牌一次性、有有效期；过期需重新邀请。

### 12.4 导入与 ERP

- 历史供应商导入 → 直接建 `party / party_relation / vendor_account`，`source='import'`，并生成一条 `registration` 流程记录（`status='completed'`、`decision='registered'`、`decision_note='imported'`）以满足 R-01 的可追溯性。
- 导入不自动生成资格；未导入资格的供应商走「无资格」门禁策略。
- 导出复用 `import_export_service`，只导出投影与流程头，不导出答案明细（PII 控制）。

### 12.5 通知

| 事件 | 接收人 |
|---|---|
| 流程提交/退回 | owner、supplier_contact |
| 待审批 | 审批人 |
| 资格即将到期 | owner、品类经理 |
| 资格到期/被撤销 | owner、品类经理、采购员 |
| 淘汰生效 | owner、品类经理、合规、受影响采购员 |
| hold 创建/解除 | 采购员、品类经理 |

---

## 13. 分阶段与验收

### 13.1 阶段划分

| 阶段 | 范围 | 退出标准 |
|---|---|---|
| **P0** | 请求、注册、资格、基础变更（联系人/地址）、停用、只读门禁、到期调度、审计 | 注册能建主档、资格能定稿并驱动门禁、全链路审计可查 |
| **P1** | 首选认定、淘汰、`supplier_hold`、高风险变更（银行/税号/名称）、品类增删、供应商门户 | 淘汰能撤销资格并级联首选；hold 可阻断 PO；门户可完成注册与资格填写 |
| **P2** | 绩效评估、风险评估与问题闭环 | 绩效/风险可产出建议动作 |
| **P3** | 跨租户网络身份（ANID 类）、供应商站点（site）、第三方风险数据源、Ariba Network 式协作 | 需业务确认后再立项 |

### 13.2 验收用例

| 编号 | Given | When | Then |
|---|---|---|---|
| A-01 | 无该供应商主档 | 注册流程审批通过 | 单事务创建 `party` + `party_relation` + `vendor_account`，流程 `approved` |
| A-02 | 同 party 同法人已有 vendor 关系 | 再次提交注册 | 提交前被查重拦截，提示走变更/新增品类 |
| A-03 | 请求流程 | 审批拒绝 | 不产生任何主数据，请求保留可复制 |
| A-04 | 同 scope 已有 active 资格 | 新资格定稿 | 旧记录 `superseded` 且 `valid_to=新 valid_from`，新记录 `active` |
| A-05 | 同 scope 存在有效期重叠 | 提交新资格 | 校验失败，返回冲突区间 |
| A-06 | 资格 active + 首选 active | 淘汰流程审批通过 | 资格 `revoked`、首选 `revoked`，写审计与来源流程 |
| A-07 | 淘汰生效未满冷却期 | 发起新资格 | 被拦截，需 `override_reason` + 双人审批 |
| A-08 | 关系 active 但存在 active hold | 创建 PO | 选择供应商时被阻断，返回 hold 原因 |
| A-09 | `require_qualification_for_contracting=true` 且无资格 | 创建合同 | 阻断并提示发起资格流程 |
| A-10 | 已注册供应商 | 变更联系人 / 变更银行 | 联系人免审批直接生效；银行进入审批，未批不生效 |
| A-11 | 关系 `inactive` | 新建资格流程 | 被拦截；重启必须走 `change(reactivate)` |
| A-12 | 已 `completed` 流程 | 审批回调重复到达 | 返回成功但不重复执行副作用，审计仅一条 |

### 13.3 非功能要求

- 门禁接口 P95 < 50ms（单供应商单品类），失败开放或失败关闭由 `purpose` 控制参数决定。
- 所有生效事务必须在单事务内完成「流程状态 + 投影 + 审计」。
- 流程列表默认过滤本租户 + 本组织；跨组织查询需显式权限。

---

## 14. 开放问题

| 编号 | 问题 | 影响 | 建议 |
|---|---|---|---|
| Q1 | `org_id` 与 `le_org_id` 的映射关系：是否所有采购组织都等于法人？ | 资格 scope、数据权限 | **建议不强制 1:1**：保留 N:M，新增 `org_legal_entity_map(org_id, legal_entity_id, is_primary, valid_from/to)`；门禁按交易 org 解析 LE 集合并与 `party_relation.le_org_id` 求交。仅「单法人/单国家/无跨 LE 采购」时可先按 1:1 运行（映射表仍建）。依据见 `research-supplier-org-approval-2026-12-04.md` §1 |
| Q2 | 是否需要供应商站点（site）粒度？ | 跨 BU 采购/收货/付款差异 | P3；当前用 `org_id` 近似 |
| Q3 | 银行账户是否需要独立对象与验证流水？ | 变更流程复杂度 | **已裁定（§19 A-09）**：`vendor_account` 能力边界明确无财务字段；P1 建 `supplier_bank_account` + 附件证据，P0 银行仅存活于应答且不参与付款/门禁 |
| Q4 | `party` 是否已有名称历史表？ | 法定名称变更留痕 | 若无，P0 用 `audit_logs.extra_data` 承载旧值 |
| Q5 | 审批策略是否支持并行会签 / `all` / `any` / quorum？ | 淘汰、银行变更双人审批 | **已确认平台原生支持**（2026-12-04 代码核对）：同阶段多审批人并行（一个任务 + 多条 `task_participations`）、`approve_mode=any/all`、`routing_json.quorum.required`（N 中 M，`TC-PART-014`）、`stage_no` 串行阶段，逐人留痕。P0 基线「并行 `all` + 固定 2 人池」零改造可落地。剩余缺口：无「每角色各 1 票」的 AND-of-OR、无 `reject_policy` 配置、quorum 未进管理 UI；跨角色会签用串行阶段表达。依据见同名研究 §2.1 |
| Q6 | 外部供应商自助注册的身份验证方式（邮箱/短信/企业认证）？ | 防刷与合规 | P1 前确认 |
| Q7 | 绩效评分模型配置放 `control_parameters` 还是独立配置表？ | P2 建模 | 指标少时用 JSON 参数，超 10 个 KPI 再拆表 |
| Q8 | 第三方风险数据源（制裁名单、工商、财务）采购与否？ | P2/P3 风险评估 | 业务决策，禁止用模拟数据 |
| Q9 | 淘汰是否需要通知供应商及申诉流程？ | 合规与供应商关系 | P1 确认；P0 仅内部 |
| Q10 | 资格是否允许「临时资格」（短有效期、限制金额）？ | 新供应商试供 | 可用 `conditionally_qualified` + `conditions` 承载，暂不新增字段 |

---

## 15. 错误码与校验反馈

### 15.1 统一错误信封

```json
{
  "code": "SUP-3001",
  "message": "资格有效期与现有资格重叠",
  "field_errors": [{"field": "valid_from", "message": "与 QL-2026-000012 的 2026-01-01~2026-12-31 重叠"}],
  "context": {"conflict_id": 123, "scope": "category_id=8,org_id=2"}
}
```

### 15.2 错误码清单

| 错误码 | 场景 | 触发点 | 用户提示 |
|---|---|---|---|
| `SUP-1001` | 同 party + 法人已有 vendor 关系 | 注册提交 | 该供应商已存在，请走变更或新增品类 |
| `SUP-1002` | 关系不存在或 `role != vendor` | 全部流程创建 | 供应商关系无效 |
| `SUP-1003` | 关系非 `active` | 流程创建/首选/资格 | 供应商已停用，请先重启 |
| `SUP-1004` | 主档只能由注册批准创建 | 手工建主档 | 不允许直接创建供应商主档 |
| `SUP-2001` | 模板不存在或未发布 | 创建流程 | 表单模板不可用 |
| `SUP-2002` | 必填项缺失/类型错误 | 提交 | 定位到具体字段 |
| `SUP-2003` | 必传附件缺失 | 提交 | 银行/税号/名称变更需上传证明材料 |
| `SUP-2004` | 应答已提交后尝试修改 | 编辑答案 | 已提交内容不可修改，请使用退回修订 |
| `SUP-2005` | 模板已被引用后修改结构 | 模板编辑 | 已发布模板不可改，请发新版本 |
| `SUP-3001` | 同 scope 有效期重叠 | 资格定稿 | 返回冲突资格与区间 |
| `SUP-3002` | 无覆盖 scope 的有效资格 | 首选提交/寻源邀请 | 请先完成该品类资格认证 |
| `SUP-3003` | 同 scope 已存在 default 首选 | 首选定稿 | 请先取消原默认首选 |
| `SUP-3004` | 淘汰后冷却期未过 | 资格创建 | 冷却期至 YYYY-MM-DD；豁免需说明并加签 |
| `SUP-3005` | 同 scope 已有进行中流程 | 流程创建 | 存在进行中流程，请先完成或取消 |
| `SUP-3006` | 资格已 `revoked` 仍尝试恢复 | 资格更新 | 淘汰不可逆，请重新认证 |
| `SUP-4001` | 审批人不在策略范围 | 审批 | 无审批权限 |
| `SUP-4002` | 双人审批未满足 | 淘汰/高风险变更 | 需至少 2 名审批人通过 |
| `SUP-4003` | 终态流程重复回调 | 审批回调 | 幂等返回成功，不重复执行 |
| `SUP-4004` | 生效事务失败 | 审批执行 | 返回失败原因，流程回退待重试 |
| `SUP-5001` | 存在 active hold | PO/合同/寻源门禁 | 供应商处于阻断状态，原因：… |
| `SUP-5002` | 资格强控未通过 | 合同/寻源门禁 | 该品类无有效资格，需先认证 |
| `SUP-9001` | 审计写入失败 | 任意写操作 | 操作失败（审计不可用时不放行） |

### 15.3 校验分层

| 层 | 内容 | 失败表现 |
|---|---|---|
| 前端 | 必填、格式、条件显隐 | 字段级红字，不发请求 |
| 服务层 | 业务不变量 R-01…R-27 | 上述错误码，事务回滚 |
| DB | 唯一键、排他约束、非空 | 兜底，转译为 `SUP-3xxx` |
| 调度 | 到期、冷却期、超期 | 写入作业日志，不阻断用户操作 |

## 16. 数据迁移与兼容

### 16.1 兼容原则

- **零改动现有表**：`party` / `party_relation` / `vendor_account` 不加列、不改语义；生命周期全部新增表。
- 门禁默认关闭或仅告警：`require_qualification_for_*` 初始 `false`，先影子运行再收紧。
- 存量 PO / 合同 / 寻源不受影响；门禁只作用于新建与编辑动作。

### 16.2 存量供应商回填

| 步骤 | 动作 | 幂等键 |
|---|---|---|
| 1 | 为每个 `party_relation(role='vendor')` 生成一条 `registration` 流程记录，`status='completed'`、`decision='registered'`、`source='import'`、`decision_note='backfill'` | `(relation_id, process_type='registration', source='import')` |
| 2 | 回填历史资格（如有台账）→ `supplier_qualification`，`source_process_id` 指向步骤 1 记录，`status='active'` 或按到期日置 `expired` | `(relation_id, category_id, org_id, valid_from)` |
| 3 | 回填历史首选（如有）→ `supplier_preferred` | `(relation_id, category_id, org_id, valid_from)` |
| 4 | 无法核实有效期的资格一律置 `expired`，不做推测 | — |

### 16.3 影子运行与切换

1. **影子期**（建议 2 周）：门禁只记录 `gate_result` 到审计，不阻断；每日输出差异报表（本应阻断的单据清单）。
2. 业务确认差异清单后，按 `purpose` 分批打开强控：先 `contracting`，再 `sourcing`，最后 `purchasing`。
3. 任何阶段可通过控制参数一键回到告警模式；投影数据不删除。

### 16.4 回滚

- 新增表可整体停用（不注册 schema / 关闭菜单权限），现有业务无感。
- 已写入投影保留；回滚后重新启用时以投影为真源，不重放流程。
- 禁止在回滚时物理删除审计与投影（R-05）。

## 17. 测试落点

### 17.1 测试入口

```powershell
python d:\filework\test.py --single meta/tests/test_supplier_lifecycle.py
python d:\filework\test.py --file meta/tests/test_supplier_lifecycle.py
```

禁止 `pytest` 直调（铁律 L1）。

### 17.2 用例映射

| 验收编号 | 测试类型 | 断言重点 |
|---|---|---|
| A-01 / A-03 | 集成 | 审批事务内主档创建/不创建；流程终态 |
| A-02 | 集成 | 查重守卫与错误码 `SUP-1001` |
| A-04 / A-05 | 单元 + DB | 投影 supersede；有效期排他约束 `SUP-3001` |
| A-06 / A-07 | 集成 | 淘汰级联撤销；冷却期 `SUP-3004` |
| A-08 / A-09 | 集成 | `VendorEligibilityService` 返回原因与 `SUP-5001/5002` |
| A-10 | 集成 | 低风险免审批 / 高风险未批不生效 |
| A-11 | 集成 | 停用后创建拦截；`reactivate` 恢复 |
| A-12 | 单元 | 重复回调幂等，仅一条副作用审计 |

### 17.3 必测不变量

- R-09 并发唯一：两个请求同时提交同 scope → 仅一个成功。
- R-10 区间排他：边界相接（`valid_to = 新 valid_from`）应通过，重叠 1 天应失败。
- R-21 幂等：`approve` 回调重放 3 次，投影与审计各 1 条。
- R-26 租户隔离：跨租户查询返回空，不泄露计数。

### 17.4 测试数据

- 使用工厂函数创建 `party → party_relation(vendor) → vendor_account`，禁止依赖生产数据。
- 每个用例自建独立租户/组织，避免共享状态；清理用事务回滚或独立 schema。

## 18. 依据与变更记录

### 18.1 依据

- 本目录 `research-supplier-lifecycle-ariba-2026-12-03.md`（Ariba SLP 事实与启示）
- 本目录 `research-supplier-lifecycle-fusion-2026-12-03.md`（Oracle Fusion 对照）
- `spec-supplier-sourcing-object-model-2026-11-20.md`（单聚合根 + 类型枚举 + 结论落字段范式）
- `meta/schemas/vendor_account.yaml`（party → party_relation → vendor_account 三层与能力边界）
- `spec-procurement-task-object-model-2026-10-31.md`（任务/审批/审计复用约定）
- `AGENTS.md` §7–§8（服务层数据访问约定、平台分层 L0–L5）

### 18.2 设计取舍摘要

| 取舍 | 选择 | 被否方案 | 理由 |
|---|---|---|---|
| 流程建模 | 单表 + `process_type` | 每类流程一张表 | 共享表单/审批/任务/审计，表数量可控；与寻源单聚合根范式一致 |
| 资格结论 | 独立投影 + 有效期排他 | 资格字段挂在关系上 | 多品类/多组织矩阵无法用单字段表达；历史与再认证需要版本 |
| 淘汰 | 独立流程 + 资格 `revoked` | 直接改关系状态 | 淘汰需审批、证据、级联首选与冷却期；关系状态只表达整体停用 |
| 阻断 | `supplier_hold` 单一入口 | 各模块自建冻结字段 | 避免多份阻断真相 |
| 注册前数据 | 只落表单应答 | 先建草稿主档 | 防止未审核供应商进入主数据与交易选择 |
| 身份 | 复用 `party` | 新建 supplier 主档 | 与客户侧对称，避免重复身份 |

### 18.3 竞品交叉验证结论（2026-12-03）

> 依据本目录 5 份研究稿的合并对标：`research-supplier-lifecycle-benchmark-2026-12-03.md`（覆盖 Ariba、Fusion、Coupa、Ivalua、S/4HANA、Workday、JAGGAER、GEP、Zycus）。

**被 9 家共同印证的 6 条设计**

| 设计 | 支撑产品 |
|---|---|
| 主档只存稳定事实，流程与结论分层存放 | Ariba（SLP 项目与主档分离）、Fusion（注册单与主档分离）、Ivalua（Golden Record）、Workday |
| 先请求/注册、后建档，查重嵌入审批 | Ariba、Fusion、Coupa（SIM）、Ivalua（SMDM） |
| 资格必须带 scope + 有效期 + 来源 | Ariba（qualification matrix）、Fusion（SQM）、Coupa、JAGGAER、Zycus |
| 首选是独立认定结论，不是主档布尔位 | Ariba（Preferred Supplier）、Fusion、Ivalua；反例 Coupa 用属性简化 |
| 交易阻断收敛为单一可分层机制 | Coupa `On Hold`、Ivalua Block、Zycus iRisk PO 阻断、S/4 采购冻结 |
| 绩效/风险形成处置闭环，不回写主档 | Ariba、Fusion、GEP、Zycus（SCAR/iPerform） |

**4 条分歧的裁定**

| 分歧 | 各方做法 | 本 spec 裁定 |
|---|---|---|
| 银行变更 | Ivalua/SAP 视为高风险独立数据域；GEP 双审、JAGGAER 验真、Zycus KYC | 保留 `change(change_type='bank')`，但升级为高风险：独立一单、双人审批、独立验证，禁止合并提交（§6.8） |
| 首选供应商 | Ariba/Fusion/Ivalua 独立认定；Coupa 为主档属性 | 独立认定流程 + `supplier_preferred` 投影，拒绝主档标志位（§6.5） |
| 交易阻断 | Coupa/Ivalua/Zycus 有独立阻断；Workday 用状态 | 独立 `supplier_hold`，补 scope 与 effect 维度（§4.6、§6.11） |
| 站点粒度 | Oracle 为 site + BU；S/4 为采购组织；Coupa SIM Sites | P0 不建 `supplier_site`，按 relation + category + org 处理，`site_id` 仅预留不参与门禁（§14 Q2） |

**本轮回写**

- S1：统一 §0 与 §6.6 的淘汰规则（全品类淘汰不再要求引用单一资格）。
- S2：银行变更升级为最高风险子类型（§6.8）。
- S3：资格补 `evidence_ref`、`next_review_at`；`block_reason` 不落资格，统一由 `supplier_hold` 承载，避免第二份阻断真相。

### 18.4 CHANGELOG

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-04 | v0.7 | 元数据模型审视：新增 §20（五条元模型约束、对象声明清单、字段/状态/守卫/编号/审批/视图的 YAML 落点、四道门禁、TC-MD-001…008）；修正 §10.1（枚举→`enum_values`、子类型→`seeds.types`/`type_definitions`）、A-12（删 `supplier_process_type_defs`） |
| 2026-12-04 | v0.6 | SSOT 审视：新增 §19（14 条裁定 + 表/迁移/服务落点/守卫/测试编号）；修正 `is_default`→`priority`、参与人去掉 approver、模板版本单真源、银行独立对象、`suspended`→`inactive`、SQLite 排他实现口径、hold 提前到 P1 |
| 2026-12-04 | v0.5 | 代码核对平台审批能力：确认并行 / `all` / `any` / `routing_json.quorum` / `stage_no` 串行均原生支持；§10.3 改为实际字段，§14 Q5 撤销「不支持则降级」兜底 |
| 2026-12-04 | v0.4 | Q1/Q5 决策建议：org→LE 保留 N:M、审批用 all+固定 2 人基线；新增 `research-supplier-org-approval-2026-12-04.md` |
| 2026-12-03 | v0.3 | 合并 9 家竞品对标：统一淘汰规则、银行变更加严、资格补证据/复核字段、新增 §18.3 交叉验证 |
| 2026-12-03 | v0.2 | 补 §4.7 绩效对象、§4.8 风险对象、§8.4 BO Action 清单、§15 错误码、§16 迁移与兼容、§17 测试落点 |
| 2026-12-03 | v0.1 | 初稿：对象模型、关系、流程、规则、状态机、权限、配置、集成、阶段与验收 |

---

## 19. SSOT 裁定与实现落点（v0.6）

> 本节对前文的冲突表述作出裁定，**裁定优先**；未冲突部分保持不变。目标：同一事实只存一处、其余全部可派生/可重放。

### 19.1 三条硬约束

| # | 约束 | 含义 | 违反后果 |
|---|---|---|---|
| E1 | 事件真源不可变 | 流程、应答、审批任务是「发生过什么」的唯一记录；终态后禁止改写 | 审计不可信、结论无法重放 |
| E2 | 投影单写入口 | L4 投影（qualification / preferred / hold）只允许投影服务在 `approve` 生效事务内写；CRUD/脚本/其他服务禁止直写 | 门禁读到互相矛盾的结论 |
| E3 | 缓存可重建 | `approval_status`、`expired`、总分、加权分等缓存列必须能从 E1 重算，并由对账作业纠偏 | 缓存与真源漂移且无人发现 |

### 19.2 SSOT 裁定表

| 编号 | 对象 / 字段 | 冲突 | 唯一真源 | 派生 / 缓存 | 修正动作 |
|---|---|---|---|---|---|
| A-01 | `process.decision` vs 投影 `status/decision` | 两处都表达「已通过」 | 流程终态 + `decision` 是**该次流程的事件**，只写一次 | 投影是「当前生效结论」，带 `source_process_id`，可由终态流程重放 | 投影加 `source_process_id NOT NULL`；禁止投影回写 `decision` |
| A-02 | `process.approval_status` vs `tasks` | 审批状态双写 | `tasks` + `task_participations` + `inputs.policy_snapshot`（平台口径：单据 `approval_status` 只是缓存，见 `meta/services/document_approval_gate.py`） | `process.approval_status` 仅由审批回调单写 | 业务守卫/门禁**禁止**读 `approval_status`；加对账测试 |
| A-03 | `qualification.status` vs 有效期 | `expired` 与 `valid_to` 重复 | `revoked_at / revoked_by / valid_from / valid_to` | `status` 为查询缓存，恒等式：`active ⟺ revoked_at IS NULL AND valid_to > today`；`expired ⟺ revoked_at IS NULL AND valid_to <= today`；`revoked/superseded` 为事件态 | 仅 `finalize / revoke / expire` 三个写点；每日对账修正漂移；API 禁改 `status` |
| A-04 | 流程有效期 vs 投影有效期 | 两处有效期 | `process.valid_from/to` = **申请值（输入）**；投影 `valid_from/to` = **生效值（输出）** | finalize 事务内逐字段复制并断言相等 | 禁止任何其他来源写投影有效期 |
| A-05 | `process.category_id/org_id` vs 投影 scope vs `relation.le_org_id` | scope 三处表达 | 法人归属 = `party_relation.le_org_id`；`process.org_id` 是采购组织，必须经 `org_legal_entity_map` 解析后包含 `le_org_id` | 投影 scope = finalize 时从流程复制 | finalize 断言 scope 相等；禁止从 relation 反推 `org_id` |
| A-06 | `supplier_process_participant` vs `tasks` 审批人 | 参与人表出现审批人 | 业务参与人 = participant（supplier_contact/owner/reviewer/observer）；审批人 = `tasks`/`task_participations` | 参与人仅用于通知/问卷归属 | 删除 `role='approver'`；候选池只由 `approval_policies` + 取人器决定 |
| A-07 | `priority` vs `is_default` | 两种排序表达 | `priority`（`0` = 默认位） | 默认供应商 = 同 scope `active` 的最小 `priority`（唯一） | 删除 `is_default`；唯一索引 `(scope, priority) WHERE status='active'` |
| A-08 | `process.template_version_id` vs `response.template_version_id` | 模板版本两处 | `supplier_form_response.template_version_id`（提交即锁定）；模板版本行发布后不可变 | 流程不存版本列 | 删除 process 列；答案按 `question_code` 存值 |
| A-09 | 银行 / 税号 | 应答、`vendor_account`、无银行对象 | 税号 = `party_tax_registration`；银行 = `supplier_bank_account`（P1） | 应答中的银行/税号仅是**证据**，不参与付款/门禁 | `vendor_account` 不写财务字段；P0 银行仅存活于应答且标注「未生效」 |
| A-10 | 总分 / 加权分 | 原始分与总分双存 | `supplier_form_answer.score`、`supplier_performance_score.raw_score + weight` | `total_score / weighted_score` 为 finalize 一次写入的快照缓存，不可编辑，可 `recompute` | 字段标注 cache；提供重算命令与对账测试 |
| A-11 | `party_relation.status` 写入方 | 停用/淘汰/重启三处写 | `party_relation.status`（仅 `active/inactive`，平台既有值域） | 淘汰语义由流程 `reason_code` 承载 | 唯一写入口 `VendorRelationStatusService`；不新增 `suspended`；其他服务禁止 UPDATE |
| A-12 | `process_no` 生成 | 代码拼前缀、自建类型表 vs 平台类型注册表 | `type_definitions`（`scope_bo='supplier_lifecycle_process'`，`seeds.types` 6 行，`number_sequence_id` 绑定 `number_sequences`） | `create_process` 按 `document_type_id` 解析序号取号 | 不建 `supplier_process_type_defs`；`process_type` 是 `type_definitions.code` 的业务别名，唯一存储列 `document_type_id`（§20.6） |
| A-13 | 阻断（hold） | 资格表残留阻断字段、hold 阶段错位 | `supplier_hold`（P1）唯一阻断真源 | 淘汰待审期间用流程状态阻断新建资格 | 资格不存阻断字段；A-08 验收移入 P1 |
| A-14 | 审计 | 通用 CRUD 审计与业务事件双记 | `audit_logs` 的**业务事件**（一次生效一条，带 `source_process_id`） | 流程表 `audit_aspect` 只记录字段变更 | 投影 YAML 不挂通用 audit；投影服务显式写业务审计 |

### 19.3 表、列与迁移（SQLite，新迁移从 `v448` 起）

| 迁移 | 表 | 阶段 | 要点 |
|---|---|---|---|
| `v448__supplier_lifecycle_core.py` | `supplier_lifecycle_process`、`supplier_process_participant` | P0 | 不建类型表；`process_type` 落 `document_type_id` → `type_definitions`（`seeds.types` 生成 6 行） |
| `v449__supplier_form_engine.py` | `supplier_form_template`、`_version`、`supplier_form_response`、`supplier_form_answer` | P0 | 版本发布后不可变 |
| `v450__supplier_qualification_projection.py` | `supplier_qualification` | P0 | 投影 + 区间索引 + 同起点唯一 |
| `v451__org_legal_entity_map.py` | `org_legal_entity_map` | P0 | Q1 的 N:M 映射 |
| `v452__supplier_preferred_hold.py` | `supplier_preferred`、`supplier_hold` | P1 | 排序唯一、解除留痕 |
| `v453__supplier_bank_account.py` | `supplier_bank_account` | P1 | 银行唯一真源 |
| `v454__supplier_performance_risk.py` | 绩效 / 风险 4 表 | P2 | 原始分为真源 |

**核心列（只列设计决策相关，审计列沿用平台惯例 `created_by/at`、`updated_by/at`、`tenant_id`）**

```text
supplier_lifecycle_process
  id, tenant_id, process_no,
  document_type_id,                     -- = process_type，FK type_definitions（§20.6）
  status,
  subject_party_id, relation_id, vendor_account_id,
  category_id, org_id, site_id, change_type,
  parent_process_id, source, owner_user_id, reason,
  decision, decision_note, conditions,
  valid_from, valid_to,
  approval_status,                      -- 缓存（A-02）
  submitted_at, decided_at, closed_at, error_log
  UNIQUE(tenant_id, process_no)
  部分唯一：(tenant_id, relation_id, document_type_id, COALESCE(change_type,''),
             category_id, COALESCE(org_id,0), COALESCE(site_id,0))
            WHERE status NOT IN ('completed','rejected','cancelled')   -- R-09
  索引：(tenant_id, status, process_type)、(tenant_id, relation_id, created_at)

supplier_process_participant
  id, tenant_id, process_id, party_id, user_id,
  role CHECK IN ('supplier_contact','reviewer','owner','observer'),   -- A-06
  is_primary, notified_at
  UNIQUE(process_id, party_id, role)

supplier_form_template_version
  id, template_id, version_no, schema_json, scoring_mode, status,
  published_at, published_by
  UNIQUE(template_id, version_no)      -- schema_json 发布后不可 UPDATE（服务守卫）

supplier_form_response
  id, tenant_id, response_no, process_id, template_version_id,   -- 唯一版本真源（A-08）
  status, revision_no, total_score,      -- total_score 缓存（A-10）
  submitted_at, accepted_at
  UNIQUE(tenant_id, response_no)
  索引：(process_id, status)

supplier_form_answer
  id, response_id, question_code, answer_text, answer_number,
  answer_date, answer_json, attachment_id, score, is_knockout
  UNIQUE(response_id, question_code)

supplier_qualification
  id, tenant_id, qualification_no, relation_id, vendor_account_id,
  category_id, org_id, site_id,
  decision, score, conditions, evidence_ref,
  valid_from, valid_to, status, next_review_at,
  source_process_id NOT NULL, revoked_by_process_id,
  revoked_at, revoked_reason, superseded_by_id
  UNIQUE(tenant_id, qualification_no)
  部分唯一：(tenant_id, relation_id, category_id, org_id, COALESCE(site_id,0), valid_from)
            WHERE status IN ('active','expired')
  索引：(tenant_id, relation_id, category_id, org_id, site_id, valid_from)

supplier_preferred
  id, tenant_id, preferred_no, relation_id, vendor_account_id,
  category_id, org_id, site_id, priority,          -- 唯一排序真源（A-07）
  status, valid_from, valid_to, source_process_id,
  basis_qualification_id, criteria_snapshot, superseded_by_id
  UNIQUE(category_id, org_id, COALESCE(site_id,0), priority) WHERE status='active'

supplier_bank_account
  id, tenant_id, relation_id, bank_name, branch_name,
  account_name, account_no, currency_code, country_code,
  is_primary, status, evidence_attachment_id,
  source_process_id, verified_at, verified_by
  UNIQUE(relation_id, account_no) WHERE status='active'
  部分唯一：UNIQUE(relation_id) WHERE is_primary=1 AND status='active'
```

**约定**：BO YAML 是字段/枚举/索引/状态/类型/编号的唯一真源，迁移只负责「建新表 + YAML 不可表达项（CHECK、复杂约束、回填）」，不得引入 YAML 中不存在的列或第二套枚举；每张新表完成后必须 `sync_schema --diff` 无 `table_missing/column_missing`、`declaration_gate` 0 ERROR、`meta/schemas/.drift_report.json` 无差异（§20.10）。

### 19.4 服务落点与写入矩阵

| 文件（建议） | 职责 | 唯一可写表 |
|---|---|---|
| `meta/services/supplier_lifecycle_service.py` | 创建、提交、退回、取消、状态守门；**不写投影** | `supplier_lifecycle_process`、`supplier_process_participant` |
| `meta/services/supplier_lifecycle_guard_interceptor.py` | BO Action 守卫（沿用 `supplier_negotiation_guard_interceptor` 模式）：scope 冲突、in-flight 唯一、冷却期、关系状态 | 无（只读） |
| `meta/services/supplier_form_service.py` | 模板发布/版本锁定、应答完整性校验、答案落库、总分快照 | `supplier_form_template*`、`_response`、`_answer` |
| `meta/services/supplier_qualification_projection_service.py` | `approve` 生效事务：写/替换投影、区间校验、级联 supersede/revoke、写业务审计 | `supplier_qualification`、`supplier_preferred`、`supplier_hold` |
| `meta/services/supplier_registration_service.py` | 注册批准事务：创建 `party` / `party_relation` / `vendor_account` / `party_address` / `party_tax_registration` / `supplier_bank_account`(P1) | L0–L2 主数据（仅此入口） |
| `meta/services/vendor_relation_status_service.py` | `deactivate` / `change(reactivate)` / 全品类淘汰的唯一写入口 | `party_relation.status` |
| `meta/services/supplier_eligibility_service.py` | 只读门禁：QUALIFICATION / PREFERRED / HOLD / RELATION 四段判定（§12） | 无（只读） |
| `meta/jobs/supplier_lifecycle_jobs.py` | 到期、复核提醒、自动再认证、缓存对账 | 投影状态列（同投影服务） |

**写入矩阵（谁能写什么）**

| 表 | 服务 | 禁止 |
|---|---|---|
| 流程/应答/答案 | lifecycle / form service | 通用 CRUD、脚本 |
| 投影 3 表 | 仅 projection service（`approve` 事务内） | 通用 CRUD、job 直改（除 `expire` 走投影服务方法） |
| `party_relation.status` | 仅 `VendorRelationStatusService` | 其他服务 UPDATE、前端直改 |
| 主数据（party/relation/vendor_account/地址/税号/银行） | 仅 `supplier_registration_service`（+ 既有主数据维护界面） | 生命周期流程直接改字段 |
| `tasks` / `approval_*` | 平台审批服务 | 本域自建审批表 |

### 19.5 状态机守卫清单

| Action | 守卫（全部只读 E1 真源） | 副作用（同一事务） |
|---|---|---|
| `create_process` | `process_type` ∈ 类型表；scope 合法；`relation.status='active'`（注册除外）；无 in-flight 同 scope 流程（R-09）；冷却期（qualification） | 取号、写流程、写参与人 |
| `submit` | 应答 `submitted` 且必填完整；附件齐；注册查重（同 party + 同 `le_org_id`）；`change_type` 必填 | 建审批任务（`ApprovalTaskService`）、通知 |
| `return_for_revision` | 退回意见非空；仅 registration/change | `revision_no+1`、通知 |
| `approve` | 审批人合法（`task_participations`）；quorum 达标；无未决评审 | **唯一**允许调投影服务的入口 |
| `reject` | 理由非空 | 关闭待办、通知；不产生主数据/投影 |
| `cancel` | 发起人/管理员；无已生效副作用 | 释放本流程创建的 hold、关任务 |
| `deactivate_vendor` | 二次确认；无未决变更 | `VendorRelationStatusService` → `inactive` |
| `reactivate_vendor` | `relation.status='inactive'`；无未决变更；走 `change(reactivate)` 审批 | 恢复 `active`；必要时建资格流程 |

### 19.6 审批接线（零改造复用）

| 项 | 落法 |
|---|---|
| 对象声明 | BO YAML 的 `approval:` 块（`table`、`title_prefix`、`id_key`、`decision_actions`、`approve_permission`），由 `approval_meta_loader` 读取 |
| 任务创建 | 复用 `ApprovalTaskService.create_task`：`doc_ref_type='supplier_lifecycle_process'`，`doc_ref_id=process.id`，在途判重 |
| 策略匹配 | `approval_policies`：`process_type` + `category_id` / `org_id` / `country_code` / `change_type` 作为条件字段 |
| 会签/并行 | P0：单阶段 `approve_mode='all'` + 固定 2 人池（注册/淘汰）；多角色 → `stage_no` 串行 |
| quorum | `routing_json.quorum.required`（N 中 M）；缺口（无 AND-of-OR、无 `reject_policy`、quorum 无管理 UI）按 §14 Q5 处理 |
| 回调幂等 | `(process_id, action, approval_task_id)` 去重；终态重复回调返回成功、不重复副作用（A-01/A-14） |

### 19.7 错误码增量（补入 §15）

| 码 | 触发 |
|---|---|
| `SUPPLIER_SCOPE_CONFLICT` | 同 scope 已有 in-flight 流程（R-09） |
| `SUPPLIER_QUALIFICATION_OVERLAP` | 有效期区间重叠（返回冲突区间） |
| `SUPPLIER_RELATION_INACTIVE` | 关系非 `active` 却新建资格/首选 |
| `SUPPLIER_TEMPLATE_VERSION_LOCKED` | 试图修改已发布模板版本 |
| `SUPPLIER_PROJECTION_READONLY` | 任何对投影表的 CRUD 写请求 |
| `SUPPLIER_BANK_NOT_EFFECTIVE` | P0 试图用未生效银行数据付款 |
| `SUPPLIER_REQUALIFICATION_COOLDOWN` | 冷却期内新建资格且无豁免 |

### 19.8 测试用例编号（落 `meta/tests/service/`）

| 编号 | 断言 | 覆盖裁定 |
|---|---|---|
| TC-SL-001 | 同 scope 第二个 in-flight 流程创建被拒（返回 `SUPPLIER_SCOPE_CONFLICT`） | R-09 |
| TC-SL-002 | 并发两个同 scope finalize：`BEGIN IMMEDIATE` 下仅 1 个成功 | A-03 |
| TC-SL-003 | 区间重叠拒绝；边界相接（`valid_to == new_from`）允许 | A-03 |
| TC-SL-004 | finalize 后投影 scope/有效期与流程逐字段相等 | A-04 / A-05 |
| TC-SL-005 | `completed` 后重复 approve 回调：副作用 1 次、审计 1 条 | A-01 / A-14 |
| TC-SL-006 | `approval_status` 与 `tasks` 终态一致（对账），且业务守卫不读该列 | A-02 |
| TC-SL-007 | 到期作业：`valid_to <= today` → `expired`；再跑幂等 | A-03 |
| TC-SL-008 | 通用 CRUD 写投影返回 `SUPPLIER_PROJECTION_READONLY`（403） | E2 |
| TC-SL-009 | participant 不接受 `role='approver'` | A-06 |
| TC-SL-010 | preferred 同 scope 同 priority 拒绝；默认位 = 最小 priority | A-07 |
| TC-SL-011 | 已发布模板版本 UPDATE 被拒；应答锁定版本；process 无版本列 | A-08 |
| TC-SL-012 | 注册批准只写 `supplier_bank_account`，`vendor_account` 无银行字段；P0 银行不生效 | A-09 |
| TC-SL-013 | 全品类淘汰：资格 `revoked` + 首选 `revoked` + relation `inactive`（单事务） | A-11 |
| TC-SL-014 | `reactivate` 必须走 change 流程；直接改 `party_relation.status` 被拒 | A-11 |
| TC-SL-015 | 6 类流程编号前缀互不相同，且并发取号不重 | A-12 |
| TC-SL-016 | 租户隔离：跨租户读不到流程/投影 | 平台守卫 |

### 19.9 阶段与验收修订

- **P0**：流程、参与人、表单引擎、资格投影、`org_legal_entity_map`、注册、基础变更、停用、只读门禁、到期与对账作业。
- **P1**：首选、淘汰、`supplier_hold`、`supplier_bank_account`、高风险变更、门户。
- **P2**：绩效、风险。
- 原 A-08（hold 阻断 PO）验收从 P0 移入 P1；其余验收编号不变。

### 19.10 实施顺序（PR 切分）

1. **PR-1 结构**：7 个 P0 BO YAML + `org_legal_entity_map` 映射表 + `v448`–`v451` + `seeds.types`/`seeds.numbering`/`seeds.permissions` + 四道门禁（§20.10）。
2. **PR-2 流程与表单**：lifecycle / form service + guard interceptor + BO Actions + TC-SL-001/009/011。
3. **PR-3 投影与生效**：projection service + registration service + relation status service + TC-SL-002/003/004/005/012/013/014。
4. **PR-4 审批接线**：`approval:` 元数据 + 策略种子（管理后台建，不写死业务数据）+ TC-SL-006。
5. **PR-5 门禁与作业**：eligibility service + expiry/reconciliation jobs + TC-SL-007/008/015/016。

---

## 20. 元数据模型驱动落点（v0.7）

> 本节只回答「怎么声明」：把 §4 / §8 / §10 / §19 的对象结论落成 BO YAML，并给出元模型门禁。与 §19 冲突处**以本节为准**（仅声明方式，SSOT 裁定不变）。

### 20.1 五条元模型硬约束

| # | 约束 | 落地做法 | 反例 |
|---|---|---|---|
| M1 | **YAML 唯一真源** | 字段、`enum_values`、`indexes`、`states/transitions/rules`、`guards`、`seeds`、`document.numbering`、`ui_view_config` 先写 YAML，迁移随后 | 先在迁移写列，再补 YAML |
| M2 | **未知键 fail-closed** | 只用 `declaration_schema` 白名单键（`seeds/defaults/computed/validations/guards/action_runtime/approval/document/states/transitions/rules/indexes/ui_view_config/state_field_policies/...`）；`declaration_gate` 0 ERROR | 自造 `business_check:`、根级 `ui:` |
| M3 | **声明优先于代码** | 不可变→`state_field_policies`；状态边→`transitions/rules`；值域→`enum_values`；唯一/重叠→`indexes`；权限→`seeds.permissions` + `action_ref` | 每个动作写一个 interceptor |
| M4 | **一条事实一个声明点** | 索引只写 `indexes`；枚举只写 `enum_values`；子类型只写 `seeds.types`；编号只写 `document.numbering`（不再写顶层 `numbering`） | YAML 与迁移各写一份索引/枚举 |
| M5 | **生成物不手写** | 新对象用 `python -m meta.tools.scaffold_bo --id <bo_id>` 起骨架；迁移列集与 YAML 对齐后由 `sync_schema --diff` 复核 | 手写只存在于迁移的列 |

### 20.2 对象声明清单

| # | YAML（`meta/schemas/`） | `semantics.category` | 表 | 阶段 | 必须声明块 |
|---|---|---|---|---|---|
| 1 | `supplier_lifecycle_process.yaml` | `business_document` | `supplier_lifecycle_process` | P0 | `document`（`number_field/state_field`）· `states` · `transitions` · `rules` · `guards` · `seeds.types`(6) · `seeds.numbering`(6) · `seeds.permissions` · `approval` · `audit` · `indexes` · `state_field_policies` · `ui_view_config` |
| 2 | `supplier_process_participant.yaml` | `business_object` | `supplier_process_participant` | P0 | fields · `indexes`（`process_id+party_id+role` 唯一）· `ui_view_config` |
| 3 | `supplier_form_template.yaml` | `business_config` | `supplier_form_template` | P0 | fields · `indexes`（`template_code` 唯一）· `ui_view_config.skip_auto_menu` |
| 4 | `supplier_form_template_version.yaml` | `business_config` | `supplier_form_template_version` | P0 | `indexes`（`template_id+version_no` 唯一）· `deletion_policy: restrict` |
| 5 | `supplier_form_response.yaml` | `business_document` | `supplier_form_response` | P0 | `document` · `states` · `transitions` · `rules` · `indexes`（`process_id+status`）· `ui_view_config` |
| 6 | `supplier_form_answer.yaml` | `business_object` | `supplier_form_answer` | P0 | `indexes`（`response_id+question_code` 唯一）；**不声明** `document` |
| 7 | `supplier_qualification.yaml` | `business_object` | `supplier_qualification` | P0 | `enum_values` · `indexes`（区间/同起点，`type: partial`）· 只读 `ui_view_config`；**无 `transitions`**（服务写） |
| 8 | `supplier_preferred.yaml` | `business_object` | `supplier_preferred` | P1 | `indexes`（`priority` 部分唯一）· 只读 `ui_view_config`；**无 `transitions`** |
| 9 | `supplier_hold.yaml` | `business_object` | `supplier_hold` | P1 | `states`（`active/released`）+ `transitions`（`release_hold`）· `indexes`（在途唯一） |
| 10 | `supplier_bank_account.yaml` | `business_object` | `supplier_bank_account` | P1 | `indexes`（同 relation 同账号部分唯一）· `ui_view_config` |
| 11–14 | 绩效 / 风险 4 个 YAML | `business_object` | `supplier_performance_*` / `supplier_risk_*` | P2 | `indexes` · `ui_view_config`；评分子表不建议再拆独立列表页 |

**规则**：不声明 `transitions` 的对象 = 只能由投影服务写入，UI 只读；这是一条需要写进 YAML 注释的例外，不得用「页面禁止编辑」代替服务端约束。

### 20.3 字段级元数据映射

| 设计字段 | YAML 写法 | 说明 |
|---|---|---|
| 技术主键 / 外键 | `id` / `relation_id`（`integer`） | FK 用 `association`/`ui.relation`，不写字符串外键 |
| 枚举状态 | `type: enum` + `enum_values[{code,name,category,is_initial,color}]` | `category` 驱动状态机与列表配色；不在迁移写第二份 CHECK |
| 金额 / 比例 | `type: decimal` + 精度 | 禁止 `float`；加权分同 |
| 日期 / 时间 | `date` / `datetime` | 有效期用 `date`，时间戳用 `datetime` |
| 长文本 / JSON | `text` / `schema_json` 存 `text` | `schema_json` 只做结构校验，不做查询列 |
| 默认值 | `defaults:` | `status=draft`、`revision_no=0`、`source=internal` |
| 状态相关必填/只读 | `state_field_policies:` | 例：`draft` 可编辑；`submitted` 后 `scope/valid_*/change_type` 只读 |
| 派生/缓存列 | `readonly: true` + 注释写入方 | `approval_status`（tasks 为真源）、`total_score`（finalize 快照） |
| 租户列 | 平台统一注入 | YAML 不重复声明 `tenant_id` 业务语义 |

**四条禁令**：① 枚举不在迁移另写 CHECK；② `required` 只用于全生命周期必填，状态相关必填放 `state_field_policies`；③ 不新增存储列表达「可派生值」（`process_type` 文本、`expired`、scope 名称）；④ 不用 `computed` 实现状态派生。

### 20.4 状态机声明

- `states:` 声明全量联合（13 个值），`category` 标 `initial/active/terminal`；`draft` 为 `is_initial`。
- `transitions:` 用 `action/from/to` 短式：`submit / approve / reject / cancel / expire / complete / withdraw`；`rules[type=state_transition]` 补 `action_ref`（双段式权限）、`ui_hints`、`triggers`。
- **类型差异不复制第二套状态机**：用 `from_states` + 守卫参数表达（如 `preferred` 不允许 `in_progress`），状态集合保持一份。
- `in_review` 只由审批回调进入；`approved → completed` 是系统动作（`action_runtime` / `target_state`），不暴露前端按钮。
- 一致性门禁：`python -m meta.tools.transition_conformance --object supplier_lifecycle_process` 必须 0 差异；`supplier_qualification` / `supplier_preferred` 断言「无 transitions」。

### 20.5 守卫声明

| 位置 | 用途 | 示例 |
|---|---|---|
| `guards:` | 对象级不变量 | `supplier_scope_required`（qualification 必须有 relation+category） |
| `states[].guards` | 进入状态的前置 | `completed` 前必须存在对应投影 |
| `transitions[].guard` | 动作级前置 | `submit` 前 `reason/change_type` 非空 |

- **优先复用注册表**：`field_non_empty`、`state_field_immutability`、`record_state_is_draft`、`no_open_downstream`、`reason_code_scope_code_unique`；禁止在 YAML 写 `if process_type == ...` 的分支。
- **必须 Python 的只剩跨表/跨行判定**：区间重叠（`BEGIN IMMEDIATE`）、全品类淘汰级联、hold 阻断、投影只读。它们集中在一个 `supplier_lifecycle_guards.py` 注册，不在多个 interceptor 里散落。
- **fail-closed**：`validate_guard_references` 启动/CI 报未知 guard 时失败，不静默跳过。
- **守卫不读缓存列**：审批判定读 `tasks/task_participations`，不读 `approval_status`（A-02）。

### 20.6 类型、编号与子类型（A-12 / §19.3 修正）

```yaml
semantics:
  category: business_document
document:
  number_field: process_no
  state_field: status
  numbering:
    no_field: process_no
    date_field: created_at
    type_table: type_definitions
    type_field: document_type_id
seeds:
  numbering:
    - {code: SR, name: 供应商引入, pattern: "SR-{YYYY}-{SEQ:6}", date_field: created_at}
    - {code: RG, name: 供应商注册, pattern: "RG-{YYYY}-{SEQ:6}", date_field: created_at}
    # QL / PF / DQ / CH 同形
  types:
    - {level: header, code: request,        name: 供应商引入申请, numbering: SR}
    - {level: header, code: registration,   name: 供应商注册,     numbering: RG}
    - {level: header, code: qualification,  name: 资格认定,       numbering: QL}
    - {level: header, code: preferred,      name: 首选认定,       numbering: PF}
    - {level: header, code: disqualification, name: 淘汰,         numbering: DQ}
    - {level: header, code: change,         name: 变更/重激活,    numbering: CH}
```

- 平台对「同表多类型」的原生能力 = `type_definitions`（`scope_bo` + `seeds.types` + 每行 `number_sequence_id`）；**不新建 `supplier_process_type_defs`**。
- 表只存 `document_type_id`（FK）；`process_type` 是 `type_definitions.code` 的业务别名。服务启动时缓存 `code→id`，正文/守卫/报表按 code 表述，不另存文本列。
- 断言：`scope_bo='supplier_lifecycle_process'` 恰好 6 行、`number_sequence_id` 非空且互异；迁移不手写类型 INSERT，由 seed 生成（TC-MD-004）。
- 有效期「是否允许空 `valid_to`」等策略走 `seeds.control_parameters` 定义 + 管理后台取值，不写代码常量。

### 20.7 审批声明

- BO YAML 的 `approval:` 块只声明任务集成（`table/title_prefix/decision_actions/id_key/approve_permission/context_object`），**不写审批人逻辑**。
- §10.3 的 6 条策略是运行期数据行（`approval_policies` + steps），条件用 `document_type_id` 解析出的类型 code；由管理后台/种子维护，代码不按类型分支。
- `approval_status` 字段标 `readonly: true` 并注明「缓存，真源 `tasks`」；不放进 `computed`/`validations`。
- 审批回调 → `completed` 的副作用幂等键 = `process_id + decision`，重复回调只执行一次（A-01/A-14）。

### 20.8 defaults / computed / validations 边界

| 机制 | 可用 | 不可用 |
|---|---|---|
| `defaults` | `status=draft`、`revision_no=0`、`source=internal` | 给 `decided_at` 等结果字段设默认 |
| `validations` | 单字段 `required` / 枚举 / 长度 | 跨行重叠、跨表存在性（放守卫/服务） |
| `computed` | 单表数值直算（count/sum） | 加权总分、否决项（finalize 写快照后 `recompute`） |
| `state_field_policies` | 状态×字段只读/必填矩阵 | 用它替代服务端事务校验 |

### 20.9 视图、动作与权限

- `ui_view_config` 三态 `list/form/detail` 必须同时 renderable；投影对象 `form.renderable: true`（只读表单也要能打开）。
- 列表列只能来自持久化字段；`process_type` 文本、scope 名称等派生值通过显示解析，不新增存储列。
- 动作按钮由 `rules[].ui_hints` + `ui_actions` 驱动；权限码 `action_ref = supplier_lifecycle_process:submit` 形式，并在 `seeds.permissions` 声明。
- 配置对象（template / version）设 `skip_auto_menu: true`；`vendor_account` 等 1:1 对象只在详情 facet 展示，不单开列表页。
- 禁止 YAML 根级 `ui:`（非法键）；共享样式不进 `ui`，避免同名对象互相覆盖。

### 20.10 建表与四道门禁（每个 PR 固定执行）

1. **声明**：`python -m meta.tools.scaffold_bo --id supplier_xxx` → 填 fields / states / transitions / seeds / ui。
2. **建表**：迁移 `v448`–`v454` 只写 YAML 列集 + CHECK/回填；索引按 YAML `indexes` 定义创建（`type: partial + condition` 已验证可用），禁止两处定义不一致。
3. **差异**：`python -m meta.tools.sync_schema --diff`（新表首次创建后必须无 `column_missing/type_mismatch`）→ `--dry-run` → `--execute`。
4. **声明门禁**：`python -m meta.tools.declaration_gate` 0 ERROR；`python -m meta.tools.lint_metamodel` 无未知键。
5. **状态门禁**：`python -m meta.tools.transition_conformance --object <bo_id>` 0 差异。
6. **漂移门禁**：`meta/schemas/.drift_report.json` 为空；新增对象开启 `METADATA_CONTRACT=enforce`，`.declaration_baseline.json` 只许缩小。
7. **迁移编号**：维持 `v448`–`v454`，`v448` 不再含类型表；种子（types/numbering/permissions/control_parameters）由 `seeds` 生成。

**明确禁止**：迁移新增 YAML 不存在的列；在迁移里再写一份枚举/索引；用 `type_definitions` 存枚举值；顶层 `numbering` 与 `document.numbering` 双写；为绕开门禁关闭 `METADATA_CONTRACT`。

### 20.11 元数据门禁测试（TC-MD）

| 编号 | 断言 |
|---|---|
| TC-MD-001 | `declaration_gate` 对 §20.2 的 P0 YAML 0 ERROR；`lint_metamodel` 无未知键 |
| TC-MD-002 | `sync_schema --diff` 无 `table_missing/column_missing/type_mismatch`；`.drift_report.json` 为空 |
| TC-MD-003 | `type_definitions(scope_bo='supplier_lifecycle_process')` 恰好 6 行，`code` 与 `seeds.types` 一致，`number_sequence_id` 非空且互异 |
| TC-MD-004 | 6 个序号前缀互异；并发 `create_process` 不重号（同 TC-SL-015，但走声明配置） |
| TC-MD-005 | 每个枚举字段的 `enum_values` 与 §10.1 表逐值一致，`is_initial` 唯一 |
| TC-MD-006 | `state_field_policies`：`document_type_id` 全状态只读；`submitted` 后 `scope/valid_*/change_type` 只读 |
| TC-MD-007 | `ui_view_config` 三态 renderable；投影 `form.renderable=true`；配置对象 `skip_auto_menu=true` |
| TC-MD-008 | `transition_conformance` 0 差异；`qualification/preferred` 无 `transitions`；投影 CRUD 直写仍返回 `SUPPLIER_PROJECTION_READONLY` |

### 20.12 对阶段与 PR 的影响

- P0 / P1 / P2 范围不变；新增的是**每阶段的验收门禁**：YAML 声明必须先于迁移，门禁不过不进下一 PR。
- PR-1 增加 TC-MD-001/002/003/005/007；PR-2 增加 TC-MD-006/008；PR-3 增加 TC-MD-008 的投影只读回归。
- 若平台门禁工具与本文不一致，以工具实际行为为准并回写本节，不得在 PR 里临时豁免。