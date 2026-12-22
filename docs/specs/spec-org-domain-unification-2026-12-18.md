# 组织域统一模型实施规格（OD-P0 ~ OD-P4）

> 状态：主体已实施（v1.8，2026-12-18 OD-P0~OD-P4 主体落地；P0/P1 提交 44ee7d1e、P2 提交 c58a61c4、P3 提交 c526b831、P4 提交 149a7553；2026-12-22 追加 §8 组织模型收敛细化 OMC-P0~OMC-P4：明确语义模型、元数据契约、统一读 facade、权威切换与 legacy 字段退场；切换开关目标改为切换后默认 new，当前代码默认仍为 legacy/关闭，由 OMC 任务逐项收口；2026-12-22 v1.6 追加 §9 对象模型视角的单一事实规范审视（S1~S10、语义命名、D-OD9~D-OD12、AC-OMC-7~11）；v1.7 追加 §10 头部产品基准（Workday/SuccessFactors/Oracle HCM/Dynamics 365/北森/飞书）与 §11 通用化防重模式（SSOT-P1~P8、S11~S12、D-OD13~D-OD14、AC-OMC-12~17）；v1.8 追加 §12 元数据模型规范审视（M1~M10、元数据键契约、L-M1~L-M9 lint 规则、OMC-M 任务与 AC-OMC-18~20）；2026-12-22 §12 OMC-M0~M3 已实施（M0 提交 6ba9b6fa、M1 提交 4afaf8f0，M2/M3 见 §12.7 执行记录）；OD-P4-5 仅评估不执行物理合表）
> 范围：组织域分型与元数据、多用途组织层级、组织生效版本与组织调整、岗位报告线、组织/权限边界与 Party 镜像策略
> 非目标：不重写财务 ledger/税务/intercompany/多公司账务；不做 Fusion 式“单行多 classification”物理合表；不物理合并 `org` / `org_unit`（保留为 OD-P4-5 的可选评估）；不替换既有权限引擎框架
> 上游依据：
> - `spec-masterdata-enterprise-followup-2026-12-18.md`（EM-P1 边界裁定：`org` / `org_unit` 分型并存、`security_org_id` 只映射不复制权限）
> - `spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md` + `research-hcm-m0-position-org-permission-2026-12-08.md` + `tasks-hcm-permission-projection-2026-12-08.md`
> - `spec-unified-resource-model-2026-11-01-v1.0.md`（Party / Person / Employee / Resource / 组织关系）
> - 2026-12-18 头部产品研究：Fusion、Workday、飞书、Dynamics 365

---

## 0. 实现契约摘要（≤50 行）

```text
1. 非回退项：org（安全/运营组织）与 org_unit（HCM 人员组织）继续分表、不合并、不双写；
   org_unit.security_org_id 只做权限映射，org_unit 不直接挂权限；
   employee.org_id 不是人事组织（为法人雇主兼容投影），assignment.org_unit_id 才是人事组织。
2. 单一事实总规则：每个业务事实只允许一个 canonical 真源 + 由唯一服务维护的派生投影；
   禁止两个可写入口、禁止独立 SQL 重算派生、禁止手工改 generated_schema*.sql。
3. 词表/策略分层（元数据模型驱动）：
   - enum_type 元数据枚举注册表：org_kind/org_subtype/org_hierarchy_purpose/
     position_hierarchy_type/org_role_type/org_function_type 及状态枚举的值+label+排序
     唯一真源（迁移 seed；字段通过 ui.enum_type/value_help/semantics.enum_type_ref 引用）；
   - meta/config/org_domain.yaml：只放组合/行为策略矩阵（按枚举 code 引用）、镜像策略、
     legacy 映射；不复制 label/完整值清单；
   - meta/core/org_domain.py：读元数据枚举提供者 + 校验策略闭包；org_function.ALL 与
     org_function_type 元数据枚举双向 parity（漂移即失败）；业务代码/前端/服务不得硬编码第二份词表。
4. 组织分类：orgs 新增 org_kind + org_subtype 为唯一分类真源；org_type 为兼容派生投影
   （唯一写手 OrgService/OrgClassificationService）；org_functions 仅保留业务职能标签
   （cost_center/warehouse/manufacturing/sales/...），不再把业务职能塞进 subtype；
   legal_entity 的 canonical 为 org_kind='legal_entity'，org_functions(function_type='legal_entity')
   仅过渡期派生投影；org_legal_entity / party_internal 视图由 schema 声明生成，禁止手改 SQL。
5. 法人/雇佣：org 法人身份真源=orgs.org_kind='legal_entity'；人员法人雇主真源=
   employment.legal_entity_id；employees.org_id 为主雇佣兼容投影（唯一写手 HCM 服务）；
   org_unit.legal_entity_id 是组织默认法人属性，不是人的事实。
6. 多用途层级：org_hierarchy_def/active|inactive + is_default、org_hierarchy_version
   (draft|published|archived，遵循 business_config 能力)、org_hierarchy_node、org_hierarchy_closure（派生缓存）；
   过渡期旧表（orgs.parent_id / org_unit.parent_id / 旧 org_hierarchy）仍为权威，
   新表只回填只读、双读校验；按 purpose 逐一切换唯一写手 OrgHierarchyService，
   旧列变为兼容投影，旧 org_hierarchy 冻结；禁止双写、禁止业务直改 parent_id。
7. 生效版本与调整：org_adjustment / org_adjustment_item / org_entity_version；
   新表区域一律半开区间 [effective_from, effective_to)；versioned 字段变更唯一入口
   OrgAdjustmentService（开关 ORG_ADJUSTMENT_ENFORCED）；未来生效由幂等作业落地；
   单明细失败整单回滚，状态保持 approved 并记录 last_error/retry_count（不半成功）。
8. 岗位与组织负责人：position_hierarchy_edge（reports_to/matrix/project）为汇报线真源，
   position.reports_to_position_id 为投影；org_role_assignment（manager 等）为组织负责人
   真源，orgs.manager_id / org_unit.manager_employee_id 为投影；assignment.manager_employee_id
   仅为无岗位兼容快照，不得反推组织层级；三者语义不同，不得互写。
9. 成员/权限：HR 真源 employment→assignment；org_members 的 derived 行仅由
   org_membership_projection_service 生成（manual/exception 行为独立真源）；
   org_unit→org 映射只允许单一共享 helper；权限只认 security purpose 且
   can_grant_permission=true 的 org 层级，OrgScopeService 不再新增第二套递归 CTE。
10. Party 镜像：org_domain.party_mirror_policy 唯一定义（mirror_kinds/subtypes/functions），
    OrgPartyMirrorService 去掉本地 SUBJECT_FUNCTIONS 副本；默认只镜像法人/business_unit/
    management_unit 组织，不默认镜像全部部门/团队；不删除已有 party。
11. 元数据优先（Schema-first）：所有新对象/字段/枚举/状态流转/动作/UI/能力分类先落
    meta/schemas/*.yaml + enum_type seed；过 declaration_gate/lint_metamodel/
    bo_capabilities 约束/validate_ui_view_config；再由生成器出 DDL/快照，迁移只做数据/
    回填/必要 ALTER 并与生成的 schema 语义一致；禁止手改 generated 文件。
12. 测试唯一入口：python D:/filework/test.py --root D:/filework/after-sales-worktree --file <path>；
    门禁：sync_schema、gen_tenant_tables --check、gen_uid_type_codes --check、schema_lint、
    declaration_gate、validate_ui_view_config、gen_capability_matrix --check、
    masterdata_registry --check、lint_metamodel --master-data、lint_tests、分层守卫。
```

### 0.1 新增/修订错误码（统一登记 `meta/core/error_codes.py` + 消息目录）

| 错误码 | HTTP | 触发 |
|---|---|---|
| `ORG_DOMAIN_CONFIG_INVALID` | 500 | `org_domain.yaml` 缺键/非法枚举/矩阵不一致 |
| `ORG_KIND_INVALID` / `ORG_SUBTYPE_INVALID` | 422 | 值不在闭集或 subtype 不属于该 kind |
| `ORG_SUBTYPE_MISMATCH` | 422 | kind/subtype/兼容 org_type 映射冲突 |
| `ORG_CLASSIFICATION_WRITE_FORBIDDEN` | 422 | 非唯一写手直改 `org_kind/org_subtype/org_type` |
| `ORG_FUNCTION_PARITY_CONFLICT` | 422 | legal_entity 投影与 org_kind 冲突 |
| `ORG_HIERARCHY_DEF_INVALID` | 422 | 层级定义缺 purpose/scope 或 purpose 不允许该 scope |
| `ORG_HIERARCHY_DEFAULT_CONFLICT` | 422 | 同一 purpose 多个 active 默认层级 |
| `ORG_HIERARCHY_PARENT_INVALID` / `ORG_HIERARCHY_CYCLE` / `ORG_HIERARCHY_DUPLICATE_PARENT` | 422 | 父节点非法/成环/多父 |
| `ORG_HIERARCHY_VERSION_INVALID` | 422 | 版本状态/生效区间非法或重叠 |
| `ORG_HIERARCHY_NOT_PUBLISHED` | 422 | 查询/授权引用未发布/已退役版本 |
| `ORG_HIERARCHY_READ_ONLY` | 409 | 新层级表处于只读回填/双读阶段仍被写入 |
| `ORG_ADJUSTMENT_STATE_INVALID` | 422 | 调整单状态不允许当前动作 |
| `ORG_ADJUSTMENT_NOT_EFFECTIVE` | 422 | 未到生效日提前 publish/apply |
| `ORG_ADJUSTMENT_ITEM_INVALID` | 422 | 明细类型/目标/payload 非法或同单互斥 |
| `ORG_ADJUSTMENT_APPLY_FAILED` | 422 | 生效作业应用明细失败（整单已回滚） |
| `ORG_VERSION_NOT_FOUND` | 404 | 指定 `as_of` 无可用组织版本 |
| `ORG_ROLE_INVALID` / `ORG_ROLE_ASSIGNMENT_CONFLICT` | 422 | 角色码非法/同组织主负责人冲突或区间重叠 |
| `POSITION_HIERARCHY_TYPE_INVALID` / `POSITION_HIERARCHY_CYCLE` | 422 | 岗位报告线类型非法/成环 |
| `ORG_PURPOSE_GRANT_FORBIDDEN` | 403 | 非 security 层级/组织被用于权限授予 |
| `ORG_SECURITY_MAPPING_MISSING` | 422 | 有效组织成员缺少 `org_unit.security_org_id` 映射 |

---

## 1. 单一事实规范审视（SSOT Audit）

### 1.1 审计发现与修订（v1.0 → v1.1）

| # | v1.0 的双真源/歧义 | 修订裁定（v1.1） | 唯一真源 / 防护 |
|---|---|---|---|
| 1 | `org_subtypes` 含 cost_center/value_stream/warehouse/plant，与 `org_functions` 多职能标签重复 | **拆清语义**：subtype 仅表达组织结构性类别（company/division/department/business_unit/team/other）；cost_center/warehouse/manufacturing/sales 等留在 `org_functions` 多值标签，不再进 subtype | 元数据 `org_subtype` 枚举 + `org_domain.yaml` 策略矩阵 + `org_function_type` 枚举；lint/测试禁止同义值同时出现 |
| 2 | legal_entity 同时由 `org_kind`、`org_functions.function_type='legal_entity'`、`org_legal_entity` 视图谓词三处表达且都可写 | **`org_kind='legal_entity'` 为唯一真源**；`org_functions.legal_entity` 仅为过渡期派生投影，由唯一服务维护；`org_legal_entity` 视图改读 kind（经 schema 声明重生成） | OrgClassificationService 单写手；`OrgFunctionService.add/remove('legal_entity')` 必须委托 classification 服务 |
| 3 | 新配置自称唯一词表，但 `org_function.py::ALL` 是现有职能词表真源 | 分层声明：`org_function.ALL` 继续是 `function_type` 合法值唯一真源；`org_domain.yaml` 只引用策略子集并按 `ALL` 校验，不复制 12 项清单 | `org_domain.py` import `org_function`；迁移/测试断言无硬编码第二份 |
| 4 | `org_type` 既是旧真源又要兼容派生，但 kind/subtype→org_type 映射有损且未定义写手 | 明确 `org_type` 为**只读兼容投影**，唯一写手 OrgService；配置补齐 `compat_org_type_by_subtype`；UI/旧 API 可读，新逻辑禁止以其判断分类 | 迁移回填 + 写入派生 + 禁止 CRUD 直改的守卫/测试 |
| 5 | 新旧层级表“兼容/双读/不双写”未定义各阶段谁权威、谁可写 | **分阶段定权威**：P2 旧树权威、新表只读回填+双读；按 purpose 切换后新表权威、旧列兼容投影、旧 `org_hierarchy` 冻结；单一写手 OrgHierarchyService；不做双写 | 迁移+切片任务+parity 作业+写守卫测试 |
| 6 | `employees.org_id`、`employment.legal_entity_id`、`org_unit.legal_entity_id` 均被称为法人引用但未分主从 | 人员法人雇主真源=`employment.legal_entity_id`；`employees.org_id`=主雇佣兼容投影（HCM 服务写）；`org_unit.legal_entity_id`=组织默认法人属性；视图统一走 kind | 单一投影服务 + DQ/回归断言 |
| 7 | 权限/成员存在多套读取/映射路径：`meta/core/org_scope.py`、`org_scope_service.py`、`permission_grant_resolver`、`org_membership_projection_service` 各自读取或递归 | 明确事实归属：assignment 为 HR 真源，org_members derived 为投影（唯一写手 projection 服务），manual/exception 独立；`org_unit→org` 映射只留一个共享 helper；权限读取统一 resolver/org_scope；`OrgScopeService` 的递归子树改为 `OrgHierarchyService` 提供，不新增第二套 SQL | 共享 helper + 删除/委托旧递归 + 测试禁止新增重复查询 |
| 8 | 岗位/经理/组织负责人多字段并存且 v1.0 未定义“组织角色表” | **三事实分离**：岗位直属/矩阵=`position_hierarchy_edge`；组织负责人=`org_role_assignment`；历史字段 `position.reports_to_position_id`、`orgs.manager_id`、`org_unit.manager_employee_id`、`assignment.manager_employee_id` 分别降为投影/兼容快照，单一写手 | 两个领域服务；写入守卫与 parity 测试 |
| 9 | `org_hierarchy_def.status` 与 version status 双状态；默认安全层级未定义 | def 只保留 `active|inactive` + `is_default`（同 purpose 唯一 active 默认，匹配 master_data 能力）；version 为 `draft|published|archived`（匹配 business_config 发布流）且区间不重叠；当前版本由查询派生，不冗余存标志 | 元数据 capabilities 校验 + 服务校验 `ORG_HIERARCHY_DEFAULT_CONFLICT` |
| 10 | 区间边界、调整失败状态含糊（“由配置决定”） | 新表统一半开区间 `[effective_from, effective_to)`；调整失败整单回滚、状态保持 `approved`、写 `last_error/retry_count/last_attempt_at`，不依赖配置歧义 | 迁移/服务/测试统一断言 |
| 11 | 新对象是否进主数据 registry、是否给 generic API/UI 未定 | 增加对象治理矩阵（§2.8）：主数据对象给 profile + UI；派生/内部/事务表不给 profile、关闭 generic API（`skip_generic_api`）或显式列出 | registry/lint/UI 门禁逐对象校验 |
| 12 | 视图 SQL 直接改 generated 文件会形成第二份真源 | 所有视图谓词在 schema YAML 视图声明中维护，改声明后运行生成器输出 SQLite/PG DDL，禁止手改生成 SQL | 生成器 + `sync_schema --check` + 测试 |

### 1.2 单一事实归属矩阵（SSOT Ownership Matrix）

| 事实 | Canonical 真源 | 派生/兼容投影 | 唯一写手 | 读取约束/守卫 |
|---|---|---|---|---|
| 组织分类（法人/运营/团队+子类型） | `orgs.org_kind` + `orgs.org_subtype` | `orgs.org_type`（只读投影）；`org_functions.legal_entity`（过渡投影） | `OrgService` / `OrgClassificationService`（P3 后经调整单） | CRUD 直改 kind/subtype/org_type 拦截；lint/parity |
| 业务职能 | `org_functions.function_type`（值域 `org_function.ALL`） | `party_internal` 视图按策略派生；`org_legal_entity` 不再由其派生 | `OrgFunctionService`（legal_entity 委托分类服务） | 与 subtype 语义不重复；绩效/生效日期口径保持现状 |
| 法人主体候选 | `orgs.org_kind='legal_entity'` | `org_legal_entity` 视图 | 同组织分类 | 视图声明生成；迁移 parity |
| 人员法人雇主 | `employment.legal_entity_id` | `employees.org_id`（主雇佣投影） | HCM employment 服务（`meta/services/employment_service.py` 等现有入口） | 多雇佣时以主雇佣为准；冲突阻断/报告 |
| 组织默认法人 | `org_unit.legal_entity_id`（组织属性） | — | `OrgUnitService` | 目标必须为 active legal_entity |
| 组织层级结构 | 切换前：旧 `orgs.parent_id` / `org_unit.parent_id` + 旧 `org_hierarchy`；切换后：`org_hierarchy_node`（按 purpose 版本） | 切换后 `orgs.parent_id` / `org_unit.parent_id` 为投影；旧 `org_hierarchy` 冻结；`org_hierarchy_closure` 为派生缓存 | 切换后仅 `OrgHierarchyService` | 业务代码禁止直改 parent_id / 旧 closure；读经 service/facade |
| 组织历史版本 | `org_entity_version`（按生效区间） | 当前表 `orgs`/`org_unit` 当前快照 | `OrgAdjustmentService` + `OrgHierarchyService` | `as_of` 只读版本；`ORG_ADJUSTMENT_ENFORCED` 控制写入口 |
| 组织调整流程 | `org_adjustment` + `org_adjustment_item` | 审计日志/版本记录 | `OrgAdjustmentService` | 无旁路写版本化字段 |
| 岗位汇报线 | `position_hierarchy_edge` | `position.reports_to_position_id`（当前 reports_to 投影） | `PositionHierarchyService` | 旧列只读；不得直接维护环/多父 |
| 员工直属经理 | 由主岗位 `reports_to` 边 + 上级岗位在职占用推导 | `assignment.manager_employee_id`（无岗位/历史兼容快照） | 岗位/任职服务 | 新写入不得反向修改边；冲突报告 |
| 组织负责人/角色 | `org_role_assignment` | `orgs.manager_id`、`org_unit.manager_employee_id` | `OrgRoleService` | 旧字段只读兼容；与直属经理语义分离 |
| HR 组织成员关系 | `assignment`（有效、active）+ `org_members` 的 manual/exception 行 | `org_members` 的 `source='derived'` 行（含 `source_assignment_id`） | `org_membership_projection_service`（derived）；人工入口（manual/exception） | derived 行不可手改；`org_unit→org` 映射共享 helper |
| 组织权限/可见范围 | `org_permission_sets` / `org_data_permissions` on security hierarchy + `org_members` | `permission_grant_resolver` 解析结果、`OrgScopeService.visible_org_ids` 缓存 | 权限配置服务 + security 层级 | 只认 security purpose；`org_unit` 无权限入口；`ORG_SECURITY_MAPPING_MISSING` |
| Party 内部表示 | `parties(source='org', org_id)` + 镜像策略 | `party_internal` 视图 | `OrgPartyMirrorService` | 策略唯一来源 `org_domain.yaml`；不删除已有 party |
| 组织域词表 | `meta/config/org_domain.yaml` | 无 | 配置评审 + `org_domain.py` | 代码/迁移/测试不得复制闭集 |

---

## 2. 目标模型

### 2.1 组织域配置：`meta/config/org_domain.yaml`

`meta/core/org_domain.py` 只读加载并校验；`org_function.py::ALL` 继续作为 function_type 合法值唯一真源，本配置只引用策略子集。

**值/标签真源归元数据枚举系统**：`org_kind / org_subtype / org_hierarchy_purpose / position_hierarchy_type / org_role_type / org_function_type` 以及新状态枚举统一注册到平台 `enum_type`/`enum_types`（迁移 seed，模式同 `v475__hcm_core_enums.py`），字段通过 `ui.enum_type` / `semantics.enum_type_ref` / `value_help.source={type: enum, enum_type_id}` 引用；**`org_domain.yaml` 不复制枚举值标签清单，只声明组合/行为策略（按枚举 code 引用）**，加载期校验策略引用的 code 必须存在于枚举注册表。

