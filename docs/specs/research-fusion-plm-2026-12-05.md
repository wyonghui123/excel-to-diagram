# Oracle Fusion Cloud PLM 深化研究：产品数据、BOM 与工程变更

> 版本 v1.0 · 2026-12-05 · 性质：对标研究（只读，不含代码改动）
> 证据来源：Oracle Fusion Cloud SCM《Using Product Development》26B（G51950-02）、《Implementing Product Management》24B、26A–26D Readiness What's New、Oracle 官方 PLM 产品页与 Data Sheet
> 关联：`research-fusion-plm-object-model-2026-12-05.md`（对象/关系/流程深化篇）、`research-fusion-quality-2026-11-21.md`、`spec-project-g4-engineering-bom-2026-11-03.md`、`research-fusion-integration-2026-11-15.md`
> 结论先行：Fusion PLM 的核心不是"一张 BOM 表"，而是**以 Item 为锚点的四层模型**——Item/Document（对象）→ Structure（结构）→ Change Order（变更载体）→ Lifecycle Phase/Effectivity（时间维度）。工程变更的实质是"**受影响对象 + 红 line + 审批工作流 + 版本/生效日**"四件套；BOM 只是受影响对象的一种。

---

## 0. 结论摘要

1. **产品边界**：Fusion Cloud PLM 是 SaaS 套件，官方划分为 **Product Management / Innovation Management / Quality Management / Configuration Modeling** 四个应用域[cite:1]。它与 on-prem 的 Agile PLM 不是一比一替代；Oracle 明确 Agile 的 premier support 在 2027 年 12 月后终止，并支持分阶段共存迁移[cite:16]。
2. **产品分层**：`Product Development` 管**主组织（master organization）**的 Item/Document/Structure/Change；`Product Hub` 管**站点（site）Item** 与商业化（包装、目录、多版本），两者共同构成"设计 → 制造 → 商业化"链路[cite:3]。
3. **核心业务对象只有六类**：Item、Document、Manufacturer/Manufacturer Part、Structure、Formula、Change Order/Change Request[cite:3]。Quality Issue/Action 与 Problem Report/Corrective Action 作为质量对象挂在 Item 与变更上[cite:3][cite:4]。
4. **变更类型是能力开关，不是简单枚举**：预置 7 种变更类型，按「是否改版（revision control）/ 是否出审计报告 / 是否支持红 line」三个能力维度区分；工程变更单（ECO）三项全支持，变更请求（Change Request）三项全不支持[cite:4]。
5. **变更的生效模型**：变更单在审批通过时生效，也可指定未来生效日；同一对象的多张变更单必须使用**互不相同的生效日**；移除/替换组件时可直接采用 Supply Planning 的 **use-up date** 作为生效日[cite:9]。
6. **版本计算规则**：20D 起，下一版本号按"**创建时间最新**的修订"为基准递增，且会跳过已占用版本号，最多支持 18 字符[cite:10]。
7. **影响分析是审批前置能力**：可从"受影响产品"或"受影响对象"发起，过滤多级结构、定位被修改对象在结构中的位置，供发起人与审批人决策[cite:5]。
8. **结构有四种视图**：单层（唯一可编辑）、多层、层级树（只读，变更上下文仅显示第一层红 line）、汇总；支持位号、替代件、删除组、Where Used、BOM 对比[cite:6][cite:20]。
9. **生命周期阶段是结构交接的开关**：预置 Design / Preproduction / Production / Obsolete 四类；阶段变更必须通过变更单；父项阶段推进到 Preproduction/Production 会触发向制造下游的 hand-over[cite:8][cite:7]。
10. **供应商协同是"只读 + 提申请"**：供应商门户可查看 Item 的结构/AML/变更/质量/Where Used，可创建问题报告与纠正措施、提交变更请求、发布变更单，但不能直接编辑结构[cite:11]；Product Hub Portal 另有一条"供应商自建产品"通道，数据先入暂存区[cite:22]。
11. **AI 已进入变更执行链路**：25D 的 Component Replacement Assistant 可从 PCN 文档出发，做 Where Used、相似件推荐、下游 SCM（在手量/PO/框架协议/工单）影响分析，并自动生成带红 line 的 ECO 走审批[cite:12]。
12. **对本项目的直接启示**：现有 `engineering_change` + `engineering_change_line` + `usage=engineering/production` 的方向与 Fusion 同族，但只覆盖了"结构变更"这一种受影响对象；缺口集中在**变更类型能力矩阵、生命周期阶段、受影响对象/红 line、版本与生效日冲突校验、影响分析**五处。

