# 主数据身份与角色模型单一事实规格（Identity & Role SSOT，2026-12-22）

> 状态：v1.6（2026-12-22 P0/P1/P2 已实施：legacy 字段 deprecated 标记、读路径 helper 统一、schema-true 夹具与性能基线收口，见 §7）
> 说明：本版在 v1.0 对象模型/合并设计基础上，从“元数据模型驱动”视角补充规则载体、生成器消费方、声明门禁与 schema-true 测试要求（见 §6）
> 范围：`party`、`party_relation`、`customer_account`、`vendor_account`、`carrier`、`person_profile`、`employee`、`user`、`resource` 的身份/角色分层、主体约束与 party 合并解析
> 非目标：不重做治理元数据（`master_data_profile`/scope/registry）；不物理合并 `org`/`org_unit`（遵循 OD 统一规格）；不在本规格直接实施数据库迁移
> 上游依据：
> - `docs/specs/research-masterdata-identity-role-head-products-2026-12-22.md`
> - `docs/specs/spec-masterdata-domain-ssot-2026-12-22.md`（MD-ID / MD-REL / MD-ORG）
> - `docs/specs/spec-org-domain-unification-2026-12-18.md`
> - 现有能力：`meta/core/master_data_merge.py`、`meta/services/party_account_service.py`、`meta/services/party_address_service.py`
> 基线提交：`956f423b`（本规格为设计文档，不改运行时代码）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 身份层与角色层必须彻底分开：
   - party 是外部/内部往来主体的唯一身份锚；
   - party_relation 是“我方组织(party1) × 对方 party(party2) × role × le_org”的关系实例，
     不另造 party_id 列、不复制主体身份字段；
   - customer_account / vendor_account 是 party_relation 上的业务关系账户（条款/税/付款/价目表），
     必须通过显式 relation_id 解析到 party_relation.party2_id；
   - carrier / employee / resource 是角色/可排程对象，必须显式绑定唯一主体。
2. 当前 P0 级单一事实缺陷（必须先修）：
   - schema 中 party_relations 只有 party1_id / party2_id，无 party_id；
     但 party_account_service 与 master_data_merge 的 4 处 SQL 查询 party_id，
     且测试 fixture 自建 party_id 列掩盖了该漂移；
   - 该漂移导致真实 schema 下账户关系校验失败、孤儿巡检静默跳过、合并引用计划错误/漏迁。
3. 身份与字段所有权：
   - customer_account.name / vendor_account.name / carrier.name/code / employee.name /
     user.display_name 只能是 party/person 的只读快照或业务别名，禁止成为独立身份真源；
   - 角色对象新增关系必须声明；relation_id 这类应用层引用必须显式声明 enforcement=application。
4. 人员链固定为：party -> person_profile(1:1) -> employee(worker 角色)；
   user 是安全账号，必须绑定 party；employee.user_id 仅作为可选关联；
   employee 名称、邮箱等身份字段来自 party/person_profile，不独立维护；
   project.manager_user_id 明确为系统负责人账号，业务负责人另按 employee/组织角色定义。
5. resource 是“可排程角色”，不是新身份主体：
   - resource_kind + 唯一主体关系（employee/equipment/vendor_account/location/
     external_worker/transport_equipment_group）；
   - 禁止 party_id/person_ref/external_worker_id 等多主体字段并行；
   - resource.code/name 为角色显示标签，不作为主体身份。
6. party 合并沿用并升级现有 master_data_merge：
   - 保持 preview -> approve -> execute -> unmerge/审计 流程与 uid_alias；
   - 修复 party2_id 查询；
   - 所有指向 party/party_relation/person_profile 的表必须进入 merge redirect 注册表
     或登记显式豁免（当前仅 4 张 party 表 + 若干 person 表，缺 carrier/user/resource 等）；
   - 合并前自动创建/匹配目标 party_relation；双账户冲突不静默覆盖，返回冲突计划；
   - 合并后源 party 禁止写入；读路径统一 resolve_party_id；交易历史不重写；
   - 合并/拆分必须覆盖全部角色引用并输出审计证据。
7. 测试与门禁：
   - 单测 fixture 不得手写与 schema 不一致的列；身份/角色表测试必须使用 schema-true DDL；
   - 新增 schema↔service SQL 列契约检查（至少覆盖 party/role/merge 路径）；
   - 新增 merge 仿真测试：party A/B + 账户/员工/用户/资源/承运商/地址/关系，验证
     redirect、alias、写拦截、冲突计划、回滚/重跑与审计；
   - 新增 relation 声明检查（role->party、party_relation->party1/party2、person_profile->party、
     user->party、resource subject 互斥）。
8. 分批实施：
   - P0：补元数据模型关系契约（enforcement/role_constraint/target_constraint/merge_policy/
     snapshot_source/subject_policy）与声明门禁，再修 party_relations.party_id 漂移；
   - P0：角色主体关系声明、name/code 快照标注、resource 主体约束；
   - P1：merge redirect 注册表由元数据生成并全量覆盖 + 验证/写拦截/冲突处理；
   - P1：person/employee/user 链收敛与 party merge 仿真回归；
   - P2：历史字段/重复关系清理与查询统一。
9. 元数据模型驱动红线：
   - 引用/迁移表清单、角色约束、资源主体矩阵、快照字段、合并策略不得在 Python 中另写一套；
   - 统一由 schema YAML / meta/config 声明，经 declaration 门禁校验，由 sync_schema/guard_registry/
     merge registry 生成器/UI/测试 fixture 共同消费；新增元数据键必须注册 consumers 与测试。