```yaml
version: 1

# 以下 code 的 label/排序/启停归 enum_type 元数据（org_kind/org_subtype 枚举），此处只放行为策略
org_kind_policy:
  legal_entity:   {entity_store: org, party_mirror: true}
  operating_unit: {entity_store: org, party_mirror: conditional}
  team:           {entity_store: org, party_mirror: false, in_hierarchy: false}
  hcm_org:        {entity_store: org_unit, party_mirror: false}

# subtype 只表达组织结构类别；cost_center/warehouse/manufacturing/sales 等仍是 org_functions 多值标签
subtypes_by_kind:
  legal_entity: [company]
  operating_unit: [company, division, department, business_unit, other]
  team: [team]
  hcm_org: [company, business_unit, division, department, team]

# code/label 归 enum_type 元数据（org_hierarchy_purpose）；此处只声明矩阵/行为
hierarchy_purpose_policy:
  security:
    scope_entities: [org]
    allowed_kinds: [legal_entity, operating_unit]
    allowed_subtypes: [company, division, department, business_unit, other]
    can_grant_permission: true
    root_policy: single_root_allowed
  management:
    scope_entities: [org_unit]
    allowed_subtypes: [company, business_unit, division, department, team]
    can_grant_permission: false
    root_policy: single_root_allowed
  reporting:
    scope_entities: [org]
    allowed_kinds: [legal_entity, operating_unit]
    allowed_subtypes: [company, division, department, business_unit, other]
    can_grant_permission: false
    root_policy: single_root_allowed
  procurement:
    scope_entities: [org]
    allowed_kinds: [legal_entity, operating_unit]
    allowed_subtypes: [company, division, department, business_unit, other]
    can_grant_permission: false
    root_policy: single_root_allowed
  establishment:
    scope_entities: [org]
    allowed_kinds: [operating_unit]
    allowed_subtypes: [business_unit, department, other]
    can_grant_permission: false
    root_policy: single_root_allowed

position_hierarchy_policy:
  primary_code: reports_to   # 唯一主类型；其余 code（matrix/project 等）归 enum_type 元数据
  require_single_parent_per_type: true
  allow_self: false

org_role_policy:
  manager_code: manager
  primary_role_codes: [manager]
  assignee_types_by_role: {manager: [employee, user]}

# 镜像策略：满足任一条件即镜像我方内部 Party（默认沿用现状，不镜像全部部门/团队）
party_mirror_policy:
  mirror_kinds: [legal_entity]
  mirror_subtypes: [business_unit]
  mirror_functions: [management_unit]
  never_mirror_subtypes: [department, team]

# orgs.org_type <-> org_kind/org_subtype 兼容映射（有损，仅供兼容投影；code 均须存在于元数据枚举）
legacy_org_type_map:
  company: {kind: operating_unit, subtype: company}
  division: {kind: operating_unit, subtype: division}
  department: {kind: operating_unit, subtype: department}
  team: {kind: team, subtype: team}

compat_org_type_by_subtype:
  legal_entity/company: company
  operating_unit/company: company
  operating_unit/division: division
  operating_unit/business_unit: division
  operating_unit/department: department
  operating_unit/other: department
  team/team: team
```

校验约束（加载期 + lint + 元数据一致性）：
- 顶层仅允许 `version/org_kind_policy/subtypes_by_kind/hierarchy_purpose_policy/position_hierarchy_policy/org_role_policy/party_mirror_policy/legacy_org_type_map/compat_org_type_by_subtype`；
- **覆盖与引用校验**：`org_kind_policy` 键集合必须等于元数据 `org_kind` 枚举启用值集合；`subtypes_by_kind` 覆盖全部 kind 且每个 subtype 都必须存在于元数据 `org_subtype` 枚举；`hierarchy_purpose_policy` 键集合等于 `org_hierarchy_purpose` 枚举启用值；引用的 kind/subtype 必须存在于对应元数据枚举；任一缺失/孤儿 code 均报 `ORG_DOMAIN_CONFIG_INVALID`（不静默）；
- `entity_store ∈ {org, org_unit}`；`party_mirror ∈ {true,false,conditional}`；
- `subtypes_by_kind` 值不得包含 `org_function.ALL` 中的业务职能码（如 cost_center/warehouse/manufacturing/sales 等）；
- `hierarchy_purpose_policy` 至少一个 `can_grant_permission: true` 且 scope 含 `org` 的 purpose；
- `position_hierarchy_policy.primary_code` 必须是元数据 `position_hierarchy_type` 枚举中的启用值；如枚举含多个 is_primary 标志，由元数据/enum 属性唯一约束；`org_role_policy.manager_code` 必须存在于元数据 `org_role_type` 枚举，且 role 主负责人规则由服务校验；
- `party_mirror_policy` 的 kind/subtype/function 均须存在于元数据枚举/`org_function_type` 枚举；
- `legacy_org_type_map` 覆盖 orgs.org_type 元数据枚举闭集；`compat_org_type_by_subtype` 覆盖 `subtypes_by_kind` 所有组合且值命中 orgs.org_type 枚举。

### 2.2 组织分型与兼容投影（OD-P1）

`meta/schemas/org.yaml`（`orgs`）新增 `org_kind`、`org_subtype`（必填，迁移回填后；枚举受 `org_domain` 校验）；索引 `(tenant_id, org_kind, org_subtype, status)`。

迁移回填（幂等；规则来自配置，不在 SQL 散落魔数）：
1. 存在 `org_functions.function_type='legal_entity'` → `org_kind='legal_entity'`, `org_subtype='company'`；
2. 否则 `org_type='team'` → `team/team`；
3. 否则按 `legacy_org_type_map`（company→operating_unit/company、division→operating_unit/division、department→operating_unit/department）；
4. 冲突/未知值输出到 `org_kind_backfill_conflicts`（如 legal_entity 同时 org_type='team' 等），迁移 verify 必须报告并阻断“静默默认”。

写入与投影：
- `OrgClassificationService`（可由 `OrgService` 复用）是 `org_kind/org_subtype/org_type` 唯一写手；写入时按 `compat_org_type_by_subtype` 派生 `org_type`；P3 后经调整单写入；
- `OrgFunctionService.add_function('legal_entity')` 委托 classification 服务将 org 置为 `legal_entity/company`，并确保投影函数行存在；`remove_function('legal_entity')` 不能直接删投影行，必须走分类变更（降为 operating_unit/other 等）并同步视图/party 策略；P1 过渡期保留投影行，P4 parity 稳定后再评估删除该函数码；
- 直接通过通用 CRUD 写 `org_kind/org_subtype/org_type` 被守卫/字段只读配置拦截（`ORG_CLASSIFICATION_WRITE_FORBIDDEN`）；
- `org_unit.org_type` 保持 HCM 子类型，迁移 verify 校验全部命中 `subtypes_by_kind.hcm_org`（并与元数据 `org_unit.org_type` 枚举一致）；
- `org_functions` 读取口径保持现状（行存在即 active；`effective_from/effective_to` 本 spec 不改语义），避免悄然改变既有权限/视图行为。

### 2.3 法人/雇佣单一事实（OD-P1）

| 事实 | canonical | 投影/派生 | 校验 |
|---|---|---|---|
| org 是否为法人 | `orgs.org_kind='legal_entity'` | `org_legal_entity` 视图（schema 声明重生成）、`org_functions legal_entity` 过渡投影 | P1 后视图改读 kind；函数行与 kind parity（`ORG_FUNCTION_PARITY_CONFLICT`） |
| 人员法人雇主 | `employment.legal_entity_id` → `orgs(id)` 要求 kind=legal_entity | `employees.org_id`（主雇佣兼容投影） | 同一 employee 有效 employment 唯一（既有约束）；多雇佣时投影=主雇佣法人，冲突写入阻断/报告 |
| 人事组织默认法人 | `org_unit.legal_entity_id` | — | 目标必须 active + kind=legal_entity |
| 组织主体 party | `party_mirror_policy` 决定的 org 集合 → `parties(source='org', org_id)` | `party_internal` 视图（schema 声明重生成） | 镜像策略唯一来源 org_domain；不删除已有 party |

### 2.4 多用途组织层级（OD-P2）

#### 表结构与约束

| 表 / schema | 关键字段 | 约束 |
|---|---|---|
| `org_hierarchy_def` | id, code, name, purpose, scope_entity, is_default, status(`active\|inactive`), description, audit | `UNIQUE(code)`；同 purpose 至多一个 `is_default=1 AND status='active'`（服务+并发互斥；如 schema_generator 支持 `indexes.condition` 则声明 partial unique 索引并在 SQLite/PG 双侧验证，否则由服务锁+唯一测试保证）；purpose/scope 命中配置矩阵 |
| `org_hierarchy_version` | id, hierarchy_id FK, version_no, effective_from date, effective_to date nullable, status(`draft\|published\|archived`), published_at/by, change_note, adjustment_id nullable | `UNIQUE(hierarchy_id, version_no)`；同日唯一起始 `UNIQUE(hierarchy_id, effective_from)`；同层级 published 版本区间半开 `[from, to)` 不重叠、不悬空；draft 不可被业务读取/授权；archived 为终态不删除 |
| `org_hierarchy_node` | id, hierarchy_id, version_id FK, org_entity, org_id, parent_org_id nullable, tree_order, is_root | `UNIQUE(version_id, org_entity, org_id)`；org_entity 必须等于 def.scope_entity；同版本单父、无环、depth≤10；org 必须存在且 kind/subtype 命中 purpose 允许矩阵 |
| `org_hierarchy_closure` | id, hierarchy_id, version_id FK, ancestor_entity, ancestor_id, descendant_entity, descendant_id, depth | 派生缓存 `UNIQUE(version_id, ancestor_entity, ancestor_id, descendant_entity, descendant_id)`；仅发布事务内全量重建，禁止业务直写；verify 校验与 node 可达性一致 |

区间语义：所有新表统一用半开区间 `[effective_from, effective_to)`；`effective_to NULL` = 长期；版本切换时前一 published 版本的 `effective_to` 设为新版本 `effective_from`（必须 `新.effective_from > 旧.effective_from`；允许未来生效版本与当前版本相邻）。

合法性规则：
- 一 purpose 可有多个层级（如多报表树），`is_default` 仅标记默认；security purpose 的默认层级供 `OrgScopeService`/权限使用；`ORG_HIERARCHY_NOT_PUBLISHED` 不得回退到旧树（由功能开关决定走旧/新，不静默回退）；
- `can_grant_permission=false` 的 purpose 不参与任何权限表/解析（`ORG_PURPOSE_GRANT_FORBIDDEN`）；
- `team` 等 `in_hierarchy=false` 的 kind 不得进入任何层级；
- 层级节点不含跨 scope 混放（scope_entity 决定表来源）。

#### 过渡期权威与切换（单写手）

| 阶段 | 权威 | 新表写入 | 旧表/旧列 | 验证 |
|---|---|---|---|---|
| P2 回填/双读 | 旧 `orgs.parent_id` / `org_unit.parent_id` + 旧 `org_hierarchy` | **只读**（服务写操作返回 `ORG_HIERARCHY_READ_ONLY`）；迁移/回填脚本写初始版本 | 照常 | 双读 parity 作业 + 测试 |
| cutover 某 purpose（先 management 后 security） | 新层级表（版本/节点/闭包） | 唯一写手 `OrgHierarchyService` | `parent_id` 变为兼容投影（同事务由该服务维护）；旧 `org_hierarchy` 冻结（仅重建用于回滚） | cutover 后消费者全部经 service；grep/测试禁止直改旧列 |
| rollback | 关闭目的开关 `ORG_HIERARCHY_SOURCE=legacy`，用旧 `parent_id` 投影重建旧 `org_hierarchy`（管理用途）；security 只依赖 `orgs.parent_id` 投影 | 新表停止写入 | 旧读取恢复可用 | 回滚演练脚本+测试 |

注意：
- 禁止“旧列和新表各自维护”：切换后旧列只能由 `OrgHierarchyService` 从新表投影，不接受业务/CRUD 写入；
- 旧 `org_hierarchy` 表是历史闭包，名字与新 `org_hierarchy_closure` 不同；切换后旧表只读冻结，消费者统一改读 `OrgHierarchyService`，不允许继续新增对旧表的查询；
- `OrgScopeService.expand_subtree` 在 security 切换后委托 `OrgHierarchyService.descendants(hierarchy_code=default_security, ...)`，删除本地第二套递归 CTE；`meta/core/org_scope.py` 的辅助函数仅保留兼容读取并优先调用同一 service/helper。

#### `OrgHierarchyService` 契约

- `list_hierarchies(purpose=None, scope_entity=None)`；
- `get_active_version(hierarchy_code_or_id, as_of=None)`（published 且日期覆盖；无则 `ORG_HIERARCHY_NOT_PUBLISHED`）；
- `get_default_hierarchy(purpose)`（唯一 active is_default；缺失 `ORG_HIERARCHY_DEFAULT_CONFLICT/NOT_FOUND`）；
- `create_draft_version(hierarchy_id, effective_from, copy_from_version=None)`；
- `validate_draft(version_id)`（单根策略/单父/无环/深度≤10/类型矩阵/节点存在）；
- `publish_version(version_id, effective_from=None, change_note=None, adjustment_id=None)`（仅 draft→published、与既有版本区间衔接、不重叠、重建 closure、写审计）；
- `as_of_tree/get_tree(hierarchy_code, as_of=None, root_id=None, depth=None)`；
- `ancestors/descendants(hierarchy_code, org_id, as_of=None, include_self=True)`（优先 closure）；
- `project_legacy_parent(hierarchy_id, org_entity)`（切换后同步旧 `parent_id` 投影，仅内部；禁止外部调用）；
- 读/写均按租户与权限校验；`ORG_HIERARCHY_READ_ONLY` 由受控开关 `ORG_HIERARCHY_WRITE_MODE=readonly|new` 标记。

### 2.5 生效版本与组织调整（OD-P3）

#### 表结构

- `org_adjustment`：`id, adjustment_no, title, effective_date, status(draft|submitted|approved|published|cancelled), reason, scope_entities(org|org_unit|mixed), retry_count, last_error, last_attempt_at, submitted_by/at, approved_by/at, published_by/at, audit`；`UNIQUE(adjustment_no)`；`status='published'` 仅在全部明细应用成功后写入。
- `org_adjustment_item`：`id, adjustment_id FK, item_type(create_org|update_org|deactivate_org|activate_org|move_parent|change_manager|change_subtype|publish_hierarchy), target_entity(org|org_unit), target_id nullable, payload_json, before_json, status(pending|applied|failed|skipped), error_message, applied_at`。
- `org_entity_version`：`id, org_entity, org_id, version_no, effective_from, effective_to, adjustment_id, adjustment_item_id, code, name, org_kind, org_subtype, parent_id, status, manager_ref, attributes_json, created_at`；`UNIQUE(org_entity, org_id, version_no)`；同组织版本区间半开且不重叠；当前表（orgs/org_unit）只保存当前生效快照。

规则：
- `versioned fields`（需调整单）：`code/name/parent_id/status/org_kind/org_subtype/manager_ref`（`manager_ref` 由 `org_role_assignment` 主负责人生成，不接受自由文本；desc/description 等非版本字段普通 CRUD）；
- 状态机：`draft` 可编辑 → `submitted` 锁定 → `approved`（待生效/可取消）→ `published`（已应用）；`cancelled` 终态。`approve` 不直接应用；`publish`/apply 仅在 `effective_date <= as_of` 时进行，否则 `ORG_ADJUSTMENT_NOT_EFFECTIVE`；
- 同单校验：互斥动作、创建后引用、移动后整体树校验、subtype/kind 合法性、legal_entity 引用一致性；
- 生效作业：`OrgAdjustmentService.apply_due_adjustments(as_of=None)` 幂等；每单单事务应用全部明细（含调用 OrgHierarchyService/OrgRoleService/OrgService 的投影更新与版本写入）；任一明细失败 → **整单回滚**，状态保持 `approved`，`retry_count += 1`、记录 `last_error/last_attempt_at`、写审计；重跑幂等；成功才 `published`；
- 开关 `ORG_ADJUSTMENT_ENFORCED=false|true`：P3 初始 false（兼容旧 CRUD），经迁移初始化全部组织 version 1 后，在切换任务中置 true 并封锁 versioned 字段直写；未强制前旧写路径若修改 versioned 字段须记录审计偏差供 reconciliation；
- 回退：已 `published` 不可改历史；通过新建补偿调整单（`compensates_adjustment_id` 记入 reason/payload 或新增字段）生成后续版本；`approved` 未到生效日可直接 `cancelled`；
- `as_of` 查询：组织属性/树/角色均按生效版本取；无版本返回 `ORG_VERSION_NOT_FOUND`。

### 2.6 岗位报告线与组织角色（OD-P4）

#### `position_hierarchy_edge`（`position_hierarchy_edges`）

字段：`id, hierarchy_type_code, position_id, reports_to_position_id, effective_from, effective_to nullable`（有效状态由区间 `[effective_from, effective_to)` 派生，不设冗余 status 状态字段，避免与 support 能力“禁状态机/禁流转”冲突）。
- `hierarchy_type_code` 命中元数据 `position_hierarchy_type` 枚举（主类型为 `position_hierarchy_policy.primary_code`=`reports_to`，其余非主类型可并行）；
- 同 type 同岗位有效区间不重叠且每天至多一个上级；禁 self、禁同 type 环；上级岗位必须存在；
- 从 `position.reports_to_position_id`（既有列）回填 `reports_to` 边：`effective_from = COALESCE(date(position.created_at), '1970-01-01')`，`effective_to=NULL`；verify 逐行核对非空旧列都有对应边；
- `position.reports_to_position_id` 降为兼容投影：`PositionHierarchyService` 单写手维护当前有效 `reports_to` 边，其余路径只读/拦截；直写不得改旧列；
- 员工/任职直属经理：由主岗位的 `reports_to` 边 → 上级岗位当前在职占用者（优先 primary active assignment；无 primary 且唯一 active 则取之；多个 active 无法唯一确定则返回空并记录告警/报告，不按行序乱选）；`assignment.manager_employee_id` 降为无岗位/历史兼容快照，不得被新逻辑用作汇报真源，也不得反向写边；
- 矩阵/虚线不修改组织父树，查 `reports_by_type(position_id, type, as_of)`。

#### `org_role_assignment`（`org_role_assignments`）

字段：`id, org_entity(org|org_unit), org_id, role_code(元数据 org_role_type 枚举), assignee_type(元数据 org_assignee_type 枚举 employee|user), assignee_id, is_primary, effective_from, effective_to nullable, status(active|inactive), audit`。
- 同 `(org_entity, org_id, role_code)` 有效区间不重叠；`is_primary=true` 的角色同组织同天至多一个；负责人角色 `manager` 必填主负责人；
- **canonical 为组织负责人/角色真源**；`orgs.manager_id`（user id）、`org_unit.manager_employee_id`（employee id）降为当前主 manager 的兼容投影，仅 `OrgRoleService` 同事务维护；旧字段只读兼容，不得反推 role 表；
- 与岗位直属经理语义不同：`org_role_assignment(manager)` 是组织负责人（行政/管理角色，可为 user/employee），`position_hierarchy_edge(reports_to)` 是岗位汇报线；两者可不同、不可互写；
- 权限授权本 spec 不新增 `org_role_assignment` 来源；若未来需要角色继承/权限来源另立 spec 扩展 resolver。

### 2.7 成员、权限与边界单一事实（OD-P4）

| 事项 | 约定 |
|---|---|
| HR 成员真源 | `employment`（active）→ `assignment`（active、有效区间、`org_unit_id`、`is_primary`）；兼岗/多岗均来自 assignment |
| org_members 投影 | `source='derived'` 行仅由 `org_membership_projection_service` 生成/更新/删除，带 `source_assignment_id/effective_from/effective_to`；`source='manual'/'exception'` 行为独立真源，可由人工入口维护；derived 行禁止其他服务直写 |
| org_unit→org 映射 | `org_unit.security_org_id` 为过渡期唯一映射；新增共享 helper（如 `meta/core/org_security_mapping.py::security_org_ids_for_org_units`），projection/resolver/检查工具共用；无映射的有效成员在投影/校验时报 `ORG_SECURITY_MAPPING_MISSING`；禁止各模块自写映射 SQL |
| 权限解析 | `permission_grant_resolver.resolve_permission_set_ids` 为唯一授权集合解析入口（四来源）；`OrgScopeService` 负责读过滤/写校验/参照，均读取同一 org 可见范围；`OrgScopeService.expand_subtree` security 切换后委托 `OrgHierarchyService.descendants`；不给 `org_unit` 增加权限表 |
| security 层级 | `OrgScopeService`/`org_scope` 只读 `purpose='security' AND can_grant_permission=true` 的默认层级（purpose 配置校验）；非 security 用途（management/reporting/procurement/establishment）绝不参与授权（`ORG_PURPOSE_GRANT_FORBIDDEN`） |
| 可见范围 | `org_data_permissions`/`org_permission_sets` 不变；只要求其 org 值来自 security 层级有效节点；`as_of` 口径与 `org_members` 生效区间一致（既有行为，不在本 spec 改解析语义） |
| 法人边界 | 本 spec 只做组织域校验：法人引用必须指向 active `org_kind='legal_entity'`；多法人硬隔离/账务隔离不在本 spec，另立 spec |

### 2.8 新对象治理矩阵（OD-P0 起登记）

| 对象 | 性质 | `master_data_profile` | registry `required_first_batch` | UI | generic API / 备注 |
|---|---|---|---|---|---|
| `orgs` / `org_unit` / `org_functions` | 既有主数据 | 已有 | 已有 | 既有 | 仅补字段/校验，不重建 |
| `org_hierarchy_def` | 配置型主数据 | core / organization / masterdata.organization / tenant | 新增 | list/detail | 写接口仅 service 动作（创建草稿/发布/查看树），CRUD 只读或禁用 |
| `org_hierarchy_version` | 内部版本 | 无（`skip_generic_api: true`） | 否 | 只读列表/详情 | 仅 service 写 |
| `org_hierarchy_node` | 内部结构 | 无（`skip_generic_api: true`） | 否 | 只读树视图 | 仅 service/草稿动作写 |
| `org_hierarchy_closure` | 派生缓存 | 无（`skip_generic_api: true`） | 否 | 无 | 禁止业务直写 |
| `org_adjustment` | 事务单据 | 无（可按 BO 配置 UI） | 否 | list/detail + 动作 | CRUD + submit/approve/publish/cancel |
| `org_adjustment_item` | 子表/明细 | 无 | 否 | 内嵌/只读 | 随头维护 |
| `org_entity_version` | 历史版本 | 无（`skip_generic_api: true`） | 否 | 只读历史 tab | 仅调整/层级服务写 |
| `position_hierarchy_edge` | 业务关系 | 无（或后续评审） | 否 | 只读/内嵌 | 仅 PositionHierarchyService 写 |
| `org_role_assignment` | 主数据关系 | core / organization / masterdata.organization / tenant | 新增 | list/detail | OrgRoleService 写；旧 manager 字段投影 |
| 新 schema 涉及 `tenant_id` | 租户表 | — | — | — | 迁移建租户列/索引；跑 tenant_tables 生成器 |

