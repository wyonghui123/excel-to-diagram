# 头部 EAM 产品横向研究：Maximo、HxGN EAM、IFS Cloud（附 SAP/Fusion 对照）

> 版本 v1.0 · 2026-11-22 · 性质：只读研究（不含代码改动、不提交）
> 关联：[资产域统一模型草案](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)、[SAP 业务资产管理](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-operational-asset-management-2026-11-22.md)、[Fusion 业务资产管理](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-operational-asset-management-2026-11-22.md)
> 证据口径：IBM 官方文档（ibm.com/docs）、IFS 官方文档（docs.ifs.com）可直接取证；Hexagon 官方文档门户为 JS 应用，正文取自 HxGN EAM 在线帮助的公开镜像（内容为官方帮助原文），标注 `〔镜像〕`；查不到的一律标 `〔待复核〕`。

---

## 0. 结论摘要

| # | 结论 | 对平台的直接影响 |
|---|---|---|
| 1 | 头部产品的**身份模型只有四种流派**：SAP 双主数据（FL + Equipment）、Maximo 双主数据（Location + Asset + System 视图）、HxGN 四类统一超类（Location/System/Position/Asset）、IFS 单主数据双类型（Functional/Serial Object） | 平台不必发明第五种；在「双轴」与「单表双类型」之间选 |
| 2 | **共性**：都有一个「功能/位置层级」+ 一个「可移动的实体对象」；差别在**用几张主表、位置是否单值、是否允许一个功能位放多台设备** | 平台的 `functional_location + equipment` 方向正确 |
| 3 | Maximo 的 `System` 是**位置的多父视图**，不是第二套主数据；资产只挂一个 Location、一个 Parent | 平台若要做「跨树系统视图」，应做 N:M 视图，不要做第二棵树 |
| 4 | HxGN 的 `Position` = 功能位置，`Asset` = 填充该位置的实体；一个 Position 可由多台 Asset 填充 | 平台的 FL 1:N 安装已经覆盖；无需新增 Position 主对象 |
| 5 | IFS 证明「单表 + 类型判别 + Object Level」也能表达双轴；`Object Level` 同时约束层级深度与能否挂序列号 | 平台可借 `object_level` / `serials_allowed` 配置，减少硬编码 |
| 6 | PM 最深的是 Maximo：**fixed/floating + lead time + seasonal + extended date + Master PM + Job Plan 序列** | 平台的 `maintenance_item` 需要补 fixed/floating、提前期、季节窗口、延伸到期 |
| 7 | HxGN 的 **major/minor PM 嵌套 + Bypassed** 是停机检修场景的关键能力 | 平台 P1 增加 `parent_item_id` 与 `bypass_until` |
| 8 | IFS 的 **PM Program（可复用模板 + 修订）→ PM Action → PM Plan** 把「模板」和「实例」分得最清楚 | 平台 `maintenance_task_list` 与 `maintenance_plan` 之间可加「计划模板」层 |
| 9 | 工单状态有三种流派：SAP/Maximo 多状态严格转换、Fusion 少状态、IFS 阶段化可跳步/可重开 | 平台现有 5 态 + 时间戳是合理折中；不建议照搬 Maximo 的 10+ 状态 |
| 10 | 四家都支持「多资产工单」；平台当前一单一设备，需要补 `work_order_equipment` | 停机检修、车队、批量巡检都要求多资产 |
| 11 | 故障体系最深的是 Maximo（Failure Class 1–4 级）与 IFS（按 Item Class 的结构化故障树） | 平台 `failure_catalog` 应加层级与适用物料类，而不是扁平码表 |
| 12 | 保修判定四家一致：**时间或计量，先到者**；IFS 只对序列化物料 | 平台保修加 `basis` + `meter_limit`，P1 |

---

## 1. 产品格局

### 1.1 为什么选这三家

