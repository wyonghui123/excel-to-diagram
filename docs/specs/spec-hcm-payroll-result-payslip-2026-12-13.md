# HCM 薪酬结果承接与工资条（B1.1 / P1）：细化实现方案

> v1.2 · 2026-12-13 · 性质：**实现规格（T1–T7 已落码；迁移 v548；交付记录见 §7.1）**
> 变更：v1.2（2026-12-13）回填交付记录（§7.1）与 roadmap §5；v1.1 细化到元数据/契约级并完成单一事实审视；新增 §2.6 元数据契约、§3.6 错误码与事务边界、§4.4 API 契约；`payslip.status` 改用 `payslip_status`；撤销动作归属批次；对账白名单改为数据驱动；§10 重写为审视报告（修正清单见 §10.3）。
> 上游：
> - [roadmap §5 Phase B](roadmap-hcm-2026-12-10.md)（B1 已落码，本规格为 B1 的下游承接）
> - [spec-hcm-payroll-b1-2026-12-12.md](spec-hcm-payroll-b1-2026-12-12.md)（导出契约 / 17 键 DTO / 批次状态机）
> - [spec-hcm-attendance-residuals-2026-12-11.md](spec-hcm-attendance-residuals-2026-12-11.md) §4（R4 已落码）
> - 打印平台：[spec-print-platform-2026-11-15.md](spec-print-platform-2026-11-15.md)（模板渲染 + PDF 归档）
> 边界：**不做薪资计算**（个税 / 社保公积金 / 折算），只做「外部薪资系统结果回传 → 对账 → 发布 → 员工可见（含打印）」。

---

## 0. 结论先行

对标 SAP 后可以确认：**“第三方算薪 + 结果回传 + 平台做展示/posting/支付文件”不是降级方案，而是 SAP 官方支持的标准形态**——SAP 允许外部算薪结果按工资项回传（T558 表 / 结果簇），回传后由 SAP 继续做 FI/CO 过账与工资条（remuneration statement）；支付侧也只生成 DME 文件，不做银企直连。本规格落地的是其中的**“回传 + 工资条”**两段：

| 段 | SAP 做法 | 本规格 |
|---|---|---|
| 算薪 | ECP 引擎（49 国本地化） | **不做**（B1 导出给外部系统） |
| 结果回传 | 外部结果按工资项写入结果表/簇 | `payroll_result_batch` + `payroll_result_line`（JSON/Excel 回传） |
| 一致性 | 回传后跑校验（PCC validation） | **对账门禁**：与 B1 导出批次逐项比对，差异即阻断发布 |
| 工资条 | Remuneration statement（HR Forms / Adobe） | `payslip` 发布快照 + print 模板 + PDF 归档 |
| 成本过账 | 结果 → FI/CO posting | **P2**（本规格只保留 `cost_center_code` 字段，不做 GL） |
| 支付 | DME 文件（preliminary DME → DME） | **P3**（只生成文件，不做回盘/银企） |

关键取舍：**工资条是“展示”不是“计算”**，成本低、验收必问，因此列为 B1 之后的 P1；个税/社保引擎继续不做。

---

## 1. 现状基线（事实）

- B1 已落码：`attendance_payroll_input`（`DRAFT → READY → EXPORTED`）、`attendance_payroll_input_lines`、`export_payroll_batch`、`build_payroll_export_payload`（17 键 DTO，含 `cost_center_code` / `social_insurance_city` / `payroll_profile_code`）。
- `payroll_period`（`OPEN → LOCKED → EXPORTED → CLOSED`）、`payroll_item`（外码字典，`source_item_code` 映射考勤项）、`employee_payroll_profile`、`payroll_export_profile` 均已落码。
- 打印平台可用：`print_template`（`bo_code + type_code`）+ `print_service.print_document` → 渲染 → PDF 归档 → `print_runs` 留痕（模板子集合依赖父子外键）。
- 员工自助门户已有统一身份解析 `resolve_self_context` 与 `/api/v1/self/*` 通道；HCM 自助四页已元数据驱动（T14）。
- **缺口**：全项目无 `payslip` / `payroll_result` 任何对象；无薪酬结果回传通道；无员工侧工资条页面。

---

## 2. 对象模型（3 新 BO + 2 新枚举；不扩既有表）

> 统一约定：`aspects: [audit_aspect]`、`semantics.category: transactional`、`org_scope.mode: direct`（员工侧不走通用列表，见 §5）、`display_name_field: code`。

### 2.1 `payroll_result_batch`（外部薪资结果批次）

