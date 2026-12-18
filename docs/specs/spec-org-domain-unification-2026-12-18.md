# 组织域统一模型实施规格（OD-P0 ~ OD-P4）

> 状态：已细化，待实施（2026-12-18；基于 Oracle Fusion / Workday / 飞书 / Dynamics 365 头部产品研究与既有组织/权限/HCM spec 收口）
> 范围：组织域分型与元数据、多用途组织层级、组织生效版本与组织调整、岗位报告线、组织/权限边界与 Party 镜像策略
> 非目标：不重写财务 ledger/税务/intercompany/多公司账务；不做 Fusion 式“单行多 classification”物理合表；不物理合并 `org` / `org_unit`（保留为 OD-P4 的可选评估）；不替换既有权限引擎框架
> 上游依据：
> - `spec-masterdata-enterprise-followup-2026-12-18.md`（EM-P1 边界裁定：`org` / `org_unit` 分型并存、`security_org_id` 只映射不复制权限）
> - `spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md` + `research-hcm-m0-position-org-permission-2026-12-08.md` + `tasks-hcm-permission-projection-2026-12-08.md`
> - `spec-unified-resource-model-2026-11-01-v1.0.md`（FR-013 / FR-015：Party / Person / Employee / Resource / 组织关系）
> - 2026-12-18 头部产品研究：Fusion（统一 organization + 多 classification + 分类感知安全）、Workday（多 org type / subtype + 各自层级 + 角色继承 + organization assignments + Matrix Org）、飞书（通讯录 + 飞书人事多组织实体 + 生效版本 + 组织调整）、Dynamics 365（Party 统一身份 + Legal entity / Operating unit / Team + Purpose 多层级 + Position hierarchy types + company 硬隔离）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 不回退既有 EM 边界决议：org（安全/运营组织）与 org_unit（HCM 人员组织）继续分表、
   不合并、不双写；org_unit.security_org_id 只做权限映射，org_unit 不直接挂权限；
   employee.org_id = 法人雇主（org_legal_entity），assignment.org_unit_id = 人事组织。
2. 采用“逻辑统一 + 分型存储 + 类型化多用途层级 + 生效版本”路线（Dynamics/Workday/飞书混合）：
   不采用 Fusion 单行多 classification，不做大爆炸式物理合表。
3. 组织域全局词表/允许矩阵唯一真源：meta/config/org_domain.yaml；核心加载器
   meta/core/org_domain.py（只读加载、闭集校验、查表 API）；服务/工具/测试不得硬编码
   组织类型、子类型、层级用途清单。
4. 组织实体：
   - orgs：新增 org_kind（legal_entity | operating_unit | team）与 org_subtype；
     回填后新逻辑以 org_kind/org_subtype 为组织分类真源；org_type 过渡期保留为兼容列；
   - org_unit：保持 HCM 人员组织实体，org_type 继续作为 HCM 组织子类型，由 org_domain 校验；
   - org_functions：继续表达业务能力标签（warehouse/manufacturing/procurement/sales/...），
     不再承担“组织类型”真源；legal_entity/management_unit 与 org_kind/subtype 过渡期强制 parity。
5. 层级统一到多用途层级平台：org_hierarchy_def（code/purpose/scope_entity/status）
   + org_hierarchy_version（version_no/effective_from/effective_to/status）
   + org_hierarchy_node（version_id/org_entity/org_id/parent_org_id）
   + org_hierarchy_closure（version_id/ancestor/descendant/depth）；
   用途闭集与允许类型由 org_domain.yaml 声明，每个层级同构（同 entity store）、单父、无环。
   先回填 security（orgs.parent_id）与 management（org_unit.parent_id/既有 org_hierarchy），
   读路径经 OrgHierarchyService 兼容 facade 双读比对，稳定后再切换写路径。
6. 生效版本与组织调整：新增 org_adjustment（头） + org_adjustment_item（明细） +
   org_entity_version（按生效日的组织快照）；支持 draft→submitted→approved→published/cancelled，
   as_of 查询历史组织树/组织属性；已发布变更只能通过补偿调整回退；当日/未来生效由生效作业落地。
7. 岗位报告线：position_hierarchy_edge 支持多 hierarchy_type（reports_to/matrix/project...，
   词表来自 org_domain.yaml）；现有 position.reports_to_position_id 回填为 reports_to 边并保留为
   兼容列；assignment.manager_employee_id 过渡期保留，新写入服务校验与主岗位 reports_to 一致；
   虚线/矩阵走自定义 hierarchy_type，不改组织父树。
8. 权限边界：仅 purpose=security 且 can_grant_permission=true 的组织层级可参与
   org_permission_sets / org_data_permissions / OrgScopeService 解析；management/其他用途不得授权；
   org_members 投影继续走 assignment → org_unit → security_org_id → org；legal entity 只作为后续
   多法人硬隔离边界的组织类型起点，本 spec 不实现 ledger/账务隔离。
9. Party 镜像：OrgPartyMirrorService 改为读取 org_domain.party_mirror_policy；
   默认兼容现状（legal_entity/management_unit 相关组织镜像 party_internal），
   不默认镜像全部部门/团队。
10. DDL 只出现在 OD-P1~OD-P4；迁移 idempotent，带 migrate_conn / migrate_pg / verify_conn / rollback；
    不改 layering_baseline.json / tenant_raw_sql_baseline.json；所有错误码登记 error_codes + 消息目录。
11. 测试唯一入口：python D:/filework/test.py --root D:/filework/after-sales-worktree --file <path>；
    新增/修改 schema 后必跑元数据门禁：sync_schema、gen_tenant_tables --check、
    gen_uid_type_codes --check、schema_lint、declaration_gate、validate_ui_view_config、
    masterdata_registry --check、lint_metamodel --master-data、lint_tests、分层守卫。
12. 本 spec 按 OD-P0 → OD-P1 → OD-P2 → OD-P3 → OD-P4 串行推进；每切片独立可验收、可回滚、
    不要求后续切片存在才能上线。
