# Fusion Cloud Warehouse Management 深度研究：组织模型、配置地图、端到端流程与集成契约

> 版本 v1.0 · 2026-11-23 · 性质：只读研究（不含代码改动、不提交）
> 定位：本篇是 [research-wm-oracle-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/research-wm-oracle-2026-11-23.md) 的深入篇。前篇回答"Oracle WMS 有哪些功能域、与本项目怎么映射"；本篇回答"Fusion WMS 内部怎么搭起来、配置对象有哪些、数据怎么进出、AI 层落在哪"。
> 证据口径：Oracle 官方文档（`owmol` 在线帮助、`owmim` 实施配置指南、`owmap` 集成 API 指南、Readiness What's New、Oracle SCM Blog）。置信度：〔高〕官方文档直述；〔中〕官方目录级/多处一致；〔低〕未核实。
> 文档体系速查：`owmol` = 用户帮助，`owmim` = 实施与配置，`owmap` = 集成 API。

---

## 0. 结论摘要

| # | 结论 | 证据 |
|---|---|---|
| 1 | **"Oracle Warehouse Management Cloud" 与 "Fusion Cloud Warehouse Management" 是同一产品的两个称呼**：同一套帮助站点（`docs.oracle.com/en/cloud/saas/warehouse-management/`），同一发布版本号（26A/26B/26C/26D），同一份 What's New。之前的研究无需修正名称，但引用时应注明别称。 | 〔高〕[cite:1][cite:4][cite:5] |
| 2 | **WMS 的组织轴是"Facility（设施）⊃ Company（公司）"，不是 ERP 的"法人 ⊃ 工厂"**。公司创建时自动挂到当前登录的 Facility 下；用户分 SuperUser（父公司级，跨该公司可见）与 Child User（单公司级）。 | 〔高〕[cite:1] |
| 3 | **权限不是角色矩阵，而是"用户 → 组 → 菜单"三段**：组持有 UI / RF / VBCS 三套菜单与权限，用户属于一个或多个组、登录时选默认组。**功能必须先把模块加进菜单才可用**——这是实施期最常见的"功能找不到"原因。 | 〔高〕[cite:1][cite:9] |
| 4 | **配置对象约 60+ 个，分布在 9 个配置域**（通用 / 主数据 / 库位 / 收货 / 上架 / 库存控制 / UOM 与接口 / 补货 / 波次）。其中"必须集"约 20 个，其余按流程启用。实施复杂度主要来自 UOM 与接口两域，不来自业务规则。 | 〔高〕[cite:1] |
| 5 | **库位有"角色二分"**：Reserve Location（储备位）vs Active Location（活动/拣货位），再加 Task Zone Movement（任务区移动）与附加属性。这是上架、补货、拣选三条链路的共同底座。 | 〔高〕[cite:1] |
| 6 | **盘点不止"全盘+循环"两档，而是四种时点**：Immediate Cycle Count（即时）、Delayed Cycle Count（延迟）、Cycle Count Tasks（任务化）、Cycle Count Triggers（触发器驱动）。任务可从 API 批量按物料生成。 | 〔高〕[cite:1][cite:5] |
| 7 | **集成是"实体推拉"，不是事务总线**：入站三类实体（主数据 / 业务对象 / 元数据）各有三种通道（REST Init Stage POST、SFTP、Excel 上传）；出站是 GET 拉取 + Outbound REST POST 推送（由计划进程触发）。核心机制是 **Init Stage（暂存）+ 异步处理**。 | 〔高〕[cite:2][cite:3] |
| 8 | **认证支持 Basic 与 OAuth 2.0**（Resource Owner Password、Authorization Code 两种授权；`scope` 当前不支持，须填占位值）；与 OIC 的对接是官方推荐路径。 | 〔高〕[cite:2] |
| 9 | **AI 层（26A–26D）已经 API 化**：`GET Wave Stats`、`resume failed wave`、`assess inventory availability`（wave 前模拟）、`chaining API`。这意味着"AI 建议"与"业务动作"之间是可分离的读写接口，而不是黑盒。 | 〔高〕[cite:2][cite:5][cite:6] |
| 10 | **对本项目最有价值的三个增量**（详见 §9）：Reserve/Active 库位角色 + 任务区（R13）、Init Stage 暂存式集成契约（R14）、波次前"只读模拟可用量"（R15）。**最不值得跟进**的是 UOM 多层配置、Label Designer、MHE 协议族。 | 〔推断，基于前 9 条〕 |