表 `payroll_result_batches`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | VARCHAR(40) | 是 | 批次编码，`UNIQUE(tenant_id, code)` |
| `payroll_period_id` | int FK `payroll_period` | 是 | 所属薪资周期 |
| `source_system` | enum `payroll_target_system` | 是 | 复用 B1 枚举（`SAP_HCM` / `WORKDAY` / `YONYOU` / `KINGDEE` / `GENERIC_CSV`） |
| `source_batch_no` | VARCHAR(64) | 是 | 外部批次号；`UNIQUE(tenant_id, source_system, source_batch_no)`（幂等键） |
| `attendance_payroll_input_id` | int FK `attendance_payroll_input` | 否 | 关联的 B1 导出批次（对账基线；空 = 无法对账，只能 warn 模式发布） |
| `currency_id` | int FK `currency` | 是 | 批次币种；明细必须同币种（多币种拒绝） |
| `employee_count` | int | 是 | 员工数（导入时由明细去重统计，校验一致） |
| `gross_total` / `deduction_total` / `net_total` | DECIMAL(14,2) | 是 | 批次汇总；**只允许由明细聚合写入**，导入时校验与来源总额一致 |
| `status` | enum `payroll_result_status` | 是 | `IMPORTED` 默认 |
| `reconcile_summary_json` | TEXT | 否 | 对账差异摘要（`missing` / `mismatch` / `duplicate` 计数 + 前 20 条样例） |
| `override_reason` | VARCHAR(200) | 否 | warn 模式放行原因（strict 模式必须为空） |
| `source_file_hash` | VARCHAR(64) | 否 | 来源文件 sha256（同文件重传快速幂等） |
| `imported_at` / `published_at` | DATETIME | 是 / 否 | 时间戳 |
| `org_id` + 审计列 | — | — | `audit_aspect` 自动补 |

索引：`ux_payroll_result_batch_code(tenant_id, code)`、`ux_payroll_result_batch_source(tenant_id, source_system, source_batch_no)`、`idx_payroll_result_batch_period(tenant_id, payroll_period_id, status)`。

不变量（服务层守）：
- `status ∈ {RECONCILED, PUBLISHED}` ⇒ `reconcile_summary_json` 中无阻断级差异；
- `status = PUBLISHED` ⇒ `published_at` 非空；
- `status = REVOKED` ⇒ `published_at` 保留（审计需要），但员工不可见。

### 2.2 `payroll_result_line`（结果明细）

表 `payroll_result_lines`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `batch_id` | int FK `payroll_result_batch` | 是 | 批次 |
| `employee_id` | int FK `employee` | 是 | 员工 |
| `employee_no` | VARCHAR(40) | 是 | 工号快照（对账/打印不依赖实时主数据） |
| `item_code` | VARCHAR(64) | 是 | 外部工资项编码（可对应 `payroll_item.code`） |
| `item_name` | VARCHAR(200) | 是 | 名称快照（外部系统口径） |
| `category` | enum `payroll_item_category` | 是 | `EARNING` / `DEDUCTION` / `EMPLOYER_COST` / `STATISTIC` |
| `quantity` | DECIMAL(14,4) | 否 | 数量 |
| `unit` | enum `payroll_line_unit` | 否 | 单位 |
| `amount` | DECIMAL(14,2) | 是 | **一律正数**；方向由 `category` 决定（earning 加、deduction 减） |
| `currency` | CHAR(3) | 是 | 批次币种快照 |
| `cost_center_code` | VARCHAR(64) | 否 | 成本中心（P2 成本归集预留） |
| `source_line_no` | int | 否 | 外部行号（对账定位） |
| `payslip_id` | int FK `payslip` | 否 | 发布时回填（打印子集合锚点） |

索引：`idx_payroll_result_line_batch(tenant_id, batch_id, employee_id)`、`idx_payroll_result_line_payslip(payslip_id)`。

口径：
- **金额唯一源 = `amount`**；净额等派生值一律实时聚合，不落列、不回写外部。
- 同一 `(batch_id, employee_id, item_code)` 允许多行（补发/追溯），故不加唯一键。
- `EMPLOYER_COST` / `STATISTIC` 不计入 net（只进成本与统计口径）。

### 2.3 `payslip`（员工工资条发布快照）

表 `payslips`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `batch_id` | int FK `payroll_result_batch` | 是 | 来源批次 |
| `employee_id` | int FK `employee` | 是 | 员工 |
| `period_code` / `period_start` / `period_end` | — | 是 | 周期快照（打印不 join 周期表） |
| `currency` | CHAR(3) | 是 | 币种快照 |
| `gross_amount` / `deduction_amount` / `net_amount` | DECIMAL(14,2) | 是 | 发布快照，**唯一写入点 = 发布动作**，且必须满足 `gross - deduction = net`、`Σ lines = 快照` |
| `status` | enum `payslip_status` | 是 | 仅允许 `PUBLISHED` / `REVOKED`（批次状态的投影，非独立状态机） |
| `published_at` | DATETIME | 是 | 发布时间 |
| `org_id` + 审计列 | — | — | — |

唯一：`ux_payslip_batch_employee(tenant_id, batch_id, employee_id)`。

`document_profile`：`number_field: period_code`、`state_field: status`（打印平台据此取单号、状态做水印）；`display_name_field: period_code`。
`status` **不设独立 `transitions`**：只由 `publish` / `revoke` 两个批次动作在同一事务内投影写入（写入点唯一，见 §10.3 F-1）。

