# 履约编排 P1 设计规格：步骤级 hold / 欠产容差 / 等待步 / 变更三分支

> 日期：2026-12-12 ｜ 版本：**v0.2（待评审）**
> **v0.2 与 v0.1 的实质差异**：新增 §14「单一事实源与元数据驱动审视」，查出 10 项违规（F9-F18）并给出 D20-D24 修正；据此回改 §0 / §4.4 / §5.3 / §6 / §7.1，同步 §9 测试矩阵（新增 `test_orchestration_ssot_guards.py`，并把 wait 步端到端移入 P2 backlog）与 §12 文件清单（`task_hold.py` / `task_inbox_api.py` / `workflow_store.py` 等落点）。
> 依据：[research-oracle-fusion-scm-orchestration-2026-12-12.md](research-oracle-fusion-scm-orchestration-2026-12-12.md) §13（13.1 hold 三态 / 13.2 变更六步 / 13.3 欠产容差 / 13.4 wait 步）
> 上游：[spec-fulfillment-orchestration-wiring-2026-12-12.md](spec-fulfillment-orchestration-wiring-2026-12-12.md) v0.4（M0/M1/M2 已实现）§6.1 / §6.6 / §13 P1 行
> 状态：**研究结论已落盘，本文件把 P1 四项细化成可执行规格**；未开始实现、未提交。
> 纪律：沿用上游 D1-D6（一单一个 run / 同事务启动 / 模板与规则分两层 / 元数据走 `task_templates.meta` / 词表只引用 / 编排单向只读）。

---

## 0. 实现契约摘要（实现期只读本节 + §4/§5/§6 的声明形状）

| 项 | 契约 |
|---|---|
| **步骤级 hold 载体** | 复用既有 `meta/core/task_hold.py`（事件账 + 派生视图 `task_hold_current`），**不新建 hold 表、不新增任务状态** |
| **hold 声明位置** | YAML 顶层 `holds:`（hold 码 → 目标 step / `stop_in_progress`），loader 把 `hold_codes` 盖章到节点 meta → `tasks.meta.hold_codes`（只读副本，D4 同一路径） |
| **hold 三态** | 由任务状态**推导**，不声明：`pending` → 不提升；`ready` → 拒绝 claim/execute；`claimed/in_progress` → 若 `stop_in_progress` 则置 `blocked`，否则只记事件；`done/skipped/cancelled` → 只记事件（"as if the hold doesn't exist"，cite:34）。`stop_in_progress` 以 `mode` **随事件落盘**，引擎只读事件、不查 YAML（D20） |
| **拦截点** | 引擎边界两处：`advance_run` 提升前（pending→ready）、`claim_task`/`task_executor_adapter` 派发前。业务 handler 内**不写** `if hold` |
| **容差载体** | `control_parameter_defs`（`domain=tolerance`, `target_bo=work_order`, `tolerance_basis=percent|quantity`）+ `control_parameter_values`，经 `ControlParameterResolver.resolve_many` 读取；**不新建配置表** |
| **容差作用域** | **只放行关单**（`WO_CLOSE_COMPLETION_SHORT`）；发运闸口 `receipt_short` 保持 `block`（研究 §13.3：「容差不是放宽发运」） |
| **undercompleted** | **派生值**（`completion_summary` / `orchestration_progress` 输出），**不新增列**；放行关单时写一条 `change_event` 留痕 |
| **承运商回执（P1 交付）** | 只做「回执登记动作 + 期望回执时间/超期风险」，**不建 wait 步**（D17） |
| **wait 步（推迟 P2）** | 方案保留：`executor: webhook` + `task_async_waits`（`expires_at` 已有）+ `complete_async`；超时不置 `failed`，转 `jeopardy=high` + 人工任务 |
| **变更消费** | `change.on_update_action` / `on_cancel_action` 由 `apply_change()` **按步**消费；承载不了 = 结束旧 run + 起新 run（不原地改 snapshot） |
| **动作注册收敛** | 注册事实只在 YAML `action_runtime`；代码侧只留 handler 函数表（F4 收尾） |
| **迁移** | 无表结构变更。新增 `v544`（容差参数种子）+ `v545`（9 个 action id 迁 YAML 后的旧注册清理，仅在实现确认无引用时执行） |

---

## 1. 范围与非目标

### 1.1 范围（P1 四项，对应研究 §12.2 P1 三行 + F4）

| 项 | 内容 | 对应研究 |
|---|---|---|
| **P1-A** | 步骤级 hold：声明、三态分派、拦截、释放、明细查询 | §13.1 / §12.2 P1-1 |
| **P1-B** | 欠产容差：参数化容差 + 容差内放行关单 + `undercompleted` 派生 | §13.3 / §12.2 P1-2 |
| **P1-C** | 承运商回执：登记动作 + 期望回执/超期风险；**wait 步推迟 P2**（D17） | §13.4 / §12.2 P1-3 |
| **P1-D** | 变更三分支：`change.*` 消费（hold→compensate→release，含换 key 重启） | §13.2 |
| **P1-E** | 存量 9 个 action id 迁 YAML（上游 §4 F4 的收尾） | 上游 F4 |

### 1.2 非目标

- **不做行级 hold 运行时**：行级挂起已由 `holds` 表 + `fulfillment_order_line.hold/release_hold`（见 §2 E6）承担，P1 不把两者合并；行级 → 步骤级联动记 P2。
- **不改任务状态词表**（11 态，`meta/core/task_schema.py:38-41`）；wait 用 `in_progress + 异步等待单` 表达。
- **不改工单业务状态机**：`work_order.hold/resume`（`Waiting` 态 + `rule_holds`）保持既有语义，不与步骤级 hold 合并。
- **不做「关单后继续补完工」**：我们的关单是终态（研究 §13.3 的 `UnderCompletedFlag` 后可继续报完工属已知偏离，见 D10）。
- **不做 ATP/CTP 承诺层、RMA、服务备件**（同上游 §1.3）。
- **不引入第二套执行引擎 / 表达式语言**：hold 与 wait 都寄生在既有任务模型上。

---

## 2. 现状证据（实现前必须成立）

