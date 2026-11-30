# 工单关单收口与成本锁账 — 实现方案（2026-11-28）

- 范围：P0-1 关单两段式收口 + P0-2 成本锁账。P1-1/P1-2 仅为依赖钩子，不在本文实施。
- 依据：作业层架构审视（2026-11-28）+ 头部产品二次研究（SAP PM / Maximo / Oracle EAM / IFS，中端 Fiix / MaintainX / UpKeep / Limble）。
- 约束：测试唯一入口 `python d:\filework\test.py --file <路径>`（禁 pytest）；schema 先改 yaml → `sync_schema --generate` → 迁移只做数据；新增参数需 `asset_rule_params.py` 追加一行 + 一条新迁移；未授权不 commit。
- 不在范围：计划层/排程、IoT 与设备层集成平台、分析层（均已单独立项）。

---

## 0. 单一事实（SSOT）审视

| 事实 | 目标唯一真源 | 当前问题 | 本文约束 |
|---|---|---|---|
| 工单是否关闭 | `work_orders.status` + **唯一写入口**（闭包服务） | 通用 `PUT /bo/work_order/{id}` 与服务层是两个写入口；通用路径无任何副作用 | 关闭/取消由领域服务写，拦截器拒绝裸写 |
| 成本是否定稿 | `work_order_costs.cost_finalized_at`（时间戳即事实） | 无（`cost_status` 是文案，不作判据） | 不落成本快照列，避免与物料明细双源 |
| 领料锁定 | `work_order_components.qty_issued` + 定稿时间戳 | 领料只校验 `released_at`，关闭后仍可改成本 | 领料入口单点加锁 |
| 备用件覆盖 | `inventory_reservations` | 无冗余列（已决议） | 关闭/解决时释放，不新增 `reserved_flag` |
| 许可有效性 | `work_order_permits.status` + 有效期 | 无 | 关单校验沿用，不新增字段 |
| 服务计划行 | `sales_order_schedules.status` | 取消工单无联动 | 取消同事务作废/改约，与 YAML 提示一致 |
| 参数 | `asset_rule_params.py` | 无 | **本方案不新增参数**，全部硬校验 |

---

## 1. 三个策略决议（含头部证据）

### 1.1 通用 PUT 直接写 `status=Closed/Cancelled`：一律拒绝

**头部事实**

- SAP：工单抬头只显示系统状态，改状态必须走「编辑→状态→更改」或状态按钮，迁移由状态参数文件配置；直接写 JEST/AUFK 不受支持。
- Maximo：Common Actions → Change Status，官方列出每个状态允许的目标状态，流程控制可再收紧；API 也走 `changeStatus`。
- Oracle Fusion EAM：状态经页面动作推进，官方给出完整迁移矩阵，并明确「存在未清/待处理事务时禁止」。
- IFS Cloud：状态用操作按钮推进，副作用随状态执行。
- 中端（Fiix / MaintainX / UpKeep / Limble）：状态就是表单下拉框，保存即生效，基本无迁移校验与副作用。

**结论**：企业级共识是「状态字段只读 + 专用命令」，中端才允许直接改。我们已有许可、预算、审批、4 维参数覆盖，属企业级形态，**采用拒绝**：通用 PUT 命中 `status ∈ {Closed, Cancelled}` 时抛 `StateMachineViolationError`，提示走专用接口。内部调用通过 context 内部标记放行（仅闭包服务使用）。

> 备选方案（不采用）：通用 PUT 路由到同一领域处理器。需在 BO 层嵌套领域事务与副作用，实现复杂且易产生半提交；拒绝更简单、语义更清晰。

### 1.2 已领料未退的工单：禁止取消

**头部事实**

- SAP：无「取消」状态，只有删除标记；已有货物移动或成本凭证的工单不允许删除，须先 262/MB1A 退料。
- Maximo：CAN 仅限未开工且无实绩上报；发料即实绩，须在 Issued Items 完成 Return 后才可取消。
- Oracle：存在未清事务时禁用多条迁移，已发料须退货事务回库。
- IFS：仅「无 postings」才能取消；Work Done 后禁止物料事务，故必须先退料。
- 中端：Fiix/MaintainX 可直接取消或删除，零件不会自动回库，需人工把实际用量调零再回补库存（账实不符的常见来源）。