`masterdata_scope.yaml` 的 `required_first_batch` 只在对应切片实施时按上表增量追加新对象 ID 并同步测试，不得一次性预填未实现 schema（避免门禁指向不存在文件）。

### 2.9 视图与生成物单一事实

- `org_legal_entity` / `party_internal` / `org_sales_org` 等视图的谓词只写在 `meta/schemas/*.yaml` 的视图声明中：
  - `org_legal_entity`：`orgs.org_kind='legal_entity'`（P1 切换，同时校验旧 function parity）；
  - `party_internal`：`parties.source='org'` 且对应 org 命中 `org_domain.party_mirror_policy`（视图声明与策略保持一致，lint 校验谓词字段/值来自配置闭集）；
  - `org_sales_org`：仍由 `org_functions(sales)` 派生（sales 是业务职能，不是 subtype），不新增重复字段；
- 修改视图必须改 YAML 声明→生成器重生成 `meta/schemas/generated_schema.sql` 与 `generated_schema_pg.sql`→`sync_schema --check` 校验；**禁止手改 generated 文件**；
- `meta/core/org_function.py::ALL` 继续是职能词表唯一代码真源（YAML `org_functions.yaml` 的 `function_type` 描述引用它、不复制清单）；`org_party_mirror_service.py` 的 `SUBJECT_FUNCTIONS`/`LEGAL_ENTITY_FUNCTION` 本地副本删除，改读 `org_domain.party_mirror_policy` + `org_function` 常量。

### 2.10 权限回归风险与兼容红线（强制门禁）

本 spec **不改变权限语义**：权限表/权限码/`permission_grant_resolver` 四来源/`org_permission_sets`/`org_data_permissions`/`permission_set_dimension_scopes`/`data_permission_rules` 的解析口径不变；`org_unit` 仍不直接授权；`org` 主键与 `org_ids` 不变。但组织域是多套权限读取链路的上游数据源，以下触点存在真实回归风险，必须按“先快照、后切换、逐用户/逐租户 0 差异”执行：

| 风险触点 | 现有读取链路（必须兼容） | 风险 | 强制防护/验收 |
|---|---|---|---|
| 安全层级子树展开 | `OrgScopeService.expand_subtree`（`orgs.parent_id` 递归 CTE，深度<10，租户条件，含自身）；`OrgScopeService._permission_scope_values`（`inherit_children` 决定是否展开，支持 include/exclude）；`permission_dimension_engine` generic 维度子树 | 新层级 `descendants` 若深度、含自身、租户过滤、环处理或异常降级行为不同，会导致可见组织集合变化 | 切换前对全量用户×租户×permission_set 生成 `visible_org_ids` 快照；新旧 0 差异；保留 `inherit_children/include/exclude` 语义；禁止改变 `as_of` 过滤行为（本 spec 权限仍按既有口径，历史 as_of 权限另立 spec）；异常不 fail-open 放宽 |
| 登录/接口权限解析 | `auth_api.py` 直接 join `org_permission_sets` + `org_members` + `user_permission_sets`；`OrgService.get_user_effective_org_ids` → `meta/core/org_scope.effective_org_ids`；`permission_grant_resolver` 四来源 | `org_members` 派生行/日期/映射或 join 行为变化会导致登录 roles/permissions、接口权限集合变化 | 本 spec 不改变 `auth_api` join 语义与 `org_members` 既有生效口径；`org_members` derived 行继续由 projection 服务维护；切换前后对所有用户登录 permissions/roles 做快照 0 差异；保留 manual/exception 行 |
| `org_unit → org` 安全映射 | `org_unit.security_org_id`（`org_unit_security_org_backfill`/membership projection 消费）；`org_membership_projection_service._unmapped_org_units` | 新增共享 helper 若与原投影逻辑不等价、或映射缺失被静默跳过，成员与权限会漏/多 | 共享 helper 先以“与现有投影 SQL 等价”单测锁定；缺映射报 `ORG_SECURITY_MAPPING_MISSING`，不静默成功；全量用户 `org_members` 行对比 0 差异 |
| `org_functions` 与视图候选集 | `visible_org_ids_for_function` / `check_function`（`org_functions`）；`org_legal_entity` 视图（当前谓词 `function_type='legal_entity'`）；`party_internal` 视图（当前 `function_type IN ('legal_entity','management_unit')`） | P1 将谓词切 `org_kind` 或改镜像策略时，若有历史脏数据（function 与 org_type 不一致），候选集变化会改变权限/选择器（收发/寻源/主体关系） | 切换前生成旧视图候选集（`org_legal_entity`/`party_internal`/各 function 查询）快照；迁移先报告并修复冲突（经调整单/评审），切换后候选集 0 差异；过渡期保留 `legal_entity` function 投影行；不改 `org_function.ALL` |
| 组织负责人/经理字段 | `OrgService.is_org_manager`（已移除 is_manager fallback）；`org_members.is_manager`（任务分派 `task_assignee_resolver` 等）；`orgs.manager_id`/`org_unit.manager_employee_id`/`assignment.manager_employee_id` | 若 P4 把负责人切到 `org_role_assignment` 或岗位报告线，旧列值不等价会影响任务分派/审批/展示，甚至权限判定 | 本 spec 不切换任何既有权限/审批/任务分派消费者到新 role/edge；旧字段迁移前后逐行 parity（0 差异）并继续投影维护；`org_members.is_manager` 行为不变；新报告线/角色仅新读接口使用 |
| 权限相关写路径 | `OrgService.get/set_org_permission_sets`、`permission_service`、`org_data_permissions` 维护入口 | 若 `ORG_ADJUSTMENT_ENFORCED` 误拦截权限表写入或组织管理员修改组织时触发调整单失败，会造成权限配置不可用 | 权限表/角色绑定写入不纳入组织调整单；只对 org/org_unit 的 versioned fields 强制；打开开关前先做旧写路径审计与 dry-run，保留关闭回滚开关 |
| 租户与缓存 | `OrgScopeService._VISIBLE_CACHE`（key 含 user/tenant）、`permission_grant_resolver` 缓存、递归 SQL 租户谓词 | 新层级/投影查询漏租户条件或缓存未失效 → 跨租户泄露/旧权限残留 | 新表/闭包/服务全部带 `tenant_id` 与租户守卫；缓存 key 含 tenant；新增跨租户隔离测试与切换后缓存失效测试 |
| 账务/维度权限 | `permission_dimension_engine` 通用维度（`dimension_object_mapping` 声明 org 父字段）、`data_scope_resolver`/`query_service` 数据范围 | 若改了 `orgs.parent_id` 投影但未同步维度配置，org 维度数据权限过滤会失效 | 本 spec 不修改 `dimension_object_mapping`/dimension scope 配置；切换 security 层级后保持 `orgs.parent_id` 投影与旧树一致；查询/数据权限测试回归 |

**强制切换前权限快照门禁（P2/P4 必过）**：
1. 快照内容：全量租户 × 全量用户/角色 × 现有权限集配置下的 `permission_grant_resolver.resolve_permission_set_ids_by_source`、`OrgScopeService.visible_org_ids`、`auth_api` 登录 roles/permissions、典型数据范围查询结果（按既有测试 fixture + 生产导出样本）；
2. 对比标准：切换前后集合逐项 **0 差异**；任何差异必须列明原因并经评审；有差异即阻断切换；
3. 性能保护：子树查询沿用索引/闭包，租户与深度上限保持；切换后至少跑一轮全量权限解析耗时不可显著劣化；
4. 回滚：`ORG_HIERARCHY_SOURCE=legacy`/`ORG_ADJUSTMENT_ENFORCED=false` 只切回读/写入口，不回滚数据；切换后不删除新表/旧表，确保可回退。

本 spec 明确**不做**：不改变权限码、不改变 `permission_grant_resolver` 来源顺序与并集语义、不改变 `org_members`/`org_data_permissions` 生效口径、不把 `org_role_assignment`/`position_hierarchy_edge` 自动接入授权、不新增“多部门权限并集”、不修改 `dimension_object_mapping` 与 `permission_set_dimension_scopes` 结构。

### 2.11 元数据模型驱动契约（Schema-first / Capabilities / Enum / UI / Actions）

**原则**：组织域新对象与字段的**结构、枚举、状态机、动作、权限码、UI 视图、能力类型**一律以 `meta/schemas/*.yaml` 元数据为唯一程序可读真源；`org_domain.yaml` 只是**行为策略配置**，不是 schema 的替代；服务/API/前端/测试都消费元数据，不各自写死组织类型、状态流转或页面。

#### 2.11.1 元数据优先交付顺序（每个切片强制）

```text
1) 先改/新增 meta/schemas/*.yaml（字段/枚举引用/约束/索引/关系/actions/transitions/states/
   ui_view_config/master_data_profile/aspects/deletion_policy/skip_generic_api/auto_crud）
2) 枚举 seed（enum_type/enum_type_values，迁移脚本按既有 v475 模式）
3) 元数据门禁：parse_meta_object 加载通过 → declaration_gate / lint_metamodel /
   bo_capabilities 约束（gen_capability_matrix --check）/ validate_ui_view_config /
   schema lint / masterdata_registry
4) 由 schema_generator/sync_schema 生成 DDL 与快照；存量库变更写迁移（仅数据/回填/必要 ALTER，
   DDL 必须与 schema 生成结果语义一致并由 sync_schema --check 验证无漂移）
5) 再写领域服务/action handler/API；服务只做元数据无法表达的业务编排与跨表不变量
6) UI 只消费 ui_view_config/actions/value_help/enum_type，不硬编码下拉选项/状态按钮/页面
```

- 新表字段一律先在 YAML 声明再生成，禁止只在迁移 SQL/服务常量里定义“影子字段”；
- 生成物（`generated_schema.sql`/`_pg.sql`/`tenant_tables_generated.py`/`bo_capability_matrix.yaml`/`uid_type_codes.yaml`/schema snapshot）只由工具生成，禁止手改；
- `bo_capabilities.yaml` 现有类型已覆盖本 spec（`master_data`、`business_config`、`business_document`、`business_document_line`、`support`、`transaction`/`fact`），不新增类型；新对象分类与状态必须满足其 `constraints`：
  - `master_data`：状态值只允许 `active/inactive`（停用不删除）；
  - `transaction/fact`：禁 transition，generic CRUD 只读，仅追加；
  - `support`：禁状态机/流转，内部 generic CRUD；
  - `business_config`：状态流只允许 `draft → published → archived`，且必须投递状态事件；
  - `business_document`（document_header）：必须有 `document.state_field` + `transitions`/状态动作声明，rules_require_document；`business_document_line`：禁 transitions 与 action runtime，随头管理。

#### 2.11.2 枚举注册与引用（替代散落词表）

- 所需元数据枚举类型（迁移 seed 到 `enum_types`，含 code/name/排序/启停）：
  `org_kind`（legal_entity/operating_unit/team）；`org_subtype`（company/division/department/business_unit/other/team 等，按 kind 的合法矩阵由 `org_domain.yaml` 策略约束）；`org_hierarchy_purpose`（security/management/reporting/procurement/establishment）；`position_hierarchy_type`（reports_to/matrix/project，reports_to 为主类型）；`org_role_type`（manager 等）；`org_assignee_type`（employee/user）；`org_adjustment_status`、`org_hierarchy_def_status`、`org_hierarchy_version_status`、`org_role_assignment_status`、`org_adjustment_item_result`；以及 `org_function_type`（收拢现有 `org_function.py::ALL` 与枚举注册表的漂移，见下）。
- 字段声明必须使用元数据枚举引用（按平台既有写法：`ui: {widget: select, enum_type: <code>}`、`semantics.enum_type_ref: <code>`、`value_help: {source: {type: enum, enum_type_id: <code>}, behavior: {validation: true, binding_strength: strict}}`）；不允许前端/服务/配置各自维护带 label 的第二份选项表。
- `org_domain.py` 的枚举闭集校验从**元数据枚举提供者**（`enum_type` 注册表/枚举解析服务，测试用同一 seed 真源）读取 code 集合；`org_domain.yaml` 中所有 kind/subtype/purpose/role/position type 引用必须能在元数据枚举中找到，否则 `ORG_DOMAIN_CONFIG_INVALID`；配置不再写 label/中文名。
- `org_function_type`：OD-P0 注册元数据枚举并 seed，`meta/schemas/org_functions.yaml.function_type` 改为枚举引用 + strict value_help；`meta/core/org_function.py::ALL` 保留为兼容常量但必须与元数据枚举值集合相等（启动/lint/测试断言，任一漂移失败），后续再评估由枚举提供者动态派生（不在本 spec 破坏现有调用方）。
- 状态枚举与 `bo_capabilities` 约束对齐：`org_hierarchy_def_status=[active,inactive]`；`org_hierarchy_version_status=[draft,published,archived]`；`org_adjustment_status=[draft,submitted,approved,published,cancelled]`；`org_role_assignment_status=[active,inactive]`；`position_hierarchy_edge` 无状态字段；`org_entity_version` 无状态机。

#### 2.11.3 新对象元数据声明矩阵

| 对象（schema id） | semantics.category → 能力类型 | 状态/流转/动作（YAML 声明） | profile / registry | UI / generic API / 写入口 | 删除/审计/租户 |
|---|---|---|---|---|---|
| `orgs`（补字段） | core_entity → master_data（既有） | 既有状态；`org_kind/org_subtype` 枚举引用；`org_type` 声明只读兼容投影 | 既有 | 既有表单自动显示枚举下拉；写路径仅 OrgService/分类服务；直写拦截 | 既有 audit_aspect/tenant |
| `org_functions`（补枚举） | 既有 master_data | `function_type` 枚举引用 strict value help | 既有 | 既有 | 既有 |
| `org_hierarchy_def` | master_data → master_data | `status` 枚举 active/inactive；声明 `activate/deactivate` actions（如状态机开启）；`actions` 声明创建草稿/发布入口（路由服务），禁止通用写关键字段 | profile `{kind: core, domain: organization, owner: masterdata.organization, sharing: tenant, change_fields: [code,name,purpose,scope_entity,is_default,status]}`；registry required | `ui_view_config` list/detail/表单枚举；`auto_crud: false` 或等价 metadata 写限制；`skip_generic_api` 按动作白名单配置 | `deletion_policy` 停用不删除；audit_aspect；tenant |
| `org_hierarchy_version` | business_config → config | `status` draft/published/archived；transitions `publish: draft→published`、`archive: published→archived`；必须声明状态事件/effect（满足 required_effects:[event]）；动作 `publish/archive` 权限码登记 | 无 profile/registry；内部版本 | 只读列表/详情或 skip_auto_menu；`skip_generic_api: true`，读/动作经 service 暴露 | 不物理删除（归档）；audit_aspect；tenant |
| `org_hierarchy_node` | auxiliary → support | 无状态机/transition/actions | 无 profile/registry | `skip_generic_api: true`；树视图/读动作由 metadata action/service 提供 | 随草稿版本清理；audit/tenant |
| `org_hierarchy_closure` | auxiliary → support | 无状态机/transition/actions | 无 profile/registry | `skip_generic_api: true`；无 UI 入口 | 仅发布事务重建；tenant（不暴露写接口） |
| `org_adjustment` | business_document → document_header | 必须声明 `document.state_field: status`、`states` 与 `transitions`：`submit(draft→submitted)`、`approve(submitted→approved)`、`publish(approved→published)`、`cancel(draft/submitted/approved→cancelled)`（可选 `return(submitted→draft)`）；每个 transition 绑定 action 名/权限码/guard（§2.5 校验在此声明）；`actions`/`ui_actions` 由元数据驱动 | 无 master_data profile；事务单据 | `ui_view_config` list/detail + actions；API 动作由 action runtime 路由服务；状态更新必须走共享状态引擎（`apply_state` 类），禁止服务手写 `UPDATE status` | 生效后禁删/仅取消未生效；audit_aspect；tenant；`document` 六件套声明完整 |
| `org_adjustment_item` | business_document_line → document_line | 禁 transitions/action runtime；字段 `status` 的枚举（pending/applied/failed/skipped）仅作为结果数据字段（无状态机/无独立流转），由服务随头事务写 | 无 profile | `parent_object: org_adjustment`；内嵌只读；`skip_generic_api: true` | 随头；audit/tenant |
| `org_entity_version` | 交易/追加事实（`transactional` 或别名 `fact`）→ transaction | 无 transition/状态机；仅追加 | 无 profile | `skip_generic_api: true`（只读历史由 action/详情 tab 暴露） | 禁止更新/删除（append-only）；audit/tenant |
| `position_hierarchy_edge` | relationship → support | 无状态字段/状态机/transition/action；有效区间表达生效 | 无 profile | `skip_generic_api: true`；查/写经 PositionHierarchyService action；`ui` 只读查询配置 | 历史边保留只追加/结束区间；audit/tenant |
| `org_role_assignment` | master_data → master_data | 声明状态枚举 active/inactive；如启用状态机仅允许 active/inactive 之间 activate/deactivate actions；`assign/replace` 等动作经 service action 声明并挂权限码 | profile `{kind: core, domain: organization, owner: masterdata.organization, sharing: tenant, change_fields: [org_entity,org_id,role_code,assignee_type,assignee_id,is_primary,effective_from,effective_to,status]}`；registry required | `ui_view_config` list/detail；写入口由 actions/service 限制，`auto_crud: false` 或字段只读声明 | 停用不删除；audit_aspect；tenant |

#### 2.11.4 字段/视图/关系/校验元数据要求

- 所有新字段必须在 YAML 声明类型、`required`、默认值、`enum_type`/`enum_values`、索引/FK 关系、`readonly`（对派生投影字段：`orgs.org_type`、`employees.org_id`、`position.reports_to_position_id`、`orgs.manager_id`、`org_unit.manager_employee_id`、`assignment.manager_employee_id` 等必须显式声明为只读/兼容投影并附描述；服务写入口单独放行）；不得只靠 prose 约定“只读”。
- 状态字段、动作、权限码：`actions`/`transitions`/`states`/`document`/`ui_actions` 元数据声明完整；`declaration_gate`/`lint_metamodel` 必须通过；服务侧仅实现 guard/handler，不新增硬编码状态流转表；API 动作权限由 action 元数据的 permission 配置驱动（`org_adjustment:*`、`org_hierarchy:*`、`org_role:*` 等）。
- `ui_view_config`：所有有界面对象必须提供有效 list/detail（如适用 form），枚举列/表单控件由 `enum_type` 自动生成；树/历史 `as_of` 查询作为声明式只读 action/视图配置（复用现有通用组件；如需新组件，走平台 metadata widget 通用能力，不在对象页写死硬编码枚举/状态按钮）。`validate_ui_view_config` 必须通过。
- 删除策略：`master_data` 类（`org_hierarchy_def`/`org_role_assignment`）采用停用不删除；`org_hierarchy_version` 归档；`org_adjustment` 未生效可取消、已生效不删除；`org_entity_version`、`org_hierarchy_closure` 只追加/派生不开放删除；`position_hierarchy_edge` 用 `effective_to` 结束而非删除；每个 schema 显式写 `deletion_policy`，与平台默认规则一致。
- 审计/租户/aspect：新 schema 全部声明 `aspects: [audit_aspect]`（或既有等价 audit 配置）与租户策略，由生成器注入列/表；不得在迁移里手写与 YAML aspects 冲突的审计列。
- 数据质量：对 `org_hierarchy_def`/`org_role_assignment` 等登记对象在 `meta/quality/rules/` 声明必要 `required/unique` 规则（如 code 唯一、role 主负责人唯一由服务/DQ 协同）；新增 schema 在 `master_data_scope.yaml.required_first_batch` 按切片增量加入并同步测试。
- 关系声明：`org_adjustment_item.adjustment_id → org_adjustment`、`org_hierarchy_version.hierarchy_id → org_hierarchy_def`、`org_hierarchy_node.version_id → org_hierarchy_version`、`org_role_assignment.org_id → orgs/org_unit`、`position_hierarchy_edge.position_id/reports_to_position_id → positions` 等必须在 YAML relations/FK 与索引声明，生成器负责 DDL；迁移 verify 校验关系一致。

#### 2.11.5 元数据守卫测试

新增 `meta/tests/test_org_domain_metadata.py`，至少覆盖：
- 新 schema 均能被 `parse_meta_object` 解析；`semantics.category` 均命中 `bo_capabilities.yaml` 且所有约束通过（含 status 闭集、business_config 发布流、document_header 六件套/transitions、document_line 禁流转、transaction/support 禁状态机）；
- 枚举 seed 与 `org_domain.yaml` 策略 code 双向一致（无孤儿/缺失）；`org_function.py::ALL` 与 `org_function_type` 枚举 0 差异；
- 字段 `ui.enum_type`/`value_help`/`semantics.enum_type_ref` 引用存在；投影字段声明只读；必填/唯一/索引/FK 声明齐全；
- `ui_view_config` 合法且无硬编码枚举/状态按钮扫描命中；`actions`/`transitions` permission 码登记；
- `master_data_profile` 均满足 `change_fields` 非空、profile 词表合法、`required_first_batch` 对应 schema 存在；新 schema 的 DDL/tenant/uid/capability matrix 生成物与 YAML 一致；无手写生成物。

---

## 3. 任务切片

