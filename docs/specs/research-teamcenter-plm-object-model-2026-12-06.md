# Siemens Teamcenter PLM 对象模型深化研究

> 版本 v1.0 · 2026-12-06 · 性质：对标研究（只读，不含代码改动）
> 证据来源：Siemens 官方 Teamcenter 产品页与官方博客、Teamcenter X 资料、Siemens Xcelerator Academy 课程说明、Teamcenter Operational Best Practices 白皮书，以及第三方实施文章与数据库表整理（用于交叉印证对象名与表名）
> 关联：[`research-fusion-plm-object-model-2026-12-05.md`](./research-fusion-plm-object-model-2026-12-05.md)（Fusion 对象/关系/流程对照基准）、[`research-sap-plm-object-model-2026-12-06.md`](./research-sap-plm-object-model-2026-12-06.md)（SAP 经典 ECM 对照）、[`spec-project-g4-engineering-bom-2026-11-03.md`](./spec-project-g4-engineering-bom-2026-11-03.md)（本项目 G4 落点）
> 结论先行：Teamcenter 的对象模型是**「业务对象 + 关系对象 + 业务规则」三层**（POM 持久层 → Business Object/Relation 层 → BMIDE 规则层）。主干为「Item → Item Revision → BOM View Revision → BOM Line/Occurrence」，变更侧为「Problem Report → Change Request → Change Notice」，配置侧为「Effectivity + Revision Rule + Variant」，制造侧为「MBOM → BOP → BOE」。它与 Fusion/SAP 最大的不同有两点：**结构挂在修订（revision-centric）**，以及**变更单以「文件夹分类受影响数据」组织**；2512 新增的 Usage BOM 则把控制粒度下沉到「零件使用（occurrence）级」，是对 revision-centric 的一次重要修正。

---

## 0. 结论摘要

1. **数据模型三层**：POM/Schema 层（`POM_object → POM_application_object → WorkspaceObject`，对应 `P*` 数据库表）→ Business Object 与 Relation 层（Item、ItemRevision、Folder、Dataset、Change Notice 等）→ 业务规则层（BMIDE 中的命名规则、Deep Copy 规则、GRM 规则）。所有用户可见对象都是 `WorkspaceObject` 的派生。[13][14][16]
2. **Item 与 Item Revision 分离**：Item 是身份（件号、名称、类型），Item Revision 是该身份的一次时间切片；修订有独立 revision ID，并回指父 Item。改设计＝在既有 Item 下新建修订，而不是改 Item。[8]
3. **结构挂在 Item Revision 上**：一个 Item Revision 拥有 BOM View，BOM View 的某一版是 BOM View Revision；产品结构使用 `PSBOMViewRevision`（表 `PPSBOMVIEWREVISION`），其下挂 BOM Line/Occurrence（表 `PPSOCCURRENCE`），并通过 Structure Revisions 关系回链到 Item Revision。[14][15]
4. **BOM Line 是数量与配置的载体**：父子关系不是“件号对件号”，而是“父 BOM View Revision → occurrence → 子 Item”；用量、单位、生效性、替代、变型条件都落在 occurrence/BOM Line 上。这一点与 SAP 的 BOM Item 类似，但 Teamcenter 的 occurrence 语义更强。[14][15]
5. **变更闭环遵循 CMII**：Problem Report（问题）→ Change Request（ECR，请求）→ Change Notice（ECN/ECO，授权执行）。Change Notice 用一个变更对象承载全部受影响数据，并按 **problem items / impacted items / solution items / reference items** 四类文件夹组织。[7]
6. **ECO 通常是 Change Notice 的别名**：Teamcenter 标准对象是 Change Notice；多数企业把 ECO 映射为 Change Notice，不另建对象；Deviation（偏离）是独立对象，不是变更。[7]
7. **变更分级是实践而非对象**：Major / Standard / Minor 三档由表单/流程配置实现，决定是否新件号、影响分析范围与审批路径；Teamcenter 对象本身不强制这三档。[7]
8. **生效模型四类**：日期（date）、序列号（serial）、生产单元（unit）、变型（variant）；另有“修订级生效 vs 使用级生效”两种落点，官方建议同一产品不要混用两者。[5][9][3]
9. **Revision Rule 是“按上下文解析结构”的开关**：按指定生效日期或组件发布状态配置结构；它决定同一套 BOM 在不同时间/状态视图下看到什么，是 Teamcenter 配置管理的核心机制。[5][15]
10. **2512 的 Usage BOM 把控制粒度下沉到使用级**：Collaborative Parts + Part Usages，让单条零件使用拥有独立生命周期、修订与发布状态，支持多人并发、并行变更、使用级追溯；这是对传统“靠装配件修订控制整棵结构”的修正。[3][4]
11. **变更与改版在 UI 上绑定**：NX/Active Workspace 的 Save As 新建修订时可携带 Change Notice，并可选择“替换会话内全部组件为最新修订”，把设计动作与变更记录连成一条链。[8]
12. **对本项目的直接启示**：G4 现有 `usage ∈ {engineering, production}` 与 Teamcenter 的 EBOM/MBOM 分层目标一致；`engineering_change` 的“头+明细+状态机”覆盖了 Teamcenter Change Notice 的最小闭环，但缺少 PR/CR 前置、四类受影响文件夹、变更分级、Revision Rule 与使用级控制。这些多数应列为 P2/不做，不推翻 G4 v1.5 既有裁决（详见 §8、§10）。

---

## 1. 研究对象与边界

### 1.1 研究问题

| # | 问题 | 对应章节 |
|---|---|---|
| Q1 | Teamcenter 有哪些对象？如何分层？ | §2 |
| Q2 | 对象之间是什么关系（基数、方向、约束）？ | §3、§4 |
| Q3 | 驱动这些对象的业务逻辑是什么（修订、结构、变更、生效、配置）？ | §5、§7 |
| Q4 | 对象如何沿上下游流程交接（设计→变更→发布→制造/服务）？ | §6 |
| Q5 | 与 Fusion/SAP 的差异，以及对本项目 G4 的映射与取舍？ | §8、§9、§10 |

### 1.2 边界与口径

- **产品范围**：Siemens Teamcenter（含 Active Workspace 客户端、Teamcenter X SaaS 交付），重点覆盖产品数据管理（Item/Revision/Dataset/Folder）、BOM 管理（BOM View/BOM Line）、变更管理（PR/CR/CN）、配置管理（Effectivity/Revision Rule/Variant）、分类（Classification）、制造（MBOM/BOP/BOE）。[1][2][12]
- **版本口径**：Teamcenter 为持续交付产品，文中涉及版本处标注版本（如 14.3 的变更合并、2312 的影响分析视图、2512 的 Usage BOM、2606 的影响分析增强）。未标注版本的对象语义按经典主线处理。
- **不包含**：Teamcenter 全部行业解决方案（如 A&D、汽车）、Requirements Manager / Systems Engineering 全量对象、MRO/服务生命周期全量对象、底层部署与性能调优。未取证项进入 §11 待验证清单。
- **证据分级**：
  - **P0** = Siemens 官方产品页 / 官方资料（能力名称、产品定位）；
  - **P1** = Siemens 官方博客、白皮书、官方培训课程说明（对象语义与实践，官方口吻）；
  - **P2** = 第三方实施文章、数据库表整理、培训讲义（用于交叉印证具体类名/表名，不单独支撑产品定位结论）。
- **重要限制**：Siemens 官方帮助文档（`docs.sw.siemens.com`）需登录，本次未取得。`ItemRevisionMaster`、`PSBOMViewRevision`、`PPSOCCURRENCE`、`PSTRUCTURE_REVISIONS` 等具体类名/表名来自 P1 白皮书训练材料与 P2 数据库整理，正文中标注证据级别；涉及单一 P2 来源的具体字段进入 §11。