为什么需要这张“冗余汇总表”：
1. 打印平台的文档锚点必须是一个可 `load_document` 的 header 记录，批次是“多员工”粒度，不能直接顶替；
2. 薪酬结果一经发布即不可变，汇总快照承担“当时给员工看的是什么”的证据；
3. 与 `attendance_period_summary` 同构（关账快照），不引入新的状态推导逻辑。
   冗余的代价用不变量守住：**快照只能由 `publish` 单向生成**，且单测断言与明细聚合逐分相等。

### 2.4 枚举（新增 2 个，其余复用）

- `payroll_result_status`（`IMPORTED` / `RECONCILED` / `PUBLISHED` / `REVOKED`），`is_initial = IMPORTED`。
- `payslip_status`（`PUBLISHED` / `REVOKED`），`is_initial = PUBLISHED`。
  - **不复用** `payroll_result_status`：域不一致（工资条永远不存在 `IMPORTED` / `RECONCILED`）。复用会让 YAML `enum_values`（生成 DDL CHECK）与 `value_help`（下拉取枚举表）出现两套值域，是元数据驱动的反例。
- `payroll_target_system` / `payroll_item_category` / `payroll_line_unit` **全部复用** B1 既有枚举，不重复播种（`value_help.source.type: enum` 直接引用既有 `enum_type_id`）。
- 一致性双守：`test_schema_enum_consistency.py`（YAML `enum_values` ↔ 快照 CHECK）+ v548 测试断言 YAML `enum_values` ≡ `NEW_ENUMS` 值集合（沿用 `test_hcm_core_enums.py` 模式）。

### 2.5 `payroll_period` 扩展（0/1 列）

若 `payroll_period` 需要 `result_batch_id` 反向指针则加可空列；**默认不加**——批次用 `payroll_period_id` 外键即可，反向查询走索引，避免双向指针漂移。

### 2.6 元数据契约（YAML 级落点，逐项为唯一事实源）

> 原则：**字段 / 索引 / 状态机 / 动作 / 视图全部在 BO YAML 声明**；迁移只做 DDL 与枚举、权限播种；服务只按声明执行。键名沿用 `payroll_period.yaml` / `attendance_payroll_input.yaml` 现有写法。

| 落点 | `payroll_result_batch.yaml` | `payroll_result_line.yaml` | `payslip.yaml` |
|---|---|---|---|
| 标识 | `table_name: payroll_result_batches`；`display_name_field: code` | `table_name: payroll_result_lines`；`display_name_field: item_code` | `table_name: payslips`；`display_name_field: period_code` |
| 归属 | `semantics.category: transactional`；`org_scope.mode: direct`（field `org_id`） | `semantics.category: transactional`（`org_scope` 透传批次） | 同左 |
| 父子 | `ui_view_config.child_sections: [{child_object: payroll_result_line, display: tab}]` | `parent_object: payroll_result_batch`；`hierarchy.parent_field: batch_id` | `child_sections: [{child_object: payroll_result_line, parent_field: payslip_id, display: tab}]`（依赖 §4.3 平台小改） |
| 台账/删除 | `aspects: [audit_aspect]`；`deletion_policy.mode: restrict` | 同左 | 同左（三表禁级联删） |
| 写入口 | `generic_api_mode: read_only` | `generic_api_mode: read_only` | `generic_api_mode: read_only` |
| 枚举引用 | `source_system → enum payroll_target_system`；`status → payroll_result_status` | `category → payroll_item_category`；`unit → payroll_line_unit` | `status → payslip_status` |
| 关联下拉 | `payroll_period_id → payroll_period`；`attendance_payroll_input_id → attendance_payroll_input`；`currency_id → currency`；`org_id → org` | `batch_id → payroll_result_batch`；`employee_id → employee`；`payslip_id → payslip` | `batch_id → payroll_result_batch`；`employee_id → employee`；`org_id → org` |
| 状态机 | `transitions`: `reconcile(IMPORTED→RECONCILED)` / `publish(RECONCILED→PUBLISHED)` / `revoke(PUBLISHED→REVOKED)`，各带 `permission` | 无（明细无状态） | **无**（`status` 为批次投影，见 §10.3 F-1） |
| 动作 | `action_runtime` 4 条：`import` / `reconcile` / `publish` / `revoke` | 无（只读） | 无（`revoke` 归批次，避免双主人） |
| 视图 | `ui_view_config` 三态齐全 + `skip_auto_menu: true` | 三态（主要作子表复用）+ `skip_auto_menu: true` | 三态 + `skip_auto_menu: true` |
| 打印 | `child_sections` 供 `print_service.load_document` 取明细 | 字段可被 `print_template` 白名单引用 | `document_profile.number_field/state_field` 齐备 |