### OD-P0：配置、加载器与单一口径基线（无 DDL）

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P0-1 | 新增 `meta/config/org_domain.yaml`（按 §2.1 **policy-only**：kind 策略/subtype 矩阵/purpose 矩阵/position/role/镜像策略/双向 legacy 映射；不写 label/完整值清单） | 配置加载通过；非法（缺键/孤儿 code/职能码混入 subtype/矩阵冲突）单测被拒 |
| OD-P0-2 | 元数据枚举 seed：按既有 `v475__hcm_core_enums.py` 模式注册 `org_kind/org_subtype/org_hierarchy_purpose/position_hierarchy_type/org_role_type/org_function_type` 及状态枚举；字段引用 `ui.enum_type`/`value_help`/`semantics.enum_type_ref` 规则形成模板 | 枚举注册表 seed 幂等；枚举值与配置策略双向一致；无第二份 label 表 |
| OD-P0-3 | 新增 `meta/core/org_domain.py`（校验 + 查表 + `validate_org_classification` + position/role/mirror policy）；枚举 code 校验从元数据枚举提供者读取；错误码登记 | 单测覆盖全部错误码；配置引用与枚举 0 漂移；`org_function.ALL` 与 `org_function_type` 枚举一致（漂移即失败） |
| OD-P0-4 | lint/元数据工具（`python -m meta.tools.org_domain --check` 并入 lint_metamodel/declaration_gate）校验策略/枚举/schema 引用与代码无第二份词表；纳入门禁（含 `gen_capability_matrix --check`） | `--check` 通过；注入违规 fixture 能报具体键；已有 74 主数据对象门禁不倒退 |
| OD-P0-5 | 盘点/登记 SSOT 写手：`OrgClassificationService` 接口骨架（无 DDL）、共享映射 helper 设计、`org_party_mirror_service` 策略读取改造（默认行为保持现状） | 既有镜像/职能/权限测试全绿；新增策略解析测试 |

### OD-P1：组织分型、法人/雇佣投影与视图切换

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P1-1 | `org.yaml` 新增 `org_kind/org_subtype`（枚举引用 + strict value_help + 索引 + UI 下拉自动生成）、`org_type` 声明只读兼容投影；`org_unit.yaml` 校验 HCM 子类型（受 org_domain 约束）；更新 `org_functions.yaml.function_type` 枚举引用 | schema/元数据/UI/declaration 门禁通过；投影字段声明只读 |
| OD-P1-2 | 迁移：加列、按配置回填、冲突报告、verify/rollback；初始化 legal_entity 投影 parity | 幂等；verify 逐行不变量（无 NULL、kind/subtype 合法、冲突清单为空或评审；parity 0 差异） |
| OD-P1-3 | `OrgClassificationService`/`OrgService` 单写手改造；守卫拦截 CRUD 直写分类/org_type；`OrgFunctionService` legal_entity 委托分类服务 | 新写入 kind/subtype/org_type 一致；直写被拒；旧 API 兼容 |
| OD-P1-4 | `org_legal_entity` 视图声明改为 kind 谓词；`party_internal` 视图声明按 `party_mirror_policy`；重生成 SQLite/PG DDL；`OrgPartyMirrorService` 去本地常量；**保留 `legal_entity` 函数投影并生成视图/函数候选集快照** | 生成物一致；`org_legal_entity`/`party_internal`/`visible_org_ids_for_function` 切前切后候选集 0 差异；镜像幂等/不删除；回归通过 |
| OD-P1-5 | 法人/雇佣投影：`employees.org_id` 明确为主雇佣兼容投影，增加与 `employment.legal_entity_id` parity 校验/报告；`org_unit.legal_entity_id` 校验 kind | 多雇佣/单雇佣/冲突测试通过；写入拦截；现网样本 parity 报告 0 意外差异 |

### OD-P2：多用途组织层级（先只读回填/双读，后按 purpose 切换）

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P2-1 | 按 §2.11 先声明 schema：`org_hierarchy_def`(master_data/active-inactive/profile/UI)、`org_hierarchy_version`(business_config/draft-published-archived/transitions+event/只读动作)、`org_hierarchy_node/closure`(auxiliary-support/skip_generic_api)；再写 migration（is_default 唯一、租户列、FK、审计），schema 生成 DDL 与迁移语义一致 | 生成 DDL/租户/UID/capability matrix 检查通过；迁移幂等 verify/rollback；状态流转/事件元数据通过 declaration_gate |
| OD-P2-2 | `OrgHierarchyService`（§2.4 契约 + 只读模式 `ORG_HIERARCHY_READ_ONLY` 守卫 + 默认层级唯一约束） | 单测覆盖全部错误码/区间/发布/闭包一致 |
| OD-P2-3 | 回填 `security_default`（orgs.parent_id）与 `hcm_management`（org_unit.parent_id + 旧 org_hierarchy）；双读 parity 报告 | 样本+全量祖先/深度一致；差异为空或已评审；新表写入拒绝 |
| OD-P2-4 | 切换 management purpose：新表唯一写手；`org_unit.parent_id` 投影同步；旧 `org_hierarchy` 冻结；读 consumer 迁移 facade；回滚重建旧闭包 CLI | parity 测试；grep/测试无旧表新查询；回滚演练通过 |
| OD-P2-5 | 切换 security purpose：先执行 §2.10 全量权限快照（resolver/OrgScopeService/登录/data scope）并 0 差异；再让 `OrgScopeService.expand_subtree`/`meta/core/org_scope.py` 委托 security 默认层级；旧 `orgs.parent_id` 投影；回滚开关 | 权限快照 0 差异；权限回归矩阵全通过；`inherit_children/include/exclude` 语义不变；无重复递归 SQL |
| OD-P2-6 | BO/API/UI：按元数据 `ui_view_config`/`actions`/`ui_actions` 暴露层级定义/版本/节点只读界面与动作（创建草稿/校验/发布/归档/查看树），不写死前端枚举/状态按钮 | 通用 BO 入口、权限/租户隔离、`validate_ui_view_config` 通过、UI 无占位符/硬编码选项 |

### OD-P3：生效版本与组织调整

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P3-1 | 按 §2.11 先声明 schema：`org_adjustment`(business_document/document.state_field/transitions/actions/ui_actions/permission 码)、`org_adjustment_item`(business_document_line/parent/禁流转)、`org_entity_version`(fact/append-only/readonly)；再写 migration（retry/last_error、区间校验） | declaration_gate/capability/UI/DDL 生成检查通过；迁移幂等 verify/rollback；状态流转不在服务硬编码 |
| OD-P3-2 | `OrgAdjustmentService`：生命周期、同单校验、权限码、补偿调整、`as_of` 查询 | 状态机/互斥/错误码/权限测试通过 |
| OD-P3-3 | 初始化全部 org/org_unit version 1；生效作业 `apply_due_adjustments`（整单事务、失败保持 approved + retry 字段、幂等）；生效字段清单守卫 | 未来/当日/失败回滚/重跑/并发幂等测试通过 |
| OD-P3-4 | 打开 `ORG_ADJUSTMENT_ENFORCED` 前审计旧 CRUD 写入；切换 versioned 字段唯一入口；剩余旁路清零 | 直写 versioned 字段被拒；reconciliation 无差异 |
| OD-P3-5 | 调整单驱动层级发布/组织结构调整；下层 `orgs.org_*`/`org_unit` 投影与版本同步 | 端到端：草稿→审批→未来生效→as_of 历史/树查询通过 |

### OD-P4：岗位报告线、组织角色、权限收口与 Party 收口

| 任务 | 内容 | 验收 |
|---|---|---|
| OD-P4-1 | 按 §2.11 先声明 schema：`position_hierarchy_edge`(relationship/support、无状态机、skip_generic_api)、`org_role_assignment`(master_data/active-inactive/actions/profile/UI)；再写 migration；回填 `position.reports_to_position_id` 与 `orgs.manager_id`/`org_unit.manager_employee_id` | 元数据门禁通过；全量回填 verify；单父/无环/主负责人唯一；旧列只读投影 parity |
| OD-P4-2 | `PositionHierarchyService` & `OrgRoleService`（单写手 + 兼容投影）；直属经理推导与旧快照规则；矩阵链查询 | 直属/矩阵/多岗/主岗/无岗位/多占用冲突测试通过；HCM 回归通过 |
| OD-P4-3 | 成员/权限收口：共享 security mapping helper 落地；`org_scope`/`org_scope_service` 去重复递归；仅 security purpose 授权；`ORG_SECURITY_MAPPING_MISSING` 报告；**不改 `auth_api` join、不改 resolver 并集/来源顺序、不改生效/`as_of` 口径、不改 `org_members.is_manager`** | 权限快照 0 差异；投影/缺映射测试；grep 无新重复 SQL；org_unit 无权限表 |
| OD-P4-4 | Party 镜像最终收口：`party_internal` 与镜像服务策略一致；legal_entity 函数投影退役评估；`org_legal_entity` 视图只读 kind；记录旧负责人/经理字段逐行 parity | 视图候选集 0 差异；镜像/回归测试；无重复 party/删除；任务分派/审批消费者未受影响 |
| OD-P4-5 | 可选评估（不强制实施）：`org`/`org_unit` 是否物理收敛为“组织基础表 + 类型扩展”；评估报告与迁移方案见 `research-org-unit-consolidation-assessment-2026-12-19.md`，结论当前不合表、未来另立 spec 实施 | 报告已交付；本 spec 不合表 |

推进顺序：**P0 → P1 → P2 回填双读 → P2 分 purpose 切换 → P3 → P4**；P2 切换完成前不开放调整单修改父级/发布层级；P3 强制开关打开前必须完成 P2 security/management 双读通过。

---

## 4. 迁移、兼容与回滚

| 切片 | 迁移内容 | 回滚策略 |
|---|---|---|
| P0 | 无 DDL/数据 | 回退配置/代码；无状态 |
| P1 | `orgs` 加 2 列+回填；视图声明切换+生成物重生成；投影字段校验 | 回滚前 verify 分类/视图候选；旧 `org_type` 仍保留列值；恢复旧视图声明并重生成；函数投影保留 |
| P2 | 新建 4 表+回填+双读；切换时旧列投影/旧表冻结 | 切换前：关开关删除/清空新表，旧路径不变；切换后：切回 legacy，用投影 `parent_id` 重建旧 `org_hierarchy`（仓储/脚本），旧表只读保留；新表保留不删数据 |
| P3 | 新建 3 表 + 初始化 version 1；调整单数据 | 关闭 `ORG_ADJUSTMENT_ENFORCED`；移除新表与版本数据；当前表保留迁移前备份；未生效 approved 单先取消/归档 |
| P4 | 新建 2 表+回填；旧 manager/reports/manager_employee_id 投影切换 | 保留旧列值；服务回退读旧列；新表停用/保留；恢复旧写入入口（P3 开关兼容窗口） |

通用：
- 迁移文件遵循平台 `MIGRATION_NAME/migrate_conn/migrate_pg/verify_conn/rollback`，版本号实施时取最新+1；
- `verify` 校验业务不变量而非只数行数：全量非空/闭包一致性/单父无环/区间不重叠/parity 0 差异/视图候选集一致性；
- 执行后直接查 DB/Read/测试确认副作用（L5），不只信 exit 0；
- 所有回填规则来自 `org_domain.yaml`，验证/迁移/测试共用同一加载器；
- 不修改 `layering_baseline.json` / `tenant_raw_sql_baseline.json`；不手改 generated SQL；视图/DDL 由 schema YAML 生成。

---

## 5. 测试与门禁

### 5.1 新增测试

| 测试文件（建议） | 覆盖 |
|---|---|
| `meta/tests/test_org_domain_config.py` | 配置加载/闭集/矩阵/role types/镜像策略/双向映射/无第二份词表扫描；策略 code 与元数据枚举双向一致 |
| `meta/tests/test_org_domain_metadata.py` | §2.11 元数据驱动门禁：新 schema 可 parse、semantics.category 命中 bo_capabilities 且状态/流转/事件/文档约束通过、枚举引用与 value_help 有效、投影字段只读、ui_view_config/actions/permissions、profile/registry/DQ、生成物与 YAML 一致、无手写生成物、`org_function.ALL`↔`org_function_type` 0 漂移 |
| `meta/tests/test_org_domain_typing.py` | kind/subtype 回填、冲突报告、verify/rollback、org_type 投影、legal_entity 函数 parity、统一写手/直写拦截 |
| `meta/tests/test_org_domain_legal_entity.py` | org_legal_entity 视图、employment.legal_entity_id vs employees.org_id 投影、多雇佣、org_unit.legal_entity_id、party 镜像策略/视图 |
| `meta/tests/service/org/test_org_hierarchy_service.py` | def/version/node/closure、is_default 唯一、区间半开/不重叠、草稿/发布、as_of、只读模式、切换投影、回滚重建、旧树双读 parity |
| `meta/tests/service/org/test_org_adjustment.py` | 状态机、同单校验、生效作业整单事务、失败保持 approved+retry、幂等、补偿、versioned 字段唯一入口、as_of 历史 |
| `meta/tests/service/hcm/test_position_hierarchy.py` | 边回填、reports_to/matrix/project、单父无环、直属经理推导、旧列投影、无岗位兼容快照 |
| `meta/tests/service/org/test_org_role_assignment.py` | 角色闭集、主负责人唯一、区间不重叠、旧 manager 字段投影、与直属经理语义隔离 |
| `meta/tests/test_org_domain_permissions.py` | security purpose 约束、默认层级、非 security 拒绝、org_unit 不授权、共享 mapping helper、缺映射、resolver/OrgScopeService 回归、无重复递归 SQL 扫描 |
| `meta/tests/test_org_domain_permission_regression.py` | §2.10 权限快照：全量 fixture 用户×租户下 resolver 四来源/`OrgScopeService.visible_org_ids`/登录 roles+permissions/data scope 切换前后 0 差异；`inherit_children/include/exclude`、`auth_api` join、`org_members.is_manager`、旧 manager 字段 parity、跨租户隔离、缓存失效 |
| `meta/tests/test_org_domain_ssot_guards.py` | 直写旧列/分类字段被拒、derived org_members 不可手改、视图生成物一致、registry/UI 配置符合 §2.8 |

测试规范：`unittest.TestCase`；raw SQL 测试首行 `# ALLOW_RAW_SQL: ...`；只通过 `python D:/filework/test.py --root D:/filework/after-sales-worktree --file <path>`；既有必跑回归：`test_masterdata_enterprise_*`、HCM 主数据/权限投影/任职/组织相关、权限 resolver/org_scope/org_member/org_function/org_party 镜像测试。

### 5.2 验收矩阵（DoD）

| ID | 验收标准 | 证据 |
|---|---|---|
| AC-OD-1 | `enum_type` 元数据枚举是组织域值/label 唯一真源；`org_domain.yaml` 仅策略矩阵且 code 与枚举双向一致；`org_function.ALL` 与 `org_function_type` 枚举 0 漂移；无第二份硬编码/复制清单/前端选项表 | 单测 + lint/扫描 |
| AC-OD-2 | `orgs` 全量合法 kind/subtype；冲突清单为空/评审；`org_type` 仅派生投影且直写被拦截；subtype 不含业务职能码 | 迁移 verify + 守卫测试 |
| AC-OD-3 | legal_entity 唯一真源=kind；org_legal_entity 视图由 kind 生成；party_internal/镜像策略一致；视图均从 YAML 声明生成 | 生成校验 + 视图/镜像测试 |
| AC-OD-4 | 人员法人雇主唯一真源=employment.legal_entity_id；employees.org_id 投影 parity；org_unit.legal_entity_id 校验 kind | 投影/冲突测试 |
| AC-OD-5 | 层级表结构/索引/唯一约束齐备；半开区间/默认层级/版本状态正确；草稿不可见、发布不重叠、as_of 可查、闭包与节点一致 | 层级服务测试 |
| AC-OD-6 | P2 无双写：回填阶段新表只读、切换后唯一写手 OrgHierarchyService、旧列为投影、旧 org_hierarchy 冻结；回滚重建演练通过 | 守卫/切换/回滚测试 + grep 扫描 |
| AC-OD-7 | 调整单状态机/同单校验/整单事务/失败保持 approved+retry/幂等/补偿/as_of 历史/versioned 字段唯一入口全部正确 | 调整服务测试 |
| AC-OD-8 | 岗位报告线 canonical=edge；position.reports_to_position_id 投影；直属经理推导确定且冲突不静默；矩阵不改组织树 | 岗位测试 |
| AC-OD-9 | 组织负责人 canonical=org_role_assignment；旧 manager 字段投影；与岗位直属经理互不污染 | 角色测试 |
| AC-OD-10 | HR 成员真源=assignment；derived org_members 唯一写手；manual/exception 独立；映射只经共享 helper；缺映射明确报错 | 成员/权限测试 |
| AC-OD-11 | 仅 security purpose 且 can_grant_permission=true 的默认层级参与权限；非 security 报 `ORG_PURPOSE_GRANT_FORBIDDEN`；org_unit 无权限表；无重复递归路径 | 权限回归 + 扫描 |
| AC-OD-12 | Party 镜像策略单源；默认只镜像法人/business_unit/management_unit；不删除 party；party_internal 与策略一致 | 镜像/视图测试 |
| AC-OD-13 | 新对象治理矩阵落地：profile/registry/UI/generic API 与 §2.8 一致；新 schema 全部门禁通过 | registry/lint/UI 输出 |
| AC-OD-14 | 不修改 layering/tenant_raw_sql baseline；无新增 raw SQL 违规；视图/SQL 均为声明生成，无手改 generated 文件 | git diff + 门禁 |
| AC-OD-15 | 新增测试与既有回归全绿；无新增慢文件告警 | `test.py` 输出 |
| AC-OD-16 | `docs/specs/INDEX.md` 由 `docs/specs` 生成器重生成；本 spec 状态/变更记录同步 | git diff |
| AC-OD-17 | 本 spec 不实施 org/org_unit 物理合表与财务 ledger/税务/多公司账务；OD-P4-5 仅评估报告 | 范围核对 |
| AC-OD-18 | 权限语义零变更：P2 security 切换/P4 收口前后，全量快照（resolver 四来源、OrgScopeService 可见集、登录 roles/permissions、典型 data scope）0 差异；`inherit_children/include/exclude`、租户隔离、缓存失效通过 | §2.10 快照报告 + `test_org_domain_permission_regression.py` |
| AC-OD-19 | 权限表/权限码/来源顺序/生效口径/`auth_api` join/`org_members.is_manager`/`dimension_object_mapping` 未被修改；权限相关写入不被组织调整单误拦截 | git diff + 回归 + 代码扫描 |
| AC-OD-20 | `org_legal_entity`/`party_internal` 视图与 `org_functions` 相关候选集在切换前后 0 差异；`legal_entity` 函数投影在切换前保持有效；旧负责人/经理字段逐行 parity | 候选集快照 + parity 报告 |
| AC-OD-21 | 新对象元数据声明完整：category/bo_capabilities 约束（master_data active/inactive、business_config draft→published→archived+event、document_header document+transitions/actions、document_line 禁流转、transaction/support 禁流转）、枚举引用 strict value_help、投影字段只读、profile/change_fields/registry、ui_view_config/actions/permissions、deletion_policy/aspects/tenant/FK/index 齐全；`gen_capability_matrix --check` 通过 | `test_org_domain_metadata.py` + lint/declaration/UI 输出 |
| AC-OD-22 | Schema-first 流程成立：新对象/字段先有 YAML 再生成 DDL/快照；迁移 DDL 与生成 schema 语义一致且 `sync_schema --check` 无漂移；无手改 generated 文件；UI 全部由元数据驱动，无硬编码枚举/状态按钮/页面 | 生成物 diff + 测试/扫描 |

---

## 6. 开放决策 / 非目标

### 6.1 开放决策

| ID | 问题 | 默认建议 |
|---|---|---|
| D-OD1 | 旧 `org_type` 中 company 无 legal_entity function 的行映射 operating_unit/company 还是 other？ | 按 `legacy_org_type_map` 默认 company；迁移冲突报告列出评审；`compat_org_type_by_subtype` 保证有损映射可回写 |
| D-OD2 | `org_unit` 是否也加 `org_kind`？ | 不加；实体类固定 `hcm_org`，scope_entity 区分；物理收敛见 OD-P4-5 |
| D-OD3 | 组织调整是否接现有审批引擎？ | 可复用现有审批；最小落地为状态动作+权限码，审批接入单列后续任务，不改状态机边界 |
| D-OD4 | 组织负责人是否纳入权限来源？ | 本 spec 不纳入；`org_role_assignment` 先做事实真源，权限扩展另立 spec |
| D-OD5 | `party_mirror_policy` 是否扩展到 department/team/其他 subtype？ | 默认否（`never_mirror_subtypes: [department, team]`）；评审变更走配置+视图重新生成 |
| D-OD6 | `org_functions.legal_entity` 投影何时删除？ | 至少过一个稳定版本、所有视图/消费者切 kind 后评估；本 spec 不删除 |
| D-OD7 | `position.reports_to_position_id`/旧 manager 列何时删除？ | 先只读投影 + 回滚窗口，至少一版本后再评估删除；本 spec 不删列 |
| D-OD8 | `ORG_HIERARCHY_SOURCE`/`ORG_ADJUSTMENT_ENFORCED` 切换时机？ | 各 purpose 双读 parity 0 差异 + 回归全绿后逐一切换；保留回滚开关与重建脚本 |

### 6.2 非目标

- 不做 Fusion 单行多 classification；不物理合并 `org`/`org_unit` 或新建组织宽表；
- 不实现财务 ledger、会计科目、税务、币种、intercompany、多公司账务/合并报表；
- 不重写权限引擎/`permission_grant_resolver`；不新增多部门权限并集；不把 `org_role_assignment` 接入授权；
- 不实现完整编制规划/预算；不改变 `org_unit.security_org_id` 权限映射事实；
- 不新增迁移引擎/调度器/审批引擎；不改 `meta/core/org_function.py` 词表语义（合法值不变，仅镜像策略外置）；
- 不修改 `layering_baseline.json`/`tenant_raw_sql_baseline.json`；不手改 generated SQL；不直接 pytest。

