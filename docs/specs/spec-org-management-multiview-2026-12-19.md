# 组织管理页多类型 / 多架构 / 多视角升级实施规格（OM-UI-P0 ~ OM-UI-P4）

> 状态：草案（未实施，2026-12-19）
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
9. 动作参数：ui_actions 支持声明 params（date/select/string/textarea 等）；
   publish(version) 需 effective_from/change_note、end(role/edge) 需 effective_to、create(version) 需 hierarchy_id/effective_from；
   参数由通用动作弹窗收集后调用已注册 service action，不在前端拼业务校验。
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
| 视图上下文（view context） | 页面一级状态：`perspective`（组织/岗位/人员/权限）、`architecture_view`（树视图 key，如 `security`/`management`/`position_reports_to`）、`as_of`（YYYY-MM-DD，默认当天）、`include_history`（是否显示停用/已结束区间） |
| 多类型 | `org_kind`（legal_entity/operating_unit/team）与 `org_subtype`（company/division/department/business_unit/other/team 等）；`org_unit` 专属 `hcm_org` 子类型由 `org_unit.yaml` 约束；`org_type` 仅兼容只读投影 |
| 多架构 | `org_hierarchy_def.purpose` 维度：`security`/`management`/`reporting`/`procurement`/`establishment`；岗位汇报线类型 `reports_to`/`matrix`/`project`；`org_unit.parent_id` 人事组织树 |
| 多视角 | 同一选中范围在不同对象/指标维度的呈现：组织视角、岗位视角、人员视角、权限视角 |
| scope 解析 | 树选中节点集合（勾选 ∪ 子孙）→ 归一化 `ids` 集合；按目标对象返回各自过滤字段的 ID 集；未选任何节点 = 不过滤（全量）；选中但无命中 = 空集哨兵（防后端跳过条件回退全量） |
| legacy 来源 | `meta/core/org_hierarchy_scope.py::source_mode(purpose) == 'legacy'`：读 `orgs.parent_id` / `org_unit.parent_id` / 旧 `org_hierarchy`；`new` 时读 `org_hierarchy_closure`/`node` |
| new 来源 | `source_mode == 'new'`：以 `org_hierarchy_*` 版本化层级为唯一读取来源，旧列仅兼容投影 |
| 主负责人 | `org_role_assignment` 中 `role_code='manager'` 且 `is_primary=1` 的有效区间记录（按 `as_of` 求值） |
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
- 节点徽标 label/颜色从元数据枚举解析，不在 `hub.tree_views.badge_map` 重复维护 label（如保留兼容 badge_map，后续逐步废弃）。
- 支持服务端搜索（code/name 模糊）与按 `root_id` 懒加载子树；首屏默认拉取完整树（上限见 §6.5）。
- 每个视图的 `source_mode`（new/legacy）与 `hierarchy` 元数据随树响应返回，页面在工具栏显示来源徽标。

### 4.4 右侧对象 tabs（`hub.object_types` / `hub.tabs`）

| tab key | 对象 | 默认 scope 解析 | 主要列（来自 ui_view_config，页面不写死） | 默认动作 | 读权限 |
|---|---|---|---|---|---|
| `org` | 组织 | 当前视图所选范围映射到 `org.id__in` | 名称、编码、`org_kind`、`org_subtype`、上级（当前视图上级/安全上级分列或详情展示）、主负责人（派生）、状态、成员数（兼容）、更新时间 | 新建、导出、导入、批量删除、发起调整（受 `ORG_ADJUSTMENT_ENFORCED` 控制） | `org:read` |
| `org_unit` | 人事组织 | org scope → `org_unit.id`（经 `security_org_id` 映射或组织视图 `org_unit` 节点） | 编码、名称、类型、上级、负责人（`manager_employee_id` 投影只读）、状态 | 只读列表（跳转 HCM 维护） | 既有 `org_unit:read` |
| `position` | 岗位 | org_unit scope → `position.org_unit_id__in` | 岗位编码、标题、所属人事组织、`hiring_status`、`status`、`fte_capacity`、`headcount_limit`、在岗人数（聚合只读） | 只读列表（跳转岗位维护） | `position_hierarchy:read`（或既有 position 读权限） |
| `employee` | 人员/任职 | scope → `assignment.org_unit_id__in` → 员工集合（按 `as_of` 求有效任职；主岗/兼岗标记） | 工号、姓名、法人雇主、人事组织、主岗（岗位/组织）、任职状态、生效区间 | 只读列表（跳转 HCM 员工页） | 既有 employee/assignment 读权限 |
| `org_role_assignment` | 角色分派 | scope → `org_id__in` / `org_entity` 映射 | 组织实体、组织、角色类型、承担者类型/姓名、主负责人、生效起止、状态 | 分派 / 结束 / 启用 / 停用（ui_actions + 参数弹窗） | `org_role:read` |
| `org_adjustment` | 变更/调整单 | scope → 调整单明细范围涉及的组织（服务端解析） | 调整单号、标题、生效日期、状态、范围实体、最近错误、提交/审批时间 | 新建调整、提交、审批、发布、取消（ui_actions） | `org_adjustment:read` |