```

### 0.1 新增错误码清单（统一登记 `meta/core/error_codes.py` + 消息目录）

| 错误码 | HTTP | 触发 |
|---|---|---|
| `ORG_DOMAIN_CONFIG_INVALID` | 500 | `org_domain.yaml` 缺键/非法枚举/矩阵不一致 |
| `ORG_KIND_INVALID` | 422 | 写入/查询使用不在闭集内的 org_kind |
| `ORG_SUBTYPE_INVALID` | 422 | subtype 不属于该 org_kind 或不在允许集合 |
| `ORG_SUBTYPE_MISMATCH` | 422 | org_subtype 与 org_kind / org_type 不匹配 |
| `ORG_HIERARCHY_DEF_INVALID` | 422 | 层级定义缺 purpose/scope 或 purpose 不允许该 scope |
| `ORG_HIERARCHY_PARENT_INVALID` | 422 | 父节点不属于同一层级/同一版本/允许类型 |
| `ORG_HIERARCHY_CYCLE` | 422 | 层级出现环或 self-parent |
| `ORG_HIERARCHY_DUPLICATE_PARENT` | 422 | 同层级同版本同一节点多个父级 |
| `ORG_HIERARCHY_VERSION_INVALID` | 422 | 版本状态/生效区间非法（重叠、倒挂、非草稿编辑） |
| `ORG_HIERARCHY_NOT_PUBLISHED` | 422 | 读/授权引用了未发布或已退役层级版本 |
| `ORG_ADJUSTMENT_STATE_INVALID` | 422 | 调整单状态不允许当前动作（如未审批即发布） |
| `ORG_ADJUSTMENT_ITEM_INVALID` | 422 | 明细类型/目标/payload 非法或同单冲突 |
| `ORG_ADJUSTMENT_APPLY_FAILED` | 422 | 生效作业应用明细失败（事务回滚） |
| `ORG_VERSION_NOT_FOUND` | 404 | 指定 `as_of` 无可用组织版本 |
| `POSITION_HIERARCHY_TYPE_INVALID` | 422 | 岗位报告线类型不在闭集或非主类型重复 |
| `POSITION_HIERARCHY_CYCLE` | 422 | 岗位报告线出现环/self-report |
| `ORG_PURPOSE_GRANT_FORBIDDEN` | 403 | 非 security 层级/组织被用于权限授予 |

---

## 1. 架构审视与边界裁定

| ID | 单一事实 | 裁定 | 唯一实现/声明 |
|---|---|---|---|
| A1 | 组织域分类词表 | 组织类型/子类型/层级用途/岗位报告线类型为声明式配置，不在 Python/前端/SQL 内联第二份 | `meta/config/org_domain.yaml` + `meta/core/org_domain.py` |
| A2 | `org` 与 `org_unit` | 保持两张组织实体表；`org` 侧新增 `org_kind/org_subtype`；`org_unit` 侧 `org_type` 作为 HCM 子类型并受配置校验；**不做物理合表** | `org.yaml` / `org_unit.yaml` + OD-P1 迁移 |
| A3 | 组织职能 vs 组织类型 | `org_functions` 只表达业务能力标签；`legal_entity`/`management_unit` 过渡期与 `org_kind`/`org_subtype` 双向 parity，稳定后新逻辑读 `org_kind`；`warehouse/manufacturing/...` 仍只从 `org_functions` 读取 | `meta/services/org_function_service.py`、`org_party_mirror_service.py`、`org_legal_entity` 视图 |
| A4 | 组织层级 | 多套层级按 `purpose` 隔离，同层级同构；每个节点在同一层级同版本单父、无环；禁止把安全树、人事树、财务/采购树混成一张单父树 | `OrgHierarchyService` + 新层级表；旧 `orgs.parent_id` / `org_unit.parent_id` / `org_hierarchy` 仅兼容/回填源 |
| A5 | 生效期与组织调整 | 组织本体属性/父级/负责人/状态变化走组织调整单 + 生效版本；历史按 `as_of` 查询；已生效变更只能补偿回退 | `OrgAdjustmentService` + `org_adjustment(_item)` + `org_entity_version` |
| A6 | 人员与组织 | `employee.org_id` 为法人雇主；`assignment.org_unit_id` 为人事组织（primary 为主岗）；多岗/兼职继续由 assignment 表达；组织主管不直接作为唯一汇报真源 | `employment` / `assignment` / `position` + OD-P4 报告线 |
| A7 | 权限边界 | 权限只认 security 用途层级上的 `org`；`org_unit` 不挂权限集，经 `org_unit.security_org_id` 投影；非 security 层级 `can_grant_permission=false`；不采用“多部门成员权限并集” | `OrgScopeService` / `permission_grant_resolver` / `org_permission_sets` / `org_data_permissions` |
| A8 | 岗位汇报线 | 直属汇报由 `position_hierarchy_edge(hierarchy_type='reports_to')` 表达；矩阵/虚线/项目汇报用自定义 `hierarchy_type`，不修改 `org_unit.parent_id` 或 `orgs.parent_id` | `PositionHierarchyService` + OD-P4 表 |
| A9 | Party 镜像 | 内部组织是否镜像为 Party 由策略声明；默认兼容现有机构（legal_entity/management_unit 相关组织），不默认镜像全部部门/团队；`party_internal` 视图与镜像服务同源 | `meta/config/org_domain.yaml` + `org_party_mirror_service.py` |
| A10 | 自定义/类组织对象 | 新增/修改组织域对象必须登记到 masterdata registry/scope 并过 lint；禁止无登记再造一套 `*_org*` 组织树 | `masterdata_registry` + `lint_metamodel` + `org_domain` 校验 |

### 1.1 头部产品结论回填（设计依据）

- **Fusion**：同一组织可挂多 classification，但权限按 classification/hierarchy 判定（按 department 树授权不代表获得 legal employer 权限）；我们取“权限按类型/用途隔离”的结论，不取其单行多分类存储。
- **Workday**：组织类型各自有层级、角色可沿层级继承；Worker 只属一个管理主组织，通过 organization assignments 挂 Company/Cost Center/Region；Matrix Org 独立承载虚线；我们取“多类型 + 类型化层级 + 主属组织 + 多个组织分配 + 角色/安全组隔离”的结论。
- **飞书**：通讯录一人多部门（主 + 副，加班协作规则叠加）；飞书人事把部门/公司/地点/成本中心/自定义组织做成多实体组织域，支持生效版本（`effective_from/expiration_date`）、组织调整、岗位/任职与直属/虚线上级；我们取“组织实体版本化 + 组织调整事件 + 岗位/任职分离”的结论，不取其通讯录多部门权限并集用于 HR 敏感数据。
- **Dynamics 365**：所有内部组织都是 Party；法人/运营单位/团队分型；多套层级按 Purpose 定义、草稿/发布/生效；Position 挂 Department + Legal entity、支持 reports-to 与自定义 Position hierarchy types、Worker 可多 Position 且有主岗位；company/legal entity 是默认硬数据边界；我们取“Party 身份基座 + 组织分型 + Purpose 层级 + 岗位报告线类型化”的结论，不照搬其财务 ledger/税务/intercompany 体系。

---

## 2. 目标模型

### 2.1 组织域配置：`meta/config/org_domain.yaml`

新增声明式配置（结构固定、无时间戳、确定性排序）；`meta/core/org_domain.py` 只读加载并校验，暴露 `org_kinds/org_subtypes/hierarchy_purposes/position_hierarchy_types/party_mirror_policy` 等查表函数；**不在代码内联词表**。

```yaml
version: 1