---

## 1. 产品定位与版本节奏

### 1.1 SaaS 套件，而非单点 PLM

Oracle 官方对 Fusion Cloud PLM 的定义是"标准化并管理企业产品数据与产品生命周期流程的云应用"，管理范围包括产品记录、Item、BOM、文档、需求、变更、质量流程、制造商、产品结构、变体、配方、目录与配置模型[cite:1]。其价值主张是打通 ERP、SCM、CX 的**数字主线（digital thread）**，而不是替代 CAD 或 ERP[cite:1][cite:2]。

### 1.2 与 Agile PLM 的关系

| 维度 | Agile PLM（on-prem） | Fusion Cloud PLM（SaaS） |
|---|---|---|
| 交付模式 | 本地部署，客户自行升级 | 订阅制，季度自动更新[cite:2] |
| 支持周期 | premier support 于 2027-12 后终止[cite:16] | 持续更新 |
| 迁移定位 | — | 官方明确"不是一比一复制"，核心对象（Item/BOM/变更/文档/质量）保留，定制从代码转向业务规则与低代码[cite:16] |
| 并行运行 | 可与 Fusion 共存 | 支持分阶段迁移与共存[cite:16] |

> 研究口径：本文只讨论 **Fusion Cloud PLM**；Agile 仅作为迁移来源与能力对照，不把 Agile 的既有功能默认视为 Fusion 已具备。

### 1.3 版本节奏与 UX

截至 2026-12，官方文档已提供 26A–26D 各版本页面，其中 **26D** 为本次取证的最新版本[cite:6]。近几个版本的主线是 **Redwood UX** 与 **AI Agent**：

- 25C：结构网格支持拖拽建结构、替换组件、剪贴板/Spotlight[cite:21]。
- 25D：结构层级树视图（只读、变更上下文显示第一层红 line）[cite:20]；Component Replacement Assistant AI Agent[cite:12]。
- 26A：Redwood 工作流增强——复制工作流、上下文 DFF、变更行附件、自动计算 use-up date、变更上下文查看 Item 红 line、跨状态发布变更单、参与人耗时统计[cite:13]。

---

## 2. 模块全景

```
Oracle Fusion Cloud PLM
├─ Product Management（核心，Product Development + Product Hub）
│  ├─ Items / Documents（Item Class、属性、模板、生命周期阶段）
│  ├─ Structures（BOM：单层/多层/层级/汇总、位号、替代件、删除组）
│  ├─ Manufacturers / Manufacturer Parts / AML
│  ├─ Change Orders / Change Requests / NIR（新物料申请）
│  ├─ Workflows（审批、参与人、任务、通知）
│  ├─ Attachments / Relationships / Cost Rollup
│  └─ Product Hub（站点 Item、商业化、目录、发布）
├─ Innovation Management
│  ├─ Ideas Workspace（创意）
│  ├─ Concepts Workspace（概念/需求/提案）
│  └─ 需求与组合管理
├─ Quality Management
│  ├─ Quality Issues / Quality Actions（CAPA/8D/SCAR）
│  └─ Problem Reports / Corrective Actions（PLM 视角）
└─ Configuration Modeling（可配置产品、选配规则、模型仿真）
```

四个应用域的官方定义见产品页[cite:1]；Item/Document/Structure/Change 的业务对象定义见《Using Product Development》[cite:3]。

### 2.1 Product Development 与 Product Hub 的分工

| 维度 | Product Development | Product Hub |
|---|---|---|
| Item 组织 | Master Organization | Site Organization |
| 阶段 | 设计、早期开发、原型 | 制造、商业化、发布 |
| 主要动作 | 建 Item/文档、搭结构、走变更 | 补商业化/运营属性、包装、目录、发布 |
| 变更可见性 | 全类型可编辑（商业化变更只读）[cite:4] | 商业化变更单的主编辑区[cite:4] |

这一分层解释了为什么"PLM 的 Item"与"ERP 的 Item"不能简单等同：PLM 先有设计态主数据，再由 Product Hub 发布为各站点/下游系统可消费的数据[cite:3][cite:14]。

---

## 3. 核心对象模型