### 1.3 与其他报告的分工

| 报告 | 关注点 | 与本报告关系 |
|---|---|---|
| `research-fusion-plm-object-model-2026-12-05.md` | Fusion 对象/关系/流程深化 | 本报告与其同构，便于逐项对照 |
| `research-sap-plm-object-model-2026-12-06.md` | SAP 经典 ECM 对象模型 | 本报告与其同构，三者构成“云原生 PLM / 经典 ERP-PLM / 平台化 PLM”三角 |
| `spec-project-g4-engineering-bom-2026-11-03.md` | 本项目 G4 工程变更设计 | 本报告 §8 给映射与差距，不直接改 spec |

---

## 2. 对象总览与分层

### 2.1 数据模型的三层结构

| 层 | 内容 | 作用 | 证据 |
|---|---|---|---|
| POM / Schema 层 | `POM_object` → `POM_application_object` → `WorkspaceObject`；每个业务类对应 `P+类名` 的表 | 持久化映射，接近数据库表 | [13][14] |
| Business Object / Relation 层 | Item、ItemRevision、Folder、Dataset、Change Notice 等业务对象；对象之间用 Relation（含 GRM Relation）连接 | 业务实体与关系建模 | [13][16] |
| Business Rules 层 | BMIDE 中的命名规则、条件、Deep Copy 规则、GRM 规则、扩展 | 控制对象行为与关系行为 | [13][16] |

> 关键点：Teamcenter 的“对象模型”不是只有表，而是**表（POM）+ 业务对象 + 关系对象 + 规则**四件套。同一个业务动作（如“另存为新修订”）背后是命名规则、Deep Copy 规则与关系规则的组合。[13][16]

### 2.2 对象清单（分层）

| 层 | 对象 | 作用 | 归属/说明 |
|---|---|---|---|
| 基础层 | WorkspaceObject | 所有用户可见对象的基类 | Item/Folder/Dataset/ItemRevision 均派生于此 [13] |
| 主数据层 | Item | 件号/文档/装配的身份聚合根 | 承载属性、关系、附件 [8] |
| 主数据层 | Item Revision | Item 的时间切片；有 revision ID | 新修订回指父 Item [8] |
| 主数据层 | ItemRevisionMaster | 修订级主属性容器（表单） | P2，待验证 [14] |
| 主数据层 | Dataset | 文件容器（CAD、图纸、文档等） | 由 Dataset 类型决定文件组织 [13] |
| 主数据层 | Folder | 组织容器（含变更单内的分类文件夹） | WorkspaceObject 派生 [13] |
| 主数据层 | Form | 属性表单 | 属性挂载 [16] |
| 结构层 | BOM View（BOMView） | 某个 Item Revision 的结构视图 | 一个修订可有多视图 [14] |
| 结构层 | BOM View Revision（BOMViewRevision） | BOM View 的某一版 | 结构随修订演进 [14] |
| 结构层 | PSBOMViewRevision | 产品结构（Product Structure）BOM 视图修订 | 表 `PPSBOMVIEWREVISION` [14] |
| 结构层 | BOM Line / Occurrence | 结构行：父→子、用量、单位、生效、替代、变型 | 表 `PPSOCCURRENCE` [14][15] |
| 结构层 | Structure Revisions | BOM View Revision ↔ Item Revision 的关系 | 表 `PSTRUCTURE_REVISIONS` [14] |
| 结构层 | Substitute / Alternate | 替代件/备选件 | 行级能力 [24] |
| 结构层 | Variant Condition / Constraint | 变型条件与约束 | 配置管理 [15] |
| 变更层 | Problem Report | 问题报告（CMII 起点） | Change 对象族 [7] |
| 变更层 | Change Request（ECR） | 变更请求：改什么、为什么、影响什么 | Change 对象族 [7] |
| 变更层 | Change Notice（ECN/ECO） | 已批准的变更授权与执行载体 | 标准对象 [7] |
| 变更层 | Deviation Request | 限时/限量的偏离许可，不是变更 | 独立对象 [7] |
| 变更层 | 受影响数据文件夹 | problem / impacted / solution / reference items | Change 对象内组织 [7] |
| 变更层 | Workflow / Task | 审批与任务路由 | EPM 工作流 [6][20] |
| 配置层 | Effectivity | 日期/序列号/单元/变型生效 | 行级或修订级 [5][9] |
| 配置层 | Revision Rule | 按日期/发布状态解析结构 | 配置上下文 [5][15] |
| 配置层 | Product Configurator | 变型逻辑与规则求解 | 配置器 [23] |
| 分类层 | Classification（Basic / Advanced） | 分类层级、类、属性、视图 | DIN 4000 / ECLASS [11] |
| 制造层 | MBOM | 制造 BOM | 制造域 [12][31] |
| 制造层 | BOP（Bill of Process） | 工艺/工序序列 | 制造域 [12] |
| 制造层 | BOE（Bill of Equipment） | 设备/工装清单 | 制造域 [12] |
| 发布层 | Release Status | 发布状态（如 Prototype / Preproduction / Production / Obsolete） | `PRELEASE_STATUS_LIST` [5][14] |
| 交付层 | Teamcenter X | SaaS 交付形态与预配置套餐 | Essentials/Standard/Advanced/Premium [2][27] |

### 2.3 三个产品视角的对象归属

| 维度 | 传统 Teamcenter（revision-centric） | Usage BOM（2512 起） | Teamcenter X（SaaS） |
|---|---|---|---|
| 结构控制粒度 | 装配件修订 | 单条零件使用（Part Usage） | 同传统，预配置最佳实践 |
| 变更落点 | 新修订 + Change Notice | 使用级修订/发布，可并行变更 | 新修订 + Change Notice |
| 生效 | 修订级或使用级 | 使用级 + 日期/单元/里程碑 | 同左 |
| 适用 | 稳定、串行改版 | 高变型、频繁变更、并发协作 | 中小企业快速上线 |

> 判断：**不要把 Usage BOM 与 Assembly BOM 当成互斥的两套产品**。官方表述是同一产品结构方法论的演进：传统按装配件修订控制，Usage BOM 把控制点下沉到使用级，二者可并存于不同产品线。[3][4]

---

## 3. 对象关系模型

### 3.1 关系主干（文本图）

```
WorkspaceObject
   │
   ├── Item ──1:N──► Item Revision ──1:N──► BOM View ──1:N──► BOM View Revision
   │      │                 │                                      │
   │      │                 ├──1:N──► Dataset（CAD/图纸/文档）       ├──1:N──► BOM Line / Occurrence
   │      │                 ├──1:N──► Form（ItemRevisionMaster）    │            │
   │      │                 └──1:N──► Release Status                 │            ├──N:1──► 子 Item / 子 Item Revision
   │      │                                                          │            ├──1:N──► Substitute / Alternate
   │      └──1:N──► Folder                                           │            └──1:N──► Effectivity（行级）
   │                                                                 │
   │                                                                 └──N:1──► Structure Revisions ──N:1──► Item Revision
   │
   ├── Dataset ──1:N──► ImanFile（物理文件，P2 待验证）
   └── Folder（可嵌套）

Problem Report ──N:M──► Item / Item Revision
Change Request（ECR）──N:M──► Item / Item Revision / Document
Change Notice（ECN/ECO）──1:N──► 四类文件夹（problem / impacted / solution / reference）
Change Notice ──1:N──► Workflow / Task
Change Notice ──N:M──► Item Revision（solution items）──1:N──► Effectivity

Item Revision ──N:M──► Classification（分类类/属性）
Item Revision ──N:M──► Variant Condition（变型）
Item（EBOM 根）──► MBOM ──► BOP ──► BOE（制造域，跨对象域引用）
```

