# SAP 仓储管理研究：EWM / WM / Stock Room Management 的对象模型、执行模型与平台映射

> 版本 v1.0 · 2026-11-23 · 性质：只读研究（不含代码改动、不提交）
> 姊妹篇：[research-wm-oracle-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/research-wm-oracle-2026-11-23.md)（Oracle 全景）、[research-fusion-wms-deep-dive-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md)（Oracle 深入）。
> 证据口径：SAP 官方产品页与 SAP PRESS 为〔高/中高〕；SAP 合作伙伴与专业博客（MDP Group、howtoewm、RSP InfoTech、TutorialsPoint）用于机制细节，标〔中〕，涉及版本终止日期与 SAP Note 编号的**一律以官方 Note 为准**。本文不引用未取证的 Note 原文。

---

## 0. 结论摘要

| # | 结论 | 置信度 |
|---|---|---|
| 1 | **SAP 现在有四个"仓储答案"，不是一个**：经典 WM（LE-WM）、Stock Room Management（LE-WM 的冻结子集）、Embedded EWM（Basic / Advanced）、Decentralized EWM。选型不是功能比较，而是"许可证 + 部署形态 + 是否要自动化"三问。 | 〔高〕[cite:1][cite:2][cite:3] |
| 2 | **S/4HANA 时代的方向已经不可逆**：经典 WM 在 S/4HANA 的兼容范围已到期（2025 年底），未来仓储实现只能走 EWM；ECC 上的 WM 主流维护到 2027 年底。Stock Room Management 只是过渡，**不再有新功能、无 Fiori**。 | 〔中〕（SAP PRESS + 合作方一致，具体日期以 SAP Note 为准）[cite:2][cite:3] |
| 3 | **EWM 的空间模型是四层 + 一横切**：Warehouse Number → Storage Type → Storage Section → Storage Bin，外挂 **Activity Area**（一个仓位可属于多个作业区）。 | 〔中高〕[cite:4] |
| 4 | **SAP 的"存储类型（Storage Type）"不是空间层级，而是行为分类**：它决定上架/下架策略、容量校验、是否允许混存、是否强制 HU。这是与 Oracle"库位尺寸类型 + Active/Reserve"殊途同归的设计。 | 〔中〕[cite:5][cite:6] |
| 5 | **执行模型是三层：Warehouse Task（WT）→ Warehouse Order（WO）→ Queue/Resource**。WT 是"去哪搬什么"，WO 是"一个人一趟干完的一组任务"，Queue/Resource 是派工。**这是 EWM 与经典 WM 最大的分水岭。** | 〔中高〕[cite:7][cite:8] |
| 6 | **仓库订单不是随便打包**：由 Warehouse Process Type（WPT）先定作业区，再由 Warehouse Order Creation Rule（WOCR）用五个配置档（过滤/上限/排序/包装/目的地）装配；排序最多 15 个字段；系统自带 `DEF`/`UNDE`/`MFS` 三条兜底规则。 | 〔中〕[cite:7][cite:8] |
| 7 | **策略引擎是"多级搜索 + 兜底"**：上架走 WPM 策略组 → 存储类型搜索序列 → 存储区 → 仓位搜索；下架走搜索序列 → 存储类型组 → 存储类型三级查找，规则含 FIFO/LIFO/FEFO/严格 FIFO/整零/大小量/固定仓位。 | 〔中〕[cite:5][cite:6] |
| 8 | **本项目当前能力档位 ≈ 经典 WM（LE-WM），不是 EWM**：有仓位级库存与任务，但没有"任务→工单→队列/资源"的派工层，也没有行为化的存储类型与策略搜索序列。 | 〔推断，基于第 3–5 条〕 |
| 9 | **跨厂商收敛的最强证据**：Oracle 的 Location Size Type / Active-Reserve / Task Zone，与 SAP 的 Storage Type / Activity Area / Storage Section，指向同一个缺失能力——**库位需要一个"行为分类层"，而不只是空间树**。这直接支撑前两篇的 R13/R20。 | 〔推断，基于两篇实证〕 |
| 10 | **不要照搬**：WOCR 五档装配、`DEF/UNDE/MFS` 兜底、Quant 作为独立对象、CIF/qRFC 集成、MFS 设备协议。这些是"大仓 + 自动化"的复杂度税，本项目付不起也不必要。 | 〔推断〕 |

---

