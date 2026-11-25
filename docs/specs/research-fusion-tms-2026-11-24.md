# Oracle Fusion Cloud Transportation Management（TMS）研究：对象模型、主数据与 WMS 边界

> 版本 v1.1 · 2026-11-24 · 性质：只读研究（不含代码改动、不动 schema、不提交）
> v1.1 增补：按 26C 官方帮助逐页核实 5 个 v1.0 待验项（Order Release 状态轴、Rate Offering Type、Dock Manager 月台资源、AI Agents、Truck Type），并**修正** v1.0「OTM 不管月台排程」的结论。
> 定位：本系列第 3 篇。前两篇是 [Fusion WMS 深度研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md) 与 [SAP 工厂内主数据](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md)；本篇回答「运输域有哪些对象、主数据怎么分层、与仓储的交接点在哪」。
> 证据口径：Oracle 官方文档（`docs.oracle.com/en/cloud/saas/transportation/<release>/otmol` 在线帮助、`otmit` 集成指南、`faips`/`faiom` 集成手册、Readiness What's New）。置信度：〔高〕官方文档直述；〔中〕目录级/多处一致；〔低〕未核实或推断。
> 文档体系速查：`otmol` = 在线帮助（对象定义最权威）；`otmit` = 集成（XML 接口）；`faiom` = Fusion Order Management 手册；`faips` = SCM 集成 Playbook。

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | **「Oracle Fusion Cloud Transportation Management」就是 OTM**，不是另一个产品。官方文档统一以「Transportation and Global Trade Management」命名，OTM 与 GTM 同库、同发布节奏（26A/26B/26C），与 WMS 同属 Oracle Logistics 套件。 | 〔高〕[2][3][21] |
| 2 | **OTM 的对象链是「订单 → 订单下达 → 装运 → 停靠点」四层，不是「一张运输单」**。Order Base（订单基）描述业务订单；Order Release（订单下达/运输需求）是可计划单元；Shipment（装运）是执行单元；Shipment Stop（停靠点）是时间与作业的落点。 | 〔高〕[10] |
| 3 | **Service Provider（承运商）在 OTM 里是一个"特殊 Location"**：Service Provider/Location ID 唯一标识，且**只能挂一个地址、一个 Corporation**；SCAC 只是属性，不是主键。多网点承运商要用 Corporation 聚合，或建多个 SP Location。 | 〔高〕[5] |
| 4 | **运价是两层：Rate Offering（报价/合同头）+ Rate Record（线路价目）**。Record 必须挂在 Offering 下、可覆盖 Offering 字段；Offering 用 Version 管生效/失效期，Record 自己也有生效/失效期。 | 〔高〕[6][7] |
| 5 | **线路（Lane）不是"仓到仓"的二元组，而是"地理层级对"**：City / City-Country / Country / Location / Postal / Rail SPLC / Rail Station / State / USZip3 / USZip5 / Zones 1-4。匹配时取**最具体层级**，多记录同分再用参数裁决。 | 〔高〕[7] |
| 6 | **运输时效不是承运商属性，而是 Rate Service（运价服务）属性**：它决定在途时间算法，并可挂 Calendar（PICKUP/DROPOFF 活动窗口），停靠点的时间全部由它推导。 | 〔高〕[8][12] |
| 7 | **装运状态是"状态类型 + 状态值"二维模型**，不是一个 status 枚举：近 30 个状态类型（SECURE RESOURCES / ENROUTE / BILLING / PAYMENT / APPOINTMENTS / LOAD PLAN …），每类型下多个值。这是多轴状态机最完整的商用范本。 | 〔高〕[13] |
| 8 | **WMS 与 OTM 的订单对齐靠"四段业务键"**，不是内部 ID：ORDER NUMBER（头）+ ORDER LINE / FULFILLMENT LINE（行）+ FLEXFIELD（来源系统）。OTM 的 PlannedShipment 到 WMS 建单，WMS 用 LOAD PLAN 状态回写装车活动。 | 〔高〕[16][13] |
| 9 | **预约有两层，26C 已把月台排程纳入 OTM**：Stop 上的 Appointment Window 是承运商到场窗；而 Location Resource Type（如 Dock Door）+ Location Resource + Resource Group + Appointment Rule Set 才是月台排程（Dock Manager / Dock Scheduling Workbench / Yard）。「OTM 不管月台」是过时说法，正确边界是「门与时段可归 TMS，装卸作业与人力归 WMS」。 | 〔高〕[12][16][25][26][27] |
| 10 | **Freight Bill 与 Freight Settlement 是买付侧（buy-side）独立单据链**：Invoice（付款发票）≠ Bill（向客户开票），并有 Match / Auto-Approve / Allocation / Line Tolerance 四套规则档，最后生成 Voucher 交 AP。 | 〔高〕[14] |
| 11 | **bulk planning 的输出是"合并建议"而非"最优解"**：官方定义为"把一组订单以最优合并成若干装运"，同时给出装运组合、停靠顺序、设备尺寸、模式与承运商；可多线程/分区运行。 | 〔高〕[18] |
| 12 | **对本平台最关键的三个判断**：①运输域必须与交货单（`shipment`）解耦成独立对象链（AS-T01/T07）；②承运商与运价要先建"主数据"再谈优化（AS-T02/T04）；③状态必须转二维（AS-T08）。**最不该现在做**的是 bulk plan 与运费稽核（AS-T14）。 | 〔推断，基于前 11 条〕 |
| 13 | **26C 已把 AI 能力产品化成"AI Agent"**：OTM 侧 4 个（Bulk Plan Diagnostics、Dock Scheduling、Rate Inquiry、Shipment Change），GTM 侧 2 个（受限方预审、商品归类）；经 AI Chat 调用、依赖 Oracle AI Agent Studio，官方明确"输出可能有幻觉、需人工复核"。 | 〔高〕[28] |

---

