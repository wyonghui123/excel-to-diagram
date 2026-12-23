# 组织关系对齐分析研究（Org Relation Alignment）细化规格

> 状态：研究完成 / 待实施（v1.0，2026-12-23）
> 父规格：[spec-masterdata-domain-ssot-2026-12-22.md](spec-masterdata-domain-ssot-2026-12-22.md) §P1-1「组织关系对齐（不违反 OD 分表决策）」
> 上游依据：
> - [spec-org-domain-unification-2026-12-18.md](spec-org-domain-unification-2026-12-18.md) v1.8 §1.2、§2.3/§2.6/§2.8、§8（OMC）、§9（S1~S10 / D-OD9~D-OD12）、§12（元数据键）
> - [spec-relation-declaration-contract-2026-12-22.md](spec-relation-declaration-contract-2026-12-22.md)（REL-C-01..14 / `target_constraint` / 覆盖与豁免）
> - [research-org-relation-alignment-head-products-2026-12-23.md](research-org-relation-alignment-head-products-2026-12-23.md)（头部产品组织关系对齐对标，2026-12-23）
> - 本轮全量 `meta/schemas/*.yaml`、`meta/schemas/generated_schema.sql`、`meta/services/org_*`、`meta/services/recruiting_service.py` 扫描
> 范围：组织/组织单元/法人实体引用对齐、组织负责人与汇报线关系归属、多态组织引用契约、组织相关豁免与门禁加固
> 非目标：不物理合并 `org` / `org_unit`；不新增组织表；不改权限判定来源；不重写业务服务与数据迁移；不改变业务单据的既有组织作用域语义

---

## 0. 实现契约摘要（≤50 行）

```text
1. 三类组织实体继续分表：org（安全/运营组织，orgs，org_kind 分类）/ org_unit（HCM 人事组织，
   org_units）/ org_legal_entity（视图，仅读模型）。不合并、不双写、不复制权限。
2. 法人引用统一口径：持久化法人引用必须以 org 为目标，target_constraint 约束
   org_kind=legal_entity；禁止新增/保留 target=org_legal_entity 的关系；org_legal_entity
   视图只用于查询/DTO/读模型，清单字段只读。
3. org_unit 引用按字段语义判定：描述为 org_units.id / semantic_role=home_org_unit 的字段
   必须指向 org_unit；实际存储 orgs.id 的历史命名（resource_group.org_unit_id、招聘四字段）
   不盲目改目标，保留 target=org 并显式声明 semantic_role=org_scope + 修正描述。
4. DDL 零漂移优先：现有 database FK 关系新增 target_constraint 时必须显式写
   enforcement: database（yaml_loader 遇到约束在缺省时会降级为 application 并丢 FK）；
   现有 application 关系（含 view 改 target=org）保持 application；新增缺失引用统一
   enforcement: application，不新增数据库 FK。
5. 负责人/汇报线四概念严格分离、互不写入：
   · 组织负责人 canonical = org_role_assignment（org_entity+org_id 多态；manager：
     org→user、org_unit→employee）；orgs.manager_id / org_unit.manager_employee_id 仅投影；
   · 岗位汇报 canonical = position_hierarchy_edge；position.reports_to_position_id 仅投影；
   · 直属主管 = 主任职 assignment.manager_employee_id / employee.manager_employee_id 投影；
   · 历史快照 = org_entity_version.manager_ref，只读、不得反推。
6. 多态组织引用 `(org_entity, org_id)` 与 `(assignee_type, assignee_id)` 采用
   双目标关系 + 新增关系键 `discriminator: {field, value}` + 声明式守卫校验；
   不生成伪 FK；应用层删除 restrict + 周期 orphan 检查（与 D-OD11 一致）。
7. 投影/快照字段必须声明 projection_source / snapshot_source + deprecated（或只读投影说明），
   与其 canonical 字段不得互写；组织相关引用不再接受“存量主数据引用字段未建模关系”通用豁免。
8. 门禁：新增 ORG-REL-01..05 规则进入 ssot_lint 的 org pack（不新增 pack），
   full/fast 与 pre-commit 一致；故障注入覆盖 target=view、错 target、未声明 discriminator、
   投影直写、通用豁免复活；验收要求 DDL snapshot 零漂移、生成物 --check 全绿。
9. 头部产品校准：禁止新业务引用新增通用 (entity,id) 多态（D-ORA-09）；人员主管解析模式
   必须显式声明、禁止部门负责人/岗位/任职模式隐式混用（D-ORA-10）；组织默认法人与
   雇佣法人可不同，差异走 parity 报告而非硬约束（D-ORA-11）。
10. 单一事实/元数据驱动：语义角色→目标/约束 profile、负责人映射、legacy canonical、
    projection_filter、parity 规则全部由 schema/config 元数据单一真源驱动；lint/guard/
    parity 不写死对象/字段清单；view 只能做读/候选面，禁止持久化关系目标（见 §4.6/§10）。
```

---

## 1. 研究方法与证据基线

- 全量扫描 `meta/schemas/*.yaml` 的字段 `semantic_role`、`relation_exempt_reason`、`relations[]` 与 `generated_schema.sql` 的 FK；
- 交叉核对 `meta/config/org_domain.yaml`（`legacy_fields` / 枚举策略）、`meta/services/org_role_service.py`、`meta/services/org_adjustment_service.py`、`meta/services/recruiting_service.py`、`meta/services/org_membership_projection_service.py`；
- 对照 OD v1.8 的四类组织语义与 S1~S10 裁定（特别是 S1 组织同名异指、S2/S3 负责人四概念与快照、S5 多态引用、S6 核心对象关系、S8 三层任职）。
- 本文档只细化**可实施的声明/门禁/元数据**；`org_legal_entity` 视图、DDL、生成物继续走既有生成链路，不手改生成文件。

---

## 2. 现状分析（研究发现）

### 2.1 法人实体引用四类现状

扫描到的法人/负责人/组织单元相关字段与关系现状：

| 对象.字段 | 现状（relation / target / enforcement） | 研究结论 | P1 处置 |
|---|---|---|---|
| `org_unit.legal_entity_id` | `org_unit_to_legal_entity` → `org_legal_entity` / application | 组织默认法人属性，非雇佣事实；依赖视图作为关系目标 | 改 target=`org` + `target_constraint: {field: org_kind, value: legal_entity}`；保持 application |
| `asset_financial_link.legal_entity_org_id` | `asset_financial_link_to_legal_entity` → `org_legal_entity` / application | 同上，关系目标为视图 | 同上改造 |
| `benefit_group.legal_entity_id` | `benefit_group_to_legal_entity` → `org_legal_entity` / application | 同上 | 同上改造 |
| `benefit_plan_year.legal_entity_id` | `benefit_plan_year_to_legal_entity` → `org_legal_entity` / application | 同上 | 同上改造 |
| `benefit_program.legal_entity_id` | `benefit_program_to_legal_entity` → `org_legal_entity` / application | 同上 | 同上改造 |
| `party_relation.le_org_id` | `party_relation_to_le_org` → `org` / 缺省 database，无约束；语义描述仍写 `org_functions(function_type='legal_entity')` 旧谓词 | 已指向 org 但无 `org_kind` 约束，且文档与 canonical 分类冲突 | 加 `target_constraint: {field: org_kind, value: legal_entity}` 并**显式** `enforcement: database` 保留现有 FK；描述改读 `orgs.org_kind='legal_entity'` |
| `transfer_order.legal_entity_id` | `transfer_order_to_legal_entity` → `org` / 缺省 database，无约束 | 合法法人引用但未约束 kind | 加 `target_constraint` + 显式 `enforcement: database`；保持 DDL |
| `employee.org_id` | `employee_to_org` → `org` / 缺省 database，无约束；`semantic_role=employer_legal_entity` | 主雇佣法人雇主兼容投影，非人事组织；未约束 kind | 加 `target_constraint` + 显式 `enforcement: database`；补投影元数据（唯一写手 HCM），描述不得写“人事组织” |
| `employment.legal_entity_id` | **NO_REL**（无关系/无豁免语义声明） | 法人雇主 canonical 真源（D-OD9） | 新增 application 关系 → `org` + `target_constraint`（legal_entity） |
| `offer.legal_entity_id` | **NO_REL** | 真实法人引用 | 新增 application 关系 → `org` + `target_constraint` |
| `global_assignment.host_legal_entity_id` | **NO_REL** | 接收方法人主体真实引用 | 新增 application 关系 → `org` + `target_constraint` |
| `expense_budget.legal_entity_id`、`expense_corporate_card.legal_entity_id` | **NO_REL** + 通用基线豁免“存量主数据引用字段未建模关系…” | 主数据法人引用，不允许通用豁免长期挂账 | 删除通用豁免，新增 application 关系 → `org` + `target_constraint` |
| `purchase_order.purchase_legal_entity_id`、`purchase_contract.purchase_legal_entity_id` | **NO_REL**（无独立豁免说明；业务单据字段） | 历史采购法人快照，不要求实时引用校验 | 明确标为快照：补 `snapshot_source`（对象/字段/时点说明）+ 具体 `relation_exempt_reason/owner/expiry`；不建实时关系；如业务要求可另立评审 |
| `org_legal_entity.manager_id` 等视图字段 | 视图派生，无 relation | 只读视图字段，不参与关系目标 | P1-3 视图只读声明/文档补齐，不建关系 |