字段级 `semantics`：金额列 `readonly_always: true` 且 `data_category: number`；`code` / `source_batch_no` / `item_code` `searchable: true`；`status` / `source_system` / `category` `filterable: true`（`filter_type: enum`，`filter_scope: local`）；PII 字段（`employee_no` 之外）一概不新增。

---

## 3. 服务契约（`meta/services/payroll_result_service.py`）

> 模块头写清：只做结果承接，不做任何薪资计算；所有金额来自外部，服务只做校验、聚合、快照。

### 3.1 `import_payroll_result(conn, tenant_id, payload) -> dict`

- 入参：`{payroll_period_id, source_system, source_batch_no, attendance_payroll_input_id?, currency_id, total: {employee_count, gross, deduction, net}, lines: [...]}`。
- 幂等：`(tenant_id, source_system, source_batch_no)` 已存在且 `status ∈ {IMPORTED, RECONCILED}` → **同事务全量替换明细**（先删后插），版本号不变；`status = PUBLISHED` → 抛 `PAYROLL_RESULT_IMMUTABLE`；`REVOKED` → 允许新批次（同 `source_batch_no` 拒绝，需新号或 `-R2` 后缀）。
- 校验（失败不落库）：必填/币种一致（`PAYROLL_RESULT_MULTI_CURRENCY`）/`amount > 0`/`category` 合法/员工存在且工号快照匹配/汇总与明细聚合一致（`PAYROLL_RESULT_TOTAL_MISMATCH`，容差 0.01）。
- 写入：批次 `status = IMPORTED`，`imported_at = now`。

### 3.2 `reconcile_payroll_result(conn, tenant_id, batch_id, mode='strict') -> dict`

与 B1 导出批次对账（基线 = `attendance_payroll_input_lines`，通过 `attendance_payroll_input_id` 定位）：

| 差异类型 | 判定 | 阻断发布 |
|---|---|---|
| `MISSING_IN_RESULT` | 基线有、结果无（按 `employee_id + 考勤 item_code` 交集） | 是（strict） |
| `AMOUNT_MISMATCH` | 同键金额差 > 0.01 | 是（strict） |
| `QUANTITY_MISMATCH` | 同键数量差 > 0.0001 | 是（strict） |
| `EXTRA_IN_RESULT` | 结果有、基线无（外部独有工资项，如基本工资/个税） | **否**（正常，只记录） |
| `DUPLICATE_LINE` | 同键重复行且非补发标记 | 是 |

- 对账范围只覆盖**考勤来源项**：白名单**从数据派生**——`payroll_item` 中 `source_item_code IS NOT NULL` 的 `code` 集合（B1 现有 13 项），服务内**禁止硬编码 13 个字符串**；集合为空时按 `PAYROLL_RESULT_BASELINE_MISSING` 处理。外部独有项天然不参与，避免“外部含个税就永远对不上”的伪差异。
- `mode='strict'`：有阻断差异 → `batch.status` 保持 `IMPORTED`，写 `reconcile_summary_json`，抛 `PAYROLL_RESULT_RECONCILE_DIFF`（错误串带差异计数）。
- `mode='warn'`：允许带差异进入 `RECONCILED`，**必须**提供 `override_reason`，写 `change_event`（`payroll_result.reconcile_override`）；`EXTRA_IN_RESULT` 单靠它不算差异，不需要 override。
- `attendance_payroll_input_id` 为空 → 只能 `warn` 且强制 override（`PAYROLL_RESULT_BASELINE_MISSING`）。

### 3.3 `publish_payroll_result(conn, tenant_id, batch_id) -> dict`

- 前置：`status = RECONCILED`（否则 `PAYROLL_RESULT_NOT_RECONCILED`）；周期 `status ≠ OPEN`（`PAYROLL_PERIOD_NOT_LOCKED`，与 B1 口径一致：LOCKED 后才允许出结果）。
- 原子事务：按员工聚合明细 → 写 `payslips`（快照）→ 回填 `payroll_result_lines.payslip_id` → `batch.status = PUBLISHED` + `published_at`。
- 幂等：已 `PUBLISHED` 再调 → 直接返回现状（不重算、不重写）。
- 审计：`change_event` 记 `payroll_result.published`（员工数、总额、批次号）。

### 3.4 `revoke_payroll_result(conn, tenant_id, batch_id, reason) -> dict`

- `PUBLISHED → REVOKED`：`payslips.status = REVOKED`（保留行），员工侧立即不可见；`reason` 必填，写 `change_event`。
- 撤销后修正数据 → 新批次（新 `source_batch_no`），不原地改。

### 3.5 员工侧查询

- `list_employee_payslips(conn, tenant_id, employee_id, limit)`：只返回 `status = PUBLISHED`，按 `period_start` 倒序。
- `get_employee_payslip(conn, tenant_id, employee_id, payslip_id)`：校验归属，否则 `PAYSLIP_NOT_FOUND`（统一 404，避免探测他人是否存在）。
- `group_payslip_lines(payslip_id)`：`EARNING` / `DEDUCTION` 两组 + `EMPLOYER_COST` 单列（不展示给员工的项按 `payroll_item.category` 过滤）。

