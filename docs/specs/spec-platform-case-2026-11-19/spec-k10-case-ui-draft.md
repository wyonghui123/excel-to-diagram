# K10 — Case 内核 UI 方案 v2（头部产品对标 + 平台化审视）

> 状态：草案 v2（待审批，未开工）
> 依据：`spec.md`、`tasks.md` K8/K9、`spec-k9-service-case-draft.md`
> v2 变更：补充 Oracle Fusion / ServiceNow / SAP QM 对标；把 v1 的 Case 专属组件
> （`CaseIntakeDialog` / `CaseTasksPanel` / `CaseRelationsPanel`）**收回为平台通用能力**，
> 页面差异全部下沉到 YAML。
> 约束：不新增表 / 列 / 权限码；写面只经 BO Action；不为单个对象新增 Vue 壳。

---

## 0. 结论摘要

1. **头部产品的共性**：单据页 = 头部上下文 + 动作条 + 阶段/工作流 + 「受影响对象 / 关联对象 /
   任务与审批 / 历史」四类分区；任务与审批是一等公民（Fusion 质量动作、Remediation Plan 任务面板、
   SAP QM 通知任务页签、ServiceNow Playbook/活动流）。
2. **我们的短板不在「少一个 Case 页面」**，而在平台缺三类通用分区能力：
   **关联任务**、**多态对象关系**、**后端动作可用性**。
3. **v2 方案**：先补平台通用能力，再用 YAML 把 Case 组合出来。
   - 通用动作可用性：`available_actions`（后端算，前端渲染）
   - 通用任务分区：`customFetcher: related_tasks`
   - 通用关系分区：`customFetcher: object_relations`
   - 通用快速建单：`list.actions.dialog: form` + `dialog_fields`
   - 审批权限/上下文：`approval.approve_permission / context_object`
4. **零 Case 专属 Vue 组件**。Case 只贡献 YAML 声明与一个领域策略模块
   （`case_action_policy.py`，只做「这个动作当前能不能点」）。
5. 权限沿用 v316 已播种的 `case:*`（已核对 `case:approve_action` 存在），不新增权限码。

---

## 1. 头部产品对标

### 1.1 Oracle Fusion Cloud — Quality Issue / Quality Action

Fusion 把「问题」和「措施」拆成两个一等对象：Quality Issue（问题）与 Quality Action（措施，
如 CAPA / 供应商纠正 / 审核发现）。关键 UI 事实：

- 问题/措施详情页签固定为：**General Information / Affected Objects / Related Objects /
  Attachments / Comments / Workflow / Similar Issues / Security / History**。
- **先快建后补全**：Create 只填 Organization / Severity / Source；Affected Objects
  在创建后再补（可从剪贴板拖入）。
- **Actions > Create Quality Action**：自动把措施挂到问题下，并**复制附件与受影响对象**。
- **Workflow** 页签承载审批/路由，不在单据页直接做审批决策。
- Risk Management 的 **Remediation Plan** 是「计划头 + Remediation Tasks 面板」：
  任务有名称/优先级/开始/到期/Progress(On Target)/Status(Active)，任务有独立编辑页；
  问题状态为 Open / In Remediation / On Hold / Closed。

对我们的映射：

| Fusion | 我们 |
|---|---|
| Quality Issue | `case` |
| Quality Action | `case_action`（已是子对象，有独立详情） |
| Affected Objects | `case_lines`（受影响行） |
| Related Objects | `case_links` + `cases.source_*` + 执行结果 |
| Workflow | `tasks`（审批）+ TaskCenter 单决策入口 |
| Remediation Tasks | TaskCenter 任务（`doc_ref=case_action`），P1 |
| On Hold | `holds`（已有 `case_hold_bridge`） |
| Similar Issues | 开案去重（已有 dedupe）+ 相似案例（P2） |
| History | `audit_log` 时间线（P1） |

### 1.2 ServiceNow — Case / Playbook

- 前台 Case 页四块：**action bar / 联系人上下文 / activity stream / contextual side panel**。
- Playbook 用**横向阶段**组织工作，阶段内挂活动（activity），不是把所有按钮堆在头部。
- 活动流（activity stream）是默认可见的沟通与审计面，可折叠/展开。

对我们的映射：动作条 + 阶段步进 + 「历史/活动」分区（P1），阶段内动作按 `stage` 过滤。

### 1.3 SAP S/4HANA — Quality Notification

- 通知单有 **Action Box（后续动作）** 与 **Tasks 页签**：动作可落成任务（catalog type 2），
  也可只记活动；任务有负责人/期限/状态。