### 2.2 `org_unit` 引用与名实不符字段

| 对象.字段 | 现状 | 研究结论 | P1 处置 |
|---|---|---|---|
| `assignment.org_unit_id` | 描述明确 `org_units.id`，`assignment` 整表无 relations | HCM 任职组织 canonical（OD §1.2/§9 S1），当前无关系声明 | 新增 application 关系 → `org_unit`；同步补 `employment_id → employment`、`position_id → position`、`manager_employee_id → employee`（均为 application，补关系完整性） |
| `position.org_unit_id` | 描述 `org_units.id`，通用基线豁免，无 relation | 真实人事组织引用 | 删除通用豁免，新增 application 关系 → `org_unit` |
| `position.reports_to_position_id` | 通用基线豁免，无 relation | 岗位汇报线投影（OD §8.1）；canonical 为 `position_hierarchy_edge` | 删除通用豁免，新增 application 关系 → `position`；按 OD 补投影声明（与 OMC-P1-5 合并） |
| `interview.org_unit_id` / `job_application.org_unit_id` / `offer.org_unit_id` / `recruiting_requisition.org_unit_id` | 关系均 `*_to_org` → `org`；DDL 为 `FOREIGN KEY (org_unit_id) REFERENCES orgs(id)`；`recruiting_service` 编制校验按 `org_id=payload['org_unit_id']`；测试夹具同时镜像 orgs/org_unit 同 id | **历史名实不符**：实际语义是组织作用域（orgs.id），不是 `org_unit.id`；改目标会破坏 DDL、编制口径与现有数据 | 保留 target=`org` 与现有 FK；字段声明 `semantic_role: org_scope`，描述改为“招聘组织作用域（历史字段名 org_unit_id，实际对应 orgs.id）”；登记 legacy 语义映射；如未来切真 `org_unit` 另立数据迁移规格 |
| `resource_group.org_unit_id` | 关系 `resource_group_to_org_unit` → `org`；DDL FK→orgs；`value_help.target_bo=org`；`test_resource_domain_schema.py` 明确 `org_unit_id -> orgs.id` | 同上，历史名实不符；不能按字段名改 target | 保留 target=`org`；加 `semantic_role: org_scope` + 修正描述；关系 id 改为 `resource_group_to_org_scope`（仅元数据/生成物，无 DDL 变化）；相关 UI 文案同步 |
| `resource.org_id`、`user.primary_org_id` | `semantic_role: home_org_unit`，但 `resource_to_org`/`user_to_org` 均 target=`org` | 语义角色名与目标不一致；运行时是 orgs 业务上下文（user 不参与授权；resource 归属组织） | 新增 `semantic_role: org_scope` 并迁移这两个字段；target 保持 `org`，不产生 DDL 变化 |
| `org_unit.security_org_id` | `org_unit_to_security_org` → `org` / application，已有 `semantic_role=security_org` 与投影声明 | 语义与关系一致；只需补删除 restrict 与文档 | 保持；纳入 `orgs.deletion_policy.restrict_on` 覆盖（与 OMC-P1-4 合并） |
| `org_member.org_id` / `source_assignment_id` | 已有 `org_member_to_org` / `org_member_to_source_assignment` application 关系 | 与 S6 对齐，已补齐 | 保持；验收确认 |

### 2.3 负责人 / 汇报线四概念现状

| 概念 | Canonical 真源 | 兼容/投影/快照现状 | 发现与处置 |
|---|---|---|---|
| 组织负责人 | `org_role_assignment`（`org_entity∈{org,org_unit}`、`role_code=manager`；`org`→`assignee_type=user`，`org_unit`→`assignee_type=employee`，`_validate_assignee` 已强制） | `org.manager_id`（deprecated manager_projection，指向 user，无 relation）；`org_unit.manager_employee_id`（deprecated，`org_unit_to_manager` → employee application） | `org_role_assignment` 当前 `relations` 为空，多态两列均靠豁免；按 §4 补双目标多态关系 + 守卫；`org.manager_id` 增补 application 关系 → `user`（只读投影，不新增 FK）；`org_unit.manager_employee_id` 保持并确认投影校验 |
| 岗位汇报线 | `position_hierarchy_edge`（`edge_to_parent_position` → `position` 已有） | `position.reports_to_position_id` 无关系、通用豁免 | 补 application 关系 → `position` + 投影声明；与 `position_hierarchy_edge` 不互写（现有 guard `org_manager_projection` 只覆盖 manager 投影，新增/校验 `position` 投影守卫） |
| 人员直属主管 | 主职 `assignment.manager_employee_id`（无岗位/历史兼容快照）；派生口径为岗位边+在职占用 | `employee.manager_employee_id`：`employee_to_manager` → `employee`（缺省 database），`semantic_role=manager_projection`，当前缺 `projection_source`/`deprecated` | `assignment.manager_employee_id` 补 application 关系 → `employee`；`employee.manager_employee_id` 标 `projection_source`（canonical `assignment.manager_employee_id`，writer HCM 任职服务）+ `deprecated`（若沿用 OD OMC-P1-5 窗口）；不得写入组织负责人/岗位边 |
| 历史快照 | `org_role_assignment` 区间记录 as_of | `org_entity_version.manager_ref`（整数，无 relation，`OrgAdjustmentService._validate_manager_projection` 校验） | 保持只读快照：补 `snapshot_source: {object: org_role_assignment, field: assignee_id, via: org_entity+org_id, sync: snapshot}` 与具体豁免说明；仅历史回放，不得反推当前负责人 |

补充排除项：`project.manager_user_id → user` 是项目系统负责人；`store_profile.manager_employee_id → employee` 是门店店长业务角色；`performance_review.manager_employee_id` 是绩效快照；`org_member.is_manager` 已 deprecated 且不是 ID 引用。这些不纳入组织负责人四概念，但文档/描述需与负责人四概念用词区分，禁止新增互写。

### 2.4 多态组织引用现状

OD S5 列出的 `(org_entity, org_id)` / `(assignee_type, assignee_id)` 载体，本轮扫描确认：

| 对象 | 多态字段 | 当前关系/豁免 | 现状问题 |
|---|---|---|---|
| `org_role_assignment` | `(org_entity, org_id)`、`(assignee_type, assignee_id)`；`role_code=manager` 时还要求 `org→user`、`org_unit→employee` | 两字段均只有通用豁免，`relations` 为空；服务层校验，通用 CRUD `read_only` | 需要声明式多态关系 + 守卫；承担者类型映射与角色约束 |
| `org_hierarchy_node` | `(org_entity, org_id)`、`(org_entity, parent_org_id)`（父节点同实体域） | `org_id`、`parent_org_id` 仅树结构豁免；已有 hierarchy/version 关系 | 需要多态关系/守卫与 orphan 校验；父节点允许 null（根节点） |
| `org_adjustment_item` | `(target_entity, target_id)`（target_id 应用前可为 null） | `target_id` 仅多态豁免；relations 仅有 adjustment 外键 | 需要多态关系/守卫（写入时非空校验）；删除调整单 restrict |
| `org_entity_version` | `(org_entity, org_id)` + `manager_ref` 快照 | `org_id` 仅“历史版本快照列”豁免；`manager_ref` 无关系 | 主体 `(org_entity, org_id)` 按多态引用约束；`manager_ref` 明确 snapshot 语义、不建实时关系 |
| `org_data_permission` | `org_id`（权限映射存量列） | 仅通用豁免“权限映射表存量列，无数据库 FK 约束” | 属权限域（非负责人/组织关系主体），保持豁免但改为具体说明 + owner/expiry；不纳入本次多态改造 |

现有 `relation_contract` 的多态例外要求同 `source_field` 的多条关系都带约束且值域互斥，但 `role_constraint/target_constraint` 均约束**目标行字段**，无法表达“按本行 discriminator 选择目标表”。因此需要补齐 **discriminator 关系契约**（§4.4），否则：
- 无法表达 `(org_entity, org_id)` 的 `org` vs `org_unit` 目标选择；
- `(assignee_type, assignee_id)` 的 `user` vs `employee` 无法在现有目标字段上构造互斥约束；
- 守卫只能用两套独立存在性查询模拟，可能两个表同 id 时误通过。

