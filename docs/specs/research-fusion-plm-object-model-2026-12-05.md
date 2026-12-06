# Oracle Fusion Cloud PLM 对象模型深化研究

> 版本 v1.0 · 2026-12-05 · 性质：对标研究（只读，不含代码改动）
> 证据来源：Oracle Fusion Cloud SCM《Using Product Development》26B、Product Master Data Management 26C、Implementing/Using Innovation Management、Quality Management 26B，以及 25C–26D 版本说明与集成手册
> 关联：`research-fusion-plm-2026-12-05.md`（模块级）、`research-fusion-quality-2026-11-21.md`（质量段）、`research-fusion-integration-2026-11-15.md`（集成段）
> 结论先行：Fusion PLM 的对象模型是**四条主干 + 两个旁支**——主干为「主数据（Item Class → Item → Revision）→ 结构（Structure → Component → Substitute/位号）→ 变更（Change Type → Change Order → Affected Object → Redline）→ 生命周期（Phase + Effectivity）」，旁支为「文档/制造商（Document、Manufacturer Part、AML）」与「质量/创新（Quality Issue/Action、Idea/Concept/Requirement）」。所有业务规则最终都收敛到三件事：**哪个修订在什么日期生效、哪些对象被哪张变更单改、改到什么程度算一次红 line**。

---

## 0. 结论摘要

1. **对象分层清晰**：主数据层（Item Class、Item、Item Revision、Item Organization）、结构层（Structure、Component、Substitute、Reference Designator）、变更层（Change Type、Change Order/Request、Affected Object、Change Operation/Redline、Workflow/Task）、协同层（Manufacturer、Manufacturer Part、AML、Supplier Portal）、质量层（Quality Issue/Action、Problem Report/Corrective Action）、创新层（Idea、Requirement、Concept、Proposal）。[cite:3][cite:19][cite:27]
2. **Item 是聚合根，Revision 是组织内的时间切片**：创建 Item 自动生成默认修订；修订按组织独立，同一 Item 在 A 组织可以有 10 个修订、在 B 组织只有 5 个；新修订的生效日即前一修订的结束日，任一时刻只有一个修订生效。[cite:20]
3. **结构不按修订存储，而是“按日期区间表现得像修订专属”**：官方明确 item structures aren't revision specific；当结构组件的起止日期与 Item 修订的起止日期对齐时，结构才表现得像“修订生效结构”。这是最容易误建模的一点。[cite:20]
4. **结构只有 standard / model / option class / planning 四类**，由 Item 的结构类型属性决定；primary 结构用于成本卷算、建工单、累计提前期与计划；alternate 用于同一装配的制造变体，也可承载工程结构或工艺路线原型。[cite:22]
5. **AML 挂在 Item 上，不是挂在结构行上**：AML（Approved Manufacturers List）列出公司认可的制造商/供应商/厂商及其制造商件；制造商件可单独做数据安全，再分配给 Item；结构行只引用 Item，不直接持有制造商。[cite:18]
6. **变更类型决定能力边界**：7 种预置类型的能力矩阵（是否支持版本控制、审计报表、红 line）是硬编码的产品能力，不是配置项；选错类型等于选错整套规则。[cite:4]
7. **Change Order 的状态机是单向收敛的**：Draft → Open →（Interim Approval）→ Approval → Scheduled → Completed；审批通过自动进 Scheduled，全部受影响对象生效才进 Completed，Scheduled 之后不能降级或取消。[cite:15]
8. **变更的实质是四件套**：受影响对象（Affected Object）+ 红 line（Change Operation）+ 审批工作流 + 版本/生效日。BOM 修改只是受影响对象的一种，Item 属性、AML、附件、位号同样可被变更。[cite:5][cite:12]
9. **版本冲突是并行变更的必然产物**：同一 Item 可同时挂多张 CO；先完成的会“占位”，另一张进入冲突；Draft/Open 可自动或手工解决，Approval/Interim Approval 必须先降回 Open 才能解决；AML/描述/结构修改可结转，附件不结转。[cite:13]
10. **生命周期阶段变更必须走变更单**：Design → Preproduction/Prototype → Production → Obsolete；父项推进到 Preproduction/Production 会触发向下游的 hand-over，阶段不得倒挂。[cite:9]
11. **质量对象双轨**：供应链现场用 Quality Issue/Action（可派生 CAPA/8D/SCAR），研发设计用 Problem Report/Corrective Action（本身就是一种 change type），两者都能挂到 Item 与变更单，形成“议题→行动→变更→验证关闭”的闭环。[cite:25][cite:26]
12. **创新到商业化是一条对象接力**：Idea → Requirement（规格/需求业务对象）→ Concept/Proposal → Item/Structure → Change → Product Hub 发布 → ERP/制造/计划/采购/质量/供应商。Document 的 Relationships 页签可直接链接 concept、idea、proposal、quality action，说明这些对象在设计期是平级可关联的。[cite:19][cite:27]

---

## 1. 研究对象与边界

### 1.1 研究问题

本报告回答四个问题：

| # | 问题 | 对应章节 |
|---|---|---|
| Q1 | Fusion PLM 有哪些对象？如何分层？ | §2 |
| Q2 | 对象之间是什么关系（基数、方向、约束）？ | §3、§4 |
| Q3 | 驱动这些对象的业务逻辑是什么（状态、版本、生效、校验）？ | §5、§7 |
| Q4 | 对象如何沿上下游流程交接（创意→设计→变更→发布→执行）？ | §6 |

### 1.2 边界与口径

- **产品范围**：Oracle Fusion Cloud Product Lifecycle Management（SaaS），重点为 Product Development + Product Hub + Innovation Management + Quality Management 四个应用域。[cite:1][cite:2]
- **不包含**：Agile PLM（on-prem，2027-12 后终止 premier support）的等价对象映射；本项目代码实现。[cite:39]
- **版本口径**：对象与规则以 26B/26C 文档为准；个别规则标注其引入版本（如 20D 版本计算、23A 取消自动完成、23D AML 红 line 修复）。[cite:10][cite:11][cite:12]
- **证据分级**：P0 = Oracle 官方文档/产品页；本报告结论均来自 P0，未使用二手推断；未取证项进入 §10 待验证清单。
- **术语约定**：文中 “Item” 指产品/物料主数据对象；“Structure” 等同 BOM；“Revision” 指 Item 修订；“Effectivity” 指生效日期区间；“CO” 指 Change Order。

### 1.3 与其他报告的分工

| 报告 | 关注点 | 与本报告关系 |
|---|---|---|
| `research-fusion-plm-2026-12-05.md` | 模块全景、能力对比、演进建议 | 本报告下沉到对象/关系/规则/流程 |
| `research-fusion-quality-2026-11-21.md` | 检验管理 + 质量议题行动 | 本报告只引用其对象关系结论 |
| `research-fusion-integration-2026-11-15.md` | 集成架构、Playbook | 本报告只在 §6 引用交接点 |

---

## 2. 对象总览与分层

### 2.1 六层对象清单

