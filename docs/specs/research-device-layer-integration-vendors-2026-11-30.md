# 设备层集成待办：头部产品对标研究

> 目的：针对 `plan-work-order-closure` 归入「IoT 与设备层集成平台」的待办，回答五个问题：
> 1. 停机台账（`equipment_downtime`）该记什么、谁触发、与工单/状态什么关系。
> 2. 设备运行状态（`operational_status`）主流是自由枚举还是状态机，驱动源有哪些。
> 3. 自动化接入（OPC UA / MQTT / 网关）在 MES 侧应做到哪一层，边界在哪。
> 4. 测点 / 参数 / 工位 / 资产之间怎么建映射，唯一性约束落在哪。
> 5. 超差（out of range）是记录性还是触发动作，头部产品怎么分档。
>
> 范围：SAP（PM/EAM + Digital Manufacturing + APM）、Oracle Fusion（Manufacturing + Maintenance）、IBM Maximo（Manage + Monitor）、IFS Cloud（MES + Connected Assets）、第二梯队 CMMS（Fiix / Limble / MaintainX），标准锚点 ISA-95 与 PackML（ISA-TR88.00.02）。
> 状态：研究结论（仅文档），不改代码不改表。
> 前置研究（不重复展开）：
> - 参数定义/采集语义：`research-process-parameter-vendors-2026-11-27.md`
> - ISA-95 层级与 work_center：`research-other-vendors-factory-masterdata-2026-11-24.md`
> - EAM 状态/PM 横向：`research-eam-vendors-benchmark-2026-11-22.md`

---

## 1. 结论摘要（TL;DR）

1. **停机台账是「事件流」，不是「一个状态字段」**。Fiix / Limble / MaintainX 都同时保留「当前状态」和「停机事件 + 原因码 + 时长」，再由此算 MTTR/MTBF；SAP PM 用故障通知 + Breakdown Analysis（MCI7/MCJB/MCJC），Maximo 用计量点/状态 + 工单。我们只做 `operational_status` 不做台账，等于只有快照没有历史，**待办 1 必须补**。
2. **运行状态主流是有限状态机，不是自由文本**。PackML/ISA-TR88 定义了标准机器状态（Idle / Starting / Execute / Suspended / Held / Stopped / Aborted…），并把 blocked / starved 作为停机原因；Oracle 的机器告警数据用 up/down/idle/in-use 四种。我们的 `operational_status` 方向正确，**缺的是唯一写入方与转换审计**，不是再加枚举值。
3. **协议适配不放在 MES 里**。Oracle 的官方做法是「工业协议 → REST payload」后由 MES 接收（25C），下发命令走 MQTT topic；Maximo 用 Managed Gateway + 120+ 设备连接器（Modbus / OPC-UA / BACnet / MTConnect）收数；IFS 用 Connected Assets 的 MQTT broker + 边缘 agent。**我们的正确边界是一个归一化入库 API + 命令通道，不做 OPC UA/MQTT 驱动**。
4. **测点映射是三层，且唯一性有明确落点**。Oracle：`equipment resource instance`（实际机台）↔ `Asset Number`（维护资产，同 plant 内唯一，且资产必须在类型为 work center 的位置下），工艺参数挂在 Work Definition Operation 上并**指定 Resource/Equipment**；SAP：计量点/计数器挂在技术对象（设备/功能位置）上。对应到我们：`asset → workstation/work_center → operation` 已有骨架，**缺 `tag/测点 → 参数` 的接入层映射与 (plant, gateway, tag) 唯一约束**。
5. **超差处理分两档，头部产品默认「先记录、后动作」**。Maximo 分 warning / action 两级限值，只有 action 级或 PM 计量触发才生成工单；SAP APM 是规则命中才发通知/工单；Oracle 在生产记录里展示 `whether in range`，异常走 Exception / 维护工单。我们当前「只读派生 in_range」**符合记录性口径**，可后置「阈值穿越事件」，不建议 P1 自动开单。
6. **不要照搬的点**：① 不在 MES 内实现协议栈；② 不把停机原因做成枚举（用原因码主数据，支持树）；③ 不为设备层新增第四套身份；④ 不做「传感器一越限就自动派工单」（事件风暴 + 权限/去重复杂，第二梯队也是靠人工确认或专门集成）。

