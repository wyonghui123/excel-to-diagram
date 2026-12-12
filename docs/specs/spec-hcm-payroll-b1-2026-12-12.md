# HCM Phase B1 薪酬输入：细化实现方案

> v1.0 · 2026-12-12 · 性质：**实现规格（待落码）**
> 上游：
> - [roadmap §5 Phase B / §8 Q3 / §8 Q1](roadmap-hcm-2026-12-10.md)
> - [考勤假勤拍板建议 Q7（社保个税只做字段与 profile）](decision-hcm-attendance-2026-12-10.md)
> - [考勤假勤实施规格 K8（薪资只做输入）](spec-hcm-attendance-leave-2026-12-10.md)
> - [遗留项 R3（导出就绪门禁 + 报文 DTO）](spec-hcm-attendance-residuals-2026-12-11.md)
> - [计件计量（`ATT_PIECE_RATE_AMOUNT` / `ATT_PIECE_RATE_RETRO` / `ATT_PIECE_OT_PREMIUM` 已落码）](spec-hcm-piece-rate-2026-12-11.md)
> 边界：只做**薪资关系 / 工资项 / 周期 / 导出方案**四类输入与导出，**不自研计税与社保计算引擎**，不做平台内工资条。

---

## 0. 结论先行

B1 的实质不是「做一个薪资系统」，而是把 A6 已经产出的**薪资输入批次**补齐它缺的四件套，使外部薪资系统能直接消费：

| 缺什么 | 现状（已核实） | B1 补什么 |
|---|---|---|
| 薪资关系 | `meta/schemas/` 内无 `pay_frequency` / `base_amount` / `hourly_rate` 任何字段；`employee` 只有 `employment_type`、`job_grade` | 新 BO `employee_payroll_profile`（员工 × 生效期版本） |
| 工资项 | 只有枚举 `payroll_item_code`（12 值，考勤输入项白名单），无对外工资项字典与外码映射 | 新 BO `payroll_item`（外部系统工资项 + 与考勤输入项一一映射） |
| 周期 | 只有 `attendance_period_summary`（考勤关账快照），无发薪周期与发薪日 | 新 BO `payroll_period`（OPEN → LOCKED → EXPORTED → CLOSED） |
| 导出方案 | `build_payroll_export_payload` 输出固定字段 + 固定币种 CNY，无目标系统列映射、无参保城市 | 新 BO `payroll_export_profile`（列映射 + 目标系统 + 币种 + 城市） |
| 参保城市 | 决策 Q7 要求 `attendance_payroll_input_line` 增 `social_insurance_city` / `payroll_profile_code`，**未落码** | 字典 `social_insurance_city` + 明细两列（导出快照） |

社保/个税口径按 Q7 收窄：**不做计算**，个税只引用既有 `tax_code` / `tax_rate` / `tax_classification`，社保只落「参保城市 + 参考参数（最低工资/基数上下限）」，参考参数**只允许**用于校验与导出，禁止被任何计算路径读取（CI 守卫，见 §7）。

---

## 1. 现状基线（事实，非提案）

- 已落码的薪资链路：`attendance_period_summary`（关账快照）→ `attendance_payroll_input`（批次，`DRAFT/READY/EXPORTED`）→ `attendance_payroll_input_lines`（员工 × 薪资项）→ `export_payroll_batch`（READY 门禁 + 原子翻转 + 汇总联动）→ `build_payroll_export_payload`（header/lines DTO，`currency=CNY`）。
- 薪资项枚举 `payroll_item_code`（12 值）：考勤工时 1、加班 3、津贴 2、全勤 1、请假 2、迟到扣款 1、计件 3；单位枚举 `payroll_line_unit`（`MINUTE/HOUR/DAY/AMOUNT/PIECE`）。
- 可直接复用的既有资产：`currency` / `currency_rate`（币种与汇率）、`person_bank_account`（发薪账户，用途枚举默认 `salary`）、`tax_code` / `tax_rate` / `tax_classification`、`import_export_service`（BO 级 Excel 导入导出）、`change_event`（出站事件链路）。
- 计件侧已落码：`piece_rate_record(_rule/_tier/_warning)` 与三个薪资项、最低工资校验参数 `attendance_piece_min_hourly_wage`（可复用为 B1 的参考校验）。

---

## 2. 对象模型（4 新 BO + 1 字典 + 2 列扩展 + 1 组枚举）

> 统一约定：`aspects: [audit_aspect]`（自动产生 `created_by/updated_by` + `created_at/tenant_id/uid`）；`semantics.category: transactional`；`ui_view_config` 具备 list/form/detail 三态；`display_name_field` 取 `code`；新增索引在 YAML `indexes` 声明（含 `tenant_id` 前缀）。