- 强调「动作—任务—单据」三层关系，而不是单一状态机。

对我们的映射：`case_action`（动作）→ TaskCenter task（任务）→ 执行生成单据
（`external_ref` / `case_links`）三层要在 UI 上同时可见。

### 1.4 对标结论（要补的 UI 能力）

| 能力 | Fusion | ServiceNow | SAP QM | 我们的处置 |
|---|---|---|---|---|
| 头部上下文 + 动作条 | ✅ | ✅ | ✅ | 通用 `detail.actions` + `available_actions` |
| 阶段步进 | Workflow | Playbook stages | 状态+动作箱 | P1 通用 `stage_indicator` |
| 受影响对象 | Affected Objects | Related | 对象/批次 | `case_line` 子表 + 添加行动作 |
| 关联对象 | Related Objects | Related | 关联单据 | 通用 `object_relations` |
| 任务与审批 | Workflow + Remediation Tasks | Tasks/Approvals | Tasks 页签 | 通用 `related_tasks` |
| 活动/历史 | History | Activity stream | 长文本/状态历史 | P1 通用 `activity_timeline` |
| 先快建后补全 | ✅ | ✅ | ✅ | 通用 `dialog_fields` 快建 |
| 相似问题 | Similar Issues | Similar incidents | — | P2 |

---

## 2. 平台化审视（关键）

### 2.1 判定原则

1. **能声明就不写组件**：分区顺序、字段、列、动作、分组全部进 `ui_view_config`。
2. **能通用就不写对象专属**：任务聚合、多态关系、动作可用性对所有 BO 都成立。
3. **组件只认配置，不认 `object_type`**：组件内禁止 `if (objectType === 'case')`。
4. **业务判定只在一个地方**：动作「能不能点」由后端领域策略算，前端不复制规则。
5. **单一事实**：来源在 `cases.source_*`、关联在 `case_links`、审批在 `tasks`、
   汇总在服务层；UI 只读投影，不二次存储。

### 2.2 能力分层

| 层 | 内容 | 归属 | 是否新增 |
|---|---|---|---|
| L1 元数据 | `detail.actions` / `detail.tabs` / `facets` / `list.actions` / `form.sections` | 各对象 YAML | 只改 `case.yaml`、`case_action.yaml` |
| L2 通用组件 | DetailPage 动作条、通用入参弹窗、`RelatedTasksSection`、`ObjectRelationsSection` | `src/components/common` | 新增 2 个通用组件 |
| L3 通用服务 | 动作可用性、任务聚合、关系解析、链接解析 | `meta/services` | 新增 4 个通用模块 |
| L4 领域策略 | Case 的状态/类型/审批对动作可用性的影响 | `case_action_policy.py` | 新增 1 个领域模块 |
| L5 专属组件 | 无 | — | **0 个** |

### 2.3 对 v1 方案的修正

| v1 做法 | 问题 | v2 修正 |
|---|---|---|
| `CaseIntakeDialog.vue` | 一个对象一个弹窗，其他单据无法复用 | `list.actions.dialog: form` + `dialog_fields` 通用快建 |
| `CaseTasksPanel.vue` + `/bo/case/<id>/tasks` | 组件与接口都硬编码 case | `related_tasks` 通用分区 + `GET /bo/<type>/<id>/related-tasks` |
| `CaseRelationsPanel.vue` + `/bo/case/<id>/relations` | 同上；多态关系是平台问题 | `object_relations` 通用分区 + `relation_config` 声明 |
| YAML 重复写 `permission` | 权限码写错会静默不显示（双段式陷阱） | 权限只在后端算，`available_actions` 下发 |
| 审批权限新增 `case_action:approve` | 新增权限码、与领域不一致 | `approval.approve_permission` 数据驱动 |
| 开案后不能补行/链接 | 与 Fusion「先快建后补全」冲突 | P0 提供 `case.add_line / add_link` 动作（通用入参弹窗） |

---

## 3. 现状盘点与缺口

