# K9 增补草案 — 服务案例与 GRC 案例（Service / GRC Case）

> 状态：**草案**，未进入 `tasks.md` 执行队列；需评审后转正式任务。
> 父文档：[spec.md](./spec.md)（Case 内核）、[tasks.md](./tasks.md)（K1–K8 已交付）
> 日期：2026-11-20（v3：并入 GRC 适配；按「元数据驱动 + 单一事实」复审修订）

---

## 1. 背景与定位

K1–K8 已交付「平台级 Case 内核 + `DELIVERY_DISCREPANCY` 首个实例」。本草案回答两个问题：**是否扩展到客户投诉/服务案例**、**GRC（审计发现/控制缺陷）场景是否适用**。

### 1.1 头部产品研究

| 产品 | 主对象 | 处置 / 纠正 | 分派 | 层级 | 结论 |
|---|---|---|---|---|---|
| **SAP Service** | Service Ticket / Case + Case Type；执行层 Service Order / In-house Repair / Confirmation；逆向走 ARM（退货/补发/退款） | 投诉 Case 只决定「做什么」，单据独立 | 队列 + SLA | 标准单据层级 | 三层分离 |
| **Oracle Service** | CX Case Management（Actions and Plans、Tasks、Milestones、子对象、队列）；供应链侧是 Command Center 工作台 | Action Plan 模板 + Tasks | 队列 | 子案例 / 子对象 | Case 在服务域；Command Center 不是 Case |
| **Dynamics 365 SCM** | 质量订单 + 不符合项 | **Corrections 独立清单**：责任人 + 截止时间 + 附件 | 纠正项自有责任人 | 质量订单 → 不符合项 | 纠正是一等对象，与处置分离 |
| **Dynamics 365 CS** | Case（Incident），`CaseTypeCode` 驱动路由 | 案例内 Activity / 任务 | 队列 | 父/子案例 | 类型驱动 + 父子层级 |
| **ServiceNow** | Case（客户问题）≠ Incident ≠ Problem（根因） | Playbook 跨系统编排 | 队列/指派组 | Incident → Problem 聚合 | 单次影响与根因分类分开 |
| **SAP GRC** | Issue（控制失败/审计发现）+ Remediation Plan | 立即纠正 vs 纠正/预防措施，**验证与原始控制结果分开** | 动作 owner + 截止 + 依赖 | 风险 → 控制 → 问题 | 整改计划是多动作集合 |
| **Oracle RMC** | 持续监控 SoD/敏感访问，检测政策违规 | 问题处置 + 整改 | 角色/责任人 | 风险与合规对象 | 检测在 L1，处置在 L2 |
| **Veeva Vault QMS** | Deviation / Complaint / Audit / Change Control / CAPA 多生命周期 | CAPA + 有效性评估（等待期） | 责任人 + 截止 | 多对象关联 | 有效性验证是独立节点 |
| **Jira SM** | Incident / Problem / Change 互链 | Postmortem 跟进项转为带责任人/截止的工作项 | 队列 | 告警 → 事件 → 问题 | 告警一键开案并回链 |

共同范式：

1. **案例只做处置与闭环**，执行单据外置；
2. **审批、任务、SLA 由平台能力承担**，案例不自建任务引擎；
3. **类型驱动**：案例类型决定允许动作、必填、路由与页面；
4. **纠正与处置分离**；GRC 进一步区分纠正 / 预防 / 风险接受；
5. **父子层级是刚需**，但语义必须写死。

### 1.2 我们的定位：三层

| 层 | 职责 | 本期归属 |
|---|---|---|
| L1 感知/监测 | 传感器、条件求值、KPI 越线、超期扫描、SoD 检测 | 内核不实现；仅有 `case_overdue_scanner`，后续抽象为 `CaseDetector` |
| L2 案例处置 | 类型、受影响物、责任方、处置/纠正、审批、执行、验证、关闭 | **本内核（K1–K8 已交付）** |
| L3 分析/驾驶舱 | 聚合、SLA 达成率、根因分布 | 不实现；只读投影，后续独立服务 |

### 1.3 K9 的结论

**不新建 service case 对象**，只做三件事：