```

---

## 1. 现状单一事实模型审视

### 1.1 当前对象与关系基线

| 对象 | 表 | 当前身份/主体字段 | 当前声明关系 | 问题摘要 |
|---|---|---|---|---|
| `party` | `parties` | `id, code, name, party_type, source, org_id, merged_into_party_id, status` | `party_to_org -> org` | 身份锚清晰；合并字段存在但依赖引用未全覆盖 |
| `party_relation` | `party_relations` | `id, party1_id, party2_id, role, internal_mark, le_org_id, group_id, status` | 4 条：party1/party2→party、le_org→org、group→party_group | 设计正确；但服务 SQL 查询不存在的 `party_id` |
| `customer_account` | `customer_accounts` | `relation_id, name, description, tax/payment/rate_table...` | 只有 tax/payment/rate_table；无 relation_id 声明 | 身份/关系未显式建模；`name` 为身份复制 |
| `vendor_account` | `vendor_accounts` | `relation_id, name, description, ...` | 只有 tax/location；无 relation_id 声明 | 同上 |
| `carrier` | `carriers` | `party_id, code, name, default_currency_id...` | `carrier_to_party`（cardinality 被解析为 `61`） | 基数损坏；名称/编码复制身份 |
| `person_profile` | `person_profiles` | `id, party_id, mobile, email` | 无 | 1:1 party 扩展未声明关系 |
| `employee` | `employees` | `employee_no, name, person_profile_id, user_id, org_id, location_id, supplier_party_id, manager_employee_id...` | 6 条关系 | 名称复制身份；用户/人员链仅部分声明 |
| `user` | `users` | `username, email, party_id, primary_org_id, display_name...` | 无 | 身份绑定未声明；display_name/email 归属不清 |
| `resource` | `resources` | `resource_kind, resource_role, party_id, external_worker_id, person_ref, transport_equipment_group_id, location_id...` | 7 条（org/location/party/person_profile/uom/calendar/transport_group） | 多主体字段并行；无 employee/equipment/vendor 关系；无互斥约束 |

### 1.2 P0 阻塞级发现：`party_relations.party_id` 模型漂移

这是当前身份/角色单一事实最严重的缺陷：

1. **Schema 真源**：`meta/schemas/party_relation.yaml` 及生成的 `generated_schema_pg.sql` 中，
   `party_relations` 只有 `party1_id`、`party2_id`，没有 `party_id`。
   - 语义：`party1_id` = 我方内部组织；`party2_id` = 对方 party；`role` 区分 customer/vendor。
2. **服务代码假定了不存在的列**：
   - `meta/services/party_account_service.py`：`SELECT id, role, party_id FROM party_relations WHERE id = ?`；
   - `meta/core/master_data_merge.py`：`_target_relation_id`、`_plan_party_references`、
     `_migrate_party_references`、`_verify_merge_consistency` 中 4 处 `party_id` 查询。
3. **影响**：
   - 在真实 schema 上，`PartyAccountService.assert_relation_role` 直接报列不存在；
   - `find_orphans` 的 `try/except 表尚未部署时跳过` 会吞掉异常 → 孤儿巡检静默返回 clean（假阴性）；
   - `master_data_merge` 的 `_try_query` 把查询失败当 `None` → 迁移计划报告 `not_present`/漏行，
     客户/供应商账户可能被静默跳过；
   - `_target_relation_id` 永远找不到目标关系 → 账户迁移被标为 `target_relation_missing`。
4. **测试放大了漂移**：
   - `meta/tests/service/party/test_party_account_consistency.py`、
     `meta/tests/service/master/test_master_data_merge.py` 等 fixture 自建了
     `party_relations(party_id ...)`，所以单测通过但真实 schema 失败。
   - 这违反“schema 是对象模型真源、测试使用 schema-true 模型”的单一事实原则。
5. **正确口径（本规格拍板）**：
   - 不新增 `party_relations.party_id`；
   - 所有查询统一使用 `party2_id` 解析外部对手，`party1_id` 解析我方组织；
   - `customer_account/vendor_account.relation_id -> party_relations.id` 保持应用层约束
     （FR-005 明确不建 DB 外键），但必须在 relation 元数据中显式声明
     `enforcement: application` 并保留唯一性/孤儿巡检；
   - 所有相关测试 fixture 必须使用 `party1_id/party2_id` 真列；
   - 增加静态/SQL 列契约测试，禁止服务查询不存在的列。

### 1.3 其他身份/角色单一事实问题

#### A. 角色/账户与 party 的字段复制

- `customer_account.name`、`vendor_account.name` 与 `party.name` 可能双写；
- `carrier.code/name` 与 `party.code/name` 双写；
- `employee.name` 与 `person_profile/party.name` 双写；
- `user.display_name/email` 与 party/person_profile 联系信息语义重叠；
- `resource.code/name` 与主体（employee/equipment/party）显示名重复。

**规则**：身份字段只能由 party（自然人经 person_profile）写入；角色对象如需冗余展示，
必须标注 `snapshot_source` 并定义为只读投影/同事务同步；姓名/编码不以角色字段参与业务唯一性或对外接口真源。

#### B. 角色与主体关系声明缺失/错误

- `customer_account` / `vendor_account` 的 `relation_id` 没有 relation 声明；
- `person_profile.party_id`、`user.party_id`、`user.primary_org_id` 无 relation；
- `resource.external_worker_id` 无 relation；
- `carrier_to_party.cardinality` 被 YAML 解析为 `61`；
- `resource_group_to_org_unit` 名实不符（属于组织关系问题，遵循 OD 规格）。

#### C. Resource 主体语义

- 当前 `resource_kind` 可能为 `person`/`external` 等；
- 字段同时存在 `party_id`、`person_ref`、`external_worker_id`、`transport_equipment_group_id`；
- 没有 `employee_id`、`equipment_id`、`vendor_account_id` 的显式主体关系；
- 服务层 `resource_capability_guard` 只对 `person/external` 类型解析 holder party；
- 无数据库/服务级“单主体互斥”约束，容易出现同一资源同时挂 party 和 person_ref 或指向错误主体。

#### D. 人员/账号链

- 期望链：`party -> person_profile (1:1) -> employee`，`user -> party`；
- 实际：
  - person_profile 与 party 的关系未声明；
  - user.party_id 与 primary_org_id 未声明关系；
  - employee 直接存 `name`、`user_id`、`supplier_party_id`、`manager_employee_id`；
  - project.manager_user_id 指向 user，而 store_profile.manager_employee_id 指向 employee，
    org 负责人遵循 OD 的 org_role_assignment；
  - 不同对象对“负责人”类型不一致，容易围绕 user/employee/party 互相猜。

#### E. Party 合并覆盖不足

现有 `master_data_merge` 已具备：
- `validate_merge` / `preview_merge` / `execute_merge` / `execute_unmerge`；
- uid alias（`collab_identity_alias`）、party 状态 inactive + `merged_into_party_id`；
- 合并引用计划、冲突检测（地址/税号/关系账户）、租户一致性/审计/1:1 person_profile 校验；
- 禁止 employee/external_worker 直接合并，人员合并只在 party 级执行。

但存在单一事实缺口：
1. `party_id` 列漂移导致 party 账户引用计划/迁移失效；
2. `PARTY_REFERENCE_TABLES` 仅覆盖 `party_addresses`、`party_tax_registrations`、
   `customer_accounts`、`vendor_accounts`，遗漏：
   - `carriers.party_id`；
   - `resources.party_id`、`resources.person_ref`；
   - `users.party_id`；
   - `employees.supplier_party_id`；
   - `party_relations.party1_id/party2_id`（合并源 party 参与的关系实例）；
   - `locations.party_id`、`rate_cards.supplier_party_id`、`equipment.supplier_party_id` 等
     其他含 party 引用的主数据对象（需从 schema FK 清单生成完整注册表）；
   - 人员合并 `PERSON_REFERENCE_TABLES` 未覆盖 `users.party_id` 等账号绑定。
3. 目标 party 没有匹配的 `party_relation` 时，当前策略会跳过账户迁移（`target_relation_missing`），
   未定义“自动创建目标关系 vs 阻断合并”的产品规则；
4. 合并后历史表/未迁移表仍可能通过数字 ID 指向源 party，依赖 alias/uid 的解析不统一；
5. 合并校验未覆盖“所有注册表是否仍引用源 party”、写拦截是否生效、源记录状态是否不可写。

### 1.4 元数据模型驱动视角审视

现有元数据体系已经具备一部分可复用能力，但身份/角色规则大量仍停留在 Python 或测试私有 schema 中：

| 元数据能力 | 现状 | 身份/角色场景缺口 |
|---|---|---|
| `relations` | 存在 target/source_field/target_field/cardinality；`sync_schema` 按 reference 生成 DB FK | 只能表达 DB 强制关系；无法表达 `enforcement: application`、`role_constraint`、`target_constraint`、`merge_policy` |
| `guards` + `guard_registry` | 支持对象 YAML 声明 guards 与参数；已有 `relation_target_exists`、`carrier_party_is_organization` 等通用 guard | 客户/供应商账户 role 校验仍靠 `PartyAccountGuardInterceptor` 代码绑定（wiring.py P44），未由 YAML guard 声明驱动；resource 主体互斥无声明式 guard |
| `value_help` / UI 元数据 | 账户 `relation_id` 已有 value_help，可限制候选 | value_help 只影响 UI 候选，不构成服务端/DB 约束；角色、合并状态仍需服务端 guard |
| `masterdata_service_bindings` | 能声明服务列/快照契约（MG-05 消费） | 身份/角色快照字段（account.name、carrier.name/code、employee.name、user.display_name、resource.name）尚未纳入；SQL 查询列无 schema 契约检查 |
| 声明提取与门禁 | `declaration_consumers`/`declaration_refs` 可校验声明引用 | 尚未登记 `enforcement`、`role_constraint`、`target_constraint`、`merge_policy`、`snapshot_source`、`subject_policy` 等新键 |
| 合并引用表 | `PARTY_REFERENCE_TABLES` 在 `master_data_merge.py` 中硬编码为 4 张表 | 非元数据驱动，无法随 schema 自动推导/校验；已导致 carriers/users/resources/employees.supplier_party_id/party_relations 漏迁 |
| 测试 fixture | 身份/角色单测手写 `party_relations(party_id ...)` | 测试不是以 schema 为 oracle，掩盖真实列漂移；缺少 schema-true fixture 生成机制 |
| `schema_lint` | 现有规则主要覆盖字段/value_help/编号等 | 缺通用关系契约校验（target 存在、字段存在、基数枚举、app 引用配套约束、merge 策略完整性） |

**结论**：身份/角色单一事实不仅要在 schema 字段上声明，还必须成为**元数据模型的一等契约**：

1. 关系契约扩展为可声明“强制方式、角色约束、目标类型约束、合并策略”；
2. 跨字段/矩阵规则（resource 主体矩阵）用声明式 `subject_policy` + 通用 guard，而不是对象专属代码；
3. 合并引用注册表、SQL 校验、UI 只读快照、测试 fixture 都由同一份元数据推导；
4. 新增元数据键必须注册 `declaration_consumers` 并由 declaration gate 校验，避免“写了但无人消费”的假元数据。

---

## 2. 目标对象模型规范

### 2.1 Party / PartyRelation（MD-IDR-01）

1. `party` 是唯一身份锚；`party_type` 区分 person/organization/group；内部组织通过
   `source='org'`/`org_id` 镜像（遵循 OD `org_party_mirror`）。
2. `party_relation` 保持单表多角色实例：
   - 唯一键：`(party1_id, party2_id, role, le_org_id)`（既有规划）；
   - `party1_id` = 我方组织 party；`party2_id` = 对方 party；
   - `role` 支持 customer/vendor 及可扩展角色；`le_org_id` 为法人范围；
   - `status` 作用于该法人范围（停用关系不等于 party 停用）。
3. `customer_account` / `vendor_account`：
   - 必须且只能通过 `relation_id` 指向对应 role 的 `party_relation`；
   - 账户名称 `name` 改为只读展示快照（`snapshot_source: party2.name`）或移除；
   - `relation_id` 关系在 schema 中显式声明（app-enforced），孤儿巡检和唯一约束保留；
   - 账户属性（条款、税务、价目表、匹配容差等）留在账户层，不下沉 party。
4. 对外解析统一 helper：
   - `resolve_relation_counterparty(relation_id) -> party2_id`；
   - `resolve_account_party(account_type, account_id) -> party2_id`；
   - 服务层禁止直接 `SELECT party_id FROM party_relations`（该列不存在）。

### 2.2 Carrier（MD-IDR-02）

- `carrier` 是运输角色档案，`party_id` 为唯一主体外键；
- 明确基数：一 party 至多一个 carrier 档案则 `"1:1"` + 唯一约束；允许多个承运商合同/主体则 `"N:1"`；
  无论哪种都必须使用合法字符串基数并补唯一索引；
- `code/name` 标为 party 快照/派生（或删除），不作为独立主数据；`default_currency_id/time_zone`
  为承运商角色属性。

### 2.3 Person / Employee / User（MD-IDR-03）

1. 固定身份链：

```text
party (身份)
 └─ person_profile (1:1, party_id UNIQUE, 只属于该 party)
      └─ employee (任职/worker 角色, person_profile_id 必填)