## 1. 产品边界与模块地图

### 1.1 名称与套件位置

| 名称 | 出现位置 | 说明 |
|---|---|---|
| Oracle Fusion Cloud Transportation Management (TMS) | Oracle 产品页、Gartner MQ 博客 | 营销名 |
| Oracle Transportation Management (OTM) | 产品页、文档站、Readiness | 同一产品的通用名，文档路径 `/transportation/` |
| Oracle Fusion Cloud Logistics | 文档站套件页 | OTM + GTM + WMS 的合集页 |
| Oracle Fusion Cloud Transportation **and Global Trade Management** | 文档书名 | 官方把运输与关务合成一个文档集 |

〔高〕[2][3][22]

**边界三条**：
1. **OTM 不是 ERP 的运输子模块**，而是独立云服务，与 Fusion SCM 通过 OIC 集成；官方提供 OIC 预置流程模板（运输计划与执行、出口单据、订单与发运合规）。〔高〕[21]
2. **OTM 自带主数据**（承运商、运价、模式、设备组、线路），不做库存账，也不做库内作业。
3. **GTM 与 OTM 共享对象底座**（同一批 Location / Commodity / Involved Party），但关务逻辑不属于本文范围。

### 1.2 与相邻系统的交接点

| 相邻系统 | 交接内容 | 方向 | 证据 |
|---|---|---|---|
| **Fusion Order Management** | 订单行 → 运输管理请求 → OTM 生成 Order Release + 计划订单；OTM 回传计划号与状态 | 双向 | 〔高〕[15] |
| **Oracle Shipping（Inventory 的发运能力）** | OTM 生成 Shipment 后下发 Shipment Request；Shipping 拣配包装后回传 Shipment Advice | 双向 | 〔高〕[15] |
| **Fusion WMS Cloud** | OTM 的 PlannedShipment → WMS 建出库订单；WMS 回 LOAD PLAN / 实际发运 | 双向 | 〔高〕[16][13] |
| **Fusion Procurement** | 采购订单可作为入库方向的运输需求（OTM 的订单不区分进出向） | 单向（推断） | 〔中〕[10] |
| **Fusion Manufacturing** | 官方文档未给出工单直连运输的交接契约 | — | 〔低〕待核实 |
| **AP / 总账** | Voucher（付款凭证）从 OTM 结算推送到应付 | 单向 | 〔高〕[14] |

> **要点**：Fusion 的"发运"有两套动作——Inventory/Shipping 负责**物权与库存扣减**，OTM 负责**承运商与运费**。二者用 Shipment Request / Shipment Advice 对齐，谁都不做对方的账。〔中〕[15]

### 1.3 对象分层（文字版）

```
【主数据 Master Data】
  Service Provider(承运商) ── Corporation / Location(地址) / SCAC / Mode Profile
  Transport Mode(运输方式) ── Mode Profile / Equipment Group Profile
  Equipment Group(设备组) ── Equipment Type / Compartment / 容量与尺寸
  Rate Offering(报价头) ── Version / Perspective(Buy/Sell/All) / Rate Service / 货币
      └── Rate Record(线路价) ── Lane(地理层级) / Cost / Accessorial / VIA / 生效期
  Rate Service(时效服务) ── Type / Calendar / Wait Penalty / 时间窗容差
  Location / Region / Zone ── 地理层级与排名(Rank)
  Commodity / Freight Class ── Commodity ID / NMFC / HTS / STCC / SITC
  Accessorial(附加费) ── Accessorial Code / Cost Type / 计费基准
  Calendar(日历) ── PICKUP / DROPOFF 活动窗
  Load Configuration(装载配置) ── 3D Pattern / Curve / Door Height

【计划 Planning】
  Order Base ──> Order Release（运输需求，可拆可并）
       └── Bulk Plan（合并/选承运商/选设备/排停靠顺序）──> Shipment（计划态）

【执行 Execution】
  Shipment ── Stop(1..N，含 planned/estimated/actual 三套时间)
      ├── Tender / Booking（承运商承诺）
      ├── Shipment Group / Pool（拼载与集散）
      └── Shipment Event / Status（在途与异常）

【计费 Billing & Settlement】
  Shipment Cost ──> Invoice(买付) ──> Match ──> Approve ──> Allocate ──> Voucher
  Shipment Cost ──> Bill(向客户开票，卖付侧)
```

---

## 2. 主数据对象清单