---

## 1. 产品定位：Fusion WMS 到底是什么

### 1.1 名称与文档体系

| 名称 | 出现位置 | 说明 |
|---|---|---|
| Oracle Fusion Cloud Warehouse Management | 产品页、Readiness、26A–26D What's New | 正式产品名 |
| Oracle Warehouse Management (WMS) Cloud | 用户帮助、实施指南、集成 API 指南 | 同一产品的历史名/简称 |
| Oracle Warehouse Management（EBS） | EBS 文档站 | **不同产品**：EBS 内的仓储模块 |

同一发布节奏下，WMS 与 Inventory、Order Management、Procurement、Transportation 一起随季度更新（26A/26B/26C/26D）。〔高〕[cite:4][cite:5][cite:6]

### 1.2 在 SCM 套件里的位置

| 相邻系统 | 与 WMS 的关系 | 证据 |
|---|---|---|
| **Fusion Inventory Management** | 库存账与主数据的上游/下游；WMS 接收 PO、ASN、订单、工单（齐套）、移动请求，回传收货确认、库存历史、发运确认 | 〔高〕[cite:3] |
| **Fusion Order Management** | 销售订单进 WMS 成为出库订单，WMS 回传发运 | 〔高〕[cite:3] |
| **Fusion Procurement** | PO / ASN 下发；26A 起有"收货确认预置集成"与"直采物料映射" | 〔高〕[cite:5] |
| **Fusion Manufacturing** | 工单作为齐套（kitting）载体 | 〔高〕[cite:3] |
| **Fusion Transportation / GTM** | 装载、路线、承运人、面单；月台预约 | 〔中〕[cite:13] |
| **MHE / 自动化设备** | 通过专属 REST/SFTP 消息对接（波次与补货拣选信息、OBLPN 发运信息） | 〔高〕[cite:2][cite:3] |

### 1.3 能力边界（三层）

```
Fusion Inventory Management   单据闭环：预留 → 拣货波次 → 拣货确认 → 发运确认
        ↓ 业务实体推拉
Fusion Warehouse Management   场内核：LPN / 库位 / 上架 / 波次 / 拣选 / 包装 / 补货 / 盘点
        ↓ MHE 接口
自动化设备（AMR/AGV/输送/分拣/称重）  只有消息契约，不承载业务状态
```

三条边界要写清：

1. **WMS 不拥有成本与财务。** 本文取证范围内没有任何成本核算、GL 过账内容；这些留在 Inventory/ Cost Management。
2. **WMS 不拥有主数据权威源。** WMS 内可维护 Items / Locations / Vendors 等副本，但由 Fusion 通过接口推送（集成实体清单把 item、location 明确列为 Master data）。〔高〕[cite:3][cite:1]
3. **WMS 不替代设备控制。** MHE 只收发消息（波次拣选信息、补货拣选信息、OBLPN 发运信息），业务状态仍在 WMS。〔高〕[cite:3]

---

## 2. 组织与权限模型

### 2.1 Facility ⊃ Company

| 概念 | 含义 | 证据 |
|---|---|---|
| **Facility** | 物理设施（仓/DC），配置的顶层隔离单位；Facility Parameters 在此层 | 〔高〕[cite:1] |
| **Company** | 设施内的业务公司；在 Company 界面新建后**自动加入当前登录 Facility** | 〔高〕[cite:1] |
| **Parent-Child Company Hierarchy** | 公司支持父子层级，用于跨公司可见性 | 〔高〕[cite:9] |
| **SuperUser** | 在父公司层创建，对该 Facility 下所有公司可见 | 〔高〕[cite:1] |
| **Child User** | 在公司层创建，仅访问该公司 | 〔高〕[cite:1] |

**设计含义**：Facility 是"物理/配置"维度，Company 是"业务/数据可见性"维度。二者不是 1:1，一个设施可以承载多个公司（典型 3PL / 多货主）。这与 ERP 的"法人→工厂→库存组织"三段并不等价。

### 2.2 用户 → 组 → 菜单（功能开关）

| 层 | 内容 | 关键规则 |
|---|---|---|
| 用户 | 可属多个组；登录时选一个默认组 | 用户默认组决定其 RF 菜单与默认 UI 菜单 |
| 组（Group） | 持有 **UI 菜单 + RF 菜单 + VBCS 菜单**，以及 Permissions | 同组用户共享同一套菜单 |
| 菜单（Menu） | 由"屏幕/模块"组成 | **模块未加入菜单 ⇒ 该功能在界面上不存在** |

