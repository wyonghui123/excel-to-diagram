# 生产作业层规则模型 —— 单一事实审视 + 细化实现方案

> 关联：
> - `docs/specs/plan-asset-rule-model-hardening-2026-11-28.md`（M1-M3：规则码单一来源 / 留痕 / 参数分档 / 领料 CAS）
> - `docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md`（D1/D2：工序任务与报工事实）
> - 改造对象：`meta/services/production_reporting_service.py`

---

## 0. 契约摘要

| 项 | 约定 |
|---|---|
| 目标 | 生产作业层（报工 / 消耗 / 工序）纳入与 M1-M3 同构的「RULES 单一来源 + 参数分档 + 留痕」 |
| 前置 | **P0：先收敛 8 处单一事实违规**（S1-S8），否则新增规则码会复制现有分裂 |
| 不改 | 表结构（DDL）、YAML、WMS 库存事务语义、`production_tasks` 三量模型 |
| 新增规则码 | 判定类 9 个（入 `RULES` + trace）；入参校验类不入册 |
| 新增参数码 | 6 个，定义与默认值只写 `asset_rule_params.PARAMETERS`，配迁移 `v395` 落库 |
| 默认值 | 新增开关默认 `off` / 维持现状，上线零行为突变 |
| warn 语义 | 落 `decision='override'`（`rule_traces.decision` 值域不含 `warn`，见 S2） |
| 测试入口 | `python d:\filework\test.py --file <绝对路径>`（禁 pytest） |

---

## 0.1 单一事实矩阵（审视结论）

| 事实域 | 唯一真源（代码） | 当前违反 | 收敛 |
|---|---|---|---|
| 规则码 | `asset_rule_codes.RULES` | 报工侧约 20 个裸字符串 | S8 + P1-1 |
| 规则键格式 | `rule_keys.py`（docstring 明确禁止自行拼前缀） | `RULES` 全部字面量拼接 | S1 |
| 判定值域 | `rule_trace.DECISIONS` + `rule_trace.yaml` CHECK | 无 severity→decision 映射，调用方各写 | S2 |
| 参数默认值 | `asset_rule_params.PARAMETERS` | `default_of()` **零调用**，服务里散落字面量 | S3 |
| 参数可配置性 | `control_parameter_defs`（迁移播种） | 新参数无迁移则用户不可配 | S7 |
| 工单组织维度 | `dims_for_work_order`（本轮新增） | 仅 `WorkOrderService` 私有方法 | S4 |
| 工序状态词 | `work_order_status.py` | 无工序状态常量，4 处裸写 `'completed'` | S5 |
| 应产出基准量 | `expected_output_qty`（本轮新增） | 无统一计算入口 | S6 |
| 报工数量 | `production_task_outputs` 事实行 | header / operation 均为投影，易被当事实读 | P1-2 |
| 库存数量 | `qty_issued` / `qty_consumed` 各管一摊 | 两口径易混用 | P1-4 |

**结论**：P1 的四项功能不能直接开写，否则会把「第三条规则键生成路径」「第三份默认值」「第四个 `'completed'` 字面量」固化进新代码。先做 P0，再叠加 P1。

---

## 0.2 P0 违规明细与收敛方案

### S1 规则键生成收敛（`rule_keys.py` 唯一）

- **证据**：`rule_keys.py` 声明「规则键格式全平台只在此处定义，禁止自行拼接前缀」；但 `asset_rule_codes.py::RULES` 全部是 `'state_machine:work_order.close'`、`'control_parameter:asset.release.min_operations'` 字面量。同时 `work_order_service.py` 里既有 `control_parameter_key(PARAM_X)`，也有 `RULES[code]['rule_key']`，同一键两条生成路径。
- **收敛**：
  1. `rule_keys.py` 增 `state_machine_key(natural)`（格式 `state_machine:{natural}`；`state_machine` 已在 `rule_scenarios.SOURCE_ORDER` 注册，`split_key` 可解析，无需改来源枚举）。
  2. `RULES` 的 `rule_key` 一律改为调用 helper 生成（`asset_rule_codes` 导入 `rule_keys` + `asset_rule_params` 的 `PARAM_*`）。
  3. 服务层统一读 `RULES[code]['rule_key']`，不再用 `control_parameter_key()` 另算一遍。