| 层 | 对象 | 作用 | 归属应用域 |
|---|---|---|---|
| 主数据层 | Item Class | 类别树：属性、生命周期阶段、数据安全、创建许可的继承源头 | Product Development [cite:17] |
| 主数据层 | Item | 产品/物料聚合根；承载属性、AML、质量、关系 | Product Development [cite:3] |
| 主数据层 | Item Revision | 组织内的版本时间切片，带生效日 | Product Development [cite:20] |
| 主数据层 | Item Organization | Item 的定义组织与引用组织；区分 item org 与 inventory org | Product Development / PIM [cite:16] |
| 主数据层 | Item Template | 建 Item/文档时套用的属性模板 | PIM [cite:19] |
| 主数据层 | Document | 文档类对象，可做结构父项/组件，可挂变更 | PIM [cite:19] |
| 结构层 | Structure（Header） | 结构头：类型（standard/model/option class/planning）、primary/alternate、生效日期 | Product Development [cite:22] |
| 结构层 | Structure Component | 结构行：子件 Item/Document、用量、单位、起止日期、操作类型 | Product Development [cite:21] |
| 结构层 | Substitute Component | 替代件：某结构行的可用替代 | Product Development [cite:21] |
| 结构层 | Reference Designator | 位号：装配位置的标识，可按区间 | Product Development [cite:7] |
| 结构层 | Delete Group | 删除组：已保存结构的删除必须整组标记 | Product Development [cite:19] |
| 协同层 | Manufacturer | 制造商/供应商/厂商主数据 | Product Development [cite:18] |
| 协同层 | Manufacturer Part | 制造商件，独立数据安全，可分配至 Item | Product Development [cite:18] |
| 协同层 | AML | Item 上的认可制造商清单（AML 页签） | Product Development [cite:18] |
| 变更层 | Change Type | 变更类型：决定是否支持版本控制/审计/红 line | Product Development [cite:4] |
| 变更层 | Change Order | 变更单：承载受影响对象、红 line、工作流、生效日 | Product Development [cite:4] |
| 变更层 | Change Request / Deviation | 变更请求/偏离请求：无红 line、无版本控制 | Product Development [cite:4] |
| 变更层 | Affected Object | 受影响对象：被改的 Item/结构/AML/附件/位号 | Product Development [cite:5] |
| 变更层 | Change Operation / Redline | 变更操作：逐条记录改了什么 | Product Development [cite:5][cite:12] |
| 变更层 | Workflow / Participant / Task | 审批路由、参与者、任务 | Product Development [cite:15] |
| 质量层 | Quality Issue / Quality Action | 质量议题与行动（CAPA/8D/SCAR） | Quality Management [cite:26] |
| 质量层 | Problem Report / Corrective Action | 研发视角的问题报告与纠正措施（也是 change type） | Product Development / Quality [cite:4][cite:25] |
| 创新层 | Idea | 创意 | Innovation Management [cite:27] |
| 创新层 | Requirement / Requirement Specification | 需求业务对象与需求规格 | Innovation Management [cite:27] |
| 创新层 | Concept / Proposal | 概念与方案 | Innovation Management [cite:27] |
| 流程层 | New Item Request (NIR) | 新 Item 申请：Open→Definition→Approval→Scheduled→Completed | Product Development [cite:23] |

### 2.2 两条产品线的对象归属

| 维度 | Product Development | Product Hub |
|---|---|---|
| 核心对象 | Item（master organization）、Document、Structure、Change | Site Item、商业化属性、发布 |
| 变更对象 | ECO、Change Order without Revision Control、Change Request、Deviation、Problem Report、Corrective Action | Commercialization Change Order（在 PIM 创建，Product Development 只读）[cite:4] |
| 生命周期 | Design/Preproduction/Production/Obsolete | 商业化阶段与发布状态 |
| 与下游关系 | 定义“设计成什么” | 定义“在哪个站点卖/用什么发布” |

> 关键判断：**不要把 Product Hub 的 site item 与 Product Development 的 master item 混成一张表**。二者是“同一产品的两种视图”，共享标识但生命周期与变更能力不同。[cite:2][cite:4]

---

## 3. 对象关系模型

### 3.1 关系主干（文本图）

```
Item Class (树, 1:N 自关联)
   │ 1:N (所有 Item 必须属于某个 Item Class)
   ▼
Item ──1:N──► Item Revision（按组织独立，生效日区间不重叠）
 │                │
 │                └──(结构起止日期对齐时可视为修订生效结构)
 │
 ├──1:N──► Structure（primary / alternate，按结构类型）
 │            │ 1:N
 │            ├──► Structure Component ──N:M──► Item / Document
 │            │        │ 1:N
 │            │        ├──► Substitute Component
 │            │        └──► Reference Designator
 │            └──(可选) Delete Group
 │
 ├──1:N──► AML 行 ──N:M──► Manufacturer Part ──N:1──► Manufacturer
 │
 ├──1:N──► Quality Issue / Problem Report
 │            │ 1:N
 │            └──► Quality Action / Corrective Action ──N:M──► Change Order
 │
 └──N:M──► Document（Relationships 链接：document/item/CO/CR/PR/CA/concept/idea/proposal/quality action）

Change Type ──1:N──► Change Order
Change Order ──1:N──► Affected Object ──1:N──► Change Operation / Redline
Change Order ──1:N──► Workflow ──1:N──► Participant / Task
Change Order ──N:M──► Item（受影响对象）/ Structure / AML / Document / Reference Designator
```

### 3.2 关系表（基数、方向、约束）