user (安全账号, party_id 必填) ← employee.user_id 可选关联
```

2. 字段所有权：
   - `party.name`（或人员 preferred name）为姓名真源；`employee.name` 只读投影；
   - `person_profile.mobile/email` 与 `user.email` 语义分离：后者为登录账号标识，允许与联系邮箱不同；
     若复用须显式 `contact_email` / `login_email` 区分；
   - `employee.employee_no` 为雇佣角色编号（可独立于 party code）；
   - `employee.supplier_party_id` 仅用于外包/供应商人员场景，必须声明关系并纳入合并重定向。
3. 关系声明：
   - `person_profile_to_party`（`party_id -> party.id`，N:1/1:1）；
   - `user_to_party`（`party_id -> party.id`）、`user_to_org`（`primary_org_id -> org.id`）；
   - `employee_to_person_profile` 已有；补 `employee -> user` 已有、`employee -> supplier_party` 已有；
   - 对 manager 语义分类：组织负责人遵循 OD `org_role_assignment`；岗位汇报线用 position；
     `project.manager_user_id` 为系统负责人账号；如需业务负责人字段应指向 employee 并写明。
4. 账号与 party 合并联动：见 §2.6。

### 2.4 Resource 主体约束（MD-IDR-04）

`resource` 是“可排程资源角色”，主体矩阵：

| resource_kind | 唯一主体字段 | 目标对象 | 说明 |
|---|---|---|---|
| `employee` | `employee_id` | employee | 人员/工人资源 |
| `external_worker` | `external_worker_id` | external_workers（或 party 角色） | 外部人员；需明确 schema 对象 |
| `equipment` | `equipment_id` | equipment | 设备/工具资源 |
| `vendor` | `vendor_account_id` | vendor_account | 外协/供应商资源 |
| `location` | `location_id`（+ target_constraint） | location | 场地/工位/仓库 |
| `transport_group` | `transport_equipment_group_id` | transport_equipment_group | 运输设备组 |

规则：
- `resource_kind` 决定且只允许一个主体字段非空（服务校验 + DB CHECK/触发器可在后续迁移加）；
- 历史 `party_id` / `person_ref` 作为兼容字段，按 kind 映射到 employee/external_worker；
  新写入禁止同时填多个主体；读侧迁移完成后移除旧字段；
- 产能、日历、技能、利用率留在 resource；`resource.name/code` 为 role display label；
- 新增/保留关系：`resource_to_employee`、`resource_to_equipment`、`resource_to_vendor_account`、
  `resource_to_location`、`resource_to_external_worker`、`resource_to_transport_group`；
- 合并 party 时 resource 通过 employee/person_profile/party 链解析，不直接留悬挂 party 引用。

### 2.5 快照/展示字段规范（MD-IDR-05）

角色对象允许的冗余仅限：
- 在 schema 字段 `description` 或 field `semantics` 标注 `snapshot_source: party.name`（或 `party.code`）；
- 写入只允许同事务/事件由 party 变更驱动；
- lint 检查：角色对象（存在主体关系）拥有 `name`/`code` 未标注快照 → WARN/ERROR。

推荐优先用查询/DTO 投影，只有列表/搜索/跨服务解耦确有需要时保留 snapshot。

### 2.6 Party 合并解析规范（MD-IDR-06）

沿用现有 `master_data_merge` 能力并补齐：

1. **前置校验**
   - source/target 同租户、状态合法、uid 存在、无已生效 alias；
   - source 不能为 alias 目标，禁止 employee/external_worker 直接合并（已有，保留）；
   - 生成影响面报告：引用表行数、冲突、客户/供应商账户、user/carrier/resource/关系数量。
2. **引用注册表**
   - 从 schema/关系自动生成/校验 `party_merge_reference_registry`，覆盖所有含 party/party_relation/
     person_profile 引用的表；未登记必须显式 `merge_exempt_reason`：
     - party 主数据扩展：`party_addresses`、`party_tax_registrations`、`party_attribute_values`、
       `party_internal`（视图由 org 驱动，不迁移）；
     - 客商账户：`customer_accounts` / `vendor_accounts`（经 relation_id → 目标 relation）；
     - 角色表：`carriers.party_id`、`resources.party_id/person_ref`、`users.party_id`、
       `employees.supplier_party_id`、`locations.party_id` 等；
     - 关系表：`party_relations.party1_id/party2_id` 需按唯一键去重/重定向，
       不能留下指向 source 的旧关系；
     - 交易/历史单据：按现有契约不改写历史行，由 uid_alias/查询解析；未决余额/单据归属由域服务决定。
3. **目标 relation 与账户冲突**
   - 合并 party 时，对每个源 `party_relation`（role/le_org_id）尝试查找或创建目标
     `party_relation(party1_id, target_party_id, role, le_org_id)`；
   - 目标账户不存在 → 迁移 relation_id 到目标 relation；
   - 目标账户已存在 → 不覆盖条款/信用/余额；返回 `target_account_exists` 冲突，
     要求先通过账户合并流程处理或由审批人确认合并策略；
   - 禁止把 source 账户静默留挂在源 party 而不报告；所有跳过行必须写入 plan 结果。
4. **执行与回滚**
   - 事务内：迁移引用、写 `merged_into_party_id`、设 source 为 inactive、写 uid alias、
     写审计 `MERGE` 事件（保留已有 outbox 事件）；
   - 写拦截：所有业务写 API/服务在解析 party/relation 时拒绝指向 merged/inactive source，
     统一走 `resolve_party_id` / `resolve_active_party`；
   - `execute_unmerge` 保留现有 alias retire 语义；明确“已发生引用不回滚、仅恢复别名/状态”，
     若产品要求业务级回滚，需另立审计恢复方案；合并前必须备份影响面清单。
5. **一致性校验**
   - 现有检查保留：relation_unique、tenant_consistent、audit_trail、person_profile_unique；
   - 新增检查：
     - 所有注册表不再有非豁免的 source party 引用；
     - uid_alias 可反查 target；
     - source 状态 inactive 且写入拒绝；
     - 目标 relation/账户唯一性无重复；
     - 冲突列表已显式记录并返回给调用方（不允许 `skipped_rows` 无解释）。

---

## 3. 自动化门禁与测试要求

### 3.1 门禁规则

| 规则 | 内容 | 实现建议 |
|---|---|---|
| `IDR-01` | schema 列/service SQL 一致性：party/account/merge 查询不得引用不存在的列（尤其 `party_relations.party_id`） | 静态扫描 + schema-true 测试；或 SQL 执行冒烟 |
| `IDR-02` | `party_relation` 两侧关系与唯一键声明完整；`party_relation.party1/2 -> party` | schema_lint / relation lint |
| `IDR-03` | `customer_account/vendor_account.relation_id` 显式 app-enforcement 关系声明，禁止伪列 | relation lint |
| `IDR-04` | `carrier.party_id` 基数合法且关系存在；name/code 标注快照 | relation lint |
| `IDR-05` | `person_profile.party_id`、`user.party_id/primary_org_id` 关系声明；`employee` 身份链可解析 | relation lint |
| `IDR-06` | `resource_kind` 主体矩阵：每行唯一主体字段，目标存在且类型匹配 | relation lint + 服务单测 |
| `IDR-07` | 所有指向 party/party_relation/person_profile 的表必须出现在 merge reference registry 或显式豁免 | merge coverage lint |
| `IDR-08` | 测试 fixture 禁止自造与 schema 不一致的身份/角色表列；用 schema-true DDL 或生成 DDL | test lint / review checklist |
| `IDR-09` | schema YAML 使用的 `relations` 新键（enforcement/role_constraint/target_constraint/merge_policy）、`snapshot_source`、`subject_policy` 必须在 `declaration_consumers` 注册且被消费 | declaration gate（fail-closed） |
| `IDR-10` | 关系契约通用 lint：target 存在、source/target 字段存在、cardinality 合法字符串、app 引用必须有 guard/孤儿巡检、所有 party/party_relation/person_profile 关系必须有 `merge_policy` 或豁免 | schema_lint / relation lint |
| `IDR-11` | 生成物漂移检查：party merge registry 与 schema 推导一致；identity/role 测试 DDL 与 schema 真列一致；不存在硬编码的 Party 引用表列表 | generator check + 测试契约 |

### 3.2 必测用例

1. **Schema 真列回归**：使用生成 SQLite schema（或严格 DDL）创建 `party_relations`，执行
   `PartyAccountService.assert_relation_role`、`find_orphans`、`master_data_merge.preview_merge` /
   `execute_merge`，验证不报列不存在且行为正确。
2. **Relation/身份链**：customer/vendor 账户解析出 counterparty party2；employee 通过
   person_profile 解析 party；user 绑定 party；carrier/resource 主体关系正确。
3. **Resource 互斥矩阵**：每种 kind 只允许对应主体；双填/错填拒绝；legacy `party_id/person_ref`
   映射可读、新写拒绝。
4. **Party 合并全链路**：
   - 构造 source/target 两 party，挂地址、税号、customer_account、vendor_account、carrier、
     employee(person_profile/user)、resource、party_relation、user；
   - preview 影响面覆盖全部注册表；execute 后所有引用指向 target 或显式冲突；
   - 源 party 写入被拒绝、查询经 resolve 返回 target、uid alias 可反查、审计存在；
   - 目标无匹配 relation 时自动创建/迁移；目标已有账户时返回 conflict 不静默覆盖；
   - unmerge 后 alias 退休、状态恢复，历史引用不回滚；
   - 跨租户、employee 直接合并、self merge、已 alias 等拒绝场景。

---

## 4. 分阶段实施计划

### P0：元数据契约先行 + 修复致命漂移与对象关系声明

0. **元数据模型扩展（先于服务修复，详见 §6）**：
   - 扩展 relation 契约：`enforcement`、`role_constraint`、`target_constraint`、`merge_policy`；
   - 扩展字段/对象元数据：`snapshot_source`、`subject_policy`；
   - 注册到 `declaration_consumers`/`declaration_schema`，确保未知键 fail-closed；
   - `schema_lint` 增加通用关系契约规则，`sync_schema` 按 enforcement 决定是否生成 FK；
   - 增加 guard 通用实现（role_constraint、resource_subject_consistency、party_active）；
   - 改造测试 fixture 工具为 schema-true 生成 DDL（不再手写身份表列）。

1. **修复 `party_relations.party_id` 查询漂移**：
   - `party_account_service.py`：`SELECT id, role, party2_id AS party_id ...`（或显式返回 counterparty_party_id，
     同步调用方/测试）；
   - `master_data_merge.py`：`_target_relation_id`、plan/migrate/verify 全部改用 `party2_id`；
   - 修改测试 fixture 为 `party1_id/party2_id` 真列，禁止伪列；
   - 加 schema-vs-service 列契约测试 + 真实 schema 冒烟。
2. **补 relation 声明与快照标注**：
   - `customer_account_to_party_relation` / `vendor_account_to_party_relation` 声明为 app-enforced reference；
   - `person_profile_to_party`、`user_to_party`、`user_to_org`、`carrier_to_party`（基数修正）、
     `resource` 主体关系声明；
   - `name/code/display_name` 快照标注或移除独立写入入口。
3. **Resource 主体矩阵**：补 employee/equipment/vendor_account/external_worker 关系与互斥约束；
   明确 legacy 字段映射。

### P1：完善 Party 合并与身份链

1. 建立 `party_merge_reference_registry`（schema 驱动 + 显式豁免）；
   将 carriers/resources/users/employees.supplier_party_id/party_relations 等纳入；
2. 目标 relation 查找/自动创建、双账户冲突策略、全量校验与审计/写拦截；
3. 人员链一致性：employee.name 变投影、user.party_id 绑定、manager 语义分流；
4. 补齐 merge 仿真回归（含 unmerge、冲突、跨租户、写拒绝）。

### P2：清理与收口

- 清理旧 `party_id/person_ref/external_worker_id` 并行字段与重复 name/code 写入路径；
- 统一所有读取 party/relation 的 helper 与缓存失效；
- 将结果纳入 `masterdata_meta_gate` / `agent_done` 与回归测试基线。

---

## 5. 验收标准

- `party_relations` 相关服务 SQL 不再查询不存在的 `party_id` 列；schema-true 测试全部通过；
- 所有身份/角色关系声明通过 relation lint，`carrier` 基数不再为 `61`；
- 所有指向 party/party_relation/person_profile 的表均在 merge 注册表或显式豁免；
- party 合并仿真覆盖全角色表，无静默跳过；源 party 写拒绝、alias 解析、审计完整；
- 角色对象无未标注的 name/code 双源；resource 主体矩阵单填约束通过测试；
- 元数据声明门禁通过：新增元数据键均已注册 consumers，relation/guard 声明被实际生成器/门禁消费；
- merge 引用注册表由 schema 关系/schema 真源生成（或与 schema 推导校验一致），不再存在 Python 硬编码引用表清单；
- identity/role 测试使用 schema-true DDL，不再出现自造列；
- `masterdata_meta_gate --strict`、相关测试与 `agent_done` 通过；不跳过 hook。

---

## 6. 元数据模型驱动设计（v1.1 细化）

### 6.1 驱动原则

1. **声明一次，多端消费**：对象/关系/字段规则只在 schema YAML（或受控 meta/config）声明一次；
   - DDL 生成器（SQLite/PG）消费约束；
   - guard_registry/declarative_guard_interceptor 消费运行时校验；
   - merge registry 消费合并重定向；
   - UI 元数据消费只读/候选/过滤；
   - 测试 fixture 消费 schema 真列；
   - schema_lint/declaration gate 消费契约完整性。
2. **代码只实现通用引擎，不写对象专属常量映射**：禁止新增类似 `PARTY_REFERENCE_TABLES = (...)`、
   手写 SQL 列与 schema 不一致的旁路；通用 helper 从元数据读取配置。
3. **声明不可“写了没人用”**：新增元数据键必须同时更新 `declaration_consumers`/`declaration_schema`
   与至少一个消费者（生成器/guard/lint/UI/测试）；否则 declaration gate 报错。
4. **默认 fail-closed**：未知关系键、无效 cardinality、无法解析的 target、未登记 merge policy 均阻断，
   不静默降级（当前 `find_orphans`/`_try_query` 吞异常的 fail-open 行为需收敛为显式结果或告警）。

### 6.2 元数据契约扩展（Schema YAML）

#### 6.2.1 `relations[]` 扩展

```yaml
relations:
  - id: customer_account_to_party_relation
    name: 客户关系账户
    type: reference
    target: party_relation
    source_field: relation_id
    target_field: id
    cardinality: N:1
    enforcement: application       # database(默认) | application；application 不生成 DB FK
    role_constraint:               # 可选：目标行角色/类型约束
      field: role
      value: customer
    target_constraint:             # 可选：目标类型值域（多态对象）
      field: location_type
      values: [warehouse, store]
    merge_policy: account_relation # 见 6.2.3，用于生成 party merge registry
    merge_exempt_reason: null