| 对象 | 用途 | 关键属性（可确认的） | 唯一键 / 编码 | 官方依据 |
|---|---|---|---|---|
| **Service Provider（承运商）** | 承运/运输服务提供方，被运价、装运、标书引用 | Service Provider/Location ID、名称、Corporation、Domain、SCAC、Active、Mode Profile、Rate Service、Equipment Mark List、各类 Tender 开关（Allow Tender / Broadcast / Spot Bid / Accept By Ship Unit）、结算档案（Match / Approve / Allocation / Tolerance Rule Profile）、Autopay、Invoicing Process、Alias | Service Provider/Location ID 唯一；一个 SP **只能挂一个 Location 和一个 Corporation** | [5] |
| **Carrier Service / Service Level** | 承运商的服务等级（时效档） | **已核实：不是独立主数据，也不是标准计划字段**。时效由 **Rate Service**（算法 + 日历 + 等待惩罚）承载并挂到 Rate Offering；`Service Level` 只出现在集成报文（如 EBS 的 Trip 报文）与报表口径 | — | 〔高〕[6][8][29] |
| **Transport Mode（运输方式）** | 区分 TL/LTL/铁路/航空/包裹；决定计划方式与合并可行性 | Transport Mode ID、名称、Qualifier（standard / hazardous / both）、Conditional Booking Profile、Mode Type（TL 才启用多停靠下的 Ship Unit Repack）、Allow Repack、Consider Cost During SSU Repack、Transport Handling Unit Profile、X12 Format Code、Domain | Transport Mode ID | [4] |
| **Equipment Group（设备组）** | 可装载的"车厢/箱型"模板，计划与优化用它算容量 | Equipment Group ID、名称、Effective Volume / Weight、长宽高（含 Door Height、Curve）、Equipment Type Code、Temperature Control、TEU/FEU、左右侧最大重量与侧差、Tare Weight、最大单车尺寸、Compartment Type、Bulk 标记、Is Container | Equipment Group ID | [9] |
| **Equipment / Equipment Type** | 具体设备实例或设备类型码 | Equipment Type Code 在设备组上仅"信息用"；车辆需建 Vehicle Type；铁路要求设备组与设备类型 1:1。**未见独立的 Equipment 主数据页**；车队侧另有 Driver / Power Unit 与 Optimize Driver Assignment | — | [9][33]；〔中〕部分核实 |
| **Truck Type（卡车类型）** | Equipment Group 的分类，参与外部距离引擎的车型选择、长度（Pulling Length）与高度（Roof Type）计算 | Truck Type ID、Roof Type、Trailer Type（Semi / Pony / Self Contained / Dromedary / B-Train Leader / Drawbar）、是否允许侧悬/后悬 | Truck Type ID | 〔高〕[31] |
| **Accessorial（附加费）** | 燃油、等候、装卸、危险品等附加收费 | Accessorial Code、Cost Type、计费方式（百分比 / 每单位）、Rate Factor Rule（可按指数联动，如 DOE 燃油指数）、生效期、Charge Token 映射 | Accessorial Code | [19]；〔中〕[20] |
| **Rate Offering（报价头）** | 与某承运商的"合同头" | Offering ID、Offering Type、SP、Region Group、Domain Profile、Rate Service、Rate Group、Transport Mode、Perspective（Buy/Sell/All）、Currency、Version（决定生效/失效期）、Equipment Group Profile、Corporation Profile、Active | Offering ID + Version | [6] |
| **Rate Record（线路价）** | 一段"起点→终点"的具体价格 | Rate Record ID、所属 Offering、Lane 地理层级、VIA 起/止点（装/卸港）、Rate Costs、Accessorials、Special Services、Payment Method Code、生效/失效期、Parent Rate Record（版本链）、Commodity 限定 | Rate Record ID（可自动生成）；**必须基于 Offering 创建** | [7] |
| **Rate Offering Type（报价类型）** | 运价的"元数据"：决定该 Offering 出现哪些字段、按什么顺序算价、可选哪些计价基准 | Offering Type ID、Geography Base Type（Lane / Zone / XDock）、Rate Attribute 列表 + Sequence Number（**序号小者先算**）、可用 Rate Basis；标准类型 AIR / RAIL / TL / TL-TIERED / LTL / LTL-BASE / LTL-MASTER / LTL-SMC / VESSEL / ZONE-BASED / SPOT / HANDLING / DEMURRAGE / INTRMDL | Offering Type ID | 〔高〕[30] |
| **Freight Terms / Incoterms** | 运费承担与买卖方责任划分 | Invoice 上有 Incoterm 字段；Power Data 维护 Inco Terms；付款条件走 Payment Method Code | Incoterm 代码 | [14][7] |
| **Transit Time（在途时间）** | 计划与 ETA 的时间来源 | 由 **Rate Service** 推导：Rate Service Type、Calendar、Driving/Waiting Penalty、Time Window Tolerance、Max Wait Time Per Stop、是否计 Rush Hour | Rate Service ID | [8][12] |
| **Distance（距离）** | 停靠点间里程 | Rate Distance ID、Distance Type（Lookup / Lookup Else Estimate / Estimate）、Fixed Distance 覆盖、外部距离引擎（HERE 等） | Rate Distance ID | [12] |
| **Location / Region / Zone** | 取送货点、线路聚合、分区计价 | 用户自定义 Location ID、地址、Geo Hierarchy 与 Rank、Region（用户定义区域）、Rate Zone（Zone-Based 计价用 Zones 1–4） | Location ID；Geo Hierarchy 名称 | [7][12] |
| **Commodity / Freight Class** | 运价与合规的商品维度 | Commodity ID、NMFC Class / NMFC Article、HTS、STCC、SITC、User Defined Commodity；支持 FAK（按等级区间统一计价） | Commodity ID / 各类代码 | [7] |
| **Transportation Calendar（运输日历）** | 取送窗口与作业日 | Calendar ID + 活动（PICKUP 取 END 时间、DROPOFF 取 START 时间）；被 Rate Service 引用，仅用于 DAYDURATION / DISTANCEDURATION 与时间型附加费 | Calendar ID | [8] |
| **Load Configuration（装载配置）** | 3D 装载可行性 | 3D Pattern（长方体/圆柱分组）、Curve（弧形顶）、Door Height；需参数 PERFORM LOAD CONFIGURATION 打开 | 配置 ID | [9][24] |

**三条建模提醒**：
1. **承运商不是供应商**。OTM 把 SP 建成"带地址的 Location"，因此它天然可参与路径与地理计算；用我们的 `supplier` 或 `party` 硬套会丢掉这一层语义。〔推断，基于 [5]〕
2. **运价不要压成一张表**。Offering（合同/版本/货币/结算档案）与 Record（线路/价格/附加费）的基数关系是 1:N，且 Record 可覆盖 Offering。〔高〕[6][7]
3. **时效挂在服务上，不挂在承运商上**。同一承运商可有多档 Rate Service（隔日/经济），运价记录引用它。〔高〕[8]

---

## 3. 交易与计划对象及状态机

### 3.1 对象层级