| # | 关系 | 基数 | 方向 | 关键约束 |
|---|---|---|---|---|
| R1 | Item Class → Item Class | 1:N（树） | 父→子 | 子类继承父类属性、生命周期阶段、数据安全；建议深度 ≤15 层、总数 ≤1000 [cite:17] |
| R2 | Item Class → Item | 1:N | 类→实例 | 所有 Item 必须落在某个 Item Class；`Item Creation Allowed=No` 可禁止建 Item（子类可重开）[cite:17] |
| R3 | Item → Item Revision | 1:N | Item→修订 | 修订按组织独立；生效日不重叠；任一时刻仅一个生效 [cite:20] |
| R4 | Item → Structure | 1:N | Item→结构 | 结构属于创建它的组织；跨组织需复制或引用为 common [cite:21] |
| R5 | Structure → Structure Component | 1:N | 头→行 | 必须先建 primary 结构才能加组件 [cite:19] |
| R6 | Structure Component → Item/Document | N:M | 行→子件 | Item 与 Document 可混在同一结构，无数量上下限 [cite:3] |
| R7 | Structure Component → Substitute | 1:N | 行→替代 | 每行可多个替代件 [cite:21] |
| R8 | Structure Component → Reference Designator | 1:N | 行→位号 | 每行可多个位号，支持区间表示 [cite:7] |
| R9 | Item → AML 行 | 1:N | Item→AML | AML 挂在 Item 页签，不在结构行 [cite:18] |
| R10 | AML 行 → Manufacturer Part | N:M | 行→制造商件 | 同一制造商件可分配给多个 Item [cite:18] |
| R11 | Manufacturer Part → Manufacturer | N:1 | 件→制造商 | 制造商/供应商/厂商统一建模 [cite:18] |
| R12 | Change Type → Change Order | 1:N | 类型→单 | 类型能力（版本/审计/红 line）硬编码 [cite:4] |
| R13 | Change Order → Affected Object | 1:N | 单→对象 | 受影响对象可为 Item、Structure、AML、附件、位号 [cite:5] |
| R14 | Affected Object → Change Operation | 1:N | 对象→操作 | 操作记录 Modifications / Additions / Withdrawals [cite:5] |
| R15 | Change Order → Workflow | 1:N | 单→审批流 | 可多条审批流（Interim Approval 支持多流）[cite:15] |
| R16 | Change Order ↔ Item | N:M | 多对多 | 同一 Item 可挂多张 CO，产生版本冲突 [cite:13] |
| R17 | Item → Quality Issue | 1:N | Item→议题 | Item 的 Quality 页签显示质量数据 [cite:25] |
| R18 | Quality Issue → Quality Action | 1:N | 议题→行动 | 派生行动继承附件与受影响对象 [cite:26] |
| R19 | Quality Action ↔ Change Order | N:M | 行动→变更 | 行动可挂变更单跟踪落地 [cite:26] |
| R20 | Document ↔ 对象 | N:M | 文档→任意 | Relationships 可链 document/item/CO/CR/PR/CA/concept/idea/proposal/quality action [cite:19] |
| R21 | Idea/Requirement → Concept/Proposal | 1:N | 创新→概念 | 需求、概念、方案设计为协同工作 [cite:27] |
| R22 | Concept/Proposal → Item | N:M | 概念→Item | 商业化阶段转为 Item/结构 [cite:27] |

### 3.3 三个容易误判的关系

| 误判 | 事实 | 影响 |
|---|---|---|
| “结构是按 Revision 存储的” | 结构不按修订存储；只有结构组件起止日期与修订起止日期对齐时才“表现得像”修订生效结构 [cite:20] | 若系统按 revision_id 外键建结构，会与 Fusion 语义偏离，需用日期区间对齐 |
| “AML 挂在 BOM 行上” | AML 挂在 Item 上；结构行只引用 Item [cite:18] | 同一子件在不同父项下共用同一 AML，不能按父项定制 |
| “Change Request 也能改 BOM” | Change Request/Deviation 无红 line、无版本控制 [cite:4] | 请求只表达“建议”，落地必须转成 CO |

---

## 4. 逐对象详解

### 4.1 Item Class（类别）

| 维度 | 说明 |
|---|---|
| 本质 | 类别树节点，不是标签；所有 Item 必须归属一个类 |
| 继承内容 | 属性（含弹性域）、生命周期阶段集合、数据安全（Public/Private） |
| 创建许可 | `Item Creation Allowed=No` 禁止在该类及子类建 Item；子类可重新打开 |
| API 名 | 必须指定 API name；类名需避开 Item、ItemCategory、ItemRevision、ItemSupplier、RevisedItemLineApproval、ChangeObjectApproval、Evidence、Certificate 等保留字 |
| 规模建议 | 类总数 ≤1000；层级深度 ≤15；含 BPM 审批规则的类建议 ≤300 |
| 版本化 | Product Development **不支持 Item Class 版本化** |
| 安全继承 | 私有类的子类必须私有；公开类可有私有/公开子类；权限沿类继承 |
| NIR 配置 | 定义步骤可按类配置必填项与定义工作流 |

> 设计含义：Item Class 同时承担“分类 + 元数据模板 + 权限边界 + 流程配置”四种职责，是所有 Item 行为的源头。[cite:17]

### 4.2 Item（产品/物料）

| 维度 | 说明 |
|---|---|
| 类型 | 工程件、采购件、制造件、文档类等；Document 是特殊 Item（document class）[cite:19] |
| 关键页签 | Attributes / Attachments / Structures / AML / Quality / Relationships / Changes / Where Used / History [cite:3][cite:14] |
| 属性层级 | Item 主属性 + 修订级属性 + 组织级属性 + 弹性域（可扩展）[cite:20] |
| 版本 | 创建时自动生成默认修订；改形态/配合/功能（form, fit, function）通常自动升版 [cite:20] |
| 生命周期 | Design / Preproduction（或 Prototype）/ Production / Obsolete；阶段变更必须走变更单 [cite:9] |
| 安全 | Item Class 安全 + 组/个人 + 组织三重过滤 [cite:16] |
| 关系 | 可链接文档、变更、问题报告、纠正措施、概念、创意、方案、质量行动 [cite:19] |

### 4.3 Item Revision（修订）

| 维度 | 说明 |
|---|---|
| 生成 | 建 Item 自动生成默认修订；也可手工 Manage Revisions 或由 CO 创建 [cite:20] |
| 组织性 | 修订按组织独立，同一 Item 在不同组织可有不同数量修订 [cite:20] |
| 生效日 | 新修订必须指定生效日；新修订生效日即旧修订结束日；任一时刻仅一个生效；不得设过去日期 [cite:20] |
| 修订级属性 | 不同修订可有不同值；使用修订级属性必须先建新修订 [cite:20] |
| 与结构 | 结构不按修订存储；日期区间对齐时表现为修订生效结构 [cite:20] |
| 与变更 | 可在 CO 上下文中创建修订，CO 实施时生效 [cite:20] |
| 编码 | 支持字母数字（0-9、A-Z、a-z）与小数点；首个修订可在库存组织参数中设定 [cite:20] |
| 手工限制 | 若 Item 已有通过 CO 创建的过去/未来修订，则不能手工建修订 [cite:20] |

### 4.4 Item Organization（组织）

| 维度 | item organization | inventory organization |
|---|---|---|
| 业务单元/法人 | 不依赖 | 必须依赖 |
| 库存/财务事务 | 不支持 | 支持 |
| 用途 | 仅定义 Item 与属性 | 执行库存、采购、制造、财务 |
| 改造 | 管理员可将 item org 改为 inventory org | — |

补充规则：

- 第一个组织应为 master organization；子组织需填 master 名称。[cite:16]
- **Item Definition Organization** 存属性；**Reference Organization** 收集属性（属性可见但归属定义组织）。[cite:16]
- Item 安全 = Item Class + 组/个人 + 组织；三者叠加过滤。[cite:16]

### 4.5 Document（文档）

| 维度 | 说明 |
|---|---|
| 创建 | Product Management Search → Create Document；选 document class、基本属性、Item Template [cite:19] |
| 前置配置 | 开启 Enable Document Management；配置 root document class；开启 Redwood View Document profile [cite:19] |
| 页签 | Attributes / Attachments / Structures / Categories / Relationships [cite:19] |
| 结构能力 | 可做结构父项与组件；必须先建 primary 结构；可复制、可从 common 引用、可建 alternate；支持结构头弹性域与附件 [cite:19] |
| 删除 | 已保存结构不能直删，必须 Add to Delete Group [cite:19] |
| 变更 | 可分配到 CO、CR、Problem Report、Corrective Action [cite:19] |
| 关系 | 可链接文档、Item、CO、CR、问题报告、纠正措施、概念、创意、方案、质量行动 [cite:19] |
| 分类 | Categories 仅支持 Product lines [cite:19] |