| # | 事实 | 证据 |
|---|---|---|
| E1 | 任务级 hold **已存在**：事件账 + 派生视图，对齐 Oracle `DOO_HOLD_INSTANCES` / `DOO_HOLD_STEP_INSTANCES`；`hold_code` 存在事件 payload 的 `$.hold_code` | `meta/core/task_hold.py:31-58`（设计口径）、`:133`（`canonical_hold_view_sql`）、`:244`（`current_holds`）、`:319`（`hold_task`）、`:355`（`release_task`）、`:402`（`hold_findings`） |
| E2 | hold 端点已存在（任务粒度），**只写事件、不改状态** | `meta/api/task_inbox_api.py`（`/tasks/<id>/hold`、`/tasks/<id>/resume`） |
| E3 | **无执行侧消费者**：`current_holds` / `task_hold_current` 在 `meta/services`、`meta/core` 执行路径**零引用**（仅 api / manage / 对账工具 / 测试） | 全仓 grep `current_holds\|task_hold_current` 命中集合 |
| E4 | 任务状态机已允许 `in_progress ↔ blocked`，且 `blocked` 计入 run「进行中」 | `meta/schemas/task.yaml:460-465`；`meta/core/workflow_engine.py` `_RUNNING` 含 `blocked` |
| E5 | 提升点是 `advance_run`（pending→ready）；派发入口是 `claim_task` / `task_executor_adapter`（`webhook` = HTTP 受理 + `complete_async`，**零写库**） | `meta/core/workflow_engine.py:492`；`meta/core/task_assignment.py:232`；`meta/core/task_executor_adapter.py:45-51` |
| E6 | **行级 hold 已存在**：`holds` 表同 `(object_type, record_id, rule_key)` 唯一活跃；`fulfillment_order_line` 已声明 `hold` / `release_hold` 动作 | `meta/services/rule_hold_service.py`（唯一索引 + release）；`meta/schemas/fulfillment_order_line.yaml`（`action_runtime` hold/release 声明） |
| E7 | 异步等待单已存在：`task_async_waits`（`expires_at` / `wait_status` / `received_lines`），`open_async_wait(ttl_seconds)` / `complete_async()` | `meta/core/task_async.py:45`、`:114-153`、`:243`、`:353`、`:446` |
| E8 | **无等待超时清扫**：`expires_at` 只在写入时计算，无任何 sweeper / job 消费 | grep `expires_at` 命中不含 `task_async` 相关清扫；`job_dispatcher` 无该任务 |
| E9 | 欠产判定是**策略表 + 代码**：`GATE_REASONS['receipt_short'] = (block, …)`；关单阻断 `WO_CLOSE_COMPLETION_SHORT` 由 `_completion_short()` 产出 | `meta/services/work_order_completion.py:50-56`、`:88`（`completion_by_work_order`）、`:173`（`gate_reasons`）、`:203`（`gate_decision`）；`meta/services/work_order_closure_service.py:304-319`、`:396-404`、`:406` |
| E10 | 控制参数框架可承载容差：defs 有 `domain` / `target_bo` / `tolerance_direction` / `tolerance_basis` / `default_value`；解析入口 `resolve` / `resolve_many`（维度匹配 + 默认值回落） | `meta/schemas/control_parameter_def.yaml:441-471`；`meta/core/control_parameter_service.py:136`、`:140` |
| E11 | `work_order` 当前**未要求任何控制参数**（空列表），参数种子惯例 = 迁移 INSERT defs | `meta/config/bo_seed_requirements.yaml:232-242`；先例 `meta/migrations/v119__sales_order_wave0_control_parameters.py`、`v173__*` |
| E12 | 步骤元数据真源在 YAML；loader 已做加载期校验；节点 meta 经 `publish_workflow` 落 `task_templates.meta` → `tasks.meta` 快照 | `meta/schemas/fulfillment_orchestration.yaml`；`meta/services/fulfillment_templates.py:100`（`_validate_declaration`）、`:223`（`_build_node`）；`meta/core/workflow_store.py:144`、`:363` |
| E13 | 编排服务已有 `start_for_order` / `describe_order` / `orchestration_progress` / `rebuild_link`，进度含 `jeopardy` | `meta/services/fulfillment_orchestration_service.py:126`、`:248`、`:301`、`:227`、`:450` |
| E14 | 任务克隆时 `doc_ref` 取自 run（= `fulfillment_order:<id>`），`meta` 为节点快照 | `meta/core/workflow_engine.py:310`；`_TASK_JSON` 含 `meta` |
| E15 | 变更声明已落库但**无消费**：`change.on_update_action` / `on_cancel_action` 只在 YAML + `task_templates.meta` | `meta/schemas/fulfillment_orchestration.yaml` 各 step `change:`；上游 §6.6 表「P1 只落库、不消费」 |
| E16 | 发运无「承运商回执」入口：`shipment` 有 `carrier_name` / `carrier_external_code` / `carrier_transport_mode`，但无 advice/ASN 受理 API | `meta/schemas/shipment.yaml`（carrier 字段）；`meta/api/` 无 shipment blueprint（走通用 BO 接口） |

---

## 3. 决策（评审通过后不得擅自改）

### D7：步骤级 hold 复用任务事件账，不新建 hold 实体

- **决策**：hold 声明在 YAML，运行时落成 `tasks` 上的 `hold` 事件（`hold_code` = 声明里的 hold 码），查询走 `task_hold_current` 视图。
- **理由**：① E1/E2 已实现且**对齐 Oracle 两表语义**（实例 + 步骤实例），再建一张表等于第三份 hold 事实；② 事件账 append-only，天然满足「谁挂/为什么/何时」的可观测要求（cite:9 `View Hold Details`）；③ 释放 = 反向事件，不需要状态回滚。
- **否决**：`tasks.hold_code` 列（新增列 + 需要清理语义 + 无法表达多 hold 并存；Fusion 明确「可同时存在多个 hold，需逐个释放」）；新建 `orchestration_holds` 表（与 `holds` / task_hold 三足鼎立）。

### D8：三态由任务状态推导，拦截只在引擎边界

- **决策**：hold 生效方式 = `f(task.status, stop_in_progress)`：`pending` 不提升 / `ready` 拒绝 claim 与派发 / `claimed·in_progress` 依据 `stop_in_progress` 决定「置 blocked」或「仅记录」/ 终态仅记录。拦截写在 `advance_run` 与 `task_assignment.claim_task` / `task_executor_adapter`，**不在业务 handler**。
- **理由**：① 三态是 Fusion 的**运行时观察结果**，不是配置项（cite:34），声明里写死会漂移；② 拦截点收敛在引擎，新增流程族不再复写判断（与 P2-g「策略表唯一声明」同向）。
- **否决**：在每个 action handler 前置 `if hold`（N 处复制 + 必然漏）；把 hold 直接做成 `blocked` 状态（无法表达「未到达」与「已越过」）。

