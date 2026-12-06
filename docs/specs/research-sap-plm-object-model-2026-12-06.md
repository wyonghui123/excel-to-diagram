# SAP PLM 对象模型深化研究（经典 ECM 主线）

> 版本 v1.0 · 2026-12-06 · 性质：对标研究（只读，不含代码改动）
> 证据来源：SAP Help（`help.freedsap.com` 镜像，R/3 4.7 文档）PP-BD-BOM / CAD-DMS / PP-BD-RTG 章节、SAP 官方 PLM 产品页、SAPinsider ECM 实践文章
> 关联：`research-fusion-plm-object-model-2026-12-05.md`（对象/关系/流程对照基准）、`spec-project-g4-engineering-bom-2026-11-03.md`（本项目 G4 落点）
> 结论先行：SAP PLM 不是一个模块，而是**以 Material Master 为锚点、由 BOM / Change Master / Document / Routing 四条主干 + Classification/Variant Configuration 两个旁支**拼成的产品数据体系。它的工程变更本质是「**Change Number + Object Management Record + Effectivity + 状态网络（ECR→ECO→Complete→Release）**」五件套；EBOM/MBOM 不是靠"修订"区分，而是靠 **BOM Usage 并行多套结构 + Item Status** 区分。

---

## 0. 结论摘要

1. **对象分层**：主数据层（Material Master、Material Status）→ 结构层（BOM Header / BOM Item / BOM Usage / BOM Status / Item Status / Alternative BOM）→ 变更层（Change Master Record/Change Number、Change Type、Object Management Record、Effectivity、Revision Level）→ 文档层（Document Info Record、Document Status、Document Version）→ 工艺层（Routing/Task List、Sequence、Operation、Work Center）→ 配置层（Class、Characteristic、Super BOM、Object Dependencies）。[1][2][7][15]
2. **BOM 是"按用途并行的多套结构"，不是"一套结构多版本"**：同一物料可同时拥有设计、生产、成本、销售等多套 BOM，每套有独立内部 BOM 号；设计 BOM 含全部组件，生产 BOM 只含生产相关并带工艺数据，成本 BOM 只含成本相关。[4][5][6]
3. **EBOM/MBOM 在 SAP 里的表达方式是 Usage + Item Status**：不是单结构内 revision。每个 BOM Item 的"对工程/生产/成本/销售/维修/备件是否相关"由 Usage 配置决定为必填/可选/禁填，进而控制工单复制与 BOM 展开。[4][6]
4. **变更控制的载体是 Change Number（AENNR）**：所有变更对象（BOM、Routing、Document、Material）通过变更号挂到同一张 Change Master 上；各部门按变更号改对象并生成新数据记录，旧值保留，形成时间切片。[2][3]
5. **变更流程分两段：ECR → ECO**：ECR = 带 Change Type 的 Change Master；未批准并转 ECO 前，不能处理 BOM/Document 等变更对象；Change Type 决定状态网络是否可用。[2][7][8]
6. **对象级变更状态与 Release 门禁**：每个变更对象有 `Change possible / Change unnecessary / Change impossible` 状态；对象改完需设 `Complete change`；全部对象 Complete 后才能 Complete ECO，再执行 `Release change / Release order`。Document（DIR）是例外，不设 Complete。[9][10]
7. **生效模型双轨：日期生效 + 参数生效**：标准有两种 Effectivity Type（Time Period、Serial Number Range）；Change Master 决定采用日期生效还是参数生效；参数生效可精确到序列号区间（如 SERNR）。另可设 Alternative Dates 覆盖头部的 valid-from 并分配给指定对象。[11][12]
8. **BOM Header 也按变更号做时间切片**：带 Change Number 改 Header 时，旧值保留并生成新 Header 记录，按 valid-from/valid-to 形成前后两段；System 按全有效期显示可见多条 Header 记录（不是只切片 Item 行）。[13]
9. **Revision Level 是独立字段/序列，不等于结构修订**：Revision Level 可分配给特定变更状态，同一 Change Number 只能分配一个 Revision Level；有 ECR/ECO 引用时须先批准转 ECO。[14]
10. **Document 用 DIR + Document Version + Status 网络**：DIR 是文档主记录（document number/type/part/version），status 可配置多状态及前驱/后继网络；Change Number 与 Document Version 一对一。[3][15][16]
11. **Where-used 是影响分析的最小能力**：物料支持单层/多层反查父项 BOM；从 BOM 展开结果也可反查所有使用该组件的 BOM。[17][18]
12. **对本项目的直接启示**：现有 `usage ∈ {engineering, production}` 与 SAP STLAN 语义一致，`change_type ∈ {new, revise, obsolete}` 与 SAP Change Type 动作面可对标；缺口集中在 **ECR/ECO 两段审批、对象级变更状态、Release 门禁、Revision Level 独立语义、BOM Header 时间切片、Item Status 按 Usage 配置**。这些多数应列为 P2/不做，不推翻 G4 v1.5 既有裁决。

---

## 1. 研究对象与边界

### 1.1 研究问题

| # | 问题 | 对应章节 |
|---|---|---|
| Q1 | SAP PLM 有哪些对象？如何分层？ | §2 |
| Q2 | 对象之间是什么关系（基数、方向、约束）？ | §3、§4 |
| Q3 | 驱动这些对象的业务逻辑是什么（Usage/Status、Change Number、Effectivity、Revision、历史）？ | §5、§7 |
| Q4 | 对象如何沿上下游流程交接（设计→变更→生效→计划/生产/成本）？ | §6 |
| Q5 | 与 Fusion PLM 的差异，以及对本项目 G4 的映射与取舍？ | §8、§9、§10 |

### 1.2 边界与口径