### 4.6 Manufacturer / Manufacturer Part / AML（制造商协同）

| 对象 | 关键点 |
|---|---|
| Manufacturer | 制造商、供应商、厂商统一建模；在 Product Development 创建 [cite:18] |
| Manufacturer Part | 制造商件；可单独做数据安全；可分配给多个 Item [cite:18] |
| AML | Item 上的 AML 页签，列出认可制造商与制造商件；用于采购寻源 [cite:18] |
| 与结构 | AML 不挂结构行；结构行只引用 Item [cite:18] |
| 与变更 | AML 修改可被 CO 红 line（ECO 与无版本控制 CO 均支持）[cite:12] |

### 4.7 Structure（结构头）

| 维度 | 说明 |
|---|---|
| 类型 | standard / model / option class / planning，由 Item 的结构类型属性决定 [cite:22] |
| primary | 默认结构；用于成本卷算、建工单、累计提前期、物料计划；model/option class 用于订单管理列可选配置 [cite:22] |
| alternate | 同一基本装配的其他组件清单；用于制造变体；也可定义工程结构或工艺路线原型 [cite:22] |
| common | 被引用的共享结构，共享组件层级、替代件与位号；目标结构沿用源结构生效期 [cite:21][cite:22] |
| 组织性 | 结构只在创建组织存在；跨组织需复制或引用为 common [cite:21] |
| 创建方式 | Create / Create from Copy / Create from Common [cite:21] |
| 生效 | 结构头与行均带日期；与修订日期对齐时表现为修订生效结构 [cite:20] |
| 变更上下文 | 单层结构可编辑（唯一可编辑视图）；多层/层级视图只读 [cite:7] |

### 4.8 Structure Component（结构行）

| 维度 | 说明 |
|---|---|
| 字段 | 子件 Item/Document、用量、单位、起止日期、操作类型、位号、替代件、弹性域 [cite:21] |
| 操作 | 增（Add）、改（Modify）、删（Withdraw/Delete）[cite:5] |
| 位号 | 一行多个位号，支持区间（range indicator）与位号页签 [cite:7] |
| 替代件 | 一行多个替代件；可按替代件反查结构行 [cite:7] |
| 删除 | 已保存结构不能直删结构；组件删除受“已发布/挂待定变更/取消变更中”等约束限制 [cite:8] |
| 硬约束 | 子件 Obsolete 时父项不能恢复；已批准装配在 Preproduction/Production 不能加 Draft 组件；组件阶段不得低于父项；禁止父子倒置；商业 Item 不能加入 ECO；父项 Active 时子件不能 Obsolete [cite:8] |

### 4.9 Change Type（变更类型）

7 种预置类型及其能力矩阵：

| Change Type | 用途 | 版本控制 | 审计报表 | 红 line |
|---|---|---|---|---|
| Engineering Change Order (ECO) | 设计阶段重大变更 | ✅ | ✅ | ✅（Item 明细、EFF、结构、AML、附件） |
| Change Order without Revision Control | 不需版本控制的小变更（如换同规格制造商件） | ❌ | ✅ | ✅（AML、EFF、Item 明细） |
| Change Request | 对已发布 Item 提改进建议（如供应商提议） | ❌ | ❌ | ❌ |
| Deviation Change Request | 限期偏离流程/规格（如临时用替代件） | ❌ | ❌ | ❌ |
| Commercialization Change Order | 商业化阶段；PIM 创建，Product Development 只读 | ✅ | ❌ | ✅ |
| Problem Report | 质量议题（缺陷、不足、显著偏差），仅 Quality Management | ❌ | ❌ | ❌ |
| Corrective Action | 质量行动（消除并预防），仅 Quality Management；8D 继承自该类型 | ❌ | ❌ | ❌ |

> 关键：至少需一个变更类型才能用变更单；类型若被“有工作流进行中”的变更单引用则不能停用；8D 不出现在下拉列表，因为它是继承类型。[cite:4]

### 4.10 Change Order（变更单）

| 维度 | 说明 |
|---|---|
| 状态 | Draft → Open →（Interim Approval）→ Approval → Scheduled → Completed [cite:15] |
| Draft | 不可配置的首状态；可自由修改，不进工作流 [cite:15] |
| Open | 可加 Item、改属性、选优先级原因、写描述、加附件；可同时存在多张 Open [cite:15] |
| Interim Approval | 可选；支持多条审批流 [cite:15] |
| Approval | 审批人按用户定义、规则或 BPM Web Service 路由；可多人 [cite:15] |
| Scheduled | 审批通过后自动进入；**不可降级、不可取消**；等待所有受影响对象生效 [cite:15] |
| Completed | 全部受影响对象生效后自动完成；不可重开/取消 [cite:15] |
| 取消 | 23A 起 `Autocomplete on Cancel` 默认开启 [cite:15] |
| 生效日 | 审批即生效或未来生效；同一对象多张 CO 的修订必须用不同生效日；修改版生效日须落在既有生效日之间；可选用 Supply Planning 的 use-up date [cite:10] |

### 4.11 Affected Object 与 Change Operation / Redline

| 对象 | 记录内容 | 操作类型 |
|---|---|---|
| Item | 一般属性、EFF 属性、附件 | Modifications [cite:5] |
| AML | 认可制造商/制造商件变更 | Modifications [cite:5] |
| Structure | 组件增删改、结构属性 | Modifications + Withdrawals [cite:5] |
| Attachment | 附件增删改 | Modifications [cite:5] |
| Reference Designator | 位号增删改 | Additions + Withdrawals + Modifications [cite:5] |

红 line 计数口径：

- 单个 Item 属性修改 = 1 条 red line。[cite:12]
- 结构增/删 = 1 条；结构属性修改每条算 1 条。[cite:12]
- EFF 红 line 在 Additional Information 页签；未 red line 的 EFF 属性不执行校验。[cite:12]
- 可导入并合并 red line（Draft/Open 状态；支持 ECO 与无版本控制 CO）；合并项含 Item 一般信息、结构组件、位号、替代件、AML。[cite:12]
- 结构/AML 支持 Undo Redline；23D 起可运行 Upgrade Product Management Data 修复 AML 红 line。[cite:12]

视图：Redline Summary（受影响对象 + Change Operations）与 Manage Affected Objects 两个视图；有红 line 时显示红点；支持 Fill Up/Down/Selected、冻结列、Scheduling/Activation 报表。[cite:5]

### 4.12 Workflow / Participant / Task（审批）

| 维度 | 说明 |
|---|---|
| 路由方式 | 用户定义、规则驱动、BPM Web Service [cite:15] |
| 多流 | Interim Approval 支持多条审批流（如按领域并行）[cite:15] |
| 任务 | 参与者收到任务；可在变更单内跟踪状态 [cite:15] |
| 26A 变化 | Redwood 界面改进工作流体验 [cite:35] |

### 4.13 New Item Request（NIR）