## 1. 产品谱系：四个答案

### 1.1 一张表看清

| 方案 | 技术底座 | 许可 | 新功能 | Fiori | 波次 | 场地/越库/VAS | 任务与资源管理 | 劳动力 | 槽位优化 | MFS 自动化 | 分散部署 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **Stock Room Management** | 与 LE-WM 同代码同表 | 含在 S/4 许可 | 冻结 | 无 | 无 | 无 | 无 | 无 | 无 | 无 | 无 |
| **Embedded EWM Basic** | S/4 内嵌 EWM | 含在 S/4 许可 | 有 | 有 | 无 | 无 | 无 | 无 | 无 | 无 | 无 |
| **Advanced EWM** | 内嵌或独立 | 需单独 EWM 许可 | 有 | 有 | 有 | 有 | 有 | 有 | 有 | 有 | 有 |
| **经典 WM（LE-WM）** | ECC 内 | 随 ECC | 维护中（至 2027 底） | 无 | 有限 | 部分 | 无（WM-TRM 另计） | 无 | 无 | 无 | 有 |

〔中〕[cite:3]（表格结构与条目来自 MDP Group 对官方范围的整理，逐项以 SAP 官方 Note 为准）

### 1.2 三条时间线（易混淆点）

| 场景 | 结论 | 置信度 |
|---|---|---|
| 仍在 ECC | WM 主流维护到 2027-12-31，之后可选付费延长维护（仅关键问题） | 〔中〕[cite:3] |
| 已上 on-premise S/4HANA | 经典 WM 兼容范围 2025-12-31 结束，2026 起无支持 | 〔中〕[cite:3] |
| RISE with SAP | WM 兼容模式可用权延长至 2030 底 | 〔中〕[cite:3] |

> **纪律**：这三条日期经常被简化成"2027 年"，实际是三个不同场景。任何方案书引用前必须核对对应 SAP Note 原文。

### 1.3 部署形态

| 形态 | 说明 | 代价 |
|---|---|---|
| **Embedded EWM** | 自 S/4HANA 1610 起内嵌，无需独立安装；2016 年底完成内嵌 | 升级与 ERP 同步；适合单 ERP |
| **Decentralized EWM** | 独立系统，通过 CIF 同步主数据、iDoc/qRFC 同步业务单据 | 适合多 ERP、超大仓、MFS 场景；多一套系统与集成 |
| **MFS（Material Flow System）** | EWM 与 PLC/自动化设备直连 | 仅 Advanced EWM |

〔中高〕[cite:2][cite:3][cite:4]

### 1.4 对本项目的启示

本项目既不做"许可证决策"，也不做设备直连。**真正可迁移的是 EWM 的对象分层与策略分层**，而不是它的产品矩阵。因此下文只深挖 Embedded EWM 的对象与执行模型。

---

## 2. 对象模型：四层空间 + 一横切 + 一个库存单元

### 2.1 空间与作业结构

| 层 | 对象 | 作用 | 关键属性 |
|---|---|---|---|
| 1 | **Warehouse Number**（4 字符） | 仓库最高层，与 ERP 的工厂/存储地点组合绑定 | 一个仓库号对应一套策略配置 |
| 2 | **Storage Type** | **行为分类**：决定上架/下架策略、容量校验、混存规则、是否强制 HU | 不是空间层级，而是"这类位置怎么用" |
| 3 | **Storage Section** | 存储类型内的分区，用于按动销/特性再分组 | 常见：快动区/慢动区 |
| 4 | **Storage Bin** | 物理位置，最细粒度 | 仓位的载重/容积/类型 |
| — | **Activity Area**（横切） | 按作业（拣货/上架/盘点）给仓位分组，**一个仓位可属多个作业区** | 用于派工与仓库订单装配 |
| — | **Quant** | 仓位内的库存单位：数量 + 物料 + 批次 + 库存类别 | 仓位占用的真实载体 |

〔中高〕[cite:4]

### 2.2 与 Oracle、本项目三方对照

