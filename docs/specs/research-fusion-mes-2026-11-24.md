# Oracle Fusion Cloud Manufacturing（MES）研究：主数据、事务对象与流程

> v1.0 · 2026-11-24 · 性质：只读研究（不改 schema、不提交）
> 对象：Oracle Fusion Cloud Manufacturing 26C（含 Work Definition / Work Execution 两个工作区）
> 证据：Oracle 官方 `faumf` / `faips` 文档、26A SCM Spotlight、Using Manufacturing PDF
> 置信度：〔高〕官方直述；〔中〕多处一致；〔低〕推断

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | Oracle 没有独立「MES 产品」，MES 能力内嵌在 **Fusion Cloud Manufacturing**，分 **Work Definition（定义）** 与 **Work Execution（执行）** 两个工作区。 | 〔高〕Using Manufacturing |
| 2 | 执行核心是 **工单工序事务（Operation Transaction）**，不是容器移动：`Complete / Reject / Scrap` 三种主事务 + 物料事务 + 资源事务。 | 〔高〕How You Report Operation Transactions |
| 3 | **拒绝（Reject）不是终态**：先进入待处置，判定可接受则 Complete，不可接受则 Scrap。 | 〔高〕同上 |
| 4 | 工单状态是 **Unreleased → Released → Completed（末工序完成自动）→ Closed**，另有 On Hold / Canceled。 | 〔高〕Manage a Work Order Header |
| 5 | 派工靠 **Dispatch List**：按 **工作中心 + 班次** 排序列出工序，操作工在同一页报完成/报废/拒绝/物料/资源。 | 〔高〕Overview / Using Manufacturing |
| 6 | 与 Siemens 的根本差异：**Oracle 以「工单工序事务」为中心，Siemens 以「Container 移动」为中心**。我们的 task 模型天然更接近 Oracle。 | 〔高〕两家文档对照 |

---

## 1. 产品边界

| 维度 | Oracle 口径 |
|---|---|
| 覆盖 | 离散 + 流程 + 混合模式同厂；标准产品自制；配置产品按库存/按订单；合同制造；工序外协 |
| 不覆盖 | 不做独立 SFC/容器主对象；场院/月台归 Transportation；设备维护归 Maintenance |
| 工作区 | Work Definition（工厂/工艺主数据）、Work Execution（工单执行与派工） |
| 智能能力 | Smart Operations：设备数字孪生、按设备信号自动完成工序、自动上报异常 |

---

## 2. 主数据（Work Definition 侧）

| 对象 | 官方要点 | 关系 |
|---|---|---|
| **Plant** | 工厂参数 + 制造日历 | 1:N Work Area |
| **Work Area** | 工厂内的区域 | 1:N Work Center |
| **Work Center** | 部门/产线；由生产资源组成；维护产能与可用性 | 1:N Resource |
| **Production Resource** | 设备或人工资源、资源实例、费率；可定义自动化设备（机器人/工业设备） | N:1 Work Center |
| **Standard Operation** | 标准工序库，含资源与用量，可加入工作定义与工单 | 可复用 |
| **Work Definition** | 离散/流程工艺；图形化编辑；工序、顺序、组件、产出（联产品/副产品）；版本与工程变更 | 1:N Operation |
| **Work Definition Operation** | 工序、工作中心、资源要求、组件要求、产出、可选外协 | 1:N Requirement |
| **Alternate / Substitute** | 替代物料、替代资源 | 执行期可替换 |

要点：
- **工作中心是资源容器**（产能/可用性挂在这里），不是独立业务单据。
- 工艺定义支持**版本/工程变更**，并与物料结构变更联动。
- 支持**电子签名与电子记录**（工作定义与标准工序）。

---

## 3. 事务对象（Work Execution 侧）

### 3.1 工单类型

| 类型 | 用途 |
|---|---|
| Standard | 由工作定义生成的标准生产 |
| Nonstandard | 无工作定义的临时生产（试制） |
| Rework | 返修/返工 |
| Transform | 改变物料形态/属性 |

### 3.2 事务清单

