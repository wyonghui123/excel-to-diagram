# 平台流程/任务/案例/事件对象模型单一事实规格（PTOM，v1，2026-12-24）

> 状态：**已完成**（基线 main `7f09f069`，2026-12-24；M0–M3 / J0–J5 / S1–S5 全部落地并提交，2026-12-26，终态核对见附录 T，S5 投影清理收尾见附录 U）
> 性质：把平台「流程 / 任务 / 步骤 / 派工包 / 案例 / 审批 / 事件」这一层的对象边界、命名、单一事实与入口收敛细化为可实施、可守卫的分批规格。
> 边界：**不新增业务表、不新增 DDL、不改库存/财务过账、不改任务执行语义与审批决策语义**；只做对象归属收敛、术语统一、入口收口、注册表/守卫/测试补齐。涉及字段/枚举变更的批次单独立项并附 migration。
> 关联：
> - [spec-platform-layering-execution-kernel-2026-12-01.md](spec-platform-layering-execution-kernel-2026-12-01.md)（L0–L5 分层 + FR-004 任务表白名单 + FR-008 作业内核）
> - [spec-approval-workflow-2026-11-15.md](spec-approval-workflow-2026-11-15.md)（审批 = 通用任务 + 4 个钩子；M5 通用任务引擎）
> - [spec-message-platform-change-event-2026-11-14.md](spec-message-platform-change-event-2026-11-14.md)（change_events → delivery → inbox；Task 桥接）
> - [spec-domain-transaction-bo-ssot-2026-12-24.md](spec-domain-transaction-bo-ssot-2026-12-24.md)（DTBO：状态机/确认管线/审批 handler 派生）
> - [research-task-exception-case-2026-11-24.md](research-task-exception-case-2026-11-24.md)、[spec-wms-task-exception-case-seam-2026-11-25.md](spec-wms-task-exception-case-seam-2026-11-25.md)（异常→案接缝）
> - [research-wms-task-object-model-2026-11-23.md](research-wms-task-object-model-2026-11-23.md)（task / warehouse_task / task_group / parent_task_id / workflow_run 分工）
> - [spec-unified-task-mobile-execution-2026-12-04.md](spec-unified-task-mobile-execution-2026-12-04.md)（profile 驱动的移动执行）
> - [tasks-platformization-from-expense-2026-12-18.md](tasks-platformization-from-expense-2026-12-18.md)（PF-02 审批闸门/任务/路由统一）
> - 代码：`meta/schemas/{task,task_group,task_template,task_event,task_worklog,workflow,workflow_run,process_instance,case,case_type,case_action,service_request,work_definition}.yaml`、`meta/core/{task_state_machine,task_event_schema,workflow_engine,workflow_definition,workflow_store,approval_meta_loader,event_outbox,event_names,transition_service}.py`、`meta/services/{approval_task_service,document_approval_service,case_service,work_execution_service,journey_service,fulfillment_orchestration_service}.py`

---

## 0. 实现契约摘要（≤50 行，执行期只读本节）

```text
1. 五层对象模型（PTOM-01）：
   定义层（workflow / task_template / work_definition / approval_policies / case_type /
   task_kind_profile）→ 实例层（编排实例 workflow_run；业务流程实例 process_instance）→
   执行层（唯一 tasks + 1:1 物理事实子类型 warehouse_task / production_task / asset_task）→
   闭环层（case + case_action；service_request / work_order）→ 事件审计层（task_events /
   task_worklogs / change_events / audit_logs / event_outbox / service_events）。
   定义层无状态；实例层只读定义快照；执行层唯一状态列；闭环层不写账；事件层 append-only。
   统一对象结构契约（§11 OC-01..OC-10）：对象角色/身份与引用/状态机声明/公共列/扩展字段/定义血缘
   由 OC-01..OC-08 校验，OC-09/OC-10 沿用 PTOM-09/PTOM-10（只统一协议，不合并单表、不新增 schema 键、不新增生成物）。

2. 任务（PTOM-02/03）：
   - 唯一执行实例 = tasks；任务类表白名单（8 张）只减不增：tasks / task_groups /
     warehouse_tasks / production_tasks / asset_tasks / task_exceptions / project_tasks /
     background_tasks；journey_tasks 属 HCM 流程子表，纳入存量登记并标注"非执行实例"，
     不得扩展 executor/status 语义。
   - tasks 11 态唯一真源 = task.yaml states + rules + task_state_machine；子类型/伴随表不重复
     status/priority/executor 列。
   - 每次迁移 = 1 条 task_events + 1 条 task_worklogs（record_transition 配对）；
     服务层禁止直插 task_events（存量 3 服务 4 处迁 record_task_event：work_execution_service
     L2576/L3089、production_reporting_service L1371、asset_task_service L194）；
     event_type 词表集中登记（含 confirm/production_report/exception_report/asset_confirm）。

3. 派工（PTOM-04）：task_group 只做分配/排序/进度（读时聚合），6 态
   draft/released/assigned/in_progress/closed/cancelled；不存计数；执行人组默认、任务覆盖；
   group_type ↔ 允许 task_kind 由配置校验；parent_task_id 只表达拆分、不作分组。

4. 流程（PTOM-05/06）：
   - workflow 定义校验已较完整（节点/边/无环/分支块/输入模板）；publish 前强制
     assert_definition + assert_trigger + _assert_actions_registered（动作已注册），失败不落库；
     workflow_run 无 status 列，进度只由 run_progress 派生，definition_snapshot 深拷贝。
   - workflow_run = 编排运行实例（技术编排，当前生产消费者 = fulfillment 编排等）；
     process_instance = 业务流程实例（HCM 入转调离等，13 态、业务可见），两者互不写入。
   - 流程实例需要通用审批能力时，必须经 ApprovalTaskService 建 tasks(type='approval')，
     process_instance 只保留业务态；自审豁免须登记并写统一审计/事件。

5. 步骤（PTOM-07）：不建通用 step 表；workflow_node / approval_step(stage) /
   operation / case stage 四词各归其聚合，禁止跨聚合 step_no 作外键。

6. 案例（PTOM-08）：case 永不写账，领域执行器经 case_action 执行；库存/账务过账必须
   source_doc_type='case_action' + source_doc_id=action.id（inventory_case_executor 固定）；
   派生单据执行器按各自领域来源口径（grc 补发单 source='case'、delivery 用原交付）并保持
   action 单次执行幂等；source_object_types 白名单；未关闭来源复用；task_exception→case 0..1 升级；
   case_type.workflow_key 必须二选一闭环（接线生成 workflow_run 或标 deprecated 移除）。

7. 审批（PTOM-09）：
   - 业务审批接入唯一判据 = BO YAML approval.table（现存 31 个对象）。
   - 定义 = approval_policies(+steps+conditions)；运行态唯一 = tasks(type='approval')，
     快照冻结 inputs.policy_snapshot（含 policy_version）；单据 approval_status 是审批/领域投影
     维护的只读缓存（写/读白名单由 PT-09 全量扫描生成基线 + 人工审核；业务前置/展示可读，
     禁止替代审批判定或权限判断，禁止业务服务新增直写）。
   - 治理控制面审批（governance_approval_requests/decisions）独立命名，禁止业务域复用。
   - custom_domain_approval 登记（18 项）必须逐项给出豁免理由 + 统一审计/事件 + 只读投影；
     新增审批候选必须接通用引擎或登记，否则门禁失败。

8. 事件（PTOM-10）：五分账唯一职责表（audit_logs 通用审计流水[字段级+操作/审批/Agent] /
   change_events 业务变更通知 / event_outbox 跨应用集成 / task_events 任务执行生命周期 /
   service_events 服务与 SLA 事件流），task_worklogs 为 task_events 配对审计账（含 event_id/trace_id）。
   统一事件信封（event_id, event_name, occurred_at, actor, subject_type, subject_id(str),
   trace_id, idempotency_key, payload）；老表现状按附录 D 映射（change_events 缺 trace/actor/occurred_at，
   event_outbox 缺 subject(str)/actor/occurred_at 且 entity_id=int；task_events/service_events 已接近信封）；
   禁止新增无信封事件表；唯一写入口，服务层禁止直插事件表（存量基线只减不增）。

9. task_kind（PTOM-11）：实际 51 值 vs task.yaml 描述 43 值（漂移）；5 个大写值混入；
   渠道异常/绩效评估/共享服务类需分桶并冻结新增；新增必须同步 task_kind_profile 与命名规范。

10. 守卫（PTOM-12）：统一落地为配置驱动门禁 meta/tools/ptom_gate.py（§10）——规则/白名单/
    注册表来自 meta/config/ptom_governance.yaml，豁免基线来自 ptom_baselines.yaml；覆盖任务类表
    AST（wrapper/常量表名/executemany）、事件直插扫描、审批候选登记（扩展既有）+ 审批投影读写（G9）、
    状态枚举一致性、case 过账/汇总来源、task_kind 词表 lint；全部 "基线只减不增 + 豁免带
    owner/reason/expires_on/approved_by"；不得洗绿；接入 metadata_gate GateStep 与 pre-commit。

11. 批次：M0 文档+守卫（零 DDL）→ M1 审批收口（PF-02 + 18 项分类）→ M2 流程/事件/案例 →
    M3 task_kind/step/task_group 收敛。每批独立 commit，可 revert；DDL 零 diff；
    任务级 WBS（T0-xx..T3-xx）见 §12，实现顺序/依赖/验收以 §12 为准。

12. 验证：python -m meta.tools.schema_lint；python -m meta.tools.metadata_gate；
    python scripts/gen_specs_index.py --check；
    python d:\filework\test.py --file meta/tests/architecture/test_task_derivation_guard.py
    （以及本规格新增守卫测试、相关 service 测试）。
```

---

## 1. 背景与目标

### 1.1 背景（四组缺口）

平台已经具备高质量执行内核（`tasks` 11 态 + `task_kind_profile` 配置化 + `task_events` append-only 账 + 任务类别表守卫），但这一层对外呈现为多套并行概念：

1. **任务类对象命名过载**：`tasks / task_templates / task_groups / task_exceptions / task_dependencies / task_runs / project_tasks / journey_tasks / warehouse_tasks / production_tasks / asset_tasks`，中文都叫"任务"。
2. **流程实例双轨**：`workflow_run`（技术编排、无状态派生）vs `process_instance`（业务可见、13 态、自带审批），命名与适用边界缺统一口径。
3. **审批多套并存**：通用任务审批引擎（31 个 BO YAML `approval:` + `approval_policies` + `tasks(type='approval')`）、治理控制面审批（`governance_approval_*`）、18 项自审登记（`APPROVAL_DECISION_REGISTRY`）、HCM 假勤与 `process_instance` 自审。
4. **事件账本分散**：`task_events / task_worklogs / change_events / audit_logs / event_outbox / service_events` 各自信封、幂等键、弱引用类型（int vs string vs typed pair）、保留期；缺总决策矩阵。
5. **`step` 五义**：工作流节点、审批步骤、工单工序、案例阶段、计算步骤，均称为 step，易被误当通用对象。

### 1.2 目标

- 固化**五层对象模型**与对象职责/边界判别树（定义 / 实例 / 执行 / 闭环 / 事件）。
- 固化**单一事实矩阵**（SSOT）与**硬边界规则**（PTOM-01..12）。
- 审批、事件、任务派生三个入口各自收敛到唯一写入口与登记表；新增实现有门禁。
- 补齐 `task_kind`、`case_type.workflow_key`、`journey_tasks` 白名单、`task_events` 词表等已知漂移的闭环路径。
- 提供分批实施与可验证验收，每批 DDL 零 diff（除非单独立项）。

### 1.3 非目标

- 不重写任务执行内核、不合并 `tasks` 与 `warehouse_tasks/production_tasks/asset_tasks`。
- 不改库存/财务过账链路，不改审批的策略求值、四眼、幂等、"先生效后归位"契约。
- 不把 `process_instance` 改成 `workflow_run`，也不强行把业务单据迁入编排引擎。
- 不把 18 项自审在 M1 一次性全部接通用引擎；M1 只做分类、留痕与守卫，可接引擎的才接。
- 不新增通用 `step` 表、不新增任务类表、不新增平行审批引擎。

### 1.4 成功判据

1. 任一"任务/流程/审批/事件"新增需求，工程师能在本规格的判别树中 1 分钟内找到落点，且不需要新表。
2. 守卫测试可拦截：白名单外任务类表写入、非注册入口直插事件表、未登记审批候选、task_kind 漂移、case 过账绕过 `case_action`。
3. `case_type.workflow_key`、`journey_tasks`、`task_kind` 描述计数、`task_events` 直插四处已知漂移全部闭环（实施或显式 deprecated）。
4. 审批：18 项自审登记有明确分类结论 + 统一审计/事件覆盖；治理审批与业务审批命名/权限边界写死。

---

## 2. 现状实测（main `7f09f069`，2026-12-24）

### 2.1 对象清单

| 层 | 对象 / 表 | 定义文件 | 状态口径 | 定位要点 |
|---|---|---|---|---|
| 定义 | `workflow` / `workflows` | `meta/schemas/workflow.yaml` | 定义层无状态 | `workflow_key+version` 唯一；`trigger_kind=manual/schedule/event/api`；`edges` JSON |
| 定义 | `task_template` / `task_templates` | `meta/schemas/task_template.yaml` | 定义层无状态 | 节点：`node_id/step_number/parent_step_number/group_name`；Run 启动克隆为 `task` |
| 定义 | `work_definition` + `work_definition_operation` | `meta/schemas/work_definition.yaml` | 有版本/生效态 | 工艺路线 / 服务模板；与 workflow 编排不同类 |
| 定义 | `approval_policies` + `approval_policy_steps` + `approval_policy_conditions` | 迁移 `v178` 建表 + `v278` 通用任务扩列 + `v585` 租户 + `v608` 条件模式 + `v634`（非 YAML 对象） | 策略 `status` + `priority` + `effective_from/to` | `policy.task_type`（默认 approval）；`steps.stage_no/step_no/action_type/routing_json`；唯一键 `(policy_id, stage_no, step_no)` |
| 定义 | `case_type` / `case_types` | `meta/schemas/case_type.yaml` | 配置 | `source_object_types / stages / allowed_action_codes / approval_action_codes / workflow_key / config` |
| 定义 | `task_kind_profile` / `task_kind_profiles` | `meta/schemas/task_kind_profile.yaml` | 配置 | `category / is_warehouse_task_required / transaction_profile / result_profile / mobile_* / allowed_doc_ref_types` |
| 实例 | `workflow_run` / `workflow_runs` | `meta/schemas/workflow_run.yaml` | **无 status 列**；派生 5 态 `empty/pending/in_progress/done/failed` | `definition_snapshot` 深拷贝；`idempotency_key` 唯一 |
| 实例 | `process_instance` / `process_instances` | `meta/schemas/process_instance.yaml` | 13 态（draft/in_progress/pending_approval/approved/approved_waiting/processing/failed/completed/rejected/withdrawn/reactivated/corrected/reversed） | HCM 业务可见流程；自审批；`journey` / `journey_task` 挂其下 |
| 执行 | `task` / `tasks` | `meta/schemas/task.yaml` | 11 态（pending/ready/claimed/in_progress/blocked/waiting_approval/done/failed/cancelled/skipped/dead） | 唯一执行实例；`workflow_run_id/workflow_node_id`；`parent_task_id`；`group_id/group_seq`；`doc_ref_type/doc_ref_id`；`stage_no`；`task_kind` 51 值 |
| 执行子类型 | `warehouse_task` / `production_task` / `asset_task` | 对应 schema | 不持状态 | 1:1 物理事实；不重复 status/priority/executor |
| 执行伴随 | `task_dependency` / `task_exception` | 对应 schema | 异常 `open/escalated/resolved/cancelled` | 依赖边 FS/SS/FF/SF；异常可升级为 `case`（0..1） |
| 派工 | `task_group` / `task_groups` | `meta/schemas/task_group.yaml` | 6 态 draft/released/assigned/in_progress/closed/cancelled；`group_type` 枚举 7 值（warehouse_order/pick_batch/count_batch/production_dispatch/vas_batch/transport_trip/load_batch，描述提及的 service_dispatch 未入枚举 → 漂移） | 只做分配/排序/进度（读时聚合）；不存计数；不产账 |
| 闭环 | `case` + `case_line/case_action/case_link/case_message/case_evidence` | `meta/schemas/case*.yaml` | case 6 态 + 配置化 `stage`；case_action 8 态 | 平台问题/风险/事件统一头；`generic_api_mode=read_only`；只经 `CaseService` |
| 需求 | `service_request` + `service_request_line` | `meta/schemas/service_request.yaml` | draft/submitted/approved/rejected/completed/closed/cancelled | 事件型需求单；审批复用 `tasks(type='approval')` |
| 计划 | `project_task` / `project_tasks` | `meta/schemas/project_task.yaml` | draft/planned/in_progress/done/cancelled | 只产需求、不生成 `tasks`、不挂工序（FR-004） |
| 后台作业 | `task_run` / `task_runs` | `meta/schemas/task_run.yaml` | pending/claimed/running/succeeded/failed/retrying/dead/cancelled/skipped | 调度器每次尝试账本（只读）；与业务任务无关 |
| 流程子表 | `journey` / `journey_task`（`journey_tasks`） | `meta/schemas/journey*.yaml` | journey_task：pending/in_progress/completed/blocked/skipped/cancelled | HCM 流程任务明细；`is_blocking` 为离场阻断唯一真源 |
| 事件 | `task_events` / `task_worklogs` | `meta/schemas/task_event.yaml` / `task_worklog.yaml` | append-only | 任务生命周期事件 + 配对执行审计 |
| 事件 | `change_events` / `message_occurrences` / `notification_deliveries` / `notification_inbox` | `meta/schemas/*.yaml` | change_event status 是 deliveries 聚合的物化投影（dispatcher 写、reconcile 校验） | 业务变更 → 订阅 → 通道投递 → 收件箱/任务桥接；`audit_log_id` 关联审计流水 |
| 事件 | `audit_logs` / `event_outbox` / `service_events` | `audit_log.yaml` / `meta/core/event_outbox.py` / `service_event.yaml` | audit 通用流水（字段级+操作/审批/Agent）；outbox pending→delivered/dead；service_events append-only | 通用审计 / 跨应用集成（实体引用多为 int）/ 服务与 SLA 事件流（writer 多领域） |
| 审批运行态 | `tasks(type='approval')` | `meta/schemas/task.yaml` | 复用 tasks 11 态 | 快照 `inputs.policy_snapshot`；四眼/幂等/先生效后归位 |
| 审批控制面 | `governance_approval_requests` / `governance_approval_decisions` | `meta/schemas/governance_approval_*.yaml` | 审批单状态 + append-only 票 | 变更控制面（quorum/plan_hash/过期/SoD）；非业务审批引擎 |

### 2.2 数值与漂移实测

| # | 观测 | 证据 | 结论 |
|---|---|---|---|
| 1 | 任务类表白名单 8 张（`tasks` / `task_groups` / `warehouse_tasks` / `production_tasks` / `asset_tasks` / `task_exceptions` / `project_tasks` / `background_tasks`） | `meta/tests/architecture/test_task_derivation_guard.py` `_TASK_TABLE_WHITELIST` | 白名单机制存在；`journey_tasks` 不在其中却由 `meta/services/journey_service.py` 以 `INSERT INTO journey_tasks` 写入 |
| 2 | 任务类表 AST 守卫只检查调用首参字面量 SQL | 同上 `_scan` / `_literal_sql`；`journey_service.py` 通过 `_tenant_scoped_execute(ds, '<SQL>', ..., TASK_TABLE)` 写 `journey_tasks`（SQL 在第二参） | **守卫存在检测盲区**：wrapper 函数/常量表名可绕过 |
| 3 | 31 个 BO YAML 声明顶层 `approval:` | `meta/schemas/*.yaml` grep `^approval:` | 通用审批接入面已很广（含 case_action / absence_request / expense_* 等） |
| 4 | `APPROVAL_DECISION_REGISTRY` 18 项 | `meta/core/approval_meta_loader.py` | `custom_domain_approval` 10 项、`action_name_only` 4 项、`child_of_approval_header` 1 项、`external_sync_exempt` 1 项、`task` 1 项 |
| 5 | `approval_handlers.py` 提交 8 个 / 撤回 6 个静态单据映射 | `meta/services/approval_handlers.py` | 与 DTBO-07「handler 按 YAML 派生」方向存在待收敛项 |
| 6 | `task_events` 事件类型常量 6 值（created/status_changed/hold/release/legacy_execution/measurement_reversed） | `meta/core/task_event_schema.py::EVENT_TYPES` | 服务侧实际使用 `confirm` / `production_report` / `exception_report` / `asset_confirm` 等（`work_execution_service.py` L2576/L3045、`production_reporting_service.py` L1371、`asset_task_service.py` L194；`task_event.yaml` 局部唯一索引含 confirm/production_report）→ **词表漂移** |
| 7 | `task_events` 直插共 3 个服务 4 处：`work_execution_service` L2576(`confirm`)/L3089(`_append_event`→`exception_report`)、`production_reporting_service` L1371(`EVENT_TABLE` 常量→`production_report`)、`asset_task_service` L194(raw SQL `% EVENT_TABLE`→`asset_confirm`) | `meta/services/work_execution_service.py`、`production_reporting_service.py` L80/L1371、`asset_task_service.py` L32/L194 | 绕过 `record_task_event` 统一入口（与 PTOM-10 冲突，需迁）；后两处用模块常量/格式化表名，属现有 AST 守卫盲区 |
| 8 | `task_worklogs` 在 `meta/services/` 无直接读写；仅 `meta/core/task_event_schema.py` 配对写入与测试/迁移引用 | `meta/services` 全量检索 | 配对审计账存在但业务读面窄，需明确保留价值或收敛（M0 决策） |
| 9 | `workflow` 引擎生产调用方集中在 fulfillment（`fulfillment_action_registrations` / `fulfillment_routing_service` / `fulfillment_orchestration_service`） | `meta/services` 检索 `start_run(`/`advance_run(`/`run_progress(` | 编排引擎是专项编排能力，不是全平台业务流引擎 |
| 10 | 发布入口实际调用 `assert_definition(nodes, edges)` + `assert_trigger(trigger_kind, trigger_expr)` + `_assert_actions_registered(node_contents)`（并非 `validate_definition` 名称）；findings 覆盖：必填键、节点/step 唯一、主干与分支块、父引用存在、边端点存在、`when` 值域、自环/重复边、跨块合并非法、成环检测、输入模板引用 | `meta/core/workflow_definition.py`；`meta/core/workflow_store.py` L302-309；`meta/tests/service/workflow/test_workflow_definition_all.py` | 定义期校验较完整；缺口在概念边界与版本/运行约束的文档化与守卫 |
| 11 | `case_type.workflow_key` / `workflow_version` 仅被 `meta/core/case_kernel/config.py`（L188、L268）解析进 `CaseTypeConfig`，无启动 `workflow_run` 的运行期消费点；`meta/services/` 仅 fulfillment 4 文件命中 `workflow_key` | `meta/schemas/case_type.yaml` L365-371；`meta/core/case_kernel/config.py`；`meta/services` 检索 | 8D/CAPA 工作流接线未落地 → 悬空声明（仅配置层解析） |
| 12 | `task_kind` 实际枚举值 51 个，而 `task.yaml` 描述写「43 值受控枚举」；含 5 个大写值（`SELF_EVAL/MANAGER_EVAL/PARTICIPANT_FEEDBACK/EMPLOYEE_ACK/APPROVAL`）与大量 `channel_*` 渠道异常类 | `meta/schemas/task.yaml` L228-382 | 计数漂移 + 命名规范不一 + 语义桶混装 |
| 13 | `process_instance` 自审（不接通用 approval 引擎），13 态自带 submit/approve/reject | `meta/schemas/process_instance.yaml` 头部注释；`approval_meta_loader.APPROVAL_DECISION_REGISTRY['process_instance']` | 审批能力孤岛；需按 PTOM-06 决策外包或登记留痕 |
| 14 | `case_type.config` 承接服务台动作白名单；`allowed_action_codes` 仅 case_action 执行器码（服务台恒空） | `meta/services/helpdesk.py` 头部注释；`case_type.yaml` | 两套 action 语义需在文档/校验中防混用 |
| 15 | `cases` 统一承载质量/交付/服务/审计/合规/维保/HR/电商/全渠道；`case_messages` 名称为「工单消息」 | `case.yaml`、`case_type.yaml`、`helpdesk.py` | 案例域已跨 10+ 业务域，闭环边界必须以平台统一口径表述 |
| 16 | 任务派生守卫三规则实际只扫 `attr in ('execute','query')` 首参字面量 SQL（`_kinds`），表名守卫扫 `insert` 常量 + `execute/executemany` 首参（`_task_table_writes`）；不含 wrapper helper、模块常量表名、`query` 之外的封装 | `test_task_derivation_guard.py` L59-98、L158-190 | 缺口确认：`journey_service.py` 经 `_tenant_scoped_execute(ds, '<INSERT INTO journey_tasks ...>', params, TASK_TABLE)`（SQL 在第 2 参）双重绕过；`_LEGACY_TASK_DERIVATION` 6 文件豁免（approval_task_service 等） |
| 17 | 审批候选守卫真实位置 = `test_domain_rule_config_guards.py::test_approval_decision_registry_covers_all_candidates`：断言 `len(REGISTRY)==18` + 扫描有 approve/reject 动作或 `approval_status/approval_instance_id` 字段且无 `approval:` 段的对象须登记（跳过 `NON_APPROVAL_DOMAIN_ACTIONS` 白名单） | `meta/tests/architecture/test_domain_rule_config_guards.py` L281-323 | 守卫已存在且有效；`NON_APPROVAL_DOMAIN_ACTIONS` 是放行面（须只减不增）；**不存在** `meta/tests/test_approval_status_projection.py` 源码（仅残留旧 pycache） |
| 18 | `approval_status` 是 BO 表存储列（只读缓存：`sales_order/transfer_order/purchase_order/sales_quotation/sales_contract/...`）；**写面多写手**（`meta/services` 30 文件命中）：通用审批投影（`generic_action` target / `approval_flow` 回退 / `document_approval_gate`）+ 领域投影点（`transfer_order_service`、`rebate_settlement_service`、`expense_projection_service`、`sales_quotation_actions`/`sales_quotation_guard_interceptor`、`supplier_award_service` 等）；读面同样 30 文件命中，含业务前置（`sales_quotation` R-SQ-8、`domain_rules.py` approval 条件）、guard/interceptor/投影/审批服务；`task_withdraw.py` 注释明确「不读单据 approval_status」 | `meta/core/generic_action.py` L99-197、`domain_rules.py` L72-82、`task_withdraw.py` 头部；`meta/services/` 30 文件命中；`meta/schemas/sales_quotation.yaml` R-SQ-8 | 原「禁止读 approval_status 作分支」过绝对；且「唯一写面=generic_action/approval_flow」也不准确：应区分「审批判定/权限」（禁）与「业务前置/规则/展示」（可读，需登记），写/读白名单必须由 PT-09 全量扫描生成基线 + 人工逐条审核，无独立守卫 → M0/M1 补 |
| 19 | `case_action` 执行来源实际分化：`inventory_case_executor.py` L137 固定 `source_doc_type='case_action'` + `source_doc_id=action.id`；`case_executors/case_service_grc.py` L149-155 补发 `deliveries` 用 `source='case', source_doc_type='case', source_doc_id=case.id`；`delivery_discrepancy.py` 派生交付用原交付 `SOURCE_DELIVERY` | `meta/services/inventory_case_executor.py`、`case_executors/case_service_grc.py`、`case_executors/delivery_discrepancy.py`；测试 `test_task_exception_case.py` EX-22 | 不能一刀切要求所有派生单据 `source_doc_type='case_action'`：库存/账务过账必须；派生单据按领域来源，但须保证 `case_action` 幂等与可追溯 |
| 20 | `cases.total_qty/total_amount` 由 `CaseService._recompute_totals` 汇总 `case_lines.qty_affected/amount` 物化写入；`case_lines.qty_dispositioned` 由 `case_actions`（`action_group=disposition AND status='executed'`）汇总物化写入 | `meta/services/case_service.py` L479-501 | 原矩阵把 totals 归因给 `case_actions` 不准确：totals 源 = `case_lines`；dispositioned 源 = executed case_actions；库存过账另有 inventory_case_executor |
| 21 | `audit_logs` 为通用审计流水：`log_category/log_level/object_type/object_id/parent_*/action/field_name/old_value/new_value/user_*/ip/ua/created_at/extra_data/trace_id/transaction_id/change_set_id/reason_code/status/status_entered_at/retry_count/error_message/agent_*`；`change_events.audit_log_id`（带索引）关联审计流水 | `meta/schemas/audit_log.yaml`、`meta/schemas/change_event.yaml` L189-195 | 原「字段级变更历史」描述不全：audit_logs 同时承载操作/审批/Agent 审计，字段级只是 `log_category` 子集；沿用原口径会误判扩展用途 |
| 22 | `change_events.status` 是投递聚合的物化投影：`change_event_dispatcher.aggregate_event_status` 计算 → `ChangeNotificationService.update_event_status` 写状态；`notification_reconcile` 以同一聚合规则对账并报 `event_status_mismatch`；状态枚举 `pending/processing/delivered/failed`；实测字段为 `status/status_entered_at/retry_count/delivered_at`，**无 `status_reason` 列**（聚合函数返回 `(status, reason)`，reason 不落库，仅用于对账/日志） | `meta/services/change_event_dispatcher.py` L88-116/L1536、`change_notification_service.py` L552-575、`notification_reconcile.py` L144-150；`meta/schemas/change_event.yaml` L100-157 | 原「status 由 deliveries 聚合派生」方向正确，需写明「物化列 + 唯一写方 dispatcher + reconcile 校验」；并非只读视图；禁止杜撰 `status_reason` 列 |
| 23 | `event_outbox` 实际 DDL：`id, event_id, event_name, source_app, entity, entity_id(INTEGER), payload, status(pending/delivered/dead), attempts, last_error, transaction_id, created_at, delivered_at, dedupe_key(部分唯一 ux_outbox_dedupe), next_retry_at, dead_at` | `meta/core/event_outbox.py` L58-101 | 信封差距明确：缺 `actor/occurred_at/trace_id/subject_type/subject_id(str)`，`entity_id` 为 int；已有 `event_id/event_name/payload/transaction_id/dedupe_key`；M2 新写入用 payload 补信封，物理补列另立 migration |
| 24 | `service_events` writer 多领域：`work_order_service`（SLA 事件）、`shared_service_sla_service`、`service_acceptance_service` / `service_acceptance_facts`、`shared_service_common`；字段含 `work_order_id`(parent)、`subject_type/subject_id(str)`、`event_type/idempotency_key/dedupe_key/occurred_at/actor/payload`；`sales_order_schedules` 的 `accepted_*`（`accepted_qty/accepted_at/accepted_by/acceptance_evidence_ref`）是 service_events 的物化只读投影（唯一写方 `ServiceAcceptanceService`，按事件汇总重算、禁止 `+=`；`sales_order_guard_service` 以 `_SERVICE_ACCEPT_FIELDS` 守护只读） | `meta/schemas/service_event.yaml` L48-296；`meta/services/work_order_service.py` L8-25、`service_acceptance_service.py` L5-11、`sales_order_guard_service.py` L122/L329/L1871 | 原「唯一写入口 = shared_service_sla_service」不准确：是 append-only 多领域 writer；需登记 writer 名单；且 `accepted_*` 投影关系应入 SSOT 矩阵 |
| 25 | `journey_task.yaml` 头注释写「离场阻断唯一真源 = blocking_flag」，但字段与 `journey_service.py` 实际均为 `is_blocking` | `meta/schemas/journey_task.yaml` L4-7 vs L200-203；`journey_service.py` L10/L112/L242 | schema 注释漂移（字段名应为 `is_blocking`），M3 描述修正；不影响 PTOM-06 规则 |
| 26 | `task_worklogs` 实际字段：`id, task_id, workflow_run_id, event_id, entry_type, actor, actor_kind, summary, detail, inputs_hash, outputs_hash, progress_pct, doc_ref, trace_id, occurred_at, created_at`；`meta/services` 无直接读写（仅 core/测试/迁移引用） | `meta/schemas/task_worklog.yaml` L15-96 | 配对账字段已含 `event_id/trace_id/occurred_at`（无 `doc_ref_type/id`）；原「无直接读写」成立 |
| 27 | `task_inbox` 无表；任务收件箱/监控列表均由 `tasks` 只读派生（`meta/core/task_query.py` 头部「只读派生：不新建表、不写列」/ `task_inbox_api.py`） | `meta/core/task_query.py` L1-16；`meta/api/task_inbox_api.py` | 矩阵中应写明「API 只读派生、无 task_inbox 表」 |

### 2.3 已有守卫与可复用机制

| 机制 | 位置 | 覆盖 |
|---|---|---|
| 任务派生写入口守卫 | `meta/tests/architecture/test_task_derivation_guard.py` | `tasks` 派生唯一经 `child_task.ensure_task`；任务类表白名单（需补强） |
| 任务类型治理 | `meta/tests/architecture/test_task_kind_governance.py`、`meta/core/task_kind_profile.py` | `assert_doc_ref_allowed`、profile 取值域 |
| 工作流引擎/定义 | `meta/tests/unit/test_workflow_engine.py`、`meta/tests/service/workflow/test_workflow_definition_all.py` | 定义校验、Run 克隆、deps 求值、补偿/跳过 |
| 异常→案接缝 | `meta/tests/service/test_task_exception_case.py` | 升级/复用/单次过账/来源校验（EX-22 断言 `source_doc_type='case_action'`） |
| 审批候选登记守卫 | `meta/tests/architecture/test_domain_rule_config_guards.py::test_approval_decision_registry_covers_all_candidates` | 断言 REGISTRY=18 + 候选全覆盖；`NON_APPROVAL_DOMAIN_ACTIONS` 白名单只减不增 |
| 审批投影纪律 | 注释级：`meta/core/task_withdraw.py`（不读单据 approval_status）；**缺口**：无独立投影读写守卫（`meta/tests/test_approval_status_projection.py` 源码不存在，仅残留 pycache） | `approval_status` 写者白名单 + 读面区分「业务前置可读（R-SQ-8）/审批判定禁读」待补（M0） |
| OMS 投影单写者守卫（范式可复用） | `meta/tests/architecture/test_projection_write_owners.py` | 表/列 → 允许写入服务白名单；动态表名/函数返回表名为 AST 盲区（文档已登记） |
| 分层守卫 | `meta/tests/test_layering_contract.py` | 任务轴服务归属 L1（task_group/task_dependency/task_participation/task_stage）与 L3（work_execution） |
| 租户 SQL 守卫 | `meta/core/tenant_sql_guard.py` 等 | 新增 raw SQL 必须带 tenant 或走 scoped helper |
| 元数据门禁 | `meta.tools.schema_lint`、`meta.tools.metadata_gate`、`scripts/gen_specs_index.py --check` | YAML 合法、INDEX 一致 |

---

## 3. 目标对象模型与术语

### 3.1 五层对象模型

```
┌──────────────────────────── 定义层（无状态 / 版本化 / 配置） ───────────────────────────┐
│ workflow(+task_template nodes/edges)   work_definition(+operations)                    │
│ approval_policies(+steps/conditions)   case_type(+stages/actions/approval)            │
│ task_kind_profile                                                                      │
└───────────────────────────────────────────┬──────────────────────────────────────────────┘
                                            │ 启动时快照 / 校验
┌──────────────────────────── 实例层（编排 / 业务流程） ────────────────────────────────┐
│ workflow_run（无 status，进度派生）        process_instance（13 态，业务可见）          │
│        └─ clone → tasks                  └─ journey → journey_task                     │
└───────────────────────────────────────────┬──────────────────────────────────────────────┘
                                            │ 执行
┌──────────────────────────── 执行层（唯一执行实例） ────────────────────────────────────┐
│ tasks（11 态唯一状态列）                                                                │
│   ├─ 1:1 物理事实：warehouse_task / production_task / asset_task                        │
│   ├─ 伴随：task_dependency / task_exception                                             │
│   ├─ 分组：task_group（group_id/group_seq）                                             │
│   └─ 事件：task_events + task_worklogs                                                  │
└───────────────────────────────────────────┬──────────────────────────────────────────────┘
                                            │ 偏差升级 / 需求单
┌──────────────────────────── 闭环层（管理载体，不写账） ────────────────────────────────┐
│ case（问题/风险/事件头）→ case_line / case_action（审批=task）→ 领域执行器过账          │
│ service_request（事件型需求单）· work_order(+operation) · project_task（只产需求）      │
└───────────────────────────────────────────┬──────────────────────────────────────────────┘
                                            │ 写入唯一入口
┌──────────────────────────── 事件与审计层（append-only / 分账） ────────────────────────┐
│ task_events │ task_worklogs │ change_events(+message/delivery/inbox)                   │
│ audit_logs │ event_outbox │ service_events                                             │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 3.2 对象判别树（新增需求先走此树）

1. **这件事要人/Agent/设备在某个时间点执行吗？** → `tasks`（+ `task_kind_profile` 配置；物理事实才加 1:1 子类型）。
2. **要把一批任务打包派给一个人/班组/设备吗？** → `task_group`（`group_type`）；不要用 `parent_task_id` 代替。
3. **只是一个任务拆成几个子步骤吗？** → `parent_task_id`（父子都是任务）。
4. **跨多个任务的自动化编排，且不需要对外的业务状态机？** → `workflow` + `task_template` + `workflow_run`。
5. **业务可见的流程（审批 → 待生效 → 执行 → 失败恢复，例如入转调离）？** → `process_instance` + `journey_task`。
6. **计划层 WBS / 项目节点？** → `project_task`（只产需求，不生成 `tasks`、不挂工序）。
7. **后台定时/异步作业的某次执行尝试？** → `background_tasks` / `task_run`（业务任务不是它）。
8. **任务执行中的一次偏差？** → `task_exception`；**需要跨任务/跨单据追责闭环？** → `case`（0..1 升级）。
9. **客户/员工提出一个"需求/请求"？** → `service_request`（或 `requisition`）；它可成为 `case.source_object_type`，不替代 case。
10. **需要审批？**
    - 业务单据审批 → `tasks(type='approval')` + `approval_policies`（BO YAML `approval.table` 为接入判据）；
    - 发布/变更控制面审批 → `governance_approval_requests/decisions`（控制面专用）；
    - 强耦合领域状态机的自审 → 保留域内状态机，但必须登记 `APPROVAL_DECISION_REGISTRY` 并写统一审计/事件。
11. **想记录"发生了什么"？** → 先查 §4 PTOM-10 五分账表，再选 `audit_logs / change_events / event_outbox / task_events / service_events`，不得新开未登记账本。

### 3.3 术语表（规范名与禁用别名）

| 规范术语 | 英文/字段 | 说明 | 禁止混用 |
|---|---|---|---|
| 任务实例 | `task` / `tasks` | 唯一可执行实例，11 态 | 把 `task_group`、`project_task`、`journey_task` 称为"任务"而不加限定 |
| 派工包 | `task_group` / `task_groups` | 分配与聚合单元 | 称"任务组"后当执行任务使用 |
| 任务模板节点 | `task_template` / `workflow_node` | workflow 定义层节点 | 叫"任务模板"并当作可执行任务 |
| 编排定义 | `workflow` | 版本化流程定义 | 与 `work_definition`（工艺/服务模板）混称"流程定义" |
| 编排运行实例 | `workflow_run` | 技术编排实例，无状态列 | 称"流程实例"而不限定"编排" |
| 业务流程实例 | `process_instance` | 业务可见流程（HCM），13 态 | 与 `workflow_run` 互相代称或互写 |
| 作业步骤 / 工序 | `work_order_operation` / `work_definition_operation` | 工单/工艺步骤 | 与 `workflow_node`、`approval_step` 混用 `step` |
| 审批阶段/步骤 | `approval_policy_steps`（`stage_no/step_no`） | 审批定义的阶段与步骤 | 在业务表里再建 `step_no` 平行字段 |
| 案例 / 案例阶段 | `case` / `case.stage` | 问题/风险/事件头；阶段由 `case_types.stages` 配置 | 用 `status` 兼任 `stage` |
| 案例处置动作 | `case_action` | 提案→审批→执行→完成，唯一过账发起者 | 在 `cases` 头直接写数量后果 |
| 异常 | `task_exception` | 任务内执行偏差 | 用 `task.fail_reason/status=failed` 代替业务异常 |
| 后台作业执行记录 | `task_run`（`task_runs`） | 调度器执行尝试账本 | 误当业务任务状态表 |
| 审批 | `approval`（业务）/ 治理审批 | 业务审批 = tasks(type=approval)；控制面审批独立 | 用 `governance_approval_*` 做业务审批 |

---

## 4. 规则正文（PTOM-01..12）

### PTOM-01 五层对象归属与跨层约束

- **规则**：所有新增对象必须能唯一归入五层之一（定义 / 实例 / 执行 / 闭环 / 事件审计）；跨层只能单向引用，禁止互写状态。
  - 定义层对象不得有运行状态；实例层必须快照定义版本；执行层唯一状态列是 `tasks.status`；闭环层不得直接写库存/财务账；事件层 append-only。
  - 业务单据状态机（`transitions`）与任务状态机（`task.yaml states/rules`）是两套职责：单据状态由 `TransitionService` 驱动，任务状态由任务引擎驱动；两者通过 `doc_ref_type/doc_ref_id` 与 `workflow_run_id` 弱关联，不互相直写。
- **现状证据**：分层守卫已存在（`test_layering_contract.py`，任务轴 L1 / 作业 L3）；`workflow_run` 无 status 列；`case` `generic_api_mode=read_only`；`case_evidence` 多态挂接；`process_instance` 自审存在（见 PTOM-06）。
- **要求**：本规格审阅通过后，新增 schema 对象/normal 服务在 PR 说明中必须声明所属层；`meta/tests/architecture/` 增补对象注册表检查（见 PTOM-12 G5）。
- **验收**：AC-01。

### PTOM-02 任务实例唯一真源与任务类表冻结

- **规则**：
  1. 唯一可执行任务实例 = `tasks`；`warehouse_task / production_task / asset_task` 只能是 1:1 物理事实扩展，**不得**新增 `status / priority / executor_* / due_at` 等任务控制列。
  2. 任务类表（表名为 `tasks` 或以 `_tasks` 结尾）冻结白名单：`tasks / task_groups / warehouse_tasks / production_tasks / asset_tasks / task_exceptions / project_tasks / background_tasks`；新增须改本规格。
  3. `journey_tasks` 作为 HCM 流程子表纳入**存量登记**（白名单增补并标注「流程子表，非执行实例」），禁止扩展 `executor_type/assignee_user_id/task_kind` 等执行内核语义；如未来需要执行能力，必须建 `tasks` 行并回指 `journey_task`。
  4. `task_run`（后台作业执行账本）不得被视为业务任务；文档/注释统一称「后台作业执行记录」。
  5. 任务派生写入口唯一 = `meta/core/child_task.ensure_task`（`origin_key` 幂等）；存量豁免清单只减不增。
- **现状证据**：`_TASK_TABLE_WHITELIST` 8 张；`journey_service.py` 以 `_tenant_scoped_execute(ds, 'INSERT INTO journey_tasks ...', params, TASK_TABLE)` 写入（SQL 在第 2 参、表名走常量）；`test_task_derivation_guard.py` 实测：`_kinds` 只扫 `attr in ('execute','query')` 首参字面量 SQL（不含 `executemany`/wrapper/常量），`_task_table_writes` 只扫 `insert` 常量 + `execute/executemany` 首参 —— 两处均可被 wrapper 绕过；另 `_LEGACY_TASK_DERIVATION` 有 6 个文件豁免（`approval_task_service.py`、`wave_allocation_service.py`、`work_execution_service.py` 等，含 `insert`/`key` 类别）。
- **要求**：M0 更新 `test_task_derivation_guard.py`：① 白名单增补 `journey_tasks`（标注存量「流程子表，非执行实例」）；② 扫描 `ds.execute/executemany/query` 及 wrapper 调用（如 `_tenant_scoped_execute`、`tenant_scoped_execute`）中所有字符串常量参数，解析 SQL 参数位；③ 解析模块级字符串常量表名；④ 增加自测用例证明 wrapper 绕过会 FAIL；⑤ `_LEGACY_TASK_DERIVATION` 基线只减不增，新增豁免须 `owner/reason/expires_on`。
- **验收**：AC-02、AC-03。

### PTOM-03 任务状态机、事件配对与子类型边界

- **规则**：
  1. `tasks.status` 是唯一任务状态列；11 态全集/迁移边/守卫唯一真源 = `meta/schemas/task.yaml` 的 `states:` + `rules:` + `meta/core/task_state_machine.py`；服务层不得自持状态白名单常量。
  2. 每次任务状态迁移 = 1 条 `task_events`（`status_changed`）+ 1 条 `task_worklogs`（`transition`），经 `record_transition` 同事务配对写入。
  3. `task_events` 的唯一写入口 = `record_task_event` / `record_transition`；禁止服务层 `ds.insert('task_events')` 或裸 SQL 直插（存量 3 服务 4 处迁走并纳入只减不增基线：`work_execution_service.py` L2576/L3089、`production_reporting_service.py` L1371 的 `EVENT_TABLE` 常量、`asset_task_service.py` L194 的 `% EVENT_TABLE` 裸 SQL）。
  4. `task_events.event_type` 词表集中登记（`meta/core/task_event_schema.py::EVENT_TYPES` 与 `task_event.yaml` 描述/局部索引对齐），服务侧使用到的 `confirm / production_report / exception_report` 等必须登记；未登记 event_type 由守卫拒绝。
  5. `task_worklogs` 定位 = 任务执行审计配对账（append-only）；M0 前给出决策：保留并在审计/导出消费，或并入 `task_events`（不得长期双写无消费）。
  6. `executor_type / assign_policy / executor_candidates / retry_policy` 等执行维度沿用既有契约（human/agent/cron/system/webhook；direct/claim/round_robin/skill_based/ai_routed）。
- **现状证据**：11 态与迁移边已在 YAML；`EVENT_TYPES` 6 值与实际事件（`confirm/production_report/exception_report/asset_confirm`）不一致；3 服务 4 处直插（`work_execution_service` L2576/L3089、`production_reporting_service` L1371、`asset_task_service` L194）。
- **要求**：M0 对齐词表常量与 YAML 描述；迁移 4 处直插（3 服务）；产出一页 `task_worklogs` 保留/收敛结论。
- **验收**：AC-04、AC-05。

### PTOM-04 task_group 边界与 group_type↔task_kind

- **规则**：
  1. `task_group` 是分配/排序/进度聚合单元，**不是**执行单元：不产库存事务、不写任务状态、不存 `total_count/completed_count`（进度读时聚合）。
  2. 状态 6 态（draft/released/assigned/in_progress/closed/cancelled）；`closed` 仅表示派工关闭，不代表任务全部完成。
  3. 执行人继承：组 `executor_*` 是默认值，任务 `executor_assignee` 是覆盖值；创建任务时不复制组执行人（创建时保留空或显式）。
  4. `group_type` 与允许的 `task_kind` 集合必须可校验，**优先复用既有元数据** `task_kind_profiles.allowed_group_types`（逗号分隔，已建字段），由 `task_group_service` / `child_task.ensure_task` 做 hard check，PT-04 校验元数据一致性。现状缺口：`allowed_group_types` 在 `meta/services` 无消费（仅 seeds/fixtures/tests 出现），且 seed 值为 `location`/`count_batch`（`location` 不在 `task_group_type` 枚举内）；`task_group.group_type` 实际 7 值（warehouse_order / pick_batch / count_batch / production_dispatch / vas_batch / transport_trip / load_batch），schema 描述提到的 `service_dispatch` 未入枚举。M3 归一化值域并接线（改 seed/enum 需 data migration，单独立项）。
  5. 任务归属分组唯一字段 = `tasks.group_id` + `group_seq`（组内顺序）；`parent_task_id` 只表达拆分；`workflow_run_id` 只表达编排。
- **现状证据**：`task_group.yaml` 头部规则与 6 态；`tasks.group_id/group_seq`；研究稿 §7.5 已定分工。
- **要求**：M3 增加 `group_type` 与 `task_kind` 允许集合校验（无 DDL，优先配置对象）；补测试。
- **验收**：AC-06。

### PTOM-05 workflow 定义、Run 与触发

- **规则**：
  1. 定义唯一键 = `(workflow_key, version)`；节点在 `task_template`，边在 `workflow.edges`；发布 `publish_workflow` 必须调用 `assert_definition(nodes, edges)` + `assert_trigger(trigger_kind, trigger_expr)` + `_assert_actions_registered(node_contents)`，任一失败拒绝落库、不留半成品版本。
  2. 现有结构校验（必填键、节点/step 唯一、主干与分支块、父引用存在、边端点存在、`when` 值域、自环/重复边、跨块合并非法、成环、输入模板引用）**不得降级**；新增节点键/边属性必须同步校验器与测试。
  3. `workflow_run` 不建 `status` 列：进度只经 `run_progress` 派生（empty/pending/in_progress/done/failed）；`definition_snapshot` 必须深拷贝（json round-trip），在途 Run 不读新版本定义。
  4. 触发 `manual/schedule/event/api`；`event` 触发必须带 `idempotency_key`（唯一约束 `uq_run_idempotency`），同一事件只起一个 Run；`manual/schedule/api` 不写幂等键。
  5. 编排引擎职责边界：用于"跨任务编排"（节点→任务克隆、依赖求值、补偿/跳过、进度派生）；**不承载**业务单据状态机、**不承载**业务审批判定、**不承载** HCM 业务流程状态（后者属 `process_instance`）。
  6. `workflow` 定义对象与 `work_definition`（工艺路线/服务模板）不得互相替代：前者编排任务节点，后者描述工艺/服务作业标准。
- **现状证据**：`workflow_definition.assert_definition` 校验覆盖较完整（含成环/输入模板引用；见 `test_workflow_definition_all.py`）；`workflow_store.publish_workflow` 在写库前调用 `assert_definition` + `assert_trigger` + `_assert_actions_registered`（L302-309）；`workflow_engine.py` 快照深拷贝与无状态 Run；生产调用方仅 fulfillment 编排等。
- **要求**：M0-M2 文档化判别树；补守卫：① `workflow_store.publish_workflow` 必须经 `assert_definition` + `assert_trigger` + 动作注册校验（补/固化测试，证明非法定义不落库）；② `workflow_runs` 表不得出现 status 列（schema lint/测试）；③ 新增编排消费者必须登记到本规格/架构文档。
- **验收**：AC-07。

### PTOM-06 process_instance 与 workflow_run 的判别与互斥

- **规则**：
  1. 命名与职责：`workflow_run` = 「编排运行实例」；`process_instance` = 「业务流程实例」。对外/UI/文档必须带限定词，不笼统称"流程实例"。
  2. 两者互不写入：`process_instance` 不得创建/更新 `workflow_run`；`workflow_run` 不得更新 `process_instance` 状态。需要联动时通过 `doc_ref_type/doc_ref_id` 弱引用 + 显式领域动作。
  3. `process_instance` 的 13 态业务状态机保留为唯一业务状态源；其审批能力按二选一决策（M2 前完成）：① 外包给通用审批引擎：调 `ApprovalTaskService` 建 `tasks(type='approval')`，审批结果驱动 `process_instance` 迁移；② 保留自审：必须在 `APPROVAL_DECISION_REGISTRY` 登记豁免理由，审批动作写统一 `audit_logs`/领域事件，并在任务中心提供只读投影或明确声明不可见。
  4. `journey_task` 是 `process_instance` 的任务明细子表，`is_blocking` 是离场阻断唯一真源；不得将其晋升为第二套执行任务系统（按 PTOM-02 存量登记）。
- **现状证据**：`process_instance.yaml` 头部明确 workflow_run 不能承载业务四态，故新建；13 态；REGISTRY 已登记 `custom_domain_approval`；`journey_task.yaml`。
- **要求**：M2 前输出决策记录（含影响面/不选另一项理由）；守卫禁止 `process_instance_service` 引用 `workflow_engine.start_run`/`advance_run` 或反向。
- **验收**：AC-08。

### PTOM-07 step 术语隔离

- **规则**：
  1. 不新增通用 `step` 对象/表；"步骤"只是一个概念角色。
  2. 四类规范命名与归属：

     | 概念 | 规范名 | 归属对象/表 | 关键字段 |
     |---|---|---|---|
     | 工作流节点 | workflow_node | `task_template`（`workflow_id+version`） | `node_id/step_number/parent_step_number/group_name` |
     | 审批阶段/步骤 | approval stage / step | `approval_policy_steps` + `tasks.stage_no` | `stage_no/step_no/action_type/routing_json` |
     | 作业/工序 | operation | `work_definition_operation` / `work_order_operation` | `seq / resource_group / qty_*` |
     | 案例阶段 | case stage | `cases.stage` + `case_types.stages` | `triage/disposition/verification ...` |

  3. 禁止跨聚合以裸 `step_no` 做外键或联动（例如用 `approval_policy_steps.step_no` 直接匹配 `task_templates.step_number`）。
  4. 文档与字段 description 统一：`task_template` 字段可保留 `step_number` 兼容，但对外描述称"工作流主干节点编号"；`approval_policy_steps.step_no` 描述称"同一阶段内步骤号"；`work_order_operation.seq` 描述称"工序序号"。
- **现状证据**：五处 step 落点（见 §2.1；另有 `calc_procedure_step` / `rollout_steps` 属各自域，不计入本对象域）。
- **要求**：M3 批量修 schema/文档描述与术语表；加 lint：新增 schema id 含 `_step` 必须登记归属或说明豁免。
- **验收**：AC-09。

### PTOM-08 case 闭环边界与来源治理

- **规则**：
  1. `case` 永不直接写账：数量/金额后果必须落 `case_action`，经 `executor_key` 领域执行器执行。**库存/账务过账**事务必须 `source_doc_type='case_action'`、`source_doc_id=action.id`（`inventory_case_executor.py` 唯一过账口；幂等键 `case_action:<id>`）；**派生单据**（如补发 delivery）由领域执行器自定来源口径（`case_service_grc.py` 用 `source='case', source_doc_type='case', source_doc_id=case.id`；`delivery_discrepancy.py` 用原交付 `source_doc_type=SOURCE_DELIVERY`），但必须保证 `case_action` 单次执行幂等与可追溯，不得要求所有派生单据统一改成 `case_action`。
  2. 单一来源：`cases.source_object_type/source_object_id` 是唯一来源真源；切换/多来源通过 `case_link`（限定 relation 枚举）或新开关联案；禁止同时写 `case.source_*` 与 `case_link` 表达同一关系。
  3. 开案校验：`case_types.source_object_types` 白名单必须包含来源类型；同一 `(source_object_type, source_object_id, case_type_code)` 未关闭案复用，不重复开。
  4. `task_exception` ↔ `case` 0..1 升级：现场闭环（reallocate/adjust/reserve_release/return_to_stock/manual_review）不建案；`escalate_case` 必带 `case_id` 且双向一致；多异常聚合到同一案通过异常侧 `case_id` 表达，不在 case 侧存异常列表。
  5. `case_type.workflow_key` 必须闭环（M2 决策）：① 接线：开案后按 `workflow_key+workflow_version` 启动 `workflow_run` 生成阶段任务（任务 `doc_ref_type='case'`、`doc_ref_id=case.id`），并在案详情展示 Run 进度；② 或标 `deprecated` 并移除该字段声明，禁止保留悬空能力声明。
  6. `case_type.config` 与 `allowed_action_codes` 语义分离：`allowed_action_codes` 仅 `case_action` 执行器码；服务台动作白名单在 `case_type.config.allowed_actions`，不可互相写入。
  7. `case_message` 唯一写入 = `CaseService`/服务台内核；工单消息不进入 `notification_inbox` 未读计数（需要动作的通知走 message 平台派生任务）。
- **现状证据**：`case.yaml` 注释单一事实；`research-task-exception-case` §2 三层分工；`spec-wms-task-exception-case-seam` AC-13/14/15；`case_type.workflow_key` 仅 `case_kernel/config.py` 解析进 `CaseTypeConfig`、无运行时消费；`inventory_case_executor.py` L17/L137 过账来源固定 `case_action`；`case_executors/case_service_grc.py` L149-155 派生 delivery 用 `source='case'`；`case_service._recompute_totals` 由 `case_lines` 汇总 totals；`helpdesk.py` D-B6-25/26。
- **要求**：M2 完成 `workflow_key` 决策与实现（含测试：开案→Run→任务→案进度可见）；M0 守卫固化：① 库存/账务过账 `source_doc_type='case_action'`（现有 `test_task_exception_case.py` EX-22 已断言，保持）；② `source_object_types` 白名单；③ 派生单据来源须为合法领域对象且 action 幂等可追溯；④ `cases.total_*` / `qty_dispositioned` 只能由服务重算，禁止头表直写。
- **验收**：AC-10、AC-11。

### PTOM-09 审批流单一事实与例外治理

- **规则**：
  1. **接入判据唯一**：BO YAML 顶层 `approval.table` 非空即"可审批"；禁止代码/注册表另维护对象清单（派生 `decision_actions` 默认 `{bo}.approve/{bo}.reject` 或显式声明）。
  2. **定义**：`approval_policies`（`scope_bo / trigger_action / task_type / version / priority / effective_from`）+ `approval_policy_steps`（`stage_no / step_no / approver_type / approve_mode / action_type / routing_json / sla_hours / min_amount / max_amount`）+ `approval_policy_conditions`；奖励规则 `ORDER_BY = priority DESC, effective_from DESC, id DESC`，默认 `first`。
  3. **运行态唯一真源**：`tasks(type='approval')`；策略快照冻结在 `tasks.inputs.policy_snapshot`（含 `policy_version / steps / conditions_explain / metrics`），在途任务不回写；决策只读快照。
  4. **投影纪律**：单据 `approval_status` 是审批/领域投影维护的只读缓存；**写面并非单一路径**（`meta/services` 30 文件命中）：通用审批投影（`generic_action` 的 `approval_status` target / `approval_flow` 回退 / `document_approval_gate`）+ 领域投影点（`transfer_order_service`、`rebate_settlement_service`、`expense_projection_service`、`sales_quotation_actions`/`sales_quotation_guard_interceptor`、`supplier_award_service` 等），新增业务服务不得自行直写。读面分两类：① 业务前置/规则/展示可读（如 `sales_quotation` R-SQ-8「接受前 approval_status ∈ {not_required, approved}」、`domain_rules.py` 条件），② **禁止**替代 `tasks` 做审批判定或权限判断（`task_withdraw.py` 明确不读）。现状无独立投影守卫（旧 `test_approval_status_projection.py` 无源码），M0/M1 补：写/读白名单由 PT-09 `--emit-baseline` **全量扫描生成基线并人工逐条审核**（不得只登记 generic_action/approval_flow 或 R-SQ-8 占位），新增判定性读或新写点需评审。
  5. **决策协议不可绕过**：`POST /api/v1/tasks/<task_id>/decision`；四眼（基准 = 任务 `created_by`）、`effect_key = hash(task_id, attempt)` 幂等、先生效后归位、失败语义 409/502/500 均固定。
  6. **通用能力边界**：阶段推进（`tasks.stage_no`）、参与者/会签（`task_participation`）、改派/加签、委托（`task_delegations`）、SLA（`task_slas`）、取人 resolver 属任务通用能力；审批专属仅 4 钩子（条件对象、`approval_status` 投影、`{bo}:approve` 权限、decision_actions）。
  7. **提交/撤回 handler 派生化**：按 DTBO-07 方向，`approval_handlers.py` 静态单据映射最终由 YAML `approval:` 声明派生（特殊策略用 `withdraw_strategy` 声明）；M1 至少完成新增对象不新增静态映射。
  8. **治理控制面审批独立**：`governance_approval_requests/decisions` + `ApprovalService` 仅用于变更控制面（quorum/plan_hash/过期/SoD/Agent 不可审批）；禁止业务域复用其表或 API 做业务审批；文档/菜单统一称「治理审批」。
  9. **自审登记治理**：`APPROVAL_DECISION_REGISTRY` 保留为豁免登记表：
     - 新增审批候选必须接通用引擎或在 REGISTRY 登记（由守卫 G3 校验）；
     - 每个 `custom_domain_approval` 必须补充「审批事件写入 `audit_logs` 或领域事件」与「任务中心只读投影/明确不可见」两列说明；
     - `process_instance`、`inventory_count`、`rate_table` 等强耦合对象可保留域内状态机，但不得静默绕过统一审计。
  10. **豁免分类处置（M1 输出）**：见附录 B，逐项给出 接通用引擎 / 保留自审+留痕 / 非审批动作 / 子表继承 / 外部同步豁免 五类结论。
- **现状证据**：31 个 YAML `approval:`；REGISTRY 18 项；审批候选守卫 `test_domain_rule_config_guards.py::test_approval_decision_registry_covers_all_candidates`（断言 REGISTRY=18 + 候选全覆盖，放行面 `NON_APPROVAL_DOMAIN_ACTIONS`）；`approval_handlers.py` 提交 8 / 撤回 6；`approval_policies` 迁移谱系 v178 建表 → v278 扩 `task_type/stage_no/action_type/routing_json` + 唯一键 `(policy_id, stage_no, step_no)` → v585 租户 → v608 条件模式 → v634；`approval_status` 写面 `generic_action.py`、读面 `domain_rules.py` / R-SQ-8；M5 通用任务引擎已验收；PF-02 已列费控收敛项。
- **要求**：M1 完成附录 B 分类与费控提交入口收敛（`expense_service`/`expense_advance_service` 删除自写 `_create_approval_task`）；扩展既有 G3 守卫（候选覆盖 + 投影读写）；`approval_handlers` 派生化路径登记；REGISTRY 计数断言随 M1 分类结论同步更新（不洗绿）。
- **验收**：AC-12、AC-13。

### PTOM-10 事件五分账与统一事件信封

- **规则**：

  1. **五分账唯一职责表**（新增事件对象前先查此表；禁止新开未登记账本）：

     | 账/流 | 语义（实测字段依据） | 唯一写入口 | 幂等/引用口径 | 保留/特性 |
     |---|---|---|---|---|
     | `audit_logs` | **通用审计流水**：`log_category` 区分字段级 old/new、操作、状态、Agent 调用（`agent_*`）；含 `log_level/action/trace_id/transaction_id/change_set_id/reason_code/status` | `AuditService` / action audit / agent audit | `(object_type, object_id)` + `trace_id/transaction_id`；不得用其他事件反推字段历史 | 合规审计，长期 |
     | `change_events` | 业务对象变更事件 → 订阅 → 通知投递（站内/Webhook/IM）；`audit_log_id` 关联审计流水 | `ChangeNotificationService.publish_event`（状态由 `change_event_dispatcher.aggregate_event_status` → `update_event_status` 写；`notification_reconcile` 对账） | `object_type + object_id(int)`；`status/status_entered_at/retry_count/delivered_at` 是投递聚合的**物化投影**（status 枚举 `pending/processing/delivered/failed`；无 `status_reason` 列，聚合返回的 reason 不落库）；无 `trace_id/actor/occurred_at`（只有 created_at） | 保留期 180 天（`retention_until`，可归档） |
     | `event_outbox` | 跨应用集成事件（at-least-once + 死信）；DDL：`event_id/event_name/source_app/entity/entity_id(int)/payload/status(pending|delivered|dead)/attempts/last_error/transaction_id/created_at/delivered_at/dedupe_key/next_retry_at/dead_at` | `OutboxInterceptor` / `enqueue_event` | `event_id` + `dedupe_key`（部分唯一 `ux_outbox_dedupe`）+ 消费端幂等；事件名需 app.yaml `events.publish` 声明 | 与业务写同事务；缺 actor/occurred_at/trace_id/subject(str)（信封差距，附录 D） |
     | `task_events` | 任务生命周期 + 执行事实（created/status_changed/hold/release/confirm/production_report/exception_report/asset_confirm/...）；字段含 `actor/actor_kind/trace_id/occurred_at/doc_ref/payload` | `record_task_event` / `record_transition`（历史存量另有 3 服务 4 处直插，M2 迁移） | 任务 id + event_type + doc_ref（局部唯一）；`event_type` 需登记 | append-only，不可删 |
     | `task_worklogs` | `task_events` 配对执行审计（transition/bo_call/agent_tool/heartbeat/note）；字段含 `event_id/trace_id/occurred_at/doc_ref` | `record_transition`（同事务配对） | `event_id` 配对 | append-only；定位见 PTOM-03 |
     | `service_events` | 服务/SLA 事件流（work_order/service_request/task 等通用主体）；字段含 `subject_type/subject_id(str)/idempotency_key/dedupe_key/occurred_at/actor` + 旧 `work_order_id` | 多领域 writer：`work_order_service`（SLA）/ `shared_service_sla_service` / `service_acceptance_service` / `service_acceptance_facts` / `shared_service_common`（登记基线，M2 固化名单） | `(subject_type, subject_id)` + `idempotency_key/dedupe_key` | append-only，驱动 SLA 里程碑；`sales_order_schedules.accepted_*`（`accepted_qty/accepted_at/accepted_by/acceptance_evidence_ref`）是它经 ServiceAcceptanceService 的物化只读投影 |

  2. **统一事件信封**（新写入/新表必须包含）：`event_id`（uuid/自增可）、`event_name`（模式 `snake_case` 或 `domain.snake_case`，≤64）、`occurred_at`、`actor`（user/agent/system）、`subject_type`、`subject_id`（**string**）、`trace_id`、`idempotency_key`、`payload`（JSON）。老表按附录 D 映射现状差距（`task_events`/`task_worklogs`/`service_events` 已近信封；`change_events` 缺 trace/actor/occurred_at；`event_outbox` 缺 actor/occurred_at/trace_id/subject(str) 且 `entity_id` 为 int）；新写入必须在 `payload` 补齐可映射字段或随独立 migration 补列；禁止新增无信封事件表。
  3. **弱引用统一**：跨账本主体引用统一用字符串 `(subject_type, subject_id)`（或 `(doc_ref_type, doc_ref_id)`）；新代码禁止 int `object_id` / `entity_id` 跨账；`task_events.doc_ref` 与 `change_events.audit_log_id` 保留兼容；新写入必须同时能定位 subject（`doc_ref_type/doc_ref_id` 或约定编码/payload）。存量 int 列适配清单登记基线只减不增。
  4. **唯一写入口**：业务服务不得直插 `change_events / task_events / task_worklogs / event_outbox / service_events`（除已注册的 writer/适配器）；`task_events` 现存 3 个服务 4 处直插须迁移：`work_execution_service` L2576/L3089、`production_reporting_service` L1371（`EVENT_TABLE` 常量→`production_report`）、`asset_task_service` L194（raw SQL `% EVENT_TABLE`→`asset_confirm`）；守卫扫描服务层 `INSERT INTO <事件表>`（含模块常量表名/格式化 SQL）非注册 writer 即红（基线只减不增）。
  5. **事件命名登记**：平台保留事件必须进 `meta/core/event_names.py::ALL_EVENTS`；应用自定义事件在 `app.yaml` `events.publish` 声明、启动期 `EventContractRegistry.validate()` 校验；运行期禁止拼未登记事件名。
  6. **跨账关联**：以 `trace_id` + `(subject_type, subject_id)` 串联；同一业务事务内业务写与 outbox/change_event 同事务；通知投递异步（worker 轮询 + 重试 + 死信），不在请求线程做网络投递。
  7. **事件状态物化投影**：`change_events.status/status_entered_at/retry_count/delivered_at` 是投递集合聚合的物化列（`status` 枚举 `pending/processing/delivered/failed`；**表无 `status_reason` 列**，聚合函数返回的 reason 仅用于对账/日志，不落库），唯一写方 = `change_event_dispatcher`（`aggregate_event_status` → `update_event_status`），`notification_reconcile` 按同一规则对账 `event_status_mismatch`；其他 worker 禁止直接改事件状态。`sales_order_schedules.accepted_*`（`accepted_qty/accepted_at/accepted_by/acceptance_evidence_ref`）同理，唯一写方 = `ServiceAcceptanceService`（按事件汇总重算、禁止 `+=`），`sales_order_guard_service` 以 `_SERVICE_ACCEPT_FIELDS` 守护只读。
  8. **审计账不套业务事件信封**：`audit_logs` 是通用审计流水（字段级 + 操作/审批/Agent），跨账关联靠 `trace_id/transaction_id`，不作为业务事件总线；`audit_logs` 与 `change_events` 通过 `change_events.audit_log_id` 关联，禁止复制一份字段历史。
- **现状证据**：§2.2 #6/#7/#8/#18/#21/#22/#23/#24/#26；`change_events` 单一事实矩阵（消息平台 spec §4.3）；`event_outbox` DDL（同事务/at-least-once/死信/dedupe_key）；`event_names.py` 词表；`change_event_dispatcher.py`/`notification_reconcile.py`；`service_acceptance_service.py`/`sales_order_guard_service.py`。
- **要求**：M0 输出事件五分账 + 信封契约（含附录 D 差距映射）并在 core 提供轻量校验函数（供新事件表/新写入复用）；M2 完成 `task_events` 直插迁移、词表统一、`service_events` writer 名单登记；守卫 G2。
- **验收**：AC-14、AC-15。

### PTOM-11 task_kind 枚举治理

- **规则**：
  1. 值域唯一真源 = `task.yaml` `task_kind.enum_values` + `enum_type_id=task_kind` 种子；**字段描述中的数量必须与枚举实际一致**（当前 43 vs 51），建议改为自动生成/ lint 校验，不手写数量。
  2. 命名规范：统一小写 `snake_case`；存量 5 个大写值（`SELF_EVAL / MANAGER_EVAL / PARTICIPANT_FEEDBACK / EMPLOYEE_ACK / APPROVAL`）M3 决策：改为小写并保留兼容别名，或标 `deprecated` 并在新流程中替换（绩效评估链路需 owner 确认）。
  3. 语义分桶（M3 输出清单并冻结新增）：
     - 作业动作（WMS/MES/资产/服务/验收/采集）：保留；
     - 门店动作（store_* / pickup_* / replenish 等）：保留并归属零售场景包；
     - 渠道异常与运营提醒（`channel_*` / `offline_conflict` 等）：评估迁出 `task_kind`，改为异常事件/消息/独立 profile；迁移前冻结新增；
     - 绩效评估（大写 5 值）：属 HCM 绩效任务，评估是否纳入 `task_kind_profile` 或下沉为绩效域任务类型；
     - 共享服务（`service_review / quality_inspection / rectification`）：接入 `task_kind_profile` 并确认移动端/桌面端配置。
  4. 准入：新增 `task_kind` 必须同时提供：① `task_kind_profile` 配置行（若为作业类，含 `category / transaction_profile / result_profile / allowed_doc_ref_types`，移动端再给 `mobile_enabled/mobile_profile/offline_allowed`）；② 命名合规；③ 若前端需要展示，走 profile 而非代码白名单。
  5. 禁止代码硬编码 kind 清单或 if-kind 分支；前端常量 `MOBILE_TASK_KINDS` 按 `spec-unified-task-mobile-execution-2026-12-04` 已规划删除。
- **现状证据**：`task.yaml` 51 值（含 5 大写、17 个 `channel_*`）；描述 43；`task_kind_profile` 配置化与 `test_task_kind_governance.py` 守卫。
- **要求**：M3 输出分桶清单 + 命名迁移方案；M0 先修描述漂移并加计数/naming lint。
- **验收**：AC-16、AC-17。

### PTOM-12 守卫与门禁清单

- **原则**：全部门禁复用现有入口（`schema_lint` / `metadata_gate` / `test.py` / `scripts/gen_specs_index.py --check`）；基线/白名单只减不增；豁免必须登记 `owner/reason/expires_on`；不得为过门禁抬高基线。

| 编号 | 守卫 | 实现位置（建议） | 拦截对象 |
|---|---|---|---|
| G1 | 任务类表写入扫描（含 wrapper/常量表名） | `meta/tests/architecture/test_task_derivation_guard.py` 扩写 | 白名单外 `tasks` / `*_tasks` 写入；`journey_tasks` 语义扩展 |
| G2 | 事件表直插扫描 | 新增 `meta/tests/architecture/test_event_write_entry_guard.py` | 非注册 writer 直插 `task_events/task_worklogs/change_events/event_outbox/service_events`（基线只减不增） |
| G3 | 审批候选登记扫描（扩展现有） | 扩展 `meta/tests/architecture/test_domain_rule_config_guards.py::test_approval_decision_registry_covers_all_candidates` | 新增 `approval.table` 或 approve/reject 动作但未接通用引擎且未登记 REGISTRY；`NON_APPROVAL_DOMAIN_ACTIONS` 白名单只减不增；REGISTRY 计数随分类结论同步（不洗绿） |
| G4 | 状态元数据一致性 | 复用 DTBO 状态机契约 / `test_layering_contract` 等 | `states` 与 `status` 枚举不一致；新增状态无迁移边/终态分类 |
| G5 | 对象归属注册 | 新增 `meta/tests/architecture/test_object_model_registry.py` | 新增 id 含 `step / task / case / workflow / process_instance / governance_approval` 类对象未登记本规格 |
| G6 | task_kind 词表 | 扩展 `meta/tests/architecture/test_task_kind_governance.py` | 新增值缺 profile；大小写违规；描述计数漂移 |
| G7 | case 边界 | 复用/扩展 `test_task_exception_case.py`、case kernel 测试 | 库存过账来源非 `case_action:<id>`；派生单据来源非法/不可追溯；`source_object_types` 白名单外开案；`cases.total_*` 被直写；workflow_key 悬空（若选择接线） |
| G8 | 规格索引一致 | `python scripts/gen_specs_index.py --check` | 新增 spec 未刷新 INDEX |
| G9 | 审批投影读写纪律 | 新增 `meta/tests/architecture/test_approval_projection_guard.py`（替代已无源码的 `test_approval_status_projection`） | `approval_status` 非审批写面直写；审批判定/权限读 `approval_status`；业务前置读未登记（读面白名单） |
| G10 | 对象结构契约（§11 OC-01..OC-08） | `meta/tools/ptom_gate.py` 的 OC checks + `meta/tests/architecture/test_object_contract_guard.py` | 对象未登记 archetype / 非法 id_strategy / 多态引用未成对或未登记 / 有生命周期无 states 且无 no_fsm / 派生字段无 redundancy / 公共列或扩展键越界 / 血缘缺失 / 旁支任务未登记 legacy_target |

- **验收**：AC-18（每条守卫有正向 + 失败路径用例，且 mutant 自测：删规则/改期望必须 FAIL）；OC-01..OC-08 同样纳入 AC-25–AC-29。

---

## 5. 单一事实矩阵（SSOT）

| # | 事实 | 唯一真源 | 投影 / 快照（只读） | 禁止 |
|---|---|---|---|---|
| 1 | 任务身份、状态、执行人 | `tasks` | 任务中心列表 / `task_inbox` API 只读派生（**无 task_inbox 表**，见 `task_query.py`） | 子类型表或领域表另存任务状态副本 |
| 2 | 任务执行语义 | `task_kind_profiles` | 前端展示、移动端步骤 provider | 前端 kind 白名单、服务 if-kind 分支 |
| 3 | 任务物理事实 | `warehouse_tasks` / `production_tasks` / `asset_tasks` | 任务详情 | 用 `tasks.inputs` JSON 承载核心事实 |
| 4 | 任务生命周期事件 | `task_events`（含 actor/actor_kind/trace_id/occurred_at/doc_ref/payload） | OCED 导出、任务时间线、hold 派生视图 | 业务表另记执行日志；服务直插 |
| 5 | 任务执行审计配对 | `task_worklogs`（event_id/trace_id/occurred_at/doc_ref；无 doc_ref_type/id） | 审计查询（待补消费点） | 改/删历史；与 task_events 不同步写入 |
| 6 | 工作流定义 | `workflow` + `task_templates`（`workflow_key+version`） | `workflow_runs.definition_snapshot` | 修改历史版本；在途 Run 读新版本 |
| 7 | 编排运行进度 | `run_progress` 派生 | 编排 UI | `workflow_runs` 落 `status` 列 |
| 8 | 业务流程状态 | `process_instances.state` | 任务中心/流程详情只读投影 | `workflow_run` 承载业务态；两表互写 |
| 9 | 派工状态/执行人 | `task_groups.status` + 组 executor 默认值 | 进度读时聚合 | 组存 `completed_count`；组执行人复制到任务 |
| 10 | 案例生命周期/阶段 | `cases.status` + `cases.stage`（`case_types.stages`） | 队列、看板 | `case_action` 状态反推 case 状态；status 兼任 stage |
| 11 | 案例来源 | `cases.source_object_type/source_object_id` | 案详情来源 | 同时写 `case_link` 表达同一来源 |
| 12 | 案例处置与数量后果 | `case_actions`（处置决策）+ `inventory_case_executor` 过账的 `inventory_transactions`（`source_doc_type='case_action'`） | `cases.total_qty/total_amount` = **`case_lines` 汇总**物化投影（`_recompute_totals`）；`case_lines.qty_dispositioned` = executed disposition `case_actions` 汇总物化投影 | `cases` 头直写 totals/库存后果；要求非库存派生单据统一 `source_doc_type='case_action'` |
| 13 | 审批接入 | BO YAML `approval:` | 派生 decision_actions、审批配置 | Python 对象清单常量 |
| 14 | 审批策略定义 | `approval_policies(+steps+conditions)`（v178/v278/v585/v608/v634；唯一键 policy_id+stage_no+step_no） | `tasks.inputs.policy_snapshot`（含 policy_version） | 运行期改策略回写在途任务；策略表与 YAML 双写对象清单 |
| 15 | 在途审批事实 | `tasks(type='approval')` | 单据 `approval_status` 只读缓存（审批写面维护；业务前置/规则/展示可读，如 R-SQ-8） | 用 `approval_status` 替代 `tasks` 做审批判定或权限判断；业务服务直写该列 |
| 16 | 治理控制面审批 | `governance_approval_requests/decisions` | 控制面视图 | 业务审批复用其表/API |
| 17 | 审计流水（字段级+操作/审批/Agent） | `audit_logs`（`log_category` 区分；`trace_id/transaction_id` 关联） | — | 用 `change_events` 反推字段历史；把 audit_logs 当业务事件总线 |
| 18 | 业务变更通知 | `change_events` + `notification_deliveries` | `change_events.status/status_entered_at/retry_count/delivered_at` = deliveries 聚合的**物化投影**（`status` 枚举 `pending/processing/delivered/failed`，dispatcher 写、reconcile 校验；无 `status_reason` 列）；`audit_log_id` 关联审计 | 非 dispatcher 直改事件状态；忽略投递记录；复制一份字段历史；杜撰 `status_reason` 列 |
| 19 | 跨应用集成事件 | `event_outbox`（event_id/event_name/payload/dedupe_key 部分唯一/transaction_id；status pending/delivered/dead） | 消费端（幂等去重） | 用 `change_events` 替代集成契约；无 dedupe_key 时跳过消费端幂等 |
| 20 | 服务/SLA 事件 | `service_events`（append-only；writer：work_order_service / shared_service_sla_service / service_acceptance_service / service_acceptance_facts / shared_service_common） | SLA 里程碑结算；`sales_order_schedules.accepted_qty/accepted_at/accepted_by/acceptance_evidence_ref` = ServiceAcceptanceService 物化只读投影（guard 只读守护） | 改写历史事件；无主体事件；非登记 writer 直写 |
| 21 | 事件名 | `event_names.ALL_EVENTS` + `app.yaml events` | 启动期校验 | 运行期拼未登记事件名 |
| 22 | 案例类型配置 | `case_types` | 展示/校验 | 动作执行器元数据落表 |
| 23 | 工艺/服务作业定义 | `work_definitions` + operations | 路由/展示 | 与 workflow 编排混用 |
| 24 | 项目计划节点 | `project_tasks` | 项目树/派生视图 | 直接生成 `tasks` 或挂工序 |
| 25 | 后台作业执行账 | `task_runs` | 只读监控 | 当作业务任务状态源 |
| 26 | 平台流程/任务对象边界 | 本规格（PTOM） | 各域 spec 引用 | 各域私下新增"任务/步骤/事件"平行对象 |
| 27 | 工作流定义校验/触发闸门 | `workflow_definition.assert_definition` + `workflow_trigger.assert_trigger` + 动作注册校验 | publish 结果（拒绝落库） | 绕过 `publish_workflow` 直接 INSERT `workflows/task_templates` |
| 28 | 审批投影读写纪律 | `approval_status` 写面白名单（审批投影）+ 读面登记（业务前置/展示） | 单据 `approval_status` 缓存 | 非审批路径直写；审批判定/权限读缓存 |
| 29 | 案例派生单据来源 | 领域执行器各自口径（inventory→`case_action`；grc 补发→`case`；delivery→原交付） | 派生单据 + `case_action` 幂等键 | 把非库存派生单据强行改为 `source_doc_type='case_action'` |
| 30 | 单据验收字段投影 | `service_events`（唯一写方 `ServiceAcceptanceService`） | `sales_order_schedules.accepted_*` / `sales_order_guard_service` 只读投影 | 其他服务直写 accepted_* |
| 31 | 审批候选登记与豁免 | `APPROVAL_DECISION_REGISTRY`（17） + `NON_APPROVAL_DOMAIN_ACTIONS` | `test_domain_rule_config_guards.py` 断言 | 扩大白名单放行新审批实现 |
| 32 | 对象结构角色（archetype） | `ptom_governance.objects`（§11.1） | 文档/门禁可见；对象归类唯一 | 新增 schema 未登记 archetype；一对象多角色 |
| 33 | 跨层弱引用标准 | `(subject_type, subject_id)` 或 `(doc_ref_type, doc_ref_id)`（§11.2 OC-03） | 存量 8+ 套多态命名 aliases 基线（只减不增） | 新增第二套 `*_type/*_id` 命名；新增 int 多态跨账引用 |
| 34 | 状态机声明与派生状态 | 每对象 `states` 或 `no_fsm`/`definition_lifecycle`；派生状态 = `semantics.redundancy` | `state_field_policies` / `state_contract.field_overrides`（process_instance `state`） | 状态枚举无 states；影子状态列；派生字段无声明 |
| 35 | 对象身份与公共列/扩展字段 | `object_contract.common_fields` + `extension_profiles`（§11.4） | 生成器注入差异入基线；canonical JSON 键 `meta/inputs/outputs/config` | 新对象缺公共审计列；新增同义 JSON 列 |
| 36 | 定义→实例血缘 | `workflow_run`（`definition_snapshot`）+ `tasks` template/version 固定键（§11.2 OC-07） | 定义/模板/版本快照只读 | 任务/案例执行无定义血缘、直接读最新定义 |
| 37 | 旁支任务定位 | `object_contract.legacy_aux_tasks`（§11.2 OC-08） | `project_task/journey_task/background_tasks` 登记 legacy_target；`task_run` 固定为作业执行记录 | 新增任务表；把 `task_run`/`project_task` 当业务任务状态源 |

---

## 6. 分批实施计划（每批独立 commit、可 revert、DDL 零 diff；元数据驱动细化见 §10、对象结构契约见 §11、任务级 WBS 见 §12）

### M0 文档 + 守卫强化（零 DDL；第一批）

| 项 | 文件 | 动作 |
|---|---|---|
| 规格入索引 | `docs/specs/INDEX.md` | `python scripts/gen_specs_index.py` |
| 任务类表守卫补强 | `meta/tests/architecture/test_task_derivation_guard.py` | 白名单增 `journey_tasks`（存量标注）；扫描 `_tenant_scoped_execute` 等 wrapper 的 SQL 参数位与模块常量表名；加自测 |
| 事件直插守卫（基线） | 新增 `meta/tests/architecture/test_event_write_entry_guard.py` | 扫 `meta/services` 直插事件表（含模块常量表名/格式化 SQL）；登记存量基线（`task_events` 3 服务 4 处：`work_execution_service` L2576/L3089、`production_reporting_service` L1371、`asset_task_service` L194，M2 清零） |
| 审批候选 + 投影守卫 | 扩展 `test_domain_rule_config_guards.py`；新增 `meta/tests/architecture/test_approval_projection_guard.py` | 候选登记（现有守卫；`NON_APPROVAL_DOMAIN_ACTIONS` 只减不增）；`approval_status` 写者白名单 + 读面登记（替代已无源码的 `test_approval_status_projection`） |
| task_kind 词表 lint | `meta/tests/architecture/test_task_kind_governance.py` | 计数与描述一致；小写命名；值必须在 enum_type 种子；新增缺 profile 即红 |
| task_event 词表对齐 | `meta/core/task_event_schema.py`、`meta/schemas/task_event.yaml` | `EVENT_TYPES` 补 `confirm / production_report / exception_report` 等实际值或建立注册表 |
| task_kind 描述修正 | `meta/schemas/task.yaml` | 描述改为不写死数字或写 51（以枚举为准） |
| task_worklogs 定位决策 | 本规格附录 C | 保留/收敛二选一结论 |
| 对象归属守卫 | 新增 `meta/tests/architecture/test_object_model_registry.py` | 新对象 id 关键字登记检查（初期登记基线） |

验证：
- `python d:\filework\test.py --file meta/tests/architecture/test_task_derivation_guard.py,meta/tests/architecture/test_task_kind_governance.py`（及新增守卫文件）
- `python -m meta.tools.schema_lint`
- `python -m meta.tools.metadata_gate`
- `python scripts/gen_specs_index.py --check`

### M1 审批收口（零 DDL）

| 项 | 文件 | 动作 |
|---|---|---|
| 附录 B 分类落地 | 本规格附录 B + `APPROVAL_DECISION_REGISTRY` 注释/字段 | 18 项逐项结论（接引擎/保留自审+留痕/非审批/子表/外部豁免） |
| 费控提交收敛（PF-02） | `meta/services/expense_service.py`、`expense_advance_service.py` | 删除自写 `_create_approval_task`/经理查询，改走 `DocumentApprovalResolver` + `ApprovalTaskService` |
| 自审留痕契约 | 相关自审领域服务（benefit_enrollment / inventory_count / process_definition 等） | 审批动作统一写 `audit_logs`/领域事件；任务中心只读投影或声明不可见 |
| handler 派生化登记 | `meta/services/approval_handlers.py` | 新增单据不新增静态映射；登记 DTBO-07 迁移清单 |
| 治理审批命名/权限边界 | `meta/services/approval_service.py` 文档与权限说明 | 统一称「治理审批」，禁用业务域 import/调用（守卫或 lint） |

验证：费控审批相关测试文件（`meta/tests/service/expense/test_expense_ex02_approval_flow.py` 等）+ `meta/tests/architecture/test_domain_rule_config_guards.py` + 新增 G9 投影守卫 + `test_task_decision_api*` + G3 扩展。

### M2 流程 / 事件 / 案例（零 DDL 优先；若需加列另立 migration）

| 项 | 文件 | 动作 |
|---|---|---|
| 流程实例判别守卫 | `meta/tests/architecture/`（并入 G5） | `process_instance_service` 与 `workflow_engine` 互不 import；文档判别树；`workflow_runs` 无 status 列断言 |
| process_instance 审批决策 | `meta/services/process_instance_service.py` / 本规格决策记录 | 二选一：外包 ApprovalTaskService 或保留自审+留痕+投影 |
| case workflow_key 闭环 | `meta/services/case_service.py`（或新接线模块）、`case_type.yaml`、测试 | 接线启动 workflow_run（`doc_ref_type='case'`）并展示进度；或标 deprecated 删字段声明 |
| task_events 直插迁移 | `meta/services/work_execution_service.py` L2576/L3089 | 改用 `record_task_event`；事件直插基线清零 |
| 事件信封契约落地 | `meta/core/event_contract.py`（或并入 event_names/outbox 校验函数） | 轻量校验函数：event_name/occurred_at/actor/subject_type/subject_id/trace_id/payload；新事件 writer 调用；按附录 D 映射老表差距 |
| 弱引用适配清单 | 本规格附录 D / 基线 JSON | 老表 int `object_id/entity_id` 清单；新代码强制 str；只减不增 |
| service_events writer 登记 + accepted_* 投影守卫 | `meta/tests/architecture/`（并入 G2）/ `sales_order_guard_service` | 登记 5 个 writer 基线；断言 `accepted_*` 只由 `ServiceAcceptanceService` 写 |

验证：`test_task_exception_case.py`、`test_workflow_engine.py`、`test_workflow_definition_all.py`、`test_task_*/test_task_*`、新增 G2/G7 守卫、`test_layering_contract.py`、`schema_lint`（DDL 零 diff 由 schema snapshot 校验）。

### M3 task_kind / step / task_group 收敛

| 项 | 文件 | 动作 |
|---|---|---|
| task_kind 分桶清单与迁移 | 本规格附录 E + `task.yaml` + 种子 | 作业/门店/渠道异常/绩效/共享服务五桶；大写值改名或 deprecated；渠道异常迁出方案（另立 migration） |
| step 术语批量修正 | `task_template.yaml`、`work_order_operation.yaml`、`work_definition_operation.yaml`、`case.yaml` 等描述；`journey_task.yaml` 头部 `blocking_flag`→`is_blocking` | 术语表对齐；文档补充；schema 注释漂移修正（不改结构） |
| task_group↔task_kind 校验 | `task_group_service.py` / 配置对象 | 创建/分配时校验 `group_type` 允许 kind 集合；补测试 |
| case_type.config / allowed_action_codes 防混用 | `case_type.yaml` 描述 + 校验测试 | 两套 action 语义固化；服务台恒空断言 |

验证：对应 service 测试 + `test_task_kind_governance.py` + `schema_lint` / `metadata_gate`（若涉及迁移，单独走 migration 门禁与 `sync_schema --check`）。

---

## 7. 验收标准（AC）

| 编号 | 断言（可执行/可观察） |
|---|---|
| AC-01 | 新增对象能唯一归入五层；跨层引用无互写（守卫/测试覆盖至少 workflow_run↔process_instance、case↔task）。 |
| AC-02 | 白名单外任务类表写入被 G1 拦截；`journey_tasks` 已登记且标注非执行实例；wrapper（`_tenant_scoped_execute`）绕过用例被 G1 FAIL。 |
| AC-03 | 服务层 `INSERT INTO tasks`/`ds.insert('tasks')` 非豁免文件即红；`child_task.ensure_task` 仍是唯一派生入口。 |
| AC-04 | `task_events` 在 `meta/services` 无直接 insert（基线清零）；事件类型词表与 YAML 描述/索引一致。 |
| AC-05 | 任务状态机测试：11 态合法/非法迁移、守卫 fail-closed、`states` 与 `TASK_STATUSES` 一致性通过；`task_worklogs` 定位决策有书面结论。 |
| AC-06 | `task_group` 不存进度计数；组 executor 不复制到任务；`group_type↔task_kind` 非法组合被拒。 |
| AC-07 | workflow 发布前 `assert_definition` + `assert_trigger` + 动作注册校验必跑；非法边/环/模板引用/未注册触发器/未注册动作被拒且不落库；`workflow_runs` 无 status 列；Run 进度派生测试通过。 |
| AC-08 | `process_instance` 与 `workflow_run` 互不调用/互写（守卫）；`process_instance` 审批决策记录在案并有对应测试或投影。 |
| AC-09 | 新增 schema 含 `_step` 被 G5 要求登记；四类 step 术语表在相关 YAML description/文档中一致；`journey_task.yaml` 注释 `blocking_flag` 改为 `is_blocking`。 |
| AC-10 | 库存/账务过账事务 `source_doc_type='case_action'` + `source_doc_id=action.id` 断言通过（EX-22）；重复 execute 幂等（仍 1 笔）；`cases` 头零直接过账，`total_*`/`qty_dispositioned` 仅服务重算；非库存派生单据（grc→case、delivery→原交付）来源合法且可关联 action 幂等。 |
| AC-11 | `case_type.workflow_key` 已接线（开案→Run→任务→进度）或已移除/deprecated，无悬空声明。 |
| AC-12 | 新增 `approval.table` 对象未登记 REGISTRY 且未走通用引擎被 G3 拦截；`approval_status` 写者白名单与读面登记守卫 G9 通过（审批判定/权限禁读；业务前置/展示白名单可读）。 |
| AC-13 | 18 项 REGISTRY 均有分类结论与留痕/投影说明；费控不再自写 `_create_approval_task`；治理审批无业务域调用。 |
| AC-14 | 事件五分账表写入本规格与相关文档；附录 D 给出 6 张表/流的信封差距映射；新增事件表/写入必须带统一信封字段（校验函数测试覆盖）；`audit_logs` 不套业务信封、`change_events.status` 仅 dispatcher 写。 |
| AC-15 | 服务层直插事件表仅剩基线登记的存量，且基线只减不增；`service_events` writer 名单登记；`event_names` 未登记事件名发布被拒。 |
| AC-16 | `task_kind` 描述计数与实际枚举一致；5 个大写值有迁移/弃用结论；新增值缺 profile 即红。 |
| AC-17 | 前端无 kind 白名单常量（MOBILE_TASK_KINDS 清除）；后端确认路由只读 profile。 |
| AC-18 | 本规格每条守卫有正向与失败路径测试，且 mutant 自测（删规则/改期望必须 FAIL）。 |
| AC-19 | 附录 B 分类后 REGISTRY（18）与 `NON_APPROVAL_DOMAIN_ACTIONS` 白名单联动更新且只减不增；`case_kernel/config.py` 对 `workflow_key` 的解析-only 状态在 Q3 决策后同步（接线消费或移除字段声明）。 |
| AC-20 | PTOM 规则由 `meta/tools/ptom_gate.py` 执行，规则/白名单/注册表全部来自 `meta/config/ptom_governance.yaml` + `ptom_baselines.yaml`（不散落手写常量）；`python -m meta.tools.metadata_gate --steps ptom_gate --strict` 可独立通过/失败，CLI 参数与 `domain_tx_bo_gate` 对齐。 |
| AC-21 | `ptom_baselines.yaml` 经 `BaselineSpec` 校验（owner/reason/expires_on/approved_by/decision_ref），过期、增长、陈旧基线均报错；豁免无审批字段不被接受。 |
| AC-22 | `schema_lint.build_enum_truth` 对多迁移 ENUM 扩展改为累积合并（保留显式删除语义），新增回归测试；`task_kind` 与 `task_event` 词表真源一致（schema enum_values / 配置词表 / 迁移种子），描述计数漂移由 PT-11 拦截。 |
| AC-23 | 新配置声明的每个键（objects/event_ledgers/projection_fields/approval_waivers/task_kind_policy/step_terms 等）都有明确消费方（ptom_gate 或运行期服务），无“声明无人读”的键；若新增 schema YAML 键，同批登记 `declaration_schema.KNOWN_KEYS` + `declaration_consumers.CONSUMERS` 且 `PLANNED` 清空。 |
| AC-24 | 元数据载体边界：跨对象注册表/策略放 `meta/config/ptom_*.yaml`（不污染 schema 声明键，不引入生成物；如新增生成物必须登记 `meta/config/artifact_registry.yaml`）；`semantics.redundancy` 仅用于已确认的投影字段且不改变现有写入路径。 |
| AC-25 | 所有 schema 对象在 `ptom_governance.objects` 登记 `archetype`（§11.1 枚举）与 `id_strategy`；新 schema 未登记被 OC-01/OC-02 拦截；1:1 子类型统一 `task_id` 共享主键或列入 `asset_task` 存量例外基线（只减不增）。 |
| AC-26 | 生命周期对象具备 `states`（含初始/终态标记）或显式 `no_fsm/definition_lifecycle` 声明；`case_action` 已补 `states`；`process_instance.state/state_changed_at` 由 `state_contract.field_overrides` 声明；派生状态（workflow_run 进度/task_group 进度/cases totals/accepted_*）均有 `semantics.redundancy` 声明，无影子状态列；OC-04 通过。 |
| AC-27 | 多态引用契约：新代码只使用 canonical pair（`subject_type/subject_id` 或 `doc_ref_type/doc_ref_id`），所有 `*_type/*_id` 成对且登记；存量 8+ 套命名入 `reference_contract.aliases` 映射基线（只减不增）；未新增 int 多态跨账引用；OC-03 通过。 |
| AC-28 | 对象结构契约元数据（`objects` 扩展 + `object_contract.*`）每个键都有消费方（ptom_gate/测试），无“声明无人读”；`object_contract` 不新增 schema YAML 键/生成物；OC-05/06/07/08 对公共列、扩展字段、定义血缘、旁支任务给出基线或迁移目标并通过门禁。 |
| AC-29 | §11 的 OC-01..OC-08 门禁接入 `ptom_gate` 与 `metadata_gate`，每条规则有正向/失败路径与 mutant 测试；OC-09/OC-10 由 PTOM-09/PTOM-10 单一实现承接，不出现两套审批/事件结构检查；OC 例外基线符合 `BaselineSpec`（owner/reason/expires_on/approved_by/decision_ref）。 |

---

## 8. 风险与回滚

| # | 风险 | 缓解 |
|---|---|---|
| R1 | M1 审批收敛触及费控在途审批任务/测试 | 按 PF-02 保留 `policy_snapshot` 与 `origin_key` 幂等；先跑现有审批测试建基线，再逐步替换；每对象独立 commit |
| R2 | `journey_tasks` 入白名单被误解为"可自由扩展执行内核" | 白名单注释 + 本规格标注"非执行实例"；G1 额外扫描其是否新增 executor/status 语义列（schema 变更评审） |
| R3 | G1 AST 扫描误报/漏报（wrapper/常量） | 先建基线并加自测（正/反例）；只减不增；新 helper 命名规范登记扫描清单 |
| R4 | 事件信封/弱引用统一引发存量数据迁移 | 本规格 M2 不强制改老表；仅新写入/新表强制 + 基线清单；schema DDL 另立 migration 且需 PM/owner 评审 |
| R5 | `case_type.workflow_key` 接线影响已有案类型 | 先以单类型试点 + 开关；失败可回落为 deprecated 并移除声明 |
| R6 | task_kind 重命名影响既有任务行/种子/前端 | 采用别名映射与迁移期兼容；大写值先标 deprecated、新链路用新值；渠道异常迁出另立 migration |
| R7 | 审批自审登记留痕需要改领域服务 | 先只加审计/事件（低风险），不改状态机；任务中心投影可后置 |
| R8 | 多会话并行改同一文件 | 分批按文件白名单执行；改前 `git status`；不跨批混改；不在主工作树 commit |

回滚：每批独立 commit + revert；新增守卫测试可在基线登记粒度回退；无 DDL 批次回滚仅代码/文档；涉及 DDL 的独立 batch 用 down migration 与快照比对。

---

## 9. 开放问题（待评审确认，M0 前给结论）

| # | 问题 | 建议默认 |
|---|---|---|
| Q1 | `journey_tasks` 是加入任务白名单（标注非执行）还是改名（如 `process_tasks`）？ | 先入白名单 + 标注，改名成本高且需 migration；后续如扩展执行语义再迁 |
| Q2 | `task_worklogs` 保留还是并入 `task_events`？ | 保留为配对审计账，补至少一个审计/导出消费点；若 M2 仍无消费，评估合并 |
| Q3 | `case_type.workflow_key` 接线还是 deprecated？ | 优先接线做单类型试点（如 8D/CAPA）；无明确需求则 deprecated 并移除字段声明 |
| Q4 | `process_instance` 审批外包还是保留自审？ | 短期保留自审 + 留痕 + 投影；新增多级/会签需求时外包 ApprovalTaskService |
| Q5 | 渠道异常类 `task_kind` 迁到何处？ | 倾向消息/异常事件或 `task_group` 分类，不占 `task_kind`；先冻结新增，M3 出迁移方案 |
| Q6 | 事件统一信封是否落为共享表/列？ | 本规格只要求字段契约 + 校验函数；跨表物理统一另立 spec/migration |
| Q7 | 治理审批是否允许未来作为"控制面审批"复用表？ | 允许控制面内部扩展；禁止业务域直接使用；如需业务复用，必须走通用任务审批引擎 |

---

## 10. 元数据模型驱动审视与实现方案细化（2026-12-25）

> 目的：把 §4/§6 的规则与批次落到「元数据载体 + 统一门禁 + 文件级改动」，避免继续堆散落的手写常量/白名单/临时测试。
> 原则：**已有元数据键优先复用**（`enum_values`、`value_help.source.enum_type_id`、`semantics.redundancy`、`approval`、`states/rules`）；**跨对象注册表放 `meta/config/ptom_*.yaml`**（不进 schema，避免与 `KNOWN_KEYS`/生成物联动）；**新增 schema 键必须同批登记 `declaration_schema.KNOWN_KEYS` + `declaration_consumers.CONSUMERS`**；本方案不新增生成物，若新增必须登记 `meta/config/artifact_registry.yaml`。

### 10.1 元数据能力盘点（现有机制 → PTOM 复用方式）

| 能力 | 载体 / 入口（实测） | 现状要点 | PTOM 复用方式 / 注意 |
|---|---|---|---|
| YAML 声明键契约 | `meta/core/declaration_schema.py::KNOWN_KEYS` + `declaration_consumers.CONSUMERS` + `declaration_gate` | 每个 YAML 键必须登记且有消费方（`DOCUMENTATION_ONLY`/`PLANNED` 显式豁免，`PLANNED` 须清空）；`declaration_consumers` 防「声明无人读」 | 复用现有键：`enum_values`、`value_help.source.enum_type_id`、`semantics.redundancy`、`approval`、`states/rules`、`transitions`、`state_field_policies`、`deletion_policy`、`audit`、`tenancy`；不新增未登记键（如需新增见 §10.3 MD-9）；§11 结构契约全部落配置不改 schema 键 |
| 枚举（UD）模型 | schema `enum_values` + `value_help.source.enum_type_id`；`meta/tools/schema_lint.py::build_enum_truth` + `_lint_enum_consistency`(LINT-11)；`enum_types/enum_values` | 真源来自迁移 `ENUM_TYPES`/core 枚举模块（AST）；字段 enum_values 须与 UD 一致；**缺陷**：`build_enum_truth` 对同 type 多迁移是 last-wins 覆盖（`types[type_id] = codes`），而 `task_kind` 由 v367(13)→v371/v425/…→v615(+2) 分段扩展；`task_event.event_type` 未绑 enum_type（无 `task_event_type`） | M0 修 `build_enum_truth` 为累积合并（保留显式删除语义）+ 回归测试；`task_event` 词表先落 `ptom_governance.event_vocab` 配置由 PT-03 校验 schema 描述/常量/词表一致，M2 再评估 data-only enum seed 绑定 `value_help` |
| 作业类型配置 | `meta/schemas/task_kind_profile.yaml`（`category/transaction_profile/result_profile/allowed_doc_ref_types/allowed_group_types/mobile_*`）；`meta/core/task_kind_profile.py` | `allowed_group_types` 已声明但 `meta/services` **0 消费**（仅 seeds/fixtures/tests 出现）；seed 值 `location` 不在 `task_group_type` 枚举内；`task_group.group_type` 描述提 `service_dispatch` 但枚举实为 7 值（warehouse_order/pick_batch/count_batch/production_dispatch/vas_batch/transport_trip/load_batch） | M0 用 PT-04 校验 profile 覆盖/值域一致性并登记漂移基线；M3 接线 `task_group_service`/`child_task.ensure_task` hard check；值域归一化需 data migration 单独立项 |
| 投影/冗余字段元数据 | `semantics.redundancy`（`type: stored / virtual / resolution`、`maintained_by`、`consistency`、`aggregate{func,table,group_key,value,where,tolerance}`）；`meta/core/redundancy_registry.py`；`meta/core/consistency_guard.py`（对 stored + aggregate 做一致性审计，**只审计不写入**） | 现有大面积使用（virtual/stored）；聚合型用于行汇总快照（如 PO gross_amount）；写入仍由服务层 | 作为 `cases.total_qty/total_amount`、`case_lines.qty_dispositioned`、`approval_status`、`sales_order_schedules.accepted_*` 的投影身份声明（M2 起补，不改写入路径）；配套 `projection_fields` 元数据供 PT-09/10 校验写者/读面 |
| 审批声明 | BO YAML 顶层 `approval:`（KNOWN_KEYS 白名单：table/amount_fields/title_field/decision_actions/…）；`approval_meta_loader`；`approval_policies`（v178/v278/v585/v608/v634） | 31 个对象已声明；自审豁免在 Python `APPROVAL_DECISION_REGISTRY`(17) + `NON_APPROVAL_DOMAIN_ACTIONS`；候选覆盖测试断言 `len(REGISTRY)==18` | M0 在 `ptom_governance.approval_waivers` 建元数据镜像（分类/owner/reason/expires），PT-09 校验 `YAML candidates ↔ REGISTRY ↔ waivers` 双向一致；运行期仍读 REGISTRY（避免热路径解析 YAML），M1 收敛后同步更新断言 |
| 状态机 / 流程校验 | `task.yaml states:/rules:` + `task_state_machine` + `state_machine_contract`；`workflow_definition.assert_definition` + `workflow_trigger.assert_trigger` + `workflow_store.publish_workflow` 动作注册校验 | 已是元数据驱动且校验完整；`workflow_runs` 无 status 列 | PTOM-05/06 只加 gate/测试断言（publish 三闸门被调用、`workflow_runs` 无 status 字段、两流程表互不 import），不重构既有校验 |
| 门禁框架 | `meta/governance/{runtime,baseline,schema_index,rules}.py`；范本 `meta/tools/domain_tx_bo_gate.py`（`SPEC_REF/CONFIG_REL/BASELINE_REL`、`RULES/IMPLEMENTED/DEFERRED_BATCH`、`BaselineSpec(owner, require_approval)`、`--check/--strict/--json/--emit-baseline`、`baseline_growth/stale`）；`metadata_gate.GateStep`；`.pre-commit-config.yaml`；`ssot_lint --fast`；`artifact_registry.yaml` | DTBO 已按此模式接入（`metadata_gate.GATE_STEPS` L82-85：`domain_tx_bo_gate --strict --check DTBO-…`）；`ssot_lint` 为元数据审计单一出口，生成物受 artifact_registry 约束 | **PTOM 直接复制该范本**：新增 `meta/tools/ptom_gate.py` + `meta/config/ptom_governance.yaml` + `meta/config/ptom_baselines.yaml`；`metadata_gate.GATE_STEPS` 增 `GateStep('ptom_gate', …)`；`.pre-commit-config.yaml` 增 `ptom-gate` hook；不新增生成物 |

### 10.2 PTOM 规则 → 元数据载体 → 门禁规则映射（目标态）

| 规则 | 元数据声明（载体/键） | 门禁校验（ptom_gate） | 运行时消费 / 变更 | 批次 |
|---|---|---|---|---|
| PTOM-01 | `ptom_governance.layers/objects`（层、角色：definition/orchestration/business_process/execution/closure/event、是否任务类、是否 append-only） | PT-01：schema object id 必须登记于 `objects` 或按命名规则归类（新增未登记即红） | 仅门禁+文档，不改运行期 | M0 |
| PTOM-02 | `task_table_whitelist`（8 + `journey_tasks` 存量标注）；`ptom_baselines` 的 legacy derivation/insert 基线 | PT-02：AST 扫 `meta/services` 的 `insert/execute/executemany/query` 及已知 wrapper（`_tenant_scoped_execute` 等）全部字符串常量参数 + 模块常量表名；白名单外 `*_tasks` 写入即红；基线增长/过期即红 | 派生入口仍 `child_task.ensure_task` | M0 |
| PTOM-03 | `task.yaml states:/rules:`（已有）；`event_vocab.task_event`（先配置后评估 enum seed）；`task_event.yaml` description 与词表同步 | PT-03：`task_event_schema.EVENT_TYPES`、`task_event.yaml` 描述、配置词表三者集合一致；非登记 event_type/直插即红 | 状态机与 `record_task_event` 不变；`task_worklogs` 定位按附录 C | M0 |
| PTOM-04 | `task_kind_profiles.allowed_group_types`（已有）；`group_kind_matrix`（task_group_type 7 值 → 允许 kind 集合，兜底基准） | PT-04：`allowed_group_types` 值 ⊆ `task_group_type`（`location` 等存量入基线）；每个启用 kind 有 profile；`task_group.yaml` 描述与枚举一致（`service_dispatch` 漂移） | M3 接线 `task_group_service`/`child_task.ensure_task` hard check；归一化需 data migration | M0 gate / M3 |
| PTOM-05 | 无需新元数据（workflow/task_template 现有 schema + `workflow_definition` 规则） | PT-05：`workflow_store.publish_workflow` 必须调用 `assert_definition`+`assert_trigger`+`_assert_actions_registered`（符号/AST 断言）；`workflow_run.yaml` 不得含 `status` 字段 | 不改运行期 | M0 |
| PTOM-06 | `objects`（两对象角色）；`process_instance.approval_mode: self_review_logged / outsourced` | PT-06：`process_instance_service` 与 `workflow_engine/workflow_store` 双向不 import；`self_review_logged` 须在 `approval_waivers` 有留痕/投影声明 | M2 决策落地（外包或留痕+投影） | M0 gate / M2 |
| PTOM-07 | `step_terms`（术语 → 允许归属对象/字段名：workflow_node/approval_step/operation/case_stage） | PT-07：`step_no/step_number` 字段必须落在允许归属对象；相关 YAML `description` 术语一致；`journey_task` 头注释 `blocking_flag`→`is_blocking` 校验 | M3 描述批量修正 | M0 gate / M3 desc |
| PTOM-08 | `case_posting_sources`（executor → source 口径/幂等）；`case_workflow_binding`（case_type_code → status: wired / planned / deprecated）；`semantics.redundancy`（cases totals / qty_dispositioned） | PT-08：库存过账 `source_doc_type='case_action'`（EX-22）；派生单据来源在 registry 登记且可追溯；`workflow_key` 非 deprecated 必须有启动 `workflow_run` 的消费符号；totals 声明与 `_recompute_totals` 汇总源一致 | M2 接线 `workflow_key` 或标 deprecated | M0 gate / M2 |
| PTOM-09 | BO `approval:`（已有）；`approval_waivers`（18 项分类 + owner/reason/expires）；`projection_fields`（object/field=approval_status/owner_service/allowed_writers[]/allowed_readers[]） | PT-09：YAML 候选（`approval:` / approve / reject 动作 / `approval_status` 字段）↔ REGISTRY ↔ waivers 双向一致；`approval_status` 写者 ∈ allowed_writers、读面在登记外（尤其审批判定）即红（AST + 运行时用例）；写/读白名单初始基线由 `--emit-baseline` 全量扫描生成后人工逐条审核（现状 30 个 services 文件命中，涵盖通用审批投影与领域投影写点） | M1 自审留痕、费控收敛；投影白名单接线 | M1 |
| PTOM-10 | `event_ledgers`（表名、schema、kind、writers[]、append_only、retention、write_entry、envelope_mapping）；`event_envelope`（必需字段清单） | PT-10：非登记 writer 直插 6 张事件表即红（基线只减不增）；新事件表缺信封映射/字段即红；`change_events.status` 仅 dispatcher 可写（状态枚举 pending/processing/delivered/failed，无 status_reason 列）；`service_events` writer 名单与 `accepted_*` 投影断言 | M2 迁移 `task_events` 4 处直插/3 服务（work_execution_service 2 + production_reporting_service + asset_task_service）；新增 `meta/core/event_contract.py` 校验函数 | M0 gate / M2 |
| PTOM-11 | `task_kind_policy`（naming regex、禁止描述手写计数、buckets、profile_required_buckets、channel 冻结集合）；`task.yaml` enum_values + `task_kind_profile` | PT-11：enum_values 与 UD（修正后）累积集合一致；description 不得含错误计数（或校验计数==len）；5 个大写值须在 rename/deprecated 清单；新值必须命名合规 + 有分桶归属 + 作业桶有 profile | M0 修描述/计数；M3 分桶/大写/channel（data migration 另立） | M0 gate / M3 |
| PTOM-12 | 上述 config + `ptom_baselines.yaml`；`ptom_gate.py` 自身 | PT-12：门禁注册与运行（`metadata_gate --steps ptom_gate`、pre-commit hook、mutant 自测）；`ptom_baselines.yaml` 符合 `BaselineSpec`（owner/reason/expires_on/approved_by/decision_ref），增长/过期/陈旧即红 | 接入 `metadata_gate.GateStep` + `.pre-commit-config.yaml` | M0 |
| OC-01..02/05/06（§11） | `objects.<id>.archetype/id_strategy/no_fsm/extension_profile`；`object_contract.{archetypes,common_fields,id_strategy_defaults,extension_profiles}` | OC-01/02/05/06：对象角色/主键策略/公共列/扩展 JSON 白名单（§11.4） | 仅门禁+基线，不改服务写入 | M0（OC-02/05 report + 基线） |
| OC-03/04（§11） | `object_contract.{reference_contract,state_contract}` + 既有 `states/transitions/state_field_policies` | OC-03/04：canonical 引用对 + alias 基线；状态机声明/派生字段/列名映射（§11.4） | M1 补 `case_action.states`；运行期仍读既有状态机 | M0 gate / M1 |
| OC-07/08（§11） | `object_contract.{lineage_contract,legacy_aux_tasks}` + `objects.legacy_target` | OC-07/08：定义血缘固定键、旁支任务登记与迁移目标；`task_run` no_fsm（§11.4） | M2 任务血缘键；M3 旁支收敛（migration 单独立项） | M0 registry / M2 / M3 |
| OC-09/OC-10（§11） | 复用 PTOM-09/PTOM-10 的 `approval_waivers`/`projection_fields`/`event_ledgers` | 不新增第二套检查：分别由 PT-09/PT-10 执行（OC-09 审批投影结构、OC-10 事件账结构） | 同 PTOM-09/10 | M1/M2（随主规则） |

### 10.3 元数据驱动缺口清单（必须先修 / 同批修）

| # | 缺口 | 实测证据 | 修复方案 | 批次 |
|---|---|---|---|---|
| MD-1 | 枚举真源 last-wins 覆盖 | `schema_lint.py::build_enum_truth` L241/253 `types[type_id] = codes`；`task_kind` 自 v367(13 值) 起由 v371/v425/v457/v458/v459/v460/v588/v589/v590/v596/v609/v614/v615 分段扩展 | 改为**累积合并**（`types[id] |= codes`）；如需删除提供显式 `ENUM_REMOVALS`/重建标记；补多迁移分段回归测试；之后再让 PT-11 以其为真源 | M0 |
| MD-2 | `task_event` 词表无元数据绑定 | `task_event.yaml` `event_type` 仅 description；`task_event_schema.EVENT_TYPES` 6 值 vs 实际 9+ | M0 先用 `ptom_governance.event_vocab` 配置 + PT-03 三处一致；M2 评估 data-only enum seed（`task_event_type`）并绑定 `value_help`（无表结构 DDL） | M0/M2 |
| MD-3 | `allowed_group_types` 声明无人读且值域漂移 | `meta/services` 0 命中；seeds=`location`/`count_batch`；`task_group_type` 7 值无 `location`；描述提 `service_dispatch` 未入枚举 | M0 PT-04 校验并登记基线；M3 归一化 seed/枚举（data migration）+ 服务接线 | M0/M3 |
| MD-4 | 投影字段缺元数据身份 | `cases.total_*`、`qty_dispositioned`、`approval_status`、`accepted_*` 仅服务代码/注释 | M2 补 `semantics.redundancy`（totals 用 `aggregate{func:sum, table, value, group_key}`；approval_status/accepted_* 用 `stored` + `maintained_by`/`consistency`）+ `projection_fields`（供 PT-09/10）；不改写入路径 | M2 |
| MD-5 | 审批豁免/放行面是代码常量 | REGISTRY 17 + `NON_APPROVAL_DOMAIN_ACTIONS` + 测试 `len(REGISTRY)==18` | 镜像到 `ptom_governance.approval_waivers`（分类/owner/reason/expires）；PT-09 双向校验；运行期仍用 REGISTRY（M1 收敛同步更新断言） | M1 |
| MD-6 | 任务类表白名单/直插基线散落 | `_TASK_TABLE_WHITELIST` 8、`_LEGACY_TASK_DERIVATION` 6、3 服务 4 处 direct insert（work_execution_service 2 / production_reporting_service 1 / asset_task_service 1） | 统一进 `ptom_baselines.yaml`（BaselineSpec），测试只调用 `ptom_gate`；基线只减不增且带审批字段 | M0 |
| MD-7 | 对象分层/归属仅文档表 | §3 / 附录 A | `ptom_governance.objects` 机器可读；PT-01 强制新对象登记 | M0 |
| MD-8 | step 术语仅文档 | §2.1 / PTOM-07 | `ptom_governance.step_terms`；PT-07 lint 字段/描述 | M0/M3 |
| MD-9 | 生成物/新声明键边界 | `artifact_registry.yaml` 约束；KNOWN_KEYS + CONSUMERS 约束 | 本方案不新增 schema 键/生成物；如必须新增：同批登记 KNOWN_KEYS + CONSUMERS（`PLANNED` 不得跨批残留）+ artifact_registry | 全批 |
| MD-10 | `change_events` 信封无 trace/actor；outbox 无 subject(str) | 附录 D 实测 | 不强行改老表：M2 在 `publish_event/enqueue_event` 边界把信封字段映射进 `payload`；补列另立 migration | M2 |
| MD-11 | 对象结构角色/契约无元数据（ID 策略/公共列/扩展字段/血缘） | §11.5 S1/S4/S5；`declaration_schema.KNOWN_KEYS` 无结构契约键 | 在 `ptom_governance` 增 `objects` 角色字段 + `object_contract` 配置（不改 schema 键）；PT 改 OC-01/02/05/06/07 检查 | M0 |
| MD-12 | 状态机声明覆盖不全 | 9 schema 有 `states`；`case_action` 8 态无 states；`task_run`/`work_definition` 无 states/标注；`process_instance` 用 `state/state_changed_at` | 落地：`state_contract` 记录 `field_overrides/no_fsm/definition_lifecycle/derived_fields`；OC-04 校验；M1 补 `case_action.states`（仅既有键） | M0 gate / M1 |
| MD-13 | 多态引用 8+ 套命名、类型混用 | §11.5 S3；`change_events/audit_logs.object_id` 与 `event_outbox.entity_id` int；`task_events.doc_ref` 无 type | `reference_contract.canonical_pairs/aliases/allowed_int_legacy`；OC-03 新引用强制 canonical，存量 alias 基线只减不增；M2 新写入统一 | M0 gate / M2 |
| MD-14 | 公共列/扩展字段依赖隐式注入且同义键多 | DDL 公共列由生成器注入；YAML 声明不一致；JSON 键 10+ 个 | `common_fields` 按 archetype 声明 + OC-05 基线报告（只减不增）；`extension_profiles` 限制新 JSON 键；不改存量写入 | M0 report + 基线 |
| MD-15 | 定义→实例血缘缺标准键 | `tasks` 无 `template_id/template_version`；`work_definition` 与 tasks 无引用；`case_type.workflow_key` 仅配置解析 | `lineage_contract` 规定固定键；M2 在 `inputs/meta` 固定键落血缘（不改列）；M2/M3 `workflow_key` 接线或 deprecated | M0 声明 / M2 / M3 |
| MD-16 | 旁支任务无登记/迁移目标；子类型主键例外 | `project_task/journey_task` 无 `task_id`；`background_tasks` 无 schema YAML；`asset_tasks` 有 `id+task_id`（vs 另两子类型 `task_id` PK） | `legacy_aux_tasks` 登记四选一目标与 owner/expires；OC-08 拦截新增任务表；`asset_tasks` 例外入基线，主键对齐另立 M3 migration | M0 registry / M3 |
| MD-17 | OC 检查与既有门禁职责边界 | 若 OC-09/10 再建检查会与 PTOM-09/10 重复 | OC-01..OC-08 在 `ptom_gate` 独立 check；OC-09/10 只引用 PTOM-09/10，不重复实现（单一实现原则） | M0 |

### 10.4 文件级实施细化

#### M0（零 DDL：配置 + 门禁 + 测试；首个 commit）

| 文件 | 动作 | 关键点 |
|---|---|---|
| `meta/config/ptom_governance.yaml` | 新增 | `schema_version: 1`、`spec_ref`、`rules`（PTOM-01..12：id/desc/owner/severity）、`layers`、`objects`（层/角色/是否任务类/是否台账）、`task_table_whitelist`（含 `journey_tasks` 存量标注）、`event_vocab`、`event_ledgers`、`event_envelope`、`projection_fields`（初始基线）、`approval_waivers`（先以 REGISTRY 镜像占位，M1 细化）、`case_posting_sources`、`case_workflow_binding`、`process_instance.approval_mode`、`task_kind_policy`、`step_terms`、`group_kind_matrix`；不得出现无人读字段（PT-12 自检） |
| `meta/config/ptom_governance.yaml`（§11 对象结构契约） | 在 `objects` 增加 `archetype/id_strategy/no_fsm/extension_profile/lineage/legacy_target`；新增 `object_contract.{archetypes,common_fields,state_contract,reference_contract,extension_profiles,lineage_contract,legacy_aux_tasks}`（§11.4）；每键由 `ptom_gate` OC checks 消费；不新增 schema 键 |
| `meta/config/ptom_baselines.yaml` | 新增 | `BaselineSpec(path=..., segments=PTOM-01..12/OC-01..OC-10, owner='platform-governance', spec_ref=本规格, require_approval=True)`；初始条目：8 表白名单、6 文件 legacy derivation、3 服务 4 处 `task_events` 直插、对象结构契约例外基线（见 §11.4）、`allowed_group_types` 漂移、`group_type` 描述漂移、`journey_task` 注释、任务类表存量；每条含 `subject/owner/reason/expires_on/approved_by/decision_ref` |
| `meta/tools/ptom_gate.py` | 新增（仿 `domain_tx_bo_gate.py`） | 常量 `SPEC_REF/CONFIG_REL/BASELINE_REL/RULES/IMPLEMENTED/DEFERRED_BATCH`；`run_gate(root, changed_only, base, checks, strict)` → `meta.governance.runtime` report；CLI：`--root/--changed-only/--base/--check PTOM-01,.../--strict/--json/--emit-baseline`；异常 exit 2；每个 check 返回 `{rule_id, subject, message, baseline_key}`；未知 check 即错；不联网、不写库；实现 OC-01..OC-08 checks（§11.4），OC-09/10 不重复实现 |
| `meta/tools/schema_lint.py` | 修改 | `build_enum_truth` 累积合并（MD-1）；补单测（如 `meta/tests/architecture/test_schema_lint_enum_truth.py`） |
| `meta/tools/metadata_gate.py` | 修改 | GATE_STEPS 增 `GateStep('ptom_gate', _py('-m','meta.tools.ptom_gate','--strict','--check','PTOM-01,PTOM-02,PTOM-03,PTOM-05,PTOM-06,PTOM-07,PTOM-10,PTOM-11,PTOM-12,OC-01,OC-03,OC-04,OC-06'))`（M0 启用集与 IMPLEMENTED 同步；后续批次扩 `--check`）；更新 docstring 步骤示例 |
| `.pre-commit-config.yaml` | 修改 | 新增 `ptom-gate` hook（`entry: python -m meta.tools.ptom_gate --strict --check <M0 集>`；`pass_filenames: false`；`files:` 覆盖 `meta/schemas/.*\.ya?ml|meta/config/ptom_(governance|baselines)\.yaml|meta/tools/(ptom_gate|schema_lint)\.py|meta/core/(task_state_machine|task_event_schema|workflow_definition|workflow_store|approval_meta_loader|declaration_(schema|consumers))\.py|meta/services/(child_task|task_group_service|work_execution_service|case_service|inventory_case_executor|change_event_dispatcher|notification_reconcile|service_acceptance_service)\.py|meta/migrations/v\d+__.*(task_kind|task_event).*\.py`） |
| `meta/tests/architecture/test_task_derivation_guard.py` | 修改 | 不再自持白名单/基线：从 `ptom_gate` 读取；增 wrapper（`_tenant_scoped_execute`）/常量表名/`executemany` 负例；`_LEGACY_TASK_DERIVATION` 6 文件迁入 `ptom_baselines.yaml` |
| `meta/tests/architecture/test_ptom_gate.py` | 新增 | 每条 PT 规则至少 1 正例 + 1 反例（mutant：删规则/改白名单/改期望必须 FAIL）；覆盖 CLI exit code、baseline 审批字段、`--emit-baseline` 幂等 |
| `meta/tests/architecture/test_object_contract_guard.py` | 新增（G10/§11） | OC-01..OC-08 每条至少 1 正例 + 1 反例（新增未登记对象/多态引用未成对/有状态无 states/派生字段影列/旁支任务未登记等）；mutant 自测必须 FAIL |
| `meta/core/task_event_schema.py` | 修改 | `EVENT_TYPES` 扩到实际值（`confirm/production_report/exception_report/asset_confirm` 等）并与 `ptom_governance.event_vocab` 对齐；测试断言集合相等 |
| `meta/schemas/task.yaml` | 修改（描述） | `task_kind` description 去错误计数（或与枚举一致）；不改枚举值/结构；改后跑 `sync_schema --check`（生成物含描述则同步生成） |
| `meta/schemas/task_event.yaml` | 修改（描述） | `event_type` description 与词表一致（M0 不改字段绑定；M2 评估 enum seed） |
| `meta/tests/architecture/test_task_kind_governance.py` | 修改 | 新增：命名小写、描述计数（若保留）、桶归属配置覆盖、`task_kind` 真源比对（MD-1 后）；公共实现调用 `ptom_gate`（单一实现） |

M0 验证命令（顺序执行）：

```text
python -m meta.tools.ptom_gate --strict --emit-baseline   # 仅初建时人工逐条核对后落盘（不自动扩张）
python -m meta.tools.ptom_gate --strict
python -m meta.tools.metadata_gate --steps ptom_gate --strict
python -m meta.tools.schema_lint
python -m meta.tools.declaration_gate
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python -m meta.tools.ssot_lint --fast
python d:\filework\test.py --file meta/tests/architecture/test_ptom_gate.py,meta/tests/architecture/test_task_derivation_guard.py,meta/tests/architecture/test_task_kind_governance.py
python scripts/gen_specs_index.py --check
```

#### M1（审批收口；零 DDL）

| 文件 | 动作 |
|---|---|
| `meta/schemas/case_action.yaml` | §11 OC-04：补 `states`（8 态含初始/终态分类，仅用既有 KNOWN_KEY，不改字段/枚举值/DDL；改后跑 `sync_schema --check`）；登记 `approval_task_id` 为标准反查字段（PTOM-09） |
| `meta/config/ptom_governance.yaml` | `approval_waivers` 按附录 B 填 18 项分类（`class`、`disposition`、留痕/投影说明、owner/expires）；`projection_fields` 加 `approval_status`（`allowed_writers`/`allowed_readers` 初始基线由 PT-09 `--emit-baseline` 全量扫描生成后人工逐条审核：现状 30 个 services 文件命中，写点含 generic_action/approval_flow/document_approval_gate 及 transfer_order_service、rebate_settlement_service、expense_projection_service、sales_quotation_actions/interceptor、supplier_award_service 等，**不得**只登记 generic_action/approval_flow 或 R-SQ-8 占位） |
| `meta/tools/ptom_gate.py` | 启用 PTOM-09（YAML candidates ↔ REGISTRY ↔ waivers 双向；`approval_status` 写/读 AST 检查；`NON_APPROVAL_DOMAIN_ACTIONS` 只从配置读，禁止新增） |
| `meta/tests/architecture/test_domain_rule_config_guards.py` | 候选覆盖断言改为从 `approval_waivers` 读 REGISTRY/放行集合，校验与运行期 REGISTRY 双向一致（不硬编码新数；分类变更须同批改 config） |
| `meta/tests/architecture/test_approval_projection_guard.py` | 新增（G9）：写者白名单/读面登记正反例 |
| `meta/services/expense_service.py`、`expense_advance_service.py` | PF-02：删除自写 `_create_approval_task`/经理查询，改走 `DocumentApprovalResolver` + `ApprovalTaskService` |
| 自审领域服务（benefit_enrollment / inventory_count / process_definition / engineering_change / inspection_plan / rate_table / rebate_contract / supplier_form_response） | 审批动作写统一 `audit_logs`/领域事件；任务中心只读投影或声明不可见（按附录 B 逐项） |
| `meta/services/approval_handlers.py` | 静态映射不再新增；新增对象由 YAML `approval:` 派生（DTBO-07 方向）；登记迁移清单 |

M1 验证：`python -m meta.tools.ptom_gate --strict --check PTOM-09,PTOM-12`；`python -m meta.tools.metadata_gate --steps ptom_gate,rule_model_audit --strict`；费控/审批单测（`test_expense_ex02_approval_flow.py`、`test_domain_rule_config_guards.py`、`test_task_decision_api*`）；`python -m meta.tools.schema_lint`。

#### M2（流程 / 事件 / 案例；零 DDL 优先）

| 文件 | 动作 |
|---|---|
| `meta/services/work_execution_service.py` | 2 处 `ds.insert('task_events', ...)` 迁 `record_task_event`；配合迁 `production_reporting_service.py` L1371（`EVENT_TABLE` 常量→`production_report`）与 `asset_task_service.py` L194（raw SQL `% EVENT_TABLE`→`asset_confirm`）；核销 baseline 该项（只减不增） |
| `meta/core/child_task.py` + 任务创建路径（M2，§11 OC-07） | 新任务写入固定血缘键 `inputs.template_id/template_version`（或 `meta.template_ref`，按 §11.4 决策二选一）与 `workflow_node_id` 快照；不改列；测试覆盖血缘可追溯 |
| `meta/core/event_contract.py`（新） | `validate_event_envelope(payload, event_name, required_fields)`；事件名必须 ∈ `event_names.ALL_EVENTS` 或 `app.yaml events.publish`；供新 writer 调用；测试 |
| `meta/config/ptom_governance.yaml` | `event_ledgers` 填实测 writers/字段/信封映射（附录 D）；`case_posting_sources`（inventory→case_action、grc→case、delivery→原交付）、`case_workflow_binding`（接线则 status=wired） |
| `meta/services/case_service.py`（或新接线模块）+ 测试 | `case_type.workflow_key` 二选一：① 开案启动 `workflow_run`（`doc_ref_type='case'`、`doc_ref_id=case.id`）并展示进度；② 标 `deprecated` 并移除悬空声明；测试覆盖 |
| `meta/schemas/cases.yaml` / `case_line.yaml`（M2 后段，可选） | 补 `semantics.redundancy`：`cases.total_qty/total_amount`（`type: stored` + `aggregate{func: sum, table: case_lines, group_key: case_id, value: ...}`）；`case_lines.qty_dispositioned`（aggregate + where executed）；确认 `consistency_guard` 审计通过（不改写入路径） |
| `meta/schemas/sales_order_schedule.yaml` | `accepted_*` 声明 stored + `maintained_by`/consistency；`sales_order_guard_service` 只读断言 |
| `meta/services/process_instance_service.py` | 按 `process_instance.approval_mode` 落地：`outsourced` 经 `ApprovalTaskService` 建审批任务；`self_review_logged` 补审计/事件 + 任务中心只读投影；PT-06 守卫互不 import |
| `meta/tools/ptom_gate.py` | 启用 PTOM-08、PTOM-10（完整 writer/信封）、PTOM-04 gate 部分；扩 `--check` |
| `meta/tests/architecture/test_event_write_entry_guard.py` | 新增（G2）：直插扫描 + writer 名单 + 信封校验正反例 |

M2 验证：`ptom_gate --strict --check PTOM-04,PTOM-08,PTOM-10,PTOM-12`；`test_task_exception_case.py`、`test_workflow_engine.py`、`test_workflow_definition_all.py`、`test_projection_write_owners.py`；`schema_lint` / `sync_schema --check`（若改 schema 描述或 semantics）。

#### M3（task_kind / step / task_group 收敛）

| 文件 | 动作 |
|---|---|
| `meta/config/ptom_governance.yaml`（§11 OC-08） | 落 `legacy_aux_tasks` 决策（`project_task/journey_task/background_tasks` 四选一 legacy_target + owner/expires；`task_run` 固定 job_execution_record/no_fsm）；`asset_tasks` 主键对齐与 `case_type.workflow_key` 切线方案的 migration 单独立项 |
| `meta/config/ptom_governance.yaml` | `task_kind_policy.buckets` 落 5 桶归属与冻结集合（`channel_*` 等）；`step_terms` 完善；`group_kind_matrix` 对齐 `task_group_type` 7 值；`allowed_group_types` 漂移映射 |
| `meta/services/task_group_service.py` / `meta/core/child_task.py` | 接线 `task_kind_profiles.allowed_group_types` 校验（组创建/分配/任务入组时 hard check）；非法组合即拒；单测 |
| `meta/schemas/task_kind_profile.yaml` / migrations（数据） | 归一化 seed `location`→真实 group_type 或 matrix 规则（**data migration 单独立项**，不在零 DDL 承诺内）；`group_type` 描述与 7 值一致（`service_dispatch` 决策：补枚举值或删描述，补值需 data migration） |
| `meta/schemas/*.yaml`（描述） | step 术语统一（`task_template/work_order_operation/work_definition_operation/case` description）；`journey_task.yaml` 头注释 `blocking_flag`→`is_blocking` |
| `meta/migrations/v61x__task_kind_cleanup.py`（另立，可选） | 大写 5 值改名/别名；`channel_*` 迁出或 profile 化；需 owner/评审/回滚，不纳入零 DDL 批次 |
| `meta/tools/ptom_gate.py` | 启用 PTOM-04 全量、PTOM-07 description lint、PTOM-11 全量（含迁移后值域校验） |

### 10.5 实施顺序与回滚

- 顺序：**配置/基线 → ptom_gate + 测试 → metadata_gate/pre-commit 接线 → schema 描述类低风险修改 → 审批/事件/案例服务收敛 → 服务/迁移（M3 单独立项）**。每步独立 commit/revert；配置先行时 `IMPLEMENTED` 可为空跑「只报告不阻断」，随后按批次启用。
- 不洗绿：`--emit-baseline` 结果须人工逐条审核并带 `owner/reason/expires_on/approved_by/decision_ref`；`BaselineSpec(require_approval=True)` 强制；基线只能减，不因 schema 改动自动扩张。
- 回滚：M0/M1/M2 配置+工具+测试均无 DDL，回滚即 revert；若 M2 触及 schema 描述/`semantics.redundancy`，回滚后跑 `sync_schema --check` 与 `ptom_gate --strict`；M3 data migration 单独 down + 快照比对。

---

## 11. 对象结构通用统一契约（Object Contract，2026-12-25）

> 定位：§3.1/§4 定义对象**是什么、归哪层、语义边界**；本章定义对象**结构长什么样**的统一协议（Identity / Reference / State / Common Fields / Extension / Lineage / Auxiliary / Approval / Event 接入），是 PTOM 规则的结构层投影，不重复定义业务语义。
> 原则：**层间统一协议，层内保留差异**。不合并 `tasks`/`case`/`work_order`/`workflow_run`/`process_instance`/事件账；统一以下契约后，各层对象继续自治但不再各自发明结构约定。
> 约束：不新增业务表/DDL；不新增 schema YAML 键（复用既有 `states/transitions/state_field_policies/semantics/deletion_policy/audit/tenancy` 等 KNOWN_KEYS）；不新增生成物；不改现有写入语义；涉及主键/列/数据变更一律单独立项 migration（M3）。

### 11.1 对象结构原型（archetype，实测归类）

| archetype | 对象（实测） | 结构特征 | 默认 id_strategy | 状态/扩展/血缘要求 |
|---|---|---|---|---|
| `definition` | `workflow`、`task_template`、`work_definition`、`task_kind_profile`、`case_type`、`approval_policies` | 声明/配置/版本化；无运行状态机 | `string_uuid`（配置表按现状登记） | 无运行态；`work_definition.status` 等仅属定义版本状态（登记 `definition_lifecycle`）；扩展键受 `extension_profiles` 约束 |
| `orchestration_instance` | `workflow_run` | 编排运行实例；无 `status` 列，进度由 `run_progress` 派生 | `string_uuid` | 派生字段声明 `semantics.redundancy`（virtual）；血缘 = `workflow_id + workflow_version + definition_snapshot` |
| `business_process_instance` | `process_instance` | 业务流程实例；13 态；自带审批动作（PTOM-06） | `auto_int`（存量登记） | `state` + `state_changed_at` 通过 `state_contract.field_overrides` 声明；审批能力按 PTOM-06 收敛 |
| `execution_core` | `tasks` | 唯一执行实例；11 态唯一 `status` 列；调度/执行/审批任务统一承载 | `string_uuid`（新执行对象默认） | 必须有 `states` + `transitions`；扩展走 `meta/inputs/outputs`；血缘需补 template/definition 引用（OC-07） |
| `execution_extension` | `warehouse_task`、`production_task`、`asset_task` | `tasks` 的 1:1 物理事实扩展；不得含 `status/priority/executor_*` | `task_id` 共享主键（`asset_task` 现为 `id + task_id`，列为存量例外） | 无自有状态机；只存领域属性；主键策略 OC-02 校验 |
| `execution_aux` | `task_group`、`task_dependency`、`task_exception`、`task_run` | 分组/依赖/异常/作业执行记录；`task_group` 6 态；`task_dependency` 无状态机；`task_run` 是后台作业执行记录（非业务任务） | `auto_int`（存量） | `task_group/task_exception` 维持 states+transitions；`task_dependency/task_run` 标 `no_fsm`；`tasks.group_id` 为 int 弱引用须登记 |
| `closure_document` | `case`、`case_line`、`case_action`、`service_request`、`work_order` | 业务闭环/单据外壳；行对象强父子；`case_action` 8 态、`case` 6 态、`service_request` 7 态、`work_order` 多态 | `auto_int`（存量） | 有生命周期必须有 `states`（`case_action` 当前缺 states，M1 补）；`case` 不写账；`approval_status` 是投影缓存（PTOM-09）；来源引用按 OC-03 映射 |
| `plan_node` | `project_task`（`project_tasks`） | 项目计划层 WBS 节点（draft/planned/in_progress/done/cancelled）；只产需求、不生成 `tasks`、不挂工序；被 12+ 业务表以 `project_task_id INTEGER` 外键引用（Q3/FR-004：不与 `tasks` 合并） | `auto_int`（存量） | 保留为计划层一等对象（P3 复核结论，附录 Q）；服务层禁止隐式直写，只能走 BO 写入入口；5 态由 OC-04 校验 |
| `process_checklist` | `journey_task` | 流程清单项（入转调离 checklist item，非执行任务，不挂执行器/工序）；`is_blocking` 为离场阻断唯一真源；只有 `journey_id/task_code`，无 `task_id` 指向 `tasks` | `auto_int`（存量） | PTOM J5 终态归类（D1）；OC-08 保留 `process_checklists` 写口白名单（仅 `journey_service.py`）+ 禁增 `executor_type/assignee_user_id/task_kind` 扫描；不得晋升为第二套执行任务系统 |
| `legacy_aux_task` | `background_tasks` | 旁支"任务"表；`background_tasks` 无 YAML schema（已 retire，仅处置日志）；`task_run` 为作业执行记录（`job_execution_record`，`no_fsm`） | `auto_int`（存量） | 登记 `legacy_target`（迁移为 tasks 视图 / 通过 subject 引用 tasks / 只读保留 / 删除四选一）；不得新增旁支任务表；M3 迁移单独立项 |
| `event_ledger` | `task_events`、`task_worklogs`、`change_events`、`service_events`、`audit_logs`、`event_outbox` | append-only/分账；ID 策略混合（string uuid vs auto_int + event_id）；状态字段各异 | 按表登记（`event_ledgers`） | 统一信封/写入入口/词表由 PTOM-10 + `event_ledgers` 约束（OC-10）；`audit_logs` 不套业务信封 |

### 11.2 对象结构契约规则（OC-01..OC-10）

| 规则 | 统一要求 | 实测依据 / 当前偏差 | 落地批次 |
|---|---|---|---|
| OC-01 对象角色登记 | 每个 schema 对象必须在 `ptom_governance.objects` 登记 `archetype`（11.1 枚举）与层级；新增未登记即红；不确定语义先走 §3.2 判别树 | §3.1 五层模型目前仅文档；对象实际混有旁支任务/技术表 | M0 |
| OC-02 身份与主键策略 | 新执行/流程/事件核心对象默认 `string_uuid`（或由配置声明 `id_strategy`）；1:1 子类型统一 `task_id` 共享主键；存量 int 对象登记 `auto_int` 基线；新增对象禁止无声明选择主键；`asset_task` 的 `id + task_id` 例外入基线（对齐另立 migration） | `tasks/workflow_run/task_events` string uuid vs `task_group/case/process_instance/...` auto_int；`warehouse_tasks/production_tasks` PK=`task_id` vs `asset_tasks` 有独立 `id` | M0 gate；M2/M3 对齐 `asset_tasks` |
| OC-03 跨对象引用契约 | 跨层/跨账弱引用统一二元组：`(subject_type, subject_id)`（新代码标准）或既有 `(doc_ref_type, doc_ref_id)`；`*_type/*_id` 必须成对且登记值类型；存量多态命名（`source_object_*`、`source_doc_*`、`source_demand_*`、`related_source_*`、`object_type/object_id`、`entity/entity_id`、`source_line_*`、无 type 的 `doc_ref`）进入 `reference_contract.aliases` 映射基线只减不增；禁止新增第二套命名/int 多态跨账引用 | `change_events.object_id`/`audit_logs.object_id` 为 int；`event_outbox.entity_id` int；`task_events.doc_ref` 无 type；`cases.source_object_type`、`service_requests.related_source_type`、`work_orders.source_demand_type`、`case_lines.source_line_type` 各自成对；`service_events.subject_type/subject_id(str)` 已近标准 | M0 gate + 基线；M2 新写入统一 |
| OC-04 状态机声明完整性 | 有生命周期对象必须有 `states`（含初始/终止/异常标记）或有显式 `no_fsm` / `definition_lifecycle` 声明；状态列统一 `status`，存量 `process_instance.state` 通过 `state_contract.field_overrides` 映射；`states` 与枚举/列值一致由门禁校验；派生状态（`workflow_run` 进度、`task_group` 进度、`cases.total_*`、`accepted_*`）必须声明为 `semantics.redundancy` virtual/aggregate，不得落影子状态列 | 9 个 schema 有 `states`（task/task_group/task_exception/process_instance/case/service_request/work_order/project_task/journey_task）；`case_action` 8 态枚举但无 `states`；`task_run` 仅 description；`work_definition` 有 `status` 无 states；`workflow_run` 无状态派生；`process_instance` 用 `state/state_changed_at` | M0 gate；M1 补 `case_action` states、登记 `no_fsm/field_overrides` |
| OC-05 公共字段声明 | 公共字段按 archetype 在 `object_contract.common_fields` 声明最小集合：`id, tenant_id, created_at, created_by, updated_at, updated_by, trace_id`；有生命周期追加 `status, status_entered_at`；可选 `version/deleted_at` 依 `deletion_policy`。schema 显式声明或由生成器统一注入，但门禁须把隐式/缺失列纳入只减不增基线；新对象不得缺公共审计列 | 生成 DDL 普遍含 `created_by/updated_by`，但 YAML 声明不一：`tasks` 有 `created_by/created_at/updated_at` 无 `updated_by`；`task_exception` 无 `updated_at/created_by`；`case` 用 `opened_by/opened_at`；`task_event/task_worklog` 无 `updated_at`；`version` 仅 `service_request`；软删 `deletion_policy` 仅部分对象有 | M0 report + 基线；后续 schema 补声明（不新增键） |
| OC-06 扩展字段契约 | 统一扩展 JSON 键：`meta`（对象扩展）、`inputs/outputs`（执行契约）、`config/executor_config`（配置类）；`extension_profiles` 按 archetype 定义允许键与禁用同义键（`detail/result/snapshot/extra_data/payload/remark/reason` 不得新增为新列）；能结构化建模的字段不入 JSON；JSON 内约定 `schema_version` 与命名空间 | 现有 JSON 列分散：`meta`（task/workflow/task_template/workflow_run/case_type.config）、`inputs/outputs`、`executor_config`、`payload/detail/result/extra_data/snapshot`；仅任务/模板有 `inputs_schema/outputs_schema` | M0 lint 基线；新增对象强校验；存量不强制迁移 |
| OC-07 定义→实例血缘 | 定义层到实例/执行必须可追踪：`workflow_run` 保持 `workflow_id + workflow_version + definition_snapshot`；`tasks` 需固定 `definition/template` 引用与版本快照（M2：优先写 `inputs/meta` 固定键 `template_id/template_version/workflow_node_id`，或评审后另立 migration 加列，二选一）；`work_definition`→任务、`case_type.workflow_key` 同样需接线可追溯或标 `deprecated` | `tasks` 仅有 `workflow_run_id/workflow_node_id/origin_key`，**无 `template_id/template_version`**；`work_definition` 与 `tasks` 无直接引用；`case_type.workflow_key` 仅被 `case_kernel/config.py` 解析（L188/L268），无运行消费 | M0 registry；M2 tasks 血缘固定键；M2/M3 `case_type.workflow_key` 闭环 |
| OC-08 旁支任务收敛 | 不得新增任务表；`background_tasks` 登记 `legacy_aux_task` 并声明 `legacy_target`（四选一：迁移为 `tasks` 业务视图 / 登记 subject 引用 `tasks` / 只读保留 / 删除）；`journey_task` 归 `process_checklist`（PTOM J5），由 `object_contract.process_checklists` 守 writers 白名单 + 禁扩执行内核字段（`executor_type/assignee_user_id/task_kind`）；`project_task` 经 P3 复核定为 `plan_node`（计划层对象，不并入 `tasks`，附录 Q），但仍由 OC-08 拦截服务层直写 `project_tasks`；`task_run` 固定为后台作业执行记录（no_fsm，不是业务任务状态源）；新代码禁止新增对其写入 | `project_tasks` 无 `task_id` 但有 5 态/外键被 12+ 表引用（Q3：独立成表）；`journey_tasks` 仅 `journey_id/task_code`（writers 白名单仅 `journey_service.py`）；`background_tasks` 不在 schema YAML（已 retire）；`task_run.task_id` 可空弱引用；白名单 8 表含 `project_tasks/background_tasks` | M0 registry + 基线；M3 P3/J5 已执行（附录 Q：零 DDL 停写 + plan_node/process_checklist 归类） |
| OC-09 审批投影结构 | 由 PTOM-09 执行，不重复：`approval_status` 属 `semantics.redundancy` stored 投影；写/读白名单由 PT-09 全量扫描生成基线；对象→审批任务标准反查字段为可选 `approval_task_id`（现仅 `case_action` 有，框架/声明式动作维护；禁止各自再造 `approval_instance_id` 第二套口径）；自审豁免入 `approval_waivers` | 17 schema 含 `approval_status/approval_task_id`，仅 `case_action` 有任务反查；`approval_status` 写/读各 30 个 services 文件命中；治理审批独立 | M1（随 PTOM-09） |
| OC-10 事件账结构 | 由 PTOM-10 执行，不重复：事件五分账结构差异登记 `event_ledgers`（writers/append_only/envelope_mapping/id_strategy）；新事件账必须登记且带统一信封；禁止新无信封事件表；`task_events` 4 处直插清零前入基线 | 5+1 账 ID 策略/状态/幂等各异；`task_events` 3 服务 4 处直插；`change_events` 无 `status_reason`；`service_events` 5 writer | M2（随 PTOM-10） |

### 11.3 现状 → 目标收敛映射（对象级）

| 对象组 | 实测结构偏差 | 统一处置（不改语义） | 批次 |
|---|---|---|---|
| `tasks` + 三个物理子类型 | `tasks` id=string uuid；`warehouse_tasks/production_tasks` 无独立 id（共享 PK `task_id`）；`asset_tasks` 有自增 `id` + `task_id`；`tasks` 无 `updated_by` 声明、无 template 血缘 | OC-02 登记 id_strategy 与例外；OC-05 补公共列声明/基线；OC-07 固定 template/version 血缘键 | M0 基线；M2 血缘；M3 `asset_tasks` 对齐另立 migration |
| `task_group` / `task_dependency` / `task_exception` / `task_run` | `task_group/task_exception` 有 `states`；`task_dependency/task_run` 无状态机标注；`tasks.group_id`（int 弱引用）与 `task_group.id`（int）需登记；`task_run` 是作业执行记录 | OC-01/04 登记 role/states/no_fsm；`task_run` 标注 job_execution_record；`task_dependency` 为边表无状态机；OC-03 登记 group 弱引用 | M0 |
| `workflow_run` / `process_instance` | `workflow_run` string uuid、无 status（派生）；`process_instance` auto_int、`state`+`state_changed_at`、13 态自审 | OC-01 归 orchestration/business_process；OC-04 `field_overrides` 映射 `state`，派生进度声明 virtual；PTOM-06 审批决策 | M0 gate；M2 审批收敛 |
| `workflow` / `task_template` / `work_definition` / `case_type` | 定义层；`work_definition` 有 `status` 但无 states；`case_type.workflow_key` 悬空；`task_template` 无反向 task 引用 | OC-01 definition；OC-04 将 `work_definition.status` 标 `definition_lifecycle`；OC-07 血缘/接线或 deprecated | M0 登记；M2/M3 血缘闭环 |
| `case` / `case_line` / `case_action` / `service_request` / `work_order` | int auto；`case_action` 8 态枚举缺 `states`；来源/关联引用 5+ 命名；`approval_status` 缓存；`case_action.approval_task_id` 唯一直连 | OC-04 M1 补 `case_action.states`；OC-03 逐项登记 alias；PTOM-08/09 边界不变（业务外壳不并入 tasks） | M0 基线；M1/M2 |
| `project_task` / `journey_task` / `background_tasks` / `task_run` | `project_task` 为计划层 WBS（5 态，被 12+ 表 int 外键引用，Q3 独立成表）；`journey_task` 为流程清单项（无 `task_id` 锚点）；`background_tasks` 无 schema YAML（已 retire）；`task_run` 是作业执行记录 | `project_task` 归 `plan_node` 并停写隐式自动建任务（P3 附录 Q）；`journey_task` 归 `process_checklist`（J5：writers 白名单 + 禁扩执行字段）；OC-08 登记 `background_tasks` 的 `legacy_target`；`task_run` 固定 no_fsm；禁止新增旁支任务表 | M0 registry；M3 决策已执行（附录 Q + J5） |
| 事件 6 账（`task_events`/`task_worklogs`/`change_events`/`service_events`/`audit_logs`/`event_outbox`） | ID/状态/幂等/信封不同；`task_events` 3 服务 4 处直插；`change_events` 4 态无 `status_reason`；`service_events` 5 writer | `event_ledgers` 增 `id_strategy/envelope_mapping`；OC-10 沿用 PTOM-10；不新增账本，不合并审计与业务事件 | M0 登记；M2 迁移/收口 |
| 审批对象（31 YAML `approval:` / 17 schema `approval_status`） | 写/读 30 services 文件命中；仅 `case_action` 有 `approval_task_id`；自审 REGISTRY 18 项与治理审批并存 | OC-09 沿用 PTOM-09：写/读基线全量扫描；`approval_task_id` 可选标准反查；waivers 元数据化；治理审批独立命名 | M1 |

### 11.4 元数据载体与门禁（全部落已有配置/工具，不新增 schema 键）

配置全部写 `meta/config/ptom_governance.yaml`（键均有 `ptom_gate` 消费方，符合 AC-23/AC-24）：

| 键 | 内容（目标态） |
|---|---|
| `objects`（§10 已有，扩展字段） | 每个对象增加 `archetype`、`id_strategy`（`string_uuid|auto_int|shared_pk_task_id`）、`no_fsm`、`extension_profile`、`lineage`、`legacy_target`（仅旁支任务） |
| `object_contract.archetypes` | 按 archetype 声明默认 `id_strategy`、`common_fields`、`state_required`、`extension_profile` |
| `object_contract.common_fields` | 公共字段最小集合与可选列（`id/tenant_id/created_at/created_by/updated_at/updated_by/trace_id`，有生命周期 `status/status_entered_at`，`version/deleted_at` 可选） |
| `object_contract.state_contract` | `field_overrides`（如 `process_instance.state/state_changed_at`）、`no_fsm`（`task_dependency/task_run/background_tasks/...`）、`definition_lifecycle`（`work_definition` 等）、`derived_fields`（`workflow_run` 进度、`task_group` 进度、`cases.total_*`、`accepted_*` → `semantics.redundancy` 身份） |
| `object_contract.reference_contract` | `canonical_pairs`（`subject_type/subject_id(str)`、`doc_ref_type/doc_ref_id`）、`aliases`（存量 8 套多态命名 → canonical 映射）、`allowed_int_legacy`（`change_events.object_id`、`audit_logs.object_id`、`event_outbox.entity_id` 等基线） |
| `object_contract.extension_profiles` | 每个 archetype 允许的 canonical JSON 键与禁用同义键（禁止新增 `detail/result/snapshot/extra_data` 等列） |
| `object_contract.lineage_contract` | 定义→实例引用键规范：`workflow_run`（已有）、`tasks`（`template_id/template_version` 固定键或 migration 决策）、`case_type.workflow_key`（wired/deprecated） |
| `object_contract.legacy_aux_tasks` | `background_tasks/task_run` 的 role/legacy_target/owner/expires/writers（基线字段；`project_task` 已按 P3 移出为 `plan_node`，`journey_task` 已按 J5 移出为 `process_checklist` 并改由 `object_contract.process_checklists` 守 writers + forbidden_fields） |
| `ptom_baselines.yaml`（扩） | 新增 OC 段：对象角色/公共列缺失/多态引用 alias/状态机例外/id_strategy 例外/旁支任务，均带 `owner/reason/expires_on/approved_by/decision_ref`；只减不增 |

门禁规则（`meta/tools/ptom_gate.py` 内实现，OC-01..OC-08 独立 check；OC-09/OC-10 由 PTOM-09/PTOM-10 已有 check 承接，不重复实现）：

| 规则 | 检查内容 | 失败条件（新增回归即红） |
|---|---|---|
| OC-01 | schema 对象 ↔ `objects.archetype` 一对一 | 新 schema 未登记/archetype 非法/对象重复归类 |
| OC-02 | `id_strategy` 合法性 + 1:1 子类型 PK 契约 | 新对象无 `id_strategy`；子类型未用 `task_id` 共享主键且不在 `asset_task` 基线 |
| OC-03 | 多态引用 pair 成对性与值类型；alias 是否登记 | 新增 `*_type/*_id` 未成对/未登记；新增强制 int 多态跨账引用；alias 基线增长 |
| OC-04 | 生命周期对象 `states`/`no_fsm`/`definition_lifecycle`/`field_overrides`；派生字段 `semantics.redundancy` | 有状态无 `states` 且未登记豁免；影子状态列；派生字段无 redundancy 声明 |
| OC-05 | 公共字段声明覆盖度 | 新对象缺公共审计列；基线外缺失列 |
| OC-06 | 扩展 JSON 键白名单/新同义列 | 新增未登记扩展 JSON 键或同义新列 |
| OC-07 | 定义→实例血缘键与版本快照 | `tasks` 新写入缺 `template_id/template_version`（M2 生效后）；`case_type.workflow_key` 既未接线也未标 deprecated |
| OC-08 | `legacy_aux_task` 角色与 `legacy_target` | 新增任务表/未登记旁支；`task_run` 被当业务任务状态源；M3 后新代码依赖 legacy 表 |
| OC-09 / OC-10 | 引用 PTOM-09 / PTOM-10 | 不单独检查，避免两套实现 |

门禁接入与基线政策：
- `ptom_gate.py` CLI `--check` 支持 `PTOM-01..12` 与 `OC-01..08`（可混合）；`metadata_gate` 的 `GateStep('ptom_gate', ...)` M0 先启用 `OC-01,OC-03,OC-04,OC-06`（配置/注册/引用/扩展键）与 report-only 的 `OC-02,OC-05,OC-07,OC-08` 基线，M2 后全面 strict。
- 基线必须满足 `BaselineSpec(owner, require_approval=True)`，`--emit-baseline` 只用于初建人工逐条审核；schema 改动不会自动扩张基线。
- 所有检查只读元数据/源码 AST；不改 schema 键、不生成新产物、不写库。需改列/主键/数据（如 `asset_task` 主键、`tasks` 模板列）单独立项 migration，不在零 DDL 批次。

### 11.5 本轮审视记录（2026-12-25，单一事实/元数据驱动）

| # | 结构实测（只读核验） | 落点 |
|---|---|---|
| S1 | 身份二分：`tasks/workflow_runs/task_templates/task_events/task_worklogs` = string uuid；`task_groups/task_exceptions/cases/case_actions/process_instances/service_requests/work_orders/project_tasks/journey_tasks/audit_logs/change_events/service_events` = int 自增；子类型 `warehouse_tasks/production_tasks` PK=`task_id`，`asset_tasks` 为 `id + task_id` | OC-02 / 11.3 M0 基线 + M3 对齐 |
| S2 | 状态机元数据覆盖 9 个 schema 有 `states`；`case_action` 8 态枚举无 states；`task_run` 仅 description；`process_instance` 用 `state + state_changed_at`；`workflow_run` 无 status；`work_definition` 有 status 无 states | OC-04 / 11.3 M0 gate + M1 |
| S3 | 多态引用命名 8+ 套：`doc_ref(_type/_id)`、`source_object_type/id`、`source_doc_type/id`、`source_demand_type/id`、`related_source_type/id`、`subject_type/id`、`object_type/id`、`entity/entity_id`、`source_line_type/id`；`task_events.doc_ref` 无 type；`change_events/audit_logs object_id` 与 `event_outbox.entity_id` int | OC-03 / 11.4 `reference_contract.aliases` 基线只减不增 |
| S4 | 公共列/扩展字段：DDL 公共列依赖生成器/mixin，YAML 声明不一致（tasks 缺 updated_by；task_exception 无 updated_at/created_by；case 用 opened_by/opened_at）；JSON 同义列 10+ 个 | OC-05 / OC-06 / 11.4 基线报告 |
| S5 | 定义→实例血缘：`tasks` 无 template_id/template_version；`work_definition` 与 tasks 无直接引用；`case_type.workflow_key` 仅 config 解析无运行消费 | OC-07 / M2/M3 |
| S6 | 旁支任务：`project_task` 只有 `project_id/parent_task_id`、`journey_task` 只有 `journey_id/task_code`（均无 task_id）；`background_tasks` 无 schema YAML（仅测试/删除服务）；`task_run` 为作业执行记录 | OC-08 / M0 registry + M3 迁移 |
| S7 | 审批/事件结构偏差已在附录 H 修正（`approval_status` 多写手 30 文件、事件 4 处直插、change_events 无 status_reason）；本轮不重复建第二套检查，分别由 PTOM-09/PTOM-10 承接 | OC-09 / OC-10（单实现约束） |
| S8 | 结论：不新增业务表/DDL/schema 键/生成物；不改业务语义；M0 只新增配置 + `ptom_gate` OC checks + 测试 + 基线；文档 ok（同批同步 §5 矩阵 #32–#37、§7 AC-25–AC-29、§10.2/10.3/10.4） | M0 首个可实施批次 |

---

## 12. 实施任务清单（WBS，2026-12-25 细化）

> 定位：把 §10.4（文件级）与 §11（对象结构契约）展开为可逐项领取/提交的任务；任务 ID 格式 `T<批次>-<序号>`，每项任务可独立 commit（或按标注的同主题合并为一个 commit）。
> 通用完成定义（DoD）：① 改动仅涉及依赖/动作列明文件；② 对应规则（PTOM/OC）在 `ptom_gate` 可独立通过；③ 正反例测试通过，命令统一 `python d:\filework\test.py --file <path>`（**禁 pytest**）；④ 无新增业务表/DDL/schema 键/生成物；⑤ 基线增长/过期即红；⑥ 不改现有业务语义与写入路径（除显式迁移任务）。
> 依赖总览：**M0（T0-01→T0-02→T0-03→T0-04/05/08 并行→T0-06/07/09→T0-10）→ M1（T1-01..T1-08）→ M2（T2-01..T2-10）→ M3（T3-01..T3-07，data migration 单独立项）**。

### 12.1 M0：配置 + 门禁 + 测试（零 DDL，首个可实施批次）

| 任务 ID | 内容（文件 / 符号级） | 依赖 | 验收证据 / 命令 |
|---|---|---|---|
| T0-01 | 新增 `meta/config/ptom_governance.yaml`：`schema_version/spec_ref/rules(PTOM-01..12 + OC-01..10)/layers/objects`（含 §11 的 `archetype/id_strategy/no_fsm/extension_profile/lineage/legacy_target`）、`task_table_whitelist`（含 `journey_tasks` 存量标注）、`event_vocab`、`event_ledgers`、`event_envelope`、`projection_fields`（初始占位）、`approval_waivers`（REGISTRY 18 项镜像）、`case_posting_sources`、`case_workflow_binding`、`process_instance.approval_mode`、`task_kind_policy`、`step_terms`、`group_kind_matrix`、`object_contract.{archetypes,common_fields,state_contract,reference_contract,extension_profiles,lineage_contract,legacy_aux_tasks}`；每个键必须有消费方（PT-12 自检） | — | YAML 可解析；`rules` 覆盖 PTOM/OC；`objects` 覆盖核心 schema；无无人读键 |
| T0-02 | 新增 `meta/config/ptom_baselines.yaml`：`BaselineSpec(path, segments=PTOM-01..12/OC-01..OC-10, owner='platform-governance', spec_ref=本规格, require_approval=True)`；初始条目：8 表任务白名单/`journey_tasks` 注释、`_LEGACY_TASK_DERIVATION` 6 文件、`task_events` 3 服务 4 处直插、`allowed_group_types` 漂移、`group_type` 描述漂移、`journey_task` 注释、OC 结构例外（公共列缺失/多态引用 alias/`no_fsm`/`asset_task` id 例外/`legacy_aux_tasks`）；每条含 `subject/owner/reason/expires_on/approved_by/decision_ref` | T0-01 | 手写审阅记录；`--emit-baseline` 只作初建辅助且幂等；`BaselineSpec` 校验通过 |
| T0-03 | 新增 `meta/tools/ptom_gate.py`（仿 `meta/tools/domain_tx_bo_gate.py`）：`SPEC_REF/CONFIG_REL/BASELINE_REL/RULES/IMPLEMENTED/DEFERRED_BATCH`、`run_gate(root, changed_only, base, checks, strict)`、CLI `--root/--changed-only/--base/--check/--strict/--json/--emit-baseline`；M0 实现检查：PTOM-01/02/03/05/06/07/10(基线)/11/12 + **OC-01/03/04/06**（OC-02/05/07/08 先 report-only 基线）；检查项返回 `{rule_id, subject, message, baseline_key}`；未知 check 报错；不联网/不写库 | T0-01/T0-02 | `ptom_gate --strict --check PTOM-01,...,OC-04,OC-06` 可运行；未知 check 退出非 0；无网络/写库副作用 |
| T0-04 | 修改 `meta/tools/schema_lint.py::build_enum_truth`：同 enum_type 多迁移由 last-wins 改累积合并（保留显式删除语义/`ENUM_REMOVALS` 如需）；新增 `meta/tests/architecture/test_schema_lint_enum_truth.py`（v367→v615 `task_kind` 累积回归） | T0-03 | `python -m meta.tools.schema_lint`；新测试全绿 |
| T0-05 | 修改 `meta/core/task_event_schema.py::EVENT_TYPES`：扩到实际词表（含 `confirm/production_report/exception_report/asset_confirm` 与已有 6 值）并与 `event_vocab` 一致；更新相关测试断言 | T0-01/T0-03 | 集合相等断言；`ptom_gate --check PTOM-03` 通过 |
| T0-06 | 修改 schema 描述（仅描述，不改字段/枚举）：`meta/schemas/task.yaml` `task_kind` description 去除/校正错误计数；`meta/schemas/task_event.yaml` `event_type` description 对齐词表；跑 `sync_schema --check` | T0-03/T0-04/T0-05 | `sync_schema --check --against snapshot --tracked-only`；`declaration_gate` |
| T0-07 | 修改 `meta/tests/architecture/test_task_derivation_guard.py`：不再自持白名单/基线，改读 `ptom_gate`；补 wrapper（`_tenant_scoped_execute`）/模块常量表名/`executemany` 负例；`_LEGACY_TASK_DERIVATION` 6 文件迁入基线；补 `journey_tasks` 标注 | T0-03 | 正反例全绿；wrapper 绕过用例必须 FAIL |
| T0-08 | 修改 `meta/tools/metadata_gate.py`：`GATE_STEPS` 增 `GateStep('ptom_gate', _py('-m','meta.tools.ptom_gate','--strict','--check','PTOM-01,PTOM-02,PTOM-03,PTOM-05,PTOM-06,PTOM-07,PTOM-10,PTOM-11,PTOM-12,OC-01,OC-03,OC-04,OC-06'))`；修改 `.pre-commit-config.yaml` 增 `ptom-gate` hook（entry/files 按 §10.4，`pass_filenames: false`）；同步 docstring 示例 | T0-03 | `python -m meta.tools.metadata_gate --steps ptom_gate --strict`；pre-commit 配置语法/钩子可执行 |
| T0-09 | 新增/修改测试：`meta/tests/architecture/test_ptom_gate.py`（每条 PT 至少 1 正例+1 反例，CLI exit code/baseline 审批字段/`--emit-baseline` 幂等/mutant）；新增 `meta/tests/architecture/test_object_contract_guard.py`（OC-01..08 正反例与 mutant）；更新 `meta/tests/architecture/test_task_kind_governance.py` 改调 `ptom_gate` | T0-03/T0-07 | `python d:\filework\test.py --file meta/tests/architecture/test_ptom_gate.py,meta/tests/architecture/test_task_derivation_guard.py,meta/tests/architecture/test_task_kind_governance.py` |
| T0-10 | 文档与基线收口：本规格 §11/§12 审批通过记录；补 M0 相关改动说明；确认 `git status` 只含目标文件；不提交（除非用户要求） | T0-01..T0-09 | M0 验证命令全过（见下）；无 DDL 差异 |

**M0 验证命令（按序）**：

```text
python -m meta.tools.ptom_gate --strict --emit-baseline   # 仅初建人工逐条审核后落盘
python -m meta.tools.ptom_gate --strict
python -m meta.tools.metadata_gate --steps ptom_gate --strict
python -m meta.tools.schema_lint
python -m meta.tools.declaration_gate
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python -m meta.tools.ssot_lint --fast
python d:\filework\test.py --file meta/tests/architecture/test_ptom_gate.py,meta/tests/architecture/test_task_derivation_guard.py,meta/tests/architecture/test_task_kind_governance.py,meta/tests/architecture/test_object_contract_guard.py
```

**M0 退出标准**：G1/G2/G5/G6/G10、PT-01/02/03/05/06/07/10/11/12 与 OC-01/03/04/06 在正反例及 mutant 下通过；OC-02/05/07/08 有只减不增基线；`task_events` 4 处直插已入基线；`schema_lint` 累积真源生效；无代码业务语义变更。

### 12.2 M1：审批收口 + 状态声明（零 DDL）

| 任务 ID | 内容（文件 / 符号级） | 依赖 | 验收证据 / 命令 |
|---|---|---|---|
| T1-01 | `meta/config/ptom_governance.yaml`：`approval_waivers` 按附录 B 落 18 项分类（`class/disposition/owner/reason/expires`）；`projection_fields` 加 `approval_status`（写/读白名单由 PT-09 全量扫描生成基线后人工逐条审核；现状 30 个 services 文件命中，含 generic_action/approval_flow/document_approval_gate + transfer_order/rebate_settlement/expense_projection/sales_quotation_actions+interceptor/supplier_award 等） | T0-01/T0-02 | PT-09 双向校验（YAML 候选↔REGISTRY↔waivers）；基线有审批字段 |
| T1-02 | `meta/schemas/case_action.yaml`：补 `states`（8 态 + initial/terminal 分类，仅既有 KNOWN_KEY，不改字段/枚举/DDL）；`approval_task_id` 登记为可选标准反查字段；同步 `state_contract`/`sync_schema --check` | T0-03/T0-04 | `ptom_gate --check OC-04`；`schema_lint`；`sync_schema --check` |
| T1-03 | `process_instance` 状态映射与审批：`ptom_governance.object_contract.state_contract.field_overrides` 声明 `process_instance.state/state_changed_at`；按 `process_instance.approval_mode` 二选一落地（`outsourced` → `ApprovalTaskService` 建 `tasks(type='approval')`；`self_review_logged` → 审计/事件留痕 + 任务中心只读投影），补 `process_instance_service.py` 导入/行为测试 | T1-01 | PT-06 互不 import 测试；process_instance 用例；`ptom_gate --check PTOM-06,OC-04` |
| T1-04 | PF-02 费控收敛：`meta/services/expense_service.py`、`expense_advance_service.py` 删除自写 `_create_approval_task`/经理查询，改走 `DocumentApprovalResolver` + `ApprovalTaskService`；保留 `policy_snapshot`/`origin_key` 幂等；补费控提交测试 | T1-01 | 费控提交/多级审批回归；`test_domain_rule_config_guards.py`；grep 无 `_create_approval_task` |
| T1-05 | 自审 18 项逐项补「统一审计/领域事件 + 任务中心只读投影/明确不可见」说明与测试/注释（按附录 B：benefit_enrollment/inventory_count/process_instance/rate_table/rebate_contract/engineering_change/inspection_plan/supplier_form_response/change_request/contract_revision 等 10 项 custom + 4 action_only + 1 child + 1 task + 1 external）；不改变领域状态机 | T1-01/T1-04 | 每项有落点断言或注释；附录 B 表与代码一致 |
| T1-06 | 守卫改造：`meta/tests/architecture/test_domain_rule_config_guards.py::test_approval_decision_registry_covers_all_candidates` 改为从 `approval_waivers` 读取分类/放行集合，校验与运行期 REGISTRY 双向一致（不硬编码新数，分类变更同批改配置）；新增 `meta/tests/architecture/test_approval_projection_guard.py`（G9 写/读白名单正反例） | T1-01/T1-05 | 新/改测试全绿；`--check PTOM-09` 通过 |
| T1-07 | `meta/services/approval_handlers.py` 静态映射（提交 8/撤回 6）停止新增；按 YAML `approval:` 派生路径补测试/登记（新增对象不新增静态映射）；更新迁移清单 | T1-01 | 静态映射数量不增长断言；新增对象走派生用例 |
| T1-08 | `ptom_gate` 启用 PTOM-09 全量（含写/读基线）；`metadata_gate`/pre-commit `--check` 增补 `PTOM-09`；回归 M0 全套 + 审批相关测试 | T1-01..T1-07 | `python -m meta.tools.ptom_gate --strict --check PTOM-09,PTOM-12,OC-04`；审批测试集全绿 |

**M1 验证附加**：`python d:\filework\test.py --file meta/tests/architecture/test_domain_rule_config_guards.py,meta/tests/architecture/test_approval_projection_guard.py`；附录 B 逐项确认。

### 12.3 M2：流程 / 事件 / 案例 / 投影 / 血缘（零 DDL 优先）

| 任务 ID | 内容（文件 / 符号级） | 依赖 | 验收证据 / 命令 |
|---|---|---|---|
| T2-01 | 新增 `meta/core/event_contract.py`：`validate_event_envelope(payload, event_name, required_fields)`（字段集合=事件信封；event_name ∈ `event_names.ALL_EVENTS` 或 `app.yaml events.publish`）；单测正反例 | T0-01 | `python d:\filework\test.py --file meta/tests/unit/test_event_contract.py`（或归入 event 测试） |
| T2-02 | `ptom_governance.yaml`：补全 `event_ledgers`（6 账的 writers/append_only/envelope_mapping/id_strategy/retention）、`event_vocab`（task_events 实际词表）；`ptom_gate` 启用 PTOM-10 全量（直插扫描/信封/writer/`change_events.status` 仅 dispatcher/`accepted_*` 投影） | T0-03/T0-05/T2-01 | `ptom_gate --strict --check PTOM-10`；`event_vocab` 与 `EVENT_TYPES`/YAML/实际写入一致 |
| T2-03 | 迁移 `task_events` 4 处直插（3 服务）：`work_execution_service.py` L2576/L3089 → `record_task_event`/`record_transition`；`production_reporting_service.py` L1371（`EVENT_TABLE` 常量→`record_task_event`，`production_report`）；`asset_task_service.py` L194（raw SQL `% EVENT_TABLE`→`record_task_event`，`asset_confirm`）；保持幂等/事件字段等价测试 | T2-02 | AC-04：`meta/services` 无直接 insert 基线清零；业务回归（work_execution/production/asset 测试） |
| T2-04 | 新增 `meta/tests/architecture/test_event_write_entry_guard.py`（G2）：扫 `meta/services` 直插事件表（含模块常量/格式化 SQL/wrapper）；登记 `service_events` 5 writer 基线（sales_order_guard 只读）与 `accepted_*` 投影断言；`task_events` 直插清零后 locked | T2-02 | G2 正反例；`ptom_gate --check PTOM-10`；`sales_order_guard_service` 只读用例 |
| T2-05 | 案例闭环：`case_type.workflow_key` 二选一（① 开案启动 `workflow_run` + 进度展示；② 标 deprecated 并移除悬空声明）；`case_posting_sources`/派生单据测试（inventory→`case_action`、grc→`case`、delivery→原交付）；`case_action` 幂等断言 | T1-02/T2-02 | `test_task_exception_case.py` + workflow 用例 + `ptom_gate --check PTOM-08` |
| T2-06 | 投影声明：`meta/schemas/cases.yaml`/`case_line.yaml` 补 `semantics.redundancy`（`cases.total_qty/total_amount` aggregate from `case_lines`；`case_lines.qty_dispositioned` aggregate where executed）；`sales_order_schedule.yaml` 补 `accepted_*` stored/`maintained_by`/`consistency`；`approval_status` 的 projection_fields 一致性接入 `consistency_guard` 审计（只审计不写入）；`sync_schema --check` | T1-01/T2-02 | `consistency_guard` 审计通过；`schema_lint`；`sync_schema --check`；不改写入路径 |
| T2-07 | 任务定义血缘：任务创建路径（`meta/core/child_task.py` 等）写入固定键 `inputs.template_id/template_version`（或 `meta.template_ref`，按 §11.4 决策选定一种并测试）；`case_type.workflow_key` 最终态与 OC-07 校验 | T2-05 | 新建任务血缘字段/快照断言；`ptom_gate --check OC-07`（若 M2 启用 strict） |
| T2-08 | `process_instance` 审批模式服务落地（与 T1-03 配置结论一致）：`process_instance_service.py` 测试 + import 方向守卫；`case`/`task` 跨层互写断言 | T1-03 | PTOM-06 互不 import；相关 service 用例 |
| T2-09 | 事件信封中继：`meta/services/change_notification_service.py`（`publish_event` 边界）与 `meta/core/event_outbox.py`（`enqueue_event` 边界）把 `actor/occurred_at/trace_id/subject_type/subject_id(str)` 映射进 `payload`；不改老表列；补单测 | T2-01/T2-02 | 信封字段测试；`change_events.status` 仅 dispatcher 写；无 DDL |
| T2-10 | `ptom_gate` 启用 PTOM-04 gate 部分、PTOM-08、PTOM-10 全量、PTOM-12；`metadata_gate`/pre-commit 更新检查集；跑 M2 验证全套 | T2-01..T2-09 | `python -m meta.tools.ptom_gate --strict --check PTOM-04,PTOM-08,PTOM-10,PTOM-12`；`test_workflow_engine.py`/`test_workflow_definition_all.py`/`test_projection_write_owners.py` 等 |

### 12.4 M3：存量收敛与迁移（data migration 单独立项）

| 任务 ID | 内容（文件 / 符号级） | 依赖 | 验收证据 / 命令 |
|---|---|---|---|
| T3-01 | task_kind 分桶/命名收敛：`ptom_governance.task_kind_policy.buckets` 落 5 桶与冻结集合（含 `channel_*` 17 个、5 大写值改名/deprecated 方案）；如需改枚举/种子另立 `meta/migrations/v61x__task_kind_cleanup.py`（owner/评审/回滚） | T0-01/T0-04 | 分桶配置被 PT-11 消费；无 M0 描述/计数漂移；迁移单独评审 |
| T3-02 | `task_group`↔`task_kind` 接线：`meta/services/task_group_service.py`/`meta/core/child_task.py` 校验 `task_kind_profiles.allowed_group_types`；seed `location` 归一化或矩阵规则；`group_type` 描述与 7 值一致（`service_dispatch` 决策：补枚举或删描述，补枚举走 migration） | T0-01/T3-01 | 非法组合被拒测试；PT-04；`group_type`/profile 一致性 |
| T3-03 | 术语/注释修正：`task_template/work_order_operation/work_definition_operation/case` 等 description 按 `step_terms` 归一；`journey_task.yaml` 头注释 `blocking_flag`→`is_blocking`；`sync_schema --check` | T0-01 | PT-07 description lint；`sync_schema --check` |
| T3-04 | 旁支任务收敛：按 `object_contract.legacy_aux_tasks` 执行 M3 决策（`project_task/journey_task/background_tasks` 四选一 legacy_target + owner/expires；`task_run` 固定 no_fsm/job_execution_record）；如需改表/删除/视图另立 migration；补回归防护（新代码不得依赖） | T0-01/T0-02 | OC-08 严格通过；迁移/删除方案单独立项；相关测试 |
| T3-05 | `asset_tasks` 主键对齐：现状 `id + task_id` vs `warehouse_tasks/production_tasks` PK=`task_id`；评审后如对齐另立 migration（含兼容读、回滚、数据校验）；否则登记永久例外并说明理由（基线只减不增） | T0-02 | 决议记录；OC-02 通过；若有 migration 另附 down/快照校验 |
| T3-06 | `case_type.workflow_key` 最终收口（若 M2 未完成）：接线或 `deprecated` + 字段声明清理；测试覆盖 | T2-05 | AC-11；PTOM-08/OC-07 |
| T3-07 | 全量门禁严格模式：`ptom_gate --strict` 启用全部 PTOM-01..12 + OC-01..10；`metadata_gate`/pre-commit 同步；更新基线清零事项与残余例外清单；最终验收 | T3-01..T3-06 | 全量 `metadata_gate`、`schema_lint`、`declaration_gate`、`sync_schema --check`、相关 service/架构测试 |

### 12.5 并行、回滚与提交切分建议

- **可并行**：M0 中 `T0-04（schema_lint 累积）` / `T0-05（event 词表）` / `T0-08（metadata_gate/pre-commit）` 可并行；M1 的 `T1-04（费控 PF-02）` 与 `T1-02（case_action states）` 可并行；M2 的 `T2-05（案例）` 与 `T2-03/04（事件）` 可并行，但 `T2-07` 依赖 `T2-05` 决策。
- **提交切分**：建议 M0 拆 4 个 commit：① `config+baselines+ptom_gate+测试`（T0-01..03,09）；② `schema_lint`（T0-04）；③ `事件词表/描述/schema 同步`（T0-05/06）；④ `守卫改造+metadata_gate/pre-commit`（T0-07/08）。M1–M3 每任务或同主题小 commit；不得在同一 commit 混入仓库/审批/事件三类改动。
- **回滚**：M0/M1/M2 无 DDL，回滚即 revert；M2 触及 schema 描述/`semantics.redundancy` 后回滚须重跑 `sync_schema --check` 与 `ptom_gate --strict`；M3 migration 单独 down + 数据快照比对。
- **禁止项**：不得为过门禁扩大基线/白名单；不得新增 schema YAML 键/生成物（`KNOWN_KEYS`/`CONSUMERS` 未登记）；不得绕开 `record_task_event`/统一事件入口；不得用「读取 approval_status 作审批判定」；不得在 M0–M2 引入 DDL。
- **前置决策**：§9 Q1–Q7（尤其 `process_instance` 审批模式、`case_type.workflow_key` 接线/deprecated、`task_group_type` 枚举/desc、task_kind 大写/渠道处理、旁支任务收敛目标）须在对应批次开始前确认；未确认项先落只读基线，不做破坏性迁移。

---

## 13. 剩余迁移实现方案细化（M3-M 批次，待评审执行）

> 范围：仅覆盖 §12.4 M3 中**必须改数据/DDL** 的残余项（MM-01 task_kind 清理、MM-02 旁支任务收敛、MM-03 asset_tasks 主键、MM-04 service_dispatch 枚举），以及可零 DDL 先行的前置防护。
> 原则：每项独立 migration（单一 `BEGIN IMMEDIATE` + 幂等 + `verify()` + 反向 down + 快照/行数断言），不与其他批次混 commit；未过评审不得在 main 执行数据迁移。
> 版本号约定：实施时取 `meta/migrations/v<当前最大版本+1>`（现最大 `v692`；若并发已占用顺延），名称固定语义前缀（`task_kind_cleanup` / `legacy_aux_*` / `asset_tasks_pk` / `task_group_service_dispatch`），不得改既有 `v596/v609` 等历史迁移。
> 执行前置：`python scripts/service_manager.py acquire-session` 取私有槽位验证、`test.py --file meta/tests/migrations/<新迁移测试>`、迁移前复制 DB 快照并记录 `BEFORE` 行数。

### 13.1 MM-01：`v6xx__task_kind_cleanup.py`（T3-01 数据迁移，高优先）

**现状证据（2026-12-25 实测）**

| 面 | 事实 |
|---|---|
| 枚举真源 | `meta/schemas/task.yaml` `task_kind.enum_values` 51 值（含大写 5 值）；`meta/migrations/v596__hcm_performance_metadata.py` `TASK_KIND_SEED_VALUES` / `TASK_KIND_ALLOWED` 追加 5 个评审投影值；`v609` 追加 `after_sale_deadline` / `after_sale_arbitration`（已入 schema，见附录 N） |
| 运行代码 | `meta/services/performance_task_sync.py` L23-27 `TASK_KIND_SELF/MANAGER/PARTICIPANT/ACK/APPROVAL` 作为 `tasks.task_kind` 写值，并嵌入 `origin_key`（`perf:<review_id>:<KIND>[:<pid>]`，L124/134/152/163） |
| 种子表 | `task_kind_profiles.kind` 5 个大写行由 `v596` 插入；`v596._do_task_kind_enum` 写入 `enum_values(enum_type_id='task_kind', code=<大写>)` |
| CHECK | `generated_schema.sql` `tasks.task_kind CHECK (...)` 含 5 个大写值；放宽/重建由 `meta.core.schema_generator.rebuild_table_with_checks(db, 'tasks', {'task_kind': [...]})` 完成（v596 L858-865 已用同一入口） |
| 测试 | `meta/tests/service/performance/test_performance_flow.py` 断言大写 kind 投影；`ptom_gate` PTOM-11 约束 `uppercase_legacy` 只减不增与 `performance` 桶 |
| 渠道值 | 17 个 `channel_*` + 5 个渠道/门店异常值（`atp_calibrate/offline_conflict/store_short_pick/promise_recalc/pickup_slot_release`）已在 `task_kind_policy.buckets.channel_alert` 冻结，本迁移**不**触碰 |

**改名校验清单（评审输入）**

| 旧值 | 新值（snake_case） | 说明 |
|---|---|---|
| `SELF_EVAL` | `performance_self_eval` | 绩效自评任务 |
| `MANAGER_EVAL` | `performance_manager_eval` | 绩效评估任务 |
| `PARTICIPANT_FEEDBACK` | `performance_participant_feedback` | 360 反馈任务 |
| `EMPLOYEE_ACK` | `performance_ack` | 绩效结果确认任务 |
| `APPROVAL` | `performance_approval` | 绩效审批任务（`type='approval'` 任务） |

**实施步骤（严格按序）**

1. **S1 schema/配置（先合入，零数据变更）**
   - `meta/schemas/task.yaml`：`enum_values` 5 个大写值改名并同步 `label/color`；`description` 不再出现旧映射；运行 `sync_schema --generate` 更新 `generated_schema.sql` 的 `task_kind CHECK`（仅 CHECK 值域变化 + 时间戳，无新列/表）。
   - `meta/config/ptom_governance.yaml`：`task_kind_policy.uppercase_legacy: []`、`buckets.performance: [performance_self_eval, performance_manager_eval, performance_participant_feedback, performance_ack, performance_approval]`、`frozen_buckets` 保留 `performance`；`task_kind_policy.uppercase_disposition: renamed_in_v61x`。
   - `meta/services/performance_task_sync.py`：5 个常量值改为新名（常量名可保留兼容）；`origin_key` 使用新值生成。
   - `meta/tests/service/performance/test_performance_flow.py` 及相关夹具：断言新值；保留迁移测试断言旧值仅存在于历史迁移文本。
   - 生成物重放：`python -m meta.tools.rule_catalog --write`、`gen_capability_matrix`、`gen_state_field_matrix --check`、`sync_state_catalog --check-codes`。
2. **S2 新迁移 `meta/migrations/v6xx__task_kind_cleanup.py`**
   - 结构照 `v596`：`migrate(db_path)` 单一 `BEGIN IMMEDIATE`；`verify(db_path)` 断言；`downgrade(db_path)` 反向映射；文件头写明 owner=`platform-governance`、评审记录、回滚方法。
   - 事务内操作（全部幂等：先查后改、重复执行 `[SKIP]`）：
     - a) `enum_values`：`UPDATE enum_values SET code=?, name=? WHERE enum_type_id='task_kind' AND code=?`；若目标新值已存在则删除旧值行，避免唯一键冲突（`(enum_type_id, code)`）。
     - b) `task_kind_profiles`：同租户按 `kind` 改名（`UPDATE task_kind_profiles SET kind=? WHERE kind=?`）；若已有新 kind 行则合并/停用旧行（先查 `tenant_id`，审计列保留）。
     - c) `tasks`：`UPDATE tasks SET task_kind=? WHERE task_kind=?`（分批或全量，记录 `rowcount` 存入日志）。
     - d) `tasks.origin_key`：对 `doc_ref_type='performance_review'` 行做确定性替换：`REPLACE(origin_key, ':SELF_EVAL', ':performance_self_eval')` 等 5 条；`perf:<id>:PARTICIPANT_FEEDBACK:<pid>` 同样命中前缀段。若不改 origin_key，则旧开放任务的幂等键与 `_wanted_tasks` 新键不匹配会重复建任务，故必须同步替换；`downgrade` 反向替换。
     - e) 提交前查一次 `tasks` 中旧值计数必须为 0；提交后调用 `rebuild_table_with_checks(db_path, 'tasks', {'task_kind': <schema 51 新值列表>})` 同步 CHECK（幂等，检测旧值已不存在则跳过）。
   - 禁止：不改 `v596/v609` 历史文件；不动 `channel_*` 值；不改 `tasks.status/type`；不删 `enum_values` 非 task_kind 行。
   - `verify()` 必须断言：① 5 个新 code 在 `enum_values` 且 5 个旧 code 为 0；② `task_kind_profiles` 新 kind 各 1 行（或合并后存在），旧 kind 0 行；③ `tasks` 旧值 0 行、`origin_key` 旧标记 0 行；④ `tasks` 表 DDL CHECK 含新值不含旧值；⑤ `channel_alert` 17 个 `channel_*` 与 5 个存档值未变。
   - **回滚**：`downgrade` 反向替换 `tasks`/`task_kind_profiles`/`enum_values`/`origin_key`，再 `rebuild_table_with_checks` 恢复旧 CHECK 列表；使用迁移前 DB 备份对照行数；备份路径与 sha256 记入迁移日志。
3. **S3 校验与验收**
   - `python d:\filework\test.py --file meta/tests/migrations/test_task_kind_cleanup_migration.py`（新增：正向幂等重放两次、downgrade 后旧值恢复、verify 失败路径）。
   - `python d:\filework\test.py --file meta/tests/service/performance/test_performance_flow.py`。
   - `python -m meta.tools.ptom_gate --strict`（PTOM-11 期望 `uppercase_legacy` 为空且无 WARN）。
   - `python -m meta.tools.sync_schema --check --against snapshot --tracked-only`、`schema_lint`、`declaration_gate`。
4. **提交切分**：① schema/config/代码/测试（无数据迁移执行）；② migration 文件 + 迁移测试（审核通过后执行本地库并验证）；两者分开 commit，便于 revert。若生产库需执行，按 `docs/MIGRATION_GUIDE.md` 走备份→执行→verify→灰度观察，未过评审不执行。

**渠道 17 值决策**：本批保持 `channel_alert` 冻结桶（含 2 个 `after_sale_*` 追加值），不做迁出；若后续新建告警/通知模块，另立 `v6xx__channel_alert_task_migration.py`，将其迁出为通知事件并保留任务只读投影，ID/幂等键不变，属独立项目（实现方案细化见 §14.2 MM-06）。

### 13.2 MM-02：旁支任务表收敛方案（T3-04；先零 DDL 防护，再单独立项）

**现状证据（2026-12-25 实测）**

| 表 | schema/DDL | 写路径 | 读路径 | 结论 |
|---|---|---|---|---|
| `project_tasks` | `meta/schemas/project_task.yaml` 存在；`generated_schema.sql` 有表 | **唯一写者** `meta/services/stock_segment_service.py` L428-444（`INSERT INTO project_tasks` 自动建 ROOT 活动任务） | `purchase_order_guard_service.py` L864、`labor_service.py` L213、`work_order_service.py` L1690、`stock_segment_service.py` L361-442；`work_order_execution_service.py` 有表名常量 | 决策：保持 `readonly_until_migration`（owner platform-governance，expires 2027-06-30）；新写者必须禁止 |
| `journey_tasks` | `meta/schemas/journey_task.yaml` 存在（6 态） | **唯一写者** `meta/services/journey_service.py`（5 处引用） | 同左（只读自身） | 决策：保持 `readonly_until_migration`；作为离场清单闭包文档（非任务），未来并入职级流程另立迁移 |
| `background_tasks` | **无 schema YAML、无 DDL**（`generated_schema.sql` 无此表） | `meta/services/deletion_service.py` L241-244 `INSERT INTO background_tasks`（`_schedule_async_delete`，异常分支自动回退同步删除 L246-251） | 无 | 悬空表：**决策 `retire`**；先零 DDL 清理：`_schedule_async_delete` 改为直接走同步删除（或删除该分支并保留日志），去掉对不存在表的插入；代码清理失败时再补 migration 建表/迁移历史语义 |

**实施方案**

1. **P1 零 DDL 防护（可立即做，不触及数据）**
   - `ptom_governance.object_contract.legacy_aux_tasks` 每项补 `writers: [...]` 白名单（`project_task: [meta/services/stock_segment_service.py]`、`journey_task: [meta/services/journey_service.py]`、`background_tasks: [meta/services/deletion_service.py]`（待 retire 后置空））。
   - OC-08 增加 AST/正则扫描：`meta/services/**/*.py` 出现 `INSERT INTO <legacy_table>` / `UPDATE <legacy_table>` / `DELETE FROM <legacy_table>`（写入语义）时，文件必须在对应 `writers` 白名单；新增写者直接 ERROR；白名单只减不增，须人工审批。
   - 测试：`test_ptom_object_boundary_guard.py` 增加正反例（临时目录写入 `INSERT INTO project_tasks` 命中；白名单文件通过）；`ptom_gate --strict` 全绿。
2. **P2 `background_tasks` 退役（零 DDL 代码清理）**
   - `deletion_service.py::_schedule_async_delete` 保留签名，内部移除无表 INSERT，直接调用 `_delete_polymorphic_children_sync(...)`（与现有异常兜底同路径），日志记录 `fallback_sync`；或仅在存在表时异步（用 `SELECT name FROM sqlite_master` 判断），默认同步。
   - 回归：定位/补充 `meta/tests/service/deletion/*`（或该服务现有测试）用例断言多态子对象删除仍同步生效、无 `no such table` 警告。
3. **P3 表级收敛（单独立项，需 migration）— 2026-12-25 已执行第一阶（见附录 Q）**
   - `project_tasks`：【复核结论】与 `spec-project-type-object-model-research-2026-10-31.md` Q3 / 本规格 FR-004 / 反模式 #24（计划层只产需求、不生成 `tasks`）一致：`project_tasks` **不与 `tasks` 合并**，被 12+ 表以 `project_task_id INTEGER` 外键引用，id 语义不可替换；故收敛路线改为「归 `plan_node` + 停写隐式建根任务 + 服务层禁直写」，零 DDL、无数据迁移，读方（`purchase_order_guard_service/labor_service/work_order_service/stock_segment_service`）无需改造。原「停写→双写→视图/回填 tasks」方案因与 Q3 冲突作废。
   - `journey_tasks`：与 HR 入职/离场流程统一时治理；先冻结写路径（`journey_service` 唯一写者），迁移方案待流程模块评审，不在本批（实现方案细化见 §14.1 MM-05）。
   - `background_tasks`：若 P2 采用 retire 且确认无外部消费（全仓仅 `deletion_service` 1 处），不建表；如发现生产库有历史数据，另立数据清点 migration（只读导出归档后删除），不自动建表。
4. **验收**：OC-08 strict PASS；无新增写者；`background_tasks` 相关日志无 `no such table`；零 DDL 批次只改配置/代码/测试；P3 均单独立项评审。

### 13.3 MM-03：`asset_tasks` 主键对齐（T3-05，决策已收口为永久例外）

**现状证据**

- `asset_task.yaml`：`id` 自增主键 + `task_id` 唯一（`UNIQUE (tenant_id, task_id)`，`generated_schema.sql` L364-375）；`semantics.business_key: [task_id]`；`task_id` 为 string（`v687__task_id_string_columns.py` 已加宽）；`asset_task_service`、`wms_task_confirm_api`、`wms_mobile_api` 读写。
- 对比：`warehouse_task` / `production_task` 为 1:1 扩展且共享 `task_id` 主键，资产作业仓储层按 `id` 通用 API 使用。

**决议**：**保持现状（永久例外）**，`ptom_governance.objects.asset_task.pk_exception: true` + `pk_exception_reason` 已登记（附录 O O5）；OC-02 通过且无 WARN。理由：`task_id` 已有租户内唯一约束 + 服务层 1:1 校验，对齐主键需重建表并改通用 API/前端 `id` 口径，收益低、回归面大。

**如评审推翻，迁移预案（单独立项）**

1. 新建 `asset_tasks_new`（`task_id VARCHAR(200) PRIMARY KEY REFERENCES tasks(id)` 语义，其余列不变，保留 `tenant_id/uid/created_at`）；
2. 迁移数据 `INSERT INTO asset_tasks_new SELECT ... FROM asset_tasks`，先校验无重复 `task_id`、无孤儿 `task_id`；记录 `BEFORE/AFTER` 计数；
3. `DROP TABLE asset_tasks; ALTER TABLE asset_tasks_new RENAME TO asset_tasks`（SQLite 关 `PRAGMA foreign_keys`，事务内完成）；
4. 同步 schema `semantics`（去掉 `id` 主键语义或标 legacy）、`models_annotations.py`、`asset_task_service` / `wms_task_confirm_api` / `wms_mobile_api` 查询键；`verify` 校验行数一致、`task_id` 唯一、1:1 tasks 存在；`downgrade` 反向重建含 `id` 自增表；E2E/服务用例回归 `test_asset_operation_kind_migration.py`、`test_wms_task_confirm_api.py`、`test_wms_mobile_api.py`。

### 13.4 MM-04：`service_dispatch` 枚举决策（T3-02 收口，零 DDL）

- 现状：`task_group.group_type` 7 值枚举（`warehouse_order/pick_batch/count_batch/production_dispatch/vas_batch/transport_trip/load_batch`）；`service_dispatch` 仅历史描述漂移（已在附录 O 清理），迁移种子中无该值；`ptom_governance.group_kind_matrix.service_dispatch` 已决策 `{decision: not_added_no_migration, owner: platform-governance}`，PTOM-04 校验闭环。
- 结论：**不补枚举、不做迁移**；如未来出现真实派工场景，另立 `v6xx__task_group_service_dispatch_enum.py`：`task_group.yaml` 枚举 + `group_kind_matrix.group_types` 同步 + `sync_schema --generate` CHECK 重建 + seed profile `allowed_group_types` 补值 + 迁移测试，按迁移流程执行。

---

## 14. 剩余两项收敛实现方案细化（M3-R 专项，待评审；2026-12-25）

> 范围 = §13.2 P3 剩余专项：① `journey_tasks` 与入离职流程并轨（MM-05）；② 渠道 17+5（含 2 个 `after_sale_*` 共 24 值）迁出告警模块（MM-06）。
> **2026-12-25 复审修订**：§14.3 按「单一事实 + 元数据模型驱动」对目标模型、配置真源、tasks 映射、迁移编号与门禁作了修订；§14.1/§14.2 与 §14.3 冲突处，**以 §14.3 为准**（§14.1.1/§14.2.1 现状证据仍有效）。
> 原则：零 DDL 优先；每批独立 commit 可 revert；迁移文件不碰历史（v590/v609/v614/v693 只读）；`migration_policy`/`migration_lint` 契约齐全（`migrate_pg`/`requires_tables`/`prerequisites`/`verify`/`rollback`）；测试唯一入口 `python d:\filework\test.py --file ...`；每项须评审通过后才写 migration / 执行数据迁移。

### 14.1 MM-05：`journey_tasks` 与入离职流程并轨

#### 14.1.1 现状证据（实测）

| 维度 | 事实 | 证据 |
|---|---|---|
| 父对象 `journey` | 5 态 `draft/in_progress/on_hold/completed/cancelled`；`process_instance_id` 必填（流程状态为唯一真源）；`journey_type ∈ {onboarding, offboarding, transfer, mobility}` | `meta/schemas/journey.yaml`、`journey_service.py` L37-54 |
| 子表 `journey_task` | 流程清单项（非执行任务，不挂执行器/工序）；int 自增 id、`journey_id` 必填、`task_code`（标准 `account_provision/asset_issue/asset_return/access_revoke/training/knowledge_transfer/settlement/qualification_archive/other`，可码表扩展）、`task_name`、`assignee_role`、`due_date`、6 态 `pending/in_progress/completed/blocked/skipped/cancelled`、`is_blocking`（SS17 离场阻断唯一真源）、`completed_at`、`remark`；`skip_auto_menu: true`（无独立菜单/API） | `meta/schemas/journey_task.yaml` L18-273 |
| 写路径（唯一） | `meta/services/journey_service.py`：`create_journey` / `complete_task` / `complete_journey`（统一经状态机 + `apply_state`；force 需权限码 + 写 `audit_logs`）/ `cancel_journey`（取消旅程与未完成清单项）；`journey_bridge.py` 为流程终态→旅程状态唯一桥；OC-08 `object_contract.process_checklists.journey_task.writers=[meta/services/journey_service.py]`、`forbidden_fields=[executor_type, assignee_user_id, task_kind]`（PTOM J5 从 `legacy_aux_tasks` 移出） | `ptom_governance.yaml` `object_contract.process_checklists` |
| 业务入口 | `employee_lifecycle_service.py` 4 处 `create_journey_best_effort`：hire→`onboarding`（L253）、transfer 两条路径→`transfer`（L358/L479）、terminate→`offboarding`（L660）；`create_journey_best_effort` 尽力而为，失败返回 `None` 不阻断主事务 | `employee_lifecycle_support.py` L225-255、`employee_lifecycle_service.py` |
| 模板 | `JOURNEY_TEMPLATES` 3 模板 9 项：onboarding 3（`onboarding_document/access_provision/probation_goal`）、transfer 3（`work_handover/access_update/payroll_notice`）、offboarding 3（`asset_return`/`access_revoke` 为 `is_blocking=True`、`final_payroll`）；**缺 `mobility` 模板**（`JOURNEY_TYPES` 有 `mobility`，生成 0 项清单） | `employee_lifecycle_support.py` L40-65 |
| 阻断闭环（J4 已接线） | `process_instance_service.transition_state` 在流程终态前调 `journey_bridge.preflight_process_state`（enforce + 未完成阻断项 → `JourneyError('blocking_tasks_open')`，流程状态不推进），终态落库后调 `journey_bridge.on_process_state`（completed→`complete_journey`；rejected/withdrawn/cancelled/corrected/reversed→`cancel_journey`）；`journey_blocking_gate` 声明式配置 `meta/config/journey_bridge.yaml`（默认 enforce，`tenants` 灰度 warn：记日志 + 审计 + outbox `forced=true`）；`force=True` 需 `journey:force_complete` 权限（`system:<service>` 豁免）并落 `audit_logs` | `meta/services/journey_bridge.py`、`meta/config/journey_bridge.yaml`、`process_instance_service.py` |
| 事件 | outbox：`journey.created` / `journey.task_completed` / `journey.completed`（C8）；`complete_journey(force=True)` payload 记 `forced` / `forced_by` / `remark` / `open_blocking_tasks`；取消（cancel）不发 `journey.completed` | `journey_service.py` |
| 守卫/测试 | `test_journey_service.py`（含 force 权限/审计、cancel 幂等）；`test_journey_bridge.py`（completed/阻断拒绝/warn/force/取消/幂等）；`test_journey_metadata_guard.py`（rules↔transitions 一致 + 状态机拒绝非法转换）；`test_hire_flow.py`、`test_transfer_same_legal.py`、`test_terminate_offboarding.py`；`test_task_derivation_guard.py`（白名单已登记 `journey_tasks` 存量标注；wrapper SQL 参数位与模块常量表名扫描）；`journey_service.py` 走 `state_action.apply_state`（`test_status_write_boundary` 基线归零）；`journey_task.yaml` 统一 `is_blocking`（PTOM-07 `step_terms` 清空）；PTOM J5 归 `process_checklist`（OC-08 守 writers + 禁扩执行字段） | J0/J1/J2/J4/J5 实测 |
| PTOM 定位 | §11.1「流程子表，非执行实例」；§11.4：「不得将其晋升为第二套执行任务系统；如未来需要执行能力，必须建 `tasks` 行并回指 `journey_task`」 | 本规格 §11 |

#### 14.1.2 并轨决策（评审二选一）

| 选项 | 结论 | 说明 |
|---|---|---|
| **D1（推荐）保留为流程清单子表，并轨 `process_instance` 流程域闭环** | 采纳 | `journey_task` = 入转调离清单项（checklist item），语义≠可执行任务：`is_blocking` 离场阻断门、`assignee_role` 角色分派、`task_code` 模板编码；不并入 `tasks`、禁扩 `executor_type/assignee_user_id/task_kind` 等执行内核字段。终态治理：新增 archetype `process_checklist`（`auto_int/state_required/closure`），`objects.journey_task` 由 `legacy_aux_task` 移出；OC-08 保留「仅 `journey_service.py` 可写 `journey_tasks`」白名单并新增「禁增执行内核字段」扫描（照 P3 `project_task`→`plan_node` 的收敛范式，附录 Q）。 |
| D2（备选）并入 `tasks`：每清单项 1 条 `tasks` 行 + `journey_tasks` 保留为阻断真源 | 仅在评审明确要求「入离职清单进统一任务中心」时启用 | 需新增 `task_kind`（建议 `hr_journey_checklist`，同步 profile/桶/枚举 CHECK）+ 幂等映射 + 状态映射；详见 14.1.4 迁移预案。成本高、双写一致性风险大。 |

#### 14.1.3 D1 实施任务（按批，每批独立 commit）

| 批次 | 任务 | 改动点 | 验收 |
|---|---|---|---|
| J1 语义/文档收口（零 DDL） | ① `journey_task.yaml` 头注释/描述 `blocking_flag`→`is_blocking`，描述补「流程清单项（非执行任务），不挂执行器/工序」；② `ptom_governance.step_terms.journey_task_blocking_flag_desc` 基线清空；③ 本规格 §11 对应行补「流程清单项」限定 | `meta/schemas/journey_task.yaml`、`meta/config/ptom_governance.yaml`、本规格 | `ptom_gate --strict` 22/22；PTOM-07 步骤术语测试通过 |
| J2 写口/读口守卫 | ① OC-08 维持 `journey_task.writers=[meta/services/journey_service.py]`（只减不增）；② `test_task_derivation_guard.py` 任务类表白名单登记 `journey_tasks` 并标注「流程子表，非执行实例」，补 `_tenant_scoped_execute` wrapper SQL 参数位扫描用例（现状盲区见 §11.5） | `meta/tests/architecture/test_task_derivation_guard.py`、`ptom_governance.yaml` | `python d:\filework\test.py --file meta/tests/architecture/test_task_derivation_guard.py` |
| J3 模板声明化 + 缺型补齐 | ① `JOURNEY_TEMPLATES` 从 Python 常量抽为声明式配置 `meta/config/journey_templates.yaml`（键：journey_type → `[{task_code, task_name, assignee_role, due_days, is_blocking}]`）；② 补 `mobility` 模板（或显式 `mobility: []` + 校验告警），`JOURNEY_TYPES` 与模板键一致性校验；③ `create_journey_best_effort` 改读配置并复用 `create_journey` 必填校验 | `employee_lifecycle_support.py`、新增配置文件、相关测试 | `test_journey_service.py`、`test_hire_flow.py`、`test_transfer_same_legal.py`、`test_terminate_offboarding.py` 全绿 |
| J4 阻断闭环接线 | ① terminate/offboarding 完成路径调用 `complete_journey`（捕获 `JourneyError('blocking_tasks_open')` 转业务错误码或按评审 decided 策略；`force` 需权限+审计）；② `process_instance` 到达 `completed/rejected/withdrawn` 时同步旅程状态（映射表见下）；③ 新增用例覆盖「未完成阻断任务→离场被拒」「完成后→通过」「force→事件记 `forced`」 | `employee_lifecycle_service.py`、`journey_service.py`（可能 `process_instance_service.py`） | 新增/更新用例：离场拒绝/放行/force 三条路径 |
| J5 终态归类（评审后） | 若维持 D1：`ptom_governance` 增 `process_checklist` 原型、`objects.journey_task` 移出 `legacy_aux_tasks`、OC-08 新增「禁扩执行字段」扫描、`legacy_aux_tasks` 仅剩 `background_tasks/task_run`；若选 D2：走 14.1.4 迁移。**已按 D1 完成**：`object_contract.process_checklists` 承接 writers 白名单 + `forbidden_fields` 扫描 | `ptom_governance.yaml`、`ptom_gate.py`、`test_ptom_object_boundary_guard.py`、本规格附录 | `ptom_gate --strict`；边界守卫测试通过 |

**J4 状态映射（`process_instance` → `journey`）**

| process_instance 状态 | journey 动作 | journey_task 影响 |
|---|---|---|
| `draft`/`in_progress`/`pending_approval`/`approved`/`approved_waiting`/`processing`/`failed`/`reactivated` | 旅程保持 `draft`/`in_progress` | 不变 |
| `completed` | 调 `complete_journey`（存在未完成 `is_blocking=1` 清单项则拒绝，`force=True` 才越权） | 未完成阻断项需先 `complete_task` |
| `rejected`/`withdrawn`/`cancelled`/`corrected`/`reversed` | 旅程置 `cancelled`（不触发 `journey.completed`） | 未完成项置 `cancelled`（不删行） |

**J4 风险控制**：离场由「不阻断」变为「可能拒绝」属语义变更，建议配置开关（如 `journey_blocking_gate: warn|enforce`，默认 `enforce`，灰度按租户），评审确认后实施；`force=True` 必须写审计（`remark` + outbox `forced=true`）。

#### 14.1.4 D2 迁移预案（仅选 D2 时启用，v694；不选则本节不执行）

1. **枚举与 profile**：`task.yaml` `task_kind` 新增 `hr_journey_checklist`（label「入离职清单项」，同步 `task_kind_profiles` 种子 `category='process'`、`allowed_group_types=[]`、`PTOM-11` 桶新增 `journey` 或归 `shared_service`，评审定）；`generated_schema.sql` CHECK 重放。
2. **幂等映射**：`tasks.id = uuid5(<固定命名空间>, 'journey_task:%s' % journey_task.id)`（对齐 `notification_task_bridge.inbox_task_id` 做法）；`tasks.origin_key = 'journey_task:<journey_task_id>:<task_code>'`；`tasks.inputs = {journey_task_id, journey_id, task_code, assignee_role, is_blocking, legacy: 'journey_tasks'}`；`tasks.parent_task_id = NULL`；`title = task_name`；`due_at = due_date`；`executor_type='human'`、`task_kind='hr_journey_checklist'`。
3. **状态映射**：`pending→pending`、`in_progress→in_progress`、`completed→completed`、`blocked→blocked`、`cancelled→cancelled`、`skipped→cancelled`（payload 记 `legacy_status`；按 `task_state_machine` 合法值逐项核对，不合法走 `cancelled`）。
4. **迁移 `v694__journey_task_checklist.py`**：`MIGRATION_NAME='v694__journey_task_checklist'`；`requires_tables() -> ['journeys','journey_tasks','tasks']`；`prerequisites() -> []`；`migrate(db_path, skip_backup=False)` 单事务、先查后插（幂等 `[SKIP]`）；`migrate_pg(data_source)` 经 `meta.migrations._pg_migration_shim.run_pg_migration_conn`；`verify(db_path)` 断言：① 每个 `journey_tasks` 行恰 1 条 `tasks`（or 行数一致）；② `origin_key` 唯一且含原 `journey_task_id`；③ `is_blocking` 在 `journey_tasks` 未变且 `inputs` 一致；④ 无孤儿 `inputs.journey_task_id`；`rollback(db_path)` = 删除 `origin_key LIKE 'journey_task:%'` 的 tasks（只删本迁移创建且 `origin_key` 匹配行），不删 `journey_tasks` 任何行。
5. **写路径切换**：`journey_service.create_journey` 插入 journey_task 后同步建 tasks 行（同事务）；`complete_task` 双写 `tasks.status`（或由 tasks 事件回写—评审）；`complete_journey` 仍只认 `journey_tasks.is_blocking` 为唯一 gate。
6. **读方**：统一待办列表读 `inputs.journey_task_id` 回链；不删 `journey_tasks`；`journey_task` 保留 1 个版本后评审是否退役。
7. **测试**：新增 `meta/tests/migrations/test_v694_journey_task_checklist.py`（正向+幂等重放+downgrade+verify 失败路径）；`metadata_gate --steps migration_policy,migration_lint` 通过。

#### 14.1.5 验收与回滚（D1）

- 命令：`python d:\filework\test.py --file meta/tests/service/journey/test_journey_service.py`；`python d:\filework\test.py --file meta/tests/service/terminate/test_terminate_offboarding.py`；`python d:\filework\test.py --file meta/tests/architecture/test_task_derivation_guard.py`；`python -m meta.tools.ptom_gate --strict`。
- 断言：`journey_tasks` 唯一写者仍为 `journey_service.py`；`mobility` 模板可生成清单；terminate 在未完成阻断项时被拒、完成/force 路径符合映射；无新增任务表/执行字段。
- 回滚：J1/J2/J3/J5 只改配置/文档/测试可单 commit revert；J4 可通过 `journey_blocking_gate=warn` 降级，不丢数据。

### 14.2 MM-06：渠道告警 24 个 `task_kind` 迁出告警模块（`channel_alert` 桶）

#### 14.2.1 现状证据（实测）

| 维度 | 事实 |
|---|---|
| 值清单（24） | 17 个 `channel_*`：`channel_off_shelf/channel_map_missing/channel_status_unmapped/channel_address_decrypt_failed/channel_order_exception/channel_stock_sync_failed/channel_waybill_failed/channel_ship_overdue/channel_collection_overdue/channel_false_shipment_risk/channel_invoice_upload/channel_privacy_number_expiry/channel_presale_due/channel_after_sale_deadline/channel_arbitration/channel_settlement_diff/channel_auth_expiry`；5 个渠道/门店异常：`atp_calibrate/offline_conflict/store_short_pick/promise_recalc/pickup_slot_release`；2 个全渠道售后：`after_sale_deadline/after_sale_arbitration` |
| 定义载体 | `task.yaml` `task_kind.enum_values`（L293-362 区段，labels/colors 齐全）；`generated_schema.sql` `tasks.task_kind CHECK`（53 值）；`ptom_governance.task_kind_policy.buckets.channel_alert`（24 值，`frozen_buckets` 含 `channel_alert`）；迁移谱系 v590（29 kinds + `B2C_PROFILE_META` L66-82）、v609（追加 after_sale 2 并重列 `ALL_TASK_KINDS`）、v614（`TASK_KINDS`）、v693（大写 5 值改名，24 值原样保留） |
| 写者（12 文件，实测） | `channel_inventory_sync_service.py`→`channel_off_shelf`/`channel_stock_sync_failed`；`channel_invoice_service.py`→`channel_invoice_upload`；`channel_settlement_service.py`→`channel_settlement_diff`；`channel_waybill_service.py`→`channel_waybill_failed`+`channel_order_exception`；`channel_order_change_service.py`→`channel_order_exception`；`channel_after_sale_bridge.py`→`channel_map_missing`+`channel_order_exception`；`channel_after_sale_sync.py`→`channel_map_missing/channel_order_exception/channel_status_unmapped/channel_arbitration/channel_after_sale_deadline`；`omni_order_flow_service.py`/`omni_order_change_service.py`→`channel_order_exception`；`omni_after_sale_service.py`→`channel_order_exception/after_sale_deadline/after_sale_arbitration`；`omni_order_rule_service.py`→`channel_order_exception`（默认 L747）；`omni_promise_service.py`→`store_short_pick/promise_recalc`；`retail_transaction_service.py`→`offline_conflict`；`omni_pickup_service.py`→`pickup_slot_release` |
| 预留无写者（8） | `atp_calibrate`、`channel_address_decrypt_failed`、`channel_ship_overdue`、`channel_collection_overdue`、`channel_false_shipment_risk`、`channel_privacy_number_expiry`、`channel_presale_due`、`channel_auth_expiry`（meta/services 无创建点，仅 schema/迁移/配置与 `omni_store_fulfillment_service.STORE_TASK_KINDS` L11-16、`omni_kpi_service.kind_list` L196 引用） |
| 读方 | `omni_read_model_service.py` L333-365（`type='exception' OR task_kind LIKE 'channel%'`，读 `inputs.biz_type/biz_id`）；`omni_kpi_service.py` L196/L269-276（kind_list / `offline_conflict`）；`omni_store_fulfillment_service.py` L11-16 `STORE_TASK_KINDS`；通用任务中心/任务 API；17 个测试文件 |
| 目标载体现状 | `spec-notification-task-alert.md` §5.1/§6.1 已决策「alert 不建独立运行时表 = `change_event` 加 `severity` + `acknowledged_by`；alert_rule = 配置」；但 `change_event.yaml`/`change_events`（`generated_schema.sql` L2076-2096）**当前无 `severity`/`acknowledged_by`/`acknowledged_at` 列**；消息中心已有 `notification_inbox` + `notification_task_bridge`（inbox→task 确定性 uuid5，任务唯一真源 `tasks`） |
| 读方陷阱 | `after_sale_*` 不带 `channel_` 前缀，`LIKE 'channel%'` 覆盖不到，现靠 `type='exception'` 兜住；迁移必须按 24 值精确清单，不能按前缀 |

#### 14.2.2 目标模型决策（评审二选一）

| 选项 | 结论 | 说明 |
|---|---|---|
| **A1（推荐）`change_events` 扩为业务告警事件账 + 通知中心 + 按需派生 tasks 投影** | 采纳 | 对齐 `spec-notification-task-alert.md` §6.1 与 `notification_task_bridge` 既有模式：① 事件账 `change_events`（`object_type='alert'`，`event_type=<alert_type>`）新增列 `severity`（`critical/major/minor/info`）、`acknowledged_by`、`acknowledged_at`、`dedupe_key`（原 `tasks.code`，租户内唯一）；② 24 值迁入配置 `meta/config/alert_types.yaml`（`alert_type → {label, color, severity, action_required, assignee_role, legacy_task_kind}`），不再占 `task_kind` 枚举；③ 需要人工动作的告警（原 `exception`/`process` 类）经通知桥派生 1 条 `tasks` 行，统一 `task_kind='alert_followup'`（新增 1 值替代 24 值），`tasks.id = uuid5(固定命名空间, 'alert:' + dedupe_key)`、`code`/幂等键与存量保持一致；④ 存量 `tasks` 行保留 1 个版本作为只读投影（`inputs.alert_event_id` 回指）。 |
| A2（备选）新建独立 `alert_events` 表/BO | 仅评审认为 `change_events`（对象变更通知语义）不适合承载告警时启用 | 需新 schema/DDL/API/权限/索引 + 迁移；与既有设计文档 §6.1「不建独立表」相悖，成本更高。 |

**告警类型与旧 task_kind 映射（`alert_types.yaml` 骨架，评审确认 severity/角色）**

| alert_type（=旧 task_kind） | severity 建议 | action_required | 备注 |
|---|---|---|---|
| `channel_order_exception`/`channel_waybill_failed`/`channel_stock_sync_failed`/`channel_invoice_upload`/`channel_settlement_diff`/`channel_map_missing`/`channel_status_unmapped`/`channel_arbitration`/`after_sale_arbitration` | major | true | 原 `exception` 类，需人工处理 |
| `channel_off_shelf`/`channel_after_sale_deadline`/`after_sale_deadline`/`store_short_pick`/`offline_conflict`/`atp_calibrate` | minor~major | true（按门店/渠道域） | 门店工作台待办（`STORE_TASK_KINDS` 读方） |
| `pickup_slot_release`/`promise_recalc`/`channel_presale_due`/`channel_privacy_number_expiry`/`channel_auth_expiry`/`channel_ship_overdue`/`channel_collection_overdue`/`channel_false_shipment_risk`/`channel_address_decrypt_failed` | info~major | 视规则；无写者 8 值中 6 个可标 false | 预留值对照评审定 |

> 注：上表 severity/action_required 为建议初值，评审按现有任务 `inputs` 与前端展示确认后固化到 `alert_types.yaml`。

#### 14.2.3 实施批次（S1–S5，每批独立 commit）

| 批次 | 内容 | 改动点 | 验收 |
|---|---|---|---|
| S1 告警事件模型（DDL：v694 加列，不删值） | ① `change_event.yaml` 增 `severity/acknowledged_by/acknowledged_at/dedupe_key` 字段 + `generated_schema.sql` 重放；② `v694__change_event_alert_fields.py`（`ALTER TABLE ADD COLUMN` ×3 + `dedupe_key` + 租户唯一索引；`migrate_pg`；幂等；`verify` 列/索引存在）；③ `meta/config/alert_types.yaml`（24 值）；④ `AlertEventService.report(alert_type, biz_type, biz_id, dedupe_key, severity, payload, action_required)`：写 `change_events(object_type='alert')`，按 `dedupe_key` 幂等 upsert/聚合；`action_required=True` 时经 `notification_task_bridge` 派生 tasks（`task_kind='alert_followup'`） | `change_event.yaml`、`generated_schema.sql`、`meta/migrations/v694__change_event_alert_fields.py`、`meta/config/alert_types.yaml`、新 `meta/services/alert_event_service.py`、`task.yaml`（+`alert_followup` 枚举/profile/桶） | `ptom_gate --strict`；`metadata_gate --steps migration_policy,migration_lint`；`test_alert_event_service.py` 新用例；`sync_schema --check`、`schema_lint` |
| S2 存量迁移（评审通过后才执行） | `v694/v695__channel_alert_task_migration.py`（编号按 S1 占位顺延）：① 备份 + sha256；② 校验 24 值 tasks 计数与 `code` 非空；③ 逐行写入 `change_events`（`object_type='alert'`、`event_type=task_kind`、`payload={legacy_code, legacy_task_kind, biz_type, biz_id, inputs, status_legacy, source:'v69x'}`、`dedupe_key=code`）；④ `tasks.inputs` 增 `alert_event_id`（不覆盖已有键，原地合并）；⑤ `task_kind_profiles` 24 行置 `is_enabled=0`（先停用不删） | 迁移文件 + 迁移测试 `test_v69x_channel_alert_task_migration.py` | 迁移测试：正向/幂等重放/`verify`/rollback |
| S3 写者切换（12 文件 → `AlertEventService`） | 上述 12 个写点改为 `AlertEventService.report(alert_type=原 task_kind, dedupe_key=原 code, ...)`；行为保持：`action_required=true` 时派生 tasks（`alert_followup`）并回填 `inputs.alert_event_id`；无需任务的动作仅进事件账+通知/收件箱；同 `ds` 事务内完成；outbox/通知仍走 `change_notification_service` | 12 个服务文件 | 17 个相关测试文件全绿（见 14.2.5） |
| S4 读方改造 | ① `omni_read_model_service` 改读 `change_events(object_type='alert')` + 回退兼容 `tasks.inputs.alert_event_id`；② `omni_kpi_service` 指标按 `event_type`（保留 `offline_conflict` 口径映射）；③ `omni_store_fulfillment_service.STORE_TASK_KINDS` 移除 6 个 channel/atp 值（按告警投影读）；④ 前端如硬编码旧枚举标签，改读 `alert_types.yaml` 生成物（待核对 `src/`） | 读方服务 + 前端（如有） | 读模型/视图/KPI/门店工作台测试通过 |
| S5 枚举/桶收口（v695，评审后） | ① `task.yaml` 删 24 值（保留 `alert_followup` 后 task_kind 净变化 −23）；`generated_schema.sql` CHECK 重建；② `ptom_governance.task_kind_policy`：`channel_alert` 清空/移除、`frozen_buckets` 调整（PTOM-11 规则同步修订，避免「buckets 必须覆盖 schema 枚举」冲突）；③ `task_kind_profiles` 24 行在下个版本删除（单独 migration 或合入）；④ 新增门禁：扫描 `meta/services/**/*.py` 禁止再以 24 值写 `tasks.task_kind`（照 OC-08 写法） | `task.yaml`、`generated_schema.sql`、`ptom_governance.yaml`、`ptom_gate.py`、`meta/migrations/v695__task_kind_channel_alert_retire.py` | `ptom_gate --strict`；`metadata_gate`；迁移测试 |

**迁移 `v69x__channel_alert_task_migration.py` 设计要点**

- 契约：`MIGRATION_NAME`、`requires_tables() -> ['tasks','change_events','task_kind_profiles','enum_values']`、`prerequisites() -> []`、`migrate(db_path, skip_backup=False)`、`migrate_pg(data_source)`、`verify(db_path)`、`rollback(db_path)`（别名 `downgrade`）；`migrate_pg` 走 `meta.migrations._pg_migration_shim.run_pg_migration_conn`。
- 幂等：SQLite 用 `BEGIN IMMEDIATE`；`change_events` 以 `(tenant_id, dedupe_key)` 判重后插入；`tasks.inputs` 用 JSON merge（已有 `alert_event_id` 则 `[SKIP]`）；重复执行应 0 行变化。
- `verify`：① `tasks` 中 24 值行数 = `change_events(object_type='alert', payload.source='v69x')` 去重 `dedupe_key` 行数（按 code 一对一）；② `tasks.inputs` 含 `alert_event_id` 且指向存在行；③ `task_kind_profiles` 24 行 `is_enabled=0`；④ 其它 29 种 task_kind 行数不变；⑤ S5 后额外断言 `tasks.task_kind` 不含 24 值、DDL CHECK 不含 24 值。
- `rollback`：删除本次 `source='v69x'` 告警事件、恢复 24 行 profile `is_enabled=1`、删除 `tasks.inputs` 中 `alert_event_id` 键（保留原键）；`tasks` 原行未删故完整回滚；S5 回滚重建 CHECK/枚举/profile。
- 禁止：不改历史迁移（v590/v609/v614/v693 文本）；不改 tasks.status/title/created_at；不删存量 tasks 行（只读投影保留 1 个版本，下版本评审是否物理清理）。

#### 14.2.4 读方/写者核对清单（切换前必须逐项打勾）

- [ ] 全仓 grep 24 个字面量，确认写点/读点/测试点无遗漏（当前写点 12 文件、读点 3 服务、测试 17 文件）。
- [ ] `omni_read_model_service` 的 `LIKE 'channel%'` 改为精确 `event_type IN (...)` 或 `object_type='alert'`，并覆盖 `after_sale_*`、`atp_calibrate`、`store_short_pick` 等 5 非 `channel_` 值。
- [ ] `omni_kpi_service` 指标口径与 `offline_conflict` 计数映射到新 `event_type`。
- [ ] `omni_store_fulfillment_service.STORE_TASK_KINDS` 与门店工作台待办来源切换。
- [ ] 8 个预留无写者值：S1 直接入 `alert_types.yaml`（可标 `action_required=false`），S5 从 task_kind 枚举删除；无数据风险。
- [ ] `after_sale_*` 2 值（`omni_after_sale_service` 写）与 `channel_after_sale_deadline/channel_arbitration`（`channel_after_sale_sync` 写）按 24 值清单一起迁，不留 `channel_alert` 桶残余。

#### 14.2.5 验收命令与回滚

- 迁移测试：`python d:\filework\test.py --file meta/tests/migrations/test_v69x_channel_alert_task_migration.py`（正向/幂等/verify/rollback）。
- 服务回归（代表集，切换后全跑）：`meta/tests/ecommerce/test_channel_inventory_sync.py`、`test_channel_waybill_service.py`、`test_channel_order_change_service.py`、`test_ecommerce_settlement_service.py`、`test_channel_rule_service.py`；`meta/tests/omni/test_omni_promise_service.py`、`test_omni_after_sale_service.py`、`test_omni_after_sale_p0.py`、`test_omni_order_flow_service.py`、`test_omni_pickup_service.py`、`test_omni_read_model_service.py`、`test_omni_read_model_views.py`、`test_omni_task_kind_extension.py`、`test_omni_rule_engine.py`、`test_omni_ssot_guard.py`、`test_omni_e2e_regression.py`；`meta/tests/service/retail/test_retail_offline_transaction.py`。
- 门禁：`python -m meta.tools.ptom_gate --strict`；`python -m meta.tools.metadata_gate --steps migration_policy,migration_lint`；`python -m meta.tools.schema_lint`；`python -m meta.tools.sync_schema --check --against snapshot --tracked-only`。
- 回滚：每批独立 commit；S2/S5 rollback 见上；S3 可先以配置开关 `alert_events_new_write: off` 回退旧直写路径（双轨期保留旧写者 1 个版本）。

#### 14.2.6 未决问题（评审输入）

1. 告警事件账载体：A1 扩展 `change_events`（推荐） vs A2 新表 `alert_events`。
2. 统一待办 `task_kind` 命名：`alert_followup`（推荐） vs 其他；是否需要 `alert_task` 中英标签与颜色。
3. 迁出范围：24 值一次迁（推荐，含 2 个 `after_sale_*` 与 8 个预留无写者值） vs 先 17+5 两批。
4. severity / action_required / assignee_role 的逐值映射与通知订阅规则归属（`alert_types.yaml` vs notification rules）。
5. PTOM-11 `frozen_buckets/channel_alert` 解除冻结与 `alert_types.yaml` 新清单校验规则（需同步改 `ptom_gate._check_ptom11` 映射）。
6. 存量 `tasks` 只读投影保留期限（1 个版本后是否物理清理、是否保留审计快照）。

### 14.3 单一事实 + 元数据模型驱动复审修订（2026-12-25；冲突处以本节为准）

**复审基线**：`meta/schemas/*.yaml` 是对象/字段/取值/状态声明真源；`enum_types/enum_values`、`task_kind_profiles` 等经迁移播种的元数据表是运行期配置真源；`schema_lint.build_enum_truth`、`sync_schema`、`declaration_gate`、`state_field_matrix`/`state_codes`、`ptom_gate` 为门禁/生成链。**同一事实只允许一处声明，其余读取/派生/生成获得**；禁止用 `meta/config/*.yaml` 或 Python 常量再抄一份受管元数据。

#### 14.3.1 复审结论矩阵（R1–R12）

| # | 原方案（§14.1/14.2） | 复审问题（SSOT / 元数据驱动） | 修订（以此为准） |
|---|---|---|---|
| R1 | 渠道：新增 `meta/config/alert_types.yaml` 手写 24 行（label/color/severity/action_required/assignee_role/legacy_task_kind） | 与 `task.yaml` `task_kind.enum_values`（24 值 label/color）、`task_kind_profiles`（label/category/result_profile/is_enabled）重复声明同一事实；YAML 无租户/启停/审计，运行时三源必然漂移；`legacy_task_kind` 恒等映射属冗余列 | **撤销 YAML 方案**。告警类型 = 元数据对象：`alert_type` 枚举码**沿用原 task_kind 24 值（1:1 恒等，不设映射列）**，枚举真值声明在新 schema `meta/schemas/alert_event.yaml` 的 `alert_type` 字段 `enum_values`（label/color 从旧枚举迁移复制，旧值同步删除）；行为属性落配置元数据对象 `alert_type_profiles`（与 `task_kind_profiles` 同构，见 14.3.2）；运行时只读配置表（`is_enabled` 校验），不读 YAML/Python 常量；新增门禁：`alert_type_profiles.alert_type` ↔ `alert_type` 枚举 **1:1 全覆盖**（无孤儿/缺失） |
| R2 | 渠道：告警事件落 `change_events`，给该表加 `severity/acknowledged_by/acknowledged_at/dedupe_key` 列 | ① `change_events.status` 是投递状态（`pending/processing/delivered/failed`）且带 `retry_count/retention_until/channels/archive`，本质是 **outbox 投递账**；② 业务字段塞 `payload` = 无 schema 的字段堆砌，无状态机/无权限/无门禁校验；③ `spec-notification-task-alert.md` §6.1「alert=change_event+severity+ack」写于 `change_events` 演进为投递 outbox 之前，与现状冲突 | **不改 `change_events` 表结构、不在其上承载告警业务状态**（它只做通知投递账）。新增一等元数据对象 `alert_event`（表 `alert_events`，schema YAML 声明字段/`states`/`transitions`/索引/审计/租户），作为告警唯一事实与处理状态真源（字段见 14.3.2）；告警创建后发既有通知管道（写 `change_events` 仅投递，不改其语义） |
| R3 | 渠道：统一 `task_kind='alert_followup'` 派生任务（`uuid5('alert:'+dedupe_key)`），旧 tasks 保留只读投影 | ① 现网渠道写者约定 `tasks.id = tasks.code = 业务幂等键`（如 `channel_inventory_sync_service._task`：`'id': code, 'code': code`），`origin_key` 才是 schema 声明的幂等键（`task.yaml` L426-432）；改为 uuid5 直接违背「ID/幂等键不变」；② 新告警再写 tasks → `alert_event` 与 `tasks` 两套状态机/双写一致性；③ 未定「处理状态谁是唯一真源」 | **不新增 `alert_followup` task_kind，不为新告警派生 tasks**。`alert_event.status`（状态机）是告警处理的**唯一状态真源**；工作台/读方统一读 `alert_event`（或只读视图）。存量 24 类 `tasks` 仅作**只读投影保留 1 个版本**：迁移以 `tasks.id`（= `code` = 幂等键）原样回链 `alert_event.alert_key`，**不改存量 tasks 的 id/code/status**；旧 `task_kind_profiles` 24 行先 `is_enabled=0`，下个版本删除 |
| R4 | 渠道与 §14.1：迁移编号冲突（`v694` 同时用于 change_event 加列与 D2 journey；`v695` 同时用于 S5 与 journey） | 迁移序号/契约无单一分配表 | 统一分配（唯一）：`v694` = MM-05 D2 journey checklist（**仅评审选 D2 时启用**）；`v695` = MM-06 S1 `alert_event` + `alert_type_profiles` 建表/种子；`v696` = MM-06 S2 存量迁移 + 旧投影标记；`v697` = MM-06 S5 枚举/桶收口；每个迁移必须具备 `MIGRATION_NAME/requires_tables/prerequisites/migrate/migrate_pg/verify/rollback` |
| R5 | 渠道：`task_kind_policy.buckets.channel_alert` 清空/移除 | 桶清单与枚举清单双向覆盖靠 gate 比对；引入 `alert_type` 后需声明其枚举真值来源，否则出现第四份手写列表 | PTOM-11 修订：`task.yaml` 删除 24 值、`task_kind_policy.frozen_buckets/buckets` 移除 `channel_alert`（禁止留空壳/白名单回填）；`alert_type` 枚举真值纳入 `schema_lint.build_enum_truth` 校验链（枚举值 ↔ `alert_type_profiles` 1:1 ↔ 迁移种子一致）；不再手写 `alert_types.yaml` |
| R6 | 渠道：读方 `omni_read_model_service`/`omni_kpi_service`/`omni_store_fulfillment_service`/前端各自改 | 读方各自拼装/`task_kind LIKE 'channel%'` 前缀假设 → 口径二源、漏 `after_sale_*` 等非 `channel_` 值 | 读方统一经唯一查询入口 `AlertEventReadModel`（按 `alert_type/severity/status/biz_type/biz_id` 维度，`alert_types` 标签/颜色由元数据值帮助驱动，不硬编码）；KPI 按 `alert_type_profiles` 的 `severity`/分类派生；禁新增 `task_kind LIKE 'channel%'` 类前缀查询（门禁） |
| R7 | journey：新增 `meta/config/journey_templates.yaml` 承载模板（J3） | 模板是业务配置（租户可调/启停/审计），YAML 无租户/版本/审计；`JOURNEY_TEMPLATES` Python 常量与 `JOURNEY_TYPES`、`journey.yaml` 枚举多处重复；`journey_task.task_code` **无受控枚举真源**（仅 description 提标准码）；`mobility` 缺模板正是无覆盖门禁的后果 | **撤销 YAML 方案**。① `journey_template_item` 配置元数据对象（configuration，字段：`journey_type`、`task_code`、`assignee_role`、`due_days`、`is_blocking`、`sort_order`、`is_enabled`、`tenant_id`、`created_at`；唯一键 `(tenant_id, journey_type, task_code)`；`task_name` 默认取 `task_code` 码表 label，不重复存）；② `journey_task.task_code` 建受控枚举（`journey_task.yaml` inline `enum_values` 9 值，或 `enum_type_id: journey_task_code` 单一真源）；③ `journey_type` 唯一真源 = `journey.yaml` 枚举，**删除 Python `JOURNEY_TYPES` 常量**（改读元数据）；④ 新门禁（配置↔枚举覆盖，与 R1 同型）：`journey_type` 枚举值必须被模板集合覆盖或显式声明空模板；模板 `task_code` ⊆ `journey_task_code` 枚举 |
| R8 | journey：`journey_service` 手写状态判断与直接 `UPDATE status`（无 `transitions` 声明） | `journey.yaml`/`journey_task.yaml` 只有 `states:` 目录、**无 `transitions:`**；而 `state_machine_loader` 唯一真源是顶层 `transitions`（legacy `rules[state_transition]` 兜底）；手写 if + UPDATE 使状态机不可见、无法被 `declaration_gate`/`state_field_matrix` 约束 | 为 `journey`/`journey_task` 补 `transitions:`（沿用 `task.yaml` 既有格式/键，不新增 schema 键）：journey（`submit/put_on_hold/resume/complete/force_complete/cancel`）；journey_task（`start/complete/skip/block/unblock/cancel`）；`journey_service` 改为经 `transition_engine.build_state_graph`/`state_machine_loader.get_state_machine` 校验后写 status；重放 `state_codes`/`state_field_matrix` 生成物；`test_status_write_boundary.py` 的 `journey_service.py: 2` 目标降到 0（白名单只减不增） |
| R9 | journey：J4 流程→旅程状态同步写在 lifecycle service 的 if-else | `process_instance` 状态与 `journey` 状态两套真源，映射规则未声明化，散落各调用点 | 保留 `process_instance.status` 为流程唯一真源、`journey.status` 为旅程域状态；14.1.3 J4 映射表落为**声明式映射配置**（由流程事件监听器按映射调用 `journey_service` 状态机动作），lifecycle service 不硬编码映射；`force` 越权需权限+审计事件 |
| R10 | journey D2：`tasks.id = uuid5(NS,'journey_task:%s')` + `origin_key='journey_task:<id>:<code>'`，`code` 未定义 | `origin_key` 语义是「来源单据+行+事件」唯一键；`tasks.code` 有 `^T-[0-9]+$` 人读编号规则（§7.3），不能混用业务幂等键；`tasks.id` 现网非告警惯例为 uuid4 | D2 映射修订：`tasks.id = uuid5(NS, 'journey_task:%d' % id)`；`origin_key = 'journey_task:%d' % id`（唯一，一行一 task）；`code` 按 schema 规则生成 `T-` 前缀人读编号（不填业务编码）；`title=task_name`、`due_at=due_date`、`task_kind='hr_journey_checklist'`（新增 1 值需同步 enum/profile/桶）、`inputs={journey_task_id, journey_id, task_code, assignee_role, is_blocking, legacy_status}` |
| R11 | 共同：迁移期回指键写入 `tasks.inputs`/`payload` 并作为查询键 | `inputs`/`payload` 是无 schema 扩展篮，长期当外键/查询键等于 JSON 当关系库；数据关系不可被元数据/外键/索引约束 | 回指键只作 **1 个版本的兼容投影**（`tasks.inputs.alert_event_id` / `alert_event.legacy_task_id`），正式关系由元数据声明的关联字段承载（`alert_event.alert_key` ↔ `tasks.id` 恒等回链；D2 用 `tasks.origin_key` 反查）；新增读写测试断言不新增 `inputs` 未声明查询维度；下个版本清理临时键 |
| R12 | 共同：验收只列测试与 ptom_gate | 缺元数据生成物/声明门禁验证，配置↔枚举漂移无兜底 | 验收统一追加：`schema_lint`、`sync_schema --check --against snapshot --tracked-only`、`declaration_gate`、`state_field_matrix`、`state_codes`、`ptom_gate --strict`、`metadata_gate --steps migration_policy,migration_lint`，以及新增的门禁单测（配置↔枚举 1:1、模板覆盖、跳过前缀查询扫描） |

#### 14.3.2 修订后的告警对象模型（渠道，路线 X 推荐；撤销 §14.2.2 的 change_events 加列与 14.2.3 S1 加列 DDL）

**路线 X（推荐）**：新增两个元数据对象；**路线 Y（备选，零新表）**：仅当评审拒绝新对象时启用——沿用 `change_events`（不改表，payload 规范字段）+ `meta/config/alert_types.yaml`（配一致性门禁 + 消费注册），承认 payload 非结构化、无状态机的代价。以下字段/状态表适用于路线 X：

| 对象 | 字段（要点） | 状态机 / 索引 / 约束 |
|---|---|---|
| `alert_event`（表 `alert_events`，archetype 建议 `event_ledger` 或业务事件账；schema `meta/schemas/alert_event.yaml`） | `id`(auto_int PK)、`alert_key`(VARCHAR 200 NOT NULL，租户内唯一；= 旧 `tasks.id`/`code` 幂等键)、`alert_type`(受控枚举 24 值，沿用旧 task_kind 码)、`severity`(`critical/major/minor/info`)、`status`、`biz_type`(VARCHAR 60)、`biz_id`(VARCHAR 64)、`source`(VARCHAR 40)、`title`(VARCHAR 200)、`summary`(TEXT)、`payload`(TEXT JSON 上下文快照：旧 inputs/biz 维度，只读快照不作为查询维度)、`occurrences`(INTEGER default 1)、`first_seen_at`/`last_seen_at`、`acknowledged_by`/`acknowledged_at`、`resolved_by`/`resolved_at`、`legacy_task_id`(VARCHAR 200 可空，迁移回链)、`created_by`/`created_at`/`updated_by`/`updated_at`、`tenant_id` | `states`：`open`(initial) → `acknowledged` → `resolved`；`open/acknowledged` → `ignored`（终态）；`open/acknowledged` → `expired`（终态，超时回收）；`resolved` → `open`（重开，见 `transitions:` 声明）；唯一索引 `(tenant_id, alert_key)`；普通索引 `(tenant_id, alert_type, status)`、`(tenant_id, biz_type, biz_id)`、`(tenant_id, severity, status)`；`created_at`/`updated_at` |
| `alert_type_profile`（表 `alert_type_profiles`，configuration 对象；schema `meta/schemas/alert_type_profile.yaml`） | `id`(auto_int)、`alert_type`(唯一，`value_help.enum_type_id: alert_type`，strict)、`severity`(枚举，默认值)、`action_required`(boolean)、`assignee_role`(VARCHAR 40)、`task_priority`(P0–P3，若业务保留外部订阅用)、`is_enabled`(boolean default true)、`created_at`、`tenant_id`；**不设 `legacy_task_kind`**（码恒等） | 唯一索引 `(tenant_id, alert_type)`；种子由 `v695` 从旧 `task.yaml` 24 值 + `task_kind_profiles`（label/category/result_profile/is_enabled）复制，severity/action_required 取 §14.2.2 建议初值经评审固化；`is_enabled=0` 表示停止接收该告警 |

**单一真源/调用链（路线 X）**

```
业务服务（原 12 写者） → AlertEventService.report(alert_type, alert_key, biz_type, biz_id, payload, severity?)
    ├─ 读 alert_type_profiles（is_enabled/severity/action_required/assignee_role）← 唯一配置真源
    ├─ upsert alert_events by (tenant_id, alert_key)：存在→occurrences+1、last_seen_at、按规则重开；新建→status=open
    ├─ 发通知/事件：写 change_events（仅投递账）+ notification 规则/收件箱（沿用消息中心；action_required 只影响通知策略，不派生 tasks）
    └─ 状态流转：AlertEventService.transition(id, action, actor) → 读 alert_event.yaml transitions 校验 → 更新 status/ack/resolved 字段（唯一状态真源）
读方：AlertEventReadModel（列表/详情/KPI/门店工作台）→ 读 alert_events + alert_type_profiles；旧 tasks 告警行经只读视图兼容 1 个版本
```

**迁移编号与批次修订（取代 §14.2.3 的 S1–S5 编号/加列内容）**

| 批次/编号 | 内容 | 验收 |
|---|---|---|
| S1 / `v695__alert_event_objects.py` | 建表 `alert_events` + `alert_type_profiles`（DDL 与 schema 生成一致）、索引、种子（24 alert_type profile）；`alert_event.yaml`/`alert_type_profile.yaml` 新 schema 对象并登记 PTOM/BO 能力/租户表清单等生成物；`AlertEventService` + `AlertEventReadModel` | `schema_lint`、`sync_schema --check`、`declaration_gate`、`state_field_matrix`、`state_codes`、`ptom_gate --strict`、`metadata_gate --steps migration_policy,migration_lint`、迁移/S1 测试 |
| S2 / `v696__channel_alert_event_backfill.py` | 存量 24 类 `tasks` → `alert_events` 回填（`alert_key=tasks.id`、`alert_type=old task_kind`、`legacy_task_id=tasks.id`、`payload` 保留旧 `inputs`/status 快照、`first_seen_at=created_at`）；`task_kind_profiles` 24 行 `is_enabled=0`；**不改存量 tasks 行**；`verify` 计数一对一/幂等键唯一/无孤儿；`rollback` 仅删 `source='v696'` 回填行并恢复 profile 启用 | 迁移测试（正向/幂等/verify/rollback）+ 只读投影兼容测试 |
| S3 写者切换 | 12 个写者（清单见 §14.2.1）改 `AlertEventService.report(alert_type=原 task_kind, alert_key=原 code, ...)`；同 `ds` 事务；不再写 `tasks`；`change_events` 仍由通知管道投递 | §14.2.5 服务回归集全绿 |
| S4 读方切换 | `omni_read_model_service`/`omni_kpi_service`/`omni_store_fulfillment_service`/前端（如有）改读 `AlertEventReadModel`；旧 tasks 只读投影兼容 1 版本；移除 `LIKE 'channel%'` 与硬编码标签/颜色 | 读模型/KPI/工作台测试；禁前缀查询门禁单测 |
| S5 / `v697__task_kind_channel_alert_retire.py` | `task.yaml` 删 24 值 + `generated_schema.sql` CHECK 重建（53→29 值）；`ptom_governance` 移出 `channel_alert` 桶；删除 `task_kind_profiles` 24 行；PTOM-11 纳入 `alert_type` 枚举真值校验；禁写门禁（24 值不得再入 `tasks.task_kind`） | `ptom_gate --strict`、迁移测试、枚举真值测试 |

> 注：§14.2.2 的 24 值 severity/action_required 建议表保留为 `alert_type_profiles` 种子初值输入（评审固化）；§14.2.3 的 S1「change_events 加列」与 S2「tasks.inputs.alert_event_id 回指」按 R2/R3/R11 撤销（改由 `alert_event.legacy_task_id` 单向回链）。

#### 14.3.3 修订后的旅程对象模型（MM-05，以 R7–R10 为准）

| 真源 | 声明位置 | 派生/消费 |
|---|---|---|
| 旅程/清单状态机（含合法转换动作） | `journey.yaml` `states:`+新增 `transitions:`；`journey_task.yaml` `states:`+新增 `transitions:`（task.yaml 既有键） | `state_machine_loader`/`transition_engine` 校验；`state_codes`/`state_field_matrix` 生成物；`journey_service` 写 status 前校验（不手写 if） |
| `journey_type` 枚举（4 值含 mobility） | `journey.yaml` 字段 `journey_type.enum_values`（唯一） | 删除 Python `JOURNEY_TYPES`；模板覆盖校验读该枚举；`journey_template_item.journey_type` 用 enum 值帮助 |
| `journey_task.task_code` 码表（9 值） | `journey_task.yaml` `task_code` inline `enum_values` 或 `enum_type_id: journey_task_code`（唯一） | 模板项只存 `task_code`（label 取码表）；`create_journey` 校验；模板覆盖门禁 |
| 旅程模板项（journey_type × task_code × assignee_role × due_days × is_blocking） | 配置元数据对象 `journey_template_item`（schema `meta/schemas/journey_template_item.yaml`，configuration + tenant sharing；唯一 `(tenant_id, journey_type, task_code)`） | `create_journey` 读配置生成清单（同 `task_kind_profile` 读取模式）；`is_blocking` 仍为离场阻断唯一字段；`mobility` 模板补齐或显式空 ⊂ 门禁覆盖 |
| 流程实例状态 | `process_instance.status`（既有状态机，唯一） | 流程事件监听器按声明映射（§14.1.3 J4 表）调用 journey 状态机动作；lifecycle service 不手写映射 |

**J 批次修订（叠在 §14.1.3 上）**

- J0（新增，前置）：补 `journey.yaml`/`journey_task.yaml` `transitions:` → 改 `journey_service` 走统一状态机 → 重放 `state_codes`/`state_field_matrix` → `test_status_write_boundary.py` journey 直写计数降 0（零 DDL、不新增 schema 键）。
- J1：保留（文档/语义收口 + `blocking_flag` 基线清空）。
- J2：保留 + 新增「`journey_tasks` 仅 `journey_service.py` 可写、禁扩执行内核字段」。
- J3：按 R7 改为「`journey_template_item` 配置对象 + `task_code` 枚举真源 + 删 `JOURNEY_TEMPLATES`/`JOURNEY_TYPES` 常量 + 覆盖门禁」（取代 YAML 方案）。
- J4：按 R9 改为「流程事件监听器 + 声明映射」接入状态机，含 `journey_blocking_gate=warn|enforce` 开关与审计。
- J5：D1 终态（`process_checklist` 原型归类）/D2 探针（`v694` 迁移按 R10 修订）二选一；D2 迁移与 MM-06 `v695`–`v697` 编号不冲突。

#### 14.3.4 新增门禁与验收（R12）

| 门禁/测试 | 校验内容 |
|---|---|
| `test_alert_metadata_guard.py`（新） | `alert_type` 枚举 ↔ `alert_type_profiles` 1:1 全覆盖；`is_enabled` 默认值；无孤儿 profile；`alert_events.alert_key` 租户唯一索引存在 |
| `test_journey_metadata_guard.py`（新） | `journey_type` 枚举 ⊆ 模板覆盖集合（允许显式空）；模板 `task_code` ⊆ `journey_task_code` 枚举；`journey_service` 不再直接 `UPDATE ... SET status`（走状态机） |
| 查询扫描门禁（并入既有 architecture 守卫） | 禁止 `task_kind LIKE 'channel%'` 前缀查询；禁止 24 值再写 `tasks.task_kind` |
| 生成物链 | `sync_schema --generate`（`generated_schema.sql` / `_pg.sql`）、`state_codes`、`state_field_matrix`、`declaration_gate`、`rule_catalog`、`rule_execution_matrix`、`bo_capability_matrix`、`gen_specs_index.py` 全部重放一致 |
| 迁移契约 | `metadata_gate --steps migration_policy,migration_lint`：`v694`–`v697` 契约齐全、无 `sqlite_master` 字面量、`migrate_pg` 走 pg shim、单事务、幂等重放 no-op、`verify`/`rollback` 测试覆盖 |

#### 14.3.5 待评审决策（更新 §14.1.2 / §14.2.6）

1. 渠道载体：**路线 X（推荐，新增 `alert_event` + `alert_type_profiles` 两元数据对象，change_events 不改）** vs 路线 Y（零新表，`change_events` payload + `alert_types.yaml` + 一致性门禁）。
2. 渠道旧数据：存量 24 类 tasks 只读投影保留 1 个版本后是否物理清理（倾向保留审计快照，不物理删）。
3. journey：D1（推荐，流程清单子表 + `process_checklist` 归类）vs D2（并入 tasks，按 R10 映射 + `v694`）。
4. 新增配置对象命名/归属：`alert_type_profile` / `journey_template_item` 的 `master_data_profile.domain`、菜单/权限是否开放（configuration 对象是否 `skip_auto_menu` 由评审定）。
5. `journey_blocking_gate` 默认值（`warn` 灰度 → `enforce`）与 `force` 权限授予对象。

> **决策定稿（2026-12-25）**：采纳 §14.3 建议——渠道走**路线 X**（新增 `alert_event` + `alert_type_profile` 两元数据对象，`change_events` 不改、不派生新 tasks）；journey 走 **D1**（保留流程清单子表 + `process_checklist` 归类，否决 D2，原 `v694` D2 取消）；实现细节见 **§15**。§15 同时收紧迁移编号为 `v694`/`v695`/`v696`（取代 §14.3 R4 的 `v695`–`v697`）。

---

## 15. M3-R 采纳版实现细则（路线 X + D1；2026-12-25）

> 本节的字段/状态机/迁移/门禁/验收为**实现契约**；与 §14.1/§14.2/§14.3 冲突处以本节为准。
> **2026-12-25 头部产品对标复审**：§16 对告警生命周期（`event_action`/重开/并发 upsert）、枚举单一真值、`rules` 守卫、权限/审计、读模型字段白名单与门禁作了增补；与本节冲突处以 §16 为准。事实基线不变：`meta/schemas/*.yaml` 声明真源、迁移播种元数据表为运行期配置真源、`sync_schema`/`schema_lint`/`declaration_gate`/`state_field_matrix`/`state_codes`/`ptom_gate` 为门禁链；每批独立 commit 可 revert；迁移不碰历史文件；测试入口 `python d:\filework\test.py --file ...`（禁 pytest）。

### 15.1 范围与决策定稿

| 项 | 定稿 | 非目标 |
|---|---|---|
| 渠道告警 | 新增 `alert_event`（告警唯一真源/状态机）+ `alert_type_profile`（配置元数据）两对象；24 个 `alert_type` 码沿用旧 `task_kind`（恒等）；存量 24 类 `tasks` 只读投影 1 版本；`change_events` 表结构不动、只做通知投递 | 不修改 `change_events` 列/状态语义；不为新告警派生 `tasks`；不新增 `alert_types.yaml` 第二真源；不新增 `alert_followup` task_kind |
| 入离职清单 | D1：`journey_tasks` 保留为流程清单子表；归 `process_checklist` 原型并移出 `legacy_aux_tasks`；补 `journey`/`journey_task` `transitions:`；建 `journey_template_item` 配置对象 + `journey_task.task_code` 枚举真源；删 Python `JOURNEY_TEMPLATES`/`JOURNEY_TYPES` 常量 | 不并入 `tasks`（D2 否决）；不新建 `journey_templates.yaml`；不删/不改 `journey_tasks` 存量行 |
| 迁移编号 | `v694`=`alert_event`+`alert_type_profile` 建表/种子；`v695`=`journey_template_item` 建表/种子 + 存量渠道告警回填；`v696`=`task_kind` 24 值枚举/桶收口；MM-05 D1 本身零 DDL（仅模板表种子走 v695） | 旧 `v694` D2 journey 迁移取消 |

### 15.2 元数据对象契约（3 个新 schema YAML）

#### 15.2.1 `meta/schemas/alert_event.yaml`（表 `alert_events`，告警事件唯一真源）

| 字段 | 类型/规则 | 说明 |
|---|---|---|
| `id` | integer PK auto | 技术主键 |
| `alert_key` | string(200) NOT NULL | 幂等键；= 旧 `tasks.id`（= `tasks.code` 业务键）；租户内唯一 |
| `alert_type` | string(60) NOT NULL，inline `enum_values` 24 值（码 = 旧 `task_kind` 24 值，label/color 迁自 `task.yaml`；`value_help.enum_type_id: alert_type`） | 告警类型 |
| `severity` | string(16) NOT NULL default `minor`，enum `critical/major/minor/info`（`enum_type_id: alert_severity`） | 严重级（默认值可由 profile 注入，落库快照） |
| `status` | string(16) NOT NULL default `open`，enum `open/acknowledged/resolved/ignored/expired`（`enum_type_id: alert_status`） | 处理状态（状态机唯一状态列） |
| `biz_type` | string(60) | 业务对象类型（如 `channel_order`/`after_sale_case`/`pickup_order`） |
| `biz_id` | string(64) | 业务对象 id（字符串化，兼容 int/uuid） |
| `source` | string(40) NOT NULL default `service` | 来源（原写者短域名，如 `channel_inventory_sync`） |
| `title` | string(200) NOT NULL | 告警标题 |
| `summary` | text | 摘要/原因 |
| `payload` | json | 上下文快照（旧 `tasks.inputs` 原样保留 + `legacy_status`/`legacy_priority`；**只读快照，不作查询维度**） |
| `occurrences` | integer NOT NULL default 1 | 聚合次数（同 `alert_key` 重复上报 +1） |
| `first_seen_at` / `last_seen_at` | datetime | 首次/最近上报时间 |
| `acknowledged_by` / `acknowledged_at` | string(100) / datetime | 确认人与时刻 |
| `resolved_by` / `resolved_at` | string(100) / datetime | 解决人与时刻 |
| `legacy_task_id` | string(200) nullable | 迁移回链（旧 `tasks.id`，唯一投影依据，1 个版本后清理） |
| `created_by/created_at/updated_by/updated_at` | 平台审计字段 | 审计 `audit.enabled: true`（create=all / update=changed_only / delete=business_only，沿用 `journey_task.yaml` 写法） |
| `tenant_id` | 平台租户字段（不手写，loader 自动生成） | 租户隔离 |

- **states**（与字段 enum 一致，`category` 标注 initial/terminal）：`open(initial)`、`acknowledged`、`resolved(terminal)`、`ignored(terminal)`、`expired(terminal)`。
- **transitions**（动作级单一真源，沿用 `task.yaml` 格式）：`alert_acknowledge: from [open] → acknowledged`；`alert_resolve: from [open, acknowledged] → resolved`；`alert_ignore: from [open, acknowledged] → ignored`；`alert_expire: from [open, acknowledged] → expired`；`alert_reopen: from [resolved] → open`；`alert_escalate: from [open] → acknowledged`（可选）。
- **indexes**：`uq_alert_events_key` unique `fields: [alert_key]`（配合租户作用域；实现后在迁移 DDL 确认加 `tenant_id` 复合唯一，见 15.3.1）；`idx_alert_events_type_status` `fields: [alert_type, status]`；`idx_alert_events_biz` `fields: [biz_type, biz_id]`；`idx_alert_events_severity` `fields: [severity, status]`。
- **semantics**：`category: business_object`（或 `system_entity`，评审确认；PTOM `objects.alert_event` 登记 `layer: closure`? 按 PTOM 五层：告警处理属执行后闭环 → 建议 `layer: closure`、`archetype: event_ledger` 或 `closure_document`，实施时以 `_scoped_schemas` 判定是否需登记）。
- **deletion_policy**：`restrict`（告警账不可级联删）；`skip_auto_menu: true` + `ui_view_config` 最小列表（若开放菜单评审另定）。
- **枚举与种子**：`alert_type` 24 值 inline `enum_values` 为展示真源；`v694` 同步播种 `enum_types`（`alert_type`/`alert_severity`/`alert_status`）与 `enum_values`（若沿用 `enum_type_id`）；若 `schema_lint` 判定 inline 即可则不建 `enum_types` 行——以 `schema_lint` 实跑为准，禁止两处手抄不一致。

#### 15.2.2 `meta/schemas/alert_type_profile.yaml`（表 `alert_type_profiles`，配置元数据；同构 `task_kind_profile.yaml`）

| 字段 | 类型/规则 | 说明 |
|---|---|---|
| `id` | integer PK auto | 技术主键 |
| `alert_type` | string(60) NOT NULL unique，`value_help.enum_type_id: alert_type`（strict，单选） | 对应 `alert_event.alert_type`；**不设 `legacy_task_kind`**（恒等） |
| `severity` | string(16) NOT NULL default `minor`，enum 同 `alert_severity` | 默认严重级 |
| `action_required` | boolean NOT NULL default true | 是否需人工处理（仅影响通知/工作台策略，不派生 tasks） |
| `assignee_role` | string(40) nullable | 默认受理角色（如 `channel_ops`/`store_staff`/`after_sale`） |
| `task_priority` | string(8) default `P2`，enum `P0/P1/P2/P3` | 通知优先级/订阅策略输入 |
| `is_enabled` | boolean NOT NULL default true | 停用后 `report()` 拒绝新告警（幂等命中可只增 occurrences） |
| `created_at` | datetime NOT NULL | 播种时间 |
| `tenant_id` | 自动 | 配置按租户共享（`master_data_profile: {kind: configuration, domain: platform_reference, owner: masterdata.platform, sharing: tenant}`，照 `task_kind_profile.yaml` L403-407） |

- 索引：`uq_alert_type_profiles_type` unique `fields: [alert_type]`；`idx_alert_type_profiles_severity` `fields: [severity, is_enabled]`。
- 读取器：新增 `meta/core/alert_type_profile.py`（照 `meta/core/task_kind_profile.py`：`load_profile(ds, alert_type)`、`apply_tenant_scope`、缺表/空值中性 profile、未知抛 `ALERT_TYPE_UNKNOWN`、停用抛 `ALERT_TYPE_DISABLED`），L0 只依赖 `meta.core`。
- 种子来源（`v694`）：24 行由旧 `task.yaml` 枚举 label/color + `task_kind_profiles` 现有 24 行（`category/result_profile/allowed_group_types/is_enabled`）**一次性搬迁**；`severity/action_required/assignee_role/task_priority` 取 §14.2.2 建议表经评审固化（评审记录写入规格附录 R）。

#### 15.2.3 `meta/schemas/journey_template_item.yaml`（表 `journey_template_items`，旅程模板项配置）

| 字段 | 类型/规则 | 说明 |
|---|---|---|
| `id` | integer PK auto | 技术主键 |
| `journey_type` | string(20) NOT NULL，enum `onboarding/offboarding/transfer/mobility`（唯一真源仍为 `journey.yaml`；profile 用 `value_help.enum_type_id: journey_type` 或复制 enum 并由门禁校验一致） | 旅程类型 |
| `task_code` | string(64) NOT NULL，`value_help.enum_type_id: journey_task_code`（strict） | 清单项编码（模板只存 code；`task_name` 默认取码表 label，不重复存） |
| `assignee_role` | string(40) nullable | 默认受理角色 |
| `due_days` | integer nullable | 相对旅程创建的到期天数（`due_date = journey.created_at + due_days`） |
| `is_blocking` | boolean NOT NULL default false | 是否阻断流程（`journey_tasks.is_blocking` 快照来源） |
| `sort_order` | integer default 10 | 清单顺序 |
| `is_enabled` | boolean NOT NULL default true | 模板项启停 |
| `created_at` | datetime NOT NULL | 播种时间 |
| `tenant_id` | 自动 | `master_data_profile` configuration/tenant |

- 索引：`uq_journey_template_item` unique `fields: [journey_type, task_code]`（租户作用域下）+ `idx_journey_template_type` `fields: [journey_type, is_enabled, sort_order]`。
- 读取器：新增 `meta/core/journey_template.py`：`load_template(ds, journey_type) -> List[dict]`（按 `sort_order, id` 排序；空模板返回 `[]`；未知 `journey_type` 抛 `JOURNEY_TYPE_UNKNOWN`）；`create_journey` 只用该读取器生成清单，**删除 `employee_lifecycle_support.JOURNEY_TEMPLATES`/`JOURNEY_TYPES` 常量**。
- 种子（`v695`，见 15.3.2）：onboarding 3 项 / transfer 3 项 / offboarding 3 项（`asset_return`、`access_revoke` `is_blocking=true`）；`mobility` 显式声明**空模板行**（在 schema/seed 注释/门禁白名单 `JOURNEY_EMPTY_TYPES = {'mobility'}` 登记，评审若给 mobility 模板则移除该声明）。

#### 15.2.4 `journey_task.yaml` 与 `journey.yaml` 元数据补齐（零 DDL）

| 对象 | 新增声明 | 说明 |
|---|---|---|
| `journey.yaml` | `transitions:`（动作级） | `journey_submit: from [draft] → in_progress`；`journey_put_on_hold: from [in_progress] → on_hold`；`journey_resume: from [on_hold] → in_progress`；`journey_complete: from [in_progress] → completed`（动作名沿用 `journey_complete_*` 命名规范，实施时按 `task.yaml` 的 `{obj}_{from}_to_{to}` 约定或 `rules` 对应关系生成）；`journey_cancel: from [draft, in_progress, on_hold] → cancelled` |
| `journey_task.yaml` | `task_code` 增 inline `enum_values` 9 值（`account_provision/asset_issue/asset_return/access_revoke/training/knowledge_transfer/settlement/qualification_archive/other`，label/color 补齐；`value_help.enum_type_id: journey_task_code`）；`transitions:` | `journey_task_start: from [pending] → in_progress`；`journey_task_complete: from [pending, in_progress, blocked] → completed`；`journey_task_block: from [pending, in_progress] → blocked`；`journey_task_unblock: from [blocked] → in_progress`；`journey_task_skip: from [pending, in_progress, blocked] → skipped`；`journey_task_cancel: from [pending, in_progress, blocked] → cancelled` |

- 迁移边命名与 `rules[state_transition]` 兼容：`state_machine_loader` 优先读 `transitions:`；`journey_service` 改用 `get_state_machine('journey'/'journey_task', 'status')` 校验（照 `transport_appointment_service.py` L45-59 的 `_load_transitions` 做法），非法转换抛 `JourneyError('invalid_transition', ...)`；`state_codes`/`state_field_matrix` 重放。
- `journey_service.complete_task` 的 `completed_at`、`remark` 写入保留原语义；`journey_tasks` 行删除/修改仍只经该服务（OC-08 白名单）。

### 15.3 迁移与种子细则（`v694` / `v695` / `v696`）

#### 15.3.1 `v694__alert_event_metadata.py`（建表 + 种子；契约齐备）

- 契约：`MIGRATION_NAME='v694__alert_event_metadata'`；`requires_tables() -> []`；`prerequisites() -> []`；`migrate(db_path, skip_backup=False)`；`migrate_pg(data_source)` 经 `meta.migrations._pg_migration_shim.run_pg_migration_conn`；`verify(db_path)`；`rollback(db_path)`（别名 `downgrade = rollback`）；DDL 文本与 `generated_schema.sql` 逐字一致，禁止 `sqlite_master` 字面量（用 `meta.migrations._migration_schema.has_table/table_sql`）。
- `migrate(db_path)` 步骤（单事务 `BEGIN IMMEDIATE`）：
  1. `CREATE TABLE IF NOT EXISTS alert_events (...)` + 4 索引；`CREATE TABLE IF NOT EXISTS alert_type_profiles (...)` + 2 索引（`tenant_id` 复合唯一：`uq_alert_events_key ON alert_events(tenant_id, alert_key)`、`uq_alert_type_profiles_type ON alert_type_profiles(tenant_id, alert_type)`；若生成器按 `[alert_key]` 生成则按生成 SQL 落，verify 断言索引存在即可）；
  2. 播种 `enum_types`/`enum_values`（如需：`alert_type` 24 值、`alert_severity` 4 值、`alert_status` 5 值；按 `(enum_type_id, code)` 判重幂等）；
  3. 播种 `alert_type_profiles` 24 行（从冻结映射常量 `ALERT_TYPE_SEEDS`；已存在 `alert_type` 则 `[SKIP]`）。
- `verify(db_path)`：断言两表存在、字段/索引齐全、`alert_type_profiles` 行数=24 且 `alert_type` 无重复、`enum_values(alert_type)` = 24（如播种）。
- `rollback(db_path)`：`DROP TABLE IF EXISTS alert_type_profiles` → `alert_events`；删除本次播种的 `enum_values`/`enum_types` 行（按 code 白名单与播种同表）；幂等。
- 生成链顺序：写 `alert_event.yaml`/`alert_type_profile.yaml` → `python -m meta.tools.sync_schema --generate`（重放 `generated_schema.sql`/`_pg.sql`）→ `python -m meta.tools.declaration_gate` → 从生成 SQL 复制 DDL 入 v694 → `python -m meta.tools.gen_capability_matrix`、`python scripts/gen_specs_index.py` → 按需跑 `meta/tools/gen_state_field_matrix.py`/`state_codes` 生成器。

#### 15.3.2 `v695__journey_template_and_alert_backfill.py`（MM-05 种子 + MM-06 存量回填）

- 契约同 v694；`requires_tables() -> ['journey_tasks','journeys','tasks','alert_events','journey_template_items','journey_task_profiles?']`（按实际种子目标最小集：`journey_template_items` 表由 v694 或本迁移建——**定稿：`journey_template_item` 表 DDL 入 v695**，v694 只建告警两表）。
- 部分 A（MM-05 模板种子）：建 `journey_template_items` 表 + 索引（DDL 同生成 SQL）；播种 9 项模板（来源 `employee_lifecycle_support.JOURNEY_TEMPLATES` 现值，一次性搬迁；`task_name` 不入库）；`verify`：onboarding=3/transfer=3/offboarding=3、offboarding `asset_return/access_revoke` `is_blocking=1`；`rollback` 删表。
- 部分 B（MM-06 存量回填，逐行幂等）：
  1. 读取 `tasks WHERE task_kind IN (24 值)`（常量 `LEGACY_CHANNEL_ALERT_KINDS`，仅本迁移与测试引用）；
  2. 对每行 `INSERT INTO alert_events (alert_key=tasks.id, alert_type=tasks.task_kind, severity=profile 默认或 minor, status=映射(tasks.status), biz_type=JSON inputs.biz_type, biz_id=JSON inputs.biz_id, source='backfill', title=tasks.title, summary=tasks.description, payload={legacy_inputs, legacy_status, legacy_priority, legacy_code, legacy_origin_key}, occurrences=1, first_seen_at=COALESCE(tasks.created_at, now), last_seen_at=now, legacy_task_id=tasks.id, created_at=now, tenant_id)`，`(tenant_id, alert_key)` 已存在则 `[SKIP]`；
  3. 状态映射：`pending/ready/claimed/in_progress/blocked/waiting_approval → open`（payload 保留 `legacy_status`）；`done → resolved`；`failed/cancelled/skipped/dead → ignored`；
  4. `UPDATE task_kind_profiles SET is_enabled=0 WHERE kind IN (24 值)`；
  5. **不改 `tasks` 任何行/列**（id/code/status 原样保留）。
- `verify(db_path)`：① `alert_events` `source='backfill'` 去重 `alert_key` 数 = 迁移前 `tasks` 24 值行数；② 每个 `alert_key` 对应 `tasks.id` 存在且 `legacy_task_id=tasks.id`；③ `task_kind_profiles` 24 行 `is_enabled=0`；④ 其它 29 种 task_kind 行数不变；⑤ 模板种子数正确。
- `rollback(db_path)`：删 `alert_events WHERE source='backfill'`；恢复 `task_kind_profiles` 24 行 `is_enabled=1`；`DROP journey_template_items`；幂等 no-op 重放。

#### 15.3.3 `v696__task_kind_channel_alert_retire.py`（枚举/桶/清退回填 profile 行）

- `requires_tables() -> ['enum_values','task_kind_profiles','tasks']`；
- `migrate(db_path, skip_backup=False)`：① 断言 `tasks` 无 `task_kind IN (24 值)` 的非只读冲突行（应恒 0，否则中止并打印计数）；② `task.yaml` 侧已删 24 值并重放 `generated_schema.sql`，本迁移用 `meta.core.schema_generator.rebuild_table_with_checks` 收口 `tasks.task_kind` CHECK 为剩余 29 值（先放宽后收口流程同 `v693`）；③ 删除 `enum_values WHERE enum_type_id='task_kind' AND code IN (24 值)`；④ 删除 `task_kind_profiles` 24 行（`is_enabled=0` 已观察 1 版本）；`verify`：CHECK 不含 24 值、`tasks` 无 24 值、`task_kind_profiles` 无 24 行；`rollback`：反向恢复 CHECK/枚举/profile 行（从迁移常量 `LEGACY_CHANNEL_ALERT_KINDS`+`ALERT_TYPE_SEEDS` 重建）。
- 同步改动：`ptom_governance.yaml`：`task_kind_policy.buckets`/`frozen_buckets` 移除 `channel_alert`；`ptom_gate._check_ptom11` 增 `alert_type` 枚举真值校验（读 schema `alert_event.yaml` 与 `alert_type_profiles` seed 常量）；`meta/tools/schema_lint.py` 枚举真值来源支持 `ALERT_TYPE_SEEDS`。

### 15.4 服务/读模型与写者切换细则

#### 15.4.1 `meta/services/alert_event_service.py`（新，唯一写入口）

| API | 语义 | 事务/幂等/错误 |
|---|---|---|
| `report(ds, alert_type, alert_key, biz_type='', biz_id='', title='', summary='', payload=None, severity=None, source='service', actor='system') -> dict` | 读 `alert_type_profile.load_profile`（`ALERT_TYPE_UNKNOWN/DISABLED`）；按 `(tenant, alert_key)` 查 `alert_events`：存在→`occurrences+1, last_seen_at=now`，若终态(`resolved/ignored/expired`)按规则重开 `open`（记 `reopen_reason/actor`）；不存在→`INSERT status='open'`（`severity` 入参优先，否则 profile 默认；`first_seen_at=last_seen_at=now`）；随后发通知管道（写 `change_events` 仅投递，`object_type='alert'`、`event_type=alert_type`、`payload` 带 `alert_key/severity/biz_type/biz_id`），**不写 `tasks`** | 同调用方 `ds` 事务；幂等按 `(tenant_id, alert_key)`；返回 `{alert_event_id, alert_key, status, created: bool, occurrences, severity}` |
| `transition(ds, alert_event_id, action, actor='system', remark='', force=False) -> dict` | 读 `get_state_machine('alert_event', 'status')` 校验 action 的 `from→to`；动作映射：`acknowledge/ack/resolve/resolve/ignore/expire/reopen`；写 `status` + `acknowledged_by/at` / `resolved_by/at`；非法抛 `AlertEventError('invalid_transition',...)`；`force=True` 需权限+事件审计 | 同 ds 事务；幂等：目标状态==当前状态返回 `{changed: false}`；并发用 `UPDATE ... WHERE id=? AND status=?` 影响行数校验 |
| `get(ds, alert_key=None, alert_event_id=None)` / `list_events(ds, alert_type=None, severity=None, status=None, biz_type=None, biz_id=None, limit/offset)` | 只读查询（`apply_tenant_scope`；按 `last_seen_at DESC, id DESC`） | — |

- 错误码：`ALERT_TYPE_UNKNOWN`、`ALERT_TYPE_DISABLED`、`ALERT_EVENT_NOT_FOUND`、`INVALID_TRANSITION`、`ALERT_KEY_REQUIRED`。
- 通知管道：复用 `change_notification_service`/`notification` 规则（不新建通知表；action_required 决定是否进入通知收件箱/订阅策略；不派生 tasks）。

#### 15.4.2 `meta/services/alert_event_read_model.py`（新，唯一读入口）

- `worklist(ds, filters) -> {items, total}`：`alert_events` LEFT JOIN `alert_type_profiles`（取 label/action_required/assignee_role）输出 `alert_event_id/alert_key/alert_type/label/severity/status/biz/title/assignee_role/occurrences/first_seen_at/last_seen_at/legacy_task_id`；
- `summary_by_type(ds, date_from, date_to)`（KPI）、`summary_by_severity`、`find_by_biz(ds, biz_type, biz_id)`；
- 旧投影兼容：`legacy_task_projection(ds, alert_key)` 仅在 S4 兼容期读 `tasks`（按 `tasks.id = alert_key AND task_kind IN (24 值)`，`WHERE` 显式枚举清单，**禁止 `LIKE 'channel%'`**）；1 个版本后随 S5 清理。
- 读方替换对照：`omni_read_model_service`（`type='exception' OR task_kind LIKE 'channel%'` → `AlertEventReadModel.worklist`）、`omni_kpi_service`（`kind_list`/`offline_conflict` → `summary_by_type`）、`omni_store_fulfillment_service.STORE_TASK_KINDS`（移除 6 个 channel/atp 值 → 读 `AlertEventReadModel` 门店过滤）、前端标签/颜色改由 `alert_type` 枚举/元数据值帮助提供（核对 `src/` 硬编码清单并替换）。

#### 15.4.3 写者切换（12 文件；S3 一批）

| 文件（原 task_kind） | 改动 |
|---|---|
| `channel_inventory_sync_service.py`（`channel_off_shelf`、`channel_stock_sync_failed`） | `_task()` 删除 `INSERT INTO tasks`；改 `AlertEventService.report(alert_type=kind, alert_key=code, biz_type='channel_listing'?, biz_id=listing_id, title=title, payload=inputs, source='channel_inventory_sync')`；合并判定由 `alert_events` 幂等/终态重开取代（回执字段 `merged/code/task_id` 键名保持兼容，值取 `alert_event_id/alert_key`） |
| `channel_invoice_service.py`（`channel_invoice_upload`） | 同上模式（`alert_key=原 code`） |
| `channel_settlement_service.py`（`channel_settlement_diff`） | 同上 |
| `channel_waybill_service.py`（`channel_waybill_failed`、`channel_order_exception`） | 同上；两 kind 保持两个 `alert_type` |
| `channel_order_change_service.py`（`channel_order_exception`） | 同上 |
| `channel_after_sale_bridge.py`（`channel_map_missing`、`channel_order_exception`） | 同上 |
| `channel_after_sale_sync.py`（`channel_map_missing/channel_order_exception/channel_status_unmapped/channel_arbitration/channel_after_sale_deadline`） | 同上（5 处） |
| `omni_order_flow_service.py` / `omni_order_change_service.py`（`channel_order_exception`） | 同上 |
| `omni_after_sale_service.py`（`channel_order_exception`、`after_sale_deadline`、`after_sale_arbitration`） | 同上（3 处） |
| `omni_order_rule_service.py`（`channel_order_exception`，L747 默认值） | 同上 |
| `omni_promise_service.py`（`store_short_pick`、`promise_recalc`） | 同上 |
| `retail_transaction_service.py`（`offline_conflict`）、`omni_pickup_service.py`（`pickup_slot_release`） | 同上 |

- 每个写者只改「写任务」调用点，**不改既有 `alert_key`（原 `code`）生成算法**，保证幂等键不变；SQL 不再出现 `INSERT INTO tasks` 与 24 个 `task_kind` 字面量（门禁扫描 0 命中）。
- `omni_store_fulfillment_service.py` 常量表只是读方过滤，按 15.4.2 改。

#### 15.4.4 `journey_service.py` 改造（J0+J3+J4，零 DDL）

- J0：`create_journey` / `complete_task` / `complete_journey`（以及新增 `cancel_journey` 若评审要）统一经 `get_state_machine('journey'|'journey_task', 'status')` 校验 `from→to` 再写；非法转换抛 `JourneyError('invalid_transition', ...)`；`UPDATE ... WHERE id=? AND status=?` 校验影响行数防并发；删除手写 if 状态判断（保留业务前置校验如 `blocking_tasks_open`）。
- J3：`create_journey` 清单生成改调 `meta/core/journey_template.py::load_template(ds, journey_type)`；无模板且不在 `JOURNEY_EMPTY_TYPES` 时抛 `JourneyError('template_missing', ...)`；`task_code` 由 `journey_task_code` 枚举校验；`journey_type` 由 `journey.yaml` 枚举校验（删除 `JOURNEY_TYPES`）。
- J4：`process_instance` 终态映射桥——在 `process_instance` 状态变更出口（`process_instance.state_changed` outbox 事件的消费侧或 `meta/core/state_side_effects.py` 注册的副作用，实施时二选一并保持唯一入口）新增 `journey_bridge.on_process_state(ds, event)`：
  - `completed` → 调 `complete_journey(journey_id)`（未完成阻断项：`journey_blocking_gate=enforce` 抛 `JourneyError('blocking_tasks_open')`；`warn` 记日志放行）；
  - `rejected/withdrawn/cancelled/corrected/reversed` → 旅程 `journey_cancel`（不触发 `journey.completed`），未完成清单项 `journey_task_cancel`；
  - lifecycle service 的 terminate 完成路径改走同一桥（不再各自 if-else）；`force` 走显式权限校验并写 outbox payload `forced=true`。
- `complete_task` 仍可被 API/服务调用（映射约定保持返回 `{journey_task_id, status, journey_id, changed}`）；`blocking` 语义不变（`is_blocking` 唯一真源）。

### 15.5 门禁、生成链与登记清单（必须逐项打勾）

| 类别 | 清单 |
|---|---|
| 新对象登记 | `ptom_governance.objects`：`alert_event`（layer/archetype 按 `_scoped_schemas` 判定后登记）、`alert_type_profile`、`journey_template_item`；`journey_task` 改 `process_checklist`（新增 archetype 入 `archetypes` 与 `ARCHETYPES`）并移出 `legacy_aux_tasks`；`legacy_aux_tasks` 仅剩 `background_tasks`/`task_run`；`task_table_whitelist` 增补/保留 `journey_tasks` 标注 |
| PTOM-11 | `task_kind_policy`：移除 `channel_alert`（buckets/frozen/uppercase 清单同步只减）；`alert_type` 枚举真值校验接入 `build_enum_truth` |
| 新门禁/测试 | `meta/tests/architecture/test_alert_metadata_guard.py`（`alert_type` 枚举 ↔ `alert_type_profiles` 1:1、索引/租户唯一、无孤儿）；`test_journey_metadata_guard.py`（`journey_type` 覆盖/`JOURNEY_EMPTY_TYPES`、模板 `task_code` ⊆ 枚举、journey service 无 `UPDATE ... SET status` 直写、`transitions:` 声明完整）；扩 `test_ptom_object_boundary_guard.py`（OC-08 writers/`process_checklist`/禁 24 值写 tasks）；禁 `LIKE 'channel%'` 扫描并入既有 architecture 守卫 |
| 生成物重放 | `meta/schemas/generated_schema.sql` / `generated_schema_pg.sql`（`python -m meta.tools.sync_schema --generate`）；`meta/core/tenant_tables_generated.py`（若存在生成器）；`meta/generated/bo_capability_matrix.yaml`（`python -m meta.tools.gen_capability_matrix`）、`meta/generated/rule_catalog.json`（`python -m meta.tools.rule_catalog --write`）、`rule_execution_matrix.json`、`docs/specs/INDEX.md`（`python scripts/gen_specs_index.py`）；`gen_state_field_matrix.py`/state_codes 生成器 |
| 迁移门禁 | `v694`–`v696`：`python -m meta.tools.metadata_gate --steps migration_policy,migration_lint`、各自迁移测试（正向/幂等重放/`verify`/`rollback`/失败路径）、不触碰历史迁移 |

### 15.6 批次与验收（提交边界）

| 批次 | 交付 | 验收命令（全绿才 commit） |
|---|---|---|
| J0 | `journey.yaml`/`journey_task.yaml` `transitions:` + `journey_task.task_code` 枚举 + `journey_service` 走状态机 + 生成物重放 + 守卫测试 | `ptom_gate --strict`；`test_journey_service.py`；`test_hire_flow/test_transfer_same_legal/test_terminate_offboarding`；`test_status_write_boundary.py`；`state_codes`/`state_field_matrix`/`declaration_gate`/`schema_lint`/`sync_schema --check` |
| J1/J2 | 语义/描述收口（`blocking_flag` 基线清空）、写口守卫（OC-08、禁扩执行字段） | `ptom_gate --strict`；相关 architecture 守卫 |
| J3 | `journey_template_item.yaml` + `meta/core/journey_template.py` + 常量删除 + 覆盖门禁；表 DDL/种子由 v695 部分 A 提供（J3 与 v695 同批，或 J3 先读兼容常量直到表就位） | `test_journey_metadata_guard.py`；迁移测试 `test_v695...` |
| J4 | `journey_bridge`（process 状态事件/副作用）+ `journey_blocking_gate` 开关 + force 权限/审计 + 用例（拒/放行/force/cancel 同步） | 新增/更新 lifecycle 测试；`test_journey_service.py` |
| J5 | `process_checklist` 归类：governance objects/archetype/OC-08、`journey_task` 移出 legacy、文档 | `ptom_gate --strict`；边界守卫；`rule_catalog --write`；spec 附录 R |

> 状态：J0/J1/J2/J3/J4/J5 均已落地（2026-12-25），验收命令全绿后分批提交；下一批 S1→S5（`alert_event`/`alert_type_profile` 等）。
| S1 | `alert_event.yaml`/`alert_type_profile.yaml` + `alert_type_profile.py` + `AlertEventService`/`AlertEventReadModel` + `v694`（告警两表+种子）+ 守卫测试 + 生成物重放 | `test_alert_event_service.py`、`test_alert_metadata_guard.py`、`test_v694...`、`metadata_gate --steps migration_policy,migration_lint`、`schema_lint`、`sync_schema --check`、`declaration_gate`、`ptom_gate --strict` |
| S2 | `v695`（模板种子 + 存量回填 + profile 停用）及其迁移测试、只读投影兼容测试 | `test_v695...`（正向/幂等/verify/rollback）、旧 tasks 只读投影读测试 |
| S3 | 12 个写者切 `AlertEventService.report`（不改幂等键生成算法） | §14.2.5 服务回归集；禁写扫描 0 命中 |
| S4 | 读方（`omni_read_model_service`/`omni_kpi_service`/`omni_store_fulfillment_service`/前端如有）切 `AlertEventReadModel`；移除前缀查询/硬编码标签 | 读模型/KPI/工作台/前端测试；禁前缀查询门禁 |
| S5 | `task.yaml` 删 24 值 + `generated_schema` 重放 + governance 桶收口 + `v696` + PTOM-11 `alert_type` 校验 | `ptom_gate --strict`、`test_v696...`、枚举真值守卫、全量相关测试 |

> 状态：S1–S3 已提交（`08b18e74`/`fe54dba6`/`28c44a8d`/`d0ecc8d3`）；S4 读侧切换已落地（2026-12-26，见附录 R）；S5 枚举退场已落地（2026-12-26，见附录 S）；S1–S5 全部完成。

### 15.7 风险与实施注意

1. **存量 tasks 只读投影保留 1 个版本**：S5 只删枚举/CHECK/旧 profile 行，**不物理删 `tasks` 行**；下个版本评审清理（清理前导出审计快照）；`legacy_task_id`/`inputs` 临时键 S5 后不再作为查询维度（R11）。**（v697 收尾：dev 只读诊断 24 值行 = 0；`legacy_task_id` 回链列已归档并删除、读侧移除该字段，见附录 U）**
2. **幂等键不变**：所有写者沿用原 `code`（= `tasks.id`）作 `alert_key`；回填以 `tasks.id` 为键；变更 `alert_key` 生成算法=破坏幂等，评审需单独决议。
3. **无写者 8 值**（`atp_calibrate` 等）随 S1 入 `alert_type_profiles`（`action_required=false` 初值）与枚举，S5 从 `task_kind` 删除；无存量迁移风险。
4. **通知不重复**：`AlertEventService.report` 写 `change_events` 走既有 `change_event_dispatcher/worker` 投递，不再另建通知表；若原写者已发通知/事件需在 S3 对照去重（逐写者检查 `change_events`/outbox 调用）。
5. **状态机并发**：`transition` 使用 `UPDATE ... WHERE id=? AND status=?` 校验影响行数；`occurrences` 用原子自增；重开规则与终态（`expired`）需评审固化在 `transitions:` 中。
6. **journey 语义开关**：`journey_blocking_gate` 默认 `warn` 灰度 1 个版本后 `enforce`（评审定），关闭时只告警不阻断；`force` 权限+outbox `forced=true` 审计。
7. **过程副作用唯一入口**：`process_instance.state_changed` 事件消费或 `state_side_effects` 注册二选一，禁止两处同时推进 journey 状态；实现前先读 `meta/core/state_side_effects.py` 现有注册表。
8. **未确认项**：`alert_event`/`alert_type_profile`/`journey_template_item` 的 `semantics.category`、菜单/权限是否开放（configuration 对象 `skip_auto_menu`）、`master_data_profile.domain` 归属、severity/action_required/assignee_role 24 值逐项初值——写入规格附录 R 评审记录后实施。

---

## 16. 头部产品对标复审：单一事实 + 元数据模型驱动（2026-12-25；冲突处以本节为准）

### 16.1 对标样本

| 产品/平台 | 关键机制（事实） | 对本方案的启示 | 来源 |
|---|---|---|---|
| ServiceNow | ① `sys_dictionary` 定义所有表/字段（数据类型/默认值/依赖），子类通过表继承复用父类字段（`task` → `incident/problem/change_request`，`sys_class_name` 区分）；② Event Management：alert 以 **message key** 去重、生命周期 `Open/Closed/Reopen/Flapping`，**closing event**（severity 0 / Clear）按同一 message key 关闭告警，窗口内同 key 再触发则 Reopen；severity 从入站事件复制、关闭保留；**Acknowledge 不创建任务/事件单、不自动指派**；告警可显式升级为 incident | ① 字段/取值必须有单一字典声明并生成 DDL/UI/API；② 告警必须有**源事件动作**（trigger/resolve/ack）与重开计数，不能只有人工状态流转；③ 「告警≠任务」被头部产品直接验证（本规格 R3/X 路线正确），升级为工单是显式动作而非自动 | [Table extension and classes](https://www.servicenow.com/docs/r/xanadu/platform-administration/table-administration-and-data-management/table-extension-and-classes.html)、[System Dictionary](http://raw.githubusercontent.com/ServiceNow/ServiceNowDocs/australia/markdown/platform-administration/table-administration-and-data-management/c_DataDictionaryTables.md)、[Event Management best practice](https://www.servicenow.com/docs/r/australia/it-operations-management/event-management/r_EMBestPractice.html)、[Acknowledge an alert](https://www.servicenow.com/docs/r/it-operations-management/event-management/operator-phase-acknowledge-analyze.html) |
| PagerDuty | 每个 alert event 带 **`dedup_key`**：相同 dedup_key 的事件聚合到同一告警；`event_action` 支持 `trigger / acknowledge / resolve`；resolve 必须命中已存在告警的同 dedup_key，否则 **dropped**；告警 resolved 后再 trigger 会新建告警（ack/resolve 事件则丢弃） | `report()` 必须支持 `event_action`；resolve/ack 未命中应返回 dropped 而非新建；重复 trigger 应聚合且不破坏幂等键；重开语义需明确写进契约 | [Sending an Alert Event](https://docs.pagerduty.com/developer/send-alert-event)、[Alerts](https://docs.pagerduty.com/incident-management/incidents/alerts) |
| Salesforce | 多租户平台**元数据驱动**：对象/字段/关系/安全共享/UI/校验规则/工作流均为声明式元数据；Metadata API 管理元数据组件；强类型 API/WSDL 由对象 schema 派生；生产部署前强制单测覆盖（≥75%） | 新对象的字段、枚举、权限、UI、读模型过滤都必须从 schema 元数据派生/校验，禁止服务里硬编码清单；门禁单测是元数据一致性的必要组成 | [Metadata: Software The Way You Want It](https://engineering.salesforce.com/metadata-software-the-way-you-want-it-2367b179558d)、[Platform Multitenant Architecture](https://architect.salesforce.com/fundamentals/platform-multitenant-architecture)、[Understanding Metadata API](https://developer.salesforce.com/docs/atlas.en-us.api_meta.meta/api_meta/meta_intro.htm) |
| Jira | 工作流 transition = **Conditions（谁能做）+ Validators（前置校验，如子任务全部完成才可关闭）+ Post functions（转换后动作）**；工作流按 workflow scheme 绑定项目/工作项类型 | 状态机仅声明 `from→to` 不够：`journey_complete` 需 Validator「无未完成阻断项」、`force` 属 Condition（权限）、完成事件属 Post function；应沿用本仓库 `rules[type=state_transition]` + `guards` + `guard_registry` 声明，不把校验散落在 service if-else | [Advanced workflow configuration](https://confluence.atlassian.com/adminjiraserver100/advanced-workflow-configuration-1442845692.html)、[Jira workflow concepts](https://www.atlassian.com/blog/jira-software/building-workflow-awesome/amp) |
| SAP PS | WBS 元素是层级化结构/成本归集对象（plan/budget/actuals），执行活动由 Network/Activity 承载，两者分离 | 与本规格 P3 `project_tasks`→`plan_node`、MM-05 D1 清单子表、MM-06 告警对象分离的边界一致（不同对象承载不同语义，不做大一统表） | [Project System in SAP S/4HANA](https://download.bibis.ir/Books/Management-Leadership/Project-Management/2023/Project_System_in_SAP_S4HANA_The_Comprehensive_Guide_to_Project_Management-bibis.ir.pdf)、[WBS Elements](http://media.techtarget.com/searchSAP/downloads/Proj_Sys_ch04.pdf) |

**对标结论**：§15 的总体方向（告警/任务/流程清单/计划节点分离、schema 声明真源、配置表驱动、状态机 `transitions`）与头部产品一致；差距集中在**告警源事件生命周期、重开/去重契约、枚举单一真值、转换守卫声明化、权限与审计、读模型字段白名单**六类，以下 §16.2 逐条修订。

### 16.2 差距与修订（G1–G10）

| # | §15 现状 | 对标差距 | 修订（以本节为准） |
|---|---|---|---|
| G1 | 告警只有人工 `transition`；`report()` 对终态一律无条件重开 | ServiceNow/PagerDuty 以源事件驱动：`trigger/acknowledge/resolve`（+ Clear 关闭）；resolve 未命中 dropped；重开需计数可观测 | 见 16.3.1：`report(..., event_action='trigger'|'resolve'|'acknowledge')`、`alert_reopen` 扩到 `[resolved, ignored, expired]`、新增 `reopen_count` 字段、终态再 trigger 一律重开并 +1；resolve/ack 未命中返回 `dropped` 不新建 |
| G2 | 幂等键语义写为 `(tenant_id, alert_key)` 唯一，但仓库现有唯一索引均按业务键单列（`uq_tasks_code`/`uq_tasks_origin_key`），`tasks.id`/`code` 全局唯一 | dedup_key 语义要明确单一作用域，且 upsert 需并发安全 | `alert_key` 单列全局唯一（与旧 `tasks.id`/`code` 一致，域前缀由写者保证）；`report()` 用原子 upsert（SQLite/PG `INSERT ... ON CONFLICT(alert_key) DO UPDATE occurrences=occurrences+1, last_seen_at=..., severity=...`）后按需流转，禁止先查后插竞态 |
| G3 | 枚举真值「以 `schema_lint` 实跑为准」存在 schema inline enum_values 与迁移种子常量、`enum_types/enum_values` 多处手抄风险 | ServiceNow sys_dictionary / Salesforce schema 是唯一字典，生成物派生 | 单一真值 = schema inline `enum_values`；`v694` 冻结常量 `ALERT_TYPE_SEED/ALERT_SEVERITY_ENUM/ALERT_STATUS_ENUM` 仅作历史快照，新增门禁断言「schema ↔ 冻结常量 ↔ profile 种子 ↔ DB `enum_values`」四方一致；后续任何枚举变更只能新增迁移，禁止改历史迁移或复制清单到代码 |
| G4 | `transitions` 只声明 `action/from/to`；`suite` 校验散在 service | Jira Conditions/Validators/Post functions 分层 | 沿用 `task.yaml` 既有 `rules[type=state_transition]` 键集（`action_ref/guards/triggers/ui_hints/description`，不新增 schema 键）与 `guard_registry.GUARDS`（`declarative_guard_interceptor` 加载期校验守卫名可解析）：`journey_complete` 声明 guard `blocking_tasks_clear`、`force` 声明 `permission:journey_force_complete`、`alert_event` 各动作声明 `permission:alert_event_<action>`；`rules` 与 `transitions` 的 action/from/to 一致性纳入门禁；无法元数据化的 DB 前置校验以 `description` 声明的服务层 guard 实现（唯一入口） |
| G5 | 新对象权限/菜单/动作未在 §15 明确 | Salesforce 对象/字段级 CRUD、ServiceNow 表 ACL 由元数据生成 | 登记权限码与动作：`alert_event:read`、`alert_event:acknowledge/resolve/ignore/expire/reopen`、`alert_type_profile:read/write`、`journey_template_item:read/write`、`journey:complete/force_complete/cancel`、`journey_task:complete`；随 `gen_capability_matrix`/BO seeds 生成；内部服务调用以 `actor='system:<service>'` 免用户权限但须写审计；API 暴露则按生成路由权限校验。实现前核对 `task:dispatch` 等自定义动作声明位置并照做 |
| G6 | 状态流转历史无落点 | ServiceNow alert activity / PagerDuty log entries | **不新增 `alert_event_log` 表**：`alert_event` 声明 `audit.enabled: true`（照 `journey_task.yaml`），状态流转/重开/自动 resolve 经平台 `audit_logs`（`audit_logger`，实施前核对直写接入方式）记录 from/to/actor/action/remark；`payload` 只存业务快照 |
| G7 | 配置对象 `alert_type_profile`/`journey_template_item` 未声明审计/缓存/快照语义 | Salesforce 元数据部署需版本与测试；ServiceNow dictionary 变更可审计 | 两配置对象继承平台审计字段（`created_by/updated_by/created_at/updated_at`），变更走迁移或通用 BO API；读取器每次读库（同 `task_kind_profile` 模式，无 TTL 缓存），测试「改配置立即生效」；模板实例快照由 `journey_tasks` 行副本（`task_name/assignee_role/due_date/is_blocking`）承载，测试「改模板不影响已建旅程」 |
| G8 | 告警→工单升级未定义边界 | ServiceNow 显式「Create incident」动作 | 明确 **v1 不自动/不隐式建 tasks**；升级为工单属后续显式动作（`escalate`，另立项），需新增字段/权限时再走新迁移，不在 v694 预留投机字段 |
| G9 | 读模型过滤/展示字段与标签未要求从元数据派生 | Salesforce API/UI 由 schema 派生 | `AlertEventReadModel` 的 `filters/order_fields/output_fields` 白名单常量必须 ⊆ `alert_event.yaml` 字段（门禁单测断言），未知字段抛 `INVALID_FILTER`；`label/color` 由 `value_help`/枚举元数据解析，服务层不硬编码中文标签；`flapping` 为读模型派生指标（`reopen_count` + 最近 trigger 窗口；v1 只暴露 `reopen_count`，不定义 Flapping 状态，避免状态机膨胀） |
| G10 | 写者切换只写「改调 `report()`」 | 源系统恢复/关闭分支若不同步映射，告警会永久挂起 | 逐写者核对既有「自动关闭/恢复/重试成功」分支（如库存同步恢复、运单补推成功、售后超时回收），映射为 `report(..., event_action='resolve', ...)`；无自动关闭语义的写者只传 `trigger`；清单写入 S3 验收表，不新增业务规则 |

### 16.3 修订后的实现细节（覆盖/增补 §15）

#### 16.3.1 `alert_event` 契约增补（v694 DDL 同步）

- **新增字段**：`reopen_count integer NOT NULL DEFAULT 0`（重开次数；每次 `alert_reopen` +1）。其余字段同 §15.2.1。
- **唯一约束**：`uq_alert_events_key` unique `fields: [alert_key]`（单列全局唯一，同 `uq_tasks_code` 约定；`tenant_id` 仅隔离/过滤，不进唯一键）。
- **transitions 定稿**（`rules:` 同步声明，见 G4）：

| action | from → to | 触发方 | 说明 |
|---|---|---|---|
| `alert_acknowledge` | `[open]` → `acknowledged` | 人 / 源事件 `event_action='acknowledge'` | 不改处理人（Acknowledge≠assign），记录 `acknowledged_by/at` |
| `alert_resolve` | `[open, acknowledged]` → `resolved` | 人 / 源事件 `event_action='resolve'`（`actor='system:<source>'`） | 记录 `resolved_by/at`；保留下次 trigger 前的 severity 快照 |
| `alert_ignore` | `[open, acknowledged]` → `ignored` | 人 | 终态（误报/忽略） |
| `alert_expire` | `[open, acknowledged]` → `expired` | 系统定时任务 | 终态（超时回收） |
| `alert_reopen` | `[resolved, ignored, expired]` → `open` | 源事件 `trigger` | `reopen_count+1`、`occurrences+1`、`last_seen_at=now`、按入站 severity 更新；保留上次 `resolved_by/at` 于 `audit_logs` |
| `alert_escalate` | `[open, acknowledged]` → `acknowledged`（可选） | 人 | v1 可选；不产生 tasks/incident（G8） |

- **`report()` 事件动作规则（定稿）**：

| event_action | 命中 `open/acknowledged` | 命中终态（resolved/ignored/expired） | 未命中（无行） |
|---|---|---|---|
| `trigger`（默认） | `occurrences+1, last_seen_at=now`；入参带 severity 则更新；`payload` 以最新快照覆盖（并保留 `occurrences`） | 走 `alert_reopen`（+`occurrences+1`/`reopen_count+1`）；`resolved_by/at` 等从当前行写入 `audit_logs` 后清空 `acknowledged_by/at`（重新确认）；返回 `reopened=true` | `INSERT status='open'`（severity=入参或 profile 默认，`first_seen_at=last_seen_at=now`）；返回 `created=true` |
| `resolve` | 走 `alert_resolve`（actor=system:<source>） | 返回 `{dropped: true, reason: 'ALREADY_TERMINAL'}`（不新建、不重开） | 返回 `{dropped: true, reason: 'NO_OPEN_ALERT'}`，不落库（对齐 PagerDuty：未知 key 的 resolve 丢弃） |
| `acknowledge` | `open`→`alert_acknowledge`；已 `acknowledged` 返回 `{changed: false}` | 返回 `{dropped: true, reason: 'ALREADY_TERMINAL'}` | 同 resolve：`{dropped: true, reason: 'NO_OPEN_ALERT'}` |

- **并发与幂等**：`INSERT INTO alert_events (...) VALUES (...) ON CONFLICT(alert_key) DO UPDATE SET occurrences=alert_events.occurrences+1, last_seen_at=excluded.last_seen_at, severity=COALESCE(excluded.severity, alert_events.severity)`（SQLite ≥3.24/PG 均支持；`verify` 无需变更）；随后按命中行状态执行流转并 `UPDATE ... WHERE id=? AND status=?` 校验影响行数；返回 `{alert_event_id, alert_key, status, created, reopened, dropped, dropped_reason, occurrences, reopen_count, severity}`。
- **severity 规则**：入站携带则覆盖（对齐 ServiceNow「severity copied from incoming event」）；关闭时不清空 severity（保留上报口径）；`alert_type_profile.severity` 仅作缺省值。
- **审计**：每次创建/聚合/流转写 `audit_logs`（`object_type='alert_event'`、`action`、`from_status/to_status`、`actor`、`remark`），由 `audit_logger` 统一出口。

#### 16.3.2 `rules:` 守卫声明（journey / journey_task / alert_event）

- 在 `journey.yaml`/`journey_task.yaml`/`alert_event.yaml` 的 `rules:` 中为每条 transition 增加 `type: state_transition` 条目（格式照 `task.yaml` L629-641：`id=<action>`、`state_field: status`、`from_states`、`to_state`、`action_ref`、`triggers: [before_update]`、`guards: [...]`、`description`、`ui_hints`）。
- 守卫注册（`meta/core/guard_registry.py::GUARDS`，参照 `retail_guards.py`/`org_guards.py` 的 `register` 写法）：
  - `alert_event_*`：`permission:alert_event_<action>`（动作权限校验，可从 `GuardContext` 读取 actor/权限时使用；否则服务入口校验 + `description` 标注）；
  - `journey_complete`：guard `blocking_tasks_clear`（存在未完成 `journey_tasks.is_blocking=1` 时拒绝，`force_complete` 不挂该 guard，改挂 `permission:journey_force_complete`）；
  - `journey_task_complete`：guard `journey_active`（父旅程非终态）。
- 门禁：`test_journey_metadata_guard.py` / `test_alert_metadata_guard.py` 断言 `rules` 的 `(action, from_states, to_state)` 集合 == `transitions` 的 `(action, from, to)` 集合；所有 `guards` 名称存在于 `guard_registry.GUARDS`（与 `yaml_loader` 加载期校验同源）；`journey_service`/`AlertEventService` 调用 `get_state_machine` 校验，不再手写 `if status`。
- 若 `GuardContext` 无法注入 `ds`/行数据（实施前核对 `meta/core/guard_registry.py`），`blocking_tasks_clear` 保留为服务层唯一校验并在 `rules.description` 标注触发点，测试覆盖拒绝/放行/force 三路径；不新增 schema 键。

#### 16.3.3 权限/能力/审计登记（S1 验收项）

- 权限码（随 BO seeds / `gen_capability_matrix` 生成并纳入种子断言）：`alert_event:read/create/update/delete`（CRUD 由元数据生成）、动作 `alert_event:acknowledge/resolve/ignore/expire/reopen`、`alert_type_profile:read/write`、`journey_template_item:read/write`、`journey:complete/force_complete/cancel`、`journey_task:complete/skip/block`。
- 内部系统调用带 `actor='system:<service>'`，不要求用户权限但必须落 `audit_logs`；对用户开放的读/写接口走平台路由权限。
- 配置对象（`alert_type_profile`/`journey_template_item`）变更通过迁移或通用 BO API（审计字段齐全）；`journey_template_item` 不缓存，改配置立即影响后续 `create_journey`；已有 `journey_tasks` 不受影响（快照测试）。
- `AlertEventReadModel` 白名单：`FILTER_FIELDS = {alert_type, severity, status, biz_type, biz_id, source, alert_key, legacy_task_id, last_seen_at, first_seen_at}`（⊆ schema 字段）、`ORDER_FIELDS = {last_seen_at, first_seen_at, occurrences, reopen_count, id}`；`output_fields` 由 schema 字段清单派生；未知过滤/排序抛 `AlertEventError('INVALID_FILTER')`。

#### 16.3.4 批次增补验收（叠加 §15.6）

| 批次 | 增补内容 | 增补验收 |
|---|---|---|
| J0 | `rules:` 守卫条目 + `guard_registry` 注册 + `blocking_tasks_clear` | `rules ↔ transitions` 一致测试；拒绝/放行/force 三路径；`state_codes`/`state_field_matrix` 重放；`test_status_write_boundary` journey 直写=0 |
| J3/J4 | 模板配置即时生效 + 旅程快照不受模板变更影响；`journey_complete` guard 接线 | 配置变更测试、快照测试、bridge 测试 |
| S1 | `reopen_count` 字段 + 唯一键单列 + `rules:` 守卫 + 权限/动作/审计登记 + `AlertEventService.report(event_action)` 三动作规则 + 原子 upsert | `test_alert_event_service.py`：trigger 新建/聚合/重开、resolve 命中/未命中 dropped、ack 命中/重复 no-op/终态 dropped、并发 upsert（两连接同 key）、audit_logs 落行；`test_alert_metadata_guard.py`：schema↔冻结常量↔profile 种子↔DB 枚举四方一致、唯一索引列断言、`rules↔transitions` 一致、读模型白名单 ⊆ schema；权限种子断言；`test_v694...` 字段/索引断言 |
| S3 | 写者自动关闭/恢复分支映射 `event_action='resolve'`（G10 清单） | 恢复场景测试：源事件 `resolve` → 告警 `resolved`（不新建 tasks）；无恢复语义写者仅 trigger |
| S4 | 读模型白名单/标签元数据派生/`reopen_count` 暴露 | 非法过滤抛错测试；标签来自元数据测试；KPI 口径测试 |
| S5 | 24 值从 `task.yaml`/桶/`task_kind_profiles` 清除后，检查 `alert_type` 枚举仍为唯一真值 | `ptom_gate --strict`；枚举真值守卫 |

### 16.4 对标后明确不做/延后（防范围膨胀）

| 项 | 决定 | 理由 |
|---|---|---|
| Flapping 独立状态 / 自动抑制 | 延后（v1 仅 `reopen_count` 可观测，读模型可派生指标） | ServiceNow flapping 需滑动窗口统计与去抖策略，属监控域增强，非本次迁移必需 |
| 告警→incident/task 自动升级、SLA/多级升级策略、个人指派/轮值 | 延后（另立项） | Acknowledge 不自动建任务/指派（ServiceNow 明确语义）；v1 保持 `alert_event` 无 `assignee` 字段，受理角色来自 `alert_type_profile.assignee_role` |
| 告警通知订阅/编排规则配置化（PagerDuty Event Orchestration 式） | 延后 | 复用现有通知规则/收件箱；`notify_roles` 等字段不在 v694 预留投机列 |
| 多级流程审批（Jira workflow scheme 式按租户多工作流） | 延后 | `journeys` 状态机保持全局唯一声明；租户差异由 `journey_template_item` 承载；若将来多工作流再评估 `workflow_scheme` 配置对象 |

### 16.5 复审遗留（少量）

1. `guard_registry.GuardContext` 是否可注入 `ds`/行数据 → 决定 `blocking_tasks_clear` 在守卫还是服务层（以实施前核对为准，元数据声明两处一致）。
2. 权限/动作码命名以 `gen_capability_matrix`/BO seeds 实际生成结果为准（`task:dispatch` 声明位置核对后照做）。
3. `audit_logger` 对服务层直写的接入方式（BO 统一拦截 vs 显式调用）核对后确定。

---

## 附录 A：现状证据索引

| 主题 | 文件 |
|---|---|
| 任务 schema（11 态 / 51 个 task_kind / 执行维度 / 弱引用） | `meta/schemas/task.yaml` |
| 任务状态机（YAML 声明驱动 + 守卫） | `meta/core/task_state_machine.py`、`meta/schemas/task.yaml` `states:/rules:` |
| 任务事件账与配对写入 | `meta/core/task_event_schema.py`、`meta/schemas/task_event.yaml`、`meta/schemas/task_worklog.yaml` |
| 工作流定义校验/触发闸门 | `meta/core/workflow_definition.py`（`assert_definition`）、`meta/core/workflow_trigger.py`（`assert_trigger`）、`meta/core/workflow_store.py`（publish L302-309）、`meta/tests/service/workflow/test_workflow_definition_all.py` |
| 工作流引擎（快照深拷贝 / 无状态 Run / 依赖求值 / 补偿） | `meta/core/workflow_engine.py`、`meta/schemas/workflow.yaml`、`meta/schemas/workflow_run.yaml`、`meta/schemas/task_template.yaml` |
| 派工包（6 态 / 不存计数 / 执行人继承） | `meta/schemas/task_group.yaml` |
| 任务类表守卫白名单与 AST 盲区 | `meta/tests/architecture/test_task_derivation_guard.py`、`meta/services/journey_service.py` |
| 业务流程实例（13 态 / 自审注释） | `meta/schemas/process_instance.yaml`、`meta/services/process_instance_service.py` |
| 流程实例子表 | `meta/schemas/journey.yaml`、`meta/schemas/journey_task.yaml` |
| 案例头/类型/动作/来源/阶段 | `meta/schemas/case.yaml`、`case_type.yaml`、`case_action.yaml`、`case_line.yaml`、`case_link.yaml`、`case_message.yaml`、`case_evidence.yaml` |
| 异常→案接缝与验证断言 | `docs/specs/spec-wms-task-exception-case-seam-2026-11-25.md`、`meta/tests/service/test_task_exception_case.py` |
| 服务台复用 case 内核 | `meta/services/helpdesk.py` |
| 审批接入 YAML 与派生 | `meta/core/approval_meta_loader.py`、`meta/schemas/*.yaml`（`approval:`） |
| 审批任务 / 策略解析 / 决策协议 | `meta/services/approval_task_service.py`、`document_approval_service.py`、`document_approval_gate.py`、`meta/core/decision_effect.py`、`meta/api/task_decision_api.py` |
| 审批 handler 静态映射 | `meta/services/approval_handlers.py`（提交 8 / 撤回 6） |
| 审批候选守卫 / 投影纪律 | `meta/tests/architecture/test_domain_rule_config_guards.py`（候选覆盖 + REGISTRY=18）、`meta/core/task_withdraw.py`、`meta/core/generic_action.py`、`meta/core/domain_rules.py`、`meta/schemas/sales_quotation.yaml` R-SQ-8 |
| 审批策略表迁移谱系 | `meta/migrations/v178__approval_rule_model.py`、`v278__task_engine_generic.py`、`v585__tenant_approval_policy_tables.py`、`v608__approval_condition_mode.py`、`v634` 测试 |
| 治理审批 | `meta/services/approval_service.py`、`meta/schemas/governance_approval_requests.yaml`、`governance_approval_decisions.yaml`、`meta/core/approval_policy_contract.py` |
| 自审登记表 | `meta/core/approval_meta_loader.py::APPROVAL_DECISION_REGISTRY`（18 项） |
| 案例过账与汇总源 | `meta/services/inventory_case_executor.py`（L17/L137）、`case_executors/case_service_grc.py`（L149-155）、`case_executors/delivery_discrepancy.py`、`meta/services/case_service.py`（L479-501 `_recompute_totals`/`_recompute_line_dispositioned`） |
| 事件：任务生命周期 / 通知 / 审计 / 跨应用 / SLA | `meta/schemas/task_event.yaml`、`task_worklog.yaml`、`change_event.yaml`、`audit_log.yaml`、`service_event.yaml`、`meta/core/event_outbox.py`（DDL L58-101）、`meta/core/event_names.py`、`meta/services/change_notification_service.py`（L552）、`meta/services/change_event_dispatcher.py`（L88/L1536）、`meta/services/notification_reconcile.py`（L144-150）、`meta/services/service_acceptance_service.py`、`meta/services/notification_task_bridge.py` |
| 投影单写者守卫范式 | `meta/tests/architecture/test_projection_write_owners.py`（表/列→服务白名单；AST 盲区已文档化） |
| 消息中心单一事实与 Task 桥接 | `docs/specs/spec-message-platform-change-event-2026-11-14.md` |
| 分层 / 域归属 / 任务轴 | `docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md` FR-004/FR-008、`meta/tests/layering_baseline.json`、`meta/tests/test_layering_contract.py` |
| 审批通用化 / 任务引擎 M5 | `docs/specs/spec-approval-workflow-2026-11-15.md` §8/§9 |
| 费控平台化 PF-02 | `docs/specs/tasks-platformization-from-expense-2026-12-18.md` |
| 对象分工裁决（task / warehouse_task / task_group / parent_task_id / workflow_run） | `docs/specs/research-wms-task-object-model-2026-11-23.md` §7.5 |
| 移动端 profile 驱动 | `docs/specs/spec-unified-task-mobile-execution-2026-12-04.md` |
| 对象结构实测（ID 策略/子类型 PK/状态机覆盖/多态引用/公共列/旁支任务） | `meta/schemas/*.yaml`、`meta/schemas/generated_schema.sql`、`meta/core/declaration_schema.py::KNOWN_KEYS`、`meta/core/declaration_consumers.py`、`meta/tests/architecture/test_task_derivation_guard.py`、§11.5 |
| 对象结构契约配置与门禁（§11） | `meta/config/ptom_governance.yaml`（`object_contract`）、`meta/tools/ptom_gate.py`（OC checks）、`meta/tests/architecture/test_object_contract_guard.py` |

---

## 附录 B：自审登记逐项分类（M1 输出基线）

> 现状来自 `meta/core/approval_meta_loader.py::APPROVAL_DECISION_REGISTRY`（18 项）。M1 需把「M1 处置」列落成注释/测试断言。

| 对象 | 现判定 | M1 处置 | 备注 |
|---|---|---|---|
| `benefit_enrollment` | custom_domain_approval | 保留自审 + 审批动作写 audit/领域事件 + 任务中心只读投影；后续评估接引擎 | 8 态状态机与资格校验强耦合 |
| `change_request` | custom_domain_approval | 保留自审 + 留痕；如属控制面变更则归治理审批命名，勿混用 | draft→submitted→approved/rejected→applied |
| `contract_revision` | custom_domain_approval | 保留自审 + 留痕 | 合同修订状态机 |
| `contract_version` | action_name_only | 保持（非审批动作） | submit 仅为待发布 |
| `customer_invoice` | action_name_only | 保持（非审批动作） | submit → submitted 供过账 |
| `engineering_change` | custom_domain_approval | 保留自审 + 留痕；YAML 已有 in_review 接入点 | 后续可评估接引擎 |
| `inspection_plan` | custom_domain_approval | 保留自审 + 留痕 | 检验方案版本状态机 |
| `inventory_count` | custom_domain_approval | 保留自审 + 留痕（审批与过账强耦合） | approve 后 post 差异调整 |
| `process_instance` | custom_domain_approval | 按 PTOM-06 二选一（外包或保留 + 留痕 + 投影） | 13 态状态机自审 |
| `rate_table` | custom_domain_approval | 保留自审 + 留痕 | approved 才参与取价 |
| `rebate_contract` | custom_domain_approval | 保留自审 + 留痕 | approval_required 为域内开关 |
| `supplier_form_response` | custom_domain_approval | 保留自审 + 留痕 | 供应商表单评估流程 |
| `supplier_response` | action_name_only | 保持 | 授标审批在 supplier_negotiation 抬头 |
| `task` | custom_domain_approval | 保持（任务状态机动作） | approve/reject 是任务流转动作 |
| `vendor_invoice` | action_name_only | 保持（非审批动作） | submit → submitted |
| `offer_revisions` | child_of_approval_header | 保持 | 审批挂 offer 抬头 |
| `time_entry` | external_sync_exempt | 保持（外部同步维护） | 需确认外部同步方写入 audit |

## 附录 C：task_worklogs 定位决策（M0 输出）

| 选项 | 内容 | 影响 | 默认建议 |
|---|---|---|---|
| A 保留 | 保持 `record_transition` 配对写入；补审计查询/导出消费点；文档称"任务执行审计配对账" | 无 schema 变更；多一份写放大 | **建议默认**，M2 再评估 |
| B 收敛 | 将 worklog 信息并入 `task_events.payload`（新增 entry_type/summary/detail 等），迁移后停写 task_worklogs | 需双写窗口 + 历史迁移；影响现有测试/读取 | 仅在 A 仍无消费时启动，需单独立项 |

## 附录 D：事件信封与弱引用差距清单（2026-12-25 实测，M2 登记基线）

| 事件表/流 | 现有实测字段（关键） | 目标口径差距 | 处理（M2） |
|---|---|---|---|
| `task_events` | `task_id, workflow_run_id, event_type, from_status, to_status, actor, actor_kind, reason, payload, doc_ref, line_refs, agent_session_id, trace_id, occurred_at` | 已具 actor/trace/occurred_at/payload；缺 `event_name`（用 event_type 映射）、`subject_type/subject_id(str)`（task_id+doc_ref 兼容） | 新写入 payload 带 subject；event_type 词表登记；保留 doc_ref 基线 |
| `task_worklogs` | `task_id, workflow_run_id, event_id, entry_type, actor, actor_kind, summary, detail, inputs_hash, outputs_hash, progress_pct, doc_ref, trace_id, occurred_at` | `event_id` 配对 + trace_id/occurred_at 已有；无 `doc_ref_type/doc_ref_id`，无 `subject_type/subject_id` | 跟随 PTOM-03 决策；新写入 payload 补 subject |
| `change_events` | `object_type, object_id(int), event_type, changed_fields, old_values, new_values, payload, channels, status(pending/processing/delivered/failed), status_entered_at, retry_count, created_at, delivered_at, retention_until, audit_log_id, origin_instance_code, delivery_latency_seconds` | 缺 `event_name/occurred_at/actor/trace_id/idempotency_key/subject_type/subject_id(str)`；有 `audit_log_id`；`status` 是 deliveries 物化投影；**无 `status_reason` 列**（聚合返回的 reason 不落库，仅对账/日志用） | 中继层 `publish_event` 边界统一映射并写入 payload；`audit_log_id` 关联审计；int `object_id` 保留基线只减不增 |
| `event_outbox` | `event_id, event_name, source_app, entity, entity_id(int), payload, status(pending/delivered/dead), attempts, last_error, transaction_id, created_at, delivered_at, dedupe_key(部分唯一), next_retry_at, dead_at` | 缺 `actor/occurred_at/trace_id/subject_type/subject_id(str)`；`entity_id` int（可空） | 新事件 payload 必含 subject/actor/trace；dedupe_key 必填（幂等）；补列另立 migration |
| `service_events` | `work_order_id(parent), subject_type, subject_id(str), event_type, outcome_reason_code, idempotency_key, dedupe_key, occurred_at, actor, payload, note` | 已近目标；缺 `trace_id`（可选）；`work_order_id` 为 parent 遗留 | 新写入以 subject_type/subject_id 为主路径；登记 5 个领域 writer 基线；`sales_order_schedules.accepted_qty/accepted_at/accepted_by/acceptance_evidence_ref` 只读投影守卫 |
| `audit_logs` | `log_category, log_level, object_type, object_id, parent_object_*, action, field_name, old_value, new_value, user_id/user_name, ip_address, user_agent, created_at, extra_data, trace_id, transaction_id, change_set_id, reason_code, status, status_entered_at, retry_count, error_message, agent_id/session/tool/reasoning` | 不套业务事件信封（审计专用）；缺 `subject_type/subject_id(str)` 但具有 `trace_id/transaction_id` 关联 | 不强制改；跨账关联用 trace_id/transaction_id；禁止当业务事件总线 |

## 附录 E：task_kind 分桶清单（M3 输出骨架）

| 桶 | 现状值（示例） | M3 处置建议 |
|---|---|---|
| 作业动作（WMS/MES/资产/服务/验收/采集） | `wms_*`、`production_operation`、`vas_operation`、`asset_operation`、`service_visit`、`acceptance`、`data_collection` | 保留；与 `task_kind_profile` 一一对应 |
| 门店动作 | `store_pick`、`store_pack`、`store_handover`、`pickup_verify`、`return_inspect`、`replenish`、`curbside_checkin` | 保留归属零售场景包；补 profile |
| 渠道异常/运营提醒 | `channel_*`（17 个）、`offline_conflict`、`store_short_pick`、`promise_recalc`、`pickup_slot_release`、`atp_calibrate` | 冻结新增；评估迁出为异常事件/消息或 `task_group` 分类；出迁移方案 |
| 绩效评估 | `SELF_EVAL`、`MANAGER_EVAL`、`PARTICIPANT_FEEDBACK`、`EMPLOYEE_ACK`、`APPROVAL` | 改名小写或 deprecated；评估下沉为绩效域任务类型 |
| 共享服务 | `service_review`、`quality_inspection`、`rectification` | 接 `task_kind_profile`；确认移动端开关 |

---

## 附录 F：本规格与既有 spec 的关系（防重复/防冲突）

| 既有 spec | 关系 |
|---|---|
| `spec-platform-layering-execution-kernel-2026-12-01` | 本规格承接 FR-004 白名单与 FR-008 作业内核；不重复分层定义，仅补对象边界与审批/事件收敛 |
| `spec-approval-workflow-2026-11-15` | 本规格不改审批协议/策略语义；补「多轨并存」的分类治理与登记守卫 |
| `spec-message-platform-change-event-2026-11-14` | 消息平台单一事实矩阵保持不变；本规格把 change_events 纳入事件五分账并定义统一信封 |
| `spec-domain-transaction-bo-ssot-2026-12-24`（DTBO） | DTBO 负责 BO 状态机/确认管线/审批 handler 派生；本规格复用其方向，不重复其规则编号 |
| `spec-unified-task-mobile-execution-2026-12-04` | 移动端 profile 驱动已由该规格负责；本规格只做 task_kind 词表治理与约束 |
| `research-task-exception-case-2026-11-24` / `spec-wms-task-exception-case-seam-2026-11-25` | 异常→案规则保持不变；本规格补 `workflow_key` 闭环与 case 通用边界守卫 |
| `tasks-platformization-from-expense-2026-12-18` | PF-02 是 M1 的主要执行来源；本规格不重复其任务卡，仅引用并补分类结论 |

---

## 附录 G：单一事实规范详细审视结论（2026-12-25，main `7f09f069`）

> 审视对象：本规格 §4 PTOM-01..12、§5 单一事实矩阵（26 行 → 修正后 31 行）及附件。
> 方法：逐行对照 schema / 迁移 / core / services / 守卫测试实测（只读）；结论分「成立 / 修正 / 补充 / 新增」。
> 总结论：**规则主体成立，无推翻性结论**；PTOM-02/05/08/09/10/12 共 **12 处事实精度需修正**（本文件已原地修正，逐项见 G.1），新增 **5 行矩阵（#27–#31）** 与 **G9 守卫**，确认 **10 类实现缺口** 进入 M0–M3。原引用 `meta/tests/test_approval_status_projection.py` 无源码（仅残留 pycache），已改为真实守卫位置并新增 G9。**第二轮仔细审视追加修正见附录 H（H1–H7）。**

### G.1 规则逐条审视

| 规则 | 判定 | 关键实测 / 已修正点 |
|---|---|---|
| PTOM-01 | 成立 | 分层守卫存在；`workflow_run` 无 status 列；`case` `generic_api_mode=read_only`；`case_evidence` 多态 |
| PTOM-02 | 修正+补强 | 守卫实际覆盖：`_kinds` 只扫 `execute/query` 首参字面量；`_task_table_writes` 扫 `insert` 常量 + `execute/executemany` 首参；wrapper/常量/`query` 外封装均漏；`journey_service` 经 `_tenant_scoped_execute(ds, SQL, params, TASK_TABLE)` 双绕过；`_LEGACY_TASK_DERIVATION` 6 文件豁免需入只减不增基线 |
| PTOM-03 | 成立 | 11 态/6 类型/配对写实测一致；补 `confirm/production_report/exception_report` 词表登记；`task_worklogs` 字段含 `event_id/trace_id/occurred_at/doc_ref`，services 无直接读写 |
| PTOM-04 | 成立 | 6 态、不存计数、执行人继承与 schema 一致；`group_type↔task_kind` 校验仍为缺口（M3） |
| PTOM-05 | **修正** | 发布校验真实入口 = `assert_definition` + `assert_trigger` + `_assert_actions_registered`（`workflow_store.py` L302-309），并非 `validate_definition`；已在 §0/PTOM-05/AC-07/附录 A 修正；校验能力本身较完整（含成环/跨块/输入模板） |
| PTOM-06 | 成立 | 两表无互引/互写；`process_instance` 13 态与 REGISTRY 登记一致；`journey_task.yaml` 注释 `blocking_flag` 与实际字段/service `is_blocking` 不一致（文档漂移，M3） |
| PTOM-07 | 成立 | step 五处落点复核无新增；无通用 step 表 |
| PTOM-08 | **修正** | ① `case_action` 来源分化：库存过账 `inventory_case_executor.py` L137 固定 `source_doc_type='case_action'`（EX-22 已断言），但 grc 补发 delivery 用 `source='case'/source_doc_type='case'/source_doc_id=case.id`（L149-155）、delivery_discrepancy 用原交付 `SOURCE_DELIVERY`；② `cases.total_qty/total_amount` 汇总源是 `case_lines.qty_affected/amount`，`case_lines.qty_dispositioned` 才是 executed disposition `case_actions`（`case_service.py` L479-501）；③ `workflow_key` 仅在 `case_kernel/config.py` L188/L268 解析，无运行消费 |
| PTOM-09 | **修正** | ① `approval_status` 是 BO 存储列只读缓存；写面多写手（`meta/services` 30 文件命中）：通用审批投影（`generic_action` target / `approval_flow` 回退 / `document_approval_gate`）+ 领域投影点（`transfer_order_service`、`rebate_settlement_service`、`expense_projection_service`、`sales_quotation_actions`/interceptor、`supplier_award_service` 等）；读面 30 文件命中，业务前置（`sales_quotation` R-SQ-8）、`domain_rules.py` 合法；禁作审批判定/权限替代（`task_withdraw.py` 不读）；写/读白名单须全量扫描基线并人工审核；② 真实候选守卫 = `test_domain_rule_config_guards.py::test_approval_decision_registry_covers_all_candidates`（REGISTRY=18 + 候选覆盖 + `NON_APPROVAL_DOMAIN_ACTIONS`），原 `test_approval_status_projection.py` 无源码；③ 策略表迁移谱系 v178+v278+v585+v608+v634 |
| PTOM-10 | **修正+补充** | ① `audit_logs` 是通用审计流水（field old/new + action/status + agent_* + trace/transaction/change_set），非仅字段级；② `change_events.status` 是投递聚合物化投影（`aggregate_event_status` → `update_event_status`，`notification_reconcile` 校验 `event_status_mismatch`），枚举 `pending/processing/delivered/failed`，字段为 `status/status_entered_at/retry_count/delivered_at`，**无 `status_reason` 列**（聚合返回 `(status, reason)`，reason 不落库）；③ `event_outbox` 实测 DDL 缺 actor/occurred_at/trace_id/subject(str)，`entity_id` int，已有 `dedupe_key` 部分唯一；④ `service_events` 5 个领域 writer，`sales_order_schedules.accepted_qty/accepted_at/accepted_by/acceptance_evidence_ref` 是 ServiceAcceptanceService 物化只读投影（`sales_order_guard_service` 以 `_SERVICE_ACCEPT_FIELDS` 守护只读）；⑤ `task_events` 直插共 3 服务 4 处：`work_execution_service` L2576/L3089、`production_reporting_service` L1371（`EVENT_TABLE` 常量）、`asset_task_service` L194（raw SQL `% EVENT_TABLE`） |
| PTOM-11 | 成立 | 51 值 vs 描述 43、5 大写、17 个 `channel_*` 复核一致（仅描述漂移需修） |
| PTOM-12 | **修正+补充** | G3 改为扩展既有守卫；G7 对齐库存/派生单据分化与 `cases.total_*` 直写；新增 G9 审批投影读写守卫；G2 增补 `service_events` writer 名单与 `accepted_*` 投影断言；G1 补 wrapper/常量/executemany 与 `_LEGACY_TASK_DERIVATION` 基线 |

### G.2 单一事实矩阵逐行审视（#1–#31）

| 行 | 判定 | 依据 / 修正点 |
|---|---|---|
| 1 | 成立（补充） | 无 `task_inbox` 表；`meta/core/task_query.py` 头部「只读派生不建表」，`task_inbox_api.py` 消费 |
| 2–4 | 成立 | `task_kind_profile`、1:1 子类型、`task_events` 实测一致 |
| 5 | 补充 | `task_worklogs` 含 `event_id/trace_id/occurred_at/doc_ref`，无 `doc_ref_type/id` |
| 6–9 | 成立 | workflow 定义/无状态 Run、process_instance 13 态、task_group 6 态不存计数、执行人继承 |
| 10–11 | 成立 | case 6 态（draft/open/in_progress/resolved/closed/cancelled）+ stage；来源与 case_link 规则一致 |
| 12 | **修正** | `cases.total_*` 源 = `case_lines`；`qty_dispositioned` 源 = executed case_actions；库存过账源 = inventory_case_executor（case_action）；派生单据不统一 |
| 13–14 | 成立 | 31 YAML approval；policies/steps 字段与唯一键实测一致 |
| 15 | **修正** | approval_status 读写两面性（业务前置可读、审批判定禁读）；需写者白名单 + 读面登记 |
| 16 | 成立 | 治理审批独立（quorum/plan_hash/过期/SoD） |
| 17 | **修正** | audit_logs 是通用审计流水（log_category 区分），不是纯字段级历史 |
| 18 | **修正** | change_events.status 是物化投影（dispatcher 唯一写 + reconcile 校验）+ `audit_log_id` 关联审计 |
| 19 | **修正** | event_outbox 实际 DDL 与统一信封差距明确（附录 D）；`entity_id` int；`dedupe_key` 部分唯一 |
| 20 | **修正** | service_events 多领域 writer；`work_order_id` 为 parent 遗留；`accepted_*` 物化投影 |
| 21–26 | 成立 | `event_names`/app.yaml 启动校验；case_types；work_definition；project_tasks；task_runs；本规格边界 |
| 27 | **新增** | 工作流校验/触发闸门（assert_definition/assert_trigger/动作注册）SSOT |
| 28 | **新增** | 审批投影读写纪律（写面白名单 + 读面登记）SSOT |
| 29 | **新增** | 案例派生单据来源分化（inventory/grc/delivery）SSOT |
| 30 | **新增** | 单据验收字段 `accepted_*` 投影（ServiceAcceptanceService 唯一写）SSOT |
| 31 | **新增** | 审批候选 REGISTRY 与 `NON_APPROVAL_DOMAIN_ACTIONS` 只减不增 SSOT |

### G.3 确认的缺口与实施批次

| 缺口 | 性质 | 批次 |
|---|---|---|
| G1 AST 漏 wrapper/常量表名/`executemany`；`journey_tasks` 双绕过；6 文件旧豁免 | 守卫缺口 | M0 |
| `approval_status` 投影无独立守卫（旧 test 源码缺失，仅 pycache） | 守卫缺口 | M0（G9） |
| `NON_APPROVAL_DOMAIN_ACTIONS` 无只减不增约束；REGISTRY=18 断言与 M1 分类联动 | 治理缺口 | M1 |
| `service_events` writer 无登记；`accepted_*` 投影无守卫 | 守卫缺口 | M2 |
| `change_events`/`event_outbox` 信封字段缺失清单未固化；弱引用 int 存量未建基线 | 契约缺口 | M2 |
| `case_type.workflow_key` 仅配置层解析，无运行消费 | 功能缺口（Q3 决策） | M2 |
| `journey_task.yaml` 注释 `blocking_flag` vs 字段 `is_blocking` | 文档漂移 | M3 |
| `task_group.group_type↔task_kind` 无校验 | 契约缺口 | M3 |
| `task_kind` 描述 43 vs 实际 51、5 大写、channel_* 混装 | 治理缺口 | M0（描述/计数）/M3（分桶迁移） |
| `task_events.EVENT_TYPES` 6 值 vs 服务实际 `confirm/production_report/exception_report/asset_confirm` | 词表缺口 | M0 |
| `task_events` 直插 4 处/3 服务（含常量表名/格式化 SQL 盲区） | 守卫/迁移缺口 | M2 |

### G.4 正向确认（未发现问题的关键项）

- `workflow_definition` 校验覆盖率高于原分析预期：边端点、`when` 值域、自环/重复、跨块合并、成环、输入模板引用均有 findings；publish 前强制三闸门（定义/触发器/动作注册），且测试较全（`test_workflow_definition_all.py`）。
- `workflow_runs` 确实无 status 列；`process_instance_service` 与 `workflow_engine` 互不引用（grep 无命中）。
- 案例：6 态 + 8 态 action；`_recompute_totals`/`_recompute_line_dispositioned` 只在 service 内重算；`inventory_case_executor` 固定 `case_action` 来源；EX-22 断言存在。
- 事件：`change_event_dispatcher.aggregate_event_status` 与 `notification_reconcile` 同源聚合规则；`event_outbox` 有 `dedupe_key` 部分唯一索引与死信字段；`event_names.validate_event_name` 在 outbox 路径已使用。
- 任务/派工/计划/后台作业/流程子表状态枚举与 §2.1 全部一致（task 11、task_group 6、case 6、case_action 8、task_exception 4、service_request 7、project_task 5、task_run 9、process_instance 13、journey_task 6）。

## 附录 H：第二轮仔细审视修正记录（2026-12-25）

> 本轮以代码/schema/DDL 实测为准，修正要点如下（正文与附录 D/G 已同步；无推翻性结论）：

| # | 项 | 实测 | 修正 |
|---|---|---|---|
| H1 | `change_events` 字段 | `change_event.yaml` 与 generated DDL 均**无 `status_reason`**；`status` 枚举 4 值（pending/processing/delivered/failed）；字段为 `status/status_entered_at/retry_count/delivered_at`；`aggregate_event_status` 返回 `(status, reason)`，reason 不落库；`update_event_status` 仅写 `status/delivered_at` | PTOM-10 规则/§5 #18/附录 A/D/G.1 去除 `status_reason`，改为实际字段与枚举 |
| H2 | `task_events` 直插面 | 共 3 服务 4 处：`work_execution_service` L2576(`confirm`)/L3089(`_append_event`→`exception_report`)、`production_reporting_service` L1371(`EVENT_TABLE`→`production_report`)、`asset_task_service` L194(raw SQL `% EVENT_TABLE`→`asset_confirm`)；后两处为现有 AST 守卫盲区 | §2.2 #6/#7、PTOM-10 规则 4、§10.2、G.1/G.3 更新为 4 处/3 服务并补 `asset_confirm` 词表 |
| H3 | `approval_status` 写/读面 | `meta/services` 30 文件命中；写点分布通用审批投影（`generic_action`/`approval_flow`/`document_approval_gate`）与领域投影（`transfer_order_service`、`rebate_settlement_service`、`expense_projection_service`、`sales_quotation_actions`/interceptor、`supplier_award_service` 等）；并非单一写面 | §2.2 #18、PTOM-09 规则 4、§10.2/§10.4、G.1 改为「全量扫描生成写/读白名单基线 + 人工逐条审核」，不得用 generic_action/R-SQ-8 占位 |
| H4 | `task_kind` 渠道值 | 精确 17 个 `channel_*`（非 18+） | PTOM-11 现状证据、附录 E/G.1 修正为 17 |
| H5 | `service_events` writer 区分 | 直写服务 5 文件：`work_order_service`、`shared_service_sla_service`、`service_acceptance_service`、`service_acceptance_facts`、`shared_service_common`；`sales_order_guard_service` 只读；`shared_service_task_service` 的 `open/accept/start/release/escalate/resolve/close` 走 `sla.write_event` 写 `service_events`，其 `task_events` 走 `record_task_event`（默认 `status_changed`） | 明确 task/service 两账 event_type 不可混用 |
| H6 | `accepted_*` 精确列 | `_SERVICE_ACCEPT_FIELDS = (accepted_qty, accepted_at, accepted_by, acceptance_evidence_ref)`；`service_acceptance_service` 按事件汇总重算（禁止 `+=`）；`sales_order_guard_service` 只读守护 | 附录 B/D、§5 #20、PTOM-10 规则 7 补全列名与重算口径 |
| H7 | 状态枚举复核 | task 11（含 skipped/dead）、task_group 6、task_exception 4、service_request 7、project_task 5、task_run 9、process_instance 13、journey_task 6、case 6、case_action 8 均与 §2.1 一致；31 个 `approval:` 对象、REGISTRY 18 项分类（custom 10/action_only 4/child 1/task 1/external 1）、v178/v278/v585/v608/v634 存在性复核通过 | 无改动（正向确认） |

**验证**：`python scripts/gen_specs_index.py --check` 通过；`git status --short` 仅本 spec 未跟踪文件（未改代码/schema/DB）。

## 附录 I：M0 执行记录与实测偏差（2026-12-25）

> 执行 §12.1（T0-01..T0-09）后回填的单一事实修正；未新增 schema YAML 键/生成物/DDL。

| # | 任务 | 落地结果 | 实测偏差/修正 |
|---|---|---|---|
| I1 | T0-01/T0-02 | 新增 `meta/config/ptom_governance.yaml`（PTOM+OC 22 条规则、45 个对象 archetype/id_strategy、event_ledgers/vocab、object_contract 等）与 `meta/config/ptom_baselines.yaml`（含审批字段） | 实际存量任务直插/判重扫描命中 **19 个文件**（旧测试仅列 6 个，且 `.format`/常量表名/部分 SQL 未覆盖）；原 5 条陈旧基线已移除，新增 14 个存量直插/判重文件基线（channel_*/member_*/omni_*/performance_task_sync 等，M2/M3 迁移时逐条核销） |
| I2 | T0-03 | 新增 `meta/tools/ptom_gate.py`（M0 实现 PTOM-01/02/03/05/06/07/10/11/12 + OC-01..08；OC-02/05/07/08 为 WARN report-only；PTOM-04/08/09 与 OC-09/10 未实现，显式 `--check` 返回 not_run，`--strict` 阻断） | PTOM-02 检测器同时支持 `insert('tasks')` / SQL `INSERT INTO tasks` / `origin_key` 判重；PTOM-10 支持模块常量表名（`EVENT_TABLE`）与 `%` 格式化 SQL（覆盖 production_reporting/asset_task 盲区） |
| I3 | T0-04 | `schema_lint.build_enum_truth` 同 enum_type 多迁移改累积合并；新增 `test_schema_lint_enum_truth.py` | **实测静态真源仅覆盖 task_kind 16/51 值**（35 值由运行期 SQL 追加，静态迁移解析未覆盖）→ PTOM-11 对 `schema - truth` gap 以 WARN 暴露、不阻断；M2 扩真源（§10.3 MD-2 增补） |
| I4 | T0-05/T0-06 | `task_event_schema.EVENT_TYPES` 扩为 10 值（+confirm/production_report/exception_report/asset_confirm）；`task_event.yaml`/`task.yaml` 描述修正；`sync_schema --check --against snapshot --tracked-only` 通过（仅提示 task_event.yaml 时间戳漂移） | PTOM-03 词表与 `event_vocab.task_event` 单源；无列/枚举值/DDL 变更 |
| I5 | T0-07/T0-08 | `test_task_derivation_guard.py` 的存量豁免迁移到 `ptom_baselines`（测试改调 `ptom_gate.run_gate(checks=['PTOM-02'])`，删除测试内旧 `_LEGACY_TASK_DERIVATION`/`_scan`）；`metadata_gate.GATE_STEPS` 新增 `ptom_gate`；`.pre-commit-config.yaml` 新增 `ptom-gate` hook | M0 `metadata_gate --steps ptom_gate --strict` 通过；WARN：task_kind truth gap 35、4 个派生字段待 M2 补 semantics.redundancy、production_task_output 待登记 pk_exception |
| I6 | T0-09 | 新增 `test_ptom_gate.py`（7 用例）、`test_object_contract_guard.py`（6 用例）、`test_schema_lint_enum_truth.py`（2 用例） | 分两次验证：① 其余 4 文件（含守卫改造/契约/枚举真源/既有治理）16 passed；② `test_ptom_gate.py` 加 `ALLOW_RAW_SQL` 头后 7 passed；合计 23 用例通过（S=0, F=0, E=0），未 commit |

**未闭环（进入下一批）**：T0-10 的用户侧复核/commit（本轮未提交）；`ssot_lint --fast` 现存无关失败（`org_relation_parity` 值 20 > 阈值 0，属其他域在途状态）；`gen_specs_index.py --check` 现存无关失败（DTBO spec 与 INDEX 第 9 行不一致，本 spec 未跟踪不参与索引）。

## 附录 J：M1 执行记录与偏差修正（2026-12-25）

> 执行 §12.2（T1-01..T1-08）后回填；M0 已提交 `521d099e`（含 rule_catalog/INDEX 同步与开发库 `position_hierarchy_edges` 回填 20 条以通过既有 ssot-lint hook）。

| # | 任务 | 落地结果 | 实测偏差/修正 |
|---|---|---|---|
| J1 | T1-01 | `ptom_governance.approval_waivers` 改为**单源引用** `domain_tx_bo_governance.yaml#approval.decision_exemptions`（只声明 valid_decisions/dispositions/hygiene_fields/non_approval_domain_actions），不复制 object 清单；`projection_fields.approval_status` 落读写基线 | 实测豁免清单已由并行 DTBO-07 迁移为 **18 项**（新增 `org_adjustment`→custom_domain_approval；原 `task` 也在 custom 类），旧 17 项镜像会漂移；现以 domain 配置为唯一事实，PTOM-09 校验来源/分类/卫生字段/过期/悬空 schema，避免 17/18 双份维护 |
| J2 | T1-01 | `approval_status` 全量扫描：26 个 services 引用（读面基线），18 个命中写模式（写面基线），落 `allowed_readers/allowed_writers` | PTOM-09 扫描 `meta/services`：未登记引用→`unregistered-reader`，写模式不在 allowed_writers→`unregistered-writer`（新增文件即红；基线只减不增）；治理审批 `approval_service` 也在基线中（独立控制面，不混业务审批语义） |
| J3 | T1-02 | `meta/schemas/case_action.yaml` 补 `states`（proposed/approval_pending/approved/rejected/executing/executed/failed/cancelled，initial/normal/terminal 分类）；移除 OC-04 `case_action missing-states` 基线 | `schema_lint` / `declaration_gate` / `sync_schema --check` 通过；`case_action.approval_task_id` 作为可选标准反查字段保留 |
| J4 | T1-03 | `process_instance.approval_mode: self_review_logged` + `approval_disposition` 声明（对应 decision_exemptions `custom_domain_approval`）；`state_contract.field_overrides` 已声明 `state/state_changed_at` | PTOM-09 校验 mode 合法性及 self_review_logged ↔ decision_exemptions 联动；PTOM-06 互不 import 守卫保持 |
| J5 | T1-04/T1-05/T1-07 | 核实 PF-02 现状：`approval_workflow_service` 已为薄适配器（内部委托 `DocumentApprovalResolver` + `ApprovalTaskService`），费控 `_create_approval_task/_close_approval_tasks` 仅领域适配包装、无经理直查/旧引擎判定；17+1 项分类已由 domain_tx_bo 配置逐项带 reason；审批 handler 已由 `approval_handlers_factory` 派生 | PTOM-09 增回归守卫：费控服务不得回退到 `ApprovalTaskService.create_task` 直调或旧自建路径；`approval_handlers` 静态映射不再增长（沿用既有 factory 测试） |
| J6 | T1-06/T1-08 | 新增 `meta/tests/architecture/test_approval_projection_guard.py`（6 用例：repo 通过/扫描器读写分类/未登记读/未登记写/非法 mode/单源防复制）；`ptom_gate` 实现 PTOM-09（IMPLEMENTED，移出 DEFERRED）；`metadata_gate`/pre-commit 检查集增补 `PTOM-09` | 验证：PTOM M0+09 全检查 PASS（WARN 仍为 truth gap 35 + 4 派生字段待 M2）；`test_ptom_gate.py + test_approval_projection_guard.py` 13 passed（F=0/E=0/S=0）。附带实测：`test_domain_rule_config_guards.py` 仍有 3 个**与本批无关**的既有失败（numbering 2 对象、taxonomy 2 行对象、field_policies 6 项，均属 expense/customer_credit/equipment_bom 等并行在途 schema）；未改这些文件 |
| J7 | 生成物同步 | `case_action.states` 触发 `meta/generated/rule_catalog.json` 与 state codes 生成物漂移，已按 hooks 指令用 `rule_catalog --write` / `sync_state_catalog --write-codes` 重放；`state_field_matrix` 检查一致 | 生成物改动非手工修改；无 DDL/新表/新 schema 键 |

**未闭环（进入 M2/M3）**：M1 的 PF-02 更彻底移除费控 wrapper 可随 M2 事件/血缘一起做；`PTOM-04/08/09` 中仅 09 已实现，04/08 留 M2；OC-09/OC-10 不单建检查（OC-09 由 PTOM-09 承接）；M2 仍需补 `semantics.redundancy`（4 个 WARN）、事件直插 4 处迁移、`case_type.workflow_key` 决策、任务血缘固定键。

## 附录 K：M2 子批执行记录（事件入口收口 + 派生字段声明，2026-12-25）

> M2 为多主题批次；本子批完成 T2-01/T2-03/T2-04/T2-06 及 T2-02 现状核对，剩余主题（PTOM-04/08 实现、事件信封中继 T2-09、案例 workflow_key 决策 T2-05、任务血缘 T2-07）留待后续子批，不阻塞本批可 revert 提交。

| # | 任务 | 落地结果 | 实测验证 |
|---|---|---|---|
| K1 | T2-01 | 新增 `meta/core/event_contract.py`：`validate_event_envelope(payload, event_name, required_fields)` 校验 8 字段统一信封、ISO `occurred_at`、`subject_id/trace_id` 字符串、event_name 格式与登记（`event_names.ALL_EVENTS` ∪ `apps/*/app.yaml#events.publish`）；新增单测 `meta/tests/unit/test_event_contract.py`（6 用例） | 6 passed |
| K2 | T2-03 | 迁移 `task_events` 全部 4 处服务直插到 `record_task_event`：`work_execution_service`（confirm L2576 / `_append_event` L3089，且原文件已导入单源函数）、`production_reporting_service` L1371、`asset_task_service` L194（raw `% EVENT_TABLE`） | PTOM-10 direct-insert 扫描归零；`ptom_baselines.yaml` `PTOM-10: []`（删除 3 条陈旧豁免，否则 BASELINE-STALE） |
| K3 | T2-04 | 新增 `meta/tests/architecture/test_event_write_entry_guard.py`：`scan_event_direct_writes` 对真实仓库 `task_events` 零直插；`event_ledgers.task_events` writers 仅 `meta/core/task_event_schema.py`、append_only/string_uuid/scan=true；`event_vocab.task_event` 与 `EVENT_TYPES` 集合一致；扫描器正反例（`ds.insert('task_events')` 命中、`record_task_event` 不命中） | 3 passed；G2 正反例通过 |
| K4 | T2-06 | `semantics.redundancy` 身份声明：`workflow_run.progress`（virtual，computed_from `run_progress`）、`task_group.progress`（stored/aggregate，`tasks` 按 `task_group_id` 比例，`sync_on_write`）、`case.total_qty/total_amount`（stored/aggregate，`case_lines` 按 `case_id` sum，`maintained_by case_service._recompute_totals`）；不改任何写入路径 | `ptom_gate --strict --check OC-04` PASS 且 4 条 WARN 清零；`schema_lint`/`sync_schema --check` 通过（零 DDL） |
| K5 | T2-02 现状核对 | `event_ledgers` 6 账（task_events/task_worklogs/change_events/service_events/audit_logs/event_outbox）均已声明 writers/append_only/envelope_mapping；`event_envelope.required_fields` 与 `event_contract.DEFAULT_REQUIRED_FIELDS` 一致；`event_vocab` task_event 已对齐 `EVENT_TYPES` | PTOM-10 PASS；service_events 5 writer 基线保留在配置，未改其写入 |
| K6 | 生成物同步 | schema semantics 变更触发 `rule_catalog.json` / `bo_capability_matrix.yaml` 重放（生成物不手改）；`state_field_matrix`、`state_codes` 检查一致 | M1 提交 `4aa6a98d`（13 files）已过全部 hooks |

**未闭环（进入 M2 后续/M3）**：PTOM-04 gate 部分与 PTOM-08 仍 DEFERRED；T2-05 `case_type.workflow_key` 维持 `declared_deprecated_pending_m2`；T2-07 tasks template 血缘固定键未落；T2-09 change_notification/outbox payload 信封映射未改；T2-10 全量启用待上述完成；T2-03 迁移未跑存量 work_execution/production_reporting/asset 全量测试（仅静态/新守卫测试通过）。已知仓库既有无关失败：`test_domain_rule_config_guards.py` 3 个用例（numbering 2 对象、taxonomy 2 行对象、field_policies 6 项，属 expense/customer_credit/equipment_bom 并行 schema 在途状态）。

## 附录 L：M2 收尾执行记录（PTOM-04/08 + 血缘/案例/信封中继 + 全量 strict，2026-12-25）

| # | 任务 | 落地结果 | 实测验证 |
|---|---|---|---|
| L1 | T2-05 | `case_type.workflow_key/workflow_version` 决策为 **deprecated**（零 DDL：保留列声明，字段标 `deprecated: true / deprecated_since / deprecated_message`，去除「自动建任务」悬空描述）；`ptom_governance.case_workflow_binding.case_type.workflow_key: deprecated` | PTOM-08/OC-07 PASS；`sync_schema --check`/`schema_lint` 通过 |
| L2 | T2-07 | `meta/core/child_task.py::ensure_task` 新增 `template_id / template_version / workflow_node_id` 参数，经 `_merge_task_lineage` 合并进 `tasks.inputs` 固定键（不覆盖已有同名键、不改列）；`lineage_contract.case_type_workflow: deprecated`；OC-07 增加固定键/child_task 写入/闭环态 ERROR 校验 | 新增 `meta/tests/unit/test_child_task_lineage.py`（3 用例）全过；OC-07 PASS |
| L3 | T2-08 | `process_instance` 自审模式边界固化：服务不 import `workflow_engine`、不建审批任务、不直写 `tasks`/`task_events`（PTOM-06 + 新增架构断言）；审批模式配置沿用 M1 `self_review_logged` | 新增 `test_process_instance_service_keeps_approval_boundary` 通过；PTOM-06 PASS。注：`meta/tests/service/process/test_process_instance_service.py` 全 8 用例失败为**既有无关问题**（`tenant_sql_rewriter` 对 INSERT 追加 `WHERE tenant_id = ?` 语法错误，属并行在途改动，本批未触碰该服务/重写器） |
| L4 | T2-09 | `event_contract.attach_envelope()` 统一信封映射落到两个发布边界：`change_notification_service.publish_event`（`event_name/occurred_at/actor/subject_type/subject_id/trace_id/idempotency_key` 写入 payload，不覆盖已有键、不改 `change_events` 老列；`created_at` 与 `occurred_at` 同值）与 `event_outbox.enqueue_event`（同信封写入 outbox payload，trace_id 取自 `trace_service.get_trace_id()`，无上下文留空） | `test_event_contract.py` 7 用例全过（含 `attach_envelope` 不覆盖/不改原对象） |
| L5 | T2-10 | `ptom_gate` 实现 PTOM-04（task_group 6 态/无派生计数/`group_type` 枚举与 `group_kind_matrix` 一致/描述不提及未入枚举值/服务不越界写 tasks/事件/库存）与 PTOM-08（过账来源 `case_action` + `case_action:<id>`、grc 派生来源 `case`、delivery 保留原交付来源、`cases.total_*` 仅 `case_service` 写、`workflow_key` 闭环+deprecated 标记）；OC-09/OC-10 作为 PTOM-09/PTOM-10 的**别名包装**（不重复逻辑，MD-17）；`DEFERRED_BATCH` 清空，`IMPLEMENTED` = 全部 22 条检查 | `python -m meta.tools.ptom_gate --strict`（不传 --check，全量 22 条）**OK**；仅剩 2 条 WARN（PTOM-11 truth gap 35、OC-02 production_task_output pk_exception）；`metadata_gate`/pre-commit 检查集增补 `PTOM-04,PTOM-08,OC-07` |
| L6 | 生成物/文档 | `task_group.group_type` 描述去除 `service_dispatch` 漂移；schema 变更触发 `rule_catalog.json` 与 `bo_capability_matrix.yaml` 重放；`gen_state_field_matrix`/`sync_state_catalog` 一致 | `test_ptom_object_boundary_guard.py`（6 用例）+ `test_ptom_gate.py`（更新全量 strict 用例）+ `test_event_write_entry_guard.py` + `test_approval_projection_guard.py` 共 22 passed |

**M2 未闭环（进入 M3）**：`PTOM-11` task_kind 静态真源覆盖 35 值缺口、`OC-02` `production_task_output` pk_exception 登记；`task_group ↔ task_kind` 的 `allowed_group_types` 运行期 hard check 与 `location` seed 归一化（T3-02）；`test_event_outbox_poc4.py` 9 个用例 setup 失败为既有无关问题（`FakeResponse.get_data` 夹具缺失，本批未改该测试/夹具）。

## 附录 M：M3 可零 DDL 部分执行记录 + 全量 strict 启用（2026-12-25）

| # | 任务 | 落地结果 | 实测验证 |
|---|---|---|---|
| M1 | T3-01 | `ptom_governance.task_kind_policy.buckets` 落 5 桶（operation 14 / store 7 / channel_alert 22 / performance 5 / shared_service 3，共 51 值互斥覆盖）；`frozen_buckets: [channel_alert, performance]`；`uppercase_disposition: deprecated_and_rename_planned_migration`；PTOM-11 消费校验：桶并集= schema 枚举、值互斥、`channel_*` 17 值必属 channel_alert、大写存量必属 performance、frozen_buckets 引用有效 | PTOM-11 PASS；新增桶覆盖测试通过。枚举改名/迁移（v61x）按规格单独立项，未在本批改种子/DDL |
| M2 | T3-02 | `task_kind_profile` 增 `GROUP_TYPE_ALIASES={'location':'warehouse_order'}`、`parse_allowed_group_types`（读时归一）、`assert_group_type_allowed`（hard check，`GROUP_TYPE_NOT_ALLOWED`）；`child_task.ensure_task` 新增 `group_type` 参数在校验 `doc_ref_type` 后执行；`group_kind_matrix.legacy_aliases: {location: warehouse_order}`；PTOM-04 扫 `meta/migrations` 的 `allowed_group_types` 种子值必须 ⊆ group_types ∪ legacy_aliases | 新增 `test_task_kind_group_type_check.py` 5 用例通过；PTOM-04 PASS。存量调用方未强制传 `group_type`（需迁移窗口），`service_dispatch` 仍待 M3 枚举决策 |
| M3 | T3-03 | `journey_task.yaml` 头注释 `blocking_flag` → `is_blocking`（清空并删除 PTOM-07 基线，死豁免清零）；`work_order_operation.seq` 名称/描述/筛选项/语义统一为「工序序号」；`task_template.step_number` 保持「主干节点编号」 | PTOM-07 PASS；`schema_lint`/`sync_schema --check` 通过 |
| M4 | T3-05 | `objects.production_task_output` 登记 `pk_exception: true` + 理由（报工明细行多对一任务，自增 id 为行主键），`asset_task` 原 `pk_exception: true` 保留为永久例外；两者不引入 DDL | OC-02 最后 1 条 WARN 清零；PTOM/OC 全量仅剩 PTOM-11 truth gap WARN |
| M5 | T3-07 | `metadata_gate` 与 `.pre-commit-config.yaml` 的 ptom_gate 检查集改为全量 22 条（PTOM-01..12 + OC-01..10，OC-09/OC-10 为别名）；`ptom_gate --strict` 全量通过 | `python -m meta.tools.ptom_gate --strict` OK（22/22 PASS，仅 1 WARN）；`test_ptom_object_boundary_guard.py`（9 用例）+ `test_ptom_gate.py` + `test_child_task_lineage.py` 22 passed；`test_task_kind_group_type_check.py` 5 passed |
| M6 | 生成物 | `work_order_operation.yaml` 描述变更触发 `rule_catalog.json`/`bo_capability_matrix.yaml` 重放（生成物不手改） | declaration/schema_lint/sync_schema/state_field_matrix/state_codes 均通过 |

**M3 未闭环（需单独立项/迁移窗口）**：task_kind 大写值改名/渠道异常迁出（data migration v61x，owner/评审/回滚）；`task_group_type` 补 `service_dispatch` 枚举与 `task_group_service` 创建路径强制传 `group_type`；T3-04 `journey_task/background_tasks` 表级收敛（`project_task` 已按 P3 归 `plan_node` + 停写，见附录 Q；当前 `journey_task` 保持 `readonly_until_migration`、`background_tasks` 已 retire）；T3-05 `asset_tasks` 主键对齐若改走 migration 另立项（现为永久 `pk_exception`）。

## 附录 N：PTOM-11 真源收口（schema_lint 扩展 + 枚举对齐，2026-12-25）

| # | 事项 | 落地结果 | 实测验证 |
|---|---|---|---|
| N1 | 静态真源缺口 | `schema_lint.build_enum_truth` 扩展：除 `*ENUM*` 常量外，识别 `TASK_KIND` 命名的种子/全集常量（`NEW_TASK_KINDS` / `TASK_KIND_SEED_VALUES` / `ALL_TASK_KINDS` 等，字符串或 `(code,label)` 元组首元素），并入 `enum_values(task_kind)` 真源；仅对非 ENUM 名分支生效，避免把 `TASK_KIND_ENUMS` 的 type_id 误当码值 | `test_schema_lint_enum_truth.py` 2 passed；PTOM-11 静态真源覆盖 51/51 |
| N2 | 真源发现的漂移 | 迁移 v609 已运行期追加 `after_sale_deadline` / `after_sale_arbitration` 到 `enum_values(task_kind)`，但 `task.yaml` 枚举与生成的 CHECK 未对齐；本批补齐两值（含 label/color）并纳入 `task_kind_policy.buckets.channel_alert`；`sync_schema --generate` 重放 `generated_schema.sql`（仅 `tasks.task_kind` CHECK 增 2 值，无新列/新表） | `sync_schema --check` 通过；`ptom_gate --strict` 22/22 PASS 且 **0 WARN**（PTOM-11 WARN 清零） |
| N3 | 生成物/测试 | `rule_catalog.json`（total=1912）、`bo_capability_matrix.yaml` 重放；新增桶测试仍断言 5 桶互斥覆盖 | `test_ptom_gate.py + test_ptom_object_boundary_guard.py + test_schema_lint_enum_truth.py` 17 passed |

## 附录 O：M2/M3 残余零 DDL 项收口（2026-12-25）

| # | 任务 | 落地结果 | 实测验证 |
|---|---|---|---|
| O1 | T2-06 补全 | `case_line.semantics.redundancy.qty_dispositioned`（stored aggregate：`case_actions` 按 `case_line_id` 汇总 `status='executed'` 的 qty，`maintained_by case_service._recompute_line_dispositioned`，`sync_on_write`）；`sales_order_schedule.semantics.redundancy`：`accepted_qty`（`service_events` payload.schedule_id 汇总 payload.qty，`event_type='accept' AND payload.kind='customer_acceptance'`）、`accepted_at`（latest）、`accepted_by`（stored），`maintained_by ServiceAcceptanceService` | 生成物同步；`schema_lint`/`sync_schema --check` 通过；边界测试断言 redundancy 声明 |
| O2 | T3-03 补全 | 术语 lint 入 PTOM-07：`meta/schemas/*.yaml` 出现 `step_terms.step_no_banned` 禁用词「步骤号」即 ERROR；修正 3 处引用选择器标签：`time_entry.yaml`、`receipt_line.yaml`、`inventory_issue_line.yaml` 的 `seq` 列 `label: 步骤号` → `工序序号` | PTOM-07 PASS；`test_step_terms_description_banned_word_absent` 通过 |
| O3 | T3-02 补全 | `TaskGroupService.assert_task_kind_allowed(group_id, task_kind)`（读 group_type 后校验）；`child_task.ensure_task` 在未显式传 `group_type` 但行含 `group_id` 时按 `task_groups.group_type` 自动校验（缺表/异常跳过）；`group_kind_matrix.service_dispatch` 决策落 `not_added_no_migration`（owner/reason），PTOM-04 校验决策闭环、缺失 owner、声明 added 需入 group_types | 新增 `TaskGroupService.assert_task_kind_allowed` 用例通过；PTOM-04 PASS |
| O4 | T3-04 补全 | OC-08 由 WARN 升级为 ERROR：`legacy_aux_tasks` 每项必须含 `role/legacy_target/owner/expires_on`，`role` 限 `legacy_aux_task/job_execution_record`，`legacy_target` 限 `readonly_until_migration/retire/merge_into_task/deprecate/no_fsm_record`，`expires_on` 必须为未过期 ISO 日期，`task_run` 固定 `no_fsm_record` | OC-08 全量 strict PASS；新增反例测试（缺 owner + 非法 legacy_target）通过 |
| O5 | T3-05 补全 | `objects.asset_task.pk_exception_reason` 补决议理由（`id + task_id` 存量主键与 `warehouse_tasks/production_tasks` 的 `PK=task_id` 不同；T3-05 评审为永久例外，对齐 migration 另立项）；`production_task_output` 已在前批登记理由 | OC-02 PASS，无 WARN |
| O6 | 验证/生成物 | 生成物 `rule_catalog.json`（total=1997）、`bo_capability_matrix.yaml`、`state_field_matrix` 重放；`ptom_gate --strict` 全量 22/22 PASS 且 0 WARN；`test_task_group_service.py + test_child_task.py + test_task_kind_group_type_check.py + test_child_task_lineage.py` 41 passed；`test_ptom_object_boundary_guard.py` 11 passed | 结果如上 |

**剩余（需 migration/独立评审，本轮不做）**：`task_kind` 大写值改名/渠道异常迁出 data migration v61x；T3-04 三张 legacy 旁支表（`project_task/journey_task/background_tasks`）的表级收敛/删除 migration；T3-05 `asset_tasks` 主键对齐 migration（若推翻永久例外）；`service_dispatch` 若未来补枚举需 migration。

## 附录 P：§13 迁移方案执行记录（2026-12-25）

| # | 任务 | 落地结果 | 实测验证 |
|---|---|---|---|
| P1 | MM-01 S1 schema/config/代码 | `task.yaml` 5 个大写枚举改名（`performance_self_eval / performance_manager_eval / performance_participant_feedback / performance_ack / performance_approval`）；`ptom_governance.task_kind_policy.uppercase_legacy: []`、`buckets.performance` 改新名、`uppercase_disposition: renamed_in_v61x`、新增 `legacy_renamed` 映射供 PTOM-11 识别历史迁移旧值；`performance_task_sync.py` 常量改新值（`performance_service` 等状态机大写值属 review status，未动）；`sync_schema --generate` 重放 `tasks.task_kind CHECK` | `ptom_gate --strict` 22/22 PASS；`schema_lint`/`sync_schema --check` 通过；`test_performance_flow.py` 6 passed |
| P2 | MM-01 S2 迁移 + S3 测试 | 新增 `meta/migrations/v693__task_kind_cleanup.py`：`migrate()` 先放宽 CHECK 为旧∪新 → `BEGIN IMMEDIATE` 同步改名 `enum_values`/`task_kind_profiles.kind`/`tasks.task_kind`/`tasks.origin_key`（仅 `performance_review`）→ 收口 CHECK 为 53 新值；`verify()` 四类断言；`rollback()`/`downgrade` 反向恢复与旧 CHECK；`migrate_pg(data_source)` + `requires_tables()/prerequisites()` 满足迁移策略；新增 `meta/tests/migrations/test_v693_task_kind_cleanup.py`（3 用例：改名全数据面+verify、幂等重放、rollback 恢复） | `metadata_gate --steps migration_policy,migration_lint` OK；`test_v693_task_kind_cleanup.py` 3 passed |
| P3 | MM-02 P1 零 DDL 防护 | `legacy_aux_tasks` 补 `writers` 白名单（project_task→stock_segment_service；journey_task→journey_service；background_tasks→[]；task_run→[]）；OC-08 新增 `_scan_legacy_aux_writers` 写入扫描（raw SQL INSERT/UPDATE/DELETE + `.insert/update/delete('table')`），白名单外新写者 ERROR；`background_tasks.legacy_target: retire` | 新增边界测试 2 用例通过；`ptom_gate --strict` OC-08 PASS |
| P4 | MM-02 P2 `background_tasks` 退役 | `deletion_service._schedule_async_delete` 移除对不存在表的 `INSERT INTO background_tasks`，统一走同步级联删除（保留方法签名与日志） | 边界测试断言 `deletion_service.py` 不含 `INSERT INTO background_tasks`；壳内其他服务无该表引用 |
| P5 | MM-03/MM-04 | 维持 `asset_tasks` 永久 `pk_exception` + reason（附录 O）；`service_dispatch` 维持 `not_added_no_migration`（无 DDL）；本批不改 | PTOM-04/OC-02 PASS |
| P6 | 生成物/测试 | 重放 `generated_schema.sql`、`rule_catalog.json`、`bo_capability_matrix.yaml`；`gen_state_field_matrix`/`sync_state_catalog` 一致 | `test_ptom_object_boundary_guard.py` 13 passed；`test_v693_task_kind_cleanup.py` 3 passed；`test_performance_flow.py` 6 passed |

**未闭环（P3 其余项）**：`project_tasks` 收敛已于 2026-12-25 按附录 Q 执行（归 `plan_node` + 停写隐式建根任务，零 DDL，读方无需改造）；`journey_tasks` 与入离职流程并轨、渠道 17+5 值迁出告警模块的实现方案已细化至 §14（MM-05/MM-06），待评审后实施。历史数据库执行 v693 需先备份并跑 `verify()`（本地测试库已由迁移测试覆盖，未对开发库直接执行）。

## 附录 Q：P3 `project_tasks` 收敛执行记录（2026-12-25）

**复核结论（先于改动）**

| 选项 | 结论 | 依据 |
|---|---|---|
| 合并进 `tasks`（uuid）/ 建只读视图回填 | **否决** | `spec-project-type-object-model-research-2026-10-31.md` Q3「`project_task` 独立成表，不与任务域 `tasks` 合并」；本规格 FR-004 与反模式 #24「计划层只产需求，禁止直接生成 `tasks`」；`project_task_id INTEGER` 被 `inventory_*`/`demand_allocation`/`expense_claim_*`/`customer_invoice_line`/`delivery_line` 等 12+ 表外键引用，`tasks.id` 为 uuid string，替换即全链路主键改造。 |
| 保留为计划层对象 + 停写隐式写入 | **采纳** | `project_tasks` 有合法 schema（5 态）、菜单/BO 入口与稳定 int 引用；唯一旁支问题是 `stock_segment_service.ensure_root_task` 以隐式 raw SQL 自动建 `ROOT` 任务（且 `ensure_root_task` 标志可由调用方 payload 传入）。 |

**落地内容**

| # | 事项 | 落地结果 | 实测验证 |
|---|---|---|---|
| Q1 | 停写隐式建根任务 | `stock_segment_service.resolve_segment` 移除 `ctx['ensure_root_task']` 自动建任务分支；删除 `ensure_root_task()`（raw SQL `INSERT INTO project_tasks`）；项目段缺 `project_task_id` 时统一抛 `INV_SEGMENT_PARTNER_MISMATCH`「项目归属必须落到具体任务」；`platform_baseline.json` 移除 `raw_sql\|stock_segment_service\|ensure_root_task`（只减不增） | `test_inventory_segment_posting.py` 8 passed；`test_inventory_inv2_invariants.py` 2 passed |
| Q2 | 归 `plan_node`、移出旁支任务 | `ptom_governance.archetypes` 新增 `plan_node`（`auto_int/state_required/closure`）；`objects.project_task.archetype: plan_node`（不再 `legacy_aux_task`/`legacy_target`）；`legacy_aux_tasks` 移出 `project_task`（保留 `journey_task/background_tasks/task_run`）；`task_table_legacy` 移除 `project_tasks`；`ptom_gate.ARCHETYPES` 增 `plan_node` | `ptom_gate --strict` 22/22 PASS |
| Q3 | 停写回归门禁 | OC-08 继续扫描 `meta/services/**/*.py`：出现对 `project_tasks` 的 `INSERT/UPDATE/DELETE`/ORM 写 → ERROR（引导走 BO 写入入口或显式引用已有任务） | 新增 `test_oc08_rejects_service_direct_write_to_plan_project_tasks`；`test_ptom_object_boundary_guard.py` 14 passed |
| Q4 | 不迁移、不改读方 | 读方（`purchase_order_guard_service`/`labor_service`/`work_order_service`/`stock_segment_service`）继续读 `project_tasks`；`project_task_id` 外键与 id 语义保持不变；零 DDL、无 migration | 上述 4 服务未改动；inv2 D5/I10 文档同步为「不自动建根任务」 |
| Q5 | 文档同步 | inv2 `spec.md` D5 / §4.1、`tasks.md` C1 / I10 更新为不自动建根任务；本规格 §11.1/11.2/11.3/11.4、§13.2 P3、§12 未闭环、附录 P 同步 | — |

**未闭环/边界**：`project_tasks` 的普通业务写入仍走 BO 通用入口（非本批范围）；若未来要合并 `project_tasks` 与 `tasks`，须先推翻 Q3 并完成 12+ 表 `project_task_id` 主键类型迁移（单独立项）。

## 附录 R：S4 读侧切换执行记录与 24 值 profile 初值固化（2026-12-26）

### R.1 读侧切换（唯一读入口 = `AlertEventReadModel`）

| # | 读方 | 原实现 | 现实现 | 实测 |
|---|---|---|---|---|
| R1 | `omni_read_model_service._task_exceptions` | `tasks` + `type='exception' OR task_kind LIKE 'channel%'` | `AlertEventReadModel.worklist(..., include_payload=True)`；payload 兼容 `legacy_inputs`（v695 回填结构），来源 `source='alert_event'`，保留 `task_id/code/error_code/task_kind/priority` 兼容键并新增 `alert_event_id/label/severity/occurrences/reopen_count/last_seen_at`；队列不再扫描 `tasks` | `test_omni_read_model_service.py` 2 passed |
| R2 | `omni_kpi_service._inventory_accuracy` / `_oversell_negative_atp_alerts` | `tasks.task_kind IN (atp_calibrate,stocktake_calibrate,inventory_calibration)` / `tasks.task_kind='offline_conflict' AND status!='done'` | `atp_calibrate` 经 `summary_by_type` 折 `total/open_count`（闭环 = total − open_count）；`offline_conflict` 计 `open_count`（open+acknowledged）；非告警类 `stocktake_calibrate/inventory_calibration` 仍读 `tasks`；`sources` 增 `alert_events.alert_type/status` | `test_omni_read_model_views.py` 5 passed |
| R3 | `omni_store_fulfillment_service.workspace` | `STORE_TASK_KINDS` 混 6 个告警值；`open_tasks` 读全部 `tasks` | 拆分 `STORE_TASK_KINDS`(7 作业类) + `STORE_ALERT_TYPES`(6 告警类)；`tasks` 计数限 `task_kind IN STORE_TASK_KINDS`；告警经 `worklist({'alert_type': STORE_ALERT_TYPES, 'status': [open, acknowledged]})` 按 payload `location_id/fulfillment_line_id` 过滤；返回新增 `alert_types`、`counts.open_alerts`，`open_tasks = tasks + alerts` | `test_omni_pickup_service.py` 6 passed |
| R4 | `AlertEventReadModel.worklist` | `label = alert_type` 占位（注释「标签元数据派生在 S4 接入」） | 新增 `meta/core/alert_type_profile.alert_type_meta()/alert_type_label()`：label 由 `alert_event.yaml` enum_values 派生，未知/空值回退原码，服务层无硬编码中文；`filters` 值为序列时按 `IN` 语义；新增 `include_payload=False` 可选附带解析后 payload；`reopen_count` 保持暴露 | `test_alert_event_service.py` 25 passed |
| R5 | 前端 `src/` | 扫描 24 个告警类字面量 0 命中（无硬编码标签/颜色） | 无需改造；后续工作台直接消费 `worklist` 的 `label/severity/status/reopen_count` | grep 0 命中 |

### R.2 新增门禁（`meta/tests/service/alert/test_alert_metadata_guard.py`）

| 门禁 | 用例 | 断言 |
|---|---|---|
| 读模型白名单 ⊆ schema | `test_read_model_whitelist_subset_of_schema_fields` | `FILTER_FIELDS`/`ORDER_FIELDS` ⊆ `alert_event` schema 字段；`_OUTPUT_FIELDS` ⊆ schema ∪ `{label, action_required, assignee_role}` 且含 `label`/`reopen_count` |
| 标签来自枚举元数据 | `test_alert_type_label_comes_from_enum_metadata` | 24 个 `ALERT_TYPE_CODES` 的 label = `alert_event.yaml` enum label 且 ≠ 原码；未知回退原码 |
| 禁前缀查询 | `test_no_task_kind_prefix_query_guard` | AST 扫描 `meta/services` + `meta/api` 非 docstring 字符串常量，禁止 `LIKE 'channel%'`；0 命中 |
| 非法过滤/排序抛错 | `test_alert_event_service.py::test_worklist_whitelist_filter_rejected` | `AlertEventError('INVALID_FILTER')` |
| `IN` 过滤 / payload / reopen_count | `test_alert_event_service.py::test_worklist_filter_list_in_semantics_and_payload` / `test_worklist_exposes_reopen_count` | 列表值 `IN`、`include_payload` 开关、resolve 后 reopen `reopen_count=1` |

### R.3 24 值 `alert_type_profiles` 初值固化说明

- 初值来源：v694 由旧 `task.yaml` enum label/color + 现有 `task_kind_profiles` 24 行搬迁；`severity/action_required/assignee_role/task_priority` 按 §14.2.2 建议表固化（`action_required=true` 全部 24 值，`severity` 分 major/minor，`assignee_role` 按渠道/门店/售后域），后续调整只改 profile 数据不改 schema。
- 遗留风险：① 写者未显式传 `biz_type/biz_id` 时读侧回退 payload 解析（含 `legacy_inputs`），S5 可要求写者补齐；② `legacy_task_projection` 仅兼容 1 个版本，S5 后旧投影清理由下版本评审；③ `open_tasks` 含告警计数属读侧合并口径，若下游需要区分请读 `counts.open_alerts`。

## 附录 S：S5 枚举退场执行记录（2026-12-26）

### S.1 改动清单

| # | 对象 | 改动 | 验证 |
|---|---|---|---|
| S1 | `meta/schemas/task.yaml` | `task_kind.enum_values` 删 24 告警值（53 → 29）；description 注明告警已迁 `alert_event.alert_type` | `schema_lint` 全绿；`generated_schema.sql` / `generated_schema_pg.sql` 重放（仅 tasks CHECK 行 diff） |
| S2 | `meta/config/ptom_governance.yaml` | 移除 `channel_prefix` / `channel_alert` 桶；`frozen_buckets` → `[performance]`；桶合计 29 值 | `test_task_kind_buckets_cover_schema_enum_exactly` |
| S3 | `meta/tools/ptom_gate.py` PTOM-11 | 移除 `channel_prefix` 检查；新增 `alert_type` 枚举真值校验（`alert_event.yaml` ↔ `ALERT_TYPE_SEEDS` 静态真源，缺/多即 ERROR）；新增与 `task_kind` 交集守卫（24 值不得回填）；新增 `_scan_retired_task_kind_writers` | `ptom_gate --strict` 0 issue；`test_services_never_write_retired_task_kind_to_tasks` 0 命中 + 正反样例 |
| S4 | `meta/tools/schema_lint.py` | `build_enum_truth` 支持 `RETIRED_TASK_KIND*` 退役扣除（返回 `retired` 段）与 `ALERT_TYPE_SEEDS` 真源（`types.alert_type`） | `test_alert_type_and_task_kind_static_truth`（alert_type 24 / task_kind 29 + 5 历史大写由 `legacy_renamed` 抵消） |
| S5 | `meta/migrations/v696__task_kind_channel_alert_retire.py` | 断言 `tasks` 无 24 值冲突行（否则中止并打印计数）→ CHECK 先放宽 53 值并集再收口 29 保留值 → 删 `enum_values(task_kind)` 24 行 + `task_kind_profiles` 24 行；含 verify / rollback / migrate_pg / 幂等 | `test_v696_task_kind_channel_alert_retire.py` 7 passed |
| S6 | 守卫测试 | `test_alert_metadata_guard.py` 由「24 值 ⊆ task_kind」改为互斥（29 值）+ 静态真源断言；`test_omni_ssot_guard.py` v588 种子 6 值退役断言 | 4 文件 62 passed |

### S.2 验收

- `python -m meta.tools.ptom_gate --strict`：PASS
- `python -m meta.tools.schema_lint`：PASS
- `python -m meta.tools.sync_schema --check --against snapshot --tracked-only` / `declaration_gate` / `metadata_gate --steps migration_policy,migration_lint`：PASS
- `python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium`：PASS（high 0 / medium 0）
- 测试：test_v696 7 passed；alert_metadata_guard + ptom_object_boundary_guard + omni_ssot_guard + task_kind_governance 62 passed。

### S.3 遗留

- 存量 `tasks` 只读投影行：v696 对 `tasks.task_kind IN (24 值)` 冲突行采「中止 + 计数」策略（§14.2.3 S5 ①），不物理删行；投影清理留待下版本评审（§15.7.1）。
- `meta/schemas/pg_reference_seed.json` 为历史参考快照，不随 S5 重放。

## 附录 T：终态核对与 §16.5 复审遗留闭环（2026-12-26）

### T.1 批次收尾一览

| 批次 | 结论 | 证据 |
|---|---|---|
| M0（T0-01..T0-10） | 已提交 `521d099e` | 附录 I |
| M1（T1-01..T1-08） | 已提交 `4aa6a98d` | 附录 J |
| M2（T2-01..T2-10） | 已落地（事件入口/派生声明/血缘/案例/信封中继/全量 strict） | 附录 K/L/O |
| M3（T3-01..T3-07） | 已落地；大写值改名见 `v693`，24 渠道值退役见 `v696` | 附录 M/N/P |
| J0–J5（MM-05 D1） | 已落地；`JOURNEY_TEMPLATES`/`JOURNEY_TYPES` 常量已删并由守卫断言 | §15.6 状态行；`test_journey_metadata_guard.py` |
| S1–S5（MM-06 路线 X） | 已提交 `08b18e74`/`fe54dba6`/`28c44a8d`/`d0ecc8d3`/`48dba009`/`ef7a22d7` | 附录 R/S |

### T.2 §16.5 复审遗留处置

| # | 遗留项 | 处置结果 | 证据 |
|---|---|---|---|
| 1 | `guard_registry.GuardContext` 注入 → `blocking_tasks_clear` 位置 | 落**守卫层**：`meta/core/journey_guards.py::blocking_tasks_clear` 注册守卫（复用 `journey_service.open_blocking_tasks`），`journey.yaml` 两条 `completed` 转换声明 `guards: [blocking_tasks_clear]`；流程终态前由 `journey_bridge.preflight_process_state` 统一前置校验 | `meta/core/journey_guards.py`；`meta/schemas/journey.yaml`；`test_journey_metadata_guard.py` |
| 2 | 权限/动作码命名以实际生成结果为准 | `alert_event.yaml` `transitions:` 声明动作权限码（如 `alert_event:acknowledge`）；`gen_capability_matrix` 生成物已含 `alert_event` 动作，`Capability matrix drift` hook 通过 | `meta/schemas/alert_event.yaml`；`meta/generated/bo_capability_matrix.yaml` |
| 3 | `audit_logger` 服务层直写接入方式 | 落**显式调用**：`alert_event_service._write_audit` 统一走 `meta.core.audit_service.write_business_audit`，覆盖 create/aggregate/reopen/transition，写审计失败不阻断告警管道 | `meta/services/alert_event_service.py` L107-120（调用点 L251/272/309/386） |

### T.3 遗留项回归验证（2026-12-26）

- `T2-03` 当时未跑的存量迁移服务回归集补跑：`test_work_execution_service.py` + `test_work_execution_d_series.py` + `test_mes_execution_followup.py` + `test_wms_task_confirm_api.py` → **165 passed / 0 failed / 0 error / 0 skipped**（119s）。
- `python -m meta.tools.ptom_gate --strict`：22/22 PASS，0 WARN。
- 提交钩子 `ef7a22d7` 全量通过（Schema drift / Migration policy / PTOM gate / Specs index / Test asset lint 等）。

### T.4 明确延后 / 不在本规格范围

- ~~存量 `tasks` 24 值只读投影行清理~~ → **已完成（2026-12-26，见附录 U / v697）**：dev 库只读诊断 24 值 tasks 行 = 0，v696 收口 CHECK 后不可再生；收尾实际清理对象为 `alert_events.legacy_task_id` 回链列与读模型回链字段。
- 明确延后项：flapping 抑制、告警→incident/SLA 升级、通知编排配置化、多级流程审批（§16.4；必要性分析结论：现有通知规则/SLA/审批链能力可复用，暂不新增表与字段）。
- 需单独立项的 migration：`asset_tasks` 主键对齐（现为永久 `pk_exception`，`asset_task_id` 全仓零引用，维持例外）、`project_tasks` 与 `tasks` 合并（须先推翻附录 Q 结论）。
- 仓内与本规格无关的既有失败/在途状态（如 `ssot_lint --fast` 其它域项）不属本规格收尾范围。

### T.5 终态对账补遗（2026-12-26 二次核查）

| # | 项 | 处置 |
|---|---|---|
| 1 | 附录 C 选项 A 承诺的 worklog「审计/导出消费点」此前未落地 | **已补**：`meta/core/task_event_schema.py` 新增只读 `list_task_worklogs` / `task_duration_from_worklogs`；API `/api/v1/tasks/<id>/worklogs`（可见性同 events，fail-closed）；任务详情响应附 `worklog_summary`（claim→done 时长派生） |
| 2 | AC-13「治理审批无业务域调用」守卫此前未落 | **已补**：PTOM-09 新增 `governance_approval_imports` 校验（`ptom_gate._scan_governance_approval_imports` + 白名单 `allowed_importers`，现登记 `change_control_service.py` 控制面豁免）；业务域直接 import 审批引擎 → ERROR |
| 3 | AC-19 `case_kernel/config.py` 对 `workflow_key` 的解析-only 现状 | **说明**（非缺口）：Q3 决策 deprecated 后 schema 字段声明保留（零 DDL 兼容），解析-only 属「配置读入但无运行期消费」的既定终态；PTOM-08 已闭环校验 `case_type.workflow_key: deprecated`，无悬空声明，不需改代码 |

## 附录 V：二次核查补丁（2026-12-26）

### V.1 worklog 只读消费点（附录 C 选项 A 收尾）

| # | 改动 | 说明 |
|---|---|---|
| V1 | `meta/core/task_event_schema.py` 新增 `list_task_worklogs(data_source, task_id, *, limit=200)` 与 `task_duration_from_worklogs(data_source, task_id)` | append-only 账只读查询（升序 / limit≤500 / ValueError 防御）；detail JSON 解析；时长派生按 `idx_task_worklogs_task` 注释口径（first→last，秒 3 位）；无记录 count=0 |
| V2 | `meta/api/task_inbox_api.py` 新增 `GET /api/v1/tasks/<task_id>/worklogs`（`task_worklogs_service`，可见性闸门同 events：先 `_visible_or_404` 再查询）；`task_detail_service` 响应附 `worklog_summary` | 不泄露任务存在性；limit 非法 → 400 |
| V3 | `meta/tests/service/task/test_task_event_schema_all.py` 新增 `TestWorklogReadConsumer`（4 用例） | 配对+独立 worklog 混合读取与事件回链 / limit 截断与参数校验与其他任务隔离 / 时长派生 / 空任务 count=0 |

### V.2 AC-13 治理审批 import 守卫（M1 承诺收尾）

| # | 改动 | 说明 |
|---|---|---|
| V4 | `meta/tools/ptom_gate.py` 新增 `_GOVERNANCE_APPROVAL_IMPORT_RE` + `_scan_governance_approval_imports(root)`；`_check_ptom09` 末尾新增校验块 | 扫描 `meta/services/*.py` 直接 `from/import meta.services.approval_service`；未登记白名单 → ERROR（field=`forbidden-approval-import`，fix_hint 指向适配器路径）；`allowed_importers` 空声明本身 → ERROR |
| V5 | `meta/config/ptom_governance.yaml` 新增 `governance_approval_imports.allowed_importers: [change_control_service.py]` | 变更控制 = 控制面（CR 审批调度本体），书面豁免；白名单只减不增 |
| V6 | `meta/tests/architecture/test_approval_projection_guard.py` 新增 3 用例 | repo 全量无违规 / 扫描器正反例（豁免注释与适配器 import 不误报）/ 白名单清空即报违规（守卫生效） |

### V.3 验收

- `test_task_event_schema_all.py`（含新增 4 用例）+ `test_approval_projection_guard.py`（含新增 3 用例）全绿。
- `ptom_gate --strict` PASS（0 违规，change_control 白名单生效）。

## 附录 U：S5 投影清理收尾 —— v697（2026-12-26）

### U.1 现状判定（只读诊断）

- dev 库 `tasks.task_kind IN (24 值)` 行数 = **0**（`mode=ro` 只读查询，24 值取自 `v696.RETIRED_TASK_KIND_VALUES`）；v696 迁移完成后 `tasks.task_kind` CHECK 收口为 29 保留值，24 值行不可再生。
- 读侧已全部切至 `AlertEventReadModel`；残留的兼容债是 `alert_events.legacy_task_id` 列及读模型/omni 列表对它的读取（§15.7.1「1 个版本后清理」）。

### U.2 改动清单

| # | 改动 | 说明 |
|---|---|---|
| U1 | `meta/schemas/alert_event.yaml` 删除 `legacy_task_id` 字段；重放 `generated_schema.sql` / `generated_schema_pg.sql` | DDL 仅少 `legacy_task_id VARCHAR(200)` 一行 |
| U2 | `meta/services/alert_event_read_model.py`：`FILTER_FIELDS` / `_OUTPUT_FIELDS` / SELECT 移除 `legacy_task_id`；`meta/services/omni_read_model_service.py` 告警工作项 `task_id` 改取 `alert_key` | 不再以回链列作为查询维度/输出字段 |
| U3 | 新增 `meta/migrations/v697__retire_alert_event_legacy_task_id.py` | `requires_tables=['alert_events']`、`prerequisites=['v696__task_kind_channel_alert_retire']`；先把 `(alert_key, legacy_task_id, tenant_id)` 回链映射导出到 DB 同目录 `legacy_alert_task_link_archive.json`（仅存在回链行时写入，`[ALLOW_DESTRUCTIVE]` 标注）→ `ALTER TABLE alert_events DROP COLUMN legacy_task_id`；幂等（列不存在 `[SKIP]`）；`rollback` 重新加列并按快照回填；`verify` 断言列不存在、archive 结构合法、tasks 无 24 值投影行；`migrate_pg` 走 PG shim（`DROP COLUMN IF EXISTS`） |
| U4 | 测试 `meta/tests/migrations/test_v697_retire_alert_event_legacy_task_id.py`（9 用例）+ `meta/core/db_backends.py` `SQLITE_ONLY_TESTS` / `PG_SQLITE_ONLY_TEST_REASONS` 登记 + `test_alert_metadata_guard.py` 增 schema/读模型无 `legacy_task_id` 断言 | 覆盖归档/删除/幂等/无回链不写快照/回滚回填/内存 `migrate_conn`/verify 失败路径/损坏快照/缺库/常量一致 |

### U.3 验收（2026-12-26）

- 新增/迁移/告警套件：`test_v697` + `test_v694` + `test_v695` + `test_v696` + `test_alert_metadata_guard` + `test_alert_event_service` → **58 passed / 0 failed**。
- omni/边界守卫：`test_omni_read_model_service` + `test_omni_read_model_views` + `test_omni_ssot_guard` + `test_ptom_object_boundary_guard` → **55 passed / 0 failed**。
- 门禁：`sync_schema --check --against snapshot --tracked-only`、`declaration_gate`、`schema_lint`、`ptom_gate --strict`、`migration_lint`（0 FAIL / 27 WARN 存量）、`lint_tests --changed --sqlite-patterns --fail-on medium` 全部通过。

### U.4 说明

- 历史迁移 v694/v695 不改：v694 建表仍含 `legacy_task_id`，v695 回填并 verify 该列；v697 在其后执行归档并删列，全链 `v694 → v695 → v696 → v697` 顺序验证通过（各迁移 verify 在自身执行后立即调用）。
- 既有环境若 `alert_events` 有回填行，回链映射会落入 DB 目录的 `legacy_alert_task_link_archive.json` 审计快照；dev 库当前尚未应用 v694+，首次应用后无历史投影行、不会生成快照文件。
- 生成物联动：删除 schema 字段后已用 `python -m meta.tools.rule_catalog --write` 重放 `meta/generated/rule_catalog.json`（total=2017，digest=302c5561b18b）。
