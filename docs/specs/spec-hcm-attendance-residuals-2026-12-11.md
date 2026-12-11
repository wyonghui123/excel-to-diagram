# HCM 考勤 / 假期 Phase A 遗留项规格（R1–R4）

> v1.0 · 2026-12-11 · 性质：**实现规格（待评审）**
> 上游：[roadmap-hcm-2026-12-10.md](roadmap-hcm-2026-12-10.md) §5.2 与 [spec-hcm-attendance-leave-2026-12-10.md](spec-hcm-attendance-leave-2026-12-10.md) §5 A6 / §12.11
> 前置：Phase A（A1–A6）已落码，v500–v517；本规格只处理**收尾缺口**，不扩 Phase B 范围

## 0. 范围与结论

| # | 遗留项 | 结论 | 优先级 |
|---|---|---|---|
| R1 | 请假原因字典（原 A1 列出的 `absence_reason` 未单列） | **做**：新增 `absence_reason` 字典 BO，申请增 `reason_id` 可空外键，保留 `reason` 文本作备注 | P2 |
| R2 | time consumer set（多消费方） | **不做**：当前只有 PAYROLL 一个真实消费方，登记触发条件 | — |
| R3 | 薪资输入导出契约 | **做**：补 `READY` 就绪门禁 + 导出报文 DTO + 导出前置校验 | **P1（B1 前置）** |
| R4 | A4 规则链配置化收尾 | **做**：配置加载校验 + 默认值回显；**不新增配置表** | P2 |

**非目标**：薪资/计税引擎、社保个税计算、H15 批号模型通用化、Q1 小时工/计件口径（未决）、项目成本消费方实现、报表与看板。

## 1. R1 请假原因字典

### 1.1 现状

- `absence_request.reason` 为自由文本（`absence_request.yaml:280`，`VARCHAR(500)`），仅支持搜索（`:563`、`:591`）。
- 统计口径无法稳定聚合（同名不同写、错别字、中英混写）；薪资侧只能依赖 `absence_type.payroll_effect`，无法按原因细分带薪/无薪。
- 原 roadmap A1 明确列出 `absence_type / absence_reason / absence_plan`，实际只落了 type 与 plan。

### 1.2 决策

- 新增独立字典 BO `meta/schemas/absence_reason.yaml`（表 `absence_reasons`），**不做**枚举（原因随企业制度变化，必须租户可配）。
- `absence_request` 增可空列 `reason_id`（外键 `absence_reasons.id`），`reason` 文本保留为备注（兼容历史数据，不迁移不清理）。
- 校验规则：`reason_id` 非空时，其 `absence_type_id` 必须为空或等于申请的 `absence_type_id`（跨类型误选拦截）。

### 1.3 字段设计

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `code` | text | required，`UNIQUE(tenant_id, code)` | 原因编码 |
| `name` | text | required | 原因名称 |
| `absence_type_id` | integer | 可空，FK → `absence_types` | 空 = 适用于全部类型 |
| `sort_order` | integer | default 0 | 下拉排序 |
| `status` | enum `absence_reason_status` | ACTIVE / INACTIVE，default ACTIVE | 停用不删 |
| `org_id` / `created_at` / `updated_at` / `tenant_id` / `uid` | 标准列 | 同既有 BO | — |

- `display_name_field: name`；索引：`idx_absence_reasons_type (tenant_id, absence_type_id, sort_order)`。
- `ui_view_config`：list（code / name / type / status）、form、detail；list 提供 type 下拉筛选。
- 无 `action_runtime`（纯字典，CRUD 四码由派生通道生成，无需迁移播种）。
- 无 `approval` / `transitions` / `rules`（字典无状态机，仅 ACTIVE/INACTIVE 编辑）。

### 1.4 迁移 `v51x__hcm_absence_reason_dictionary.py`（编号按队列空闲分配；写作时 v518 已被 work_order 快照迁移占用）

1. 建表由 `python -m meta.tools.sync_schema --generate` 落到 `generated_schema.sql`（**迁移内不建表**）。
2. 迁移只做：`absence_requests` 按 PRAGMA 幂等补列 `reason_id INTEGER`；种子枚举 `absence_reason_status`（ACTIVE / INACTIVE）。
3. 补 `attendance` 侧无需改动；`verify` 校验：列存在、枚举 2 值、表存在（缺表打印 `[SKIP]` 返回 True，沿用 v517 约定）。

### 1.5 验收