---

## 7. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-18 | v1.0 | 初稿细化：汇总 Fusion/Workday/飞书/Dynamics；确定“逻辑统一 + 分型存储 + 多用途层级 + 生效版本”路线，拆分 OD-P0~P4 |
| 2026-12-18 | v1.1 | 单一事实规范审视：清除 subtype 与 org_functions 重复语义；确定 legal_entity/org_type/法人雇主/层级/岗位/负责人/成员投影唯一真源与投影关系；补 `org_role_assignment`；明确层级分阶段权威与切换回滚；统一半开区间与调整失败状态；新增对象治理矩阵、视图生成约束、SSOT 守卫测试与 AC-OD-1~17；新增错误码与开放决策 |
| 2026-12-18 | v1.2 | 权限回归专项：新增 §2.10 权限回归风险与兼容红线（8 类触点、强制全量权限快照 0 差异门禁、禁止改动清单）；补充 `test_org_domain_permission_regression.py`、AC-OD-18~20；明确 P1 视图/函数候选集、P2 security 切换、P4 成员/负责人/任务分派兼容要求 |
| 2026-12-18 | v1.3 | 元数据模型驱动审视：`org_domain.yaml` 改为 policy-only，词表/标签迁 `enum_type` 元数据注册；新增 §2.11（Schema-first 交付顺序、能力类型/状态流转/动作/文档六件套约束、§2.11.3 对象元数据声明矩阵、字段/UI/关系/只读投影/aspect/租户/DQ 要求）；修正 `org_hierarchy_def` active‖inactive、`org_hierarchy_version` draft‖published‖archived+事件、`org_adjustment` document_header、item document_line、`position_hierarchy_edge` 去状态字段；新增 `test_org_domain_metadata.py` 与 AC-OD-21~22、OD-P0 枚举/元数据任务 |
| 2026-12-18 | v1.4 | 实施落地记录：OD-P0~P2（枚举/分类/法人投影/组织层级 v626 + 只读回填/双读切换/权限读取）；OD-P3（`org_adjustment`/`org_adjustment_item`/`org_entity_version` v627、`OrgAdjustmentService` 状态机/整单事务/失败保持 approved+retry/幂等补偿/as_of、`ORG_ADJUSTMENT_ENFORCED` 守卫）；OD-P4（`position_hierarchy_edge`/`org_role_assignment` v628、`PositionHierarchyService`/`OrgRoleService`、`ORG_PROJECTION_ENFORCED` 守卫、`meta/core/org_security_mapping.py` 共享映射 helper 并接入成员投影缺映射判定）；切换开关默认关闭；OD-P4-5 合表评估仍为非目标 |
| 2026-12-22 | v1.8 | 元数据模型规范审视：新增 §12（元数据链路体检、发现 M1~M10：field 级 `deprecated` 未建模/僵尸键、`projection_source`/`semantic_role` 未落地、对象级 lifecycle 缺失、`org`/`employee` 缺 `tenancy`、`org_unit`/`org_members`/`org_functions` 治理与关系声明缺项、enum 多源、UI 校验不看生命周期、生成物与元数据同源检查；新增元数据键契约、L-M1~L-M9 lint 规则、OMC-M 任务与 AC-OMC-18~20）；不改变已落地行为 |
| 2026-12-22 | v1.7 | 头部产品基准 + 通用化：新增 §10（Workday、SAP SuccessFactors EC、Oracle HCM Fusion、Dynamics 365 HR、北森、飞书 People 的组织/汇报/生效日期对象模型对比与借鉴边界，新增 S11 人员汇报关系缺区间化关系表、S12 多雇佣主职唯一标志缺失，D-OD13~D-OD14）与 §11（把 S1~S10 抽象为平台级可复用防重模式 SSOT-P1~P8：语义引用目录、投影/快照生命周期、多态引用契约、对象级 legacy 注册、统一 ssot_lint、parity 作业框架、单一写手边界、读 facade/as_of；通用任务 SSOT-G0~G2 与 AC-OMC-12~17）；组织域作为首个接入域，不改已落地行为 |
| 2026-12-22 | v1.6 | 单一事实规范审视（对象模型视角）：新增 §9，从对象/关系本身（非元数据）识别 S1~S10（同名异指、负责人四概念混用、版本快照与角色区间双载体、旧闭包表缺对象级退场、多态引用无关系契约、org_unit/org_members 关系为空、hcm_org 子类型词表双源、任职三层重复与头衔三载体、access_mode 权限定位、party 单向镜像）；补语义命名与读口径、归属矩阵增量、OMC 任务增量、D-OD9~D-OD12 建议裁定、AC-OMC-7~11；不改变已落地 OD-P0~P4 与 v1.5 范围 |
| 2026-12-22 | v1.5 | 组织模型收敛细化：前置确认身份/角色分层 spec v1.6 已收尾；新增 §8（现状缺口 G1~G7、目标语义与 `OrganizationRef` 读契约、单一事实归属、元数据契约 `projection_source`/`deprecated`/YAML guards、统一读 facade 与缓存代次、权威切换状态机与默认 new 目标、OMC-P0~P4 任务/DoD、D-OD1~D-OD8 建议裁定）；不改变已落地 OD-P0~P4 范围与权限语义，不执行物理合表 |

---

## 8. 组织模型收敛细化（OMC，2026-12-22）

> 前置：身份与角色分层 `spec-masterdata-identity-role-ssot-2026-12-22.md` v1.6 已收尾
> （P0/P1/P2 完成，仅 legacy 物理删列作为后续迁移窗口）；本节把同一套“单一事实 +
> 元数据契约 + 声明式守卫 + schema-true 测试 + 智能体防回归”原则延续到组织域。
> 目标不是物理合表，而是收敛语义、权威、读路径和契约：**一套组织语义，两个存储实体
> （`org` / `org_unit`），一个受控读引用 `(org_entity, org_id)`。**

### 8.1 现状缺口（2026-12-22 调研证据）

| ID | 缺口 | 当前证据 | 收敛方向 |
|---|---|---|---|
| G1 | 新旧权威未真正切换：新层级/版本/角色表已建但默认非权威 | `meta/core/org_hierarchy_scope.py`：`ORG_HIERARCHY_SOURCE_*` 默认 `legacy`、`ORG_HIERARCHY_WRITE_MODE` 默认 `readonly`；`org_adjustment_scope.py` / `org_projection_guard_interceptor.py`：`ORG_ADJUSTMENT_ENFORCED` / `ORG_PROJECTION_ENFORCED` 默认 false，旧写路径放行 | 切换状态机 + parity 快照门禁；切换后默认 `new`/强制，legacy 仅作显式回滚开关 |
| G2 | 组织引用无统一读契约：`(org_entity, org_id)` 被各服务各写一套查询/字段拼装 | `org` 与 `org_unit` 均有 code/name/status/parent；成员/权限/岗位/角色分别查询；无共享 `resolve/describe` 入口 | 新增 `OrganizationRef` 只读契约与 `meta/core/org_reference.py` 统一 facade |
| G3 | legacy/投影字段未在元数据层声明生命周期与权威 | `orgs.org_type`、`orgs.parent_id`、`orgs.manager_id`、`org_unit.manager_employee_id`、`position.reports_to_position_id`、`assignment.manager_employee_id`、`org_unit.legal_entity_id`、`org_unit.security_org_id` 等仍与 canonical 字段并存，未统一 `deprecated`/投影来源声明 | 元数据声明 `projection_source` + `deprecated`，legacy 列只读投影、禁止直写；删除另立迁移窗口 |
| G4 | 开放决策未裁定，迁移/切换口径悬空 | 本 spec §6.1 D-OD1~D-OD8 仍为默认建议，未形成决策记录；`org_unit` 是否加 `org_kind`、旧字段何时删、开关何时切未定 | 在 §8.6 一次性裁定并回写决策日志；作为 OMC-P0 出口 |
| G5 | 投影与 parity 非持续门禁：调整/层级/负责人/成员投影缺少统一验证入口 | OD 任务有一次性迁移 verify；无 `org_model_lint` 聚合校验；无周期 parity 报告注册；各开关组合下的读写组合矩阵未固定 | 新增 `org_model_lint` + parity registry；纳入 `agent_done` / pre-commit；固定读写矩阵测试 |
| G6 | 读写路径存在绕开 canonical 的旁路：`parent_id`/`manager_*`/`reports_to_position_id`/`security_org_id` 等仍可能被通用 CRUD 直达 | 守卫依赖 env 开关；`org_hierarchy_service`/`org_adjustment_service`/`org_role_service` 单写手已存在但旧写放行；`meta/services/org_*_interceptor.py` 为命令式 wiring | 把“禁止直写投影列/版本化字段”改为 YAML 声明式 guards；开关关闭仅记录偏差，目标切换后 fail-closed |
| G7 | `org`/`org_unit` 逻辑统一缺失：读侧仍需调用方自行理解两套存储与固定 `hcm_org` 语义 | `research-org-unit-consolidation-assessment` 结论不合表；但读侧无统一 catalog/描述 DTO；`org_unit` 固定实体类但无 `org_kind`；测试/文档仍分散两套字段 | 保留分表；以 `OrganizationRef` + 逻辑 catalog 读模型统一展示与关联；物理合表维持触发条件评估 |

### 8.2 目标语义模型（OrganizationRef + 单一事实归属）

#### 8.2.1 统一组织引用契约

```text
OrganizationRef = {
  org_entity: "org" | "org_unit",   # 存储实体；不是角色/类型
  org_id: int,
  code: str,
  name: str,
  kind: str,                        # org: org_kind；org_unit: 固定 "hcm_org"
  subtype: str,                     # org: org_subtype；org_unit: org_type
  status: str,
  legal_entity_ref: {org_entity: "org", org_id: int} | null,
  manager_ref: {assignee_type, assignee_id} | null,   # as_of 主 manager
  parent_ref: OrganizationRef | null,                  # 当前权威层级的直接父
  security_org_ref: {org_entity: "org", org_id: int} | null,  # 仅 org_unit 映射
  hierarchy_source: "legacy" | "new",
  as_of: "YYYY-MM-DD"
}
```

规则：
- 任何跨模块读取/展示组织，只返回 `OrganizationRef` 或从它派生的只读 DTO；不得在
  API/DTO 里重复拼装 `code/name/status/manager`。
- `OrganizationRef` 是只读投影，不允许作为写入对象；写入仍走各对象 service / 调整单。
- `org_entity` 取值只能是 `org|org_unit`；禁止通过字符串拼接跨表查询；统一解析器按
  `org_entity` 分派到对象服务/查询。
- `as_of` 默认当天（Asia/Shanghai 业务日期）；历史 `as_of` 只读，不允许写动作。

#### 8.2.2 单一事实归属补充矩阵

| 事实 | 唯一真源 | 只读投影/派生 | 写入入口 |
|---|---|---|---|
| 组织引用标识 | `(org_entity, org_id)`（分表主键） | 无合表主键；`OrganizationRef` 为读 DTO | 各自 service；不生成统一 id |
| 组织分类 | `orgs.org_kind/org_subtype`；`org_unit.org_type`（固定 `hcm_org`） | `orgs.org_type` 兼容投影 | `OrgClassificationService` / 调整单 |
| 组织层级 | 切换后 `org_hierarchy_*`（按 purpose） | `orgs.parent_id` / `org_unit.parent_id` / `parent_ref` | `OrgHierarchyService` / 调整单 |
| 负责人角色 | `org_role_assignment`（manager + is_primary） | `orgs.manager_id`、`org_unit.manager_employee_id`、`manager_ref` | `OrgRoleService` |
| 岗位汇报线 | `position_hierarchy_edge` | `position.reports_to_position_id` | `PositionHierarchyService` |
| 版本与历史 | `org_entity_version` + `org_adjustment` | 当前表只是当前快照 | `OrgAdjustmentService` |
| 成员 | `employment → assignment`（HR）；`org_members` 仅投影/例外 | derived 行 | 成员投影服务；manual/exception 受控 |
| 权限可见范围 | security 默认层级 + security mapping helper | `OrganizationRef.security_org_ref` | 不新增权限来源，不改 resolver |
| Party 镜像 | `org_party_mirror` / `party_internal`（按策略） | 组织展示用 party 字段 | 镜像服务；不新增重复 party |

#### 8.2.3 读路径统一与缓存失效契约

- 新增 `meta/core/org_reference.py`（核心只读 facade，禁止依赖 services 反向调用）：
  - `resolve_org_ref(ds, org_entity, org_id, as_of=None) -> OrganizationRef | None`；
  - `describe_orgs(ds, refs, as_of=None)` 批量版（固定返回顺序，供列表/导出复用）；
  - `resolve_manager(ds, org_entity, org_id, as_of=None)`（委托 `OrgRoleService.primary_manager` 口径，
    不在 core 重写区间 SQL；必要时由 service 提供可注入 reader）；
  - `resolve_parent(ds, ref, purpose=None, as_of=None)`：`source_mode(purpose)` 统一决定走
    `org_hierarchy_*` 还是 legacy 投影，禁止调用方自判；
  - `resolve_legal_entity` / `resolve_security_orgs` 复用既有 `org_security_mapping` helper。
- 读 consumer（`org_structure_api`、权限/成员/岗位/岗位树/组织选择器）统一改为调用 facade；
  `grep` 门禁禁止新增按 `org_entity` 分叉的重复组织查询 SQL。
- 缓存规则：默认不引入跨请求 party/org 映射缓存；如需请求内/per-worker 缓存，必须：
  1) key 包含 `tenant_id + org_entity + org_id + as_of + hierarchy_source`；
  2) 写入路径（org/org_unit/org_role/position_edge/org_adjustment/org_hierarchy publish/成员投影）
     成功后调用统一 `bump_org_reference_generation(tenant_id)`，代次变化即失效；
  3) 切换开关（`ORG_HIERARCHY_SOURCE_*` 等）也属于失效事件；测试覆盖“写后读不脏”。

### 8.3 元数据模型驱动契约（补充 §2.11）

1. **字段契约**（`MetaField`）：
   - `deprecated: true`：仍保留列/兼容读取，但表单/列表不提供编辑，lint 告警；
   - `projection_source: {object, field, via, sync: materialized|derived, authority: legacy_only}`
     （新增元数据键，语义同 `snapshot_source` 的只读来源声明，但强调“兼容投影、非真源”）；
   - 所有 legacy 投影字段（`orgs.org_type/parent_id/manager_id`、`org_unit.parent_id/manager_employee_id`、
     `org_unit.legal_entity_id/security_org_id`、`position.reports_to_position_id`、
     `assignment.manager_employee_id`）必须声明 `projection_source` + `deprecated`（或
     `authority: canonical`，仅当决定保留该字段为真源时）。
2. **声明式守卫**（`guards`，沿用 `guard_registry` + YAML `guards`）：
   - `org_projection_readonly`：按 `projection_source` 声明拦截直写投影列（替代命令式 env 开关；
     `ORG_*_ENFORCED=false` 仅作为回滚兼容开关，最终由声明式守卫 fail-closed）；
   - `org_versioned_field`：版本化字段仅允许 `OrgAdjustmentService`/白名单上下文写入；
   - `org_manager_projection`：`manager_id`/`manager_employee_id` 只能由 `OrgRoleService` 同步；
   - `org_hierarchy_projection`：`parent_id` 只能由 `OrgHierarchyService` 投影；
   - `org_party_mirror`：保持既有镜像策略，不对 department/team 新增镜像。
3. **策略与校验**：`meta/config/org_domain.yaml` 增加 `legacy_fields` 注册表
   （`{object, field, canonical, mode: read_only_projection, removal_gate}`），
   `meta/tools/org_domain.py --check` 或新增 `org_model_lint` 校验：
   - schema 字段与 `legacy_fields` 一一对应，禁止未登记 legacy 字段；
   - `org_unit` 不加 `org_kind`（D-OD2 维持），`hcm_org` 只在读 facade 合成；
   - 所有投影字段有 `projection_source` + `deprecated`；所有写守卫在 YAML 声明；
   - `org_hierarchy` purpose 策略/枚举/视图生成物 0 漂移；
   - 禁止新增重复递归 SQL/重复 org 查询 helper（与 §2.10 兼容）。
4. **UI 与动作**：projection/版本化字段在 `ui_view_config` 只读；写动作复用既有
   `OrgAdjustmentService`/`OrgHierarchyService`/`OrgRoleService`/`PositionHierarchyService` actions；
   不在前端新增第二套分类/层级/负责人枚举。
5. **错误码**：新增 `ORG_LEGACY_FIELD_DIRECT_WRITE`（尝试直写 legacy 投影）、
   `ORG_REFERENCE_INVALID`（非法 `org_entity`/`org_id`）、`ORG_SWITCH_STATE_INVALID`
   （非法权威切换/回滚）；登记 `meta/core/error_codes.py`。

### 8.4 权威切换状态机（目标默认 new）

每个 purpose（security / management / reporting / procurement / establishment）与
版本/投影守卫统一按状态机推进：

| 状态 | 读权威 | 写入口 | 开关/默认 | 出口条件 |
|---|---|---|---|---|
| `legacy_only` | 旧列/旧表 | 旧 CRUD；偏差仅告警审计 | `ORG_HIERARCHY_SOURCE_*` 默认 legacy；`ENFORCED=0` | OMC-P0 决策完成；迁移脚本/双读 parity 通过 |
| `dual_read` | 旧权威 + 新表只读校验 | 旧 CRUD；新表只读 | `WRITE_MODE=readonly` | parity 报告 0 差异（含权限快照）；回滚脚本演练通过 |
| `new_default` | 新层级/版本/角色表 | 唯一写手（Hierarchy/Adjustment/Role/Position service） | `ORG_HIERARCHY_SOURCE_*=new`；`ENFORCED=1`；旧列只读投影 | 一个稳定版本无差异；旧字段仅兼容读 |
| `legacy_rollback` | 旧权威 | 新表停写；回滚脚本重建旧闭包 | 显式 `SOURCE=legacy` / `ENFORCED=0` | 仅应急回滚；禁止作为长期默认 |

约束：
- 切换不是“代码默认改一下”：每个 purpose 独立推进；security 切换必须先跑全量权限快照
  0 差异（沿用 AC-OD-18）；management 先于 security；reporting/procurement/establishment
  在其后按依赖推进。
- `new_default` 后不得静默回退：`ORG_HIERARCHY_NOT_PUBLISHED` 必须显式报错；回滚只能显式操作。
- `ORG_ADJUSTMENT_ENFORCED` / `ORG_PROJECTION_ENFORCED` 在 `new_default` 后由声明式守卫
  接管（默认 fail-closed），环境变量仅保留显式回滚兼容；发布配置记录状态与 owner。

### 8.5 任务切片（OMC-P0 ~ OMC-P4）

| 任务 | 内容 | 验收 |
|---|---|---|
| OMC-P0-1 | 回写 D-OD1~D-OD8 裁定到决策日志与 §8.6；建立 `legacy_fields` 注册表（对象/字段/canonical/mode/removal_gate） | 决策记录 hash 可查；注册表覆盖 G3 全部字段且无遗漏 |
| OMC-P0-2 | 现状盘点与读写矩阵：列出每个 org/org_unit consumer 的读/写入口、开关依赖、缓存点；标注重复 SQL/旁路 | 矩阵无未归属字段；新增 `org_model_lint` 骨架可运行（初始 allowlist） |
| OMC-P1-1 | 扩展 `MetaField`/声明校验/消费者登记支持 `projection_source`；给 §8.3 字段补 `deprecated` + `projection_source`（仅元数据，无行为变更） | `declaration_gate` 0 错误；`validate_ui_view_config` 通过；字段清单测试通过 |
| OMC-P1-2 | 将 org 写守卫迁移为 YAML `guards`（保留 env 兼容回滚）；新增错误码；`org_model_lint` 接入 `agent_done` 与 pre-commit | 守卫单测覆盖投影直写/版本化/负责人/hierarchy；`agent_done` 全绿；旧测试不回归 |
| OMC-P1-3 | schema-true 测试夹具：org/org_unit/position/assignment/org_role_assignment/org_hierarchy_* 的测试 DDL 迁 `schema_subset.create_tables`；补结构/直写拒绝测试 | 夹具无非 schema 列；IDR-08 类似门禁通过 |
| OMC-P2-1 | 新增 `meta/core/org_reference.py` + `OrganizationRef` DTO + `resolve/describe/resolve_parent` facade；读路径按模块迁移，禁止新增重复 SQL | 现有 org/权限/成员/岗位/角色回归全绿；输出 parity 0 差异；`grep` 门禁通过 |
| OMC-P2-2 | 缓存代次与失效：统一 `bump_org_reference_generation`，写路径/开关切换触发；测试覆盖写后读/合并/拆分/切换 | 无脏读测试；缓存关闭时行为一致；无跨租户泄漏 |
| OMC-P3-1 | security/management 迁移回填与双读 parity 作业：初始化默认层级版本、调整/版本/角色投影；生成权限快照基线 | parity 0 差异；回滚脚本演练通过；权限快照冻结 |
| OMC-P3-2 | 按状态机切换 `new_default`：先 management 后 security，再其他 purpose；声明式守卫接管 env 开关；同步更新部署默认与回滚 runbook | 切换后默认 `SOURCE=new`/`ENFORCED` fail-closed；权限快照 0 差异；无重复写手 |
| OMC-P3-3 | 运行期一致性作业：周期/CI parity（legacy 投影 vs canonical、org_role vs manager 列、position edge vs 旧列、membership 投影），失败即阻断发布 | parity 报告生成且已注册；有故障注入测试 |
| OMC-P4-1 | 旧字段退场窗口：`new_default` 稳定一个版本后，评估物理删列（`org_type`/旧 parent/manager/position 列等）或保留为兼容视图；逐项 `removal_gate` 放行 | 每项有独立迁移/回滚/消费者清单；未过门禁不删；不破坏外部 API |
| OMC-P4-2 | `org`/`org_unit` 物理合表触发条件复核：仅当 research 触发条件成立才另立 spec；否则维持分表并固化逻辑 catalog 读模型 | 决策记录；无物理合表变更落入本 spec |