〔高〕[cite:1][cite:9]

三条实施经验（来自配置指南原文语义）：

1. 配置前要先把待配置的 UI 模块加进菜单，否则"配置项找不到"。
2. RF 事务同理，未加入 RF 菜单的 RF 操作无法执行。
3. OAuth2 管理这类高权限屏幕，即使加进菜单也需组权限 `OAuth2 / Manage OAuth2 Applications` 才能访问。〔高〕[cite:2]

### 2.3 与本项目权限模型的对照

| Fusion WMS | 本项目 | 差异 |
|---|---|---|
| Facility | org / 组织 | 本项目 org 是账务与数据域单位，无"设施"层 |
| Company（Facility 内） | org（或 org 下的公司维度） | 本项目一个 org 一个账；多货主需额外建模 |
| Group + Menu | role + menu/permission | 语义接近，但本项目没有"RF 菜单"这一执行端概念 |
| SuperUser / Child User | 跨 org 超级管理员 / org 内用户 | 语义可直接映射 |

---

## 3. 配置地图（按端到端流程）

配置指南的组织顺序即"收货 → 发运"，但明确说明**顺序不强制，只要前置满足可任意顺序配置**。〔高〕[cite:1]

| # | 配置域 | 关键配置对象 | 何时必须 | 平台对应 |
|---|---|---|---|---|
| 1 | 通用 | Facility、Company、Custom Menu、Group、User Profiles、Facility Parameters、Company Parameters、Sequence Counters、Barcode Types、Literals、Messages | 全部必配 | 租户/组织/角色/菜单/编号规则 |
| 2 | 主数据 | Locations、Items、Vendors、Ship-To Company、Carriers、Ship Vias、Stores、Routes、Assets | 全部必配 | locations / items / supplier / carrier |
| 3 | 库位主数据 | **Reserve Locations / Active Locations / Task Zone Movements / 附加属性** | 有上架/补货/拣选才需要 | 仅 locations 树，缺角色与属性 |
| 4 | 收货 | RF 模块、Pre-Receiving、Receiving Setup、Sorting、Inbound Sorting、Receiving & Cross Dock | 有入库才需要 | receipt，无预约/分拣/越库 |
| 5 | 上架 | Item Putaway Types、Location Size Types、Putaway Priority、Putaway Rules、RF Putaway、Putaway Error Messages | 启用系统上架才需要 | **缺失**（前篇 R5） |
| 6 | 库存控制 | Inventory Adjustment、Container Split、Lock Codes、Create LPN、Immediate/Delayed Cycle Count、CC Tasks、CC Triggers | 库存运维必备 | adjustment / count / HU 拆分（部分） |
| 7 | UOM 与接口 | UOM 配置、UOM Literals、Company Specific Configuration、Facility Interface、Package UOM、Input/Output Interface、Label Designer | 有集成或包装必配 | UOM 已有基础；接口另论 |
| 8 | 补货 | Replenishment Template、Replenishment Operations | 有储备位/拣货位分离才需要 | **缺失**（前篇 R7） |
| 9 | 波次 | Waving Overview、Wave Template | 有出库才需要 | **缺失**（前篇 R6） |

〔高〕[cite:1]

**规模判断**：九个域里，**域 1–2 是任何项目都绕不开的前置**；域 3–9 是按流程"按需启用"。真正的实施风险集中在三处：

1. **UOM 域**（多重转换 + 公司级覆盖 + 包装 UOM）；
2. **菜单/权限域**（漏配 = 功能不可见，且不报错）；
3. **上架/补货规则域**（规则无解会卡住现场作业，必须留例外路径）。

---

## 4. 端到端流程深挖

### 4.1 入库：预约 → 收货 → 分拣 → 上架