| 对象 | 定义（官方口径） | 关键关系 |
|---|---|---|
| **Order Base（订单基）** | 订单明细：订单号、参与方、排程、起终点、附加费、特殊服务、内容（Ship Unit 或行项目） | 1 : N Order Release；**不能直接由 Order Base 计划装运** |
| **Order Release（订单下达/运输需求）** | "货物移动的运输需求"，是订单被切分成可计划单元的结果；**至少含 1 个 Ship Unit 或 1 个行项目** | N : N Shipment；可独立于 Order Base 创建；可带 Order Stops（≤97 个） |
| **Shipment（装运）** | 执行单元，至少 1 取 1 送；承载承运商、模式、设备、费用 | 1 : N Stop；N : 1 Shipment Group |
| **Shipment Stop（停靠点）** | 发生运输活动的地点与时刻 | 序号决定顺序；有三种时间（Plan/Estimate/Actual） |
| **Shipment Group / Pool** | 拼载/集散分组，用于 consolidation 与 de-consolidation | 组内有父/子装运；可整组招标（Allow Shipment Group Tender） |
| **Load Tender** | 把装运"要约"给承运商的动作与其响应记录 | 状态在 SECURE RESOURCES 类型下演进 |
| **Booking** | 承运商在线确认/预订 | 海运包舱的 BOOKED 是 SECURE RESOURCES 的一个值 |
| **Delivery Leg** | 多段运输中的一段 | 由 Itinerary（路线）拆腿；装运有主腿（Primary Leg）概念 |
| **Freight Bill / Invoice** | 买付侧付款发票（可父/子/合并） | 与 Shipment Cost 匹配后审批 |
| **Freight Settlement** | 匹配 → 审批 → 分摊 → 生成 Voucher 的全流程 | 规则档驱动 |

〔高〕[10][11][12][13][14]

### 3.2 Order Release 的字段要点

- 起终点、日期强调（Date Emphasis：SHIP 以发运日为准 / DELV 以送达日为准）会改变停靠时间的前推或后推方向。〔高〕[6][8]
- Order Stops 是**额外的中间停靠**，**不含起点与终点**，上限 97 个。〔高〕[11]
- Release 可只释放订单的一部分（部分行、部分数量），这是"一个 PO 拆多车"的官方做法。〔高〕[10]

### 3.3 Shipment 状态机（已确认部分）

状态由 **Status Type + Status Value** 二元组构成，可同时存在多组：〔高〕[13]

| Status Type | 关键值 / 含义 | 说明 |
|---|---|---|
| REVIEWED | NOT_PLANNED → EXECUTE（可执行，取得提单号）/ RE-PLAN | 计划审核轴 |
| FEASIBILITY | 是否可在订单时间窗内到达所有点 | 可行性轴 |
| SECURE RESOURCES | NOT_STARTED → TENDER RESPONSE OPEN → BOOKED / PARTIALLY ACCEPTED / NO RESOURCES | 承运商承诺轴 |
| ENROUTE | NOT_STARTED / ENROUTE / DELAYED / PARTIAL / DIVERTED / MERGED / COMPLETED | 在途轴 |
| APPOINTMENTS / SCHEDULE APPOINTMENT | 是否已约、是否需约 | 预约轴 |
| LOAD PLAN | **由仓储系统发送，描述取货点装车活动** | WMS→OTM 的关键回写 |
| BILLING / PAYMENT / ALLOCATION_SHIPMENT / ACCRUAL | 计费、付款、成本分摊、计提 | 财务轴 |
| BOL_ACTUALS / BOL_PRINT | 提单实际值与可否打印（危险品校验失败则 NOT_PRINTABLE） | 单证轴 |

**要点**：`NO RESOURCES` 表示"尝试后找不到承运商可接"，且系统会按"下一个未拒绝的最低价承运商"自动再招标，超过阈值才置该状态。〔高〕[13]
**要点**：`LOAD PLAN` 的存在说明 OTM 把"仓库装车实况"当成装运状态的一轴，而不是另建单据——这是 E 节的直接证据。

### 3.4 Order Release 状态轴（26C 已核实）

Order Release 与 Shipment 一样是"状态类型 + 状态值"，但轴不同：〔高〕[32]

| Status Type | 含义 / 关键值 |
|---|---|
| PLANNING（买向） | UNSCHEDULED（被解绑，可再计划）/ PLANNED-FAILED / **PLANNED-FINAL**（已上装运，须 Unassign 才能再建直运，但可在 bulk plan 重计划）/ PLANNED-HOLD（阻止计划）/ EXECUTED-PARTIAL / EXECUTED-FINAL / ITEM OUT OF DATE |
| PLANNING_SELL（卖向） | 与 PLANNING 同值域，由卖向装运驱动 |
| BILLED | 计费状态 |
| ORDER DELIVERED | DELIVERED-NOT_STARTED / PARTIAL / COMPLETED，按各腿 ENROUTE_COMPLETED 推导，需配代理 |
| ORDER MODIFIED | DEINED（原文拼写）/ ACKNOWLEDGED，配合 Order Base Mod 动作 |
| QUANTITY VALIDATION SOURCE / DESTINATION | MATCH / UNDER / OVER / PARTIALLY LOADED / NOT STARTED，由 Determine Quantity Validation 代理比对 `BOL_ACTUALS` 后置位 |
| OR_HD_LOAD_STATUS | 仅供 Transportation Intelligence 的 ETL 增量抽取 |

**要点**：状态轴可以按用户裁剪（Status Type Filter + User Access Type），所以"轴多"不等于"界面乱"——**展示层可裁剪，数据层不要压扁**。

---

## 4. 关键机制拆解

### 4.1 Bulk Planning / Load Building

官方定义：bulk plan 的目标是"推荐一种高效方式，把一组订单从起点运到终点，把订单最优地合并成一个或多个装运"，并同时给出四项建议——**哪些订单合并、取送顺序、合适的设备尺寸、运输模式与承运商**。〔高〕[18]