### D9：容差只放行关单，不放宽发运

- **决策**：`receipt_short` 在 `gate_decision`（发运语境）保持 `block`；容差只作用于 `WO_CLOSE_COMPLETION_SHORT`（关单语境）。
- **依据**：研究 §13.3 明确「容差是放行完工关单的参数（不是放宽发运）」；Oracle 的 `UndercomplToleranceValue` 属工单完工/关闭参数（cite:37/38）。
- **否决**：把 `GATE_REASONS['receipt_short']` 直接降级为 `warn`（会让未完工厂单可发运，破坏 P2-g 的闸口语义）。

### D10：`undercompleted` 是派生值；关单后不补完工（已知偏离）

- **决策**：不新增列；`completion_summary()` / `orchestration_progress()` 输出 `undercompleted` 与 `tolerance` 明细。容差内关单成功时写 `change_event('work_order_undercompleted')` 作为审计锚。
- **偏离说明**：Fusion 允许 undercomplete 关单后继续报完工（cite:37/38）；我们的关单是终态，补完工需重开/反向流程（P2）。本 spec 明确记为**已知偏离**，不假装等价。
- **否决**：加 `work_orders.undercompleted_flag` 列（该值的真源是「完工量 vs 容差」，列化即第二事实）。

### D11：等待步 = webhook 执行器 + 异步等待单，超时降级不置 failed

- **决策**：声明 `executor: webhook` + `wait: {event, ttl_minutes, on_timeout}`；派发时 `open_async_wait(ttl)`；回执到达走 `complete_async` → `in_progress→done` → `advance_run`；超时 → `jeopardy=high` + 派生人工跟进任务，任务保持等待（可由人工关单或新回执解除）。
- **理由**：① E5/E7 已有全部零件（webhook 通道、等待单、回调），新增成本最低；② 官方无统一超时条款（研究 §13.4），置 `failed` 会把「等回执」误判成「编排失败」，与「异常是一等公民」相反。
- **否决**：新增 `waiting_external` 任务状态（改词表）；用 cron 轮询外部系统（无 TMS 接入，纯猜测）。

### D12：变更 = 先 hold → 再补偿 → 后释放；承载不了就换 run

- **决策**：`apply_change(order_id, delta)` 按研究 §13.2 六步执行：约束校验 → delta 判定 → `change_in_progress` hold 当前步 → 按 `change.*` 补偿 → 换 key 时「结束旧 run（cancelled 收尾）+ 起新 run」→ 释放 hold（且**必须等补偿完成**，cite:35）。
- **理由**：① 一段事务里「先冻结再改」才能避免对端已推进；② 补偿动作按步声明（`on_update_action` / `on_cancel_action`），不发明整单动作；③ 换模板原地改 snapshot 会污染在途 run（引擎纪律：snapshot 深拷贝、不可变）。
- **否决**：原地改写 `workflow_runs.definition_snapshot`（破坏不可变快照）；整单一个 `change_action`（无法表达按步补偿）。

### D13：动作注册事实收敛到 YAML，代码只留 handler

- **决策**：9 个存量 action id 的注册块迁入 `fulfillment_order_line.yaml` 的 `action_runtime`；`fulfillment_action_registrations.py` 只保留 `HANDLERS = {action_id: fn}` 实现表；删除 `BUSINESS_ACTION_IDS`（唯一真源 = YAML）。
- **理由**：迁移后「新增动作只加 YAML」才真正成立；代码里的 id 清单没有存在价值，且会与 YAML 漂移（上游 F4 已定方向）。
- **约束**：加一条 lint 测试断言「YAML 声明的每个 action id 在 `HANDLERS` 里有实现」（反向不要求，允许 YAML 引用平台内置动作）。

### 3.1 待决项决议（2026-12-12 拍板，替换原文「待决」）

#### D14：`holds:` 放 YAML 顶层，不在 step 内声明

- **结论**：顶层 `holds:`（§4.1 形状），loader 盖章到节点 meta。
- **理由**：① hold 码是**运营语汇**（客户延期、库存不足），归运营改；step 序列归研发改，两者变更节奏不同，混在一处会互相干扰 diff；② 一个 step 可被多个 hold 码挂（Fusion 允许并存多个 hold），step 内声明必然写多份目标；③ 顶层可以一次性校验「所有 hold 码的目标 step 存在」，step 内声明只能逐条校验。
- **代价与对策**：读 step 时需 join 顶层 → 由 loader 在 `_build_node` 盖章 `hold_codes`（已定，D4 同路径）。

#### D15：同一维度只允许一种容差 basis，冲突即报错

- **结论**：不支持「qty 覆盖 percent」的隐式优先级。解析按维度**由具体到宽**（如 `item_id` → `org_id` → 全局）取第一条命中；同一维度组合同时配 percent 与 qty → 加载期/查询期抛 `TOLERANCE_BASIS_CONFLICT`。
- **理由**：隐式覆盖违反上游 §4「一个事实一个可写真源」；两条都配意味着业务口径未定，报错比猜更安全。维度不同则允许并存（物料级用数量、全局用百分比是合理用法）。
- **影响**：§5.1 的「qty 覆盖 percent」表述作废，改为上述规则；回执必须带 `basis` 与命中的 `scope`。

#### D16/D17：wait 步整体推迟 P2，P1 只做「回执登记 + 超期风险」

- **结论**：P1-C 不实现 YAML `wait_events:` / webhook 等待步 / `task_async_wait_sweep`；只实现 `shipments.record_carrier_advice` 动作（写 `carrier_external_code` + `change_event`）与 `orchestration_progress()` 的 `advice_expected_at` / `advice_overdue` 派生。
- **理由**：① 当前**没有承运商/TMS 回执源**，wait 步实现出来只能等人工点一下，语义等价于既有 `shipment.deliver` + 提醒，是纯机制复刻无收益；② 超时清扫需要新 job + 新「等待不失败」语义（§6.3 已列缺口），成本高于收益；③ 先落「回执可登记、超期可看见」，等到真实外部通道出现时只需补 webhook 通道，数据与视图不用返工。
- **升级触发条件**（任一满足即转 P2 实现 wait 步）：签约承运商提供 ASN/回执 API；客户合同要求回执时效考核；出现 TMS 对接需求。
- **连带**：原「只给 `wf-fulfill-stock` 开试点」（D16 原提案）随之失效——P2 启用时三通道统一评估，不再单通道试点。