| 对象 | 定义 | 关键设计点 |
|---|---|---|
| Item | 产品或零件的业务对象，承载技术/工程属性 | 必须有 Item Class 与 Lifecycle Phase；可在 Product Development 或 PIM 创建[cite:3][cite:8] |
| Document | 另一种 Item，表示描述或规范 | 不能关联 Manufacturer Part[cite:3] |
| Manufacturer | 制造商主数据 | 必须先建制造商，才能建其制造商零件[cite:3] |
| Manufacturer Part | 制造商生产的零件 | 通过 AML 关联到自家 Item；可出现在结构行上[cite:3] |
| Structure | 组件的层级清单（BOM） | 含 Item 与文档；有 primary/alternate 结构；支持位号、替代件[cite:3][cite:6] |
| Formula | 配方（流程制造） | 支持多产出（主产品/联产品/副产品）与成分级控制[cite:3] |
| Change Order | 可红 line 的正式变更载体 | 审批通过生效；支持版本控制[cite:4] |
| Change Request | 不可红 line 的变更建议 | 用于已发布 Item 的修改建议，如供应商提变更[cite:4] |
| New Item Request（NIR） | 新物料申请单 | 按 Item Class 启用；Draft→提交→审批→Scheduled；审批后不可修改[cite:17] |

### 3.1 生命周期阶段

预置四类阶段：**Design / Preproduction（或 Prototype）/ Production / Obsolete**；企业可在同一预置阶段下派生多个自定义阶段（如 Production 拆成 Production 与 In Manufacturing）[cite:8]。

关键约束：
- 每个 Item/Document 必须有阶段；阶段必须先在 Item Class 上配置[cite:8]。
- **修改阶段必须通过变更单**；可从 Obsolete 恢复[cite:8]。
- 结构规则：Preproduction/Production 阶段下，组件阶段不得低于父项；已批准装配体不能加入 Draft 组件；父项阶段推进到 Preproduction/Production 会触发向下游的 hand-over[cite:7]。

---

## 4. 结构（BOM）机制

### 4.1 结构与视图

结构定义"组成某个 Item 的组件层级"，包含装配/子装配所需的 Item 与支撑文档，并记录数量与父子关系[cite:3]。Redwood 结构页提供四种视图[cite:6]：

| 视图 | 能力 | 是否可编辑 |
|---|---|---|
| Single level | 单层组件列表，可建结构头、加/删/改组件 | ✅ 唯一可编辑视图 |
| Multi level | 展开所有层级 | ❌ 只读 |
| Hierarchy | 树形展示，区分父装配/Item/文档子装配/文档 | ❌ 只读；变更上下文仅第一层红 line |
| Summary | 全结构组件聚合，可下钻明细 | ❌ 只读 |

结构头分 **primary** 与 **alternate**；未建 primary 时结构页默认无数据，必须切到 alternate 查看[cite:6]。结构可从新建、从现有复制、从公共结构创建[cite:6]。

### 4.2 结构行能力

- **位号（Reference Designators）**：可在结构行维护，变更单中也可编辑[cite:6][cite:3]。
- **替代件（Substitute Components）**：每个组件可挂多个替代件，替代数量是"替换整个组件数量"所需数量，可不同于组件用量；计划清单/模型/选项类/计划组件不能有替代件；可带变更单或不带变更单添加[cite:3]。
- **删除组（Delete Group）**：移除组件时先加入删除组，处理删除组时才校验删除约束；直接点 Remove 是给组件打结束日期[cite:6]。
- **Where Used**：按上下文日期查询；结构侧只能选当前修订的起止日期，Where Used 可选过去或未来日期，并显示未来生效/未来待定的父项[cite:6]。
- **BOM 对比**：官方产品页提供 BOM Compare，用可视化标记比较多个 BOM、修订或红 line 的差异[cite:1]。

### 4.3 结构规则（易被忽略的硬约束）

《Rules About Item Structures》给出了一组必须在服务端校验的规则[cite:7]：

1. 子件 Obsolete 时，父项不能恢复。
2. Draft 状态的 Item 可加入结构；但装配体已批准时，Preproduction/Production 阶段不能再加 Draft 组件。
3. 组件阶段应不低于父项（仅 Preproduction/Production）。
4. 已作为受影响对象挂在变更单上的 Item，不能绕过变更管理直接编辑。
5. 不能在子件上再挂父件（禁止父子倒置）。
6. 商业 Item 不能加入工程变更单。
7. 已通过 ECO 发布的组件/父项、挂在待定变更上的组件、已取消变更中的组件，均不能删除。
8. 父项 Active 时子件不能 Obsolete；父项 Obsolete 时子件仍可 Active。

> 这些规则说明：BOM 编辑不是"表格增删行"，而是**阶段、版本、变更状态三者联合约束**下的受控操作。

---

## 5. 变更管理

### 5.1 变更类型 = 能力矩阵