- **治理测试**：`test_rule_trace.py::test_rules_entries_complete` 从「前缀字符串匹配」改为 `split_key(rule_key) is not None` 且 source ∈ `rule_scenarios.SOURCES`。

### S2 判定决策映射收敛（severity → decision）

- **证据**：`rule_traces.decision` 值域 = `allow / block / override / skip`（`DECISIONS` + YAML CHECK）；`RULES.severity` 值域 = `block / warn / info`。二者没有映射函数，新增 `warn` 会直接撞值域。
- **收敛**：
  1. `rule_trace.py` 增 `SEVERITY_DECISIONS = {'block': 'block', 'warn': 'override', 'info': 'allow'}` 与 `decision_for(severity)`。
  2. `rule_trace.py` 增单一入口 `trace_code(data_source, *, code, ...)`：内部查 `RULES[code]` 取 `rule_key` / `severity`，用 `decision_for` 定 decision，再委托 `trace_rule`。服务里**不再各写 `_trace` 包装**（`WorkOrderService._trace` 改为一行委托，调用点不动）。
  3. 禁止在服务里手写 `'block'` / `'warn'` / `'override'` 字面量。

### S3 参数默认值收敛

- **证据**：`asset_rule_params.py` 声明「服务层守卫只从本模块取 code 与 default」，但 `default_of()` 全仓零调用；`work_order_service.py` 里 `read_parameter(..., 1)`、`DEFAULT_OVER_ISSUE_TOLERANCE_PCT = 0.0`、`DEFAULT_BUDGET_CONTROL_MODE = BUDGET_MODE_OFF` 各自维护默认值。`PARAMETERS` 的 `default_value` 是字符串（`'1'` / `'false'` / `'0'`），无类型化转换，这是调用方转写字面量的根因。
- **收敛**：
  1. `asset_rule_params.py` 增 `typed_default(code)`：按 `value_type` 返回 `int / bool / float / str`；未知类型 **fail fast 抛错**，不静默回退。
  2. 所有参数读取改为 `read_parameter(ds, PARAM_X, typed_default(PARAM_X), dims)`。
  3. `DEFAULT_OVER_ISSUE_TOLERANCE_PCT` / `DEFAULT_BUDGET_CONTROL_MODE` 保留常量名（调用点不改），值改为由 `typed_default` 派生。
- **治理测试**：`PARAMETERS` 中每个 `PARAM_*` 常量恰好一条；`typed_default` 与 `default_value` 字符串可往返。

### S4 组织维度解析收敛

- **证据**：`WorkOrderService._dims_for_work_order` 是私有方法，生产侧要用只能复制或跨服务调私有 API（复制 = 第二份组织解析链）。
- **收敛**：抽到 `meta/core/work_order_dims.py::dims_for_work_order(ds, work_order, item_group_id=None)`；`WorkOrderService._dims_for_work_order` 保留一行委托（测试可继续 monkeypatch 私有方法）；`ProductionReportingService` 直接 import 共享函数。组织解析链仍只走 `InventoryReservationService.resolve_work_order_org`。

### S5 工序状态词收敛

- **证据**：`work_order_status.py` 只有工单 6 态，**无工序状态常量**；`'completed' / 'pending' / 'running' / 'cancelled'` 在 `status_reducers`、TECO 前置（`WO_TECO_COUNT_POINT_PENDING`）、关闭前置（`WO_CLOSE_OPERATION_PENDING`）裸写，新增顺序守卫会是第 4 处。
- **收敛**：`work_order_status.py` 增 `OPERATION_STATUS_PENDING/RUNNING/COMPLETED/CANCELLED` + `OPERATION_STATUSES`（值不变）；新增代码只用常量；同步替换 3 处既有字面量（行为不变，closure 21 个用例回归）。