| 状态 | 可做 | 约束 |
|---|---|---|
| Open | 添加 Item、附件 | 管理员可配置“必须回复请求评论才能流转” |
| Definition | 定义规格、结构、包装等 | 不能加新 Item、不能建新工作流；定义工作流按 Item Class 配置 |
| Approval | 审批 | 按规则或用户定义路由；批准后不可修改 |
| Scheduled | 自动进入 | 全部审批通过后自动 |
| Completed | 自动任务触发 | 定时任务完成后置 Completed |

并发规则（master / child 组织）：

- 可用 Commercialization CO 在 master NIR 进行中时充实 child Item，无需等待 NIR 完成。[cite:23]
- child Item 审批状态取决于“CO 完成”与“NIR 完成”的先后：先完成者决定状态；未完成时置 `Change Order in Progress`。[cite:23]
- 未批准的 child Item 不能通过导入加入 CO；未批准的 master Item 不能加入 CO。[cite:23]

### 4.14 Quality Issue / Quality Action

| 对象 | 关键点 |
|---|---|
| Quality Issue | 不符合/设计失效/问题报告；携带受影响对象（检验、收货、工单工序、资源、物料、库位）[cite:26] |
| Quality Action | CAPA-纠正/预防/供应商 SCAR/研发、失效分析-设计/制造、审计发现 [cite:26] |
| 派生关系 | 从议题派生行动时自动继承附件与受影响对象 [cite:26] |
| 与变更 | 行动可挂 CO，形成“议题→行动→变更→验证关闭”闭环 [cite:26] |
| 与 Item | Item 的 Quality 页签在有质量数据时显示蓝色图标 [cite:25] |
| 与供应商 | SCAR 可通过 Supplier Portal 下发 [cite:26] |

### 4.15 Problem Report / Corrective Action（研发侧）

| 维度 | 说明 |
|---|---|
| 创建入口 | Quality Management 概览页 Create(+)、Product Development Item Actions、PIM Item Actions [cite:25] |
| 本质 | 都是 change type；工作流按 change type 配置 [cite:4] |
| 差异 | Problem Report 是“从客户视角描述问题”；Corrective Action 是“消除并预防问题的行动” [cite:4] |
| 与质量议题 | Problem Report 是 Quality Issue 的一种；Corrective Action 是 Quality Action 的一种 [cite:26] |
| 供应商协同 | 两者都用于开启供应商问题识别与解决协同 [cite:4] |

### 4.16 Innovation 对象（Idea / Requirement / Concept / Proposal）

| 对象 | 所属产品 | 说明 |
|---|---|---|
| Idea | Product Requirements and Ideation Management | 创意 |
| Requirement | Product Requirements and Ideation Management | 需求业务对象 |
| Requirement Specification | Product Requirements and Ideation Management | 需求规格 |
| Concept | Concept Design Management | 概念设计 |
| Proposal | Concept Design Management | 方案 |

关系与约束：

- 需求、概念、方案设计为协同工作；概念与需求规格**不支持层级**。[cite:27]
- REST 资源：`productProposals`、`productConcepts`。[cite:28]
- Document 的 Relationships 可直接链接 concept、idea、proposal，说明创新对象与文档/Item 在设计期平级可关联。[cite:19]
- 创新→商业化的接力：Idea/Requirement → Concept/Proposal → Item/Structure → Change → Product Hub 发布。[cite:27][cite:2]

### 4.17 其他结构相关对象

| 对象 | 说明 |
|---|---|
| Formula | 配方类对象，与 Item 并列的产品定义载体（流程行业）[cite:3] |
| Item Template | 建 Item/文档时套用的属性模板 [cite:19] |
| Delete Group | 已保存结构的删除载体，必须整组标记 [cite:19] |
| Where Used | 反查用途；结构侧只能选当前修订起止日期，Where Used 可选过去/未来日期 [cite:7] |
| Item Grade | Item 等级，综合子件状态、AML、待定变更等因素计算（公式未公开）[cite:3] |

---

## 5. 关键业务逻辑

### 5.1 生命周期逻辑

| 规则 | 说明 |
|---|---|
| 阶段集合 | Design / Preproduction（或 Prototype）/ Production / Obsolete [cite:9] |
| 阶段变更 | 必须走变更单，不能直接改 [cite:9] |
| 父子约束 | 组件阶段不得低于父项；父项 Active 时子件不能 Obsolete；子件 Obsolete 时父项不能恢复 [cite:8] |
| hand-over | 父项推进到 Preproduction/Production 触发向下游交接 [cite:9] |
| 商业 Item | 不能加入 ECO [cite:8] |

### 5.2 版本与生效日逻辑

| 规则 | 说明 |
|---|---|
| 修订唯一生效 | 任一时刻仅一个修订生效；新修订生效日结束旧修订 [cite:20] |
| 版本计算 | 20D 起：取所有修订（过去/当前/未来生效/待定），按**创建时间最新**为基准递增；占用则继续递增；最多 18 字符 [cite:11] |
| 生效日选择 | 审批即生效或未来生效；同对象多张 CO 的修订必须用不同生效日 [cite:10] |
| 区间约束 | 修改版生效日须落在既有生效日之间；可选用 Supply Planning 的 use-up date [cite:10] |
| 手工限制 | 已有 CO 创建的过去/未来修订时，不能手工建修订；手工修订不得设过去日期 [cite:20] |
| 冲突解决 | Draft/Open 可自动（CO 进 hold + 批处理改旧版本）或手工 Resolve Revision Conflicts；Approval/Interim Approval 需先 Change Status > Open [cite:13] |
| 结转 | AML、描述、结构修改可结转；**附件不结转** [cite:13] |

### 5.3 结构约束逻辑

| 约束 | 说明 |
|---|---|
| 唯一可编辑视图 | Single level 是可编辑视图；Multi level / Hierarchy / Summary 只读；Hierarchy 变更上下文仅第一层红 line [cite:7] |
| 先建 primary | 必须先有 primary 结构才能加组件 [cite:19] |
| 同组织 | 结构只在创建组织存在，跨组织需复制或 common [cite:21] |
| 删除限制 | 已通过 ECO 发布、挂待定变更、取消变更中的组件不能删 [cite:8] |
| 组件状态 | 已批准装配在 Preproduction/Production 不能加 Draft 组件 [cite:8] |
| 禁止倒置 | 禁止父子倒置 [cite:8] |
| 替代/位号 | 每行可多替代件、多位号；common 结构共享替代件与位号 [cite:21][cite:22] |

### 5.4 变更类型能力与选择

选择变更类型的判断顺序：

1. 是否需要新修订？需要 → ECO / Commercialization CO。
2. 是否需要红 line 记录改动？需要 → ECO / 无版本控制 CO / Commercialization CO；不需要 → Change Request / Deviation。
3. 是否属于质量场景？是 → Problem Report / Corrective Action（仅在 Quality Management）。
4. 是否只在商业化阶段？是 → Commercialization CO（PIM 创建）。
5. 是否限期偏离？是 → Deviation Change Request。