变更单必须在预置的变更类型下创建；变更类型由管理员在 `Setup and Maintenance → Product Management → Change Orders → Manage Change Order Types` 配置[cite:4]。预置类型及能力如下[cite:4]：

| 变更类型 | 用途 | 支持改版 | 支持审计报告 | 支持红 line |
|---|---|---|---|---|
| Engineering Change Order | 设计阶段重大变更，版本号自动递增 | ✅ | ✅ | ✅（Item 明细/EFF/结构/AML/附件） |
| Change Order without Revision Control | 不需改版或小变更（如换等效制造商件） | ❌ | ✅ | ✅（AML/EFF/Item 明细） |
| Change Request | 对已发布 Item 提变更建议（如供应商提规格修改） | ❌ | ❌ | ❌ |
| Deviation Change Request | 在特定时间段内偏离流程/规格（如临时用替代件） | ❌ | ❌ | ❌ |
| Commercialization Change Order | 商业化阶段变更；PIM 中创建编辑，Product Development 只读 | ✅ | ❌ | ✅ |
| Problem Report | 质量问题报告；供应商协同必需 | ❌ | ❌ | ❌ |
| Corrective Action | 纠正措施；8D 从该类型继承，不在下拉中单列 | ❌ | ❌ | ❌ |

这张表的价值在于：**"变更类型"同时决定了版本行为、审计行为与红 line 行为**。把三者拆成独立开关，比在代码里按类型写 `if` 更可维护。

### 5.2 变更单 vs 变更请求

- 变更单允许对必要修改做标记（markup），审批通过后生效；变更请求不提供 markup[cite:4]。
- 变更单一旦用于正式补充 Item 属性或搭建结构，后续任何规模的修改都必须再走一张变更单[cite:3]。
- 二者都通过正式评审/审批工作流提交，支持创建、编写/查看、提交、跟踪状态、按计划日期实施[cite:4]。

### 5.3 受影响对象、红 line 与生效日

- 受影响对象是变更的作用点；红 line 展示"改了什么"（Item 明细、EFF、结构、AML、附件）[cite:4]。
- 每个受影响对象可选择"审批通过即生效"或未来生效日[cite:9]。
- 同一对象挂在多张变更单上时，**每个修订必须使用不同生效日**；修改版本必须落在既有生效日之间[cite:9]。
- 选择要修改的修订时，只能选"当前生效"或"未来生效且变更单处于 Scheduled 状态"的修订，不能选待审批修订[cite:9]。
- 移除/替换组件时，可调用 `Calculate Use-Up Date`，从 Supply Planning 的计划中取 use-up date 作为生效日；该动作仅在启用 Supply Chain Planning offering 时可见[cite:9]。

### 5.4 版本计算

20D 起，工程变更单计算下一版本号的规则[cite:10]：

1. 不再只看过去/当前/未来生效版本，而是把**过去、当前、未来生效、待定**全部纳入。
2. 以**创建时间最新**的修订为基准，而不是生效日最远的修订。
3. 若算出的版本号已被占用，则继续递增直到找到未占用号，不把版本号留空。
4. 版本号算法支持最多 18 字符。

失败场景：在 Item 上执行 `Assign to Change Order`、或用 `Save As` 创建 ECO 时，若无法算出下一版本，版本字段会留空；此时访问附件页会提示先指定新版本，否则在提交审批时被拦截[cite:10]。

### 5.5 影响分析

影响分析可从两个入口发起[cite:5]：

- **Impacted Product 面板**：查看某个受影响产品的详情，过滤多级结构，只看被本次变更影响的部分。
- **Affected Object 面板**：选中某个受影响对象，从工具栏或 Actions 启动。

输出包括：受影响产品列表、每个产品为何受影响、有多少受影响对象波及该产品；系统会打开受影响装配体并定位被修改对象在结构中的位置，供发起人与评审人决策[cite:5]。

### 5.6 工作流

- 变更通过正式评审/审批工作流提交，支持参与人、任务、通知、审批/驳回、终止/重启[cite:3][cite:13]。
- 26A 起支持：复制工作流、上下文敏感 DFF、变更行附件、自动计算 use-up date、变更上下文查看 Item 红 line、在变更上下文中改 Item Class、按数据存在性指示跳转、查看参与人耗时、跨状态发布工程/商业化/无版本控制变更单、配置参与人移除与工作流终止/重启权限[cite:13]。

---

## 6. 质量与合规闭环

Fusion 把质量拆成两段：供应链执行侧的 **Quality Inspection Management + Quality Issues/Actions**，以及 PLM 侧的 **Problem Report + Corrective Action**。前者已在 `research-fusion-quality-2026-11-21.md` 中拆解，本节只补 PLM 视角。