| 产品 | 定位 | 选它的理由 |
|---|---|---|
| **IBM Maximo Application Suite / Manage** | 资产密集型行业 EAM + APM 套件 | 全球 EAM 标杆，对象模型与 PM 深度最完整 |
| **Hexagon HxGN EAM**（原 Infor EAM） | 资产密集型 + 线性资产 + GIS/BIM + 车队/设施 | 四类设备模型与 major/minor PM 很有辨识度 |
| **IFS Cloud EAM** | 航空、国防、能源、制造、服务 | 单表双类型 + Object Level + PM 修订模型，代表另一种抽象路线 |
| SAP S/4HANA Asset Management | 大型制造/流程行业 | 已单独研究，作对照基线 |
| Oracle Fusion Maintenance | Oracle 生态 | 已单独研究，作对照基线 |

### 1.2 定位对比

| 维度 | Maximo | HxGN EAM | IFS Cloud | SAP | Fusion |
|---|---|---|---|---|---|
| 强项行业 | 航空、核能、油气、交通、公用、市政、制造、设施 | 资产密集、线性资产、GIS/BIM、车队、设施、医疗 | 航空维修、国防、能源、制造、服务 | 制造、流程、大型集团 | Oracle 生态、项目型 |
| 身份模型 | Location + Asset + System | Location/System/Position/Asset 四类 | Functional/Serial Object 双类型 | FL + Equipment | IB Asset |
| PM 深度 | 最深 | 深（嵌套/Bypassed） | 深（模板/修订） | 深（策略/周期） | 中（Program/Forecast） |
| 工单状态 | 多状态严格转换 | 阶段化 + 授权 | 阶段化可跳步/重开 | CRTD/REL/TECO/CLSD | 5 态 |
| 移动/离线 | 强 | 强（Digital Work） | 强 | 中 | 中 |
| 线性资产 | 支持 | 强（线性/GIS） | 支持 | 支持（LAM） | 路线 |
| 实施复杂度 | 高 | 高 | 中高 | 高 | 中 |

### 1.3 第二梯队与邻接（定位性观察，未取证）

- 轻量 EAM：Fiix（Rockwell）、eMaint（Fluke）、UpKeep、Limble、Asset Essentials（Brightly）、Maintenance Connection——强在易用/移动/扫码，对象模型简化。
- 邻接：ServiceNow EAM/FSM、Microsoft Dynamics 365 Field Service、Salesforce Field Service——强在服务流程与工单协同，资产模型较浅。
- APM：IBM MAS Monitor/Health/Predict、HxGN APM、IFS APM——做状态监测与预测，不替代 EAM 主数据。

---

## 2. 身份模型：四种流派

### 2.1 五种实现对照

| 产品 | 功能/位置对象 | 实体对象 | 位置关系 | 层级 | 一张还是两张主表 |
|---|---|---|---|---|---|
| **SAP** | Functional Location（树） | Equipment | 设备安装到 FL，带使用期；同时点唯一 | FL 树 + 设备层级 | 两张 |
| **Maximo** | Location（树）+ System（视图） | Asset | 资产一个 `LOCATION`、一个 `PARENT` | Location 树 + Asset 树；System 可多父 | 两张（System 是视图） |
| **HxGN** | Location（顶层）/ System / Position | Asset | Location→System→Position→Asset；资产一个位置 | 四类统一 equipment 模型 | 一张超类 + 四类型 |
| **IFS** | Functional Object | Serial Object | Serial 的 `Current Position` 时点唯一 | Object Level 限制深度 | 一张表 + 两类型 |
| **Fusion** | （无独立 FL） | IB Asset | 资产属性 + 物理/逻辑层级 | 物理层级 + 逻辑层级 + 路线 | 一张 |

### 2.2 关键结论

1. **双轴是共性**：五家都能表达「功能位置/系统」与「实体设备」两类概念。
2. **差别在抽象层数**：
   - SAP：两个主对象，语义最清晰，集成成本最高。
   - Maximo：两个主对象 + 一个多父视图，适合「位置固定、系统跨树」的场景。
   - HxGN：一个超类四类型，表达力最强，实施/培训成本最高。
   - IFS：一个表两类型 + Object Level，最简洁，靠配置约束。
   - Fusion：一个资产对象 + 多层覆盖，最偏「资产中心」。
3. **平台不需要第五种抽象**。现有 `functional_location + equipment` 属于 SAP 流派，已被验证；需要补的是 Maximo 的「System 视图」与 IFS 的「Object Level」。