| 维度 | SAP EWM | Oracle Fusion WMS | 本项目 |
|---|---|---|---|
| 空间层级 | Warehouse No → Storage Type → Section → Bin | Facility → Location（类型化树） | org → site → warehouse → zone → bin |
| 行为分类 | **Storage Type**（策略/容量/混存/HU 要求） | **Location Size Type + Active/Reserve** | **缺失**（`location_type` 仅结构枚举） |
| 作业分区 | **Activity Area**（多对多） | **Task Zone** | 仅 `zone` 空间层，非作业语义 |
| 库存单元 | **Quant**（仓位×物料×批次×类别） | LPN + Locator + Status | `inventory_balance` 聚合行 |
| 容器 | HU（Handling Unit，强制程度由存储类型定） | LPN（IBLPN/OBLPN） | `handling_unit`（可选，不挂余额） |

**裁决**：三家在"空间树"上大同小异，真正的分歧与共识都集中在**第二行**——是否有一个独立于空间的"库位行为分类层"。SAP 与 Oracle 都有，本项目没有。这是跨厂商收敛的强证据，不是单一厂商偏好。

---

## 3. 执行模型：WT → WO → Queue/Resource

### 3.1 三层结构

| 层 | 对象 | 定义 | 类比 |
|---|---|---|---|
| 1 | **Warehouse Task（WT）** | 最小执行单元："从 A 搬 X 到 B"（上架/下架/移库/盘点） | 一条作业指令 |
| 2 | **Warehouse Order（WO）** | **一个资源在一趟里应完成的一组 WT**（盘点时为盘点项） | 一张派工单 |
| 3 | **Queue / Resource** | 队列按作业区/设备分组；资源是具体人、叉车、AGV | 派工台 |

〔中高〕[cite:7][cite:8]

**为什么需要 WO**：若每条 WT 都单独派工，作业员会在"执行—回看—再走"之间反复往返，行走时间吞掉产能。WO 把同一作业区的多条 WT 合并成"一次走完的路径"，这是 EWM 相对经典 WM 的核心增益。

### 3.2 仓库订单的生成流程

| 步骤 | 内容 | 配置入口 |
|---|---|---|
| 1 | 波次释放或直接建 WT | — |
| 2 | 按 **WPT** 决定作业区，任务归入活动区 | Warehouse Process Type |
| 3 | 按作业区 + 作业类型确定 **WOCR** | Warehouse Order Creation Rule |
| 4 | 按 **排序档** 排序（最多 15 个字段，升降序可选） | Sort Rules |
| 5 | 逐条过 **项过滤 → 小计过滤**（重量/体积/处理时间/路线） | Filters |
| 6 | 检查 **最大/最小限额**，达限封单 | Limit Values |
| 7 | 剩余任务交给搜索序列里的下一条 WOCR | Search Sequence |

〔中〕[cite:8]

**WOCR 的五个配置档**（每个都有独立 IMG 节点）：

1. 项过滤与小计过滤（Item / Subtotal Filter）
2. 限额参数（Limit Parameters）
3. 排序规则（Sort Rules）
4. 包装档（Packing Profile：简单/复杂算法/BAdI）
5. 目的存储/工作中心（Destination Storage / Work Center）

〔中〕[cite:8]

### 3.3 三条兜底规则（不可自定义）

| 规则 | 触发场景 | 行为 |
|---|---|---|
| `DEF` | WPT 指定了 WOCR，但任务不满足其设置 | 无限制，仅要求同作业区/队列/合并组 |
| `UNDE` | 所有自定义 WOCR 都处理不了 | 最终兜底，无限制 |
| `MFS` | MFS 控制的存储类型未指定 WOCR | 默认一单一任务 |

〔中〕[cite:7][cite:8]

**实施含义**：即使一条 WOCR 都不配，系统也不会坏——会落到 `DEF`。这解释了"为什么我的仓库订单又大又乱"：兜底规则一直在跑。

### 3.4 与本项目的差距

| 能力 | SAP EWM | 本项目 | 差距性质 |
|---|---|---|---|
| 作业指令 | WT | `task` | 已有，语义接近 |
| 派工包 | WO（含排序/限额/过滤） | 无 | **缺失**：任务只能逐条执行 |
| 作业务分区 | Activity Area（多对多） | 无 | **缺失**：无法按作业类型分派 |
| 资源/队列 | Queue + Resource | 无（有 employee/resource 主数据） | **缺失**：无派工模型 |

**判断**：本项目当前 ≈ 经典 WM 的档位（仓位级库存 + 单一作业指令），而 EWM 的价值几乎全部来自第二层（WO）。但 **WO 是"高吞吐仓"的优化，不是"账务正确性"的必需**。因此建议列 P2，不做 P0。