### 3.2 关系表（基数、方向、约束）

| # | 关系 | 基数 | 方向 | 关键约束 / 语义 |
|---|---|---|---|---|
| R1 | Item → Item Revision | 1:N | 身份→切片 | 修订有独立 revision ID；回指父 Item；改设计新建修订而非改 Item [8] |
| R2 | Item Revision → BOM View | 1:N | 修订→结构视图 | 结构随修订，而不是全局共享一套 [14] |
| R3 | BOM View → BOM View Revision | 1:N | 视图→视图版本 | 结构随修订演进；产品结构用 PSBOMViewRevision [14] |
| R4 | BOM View Revision → BOM Line/Occurrence | 1:N | 父结构→行 | 行承载用量、单位、生效、配置 [14][15] |
| R5 | BOM Line → 子 Item / 子 Item Revision | N:1 | 行→子件 | 先有子件再挂行；同一子件可被多行复用 [14] |
| R6 | BOM Line → Substitute/Alternate | 1:N | 行→替代 | 替代/备选是行级能力 [24] |
| R7 | BOM Line → Effectivity | 1:N | 行→生效 | 日期/序列/单元/变型；使用级生效 [5][9] |
| R8 | BOM View Revision ↔ Item Revision | N:1 | 结构→修订 | 通过 Structure Revisions 关系回链 [14] |
| R9 | Item Revision → Dataset | 1:N | 修订→文件 | CAD/图纸/文档以 Dataset 挂载 [13] |
| R10 | Item / Item Revision → Form | 1:N | 对象→属性表单 | ItemRevisionMaster 承载修订级属性（P2） [14][16] |
| R11 | Item Revision → Release Status | N:1 | 修订→状态 | 状态列表存储；常见 Prototype/Preproduction/Production/Obsolete [5][14] |
| R12 | Problem Report → Change Request | 1:N | 问题→请求 | CMII 闭环起点 [7] |
| R13 | Change Request → Change Notice | 1:N（通常 1:1） | 请求→授权 | 请求批准后转执行；可快速通道 [7][20] |
| R14 | Change Notice → 四类文件夹 | 1:N | 单→受影响数据 | problem / impacted / solution / reference [7] |
| R15 | Change Notice → Workflow/Task | 1:N | 单→审批/任务 | 审批、评审、执行任务 [6][20] |
| R16 | Change Notice → Item Revision | N:M | 单→改版对象 | solution items 是新修订 [7] |
| R17 | Change Notice → Effectivity | N:M | 单→生效 | 发布时决定新修订生效日期/单元 [7] |
| R18 | Item → Classification | N:M | 对象→分类 | 分类类/属性用于复用与检索 [11] |
| R19 | Item/Revision → Variant Condition | N:M | 对象→变型 | 条件/约束驱动配置求解 [15][23] |
| R20 | Item（EBOM）→ MBOM → BOP → BOE | N:M / 1:N | 工程→制造 | 跨域引用；accountability check 对齐 [12][31] |

### 3.3 四个容易误判的关系

1. **“一套 BOM 多修订” vs “一修订一套 BOM”**：Teamcenter 的结构是**挂在 Item Revision 下的 BOM View Revision**，不是 SAP 那种“同一物料多套 usage BOM 并行”。因此 Teamcenter 的 EBOM/MBOM 更多靠**不同对象域（Engineering BOM vs Manufacturing BOM）**区分，而不是同一个 BOM 头换一个 usage 值。[1][12][14]
2. **Item 改版 ≠ BOM 行改版**：Item Revision 是身份切片；BOM Line 是结构行。Usage BOM 2512 后，BOM Line（Part Usage）也可以有自己的修订与发布，这正是两者解耦的体现。[3]
3. **Effectivity 有两个落点**：修订级生效（revision effectivity）与使用级生效（occurrence effectivity）。官方建议同一产品不要混用，否则叠加后配置逻辑过于复杂。[5]
4. **Change Notice 不是“一张明细表”**：它通过**文件夹**把受影响数据分成 problem/impacted/solution/reference 四类，再由工作流推进；这与本项目“头+明细行”的单表结构是两种组织方式。[7]

---

## 4. 逐对象详解

### 4.1 Item（物品/件号）

- **定义**：Teamcenter 中最基本的业务对象，代表零件、装配、文档或任何受管数据；承载身份（件号、名称、类型）、属性、关系与附件。[8]
- **结构**：Item 本身不是“某一版设计”，而是**身份**；具体设计内容挂在 Item Revision 上。[8]
- **所有权**：可挂在 Folder 下，可被 Change Notice 引用；用户可见对象均派生自 WorkspaceObject。[13]
- **与项目对照**：对应本项目 `items`。区别是 Teamcenter 的 Item 是纯身份，本项目把 `revision` 放在 `item_structure` 头上（见 §8）。

### 4.2 Item Revision（修订）

- **定义**：Item 的一次时间切片，标记某一版本/迭代；有独立 revision ID，可用不同命名方案区分；保留 Item 的完整历史轨迹。[8]
- **产生方式**：Save As 新建修订；可携带 Change Notice，可选择“替换会话内全部组件为最新修订”。[8]
- **关系**：1:N 回指父 Item；1:N 拥有 BOM View、Dataset、Form、Release Status。[8][14]
- **语义**：任一时刻“当前修订”取决于 Revision Rule 与发布状态，而不是简单取最大 revision ID。[5][15]
- **与项目对照**：G4 已裁决不建独立修订表，用 `item_structure.revision` 字段表达（§14.2.1）。Teamcenter 证明“修订是一等对象”，但也证明其代价是更重的关系模型；对 G4 最小闭环而言，字段方案仍成立。

### 4.3 ItemRevisionMaster（修订主属性）

- **定义**：修订级属性的主表单容器，存放该修订的公共属性（P2，具体类名待官方文档确认）。[14][16]
- **意义**：Teamcenter 把“修订级属性”和“Item 级身份属性”分开，避免每次改版都复制一份身份数据。
- **与项目对照**：本项目把属性放在 `items` 与 `item_structure` 头上，无独立 master 表；P1 不建议为此拆表。

### 4.4 BOM View 与 BOM View Revision（结构视图）

- **BOM View**：Item Revision 下的结构视图；一个修订可有多视图（如设计视图、制造视图）。[14]
- **BOM View Revision**：BOM View 的某一版；产品结构场景使用 `PSBOMViewRevision`（表 `PPSBOMVIEWREVISION`）。[14]
- **Structure Revisions**：把 BOM View Revision 与 Item Revision 关联起来的关系（表 `PSTRUCTURE_REVISIONS`）。[14]
- **关键语义**：**结构是跟着修订走的**。这就是 Teamcenter “revision-centric BOM”的根。[14][15]
- **与项目对照**：本项目 `item_structure` 头 + `item_structure_line` 行，头用 `usage` 区分工程/生产，行用日期窗口表达有效；没有“结构视图版本”这一层。P1 不引入 BVR。

### 4.5 BOM Line / Occurrence（结构行）

- **定义**：父 BOM View Revision 下的一条使用关系（occurrence），指向子 Item/子修订；表 `PPSOCCURRENCE`。[14]
- **承载字段**：用量、单位、生效性、替代/备选、变型条件、位号等。[15][24]
- **使用级控制**：2512 Usage BOM 后，Part Usage 成为可独立修订、独立发布的对象，支持并发变更与使用级追溯。[3]
- **与项目对照**：对应 `item_structure_line`。本项目行上只有 `valid_from / valid_to`，无行级 status（§2.2 明确不加）；Teamcenter 的行级生效与使用级修订是更强的能力，属 P2 评估项。

### 4.6 Substitute / Alternate（替代件）