- **产品范围**：SAP PLM 相关的经典 ERP 组件，重点为 Material Master（MM）、BOM（PP-BD-BOM）、Engineering Change Management/ECM（LO-ECH / CAD-DMS）、Document Management（DMS）、Routing（PP-BD-RTG）、Classification（CA-CL）、Variant Configuration（LO-VC）。[1][4][7][15]
- **版本口径**：SAP Help 侧以 `help.freedsap.com` 上的 R/3 4.7 文档为主（经典 ECM 对象模型在此后版本保持稳定）；SAP 官方产品页只用于确认能力名称与定位。[1]
- **不包含**：S/4HANA 现代 Fiori 应用（Manage BOM、Manage Change Master）与经典事务（CS01/CC01）的逐项等价性；SAP PLM 的 CAD 集成细节；Qualification/EHS 等更外围模块。未取证项进入 §11 待验证清单。
- **证据分级**：P0 = SAP 官方产品页（能力名称/定位）；P1 = SAP Help 经典文档（对象与规则语义）；P2 = 第三方站点的字段解释（仅用于交叉印证，不单独支撑结论）。
- **术语约定**：文中 "BOM" 指 Bill of Material；"Change Master" 指变更主记录；"Change Number" 指 AENNR 变更号；"ECR/ECO" 指 Engineering Change Request/Order；"DIR" 指 Document Info Record；"Effectivity" 指生效性。

### 1.3 与其他报告的分工

| 报告 | 关注点 | 与本报告关系 |
|---|---|---|
| `research-fusion-plm-object-model-2026-12-05.md` | Fusion 对象/关系/流程深化 | 本报告与其同构，便于逐项对照 |
| `research-fusion-plm-2026-12-05.md` | Fusion 模块全景 | 本报告只引用其结论做对比 |
| `spec-project-g4-engineering-bom-2026-11-03.md` | 本项目 G4 工程变更设计 | 本报告 §8 给映射与差距，不直接改 spec |

---

## 2. 对象总览与分层

### 2.1 对象清单（分层）

| 层 | 对象 | 作用 | 归属组件 |
|---|---|---|---|
| 主数据层 | Material Master | 物料聚合根：基本数据、工厂数据、销售/采购/MRP/成本视图 | MM [1] |
| 主数据层 | Material Status | 物料状态：跨工厂 / 工厂级 / 分销链级，控制可用性 | MM/LO [P2 交叉印证] |
| 结构层 | BOM Header（MAST） | 结构头：物料、工厂、BOM Usage、BOM Status、有效期、替代 BOM | PP-BD-BOM [4][6] |
| 结构层 | BOM Item（STPO） | 结构行：组件、用量、单位、Item Status、有效期 | PP-BD-BOM [4][6] |
| 结构层 | BOM Usage（STLAN） | 用途：设计/生产/成本/销售等，决定使用领域与 Item Status 配置 | PP-BD-BOM [4][5] |
| 结构层 | BOM Status（STLST） | 结构状态：active / inactive / optional | PP-BD-BOM [6] |
| 结构层 | Item Status | 行级相关性：工程/生产/成本/销售/维修/备件 | PP-BD-BOM [4][6] |
| 结构层 | Alternative BOM | 同一物料同一用途下的多个替代结构，按批量/时间选择 | PP-BD-BOM [4] |
| 变更层 | Change Master / Change Number（AENNR） | 变更主记录：变更号、类型、状态、有效期、对象清单 | LO-ECH [1][2] |
| 变更层 | Change Type | 变更类型：决定状态网络、审批流程、可用对象类型 | LO-ECH [2][7] |
| 变更层 | Object Management Record | 变更对象的登记记录：对象类型 + 对象键 + 对象状态 | LO-ECH [3][8] |
| 变更层 | Effectivity（日期/参数） | 生效性：日期区间或参数（如序列号区间） | LO-ECH [11][12] |
| 变更层 | Revision Level | 修订级：按变更号分配给物料/结构的修订标识 | LO-ECH [14] |
| 文档层 | Document Info Record（DIR） | 文档主记录：编号/类型/部件/版本、状态、原件 | DMS [15] |
| 文档层 | Document Status | 文档状态网络（前驱/后继） | DMS [16] |
| 文档层 | Document Version | 文档版本，与 Change Number 一对一 | DMS [3] |
| 工艺层 | Routing / Task List | 工艺路线头：组/组计数器、用途、状态、有效期、批量 | PP-BD-RTG [19] |
| 工艺层 | Sequence / Operation / Work Center | 工序序列、工序、工作中心、控制码、标准值 | PP-BD-RTG [19] |
| 配置层 | Class / Characteristic | 分类：类类型（200 物料/300 变式/201 文档）、类、特性 | CA-CL [20] |
| 配置层 | Super BOM / Object Dependencies | 超级 BOM（全部变式共用件+可选件）、选择条件 | LO-VC [21] |

### 2.2 组件归属（SAP PLM 不是单一模块）

| 能力域 | 主要组件/对象 | 说明 |
|---|---|---|
| 产品开发 | Material Master、BOM、Change Master、DIR | 定义"设计成什么" [1] |
| 变更管理 | Change Master、Change Type、ECR/ECO、Revision Level | 控制"谁在何时改成什么" [2][7] |
| 文档管理 | DIR、Document Status/Version | 图纸/规格的版本与状态 [15] |
| 工艺 | Routing/Task List、Operation、Work Center | 定义"怎么制造" [19] |
| 配置/变式 | Class/Characteristic、Super BOM、Object Dependencies | 可配置产品的变式选择 [20][21] |
| 下游消费 | MRP、计划订单、生产订单、成本核算 | 由 BOM Usage/Status + Item Status 决定进不进 [4][5] |

> 关键判断：**SAP 的"PLM"能力散落在多个 ERP 组件里，而不是一个独立 PLM 模块**。研究对象模型时必须按"BOM / 变更 / 文档 / 工艺 / 配置"分别取证，不能当作一个一体化应用的对象树。

---

## 3. 对象关系模型

### 3.1 关系主干（文本图）

