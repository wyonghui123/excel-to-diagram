# 组织管理页多类型 / 多架构 / 多视角升级实施规格（OM-UI-P0 ~ OM-UI-P4）

> 状态：已实施（OM-UI-P0 ~ P3 已落地并提交，2026-12-19；v1.1 补充 §15 单一事实规范审视 SSOT Audit；v1.2 补充 §16 元数据模型驱动审视 Metadata-Driven Audit；v1.3 补充 §17 实施记录与发布说明）
> 范围：`/org-management` 页面（组织管理）多类型、多层级架构、岗位/人员、权限来源与多视角结构升级；页面元数据契约、只读查询接口、交互行为、兼容与测试门禁
> 非目标：不合并 `org` / `org_unit` 物理表；不改变权限引擎/授权来源（仍只认 security purpose 的 org 层级）；不把角色/权限绑定到 position 或 assignment；不替换现有 MultiObjectHubPage / MetaListPage 框架；不实现移动端专项
> 上游依据：
> - [组织域统一模型实施规格](spec-org-domain-unification-2026-12-18.md)（OD-P0 ~ OD-P4：分型、多用途层级、版本与调整单、岗位汇报线、角色分派、权限边界）
> - [组织管理页头部产品研究](research-hcm-org-management-ui-benchmark-2026-12-19.md)
> - 既有平台契约：`meta/schemas/org.yaml`（`ui_view_config.hub`）、`src/components/business/MultiObjectHubPage/hubOptions.js`、`HierarchyScopeTree`、`DetailPage/detailSections.js`

---

## 0. 实现契约摘要（≤50 行）

```text
1. 页面形态：保留 /org-management 模型驱动 hub（左树 + 右多 tab + 详情抽屉），不新增对象专属 Vue 壳；
   页面新增一级「视图上下文」= {perspective, architecture_view, as_of, include_history}，
   由 URL query + hub state_key 持久化；as_of 非当天进入只读历史态。
2. 多架构 = 同一组 canonical 事实的多套派生树视图，不在页面重造事实：
   - org_hierarchy_def/version/node/closure（purpose: security/management/reporting/procurement/establishment）
   - org_unit.parent_id 管理树（new 来源下由 OrgHierarchyService 投影）
   - position_hierarchy_edge（reports_to/matrix/project）
   - legacy 兼容：ORG_HIERARCHY_SOURCE_*=legacy 时退回 orgs.parent_id / org_unit.parent_id，
     页面必须显示 source_mode 徽标（兼容投影 / 发布版本）。
3. 多类型：org 通过 org_kind / org_subtype 表达（hcm_org 归 org_unit 专属）；
   列表/筛选/表单使用元数据枚举 + 策略级联，不新增前端第二份选项表；
   org_type 仅兼容只读展示，不得作为分类依据或筛选主维度。
4. 多视角：页面头部提供视角切换，左树与右 tab 随视角变化：
   - 组织视角（org + org_unit）
   - 岗位视角（position + position_hierarchy_edge）
   - 人员视角（employee / assignment；只读，链接 HCM）
   - 权限视角（security 层级 + 权限集/权限预览；标注角色分派/岗位不产生权限）
5. 写入口与视图分离：页面不做通用 CRUD 直写版本化/分类/投影字段；
   - org_hierarchy_def / org_role_assignment 只读（generic_api_mode=read_only），写走已声明 service actions；
   - org_hierarchy_version / position_hierarchy_edge 保持 skip_generic_api，写走 service actions / 调整单；
   - parent_id 等版本化字段变更必须经 org_adjustment（草稿→提交→审批→发布）；未开启开关时保留兼容提示。
6. 左树由服务端返回（多视图共用组件），禁止客户端逐页拉全量 org 再组树（现有 959 行 paginate_all 改为服务端树）；
   树选中节点 → 统一 scope-resolve 接口得到右表各对象过滤 ID 集（空集用哨兵防回退全量）。
7. 右表 tab（object_types）：
   org（主）/ org_unit / position / employee(assignment) / org_role_assignment / org_adjustment；
   列/筛选/按钮全部来自 ui_view_config；默认列不展示 manager_id；增加「主负责人」只读派生列。
8. 详情抽屉分区：基本信息 / 负责人与角色 / 岗位与人员 / 权限 / 层级与历史 / 成员（兼容）/ 业务伙伴关系；
   所有分区接受 as_of；历史态禁用写动作并显示只读横幅。
9. 动作参数复用现有 DetailPage 入参弹窗机制：ui_actions 条目使用既有
   input_fields（field/label/type/required/options/default/placeholder）与 confirm_message；
   不新增第二套 params DSL。通用层补齐 ui_view_derivation 透传/合并（_action_item 当前丢弃
   input_fields/confirm_message，ensure_detail 对显式 detail 不合并 ui_actions）；
   动作仍调用既有 /api/v2/action/{actionId}（useBoAction），参数业务语义由 service 校验。
10. 后端新增只读查询 facade（org_structure_api）：树/版本/节点/scope-resolve/角色/岗位/人员/调整单/版本历史/汇总；
    全部委托既有 Service（OrgHierarchyService / OrgRoleService / PositionHierarchyService /
    OrgAdjustmentService / OrgScopeService），不新增第二套递归 SQL、不查授权表；
    权限复用 org_hierarchy:read / org_role:read / position_hierarchy:read / org_adjustment:read / org:read。
11. 兼容：legacy 来源下 as_of 历史态禁用并提示；旧「成员」分区保留并标注登录用户成员（兼容）；
    org_members.is_manager / manager_id 不复活；启用 ORG_ADJUSTMENT_ENFORCED 后 parent_id 表单字段只读。
12. 测试唯一入口 python D:/filework/test.py --root D:/filework/after-sales-worktree --file <path>；
    门禁：validate_ui_view_config（schema 扩展后）、declaration_gate、gen_capability_matrix --check、
    masterdata_registry --check、org_domain --check、前端单测/E2E 回归。
13. MOMP 分层（§12）：通用能力层只承接可复用机制（视图上下文/as_of 只读传递/多树源契约/
    scope-resolve 管线/动作参数弹窗/远程只读分区/元数据校验器），组件与工具中禁止出现
    org/security/manager 等领域字面量；组织领域层提供 org.yaml 声明、org_structure_api 与
    领域 service、权限码与语义口径；领域差异通过 YAML 声明或注入 adapter/fetcher 表达。
```

---

## 1. 背景与现状问题

### 1.1 现状（代码证据）

| 项 | 现状 | 位置 |
|---|---|---|
| 路由 | `/org-management` → 通用 `MultiObjectHubPage`，`props.objectType='org'`，无独立页面壳 | `src/router/modules/business.js` |
| hub 契约 | `hub.scope.type` 仅支持 `hierarchy`；单对象、`parent_field` 客户端组树；未支持多视图/as_of | `src/components/business/MultiObjectHubPage/hubOptions.js` |
| 左树 | `HierarchyScopeTree` 通过 `boService.query(objectType)` 分页拉全量后按 `parentField` 组树；`paginate_all: true` 拉 900+ org | `src/components/business/HierarchyScopeTree/HierarchyScopeTree.vue` |
| 右侧 | `object_types: [org]`、`default_tab: org`；org 列表按选中子树 `id__in` 过滤 | `meta/schemas/org.yaml`（`ui_view_config.hub` / `filters`） |
| 详情 | 分区：基本信息、成员（`org_members` 用户）、权限集、权限预览（`/api/v1/orgs/{id}/permission-config`）、业务伙伴关系 | `meta/schemas/org.yaml`（`ui_view_config.detail`） |
| 分类 | `org_kind/org_subtype` 枚举已声明；`org_subtype` 下拉静态全量，无 kind→subtype 级联；`org_type` 兼容列仍展示 | `meta/schemas/org.yaml` |
| 负责人 | `manager_id` 已废弃并从表单/详情/列下线；canonical `org_role_assignment` 无任何页面入口 | `meta/schemas/org.yaml`；`meta/services/org_role_service.py` |
| 新对象 | 层级定义/版本/节点、角色分派、岗位汇报线、调整单、实体版本均已声明 schema + service + actions；本轮已加 read_only / skip_generic_api 与权限码 v629 | `meta/schemas/org_hierarchy_*.yaml`、`org_role_assignment.yaml`、`position_hierarchy_edge.yaml`、`org_adjustment.yaml` |
| 后端接口 | 无层级树/版本/角色/岗位树/调整单的只读 REST facade；现有 `org_api.py` 仅旧成员/权限/角色端点；HCM 对象走通用 BO API | `meta/api/org_api.py`、`meta/api/bo_api.py` |

### 1.2 问题清单

1. **单树单对象无法表达多架构**：`orgs.parent_id` 只是 security 层级的兼容投影；management/reporting/establishment 层级与岗位汇报线无法在页面查看和切换。
2. **无生效时间视角**：`org_hierarchy_version`/`org_role_assignment`/`position_hierarchy_edge`/`org_adjustment` 都是区间生效模型，页面无 `as_of` 入口。
3. **岗位/人员不在组织管理页**：`org_unit`/`position`/`assignment`/`employee` 无法从组织节点钻取；无岗位汇报线树、主/兼岗、在岗/空缺视角。
4. **负责人与权限口径过时**：`org_role_assignment`（经理真源）不可见；成员 tab 仍以 `org_members` 用户为主；权限预览无 security 层级继承来源与 as_of。
5. **写入口风险**：`org.yaml` 表单仍可直接编辑 `parent_id`；若开启 OD-P3 守卫会被拒，若未开启则绕过调整单；新对象 `org_hierarchy_def`/`org_role_assignment` 已 read_only，但页面无对应只读/动作入口。
6. **分类与交互细节**：`org_kind`/`org_subtype` 未级联；`org_type` 兼容列造成误读；`ui_actions` 无法收集动作参数（publish/end/create version 等）。
7. **性能**：左树客户端分页拉全量 org；一旦扩展多 tab、多视图和 as_of，客户端全量重建不可持续。

---

## 2. 头部产品基准结论（摘要）

> 完整研究见 [research-hcm-org-management-ui-benchmark-2026-12-19.md](research-hcm-org-management-ui-benchmark-2026-12-19.md)。

| 结论 | 头部证据 | 本 spec 落点 |
|---|---|---|
| 多套结构视图是标配，不是一棵树 | Workday 多条 Organization Hierarchy；SF 多 foundation object + Position Hierarchy；Oracle Position Hierarchy；北森多维组织 | `hub.tree_views` 多视图 + 服务端树 |
| as_of / 历史与未来视图是标配 | Workday `View Org Chart As Of`（组织名按生效日，离职员工按查看日期处理）；SF Position Org Chart 历史/未来；Oracle Date Effectivity | 页面 `as_of` 上下文 + 只读历史态 |
| 岗位视角 = 岗位树 + 在岗人/空缺/状态 | SF Position Org Chart（在岗人、TBH 空缺、状态图标、卡片钻取）；Workday Position/Job Management | 岗位视角 + 岗位树 + 任职/在岗聚合 |
| 人员视角独立于组织节点 | Workday `View Team`；Oracle Person→Assignment；SF Employment+Job Info | 人员视角只读查询 + 详情分区 |
| 权限来源需显式标注 | Workday Sup Org 角色继承；Oracle 安全配置文件分维度；本平台权限只认 security org | 权限视角 + 权限来源追溯；标注非权限来源 |
| 结构调整受控、可追溯 | Workday BP；SF MDF 生效行；北森调整单+历史追溯 | 发起调整向导 + `org_adjustment` 动作；表单不直改版本化字段 |

---

## 3. 术语与口径

| 术语 | 定义 |
|---|---|
| 视图上下文（view context） | 页面一级状态：`perspective`（组织/岗位/人员/权限）、`architecture_view`（树视图 key，如 `security`/`management`/`position_reports_to`）、`as_of`（YYYY-MM-DD，默认当天；当天来自平台统一日期服务/服务端业务日期 Asia/Shanghai，不在组件各自 `new Date()`）、`include_history`（是否显示停用/已结束区间） |
| 多类型 | `org_kind`（legal_entity/operating_unit/team）与 `org_subtype`（company/division/department/business_unit/other/team 等）；`org_unit` 专属 `hcm_org` 子类型由 `org_unit.yaml` 约束；`org_type` 仅兼容只读投影 |
| 多架构 | `org_hierarchy_def.purpose` 维度：`security`/`management`/`reporting`/`procurement`/`establishment`；岗位汇报线类型 `reports_to`/`matrix`/`project`；`org_unit.parent_id` 人事组织树 |
| 多视角 | 同一选中范围在不同对象/指标维度的呈现：组织视角、岗位视角、人员视角、权限视角 |
| scope 解析 | 树选中节点集合（勾选 ∪ 子孙）→ 归一化 `ids` 集合；**唯一计算方为服务端 `scope-resolve`（基于 `org_hierarchy_closure`/既有单一 legacy helper）**，前端只提交 `selected_node_ids` 并消费返回 `targets[].ids`；未选任何节点 = 不过滤（全量）；选中但无命中 = 空集哨兵（防后端跳过条件回退全量）；前端本地 `effective` 仅作旧树事件兼容/勾选展示，不得作为新过滤事实 |
| legacy 来源 | `meta/core/org_hierarchy_scope.py::source_mode(purpose) == 'legacy'`：读 `orgs.parent_id` / `org_unit.parent_id` / 旧 `org_hierarchy`；`new` 时读 `org_hierarchy_closure`/`node` |
| new 来源 | `source_mode == 'new'`：以 `org_hierarchy_*` 版本化层级为唯一读取来源，旧列仅兼容投影 |
| 主负责人 | `org_role_assignment` 中 `role_code='manager'` 且 `is_primary=1` 的有效区间记录（按 `as_of` 求值，唯一读取方 `OrgRoleService.primary_manager`）；`orgs.manager_id`/`org_unit.manager_employee_id` 仅当前兼容投影，历史视图不得以其替代 |
| 成员（兼容） | `org_members` 中的登录用户成员关系（历史授权来源与兼容展示；`is_manager` 不复用） |

---

## 4. 页面信息架构

### 4.1 布局

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ [视角: 组织 | 岗位 | 人员 | 权限]  [架构: security_default ▾]  [as_of: 2026-12-19] │
│ [来源: 发布版本/兼容投影]  [☐ 包含历史]                     [刷新] [层级管理] [发起调整] │
├───────────────────────────────┬──────────────────────────────────────────────┤
│ 左树（当前架构视图，可搜索/勾选）    │ 右表 tabs: 组织 | 人事组织 | 岗位 | 角色分派 | ... │
│ ├─ 总部 (legal_entity)         │  [工具栏 actions ...]                         │
│ │  ├─ 事业部 (operating_unit)  │  [列表：当前 scope 过滤 + 元数据列]              │
│ │  │  └─ 部门 ...              │                                              │
│ │  └─ 团队 ...                 │                                              │
└───────────────────────────────┴──────────────────────────────────────────────┘
        ↑ 行点击/双击 → 右侧或抽屉详情（分区 tabs，接受 as_of）
```

- 页面保持 `MultiObjectHubPage` 布局；新增的视图上下文栏作为 `tabsExtra`/页面头部插槽渲染（模型驱动，由 `hub.view_context` 声明决定显示哪些控件）。
- 左树复用通用树组件容器（新组件或扩展 `HierarchyScopeTree` 支持 `treeSource` 契约），节点展示由服务端返回的 `label/code/badges/node_type/child_count` 驱动，不在前端复制枚举 label。

### 4.2 视图上下文状态

- 状态结构：
  ```json
  {
    "perspective": "org|position|people|permission",
    "architecture": "security_default|hcm_management|position_reports_to|position_matrix|position_project",
    "as_of": "YYYY-MM-DD",
    "include_history": false
  }
  ```
- 持久化：同步到 URL query（`?perspective=org&architecture=security_default&as_of=2026-12-19`）及 `hub.state_key` 草稿（offline/刷新恢复）；切换页面再返回保持上次上下文，但 `as_of` 仅在显式选择时使用，不默认继承历史日期（重新打开默认当天）。
- 校验：
  - 未指定 `architecture` 时按 perspective 取默认：组织视角 → security 默认层级；岗位视角 → `position_reports_to`；权限视角 → security 默认层级；人员视角 → 组织视角当前架构。
  - `as_of` 必须为合法日期；历史态（`as_of != today`）时按钮权限降级为只读（详见 §7.3）。
  - 来源为 `legacy` 且 `as_of != today`：提示「当前层级来源为兼容投影，不支持历史日期视图」，禁用 as_of 并回退当天。
  - 当前用户无该架构/对象读权限时：隐藏或禁用对应切换项，并回退默认视图。

### 4.3 左树视图清单（`hub.tree_views`）

| key | 标签 | source | 节点实体 | 过滤/说明 | 默认权限 |
|---|---|---|---|---|---|
| `security` | 安全/权限层级 | `org_hierarchy(purpose=security)`；legacy → `orgs.parent_id` | `org` | 默认视图；受 `org_hierarchy_scope` 开关控制读来源 | `org_hierarchy:read` + `org:read` |
| `management` | 管理汇报层级 | `org_hierarchy(purpose=management)`；legacy → `org_unit.parent_id`（映射到 org/org_unit 节点） | `org` / `org_unit` | 展示人事管理与汇报组织；节点标注 entity 类型 | `org_hierarchy:read` |
| `reporting` | 汇报层级 | `org_hierarchy(purpose=reporting)` | `org` / `org_unit` | 若无 published 版本显示空态+引导创建版本 | `org_hierarchy:read` |
| `procurement` | 采购层级 | `org_hierarchy(purpose=procurement)` | `org` | 同上 | `org_hierarchy:read` |
| `establishment` | 编制层级 | `org_hierarchy(purpose=establishment)` | `org` | 同上 | `org_hierarchy:read` |
| `org_units` | 人事组织结构 | `org_unit`（父字段 `parent_id`，服务端树） | `org_unit` | 显示 `org_unit` 编码/名称/负责人；`security_org_id` 映射徽标 | `org_unit` 读权限（沿用既有） |
| `position_reports_to` | 岗位汇报线（直线） | `position_hierarchy_edge(type=reports_to)` + `position` | `position` | 节点显示岗位标题、在岗人数、空缺/冻结状态 | `position_hierarchy:read` |
| `position_matrix` | 岗位汇报线（矩阵） | `position_hierarchy_edge(type=matrix)` | `position` | 虚线关系 | `position_hierarchy:read` |
| `position_project` | 岗位汇报线（项目） | `position_hierarchy_edge(type=project)` | `position` | 项目制汇报线 | `position_hierarchy:read` |

视图公共要求：
- 服务端返回扁平节点 + `parent_id`（可选嵌套），节点字段至少：`node_id`（视图内唯一，通常为实体 ID）、`entity_type`、`entity_id`、`parent_id`、`code`、`name`、`depth`、`badges`（枚举 code，如 `org_kind`/`org_subtype`/`status`/`hiring_status`）、`child_count`、`effective` 信息。
- 节点徽标 label/颜色从元数据枚举解析；**新增 `hub.tree_views` 不得声明 `badge_map`/标签映射**（存量兼容如存在只读不扩展，后续逐步废弃）。
- 支持服务端搜索（code/name 模糊）与按 `root_id` 懒加载子树；首屏默认拉取完整树（上限见 §6.5）。
- 每个视图的 `source_mode`（new/legacy）与 `hierarchy` 元数据随树响应返回，页面在工具栏显示来源徽标。

### 4.4 右侧对象 tabs（`hub.object_types` / `hub.tabs`）

| tab key | 对象 | 默认 scope 解析 | 主要列（来自 ui_view_config，页面不写死） | 默认动作 | 读权限 |
|---|---|---|---|---|---|
| `org` | 组织 | 当前视图所选范围映射到 `org.id__in` | 名称、编码、`org_kind`、`org_subtype`、上级（当前视图上级/安全上级分列或详情展示）、主负责人（派生）、状态、成员数（兼容）、更新时间 | 新建、导出、导入、批量删除、发起调整（受 `ORG_ADJUSTMENT_ENFORCED` 控制） | `org:read` |
| `org_unit` | 人事组织 | org scope → `org_unit.id`（经 `security_org_id` 映射或组织视图 `org_unit` 节点） | 编码、名称、类型、上级、负责人（当前视图可只读展示 `manager_employee_id` 投影并标注；历史/as_of 必须取 `org_role_assignment` 经角色接口求值，不得用投影冒充历史）、状态 | 只读列表（跳转 HCM 维护） | 既有 `org_unit:read` |
| `position` | 岗位 | org_unit scope → `position.org_unit_id__in` | 岗位编码、标题、所属人事组织、`hiring_status`、`status`、`fte_capacity`、`headcount_limit`、在岗人数/空缺数（唯一由后端聚合字段返回，前端不得用分页行数计算或相减） | 只读列表（跳转岗位维护） | `position_hierarchy:read`（或既有 position 读权限） |
| `employee` | 人员/任职 | scope → `assignment.org_unit_id__in` → 员工集合（按 `as_of` 求有效任职；主岗/兼岗标记） | 工号、姓名、法人雇主、人事组织、主岗（岗位/组织）、任职状态、生效区间 | 只读列表（跳转 HCM 员工页） | 既有 employee/assignment 读权限 |
| `org_role_assignment` | 角色分派 | scope → `org_id__in` / `org_entity` 映射 | 组织实体、组织、角色类型、承担者类型/姓名、主负责人、生效起止、状态 | 分派 / 结束 / 启用 / 停用（ui_actions + 参数弹窗） | `org_role:read` |
| `org_adjustment` | 变更/调整单 | scope → 调整单明细范围涉及的组织（服务端解析） | 调整单号、标题、生效日期、状态、范围实体、最近错误、提交/审批时间 | 新建调整、提交、审批、发布、取消（ui_actions） | `org_adjustment:read` |

> 说明：`org_hierarchy_version` / `org_hierarchy_def` 不放入右表主 tabs，通过工具栏「层级管理」入口进入只读管理页（§4.6），避免主页面 tabs 过载。
> `employee` / `position` / `org_unit` 读接口如已有通用 BO API 且满足 `as_of` 口径则复用；否则由 §6 的只读 facade 提供，**不得在页面做跨表拼接查询**。

### 4.5 详情抽屉分区（`ui_view_config.detail.tabs`）

| 分区 id | 标签 | 数据来源 | 内容/行为 | 写动作 |
|---|---|---|---|---|
| `basic` | 基本信息 | `org` + 当前视图树/角色解析 | 仅 schema 字段：`code/name/org_kind/org_subtype/status/parent_id/description`，`org_type` 兼容只读折叠；当前视图上级/安全层级上级/主负责人/`as_of`/计数等派生信息由独立摘要/角色分区（`readonly_aggregate`/`remote_table`）承载，不混入 `fields` | 编辑（按 §7.3 降级/只读） |
| `roles` | 负责人与角色 | `GET /api/v1/org-structure/roles?org_entity=org&org_id={id}&as_of=` | 角色分派列表（角色、承担者类型/姓名、主负责人、生效区间、状态）；显示当前主负责人摘要；标注「角色分派不是权限来源」 | assign / end / activate / deactivate（`org_role_assignment.*` actions） |
| `positions` | 岗位与人员 | 组织 → `org_unit`（`security_org_id` 映射）→ `position` → `assignment/employee`；岗位汇报线子视图 | 两段：① 组织下人事组织与岗位列表（含在岗人数、空缺/冻结、`hiring_status`、`fte_capacity`）；② 人员/任职列表（按 as_of 有效，主岗/兼岗）；支持切换岗位汇报线子视图（reports_to/matrix） | 只读（跳转 HCM 岗位/员工页；岗位维护不在本页） |
| `permissions` | 权限 | 既有 `permission_sets` 关联 + `GET /api/v1/orgs/{id}/permission-config`（扩展 as_of/security_path） | 权限集列表；权限预览：security 层级继承路径（祖先 → 当前）、来源追溯（直接/继承）、as_of 口径；标注：仅 security purpose 层级授权、`org_unit` 无权限表、角色分派/岗位不产生授权 | 权限集 assign/unassign（走既有 v2 关联或权限管理入口，遵循既有权限校验） |
| `history` | 层级与历史 | `GET /api/v1/org-structure/versions?hierarchy_id=`、`GET /api/v1/org-structure/entity-versions?entity_type=org&entity_id={id}&as_of=`、`GET /api/v1/org-structure/adjustments?org_id={id}` | 当前架构的版本列表（版本号、生效日期、状态）；`org_entity_version` 时间线（按 as_of 展示当时版本）；关联调整单列表（状态/生效日期） | 查看版本树、跳转调整单 |
| `members` | 成员（兼容） | 既有 org members 关联 | 保留 `org_members` 用户成员列表与 assign/unassign；标题旁标注「登录用户成员（兼容）」并提示与员工/角色的边界 | 保持既有行为（不恢复 `is_manager`） |
| `party_relations` | 业务伙伴关系 | 既有 `org_party_relations` customFetcher | 保持现状 | create 保持现状 |

### 4.6 顶部/工具栏入口

| 入口 | 触发条件 | 行为 |
|---|---|---|
| 视角切换 | 始终显示（按权限过滤） | 切换 `perspective`，左树视图与右 tabs 按 `hub.perspectives` 声明切换 |
| 架构选择 | 视角对应的架构 > 1 或存在多 purpose/层级定义 | 下拉展示 `org_hierarchy_def`（active，按 purpose 分组）+ 岗位类型；切换后重拉树与 scope 解析 |
| as_of 日期 | 当前视图来源支持历史（`new` 来源且版本化数据存在） | 日期选择器（默认当天）；选择后进入只读历史态；清除恢复当天 |
| 包含历史 | 可选 | 控制列表/角色/分派是否包含 inactive/已结束区间（默认 false） |
| 发起调整 | 有 `org_adjustment:create` 权限 | 打开调整单创建向导（§4.7） |
| 层级管理 | 有 `org_hierarchy:read` 权限 | 进入只读层级定义/版本管理页（`org_hierarchy_def`/`org_hierarchy_version` 元数据列表 + `ui_actions`） |

### 4.7 发起组织调整向导（最小可用）

1. 入口：工具栏「发起调整」/ 详情分区「层级与历史」/ 编辑表单 `parent_id` 只读时的引导按钮。
2. 步骤：① 基本信息（标题、`effective_date`、范围 `scope_entities`：org/org_unit/mixed、原因）→ ② 调整项（选择对象与目标：移动组织上级、移动人事组织上级、层级版本发布等，落 `org_adjustment_item`）→ ③ 确认提交草稿。
3. 保存草稿调用 `org_adjustment.create`（通用 CRUD 允许草稿创建，或 service action `org_adjustment.create` 若补充）；随后在详情/列表使用 `org_adjustment.submit/approve/publish/cancel`（已声明 action_runtime + 权限码）。
4. 生效日期未到：保持已审批待生效；生效失败：显示 `last_error`、`retry_count` 与重试入口（重试调用 publish/生效作业，保持 approved 语义）。
5. 非目标：本期不做完整的“批量拖拽调整画布”，仅提供表单向导/详情动作。

---

## 5. 元数据契约

### 5.1 `ui_view_config.hub` 扩展（向后兼容）

在现有 `hub` 基础上新增可选键；未声明时行为与现行完全一致（`hubOptions.resolveHubOptions` 回退旧逻辑）。

```yaml
ui_view_config:
  hub:
    object_types: [org, org_unit, position, employee, org_role_assignment, org_adjustment]
    default_tab: org
    # 与现有 hub.tabs 协议一致（object → 页面展示文案）；页面标题文案归本元数据声明，枚举 label 归 enum_type，两者不混用
    tabs: { org: 组织, org_unit: 人事组织, position: 岗位, employee: 人员, ... }
    state_key: orgManagerStateBeforeDiagram
    disable_version_context: true
    view_context:                       # 新增：视图上下文栏
      enabled: true
      default_perspective: org
      default_as_of: today              # today | fixed:YYYY-MM-DD
      allow_history: true
      perspectives:
        - key: org
          label: 组织视角
          tree_views: [security, management, reporting, procurement, establishment, org_units]
          default_tree_view: security
          tabs: [org, org_unit, org_role_assignment, org_adjustment]
        - key: position
          label: 岗位视角
          tree_views: [position_reports_to, position_matrix, position_project]
          default_tree_view: position_reports_to
          tabs: [position, employee]
        - key: people
          label: 人员视角
          tree_views: [security, org_units, position_reports_to]
          default_tree_view: security
          tabs: [employee, position]
        - key: permission
          label: 权限视角
          tree_views: [security]
          default_tree_view: security
          tabs: [org, org_role_assignment]
    tree_views:                          # 新增：左树多视图声明（按 key）；页面展示/端点绑定，不含来源策略/领域策略
      security:
        label: 安全层级                   # 页面展示标题（本元数据为唯一真源；枚举 label 仍归 enum_type）
        kind: org_hierarchy
        purpose: security                # 仅引用枚举 code；scope_entity/allowed kinds/can_grant_permission 归 org_domain
        tree_endpoint: /api/v1/org-structure/hierarchy/tree
        node_id_field: id
        label_field: name
        code_field: code
        badge_fields: [org_kind, org_subtype, status]
        empty_text: 暂无组织数据
        search_placeholder: 搜索组织（编码/名称）
      management:
        label: 管理汇报层级
        kind: org_hierarchy
        purpose: management
        tree_endpoint: /api/v1/org-structure/hierarchy/tree
        node_id_field: id
        label_field: name
        code_field: code
        badge_fields: [org_subtype, status]
      position_reports_to:
        label: 岗位汇报线
        kind: position_hierarchy
        hierarchy_type: reports_to
        tree_endpoint: /api/v1/org-structure/position-tree
        node_id_field: id
        label_field: title
        code_field: code
        badge_fields: [hiring_status, status]
      org_units:
        label: 人事组织结构
        kind: bo_tree
        object: org_unit
        parent_field: parent_id
        tree_endpoint: /api/v1/org-structure/org-units/tree
        label_field: name
        code_field: code
        badge_fields: [status]
    scope_resolve:                       # 新增：统一范围解析声明
      endpoint: /api/v1/org-structure/hierarchy/scope-resolve
      method: POST
      include_descendants: true
      # empty_sentinel 可省略，缺省使用通用常量 EMPTY_ID_SENTINEL='-1'，仅覆盖时声明
    filters:
      org:
        scope_field: id
        mode: effective
      org_unit:
        scope_field: id
        mode: effective               # 跨实体映射（org → org_unit）只由服务端 scope-resolve 经共享 helper 完成，元数据不复制 view_field 映射
      position:
        scope_field: org_unit_id       # 先解析目标 org_unit ids
        mode: effective
      employee:
        scope_field: org_unit_id       # 针对 assignment；按 as_of 有效任职
        mode: effective
      org_role_assignment:
        scope_field: org_id
        entity_field: org_entity
      org_adjustment:
        scope_field: id
        resolver: server                # 由 scope-resolve 返回调整单 id 集合