### 2.1 `employee_payroll_profile`（薪资关系 / 调薪版本）

表 `employee_payroll_profiles`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `employee_id` | int FK `employee` | 是 | 员工 |
| `employment_id` | int FK `employment` | 否 | 多任职时定位；空 = 员工级默认 |
| `pay_frequency` | VARCHAR(16) enum `payroll_frequency` | 是 | `MONTHLY` 默认 |
| `currency_id` | int FK `currency` | 是 | 发薪币种（不做换算，只做声明） |
| `base_amount` | DECIMAL(14,2) | 条件 | 月/期固定金额；`HOURLY` 时禁止填 |
| `hourly_rate` | DECIMAL(12,4) | 条件 | 仅 `HOURLY` 必填；与 `base_amount` 二选一 |
| `social_insurance_city_id` | int FK `social_insurance_city` | 否 | 参保城市（决策 Q7） |
| `payroll_export_profile_id` | int FK `payroll_export_profile` | 否 | 该员工适用的导出方案；空 = 批次级默认 |
| `bank_account_id` | int FK `person_bank_account` | 否 | 发薪账户（冗余指向，不复制账号） |
| `effective_from` | DATE | 是 | 生效起 |
| `effective_to` | DATE | 否 | 生效止；空 = 长期 |
| `status` | VARCHAR(16) | 是 | `ACTIVE` / `INACTIVE`，默认 `ACTIVE` |
| `change_reason` | VARCHAR(200) | 否 | 调薪/变更原因 |

约束与索引：

- 唯一 `ux_employee_payroll_profile_employee_from(tenant_id, employee_id, effective_from)`；
- 索引 `idx_employee_payroll_profile_employee(tenant_id, employee_id, effective_from, effective_to)`、`idx_employee_payroll_profile_status(tenant_id, status)`；
- **区间不重叠**由服务校验（同员工 `[effective_from, effective_to)` 不得与既有 ACTIVE 版本重叠），不落 DB 触发器。

### 2.2 `social_insurance_city`（参保城市 + 参考参数）

表 `social_insurance_cities`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | VARCHAR(40) | 是 | 城市编码（行政区划码或企业自定义），唯一 |
| `name` | VARCHAR(120) | 是 | 城市名 |
| `province` | VARCHAR(60) | 否 | 省/直辖市 |
| `min_wage_amount` | DECIMAL(12,2) | 否 | 月最低工资（**参考**，仅校验/导出） |
| `si_base_lower` | DECIMAL(12,2) | 否 | 社保基数下限（**参考**） |
| `si_base_upper` | DECIMAL(12,2) | 否 | 社保基数上限（**参考**） |
| `effective_from` | DATE | 是 | 参数生效日（年度调整按新行插入，不覆盖历史） |
| `status` | VARCHAR(16) | 是 | `ACTIVE` / `INACTIVE` |

约束与索引：唯一 `ux_social_insurance_city_code(tenant_id, code)`；索引 `idx_social_insurance_city_status(tenant_id, status)`。字典级 BO，无状态机，`skip_auto_menu: true` + 完整三态视图配置。

> 明确不做：缴费比例、险种拆分、专项附加扣除、税率表 —— 属薪税引擎（K8 / Q7 非目标）。个税参数一律引用既有 `tax_code` + `tax_rate`。

### 2.3 `payroll_item`（工资项字典 + 外码映射）

表 `payroll_items`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | VARCHAR(64) | 是 | 外部薪资系统工资项编码，唯一（导出外码） |
| `name` | VARCHAR(200) | 是 | 名称 |
| `category` | VARCHAR(16) enum `payroll_item_category` | 是 | `EARNING` / `DEDUCTION` / `EMPLOYER_COST` / `STATISTIC` |
| `source_item_code` | VARCHAR(64) | 否 | 对应 `attendance_payroll_input_lines.item_code`；**唯一**；仅考勤来源项填 |
| `unit` | VARCHAR(16) enum `payroll_line_unit` | 否 | 由来源项决定 |
| `calc_type` | VARCHAR(16) enum `payroll_item_calc_type` | 是 | `FIXED` / `INPUT` / `COMPUTED`（对齐导出服务三类金额规则） |
| `is_taxable` | BOOLEAN | 是 | 默认 1（声明给外部引擎，不参与平台计算） |
| `is_si_base` | BOOLEAN | 是 | 默认 0（同上） |
| `sort_order` | INT | 是 | 导出排序，默认 100 |
| `status` | VARCHAR(16) | 是 | `ACTIVE` / `INACTIVE` |