```
Material Master (聚合根)
   │ 1:N (BOM Header, 按 Usage 并行多套)
   ▼
BOM Header (MAST) ──1:N──► BOM Item (STPO) ──N:1──► Material Master(组件)
   │                          │
   │  BOM Usage (STLAN)       └── Item Status（按 Usage 配置必填/可选/禁填）
   │  BOM Status (STLST)      └── (可选) Alternative BOM
   │
   ├──(带 Change Number 修改时生成新 Header/Item 时间切片)
   │
   ▼
Change Master / Change Number (AENNR)
   ├── Change Type ──决定状态网络/审批/可用对象类型
   ├── Effectivity（日期 或 参数如 SERNR）
   ├── Revision Level（按变更号分配）
   └──1:N──► Object Management Record ──N:1──► 变更对象
                               │
                               ├─► BOM（Header/Item）
                               ├─► Routing / Task List
                               ├─► Document Info Record（DIR，与 version 1:1）
                               └─► Material

DIR ──1:N──► Document Version
DIR ──1:N──► Document Status（前驱/后继状态网络）
DIR ──N:M──► 被链接对象（Material/BOM 等，可挂 Change Number）

Class/Characteristic ──N:M──► Material（class type 200）
Super BOM (Header) ──1:N──► BOM Item（共用件 + 可选件）
Object Dependencies ── 决定配置时选择哪些 Item
```

### 3.2 关系表（基数、方向、约束）

| # | 关系 | 基数 | 方向 | 关键约束 |
|---|---|---|---|---|
| R1 | Material → BOM Header | 1:N | 物料→结构 | 同一物料可有多 Usage、每 Usage 独立内部 BOM 号 [4] |
| R2 | BOM Header → BOM Item | 1:N | 头→行 | 行属于一个 Header；行有 Item Status 与有效期 [4][6] |
| R3 | BOM Item → Material（组件） | N:1 | 行→物料 | 组件是物料主数据；不允许自引用（同物料）[4] |
| R4 | BOM Header → BOM Usage | N:1 | 头→用途 | Usage 决定使用领域与 Item Status 配置 [4][5] |
| R5 | BOM Header → BOM Status | N:1 | 头→状态 | active 才可 MRP 展开/释放计划订单 [6] |
| R6 | BOM Header → Alternative BOM | 1:N | 头→替代 | 同物料同用途的多个替代结构 [4] |
| R7 | Change Master → Change Type | N:1 | 单→类型 | 类型决定状态网络与审批 [2][7] |
| R8 | Change Master → Object Management Record | 1:N | 单→对象 | 对象类型需 active、未 locked、存在管理记录 [3][8] |
| R9 | Object Management Record → 变更对象 | N:1 | 记录→对象 | 对象可为 BOM/Routing/Document/Material [3] |
| R10 | Change Master → Effectivity | 1:1（一套生效条件） | 单→生效 | 日期生效或参数生效，二选一 [11][12] |
| R11 | Change Master → Revision Level | 1:N（同一变更号只能分配一个修订级） | 单→修订 | 同一 Change Number 只能分配一个 Revision Level [14] |
| R12 | DIR → Document Version | 1:N | 记录→版本 | Change Number 与 Document Version 一对一 [3][15] |
| R13 | DIR → Document Status | N:1 | 记录→状态 | 状态可配置前驱/后继网络 [16] |
| R14 | Class → Material/变式/文档 | 1:N | 类→对象 | class type 200 物料、300 变式、201 文档 [20] |
| R15 | Super BOM → BOM Item | 1:N | 头→行 | 含全部变式共用件 + 可选件 [21] |

### 3.3 三个容易误判的关系

1. **BOM Usage 不是"BOM 类型字段"，而是"并行多套结构"**：设计、生产、成本各自是一套独立 BOM（独立内部 BOM 号），不是同一套结构上的一个标签。因此"把 engineering 与 production 当成同一结构的两行"在 SAP 语义里不成立。[4][5]
2. **Revision Level 不是结构版本号**：它是按 Change Number 分配给物料/结构的独立修订标识序列，且同一 Change Number 只能分配一个 Revision Level；不能把它等同于 `item_structure.revision`。[14]
3. **Change Number 改 BOM 时 Header 也会切片**：不只是 Item 行生成新记录，Header 本身也会因带变更号修改而生成新记录（旧值保留），按 valid-from/valid-to 形成前后两段。[13]

---

## 4. 逐对象详解

### 4.1 Material Master（物料主数据）

- 制造/采购/销售等视图的聚合根；BOM 的根物料与组件都指向它。
- 有**跨工厂（cross-plant）、工厂级（plant-specific）、分销链级（distribution chain）**三种物料状态，控制不同范围的可用性。[P2 交叉印证]
- 在变更管理里，Material 也可作为一种"变更对象"被登记到 Object Management Record。[3]

### 4.2 BOM Header（MAST）

- 关键字段：物料、工厂、BOM Usage、BOM Status、有效期（valid-from/valid-to）、替代 BOM 标识。
- 带 Change Number 修改时：旧值保留，生成新 Header 记录；示例中原始有效期 14.05.1998–01.07.1998，新记录 01.07.1998–31.12.9999，按全有效期显示可见两条 Header 记录。[13]
- 同一物料可有多个 BOM（不同 Usage、不同替代 BOM）。

### 4.3 BOM Item（STPO）

- 结构行：组件物料、用量（quantity per）、单位、Item Status、有效期、可选标识。
- 行级有效期与 Header 有效期共同构成"该行在何时有效"。
- 带 Change Number 修改时同样生成新记录、保留旧值（时间切片）。

### 4.4 BOM Usage（STLAN）

- 定义 BOM 的**使用领域**：设计（Engineering/Design）、生产（Production）、成本（Costing）、销售（Sales）等，可自定义。
- 每个 Usage 有自己的**独立内部 BOM 号**；同一物料可有多种 Usage 的 BOM。
- **设计 BOM 含全部组件；生产 BOM 只含生产相关组件并带工艺数据；成本 BOM 只含成本相关组件**。[4][5][6]
- 生产 BOM 的组件进入计划订单、相关需求、生产订单；成本 BOM 用于成本核算。[5]

### 4.5 BOM Status（STLST）