### 2.5 豁免/门禁现状

- 组织相关 masterdata 字段（`position.org_unit_id/reports_to_position_id`、`org_role_assignment.org_id/assignee_id`、`org_hierarchy_node.org_id/parent_org_id`、`org_adjustment_item.target_id`、`equipment.org_id`、`location.org_id`、`location_class.org_id`、`rate_table.owner_org_id` 等）大量依赖统一通用理由“存量主数据引用字段未建模关系，纳入 MD-REL-05 基线”；缺少领域所有者和精确语义，无法区分“应建关系”与“设计上不建模”。
- `orgs.deletion_policy.restrict_on` 尚未覆盖新增的版本/角色/层级节点/调整行/安全映射，删除组织时可能留下悬空多态引用（与 OD S5 发现一致）。
- 现有 `masterdata_relation_lint` 只覆盖身份对象与关系契约结构，没有组织域引用对齐的专门规则；`org_model_lint` 目前只是 `metadata_model_lint` 别名。

---

## 3. 对齐决策（D-ORA）

| 编号 | 决策 | 理由 |
|---|---|---|
| D-ORA-01 | 法人引用统一以 `org` 为关系目标，强制 `target_constraint: {field: org_kind, value: legal_entity}`；`org_legal_entity` 视图禁止作为持久化关系目标 | 落实 OD 分类真源 `orgs.org_kind='legal_entity'`；避免视图成为隐式外键目标、避免 `org_functions` 投影谓词继续扩散 |
| D-ORA-02 | DDL 稳定优先：已有 database FK 的关系新增约束时显式保留 `enforcement: database`；现有 application 关系（含 view→org）保持 application；新增缺失引用使用 application；不新增 FK | `yaml_loader` 规则：约束字段缺省 enforcement 时会被判为 application 并影响生成 DDL；显式声明可保证 `sync_schema --check` 零漂移，不迫使本轮改物理 FK |
| D-ORA-03 | `org_unit` 目标按**真实语义**判定而非按字段名：真实 `org_units.id`（assignment/position）补 `org_unit` 关系；历史名实不符（resource_group.org_unit_id、招聘四字段）保留 `org` 目标，声明 `semantic_role: org_scope` 并修正描述 | 防止破坏现有 FK、编制校验与存量数据；同时用元数据显式歧义，杜绝“看到名字误改目标” |
| D-ORA-04 | 新增 `semantic_role: org_scope`（orgs 业务作用域）并迁移 `resource.org_id`、`user.primary_org_id`、历史名实不符字段；`home_org_unit` 仅用于真正 `org_unit` 语义 | 修复 home_org_unit 名与目标不一致；与新代码禁止裸 `org_id` 表达新语义（OD §9.2）一致 |
| D-ORA-05 | 负责人/汇报线四概念互不写入；投影/快照字段必须带 `projection_source`/`snapshot_source` + `deprecated`（或只读说明），并由唯一写手同步 | 落实 OD S2/S3/S8、D-OD9/D-OD10；杜绝多入口写负责人导致 as_of 漂移 |
| D-ORA-06 | 多态引用使用“同一 source_field 的多条关系 + `discriminator: {field, value}`”表达目标选择，配套声明式守卫；不生成 FK；删除用 restrict + 周期 orphan 检查 | 补齐现有 `role_constraint/target_constraint` 无法表达源行 discriminator 的能力缺口；符合 D-OD11 |
| D-ORA-07 | 历史快照/兼容投影不新增实时关系（`org_entity_version.manager_ref`、`purchase_*_legal_entity_id` 等），但必须显式 `snapshot_source`/`projection_source` 与具体豁免/说明；禁止通用基线豁免覆盖组织引用 | 快照与实时引用职责不同；同时满足 MD-META 豁免 owner/expiry 治理 |
| D-ORA-08 | 组织关系规则以 `ORG-REL-01..05` 进入 `ssot_lint` 的 `org` pack（不新增 pack），并纳入 pre-commit/full 统一报告 | 复用 MD-META P2 单报告出口与 fail-closed 门禁，避免另起 lint 孤岛 |
| D-ORA-09 | 禁止新业务引用新增通用 `(entity, id)` 多态字段；新业务引用必须使用具体语义字段并指向具体目标。通用多态仅保留给基础设施/横切角色表（`org_role_assignment`、`org_hierarchy_node`、`org_adjustment_item`、`org_entity_version`）并配 discriminator | 头部产品业务字段以强类型引用为主；通用多态只用于角色/范围等横切关系（见对标研究 §3.2） |
| D-ORA-10 | 人员主管解析模式必须显式声明/选择，禁止把部门负责人、岗位汇报、任职主管、指定人员模式隐式混用；投影/读侧由 facade 按声明模式解析；`assignment_supervisor` 方向沿用 OD S11 | 飞书 `report_mode_type` 明确四种模式；Oracle/Workday 以 Assignment/Position 为事实；避免隐式解析导致口径不可审计 |
| D-ORA-11 | 不强制 `org_unit.legal_entity_id == employment.legal_entity_id`：前者是组织默认法人属性，后者是雇佣法人事实；允许 global/secondment 差异，用 parity 报告/业务规则校验而非混写或硬约束 | SF 强一致约束不适用于我方多雇佣/全球派遣场景（对标研究 §1.3/§3.2） |
| D-ORA-12 | 单一事实与元数据驱动：组织引用 profile、负责人映射、legacy canonical、projection filter、parity 规则、结构多态白名单必须由 schema/config 元数据单一真源声明；lint/guard/parity 从元数据派生，禁止在 Python 中维护对象/字段/规则常量清单；`org_domain.yaml` 与 schema 声明块不得出现互相矛盾的真源 | MD-META P2“无匿名业务清单/豁免”与 SSOT-G1 元数据键（`legacy_registry/parity_registry/write_owners/projection_source/snapshot_source`）的延续；避免新规则成为第三套事实源 |

---

## 4. 声明规范与规则（详细设计）

### 4.1 法人引用声明（ORG-REL-01）

**规则**：非视图对象的法人语义字段（`legal_entity*` / `le_org_id` / `employer_legal_entity` / 描述为法人）必须满足以下之一：
1. 存在关系：`target: org`、`cardinality: N:1`、`target_constraint: {field: org_kind, value: legal_entity}`；
2. 明确快照：`snapshot_source` + 具体 `relation_exempt_reason`（含 owner/expiry），并在规则报告中归类为 snapshot 而非 live reference；
3. 明确非引用（docs-only 说明），不得避开覆盖检查。

标准声明示例（已有 DB FK，保留 DDL）：

```yaml
relations:
  - id: party_relation_to_le_org
    type: reference
    target: org
    source_field: le_org_id
    target_field: id
    cardinality: "N:1"
    enforcement: database            # 显式保留现有 FK；不能省略（缺省会被约束推断为 application）
    target_constraint:
      field: org_kind
      value: legal_entity
```

视图目标改造示例（application，无 DDL 变化）：

```yaml
  - id: org_unit_to_legal_entity
    type: reference
    target: org                    # 原 org_legal_entity（视图）改为 canonical org
    source_field: legal_entity_id
    target_field: id
    cardinality: "N:1"
    enforcement: application
    target_constraint:
      field: org_kind
      value: legal_entity
```

禁止：
- `target: org_legal_entity`（视图）作为任何持久化关系的 target；
- 只添加 `target: org` 而不加 `org_kind` 约束；
- 在通用豁免理由下保留未建模法人字段。

### 4.2 组织单元与 org 作用域声明（ORG-REL-02）

**规则**：
- 字段描述/语义为 `org_units.id` 或 `semantic_role: home_org_unit`：必须存在 `target: org_unit` 的 N:1/1:1 关系；禁止用 `org` 作为目标。
- `semantic_role: org_scope`：必须存在 `target: org` 关系（可带角色函数约束/业务约束，不强制 `org_kind=legal_entity`）；描述不得再写“组织单元/部门”。
- 字段名含 `org_unit_id` 且声明 `semantic_role: org_scope` 的存量字段：视为已登记的历史名实不符，保持 `target: org`；新增字段禁止再出现该组合（新字段必须名字/目标一致，按 OD §9.2 使用带语义前缀命名）。
- `resource_group_to_org_unit` 关系 id 改为 `resource_group_to_org_scope`（仅 schema/生成物，无 DDL 影响），避免关系名误导。
- `org_unit.security_org_id` 保持 `target: org` + `semantic_role: security_org`，仅做映射不授权。

### 4.3 负责人/汇报线声明（ORG-REL-03）