| 子机制 | 作用 | 证据 |
|---|---|---|
| Network Routing | 同时考虑所有 Order Release 与网络腿选项做路由（参数 ORDER ROUTING METHOD=Network Routing） | 〔高〕[18] |
| Container Optimization | 按重量/体积/成本目标选设备组；三种目标（最少箱数 / 最大利用率 / 最小成本） | 〔高〕[18] |
| Order Bundle | 内部结构，把多个 Release 绑在一起计划；只在容器优化与 LTL 拆分处可拆 | 〔高〕[18] |
| 多线程 / 分区 | 多 batch 线程并行，或按保存查询分区后各跑一线程 | 〔高〕[18] |
| 装载可行性 | Load Configuration 3D Pattern + 弧形顶 + 门高参与计划 | 〔高〕[24] |

### 4.2 Carrier Selection & Rate Shopping

1. **先定线路与模式，再筛价**：一旦取送点确定、Itinerary 选定、订单下达，装运才去匹配"合格运价"；合格条件为重量/长度等约束、时间约束、特殊设备/服务、地理要求。〔高〕[6]
2. **最具体层级胜出**：多档线路价按 Geo Hierarchy Rank 计算得分（LOCATION=1、CITY/COUNTRY=3、STATE=5、COUNTRY=10），同分再用参数 `ALLOW DUPLICATE RATES BY CARRIER` 裁决。〔高〕[7]
3. **外部比价两条腿**：External Rating Engine（可返回多家结果，需开可选功能）与 Digital Freight Rates（门槛百分比 / 绝对金额控制是否采用数字运价）。〔高〕[6]
4. **兜底是 Spot Bid**：承运商可配置接受 Spot Bid / Broadcast Tender；无人响应则 `SECURE RESOURCES_NO RESOURCES`。〔高〕[5][23]

### 4.3 Multistop / Multileg

- **多停靠**：Shipment 至少 1 取 1 送，Stop 序号决定顺序，可 Resequence 后重计划（费率与承运商可能变）。〔高〕[12]
- **多段**：Itinerary 定义腿与 VIA 点；运价记录须带匹配的 VIA 装/卸港；参数 `ADD RATE VIA POINTS AS STOPS` 可把港口加成停靠点（仅单腿、LOOKUP 型时效）。〔高〕[7]
- **约束**：Order Release 最多 97 个中间停靠；设备组可设左右侧重量上限与侧差，防止偏载。〔高〕[11][9]

### 4.4 Consolidation & Pooling

| 层 | 含义 | 证据 |
|---|---|---|
| Order → Shipment | 合并同向订单 | 〔高〕[18] |
| Shipment → Shipment Group | 组级招标、组级成本、组级发票匹配（Secondary Charge Rule 可按 Offering/Record 设二次收费） | 〔高〕[20] |
| Pool（集散点） | 在 consolidation / de-consolidation pool 上用 ShipmentLink 关联父子装运 | 〔高〕[3][17] |
| 发票层 | Parent Invoice（合并发票）汇总同承运商多张 Child Invoice；可分税额与折扣 | 〔高〕[14] |

### 4.5 Freight Payment & Audit

```
Invoice(录入/集成) → Match(按 SP + 参考号规则匹配 Shipment)
   → Match Validation(比对订单/装运/发票的参考号)
   → Auto-Approve(金额与重量容差) / Line Approval Tolerance(行级)
   → Allocation(按重量/体积/件数分摊到订单或客户)
   → Voucher(推送应付)
```

- 四套规则档：Match Rule、Auto Approve Rule、Allocation Rule、Match Validation Rule / Line Approval Tolerance Rule。〔高〕[14]
- 合并发票（PARENT/CHILD）用于同承运商多装运；`Pass Through` 允许未匹配即审批；`Autopay` 可在服务商层开启。〔高〕[14][5]
- 审计的实质是**三向比对**：合同价（Rate）↔ 计划成本（Shipment Cost）↔ 发票（Invoice Line）。〔推断，基于 [14]〕

### 4.6 Tracking & Event Visibility

- 三类时间并存：**Planned（招标响应后冻结）/ Estimated（承运商与计划员可持续更新）/ Actual（事件驱动，用于承运商记分卡）**。〔高〕[12]
- 事件（Shipment Event）是唯一合法的实际时间入口，写入会触发重驱（re-drive）与状态变更。〔高〕[12][13]
- AI/ML 用于 ETA 预测（官方产品页明确"基于在途事件更新 ETA、下单时给总运输前置期"）。〔中〕[21][22]

### 4.7 约束与规则引擎

| 规则载体 | 管什么 | 证据 |
|---|---|---|
| Planning Parameter Set | 计划开关（日期强调、允许重复费率、最小化等待等） | 〔高〕[8][18] |
| Logic Configuration | 容器优化目标、批量混装逻辑等算法级开关 | 〔高〕[18] |
| Profile（Mode / SP / Equipment Group / Corporation / Domain / Rate Group） | 以"包含/排除"方式做批量约束 | 〔高〕[5][6] |
| Rate Constraint | 重量/体积/距离/商品/时间窗/设备/服务约束 | 〔高〕[7] |
| Agent / Automation | 事件触发的自动动作（改状态、发通知、重计划） | 〔高〕[13] |

---

## 5. 与 WMS 的边界与交接

### 5.1 归属判定（同一事实只存一份）