- 字典 CRUD 可用；`absence_type` 为空的原因在任意类型申请下可选，非空原因只能选同类型。
- 历史申请 `reason_id` 为空时页面不报错，`reason` 文本原样展示。
- `test_schema_migration_drift.py` 通过；新增 `meta/tests/service/test_absence_reason_reference.py` 覆盖：同类型可选 / 跨类型被拒（`ABSENCE_REASON_TYPE_MISMATCH`）/ 停用原因不可选。

## 2. R2 time consumer set（决策：不做）

### 2.1 现状

- `attendance_payroll_input` 是唯一消费方载体；`attendance_payroll_input_line.source_type` 已覆盖 `DAILY_RESULT / PERIOD_SUMMARY / OVERTIME / ABSENCE / MANUAL`（`attendance_payroll_input_line.yaml:9`）。
- 项目成本侧已有独立体系（`time_entry` / `timesheet_line`），考勤分钟数进成本无真实单据、无对账需求。
- 若现在引入 `consumer_code` 或 consumer 配置表，只会产生无消费者的分支（YAGNI）。

### 2.2 决策与触发条件

- **不做**。登记触发条件（写回 roadmap §5.2 同级）：① 出现项目成本/外包结算需要「考勤分钟 → 成本过账」的真实单据；② 出现第二个薪资类外部系统需要不同列模板；③ 需要按消费方分别审计导出。
- 扩展点已预留：导出服务为纯函数（`attendance_payroll_export_service.py`），新增消费方只需在 R3 的报文 DTO 外层加 `consumer_code` 并提供列模板，不动台账与明细表。

## 3. R3 薪资输入导出契约（P1）

### 3.1 现状缺口（已核实）

| 缺口 | 证据 |
|---|---|
| `READY` 为死状态 | 枚举存在（`v490:179`、`generated_schema.sql:639`），服务内仅定义常量（`attendance_payroll_export_service.py:57`），**无任何代码置 READY** |
| 导出无就绪门禁 | `export_payroll_batch` 只拦 `BATCH_ALREADY_EXPORTED`（`:304`），DRAFT 可直接导出 |
| 导出无报文 | `export_payroll_batch` 只做状态翻转 + 汇总联动（`:307-322`），不产出任何可交付文件 |
| 空批次可导出 | 无「明细非空」校验 |
| 契约未冻结 | 10 个 `item_code` 与 4 个固定金额项定义在代码常量（`:21-53`），无对外字段说明 |

### 3.2 设计

**状态机**（补一条转换，不新增状态）：

```
DRAFT --build(明细非空)--> READY --export--> EXPORTED
  ^                          |
  +------ build(重建) -------+   # 重建时先回 DRAFT 再置 READY
```

- `build_payroll_lines` 结尾：明细数 > 0 时 `status = READY`（幂等重建先写 DRAFT，再重建，再 READY，同事务）。
- `export_payroll_batch` 新增前置校验：`status != READY` → `BATCH_NOT_READY`；明细数 = 0 → `BATCH_EMPTY`。

**报文 DTO**（新增纯函数，不改现有签名）：

```python
def build_payroll_export_payload(conn, tenant_id, batch_id) -> dict:
    """返回 {header, lines}；不写库、不 commit。"""
```

| 层级 | 字段 | 说明 |
|---|---|---|
| header | `batch_id` / `version` / `period_start` / `period_end` / `group_code` / `org_code` / `exported_at` / `currency`（默认 CNY） | 批次身份与周期 |
| line | `employee_no` / `employee_name` / `item_code` / `quantity` / `unit` / `amount`（可空）/ `source_type` / `source_id` | 一行 = 员工 × 薪资项 |

- `item_code` 固定 10 项（`ATT_WORK_MINUTES` / `ATT_OT_WEEKDAY` / `ATT_OT_REST_DAY` / `ATT_OT_HOLIDAY` / `ATT_NIGHT_SHIFT_ALLOWANCE` / `ATT_SHIFT_ALLOWANCE` / `ATT_FULL_ATTENDANCE` / `LEAVE_PAID_DAYS` / `LEAVE_UNPAID_DAYS` / `LATE_DEDUCTION`），**不配置化**（K8：只做导出，枚举即契约）。
- 金额口径沿用现约束：`FIXED_AMOUNT_ITEMS` 4 项必须带 `amount`，其余计算型项禁止带 `amount`（`:48-53`）。
- 序列化不在服务层：handler 返回 DTO，CSV/JSON 渲染由 API/前端导出通道负责——保持服务纯函数与零文件依赖。

**动作层**：`attendance_payroll_input.export` 的 handler 改为「先取 payload → 再原子置 EXPORTED → 返回 payload」；权限码与审计沿用现有 `attendance_payroll_input:export`。

