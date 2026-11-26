# 作业层任务看板（task-board）细化方案

> 依据：任务册 A15「**待补**：任务看板需独立前端页（`task.yaml` `skip_generic_api: true`，通用列表不可用）」。
> 状态：细化方案（仅文档），不写码。
> 关联：TS-9 确认载荷契约（[spec-wms-confirm-payload-contract-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-confirm-payload-contract-2026-11-26.md)）、SOT-E13/E17（进度读时聚合）。

---

## 0. 定位与边界

| 项 | 现状 |
|---|---|
| 通用任务 UI | `src/views/TaskCenter/`（`TaskCenter.vue` 收件箱/监控/调度 + `TaskDetailDrawer.vue`）已存在，面向 `task.type`（story/approval/automation/notification），**无 `task_kind` 维度、无物理事实** |
| 后端列表 | `/api/v1/tasks`（`task_monitor_service`）筛选参数：`status/type/app_id/executor_type/doc_ref_type/doc_ref_id`，**无 `task_kind`、不联查 `warehouse_task`** |
| 任务详情/动作 | `/tasks/<id>`、`/claim`、`/actions`、`/complete`、`/cancel`、`/hold`、`/resume`、`/withdraw` 已具备 |
| 作业确认 | `WorkExecutionService.confirm_task`（移动类）/ 各 kind `result_profile` 分发（非移动类）已落地，**但无前端入口** |

**边界**：`task-board` 是**作业层专属只读聚合视图**，只承载 `task_kind` 非空的任务；**不改通用 `/tasks` 语义、不改 `TaskCenter`**。通用审批/自动化任务继续走 TaskCenter。

---

## 1. 后端缺口（2 处，读时聚合，不落列）

### 1.1 新建 `task_board_api.py`（专用读时视图，方案 B 采纳）

**决策**：新建 `/api/v1/task-board`，**不改**通用 `/tasks`（避免污染通用监控语义）。理由：作业看板是读时聚合视图（SOT-E13「任务实际量=事务合计」、SOT-E17「作业区=派工区」、进度读时算），聚合口径与通用监控不同。

**端点** `GET /api/v1/task-board`：

| 参数 | 说明 |
|---|---|
| `task_kind` | 单值（Tab 切换）；缺省 = 移动类默认 Tab |
| `status` | 任务状态（复用 task 11 态） |
| `work_area_id` | 作业区（派工区） |
| `wave_id` | 波次 |
| `group_id` | 派工包 |
| `item_id` | 物料 |
| `page/page_size` | 分页 |

**返回行**（聚合 `task LEFT JOIN warehouse_task` + 库位/物料/HU 显示字段，一次性联查，不 N+1）：

```jsonc
{
  "task_id": "...", "code": "T-1234", "title": "...",
  "task_kind": "wms_pick", "status": "claimed",
  // 物理事实 = warehouse_task 选择快照（W-06）：计划值、只读、不参与对账
  "from_location_code": "A-01-01", "to_location_code": "STAGE-01",
  "item_code": "SKU001", "item_name": "...", "qty_planned": 10, "uom": "EA",
  "hu_no": "HU001", "batch_no": "B2026...", "stock_status": "unrestricted",
  // 溯源（只读投影，权威在各自主数据/波次/派工包）
  "wave_no": "W2026...", "group_no": "G...", "work_area_name": "...",
  "executor_assignee": "...", "due_at": "...", "updated_at": "..."
}
```

**可见性**：复用 `task_monitor_service` 的行级可见性口径（管理员全量；非管理员仅作业区/派工包/可见单据范围），**管理员不是可见性后门**。

### 1.2 动作复用（不新增）

认领/开始/完成/取消/挂起/恢复/撤回 → 复用 `task_inbox_api` 现有端点；作业确认/异常 → 走 `WorkExecutionService.confirm_task` / `escalate_exception`（已有后端，仅缺前端入口）。

---

## 2. 页面结构（前端）

### 2.1 路由与文件