### 2.3 各流派优劣

| 流派 | 优势 | 代价 | 适用 |
|---|---|---|---|
| 双主数据（SAP/平台） | 语义清晰、权限/字段差异好表达、报表直观 | 两套编号、两套界面、关联表多 | 工厂/设施并重、需要强审计 |
| 双主数据 + 多父视图（Maximo） | 兼顾固定位置与跨树系统 | System 规则复杂、培训成本 | 管网/产线/跨区域系统 |
| 单超类四类型（HxGN） | 一套 API/一套层级，Position 支持多资产填充 | 抽象重、字段稀疏、查询复杂 | 大型资产密集、GIS 集成 |
| 单表双类型（IFS） | 模型最简、扩展快 | 类型差异靠配置、复杂场景要额外表 | 中大型、快速实施 |

---

## 3. 对象映射（统一概念 × 5 产品）

| 统一概念 | SAP | Maximo | HxGN | IFS | Fusion |
|---|---|---|---|---|---|
| 功能位置 | Functional Location | Location | Location / Position | Functional Object | （资产属性/逻辑层级） |
| 实体设备 | Equipment | Asset | Asset | Serial Object | IB Asset |
| 位置层级 | FL 树 | Location 树 | Location→System→Position | Object Level + 上级对象 | 物理层级 |
| 跨树系统 | （无） | System（多父视图） | System | （上级对象） | 逻辑层级 |
| 设备层级 | Equipment 父子 | Asset Parent | Asset 父子 | Belongs to Object | 物理层级父子 |
| 安装/位置时点 | Install/Dismantle 使用期 | 单 Location 字段 | 单位置 | Current Position + 移动史 | 分配/层级 |
| 计量定义 | Measuring Point | Meter | Meter（物理/逻辑） | Test Point + Parameter | Meter |
| 计量读数 | Measurement Document | Meter Reading | Meter Reading | Measurement | Meter Reading |
| PM 模板 | Task List | Job Plan / Master PM | PM Schedule | PM Program | Work Definition |
| PM 计划 | Maintenance Plan/Item | PM | PM Schedule | PM Action / PM Plan | Program / Requirement |
| 到期预测 | Scheduling | Next Due | Next Due | PM Plan | Forecast |
| 工单 | Maintenance Order | Work Order | Work Order | Work Order | Maintenance WO |
| 工单任务层 | Operation | Task / Work Plan | Activity | Work Task / Step | Operation |
| 请求/通知 | Notification | Service Request | Work Request / SR | Service Request | Notification |
| 故障代码 | Catalog | Failure Class 1–4 | RCM / VMRS | Structured Failure | Failure Set/Event |
| 保修 | Warranty | Warranty/Contract | Warranty | Warranty（仅序列化） | Warranty |
| 财务资产 | FI-AA Asset（字段） | （外部/财务） | （外部/财务） | Fixed Asset（另属） | Fixed Asset（N:M） |

---

## 4. 流程与状态

### 4.1 工单状态横向对比

| 产品 | 状态序列 | 特点 |
|---|---|---|
| **SAP** | CRTD → REL → (PCNF/CNF) → TECO → CLSD；Cancelled | 技术完成与财务关闭分离 |
| **Fusion** | Unreleased → Released → Completed → Closed；Canceled | 状态少，Completed 自动触发 |
| **Maximo** | WAPPR → APPR → WSCH → INPRG → COMP → CLOSE；WMATL/WPCOND/CAN/HISTEDIT | 状态最多，编辑规则按状态配置 |
| **HxGN** | Unfinished → Awaiting Approval → Approved → Awaiting Release → Released → Completed；Bypassed | 阶段化 + 授权 + 电子签名 |
| **IFS** | Work Request/Fault Report → Observed → Under Preparation → Prepared → (Assigned) → Released → Started → Work Done → Reported → Finished；可 Reopen | 阶段最细，允许跳步与反向 |

### 4.2 三种状态设计流派