---

## 4. 策略引擎：上架与下架

### 4.1 上架的判定链

```
WPM（物料在仓库层的策略组）
  → 存储类型搜索序列（按优先级试目标存储类型）
    → 存储区指示（在该类型内选哪个分区）
      → 仓位搜索（按策略规则找具体仓位）
        → 生成 Warehouse Task
```

〔中〕[cite:5]

**三种基础上架策略**：

| 策略 | 逻辑 | 适用 |
|---|---|---|
| Fixed Bin（固定仓位） | 按 WPM 里为该物料指定的固定仓位放 | 慢动、贵重、易腐、序列化 |
| Open Storage / Empty Bin（空仓位） | 在存储类型内找空仓位，按排序规则选（最近/最小编号/指定区） | 高周转、托盘库 |
| Addition to Existing Stock（并入现有库存） | 优先放到已有同物料/同批次的仓位 | 散装原料、减少碎片化 |

〔中〕[cite:5]

**常见坑**（原文明确）：固定仓位被别的物料占用 → 建任务时报错；空仓位策略下仓位载重/容积没填 → 系统随便选一个，超载。〔中〕[cite:5]

### 4.2 下架（Stock Removal）的三级查找 + 规则集

| 查找层级 | 说明 |
|---|---|
| 1 | 存储类型搜索序列 |
| 2 | 存储类型组 |
| 3 | 单个存储类型 |

系统**先查搜索序列，再查组，最后查存储类型**。〔中〕[cite:6]

| 规则 | 排序依据 |
|---|---|
| FIFO | 收货日期升序（`WDATU`） |
| 严格 FIFO（Stringent FIFO） | 跨多个存储类型统一 FIFO（用存储类型组） |
| LIFO | 收货日期降序 |
| FEFO | 效期升序（按存储类型或组） |
| Partial Quantity | 整托盘 / 零拣的数量分级 |
| Large / Small Quantity | 可用数量升/降序 |
| Fixed Bin | 物料主数据上的固定仓位 |

〔中〕[cite:6]

### 4.3 三方策略能力对照

| 维度 | SAP EWM | Oracle Fusion WMS | 本项目 |
|---|---|---|---|
| 上架决策 | WPM → 存储类型序列 → 分区 → 仓位 | Putaway Type → Rules → Priority → Size Type | **无** |
| 下架/分配 | 搜索序列 + 规则（FIFO/LIFO/FEFO/…） | Wave Template 的九种 Allocation Method | `batch_selection_policy`（仅批次维度） |
| 优先级链 | 搜索序列天然支持多级回退 | Priority 裁决 | 无 |
| 兜底 | `DEF/UNDE` | Suggested/Exception Putaway | 无 |

**关键观察**：两家的"策略"都不是单条规则，而是**有序的搜索序列 + 兜底**。这一点比"支持哪些策略"更重要——**策略引擎的本质是优先级链，不是策略清单**。

---

## 5. 流程域全景

| 域 | 子能力 | 置信度 |
|---|---|---|
| **入库** | 收货（供应商/跨设施/生产入库/客户退货）、上架、去合并、质检集成 | 〔中高〕[cite:2] |
| **出库** | 简单出库（拣货→发货区）与复杂出库（拣货→包装→暂存→装车→发货过账） | 〔中高〕[cite:2] |
| **内部作业** | 补货、临时移库、过账变更、库存转储 | 〔中高〕[cite:2] |
| **波次** | 按客户/产品组等条件合并出库与过账变更请求 | 〔中高〕[cite:2] |
| **盘点** | 仓位级实盘与差异处理 | 〔中高〕[cite:2] |
| **资源管理** | 把仓库订单分发到队列，控制资源利用 | 〔中高〕[cite:2] |
| **槽位优化与重排** | Slotting 定策略；Rearrangement 按动销搬移 | 〔中高〕[cite:2] |
| **越库** | 收货直连出库 | 〔中高〕[cite:2] |
| **增值服务** | 齐套、贴标、特殊包装、清洗/消毒等 | 〔中高〕[cite:2] |
| **装箱规划** | 依主数据与订单做计划 HU | 〔中高〕[cite:2] |
| **月台预约** | 承运人选择时段，减少排队 | 〔中高〕[cite:2] |
| **劳动力管理** | 员工映射为业务伙伴，做工作量计划与实绩采集 | 〔中高〕[cite:2] |
| **MFS** | 与 PLC/自动化设备直连 | 〔中高〕[cite:2] |
| **RF 框架** | 移动端执行库存移动 | 〔中高〕[cite:2] |
| **生产集成** | 生产订单/流程订单的线边供应 | 〔中高〕[cite:2] |