**规则**：
- `org_role_assignment` 必须声明两组多态关系（见 §4.4），且 `role_code=manager` 时执行一致性守卫：`org_entity=org ⇒ assignee_type=user`，`org_entity=org_unit ⇒ assignee_type=employee`；普通 CRUD `read_only` 不变，写入口仍仅 `OrgRoleService`。
- 投影字段只读且声明 `projection_source`：
  - `org.manager_id` → canonical `org_role_assignment.assignee_id`，writer `OrgRoleService`；增加 application 关系 → `user`（历史值域为 user，投影只读；添加关系不产生 FK）。
  - `org_unit.manager_employee_id` → 已有投影声明；保持 `org_unit_to_manager`（application → employee）。
  - `position.reports_to_position_id` → canonical `position_hierarchy_edge.reports_to_position_id`，writer `OrgHierarchyService`/岗位汇报服务；补 application 关系 → `position`。
  - `employee.manager_employee_id` → canonical `assignment.manager_employee_id`（主职），writer HCM 任职/投影服务；保留 `employee_to_manager` 关系；补 `projection_source` + `deprecated`（若与其他 OMC 任务合并，按 OMC-P1-5 统一落盘）。
  - `assignment.manager_employee_id` → 无岗位/历史兼容快照，新增 application 关系 → `employee`；不得反写 `position_hierarchy_edge` 或 `org_role_assignment`。
- 快照字段：
  - `org_entity_version.manager_ref`：`snapshot_source: {object: org_role_assignment, field: assignee_id, via: org_entity+org_id, sync: snapshot}`，保持无实时关系（或按 §4.4 对主体 `org_id` 建关系；manager_ref 不建）；`OrgAdjustmentService` 仍是唯一写入方。
- 守卫：沿用/扩展 `org_manager_projection` 与投影只读守卫，禁止对上述投影列直接 CRUD 写入；新增 `ORG-REL-03` 故障注入测试验证直写被拒（服务同事务写入放行）。

### 4.4 多态组织引用契约（ORG-REL-04）

**关系契约扩展（P0）**：为 `MetaRelation` 增加可选键 `discriminator: {field: <源对象字段>, value: <判别值>}`（`meta/core/models.py`、`yaml_loader.py`、`declaration_schema.py` 已知关系键/消费者、`relation_contract.py`、`declarative_guard_interceptor.py`/`guard_registry.py`、`schema_generator` 忽略该键不产 DDL）。
- 同一 `source_field` 允许存在多条关系，当且仅当：`discriminator.field` 相同、`value` 两两互斥且覆盖该字段枚举全部值（或显式声明允许的空值/缺省）；
- 守卫按源行 discriminator 值只选择匹配关系执行目标存在性校验；不匹配时不得用另一目标表“碰巧存在”而放行；
- `discriminator.value` 必须在源字段枚举中（若字段有 enum_values/枚举注册表），否则 relationship lint 报错。

声明示例：

```yaml
relations:
  - id: org_role_assignment_to_org
    target: org
    source_field: org_id
    cardinality: "N:1"
    enforcement: application
    discriminator: {field: org_entity, value: org}
  - id: org_role_assignment_to_org_unit
    target: org_unit
    source_field: org_id
    cardinality: "N:1"
    enforcement: application
    discriminator: {field: org_entity, value: org_unit}
  - id: org_role_assignment_assignee_user
    target: user
    source_field: assignee_id
    cardinality: "N:1"
    enforcement: application
    discriminator: {field: assignee_type, value: user}
  - id: org_role_assignment_assignee_employee
    target: employee
    source_field: assignee_id
    cardinality: "N:1"
    enforcement: application
    discriminator: {field: assignee_type, value: employee}
```

**适用范围与约束**：

| 对象 | 多态字段 | 关系组 | 守卫/删除策略 |
|---|---|---|---|
| `org_role_assignment` | `org_entity+org_id`、`assignee_type+assignee_id` | 上述 4 条 | `role_code=manager` 时 `(org_entity, assignee_type)` 必须 `(org,user)` 或 `(org_unit,employee)`；`orgs.deletion_policy.restrict_on` 增补角色表（按 org 实体）；orphan 作业纳入角色/组织 |
| `org_hierarchy_node` | `org_entity+org_id`、`org_entity+parent_org_id` | 每个 source_field 各 2 条（target org/org_unit） | 由 `OrgHierarchyService` 唯一写；父节点可为空；删除 restrict 覆盖层级节点/版本；orphan 作业检查节点引用 |
| `org_adjustment_item` | `target_entity+target_id` | target org / org_unit 各 1 条，`discriminator` 用 `target_entity`；`target_id` 可空（create 应用前） | 写入时非空校验；应用后必须存在；删除 restrict 覆盖调整单/明细 |
| `org_entity_version` | `org_entity+org_id` | 2 条（target org / org_unit） | 版本历史不可变；orgs 删除 restrict 覆盖版本表；`manager_ref` 走 §4.3 快照规则 |
| `org_hierarchy_node.parent_org_id` / `org_adjustment_item.target_id` | 允许 NULL | 关系声明不强制非空，由服务/守卫在非空时校验 | 避免破坏“根节点/创建前”合法空值 |

多态引用**不生成数据库 FK**；必须同时在 `meta/config/org_domain.yaml`（或其他集中声明位置）登记删除 restrict 覆盖，并纳入周期 orphan 检查（可复用现有 org/adjustment 校验作业，不新增表）。

### 4.5 快照/投影/豁免治理（ORG-REL-05）

- 组织相关引用禁止使用通用豁免理由“存量主数据引用字段未建模关系，纳入 MD-REL-05 基线”；每条豁免必须包含明确语义分类（snapshot / projection / polymorphic-unsupported-临时）与 `owner`、`expiry`（≤ 2027-06-30，到期复审）。
- `projection_source` / `snapshot_source` 字段必须具备只读守卫或 `deprecated` 声明（按现有 MD-META/OMC 元数据键），并与 canonical 写入路径一致：
  - `employee.manager_employee_id` 必须被识别为投影而非独立真源；
  - `position.reports_to_position_id` 与 `org_entity_version.manager_ref` 必须识别为投影/快照；
  - `org.manager_id`、`org_unit.manager_employee_id` 继续由 `OrgRoleService` 单写。
- `org_legal_entity` 视图字段只读；任何新 relation 不得以它为 target。
- `ORG-REL-01..05` 规则纳入 `ssot_lint` 的 `org` pack，`RULE_META` 提供 `severity/owner/source`，并在 `--fast` 与 full 均执行（新增规则不新增 pack）。

### 4.6 单一事实与元数据驱动契约（D-ORA-12 细化）

**4.6.1 组织引用 profile 单一真源**

在既有 `meta/config/org_domain.yaml` 增加 `relation_alignment` 段（不新建第三套配置文件），作为语义角色→目标/约束/处理器映射的唯一真源：

```yaml
relation_alignment:
  reference_profiles:
    legal_entity_scope:      {target: org, constraint: {field: org_kind, value: legal_entity}}
    employer_legal_entity:   {target: org, constraint: {field: org_kind, value: legal_entity}}
    org_scope:               {target: org}
    home_org_unit:           {target: org_unit}
    security_org:            {target: org}
    manager_projection:      {projection: true}
    position_reporting_projection: {projection: true}
  polymorphic_structural_objects:   # 仅这些对象的通用多态是结构设计；新增需 owner/expiry 评审
    - org_role_assignment
    - org_hierarchy_node
    - org_adjustment_item
    - org_entity_version
  manager_assignee_type_by_org_entity:  # 与 OrgRoleService、守卫、lint 同源
    org: user
    org_unit: employee
```

- `declaration_schema.SEMANTIC_ROLES` 与 `org_domain.yaml` profile keys 双向校验（新增/删除角色必须同步，禁止 `declaration_schema` 与 `org_domain.yaml` 各写一套映射）。
- 所有法人字段必须先声明语义角色（`legal_entity_scope`/`employer_legal_entity`），`ORG-REL-01` 从 profile 推导 target/constraint，不再用字段名正则作为主判据（正则仅作漏标检测辅助）。
- 负责人映射（`manager` 的 `org→user`、`org_unit→employee`）从 `manager_assignee_type_by_org_entity` 读取；`OrgRoleService._validate_assignee`、声明式守卫、`ORG-REL-03` 和测试共用该策略，不得在 Python 中另写一份字典。

**4.6.2 元数据键/派生契约的机器可校验扩展**