约束与索引：唯一 `ux_payroll_item_code(tenant_id, code)`、`ux_payroll_item_source(tenant_id, source_item_code)`（SQLite 唯一允许 NULL）；索引 `idx_payroll_item_category(tenant_id, category, status)`。

种子（迁移内一次性插入，12 条）：`code == source_item_code`，`FIXED` = 夜班津贴/班次津贴/全勤/迟到扣款，`COMPUTED` = 计件金额/计件补发/计件加班加成，其余 `INPUT`。

### 2.4 `payroll_period`（薪资周期）

表 `payroll_periods`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `period_code` | VARCHAR(40) | 是 | 如 `2026-12` / `2026-12-A`，唯一 |
| `pay_frequency` | VARCHAR(16) enum `payroll_frequency` | 是 | 周期类型 |
| `period_start` / `period_end` | DATE | 是 | 输入覆盖区间 |
| `pay_date` | DATE | 否 | 发薪日 |
| `status` | VARCHAR(16) enum `payroll_period_status` | 是 | `OPEN` 默认 |
| `closed_at` / `exported_at` | DATETIME | 否 | 时间戳 |
| `org_id` | int FK `org` | 否 | 组织范围；空 = 全租户 |

不变量：`EXPORTED` ⇔ `exported_at` 非空；`CLOSED` ⇔ `closed_at` 非空；`LOCKED` 后禁止新增/重建该周期任何 `attendance_payroll_input` 批次（服务层拦截，错误码 `PAYROLL_PERIOD_LOCKED`）。

### 2.5 `payroll_export_profile`（导出方案 / 列映射）

表 `payroll_export_profiles`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | VARCHAR(40) | 是 | 方案编码，唯一 |
| `name` | VARCHAR(120) | 是 | 名称 |
| `target_system` | VARCHAR(32) enum `payroll_target_system` | 是 | `GENERIC_CSV` 默认 / `SAP_HCM` / `WORKDAY` / `YONYOU` / `KINGDEE` |
| `currency_id` | int FK `currency` | 是 | 覆盖批次的默认币种（空则回落 `CNY`） |
| `file_format` | VARCHAR(16) enum `payroll_export_file_format` | 是 | `CSV` 默认 / `XLSX` / `JSON` |
| `column_mapping_json` | TEXT | 是 | 目标列 → 源字段的映射；源字段白名单见下 |
| `quantity_decimal_places` / `amount_decimal_places` | INT | 是 | 默认 4 / 2（导出舍入在导出层，不回写明细） |
| `status` | VARCHAR(16) | 是 | `ACTIVE` / `INACTIVE` |

`column_mapping_json` 允许的源字段白名单（服务强校验，防注入）：
`employee_id` / `employee_no` / `employee_name` / `item_code` / `external_item_code` / `quantity` / `unit` / `amount` / `currency` / `source_type` / `source_id` / `period_start` / `period_end` / `batch_version` / `social_insurance_city` / `payroll_profile_code` / `cost_center_code`。

> 决策 Q7 的 `social_insurance_city` / `payroll_profile_code` 以**明细快照列**落地（§2.6），映射里只是读这两列，不在导出时实时查 profile，避免生效期漂移。

### 2.6 `attendance_payroll_input_line` 扩展（2 列）

| 字段 | 类型 | 说明 |
|---|---|---|
| `social_insurance_city` | VARCHAR(40) | build 时按员工生效 `employee_payroll_profile → social_insurance_city.code` 快照写入；无 profile 时为空 |
| `payroll_profile_code` | VARCHAR(40) | 同上，取 `payroll_export_profile.code` |

两列均**可空、不可编辑**（readonly 投影），不改变现有 12 个薪资项与三类金额规则。

### 2.7 枚举组（一次迁移注册）

`payroll_frequency`（5）、`payroll_item_category`（4）、`payroll_item_calc_type`（3）、`payroll_period_status`（4）、`payroll_target_system`（5）、`payroll_export_file_format`（3）。

---

## 3. 服务契约

新增模块（`meta/services/`，命名待落码时按 layering 基线登记）：