| 能力 | 现状 | 证据 |
|---|---|---|
| 列表动作 | 无 | `meta/schemas/case.yaml#L694-L730` |
| 详情动作 | 无 `detail.actions` | `case.yaml#L754-L769` |
| 动作清单接口 | 只返回状态机动作 | `meta/api/manage_api.py#list_actions` |
| 动作可用性 | 前端只有 `permission` + `visible_when` 字段条件 | `DetailPage.vue#L788-L813` |
| 入参弹窗 | 只支持标量文本 | `DetailPage.vue#L1837-L1868` |
| 列表动作 | 支持 toolbar/row、`dialog: form`、`enabled_when` | `MetaResourcePage.vue#L224-L260` |
| 任务查询 | 单值 `doc_ref_type + doc_ref_id` | `taskService.js#L497-L504` |
| 审批权限 | 前端硬编码 `${docRefType}:approve` | `TaskDetailDrawer.vue#L447-L465` |
| 多态链接 | 通用子表裸露 `object_id` | `case.yaml#L788-L795` |
| 动作负责人 | `case_actions` 无 `owner_user_id` | `generated_schema.sql#case_actions` |
| hold | 只做挂起/释放，无 UI | `case_hold_bridge.py` |

优先级：

| # | 缺口 | 优先级 | 处置 |
|---|---|---|---|
| G1 | 详情无动作区 | P0 | 通用 `available_actions` + `detail.actions` |
| G2 | 无开案入口 | P0 | 通用快建 `dialog_fields` |
| G3 | 审批不可审批 | P0 | `approve_permission` |
| G4 | 无任务聚合 | P0 | `related_tasks` |
| G5 | 多态关系不可读 | P0 | `object_relations` |
| G6 | 开案后不能补行/链接 | P0 | `case.add_line / add_link` |
| G7 | 执行结果无跳转 | P0 | 关系分组 `execution` |
| G8 | hold/超期不可见 | P0 hold / P1 超期 | 关系分区顶部告警 |
| G9 | 整改无任务载体 | P1 | 动作→task（决策 D3） |
| G10 | 来源对象看不到案例 | P1 | 反向 `related_cases` |
| G11 | 阶段/history 无统一表达 | P1 | `stage_indicator` / `activity_timeline` |
| G12 | 相似案例/配置校验 | P2 | 相似推荐、保存前 lint |

---

## 4. 目标信息架构

### 4.1 列表

- 顶部动作：`开案`（通用快建）、`导出`。
- 筛选：`owner_user_id`、`liability_party_type`（P1：due 范围、超期、挂起）。
- 行点击抽屉；多选保留。

### 4.2 详情（对标 Fusion 页签）

```
头部：case_no · 类型 · 严重度 · status · 阶段步进(P1) · 责任人 · due(超期红) · 挂起徽标
动作条：推进阶段 / 提出处置 / 解决 / 关闭 / 重开 / 取消   ← available_actions 过滤
Tab 1 概览：通用字段 + 描述 + 根因/围堵摘要
Tab 2 受影响对象：case_line 表 + 「添加行」
Tab 3 处置动作：case_action 表 + 行内「执行 / 取消 / 审批状态」
Tab 4 任务与审批：related_tasks（审批 + 整改 + 头任务，按类型/状态过滤）
Tab 5 关联对象：来源 / 关联单据 / 执行结果 / 父子案例 / 挂起告警
Tab 6 历史：audit + 审批事件时间线（P1）
Tab 7 时限与闭环：due / resolved / closed / 验证 / 证据
```

### 4.3 动作矩阵

**案例头**

| 动作 | 注册 id | 可用条件（后端） |
|---|---|---|
| 推进阶段 | `case.change_stage` | open/in_progress；目标阶段 ∈ `stages` 且只前进 |
| 提出处置 | `case.propose_action` | open/in_progress；`allowed_action_codes` 非空 |
| 解决 | `case.resolve` | open/in_progress |
| 关闭 | `case.close` | resolved；需验证时已验证 |
| 重开 | `case.reopen` | resolved/closed |
| 取消 | `case.cancel` | draft/open/in_progress |
| 添加行 | `case.add_line`（新增） | 非终态 |
| 添加关联 | `case.add_link`（新增） | 非终态 |

**处置动作行**

| 动作 | 注册 id | 可用条件 |
|---|---|---|
| 执行 | `case.execute_action` | approved + `case:execute_action` |
| 取消 | `case.cancel_action` | proposed/approved |
| 查看审批 | 跳转 | `approval_task_id` 非空 |

> 通过/驳回只在 TaskCenter（D-AP-16 单一决策入口），单据侧不提供。

---

## 5. 通用能力契约

### 5.1 C1 动作可用性（平台）

**声明**：任何对象的 `detail.actions[]` 只写外观：

```yaml
detail:
  actions:
    - { id: change_stage, label: 推进阶段, action: case.change_stage, icon: right }
    - { id: propose_action, label: 提出处置, action: case.propose_action }
```

**接口**：详情读取时在记录上注入