1. **少状态 + 时间戳**（Fusion、平台现行）：`New/In Progress/Waiting/Resolved/Closed` + `released_at` / `technically_completed_at` / `closed_at`。易用，靠时间戳补审计。
2. **多状态 + 严格转换**（SAP、Maximo）：状态即门禁，配置复杂但表达精确。
3. **阶段化 + 可跳步/可重开**（HxGN、IFS）：贴近实际执行，但需要强授权与审计。

**平台建议**：保留 5 态 + 时间戳（流派 1），在 `work_order_operation` / `work_order_confirmation` 上补细粒度进度；不要引入 Maximo 的 10+ 状态。若未来做航空/国防，再评估 IFS 式阶段化。

### 4.3 PM 生成流程对比

| 产品 | 触发 | 关键参数 | 去重/跳过 |
|---|---|---|---|
| SAP | 时间/性能/条件 | 策略/周期、call horizon、completion requirement、shift | 上次未完成按 completion requirement |
| Fusion | 日历/仪表/条件 | Forecast Horizon、Next Work Order | Draft/Manual/Allow=No 不生成 |
| Maximo | 时间/计量/混合 | Frequency、Lead Time、Next/Estimated Due、Seasonal、Extended Date、Fixed/Floating | Floating 上次未完成不再生成 |
| HxGN | 频率/读数 | major/minor 嵌套、Bypassed、dormant | minor 仅在 major Released 时可 Bypass |
| IFS | Calendar/Event/Condition/Manual | PM Program 修订、PM Action、PM Plan | Condition 与最新测量冲突时不生成 |

### 4.4 请求 → 工单

| 产品 | 请求对象 | 转单规则 |
|---|---|---|
| SAP | Notification | 通知可无单；一单可挂多通知 |
| Maximo | Service Request | `Create Work` 生成 WO；SR 与 WO 可追溯 |
| HxGN | Work Request / Service Request | 部门 screener 筛选；SR 单号带 `SR.` 前缀 |
| IFS | Service Request | 生成 WO 初始状态 = Fault Report |
| Fusion | Notification | 通知独立；转单后回填 |

---

## 5. 业务逻辑差异（12 个维度）

| # | 维度 | 差异要点 | 平台取舍 |
|---|---|---|---|
| 1 | 资产位置 | SAP 使用期；Maximo 单 Location；HxGN 单位置；IFS Current Position | 使用期（SAP 式），保留历史 |
| 2 | 层级循环 | 四家都要求树；Maximo 的 System 可多父 | FL 树禁环；System 做 N:M 视图 |
| 3 | 计量 | Maximo 连续/表盘/特性 + Rollover；HxGN 物理/逻辑双表；IFS 测点+参数 | 测量点 + 读数；补 `logical_value` 与 `rollover_value` |
| 4 | 读数回退 | Maximo 需勾 Rollover；HxGN 日期必须在区间内；IFS 有 preliminary reading | 单调校验 + 冲销更正 |
| 5 | PM 类型 | Maximo fixed/floating；HxGN major/minor；IFS Program 修订 | 加 `pm_type`、`parent_item_id` |
| 6 | PM 提前 | Maximo Lead Time + Seasonal + Extended；SAP call horizon | 加 `lead_time_days`、`seasonal_window`、`extended_due_at` |
| 7 | 工单状态 | Maximo 最多；IFS 可跳步/重开 | 5 态 + 时间戳；P1 评估重开 |
| 8 | 多资产工单 | 四家均支持 | 加 `work_order_equipment` |
| 9 | 任务层级 | IFS Work Task→Step→Assignment；Maximo Task/Work Plan | P0 工序；P1 任务/步骤/派工 |
| 10 | 故障代码 | Maximo 1–4 级；IFS 按 Item Class 的结构化故障树 | 加层级 + 适用物料类 |
| 11 | 保修 | 四家均「时间或计量先到」；IFS 仅序列化 | 加 `warranty_basis` + `meter_limit` |
| 12 | 成本 | SAP 结算；Maximo 实际成本；HxGN 部门归集；IFS posting lines | 成本投影；有 GL 才结算 |

---

## 6. 各产品强项与不可照搬

### 6.1 IBM Maximo

**强项**