### S6 应产出基准量单一计算点

- **证据**：无「工序应产出量」计算入口；容差若在服务内联计算，UI/报表会各算一份。
- **收敛**：`ProductionReportingService.expected_output_qty(operation) -> Optional[float]`（`def_output.qty × planned_qty / base_qty`，缺任一要素返回 `None` 而非抛错）。容差、UI、后续报工共用此入口。

### S7 参数落库迁移

- **证据**：参数定义靠迁移播种；`v388` 是一次性历史种子，**新增参数不会自动进 `control_parameter_defs`**，用户无法在配置界面调整，只能吃代码默认值。`v394` 是单参数补种的既有模板。
- **收敛**：新增 `meta/migrations/v395__production_rule_parameters_seed.py`，照 `v394` 模板：定义从 `PARAMETERS` 取、幂等（`[NEW]` / `[SYNC]`）、`verify`、`rollback`、`downgrade`。**迁移文件不得重复写默认值**。属数据迁移，非 DDL，不违反「不改表结构」。

### S8 规则码治理覆盖

- **证据**：`test_rule_trace.py::test_all_work_order_and_state_codes_registered` 只扫 `WO_` / `ST_` 前缀模块常量，`PRODUCTION_*` 新码无人强制。
- **收敛**：扫描前缀扩为 `('WO_', 'ST_', 'PRODUCTION_')`；`CASE_` 既有独立用例保留。

---

## 1. 调研结论（外部对标）

### 1.1 WM 规则模型五要素

| 要素 | 含义 | 本项目真源 |
|---|---|---|
| 状态域 | 允许的状态集合，含多终态 | `work_order_status.py` |
| 转换矩阵 | 状态 × 动作 → 允许/禁止 | `work_order_lifecycle_guard_interceptor.py` |
| 规则束 | 条件 + 动作（block / warn / 需审批 / 需原因） | `RULES` + `rule_traces` |
| 参数分档 | 阈值按组织/物料组取值 | `ControlParameterResolver` |
| 留痕 | 每次判定可查可审 | `rule_traces` |

### 1.2 ISA-95 L3 生产作业层对标

| 维度 | SAP PP | Oracle Fusion Mfg | Opcenter | Apriso | 本项目 |
|---|---|---|---|---|---|
| 状态机 | 订单 7 态 + 工序 | 预定义 6 态 | 订单/工序双层 | 三层 | 工单 6 态 + 工序 4 态（有） |
| 工序确认 | CO11N 确认单 | Operation 事务 | 工序报工 | 工序报工 | `production_tasks`（有） |
| 数量容差 | OPK4 超/欠产 | Overcompletion | 上下限 | 上下限 | **缺** |
| 消耗规则 | 反冲/手工/按工序 + 超耗 | Backflush + 容差 | 消耗规则 | 消耗规则 | 反冲有，**超耗容差缺** |
| 顺序守卫 | OPKG | Sequence enforcement | 前序未完成禁止开工 | 同左 | **缺** |
| 谱系 | 批次/序列号 | Lot/Serial | 谱系 | 谱系 | 序列号有，**批次缺** |
| 幂等 | 确认号唯一 | 请求 ID | 命令 ID | 命令 ID | `client_token`（有） |

---

## 2. 现状盘点（以代码为准）

### 2.1 已具备（勿重复实现）

| 能力 | 落点 |
|---|---|
| 报工事实头（三量 / 报废原因 / 处置 / 批次 / 检验回链 / 外协） | `production_tasks`、`production_task_outputs` |
| 幂等 `client_token` | `ProductionReportingService._event_posted` |
| 反冲（`flushing_principle` 四值） | `_post_backflush` |
| 报废原因必填、返工批必填、处置合法性 | `_report` |
| 工艺参数采集必填 | `_assert_required_parameters` |
| 工序量投影 + 4 态归约 | `status_reducers._reduce_operation_status` |
| TECO / 关闭前置 | `WO_TECO_COUNT_POINT_PENDING` / `WO_CLOSE_OPERATION_PENDING` |
| 序列号谱系 | `SerialNumberService.genealogy` |