| 阶段 | 关键动作 | 关键配置/对象 | 证据 |
|---|---|---|---|
| 预约 | Dock Appointment、Trailer 到场 | 月台/预约配置 | 〔中〕[cite:13] |
| 预收货 | Pre-Receiving（预先建 ASN/收货预期） | Pre-Receiving 模块 | 〔高〕[cite:1] |
| 收货 | 按 Load / 按 ASN 收货、ASN 校验（IB Shipment verification） | Receiving Setup、RF 模块 | 〔高〕[cite:1][cite:2] |
| 质检 | QC 环节在收货流程内 | Receiving Setup | 〔高〕[cite:8] |
| 分拣 | Inbound Sorting / Sorting and Receiving | Sorting 配置 | 〔高〕[cite:1] |
| 越库 | 收货时直接分流到出库（Receiving and Cross Dock） | 越库配置 | 〔高〕[cite:1] |
| 上架 | 系统指导上架 / 建议上架 / 例外指定 | Putaway Types/Rules/Priority/Size Types | 〔高〕[cite:1] |

**要点**：入库不是一条直线，**越库是收货环节的一个分支决策**。这决定了数据模型上"收货单"必须能在收货完成前就与"出库需求"关联。

### 4.2 库内：容器、锁码、调整、任务区、储位重排

| 能力 | 说明 | 证据 |
|---|---|---|
| LPN 创建/合并/拆分 | Create LPN、Container Split；26A 允许"部分已分配 IBLPN 改数量" | 〔高〕[cite:1][cite:5] |
| 锁码（Lock Code） | 独立于库存状态的附加禁令，可多码叠加 | 〔高〕[cite:1] |
| 库存调整 | Inventory Adjustment（带原因码） | 〔高〕[cite:1] |
| 任务区移动 | Task Zone Movements：在 Reserve/Active 之间按任务区搬移 | 〔高〕[cite:1] |
| 储位重排 | Reslotting Workbench（26A 起 Redwood 化）：按动销调整储位 | 〔高〕[cite:5] |
| 原因码治理 | 26A 起原因码可按**组与模块类别**分别管控 | 〔高〕[cite:5] |

**储位重排（Reslotting）值得注意**：它把"上架策略"从一次性决策扩展为**周期性优化**（把高频 SKU 挪到黄金库位）。前篇未覆盖此域。

### 4.3 出库：订单 → 波次 → 拣选 → 包装 → 复核 → 装载

| 阶段 | 关键机制 | 证据 |
|---|---|---|
| 订单接入 | 业务实体经 Init Stage 进入（REST/SFTP/Excel） | 〔高〕[cite:2][cite:3] |
| 波次 | Wave Search → Allocation Mode → Task Creation → Wave Template 四段装配 | 〔高〕[cite:10] |
| 拣选 | Non-cubed / Zone / Cubed 三种模式；拣货车（Pick Cart）可查看已分配 SKU 明细（26A） | 〔高〕[cite:9][cite:5] |
| 包装 | Pack with Wave、Autopack、Direct Allocation、Repack；26A 起移动端合并/重包应用包装限制规则 | 〔高〕[cite:9][cite:5] |
| 复核 | Outbound Audit（按规则抽检） | 〔高〕[cite:9] |
| 装载/发运 | LTL 装载、Parcel Manifest、GDD 打印校验（26A）、OBLPN 追踪号回写 API | 〔高〕[cite:9][cite:5][cite:2] |
| 波次统计 | 26A 新增 `GET Wave Stats` REST API | 〔高〕[cite:5] |

### 4.4 盘点：四种时点，而非一种单据

| 类型 | 触发方式 | 适用 |
|---|---|---|
| Immediate Cycle Count | 现场即时发起（RF） | 发现异常立刻核 |
| Delayed Cycle Count | 延迟出任务，稍后执行 | 不打断当前作业 |
| Cycle Count Tasks | 任务化盘点（可批量按物料通过 API 生成，26A） | 计划性循环盘点 |
| Cycle Count Triggers | 触发器驱动（如库存变动后触发） | 自动化盘点策略 |

〔高〕[cite:1][cite:5]

配套还有"重盘提示控制"（26A：Mobile Cycle Count Location/LPN 事务可控制是否提示重盘）与 26B 的 AI 差异摘要。〔高〕[cite:5][cite:8]

### 4.5 齐套与增值

工单（work order）作为齐套载体进入 WMS，与波次结合完成 kitting / de-kitting；VAS 通过可配置的自定义流程执行。〔高〕[cite:3][cite:9]

---

## 5. 集成契约（本篇最重要的一章）

### 5.1 实体分类

