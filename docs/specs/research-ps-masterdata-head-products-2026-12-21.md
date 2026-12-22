# 研究：项目管理（PS）主数据与治理 —— 头部产品对比

> 文档类型：研究稿 | 日期：2026-12-21 | 范围：SAP S/4HANA Project System、Oracle Fusion Cloud Project Management (PPM)、Workday Projects、Microsoft Dynamics 365 Project Operations
> 关联：[spec-project-type-object-model-research-2026-10-31.md](./spec-project-type-object-model-research-2026-10-31.md)、[spec-transaction-governance-2026-12-21.md](./spec-transaction-governance-2026-12-21.md)

---

## 0. 结论先行

1. **头部产品普遍把 PS 拆成“两层”治理**：
   - **配置/模板层**：项目类型（Project Type/Profile）、项目模板、任务/WBS 模板、状态配置、编码规则、项目层级（Project Hierarchy）等，属于长期稳定、需版本/传输/权限控制的配置或参考主数据。
   - **项目实例层**：项目定义（Project）、WBS/任务、依赖边、基线/版本等，属于带完整生命周期的**业务主记录/计划结构**，有独立的创建、变更、冻结、关闭与归档规则，不等同于全局参考主数据。
2. **“项目是否为主数据”在头部产品中不是非黑即白**：
   - SAP PS 明确把 **Project Definition 称为 header master data object**，WBS/Network 挂在其下；
   - Oracle/Workday 更常用 **Project Type + Project Template** 定义项目行为，Project 本身按业务记录管理；
   - Dynamics 365 把 Project（`msdyn_project`）作为跨 Dataverse 与 Finance & Operations 同步的业务实体，且交易发生后项目类型锁定不可改。
3. **治理能力重点不在“字段画像”，而在：类型驱动行为 + 模板化创建 + 层级/编码 + 生命周期/冻结 + 审计与归档 + 授权/同步**。
4. 对本平台 PS 模块的建议：
   - 继续把 `project_task` / `project_task_dependency` / `project_structure_baseline` 定位为计划/关系/交易快照，不纳入主数据画像；
   - `project` 建议显式提升为 **业务主数据（business master record）**（或至少在规范中明确其“业务主记录”定位），补充类型/模板/编码/生命周期治理；
   - 项目类型、模板、编码规则、层级、状态目录等配置类对象应进入主数据/配置治理与健康检查；
   - 已有 `ps` 主数据健康指标可作为第一层观测，后续补齐 WBS 父级关系孤儿、类型/模板覆盖率、关闭/归档一致性等检查。

---

## 1. 头部产品逐一观察

### 1.1 SAP S/4HANA Project System (PS)

**对象层次**

- **Project Definition** 是 PS 的项目头主数据对象，承载项目级控制参数、排期日期、组织归属，并向下级联到 WBS Element 与 Network；在没有 Project Definition 时，Phase 2/3 的对象无法存在。Project Definition 由 **Project Profile** 创建（Phase 1 Customizing）。
- **Project Profile** 是创建项目时必填的配置对象，每个项目只能对应一个，包含业务规则、组织设置及子 Profile（版本、计划、预算、投资、状态、模拟、网络等），影响项目默认行为。
- **WBS** 表达工作分解层级，是组织、协调、日期与成本归集的基础；WBS Element 具备独立状态（Released/Unlocked/Technically complete/Closed/Deletion flag/Fully invoiced 等）。
- **Network/Activities** 承载排程与作业结构；成本、承诺、预算实际值等交易数据挂在 WBS/Network 之下，不改变项目/WBS 作为结构与主记录的角色。
- 行业实践强调 **WBS 层级标准、编码掩码（coding mask，如 OPSJ）、模板**，以及 **TECO/CLSD** 等技术完成/关闭动作；项目结构通过 Project Builder 建立，后期有删除标记/归档控制。

**对主数据治理的启示**

- 配置（Project Profile/Project Type/Coding Mask/Status Profile）是“配置主数据”，需传输/版本/审批控制；
- 项目/WBS 是“业务主数据/项目结构”，需要模板化创建、层级编码、状态机、冻结/关闭、归档与权限控制；
- 事务数据只引用项目/WBS，不反向复制主数据字段；项目状态与 WBS 状态分离，需分别建模。

### 1.2 Oracle Fusion Cloud Project Management / PPM

**对象层次**

- **Project Type**：定义一组项目选项（nature of the project），包括财务/负担/资本化等行为参数，在 Setup and Maintenance 中配置，是项目创建行为的核心配置主数据。
- **Project Template**：预填项目选项、任务、团队、初始状态（如 Active/Draft）等；REST API 暴露 ProjectTemplateNumber/Name、InitialProjectStatus 等字段。
- **Project**：可由模板创建，也可仅用最小属性创建；项目带 Project Status（典型如 Active/Closed），支持通过 REST/FBDI 批量导入更新（例如批量将项目状态置为 Closed）。
- Projects、Tasks、Transaction Controls、Project Team Members 等均可通过文件型导入接口批量装载。