| 能力 | 载体 | 与变更的关系 |
|---|---|---|
| 质量问题/行动 | Quality Issue / Quality Action | Quality Management 工作区产生的 Issue/Action 可由 Product Development 的变更单承接处理[cite:3] |
| 问题报告 | Problem Report（一种变更类型） | 仅 Quality Management 工作区用户可用；供应商协同识别/解决问题的必需类型[cite:4] |
| 纠正措施 | Corrective Action（一种变更类型） | 8D 从该类型继承；同样仅 Quality Management 用户可用[cite:4] |
| 供应商质量协同 | Supplier Portal 的 Quality 页签 | 供应商可创建问题报告与纠正措施，并查看 Item 上的质量对象[cite:11] |
| 电子签名/审计 | 工作流 + 审计报告 | 变更审计报告是变更类型的能力之一；Item 变更历史与附件版本可追溯[cite:4][cite:3] |

设计要点：**质量对象不是变更单的附属字段，而是可与变更单双向关联的独立对象**。Project Development 只是把质量对象"带进"变更流程，而不是吞并它[cite:3]。

---

## 7. 供应商协同能力边界

### 7.1 Supplier Portal（PLM 对象）

供应商用户在门户上可查看 Item 的以下页签[cite:11]：

- General Information（含版本号与对应变更单；取消的版本不显示）
- Attachments
- Structure（BOM）
- AML（ approved manufacturers list）
- Changes（该 Item 所在的变更）
- Quality（问题报告/纠正措施）
- Where Used
- History（启用审计的 Item 属性变更）

可执行动作[cite:11]：

- 创建问题报告与纠正措施。
- 查看变更。
- 提交变更请求（Change Request）。
- 发布变更单（在授权范围内）。

边界很明确：**供应商看到结构与 AML，但不能直接编辑结构**；需要改动时走 Change Request，由内部评审后转为变更单。这与 5.1 中 Change Request "无 markup、面向已发布 Item 的修改建议"的定位一致[cite:4]。

### 7.2 Product Hub Portal（供应商自建产品）

Product Hub Portal 另有一条通道：供应商可创建、编辑、批量上传**自己的产品**，上传数据先进入暂存区（staging area），再走治理流程[cite:22]。这与 Supplier Portal 的"查看/提变更"是两条不同的协同路径：

| 通道 | 对象 | 供应商权限 | 数据落点 |
|---|---|---|---|
| Supplier Portal | 企业 Item/结构/AML/变更/质量 | 只读 + 提变更请求 + 建质量问题 | 直接进入 PLM 流程 |
| Product Hub Portal | 供应商自有产品 | 创建/编辑/批量上传 | 暂存区，待治理 |

> 对本项目的含义：若未来做供应商协同，优先实现"只读结构 + 提变更请求"，不要一上来开放结构编辑；后者需要 Item Class/Item/变更单三层授权与暂存治理，成本高得多。

---

## 8. CAD、集成与扩展

### 8.1 CAD 集成

官方明确：可通过 **Changes、Items、Structures 的 Web Service** 把 CAD 中的 Item/BOM/变更纳入 Product Development 管理，同时 CAD 设计与数据仍留在本地 CAD PDM；也可对接 Agile Engineering Collaboration 或云 CAD[cite:3]。

可视化侧由 **Oracle AutoVue** 承担：支持 MCAD、ECAD、2D CAD、Office 文档的查看、标注与协作，AutoVue VueLink 负责与 PLM/内容管理系统之间的文档流[cite:19]。

### 8.2 与 ERP/SCM 的数据流

| 流向 | 机制 | 说明 |
|---|---|---|
| PLM → 下游 ERP/电商 | Product Hub Publication Job 定时进程，按 Spoke System 发布 Item[cite:14][cite:15] | 首次全量（Publish All Records=Yes），之后按日期增量；超过 1000 条需调优 profile |
| 外部系统 → PLM | FBDI 导入：先导 Item 版本，再导变更单[cite:18] | 变更单导入是可选的；顺序错误会导致版本/变更对不上 |
| PLM → 制造 | 父项阶段推进到 Preproduction/Production 触发 hand-over[cite:7] | 结构交接后由制造侧工作定义消费 |
| PLM → 计划 | use-up date 作为结构组件移除/替换的生效日[cite:9] | 需启用 Supply Chain Planning |
| PLM → 采购 | AML/制造商件 + Design-to-Source Agentic App[cite:3][cite:1] | 采购寻源与合同仍归 Procurement |
| PLM → 质量 | Quality Issue/Action、Problem Report/Corrective Action[cite:3][cite:4] | 检验执行仍在 Quality Management |