- **定义**：行级的替代件与备选件；Teamcenter 还区分 traceable（序列号/批次）、neutral、alternate、substitute 等件类型。[24]
- **作用**：同一结构行在不同供应/配置下可用不同件，支撑备件与服务。
- **与项目对照**：G4 §14.1 明确本期不做 AML/替代件/位号；Teamcenter 的存在不改变该取舍。

### 4.7 Dataset（数据集）与 Folder（文件夹）

- **Dataset**：文件容器，由 Dataset 类型决定文件组织（CAD、图纸、PDF 等）；对应物理文件（P2：`ImanFile`）。[13]
- **Folder**：组织容器，可嵌套；也是 Change Notice 内部分类受影响数据的载体。[7][13]
- **与项目对照**：本项目无文档域；G4 不做文档附件与文件夹模型，保持 BOM 专注。

### 4.8 Problem Report（问题报告）

- **定义**：CMII 闭环起点，记录“哪里错了、从何时开始、影响什么”。[7]
- **关系**：可关联 Item/Item Revision；可派生 Change Request。[7]
- **与项目对照**：G4 §14.4 明确不建模建议类请求；问题报告属于更上游的质量/问题域，P2 再评估与 `case` 的联动。

### 4.9 Change Request（ECR，变更请求）

- **定义**：回答“应该改什么、为什么改、影响什么”；由请求人 + 变更分析员维护。[7]
- **内容**：问题陈述、候选方案、风险/收益、受影响对象（EBOM 件、图纸、需求、文档）。[7][26]
- **与项目对照**：G4 只有可执行变更单，无独立 ECR；Teamcenter 的 ECR 是“许可思考”，Change Notice 是“授权执行”。两者分离的价值在于**先评审再授权**，G4 用 `draft/in_review/approved` 状态机部分替代。

### 4.10 Change Notice（ECN/ECO，变更通知/变更单）

- **定义**：已批准的变更授权与执行载体；列出 solution items（新修订的零件/装配/图纸）与实现任务。[7]
- **组织方式**：四类文件夹——problem items、impacted items、solution items、reference items。[7]
- **执行**：设计师在 NX 改件、更新装配/图纸、检入 Teamcenter 并关联到 Change Notice；随后发布并生效。[7]
- **ECO 命名**：多数企业把 ECO 映射为 Change Notice，不另建对象。[7]
- **与项目对照**：对应本项目 `engineering_change`（头）+ `engineering_change_line`（明细）。G4 的“一条明细=一条操作”比 Teamcenter 的文件夹更扁平，但覆盖同样的“改什么、改成什么”信息。

### 4.11 变更分级（Major / Standard / Minor）

- **定义**：实施层常见的三档分类，不是 Teamcenter 强制对象；通过表单/流程配置实现。[7]
- **作用**：决定是否新件号、影响分析范围、审批层级与生效策略。[7]
- **与项目对照**：G4 的 `change_type ∈ {new, revise, obsolete}` 是**动作类型**，不是**变更等级**；两者不要混用。若后续需要“重大/标准/轻微”，应新增独立字段（P2）。

### 4.12 Deviation Request（偏离请求）

- **定义**：允许“限时/限量按不同方式制造，但不改设计”的许可；与变更单是并列对象，不是变更。[7]
- **与项目对照**：G4 明确不做；若未来出现“临时替代/让步接收”，应作为独立对象评估，不要塞进 `engineering_change`。

### 4.13 Effectivity（生效性）

- **四类**：日期（date）、序列号（serial）、生产单元（unit）、变型（variant）。[5][9]
- **两个落点**：修订级生效（revision effectivity）与使用级生效（occurrence effectivity）；官方建议不要在同一产品混用。[5]
- **Usage BOM 增强**：2512 支持日期、单元、里程碑驱动的使用级生效，支撑历史配置重建与下游追溯。[3]
- **与项目对照**：本项目只有 `valid_from / valid_to` + `effective_date`，等价 Teamcenter 的“日期生效”子集；序列号/单元/变型生效属 P2。

### 4.14 Revision Rule（修订规则）

- **定义**：按上下文解析结构的规则；可按指定生效日期或组件发布状态配置结构。[5][15]
- **作用**：回答“在当前时间/状态/配置下，这棵 BOM 应该长什么样”；是配置管理的中枢。[5][15]
- **与项目对照**：G4 的展开逻辑是 `status='active'` + 日期窗口过滤，属于一种简化版 Revision Rule；没有“按发布状态/配置上下文”求解。P1 保持简化。

### 4.15 Variant / Product Configurator（变型与配置器）

- **定义**：用变型条件（variant condition）与约束（constraint）定义可选组件组合；Product Configurator 负责规则求解。[15][23]
- **能力**：Variant Matrix 支持多层结构、矩阵嵌套、替代件、重复结构告警、导出 Excel。[23]
- **与项目对照**：G4 §14 不做变型配置；Teamcenter 的 Variant 是本项目明确排除的旁支。

### 4.16 Classification（分类）

- **两代**：Basic Classification（基于 DIN 4000 构造）与 Advanced Classification（支持 ECLASS 标准，Active Workspace 体验）。[11]
- **结构**：分类层级（groups/classes/views）+ 类属性 + 属性值；用于复用、检索与标准化。[11]
- **与项目对照**：本项目无分类体系；G4 §14 不做，保持 BOM 最小闭环。

### 4.17 Manufacturing：MBOM / BOP / BOE

- **MBOM**：制造 BOM，表达“要制造什么”；可从 EBOM 派生并调整。[12][31]
- **BOP（Bill of Process）**：工艺/工序序列，表达“如何制造”；把 MBOM 中的零件/装配分配到工序。[12]
- **BOE（Bill of Equipment）**：设备/工装清单，供工序引用。[12]
- **协同**：用 accountability check 把工程变更传导到 BOP，保持工程与制造同步。[12]
- **与项目对照**：G4 只有 `usage=engineering/production` 两套结构，且 `work_definition` 不联动（§5.1）；MBOM/BOP 属明确不做。

### 4.18 Release Status（发布状态）

- **定义**：修订/对象的成熟度状态；常见 Prototype / Preproduction / Production / Obsolete；存储于 Release Status List（`PRELEASE_STATUS_LIST`）。[5][14]
- **作用**：Revision Rule 可按发布状态解析结构；发布动作通常由工作流驱动。[5][6]
- **与项目对照**：本项目用 `engineering_change.status` + `item_structure.status` 表达流程与有效，没有独立发布状态对象；语义可对齐，但表达能力更弱。

### 4.19 Teamcenter X（SaaS 交付）

- **定义**：Teamcenter 的云 SaaS 交付选项，预配置最佳实践、零基础设施、持续更新；由 Siemens 运营。[2][21][22]
- **套餐**：Essentials（核心 PDM + 机械 CAD 协作）→ Standard（结构化产品开发）→ Advanced（跨域工程）→ Premium（更广企业 PLM 与定制）。[27]
- **与项目对照**：Teamcenter X 说明“预配置流程 + 快速上线”是主流诉求；本项目作为轻量平台，可借鉴其“最小闭环 + 渐进扩展”的产品化思路，但不引入其对象复杂度。

---

## 5. 关键业务逻辑

### 5.1 修订与结构逻辑

1. **身份与版本分离**：Item 不变，设计变化产生新 Item Revision；修订有独立 revision ID，并回指父 Item。[8]
2. **结构随修订**：BOM View 挂在 Item Revision 下，BOM View Revision 是该修订的结构版本；产品结构使用 PSBOMViewRevision。[14]
3. **改版不是复制整棵结构**：Save As 可选择“替换会话内全部组件为最新修订”，也可只改局部；“仅变更范围生成新修订”是 BOM Markup 实践的价值之一。[5][8]
4. **“当前结构”由上下文决定**：同一修订在某个 Revision Rule + 发布状态下才解析为确定的 BOM，而不是天然唯一。[5][15]