推进顺序：**P0 决策/注册表 → P1 元数据契约/守卫/schema-true → P2 统一读 facade/缓存 → P3 双读 parity/切换 → P4 退场评估**。
P1 不改行为；P2/P3 每步必须有 parity 快照与显式回滚。

### 8.6 D-OD1~D-OD8 建议裁定（OMC-P0 入口）

| ID | 裁定 | 理由/落地 |
|---|---|---|
| D-OD1 | 旧 `org_type=company` 按 `legacy_org_type_map` 映射 `operating_unit/company`；冲突行生成清单人工评审，不自动改法人 | 保留兼容投影可回写；迁移报告可审计 |
| D-OD2 | `org_unit` 不加 `org_kind`；固定实体类 `hcm_org` | 避免第二套分类字段；`OrganizationRef.kind` 在读 facade 合成 |
| D-OD3 | 组织调整先沿用现有状态动作 + 权限码；接入通用审批引擎另立任务/spec | 不扩大本轮范围；状态机边界不变 |
| D-OD4 | `org_role_assignment` 仍不作为权限来源；权限扩展另立 spec | 权限快照零变更红线 |
| D-OD5 | `party_mirror_policy` 维持不扩展到 department/team；变更需配置评审 + 重新生成视图 | 控制 party 重复/镜像风险 |
| D-OD6 | `org_functions.legal_entity` 投影标 `deprecated`，在 `new_default` 稳定一版且视图/消费者全切 kind 后评估删除 | 保留过渡窗口；不立即删行 |
| D-OD7 | 所有 legacy/投影列先标 `deprecated` + `projection_source` 并只读；物理删列在 OMC-P4 按 `removal_gate` 逐项放行 | 避免长迁移双写；删列需独立迁移窗口 |
| D-OD8 | 切换顺序：先 management 再 security（均先 dual_read 后 new_default），reporting/procurement/establishment 随后；目标默认 new，legacy 仅显式回滚 | 与 AC-OD-18 权限快照门禁一致；默认 fail-closed |

### 8.7 测试、门禁与完成定义（DoD）

- **门禁**：
  - `python -m meta.tools.org_domain --check` + 新增 `org_model_lint`（纳入 pre-commit / `agent_done`）；
  - `declaration_gate`、`validate_ui_view_config`、`gen_capability_matrix --check`、`schema_lint`、
    `masterdata_meta_gate --strict`、`sync_schema --check`（SQLite/PG）；
  - `org_model_lint` 校验：legacy 字段注册表完整、投影字段 `projection_source`/`deprecated` 齐备、
    YAML guards 声明存在、purpose/枚举/权限矩阵 0 漂移、无新增重复递归 SQL。
- **回归**：
  - 权限回归矩阵（AC-OD-18）0 差异；现有 org/成员/岗位/角色/调整/层级测试全绿；
  - 新增读写矩阵测试：legacy_only / dual_read / new_default / legacy_rollback 四态；
    投影直写拒绝、版本化字段仅调整单、负责人只由 OrgRoleService、hierarchy 只由 OrgHierarchyService；
  - 缓存失效测试：写/切换后读不脏、跨租户隔离；as_of 历史只读；
  - schema-true 夹具测试：关键 org 测试表使用 `schema_subset.create_tables`。
- **DoD（AC-OMC）**：
  - AC-OMC-1：G1~G7 每项有对应任务与证据（lint/测试/报告），无“口头收敛”；
  - AC-OMC-2：新代码默认走 `OrganizationRef` facade，重复查询 SQL 为 0（grep 基线）；
  - AC-OMC-3：切换后默认 new 且 fail-closed，legacy 仅显式回滚；权限快照 0 差异；
  - AC-OMC-4：legacy 字段生命周期可查，未过 `removal_gate` 不物理删除；无静默回退；
  - AC-OMC-5：所有新增守卫在 YAML 声明，命令式拦截器仅保留回滚兼容壳；
  - AC-OMC-6：不实施 `org`/`org_unit` 物理合表；触发条件未满足前维持分表 + 逻辑 catalog。

### 8.8 非目标（本轮细化不改变）

- 不改变 OD-P0~P4 已实现的对象、API、权限解析语义；不新增权限来源；
- 不做 `org`/`org_unit` 物理合表或统一主键；不删除当前 legacy 列；
- 不做财务/税务/多公司账务；不重写审批引擎；
- 不修改 `layering_baseline.json`/`tenant_raw_sql_baseline.json`；不手改 generated SQL；不直接 pytest。

---

## 9. 单一事实规范审视：对象模型与关系本身（v1.6，2026-12-22）

> 范围：不重复 §8.3 的元数据驱动审视，也不重复 v1.1 §1.1 的词表/层级裁定；本节只看**对象模型与关系本身**：
> 同一业务概念是否被多个字段/表承载、同名字段是否异指、关系是否可被约束与校验、投影与历史快照主从是否唯一。
> 结论：分表 + 分型 + 多用途层级 + 角色/岗位分离的主体结构成立；对象模型层仍有 10 项多载体或悬空引用（S1~S10），
> 全部并入 OMC 既有阶段，不新增表、不改权限来源、不做物理合表。

### 9.1 审视发现与裁定（S1~S10）

| # | 概念 | 对象模型现状（证据） | 单一事实裁定（v1.6） | 落地/防护 |
|---|---|---|---|---|
| S1 | “组织”同名异指 | `employee.org_id`→`orgs`（描述写“法人雇主”且 required）；`assignment.org_unit_id`→`org_unit`（描述写 所属组织/部门）；`employment.legal_entity_id`→`orgs`（法人）；`org_unit.security_org_id`→`orgs`（安全映射）。四个 `*_org*` 列指向两类实体、四种语义 | 语义名固定四类：**法人雇主**=`employment.legal_entity_id`；**任职组织**=`assignment.org_unit_id`；**安全组织**=`org_unit.security_org_id`；`employee.org_id` 降为“主雇佣法人雇主兼容投影”，描述修正，不再承载人事组织语义 | 归属矩阵（v1.1 §1.2）已定 canonical；OMC-P1-4 修正描述；OMC-P2-3 读 helper 按语义区分 |
| S2 | “负责人/主管”四概念混用 | ①组织负责人：`org_role_assignments`（`org_entity∈{org,org_unit}`、`role_code=manager`）；`orgs.manager_id` 已 `deprecated: true`，但 `org_unit.manager_employee_id` 无 `deprecated`，且 `OrgRoleService._sync_projection` 仍回写 `orgs.manager_id`/`org_unit.manager_employee_id`；②岗位汇报：`position_hierarchy_edges`，`position.reports_to_position_id` 为投影；③人的直属主管：`assignment.manager_employee_id`（无岗位兼容快照）与 `employee.manager_employee_id`（员工级）并存；④历史快照：`org_entity_versions.manager_ref` | 四概念**命名与读口径分离**，互不互称：组织负责人=`org_role_assignment`（投影列只读）；岗位汇报=`position_hierarchy_edge`；直属主管=主任职 `assignment.manager_employee_id`（`employee.manager_employee_id` 仅当前投影）；历史=`org_entity_versions.manager_ref` 快照。`org_unit.manager_employee_id` 补齐 `deprecated` + `projection_source` 并只读 | OMC-P1-1/P1-5；OMC-P3-3 双向 parity（org_role ↔ manager 列；assignment ↔ employee 列） |
| S3 | as_of 负责人双载体 | `org_role_assignments` 区间生效；`org_entity_versions.manager_ref` 也存负责人 | canonical 唯一 = `org_role_assignments` 区间；`manager_ref` 仅为版本时刻的**派生快照**（与版本行同一事务写入，不得独立修改/反推）。读当前或任意 as_of 走 facade，不直接读投影列；快照仅用于版本历史回放 | OMC-P2-1 facade 语义；OMC-P3-3 增加 `manager_ref` vs 角色区间 parity |
| S4 | 旧层级/闭包与新表并存 | 旧 `org_hierarchy`（闭包）`relations: []` 仍存在；新 `org_hierarchy_def/version/node/closure` 并存；旧 `orgs.parent_id`/`org_unit.parent_id` 另存树与 `path/level` 派生列。旧表无对象级冻结声明，仅靠 env 开关 | 登记**对象级 legacy 注册**（`legacy_tables`，与 `legacy_fields` 同门禁）：旧 `org_hierarchy`、旧 parent 树、`path/level` 派生列。`source_mode=legacy` 时旧表唯一可写；切换 `new` 后旧表只读冻结、新 closure 唯一派生缓存；业务代码禁止直写 | OMC-P0-3 注册表；OMC-P1-2 守卫迁移 YAML；`org_model_lint` 校验无业务直写 |
| S5 | 多态引用无关系契约 | `(org_entity, org_id)` 出现在 `org_role_assignments`、`org_entity_versions`、`org_hierarchy_nodes`、`org_adjustment_items`；`org_role_assignments` 另有 `(assignee_type, assignee_id)`；元数据无 relation/`target_constraint`，DB 无 FK；`orgs.deletion_policy.restrict_on` 仅覆盖 `org_members/org_permission_sets/org_data_permissions/orgs/sales_orders`，未覆盖新表 | 比照身份专项 `party_relations`：多态引用一律声明 `enforcement: application` + `target_constraint`（`org_entity ∈ {org, org_unit}`；`assignee_type` 按 `org`→`user`、`org_unit`→`employee` 约束）。多态列不造伪 FK，改为**应用层删除 restrict + 周期 orphan 检查**；`org_unit.security_org_id/legal_entity_id` 等单态引用纳入删除 restrict | OMC-P1-4 关系声明与删除策略补齐；`org_model_lint` 校验每个 `*_entity/*_type` 列必须有约束声明 |
| S6 | 核心对象关系为空 | `org_unit.yaml` 的 `relations: []`；`org_members` 亦为空。`org_unit.security_org_id`、`legal_entity_id`、`manager_employee_id` 无关系声明，无法被 relation lint / merge registry / guard 覆盖，删除 org 时无引用保护 | 为 `org_unit` 补声明：`org_unit→orgs(security_org_id)`（security_org、只映射不授权）、`org_unit→orgs(legal_entity_id)`（target_constraint=active legal_entity）、`org_unit→employees(manager_employee_id)`（投影、application）；`org_members→orgs(org_id)`、`org_members→users(user_id)`、`org_members→assignments(source_assignment_id)`（application，派生态）。缺任一关系 `org_model_lint` 失败 | OMC-P1-4；对应 schema-true 夹具与删除拒绝测试（OMC-P1-3） |
| S7 | hcm_org 子类型词表多源 | `org_unit.org_type` 通过 `enum_type_id: hcm_org_unit_type` 取词表（v475 seed）；`meta/config/org_domain.yaml` 的 `subtypes_by_kind.hcm_org` 又列一份 `[company, business_unit, division, department, team]`；`org_subtype` 枚举注册表另有一份同名值 | `hcm_org_unit_type` 为 hcm_org 子类型词表唯一真源；`org_domain.yaml` 只允许引用其值集（不得出现子集/超集）；`org_domain.py --check` 增加双向 parity：policy 值集 == `hcm_org_unit_type` 值集 == `org_unit.org_type` 声明的取值；漂移即 `ORG_DOMAIN_CONFIG_INVALID` | OMC-P1-4 扩展 `org_domain` 校验；测试覆盖删值/加值即失败 |
| S8 | 任职事实三层重复与头衔三载体 | `employment`（法人雇佣）/ `employee.org_id`·`position_id`·`manager_employee_id`（员工级）/ `assignment.org_unit_id`·`position_id`·`manager_employee_id`（任职级）三层同时存在；岗位名三载体：`employee.position` 自由文本、`position.title`、`assignment.legacy_position_title` | canonical 唯一：法人=`employment.legal_entity_id`；组织/岗位/直属主管=`assignment` 主职行（`is_primary`）；头衔=`position.title`（无岗位时回退显示兼容文本，不参与判定）。`employee.*` 仅主任职只读投影，唯一写手 HCM 任职服务；`employee.position`、`assignment.legacy_position_title` 标 `deprecated`，禁止据此反推 `assignment`/`position` | OMC-P1-5 标 deprecated；OMC-P3-4 增加 employee.* ↔ assignment 主职 parity |
| S9 | 成员访问模式与权限真源并存 | `org_members.access_mode(read|write)` 与 `is_manager` 并存；`is_manager` 已 `deprecated: true`；权限真源为 security 层级 + `org_data_permissions`/`org_permission_sets`。`access_mode` 由 `org_membership_projection_service` 维护，是否被权限解析消费未明 | 先审计后定性：若权限解析**消费** `access_mode`，在 parity 快照后移除消费再退场（fail-closed 评估）；若不消费，定位为成员展示/能力标记并按字段生命周期标 `deprecated`（不参与授权判定）。`is_manager` 保持 deprecated + 只读，不复活；`org_members` 派生态只允许 projection 服务写 | OMC-P0-2 读写矩阵标注；OMC-P3-4 parity 与消费审计；`org_model_lint` 防复活（`is_manager` 写守卫） |
| S10 | Party 镜像与组织字段并行 | `OrgPartyMirrorService` 按 `party_mirror_policy` 生成 party；`party_internal` 视图、`org_functions.legal_entity` 为派生；存在“改 party 是否等于改 org”的歧义 | 镜像**单向**（org → party），party 侧不得回写 org 字段；`OrganizationRef` 不携带 party 属性；业务伙伴关系只读经 party 读模型 + `party_internal` 视图；镜像新增/停止遵循 policy 版本，不直接改 party 行 | OMC-P1-2 `org_party_mirror` YAML guard；OMC-P3-3 parity（镜像存在性 vs policy） |

### 9.2 语义命名与读口径约束（新代码）

1. **禁止裸 `org_id` 表达新语义**：新增字段/变量/JSON key 必须带语义前缀——`employer_legal_entity_id`、`home_org_unit_id`、`security_org_id`；legacy 列不改名，统一在 `legacy_fields` 注册表记录其语义映射。
2. **四类“上级/负责人”在 UI、注释、动作名中必须区分**：组织负责人（`org_role_assignment`）、岗位汇报（`position_hierarchy_edge`）、直属主管（`assignment.manager_employee_id`）、历史快照（`org_entity_versions.manager_ref`）；禁止用“经理/上级”单一词汇混指。
3. **as_of 读取只走读 facade**：当前状态与历史状态均由 `OrganizationRef` 读路径给出；禁止从投影列直接拼 as_of，禁止在页面/接口层二次重算主从关系。
4. **投影列可读不可写**：投影与派生缓存（旧 `path/level`、旧闭包、`manager_*` 兼容列、`membership` 派生行）只允许唯一写手在同一事务同步；读侧不重算、不二次缓存（新 closure 缓存除外，走代次失效）。

### 9.3 对象模型归属矩阵（§1.2 增量行）

| 事实 | Canonical 真源 | 兼容/历史载体 | 唯一写手 | 读口径/守卫 |
|---|---|---|---|---|
| 人员主职归属与直属主管 | `assignment` 主职行（`is_primary`） | `employee.org_id/position_id/manager_employee_id`（只读投影） | HCM 任职服务 | `OrganizationRef` facade；parity 0 差异 |
| 岗位头衔文本 | `position.title`（经 `assignment.position_id`） | `employee.position`、`assignment.legacy_position_title` | `PositionService` / HCM 任职服务 | deprecated，不参与判定 |
| 任意 as_of 组织负责人 | `org_role_assignments` 有效区间 | `org_entity_versions.manager_ref`（版本时刻快照） | `OrgRoleService` + `OrgAdjustmentService` 同事务 | facade as_of；parity 告警 |
| 组织间/组织内关系完整性 | YAML `relations` + `target_constraint` | 多态列（应用层校验） | schema 生成器 + 删除策略 | `org_model_lint`；删除 restrict + orphan 作业 |
| 成员访问模式 | 权限：security 层级 + `org_data_permissions`/`org_permission_sets` | `org_members.access_mode`（展示/能力标记，待确认） | 成员投影服务 | 非授权来源；消费审计后可标 deprecated |

### 9.4 OMC 任务与 D-OD 增量（并入 §8.5 / §8.6）

| 增量任务 | 内容 | 验收 |
|---|---|---|
| OMC-P0-3 | 建立对象级 `legacy_tables` 注册表（旧 `org_hierarchy`、旧 parent 树、`path/level` 派生列），回写 S1~S10 与 D-OD9~D-OD12 决策日志 | 注册表无遗漏；决策 hash 可查；`org_model_lint` 读取该注册表 |
| OMC-P1-4 | 补齐 `org_unit`/`org_members` 关系声明与多态 `target_constraint`；扩展 `orgs.deletion_policy` restrict 覆盖（含 security/legal/role/version/node/adjustment item）；hcm_org 子类型词表 parity；修正 `employee.org_id` 描述 | `org_model_lint` 抓漏（删任一 relation/约束即失败）；删除拒绝测试覆盖新表 |
| OMC-P1-5 | `deprecated` + `projection_source` 补齐：`org_unit.manager_employee_id`、`employee.org_id/position_id/manager_employee_id`、`employee.position`、`assignment.legacy_position_title`；明确 `manager_ref` 为快照语义 | 字段清单测试；`declaration_gate`/UI 校验 0 错误；无行为变更 |
| OMC-P2-3 | 读 helper 按语义收敛（employer / home org unit / manager / as_of manager），歧义 `org_id` 用例清零；grep 门禁基线 | 新代码无用例直接读投影列拼 as_of；grep 基线只降不升 |
| OMC-P3-4 | parity 作业扩展：`manager_ref` ↔ 角色区间、`employee.*` ↔ 主职 `assignment`、镜像存在性 ↔ policy、`access_mode` 权限消费审计 | 报告生成；故障注入测试；消费审计结论落决策日志 |

| ID | 建议裁定 | 理由/落地 |
|---|---|---|
| D-OD9 | 人员归属 canonical=`employment.legal_entity_id`（法人）+ `assignment` 主职行（组织/岗位/直属主管）；`employee.*` 为只读投影 | 消除三层重复写入口；投影唯一写手 |
| D-OD10 | 负责人四概念分离；`org_unit.manager_employee_id` 标 deprecated；`org_entity_versions.manager_ref` 为版本快照、不得反推 | 防止双写与 as_of 口径漂移 |
| D-OD11 | 多态引用采用 `application` enforcement + `target_constraint` + 应用层删除 restrict/orphan 作业；不生成伪 FK | 与身份专项一致；避免破坏 polymorphic 语义 |
| D-OD12 | `org_members.access_mode` 不参与授权判定（定位为展示/能力标记）；若审计发现被权限消费，先快照后移除消费再退场 | 保证权限快照 0 差异；`is_manager` 不复活 |

### 9.5 验收补充（AC-OMC-7 ~ AC-OMC-11）

- AC-OMC-7：四类组织引用语义命名与 helper 明确，新代码无歧义裸 `org_id`（grep 基线只降不升）；
- AC-OMC-8：组织负责人/岗位汇报/直属主管/历史快照四概念读口径分离；as_of 负责人仅来自角色区间；投影列无第二写入口；
- AC-OMC-9：`org_unit`/`org_members` 关系声明与删除 restrict 覆盖完整，多态引用有 `target_constraint` 与 orphan 检查；删任一即 `org_model_lint` 失败；
- AC-OMC-10：hcm_org 子类型词表 0 漂移；`employee.*` ↔ 主职 `assignment`、`manager_ref` ↔ 角色区间 parity 0 差异；
- AC-OMC-11：`org_members.access_mode`/`is_manager` 授权消费审计完成并有测试/决策记录，明确其非授权真源定位。

### 9.6 非目标（本节）

- 不重命名/物理删除任何既有列（含 `employee.org_id`、`org_unit.org_type`、旧 `org_hierarchy`）；
- 不新增权限来源、不改变权限解析语义、不新增物理 FK 触发器；
- 不做 `org`/`org_unit` 物理合表、不做 `employee`/`assignment` 合表；
- 不扩大 §8 的 OMC 阶段与开关目标（仍为先 management 后 security、切换后默认 new）。

---

## 10. 头部产品基准：组织/汇报关系对象模型（2026-12-22）

> 目的：从“对象模型单一事实”角度复核 S1~S10，并识别仍缺的标准能力（S11~S12）。
> 样本：Workday、SAP SuccessFactors Employee Central、Oracle HCM Cloud（Fusion）、Microsoft Dynamics 365 HR、北森、飞书 People。
> 证据来自公开产品文档/学习指南，逐条见 §10.4 来源；第三方内容已标注待官方确认。

### 10.1 产品实践对比