---

## 6. 与 Oracle Fusion WMS 的正面对比

| 维度 | SAP EWM | Oracle Fusion WMS |
|---|---|---|
| **产品分层** | WM / Stock Room / EWM Basic / EWM Advanced，按许可与部署切 | Inventory（单据闭环）/ WMS（场内核）/ MHE 集成 |
| **空间模型** | 4 层 + Activity Area | 设施 + 库位类型树 + Task Zone |
| **行为分类** | Storage Type（强，决定策略与容量） | Location Size Type + Active/Reserve（中） |
| **库存单元** | Quant（一等对象） | LPN + Locator + Status |
| **执行原子** | WT → WO → Queue/Resource（三层） | Task（单层，可配任务类型） |
| **策略** | WPM + 搜索序列 + 多级回退 | Putaway Type/Rules/Priority；波次九种分配算法 |
| **波次** | Wave（模板 + 释放） | Wave Template 四段装配 + 任务创建模板 |
| **盘点** | 实盘 + 差异处理 | 四种时点（即时/延迟/任务/触发器） |
| **集成** | CIF（主数据）+ iDoc/qRFC（单据）；分散式才需要 | REST Init Stage（暂存+异步）/ SFTP / Excel |
| **AI** | 未见同等公开的 Agent 层（本次未取证） | 26A–26D 三个 Agent + 两个工作台 |
| **实施重心** | 配置矩阵重（WPT/WOCR/策略/队列） | 配置对象多（60+），但结构更平 |

---

## 7. 对本项目的映射与建议

### 7.1 覆盖度

| 等级 | 对象 |
|---|---|
| **A 已覆盖** | 库位树、HU/LPN、库存余额、库存事务、盘点单、发运单、批次/序列 |
| **B 部分** | 任务（有单层，缺派工包）、库位（有空间层，缺行为层）、分配（仅批次选择） |
| **C 缺失** | 存储类型语义、作业区、仓库作业类型（WPT）、搜索序列、WO/队列/资源、波次、补货、槽位重排、越库、VAS、月台 |

### 7.2 新增建议（承接前两篇 R1–R19）

| # | 建议 | 优先级 | 依据 | 代价 |
|---|---|---|---|---|
| R20 | **把"库位行为分类"升为 P0**：在位置主数据上增加"库位类型/存储类型"维度，承载容量（容积/载重）、混存规则、是否允许拣货/存储、是否强制容器 | P0 | SAP Storage Type 与 Oracle Location Size Type 双重实证；本项目 `location_type` 只是结构枚举 | 1 次迁移 + 校验（与 R13 合并实施） |
| R21 | **增加"作业区"多对多**：仓位可同时属于拣货区/上架区/盘点区，用于任务分派 | P1 | SAP Activity Area、Oracle Task Zone 一致 | 1 关联表 + 查询口径 |
| R22 | **引入"仓库作业类型（WPT 类比）"**：决定某业务（收货上架/出库拣货/内部移库/盘点）用哪套策略与任务类型 | P1 | SAP WPT 是策略分派的入口；Oracle 用 Putaway Type/Task Type 近似 | 1 配置对象 + 解析服务 |
| R23 | **策略改为"有序搜索序列 + 兜底"**，而不是单条规则 | P1 | 两家一致；单条规则无法表达"优先级 + 回退" | 改造策略表结构 + 命中日志 |
| R24 | **不引入独立 Quant 对象** | — | 本项目 `inventory_balance` 已等价于 Quant 的投影，且符合"事务为真相" | 0 |
| R25 | **WO/队列/资源层列 P2**，先只做"任务排序字段 + 批量领取" | P2 | EWM 的 WO 是高吞吐优化；本项目先解决有无，不解决最优 | 后续增量 |
| R26 | **槽位重排（Slotting/Rearrangement）P2**，先做"建议清单" | P2 | 与 Oracle Reslotting 判断一致 | 报表级 |
| R27 | **不跟进**：WOCR 五档装配、DEF/UNDE/MFS 兜底、CIF/iDoc 集成、MFS 协议、劳动力管理 | — | 复杂度税，收益集中在超大仓/自动化仓 | — |