### 5.2 Usage BOM（2512）：从装配级到使用级

- 传统：整棵结构由装配件的修订控制，装配件不升版，组件变更难以独立发布。
- Usage BOM：引入 Collaborative Parts 与 Part Usages；**每条零件使用拥有独立生命周期、修订与发布状态**，可独立变更、并发协作、使用级追溯。[3]
- 生效：使用级日期/单元/里程碑，支持历史配置重建与下游追溯。[3]
- 设计/制造解耦：Usage BOM 支持“设计 BOM 与制造 BOM 解耦”，让同一设计以不同使用视图进入下游。[3][30]
- 适用：高变型、频繁变更、分布式团队；传统 revision-centric 仍适用于稳定、串行改版的产品线。[3][4]

### 5.3 变更闭环（CMII）

```
Problem Report（问题）
   └─► Change Request（ECR：改什么/为什么/影响什么）
          └─► 评审/批准
                 └─► Change Notice（ECN/ECO：授权执行）
                        ├─► 设计执行（NX 改件/更新装配/图纸）
                        ├─► 关联 solution items（新修订）
                        ├─► 工作流审批/评审/任务
                        └─► 发布 + Effectivity
```

- 请求批准后，变更请求连同实施计划转给执行人；变更分析员可通过任务状态监控进度。[20]
- 支持“快速通道”：授权变更分析员可不经变更评审委员会直接批准请求。[20]
- ECO/ECN 的实质是**授权**：没有它，设计改动不应进入主线结构。[7]

### 5.4 四类受影响文件夹与影响分析

| 文件夹 | 含义 | 用途 |
|---|---|---|
| Problem items | 出问题的对象 | 定位根因与受影响起点 [7] |
| Impacted items | 受牵连的对象 | 影响分析结果，决定评审范围 [7][17] |
| Solution items | 新修订的件/装配/图纸 | 实际执行产物 [7] |
| Reference items | 参考信息 | 辅助决策，不直接改 [7] |

- 影响分析是“活的关系图”：where-used 反查父项装配、图纸/文档、下游 MBOM/BOP/作业指导，可按变型/市场过滤。[26]
- 2312 增强：可查看与某个变更相关的全部 impacted items，或只查看选定 problem items 相关的项；加入 impacted item 时自动更新关联视图；可显式标记“未受影响”以减少无关响应。[17]
- 2606 增强：影响分析支持视图切换、控制变更对 BOM 的影响标记，以及“回退 BOM 变更”批量操作。[29]

### 5.5 生效逻辑

| 维度 | 说明 | 证据 |
|---|---|---|
| 日期生效 | 指定起止日期 | [5][9] |
| 序列号生效 | 按序列号区间 | [9] |
| 生产单元生效 | 按生产单元/批次区间 | [9][3] |
| 变型生效 | 按选项/特性组合 | [9][3] |
| 修订级 vs 使用级 | 修订级作用于该修订全部使用；使用级可逐条使用设置 | [5] |
| 混用风险 | 官方不建议同一产品同时用修订级与使用级生效 | [5] |

- 实践：发布时即更新主线 BOM，并在发布后按 Effectivity 生效；不要把每次设计研究/备选方案都堆进主线结构，否则 Revision Rule 会失控。[5]

### 5.6 Revision Rule（配置求解）

- 规则可按“特定生效日期”或“组件发布状态”配置结构。[5][15]
- 作用：同一套 BOM 在不同时间/状态/配置下呈现不同有效结构；是“历史配置重建”和“按基线出图”的基础。[5]
- 与 Variant 的关系：Revision Rule 决定“哪个修订”，Variant Condition 决定“哪些可选件”，两者叠加才是完整配置。[15][23]

### 5.7 改版与变更绑定

- Save As 新建修订时可选“包含 Change Notice”，把修订与变更单绑定。[8]
- 可选择“替换会话内全部组件为最新修订”，保证新修订反映最新子件。[8]
- 可选择“复制非 master 组件”，用于临时分析而不污染主数据。[8]
- 意义：设计动作与变更记录在同一条链上，避免“改了但没记录”。

### 5.8 并行变更与合并

- 同一装配可同时存在多张未合并的变更；14.3 起可把带生效性的未合并变更合并到既有 Change Notice，并**自动调整生效性以避免重叠**。[18]
- 可并排查看“已发布变更”和“在制变更”，评审后再合并。[18]
- 这与 Fusion 的“版本冲突”处理目标一致，但 Teamcenter 更强调“按生效性合并”，而不是简单拒绝第二张单。

### 5.9 校验汇总

| # | 校验 | 触发点 | 后果 |
|---|---|---|---|
| V1 | 修订必须属于同一 Item | 新建修订 | 拒绝跨 Item 改版 |
| V2 | 结构必须挂在修订上 | 建 BOM View Revision | 无修订不能挂结构 |
| V3 | 变更执行前需授权 | Change Notice 批准 | 未授权改动不进主线 |
| V4 | Effectivity 不得重叠（合并时自动调整） | 合并变更 | 避免同一使用出现两个有效值 |
| V5 | 修订级与使用级生效不宜混用 | 配置设计 | 官方建议，非硬阻断 |
| V6 | solution items 必须是新修订 | 变更执行 | 变更产出可追溯 |
| V7 | 变型条件/约束需可求解 | 配置求解 | 无解或冲突需修正 |

---

## 6. 上下游端到端流程

### 6.1 全链路总览

```
需求/问题
  └─► Problem Report
        └─► Change Request（ECR）
              └─► 评审/批准
                    └─► Change Notice（ECN/ECO）
                          ├─► 设计：NX/Active Workspace 改件、建新修订
                          ├─► 结构：更新 BOM View Revision / BOM Line
                          ├─► 文档：更新 Dataset（图纸/规范）
                          ├─► 审批：Workflow / Task
                          └─► 发布：Release Status + Effectivity
                                ├─► 制造：MBOM → BOP → BOE
                                ├─► 采购/ERP：件号/修订/生效
                                ├─► 服务：备件/替代件/历史配置
                                └─► 质量：问题闭环验证
```

### 6.2 交接点表

| # | 交接点 | 上游对象 | 下游对象 | 交接内容 | 证据 |
|---|---|---|---|---|---|
| H1 | 问题→请求 | Problem Report | Change Request | 问题陈述、受影响项、候选方案 | [7] |
| H2 | 请求→授权 | Change Request | Change Notice | 批准的实施方案、solution items | [7][20] |
| H3 | 设计→结构 | Item Revision / Dataset | BOM View Revision / BOM Line | 新修订、更新装配关系 | [8][14] |
| H4 | 结构→发布 | BOM View Revision | Release Status + Effectivity | 发布状态、生效日期/单元 | [5][6] |
| H5 | 工程→制造 | EBOM / Item Revision | MBOM → BOP → BOE | 制造结构、工序、设备 | [12][31] |
| H6 | 工程→采购/ERP | Item Revision | ERP 物料/ BOM | 件号、修订、生效 | [1] |
| H7 | 工程→服务 | Item Revision / 替代件 | 服务 BOM/备件 | 历史配置、替代关系 | [24] |
| H8 | 变更→质量 | Change Notice | 质量验证 | 问题关闭证据 | [7][26] |

### 6.3 变更驱动的上下游

1. **影响分析先行**：Change Request 阶段即用 where-used 拉出受影响父项、文档、MBOM/BOP，形成 impacted items。[17][26]
2. **授权后执行**：Change Notice 批准后，设计师改件并关联 solution items；工作流推进评审/任务。[6][7]
3. **发布即生效**：Release Status 更新，Effectivity 决定何时/对哪些单元生效；主线 BOM 立即更新。[5]
4. **制造同步**：MBOM/BOP 通过 accountability check 接收工程变更，避免工程与制造脱节。[12]
5. **并行变更合并**：多张在制变更按 Effectivity 合并，自动避免重叠。[18]