org_kinds:
  legal_entity:
    label: 法人主体
    entity_store: org
    party_mirror: true
  operating_unit:
    label: 运营单位
    entity_store: org
    party_mirror: conditional
  team:
    label: 团队
    entity_store: org
    party_mirror: false
    in_hierarchy: false
  hcm_org:
    label: 人事组织
    entity_store: org_unit
    party_mirror: false

# 允许的 kind -> subtype；org_unit 侧沿用 org_type 作为 HCM 子类型
org_subtypes:
  legal_entity: [company]
  operating_unit: [company, division, department, business_unit, cost_center, value_stream, warehouse, plant, other]
  team: [team]
  hcm_org: [company, business_unit, division, department, team]

# 层级用途：决定 scope entity、允许的 kind/subtype、是否可参与权限授予
hierarchy_purposes:
  security:
    label: 安全/业务授权层级
    scope_entities: [org]
    allowed_kinds: [legal_entity, operating_unit]
    allowed_subtypes: [company, division, department, business_unit, cost_center, value_stream, warehouse, plant, other]
    can_grant_permission: true
    root_policy: single_root_allowed
  management:
    label: HCM 管理汇报层级
    scope_entities: [org_unit]
    allowed_subtypes: [company, business_unit, division, department, team]
    can_grant_permission: false
    root_policy: single_root_allowed
  reporting:
    label: 经营/财务报表层级
    scope_entities: [org]
    allowed_kinds: [legal_entity, operating_unit]
    allowed_subtypes: [company, division, department, business_unit, cost_center, value_stream, other]
    can_grant_permission: false
    root_policy: single_root_allowed
  procurement:
    label: 采购政策层级
    scope_entities: [org]
    allowed_kinds: [legal_entity, operating_unit]
    allowed_subtypes: [company, division, department, business_unit, warehouse, plant, other]
    can_grant_permission: false
    root_policy: single_root_allowed
  establishment:
    label: 机构/经营场所层级
    scope_entities: [org]
    allowed_kinds: [operating_unit]
    allowed_subtypes: [business_unit, warehouse, plant, department, other]
    can_grant_permission: false
    root_policy: single_root_allowed

position_hierarchy_types:
  reports_to:
    label: 直接汇报
    is_primary: true
  matrix:
    label: 矩阵/虚线汇报
    is_primary: false
  project:
    label: 项目汇报
    is_primary: false

party_mirror_policy:
  mode: legacy_function_parity   # legacy_function_parity | org_kind
  mirror_kinds: [legal_entity]
  mirror_subtypes: [business_unit]
  mirror_functions: [legal_entity, management_unit]
  mirror_functions_mode: parity   # parity: kind/subtype 与 function 一致时才镜像；legacy_only: 仅 function

# orgs.org_type -> (org_kind, org_subtype) 的兼容回填映射（D-OD1 评审后固化）
legacy_org_type_map:
  company: {kind: operating_unit, subtype: company}
  division: {kind: operating_unit, subtype: division}
  department: {kind: operating_unit, subtype: department}
  team: {kind: team, subtype: team}