- 标准值：`1/A = active`（可 MRP 展开、可释放计划订单）、`2/I = not active`（不可处理）、`W = optional`（可选激活）。[6]
- 作用：控制该 BOM 能否参与下游计划/生产。

### 4.6 BOM Item Status（行级相关性）

- 按 Usage 配置为**必填 / 可选 / 禁填**，维度包括：工程（engineering）、生产（production）、成本（costing）、销售（sales）、工厂维修（plant maintenance）、备件（spare part）。[4][6]
- 作用：控制工单复制与 BOM 展开——某行若不"对生产相关"，则不进生产订单；不"对成本相关"则不进成本核算。

### 4.7 Alternative BOM（替代 BOM）

- 同一物料同一 Usage 下可有多个替代结构，常用于不同批量或不同时间段的制造方案。
- 与 Usage 正交：Usage 决定"用途领域"，Alternative 决定"同一用途下的哪套结构"。

### 4.8 Change Master Record / Change Number（AENNR）

- 一张变更主记录包含：Initial Screen、Change Header（变更号、描述、Change Type、状态、valid-from）、Object Types（允许变更的对象类型）、Object Sub-types、Alternative Dates、Object Management Records、Status Management（有 Change Type 时可用 system/user status）、Effectivity Data（参数生效值）。[1]
- 各部门按变更号改对象并生成新数据记录，形成历史时间切片。[2][3]

### 4.9 Change Type

- 决定：状态网络是否可用、审批流程（approval procedure）、user status、workflow、可用对象类型。[2][7]
- ECR 实质是"带 Change Type 的 Change Master"，其状态网络由该类型控制。[2][7]

### 4.10 ECR → ECO 状态流转

- ECR（Engineering Change Request）先走请求状态；未批准并转 ECO 前，不能处理 BOM/Document 等变更对象。[2][7][8]
- 对象检查阶段（Check request）：每个对象可置 `Change possible / Change unnecessary / Change impossible`；`Change impossible` 会把主记录置 `Lock`。[8]
- ECR 批准并转 ECO 后，才能编辑变更对象。[8]

### 4.11 Object Management Record（对象管理记录）

- 每个变更对象在变更主记录下有一条管理记录：对象类型 + 对象键 + 对象状态。
- 前置条件：Object Type 为 active、对象未被 locked、存在 Object Management Record（可自动生成）。[3][8]
- 对象改完需置 `Complete change`；全部对象 Complete 后才能 Complete ECO。[9][10]

### 4.12 Effectivity（日期 / 参数）

- 标准有两种 Effectivity Type：**Time Period（日期区间）** 与 **Serial Number Range（序列号区间）**。[11]
- Change Master 决定采用**日期生效**还是**参数生效**；参数生效可由 Effectivity Type（如 SERNR）定义精确生效条件。[11][12]
- **Alternative Dates（替代日期）**：可覆盖头部 valid-from，并分配给指定变更对象。[1]

### 4.13 Revision Level（修订级）

- 可分配给特定变更状态；需 Material 的 Object Type active + Management record required + 存在 Object Management Record。[14]
- 有 ECR/ECO 引用时，须先批准并转 ECO。[14]
- **同一 Change Number 只能分配一个 Revision Level**。[14]
- 示例：AA（01.01.1998，rev 01）、BB（02.01.1998，无 rev）、CC（03.01.1998，rev 02）。[14]

### 4.14 Document Info Record（DIR）+ Document Status

- DIR 是文档主记录，存元数据；关键字段 document number / type / part / version。[15]
- 含：描述性数据、控制性数据（document status）、原件数据、系统自动复制数据。[15]
- Document Status 可定义多状态与前驱/后继状态网络（如 In Process → Released → Obsolete）。[16]
- Change Number 与 Document Version 一对一。[3]
- 例外：Document（DIR）在变更对象里**不设 Complete**（与 BOM/Routing 不同）。[9][10]

### 4.15 Routing / Task List

- Header：group / group counter、usage、status、有效期、批量（lot-size）；下挂 Sequence → Operation（work center、control key、standard values）。[19]
- Routing **始终带历史维护**；对象类型要求：全部 routing 数据→Task list；物料与 BOM→Task list + BOM；production version→Task list + BOM + material。[19]
- 初始为每个 routing 对象创建 change status，valid-from 起至 9999-12-31；改已存在对象时生成新 change status。[19]

### 4.16 Classification（分类）

- class type：200 = 物料（可配置对象）、300 = 变式、201 = 文档（可配置对象）。[20]
- 物料 Item 的对象类型决定其 class type；Class/Characteristic 支撑变式配置与属性检索。

### 4.17 Variant Configuration（Super BOM + Object Dependencies）

- Super BOM 含全部变式共用件 + 可选件；Object Dependencies 定义选择条件（如特性约束）。[21]
- 配置时（如销售订单录入配置）按条件选出实际组件。[21]

### 4.18 Where-used（反查）

- 物料支持**单层/多层** where-used，反查父项 BOM；从 BOM 展开结果也可反查所有使用该组件的 BOM。[17][18]
- 这是 SAP 变更影响分析的最小能力（"改一个子件影响哪些父项"）。

---

## 5. 关键业务逻辑

### 5.1 BOM Usage 并行多套结构（EBOM/MBOM 表达）

- SAP 用"多种 Usage 并行"表达不同业务视角：设计 BOM（全部组件）、生产 BOM（生产相关+工艺数据）、成本 BOM（成本相关）、销售 BOM 等。[4][5]
- 一个物料同时拥有多套独立内部 BOM 号的 BOM；不是单结构内多版本。[4]
- **结论**：SAP 的 EBOM/MBOM 是"两套并行结构 + Item Status 裁剪"，而非"一套结构两个 revision"。

### 5.2 Change Number 生成时间切片（Header 与 Item）

- 带 Change Number 修改 BOM：旧值保留，生成新记录；Header 与 Item 都会切片。[13]
- 按 valid-from/valid-to 形成前后两段，系统按全有效期显示可见多条记录。[13]
- 变更主记录可长期追溯"改前/改后"两次状态。[P2 SAPinsider]