### 6.4 EBOM → MBOM → BOP → BOE

- **EBOM**：工程设计结构，挂在 Item Revision 的 BOM View Revision 下。[14]
- **MBOM**：制造视角，可调整组件、增加工艺件/辅料；从 EBOM 派生。[12][31]
- **BOP**：工序序列，把 MBOM 零件/装配分配到工序；引用 BOE 设备/工装。[12]
- **闭环**：工程变更通过影响分析与 accountability check 传导至 BOP，保持同步。[12]

### 6.5 例外与回退

| 场景 | 处理 |
|---|---|
| 临时偏离设计 | 使用 Deviation Request，限时/限量，不改设计 [7] |
| 变更未批准就想改 | 不允许进入主线；可在 BOM Markup/隔离上下文中预演 [5] |
| 并行变更冲突 | 按 Effectivity 合并，自动调整避免重叠 [18] |
| 变更影响判断错误 | 可标记“未受影响”并更新 impacted 视图 [17] |
| 需要撤回 BOM 变更 | 2606 支持批量回退 BOM 变更 [29] |
| 设计研究/备选方案 | 用 BOM Markup 或 Change Isolation 隔离，不污染主线 [5] |

---

## 7. 状态机汇总

### 7.1 Item Revision / Release Status

```
Working ──► Prototype ──► Preproduction ──► Production ──► Obsolete
   │              │              │              │
   └──────────────┴──────────────┴──────────────┘
        具体状态集由 Release Status List 配置
```

- 状态是发布成熟度，不是变更流程状态；Revision Rule 可按发布状态解析结构。[5][15]
- 状态名可配置（如仅用 Released，或用 Prototype/Preproduction/Production 递进）。[5]

### 7.2 Problem Report → Change Request

```
Open ──► In Review ──► Approved ──► (转 Change Notice)
  │           │
  └───────────┴──► Rejected / Cancelled
```

- ECR 批准后才授权执行；快速通道允许变更分析员直接批准。[20]
- 未批准前不得处理 BOM/文档等变更对象（与 SAP ECR 门禁同理）。[20]

### 7.3 Change Notice（ECN/ECO）

```
Draft ──► In Review ──► Approved ──► Implementing ──► Released ──► Closed
   │           │             │              │
   └───────────┴─────────────┴──────────────┴──► Cancelled / Rejected
```

- 工作流承载评审、批准、任务与审计轨迹；完整记录谁在何时批准了什么。[6]
- 发布时更新 Release Status 与 Effectivity；solution items 进入主线。[5][7]
- 关闭以“问题验证/变更完成”为准，而非仅“流程走完”。[6]

### 7.4 Effectivity 生命周期

```
定义（日期/序列/单元/变型）──► 绑定（修订级或使用级）──► 求解（Revision Rule）──► 生效/失效
```

- Effectivity 本身不是“状态机”，而是时间/范围条件；由配置求解决定可见性。[5][9]

### 7.5 Usage BOM（2512）

```
Part Usage 创建 ──► 独立修订 ──► 独立发布 ──► 使用级生效
        │                │              │
        └────────────────┴──────────────┴──► 并入下游/制造视图
```

- 每条使用可独立走变更与发布，不再被装配件修订“绑死”。[3]

---

## 8. 与本项目对象模型的映射与差距

### 8.1 对象映射

| Teamcenter 对象 | 本项目落点 | 处理 | 说明 |
|---|---|---|---|
| Item | `items` | 复用 | 身份聚合根，语义一致 [8] |
| Item Revision | `item_structure.revision`（字段） | 复用字段 | 不建独立表；G4 §14.2.1 既有裁决不变 [8] |
| BOM View / BOM View Revision | `item_structure`（`usage` 区分工程/生产） | 复用 | 本项目用 usage 并行两套结构，非“修订下多视图” [14] |
| BOM Line / Occurrence | `item_structure_line` | 复用 | 行级用量/有效期已具备；无替代/位号 [14][15] |
| Structure Revisions 关系 | `item_structure.item_id` + `revision` | 复用 | 关系被简化为外键 + 字段 |
| ItemRevisionMaster | `items` / `item_structure` 头属性 | 复用 | 不拆主属性表 |
| Dataset / Folder | 无 | 不做 | 本项目无文档域 [13] |
| Problem Report | 无（`case` 为质量域） | 不做 | G4 §14.4；P2 可评估与 `case` 联动 [7] |
| Change Request（ECR） | 无独立对象 | 不做 | 用 `draft/in_review` 状态机部分替代 [7] |
| Change Notice（ECN/ECO） | `engineering_change` | 新增（已有设计） | 头 + 明细 + 状态机 [7] |
| 四类受影响文件夹 | `engineering_change_line.line_type` | 近似映射 | add/modify/remove 表达 solution 动作；无 problem/impacted/reference 分类 [7] |
| 变更分级 Major/Standard/Minor | 无 | 不做 | 与 `change_type` 不是同一概念 [7] |
| Deviation Request | 无 | 不做 | 属独立对象域 [7] |
| Effectivity（日期） | `valid_from / valid_to` + `effective_date` | 复用 | 仅日期子集 [5][9] |
| Effectivity（序列/单元/变型） | 无 | 不做 | P2 评估 |
| Revision Rule | `explode` 的 `status='active'` + 日期过滤 | 简化实现 | 无按发布状态/配置上下文求解 [5][15] |
| Release Status | `item_structure.status` + `engineering_change.status` | 近似映射 | 无独立成熟度状态对象 [5] |
| Variant / Product Configurator | 无 | 不做 | G4 §14 明确排除 [23] |
| Classification | 无 | 不做 | G4 §14 明确排除 [11] |
| MBOM / BOP / BOE | `work_definition` 不联动 | 不做 | G4 §5.1 明确工艺不联动 [12] |
| Teamcenter X | 无关 | — | 部署形态，不影响对象模型 [2] |

### 8.2 能力差距（按优先级）

| 优先级 | 能力 | 现状 | 建议 |
|---|---|---|---|
| **P0（已覆盖）** | 变更单头 + 明细 | `engineering_change` + `engineering_change_line` | 保持 |
| **P0（已覆盖）** | 变更状态机 | `draft/in_review/approved/applied/rejected/cancelled` | 保持 |
| **P0（已覆盖）** | 生效日 | `effective_date` 写入行 `valid_from` | 保持 |
| **P0（已覆盖）** | 差异应用 + 历史保留 | 关旧开新/失效，不物理删 | 保持 |
| **P0（已覆盖）** | 只读影响预览 | AC-G4-9 / §6.8 | 保持 |
| **P1（可选增强）** | 并发校验 | `target_revision` / `source_revision` 快照 | 已有，保持 |
| **P1（可选增强）** | 变更单分类 | `line_type` 已近似 solution 动作 | 可补 `note`/`match_key` 可读性 |
| **P2（不建议 P1 做）** | PR → CR → CN 三段分离 | 无 | 出现“先评审问题再授权”诉求时再评估 |
| **P2** | 变更分级（Major/Standard/Minor） | 无 | 需独立字段，不能复用 `change_type` |
| **P2** | Revision Rule / 发布状态求解 | 简化日期过滤 | 出现历史配置重建诉求时评估 |
| **P2** | 序列号/生产单元/变型生效 | 无 | 航空/汽车等高变型场景才需要 |
| **P2** | 使用级修订/发布 | 结构头级控制 | 多产品共用件频繁改版时评估 |
| **P2** | 并行变更按 Effectivity 合并 | 第二张 `approved` 单被拒 | 运营复杂后评估 |
| **P2** | 四类文件夹 | 扁平明细 | 评审范围管理复杂后评估 |
| **P3（不做）** | 分类/变型/MBOM/BOP/文档域 | 无 | G4 §14 已排除 |