```json
"available_actions": {
  "case.change_stage": {
    "enabled": true, "reason": null,
    "input_fields": [
      { "field": "stage", "label": "目标阶段", "widget": "select", "required": true,
        "options": [{ "value": "containment", "label": "围堵" }] }
    ]
  },
  "case.close": { "enabled": false, "reason": "存在未验证的纠正措施" }
}
```

**实现**：

- `meta/services/ui_action_availability.py`（新，通用）：
  `describe_available_actions(ds, object_type, record, actor)`；
  默认规则 = 权限 + `enabled`；领域通过 `register_availability(object_type, fn)` 追加规则。
- `meta/services/case_action_policy.py`（新，领域）：注册 case 规则与 `input_fields` 选项
  （阶段、动作码、案例行、原因码）。
- `bo_api` 单对象读取路由：对象 YAML 含业务动作时注入；无声明则零影响。
- 前端 `DetailPage`：`available_actions[a.action].enabled === false` 隐藏；`input_fields`
  优先取后端（含 options）；弹窗支持 `select / number / date / textarea / search_help`。
- 权限只在后端判定，YAML 不再写 `permission`（规避权限码静默失效）。

### 5.2 C2 关联任务分区 `related_tasks`（平台）

**声明**：

```yaml
- id: tasks
  label: 任务与审批
  type: association
  customFetcher: related_tasks
  tasks_config:
    child_doc_ref_types: [case_action]   # 头任务 + 这些子对象的任务
```

**接口**：`GET /api/v2/bo/<object_type>/<int:obj_id>/related-tasks?type=&status=&page=`

- 直接：`tasks.doc_ref_type=<object_type>` 且 `doc_ref_id=<id>`；
- 子对象：`doc_ref_type IN config.child_doc_ref_types` 且 `doc_ref_id IN` 子对象 id；
- 返回：`id/code/title/type/status/executor_type/assignee/due_at/is_overdue/pause/
  doc_ref_type/doc_ref_id/approve_permission/context_object`。
- `doc_ref_type` 必须是注册表中的对象；子对象 id 通过 `case.yaml` 的父子关系查询，不接受前端传 SQL。

**组件**：`src/components/common/RelatedTasksSection.vue`（新，通用）。

### 5.3 C3 多态关系分区 `object_relations`（平台）

**声明**（配置即唯一事实）：

```yaml
- id: relations
  label: 关联对象
  type: association
  customFetcher: object_relations
  relation_config:
    source:   { type_field: source_object_type, id_field: source_object_id, doc_no_field: source_doc_no }
    links:    { object: case_link, foreign_key: case_id }
    execution:{ via: case_actions, ref_field: external_ref, match: case_links.object_id }
    parent:   { field: parent_case_id, object: case }
    children: { object: case, foreign_key: parent_case_id, limit: 5 }
    holds:    { object_types: [case], child_object: case_line, child_foreign_key: case_id }
```

**接口**：`GET /api/v2/bo/<object_type>/<int:obj_id>/relations`

- 后端从该对象 YAML 的 facet 读取 `relation_config`，只允许注册表中的对象类型；
- 通用解析：`meta/services/object_ref_resolver.py` → `{label, display_name, exists}`；
- 返回分组：`source / links / execution / parent / children / holds`；
- 前端不拼路径：用 `resolveDetailPath(object_type, object_id)` 生成跳转。

**组件**：`src/components/common/ObjectRelationsSection.vue`（新，通用）；
分组标题、顺序、是否显示由 YAML 决定，组件零业务分支。

### 5.4 C4 快速建单（平台）

`MetaResourcePage` 的 `dialog: 'form'` 增加 `dialog_fields` 子集：

```yaml
list:
  actions:
    - id: open_case
      label: 开案
      position: toolbar
      type: primary
      dialog: form
      dialog_fields: [case_type_code, title, description, severity, detected_at,
                      source_object_type, source_object_id, reason_code,
                      liability_party_type, owner_user_id, org_id]
      http: { method: post, url: /api/v2/action/case.open }
      refresh: true
```

对应 Fusion「先快建后补全」：行/链接在创建后用 `case.add_line / case.add_link` 补。
`dialog_fields` 缺省 = 全部 `form.sections` 字段，存量页面零影响。

### 5.5 C5 审批权限与上下文（平台）

```yaml
# case_action.yaml
approval:
  id_key: case_action_id
  decision_actions: { approve: case.approve_action, reject: case.reject_action }
  approve_permission: case:approve_action
  context_object: { object_type: case, id_field: case_id }
```