| 事实 | 权威归属 | 另一侧的角色 | 依据 |
|---|---|---|---|
| 承运商档案（合同、SCAC、结算规则） | **TMS** | WMS 只存"发运用的承运商代码/面单账号" | 〔高〕[5]；WMS 侧 Carriers 见 [1] 前篇〔中〕 |
| 运输方式、设备组、容量 | **TMS** | WMS 只见"车型/柜型"文本用于月台与装载核对 | 〔高〕[4][9] |
| 线路、运价、附加费、时效 | **TMS** | WMS 不感知价格（除非自营车队成本） | 〔高〕[6][7][8] |
| 地址与地理层级 | **MDM / ERP**（TMS、WMS 均为副本） | 两侧各自缓存，单向同步 | 〔中〕[7][5] |
| 库位 / 容器 / 库存 / 任务 / 波次 | **WMS** | TMS 不感知库内位置 | 〔高〕[16] |
| 运输装运（Shipment）与停靠点时间 | **TMS** | WMS 消费其"装运开始时间"作为履约窗口终点 | 〔高〕[16][12] |
| 月台门（Dock Door）与排程时段 | **可归 TMS 或 WMS，但只能存一份**：启用 OTM Dock Manager 则 TMS 用 Location Resource 管门与时段，WMS 只做作业 | 未启用时门主数据在 WMS，TMS 仅保留 Stop 的到场窗 | 〔高〕[25][26][27] |
| 装卸作业、人力、库内任务 | **WMS** | TMS 只关心装运是否 `LOAD PLAN`、是否离场 | 〔高〕[13][16] |
| 装车/装箱实况 | **WMS** | WMS 以 `LOAD PLAN` 状态回写 TMS | 〔高〕[13] |

### 5.2 交接单据与关键字段

| 交接 | 载体 | 关键字段 | 证据 |
|---|---|---|---|
| TMS → WMS | `PlannedShipment`（XML） | 装运号、停靠点与时间窗、Ship Unit、订单引用 | 〔高〕[17] |
| WMS 建单对齐 | 四段业务键 | `ERP_SOURCE_HDR_REF`=ORDER NUMBER；`ERP_SOURCE_SHIPMENT_REF`=ORDER LINE NUMBER / FULFILLMENT LINE NUMBER(.EXT)；`ERP_SOURCE_LINE_REF`=ORDER LINE NUMBER；`ERP_SOURCE_SYSTEM_REF`=FlexField | 〔高〕[16] |
| WMS → TMS | 装运状态 `LOAD PLAN` + 实际发运/事件 | 装车完成、实际取送时间、异常 | 〔高〕[13][12] |
| TMS → WMS（入库方向） | `ActualShipment`（第三方实际装运） | 供应商实际发运，形成 ASN 的事实源 | 〔高〕[17] |
| 预约 | Appointment（OTM Stop 字段） | Appointment Pickup/Delivery、Window Start/End、Stop Duration | 〔高〕[12] |
| 面单/追踪号 | 承运商集成或 WMS 包裹渠道 | Tracking No / Waybill No | 〔中〕[5][21] |

### 5.3 三条边界结论

1. **OTM 的 Shipment 不是 WMS 的出库单**。OTM 管"车/柜与承运商"，WMS 管"货与容器"；两者用业务键与状态对齐，不共享主键。〔高〕[16]
2. **预约有两个语义，必须分开**：运输预约 = 承运商何时到（Stop 上的 Appointment Window）；月台预约 = 哪个门、哪段时间（Dock Manager 的 Location Resource）。26C 官方已把后者做进 OTM（Location Resource Type / Resource Group / Appointment Rule Set / Dock Scheduling Workbench / Yard），**但装卸作业与人力仍在 WMS**；"门由谁排"是部署选择，不是产品限制。〔高〕[12][25][26][27]
3. **装车实况只有一份**：WMS 产事实，TMS 收状态。反过来（TMS 记录箱内明细）会造成双写。〔推断，基于 [13][16]〕

---

## 6. 对本平台的启示（AS-T01…AS-T14）

> 现状基线：本平台 `shipment`（交货单，物理表 `deliveries`）承载 `carrier_name` / `tracking_no` / `waybill_no` 快照，状态为 `draft→released→staged→shipped→delivered→closed` 单轴；无承运商主数据、无运价、无停靠点。以下建议均以此为起点。

