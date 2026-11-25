# Oracle 仓储管理（WMS）功能研究：能力全景、关键机制与平台映射

> 版本 v1.0 · 2026-11-23 · 性质：只读研究（不含代码改动、不提交）
> 范围：以 **Oracle Fusion Cloud Warehouse Management**（下称 Fusion WMS，产品文档中亦称 Oracle Warehouse Management Cloud）为主；**Oracle EBS Warehouse Management** 作对照基线；**Oracle Fusion Cloud Inventory Management** 作为"边界参照"（说明哪些能力不属于 WMS）。
> 证据口径：Oracle 官方文档（docs.oracle.com / oracle.com）优先；产品手册、在线帮助与 Oracle University 考纲交叉验证。置信度分档：〔高〕官方文档直述；〔中〕官方文档目录级/多处二手一致；〔低〕未核实。
> 关联文档：[reservation-oracle-vs-sap-2026-11-05.md](file:///d:/filework/excel-to-diagram/docs/specs/reservation-oracle-vs-sap-2026-11-05.md)、[research-eam-vendors-benchmark-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-eam-vendors-benchmark-2026-11-22.md)、**深入篇** [research-fusion-wms-deep-dive-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md)、**SAP 对照篇** [research-sap-ewm-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-ewm-2026-11-23.md)、[location.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/location.yaml)、[handling_unit.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/handling_unit.yaml)

---

## 0. 结论摘要

| # | 结论 | 对平台的直接影响 |
|---|---|---|
| 1 | Oracle 生态里至少有**三个**常被混称的"WMS"：EBS WMS（按库位/规则引擎的场内执行）、Fusion Inventory Management（预留-拣货波次-发运确认）、Fusion WMS（独立的高级仓储执行云）。三者职责不同，不能当成一个产品研究。[cite:1][cite:6][cite:7] | 先定平台边界：本项目定位应等价于"Fusion Inventory + 轻量 WMS"，不追求 Fusion WMS 全量 |
| 2 | Fusion WMS 的对象主轴是**三轴正交**：包装容器（LPN）× 库位（Location）× 库存状态/锁码（Status & Lock Code）。库存数量永远挂在"LPN+库位+状态"的组合上。〔高〕[cite:1][cite:4] | 本项目 [handling_unit.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/handling_unit.yaml) 已有 LPN 层，但**库存余额不挂 HU**（设计口径 H5），与 Oracle 的"数量必在 LPN 上"是两套哲学，需显式写明取舍 |
| 3 | 上架不是"选一个空库位"，而是**四个配置件装配**：Putaway Type（去向策略）× Location Size Type（库位容量档）× Putaway Rules（约束）× Priorities（优先级），再加"建议上架/例外上架"两条人工回退路径。〔高〕[cite:1][cite:4] | 平台缺上架域；最小可落地的是"物料→目标区"映射 + 优先级 + 建议库位，不做完整规则引擎 |
| 4 | 波次（Wave）本质是**一条装配线**：Wave Search（选单）→ Allocation Mode Sequence（选库存与分配粒度）→ Task Creation Template（切任务）→ Wave Template（装配）。〔高〕[cite:5] | 平台无波次对象；若要补，应按这四段拆，而不是做一个"波次号+状态"的空壳 |
| 5 | 分配算法是**九种排序枚举**（FIFO/LIFO/FEFO/LEFO/数量升降/库位升降序），FIFO 同时兼容效期单；分配粒度是 Units/Packs/Cases/LPN 四级。〔高〕[cite:5] | 平台 [batch_selection_policy.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batch_selection_policy.yaml) 已覆盖批次维度排序，缺"库位/数量/容器粒度"三个维度 |
| 6 | 任务（Task）是 WMS 的执行原子：拣货、补货、上架、移库、盘点全部落成 Task，并可按 Ordering Criteria（断点）与 Selection Criteria（条件）切分。〔高〕[cite:5] | 平台已有通用任务引擎（[task.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task.yaml)），可直接复用，但需定义 WMS 任务类型集与"弱引用业务单据"的挂接约定 |
| 7 | 补货是**四模式并存**：波次补货、反应式（紧急）补货、上下限主动补货、多层补货（MLR）；并带容积/重量与尺寸校验（Random/Height/Exact 三档匹配）。〔高〕[cite:1][cite:14] | 平台无补货对象；P1 只做"上下限 + 波次需求驱动"两模式 |
| 8 | 盘点在 Oracle 是"**任务生成模板 + 审批规则 + 例外场景**"三件套，不是一张盘点单；26B 起用生成式 AI 对差异做摘要。〔中高〕[cite:1][cite:10][cite:15] | 平台 [inventory_count.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_count.yaml) 已有全盘/循环盘点共用单据，缺"选品规则/审批阈值" |
| 9 | 追溯链完整度取决于**批次/效期/序列号/召回**四层，其中 Recall Control（召回）是独立控制点，不只是查询。〔高〕[cite:1][cite:4] | 平台有 batches / serial_number，缺"召回"这一业务动作 |
| 10 | Fusion WMS 近年增量集中在**AI Agent + 移动/Redwood UI + 自动化设备（MHE）集成**，而非新业务对象。〔中高〕[cite:9][cite:11][cite:12] | 平台不必跟进 AI 外壳；应跟进"任务/设备可插拔"的架构分层 |

**一句话裁决**：Oracle 的 WMS 是"**配置装配 + 任务驱动 + 三轴库存**"的场内执行系统；本项目的库存模型（事件溯源 + 余额投影）与其并不冲突，真正的差距在**库内执行域**（上架/波次/拣选/补货/库位物理属性），而不在库存账务本身。

---

## 1. 三个"Oracle WMS"先分清

### 1.1 产品谱系

| 名称 | 定位 | 部署/形态 | 库存粒度 | 证据 |
|---|---|---|---|---|
| **Oracle EBS Warehouse Management** | EBS Inventory 之上的场内执行模块：规则引擎、任务分派、LPN、波次拣货、控制板 | 本地 EBS | 子库存 + 库位 + LPN | 〔高〕[cite:6] |
| **Oracle Fusion Cloud Inventory Management** | Fusion SCM 的库存主体：收货、预留、拣货波次、拣货确认、发运确认 | Fusion 云 | 组织 + 子库存 + 库位 + 批次/序列 | 〔高〕[cite:7] |
| **Oracle Fusion Cloud Warehouse Management** | 独立的高级 WMS：LPN 全流程、波次/任务、上架/补货、增值服务、场地与月台、包裹/LTL 发运 | Fusion 云（可与 Inventory/OM/TM 集成） | LPN + 库位 + 状态 | 〔高〕[cite:1][cite:2][cite:3] |

### 1.2 边界：什么在 Inventory 做，什么在 WMS 做

Fusion Inventory 的标准出库链路是：销售订单 → 产生**移动请求（movement request）** → 拣货波次（Pick Wave）→ 分配库存（按**拣货规则**）→ 打印拣货单（按**拣货单分组规则**）→ 拣货确认（成品从库存子库存移到**暂存子库存**，且一个拣货波次只允许一个暂存子库存）→ 发运确认（Ship Confirm，需选发运确认规则）。〔高〕[cite:7]

这说明三件事：

1. Inventory 已经能完成"预留—拣货—发运"的**单据闭环**，但**拣货是粗粒度的**（拣货单 + 暂存子库存），没有库位级任务指引。
2. WMS 的价值在于把"拣货单"下沉为"**库位级任务 + 容器级移动**"，并加入上架、补货、盘点、增值服务等库内作业。
3. 两者共用同一套主数据（组织/物料/库位/LPN），不是两套库存。

### 1.3 对本项目的判断

本项目现行能力（预留 [inventory_reservation.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_reservation.yaml)、发运 [shipment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shipment.yaml) 的 `stage`=拣货确认、库存事务 [inventory_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_transaction.yaml)）**已经等价于 Fusion Inventory 的那条链路**，而不是 Fusion WMS。研究 Fusion WMS 的意义是：**补库内执行域**，而不是替换现有库存账务。

---

## 2. 功能域全景

Fusion WMS 官方帮助的功能分区为：系统概览/集成、Inbound、Outbound、Inventory Management、Extra Configuration、Appendix（状态定义）。〔高〕[cite:1][cite:4]

| # | 功能域 | Oracle 主要载体 | 核心对象 | 置信度 |
|---|---|---|---|---|
| 1 | 入库收货 | PO、ASN（IB Shipment）、Load、Appointment、Trailer | PO / ASN / Load / Receipt | 〔高〕[cite:1] |
| 2 | 上架 | System Directed Putaway、Suggested Putaway、Putaway Type/Rules/Priorities、Location Size Type | Putaway 配置 + 任务 | 〔高〕[cite:1][cite:4] |
| 3 | 越库 | Cross Dock Management（收货即分流到出库） | 越库配置 + LPN | 〔高〕[cite:1][cite:3] |
| 4 | 容器与库存 | IBLPN / OBLPN、LPN 合并拆分、锁码、原因码、库存历史 | LPN / Lock Code / Reason Code | 〔高〕[cite:1][cite:4] |
| 5 | 库位主数据 | Location Master、Task Zone、库位尺寸类型 | Location / Zone | 〔高〕[cite:1][cite:4] |
| 6 | 补货 | 补货模板、波次补货、反应式补货、多层补货（MLR） | Replenishment Template / Task | 〔高〕[cite:1][cite:4] |
| 7 | 盘点 | Cycle Count 任务创建模板、审批规则、例外场景 | Count Task / Adjustment | 〔高〕[cite:1][cite:15] |
| 8 | 波次与拣选 | Wave Search / Allocation Mode / Task Creation / Wave Template；Non-cubed / Zone / Cubed Picking | Wave / Task | 〔高〕[cite:5] |
| 9 | 包装与发运 | Pack with Wave、Autopack、出库复核（Outbound Audit）、LTL 装载、包裹面单 | OBLPN / Load / Manifest | 〔高〕[cite:1][cite:4] |
| 10 | 追溯 | Lot（批次）、Expiration（效期）、Serial Number、Recall Control | Lot / Serial / Recall | 〔高〕[cite:1][cite:4] |
| 11 | 增值服务与齐套 | VAS（贴标/再加工）、Kitting / De-kitting（借工单 + 波次） | Work Order / Kit | 〔高〕[cite:1][cite:3] |
| 12 | 场地与预约 | Yard Management、Dock Appointment | Trailer / Appointment / Door | 〔高〕[cite:3] |
| 13 | 门店配送 | Put-to-Store、Store-based Waving、Cross-dock | Store Distribution | 〔中〕[cite:3] |
| 14 | 集成与智能 | 集成框架（输入/输出接口）、REST API、AI Agent（波次研究、运营工作台、执行指挥中心） | Interface / Agent | 〔高〕[cite:1][cite:9][cite:11][cite:12] |

### 2.1 入库域的三个要点

1. **收货路由三档**（EBS 口径）：Direct（收即入库）、Standard（先收后入库）、Inspection（收—检—入库）。〔高〕[cite:6][cite:8]
2. **ASN 是效率工具也是校验工具**：按整载收货、免逐行录入；配合 ASN Verification 做差异核对。〔高〕[cite:1]
3. **收货即决策**：库存不足时系统可建议"直接越库"而非上架，收货与出库在同一次物理动作里衔接。〔高〕[cite:6]

### 2.2 出库域的链路

订单接入 → 波次（选单/分配/切任务）→ 拣选（三种拣选模式）→ 包装（可与波次合并）→ 出库复核 → 装车/面单 → 发运确认。每一段都可产生独立任务与例外处理（如 Pack and Hold）。〔高〕[cite:1][cite:4]

### 2.3 库存形态：可用/不可用二分

Fusion WMS 把库存显式分为 **Available/Allocatable**（可分配）与 **Unavailable/Unallocatable**（不可分配），不可分配的原因由状态与锁码表达。〔高〕[cite:4]

这一点对"ATP/可承诺量"很关键：**"有库存"与"能分配"是两个口径**，与 SAP 的"检查范围"、Oracle Inventory 的 ATR 是同一思想的不同实现。

---

## 3. 关键机制深挖

### 3.1 三轴库存：LPN × 库位 × 状态/锁码

| 轴 | Oracle 表达 | 关键约束 |
|---|---|---|
| 容器 | IBLPN（入库容器）/ OBLPN（出库容器）；LPN 可合并、拆分、改属性；LPN 有独立状态 | 数量必须落在某个 LPN 上；出库容器由拣货/包装产生 |
| 库位 | Location Master 分库位类型（收货/暂存/存储/拣货/月台等）；可配 Task Zone（任务区域） | 库位有尺寸类型，参与上架/补货的容量匹配 |
| 状态 | 库存状态 + **Lock Code（可叠加多个锁码）** + Reason Code（变动原因） | 锁码是"额外禁令"，状态是"可用性基本盘"；两者分离 |

〔高〕[cite:1][cite:4]

**设计含义**：Oracle 的"锁码"允许**多码叠加**（例如同时因质量待检、客户独占、召回被锁），而"库存状态"是枚举。若只做单一状态字段，会丢失"多因叠加"的表达力。

### 3.2 上架：四个配置件 + 两条回退

Oracle 的上架配置入口包括 Putaway Types、Location Size Types、Putaway Rules、Putaway Priorities、System Directed Putaway、Suggested Putaway 与 Directed Putaway–Exception（含"拆分 LPN 到活动库位"）。〔高〕[cite:1][cite:4][cite:13]

| 配置件 | 作用 |
|---|---|
| **Putaway Type** | 定义"这类货该去哪一类库位"，可按物料/物料类指定；也用于任务选择条件 |
| **Location Size Type** | 库位容量档，用于匹配"货的尺寸/容量"与"位的容量" |
| **Putaway Rules** | 约束与排序条件（区域、容量、混存限制等） |
| **Putaway Priorities** | 多规则命中时的优先级裁决 |
| **System Directed Putaway** | 系统直接给目标库位（默认路径） |
| **Suggested Putaway / Directed Putaway – Exception** | 建议库位供人工确认；例外时可拆 LPN 到活动库位 |

〔高〕[cite:1][cite:4]

**要点**：上架是"**先分类、再匹配容量、再按优先级排序**"，不是自由选位。例外路径（建议/拆分/任意存储位）是必需的运维出口，否则一旦规则无解就会卡死作业。

### 3.3 波次：一条四段装配线

| 段 | 对象 | 作用 | 关键参数 |
|---|---|---|---|
| 1 | **Wave Search Template** | 选哪些订单进波次 | 订单属性/自定义属性 A/B/C、优先级、承运人、路线等 |
| 2 | **Allocation Mode Sequence** | 从哪类库位取货、按什么粒度分配、分配后如何分布 | 库位类型序列（Reserve / Active）、Allocation UOM（Units/Packs/Cases/LPN）、Distribution 模式（Residuals OK / No Residuals / Consolidate and Distribute / No Distribution）、MHE 系统 |
| 3 | **Task Creation Template** | 把分配结果切成任务 | Task Type 序列、Destination Zone、Priority、held 标记、Ordering Criteria（断点，如每单/每托盘切一任务）、Selection Criteria（条件，如仅某 Putaway Type 的 SKU） |
| 4 | **Wave Template** | 装配前三个模板并定分配算法 | Allocation Method、Cubing、OB LPN Type、Location Size Type、Cancel Unallocated、Routing Mode |

〔高〕[cite:5]

**九种分配算法**（Wave Template 的 Allocation Method）：FIFO、LIFO、FEFO、LEFO、Quantity Descending、Quantity Ascending、Location Descending、Location Ascending；其中 FIFO 同时兼容带效期的订单（即 FIFO 会考虑效期）。〔高〕[cite:5]

**任务类型（Task Type）** 是波次与作业的接缝，官方列出的典型值包括：`FULL-CONTAINER`（整箱/整 LPN 拉取）、`LPNUNITS`/`LPNPACKS`/`LPNCASES`（按单位/内包装/箱分配）、`DISTRIBUTE-LPN`、`LPNMOVE`、`INTERNAL-PICK`（如上架的内部移动）、`REPLEN-CASES`/`REPLEN-LPN`/`CONSOL_REPLEN`（补货）、`PICK_CART`、`PLTMV_AUTOPK`（托盘）等。〔高〕[cite:5]

**设计含义**：波次不是一个"批次号"，而是**选单/选货/切活三段配置的组合实例**。只做"波次头 + 状态"而不做这三段配置，等于把最难的分配与切分逻辑硬编码。

### 3.4 拣选—包装—发运

| 环节 | Oracle 做法 | 备注 |
|---|---|---|
| 拣选模式 | Non-cubed（按单位/箱，不装箱计算）、Zone（按区域分工）、Cubed（带体积/重量装箱） | 由波次的 Allocation UOM 与 Cubing 配置决定 |
| 包装 | Pack with Wave（拣货即入出库容器）、Autopack（自动装 OBLPN）、Direct Allocation、Repack 模块 | 包装可后置也可与波次合并 |
| 出库复核 | Outbound Audit Rules + RF 复核，按规则抽检 | 控制错发 |
| 装载与发运 | LTL 装载/卸货/停靠点、Pack and Hold、包裹面单（Parcel Manifest）、多件配置、干冰配置 | 与运输系统（OTM）衔接 |

〔高〕[cite:1][cite:4]

### 3.5 补货：四模式 + 三层校验

| 模式 | 触发 | 说明 |
|---|---|---|
| 波次补货 | 波次分配后发现拣货位不足 | 与波次同批生成任务 |
| 反应式（紧急）补货 | 拣货位低于阈值即时触发 | 支持重量/容量校验 |
| 上下限主动补货 | 最小/最大库存水位 | 模板驱动 |
| 多层补货（MLR） | 储备区 → 中间层 → 拣货位 | 用 Wave Template + Task Zone Movement + Wave Group 编排 |

〔高〕[cite:1][cite:4]

**容量校验**：补货与上架的关键尺寸支持三种匹配逻辑——`RANDOM MATCH`（0/空）、`HEIGHT MATCH`（1）、`EXACT MATCH`（2）。〔高〕[cite:14]

### 3.6 盘点与追溯

| 能力 | Oracle 做法 | 置信度 |
|---|---|---|
| 循环盘点任务生成 | 用 **Task Creation Template（CC 类型）** 生成盘点任务；可配创建类型与例外场景 | 〔高〕[cite:1] |
| 审批 | **Cycle Count Approval Rule**：按差异阈值决定是否需要审批 | 〔高〕[cite:1] |
| 差异处理 | Pending Cycle Count Adjustment 界面；26B 起用生成式 AI 生成差异摘要（数量、批次、序列、属性不匹配） | 〔中高〕[cite:10] |
| 批次/效期 | Lot 强制、效期强制、收货时录入效期、FEFO 依赖效期字段 | 〔高〕[cite:1][cite:4] |
| 序列号 | 序列号库存视图 + 历史视图 + 独立序列事务 | 〔高〕[cite:1] |
| 召回 | **Recall Control** 独立控制点：按批次/序列批量锁定并追踪 | 〔高〕[cite:1] |

### 3.7 集成与智能（26A–26D 增量）

| 版本 | 增量 | 性质 |
|---|---|---|
| 26A | 3 个预置 AI Agent，含 **Wave Research Advisor**（分析波次执行结果、定位根因、给建议） | 分析型，不改业务对象 |
| 26B | **Warehouse Operations Workspace**（跨库存/入库/出库/人力的运营工作台，见 Oracle 26B 供应链发布说明）；盘点差异 AI 摘要 | 工作台型 |
| 26D | **Warehouse Execution Command Center**（按履约阶段分 Agent，含波次分析） | 指挥中心型 |

〔中高〕[cite:9][cite:11][cite:12]

**判断**：这些增量都建立在"任务/波次/盘点数据已结构化"的前提上——**AI 是消费层，不是数据层**。平台若跳过数据层直接做 AI 壳，没有价值。

---

## 4. 平台映射

### 4.1 对象映射矩阵

| Oracle 概念 | 本项目对象 | 状态 | 说明 |
|---|---|---|---|
| LPN / IBLPN / OBLPN | [handling_unit.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/handling_unit.yaml) + [handling_unit_item.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/handling_unit_item.yaml) + [hu_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/hu_transaction.yaml) | **B 部分** | 有单父+冗余根、sealed/shipped/void 状态；缺"入库/出库"方向性区分，缺锁码叠加 |
| Location（含类型/区域） | [location.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/location.yaml)（site/warehouse/zone/bin） | **A 结构 / B 属性** | 树结构完整；bin 的容积/承重/温区/混存/ABC/拣货顺序**明确留待机制补齐**（见文件头 W12） |
| Item Master | [items.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/items.yaml) | **A** | 含 `serial_tracked`；批次由 batches 承载 |
| PO / ASN / Receipt | [purchase_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/purchase_order.yaml)、[receipt.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt.yaml)、[receipt_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt_line.yaml) | **A（无 ASN）** | 有收货单；无 ASN/Load/Trailer/Appointment |
| Directed Putaway | — | **C 缺失** | 仅有到库位的库存事务，无上架策略与建议库位 |
| Wave（四段装配） | — | **C 缺失** | 无波次对象 |
| Pick Task | [shipment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shipment.yaml) 的 `stage`（拣货确认） | **B 粗粒度** | 状态级拣货，无任务、无库位指引、无容器指引 |
| Pack / OBLPN | [shipment_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shipment_line.yaml) 的 `hu_no`（整箱发运） | **B 粗粒度** | 可整箱发运（HU 须 sealed），无装箱/合并/拆箱作业 |
| Ship Confirm | [shipment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shipment.yaml)（`draft→released→staged→shipped→delivered→closed`） | **A** | 已闭环 |
| Replenishment | — | **C 缺失** | 无补货单据/任务 |
| Cycle Count | [inventory_count.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_count.yaml) + [inventory_count_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_count_line.yaml) | **B 部分** | 全盘/循环共用、有快照与差异过账；缺"选品任务生成模板"与"审批阈值规则" |
| Lot / Expiry / Serial | [batches.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batches.yaml)、[serial_number.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/serial_number.yaml)、[batch_selection_policy.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batch_selection_policy.yaml) | **A** | 批次选择策略已支持按范围/优先级声明规则 |
| Recall Control | — | **C 缺失** | 无召回动作与批量锁定 |
| Cross Dock | — | **C 缺失** | — |
| VAS / Kitting | [work_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/work_order.yaml)、[work_definition.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/work_definition.yaml) | **C（可借道）** | 无 VAS 单据；齐套可用工单近似表达 |
| Yard / Dock Appointment | — | **C 缺失** | — |
| Task（执行原子） | [task.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task.yaml)、[task_template.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task_template.yaml)、[task_run.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task_run.yaml) | **A（通用）** | 已有 11 态任务引擎；尚未定义 WMS 任务类型与挂接约定 |
| Inventory Status / Lock Code | [inventory_balance.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_balance.yaml) 的 `stock_status`（唯一键之一） | **B 部分** | 有状态维度；**锁码叠加**无载体 |
| Inventory Transaction | [inventory_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_transaction.yaml) | **A** | 事务为真相，类型含 RCV_PO/RCV_TO/ISSUE_TO_SHIP/OPENING/REVERSAL |
| **Allocation Rule** | [allocation_rule.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/allocation_rule.yaml) | **⚠️ 同名异义** | 本项目是**财务分摊规则**（把金额摊到多行），与 WMS 的库存分配**不是同一概念**，禁止混用 |

### 4.2 覆盖度分级

| 等级 | 含义 | 对象 |
|---|---|---|
| **A 已覆盖** | 语义等价，可直接用 | 发运确认、库存事务、批次/序列、任务引擎、组织/物料/库位主数据 |
| **B 部分** | 有骨架，缺关键能力 | LPN（缺方向性/锁码）、库位（缺物理属性）、拣货（只有状态）、包装（只有整箱）、盘点（缺选品规则/审批） |
| **C 缺失** | 无对应对象 | 上架、波次、补货、越库、召回、VAS、场地预约 |

### 4.3 三个架构层面的判断

1. **库存账务不需要改。** 本项目"事务是真相、余额是投影"与 Oracle 的"LPN+库位+状态"并不冲突：Oracle 把数量切得更细（多一个 LPN 轴），本项目把数量记在 `(org, location, item, batch, stock_status)` 上。若未来要支持 LPN 级拣选，只需在事务上增加 `hu_id` 可选维度，不必推翻余额模型。**但必须显式决策**：是否让库存余额支持 HU 级（这是产品口径问题，不是技术问题）。
2. **任务引擎是最大的复用点。** Oracle 的 Task 与本项目 [task.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task.yaml) 语义高度一致（领取、执行、阻塞、完成、取消、优先级）。建议**不新建 WMS 任务表**，而是定义 `task.type ∈ {putaway, pick, replen, count, move}` + 弱引用约定（body 里存 `{shipment_line_id, location_id, hu_id}`）。
3. **波次不要做成"单据"。** Oracle 的波次是"配置装配 + 任务集合"，若本项目做成一张带状态的单据，会把选单/分配/切任务三段逻辑硬编码进服务层，后续无法配置。**要么不做，要么按四段配置做。**

---

## 5. 差距与建议

> 优先级：P0 = 建模正确性/前置依赖；P1 = 可用性；P2 = 可延后。

| # | 建议 | 优先级 | 理由 | 代价 |
|---|---|---|---|---|
| R1 | **显式声明平台边界**：定位为"Fusion Inventory 等价 + 轻量库内执行"，不追求 Fusion WMS 全量 | P0 | 三个 Oracle 产品混谈会导致范围失控；写清边界可挡掉 80% 的范围蔓延 | 0 代码，改文档 |
| R2 | **补库位物理属性**：bin 的容积/承重/温区/混存规则/ABC/拣货顺序（pick_sequence） | P0 | 上架、补货、拣选三条链路的**共同前置**；现在三者都因缺这组字段无法落地（location.yaml 已标注待机制） | 1 次迁移 + 类型驱动字段机制（W12 遗留） |
| R3 | **决策并记录"库存余额是否挂 HU"** | P0 | 这是分水岭：不挂则拣选只能到库位级；挂则余额表键与事务需扩维 | 0 代码（决策文档），后续按决策实施 |
| R4 | **定义 WMS 任务类型集**（putaway/pick/replen/count/move），复用 [task.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task.yaml) | P1 | 有了任务类型，上架/拣货/补货才有执行载体；避免新建第 4 套任务表 | 枚举 + 服务约 + 弱引用规范 |
| R5 | **上架最小集**：Putaway Type（物料/类别→目标区）+ 优先级 + 建议库位 + 例外指定 | P1 | 不引入完整规则引擎（Oracle 的规则引擎是重配置），只覆盖"分类 + 选位" | 1–2 个配置对象 + 一个建议服务 |
| R6 | **波次最小集**：Wave（选单条件 + 分配算法 + 切任务）+ Wave Template | P1 | 出库效率的核心；但必须按"选单/分配/切任务"三段设计，拒绝"波次头+状态"空壳 | 2–3 个对象 + 生成服务 |
| R7 | **补货最小集**：上下限主动补货 + 波次需求驱动 | P1 | 反应式与 MLR 可延后；先解决"拣货位空了怎么办" | 1 个补货配置 + 任务生成 |
| R8 | **锁码（Lock Code）作为多对多，而非再扩一个状态枚举** | P1 | Oracle 明确锁码可叠加、与库存状态分离；用单枚举会丢失"多因叠加" | 关联表 + 可用量查询口径 |
| R9 | **盘点补"选品任务生成模板 + 差异审批阈值"** | P1 | 现有盘点单只能手工建；Oracle 的循环盘点靠模板自动生成任务 | 1 个模板对象 + 审批规则 |
| R10 | **召回（Recall）作为独立动作** | P2 | 合规场景（食品/医药/汽车）需要"按批次/序列批量锁定 + 溯源"；目前只能靠调整单逐条处理 | 1 个动作 + 批量锁定服务 |
| R11 | **不做**波次优化算法、立方体装箱（Cubing）、包裹面单/LTL 装载、场地与月台预约、VAS 流程引擎 | P2 | 这些依赖运输系统、设备集成与大量现场参数，投入产出比低；可作为未来域 | — |

**落地顺序建议**：R1（边界）→ R2（库位属性）→ R3（HU 口径决策）→ R4（任务类型）→ R5/R6/R7（三条执行链）→ R8/R9 → R10。

---

## 6. 不建议照搬的部分

| Oracle 机制 | 为什么不照搬 |
|---|---|
| **EBS WMS 规则引擎**（按对象 × 规则类型配置，如 Customer/Order Type 的 Pick/Putaway 规则） | 配置矩阵会产生"同物料不同口径"的不可见差异，是实施与运维的主要困惑源；本项目场景有限，用显式策略表更可控 |
| **Wave Search 的 Selection Criteria 允许写 SQL 操作符** | 把 SQL 暴露给业务配置，等于把可测试性交给现场；本项目应使用结构化条件 |
| **Cubed Picking / Cubing Mode / Cubing Rule** | 依赖体积重量主数据精度与装箱算法，收益集中在电商仓；一般制造业收益低 |
| **Yard / Dock Appointment / Trailer / Parcel Manifest** | 属于运输与月台域，与 TMS 强耦合；应作为独立域评估，不塞进 WMS |
| **AI Agent 作为业务对象** | AI 是消费层；没有结构化的波次/任务/盘点数据，Agent 无输入 |

---

## 7. 未决与低置信度

| 项 | 说明 | 处理 |
|---|---|---|
| Fusion WMS 与 WMS Cloud 是否完全同一产品线 | 文档站路径与产品页命名不一致（`warehouse-management` / `owmol` / "Warehouse Management Cloud"） | 引用时以"Fusion Cloud Warehouse Management"为正式名，注明别称 |
| IBLPN/OBLPN 的全部状态枚举 | 仅在附录目录级确认存在（IBLPN Statuses / OBLPN Statuses / Task Statuses），未逐值核实 | 落地 R4 前查附录原文 |
| 上架规则的完整判据集 | 仅确认 Putaway Type / Rules / Priorities / Location Size Type 四件，判据明细未逐条核实 | 实施 R5 前查 Implementation Guide |
| 多层补货（MLR）的层级上限 | 文档描述"Reserve → 中间层 → Active"，层数上限未核实 | 不影响 R7（只做两层） |
| 26B 盘点 AI 摘要的可用范围 | Spotlight 提及，未核实是否所有租户默认开启 | 仅作趋势参考 |

---

## 8. 来源

[cite:1] Oracle Warehouse Management Cloud Online Help Release 26B — https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmol/online-help.pdf
[cite:2] Warehouse Management | Oracle — https://www.oracle.com/scm/logistics/warehouse-management/
[cite:3] Oracle Warehouse Management Datasheet (PDF) — https://www.oracle.com/a/ocom/docs/applications/scm/warehouse-management-cloud-ds.pdf
[cite:4] Oracle Warehouse Management Cloud User Guide（目录与模块结构）— https://docs.oracle.com/cloud/owm20b/owmcs_gs-cloud/OWMSU/toc.htm
[cite:5] Creating Wave Templates（波次模板/分配算法/任务类型）— https://docs.oracle.com/en/cloud/saas/warehouse-management/20d/owmol/user/topics/creating_wave_templates.html
[cite:6] Oracle Warehouse Management User's Guide（EBS WMS 概览）— https://docs.oracle.com/cd/E18727_01/doc.121/e13433/T211976T317761.htm
[cite:7] How the Reserve, Pick, and Confirm Shipments Process Works（Fusion Inventory）— https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/faims/how-the-reserve-pick-and-confirm-shipments-process-works.html
[cite:8] Oracle Warehouse Management Cloud 2024 Implementation Professional（考纲：入库/越库/上架）— https://education.oracle.com/oracle-warehouse-management-cloud-2023-implementation-professional/pexam_1Z0-1045-24
[cite:9] Modernizing Logistics Operations with Oracle: AI Agents, Mobile, and Redwood UI Innovations（26A）— https://blogs.oracle.com/scm/log-ai-innovations-26a
[cite:10] Spotlight of Fusion Supply Chain 26B（盘点差异 AI 摘要）— https://download.oracle.com/ocomdocs/global/apps_26B/scm/generic/spot/SCM_26B_Spotlight.pdf
[cite:11] AI Agentic App: Warehouse Operations Workspace（26B）— http://docs.oracle.com/en/cloud/saas/readiness/scm/26b/inv26b/26B-inventory-wn-f43846.htm
[cite:12] AI Agentic App: Warehouse Execution Command Center（26D）— http://docs.oracle.com/en/cloud/saas/readiness/logistics/26d/wms26d/26D-wms-wn-f51823.htm
[cite:13] Putaway / Inventory Allocation Mode Sequence（26C）— http://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/putaway.html
[cite:14] Validate Critical Dimensions for Putaway and Replenishment（26C）— http://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/validate-critical-dimensions-for-putaway-and-replenishment.html
[cite:15] Inventory Management（Cycle Count 执行与任务创建）— http://docs.oracle.com/cloud/owm20b/owmcs_gs-cloud/OWMSU/inventory-management.html