| 类别 | 例子 | 入站 | 出站 |
|---|---|---|---|
| **主数据** | item、location、item barcode、supplier、destination facility/company、user | REST Init Stage（POST）/ SFTP / Excel | REST GET 拉取 |
| **业务对象** | inbound shipments、purchase orders、orders、work orders（kits）、movement requests | REST Init Stage（POST）/ SFTP / Excel | REST GET 拉取 |
| **元数据** | literal、messages | Excel 上传 | — |
| **事务数据** | allocations、inventory、tasks | — | REST GET 拉取 |
| **历史/汇总/抽取** | inventory history、inventory summary、data extracts | — | **计划进程 + Outbound REST POST 推送** / SFTP |
| **MHE/自动化** | 波次与补货拣选信息、OBLPN 发运信息 | 专用 REST POST | Outbound REST POST / SFTP |

〔高〕[cite:3]

### 5.2 三种入站通道

| 通道 | 格式 | 适用 |
|---|---|---|
| REST **Init Stage Interface**（POST） | JSON（默认）/ XML | 系统间集成主路径 |
| SFTP | 分隔符平面文件 / XML | 批量文件 |
| 直接文件上传 | Excel 模板 | 元数据、少量主数据 |

〔高〕[cite:2][cite:3]

**关键机制**：Init Stage 是"**先落暂存、再异步处理**"，不是同步写业务表。这解释了两件事：
- 集成失败会在暂存层留痕，可重放；
- 业务侧的校验（如物料不存在）在异步阶段才暴露。

### 5.3 出站两条路径

| 路径 | 方式 | 典型用途 |
|---|---|---|
| 拉取 | REST GET | 主数据、业务对象、allocations/inventory/tasks 快照 |
| 推送 | Outbound REST POST（计划进程触发） | 库存历史、库存汇总、数据抽取 |
| 文件 | SFTP 平面文件 | 同上 |

WMS 侧还要维护 **Output Interface 配置**（含 OAuth2 字段，默认隐藏、按需显示）。〔高〕[cite:2][cite:3]

### 5.4 认证

| 方式 | 说明 |
|---|---|
| Basic Auth | WMS 用户名/密码 |
| OAuth 2.0 — Resource Owner Password | 用户名密码换 token；Access Token URI：`https://<wms-domain>/<env>/api/oauth2/token/` |
| OAuth 2.0 — Authorization Code | 需配置 Redirect URI（OIC 为 `https://<oic-host>:<oic-port>/icsapis/agent/oauth/callback`） |
| scope | **当前不支持**，OIC 必填时填占位值（如 "Read Write"） |

〔高〕[cite:2]

OAuth 应用在 WMS 内通过 `api/oauth2/applications` 屏幕注册，生成 Client Id / Client Secret，且受组权限保护。〔高〕[cite:2]

### 5.5 关键 API 清单（25B 指南目录）

| API | 用途 |
|---|---|
| Init Stage Interface | 入站暂存（主路径） |
| Run Stage Interface / Run MHE Stage Interface | 触发暂存处理 |
| Create LPN / Induct LPN / Load LPN / Divert Confirm | 容器与分拣设备操作 |
| Assign OBLPN to Load / Update OBLPN Tracking Number / Update Carrier LPN Label | 发运与面单 |
| From MHE Distribution Pack / Short | 设备侧分配结果回传 |
| Entity Update API | 通用实体更新 |
| Update Output Interface | 出站接口维护 |

〔高〕[cite:2]

26A 新增：`GET Wave Stats`、合并补货 API（Consolidated Replenishment）、链式调用 API（Chaining API）、批量生成按物料的循环盘点任务 API、Data Extract API 过滤增强。〔高〕[cite:5]

### 5.6 三条判断

1. **WMS 是"被推入/被拉出"的系统，不是事务总线。** 所有跨系统一致性都靠"暂存 + 幂等 + 对账"三件套，而不是分布式事务。
2. **主数据方向单向下行**（Fusion → WMS），WMS 侧修改不会被回写；因此主数据治理必须在 Fusion 侧完成。
3. **AI 与自动化的接口是读接口 + 少量写动作**（resume wave、release task、generate task），意味着本项目若做类似能力，可以只暴露"查询 + 动作"两类 API，不必把 AI 嵌入业务服务。

---

## 6. AI 层（26A–26D）