1. 新增 Case 类型：`CUSTOMER_COMPLAINT`（服务）、`AUDIT_FINDING` / `CONTROL_DEFICIENCY`（GRC）；
2. 新增领域执行器（补发 / 维修 / 召回 / 隔离 / 纠正 / 预防 / 风险接受）；
3. 在既有 `service_requests` 受理层与 Case 之间加单向开案钩子。

平台已有 `service_requests`（draft→submitted→approved→rejected→completed→closed→cancelled，含 `service_request_line` / `service_catalog_item` / `service_event`），受理层无需重建。

### 1.4 GRC 适配

| GRC 概念 | 我们的对象 | 适配度 |
|---|---|---|
| Issue / Finding（控制失败、审计发现、政策违规） | `case` | 高 |
| Issue type / severity / owner / due | `case_type` / `severity` / `owner_user_id` / `due_at` | 高 |
| 立即纠正 | `case_action(action_group='disposition')` | 高 |
| 纠正措施 / 预防措施 | `corrective_action` / `preventive_action`（新增） | 高 |
| 整改动作的 owner / priority / dependency | `tasks`（不复制到 case_action） | 中（靠任务体系） |
| 完成证据 | `case_links` + `close_evidence_required` | 高 |
| 整改独立验证 | `verify_effectiveness` | 高 |
| 风险接受（formal acceptance） | `risk_accept`（新增，必审） | 中高 |
| 根因 / 遏制摘要 | `cases.root_cause` / `cases.containment_summary`（**已存在**） | 高 |
| 风险登记册 / 控制库 / 监管义务 | 无 | 缺，属 GRC 域；用 `case_links` 引用 |
| SoD / 敏感权限检测、政策违规扫描 | 无 | L1（Oracle continuous monitoring 所在层） |
| 角色认证活动、电子签名 | 无 | 非 Case 语义，不做 |

GRC 类型配置（不写代码）：

| 字段 | `AUDIT_FINDING` | `CONTROL_DEFICIENCY` |
|---|---|---|
| domain | `audit` | `compliance` |
| source_object_types | `['audit_engagement', 'manual']` | `['control_test', 'manual']` |
| liability_mode | `none` | `none` |
| allowed_action_codes | `corrective_action / preventive_action / risk_accept` | `corrective_action / preventive_action / risk_accept / compensating_control` |
| approval_action_codes | `['risk_accept']` | `['risk_accept']` |
| stages | `['triage', 'investigation', 'remediation', 'verification']` | 同左 |
| verification_days | `30` | `90` |
| close_evidence_required | `1` | `1` |

`case_lines` 对 GRC 可为空（无数量守恒语义），不影响关闭。

---

## 2. 范围

### 2.1 In scope（service + GRC）

| 项 | 内容 |
|---|---|
| Case 类型 | `CUSTOMER_COMPLAINT`、`AUDIT_FINDING`、`CONTROL_DEFICIENCY` |
| 原因枚举 | `CASE_COMPLAINT_REASON`（投诉）、`CASE_FINDING_REASON`（GRC） |
| 处置执行器 | `replace`、`repair`、`recall`、`quarantine` |
| 纠正类动作 | `corrective_action`、`preventive_action`、`compensating_control`、`risk_accept` |
| 复用内置 | `accept`、`credit_only` |
| 严重度派生 | `impact × urgency → severity`，阈值来自 `control_parameter_defs` |
| 开案钩子 | `open_from_source` 适配器（`service_request` 唯一实现，告警/监控预留） |
| 状态联动 | Case 关闭 → 来源 SR 关闭（单向） |
| 测试 | 14 条验收（§9） |

### 2.2 Out of scope（明确不做）

- 不把 `service_requests` 改造成 Case，不加 `case_id` 反向字段。
- 不做 Service Order 的排程、技师、备件、工时、确认。
- 不做 Entitlement / 保修判定 / SLA 里程碑。
- 不做退款/贷项生成（`refund` 留给财务回调通道，本期只保留 `credit_only`）。
- 不做队列/坐席分派、升级规则（与 tasks 边界合并）。
- 不做风险登记册、控制库、义务库、SoD 检测、认证活动、电子签名、审批活动流。
- 不做「多次投诉归并为根因问题」的 `QUALITY_PROBLEM` 类型（列 K10）。
- 不做知识库、CSAT、客户门户。