---

## 2. 待办 1：停机台账（equipment_downtime）

### 2.1 头部做法

| 产品 | 载体 | 关键字段/行为 | 统计口径 |
|---|---|---|---|
| **Fiix** | Downtime tracker | 操作员/技师把资产切到 offline，选 **reason code**，可填备注；offline 状态可自定义 | 自动算 downtime / uptime / **MTTR / MTBF**；有 Asset Downtime History 报表 |
| **Limble** | Downtime 记录 | 记录 planned vs unplanned；集成 Guidewheel 后由传感器识别 running/idle/down 并自动开停机 issue（带 cause tag） | 资产卡统计 MTBF / MTTR / 停机时长 / 计划 vs 非计划 |
| **MaintainX** | Asset status + downtime | 资产状态 Online / Offline / **Do Not Track**；Offline 区分 planned / unplanned | 报表：Most Problematic Assets、Planned vs Unplanned Downtime、MTBF |
| **SAP PM/EAM** | 故障通知 + 停机区间 | 故障/停机经 Notification 记录，Breakdown Analysis（MCI7/MCJB/MCJC）按设备/功能位置统计 | MTTR / MTBR（按设备、按功能位置） |
| **SAP DM** | OEE 时间损失桶 | 把时间损失分入 availability / performance / quality 桶，支持跨 work center 对比与根因分析 | OEE 及损失构成 |
| **Maximo** | 资产状态 + 工单 + 计量 | 资产状态变更与工单联动；Health 的 Operational Status 展示 meter 历史 | 可靠性指标由工单/计量推导 |

### 2.2 对本项目的结论

- **必须建事件表**，不要只加宽 `equipment`。建议最小字段：
  `equipment_id`、`start_at`、`end_at`（可空 = 进行中）、`downtime_type(planned/unplanned/changeover)`、`reason_code_id`、`source(MANUAL/IOT/WORK_ORDER)`、`work_order_id`（可空）、`comment`；时长由区间派生，不落冗余列。
- **原因码用主数据/字典，不用枚举**。MaintainX 的实践是「先大类（planned/unplanned/changeover），再小类（mechanical/electrical/material/operator）」，且允许自定义；用友等 ERP 也把分类做成主数据。我们沿用 `*_code` 字典模式即可。
- **与工单解耦但可关联**：停机可由维保工单触发（维修中），也可独立于工单（待料、换型、无操作员）；一个工单可对应多段停机。
- **统计只读派生**：MTTR / MTBF / 计划 vs 非计划占比从事件表算，不落 KPI 表（与现有「水位只读派生」的单一事实原则一致）。

---

## 3. 待办 2：设备运行状态（operational_status）

### 3.1 头部做法

| 来源 | 状态模型 | 说明 |
|---|---|---|
| **PackML / ISA-TR88.00.02**（OPC UA 有配套信息模型） | Idle / Starting / Execute / Suspended / Held / Stopped / Aborted / Clearing / Resetting / Complete 等标准状态 | 同时定义 OEE 数据与 RCA 数据；`Suspended` 覆盖 blocked（下游堵）/ starved（缺料），这两类时间是 OEE 关注重点 |
| **Oracle（机器告警数据）** | up / down / idle / in-use | 由车间设备以 Alert 形式上报，和工单/工序上下文关联 |
| **Fiix** | 资产状态 + Reason | 状态是受控列表，切状态时按状态给出可选原因 |
| **MaintainX** | Online / Offline / Do Not Track | 第三态用于「不参与可用率统计」的资产 |
| **SAP DM** | 机台状态 + 原因码（POD/自动化上报） | 状态变化进入 OEE 损失桶，供班次/工作中心分析 |

