# 职位、组织与权限的关系研究（M0 专项）

> v1.3 · 2026-12-08 · 性质：**专题研究报告（支撑 M0 / M1 权限边界决策）**
> 变更：v1.3 将 §8.5 任务映射对齐到可执行任务分解（补 M1-0 组织映射），实现细项统一放任务文档、本文件不再展开；v1.1 新增 §8「Q11–Q13 决策专项」；v1.2 补 §8.5 落地映射——发现「有效权限集」现有 **5 份实现**（L0 证据），据此把 P0 统一解析器前置，并将实现落点与任务收敛到规格 §11.7，避免研究文档与规格重复描述。
> 范围：现有平台权限模型；`position` / `org` / `assignment` 与数据权限、审批路由、字段级权限的关系；SAP SF、Workday、Oracle 对照；M1–M3 分阶段建议。
> 不在范围：SSO 与认证、租户隔离、审计合规细则、薪酬脱敏的具体实现。
> 证据规则：本地代码 = L0（直接证据，带路径行号）；厂商官方文档 = L1；社区 / 实施材料 = L2，仅补操作细节；推断一律标「分析判断」。
> 关联：[SAP SF 与 Workday 深度拆解](research-hcm-m0-sap-workday-deep-dive-2026-12-08.md)、[HCM 实施规格 v1.4](spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md)。

---

## 0 一页结论

| 问题 | 结论 |
|---|---|
| 现有数据权限按什么维度 | 只有组织 `org`：`permission_set_dimension_scopes.dimension_code='org'`，可见集 = include − exclude，沿 `parent_id` 递归展开 |
| `position` 参与权限吗 | 不参与数据 / 字段权限；只参与**审批路由**（按 `employees.position` 自由文本匹配） |
| 职位要不要成为权限维度 | M1 不要；M2 若出现「按职位树看人」需求，以**显式 scope 维度**接入，禁止在 `position` 表挂权限规则 |
| `org` 与 `org_unit` 什么关系 | 安全域与人事域分离：`org` 继续做唯一授权载体；`org_unit` 只建映射，不复制权限、不另建一套安全组织 |
| 任职变动是否自动改权限 | 不应由业务命令隐式改；M2 起由授权投影按生效日计算（行业通行做法），并保留显式例外与审计（见 §8.1） |
| 最大风险 | ①「职位 = 权限」的隐式绑定；② `org` / `org_unit` 双树导致可见范围漂移；③ 有效权限集存在 **5 处**语义不同的实现（见 §8.5），Q11/Q13 前必须先收敛 |

---

## 1 现有平台权限模型（L0 证据）

### 1.1 授权主链路

| 层 | 载体 | 证据 |
|---|---|---|
| 权限点 | `permissions.code` | `meta/services/auth_provider.py:255-266` |
| 权限集（角色） | `permission_sets` + `permission_set_permissions` | 同上 |
| 用户授权 | `user_permission_sets` | `auth_provider.py:255-260` |
| 组织授权 | `org_permission_sets`，沿组织祖先链下发给子组织成员 | `permission_service.py:79-110` |
| 行级范围 | `permission_set_dimension_scopes(dimension_code, dimension_values, scope_mode, inherit_children)` | `org_scope_service.py:289-316` |
| 字段级 | `field_permissions.is_masked` | `permission_resolver._check_field_mask:523-567`；另有注解式 `FieldPermissionChecker.get_hidden_fields:58-80` |
| 执行开关 | `off / compat / enforce` 三态 | `org_scope_service.py:56-79` |

模型本质是「**权限集 × 动作码**」，不是 SF 的「角色 × 目标人群 × 动作」，也没有 Workday 的「安全域」概念。

### 1.2 行级可见范围怎么算

- 可见 org 集 = 权限集范围 include − exclude；管理员返回 `None` 表示全量（`org_scope_service.py:84-105`）。
- 明确规则：**主组织不参与授权**，只是默认上下文（`org_scope_service.py:98-101`）。
- `inherit_children` 为真时调用 `expand_subtree`，用 `WITH RECURSIVE` 沿 `parent_id` 展开（`:139`）。
- 读写在 `org_scope_interceptor.py:62-131` 注入 WHERE 并做写校验；`employee` 资源的 scope 声明为 `mode: direct, field: org_id`（`meta/schemas/employee.yaml:76-79`）。