### 8.3 语义对齐要点

1. **`change_type` ≠ 变更等级**：G4 的 `new/revise/obsolete` 是**动作类型**，对应 Teamcenter 的“新建/改版/停用”动作面；Teamcenter 的 Major/Standard/Minor 是**变更等级**，不要混为一谈。[7]
2. **`usage` ≈ EBOM/MBOM 的轻量表达**：`engineering/production` 双值与 Teamcenter 的工程/制造分层目标一致，但不等于完整 MBOM/BOP；本项目不承诺制造工艺建模。[1][12]
3. **`status` ≠ Release Status**：G4 的 `status` 是流程状态；Teamcenter 的 Release Status 是成熟度（Prototype/Preproduction/Production/Obsolete）。两者可共存，但语义不同。[5]
4. **`change_type=obsolete` ≠ 物料停产**：G4 §14.2.2 已明确只停用工程 BOM，不等于物料生命周期终止；Teamcenter 的 Obsolete 是 Release Status，语义更重。[5]
5. **`valid_from/valid_to` = 日期生效子集**：不支持序列/单元/变型；Teamcenter 的日期生效是四类之一，G4 只取最小子集。[5][9]
6. **`engineering_change_line` ≈ 扁平 solution 明细**：Teamcenter 用四类文件夹组织受影响数据，G4 用 `line_type` 表达动作；信息量足够支撑 apply，但少了 problem/impacted 的评审视图。[7]

---

## 9. Teamcenter vs Fusion vs SAP（对象模型视角）

| 维度 | Teamcenter | Fusion PLM | SAP PLM | 本项目 G4 |
|---|---|---|---|---|
| 身份 / 版本 | Item + Item Revision（一等对象）[8] | Item + Item Revision（按组织）[F] | Material Master + Revision Level（字段/序列）[S] | `items` + `item_structure.revision` 字段 |
| 结构归属 | BOM View Revision 挂在 Item Revision [14] | Structure 挂在 Item，按日期区间表现修订 [F] | BOM Header 按 Usage 并行多套 [S] | `item_structure` 头，`usage` 双值并行 |
| EBOM / MBOM 表达 | 不同对象域 + Usage BOM（2512）[3][12] | primary/alternate + 制造应用 [F] | BOM Usage（STLAN）并行 [S] | `usage=engineering/production` |
| 变更链 | PR → CR → CN（CMII）[7] | Change Request/Order/Deviation [F] | ECR → ECO → Complete → Release [S] | 单层 `engineering_change` + 状态机 |
| 变更组织 | 四类文件夹 [7] | Affected Object + Redline [F] | Change Number + Object Management Record [S] | 头 + 明细行（`line_type`） |
| 红 line | BOM Markup / Change Isolation [5] | Change Operation/Redline [F] | Change Number 时间切片 [S] | 差异实时计算，不落表 |
| 生效 | 日期/序列/单元/变型 + 修订级/使用级 [5][9] | 日期区间 + Effectivity [F] | 日期/参数 + Alternative Dates [S] | 日期窗口 + `effective_date` |
| 配置求解 | Revision Rule + Variant [5][15] | Item Grade / Rule Set [F] | Classification + Variant Configuration [S] | 简化 `status='active'` + 日期过滤 |
| 分类 | Basic/Advanced Classification [11] | Item Class 树 [F] | Class/Characteristic [S] | 不做 |
| 文档 | Dataset + Folder [13] | Document [F] | DIR + Document Version [S] | 不做 |
| 制造 | MBOM → BOP → BOE [12] | 制造/质量应用 [F] | Routing + BOM [S] | `work_definition` 不联动 |
| 交付 | 本地 + Teamcenter X SaaS [2] | SaaS（Fusion Cloud）[F] | 本地/S4 Cloud [S] | 自建轻量平台 |
| 最小闭环 | 变更单 + 工作流 + 生效 | 变更单 + 影响对象 + 生效 | 变更号 + 对象状态 + Release | 变更单 + 差异应用 + 生效日 |

> [F] = Fusion 报告结论；[S] = SAP 报告结论。

**三个关键差异**：

1. **结构锚点不同**：Teamcenter 锚在“修订”，SAP 锚在“物料 + usage”，Fusion 锚在“物料 + 日期区间”。本项目选择“物料 + usage + 日期窗口”，更接近 SAP/Fusion 的轻量组合，而不是 Teamcenter 的修订中心模型。
2. **变更组织不同**：Teamcenter 用文件夹分类受影响数据，Fusion 用 Affected Object + Redline，SAP 用 Change Number 对象管理记录。本项目用“头 + 明细行”，是最扁平的一种，适合最小闭环。
3. **配置能力差距最大**：Teamcenter 的 Revision Rule + Variant、SAP 的 Variant Configuration、Fusion 的 Rule Set 都是完整配置器；本项目只有日期过滤，明确不做变型配置。

---

## 10. 设计决策与风险

### 10.1 决策建议（不推翻 G4 v1.5）

| # | 决策 | 理由 | 与 Teamcenter 的关系 |
|---|---|---|---|
| D1 | 保持 `usage ∈ {engineering, production}`，不新增 `usage=project` | 双值已覆盖工程/生产差异；新增枚举无收益 | Teamcenter 用对象域而非 usage 值区分 EBOM/MBOM，说明 usage 值不是唯一表达方式 [12] |
| D2 | 不建 Item Revision 独立表 | 字段方案足够支撑最小闭环；独立修订会带来关系/规则复杂度 | Teamcenter 修订是一等对象，但代价是 BOM View/BVR/Structure Revisions 多层关系 [8][14] |
| D3 | 不引入 PR/CR 前置 | G4 §14.4 已裁决；状态机可承载评审 | Teamcenter 的 PR→CR→CN 适合大型组织，G4 可 P2 再评估 [7] |
| D4 | 不做 Revision Rule / 变型 / 序列单元生效 | 无真实诉求；日期过滤已满足 AC | Teamcenter 的 Revision Rule 是其配置管理核心，但超出 G4 范围 [5][15] |
| D5 | 不做四类文件夹，用 `line_type` 承载 | 扁平明细足以支撑 apply 与审计 | Teamcenter 的文件夹用于影响分析与评审范围管理 [7] |
| D6 | 不做并行变更按 Effectivity 合并 | G4 采用“第二张 approved 单被拒 + 调整重提”，更简单可控 | Teamcenter 14.3 的合并能力适合高频并行变更 [18] |
| D7 | 保留只读影响预览，不自动改工单 | AC-07 已隔离工单快照 | Teamcenter 影响分析可延伸到 MBOM/BOP，G4 只做 BOM 只读 [17][26] |

### 10.2 风险

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | 无并行变更合并，第二张单被拒 | 高频变更团队可能觉得不够灵活 | P2 评估“按生效日合并/重排” |
| R2 | 无发布成熟度状态 | 无法区分 Prototype/Preproduction/Production | P2 评估增加 `lifecycle_phase` 或复用 `status` 取值 |
| R3 | 无使用级修订 | 多产品共用件改版需整体升版 | P2 评估行级修订/发布 |
| R4 | 术语混淆（ECN/ECO/Change Notice；`change_type` vs 变更等级） | 文档与沟通歧义 | 在本报告与 G4 spec 明确术语表 |
| R5 | 证据限制：具体类名/表名为 P1/P2 | 对象名可能有版本差异 | 关键类名进入 §11 待验证；结论不依赖单一 P2 来源 |
| R6 | 无文档域（Dataset/Folder） | 变更单无法直接关联图纸/规范 | G4 明确不做；P2 评估轻量附件 |