#### D18：接受「关单后不可补完工」的偏离，并加两条护栏

- **结论**：接受 D10 偏离，不要求 P1 做重开工单；登记 backlog。
- **护栏**：① 容差放行要求 `completed_qty > 0`（零完工不走容差，仍阻断）；② 关单回执必须带 `undercompleted` 明细（planned/completed/short/basis/tolerance），UI 显式提示「本单已按容差关闭，不可再补完工」。
- **backlog**：重开工单 / 反向补完工（P2，与退货/返工同批）。

#### D19：执行顺序（推荐，按依赖不按价值排序）

1. **P1-1 步骤级 hold**：解锁 P1-4 与后续一切「停住某步」能力，回归面最小（引擎两处拦截）。
2. **P1-E 动作迁 YAML**：纯整理、无行为变化，可与 P1-2 并行，越早做越少漂移。
3. **P1-2 欠产容差**：独立（不依赖 hold），有真实业务价值（当前超量即阻断关单）。
4. **P1-3 回执登记（降级后）**：工作量小，与 P1-2 同批即可。
5. **P1-4 变更三分支**：最后做，且**只求「取消」一条端到端 + 数量/日期 delta 的最小闭环**，不追求把 9 个动作全部映射成补偿。

---

## 4. P1-A 步骤级 hold

### 4.1 声明形状（YAML，唯一可编辑真源）

```yaml
holds:
  ship_hold:            # hold 码（业务可读、稳定；释放时按码匹配）
    step: ship          # 目标步骤 key（必须是 workflows.*.steps[].key）
    label: 发运挂起
    stop_in_progress: true    # 对齐 Fusion "Hold Tasks In Progress" 开关
  inventory_hold:
    step: pick
    label: 库存不足挂起
    stop_in_progress: true
```

- loader（`_validate_declaration`）新增校验：
  1. `holds.<code>.step` 必须存在于**某个** `workflows.*.steps[].key`（跨模板允许同名 step，按模板解析）；
  2. `stop_in_progress` 必须是 bool（默认 `true`）；
  3. hold 码在文件内唯一（YAML map 天然保证），且不得与 `change_in_progress`（系统保留码，D12 专用）重名。
- `_build_node` 盖章：目标节点 meta 增加 `hold_codes: [<code>...]`（同一 step 可被多个 hold 码挂）。运行期只读副本 = `tasks.meta.hold_codes`（与 `planning` / `change` 同路径，零迁移）。

### 4.2 三态分派（运行时判定，不声明）

| 任务状态 | `stop_in_progress: true` | `stop_in_progress: false` |
|---|---|---|
| `pending`（未到达） | **不提升**（`advance_run` 跳过，记 `deferred`） | 同左 |
| `ready`（已提升未开始） | **拒绝 claim / 派发**（`HOLD_ACTIVE`） | 同左（尚未开始 = 未到达） |
| `claimed` / `in_progress` | **置 `blocked`**（合法迁移 E4），记 `suspended` | 只记事件（`record_only`），继续跑 |
| `done` / `skipped` / `cancelled` / `failed` | 只记事件（`record_only`，"as if the hold doesn't exist"） | 同左 |

### 4.3 拦截点（两处，均在引擎边界）

1. `advance_run`（`meta/core/workflow_engine.py:492`）：对每个候选 `pending` 任务，先查 `current_holds(task_id=...)`，命中且 `stop_in_progress` 相关码 → 跳过提升；写一次幂等事件（`deps` 满足但未提升的原因可查）。
2. `claim_task`（`meta/core/task_assignment.py:232`）/ `task_executor_adapter` 派发前：命中 → 抛 `TaskHoldError`（API 映射 HTTP 409，`rule=HOLD_ACTIVE`，回执含 `hold_code` 与 `reason`）。

> 引擎改动必须保持通用：hold 判定只看 `tasks.meta.hold_codes` + `task_hold_current`，不认识「履约编排」业务语义（与 D8 一致）。

### 4.4 挂起 / 释放 API（挂在编排 blueprint，`meta/api/fulfillment_orchestration_api.py`）

```http
POST /api/v1/fulfillment-orders/<order_id>/orchestration/holds
     { "hold_code": "ship_hold", "reason": "客户要求延期" }
→    { "hold_code": "ship_hold",
       "effects": {"deferred": [{"step": "ship", "task_id": "..."}],
                   "suspended": [],
                   "record_only": [{"step": "pick", "task_id": "..."}]} }

POST /api/v1/fulfillment-orders/<order_id>/orchestration/holds/<hold_code>/release
     { "reason": "客户恢复" }
→    { "hold_code": "ship_hold", "released": 2, "reactivated": 1 }

GET  /api/v1/fulfillment-orders/<order_id>/orchestration
→    { ...既有 progress..., "holds": [{"hold_code", "label", "step", "since",
                                      "actor", "reason", "task_states": {...}}] }
```

- 挂起算法：解析该单 run → 取 `tasks` → 对每个带 `hold_codes ∋ code` 的任务按 §4.2 判定 → `hold_task()` 写事件 + 必要状态迁移（`in_progress→blocked`）；`pending` 任务只建事件（不迁移）。
- **校验（F13）**：`hold_code` 必须在**该 run 的 snapshot**（任务 `meta.hold_codes` 全集）中出现，否则 400 `HOLD_NAME_UNKNOWN`；**不得**用当前 YAML 校验在途单（YAML 改了不能让老单的 hold 错位）。
- **幂等**：同一 `(task_id, hold_code)` 已有活跃事件时不再写（`hold_task` 自带严格交替约束，E1）。
- 释放算法：对每个活跃 hold 任务 `release_task()`；`blocked` → `in_progress`；然后 `advance_run()` 重推（把 `pending` 提升为 `ready`）。
- 与补偿互斥（cite:35）：任务 `meta.compensating=true`（由 `compensate_task` 创建）**拒绝挂 hold**，回执 `skipped: [{reason: "compensating"}]`。

### 4.5 与既有 3 种 hold 的关系（不许合并）