| 事务 | 对象 | 关键副作用 |
|---|---|---|
| **Operation Transaction** | 工单工序 | 完成/拒绝/报废；更新工序完成量；默认带出物料与资源需求 |
| ├ Complete | 工序 | 完成数量；末工序完成自动置工单 Completed |
| ├ Reject | 工序 | 进入待处置；需评审 |
| └ Scrap | 工序 | 报废数量；按工序累计成本计价 |
| **Material Transaction** | 工单组件 | `Issue` / `Return`；可按实际用量调整；支持批次/序列号 |
| **Resource Transaction** | 工单工序资源 | 人工/设备工时与用量 |
| **Completion** | 工单 | 完工入库；支持联产品/副产品分别完成 |
| **Outside Processing** | 外协工序 | 自动生成采购单据与发运行；跟踪供需变化 |
| **Production Exception** | 工单/工序 | 异常处置，关闭需电子签名 |
| **Resequence** | 工序 | 仅允许标记为可重排的工序 |
| **Start / Stop** | 工序 | 记录开始/停止并计算运行时长 |

### 3.3 派工（Dispatch List）

- 按 **工作中心 + 班次** 排序工序；
- 同页完成：完成/报废/拒绝、物料用量、资源用量；
- 支持开始/停止与运行时长；
- 可选批次/序列号；
- 支持从 WMS 拣料/移库请求，或直接发料；
- 支持多工位同时签到（26A）。

---

## 4. 主流程

```
工作定义（版本）→ 工单（Unreleased）
  → Released（快照工序/组件/资源）
  → 派工到工作中心 + 班次
  → 工序开始（Start）
      ├─ 物料 Issue（或 WMS 拣料/移库）
      ├─ 资源 Transaction（人工/设备工时）
      ├─ 完成 Complete
      ├─ 拒绝 Reject → 评审 → Complete（可接受）或 Scrap（不可接受）
      └─ 外协工序 → 采购/发运 → 回厂继续
  → 末工序完成 → 工单 Completed（自动）
  → 完工入库（含联产品/副产品）
  → Closed
异常：Production Exception（电子签名关闭）
```

关键点：
- **工序完成量是事务合计**，不是手工字段。
- **拒绝必须走处置**，不能直接消失。
- **外协是工序属性**，不是另一类工单。
- 成本按工序累计，报废在工序点计价。

---

## 5. 关系骨架

```
Plant 1─N Work Area 1─N Work Center 1─N Resource
Work Definition 1─N Operation 1─N (Resource Req / Component Req / Output)
Work Order 1─N Work Order Operation 1─N Operation Transaction
Work Order Operation 1─N Material Transaction（按组件）
Work Order Operation 1─N Resource Transaction
Work Order Operation 1─N Production Exception
Work Order 1─N Completion（联产品/副产品）
Work Order N─N Serial Number（序列化制造）
```

---

## 6. 与本平台映射

| Oracle | 本平台 | 判定 |
|---|---|---|
| Plant / Work Area | `org` + `location` | 部分（层级需确认） |
| Work Center | `resource_group`（单父树 + org + location） | 已覆盖 |
| Production Resource | `resource` + `resource_rate` + `resource_capability` | 已覆盖 |
| Standard Operation | `work_definition`（无物料的标准工序） | 部分（缺「标准工序库」标识） |
| Work Definition / Operation | `work_definition` / `work_definition_operation` / `_sequence` / `_item_requirement` / `_output` | 已覆盖 |
| Work Order（4 类） | `work_order`（production / vas / service / repair / install / maintenance） | 部分（缺 nonstandard / transform 语义） |
| Work Order Operation | `work_order_operation`（`qty_confirmed` 为投影） | 已覆盖 |
| Dispatch List | `task_group(group_type='production_dispatch')` + `work_area` + `shift` | 已覆盖（spec 已定义） |
| Start / Stop / 工时 | `task.started_at/finished_at` + `task_worklog` | 已覆盖 |
| Operation Transaction | `production_task`（P2）：qty_good / qty_rejected / qty_scrapped / disposition | P2 待建 |
| Reject 待处置 | `production_task.disposition = rework / scrap` | 部分（缺 pending 态） |
| Material Issue/Return | `work_order_component` + `inventory_transaction` | 已覆盖 |
| Resource Transaction | `resource_assignment` + `task_worklog` | 部分（缺工时事务化） |
| Completion（联产品/副产品） | `work_definition_operation_output` + 库存事务 | 部分（缺分别入库） |
| Outside Processing | 无 | **缺失** |
| Production Exception | `task_exception` + `case` + `reason_code` | 部分（缺电子签名） |
| Serialization | `serial_number` | 部分（缺工单-序列号关联） |
| Smart Operations | 无 | 明确不做（P3） |