> 能力矩阵是硬编码的，不能通过配置给 Change Request 加红 line。[cite:4]

### 5.5 审批路由

| 路由方式 | 适用 |
|---|---|
| 用户定义 | 指定审批人列表 |
| 规则驱动 | 按属性/类/组织等规则匹配审批人 |
| BPM Web Service | 外部流程系统接管 |

- Interim Approval 支持多条审批流并行。[cite:15]
- 审批通过即自动进入 Scheduled，无需人工推进。[cite:15]
- NIR 的定义工作流按 Item Class 配置，审批可按规则或用户定义。[cite:23]

### 5.6 红 line 与校验

| 规则 | 说明 |
|---|---|
| 记录粒度 | Item 属性逐条；结构增删各 1 条；结构属性逐条；位号/替代件/AML 各自记录 [cite:12][cite:5] |
| 校验触发 | 只校验被 red line 的属性/对象；未 red line 的 EFF 不校验 [cite:12] |
| 合并导入 | Draft/Open 可导入并合并 red line（ECO 与无版本控制 CO）[cite:12] |
| 撤销 | 结构与 AML 支持 Undo Redline [cite:12] |
| 历史修复 | 23D 起 Upgrade Product Management Data 可修 AML 红 line [cite:12] |

### 5.7 Where Used 与影响分析

| 能力 | 说明 |
|---|---|
| Where Used 日期 | 结构侧只能选当前修订起止日期；Where Used 可选过去/未来日期 [cite:7] |
| 影响分析入口 | 从 Impacted Product 或 Affected Object 发起 [cite:6] |
| 输出 | 过滤多级结构、定位被修改对象位置、输出受影响产品列表与原因 [cite:6] |
| 限制 | AI Component Replacement Assistant 的 Where Used 限 25 条 [cite:32] |

### 5.8 安全模型

| 维度 | 说明 |
|---|---|
| Item Class 安全 | Public 默认；私有类子类必须私有；公开类可有私有/公开子类；权限沿类继承 [cite:17] |
| 组/个人 | 按用户组或个人授权 [cite:16] |
| 组织 | item organization 过滤 [cite:16] |
| 制造商件 | Manufacturer Part 可单独做数据安全 [cite:18] |
| 文档/质量 | 文档与质量对象各自有安全页签/权限 [cite:3][cite:26] |

### 5.9 Item Grade 与 Rule Set

- Item Grade 综合**子件状态、AML 完整度、待定变更**等因素计算，官方未公开具体权重与公式，列入待验证。[cite:3]
- Item Rule Set 用于在变更/发布时校验 Item 数据完整性（必填、跨对象一致性），是“发布门禁”的配置化载体。[cite:3]

---

## 6. 上下游端到端流程

### 6.1 全链路总览

```
[创新] Idea → Requirement / Requirement Spec → Concept / Proposal
   │
   ▼
[设计] Item（master org）+ Document + Structure（primary/alternate）
   │        ├─ AML（Manufacturer Part）用于采购寻源
   │        └─ Quality Issue / Problem Report 可回挂
   ▼
[变更] Change Request / Deviation（建议）
   │        └─► Change Order（ECO / 无版本控制 CO）→ 审批 → Scheduled → 生效
   ▼
[发布] Product Hub 发布 Job（按 Spoke System 首全量后增量）→ site item
   │
   ▼
[执行] ERP Item → 制造 Work Definition / 工艺 → 计划（use-up date）→ 采购（AML/寻源）
   │
   ▼
[质量] 收货/WIP 检验 → Quality Issue → Quality Action（CAPA/8D/SCAR）→ 变更单 → 验证关闭
   │
   └─►[供应商] Supplier Portal（查看 Item/结构/AML/变更/质量，提变更请求，发布变更单）
```

### 6.2 交接点表

| # | 上游 | 下游 | 交接对象 | 触发条件 | 状态变化 |
|---|---|---|---|---|---|
| H1 | 创意 | 需求 | Idea → Requirement | 创意被采纳 | Idea 关闭/转化 |
| H2 | 需求 | 概念 | Requirement → Concept/Proposal | 需求立项 | 概念进入设计 |
| H3 | 概念 | 设计 | Concept → Item/Structure | 方案选定 | Item 创建（Draft/Design）[cite:27] |
| H4 | 设计 | 变更 | Item/Structure → Change Order | 设计冻结或需改 | CO Draft→Open [cite:15] |
| H5 | 变更 | 生效 | CO → Item Revision/Structure | 审批通过 | Scheduled→Completed [cite:15] |
| H6 | 变更 | 发布 | CO/Item → Product Hub | 变更生效 | site item 发布 [cite:29] |
| H7 | 发布 | ERP | Item → ERP Item | Publication Job | ERP 可见 |
| H8 | 发布 | 制造 | Item/Structure → Work Definition | 发布完成 | 工艺可引用 |
| H9 | 发布 | 计划 | Item/Revision → Supply Planning | 变更生效 | use-up date 生效 [cite:10] |
| H10 | 发布 | 采购 | Item/AML → 寻源 | 发布完成 | AML 可用 [cite:18] |
| H11 | 执行 | 质量 | 收货/WIP → Quality Issue | 检验不合格 | 议题开启 [cite:26] |
| H12 | 质量 | 变更 | Quality Action → Change Order | 需设计/工艺整改 | CO 创建 [cite:26] |
| H13 | 供应商 | 设计 | Supplier Portal → Change Request | 供应商提议 | CR 创建 [cite:14] |

### 6.3 变更驱动的上下游

1. **影响分析**：从受影响对象或 Impacted Product 发起，多级结构过滤，输出受影响产品清单与原因。[cite:6]
2. **红 line**：在受影响对象上逐条记录修改；结构/AML/位号/附件分别落操作。[cite:5][cite:12]
3. **审批**：按用户定义/规则/BPM 路由；可多流（Interim Approval）。[cite:15]
4. **生效**：审批通过自动 Scheduled；全部受影响对象生效后 Completed；版本按创建时间基准递增。[cite:11][cite:15]
5. **发布**：Product Hub Publication Job 按 Spoke System 发布；首次全量，之后增量；>1000 条需调优 profile。[cite:29]
6. **计划**：可用 Supply Planning 的 use-up date 作为生效日，驱动旧料消耗。[cite:10]
7. **采购**：AML 提供认可制造商件，采购按 AML 寻源。[cite:18]
8. **质量回流**：执行端不合格生成 Quality Issue，派生 Action，必要时挂 CO 整改。[cite:26]

### 6.4 供应商两条通道

| 通道 | 入口 | 能力 | 限制 |
|---|---|---|---|
| Supplier Portal（Item 协同） | 既有供应商 | 查看 Item 的 General/Attachments/Structure/AML/Changes/Quality/Where Used/History；建问题报告与纠正措施；查看变更；提交变更请求；发布变更单 | 不能直接编辑结构 [cite:14] |
| Product Hub Portal（供应商建品） | 供应商自建产品 | 提交新产品到暂存区，进入治理流程 | 需治理审核后转正式 Item [cite:36] |

### 6.5 CAD / 集成 / 导入