**结论**：**禁止**。判据：存在 `qty_issued > qty_returned` 的组件即阻断，返回 `WO_CANCEL_MATERIAL_OPEN` 并列出组件清单。取消路径同时释放未发料预留、联动服务计划行。

### 1.3 关闭时剩余预留：自动释放

**头部事实**

- SAP：TECO 自动删除未发料预留、未清采购申请与能力需求，但仍允许后续发票；CLSD 要求结算完成、余额归零。
- Maximo：CLOSE 移除未使用项库存预留并转历史；COMP 仅代表实物完成。
- Oracle：完成/取消/关闭会删除 pending 预留；已分配则先删 movement request；关闭前置为无未清事务。
- IFS：Finished 删除未发料预留，Work Done 起冻结物料事务。

**结论**：**自动释放**，且释放动作发生在同一事务内，失败整体回滚。两段式对应关系如下：

| 本系统 | 头部等价 | 物料/成本动作 |
|---|---|---|
| Resolved | TECO / COMP | **释放未发料预留**；**禁止新增领料**（只允许退料） |
| Closed | CLSD / CLOSE / Finished | 校验退料完成、无未清预留；写 `cost_finalized_at` 锁账；写 `closed_at` |

> 之所以把「释放预留」放在 Resolved 而非 Closed：SAP/IFS 都在技术完成阶段释放，避免已完工工单长期占压库存；Closed 只做清零校验与成本定稿。

---

## 2. 目标状态模型

```
New --accept--> In Progress --hold--> Waiting --resume--> In Progress
                     |                    |
                     +------resolve-------+
                              |
                           Resolved --close--> Closed
New | In Progress | Waiting --cancel--> Cancelled
```

- `resolve` 已实现（G1/G2/许可/故障码门禁在其链路内）。
- 本轮新增 `close` / `cancel` 两个领域命令 + 写入口收敛。
- 工序状态仍由 `tasks.status` 投影（`status_reducers` 已注册），关单校验读取投影结果，不新增第二套判断。

---

## 3. 实现设计

### 3.1 改动清单

| 文件 | 类型 | 改动 |
|---|---|---|
| `meta/schemas/work_order_cost.yaml` | 改 | 增 `cost_finalized_at`（datetime，可空）、`finalized_by`（string 60，可空） |
| `meta/core/asset_rule_codes.py` | 改 | 新增 8 个违规码 + `RULES` 条目（见 §4） |
| `meta/core/interceptors/work_order_lifecycle_guard_interceptor.py` | 新建 | 拒绝通用 PUT 裸写 Closed/Cancelled |
| `meta/core/app_builder.py` | 改 | 注册上述拦截器（priority ≈58） |
| `meta/services/work_order_closure_service.py` | 新建 | `close()` / `cancel()` / `_finalize_cost()` |
| `meta/services/work_order_service.py` | 改 | 领料入口加锁判断（单点）；Resolved 起拒绝新增领料 |
| `meta/api/work_order_api.py` | 改 | 新增 `POST /work-orders/<id>/close`、`/cancel` |
| `src/components/bo/StateTransitionButtons.vue` | 改 | close/cancel 改走专用接口，其余动作不变 |
| `meta/tests/service/test_work_order_closure.py` | 新建 | 10 条用例（§5） |

**不新建迁移**：`cost_finalized_at` 为可空列，由 schema 轨道（`sync_schema --generate`）落 DDL；本轮无数据回填。

### 3.2 close 流程（单事务）

```
open tx
  1. 读取工单；断言 status == 'Resolved'（否则 StateMachineViolation）
  2. 断言无未结执行任务：tasks 中该工单关联任务均终态
  3. 断言无未结工序：work_order_operations.status 均终态（终态集合从 yaml 解析，不硬编码）
  4. 断言许可已收口：is_permit_required=1 时不存在 status ∈ {requested, approved, issued}
  5. 断言物料已退清：不存在 qty_issued > qty_returned 的组件
  6. 断言无未清预留：inventory_reservations 中该工单组件无 open/partially_fulfilled
  7. _finalize_cost(): 写 cost_finalized_at / finalized_by（若已定稿则跳过，幂等）
  8. 写 status='Closed'、closed_at=NOW()，写事件 wo.closed
  9. rule_traces 记 allow（含上述校验快照 inputs_json）
commit
```

