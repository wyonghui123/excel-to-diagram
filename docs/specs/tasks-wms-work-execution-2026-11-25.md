# 作业层实现任务（A1–A15 · B1–B5 · C1–C6 · D1–D6）

> 依据：`spec-wms-work-execution-impl-2026-11-23.md`（下称「本规格」）——§0 前提、§2 对象、§4 事务、§6 状态机、§7 迁移、§8 AC、§9 分期、§10 单一事实、§12 运输、§13 补遗与实施顺序。
> 范围：作业层（`task` 改造、`warehouse_task`、`task_exception`、`task_group`、`wave` / `wave_line`、`transport_handover`、`task_kind_profile`）。主数据不在本册（见 `spec-wms-masterdata-foundation-impl-2026-11-23.md`）。
> 执行约束：不 commit 主工作树；测试唯一入口 `python d:\filework\test.py`；**不手改** `meta/schemas/generated_schema.sql` / `.schema_version.json`（只由生成命令改写）；不动他人文件（`work_order.yaml` 等）。
> 定义来源：本规格 §13.4 只给了 ID 序列、无定义表。A10–A15 / B5 沿用 §13.1 原文语义；A1–A9 按 §2 / §4 / §6 / §7 / §10 反推；**B1–B4、C1–C6、D1–D6 本规格无定义**，按 §4.2 / §12 / §9 反推并标 `[反推]`，需确认粒度（见 §7）。

---

## 0. 现状基线与执行契约

### 0.1 基线（2026-11-25 核查）

| 项 | 现状 |
|---|---|
| 已有对象 | `task.yaml`（11 态 + `deps` / `line_refs` / `doc_ref*`，`skip_generic_api`）、`task_event.yaml`、`task_template.yaml`、`hu_transaction.yaml`、`inventory_reservation.yaml`、`inventory_count_line.yaml`、`inventory_transaction.yaml` |
| 缺失对象 | `warehouse_task` / `task_exception` / `task_group` / `wave` / `wave_line` / `transport_handover` / `task_kind_profile` **全部无 YAML → 作业层 P1 零落地** |
| `task` 现状 | 无 `task_kind` / `group_id` / `group_seq` |
| 过账能力 | `inventory_posting_service.post()` 已支持批量分录、`(source_event_key, source_line_id)` 幂等、`transfer_group_id` → **A8 直接复用，不新建过账引擎** |
| 事务类型字典 | `inventory_transaction.transaction_type_id` → `inventory_transaction_types` 字典表（`v201` CHECK：category ∈ receipt/issue/transfer/adjustment）；**现有码无 `MOVE_OUT/MOVE_IN/STS_OUT/STS_IN`**，调整用 `ADJ_INCREASE/ADJ_DECREASE`（见 TS-1/TS-3/TS-4） |
| 已闭环接缝 | MES 阶段三 T16–T20：`operation_status_projection.recompute()`（XD-6）、`deps` 串行物化（XD-7）、`workflow_engine.advance_doc()`、LINT-8 |
| 迁移位次 | 现最大 `v366`；本册迁移自 `v367` 顺延 |

### 0.2 允许 / 禁止

| 类型 | 内容 |
|---|---|
| 新建 | `meta/schemas/{warehouse_task,task_exception,task_group,wave,wave_line,transport_handover,task_kind_profile}.yaml`；`meta/migrations/v367+__*.py`；`meta/services/work_execution_service.py`；`meta/tests/test_wms_work_execution.py` |
| 修改 | `meta/schemas/task.yaml`（仅 3 字段 + 2 索引）；`meta/core/guard_registry.py`（**只追加**作业层守卫）；`meta/tools/schema_lint_baseline.json`（仅本册新增字段，且不进 `PROTECTED_KEYS`） |
| 生成物 | `generated_schema.sql`、`.schema_version.json`、租户表清单（只由生成命令改写） |
| 禁止 | 建 `pick_task` / `move_task` / `pack_task` / `wms_load` / `wms_unload` / `stop` 表 / `wave_template` 表；改 `task.type` 语义；给 `warehouse_task` 加 `status` / `org_id` / `warehouse_id` / `confirmed_qty` / `confirmed_at`；给 `wave_line` 加 `qty_allocated` / `status`；给 `task_group` 加 `total_count` / `completed_count`；用 `task.inputs` 承载源位/目标位/物料/数量 |

### 0.3 完成判据（每任务通用）

1. `python -m meta.tools.sync_schema --check --against snapshot` → 0 漂移。
2. `python -m meta.tools.schema_lint` → 0 违规（新增字段不得靠 baseline 豁免；确需豁免须写理由）。
3. `python d:\filework\test.py --file meta/tests/test_wms_work_execution.py` 全绿，用例名带 AC / EX 编号。
4. 不手改生成物、不动他人文件、不 commit。

---

## 1. 分期与顺序

| 期 | 任务序列 | 门禁 |
|---|---|---|
| P1 核心 | `A1 → A3 → A4 → A2 → A5 → A6 → A7 → A8 → A9`（A12 / A13 随 A8） | AC-01–AC-12、AC-16–AC-20（按 §7 修订口径）可测 |
| P1.5 接缝 | `A10`、`A15`、`B1–B4`（可与 C 并行） | AC-08、AC-13–AC-15 可测 |
| P2 运输 | `C1 → C2 → C3 → C4 → C5 → C6` | §12 F1–F4、R1–R5 全流程 |
| P2 扩展域 | `B5`、`D1–D6` | 生产 / 服务 / 资产 / 采集 / 依赖 |

**顺序理由**（§13.4）：先 `task`（A1）与派工包（A3）、物理事实（A4）、异常（A2），再波次（A5/A6），再月台事实（A7），最后事务（A8）与行为收敛（A9）——事务必须有 `warehouse_task` 与 `task_group` 才能定位来源、配对和派工归属。

**关于 §9 的 P0**：P0 是「`task.inputs` 过渡承载 + MOVE 对」的过渡态，本册不单列任务：A1–A9 直接按 P1 口径落地；`task.inputs` 只作为 W-15 / EX-16 的**负向验收**。若要保留 P0 演示链，只走 A3 + A4 + A8 的最小闭环，不另建表。

### 1.1 制造类型 × 作业层承载（研究已做，此处只补映射）