```

校验约束（加载期 + lint）：
- 顶层仅允许 `version/org_kinds/org_subtypes/hierarchy_purposes/position_hierarchy_types/party_mirror_policy/legacy_org_type_map`；
- 每个 `org_kinds[*].entity_store ∈ {org, org_unit}`；`party_mirror` 仅允许 `true/false/conditional`；
- `org_subtypes` 的键必须命中 `org_kinds`，值非空、无重复；
- `hierarchy_purposes[*].scope_entities` 必须是 `org_kinds.entity_store` 的子集；`allowed_kinds` 必须属于该 scope 的 kind；`allowed_subtypes` 必须属于对应 kind 的 subtype；
- 至少保留一个 `can_grant_permission: true` 且 `scope_entities` 含 `org` 的 purpose（默认 `security`）；
- `position_hierarchy_types` 必须恰有 0 或 1 个 `is_primary: true`（当前为 `reports_to`）；
- `party_mirror_policy.mode ∈ {legacy_function_parity, org_kind}`；`mirror_functions` 仅允许引用已知 `org_functions.function_type` 常量集合；`mirror_kinds/subtypes` 必须命中 `org_kinds/org_subtypes`；
- `legacy_org_type_map` 的键必须覆盖现有 `orgs.org_type` 闭集（department/team/division/company），映射结果必须通过 `org_kind/subtype` 校验。

### 2.2 组织分型（OD-P1）

`meta/schemas/org.yaml`（`orgs`）新增字段：

| 字段 | 类型 | 约束 | 语义/回填 |
|---|---|---|---|
| `org_kind` | string(32) | 必填（迁移回填后）；枚举来自 `org_domain.org_kinds` 中 `entity_store=org` 的键 | 组织大类：`legal_entity`（法人）/ `operating_unit`（运营单位）/ `team`（团队） |
| `org_subtype` | string(32) | 必填；必须属于 `org_subtypes[org_kind]` | 业务子类型；原 `org_type`（department/team/division/company）映射由配置 `legacy_org_type_map` 定义（见下） |

迁移回填规则（幂等；配置化，不在 SQL 中散落魔法值）：
1. `EXISTS org_functions(function_type='legal_entity')` → `org_kind='legal_entity'`, `org_subtype='company'`；
2. 否则 `org_type='team'` → `org_kind='team'`, `org_subtype='team'`；
3. 否则 `org_type IN ('department','division','company')` → `org_kind='operating_unit'`，`org_subtype` 取 `org_type`（`company` 无 legal_entity 职能时按配置映射为 `division` 或 `other`，以配置 `legacy_org_type_map` 为准，默认保留同值 `company` 需评审后配置）；
4. 未知值进入 `org_kind_backfill_errors` 报告（迁移 verify 阶段输出，不静默填默认）。

兼容策略：
- `orgs.org_type` 保留为兼容列（UI/旧 API/旧报表可读），但写路径由 `OrgService` 根据 `org_kind/org_subtype` 派生维护，禁止业务代码继续只写 `org_type`；
- `org_unit.org_type` 保留为 HCM 子类型（company/business_unit/division/department/team），新增校验：必须命中 `org_domain.org_subtypes.hcm_org`；不新增 `org_unit.org_kind`（实体类固定为 `hcm_org`，需要时由 `scope_entity` 识别）；
- `org_legal_entity` 视图：OD-P1 过渡期校验 `org_kind='legal_entity' ↔ org_functions(function_type='legal_entity')` parity；parity 通过后视图谓词切到 `org_kind='legal_entity'`，`OrgFunctionService` 增加/移除 `legal_entity` 时同步 `org_kind/org_subtype`（通过 org 调整单，不允许旁路直改）并在响应/错误码中给出变更结果；
- `OrgPartyMirrorService`：不直接写死 function；读取 `party_mirror_policy`；`mode=legacy_function_parity` 时要求 function 与 kind/subtype 一致才镜像；对 `party_internal`/`party_archive` 保持无删除、幂等；仅 `legal_entity`/`business_unit` 等镜像，不默认镜像 department/team。

### 2.3 多用途组织层级（OD-P2）

新增 schema / 表（字段名为建议逻辑设计，实施以 YAML validator 为准）：

#### `org_hierarchy_def`（`org_hierarchy_defs`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | 技术主键 |
| `code` | string(64) | 唯一编码（如 `security_default` / `hcm_management` / `group_reporting`） |
| `name` | string(200) | 层级名称 |
| `purpose` | string(32) | 必须命中 `org_domain.hierarchy_purposes` |
| `scope_entity` | string(16) | 必须命中 purpose.scope_entities；决定本层级只包含 `org` 或 `org_unit` |
| `status` | string(16) | `draft | published | retired`（当前生效版本的聚合状态） |
| `description` | text | 说明 |
| `created_at/created_by/updated_at/updated_by` | audit | 审计字段（按平台 audit_aspect 注入） |

约束：`UNIQUE(code)`；`purpose` + `scope_entity` 必须与配置允许矩阵一致；`retired` 不允许再被新授权/新调整引用。

#### `org_hierarchy_version`（`org_hierarchy_versions`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `hierarchy_id` | integer FK | → `org_hierarchy_defs.id`，restrict |
| `version_no` | integer | 同层级递增；`UNIQUE(hierarchy_id, version_no)` |
| `effective_from` | date | 生效起始日（含）；`UNIQUE(hierarchy_id, effective_from)` 防重叠 |
| `effective_to` | date nullable | 生效终止日（不含）；空 = 长期；与下一版本 `effective_from` 衔接，不允许重叠 |
| `status` | string(16) | `draft | published | retired` |
| `published_at/published_by` | datetime/int | 发布留痕 |
| `change_note` | string(500) | 变更说明/关联调整单 |

约束：
- 同一 hierarchy 任意时刻至多一个 `published` 版本覆盖同一 `as_of`；发布前由服务校验重叠、区间倒挂；
- `draft` 版本不可被业务查询/权限读取（`ORG_HIERARCHY_NOT_PUBLISHED`）；
- 修改草稿版本节点不改 published 版本；已发布版本不可改写，需新 draft 版本。

#### `org_hierarchy_node`（`org_hierarchy_nodes`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `hierarchy_id` | integer FK | 冗余/校验用 |
| `version_id` | integer FK | → `org_hierarchy_versions.id`，cascade 仅限草稿删除 |
| `org_entity` | string(16) | `org | org_unit`，必须等于 version 对应 def 的 `scope_entity` |
| `org_id` | integer | 对应实体表主键 |
| `parent_org_id` | integer nullable | 同层级同版本父节点 `org_id`；根为空 |
| `tree_order` | integer | 同级排序 |
| `is_root` | boolean | 派生/校验用（根节点） |

约束：`UNIQUE(version_id, org_entity, org_id)`；同版本内同一节点单父；类型/允许 kind/subtype 必须匹配 purpose 配置；`org_id` 必须存在且未停用（历史版本允许保留已停用节点，仅禁止新增引用）。

#### `org_hierarchy_closure`（`org_hierarchy_closures`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `hierarchy_id` | integer | 冗余便于查询 |
| `version_id` | integer FK | 所属版本 |
| `ancestor_entity` | string(16) | `org | org_unit` |
| `ancestor_id` | integer | 祖先组织 ID |
| `descendant_entity` | string(16) | 同 scope_entity |
| `descendant_id` | integer | 后代组织 ID |
| `depth` | integer | 自身行 depth=0 |

约束：`UNIQUE(version_id, ancestor_entity, ancestor_id, descendant_entity, descendant_id)`；由 `OrgHierarchyService` 在草稿校验/发布时全量重算，业务方禁止直写。

服务契约 `meta/services/org_hierarchy_service.py`：
- `list_hierarchies(purpose=None, scope_entity=None)`；
- `get_active_version(hierarchy_code_or_id, as_of=None)`：按 `published` 且 `effective_from <= as_of < effective_to` 取版本；无则 `ORG_HIERARCHY_NOT_PUBLISHED`；
- `create_draft_version(hierarchy_id, effective_from, copy_from_version=None)`：复制当前发布版本或按给定节点创建草稿；
- `validate_draft(version_id)`：单根/单父/无环/深度上限（沿用 10）/节点类型与 purpose 允许矩阵/节点存在性校验；
- `publish_version(version_id, effective_from=None, change_note=None, adjustment_id=None)`：校验通过后发布、衔接前一版本 `effective_to`、写审计；发布后写闭包；
- `as_of_tree(hierarchy_code, as_of=None, root_id=None, depth=None)`：按历史版本返回树；
- `ancestors/descendants(hierarchy_code, org_id, as_of=None, include_self=True)`：优先查闭包；
- `is_allowed_for_permission(hierarchy_id/purpose)`：仅 `purpose='security' AND can_grant_permission=true` 返回 true。

回填与兼容：
- `security_default`：从 `orgs.parent_id` 回填（含单根/多根按 root_policy 校验）；`orgs.parent_id` 继续维护为兼容列；
- `hcm_management`：从 `org_unit.parent_id` + 既有 `org_hierarchy` 闭包回填（`effective_from` 取闭包 `effective_start_date` 对应的版本）；
- 双读验证作业：对每个有效日期/每个样本 org 比较新旧树祖先集合与深度，差异输出报告；全量一致后才允许切换 `OrgScopeService` 读新层级；
- `org_hierarchy` 旧表保留只读兼容，P2 稳定后再评估废弃（不直接删表）。

### 2.4 组织生效版本与组织调整（OD-P3）

#### `org_adjustment`（`org_adjustments`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `adjustment_no` | string(64) | 唯一单号（按租户唯一） |
| `title` | string(200) | 调整标题 |
| `effective_date` | date | 统一生效日期 |
| `status` | string(16) | `draft | submitted | approved | published | cancelled` |
| `reason` | string(500) | 变更原因 |
| `scope_entities` | string(32) | 涉及实体（`org` / `org_unit` / `mixed`） |
| `submitted_by/at`、`approved_by/at`、`published_by/at` | audit | 审批/发布留痕 |
| `created_at/created_by/updated_at/updated_by` | audit | |

#### `org_adjustment_item`（`org_adjustment_items`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `adjustment_id` | integer FK | → `org_adjustments.id`，cascade 仅限草稿删除 |
| `item_type` | string(32) | 闭集：`create_org`、`update_org`、`deactivate_org`、`activate_org`、`move_parent`、`change_manager`、`change_subtype`、`publish_hierarchy`（按需扩展走配置） |
| `target_entity` | string(16) | `org | org_unit` |
| `target_id` | integer nullable | create 时为空，apply 后回填 |
| `payload_json` | text | 结构化变更内容（创建/更新字段、层级、父级、负责人等） |
| `before_json` | text nullable | 申请前快照（审计/补偿用） |
| `status` | string(16) | `pending | applied | failed | skipped` |
| `error_message` | string(500) | 失败原因 |

同单一致性校验（apply 前统一 validate）：
- 同单内同一 `(target_entity, target_id)` 不得出现互斥动作（如 deactivate + update 允许合并按顺序执行，create 后不可 move_parent 到未创建节点，除非节点也在同单创建）；
- `move_parent` 的父子关系在对应 purpose 层级发布时校验单父/无环/允许矩阵；同单内多个 move 需要整体重算后校验；
- `change_subtype` 必须满足 `org_domain` 的 kind/subtype 规则；`legal_entity` 变更需检查 `org_functions` parity 与 `org_unit.legal_entity_id`/`employment.legal_entity_id` 引用约束；
- 权限/状态：`draft` 可编辑；`submitted` 锁定编辑；`approved` 可等待生效或取消；`published` 只允许补偿调整单（新建 adjustment 指向原单号），不允许直接改历史版本。

#### `org_entity_version`（`org_entity_versions`）

为 `as_of` 查询与审计提供版本快照（先覆盖组织域常用字段，完整 BO 字段扩展在后续 slice 走 metadata）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `org_entity` | string(16) | `org | org_unit` |
| `org_id` | integer | 组织主键 |
| `version_no` | integer | 同组织递增；`UNIQUE(org_entity, org_id, version_no)` |
| `effective_from` | date | 生效日（含） |
| `effective_to` | date nullable | 终止日（不含） |
| `adjustment_id` | integer nullable | 产生该版本的调整单 |
| `adjustment_item_id` | integer nullable | 产生该版本的明细 |
| `code`、`name`、`org_kind`、`org_subtype`、`parent_id`、`status`、`manager_ref` | 快照 | 当前版本公共快照字段；`manager_ref` 统一存字符串/结构（`org` 存 manager_id，`org_unit` 存 manager_employee_id），细粒度字段进 `attributes_json` |
| `attributes_json` | text | 其他字段快照/扩展 |
| `created_at` | datetime | |

约束：同一 `(org_entity, org_id)` 的版本生效区间不重叠；当前表（`orgs`/`org_unit`）保存当前生效快照，由服务在版本生效时同步；`as_of` 查询读 `org_entity_version` + 对应层级版本，不能临时拼历史。

#### 服务与作业

- `OrgAdjustmentService`（`meta/services/org_adjustment_service.py`）：
  - `create_draft/create_item/update_item/submit/approve/cancel/publish`；
  - `apply_due_adjustments(as_of=None)` 幂等生效作业：扫描 `status='approved' AND effective_date <= as_of`，按 `effective_date, id` 事务应用，成功置 `published`，失败记录明细错误并整体回滚该单、状态保持 `approved`/置 `failed` 由配置决定（默认保持 `approved` 并告警，禁止半成功）；
  - 应用动作调用领域服务（`OrgService`/`OrgHierarchyService`/`PositionHierarchyService`），不直接散写 SQL；
- 定时任务：新增 job 声明（沿用现有 job 调度/参数体系）每日/按需执行 `apply_due_adjustments`；提供 CLI `python -m meta.tools...` 手动触发（幂等）；
- API：`org_adjustment` 作为 BO 走通用 CRUD + 状态动作（submit/approve/publish/cancel），敏感动作校验权限码 `org:adjustment:*`；列表/详情按 org 维度或租户权限隔离。

### 2.5 岗位报告线（OD-P4）

新增配置 `position_hierarchy_types`（已在 §2.1）；表：

#### `position_hierarchy_edge`（`position_hierarchy_edges`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `hierarchy_type_code` | string(32) | 命中 `position_hierarchy_types`（如 `reports_to`/`matrix`/`project`） |
| `position_id` | integer FK | 下属岗位（positions.id） |
| `reports_to_position_id` | integer FK | 上级岗位（positions.id） |
| `effective_from` | date | 生效起始日 |
| `effective_to` | date nullable | 生效终止日（空=长期） |
| `status` | string(16) | `active | inactive` |

约束：
- 同一 `hierarchy_type_code` 下同一岗位同一天至多一个有效上级（`effective_from` 区间不重叠、单父）；
- 禁止 self-report 与环（同 hierarchy_type 内校验，跨 type 不构成环）；
- 上级岗位必须存在且状态合法（历史保留允许已退役岗位，但新边校验 active）；
- `reports_to`（primary type）每个岗位至多一条当前有效边；`matrix`/`project` 可多条但同一上级去重。

回填与兼容：
- 从 `position.reports_to_position_id` 回填 `hierarchy_type_code='reports_to'` 边；`effective_from` 取 `position.created_at` 日期（空则 `1970-01-01`）或迁移基准日，`effective_to = NULL`；迁移 verify 检查非空 `reports_to_position_id` 全部有对应边、目标岗位存在；
- `position.reports_to_position_id` 保留为兼容列：P4 写路径以 `position_hierarchy_edge` 为真源，`Org/PositionService` 在岗位创建/变更时同步维护边，并通过校验确保列值 = 当前 `reports_to` 边；后续评估只读/删除；
- `assignment.manager_employee_id`：过渡期保留；新写入服务校验：若岗位有 `reports_to` 边且上级岗位有在职主岗占用，则解析直属经理；`assignment.manager_employee_id` 仅作快照/无岗位时的兼容覆盖，不反推组织层级；
- `org_unit.manager_employee_id`：P4 起不再作为汇报真源；组织“负责人”改由 manager 角色/管理岗位报告线派生（服务查询），旧列保留只读兼容并标记 deprecated；
- 虚线/矩阵：`matrix`/`project` 边 + 查询 API `reports_to_chain(position_id, hierarchy_type, as_of)`；不再为矩阵单独建组织表或改父树；
- 纯函数/服务 `meta/services/position_hierarchy_service.py`：`set_reporting_edge`、`end_edge`、`reports_to_of(position_id, hierarchy_type, as_of)`、`validate_no_cycle`、`sync_legacy_reports_to_column`（过渡）；所有消费者只读本服务，不各自写 SQL。

### 2.6 权限与安全边界（OD-P4）

- `OrgScopeService` / 权限解析：
  - 仅允许 `purpose='security'` 且 `can_grant_permission=true` 的层级参与 `org_permission_sets`、`org_data_permissions` 与 `permission_grant_resolver` 的 org 维度；
  - 过渡期 `OrgScopeService` 继续读 `orgs.parent_id`，经双读验证后改读 `security_default` 层级（`as_of` 口径一致）；`org_unit` 永不直接进入权限表，只能经 `org_unit.security_org_id → orgs.id` 投影；
  - `org_members` 投影继续走 `assignment.org_unit_id → org_unit.security_org_id → org.id`；多部门/兼职通过 `org_member` 派生+例外表达，禁止把多成员关系自动并集成权限（`source=manual/exception` 显式授权）；
  - `hierarchy_purpose` 校验失败返回 `ORG_PURPOSE_GRANT_FORBIDDEN`；禁止新增 `org_unit_permission_sets` 类表。
- 法人边界：
  - `org_kind='legal_entity'` 作为未来多法人硬隔离的边界锚点；`org_legal_entity` 视图切到 `org_kind` 后作为合法法人候选；
  - 涉及 `employment.legal_entity_id` / `employees.org_id` / `org_unit.legal_entity_id` 的跨法人引用校验：写入时目标必须为启用且 `org_kind='legal_entity'` 的 org；本 spec 不实现财务账务/跨公司隔离，仅提供组织域可校验边界；
  - `org_functions(function_type='legal_entity')` 与 `org_kind='legal_entity'` 的 parity 在 OD-P1 校验，稳定后新代码只读 kind。

### 2.7 主数据注册/元数据与门禁

- 新增 schema（`org_hierarchy_def`、`org_hierarchy_version`、`org_hierarchy_node`、`org_hierarchy_closure`、`org_adjustment`、`org_adjustment_item`、`org_entity_version`、`position_hierarchy_edge`）：
  - 按平台 BO 规范写 `meta/schemas/<id>.yaml`，含 `id/name/table_name/fields/indexes/relations/actions/ui_view_config/master_data_profile`；
  - `master_data_profile.domain=organization`、`owner=masterdata.organization`（层级/调整/岗位边按 owner 归属配置，`sharing` 按实际 `tenant`/`shared`）；
  - 必须有 `ui_view_config`（至少 list/detail；内部表可按既有 skip_auto_menu 约定）；关系目标用真实外键声明，禁止 `[...]` 占位；
  - 新表涉及 `tenant_id` 时生成器自动进入 `tenant_tables_generated.py`，必须在迁移中建对应索引/租户列（沿用平台默认）。
- `meta/core/org_domain.py`：
  - `load_org_domain(path=None)`、`org_kind_def(kind)`、`subtypes_for(kind)`、`hierarchy_purpose(purpose)`、`validate_org_classification(kind, subtype)`、`position_hierarchy_type(code)`、`party_mirror_policy()`；
  - 配置非法在导入/加载期抛 `ORG_DOMAIN_CONFIG_INVALID`（不回退默认值）。
- lint/registry：
  - 扩展 `lint_metamodel`（或新增 `meta/tools/org_domain_check.py`，供门禁调用）校验 config、schema 枚举、`org`/`org_unit` 枚举值与 config 一致、新表 profile/UI；
  - `masterdata_scope.yaml.required_first_batch` 是否需要纳入新 schema 由 EM registry 口径评审决定（至少 `org`/`org_unit` 已有；新表登记 profile 后可加入 `masterdata_registry` 校验，不破坏既有 74 对象基线）；
  - 禁止对组织域新增硬编码类型判断；所有判断经 `org_domain` + 元数据；必要时在 `meta/tests` 增加“无硬编码组织类型/用途”扫描测试。

---

## 3. 任务切片

### OD-P0：组织域配置与核心加载器（无 DDL）

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P0-1 | 新增 `meta/config/org_domain.yaml`（结构见 §2.1，含 `legacy_org_type_map`） | 配置加载通过；非法配置单测被拒 |
| OD-P0-2 | 新增 `meta/core/org_domain.py` + 校验；错误码 `ORG_DOMAIN_CONFIG_INVALID` 等登记 | 单测覆盖合法/缺键/非法 kind/subtype/purpose/矩阵冲突/主报告线类型重复 |
| OD-P0-3 | 新增 lint/工具入口（`python -m meta.tools.org_domain --check` 或并入 `lint_metamodel`），并接入门禁清单 | `--check` exit 0；fixture 校验失败能报具体键 |
| OD-P0-4 | `org_party_mirror_service` 读取 `party_mirror_policy` 的改造设计/兼容分支（先不切换默认行为） | 既有镜像测试通过；策略解析有单测 |

### OD-P1：`org` 组织分型与 Party 镜像策略切换

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P1-1 | `org.yaml` 增加 `org_kind`/`org_subtype`、索引（`tenant_id, org_kind, org_subtype, status`）、`master_data_profile.change_fields` 评审、`ui_view_config` 维护 | `validate_ui_view_config`/schema_lint/declaration_gate 通过 |
| OD-P1-2 | 迁移：新增列 + 回填（按 §2.2 规则/配置）+ verify/rollback；未知值报告 | 迁移幂等；verify 检查全量行均已映射且合法；rollback 可恢复 |
| OD-P1-3 | `OrgService`/`OrgFunctionService`/`org_party_mirror_service` 写路径切 `org_kind/org_subtype`；`org_legal_entity` 视图 parity 校验 | 新写入双字段一致；视图/镜像测试通过；旧 API 兼容 |
| OD-P1-4 | 测试：类型映射、function↔kind parity、party 镜像策略、`org_legal_entity` 候选集 | 新增/更新测试全绿；回归 `test_masterdata_enterprise_boundaries` 等 |

### OD-P2：多用途组织层级

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P2-1 | 新增 schema/migration：`org_hierarchy_def/version/node/closure`（字段/索引/租户/外键/审计） | 生成 DDL、PG DDL、tenant_tables、uid 类型检查通过；迁移幂等 |
| OD-P2-2 | 新增 `OrgHierarchyService` + 校验（单父/单根/无环/深度≤10/类型矩阵/草稿发布/as_of/闭包重算） | 单测覆盖全部错误码和发布衔接 |
| OD-P2-3 | 回填 `security_default`（orgs.parent_id）与 `hcm_management`（org_unit + 旧 org_hierarchy）；双读 parity 校验报告 | 样本/全量树祖先一致；差异清单为空或已评审 |
| OD-P2-4 | `OrgScopeService` 读路径兼容 facade（先旧后新，灰度开关/双读）；保留旧表兼容 | 旧权限测试全绿；新层级查询单测通过；不写双份 |
| OD-P2-5 | BO/API/UI：层级定义/版本/节点的最小 CRUD + 动作（创建草稿/发布/查看树） | 通用 BO 入口可用；权限/租户隔离；UI 无占位符 |

### OD-P3：生效版本与组织调整

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P3-1 | 新增 schema/migration：`org_adjustment`、`org_adjustment_item`、`org_entity_version` | 迁移/verify/rollback 通过；DDL 门禁通过 |
| OD-P3-2 | `OrgAdjustmentService` 生命周期 + 校验 + 补偿调整；权限码登记 | 状态机/互斥/权限/错误码单测通过 |
| OD-P3-3 | 生效作业：按生效日原子应用明细、写版本/更新当前表/层级/闭包/审计；幂等与失败回滚 | 未来生效/当日/失败回滚/重跑幂等单测通过 |
| OD-P3-4 | `as_of` 查询接口：组织属性/组织树/成员归属历史（与层级版本对齐） | 历史日期查询与当前视图一致；无版本返回明确错误 |
| OD-P3-5 | 副作用接线：`org_unit` 负责人/状态、`org` 类型/父级/启停、管理层级发布统一经调整单 | 禁止旁路写测试（直写被拦截/审计） |

### OD-P4：岗位报告线、权限边界与 Party/读面收口

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P4-1 | 新增 schema/migration：`position_hierarchy_edge`；回填现有 `position.reports_to_position_id` | 全量回填 verify；无环/单父校验 |
| OD-P4-2 | `PositionHierarchyService` + 直属/矩阵链查询；`assignment.manager_employee_id`/`org_unit.manager_employee_id` 兼容派生 | 直属/虚线/多岗/主岗测试通过；旧 HCM 回归通过 |
| OD-P4-3 | 权限 purpose 约束 + `OrgScopeService` 切 `security_default`（双读通过后）+ 法人边界引用校验 | 非 security 层级授权被拒；`org_unit` 无权限表入口；权限回归矩阵通过 |
| OD-P4-4 | Party 镜像策略最终切 `mode=org_kind`（若 P1 评审通过）；`party_internal`/`org_legal_entity`/`org_sales_org` 视图统一走 kind/subtype | 视图候选集与功能测试通过；无 party 删除/重复 |
| OD-P4-5 | 可选评估（不在本 spec 强制实施）：`org`/`org_unit` 是否物理收敛为“组织基础表 + 类型扩展”；输出评估报告与迁移方案，若实施另立 spec | 评估报告评审通过；本 spec 不实施合表 |

建议顺序：**P0 → P1 → P2（回填+双读）→ P3 → P4**；P2 的旧树读切换与 P3 的调整单写入存在耦合，必须等 P2 双读通过后再开放组织调整写组织父级/层级发布；P4 的岗位报告线可在 P2 后并行准备，但切权限写路径需等 P3 生效版本稳定。

---

## 4. 迁移、兼容与回滚

| 切片 | 迁移内容 | 回滚策略 |
|---|---|---|
| P0 | 无 DDL/无数据迁移 | 回退配置/代码即可；无状态 |
| P1 | `orgs` 加 2 列 + 回填；校验/索引 | rollback 前先 verify `org_kind/org_subtype` 非空；回退列/释放视图 parity 检查；保留备份快照表 |
| P2 | 新建 4 表 + 回填 security/management 版本/节点/闭包 | 回滚删除新表与回填数据；旧表/旧读路径不受影响；灰度开关关闭 |
| P3 | 新建 3 表 + 初始版本快照（从当前 org/org_unit 生成 version 1） | 回滚前禁止有未完成调整单；删除新表与快照；当前表由迁移前备份恢复（如需） |
| P4 | 新建 position edges + 回填；视图/服务切换 | 保留 `position.reports_to_position_id` 列；回退服务读回旧列；删除/归档新表 |

迁移通用要求：
- 每个迁移文件遵循平台 `MIGRATION_NAME`、`migrate_conn`、`migrate_pg`、`verify_conn`、`rollback`；版本号实施时取最新 +1，禁止复用版本号；
- 回填逻辑只从**单一映射配置**（`org_domain.yaml`）读取规则，迁移/verify/测试共用同一加载器；
- 所有迁移必须幂等（重复执行不重复插入/不覆盖已有人工调整），`verify` 不是只 count 行，必须校验关键不变量（无 NULL 未映射、单根/单父/无环、全量父级存在、闭包与树一致、版本区间不重叠）；
- 迁移执行后必须直接查 DB/读取验证副作用（L5），不以 exit 0 代替；
- 现存 `org_unit` / `orgs.parent_id` / `org_hierarchy` 在 P2/P3 期间保持兼容读取，不双写；确需同步由领域服务单向同步并写审计，最后根据灰度结果收敛。

---

## 5. 测试与门禁

### 5.1 新增测试

| 测试文件（建议） | 覆盖 |
|---|---|
| `meta/tests/test_org_domain_config.py` | 配置加载/闭集/允许矩阵/错误码/无硬编码扫描 |
| `meta/tests/test_org_domain_typing.py` | `orgs.org_kind/subtype` 回填规则、迁移 verify/rollback、function↔kind parity、`org_legal_entity`/镜像策略 |
| `meta/tests/service/org/test_org_hierarchy_service.py` | 层级定义/版本/节点/单父/无环/类型矩阵/草稿发布/as_of/闭包/旧树双读 parity |
| `meta/tests/service/org/test_org_adjustment.py` | 调整单状态机、互斥校验、生效作业、失败回滚、补偿调整、`as_of` 历史、审计 |
| `meta/tests/service/hcm/test_position_hierarchy.py` | 岗位报告边回填、reports_to/matrix/project、无环、主岗/多岗派生、旧列兼容 |
| `meta/tests/test_org_domain_permissions.py` | purpose 权限限制、非 security 拒绝、`org_unit` 不直接授权、resolver 回归、法人引用校验 |

测试要求：
- 使用现有测试基座（SQLite fixture/`schema_subset`/HCM fixture）与 `unittest.TestCase` 风格；涉及 raw SQL 的测试首行加 `# ALLOW_RAW_SQL: ...` 理由注释；
- 测试只走 `python D:/filework/test.py --root D:/filework/after-sales-worktree --file <path>`，禁止直接 pytest；
- 必跑既有回归：`test_masterdata_enterprise_boundaries.py`、`test_masterdata_enterprise_registry.py`、HCM 主数据/权限投影相关测试、`test_permission_*`/`permission_grant_resolver` 相关测试、`org`/`org_unit`/`org_function`/`org_member` 相关服务测试；
- 新增 schema/枚举后跑 `lint_metamodel`/`schema_lint`/`validate_ui_view_config`/`sync_schema`/`gen_tenant_tables`/`gen_uid_type_codes`/`masterdata_registry`/`lint_tests`/分层守卫。