### 3.6 错误码与事务边界

| 错误码 | HTTP | 触发 | 副作用 |
|---|---|---|---|
| `PAYROLL_RESULT_TOTAL_MISMATCH` | 400 | 汇总 ≠ 明细聚合（容差 0.01） | 零写入 |
| `PAYROLL_RESULT_MULTI_CURRENCY` | 400 | 明细币种 ≠ 批次币种 | 零写入 |
| `PAYROLL_RESULT_INVALID_LINE` | 400 | `amount ≤ 0` / `category` 非法 / 员工或工号不匹配（错误串带行号） | 零写入 |
| `PAYROLL_RESULT_IMMUTABLE` | 409 | 已 `PUBLISHED` 后重导 | 零写入 |
| `PAYROLL_RESULT_RECONCILE_DIFF` | 409 | strict 模式存在阻断差异 | 只写 `reconcile_summary_json` |
| `PAYROLL_RESULT_BASELINE_MISSING` | 400 | 无 `attendance_payroll_input_id` 且未给 override | 零写入 |
| `PAYROLL_RESULT_NOT_RECONCILED` | 409 | 非 `RECONCILED` 发布 | 零写入 |
| `PAYROLL_PERIOD_NOT_LOCKED` | 409 | 周期仍 `OPEN` | 零写入 |
| `PAYROLL_RESULT_INVALID_STATE` | 409 | 迁移动作的前置状态不满足 | 零写入 |
| `PAYSLIP_NOT_FOUND` | 404 | 员工侧不存在 / 非本人 / 未发布 / 已撤销（统一不区分） | 只记 `change_event` 失败尝试 |

事务边界：`import` = 一个事务（先删后插 + 汇总二次校验，任何异常整体回滚）；`publish` = 一个事务（写 payslips → 回填 `payslip_id` → batch 状态/时间戳）；`revoke` = 一个事务（payslips 状态 + batch 状态 + 事件）。所有状态字段只允许在对应动作内更新，`apply_state` 之外禁止裸写（`test_status_write_boundary.py` 登记）。

---

## 4. 动作与 API

### 4.1 管理侧（HR）

| 动作 | 权限码 | 说明 |
|---|---|---|
| `payroll_result_batch.import` | `payroll_result_batch:import` | 接收 JSON；Excel 走既有 `import_export_service`（`payroll_result_line` 导入方案） |
| `payroll_result_batch.reconcile` | `payroll_result_batch:reconcile` | 参数 `mode` |
| `payroll_result_batch.publish` | `payroll_result_batch:publish` | 发布 |
| `payroll_result_batch.revoke` | `payroll_result_batch:revoke` | 撤销（需 `reason`）；**不挂 `payslip.revoke`**，状态机只有一个主人 |

挂 `action_runtime`，handler 在 `payroll_result_service`（与 B1 的 `payroll_batch_export_handler` 同一模式）。四条声明键必须齐备：`action_ref` / `label` / `handler` / `permission` / `input_schema` / `output_schema` / `governance: audit` / `idempotent`；`input_schema` 只声明服务真实消费的键（`import` 的 `lines[]` 同 §3.1；`reconcile` 的 `mode ∈ {strict,warn}` + `override_reason`；`publish` 无参数；`revoke` 的 `reason` 必填、长度 ≤ 200）。

### 4.2 员工侧（`meta/api/self_service_api.py`，前缀 `/api/v1/self`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/self/payslips` | 列表（期间、实发、状态恒 PUBLISHED） |
| GET | `/api/v1/self/payslips/<id>` | 明细（收入组 / 扣减组 / 合计） |
| GET | `/api/v1/self/payslips/<id>/pdf` | 调 `print_service.print_document('payslip', id, trigger='download')`，返回归档 PDF |

身份一律走 `resolve_self_context`，**不接受前端传 `employee_id`**。

### 4.3 打印

- 新增 print 模板：`bo_code = payslip`、`type_code = payslip`，header 绑 `payslip` 汇总字段，子集合 `payroll_result_lines`（`payslip_id` 关联）。
- `payslip.status = PUBLISHED` ⇒ 正式件；`REVOKED` ⇒ `print_service` 现有非正式状态水印逻辑接管（`NON_FORMAL_STATES` 增 `revoked`）。
- 模板变量白名单只放：工号、姓名、期间、各工资项、三项汇总、币种。**禁止**放身份证/银行卡号（PII 最小化）。
  - 落地注：`payslip` / `payroll_result_line` 均不持有姓名快照（PII 最小化取舍），模板实际只用明细 `employee_no` 标识员工；姓名如需上版面必须 join 主数据，属后续增强，不在本期白名单内。身份证 / 银行卡号不在任何一层白名单。