### 3.2 对本项目的结论

- 现状问题不是「枚举不够」，而是**没有写入方**：`operational_status` 只在创建/退役时置空，报工、维保、停机都不改它，所以永远为空（证据见 `asset_lifecycle_service.py` 与 `equipment.yaml` 的 projection 注释）。
- 建议状态集合控制在 6 个以内，与 PackML 对齐但简化：
  `RUNNING / IDLE / SETUP(changeover) / DOWN / MAINTENANCE / OFFLINE`。
  （`OFFLINE` 对应 MaintainX 的 Do Not Track，退役/封存不参与可用率。）
- **唯一写入方**：新增一个 `equipment_status_service`（或复用生命周期服务），只接受「事件」并推导当前状态：
  报工开始→RUNNING；报工完成且无下一单→IDLE；换型→SETUP；停机事件开始→DOWN；维保工单执行→MAINTENANCE；退役→OFFLINE。
- **保留转换日志**（或直接复用停机事件 + 报工事件推导），避免状态字段成为不可审计的「最后写入者赢」。这条与 MDM 单一事实复审的结论同源。

---

## 4. 待办 3：自动化层接入通道

### 4.1 头部做法

| 产品 | 南向 | 北向/入库 | 备注 |
|---|---|---|---|
| **Oracle Fusion Manufacturing** | 工业协议（由外部 IIoT 环境完成） | **转换成 REST payload** 调入 Fusion（`operational-data` 事件 API）；下发命令走 **MQTT** `command/<assetNumber>/<commandTypeCode>` | 官方明确「设备信号需转为 REST payload 后 Fusion 才能接收」，MES 不做协议栈 |
| **Oracle Maintenance** | 同上（Smart Operations） | IoT 事件可触发维护工单；资产可标记为 IoT enabled | 由异常/故障事件驱动维护 |
| **IBM Maximo Monitor** | **Managed Gateway** + 设备库 120+ 连接器：Modbus / OPC-UA / BACnet/IP / MTConnect | 时序入库，5 分钟级计算/告警/异常评分；meter readings 回传 Manage，可生成 service request | 边缘网关承担协议适配 |
| **IFS Cloud** | Connected Assets：MQTT broker + 边缘 agent（官方文档另有 Crosser 边缘流） | 设备数据自动关联资产记录；阈值命中自动开维护工单 | 协议适配在边缘 |
| **SAP** | MII / DM 的车间连接；APM 支持 HTTP / MQTT 时序接入 | 规则命中 → S/4 通知/工单 | 同样把协议适配留在边缘/IIoT 层 |

### 4.2 对本项目的结论

- **MES 侧只做两件事**：① 归一化 **REST 入库**（source=IOT）；② 可选 **MQTT 命令通道**（set 目标值/请求读数）。OPC UA、Modbus、MTConnect 由网关/边缘负责，**不在本仓库实现**。
- 入库信封建议（对齐 Oracle 事件语义）：
  `event_id`（幂等键）、`device_id`、`tag`、`asset_id`、`work_order_id/operation_id`（可空，由映射补全）、`parameter_code`、`value`、`uom`、`collected_at`、`quality`、`source=IOT`。
- **必须幂等**：设备会重发；用 `event_id` 唯一约束，重复上报不产生第二条 `measurement_record`。
- 无映射/未知 tag 应**拒收并留异常事件**，不能静默落到某台设备上（与我们出站校验「零投递 + 留证据」的处置一致）。

---

## 5. 待办 4：测点 → 参数 → 工位映射

### 5.1 头部做法

