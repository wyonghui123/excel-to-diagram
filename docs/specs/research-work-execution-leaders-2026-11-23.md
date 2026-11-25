# 头部产品作业执行模型校准：生产 / 服务 / 包装 / 质检

> 目的：用头部产品的**执行事务**设计，校准我们作业层四个 🟡 缺口（生产报工、Pack、上门服务、检测采集）的实现口径。
> 已有研究不重复：SAP EWM 的 WT→WO→Queue 见 [SAP EWM 研究](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-ewm-2026-11-23.md)；仓内 task 对象见 [任务对象模型](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-task-object-model-2026-11-23.md)。
> 证据标注：〔官〕厂商官方文档；〔中〕合作伙伴/行业资料；SAP QM / 生产确认因检索通道受限，本文不写字段级断言，以〔待原文核〕标注。

---

## 0. 结论

**四个缺口的共同答案：执行是"事务/事件"，不是"累计字段"。**

| 缺口 | 头部做法 | 我们的口径 | 变化 |
|---|---|---|---|
| 生产报工 | 每次报工提交 Complete / Reject / Scrap 三个数量 + 原因 + 处置 | `production_task`（1:1 扩展） | 新增对象（P2） |
| Pack | 容器层级 + 包装规格/提案，工作站关闭容器后才可称重/清单 | HU 层级 + `packaging_profile` | 补字段/对象（P1/P2） |
| 上门服务 | 工单类型 + 事件类型模板自动带出服务任务/物料/特性 | `work_definition` 复用为服务模板 | 不建新对象 |
| 检测采集 | 检验计划 + 特性 + 规格 + 结果；事务可强制采集 | `inspection_plan + characteristic + measurement_record` | 补绑定规则（P2） |

---

## 1. 生产报工：Oracle Manufacturing

〔官〕Oracle 的工序报工不是"改一个累计字段"，而是**三种数量事务**：

- **Complete**：合格完成数量；
- **Reject**：拒收数量，进入待处置；
- **Scrap**：报废数量，必须选择报废原因；
- 拒收数量后续可处置为：`Scrap` / `Reverse to Ready`（回到待加工）/ `Complete`（判定可用）；
- 若工序绑定质量检验计划，**必须录入检验结果**才能自动完成或拒收。

**对我们的纠正**：`work_order_operation.qty_confirmed` 是累计投影，不能作为执行事实。每次报工必须可追溯（数量、原因、处置、资源、检验结果），否则工序累计无法重算。

**裁决**：建 `production_task`（`task` 的 1:1 扩展，P2）：

| 字段 | 说明 |
|---|---|
| `operation_id` | 指向 `work_order_operation` |
| `qty_good` / `qty_rejected` / `qty_scrapped` | 三量分开，不合并 |
| `scrap_reason_code` | 报废必填（引用原因码，不写自由文本） |
| `disposition` | scrap / rework / reverse_to_ready |
| `resource_id` | 设备/工位 |
| `inspection_id` | 若工序绑检验计划，回链检验单 |

`work_order_operation.qty_confirmed` 降级为**由任务聚合的投影**（读时或派生）。

---

## 2. Pack：D365 + SAP EWM

〔官〕D365 的包装不是"打包单"，而是**容器生命周期**：

- 工作容器在包装站创建或转换，保持 `open`，直到工人显式关闭；
- 关闭后才可称重、生成 manifest、贴标；
- 有 `packing profile` 控制容器关闭策略；
- 装箱页按"未装箱行"逐行装入容器。

〔中〕SAP EWM 通过 `packing instruction`（包装提案）+ unified package builder，按提案带出应装数量；拣货 HU 投到包装工作站后执行 repack。

**对我们的纠正**：

- Pack 的对象是 **HU 层级变化**，不是新的单据；
- 需要的不是 `pack_order`，而是 `packaging_profile`（可选：容器类型、最大件数/重量、关闭策略）；
- `wms_pack` 是处理类任务，**不产生位置移动**，因此不挂 `warehouse_task`。

**裁决**：P1 建 `wms_pack` 任务；P2 视需要加 `packaging_profile`；不建包装单。

---

## 3. 上门服务：D365 Field Service + Oracle Field Service

〔官〕D365：

- `work order type` 是大类（inspection / repair / maintenance）；
- `incident type` 是**模板**，加到工单后自动带出 `service tasks`、`products`、`services`、`characteristics`；
- `service task` 有任务类型、预计时长、行顺序，作为技师的检查清单。