### 7.3 三条修正

1. **前篇 R13（Reserve/Active + Task Zone）应升级为"库位行为分类"**：SAP 的 Storage Type 比"储备/拣货二态"更一般，建议直接做行为分类 + 作业区，而不是只做二态枚举。
2. **前篇 R4（任务类型）仍然 P0**，但要注意：**任务类型 ≠ 作业类型**。任务类型是"动作"（拣/上/移/盘），作业类型是"业务场景"（收货上架/出库拣货），后者决定策略与派工，是 R22。
3. **前两篇的"波次"建议维持 P1**，但应明确：波次的输出必须是任务，且任务要能按作业区聚合——否则波次只是"批量生成任务"，拿不到 EWM/Oracle 的路径优化收益。

---

## 8. 不建议照搬

| 机制 | 理由 |
|---|---|
| **WOCR 五档装配 + 15 字段排序** | 需要专职仓储顾问长期调优；本项目无高吞吐仓场景 |
| **`DEF/UNDE/MFS` 兜底规则** | 属于 EWM 内部约定；照搬只会增加"为什么这条规则没生效"的排查成本 |
| **Storage Type 的数量级（几十个类型 × 分区 × 策略矩阵）** | 典型 SAP 仓库有 20–50 个存储类型；本项目初期应在 5 个以内 |
| **CIF / iDoc / qRFC** | SAP 内部集成协议；本项目用 REST + 暂存即可 |
| **Quant 独立对象** | 与"事务为真相、余额为投影"冲突，且本项目无 HU 级余额需求 |
| **劳动力管理（员工=业务伙伴）** | 与 EAM/HR 域重叠，收益依赖工时采集粒度 |

---

## 9. 未决与低置信度

| 项 | 说明 | 处理 |
|---|---|---|
| WM 在 S/4HANA 兼容范围的**确切**日期与 Note 编号 | 来自合作方转述（2025-12-31 / Note 2577428、2269324） | 正式引用前查 SAP Note 原文 |
| Stock Room Management 排除项清单 | 来自合作方转述（Note 2881166） | 同上 |
| Embedded EWM Basic 与 Advanced 的**功能边界**逐项 | 仅取到对比表，未取 SAP 官方许可指南 | 若需精确边界，查 SAP 价格表/许可指南 |
| WPT 的完整字段与判定顺序 | 仅确认其"决定作业区/策略/队列"的作用 | 设计 R22 前查 EWM 配置文档 |
| EWM 的 AI/智能能力 | 本次未取证（SAP 侧未见与 Oracle 26A–26D 对等的公开 Agent 清单） | 不写结论 |
| SAP EWM 与 SAP Business One / ByDesign 的 WMS | 未纳入本次范围 | 如需 SMB 视角，另立研究 |

---

## 10. 来源

[cite:1] SAP Extended Warehouse Management 产品页 — https://www.sap.com/products/scm/extended-warehouse-management.html
[cite:2] SAP PRESS: A Look at SAP Extended Warehouse Management (SAP EWM) — https://learning.sap-press.com/sap-ewm
[cite:3] MDP Group: SAP WM or EWM? Choosing the Right Warehouse Solution in S/4HANA (2026) — https://mdpgroup.com/en/blog/sap-wm-or-ewm-choosing-the-right-warehouse-solution-for-your-s-4hana-migration/
[cite:4] TutorialsPoint: SAP SCM – Extended Warehouse（仓库号/存储类型/存储区/仓位/作业区/Quant）— https://www.tutorialspoint.com/sap_scm/sap_scm_extended_warehouse.htm
[cite:5] MDP Group: How to Configure Putaway Strategies in SAP EWM — https://mdpgroup.com/en/blog/how-to-configure-putaway-strategies-in-sap-ewm/
[cite:6] RSP InfoTech: Stock Removal Strategy（存储类型搜索序列与下架规则）— https://www.rspinfotech.com/resources-1/extended-warehouse-management/outbound-process/stock-removal-strategy
[cite:7] howtoewm: Why Warehouse Orders Exist — https://howtoewm.com/2026/07/26/why-warehouse-orders-exist/
[cite:8] howtoewm: Anatomy of a Warehouse Order Creation Rule — https://howtoewm.com/2026/07/26/anatomy-of-a-warehouse-order-creation-rule/