> 说明：`org_hierarchy_version` / `org_hierarchy_def` 不放入右表主 tabs，通过工具栏「层级管理」入口进入只读管理页（§4.6），避免主页面 tabs 过载。
> `employee` / `position` / `org_unit` 读接口如已有通用 BO API 且满足 `as_of` 口径则复用；否则由 §6 的只读 facade 提供，**不得在页面做跨表拼接查询**。

### 4.5 详情抽屉分区（`ui_view_config.detail.tabs`）

| 分区 id | 标签 | 数据来源 | 内容/行为 | 写动作 |
|---|---|---|---|---|
| `basic` | 基本信息 | `org` + 当前视图树/角色解析 | `code/name/org_kind/org_subtype/status/parent（当前视图上级 + 安全层级上级，分别标注来源）/primary_manager（按 as_of）/description/org_type（兼容只读折叠）`；历史态标识 | 编辑（按 §7.3 降级/只读） |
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
    tree_views:                          # 新增：左树多视图声明（按 key）
      security:
        label: 安全层级
        kind: org_hierarchy
        purpose: security
        scope_entity: org
        tree_endpoint: /api/v1/org-structure/hierarchy/tree
        legacy_fallback: parent_id       # orgs.parent_id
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
        scope_entity: org_unit
        tree_endpoint: /api/v1/org-structure/hierarchy/tree
        legacy_fallback: org_unit_parent_id
        node_id_field: id
        label_field: name
        code_field: code
        badge_fields: [status, org_type]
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
      empty_sentinel: '-1'
    filters:
      org:
        scope_field: id
        mode: effective
      org_unit:
        scope_field: id
        view_field: security_org_id   # 安全层级选中 org → org_unit.security_org_id
        mode: effective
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
- `tree_views[*].kind` 支持 `org_hierarchy` / `position_hierarchy` / `bo_tree`；前端不直接查库，不自行递归 `parent_id`（仅 `bo_tree` 且未提供 `tree_endpoint` 时可退回旧客户端组树作为兼容）。
- `filters` 的 scope 字段由 `scope_resolve` 返回的目标对象 ID 集驱动；旧的 `filters.<tab>.field` / `bridge` 写法继续支持。
- `view_context` 未声明时，页面按现行 `hub.scope` 单树渲染（向后兼容既有 6 个 hub 页面）。
- 所有枚举 badge/label 来自元数据枚举解析（`enum_type`），YAML 不再维护第二份 label。

### 5.2 `ui_view_config` 对象配置调整

**`meta/schemas/org.yaml`（主要变更）**

- `list.columns`：
  - 保留 `name/code/org_kind/org_subtype/status/member_count/description/updated_at`；
  - 移除或默认隐藏 `org_type`（兼容列保留但标注「兼容投影」/不参与筛选）；
  - 新增只读派生列 `primary_manager`（来源：org_role_assignment 当前 primary manager，按 as_of 求值；渲染为姓名 + 承担者类型），属于只读计算列，不落列/不写回 `manager_id`。
  - 上级列在详情展示，列表可不重复展示或展示当前视图上级（如果视图树提供）。
- `list.filters`：`org_kind`（select，来自枚举）、`org_subtype`（select 级联）、`status`；不再提供 `org_type` 作为主筛选。
- `form`：
  - `org_kind`/`org_subtype` 级联（由平台 `value_help` 依赖/策略接口驱动，见 §5.5）；
  - `parent_id` 标注只读条件：`ORG_ADJUSTMENT_ENFORCED` 开启时只读并显示「请通过组织调整变更上级」+ 发起调整按钮；未开启时可直接编辑但提示「兼容期直写，将记入审计」；
  - 不展示 `manager_id`、`org_type`（或只读折叠）。