- PM 参数最完整：fixed/floating、lead time、seasonal、extended date、Master PM、Job Plan 序列轮换。
- 工单状态与编辑规则最细：WAPPR/APPR/WSCH/WMATL/WPCOND/COMP/CLOSE/HISTEDIT。
- 故障代码 1–4 级，和资产分类联动。
- 位置可多父（System），适合跨树系统视图。
- 套件化 APM：Monitor/Health/Predict/Visual Inspection。

**不可照搬**

- 10+ 状态与按状态的编辑规则，配置/培训成本高。
- System 多父模型对平台是额外复杂度，除非明确有跨树系统需求。
- 表名/字段是社区通用叫法，官方页未逐一列；实施前需按版本文档核对。

### 6.2 HxGN EAM

**强项**

- 四类 equipment（Location/System/Position/Asset）表达力最强；Position 支持多台 Asset 填充。
- 物理表/逻辑表双表，PM 强制基于逻辑表，解决翻表/更换表后的累计问题。
- major/minor PM 嵌套 + Bypassed，适合停机检修。
- 部门驱动默认库房、成本归集、请求筛选人。
- 巡检路线、Permit to Work、RCM/VMRS、GIS/BIM。

**不可照搬**

- 四类超类抽象重，字段稀疏，查询/权限复杂；平台用 FL + Equipment 已能覆盖。
- major/minor 与 Bypassed 规则多，P0 不宜引入。
- 官方文档门户抓取困难，本稿部分来自公开镜像，实施前需按官方 Help 复核。

### 6.3 IFS Cloud

**强项**

- 单表双类型 + Object Level：模型最简，扩展快；`Serials Allowed` 控制能否挂序列。
- PM Program（可复用模板 + 修订）→ PM Action → PM Plan，模板/实例分离最清楚。
- Work Order → Work Task → Step → Assignment，执行层最细。
- Service Request 生成 WO 初始状态 = Fault Report，请求与故障天然衔接。
- 结构化故障树按 Item Class 带入，纠正措施模板化。
- 航空/国防行业深度（CAMO/Maintenix 传承）。

**不可照搬**

- 单表双类型在平台会造成字段稀疏与权限复杂；平台两张主表更清晰。
- 阶段化状态 + 可跳步/重开，需要强审计；P0 不引入。
- Work Task/Step/Assignment 三层对 P0 过重，P1 再评估。

---

## 7. 对统一模型 v0.2 的修订建议

> 在 [资产域统一模型草案](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md) 基础上增量修订，不改已有决策。

| # | 修订 | 来源 | 优先级 |
|---|---|---|---|
| M1 | `functional_location` / `equipment` 增加 `object_level_id` 与 `serials_allowed` | IFS | P0 |
| M2 | 新增 `asset_system` + `asset_system_member`（N:M 视图），不改 FL 主树 | Maximo | P1 |
| M3 | `measurement_document` 增加 `logical_value`（全寿命累计）与 `is_rollover`；PM 一律用逻辑值 | HxGN / Maximo | P0 |
| M4 | `maintenance_item` 增加 `pm_type`（FIXED / FLOATING）、`lead_time_days`、`seasonal_from/to`、`extended_due_at` | Maximo | P0 |
| M5 | `maintenance_item` 增加 `parent_item_id` 与 `bypass_until`（major/minor + 绕过） | HxGN | P1 |
| M6 | `maintenance_plan` 增加 `task_list_rotation`（一个计划轮换多个任务清单） | Maximo | P1 |
| M7 | 新增 `maintenance_program`（可复用模板 + 修订）位于任务清单与计划之间 | IFS | P1 |
| M8 | 新增 `work_order_equipment`（多资产工单，主设备标记） | 四家 | P0 |
| M9 | 新增 `work_task` / `work_task_step` / `work_assignment` | IFS | P1 |
| M10 | `failure_catalog` 增加 `parent_code_id` + `level`（最多 4 级）与 `item_class_id` 适用范围 | Maximo / IFS | P0 |
| M11 | 新增 `inspection_route` + `route_point`（巡检路线） | HxGN / Fusion | P1 |
| M12 | `warranty_coverage` 增加 `basis`（TIME / METER / BOTH）与 `meter_limit` | 四家 | P1 |
| M13 | `work_order` 增加 `reopen_count` / `reopened_at`（P1 评估） | IFS | P2 |
| M14 | 保留 5 态 + 时间戳，不引入 Maximo 状态集 | 平台现状 | 已定 |