### 8.3 API 与低代码扩展

- SCM REST 暴露 `productChangeRequests` 资源及其 DFF 子资源，可用于变更请求的集成[cite:23]。
- CAD/变更/Item/结构集成以 Web Service 为主[cite:3]。
- Application Composer 可扩展页面与字段，但有明确限制：变更单不能创建子对象，`Create Child Object` 按钮已不可用；变更单 Details 页布局只能改字段，不能改落地页与创建对话框[cite:24]。

---

## 9. 与 ERP 合同/采购/库存的边界

Fusion PLM **不持有**合同、采购订单、库存余额；它持有的是"产品该怎么定义"与"定义怎么变"。边界可归纳为：

| 领域 | PLM 负责 | ERP/SCM 负责 | 交界对象 |
|---|---|---|---|
| Item 主数据 | 设计态 Item、属性、Item Class、生命周期阶段 | 站点 Item、库存组织、运营属性 | Item 发布（Publication Job）[cite:14] |
| BOM | 工程结构、替代件、位号、AML | 制造 BOM/工作定义、工艺路线 | 结构 hand-over[cite:7] |
| 变更 | 变更类型、受影响对象、红 line、审批、版本、生效日 | 采购/计划/制造的执行调整 | 生效日与 use-up date[cite:9] |
| 质量 | 设计质量问题、问题报告、纠正措施 | 收货/WIP 检验、库存处置 | Quality Issue/Action[cite:3] |
| 供应商 | 供应商可见的 Item/结构/变更；变更请求 | 供应商准入、合同、PO、ASN | Supplier Portal[cite:11] |
| 成本 | 结构成本卷算（Roll Up Costs）[cite:3] | 标准成本、实际成本、财务核算 | 成本卷算结果 |

这条边界的关键判断：**PLM 的"生效"是工程生效，不是财务/库存过账**。变更单审批通过只代表产品定义可以按新版本生效；库存、在途、PO 的处理由 SCM/ERP 侧按生效日与 use-up date 自行消化[cite:9]。

---

## 10. 对本项目 ECM/BOM 设计的启示

> 现状基线：`engineering_change`（头）+ `engineering_change_line`（明细），`change_type=new/revise/obsolete`，工程结构 `item_structure.usage=engineering` 与生产结构 `usage=production` 分离，差异实时计算、确认后写明细、`apply` 前置校验。见 `spec-project-g4-engineering-bom-2026-11-03.md`。

### 10.1 方向一致，粒度偏窄

本项目与 Fusion 同属"变更单驱动 EBOM→MBOM"家族；差异在于 **Fusion 的受影响对象有五种（Item、Document、AML、Structure、Attachment），本项目只有 Structure 一种**。这决定了本项目当前更像"BOM 变更单"，而不是完整 ECM。

| 维度 | Fusion PLM | 本项目现状 | 判断 |
|---|---|---|---|
| 变更载体 | Change Order + 受影响对象 + 红 line | `engineering_change` + 明细 | 结构变更已覆盖，对象类型待扩展 |
| 变更类型 | 7 种，带能力矩阵 | 3 种（new/revise/obsolete） | 枚举混合了"意图"与"操作"，建议拆分 |
| 版本 | 自动递增，按创建时间取基准，跳过占用号 | `revision` 字段 | 需补并发/占用校验 |
| 生效日 | 审批生效或未来生效，多变更单生效日必须不同 | 头上有 `effective_date` | 需补"同对象未结变更"冲突校验 |
| 生命周期 | 4 阶段，阶段变更必须走变更单 | 无阶段概念 | 建议 P1 引入最小四阶段 |
| 结构能力 | 位号、替代件、删除组、Where Used、BOM 对比 | 基础结构行 | 按需增强，不必一次做全 |
| 影响分析 | 多级结构定位 + 受影响产品列表 | 差异预览 | 可复用结构递归查询补 Where Used |
| 供应商 | 只读 + 提变更请求 | 无 | 后置 |
| 质量联动 | Quality Issue/Action 可挂变更 | 有 `case` 质量类型 | 可建立 `case → engineering_change` 关联 |

### 10.2 可直接借鉴的五点