- `detail.tabs`：按 §4.5 增加 `roles`、`positions`、`permissions`（原 `permission_sets` + `permission_preview` 合并/保留）、`history`；保留 `members`（标注兼容）与 `party_relations`。
  - `readonly_aggregate` 端点扩展：`/api/v1/orgs/{id}/permission-config?as_of={as_of}`；新增只读聚合 `org_structure_summary`（端点 `/api/v1/org-structure/orgs/{id}/summary?as_of=`，返回 org_unit 数、岗位数、在岗人数、空缺岗位数、主负责人摘要），若平台暂不支持多聚合端点则先放 `customFetcher`/通用只读聚合配置。
- `ui_actions`：新增 `create_adjustment`（permission `org_adjustment:create`）、`open_hierarchy_admin`（permission `org_hierarchy:read`）；`create/export/import` 保持。

**新对象只读/管理入口配置（用于「层级管理」入口）**

- `org_hierarchy_def` / `org_hierarchy_version`：保持已声明的 `actions` / `ui_actions` / `action_runtime` / `seeds.permissions`；`ui_view_config` 补充列表列/详情、以及 `ui_actions` 的参数声明（§5.3）。
- `org_role_assignment`：`ui_view_config.list` 增加 `org_entity/org_id/role_code/assignee_type/assignee_id/is_primary/effective_from/effective_to/status`（已声明）；`ui_actions` 增加 `end`（需 `effective_to` 参数）与 `assign`（或在 tab 内打开分派弹窗）。
- `position_hierarchy_edge`：保持 `skip_generic_api: true`，本轮仅用于岗位树/人员 tab 的只读展示，不增加独立管理页（写动作经 service/调整单）。若后续开放，需新增参数化 `ui_actions` 与权限（已有 `position_hierarchy:write`）。

### 5.3 `ui_actions` 参数声明（新增通用能力）

在 `ui_actions` 条目上新增可选 `params`（数组），由通用动作弹窗渲染并校验后传给 action handler：

```yaml
ui_actions:
  publish:
    label: 发布
    icon: publish
    type: primary
    permission: org_hierarchy:publish
    action: org_hierarchy_version.publish
    visible_when: "status == 'draft'"
    params:
      - id: effective_from
        label: 生效日期
        type: date
        required: true
      - id: change_note
        label: 变更说明
        type: textarea
        required: false
  end:
    label: 结束
    icon: event_busy
    type: danger
    permission: org_role:end
    action: org_role_assignment.end
    visible_when: "status == 'active'"
    params:
      - id: effective_to
        label: 结束日期
        type: date
        required: true
```

- 参数类型：`date` / `datetime` / `string` / `textarea` / `number` / `select`（`options_source` 可引用枚举或 value_help）；`required/default/placeholder/help`。
- 参数收集后作为动作请求体 `params` 传入；`action_runtime` 的 `arg_map` 通过 `{params.<id>}` 读取，保持现有 service action 机制。
- 无 `params` 的 `ui_actions` 行为不变（直接调用）。
- 校验：`validate_ui_view_config` 增加 `ui_actions.params` 结构校验（type 枚举、id 唯一、required 布尔）；动作执行仍由 service 做业务校验与错误码返回。

### 5.4 as_of / readonly 上下文传递

- 只读历史态属于页面上下文，不写回业务数据：
  - 组件层：`MetaListPage`/详情分区接收 `as_of` 与 `readonly` props（由页面注入）；
  - 写动作（`ui_actions`、create/update/delete/batch）在 `as_of != today` 时统一禁用并显示 tooltip；
  - 后端只读查询接口显式接收 `as_of` 参数并返回 `{as_of, source_mode}`；写接口不因页面传入 as_of 而改变（服务端不会信任前端只读标记）。
- 元数据可声明 `supports_as_of: true`（`ui_view_config` 或 schema 顶层保留键）用于列表/详情接口的只读查询；未支持 as_of 的对象在历史态展示当前值并标注「历史态仅支持支持版本的对象」。

### 5.5 分类级联（不新增第二份选项表）