1. **`payroll_profile_service.py`**
   - `resolve_profile(conn, tenant_id, employee_id, on_date, employment_id=None) -> dict | None`：取 `effective_from <= on_date` 且 `effective_to` 为空或 `>= on_date` 的 ACTIVE 版本；多于一条 → 抛 `PAYROLL_PROFILE_AMBIGUOUS`（区间重叠守卫）。
   - `validate_profile(profile, site_settings)`：`HOURLY` 必填 `hourly_rate` 且禁填 `base_amount`；其余频率必填 `base_amount`；`hourly_rate × 标准月工时 < 城市最低工资` 时**只**产出校验告警码 `PAYROLL_PROFILE_BELOW_MIN_WAGE`（复用最低工资阈值参数，不阻断保存）。
   - `create_profile / close_profile`：关闭 = 写 `effective_to` + `INACTIVE`，不物理删除。

2. **`payroll_period_service.py`**
   - `ensure_period(conn, tenant_id, period_code, ...) -> dict`（幂等：按 `(tenant_id, period_code)` 取或建）。
   - `lock_period(conn, tenant_id, period_id)`：前置校验该周期内所有 `attendance_period_summary` 为 `CLOSED`（否则 `PAYROLL_PERIOD_ATTENDANCE_OPEN`），置 `LOCKED` 并 `closed_at`。
   - `mark_exported(conn, tenant_id, period_id)`：由导出动作回调，置 `EXPORTED`；之后 `CLOSED` 需显式关账。

3. **`payroll_export_profile_service.py`**
   - `validate_mapping(mapping_json)`：列名非空、源字段命中白名单、必含 `employee_no` + `item_code` + `quantity`/`amount` 至少其一。
   - `render_payload(payload, profile)`：按映射重排/重命名字段，`item_code` 替换为 `payroll_item.code`（无映射则原样透出并记 `PAYROLL_ITEM_UNMAPPED` 告警），按 `decimal_places` 舍入（只在报文层）。

4. **`attendance_payroll_export_service.py`（扩展，保持向后兼容）**
   - `build_payroll_lines` 增加 profile 快照写入（两列）；未建 profile 的租户两列为空，行为与今天一致。
   - `build_payroll_export_payload(conn, tenant_id, batch_id, export_profile_id=None)`：`export_profile_id` 为空 → 今天的行为（`currency=CNY`、原字段）；非空 → header 增 `profile_code` / `target_system` / `file_format` / `currency`，lines 走映射。
   - `export_payroll_batch` 增加可选 `export_profile_id`，导出成功后回调 `mark_exported`（同事务）。

---

## 4. 迁移与快照

- 迁移编号：**v533 起**顺延（v532 已分配给 R1 请假原因字典，见 `spec-hcm-attendance-residuals-2026-12-11.md` §1.4；写作时 v529–v531 已占用；落码前再 grep 一次，禁止复用号）。
- 每新增 BO 必须同步：`meta/schemas/*.yaml` → 枚举种子 → 迁移（建表 + 索引 + 种子）→ `sync_schema --generate` 快照（`generated_schema.sql`）。
- 建表约定沿用计件侧先例：`BEGIN IMMEDIATE` + `TABLE_SQL` + `INDEX_SQLS` + `verify`（表/列/索引 M 选 N）+ `rollback = DROP TABLE IF EXISTS`；已有库重放必须走 `DROP INDEX IF EXISTS` 前置（v531 教训）。
- `attendance_payroll_input_line` 加列走 `ALTER TABLE ADD COLUMN`（可空，无默认），并同步 YAML 与快照。

---

## 5. 任务拆解（每批独立提交，`[pm-authorized]`）

| 编号 | 内容 | 交付物 | 验收 |
|---|---|---|---|
| T1 | 薪资关系 | `employee_payroll_profile.yaml` + 枚举 `payroll_frequency` + 迁移 + `payroll_profile_service` + 三态视图 | 单测：二选一金额、区间重叠拒绝、按日解析生效版本、最低工资只告警 |
| T2 | 参保城市字典 | `social_insurance_city.yaml` + 迁移 + 种子（示例城市留空，由租户维护） | 单测：code 唯一、参数按 effective_from 版本化；守卫：无计算路径读取 |
| T3 | 工资项字典 | `payroll_item.yaml` + 枚举 2 组 + 迁移 + 12 条种子 | 单测：`source_item_code` 与 `payroll_item_code` 枚举值集合一致（守卫用例） |
| T4 | 薪资周期 | `payroll_period.yaml` + 枚举 `payroll_period_status` + 迁移 + `payroll_period_service` | 单测：LOCKED 前置（考勤未关账被拒）、状态不变量、幂等 ensure |
| T5 | 导出方案 | `payroll_export_profile.yaml` + 枚举 2 组 + 迁移 + `payroll_export_profile_service` | 单测：映射白名单拒绝未知字段、缺必含列被拒、舍入只在报文层 |
| T6 | 明细两列 + 快照写入 | `attendance_payroll_input_line.yaml` 加列 + 迁移 + build 写入 profile 快照 | 回归：现有 34 条导出用例不变；新增：无 profile 时两列为空 |
| T7 | 导出接入方案 | `build_payroll_export_payload` / `export_payroll_batch` 扩展 + 周期回调 | 单测：默认方案输出与今天逐字段等价；方案模式外码/币种/城市正确；EXPORTED 只读 |
| T8 | 收尾 | drift + layering + 文档回填（roadmap B1、INDEX） | `test_schema_migration_drift`、`test_layering_contract`、`test_tenant_raw_sql_guard` 全绿 |