### 1.3 单一事实问题：有效权限集有 5 处实现

| 实现 | 口径 | 位置 |
|---|---|---|
| `auth_provider._get_user_permission_sets` | `user_permission_sets` ∪ `org_permission_sets(有效组织)` | `auth_provider.py:250-266` |
| `permission_service.get_user_permission_sets` | **仅** `org_permission_sets`（经个人组织） | `permission_service.py:86-99` |
| `data_permission_interceptor` | 仅 `org_permission_sets`（经 `OrgService`） | `data_permission_interceptor.py:382-400` |
| `write_scope_interceptor` | 同 3，结果缓存进 `g` | `write_scope_interceptor.py:2241-2257` |
| `runtime_dimension_resolver` | 直接 join `org_members`，**不含祖先链** | `runtime_dimension_resolver.py:294-310` |

后果：同一用户在不同入口可能得到不同角色集——直接授权（`user_permission_sets`）在部分路径失效，运行时维度解析又漏掉父组织授权。这是权限域自身的单一事实缺口，必须在 Q11/Q13 之前收敛为 `permission_grant_resolver`（P0，见 §8.5）。

### 1.4 组织现状

- `orgs`：`org_type` 限定 `department / team / division / company`，`parent_id` 自引用，`manager_id` 无外键（`generated_schema.sql:4375-4385`）。
- 无闭包表：祖先链逐级查询（`meta/core/org_scope.py:32-49`），链表越长 N+1 越明显。
- 成员表 `org_members(user_id, org_id, is_manager)`；`is_manager` 已废弃（`org_service.py:187-196`）。
- `org -> party` 已有镜像服务（`org_party_mirror_service.py:29,83`）；`resource_group.org_unit_id` 是现有唯一的 `org_unit` 命名（`resource_group.yaml:272-276`），**不存在独立安全组织表**。

### 1.5 职位现状

- `employees.position` 是自由文本，明确「首期不建岗位主数据」（`employee.yaml:292-298`）；`job_grade` 同为文本。
- 无 `positions` / `assignments` 表（`generated_schema.sql` 无 DDL）。
- 审批路由 `@register('position')` 按 `employees.position IN (...)` 匹配（`meta/core/task_assignee_resolver.py:241-271`）；`job_level` 同理由 `employees.job_grade` 解析（`:274-290`）。
- 结论：当前「职位」只影响**谁审批**，不影响**谁能看/改哪些数据**。

---

## 2 头部产品对照

### 2.1 SAP SuccessFactors EC