```

**约束语义**

| 键 | 必填 | 说明 | 消费者 |
|---|---|---|---|
| `enforcement` | 否（默认 `database`） | `database` 生成 FK；`application` 不生成 FK，但必须有 guard 或孤儿巡检声明 | sync_schema、schema_lint、relation lint、merge registry |
| `role_constraint` | 否 | 目标行需满足某字段值；如账户 relation 必须 role=customer | relation_target_exists guard 扩展、relation lint、测试 |
| `target_constraint` | 否 | 多态目标值域；如 location 需满足 location_type 属于角色范围 | guard/服务校验、UI value_help、测试 |
| `merge_policy` | 否（含 party 引用的关系必填或显式豁免） | 合并时的重定向策略，见 6.2.3 | merge registry 生成器、master_data_merge、lint |
| `merge_exempt_reason` | 条件 | 明确不参与合并的原因/owner/到期复核 | lint、merge 影响报告 |

**兼容性**：现有 `relations` 若未写 `enforcement` 默认等同 `database`，不破坏现有生成器；
但新增/修改的身份角色关系必须使用显式 `enforcement`；`role_constraint`/`target_constraint` 需先扩展
`schema_lint` 与 `sync_schema` 的校验（字段存在、值类型合法、与目标字段兼容）。

#### 6.2.2 字段快照元数据 `snapshot_source`

用于替代“角色对象复制 name/code 但无声明”：

```yaml
fields:
  - id: name
    name: 客户账户名称
    type: string
    db_column: name
    readonly_always: true
    snapshot_source:
      object: party
      field: name
      via: relation_id          # 通过本对象 relation_id -> party_relation -> party2_id 派生
      sync: derived             # derived(不落库/投影) | materialized(事件/同事务同步)
