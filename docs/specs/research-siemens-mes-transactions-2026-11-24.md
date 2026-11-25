# Siemens Opcenter Execution 事务对象、流程与关系研究

> v1.0 · 2026-11-24 · 性质：只读研究（不改 schema、不提交）
> 对象：Opcenter Execution Core / Discrete / Electronics / Process / Pharma（原 SIMATIC IT UA）
> 证据：Siemens 官方白皮书、产品页、Xcelerator 培训目录、2604 版本说明
> 置信度：〔高〕官方直述；〔中〕多处一致；〔低〕推断

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | Opcenter 的执行核心不是「工单」，而是 **Container（容器/SFC）沿 Workflow（路线）移动**；每次移动产生一条车间事务。 | 〔高〕培训目录：Products / Containers / Workflows / Shop Floor Transactions |
| 2 | 事务清单是固定的几类：**Move、Split、Merge、Hold/Release、Scrap、Rework、Component Issue、Adjust、Resource Setup、WIP Complete**。 | 〔高〕培训章节 + 2604 版本说明 |
| 3 | **拆分（Split）会生成新容器并触发 `Container Started` 消息**；存在**复合事务 WIP Complete**（一次完成多步）。 | 〔高〕Electronics 2604 |
| 4 | **返工不是自由流程**：按缺陷类型预先配置返工工艺，质量经理选缺陷后系统给出可选返工路线。 | 〔高〕Discrete 白皮书 §13 |
| 5 | **Genealogy/As-Built 是事务的副产物**，不是单独录入；物料移动时自动建立谱系。 | 〔高〕SIMATIC IT 产品页；〔中〕社区案例 |
| 6 | 过程行业用 **Master Batch Record + Recipe/Batch + 物料特性**，事务重心从「容器移动」转为「批次记录与偏差」。 | 〔高〕Process / Pharma 产品页 |

---

## 1. 对象分层

```
【定义层 Definition】
  Product（产品/工艺定义）── Workflow（路线）── Operation（工序）── Spec（BOM/物料）
       └── Resource Requirement（资源/技能/工装要求）
  容器类型 Container Type ── 产品 ── 标签/包装规则

【订单层 Order】
  Production Order / Work Order
       ├── 订单工序（Operation Activity）
       ├── 物料需求（Component Requirement）
       └── 资源/工装预留

【执行层 Execution】
  Container（SFC，可单件/批次/托盘；有父子树）
       ├── Move（工序间移动，核心事务）
       ├── Split / Merge
       ├── Hold / Release
       ├── Scrap / Rework
       ├── Component Issue / Return / Backflush
       ├── Resource Setup / Tool Setup
       ├── WIP Complete（复合事务）
       └── Genealogy（由上述事务自动累积）
  Nonconformance / Defect / CAPA
  Audit Trail / E-Signature
```

---

## 2. 车间事务清单

| 事务 | 作用 | 关键副作用 |
|---|---|---|
| **Move** | 容器从工序 A 移到工序 B（可同工序内步骤移动） | 更新工序完成量、资源工时、触发 backflush、写谱系 |
| **Split** | 一个容器拆成多个（按数量/序列号） | 生成新容器、`Container Started` 消息、继承谱系 |
| **Merge** | 多个容器合并 | 新容器、谱系合并 |
| **Hold / Release** | 隔离/放行 | 容器状态、禁止移动 |
| **Scrap** | 报废 | 数量扣减、缺陷码、谱系终止 |
| **Rework** | 返工 | 按缺陷选返工路线、新建返工工序/工单 |
| **Component Issue** | 投料/退料 | 库存事务、谱系增加组件 |
| **Adjust** | 数量调整 | 盘点差异、审计 |
| **Resource Setup** | 资源上机/参数确认 | 资源占用、工时开始 |
| **WIP Complete** | 复合完成 | 一次完成移动+入库+谱系关闭 |

〔中〕事务命名按产品家族统一口径归纳；不同行业版（Electronics/Semiconductor）会多出序列号与载具事务。

---

## 3. 主流程（离散）

```
订单下达 → 创建容器（按工单数量/序列号）
   → 工序 1：Resource Setup → Component Issue → 加工 → Move 到工序 2
   → 途中：Split（分批）/ Merge（合批）/ Hold（隔离）
   → 发现缺陷：Nonconformance → 选缺陷码
        ├─ 现场返修：Rework（按缺陷挂返工路线）→ 回到某工序
        ├─ 报废：Scrap（扣量 + 缺陷码）
        └─ 让步接收：Release with deviation
   → 末工序：WIP Complete → 完工入库
   → 全程：Genealogy 自动累积（容器树 + 组件批次/序列号）
```

关键点：
- **移动是唯一推进手段**，没有「直接改工序状态」。
- **容器是数量的载体**，工单工序的完成量是容器移动的投影。
- **返工路线由缺陷驱动**，不是任意跳转。
- **谱系由事务累积**，不单独维护。

---

## 4. 关系骨架

```
Product 1─N Workflow 1─N Operation 1─N Spec/Resource Requirement
Work Order 1─N Operation Activity 1─N Move Transaction
Work Order 1─N Container 1─N Container（父子）
Container 1─N Move Transaction
Move Transaction N─1 Operation Activity
Move Transaction 1─N Genealogy Record（消耗组件/产出）
Container N─N Nonconformance N─1 Defect Code
Nonconformance 1─N Rework Order（挂返工 Workflow）
```

---