### 7.1 修订后的对象增量清单

| 对象 | 变更 | 优先级 |
|---|---|---|
| `functional_location` | + `object_level_id`、`serials_allowed` | P0 |
| `equipment` | + `object_level_id`、`serials_allowed` | P0 |
| `asset_system` / `asset_system_member` | 新增（N:M 视图） | P1 |
| `measurement_document` | + `logical_value`、`is_rollover` | P0 |
| `maintenance_item` | + `pm_type`、`lead_time_days`、`seasonal_from/to`、`extended_due_at`、`parent_item_id`、`bypass_until` | P0/P1 |
| `maintenance_program` | 新增（模板 + 修订） | P1 |
| `work_order_equipment` | 新增（多资产） | P0 |
| `work_task` / `work_task_step` / `work_assignment` | 新增 | P1 |
| `failure_catalog` | + `parent_code_id`、`level`、`item_class_id` | P0 |
| `inspection_route` / `route_point` | 新增 | P1 |
| `warranty_coverage` | + `basis`、`meter_limit` | P1 |

---

## 8. 选型启示（给平台的三句话）

1. **身份模型不要追新**：`FL + Equipment` 双轴已被 SAP 与 Maximo 验证；HxGN 的四类与 IFS 的单表是不同抽象，不是更先进。
2. **PM 深度决定产品档次**：Maximo 赢在 fixed/floating + lead time + seasonal + extended；平台 P0 至少要有 fixed/floating + 提前期。
3. **执行层不要过度设计**：IFS 的 Work Task/Step/Assignment 很强，但 P0 用工单 + 工序 + 确认即可；等多资产/外协/派工真实出现再拆。

---

## 9. 待验证清单

- [ ] Maximo 9.x 的 `System` 多父规则与 `OPERATING` 位置类型约束（官方页已部分取证，需按版本复核）。
- [ ] Maximo 工单状态完整转换矩阵与 edit rules（官方 support 页可能随版本变化）。
- [ ] Maximo PM 的 fixed/floating、seasonal、extended date 组合规则。
- [ ] HxGN 工单状态字母码与完整转换矩阵（官方门户不可直抓，需登录 Help）。
- [ ] HxGN 的 Failure Code/Cause/Action 三段式是否存在（当前只见 RCM/VMRS）。
- [ ] HxGN 的物理表/逻辑表字段名与翻表规则。
- [ ] IFS 的 `Assigned` 是否为正式工单状态；完整转换矩阵。
- [ ] IFS 的设备层级是否系统级禁止循环。
- [ ] IFS 的故障代码是否强制必录；Fault Class 与结算的关系。
- [ ] 四家「多资产工单」的正式对象名与数量约束。
- [ ] 四家保修索赔的判定与结算链路。

---

## 10. 来源

### IBM Maximo（官方）

- MAS 套件与许可：<https://www.ibm.com/docs/en/mas-cd/continuous-delivery?topic=premises-licensing>
- 资产模块：<https://www.ibm.com/docs/en/max-it/cd?topic=module-assets>
- 位置与系统：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=locations-systems>
- 创建位置：<https://www.ibm.com/docs/en/max-it/cd?topic=locations-creating>
- 计量表概览：<https://www.ibm.com/docs/en/maximo-manage/cd?topic=overview-meters>
- 位置读数：<https://www.ibm.com/docs/en/max-it/cd?topic=locations-entering-meter-readings>
- 预防性维护概览：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=maintenance-preventive-overview>
- PM 频率/排程：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=maintenance-preventive-frequency-schedules>
- PM 延伸日期：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=records-adding-extended-date-preventive-maintenance-record>
- 作业计划：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=plans-creating-job>
- 工单状态：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=overview-work-order-statuses>
- 状态转换（支持页）：<https://www.ibm.com/support/pages/maximo-support-desk-allowable-status-changes-work-orders>
- 故障代码：<https://www.ibm.com/docs/en/max-it/cd?topic=problems-list-failure-codes>
- 服务请求：<https://www.ibm.com/docs/en/max-it/cd?topic=module-service-requests-application>
- 合同/保修：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=manage-contracts-module>
- SLA：<https://www.ibm.com/docs/en/max-it/cd?topic=overview-service-level-agreements>
- 旋转资产：<https://www.ibm.com/docs/en/maximo-manage/cd?topic=inventory-rotating-assets>
- 资产模板（术语）：<https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=glossary>