| 版本 | 名称 | 类型 | 能力 |
|---|---|---|---|
| 26A | Wave Research Advisor | Agent | 分析波次执行结果、定位根因、给优化建议 |
| 26A | Task Management Assistant | Agent | 识别缺计划发运日期的风险订单，支持快速改优先级 |
| 26A | Inventory Expiry Assistant | Agent | 分析批次剩余保质期，列出已过期/即将过期库存 |
| 26B | Warehouse Operations Workspace | Agentic App | 跨库存/入库/出库/人力活动监控并给纠正建议；盘点差异 AI 摘要 |
| 26D | Warehouse Execution Command Center | Agentic App | 面向出库：风险订单、受影响波次、延迟任务、短拣、拣选瓶颈、补货依赖；可钻取、**波次前模拟可用量**、优先/释放任务、**恢复失败波次** |

〔高〕[cite:5][cite:6][cite:7][cite:8]

**提炼**：这些 Agent 的能力边界高度一致——**观察 → 解释 → 建议 → 有限动作**，且动作都通过显式 API（模拟、恢复、释放）落地。没有"AI 直接改库存"的路径。

---

## 7. 26A 版本增量中的"结构性信号"

从 26A What's New 的 30+ 条中挑出对建模有意义的：

| 增量 | 信号 |
|---|---|
| Redwood Mobile WMS（条码预处理、LPN/托盘拍照、更多屏幕迁移） | 移动端从"终端模拟"走向"原生体验"；影像成为库存证据的一部分 |
| Reslotting Workbench（Redwood） | 储位优化成为常规运营动作 |
| Reason Code Handling by Groups and Module Category | 原因码从全局字典变为**按组/模块分域管控** |
| Item-Specific Intraclass UOM Conversions | UOM 转换开始支持物料级覆盖，说明"全局 UOM 表"不够用 |
| Purge Retention Period | 数据保留期可配置，历史数据治理前移 |
| Chaining API | 把"多步操作"封装成一次调用，减少集成往返 |
| Consolidate Replenishment API | 补货面向自动化设备做批量合并 |
| Bulk Create Item-driven Cycle Count Tasks API | 盘点从"人工发起"转向"系统批量生成" |

〔高〕[cite:5]

---

## 8. 实现复杂度与常见坑

| # | 坑 | 现象 | 规避 |
|---|---|---|---|
| 1 | **菜单即功能开关** | 按文档找不到配置屏 | 配置前先把模块加入组菜单并给权限 |
| 2 | **UOM 双层覆盖** | 同一物料在不同设施换算不一致 | UOM 在 Facility/Company 两层配置，先定"哪层是权威" |
| 3 | **上架规则无解** | 现场收货后无目标库位，作业卡住 | 必须配置建议上架/例外指定路径 |
| 4 | **盘点靠触发器** | 手工建单永远盘不到关键物料 | 用 Cycle Count Triggers + 任务模板 |
| 5 | **主数据单向** | 在 WMS 改物料，Fusion 不认 | 主数据只在 Fusion 改 |
| 6 | **Init Stage 异步** | 接口返回成功但业务未生成 | 以暂存层状态 + 业务表双重校验 |
| 7 | **scope 不支持** | OIC 连接校验失败 | 填占位值 |

〔高〕[cite:1][cite:2][cite:3]

---

## 9. 对本项目的增量建议（承接前篇 R1–R11）

> 前篇 R1–R11 仍然有效，此处只列**因深入而新增或修正**的部分。

| # | 建议 | 优先级 | 依据 | 代价 |
|---|---|---|---|---|
| R12 | **若要多法人/多货主仓，需在 org 之上引入"设施（facility）"层**；否则保持单 org，不要半吊子 | P0（决策） | Oracle 的 Facility⊃Company 是硬隔离，混用会导致权限与数据可见性失真 | 0 代码（决策），实施代价大 |
| R13 | **库位补"角色"维度**：`reserve` / `active`（拣货位），并支持"任务区（task_zone）"；`zone` 现有枚举不足以表达 | P0 | 上架、补货、拣选三条链路的共同前置；Oracle 的 Active/Reserve + Task Zone 是直接证据 | 1 次迁移 + 校验 |
| R14 | **外部集成采用"暂存表 + 异步处理 + 可重放"模式**，与本项目既有 import staging 对齐；不引入同步分布式事务 | P1 | Oracle Init Stage 的实证；前篇 R6/R7 的执行链都依赖此契约 | 复用现有 staging，0 新架构 |
| R15 | **波次前提供"只读可用量模拟"**（不产生预留、不落账），先于真实分配 | P1 | 26D Command Center 的 "simulate inventory availability before waving" | 1 个只读服务 |
| R16 | **锁码建独立多对多表**（`inventory_lock`），与 `stock_status` 分离，允许叠加 | P1 | 前篇 R8 的具体载体 | 1 表 + 可用量口径 |
| R17 | **储位重排（reslotting）作为 P2 域**，先只做"建议清单"不做自动搬移 | P2 | 26A Reslotting Workbench | 1 个报表/建议服务 |
| R18 | **原因码按业务域分域管控**（收货/调整/盘点/发运各自可用集合），不做全局大字典 | P2 | 26A Reason Code by Groups and Module Category | 1 个映射配置 |
| R19 | **不跟进**：UOM 多层覆盖（本项目 UOM 单一权威）、Label Designer、MHE 协议族、Redwood 移动端 | — | 与平台定位不匹配 | — |