任一步失败：抛 `WorkOrderError(rule=..., details=...)`，事务回滚，不产生半状态。

### 3.3 cancel 流程（单事务）

```
open tx
  1. 断言 status ∈ {New, In Progress, Waiting}
  2. 断言无已领未退：qty_issued > qty_returned → 阻断
  3. 释放未发料预留：InventoryReservationService.release_by_source(
         doc_type='work_order_component', doc_id=component_id, ...)
     复用既有公开入口，不另写释放逻辑
  4. 联动服务计划行：schedule 置 cancelled 或回 planned（按现有 schedule 状态集合择一），
     与 YAML confirm_message 承诺一致
  5. 写 status='Cancelled'、写事件 wo.cancelled（含 reason）
commit
```

### 3.4 守卫拦截器

```
class WorkOrderLifecycleGuardInterceptor(Interceptor):
    priority = 58
    should_execute: meta_object.id == 'work_order'
                    and action == 'crud_update'
                    and params.get('status') in ('Closed', 'Cancelled')
    before_action:
        if context.extra.get(INTERNAL_LIFECYCLE_KEY): return
        raise StateMachineViolationError(
            message='工单关闭/取消必须通过专用接口',
            details={'violation_code': WO_STATUS_WRITE_FORBIDDEN,
                     'allowed_endpoint': '/api/v1/work-orders/<id>/close|cancel'})
```

与既有边校验的关系：`state_machine_guard` 仍在通用路径上兜底（校验边是否合法）；本拦截器在其之前把「合法边但非法入口」挡掉。两者职责不重叠：前者管拓扑，后者管入口。

### 3.5 API 契约

| 方法 | 路径 | 权限 | 请求体 | 成功 | 失败 |
|---|---|---|---|---|---|
| POST | `/api/v1/work-orders/<id>/close` | `work_order:update` | `{reason?}` | `{status: 'Closed', closed_at, cost_finalized_at}` | 400 + `code` |
| POST | `/api/v1/work-orders/<id>/cancel` | `work_order:update` | `{reason}`（必填） | `{status: 'Cancelled'}` | 400 + `code` |

错误信封复用 `error_response(str, code=..., status=400, details=...)`，与 `/start` 一致。

### 3.6 领料锁（P0-2 唯一锁点）

在 `record_component_issue` 入口统一判断，后续退料/外协复用同一函数：

| 条件 | 行为 |
|---|---|
| `cost_finalized_at` 非空 | 拒绝，`WO_ISSUE_COST_FINALIZED` |
| `status ∈ {Resolved, Closed, Cancelled}` | 拒绝新增领料，`WO_ISSUE_STATUS_LOCKED`（退料不受限） |

---

## 4. 违规码（写入 `asset_rule_codes.py`）

| code | 触发点 | rule_key | severity |
|---|---|---|---|
| `WO_STATUS_WRITE_FORBIDDEN` | 生命周期拦截器 | `state_machine:work_order.close` | block |
| `WO_CLOSE_TASK_PENDING` | close 校验 2 | `state_machine:work_order.close` | block |
| `WO_CLOSE_OPERATION_PENDING` | close 校验 3 | `state_machine:work_order.close` | block |
| `WO_CLOSE_PERMIT_OPEN` | close 校验 4 | `state_machine:work_order.close` | block |
| `WO_CLOSE_MATERIAL_OPEN` | close 校验 5 | `state_machine:work_order.close` | block |
| `WO_CLOSE_RESERVATION_OPEN` | close 校验 6 | `state_machine:work_order.close` | block |
| `WO_CANCEL_MATERIAL_OPEN` | cancel 校验 2 | `state_machine:work_order.cancel` | block |
| `WO_ISSUE_COST_FINALIZED` | 领料锁 | `state_machine:work_order.cost` | block |
| `WO_ISSUE_STATUS_LOCKED` | 领料锁 | `state_machine:work_order.cost` | block |