### Hexagon HxGN EAM（公开镜像，官方门户为 JS 应用）

- Locations：<https://infor.georgetown.org/web/help/EN/eam/formhelp/osobjl.html>
- Assets：<https://infor.georgetown.org/web/help/EN/eam/formhelp/osobja.html>
- Positions：<https://infor.georgetown.org/web/help/EN/eam/formhelp/osobjp.html>
- 定义 System：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624333467.html>
- Departments：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624332829.html>
- PM 工单与嵌套/Bypassed：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624373598.html>
- 批量表计读数：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624337384.html>
- Service Request → SR 工单：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624379099.html>
- 巡检路线：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624388708.html>
- Shutdown WO：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624391234.html>
- 设备转组织自动收尾：<https://infor.georgetown.org/web/help/EN/eam/s_t1425624338135.html>
- WO 状态：<https://infor.georgetown.org/web/help/EN/eam/juo1644027579042.html>
- Digital Work（EVST/PWRS）：<https://eamparadigm.com/wp-content/uploads/2026/01/HxGN-EAM-Digital-Work.pdf>

### IFS Cloud（官方）

- EAM 方案页：<https://www.ifs.com/solutions/ifs-cloud-eam>
- 文档首页：<https://docs.ifs.com/ifsclouddocs/24r1/>
- Functional Object：<https://docs.ifs.com/ifsclouddocs/24r1/EquipmentAdministration/AboutFunctionalObject.htm>
- Serial Object：<https://docs.ifs.com/ifsclouddocs/24r1/EquipmentAdministration/AboutSerialObject.htm>
- Object Structure：<https://docs.ifs.com/ifsclouddocs/24r1/EquipmentAdministration/AboutObjectStructure.htm>
- Object Levels：<https://docs.ifs.com/ifsclouddocs/24r1/EquipmentAdministration/ActivityDefineObjectLevels.htm>
- 保修：<https://docs.ifs.com/ifsclouddocs/24r1/EquipmentAdministration/AboutWarranty.htm>
- 测量继承：<https://docs.ifs.com/ifsclouddocs/24r1/EquipmentAdministration/AboutMeasurementInheritance.htm>
- PM Program：<https://docs.ifs.com/ifsclouddocs/24r1/MaintenancePlanning/AboutPMProgram.htm>
- PM Action：<https://docs.ifs.com/ifsclouddocs/24r1/PMProcessing/AboutPMAction.htm>
- PM Plan：<https://docs.ifs.com/ifsclouddocs/24r1/PMProcessing/AboutPMPlan.htm>
- Work Order：<https://docs.ifs.com/ifsclouddocs/24r1/WorkProcessing/AboutWorkOrder.htm>
- Work Task：<https://docs.ifs.com/ifsclouddocs/24r1/WorkTaskManagement/AboutWorkTaskManagement.htm>
- Request Management：<https://docs.ifs.com/ifsclouddocs/24r1/RequestManagement/AboutRequestManagement.htm>
- Fault Report：<https://docs.ifs.com/ifsclouddocs/24r1/DefineMaintenanceBasics/AboutFaultReport.htm>
- 结构化故障：<https://docs.ifs.com/ifsclouddocs/24r1/DefineMaintenanceBasics/AboutStructuredFailureManagement.htm>
- 工单状态变更：<https://docs.ifs.com/ifsclouddocs/24r1/WorkProcessing/ActivityChangeStatusWO.htm>
- 工单完工：<https://docs.ifs.com/ifsclouddocs/24r1/WorkProcessing/ActivityConcludeWO.htm>

### 已研究的对照产品

- [SAP 业务资产管理研究](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-operational-asset-management-2026-11-22.md)
- [Fusion 业务资产管理研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-operational-asset-management-2026-11-22.md)
- [资产域统一模型草案](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)