- **T5/T6 前置（平台小改）**：`print_service.load_document` 目前只按子对象 `hierarchy.parent_field` 找父键（[print_service.py](../meta/services/print_service.py) L125-L138），而 `payroll_result_line` 的主父键是 `batch_id`，工资条需要 `payslip_id`。需让 `child_sections` 支持段级 `parent_field` 覆盖（`_section_field(section, 'parent_field') or _parent_field(...)`），并补一条“同一子对象被两个 header 引用时各取各父键”的单测；否则工资条 PDF 会打到别人的明细上。

### 4.4 员工侧响应契约（`ok()` 信封内）

| 端点 | `data` 形状 |
|---|---|
| `GET /api/v1/self/payslips` | `{items: [{id, period_code, period_start, period_end, net_amount, currency}], total}`；不返回 `status`（恒 `PUBLISHED`）；列描述走 `view_meta.list_columns('payslip', items, include=...)`，不手写列 |
| `GET /api/v1/self/payslips/<id>` | `{payslip: {id, period_*, gross_amount, deduction_amount, net_amount, currency, published_at}, groups: {earnings: [...], deductions: [...], employer_costs: [...]}, detail_facets: [...]}`；行字段 `item_name / quantity / unit / amount`；不返回 `employee_id`、`batch_id`、`cost_center_code` |
| `GET .../pdf` | `Content-Type: application/pdf` + `Content-Disposition`；归档走 `print_service.print_document('payslip', id, trigger='download')`；失败映射 `PAYSLIP_PDF_FAILED`（500） |

- 三个端点身份一律由 `resolve_self_context` 解析，**不接受前端传 `employee_id`**。
- 列表默认 12 条、`limit ≤ 50`；按 `period_start DESC, id DESC`，游标口径与既有自助列表一致。

---

## 5. 权限与可见性

| 角色 | 范围 | 约束 |
|---|---|---|
| 员工 | 仅本人 | `employee_id` 由登录态解析；列表/详情/PDF 三处统一校验 |
| HR 专员 | 本组织 | `org_scope.mode: direct`；批次列表默认不展示个人金额，详情页才展开 |
| 薪酬管理员 | 全租户 | 导入/对账/发布/撤销四码分离，不复用通用 CRUD 权限 |
| 审计 | 只读 | 可查 `change_event` 与 `print_runs`，不可看明文金额以外的 PII |

- `payroll_result_batch` / `payslip` / `payroll_result_line` 均 `skip_auto_menu: true` + `generic_api_mode: read_only`：**写入口只有 4 个动作**，通用 CRUD 一律不可用（金额敏感 + 防绕过状态机）；HR 走专用元数据页 + 动作，员工走 `/api/v1/self`。读路径仍走通用 BO 读接口，受 `org_scope` 与对象权限过滤。
- 所有读路径写 `change_event`（`payslip.viewed`，只记 employee/payslip id，不记金额），便于合规追溯。

---

## 6. 迁移（`v548__hcm_payroll_result_payslip.py`）

> 编号落码前再核对（当前最大 v547；v548 若被其他会话占用则顺延，禁止跳号）。

1. 建表：`payroll_result_batches` / `payroll_result_lines` / `payslips`（DDL 逐字复制 `generated_schema.sql`，由 `test_schema_migration_drift.py` 守护；**YAML 先落、快照重建后再写迁移**，禁止先手写 DDL）。
2. 索引（6 条）：`ux_payroll_result_batch_code`、`ux_payroll_result_batch_source`、`idx_payroll_result_batch_period`、`idx_payroll_result_line_batch`、`idx_payroll_result_line_payslip`、`ux_payslip_batch_employee`。
3. 枚举播种（2 个，走 `v538` 的 `NEW_ENUMS` + `_do_enums` 幂等约定）：`payroll_result_status`（4 值，`is_initial = IMPORTED`）、`payslip_status`（2 值，`is_initial = PUBLISHED`）。**不重复播种** `payroll_target_system` / `payroll_item_category` / `payroll_line_unit`。
4. 权限播种（4 码，沿用 v538 的 action-permission 模式）：`payroll_result_batch:import|reconcile|publish|revoke`；**不播种** `payslip:*` / `payroll_result_line:*` 通用 CRUD 码（与 `generic_api_mode: read_only` 双保险）。
5. `verify`：三表 + 6 索引 + 2 枚举存在；缺表打印 `[SKIP]` 返回 True（沿用 v517 约定）。
6. `rollback`：按子 → 父删表（`payslips` → `payroll_result_lines` → `payroll_result_batches`），再删枚举（先 `enum_values` 后 `enum_types`）。
7. 不播业务数据、不预置工资项与打印模板（模板属于 T5/T6 的数据初始化）。

---

## 7. 任务拆解