| 产品 | 组织/法人建模 | 负责人/汇报关系存放 | 生效日期与主职 | 对本平台启示 |
|---|---|---|---|---|
| Workday | Supervisory / Matrix / Company（法人）/ Cost Center / Region / Location / Pay Group 分对象；员工必属一个 supervisory org，可另属 company/cost center | Manager 是 supervisory org 上的角色（可多经理，Single Assignment 指定主经理）；matrix 由 Matrix org 的 matrix manager 表达；重组走 Reorganization Event | 主职 primary job + additional jobs，切换主职带生效日期；每个 supervisory org 可选 position management 或 job management | 组织按目的分对象、多层级；但“Manager 挂组织”会与任职双轨，我们不照搬其唯一真源位置 |
| SAP SuccessFactors EC | Legal Entity / Business Unit / Division / Department / Location / Cost Center 独立基础对象，层级用 Association 定义 | 员工组织归属与 Manager 都记在生效日期化的 Job Information；字段值可从基础对象向下传播作默认 | Job Information 区间化；Position 为可选 MDF，可不入组织树，有 Matrix Relationships 并同步 Job Relationships | 组织归属与经理绑在“任职记录”上正确；风险是 Job Info 与 position hierarchy 两套汇报可漂移（我们已有 parity 门禁） |
| Oracle HCM Fusion | Legal Employer / BU / Department / Location / Job / Position / Assignment 独立；事实核心是 Assignment | `PER_ASSIGNMENT_SUPERVISORS_F`：assignment → manager assignment/person，`PRIMARY_FLAG` 标主经理、`MANAGER_TYPE` 区分职能/项目经理，带 effective_start/end | 每个工作关系必须有 primary assignment；跨工作关系另有 overall primary assignment；逻辑记录 + 多条区间物理行（结束旧行插新行） | 汇报关系是**区间化关系表**而非单列；主经理用 primary 标志、多类型用 type 区分；经理层次表为派生读模型 |
| Dynamics 365 HR | Legal entity / Operating unit / Department / Job / Position 分层；Position 是 Job 的实例，归属 Department；一个 position 同时至多一人，一人可多 position | Reports-to 挂在 Position↔Position；可建多套 Position hierarchy type 表达矩阵/自定义层级 | Job/Position/分配/职位期限/职位层级均生效日期化 | 岗位汇报线独立成边与层次类型（对应我们 `position_hierarchy_edge`）符合主流 |
| 北森 | 多维组织并行（行政、业务、成本中心、项目团队、虚拟组织）；行政维度上级必填 | 任职记录含任职部门、任职机构（法人/子公司）、直线经理、虚线经理、是否部门负责人；另有预留维度映射 | 组织单元时间轴（设立/生效日期，可查历史与未来，仅当前生效可改） | 直线/虚线经理需区分且随任职记录区间化；“是否部门负责人”属任职属性，不应回写组织表 |
| 飞书 People | 部门、公司、地点、成本中心、自定义组织、组织调整；岗职含职务/职级/序列/职等/岗位 | 汇报关系枚举 `manager_type`：实线、虚线、第二实线；通讯录部门负责人为派生字段 | 个人信息 + 雇佣信息（最新）+ 任职信息（历史任职记录） | 多类型汇报关系是标准枚举；组织负责人是派生，不另立可写字段 |

### 10.2 跨产品共性结论

1. **实体分层**：法人/公司实体、组织单元/部门、岗位、地点、成本中心分对象建模，不合并成组织宽表。
2. **层级是带类型的边**：可多套（supervisory、matrix、position hierarchy type、行政/业务/项目），但不是“同一关系在多表各写一份”。
3. **负责人/经理是关系**：挂在任职或岗位上，不挂在组织字段；组织的“负责人”多为派生展示。
4. **主与类型分离**：主经理用 primary 标志，矩阵/虚线用类型枚举（实线/虚线/第二实线/职能/项目），不塞进同一字段。
5. **区间化而非快照**：生效关系用 `[effective_from, effective_to)` 多行表达；组织重组用事件聚合生效。
6. **归属绑任职**：组织归属与直属主管绑定 assignment，不绑定 person；多任职用 primary 标志选唯一主职。
7. **事实粒度二选一**：position management 与 job management 可按组织开关；job 模式下事实粒度退到“任职”。
8. **派生读模型不回写**：经理层次/汇报树/闭包为派生读模型，供权限与报表；产品普遍承认双写会漂移（如 SF Job Info 与 position hierarchy 不一致），需显式 parity。

### 10.3 借鉴边界与本平台映射

- **借鉴**：汇报关系建为 `assignment → manager assignment` 区间表 + `primary_flag` + `manager_type`（Oracle/飞书/北森）；组织归属绑任职 + primary（我们已有 `assignment.is_primary`）；组织调整事件化（已有 `org_adjustment`/`org_entity_version`）；经理层次/闭包派生不回写（已有新 `org_hierarchy_closure`）。
- **不照搬**：不把 Manager 角色作为组织表唯一真源（Workday 式组织角色 + 任职双轨历史复杂；我们保持 `org_role_assignment` canonical、投影列只读）；不引入“可选 Position 不入组织树”导致两套汇报（SF 风险）；不为同一关系建多套 hierarchy 物理表；不改变权限来源去照搬产品角色继承模型。
- **新发现差距**（补入 §9）：

| # | 概念 | 对象模型现状（证据） | 基准做法 | 裁定（v1.7） | 落地 |
|---|---|---|---|---|---|
| S11 | 人员汇报关系缺区间化关系模型 | `employee.yaml` 头部注释明示“不建 `employee_org_assignment`、不加矩阵汇报虚线字段（TBD-11 关闭，P4 再评估）”；现状仅 `assignment.manager_employee_id`、`employee.manager_employee_id` 单列，无 manager_type、无生效区间、无多经理/虚线 | Oracle assignment supervisors（primary_flag + manager_type + date effectivity）；飞书 manager_type 实线/虚线/第二实线；北森直线/虚线经理 | 重开 TBD-11：新增 `assignment_supervisor`（`assignment_id`→`manager_assignment_id`/`manager_employee_id`、`manager_type`：solid/dotted/second_solid/matrix、`is_primary`、`effective_from/to`、`source`）为人员汇报关系 canonical；`assignment.manager_employee_id`/`employee.manager_employee_id` 降为 solid-primary 投影；`position_hierarchy_edge` 仍是岗位汇报线，两者 parity 但不互写；权限不消费该表 | OMC-P2-4 立项（先补 spec/迁移/投影/parity，不改权限）；D-OD13 |
| S12 | 多雇佣主职唯一标志缺失 | `assignment.is_primary` 仅“同一雇佣关系至多一条有效主岗”；`employment` 无 `is_primary`（字段仅 `person_id/employee_id/legal_entity_id/employment_type/service_* /status`）；`employee.org_id/position_id/manager_employee_id` 投影需“主雇佣”唯一规则但无字段支撑 | Oracle 每个工作关系必有 primary assignment，跨工作关系另有 overall primary assignment；Workday primary job + additional jobs | 补 `employment.is_primary`（跨雇佣主职唯一标志，复用同唯一约束模式）或等价唯一规则；`employee.*` 投影只从“主雇佣的 primary assignment”生成；无主职/多主职阻断并报 DQ，不得任选取一 | OMC-P1-6 字段补全/校验 + 投影生成规则测试；D-OD14 |

### 10.4 参考来源