| 粒度 | 载体 | 作用面 | 现状 |
|---|---|---|---|
| **步骤级**（Fusion `Hold Name`） | `task_hold` 事件账 + `tasks.meta.hold_codes` | 停住编排某一步 | **P1 新增**（声明 + 拦截 + API） |
| 履约行 | `holds` 表（`object_type=fulfillment_order_line`）+ 行 `hold` 动作 | 行级业务挂起（授信/合规等） | 已有（E6） |
| 工单业务态 | `work_order.hold/resume`（`Waiting` + `rule_holds`） | 工单停线（SLA 暂停） | 已有 |

> 行级 hold 的「头挂 → 全行生效」在 Fusion 是头/行粒度差异；在本项目由业务行状态驱动，不引入跨层传播（P2 再评估）。

---

## 5. P1-B 欠产容差

### 5.1 参数声明（control_parameter，不新建表）

| code | domain | target_bo | value_type | tolerance_basis | tolerance_direction | default |
|---|---|---|---|---|---|---|
| `wo_completion_short_tolerance_percent` | tolerance | work_order | number | percent | under | `0` |
| `wo_completion_short_tolerance_qty` | tolerance | work_order | number | absolute | under | 空（未启用） |

> `tolerance_basis` / `tolerance_direction` 取 `control_parameter_defs` 的 CHECK 枚举：
> 数量基准落 `absolute`（语义仍是「数量上限」），方向 `lower` 落 `under`。

- 种子：`v544__work_order_completion_tolerance.py`（INSERT defs，幂等；先例 v119/v173），并把两个 code 追加进 `meta/config/bo_seed_requirements.yaml` 的 `work_order.control_parameters`（现为 `[]`，E11）。
- 取值规则（D15）：按维度**由具体到宽**取第一条命中；同一维度组合同时配 percent 与 qty → 抛 `TOLERANCE_BASIS_CONFLICT`（不隐式覆盖）；两者皆空/0 → 零容差（现状）。回执必须带 `basis` + 命中的 `scope`。
- 维度：沿用 `DIMENSION_FIELDS`（如 `item_id` / `org_id`），默认空 = 全租户通配；**不在编排侧另建维度体系**。

### 5.2 判定函数（新增，唯一口径）

```python
# meta/services/work_order_completion.py
def completion_tolerance(ds, work_order) -> dict:
    """返回 {basis, tolerance_value, allowed_short_qty, planned_qty,
             completed_qty, short_qty, short_ratio, within, undercompleted}"""
```

- `short = max(planned - completed, 0)`；`within = short <= allowed_short_qty + EPS`。
- `undercompleted = planned > 0 and 0 < completed < planned`（派生，D10）。
- 口径落点：`gate_decision()` 回执新增 `tolerance` 字段（**不改变 severity**，D9）；`completion_summary()` 透传 `undercompleted` / `tolerance`。

### 5.3 关单放行

- `work_order_closure_service._completion_short()`（E9）：只产出**候选** reason；是否放行统一调 `gate_decision(context='close')`（唯一口径，§5.2），closure 自身**不得**再判 `within`（F12/D23）。
- 放行成功时写 `change_event('work_order_undercompleted')`，payload：`{planned_qty, completed_qty, short_qty, basis, tolerance_value, ratio, actor, closed_at}`（审计锚，D10）。
- 预览接口 `blockers(mode='close')` 同步显示 `completion_short` 的 `overridable: {...tolerance}`，供 UI 解释「为何可关」。

---

## 6. P1-C 承运商回执（wait 步降级，D17）

> **P1 交付范围**：只做 ① `shipments` 的 `record_carrier_advice` 动作（**只追加 `change_events` 事实**，不写单据列：`shipments` 是只读视图、shipped 后 `tracking_no` 被 field_policies 锁 readonly，`carrier_external_code` 属承运商主数据而非单据级运单号）；② `orchestration_progress()` 暴露 `advice_expected_at` / `advice_received_at` / `advice_overdue`（= `ship` 完成时间 + `ship.followup.expect_advice_within_hours`；**无声明则不输出该字段**，禁止写死 48h，见 F14/D24）。**6.1-6.3 保留为 P2 设计（wait 步 + webhook + 超时清扫），P1 不实现。**

### 6.1 声明形状（P2，保留）

```yaml
wait_events:                     # 顶层白名单（event → 受理方），禁止任意字符串
  shipment.carrier_advice:
    handler: shipment.record_carrier_advice
    label: 承运商发运回执

workflows:
  wf-fulfill-stock:
    steps:
      - key: ship
        ...
      - key: await_advice
        title: 等待承运商回执
        executor: webhook
        wait:
          event: shipment.carrier_advice
          ttl_minutes: 720
          on_timeout: {jeopardy: high, task: {title: 承运商回执跟进}}
        planning: {lead_time_minutes: 720, completion_step: await_advice}
```

- 校验（`_validate_declaration`）：`executor` 必须 `webhook`；`wait.event` 必须在 `wait_events:`；`ttl_minutes` ∈ (0, 7×1440] 且 ≤ `planning.lead_time_minutes`；`on_timeout.task.title` 必填。
- **试点范围**：P1 只给 `wf-fulfill-stock` 插入该步（主场景优先）；`wf-fulfill-mto` / `wf-fulfill-mixed` 留 P2，避免三通道一次性回归。

### 6.2 运行时

1. `advance_run` 把 `await_advice` 提升为 `ready` → 派发（E5 webhook 通道）→ `open_async_wait(ttl_seconds=ttl_minutes*60)`，任务进 `in_progress`，`meta.wait_token` 落 token（A5 自身零写库，状态由调用方按 A2 迁移）。
2. 回执入口：`shipments` 新增 `action_runtime: record_carrier_advice`（handler 在 `meta/services/shipment_advice_actions.py`），成功后调用 `FulfillmentOrchestrationService.on_carrier_advice(shipment_id, payload)`：
   - 按链路解析到 order/run（shipment → delivery → `source_doc_type/source_doc_id` → 需求行 → `fulfillment_orders`）；解析失败回执 `ADVICE_SOURCE_UNRESOLVED`（**不猜**）；
   - 找该 run 下 `status='in_progress'` 且 `meta.wait_event='shipment.carrier_advice'` 的任务 → `complete_async()` → `in_progress→done` → `advance_run`。
