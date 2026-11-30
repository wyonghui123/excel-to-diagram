# 仓库自动化 / PLC 集成层：头部产品研究

> 目的：回答「WMS/MES 与输送线、堆垛机、穿梭车、分拣机、AGV/AMR、PLC 之间的集成层，头部产品做到什么程度、边界在哪、契约怎么写」。
> 回答五个问题：
> 1. 集成层的形态有几种，WCS 是否必需。
> 2. 南向协议（OPC UA / Modbus / TCP telegram）由谁承担。
> 3. WMS ↔ WCS/设备 的消息契约包含哪些要素（生命周期、幂等、重同步）。
> 4. 设备族（输送线 / AS/RS / 穿梭车 / 分拣机 / AGV）如何映射到业务对象。
> 5. 我方平台缺什么，P2 最小切片应该只做哪几件事。
>
> 范围：SAP EWM（MFS）、Manhattan Active WM（内置 WES）、Oracle WMS Cloud（MHE API）、Dynamics 365 SCM（MHE 集成）、AutoStore（Grid API）、Dematic / Swisslog（独立 WCS）；标准锚点 OPC UA、MQTT Sparkplug B、VDA 5050、PackML（ISA-TR88）、ISA-95。
> 状态：研究结论（仅文档，不改代码、不改表、未提交）。
> 关联：[设备层集成待办：头部产品对标研究](file:///d:/filework/excel-to-diagram/docs/specs/research-device-layer-integration-vendors-2026-11-30.md)（EAM/MES 视角）、[P1 设备运行时规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-runtime-p1-2026-11-30.md)

---

## 1. 结论摘要（TL;DR）

1. **集成层有三种形态，不是一种**：① WMS 内建执行层（Manhattan Active WM 的 WES、SAP EWM 的 MFS）；② WMS 只定义 API、设备侧自建 WCS（Oracle WMS Cloud）；③ 独立 WCS 作为中间层（Dematic iQ / Swisslog SynQ），WMS 只给业务任务。**三者共同点：WMS 不理解 PLC，WCS/网关理解 PLC。**
2. **协议栈不进 WMS/MES**。近设备用 OPC UA / Modbus / 厂商私有 TCP telegram；边缘网关做归一化；跨系统用 REST 或消息队列；AGV 单独走 VDA 5050（MQTT + JSON）。这一条对所有六家都成立。
3. **SAP EWM MFS 是「telegram 契约」的教科书**：PLC 主记录 → Communication Point（逻辑通道）→ 通道，三层把「设备是谁 / 消息怎么走 / 队列积压在哪」分开；TCP 流式无消息边界，必须显式定界。
4. **Oracle 的反面教材最有价值**：明确不支持文件/SFTP 交换，MHE 一律走标准 REST；且部分接口是**整包覆盖而非增量**——设计契约时必须先明确「增量还是全量」，否则会静默丢数据。
5. **契约要素是可枚举的 8 条**：任务生命周期、状态回报、幂等键、存储转发、断线重同步、看门狗/超时、顺序与容量、异常与死信。头部产品的差异只在「谁实现」，不在这 8 条本身。
6. **我方差距集中在「没有接入层」而不是「没有 WMS 功能」**：`channel_type` 只有 4 值、无 MQTT/OPC UA、无 `device_signal_mapping`、无 WCS 任务对象、设备只有 6 个 `asset_class` 无子类型、产线级停机无归约。P1 的停机台账与状态机不依赖这些，可先落地。
7. **P2 最小切片应是「接入契约」不是「WCS」**：只做信号映射 + 幂等入库 + 连接通道枚举 + 未归因停机，不做调度算法、不做协议驱动、不做 MQTT Broker。
8. **集成层不是 WMS 专属（本文最重要的一条）**：ISA-95 把 `Storage Zone` 与 `Production Line` 并列为 Work Center 类型；我方 `production_task` 与 `equipment` 走同一套 `resource / resource_group` 模型。因此 P2 必须定位为**平台级设备集成层**，WMS 与生产各做一个适配器，共用内核（详见附录 C）。

---

## 2. 六家产品集成层对比

### 2.1 对比矩阵

| 产品 | 集成层形态 | WMS→设备（下行） | 设备→WMS（上行） | 传输 | 关键设计取舍 |
|---|---|---|---|---|---|
| **SAP EWM（MFS）** | WMS 内建物料流控制 | 业务任务 → telegram → PLC | telegram → 状态/确认 | TCP/IP（也支持 RFC） | 三层主数据（PLC / Communication Point / 通道），消息有类型与方向；有重发与积压监控 |
| **Manhattan Active WM** | WMS 内建 WES | 统一编排任务 → 预认证插件 → 设备 | 插件回传状态/事件 | API-first | `Manhattan Automation Network` 预认证设备插件；对已认证设备可不额外买 WCS |
| **Oracle WMS Cloud** | WMS 只出 API，设备侧自建 | 标准 REST 接口 | 标准 REST 接口 | REST/HTTPS | 明确不走 SFTP/文件；预置接口逐步收敛到标准 API；部分接口整包覆盖 |
| **Dynamics 365 SCM** | WMS 出消息，MHE 侧对接 | 出站消息队列 → MHE | 入站消息队列 → WMS | 消息（XML/JSON） | 出入站两条队列显式分离，WMS 不关心设备内部 |
| **AutoStore** | 设备厂商自带控制器 | WMS → Controller：料箱到端口任务 | Controller → WMS：任务完成/异常 | REST / 消息 | WMS 技术无关，只表达「哪个料箱到哪个端口」 |
| **Dematic iQ / Swisslog SynQ** | 独立 WCS 中间层 | WMS → WCS：业务任务 | WCS → WMS：任务状态 | API/消息 | WCS 承担设备调度、路径、流量控制；向下对接 PLC/MFC |

### 2.2 三种形态的判据

| 形态 | 适用条件 | 代价 | 代表 |
|---|---|---|---|
| WMS 内建执行层 | 设备标准化程度高、单仓单厂商 | WMS 变重，换设备要改 WMS | SAP EWM MFS、Manhattan |
| WMS 只出 API | 设备厂商生态成熟、有标准接口 | 每家设备对接一次，重复建设 | Oracle WMS Cloud |
| 独立 WCS | 多厂商设备混用、需要统一调度 | 多一层系统与一套契约 | Dematic、Swisslog |

对我方的含义：**我们既不做 WMS 内建 MFS，也不做 WCS**；定位是「第三种形态里的 WMS 侧」——只定义契约与业务对象，设备调度留给客户既有 WCS。

---

## 3. 参考架构：五层与协议分工

### 3.1 分层

| 层 | 职责 | 典型技术 | 谁承担 |
|---|---|---|---|
| L0 设备/PLC | 电机、光电、条码、安全回路 | 梯形图、厂商总线 | 设备厂商 |
| L1 边缘网关 | 协议适配、点位采集、边缘缓存 | OPC UA Client、Modbus、EtherNet/IP、MTConnect | 网关/边缘（**不在我方**） |
| L2 消息骨干 | 传输、离线缓存、设备生命周期 | MQTT + Sparkplug B | 客户 IT/OT |
| L3 映射/契约 | tag → 设备/工位/参数；任务契约 | REST/消息 + 主数据 | **我方（P2）** |
| L4 事件 | 运行/停机/任务状态事件 | 入库 API | **我方（P1 已覆盖停机）** |
| L5 状态与 KPI | 状态机、MTTR/MTBF、可用率、OEE | 服务层 | **我方（P1 已覆盖设备级）** |

### 3.2 协议选择矩阵

| 场景 | 推荐 | 理由 | 不要用 |
|---|---|---|---|
| PLC/传感器近设备 | OPC UA（首选）、Modbus TCP | 有信息模型、订阅、方法调用 | 让 MES 直连私有 TCP |
| 跨车间/跨云采集骨干 | MQTT + Sparkplug B | 出生/死亡证书解决「在线但不更新」；按异常上报省带宽 | 裸 MQTT + 自定义 JSON（无生命周期） |
| AGV/AMR 车队 | VDA 5050（MQTT + JSON） | 已是事实标准，订单/即时动作/状态三件套 | 每家私有协议各写一套 |
| 包装/产线设备状态 | PackML（ISA-TR88）状态模型 | 状态与 OEE 损失桶口径统一 | 自定义自由文本状态 |
| WMS ↔ WCS 业务任务 | REST 或消息队列（JSON） | 可幂等、可重放、可观测 | 文件/SFTP 落盘轮询 |
| ERP ↔ MES（可选） | ISA-95 / B2MML | 已有标准 XML 词汇 | 自定义 XML |

### 3.3 四个标准的定位（不要混用）

- **OPC UA**：解决「怎么读到一个点、一个方法」。面向连接、有会话，适合网关到设备。
- **Sparkplug B**：解决「MQTT 上怎么表达设备生命周期和点位语义」。面向消息，适合网关到平台。
- **VDA 5050**：解决「车队控制怎么派单、怎么收状态」。是**应用层协议**，不是通用 IoT 协议。
- **PackML**：解决「设备状态怎么定义、OEE 时间怎么分桶」。是**语义模型**，可映射到 OPC UA 或 MQTT。

一句话：**OPC UA 管连接，Sparkplug B 管传输语义，VDA 5050 管车辆编排，PackML 管状态词汇。**

---

## 4. WCS ↔ WMS 契约要素（可直接抄的 8 条）

### 4.1 任务生命周期

```
CREATED → DISPATCHED → ACCEPTED → IN_PROGRESS → COMPLETED
                ↓           ↓            ↓
             REJECTED    CANCELLED     FAILED
```

- `DISPATCHED` 与 `ACCEPTED` 必须分开：前者是 WMS 已发出，后者是设备已接管。缺一个就无法区分「没收到」和「收到了做不了」。
- `FAILED` 必须带原因码与是否可重试标记（`retryable: true/false`）。

### 4.2 状态回报

| 层级 | 内容 | 频率 |
|---|---|---|
| 连接层 | 在线/离线（心跳） | 秒级 |
| 设备层 | 就绪/运行/故障/维护（PackML 子集） | 状态变化时 |
| 任务层 | 当前节点、进度、完成/异常 | 节点变化时 |

三层不能合并成一个 `status` 字段——设备故障与任务失败是两个事实。

### 4.3 幂等

- 幂等键用**业务任务号**（`task_no` / `order_id`），不用自增 id、不用时间戳。
- 重复下发返回**既有任务的当前状态**，不新建、不报错。
- 设备侧重复上报用 `event_id` 去重（P1 已定的 `source='IOT'` 拒收正是为 P2 留位）。

### 4.4 存储转发（store-and-forward）

- WMS 不可用时，WCS/网关**本地缓存**任务与事件，恢复后按序回放。
- 回放必须幂等，否则一次断网会产生重复任务。
- 缓存要有上限与淘汰策略，并上报积压量（SAP MFS 的通道队列积压就是这一项）。

### 4.5 断线重同步（resync）

- 重连后**先要全量快照**（未完成任务 + 设备状态），再开始增量。
- 缺快照会导致「设备做完了但 WMS 不知道」的永久悬挂。
- 重同步要能识别「任务已被他人取消」这类冲突，冲突处置要显式定义（以 WMS 为准或以设备为准）。

### 4.6 看门狗与超时

- 心跳超时 → 判定离线，进行中任务标记 `UNKNOWN`（不是失败，也不是成功）。
- 任务超时 → 触发重试或转人工，不能无限等待。
- 超时阈值必须可配置，不能硬编码。

### 4.7 顺序与容量

- 同一端口/工位/巷道内任务**串行**，跨端口可并行。
- WCS 上报容量/可用性，WMS 据此限流——否则会「派单把缓存打爆」。
- 换型/维护窗口要能暂停派单，而不是靠设备拒绝。

### 4.8 异常与死信

- 重试超过 N 次进死信，必须有界面可查、可人工重放。
- 协议解析失败、未知 tag、未知设备一律**拒收 + 留证据**，不允许静默丢弃或猜设备。

---

## 5. 设备族 → 平台对象映射

| 设备族 | 业务语义 | 任务粒度 | 关键状态 |
|---|---|---|---|
| 输送线 conveyor | 物料搬运通道 | 段/工位占用 | 运行/堵塞/急停 |
| 堆垛机 AS/RS | 存取货位 | 单次存取 | 取货/放货/故障 |
| 穿梭车 shuttle | 货架内搬运 | 单次搬运 | 行驶/取放/充电 |
| 分拣机 sorter | 按目的地分流 | 单件分拣 | 运行/堵塞/满仓 |
| 提升机 lift | 跨层搬运 | 单次提升 | 上下行/等待 |
| AGV/AMR | 自主搬运 | 单个订单（VDA 5050 `order`） | 空闲/执行/充电/故障 |
| AutoStore | 料箱到人 | 料箱到端口 | 取箱/送箱/异常 |

平台侧只需两类对象：
1. **设备实例**：属于哪台设备（现有 `equipment`），带 `asset_class` + 子类型 + 所属工位/产线。
2. **自动化任务**：谁派给谁、做到哪一步（建议新增 `automation_task`，见 §7）。

> 不建议为每种设备建独立实体表：头部产品里只有 AutoStore 这种「整机解决方案」有专有对象，其余设备统一抽象为「设备 + 任务」。

---

## 6. 我方现状与差距

| 能力 | 现状 | 证据 | 差距等级 |
|---|---|---|---|
| 连接通道类型 | `webhook / rest / file / b2b` 四种 | [integration_connection.yaml L44-60](file:///d:/filework/excel-to-diagram/meta/schemas/integration_connection.yaml#L44-L60) | 高：无 MQTT/OPC UA 元数据 |
| 认证方式 | none/api_key/basic/bearer/oauth2_cc/hmac | [integration_connection.yaml L151-156](file:///d:/filework/excel-to-diagram/meta/schemas/integration_connection.yaml#L151-L156) | 低：够用 |
| IoT 事件入库 | `source='IOT'` 仅枚举，P1 拒收 | [spec-device-runtime-p1 §2.2](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-runtime-p1-2026-11-30.md) | 高：无幂等入库 API |
| 信号/测点映射 | 无 `device_signal_mapping` | 全仓无该实体 | 高：tag 无法落到设备/参数 |
| 设备子类型 | 只有 `asset_class`（生产/设施/车辆/工装/IT/仪表） | [equipment.yaml L118-152](file:///d:/filework/excel-to-diagram/meta/schemas/equipment.yaml#L118-L152) | 中：无法区分输送线与堆垛机 |
| 产线/工作中心 | `resource_group.group_kind` 含 `work_center / station / work_unit`，无独立表 | [resource_group.yaml L132-165](file:///d:/filework/excel-to-diagram/meta/schemas/resource_group.yaml#L132-L165) | 中：有骨架，缺归约 |
| 停机聚合 | 设备级已定（P1），产线级未定 | P1 §2.2 明确不在范围 | 中：产线停机需区间并集 |
| WCS 任务对象 | 无；`transport_*` 6 个对象与仓库自动化无关 | 全仓仅有 appointments/handover/lane 等 | 高：无任务契约载体 |
| 设备状态写入 | `operational_status` 无运行时写入方 | min 见 P1 §1 证据链 | 已由 P1 解决 |
| 状态投影框架 | `apply_projection` 只支持「子表状态列 + 单因子归约」 | [status_projection.py](file:///d:/filework/excel-to-diagram/meta/core/status_projection.py) | 中：设备多事实联合状态不适用 |

**根因判断**：不是「WMS 功能缺失」，而是**缺一个显式的接入层（L3 映射 + L4 事件入口）**。P1 把 L4/L5 的设备级补上了，L1/L2 永远不该由我们实现，L3 是 P2 唯一该补的。

---

## 7. 建议的 P2 最小切片（接入契约）

按依赖排序，每件事都可独立验收：

| # | 交付 | 内容 | 不做什么 |
|---|---|---|---|
| A1 | 连接通道扩展 | `channel_type` 增加 `mqtt / opcua`（**仅连接元数据**：地址、主题前缀、认证），不实现驱动 | 不写 MQTT 客户端、不写 OPC UA 客户端 |
| A2 | 信号映射 `device_signal_mapping` | `plant + gateway + tag` 唯一键；映射到 `equipment_id` / 参数 / 工位；带质量码与单位 | 不做点位自动发现 |
| A3 | IoT 入站 API | `event_id` 幂等；无映射拒收并留异常事件；`source='IOT'` 开放 | 不做批量文件导入 |
| A4 | 设备子类型 | `equipment` 增加 `equipment_kind`（conveyor/asrs/shuttle/sorter/lift/agv/autostore/other） | 不建 8 张实体表 |
| A5 | 自动化任务 `automation_task` | 幂等键 `task_no`、生命周期 7 态、外部系统引用、失败原因/可重试 | 不做调度算法、不做路径规划 |
| A6 | 产线级停机归约 | 子设备区间**并集**（非相加）→ `resource_group` 级可用率 | 不做班次日历 |
| A7 | 未归因停机 | `reason_code` 可空 + `attributed=false`，供 PLC 自动事件先落库、后补原因 | 不做自动原因推断 |

**P2 验收口径**：一条输送线堵塞 → 网关上报 → 映射到设备 → 自动开未归因停机 → 人工补原因关闭 → 产线可用率变化。这条链路走通即达标。

---

## 8. 不照搬清单

| 不照搬 | 原因 |
|---|---|
| 在平台内实现 OPC UA / Modbus / EtherNet/IP 协议栈 | 网关职责；自研等于长期维护设备兼容性泥潭 |
| 自建 MQTT Broker | 客户 OT 侧已有；我们只是订阅方 |
| Telegram 级定界解析（定长/分隔符/长度头） | 属于边缘网关，不属于业务平台 |
| WCS 调度算法（路径、交通管制、设备指派） | 与 WMS 定位冲突，且客户已有 WCS |
| 为每种设备建独立实体表 | 设备族差异在属性不在结构；用 `equipment_kind` + 扩展属性 |
| 文件/SFTP 交换设备任务 | Oracle 已明确弃用；不可幂等、不可观测 |
| 「一条消息一个事务」的强一致 | 设备网络必然抖动；必须接受最终一致 + 重同步 |

---

## 9. 裁决建议（原待确认，已做产品取证，详见附录 B）

| # | 问题 | 建议裁决 | 一句话依据 |
|---|---|---|---|
| Q1 | P2 是否引入 `automation_task` 独立对象 | **引入**；P1 的 `equipment_downtime` 不加 `external_ref` | EWM 的 warehouse task 是原子指令、warehouse order 是任务包，任务与 telegram 分离；任务与停机是 N:M |
| Q2 | `equipment_kind` 用枚举还是字典表 | **枚举**（YAML 真源 + 迁移播种），与 `asset_class` 同规 | 值需代码分支、跨行业扩展只改 YAML；头部用可配置类别但需治理，不必为其建表 |
| Q3 | 产线归约放 `resource_group` 还是新建 `production_line` | **复用 `resource_group`**，不新建实体 | ISA-95 里 Production Line 是 Work Center 的类型；我方 `equipment.resource_id → resource_group_members.resource_id` 链路已通 |
| Q4 | 未归因停机是否回填 P1 | **回填，但用系统原因码 `UNATTRIBUTED`**，不放开空值 | 行业做法是显式「未分类/待复核」（阈值 5–15%），不是让原因留空 |

---

## 10. 来源

**SAP**
- SAP EWM Material Flow System（MFS）：PLC 主数据、Communication Point、通道、telegram 结构与监控（SAP Help / 实施资料）。
- SAP EWM 与自动化设备集成的分层与消息方向说明。

**Manhattan Associates**
- Manhattan Active Warehouse Management：内置 WES 与统一自动化编排。
- Manhattan Automation Network：预认证设备插件目录。

**Oracle**
- Oracle WMS Cloud MHE 集成：标准 REST API、明确不走文件交换、预置接口收敛到标准 API。
- 代表接口：Induct LPN（入站）、From MHE（整包更新语义）。

**Microsoft**
- Dynamics 365 Supply Chain Management：MHE 集成，出站（WMS→MHE）与入站（MHE→WMS）双队列消息。

**AutoStore**
- AutoStore 与 WMS 集成：WMS 技术无关，任务粒度「料箱到端口」，经控制器 REST/消息交互。

**Dematic / Swisslog**
- Dematic iQ、Swisslog SynQ：独立 WCS 位于 WMS 与 PLC/MFC 之间，承担设备调度与流量控制。

**标准**
- OPC UA（IEC 62541）：信息模型、订阅、方法调用。
- MQTT Sparkplug B（Eclipse Tahu）：NBIRTH/NDEATH/DBIRTH/DDEATH、状态管理、按异常上报。
- VDA 5050 v3.0.0（2026-03）：`order` / `instantActions` / `state` / `factsheet`，MQTT + JSON。
- PackML（ISA-TR88.00.02）：标准状态机与 OEE 时间损失桶。
- ISA-95（IEC 62264）：L0–L4 层级；B2MML 为其 XML 实现。

---

## 附录 B：四项裁决的产品证据与落地口径

> 本节针对 §9 的 Q1–Q4，给出产品证据、裁决理由与可直接落地的细节。与原建议冲突时以本节为准（Q4 的表述已修正）。

### B0 裁决总表

| # | 裁决 | 落地成本 | 何时做 |
|---|---|---|---|
| Q1 | 引入 `automation_task` 独立对象；`equipment_downtime` 不加 `external_ref` | P2 新增 1 张表 + 1 组动作 | P2 |
| Q2 | `equipment_kind` 用 YAML 枚举（8 值 + `OTHER`），可空 | 1 个字段 + 迁移播种 | P2 |
| Q3 | 复用 `resource_group`，不新建 `production_line`；`work_center_kind` 为可选增强 | 0 张新表，0 个新外键 | P2 只做归约 |
| Q4 | 新增系统原因码 `UNATTRIBUTED`；不放开空值 | P1 种子 +1 行 | **P1（现在就加）** |

### B1 Q1：任务必须是独立对象

**产品证据**

- SAP EWM 把「任务」拆成三层：`warehouse task` 是**原子移动指令**（「把这个库位的这个数量移到那个库位」），由系统生成、不由人录入；`warehouse order` 是把多条 task 打包给一个执行者的**工作单元**；MFS 再把这些任务翻译成与输送线/堆垛机控制器交换的 **telegram**，承担物料流计算机职责。任务、任务包、设备报文是三个生命周期不同的对象。
- Manhattan Active WM 的 work/task 与自动化插件回传分离；Oracle WMS Cloud 的 MHE request 独立；Dynamics 365 的 work / work line 独立。六家里没有任何一家把「设备任务」压成停机记录的一个字段。

**为什么不能塞进 `equipment_downtime`**

1. 关系是 N:M：一段堵塞停机可以导致多条任务积压；一个任务也可能经历多段停机（取货失败→重试→再失败）。
2. 生命周期不同：任务 7 态（`CREATED→DISPATCHED→ACCEPTED→IN_PROGRESS→COMPLETED/FAILED/CANCELLED`），停机只有 3 类（planned/unplanned/changeover）+ 开关。
3. 报表维度不同：任务看吞吐、超时率、设备利用率；停机看 MTBF/MTTR、原因帕累托。压在一起会让两张报表都算不清。
4. 关联方向反了：如果给 `equipment_downtime` 加 `external_ref`，等于说「停机是主体、任务是附属」；实际是**任务因停机受影响**，关联应挂在任务侧。

**落地细节（P2）**

`automation_task` 最小字段：`task_no`（唯一，幂等键）、`task_type`（move/store/retrieve/sort/charge）、`equipment_id`（可空=设备组）、`external_system` + `external_ref`（WCS 侧单号）、`status`（7 态）、`payload`（JSON，设备私有字段）、`retryable`、`fail_reason_code`、`dispatched_at / accepted_at / completed_at`、`source_ref`（来源单据）。

**P1 不动**：`equipment_downtime` 保持原字段，不预留 `external_ref`。

### B2 Q2：`equipment_kind` 用枚举，不用字典表

**产品证据**

- SAP PM 的 `Equipment Category` 存在 `T370T` 配置表，经 SPRO 维护（M 机器 / P 生产资源工具 / Q 检测设备 / S 销售设备），是可配置主数据而非硬编码。
- Maximo 用 Classification / Specification 层级对资产分类，可自定义。
- 但两者的前提是「跨行业 + 客户自助维护」；且都强调分类**要治理**（分类膨胀会让报表失效）。

**判据**

| 判据 | 结论 |
|---|---|
| P2 是否需要客户自助新增设备类型 | 不需要（8 类覆盖主流仓储设备） |
| 代码是否依赖具体值 | 是（输送线=段占用、AGV=VDA 5050 order、AS/RS=单次存取），枚举可在加载期校验 |
| 扩展成本 | 改 YAML + 一条幂等迁移，远低于新建字典表 + UI |
| 与既有范式一致性 | `asset_class` 已是枚举，同规可读 |

**裁决**：`equipment_kind` 取值为 `CONVEYOR / ASRS / SHUTTLE / SORTER / LIFT / AGV_AMR / AUTOSTORE / OTHER`，可空（仅 `asset_class='PRODUCTION'` 时建议填，服务层提示不硬约束）。

**升级路径**：若 P3 出现客户自定义诉求，把值迁入字典表（值不变，只换外键），是一次可控迁移，不必现在预支复杂度。

### B3 Q3：复用 `resource_group`，不新建 `production_line`

**产品证据**

- ISA-95（含 OPC UA 的 ISA-95 信息模型）：Site → Area → **Work Center**（类型含 Process Cell / Production Unit / **Production Line** / Storage Zone）→ Work Unit。**Production Line 是 Work Center 的一个类型，不是独立层级**。
- Maximo：Location 是「对 asset/device 分类的容器」，资产挂在 location 下；产线是 location 层级，不是独立资产类型。

**我方已有链路（关键）**

- `equipment.resource_id` → `resource`（唯一，[equipment.yaml L806-812](file:///d:/filework/excel-to-diagram/meta/schemas/equipment.yaml#L806-L812)）；
- `resource_group_members(group_id, resource_id)` 唯一（[resource_group_member.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/resource_group_member.yaml)）；
- `resource_group` 有 `parent_group_id`（可建树）、`membership_mode`（members / children 互斥）（[resource_group.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/resource_group.yaml)）。

即 **设备 → 工作中心/产线** 已经不需要新表、新外键：建一个 `group_kind='work_center'` 的节点，把设备对应的 resource 加为成员即可。

**裁决**

1. 不新建 `production_line` 实体；产线 = `resource_group(group_kind='work_center')`。
2. **不要**把 `production_line` 加进 `group_kind` 枚举——那会让「工作中心」与「产线」变成并列类型，与 ISA-95 不符。需要区分时加可选字段 `work_center_kind`（`process_cell / production_unit / production_line / storage_zone`），P2 可不做。
3. 归约口径：产线停机 = 子设备停机区间**并集**（任一子设备停即产线受影响），**不能相加**（重叠区间会重复计时）；同时提供瓶颈视角（`resource_group` 已有 bottleneck 聚合）。
4. 注意 `membership_mode` 互斥：中间层节点挂子组，叶子节点挂成员，建树时按层级分配。

### B4 Q4：加 `UNATTRIBUTED` 系统原因码，不放开空值

**产品证据**

- 行业口径：`Other/Unknown` 占比健康值 <5%，超过 15% 说明分类体系失效、应先补信号源而不是加菜单项；做法是显式保留 `OTH-UNCL`（unclassified / pending investigation），设 24h 复核 SLA，**宁可标 pending 也不猜**。
- 无 PLC 报警、无操作员的「静默空闲」会被记录为 unclassified downtime——这是自动化接入后的必然产物，不是数据质量问题。

**为什么不用「`reason_code` 可空 + `attributed` 列」**

1. 空值语义歧义：「没填」「不需要填」「系统没拿到」三种情况无法区分。
2. 与 P1 的 D4（`unplanned/planned` 关闭必须有原因）直接冲突，要么改 D4，要么留空绕开校验。
3. 多一列就有第二个真源：`attributed` 与 `reason_code` 可能不一致。

**裁决**

1. `reason_codes` 新增系统种子 `UNATTRIBUTED`（未归因），`scope='equipment'`、`category='downtime'`。
2. 人工 UI **不展示**该值；仅系统在自动关闭 / PLC 自动事件时写入。
3. `attributed` 不落列，由 `reason_code != 'UNATTRIBUTED'` 派生。
4. D4 不变：关闭时仍要求原因码，系统自动填 `UNATTRIBUTED` 即满足。
5. 看板新增「未归因占比」，>15% 提示补信号源或补原因。

**P1 改动**：只在 §5.1 原因种子表加一行 `UNATTRIBUTED | 未归因`，**零逻辑改动**；这样 P2 接 PLC 自动事件时不需要再改字典。

### B5 对 §7 P2 切片表的修订

| # | 原写法 | 修订后 |
|---|---|---|
| A4 | `equipment_kind`（conveyor/asrs/...） | 明确枚举值 `CONVEYOR/ASRS/SHUTTLE/SORTER/LIFT/AGV_AMR/AUTOSTORE/OTHER`，可空 |
| A5 | `automation_task` | 补 B1 的最小字段集；明确 `task_no` 为幂等键、7 态生命周期 |
| A6 | 产线级停机归约 | 明确链路 `equipment.resource_id → resource_group_members`；口径为区间**并集** + 瓶颈视角 |
| A7 | 未归因停机 | 改为「系统原因码 `UNATTRIBUTED`」，P1 预先播种，P2 直接使用 |

### B6 本节来源

- SAP EWM warehouse task / warehouse order 的原子指令与任务包定义；MFS 与输送线、堆垛机控制器交换 telegram 的定位。
- SAP PM `T370T` Equipment categories（SPRO 可配置）。
- ISA-95 / OPC UA ISA-95 信息模型：Work Center 类型含 Production Line、Storage Zone。
- IBM Maximo：Location 作为资产/设备容器；Classification / Specification 分类结构。
- OEE 与停机原因治理：Other/Unknown 占比阈值、`OTH-UNCL`、24h 复核 SLA、静默空闲记为 unclassified。

---

## 附录 C：集成层是平台级能力，不是 WMS 专属

> 结论先行：**确认成立**。设备集成层属于 ISA-95 Level 3（MOM）的公共能力，WMS 与生产都是它的消费者。P2 若按「WMS 集成」立项，会在一年内被迫为产线再建一套同构的东西。

### C1 标准层面的证据：产线与仓库在设备层级上同构

- ISA-95 / OPC UA ISA-95 信息模型：`Site → Area → Work Center → Work Unit`，而 **Work Center 的类型包含 `Process Cell / Production Unit / Production Line / Storage Zone`**。也就是说「产线」和「仓储区」不是两个体系，而是同一层级的两个类型。
- ISA-95 Level 3（MOM）的职能范围明确包含生产执行、维护、质量与**库存移动（inventory movement）**——WMS 只是 Level 3 的一个功能域，不是承载设备集成的唯一系统。
- 结论：设备模型、信号、事件、任务这些「基层」概念天然跨域，不应绑定到某个业务域。

### C2 产品层面的正反例

| 产品 | 做法 | 评价 |
|---|---|---|
| **SAP EWM MFS** | 直接与 PLC 交换 telegram，能力很强，但**内嵌在 EWM 内、仅 Decentralized EWM 可用**；生产侧只能通过「EWM 给产线供料」间接受益 | **反例**：能力被产品边界锁死，生产无法复用 |
| **SAP 生产侧** | Digital Manufacturing / MII 另有一套车间连接（OPC UA / MQTT） | 与 MFS 并列，形成两套设备接入 |
| **Oracle** | Manufacturing 的 IoT operational data 与 Maintenance 共用一套事件入口；WMS Cloud 的 MHE 另走 REST | **半统一**：生产+维护统一，仓储独立 |
| **Manhattan / Dematic / Swisslog** | WES/WCS 专注仓储，生产不覆盖；产线由 MES/SCADA 负责 | 域内合理，跨域不复用 |
| **现代 MOM（如单模型 MES 产品）** | 生产、质量、库存、维护共用一套设备与事件模型 | **正例**：正是我方平台应有的形态 |

补充事实：SAP 自己的白皮书也讲「EWM 通过 MFS + 自动化高架库/输送线给**产线供料**」——这恰恰说明仓储自动化设备本身就在服务生产，硬按 WMS 边界切会切断真实业务链路。

### C3 我方平台的取证：已经是 MOM 形态，不是纯 WMS

| 事实 | 证据 |
|---|---|
| 生产任务用 `resource_id`（实际设备/工位）+ `resource_group_id`（工作中心） | [production_task.yaml L176-L203](file:///d:/filework/excel-to-diagram/meta/schemas/production_task.yaml#L176-L203)，注释明确「全库禁用 `work_center_id`」 |
| 设备通过唯一 `resource_id` 接入同一资源模型 | [equipment.yaml L806-L812](file:///d:/filework/excel-to-diagram/meta/schemas/equipment.yaml#L806-L812) |
| 资源可入组（工作中心/产线） | [resource_group_member.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/resource_group_member.yaml) 的 `(group_id, resource_id)` |
| 已有设备兼容性守卫 | `equipment.yaml` 的 `MD-G14 / equipment_resource_compatibility`（asset_class 与 resource_kind 相容） |
| 已有参数采集对象 | `measurement_record`（生产侧已在用，P1 不改） |

**结论**：平台已有「统一资源 + 统一设备 + 参数采集 + 生产任务」四件套，设备集成层接进来即可同时服务生产与仓储，不需要也不应该为 WMS 单开一套。

### C4 统一内核 + 两个适配器

| 维度 | 共享内核（P2 只做这一层） | 生产适配 | 仓储适配 |
|---|---|---|---|
| 设备实例 | `equipment` + `equipment_kind` | 产线设备、机器人、检测设备 | AS/RS、穿梭车、分拣机、AGV |
| 信号映射 | `device_signal_mapping`（tag → 设备/参数/工位） | 工艺参数、节拍、报警 | 任务状态、堵塞、货位 |
| 事件 | 状态/停机/报警事件（P1 已建停机） | PackML 状态、OEE 损失桶 | 任务生命周期、WCS 异常 |
| 任务 | `automation_task`（7 态，幂等键） | 工序执行、配方下发 | 搬运任务 |
| 层级 | `resource_group` | `work_center`（`production_line` 子类型） | `work_center`（`storage_zone` 子类型） |
| 协议 | 网关归一化 → REST 入库 | OPC UA / PackML | WCS REST / VDA 5050 / Sparkplug B |
| KPI | 设备可用率、MTTR/MTBF | OEE、节拍达成 | 吞吐、任务时效 |

设计原则：**共享「设备-信号-事件-任务-层级」五件事，差异只体现在 `kind` 与适配器策略**；不要为某个域新增第二套设备表或第二套停机表。

### C5 对 P2 立项口径的修订

| 原口径 | 修订后 |
|---|---|
| 「WMS 集成 / WCS 对接」 | 「**设备集成层（L3 共享）**」；WCS 与 PackML/OPC UA 是它的两个适配器 |
| 「仓储自动化设备」 | 「生产设备 + 仓储设备」，设备族用 `equipment_kind` 统一表达 |
| 「产线归约是 WMS 之外的额外需求」 | 产线归约与仓储区归约同属 `resource_group` 归约，一套逻辑 |
| `automation_task` 仅承载搬运 | 承载「设备可执行指令」通用语义，搬运只是其中一类 `task_type` |

### C6 顺带发现的既有不一致（需单独修，不在 P2 范围）

`resource.yaml` 的 `resource_kind` 枚举是 `person / machine / vehicle / tool / facility / site / external`，**没有 `equipment`**；但 `equipment.yaml L812` 的描述写「`resource_kind=equipment`」。二者不一致，按 `MD-G14` 的相容性约束推测实际应为 `machine`（或按 `asset_class` 映射）。

建议：只修描述文案为 `resource_kind=machine`（或写「按 asset_class 映射」），**不改数据、不改枚举**；并在 P2 的映射文档里把 asset_class → resource_kind 的对应关系写死，避免后续再出现第三种说法。

### C7 待确认

| # | 问题 | 建议 |
|---|---|---|
| R1 | P2 是否按「平台级设备集成层」立项（而非 WMS 子项） | 是；否则产线接入时会重复建设 |
| R2 | 生产适配器（PackML/OPC UA）是否与 WCS 适配器同一批交付 | 否；P2 只交付共享内核 + 契约，适配器按客户项目顺序接入 |
| R3 | `equipment_kind` 是否要覆盖生产设备（机器人、检测、包装） | 覆盖，先加 `ROBOT / INSPECTION / PACKAGING`，避免二次改枚举 |

**实现规格**：[设备集成层 P2（共享内核 + 接入契约）](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-integration-p2-2026-11-30.md)（迁移 v415）；前置 [设备运行时 P1](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-runtime-p1-2026-11-30.md)（迁移 v414）。

### C8 本节来源

- ISA-95 总览与 Level 3（MOM）职能范围：生产执行、维护、质量、库存移动。
- OPC UA ISA-95 信息模型：Work Center 类型包含 Production Line 与 Storage Zone。
- SAP EWM MFS 的定位与限制（内嵌 EWM、仅 Decentralized EWM、直连 PLC 交换 telegram）。
- Deloitte《Production integration within SAP EWM》：MFS 支撑产线供料。
- Oracle Manufacturing IoT 与 Maintenance 共用事件入口、WMS Cloud MHE 独立 REST。