〔官〕Oracle Field Service：

- `service request` → 生成 `activities` → 指派工程师 → 工程师接受/拒绝 → 执行回报；
- 备件通过 Service Logistics 订购、退回到库存点。

**对我们的纠正**：我们的 `service_request → work_order → work_order_operation` 与它们**同构**，缺的不是对象，而是两件事：

1. **模板**：D365 的 incident type ≈ 我们的 `work_definition`（工艺路线 + 步骤）。复用即可，**不建 incident_type 对象**。
2. **派工**：按工程师/日期/路线聚合 → `task_group(group_type=service_dispatch)`（P2）。

**裁决**：不建 `service_visit` 实体；多次上门 = 多张工单；`service_visit` 只作为 `task_kind`（P2）。

---

## 4. 检测采集：Oracle Quality

〔官〕Oracle Quality 的结构：

- `collection plan` ≈ 检验计划，定义要采集的元素；
- 元素覆盖：缺陷类型、症状、原因、措施、关键测量值、环境特性，以及物料/批次/序列/工序/供应商等参考；
- 可为元素设目标值与上下限（规格）；
- 来料检验计划必须包含：检验结果、数量、单位、事务日期；
- 不合格走 `nonconformance`（含主计划模板）。

**对我们的纠正**：`inspection_plan + inspection_characteristic + measurement_record` 已经是同构模型，**不需要新对象**。缺的是：

1. 事务触发的**强制采集绑定**（收货/报工/发运时必须录结果）；
2. 不合格的处置闭环（现有 `inspection_line` 是否覆盖 nonconformance，需在质检深化时确认）。

**裁决**：P2 只补绑定规则，不建新对象。

---

## 5. 执行模型横向对照

| 产品 | 执行单元 | 分组 | 结果落点 | 数量事实 |
|---|---|---|---|---|
| SAP EWM | WT | WO（含队列/资源） | Quant / HU | WT 数量 |
| D365 SCM | work line（Pick/Put） | work header | 容器 / 装运 | work line 数量 |
| Oracle WMS | task | task group | LPN | task 数量 |
| Oracle Manufacturing | operation transaction | work order | 完成/拒收/报废 | 事务数量 |
| Oracle Field Service | activity | dispatch / crew | 活动完成 + 备件 | 工时/备件 |
| D365 Field Service | service task | work order / booking | 特性 + 产品 | 服务任务 |
| Oracle Quality | collection plan result | inspection lot / plan | results / nonconformance | 测量值 |

**共同点**：执行单元永远带"数量 + 来源 + 结果"；分组永远只是派工/聚合；结果永远落在被作用的对象上。

---

## 6. 增量建议（R28–R35）

| 编号 | 建议 | 期 |
|---|---|---|
| R28 | 建 `production_task`（三量 + 原因 + 处置 + 资源 + 检验回链） | P2 |
| R29 | Pack 只做 HU 层级 + 可选 `packaging_profile`；不建包装单 | P1/P2 |
| R30 | 服务模板复用 `work_definition`，不建 incident_type | P2 |
| R31 | 上门派工用 `task_group(service_dispatch)`，不建 service_visit 实体 | P2 |
| R32 | 收货/报工/发运的强制检验采集绑定 | P2 |
| R33 | 禁止"只加累计字段"的执行设计；每次执行必须有事件/明细 | 立即 |
| R34 | 报废原因用受控原因码，不用自由文本 | P2 |
| R35 | 不跟进排程（APS）、劳动力管理、路径优化 | — |

---

## 7. 明确不跟进

- WIP 独立实体（继续线边位入账）；
- Quant（余额 + HU 已足够）；
- 独立包装单 / 独立验收单 / 独立上门单；
- incident type 主数据（用 `work_definition` 替代）；
- 劳动力管理与排班。

---

## 8. 证据质量

- 〔官〕Oracle Manufacturing / Oracle Quality / Oracle Field Service / D365 Field Service / D365 packing 均有官方文档支撑。
- SAP QM 与生产确认的字段级细节**未取得原文**（检索通道多次空结果），本文只引用 SAP EWM 包装提案的行业资料，其余不写断言。
- 所有"我们的字段"均以仓库当前 schema 为准，未核实的不写。