---

## 7. Oracle vs Siemens（关键差异）

| 维度 | Oracle Fusion | Siemens Opcenter |
|---|---|---|
| 执行核心 | 工单工序事务 | Container（SFC）移动 |
| 数量载体 | 工单工序 | 容器 |
| 推进方式 | Complete/Reject/Scrap | Move / Split / Merge |
| 拆批合批 | 工单/批次层面 | 容器显式 Split/Merge |
| 派工 | 工作中心 + 班次 Dispatch List | 资源/工作流 |
| 谱系 | 序列化 + 批次事务 | Genealogy 自动累积 |
| 适配我们的程度 | **高**（task + production_task 同构） | 中（需引入容器移动） |

**建议**：以 Oracle 为基准，不引入 Container/SFC 作为核心；HU 只在需要物理搬运/追溯时使用。

---

## 8. 差距与建议

| # | 差距 | 建议 | 期 |
|---|---|---|---|
| F1 | 工单缺 nonstandard / transform | 扩 `work_order.type` 枚举；返工复用 repair/rework | P1（文档） |
| F2 | 拒绝数量无「待处置」态 | `production_task.disposition` 增 `pending_review`；处置后才可 scrap/rework | P2 |
| F3 | 资源用量未事务化 | 复用 `task_worklog` 作为工时事实，`resource_assignment` 只做占用 | P2 |
| F4 | 联产品/副产品分别入库 | `work_definition_operation_output` 增 `output_type`（main/co/by），完成时按行入库 | P2 |
| F5 | 外协工序缺失 | 先定边界：P3 做「工序外协 = 采购单 + 发运」，不在 P1/P2 建对象 | P3 |
| F6 | 异常关闭无电子签名 | 复用审计/审批，异常关闭强制签名记录 | P2 |
| F7 | 工单-序列号无关联 | 建 `work_order_serial` 或复用任务行；序列化制造才启用 | P2 |
| F8 | 标准工序库无标识 | `work_definition` 增 `is_standard_operation`，item_id 可空 | P1 |

**明确不做**：独立 MES 产品边界、Smart Operations 数字孪生、设备自动完成、项目制造、外协全链（P3 前）。

---

## 9. 单一事实

| 事实 | 权威 | 禁止 |
|---|---|---|
| 工艺主数据 | `work_definition`（含 revision） | 工单反向修改定义 |
| 执行用工序/组件 | 工单快照（release 时固化） | 执行中随定义漂移 |
| 工序完成量 | `production_task` 事务合计 | 直接编辑 `qty_confirmed` |
| 物料消耗 | `inventory_transaction` | 只改组件累计 |
| 资源工时 | `task_worklog` | 工序上另存工时 |
| 报废/拒绝 | `production_task` + `reason_code` | 备注代替 |
| 派工队列 | `task_group(production_dispatch)` | 另建派工表 |
| 异常 | `task_exception` / `case` | 工单备注 |

---

## 10. 待决

1. `work_order` 是否区分 nonstandard / transform，还是用 `work_order.type + 空 work_definition` 表达？
2. 工单 release 时是否强制快照工序与组件（建议强制）？
3. 外协工序是否进 P3，还是本期只留边界声明？
4. 序列化制造是否在 P2 启用？

---

## 11. 参考

- Oracle Fusion Cloud Manufacturing 26C — Overview of Oracle Manufacturing
- Oracle Fusion Cloud Manufacturing 26C — How You Report Operation Transactions
- Oracle Fusion Cloud Manufacturing 26C — Report an Operation Transaction（Discrete / Process）
- Oracle Fusion Cloud Manufacturing 26C — Report a Material Transaction
- Oracle Fusion Cloud Manufacturing 26C — How You Manage a Work Order Header
- Oracle Fusion Cloud SCM — Using Manufacturing 25D / 24C
- Oracle SCM 26A Spotlight（多工位签到）