| 编号 | 内容 | 交付物 | 验收 |
|---|---|---|---|
| **T1** | 三个 BO + 2 枚举 + 迁移 | 3 个 YAML（含 `ui_view_config` 三态 / `transitions` / `action_runtime` / `generic_api_mode: read_only`）+ `v548`（2 枚举 + 4 权限）+ drift 通过 | 表/6 索引/2 枚举存在；`test_schema_migration_drift.py` 绿；`test_schema_enum_consistency.py` 绿；空批次可建 |
| **T2** | 导入 + 幂等 + 汇总校验 | `payroll_result_service.import_payroll_result` | 同 `source_batch_no` 重导不重复；`PUBLISHED` 后拒改；汇总≠聚合 → `PAYROLL_RESULT_TOTAL_MISMATCH` |
| **T3** | 对账门禁 | `reconcile_payroll_result`（strict / warn） | 缺项/金额差/重复行阻断；`EXTRA_IN_RESULT` 不阻断；warn 必须 `override_reason` 且写事件 |
| **T4** | 发布 + 快照 + 撤销 | `publish_payroll_result` / `revoke_payroll_result` | 快照 = 明细聚合（逐分相等）；非 `RECONCILED` 拒发布；撤销后员工不可见、数据保留 |
| **T5** | 员工侧 API + 前端 | `self_service_api` 3 个端点 + `Payslips.vue` / `PayslipDetail.vue` + 菜单 | 只能看本人；未发布 404；他人 id 404；PDF 可下载 |
| **T6** | 打印模板 + 归档 | print 模板（`payslip`/`payslip`）+ `NON_FORMAL_STATES` 增 `revoked` | PDF 归档到附件；`print_runs` 留痕；变量白名单无 PII |
| **T7** | 收尾 | 回填 roadmap §5、本规格状态、跑 `gen_specs_index.py` | `python d:\filework\test.py --file meta/tests/service/payroll/test_payroll_result_service.py` 全绿；`--failed` 无新增 |

依赖：T1 → T2/T3（可并行）→ T4 → T5/T6 → T7。

### 7.1 交付记录（2026-12-13 回填）

| 编号 | 交付物 | 迁移 / 提交 |
|---|---|---|
| T1 | `payroll_result_batch` / `payroll_result_line` / `payslip` 三个 BO YAML + `payroll_result_status` / `payslip_status` 两枚举 + 4 权限码 | v548，`1465c8b5` |
| T2 | `payroll_result_service.import_payroll_result`（幂等 + 汇总二次校验） | `2df29186` |
| T3 | `reconcile_payroll_result`（strict / warn + `override_reason` 事件） | `e6900d01` |
| T4 | `publish_payroll_result` / `revoke_payroll_result` + 工资条快照与明细回填 | `4632084c` |
| T5 | `/api/v1/self/payslips` 三端点 + `Payslips.vue` / `PayslipDetail.vue` + 段级 `parent_field` | `4b99fd00` / `ae26dc7a` / `2848e38e` |
| T6 | `payslip/payslip` 标准打印模板 + `NON_FORMAL_STATES` 增 `revoked` + `field_sets.print_header` 白名单 | `3c9d7535` |
| T7 | 收尾：本篇状态与 §7.1、roadmap §5 回填、`gen_specs_index.py` 重生成 | 本次提交 |

> T6 的模板与默认绑定由 `payslip_templates.ensure_default_template` 在 App 装配期幂等写入（首装种子），不占迁移号；失败只告警，不影响启动（员工侧退回平台默认版式）。

---

## 8. 验收用例（Gherkin 摘要）

1. 导入两次同 `source_batch_no` → 明细行数不变、无重复、`imported_at` 刷新。
2. 导入金额与 `total` 不符 → `PAYROLL_RESULT_TOTAL_MISMATCH`，库中零写入。
3. 批次含两种币种 → `PAYROLL_RESULT_MULTI_CURRENCY`。
4. 基线缺 1 行考勤项 → strict 抛 `PAYROLL_RESULT_RECONCILE_DIFF` 且 `status=IMPORTED`。
5. 结果含外部独有项（基本工资、个税）→ 不算差异，可直接 `RECONCILED`。
6. warn + `override_reason` → `RECONCILED`，`change_event` 有 `reconcile_override`。
7. 未 `RECONCILED` 发布 → `PAYROLL_RESULT_NOT_RECONCILED`；周期 `OPEN` 发布 → `PAYROLL_PERIOD_NOT_LOCKED`。
8. 发布后 `payslips.net_amount = Σ earning − Σ deduction`（逐分相等）。
9. 员工 A 请求员工 B 的 payslip → 404；请求未发布批次 → 404。
10. 撤销后再请求 → 404；`payslips` 行与 `change_event` 保留。
11. PDF 下载 → 附件归档 + `print_runs` 一条；模板变量无身份证/银行卡。
12. 元数据守卫：`payroll_result_line` 在工资条详情下按 `payslip_id` 取数、在批次详情下按 `batch_id` 取数（段级 `parent_field` 生效，两处互不串行）。
13. 通用 API 写拦截：`POST/PUT/DELETE` 到 `payslip*` / `payroll_result_*` → 拒绝（`generic_api_mode: read_only`），无旁路写入。
14. 枚举域一致：`payslip.status` 下拉只有 `PUBLISHED` / `REVOKED`，DDL CHECK 与 `enum_values` 同集合。