- Workday：[Organizations and Hierarchies](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html) · [Staffing Models](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/staffing-models.html) · [Switch Primary Job](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/multiple-jobs/dan1370797459431.html)
- SAP SuccessFactors：[The SuccessFactors Employee Central Organization Structure](http://www.sapnoob.com/knowledge-base/the-successfactors-employee-central-organization-structure/) · [Foundation Object records & structures](https://open-exam-prep.com/study-guides/sap-sf-employee-central/foundation-objects-data-models/foundation-object-records-structures) · [Incumbents / position hierarchy](https://open-exam-prep.com/study-guides/sap-sf-employee-central/position-management-lifecycle/incumbents-transfers-reclassification-right-to-return)
- Oracle HCM：[Using Common Features for HCM 24C（Date Effectivity）](https://docs.oracle.com/en/cloud/saas/human-resources/24c/faucf/using-common-features-for-hcm.pdf) · [PER_ASSIGNMENT_SUPERVISORS_F](http://docs.oracle.com/en/cloud/saas/human-resources/23a/oedmh/perassignmentsupervisorsf-16905.html) · [分配（主要分配）](http://docs.oracle.com/zh-cn/cloud/saas/human-resources/24c/fawhr/assignments.html) · [经理层次结构：维护方式](https://docs.oracle.com/zh-cn/cloud/saas/human-resources/24c/fawhr/the-manager-hierarchy-how-it-s-maintained.html)
- Dynamics 365：[使用部门、工作和职位组织您的员工](https://learn.microsoft.com/zh-cn/dynamics365/human-resources/hr-personnel-departments-jobs-positions) · [Create an organizational hierarchy](https://learn.microsoft.com/en-us/training/modules/manage-organization/2-hierarchy)
- 北森：[人事云解决方案（多维组织/岗职）](https://www.beisen.com/special/240.html) · [新增组织单元 API](https://italent.apifox.cn/api-6342660) · [新建在职员工 API（任职记录字段）](https://apifox.com/apidoc/docs-site/436023/api-6342617)
- 飞书：[飞书人事概述](https://open.feishu.cn/document/corehr-v1/overview?lang=zh-CN) · [汇报关系枚举 manager_type](https://open.feishu.cn/document/server-docs/corehr-v1/feishu-people-enum-constant?lang=zh-CN)

### 10.5 基准新增裁定与验收

| ID | 建议裁定 | 理由 |
|---|---|---|
| D-OD13 | 重开 TBD-11，新增人员汇报关系表（solid/dotted/second_solid/matrix + primary + 区间）；组织负责人仍为 `org_role_assignment`，岗位汇报仍为 `position_hierarchy_edge`，三者不互写 | 对齐 Oracle/飞书/北森标准能力；消除“单列主管快照无历史/无虚线”缺口 |
| D-OD14 | 增加主雇佣唯一标志（`employment.is_primary` 或等价约束）；员工级投影只取主雇佣的主岗；无主/多主阻断报 DQ | 对齐 Oracle overall primary assignment；避免投影任取其一 |

- AC-OMC-12：人员汇报关系（`assignment_supervisor`）立项通过后，主汇报= solid-primary 与旧 `manager_employee_id` 投影 parity 0 差异；虚线/矩阵不影响权限；
- AC-OMC-13：多雇佣主职唯一标志落地，`employee.*` 投影生成规则有测试且 DQ 可阻断；
- AC-OMC-14：position management 与 job management 两种事实粒度下，岗位汇报线、人员汇报关系、组织负责人三者口径与投影一致（不出现 SF 式两套汇报漂移）。

---

## 11. 通用化：单一事实防重模式（平台级，跨域复用）

> 用户追问：§9/§10 的“重复/多载体”问题是否通用。结论：**是**。不按组织域写一次性脚本，
> 把 S1~S12 抽象为平台级可复用的元数据契约 + 声明式守卫 + lint + parity 框架，
> 组织域是首个接入域，身份/角色域（`spec-masterdata-identity-role-ssot-2026-12-22.md`）已建机制直接复用；
> 后续新域（主数据对象、交易单据关系）只做“接入声明”，不重写规则。

### 11.1 模式清单（SSOT-P1 ~ SSOT-P8）

| 模式 | 通用规则 | 平台机制（复用既有 / 新增） | 覆盖发现 | 接入方式 |
|---|---|---|---|---|
| SSOT-P1 语义引用目录 | 每个引用字段必须声明“引用语义 + canonical 目标”；同名不同概念必须用不同语义名，禁止裸 `*_id` 悬空语义 | 复用 `relations`（target/enforcement/`target_constraint`/`merge_policy`）；新增字段/关系语义标签 `semantic_role`（employer_legal_entity / home_org_unit / security_org / manager / assignee / …）与引用目录；`declaration_consumers` 登记 | S1、S2、S9 | 在 schema relations/field 上声明语义；未声明由 lint 报错 |
| SSOT-P2 投影/快照生命周期 | 派生投影与历史快照必须声明 `projection_source`/`snapshot_source` + `deprecated`，只读；不得独立写、不得反推 canonical | 复用身份专项已落地的 `MetaField.snapshot_source` / `deprecated` / `projection_source`（OMC-P1-1 补齐）+ guard `projection_readonly` | S2、S3、S8 | 投影字段逐项登记；写守卫按声明生成 |
| SSOT-P3 多态引用契约 | 多态引用（`(entity,id)`、`(type,id)`）必须声明允许目标对 + `enforcement: application`；不造伪 FK，改用应用层删除 restrict + orphan 作业 | 复用 `MetaRelation.target_constraint` + `enforcement=application`（身份专项已建）；删除策略生成/校验 | S5、S10 | 每个多态对声明允许表；lint 校验无声明即失败 |
| SSOT-P4 对象级 legacy 注册 | 字段级与对象级退场统一注册：对象/字段、canonical 替代、mode（legacy_only/dual_read/new_default）、`removal_gate`、owner；未过门禁不删不改语义 | 统一 `legacy_registry`（字段 `legacy_fields` + 对象 `legacy_tables` 合并输出 `meta/generated/legacy_registry.json`）；guard `legacy_readonly` | S4、S8 | 域提交注册条目；lint 校验覆盖与 gate |
| SSOT-P5 统一 SSOT lint | 一次检查：①引用列必须有 relation 或显式豁免；②多态对必须有 target_constraint；③deprecated 必须有 projection_source/snapshot_source/merge_exempt_reason；④子表必须被父表 `deletion_policy` 覆盖或豁免；⑤policy 值集与 enum 注册表双向 parity；⑥legacy 注册完整 | 将既有 `meta/tools/masterdata_relation_lint.py` 与计划中的 `org_model_lint` 收敛为平台 `ssot_lint`（域 pack 插件化，org/identity 为 pack；保留各自 CLI 别名） | S1~S12 | 新域新增 pack（声明文件 + 少量域规则），不复制检查逻辑 |
| SSOT-P6 parity 作业框架 | canonical ↔ 投影、enum ↔ policy、快照 ↔ 区间、镜像 ↔ policy、成员派生 ↔ assignment 的周期/CI 校验，同一注册表驱动 CI 与运行期作业；失败阻断发布 | 新增 `parity_registry`（名称、SQL/查询、owner、阈值、严重级别）+ 报告输出；接入 pre-commit/`agent_done` 与定时任务 | S3、S7、S8、S9、S10、S11 | 域注册检查项；报告落文件可审计 |
| SSOT-P7 单一写手边界 | 每张表/字段组声明唯一写手服务与允许写入入口；generic API/CRUD/UI 表单不得写投影/版本化/派生字段 | 复用 YAML `guards` + `generic_api_mode` / `skip_generic_api` + 写手注册（`write_owners`） | S2、S4、S9 | 在 schema 声明写手与只读；lint 校验所有写入口声明 |
| SSOT-P8 读 facade 与 as_of | 语义读取与 as_of 只走域读 facade/DTO（`OrganizationRef` 为模板），禁止从投影列直接拼当前/历史；读侧不重算 | `meta/core/org_reference.py` 作为模板；通用 `ReferenceRef` 约定（entity/id/kind/code/name/status/as_of/source_mode） | S1~S3、S11、S12 | 每域一个 reference facade；grep 门禁防新增直读 |

> 注：SSOT-P2/P3 的元数据键已由身份专项 P0/P1 落地（`MetaRelation.enforcement/role_constraint/target_constraint/merge_policy`、`MetaField.snapshot_source/deprecated`），
> 本轮仅把 `projection_source`、`semantic_role`、`legacy_registry`、`parity_registry`、`write_owners` 作为通用键补齐并登记 `declaration_gate` 消费者；
> 不为组织域新建第二套机制，也不把组织域规则硬编码进通用层（遵循 `spec-org-management-multiview-2026-12-19.md` §12 MOMP 分层）。

### 11.2 通用接入清单（新域/新对象 DoD）

1. 引用字段全部有 relation 声明或显式豁免（含语义标签）；
2. 多态引用有 `target_constraint`，父表删除策略覆盖所有引用表（或应用层 restrict 注册）；
3. 投影/快照字段有 `projection_source`/`snapshot_source`/`deprecated` 且被写守卫覆盖；
4. 对象/字段退场有 `legacy_registry` 条目与 `removal_gate`；
5. 至少一条 canonical↔投影 parity 检查已注册并在 CI/`agent_done` 执行；
6. 表/字段组声明唯一写手，generic API 与 UI 表单不可直写；
7. 读路径走域 facade；as_of 不从投影列拼接；
8. 域 pack 的 `ssot_lint` 通过，且无新增重复递归 SQL / 无新增硬编码词表。

### 11.3 通用化落地任务与验收（SSOT-G0 ~ SSOT-G2）

| 任务 | 内容 | 验收 |
|---|---|---|
| SSOT-G0 | 合并 `masterdata_relation_lint` 与 `org_model_lint` 为平台 `ssot_lint`（域 pack 插件化），保留旧 CLI 别名与现有全部检查 | 旧入口输出一致；identity/org 两 pack 全绿；无规则逻辑重复 |
| SSOT-G1 | 通用元数据键补齐：`projection_source`、`semantic_role`、`legacy_registry`、`parity_registry`、`write_owners`；登记 `declaration_gate` 消费者；`legacy_fields`/`legacy_tables` 合并输出 | `declaration_gate` 0 错误；未知键 fail-closed；注册文件生成且 `--check` 通过 |
| SSOT-G2 | 跨域回放验证：把 S1~S12 通用规则在身份/角色域回放一遍，输出“已满足/待补”对照并补缺口（不扩大身份域范围） | 对照表落 spec；身份域无回归；证明规则非 org 特例 |

- AC-OMC-15：`ssot_lint` 平台化后，组织域/身份域共用规则库；删除任一域 pack 校验项或新增未声明引用均能失败；
- AC-OMC-16：新增域对象接入不修改通用层代码（仅声明 + pack 注册）；
- AC-OMC-17：通用元数据键全部有消费者/XSD/声明校验，未登记键被 `declaration_gate` 拒绝。

### 11.3.1 SSOT-G2 跨域回放对照（S1~S12 × 身份/角色域，2026-12-22）

> 回放对象：`meta/schemas/{party,party_relation,customer_account,vendor_account,carrier,person_profile,employee,user,resource}.yaml`。
> 结论：通用规则与键在身份域可直接复用（非 org 特例）；本轮补齐 4 类缺口后身份域 0 违规。

| # | 通用规则（§9/§10/§11） | 身份/角色域状态 | 证据 / 补缺口动作 |
|---|---|---|---|
| S1 | 语义引用目录：同名异指必须语义标签唯一 | ✅ 已满足（补标签） | `semantic_role` 枚举扩展 10 个身份角色；给 19 个歧义引用字段补标签（连同既有 `employee.org_id`/`manager_employee_id` 共 21 个纳入 `IDR-REL-08`）（`org_mirror` / `party_anchor` / `account_relation` / `party_relation_party1\|2` / `legal_entity_scope` / `merge_redirect` / `sso_principal` / `cost_center_ref` / `external_worker_ref` / `legacy_compat`）；`IDR-REL-08` fail-closed；`resource.cost_center_id`/`user.sso_user_id` 无主数据表，以语义标签显式豁免，不造伪 FK |
| S2 | 投影/快照字段声明 `projection_source`/`snapshot_source` + 只读 | ✅ 已满足 | 沿用身份专项：`employee.position_id` 已有 `projection_source(assignment.position_id)`、`employee.org_id`=`employer_legal_entity`、`employee.manager_employee_id`=`manager_projection`；`resource.party_id`/`person_ref` 补 `deprecated_since`/`deprecated_message`/`legacy_compat` |
| S3 | as_of 唯一走 facade，禁止双载体 | — 不适用 | 身份域无负责人/版本区间 as_of 双载体；本轮不改权限与读路径 |
| S4 | 对象/字段退场统一 `legacy_registry` + `removal_gate` | ✅ 已补缺口 | `legacy_registry` 改多域配置合并（`CONFIG_RELS`）；新增 `meta/config/identity_domain.yaml` 登记 3 个 deprecated 字段（`employee.position_id`=`read_only_projection`、`resource.party_id`/`resource.person_ref`=`legacy_only`）；重新生成 16 条（org 13 + identity 3） |
| S5 | 多态引用 `target_constraint` + application + 删除 restrict | ✅ 已满足 | 沿用身份专项既有 `party_relation` 约束、`resource_subject_consistency`（`resource_kind` 枚举字段覆盖）、账户 relation guard；无新增多态列 |
| S6 | 核心对象关系非空、引用可校验 | ✅ 已补缺口 | 补 `vendor_account.default_payment_term_id -> payment_term`（与 `customer_account` 对称）；`IDR-REL-06` 增加双向账户账期关系校验；其余身份引用关系经 `collect_issues` 全绿 |
| S7 | 枚举/policy 词表多源 parity | ✅ 已满足 | 沿用身份专项枚举注册与 UI 校验；本轮未新增业务词表；`ssot_lint --fast` `org_domain`/`ui_view_config` 0 错 |
| S8 | 三层重复只保留 canonical，其余 deprecated 投影/注册 | ✅ 已补缺口 | `employee.position_id` 登记 `read_only_projection`；`resource.party_id`/`person_ref` 登记 `legacy_only` 且保留读取兼容窗口（主体矩阵 Phase 2 才退场）；`IDR-REL-07` 强制 deprecated 字段必须登记注册表 |
| S9 | 成员/权限真源与派生字段分离、防复活 | — 不适用 | 身份域本轮不触权限解析/成员派生；沿用既有 security 真源与权限回归红线 |
| S10 | Party 镜像单向、不双写 | ✅ 已满足 | 沿用主体矩阵：`resource.party_id` 读经 `resolve_party_id` 收敛，标 `legacy_compat`；不新增写入口；`employee.supplier_party_id`/`user.party_id`/`carrier.party_id` 以 `party_anchor` 明示语义 |
| S11 | 未来域 scope（交易/历史 as_of 扩展） | ⏳ 待补（范围外） | 本轮不扩大身份域范围；后续新域按 §11.2 接入清单声明 + pack 注册，无需改通用层 |
| S12 | 未来域 scope（跨域 parity 作业扩展） | ⏳ 待补（范围外） | 同上；身份域已有专项 parity 机制不改写，通用 `parity_registry` 键已可用 |

### 11.4 非目标（通用化）

- 不重写身份/角色域已交付机制，不改变其行为；不把组织域专有规则（如 `org_kind` 分类）下沉到通用层；
- 不在本轮通用化中改权限解析、不改交易域表结构；交易域仅预留接入声明，不纳入本轮实现；
- 通用设施不新增运行时依赖、不引入新框架，复用现有 lint/guard/生成器管线。

---

## 12. 元数据模型规范审视（Metadata-driven SSOT，v1.8，2026-12-22）

> 视角：不看业务代码，只看“单一事实是否由元数据声明、被解析器建模、被校验器拦截、被真实消费者执行、由生成器同源产出”。
> 结论：问题不在“有没有 YAML”（组织域 17 个对象均有 schema），而在**声明被静默丢弃 / 无消费者 / 跨对象不一致 / 校验面缺口**；
> 核心原则：**无消费者不声明、未建模键 fail-closed、声明即校验、校验即门禁**。发现 M1~M10，全部并入 OMC / SSOT-G 任务。

### 12.1 元数据链路体检（声明 → 解析 → 校验 → 消费 → 生成）

| 层 | 机制 | 现状（证据） | 缺口 |
|---|---|---|---|
| 声明 | `meta/schemas/*.yaml` | `org.yaml` 有 `fields/relations/ui_view_config/master_data_profile/mastered_by/deletion_policy/audit` 等；`org_unit.yaml` 有 `tenancy/deletion_policy/master_data_profile` 但 `relations: []` | `org`/`employee` 无 `tenancy`；`org.yaml` 无 `guards`；`org_unit` 无 `states/transitions`/`aspects`/`audit`；`org_functions` 无 `relations` 键；`org_members` 无 `deletion_policy`/`master_data_profile` |
| 解析 | `yaml_loader` → `MetaField`/`MetaRelation`/`MetaObject` | `MetaField` 有 `snapshot_source`，**无 `deprecated`、无 `projection_source`、无语义标签**；`yaml_loader` 仅 `MetaFieldSet` 解析 `deprecated`（`org.yaml` 字段级 `deprecated: true` 如 `manager_id`、`org_members.is_manager` 被解析层丢弃）；`MetaObject` 无对象级生命周期字段 | M1 僵尸键；M2 缺失键；M3 无对象级 lifecycle |
| 校验 | `declaration_gate`（`KNOWN_KEYS` + `declaration_consumers`）、`masterdata_relation_lint`、`validate_ui_view_config`、`org_domain --check` | `known_keys` 已登记 `relation_item`/`field_snapshot` 新键且未知键 fail-closed；但字段级 `deprecated` 不在解析/消费者登记内；`org_domain --check` 仅校验配置结构 + `org_function` 枚举 parity | M1/M2/M4/M6/M7 |
| 消费 | `guards`/拦截器、UI、generator | 组织域写守卫仍在 env/命令式（`ORG_ADJUSTMENT_ENFORCED`/`ORG_PROJECTION_ENFORCED`），未声明为 YAML `guards`；`deprecated` 字段无 UI/API 消费 | M1/M7/M9 |
| 生成 | `generated_schema*.sql`、能力矩阵、UI 配置 | DDL 中 `orgs` 的 CHECK 来自字段 inline `enum_values`（如 `org_subtype` IN (...)），而词表还存在于 `org_domain_enums`/migration seed/`hcm_org_unit_type`/`org_domain.yaml` | M6 枚举单一来源断裂 |

### 12.2 发现与裁定（M1~M10）

| # | 发现 | 证据 | 裁定（v1.8） | 落地 |
|---|---|---|---|---|
| M1 | 字段级 `deprecated` 是僵尸键：YAML 声明了但解析层未建模、无消费者 | `MetaField` 无 `deprecated` 属性；`yaml_loader` 仅 `MetaFieldSet` 解析 `deprecated`；`orgs.manager_id` 标 `deprecated: true` 却无任何读写/UI 拦截 | 字段级 `deprecated` 必须进入 `MetaField` + `parse_field` + `KNOWN_KEYS`/`declaration_consumers` + UI/API 消费；未建模的声明键**一律 fail-closed**（不得静默丢弃） | SSOT-G1 / OMC-M0 |
| M2 | `projection_source`/`semantic_role` 未落地，投影字段只能靠注释约定 | `meta/core` 无 `projection_source`/`semantic_role` 定义；§8.3/§11 仅计划 | 定义并落地：`MetaField.projection_source = {canonical_object, canonical_field, writer, mode: projection|snapshot, as_of}`；`MetaField.semantic_role`（枚举：employer_legal_entity / home_org_unit / security_org / manager_projection / assignee / legacy_compat / none）；统一登记消费者 | OMC-M0 / OMC-P1-1 |
| M3 | 对象级生命周期声明缺失：旧对象无法声明退场 | `MetaObject`/`_BO_KEYS` 无 `deprecated`/`lifecycle`/`legacy`；旧 `org_hierarchy` 只能靠注释；`skip_generic_api` 不足以表达“只读冻结/待退场” | 新增 `MetaObject.lifecycle = {status: active|dual_read|legacy_readonly|frozen|retired, replacement, removal_gate, owner}`；对象级 guard 按 status 拦截写、UI/menu/generic API 按 status 收敛 | OMC-M0 / SSOT-G1 |
| M4 | 同域治理元数据不一致：核心对象缺 `tenancy`/`master_data_profile`/`mastered_by`/`deletion_policy` | `org.yaml`、`employee.yaml` 无 `tenancy`（同域其它 15 个对象均 `tenancy: tenant`，且 `orgs` 在 `tenant_tables_generated` 中）；`org_members` 无 `deletion_policy`/`master_data_profile`；`org_functions` 无 `mastered_by` | `tenancy` 必须显式声明且与租户注册表一致；每个组织域对象必须显式声明 `master_data_profile` **或**内部对象豁免条目；`deletion_policy` 与 `mastered_by` 按同域同类对象对齐 | OMC-M1 / L-M3/L-M4 |
| M5 | 核心对象状态流转未元数据化 | `org.yaml`/`org_unit.yaml` 有 `status` 枚举字段，但无 `states`/`transitions`；`org_role_assignment`/`org_hierarchy_def`/`org_adjustment` 已有 `states`/`transitions` | 有状态核心对象须声明 `states`/`transitions`（或显式豁免条目）；`org`/`org_unit` 状态变更由合并后的 OrgService/OrgAdjustmentService 单写手承接 | OMC-M1 / L-M5 |
| M6 | 枚举/策略词表多源，生成器取的是 inline `enum_values` | `orgs.org_subtype` 的 DDL CHECK 来自字段 inline 值；词表另在 `org_domain_enums`（seed）、`hcm_org_unit_type`（v475）、`org_domain.yaml`；`org_domain --check` 仅校验 `org_function` parity | 字段声明 `enum_type_id` 时禁止手写 inline `enum_values`（生成器从 enum 注册表取值），或 lint 强制双向 parity；`org_domain_enums` ↔ migration seed ↔ 配置三方 parity 纳入 `--check` | OMC-M2 / L-M6 / S7 |
| M7 | UI 与生命周期/只读脱节 | `validate_ui_view_config` 校验引用字段存在，但不校验 `deprecated` 字段是否出现在新增/编辑表单、`projection_source` 字段是否只读；`org_type` 兼容投影仍可被表单/筛选误用 | 扩展 `validate_ui_view_config`：`deprecated` 禁止出现在 create/edit 可写区域（只读展示需标注）；`projection_source` 字段必须只读；兼容投影字段不得作为分类筛选主维度 | OMC-M2 / L-M7 |
| M8 | 关系声明缺口在元数据层无法发现 | `org_unit`/`org_members` `relations: []`；`org_functions` 无 `relations` 键；`org_unit.security_org_id/legal_entity_id/manager_employee_id` 无 relation | `ssot_lint` 增加 L-M8：每个引用列必须在某条 relation 的 `source_field` 或豁免表内；核心关系对象禁止空 `relations`（豁免须登记理由）；对象/关系键缺失即失败 | OMC-M1 / OMC-P1-4 |
| M9 | 生成物与元数据同源检查分散 | `sync_schema --check`、`gen_capability_matrix --check`、`org_domain --check`、`declaration_gate`、`validate_ui_view_config` 各自运行，无统一“元数据审计报告” | 统一 `ssot_lint` 汇总域 pack + 声明/枚举/UI/生成物一致性，输出单份 JSON 报告并接入 pre-commit/`agent_done`；旧 CLI 保留别名 | SSOT-G0 / OMC-M3 |
| M10 | 元数据消费没有回归保护：声明变更可静默失效 | 无“拨掉消费者即失败”的测试；`declaration_consumers` 仅登记存在性，不校验运行时被调用 | 增加元数据契约测试：对每类键（relation/field_snapshot/projection/deprecated/lifecycle/guards）做“删声明 / 改错值 / 去掉消费者”故障注入，必须被校验或测试捕获 | OMC-M3 / AC-OMC-20 |

### 12.3 元数据键契约增补（统一登记 `declaration_schema` + `declaration_consumers`）

| 键 | 挂载 | 形状 | 消费者 |
|---|---|---|---|
| `deprecated` | 字段/对象 | `bool` | `parse_field`/`parse_meta_object` → `MetaField.deprecated`/`MetaObject.lifecycle`；UI 只读；generic API 写拒绝；lint |
| `projection_source` | 字段 | `{canonical_object, canonical_field, writer, mode: projection|snapshot, as_of}` | `projection_readonly` guard；relation/ssot lint；UI 只读；parity 作业 |
| `semantic_role` | 字段/关系 | 枚举：`employer_legal_entity`/`home_org_unit`/`security_org`/`manager_projection`/`assignee`/`legacy_compat`/`none` | 语义引用目录（SSOT-P1）；ssot_lint 歧义检测 |
| `lifecycle` | 对象 | `{status, replacement, removal_gate, owner}` | 对象级 guard（legacy_readonly/frozen 禁写）；UI/menu/generic API；lint |
| `guards`（组织域首批） | 对象 | YAML `guards` 列表（兼容既有 `guard_item` 形状） | `org_projection_readonly` / `org_versioned_field` / `org_manager_projection` / `org_hierarchy_projection` / `org_party_mirror` / `org_legacy_object_readonly` |

> 说明：`snapshot_source`（已落地）与 `projection_source` 分工：前者=展示快照来源（如角色对象复制身份名称），后者=运行期派生结构（如 `orgs.parent_id`/`path`/`manager_id`/`org_unit.manager_employee_id`）。
> 所有新键必须同批次进入 `KNOWN_KEYS`、`declaration_consumers`、`MetaField/MetaObject` 与解析器；缺任一项 `declaration_gate` 失败。

### 12.4 一致性 lint 规则（L-M1 ~ L-M9，纳入 `ssot_lint`/`org_model_lint`）

- **L-M1 未建模键 fail-closed**：schema 中出现的字段/对象/关系键若未被解析器建模，直接报错（修复 M1 类静默丢弃）。
- **L-M2 孤儿声明**：`deprecated`/`projection_source`/`snapshot_source`/`semantic_role`/`lifecycle`/`guards` 声明必须有消费者登记且被至少一个运行时或 lint 读取。
- **L-M3 tenancy 一致性**：同域对象显式声明 `tenancy`，且与 `tenant_tables_generated.py`/生成 DDL 一致（修复 `org`/`employee`）。
- **L-M4 治理元数据齐备**：组织域对象必须在“`master_data_profile` 或内部对象豁免”二选一；`deletion_policy`/`mastered_by` 按同类对象对齐。
- **L-M5 状态机声明**：含 `status` 的核心对象须有 `states`/`transitions` 或豁免；状态变更写手与 `write_owners` 一致。
- **L-M6 枚举单一来源**：声明 `enum_type_id` 的字段禁止 inline `enum_values`（或强制双向 parity）；enum 注册表 ↔ migration seed ↔ `org_domain.yaml` 三方 0 漂移（含 `hcm_org_unit_type`）。
- **L-M7 UI 与生命周期一致**：`deprecated` 字段不得出现在 create/edit 可写区域；`projection_source`/`lifecycle=legacy_readonly|frozen` 对象字段必须只读；兼容投影不做筛选主维度。
- **L-M8 引用列全覆盖**：每个 `*_id`/多态列必须在 relation 的 `source_field` 或显式豁免表内；`org_unit`/`org_members`/`org_functions` 不得为空 `relations`。
- **L-M9 元数据审计报告单一出口**：`ssot_lint` 汇总域 pack 与所有生成物 `--check` 结果，输出统一 JSON（对象/字段/关系/枚举/UI/生成物），pre-commit 与 `agent_done` 共用。

### 12.5 元数据任务与验收（OMC-M0 ~ OMC-M3 / AC-OMC-18 ~ 20）

| 任务 | 内容 | 验收 |
|---|---|---|
| OMC-M0 | 元数据键契约落地：`MetaField.deprecated/projection_source/semantic_role`、`MetaObject.lifecycle`；`parse_field`/`parse_meta_object` 解析；`KNOWN_KEYS`/`declaration_consumers` 登记；未建模键 fail-closed | 字段/对象契约单测；未知键在声明门禁失败；无僵尸键 |
| OMC-M1 | 组织域 schema 元数据补齐：`org`/`employee` `tenancy`；`org`/`org_unit` `guards`/`states`/`transitions`；`org_unit`/`org_members`/`org_functions` `relations`；`org_members` `deletion_policy`/`master_data_profile`；旧对象 `lifecycle`；投影字段 `deprecated`+`projection_source` | `declaration_gate`/`validate_ui_view_config`/`sync_schema --check` 0 错误；`org_model_lint` 全绿 |
| OMC-M2 | L-M1~L-M8 规则实现 + `validate_ui_view_config` 生命周期校验 + 枚举单源校验（`org_domain_enums` ↔ seed ↔ `hcm_org_unit_type` ↔ `org_domain.yaml`） | ✅ 已完成（见 §12.7）：23 项正反用例通过；删除任一 relation/tenancy/枚举值/UI 只读声明即失败 |
| OMC-M3 | L-M9 元数据审计报告与故障注入：单出口 JSON、接入 pre-commit/`agent_done`；对每类键做声明删除/改错/去消费者注入 | ✅ 已完成（见 §12.7）：报告可审计；4 类注入全部被捕获；门禁耗时可控（pre-commit/agent_done 快速模式 4.8s） |

- AC-OMC-18：✅ 字段/对象级 `deprecated`/`projection_source`/`semantic_role`/`lifecycle` 均被解析、登记消费者并产生实际拦截（写拒绝/只读/校验）；
- AC-OMC-19：✅ 组织域元数据跨对象一致：`tenancy`、治理元数据、状态机、关系、枚举、UI 生命周期六类 0 缺口（或显式豁免）；
- AC-OMC-20：✅ 元数据契约故障注入测试覆盖 4 类键；声明静默失效会被 CI 捕获，且 `ssot_lint` 作为单一审计出口。

### 12.6 非目标（元数据审视）

- 不改变运行时业务语义与权限解析；不动已落地 OD-P0~P4 的对象/接口；
- 不为“补齐元数据”新增业务表；`lifecycle`/`projection_source`/`semantic_role` 仅描述现有/新增字段，不触发生成 DDL 变更（除显式豁免的 DDL 修复）；
- 不在本轮引入新的元数据框架或替代现有 `declaration_gate`；不扩大 §8~§11 的 OMC/SSOT-G 范围与开关目标。

### 12.7 执行记录（2026-12-22，worktree `mgi-impl-worktree` / 分支 `agent/mgi-impl`）

| 任务 | 状态 | 关键文件 / 证据 |
|---|---|---|
| OMC-M0 | ✅ 已提交 `6ba9b6fa` | `declaration_schema.py` / `yaml_loader.py` / `declaration_consumers.py`：`MetaField.deprecated/deprecated_since/deprecated_message/projection_source/semantic_role`、`MetaObject.lifecycle/deprecated`；`KNOWN_KEYS` 白名单 + 消费者登记；unknown key fail-closed |
| OMC-M1 | ✅ 已提交 `4afaf8f0` | 组织域 schema 补齐：`tenancy`（含 exempt 理由）、`guards`、`states`/`transitions`、`relations`、`lifecycle`、投影/快照/弃用声明、`master_data_profile`/`mastered_by`/`deletion_policy` |
| OMC-M2 | ✅ 已完成（本批提交） | `meta/tools/metadata_model_lint.py`（L-M1~L-M8，17 对象 0 违规，豁免 30 项：L-M4=9 / L-M5=3 / L-M8=18）、`meta/tools/org_model_lint.py`（别名入口）、`validate_ui_view_config.validate_org_ui_semantics`（L-M7 生命周期/只读/兼容投影筛选）、L-M6 枚举三源 + 配置 parity、`declaration_consumers` 字段级键登记；`test_metadata_model_lint.py` 23 passed |
| OMC-M3 | ✅ 已完成（本批提交） | `meta/tools/ssot_lint.py`（L-M9 单一审计出口）：`packs={org,identity}` + `checks={ui_view_config,declaration_gate,org_domain,sync_schema,tenant_tables,uid_type_codes,party_merge_registry,legacy_registry}`，`--json/--out` 落盘可审计；`--fast` 跳过专属 hook 已覆盖项（报告标记 `skipped` + 拦截方）；接入 `.pre-commit-config.yaml`（`ssot-lint` hook）与 `agent_done.py`（`ssot_lint --fast` 替换 `masterdata_relation_lint`）；`gen_tenant_tables.py`/`gen_uid_type_codes.py`/`masterdata_relation_lint.py` 统一 `yaml_compat`（CSafeLoader）并去重复解析；`test_ssot_lint.py` 10 项（含 4 类键故障注入：删声明 L-M3、改错值 L-M2、去消费者 L-M2、删关系 L-M8、枚举漂移 L-M6）+ `test_agent_done.py` 全绿 |
| SSOT-G0 | ✅ 已完成（本批提交） | `ssot_lint` 域 pack 注册表 `DomainPack/DOMAIN_PACKS` + 规则清单 fail-closed 校验（`module.RULES ↔ pack.rules ↔ summary.by_rule/violations/issues`）；identity pack 声明 `IDR-REL-01~08`；保留旧 monkeypatch；`test_ssot_lint.py` 新增 AC-OMC-15/16 覆盖（fake pack 证明新域接入不改通用层） |
| SSOT-G1 | ✅ 已完成（本批提交） | 通用元数据键 `legacy_registry`/`parity_registry`/`write_owners` 接入 `declaration_schema.KNOWN_KEYS`/`validate_declaration`/`declaration_consumers`/`yaml_loader`/`MetaObject`；`legacy_registry.py` 多域配置合并生成 `meta/generated/legacy_registry.json`；`metadata_model_lint` L-M1/L-M2 fail-closed；新增 pre-commit `legacy-registry` hook 与 `agent_done` 检查；`test_ssot_g1_metadata_keys.py` 覆盖未知键/非法枚举/消费者/生成物漂移 |
| SSOT-G2 | ✅ 已完成（本批提交） | §11.3.1 回放对照表落 spec；身份域补缺口：`vendor_account_to_payment_term` 对称关系、`identity_domain.yaml` 3 条 legacy 注册、10 个 `semantic_role` 枚举值与 19 个新增标签（21 字段纳入 `IDR-REL-08`）；`masterdata_relation_lint` 新增 `IDR-REL-07/08` + 账户账期关系校验；`test_ssot_g2_identity_replay.py` 5 项（含删注册/错语义角色故障注入）；`ssot_lint --json` 全量 `ok=true, packs=2, checks=8, violations=0, check_errors=0, objects=17` |
| 收尾修复 | ✅ 已完成（本批提交） | 19 个 `ORG_SCOPE_UNDECLARED` 清零：`goal`/`performance_review`/`assignment_group`/`service_quality_plan` 声明 direct、`expense_claim_allocation` 声明 chain（host=`expense_claim`）、`purchase_pricing_determination` 声明 global；其余 13 个非行归属组织字段（组织域配置/历史、HCM 适用范围、费控配置/支付、信用维度与决策配置）在 `org_scope_exemptions.yaml` 登记理由；`test_service_transition_parity.py` 同步 `expire_rebate_contract` 规则（rules 与 transitions 双向一致）；pre-commit 的 `legacy-registry`/`ssot-lint` 触发范围扩展至全部 schema 与 `identity_domain.yaml`；回归 `935 passed`、`ssot_lint --json` 8 checks 全绿 |

- 验收覆盖：`python -m meta.tools.ssot_lint --json --out ...` → `ok=true, packs=2, checks=8, failed=[], violations=0, check_errors=0, objects=17`（identity `by_rule` 8 条全 0）；`--fast` → `ok=true, checks=8, skipped=7, violations=0`；`legacy_registry --check` 一致（16 条）；`declaration_gate --json` → `{"yaml": [], "consumers": []}`；`metadata_model_lint --json` → `ok=true, 17 objects, 0 violations`；`test.py --file`：`test_ssot_lint.py` / `test_ssot_g1_metadata_keys.py` / `test_ssot_g2_identity_replay.py` / `test_metadata_lifecycle_contract.py` / `test_metadata_model_lint.py` / `test_masterdata_relation_lint.py` / `test_declaration_consumers.py` 全绿。
- 非目标遵守：未新增业务表 / 未触发 DDL 变更；未修改运行时业务语义与权限解析；未重命名或物理删除既有列。
