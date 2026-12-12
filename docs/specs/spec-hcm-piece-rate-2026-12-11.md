# HCM 计件计量（piece_rate_record）实现方案

> v1.2 · 2026-12-12 · 性质：**实现规格（Phase B1，T1–T10 已落码）**
> 落码：T5/T5b/T6/T7（`1c1174ac`、`9b097506`、`6f43d5b7`）、T8（`54e6a8a2`）、T9（`1fccec34`）、T10（`6849302c`、`4a5be467`、`1438120a`）
> 上游：
> - [roadmap §8 Q1](file:///d:/filework/excel-to-diagram/docs/specs/roadmap-hcm-2026-12-10.md#L219)（2026-12-11 已定稿）
> - [考勤假勤拍板建议 §2 Q1](file:///d:/filework/excel-to-diagram/docs/specs/decision-hcm-attendance-2026-12-10.md#L65-L78)
> - [遗留项规格 R3 导出契约](file:///d:/filework/excel-to-diagram/docs/specs/spec-hcm-attendance-residuals-2026-12-11.md)
> 边界：本文只定义**计件事实 → 薪资输入行**这一段；打卡、排班、日结果、汇总链路零改动。
> v1.1 变更：按「单一事实 / 元数据驱动 / 规范一致」审视修订 P0×3、P1×4、P2×3，并新增 §11 任务拆解。

---

## 0. 实现契约摘要

| 项 | 决定 |
|---|---|
| 产量事实归属 | 生产域（MES 报工 / `time_entry`）；HCM 不自建产量采集 |
| 对象 | 新增 `piece_rate_record`（`piece_rate_records`），一人×一日×一工序一行 |
| 单价**唯一源** | **记录上的单价快照**；`piece_rate_rule` 仅在建单时解析成快照，历史记录不随配置变更 |
| 金额计算 | `amount = round(good_qty × unit_price, 4)`，`ROUND_HALF_UP`，服务计算，前端/导入只读 |
| 精度 | 统一 **4 位小数**，与 `attendance_payroll_input_line.amount` 一致，导出不再二次舍入 |
| 导出 | `item_code=ATT_PIECE_RATE_AMOUNT`、`unit=PIECE`、`source_type=PIECE_RECORD` |
| 加班基数 | 期间派生值 `rate = Σamount / (Σminutes/60)`，**不落库**；无工时 → 拒绝生成加班行 |
| 写表归属 | `piece_rate_service` **只产 DTO**；`attendance_payroll_input_lines` 仍由 `attendance_payroll_export_service` 独占写 |
| 前置依赖 | R3 导出契约先落地（第三类项「计算型且带金额」） |
| Phase A 改动 | **零**。撤销“预留 3 个枚举位”：R3 未定稿前枚举还会变，先落即成死枚举 |
| 不做 | 阶梯/排名/比例定价、批号维度、多工序工时分摊算法、最低工资自动兜底（只预警） |

---

## 1. 范围与非目标

**做**：计件记录的建/改/确认/冲正；期间计件工资率派生；导出为薪资输入行；与日结果加班分钟数拼接为加班费行。

**不做**：
- 不做产量采集界面（产量由 MES/报工推送或 Excel 导入，走现有 `import_export_service`）。
- 不做计件单价审批流（B1 用记录快照单价，配置对象见 §10 V1）。
- 不把计件金额写入 `attendance_daily_result` / `attendance_period_summary`（HCM 日结果仍只表时间口径）。
- 不引入 `batch_no` 维度（与 roadmap §5.2 H15 结论一致）。
- **禁止新增计件工资率缓存表**（`rate` 永远读时派生，与 `absence_ledger` 读时求和口径一致）。

---

## 2. 数据模型 `piece_rate_record`

### 2.1 元数据要素（缺一项即视为未完成）

| 元数据 | 取值 |
|---|---|
| `id` / `name` / `table_name` | `piece_rate_record` / 计件记录 / `piece_rate_records` |
| `display_name_field` | `work_date` |
| `aspects` | `[audit_aspect]` |
| `semantics` | `category: core_entity`，`aliases: [计件记录, 计件工资明细, piece rate]`，每字段补 `meaning`，可筛选字段补 `filterable/filter_type/filter_label/filter_scope` |
| `deletion_policy` | `mode: restrict`；`status=CONFIRMED` 禁删（服务层拦截，DB 不建软删） |
| `org_scope` | `mode: direct`，`field: org_id`，`write_check: true` |
| `audit` | `create: all`；`update: changed_only`（排除 `id/created_at/updated_at`）；`delete: business_only` |
| `value_help` | `employee` / `org` / `item` / `work_order` / `time_entries` 全部走 `source.type: bo` + `apply_target_permissions: true` + `binding_strength: strict` |
| `ui_view_config` | list（列：work_date / employee_id / item_id / process_code / good_qty / good_qty 金额 / source_type / status；筛选：日期段 + 状态 + 来源；动作：确认、冲正）+ detail（tabs：计量 / 来源 / 状态）+ form（3 段：人员与日期 / 产量与单价 / 来源与状态） |
| 枚举载体 | `status`、`source_type` 用 `enum_values` + `value_help.enum_type_id`（`piece_rate_status` / `piece_rate_source`），由迁移种子；**不用代码内常量表** |

### 2.2 字段

标准列（`tenant_id` / `created_at` / `updated_at` / `created_by`）由 schema 生成器补齐，不在 YAML 手写。
类型写法一律 `type: decimal` + `constraints.numeric_range.decimal_places`（不写 `decimal(18,4)`）。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | integer | PK | 技术主键 |
| `employee_id` | integer | 必填，ref `employee` | 计件人 |
| `work_date` | date | 必填，可筛选 | 产量归属工作日（跨夜按 `day_start_time` 归属，与 C5 一致） |
| `org_id` | integer | 可空，ref `org` | 归属组织（直接作用域） |
| `item_id` | integer | 可空，ref `item` | 产出物料 |
| `process_code` | string(64) | 可空 | 工序/工位编码 |
| `work_order_id` | integer | 可空，ref `work_order` | 工单来源（成本归集用） |
| `time_entry_id` | integer | 可空，ref `time_entries` | 报工来源（工时追溯用） |
| `source_type` | string(16) | 必填，`MES` / `WORK_REPORT` / `MANUAL`，默认 `MANUAL` | 产量来源（代码串枚举） |
| `origin_key` | string(120) | 必填，**唯一** | 幂等键 `{source}:{object}:{id}:{seq}`；`MANUAL` 由服务生成 `manual:{uuid4}`，**不留 NULL** |
| `good_qty` | decimal | 必填，≥0，4 位小数 | 良品数 |
| `defect_qty` | decimal | 默认 0，≥0，4 位小数 | 次品数（**不参与计价**，仅统计） |
| `unit_price` | decimal | 必填，>0，6 位小数（生成器不支持则降 4 位） | 单价（元/件）**快照** |
| `amount` | decimal | 必填，4 位小数，只读 | `round(good_qty × unit_price, 4)`，唯一计算源 |
| `minutes` | integer | 可空，≥0 | 工序工时快照（加班基数分母）；类型与 `time_entries.minutes` 对齐，落码前核对 |
| `status` | string(16) | 必填，`DRAFT` / `CONFIRMED` / `REVERSED`，默认 `DRAFT` | 记录状态 |
| `reversal_of_id` | integer | 可空，自引用 | 冲正负数行指向原记录 |

索引：
- `uq_piece_rate_origin`：`(tenant_id, origin_key)` 唯一（因 `origin_key` 非空，无需部分索引）
- `idx_piece_rate_employee_date`：`(employee_id, work_date)`
- `idx_piece_rate_work_order`：`(work_order_id)`

关系：`employee` / `org` / `item` / `work_order` / `time_entries` 均 N:1 真外键；`reversal_of_id` 自引用。

### 2.3 状态机

```
DRAFT ──confirm──> CONFIRMED ──reverse──> REVERSED（原记录置位）
                     └── 冲正同时生成一条负数行：status=CONFIRMED，reversal_of_id=原记录
DRAFT ──delete──> (物理删除)
```

规则：
1. 冲正产生的**负数行状态直接 `CONFIRMED`**（即时生效），`good_qty` / `amount` 取负。
2. 一条 `CONFIRMED` 记录**只允许冲正一次**；重复冲正 → `PIECE_RECORD_ALREADY_REVERSED`。
3. 禁止对负数行再冲正 → `PIECE_REVERSAL_OF_REVERSAL`。
4. `REVERSED` 记录不可改、不可删。
5. **批内锁定不落到记录上**：判定 `PIECE_RECORD_LOCKED` 时反查 `piece_rate_record.id → line.source_id → batch.status=EXPORTED`，记录本身**不新增** `exported_at` / `batch_id` 字段（避免第四份状态）。冲正前需按 R3 把批次重建回 `DRAFT`。

---

## 3. 业务规则

1. **金额只由服务计算**：`round(good_qty * unit_price, 4)`，`ROUND_HALF_UP`。导入/API 传入的 `amount` 一律忽略并覆盖（不报错，避免 MES 精度口径差异导致批量失败）。
2. **单价单一来源**：结算只读 `unit_price` 快照。若后续接入 `piece_rate_rule`，**只在建单/改单时**解析写入快照，已确认记录不回溯。解析入口 `resolve_unit_price(...)` 在 B1 直接返回入参值。
3. **幂等**：`origin_key` 必填且唯一。同 `origin_key` 重复推送 → **UPDATE**（仅 `DRAFT`；`CONFIRMED` 返回 `PIECE_RECORD_CONFIRMED_READONLY`），不新增。
4. **与报工不共享幂等键**：一次 MES 事件可能同时产生 `time_entry`（工时）与 `piece_rate_record`（产量），两者是两条独立事实，**各自独立 `origin_key`**，不得互相覆盖。
5. **工时口径**：`minutes` 是**工序工时快照**，来源优先级 `time_entry_id → 入参`；**不与 `attendance_daily_result.worked_minutes` 做恒等式对账**（日结果含非计件工时）。
6. **次品/返工**：`defect_qty` 不计价；返工是否二次计件由推送侧决定（同 `item_id` 再推一条），HCM 不做规则。
7. **工时缺失**：`minutes` 空允许保存，但不进入加班基数分母；整期间 `Σminutes = 0` 时导出拒绝生成加班行（`PIECE_OT_RATE_UNAVAILABLE`）。
8. **跨期**：按 `work_date` 归属期间，不以创建时间归属。

---

## 4. 加班基数口径

```
期间计件工资率 rate = Σ amount(CONFIRMED, period) / ( Σ minutes(CONFIRMED, period) / 60 )   # 元/小时
加班费 = (ot_minutes / 60) × rate × ot_rate(ot_type)
```

- `ot_minutes` 取 `attendance_daily_result`（HCM 认定值，C2），不由计件记录推导。
- `ot_rate` 复用 `attendance_work_time_system.ot_rates`，未配置用内置默认（1.5 / 2 / 3），与现有 `_OT_TYPE_ITEM` 一致。
- `rate` **不落库、不建缓存表**，每次导出时按期间重算。
- **最低工资**：B1 不自动兜底。阈值来自配置读取器（`meta/core/parameter_reader.py`，参数键 `attendance_piece_min_hourly_wage`），`rate` 低于阈值时导出行打 `PIECE_RATE_BELOW_MIN_WAGE` 预警并写批次 `remark`，金额照算。**禁止把阈值写成代码常量**。
- 算例：期间计件收入 8,000 元 / 计件工时 160h → `rate = 50` 元/小时；平日加班 10h → `10 × 50 × 1.5 = 750` 元。

---

## 5. 导出契约增量（依赖 R3）

R3 的 `build_payroll_export_payload(conn, tenant_id, batch_id)` 需新增第三类项：

| 类别 | 现有成员 | 校验 |
|---|---|---|
| `FIXED_AMOUNT_ITEMS` | 夜班/班次津贴、全勤奖、迟到扣款 | 必须带 `amount` |
| 计算型（禁带 amount） | `ATT_WORK_MINUTES`、`ATT_OT_*`、`LEAVE_*_DAYS` | 禁止带 `amount` |
| **新增 `COMPUTED_WITH_AMOUNT_ITEMS`** | `ATT_PIECE_RATE_AMOUNT` | **必须带 `amount` 与 `quantity`** |

行映射（`attendance_payroll_input_line`）：

| 字段 | 取值 |
|---|---|
| `item_code` | `ATT_PIECE_RATE_AMOUNT` |
| `unit` | `PIECE`（`payroll_line_unit` 种子新增） |
| `quantity` | `good_qty` 求和（冲正行为负数） |
| `amount` | `piece_rate_record.amount` 求和，**4 位小数，不再二次舍入** |
| `source_type` | `PIECE_RECORD`（代码串枚举新增） |
| `source_id` | 聚合后取首条 `piece_rate_record.id`（追溯用；精确明细查 `piece_rate_records`） |

聚合粒度：**按员工 × 薪资项**合并为一行；负数行参与同键求和（`quantity`/`amount` 自然冲抵）。不按工序拆行。

**写表归属**：计件行由 `attendance_payroll_export_service` 写入（与现有行同事务），`piece_rate_service` 只返回 DTO。

---

## 6. 服务与动作

服务：`meta/services/piece_rate_service.py`（L3，HCM 域；纯函数 + `ds` 抽象，不新建连接、不 commit、不 commit）。

| 函数 | 职责 | 错误码 |
|---|---|---|
| `compute_amount(good_qty, unit_price)` | 金额计算（唯一入口，4 位） | — |
| `upsert_from_source(conn, tenant_id, payload)` | 按 `origin_key` 幂等写入/更新 | `PIECE_RECORD_CONFIRMED_READONLY` |
| `confirm_records(conn, tenant_id, ids)` | DRAFT → CONFIRMED 批量确认 | `PIECE_RECORD_NOT_DRAFT` |
| `reverse_record(conn, tenant_id, id, reason)` | 原记录 → REVERSED + 生成负数 CONFIRMED 行 | `PIECE_RECORD_ALREADY_REVERSED` / `PIECE_REVERSAL_OF_REVERSAL` / `PIECE_RECORD_LOCKED` |
| `compute_piece_rate(conn, tenant_id, employee_id, period_start, period_end)` | 返回 `{amount_total, minutes_total, rate}` | `PIECE_OT_RATE_UNAVAILABLE` |
| `build_piece_rate_lines(conn, tenant_id, batch_id, period)` | 生成导出行 **DTO** | 无已确认记录时返回 `[]`（不定义错误码） |

动作（YAML `action_runtime`）：
- `confirm` → `piece_rate_service:confirm_handler`，权限 `piece_rate_record:confirm`
- `reverse` → `piece_rate_service:reverse_handler`，权限 `piece_rate_record:reverse`（`reason` 必填，写审计）

**域/层登记**：落码同批更新 `meta/tests/architecture/layering_baseline.json` 的 `layers.module_patterns`（`meta/services/piece_rate_service.py` → L3）与 `domains`（→ HCM 域），否则 `test_layering_contract.py` 直接失败。

**接入方式**：仅同步 API + Excel 导入，**不建后台作业**（不新增 `job_definitions`，避免无触发器的空作业）。

---

## 7. 迁移与枚举种子

- **不建表**：DDL 由 `meta/schemas/generated_schema.sql` 生成，迁移只做枚举/权限/菜单。
- 迁移编号用 `v51x` 占位（v518 已被 work_order 快照迁移占用；落码时取当前最大号 +1）。
- 迁移内容（全部按 `code` 判存在后插入，重复执行 no-op）：
  1. `payroll_item_code` 种子：`ATT_PIECE_RATE_AMOUNT`；
  2. `payroll_line_unit` 种子：`PIECE`；
  3. `piece_rate_status` 种子：`DRAFT` / `CONFIRMED` / `REVERSED`；
  4. `piece_rate_source` 种子：`MES` / `WORK_REPORT` / `MANUAL`；
  5. 权限码：`piece_rate_record:confirm` / `piece_rate_record:reverse`；
  6. 菜单与视图：`ui_view_config` 落 list/detail/form 与 `skip_auto_menu` 策略，按现有菜单注册脚本执行。

---

## 8. 测试与验收

单测落点：`meta/tests/service/test_piece_rate_service.py`（新建）。

| # | 用例 | 断言 |
|---|---|---|
| 1 | 金额计算与四位舍入 | `12.5 × 3.33333` → `41.6666`（ROUND_HALF_UP） |
| 2 | 同 `origin_key` 重复推送 | 记录数不增，字段被更新 |
| 3 | `CONFIRMED` 后重复推送 | `PIECE_RECORD_CONFIRMED_READONLY` |
| 4 | 冲正 | 原记录 `REVERSED`、负数行 `CONFIRMED`、`reversal_of_id` 正确、原记录不可改 |
| 5 | 重复冲正 | `PIECE_RECORD_ALREADY_REVERSED` |
| 6 | 冲正行再冲正 | `PIECE_REVERSAL_OF_REVERSAL` |
| 7 | 已导出批次的记录冲正 | `PIECE_RECORD_LOCKED`（反查 line→batch） |
| 8 | 期间计件工资率 | `Σamount / (Σminutes/60)` 精度到分，且无 `rate` 落库 |
| 9 | 无工时期间导出 | `PIECE_OT_RATE_UNAVAILABLE` |
| 10 | 导出标记校验（R3） | `ATT_PIECE_RATE_AMOUNT` 缺 `amount` → `PAYROLL_AMOUNT_REQUIRED`；计算型项带 amount 仍拒 |
| 11 | 计件行聚合 | 同员工多工序合并一行，`quantity`/`amount` 为合计；冲正后自然冲抵 |
| 12 | 写表归属 | `piece_rate_service` 不出现 `attendance_payroll_input_lines` 的 INSERT/UPDATE |

验收命令：
```
python d:\filework\test.py --file meta/tests/service/test_piece_rate_service.py
python d:\filework\test.py --file meta/tests/service/test_attendance_payroll_export_service.py
python d:\filework\test.py --file meta/tests/integration/test_schema_migration_drift.py
python d:\filework\test.py --file meta/tests/architecture/test_layering_contract.py
python d:\filework\test.py --file meta/tests/architecture/test_layer_write_boundaries.py
```

---

## 9. 实施顺序

| 阶段 | 内容 | 前置 | 门禁 |
|---|---|---|---|
| **P0** | R3 导出契约（第三类项 + `READY` 置位 + `build_payroll_export_payload`） | 无 | 导出服务单测全绿 |
| **P1** | YAML + 生成 DDL + 迁移种子 + `layering_baseline` 登记 | P0 | drift + layering 守卫绿 |
| **P2** | `piece_rate_service`（计算/幂等/确认/冲正/工资率） | P1 | 单测 1–9 绿 |
| **P3** | 导出接入（DTO 合并 + 聚合 + 冲抵） | P2 | 单测 10–12 + R3 回归 |
| **P4** | UI（三态 + 确认/冲正按钮）与导入模板 | P1 | 手工用例：导入→确认→冲正→导出 |

P0 属 R3 独立遗留项，P1–P4 不得越过后先做导出接入。

---

## 10. 待确认（不阻塞 P0/P1）

| # | 事项 | 确认方 |
|---|---|---|
| V1 | `piece_rate_rule`（item × process × 生效期单价）何时做——**不影响结算口径**（结算永远读快照） | 薪酬 |
| V2 | 最低工资是“只预警”还是“自动补差”（涉及参数键 `attendance_piece_min_hourly_wage` 的维护方） | 薪酬/合规 |
| V3 | MES 推送频率与补推窗口（决定 `origin_key` 保留期与幂等清理策略） | 生产 IT |
| V4 | 次品是否参与部分计价（部分客户按合格率折算） | 业务 |

> 2026-12-12：V1 / V2 已确认，决策与落点见 §12.1（D1 / D3）。

---

## 11. 任务拆解

> 编号即落码顺序；每条任务自带“改动文件 / 验收 / 依赖”。S=单文件小改，M=跨 2–3 文件，L=含新对象。

### T0 R3 前置（属遗留项 R3，不在本规格重复实现）

| ID | 任务 | 改动文件 | 验收 | 复杂度 |
|---|---|---|---|---|
| T0.1 | `COMPUTED_WITH_AMOUNT_ITEMS = {ATT_PIECE_RATE_AMOUNT}` + 第三类校验分支 | `meta/services/attendance_payroll_export_service.py`（L21-53 常量、`add_payroll_line` 校验） | 单测 10 | S |
| T0.2 | `READY` 置位：build 非空 → `READY`；`export` 拦 `DRAFT`（`BATCH_NOT_READY`） | 同文件 `generate/build/export_payroll_batch` | 导出服务单测 + `BATCH_NOT_READY` | S |
| T0.3 | `build_payroll_export_payload(conn, tenant_id, batch_id) -> dict`（header/lines，含 `currency=CNY`） | 同文件 | 返回结构断言 | M |

### T1 模型层（P1）

| ID | 任务 | 改动文件 | 验收 | 复杂度 |
|---|---|---|---|---|
| T1.1 | 新建 BO YAML：字段/索引/关系/语义/`value_help`/`ui_view_config`/`action_runtime`（§2 清单逐项打勾） | `meta/schemas/piece_rate_record.yaml`（新建） | YAML 校验通过；字段数与 §2.2 一致 | L |
| T1.2 | 重新生成 DDL | `meta/schemas/generated_schema.sql`（生成） | `python -m meta.tools.sync_schema --generate` 后 drift 守卫绿 | S |
| T1.3 | 迁移：4 组枚举种子 + 2 个权限码 + 菜单/视图；**不建表**、按 code 幂等 | `meta/migrations/v51x__piece_rate_record_enum_seed.py`（新建） | 空库连跑两次无重复；`v51x` 取号时核对最大号 | M |
| T1.4 | 登记域/层 | `meta/tests/architecture/layering_baseline.json` | `test_layering_contract.py` 绿 | S |

### T2 服务层（P2）

| ID | 任务 | 改动文件 | 验收 | 复杂度 |
|---|---|---|---|---|
| T2.1 | `compute_amount`（4 位 ROUND_HALF_UP） | `meta/services/piece_rate_service.py`（新建） | 单测 1 | S |
| T2.2 | `upsert_from_source`（`origin_key` 必填/唯一；`manual:` 自动生成） | 同文件 | 单测 2–3 | M |
| T2.3 | `confirm_records`（批量，状态校验） | 同文件 | `PIECE_RECORD_NOT_DRAFT` | S |
| T2.4 | `reverse_record`（原记录 REVERSED + 负数 CONFIRMED；三重拦截；锁定反查） | 同文件 | 单测 4–7 | M |
| T2.5 | `compute_piece_rate`（期间派生，不落库；参数键取最低工资） | 同文件 + `parameter_reader` 调用 | 单测 8–9 | M |
| T2.6 | `build_piece_rate_lines`（DTO only） | 同文件 | 单测 12 | S |

### T3 导出接入（P3）

| ID | 任务 | 改动文件 | 验收 | 复杂度 |
|---|---|---|---|---|
| T3.1 | `build_payroll_lines` 合并计件 DTO（员工 × 薪资项聚合，负数冲抵） | `meta/services/attendance_payroll_export_service.py` | 单测 11 | M |
| T3.2 | 计件行写入仍由导出服务独占（同事务） | 同文件 | 单测 12 + 写边界守卫 | S |
| T3.3 | 批次重建（`EXPORTED → DRAFT`）后计件行重算、不残留旧行 | 同文件（配合 R3） | 重建两次结果一致 | M |

### T4 UI 与导入（P4）

| ID | 任务 | 改动文件 | 验收 | 复杂度 |
|---|---|---|---|---|
| T4.1 | list/detail/form 三态 + 确认/冲正按钮（权限码绑定） | `meta/schemas/piece_rate_record.yaml` 的 `ui_view_config` | 手工：无权限不可见按钮 | M |
| T4.2 | 导入模板（列校验：必填 `employee_id/work_date/good_qty/unit_price`；`amount` 忽略） | `import_export_service` 注册配置 | 导入 10 行 → 金额全为服务计算值 | M |
| T4.3 | 权限码分配到角色（HCM 管理员 / 薪酬专员） | 权限种子或后台配置 | 两角色可见性符合预期 | S |

**提交节奏**：T0 单独提交（R3）；T1+T2 一个提交；T3 一个提交；T4 一个提交。每提交前跑 §8 对应命令，只暂存本轮文件。

---

## 12. v1.2 增补（2026-12-12 采纳竞品对标建议）

> 对标结论见对话记录：头部产品（Workday / SAP SF / 北森 / 盖雅 / 黑湖）的能力收敛为「单价规则化 → 报工防伪 → 集体分摊 → 期间锁定/补发 → 异常预警与算式追溯」。B1 已完成事实层（§2–§7），本节只补**规则层**与**控制层**，不重做事实层。

### 12.1 决策记录（对应 §10）

| # | 决策 | 依据 | 落点 |
|---|---|---|---|
| D1 | 批次表新增 `remark`（人工备注，系统不写）+ `warning_json`（系统预警，每次 build 幂等覆盖）；最低工资**只预警不补差** | V2 选「只预警」；两列拆分避免重算覆盖人工备注 | T5 |
| D2 | 加班改「调计件单价」口径，用参数 `attendance_piece_ot_mode` 切换，默认 `UNIT_PRICE_ADJUST`，保留 `HOURLY_RATE`（=现状）兼容 | 上海/江苏工资支付办法：定额外加班按计件单价 150%/200%/300% | T7 |
| D3 | `piece_rate_rule` 进入 B2 第一批；记录只存 `rule_id` + 单价快照，历史不回算 | V1 结论（结算永远读快照） | T8 |
| D4 | 报工上限校验必做，仅在「工单 + 工序」双有值时生效 | 黑湖等 MES 产品标配；避免无工单场景误伤 | T6 |
| D5 | 集体计件 / 多账套 / 多币种 / AI 异常检测 / 可编排审批 **不在本轮** | 超出 B1 定位，且与现有 approval 模块重复 | 非目标 |

### 12.2 P0 口径（三项，不改事实层结构）

**P0-1 报工上限（T6）**
- 生效条件：`work_order_id` 与 `process_code` 同时非空；任一为空 → 跳过（不误伤 MES 无工单场景）。
- 上限值 = `work_order.planned_qty`；已用量 = `Σ good_qty WHERE status='CONFIRMED' AND work_order_id=? AND process_code=?`（冲正负数行参与求和 → 自然释放额度；`REVERSED` 原单不计）。
- 拦截点：**确认时**（`confirm_records`），DRAFT 暂存不拦（MES 分批推送不得中途失败）；错误码 `PIECE_QTY_EXCEEDS_ASSIGNED`，回执带 `{assigned_qty, used_qty, incoming_qty}`。
- 不做「上道工序流出量」校验（需工艺路线，属 B2 规则层）。

**P0-2 加班调价（T7）**
- 参数 `attendance_piece_ot_mode`：`UNIT_PRICE_ADJUST`（默认）| `HOURLY_RATE`（现状口径，回滚开关）。
- `UNIT_PRICE_ADJUST` 下按人均日切分（产量无小时粒度，按工时占比近似）：
  ```
  day_amount  = Σ amount(该员工当日 CONFIRMED)
  worked      = attendance_daily_result.worked_minutes
  ot_type_min = Σ overtime_records.approved_minutes（当日按 ot_type 聚合）
  premium     = Σ_type day_amount × min(1, ot_type_min / worked) × (ot_rate(ot_type) - 1)
  ```
  4 位小数，`worked = 0` 或当日无计件 → 该日不加成。
- 产物：新薪资项 `ATT_PIECE_OT_PREMIUM`（一人一期一行，`source_type=PIECE_RECORD`）。
- **防双重计薪**：`UNIT_PRICE_ADJUST` 下该员工的 `ATT_OT_*` 仅按非计件工时计算 `ot_nonpiece = ot_minutes × max(0, 1 - piece_minutes/worked)`；T7 验收必须覆盖「两条路径合计 = 只按小时口径一次」的等价算例。

**P0-3 最低工资预警（T5）**
- `compute_piece_rate` 经 `parameter_reader.read_parameter` 读 `attendance_piece_min_hourly_wage`（缺失/≤0 → 不预警，禁止代码常量）；返回增补 `min_hourly_wage` / `below_min_wage` / `warning_code`。
- `rate < min_hourly_wage` → 批次 `warning_json` 追加 `PIECE_RATE_BELOW_MIN_WAGE`（含 employee_id / rate / threshold），**金额照算**。
- `warning_json` 每次 build 全量重算后覆盖写入（幂等，不累积）；`remark` 只由人工维护，系统不写。
- 列变更：`attendance_payroll_input.yaml` 增两列 → `generated_schema.sql` 增量 + SchemaMigrator 自动补列；drift 基线随生成物更新。

### 12.3 P1 规则层（T8）

新 BO `piece_rate_rule`（`table_name=piece_rate_rules`，HCM 域 L1）：

| 字段 | 取值 |
|---|---|
| `org_id` | 可空；非空规则优先于全局规则 |
| `item_id` / `process_code` | 至少一项非空；双有值 > 仅 item > 仅 process |
| `difficulty_level` | 默认 1；仅用于区分同 item 同工序的难度系数（单价已含系数，不再二次乘） |
| `effective_from` / `effective_to` | 按 `work_date` 落在区间内生效；`effective_to` 空 = 长期 |
| `base_price` | 6 位小数，> 0 |
| `tier_mode` | `NONE` / `MARGINAL`（超额部分按倍率） |
| `tiers` | JSON：`[{"from_qty": 800, "factor": 1.2}]`；`from_qty` 递增，仅在 `MARGINAL` 生效 |
| `priority` / `status` | 默认 100；`DRAFT` / `ACTIVE` / `ARCHIVED` |

- 匹配：`status='ACTIVE'` + 期间覆盖 + 组织优先级 + 规则优先级升序；**仍并列** → 取 `updated_at` 最新，并写 `PIECE_RULE_AMBIGUOUS` 预警（不阻断）。
- `resolve_unit_price(conn, tenant_id, payload, work_date) -> (price, rule_id)`；无规则 → 用入参；入参也空 → `PIECE_UNIT_PRICE_REQUIRED`（保持 B1 错误码）。
- 阶梯：`compute_amount_with_tier(qty, price, tiers, prior_qty)`，仅对**超出区间的部分**乘 factor，再 `quantize(0.0001)`；`compute_amount` 保持为无阶梯唯一入口，内部委托。
- `piece_rate_record` 增 `rule_id`（nullable，索引）+ `price_source`（`RULE` / `MANUAL`，default `MANUAL`）；确认后不回算。
- 规则只 `ACTIVE → ARCHIVED`，不物理删除（历史记录靠快照，删除会破坏 `rule_id` 追溯）。

### 12.4 P2 控制层（T9 / T10）

- **T9 期间锁 + 补发**：`EXPORTED` 批次的计件记录仍由现有 `PIECE_RECORD_LOCKED` 拦截（反查 line→batch）；跨期差错走 `retro_upsert`：`origin_key='retro:{原id}:{seq}'`，`source_type='RETRO'`（枚举新增），正/负行落在**新期间**，导出新薪资项 `ATT_PIECE_RATE_RETRO`；历史期间不改数。
- **T10 稽核预警**（只写 `warning_json`，不拦截）：`PIECE_QTY_SPIKE`（当日 > 前 30 日均值 × 3 且 ≥ 20 件）、`PIECE_DUP_PROCESS`（同 employee + work_date + item + process 存在 ≥ 2 条不同 `origin_key` 的 CONFIRMED 行）、`PIECE_RULE_AMBIGUOUS`、`PIECE_RATE_BELOW_MIN_WAGE`。

### 12.5 任务表（T5–T10）

| ID | 任务 | 改动文件 | 验收 | 复杂度 | 依赖 |
|---|---|---|---|---|---|
| T5.1 | 批次增 `remark` + `warning_json`；DDL 增量 + 漂移基线 | `meta/schemas/attendance_payroll_input.yaml`、`meta/schemas/generated_schema.sql`、`meta/tests/architecture/layering_baseline.json`（如需） | drift 守卫绿；空库自动补列 | S | — |
| T5.2 | 读参数 + 预警字段 | `meta/services/piece_rate_service.py`（`compute_piece_rate`） | 单测：阈值命中/缺失/≤0 三态 | S | T5.1 |
| T5.3 | 导出写 `warning_json`（幂等覆盖）+ 批次重建不残留 | `meta/services/attendance_payroll_export_service.py` | 连跑两次 remark 一致；`remark` 人工值不被改 | M | T5.2 |
| T6.1 | 上限校验函数 + 错误码 | `piece_rate_service.py`（新增 `_check_qty_limit`） | 单测：刚好等于上限通过、超 1 件拦截、无工单跳过 | M | — |
| T6.2 | 确认期拦截 | `piece_rate_service.py`（`confirm_records`） | `PIECE_QTY_EXCEEDS_ASSIGNED` 回执字段完整 | S | T6.1 |
| T7.1 | 加班加成计算（按日/按类型切分） | `piece_rate_service.py`（新增 `compute_piece_ot_premium`） | 算例：80 件×10 元/160h、平日 10h → 加成 375 元 | M | — |
| T7.2 | 新薪资项 + 参数 + 防双重计薪 | 迁移（枚举 `ATT_PIECE_OT_PREMIUM`）、`attendance_payroll_export_service.py`、`piece_rate_service.py` | 等价算例：两种模式合计金额相同 | L | T7.1 |
| T8.1 | `piece_rate_rule` YAML + DDL + 域层登记 | `meta/schemas/piece_rate_rule.yaml`（新建）、`generated_schema.sql`、`layering_baseline.json` | YAML 通过；layering 绿 | L | T5.1 |
| T8.2 | 规则解析 + 记录增 `rule_id`/`price_source` | `piece_rate_service.py`、`piece_rate_record.yaml`、迁移（`piece_rate_price_source` 枚举） | 单测：双有值优先、组织优先、期间不覆盖、歧义预警 | L | T8.1 |
| T8.3 | 阶梯计算 + 快照不回算 | `piece_rate_service.py`（`compute_amount_with_tier`） | 单测：800 件内原价、超出部分 ×1.2、4 位舍入 | M | T8.2 |
| T9.1 | `retro_upsert` + `RETRO` 源 + 导出 `ATT_PIECE_RATE_RETRO` | `piece_rate_service.py`、迁移、`attendance_payroll_export_service.py` | 单测：跨期补发不改原期间；两期合计正确 | L | T7.2 |
| T9.2 | 期间锁回归 | `piece_rate_service.py` | 已导出批次冲正 → `PIECE_RECORD_LOCKED` | S | T9.1 |
| T10.1 | 稽核预警（4 码） | `piece_rate_service.py`、导出服务 | 单测：突增/重复工序各 1 例，正常数据 0 预警 | M | T5.3 |

### 12.6 验收与提交节奏

每任务跑：
```
python d:\filework\test.py --file meta/tests/service/test_piece_rate_service.py
python d:\filework\test.py --file meta/tests/service/test_attendance_payroll_export_service.py
python d:\filework\test.py --file meta/tests/integration/test_schema_migration_drift.py
python d:\filework\test.py --file meta/tests/architecture/test_layering_contract.py
```

提交粒度：**T5 / T6 / T7 / T8 / T9+T10** 五次提交；T8 含新 BO 单独提交；每次只暂存本轮文件，正文含 `[pm-authorized]`，提交后 `git log --oneline -1` 验证。

### 12.7 风险与回滚

- 加班口径切换用参数（`attendance_piece_ot_mode`），出问题改参数即回滚，不回滚代码/数据。
- `warning_json` 只增列不改语义；`remark` 人工列系统不写，避免覆盖。
- 规则层上线前，`price_source` 默认 `MANUAL`，存量记录行为完全不变。

---

## 12.8 v1.3 修订（2026-12-12：单一事实 / 元数据规范 / 规则化审视）

> **覆盖关系**：本节替代 §12.2 的 P0-1、§12.3 全部、§12.4 的 T9 口径、§12.5 任务表；§12.1 的 D1–D5 继续有效，新增 D6–D9。

### 12.8.1 新增决策

| # | 决策 | 理由 |
|---|---|---|
| D6 | 产量权威 = `piece_rate_records`（工资口径）；`work_order_operations.qty_confirmed` 只读、不双写，偏差只做预警 `PIECE_QTY_MISMATCH_OPERATION` | 避免两本账 |
| D7 | 预警落独立表 `piece_rate_warning`，批次表只留展示快照 | 预警是结构化事实（人/期/码/实测/阈值） |
| D8 | 规则挂 `work_definition_operation_id`（工序主数据），`process_code` 保留为兼容/展示冗余 | 工序身份唯一 |
| D9 | 计件单价属 `computation`，留域对象，不进规则中心、不新增 `rule_type`/引擎 | FR-001 / FR-005 / FR-009 |

### 12.8.2 元数据增量（全部 nullable / 有默认，兼容存量）

**`piece_rate_record` 增列**

| 字段 | 类型 | 说明 |
|---|---|---|
| `work_order_operation_id` | integer | 工序实例；唯一工序身份，空 = 未关联（不校验上限） |
| `rule_id` / `rule_version` | integer | 命中规则 + 版本快照 |
| `rule_snapshot_json` | text | **不可变**快照：命中输入、单价、factor、分段、候选数；允许 JSON（只读快照，不参与查询） |
| `price_origin` | enum `RULE`/`INPUT` | 替代原 `price_source`；手工单价必须 `INPUT` 且留痕 |
| `retro_of_id` | integer | 补发指向原记录；替代 `origin_key` 前缀语义 |

**规则层（T8）**

- `piece_rate_rule`：`work_definition_operation_id`（优先）+ `item_id`（可空）、`org_id`、`effective_from/to`、`base_price`(6 位)、`tier_mode`(`NONE`/`MARGINAL`)、`version`（每次变更 +1）、`priority`、`status`(`DRAFT`/`ACTIVE`/`ARCHIVED`)。
- `piece_rate_rule_tier`（新表）：`id, rule_id, from_qty(6), factor(6), sort_order`，唯一 `(rule_id, from_qty)`；仅 `MARGINAL` 生效。
- 规则只 `ACTIVE → ARCHIVED`，不物理删除。

**预警层（T10）**

- `piece_rate_warning`（新表）：`id, tenant_id, period_start, period_end, batch_id, employee_id, work_date, code, severity(WARN/BLOCK), actual_value, threshold_value, detail_json, created_at`；索引 `(tenant_id, batch_id, code)`。

**枚举登记（迁移播种，代码常量只引用）**

- 新增 `piece_rate_price_origin` = `RULE` / `INPUT`
- 新增 `piece_rate_warning_code` = `PIECE_QTY_EXCEEDS_ASSIGNED` / `PIECE_RATE_BELOW_MIN_WAGE` / `PIECE_RULE_AMBIGUOUS` / `PIECE_QTY_SPIKE` / `PIECE_DUP_PROCESS` / `PIECE_QTY_MISMATCH_OPERATION` / `PIECE_OT_RATE_MISSING`
- `piece_rate_source` 追加 `RETRO`
- `payroll_item_code` 追加 `ATT_PIECE_OT_PREMIUM` / `ATT_PIECE_RATE_RETRO`
- `control_parameter_def.domain` 枚举追加 `hcm`；登记参数：`attendance_piece_ot_mode`、`attendance_piece_min_hourly_wage`、`attendance_piece_spike_factor`(默认 3)、`attendance_piece_spike_min_qty`(20)、`attendance_piece_spike_window_days`(30)

### 12.8.3 口径修订

**报工上限（替代 §12.2 P0-1）**

- 生效条件：`work_order_operation_id` 非空。
- 应完成量 = `work_order.planned_qty × coalesce(work_definition_operation.qty_per, 1)`；已用量 = `work_order_operations.qty_confirmed`（D6 只读权威）。
- **不再 SUM `piece_rate_records`**；两表偏差 → `PIECE_QTY_MISMATCH_OPERATION` 预警。
- DRAFT 不拦、确认拦；错误码 `PIECE_QTY_EXCEEDS_ASSIGNED`，回执 `{assigned_qty, used_qty, incoming_qty}`。

**单价解析（替代 §12.3）**

- 匹配：`status=ACTIVE` + `effective` 覆盖 `work_date` → `work_definition_operation_id` 精确 > `item_id`；`org_id` 非空优先；`priority` 升序；并列取 `updated_at` 最新 + `PIECE_RULE_AMBIGUOUS`。
- **无命中 = block**（`PIECE_UNIT_PRICE_REQUIRED`）；不允许"入参静默兜底"。手工单价必须 `price_origin=INPUT`，`rule_snapshot_json` 记录 `{"source":"INPUT","price":...}`。
- 阶梯：仅 `MARGINAL`，对超出区间部分乘 factor，再 `quantize(0.0001)`；把 factor 与分段写入 `rule_snapshot_json`。
- `explain_price(conn, tenant_id, payload, work_date)` 返回：候选规则、淘汰原因、最终单价 / factor / version。

**加班倍率**：唯一源 `attendance_work_time_system.ot_rates`；缺失 → `PIECE_OT_RATE_MISSING`（按 block），禁止代码静默 1.5/2/3。

**补发（替代 §12.4 T9）**：`retro_upsert` 用显式 `retro_of_id` + `source_type=RETRO`；`origin_key='retro:{orig_id}:{seq}'` 仅作幂等，不再被解析；新期间落正/负行，导出 `ATT_PIECE_RATE_RETRO`。

### 12.8.4 修订任务表（六批提交）

| 批次 | 任务 | 改动 | 验收 |
|---|---|---|---|
| T5 | 元数据底座：`hcm` 域枚举 + 5 个参数登记 + 批次两列 + 枚举（`price_origin`/预警码/RETRO/薪资项） | `control_parameter_def.yaml`、`attendance_payroll_input.yaml`、迁移、`generated_schema.sql`、`layering_baseline.json` | drift 绿；参数可被 `read_parameter` 读到；枚举与 yaml `enum_values` 一致 |
| T5b | 最低工资预警计算 + 批次快照幂等 | `piece_rate_service.py`、导出服务 | 阈值命中/缺失/≤0 三态；连跑两次 remark 不变 |
| T6 | 工序实例关联 + 上限校验（读 `qty_confirmed`）+ 确认期拦截 | `piece_rate_record.yaml`、`piece_rate_service.py` | 等于上限通过、超 1 件拦截、无工序实例跳过、偏差预警 |
| T7 | 加班加成（按日/类型切分）+ `ATT_PIECE_OT_PREMIUM` + 防双重计薪 + 倍率读配置 | `piece_rate_service.py`、导出服务、迁移 | 等价算例：两模式合计相等；倍率缺失 → block |
| T8 | `piece_rate_rule` + `piece_rate_rule_tier` + 解析 + explain + 快照 + `rule_id/version/price_origin` | 新 YAML×2、`piece_rate_service.py`、`piece_rate_record.yaml`、迁移、layering | 双匹配优先、组织优先、期间不覆盖、无命中 block、阶梯舍入正确 |
| T9 | `retro_of_id` 补发 + 期间锁回归 | `piece_rate_service.py`、导出服务 | 跨期不改原期间；已导出冲正 → `PIECE_RECORD_LOCKED` |
| T10 | `piece_rate_warning` 表 + 5 个稽核码（突增/重复工序/规则歧义/最低工资/工序偏差） | 新 YAML、`piece_rate_service.py`、导出服务 | 突增/重复各 1 例，正常数据 0 预警；批次快照与表一致 |

**顺序与提交**：T5 → T5b → T6 → T7 → T8 → T9 → T10（7 次提交，T8 含新 BO 单独提交）。
每批跑：`test.py --file` 对应服务用例 + `test_schema_migration_drift.py` + `test_layering_contract.py`。

### 12.8.5 存量缺陷修复（随 T5 一起提交）

- `piece_rate_record.yaml` 的 work_order 值帮助原写 `code_field: code` / `display_field: code`，而工单业务键是 `work_order_no`（无 `code` 字段）→ 已改为 `work_order_no`（`display_field` / `code_field` / `display_format` / 列定义同步）。