- 新建 `src/views/TaskBoard/TaskBoard.vue` + `TaskBoardRow.vue`（可选）+ `TaskBoardDetailDrawer.vue`。
- 路由 `/task-board`；菜单挂 `warehouse-execution` 分组（见 §4）。

### 2.2 布局

```
[task_kind Tab 组：wms_pick | wms_putaway | wms_move | wms_replenish | wms_stage | ... | 非移动类]
[筛选：状态 ▾ | 作业区 ▾ | 波次 ▾ | 物料 ▾]                    [分页]
[列表：任务号 | 源位→目标位 | 物料 | 数量 | HU/批次 | 状态 | 波次/派工包 | 到期 | 更新时间]
点击行 → TaskBoardDetailDrawer（task 动作区 + warehouse_task 物理事实面板 + 确认/异常按钮）
```

### 2.3 Tab 分组规则

- Tab 来源：`task_kind_profile` 中 `enabled=true` 的行，按 `kind` 分组；移动类（有 `warehouse_task`）在前，非移动类在后。
- 每个 Tab 角标 = 该 kind 待办数（`idx_tasks_kind_status (task_kind, status)` 已建，直接命中）。
- 无 profile 行（`task_kind` 空）不进入 task-board（边界，见 §0）。

### 2.4 列表列（移动类 vs 非移动类）

| 列 | 移动类 | 非移动类 |
|---|---|---|
| 计划源位→目标位（快照） | ✅ `from_location_code → to_location_code` | —（无 WT） |
| 物料/计划数量/UOM（快照） | ✅ | 部分（`wms_count`/`wms_inspection` 有物料，`wms_pack`/`acceptance` 无） |
| HU/批次（快照） | ✅ | — |
| 波次/派工包 | ✅ | 部分（`wms_count` 可入组） |
| 结果类型 | — | 各 kind `result_profile`（count_variance / inspection / pack ...） |

**列按 `result_profile` 动态显隐**（移动类 = 物理事实列；非移动类 = 结果列），由 `task_kind_profile` 驱动，**不硬编码 if kind**。

### 2.5 详情抽屉

- **task 动作区**：复用 `TaskDetailDrawer` 的认领/开始/完成/取消/挂起 + 活动流（`fetchTaskDetail/fetchTaskActions/fetchTaskEvents`）。
- **物理事实面板**（仅移动类）：`from/to_location`、`item/qty/uom`、`hu/batch/stock_status`（**选择快照 W-06，只读，标注「计划」**）、`wave_id/reservation_id` 溯源。**当前余额 / 已确认量不从此面板读**：已确认量 = 读时聚合 `inventory_transaction` 合计（SOT-E13），当前库存 = `inventory_balance` 投影（SOT-E5），二者在详情按需独立取，不落 `warehouse_task`。
- **确认/异常按钮**：移动类「确认」→ `confirm_task`（走 TS-9 载荷契约）；异常 → `escalate_exception`。非移动类按 `result_profile` 渲染对应结果表单（盘点差异 / 检验结论 / 打包 / VAS ...）。

---

## 3. 数据契约（前端 ↔ 后端）

| 服务函数 | 端点 | 说明 |
|---|---|---|
| `fetchTaskBoard({ taskKind, status, workAreaId, waveId, groupId, itemId, page })` | `GET /task-board` | 新增 |
| `fetchTaskDetail / fetchTaskActions / fetchTaskEvents` | 复用 `taskService.js` | 不变 |
| `claimTask / ... / complete` | 复用 `taskService.js` | 不变 |
| `confirmTask(payload)` / `escalateException(payload)` | 新增 service 函数 | 走 work_execution 端点（TS-9 契约） |

前端新增 `src/services/taskBoardService.js`（或并入 `taskService.js`），纯函数归 `src/constants/taskStatus.js` / `taskKind` 常量。

---

## 4. 权限与菜单（A15 待补收口）