| 产品 | 映射链 | 唯一性/约束 |
|---|---|---|
| **Oracle Manufacturing** | 参数主数据（name/code/type/UOM/target/min/max）→ 挂 Work Definition Operation（Type=Collect/Set，**指定 Resource/Equipment**）→ 执行时 connected equipment 上报 | `equipment resource instance` 表示实际机台，可选关联 Maintenance 的 `Asset Number`；**同 plant 内唯一**；资产必须位于类型为 work center 的位置下 |
| **SAP PM** | 计量点/计数器挂在**技术对象**（设备/功能位置）上，产生 Measurement Document；计数器用于基于计量的维护计划 | 计量点有类别（M/C）、单位、上下限 |
| **Maximo** | Meter 挂资产；Measurement Point 记录上下限（warning/action）与字段规则；读数可触发 PM 工单 | 计量点与资产绑定，测点字段规则可配置 |
| **ISA-95** | Enterprise → Site → Area → Work Center → Work Unit；Storage Zone 属于被调度的设备 | 执行层级与空间层级分离 |

### 5.2 对本项目的结论

- 我们已有：`equipment`（资产）↔ `resource` 关联、`work_center/work_area`、`process_instruction.resource_id`（参数绑资源）、`measuring_point`（多态主体 + 特征 + 上下限）。
- **缺口是「接入层映射」**：`gateway/tag → measuring_point → parameter_code`，以及落到哪个 plant/workstation。建议新增接入层实体（不是主数据）：`device_signal_mapping(plant_id, gateway_id, tag, measuring_point_id, parameter_code, work_center_id, valid_from/to)`，唯一键 `(plant_id, gateway_id, tag)`。
- 三层身份不要混：资产（谁被维护）、工位/工作中心（在哪执行）、工序（执行什么）。Oracle 的做法（equipment resource instance 与 Asset 是两个对象、同 plant 唯一关联）可以直接借用，**不要为了接入再造一个「设备」对象**。
- 参数到设备的绑定沿用现有 `process_instruction.resource_id`；接入映射只负责「这个 tag 是哪个测点/哪个参数」，不改变主数据归属。

---

## 6. 待办 5：ISA-95 层级补全

已在 `research-other-vendors-factory-masterdata-2026-11-24.md` 完成结论（S4–S8），本次只补充标准侧证据：

- OPC UA ISA-95 配套规范给出 `ISA95EquipmentElementLevelEnum`：Enterprise / Site / Area / Work Center / Work Unit / Production Line / Process Cell / Production Unit / Storage Zone 等；ISA-95 2025 版目录同时区分「角色型设备层级」与「物理资产层级」。
- 结论不变：我们 `work_area`（空间/流动）+ `work_center`（产能/成本）拆分是**有意识偏离**，由四家 ERP/MES 共同支持；P2 再补 `work_center_resource`、替代/共享、作业类型；`production unit` 不建对象，用 `parent_work_center_id` 两层表达。
- **不做**：不为迎合标准把 `zone` 改成 storage zone，也不新增第 5 层执行对象。

---

## 7. 待办 6：超差（out of range）处理

### 7.1 头部做法

| 产品 | 记录 | 动作 |
|---|---|---|
| **Oracle Manufacturing** | 生产记录（EPR / Transaction History）展示规格（target/min/max/UOM）、实测值、**是否在范围内**、采集时间、设备 | 异常进入 Exception；与质量管理联动时可自动检验/处置（24A 起） |
| **Maximo** | 计量点有 **warning limit / action limit** 两级 | 超 action 或 PM 计量频率命中才 `Generate Work Orders` |
| **SAP APM** | 时序 + 规则 | 规则命中 → S/4 通知/工单；支持多规则链与时间窗聚合，避免告警疲劳 |
| **IFS** | 阈值监控 | 超阈值自动开维护工单 |
| **Fiix / Limble** | 停机/读数记录 | 通常由人工确认后转工单；Limble 的 Guidewheel 集成是「传感器停机 → 停机 issue → 工单」 |

### 7.2 对本项目的结论