| 元数据键 | 现状/缺口 | 细化要求 |
|---|---|---|
| `projection_source` | 已有 `canonical_object/canonical_field/writer/mode/as_of`；**缺过滤条件**（如 manager 投影需限定 `role_code=manager`、`org_entity`、`assignee_type`） | 在 `field_projection` 允许键增加可选 `canonical_filter`（结构化键值，值支持 `$self.<field>` 与 `$policy.<path>`）；`ORG-REL-05` 校验 filter 字段存在于 canonical 对象、枚举值合法、`$policy` 路径来自 `org_domain.yaml`；parity 查询由该 filter 派生或校验一致性 |
| `snapshot_source` | 已有 `object/field/via/sync` | 保持现有键；`snapshot_source` 必须有 `via` 与 `sync`；快照字段同时挂精确 `relation_exempt_reason/owner/expiry`；`ORG-REL-05` 校验 via 字段存在 |
| `semantic_role` | 角色集合在 `declaration_schema`；目标映射无 profile | 由 `org_domain.yaml.relation_alignment.reference_profiles` 提供目标/约束；`SEMANTIC_ROLES` 双向校验；角色与关系 target/constraint 不一致报 `ORG-REL-02` |
| `write_owners` | 对象已有元数据块（org/org_unit/org_member） | 所有被投影/派生的 canonical 对象必须声明 `write_owners.entrypoints`；`ORG-REL-05` 校验 `projection_source.writer` 必须出现在 canonical 对象 `write_owners` 中 |
| `legacy_registry` / `org_domain.yaml legacy_fields` | 存在两份载体（schema 声明块 + `legacy_fields`）且内容互相矛盾（见 §10） | 单一真源收敛为 `org_domain.yaml legacy_fields`（生成 `legacy_registry.json`）；schema 块若保留必须由生成器/校验器保证逐条一致；修正把 `org_legal_entity`（视图）当 canonical 的错误条目 |
| `parity_registry` | 仅 `org.yaml` 有 1 条，且无统一执行器消费 | P2-4 使用现有 `bo.parity_registry` 元数据（`kind/query/owner/threshold/severity`）在各对象声明 parity；`meta/core/org_relation_contract.py` 从 schema 元数据读取并执行/报告（不写死查询清单） |
| 关系目标约束 | `target_constraint` 只校验结构，未校验值是否属于目标字段枚举 | 关系契约通用校验：`field` 存在于目标对象、`value/values` 属于目标字段 enum/策略枚举；`object_type: view` 的目标禁止作为关系 target（通用规则，不写死对象名） |
| 候选/展示 target_bo | `party_relation.le_org_id` 等 UI 使用 `org_legal_entity` 视图收窄候选 | 明确区分**持久化关系目标**与**只读候选面**：关系 target 必须为 `org`；`value_help` 可指向只读视图，但 `ORG-REL-01` 校验该视图定义引用的基表/谓词与 profile 一致；禁止写/外键经视图 |
| 读取入口 | 多个服务可能自行拼组织查询 | 统一走现有读取 facade（优先扩展 `org_context_resolver`/Org read service）；读侧按声明模式解析（D-ORA-10），不得在服务内隐式混用部门负责人/岗位/任职模式 |

**4.6.3 语义角色与目标一致性矩阵（profile 驱动）**

| 字段语义角色 | 目标 | 关系约束 | 允许投影/快照 | 禁止 |
|---|---|---|---|---|
| `legal_entity_scope` | `org` | `org_kind=legal_entity` | 允许 view 候选面，不允许 view target | target=view/org_unit/无约束 org |
| `employer_legal_entity` | `org` | `org_kind=legal_entity` | projection（employee.org_id）、snapshot 不适用 | 写入人事组织 org_unit |
| `org_scope` | `org` | 无 kind 约束（可按业务 profile 加） | 可作为历史名实不符字段语义 | target=org_unit / 描述写部门 |
| `home_org_unit` | `org_unit` | 无 | 允许派生（assignment） | target=org |
| `security_org` | `org` | 无（org_unit→org 映射） | projection 说明 + restrict | 复制权限 |
| `manager_projection` | 由 canonical 推导 | — | 必须 `projection_source` + 只读守卫 | 直写/多写手 |
| `position_reporting_projection` | `position` | — | 必须 `projection_source` + 只读守卫 | 与岗位边互写 |

**4.6.4 规则实现约束（单一入口、无硬编码清单）**

- `ORG-REL-01..05` 必须基于 schema 元数据（`semantic_role`、`relations`、`projection_source`、`snapshot_source`、`parity_registry`、`write_owners`、`legacy_registry`、`org_domain.yaml` 策略）扫描，不得在 lint 源码中硬编码对象/字段清单；`polymorphic_structural_objects` 与历史名实不符映射唯一位于集中配置并允许带 `owner/expiry` 审计。
- 故障注入/守卫自动绑定由 `relation_contract`/`guard_registry` 从关系声明 + `discriminator` 派生；不得为每个对象手写一套 guard 映射。
- `ORG-REL-*` 规则遵循 MD-META 统一报告契约：`ssot_lint --json` 的 org pack `rules[]` 暴露规则元数据，`checks` 中输出机器可读 issues（`code/object/field/relation/path`），`--fast`（pre-commit）与 full 均运行、无跳过盲区；parity 结果作为独立 check 或规则子项输出，字段稳定。

---

## 5. 实施任务

### P0：契约与门禁基础设施（无业务行为变更）

| 任务 | 内容 | 验收 |
|---|---|---|
| ORG-ALIGN-P0-1 | 关系契约支持 `discriminator`：扩展 `models/yaml_loader/declaration_schema(consumers)/relation_contract/declarative_guard_interceptor/guard_registry/schema_generator`；`REL-C-06` 识别 discriminator 互斥多态；新增校验（discriminator 字段存在、值在源枚举内、同 source_field 目标覆盖完整） | 单测：同 id 双目标仅按 discriminator 命中；缺 discriminator 报结构错；生成 DDL 不变；既有 REL-C 测试全绿 |
| ORG-ALIGN-P0-2 | `SEMANTIC_ROLES` 新增 `org_scope` 并登记消费者/校验；更新 `meta/tests/declaration/test_metadata_lifecycle_contract.py` 等期望 | `declaration_gate` 0 错；`home_org_unit`/`org_scope` 语义测试通过 |
| ORG-ALIGN-P0-3 | 新增 `meta/core/org_relation_contract.py`（ORG-REL-01..05 纯校验）与 `org_domain.yaml.relation_alignment` profile 读取；**从 schema/config 元数据通用扫描**，不得硬编码对象/字段清单；接入 `ssot_lint` org pack / `org_model_lint` / `RULE_META`；不新增 pack | `ssot_lint --fast/full --json` 输出新规则且 violations=0；pre-commit 与 full 同 schema；新增未列入代码的对象/字段也会自动被规则检出 |
| ORG-ALIGN-P0-4 | 组织引用豁免守卫：禁止组织 masterdata 引用使用通用基线理由；豁免必须精确分类 + owner/expiry；字段级引用用 `relation_exempt_*`，对象/规则级例外复用统一 `org_scope_exemptions.yaml`（不新增第三套清单）；结构多态白名单放 `org_domain.yaml` 并带 owner/expiry | 缺 owner/expiry/通用理由失败测试；`ssot_lint` 失败注入 |
| ORG-ALIGN-P0-5 | 单一事实元数据收口：修正 `org_domain.yaml legacy_fields` 将 `org_legal_entity`（视图）作为 canonical 的错误条目、`legacy_tables` 对应 canonical、`org_role_policy` 增加 `manager_assignee_type_by_org_entity`；`declaration_schema.SEMANTIC_ROLES` 与 profile keys 双向校验；关系契约通用校验 `target_constraint/role_constraint` 的 field/取值属于目标枚举及 `object_type: view` 禁止作关系 target；`field_projection` 支持 `canonical_filter` 并登记消费者；schema 对象 `legacy_registry` 与 `legacy_fields` 一致性校验/生成 | legacy 矛盾项修正且漂移检查通过；view 作为 relation target 通用失败；非法约束枚举值失败；projection filter 字段/策略路径校验失败；`declaration_gate` 0 错 |
| ORG-ALIGN-P0-6 | parity 元数据执行器：`org_relation_contract` 从各对象 `bo.parity_registry` 读取声明（kind/query/owner/threshold/severity）并执行/输出，禁止 Python 内置查询清单；将结果接入 `ssot_lint --json` 稳定字段/检查；同时纳入 `value_help` 视图候选面与 profile 谓词一致性校验 | 新增/修改 schema 的 parity 条目自动被发现执行；SQL 阈值越界注入使 `ssot_lint` 失败；`--fast/full` 字段契约一致 |

### P1：Schema 关系与元数据对齐（不改变运行期业务逻辑）