```

契约要求：
- `tree_views[*].kind` 支持 `org_hierarchy` / `position_hierarchy` / `bo_tree`（通用协议枚举，集中声明于 schema/共享常量，组件不做领域分支）；前端不直接查库，不自行递归 `parent_id`（仅 `bo_tree` 且未提供 `tree_endpoint` 时可退回旧客户端组树作为兼容，且该兼容树不得参与 scope 过滤）。
- **来源策略单一归属**：legacy/new 由 `meta/core/org_hierarchy_scope.py` + `OrgHierarchyService` 决定，接口返回 `source_mode`；`tree_views` 禁止声明 `legacy_fallback`/`source`/任何来源分支键，校验器拒绝；前端只展示响应徽标，不自行判断来源。
- **领域策略不复制进 UI 配置**：`tree_views` 不声明 `scope_entity`/allowed kinds/`can_grant_permission`（归 `org_domain.yaml`/`org_domain.py`，后端校验与响应体现）；`hub.filters` 只声明目标对象本地过滤字段（`scope_field` 等），跨实体映射（org→org_unit/position/assignment/role/adjustment）唯一由服务端 `scope-resolve` 用共享 helper 完成，禁止在元数据声明 `view_field` 等第二份映射规则。
- `filters` 的 scope 字段由 `scope_resolve` 返回的目标对象 ID 集驱动；旧的 `filters.<tab>.field` / `bridge` 写法继续支持。新范围解析只消费服务端 `scopeResolveState` 的 `ids`；前端 `effective` 不参与新策略过滤。
- `view_context` 未声明时，页面按现行 `hub.scope` 单树渲染（向后兼容既有 6 个 hub 页面）。
- **展示文案与枚举口径分离**：页面级文案（`tabs`/`tree_views.label`/`perspectives[].label`）归本 `ui_view_config` 唯一声明；枚举值/状态/徽标 label/颜色归 `enum_type` 元数据解析；禁止 YAML/JS 复制枚举闭集或 `badge_map`；`org_type` 不作徽标/筛选。
- 分类合法性/组合矩阵只读 `org_domain.yaml`（经枚举 code 引用）；`ui_view_config` 只声明页面选择/展示用的 key 与枚举引用，不复制领域矩阵。

### 5.2 `ui_view_config` 对象配置调整

**`meta/schemas/org.yaml`（主要变更）**

- `list.columns`：
  - 保留 `name/code/org_kind/org_subtype/status/member_count/description/updated_at`；
  - 移除或默认隐藏 `org_type`（兼容列保留但标注「兼容投影」/不参与筛选）；
  - 新增只读派生列 `primary_manager`（唯一来源：`org_role_assignment`，经 `OrgRoleService` 按 as_of 求值，由统一列表读模型响应返回；渲染为姓名 + 承担者类型），属于**外部读模型列**：声明该列时必须同时声明 `list.data_source`（或将列标为 `computed: true` 并明确后端来源），不得伪装为 schema 字段；不落库/不写回 `manager_id`；历史态不得读取 `manager_id`/`manager_employee_id` 投影代替。
  - 上级列在详情展示，列表可不重复展示或展示当前视图上级（如果视图树提供）。
- `list.filters`：`org_kind`（select，来自枚举）、`org_subtype`（select 级联）、`status`；不再提供 `org_type` 作为主筛选。
- `form`：
  - `org_kind`/`org_subtype` 级联（由平台 `value_help` 依赖/策略接口驱动，见 §5.5）；
  - `parent_id` 标注只读条件：`ORG_ADJUSTMENT_ENFORCED` 开启时只读并显示「请通过组织调整变更上级」+ 发起调整按钮；未开启时可直接编辑但提示「兼容期直写，将记入审计」；
  - 不展示 `manager_id`、`org_type`（或只读折叠）。
- `detail.tabs`：按 §4.5 增加 `roles`、`positions`、`permissions`（原 `permission_sets` + `permission_preview` 合并/保留）、`history`；保留 `members`（标注兼容）与 `party_relations`。
  - `readonly_aggregate` 端点扩展：`/api/v1/orgs/{id}/permission-config`（支持 `params_from_context: {as_of}`）；新增只读聚合 `org_structure_summary`（端点 `/api/v1/org-structure/orgs/{id}/summary`，支持上下文 `as_of`，返回 org_unit 数、岗位数、在岗人数、空缺岗位数、主负责人摘要）用通用 `readonly_aggregate`/`remote_table` 分区声明；**不得用 `customFetcher` 兜底新 org 分区**（存量 `party_relations` customFetcher 保持不动）。
  - 派生字段（`primary_manager`/当前视图上级/安全层级上级/as_of 标识）不混入 `detail.tabs[type=fields].fields` 伪装成 schema 字段：基本分区保留 schema 字段（`code/name/org_kind/org_subtype/status/parent_id/description`，`org_type` 兼容折叠），派生/汇总信息由声明式 `remote_table`/`readonly_aggregate` 分区端点承载；若确需整页外部详情数据，才声明 `detail.data_source`（否则 `validate_ui_view_config` 字段引用校验必须通过）。
- `ui_actions`：新增 `create_adjustment`（permission `org_adjustment:create`）、`open_hierarchy_admin`（permission `org_hierarchy:read`）；`create/export/import` 保持。

**新对象只读/管理入口配置（用于「层级管理」入口）**

- `org_hierarchy_def` / `org_hierarchy_version`：保持已声明的 `actions` / `ui_actions` / `action_runtime` / `seeds.permissions`；`ui_view_config` 补充列表列/详情、以及 `ui_actions` 的参数声明（§5.3）。
- `org_role_assignment`：`ui_view_config.list` 增加 `org_entity/org_id/role_code/assignee_type/assignee_id/is_primary/effective_from/effective_to/status`（已声明）；`ui_actions` 增加 `end`（需 `effective_to` 参数）与 `assign`（或在 tab 内打开分派弹窗）。
- `position_hierarchy_edge`：保持 `skip_generic_api: true`，本轮仅用于岗位树/人员 tab 的只读展示，不增加独立管理页（写动作经 service/调整单）。若后续开放，需新增参数化 `ui_actions` 与权限（已有 `position_hierarchy:write`）。

### 5.3 `ui_actions` 入参：复用现有 `detail.actions.input_fields`（不新增 params DSL）

**检查结论（2026-12-19）**：现有 `DetailPage.vue` 已内置业务动作入参弹窗：
- 读取 `ui_view_config.detail.actions[*].input_fields`（形状 `{field, label, type, required, options, default, placeholder}`）、`confirm_message`、`action`；
- 通过 `useBoAction.call` 调用 `POST /api/v2/action/{actionId}`（自动带 `source_doc_id`、`params`）；
- `configure` 已处理权限、`visible_when`、`available_actions`。

因此**不再新增 `ui_actions.params` 与独立 `ActionParamsDialog`**，统一复用 `input_fields` 与现有弹窗；本 spec 早期草案中的 `params:` 写法作废（实现时在 derivation 做 `params → input_fields` 兼容别名即可）。

`org_hierarchy_version.yaml` 声明示例（改为 `input_fields`）：

```yaml
ui_actions:
  publish:
    label: 发布
    icon: publish
    type: primary
    permission: org_hierarchy:publish
    action: org_hierarchy_version.publish
    visible_when: "status == 'draft'"
    confirm_message: 发布后将重建层级闭包，确认发布？
    input_fields:
      - { field: effective_from, label: 生效日期, type: date, required: true }
      - { field: change_note, label: 变更说明, type: text, required: false }
  end:
    label: 结束
    icon: event_busy
    type: danger
    permission: org_role:end
    action: org_role_assignment.end
    visible_when: "status == 'active'"
    input_fields:
      - { field: effective_to, label: 结束日期, type: date, required: true }