### 5.3 生效逻辑（valid-from / 参数 effectivity / alternative dates）

- 日期生效：以 valid-from 为界，前一记录 valid-to 与新记录 valid-from 衔接。[13]
- 参数生效：由 Effectivity Type（如 SERNR 序列号区间）定义精确生效条件。[11][12]
- Alternative Dates：可覆盖头部 valid-from，并分配给指定对象。[1]
- 可按用途**分级释放**（例如只释放给成本、不释放给生产）——这是 Effectivity 与状态结合的能力。[P2 SAPinsider]

### 5.4 ECR→ECO→Complete→Release 状态机

1. 发起 ECR（带 Change Type 的 Change Master）→ 走请求状态。
2. 检查对象：`Change possible / Change unnecessary / Change impossible`；`Change impossible` → 主记录 Lock。[8]
3. 批准 ECR 并转 ECO。[8]
4. 各部门按 Change Number 改对象；每个对象改完置 `Complete change`。[9][10]
5. 全部对象 Complete → `Complete ECO`。[9][10]
6. `Release change / Release order` 完成放行。[9][10]
7. 例外：Document（DIR）不设 Complete。[9][10]

### 5.5 Revision Level 规则

- 按 Change Number 分配，需对象类型 active + 管理记录存在。[14]
- 同一 Change Number 只能分配一个 Revision Level。[14]
- 有 ECR/ECO 引用时须先批准转 ECO。[14]
- 与"结构修订"不同：Revision Level 是独立标识序列，不等于 BOM 结构本身的版本号。[14]

### 5.6 DIR 版本与 Status

- Change Number ↔ Document Version 一对一。[3]
- Status 网络可配置前驱/后继（如 In Process → Released → Obsolete）。[16]
- 文档变更的完成语义与 BOM/Routing 不同（不设 Complete）。[9][10]

### 5.7 Routing 历史

- Routing 始终带历史；每个 routing 对象初始有 change status（valid-from 至 9999-12-31）；改已有对象生成新 change status。[19]
- 变更对象类型可覆盖：Task list / BOM / Material，取决于改的是什么。

### 5.8 Where-used / 影响分析

- 物料单层/多层反查父项 BOM。[17][18]
- 从 BOM 展开结果反查所有使用该组件的结构。[18]
- 是"改子件前先看影响面"的最小手段，但 SAP 经典版不自动回冲在途工单。

### 5.9 校验汇总

| # | 校验 | 依据 |
|---|---|---|
| v1 | Object Type 必须 active，对象不能 locked | [3][8] |
| v2 | 必须有 Object Management Record（可自动生成） | [3][8] |
| v3 | ECR 未批准转 ECO 前不能改变更对象 | [2][7][8] |
| v4 | 全部对象 Complete 后才能 Complete ECO | [9][10] |
| v5 | 同一 Change Number 只能分配一个 Revision Level | [14] |
| v6 | 有 ECR/ECO 引用时 Revision Level 需先批准转 ECO | [14] |
| v7 | BOM status=active 才可 MRP 展开/释放计划订单 | [6] |

---

## 6. 上下游端到端流程

### 6.1 全链路总览

```
[设计] 物料主数据 + 设计 BOM(Usage=设计) + DIR(图纸/规格)
   │
   ▼
[变更] ECR(Change Master + Change Type) → 对象检查 → 批准转 ECO
   │        └─ Object Management Record：BOM / Routing / Document / Material
   ▼
[执行变更] 各部门按 Change Number 改对象 → Complete change → Complete ECO → Release
   │        └─ Effectivity(日期/参数) 决定何时生效；Revision Level 打修订标识
   ▼
[生效后下游]
   ├─ 生产 BOM(Usage=生产) → MRP/计划订单/生产订单（Item Status 对生产相关才进）
   ├─ 成本 BOM(Usage=成本) → 成本核算
   ├─ Routing/Task List → 工序/工作中心/标准值
   └─ Where-used → 影响分析（受影响父项结构）
```

### 6.2 交接点表

| # | 交接点 | 上游对象 | 下游对象 | 交接内容 |
|---|---|---|---|---|
| H1 | 设计→结构 | Material Master / 设计 BOM | 生产 BOM（Usage=生产） | 组件与 Item Status 裁剪 [4] |
| H2 | 设计→文档 | 设计 | DIR | 图纸/规格版本与状态 [15] |
| H3 | 变更受理 | 需求/问题 | ECR（Change Master） | Change Type、对象清单 [2][7] |
| H4 | ECR→ECO | ECR | ECO | 批准、转单、对象检查结果 [8] |
| H5 | 变更执行 | ECO | BOM/Routing/Document | 按 Change Number 改对象、生成时间切片 [2][3] |
| H6 | 变更完成 | 变更对象 | ECO | 各对象 Complete change [9][10] |
| H7 | 放行 | ECO | 生效 | Complete ECO → Release [9][10] |
| H8 | 生效→计划 | 生产 BOM | MRP/计划订单 | valid-from/参数生效 + BOM status [6][11] |
| H9 | 结构→工艺 | BOM | Routing/Task List | 组件与工序匹配 [19] |
| H10 | 结构→成本 | 成本 BOM | 成本核算 | Item Status 对成本相关 [4][5] |
| H11 | 物料→结构 | Material Master | BOM Header/Item | 根物料与组件引用 [1][4] |
| H12 | 结构→影响分析 | BOM 展开结果 | Where-used | 反查父项 [17][18] |
| H13 | 配置→结构 | Class/Characteristic + Super BOM | 配置实例组件 | Object Dependencies 选件 [21] |

### 6.3 变更驱动的上下游