### 5.2 验收矩阵（DoD）

| ID | 验收标准 | 证据 |
|---|---|---|
| AC-OD-1 | `org_domain.yaml` 为组织类型/子类型/用途/报告线类型的唯一词表；代码/测试无第二份硬编码 | 单测 + grep/lint |
| AC-OD-2 | `orgs` 每行有合法 `org_kind/org_subtype`；回填 100% 无未知值；`org_type` 兼容可读 | 迁移 verify + 测试 |
| AC-OD-3 | `org_unit.org_type` 均命中 HCM 子类型闭集；不新增 `org_unit` 权限挂载 | lint/test |
| AC-OD-4 | 多用途层级支持至少 `security`/`management`/`reporting`；每层级同构、单父、无环、深度≤10；草稿不可见、发布后按 `effective_from` 生效、支持 `as_of` 查询 | 层级服务单测 |
| AC-OD-5 | `orgs.parent_id` 与 `security_default` 双读 parity 一致；`org_unit.parent_id`+`org_hierarchy` 与 `hcm_management` 双读 parity 一致 | 迁移 parity 报告 + 测试 |
| AC-OD-6 | 组织调整单状态流转（draft/submitted/approved/published/cancelled）正确；未审批不可发布；失败整体回滚不半成功；重复生效作业幂等 | 调整服务测试 |
| AC-OD-7 | `as_of` 可查询历史组织树/属性；已生效变更不可直接改，只能补偿调整 | 版本测试 |
| AC-OD-8 | 岗位 `reports_to`/`matrix`/`project` 报告线可配、无自环、每 type 单父；旧 `position.reports_to_position_id` parity；多岗/主岗关系正确 | 岗位测试 |
| AC-OD-9 | 仅 security purpose（`can_grant_permission=true`）参与权限；非 security 授权明确报 `ORG_PURPOSE_GRANT_FORBIDDEN`；`org_unit` 仍只经 `security_org_id` 投影 | 权限测试 |
| AC-OD-10 | `org_party_mirror_service` 按策略镜像，legal_entity/management_unit parity 通过，无删除/重复，默认不镜像全部部门/团队 | 镜像测试 |
| AC-OD-11 | 新 schema 全部具备 `master_data_profile` 与 `ui_view_config`、关系外键声明合法、迁移/DDL/租户/UID 生成门禁通过 | 门禁命令输出 |
| AC-OD-12 | 不修改 `layering_baseline.json` / `tenant_raw_sql_baseline.json`；无新增 raw SQL 违规（带理由标注除外） | git diff + lint |
| AC-OD-13 | 新增测试与相关既有回归全绿；无新增慢文件告警 | `test.py` 输出 |
| AC-OD-14 | 文档同步：本 spec 状态/变更记录更新，`docs/specs/INDEX.md` 由 `scripts/gen_specs_index.py` 重生成 | git diff + INDEX |
| AC-OD-15 | 本 spec 不实施 `org`/`org_unit` 物理合表与财务 ledger/税务/多公司账务；OD-P4-5 仅输出评估报告 | 范围核对 |

