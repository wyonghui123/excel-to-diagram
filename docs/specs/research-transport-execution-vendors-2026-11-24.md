# 运输执行（月台/场院/装卸）头部产品研究：D365 / Manhattan / Blue Yonder / Körber

> 版本 v1.0 · 2026-11-24 · 性质：只读研究（不动 schema、不改代码）
> 范围：**自营物流**（自有运力 + 外协承运商，不对第三方经营运输服务）下的装卸、月台、趟次、交接。
> 上游：
> [WMS 作业对象模型](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-task-object-model-2026-11-23.md) ·
> [其他厂商（库位/策略）](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-other-vendors-2026-11-23.md) ·
> [Oracle OTM](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-tms-2026-11-24.md) ·
> [SAP TM](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-tm-2026-11-24.md)
> 修正：本文推翻 [其他厂商研究 L144](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-other-vendors-2026-11-23.md#L144) 的「Dock appointment 不做」；该结论在自营物流场景下不成立。
> 置信度：〔高〕官方文档直述；〔中〕官方产品页/案例；〔低〕推断。

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | **四家头部一致：装卸车不是仓内任务（warehouse task），而是月台/场院活动。** D365 的 work order type 只有收货/上架/拣货/补货，没有 load/unload；Manhattan、Blue Yonder 把装卸放在 Yard/Dock 层，WMS 任务只负责「月台→库位」或「库位→月台」。 | 〔高〕[1][2]；〔中〕[3][4][5] |
| 2 | **月台预约是独立层，不在 WMS 任务引擎里。** D365 放在 Transportation management（Appointment rules + Load）；Manhattan 放在 Active Yard Management；Blue Yonder 放在 Network Appointment Scheduling + YMS。 | 〔高〕[1][2]；〔中〕[3][4] |
| 3 | **承运商/车牌/封条/司机挂在 Load / Appointment / Yard 对象上**，不挂在仓内任务上。D365 的预约含司机签到/签退；Manhattan 在门岗签到后指引到月台或场院位。 | 〔高〕[1][2]；〔中〕[3] |
| 4 | **多停靠运输在 TMS 侧**：D365 用 Route plan（stop = hub）+ Load planning workbench，选承运商/服务/费率；WMS 不建 stop。 | 〔高〕[6] |
| 5 | **场院拖车移动（yard jockey）是独立任务层**（Manhattan），对象是拖车/场院位，不是库位。自营物流若不建场院，这一层可整体不做。 | 〔中〕[3] |
| 6 | **对我们的直接结论**：应**撤回 `wms_load` / `wms_unload` 作为 `task_kind`**，改为「月台装卸活动」对象（`transport_handover`）；仓内任务保持 `wms_stage`（库位→月台）与 `wms_putaway`（月台→库位）。 | 推断，基于 1–4 |

---

## 1. D365 Supply Chain（Microsoft）

### 1.1 装卸不是仓储工作类型

官方 work order type / work policy 列表只有：收货（PO / 转移单 / 退货 / 装载行收货）、上架、拣货、补货、盘点、质检等，**没有「装车 / 卸车」工作类型**。〔高〕[2]

入库流程是「登记到达 → 过账收货 → 生成上架工作」；出库流程是「波次 → 拣货 → 装车/确认发运」。装卸处在**收货/发运动作**上，不在 working 里。

### 1.2 月台预约在 Transportation management

- 页面路径：`Transport management > Setup > Appointment scheduling > Appointment rules`；预约同时支持 **inbound load / outbound load**。〔高〕[1]
- Appointment rule 代表「physical loading or unloading dock」，可配置每个仓的门数、是否接收 inbound/outbound。
- 支持 **driver check-in / check-out**（含移动端）。〔高〕[1]
- Load 是运输侧对象，预约挂在 Load 上，不是挂在仓内任务上。

### 1.3 多停靠与配载

- Route plan：stop 定义为 hub（供应商/仓/客户/换载点），逐段指定承运商与 spot rate。〔高〕[6]
- Outbound load planning workbench：由销售/转移/装运行构建 Load，再 rating & routing 选承运商与服务。

---

## 2. Manhattan Active（WMS + Yard）

- **Active Yard Management 是独立产品层**，把仓与运输网络统一：拖车「blind 到达或按预约到达」，在门岗签到，系统指引到 **yard slot 或 dock door** 进行取货/卸货。〔中〕[3]
- 明确存在 **yard-jockey task**：在场地内移动拖车（到入库门、空车区等），对象是拖车与场院位，不是库位。〔中〕[3]
- 支持 **InterYard Appointment**（主仓与副仓之间）。〔中〕[3]
- 仓内仍是 wave → task → assignment；Labor 模块按任务类型/区域调人（已见 [作业对象模型 L117-121](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-task-object-model-2026-11-23.md#L113-L121)）。

**含义**：装卸 = 月台活动；拖车移动 = 场院任务；两者都不写库存账。

---

## 3. Blue Yonder

- **Network Appointment Scheduling**：承运商/供应商自助预约取送货时段，自动排月台，使人力与门容量对齐到货时间。〔中〕[4]
- **Yard Management (YMS)**：门岗自动化（摄像头识别拖车）、月台排程（dock scheduling）、实时场院可视；官方措辞把「设备、月台门、工作人员」统一管理。〔中〕[5]
- 月台预约结果会**约束门与任务执行**（appointment outcomes enforced by door and task execution）。〔低-中〕[7]

**含义**：预约是跨企业协同层；WMS 接受窗口约束，但不拥有预约对象。

---

## 4. Körber（含 SAP Yard Logistics）

- Körber 的 **Dock & Yard Management**（SAP Yard Logistics 增强）：门、停车位、资源排程；时间窗预约；目标写的是「**确保卡车到正确门时订单已可装**」。〔中〕[8][9]
- K.Motion 套件含集成式 **Dock- and Slot-Management** 与进场控制，支持多场院、多租户。〔中〕[10]
- 案例（Hermes）：场院系统把卡车引导到正确的门/月台。〔中〕[9]

**含义**：「订单可装（ready to load）」是运输层与仓储层的交接判据，不是仓内任务状态。

---

## 5. 横向对照

| 议题 | D365 | Manhattan | Blue Yonder | Körber | 我们应采用 |
|---|---|---|---|---|---|
| 装卸是否 WMS 任务 | 否 | 否（月台活动） | 否（月台活动） | 否（月台活动） | **撤回 wms_load/unload** |
| 月台预约归属 | Transportation | Yard | Network Appointment + YMS | Dock & Yard | P2 `transport_appointment` |
| 车牌/封条/司机 | Load + Appointment（司机签到） | 门岗签到 + 拖车 | 门岗 + 拖车识别 | 门/时段 | `transport_handover` |
| 多停靠 | Route plan（hub） | 运输层 | 运输层 | 运输层 | `task_group(transport_trip)` 仅自有 |
| 拖车场内移动 | 无（不建模） | Yard-jockey task | YMS | Yard | **不做**（不建场院） |
| 库存过账点 | 过账收货 / 确认发运 | 收货 / 发运 | 收货 / 发运 | 收货 / 发运 | 单据动作，不在装卸 |

---

## 6. 对我们实现方案的修正

### 6.1 撤回 `wms_load` / `wms_unload`

原方案（`task_kind` 增 `wms_unload`、P2 启用 `wms_load`）与四家头部相反。正确分层：

```
L1 运输单据     shipment / delivery / transfer_order
L2 月台活动     transport_handover（load / unload，含车牌/封条/司机/门/实际起止）
L3 仓内任务     wms_stage（库位→月台暂存） / wms_putaway（月台暂存→库位）
L4 库存事实     inventory_transaction / hu_transaction（由收货/发运动作触发）
```

- 装卸**不产生仓内任务**，也不写库存账。
- `task_kind` 保持原枚举（移动/处理/校验/采集），删除 P2 的 `wms_load`。
- `transport_handover` 从「P2 交接事实」升级为「月台活动」，P1/P2 均可建表。

### 6.2 `transport_handover` 字段调整

在上一版基础上补：`actual_start_at`、`actual_end_at`、`doc_ref_type/doc_ref_id`（shipment / delivery / transfer_order），并保留 `dock_resource_id`、`vehicle/trailer/driver`、`seal_no`、`plate_no`、`signature_ref`。

### 6.3 `stock_mode` 调整

去掉 load/unload 行（它们已不是任务）；其余映射不变。装卸的库存后果统一由**单据动作**承担，符合 D365「过账收货/确认发运」与 SAP「Goods Movement」。

### 6.4 保留项

- `task_group(transport_trip)`：自有运力多停靠趟次，仍用 `group_seq` 排序；不建 stop。
- `resource(vehicle/person+driver)`：车辆/司机复用资源模型。
- `transport_appointment`（P2）：月台门 + 时段，引用 `resource(dock_door)`。
- 边界：不建场院、不做 yard-jockey、不做 HOS/工资。

---

## 7. 待裁定

1. `transport_handover` 是否同时承担「内部装车」与「外协装车」？建议是，用 `carrier_party_id` 是否为空区分。
2. 是否保留一个 `wms_load` 仅用于「自有运力装车」？建议否，避免与 handover 双写。
3. 月台暂存位用 `location` 还是 `work_area(staging)`+虚拟位？建议前者，减少新概念。

---

## Sources

- [1] [Microsoft Learn – Set up an appointment for a load](https://learn.microsoft.com/en-us/dynamics365/supply-chain/transportation/tasks/set-up-appointment-load)
- [2] [Microsoft Learn – Warehouse work policies (work order types)](https://learn.microsoft.com/en-au/dynamics365/supply-chain/warehousing/warehouse-work-policies)
- [3] [Manhattan – Active Yard Management capability brief](https://www.manh.com/siteassets/content-with-media-row/yard-management_capability-brief-v7.pdf)；[MHI – Manhattan Active Warehouse Management](https://og.mhi.org/media/members/13920/133002219707144096.pdf)
- [4] [Blue Yonder – What is Network Appointment Scheduling](https://info.blueyonder.com/transportation-management/what-is-blue-yonder-network-appointment-scheduling)
- [5] [Blue Yonder – Yard Management System](https://blueyonder.com/solutions/warehouse-management/yard-management)
- [6] [Microsoft Learn – Plan freight transportation routes with multiple stops](https://learn.microsoft.com/en-us/dynamics365/supply-chain/transportation/plan-freight-transportation-routes-multiple-stops)
- [7] [Blue Yonder – WMS overview（appointment 与 task 联动）](https://blueyonder.com/solutions/warehouse-management)
- [8] [Körber – SAP Yard Logistics](https://www.koerber.com/en/solutions/software-and-ai/sap-supply-chain-logistics/sap-yard-logistics)
- [9] [Körber – Dock & Yard Management add-on](https://koerber-supplychain.com/supply-chain-solutions/sap-consultant/sap-add-ons/)
- [10] [K.Motion Logistics Suite（Dock- and Slot-Management）](https://p7f.vogel.de/companies/63/b6/63b6908e7e0b6/k-motion-logistics-suite-brosch--re-mailversand.pdf)