---

## 9. 非目标

- 薪资计算（个税 / 社保公积金 / 折算 / 补发逻辑）——外部系统负责；
- 结果明细编辑（平台只读；修正走“新批次”）；
- 银行代发与回盘（P3 只生成支付文件）；
- GL 过账（P2 成本归集的前置，当前项目无凭证对象）；
- 申报表生成（社保/公积金/个税申报）。

---

## 10. 单一事实 / 元数据模型驱动审视（v1.1）

### 10.1 事实源矩阵（谁说了算）

| 事实 | 唯一来源 | 消费方 | 守护 |
|---|---|---|---|
| 表结构 / 列 / 类型 / 可空 / 默认 | BO YAML → `generated_schema.sql` | 迁移 DDL、BO 引擎 | `test_schema_migration_drift.py` |
| 状态集合与初始值 | `enum_types` / `enum_values`（迁移播种）+ YAML `enum_values` | DDL CHECK、下拉、服务校验 | `test_schema_enum_consistency.py` + v548 枚举断言 |
| 状态迁移（谁能改状态） | YAML `transitions`（批次 3 条） | action 层门禁 | `test_status_write_boundary.py` |
| 动作与权限码 | YAML `action_runtime` + 权限播种 | 动作路由、按钮显隐 | 权限表 + 动作单测 |
| 视图列 / 表单 / 详情 / 子表 | YAML `ui_view_config` | 通用页、`view_meta`、打印 | 前端零写死列 |
| 金额 | `payroll_result_lines.amount` | 批次汇总、工资条快照、打印 | 聚合校验 + 发布单测 |
| 工资条版式 | `print_template`（数据） | `print_service` | 模板不落代码 |
| 对账白名单 | `payroll_item.source_item_code`（数据） | `reconcile_payroll_result` | 禁止硬编码 13 项 |

### 10.2 结论

- **符合**：字段 / 索引 / 状态机 / 动作 / 视图 / 打印模板全部有且只有一个声明点；服务只做事务与校验，不持有第二份结构知识。
- **需要平台小改 1 处**：`print_service.load_document` 的子表父键需支持段级 `parent_field`（§4.3），否则「一张明细表两个父锚点」只能靠复制表解决，反而破坏 SSOT。
- **落码评审红线**：服务内硬编码状态字符串数组、硬编码 13 个考勤项、前端手写列、`payslip` 金额二次计算、迁移手写与快照不一致的 DDL。

### 10.3 v1.1 审视发现与修正

| # | 发现（v1.0 的问题） | 性质 | 修正 |
|---|---|---|---|
| F-1 | `payslip.status` 复用 `payroll_result_status`：CHECK 放开 `IMPORTED/RECONCILED`，下拉也出现非法值 | 枚举域不一致 | 新建 `payslip_status`（2 值）；`status` 定义为批次状态的**投影**，只由 publish/revoke 写 |
| F-2 | 撤销动作声明在 `payslip.revoke`，但状态机在批次上 | 动作/状态双主人 | 改为 `payroll_result_batch.revoke`；`payslip` 无 transitions、无动作 |
| F-3 | 对账写死「13 项白名单」 | 元数据 vs 代码双源 | 改为 `payroll_item.source_item_code` 数据派生 |
| F-4 | `payroll_result_line` 同时挂批次与工资条，通用 `load_document` 只认 `hierarchy.parent_field` | 父子锚点冲突 | `child_sections` 支持段级 `parent_field`（平台改动 + 单测） |
| F-5 | 三对象未声明 `generic_api_mode`，通用 CRUD 可能绕过状态机直写金额 | 写入口多源 | 三对象 `generic_api_mode: read_only` + 不播种通用 CRUD 权限 |
| F-6 | 批次/工资条汇总列与明细金额并存 | 必要冗余 | 保留，但定义「只由聚合单向写入」+ 发布逐分断言；禁止任何反写 |

---

## 11. 风险与未决

| 风险 | 处置 |
|---|---|
| 外部系统不含考勤项、对账恒红 | 对账只覆盖交集项 + `EXTRA_IN_RESULT` 不阻断；`warn` + override 留痕 |
| 工资条金额与外部系统口径不一致引发争议 | 快照冻结 + `print_runs.payload_hash` + 版本号；对外声明“平台展示外部结果” |
| 员工侧越权探测 | 统一 404（不区分“不存在”与“无权限”） |
| 大批量导入（万级员工） | 分批事务（每 1000 行）+ 汇总二次校验；控制器限流 |
| 周期口径 | 复用 `payroll_period`，不新建“结果期”概念 |

未决（P2/P3 再定）：
- 成本归集：`cost_allocation_json` 放批次还是明细；是否按 `EMPLOYER_COST` 单独出凭证草稿；
- 支付文件：列模板放 `payroll_export_profile` 还是独立 `payment_profile`；
- 工资条多语言/模板版本：先单模板，多语言按 `print_template.version` 演进。