**对主数据治理的启示**

- 头部产品把“类型 + 模板”作为项目实例的前置配置主数据；模板本身需要编号、版本、初始状态、可复用任务结构；
- 项目实例有生命周期状态和批量导入/关闭路径，治理重点是状态/关闭与导入校验，而不是把项目当作全局参考数据；
- 需要为“类型/模板/项目状态/任务结构”定义清晰的 owner、版本与变更影响面。

### 1.3 Workday Projects

**对象层次**

- 项目类型包含：基本项目、可收费项目、资本化项目、不可收费项目、机会项目；类型决定后续合同、开票、资本化等行为。
- **Project Template** 可预填相似项目的通用信息；**Project Plan Template / Task Resource Template** 预填项目计划和任务资源。
- **Project Hierarchy** 是类似组织层级的项目父子关系，用于归组、报表、角色/流程配置；创建项目时可选择 Project Hierarchy、Project Template、Project Plan Template；某些类型（如资本化项目）强制使用模板。
- 项目与项目计划任务作为 worktag 参与工时/成本归集，层级上的派生规则会影响默认值。

**对主数据治理的启示**

- 项目类型、模板、项目层级是三类独立治理对象：类型定行为，模板定默认值，层级定归组与角色/权限；
- 模板缺失/层级缺失会直接影响业务创建，应作为主数据健康指标；
- 项目层级与组织 hierarchy 同构，适合纳入层级完整性与孤儿检查。

### 1.4 Microsoft Dynamics 365 Project Operations / Finance PMA

**对象层次**

- Dataverse 侧核心实体：Project（`msdyn_project` / Projects V2）、Project Task（`msdyn_projecttask`）、Project Task Dependency（`msdyn_projecttaskdependency`）、Resource Assignment 等。
- Finance & Operations 通过双写（dual-write）映射同步项目实体；Project management and accounting (PMA) 旧架构与 Project Operations 现代架构存在迁移路径。
- 项目类型区分 investment project、fixed price、time and material 等；**项目分类为 investment project 后不能绑定报价/合同**；**一旦项目发生实际交易，项目类型即锁定不可修改**。

**对主数据治理的启示**

- 项目类型是强行为配置，且必须在交易发生后冻结（immutability after transaction）；
- 项目主记录跨两个系统同步，必须有唯一映射键、同步方向、配置数据同步与一致性校验；
- 项目任务/依赖是项目计划结构的一部分，不是独立参考主数据，但其完整性（父子、依赖边）影响项目主记录质量。

---

## 2. 横向对比

| 维度 | SAP S/4HANA PS | Oracle Fusion PPM | Workday Projects | Dynamics 365 Project Operations |
|---|---|---|---|---|
| 配置主数据 | Project Profile、Project Type、编码掩码、状态 Profile | Project Type、Project Template | 项目类型、Project Template/Plan Template | 项目类型/参数、双写配置 |
| 项目主记录 | Project Definition（header master data） | Project（Type/Template 驱动） | Project（类型/模板/层级驱动） | Project（`msdyn_project`，跨系统同步） |
| 计划结构 | WBS Element、Network/Activity | Tasks / Task Structure | Project Plan / Tasks | Project Task / Dependency / Assignment |
| 层级/归组 | WBS 层级、Project Builder | 任务结构 + Project Template | Project Hierarchy（组织式层级） | 任务父子层级 + 依赖边 |
| 生命周期 | 系统/用户状态、TECO/CLSD、删除标记/归档 | Draft/Active/Closed，批量关闭/导入 | 项目状态、模板初始状态 | 项目状态；类型在交易后锁定 |
| 治理重点 | 配置传输、编码掩码、模板、状态、权限、归档 | 类型/模板配置、导入校验、状态关闭 | 类型/模板/层级/角色默认值 | 双写同步、类型锁定、跨系统一致性 |

**共性结论**

1. **配置与实例分离**：项目类型/模板/编码/状态配置是主数据治理的第一层；项目实例是第二层业务主记录。
2. **类型驱动行为**：项目类型不是普通下拉值，而是控制财务、合同、资本化、可售性等行为的配置对象，必须有版本、停用/迁移和引用约束。
3. **模板与层级是质量核心**：模板降低创建偏差，层级（WBS/Project Hierarchy）承担归组、权限和汇总；二者比“字段是否填全”更影响数据质量。
4. **交易后冻结**：头部产品普遍在项目发生实际交易后限制类型/关键结构修改；生命周期状态与业务冻结是治理硬约束。
5. **同步与导入是治理边界**：Oracle FBDI、Dynamics dual-write 都要求将导入/同步入口纳入统一校验，而不是绕过领域规则。