3. 超时：新增 job `task_async_wait_sweep`（`job_dispatcher` 注册，分钟级）：
   - 扫描 `task_async_waits.expires_at <= now AND wait_status='open'` → 对应任务 `jeopardy=high`（写入 `tasks.meta.jeopardy`，与 M2 口径一致）；
   - 派生人工任务（`executor: human`，`parent_task_id` = 等待任务，`doc_ref` 继承），**不置 failed**（D11）。
4. 可观测：`orchestration_progress()` 的 step view 增加 `wait: {event, expires_at, remaining_minutes, timed_out}`。

### 6.3 已知缺口（实现前验证 V6-V8）

- 回执链路（shipment→order）当前**未取证**：需先确认 `shipments`/`deliveries` 到 `fulfillment_orders` 的可解析路径；不可解析则 P1-C 先落「按 task 定位」（回执请求带 `task_id` 或 `hold/advice` 专用 token），再补链路。
- advice 落地字段：优先写既有 `carrier_external_code` + `change_events`；**不臆造新列**（若必须新增，先走 §4 单一事实源审视）。

---

## 7. P1-D 变更三分支（`change.*` 消费）

### 7.1 六步映射（研究 §13.2 → 本项目）

| Fusion 步骤 | 本项目动作 | 落点 |
|---|---|---|
| Receive | `POST /orchestration/change` 入参 `{delta: {...}, reason}` | 新 API |
| Constrained? | 单头 `status ∈ {closed, cancelled}` 直接整单拒绝（`CHANGE_NOT_ALLOWED`）；不逐行部分成功 | `_load_order` 后置校验 |
| Transform / Delta? | delta 键 ∩ 步骤 `change` 声明 → 受影响步集合（`affected_steps`） | 读 `definition_snapshot`（D21：`tasks.meta` 不参与判定） |
| Hold Current Task | 对受影响步的**当前任务**挂 `change_in_progress` hold（D12 保留码） | 复用 P1-A |
| 二次校验（26D「revision 创建 + 提交各校验一次」） | hold 落库后**再读一次单头**；已关闭/取消 → 撤销本次 hold 并 `CHANGE_NOT_ALLOWED`（`details.stage=after_hold`），不对已关单下发补偿 | `apply_change` ③.5 |
| Merge / Compensate | `on_update_action`（默认 FIFO）逐受影响步；整单取消用 `on_cancel_action` **LIFO** | BO action 通道（不直写对象） |
| Send Update | 补偿完成 → 释放 hold（`blocked→in_progress`，状态从库重读）→ `advance_run` | 复用 P1-A 释放 |
| 承载不了 | 旧 run 写 `meta.superseded_by=<new_run_id>`（**不伪造 cancelled**，见 D22）+ `start_for_order(replan=True)` 起新 run（新 `idempotency_key`），并更新 `fulfillment_orders.workflow_run_id` 单写锚点 | `rebuild_link` 同路径 |

### 7.2 硬约束

- **补偿中不可 hold**（cite:35）：`change_in_progress` 自身例外；外部 hold 在补偿窗口内被拒绝（§4.4）。
- **换 key 不原地改**：旧 run 只收尾（任务 `cancelled`，原因 `CHANGE_REPLAN`），新 run 新 `workflow_version`。
- 失败出口：对端拒绝（如已发运）→ 回执 `CHANGE_REJECTED_BY_FULFILLMENT`，保持 hold 由人工决定「退货 / 忽略变更」；**不静默放过**。
- **留痕**：成功 / 拒绝各写一条 `change_events`（`orchestration_change_applied` / `orchestration_change_rejected`，`ChangeEventEmitter` fail-open），记录 delta、受影响步、补偿结果与失败阶段（`after_hold` / `compensation`）——响应体之外仍可审计。

---

## 8. P1-E 动作注册迁 YAML（F4 收尾）

| 现状 | 目标 |
|---|---|
| `meta/services/fulfillment_action_registrations.py:40-44` 的 `BUSINESS_ACTION_IDS`（9 条代码注册） | 删除清单；9 个 `action_runtime` 块写入 `meta/schemas/fulfillment_order_line.yaml`（与已有 2 条 YAML 声明同构） |
| 代码侧注册即实现 | 只留 `HANDLERS = {id: fn}` 实现表；loader 按 YAML 声明解析后绑定 |

- 新增 lint 测试：YAML `action_runtime` 的每个 `action_id` ∈ `HANDLERS`（或平台内置动作白名单）；`BUSINESS_ACTION_IDS` 不得再出现（防回潮）。
- 风险控制：迁移期间若某 id 在 `publish_workflow` 的 `_assert_actions_registered` 失败，说明漏迁 —— 以加载期报错暴露，不静默兜底。

---

## 9. 测试矩阵

| 层 | 用例 | 断言要点 |
|---|---|---|
| 元数据 | `test_fulfillment_orchestration_p1_metadata.py` | `holds` 校验（step 不存在 / 非 bool / 保留码冲突）；`wait` 校验（非 webhook / 未白名单 / ttl 越界）；节点 `meta.hold_codes` 盖章正确 |
| P1-A | `test_step_hold_dispatch.py` | 三态各一条：pending 不提升；ready 拒绝 claim（409）；in_progress 依 `stop_in_progress` 分别置 blocked / 仅记录；done 仅记录；释放后 `blocked→in_progress` + pending 重新提升；补偿任务拒绝挂 hold |
| P1-B | `test_work_order_completion_tolerance.py` | percent 容差内放行关单 + 事件留痕；超容差仍阻断；qty 覆盖 percent；零容差 = 现状回归；`undercompleted` 派生值正确 |
| P1-C（D17 降级） | `test_shipment_advice.py` | `record_carrier_advice` 写回执字段；`advice_expected_at = ship 完成时间 + YAML 声明的 N`；未声明 `followup` 时**不输出**该字段；`advice_overdue` 只做展示、**不进** `jeopardy()` |
| P1-D | `test_orchestration_change.py` | closed 单整单拒绝；delta 影响步正确；hold→补偿→释放顺序；取消走 LIFO；换 key = 旧 run `meta.superseded_by` + 新 run `r2`；对端拒绝不改状态 |
| P1 自审护栏（D20-D24） | `test_orchestration_ssot_guards.py` | ① generic `/tasks/<id>/hold` 默认 `mode=record`，不阻断 in_progress；② YAML 申请落 `mode=stop`，且改 YAML 后**在途单**行为不变（引擎读事件不读 YAML）；③ `apply_change` 只读 `definition_snapshot`（往 `tasks.meta.change` 塞值不生效）；④ replan 后旧 run 有 `superseded_by`、`orchestration_progress` 报 `replaced`（不计 done/failed）、新 run key = `fulfillment_order:<id>:r2`；⑤ `_assert_actions_registered` 判定源为 YAML 集合（删代码清单后仍可发布） |
| P2 backlog（不在 P1） | `test_orchestration_wait_advice.py` | 派发建等待单（ttl 正确）；回执 → done → 后续步提升；超时 → jeopardy=high + 派生人工任务 + 不 failed |
| 回归 | `--file` 既有 wiring 25 例 + fulfillment 目录 140 例 | 全绿（P1 不得改变 P0 口径） |