---

## 3. 分层边界

```
service_requests（受理层，已有）        GRC 域：audit / control_test（后续）
        │ 提交/批准后开案（幂等）                │ 发现后开案
        ▼                                        ▼
cases(CUSTOMER_COMPLAINT / AUDIT_FINDING / CONTROL_DEFICIENCY)
        │
        ├── case_lines（物料/批次/序列号；GRC 可为空）
        ├── case_actions
        │      ├── disposition：replace / repair / recall / quarantine / accept / credit_only
        │      ├── correction ：corrective_action / preventive_action / compensating_control
        │      └── acceptance ：risk_accept（必审）
        │      └── 审批：tasks / approval_policies（复用，不新建）
        ├── case_links ── 补发单、维修请求、贷项、召回批次、风险/控制/义务
        └── 关闭：验证 + 证据 → 回写来源状态
```

责任方规则：投诉的 `liability_party_type` ∈ `customer/supplier/carrier/internal`，**开案时必须显式传入**，不得从来源推断；GRC 类型 `liability_mode='none'`。

与 tasks 的边界（沿用主 spec）：

- 审批状态以 `tasks` 为准，`case_actions` 只存 `approval_task_id`；
- 处置动作不自动建 task；整改动作的 owner/priority/dependency 由 tasks 承接；
- 审批动作的时限以 task SLA 为准，`case_actions.due_at` 仅对免审动作生效。

---

## 4. 配置增量（迁移）

新增迁移 `v322__case_service_grc_types.py`（当前目录最大为 v321；落地前必须复核并行会话是否占用——仓库已出现 v317 重号，禁止复用已存在编号）。需 `migrate / verify / rollback` + `__main__`，幂等（`INSERT OR IGNORE`）。

### 4.1 枚举

- `CASE_COMPLAINT_REASON`：`QUALITY / DAMAGE / WRONG_ITEM / SHORT / LATE / MALFUNCTION / DOC_MISMATCH / OTHER`
- `CASE_FINDING_REASON`：`CONTROL_FAILURE / POLICY_VIOLATION / SOD_CONFLICT / AUDIT_OBSERVATION / REGULATORY / OTHER`

### 4.2 控制参数（严重度阈值）

| code | value_type | default | 说明 |
|---|---|---|---|
| `case.severity.critical_threshold` | integer | `5` | `impact+urgency ≥ 该值 → critical` |
| `case.severity.major_threshold` | integer | `4` | `≥ 该值 → major`，否则 minor |

经 `ControlParameterResolver.resolve(code, dims)` 解析；参数缺失时**不使用代码常量兜底**，直接回退 `case_type.default_severity`。

### 4.3 Case 类型

| 字段 | `CUSTOMER_COMPLAINT` | `AUDIT_FINDING` | `CONTROL_DEFICIENCY` |
|---|---|---|---|
| code / name | 客户投诉 | 审计发现 | 控制缺陷 |
| domain | `service` | `audit` | `compliance` |
| default_severity | `major` | `major` | `major` |
| source_object_types | `['service_request','sales_order','delivery']` | `['audit_engagement','manual']` | `['control_test','manual']` |
| reason_enum_type_id | `CASE_COMPLAINT_REASON` | `CASE_FINDING_REASON` | `CASE_FINDING_REASON` |
| defect_enum_type_id | 空 | 空 | 空 |
| stages | `['triage','containment','investigation','disposition','execution','verification']` | `['triage','investigation','remediation','verification']` | 同左 |
| allowed_action_codes | `accept / credit_only / replace / repair / recall / quarantine / corrective_action / preventive_action` | `corrective_action / preventive_action / risk_accept` | `corrective_action / preventive_action / risk_accept / compensating_control` |
| default_action_by_reason | `QUALITY→repair`、`MALFUNCTION→repair`、`DAMAGE/WRONG_ITEM/SHORT→replace`、`OTHER→accept` | `CONTROL_FAILURE→corrective_action`、`OTHER→corrective_action` | `CONTROL_FAILURE→corrective_action`、`SOD_CONFLICT→compensating_control`、`OTHER→corrective_action` |
| liability_mode / types | `required` / `customer,supplier,carrier,internal` | `none` | `none` |
| approval_action_codes | `['recall','risk_accept']` | `['risk_accept']` | `['risk_accept']` |
| approval_rules | `[{action_code: replace, min_amount: 2000}]` | `[]` | `[]` |
| due_days / action_due_days / verification_days | `15 / 5 / 10` | `30 / 10 / 30` | `60 / 15 / 90` |
| close_requires_verification / close_evidence_required | `1 / 1` | `1 / 1` | `1 / 1` |
| workflow_key / workflow_version | 空 | 空 | 空 |
| number_sequence_id | `CASE_NO` | `CASE_NO` | `CASE_NO` |
| config | 空 | 空 | 空 |