**修正前篇一处判断**：前篇把"任务引擎复用"列为 P1 的 R4，深入后建议**前置为 P0**——因为 Oracle 的上架/拣选/补货/盘点全部以任务为执行原子，若任务类型与挂接契约不定，R13/R5/R6/R7 都无法落地。

---

## 10. 未决与低置信度

| 项 | 说明 | 处理 |
|---|---|---|
| Facility 与 Fusion Inventory Organization 的映射关系 | 官方文档分别描述，未找到一对一的映射声明 | 实施 R12 前查 Inventory 的 Organization 配置文档 |
| Location "附加属性"的具体字段集 | 配置指南仅有章节名 "Additional Location Attributes" | 实施 R13 前查该节原文 |
| 26D Command Center 的"模拟可用量"是否会创建临时预留 | 只确认能力存在，未确认副作用 | 实施 R15 前查 26D 帮助 |
| Reslotting 的触发周期与算法 | 仅知工作台存在 | R17 立项前查 |
| 26C WMS 增量 | 本次未取 26C What's New 原文 | 需要时补 |

---

## 11. 来源

[cite:1] Oracle Warehouse Management Cloud Implementation and Configuration Guide Release 26B — https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmim/implementation-and-configuration-guide.pdf
[cite:2] Oracle Warehouse Management Cloud Integration API Guide Release 25B — https://docs.oracle.com/en/cloud/saas/warehouse-management/25b/owmap/integration-api-guide.pdf
[cite:3] Inbound and Outbound Integration Entity Types for Warehouse Management (25D) — http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faips/wm-inbound-outbound-integration-entities.html
[cite:4] Oracle Warehouse Management Cloud Online Help Release 26B — https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmol/online-help.pdf
[cite:5] Oracle Fusion Cloud Warehouse Management 26A What's New — https://docs.oracle.com/en/cloud/saas/readiness/logistics/26a/wms26a/26A-wms-wn-t71641.htm
[cite:6] Oracle Fusion Cloud Warehouse Management 26D What's New: Warehouse Execution Command Center — http://docs.oracle.com/en/cloud/saas/readiness/logistics/26d/wms26d/26D-wms-wn-f51823.htm
[cite:7] Modernizing Logistics Operations with Oracle: AI Agents, Mobile, and Redwood UI Innovations — https://blogs.oracle.com/scm/log-ai-innovations-26a
[cite:8] Spotlight of Fusion Supply Chain 26B — https://download.oracle.com/ocomdocs/global/apps_26B/scm/generic/spot/SCM_26B_Spotlight.pdf
[cite:9] Oracle Warehouse Management Cloud User Guide（目录与模块结构）— https://docs.oracle.com/cloud/owm20b/owmcs_gs-cloud/OWMSU/toc.htm
[cite:10] Creating Wave Templates — https://docs.oracle.com/en/cloud/saas/warehouse-management/20d/owmol/user/topics/creating_wave_templates.html
[cite:11] How the Reserve, Pick, and Confirm Shipments Process Works（Fusion Inventory）— https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/faims/how-the-reserve-pick-and-confirm-shipments-process-works.html
[cite:12] Oracle Warehouse Management User's Guide（EBS WMS）— https://docs.oracle.com/cd/E18727_01/doc.121/e13433/T211976T317761.htm
[cite:13] Oracle Warehouse Management Datasheet — https://www.oracle.com/a/ocom/docs/applications/scm/warehouse-management-cloud-ds.pdf
[cite:14] Oracle Warehouse Management Cloud Getting Started Guide Release 26A — https://docs.oracle.com/en/cloud/saas/warehouse-management/26a/owmcg/getting-started-guide.pdf