依赖：T1 与 T2 可并行；T3 依赖 T1（导出方案要外码）；T5 依赖 T3；T6/T7 依赖 T1/T5。每批结束跑 `python d:\filework\test.py --file <模块测试>`，收尾跑 `--failed`。

---

## 6. 验收（B1 出口条件）

1. 新建员工 → 填薪资关系（月薪）→ 生成 12 月批次 → 明细行带 `social_insurance_city` + `payroll_profile_code` 快照 → 导出报文含目标系统列名与外部工资项编码。
2. `HOURLY` 员工：只填 `hourly_rate`，`base_amount` 被拒；`hourly_rate × 月标准工时 < 城市最低工资` 出告警码但不阻断。
3. 同一员工两段生效期重叠被拒（`PAYROLL_PROFILE_AMBIGUOUS`）。
4. 周期 `LOCKED` 后重建批次被拒（`PAYROLL_PERIOD_LOCKED`）；批次 `EXPORTED` 后 rebuild 仍拒（既有行为不回归）。
5. 未配置任何 B1 对象的租户：导出报文与今天**逐字段等价**（向后兼容）。
6. `payroll_item.source_item_code` 覆盖 `payroll_item_code` 枚举全部 12 值（含计件 3 项），CI 守卫兜住新增项漏映射。

---

## 7. 守卫与测试

- 单测：`test_payroll_profile_service.py` / `test_payroll_period_service.py` / `test_payroll_export_profile_service.py`（新建）+ 现有 `test_attendance_payroll_export_service.py` 增量。
- 迁移用例：每个新迁移一份 `test_v5xx_*.py`（建表幂等 + rollback 重放）。
- 守卫：
  - `social_insurance_city` 参考参数只出现在 profile 校验与导出渲染两处（grep 白名单断言）；
  - 所有 raw SQL 带 `tenant_id`（`test_tenant_raw_sql_guard.py`，零容忍）；
  - 新服务模块命中 `layering_baseline.json` 的 `layers` / `domains`。

---

## 8. 风险与未决

| 风险 | 影响 | 处置 |
|---|---|---|
| 双源：枚举 `payroll_item_code` vs `payroll_item.source_item_code` | 新增薪资项漏映射 → 导出外码缺失 | CI 守卫断言「枚举值 ⊆ source_item_code 集合」，新增枚举必须同迁移补种子 |
| 社参/个税被误用于计算 | 破坏 K8/Q7 边界，后续维护成本失控 | 参考参数只读 + 计算路径 grep 守卫；税率只引用 `tax_code`/`tax_rate` |
| 目标系统字段格式未定 | 导出无法直接用 | 用 `column_mapping_json` 承接，客户可配；不做硬编码字段名 |
| 已有库已跑过后再改迁移索引/列 | 定义不生效 | 迁移内 `DROP INDEX IF EXISTS` + `ALTER TABLE` 幂等判断 |
| 周期与考勤关账不同步 | 锁定期数据被改 | `LOCKED` 前置校验 `attendance_period_summary` 全 `CLOSED` |

未决（需 PM 拍板）：

- **P1**：`payroll_period` 是否允许跨组织（`org_id` 为空）与考勤组（`group_id`）多批次？建议：周期按组织，批次按组，一一对多。
- **P2**：导出文件是否落盘归档（`file_format` 已留，归档对象未建）？建议 B1 只返回报文 DTO，归档留 C5 分析/工单。
- **P3**：调薪审批是否走审批流？建议先用 `change_reason` + 生效期，不挂审批（B1 只做输入）。

---

## 9. 非目标

- 不自研计税、社保、公积金计算引擎；不产工资条；
- 不做银行代发对接（只保留 `bank_account_id` 引用）；
- 不做汇率换算与多币种折算（`currency` 只做声明，换算读 `currency_rate` 由外部引擎负责）；
- 不改考勤/计件主链（打卡、日结果、汇总、计件记录零改动）。