| 通道 | 说明 |
|---|---|
| CAD 集成 | 通过 Changes / Items / Structures Web Service 集成；AutoVue 负责 MCAD/ECAD 可视化 [cite:30] |
| Product Hub 发布 | Publication Job 按 Spoke System 发布；首全量、后增量 [cite:29] |
| FBDI | 先导 Item 版本，再导变更单 [cite:31] |
| REST | `productChangeRequests` 资源（含 `changeRequestDff` 子资源）；Item/Revision 有独立 REST 资源 [cite:37] |
| 扩展 | Application Composer 不允许为变更单建子对象 [cite:38] |
| AI | 25D Component Replacement Assistant：PCN → Where Used（≤25）→ 同 Item Class 相似件推荐 → 下游 SCM 分析 → 自动建带红 line 的 ECO（一次最多 7 个父项）[cite:32] |

### 6.6 例外与回退

| 场景 | 处理 |
|---|---|
| 取消变更 | 23A 起 `Autocomplete on Cancel` 默认开启，取消即自动完成受影响对象 [cite:15] |
| 版本冲突 | Draft/Open 自动或手工解决；Approval 需先降 Open [cite:13] |
| 结构误删 | 已保存结构走 Delete Group；组件删除受发布/待定变更约束 [cite:8][cite:19] |
| 子件停产 | 子件 Obsolete 后父项不能恢复；父项 Active 时子件不能 Obsolete [cite:8] |
| 发布量大 | >1000 条调优 Publication profile [cite:29] |

---

## 7. 状态机汇总

### 7.1 Item 生命周期

| 状态 | 含义 | 进入方式 | 离开方式 |
|---|---|---|---|
| Design | 设计阶段 | 创建 Item | 变更单推进 |
| Preproduction / Prototype | 试产 | 变更单推进 | 变更单推进 |
| Production | 量产 | 变更单推进 | 变更单推进 |
| Obsolete | 停产 | 变更单推进 | 一般不可逆；受父子约束 [cite:8] |

### 7.2 Change Order

| 状态 | 是否可编辑 | 可否取消 | 备注 |
|---|---|---|---|
| Draft | 是 | 是 | 不可配置的首状态 [cite:15] |
| Open | 是（可加 Item/改属性/附件） | 是 | 可多张并行 [cite:15] |
| Interim Approval | 否（审批中） | 视配置 | 多审批流 [cite:15] |
| Approval | 否 | 视配置 | 用户/规则/BPM 路由 [cite:15] |
| Scheduled | 否 | **否** | 不可降级 [cite:15] |
| Completed | 否 | **否** | 不可重开 [cite:15] |

### 7.3 NIR

```
Open → Definition → Approval → Scheduled → Completed
```

- Definition 工作流按 Item Class 配置。[cite:23]
- Approval 通过后不可修改；Scheduled 后由任务自动完成。[cite:23]

### 7.4 Quality

| 对象 | 状态（典型） |
|---|---|
| Quality Issue | Open → 分析中 → 关闭（含处置结果）[cite:26] |
| Quality Action | 创建 → 执行 → 验证 → 关闭 [cite:26] |
| Problem Report | 按 change type 工作流状态（Open/Approval/Scheduled/Completed 同 CO 体系）[cite:4][cite:15] |
| Corrective Action | 同上 [cite:4] |

### 7.5 Item Revision

| 维度 | 状态语义 |
|---|---|
| 生效 | 生效日 ≤ 今天 < 下一修订生效日 |
| 未来 | 生效日 > 今天 |
| 过去 | 已被后续修订结束 |
| 约束 | 任一时刻仅一个生效；不得设过去日期；手工与 CO 创建互斥 [cite:20] |

---

## 8. 与本项目对象模型的映射与差距

> 现状依据：`spec-project-g4-engineering-bom-2026-11-03.md`。本项目现有 `engineering_change`（头）+ `engineering_change_line`（明细），`change_type ∈ {new, revise, obsolete}`，`item_structure.usage ∈ {engineering, production}`，差异实时计算、确认后写明细、`apply` 前校验。

### 8.1 对象映射

| Fusion 对象 | 本项目对应 | 覆盖度 | 差距 |
|---|---|---|---|
| Item | 物料主数据（item） | ✅ | 无 Item Class 层级与类级安全 |
| Item Revision | 无独立修订对象（`item_structure.revision` 仅字段） | ⚠️ | 缺组织内修订、生效日、修订级属性 |
| Structure | `item_structure`（usage=engineering/production） | ✅ | 用 usage 区分工程/生产，Fusion 用 primary/alternate + 类型 |
| Structure Component | `item_structure` 行 | ✅ | 缺位号、替代件、删除组、结构头 |
| Substitute / Reference Designator | 无 | ❌ | 未建模 |
| Manufacturer / Manufacturer Part / AML | 无（或仅在采购域） | ❌ | 未与 Item 关联 |
| Change Type | `change_type ∈ {new,revise,obsolete}` | ⚠️ | 只是动作枚举，不是能力矩阵 |
| Change Order | `engineering_change` | ⚠️ | 有头与状态机，但无红 line/审批多流 |
| Affected Object | `engineering_change_line`（仅 BOM 行） | ⚠️ | 只覆盖 BOM，未覆盖 Item 属性/AML/附件/位号 |
| Change Operation / Redline | 无（差异实时计算） | ⚠️ | 无逐条操作记录与审计 |
| Effective Date | 有生效日字段（需确认） | ⚠️ | 缺“同对象多 CO 不同生效日”校验 |
| Lifecycle Phase | 无四阶段 | ❌ | 仅变更状态，无 Item 生命周期 |
| NIR | 无 | ❌ | 无新 Item 申请流程 |
| Quality Issue/Action | `case`/`case_type=quality`（质量报告结论） | ⚠️ | 语义基础有，缺 CAPA/8D/SCAR 与变更联动 |
| Idea/Requirement/Concept/Proposal | 无 | ❌ | 无创新域 |

### 8.2 能力差距（按优先级）

| 优先级 | 差距 | 影响 | 建议 |
|---|---|---|---|
| P0 | 无 Item Revision + 生效日冲突校验 | 多变更并行时无法判定“谁先生效” | 引入修订表 + 生效日区间 + 冲突解决 |
| P0 | Change Type 只是枚举，不是能力矩阵 | 无法区分“改 BOM”与“只提建议” | 增加 `supports_revision / supports_redline / supports_audit` 能力位 |
| P1 | 受影响对象仅 BOM 行 | Item 属性、AML、附件变更无处承载 | 抽象 `change_affected_object` + `change_operation` |
| P1 | 无 Where Used / 影响分析 | 改一个子件不知道影响哪些父项 | 结构反查 + 多级展开 + 影响清单 |
| P2 | 无生命周期四阶段 | 无法表达试产/量产/停产 | Item 增加 `lifecycle_phase`，变更单推进 |
| P2 | 质量与变更未联动 | 不合格无法驱动设计整改 | `case` 与 `engineering_change` 关联 |
| P3 | 无供应商只读门户/变更请求 | 供应商协同缺失 | 只读视图 + CR 入口 |
| P3 | 无创新域 | 前端创意到设计断链 | 暂不建，保留扩展点 |