- 方案 A（优先）：`org.yaml` 的 `org_subtype` 字段 `value_help` 增加 `depends_on: org_kind` + `value_filter` 由后端策略接口按 `org_kind` 过滤合法 subtype（数据来自 `org_domain.yaml` + 元数据枚举）；
- 方案 B（如 value_help 暂不支持依赖）：新增只读接口 `GET /api/v1/org-structure/domain-policy` 返回 `subtypes_by_kind`（只返回 code，label 仍由枚举元数据解析），前端下拉按返回集合禁用非法项；服务端仍保留 `validate_org_classification` 最终校验。
- 禁止在 Vue/JS 内硬编码 `subtypes_by_kind` 或中文 label。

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

> 路径中 `org-structure` 为 facade 命名空间；实现时可按平台路由风格统一为 kebab-case。
> 端点 8/9/10 如现有通用 BO/查询接口已满足过滤与 `as_of` 需求，可先复用并在前端 adapter 中转换，但需要输出上述口径（尤其 `as_of` 有效任职/区间语义）；否则走 facade，禁止前端多请求拼装。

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
4. **负责人**：`org_role_assignment` 为负责人真源；`orgs.manager_id` / `org_unit.manager_employee_id` 是投影（页面只读展示投影或直接展示 role assignment）；不得通过页面写 `manager_id` 或 `org_members.is_manager`。
5. **岗位汇报线**：`position_hierarchy_edge` 为真源；`position.reports_to_position_id` 仅只读投影；`assignment.manager_employee_id` 仅无岗位兼容快照，页面不得据此反推组织/岗位树。
6. **权限边界**：权限只认 security purpose 且 `can_grant_permission=true` 的 org 层级；`org_unit` 不挂权限；`org_role_assignment` 与岗位均不是权限来源，页面权限视角必须显式标注；不改变 resolver 来源顺序/生效口径（权限快照 0 差异）。
7. **成员**：`org_members` 作为兼容展示保留，不再扩展 `is_manager` 语义；招聘/调动后的成员投影由后端服务维护，页面不旁路写。
8. **元数据优先**：新增/调整 UI 先改 `meta/schemas/*.yaml` 与 `ui_view_config` 并过 `validate_ui_view_config`；不在 Vue 中硬编码枚举/状态按钮/视图形状；生成物由脚本生成，不手改。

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
| OM-UI-P0-3 | 扩展 `ui_view_config.schema.json` 与 `validate_ui_view_config`：`hub.view_context` / `hub.tree_views` / `hub.scope_resolve` / `ui_actions.params` 结构校验；未声明时旧页面通过 | `validate_ui_view_config` 全绿；注入违规 fixture 能被拒；现有 6 个 hub 页面零改动通过 |
| OM-UI-P0-4 | 元数据更新首批：`org.yaml` 声明 `view_context` + `tree_views` + `scope_resolve`（灰度开关默认关）；`org_hierarchy_version.yaml` / `org_role_assignment.yaml` 补 `ui_actions.params`（publish/end 等） | `validate_ui_view_config`、`declaration_gate`、`org_domain --check`、`masterdata_registry --check` 全绿；schema 解析快照一致 |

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
| OM-UI-P3-1 | 通用动作参数弹窗组件（读取 `ui_actions.params`，类型渲染/校验/提交） | 单测：date/select/textarea/required；无参动作行为不变；取消不调用 |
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
- `meta/tests/test_org_domain_metadata.py` / 组织元数据测试：`hub.view_context`/`tree_views`/`scope_resolve`、`ui_actions.params`、分类级联配置合法；无硬编码第二份枚举。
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
| 多树源容器 | 扩展 `HierarchyScopeTree` 或新增 `RemoteHierarchyTree`；`options.scopeTree` 支持 `treeSource` | 调用声明式 `tree_endpoint`（参数由 `tree_views` 声明映射）、渲染 `nodes`（id/parent_id/label/code/badges/child_count）、搜索/root_id 懒加载/空态/错误重试/勾选 effective 事件 | 不内置 org 树/legacy `parent_id` 判断；`legacy_fallback` 由领域 API 返回 `source_mode` 后由声明处理 |
| scope 解析管线 | `MultiObjectHubPage.vue` 现有 `runBridges` 泛化 + `scope_resolve` runner（建议抽 composable） | 监听勾选 → 调用声明的 `scope_resolve.endpoint` → 把 `targets[obj].ids` 写入 filterStrategies 使用的响应式容器；空集哨兵；请求序号防竞态；失败降级策略按声明 | 不实现闭包/祖先 SQL、不硬编码 org/org_unit 映射；服务端解析逻辑归领域 |
| 列表远程取数 | `MetaListPage` 已有 `options.fetcher`；补充通用能力：把页面 `as_of/readonly` 上下文注入 fetcher params | 统一分页/排序/过滤参数传递、加载/空/错误态、只读态禁用 inline edit/写按钮 | 不写具体 endpoint 拼接；filters→请求参数映射由领域声明/fetcher 适配器提供 |
| 详情分区通用原语 | `DetailPage/detailSections.js` + `ObjectPage/sectionRegistry.js` + `ReadonlyAggregateSection` | 扩展通用只读分区能力：① `readonly_aggregate` 支持 `as_of`/只读上下文透传；② 可选新增 `remote_table`/`related_list` 通用分区（metadata：endpoint/query/columns/row_key/pagination/as_of/readonly） | 不在通用分区内写角色/岗位/权限判断；不把 `org_*` 分支加进 `AssociationSection.vue` |
| 动作参数弹窗与执行 | `MetaListPage` 动作链 + 新增通用 `ActionParamsDialog`（读取 `ui_actions.params`） | 解析 params 声明（date/datetime/string/textarea/number/select）、必填/默认/校验、确认弹窗、组 payload、权限/只读态禁用、错误码展示、成功后刷新协调 | 不硬编码具体动作参数语义（如 `effective_from` 含义由 YAML/领域 service 解释） |
| 分类级联机制 | 表单/SearchHelp 通用组件 + `value_help` 支持 `depends_on`（或通用 `remote options` 适配） | 按依赖字段动态过滤/禁用选项、清空非法值 | 不内置 org_kind/org_subtype 矩阵；策略数据归领域 |
| 元数据契约与校验 | `meta/tools/ui_view_config.schema.json`、`validate_ui_view_config.py`；必要时 `meta/core/declaration_schema.py` | `hub.view_context` / `hub.tree_views` / `hub.scope_resolve` / `ui_actions.params` 结构校验、id 唯一、type 枚举、旧配置兼容 | 不写 org 专属校验分支；不校验领域矩阵（由 `org_domain --check` 负责） |
| 通用前端守卫与测试 | `src/components/business/MultiObjectManagementPage/__tests__`、`hubOptions.spec.js`、`src/composables/__tests__` | 覆盖旧 6 个 hub 页面零回归、新契约解析、通用组件行为（参数弹窗/树源/as_of 只读/scope runner） | 不依赖 org 元数据/服务；测试用通用 fixture |
| 平台特性开关 | `config`/环境变量开关（如 `HUB_VIEW_CONTEXT_ENABLED`，名称另定） | 控制通用能力是否启用；未启用时走现行路径 | 不识别 org 业务开关（`ORG_HIERARCHY_*` 属领域） |