```

必须补齐的通用层缺口（详见 §13）：
1. `meta/core/ui_view_derivation.py::_action_item` 当前只保留 `id/label/variant/permission/action/endpoint/icon/method/visible_when`，会丢弃 `input_fields/confirm_message/dialog/position/http` 等；需原样透传（additive，不改变旧字段）。
2. `ensure_detail` 在当前显式 `detail` 含 `facets`/`section_tabs` 时直接返回，导致 org 显式 detail 的 `ui_actions` 永远进不了 `detail.actions`；需**增量合并**（只追加未存在的 action，不覆盖显式 actions/facets/sections）。
3. 无 `input_fields` 的 `ui_actions` 行为不变（直接调用）；无 `ui_actions` 的显式 detail 对象输出保持原样（字节级/结构级回归断言）。
4. 列表侧（toolbar/row）需要入参的动作：优先放详情分区/弹窗；若确需在列表动作上带参数，复用 `actions[*].input_fields` 并在 `useListActions` 增加通用入参弹窗（与 DetailPage 同 schema），不解析 `params`。
5. 校验：`validate_ui_view_config` 对 `ui_actions[*].input_fields` 做结构校验（字段名、type 白名单 `date/text/textarea/number/select/datetime`、options 形状、required 布尔）；业务校验仍归 service。

### 5.4 as_of / readonly 上下文传递

- 只读历史态属于页面上下文，不写回业务数据：
  - 组件层：`MetaListPage`/详情分区接收 `as_of` 与 `readonly` props（由页面注入）；
  - **“今天”唯一口径**：默认 `as_of=today` 与 `readonly` 判定使用平台统一日期服务/服务端业务日期（Asia/Shanghai），经 `today` provider 注入 `useHubViewContext`；组件禁止各自 `new Date()`。服务端始终是生效日期与只读校验的最终权威，前端 `readonly` 仅为提前禁用 UX；
  - 写动作（`ui_actions`、create/update/delete/batch）在 `as_of != today` 时统一禁用并显示 tooltip；
  - 后端只读查询接口显式接收 `as_of` 参数并返回 `{as_of, source_mode}`；legacy 不支持历史由接口返回 `NOT_SUPPORTED`/409 判定，前端不靠本地开关猜测；写接口不因页面传入 as_of 而改变（服务端不会信任前端只读标记）。
- 元数据可声明 `supports_as_of: true`（`ui_view_config` 或 schema 顶层保留键）用于列表/详情接口的只读查询；未支持 as_of 的对象在历史态展示当前值并标注「历史态仅支持支持版本的对象」。

### 5.5 分类级联（不新增第二份选项表）

- 方案 A（优先）：`org.yaml` 的 `org_subtype` 字段 `value_help` 增加 `depends_on: org_kind` + `value_filter` 由后端策略接口按 `org_kind` 过滤合法 subtype（数据来自 `org_domain.yaml` + 元数据枚举）；
- 方案 B（如 value_help 暂不支持依赖）：新增只读接口 `GET /api/v1/org-structure/domain-policy`，**纯委托读取 `org_domain.subtypes_by_kind(kind)` 的 code 集合**（不建表、不缓存副本、不返回 label；label 唯一由 `enum_type` 元数据解析），前端下拉按返回集合禁用非法项；服务端仍保留 `validate_org_classification` 最终校验。
- 禁止在 Vue/JS/新 YAML 内硬编码 `subtypes_by_kind`、`org_kind/org_subtype` 闭集或中文 label；`org_domain.yaml` 只声明组合/行为策略并校验 code 已注册到枚举元数据（不得复制值域清单）。

---

## 6. 后端接口契约

### 6.1 原则

1. 新建只读 facade `meta/api/org_structure_api.py`（Blueprint `org_structure_bp`，`url_prefix='/api/v1'`），随 `org_bp` 在 `meta/server.py` 注册；如 `app_builder` 工厂路径同时装配 API，须同步注册。
2. 全部委托既有 service：
   - `OrgHierarchyService`（`list_hierarchies` / `get_tree` / `list_versions` / `get_version` / `list_nodes` / `validate_draft` / 写动作）
   - `OrgRoleService`（`list_assignments` / `primary_manager` / 写动作）
   - `PositionHierarchyService`（`reports_by_type` / `reports_to` / `manager_of_position` / 写动作）
   - `OrgAdjustmentService`（列表/详情查询、动作）
   - `OrgScopeService` / `meta/core/org_scope.py`（legacy 子树解析，禁止新增递归 SQL）
   - `OrgService`（权限预览/聚合，只读）
3. 权限：每个端点显式 `@login_required` + `@require_permission(...)`；读权限码使用本轮已 seed 的 `org_hierarchy:read` / `org_role:read` / `position_hierarchy:read` / `org_adjustment:read` / `org:read`；HCM 对象沿用既有读权限码。不得直接查 `org_permission_sets`/`org_members` 等授权表（遵守 permission single-source 守卫）。
4. 租户隔离：所有查询使用 `tenant_condition(...)` 或 service 既有租户逻辑；返回 404 不泄露跨租户存在性。
5. 错误响应沿用平台 `error_response(message, code=..., status=...)`；业务错误码沿用 `ORG_HIERARCHY_*` / `ORG_ROLE_*` / `ORG_ADJUSTMENT_*`，不新增无谓错误码。
6. 读接口只读，无副作用；写操作一律走已注册 `action_runtime` service actions（`/api/v2/bo/<object_type>/<id>/actions/<action>`），不要在 facade 新增写端点。
7. **单一事实红线（facade 内）**：禁止新增递归 CTE（new 子树读 `org_hierarchy_closure`，legacy 仅调用既有单一 helper）；禁止直接查授权表或重算权限；禁止在 facade 维护第二份枚举/标签/计数口径；禁止以 `manager_id`/`manager_employee_id`/`position.reports_to_position_id` 等投影列作为历史事实或写源；所有读取返回单一 `source_mode`/`as_of` 口径。

### 6.2 端点清单

| # | 方法与路径 | 用途 | 权限 | 关键参数 | 返回 data |
|---|---|---|---|---|---|
| 1 | `GET /api/v1/org-structure/hierarchy/defs` | 层级定义列表（架构下拉） | `org_hierarchy:read` | `purpose?`, `status?`（默认 active），`scope_entity?` | `{items: [{id, code, name, purpose, scope_entity, is_default, status}], total}` |
| 2 | `GET /api/v1/org-structure/hierarchy/tree` | 用途/版本化层级树 | `org_hierarchy:read` | `view`(security/management/...), `hierarchy_id?`, `purpose?`, `as_of?`, `root_id?`, `depth?`, `search?`, `include_inactive?` | `{view, source_mode: new|legacy, as_of, hierarchy: {id, code, name, purpose, version_id?, version_no?, effective_from?}, nodes: [{id, entity_type, entity_id, parent_id, code, name, depth, badges, child_count, effective_from?, effective_to?}], total, truncated}` |
| 3 | `GET /api/v1/org-structure/hierarchy/versions` | 层级版本列表 | `org_hierarchy:read` | `hierarchy_id`, `status?`, `as_of?` | `{items: [{id, hierarchy_id, version_no, status, effective_from, effective_to, change_note, published_at}], total}` |
| 4 | `GET /api/v1/org-structure/hierarchy/nodes` | 指定版本节点列表（版本树） | `org_hierarchy:read` | `version_id`, `parent_id?`, `search?` | `{version_id, nodes: [...], total}` |
| 5 | `POST /api/v1/org-structure/hierarchy/scope-resolve` | 树选中范围 → 各对象过滤 ID 集 | 按目标对象任一读权限（服务端校验每个 target 的读权限；无权限目标不返回） | body: `{view, hierarchy_id?, purpose?, as_of?, selected_node_ids: [], include_descendants: true, targets: []}` | `{view, source_mode, as_of, targets: {<target>: {ids: [], count, truncated}}, empty}` |
| 6 | `GET /api/v1/org-structure/roles` | 组织角色分派列表（区间/as_of） | `org_role:read` | `org_entity?`(org/org_unit), `org_id?`, `role_code?`, `as_of?`, `include_inactive?`, `page/page_size` | `{items: [{id, org_entity, org_id, role_code, assignee_type, assignee_id, assignee_name?, is_primary, effective_from, effective_to, status}], total}` |
| 7 | `GET /api/v1/org-structure/position-tree` | 岗位汇报线树 | `position_hierarchy:read` | `position_id?`(root), `hierarchy_type?`(reports_to/matrix/project), `as_of?`, `depth?`, `search?` | `{hierarchy_type, as_of, nodes: [{position_id, id, code, title, parent_position_id, org_unit_id?, hire_status, status, incumbent_count, effective_from, effective_to}], total}` |
| 8 | `GET /api/v1/org-structure/org-units/tree` | 人事组织树（服务端组树） | 沿用 `org_unit` 读权限 | `security_org_id?`, `as_of?`, `search?`, `include_inactive?` | `{nodes: [{id, parent_id, code, name, org_type, status, security_org_id, manager_employee_id, child_count}], total}` |
| 9 | `GET /api/v1/org-structure/positions` | 岗位列表（按 scope/as_of） | `position_hierarchy:read` 或既有 position 读权限 | `org_unit_ids?`（逗号分隔）, `status?`, `hiring_status?`, `as_of?`, `page/page_size` | `{items: [{id, code, title, org_unit_id, org_unit_name?, reports_to_position_id, hiring_status, status, fte_capacity, headcount_limit, headcount?}], total}` |
| 10 | `GET /api/v1/org-structure/employees` | 人员/任职列表（按 scope/as_of） | 既有 employee/assignment 读权限 | `org_unit_ids?`, `position_ids?`, `as_of?`, `is_primary?`, `page/page_size` | `{items: [{employee_id, employee_no, name, org_unit_id, org_unit_name?, position_id, position_title?, assignment_type, is_primary, status, effective_from, effective_to}], total}` |
| 11 | `GET /api/v1/org-structure/adjustments` | 调整单列表（按 scope/as_of） | `org_adjustment:read` | `org_ids?`/`scope_entity?`, `status?`, `effective_from?`, `effective_to?`, `as_of?`, `page/page_size` | `{items: [{id, adjustment_no, title, effective_date, status, scope_entities, retry_count, last_error}], total}` |
| 12 | `GET /api/v1/org-structure/entity-versions` | 组织实体版本历史（时间线） | `org:read`（或对应实体读权限） | `entity_type`(org/org_unit/...), `entity_id`, `as_of?` | `{items: [{entity_type, entity_id, version_no, effective_from, effective_to, snapshot?, change_reason?, adjustment_id?}], total}` |
| 13 | `GET /api/v1/org-structure/orgs/{id}/summary` | 详情头部聚合 | `org:read` | `as_of?` | `{org_unit_count, position_count, incumbent_count, open_position_count, primary_manager: {...}|null, hierarchy: {...}}` |
| 14 | `GET /api/v1/orgs/{id}/permission-config`（扩展既有） | 权限预览增强 | `org:read` | `as_of?`（新增，可选） | 兼容原响应；新增 `security_path: [{org_id, name, code, relation}], source_trace: {...}, as_of, source_mode`（不改变原字段语义，旧调用方兼容） |
| 15 | `GET /api/v1/org-structure/orgs` | 组织列表（薄读 facade；按 scope/as_of 输出主负责人等派生列） | `org:read` | `org_ids?`/`id__in?`（scope 透传）, `org_kind?`, `org_subtype?`, `status?`, `search?`, `as_of?`, `include_history?`, `page/page_size` | `{items: [{id, code, name, org_kind, org_subtype, org_type, parent_id, status, member_count, primary_manager?, updated_at}], total}`；无上下文参数时行/total 契约与既有 BO 列表等价 |
| 16 | `GET /api/v1/org-structure/org-units` | 人事组织列表（薄读 facade；按 scope/as_of） | 沿用 `org_unit` 读权限 | `org_unit_ids?`/`id__in?`（scope 透传）, `status?`, `search?`, `as_of?`, `include_history?`, `page/page_size` | `{items: [{id, code, name, org_subtype?, parent_id, status, security_org_id, primary_manager?, updated_at}], total}`（`as_of != today` 不以 `manager_employee_id` 投影冒充历史负责人） |

> 路径中 `org-structure` 为 facade 命名空间；实现时可按平台路由风格统一为 kebab-case。
> **读模型声明原则**：每个 tab 的列表都由 `ui_view_config.list.data_source` 声明到上述端点（含 `org`/`org_unit`，薄读 facade 委托既有 query/service，不重写业务 SQL/权限/租户）；若现有通用 BO/查询接口已满足目标口径（尤其 `as_of` 有效任职/区间/跨实体派生），优先复用现有接口并在 YAML 做参数映射，**禁止在前端 adapter/壳组件补领域语义或用多请求拼装**；无法在通用查询表达时才由 facade 输出目标口径。端点 15/16 在无上下文参数时的输出必须与旧 BO 列表等价（契约测试锁定），避免灰度期回归。
> **口径与投影约束**：端点 8 的 `org_type`/`manager_employee_id` 仅为当前兼容字段（`as_of != today` 时不得返回/使用 `manager_employee_id` 作为历史负责人，历史负责人一律走端点 6 role assignment 按 `as_of` 求值并标注）；端点 9 的 `headcount`/空缺数与端点 13 的计数/空缺数均由后端 service/facade 聚合返回，前端不得基于分页列表求和或相减；`member_count`（`org_members` 兼容登录成员）与 `incumbent_count/headcount`（任职在岗）语义不同，不得互换。端点 5 输出 `ids: []` 为唯一空集协议，`-1` 哨兵仅由通用前端集中转换。

### 6.3 关键响应示例

层级树（端点 2）：

```json
{
  "success": true,
  "data": {
    "view": "security",
    "source_mode": "new",
    "as_of": "2026-12-19",
    "hierarchy": {
      "id": 1, "code": "security_default", "name": "安全层级",
      "purpose": "security", "is_default": true,
      "version_id": 3, "version_no": 2, "effective_from": "2026-01-01"
    },
    "nodes": [
      {
        "id": 10, "entity_type": "org", "entity_id": 10,
        "parent_id": null, "code": "HQ", "name": "总部",
        "depth": 0, "child_count": 2,
        "badges": {"org_kind": "legal_entity", "org_subtype": "company", "status": "active"}
      }
    ],
    "total": 1,
    "truncated": false
  }
}
```

范围解析（端点 5）：

```json
{
  "success": true,
  "data": {
    "view": "security",
    "source_mode": "new",
    "as_of": "2026-12-19",
    "targets": {
      "org": {"ids": [10, 11, 12], "count": 3, "truncated": false},
      "org_unit": {"ids": [20, 21], "count": 2, "truncated": false},
      "org_role_assignment": {"ids": [], "count": 0, "truncated": false}
    },
    "empty": false
  }
}
```

### 6.4 legacy / new 来源行为矩阵

| 能力 | `source_mode=new` | `source_mode=legacy` |
|---|---|---|
| 层级树（security/management） | 读 `org_hierarchy_*` + 闭包，按版本生效日 | 读 `orgs.parent_id`（security）/ `org_unit.parent_id`（management）兼容投影 |
| 层级树（reporting/procurement/establishment） | 读对应 purpose 默认层级；无 published 版本时返回空 + `hierarchy: null` | 返回 `EMPTY` + 提示「尚未切换/未发布该用途层级」 |
| as_of | 按 `as_of` 选覆盖该日期的 published 版本 | 忽略 `as_of`；若传非当天日期，返回 `NOT_SUPPORTED` 标记或 HTTP 409（见 §7.3），页面禁用日期选择 |
| 岗位汇报线 | 读 `position_hierarchy_edge`（按区间/as_of） | `reports_to` 可回退 `position.reports_to_position_id` 投影；matrix/project 无数据时返回空 |
| 角色分派 | 读 `org_role_assignment` | 读 `org_role_assignment`（若有回填）或返回空；展示 `source_mode` 徽标，不回退 `manager_id` |
| 权限预览 | 沿 security 层级给路径（兼容旧响应） | 走既有实现，不输出伪造 security_path（或标注 legacy） |
| 调整单 | 正常读写（受 `ORG_ADJUSTMENT_ENFORCED` 约束） | 列表可读（历史/草稿），写动作受开关与守卫限制 |

### 6.5 性能与限制

1. **服务端树**：一次返回全量扁平节点（字段裁剪，只返回展示必需字段）；`total > 2000` 时 `truncated=true` 并支持 `search`/`root_id` 分片；不得在接口内 N+1 查询子节点。
2. **scope-resolve**：基于 `org_hierarchy_closure`（new）或既有 `OrgScopeService`（legacy）一次算出子树；单次请求目标集上限 5 万 ID，超出 `truncated=true`；空集返回 `ids: []`，前端转哨兵 `-1`。
3. **列表接口**：统一 `page/page_size`（默认 20，上限 200）；禁止前端为单个 tab 循环拉全量（除树首屏外）；`org_unit`/`position`/`employee` 列表按 scope ids 过滤，禁止全表查询后前端过滤。
4. **缓存**：层级树按 `(view, hierarchy_id, as_of, tenant_id)` 可在服务层做请求内/短 TTL 缓存；发布/归档/调整生效后失效（沿用 service 事件或简单 TTL ≤ 60s）；前端按 `state_key` 缓存当前树，切换 tab 不重复拉树。
5. **权限预览**：保持既有接口语义与权限快照 0 差异目标；新增字段为增量，不改变原字段计算顺序。
6. **失败降级**：树接口失败显示错误态+重试，不回退到客户端全量旧表拉取（避免掩盖服务问题）；仅 `legacy` 模式显式走兼容树。

---

## 7. 交互与行为规格

### 7.1 左树选择语义

- 选择 = 勾选节点集合 ∪ 后代节点（`include_descendants: true`；`mode: direct` 时只取选中节点自身）。
- 未勾选任何节点 = 不调用 scope-resolve、右表不加范围过滤（显示全量，与现行组织页一致）。
- 勾选但 scope-resolve 返回空集 → 右表传 `empty_sentinel`（如 `-1`），确保显示空列表而非回退全量。
- 树节点单击选中/展开，勾选驱动右表；切换架构视图或 `as_of` 时清空勾选与解析结果，保留 `include_history`。
- 切换右 tab 时复用同一 scope 解析结果（若目标对象未在初次 targets 中则增量请求 scope-resolve）。

### 7.2 右表 scope 映射（由 `scope_resolve` 统一返回）

| 目标对象 | new 来源映射 | legacy 回退 |
|---|---|---|
| `org` | 选中节点对应 org id 集合（含子孙） | `OrgScopeService.expand_subtree`（orgs.parent_id） |
| `org_unit` | org scope → `org_unit.security_org_id` 命中；org_units 视图直接返回 org_unit 子树 | `org_unit.parent_id` 子树或 `security_org_id` 过滤 |
| `position` | org_unit scope → `position.org_unit_id`；岗位视图直接返回岗位子树 | `position.org_unit_id` / `reports_to_position_id` 子树 |
| `employee`（assignment） | org_unit scope → `assignment.org_unit_id` + `effective/as_of` + 主/兼岗 | 同左（assignment 区间字段） |
| `org_role_assignment` | org scope → `org_entity='org', org_id` | 同左；无记录返回空 |
| `org_adjustment` | 调整单明细涉及实体命中 scope（服务端 resolve） | 同左（不限来源） |

### 7.3 历史态（`as_of`）

- 进入条件：用户选择非当天日期，且当前视图 `source_mode=new`；否则提示并回退当天。
- 行为：
  - 顶部显示只读横幅：「正在查看 {as_of} 历史视图（只读）」；提供「回到今天」按钮。
  - 禁用：新建/编辑/删除/批量删除/导入/发起调整/角色分派写动作/权限集写动作；所有 `ui_actions` 写类型隐藏或禁用（按 `readonly` 统一处理，服务端仍会校验）。
  - 列表/详情/树/聚合按 `as_of` 返回历史数据；`include_history=false` 时隐藏已结束/停用区间（由接口过滤）。
  - 若 `as_of` 晚于当天（未来日期）：允许查看已发布/已审批的未来版本与生效计划（只读提示「未来视图」）；不允许通过页面写数据。
- `legacy` 来源：日期选择器禁用并显示说明；URL 携带非当天 as_of 时忽略并提示；不请求历史接口。

### 7.4 空态与降级态

| 场景 | 展示 |
|---|---|
| 某 purpose 无 active 默认层级或无 published 版本 | 左树空态：「该用途尚未发布层级版本」+ 有权限时显示「层级管理」跳转；不回退成 security 树 |
| `org_hierarchy_defs` 表未迁移（旧库） | 树接口返回 `source_mode=legacy` + 提示；页面可用旧树 |
| 组织无 `org_unit` 关联 | `positions` / `org_unit` tab/分区空态（「该组织暂无关联人事组织」），不报错 |
| 组织无角色分派 | `roles` 分区空态 + 分派按钮（有权限时） |
| 权限预览接口失败 | 分区内错误态+重试，不影响其他分区 |
| 无写权限 / 历史态 / 只读对象 | 按钮禁用并 tooltip 说明原因（无权限/历史视图/由调整单管理） |

### 7.5 动作与参数弹窗

| 动作 | 入口 | 参数 | 成功/失败行为 |
|---|---|---|---|
| 分派组织角色（`org_role_assignment.assign`） | `roles` 分区/列表 | `org_entity`（默认当前 org 实体）、`org_id`、`role_code`、`assignee_type`、`assignee_id`、`is_primary`、`effective_from`、`effective_to?` | 成功刷新 roles 分区 + 主负责人列；冲突/区间重叠按错误码提示（`ORG_ROLE_ASSIGNMENT_CONFLICT` 等） |
| 结束角色分派（`.end`） | roles 行动作 | `effective_to`（必填，≥ effective_from） | 刷新列表与主负责人投影 |
| 启用/停用角色分派 | roles 行 ui_actions | 无 | 失败提示错误码；停用后不删除 |
| 层级版本校验/发布/归档 | 层级管理/详情 history | `validate`: 无；`publish`: `effective_from?`、`change_note?`；`archive`: 无 | 发布成功刷新版本状态；失败展示 `ORG_HIERARCHY_*` 错误；发布需二次确认 |
| 新建层级草稿版本 | 层级管理 | `hierarchy_id`、`effective_from`、`copy_from_version?`、`change_note?` | 成功后进入草稿版本节点树（只读） |
| 组织调整 submit/approve/publish/cancel | 调整单详情/列表 | `cancel`: `reason?`；其余无 | 状态变化刷新；发布需确认生效日期 |
| 组织编辑（保存） | 详情/新建表单 | 按元数据表单 | 若包含版本化字段且开关开启 → 阻止并引导发起调整；分类冲突按 `ORG_DOMAIN_CONFIG_INVALID` / `ORG_CLASSIFICATION_*` 提示 |

- 统一确认：危险/终态动作（归档、取消、批量删除、停用）需确认弹窗；确认文案来自 UI 元数据或组件默认，不写死业务逻辑。
- 按钮可见性：由 `ui_actions.visible_when`（状态） + `permission` + 页面 `readonly`（as_of/历史）共同决定；读权限不足时整个 tab/入口不渲染。

### 7.6 详情分区联动

- 保存/动作成功后：刷新当前详情分区 + 相关列表行 + 树（若结构变化）+ 主负责人派生列；不整页刷新。
- 切换 `as_of`：详情抽屉保持打开并重载所有支持 as_of 的分区；不兼容的分区显示提示「该分区不支持历史视图，展示当前数据」。
- 组织改名/停用后：若当前树视图来自 new 来源且已发布版本已反映，刷新树并保留选中节点（按 entity_id 重定位）。

---

## 8. 单一事实 / 权限 / 兼容约束（不得违反）

1. **写入口唯一**：页面所有写操作只走已声明 service actions 或调整单；`org_hierarchy_def` / `org_role_assignment` 通用 CRUD 只读（本轮已加 `generic_api_mode: read_only` + `OrgMasterDataWriteGuardInterceptor` 兜底）；`org_hierarchy_version` / `position_hierarchy_edge` 保持 `skip_generic_api: true`。
2. **版本化字段**：`orgs.parent_id`、`org_unit.parent_id` 等经 `ORG_ADJUSTMENT_ENFORCED` 守卫；页面在开关开启时不得提供直接编辑；调整单生效由服务/作业完成，页面只展示 `as_of` 与状态。
3. **分类**：`org_kind` / `org_subtype` 唯一分类真源；`org_type` 只读投影；页面不得用 `org_type` 做分类过滤/判断，不新增第二份枚举表。
4. **负责人**：`org_role_assignment` 为负责人真源；`orgs.manager_id` / `org_unit.manager_employee_id` 是投影（仅当前视图只读兼容展示；历史/as_of 一律由 `OrgRoleService.primary_manager(as_of)` 求值，不得用投影冒充历史）；不得通过页面写 `manager_id` 或 `org_members.is_manager`。
5. **岗位汇报线**：`position_hierarchy_edge` 为真源；`position.reports_to_position_id` 仅只读投影；`assignment.manager_employee_id` 仅无岗位兼容快照，页面不得据此反推组织/岗位树。
6. **权限边界**：权限只认 security purpose 且 `can_grant_permission=true` 的 org 层级；`org_unit` 不挂权限；`org_role_assignment` 与岗位均不是权限来源，页面权限视角必须显式标注；不改变 resolver 来源顺序/生效口径（权限快照 0 差异）。
7. **成员**：`org_members` 作为兼容展示保留，不再扩展 `is_manager` 语义；招聘/调动后的成员投影由后端服务维护，页面不旁路写。
8. **元数据优先**：新增/调整 UI 先改 `meta/schemas/*.yaml` 与 `ui_view_config` 并过 `validate_ui_view_config`；不在 Vue 中硬编码枚举/状态按钮/视图形状；生成物由脚本生成，不手改。
9. **来源与范围唯一**：legacy/new 唯一由 `meta/core/org_hierarchy_scope.py` + `OrgHierarchyService` 判定并回传 `source_mode`；选中范围唯一由服务端 `scope-resolve` 计算（new 走闭包，legacy 走既有单一 helper）；页面不做来源分支、不自算子孙范围、不新增递归 SQL。
10. **计数/派生唯一**：`member_count`（兼容成员投影）、`incumbent_count/headcount`（任职在岗）、`open_position_count`（空缺，规则归后端）、`org_unit_count/position_count` 由后端聚合返回；前端不得由分页列表计算/相减；`org_type` 等投影列不得作历史/筛选/写源。
11. **元数据派生单一来源**：v1 `ui-meta` 与 v2 `ui-config`（含 `ui_actions` 合并、显式 detail 增量）必须共用 `ui_view_derivation` 同一派生函数，禁止任一出口另写规则；旧对象输出快照不变；`as_of` 默认“今天”统一由平台日期 provider/服务端业务日期提供。
12. **历史事实分源**：`org_entity_version`（实体字段历史）、`org_hierarchy_version`（层级结构版本）、`org_adjustment`（调整流程单）各自为唯一真源并由各自接口返回；禁止前端 diff/当前表推造历史或用调整单替代版本快照。

---

## 9. 灰度、开关与兼容

| 开关/配置 | 默认 | 作用 | 页面行为 |
|---|---|---|---|
| `ORG_HIERARCHY_SOURCE` / `ORG_HIERARCHY_SOURCE_<PURPOSE>` | `legacy` | 层级读写来源切换 | 读接口返回 `source_mode`；legacy 禁用 as_of/多 purpose new 树 |
| `ORG_HIERARCHY_WRITE_MODE` | `readonly` | 层级服务写入模式 | 写动作被服务拒绝时按错误码提示；页面不自行判断可写 |
| `ORG_ADJUSTMENT_ENFORCED` | `false` | 版本化字段直写守卫 | 开启：表单 `parent_id` 等只读 + 引导调整单；关闭：兼容直写提示 |
| `ORG_PROJECTION_ENFORCED` | `false` | 旧投影列直写守卫 | 页面不写投影列，仅只读展示 |
| `ORG_MGMT_MULTIVIEW_UI`（新增，建议） | `false` | 新视图上下文/多树/多 tab 灰度 | false：保持现行单树单 tab；true：启用 `hub.view_context` / `tree_views`（YAML 已声明则按开关） |
| 模块门控（party/hcm） | 既有 | party 分区/人事对象可用性 | 模块关闭时隐藏对应 tab/分区，不报错 |
| v629 迁移 | 必须应用 | 新增 15 个权限码镜像 | 未应用时动作按钮权限校验失败（部署前置检查） |

兼容策略：
- `hubOptions.resolveHubOptions` 先判断 `hub.tree_views` / `view_context` 是否存在且功能开关开启；否则走现行 `hub.scope` 单树逻辑（保证物料/区划/伙伴/日历/位置等 hub 页零回归）。
- 旧 `org.yaml` 的 `scope` 块保留作为 legacy 回退，不立即删除；待新路径稳定后另立任务清理。
- 旧详情 `permission_preview` 端点升级为增量字段，旧字段不变；旧 `members` 分区保留。
- URL 兼容：无 query 的旧链接直接进入默认视角（org + security_default + today）。

---

## 10. 实施切片（OM-UI）

> 通用约束：每切片独立 commit 并跑测试；改 schema 后按需运行 `sync_schema --generate`/`--generate --source postgresql`、`gen_capability_matrix`、`gen_uid_type_codes`、`gen_tenant_tables`、`masterdata_registry --generate`；不手改 generated；不修改 layering/tenant baselines。
> 分层约束：本切片表混合了通用能力与组织领域任务，实际实施必须按 §12 拆分为「通用能力提交」与「组织领域提交」；通用层文件不得 import 组织 service/出现 org 领域字面量，领域差异只通过 YAML 声明或注入回调表达。

### OM-UI-P0：只读查询 facade 与元数据契约

| 任务 | 内容 | 验收 |
|---|---|---|
| OM-UI-P0-1 | 新增 `meta/api/org_structure_api.py`（端点 1–13，§6.2），全部委托既有 service；在 `meta/server.py` 注册；权限装饰器 + 租户条件；复用 v629 权限码 | 新 API 单测（含权限 403/跨租户 404/legacy-new 切换/as_of 过滤/空集）；无新增递归 SQL（grep/守卫通过）；permission single-source 守卫通过 |
| OM-UI-P0-2 | 扩展 `GET /api/v1/orgs/{id}/permission-config` 增量字段（`as_of`、`security_path`、`source_trace`、`source_mode`），保持旧字段/权限快照 0 差异 | 既有权限预览测试全绿 + 新增字段测试；权限快照对比 0 差异 |
| OM-UI-P0-3 | 扩展 `ui_view_config.schema.json` 与 `validate_ui_view_config`：`hub.view_context` / `hub.tree_views` / `hub.scope_resolve` / `ui_actions.input_fields`/`confirm_message` / `list.data_source.params_from_context` / `detail` 的 `remote_table` 结构校验；未声明时旧页面通过 | `validate_ui_view_config` 全绿；注入违规 fixture 能被拒；现有 6 个 hub 页面零改动通过 |
| OM-UI-P0-4 | 元数据更新首批：`org.yaml` 声明 `view_context` + `tree_views` + `scope_resolve`（灰度开关默认关）；`org_hierarchy_version.yaml` / `org_role_assignment.yaml` 的动作改用 `input_fields`/`confirm_message`（publish/end 等）；通用层修 `ui_view_derivation` 透传/合并 | `validate_ui_view_config`、`declaration_gate`、`org_domain --check`、`masterdata_registry --check` 全绿；schema 解析快照一致 |

### OM-UI-P1：视图上下文栏 + 多视图树 + 右表多 tab

| 任务 | 内容 | 验收 |
|---|---|---|
| OM-UI-P1-1 | `hubOptions.js` 支持 `view_context` / `tree_views` / `scope_resolve` 解析；输出 `options.viewContext`、`options.treeViews`、`options.scopeResolve`；旧 `scope` 路径回归不变 | `hubOptions` 单测：旧 6 页面输出不变；新 org 配置解析正确；非法配置降级旧路径 |
| OM-UI-P1-2 | 通用树组件支持 `treeSource`（服务端树：`tree_endpoint` + 查询参数 + 搜索 + root_id 懒加载 + badges）；视图切换/as_of 重拉；保留 `HierarchyScopeTree` 向后兼容 | 组件单测/快照：多视图切换、勾选 scope-change、空态、错误重试、搜索 |
| OM-UI-P1-3 | 页面视图上下文栏（视角/架构/as_of/来源徽标/包含历史/只读横幅）+ URL/state_key 持久化 + 灰度开关 | 组件/E2E：切换视角与架构联动树与 tabs；as_of 非当天只读；legacy 禁用 as_of |
| OM-UI-P1-4 | 右表多 tab 接入 `scope_resolve` 结果（org/org_unit/position/employee/org_role_assignment/org_adjustment）；空集哨兵；tab 懒加载（未激活 tab 不请求） | E2E：勾选/取消树驱动各 tab 过滤；空集显示空列表；切换 tab 复用解析结果；性能首屏无全量循环拉取 |
| OM-UI-P1-5 | 列表列/筛选调整：新增只读主负责人派生列；`org_type` 折叠/标注；分类级联筛选（§5.5） | 元数据+单测；E2E：kind→subtype 级联；`hcm_org` 不在 org 下拉；`org_type` 不参与筛选 |

### OM-UI-P2：详情抽屉分区升级

| 任务 | 内容 | 验收 |
|---|---|---|
| OM-UI-P2-1 | 基本信息分区：当前视图上级/安全上级来源标注、主负责人（角色分派）、`as_of`、`org_type` 兼容折叠 | 组件/E2E：管理视图与安全视图上级分别正确；主负责人按 as_of 变化 |
| OM-UI-P2-2 | `roles` 分区：列表（按 as_of/状态）+ 分派/结束/启停动作（参数弹窗）+ 投影刷新 | E2E：分派主负责人后 `orgs.manager_id` 投影与详情一致；冲突错误展示；历史态禁用 |
| OM-UI-P2-3 | `positions` 分区：org_unit→position→assignment/employee 分段 + 在岗/空缺聚合 + 岗位汇报线子视图 | E2E：组织下岗位/人员数量与 scope/as_of 一致；空态正确；大列表分页 |
| OM-UI-P2-4 | `permissions` 分区：保留权限集；权限预览展示 security 继承路径/来源/as_of/边界说明 | 组件/E2E：继承路径展示；标注 org_unit 无权限/角色分派非权限来源；旧响应兼容 |
| OM-UI-P2-5 | `history` 分区：版本列表 + 实体版本时间线 + 关联调整单 + 查看版本树 | E2E：切换版本树只读展示；as_of 历史态时间线正确；跳转调整单 |
| OM-UI-P2-6 | `members` 兼容标注 + `party_relations` 回归 | 既有成员/伙伴 E2E 回归通过；文案/标注断言 |

### OM-UI-P3：调整单向导 + 层级管理页 + 动作参数弹窗

| 任务 | 内容 | 验收 |
|---|---|---|
| OM-UI-P3-1 | 复用现有 DetailPage `input_fields` 入参弹窗：扩展 `ui_view_derivation._action_item` 透传 `input_fields/confirm_message`、`ensure_detail` 增量合并 `ui_actions` 到显式 detail.actions；`params → input_fields` 兼容别名；列表侧动作必要时复用同 schema | 后端单测：显式 detail 旧输出零变化；org 动作进入 detail.actions；date/text/select/required 弹窗可用；取消不调用；`validate_ui_view_config` 校验 |
| OM-UI-P3-2 | 组织调整创建向导（基本→调整项→草稿）+ 调整单详情动作（submit/approve/publish/cancel） | E2E：草稿→提交→审批→未来生效→publish 状态流；未到日期保持 approved；失败显示 last_error/retry；权限按钮 |
| OM-UI-P3-3 | 编辑表单 `parent_id` 只读化（开关开启）+ 发起调整引导；分类级联表单 | E2E：开关开时表单不可改 parent，引导创建调整单；开关关时兼容保存带提示；非法 kind/subtype 被前端阻止/后端拒绝 |
| OM-UI-P3-4 | 「层级管理」只读页（defs/versions/nodes 树 + activate/deactivate/validate/publish/archive 参数动作） | E2E：新建草稿版本→校验→发布→归档；read_only 列表/详情可读不可改；无权限不可见 |
| OM-UI-P3-5 | 详情「层级与历史」增加版本树查看（`as_of` 选择版本） | E2E：历史版本树只读；切换 as_of 与版本树一致 |

### OM-UI-P4：收尾、性能与全量回归

| 任务 | 内容 | 验收 |
|---|---|---|
| OM-UI-P4-1 | 性能：树/scope-resolve/列表缓存与分页；大组织（≥900 org / 5000 position）压测；首屏请求预算 | 首屏请求数/tree 行数受控；无全量循环拉取；p95 达标（在测试环境记录基线） |
| OM-UI-P4-2 | 权限/租户/守卫回归：动作权限码、跨租户、历史态、只读对象、单一事实守卫、permission single-source | 相关后端/前端测试全绿 |
| OM-UI-P4-3 | E2E 回归套件（组织管理多视角）：legacy 模式 + new 模式 + 灰度开关 off/on + 空态/错误态/无权限 | E2E 全绿；无硬编码枚举/状态按钮扫描命中 |
| OM-UI-P4-4 | 文档与清理：更新用户指南/发布说明；评估移除 `hub.scope` 旧块与 `paginate_all`（另立任务） | 文档更新；遗留项登记 |

---

## 11. 测试与门禁

### 11.1 后端单测/集成（通过 `python D:/filework/test.py --root D:/filework/after-sales-worktree --file <path>`）

- `meta/tests/api/test_org_structure_api.py`（新增）：端点 1–13 正常/权限 403/跨租户 404/非法参数 400/`source_mode` 矩阵/`as_of` 历史与未来日期/空集哨兵/截断标记；`OrgHierarchyService`/`OrgRoleService`/`PositionHierarchyService` 委托断言（mock 或真实内存库）。
- `meta/tests/api/test_org_permission_config_as_of.py`（新增或扩展既有 org 权限测试）：增量字段 + 旧字段兼容 + 权限快照 0 差异。
- `meta/tests/test_org_domain_metadata.py` / 组织元数据测试：`hub.view_context`/`tree_views`/`scope_resolve`、`ui_actions.input_fields`、分类级联配置合法；无硬编码第二份枚举。
- 既有回归：org/role/position/adjustment 服务测试、generic_api_mode 测试、permission single-source、declaration_gate、validate_ui_view_config。

### 11.2 前端单测/组件（Vitest）

- `hubOptions.spec.js` 扩展：新配置解析、旧配置回归、非法配置降级。
- 树组件：服务端树加载、视图/as_of 切换、搜索、勾选/effective、空态/错误态、懒加载 root_id。
- 视图上下文栏：perspective/architecture/as_of 联动、只读态禁用、URL/state_key 持久化。
- 动作参数弹窗：各参数类型、必填校验、提交 payload、取消。
- 详情分区：角色分派列表/动作、岗位人员分区聚合展示、权限预览来源路径/边界说明、历史分区时间线/版本树。
- 硬编码扫描：无第二份枚举 label/选项表、无状态按钮硬编码（沿用现有前端扫描规则）。

### 11.3 E2E（Playwright CLI；浏览器验证遵循项目规则）

1. 组织视角：默认 security 树加载 → 勾选节点 → 右表 org/org_unit/role 过滤一致 → 新建分类（kind 切换级联 subtype）→ 保存后列表分类正确。
2. 多架构：切换 management/reporting/position 视图，树节点与来源徽标正确；切换回 security 保留/恢复上下文。
3. as_of：选择过去日期 → 树/列表/详情只读横幅 → 写按钮禁用 → 回到今天恢复；legacy 模式禁用日期选择。
4. 角色分派：在 roles 分区分派主负责人（参数弹窗）→ 详情主负责人与投影一致 → 停用/结束按日期生效 → 历史态正确。
5. 岗位/人员：岗位视角树（reports_to）+ 组织详情 positions 分区展示在岗/空缺/人员；空态。
6. 权限视角：security 继承路径/来源追溯展示 + 边界说明；权限集关联正常。
7. 调整单：发起调整（移动上级）→ 提交/审批 → 未来生效日期保持 approved → 发布/生效后树与 `as_of` 正确；`parent_id` 表单只读引导。
8. 层级管理：创建草稿版本→校验→发布→归档（参数弹窗）；只读对象无写入口。
9. 兼容回归：旧 6 个 hub 页面（物料/区划/位置/业务伙伴/日历/计量单位组）布局/过滤无变化；旧成员/伙伴分区正常。

### 11.4 元数据/工程门禁

- `python -m meta.tools.validate_ui_view_config`
- `python -m meta.tools.declaration_gate`（既有 expense 基线除外）
- `python -m meta.tools.org_domain --check`
- `python -m meta.tools.masterdata_registry --check`
- `python -m meta.tools.gen_capability_matrix --check`
- `python -m meta.tools.sync_schema --check --against snapshot`（仅确认无新增漂移）
- `python scripts/gen_specs_index.py --check`（新增文档后重生成索引）
- 前端 lint/build（按项目脚本）与 E2E 回归。

---

## 12. MOMP 分层归属（通用能力层 vs 组织领域层）

> 依据现有 MOMP pattern：`MultiObjectHubPage`（解析 `hub` 配置）→ `MultiObjectManagementPage`（壳：左树 + tabs + 列表 + 详情）→ `useMultiObjectPage`（状态与过滤）→ `MetaListPage`（列表/详情/动作）→ `ObjectPage`/`DetailPage`（详情分区）；共享能力通过 `options.scopeTree` / `options.filterStrategies` / `options.scopeAdapter` / `options.fetcher` / `customFetcher` / `slot` 注入，**通用组件零对象硬编码**（见 `hubOptions.js` 注释与 `MultiObjectManagementPage.vue` 的 scopeTree 注入）。

### 12.1 判定原则

1. **可被其他 hub/MOMP 页复用的机制 → 通用能力层**：不包含 org/party/item/region 等任何对象词；行为由声明或注入回调驱动。
2. **只对组织域成立的语义 → 组织领域层**：purpose/security 继承、legacy/new 来源、org_unit↔org 映射、岗位汇报线、角色分派/调整单、org_kind/org_subtype 策略与权限边界。
3. **通用层禁止领域分支**：不得在通用组件/工具中出现 `if (objectType === 'org')`、`if (purpose === 'security')`、`org_hierarchy` 等硬编码；领域差异只能来自 YAML `ui_view_config` 声明、注入的 adapter/fetcher，或领域层自己的组件。
4. **后端分层**：`meta/core` 不得 import `meta/services`（既有 layering 契约）；通用契约/校验只放 `meta/core`/`meta/tools`；组织树/as_of/权限口径逻辑放 `meta/api/org_structure_api.py` + `meta/services/org_*` / `position_hierarchy_service` / `org_adjustment_service`，不写进通用 core/工具。
5. **默认开关属于平台层，启用配置属于领域层**：通用能力用平台特性开关灰度；组织页是否声明 `view_context` / `tree_views` 由 `org.yaml` 领域元数据决定，未声明时其他 hub 页面零影响。

### 12.2 通用能力层（平台 / MOMP / 元数据工具）

| 能力 | 层内落点（现有/计划） | 通用契约/职责 | 不得包含 |
|---|---|---|---|
| 视图上下文能力 | `src/composables/useViewContext.js`（新增）、`MultiObjectManagementPage.vue`、`hubOptions.js` | 解析 `hub.view_context`：perspective/architecture/as_of/include_history 状态、URL/stateKey 持久化、只读历史态与写动作禁用传递（provide/inject）、context 变更事件 | 不允许出现具体 purpose/对象名/权限码；具体选项由 YAML 传入 |
| 多树源容器 | 扩展 `HierarchyScopeTree` 或新增 `RemoteHierarchyTree`；`options.scopeTree` 支持 `treeSource` | 调用声明式 `tree_endpoint`（参数由 `tree_views` 声明映射）、渲染 `nodes`（id/parent_id/label/code/badges/child_count）、搜索/root_id 懒加载/空态/错误重试 | 不内置 org 树/legacy `parent_id` 判断；来源分支只在服务层（响应 `source_mode`），前端只按响应展示 |
| scope 解析管线 | `MultiObjectHubPage.vue` 现有 `runBridges` 泛化 + `scope_resolve` runner（建议抽 composable） | 监听勾选 → 调用声明的 `scope_resolve.endpoint` → 把 `targets[obj].ids` 写入 filterStrategies 使用的响应式容器；空集哨兵；请求序号防竞态；失败降级策略按声明 | 不实现闭包/祖先 SQL、不硬编码 org/org_unit 映射；服务端解析逻辑归领域 |
| 列表远程取数 | `MetaListPage` 已有 `options.fetcher`；补充通用能力：把页面 `as_of/readonly` 上下文注入 fetcher params | 统一分页/排序/过滤参数传递、加载/空/错误态、只读态禁用 inline edit/写按钮 | 不写具体 endpoint 拼接；filters→请求参数映射由领域声明/fetcher 适配器提供 |
| 详情分区通用原语 | `DetailPage/detailSections.js` + `ObjectPage/sectionRegistry.js` + `ReadonlyAggregateSection` | 扩展通用只读分区能力：① `readonly_aggregate` 支持 `as_of`/只读上下文透传；② 可选新增 `remote_table`/`related_list` 通用分区（metadata：endpoint/query/columns/row_key/pagination/as_of/readonly） | 不在通用分区内写角色/岗位/权限判断；不把 `org_*` 分支加进 `AssociationSection.vue` |
| 动作入参与执行 | 复用 `DetailPage.vue` 既有 `input_fields` 弹窗 + `useBoAction`（`POST /api/v2/action/{actionId}`）；补齐 `ui_view_derivation` 透传/合并与列表侧复用同 schema；新增只读/历史上下文门控 | 解析 `input_fields`（date/text/number/select 等）、必填/默认/确认/组 payload；权限/只读禁用；错误码展示；刷新协调 | 不新增第二套 params DSL/独立弹窗组件；不硬编码动作参数业务语义（由 YAML/service 解释） |
| 分类级联机制 | 表单/SearchHelp 通用组件 + `value_help` 支持 `depends_on`（或通用 `remote options` 适配） | 按依赖字段动态过滤/禁用选项、清空非法值 | 不内置 org_kind/org_subtype 矩阵；策略数据归领域 |
| 元数据契约与校验 | `meta/tools/ui_view_config.schema.json`、`validate_ui_view_config.py`；必要时 `meta/core/declaration_schema.py` | `hub.view_context` / `hub.tree_views` / `hub.scope_resolve` / `ui_actions.input_fields`/`confirm_message` / `list.data_source.params_from_context` / `detail.remote_table` 结构校验、id 唯一、type 枚举、旧配置兼容 | 不写 org 专属校验分支；不校验领域矩阵（由 `org_domain --check` 负责） |
| 通用前端守卫与测试 | `src/components/business/MultiObjectManagementPage/__tests__`、`hubOptions.spec.js`、`src/composables/__tests__` | 覆盖旧 6 个 hub 页面零回归、新契约解析、通用组件行为（参数弹窗/树源/as_of 只读/scope runner） | 不依赖 org 元数据/服务；测试用通用 fixture |
| 平台特性开关 | `config`/环境变量开关（如 `HUB_VIEW_CONTEXT_ENABLED`，名称另定） | 控制通用能力是否启用；未启用时走现行路径 | 不识别 org 业务开关（`ORG_HIERARCHY_*` 属领域） |

### 12.3 组织领域层（org domain）

| 能力 | 层内落点（现有/计划） | 领域职责 | 备注 |
|---|---|---|---|
| 页面声明配置 | `meta/schemas/org.yaml`（`hub.view_context` / `tree_views` / `scope_resolve` / tabs / detail / columns / filters / form / `ui_actions.input_fields`） | 声明视角、架构树用途、对象 tab、分区、动作入参、分类级联依赖、动作权限码 | 通用组件只消费声明；不新增 org 专属 Vue 壳 |
| 只读查询 facade | `meta/api/org_structure_api.py`（新增，委托 org services） | 端点 1–13：层级 defs/tree/versions/nodes、scope-resolve、roles、position-tree、org-units、positions、employees、adjustments、entity-versions、org summary | 权限装饰器/租户条件复用平台契约；业务口径全在本层 |
| 层级/source 口径 | `meta/core/org_hierarchy_scope.py`、`meta/services/org_hierarchy_service.py` | `source_mode` legacy/new、默认层级选择、版本 as_of 覆盖、闭包子树、legacy 回退计算并写入响应 `source_mode/hierarchy` | 页面不做来源判断；legacy 行为/错误关闭在服务层 |
| 角色分派/岗位/调整单语义 | `org_role_service.py`、`position_hierarchy_service.py`、`org_adjustment_service.py` | as_of 区间查询、primary manager、岗位汇报树、调整单范围解析、生效版本与错误码 | 写动作由已有 `action_runtime` service actions 承载 |
| 权限预览与边界 | `meta/api/org_api.py`（`/orgs/{id}/permission-config` 增量）+ `OrgService`/权限 helper | `security_path`、`source_trace`、as_of 口径、权限快照 0 差异；标注 org_unit 无权限/角色分派非权限来源 | 不允许通用层拼权限来源；不查授权表旁路 |
| 分类策略与级联数据 | `meta/config/org_domain.yaml`、`meta/core/org_domain.py`、`meta/schemas/org.yaml`；必要时 `GET /api/v1/org-structure/domain-policy` | kind→subtype 合法矩阵、hcm_org 归属、校验错误码；只返回 code（label 走枚举元数据） | 通用层只消费依赖字段机制 |
| 动作声明与参数映射 | `org_hierarchy_def.yaml` / `org_hierarchy_version.yaml` / `org_role_assignment.yaml` / `org_adjustment.yaml` 的 `actions` / `ui_actions.input_fields` / `action_runtime.arg_map` | 参数到 service 方法的映射、错误映射、权限码绑定；写动作业务校验 | `ui_actions.input_fields` 的 `select` 选项如引用枚举，只引用元数据枚举 code |
| 权限码与迁移 | `v629__org_domain_actions_permissions.py`、`meta/tests/test_org_domain_*.py` | 新增权限码镜像、领域回归测试 | 通用层不感知具体权限码 |
| 领域前端（尽量少） | 优先通过 `org.yaml` 声明式通用分区（`remote_table`/`readonly_aggregate`）+ 端点完成；确需定制时放 `src/components/business/org/`，**不新增 `customFetcher` 分支**（存量 `party_relations` 冻结） | 复杂复合展示的领域适配；不回写通用组件 | 若仅为 org 专用且无法声明化，须先评审通用能力缺口，避免其他对象复用误伤 |
| 领域测试与 E2E | `meta/tests/api/test_org_structure_api.py`、org 元数据/服务测试、org-management E2E 场景 | legacy/new 矩阵、as_of、权限/租户、调整单流程、分类级联、org 页面回归 | 通用能力测试在平台目录，互不混放 |

### 12.4 现有扩展点复用 vs 新增（避免重造轮子）

| 需求 | 现有可复用扩展点 | 是否新增通用能力 | 说明 |
|---|---|---|---|
| 左树注入 | `options.scopeTree.component/props/events` | 是（通用树源 `treeSource` 契约） | 保持 `HierarchyScopeTree` 兼容，org 不写专用树组件 |
| 树选择→右表过滤 | `options.filterStrategies` + `options.scopeAdapter` + `hubOptions.js` 的 `bridge` | 是（`scope_resolve` runner 泛化 `runBridges`） | 后端 `scope-resolve` 是领域实现；前端 runner 是通用机制 |
| 右表自定义数据源 | `MetaListPage` 的 `options.fetcher`（已在 `useMetaListPage.js:82` 透传） | 小增强（把页面 context/as_of/readonly 统一注入 fetcher 参数） | 各 tab 的 fetcher 适配器由 org 领域提供或声明式 endpoint |
| 详情分区只读展示 | `readonly_aggregate`（endpoint 注入）+ `customFetcher`（`AssociationSection`） | 是（新增通用 `remote_table`/`related_list` 分区；新 org 分区一律用它，存量 `customFetcher` 冻结） | org 的 roles/positions/history/summary 用通用远程/聚合分区 + endpoint；不把 `org_*` 分支塞入 `AssociationSection.vue` |
| 动作按钮与权限 | `ui_actions` + `visible_when` + permission + 现有 DetailPage `input_fields` 弹窗 + `useBoAction` 执行链 | 小增强（`ui_view_derivation` 透传 `input_fields/confirm_message` 并增量合并；readonly/context 门控；列表侧按需复用同 schema） | 参数业务含义与 service 校验归领域；不新增 params DSL |
| 表单分类级联 | `value_help` + 枚举元数据 | 是（`depends_on`/远程 options 依赖机制） | `org_domain.yaml` 策略是领域真源；不得前端硬编码 |
| 元数据校验 | `ui_view_config.schema.json` + `validate_ui_view_config` | 是（新契约键结构校验） | 领域枚举/策略校验由 `org_domain --check` 承担 |
| as_of/历史语义 | 页面上下文 + 通用请求参数透传 | 是（只做上下文与只读态机制） | `as_of` 如何影响版本/区间/来源是领域 service/API 语义 |

### 12.5 拆分提交与审查清单

- **通用能力提交**（建议先做、独立测试）：
  1. `hubOptions`/`useViewContext`/树源组件/scope runner/复用 `DetailPage` `input_fields` 弹窗并补 `ui_view_derivation` 透传与合并/通用 `remote_table` 分区/`useListQuery` context 参数注入；
  2. `ui_view_config.schema.json` + `validate_ui_view_config.py` 契约扩展；
  3. 通用组件单测（旧 6 hub 页面回归 + 新夹具）。
- **组织领域提交**（依赖通用契约）：
  1. `org_structure_api.py` + 权限/租户/legacy-new/as_of 单测；
  2. `org.yaml` 与相关 schema 的 `ui_view_config` / `ui_actions.input_fields` 声明；
  3. 组织详情分区 endpoint 适配（优先复用通用远程分区）、调整单向导和层级管理入口（由声明驱动）；
  4. 领域 E2E。
- **Review 红线**：
  - 通用层 diff 中若出现 `org` / `org_unit` / `security` / `manager` / `position` 等领域字面量或 import `meta.services.org_*`，直接驳回；
  - 领域层若复制通用组件（新建 OrgManagementPage.vue 壳、独立树/列表实现），直接驳回；
  - `ui_view_config` 中出现前端第二份枚举 label/选项表，或新增 `customFetcher` 分支塞进通用共享组件，直接驳回。

---

## 13. MOMP 回归检查与细化实现方案（实施前必读）

> 本章基于对 worktree 现有 MOMP 代码的逐文件核查（2026-12-19），把前文章节落成具体改动点、运行时状态契约、灰度与回归门禁。**实现顺序：先通用层纯函数/契约与测试，再通用组件，再组织领域声明与接口；每一步都必须先让旧路径 golden 测试通过。**

### 13.1 核查结论：MOMP 共享面与真实调用链

| 模块 | 已核实事实（影响实现方式） |
|---|---|
| `MultiObjectHubPage.vue` | 1) 通过 `metaService.getUIConfig(objectType)` 读 **v2** `/api/v2/meta/<obj>/ui-config`（10min 缓存）；2) 调 `resolveHubOptions(hub, { menuCode, bridgeIds })` 得到 `objectTypes/options/bridges`；3) bridge runner：watch `bridges` + `scopeIds[scopeKey].effective`，异步写 reactive `bridgeIds`（`null/undefined`=未选全量、`[]`=空集哨兵），带 `bridgeSeq` 竞态保护与失败回退全量；4) 把 options 传给 MOMP，并把 `refreshCoordinator` 注入 page；听 `@toolbar-action refresh` 调 `pageRef.refresh`。 |
| `MultiObjectManagementPage.vue` | 1) `page = reactive(useMultiObjectPage(props.objectTypes, props.options, coordinator))`；2) 左树 `<component :is="options.scopeTree.component || RelationScopeTree" :key="scopeTreeKey" v-bind="scopeTreeProps" v-on="scopeTreeEvents">`；`scopeTreeProps` 追加 `scopeIds`（及 `versionId` 等，除非 `disableVersionContext`）；`scopeTreeEvents` 追加 `scope-change → page.handleScopeChange`；3) 顶部 `GlobalToolbar`（`#actions` 只有“切换图表”、`#chart-config`），`onGlobalAction` 才转发 `toolbar-action`；4) tabs 行用 `page.tabs` + `#tabsExtra` slot；每个 `visitedTabs` 挂一个 `MetaListPage`（`v-show` 保活，仅首次激活挂载），传 `:initial-filters="page.combinedFilters"`、`:options="listOptions"`、detail/dialogs 开关；`metaListPageRefs` 按 tab 名保存 ref，`activeMetaListPage` 取当前；5) `watch(() => page.combinedFilters)` → `activeMetaListPage.setContextFilters(newFilters)` + 若未开 `VITE_FEATURE_SCOPETREE_FILTERSOURCE` 则 `coordinator.refreshAll()`（会刷新所有已挂载 MetaListPage）；6) `onBeforeRouteLeave` 调 `page.saveStateForDiagram()`；`provide('mompViewMode')`/`refreshCoordinator`；7) **同一组件被 `src/views/SystemManagement/ArchDataManagement.vue` 直接使用**（版本上下文 + `RelationScopeTree` + 图表模式 + 快捷键/调试），组织页不是唯一调用方。 |
| `hubOptions.js` | `resolveHubOptions` 校验：`object_types` 非空；`scope.type` 仅允许 `hierarchy`（否则 `return null` 由调用方回退通用列表）；`scope_key` 必须在 `object_types` 内（否则 return null）。`buildFilterStrategies`：`filters.<obj>.bridge` 读 `bridgeIds[obj]`（null/undefined→不改 filters；[]→`${target_field}__in='-1'`）；否则普通 scope 读 `scopeIds[scopeKey].selected/effective`（空→不改 filters 即全量；`mode: direct` 只取 selected）。`buildScopeProps` 输出树组件 props；`scopeAdapter.handleScopeChange(scope, ctx)` 写 `scopeIds[scopeKey]` 的 selected/effective。 |
| `useMultiObjectPage.js` | 1) `scopeIds` 只按 `objectTypes` 初始化；`scopeAdapter` 缺省实现空目标静默 return；2) 过滤优先级：`filterStrategies[type]` > `customFilterBuilders[type]` > 默认 hierarchy/association 过滤；3) `combinedFilters` 仅计算**当前 activeTab** 的过滤；4) 状态保存/恢复（图表切换）：保存 `activeTab/scopeIds/tabFilters/versionId` 等，恢复时回写 `scopeIds` 与 `tabFilters`；5) `config.stateRestoreKey`、版本上下文开关、`filterFlow` 等通用机制。 |
| `MetaListPage` / `useMetaListPage` | 1) `useMetaListPage.js:82` 在 setup 时把 `props.options.fetcher` 作为 `config.fetcher` 传入 `useMetaList`（**只取一次，不是响应式重取**）；2) 支持 `options.initialFilters/setContextFilters/autoLoad/...` 及已暴露/可暴露的 `refresh/loadList`；3) 详情通过 `MetaListDialogs` 渲染 `DetailPage`（`enableDetailPage`）。 |
| `useListQuery.js` | 1) `loadList` 中 fetcher 优先级：`config.fetcher` → 若 `metaConfig.list.data_source` 存在则 `buildFetcher(declared)` → 否则 `boService.query(objectType, params)`；2) `buildFetcher`（`metaResourceService.js:115`）已支持 `url/method/items_path/total_path/params_map` 与 `extraParams`（可为函数！），返回 `{success,data:{items,total}}`；3) params 由分页/排序/过滤/contextFilters 构建（`_buildQueryParams`）；4) **结论：各 tab 的自定义只读列表接口已可用对象自身 YAML 的 `list.data_source` 声明，无需给 MOMP 新增 per-tab fetcher 机制**，只需新增“视图上下文参数注入”。 |
| `DetailPage.vue` | 1) `entityMeta` 来自 v2 ui-config（`metaService.getUIConfig`，含 `ui_view_config.detail`）；2) 已存在业务动作参数弹窗：读取 `detail.actions[*]` 的 `input_fields/confirm_message/action`（`DetailPage.vue` 约 L87–180、L393–419），`useBoAction.call` → `POST /api/v2/action/{actionId}`；3) `computedActions` 综合 permission、`visible_when`、`available_actions`；4) 详情分区由 `detailSections.js` 解析：支持显式 `section_tabs`/`facets`、`readonly_aggregate`、`association`（`customFetcher`）/facets 注册组件；5) `ReadonlyAggregateSection.vue` 支持注入 `fetchFn`，但内嵌 `/orgs/` 特判与固定 `endpoint` 取数。 |
| 后端元数据 | 1) v2 `/api/v2/meta/<obj>/ui-config`：`bo_framework.get_ui_config` 使用 loader 的 `ui_view_config` → `ensure_detail` → `_inject_actions` → 缓存于 registry（schema 改动后需清缓存/重启；测试注意）；2) `ui_view_derivation.ensure_detail`：**显式 detail 含 `facets` 或 `section_tabs` 时直接原样返回**（因此显式 detail 的 `ui_actions` 不会进入 `detail.actions`）；缺省时 `derive_detail` 才用 `_action_item` 从 `ui_actions` 派生；3) `_action_item` 现仅保留 `id/label/variant/permission/action/endpoint/icon/method/visible_when`，**丢弃 `input_fields/confirm_message/dialog/position/http` 等**；4) v1 `/api/v1/meta/<obj>/ui-meta`：`_list_block`/`_form_block`/`_detail_block`，`_action_to_dict` 原样保留 dict 字段；`_detail_block` 目前不返回 `actions`，`ui-meta` 合并动作主要来自 `list.actions`；5) `org.yaml` 有显式 `detail`（`section_tabs`），所以当前 org 的 `ui_actions` 不会被自动映射进详情动作。 |
| 现有测试 | `src/components/business/MultiObjectHubPage/__tests__/hubOptions.spec.js`、`MultiObjectManagementPage/__tests__/MultiObjectManagementPage.spec.js`、`src/composables/__tests__/useMultiObjectPage.spec.js` 覆盖旧行为（mock `scopeIds` reactive、bridge、scopeAdapter、filters、state restore）；后端 `meta/tests/service/ui/test_ui_detail_derivation.py`、`meta/tests/service/detail/test_detail_derivation_samples.py` 覆盖 detail 派生/显式 detail 保留。**注意：本轮尝试在 worktree 运行 vitest 失败（`node_modules` 未安装、`vitest/config` 无法解析），实施前需在依赖就绪环境（或按项目规则安装依赖后）先跑通并记录基线。** |

### 13.2 回归风险清单

| # | 风险 / 触发点 | 影响范围 | 规避设计（必须落实到实现） | 必测回归 |
|---|---|---|---|---|
| R1 | `hubOptions.js` 新逻辑改变旧配置输出（字段多出/顺序/校验更严） | 所有 6+ hub 页面（物料/区划/位置/业务伙伴/日历/单位等） | 新键仅在 `hub.view_context` 等声明存在时启用；旧分支逐行保留；测试读取所有现有 hub YAML 作为 fixture 做 golden deepEqual | 全量旧 hub fixture 解析输出与改前一致 |
| R2 | `MultiObjectManagementPage` 被 ArchDataManagement 复用（版本上下文/RelationScopeTree/图表/快捷键） | 系统管理-架构数据管理 | 新 UI 严格由 `options.viewContextConfig?.enabled && options.treeViews` 控制；未启用时不渲染上下文栏、不改 `scopeTreeProps/Events`、不改 GlobalToolbar、不改 version context 注入、不改 `scopeTreeKey` 规则；现有 `mompViewMode`/chart/refreshCoordinator 契约不动 | MOMP 组件单测 + ArchData 页面冒烟（版本切换、图表切换、树选择、快捷键） |
| R3 | 新树视图 `scopeKey` 不在 `objectTypes`，`scopeIds[scopeKey]` 未初始化 → scopeAdapter 静默丢弃选择 | 新多架构树 | `hubOptions` 新分支产出 `options.scopeKeys = objectTypes ∪ 所有 view.scopeKey`；`useMultiObjectPage` 按 `scopeKeys` init（缺省=objectTypes，旧 keys 完全一致）；解析时校验 view.scopeKey 在 scopeKeys 否则报错禁用该 view；旧 `scopeAdapter` 不变 | 单测：旧 scopeIds keys 不变；新 view scopeKey 正常写入/清空 |
| R4 | scope-resolve 异步竞态/失败回退全量 → 选中后短暂或永久展示全量数据 | 组织页数据可见性/性能 | 新 `scopeResolveState` 显式状态机 `idle/pending/ready/error` + `seq`（仿桥接 seq）；选中变化同步置 `pending`（filter strategy 输出空集哨兵而非全量）；过期响应丢弃；失败置 `error` 输出哨兵并显示错误+重试，**禁止静默全量**；未选中（selected/effective 均为空）才是 `idle`（全量）；快速切换用 seq 断言只应用最后一次 | 单测：请求时序、过期丢弃、失败哨兵、未选=全量、空集哨兵 |
| R5 | 页面状态保存/恢复（图表切换 `saveStateForDiagram`/`restoreStateFromDiagram`）恢复旧视图的 `scopeIds/tabFilters`，与新视图/ as_of 交叉污染 | org 页 + 图表切换 + 旧 hub 页 | 视图上下文用独立命名空间（URL query + `${stateKey}:viewContext`）；恢复时比较 `contextKey`：不一致则丢弃旧 `scopeIds/tabFilters` 并触发树重挂载/resolve；旧快照（无 contextKey）行为不变；`saveStateForDiagram` 字段不增删（或只加可选键），避免旧测试/图表页受影响 | 单测：旧快照恢复完全一致；新上下文切换后不恢复陈旧 filters；切图表再回来不重复/不泄漏全量 |
| R6 | 给 MOMP 加 per-tab fetcher/改 `listOptions` 导致旧页面 fetcher/性能回归 | 所有 MOMP 页 | **复用既有 `list.data_source` + `buildFetcher`**；不改 `listOptions` 共享 computed；`useListQuery.loadList` 仅在 `data_source.params_from_context` 存在且上下文启用时给 `buildFetcher` 传 `extraParams` 函数；无上下文/无映射时调用原样 `buildFetcher(declared)`，query 参数零变化 | 单测：`buildFetcher` 旧路径调用形态/参数不变；org 新路径带 as_of；旧页面请求数无变化 |
| R7 | 详情动作链路分叉：`ui_actions` 已声明但 `ensure_detail` 显式 detail 不合并、`_action_item` 丢字段，动作按钮缺失；若另造 `params` 弹窗则与 DetailPage 重复 | 组织详情动作 + 现有所有 `ui_actions`/`detail.actions` 对象 | 统一复用 `DetailPage` `input_fields`/`confirm_message`/`useBoAction`；修 `_action_item` 透传字段（白名单 additive）；`ensure_detail` **仅增量追加**不在显式 `detail.actions` 中的 action；保持原 dict 不变（未合并时不拷贝不改值）；v1 `ui-meta` 详情动作仅在确认前端消费处补且只增不改；schema 校验扩展（`input_fields` 结构）；`params` 作为兼容别名在 derivation 归一化，不新增独立弹窗组件 | 后端 `test_ui_detail_derivation`/`test_detail_derivation_samples` 全绿 + 新增：显式 detail 输出字典 deepEqual（无 ui_actions 对象）、有 ui_actions 对象增量追加且不覆盖同 action、字段透传、params 别名；前端 DetailPage 弹窗既有测试 + org 动作 E2E |
| R8 | `DetailPage` / `detailSections` / `ReadonlyAggregateSection` 全局改造导致其他对象详情分区/契约测试/权限失败 | 所有对象详情页 | 上下文通过 `inject(MOMP_VIEW_CONTEXT_KEY, null)` 获取，`null` 时所有逻辑走原路径；`computedActions` 只增 `context.readonly` 分支；`readonly_aggregate` 仅新增可选 `params_from_context`/query 合并，未声明时请求参数/响应处理不变；保留 `/orgs/` 现有特判（或另加通用分支前先 snapshot 对比）；新 `remote_table` 是新 type，旧 type 分支不动；K10a 等源码契约测试需保持 `computedActions` 结构 | 既有 DetailPage/权限/分区测试；ReadonlyAggregate 单测（旧 endpoint 调用参数不变）；org 新分区 E2E |
| R9 | 元数据输出缓存/校验漂移：v2 ui-config 缓存不刷新，或 v1 ui-meta/v2 ui-config 字段不一致；schema 校验阻断旧配置 | 所有元数据驱动页 | 新键在 `ui_view_config.schema.json`/`validate_ui_view_config` 中全部可选（新增 `remote_table`、`input_fields`、`view_context/tree_views/scope_resolve`、`params_from_context`）；旧 schema 回归 fixture 必须全过；改动后显式清 `UIConfigBuilder`/registry 缓存并重启或增加缓存失效点；新增接口契约测试同时命中 `/api/v2/meta/org/ui-config`、`/api/v1/meta/org/ui-meta` 与至少 2 个旧对象 | `validate_ui_view_config`、`declaration_gate`、元数据快照测试、缓存失效测试 |
| R10 | 只读/关闭对象在页面露出通用 CRUD 按钮（404/绕过） | `org_hierarchy_def`/`org_role_assignment`（read_only）、`org_hierarchy_version`/`position_hierarchy_edge`（skip_generic_api） | 只读/跳过对象 tab 设置 `enableAutoCrud: false`（或通用层按 schema 的 `generic_api_mode=read_only`/`skip_generic_api` 自动关写入口，需平台元数据暴露）；历史态/无写权限统一禁用写按钮；动作只来自已声明 `ui_actions`/详情 actions，后端 service 动作仍鉴权 | E2E：只读对象无新建/编辑/删除按钮、动作权限隐藏；403 处理 |
| R11 | 刷新风暴/重复请求：现有 `watch combinedFilters` 已会 `setContextFilters + coordinator.refreshAll()`，再加 context watch/手动 refresh 双重触发 | 所有 MOMP 页性能/测试稳定性 | 单一刷新通道：上下文变化不塞进 `combinedFilters`；MOMP 新增 dirty 机制：active tab 立即 `refresh/loadList`，其他 visited tab 标脏、激活时再刷（避免 N tab 同时请求）；不修改旧页面不启用 context 的 watch 分支；禁止同时调用 `refreshAll` 与单独 refs.loadList | 单测 mock 请求计数：context 切换仅 active 刷新 + 切 tab 补一次；旧页面请求数不变 |
| R12 | `as_of`/context 参数误入 `combinedFilters`/通用 BO 查询或其他页面 URL | 旧对象列表、导出、分页 | `asOf` 不进 `combinedFilters`/`contextFilters`；只通过 `params_from_context` 注入声明了 `data_source` 的接口；URL query 仅在 `view_context.url_sync !== false` 且启用时读写；无 router 的测试环境不访问 router（沿用 MOMP `if (router)` 守卫） | 单测：旧页面无 URL 变化、无额外 query 参数；新页面 URL 同步/后退恢复 |
| R13 | 左树重挂载/状态恢复导致选择丢失或重复拉树；`scopeTreeKey` 含 context 后与现有 `treeReloadCounter`/版本上下文交互 | org 页 + archdata | 仅新模式下 `scopeTreeKey` 加入 `contextKey + view.key`；旧模式表达式完全不变；context 变化时显式清空 `scopeIds` 并 bump 一次 key；不是每次渲染/每次 watcher 都 bump；树请求去重用 `treeRequestSeq`（沿用现有 `treeReloadCounter` 风格）；测试切视角只发 1 次树请求 | 组件单测：context 变化树请求次数=1；旧页面 treeReloadCounter 行为不变 |
| R14 | 桥接（bridge）与新 scope-resolve 共存/顺序干扰（party 等用 bridge；org 可能后加 bridge 或旧 filters 配置） | 业务伙伴等 bridge 页面、org | 旧 `bridges`/`bridgeIds` 逻辑完全不动；新 `scopeResolveState` 独立对象，仅当 `resolved.scopeResolve` 存在时启用 runner；`buildFilterStrategies` 保持 `bridge` 优先（一个对象不允许同时 bridge+scope_resolve，配置校验拒绝）；无 `view_context` 时不创建 runner/不发请求 | 既有 bridge 页面测试（hubOptions/MOMP）；配置冲突校验测试 |
| R15 | 组织 `as_of` 历史/未来态下写按钮与投影/守卫冲突；history 只读只是 UI 不作为安全边界 | org 页、审计/权限 | UI 层：`readonly` 会让详情/列表写动作隐藏或禁用 + 横幅；服务端仍执行既有守卫/权限（不在前端做最终授权）；不改变 `ORG_ADJUSTMENT_ENFORCED`/`ORG_PROJECTION_ENFORCED`/`ORG_HIERARCHY_WRITE_MODE` 语义；`as_of` 非当天且来源 legacy 时禁用日期选择 | E2E：历史态无写入口；直接调用 API 仍被后端拒绝；legacy 日期禁用 |
| R16 | 旧硬编码/测试契约（DetailPage 源码 K10a、MOMP 组件 mock、hardcode-scan 规则）被新代码打破 | 前端测试/门禁 | 先跑现有单测/扫描并记录基线；新增通用层严禁出现 org/security/manager 等领域字面量（§12）；测试 fixture 用通用对象名；修改 mock 仅扩展不弱化断言 | 前端单测全量 + hardcode 扫描 + `npm run build` |

### 13.3 细化实现方案（文件级改动与契约）

#### A. 通用层（先行，独立于组织业务）

**A1. `src/components/business/MultiObjectHubPage/hubOptions.js`**
- 保持 `resolveHubOptions(hub, ctx)` 旧输出完全不变（`scopeTree/scopeAdapter/filterStrategies/bridges` 字段与行为不改）。
- 新增 ctx 可选 `scopeResolveState`（reactive，由调用方创建；旧调用不传）。函数末尾若 `hub.view_context` 或 `hub.tree_views` 存在则解析并附加：
  - `options.viewContextConfig`：规范化后的 `{enabled, defaultPerspective, defaultAsOf, allowHistory, urlSync, perspectives:[{key,label,treeViews,defaultTreeView,tabs}]}`；
  - `options.treeViews`：`{key: {key,label,kind,purpose?,hierarchyType?,treeEndpoint,method,scopeKey,labelField?,codeField?,badgeFields?,queryParams?,searchPlaceholder?,emptyText?}}`（**不含 `legacyFallback`/`scopeEntity`/来源或领域策略键**；`label` 为页面展示标题，由元数据声明、原样使用）；
  - `options.scopeKeys`：`unique(objectTypes + 所有 view.scopeKey)`；
  - `options.scopeResolve`：`{endpoint, method, includeDescendants, emptySentinel, paramsFromContext?}` 或 null（`emptySentinel` 缺省取通用常量 `EMPTY_ID_SENTINEL='-1'`）；
  - `options.viewContextState`：直接引用传入 state（或由 hub 注入）。
  - 新增分支校验：每个 view 必有 `key/label/kind/tree_endpoint/scope_key`；`scope_key` 必须属于 `scopeKeys`；`kind` 白名单（`org_hierarchy`/`position_hierarchy`/`bo_tree` 或后续扩展）集中在 **一处共享常量/schema enum**（组件不写领域分支，hardcode 扫描命中时登记为协议常量）；**禁止出现 `legacy_fallback`/`source`/`scope_entity`/领域策略键**（通用校验拒绝并报错）；不合法 view 打印一次 `console.error` 并跳过；无合法 view → 报错并回退旧 `scope` 路径（`resolveHubOptions` 返回 null 或退回 legacy 配置，二选一需固定并测试）。
- 过滤策略：旧对象规则原样；新模式下对 `hub.filters[obj]` 支持 `scope_resolve: true`（或 `resolve: true`）+ `target_field`（默认 `id`）+ `empty_sentinel`：
  ```js
  strategies[obj] = (filters) => {
    const st = scopeResolveState // {status, targets}
    if (!st || st.status === 'idle') return filters           // 未选/未启用 = 全量（旧语义）
    const key = `${rule.target_field || rule.field || 'id'}__in`
    if (st.status === 'pending' || st.status === 'error') return {...filters, [key]: sentinel}
    const ids = st.targets?.[obj]?.ids ?? st.targets?.[obj] ?? []
    return ids.length ? {...filters, [key]: ids.join(',')} : {...filters, [key]: sentinel}
  }
  ```
  （实现时统一 `targets[obj]` 为 `{ids,count,truncated}` 或数组，以接口响应为准，写死在通用工具 `normalizeResolveTargets` 中并测试。）
- `scopeAdapter`：新模式下读取动态 `scopeKey`（来自 view/ctx，由 MOMP 传入或事件内携带 `scopeKey`），写 `scopeIds[scopeKey]`；旧 `handleScopeChange` 逻辑保留不变（可在新模式下用同一个函数，但 target 以当前 active view 的 scopeKey 解析；在函数内 `const key = ctx.activeScopeKey || scopeKey` 仅当新配置提供 `activeScopeKey` 时生效，旧调用不传则走旧 key）。
- 导出新增纯函数 `resolveTreeSource(view, context)`（把 `treeViews[view]` + 当前 context + 选中搜索/root 参数映射为请求参数对象），便于单测和复用（RemoteHierarchyTree 只负责请求与渲染）。

**A2. `src/composables/useHubViewContext.js`（新增，泛型）**
- `createHubViewContext(config, { initialState, persistKey, today } = {})` → 返回非响应式状态对象（由调用方 `reactive()` 包裹）：
  ```js
  {
    enabled, perspective, architecture, asOf, includeHistory,
    readonly,          // getter/computed: enabled && asOf && asOf !== today()（today 由平台统一日期 provider 注入，禁止组件各自 new Date()）
    contextKey,        // `${perspective}|${architecture}|${asOf}|${includeHistory ? 1 : 0}`
    contextParams,     // { as_of, include_history }（通用命名；是否使用由 data_source.params_from_context 决定）
    availablePerspectives, availableViews,
    setPerspective(key), setArchitecture(key), setAsOf(dateStr), setIncludeHistory(bool),
    reset(), serialize(), restore(snapshot), syncFromRoute(query), toRouteQuery()
  }
  ```
- 校验：日期格式 `YYYY-MM-DD`；`architecture` 不在当前 perspective 可用视图时回退 default；`perspective` 不在配置时回退 default；无 router 环境不调用 router（由 MOMP 传入回调或使用可注入 router adapter）；`today` 未注入时由调用方（MOMP）传入平台日期服务默认值，组件内不得散落本地日期构造；服务端返回 `NOT_SUPPORTED`/409 时状态按服务端结果校正并提示（以服务端业务日期/来源为最终权威）。
- 持久化策略：URL query 由 MOMP 已有 `route.query` 机制配合（仅启用且 `url_sync !== false` 时写 `perspective/architecture/as_of/include_history`，不覆盖其他 query 参数）；本地/state 快照用 `stateKey + ':viewContext'`（JSON，版本号字段 `v:1`）；旧快照无该键 → 不恢复上下文（按默认）。
- 提供 `toContextParams()` 返回 `{as_of: asOf, include_history: includeHistory ? '1' : '0'}`；但仅在 `data_source.params_from_context` / section 声明引用时才发送具体参数（避免多余参数）。

**A3. `src/components/business/HierarchyScopeTree/RemoteHierarchyTree.vue`（新增通用组件，避免改存量树）**
- Props（全通用、无领域词）：
  ```js
  { treeSource: { endpoint, method='get', params={}, responseNodesPath='data.nodes', searchParam, rootParam, ... },
    scopeKey, idsKey, effectiveIdsKey,
    labelField='name', codeField='code', badgeFields=[], nodeIcon?, emptyText?, searchPlaceholder? }
  ```
- Emits：
  - `scope-change`：`{ [idsKey]: selectedIds, [effectiveIdsKey]: effectiveIds }`（与 `HierarchyScopeTree` 相同形状，复用 `scopeAdapter` 与现有 filter 语义）；
  - `load-error`：`{ message, code }`；`loaded`：`{ count, truncated, source_mode }`（可选，供页面徽标）。
- 行为：`mounted` 用 `treeSource` 请求（`params` 为纯对象，可由 `resolveTreeSource` 生成，响应式变化时由父组件重挂载/传新 props）；内部 `seq` 丢弃过期响应；loading/empty/error 三态；支持 `searchParam` 关键词本地或服务端搜索（声明决定，默认服务端请求）；支持 `rootParam` 懒加载（可选）；节点展开/勾选展示可由返回的扁平 `nodes+parent_id` 计算（**仅 UI 勾选/兼容旧事件形状 `{idsKey: selected, effectiveIdsKey: effective}`，不是范围事实**）；**唯一范围事实**：新模式下 `scope-resolve` 只依赖 `selected_node_ids` + `include_descendants`，由服务端基于闭包计算子孙并返回 `targets[].ids`；截断/懒加载时客户端 `effective` 可能不完整，严禁用于过滤；`hubOptions` 新策略只读 `scopeResolveState`，旧 `effective` 策略原样保留。
- 不引用 `boService`/org API；请求使用 `apiV2`（通用命名空间，与 `buildFetcher` 一致的 `resolveRequest` 规则或统一 `requestJson` 工具）。所有标签/徽标渲染使用通用 badge 解析（传入 `badgeOptions` map 或按 code 原文显示，不在组件内嵌枚举表）。

**A4. `src/components/business/MultiObjectManagementPage/MultiObjectManagementPage.vue`**
- 新增条件渲染（仅当 `options.viewContextConfig?.enabled`）：在 tabs 行上方渲染 `<ViewContextBar :state="options.viewContextState" :config="options.viewContextConfig" :tree-views="options.treeViews" />`（通用组件，读取 state；样式独立，不影响 `.momp-tabs-row` / `GlobalToolbar` 的 teleport ref）。无配置时 DOM 完全同旧版。
- 左树：
  - 旧模式：`scopeTreeProps/events/key` 逻辑保持原样（建议把现有逻辑抽出为 `buildLegacyScopeTree()` 但仍同值）。
  - 新模式：`activeView = options.treeViews[viewContextState.architecture]`；树组件为 `RemoteHierarchyTree`（或由 `options.scopeTree.component` 注册），props = `buildTreeProps(activeView, viewContextState, scopeKey/idsKey/effectiveIdsKey)` + `treeSource`；`:key = 'vctx:' + viewContextState.contextKey + ':' + activeView.key + ':' + treeReloadTick`；事件 `scope-change` 调 `page.handleScopeChange(event)`（`scopeAdapter` 写 `scopeIds[activeView.scopeKey]`），`load-error` 触发通用错误提示/状态供 scope runner 使用。
- 上下文变化（watch `viewContextState.contextKey`，仅新模式）：
  1. `page.clearScopeByIds(options.scopeKeys or activeView.scopeKey)`（新增通用方法，清空 selected/effective）→ scope runner 由 watch 自动置 idle；
  2. `page.resetTabFilters?.()`（若旧 tabFilters 存在）或让 combinedFilters 重算；
  3. `treeReloadTick++`（一次重挂载/重拉树）；
  4. dirty 刷新：`markAllTabsDirty(); activeMetaListPage.value?.refresh?.() ?? loadList?.()`；`watch(activeTab)` 切到脏 tab 且其 ref 存在时 `refresh/loadList` 并清脏标记（`metaListPageRefs` 已有）；
  5. 不改 `GlobalToolbar`/chart/版本上下文路径。
- `provide(MOMP_VIEW_CONTEXT_KEY, viewContextState)`（Symbol 由通用模块导出；页面级提供，descendant DetailPage/remote sections 可 inject）。`provide('mompViewMode')`/`refreshCoordinator` 保持不变。
- 新增/扩展通用方法到 `useMultiObjectPage.js`（仅 generic）：
  - `scopeKeys` 初始化：`const keys = Array.isArray(config.scopeKeys) && config.scopeKeys.length ? config.scopeKeys : objectTypes`（保持旧对象字段完全一致）；
  - `clearScope(scopeKeys)`：清空 selected/effective/关联 tabFilters；测试确保旧调用不改变行为；
  - 状态恢复保护：恢复 `scopeIds/tabFilters` 时若 `config.getContextKey?.()` 与保存的 `contextKey` 不一致则跳过；`saveStateForDiagram` 可选写入 `contextKey`（不传 getter 时快照完全同旧）；
  - `restoreStateFromDiagram` 旧快照（无 contextKey）走原逻辑。
- `ArchDataManagement` 直接使用 MOMP 时无 `viewContextConfig`，以上 new 分支全部跳过。

**A5. `src/components/business/MultiObjectHubPage/MultiObjectHubPage.vue`**
- 创建 `const scopeResolveState = reactive({ status: 'idle', key: '', targets: {}, error: null, seq: 0 })`（始终创建但旧页面不使用）；传入 `resolveHubOptions(hub, {menuCode, bridgeIds, scopeResolveState})`。
- 创建 `viewContextState = reactive(createHubViewContext(resolved.options.viewContextConfig, {...}))`，挂到 `resolved.options.viewContextState`（仅当配置存在）；MOMP 使用它。
- 新增 scope-resolve runner（仅当 `resolved.scopeResolve && resolved.options.treeViews`）：
  - watch 依赖：`viewContextState.contextKey`、active view key、`pageRef.value?.page?.scopeIds?.[activeView.scopeKey]?.selected`（用与 bridge runner 相同的 pageRef reactive 访问方式；需确认 deep watch 或 getter 返回 join 字符串避免对象引用循环）；
  - handler：`const selected = [...(selected||[])]`；若 `!selected.length` → `scopeResolveState.status='idle'; targets={}; key=contextKey; seq++; return`；
  - 否则 `const seq=++scopeResolveState.seq; scopeResolveState.status='pending'; scopeResolveState.key=contextKey; scopeResolveState.error=null;` 调用 fetch（method/endpoint from config；body `{view: activeView.key, hierarchy_id: activeView.hierarchyId ?? undefined, purpose: activeView.purpose ?? undefined, as_of: viewContextState.asOf, include_descendants: config.includeDescendants !== false, selected_node_ids: selected.map(Number/原值保留), targets: Object.keys(options.objectTypes? or hub.filters scope_resolve keys).filter(...)}`；`hierarchy_id` 从 view 配置/default 选择传给；不在 runner 里拼领域条件，全部来自声明字段。
  - 响应 `success && data.targets` → 若 seq 最新：`normalizeTargets(data.targets)` → `status='ready'; targets=...`；否则丢弃；`!success`/异常 → seq 最新：`status='error'; error={message,code}; targets={}`（不静默全量），调用通用错误提示并保留 `lastError` 供 banner/重试按钮（可选 `retry()` 方法暴露）。
  - `onScopeResolveRetry` 重新执行上次请求（按钮放 ViewContextBar 或错误条）。
- bridge runner 保持原逻辑：仅当 `bridges.length` 时执行；旧页面行为不变。
- `refresh`/`toolbar-action` 契约不变。

**A6. `MetaListPage` / `useMetaListPage` / `useListQuery` / `buildFetcher`**
- `useMetaListPage`（或 MetaListPage setup）：`const viewContext = inject(MOMP_VIEW_CONTEXT_KEY, null)`；传入 `useMetaList` config：`viewContext`（保持可选）。
- `useListQuery.loadList`（约 L213–218）：改为
  ```js
  const declared = metaConfig.value?.list?.data_source
  const ctxParams = () => buildContextParams(declared?.params_from_context, config.viewContext)
  const fetcher = config.fetcher || (declared ? buildFetcher(declared, ctxParams) : null)
  ```
  其中 `buildContextParams(map, ctx)`：无 map 或无 ctx/未启用 → `{}`；支持 `{as_of: 'as_of', include_history: 'include_history'}`（key=后端参数名，value=viewContext.contextParams 的 key）；返回值函数供 `buildFetcher` 的 `resolveExtra()` 每请求读取最新上下文（**解决 setup 时 fetcher 只取一次的问题**，无需改 `MetaListPage` props 响应性，也无需重挂载首屏）。`buildFetcher` 自身不改（已支持函数 extraParams 且 extra 先于 params 被显式过滤覆盖）。
- 只读门控（通用）：`useMetaList`/`useListActions` 增加 `isWriteBlocked` 判定（`config.viewContext?.readonly === true`）：`handleToolbarAction`（create/import/批量删除等）与行内编辑/删除 action 执行前拦截并给提示；可见的 `ui_actions` 详情动作由 DetailPage 处理；列表按钮视觉置灰/隐藏规则保持集中在一个 helper（如 `applyReadonlyToActions(actions)`），默认 `false` 时输出与原 actions 相同（测试断言引用/内容不变）。
- 刷新：MOMP 负责按 dirty 调用 MetaListPage 已暴露方法；若 `defineExpose` 未暴露 `refresh/loadList`，仅追加暴露（不改内部）。
- 不改 `options.fetcher` 既有路径（非 data_source 的自定义页面仍用 `config.fetcher`，且优先于 data_source）。

**A7. `DetailPage` / `useDetailPage` / `detailSections.js` / `ObjectPage/sectionRegistry.js` / `ReadonlyAggregateSection.vue`**
- `DetailPage`（或 `useDetailPage`）`inject(MOMP_VIEW_CONTEXT_KEY, null)`，暴露 `readonly`/`contextParams`；`computedActions`：若 `context.readonly === true` 过滤掉业务动作（写类）或标记不可用；编辑入口/表单字段只读（沿用 `props.editMode` 只读时同样路径）；`handleBusinessAction` 防御性拦截写动作；无 context 时输出与行为完全不变（测试断言）。
- 详情业务动作弹窗**不新建**：复用现有 `input_fields`/`confirm_message` 弹窗；确保 `ui_view_config.detail.actions` 里 `input_fields` 从后端 v2 输出正确到达（依赖 A8）；若 `input_fields` 字段类型为 `text/date/number/select/datetime` 已支持，补齐缺少类型（如 textarea）仅扩展 UI。
- `detailSections.js` + **`ObjectPage/sectionRegistry.js`（现有分区注册表单一扩展点，F13-3）**：
  - 现有类型（`readonly_aggregate`、`association`、facets、tabs）解析逻辑不动；新增 `type: 'remote_table'` 通用分区：`detailSections.js` 负责把声明解析为 `type:'remote_table'` section（含 endpoint/query/params_from_context/columns/row_key/empty_text 等 props），`sectionRegistry.js` 同时注册 `SECTION_COMPONENTS.remote_table = RemoteTableSection` 并在 `buildSectionProps` 白名单返回其 props（若 `MAIN_CONTENT_SECTION_TYPES` 白名单需要，同步加入）；**不能只改 detailSections 不注册 registry**（否则未知 type 兜底为 FieldGroupSection/不渲染）。
    ```yaml
    - id: roles
      label: 负责人与角色
      type: remote_table
      endpoint: /api/v1/org-structure/roles
      query: { org_entity: org, org_id: "{id}" }
      params_from_context: { as_of: as_of }
      row_key: id
      columns: [{ field: role_code, label: 角色 }, ...]
      empty_text: 暂无角色分派
    ```
    组件用通用请求工具、渲染只读表格/空/错/加载态；支持 `{id}`、`{row.field}` 轻量模板替换与 `params_from_context`；分页可选 `page/page_size`；列对应对象字段时 label 缺省取字段元数据，聚合/派生列才显式声明 label。
  - `readonly_aggregate` 增加可选 `params_from_context`（不改未声明时请求）；`ReadonlyAggregateSection` 副作用最小：抽出一个通用 `resolveSectionUrl(endpoint, {id, context})`/请求参数拼装，保留 `/orgs/` 现有分支逻辑（或用契约测试锁住原请求 URL/参数）；旧 endpoint 输出必须逐字节一致。
  - `detail.data_source`（已有平台机制）仅用于“整页详情来自外部专用端点”的对象；org 的混合详情（schema 字段 + 聚合/派生分区）不得用 `detail.data_source` 整体跳过字段引用校验来塞入 `primary_manager` 等非 schema 字段，派生信息一律走 `remote_table`/`readonly_aggregate` 分区。
  - `customFetcher` 回调可接收第二参数 `{ viewContext }`（保持旧调用只传原参数也可用），仅保留存量兼容（如 org `party_relations`）；**新 org 分区必须用声明式 `remote_table`/`readonly_aggregate`，禁止新增 `customFetcher` 或往 `AssociationSection.vue` 加 org 分支**。
  - 详情数据刷新：`useDetailPage` 监听注入 context 的 `contextKey` → 重新加载详情的只读分区/remote_table（业务动作禁用）；无 context 无监听。

**A8. 后端元数据通用修正（不写领域分支）**
- `meta/core/ui_view_derivation.py`：
  - `_action_item`：透传 `input_fields`、`confirm_message`、`dialog`、`position`、`http`、`available_when`?（按现有 `detail.actions` 支持字段为准，白名单扩展）；新增 `params → input_fields` 归一化（`id→field`、`label`、`type` 映射：`string→text`、`textarea→text` 或既有支持、`datetime`、`select`、`date`、`number`；仅作兼容别名，不改变 canonical `input_fields`）。
  - `ensure_detail`：显式 detail（`facets`/`section_tabs`）返回前调用 `_merge_ui_actions_into_detail(config, meta_obj)`：从 `derive_detail(meta_obj).get('actions')` 取 UI actions；与显式 `detail.actions` 按 `action`（或 id）去重后**仅追加缺项**；没有任何追加时返回原对象内容不变（必要时返回 `config` 原引用以避免其他测试身份/顺序变化）；`derive_detail` 本身输出保持兼容（仅扩展字段）。
  - 注意：`ui_view_derivation._inject_actions`?（位于 `bo_framework.py`）只注入对象级 `actions`；不要改动其输出结构；`ensure_detail` 在 `bo_framework.get_ui_config` 中先于 `_inject_actions`/缓存执行（按现顺序）；缓存需在 schema 改动测试中刷新/重启。
- `meta/api/meta_api.py`：
  - **派生单一来源**：v1 `/ui-meta` 与 v2 `/ui-config` 的 detail 派生/`ui_actions` 合并必须共用 `ui_view_derivation` 同一函数，禁止只在其中一条出口加规则；先加契约/parity 测试固定 org 与 2 个旧对象的 `/ui-meta`、`/ui-config` 现有输出。
  - 若 `MetaListPage`/DetailPage 实际只消费 v2 `ui-config`，v1 `_detail_block` 可保持不扩展，但不得生成与 v2 冲突的第二套 actions/input_fields 语义；若统一 v1，则从同一派生函数取结果、只增不改 + 全量快照；`hub.view_context/tree_views/scope_resolve` 为 YAML 原样透传，两条出口共用同一 builder/cache 失效口径。
- 校验器：
  - `meta/tools/ui_view_config.schema.json` / `validate_ui_view_config.py`：新增可选键 `view_context`、`tree_views`、`scope_resolve`、`ui_actions.*.input_fields`/`confirm_message`、`list.data_source.params_from_context`、`detail` section `type: remote_table` 及 section `params_from_context`；所有新增校验均为“声明后校验”，未声明对象不产生新报错；**`tree_views` 拒绝 `legacy_fallback/source/scope_entity` 等来源/领域策略键、拒绝 `badge_map` 类标签二次映射，`kind` 仅允许集中声明的协议枚举**；新增 `hub.*`/`tree_views/scope_resolve` 在 schema 中使用收紧结构（`additionalProperties:false` 或明确 forbid 列表）防止拼写漂移被静默忽略。
  - **动作元数据交叉校验（通用能力）**：`ui_actions[*].action` 必填且必须能在同对象 `actions`/`action_runtime` 找到对应 action；写动作必须声明 `permission` 且该权限存在于 `seeds.permissions`（或平台既有权限）；`select` 类型 `input_fields` 的 options 必须声明元数据来源（枚举 code/字典/后端策略），禁止在 `ui_actions` 内硬编码业务闭集/中文 label；校验项为通用规则，不写 org 专属分支。
  - **模板只声明不硬编码**：`validate_ui_view_config.py` 需补 `list.data_source` 字段校验（`params_from_context` 的 key 必须是通用上下文字段 `as_of/include_history`，未知 key 报错）；所有新声明的 page/hub/tree/detail 配置均来自 YAML 元数据，前端/后端不得出现“读不到的配置走隐藏默认值”的分支（缺省值集中写在通用 resolver 并测试）。
  - 领域侧同步（§12 分工）：`org.yaml` 和对象 YAML 声明改用 `input_fields`（替换早期草案 `params`）；`org_role_assignment.yaml`/`org_hierarchy_version.yaml` 的 `ui_actions` 增加 `input_fields`。

#### B. 组织领域层（依赖通用层，按 §12.3）
- `meta/schemas/org.yaml`：按 §5.1/§5.2 声明 `view_context/tree_views/scope_resolve/tabs/detail`；详情新增 `roles`/`positions`/`permissions`/`history` 分区使用 `remote_table`/`readonly_aggregate`；分类筛选/表单级联等。
- 各对象 `ui_view_config.list.data_source`：为 6 个 tab 对象（`org`/`org_unit`/`position`/`employee`(assignment)/`org_role_assignment`/`org_adjustment`）统一声明只读列表 `data_source`（`url/items_path/total_path/params_map/params_from_context`），复用 `buildFetcher`；映射遵循 §16.3：`org`→端点 15、`org_unit`→端点 16、`position`→端点 9、`employee`→端点 10、`org_role_assignment`→端点 6、`org_adjustment`→端点 11；`params_map` 将 `combinedFilters` 的 `*__in` 映射到对应接口参数（例如 `org_id__in`、`org_unit_id__in`）；`org.yaml` 基础配置/列表列（含派生列）随之合法化并通过 `validate_ui_view_config`。
- `meta/api/org_structure_api.py`（端点 1–13，§6）+ 权限/租户测试；全部委托既有 service；legacy/new/as_of/空集语义在服务端实现并返回。
- `org_hierarchy_def/version` 等 `ui_actions` 声明改用 `input_fields`；`org_adjustment` 向导与提交/审批/发布/取消动作走已声明 `action_runtime`。
- **领域侧单一事实落地**：`domain-policy`（若走方案 B）仅委托 `org_domain.subtypes_by_kind` 返回 code；所有计数/在岗/空缺/负责人/as_of 求值在 facade 调用既有 service 聚合，前端只渲染；端点 5 范围解析与端点 8 tree 复用既有单一 helper/闭包，不写第二套递归。
- E2E 用例按 §11.3；领域单测按 §11.1。

### 13.4 组件/数据契约清单（实现时可照写）

**13.4.1 `scopeResolveState`（MultiObjectHubPage 创建，hubOptions 过滤策略读取）**

```js
const scopeResolveState = reactive({
  status: 'idle',   // idle | pending | ready | error
  key: '',          // 请求对应的 contextKey|viewKey|selected 签名（防陈旧）
  targets: {},      // { [objectType]: { ids: number[], count: number, truncated: boolean } }
  error: null,      // { code, message } | null
  seq: 0
})
```

- `idle`：无选择 → filters 不加范围条件（全量，兼容旧 org 行为）。
- `pending` / `error`：filter strategy 输出空集哨兵 `empty_sentinel`（默认 `-1`），绝不回退全量；`error` 显示错误条 + 重试。
- `ready`：`targets[obj].ids` 为空 → 哨兵；非空 → `${target_field}__in` 逗号串。
- 空集哨兵与旧 bridge 的 `empty_sentinel` 保持一致（`'-1'` 可被子类视图覆盖）。

**13.4.2 子树选择与新树事件**

- `RemoteHierarchyTree` emits `scope-change`：`{ [idsKey]: selectedIds, [effectiveIdsKey]: effectiveIds }`（沿用 `HierarchyScopeTree` 事件形状；`idsKey/effectiveIdsKey` 由 MOMP 按 active view 的 `scopeKey` 计算：`camelize(scopeKey) + 'Ids'` / `'effective' + pascalize(scopeKey) + 'Ids'`，与旧 `hubOptions` 相同命名函数复用）。
- 新 `scope-resolve` 请求只发送 `selected_node_ids` + `include_descendants`（不依赖客户端 effective），与懒加载/截断语义一致；旧 scope 过滤仍使用 `scopeIds[scopeKey].effective` 不变。
- context 变化清空 scope：`page.clearScope([...scopeKeys])` → 树重挂载后 `scope-change` 空事件将 state 置回 idle（全量），不发起 resolve 请求。

**13.4.3 列表 `data_source` 上下文注入（通用扩展）**

```yaml
ui_view_config:
  list:
    data_source:
      url: /api/v1/org-structure/roles
      method: get
      items_path: items
      total_path: total
      params_map:
        page: page
        page_size: page_size
        org_id__in: org_id__in
        role_code: role_code
        status: status
      params_from_context:
        as_of: as_of            # 后端参数名: viewContext.contextParams 键
```

```js
// useListQuery.loadList 内（仅当声明存在且上下文启用时生效）
const ctxParams = () => buildContextParams(declared?.params_from_context, config.viewContext)
const fetcher = config.fetcher || (declared ? buildFetcher(declared, ctxParams) : null)
```

- `buildContextParams` 无映射/无上下文返回 `{}`；`buildFetcher` 已把 `resolveExtra()`（函数每次请求求值）合并到请求参数；因此上下文变化后无需重建 fetcher，只需触发列表刷新（MOMP dirty 机制）。
- `as_of`/`include_history` 不进入 `combinedFilters`，避免污染通用 BO 查询与导出。

**13.4.4 详情远程只读表格分区（新增通用 section type）**

```yaml
detail:
  section_tabs:
    - id: roles
      label: 负责人与角色
      type: remote_table
      endpoint: /api/v1/org-structure/roles
      query: { org_entity: org, org_id: "{id}" }
      params_from_context: { as_of: as_of }
      row_key: id
      columns:
        - { field: role_code, label: 角色 }
        - { field: assignee_name, label: 承担者 }
        - { field: is_primary, label: 主负责人 }
        - { field: effective_from, label: 生效起 }
        - { field: effective_to, label: 生效止 }
      empty_text: 暂无角色分派
```

- `detailSections.js` 新增 `remote_table` → `RemoteTableSection.vue`（通用请求、加载/错误/空态、分页可选）；支持 `query` 模板 `{id}` 与 `params_from_context`；不写领域分支。
- `ReadonlyAggregateSection` 同样支持 `params_from_context`（未声明时请求不变）；保留原有 `/orgs/` 特判，改动需锁旧请求契约测试。

**13.4.5 动作入参（复用 `input_fields`，非新增 DSL）**

- `ui_actions` 条目支持字段：`label/icon/type/permission/action/visible_when/confirm_message/input_fields`（字段形状与 `DetailPage.vue` 现有弹窗一致：`field/label/type/required/options/default/placeholder`）。
- `_action_item` 透传字段；`ensure_detail` 显式 detail 增量合并；详情动作仍由 `DetailPage` 现有 `useBoAction.call` 执行 `POST /api/v2/action/{actionId}`；`action_runtime.arg_map` 通过 `{params.<field>}` 读取，无需更改。
- 列表侧如需入参，复用 `actions[*].input_fields`（通用弹窗与详情同 schema）；不解析 `params`。

### 13.5 实施与验证顺序（最小回归路径）

1. **基线（不改代码）**
   - 安装/确认前端依赖后跑：`npx vitest run src/components/business/MultiObjectHubPage/__tests__/hubOptions.spec.js src/components/business/MultiObjectManagementPage/__tests__/MultiObjectManagementPage.spec.js src/composables/__tests__/useMultiObjectPage.spec.js`；记录当前通过数（本轮 worktree 缺 `node_modules`，未能在当前环境执行）。
   - 后端元数据/detail 基线：`python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/service/ui/test_ui_detail_derivation.py,meta/tests/service/detail/test_detail_derivation_samples.py,meta/tests/test_org_domain_hierarchy_metadata.py,meta/tests/test_org_domain_role_position_metadata.py`（确认基线全绿）。
2. **通用纯函数与契约（先提交，不改行为）**
   - `hubOptions.js` 新解析与新过滤策略 + golden fixture（加载全部现有 hub YAML）；
   - `useHubViewContext.js`（纯状态/序列化/校验单测）；
   - `ui_view_config.schema.json`/`validate_ui_view_config` 可选键校验 + fixture；
   - `ui_view_derivation` 透传/合并 + `test_ui_detail_derivation`/`test_detail_derivation_samples` 回归 + 新用例；锁 v1/v2 元数据输出。
3. **通用组件（opt-in，默认关）**
   - `RemoteHierarchyTree` 单测；
   - MOMP 上下文栏 + 树切换 + scope-resolve runner + dirty 刷新 + context provide + clearScope；`hubOptions/MOMP/useMultiObjectPage` 旧测试全绿；补 ArchData 回归测试；
   - `useListQuery`/`MetaListPage` 上下文参数注入与只读 gating 单测（旧 fetcher 路径断言不变）；
   - `DetailPage`/`ReadonlyAggregate`/`RemoteTableSection` 上下文与只读单测（旧对象路径断言不变）。
4. **领域层**
   - `org_structure_api` + 权限/租户/legacy-new/as_of 单测；
   - `org.yaml` 与各对象 `data_source`/`ui_actions.input_fields`/detail 分区声明；元数据测试/门禁；
   - org-management E2E（§11.3）+ 旧 6 hub 页面回归 + ArchData 冒烟。
5. **收尾**
   - 前端 `npm run test:run`（相关子集 + 全量如可行）、`npm run build`、`npm run lint`；后端测试与门禁：`validate_ui_view_config`、`declaration_gate`、`lint_metamodel`、`org_domain --check`、`masterdata_registry --check`、`gen_capability_matrix --check`、`sync_schema --check --against snapshot`（仅确认无新增漂移）。
   - **元数据生成/一致性流水线**（改了 `meta/schemas/*.yaml` 后按需执行，禁手改 generated）：`python meta/tools/sync_schema.py --generate`（或项目约定命令，含 `--source postgresql` 如涉及 PG）、`python meta/tools/gen_capability_matrix.py`、`python meta/tools/masterdata_registry.py --generate`、必要时 `gen_uid_type_codes.py`/`gen_tenant_tables.py`；每次提交后验证生成物 diff 仅来自声明变化；详情/列表 meta 缓存需刷新或重启后再跑元数据契约测试。

---

## 14. 风险与开放问题

| # | 风险/问题 | 影响 | 建议/待拍板 |
|---|---|---|---|
| 1 | 复合树（management 下 org/org_unit 混合节点）与现有左树“单对象 ID”假设不同 | 组件与 scope 键需扩展 | 采用服务端节点 `entity_type + entity_id` + 稳定 `id`；scope-resolve 屏蔽差异；P1 先做 security + position 两纯实体视图，再开放混合视图 |
| 2 | `as_of` 依赖 `new` 来源与已发布版本；legacy 环境体验受限 | 灰度期用户困惑 | 明确来源徽标 + legacy 提示；feature flag 默认关，按租户/环境开启 |
| 3 | 权限预览扩展不能改变既有权限结果 | 回归风险 | 新增字段增量、不改计算；权限快照 0 差异作为验收硬门槛 |
| 4 | `org_role_assignment`/`position_hierarchy_edge` 回填数据完整度（manager/投影 parity） | 页面显示的负责人/岗位树可能与旧投影不一致 | 展示 `source_mode`/parity 提示；以角色分派真源展示；OD-P4 parity 报告作为前置 |
| 5 | 服务端树/scope-resolve 性能（大组织、多 tab、多视图） | 首屏慢 | 闭包表 + 字段裁剪 + 缓存 + 懒加载；P4 压测基线 |
| 6 | `ui_actions` 入参复用 `input_fields` 依赖 `ui_view_derivation` 修正（透传 + 显式 detail 增量合并），触及通用元数据输出 | 兼容风险 | 无 `ui_actions`/无 `input_fields` 的对象输出不变（快照/结构断言）；只追加不覆盖；`params` 仅作兼容别名；validate schema 先行 |
| 7 | 混合“拖拽调整”需求（国内竞品预期） | 用户预期差 | 本期不做拖拽直写；用调整单向导承接；后续可基于 `org_adjustment` 做只读模拟/拖拽草稿（另立 spec） |
| 8 | 大组织中的 `org_unit`/`employee` 权限码命名需与既有 HCM 权限对齐 | 403/可见性不一致 | 实现前 grep 既有权限码/测试确认；facade 复用既有读权限码，不新增同义权限 |
| 9 | `org_type` 兼容列/历史链接/用户习惯 | 升级后误读 | 列表默认隐藏或标注兼容；筛选/表单只使用 `org_kind/org_subtype` |
| 10 | 是否在本页集成 `org_unit` 维护（写） | 范围膨胀 | 本期只读 + 跳转 HCM；写维护仍在 HCM 组织页 |

**待拍板（建议）**：
1. OM-UI-P1 首批视图范围：建议 `security` + `management` + `position_reports_to` + `org_units`；`reporting`/`procurement`/`establishment`/`matrix`/`project` 随 P1 后段或 P2 开放。
2. 右表是否首期包含 `employee`/`position` tab，或先以详情 `positions` 分区承接（建议首期右表含 `position` 与 `org_role_assignment`，`employee` 在 P2 加入）。
3. 灰度开关命名 `ORG_MGMT_MULTIVIEW_UI` 与开关归属（环境变量/租户配置/特性开关表）。
4. 调整单创建入口首期范围（仅移动上级，还是同时支持层级版本发布）。

---

## 15. 单一事实规范审视（SSOT Audit）

> 对照上游 [组织域统一模型实施规格](spec-org-domain-unification-2026-12-18.md) §1「单一事实规范审视（SSOT Audit）」与 §1.2「单一事实归属矩阵」、`meta/tests/test_org_domain_ssot_guards.py` 及平台 SSOT 口径棘轮（`test_ssot_convention_ratchet.py`）逐项审视本页方案。
> 总规则不变：**每个业务事实只允许一个 canonical 真源 + 由唯一服务维护的派生投影**；页面/前端只消费接口与元数据，不得复制闭集、另算投影、或把兼容投影当作历史事实。

### 15.1 审视发现与裁定

| # | 发现（双源/歧义/越权点） | 裁定：唯一真源与归属 | 本 spec 修订/落点 | 守卫测试 / 门禁 |
|---|---|---|---|---|
| SS1 | `hub.tree_views.*.legacy_fallback` 把 legacy/new 来源策略复制进 UI 元数据，前端可能据此分支，形成第二套来源判断 | legacy/new 唯一由 `meta/core/org_hierarchy_scope.py` + `OrgHierarchyService` 判定，接口返回 `source_mode`；`tree_views` 只做展示/端点绑定，**禁止** `legacy_fallback`/`source` 键，前端只渲染徽标 | §5.1 示例与契约、§13.3 A1/A3/A8、§8.9 | `validate_ui_view_config` 拒绝来源键；`hubOptions.spec.js` 断言配置校验；`org_domain --check`/tree API 测试 |
| SS2 | 在前端按 `parent_id` 自算“选中 ∪ 子孙”作为过滤范围（effective），与闭包/懒加载/截断不一致，形成第二套范围真源 | 范围唯一真源 = 服务端 `scope-resolve`（new 读 `org_hierarchy_closure`，legacy 调既有单一 helper）；前端只提交 `selected_node_ids` 并消费 `targets[].ids`；`scopeIds.effective` 仅保留旧树事件兼容/勾选展示，不参与新过滤 | §3「scope 解析」、§5.1 契约、§13.3 A1/A3/A5、§6.2 端点 5 注 | `hubOptions` 新策略单测：仅读 `scopeResolveState`、不读 `effective`；scope-resolve 空集/错误/竞态测试 |
| SS3 | `domain-policy` 若自存/返回 `subtypes_by_kind` 或 label，会成为 `org_domain.yaml`/枚举的第二份词表 | 唯一真源：`org_domain.subtypes_by_kind`（code）+ `enum_type`（值/标签）；domain-policy 端点纯委托 `org_domain.py` 读取，不建表/不缓存副本/不返回 label；schema/UI 只引用枚举，不复制闭集 | §5.5、§8.3、§8.8、§13.3 B | 契约测试断言响应 == `org_domain` 输出；硬编码扫描禁止新 Vue/YAML 复制 `org_kind/org_subtype` 闭集与中文 label |
| SS4 | 历史/as_of 视图若用 `org_unit.manager_employee_id` / `orgs.manager_id` 投影展示负责人，会用“当前投影冒充历史事实” | 负责人唯一真源=`org_role_assignment`，唯一读取方 `OrgRoleService.primary_manager(as_of)`；投影仅当前快照兼容展示并标注；后端列表/详情/摘要返回 `primary_manager`，前端不拼接、不从投影反推 | §3、§4.4、§5.2、§6.2 端点 6/8/13 注、§8.4、§13.3 B | 历史态 E2E/单测（投影与角色分派故意不同→显示角色分派）；facade 禁读 `manager_id` 作为历史源 |
| SS5 | 在岗人数/空缺数/成员数/组织数若前端基于分页列表求和或相减：形成第二套口径且受分页/scope 截断影响 | 计数唯一计算方=后端 service/facade 聚合（summary/positions/roles 响应字段）；明确区分 `member_count`（`org_members` 兼容登录成员，投影服务维护）、`incumbent_count/headcount`（任职在岗）、`headcount_limit/fte_capacity`（岗位容量）、`open_position_count`（空缺，规则归后端）；前端只展示 | §4.4、§5.2、§6.2 端点 9/13 注、§8.10 | 分页 fixture 单测断言显示服务端字段而非求和外推；API 计数一致性测试（汇总=明细真源服务计算） |
| SS6 | 元数据双出口 v1 `ui-meta` 与 v2 `ui-config` 各自派生；`ui_actions`/input_fields 若只改一条链会出现两份动作语义 | 派生/合并唯一实现于 `meta/core/ui_view_derivation.py`（经统一 builder 两出口调用）；`hub.view_context/tree_views/scope_resolve` 原样透传单一 YAML；缓存失效口径统一；前端不补算派生 | §13.3 A8、§8.11 | v1/v2 契约 parity 测试 + 旧对象快照不变；缓存失效测试；`validate_ui_view_config` |
| SS7 | `as_of` 默认“当天”与只读判断若组件各自 `new Date()`，与服务器/业务时区不一致形成两套“今天”；legacy 是否支持历史若前端自判 | “今天”唯一来源=平台统一日期服务/服务端业务日期（Asia/Shanghai），`today` 由 provider 注入 `useHubViewContext`；服务端是生效日期/只读最终权威，UI `readonly` 仅提前禁用 UX；legacy 不支持历史由接口 `NOT_SUPPORTED`/409 判定 | §3、§5.4、§13.3 A2/A4、§8.11 | `useHubViewContext` 单测注入固定 today；legacy 409/flag 测试；grep 新组件无裸 `new Date()` 业务日期 |
| SS8 | 历史时间线混用 `org_entity_version` / `org_hierarchy_version` / `org_adjustment`，或前端 diff 当前表/用调整单拼历史 | 三事实各自单一真源：`org_entity_version`=实体字段历史快照、`org_hierarchy_version`=层级结构版本、`org_adjustment`=调整流程单；各自由专用读接口返回（§6.2 端点 3/11/12），禁止前端 diff 推造历史或互相替代 | §3、§6.2、§8.12 | 领域接口单测断言数据源；history E2E 使用固定版本数据 |
| SS9 | 权限视角在前端推导继承路径，或把 `org_role_assignment`/岗位当权限来源、`org_unit` 挂权限 | 权限唯一真源=security purpose 的 org 层级 + `org_permission_sets`/`org_data_permissions`/`org_members`；唯一读取路径既有 `permission_grant_resolver`/`org_scope`；预览端点仅调用既有 resolver 并增量返回字段；页面不计算继承、不以角色/岗位作权限、不直接查授权表 | §5.1 permission 视角说明、§6.1.3/6.1.7、§8.6、§15.3 | 权限快照 0 差异硬门槛；facade grep 无授权表直查/递归重算；角色/岗位非权限单测 |
| SS10 | facade 或树组件新增递归 CTE / 前端递归 `bo_tree` 参与范围过滤，复制 `OrgScopeService` 过渡实现 | new 子树只读 `org_hierarchy_closure`（`OrgHierarchyService`）；legacy 只委托既有单一 helper（`OrgScopeService` 唯一过渡 CTE 或 `OrgHierarchyService`）；`org_structure_api` 禁止新增 `WITH RECURSIVE`；`bo_tree` 无 endpoint 的兼容客户端组树仅展示、不得作 scope 过滤 | §5.1 契约、§6.1.7、§13.3 A3/B、§13.5 | 扩展 `test_org_domain_ssot_guards`：facade 无 `WITH RECURSIVE`；原有 `org_scope_service` 仅 1 处 CTE 守卫保持 |
| SS11 | 标签/枚举第二份：`tabs`/`tree_views` 中文标题、`badge_map`、`org_type` 徽标、列 label 复制枚举/字段元数据 | 分工明确：**页面级展示文案**（`tabs`/`tree_views.label`/`perspectives[].label`）归 `ui_view_config` 唯一声明；**枚举值/状态标签与颜色**归 `enum_type` 元数据；**字段 label** 归 schema 字段元数据（`remote_table` 自定义聚合列才显式声明）；禁止 `badge_map` 重写枚举 label；`org_type` 不作徽标/筛选；两者不得互相复制/冲突 | §5.1 示例/契约、§5.2、§13.3 A8、§16 | `validate_ui_view_config` 拒绝 `badge_map` 等标签映射；硬编码/重复 label 扫描测试 |
| SS12 | 写入口/状态机/按钮在 Vue 复制，或 `ui_actions.params` 与 `input_fields` 两套 schema；页面/前端自行判断可写/错误文案 | 写入口唯一=`action_runtime` service actions + `OrgMasterDataWriteGuardInterceptor` + 调整单流程；`ui_actions` 入参 canonical=`input_fields`/`confirm_message`（`params` 仅兼容别名归一化）；状态/按钮/错误码来自元数据与服务端响应；前端只消费 `source_mode`/错误码/可用动作，不复制后端开关判断 | §5.3、§8.1/8.2/8.8、§9、§13.3 A6/A7/A8 | 现有 `test_org_domain_action_wiring`/metadata/guard 测试；`validate_ui_view_config` 校验 input_fields；旧动作输出快照不变 |
| SS13 | `empty_sentinel='-1'` 在多处复制；`scope-resolve` 空集协议分散 | 后端唯一空集协议=`ids: []`；前端哨兵常量唯一=`EMPTY_ID_SENTINEL='-1'`（YAML 仅覆盖时声明，转换集中在通用 helper）；旧 `bridge` 空集哨兵语义保持不变 | §5.1、§13.3 A1/A5、§15.3 | 通用 helper 单测；`hubOptions` 旧 bridge 测试保持；空集过滤 E2E |
| SS14 | 同一口径数据在列表、详情聚合、remote_table 多处重复声明/前端拼接（如 roles、org_unit 数） | 每个事实只有一处读契约：roles 统一端点 6（列表/详情共用）；计数统一 summary/服务端字段；详情分区只声明一个端点/data_source；前端禁止用列表页数据拼装详情聚合；`readonly_aggregate` 保留旧 endpoint 契约不变 | §5.2、§6.2 注、§13.3 A6/A7/B | 详情/列表共用 adapter 单测；`ReadonlyAggregateSection` 旧请求 URL/参数契约测试；聚合端点一致性测试 |
| SS15 | 灰度/业务开关（`ORG_HIERARCHY_SOURCE` / `ORG_HIERARCHY_WRITE_MODE` / `ORG_ADJUSTMENT_ENFORCED` / `ORG_HIERARCHY_SOURCE_<PURPOSE>`）在页面重复判断形成第二套状态真源 | 后端开关唯一由 service/scope helper 读取并通过 `source_mode`、错误码、可用动作体现；页面只消费响应，不读环境/配置自己推导；`ORG_MGMT_MULTIVIEW_UI` 仅纯 UI 灰度，不改业务事实与权限口径 | §8.9、§9、§13.3 A5 | 开关矩阵测试（legacy/new×as_of×只读）；grep 前端不消费业务开关名 |

### 15.2 页面级真源补充归属矩阵（在 §1.2 基础上）

| 页面事实 | Canonical 真源 / 唯一计算方 | 派生/展示 | 禁止 |
|---|---|---|---|
| 层级来源 legacy/new | `meta/core/org_hierarchy_scope.py` + `OrgHierarchyService` | 接口 `source_mode`、页面来源徽标 | `tree_views` 来源键、前端自行判断/回退旧表 |
| 选中范围与子孙 | 服务端 `scope-resolve`（new 闭包 / legacy 单一 helper） | `targets[].ids`、`count/truncated` | 前端 `effective` 过滤、自算闭包/递归、新增递归 SQL |
| 树节点标题/徽标/枚举标签 | `enum_type` 元数据 + schema 字段 label/name | 接口 `badges` code + 通用 badge 解析 | YAML/JS 复制枚举闭集或 label 映射、`org_type` 作徽标/筛选 |
| 分类组合/级联 | `org_domain.yaml` 策略（code 引用）+ `enum_type` 值域 | `domain-policy` 纯委托返回 code；`value_help` | 接口/前端缓存副本、返回中文 label、复制清单 |
| 主负责人（含历史 as_of） | `org_role_assignment` + `OrgRoleService.primary_manager` | 后端 `primary_manager` 字段；投影仅当前视图兼容展示 | 历史态用 `manager_id`/`manager_employee_id`；页面写 `is_manager` |
| 在岗/空缺/容量/成员数 | 后端 service/facade 聚合（任职、岗位、`org_members` 投影服务） | 接口字段 `headcount/incumbent_count/open_position_count/member_count` | 前端分页求和/相减、`member_count` 当编制人数 |
| 组织/层级/实体历史 | `org_entity_version`、`org_hierarchy_version`、`org_adjustment` 各自接口 | 端点 3/11/12 列表与详情 | 前端 diff 生成历史、调整单替代版本快照、当前表推造历史 |
| 权限与路径预览 | security purpose 层级 + 既有 `permission_grant_resolver`/`org_scope` | 预览接口增量字段、权限快照 | 前端推导继承、角色分派/岗位当权限、直查授权表 |
| 元数据（ui-config/ui-meta） | `ui_view_derivation` + 单一 YAML | v1/v2 共用派生函数、缓存统一失效 | 两出口各写规则、前端补算 `ui_actions`/detail 合并 |
| “今天”/as_of 默认值 | 平台统一日期服务 / 服务端业务日期（Asia/Shanghai） | `today` provider 注入、接口 `as_of/source_mode` | 组件各自 `new Date()`、前端决定 legacy 是否支持历史 |
| 空集哨兵/过滤协议 | 后端 `ids: []` 协议 + 通用常量 `EMPTY_ID_SENTINEL` | 通用 helper 集中转换 | 多层硬编码 `'-1'`/各自判断空集回退全量 |

### 15.3 新增守卫与验收补充（并入 §11 / §13.5）

1. **后端 SSOT 守卫扩展**（建议 append 到 `meta/tests/test_org_domain_ssot_guards.py` 或新增同域测试）：
   - `meta/api/org_structure_api.py` 不含 `WITH RECURSIVE`、不直查 `org_permission_sets`/`org_members` 授权表、不以 `manager_id`/`manager_employee_id`/`position.reports_to_position_id` 作为历史查询源；
   - `domain-policy` 响应与 `org_domain.subtypes_by_kind` 一致（无 label/无副本）；facade 计数等于调用既有 service 的计算结果；
   - v1/v2 元数据派生 parity 与旧对象快照不变；权限快照 0 差异。
2. **前端 SSOT 单测**：
   - 新 `scope_resolve` 策略仅消费 `scopeResolveState`；`pending/error` 输出空集哨兵且不回退全量；旧 `effective`/`bridge` 策略零改动；
   - `useHubViewContext` 的 `today` 必须注入、`readonly` 基于注入值；不得使用裸业务日期；
   - 分页列表夹具下展示服务端 `headcount/open_position_count/member_count`，不因页大小变化；
   - 新通用层硬编码扫描仍通过（无 org/security/manager 领域字面量），且新增配置不含 `legacy_fallback`/`badge_map`/`org_type` 在筛选/徽标。
3. **E2E/契约**：历史 as_of 下负责人来自角色分派（与当前投影故意不同）；分类级联由策略/枚举驱动且无第二份标签；legacy 历史日期被接口拒绝并回退当天；权限预览字段增量且旧响应逐项一致。
4. **硬门禁**：以上任一项失败不得进入 OM-UI-P2；通用层与领域层分包提交（§12.5），提交说明标注对应 SS 编号/守卫测试名。

---

## 16. 元数据模型驱动审视（Metadata-Driven Audit）

> 对照平台现有元数据/UI 模型机制（`meta/schemas/*.yaml`、`ui_view_config.schema.json`、`validate_ui_view_config.py`、`ui_view_derivation.py`、`hubOptions.js`、`MetaListPage/useListQuery/buildFetcher`、`DetailPage/detailSections.js` + `ObjectPage/sectionRegistry.js`、`value_help`/`enum_type`、`actions/action_runtime/ui_actions`、`computed_fields`）审视本页方案：**页面结构、列、筛选、数据源、分区、动作、文案应全部由元数据声明并由通用解释器消费；代码只提供通用能力，领域差异经 YAML 声明或后端薄服务体现**。

### 16.1 判定口径

1. **声明唯一**：页面能加/改 tab、列、筛选、分区、动作、上下文参数，只改 YAML 元数据，不改通用组件/领域壳组件。
2. **现有扩展点优先**：优先复用 `list.data_source`/`detail.tabs(sections)`/`readonly_aggregate`/`value_help`/`enum_type`/`actions` 等既有机制；新增通用能力必须写入 schema + validator + 单测 + 文档，不发明与现有机制平行的第二套（如新 `params` DSL、新 `customFetcher` 堆叠）。
3. **读模型声明式**：列表/详情分区的数据来源在 YAML 显式声明（`data_source`/section endpoint），前后端通用 resolver 解释；**禁止在前端 adapter/壳组件补领域语义或用多请求拼装**；后端 facade 为薄读适配（委托现有 service/query engine），不重写业务 SQL/权限/租户。
4. **领域策略不入 UI 配置/通用层**：来源策略、allowed kinds、跨实体映射、权限继承、计数/空缺规则、枚举矩阵仍归 `org_domain`/service；`ui_view_config` 只引用 code 与本地过滤字段。
5. **生成与门禁**：改 schema/ui_view_config 必须经 validator 与声明/generated 流水线；不手改 generated 文件；缓存/双出口口径统一。

### 16.2 发现与修订（MD1–MD15）

| # | 元数据驱动问题 | 裁定/修订 | spec 落点 | 校验/测试 |
|---|---|---|---|---|
| MD1 | `tabs`/`tree_views.label` 原写“可省略、缺省从对象/枚举派生”，但现有 `hubOptions.buildTabs` 缺省回退是对象类型 code，且无该派生机制；与 SS11 表述冲突 | **页面级展示文案**（`hub.tabs`/`tree_views.label`/`perspectives[].label`）归 `ui_view_config` 明确声明（唯一真源）；**枚举 label** 归 `enum_type`，**字段 label** 归 schema 字段，三者不混用/不复制；恢复 `hub.tabs` 既有 `{object: 文案}` 形状；`tree_views.label` 必填 | §5.1 示例/契约、§13.3 A1、§15 SS11 | schema/validator 校验必填；硬编码/重复 label 扫描；旧 hub 配置不动 |
| MD2 | `tree_views.scope_entity` 复制 `org_domain` 策略；`filters.org_unit.view_field: security_org_id` 复制跨实体映射 helper | 从 UI 元数据移除 `scope_entity` 与任何 `view_field`；`tree_views` 只引用 `purpose`/`hierarchy_type` code + endpoint + 展示字段；`filters` 只声明目标对象本地 `scope_field`；跨实体映射唯一由服务端 `scope-resolve` 共享 helper 完成 | §5.1 示例/契约、§13.3 A1/B | `validate_ui_view_config` forbid `scope_entity`/`view_field`；`org_domain --check`；scope-resolve 测试 |
| MD3 | `primary_manager` 等派生列若直接加进 `list.columns` 而该列表未声明 `data_source`/`computed`，`validate_ui_view_config._refs_from_list` 会按未知 schema 字段报错；旧 BO 列表也无法返回派生值 | 裁定派生列为**外部读模型列**：随 `list.data_source` 声明并由端点返回（或显式 `computed:true` 并明确后端来源）；6 个 tab 统一在对象 YAML 声明 `list.data_source` 指向统一列表端点；补 `org`/`org_unit` 列表端点契约（§6.2 端点 15/16），无上下文参数时与旧 BO 列表输出等价 | §5.2、§6.2 端点 15/16、§13.3 A6/B、§16.3 | `validate_ui_view_config` 全绿；端点 15/16 旧等价契约测试；列字段存在性测试 |
| MD4 | 原 §6.2 写“端点 8/9/10 如现有接口满足可复用并在前端 adapter 转换”——领域语义藏在 adapter，违反元数据驱动且形成第二实现 | **删除前端 adapter 转换兜底**：优先复用通用 BO/query 接口并在 YAML `data_source.params_map` 映射参数；无法用通用查询表达的 `as_of`/跨实体派生/聚合/版本由薄读 facade 输出目标口径；禁止前端多请求拼装或 adapter 补语义 | §6.2 注、§13.3 B、§16.3 | 契约测试直接断言端点响应字段；硬编码扫描禁止前端 adapter 领域分支 |
| MD5 | 详情 `basic` 混入 `primary_manager`/当前视图上级/`as_of` 等非 schema 字段；若靠 `detail.data_source` 全局跳过字段校验，会掩盖整页字段错误 | 基本分区保留 schema 字段（`code/name/org_kind/org_subtype/status/parent_id/description`，`org_type` 兼容折叠）；**派生/汇总信息改用声明式 `remote_table`/`readonly_aggregate` 分区端点**（summary/roles 等）；`detail.data_source` 仅限“整页详情来自外部专用端点”对象，不用于混合页绕过校验 | §5.2、§13.3 A7、§16.3 | `validate_ui_view_config` 字段校验通过；详情分区端点契约测试；旧对象 detail 快照不变 |
| MD6 | 新增 `remote_table` 只写改 `detailSections.js`，遗漏真实渲染单一扩展点 `ObjectPage/sectionRegistry.js`（`SECTION_COMPONENTS` + `buildSectionProps` 白名单），新 section 会兜底成字段组或不渲染 | `detailSections.js` 解析 + `sectionRegistry.js` 注册组件与逐 type props 白名单同步改；`detail.tabs[].type` 值域/注册表一致性纳入校验；未知类型按既有规则兜底不变 | §13.3 A7、§12.2 | `sectionRegistry.spec.js` + 组件单测；`detailSections` 快照；未知 type 回归 |
| MD7 | 新 org 分区仍有 `customFetcher` 兜底措辞，并倾向把分支塞进 `AssociationSection.vue` | 新 org 分区（roles/positions/permissions/history/summary/remote_table）**必须**用声明式 `remote_table`/`readonly_aggregate`；`customFetcher` 仅存量兼容冻结（如 `party_relations`）；`ReadonlyAggregateSection` 只增加通用 `params_from_context`，不加 org 分支 | §5.2、§13.3 A7、§12.4 | 硬编码扫描；旧 `party_relations` 回归；新分区无 `customFetcher` 断言 |
| MD8 | 动作元数据跨表引用缺校验：`ui_actions.action` 可能无对应 `actions/action_runtime`，写动作可能无 `permission`/权限未 seed；`input_fields.select.options` 可能硬编码业务闭集/label | `validate_ui_view_config` 增加通用交叉校验：`ui_actions[*].action` 必填且存在于对象 `actions`（且 `action_runtime` 有映射）；写动作必须声明 `permission` 且在 `seeds.permissions`（或平台既有权限）；`select` options 必须声明元数据来源（枚举 code/字典/后端策略），禁止硬编码闭集/中文 label；`params` 仅别名 | §5.3、§13.3 A8、§8.1 | validator 违规 fixture 测试；`test_org_domain_action_wiring`/metadata 测试扩展；旧对象动作快照不变 |
| MD9 | 分类级联优先新增 `domain-policy` 专用端点，易形成绕过通用 `value_help` 的旁路 | 优先扩展现有 `value_help`/枚举机制的 `depends_on` 通用能力（方案 A）；方案 B 端点仅降级兜底，纯委托 `org_domain.subtypes_by_kind`（code only，无 label/无缓存副本）；页面不实现策略 | §5.5、§12.2/12.4、§16.2 | `value_help` 通用单测；domain-policy 与 org_domain parity；硬编码扫描 |
| MD10 | 新 `hub.view_context/tree_views/scope_resolve` 元数据需确认经 loader → `/api/v2/meta/org/ui-config` 原样下发、缓存刷新与 schema 收紧（防拼写键被静默忽略/丢弃） | v2 `get_ui_config` 确认透传新 hub 键并清缓存后可达（契约测试）；`ui_view_config.schema.json` 新键用收紧结构（`additionalProperties:false` 或明确 forbid）；v1/v2 派生共源（§15 SS6） | §13.3 A8/B、§15 SS6 | meta API 契约测试（原始 YAML 键 == 响应键）；schema fixture；缓存失效/重启测试 |
| MD11 | 新 `kind` 协议值（`org_hierarchy`/`position_hierarchy`/`bo_tree`）若散落在通用组件/hubOptions，可能触发 hardcode 扫描或诱导领域分支 | `kind` 仅作为 schema/共享常量集中声明的协议枚举，组件只数据驱动（用 endpoint/字段映射，不按 kind 写 org/security 分支）；扫描规则登记为协议常量；若实现时更倾向中性命名可调整取值但保持单一常量源 | §5.1 契约、§13.3 A1/A3 | 通用层 hardcode 扫描；hubOptions/RemoteHierarchyTree 单测 |
| MD12 | 灰度开关 `ORG_MGMT_MULTIVIEW_UI` 与 YAML `view_context.enabled` 可能双真源；env 被多组件散读 | YAML `view_context.enabled` 是页面配置真源；开关仅平台既有 feature flag 机制集中读取/默认关的 kill-switch（若暂无统一服务则集中一处读取并注入，禁止多组件读 env）；开关不承载业务事实/权限口径 | §9、§13.3 A2/A4、§15 SS15 | 开关矩阵单测；grep 仅一处读取；legacy 默认行为测试 |
| MD13 | 元数据生成/校验链不完整：只提 `validate_ui_view_config`，未列 `declaration_gate`/`lint_metamodel`/`sync_schema --generate`/`gen_capability_matrix`/`masterdata_registry --generate` 与“不手改 generated” | YAML 变更后按流水线生成与校验；每个切片提交前跑相关门禁；缓存刷新后再跑元数据契约测试；生成物 diff 仅反映声明变化 | §13.5 Step 5、§16.5 | CI/收尾门禁命令；generated 文件禁手改；`sync_schema --check` 无新增漂移 |
| MD14 | `list.data_source` 声明后 validator 跳过字段引用校验，若端点返回缺列/少字段/旧路径不等价会在运行时才暴露 | 每个 `list.data_source` 端点必须有契约测试：返回项包含声明列（含派生列）、`*__name`/主负责人字段齐全、`params_from_context` 生效、无上下文时旧列表等价；`params_from_context` 的 key 限定通用上下文字段（`as_of`/`include_history`），未知 key 校验报错 | §13.3 A6/B、§16.3/16.5 | 端点契约测试；validator 未知 key fixture；分页/scope/as_of 组合测试 |
| MD15 | 层级管理/发起调整等入口若在 Vue 里硬编码路由/按钮，绕过动作与菜单元数据 | 入口优先由现有 `menu/route`/`ui_actions`（如 `open_hierarchy_admin`/`create_adjustment`）声明，通用工具栏/插槽按声明渲染；页面不新增专属领域入口组件或硬编码跳转 | §5.2、§12.2/12.3、§13.3 A4 | 入口动作单测；硬编码路由扫描；权限按钮显隐由元数据 permission 驱动 |

### 16.3 Tab → 元数据读模型映射（全 6 tab；实现按此声明）

| Tab | 对象 | `list.data_source.url`（端点） | 关键 `params_map` / `params_from_context` | 备注 |
|---|---|---|---|---|
| 组织 | `org` | `/api/v1/org-structure/orgs`（端点 15） | `id__in ← filters.id__in`；`as_of/include_history` | 含 `primary_manager` 派生列；无上下文时与旧 BO 列表等价；`org_type` 兼容展示不筛选 |
| 人事组织 | `org_unit` | `/api/v1/org-structure/org-units`（端点 16） | `id__in ← filters.id__in`；`as_of/include_history` | 历史负责人不取 `manager_employee_id` 投影 |
| 岗位 | `position` | `/api/v1/org-structure/positions`（端点 9） | `org_unit_id__in ← filters.org_unit_id__in`；`as_of/include_history` | `headcount/open` 由服务端字段返回；前端不算 |
| 人员/任职 | `employee`（assignment 视图） | `/api/v1/org-structure/employees`（端点 10） | `org_unit_id__in ← filters.org_unit_id__in`；`as_of/include_history` | 按 `as_of` 有效任职区间；前端不二次过滤 |
| 角色分派 | `org_role_assignment` | `/api/v1/org-structure/roles`（端点 6） | `org_id__in ← filters.org_id__in`；`org_entity`；`as_of/include_history` | 主负责人唯一来源；列表/详情共用 |
| 调整单 | `org_adjustment` | `/api/v1/org-structure/adjustments`（端点 11） | `id__in ← filters.id__in`；`as_of/include_history` | 列表只读；写动作走 `action_runtime` |

详情分区声明映射（全部走 `detail.tabs` 声明，不新增领域壳）：

| 分区 | 类型 | 端点 | 说明 |
|---|---|---|---|
| 基本信息 | `fields`（现有） | 详情记录自身 | 仅 schema 字段；`org_type` 兼容折叠 |
| 组织摘要/派生 | `readonly_aggregate` 或 `remote_table` | `/api/v1/org-structure/orgs/{id}/summary`（端点 13） | 主负责人/当前视图上级/安全层级上级/计数，`params_from_context: {as_of}` |
| 负责人与角色 | `remote_table` | `/api/v1/org-structure/roles`（端点 6） | `query: {org_entity: org, org_id: "{id}"}` + `as_of` |
| 岗位（组织下） | `remote_table` | `/api/v1/org-structure/positions`（端点 9） | 以 org 关联的 org_unit 范围参数查询 |
| 权限预览 | `readonly_aggregate`（扩展既有） | `/api/v1/orgs/{id}/permission-config`（端点 14） | 保留原响应兼容，增量字段 + `as_of` |
| 人员（兼容） | `association`（现有） | 平台关联端点 | 保留现有配置，不改语义 |
| 业务伙伴关系 | `association` + 存量 `customFetcher` | 存量 | 冻结不改；新分区不得效仿 |
| 历史 | `remote_table`（或既有 history） | `/api/v1/org-structure/entity-versions`（端点 12）/ versions（端点 3） | 各自真源分列，前端不 diff |

> 所有 `data_source` 必须声明 `url/items_path/total_path/params_map/params_from_context`；所有返回列（含派生列）须在端点契约测试中声明并断言；facade 端点薄委托现有 service/query engine，不重写 SQL/权限/租户。

### 16.4 元数据声明归属总表

| 声明位置 | 拥有的事实 | 消费方 / 校验 |
|---|---|---|
| `enum_type`/枚举迁移 seed | 枚举值域、label、颜色/顺序、启停 | 枚举 API/前端 resolver；后端校验；`org_domain --check` 校验策略 code 已注册 |
| 对象 YAML `fields` | 字段定义、类型、label、`value_help`/`enum_type` 引用 | 表单/列表/详情字段元数据、`lint_metamodel`、`validate_ui_view_config` 字段引用校验 |
| 对象 YAML `actions` / `action_runtime` / `ui_actions` / `seeds.permissions` | 动作契约、参数映射（`arg_map`）、展示入参（`input_fields`）、权限码 | 动作端点、DetailPage/列表动作渲染、交叉校验、权限迁移 |
| `org_domain.yaml` | 分类组合/行为策略、层级用途策略、角色/岗位策略、映射策略（仅 code 引用枚举） | `org_domain.py` 加载校验、service 行为、`org_domain --check` |
| `ui_view_config.hub` | `object_types/tabs/state_key`、`view_context`、`tree_views`、`scope_resolve`、本地 `filters` | `hubOptions` → MOMP/RemoteHierarchyTree/scope-resolve runner；`validate_ui_view_config`（收紧 schema） |
| `ui_view_config.list` | 列（含 `computed` 声明）、筛选、搜索、`data_source`（`params_map`/`params_from_context`） | `MetaListPage/useListQuery/buildFetcher`；validator（data_source 跳过字段引用时由端点契约兜底） |
| `ui_view_config.detail` | `tabs`（`fields`/`association`/`readonly_aggregate`/`remote_table`…）、`actions`（`input_fields`/`confirm_message`/`visible_when`/`permission`）、`params_from_context` | `detailSections.js` → `sectionRegistry.js` → 通用分区组件；`ui_view_derivation` 派生；validator |
| 通用前端薄层（`hubOptions/useHubViewContext/RemoteHierarchyTree/RemoteTableSection/useListQuery`） | 仅通用解释器/默认值与空态错误态 | 读声明渲染；不写领域矩阵/来源判断/标签表 |
| 领域后端薄层（`org_structure_api` 等） | 读模型端点实现（委托既有 service/query）、来源/as_of/权限/租户语义 | 返回目标 schema 字段；控制器只做参数校验/权限/序列化 |

### 16.5 元数据门禁与测试补充（并入 §11 / §13.5）

1. **Validator 单测（通用 fixture，不写 org 专属）**：新 `hub.*`/`tree_views`/`scope_resolve`/`params_from_context`/`remote_table` 合法与非法样例；拒绝 `legacy_fallback`/`scope_entity`/`view_field`/`badge_map` 和新键拼写错误；`tree_views.label` 必填；`detail.tabs[].type` 与注册表/白名单一致；`ui_actions.action` 交叉引用与写动作权限校验；`select.options` 非法硬编码被拒；未声明新键的旧对象（现有 6 hub 页面）零新增报错。
2. **元数据出口契约**：`/api/v2/meta/org/ui-config` 原样返回 `hub.view_context/tree_views/scope_resolve` 与 `detail.remote_table`（清缓存/重启后）；v1/v2 共用派生 parity；旧对象 ui-config/ui-meta 快照不变；端点字段与 `list.data_source` 声明列一致（含派生列）。
3. **读模型契约**：端点 15/16 无上下文输出与既有 BO 列表等价；所有 6 tab 的 `data_source` 在带 scope/as_of/分页组合下返回列齐、total 正确；`ReadonlyAggregateSection` 旧 URL/参数/响应逐项不变；新 `remote_table` 分区有加载/空/错/分页/权限单测。
4. **生成流水线**：改 schema 后执行并提交生成物（或确认无 diff）：`validate_ui_view_config` → `lint_metamodel` → `declaration_gate` → `sync_schema --generate`（+ `--source postgresql` 如涉及）→ `gen_capability_matrix` → `masterdata_registry --generate`；`gen_specs_index.py --check` 随文档变更；禁止手改 generated 文件。
5. **验收硬标准**：新增/调整 tab、列、筛选、动作、上下文参数、详情分区时，**代码 diff 中只应出现通用能力与 YAML 声明**；若必须改 Vue 组件才能加一个列/分区/动作，则视为元数据驱动缺口，先补通用能力再落领域声明。

---

## 17. 实施记录与发布说明（v1.3，2026-12-19）

### 17.1 已交付能力

| 能力 | 落点 | 说明 |
|---|---|---|
| 视图上下文（视角/架构/as_of/历史） | `hub.view_context` + `hubOptions.js` + `useHubViewContext.js` + MOMP | 组织/岗位/人员/权限四视角；`as_of` 非当天只读；来源模式徽标 |
| 服务端多树与 scope-resolve | `org_structure_api`（层级树/节点/scope-resolve）+ `RemoteHierarchyTree` | legacy/new 双来源；支持 `root_id` 懒加载（展开未加载子树按 `root_param` 拉取） |
| 多类型分类级联 | `value_help.source.depends_on` 通用能力 + `org.yaml org_subtype` | 后端按 `meta.core.org_domain:get_subtypes_for_kind` 求允许 code（不复制值域），父字段缺失返回空集；`org_type` 仅兼容展示，不参与筛选 |
| 权限口径追溯 | `org_api permission-config` 增量字段 + `ReadonlyAggregateSection.trace_spec` | 展示口径日期/来源模式/安全层级路径/边界说明；`trace_spec` 未声明时旧分区输出不变 |
| 岗位/人员分区 | `org.yaml` 详情 `org_positions`/`org_employees`/`org_position_tree` | 岗位汇报线只读子视图走 `position-tree` 服务端树 |
| 角色分派与调整单动作 | `org.yaml` remote_table actions / `ui_actions input_fields` + `RemoteTableSection` 动作参数弹窗 | 写入口唯一走 `org_role_assignment.*` / `org_adjustment.*` service actions |
| 调整向导 | `hub.view_context.wizard` + `CreateWizardDialog.vue` | 3 步（基本信息/明细/确认草稿），保存走 `org_adjustment.create` |
| 层级管理弹窗 | `hub.view_context.management` + MOMP 复用 + `org_hierarchy_version` 详情节点树 | 层级定义/层级版本只读列表；版本列表走 `data_source` 只读 facade（`query` 固定参数支持）；节点表/节点树分区 |
| 历史版本树 | 详情 `org_version_tree`（`remote_tree` 通用分区） | 按 `as_of`/`include_history` 只读展示，树不可勾选 |
| 运行时开关绑定 | `hub.view_context.runtime_config` + `runtimeFieldHints` | `ORG_ADJUSTMENT_ENFORCED` 开启时 `parent_id` 只读；关闭时展示 `inactive_hint` 兼容提示 |
| 只读树通用分区 | `detailSections`/`sectionRegistry`/`RemoteHierarchyTree` | 新增 `remote_tree` 分区类型，支持上下文参数与只读不可勾选 |
| 修复 | `PartyRelationsSection` 传递 `authStore` 使用 `props.authStore` | 修复组织详情抽屉打开时 setup ReferenceError 导致全局错误边界崩溃 |

### 17.2 测试与门禁

- 后端：`meta/tests/test_org_management_multiview_contract.py`（18 passed，含分类级联声明/枚举依赖过滤/trace_spec/inactive_hint 契约）、`meta/tests/api/test_org_structure_api.py`（22 passed，含只读接口 403 与跨租户隔离 404/空集）。
- 前端单测：`remoteTableSection.spec.js`、`detailFieldDefs.runtime.spec.js`、`treeUtils.spec.js`、`hubOptions.spec.js`、`useValueHelp.spec.js`、`boSearchHelpService.spec.js`、`sectionRegistry.spec.js`、`ValueHelpField.spec.js` 共 189 passed。
- E2E（worktree 测试库，slot1 3026/3030）：`e2e/features/org-management-multiview.spec.js` 覆盖视图上下文/视角切换/架构切换/向导草稿保存/层级管理弹窗/权限口径追溯；`arch-data.smoke.spec.js` 回归。
- 门禁：`validate_ui_view_config` 0 errors；`org_domain --check` OK；`masterdata_registry --check` OK；`gen_capability_matrix --check` OK。`declaration_gate` 仅剩既有 expense 19 条历史告警（非本轮引入）。

### 17.3 已知边界

- 枚举级联当前仅作用于表单 `ValueHelpField`（父字段变化清空非法子值并按依赖重载）；列表筛选仍为全量子类型选项，未做筛选栏联动。
- 层级版本只读列表依赖默认 security 层级定义存在；无定义时列表合法返回空态。
- `as_of` 历史态在 legacy 来源下不可追溯权限路径（返回兼容投影提示，不伪造历史）。

> 提交记录：`a4f954c5`（OM-UI-P0/P3 主体 13 切片）→ `fb294bd3`（P1/P2/P3 口径追溯/分类级联/兼容提示/只读树分区）→ 本次 E2E 与修复提交。