---

## 3. 对照本平台 PS 模块

| 能力 | 头部产品 | 本平台当前状态 | 判断 |
|---|---|---|---|
| 项目主记录 | SAP Project Definition / Oracle Project / Workday Project / D365 Project | `project`，`business_object`，project_no 唯一，audit/restrict/UI 齐全 | 具备基础，但未登记 `master_data_profile`，定位为商务层一等对象 |
| 项目类型 | 专门 Project Type/Profile 配置对象，控制行为 | `type_definitions(scope_bo='project')`，迁移 v174 播种 4 类 | 有载体但仅迁移种子；不在 masterdata scope/health 之外（本轮已加 `ps` health） |
| 项目模板/WBS 模板 | SAP/Oracle/Workday 均有模板 | 无模板对象；项目手工创建 | 缺口：无模板预填与标准化创建 |
| 项目/WBS 编码规则 | SAP coding mask；Workday/Ariba prefix 等 | 任意 project_no/task_no，缺生成规则与校验 | 缺口：无统一编码掩码/序列配置 |
| 层级/孤儿 | SAP WBS、Workday Project Hierarchy、D365 task parent/dependency | 有 `project_task.parent_task_id` 字段，但未声明关系/parent_object | 缺口：TRT-04 不覆盖 WBS 父节点孤儿 |
| 状态/生命周期 | 状态配置/Profile、Oracle status、TECO/CLSD、D365 交易后锁定 | `project`/`project_task` 有 transitions 但顶层未声明 `states`；分类 business_object 不走 TBG-01 | 缺口：状态目录、非法迁移校验、交易后冻结策略 |
| 配置治理 | 配置传输/Setup/种子导入 | 项目类型仅迁移 v174；不在 masterdata seed manifest | 缺口：配置种子/版本/校验门禁 |
| 健康观测 | 模板缺失/类型停用/层级异常等 | 本轮已加 `ps` health：项目总数、类型未分类/孤儿/停用、org/客户/经理未分类 | 已有第一层观测，仍需补模板/层级/关闭一致性指标 |
| 交易/快照 | 项目基线/版本、WBS 结构快照 | `project_structure_baseline` 为 business_document，已在交易治理范围且规则通过 | 对齐：不应纳入主数据画像 |

---

## 4. 对本平台的具体建议

### P0：先定边界

1. **显式区分 PS 的配置主数据与业务主记录**
   - 配置主数据：Project Type（`type_definitions` 中 scope_bo=project）、后续项目模板/WBS 模板/状态配置/编码规则；
   - 业务主记录：`project`（项目定义/商务层主记录）；
   - 计划/关系/交易：`project_task`、`project_task_dependency`、`project_structure_baseline`（后者已在交易治理）。
2. **建议将 `project` 从“无画像的 business_object”明确为业务主数据**：
   - 如采纳：新增 domain `project`（或 `ps`），为 `project` 增加 `master_data_profile`（建议 `kind: business`、`sharing: tenant`、owner `masterdata.project`），加入 `masterdata_scope.yaml` 的 `required_first_batch`，重新生成 registry；
   - 如不采纳：在 MGI 规范中明确“项目为商务业务对象，不作 master_data_profile；仅项目类型/模板等配置主数据纳管”，避免后续口径反复。
   - 两种选择都不应把 `project_task` / dependency / baseline 注册为主数据画像对象。

### P1：补齐头部产品共有的治理能力

1. **项目类型配置治理**
   - 将 v174 的 4 类项目类型从迁移硬编码迁移/纳入种子 manifest 或配置校验；
   - 类型配置增加停用/引用检查（本轮 health 已有 orphan/inactive 指标，下一步可加 seed gate）。
2. **状态目录与冻结规则**
   - 在 `project` / `project_task` schema 补齐顶层 `states`（或明确使用字段枚举作为状态目录），确保状态机校验器可校验 from/to；
   - 参照 Dynamics：项目发生实际交易后，限制项目类型/关键结构字段变更，至少在写前拦截器/守卫实现；
   - 项目关闭/归档路径与 `deletion_policy`、审计保持一致。
3. **WBS 完整性**
   - 为 `project_task.parent_task_id` 声明自关联/父对象关系，使 TRT-04 能检查 WBS 父节点孤儿；
   - 为 `project_task_dependency` 明确关系语义与跨项目依赖拒绝（已有服务层约束），若纳入交易治理可将其语义类别评估为 `relationship`。
4. **模板/编码（后续能力）**
   - 参考 Oracle/Workday，新增项目模板/WBS 模板作为可版本化配置主数据；
   - 项目编号/任务编号增加编码掩码或序列配置（可复用平台 `number_sequence`/`document_type` 治理）。

### P2：导入/同步与指标