- `ApprovalTaskService.create_task` 把这两项写入 `tasks.meta`；
- `task_api` 透出；
- `TaskDetailDrawer`：`approvePermission = task.approve_permission || `${docRefType}:approve``；
  有 `context_object` 时显示「查看案例」。
- 不改 `doc_ref_type`（决策派发依赖 `case_action` 主键）。

### 5.6 C6/P1 阶段步进与活动时间线（平台）

```yaml
- id: stage
  type: stage_indicator
  stages_source: case_types.stages
  current_field: stage
- id: history
  type: activity_timeline
  sources: [audit_log, task_events]
```

组件 `StageIndicator.vue` / `ActivityTimeline.vue`，任何对象可声明；P1 实现。

---

## 6. 与 Task 的关系（最终口径）

| 任务 | doc_ref | 产生 | UI |
|---|---|---|---|
| 审批任务 | `case_action` | `propose_action` + `approval_required` | 任务与审批 tab + TaskCenter「待我审核」 |
| 整改任务 | `case_action` | P1：批准后按 `executor_key` 生成（D3） | 任务与审批 tab + TaskCenter「我的待办」 |
| 头任务 | `case` | 详情「新建任务」（P1） | 任务与审批 tab + TaskCenter |

- 任务抽屉主链接：`context_object` → 案例；次链接：`case_action` 详情。
- `case_action` 详情补齐 `detail` 配置（动作 / 审批 / 执行 / 所属案例），避免裸字段页。
- 任务 tab 复用通用 `related_tasks`，不写 Case 专属组件。

---

## 7. 与业务对象的关系（最终口径）

1. **来源**：`source_object_type/id` 卡片，失效时显示「来源已删除」，不隐藏。
2. **受影响对象**：`case_lines` 独立 tab（Fusion Affected Objects），与「关联」分开。
3. **关联单据**：`case_links` 按 `relation` 分组；多态解析名称/单号/存在性。
4. **执行结果**：`case_actions.external_ref` → 生成单据详情；无单据时显示 `result`。
5. **父子案例**：父链接 + 子案例列表（最多 5 条）。
6. **挂起**：`holds` 顶部 `el-alert`（数量/规则/原因/起始）；释放复用 hold 既有动作（P1）。
7. **反向链接**：来源对象详情声明 `related_cases`（P1，走 `object_relations` 反向配置）。
8. **缺失对象**：灰显 + `已失效` 徽标，不抛错。

---

## 8. 文件级变更

### 8.1 后端

| 文件 | 变更 |
|---|---|
| `meta/services/ui_action_availability.py`（新） | 通用动作可用性 + 领域注册表 |
| `meta/services/case_action_policy.py`（新） | Case 状态/类型/审批规则 + 入参选项 |
| `meta/services/related_tasks_service.py`（新） | 头 + 子对象任务聚合 |
| `meta/services/object_relations_service.py`（新） | 按 YAML `relation_config` 组装分组 |
| `meta/services/object_ref_resolver.py`（新） | 多态对象 `{label, display_name, exists}` |
| `meta/api/bo_api.py` | 详情注入 `available_actions`；新增 `/bo/<type>/<id>/related-tasks`、`/bo/<type>/<id>/relations` |
| `meta/services/bo_action_registrations.py` | `case.*` 补展示元数据（label/group/input/confirm）；新增 `case.add_line / case.add_link / case.remove_link` |
| `meta/services/approval_task_service.py`、`meta/api/task_api.py` | `approve_permission` / `context_object` |
| `meta/schemas/case.yaml` | `list.actions` 快建 + `dialog_fields`；`detail.actions` 8 个；tab 重排；`tasks_config` / `relation_config`；`case_action` 加 `tasks_doc_ref` |
| `meta/schemas/case_action.yaml` | `approval.approve_permission/context_object`；`list.actions`（执行/取消）；`detail` 页签 |

> 不新增迁移；`case.add_*` 是注册表动作，不落表结构。

### 8.2 前端

| 文件 | 变更 |
|---|---|
| `DetailPage.vue` | `available_actions` 过滤；`input_fields` 支持 `select/number/date/textarea/search_help`；禁用原因 tooltip |
| `MetaResourcePage.vue` | `dialog: form` 支持 `dialog_fields` 子集 |
| `AssociationSection.vue` | 分派 `related_tasks` / `object_relations` 到通用组件 |
| `RelatedTasksSection.vue`（新，通用） | 任务表 + 暂停/超期 + 深链 |
| `ObjectRelationsSection.vue`（新，通用） | 分组渲染 + 失效标记 + hold 告警 |
| `TaskDetailDrawer.vue` | `approve_permission` 回退 + `context_object` 链接 |