不新增表、不新增列、不新增权限码（复用 `case:*`），菜单沿用 `case-center`。

> `config` 按 [case_type.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case_type.yaml#L364-L373) 的契约只放「内核不解释的扩展键」；严重度阈值因此改走控制参数，不塞进 `config`。

---

## 5. 执行器契约

新文件 `meta/services/case_executors/case_service_grc.py`，按 case_type_code 精确登记；导入副作用与 `delivery_discrepancy` 一致（`_ensure_domain_executors` 兜底）。

| action_code | group | qty_mode | validate | execute | 幂等 / 副作用 |
|---|---|---|---|---|---|
| `replace` | disposition | required | 来源行可定位、`qty ≤ qty_affected - qty_dispositioned`、物料非空 | 建补发交付单（`delivery_no='RP-{case_id}-{line_no}'`、`source_doc_type='case'`、`source_doc_id=case_id`、`reason_code`、`status='draft'`） | 按 `delivery_no` 复用；`external_ref=delivery_no` |
| `repair` | disposition | optional | 来源行可定位；无序列号时要求 `line.remark` | 建维修服务请求（`request_no='REP-{case_no}-{line_no}'`、`status='draft'`、`provider_org_id=case.org_id`） | 按 `request_no` 复用；`external_ref=request_no` |
| `recall` | disposition | none | 批次/物料至少一项；责任方有值 | `RuleHoldService.apply('case_line', line_id, 'case_recall_hold')` + `case_links(relation='recall')` | 同 `(case_id,line_id,rule_key)` 复用 |
| `quarantine` | containment | none | 批次/物料至少一项 | `RuleHoldService.apply('case_line', line_id, 'case_quarantine_hold')`；**免审批** | 同上；`side_effects=('hold_applied',)` |
| `corrective_action` | correction | none | `action.remark` 非空，否则 `CASE_CORRECTION_REMARK_REQUIRED` | 无外部单据；`result={'kind':'correction'}` | 同 action 幂等；`side_effects=()` |
| `preventive_action` | correction | none | 同 `corrective_action` | 同上，`result={'kind':'prevention'}` | 同上 |
| `compensating_control` | correction | none | `remark` 非空 | 同上，`result={'kind':'compensating_control'}` | 同上 |
| `risk_accept` | disposition | none | `liability_mode='none'`；必须已审批 | 无外部单据；`result={'kind':'risk_accept','approved_by':...}` | 同 action 幂等 |
| `accept` / `credit_only` | 内置 | — | — | 内置通配 | 不变 |

约束：

- 执行器不得 commit、不得改 `cases/case_lines/case_actions` 状态；
- 单号确定性生成，事务内不调用 `NumberSequenceEngine`；
- 数量守恒由服务校验，执行器只做前置校验与落单；
- hold 释放统一进 `case_hold_bridge.on_case_closed`：`case_critical_hold` / `case_recall_hold` / `case_quarantine_hold` 三个键；
- 若 `RuleHoldService` 要求规则目录登记，K9a 一并补两个非 critical 键。

---

## 6. 开案钩子

位置：`meta/services/case_intake.py`（新文件，不触碰 `receipt_service.py`）。

```
open_from_source(ds, source_object_type, source_object_id, *,
                 reason_code, severity=None, impact=None, urgency=None,
                 liability_party_type=None, parent_case_id=None,
                 actor='', commit=True) -> case_id | None
```

规则：

1. `source_object_type` 必须在 `case_intake._ADAPTERS` 中注册（本期仅 `service_request`；`delivery` 仅登记不启用）；否则 `CASE_SOURCE_UNSUPPORTED`。
2. 读 SR 状态必须为 `submitted` / `approved`，其它返回 None。
3. **幂等**：`cases WHERE source_object_type=? AND source_object_id=? AND status <> 'cancelled'` 命中即返回既有 id。
4. 按 `service_request_line` 建 `case_lines`（`source_line_type='service_request_line'`、`qty_affected=line.qty`、继承 `item_id/uom_id`）。
5. **责任方**：投诉类型必填且不得从 SR 推断；GRC 类型必须为空（`liability_mode='none'` 时传值 → `CASE_LIABILITY_INVALID`）。
6. **严重度**：显式 `severity` 优先；否则 `impact/urgency`（1..3）求和后经控制参数阈值映射；参数缺失 → `case_type.default_severity`。
7. **父子**：仅同 `case_type_code` 且父案例存在；跨类型 → `CASE_PARENT_INVALID`；子案例关闭不级联。
8. 事务外取号（`CASE_NO`），调用 `CaseService.open_case(...)`；根因/遏制摘要若需要，走 `cases.root_cause` / `containment_summary`（不新增列）。
9. 不自动改来源状态；仅 Case 关闭时单向回写。

---

## 7. 状态联动

| 事件 | 动作 | 方向 |
|---|---|---|
| Case `closed` | 来源 SR 置 `closed` + `closed_at`；释放全部 case hold | Case → SR |
| Case `cancelled` | 不改 SR；SR 备注追加案例号 | 仅留痕 |
| 子案例 `closed` | 不关闭父案例 | 无级联 |
| SR `rejected` / `cancelled` | 不自动取消 Case；人工 `cancel_case(reason=...)` | 禁止反向自动 |

实现方式：`case_intake.sync_source_on_close(ds, case_id)`，由 `case_close_handler` 在关闭成功后调用（`source_object_type` 命中适配器才执行）。这是唯一跨域调用，不引入事件总线。

---

## 8. 权限与菜单

- 复用 `case:*`；`service_request:read` / `audit:read` / `control:read` 仅用于开案校验；
- 无新菜单；`case-center` 通过 `case_type` 过滤。

---

## 9. 测试验收（14 条）

新文件 `meta/tests/test_case_service_grc.py`：

1. SR 开案：2 行 → 2 条 `case_lines`，`case_no` 命中 `CASE-{yyyymmdd}-{SEQ:4}`。
2. 重复开案幂等：同 SR 两次 → 1 个 Case。
3. `replace` 守恒：6+4 成功后第三次 1 → `CASE_QTY_EXCEEDED`。
4. 重复执行幂等：仅 1 张补发单，`external_ref` 一致。
5. `replace` 金额 ≥2000 审批：`approval_required=1`；未审批执行 → `CASE_APPROVAL_REQUIRED`。
6. `repair` 生成 `service_requests`，`request_no` 确定性，无库存过账。
7. `quarantine` 触发 `case_quarantine_hold`，关闭后释放；`recall` 同理。
8. `corrective_action`：`remark` 为空 → `CASE_CORRECTION_REMARK_REQUIRED`；无证据关闭 → 拒绝。
9. `preventive_action` / `compensating_control`：无外部单据，`result.kind` 正确。
10. `risk_accept`：未审批 → 拒绝；审批后执行成功；GRC 类型责任方非空 → `CASE_LIABILITY_INVALID`。
11. 严重度派生：`impact=3,urgency=2` → `critical`；`2,1` → `minor`；参数缺失 → `default_severity`。
12. 父子规则：同类型允许；跨类型 → `CASE_PARENT_INVALID`；子案例关闭不影响父案例。
13. 配置 lint：`default_action_by_reason` 引用非法动作 → `CASE_TYPE_INVALID`；同一动作同时出现在 `approval_action_codes` 与 `approval_rules` → 拒绝。
14. 事务回滚：`propose_action` 校验失败时无 Case/动作/outbox 残留。

回归：`test_case_actions`、`test_case_approval`、`test_case_delivery_discrepancy`、`test_case_overdue`、`test_case_kernel`。

---

## 10. 风险与未决

| 风险 | 说明 | 处置 |
|---|---|---|
| 迁移编号冲突 | 仓库已存在 v317/v302–v305 重号 | 落地前 `Glob` 复核，必要时顺延 |
| 重复开案 | 同一来源多行/多缺陷 | dedupe 用 `(source_object_type, source_object_id, line_id, reason_code)` 组合查询 |
| 责任方误判 | 从 SR requester/provider 推断 | 强制显式传参；缺失直接拒绝 |
| 补发单与交付域耦合 | `replace` 写 `deliveries` | `RP-` 前缀 + `source_doc_type='case'` 隔离；交付域改造时改调领域服务 |
| severity 参数缺失 | 控制参数未种子化 | 回退 `default_severity`，不写代码常量 |
| 纠正动作弱约束 | 无外部单据 | 依赖 `close_evidence_required=1`；用例 8 锁定 |
| 跨域关闭回写 | 服务层直接调 `case_intake` | 仅一处、单向、失败不回滚 Case（记录告警） |
| 队列/分派缺位 | 无 queue 与 SLA | 与 tasks 边界议题合并 |
| 根因归并缺位 | 多次投诉无法归并为 Problem | K10 `QUALITY_PROBLEM` + `parent_case_id` |

---

## 11. 元数据驱动与单一事实（SSOT）约束

| 事实 | 唯一来源 | 代码禁止 |
|---|---|---|
| 允许动作集合 | `case_types.allowed_action_codes` | 不写「类型 → 动作」硬编码表 |
| 动作实现 | 执行器注册表（代码） | 不在元数据写类名/路径；元数据只写 action code |
| 审批是否必需 | `case_type.approval_action_codes` / `approval_rules` | 不在服务硬编码金额阈值 |
| 谁审 / 几级 / 会签 | `approval_policies` + `tasks` | 不在 `case_type` 复制审批人 |
| 审批绑定（金额字段、决策动作） | [case_action.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case_action.yaml) 唯一 approval 块 | 不在其它 YAML 重复 |
| 原因码 | `enum_types`（`CASE_COMPLAINT_REASON` / `CASE_FINDING_REASON`） | 不在代码写中文/常量映射 |
| 严重度阈值 | `control_parameter_defs/values` | 不写死在 `config` JSON 或代码 |
| 状态 / 阶段 / 迁移 | `case.yaml` 枚举 + `lifecycle.py` 迁移表 | 不在服务写字符串字面量 |
| 编号规则 | `number_sequences` + `case_types.number_sequence_id` | 不在迁移写死前缀 |
| 来源适配 | `case_types.source_object_types`（元数据）+ `case_intake._ADAPTERS`（代码） | 不在服务散落 `if source_type == ...` |
| 责任方类型 | 平台 party 类型枚举 | 不用自由文本 |
| 根因 / 遏制摘要 | `cases.root_cause` / `cases.containment_summary` | 不塞 `remark` |
| hold 规则键 | `case_hold_bridge` 常量 + 规则目录 | 不在执行器内联字符串 |

审批优先级（唯一口径）：

1. `approval_action_codes` 命中 → 必审；
2. `approval_rules` 金额阈值命中 → 必审；
3. 否则由 `DocumentApprovalResolver` 按 `case_action.yaml` 绑定 + `approval_policies` 判定；
4. 策略缺失但解析为需审批 → `CASE_APPROVAL_POLICY_MISSING`（已有行为）。

新增 lint（`CaseTypeConfig.from_row` 内，L13）：

- `default_action_by_reason` 的键 ∈ 原因枚举值，值 ∈ `allowed_action_codes`；
- `approval_action_codes ⊆ allowed_action_codes`；
- `approval_rules[].action_code ⊆ allowed_action_codes`；
- 同一动作不得同时出现在 `approval_action_codes` 与 `approval_rules`。

---

## 12. K10 候选（不在本次范围）

| 项 | 理由 |
|---|---|
| 有效性验证等待期 + 复发回退 | `verification_days` 目前未约束验证时点；Veeva 把有效性评估作为独立节点 |
| `merge_cases` | 只有来源去重，无法合并手工录入的重复案例 |
| 风险 / 控制 / 义务登记联动 | GRC 域对象，用 `case_links` 挂接 |
| `QUALITY_PROBLEM` 根因归并类型 | ServiceNow Problem 模式 |
| Deviation / Change Control 类型 | Veeva 对象模型；配置即可，无需内核改动 |
| 供应商 SCAR / 外部协作 | 外部责任方任务与通知 |
| 活动流 / 附件 / 电子签名 | 平台能力，非内核 |
| 队列 / 分派 / 升级规则 | 与 tasks 边界合并解决 |

---

## 13. 实现方案细化

### 13.1 K9a — 迁移 `v322__case_service_grc_types.py`

| 步骤 | 内容 | verify 断言 |
|---|---|---|
| 1 | 预检：`Glob v3*.py` 确认 322 未被占用；统计 `enum_types` 是否已有两个 code | — |
| 2 | 插入 2 个 enum_types + 14 个 enum_values | 按 code 计数 = 期望值 |
| 3 | 插入 2 个 `control_parameter_defs`（integer，default 5/4） | code 存在且 `default_value` 正确 |
| 4 | 插入 3 个 case_types，`reason_enum_type_id` / `number_sequence_id` 按 code 查 id，不写死数字 | 3 行存在；`allowed_action_codes` JSON 可解析且非空 |
| 5 | 规则目录按需登记 `case_recall_hold` / `case_quarantine_hold`（非 critical） | 若表存在则计数 = 2 |
| 6 | 复跑 L13 lint（构造 `CaseTypeConfig.from_row`） | 3 个类型全部通过 |

rollback：删除 3 个 case_types（先查 `cases` 引用，>0 则拒绝）、2 个 enum_types（先查引用）、2 个控制参数；不删列。

### 13.2 K9b — 执行器 `case_executors/case_service_grc.py`

- 7 个执行器类 + `BUILTIN` 复用；注册时按 `case_type_code` 精确挂载（`CUSTOMER_COMPLAINT` / `AUDIT_FINDING` / `CONTROL_DEFICIENCY`）。
- 公共工具：`_open_qty(action, line)`、`_find_or_create_delivery(...)`、`_find_or_create_service_request(...)`、`_apply_hold(...)`。
- 错误码：`CASE_QTY_EXCEEDED`（复用）、`CASE_CORRECTION_REMARK_REQUIRED`、`CASE_LIABILITY_INVALID`、`CASE_HOLD_CONFLICT`。
- 在 `_ensure_domain_executors` 的领域导入列表中追加本模块（保持幂等恢复）。

### 13.3 K9c — 开案钩子与回写

- `case_intake.py`：`_ADAPTERS` 注册表 + `_from_service_request`；`open_from_source` 统一入口。
- 严重度：`ControlParameterResolver(ds).resolve_many([...], dims={'case_type_code': ...})`；`None` → `default_severity`。
- 父子校验：父案例存在、同类型、非自身。
- `sync_source_on_close(ds, case_id)`：按 `source_object_type` 命中适配器；失败只记日志不抛（避免关闭回滚）。
- `case_hold_bridge`：`on_case_closed` 释放三个键；`on_case_opened` 不动。
- `case_close_handler`：`close_case` 成功后调用 `sync_source_on_close`（懒导入，避免循环依赖）。

### 13.4 K9d — 测试与回归

- 测试夹具：v316 表 + `case_types` 种子（直接构造，不经迁移）+ `control_parameter_defs/values` + `deliveries/delivery_lines` + `service_requests/service_request_lines` + `approval_policies/tasks`。
- 用例按 §9 编号 1–14 一一对应；每条断言落 DB 事实（不只看返回值）。
- 回归命令：`python d:\filework\test.py --single meta/tests/test_case_service_grc.py`，再跑 5 个 Case 套件。

### 13.5 实施顺序与提交

K9a → K9b → K9c → K9d，逐阶段提交；提交前缀 `[pm-authorized]`；仅 `git add` 本任务文件；完成后在 `tasks.md` 增补 K9a–K9d 并勾选。