- 项目/任务批量导入或外部接口统一走同一校验链，不让导入绕过领域校验；
- 扩展 `ps` health 指标：模板覆盖率、项目层级/父任务孤儿、关闭/归档异常、项目类型引用变化；
- 若未来引入项目/WBS 跨系统同步，采用类似 Dynamics dual-write 的唯一映射键与双向一致性检查。

---

## 5. 执行记录（2026-12-21）

- 已将 `project` 登记为业务主数据：`master_data_profile.kind=business`、`domain=project`、`owner=masterdata.project`、`sharing=tenant`，并声明 `change_fields`；
- `masterdata_scope.yaml` 新增 domain `project` 与 `required_first_batch` 中的 `project`，并重新生成 `meta/generated/masterdata_registry.json`；
- `project.yaml` / `project_task.yaml` 补齐顶层 `states` 与状态迁移对齐；`project_task` 增加 `parent_task_id` 自引用关系 `project_task_to_parent`（PostgreSQL 基线快照同步更新）；
- `ps` health collector 已在前序提交提供项目类型未分类/孤儿/停用、组织/客户/经理未分类等指标。
- 2026-12-22 补充：`ps` health 增加 WBS 质量指标 `project_task_total`、`project_task_parent_orphan`、`project_task_parent_cross_project`、`project_task_project_orphan`（覆盖父节点孤儿、跨项目父节点、所属项目孤儿）；`document_type` 的 `master_data_profile.sharing` 由 `shared` 修正为 `tenant`（与其 `tenancy: tenant` 一致），`masterdata_registry --check` 现通过。
- 2026-12-22 补充：v174 项目类型种子纳入 MG-03 回放（`SEED_MANIFEST`：`ps_project_type_v174` / `type_definitions` / 自然键 `scope_bo,level,code` / 4 行），`masterdata_seed_gate` 支持迁移声明 `REPLAY_SCHEMA_SQL` 作为空库回放前置建表，`--replay` 验证首次与二次播种幂等通过。
- 2026-12-22 补充：类型字典删除引用保护纳入 `projects.project_type_id`（`document_type_guard_service` / `type_definition_guard_service` 与回归测试）；项目类型修改冻结由 schema `semantics.immutable` 与 `state_field_policies`（active/closed 只读）承担，停用引用观测由 `ps` health `project_type_inactive` 承担。
- 仍待后续：项目模板/WBS 模板与编码掩码（新配置对象，需单独设计），已登记 `docs/TODO_LONGTERM.md` L24.1。

## 6. 主要参考来源

- SAP PS Project Definition（知识库）：<https://sap.gugulii.com/docs/s4-ps/ps-a04-01/>
- SAP Project System Features（Project Profile/WBS）：<http://media.techtarget.com/searchSAP/downloads/Proj_Sys_ch04.pdf>
- SAP PS Quick Guide（Project Profile）：<https://www.tutorialspoint.com/sap_ps/sap_ps_quick_guide.htm>
- SAP S/4HANA PS Intro（Project Builder/WBS 状态）：<https://download.ithb.ac.id/downloads/CRC/SAP%20Introduction/11%20PS/01_Slide/Intro_S4HANA_Using_Global_Bike_Slides_PS_en_v4.2.pdf>
- Oracle Fusion Project Management – Project Templates API：<http://docs.oracle.com/en/cloud/saas/project-management/25b/fapap/op-projecttemplates-get.html>
- Oracle Fusion Project Management – Defining and Managing Financial Projects：<https://docs.oracle.com/en/cloud/saas/project-management/26a/oapjf/defining-and-managing-financial-projects.pdf>
- Oracle Fusion Project Management – Implementing Project Financial Management (Project Types)：<https://docs.oracle.com/cd/G31366_01/trans/G26398-01/implementing-project-financial-management-and-grants-management.pdf>
- Oracle PPM Release 11 RCD（项目模板与财务管理）：<https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r11/rcd/r11_ppm_rcd.htm>
- Workday Projects Capabilities：<https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-financial-management/future--projects.html>
- Workday 创建项目考虑事项：<https://doc.workday.com/admin-guide/zh-cn/financial-management/-6/-0/-/mkn1563312059749.html>
- Workday 项目计划模板：<https://doc.workday.com/admin-guide/zh-cn/financial-management/-6/-0/-0/cen1594051892734.html>
- Microsoft Dynamics 365 Project Operations – Investment Projects：<https://learn.microsoft.com/en-us/dynamics365/project-operations/project-accounting/project-operations-investment-project>
- Microsoft Dynamics 365 Project Operations – Setup and configuration data integration：<https://learn.microsoft.com/fil-ph/dynamics365/project-operations/environment/resource-dual-write-setup-integration>
- Microsoft Dynamics 365 Project Operations – Move to the modern architecture：<https://learn.microsoft.com/en-ca/dynamics365/project-operations/prod-pma/move-to-modern-architecture>