| 任务 | 涉及对象/字段 | 内容 | 验收 |
|---|---|---|---|
| ORG-ALIGN-P1-1 | `org_unit`、`asset_financial_link`、`benefit_group`、`benefit_plan_year`、`benefit_program`、`party_relation`、`transfer_order`、`employee`、`employment`、`offer`、`global_assignment`、`expense_budget`、`expense_corporate_card`、`purchase_order`、`purchase_contract` | 按 §2.1/§4.1 完成法人引用 target/constraint/显式 enforcement；`party_relation` 描述改 `org_kind` 谓词；快照字段补 `snapshot_source` + 精确豁免；移除 `expense_*` 通用豁免；`employee.org_id` 补投影来源说明 | 无 `target: org_legal_entity` 关系；所有 live 法人引用带 `org_kind=legal_entity`；`sync_schema --check --against snapshot --tracked-only` 零漂移；生成物 `--check` 全绿 |
| ORG-ALIGN-P1-2 | `assignment`、`position`、`resource_group`、招聘四表、`resource`、`user`、`org_unit`、`org_member` | 按 §2.2/§4.2：assignment/position 补 `org_unit` 等 application 关系并删通用豁免；招聘/resource_group 保留 org 目标并加 `org_scope` + 描述；resource_group 关系 id 更名；resource/user 迁 `org_scope`；核对 org_member/org_unit 关系完整 | ORG-REL-02 0 违规；`resource_group` UI/value_help 与 FK 仍指 orgs；不产生 DDL 差异 |
| ORG-ALIGN-P1-3 | `org_role_assignment`、`org`、`org_unit`、`position`、`assignment`、`employee`、`org_entity_version` | 按 §2.3/§4.3/§4.6：`org_role_assignment` 补 4 条多态关系 + 守卫；`org.manager_id` 补 application→user + `projection_source`（含 `canonical_filter`: role_code=manager/org_entity=org/assignee_type=user/org_id=$self.id）；`org_unit.manager_employee_id` 补/校验 `projection_source` filter；`position`/`employee`/`assignment` 补投影/快照声明（`canonical_filter` 引用 `position_hierarchy_policy.primary_code` 等策略）与缺失关系；`org_entity_version.manager_ref` 标 `snapshot_source` 与精确豁免；扩展 `org_manager_projection` 从 profile+discriminator 元数据绑定覆盖投影列直写拒绝 | ORG-REL-03/05 0 违规；四概念互写故障注入被拒；投影 filter 与 canonical 校验通过；字段只读测试通过；`org_role_assignment` 多态关系与 `assignee_type` 映射从 `org_domain.yaml` 单源读取校验通过 |
| ORG-ALIGN-P1-4 | `org_role_assignment`、`org_hierarchy_node`、`org_adjustment_item`、`org_entity_version`、`org_data_permission` | 按 §2.4/§4.4：为前四类多态字段补双目标关系 + discriminator + 守卫；`org_data_permission.org_id` 保持权限域但升级精确豁免说明；扩展 `orgs.deletion_policy.restrict_on` 覆盖角色/版本/层级节点/调整项/安全映射；复核/扩展 orphan 校验 | ORG-REL-04 0 违规；错 discriminator/错目标/两表同 id 场景守卫只命中正确目标；删除组织被 restrict；orphan 报告 0 意外项 |
| ORG-ALIGN-P1-5 | `org_domain.yaml legacy_fields/legacy_tables/write_owners`、相关 schema 描述、生成物 | 登记历史名实不符字段语义映射（org_unit_id→orgs 作用域）与负责人投影/快照说明；修正 `org_unit.legal_entity_id` canonical 为 `org(org_kind=legal_entity)`、`org_unit.security_org_id` 映射语义说明；更新 `org_legal_entity.yaml` 头部陈旧注释（org_functions 谓词→org_kind）与 `party_relation.le_org_id` 描述；为 touched 对象补 `write_owners`/`parity_registry`/schema 块同步；重新生成受影响生成物并过 hook | `legacy_registry --check`、`metadata_model_lint`、`masterdata_registry --check` 等全绿；doc/字段/legacy canonical 单一一致；无生成物手改 |

### P2：回归、故障注入与文档收口

| 任务 | 内容 | 验收 |
|---|---|---|
| ORG-ALIGN-P2-1 | 新增/更新测试：`test_org_relation_alignment.py`（规则 ORG-REL-01..05 正反例）、relation contract discriminator 测试、guard 故障注入（直写投影、错多态目标、删除 restrict、orphan）、schema 元数据断言（target/constraint/enforcement/semantic_role） | 测试全绿；故意破坏任一 target/constraint/discriminator/豁免即失败 |
| ORG-ALIGN-P2-2 | 全量门禁回归：`ssot_lint --json`、`declaration_gate --json`、`metadata_model_lint`、`masterdata_relation_lint`、`sync_schema --check --against snapshot --tracked-only`、全部生成物 `--check`、`test.py` 相关套件 | 全绿且 `checks` 不减少；报告字段契约不变 |
| ORG-ALIGN-P2-3 | 更新父规格 §P1-1 勾选与实施记录、OD 关联任务注记（OMC-P1-4/P1-5 已合并范围）、索引重生 | 文档状态与代码一致 |
| ORG-ALIGN-P2-4 | 在 org/org_unit/position/employee/assignment/employment 的 **schema `parity_registry` 元数据**声明并执行 parity：`org.manager_id` ↔ `org_role_assignment` 有效 manager、`org_unit.manager_employee_id` ↔ `org_role_assignment`、`position.reports_to_position_id` ↔ `position_hierarchy_edge`、`employee.manager_employee_id` ↔ 主职 `assignment`/未来 `assignment_supervisor`；`org_unit.legal_entity_id` 与 `employment.legal_entity_id` 差异作为显式报告（global/secondment 例外）；新增业务多态检测（D-ORA-09）与主管解析模式一致性检查（D-ORA-10） | parity 元数据逐条由执行器发现、报告 0 意外差异；差异用例可复现；SF 式双口径漂移可被测试捕获；无 Python 硬编码 parity 清单 |
| ORG-ALIGN-P2-5 | SSOT/元数据漂移守卫测试：`org_domain.yaml legacy_fields` ↔ schema `legacy_registry` / `legacy_registry.json` 一致；`org_role_policy` ↔ OrgRoleService/守卫/规则行为一致；`SEMANTIC_ROLES` ↔ profile keys 双向一致；`field_projection` 全部 keys 在 consumers/parser/lint 登记；view 目标禁止、非法约束枚举、value_help 视图谓词一致性各故障注入；lint 源码无对象/字段硬编码审计 | 任一配置/ schema/服务映射不一致或新增硬编码清单时失败；`declaration_gate`、`ssot_lint`、相关单测全绿 |

---

## 6. 兼容性、DDL 稳定性与回滚

- **DDL 零漂移红线**：P1 所有改动先只动 YAML 元数据；提交前必须跑
  `python -m meta.tools.sync_schema --check --against snapshot --tracked-only`。
  若因误省 `enforcement` 导致 FK 变化，必须修正为显式 `enforcement: database`（保留）或 `application`（保持无 FK），不得直接更新 snapshot 掩盖问题。
- **不改运行期写路径**：`OrgRoleService`、`OrgAdjustmentService`、`OrgHierarchyService`、HCM assignment 服务保持唯一写手；P1 只补充声明、守卫与只读投影约束。
- **读兼容**：`org_legal_entity` 视图继续服务查询与 DTO；关系 target 改 `org` 后查询路径/显示不变（UI `target_type=org` 需同步确认展示）。
- **回滚**：每项 YAML 改动可独立回退到上一提交；生成物通过 generator 重生成回退；无数据迁移脚本需执行（多态关系/约束为应用层校验；已有数据若存在非法引用，由 orphan 检查先报告，不自动删改）。

---

## 7. 验收与故障注入

### 7.1 必跑命令

```powershell
python -m meta.tools.ssot_lint --json
python -m meta.tools.declaration_gate --json
python -m meta.tools.metadata_model_lint --json
python -m meta.tools.masterdata_relation_lint
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python d:\filework\test.py --root d:\filework\mgi-impl-worktree --file meta/tests/declaration/test_org_relation_alignment.py
python d:\filework\test.py --root d:\filework\mgi-impl-worktree --file meta/tests/declaration/test_relation_contract_enforcement.py
```

期望：`ssot_lint --json` `ok=true, packs=2, violations=0`，ORG-REL 规则无违规；`declaration_gate` 0/0/0；schema snapshot 零漂移；相关测试全绿。

### 7.2 故障注入矩阵