- 变更对象一旦 Release 并到生效日，生产 BOM 的新切片进入 MRP/生产订单；成本 BOM 的新切片进入成本核算。
- 变更可按用途**分级释放**：例如只把变更释放给成本口径、暂不释放给生产口径（Effectivity + 状态结合）。[P2 SAPinsider]
- 在途单据（已释放的计划订单/生产订单）使用展开时的快照，不会因后续 BOM 改版自动回冲——这是 SAP"文档/单据不回头"的基本假设。

### 6.4 BOM 展开到计划/生产/成本

- 只有 `BOM Status = active` 的 BOM 可参与 MRP 展开与计划订单释放。[6]
- 生产 BOM 中"对生产相关"的 Item 才进计划订单/相关需求/生产订单。[4][5]
- 成本 BOM 中"对成本相关"的 Item 才进成本核算。[4][5]

### 6.5 例外与回退

| 例外 | 处理 |
|---|---|
| 对象无法变更（Change impossible） | 主记录置 Lock，需修正后重走 [8] |
| 对象无需变更（Change unnecessary） | 从本次变更范围排除 [8] |
| Document 例外 | DIR 不设 Complete，走文档状态网络 [9][10][16] |
| 变更未到生效日 | 记录已存在但不参与展开，到 valid-from 才生效 [13] |

---

## 7. 状态机汇总

### 7.1 Change Master（ECR 阶段）

```
Created → Check request → (对象检查: Change possible / unnecessary / impossible)
        → Approved → Convert to ECO
```

### 7.2 Change Master（ECO 阶段）

```
ECO Created → 执行变更（各对象 Complete change）→ Complete ECO → Release change / Release order
```

### 7.3 Object Management Record 状态

| 状态 | 含义 |
|---|---|
| Change possible | 可变更 |
| Change unnecessary | 无需变更 |
| Change impossible | 不可变更（触发主记录 Lock） |
| Complete change | 对象变更完成（Document 例外） |

### 7.4 Document Status

可配置的多状态网络（前驱/后继），典型如 In Process → Released → Obsolete。[16]

### 7.5 BOM Status

| 值 | 含义 |
|---|---|
| 1/A | active：可 MRP 展开、可释放计划订单 [6] |
| 2/I | not active：不可处理 [6] |
| W | optional：可选激活 [6] |

---

## 8. 与本项目对象模型的映射与差距

> 现状依据：`spec-project-g4-engineering-bom-2026-11-03.md`（v1.5）。本项目现有 `engineering_change`（头）+ `engineering_change_line`（明细），`change_type ∈ {new, revise, obsolete}`，`item_structure.usage ∈ {engineering, production}`，差异实时计算、确认后写明细、`apply` 前校验。

### 8.1 对象映射

| SAP 对象 | 本项目对应 | 覆盖度 | 差距 |
|---|---|---|---|
| Material Master | 物料主数据（item） | ✅ | 无跨工厂/工厂级/分销链三级状态 |
| BOM Header（MAST） | `item_structure` 头 | ⚠️ | 无按变更号生成 Header 时间切片；无 BOM Status |
| BOM Item（STPO） | `item_structure_line` | ⚠️ | 无 Item Status（按 Usage 配置必填/可选/禁填） |
| BOM Usage（STLAN） | `usage ∈ {engineering, production}` | ✅ | 语义一致；本项目仅两值，SAP 可自定义多值 |
| BOM Status（STLST） | `item_structure.status='active'` | ⚠️ | 无 active/inactive/optional 三态语义 |
| Change Master / Change Number | `engineering_change` | ⚠️ | 有单据与状态机，但无对象管理记录、无 ECR/ECO 两段 |
| Change Type | `change_type ∈ {new,revise,obsolete}` | ⚠️ | 只是动作枚举，不是控制状态网络/审批的能力类型 |
| Object Management Record | 无（明细行承载） | ⚠️ | 无对象级状态（possible/unnecessary/impossible/complete） |
| Effectivity（日期/参数） | `valid_from/valid_to` + `effective_date` | ⚠️ | 只有日期；无参数生效（如序列号区间）、无 Alternative Dates |
| Revision Level | `item_structure.revision`（字段） | ❌ | 无独立修订级、无"同变更号仅一个修订级"约束 |
| DIR + Document Version | 无（或文档域外） | ❌ | 无文档主记录/版本/状态网络 |
| Routing / Task List | `work_definition`（工艺域） | ⚠️ | 本期不联动；无"始终带历史"的变更对象登记 |
| Class / Characteristic | 无 | ❌ | 无分类/特性 |
| Super BOM / Object Dependencies | 无 | ❌ | 无变式配置 |
| Where-used | 计划做只读影响预览（§6.8） | ⚠️ | 无单层/多层反查实现 |

### 8.2 能力差距（按优先级）

| 优先级 | 差距 | 影响 | 建议 |
|---|---|---|---|
| P0 | 无 ECR/ECO 两段与对象级状态 | 请求与执行混在一张单，缺少"先评估再执行"的门禁 | 保持现状态机即可，不建议照搬两段；用 in_review 承担评估 |
| P0 | 无"生效日/多单不交叉"校验 | 并行变更无法判定谁先生效 | 已有 §6.6 e1–e6，维持 |
| P1 | 无 Item Status（按 Usage 裁剪） | 工程行与生产行只靠结构区分，不能行级裁剪 | P2 评估，先在差异预览里体现 |
| P1 | 无 Where-used 影响分析实现 | 改子件不知道影响哪些父项 | 本期只读影响预览（AC-G4-9）已覆盖最小能力 |
| P1 | 无 BOM Header 时间切片 | 现有只切行有效期 | 现有 `item_structure` 单头 + 行有效期，P1 可接受；记录差异 |
| P2 | 无 Revision Level 独立语义 | `revision` 只是字段 | 不引入独立修订级（§14.2.1） |
| P2 | 无参数生效（序列号区间等） | 无法按序列号精确生效 | 不做；仅日期生效 |
| P2 | 无 DIR 版本/状态网络 | 文档变更不在本期范围 | 不做 |
| P3 | 无 Class/Variant Configuration | 无变式配置 | 不做 |

### 8.3 语义对齐要点