> 研究源：[跨行业 MES 主数据研究](file:///d:/filework/excel-to-diagram/docs/specs/research-mes-process-crossindustry-2026-11-24.md)、[MES 主数据规格 §0.1 适用行业与边界](file:///d:/filework/excel-to-diagram/docs/specs/spec-mes-masterdata-2026-11-24.md)。**不重复行业表**，只写作业层的后果。

| 制造类型 | 主数据承载 | 作业层承载 | 作业层缺口 / 处置 |
|---|---|---|---|
| 离散装配·加工 | routing + 工序 | `production_operation` → `production_task`（D1）+ `ISSUE_TO_WO / RCV_WO` | 无 |
| 流程（化工/食品/医药） | `definition_kind=recipe` + `operation_parameter` + 批次属性 | 同上；参数采集走 D4 `measurement_record` | **联产品/副产品报工**：主数据 `work_definition_operation_output.output_type` 已有 `product / co_product / by_product`，但报工按 task 三量 → D2 必须按 output 行报工（TS-6） |
| 混合（前段流程 + 后段装配） | recipe + routing 同表不同 kind | 任务由 op 生成，作业层不区分 kind | D2 加一条混合工艺验收 |
| 大批量重复制造 | `work_unit / station` | `production_dispatch` 派工包 | takt / 无工单连续生产 = P3 触发项，**只登记不实现** |
| 项目型 / ETO | 项目号 / WBS 不在主数据 | XD-7 `project_task` 桥接 + `deps` 串行链（MES T17/T20 已闭环） | WBS 仅 `doc_ref / line_refs` 弱引用，边界 = 订单层 |
| 流程网络（分叉/汇合/回流） | P3 `operation_dependency`（FS/SS/FF/SF） | XD-7 只物化串行 `deps` | D6 预留「deps 来自图」扩展点；P1 串行即权威 |
| 推式 / 拉式（倒冲） | `supply_type = push / pull`（MES T3a） | §4.2 只写 `ISSUE_TO_WO`，未分推拉 | **D2 补规则**：`pull` 由报工触发自动倒冲，`push` 才生成领料任务 |
| 批次放行 / eBR / SPC | 批次属性 EAV | `wms_inspection` → `STS_*`（P2） | **明确不做**：放行决策归 QMS，作业层只回链 |

**结论**：制造类型差异**不新增 task_kind**（§0 前提 1）；差异全部落在「主数据 kind + profile 配置 + 报工/过账口径」三处。本册据此只改 D1/D2/D6 三处，不动对象模型。

---

## 2. 阶段一：P1 核心（A1–A9）

| ID | 任务 | 前置 | 产物 | 验收 |
|---|---|---|---|---|
| A1 | `task` 改造 + 枚举 + 索引（**含 `origin_key` 唯一**，§14.1-S3） | — | `task.yaml` | EX-01、AC-11 |
| A3 | `task_group` 派工包（含运输扩展，含 M10） | A1 | `task_group.yaml` | EX-14、EX-24、AC-08 |
| A4 | `warehouse_task` 物理事实（1:1） | A1、A3 | `warehouse_task.yaml` | EX-02/03/05/06/15/18/23/26、AC-09 |
| A2 | `task_exception` 异常 | A4 | `task_exception.yaml` | EX-12、EX-19、AC-04 |
| A5 | `wave` / `wave_line` | A2、A3 | `wave.yaml`、`wave_line.yaml` | EX-10、EX-17、S4 |
| A6 | 波次模板字段零残留（**A11 并入**） | A5 | — | 无 `wave_template_id`、无悬空 value_help |
| A7 | `transport_handover` 月台事实 | A4 | `transport_handover.yaml` | EX-28（yaml）、AC-16–AC-20 见 C 系列 |
| A8 | 移动类确认与事务映射（**A12/A13 同期**） | A4、A5、A7 | `work_execution_service.py`、`v367+` | EX-07/08/18、AC-01/02/03/12 |
| A9 | `task_kind_profile` + 读时视图 + 开关 + 动作权限 | A1–A8 | `task_kind_profile.yaml`、视图 | EX-16、AC-08/10/11 |

### A1 `task` 改造（前置门禁）

**范围**：§2.1 + M1 + M4。

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `task_kind` | string(40) | 是 | 作业动作；空 = 非作业任务（审批/自动化）。**不改 `task.type`** |
| `group_id` | integer | 是 | `task_group.id`，弱引用 |
| `group_seq` | integer | 是 | 组内顺序（`transport_trip` 的停靠顺序） |

- [x] 按 §2.1 全量登记 `task_kind` 枚举 **13 值**（含 P2 `service_visit`；启用由 A9 `task_kind_profile.phase` 控制，不靠删枚举值）。
- [x] 索引 `idx_tasks_kind_status (task_kind, status)`、`idx_tasks_group_seq (group_id, group_seq)`。
- [x] M1：三列全部可空、**不回填**历史行；不动 `deps` / `line_refs` / `doc_ref*` / 11 态。

**验收**：EX-01（非空值必须命中枚举，yaml + 服务双校验）；AC-11（审批/自动化任务 `task_kind` 为空且无 WMS 字段）；M1 可空不回填。

### A3 `task_group` 派工包

**范围**：§2.4 + §6.2 + M10。

- [x] 按 §2.4 全量建字段（`group_no` 唯一）；索引 `(group_type, status)`、`(work_area_id, status)`、`(executor_assignee, status)`。
- [x] `group_type` 一次登记 **8 值**（含 `transport_trip` / `load_batch`；P2 `service_dispatch` 一并登记、由 `phase` 控制启用），等价 M10 一次落地；`executor_resource_id` 同时落地。
- [x] **按 §13.2 S1 执行**：`transport_trip` 组**不写**车/司机（只读 `freight_order.vehicle_resource_id`）；`executor_resource_id` 仅用于非运输批次 —— B2 `TaskGroupService.assign` 已做服务级校验（`TASK_GROUP_RESOURCE_NOT_ALLOWED`）。
- [x] 不存 `total_count / completed_count`（EX-14）；不存任务状态副本；`closed` = 派工关闭（W-05），不代表任务完成。
- [x] 状态机 `draft → released → assigned → in_progress → closed`，任意非终态 → `cancelled`；五动作已由 B2 `TaskGroupService` 落地（含 `released_at` / `closed_at` 与 EX-24 作业区校验）。

**验收**：EX-14（无计数字段）、EX-24（`work_area_id` 属 `org_id` 可见单仓）、AC-08（进度读时聚合）。

### A4 `warehouse_task` 物理事实

**范围**：§2.2 + §4.1 + M2。

- [x] 按 §2.2 全量建字段；唯一键 `task_id`；索引 7 条（`wave_id` / `wave_line_id` / `reservation_id` / `from_location_id` / `to_location_id` / `hu_id` / `work_area_id`）。
- [x] 快照 `qty / batch_id / stock_status` 创建后只读（W-06 / EX-15）；确认不一致 → 任务失败，**不回写快照**。
- [x] 不存 `status` / `warehouse_id` / `org_id` / `confirmed_qty` / `confirmed_at` / 冗余名称（W-01 / W-02 / W-13）。
- [x] `work_area_id` 语义 = 派工区，源/目标所属区由库位派生（SOT-E18）；非空时同仓（EX-23）；非移动类不得有作业区（EX-26）—— **EX-26 已由 EX-13 覆盖**；EX-23 已由 `WorkExecutionService._assert_work_area_warehouse`（确认入口沿库位父链校验，`TASK_WORK_AREA_MISMATCH`）覆盖，`test_task_exception_case.py` 正反例通过。
- [x] 只有移动类建 WT；非移动类建 WT 必须被拒（EX-02 / EX-13，服务 `TASK_WT_REQUIRED` / `TASK_WT_NOT_ALLOWED`）。

**验收**：EX-03 / EX-05 / EX-06 / EX-18 / EX-23 / EX-26；AC-09（跨组织移动被拒，提示走调拨）。

### A2 `task_exception` 异常

**范围**：§2.3 + §6.4 + M4。

- [x] 按 §2.3 全量建字段；主键 `id`（供多态引用），唯一 `(task_id, seq)`；索引 `(exception_type, status)`、`(case_id)`。
- [x] 登记 `exception_type`（7）/ `status`（4）/ `resolution`（6）枚举；`reason_code` 已按 A10 改为共享 `value_help → reason_code`。
- [x] `expected_qty / actual_qty` = **不可变诊断快照**（W-10），不参与对账。
- [x] 关闭前 `resolution` 必填（EX-12 配套，open 异常阻塞 done）；`resolution='escalate_case'` ⇔ `case_id` 非空且 `status='escalated'`（EX-19）。
- [x] 异常不直接写账：数量后果归任务自身事务（开案/过账见 B4）。

**验收**：AC-04（短拣三分支：再分配 / 调账 / 释放预留）、EX-12、EX-19。

### A5 `wave` / `wave_line`

**范围**：§2.5 + §6.3。

- [x] 按 §2.5 全量建字段；`wave_no` 唯一，唯一 `(wave_id, line_no)`；索引 `(demand_object_type, demand_object_id)`、`(item_id)`。
- [x] **不建** `status='allocated'`（W-04）；`wave_line` **不建** `qty_allocated` / `status`（W-07）。
- [x] `demand_object_type` 三值白名单（yaml，EX-10）；`qty_requested` = 波次拆分决策，发布后只读且 ≤ 来源行未分配量（S4）—— 白名单已声明；S4 由 B1 `wave_allocation_service` 的剩余量计算 + `DEMAND_QTY_SOURCES['wave_line']` 上限守卫覆盖。
- [x] `allocate` 只写预留与任务，不写事务、不改 `wave.status`（§2.5）—— B1 `WaveAllocationService.allocate_wave`（预留 `wave_line_id` 唯一落点，任务 `origin_key` 去重）。

**验收**：EX-10、EX-17（波次任务不得同时写 `doc_ref`）、S4 超量发布被拒、表中无分配量/行状态列。

### A6 波次模板字段零残留（A11 并入）

- [x] A5 的 `wave` **不得含** `wave_template_id`；若草案引入则删除，不做兼容列。
- [x] `meta/` 与 `docs/` 中 `wave_template` 只允许出现在「P2 留待」说明里，无 `value_help` / 声明引用（无悬空目标）—— 已核查：`meta/` 0 处，`docs/` 仅 P2 说明。
- [x] 波次模板归 P2；届时独立 `wave_template` 对象，**不复用** `task_template`。
- [x] A11「删除 `wave.wave_template_id`」与本条是同一处改动，**不另立任务**。
- [x] **P2 细化已产出**（仅文档，不建表不写码）：见 [spec-wms-wave-template-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-wave-template-2026-11-26.md)——对象字段 / 模板→实例快照 / 保质期窗口（P3-5）/ 三段式 / 与 `task_template` 边界 / 迁移位次。
- [x] **已建表（2026-11-26）**：`wave_template.yaml` + `wave.yaml` 快照 6 列 + `WaveTemplateService.create_wave_from_template`（快照建 wave）+ `allocate_wave` 读 `allocation_mode` 快照（移除 payload.policy）。**剩余**：① 选单（`selection_rule_json` → 自动生成 wave_line）；② `allocate` 消费 `is_prefer_full_hu/is_clear_location`（现只读 allocation_mode）；③ 保质期窗口过滤（P3）。

**验收**：`Grep wave_template`（`meta/` + `docs/`）0 处声明引用；schema_lint 的 value_help 目标存在性校验 0 违规。

### A7 `transport_handover` 月台事实

**范围**：§2.8 + §12.5 + M9（P1 建表，P2 启用）。

- [x] 按 §2.8 全量建字段；唯一 `(doc_ref_type, doc_ref_id, handover_type, seq)`；索引 `(doc_ref_type, doc_ref_id)`、`(actual_vehicle_resource_id)`、`(actual_dock_resource_id)`、`(actual_start_at)`。
- [x] **无 `org_id`**、不进租户表；**无状态机**（追加式事实，`actual_start_at/end_at`）。
- [x] EX-28 在 yaml 声明（load/unload 时 `actual_start_at` 必填、`actual_end_at` 不早于 start）；EX-27 / EX-29 / EX-30 / EX-31 在 P2 启用时由服务实现。
- [x] 不写 `inventory_transaction` / `hu_transaction`，不改单据状态（SOT-E19/E21）。
- [x] P1 只交付：表 + 唯一键 + yaml 约束 + 「无事务写入」断言；**功能开关默认关闭**（A9）。

**验收**：P1 = 建表/唯一键/EX-28/无账断言；AC-16–AC-20 与 EX-27/29/30/31 随 C 系列（P2 启用）验收。

### A8 移动类确认与事务映射（A12 / A13 同期）

**范围**：§4.1–4.3 + M3 + EX-07 / EX-08 / EX-18 + §13.3-3/4。

- [x] **分流（按 §12.1 修订，原文 B′ 作废）**：跨库位移动 = N 对数量分录 + 1 条 HU `move`；同库位拆并只写 HU 事件。只有事件 = 余额失真、只有分录 = 容器轨迹缺失，均拒（EX-18 改口径）。
- [x] 散货配对：`transfer_group_id='task:{task_id}'`；`source_event_key='wms_task:{task_id}:confirm'` + `:out` / `:in`；`source_doc_type='warehouse_task'`、`source_doc_id=task_id`、`source_line_id=0`；两笔数量相等、方向相反、同组织/同状态/同段。
- [x] 复用 `inventory_posting_service.post()` 批量过账（自动幂等）；不新建过账引擎、不在服务内 UPDATE 余额。
- [x] M3（**先改事实源**）：`MOVE_OUT` / `MOVE_IN` 是 `inventory_transaction_types` 字典两行种子（`category=transfer`），`v371` 幂等插入（TS-1）。
- [x] **A12 确认幂等**：confirm 必填 `client_token`；以 `(source_doc_type, source_doc_id, source_event_key)` 查询判重（未加唯一约束），同一 token 重试返回原结果、不新增分录。
- [x] **A13 回链**：`wms_count` 必须 `doc_ref_type='inventory_count_line'`；`wms_inspection` 必须 `doc_ref_type='inspection'` 且 `doc_ref_id` 非空 —— 已在确认入口校验（`TASK_COUNT_LINE_MISSING` / `TASK_INSPECTION_REF_MISSING`，`test_task_exception_case.py` 覆盖检验负向）。
- [x] 完成钩子：移动类进入 `done` 前必须存在成对事务（HU 类 = 数量对 + 位置事件）（EX-08）；同一 `source_event_key` 重放返回原结果（EX-07）。
- [x] 非移动类结果落点不在本条（→ B3）。
- [x] **批次 / 序列号**（XD-4）：数量一致 + 主档存在/在库/当前位置校验（`TASK_SERIAL_MISMATCH` / `TASK_SERIAL_NOT_FOUND` / `TASK_SERIAL_STATUS_INVALID` / `TASK_SERIAL_LOCATION_MISMATCH`）；移动成功写 `serial_transactions`（`transfer_out` + `transfer_in`，`doc_type='warehouse_task'`）并更新 `serial_numbers.current_location_id`；散货确认行批次与 WT 快照不一致拒绝（`TASK_BATCH_MISMATCH`）。
- [x] `uom_conversion`：B1 建 WT 时 `uom_id = items.base_uom`（`_base_uom`），故 `base_qty = qty` 即精确值；当前唯一创建路径无需换算。若后续新增外来 WT 创建入口，须经 `UomQuantityService` 换算后再落 `base_qty`（已在实现注释标注）。

**验收**：AC-01（重复确认只有一对分录）、AC-02（拣货确认总余额不变）、AC-03（发运只减一次、重复被拒）、AC-12（事件键重放）；EX-07 / EX-08 / EX-18。AC-05 按 §12.1 正解验收（4 对分录 + 1 条 HU 事件）。

### A9 `task_kind_profile` + 读时视图 + 开关 + 动作权限

**范围**：§10.2 / §10.3 + M5 / M6 / M7。

- [x] 新建 `task_kind_profile.yaml`：§10.3 的 13 列，`kind` 唯一；`import_export.auto_crud: false` + 管理端动作（配置对象，禁止业务用户直改）。
- [x] 种子 **13 行**（§10.3 表）；`phase` / `enabled` 控制 P1/P2 与按仓启用；装卸**不设行**（`v371`）。
- [x] EX-16 创建校验：`requires_warehouse_task` 驱动 EX-02 / EX-13，`transaction_profile` 驱动 A8 分支 —— A8 的 `if kind in [...]` 收敛为查表（W-11 / W-12）。
- [x] 读时视图 `v_task_group_progress` / `v_wave_progress`（表内无计数字段，AC-08）（`v372`）。
- [x] M6 特性开关：全局 `ENABLE_WMS_WORK_EXECUTION` 默认关闭，关闭时拒绝确认/冲销 task_kind 非空任务（重放不受影响）；**按仓启用**由控制参数 `wms_work_execution_enabled`（`domain=platform`、`value_type=bool`、维度 `org_id`、默认 `false`）判定，全局关闭优先。**已交付**：`WorkExecutionService._assert_feature_enabled(task, wt)` 沿 `warehouse_task` 源/目标库位派生 org，参数未注册时沿用全局开关（兼容旧库）。
- [x] M5：`task_group` / `wave` / `task_exception` 的 read/list + 动作权限元数据（菜单入口见 A15）。
- [x] 不改 `task` 11 态；任务迁移落账仍同事务调 `operation_status_projection.recompute()`（XD-6），不得绕过（`_set_task_status` 内挂钩）。
- [x] 权限收敛证据：新增一行 `task_kind_profile` 即可启用新作业类型，**0 处代码分支改动**（单测证明）。

**验收**：EX-16 正反例；AC-08 / AC-10（Pack 不产生事务、不挂 WT）/ AC-11；新增 kind 0 代码改动用例。

---

## 3. 阶段一·补：A10–A15

| ID | 任务 | 期 | 要点 | 验收 |
|---|---|---|---|---|
| A10 | 共享 `reason_code` 字典 | P1.5 ✅ | 复用已落地的 `reason_code.yaml` + `v365` 种子（13 行）；`task_exception.reason_code` 与 `transport_handover.discrepancy_code` 均改 `value_help → reason_code`（scope = wms / transport / common，S5）；**禁止另立码表**。**已交付**：两处均 `type: bo / target_bo: reason_code`，`value_filter.scope__in` 分别取 wms+common / transport+common，schema_lint 全绿 | 两处 `value_help` 目标同为 `reason_code`；新增 scope/category ⊆ 枚举（LINT-8 口径） |
| A11 | 删除 `wave.wave_template_id` | P1 | **并入 A6**，不另立 | 见 A6 |
| A12 | 确认幂等键 | P1 | 随 A8 交付；confirm 必填 `client_token`，**直接作 `source_event_key`**，复用 `(source_event_key, source_line_id)` 唯一键，**不建幂等表**（§14.1-S1）；`load` / `unload` 同规则 | 同一 token 重试不产生第二条事务（AC-12） |
| A13 | 盘点/检验回链 | P1 | 随 A8 交付；`wms_count → inventory_count_line`、`wms_inspection → inspection`；只用 `doc_ref`，不进 JSON（§13.3-4） | 缺回链的确认被拒 |
| A14 | `task_dependency` | P2 | **并入 D6**，不另立；P1 只用 kind 规则 + `group_seq` | 见 D6 |
| A15 | 菜单与权限 | P1.5 ✅ | 任务看板 / 波次 / 异常菜单 + 权限码；`task`、`task_kind_profile` 等 `skip_auto_menu` 对象手写菜单项。**已交付**：`init_menu_permissions` 新增顶层分组 `warehouse-execution`（仓储作业）+ 子菜单 `wave-list` / `task_exception-list` / `task-board`（含 `required_permissions`）；权限码沿用 `derive_object_permissions`。**任务看板已实现（2026-11-26）**：后端 `/api/v1/task-board` 读时聚合端点（`task_kind` 筛选 + `warehouse_task` 联查 + 行级可见性，[spec-wms-task-board-ui-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-task-board-ui-2026-11-26.md)）+ 前端 `TaskBoard.vue`（`/task-board` 路由 + Tab + 状态筛选 + 物理事实列表 + 复用 `TaskDetailDrawer`） | 菜单可见性随权限码开关 |

---

## 4. 阶段二：P1.5 接缝（B1–B5）

> `[反推]`：本规格无 B1–B4 定义，以下按 §4.2 / §4.3 / §2.4 / §10.3 拆分；B5 沿用 §13.1 原文。

| ID | 任务 | 期 | 要点 | 验收 |
|---|---|---|---|---|
| B1 | 波次分配服务 `[反推]` ✅ | P1.5 | `allocate` = 选单 → 复用 `inventory_reservation_service` 建预留 → 建 `task` + `warehouse_task`（带 `wave_line_id` / `reservation_id`）；**不写事务、不改 `wave.status`**（SOT-E6 / E8）；已落地 `meta/services/wave_allocation_service.py`：FEFO/FIFO/LIFO + 暂存位派生 + `origin_key` 去重 + `sync_reservation` 补量 | 分配后 0 条 `inventory_transaction`；`wave_line` 无分配量列；EX-17 互斥；**预留↔任务可追溯**（TS-2 方案落地）；`test_wave_allocation_service.py` 11 通过 |
| B2 | 派工包动作与执行人继承 `[反推]` ✅ | P1.5 | 已落地 `meta/services/task_group_service.py`：`release / assign / start / close / cancel` 五动作（yaml 同口径）+ `released_at` / `closed_at`；执行人 `resolve_executor` 读时按 EX-09（task > group）解析，创建/派工**不复制**组值（W-09）；`close` 不动任务；assign 校验 EX-24（作业区同组织 + 挂仓上级位置）与 S1（transport_trip 不写执行资源） | AC-08（`v_task_group_progress` 读时聚合，`test_task_group_service.py` 15 通过）；任务执行人留空仍取组默认 |
| B3 | 非移动类结果落点 `[反推]` ✅ | P1.5 | 已落地 `v373`（`category` CHECK 扩 5 值 + `STS_OUT/STS_IN` 种子）与 `WorkExecutionService` 按 `result_profile` 分发：`wms_pack` 0 事务 0 WT 仅写 `task_events` 结果行；`wms_count` 回写盘点行、差异走 `ADJ_INCREASE / ADJ_DECREASE`；`wms_inspection` 状态变更写 `STS_OUT / STS_IN` 对；`acceptance` 结论写 `equipment_installation.commission_result`；`vas_operation` 按 `inventory_effect`（none/repack 0 事务，consume_produce `ISSUE_TO_WO / RCV_WO`） | AC-06 / AC-10 / AC-11；EX-13；`test_non_move_execution.py` 14 通过；AC-07 归 P2（`STS_*`） |
| B4 | 异常升级与案接缝 `[反推]` ✅ | P1.5 | 已落地 `v374`（`WMS_TASK_EXCEPTION`：`domain=quality`、`source_object_types=['task_exception']`、`allowed_action_codes` 6 值）+ `meta/services/case_executors/task_exception.py`（复用 quality 处置动作 + `adjust_qty` 差异过账，`source_doc_type='case_action'`）+ `WorkExecutionService.confirm_task / escalate_exception`（事务外预取号、异常↔案双向互指、复用未关闭案、显式 case_id 来源校验）；`quality_case_executors.ensure_registered` 参数化按案类型注册 | AC-13（现场闭环 0 案）、AC-14（双向互指 + 一次过账 + `case_action` 回链）、AC-15（重复升级复用案）；EX-19/20/21/22；`test_task_exception_case.py` 7 通过，回归 14 + 18 + 10 + 12 通过，schema_lint 全绿 |
| ✅ B5 | Pack 结果落点（**已建表，见 [spec-wms-pack-spec-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-pack-spec-2026-11-26.md)**） | P2（主数据册） | 归主数据册 P2：`pack_spec` / `pack_spec_line`（层级×数量×容器，SOT-E26）；**复用 `container_type` / `uom_conversion` / `handling_unit`，不重建**；补 `mixing_constraint`（混装约束）；`qty_per_parent`（装箱）与 `uom_conversion.factor`（账务换算）不得互相推导（SOT-E26 展开）；3D 装箱归 P3。**已建表（2026-11-26）**：`pack_spec.yaml` + `pack_spec_line.yaml`（schema_lint 全绿）；`wms_pack` 按 spec 装箱服务已落地（2026-11-27，见 spec §5.1） | 建表完成；装箱服务已落地（`test_pack_spec_execution.py` 5 通过）|

---

## 5. 阶段三：P2 运输执行（C1–C6）

> `[反推]`：按 §12.2 F1–F4、§12.4 R1–R5、§12.5–12.6 拆分；对象均已在本规格定义，不新增对象。

| ID | 任务 | 要点 | 验收 |
|---|---|---|---|
| C1 | `transport_appointment` ✅ | P2 建表（门 + 时段）；状态 `requested / confirmed / checked_in / completed / cancelled`；无预约到场允许（`appointment_id` 为空 + note）。**已交付**：`transport_appointment.yaml` + `v375` + `TransportAppointmentService`（reschedule/change_dock 留痕） | AC-18；改窗/改门留痕；不写 `task_exception`；`test_ac18/test_c1` 通过 |
| C2 | F1 入库卸货 ✅ | `handover(unload)` → 过账 `RECEIPT` → `task(wms_putaway)`；**卸货先于收货过账，上架任务后于过账**（§12.2 顺序约束）。**已交付**：`create_putaway_tasks`（unload + 收货事务 + 先后校验 + `origin_key` 幂等） | AC-16 / AC-17；过账前创建被拒（可弱化）；3 条用例通过 |
| C3 | F2 出库装车 ✅ | 波次/分配 → `pick` → `stage` → 复核 → `handover(load)` → 确认发运 `ISSUE` → POD；**装车不减压**；`wms_stage` 未完成不允许 load（§12.6-3 强约束）。**已交付**：`assert_load_allowed` + 外协封条校验 + 交接 0 事务 | AC-03；AC-19；`test_ac19/test_c3` 通过 |
| C4 | F3 仓间调拨 ✅ | 出库 `pick/stage` → `handover(load)` → 调拨发运 → `task_group(transport_trip)` 多停靠（`task.group_seq`）→ `handover(unload)` → 调拨收货 → `putaway`；**在途不建表**（调拨单状态 + 已发运未收货差额）；按 S1 不写车/司机。**已交付**：`create_transport_trip` 只挂接既有任务、`trip_stops` 按 `group_seq` 排序 | 多停靠顺序正确；`transport_handover` 无事务写入；`test_c4` 通过 |
| C5 | F4 厂内配送 + 逆向 ✅ | 配送：工单/领料需求 → `pick` → `transport_trip` 多点 → 投料确认（`wms_move/wms_stage`）→ `ISSUE_TO_WO`；逆向 R1–R5 复用 `return` 类单据 + `handover_type='return'`，R4 只变 HU 状态。**已交付**：`REVERSE_FLOWS` 映射 + return 交接（HU `shipped/in_transit → open`，0 数量事务） | R1–R5 落点与 §12.4 一致；R4 0 数量事务；`test_c5` 通过 |
| C6 | 运输异常分层与差异码 ✅ | §12.3 分层判据落地；`discrepancy_code` 共用 `reason_code`（scope=transport/common）；对账限定本表内（FO/stop 表未落地，不假依赖）。**已交付**：差异码域校验 + `reconcile_handovers` | AC-20（`doc_ref + handover_type + seq` 幂等）；对账差异可解释；`test_ac20/test_c6` 通过 |

---

## 6. 阶段四：P2 扩展域（D1–D6）

> `[反推]`：按 §2.6、§10.3、统一对象模型 P2 清单拆分。

| ID | 任务 | 要点 | 验收 |
|---|---|---|---|
| ✅ D1 | `production_task` 建表 | 已落地：`production_task.yaml` + `production_task_output.yaml` + `work_definition.batch_policy`（v377）；服务 `production_reporting_service.create_production_task`（快照批次策略）/ `recompute_operation_qty`（投影）；`resource_group_id`，无 `work_center_id` | ✅ 三量 = output 行合计且可重算（`recompute_header` 零漂移）；无 `work_center_id`；入库回链 `source_doc_type='production_task_output'` + `source_line_id=output_line_id`（G6）；成品序列落 `serial_transactions`（G3，J4）；用例 `test_d1_*` 3 例 |
| ✅ D2 | 生产报工 | 已落地：三量分列 + `scrap_reason_code` + `disposition`；`pull` 报工自动倒冲 `ISSUE_TO_WO`，`push` 不自动领料；`wo_pair` 任务禁止走通用确认（`TASK_USE_PRODUCTION_REPORTING`）；批次策略 own_each/same_number_as_primary/none；报工同事务重算工序状态投影（XD-6）、同产出行重复报工拒绝、返工事务用独立事件键；报工可带 `measurements` → `measurement_records`（检验绑定强制采集）；`reverse_to_ready` 回 WIP 不过账且不得同时结单；`qty_rejected>0` 必须给处置；返工任务 `source_task_id` 回链原单（v379） | ✅ `test_d2_*` 11 例 + 守卫 1 例：报废原因必填、返工必写目标批且过账、pull 倒冲 2×10、序列号条数校验并落 `serial_transactions`、同产出行合格+返工两笔事务、重复报工 `PRODUCTION_OUTPUT_ALREADY_REPORTED`、open 异常阻断完成（EX-12）、转回可用 0 事务且与完成互斥、检验绑定强制采集并回链 `work_order_operation`、处置必填、返工来源校验 |
| ✅ D3 | `service_visit` 上门 | 已落地：`RESULT_LANDING['service_result']='_confirm_service_visit'`；备件只写 `ISSUE_TO_WO`；`v378` 幂等启用 profile；无 WT | ✅ 备件账正确；`warehouse_tasks` 0；同 token 重放不重复出账（`test_d3_*` 2 例） |
| ✅ D4 | `data_collection` + 检验强制采集 | 已落地：`_confirm_measurement` 写 `measurement_records`（`source='INSPECTION'`、`source_ref='inspection_line:<id>'`）；`inspection_line` 无读数 → `TASK_MEASUREMENT_REQUIRED`；`inspection` 改状态仍走 STS 对 | ✅ 回链检验行；任务不复制结论；`test_d4_*` 3 例（采集 / 强制采集 / STS 回归） |
| ✅ D5 | 资产作业 | 已落地：`asset_task.yaml` + `asset_task_service.confirm`（更新 `equipment.location_id` / `retired`）；1:1；**不写库存事务、不建 WT** | ✅ 位置/保管人事实唯一；`inventory_transactions` 0；缺事实行 → `ASSET_TASK_NOT_FOUND`（`test_d5_*` 2 例） |
| ✅ D6 | 任务依赖与路径优化（**A14 并入**） | 已落地：`task_dependency.yaml` + `task_dependency_service`（自环/环路校验、加边即物化 FS 到 `tasks.deps`、`can_start` 门控）；P2 只物化 FS；**未加** `warehouse_task.sequence_no`（W-03）；P3 换源不改表 | ✅ `test_d6_*` 2 例：FS 物化 = `[{task_id, when:'done'}]`、前置未完成不可开始、环路被拒、`warehouse_tasks` 无 `sequence_no` |

---

## 7. 待确认 / 需回写规格

| # | 事项 | 建议 |
|---|---|---|
| 1 | **AC-05 与 §4.1 B′ 冲突**：AC-05 要求「含 2 物料 + 2 批次的 HU 产生 4 对分录」，但 B′ 规定有 HU 只写位置事件 | **已定（§12.1）：AC-05 原文正确、B′ 需回写**——余额无 `hu_id`、HU 事件无 `qty`，整 HU 移动必须 4 对分录 + 1 条 `move`；仅同库位拆并只写 HU 事件 |
| 2 | A12 的 `client_token` **无落点字段**（§13 未定，`warehouse_task` / `transport_handover` 定义均无该列） | 新增 `confirm_token`（或平台幂等键）并唯一索引；因 `wms_pack` 等非 WT 任务也要 confirm，建议平台级落点而非仅 `warehouse_task`；**开工前定稿** |
| 3 | B1–B4 / C1–C6 / D1–D6 正文无定义表 | 本册按 §4.2 / §12 / §9 拆分；请确认粒度（尤其 B1 波次分配、C6 对账是否单列） |
| 4 | §2.4 原文「`transport_trip` 的 `executor_resource_id` 存车辆或司机」与 §13.2 S1（`transport_trip` 不写车/司机）冲突 | 按 S1 执行，回写 §2.4 该句 |
| 5 | A13 的 `inspection_id` 在对象上无对应列 | 按 `doc_ref_type='inspection'` + `doc_ref_id` 承载（与 §13.3-4 一致），不改对象 |
| 6 | `STS_*` 的 `category` 取值（§11-2 开放问题） | **已处理（B3）**：`v373` 按 12 步重建把 `inventory_transaction_types.category` CHECK 扩为 5 值（含 `status`）并种 `STS_OUT/STS_IN`；AC-07 全链断言仍归 P2 |
| 7 | `wave_line.reservation_group_key` 是否有现成键（§11-3） | **已核实无该列**（TS-2）；方案见 §10，B1 前定稿 |
| 8 | 事务类型码与规格不一致：`MOVE_*` / `STS_*` 在字典中不存在，`ADJ_IN/ADJ_OUT` 实名为 `ADJ_INCREASE/ADJ_DECREASE` | 见 TS-1 / TS-3 / TS-4：改种子 + 回写 §4.2 / §4.3 |
| 9 | 策略对象 `strategy_sequence` / `putaway_rule` / `replenishment_policy` 无 YAML（`work_area`、`location_class`、`work_area_locations` 已有） | 见 TS-5，B1 前确认是否属主数据册 P1 |
| 10 | 制造类型差异未进作业层（联副产品、倒冲、takt、流程网络） | 已补 §1.1；处置收敛到 D1 / D2 / D6，P3 项只登记 |
| 11 | 批次确定仍是硬编码 `batch_policy` | **已落地（2026-11-26）**：复用既有 `batch_selection_policy`（不新建规则表）+ 统一候选集服务（`stock_availability_service`）+ 接线（波次补批 / 补做补批 / 倒冲选批）；`rule_json` v2 增 `shelf_life_days` / `single_batch`；与 stock determination / ATP **三层不合并**；无 DDL |

---

## 8. 门禁

| 里程碑 | 包含 | 通过条件 |
|---|---|---|
| M1 骨架可建 | A1 → A3 → A4 → A2 → A5 → A6 | `sync_schema --check` 0 漂移；schema_lint 0 违规；EX-01/03/10/14/15/18/23/24/26 用例通过 |
| M2 事务可跑 | A7 → A8（含 A12 / A13） | AC-01/02/03/12 通过；`inventory_posting_service` 无改动或仅扩展；HU 路径不写 MOVE 对 |
| M3 P1 可交付 | A9 | AC-08/10/11 通过；新增 kind 0 代码分支；读时视图存在且表内无计数列 |
| M4 P1.5 | A10、A15、B1–B4 | AC-06/13/14/15 通过；reason_code 单表两用 |
| M5 P2 | B5、C1–C6、D1–D6 | §12 F1–F4 / R1–R5 全流程；AC-16–AC-20、AC-07 |

**提交约束**：`meta/core/guard_registry.py` 含他人未提交的 work_area / carrier 守卫；本册只**追加**本层守卫，改动留在工作树，不 commit；提交前需其作者先提交并取得授权。

---

## 9. 风险

| 风险 | 处置 |
|---|---|
| A8 先硬编码、A9 才收敛到 `task_kind_profile` | 分两次验收；A9 必须有「新增一行配置 → 新作业类型可用、0 代码改动」用例，否则视为 A9 未完成 |
| 波次分配与预留并发超量（S4） | 发布校验与写预留同事务；`qty_requested ≤ 来源未分配量` 用行锁或唯一约束兜底 |
| 有 HU / 无 HU 分流实现漂移 | EX-18 断言改为「有 HU 必须数量对 + HU 事件同时存在；只有事件 = 余额失真，只有分录 = 容器轨迹缺失」（§12.1）；AC-05 恢复原文 |
| 存量 P0 数据用 `task.inputs` 承载物理事实 | EX-16 拦截前先盘点并只读；禁止边拦截边写新 `inputs` |
| 任务迁移未调工序投影（XD-6） | A8 / B3 的确认路径统一走任务迁移入口，测试断言 `recompute` 被调用 |
| 与 MES / 运输文档口径再次分叉 | §7 的 10 条 + §10 的 TS 项先回写规格，再动代码；本册只做摘要 + 链接 |

---

## 10. 二次研究清单（TS-1–TS-9）

> 二次核查（2026-11-25）在 schema / 迁移里发现的**规格与代码不一致**或**无落点**项。TS-1 / TS-2 / TS-3 必须在 A8 / B1 开工前定稿；**裁决建议见 [二次头部产品研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-secondpass-2026-11-25.md)**（9 项均可裁决）。

| ID | 发现（证据） | 影响 | 处置建议 |
|---|---|---|---|
| TS-1 | `inventory_transaction.transaction_type_id` 引用 `inventory_transaction_types` 字典（`v201` 建表，CHECK `category ∈ receipt/issue/transfer/adjustment`），**不是 CHECK 枚举**；现有码只有 `RCV_PO / RCV_TO / RCV_WO / RETURN_IN / TRANSIT_OUT / ISSUE_TO_WO / ADJ_INCREASE / ADJ_DECREASE` 等，**无 `MOVE_OUT / MOVE_IN / STS_OUT / STS_IN`** | §4.3「v201 CHECK 已允许」表述错误；A8 的 M3 实为**新建两行字典** | M3 改为种子两行（`category=transfer`）；回写 §4.3 |
| TS-2 | `inventory_reservation` 字段实测无 `reservation_group_key`（仅 `demand_object_type/id/line`、`project_task_id`、`source_doc_*`、`peg_type`） | §2.5 / §3「wave_line → task 经 reservation」无键可依（开放问题 3 成立） | 已定（研究 §2.2）：**① `inventory_reservation` 加 `wave_line_id`**，删除 `wave_line.reservation_group_key`；B1 前落 |
| TS-3 | §4.2 写 `ADJ_IN / ADJ_OUT`，字典实际码为 `ADJ_INCREASE / ADJ_DECREASE`（`v203` 种子） | B3 盘点差异过账找不到码 | 文档统一为既有码，**不新增同义码** |
| TS-4 | `STS_*` 不在字典；`category` CHECK 仅四类 | AC-07 无法实现 | P2 前新增 `category='status'`（CHECK 扩 5 值）并种子 `STS_OUT / STS_IN`，状态变更不混入 `transfer` 报表（研究 §2.4） |
| TS-5 | `strategy_sequence / putaway_rule / replenishment_policy` **无 YAML**；`work_area`、`location_class`、`work_area_locations` 已有 | `wave.strategy_sequence_id` 与上架/补货任务生成无策略源 | 不阻塞 A1–A9（弱引用可空）；B1 前确认归属册（主数据 P1） |
| TS-6 | `production_task` 无 output 行；主数据 `work_definition_operation_output.output_type = product / co_product / by_product` 已有 | 流程行业「一批多品」无法报工 | D1 / D2 加「按 output 行报工」，不新建对象 |
| TS-7 | 正面结论：`hu_transaction.action_type` 含 `move`；`resource` 有 `resource_kind` + `resource_role`；`case_type` 有 `source_object_types / stages / allowed_action_codes`；`items` 有 `batch_tracked / serial_tracked / require_on_receipt / require_on_issue`；`uom_conversion` 存在 | A8 HU 分流、A7 EX-29、B4 M8、XD-4 批次校验、`base_qty` 换算**均可直接落地** | 无需调研（记录以免重复） |
| TS-8 | **序列号无执行落点**：`serial_number.yaml` 已有，但 `inventory_transaction` 无序列号列，`warehouse_task` 也无序列号明细；XD-4 却要求「收货/投料/发运必须携带批次 + 序列号」 | 序列号管理物料的移动/拣货无法确认（只有 HU 与批次） | **已交付**（2026-11-26）：沿用平台 P6 口径（D5，数量账不加 `serial_id`），以 `serial_transactions.inventory_transaction_id` 作桥接，**不新建 `inventory_transaction_serial`**；A8 确认时 transfer_out/in 两行按 `(seq, 出/入腿)` 写入桥接，`serial_numbers.current_location_id` 保持当前态投影；冲销追加 `adjust`（桥接可空） |
| TS-9 | **执行侧输入契约未定义**：物料/库位/HU/批次/序列号的扫码校验只在服务层 EX-05/06 体现，移动端提交载荷（扫码顺序、必扫项、离线重放）无定义 | 前端与移动端无法按统一契约实现；离线重放易绕开 EX-15 | **已交付**（2026-11-26）：[确认载荷契约](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-confirm-payload-contract-2026-11-26.md)（字段 + 必填 + 幂等 token + 离线队列 + 扫码顺序）；打印/标签、事件推送登记为 P3 |

---

## 11. 验证任务（V-1–V-3）

> 三条都**不阻塞 P1**，但必须挂门禁：每条给默认假设、验证方式、结案时点、结论回填位。**V-1 / V-2 已结案**（见[二次头部产品研究 §2.10–2.11](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-secondpass-2026-11-25.md)）。

| ID | 挂载 | 默认假设（未验证也按此实现） | 验证方式 | 必须结案时点 | 结论回填 |
|---|---|---|---|---|---|
| V-1 | A8 前置 | **已结案**：部分取出必须先 `split`；跨库位移动 = 数量对（N）+ HU `move`（1）；同库位拆并**只写 HU 事件** | 跨产品对照（Oracle/JDE/D365/EWM 均「先拆再搬」）+ §12.1 schema 复核（余额无 `hu_id`、HU 事件无 `qty`） | 已结案 | 研究 §2.11 + 本册 §12.1 |
| V-2 | D1 前置 | **已结案**：默认 `own_each`；`same_number_as_primary` 可选；`by_product` 默认 `none` | 头部产品对照（D365 分别报工、副产品通常不跟踪；`batches` 唯一键允许同号跨物料） | 已结案 | 研究 §2.10 |
| V-3 | P2 / C 系列 | **已结案**：倒冲不是「无预留直接扣」——`available_at_location` 的前置是**已确认的、目标是 `stocking_role='line_side'` 库位的移动任务**；P2 在需求行加 `flushing_principle` 四值（manual/start/finish/available_at_location），仅对 `pull` 生效，冲减量 = 实际移动量 | 头部产品对照（D365 四种 flushing 原则 + SAP staging→PSA→backflush） | 已结案 | 研究 §2.1 |

**门禁补充**：V-1 / V-2 已结案；但 **§13.2 的 9 个 P0 未结案前，A8 / B1 / D1 不得进入编码**（A2 / B4 可先建表、留矩阵落点）；V-3 只在 P2 立项时检查，P1 不引用。

---

## 12. SOT 复核与实现细化（2026-11-25）

### 12.1 复核第一结论：发现 1 处架构级冲突，B′ 字面不成立

**证据（已核实 schema 与现有服务）**

| 对象 | 事实 | 结论 |
|---|---|---|
| `inventory_balances` | 唯一键 `(org_id, location_id, item_id, batch_id, stock_status, stock_segment_type, project_id, project_task_id, sales_order_line_id, owner_party_id)` | **无 `hu_id` 维度** |
| `inventory_transaction` | 字段中**无 `hu_id`** | 数量账无法按 HU 记账 |
| `hu_transactions` | 字段中**无 `qty`**，只有 `hu_id / child_hu_id / from-to_hu_id / from-to_location_id / serial_id` | 容器事件账**不能替代**数量账 |
| `handling_unit_items` | `qty` 为容器内容投影；`content_type='hu'` 行 qty 恒 0，父 HU 数量 = 叶子之和 | 内容是余额的**分区视图**，不是第二本账 |
| `receipt_service` | `_register_receipt_hus` 注释「**过账后**按行 hu_no 建箱/装箱」 | HU 内库存**同时存在于余额** |
| `handling_unit_service` | 只更新 HU 位置、序列号位置，**不写库存事务** | 单靠位置事件 → 余额停在原库位 |

**冲突**：B′「有 HU 只写 `hu_transactions` 位置事件」会让余额停留在源库位，AC-02（拣货确认总余额不变）、ATP、报表全部失真。

**两条路**

| 方案 | 改动 | 代价 | 结论 |
|---|---|---|---|
| **A. 数量对 + HU 事件**（不改 schema） | HU 跨库位移动 = N 对 `MOVE_OUT/MOVE_IN`（按物料×批次）+ 1 条 HU `move`；同库位拆并只写 HU `split` | 多一次事件写、N 对分录 | **P1 采纳** |
| B. HU 成为库存载体 | `inventory_transactions / inventory_balances` 增 `hu_id` 维度（唯一键扩），预留/ATP/盘点改口径 | 架构级，跨库存/报表/预留 | P2 评估，P1 不做 |

**AC-05 正解**：含 2 物料 2 批次的 HU 移动 = **4 对数量分录 + 1 条 HU `move` 事件**。规格原文正确、B′ 错；上一轮「1 条事件」的修订作废（见 §7-1 / §11）。

### 12.2 事实所有者矩阵（复核后）

| 事实 | 唯一写者 | 读模型/投影 | 禁止 |
|---|---|---|---|
| 在手数量 | `inventory_transaction`（仅 posting service） | `inventory_balance.qty_on_hand` | 直接 UPDATE 余额；任务/WT 存确认量 |
| 预留量 | `inventory_reservation` | `inventory_balance.qty_reserved` | 业务侧改 `qty_reserved` |
| HU 位置 | `hu_transaction(txn_type=move)` | `handling_unit.location_id` | 直接 UPDATE HU 位置 |
| HU 内容 | `hu_transaction(pack/unpack/split/consolidate)` | `handling_unit_items` | 单独改 hu item qty |
| 序列号位置 | 服务随数量事务/HU 事件同事务维护 | `serial_number.current_location_id` | 单独改位置字段 |
| 任务状态 | `task` 动作 | — | 子表/组表存 status |
| 任务实际量 | 事务合计 | 读时聚合 | `warehouse_task.confirmed_qty` |
| 组/波次进度 | 无（不落列） | 任务/预留读时聚合 | `total_count / completed_count / qty_allocated` |
| 报工申报量 | `production_task_output` | — | 与过账量混用 |
| 报工入库量 | `inventory_transaction(RCV_WO/ISSUE_TO_WO)` | `operation.qty_confirmed` | 直接改 `qty_confirmed` |
| 异常诊断值 | `task_exception.expected/actual`（不可变快照） | — | 参与对账 |
| 幂等键 | `inventory_transaction(source_event_key, source_line_id)`（已有唯一键） | — | 另建幂等表 / 各表各存 token |

### 12.3 写入时序（同一 DB 事务，按序执行）

| 流程 | 顺序 | 幂等键 | 一致性断言 |
|---|---|---|---|
| 收货 + 装箱 | 数量事务 → 余额 → HU create/pack → 序列号 → 任务完成 | `(task_id, client_token)` | Σ余额 = Σ事务；HU 叶子量 ≤ 余额 |
| 上架/拣货（无 HU） | `MOVE_OUT` → `MOVE_IN`（同 `transfer_group_id`）→ 余额 → 任务 | 同上 | 总余额不变；任务实际量 = Σ事务 |
| 移库（有 HU） | N 对数量分录 → 余额 → HU `move` → 序列号位置 → 任务 | 同上 | 余额与 HU 新位置一致；事件数 = 1 |
| HU 拆并（同库位） | HU `split/consolidate` → hu items 镜像 → 序列号归属 | 同上 | **无数量事务**；Σ余额不变 |
| 盘点 | 数量差异事务 → 余额 → 异常/任务 | 同上 | 差异 = 事务合计；快照不参与对账 |
| 报工 | output 申报 → `ISSUE_TO_WO/RCV_WO` → `operation` 投影 → 差异异常 | 同上 | 入库 ≤ 申报；差额 = 待入库 |
| 发运 | 数量出库 → HU `ship` → 序列号 `shipped_at` | 同上 | 只减一次；单据状态由单据自身流转 |

**锁序统一**：`task → warehouse_task → inventory(按 item_id, batch_id, location_id 升序) → handling_unit → serial`，避免死锁。

### 12.4 投影与重算口径

| 投影 | 口径 | 重算触发 |
|---|---|---|
| `inventory_balance.qty_on_hand` | Σ 该维度事务（`MOVE_IN + RCV + ADJ_INCREASE − MOVE_OUT − ISSUE − ADJ_DECREASE`） | 每次过账；日结全量重算 0 差异 |
| `inventory_balance.qty_reserved` | Σ `reservation.status='active'` | 预留服务回写 |
| `operation.qty_confirmed` | Σ `RCV_WO`（过账口径） | 报工过账后 `recompute()` |
| 待入库申报 | `production_task_output` 合计 − 已过账 | 读时算，不落列 |
| 组进度 | 任务按状态聚合 | 读时 |
| 波次进度 | `wave_line → reservation(wave_line_id) → task` 聚合 | 读时 |

### 12.5 守卫（防第二事实回潮）

1. `inventory_balance` / `handling_unit_item` / `serial_number.current_*` 只读面，仅服务可写。
2. 静态检查：`wave_line` 出现 `qty_allocated|qty_picked`、`warehouse_task` 出现 `confirmed_qty|status`、`task_group` 出现 `*_count` → 直接失败。
3. 运行期断言：有 HU 的移动必须「数量分录 ≥ 2 且 HU 事件 = 1」；缺任一 → 抛 `HU_LEDGER_MISMATCH`。
4. 幂等：`task_event` 上 `(task_id, client_token)` 唯一，重复提交返回首次结果，不重复过账。

### 12.6 对既有条目的修订

| 位置 | 修订 |
|---|---|
| A8 | 改为双写：数量对（N）+ HU `move`（1）；拆并只写 HU 事件 |
| AC-05 | 恢复规格原文（4 对分录）+ 追加 1 条 HU 事件 |
| EX-18 | 断言改为「有 HU 必须数量对 + 事件同时存在；只有事件 = 余额失真，只有分录 = 容器轨迹缺失」 |
| V-1 | 保留「部分取出先 split」，删除「均无数量分录」 |
| B1 | `inventory_reservation` 加 `wave_line_id` |
| D1/D2 | 三层数量：申报 / 过账 / 投影，互不混用 |

### 12.7 验收断言（可直接写成测试）

1. HU 整搬后：源库位余额减少量 = 目标库位增加量 = Σ分录；`hu_transactions` 恰 1 条 `move`。
2. HU 拆并后：两边余额零变化；`handling_unit_items` 叶子合计守恒；无 `inventory_transaction`。
3. 重复确认同一 `client_token`：`task_event` 1 条、事务数不变。
4. 报工 10 入库 6：`output=10`、`RCV_WO=6`、`qty_confirmed=6`、待入库 4。
5. 波次释放后改 `wave_line.qty_requested` 被拒；`reservation` 行数 = 分配次数。
6. 直接 UPDATE 余额 / hu item / 序列号位置的路径全部 404 或断言失败。
7. 每笔 `RCV_WO` 都能反查到 `production_task_output` 行；反查不到则拒绝过账。

### 12.8 生产类型 × 事务对象缺口（G1–G6）

| # | 缺口 | 类型 | 挂载 | 处置 | 分期 |
|---|---|---|---|---|---|
| G1 | **工艺参数**无参数定义对象 | 流程 | D2 | P1 先用 `measurement_record(measuring_point_id, characteristic_id)` 采集；P2 建 `operation_parameter`。*[待确认]* 是否先用 `characteristic_type='process_parameter'` 过渡 | P2 |
| G2 | **返工/回用**无物料去向事务 | 流程 / 离散 | D2 | `disposition=rework` 必须指定回用目标批并产生事务（`RCV_WO` 或 `ADJ_INCREASE`），**禁止只改状态**；同批回用/新批由批次策略决定 | P2 |
| G3 | **成品序列号**在报工入库无落点 | 离散 | D1 | `RCV_WO` 必须写 `inventory_transaction_serial`，数量 = 序列号个数；缺序列号拒绝过账 | P1（复用 A8 的表） |
| G4 | **无工单连续生产**无法表达 | 重复 | D1 | `production_task.operation_id` P1 保持必填；无工单场景（takt）登记 P3，不提前松绑 | P3 |
| G5 | **包装规格**（`pack_spec`）未建 | VAS / Pack | C 系列 | P2 建 `pack_spec`，`wms_pack` 任务引用；P1 不实现 | P2 |
| G6 | **报工入库回链 output 行**未定口径 | 跨类型 | D1 | 唯一方式：`source_doc_type='production_task_output'` + `source_line_id=output_line_id`；**禁止另建关联表**；反查不到即拒绝过账 | P1 |

**边界（写死，不再讨论）**
- 批次执行记录 / 加料记录 / 电子签名（eBR）**不做**，行业要求走 QMS。
- 流程网络分叉、汇合（`operation_dependency`）**P3**；P1 只物化串行 `deps`。
- 副产品的批次策略默认 `none`（不跟踪）；如需追溯，由 `work_definition` 显式改 `own_each`。

**已确认无需新对象**：项目维度（`project_id / project_task_id / stock_segment_type / owner_party_id`）、联产品回链、等级品（`batches.grade_code`）均已有字段，P1 只需写清口径。

---

## 13. 一致性与逆向审计（2026-11-25）

> 六个维度：对象 / 关系 / 规则 / 业务逻辑 / 上下游 / 逆向 / 异常处置。共 24 项，9 项 P0 开工前必须定稿。
> 依据：`meta/schemas/` 实际字段（task 11 态、`deps` JSON、reservation `qty_fulfilled`、case `source_object_*`、hu_transaction 的 `reverse` 无原事件引用）。

### 13.1 审计清单

| # | 维度 | 问题 | 处置 | 级别 |
|---|---|---|---|---|
| O1 | 对象 | `inventory_reservation.qty_fulfilled` 是累计量，无回写规则，与「实际量=事务合计」冲突 | 只由过账服务回写、可重算；业务侧只读 | P0 |
| O2 | 对象 | `case.source_object_*` 与 `task_exception.case_id` 双向链接（SOT-E16 只允许一个） | 异常来源时 case 侧留空，`exception.case_id` 唯一权威 | P0 |
| O3 | 对象 | `production_task_output` 无 `hu_id`，装箱后报工挂不上容器 | 加可空 `hu_id`，与事务 HU 双写一致 | P1 |
| O4 | 对象 | `transport_handover` 与 `shipment` / `transport_trip` 组的关系未定义 | P2 启用前补关系与唯一键 | P2 |
| R1 | 关系 | 同一 `demand_line` 是否允许多条 active 预留未定 | 允许但按 `peg_type` 去重 | P1 |
| R2 | 关系 | 异常→案 1:0..1 无唯一约束，可重复升级 | 唯一约束或状态机禁二次升级 | P1 |
| R3 | 关系 | `task.deps` 无环校验；前序 `cancelled` 行为未定义（`when` 只有 done/skipped） | 物化时拓扑校验；cancelled → 后继保持 blocked + 告警 | P1 |
| R4 | 关系 | 组→任务执行人继承缺「读时合并、创建不复制」的显式规则 | 写死为读时合并（`task` 为空取组值） | P1 |
| U1 | 规则 | **部分确认**未定义：一个 WT 能否多次确认 | 允许多次直至 Σ=qty；超量拒绝；完成判定明确 | P0 |
| U2 | 规则 | 任务完成时剩余预留处置未定 | 默认 release 余量；补拣新建任务 | P0 |
| U3 | 规则 | 单位换算与冲销口径不统一 | 单一 `uom_conversion` 入口，冲销不二次换算 | P1 |
| U4 | 规则 | `client_token` 保留期与跨日重放未定 | 幂等表长期保留，超期重放拒绝 | P2 |
| U5 | 规则 | 来源行减量/取消时波次行如何联动 | 只允许 cancel + 新建，禁改 `qty_requested` | P1 |
| B1 | 业务逻辑 | 任务创建者/触发时机/**去重键**未矩阵化，重复 allocate 可重复建任务 | 每类来源 `(doc_type, doc_id, line_id, event_key)` 唯一 | P0 |
| B2 | 上下游 | 事务成功但 `operation` 投影失败无补偿规则 | 投影可重算、不回滚；失败进补偿队列 | P1 |
| B3 | 上下游 | 组/波次关闭时仍有未完成任务能否关闭未定 | 允许关闭 + 告警；cancel 才级联 | P1 |
| B4 | 上下游 | 收货→上架之间的临时库位与任务归属未定义 | 指定收货暂存位，由上架任务承接 | P1 |
| V1 | 逆向 | 冲销规则全缺（谁冲、跨期、预留恢复、已出库是否可冲） | 定义权限与适用状态，强制配对 | P0 |
| V2 | 逆向 | 任务确认后不可回退，11 态无 reverse | 写死「冲销事务 + 新建补做任务」，禁改回 in_progress | P0 |
| V3 | 逆向 | `hu_transaction` 有 `reverse` 但**无原事件引用字段** | 加 `reversal_of_hu_transaction_id`；校验配对 | P1 |
| V4 | 逆向 | 波次/组取消时已分配预留 release 未级联 | 取消动作内置：释放预留 → 取消任务 → 关闭组 | P1 |
| E1 | 异常 | **7 类异常 × 6 类处置** 后果矩阵缺失 | 逐格定义事务/任务状态/预留动作 | P0 |
| E2 | 异常 | 异常关闭后任务落 `done/failed/skipped` 映射缺失 | 与 E1 合并成一张矩阵 | P0 |
| E3 | 异常 | 异常与超时（`dead` 任务、`expired` 预留）联动缺失 | 超时自动建异常或释放预留 | P2 |

### 13.2 九个 P0 待办（含验收）

| ID | 审计项 | 要定什么 | 验收（可测） | 落点 |
|---|---|---|---|---|
| P0-1 | O1 | 预留 `qty_fulfilled` 唯一写入口与重算口径 | 手工改被拒；重算 0 差异 | B1 / 跨册 |
| P0-2 | O2 | 异常→案单向权威 | 一个异常最多 1 案；异常来源时 case 侧字段为 NULL | A2 / B4 |
| P0-3 | U1 | 多次确认与完成判定 | Σqty=qty 可完成；Σ>qty 拒绝；事件全留痕 | A8 |
| P0-4 | U2 | 完成时余量预留处置 | 完成后 active 预留 = 0；补拣任务新建 | A8 / B1 |
| P0-5 | B1 | 建任务去重键 | 重复 allocate 任务数不变 | A4 / A5 |
| P0-6 | V1 | 冲销规则（权限/期间/配对） | 一事务仅可冲一次；余额回原值；跨期拒绝 | A8 |
| P0-7 | V2 | 确认后不回退 | `done` 无任何动作回 `in_progress`；撤销走冲销+新任务 | A8 / A9 |
| P0-8 | E1 | 异常×处置矩阵 | 7×6 每格有事务/状态/预留定义或显式 `n/a`；每格 1 条测试 | A2 / B4 |
| P0-9 | E2 | 异常关闭后任务状态映射 | `resolved→done`、`abandoned→failed`、部分完成→`done`+新任务 | A2 / B3 |

### 13.3 处置顺序（建议）

1. **P0-3 + P0-5 + P0-8**：决定确认接口签名、唯一约束、异常分支 → 先定。
2. P0-1 / P0-2 / P0-4 / P0-6 / P0-7 / P0-9 → 随对应对象（A8 / A2 / B1 / B4）落地。
3. P1 项随所属任务交付；V3 的 `reversal_of_hu_transaction_id` 与 A8 同批，避免 HU 逆向无法对账。

### 13.4 门禁

**§13.2 九个 P0 未结案前，A8 / B1 / D1 不得进入编码；A2 / B4 可先建表但要留矩阵落点。**

---

## 14. P0 单一事实裁决与实现细化（2026-11-25）

### 14.1 三条新的 SOT 结论（先于 P0 裁决）

| # | 发现 | 推论 |
|---|---|---|
| S1 | `inventory_transaction` 已有唯一键 `(source_event_key, source_line_id)` | **幂等不需要新表**：`client_token` 直接作 `source_event_key`，重复提交被唯一键挡住；§12.2「token 落 `task_event`」作废 |
| S2 | 事务**无** `reservation_id / task_id`，但有 `source_doc_type / source_doc_id / source_line_id` | 必须有「执行锚」：确认产生的每笔事务强制 `source_doc_type='warehouse_task'`、`source_doc_id=task_id`；`qty_fulfilled` 由该锚聚合重算 |
| S3 | `task` 已有 `doc_ref_type / doc_ref_id`，但无行号与事件键 | 建任务去重需新增 **`origin_key`**（string(120)，唯一），A1 字段数 3 → 4 |

### 14.2 九个 P0 的事实归属裁决

| P0 | 唯一事实 | 派生/投影 | 写入口 | 约束 | 落点 |
|---|---|---|---|---|---|
| P0-1 `qty_fulfilled` | `inventory_transaction`（带执行锚） | `reservation.qty_fulfilled` | 过账服务，同事务聚合回写 | 重算 0 差异；业务侧只读 | B1 |
| P0-2 异常↔案 | `task_exception.case_id`（当前归属，可变） | `case.source_*`（入口来源，不可变） | `case_service` 同事务双写 | 一个异常最多 1 案；来源与归属必须互指 | A2 / B4 |
| P0-3 部分确认 | 事务行（每次确认独立 `source_event_key`） | 任务实际量 = Σ 事务 | 确认 API | Σ ≤ `warehouse_task.qty`；Σ=qty 自动 `done` | A8 |
| P0-4 余量预留 | `inventory_reservation` | 无 | 任务完成时置 `closed` | 完成后 active 预留 = 0；余量不自动补拣 | A8 / B1 |
| P0-5 建任务去重 | `task.origin_key` | 无 | 建任务服务 | 唯一索引；重放返回已存在任务 | A4 / A5 |
| P0-6 冲销 | 冲销事务（`reversal_of_transaction_id`） | 余额、`qty_fulfilled` 重算 | 冲销 API | 一原事务仅可冲一次；维度/qty 全等；P1 禁止跨期 | A8 |
| P0-7 不回退 | 状态机（11 态） | — | 动作服务 | `done/cancelled/dead` 无出边；撤销 = 冲销 + 新任务 | A8 / A9 |
| P0-8 异常矩阵 | 矩阵配置（`exception_type × resolution`） | — | 异常创建/处置 | 非法组合拒绝；每格有事务/状态定义 | A2 / B4 |
| P0-9 关闭映射 | 异常 `resolution` | 任务状态 | 处置服务 | `resolved→done`；`abandoned→failed`；其余保持 `blocked` | A2 / B3 |

### 14.3 异常处置矩阵（7 × 6，✓ = 允许）

| 异常 \ 处置 | reallocate | adjust | reserve_release | return_to_stock | manual_review | escalate_case |
|---|---|---|---|---|---|---|
| short_pick | ✓ 新任务补拣 | ✓ 按实拣确认 | ✓ | — | ✓ | ✓ |
| damage | — | ✓ `ADJ_DECREASE`（reason=damage） | ✓ | — | ✓ | ✓ |
| wrong_item | — | — | ✓ | ✓ 回原库位 | ✓ | ✓ |
| empty_location | ✓ 改派库位 | — | ✓ | — | ✓ | ✓ |
| qty_mismatch | ✓ | ✓ 按实调整 | ✓ | ✓ 多出回库 | ✓ | ✓ |
| hu_mismatch | — | — | — | ✓ 容器内容回原位 | ✓ | ✓ |
| other | — | — | — | — | ✓ | ✓ |

**结果状态规则**（与 14.2 P0-9 一致）：`manual_review / escalate_case` → 任务保持 `blocked`；`reallocate` → 原任务 `done` + 新任务；`adjust / reserve_release / return_to_stock` → `done`；无法继续 → `failed`（终态）。

### 14.4 确认契约（A8）

```
POST /api/tasks/{task_id}/confirm
{
  "client_token": "<uuid>",                    // → source_event_key
  "lines": [{
    "seq": 1,                                  // → source_line_id
    "qty": 8,
    "from_hu_id": null, "to_hu_id": null,
    "serial_nos": ["SN001","SN002"]
  }],
  "exception": {"type":"short_pick","reason_code":"...","resolution":"reallocate","note":"..."}
}
```

服务端固定顺序（单事务）：
1. 幂等：`(client_token, seq)` 命中唯一键 → 返回首次结果，不重复过账。
2. 校验：`Σ(已确认 + 本次) ≤ warehouse_task.qty`；超量 422。
3. 过账：`MOVE_OUT/MOVE_IN`（或 `ISSUE_TO_WO`），带执行锚 + `reservation_id` 经 WT 反查。
4. HU：`move`（跨位）或 `split`（部分取出）；序列号随事务落 `inventory_transaction_serial`。
5. 回写：`qty_fulfilled = Σ`（聚合，不累加）。
6. 判定：`Σ = qty` → `done`；否则 `in_progress`；异常按 14.3 落状态。
7. 返回：`{task_status, confirmed_qty, remaining_qty, reversal_ids, exception_ids}`。

### 14.5 逆向规则（V1 / V2）

| 场景 | 允许 | 动作 | 禁止 |
|---|---|---|---|
| 误确认（同期间） | ✓ | 冲销事务（`reversal_of_transaction_id`）+ 回退 `qty_fulfilled` | 改任务状态 |
| 跨期间冲销 | ✗ P1 | 走期调单据（P2） | 直接冲 |
| 已发运 | ✗ | 走退货收货（新单据） | 冲销出库 |
| 重复冲销 | ✗ | 唯一约束拒绝 | 二次冲销 |
| 补做 | ✓ | 新建任务（`origin_key` 加 `#r1`） | 重启已完成任务 |

**冲销事务必须逐字段复制原事务**（item / batch / location / qty / base_qty / project / owner），方向取反，**不重新换算单位**。

### 14.6 任务分解（P0-T1…T9）

| ID | 内容 | 依赖 | 文件 | 验收 |
|---|---|---|---|---|
| P0-T1 | `task.origin_key` + 唯一索引（A1 第 4 字段） | — | `task.yaml` | 重复 `origin_key` 建任务被拒；重放返回原任务 |
| P0-T2 | 执行锚强制 + `qty_fulfilled` 聚合 | T1 | `work_execution_service.py` | 缺锚事务被拒；重算 0 差异 |
| P0-T3 | 部分确认 + `client_token→source_event_key` | T2 | 同上 | 重放不新增事务；Σ=qty 自动 `done` |
| P0-T4 | 冲销 API + `reversal_of` 唯一 + 同维度 | T2 | 同上 | 二次冲销拒绝；余额回原值 |
| P0-T5 | 异常矩阵校验（7×6 白名单） | — | `task_exception.yaml` + 服务 | 非法组合 422 |
| P0-T6 | 关闭映射 + 案互指断言 | T5 | `case_service` / 例外服务 | 一个异常 1 案；状态映射正确 |
| P0-T7 | 余量预留释放 | T2 | 预留服务 | 完成后 active 预留 = 0 |
| P0-T8 | 动作权限 + `done` 无出边 | T3 | `task_kind_profile.yaml` / 动作注册 | 无 API 可回 `in_progress` |
| P0-T9 | HU 逆向引用 `reversal_of_hu_transaction_id` | T4 | `hu_transaction.yaml` | `split↔consolidate`、`ship↔reverse` 配对校验 |

**顺序**：T1 → T2 → (T3, T4, T7 并行) → T8 → T9；T5/T6 独立可先行。
**门禁**：T1–T9 全部通过后，A8 / B1 / D1 才解除 §13.4 的编码锁定。

### 14.7 测试清单（写进 `test.py`）

1. 重复 `client_token` 两次确认：事务数不变，返回同一结果。
2. 分两次确认 6+4：第二次后任务 `done`，`qty_fulfilled=10`，重算一致。
3. 确认 11 > 计划 10：422，无事务落库。
4. 冲销 1 笔后重算：余额与 `qty_fulfilled` 回到确认前；任务仍 `done`。
5. 再次冲销同一事务：被唯一约束拒绝。
6. 异常矩阵 42 格遍历：28 格允许（以 §14.3 表为准），其余 14 格 422；每格断言任务终态。
7. 一个异常升级两次：第二次被拒；`case_id` 唯一。
8. 直接 UPDATE `qty_fulfilled` / 事务 / HU 事件：全部无路径。

### 14.8 实现状态（2026-11-25）

| 项 | 状态 | 落点 |
|---|---|---|
| A8 确认/冲销 | 已实现 | `meta/services/work_execution_service.py`（`confirm_task` / `reverse_task`，move_pair 过账、执行锚、幂等、冲销、预留重算、异常矩阵、补做建任务） |
| 14.7 测试 1–8 | 全部通过 | `meta/tests/service/test_work_execution_service.py`（夹具 `meta/tests/shared/work_execution_fixtures.py`） |
| A9 13 行 profile + MOVE_OUT/MOVE_IN | 已落库并 verify PASS | `meta/migrations/v371__work_execution_seeds.py` |
| P0-T9 HU 冲销引用 | 已实现 | `hu_transaction.yaml` 新增 `reversal_of_hu_transaction_id`；`handling_unit_service.reverse_hu_transaction` 回填该列 |
| 14.7-6 计数 | 以 §14.3 表为准 = 28 格允许 / 14 格拒绝（原写 11 格为笔误） | 同上测试 |
| A9 读时视图 | 已建并 verify PASS | `meta/migrations/v372__work_execution_progress_views.py`（`v_task_group_progress` / `v_wave_progress`，qty_confirmed 同 SOT-E13 口径） |
| A9 M6 开关 | 已实现（默认 false） | `meta/core/feature_flags.py`；`work_execution_service._assert_feature_enabled`（重放路径不受影响） |
| A9 M5 权限 | 已声明（lint 0 violation） | `task_group.yaml` / `wave.yaml` / `task_exception.yaml` 的 `authorization.permissions` |
| A9 XD-6 投影 | 已挂钩同事务 | `work_execution_service._set_task_status` → `_recompute_operation_status` → `recompute()` |
| A9 测试 9–11 | 全部通过（15 passed） | 开关拒绝确认/冲销、投影 running→completed、profile 驱动 kind（服务无分支） |
| A8 补漏 12–13 | 全部通过 | EX-13 非移动类误建 WT 拒绝；EX-12 open 异常阻塞 `done` |
| A9 补漏 14–15 | 全部通过 | AC-08 两个视图读时聚合；EX-01 枚举外 kind 无法落库 |

**口径偏差（已落地，需回写规格 §10.3）**：`task_kind_profile` 的两个布尔字段因 LINT-6（布尔字段必须以 `is_` 开头）
落地为 `is_warehouse_task_required` / `is_enabled`，语义不变。

**未纳入本次（P1/P2）**：非 move_pair 事务模式（count / inspection / production / VAS）由各自领域服务接入；
序列号台账落点、HU 部分拆并（`split` 腿）留待 P1；物流装卸 `transport_handover` 只建表不启用。

### 14.9 阶段性缺口清单（2026-11-25 检查）

| # | 缺口 | 归属 | 处置 |
|---|---|---|---|
| 1 | `work_area_id` 与源/目标库位同仓校验（EX-23） | B2 创建/派工服务 | **已交付**：`WorkExecutionService._assert_work_area_warehouse` 沿库位父链校验（`TASK_WORK_AREA_MISMATCH`），`test_ex23_*` 正反例通过 |
| 2 | 波次发布超量校验（S4）与 `allocate` | B1 波次服务 | **已交付**：B1 剩余量计算 + `DEMAND_QTY_SOURCES['wave_line']` 上限守卫 |
| 3 | 非移动类结果落点（pack / count / inspection / acceptance / VAS） | B3 | **已交付**：`v373` + `WorkExecutionService` 按 `result_profile` 分发；`test_non_move_execution.py` 14 通过 |
| 4 | M6「按仓启用」：当前仅全局开关 | 配置层（租户/仓级） | **已交付**：控制参数 `wms_work_execution_enabled` + org 维度；全局关闭优先 |
| 5 | 批次与预留/WT 快照一致性、`inventory_transaction_serial` 明细 | 批次台账 | **已交付**（2026-11-26）：序列明细改用 `serial_transactions.inventory_transaction_id` 桥接（P6 D5），A8 确认时按 seq 出/入腿写入；不新增 `inventory_transaction_serial` 表 |
| 6 | WT 创建时的 UOM 换算与预留单位核对（EX-15 配套） | B2 创建服务 | **无落点（已核实）**：`wave_line` 无 `uom_id`，波次拆分按物料基本单位；本册无独立 WT 创建服务。待引入手工/API 创建入口时补换算与预留单位核对 |
| 7 | A13 回链校验（`wms_count` / `wms_inspection` 的 `doc_ref`） | B2 创建服务 | **已闭环（确认入口）**：`_confirm_count` → `TASK_COUNT_LINE_MISSING`、`_confirm_inspection` → `TASK_INSPECTION_REF_MISSING`；用例 `test_a13_count_missing_doc_ref_rejected` / `test_a13_inspection_missing_doc_ref_rejected` |
| 8 | 异常开案/动作执行器过账（B4） | B4 | **已交付**：`v374` + `case_executors/task_exception.py` + `escalate_exception`；`test_task_exception_case.py` 通过 |
| 9 | 移动端确认载荷契约（TS-9） | A9 后补一页 | **已交付**：[确认载荷契约](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-confirm-payload-contract-2026-11-26.md) |
| 10 | `location_class.stocking_role='line_side'`（或 `is_staging`）的种子与校验：倒冲 `available_at_location` 的前置 | 主数据 + D2 | **已交付**（2026-11-26）：`v381` 种子平台模板 `LINE_SIDE`（`line_side` + `is_staging=1`）；D2 倒冲经 `ProductionReportingService._assert_line_side_location` 校验，普通存储库位返回 `PRODUCTION_LINE_SIDE_INVALID`（旧库缺分类列时跳过） |

### 14.10 后续任务评审：spec / 实现方案 / 二次研究（2026-11-25）

**结论**

1. **二次头部产品研究基本已覆盖，不需重复调研**：`research-work-execution-secondpass` 已结案 TS-1–TS-9（含 EWM / D365 / Manhattan 对照与取舍）；运输、HU、资产、异常→案均有专项研究。
2. **仍需"细化 spec"的是 5 块**：B1 波次分配、B3 非移动类结果、B4 异常→案、D1/D2 生产报工、C 系列运输执行（P2 启动前）。
3. **只需短补充 / 实现方案**：A10、A15、B2、TS-8、TS-9、M6 按仓启用、§14.9 的 1/6/7。
4. **原先 3 个「产品确认」点已全部结案**（详见[后续 3 点研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-followups-2026-11-25.md)）：
   - V-3 倒冲时点：倒冲前置是线边移动任务，P2 加 `flushing_principle`，`available_at_location` 绑定已确认的 `stocking_role='line_side'` 移动；
   - 包装主数据与装箱：容器/嵌套已具备，补 `pack_spec` + `pack_spec_line`（**归主数据册 P2**）；自动 cartonization / 3D 归 P3；
   - 自动分配 / 拣选策略：维持不建策略表；B1 内建 `fifo / fefo / lifo` + `prefer_full_hu / clear_location`；规则引擎 / slotting 不做。
5. **A6 的 P2 留待项 `wave_template` 已出细化 spec**（[spec-wms-wave-template-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-wave-template-2026-11-26.md)，仅文档）：独立对象、不复用 `task_template`、模板→实例快照、保质期窗口随模板（P3-5）。P2 启动前按该 spec 落 DDL，本阶段不建表。

| 任务 | 细化 spec | 实现方案 | 二次研究 | 依据 / 前置 |
|---|---|---|---|---|
| A10 `reason_code` | 否 | 是（yaml + 迁移） | 否 | `scope/category` + `value_help`，LINT-8 |
| A15 菜单与权限 | 否 | 是 | 否 | 权限码已定，按平台约定挂 |
| B1 波次分配 | **是**（`allocate` 契约、S4 并发/超量、去重键、V4 取消级联） | 是 | 已结案（研究 §2.3） | TS-2/TS-5；只建 `fifo/fefo/lifo` + `prefer_full_hu/clear_location`，不建策略表与规则引擎 |
| B2 派工包动作 | 是（轻量：动作/执行人读时合并/EX-23） | 是 | 否 | R4/B3 审计项 |
| B3 非移动类结果 | **是**（每 kind 结果契约 + 事务映射） | 是 | 否 | TS-3/TS-4/AC-07；盘点若上审批流再补研究 |
| B4 异常→案 | **是**（case_type 种子、动作+执行器、去重唯一、关闭→状态映射） | 是 | 否 | `research-task-exception-case` 已给规则 |
| B5 `pack_spec` | 是（P2，归主数据册） | 是 | 已结案（研究 §2.2） | G5；容器/嵌套复用现状，补 `pack_spec`+`pack_spec_line`；自动选箱/3D/SSCC 归 P3 |
| C1–C6 运输执行 | **是**（P2 前整章） | 是 | 已结案（V-3，研究 §2.1） | `research-transport-execution-vendors` 已覆盖 |
| D1/D2 生产报工 | **是**（output/倒冲/序列/回链 G3/G6） | 是 | 已结案（TS-6/V-2/V-3） | `flushing_principle` P2 落地，前置为线边移动任务（研究 §2.1） |
| D3 `service_visit` | 否 | 是（profile 一行 + `wo_pair`） | 否 | P2 |
| D4 采集 / 检验 | 是（轻量结果契约） | 是 | 否 | 结果落 `measurement_record` |
| D5 资产作业 | 是（`asset_task` 字段） | 是 | 否 | 资产研究已完成 |
| D6 `deps` | 是（P3 启用时） | 否 | 否 | P3 |
| TS-8 序列号 | 是（补充章节） | 是（`inventory_transaction_serial` 迁移） | 否 | P1，阻 `serial_tracked` 物料 |
| TS-9 移动端契约 | 是（一页） | 是 | 否 | 服务端权威，字段进 A12 |
| M6 按仓启用 | 是（3 行设计决策） | 是 | 否 | 配置层，非产品差异 |

**建议顺序**

1. **P1.5 批一**：TS-8 → TS-9 → B1 spec → A10 / A15 → B2（含 §14.9-1/6/7）→ M6 按仓。
2. **P1.5 批二**：B3（`count` 先行）→ B4。
3. **P1**：D1/D2 spec + 实现 → D4。
4. **P2 启动前**：C 系列 spec（引用 V-3 结论，研究 §2.1）→ B5（按研究 §2.2，`pack_spec` 归主数据册）→ D5 → D6。

**验收联动**：AC-04 / AC-06 / AC-07 随 B1/B3 才可测；AC-09 / AC-10 / AC-11 的"最小批次"已随 A8/A9 完成。