### 12.3 组织领域层（org domain）

| 能力 | 层内落点（现有/计划） | 领域职责 | 备注 |
|---|---|---|---|
| 页面声明配置 | `meta/schemas/org.yaml`（`hub.view_context` / `tree_views` / `scope_resolve` / tabs / detail / columns / filters / form / ui_actions.params`） | 声明视角、架构树用途、对象 tab、分区、参数、分类级联依赖、动作权限码 | 通用组件只消费声明；不新增 org 专属 Vue 壳 |
| 只读查询 facade | `meta/api/org_structure_api.py`（新增，委托 org services） | 端点 1–13：层级 defs/tree/versions/nodes、scope-resolve、roles、position-tree、org-units、positions、employees、adjustments、entity-versions、org summary | 权限装饰器/租户条件复用平台契约；业务口径全在本层 |
| 层级/source 口径 | `meta/core/org_hierarchy_scope.py`、`meta/services/org_hierarchy_service.py` | `source_mode` legacy/new、默认层级选择、版本 as_of 覆盖、闭包子树、`legacy_fallback` 计算并写入响应 `source_mode/hierarchy` | 页面不做来源判断；legacy 行为/错误关闭在服务层 |
| 角色分派/岗位/调整单语义 | `org_role_service.py`、`position_hierarchy_service.py`、`org_adjustment_service.py` | as_of 区间查询、primary manager、岗位汇报树、调整单范围解析、生效版本与错误码 | 写动作由已有 `action_runtime` service actions 承载 |
| 权限预览与边界 | `meta/api/org_api.py`（`/orgs/{id}/permission-config` 增量）+ `OrgService`/权限 helper | `security_path`、`source_trace`、as_of 口径、权限快照 0 差异；标注 org_unit 无权限/角色分派非权限来源 | 不允许通用层拼权限来源；不查授权表旁路 |
| 分类策略与级联数据 | `meta/config/org_domain.yaml`、`meta/core/org_domain.py`、`meta/schemas/org.yaml`；必要时 `GET /api/v1/org-structure/domain-policy` | kind→subtype 合法矩阵、hcm_org 归属、校验错误码；只返回 code（label 走枚举元数据） | 通用层只消费依赖字段机制 |
| 动作声明与参数映射 | `org_hierarchy_def.yaml` / `org_hierarchy_version.yaml` / `org_role_assignment.yaml` / `org_adjustment.yaml` 的 `actions` / `ui_actions.params` / `action_runtime.arg_map` | 参数到 service 方法的映射、错误映射、权限码绑定；写动作业务校验 | `ui_actions.params` 的 `select` 选项如引用枚举，只引用元数据枚举 code |
| 权限码与迁移 | `v629__org_domain_actions_permissions.py`、`meta/tests/test_org_domain_*.py` | 新增权限码镜像、领域回归测试 | 通用层不感知具体权限码 |
| 领域前端（尽量少） | 优先通过 `org.yaml` 通用分区/fetcher 完成；确需定制时放 `src/components/business/org/` 或注入 `customFetcher` | 复杂复合展示（如组织摘要/权限预览）的领域适配；不回写通用组件 | 若 `customFetcher` 仅是 org 专用，命名与实现归属 org，避免其他对象复用误伤 |
| 领域测试与 E2E | `meta/tests/api/test_org_structure_api.py`、org 元数据/服务测试、org-management E2E 场景 | legacy/new 矩阵、as_of、权限/租户、调整单流程、分类级联、org 页面回归 | 通用能力测试在平台目录，互不混放 |

### 12.4 现有扩展点复用 vs 新增（避免重造轮子）

| 需求 | 现有可复用扩展点 | 是否新增通用能力 | 说明 |
|---|---|---|---|
| 左树注入 | `options.scopeTree.component/props/events` | 是（通用树源 `treeSource` 契约） | 保持 `HierarchyScopeTree` 兼容，org 不写专用树组件 |
| 树选择→右表过滤 | `options.filterStrategies` + `options.scopeAdapter` + `hubOptions.js` 的 `bridge` | 是（`scope_resolve` runner 泛化 `runBridges`） | 后端 `scope-resolve` 是领域实现；前端 runner 是通用机制 |
| 右表自定义数据源 | `MetaListPage` 的 `options.fetcher`（已在 `useMetaListPage.js:82` 透传） | 小增强（把页面 context/as_of/readonly 统一注入 fetcher 参数） | 各 tab 的 fetcher 适配器由 org 领域提供或声明式 endpoint |
| 详情分区只读展示 | `readonly_aggregate`（endpoint 注入）+ `customFetcher`（`AssociationSection`） | 是（新增通用 `remote_table`/`related_list` 分区，优先替代 `customFetcher` 堆叠） | org 的 roles/positions/history 用通用远程分区 + endpoint；不把 `org_*` 分支塞入 `AssociationSection.vue` |
| 动作按钮与权限 | `ui_actions` + `visible_when` + permission + 现有 action 执行链 | 是（`ui_actions.params` 声明 + 通用参数弹窗；readonly/context 门控） | 参数业务含义与 service 校验归领域 |
| 表单分类级联 | `value_help` + 枚举元数据 | 是（`depends_on`/远程 options 依赖机制） | `org_domain.yaml` 策略是领域真源；不得前端硬编码 |
| 元数据校验 | `ui_view_config.schema.json` + `validate_ui_view_config` | 是（新契约键结构校验） | 领域枚举/策略校验由 `org_domain --check` 承担 |
| as_of/历史语义 | 页面上下文 + 通用请求参数透传 | 是（只做上下文与只读态机制） | `as_of` 如何影响版本/区间/来源是领域 service/API 语义 |

### 12.5 拆分提交与审查清单

- **通用能力提交**（建议先做、独立测试）：
  1. `hubOptions`/`useViewContext`/树源组件/scope runner/`ActionParamsDialog`/通用 `remote_table` 分区/`MetaListPage` fetcher context 注入；
  2. `ui_view_config.schema.json` + `validate_ui_view_config.py` 契约扩展；
  3. 通用组件单测（旧 6 hub 页面回归 + 新夹具）。
- **组织领域提交**（依赖通用契约）：
  1. `org_structure_api.py` + 权限/租户/legacy-new/as_of 单测；
  2. `org.yaml` 与相关 schema 的 `ui_view_config` / `ui_actions.params` 声明；
  3. 组织详情分区 endpoint 适配（优先复用通用远程分区）、调整单向导和层级管理入口（由声明驱动）；
  4. 领域 E2E。
- **Review 红线**：
  - 通用层 diff 中若出现 `org` / `org_unit` / `security` / `manager` / `position` 等领域字面量或 import `meta.services.org_*`，直接驳回；
  - 领域层若复制通用组件（新建 OrgManagementPage.vue 壳、独立树/列表实现），直接驳回；
  - `ui_view_config` 中出现前端第二份枚举 label/选项表，或新增 `customFetcher` 分支塞进通用共享组件，直接驳回。

---

## 13. 风险与开放问题

| # | 风险/问题 | 影响 | 建议/待拍板 |
|---|---|---|---|
| 1 | 复合树（management 下 org/org_unit 混合节点）与现有左树“单对象 ID”假设不同 | 组件与 scope 键需扩展 | 采用服务端节点 `entity_type + entity_id` + 稳定 `id`；scope-resolve 屏蔽差异；P1 先做 security + position 两纯实体视图，再开放混合视图 |
| 2 | `as_of` 依赖 `new` 来源与已发布版本；legacy 环境体验受限 | 灰度期用户困惑 | 明确来源徽标 + legacy 提示；feature flag 默认关，按租户/环境开启 |
| 3 | 权限预览扩展不能改变既有权限结果 | 回归风险 | 新增字段增量、不改计算；权限快照 0 差异作为验收硬门槛 |
| 4 | `org_role_assignment`/`position_hierarchy_edge` 回填数据完整度（manager/投影 parity） | 页面显示的负责人/岗位树可能与旧投影不一致 | 展示 `source_mode`/parity 提示；以角色分派真源展示；OD-P4 parity 报告作为前置 |
| 5 | 服务端树/scope-resolve 性能（大组织、多 tab、多视图） | 首屏慢 | 闭包表 + 字段裁剪 + 缓存 + 懒加载；P4 压测基线 |
| 6 | `ui_actions.params` 为平台新能力，影响通用动作执行链 | 兼容风险 | 无 `params` 时保持原逻辑；只扩展 payload 收集；validate schema 先行 |
| 7 | 混合“拖拽调整”需求（国内竞品预期） | 用户预期差 | 本期不做拖拽直写；用调整单向导承接；后续可基于 `org_adjustment` 做只读模拟/拖拽草稿（另立 spec） |
| 8 | 大组织中的 `org_unit`/`employee` 权限码命名需与既有 HCM 权限对齐 | 403/可见性不一致 | 实现前 grep 既有权限码/测试确认；facade 复用既有读权限码，不新增同义权限 |
| 9 | `org_type` 兼容列/历史链接/用户习惯 | 升级后误读 | 列表默认隐藏或标注兼容；筛选/表单只使用 `org_kind/org_subtype` |
| 10 | 是否在本页集成 `org_unit` 维护（写） | 范围膨胀 | 本期只读 + 跳转 HCM；写维护仍在 HCM 组织页 |

**待拍板（建议）**：
1. OM-UI-P1 首批视图范围：建议 `security` + `management` + `position_reports_to` + `org_units`；`reporting`/`procurement`/`establishment`/`matrix`/`project` 随 P1 后段或 P2 开放。
2. 右表是否首期包含 `employee`/`position` tab，或先以详情 `positions` 分区承接（建议首期右表含 `position` 与 `org_role_assignment`，`employee` 在 P2 加入）。
3. 灰度开关命名 `ORG_MGMT_MULTIVIEW_UI` 与开关归属（环境变量/租户配置/特性开关表）。
4. 调整单创建入口首期范围（仅移动上级，还是同时支持层级版本发布）。