- RBP = 权限角色 × 权限组 × 动作；权限组同时充当 Granted Users 与 Target Population（L2：[AltaFlux](https://www.altaflux.com/blog/understanding-sap-successfactors-role-based-permissions)）。
- Target Population 的常见维度是 department / division / location / job code 等；启用 Position Management 后，额外支持「granted user 职位之下 N 层」「positionMatrixRelationship」等职位规则（L2：[OpenExamPrep](https://open-exam-prep.com/study-guides/sap-sf-employee-central/position-management-setup/enabling-position-management-permissions)）。
- 关键：职位是**目标人群的一种可选规则**，权限仍挂在角色上，职位本身不携带权限。

### 2.2 Workday HCM

- Sup Org 同时承担安全角色继承、BP 路由、汇报可见性（详见深挖报告 §3.1，L1：[Workday FAQ](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/lbp1497996450514.html)）。
- 角色可直接分配给 worker 的 **Position 或 Job**（L1：[Role-Based Security](https://doc.workday.com/workday-education/en-us/course-manuals/security-for-administrators/role-based-security.html)）。
- 实施口径：角色按职位分配，换人时角色随职位转移（L2：[Invisors](https://blog.invisors.com/blog/workday-security-groups-choosing-the-right-model-for-your-growing-business)）；同时有 constrained access，只能看该组织成员的数据。
- 关键：职位是**角色的挂载点**（seat-based），人走权限留；一人多任职时必须指定哪条 Job 承载角色。

### 2.3 Oracle Fusion HCM

- 数据角色（job / abstract role）+ 安全配置文件（organization / position / person / job / LDG）组合授权（L1：[Security Profiles](https://docs.oracle.com/en/cloud/saas/human-resources/faqbs/security-profiles.html)）。
- 可按 position hierarchy 设 top position 圈人；person 记录也可按职位层级保护（L1：[Securing Person Records by Position](http://docs.oracle.com/cd/E29505_01/fusionapps.1111/e20378/F648750AN1AEC8.htm)）。
- 关键：职位是与组织**并列的独立安全维度**，不是职位表自带的属性规则。

### 2.4 横向对照

| 维度 | SF EC | Workday | Oracle | 我们的现状 | 建议 |
|---|---|---|---|---|---|
| 组织 | 多套 foundation object + 目标人群 | Sup Org 强制、唯一 | Organization security profile | `org` 唯一维度 | 保持不变 |
| 职位 | 目标人群可选规则 | 角色挂 Position / Job | Position security profile | 自由文本，仅审批路由 | M2 作为可选 scope 维度 |
| 权限载体 | 角色 × 人群 | 安全域 + 安全组 | 数据角色 × profile | 权限集 × 动作 | 规则不落在 position 表 |
| 任职 | Job Info 生效行 | Job 事件流 | Assignment | 待建（M1） | 不自动改权限 |
| 字段级 | 对象字段 view/edit | 域 + 段 | 属性级 | `field_permissions` | 不按职位做隐式脱敏 |

---

## 3 三种可选关系模型

| 模型 | 定义 | 优点 | 代价 / 风险 | 适用 |
|---|---|---|---|---|
| A. 组织唯一（现状延续） | 授权只认 `org`；position / assignment 只做业务主数据与审批路由 | 零改造；边界清晰；M1 可立即落地 | 无法表达「按职位树看下属」「按职位交接角色」 | **M1** |
| B. 职位作为 scope 维度（Oracle 式） | 新增 `dimension_code='position'`，按职位树展开，与 org 范围取交集 | 不改角色模型；可组合「org ∩ position」 | 需维度解析器与资源映射；一人多任职需规定以 primary assignment 为准；职位树可编辑会带来提权风险 | M2（按需，只读） |
| C. 席位绑定角色（Workday 式） | 角色挂 `position`（席位），任职只决定「谁在席」 | 交接稳定；人走权限留；权限与职责一致 | 调岗需同事务处理绑定回收；多任职需限制仅 primary 触发；历史追溯复杂 | M3 试点 |
| C′. 任职绑定（不推荐） | 角色直接挂 `assignment` | 实现直观 | 一人多任职归属不清；人走权限走，交接期出现空窗；与 transfer 强耦合 | 仅临时 / 代理授权（`assignment_permission_grant`） |

推荐：**M1 = A；M2 = B（有明确需求才做，且只读）；M3 = C，不做 C′ 的长期绑定**——临时 / 代理走带到期日的 `assignment_permission_grant`，不在店长 / HRBP / 财务 BP 等交接频繁岗位上使用。

---

## 4 推荐落地（分阶段）

### 4.1 M1（与当前规格同步，不改授权模型）

1. `org` 保持唯一授权载体；新增 `org_unit_security_org(org_unit_id, org_id)` 映射表（或 `org_unit.security_org_id`），回填后做 1:1 校验。
2. `assignment` 只承载业务事实，**M1 不产生权限副作用**：`transfer / terminate` 不写 `org_members`、`user_permission_sets`、`org_permission_sets`；成员只做对账（§11.7 M1-1）。
3. `org_members` 仍是授权读取源；例外只建模 `security_member_exception`（落表 + API，不接线）。
4. 审批路由保留 `employees.position` 字符串并标记 legacy；M2 切到 `assignment.position_id`。
5. **P0 前置**：统一「有效权限集」计算（消除 §1.3 的 5 处实现），先影子比对再切调用点，并加静态禁令测试。

### 4.2 M2（成员投影 + 可选职位只读维度）

1. 成员改为「primary assignment 派生 ∪ 显式例外」，`org_members` 降为投影；投影服务在 hire / transfer / terminate **同事务**写入，开关 `legacy|shadow|projection`，shadow 连续 7 个工作日差异为 0 才切。
2. 维度注册走 `dimension_object_mapping.yaml`（数据而非代码 map），引擎按配置读 `parent_field`；职位维度只读，且与 org 条件取交集。
3. 职位维度前置：Q8 ≠ `disabled`；`reports_to_position_id` 非空率 ≥ 95%。
4. 缓存失效：assignment 生效、职位汇报关系变更时失效 scope 缓存。

### 4.3 M3（席位绑定 + 临时授权，可选）

1. `position_permission_sets`（`position.yaml` forward `many_to_many`，由 schema 生成器出 DDL）；`assignment_permission_grant`（一等 BO，带 `expires_at` / `reason` / `approved_by`）。
2. 与 `transfer` 同事务：旧 position 绑定随席位保留，新 assignment 默认不继承；只有 primary assignment 可触发席位角色。
3. 必须有 break-glass 与审计；禁止用「临时加组织」模拟代理 / 项目授权。

---

## 5 单一事实审视（权限域）

| 事实 | 现有 / 拟有载体 | 权威源 | 派生规则与禁令 | 校验 |
|---|---|---|---|---|
| 安全成员关系 | `org_members` / 未来 `assignment` | M1 期 `org_members`；M2 起 `assignment` + 例外 | M2 起由投影服务在同一生命周期事务派生；例外只走 `security_member_exception`；禁止旁路加人 | 对账作业 + 投影一致性 |
| 组织授权 | `org_permission_sets` | `org_permission_sets` | 只沿 org 祖先链继承；`org_unit` 不得挂权限 | 授权快照对比 |
| 有效权限集 | 5 处实现（见 §8.5） | 统一解析器 `permission_grant_resolver` | 只允许一处计算（L0），其余全部调用；禁止再直查授权表 | 影子逐用户比对 + 静态禁令测试 |
| 行级范围 | `dimension_scopes` + interceptor | `permission_set_dimension_scopes` | 只由 scope service 展开；禁止在业务 SQL 手写 org 树 | scope 单元测试 |
| 职位 | `employees.position` 文本 / 未来 `position_id` | `position` 主数据（M2） | 文本只做展示；审批路由切 ID 后禁用文本匹配 | 文本→ID 覆盖率 |
| 组织树 | `orgs.parent_id` / `org_unit.parent_id` | 安全 = `org`；人事 = `org_unit` | 两树只映射不互写；禁止双写 parent | 映射 1:1 校验 |
| 角色挂载 | `permission_sets` / 未来 `position_permission_sets` / `assignment_permission_grant` | 席位绑定 = `position_permission_sets`；临时 = `assignment_permission_grant` | 禁止同一角色同时按人与按任职授权；禁止用临时加组织模拟代理 | 绑定冲突检查 + 到期检查 |

补充：`employee_data_scopes` 已有 `self / department / department_tree / organization` 模板（`employee_data_scope.yaml:30-49`），但未接入 org 授权链路（`condition_permission_service.py:1175-1185`）。M2 引入职位维度时**不要复活这套模板作为第二套机制**，统一走维度 scope。

---

## 6 缺口与改造点

| # | 缺口 | 位置 | 改造 |
|---|---|---|---|
| 1 | 有效权限集多实现（共 5 处） | `auth_provider.py:250` / `permission_service.py:86` / `data_permission_interceptor.py:382` / `write_scope_interceptor.py:2241` / `runtime_dimension_resolver.py:294` | 先抽 L0 统一解析器（P0 前置），影子比对 0 差异后切 5 处调用点 |
| 2 | scope 读取器硬编码 org | `org_scope_service.py:299` | 维度注册表 + 按维度解析 |
| 3 | 祖先链逐级查询 | `org_scope.py:32-49` | 闭包或缓存（M2 视树深评估） |
| 4 | position 仅自由文本 | `employee.yaml:292`、`task_assignee_resolver.py:241` | M2 切 `position_id`，保留文本展示 |
| 5 | 无 org_unit ↔ 安全组织映射 | 无表 | 新增映射表 + 回填 + 1:1 校验 |
| 6 | 无任职级授权载体 | 无表 | M3 才建，不提前抽象 |
| 7 | 字段级两套实现 | `permission_resolver` / `FieldPermissionChecker` | 至少明确主路径，避免同字段两套判定 |

---

## 7 待拍板（建议增补到规格 §9）

| # | 问题 | 选项 | 默认建议 | 影响 |
|---|---|---|---|---|
| Q11 | 安全成员是否由 primary assignment 派生 | 否 / 定时派生 / 实时派生 | M1 对账；M2 派生 + 显式例外（§8.1） | 调岗是否即时改变数据可见范围 |
| Q12 | 是否引入 position scope 维度 | 不引入 / 只读 / 读写 | 不默认；M2 只读、与 org 取交集（§8.2） | 职位树维护、缓存与提权风险 |
| Q13 | 是否采用任职绑定角色 | 不做 / 试点 / 全面 | 席位（position）绑定 M3 试点；assignment 仅临时授权（§8.3） | transfer 事务复杂度与审计要求 |

---

## 8 决策专项：Q11–Q13 的头部证据与建议

### 8.1 Q11 安全成员是否由 primary assignment 派生

| 产品 | 做法 | 生效方式 | 证据 |
|---|---|---|---|
| Workday | 角色挂在 position 上，不挂人；换岗不保留旧职位角色，新人到岗自动获得该职位全部角色 | 随 Change Job 流程生效 | L1 |
| SF EC | 动态权限组按 Job Info 规则（部门 / 地点 / job code 等）圈人；员工数据变更触发动态组刷新，再刷新授权 | 两组异步作业，分钟级延迟 | L2 |
| Oracle | 人员范围由 assignment / 职位层级决定；person security profile 的经理层级可选 Person 级或 Assignment 级 | 登录时动态求值 | L1 |

共同点：三家都**没有手工维护的安全成员表**，安全成员是任职 / 职位数据的投影。
差异：SF 异步刷新、Workday 随业务流程即时变更、Oracle 查询时动态求值。

对我们的判断：
- `org_members` 前身是 `user_group_members`（v072 改名），本质是用户分组，不是 HCM 成员；与 `employees.org_id` 已存在漂移风险。
- 目标态应派生，但不建议 M1 直接切：回填期 `assignment.position_id` 可空、`employees` 仍是主读路径，直接派生会把权限变更耦合进 `transfer` 事务，回滚范围过大。

建议：
1. **M1**：`org_members` 仍是授权源；新增每日对账（`org_members` vs primary assignment 的组织），差异告警，不自动改。
2. **M2**：切换为「primary assignment 派生 ∪ 显式例外」；例外表 `security_member_exception(user_id, org_id, reason, expires_at)` 覆盖管理员、审计、外部协作等非任职成员。
3. **生效语义**：按 `assignment.effective_start_date` 到期生效；交接期可提前 N 天授予新组织只读，旧组织保留到生效日 + 1 天，避免空窗。
4. **粒度收敛到人**：Oracle 明确「不能只开放某人的某条 assignment」[13]。因此职位 / 组织范围命中一人后，应可见其全部任职，不要按单条 assignment 切分可见性。

### 8.2 Q12 是否引入 position scope 维度

| 产品 | 职位在权限中的角色 | 证据 |
|---|---|---|
| Oracle | 一等安全维度：position security profile + position hierarchy 的 top position | L1 |
| SF EC | 目标人群的可选规则：职位层级 N 层、positionMatrixRelationship；仅在启用 Position Management 时可用 | L2 |
| Workday | 主要是角色挂载点；数据范围仍以 Sup Org 为主 | L1 |

判断：
- 职位作为 scope 维度有 Oracle 这个强先例，但不是行业默认；SF 也把它限制在 Position Management 开启时。
- 依赖 Q8：`position_mode=disabled` 时无法引入；`optional` 时大量人员无 position，维度会漏人。
- 规格 §3.4 已补 `reports_to_position_id`（M1 可空、自引用）；启用前要求非空率 ≥ 95%，否则职位树断开会导致「看不全下属」。
- 引擎侧还有一处硬编码：`permission_dimension_engine.py:155` 固定用 `parent_id` 展开子树，必须改为按 mapping 读 `parent_field`，否则字段加了也不生效。

建议：
1. **默认不引入**；触发条件 = 明确出现「按职位树看下属 / 按职位看同岗人员」需求，且 Q8 ≠ disabled。
2. 引入时只做**只读**：职位维度与 org **取交集**，不能替代 org；写权限仍按 org。
3. 维度注册只写 `dimension_object_mapping.yaml`（`parent_field=reports_to_position_id`、`read_only=true`），不写代码分支。
4. 人员命中后遵循 §8.1 第 4 条：可见整人，不按单条任职切分。

### 8.3 Q13 是否任职绑定角色

| 产品 | 模型 | 换岗行为 | 证据 |
|---|---|---|---|
| Workday（Position Management） | 角色挂 position，席位继承 | 旧席位角色留在职位上，新人到岗继承；本人到新职位获得新角色 | L1 |
| Workday（Job Management） | 角色可挂 job，可配置随人转移 | 默认可能移除旧组织角色；可用 Copy Role Assignments 复制 | L1 |
| SF EC | 不做席位绑定；权限组按人 + 目标人群 | 人员数据变化 → 动态组刷新 | L2 |

判断：
- 「任职绑定」这个说法不准确：Workday 绑的是 **position（席位）**，不是 assignment（占用段）。席位绑定的价值正是「人走权限留」。
- 绑 assignment 会让一人多任职时角色归属不清，且转岗回收逻辑复杂。

建议：
1. 分两类，不合并：
   - **席位角色** `position_permission_sets(position_id, permission_set_id)`：默认形态，M3 试点（店长、HRBP、财务 BP）。绑定本身是配置而非时间事实，不做 `effective_from/to`（时序由 `position` 自身承载，避免第二套时间事实）。
   - **临时 / 代理授权** `assignment_permission_grant(assignment_id, permission_set_id, expires_at, reason, approved_by)`：休假代理、项目角色，必须带到期日与审批。
2. `transfer` 同事务处理：旧 position 绑定随席位保留、不随人走；新 assignment **默认不继承**，需要时走显式复制动作。
3. 一人多任职：只有 primary assignment 可触发席位角色；secondary / secondment 仅可拿临时授权。
4. 不做「按人复制角色」的默认逻辑，避免权限扩散；需要复制时走显式服务步骤（对标 Workday Copy Role Assignments）。

### 8.4 联动与推荐结论

| 决策 | 建议 | 时点 | 前置依赖 | 主要风险 |
|---|---|---|---|---|
| Q11 | 派生（含例外表），M1 先对账 | M2 | assignment 回填完整 | 转岗即时扩权 |
| Q12 | 不默认引入；只读、与 org 取交集 | M2 按需 | Q8 ≠ disabled + 职位树 | 维度漏人、提权 |
| Q13 | 席位绑定为主，assignment 仅临时授权 | M3 试点 | position 主数据 | 多任职归属、回收遗漏 |

顺序不要倒：Q11 统一成员口径是地基 → Q12 的职位维度才有意义 → Q13 的席位角色依赖前两者。若 Q11 不做，Q12/Q13 都会建在会漂移的成员数据上。

### 8.5 落地映射（实现细节见规格 §11.7）

复核代码时发现一个比 Q11–Q13 更靠前的阻塞项：**「用户有效权限集」当前有 5 份实现**，且语义互不一致：

| # | 位置 | 口径差异 |
|---|---|---|
| 1 | `meta/services/auth_provider.py:250-266` | 用户直授 ∪ 组织授权（含祖先链） |
| 2 | `meta/services/permission_service.py:86-99` | 仅组织（经个人组织） |
| 3 | `meta/core/interceptors/data_permission_interceptor.py:382-400` | 仅组织（经 `OrgService.get_user_effective_org_ids`） |
| 4 | `meta/core/interceptors/write_scope_interceptor.py:2241-2257` | 同 3，结果缓存进 `g` |
| 5 | `meta/core/runtime_dimension_resolver.py:294-310` | 直接 join `org_members`，**不含祖先链** |

结论：Q11/Q13 每新增一个授权来源，若不先收敛，就会变成第 6、第 7 份实现。因此把 **P0 统一解析器** 列为独立前置任务，先做影子比对再切调用点。

| 建议 | 规格落点 | 任务 ID |
|---|---|---|
| P0 统一有效权限集解析 | `meta/core/permission_grant_resolver.py` | §11.7 P0-1 / P0-2；任务 P0-1a–P0-2b |
| Q11 成员派生 + 例外 | `org_unit.security_org_id` + `org_members` 增列 + `security_member_exception` + 投影服务 | §11.7 M1-0/M1-1/M1-2、M2-1/M2-2 |
| Q12 职位只读维度 | `dimension_object_mapping.yaml` + 引擎 `parent_field` | §11.7 M3-1 |
| Q13 席位绑定 + 临时授权 | `position.yaml` association + `assignment_permission_grant.yaml` | §11.7 M3-2 |

完整任务卡（改动文件、依赖闸门、验收命令、回滚）见 [权限投影与席位绑定任务分解](tasks-hcm-permission-projection-2026-12-08.md)。

补充约束（元数据驱动）：
- 新增两张表必须以 YAML 建模：`security_member_exception`、`assignment_permission_grant`；`position_permission_sets` 作为 `position.yaml` 的 forward `many_to_many` 由 schema 生成器出 DDL（现有 `org_permission_sets` 是 `reverse_many_to_many` 的历史遗留、未进生成器，不复制该做法）。
- 职位维度不得写代码分支：`permission_dimension_engine.expand_generic_dimension_subtree` 当前硬编码 `parent_id`（`meta/services/permission_dimension_engine.py:155`），需扩展为按 mapping 读 `parent_field`，否则 `reports_to_position_id` 无法展开。
- 成员投影只允许一个写入者，且与 hire/transfer/terminate 同事务；禁止 `org_service.add_member` 与 `user_api` 旁路写入（现状见 `meta/api/user_api.py:420-428`）。

---

## 9 证据来源

本地（L0）：
- `meta/services/org_scope_service.py:56-105, 289-316`
- `meta/services/permission_service.py:79-110`
- `meta/services/auth_provider.py:250-266`
- `meta/core/interceptors/data_permission_interceptor.py:382-400`
- `meta/core/interceptors/write_scope_interceptor.py:2241-2257`
- `meta/core/runtime_dimension_resolver.py:294-310`
- `meta/core/org_scope.py:32-61`
- `meta/core/task_assignee_resolver.py:241-290`
- `meta/services/permission_dimension_engine.py:140-160`（子树展开硬编码 `parent_id`）
- `meta/schemas/employee.yaml:76-79, 292-298`；`meta/schemas/org_member.yaml`；`meta/schemas/org_scope_exemptions.yaml`（现有例外表，语义是校验豁免，**不是**成员例外，勿复用）
- `meta/schemas/permission_set.yaml:193-248`（`through` 关联声明）；`meta/schemas/dimension_object_mapping.yaml`
- `meta/api/user_api.py:420-428`（创建用户时手工加成员）
- `generated_schema.sql:4375-4385`（`orgs`）、`4411-4418`（`org_members`）

外部（L1 / L2）：
- [SAP SF Role-Based Permissions（L2）](https://www.altaflux.com/blog/understanding-sap-successfactors-role-based-permissions)
- [SF Position Management 权限规则（L2）](https://open-exam-prep.com/study-guides/sap-sf-employee-central/position-management-setup/enabling-position-management-permissions)
- [Workday Role-Based Security（L1）](https://doc.workday.com/workday-education/en-us/course-manuals/security-for-administrators/role-based-security.html)
- [Workday Sup Org 与 Staffing（L1）](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/lbp1497996450514.html)
- [Workday 安全组模型（L2）](https://blog.invisors.com/blog/workday-security-groups-choosing-the-right-model-for-your-growing-business)
- [Oracle Security Profiles（L1）](https://docs.oracle.com/en/cloud/saas/human-resources/faqbs/security-profiles.html)
- [Oracle 按职位保护人员记录（L1）](http://docs.oracle.com/cd/E29505_01/fusionapps.1111/e20378/F648750AN1AEC8.htm)