### 8.3 语义对齐要点

| Fusion 语义 | 本项目当前语义 | 对齐建议 |
|---|---|---|
| 结构不按修订存储，靠日期区间 | `usage=engineering/production` 双份结构 | 短期保留双份；长期用生效日区间对齐修订 |
| AML 挂 Item | 无 | 若引入，挂 Item 而非结构行 |
| 变更四件套 | 只有“头 + BOM 明细” | 至少补“受影响对象 + 操作记录 + 生效日”三件 |
| 版本冲突解决 | 无 | 多 CO 并行时必须实现 |
| 红 line 计数 | 差异实时算 | 可保留实时算差异，但落库时生成操作记录 |

---

## 9. 设计决策与风险

| # | 决策/风险 | 说明 | 建议 |
|---|---|---|---|
| D1 | 是否引入 Item Revision | Fusion 以修订为时间轴核心；本项目只有字段级 revision | 引入独立修订表，先不做修订级属性 |
| D2 | 结构按修订还是按日期区间 | Fusion 用日期区间“表现得像”修订结构 | 用 `effective_start/end` 对齐，不建 `revision_id` 外键 |
| D3 | 变更能力位放哪 | 放 change_type 表还是代码枚举 | 放 `change_type` 配置表，支持后续扩展 |
| D4 | 受影响对象抽象 | 现在只有 BOM 行 | 建 `change_affected_object`（对象类型 + 对象 ID）+ `change_operation` |
| D5 | 差异实时算 vs 落库 | 实时算简单，但无审计 | 实时算用于预览，确认后落操作记录 |
| D6 | 生效日冲突 | 多 CO 并行必然冲突 | 建唯一约束 + 冲突解决流程 |
| D7 | 生命周期阶段 | 引入会增加审批复杂度 | P2 再做，先留字段 |
| D8 | 质量联动 | `case` 已具备语义 | 先加 `change_id` 外键，不重建质量对象 |

---

## 10. 待验证清单

- [ ] Item Grade 的具体计算公式与权重（官方仅说明考虑子件状态、AML、待定变更）。
- [ ] `productChangeRequests` REST 是否覆盖 Change Order（当前仅见 Change Request DFF 子资源）。
- [ ] Supplier Portal 授权是否严格到 Item Class / Item / CO 三层。
- [ ] 结构类型（model / option class / planning）与替代件是否存在互斥规则。
- [ ] AML 行是否可挂到结构组件（官方明确挂 Item，但需确认是否存在组件级 AML）。
- [ ] 26C/26D 的 PLM 新特性（结构页之外）尚未系统扫描。
- [ ] `Item Rule Set` 的具体规则 DSL 与可配置范围。
- [ ] Work Definition 对 Item/Structure 的消费粒度（按 Item 还是按 Revision）。

---

## 11. 来源

1. [Oracle Fusion Cloud Product Lifecycle Management 产品页](https://www.oracle.com/scm/product-lifecycle-management/)
2. [Oracle Product Lifecycle Management Cloud Data Sheet (PDF)](https://www.oracle.com/in/a/ocom/docs/applications/scm/oracle-product-lifecycle-management-cloud-ds.pdf)
3. [Using Product Development 26B (PDF)](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/using-product-development.pdf)
4. [Overview of Change Orders and Change Requests 26C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faupd/overview-of-change-orders-and-change-requests.html)
5. [View Affected Objects and Change Operations 26C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faupd/view-affected-objects-and-change-operations.html)
6. [Impact Analysis in Change Orders 25C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faupd/impact-analysis-in-change-orders.html)
7. [View Structures 26D](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/faupd/view-structures.html)
8. [Rules About Item Structures 26B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/rules-about-item-structures.html)
9. [Lifecycle Phases in Product Development 26B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/lifecycle-phases-in-product-development.html)
10. [Effective Date and Revision for Affected Objects 26B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/effective-date-and-revision-for-affected-objects.html)
11. [How Revision is Calculated for Engineering Change Orders 26B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/how-revision-is-calculated-for-engineering-change-orders.html)
12. [Redlines in Change Orders 26B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/redlines-in-change-orders.html)
13. [Resolve Revision Conflicts 26B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/resolve-revision-conflicts.html)
14. [View Items on Supplier Portal 26B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faupd/view-items-on-supplier-portal.html)
15. [Understand Change Order Statuses 23C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23c/faipr/understand-change-order-statuses.html)
16. [Item Organizations 26C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faipr/item-organizations.html)
17. [Item Classes 26C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faipr/item-classes.html)
18. [Overview of Manufacturers 25C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faupd/overview-of-manufacturers.html)
19. [Create and Edit Documents 26B](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fapim/create-and-edit-documents.html)
20. [Item Revisions 26C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fapim/item-revisions.html)
21. [How You Create Structures 26B](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fapim/item-structures.html)
22. [Overview of Structures 23B](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23b/fapim/overview-of-structures.html)
23. [New Item Request Workflow 25C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faipr/new-item-request-workflow-statuses.html)
24. [Create New Item Requests 26C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fapim/create-new-item-requests.html)
25. [Create Problem Reports and Corrective Actions 26C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faupd/create-problem-reports-and-corrective-actions.html)
26. [Using Quality Management 26B (PDF)](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/using-quality-management.pdf)
27. [Implementing Innovation Management 25D (PDF)](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/oaimi/implementing-innovation-management.pdf)
28. [Using Innovation Management 25C (PDF)](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauim/using-innovation-management.pdf)
29. [Run the Product Hub Publication Job 25C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faips/run-the-product-hub-publication-job-scheduled-process-for-the-first-time.html)
30. [Integration Playbooks Overview 25C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faips/plm-overview-of-the-architecture.html)
31. [Import Changes (FBDI) 24A](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/faipr/import-changes.html)
32. [Component Replacement Assistant 25D](https://docs.oracle.com/en/cloud/saas/readiness/scm/25d/plm25d/25D-plm-wn-f41106.htm)
33. [Redwood Structure Hierarchy 25D](https://docs.oracle.com/en/cloud/saas/readiness/scm/25d/plm25d/25D-plm-wn-f40215.htm)
34. [Redwood Accelerate Structure Building 25C](https://docs.oracle.com/en/cloud/saas/readiness/scm/25c/plm25c/25C-plm-wn-f35647.htm)
35. [Redwood Improved Workflow 26A](https://docs.oracle.com/en/cloud/saas/readiness/scm/26a/plm26a/26A-plm-wn-f41959.htm)
36. [Create Supplier Products 24B](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/fapim/create-supplier-products.html)
37. [REST API productChangeRequests 26C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fasrp/op-productchangerequests-productchangerequestsuniqid-child-changerequestdff-post.html)
38. [Configuring and Extending Product Lifecycle Management 25D (PDF)](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/facep/configuring-and-extending-product-lifecycle-management.pdf)
39. [Agile to Fusion Cloud](https://www.oracle.com/scm/product-lifecycle-management/agile-to-fusion-cloud/)