### 2.2 结构性缺口

1. 报工错误码为裸字符串，不在 `RULES`、不产生 trace。
2. 无产出超/欠产容差。
3. 无工序顺序守卫（`seq` 仅排序用）。
4. 倒冲消耗不与 `qty_required` 比较。
5. 无报工冲销、无批次谱系、无实际工时。

---

## 3. 差距与优先级

| ID | 差距 | 优先级 | 依赖 |
|---|---|---|---|
| S1-S8 | 单一事实违规（见 §0.2） | P0 | — |
| G1 | 报工规则码未入册、无 trace | P1 | S1 S2 S8 |
| G2 | 产出超/欠产无容差 | P1 | S3 S4 S6 S7 |
| G3 | 无工序顺序守卫 | P1 | S3 S4 S5 S7 |
| G4 | 倒冲无超耗容差 | P1 | S3 S7 |
| G5 | 无报工冲销 | P2 | — |
| G6 | 批次谱系缺失 | P2 | — |
| G7 | 无实际工时 | P2（需改表，独立 spec） | — |
| G8 | 报工不校验资源资质 | P3 | — |

---

## 4. P1 实现

### P1-1 报工规则码入册与留痕

**入册清单**（`asset_rule_codes.py`；`rule_key` 全部由 S1 的 helper 生成）：

| 规则码 | rule_key 生成式 | severity |
|---|---|---|
| `PRODUCTION_SCRAP_REASON_REQUIRED` | `state_machine_key('production_task.report')` | block |
| `PRODUCTION_DISPOSITION_REQUIRED` | 同上 | block |
| `PRODUCTION_REWORK_BATCH_REQUIRED` | 同上 | block |
| `PRODUCTION_OUTPUT_ALREADY_REPORTED` | 同上 | block |
| `PRODUCTION_OVER_TOLERANCE` | `control_parameter_key(PARAM_PRODUCTION_OVER_TOLERANCE_PCT)` | warn |
| `PRODUCTION_UNDER_TOLERANCE` | `control_parameter_key(PARAM_PRODUCTION_UNDER_TOLERANCE_PCT)` | warn |
| `PRODUCTION_CONSUMPTION_OVER_TOLERANCE` | `control_parameter_key(PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT)` | warn |
| `PRODUCTION_MEASUREMENT_REQUIRED` | `control_parameter_key(PARAM_PRODUCTION_MEASUREMENT_ENFORCED)` | block |
| `WO_OP_SEQUENCE_VIOLATION` | `state_machine_key('work_order_operation.sequence')` | block |

**不入册**（入参/存在性校验，保持 `InventoryError` 直接抛）：`TASK_FEATURE_DISABLED`、`PRODUCTION_KIND_INVALID`、`PRODUCTION_TASK_EXISTS`、`PRODUCTION_TASK_NOT_FOUND`、`TASK_LINE_REQUIRED`、`PRODUCTION_OUTPUT_REQUIRED`、`PRODUCTION_QTY_INVALID`、`PRODUCTION_DISPOSITION_INVALID`、`PRODUCTION_REWORK_SOURCE_INVALID`、`PRODUCTION_REVERSE_TO_READY_CANNOT_COMPLETE`。

**实现**：

- 报工入口 `report()` 生成一次 `trace_id`（uuid4 hex），请求内多次判定共用。
- 判定点调用 `trace_code(self.ds, code=..., trace_id=..., object_type='production_task', object_id=task_id, inputs={...})`；`InventoryError.details` 统一带 `{trace_id, rule, object_type, object_id}`（与 `WorkOrderError.details` 同形，前端共用展示逻辑）。
- 不新增 `_trace` 私有方法（S2 已收敛为 `trace_code`）。

**测试**：5 个判定各 1 用例（`InventoryError` + `details['rule']` + `rule_traces` 1 条）；正常报工不落 trace。

### P1-2 产出超产 / 欠产容差