| # | 结论 | 依据（Oracle 做法） | 对现有 WMS 主数据的影响 | 阶段 |
|---|---|---|---|---|
| **AS-T01** | 运输域独立成链：`order_release`（运输需求）→ `transport_shipment`（装运）→ `transport_stop`（停靠点），不寄生在 `shipment`（交货单）上 | OTM 四层对象，且 Release 可拆可并、Shipment 至少 1 取 1 送 | 交货单保持"物权交付事实"；新增三表与弱引用（release_id / shipment_id） | P1（决策） |
| **AS-T02** | 建 `carrier` 主数据，不复用 `supplier`/`party`；字段：编码、SCAC、地址、可用模式、结算档案、Tender 开关 | SP 是"带地址的 Location"，且一 SP 一地址一 Corporation | `shipment.carrier_name` 保留快照语义，改为从 `carrier` 取值；新增外键可空 | P1 |
| **AS-T03** | `transport_mode` 做受控轻主数据（含 Mode Type、是否允许重排/混装），挂在承运商可服务模式与运价上 | Transport Mode 参与运价、承运商、路径三处约束 | 新增 1 表 + 承运商关联表；发运单只存 mode_id | P1 |
| **AS-T04** | 运价两层：`rate_offering`（合同头/版本/货币/结算档案）+ `rate_record`（线路/价格/附加费/生效期） | Offering 1:N Record，Record 必须基于 Offering 且可覆盖 | 新增 2 表 + `accessorial` 1 表；不影响 WMS | P2（P1 可先做"线路价"简版） |
| **AS-T05** | 线路用"地理层级 + 区域/分区"表达，不用 `from_location→to_location` 硬绑定；匹配取最具体层级 | Geo Hierarchy（Location/City/State/Country/Zip/Zone）与 Rank 计分 | `location` 增 geo_level/geo_code 字段（或投影视图），费率表存层级值 | P2 |
| **AS-T06** | 时效独立成 `rate_service`（算法类型 + 日历 + 等待惩罚 + 时间窗容差），不写到承运商或线路上 | Rate Service 决定在途时间，Stop 时间由它推导 | 新增 1 表；`transport_stop` 的时间字段由它计算 | P2 |
| **AS-T07** | Shipment Stop 做一等对象：`seq`、`location`、`role(P/D/O)`、计划/预估/实际三套时间、fixed 标记 | 官方三套时间 + 序号 + Fixed Arrival 约束 | 新增 1 表；交货单不存停靠时间 | P2 |
| **AS-T08** | 状态改二维：`status_type + status_value`，至少拆出 计划 / 承运 / 在途 / 预约 / 计费 五轴 | OTM 30+ 状态类型，每类多值 | `shipment.status` 单轴保留为"汇总态"，新增 `doc_status` 明细表（可复用现有状态表） | P1（结构） |
| **AS-T09** | WMS↔TMS 交接用四段业务键（订单号 / 订单行 / 履约行 / 来源系统），禁止用内部自增 ID 对齐 | 26B 官方四段键与 LOAD PLAN 回写 | `shipment`/`shipment_line` 增外部键字段（可空 + 唯一索引） | P1 |
| **AS-T10** | 预约分两对象：`transport_appointment`（承运商到场窗，TMS 域）与 `dock_appointment`（门/时段/作业，WMS 域），用映射表关联；门资源做成 `resource_type` / `resource` / `resource_group` + 规则集的可配置结构 | OTM 26C 的 Location Resource Type（Dock Door）/ Resource / Group / Appointment Rule Set + Dock Manager & Yard | 新增 2 表 + 3 张资源表（可复用 `work_area`）；**门主数据只能一份**，未来接 OTM Dock Manager 时用映射而非双写 | P2 |
| **AS-T11** | 运费结算独立链：`freight_invoice` → `match` → `approve` → `allocate` → `voucher`，不复用销售发票表 | Invoice(买付) 与 Bill(卖付) 是两类单据，规则档四套 | 新增 3–4 表；与 AP 只通过 voucher 对接 | P3 |
| **AS-T12** | 拼载/集散做 `shipment_group` + `shipment_link`（父/子），先支持"组级招标与组级发票"，不做池化优化 | ShipmentGroup / ShipmentLink / Pool 与组级发票 | 新增 2 表；装运表加 group_id 可空 | P3 |
| **AS-T13** | 明确"同一事实只存一份"清单并写进主数据规范：承运商/运价/模式/设备组/时效归 TMS 域；库位/容器/库存/任务归 WMS 域；地址归 MDM | §5.1 归属表 | 需一次跨域评审，避免 `carrier` 与 `supplier` 双写 | P1（规范） |
| **AS-T14** | **不跟进**：bulk plan 优化器、装载 3D 配置、运费稽核容差引擎、ML ETA | 依赖运价密度与历史数据，投入产出比低 | 无 | — |

**一条反直觉提醒**：AS-T08（状态二维）应早于 AS-T07（停靠点），因为停靠点时间的三套语义只有在状态轴拆开后才能被正确驱动；否则会出现"到货时间放在单头、状态只有一个"的老问题。

---

## 7. 待核实清单

| # | 待核实项 | 现状 | 建议核实路径 |
|---|---|---|---|
| Q1 | OTM 的 Order Release 完整状态值列表 | ✅ 已核实（26C「Order Release Status」）：PLANNING（7 值）/ PLANNING_SELL / BILLED / ORDER DELIVERED / ORDER MODIFIED / QUANTITY VALIDATION SOURCE&DESTINATION / OR_HD_LOAD_STATUS，见 §3.4 | — |
| Q2 | 「Service Level」是否为独立主数据 | ✅ 已核实：不是主数据，也不是标准计划字段；时效由 Rate Service 承载，Rate Offering Type 决定属性与算价顺序 | — |
| Q3 | 「Equipment」是否有独立实例主数据 | ◐ 部分核实：Equipment Group 是计划容量对象，Truck Type 是其分类；车队侧有 Driver / Power Unit 与 Optimize Driver Assignment，公开帮助仍无独立 Equipment 实例页 | 遍历 Fleet Management / Asset Management 章节目录 |
| Q4 | Booking 与 Tender 的对象边界 | 只确认 BOOKED 是 SECURE RESOURCES 的值、有在线 booking | 查 Web Tender / Booking 章节 |
| Q5 | Freight Terms 在 Order Release 上的字段名 | 只在 Invoice 上确认了 Incoterm 字段 | 查 Order Release 字段定义 |
| Q6 | Fusion Procurement / Manufacturing → OTM 的官方交接 | 仅知 OTM 订单不区分进出向 | 查 faips 的采购/制造 Playbook |
| Q7 | OTM 数据字典（表名/字段名） | 在 My Oracle Support（KB153929），非公开 | 需 MOS 授权 |
| Q8 | WMS Carriers 主数据与 OTM SP 的同步机制 | 官方指向 MOS KB104569 | 需 MOS 授权 |
| Q9 | 26C/26D 的 TMS AI Agent 清单 | ✅ 26C 已核实 6 个（OTM 4 + GTM 2），见 §0 第 13 条与 [28] | 26D 增量待查 |
| Q10 | 「Delivery Leg」是否为独立对象 | ◐ 部分核实：Itinerary Leg 是配置腿（Leg Detail 含 Sequence / Auto Consolidation Type / Equipment Assignment Type）；运行时装运上的腿称 Shipment Leg / Primary Leg，未见独立「Delivery Leg」主数据 | — |
| Q11 | 月台门主数据归谁 | 26C OTM 已能管门（Location Resource Type / Resource / Group + Rule Set）；WMS 也有月台概念 | 需架构拍板：门只存一份；启用 OTM Dock Manager 时用映射 |
| Q12 | Order Release 买卖双视角 | 已确认 PLANNING 与 PLANNING_SELL 两套轴 | 若支持"我方既是发货人又是收货人"，运输域规格需显式建模 buy/sell |

---

## 8. 参考来源

