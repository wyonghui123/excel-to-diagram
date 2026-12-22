# 研究：组织关系对齐 —— 头部产品对标（2026-12-23）

> 状态：研究完成（v1.0，2026-12-23）
> 服务规格：[spec-org-relation-alignment-2026-12-23.md](spec-org-relation-alignment-2026-12-23.md)
> 关联研究：[spec-org-domain-unification-2026-12-18.md](spec-org-domain-unification-2026-12-18.md) §10（组织域通用对标）；本文只聚焦**组织关系对齐/引用完整性**，不重复 UI、岗职、权限产品全景。
> 范围：法人/公司实体、HCM 组织单元、组织负责人、岗位汇报线、人员直属主管、多态组织引用、区间化与 parity、删除保护。
> 非目标：不改变既有 OD 分表决策；不引入新产品功能；不做产品功能复刻。

---

## 0. 结论摘要（≤20 行）

```text
1. 头部产品均把 Legal Entity/Company、组织单元（Supervisory Org / Department / Business Unit）、
   岗位（Position/Job）、任职（Assignment）分对象建模；没有产品用“视图/宽表”作持久化外键目标。
   → 支持我们 D-ORA-01（法人引用 target=org + org_kind 约束，org_legal_entity 仅读模型）。
2. 组织负责人普遍是“角色/岗位/任职”派生事实，不鼓励直接在组织表写负责人：
   Workday  supervisory org 由经理 position 管理；Oracle 通过 assignment supervisor；北森/飞书
   区分直线/虚线/第二实线；SF 通过 Job Info 与 Position/Matrix 关系，且存在两套口径漂移风险。
   → 支持我们四概念分离 + 投影只读；缺口是人员汇报关系区间化（OD S11 / assignment_supervisor）。
3. 产品在“写路径”上倾向强类型 FK/明确语义字段；通用 (type,id) 多态仅出现在角色/范围配置等
   横向关系（Workday assignable role、SF Matrix Relationship 等），且必须带类型校验或配置约束。
   → 支持我们 discriminator 多态契约，但限制其仅用于基础设施/角色表，禁止新业务引用滥用。
4. 区间化（effective_from/to）与主标志（primary）是主流；单列 manager 字段只应作为投影/快照。
   → 支持我们投影/快照与 parity 规则；SF Legal Entity 必须与 Position 一致的限制不应盲抄，
   因为我们支持 global/secondment 与多雇佣，应区分“组织默认法人”和“雇佣法人”，冲突走告警/规则。
```

---

## 1. 分产品研究

### 1.1 Workday HCM

**事实要点**
- Supervisory Organization 是 HCM 的任用基础：所有 Position/Job Restrictions 归属 Supervisory Org，所有 Worker 都必须归属一个 Supervisory Org；可以按 department/division/group 等 subtype 区分实例，并配置多套 hierarchy/业务过程。
- Organization 是多类型组织（Supervisory Organization、Company、Cost Center 等）；组织角色（Manager、HR Partner 等）通过 Role Assignment 将 Worker 或 Position 绑定到某组织的可分配角色，用于权限/业务过程；支持 Company/Cost Center 等非主管树结构。
- Position Management 下，每个 Supervisory Org 由一个 Position 管理，该 Position 的在任者自动成为该 Supervisory Org 内所有 Position 的 Direct Supervisor。
- 人员组织归属优先通过 Position 的 Organization Assignment/Position Restriction 调整，或走 Staffing/Reorg 事件，而不是直接改组织表负责人列。

**对我方对齐的启示**
- 法人/公司（Company/Legal Entity）与 HCM 组织单元（Supervisory Org）分开建模，且公司层级也可独立层级；对应我们的 `org(org_kind=legal_entity/operating_unit/hcm_org)` 与 `org_unit` 分表。
- 组织负责人是 Position/Role 派生事实：支持我们 `org_role_assignment` canonical + `org.manager_id` / `org_unit.manager_employee_id` 只读投影，且多条写入口必须禁止。
- Position 归属组织 + Position 管理组织 + 层级边分离：警示我们 `position.org_unit_id` / `position.reports_to_position_id` 必须显式声明关系，不能停留在通用豁免。