## 5. 与本平台的映射

| Opcenter 对象/事务 | 本平台承载 | 判定 |
|---|---|---|
| Product / Workflow / Operation / Spec | `work_definition` / `work_definition_operation` / `work_definition_sequence` / `item_structure` | 已覆盖 |
| 资源/技能/工装要求 | `operation_resource_requirement` + `resource_capability` + `equipment` | 已覆盖 |
| Production Order | `work_order` | 已覆盖 |
| Operation Activity | `work_order_operation`（`qty_confirmed` 是投影，状态走 tasks） | 已覆盖 |
| **Container（SFC）** | `handling_unit`（单父树 + `root_hu_id` + `hu_type` + `status`） | **可复用，但语义需扩展** |
| Move | `task(task_kind='production_operation')` 确认 + `production_task`（P2） | 部分（缺「按容器移动」） |
| Split / Merge | HU 拆分/合并 + `hu_transaction` | 部分（缺谱系继承规则） |
| Hold / Release | `lock_code` / `inventory_lock` + HU 状态 | 部分（缺 WIP 隔离语义） |
| Scrap | `production_task.qty_scrapped` + `reason_code` + 库存事务 | 部分（`reason_code` 缺） |
| Rework | `work_order`（repair 类型）+ 缺陷→返工路线 | 缺失（无缺陷驱动路线） |
| Component Issue | `work_order_component` + `inventory_transaction` | 已覆盖 |
| Adjust | `inventory_count` + 差异事务 | 已覆盖 |
| Resource Setup | `resource_assignment` / `resource_availability` | 部分（无上机事务） |
| WIP Complete | 复合动作：任务确认 + 入库 + 谱系关闭 | 缺失（缺原子复合事务） |
| Genealogy / As-Built | `demand_trace_link` + HU 树 + 批次/序列号 | 部分（缺统一谱系查询） |
| Nonconformance | `inspection` + `case` + `task_exception` | 部分（缺缺陷码与返工联动） |

---

## 6. 关键差距与建议

| # | 差距 | 建议 | 期 |
|---|---|---|---|
| S1 | 没有 WIP 容器语义 | 复用 `handling_unit`：新增 `hu_type='wip'` 与状态（in_process / held / scrapped / completed）；**不建 `production_container`** | P2 |
| S2 | 移动事务缺少「容器→工序」事实 | 新增 `production_move`（container_hu_id、from/to operation、qty、task_id、scrapped_qty、reason_code、moved_at），`work_order_operation.qty_confirmed` 只做投影 | P2 |
| S3 | 拆分/合并无谱系继承 | HU split/merge 时强制写 `demand_trace_link`（父→子、子→父），禁止只改数量 | P2 |
| S4 | 隔离只有库存锁，无 WIP 锁 | 复用 `lock_code`，增加 scope=wip；HU 状态 `held` 与锁一致 | P2 |
| S5 | 返工无缺陷驱动路线 | `reason_code` 增加 `rework_route_id`（指向 `work_definition`）；返工建新 `work_order` 回链缺陷 | P3 |
| S6 | 无原子复合事务 | `WIP Complete` 落为服务级事务：移动 + 入库 + 谱系 + 状态，一次提交；失败全回滚 | P2 |
| S7 | 无统一谱系查询 | 建只读视图/服务，不建表；来源 = HU 树 + 批次/序列号 + 移动事务 | P2 |
| S8 | 上机/参数确认无事务 | 复用 `resource_assignment` + `process_instruction`；参数实测落 `measurement_record` | P3 |

**明确不做**：独立 SFC 表、独立 Workflow 表（已有 work_definition）、独立 Defect 表（用 `reason_code`）、CAPA 全流程（用 `case`）。

---

## 7. 单一事实

| 事实 | 权威 | 禁止 |
|---|---|---|
| 容器当前位置/状态 | `handling_unit`（+ 最近一条 `production_move`） | 工单工序上存容器位置 |
| 工序完成量 | `production_move` 汇总 | 直接编辑 `qty_confirmed` |
| 报废量 | `production_move.scrapped_qty` + `production_task` | 只改工单累计 |
| 谱系 | `demand_trace_link` + HU 树 + 批次/序列号 | 单独维护「谱系表」副本 |
| 缺陷定义 | `reason_code` | 各表自由文本 |
| 返工路线 | `reason_code → work_definition` | 返工工序写死在代码里 |
| 隔离 | `lock_code` / `inventory_lock` | HU 状态与锁各写各的 |

---

## 8. 待决

1. `handling_unit` 是否允许进入 WIP（`hu_type='wip'`）？还是 HU 严格限定物流载体？
2. `production_move` 是否 P2 就建，还是先用 `task_events` 承载到 P3？
3. Genealogy 用 `demand_trace_link` 还是新增专用边类型？
4. 返工路线挂 `reason_code` 还是挂 `inspection_characteristic`？

---

## 9. 参考

- Opcenter Execution Discrete 白皮书（返工流程按缺陷配置）
- Opcenter Execution Electronics 2604 版本说明（Split、Container Started、WIP Complete 复合事务）
- Siemens Xcelerator 培训目录（Products / Containers / Workflows / Shop Floor Transactions / Resource Transactions）
- SIMATIC IT / Opcenter Execution 产品页（as-built、genealogy、nonconformance、problem catalog、rework）
- Opcenter Execution Process / Pharma 产品页（Recipe/Batch、MBR、物料特性、质量计划）