| 项 | 动作 |
|---|---|
| 菜单 | `init_menu_permissions` 在 `warehouse-execution` 分组下加 `task-board` 子菜单，`required_permissions = ['task:read']` |
| Tab 可见性 | `task_kind_profile.enabled` 过滤（0 行 kind 不渲染 Tab） |
| 动作可见性 | 复用 `task:claim/complete/...` + 各 kind 确认权限码（`warehouse_task:confirm` 等，由 `task_kind_profile` 映射） |
| 行级可见性 | 复用 task 行级可见性（非管理员仅可见单据/作业区范围） |

---

## 5. 移动端 / RF（P3 登记，本阶段不实现）

扫码确认 UI（按 TS-9 契约的扫码顺序、必扫项、离线队列）→ P3，复用 `confirmTask` 契约；打印/标签/事件推送同 TS-9 登记为 P3。

---

## 6. 验收清单（实现时）

| # | 验收 |
|---|---|
| 1 | `/task-board` 支持 `task_kind/status/work_area_id/wave_id/group_id/item_id` 筛选，返回聚合行（含库位/物料/HU 显示字段） |
| 2 | `task_kind` 空的任务不出现在 task-board（边界不破） |
| 3 | 移动类 Tab 显示物理事实列，非移动类显示结果列，由 `task_kind_profile` 驱动、0 硬编码 `if kind` |
| 4 | 移动类「确认」走 TS-9 契约，幂等（同 `client_token` 重放不重复过账） |
| 5 | 非管理员仅见作业区/派工包/可见单据范围（可见性收敛） |
| 6 | 菜单 `task-board` 随 `task:read` 权限可见 |
| 7 | 通用 TaskCenter 行为不变（回归） |

---

## 7. 本阶段产出

- [x] 本方案（仅文档）：后端 `/task-board` 读时聚合端点 + 前端 `TaskBoard.vue` 结构 + 权限菜单 + 验收。
- **不写码、不建表、不 commit 代码**（本阶段）。

---

## 8. 单一事实审视

> 按 impl spec §1 单一事实矩阵 + §12.2 事实所有者矩阵口径，审 task-board 的投影/快照合规性。

### 8.1 总体结论

`/task-board` 是**纯读时投影视图**，0 落列、0 新事实，合规。唯一风险是 UI 把 `warehouse_task` 的**选择快照**（`qty/from_to_location/stock_status/batch_id`）误当当前事实，须显式标注「计划/快照」。

### 8.2 事实所有者矩阵（task-board 视角）

| 列 | 权威 | task-board 落点 | 合规 |
|---|---|---|---|
| 任务状态 | `task.status`（SOT-E1） | 读 `task.status` | ✅ 不存副本 |
| 任务动作类型 | `task.task_kind`（SOT-E2） | 读 | ✅ |
| 物理移动事实 | `warehouse_task`（SOT-E4） | 读 | ✅ |
| 计划数量 | `warehouse_task.qty`（W-06 快照） | 读，标注「计划」 | ✅ 不参与对账 |
| 实际移动量 | `inventory_transaction` 合计（SOT-E5/E13） | **不读 WT**，详情按需聚合 | ✅ |
| 分配结果 | `inventory_reservation`（SOT-E6） | 溯源 `reservation_id` | ✅ 不读 WT 派生 |
| 计划位置 | `warehouse_task.from/to_location_id`（定位副本） | 读，标注「计划」 | ✅ |
| 当前 HU 位置 | `hu_transaction`→`handling_unit.location_id`（SOT-E23） | 不显示/按需读 | ✅ |
| 库存状态 | `inventory_balance` 维度 | `warehouse_task.stock_status` 仅快照展示 | ✅ 标注快照 |
| 波次/派工包 | `wave` / `task_group` 自身 | 读标识（`wave_no/group_no`） | ✅ 不显示进度数字 |

### 8.3 落地修正

- §1.1 返回行 `qty` → `qty_planned`（计划快照）；`from/to_location_code`/`stock_status` 标注快照。
- §2.4/§2.5 列表与详情面板标注「计划/快照」；已确认量/当前余额独立读时聚合。
- 静态守卫（P3，若实现）：前端渲染 `qty` 无「计划」标注 → 禁止（对齐 §12.5 防第二事实回潮）。
