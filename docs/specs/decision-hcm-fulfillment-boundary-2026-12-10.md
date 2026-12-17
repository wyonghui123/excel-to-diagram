# HCM 考勤 ↔ 履约执行：跨域契约决策

> v1.0 · 2026-12-10 · 性质：**决策建议（跨域契约冻结 F-1 ~ F-5）**
> 输入：
> - [履约执行规格 §13.10–§13.13](file:///d:/filework/excel-to-diagram/docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md#L1026-L1210)
> - [考勤与假勤实施规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-hcm-attendance-leave-2026-12-10.md)
> - [考勤假勤拍板建议](file:///d:/filework/excel-to-diagram/docs/specs/decision-hcm-attendance-2026-12-10.md)
> 边界：本文只冻结两域接口语义，不改任何一方对象结构；字段增删仍按各自 spec 的 P7 / Phase A 回填。
> 结论：履约侧 §13.10–13.12 的**定位成立**（HCM = 下游消费者 + 可用性提供方），但有 5 处契约必须改，否则 Phase A 联调期对不上账。

---

## 0. 决策总表

| # | 冲突/缺口 | 裁定 | 改动方 | 可逆性 |
|---|---|---|---|---|
| C1 | 履约假设“HCM 消费 `time_entry` 做考勤结算”，HCM 实际只认打卡 + 排班 | **补“作业报工作为考勤证据源”**，并定优先级 `punch > time_entry > MANUAL` | HCM | 高 |
| C2 | `ot_minutes ≤ minutes` 挡掉休息日/节假日与跨夜加班 | 改为“`ot_minutes ≤ 当日考勤应出勤上限或排班时长`”，跨夜按 `day_start_time` 归属 | 履约 | 高 |
| C3 | C20 恒等式 `Σ approved = Σ time_entry` 未扣休息与取整 | 改为**原始口径对账 + 容差**，净工时另立口径 | 履约 | 高 |
| C4 | F-2 状态词表缺 `cancelled`，且 HCM Phase A 无“工时审批”对象 | F-2 扩为四态；Phase A 明确“工时免审批”，只有日结果冻结/申诉 | 双方 | 高 |
| C5 | 幂等键两套（`origin_key` vs `(source, external_id)`），设备来源命名不一致 | 统一 `origin_key` 格式；HCM 打卡 `external_id` 直接复用；`hcm_device` 为唯一来源名 | 双方 | 中（需回填历史） |

---

## 1. 仲裁原则（先定原则，再谈字段）

1. **L1 采集在执行域，L2 认定在 HCM，L3 成本计费读 L1 或 L2**——履约侧的三层划分保留。
2. **同一时间事件只有一个 `origin_key`**，HCM 修正是“回填认定结果 + `revision` 递增”，不新建第二条。
3. **请假不是工时**：只落 `resource_availability(source='hr')`，不写 `time_entry`（与 HCM K3/K10 一致）。
4. **薪酬单价永不进履约域**：履约只认 cost / bill；HCM 的 `attendance_payroll_input` 是唯一发薪口径（与 HCM K8 一致）。
5. **对账差异不自动覆盖**，落 C20 / C21 人工处理。

---

## 2. C1：考勤证据链（最关键）

**问题**：履约 §13.11 写“HCM 消费 L1 事件，回传认定结果”，但 HCM 的 `attendance_daily_result` 由 `attendance_punch_record + attendance_schedule` 判定，`time_entry` 不参与。结果是同一天两套工时永远对不上。

**裁定**：HCM 日结果引入**证据源优先级**，作业报工是有条件证据，不是替代打卡。

| 优先级 | 证据 | 适用条件 | 冲突处理 |
|---|---|---|---|
| 1 | `attendance_punch_record`（打卡） | 一律 | 打卡优先，报工只做补充 |
| 2 | `time_entry`（作业/工序报工，`source_system='erp'`） | 人员有作业锚点且当日无完整打卡 | 作为“有效工作证据”，参与净工时计算 |
| 3 | `MANUAL`（补签/主管确认） | 前两者均缺失 | 需审批并留痕 |

**实现要点**：

- HCM 读取 `time_entry` 只读视图（`origin_key`、`employee_id`、`work_date`、`started_at/ended_at`、`minutes`、`work_ref`），不写回。
- 日结果增加 `evidence_source`（PUNCH / TIME_ENTRY / MIXED / MANUAL），可审计。
- 若 `hcm_time_sync=authoritative`，HCM 认定值优先；`off` 时两边各记，C20 只报警不阻断。

**对 HCM spec 的修订**：`attendance_daily_result` 增加 `evidence_source`；§5 日结果伪代码补“无打卡时回退 `time_entry`”分支。

---

## 3. C2：加班语义与校验

**问题**：`ot_minutes ≤ minutes` 假定加班一定附着在正常工时上；休息日/节假日加班、跨夜班会被误判。

**裁定**：

1. `ot_minutes` 是 **HCM 认定值**，不是履约原始值；`time_entry.ot_minutes` 只是投影。
2. 校验改为：`ot_minutes ≤ 考勤日应出勤上限 + 排班时长`（工作日）或 `≤ 实际报工时长`（休息日/节假日），由 HCM 计算，履约不重复校验。
3. 跨夜：`work_date` 归属以 HCM `day_start_time` 为准；履约 `time_entry` 允许保留自然日切分，但推送 HCM 时带 `started_at/ended_at`，由 HCM 重新归属。
4. 休息日加班允许 `minutes = ot_minutes`，不要求存在正常班次。

**对履约 spec 的修订**：验收 50 改为“`ot_minutes` 由 HCM 回填且 ≤ HCM 当日认定工时上限；履约不做 `≤ minutes` 硬校验”。

---

## 4. C3：C20 对账口径

**问题**：`worked_minutes` 是“扣休息 + 取整后”净工时，与 `time_entry.minutes` 原始值天然不等；C20 恒等式必然失败。

**裁定**：分两级对账，不再用一个恒等式。

| 级别 | 口径 | 公式 | 用途 |
|---|---|---|---|
| 原始对账 | 打卡原始分钟 vs 报工原始分钟 | `Σ raw_punch_minutes` ≈ `Σ time_entry.minutes`，容差 ±5 分钟/人/日 | 发现漏打卡、重复报工 |
| 认定对账 | HCM 认定工时 vs 履约已认定工时 | `Σ approved_minutes` = `Σ time_entry.minutes - break - rounding`，按配置容差 | 发薪与计费一致性 |

**配置项**：`reconciliation_tolerance_minutes`（默认 5），`rounding_policy` 复用 `attendance_punch_rule.rounding_mark_minutes / rounding_break_minutes`。

**对履约 spec 的修订**：C20 描述与验收 36（工时恒等式）改为“原始 / 认定两级 + 容差”，不再要求净工时等于原始分钟。

---

## 5. C4：审批状态与词表

**问题**：F-2 只有四态且 HCM Phase A 没有工时审批对象；HCM 假期/加班有 `CANCELLED`，对不上。

**裁定**：

1. F-2 扩为：`not_submitted / submitted / approved / rejected / cancelled / expired`。
2. HCM Phase A **不建独立工时审批**：`approved` 语义 = 日结果冻结（`attendance_daily_result` 锁定 + `calc_version` 定版）；`rejected` = 异常申诉驳回；`cancelled` = 申请撤销；`expired` = 超期未处理。
3. `timesheet.status='approved'` 仍是劳务结算审批，与 F-2 互不替代（保留履约侧现约定）。

**对 HCM spec 的修订**：`attendance_daily_result` 增加 `review_status`（OPEN / FROZEN / DISPUTED / CANCELLED）；事件清单补 `attendance.daily.disputed` / `attendance.daily.frozen`。

---

## 6. C5：标识与命名统一

| 项 | 统一值 | 说明 |
|---|---|---|
| 幂等键 | `origin_key = {source_system}:{biz_object}:{object_id}:{event_seq}`，≤120 字符 | HCM 打卡的 `external_id` 直接作为 `object_id` 段 |
| 来源枚举 | `erp` / `hcm` / `hcm_device` / `device` / `supplier` | 设备打卡统一 `hcm_device`，不再用 `DEVICE` 作为 `source_system` |
| 外部引用 | `external_ref` | HCM 侧新增可空列，指向 `origin_key` / 请假的 `absence_request.id` |
| 日期归属 | `day_start_time` | 跨夜统一以 HCM 工作日起点归属 |

**对 HCM spec 的修订**：`attendance_punch_record` 增加 `source_system`、`origin_key`（可空、唯一）；`overtime_record` 增加 `origin_key`、`external_ref`；`absence_request` 增加 `external_ref`。

---

## 7. S1–S5 语义缺口

| # | 缺口 | 裁定 |
|---|---|---|
| S1 | 请假投影字段 `external_ref` 在 HCM 无对外暴露；撤销语义（缩短 `end_at`）与 HCM `REVERSE` 不一致 | HCM 输出 `external_ref = absence_request.id`；取消事件同时缩短投影区间，台账仍写 `REVERSE` |
| S2 | HCM 无 `origin_key` / `source_system`，P7 才能对接 | **Phase A 就加可空列**（成本≈0），不等 P7 |
| S3 | 人员主数据归属不清（履约假设 HCM 主，考勤 spec 不拥有主数据） | core HR 为唯一主；HCM / 履约均为投影；`resource.external_worker_id` 由 core HR 发号 |
| S4 | 加班成本无法按工单归集（日结果无作业维度） | Phase A 明确“加班成本只按人/部门”；若要按工单，日结果加可选 `work_ref_type/id` 分摊行（Phase B） |
| S5 | 设备打卡来源命名与幂等键两套 | 并入 C5 |

---

## 8. 修订清单（按归属）

### 8.1 HCM 考勤 spec

| # | 位置 | 修订 |
|---|---|---|
| 1 | §2.2 `attendance_punch_record` | 增 `source_system`、`origin_key`（可空唯一）、`external_ref` |
| 2 | §2.5 `overtime_record` | 增 `origin_key`、`external_ref` |
| 3 | §2.4 `absence_request` | 增 `external_ref` |
| 4 | §2.6 `attendance_daily_result` | 增 `evidence_source`、`review_status` |
| 5 | §5 日结果判定 | 补“无打卡回退 `time_entry`”分支与证据优先级 |
| 6 | §5.7 事件 | 增 `attendance.daily.frozen` / `attendance.daily.disputed` |
| 7 | §10 | 增跨域契约引用（本文） |

### 8.2 履约执行 spec

| # | 位置 | 修订 |
|---|---|---|
| 1 | §13.11.3 / 验收 50 | `ot_minutes` 改为 HCM 认定值，去掉 `≤ minutes` 硬校验 |
| 2 | §13.7.3 C20 / 验收 36 | 两级对账 + 容差，不再用净工时恒等式 |
| 3 | §13.13.1 F-1~F-3 | F-1 格式固定；F-2 扩六态；F-3 假别映射保留 |
| 4 | §13.12.2 | 增第 5 项能力：证据源标注与日结果冻结回传 |

---

## 9. 待确认（不阻塞契约冻结）

| # | 事项 | 确认方 |
|---|---|---|
| V1 | 作业报工作为考勤证据是否被劳动监察认可（需保留打卡兜底） | HR 合规 |
| V2 | 加班上限 36 小时/月是否做硬阻断或仅预警 | HR 合规 |
| V3 | 加班成本是否必须按工单/项目分摊 | 财务 |
| V4 | 历史打卡无 `external_ref` 的回填策略 | 数据迁移 |