```

规则：
- 有主体关系的角色对象，`name`/`code` 若存在必须带 `snapshot_source`，否则 lint 告警/阻断；
- `readonly_always` 与 `masterdata_service_bindings`/UI 只读契约联动，禁止普通 update 写入；
- 若 `sync: materialized`，必须声明刷新触发器/服务（party 改名事件或同事务同步），并纳入回归测试；
- 推荐默认 `derived`（DTO/投影）消除存储双源。

#### 6.2.3 `merge_policy` 枚举与生成规则

建议定义在受控元数据注册表（由 lint 校验行级 schema）：

| merge_policy | 适用对象/关系 | 合并动作 |
|---|---|---|
| `redirect` | 普通 party 外键（carrier.party_id、users.party_id、locations.party_id 等） | 引用改为 target party，检查唯一键冲突 |
| `account_relation` | customer_account/vendor_account（经 relation_id） | 查找/创建目标 party_relation，迁移 relation_id；双账户冲突返回冲突计划 |
| `relation_dedupe` | party_relation.party1_id / party2_id | 合并/去重关系行，保留审计 |
| `person_extension` | person_profile.party_id | person_profile 唯一迁移/冲突校验 |
| `role_via_subject` | resource.party_id/person_ref 等角色主体字段 | 按 resource_kind 找到对应主体后重定向/标记冲突 |
| `preserve_history` | 交易/历史快照表 | 不改写历史行，读路径通过 resolve/alias 解析（需域 owner 确认） |
| `exempt` | 明确无关/视图/派生对象（如 party_internal 视图） | 不迁移；必须写 `merge_exempt_reason` + owner |

**生成产物**：
- `meta/generated/party_merge_registry.json`（或等价 config）：由 schema 扫描所有含
  `target: party|party_relation|person_profile` 的关系生成，记录源表、字段、策略、目标 relation 参数；
- `master_data_merge.py` 读取生成注册表，不再维护 `PARTY_REFERENCE_TABLES`/`PERSON_REFERENCE_TABLES` 常量；
- 新增 `sync/check` 门禁：schema 变更后 registry 未重新生成 → 失败；
- 任何未声明 `merge_policy` 且未 `merge_exempt_reason` 的 party 关系 → lint ERROR。

#### 6.2.4 资源主体矩阵 `subject_policy`

```yaml
subject_policy:
  kind_field: resource_kind
  mutually_exclusive: true
  matrix:
    employee: employee_id
    external_worker: external_worker_id
    equipment: equipment_id
    vendor: vendor_account_id
    location: location_id
    transport_group: transport_equipment_group_id
  legacy_aliases:
    person: [employee, external_worker]
    external: [external_worker, vendor]
  legacy_fields: [party_id, person_ref]