`rule_key` 一律由 `meta/core/rule_keys.py` 生成；`rule_traces.decision` 在拦截/放行时分别记 `block` / `allow`，`inputs_json` 带上校验结果摘要。

---

## 5. 测试计划（`meta/tests/service/test_work_order_closure.py`）

| # | 用例 | 期望 |
|---|---|---|
| 1 | Resolved 工单正常关闭 | `Closed`，`closed_at`/`cost_finalized_at` 写入，预留已释放 |
| 2 | 存在未结任务 | `WO_CLOSE_TASK_PENDING`，状态不变 |
| 3 | 存在未结工序 | `WO_CLOSE_OPERATION_PENDING` |
| 4 | 必填许可仍 issued | `WO_CLOSE_PERMIT_OPEN` |
| 5 | 已领未退 | `WO_CLOSE_MATERIAL_OPEN` |
| 6 | 仍有 open 预留 | `WO_CLOSE_RESERVATION_OPEN` |
| 7 | 未领料工单取消 | `Cancelled`，预留释放，计划行联动 |
| 8 | 已领未退取消 | `WO_CANCEL_MATERIAL_OPEN` |
| 9 | 通用 PUT 写 Closed/Cancelled | `WO_STATUS_WRITE_FORBIDDEN` |
| 10 | 定稿后再领料 | `WO_ISSUE_COST_FINALIZED` |

补充：`test_lifecycle_schema_contracts[work_order.yaml]` 的契约漂移在本轮一并修正（YAML `from_states` 与测试期望对齐），作为本项验收条件。

---

## 6. 实施顺序

| 批次 | 内容 | 验收 |
|---|---|---|
| C1 | schema（`cost_finalized_at`/`finalized_by`）+ 违规码注册 | `sync_schema --check --against snapshot` 零漂移；码表单测 |
| C2 | 拦截器 + app_builder 注册 + 通用 PUT 拒绝 | 用例 9 |
| C3 | 闭包服务 close/cancel + 领料锁 + API | 用例 1–8、10 |
| C4 | 前端 close/cancel 改走专用接口 + 契约漂移修正 | 前端手测 + 契约测试 |

---

## 7. 风险与兼容

1. **既有测试**：若有用例用通用 PUT 直接置 `Closed/Cancelled`，会因拦截器失败——改为调用闭包服务，这本身是校验生效的证据，不做豁免。
2. **前端其它入口**：`StateTransitionButtons.vue` 之外的批量操作/导入若写 status，需一并排查（用 `Grep "'Closed'"` 全仓扫一遍再提交）。
3. **事务边界**：`close` 内调用预留释放与成本定稿必须在同一 `ds.transaction()`；拦截器只做拒绝，不参与事务。
4. **幂等**：重复 close 应返回成功（已是 Closed 且已定稿）而非报错，便于重试；重复 cancel 返回 `WO_STATUS_WRITE_FORBIDDEN` 之外的状态错误需统一为 `STATE_TRANSITION_INVALID` 语义。
5. **不新增参数**：若客户要求「允许损失件取消」，再按约定加 `asset.close.allow_material_loss`（一行 + 迁移），本轮不做。

---

## 8. 验收

- 5 个既有测试文件 + 新增 `test_work_order_closure.py` 全绿（`--file` 逐个跑）。
- `sync_schema --check --against snapshot` 零漂移。
- 通用 PUT 写 Closed/Cancelled 被拒；`/close`、`/cancel` 正常。
- 关闭后领料被拒、退料可用；预留状态清零。
- `test_lifecycle_schema_contracts[work_order.yaml]` 通过。

---

## 9. 后续钩子（不在本轮）

- P1-1：`tasks.acceptance` 必填项接到任务完成路径；工序证据附件 + 读数外键化。
- P1-2：`work_order_returns` 明细表 → `qty_returned` 改投影；领/退写 `inventory_transactions` 带批次/序列；本方案校验 #5 从「数量比较」升级为「跟踪件已退」。
- P2：`change_events` 字段级审计覆盖核查；外协成本子表。