| SAP 语义 | 本项目当前语义 | 对齐建议 |
|---|---|---|
| Usage 并行多套结构 | `usage=engineering/production` 两套结构 | 方向一致，保留双份；长期可扩展多 Usage |
| Item Status 按 Usage 裁剪 | 无行级相关性 | 若引入，按 Usage 配置行级相关性，不硬编码 |
| Change Number 时间切片（含 Header） | 只切行有效期 | 短期保留单头；如需要再引入 Header 切片 |
| Revision Level 独立序列 | `revision` 字段 | 不引入；明确"revision 不等于 SAP Revision Level" |
| ECR→ECO→Complete→Release | draft→in_review→approved→applied | 不照搬两段；用 in_review 承担评估门禁 |
| 参数生效 | 仅日期生效 | 不做；如未来需要再评估 |

---

## 9. SAP vs Fusion 对比（对象模型视角）

| 维度 | SAP PLM（经典 ECM） | Oracle Fusion PLM | 本项目 G4 取向 |
|---|---|---|---|
| 结构区分方式 | BOM Usage 并行多套 + Item Status [4] | 单结构 + 类型（standard/model/option class/planning） | 沿用 usage 双值（贴近 SAP） |
| 版本/修订 | Revision Level 独立序列 + 变更号时间切片 [14] | Item Revision 组织内时间切片 [Fusion] | 不建独立修订，用行有效期 |
| 变更载体 | Change Master/Change Number + Object Management Record [2][3] | Change Order + Affected Object + Redline | `engineering_change` + line |
| 审批门禁 | ECR→ECO→Complete→Release [9][10] | Draft→Open→Approval→Scheduled→Completed | draft→in_review→approved→applied |
| 生效 | 日期 or 参数（序列号区间）+ Alternative Dates [11][12] | Effectivity 日期区间 | 日期区间 |
| 文档 | DIR + Document Version + Status 网络 [15][16] | Document + Relationships | 不做 |
| 工艺 | Routing/Task List（始终带历史）[19] | Work Definition | 不联动 |
| 变式配置 | Super BOM + Object Dependencies [21] | Configuration Modeling | 不做 |
| 影响分析 | Where-used（单/多层）[17][18] | Impact Analysis / Where Used | 只读影响预览 |

> 一句话差异：**SAP 用"多套 Usage 结构 + 变更号时间切片 + 对象级状态门禁"表达工程变更；Fusion 用"单结构 + 修订时间轴 + 变更单四件套"；本项目选了更轻的"双 Usage + 行有效期 + 单状态机"。**

---

## 10. 设计决策与风险

| # | 决策/风险 | 说明 | 建议 |
|---|---|---|---|
| D1 | 是否照搬 ECR/ECO 两段 | SAP 两段用于"请求→执行"分离 | 不照搬；用 `in_review` 承担评估门禁 |
| D2 | 是否引入 Item Status | SAP 靠行级相关性裁剪 EBOM/MBOM | P2 再评估；先不建 |
| D3 | 是否引入 Header 时间切片 | SAP Header 也切片 | 不引入；现单头 + 行有效期可接受 |
| D4 | 是否引入 Revision Level | SAP 为独立序列 | 不引入；避免与 `revision` 混淆 |
| D5 | 是否支持参数生效 | SAP 支持序列号区间等 | 不做；仅日期生效 |
| D6 | Usage 是否扩展多值 | SAP 可自定义多 Usage | 短期两值；扩展点保留 |
| D7 | 影响分析粒度 | SAP 单层/多层 where-used | 本期只读预览，后续可加多层 |
| D8 | 文档变更是否联动 | SAP DIR 独立版本/状态 | 不做；文档域另行评估 |

---

## 11. 待验证清单

- [ ] S/4HANA 现代 **BOM Version / Manage BOM Versions** 的对象与生效规则是否等价于经典的"变更号时间切片"。[unverified]
- [ ] S/4HANA Fiori **Manage Change Master** 是否完全等价经典 `CC01`（事务层对象是否仍是 AENNR）。[unverified]
- [ ] S/4HANA 是否新增 **Change Record / Change Type** 对象（相对经典 ECM 的演进）。[unverified]
- [ ] Object Type 的 `active / locked / management record required / generated` 指示符在各版本中的配置位置差异。
- [ ] Alternative Dates 与参数生效（SERNR）同时使用时的优先级规则。
- [ ] Revision Level 与"变更号时间切片"在 BOM 展示上的交互（是否必须成对出现）。
- [ ] BOM Item Status 在 S/4HANA 中是否增加了新的相关性维度。
- [ ] 经典 ECM 在 S/4HANA 中是否仍以相同表（MAST/STPO）存储，还是改为新的 BOM 版本表。

---

## 12. 来源

### P0 — SAP 官方产品页