---

## 11. 待验证清单

| # | 待验证项 | 当前证据 | 下一步 |
|---|---|---|---|
| V1 | `ItemRevisionMaster` 是否为标准业务对象，属性存储位置 | P2 数据库整理 [14] | 查官方 Data Model 文档或 BMIDE 对象树 |
| V2 | `PSBOMViewRevision`、`PPSBOMVIEWREVISION`、`PPSOCCURRENCE`、`PSTRUCTURE_REVISIONS` 的表名/字段 | P2 数据库整理 [14] | 官方数据库 schema 或实施顾问确认 |
| V3 | BOM View 与 Product Structure 是否同一对象的不同视图 | P1 培训材料 + P2 [14][16] | 官方文档确认对象层级 |
| V4 | Change Notice 的 OOTB 状态机与四类文件夹命名 | P2 实施文章 [7] | 官方模板/样板环境确认 |
| V5 | Revision Rule 的 OOTB 规则清单与命名 | P1 白皮书 [5][15] | 官方文档确认具体规则名 |
| V6 | Release Status 的 OOTB 状态集 | P1 博客 [5] + P2 表名 [14] | 官方文档确认 |
| V7 | Effectivity 在 Active Workspace 的字段名与存储方式 | P2 指南 [9] | 官方文档确认 |
| V8 | Teamcenter X 各套餐的功能/对象边界 | P1 官网 [27] | 官方套餐对比页确认 |
| V9 | 14.3 变更合并的具体约束（哪些变更可合并、如何调整生效性） | P1 官方博客 [18] | 官方发布说明确认 |
| V10 | 2606 影响分析增强与 BOM 回退的适用范围 | P1 官方博客 [29] | 官方发布说明确认 |
| V11 | Usage BOM（2512）的 Part Usage 对象名与关系 | P1 官方博客 [3][4] | 官方文档确认 |
| V12 | `ImanFile` 与 Dataset 的文件存储关系 | P2 数据模型文章 [13] | 官方文档确认 |

---

## 12. 来源

### P0 — Siemens 官方产品页 / 资料

| # | 标题 | URL |
|---|---|---|
| [1] | Teamcenter bill of materials management | https://plm.sw.siemens.com/en-US/teamcenter/solutions/bom-bill-of-materials-management/ |
| [2] | Teamcenter X cloud PLM software | https://plm.sw.siemens.com/en-US/teamcenter/teamcenter-x-cloud-plm/ |
| [12] | Teamcenter manufacturing process planning | https://plm.sw.siemens.com/en-US/teamcenter/solutions/manufacturing-process-planning-data-management/ |
| [21] | Teamcenter X fact sheet (PDF) | https://www.plm.automation.siemens.com/media/global/pl/Siemens%20SW%20Teamcenter%20X%20Fact%20Sheet_tcm83-94092.pdf |
| [24] | Teamcenter BOM capability (PDF，含件类型/As-built) | https://www.plm.automation.siemens.com/en_us/Images/15555_tcm1023-81029.pdf |
| [25] | Teamcenter for bill of materials management (PDF) | https://www.plm.automation.siemens.com/it_it/Images/13426_tcm71-59223.pdf |
| [27] | Teamcenter X 套餐和定价 | https://www.siemens.com/zh-cn/products/teamcenter/teamcenter-x-cloud-plm/teamcenter-x-plans-and-pricing/ |

### P1 — Siemens 官方博客 / 白皮书 / 培训

| # | 标题 | URL |
|---|---|---|
| [3] | BOM usage: a new methodology for managing product definition（2512） | https://blogs.sw.siemens.com/teamcenter/usage-bom-downstream-collaboration/ |
| [4] | Assembly BOM vs. Usage BOM? | https://blogs.sw.siemens.com/teamcenter/assembly-bom-vs-usage-bom/ |
| [5] | Release and Configuration Management Best Practices | https://blogs.sw.siemens.com/teamcenter/release-and-configuration-management-best-practices/ |
| [6] | Engineering Change Workflow in Teamcenter X | https://blogs.sw.siemens.com/teamcenter/engineering-change-workflow/ |
| [8] | NX Tips and Tricks: Revising a Design（Item vs Revision） | https://blogs.sw.siemens.com/designcenter/nx-tips-and-tricks-revising-designs/ |
| [11] | Teamcenter data classification: ECLASS standard | https://blogs.sw.siemens.com/teamcenter/data-classification-teamcenter/ |
| [15] | Teamcenter Operational Best Practices v2.1 (PDF) | https://support.industrysoftware.automation.siemens.com/docs/teamcenter/Tc_Operational_Best_Practices_v2.1.pdf |
| [16] | Siemens Xcelerator Academy: Data Model Administration | https://training.plm.automation.siemens.com/ilt/iltdescription.cfm?pID=TR25450_______TC___12.2___6200 |
| [17] | What's new in Teamcenter 2312（变更影响分析） | https://blogs.sw.siemens.com/teamcenter/whats-new-in-teamcenter-2312/ |
| [18] | What's new in Teamcenter 14.3（按生效性合并 BOM 变更） | https://blogs.sw.siemens.com/teamcenter/whats-new-in-teamcenter-14-3/ |
| [19] | Simplifying the engineering change process with PDM for SMB | https://blogs.sw.siemens.com/teamcenter/simplifying-the-engineering-change-process-with-pdm-for-small-to-medium-businesses/ |
| [20] | Teamcenter Change Management fact sheet (PDF) | https://media.plm.automation.siemens.com/teamcenter/Teamcenter2008_Web_English/PublishFolder/collateral/EPM_ChangeMgt_FS.pdf |
| [22] | What is Teamcenter X? | https://blogs.sw.siemens.com/teamcenter/what-is-teamcenter-x/ |
| [23] | Keep Control of your Product Variant BOMs（Variant Matrix） | https://blogs.sw.siemens.com/teamcenter/keep-control-of-your-product-variant-boms/ |
| [29] | Introducing Teamcenter 2606（影响分析增强 / BOM 回退） | https://blogs.sw.siemens.com/teamcenter/teamcenter-2606/ |
| [30] | Decouple your design and EBOM | https://blogs.sw.siemens.com/teamcenter/decouple-your-design-and-ebom/ |
| [31] | Enable a verified manufacturing BOM (MBOM) | https://blogs.sw.siemens.com/teamcenter-manufacturing/2021/08/23/enable-a-verified-manufacturing-bill-of-materials-mbom/ |

### P2 — 第三方实施文章 / 数据库整理（交叉印证，不单独支撑定位结论）

| # | 标题 | URL |
|---|---|---|
| [7] | Engineering Change Process in Teamcenter: ECR to ECO（2026） | https://inteliscience.net/engineering-change-process/ |
| [9] | Effectivity in Teamcenter（Complete Guide） | https://plmiseverything.com/blog/effectivity-in-teamcenter |
| [10] | Why BOM Drives Everything in Teamcenter | https://plmiseverything.com/blog/bom-fundamentals-teamcenter |
| [13] | Teamcenter Data Model（POM / Business Object / GRM） | https://teamcenterplm.blogspot.com/2013/04/teamcenter-data-model.html |
| [14] | TC 数据库相关整理（PITEM / PPSBOMVIEWREVISION 等表名） | https://blog.csdn.net/a974986042/article/details/102677959 |
| [26] | Change management 101（ECR/ECO 与影响分析） | https://www.connectedmanufacturing.com/knowledge-topics/change-management-101 |

> 说明：本报告结论对 P0/P1 依赖较强；P2 仅用于对象名、表名与实施细节的交叉印证。凡单一 P2 支撑的具体字段，均已并入 §11 待验证清单。