| 注入 | 期望 |
|---|---|
| 新关系 `target: org_legal_entity` | ORG-REL-01 ERROR（禁止视图目标） |
| 法人字段 `target: org` 但缺 `org_kind=legal_entity` 约束 | ORG-REL-01 ERROR |
| 已有 DB FK 法人关系加约束但省略 `enforcement` | `sync_schema --check` 报 DDL 漂移，阻断提交 |
| `assignment.org_unit_id` 关系仍指向 `org` | ORG-REL-02 ERROR |
| `home_org_unit` 字段目标不是 `org_unit`；或 `org_scope` 字段描述/目标为 org_unit | ORG-REL-02 ERROR |
| 历史名实不符字段未标 `org_scope`/未更新描述 | ORG-REL-02 ERROR |
| 直接 UPDATE `org.manager_id` / `org_unit.manager_employee_id` / `position.reports_to_position_id` / `employee.manager_employee_id` | ORG-REL-03 / 投影守卫拒绝（唯一服务写手放行） |
| 多态关系缺 `discriminator`、值域重复/未覆盖枚举 | ORG-REL-04 / 关系契约结构 ERROR |
| `(org_entity=org, org_id=5)` 但 id=5 同时存在于 org/org_unit，按 `org_unit` 目标不应被误判通过 | discriminator 守卫仅校验匹配目标；错目标触发不存在/错配拒绝 |
| 删除被角色/版本/层级节点/调整行引用的组织 | 删除 restrict 拒绝 |
| `purchase_legal_entity_id` 等快照缺 `snapshot_source` 或豁免缺 owner/expiry；使用通用“存量主数据引用字段未建模关系”豁免 | ORG-REL-05 / ssot_lint 豁免台账 ERROR |
| 新增 `(org_entity, org_id)` 多态字段但无关系/守卫 | ORG-REL-04 ERROR |
| 新业务单据新增通用 `(entity,id)` 多态组织引用而非具体语义字段 | ORG-REL-04 / D-ORA-09 ERROR（仅基础设施/角色表白名单） |
| 主管解析模式未显式声明，或部门负责人/岗位/任职/指定人员模式隐式混用 | ORG-REL-03 / D-ORA-10 ERROR |
| `org_unit.legal_entity_id` 与 `employment.legal_entity_id` 不一致（非 global/secondment 例外） | parity 报告告警 + 业务规则校验；不得通过硬约束/自动改写混写 |
| `target_constraint/role_constraint` 的 field 不存在于目标对象，或 value 不在目标枚举/策略值域 | 关系契约通用 ERROR（不依赖 org 特判） |
| `projection_source` 缺 `canonical_filter`、filter 字段不存在于 canonical、writer 不在 canonical `write_owners` | ORG-REL-03/05 ERROR |
| `legacy_fields` 把 `org_legal_entity` 视图写成 canonical，或 schema `legacy_registry` 与 `legacy_fields` 不一致 | SSOT 漂移守卫 / `legacy_registry --check` ERROR |
| `org_role_policy` 的 manager 映射与 `OrgRoleService`/守卫/规则出现分叉 | SSOT 单源测试失败（须同读 `org_domain.yaml`） |
| `value_help.target_bo` 指向与 profile 谓词不一致的视图，或持久化 relation 以 view 为 target | ORG-REL-01 ERROR（区分读候选面 vs 写目标） |
| 在 `meta/core/org_relation_contract.py` 内硬编码对象/字段/parity 查询清单 | 源码守卫测试失败；新增 schema 对象/字段必须被通用规则自动扫描 |

---

## 8. 非目标与未决项

- 不评估/不执行 `org` 与 `org_unit` 物理合并（保留 OD-P4-5 评估结论）。
- 不将招聘/资源组历史 `org_unit_id` 改造成真正 `org_unit` 语义（已记录 D-ORA-03；若产品后续确认切真 org_unit，需另立数据迁移/服务改造规格，包含 DDL FK 目标迁移与数据回填校验）。
- 不改变权限解析来源与 `org_data_permissions` 权限模型；只升级其豁免说明。
- 不重写 `org_role_assignment`/`org_unit.manager_employee_id` 的服务写入逻辑；仅使其声明、投影来源与守卫一致。
- 与 OMC-P1-4/P1-5 范围重叠项（删除 restrict、`projection_source` 补齐、schema-true 夹具）按本规格验收标准合并执行，避免重复改动同一字段。

---

## 9. 头部产品对标结论（2026-12-23）

> 完整分产品研究、来源与矩阵见 [research-org-relation-alignment-head-products-2026-12-23.md](research-org-relation-alignment-head-products-2026-12-23.md)。

**对标摘要**

| 产品 | 关键做法 | 对我方规格的校准 |
|---|---|---|
| Workday | Supervisory Org 承载 Position/任用；组织由经理 Position 管理；Role Assignment 支持 Manager/HR Partner 等组织角色；Company/Cost Center 等独立组织类型 | 支持 `org`/`org_unit` 分表、`org_role_assignment` canonical、投影只读；Position 归属/汇报必须显式关系 |
| Oracle HCM | Legal Entity 独立法律主体；HCM Tree 分层 Legal Employer/BU/Department；Assignment 为核心事实并承载主管关系 | 支持 `employment.legal_entity_id` + `assignment.org_unit_id` 双源与 OD S11 `assignment_supervisor` 方向；法人引用须约束 |
| SAP SuccessFactors | Legal Entity 最高 Foundation Object 且 1:1 company code；Position 的 Legal Entity 需与 Job Info 一致；Job Info 与 Position/Matrix 存在双口径漂移风险 | 不盲抄“Position 法人必须等于雇佣法人”（我方支持多雇佣/全球派遣，D-ORA-11）；但必须做 parity（ORG-ALIGN-P2-4） |
| Dynamics 365 | Position 属于 Department、Reports-to Position；Position hierarchy types 表达多层级/矩阵 | 支持 `position_hierarchy_edge` canonical + `position.reports_to_position_id` 投影；`position.org_unit_id` 必须建关系 |
| 北森 | 多维组织并行；任职记录承载任职部门/任职机构/直线/虚线经理/是否部门负责人；区间化 | 支持组织/法人分离、投影/快照只读与区间化；组织负责人不落组织表可写列 |
| 飞书 People | 部门/公司/地点/成本中心/自定义组织；`manager_type` 实线/虚线/第二实线；`report_mode_type` 按部门负责人/职务/岗位/指定人员解析 | 新增 D-ORA-10：严禁隐式混用解析模式；读侧走 facade；角色/负责人投影派生 |

**由对标新增/强化的要求**

1. **D-ORA-09**：仅基础设施/角色表允许通用多态；业务字段必须具体语义化并指向具体实体，加入 ORG-REL-04 校验与测试。
2. **D-ORA-10**：主管解析模式显式化；现有投影只作为 canonical 的只读视图，未来 `assignment_supervisor` 为人员汇报主模型，不在本规格另造第二张汇报表。
3. **D-ORA-11 + ORG-ALIGN-P2-4**：`org_unit.legal_entity_id` 与 `employment.legal_entity_id` 语义不同，允许 global/secondment 差异；通过 parity 报告与业务规则校验，不做混写/硬约束。
4. **投影 parity 必须落地**：四类负责人/汇报投影与 canonical 的 parity 测试/作业（P2-4）与声明门禁同等重要，避免 SF 式双口径漂移。

---

## 10. 单一事实与元数据模型驱动审视（2026-12-23）

> 审视对象：组织关系对齐规格、OD 元数据声明、`meta/config/org_domain.yaml`、`meta/core/declaration_schema.py`、`meta/tools/metadata_model_lint.py` 与既有 `legacy_registry/parity_registry/write_owners/projection_source/snapshot_source` 元数据键。目标：确认“事实只有一个真源、规则由元数据驱动、派生视图/投影/候选面不反客为主”。

### 10.1 发现的单一事实冲突/缺口（需在实现前修正）