**不新增任何 Case 专属 Vue 文件。**

---

## 9. 验收

**后端** `meta/tests/test_case_ui_contracts.py`（新）
1. `describe_available_actions` 状态矩阵（6 状态 × 8 动作）与 `input_fields.options`；
2. `related-tasks`：头任务/审批任务/终态/分页/未知类型拒绝；
3. `relations`：来源存在/缺失、链接缺失、execution、父子、hold 过滤；
4. `object_ref_resolver` 未知类型返回 `exists=false` 不抛；
5. `approve_permission` / `context_object` 随任务下发；
6. `case.add_line/add_link` 的权限与状态校验。

**前端 Vitest**
- `DetailPage.availableActions.spec.js`（隐藏/禁用原因/select 入参）
- `MetaResourcePage.dialogFields.spec.js`（子集快建）
- `RelatedTasksSection.spec.js`、`ObjectRelationsSection.spec.js`
- `TaskDetailDrawer.approvePermission.spec.js`

**浏览器手工（3006/3010，只使用不重启）**
1. 列表「开案」快建 → 详情 → 补受影响行/关联；
2. 动作条随状态变化；提出处置 → TaskCenter 出现审批；
3. 非管理员可审批（`case:approve_action`）；
4. 任务 tab 同时显示审批任务与头任务；
5. 关联 tab 显示来源/链接/执行结果/父子/hold，可跳转；
6. 审批深链 → `case_action` 详情 → 「查看案例」。

**命令**
```powershell
python d:\filework\test.py --single meta/tests/test_case_ui_contracts.py
python d:\filework\test.py --single meta/tests/test_case_service_grc.py
```

---

## 10. 分阶段

### K10a — 平台通用读模型与服务（P0）
`ui_action_availability` / `related_tasks_service` / `object_relations_service` /
`object_ref_resolver` / `case_action_policy` / bo_api 三个接口 / 审批元数据。

### K10b — 平台通用组件（P0）
DetailPage 可用性 + 富入参；MetaResourcePage `dialog_fields`；
`RelatedTasksSection` / `ObjectRelationsSection`；TaskDetailDrawer 权限与上下文。

### K10c — 元数据声明（P0）
`case.yaml`（快建、8 动作、tab 重排、tasks/relations 配置）；
`case_action.yaml`（审批权限/上下文、行动作、detail）；
`bo_action_registrations` 的 Case 展示元数据 + `add_line/add_link/remove_link`。

### K10d — 测试与回归（P0）
后端契约测试、前端单测、浏览器 6 条、K9 六个 Case 套件回归。

### K10e — P1
整改任务 1:1（D3）、来源对象反向「相关案例」、阶段步进、活动时间线、
列表超期/挂起标记、hold 释放入口、我的队列。

### K10f — P2
相似案例推荐、批量动作、`case_types` 保存前 lint 预览、SLA 看板。

---

## 11. 待确认决策

| # | 决策 | 选项 | 建议 |
|---|---|---|---|
| D1 | 快建字段范围 | A 仅必填（类型/标题/严重度/来源）；B 含责任方/责任人 | A（Fusion 同款，后续可补） |
| D2 | 审批权限 | A `approve_permission` 数据驱动；B 新增 `case_action:approve` | A |
| D3 | 整改任务 | A 批准后生成 work task 并回调动作；B 保持即时执行 | A（P1） |
| D4 | 关联维护 | A P0 提供 add_line/add_link/remove_link；B 仅开案时录入 | A |
| D5 | 阶段步进 | A 通用 `stage_indicator`（P1）；B 头部只显示文本 | A |

---

## 12. 参考

- Oracle Fusion SCM Using Quality Management（Quality Issue/Action 页签）
  https://docs.oracle.com/cd/G31366_01/trans/G26550-01/using-quality-management.pdf
- Oracle Fusion Overview of Quality Issues and Actions
  https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauqm/overview-of-quality-issues-and-actions.html
- Oracle Fusion About Working with Quality Issues and Actions
  https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauqm/about-working-with-quality-issues-and-actions.html
- Oracle Fusion Risk Management Create or Edit a Remediation Plan
  https://docs.oracle.com/en/cloud/saas/risk-management-and-compliance/25d/fafrc/create-or-edit-a-remediation-plan.html
- ServiceNow Front-line case page
  https://www.servicenow.com/docs/r/australia/customer-service-management/csm-front-line-case-page.html