---

## 10. 验收标准（DoD）

1. hold 声明只改 YAML 即可生效（不碰代码），三态行为与 §4.2 表逐条一致。
2. 业务 handler 中**零** `if hold` 判断（lint/grep 断言）。
3. 容差参数在控制参数表可配（值可从 UI/接口改），改值后关单判定随之变化；发运闸口行为不变（D9 回归用例）。
4. 回执：`record_carrier_advice` 动作可用，`orchestration_progress()` 能给出 `advice_expected_at` / `advice_overdue`（wait 步端到端不在 P1 验收范围，见 D17）。
5. 变更：`change.*` 从「只落库」变为「有消费方」，六步顺序有测试断言；换 key 后旧 run 快照不被修改。
6. F4：`BUSINESS_ACTION_IDS` 删除，YAML 为唯一注册事实，lint 测试通过。
7. 全量回归：wiring / fulfillment / sales 编排 / app_builder 全绿（命令：`python d:\filework\test.py --file <path>`）。
8. 单一事实源自审的 5 条护栏（§14 的 D20-D24）有测试兜底：`test_orchestration_ssot_guards.py` 全绿，且 `tasks.meta` 中 grep 不到声明副本（`change` / `hold_codes` 只来自 run 启动快照）。

---

## 11. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| 引擎判定 hold 影响其它工作流 | 非履约任务被误拦 | 判定只依赖 `tasks.meta.hold_codes`（仅履约模板节点会有），空 meta 直接放行；回归含任务目录 |
| `blocked` 状态被 SLA/收件箱误当作失败 | 指标失真 | `blocked` 已在 `_RUNNING`（E4）；补一条统计口径测试，明确 blocked 不计超时失败 |
| 容差放行导致关单后又来入库 | 数量口径倾斜 | D10 明确关单终态 + 事件留痕；后续补完工走重开（P2） |
| 等待步引入后 run 长期不结束 | 在途 run 堆积 | `jeopardy=high` + 人工任务 + 进度视图 `remaining_minutes`；不自动 failed |
| 变更补偿调外部系统卡住（Change Pending，cite:13） | 单据停在中途 | hold 保留、回执明确，人工出口（退货/忽略）；不在补偿里做重试风暴 |
| 迁 YAML 漏动作 | `publish_workflow` 加载期报错 | 以报错暴露（D13），不兜底；lint 测试兜底 |

回滚：P1-A/C/D 均为新增模块 + YAML 段，删除声明即回退（无表结构变更）；P1-B 回滚 = 参数置 0（等价现状）。

---

## 12. 里程碑与文件清单

| 里程碑 | 内容 | 文件 | 前置 |
|---|---|---|---|
| **P1-1** | 步骤级 hold | 改 `meta/schemas/fulfillment_orchestration.yaml`（`holds:`）、`fulfillment_templates.py`（校验 + 盖章）、**`meta/core/task_hold.py`（`hold_task(mode='stop'\|'record')`，D20）**、`meta/core/workflow_engine.py`（提升前拦截，只读事件）、`meta/core/task_assignment.py` + `task_executor_adapter.py`（派发前拦截）、`meta/services/fulfillment_orchestration_service.py`（apply/release/view）、`meta/api/fulfillment_orchestration_api.py`（2 端点）、**`meta/api/task_inbox_api.py`（generic 端点显式传 `mode='record'`）**；新增 `test_step_hold_dispatch.py` | P1 评审 |
| **P1-2** | 欠产容差 | 新增 `meta/migrations/v544__work_order_completion_tolerance.py`；改 `meta/config/bo_seed_requirements.yaml`、`meta/services/work_order_completion.py`（`completion_tolerance`）、`meta/services/work_order_closure_service.py`（**只产候选 reason，放行判定走 `gate_decision(context='close')`，D23**）；新增 `test_work_order_completion_tolerance.py` | 无 |
| **P1-3**（降级，D17） | 承运商回执登记 | 改 `meta/schemas/shipment.yaml`（`record_carrier_advice` 动作 + **`followup.expect_advice_within_hours` 声明，D24**）、新增 `meta/services/shipment_advice_actions.py`、`fulfillment_orchestration_service.py`（`advice_expected_at` / `advice_overdue` 派生，不入 `jeopardy()`）；新增 `test_shipment_advice.py`；`wait_events:` / webhook wait / `task_async_wait_sweep` **推迟 P2** | 无（与 P1-2 并行） |
| **P1-4** | 变更三分支 | 改 `fulfillment_orchestration_service.py`（`apply_change` + **replan：旧 run 写 `meta.superseded_by`、新 run key `r<n>`，D22**）、`fulfillment_orchestration_api.py`（1 端点）、`fulfillment_orchestration.yaml`（步骤 `change` 补全）；`tasks.meta` **禁止**承载声明副本（D21）；新增 `test_orchestration_change.py` | P1-1 |
| **P1-5** | 动作注册迁 YAML（F4） | 改 `fulfillment_action_registrations.py`（删清单、留 HANDLERS）、`meta/schemas/fulfillment_order_line.yaml`（9 块声明）、**`meta/core/workflow_store.py`（`_assert_actions_registered` 判定源 = YAML 集合，F15）**；新增 lint 测试；迁移 `v545`（若需清理旧行） | 无（可与 P1-2 并行） |

---

## 13. 依赖与引用