```

消费方：
- `sync_schema` 在数据清理完成后可生成 DB CHECK（Phase 2）；
- 运行时 `resource_subject_consistency` 通用 guard（Phase 0 即可启用，声明于 `resource.yaml` 的 `guards`）；
- UI 元数据：按 `resource_kind` 显示/必填对应主体字段；
- lint/测试：校验矩阵字段存在、目标关系一致、禁止双填。

#### 6.2.5 `guards` 声明化（替换对象专属 wiring）

目标：账户角色校验、主体约束等由 YAML 声明，通用 guard 引擎执行：

```yaml
guards:
  - name: relation_target_exists
    actions: [crud_create, crud_update]
    params:
      relation_id: customer_account_to_party_relation
      # role_constraint 可自动从 relations[] 读取；也可显式覆盖
  - name: party_reference_active
    actions: [crud_create, crud_update]
    params:
      fields: [relation_id]
      resolve: account_relation
```

- 扩展 `relation_target_exists`：支持 `enforcement: application` 关系、`role_constraint` 参数、
  目标字段取自 relation 元数据；消除 `PartyAccountGuardInterceptor` 的专属代码 wiring（P44），
  保留服务层薄适配即可；
- 新增通用 `party_reference_active`：写操作前解析 relation/party，拒绝指向 merged/inactive source；
- `resource.yaml` 声明 `resource_subject_consistency`（参数来自 `subject_policy`）；
- `declaration_refs.validate_guard_references` 与 `yaml_loader` 需能解析这些 guard/params，
  未知 guard 名称或缺失参数 fail-closed。

### 6.3 测试与生成物契约

1. **schema-true fixture 生成器**（P0）：
   - 提供共享 helper（如 `meta/tests/shared/schema_fixture.py`），从 schema YAML/生成 DDL 构建
     SQLite 表（列名、类型、唯一键与 schema 完全一致）；
   - 身份/角色测试改用该 helper；删除 `party_relations(party_id ...)` 等伪 DDL；
   - 约束：测试只需 seed 业务行，不得手写 identity/role 表列。
2. **SQL 列契约检查**（P0）：
   - 对 `party_account_service`、`master_data_merge` 等关键模块，使用 schema-true SQLite 执行真实 SQL；
   - 断言不存在“查询 schema 未声明列”的路径；异常不得被 `except` 静默当作空结果，
     至少记录显式 skip 原因（部署缺失 vs schema 漂移）。
3. **生成物漂移门禁**（P1）：
   - `party_merge_registry` 重新生成检查；
   - declaration gate 检查新元数据键已在 consumers 注册；
   - relation lint 检查 role_constraint/target_constraint 合法且引用字段存在。

### 6.4 元数据驱动的完成定义（DoD）

- [ ] `relations[]` 新键（enforcement/role_constraint/target_constraint/merge_policy）列入 declaration schema/consumers；
- [ ] `schema_lint` 实现通用关系校验并接入 `masterdata_meta_gate` / `agent_done`；
- [ ] `sync_schema` 对 `enforcement: application` 不生成 FK，对 `subject_policy` 形成文档/后续 CHECK 生成计划；
- [ ] `party_merge_registry` 由 schema 生成，`master_data_merge` 移除硬编码 `PARTY_REFERENCE_TABLES`；
- [ ] 账户/承运商/员工/用户/资源规则以 YAML `guards` 声明，移除或降级对象专属 interceptor wiring；
- [ ] 身份/角色测试使用 schema-true fixture，覆盖 party_relations.party2_id、合并计划、资源矩阵；
- [ ] 所有新增元数据项有消费者与测试，不出现“声明了但未生效”的字段。

---

## 7. 实施记录

### 2026-12-22（P0 核心，已提交）

已完成：
- 修复 `party_relations.party_id` 漂移：`party_account_service.py`、`master_data_merge.py` 全部改用 `party2_id`；
  fixture/DDL 改为 `party1_id/party2_id` 真列。
- 元数据契约扩展：`models.py` / `yaml_loader.py` 支持 `enforcement`、`role_constraint`、`target_constraint`、
  `merge_policy`、`merge_exempt_reason`、`snapshot_source`；`declaration_schema` / `declaration_consumers` 已登记。
- `schema_generator`：`enforcement=application` 不生成/不补 DB FK（SQLite + PG）。
- `guard_registry`：`relation_target_exists` 支持 `role_constraint`；新增 `resource_subject_consistency`。
- 身份/角色声明：customer/vendor account 关系（application + role_constraint + merge_policy + name 快照）、
  carrier（基数修正 + 快照 + merge_policy）、person_profile→party、employee 快照与 merge_policy、
  user→party/org、resource guards/merge_policy/external_worker 关系、party_relation merge_policy。
- 新增 `meta/tools/masterdata_relation_lint.py`（身份/角色关系契约检查）并接入 `agent_done`；
  新增 `meta/tests/tools/test_masterdata_relation_lint.py`。
- 重新生成 SQLite/PG schema 快照并通过 `sync_schema --check --against snapshot`
  （SQLite + PostgreSQL）、`declaration_gate`、`masterdata_meta_gate --strict`、`agent_done`。

尚未完成（P1/P2）：
- `party_merge_registry` 由元数据生成并替换 `PARTY_REFERENCE_TABLES`/`PERSON_REFERENCE_TABLES`；
- merge 引用全量覆盖（carriers/users/resources/employees.supplier_party_id/party_relations 等）、
  目标 relation 自动创建/双账户冲突显式计划、写拦截与验证；
- `PartyAccountGuardInterceptor` 硬编码 wiring 迁移为 YAML guards；
- 全部 identity/role 测试 fixture 迁移到共享 schema-true 生成 helper；
- generic relation lint 接入 pre-commit / meta_gate（当前已接入 `agent_done`）；
- `resource` 主体矩阵的 employee/equipment/vendor_account 等关系补齐（当前按现存枚举与字段声明）。
- 既有基线失败：`meta/tests/service/resource/test_resource_domain_schema.py`
  （`transport_equipment_group_id` FK 期望集未含基线快照已有 FK），非本轮引入。

### 2026-12-22（P1 主链路，已提交）

已完成：
- 新增 party merge 引用注册表生成器：`meta/core/party_merge_registry.py`、
  `meta/tools/party_merge_registry.py`、`meta/generated/party_merge_registry.json`（52 条引用）；
  接入 pre-commit（`party-merge-registry`）与 `agent_done`；schema 变更未重生成则阻断。
- 全量关系策略分类：所有 target=party/party_relation/person_profile 的 relations 声明
  `merge_policy`（redirect/account_relation/relation_dedupe/person_extension/role_via_subject/
  preserve_history）；为 person 子表补 application 关系声明（不改变 DB DDL）。
- `master_data_merge.py` 移除硬编码 `PARTY_REFERENCE_TABLES` / `PERSON_REFERENCE_TABLES` /
  `ACCOUNT_TABLE_ROLES`，改为消费 merge registry；覆盖 carriers/users/resources/
  employees.supplier_party_id/party_relations 等；目标 party_relation 缺失时自动创建；
  party_relations 关系去重并停用重复源关系；合并后新增 `reference_clean` /
  `relation_deduped` 一致性校验。
- 账户写入守卫声明化：customer_account/vendor_account YAML 增加 `guards`
  （`relation_target_exists` + `role_constraint`），移除 `wiring.py` 中
  `PartyAccountGuardInterceptor` 注册；保留类为兼容薄适配。
- `masterdata_relation_lint` 对全部 party 目标关系强制 merge_policy；
  校验账户声明式守卫存在。
- 回归测试：merge 22→24 例（新增自动创建目标关系、carrier/user/resource 迁移、
  关系去重/引用清零断言）；relation lint + agent_done + account consistency 共 49 passed。
- 门禁：`declaration_gate`、`masterdata_relation_lint`、`party_merge_registry --check`、
  `sync_schema --check`（SQLite/PG）全部通过。

未完成（P1 尾项 / P2）：
- 人员链收敛：`employee.name` / `user.display_name` 快照与 `user.party_id` 关系已声明，
  `project.manager_user_id` 已明确为平台用户语义；剩余 manager 语义分流与读路径统一收口；
- 共享 schema-true 生成 fixture helper 与剩余身份/角色测试 fixture 全面迁移
  （当前关键夹具已对齐真列，未全量切换 `schema_subset.create_tables`）；
- 双账户冲突的显式计划/审计字段强化与写拒绝回归；
- P2：历史重复字段/读取 helper 统一与全量回归基线收口。

### 2026-12-22（P1 尾项：写拦截 / 读路径解析，已提交）

已完成：
- 新增声明式守卫：`party_reference_active`（拒绝引用已合并源 party，支持直接 party 字段 /
  `party_relations` 关系字段 / `person_profiles` 字段）与 `merged_source_readonly`
  （已合并源 party 禁止修改/删除）；声明在 carrier / user / resource /
  customer_account / vendor_account / party YAML。
- `master_data_merge` 新增 `resolve_party_id` 读路径解析（沿 `merged_into_party_id` 回溯）；
  拆分合并后清除 `merged_into_party_id`，读写状态一致。
- 回归：merge + relation lint 35 passed；party 账户/状态/门禁 161 passed；
  `declaration_gate`、relation lint、registry check、SQLite/PG schema check 全部通过。

### 2026-12-22（P1 收口 / 测试支持项，已提交）

已完成：
- 双账户冲突显式计划：preview/execute 返回 `conflict_plan`（scope/table/id/reason/resolution，
  含 duplicate_of）；审计 `extra_data` 写入 `conflict_count` 与 `conflict_plan`（最多 50 条）。
- manager/负责人语义在 schema 描述中分流：employee 直属主管（汇报线）、store_profiles 店长
  （业务负责人）、project.manager_user_id（系统账号 users.id）、org_unit 负责人
  （组织职责以 org_role_assignment 为准）。
- schema-true 测试夹具：`test_party_account_consistency.py` 改用共享
  `schema_subset.create_tables(['party_relations','customer_accounts','vendor_accounts'])`，
  种子夹具补全真实 NOT NULL 列（internal_mark / name）。
- 回归：merge 25 passed（含 conflict_plan/审计断言）；account consistency 14 passed。

仍未完成（P2）：
- 历史重复字段/旧读取 helper 清理与全量回归基线收口。

### 2026-12-22（P1 测试支持项收口：schema-true 合并夹具，已提交）

已完成：
- `test_master_data_merge.py` 的 21 张身份/角色/人员/单据表全部改用共享
  `meta.tests.shared.schema_subset.create_tables`（SQLite 快照真 DDL），删除手写
  `CREATE TABLE` 块，落实 IDR-08 / IDR-11。
- `master_data_merge_fixture.py` 种子数据补齐快照真实 NOT NULL 列
  （parties.code、party_relations.internal_mark、accounts.name、人员子表必填字段、
  do_not_rehires.reason_code 合法枚举等）；schema-true DDL 拦截了原非法枚举值 `POLICY`。
- 冲突用例改为 schema 可成立的 `duplicate_contact`（证件 `(tenant_id,id_number_hash)`
  在真 schema 下全局唯一，不能跨 party 造重复），断言与语义保持一致。
- 回归：merge 25 passed；account consistency 14 passed；`declaration_gate` /
  `masterdata_relation_lint` / `party_merge_registry --check` 通过。

### 2026-12-22（P2 清理与收口，已提交）

已完成：
- Legacy 并行字段：`resource.party_id` / `resource.person_ref` 标记 `deprecated: true`
  （保留列与读取兼容窗口，不物理删除；新写由 `resource_subject_consistency` 约束，
  `external_worker_id` 保留为 external 主体身份桥）。删除列需后续独立迁移，不在本轮破坏性执行。
- 读路径 helper 统一：`resolve_party_id` 收敛到 `meta/core/collab_identity.py`
  （与 `resolve_uid_alias` 同一身份解析模块），`master_data_merge` 直接复用；
  不引入 party 映射缓存，每次读取 DB 真源，合并/拆分后立即可见。
- 性能 / 回归基线收口：按最新实测更新 `meta/tests/duration_baseline.json`
  （记录 merge 与 relation lint schema-true 建表耗时，消除 perf-gate 未登记基线告警）。
- 回归：merge 25 + account consistency 14 + relation lint 11 = 50 passed；
  `declaration_gate`、`masterdata_relation_lint`、`party_merge_registry --check` 通过。