- 维持 11-27 研究的结论：**默认记录性**（`in_range` 读时派生，不阻断报工），符合 Oracle/EPR 口径。
- 若要补动作，按「两级阈值 + 事件化」设计，不按每条读数发事件：
  - 只在**穿越**（in→out / out→in）时发 `measurement.out_of_range`，带去重键（参数 + 工单工序 + 方向）；
  - 阈值分 warning / action 两级（Maximo 做法），action 级才允许转异常队列；
  - P1 **不自动开维护工单**，避免与既有工单/审批权限体系冲突；等设备台账落地后再评估。
- 不建议把 `in_range` 落成存储列：规格快照已落库，判定可重算，符合「派生不冗余」。

---

## 8. 待办 7：领料单前移（非设备层，但共用采集链路）

- 头部做法：SAP 用 staging / kanban 在生产订单释放前后做线边补给；Oracle 在工序执行时做 material issue，支持按工序/工位领料。
- 与本待办的关系：当前「完工补录」是唯一采集点，导致参数只能在完工时一次性写入。**领料单前移把采集点提前到开工**，自动化采集才有意义（Oracle 的 operational parameter 是在工序执行期间持续上报，完工时按事务打戳）。
- 结论：仍按 P6c 的 P7 前置项处理，不在设备层切片内实现；但设备层设计要预留「开工时间戳 + 工序上下文」，否则前移后还要改表。

---

## 9. 横向对照矩阵（按待办维度）

| 维度 | SAP | Oracle | Maximo | IFS | Fiix/Limble/MaintainX | 我们的选择 |
|---|---|---|---|---|---|---|
| 停机台账 | 故障通知 + Breakdown Analysis（MTTR/MTBR） | 维护工单 + IoT 异常事件 | 资产状态 + 工单 + 计量 | 故障报修 → 工单 | 停机事件 + 原因码 + MTTR/MTBF | **补事件表 + 原因码主数据** |
| 运行状态 | DM 机台状态 + 原因码 | up/down/idle/in-use | 资产状态 | 设备状态 | 受控状态 + 原因 | **6 态状态机 + 唯一写入方** |
| 协议接入 | MII / IIoT 边缘 | 协议→REST；命令走 MQTT | Managed Gateway + 设备库 | Connected Assets MQTT + 边缘 | 第三方传感器集成（Guidewheel） | **REST 入库 + 可选 MQTT 命令，不做驱动** |
| 测点映射 | 计量点挂技术对象 | 参数挂工序 + 指定资源/设备；机台↔资产同 plant 唯一 | Meter 挂资产 + 测点限值 | 设备数据关联资产 | 读数挂资产字段 | **接入层映射表 + (plant,gateway,tag) 唯一** |
| 层级 | ISA-95 兼容 | Work Center / Workstation / Asset | 资产层级 | 资产层级 | 资产父子层级 | **沿用 work_area + work_center，P2 补资源层** |
| 超差 | APM 规则 → 通知/工单 | 记录 in_range + Exception | warning/action 两级 | 阈值 → 工单 | 人工确认 → 工单 | **记录性；穿越事件后置** |

---

## 附录 A：P1 规格三个待确认项的产品证据与建议（2026-11-30 追加）

对应 `spec-device-runtime-p1-2026-11-30.md` §13。

### A1. 看板是否 P1 就出页面

| 产品 | 事实 |
|---|---|
| Fiix | Downtime tracker 内置，直接量 downtime / uptime / MTTR / MTBF，无需另购分析模块 |
| MaintainX | Asset Health 报告 + 实时 asset status（online/offline），Downtime Tracking 属产品能力 |
| Limble | Tracking Downtime 内建 planned/unplanned + MTBF/MTTR |
| Oracle EAM | Failure Analysis（MTBF/MTTR 气泡图）与 Asset Downtime 页签，属 EAM 内分析页 |
| SAP PM | 分析放在 Fiori 分析应用 / M1xx 报表，与通知录入分离 |

