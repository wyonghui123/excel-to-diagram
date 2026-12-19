# 组织管理页多类型/多架构/多视角：头部产品研究（2026-12-19）

> 状态：研究稿（只做现状盘点与规格落点，不改代码）
> 范围：组织管理页（org management）的多组织模型、多层级视图、岗位/编制、人员/任职、权限视角、生效日/历史、调整流程
> 关联规格：[组织域统一模型实施规格](spec-org-domain-unification-2026-12-18.md)、[组织管理页多视角升级规格](spec-org-management-multiview-2026-12-19.md)
> 已有内部研究：[HCM M0 职位/组织/权限研究](research-hcm-m0-position-org-permission-2026-12-08.md)、[SAP SF / Workday 深研](research-hcm-m0-sap-workday-deep-dive-2026-12-08.md)、[Oracle Fusion vs Workday](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)

---

## 0. 一页结论

1. **头部产品的共同做法不是“一棵组织树 + 若干字段”，而是“一个 canonical 组织事实 + 多套派生视图（hierarchy views）”。**
   - Workday：Supervisory Organization 强制唯一上级，但另有多条 Organization Hierarchy（Company / Cost Center / Geographic / Custom）用于报表汇总与安全继承；Matrix Organization 表达虚线/间接汇报。
   - SAP SuccessFactors：Legal Entity / Business Unit / Division / Department / Cost Center 是多套并行的 foundation object，另有 Position Reports To 形成职位层级。
   - Oracle Fusion HCM：Legal Entity / Business Unit / Division / Department 是主数据维度；Position Hierarchy 是独立于组织层级的图形化层级。
   - 北森：行政架构、业务架构、成本中心、项目团队/虚拟组织并行管理与动态映射，支持组织调整和历史追溯。
2. **“按生效日查看（as_of）+ 历史/未来视角”是组织架构页的标配，不是高级功能。**
   - Workday 的 org chart 明确有 `Org` 与 `View Org Chart As Of`，组织名显示取该生效日；`View Team` 从 worker/position 预览进入，离职员工仅在查看日期 ≤ 离职日时出现。
   - SAP SuccessFactors 的 Position Org Chart 支持按授权查看历史/未来日期的岗位与在岗人；MDF 组织/岗位数据全部生效日化。
   - Oracle 的 Position Hierarchy 与 Graphic Position Hierarchy 支持维护父职位并同步到任职。
3. **岗位/人员视角不能等同于“组织节点下挂人”。**
   - 头部产品都把“组织（管理单元）”“岗位（坑位/编制/席位）”“人员/任职（谁在岗、占多少 FTE、主/兼岗）”分开建模。
   - 典型视图：组织视角（节点 + 子组织 + 负责人）、岗位视角（岗位树 + 在岗人/空缺/冻结）、人员视角（员工/任职 + 主岗/兼岗）、权限视角（安全组织树 + 继承来源）。
4. **写入口与视图要分离。**
   - 头部产品把“结构变更”做成受控事务/调整单/生效事件（Workday BP、SF MDF 生效行、Oracle Date Effectivity、北森调整单），而不是在组织架构图上任意改字段。
   - 页面上的拖拽/编辑最终都落到受控变更流程，保留“调整前/生效日/审批人/重试状态”。
5. **对本平台页面的直接落点**：保留 `org` 与 `org_unit` 分表与既有 single-source 约定，把 org management 升级为「视图上下文（视角/架构/as_of）+ 服务端多层级树 + 右侧多对象 tab + 详情分区（负责人/岗位人员/权限/版本历史）」；写入口全部走已声明的 service actions / 调整单，不在页面重造第二套状态或枚举。

---

## 1. Workday HCM

### 1.1 组织模型与多架构