**来源**：[Workday Organizations and Hierarchies](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html) · [Workday Setup Considerations: Organizations](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/ivq1568755825744.html?toc=2) · [Workday Org Roles & Assignments](https://open-exam-prep.com/study-guides/workday-pro-hcm-core/organizations/org-roles-assignments) · [Workday Position Management Quick Reference](https://gsiemployees.com/Portal/wp-content/uploads/2025/01/PositionManagementQuickRefGuide.pdf)

### 1.2 Oracle Fusion Cloud HCM

**事实要点**
- Legal Entity 是法律承认的权责主体（可拥有财产、交易、纳税、承担监管责任等），独立于 Division、Department、Business Unit、Location、Job、Position 等 workforce structures。
- HCM Tree 可把区域组织、合法雇主（Legal Employer）、业务单位（Business Unit）、部门等作为组织实体分层，支持版本的单一有效树。
- 事实核心是 Assignment：人员组织归属、岗位、法人雇主等绑在 Assignment；主管关系由 Assignment Supervisor（含 primary、manager type 等，见 OD §10）承载，而非组织宽表字段。

**对我方对齐的启示**
- Legal Entity 是独立的法人语义，不可与 Department/History Org Unit 混用一个无约束 `org_id`；支持 `org_kind=legal_entity` 谓词 + 关系约束。
- 法人雇主真源是 `employment.legal_entity_id`，组织单元是 `assignment.org_unit_id`，与 OD §1.2/§9 S1 一致；`employee.org_id` 只能是主雇佣法人投影。
- Oracle 的 Assignment 统一承载归属与主管关系，支持我们规划中的 `assignment_supervisor`（OD S11）作为人员汇报 canonical；`assignment.manager_employee_id` / `employee.manager_employee_id` 应标为投影/快照。
- Oracle 多组织树（不同用途树可配）与我们的 `org_hierarchy_def/version` 方向一致；多态/树节点必须按 purpose/scope 约束。

**来源**：[Oracle Implementing Global Human Resources](https://docs.oracle.com/en/cloud/saas/human-resources/faigh/implementing-global-human-resources.pdf) · [Oracle Using Global Human Resources](https://docs.oracle.com/en/cloud/saas/human-resources/25b/fawhr/using-global-human-resources.pdf) · [Oracle HCM 树](http://docs.oracle.com/zh-cn/cloud/saas/human-resources/24c/fawhr/hcm-trees.html)

### 1.3 SAP SuccessFactors Employee Central

**事实要点**
- Foundation Objects（Legal Entity、Business Unit、Department、Location 等）分对象建模；Legal Entity 是员工合同雇佣公司，Country 决定 Job Information/Employment/Compensation 的国别数据，并 1:1 映射到 EC Payroll/SAP HCM/S/4HANA 的 company code。
- Legal Entity 是组织层级可用的最高对象；Business Unit 位于 Legal Entity 之下、Division 之上（标准组织链）；岗位管理下 Position 也带 Legal Entity/Department 等，且 Legal Entity on Position 必须与 Job Information 一致。
- 岗位矩阵关系通过 Matrix Relationship（如 PositionMatrixRelationship）扩展；人员 Job Info 与 Position/Matrix 两套口径并存时，调研与 OD §10 均指出存在“Job Info 汇报关系 vs Position 层级不一致”的漂移风险，需要显式 parity。

**对我方对齐的启示**
- 法定实体、业务单元、部门分层与我们的 `org`（法人/运营）、`org_unit`（HCM 人事）映射清晰；不允许用同一个裸 `org_id` 表达法人或部门。
- SF 的“Position 的 Legal Entity 必须等于 Job Info”是强一致性策略；我方因存在 global/secondment、多雇佣，可采用“组织默认法人”和“雇佣法人”双字段，但必须显式标注默认 vs 事实，并用 parity/告警而非硬 FK 混写（新增 D-ORA-11）。
- SF 的两套汇报口径漂移风险直接支持我们的 parity 作业（ORG-ALIGN-P2-4）和“互不写入”守卫；不能只建声明不做一致性校验。

**来源**：[SAP SuccessFactors Foundation Objects](https://open-exam-prep.com/study-guides/sap-sf-employee-central/foundation-objects-data-models/foundation-object-records-structures) · [SAP SF Business Unit](https://sap.gugulii.com/docs/sap-successfactors/sf-a02-02/) · [SAP SF Position Management FAQs（Matrix Relationship）](https://3coresystems.com/sap-successfactors-position-management-faqs/) · [OD 组织域对标 §10](spec-org-domain-unification-2026-12-18.md)

### 1.4 Microsoft Dynamics 365 Human Resources

**事实要点**
- 组织层次由 Legal Entity / Operating Unit / Department / Job / Position 构成；Department 是运营单位/职能区域，可含 P&L/成本中心职责。
- Position 是 Job 的实例，存在于 Department 中并分配给 Worker；Position 有 Reports-to Position，Worker 分配到 Position 后即形成两个 Worker 之间的汇报关系；可配置 Position hierarchy types 表达多套/矩阵层级。
- 支持 Position 变更历史/人员动作，岗位与任职均有生效历史。

**对我方对齐的启示**
- 组织单元、Job、Position 分对象；Position reports-to 独立成 Position 关系，支持我们 `position_hierarchy_edge` canonical + `position.reports_to_position_id` 投影。
- `position.org_unit_id`、`assignment.position_id/org_unit_id/manager_employee_id` 必须有显式关系，否则删除/合并/调整时无法保护引用；与 ORG-REL-02/03 一致。
- 多套 hierarchy type 与 `position_hierarchy_edge.hierarchy_type_code` 一致；避免将多用途层级压到单一 parent_id。

**来源**：[Dynamics 365: Departments, jobs, and positions](https://learn.microsoft.com/en-us/dynamics365/human-resources/hr-personnel-departments-jobs-positions) · [Dynamics 365: Positions（Reports-to position）](https://learn.microsoft.com/en-us/dynamics365/human-resources/hr-personnel-positions)

### 1.5 北森（Beisen）

**事实要点**
- 多维组织并行（行政、业务、成本中心、项目团队、虚拟组织），行政维度上级必填；组织单元支持生效时间轴/历史版本。
- 任职记录承载任职部门、任职机构（法人/子公司）、直线经理、虚线经理、是否部门负责人；直线/虚线区分且随任职区间化；部门负责人是任职属性/派生展示，不单独回写组织表作为唯一真源。

**对我方对齐的启示**
- 法人机构与任职部门分离，支持 `employment.legal_entity_id` + `assignment.org_unit_id` 双真源；`employee.org_id` 保留为法人投影即可。
- “是否部门负责人”属于任职/角色派生，警示 `org_member.is_manager` / `org.manager_id` / `org_unit.manager_employee_id` 只能投影，不可直写或反推。
- 区间化与直线/虚线区分支持 OD S11 `assignment_supervisor` 方向；本规格不重复建表，但必须在关系契约/投影规则中预留关联。

**来源**：[北森人事云解决方案](https://www.beisen.com/special/240.html) · [北森新增组织单元 API](https://italent.apifox.cn/api-6342660) · [北森新建在职员工 API（任职记录字段）](https://apifox.com/apidoc/docs-site/436023/api-6342617)

### 1.6 飞书 People

**事实要点**
- 组织实体包含部门、公司、地点、成本中心、自定义组织、组织调整、编制规划；部门是核心层级，公司/成本中心等是不同组织类型，不是把法人塞进部门。
- 汇报关系 `manager_type` 枚举：`direct_report`（实线）、`dotted_line_report`（虚线）、`second_direct_report`（第二实线）；`report_mode_type` 支持 `by_department_manager`（按部门负责人）、`by_job`（按职务）、`by_position`（按岗位）、`by_employment`（按指定人员）等解析模式。
- 员工信息分基础信息与工作信息；组织负责人是通讯录部门负责人等派生展示。

**对我方对齐的启示**
- 飞书允许按部门负责人/职务/岗位/任职不同模式解析汇报线，说明“组织负责人 / 岗位汇报 / 人员主管”必须有明确模式，不允许隐式混用；对应我们四概念分离与 D-ORA-10（禁止隐式混用解析模式）。
- `by_department_manager` 属于读侧派生（部门负责人投影），不能直接写入 `assignment.manager_employee_id` 或组织表；读侧必须走 OrganizationRef/汇报 facade。
- 组织类型并存支持我们 `org_kind`/`org_unit` 分类及“历史名实不符字段需显式 semantic_role”策略。

**来源**：[飞书人事概述](https://open.feishu.cn/document/corehr-v1/overview?lang=zh-CN) · [飞书开放平台枚举常量（manager_type / report_mode_type）](https://open.feishu.cn/document/server-docs/corehr-v1/feishu-people-enum-constant?lang=zh-CN)

---

## 2. 跨产品对标矩阵

| 维度 | Workday | Oracle HCM | SuccessFactors | Dynamics 365 | 北森 | 飞书 People | 对我方规格的结论 |
|---|---|---|---|---|---|---|---|
| 法人实体 | Company / Legal Entity 独立组织类型/层级 | Legal Entity 独立法律主体 | Legal Entity 最高 Foundation Object，1:1 company code | Legal Entity/Operating Unit 独立 | 任职机构（法人/子公司）独立字段 | 公司/组织实体独立类型 | 支持 `org_kind=legal_entity` + `org_legal_entity` 仅视图，关系必须 target=org |
| 组织单元 | Supervisory Org（position 归属） | Department/BU/Division | Business Unit/Division/Department | Department/Operating Unit | 多维组织（行政/业务/成本/项目） | 部门/成本中心/自定义组织 | 支持 `org_unit` 与 `org` 分表；关系目标按语义而非字段名 |
| 法人引用完整性 | 组织/角色/位置强关联 | Assignment/Position 强关联 | Position Legal Entity 必须与 Job Info 一致 | Position/Worker 分配强关联 | 任职机构与任职部门分字段 | 组织实体类型严格区分 | 法人引用统一约束 `org_kind=legal_entity`；SF 硬校验不盲抄，用 parity/告警 |
| 组织负责人 | Supervisory Org 由经理 Position 管理；Role Assignment | Assignment Supervisor | Job Info/Position/Matrix 并存（需 parity） | Position reports-to / Worker 分配 | 直线/虚线经理、是否部门负责人 | 部门负责人派生 + manager_type | 支持 `org_role_assignment` canonical + 投影只读；不新增互写入口 |
| 人员汇报线 | Position/Staffing 模型派生 | Assignment supervisors（区间/primary/type） | Job Info manager + Matrix Relationship | Position reports-to + hierarchy type | 任职记录直线/虚线 + 区间 | 多种 report_mode_type | 支持 `position_hierarchy_edge` + OD S11 `assignment_supervisor` 方向；禁止隐式解析混用（D-ORA-10） |
| 多态引用 | 组织角色绑定 Organization（类型化） | 强类型列/树 | MDF/Matrix 关系配置 | 强类型位置/部门关联 | 组织维度/类型字段 | 组织实体类型枚举 + 按模式解析 | 仅基础设施/角色表使用 discriminator 多态；新业务引用禁止通用 `(entity,id)`（D-ORA-09） |
| 历史/区间 | 组织/岗位/任职历史 | 日期生效记录 | Foundation Object/Job Info 生效日期 | 岗位/分配历史 | 组织时间轴/任职区间 | 任职历史 | 投影/快照只读；区间唯一写手；as_of 走读 facade |
| 删除/引用保护 | 组织/角色引用有业务约束 | 外键/业务校验 | 组织/职位完整性检查 | 分配/岗位约束 | 组织/任职校验 | 组织实体引用校验 | 组织 masterdata 引用不得通用豁免；删除 restrict + orphan 检查 |

---

## 3. 共性模式与反模式

### 3.1 共性模式（值得对齐）

1. **法人、组织、岗位、任职四层分离**：法人实体不混入部门层级字段中；负责人/主管关系不直接写组织表作为唯一真源。
2. **关系强类型化**：业务字段使用明确语义的引用字段和具体目标；通用多态只用于角色/范围等横切配置，并必须带类型判别约束。
3. **负责人/主管派生与只读投影**：组织负责人和人员主管由岗位/任职/角色派生，读模型与写模型分离；出现双口径（如 SF Job Info vs Position/Matrix）必须有 parity 检查。
4. **区间化与主标志**：重要关系带 `[effective_from, effective_to)` 与 `is_primary` / type 枚举，而不是靠覆盖旧值。
5. **删除保护与一致性作业**：产品普遍有“被引用组织不可删/删除前校验”；多态引用通过应用层校验 + orphan 报告补偿，而不是伪外键。

### 3.2 反模式（我方应避免）

- **用视图作为外键/关系目标**：头部产品没有把只读视图作为持久化引用目标；视图只服务查询/DTO。
- **把组织负责人当组织表可写列**：会造成多入口直写与 as_of 历史丢失；必须单一写手 + 只读投影。
- **Job Info / Position 双汇报口径无 parity**：SF 调研明确存在两套口径漂移风险；我们新增声明时必须同时补 parity 测试/作业。
- **裸 `(entity, id)` 多态泛滥**：仅角色分派、层级节点、版本/调整行等确需跨 org/org_unit 的基础设施表可使用，并配 discriminator/守卫；业务单据应使用具体语义字段（`org_id` / `org_unit_id` 明确目标）。
- **把 SF 强约束直接照搬为 DB FK**：我们支持 global/secondment 多雇佣；`org_unit.legal_entity_id` 是组织默认法人，`employment.legal_entity_id` 是雇佣法人，二者不要求恒等，应作为显式规则/parity 报告而非混写。

---

## 4. 对我方规格的校准结论

| 校准项 | 结论 | 落点 |
|---|---|---|
| 法人引用 | Workday/Oracle/SF/D365 均独立法人对象/类型；支持 `org_kind=legal_entity` 谓词，视图不得作关系目标 | 确认 D-ORA-01，新增 ORG-REL-01 不变 |
| 组织单元/历史名实不符 | 产品按语义命名而非“字段名复用”；支持保留历史值但需 `semantic_role=org_scope` + 描述修正 | 确认 D-ORA-03/04 |
| 负责人/汇报线 | 产品围绕 Position/Assignment/Role 派生，支持四概念分离与投影只读；飞书四种 report_mode 说明不可隐式混用 | 确认 D-ORA-05，新增 **D-ORA-10**：人员主管解析模式必须显式声明，禁止部门负责人/岗位/任职模式隐式混用；与 OD S11 `assignment_supervisor` 方向一致 |
| 多态引用 | 产品业务字段强类型；通用多态限于角色/横切配置 | 确认 D-ORA-06，新增 **D-ORA-09**：禁止新业务引用新增通用 `(entity,id)` 多态；新业务必须具体语义字段/目标 |
| SF 法人一致约束 | 我方因全球派遣/多雇佣不强制 `org_unit.legal_entity_id == employment.legal_entity_id`；区分“组织默认法人”与“雇佣法人”，差异走 parity 报告与业务规则 | 新增 **D-ORA-11**；在 ORG-ALIGN-P2-4 parity 中列为豁免/告警项 |
| parity 必须落地 | SF 双口径漂移风险证明只声明不够，需要区间/投影 parity 作业 | ORG-ALIGN-P2-4：负责人投影↔角色区间、岗位投影↔岗位边、员工主管投影↔任职/未来 supervisor、组织默认法人↔雇佣法人差异报告 |

---

## 5. 参考来源

- Workday：[Organizations and Hierarchies](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html) · [Setup Considerations: Organizations](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/ivq1568755825744.html?toc=2) · [Org Roles & Assignments](https://open-exam-prep.com/study-guides/workday-pro-hcm-core/organizations/org-roles-assignments) · [Position Management Quick Reference](https://gsiemployees.com/Portal/wp-content/uploads/2025/01/PositionManagementQuickRefGuide.pdf)
- Oracle HCM：[Implementing Global Human Resources](https://docs.oracle.com/en/cloud/saas/human-resources/faigh/implementing-global-human-resources.pdf) · [Using Global Human Resources](https://docs.oracle.com/en/cloud/saas/human-resources/25b/fawhr/using-global-human-resources.pdf) · [HCM 树](http://docs.oracle.com/zh-cn/cloud/saas/human-resources/24c/fawhr/hcm-trees.html)
- SAP SuccessFactors：[Foundation Objects](https://open-exam-prep.com/study-guides/sap-sf-employee-central/foundation-objects-data-models/foundation-object-records-structures) · [Business Unit](https://sap.gugulii.com/docs/sap-successfactors/sf-a02-02/) · [Position Management FAQs](https://3coresystems.com/sap-successfactors-position-management-faqs/)
- Dynamics 365：[Departments, jobs, and positions](https://learn.microsoft.com/en-us/dynamics365/human-resources/hr-personnel-departments-jobs-positions) · [Positions](https://learn.microsoft.com/en-us/dynamics365/human-resources/hr-personnel-positions)
- 北森：[人事云解决方案](https://www.beisen.com/special/240.html) · [新增组织单元 API](https://italent.apifox.cn/api-6342660) · [新建在职员工 API](https://apifox.com/apidoc/docs-site/436023/api-6342617)
- 飞书 People：[飞书人事概述](https://open.feishu.cn/document/corehr-v1/overview?lang=zh-CN) · [枚举常量（manager_type / report_mode_type）](https://open.feishu.cn/document/server-docs/corehr-v1/feishu-people-enum-constant?lang=zh-CN)
- 内部关联：[OD 组织域统一模型 §10](spec-org-domain-unification-2026-12-18.md) · [组织关系对齐规格](spec-org-relation-alignment-2026-12-23.md)