**参数**（只登记在 `PARAMETERS`）：

| 参数码 | value_type | 默认 | 说明 |
|---|---|---|---|
| `asset.production.tolerance_mode` | enum `off\|warn\|block` | `off` | 总开关 |
| `asset.production.over_tolerance_pct` | number | `0` | 允许超产 % |
| `asset.production.under_tolerance_pct` | number | `0` | 允许欠产 %（终报校验） |

**校验（`_report` 内）**：

```
expected = self.expected_output_qty(operation)      # S6，None 则跳过
reported = SUM(production_task_outputs.qty_good)    # 事实行聚合，见下
over  : reported > expected * (1 + over_pct/100)
under : 仅当本次将工序置 completed 时，reported < expected * (1 - under_pct/100)
```

- **数量口径（SSOT）**：以 `production_task_outputs` 事实行聚合为准；`production_tasks.qty_good` 与 `work_order_operations.qty_confirmed` 都是投影，容差逻辑**禁止**读它们，避免投影滞后/重复计数。
- `mode=off` 跳过；`warn` → `trace_code` 落 `override`（S2）后放行；`block` → 落 `block` + `InventoryError`。
- 维度：`dims_for_work_order(self.ds, work_order)`（S4）。

**测试**：off/warn/block × 超/欠产 = 6 用例；`expected` 为 `None` 时跳过；断言行数不受影响。

### P1-3 工序顺序守卫

- **参数**：`asset.production.sequence_enforcement`（enum，默认 `off`）。
- **规则码**：`WO_OP_SEQUENCE_VIOLATION`。
- **校验点**：`_create_production_task` 与 `_report` 共用 `_assert_sequence(operation, task)`。
- **前序定义**：

```
同 work_order 内 seq < 当前工序 seq
且 count_point = 1                        # 列名是 count_point（无 is_ 前缀）
且 is_outside_processing = 0
且非返工任务（production_tasks.source_task_id 为空）
状态必须 = OPERATION_STATUS_COMPLETED     # S5 常量
```

- 并行序列：工序归入 `work_definition_sequences.seq_type='parallel'` 且同组时豁免（用 `sequence_id` 比对；缺 `sequence_id` 退化为 seq 顺序）。
- 外协 / 返工豁免必须有测试，防止误杀。

### P1-4 倒冲超耗容差

- **参数**：`asset.production.consumption_over_tolerance_pct`（number，默认 `0`），开关复用 `asset.production.tolerance_mode`。
- **规则码**：`PRODUCTION_CONSUMPTION_OVER_TOLERANCE`。
- **口径（SSOT）**：

```
required  = work_order_components.qty_required      # 组件定额 × 计划量
consumed  = COALESCE(qty_consumed, 0) + 本次反冲量  # 消耗口径，不是 qty_issued
```

- `required <= 0` / 为空 → 跳过；`qty_consumed` 为 NULL 按 0 处理。
- 领料超容差用 `qty_issued`（M3 已实现），生产超耗用 `qty_consumed`，**两处不得互相替代**，代码注释与文档同步标注。

---

## 5. P2 / 不做

| 编号 | 内容 | 备注 |
|---|---|---|
| P2-1 | 报工冲销 | 反向写事实行 + 库存反向事务同事务；规则码 `PRODUCTION_REVERSE_NOT_ALLOWED` |
| P2-2 | 批次谱系读模型 | 先确认 `batch_transactions` 是否可承载，不在本 spec 扩表 |
| P2-3 | 实际工时 | 需表结构变更 → 独立 spec |
| P3 | 资源资质校验 | 依赖资质主数据 |
| 不做 | B2MML / PackML / APS 排程 | — |

---

## 6. 登记表

### 6.1 规则码

见 P1-1 表（9 个，全部入 `RULES` 且产生 trace）。

### 6.2 参数码