- 上游口径不变：一单一个 run（D1）、`task_templates.meta` 承载步骤元数据（D4）、编排单向只读（D6）、`orchestration_progress()` 为唯一进度口径（§6.6）。
- 研究依据：§13.1（三态/释放/补偿互斥，cite:9/34/35）、§13.2（六步/compensation pattern/Change Pending，cite:36/13）、§13.3（容差语义与 `UnderCompletedFlag`，cite:37/38）、§13.4（wait 步无官方超时条款，cite:14/15）。
- 决议（2026-12-12 已拍板，见 §3.1）：
  1. `holds:` 放 YAML 顶层（D14）。
  2. 同维度**不允许**两种 basis 并存，冲突即报错（D15）。
  3. wait 步整体推迟 P2，P1 只做回执登记 + 超期风险（D17）。
  4. 接受「关单后不可补完工」偏离，加两条护栏（D18）。
- 自审修正（v0.2，见 §14）：D20 hold 模式随事件落盘；D21 变更只读 run snapshot；D22 `superseded_by` + `r<n>` key；D23 关单放行唯一走 `gate_decision(context='close')`；D24 回执阈值由 YAML `followup` 声明。V9（`resolve_many` 维度语义取证）是 D15 定稿前置。
- backlog：重开工单 / 反向补完工（D18）；wait 步 + `task_async_wait_sweep`（D17 升级条件触发）。

---

## 14. 单一事实源与元数据驱动审视（v0.2，2026-12-12）

> 审视口径沿用上游 §4 总原则：**一个事实只允许「一个可写真源 + N 个只读派生」**；派生只能由真源单向生成，且必须有重建口径。本行是对本 spec 自身的审计结果（F9 起，接上游 F1-F8）。

### 14.1 违规与修正

| # | 违规（本 spec 原文） | 事实被写了几次 | 修正（已定） |
|---|---|---|---|
| **F9（高）** | `stop_in_progress` 在编排服务（§4.2 分派）与引擎（§4.3 拦截）各判一次；generic `/tasks/<id>/hold` 写入的 hold 无该属性，引擎无法区分 `record_only` | 2（YAML + 代码） + 1 个绕过入口 | **D20**：`stop_in_progress` 随**事件**落盘（`hold_task(mode='stop'|'record')`），引擎只读事件；YAML 仅在申请时把声明翻译成事件属性。唯一真源 = hold 事件 |
| **F10（高）** | 变更读 `definition_snapshot` **与** `tasks.meta.change` 两处 | 2 | **D21**：只读 `definition_snapshot`（run 级不可变快照）；`tasks.meta` 只承载运行态（`compensating` / `wait_token` / `jeopardy`），**禁止**承载声明副本 |
| **F11（高）** | 「结束旧 run（`run_status=cancelled`）」不可表达：`workflow_runs` 无状态列，任务全 cancel ⇒ 派生为 `done`（假完成）；且 replan 未交代 `workflow_run_id` 锚点归属 | 0（不存在的状态） | **D22**：`workflow_runs.meta.superseded_by=<new_run_id>`，`orchestration_progress` 视其为 `replaced`（不计 done/failed）；replan 仍走 `FulfillmentOrchestrationService` 单写锚点；`idempotency_key='fulfillment_order:<id>:r<n>'`；V5 lint 扩到 replan |
| **F12（中）** | 关单阻断的**规则名**（`asset_rule_codes`）/ **阈值**（control_parameter）/ **行为**（closure 内联 `within`）分三处 | 3 | **D23**：closure 只产候选 reason；放行判定唯一走 `gate_decision(context='close')`（§5.2 唯一口径） |
| **F13（中）** | hold 申请与声明无交叉校验；若用「当前 YAML」校验在途单，改 YAML 会让老单 hold 错位；`change_in_progress` 是代码保留码，不在 YAML | 2（代码 + YAML） | 校验源 = **run snapshot**（§4.4 已补）；`change_in_progress` 必须写进 YAML `holds:` 并标 `system: true`（唯一真源不破例） |
| **F14（中）** | `advice_expected_at` 由 `planning.lead_time` 推导错误（lead_time 相对启动，非相对发运完成）；不声明则只能代码写死阈值 | 1（代码常量） | **D24**：`ship.followup.expect_advice_within_hours` 为唯一声明源；`advice_expected_at = ship 完成时间 + N`；无声明不输出字段 |
| **F15（中）** | `_assert_actions_registered` 若仍读代码清单，迁 YAML 后就是双真源 | 2 | 判定源 = 节点引用 ⊆ YAML `action_runtime` 声明集合；`HANDLERS` 只做实现绑定（D13 补充） |
| **F16（低）** | 审计事件被当当前值读；`advice_overdue` 若进 jeopardy 就与 M2 的 YAML 阈值形成两个风险口径 | 潜在 2 | 两条禁令：`work_order_undercompleted` 是**时点快照**，视图不得读它算当前欠产；`advice_overdue` 只做展示/提醒，**不进 `jeopardy()`**（风险阈值唯一源 = YAML + §6.6 函数） |
| **F17（低）** | 派生副本（`tasks.meta.hold_codes` / `planning` / `change`）无重建口径 | 0（未声明） | 明确：这些是 run 启动时的**不可变快照**，重建 = 起新 run，不提供原地 patch（与上游 F3 的 `rebuild` 口径区分） |
| **F18（低）** | D15 的「维度由具体到宽取第一条」未取证 `resolve_many` 是否本就如此 | — | **V9**（实现前验证）：若 resolver 只支持「精确维度匹配 + 默认值回落」，则 D15 收敛为「一期单配置 + 精确维度」，不做特异性层叠 |

### 14.2 审视通过项（不改）

| 项 | 为什么成立 |
|---|---|
| hold 状态 = append-only 事件 + `task_hold_current` 派生视图 | 唯一可写真源；视图可 `rebuild_hold_view` 重建（E1） |
| `undercompleted` / `tolerance` 不落列 | 真源是「完工量 − 计划量 vs 参数」，列化即第二事实 |
| 容差参数走 control_parameters | 唯一可写配置；`completion_tolerance()` 是唯一口径函数 |
| 模板/步骤/hold/wait 声明只在 YAML，DB 只存只读快照 | 与上游 F1 一致；快照不可手改 |
| 编排只写 `workflow_runs` / `tasks` / `change_events` | D6 单向只读，业务状态仍归各对象状态机 |
| `orchestration_progress()` 是进度/hold/回执视图的唯一出口 | F5 单一口径，API 只透传 |