### 3.3 迁移

- 无 DDL 变更（`version` / `exported_at` / `exported_by` / `status` 已具备）。
- 如需修正存量 DRAFT 且有明细的批次：迁移 `v51x__hcm_payroll_batch_ready_backfill.py`（编号顺延）将「有明细的 DRAFT」置 READY，可重跑（幂等 UPDATE）。若确认存量库无此类数据，可省略并记录理由。

### 3.4 测试与验收

- 扩展 `meta/tests/service/test_attendance_payroll_export_service.py`：
  - `build` 后状态为 READY；明细为空时保持 DRAFT；
  - DRAFT 导出 → `BATCH_NOT_READY`；EXPORTED 再导出 → `BATCH_ALREADY_EXPORTED`；
  - payload 字段完整、行数 = 明细数、`amount` 口径正确；
  - 导出后 `build` 重建 → `BATCH_EXPORTED_READONLY`；汇总联动仍为 EXPORTED。
- 验收：B1 可直接以 payload DTO 作为对接契约，无需再读库拼字段。

## 4. R4 规则链配置化收尾

### 4.1 现状（已配置，非缺口）

| 配置项 | 位置 | 兜底 |
|---|---|---|
| 制度类型 / 周期 / 标准工时 | `attendance_work_time_system.yaml`（`system_type` / `cycle_type` / `standard_daily_minutes` / `standard_weekly_minutes`） | required |
| 加班阈值 / 上限 | 同文件 `ot_daily|weekly|monthly|quarterly_threshold_minutes`、`ot_cap_minutes_*` | required / 0=不限 |
| 加班倍率 | `ot_rates`（JSON）→ `holiday_calendar_service.load_ot_rates` | 优先级：`calendar_days.ot_rate` > `ot_rates[ot_type]` > 内置默认 |
| 补贴规则 | `allowance_rules`（JSON） | 空 = 无补贴 |
| 排班合规 | `min_rest_minutes`（660）/ `max_weekly_minutes`（0=不限），v517 | 代码常量 |

### 4.2 剩余缺口与做法

1. **加载校验缺失**：`ot_rates` / `allowance_rules` 非法 JSON、负值、倍率 < 1 时静默回落默认，排障困难。
   - 新增统一解析函数（`holiday_calendar_service._loads_dict` 内）：非法 JSON → `OT_RATES_INVALID` / `ALLOWANCE_RULES_INVALID`；倍率 < 1 或非数值 → 同错误码；错误信息带 `system_id` 与字段名。
   - 不改变倍率优先级与默认值行为（仅把静默失败改为显式失败）。
2. **默认值不可见**：`min_rest_minutes` / `max_weekly_minutes` / `ot_rates` 的默认值只存在于代码。
   - schema 字段 `description` / `value_help` 补「默认 660 分钟」「0 = 不限制」「未配置时按法定 1.5/2/3 倍」说明；detail tab 已存在（v517），不加新页面。
3. **不做**：不新增 `attendance_rule` 配置表、不做规则 DSL 编辑器（与 Q5 多业务域模板化一起留给 Phase C / C4）。

### 4.3 测试与验收

- 扩展 `meta/tests/service/test_holiday_calendar_service.py`（若不存在则并入 overtime 用例）：非法 JSON / 负倍率 / 缺键 → 明确错误码；合法配置优先级不变。
- 既有 `test_attendance_schedule_generator.py` 的「无工时制度回落默认」用例保持通过（默认值未变）。

## 5. 排期与依赖

| 顺序 | 项 | 依赖 | 理由 |
|---|---|---|---|
| 1 | **R3 导出契约** | 无 | B1 薪酬输入的直接前置，工作量最小、收益最直接 |
| 2 | R4 规则配置校验 | 无 | 与 R3 同属服务层小改，可同批 |
| 3 | R1 原因字典 | 无 | 独立 BO，可并行或随后 |
| — | R2 多消费方 | 触发条件 | 不做 |

## 6. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 存量 DRAFT 批次被新门禁卡住 | 导出流程中断 | 就绪回填迁移（有明细 → READY）；导出报错信息带批次与明细数 |
| `reason_id` 外键引入后历史数据校验失败 | 表单提交被拒 | 可空列 + 仅新数据校验；存量不迁移 |
| 配置非法值由静默改显式后暴露历史脏数据 | 计算作业失败 | 先在测试库跑一遍 `load_ot_rates` 全量扫描；错误码单列，不打断其他制度 |