**结论**：第二梯队 CMMS 一律「录入即看板」；企业级把分析与录入分离，但分析仍然开箱可见。
**建议**：P1 出只读看板页面（4 个指标卡 + 进行中停机列表），不做趋势/损耗桶。理由：聚合 API 本来就要交付，页面只是薄壳；且它是本切片唯一的「可见验收物」。若排期紧，先 API 后页面不需要改数据模型。

### A2. 停机原因 8 条种子是否保留

| 产品 | 事实 |
|---|---|
| Fiix | 停机事件必须选 reason code；随附离线状态与原因，可在 Settings 增删 |
| MaintainX | 状态与停机原因均为「无限自定义」，同时提供默认 Online/Offline 语义 |
| Limble | 原因（planned/unplanned + reason）可按组织配置 |
| Oracle EAM | 失败码走标准 Lookup（`EAM_FAILURE_CODE_TYPE`），值由客户维护，产品只给类型框架 |
| SAP PM | 问题组/原因组/代码由客户按工厂配置，标准只给结构 |
| ISO 14224 | 提供 failure mode / cause / mechanism 标准分类，是可靠性分析级字典，不是操作工级原因清单 |

**结论**：没有一家把「原因码清单」当产品契约；都是「给结构 + 给少量启动值 + 允许改」。ISO 14224 级别的分类对 P1 过重。
**建议**：保留 8 条作为「可删可改的启动数据」，并在 spec 中明确它不构成平台字典契约；同时保证 `reason_code` 可空（`changeover` 除外已允许），避免种子不合用时阻断报停机。

### A3. `planned` 是否计入可用率分母外

| 口径 | 定义 | 计划停机 |
|---|---|---|
| OEE Availability | Run Time ÷ Planned Production Time | 排除（计划停机不属于损失） |
| Inherent Availability | MTBF ÷ (MTBF + MTTR) | 排除（只看纠正性维修） |
| Achieved Availability | 计入预防性维修 | 计入 |
| Operational Availability | MTBM ÷ (MTBM + MDT) | 计入（含物流/管理延迟） |
| OEE 停机损失 | 含 breakdown **与 changeover/setup** | 计划停机仍排除 |

**结论**：主流把「计划停机」从可用率中排除，但换型在 OEE 里算停机损失；且分母必须是「计划生产时间」，不是日历时间。
**建议**（三条）：
1. 指标改名为 **非计划可用率（unplanned availability）**，公式保持 `1 - unplanned / observed`，响应同时返回 `planned_minutes / changeover_minutes / unplanned_minutes` 三个分块，让口径可自证。
2. `observed_minutes` 在无班次日历的 P1 里是「查询窗口日历时间」，会高估可用率；响应保留 `formula_version='p1'` 并在页面标注「7×24 日历口径，非 OEE」。
3. 真正的 OEE Availability 留到接班次日历后（分母换 planned production time、分子扣 changeover），不在 P1 承诺。