---

## 6. 开放决策 / 非目标

### 6.1 开放决策（实施前评审）

| ID | 问题 | 默认建议 |
|---|---|---|
| D-OD1 | `org` 的 `legacy_org_type_map` 中无 `legal_entity` function 的 `company` 行映射为 `division` 还是 `other`？ | 默认保留 `company`→`operating_unit/company` 仅当评审确认；否则映射 `division/other` 并在迁移报告列出 |
| D-OD2 | `org_unit` 是否也增加 `org_kind` 字段？ | 不在本 spec 加；`org_unit` 固定为 `hcm_org` 实体类，靠 scope_entity 区分；物理收敛评估在 OD-P4-5 |
| D-OD3 | 组织调整单是否接入现有审批引擎？ | 优先复用现有审批/工作流；最小实现为状态动作 + 权限码，审批流接入在单独任务评估 |
| D-OD4 | 未来生效的组织父级/负责人变更是否允许 `published` 后改期？ | 不允许直接改已发布版本；未到生效日的 `approved` 可取消后新建；已生效走补偿调整 |
| D-OD5 | `party_mirror_policy` 最终是否镜像 operating_unit/team？ | 默认只镜像 `legal_entity` + 具备 `management_unit` 的 `business_unit`（对齐现状）；扩大范围需评审避免 party 膨胀 |
| D-OD6 | `position_hierarchy_edge` 是否替代 `position.reports_to_position_id` 列？ | 过渡期保留并 parity；至少一个稳定版本后再评估置只读/删除；本 spec 不删列 |

### 6.2 非目标（明确不做）

- 不做 Fusion 式单行多 classification；不将 `org`/`org_unit` 物理合并或新建统一大宽表；
- 不实现财务 ledger、会计科目、税务、币种、intercompany、多公司账务、自动合并报表；
- 不重写 `permission_grant_resolver`/统一权限框架，不新增“多部门成员权限并集”；
- 不实现完整编制规划/预算模块（仅预留组织调整/编制相关扩展点）；
- 不改变 `org_unit.security_org_id` 作为过渡期权限映射的事实；不改变既有 EM `master_data_profile`/registry/`org_functions` 登记口径；
- 不新增迁移引擎/调度器/审批引擎；复用现有 `migration_runner`、job 调度、审批与错误码基础设施；
- 不修改 `layering_baseline.json` / `tenant_raw_sql_baseline.json`，不新增 pytest 直接入口或 raw SQL 违规。

---

## 7. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-18 | v1.0 | 初稿细化：汇总 Fusion/Workday/飞书/Dynamics 组织模型结论；确定“逻辑统一 + 分型存储 + 多用途层级 + 生效版本”路线，拆分 OD-P0~OD-P4 切片、目标表结构、回填/回滚、权限边界、测试与验收矩阵 |