1. **把变更类型拆成"意图 + 能力"**：保留 `change_type` 表示 new/revise/obsolete，另加 `revision_control`、`redline_enabled`、`audit_required` 三个能力位；审批与校验按能力位执行，而不是按枚举写分支。对应 Fusion 的变更类型能力矩阵[cite:4]。
2. **受影响对象表**：即使当前只支持 Structure，也建议把 `engineering_change_line` 抽象为"affected object + operation + target revision + effective date"四元组，为未来扩展 Item/AML/Attachment 留位。对应 Fusion 的 Affected Objects[cite:9]。
3. **版本计算规则显式化**：按"同 Item 下创建时间最新的结构版本"取基准，遇占用号递增；并在 `apply` 前校验目标生产结构未被其他未结变更占用。对应 Fusion 20D 后的算法[cite:10]。
4. **生效日唯一性校验**：同一 `item_id` + `target_structure_id` 上，未结/已批准变更的生效日不得重复；新增变更的生效日若落在既有区间内，按 Fusion 规则允许，但必须提示"将插入到 B 与 C 之间"[cite:9]。
5. **影响分析先做 Where Used**：不必先做完整 Impact Analysis，先把 `item_structure` 的多级递归 Where Used 暴露到变更详情页，审批人即可看到"这次改结构会波及哪些父项"。对应 Fusion 的 Impact Analysis 入口[cite:5]。

### 10.3 暂不建议照搬的三点

1. **AML/制造商件**：这是采购与合规的独立主数据域，牵涉 Manufacturer、Manufacturer Part、AML 三张表与供应商准入；在本项目未做采购协同前，引入会形成"有表无流程"的空转。
2. **Formula（配方）**：流程制造专用，与离散制造 BOM 语义不同；本项目无流程制造场景，不应为"对齐 Fusion"而建。
3. **NIR（新物料申请）**：Fusion 的 NIR 是独立工作流（Draft→提交→审批→Scheduled），与变更单并行；本项目当前可用 `engineering_change(change_type=new)` 覆盖"首次建 BOM"，但**新建 Item 本身**不在其范围内。若未来要管"新物料准入"，应单独建 NIR，而不是把 Item 创建塞进变更单。

### 10.4 建议的演进顺序

| 阶段 | 内容 | 理由 |
|---|---|---|
| P0（当前） | 保持 `engineering_change` + 结构差异 + apply 校验 | 已可用，不推翻 |
| P1 | 变更类型能力位 + 生效日冲突校验 + Where Used | 低成本、直接降低变更事故 |
| P2 | 生命周期四阶段（阶段变更必须走变更单） | 与结构 hand-over 语义对齐[cite:7][cite:8] |
| P3 | 受影响对象扩展到 Item/Attachment；质量对象关联 | 向完整 ECM 靠近 |
| P4 | 供应商只读门户 + 变更请求 | 依赖权限与门户基础设施 |

---

## 11. 关键设计决策与风险

| # | 决策/风险 | 说明 | 建议 |
|---|---|---|---|
| D1 | 变更类型用枚举还是能力矩阵 | 枚举简单但每加一种类型就要改代码；能力矩阵灵活但配置复杂 | 先"枚举 + 三个能力位"，不做过早的元数据化 |
| D2 | 红 line 存快照还是实时算 | Fusion 用受影响对象 + 红 line；本项目现在实时算差异 | 保持实时算，但记录"变更基线版本"，避免审批期间结构被并发改动导致红 line 漂移 |
| D3 | 生效日与版本并发 | 多张变更单改同一对象时，Fusion 要求生效日不同[cite:9] | `apply` 前置校验必须包含"同对象未结变更 + 生效日冲突"两项 |
| D4 | 是否引入生命周期阶段 | Fusion 阶段是结构交接与删除约束的开关[cite:7][cite:8] | P2 引入 Design/Preproduction/Production/Obsolete 最小集，阶段变更强制走变更单 |
| D5 | 供应商协同边界 | Fusion 供应商只读结构、提变更请求[cite:11] | 不开放结构编辑；变更请求单独建模，不复用 `engineering_change` 的审批链 |
| D6 | 质量对象与变更的关联 | Fusion 的 Quality Issue/Action 可挂变更[cite:3] | 用 `case_link` 建 `case → engineering_change` 多对多关联，不复制字段 |
| D7 | 范围控制 | Fusion 能力强但本项目建设成本有限 | 以"变更事故率"为优先级依据，先做 P1 两项，不追求功能对齐 |

---

## 12. 待验证清单