| 参数码 | 类型 | 默认 | 维度 |
|---|---|---|---|
| `asset.production.tolerance_mode` | enum | `off` | org / item_group |
| `asset.production.over_tolerance_pct` | number | `0` | org / item_group |
| `asset.production.under_tolerance_pct` | number | `0` | org / item_group |
| `asset.production.consumption_over_tolerance_pct` | number | `0` | org / item_group |
| `asset.production.sequence_enforcement` | enum | `off` | org / item_group |
| `asset.production.measurement_enforced` | bool | `true`（维持现状） | org / item_group |

> 默认值只在 `PARAMETERS` 写一次；服务读 `typed_default()`；落库走 `v395`。

---

## 7. 实施顺序（每步独立提交）

| 阶段 | 内容 | 提交性质 |
|---|---|---|
| A | S1 S2 S4 S5 S8 | 纯收敛，无行为变更；A 完成即验证全量回归 |
| B | S3 + S7（`v395` 空值参数：先只加 mode 三个） | 参数基建 |
| C | P1-1 规则码入册 + 留痕 | 行为：仅新增 trace |
| D | P1-2 / P1-3 / P1-4（可并行） | 行为：默认 `off` 不变 |

依赖：P1 全部依赖 A；G2/G3/G4 依赖 B；P1-2/3/4 共用 `expected_output_qty` 与 `dims_for_work_order`，不得自行内联。

**风险**：A 阶段改的是共享文件（`rule_keys` / `rule_trace` / `asset_rule_codes` / `work_order_status`），须一次跑完全部受影响测试再提交；`v395` 只写 `control_parameter_defs` / `control_parameter_values`，回滚用迁移 `rollback`，不回滚代码。

---

## 8. 测试清单

| 文件 | 类型 | 覆盖 |
|---|---|---|
| `meta/tests/service/test_rule_trace.py` | 改 | `RULES` 全键 `split_key` 可解析；`decision_for` 三档；`trace_code` 落 override；`PRODUCTION_` 前缀入册校验 |
| `meta/tests/core/test_rule_keys.py` | 新增（若无） | `state_machine_key` 往返 `split_key` |
| `meta/tests/core/test_asset_rule_params.py` | 新增（若无） | `PARAM_*` ↔ `PARAMETERS` 一一对应；`typed_default` 类型与往返 |
| `meta/tests/service/test_production_reporting.py` | 改 | P1 全部用例（约 17 个） |
| `meta/tests/service/test_work_order_closure.py` | 回归 | S5 常量替换后 21 用例不变 |
| `meta/tests/service/test_production_status_projection.py` | 回归 | 顺序守卫不改量投影 |
| `meta/migrations/v395__production_rule_parameters_seed.py` | 新增 | 自带 `verify` / `rollback` |

执行：逐个 `python d:\filework\test.py --file <绝对路径>`；全量 `--all` 后须再跑 `--failed` 确认。

---

## 9. 验收矩阵

| 验收项 | 判据（可执行） |
|---|---|
| 规则键单源 | `grep -n "'state_machine:" meta/core/asset_rule_codes.py` 无命中（除 helper 内）；`RULES` 全键 `split_key` 非 None |
| 决策单源 | `grep -n "decision='" meta/services/production_reporting_service.py` 无命中 |
| 默认值单源 | `grep -rn "default_of\|typed_default"` 覆盖所有参数读取；服务内无新数字字面量默认值 |
| 参数可配置 | `v395` `verify` PASS；DB 中 6 个参数 `control_parameter_defs` 存在且 `default_value` 与 `PARAMETERS` 一致 |
| 维度单源 | `grep -rn "resolve_work_order_org" meta/services/production_reporting_service.py` 无命中（只用 `dims_for_work_order`） |
| 状态词单源 | `grep -rn "'completed'" meta/services/production_reporting_service.py meta/services/status_reducers.py` 无命中 |
| 数量口径 | 容差逻辑内不出现 `qty_confirmed`；超耗逻辑内不出现 `qty_issued` |
| 零行为突变 | 新增开关默认值下，既有 production 17 / closure 21 / rule_trace 11 用例全绿 |
| 不改表结构 | 本期无 DDL；`schemas/generated_schema.sql` 不变 |