- ServiceNow Case playbook: horizontal stages
  https://www.servicenow.com/docs/r/yokohama/customer-service-management/csm-playbook-horizontal-stages.html
- SAP QM Quality Notification action box / tasks
  https://www.guru99.com/quality-notification-sap-qm.html

---

## 13. K10e 实施规格（P1，决策完备）

> 约束不变：不新增表 / 列 / 权限码；写面只经 BO Action；权限只后端判定；
> 组件不认 `object_type`；零 Case 专属 Vue 文件。

### 13.1 E1 整改任务 1:1（D3-A）

**配置真源**：`meta/schemas/case_action.yaml` 的 `approval:` 下新增

```yaml
remediation_task:
  enabled: true
  task_type: remediation
  executor_type: human
  title_prefix: 整改任务
```

- `meta/core/approval_meta_loader.py`：meta 组装处透传
  `'remediation_task': raw.get('remediation_task')`。
- 新增 `meta/services/case_remediation_task.py`：
  - `create_for_action(ds, action, case, actor='system') -> Optional[str]`
    - `get_approval_meta('case_action')['remediation_task']` 未启用 → `None`；
    - 幂等：`tasks.type=<task_type> AND doc_ref_type='case_action' AND doc_ref_id=<action_id>
      AND status NOT IN ('done','failed','cancelled','skipped','dead')` 已存在 → 返回既有 id；
    - 写 `tasks`：`executor_type=<cfg>`、`doc_ref_type='case_action'`、
      `doc_ref=doc_ref_id=str(action_id)`、`executor_config={case_action_id, case_id,
      action_code, executor_key}`、`inputs={id: action_id, case_action_id, case_id,
      action_code, executor_key}`、`due_at=action.due_at`、`status='ready'`、
      `assign_policy='claim'`、`tenant_id` 按 `_scoped_task_row` 口径。
  - `complete(ds, task_id, actor) -> Dict`
    - CAS：`UPDATE tasks SET status='done', finished_at=?, updated_at=? WHERE id=?
      AND status IN ('ready','claimed','in_progress')`；rowcount=0 时按当前状态返回幂等/409；
    - 读 `inputs.case_action_id` → `CaseService(ds).execute_action(action_id, actor=actor)`
      （已 `executed` 直接返回，天然幂等）。
- 接线：`CaseService.decide_action` 的 `approved` 分支（仅 `approval_required=1`）
  同事务调用 `create_for_action`；异常回滚。免审 `system:auto` 不建任务（保持 P0 即时执行）。
- API：`meta/api/task_inbox_api.py` 新增 `POST /api/v1/tasks/<task_id>/complete`
  - 登录 + 可见性 `task_detail` fail-closed；
  - 仅 `doc_ref_type='case_action'` 且 `executor_config.case_action_id` 存在；
  - 权限 `permission_gate.user_has_permission(user, 'case:execute_action')`；
  - 调 `complete_remediation_task`；404 / 403 / 409 映射。

**测试** `meta/tests/test_case_remediation_task.py`：
审批通过生成 1 条任务且重复审批不重复；完成任务 → 动作 `executed`；重复完成幂等；
免审不建任务；`approval_meta_loader` 透传契约；`sync_schema --check` 零差异。

### 13.2 E2 来源对象反向「相关案例」

- `meta/services/object_relations_service.py` 新增 `_related_cases_group(ds, cfg, object_type, record)`：
  - cfg：`{object: case, source_type_field: source_object_type,
    source_id_field: source_object_id, label: 相关案例, limit: 20}`；
  - SQL：`SELECT id, case_no, case_type_code, status, severity, due_at, opened_at
    FROM cases WHERE source_object_type=? AND source_object_id=?
    ORDER BY opened_at DESC LIMIT ?`（`apply_tenant_scope`）；
  - 返回 `{key:'related_cases', kind:'related_cases', label, items:[{id, doc_no,
    status, overdue, ref}]}`；空则不返回分组。
- `build_relation_groups` 在 `config.get('related_cases')` 时追加分组。
- YAML 声明（来源对象）：`meta/schemas/delivery.yaml` 与 `delivery_line.yaml` 的
  `ui_view_config.detail.tabs` 增加 `type: association`、`customFetcher: object_relations`、
  `relation_config.related_cases`（`delivery` + `delivery_line` 两个真实来源类型）。

**测试**：`test_case_p1_ui.py` 覆盖有/无来源案例、缺失对象灰显、`kind` 分组结构。

### 13.3 E3 通用 `stage_indicator` / `activity_timeline`