**来源**
- [OEE Lab：Availability = Run Time ÷ Planned Production Time](https://oeelab.com/availability-calculator)
- [MetricMech：OEE 三因子与损失分类](https://www.metricmech.com/articles/oee-availability-performance-quality-calculation)
- [ReliaMag：Inherent / Achieved / Operational Availability 区别](https://reliamag.com/topics/guides/reliability-vs-availability)
- [Tractian：Ai = MTBF/(MTBF+MTTR)](https://tractian.com/en/glossary/ram-analysis)
- [Fiix：Downtime tracker（原因码、MTTR/MTBF、可自定义离线状态）](https://helpdesk.fiixsoftware.com/hc/en-us/articles/115001618163-Downtime-tracker)
- [MaintainX：状态变更自动累计 planned/unplanned downtime](https://help.getmaintainx.com/set-up-automated-asset-status-changes)
- [MaintainX：数据集含 Downtime Reason 与 Online/Offline/Do Not Track](https://help.getmaintainx.com/datasets)
- [Oracle EAM：Failure Analysis（MTBF/MTTR）与 Asset Downtime](https://docs.oracle.com/cd/E26401_01/doc.122/e48789/T259967T672839.htm)
- [Oracle EAM：Failure Code Types 走 Lookup 由客户维护](https://docs.oracle.com/cd/E26401_01/doc.122/e48789/T259967T259971.htm)
- [SAP PM：Problem/Cause Group+Code 由客户配置](https://www.rfgen.com/wp-content/uploads/2025/08/SAP_PM_CreateNotification.pdf)
- [ISO 14224：failure mode / cause / mechanism 分类](https://www.fabrico.io/sr/blog/iso-14224-failure-taxonomy-codes/)

---

## 10. 建议的最小切片（按依赖排序）

1. **设备运行时切片（P1，不依赖 IoT 立项）**：`equipment_downtime` 事件表 + 停机原因字典 + 状态转换服务（报工/维保/停机驱动 `operational_status`）+ 只读看板（当前状态、停机时长、MTTR/MTBF）。
2. **接入契约切片（P2，作为 IoT 平台前置）**：`device_signal_mapping` + `POST /operational-data`（幂等、source=IOT、未知 tag 拒收留证）+ 测点/参数/工位映射校验。
3. **告警增强（P3，可选）**：阈值穿越事件 + warning/action 两级阈值，转异常队列，不自动开单。

---

> 仓储自动化 / WCS / PLC 集成层的横向研究（六家产品矩阵、五层架构、8 条契约要素、P2 接入切片）：见 [仓库自动化 / PLC 集成层研究](file:///d:/filework/excel-to-diagram/docs/specs/research-warehouse-automation-integration-2026-11-30.md)。

## 11. 来源

### Oracle（官方）
- [Collect Operational Process Data from Connected Equipment When Executing Production at a Workstation（25C）](http://docs.oracle.com/en/cloud/saas/readiness/scm/25c/mfg25c/25C-mfg-wn-f38038.htm)
- [Create and Use Process Operational Parameters in Work Definitions（26C）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumf/create-and-use-process-operational-parameters-in-work-definitions.html)
- [Set Up Connected Assets and Equipment（25D）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faims/set-up-connected-assets-and-equipment.html)
- [About Operational Commands（26C，MQTT 命令主题）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faims/about-operational-commands.html)
- [Associate Equipment Resource Instances（资产与机台关联、同 plant 唯一）](http://docs.oracle.com/en/cloud/saas/supply-chain-management/23a/faumf/how-you-manage-resources.html)
- [Importing Sensor Devices Data（up/down/idle/in-use 告警数据）](https://docs.oracle.com/cloud/latest/adaptive-intelligent-apps-mfg/AIMUG/T667475T667480.htm)
- [Oracle Maintenance Cloud R13：IoT 事件创建维护工单](https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r13/wn/r13-2018-scm-maintenance-wn.htm)

### IBM Maximo（官方）
- [Maximo Monitor 9.1：设备库与网关（Modbus / OPC-UA / BACnet / MTConnect）](https://www.ibm.com/docs/en/masv-and-l/maximo-monitor/cd?topic=SSQR84_cd%2Fiot%2Foverview%2Fwhatsnew_9_1.htm)
- [Creating measurement point records（warning/action limits）](https://www.ibm.com/docs/en/max-it/cd?topic=monitoring-creating-measurement-point-records)
- [Creating preventive maintenance records（计量频率自动生成工单）](https://www.ibm.com/docs/en/masv-and-l/maximo-manage/8.3.0?topic=records-creating-preventive-maintenance)
- [Maximo Monitor end to end（读数→告警→异常评分→service request）](https://community.ibm.com/community/user/blogs/mohamed-chihaoui/2026/11/22/maximo-monitor-end-to-end-reference)

### SAP（官方产品页 / 二手实现资料）
- [SAP Asset Performance Management（IoT 传感器 + 规则）](http://global.sap.com/uk/products/scm/apm.html)
- [SAP Digital Manufacturing Cloud 概览（OEE 损失桶、RCA、跨层级分析）](https://www.nbs-us.com/hubfs/Industry%204_0%20revolution%20powered%20by%20SAP%20Digital%20Manufacturing%20Cloud%20Overview%20V7.pdf)
- [SAP Fiori：采集/展示计量凭证（计量点与计数器）](https://fiori.app/apps/eam/flexus-eam-messbelege-erfassen)
- [SAP Fiori：按对象分析故障（停机历史与指标）](https://fiori.app/apps/eam/flexus-eam-auswertung-stoerungen-objekt)
- [S/4HANA EAM Analytics（Breakdown analysis MCI7/MCJB/MCJC）](https://cdn2.hubspot.net/hubfs/4387295/Tips%20en%20tricks/12-2019/12%20VNSG%20Tips%20%26%20Tricks%20-%20EAM%20Analytics%20in%20S4HANA%20-%20Ideo.pdf)
- [SAP APM 2609：HTTP/MQTT 时序接入与规则](https://saptix.com/2026/10/01/whats-new-in-sap-asset-performance-management-2609/)

### IFS（官方 PDF + 二手）
- [Manufacturing Execution System (MES) in IFS Cloud（OEE / SPC / 直连机台）](https://www.ifs.com/-/media10/project/ifs/ifs/assets/IFS_FS_MES_in_IFS_Cloud_12_24.pdf)
- [ERP IIoT Integration 2026（IFS Connected Assets：MQTT broker + 边缘）](https://www.erpimplementation.eu/en/erp-iiot-connect-shop-floor-real-time-opc-ua-mqtt-edge/)

### 第二梯队 CMMS（官方帮助中心）
- [Fiix Downtime tracker](https://helpdesk.fiixsoftware.com/hc/en-us/articles/115001618163-Downtime-tracker)
- [Fiix Change equipment status（状态 + 原因）](https://helpdesk.fiixsoftware.com/hc/en-us/articles/9835886740884-Change-equipment-status)
- [Fiix Asset Downtime History 报表](https://helpdesk.fiixsoftware.com/hc/en-us/articles/13264152818324-Report-library)
- [Limble Tracking Downtime（planned/unplanned、MTBF/MTTR）](https://help.limblecmms.com/en/articles/3006463-tracking-downtime)
- [Limble Guidewheel 集成（传感器 running/idle/down → 工单）](https://help.limblecmms.com/en/articles/17591452-guidewheel-integration-overview-and-faqs)
- [MaintainX About Assets（Online/Offline/Do Not Track、planned/unplanned）](https://help.getmaintainx.com/about-assets)
- [MaintainX Asset Health Reports（Most Problematic / Planned vs Unplanned）](https://help.getmaintainx.com/about-asset-health-reports)
- [MaintainX Downtime Tracking Guide（停机原因分类方法）](https://www.getmaintainx.com/blog/downtime-tracking)

### 标准
- [ISA-95 Standard（层级模型）](https://www.isa.org/standards-and-publications/isa-standards/isa-95-standard)
- [OPC UA ISA-95 Base Information Model（设备层级枚举）](https://reference.opcfoundation.org/ISA-95/v100/docs/7)
- [OPC UA PackML 概览（标准机器状态、OEE 与 RCA 数据）](https://reference.opcfoundation.org/PackML/v101/docs/4.2)
- [ISA 博客：PackML 实现要点（blocked / starved 计入 OEE）](https://blog.isa.org/reaching-the-next-industrial-level-with-packaging-machine-communication-standards)
- [Microsoft Learn：Dynamics 365 机器状态场景（无信号超时告警）](https://learn.microsoft.com/sk-sk/dynamics365/supply-chain/sensor-data-intelligence/sdi-scenario-equipment-downtime)