| # | 冲突/缺口 | 证据 | 处置（已写入任务） |
|---|---|---|---|
| S1 | **legacy canonical 与法人真源冲突**：`org_domain.yaml legacy_fields` 把 `org_unit.legal_entity_id` 的 canonical 写成 `org_legal_entity.id`（视图），removal_gate 要求“法人主体引用全部切到 org_legal_entity”；`legacy_tables` 同样含 `org_legal_entity` | `meta/config/org_domain.yaml` L134-139/L178-183；`org_unit.yaml legacy_registry` 同 | 修正为 `org(org_kind=legal_entity)`；`org_legal_entity` 仅读模型/候选面；视图 `object_type: view` 禁止 relation target；更新 `legacy_registry.json` 与 schema 块 |
| S2 | **`org_role_policy` 与运行时映射不一致**：配置声明 `assignee_types_by_role: {manager: [employee, user]}` 未区分 `org_entity`；`OrgRoleService._validate_assignee` 实际按 `org→user, org_unit→employee` 校验；守卫/新规则若各自实现会形成三份规则 | `org_domain.yaml` L67-70；`org_role_service.py` L142-148；本规格 §2.3 | P0-5 在 `org_role_policy` 增加 `manager_assignee_type_by_org_entity`，服务/守卫/lint/测试统一从该元数据读取 |
| S3 | **投影来源不可判定**：`projection_source` 只有 `canonical_object/canonical_field/writer/mode/as_of`，无法表达“manager role_code + org_entity + assignee_type”这一关键过滤；parity 只能靠人写 SQL | `org.yaml` L274-278/L365-369/L436-440；`org_unit.yaml` L121/136/152/169；`declaration_schema.py` L225-228 | P0-5 扩展 `field_projection.canonical_filter`（结构化、可引用 `$self.<field>`/`$policy.<path>`），lint、守卫、parity 共用同一过滤语义 |
| S4 | **`parity_registry` 有元数据无执行器**：仅 `org.yaml` 1 条 parity 查询；`ssot_lint`/tools 无消费执行入口（SSOT-G1 仅解析/声明校验） | `org.yaml` L46-52；`grep parity_registry` 仅 declaration/yaml_loader/models/ssot schema | P0-6 从 schema `bo.parity_registry` 元数据通用执行并在 `ssot_lint --json` 稳定输出；P2-4 补齐组织 parity 条目，禁止 Python 写死查询 |
| S5 | **旧注释/描述仍描述旧判据**：`org_legal_entity.yaml` 头部说明写“判据取 org_functions 职能而非 org_kind”；实际 `view_definition` 已是 `WHERE o.org_kind='legal_entity'`；`party_relation.le_org_id` 描述仍写 `org_functions(function_type='legal_entity')` | `org_legal_entity.yaml` L6-14/L37-41；本规格 §2.1 | P1-5 统一改为 `orgs.org_kind='legal_entity'`；文档/元数据/视图 SQL 单一判据；`ORG-REL-01` 以 `semantic_role` + profile 为主判据 |
| S6 | **`SEMANTIC_ROLES` 与引用 profile 无单一映射**：角色集合在 `declaration_schema.py`，目标/约束仅存在于零散关系与规格文字；`org_scope` 加入后容易出现多处映射 | `declaration_schema.py` L122-130；本规格 P0-2 | P0-3/P0-5：`org_domain.yaml.relation_alignment.reference_profiles` 为映射真源，`SEMANTIC_ROLES`/lint/guard/UI 推导均对其双向校验 |
| S7 | **legacy 双载体漂移风险**：`org_domain.yaml legacy_fields` 与 schema 对象级 `legacy_registry` 重复登记（org/org_unit/org_member 三处内容互相拷贝），无强制一致性校验 | `org.yaml` L21-45、`org_unit.yaml` L16-40、`org_member.yaml` L33-39 vs `org_domain.yaml` L103-157 | 单一真源收敛为 `org_domain.yaml`；若保留 schema 镜像声明，必须由生成/校验测试逐条比对（P0-5/P2-5） |
| S8 | **规则若按 P1 清单逐对象编写会形成新匿名清单**：当前草稿 P1/P2 以对象/字段清单描述目标，若实现时照抄成 Python 列表会违反 MD-META P2 | 本规格 §2/§5；MD-META P2“无匿名业务清单/豁免” | P0-3/P2-5：规则按 `semantic_role`/relations/meta 块通用扫描；唯一白名单（结构多态、历史名实不符映射）放 `org_domain.yaml` 并带 owner/expiry；源码审计测试 |
| S9 | **视图候选面与持久化目标被混为一谈**：`org_legal_entity` 是 `party_relation.le_org_id` 等的 value_help 候选收窄视图（只读、不写），但规格早期措辞容易被理解为视图全部禁用/或继续作为关系 target | `org_legal_entity.yaml` L5-23/L31-45（`object_type: view`、`auto_crud: false`）；`org_domain`/F1 注释 | 明确分层：relation target 必须 canonical `org`；value_help 允许只读 view 候选面，但 `ORG-REL-01` 校验 view 定义谓词与 profile 一致；禁止通过 view 写/FK |
| S10 | **`org_unit.security_org_id` legacy 语义含混**：legacy_fields 的 canonical 写 `org.id`/mode read_only_projection/removal_gate 停用 backfill 改实时映射，与“org_unit→org 映射字段保持”表述冲突 | `org_domain.yaml` L146-151/L178-183；`org_unit.yaml` L35-40 | P1-5 将映射语义写清：映射来源=`org_unit_security_org_mapping`/`org_unit_security_org_backfill`，目标=`org`，读写归属与 removal_gate 与 schema/parity 一致，不混写为 org.id 真源 |

### 10.2 元数据驱动落地原则（已并入 §4.6 / P0 / P2-5）

1. **单源策略表**：所有组织语义角色→目标/约束、manager 类型映射、结构多态白名单、legacy canonical 只放 `meta/config/org_domain.yaml`；Python 仅消费，不复制映射。
2. **schema 元数据即契约**：`semantic_role/projection_source/snapshot_source/write_owners/legacy_registry/parity_registry` 均走 `declaration_schema -> yaml_loader/model -> consumers -> lint/generator -> runtime guard/parity` 全链路；任何新键同步登记 consumers，否则 `declaration_gate`/`L-M2` 失败。
3. **规则纯元数据扫描**：`ORG-REL-01..05` 不引用对象/字段硬编码清单；对象新增或改名后规则自动覆盖；故障注入测试需证明“新增一个未列入规则源码的非法字段仍被检出”。
4. **视图/候选面边界**：`object_type: view` 通用禁止为关系 target；value_help 视图只读且谓词需与 canonical profile 一致；不允许把只读视图当作事实源写回归。
5. **报告单一出口**：`ssot_lint --json` 的 org pack `rules[]` + checks 输出 ORG-REL 与 parity 结果；pre-commit `--fast` 运行同一规则集；不新增第二套报告/清单。
6. **DDL/生成物零漂移**：所有元数据变更后由生成器重生 `legacy_registry.json`、`masterdata_registry.json`、规则/字段矩阵等并过全部 hook；不得手改生成物；`sync_schema --check --against snapshot --tracked-only` 必须零漂移。

---

## 11. 实施记录（2026-12-23，ORG-ALIGN P0/P1/P2）

- **P0 契约/工具链**：新增 `meta/core/org_relation_contract.py`（ORG-REL-01..05 纯元数据扫描 + parity 元数据执行器）；`org_domain.yaml` 增加 `relation_alignment`（reference_profiles / polymorphic_structural_objects / legacy_semantic_mappings / legacy_view_targets / supervisor_resolution_policy）与 `org_role_policy.manager_assignee_type_by_org_entity`，`org_domain.py` 双向校验并导出 `get_manager_assignee_type/get_relation_alignment`；`OrgRoleService`、守卫 `org_role_assignee_consistency`、lint 同读配置。
- **P0 元数据键**：`MetaRelation.discriminator` + yaml_loader + declaration_schema/consumers + relation_contract（本地结构校验、源枚举覆盖、多态组判别、视图 target 通用禁止、target_constraint 值域走枚举注册表）；`field_projection.canonical_filter` 校验（`$self`/`$policy`/枚举值）；`schema_generator` 忽略 discriminator 不生成伪 FK；`guard_registry.relation_target_exists` 按 discriminator 分支隔离校验；`DeclarativeGuardInterceptor` 自动绑定。
- **P1 schema/策略**：法人引用 4 类改造（5 个视图 target → `org + target_constraint org_kind=legal_entity`；DB-FK 关系显式 `enforcement: database` 保零漂移；缺失引用补 application）；`assignment/position/employee/employment` 关系补齐；`position.reports_to_position_id` 投影 + 守卫；历史名实不符 `org_unit_id` 标 `semantic_role: org_scope` 并登记；`org_role_assignment` / `org_hierarchy_node` / `org_adjustment_item` / `org_entity_version` 多态双目标 + discriminator；`org.manager_id` / `org_unit.manager_employee_id` / `employee.manager_employee_id` 投影元数据与 canonical_filter 补齐；`purchase_*` 快照声明；`legacy_fields/legacy_registry` 修正并重生 `legacy_registry.json`；`orgs/org_unit` 删除 restrict 覆盖 role/version/hierarchy/adjustment/security 映射。
- **P2 门禁/测试**：7 条 parity 元数据项（org/org_unit/position/employee/assignment/employment）并由 `ssot_lint --json` 稳定输出 `org_relation_parity`；ORG-REL-01..05 并入 metadata_model_lint org pack 与 `ssot_lint` fast/full；新增 `meta/tests/declaration/test_org_relation_alignment.py` 覆盖 target=view、错 target、缺 constraint、缺 discriminator、通用豁免复活、业务多态、supervisor 未声明、legacy 漂移、canonical_filter、writer 越权、manager 守卫、投影直写、parity 阈值注入。
- **验证证据**：`ssot_lint` full 11 checks 全绿；`declaration_gate`/`metadata_model_lint`/`masterdata_relation_lint` exit 0；`sync_schema --check --against snapshot --tracked-only` 0 漂移；`legacy_registry --check` OK；相关测试文件全通过（含新 13 用例）。