- 新增 `meta/services/stage_indicator_service.py`：
  `describe_stages(ds, meta_obj, record)` 读 `detail.tabs[]` 中 `type: stage_indicator`；
  `stages_source: '<table>.<json_column>'`（Case 为 `case_types.stages`）、
  `current_field: stage`、`type_field: case_type_code`；归一为
  `{current, current_index, stages: [{value,label}]}`。
  `read_bo` 注入 `stage_info`（失败不影响详情）。
- 新增 `meta/services/activity_timeline_service.py`：
  `list_activities(ds, object_type, object_id, limit=50)`：
  `audit_logs`（`object_type/object_id`，映射 `created_at/user_name/action/field_name`）
  + 本对象任务（`doc_ref_type/doc_ref_id`）的 `task_events`（`list_task_events`），
  合并倒序，字段 `{at, actor, source, title, detail, status}`。
- `meta/api/bo_api.py` 新增 `GET /bo/<object_type>/<int:obj_id>/activities?limit=`：
  dim-scope 校验同 `related-tasks`，返回 `{items, total}`。
- 前端新增 `src/components/common/ObjectPage/StageIndicator.vue`、
  `ActivityTimeline.vue`；`DetailPage.vue` 按 `type` 渲染（`stage_indicator` /
  `activity_timeline`），非 Case 通用。
- `meta/schemas/case.yaml` 增加两个 tab：
  `stage`（`order: 5`，`stages_source: case_types.stages`，`current_field: stage`）、
  `history`（`order: 80`，`sources: [audit_logs, task_events]`）。

**测试**：`test_case_p1_ui.py` 覆盖阶段列表/当前索引、超期状态、活动合并排序与 limit；
前端单测覆盖两个组件空态与正常渲染。

### 13.4 E4 列表超期/挂起标记、我的队列、hold 释放

- 新增 `meta/services/row_markers_service.py`：
  `attach_markers(ds, object_type, rows, meta_obj)` 读 `list.markers`：
  `overdue: {field: due_at, status_field: status, terminal: [...]}`、
  `held: {relation: holds, object_types: [case, case_action, case_line]}`；
  为每行注入 `_markers: {overdue, held}`（`held` 一次 `holds` 批量查询）。
  `bo_api.query_bo` 对返回行调用（try/except，不阻断列表）。
- 我的队列：`case.yaml` `list.queues`：
  `[{id: all, label: 全部}, {id: mine, label: 我的队列, filter: {owner_user_id: $current_user}}]`；
  `MetaResourcePage.vue` 渲染分段控件，选中后把 `filter` 写入查询参数（`$current_user`
  取登录用户 id/username）；后端沿用通用过滤，无新增参数。
- hold 释放：`ObjectRelationsSection.vue` 的 `kind: holds` 分组每行加「释放」按钮，
  点击 `POST /api/holds/<hold_id>/release` 后刷新；按钮显示条件为前端已知的
  `rule_center:write`，后端仍由 `@require_permission('rule_center:write')` 兜底。
- `case.yaml` `list.markers` 声明超期/挂起。

**测试**：`test_case_p1_ui.py` 覆盖 `_markers` 两种标记与终态排除；
前端单测覆盖队列切换参数、hold 释放调用。

### 13.5 实施与验收顺序

1. E1 后端服务 + 审批接线 + API + 单测；
2. E2 反向分组 + 两个来源 YAML；
3. E3 两个服务 + 两个接口 + 两个组件 + Case tab；
4. E4 标记服务 + 队列/释放前端；
5. 回归：`test_case_ui_contracts.py`、`test_case_service_grc.py`、yaml/ui 配置套件、
   前端 77 例基线、`npm run build`；
6. 全部通过后再请求提交授权（K10e 不自动提交）。

命令（唯一入口）：

```powershell
python d:\filework\test.py --file meta/tests/test_case_p1_ui.py
python d:\filework\test.py --file meta/tests/test_case_remediation_task.py
python d:\filework\test.py --file meta/tests/test_case_ui_contracts.py
```

---

## CHANGELOG

| 日期 | 变更 |
|---|---|
| 2026-11-20 | v1：现状盘点、缺口、IA、Task/对象关系、文件级方案 |
| 2026-11-20 | v2：补 Fusion/ServiceNow/SAP 对标；专属组件收回为平台通用能力；动作可用性/富入参/快建/关系与任务分区；补 add_line/add_link |
| 2026-11-20 | v3：补 §13 K10e 决策完备实施规格（D3 整改任务、反向相关案例、阶段/活动流、列表标记与队列） |