| 维度 | 做法 | 证据 |
|---|---|---|
| 主组织 | Supervisory Organization：管理单元，带唯一上级，组成 supervisory 层级；每个 Worker 必须落在某个 Sup Org 的 Job 上 | [Superior and Subordinate Organizations](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/manage-organization-concepts/concept--superior-and-subordinate-organizations.html) |
| 多套层级 | 另有多条 Organization Hierarchy 用于报表汇总（Company / Cost Center / Geographic / Custom），同一份组织数据可有多个视图（hierarchies） | [Organizations and Worktags](https://doc.workday.com/workday-education/en-us/course-manuals/financial-management-for-administrators/organizations-and-worktags.html) |
| 安全继承 | Hierarchical organization types 支持组织角色沿层级向下继承；组织层级同时服务报表与安全（security） | 前一条来源；[Workday 安全组模型](https://blog.invisors.com/blog/workday-security-groups-choosing-the-right-model-for-your-growing-business) |
| 矩阵/虚线 | Matrix Organization 表达间接汇报，worker 只能属于一个 Sup Org，但可属于多个 Matrix Organization | [Matrix Organizations](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html) |
| 组织管理产品能力 | Supervisory、Company hierarchy、Cost center hierarchy、Geographic hierarchy、Custom organizations、Matrix organizations（虚线/helix，可控制安全可见性为直接或间接下属） | [Organization Management datasheet](https://www.workday.com/content/dam/web/en-us/documents/datasheets/organization-management-in-workday-datasheet-en-us.pdf) |

### 1.2 页面与时间视图

- Org Chart 入口：`Organization`（从组织 related actions）、`View Org Chart As Of`（按生效日查看）、`View Team`（从 worker 或 position 预览窗口）。组织名称按 `View Org Chart As Of` 的生效日期显示；领导岗位按入职顺序而非字母排序；离职员工除非查看日期 ≤ 离职日期，否则不出现在 Org 视图。
  - 来源：[Concept: Organization Charts](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/organization-charts/lah1480533274925.html)
- 组织图是动态/可配置的（display critical information），但底层仍是 Sup Org / 层级关系，不改变事实源。
  - 来源：[Organisation Management in Workday](https://www.workday.com/content/dam/web/uk/documents/datasheets/organization-management-in-workday-datasheet.pdf)

### 1.3 岗位/人员/权限

- 两种人员配置模式：**Position Management**（按岗位控制，含预算/承诺会计、开放/已填/可用/不可用岗位、招聘限制、角色分派）与 **Job Management**（不启用岗位，按 Sup Org 控制）。
  - 来源：[Organization Management datasheet](https://www.workday.com/content/dam/web/en-us/documents/datasheets/organization-management-in-workday-datasheet-en-us.pdf)
- 角色可直接分配给 worker 的 Position 或 Job；Position Management 下角色随岗位（席位）保留，换人时由新在岗人承接（人走权限留）。
  - 来源：[Role-Based Security](https://doc.workday.com/workday-education/en-us/course-manuals/security-for-administrators/role-based-security.html)、[Invisors 安全组文章](https://blog.invisors.com/blog/workday-security-groups-choosing-the-right-model-for-your-growing-business)
- 细节点：Sup Org 同时承担安全角色继承、BP 路由、汇报可见性；Company/Cost Center/Region/Location 是 worktag/独立层级，不是汇报组织。
  - 来源：[Workday FAQ](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/lbp1497996450514.html)（另见内部深研 §3.1）

---

## 2. Oracle Fusion Cloud HCM

| 维度 | 做法 | 证据 |
|---|---|---|
| 组织维度 | Legal Entity → Business Unit → Division → Department 是主数据/安全维度；组织安全配置文件按层级授权 | [Using Common Features for HCM](https://docs.oracle.com/en/cloud/saas/human-resources/25b/faucf/using-common-features-for-hcm.pdf) |
| 岗位层级 | 支持 HCM Position Hierarchy 与 Graphic Position Hierarchy：可指定父职位；按父职位搜索子职位；可用父职位的直线上级同步到任职 | [HCM 职位层次结构](http://docs.oracle.com/zh-cn/cloud/saas/human-resources/24d/fawhr/hcm-position-hierarchy.html)、[Using Global Human Resources](https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/using-global-human-resources.pdf) |
| 安全维度 | 数据角色 + 安全配置文件（organization / position / person / job / LDG）；可按 position hierarchy 的 top position 圈人，也可按职位层级保护 person 记录 | [Security Profiles](https://docs.oracle.com/en/cloud/saas/human-resources/faqbs/security-profiles.html)、[Securing Person Records by Position](http://docs.oracle.com/cd/E29505_01/fusionapps.1111/e20378/F648750AN1AEC8.htm) |
| 组织架构图 | 人事目录提供 My Organization Chart，可打印并按显示层数/字段配置；本质上按汇报关系展开 | [Find Colleagues Using the Directory](http://docs.oracle.com/en/cloud/saas/human-resources/fawhr/find-colleagues-using-the-directory.html) |
| 生效日 | 以 Date Effectivity 为核心（历史/未来日期数据行）；更正不覆盖历史 | 内部研究：[Oracle Fusion vs Workday](research-oracle-fusion-vs-workday-hcm-2026-12-05.md) |

**启示**：岗位层级是独立于组织层级的结构视图；安全可按组织/岗位/人不同维度配置，但“权限来源”必须明确标注，避免把业务岗位树误当授权树。

---

## 3. SAP SuccessFactors Employee Central

### 3.1 组织与岗位模型

- 组织不是一棵树，而是多套并行的 foundation object：Legal Entity / Business Unit / Division / Department / Cost Center / Location；真正承载汇报的通常是 Department 父子链；Position 自带 `Reports To` 形成职位层级（可配置 Position Hierarchy 主导或 Reporting Hierarchy 主导）。
- Position 有 FTE/招聘开关等“坑位”属性，支持在岗人同步；MDF 对象统一按生效日行版本（新增行、闭合旧行、不物理覆盖）。
- 来源：内部深研 [SAP SF / Workday 深研](research-hcm-m0-sap-workday-deep-dive-2026-12-08.md) §2.1–2.3（基于 SAP 官方文档与实施资料）。

### 3.2 组织架构图（Position Org Chart）

- 交互式组织架构图可反映真实组织，支持职位管理与多类型员工展示。
  - 来源：[SAP SuccessFactors Employee Central 特性](https://www.sap.cn/products/hcm/employee-central-hris/features.html)
- Position Org Chart 展示岗位层级、在岗人、空缺（To Be Hired）岗位与状态图标；职位生效日化，可在有权限时查看过去/未来日期；在岗位卡片上可看详情/在岗历史、建下级或同级岗位、复制岗位、发起招聘/入职。
  - 来源：[SAP SF Position Org Chart 指南](https://open-exam-prep.com/study-guides/sap-sf-employee-central/position-management-setup/position-organization-chart)
- 权限侧：RBP = 角色 × 权限组 × 动作；目标人群规则可含职位维度（启用 Position Management 后），但权限仍挂角色，不挂职位。
  - 来源：[AltaFlux RBP](https://www.altaflux.com/blog/understanding-sap-successfactors-role-based-permissions)、内部研究 [M0 职位/组织/权限](research-hcm-m0-position-org-permission-2026-12-08.md) §2.1

**启示**：岗位架构图必须同时表达“岗位节点 + 在岗人/空缺 + 状态 + 生效日期”，且从节点上能钻取到在岗历史与任职信息。

---

## 4. 中国头部产品：北森 / 飞书人事 / 钉钉

| 产品 | 相关能力（厂商口径） | 证据等级 |
|---|---|---|
| 北森 | 多层组织（集团—事业部—区域—部门—团队）树形展示；虚拟组织（项目组/跨部门小组）跨实体组织管理成员与权限；组织类型（子公司/分公司/办事处/代表处）可配不同管理规则；行政/业务/成本中心/项目团队等多维组织并行映射；组织调整支持平滑迁移与历史追溯 | 厂商案例 [北森组织架构管理](https://www.beisen.com/res/2521.html)、[北森人事云多维组织](https://www.beisen.com/res/2610.html)、[北森矩阵式组织](https://www.beisen.com/res/2404.html)（L3 厂商口径） |
| 飞书人事 | 组织架构查看清晰；拖拉拽调整部门与人员、自动匹配审批流程；组织调整与流程一体化 | [飞书人事官网](https://www.feishu.cn/product/corehr)（L3 厂商口径） |
| 钉钉 | 动态组织架构引擎、大规模组织映射、花名册与人才地图（营销口径为主） | [钉钉智能办公](https://www.dingtalk.com/qidian/page-cDYBBjLY.html)（L3 营销口径，仅作趋势参考） |

**启示**：
- 国内中大型客户对“多维组织 + 虚拟组织 + 拖拽调整 + 审批联动 + 历史追溯”的预期很强，但本平台已明确 `org` / `org_unit` 分表且不物理合并；应以**多视图展示 + 受控调整单**满足，而不是新增物理表或把虚拟组织写进 org 主数据。
- 拖拽调整必须落到 `org_adjustment`（生效日期、审批、可回滚/重试），不能在页面上直接改 `parent_id`。

---

## 5. 其他产品与 2026 趋势

- 通用 org chart 产品（Creately 2026 评测等）强调：保持当前结构与空缺岗位可见、**对比 proposed changes 场景**、导入 HRIS 数据、AI 辅助查询/映射。
  - 来源：[Creately Best Org Chart Software 2026](https://www.creately.com/reviews/best-org-chart-software/)
- 岗位管理一体化产品（Workzoom 等）把组织图当作自动化入口：组织/岗位/汇报线一次定义，驱动招聘、审批路由、成本中心、排班。
  - 来源：[Workzoom Organization](https://www.workzoom.com/hr/organization/)

**趋势判断**：
1. 组织图从“展示图”变成“操作入口”（看组织、看岗位、看人、发起调整/招聘/审批）。
2. “按日期查看/预览未来调整”成为标配；未来场景（模拟调整）与本平台 `org_adjustment` 的 `effective_date` 模型天然契合。
3. 岗位空缺/在岗数/编制是组织图上的关键运营指标（本平台 position 已有 `fte_capacity`/`headcount_limit`/`hiring_status`/`status`，可在后续只读汇总中呈现）。

---

## 6. 横向对照与对本平台页面的落点

| 能力维度 | Workday | Oracle Fusion | SAP SF | 北森/飞书 | 本平台现状 | 页面升级落点 |
|---|---|---|---|---|---|---|
| 组织模型 | Sup Org（唯一）+ worktag 层级 | LE/BU/Division/Dept | 多 foundation object + Dept 层级 | 行政/业务/成本/项目多维 + 虚拟 | `org`（安全/运营）+ `org_unit`（人事）；分表不合并 | 页面以“组织类型”和“架构用途”切换，不物理合表 |
| 多层级视图 | 多条 Organization Hierarchy | 组织/岗位层级 | Foundation objects + Position Hierarchy | 多维并行 | `org_hierarchy_def` 已支持 purpose；`orgs.parent_id` 仍为安全投影 | 左树多视图（security/management/reporting/procurement/establishment + org_unit + position） |
| 矩阵/虚线 | Matrix Organization | Position/manager 派生 | Position/Matrix 规则 | 虚拟/矩阵项目组织 | `position_hierarchy_edge`(reports_to/matrix/project) 已建 | 岗位视角增加汇报类型切换（reports_to/matrix/project） |
| 岗位/编制 | Position Management / Job Management | Position Hierarchy；职位可同步上级 | Position + FTE + Position Org Chart（空缺/在岗） | 岗位/编制/组织调整 | `position`、`assignment` 已有；页面未接入 org management | 详情/右表增加岗位、任职、在岗/空缺（按 `fte_capacity`/`hiring_status` 只读聚合） |
| 人员/任职 | Worker + Job（多任职） | Person→Work Relationship→Assignment | Employment + Job Info（生效行） | 员工/花名册 | `employee`、`employment`、`assignment` 已有 | 人员视角只读查询（主岗/兼岗、生效区间），详情分区展示 |
| 生效日/历史 | `View Org Chart As Of`、Org 视图日期 | Date Effectivity | MDF 生效行 + Position Org Chart 历史/未来 | 历史追溯 | `org_hierarchy_version`(effective_from/to)、`org_entity_version`、`as_of` 查询 | 页面增加 `as_of` 上下文与只读历史态；历史态禁用写动作 |
| 权限视角 | Sup Org 角色继承 + security group | Organization/Position/Person security profile | RBP + 目标人群（可含职位） | 组织/角色/权限 | 权限只认 security purpose；`org_role_assignment` 非权限来源；`org_unit` 不挂权限 | 权限 tab 显示 security 层级继承路径与来源；标注角色分派/岗位不产生授权 |
| 结构与调整 | Business Process（Hire/Change Job 等） | 生效日变更 | MDF 生效行 + 事务 | 拖拽调整 + 审批 + 历史 | `org_adjustment`/`org_adjustment_item`/`org_entity_version` 已建 | 增加“发起调整”入口与变更历史 tab；不在表单直改版本化父级 |
| 视图交互 | Org Chart / View Team / As Of | My Organization Chart | Position Org Chart 卡片钻取 | 树形穿透/拖拽/穿透查看 | 单树 + 单 org 表 + 旧抽屉 | 视图上下文栏 + 多树 + 多 tab + 详情分区 + 动作参数弹窗 |

### 6.1 学哪些、不学哪些

**学**：
- 多层级视图与 as_of（Workday / SF / Oracle 共同点）；
- 岗位视角展示岗位树 + 在岗人/空缺 + 状态（SF Position Org Chart）；
- 节点/卡片钻取在岗历史与任职（SF / Workday `View Team`）；
- 受控结构调整与可追溯历史（北森 / Workday BP / 本平台 org_adjustment）；
- 权限来源可视化（组织安全层级路径 + 来源追踪）。

**不学 / 本阶段不做**：
- 物理合并 `org` / `org_unit` 或引入 Supertag/worktag 复合模型（超出本 spec，且与 OD-P4-5 结论冲突）；
- 把角色/权限挂到 position 或 assignment 上（Workday 席位绑定、Oracle position security profile 属后续 M3 评估，本阶段仅只读展示，权限仍以 security org 为准）；
- 虚拟组织写回 org 主数据（可用 `org_kind=team`/project 表达或后续独立对象评估，禁止页面私造模型）；
- 用拖拽直接写 `orgs.parent_id` / `org_unit.parent_id`；
- 在页面维护第二份枚举/状态标签表。

---

## 7. 证据来源

### 内部研究（L0 证据）
- [组织域统一模型实施规格](spec-org-domain-unification-2026-12-18.md)
- [HCM M0 职位、组织与权限的关系研究](research-hcm-m0-position-org-permission-2026-12-08.md)
- [SAP SuccessFactors EC 与 Workday HCM 深度拆解](research-hcm-m0-sap-workday-deep-dive-2026-12-08.md)
- [Oracle Fusion Cloud HCM 与 Workday HCM 对比研究](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)
- [org_unit 合并评估报告](research-org-unit-consolidation-assessment-2026-12-19.md)

### 外部官方/公开来源（L1/L2）
- Workday：[Concept: Organization Charts](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/organization-charts/lah1480533274925.html)、[Organizations and Worktags](https://doc.workday.com/workday-education/en-us/course-manuals/financial-management-for-administrators/organizations-and-worktags.html)、[Organizations and Hierarchies（Matrix）](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html)、[Superior and Subordinate Organizations](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/manage-organization-concepts/concept--superior-and-subordinate-organizations.html)、[Organization Management datasheet](https://www.workday.com/content/dam/web/en-us/documents/datasheets/organization-management-in-workday-datasheet-en-us.pdf)、[Role-Based Security](https://doc.workday.com/workday-education/en-us/course-manuals/security-for-administrators/role-based-security.html)
- Oracle：[Using Common Features for HCM](https://docs.oracle.com/en/cloud/saas/human-resources/25b/faucf/using-common-features-for-hcm.pdf)、[HCM 职位层次结构](http://docs.oracle.com/zh-cn/cloud/saas/human-resources/24d/fawhr/hcm-position-hierarchy.html)、[Using Global Human Resources](https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/using-global-human-resources.pdf)、[Security Profiles](https://docs.oracle.com/en/cloud/saas/human-resources/faqbs/security-profiles.html)、[Securing Person Records by Position](http://docs.oracle.com/cd/E29505_01/fusionapps.1111/e20378/F648750AN1AEC8.htm)、[Find Colleagues Using the Directory](http://docs.oracle.com/en/cloud/saas/human-resources/fawhr/find-colleagues-using-the-directory.html)
- SAP SuccessFactors：[Employee Central 特性](https://www.sap.cn/products/hcm/employee-central-hris/features.html)、[Position Org Chart 指南（L2）](https://open-exam-prep.com/study-guides/sap-sf-employee-central/position-management-setup/position-organization-chart)、[RBP 说明（L2）](https://www.altaflux.com/blog/understanding-sap-successfactors-role-based-permissions)
- 国内厂商：[北森组织架构管理](https://www.beisen.com/res/2521.html)、[北森多维组织](https://www.beisen.com/res/2610.html)、[北森矩阵式组织](https://www.beisen.com/res/2404.html)、[飞书人事](https://www.feishu.cn/product/corehr)、[钉钉智能办公](https://www.dingtalk.com/qidian/page-cDYBBjLY.html)
- 其他：[Creately Best Org Chart Software 2026](https://www.creately.com/reviews/best-org-chart-software/)、[Workzoom Organization](https://www.workzoom.com/hr/organization/)