[1] Oracle Fusion Cloud Warehouse Management 深度研究（本系列前篇，仅作交叉引用）— file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md
[2] Integration Playbooks for SCM — About Oracle Fusion Cloud Transportation and Global Trade Management (26B) — https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faips/otm-about-oracle-fusion-cloud-transportation-and-global-trade-management.html
[3] Transportation and Global Trade Management 26C — Get Started / All Books 25A — https://docs.oracle.com/en/cloud/saas/transportation/26c/ ；https://docs.oracle.com/en/cloud/saas/transportation/25a/books.html
[4] Transport Modes (26C otmol) — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/power_data/rates_and_codes/transport_modes.htm
[5] Service Provider Manager (26C otmol) — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/location_manager/create_sp.htm
[6] Rate Offering (26C otmol) — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/rate_manager/create_rate_offering.htm
[7] Rate Record (25C otmol) — http://docs.oracle.com/en/cloud/saas/transportation/25c/otmol/planning/rate_manager/create_rate_record.htm
[8] Rate Service (26C otmol) — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/rate_manager/create_rate_service.htm
[9] Equipment Group (26C otmol) — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/equip_manager/create_equip_group.htm
[10] Order Management（Setting up OTM, 26C） — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/configuration/setting_up_otm/order_management.htm
[11] Order Release: Order Stops (25C otmol) — http://docs.oracle.com/en/cloud/saas/transportation/25c/otmol/planning/order_manager/or_stops.htm
[12] Shipment Stop Details (26B otmol) — http://docs.oracle.com/en/cloud/saas/transportation/26b/otmol/planning/shipment_manager/multi_create_shipments/shipment_stop_dtail.htm
[13] Shipment Status (26B otmol) — http://docs.oracle.com/en/cloud/saas/transportation/26b/otmol/planning/shipment_manager/shipment_status_def.htm
[14] Invoice Manager: Header (26C otmol) — http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/settlement/25_payment_manager/invoice_header.htm
[15] How Order Management Integrates with Transportation Management (25D faiom) — http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faiom/how-order-management-integrates-with-transportation-management.html
[16] Oracle Fusion Cloud WMS 26B What's New：AI Agentic App Logistics Execution Command Center（含 WMS-OTM 四段键） — http://docs.oracle.com/en/cloud/saas/readiness/logistics/26b/wms26b/26B-wms-wn-f44026.htm
[17] Integration Guide — Integration Overview (25A otmit) — http://docs.oracle.com/en/cloud/saas/transportation/25a/otmit/integration-overview.html
[18] Bulk Plan Performance and Tuning (25C) — https://docs.oracle.com/en/cloud/saas/transportation/25c/otmol/assets/docs/bulk_plan_performance_and_tuning_guide.pdf
[19] Rate Factor Rule Detail（附加费计费方式）(26B otmol) — http://docs.oracle.com/en/cloud/saas/transportation/26b/otmol/planning/power_data/rates_and_codes/rate_factor_ruledtl.htm
[20] Secondary Charge Rule（组级二次收费）(26B otmol) — http://docs.oracle.com/en/cloud/saas/transportation/26b/otmol/execution/shipment_groups/secondary_charge_rule.htm
[21] Oracle Transportation Management Datasheet — https://www.oracle.com/a/ocom/docs/applications/supply-chain-management/oracle-transportation-management-cloud-ds.pdf
[22] Oracle a Leader for the 19th time in Gartner® Magic Quadrant™ for TMS（AI Agents 表述） — https://blogs.oracle.com/scm/oracle-leader-2026-gartner-tms-magic-quadrant
[23] Spot Bid Tenders Configuration (23B otmol) — https://docs.oracle.com/en/cloud/saas/transportation/23b/otmol/configuration/spot_bid_tenders_configurations.htm
[24] Load Configuration 3D Pattern (26B otmol) — http://docs.oracle.com/en/cloud/saas/transportation/26b/otmol/planning/power_data/load_configuration/load_config_3d_pattern.htm
[25] Location Resource（月台门等资源）(26C otmol) — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/location_manager/location_resource.htm ；Location Resource Type — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/location_manager/location_resource_type.htm
[26] About Grouping Location Resources（dock door / resource group / appointment rule set / Constraint Appointment）(26C otmol) — http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/configuration/about_grouping_location_resources.htm
[27] Manage Appointments with the Dock Manager（Dock Door / Dock Worker 网格、Live/Drop、Block Resource、Yard）(26C otmol) — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/warehouse_flow_mgmt/manage_appointments.htm
[28] About Oracle AI for OTM and GTM（GenAI Assistants + 6 个 AI Agents，26C otmol） — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/ai/about_ai_in_otm_gtm.htm ；AI Agent: Dock Scheduling — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/ai/agents/dock_scheduling_ai_agent1.htm
[29] OTMFAQ：Standard functionality to configure Service Levels（非官方，交叉印证 Service Level 非标准字段） — https://otmfaq.otmsig.com/forum/otm-g-log-functional-topics/rating/4942-otm-standard-functionality-to-configure-service-levels
[30] Rate Offering Type（Geography Base Type / Rate Attribute + Sequence / 标准类型清单，26C otmol） — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/power_data/rates_and_codes/rate_offer_type_def.htm
[31] Truck Type（Roof Type / Trailer Type / 悬伸，26C otmol） — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/power_data/25_general/truck_type.htm
[32] Order Release Status（状态类型清单，26C otmol） — https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/order_manager/order_rel_status.htm
[33] Optimize Driver Assignments（Driver / Power Unit 分派，Savings Merge / Column Generation，26C otmol） — http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/shipment_manager/optimize_fleet_assignment_driver.htm
[34] Itinerary Leg Detail（多段腿的 Sequence / Auto Consolidation Type / Equipment Assignment Type，25C otmol） — http://docs.oracle.com/en/cloud/saas/transportation/25c/otmol/planning/itinerary_manager/create_leg_detail.htm