- [ ] Fusion 变更单的完整状态机与状态名（本次仅取证到"按变更类型配置工作流""Scheduled""待审批修订不可选"等片段，未取得完整状态清单）。
- [ ] 变更类型与审批工作流的绑定粒度：是"按类型"还是"按类型 + 优先级/原因"组合？官方 FAQ 提到高优先级/安全原因可走不同审批层级，但未取得配置细节。
- [ ] Item Grade 的计算公式与输入项（文档仅说明会考虑子件状态、AML、待定变更，未给出权重/算法）。
- [ ] Product Hub 发布到 Manufacturing 的 Item 是否自动生成工作定义，还是需制造侧单独配置。
- [ ] `productChangeRequests` REST 资源是否覆盖 Change Order（当前仅取证到 Change Request 的 DFF 子资源[cite:23]）。
- [ ] Supplier Portal 的授权模型是否真的到"Item Class / Item / Change Order"三层（R13 文档提到按对象授权，需在 26B 文档中复核）。
- [ ] 26C/26D 是否有未纳入本文的 PLM 新特性（本次重点取证 25C–26A，26C/26D 仅取证结构页[cite:6]）。

---

## 13. 来源

- [cite:1] [Oracle Fusion Cloud Product Lifecycle Management（产品页）](https://www.oracle.com/scm/product-lifecycle-management/)
- [cite:2] [Oracle Fusion Cloud PLM Data Sheet（PDF）](https://www.oracle.com/in/a/ocom/docs/applications/scm/oracle-product-lifecycle-management-cloud-ds.pdf)
- [cite:3] [Oracle Fusion Cloud SCM Using Product Development 26B（PDF）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/using-product-development.pdf)
- [cite:4] [Overview of Change Orders and Change Requests（26C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faupd/overview-of-change-orders-and-change-requests.html)
- [cite:5] [Impact Analysis in Change Orders（25C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faupd/impact-analysis-in-change-orders.html)
- [cite:6] [View Structures（26D）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/faupd/view-structures.html)
- [cite:7] [Rules About Item Structures（26B）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/rules-about-item-structures.html)
- [cite:8] [Lifecycle Phases in Product Development（26B）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/lifecycle-phases-in-product-development.html)
- [cite:9] [Effective Date and Revision for Affected Objects（26B）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/effective-date-and-revision-for-affected-objects.html)
- [cite:10] [How Revision is Calculated for Engineering Change Orders（26B）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/how-revision-is-calculated-for-engineering-change-orders.html)
- [cite:11] [View Items on Supplier Portal（26B）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/view-items-on-supplier-portal.html)
- [cite:12] [AI Agent: Component Replacement Assistant（25D What's New）](https://docs.oracle.com/en/cloud/saas/readiness/scm/25d/plm25d/25D-plm-wn-f41106.htm)
- [cite:13] [Redwood: Use Improved Workflow（26A What's New）](https://docs.oracle.com/en/cloud/saas/readiness/scm/26a/plm26a/26A-plm-wn-f41959.htm)
- [cite:14] [Integration Playbooks for SCM: Overview of the Architecture（25C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faips/plm-overview-of-the-architecture.html)
- [cite:15] [Run the Product Hub Publication Job Scheduled Process for the First Time（25C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faips/run-the-product-hub-publication-job-scheduled-process-for-the-first-time.html)
- [cite:16] [Move from Agile to Oracle Fusion Cloud PLM](https://www.oracle.com/scm/product-lifecycle-management/agile-to-fusion-cloud/)
- [cite:17] [Oracle Fusion Cloud SCM Implementing Product Management 24B（PDF）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/faipr/implementing-product-management.pdf)
- [cite:18] [Import Changes（FBDI，24A）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/faipr/import-changes.html)
- [cite:19] [Oracle AutoVue 企业可视化解决方案](https://www.oracle.com/cn/applications/autovue/)
- [cite:20] [Redwood: Populate Structure Attributes Rapidly and View Full Structure Hierarchy（25D What's New）](https://docs.oracle.com/en/cloud/saas/readiness/scm/25d/plm25d/25D-plm-wn-f40215.htm)
- [cite:21] [Redwood: Accelerate Structure Building and Editing（25C What's New）](https://docs.oracle.com/en/cloud/saas/readiness/scm/25c/plm25c/25C-plm-wn-f35647.htm)
- [cite:22] [Create Supplier Products（24B）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/fapim/create-supplier-products.html)
- [cite:23] [REST API for Oracle Fusion Cloud SCM: productChangeRequests（26C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fasrp/op-productchangerequests-productchangerequestsuniqid-child-changerequestdff-post.html)
- [cite:24] [Configuring and Extending Product Lifecycle Management（25D，PDF）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/facep/configuring-and-extending-product-lifecycle-management.pdf)