1. [SAP Product Lifecycle Management（PLM）产品页](https://www.sap.com/products/scm/plm-r-d-engineering.html) — 能力：Product development、Integrated product development、Engineering control center、Product lifecycle costing；数字线程；与 ERP 开箱集成。

### P1 — SAP Help 经典文档（`help.freedsap.com` 镜像，R/3 4.7）

2. [Change Master Records](https://help.freedsap.com/ENHELPhtml/PPBDBOM/ChangeMasterRecords.html) — Change Master 构成：Initial Screen、Change Header、Object Types、Object sub-types、Alternative Dates、Object management records、Status Management、Effectivity Data。
3. [Transaction Processing Using an ECR](https://help.freedsap.com/ENHELPhtml/PPBDBOM/TransactionProcessingUsinganECR.html) — ECR = 带 change type 的 change master；change type 控制状态网络；可定义 approval procedure/user status/workflow；未转 ECO 前不能处理变更对象。
4. [Engineering Change Management in Document Management](https://help.freedsap.com/ENHELPhtml/CADMS/EngineeringChangeManagementinDo1.html) — 变更对象（BOM/routing/document）汇总到 change master；按 change number 改对象生成新数据记录；change number 与 document version 一对一；需 object type active、未 locked、存在 object management record。
5. [Engineering Change Requests (ECRs)](https://help.freedsap.com/ENHELPhtml/CADMS/EngineeringChangeRequestsECRs1.html) — ECR 按 change type 控制流程；未批准并转 ECO 前不能处理文档。
6. [Checking a Document and Converting](https://help.freedsap.com/ENHELPhtml/CADMS/CheckingaDocumentandConvertinga1.html) — ECR 状态 Check request；对象级状态 Change possible / Change unnecessary / Change impossible；Change impossible 置 Lock；批准转 ECO 后才能编辑变更对象。
7. [Changing a Document and Completing](https://help.freedsap.com/ENHELPhtml/CADMS/ChangingaDocumentandCompletinga1.html) — 对象改完设 Complete change；全部 Complete 后才能 Complete ECO；再 Release change/Release order；DIR 不设 Complete。
8. [Effectivity](https://help.freedsap.com/ENHELPhtml/PPBDBOM/Effectivity.html) — 两种 effectivity type：time period、serial number range；change master 决定日期生效或参数生效。
9. [Using Parameters to Define Effectivity](https://help.freedsap.com/ENHELPhtml/PPBDBOM/UsingParameterstoDefineEffectivi.html) — 可由 effectivity type（如 SERNR）定义精确生效条件。
10. [BOM Usage](https://help.freedsap.com/ENHELPhtml/PPBDBOM/BOMUsage.html) — BOM usage 定义使用领域（设计/生产/成本等），各自独立内部 BOM 号。
11. [BOM Usage as a Special View on a BOM](https://help.freedsap.com/ENHELPhtml/PPBDBOM/BOMUsageasaSpecialViewonaBOM.html) — 不同 Usage 是对同一产品的不同视图。
12. [Defining the Item Status with the BOM Usage](https://help.freedsap.com/ENHELPhtml/PPBDBOM/DefiningtheItemStatuswiththeBOMU.html) — item status 由 usage 配置必填/可选/禁填（engineering/production/costing/sales/PM/spare part）。
13. [BOM Usage and Material Type](https://help.freedsap.com/ENHELPhtml/PPBDBOM/BOMUsageandMaterialType.html) — 设计 BOM 含全部组件，生产 BOM 只含生产相关，成本 BOM 只含成本相关。
14. [Changing a BOM Header](https://help.freedsap.com/ENHELPhtml/PPBDBOM/ChangingaBOMHeader.html) — 带 change number 改 header，旧值保留生成新记录；示例有效期 14.05.1998–01.07.1998 与新记录 01.07.1998–31.12.9999；按全有效期显示可见两条。
15. [Revision Levels](https://help.freedsap.com/ENHELPhtml/PPBDBOM/RevisionLevels.html) — revision level 分配给特定 change status；需 object type active + management record；同一 change number 只能分配一个 revision level；示例 AA/BB/CC。
16. [Working with History（Routing）](https://help.freedsap.com/ENHELPhtml/PPBDRTG/WorkingwithHistory.html) — routing 始终带历史；对象类型要求；初始 change status 至 9999-12-31；改已有对象生成新 change status。
17. [Document Info Record](https://help.freedsap.com/ENHELPhtml/CADMS/DocumentInfoRecord1.html) — DIR 是文档主记录；关键字段 document number/type/part/version；描述性/控制性/原件/自动复制数据。
18. [Status Management（Document）](https://help.freedsap.com/ENHELPhtml/CADMS/StatusManagement1.html) — 文档状态可定义多状态与前驱/后继状态网络。
19. [Where-Used List for a Material](https://help.freedsap.com/ENHELPhtml/PPBDBOM/Where-UsedListforaMaterial.html) — 物料单层/多层 where-used。
20. [Displaying a Where-Used List from a BOM](https://help.freedsap.com/ENHELPhtml/PPBDBOM/DisplayingaWhere-UsedListfromaBO.html) — 从 BOM 展开结果反查所有使用该组件的 BOM。
21. [Working with Configurable BOMs](https://help.freedsap.com/ENHELPhtml/PPBDBOM/WorkingwithConfigurableBOMs.html) — super BOM 含全部变式共用件+可选件；object dependencies 定义选择条件。
22. [Classification Data](https://help.freedsap.com/ENHELPhtml/PPBDBOM/ClassificationData.html) — class type 200 物料/300 变式/201 文档；物料 item 对象类型决定 class type。

### P2 — 字段解释 / 实践文章（交叉印证）

23. [SAP Data Sheet: STLAN（BOM Usage）](https://www.sapdatasheet.org/abap/dtel/stlan.html) — BOM Usage 定义 BOM 可用领域；生产 BOM 组件进入计划订单/相关需求/生产订单；成本 BOM 用于成本核算。
24. [SAP Data Sheet: STLST（BOM Status）](https://www.sapdatasheet.org/abap/dtel/stlst.html) — 1/A active、2/I not active、W optional。
25. [SAPinsider: Customize Your Logistics and Finance Processes by Changing Production Master Data with ECM](https://sapinsider.org/articles/customize-your-logistics-and-finance-processes-by-changing-production-master-data-with-ecm/) — ECM 用 effectivity date 保留历史；可按用途释放；变更前后状态保存两次，change master 长期可追溯。
26. [Mars PLM: EBOM vs MBOM](https://www.marsplm.com/blog/ebom-vs-mbom-key-differences-and-how-to-synchronize-them-in-sap) — SAP 中 MBOM 对应 production BOM（仅辅助理解，不作主证据）。
27. [Guru99: Create Change Routing SAP PP](https://guru99.com/create-change-routing-sap-pp.html) — routing header/sequence/operation 结构（辅助）。
28. [LearnToSAP: PP Error Page 2](https://www.learntosap.com/pperrorpage2.html) — cross-plant / plant-specific / distribution chain material status（辅助）。
29. [Netray: SAP BOM Usage and Status Reference](https://netray.co/tools/sap-bom-usage-and-status-reference) — 01 active / 02 inactive（辅助）。