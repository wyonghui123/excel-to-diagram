# Spec：领域层通用化 P7 —— 单一事实源收尾（租户原语 / 读行器矩阵 / 声明覆盖率）

> 日期：2026-12-12｜前序：`spec-bo-generalization-p6-2026-12-12.md`（B0–B4 已落地，B5 登记至此）
> 状态：待批准（T0 已实测，见 §1；执行前不改行为）
> 硬约束（沿用 P5/P6）：数值 / 文案 / 规则码 / 错误码**逐位不变**；不碰在途域（`attendance_*` / `absence_*` / `payroll_*` / `piece_rate*` / `freight_order*` / `work_order*` / `fulfillment_*` / `purchase_order_fulfillment_service.py`）；测试唯一入口 `python d:\filework\test.py --file|--single`（禁 pytest，L1）；只 `git add` 自有文件并 `git commit -- <paths>`；不新建 .md（spec 除外）；多人并发禁 `git stash`（L7）。

## 0. 实现契约摘要（执行期只读本节）

| 批次 | 做什么 | 新增/改动 API | 出口条件 |
|---|---|---|---|
| **B0** | 只读盘点：72 处读行器「表 × 列 × 过滤 × 别名」差异矩阵；16 处租户变体分类（exists / insert / 多表 / 守卫+执行） | —— | 矩阵填满并写入本 spec §3.1；**矩阵未填满不许改 B2/B3 代码** |
| **B1** | L0 租户原语补齐：`tenant_exists` / `tenant_insert_parts` / `tenant_values_parts` | `meta/core/tenant_sql_guard.py` 增 2–3 个纯函数（无 SQL 执行、无表名解析） | 5 处私有副本归零（2 `_tenant_scoped_exists` + 3 `_tenant_scoped_insert_parts`） |
| **B2** | 租户判定单口径：`apply_tenant_scope` 内部改调 `is_tenant_scoped`（fail-safe 反向默认），去掉「未登记=不筛」的 fail-open 分支 | 无新 API；`tenant_sql_guard.apply_tenant_scope` 判定源改为 `tenancy.is_tenant_scoped` | 226 处调用点行为不变（REGISTRY 覆盖表集合不变）；新增闸门 `tenant_scope_dual` = 0 |
| **B3** | 读行器收敛：只合并矩阵里**列/过滤/别名逐字相同**的簇（预计 sales / purchase 各 1 簇），差异项保留并登记 | `meta/core/line_reader.py`（薄封装，按声明读行；不接管 SQL 拼接） | 合并簇数 ≥2 且定向测试全绿；差异簇登记 `READER_DIVERGENCE_ALLOWLIST` |
| **B4** | `table_name(entity)` 单参 + 声明缺失 fail-fast：分批删 270 处冗余 fallback 字面量 | `MetadataResolver.table_name(entity, fallback=None)`；`fallback=None` 且未声明 → 抛 `MetadataError` | 可静态解析站点 fallback 全删；不可解析站点登记 allowlist；闸门 `table_name_fallback` 升级 ERROR |
| **B5** | 闸门扩面 + 解析链收口：错误码扫描扩到 `meta/api` + `meta/core`；`audit_derived_fields` 删退役 alias（`role → roles`）改走 `MetadataResolver` | `platform_check.collect_error_codes` 扫三目录；`audit_derived_fields` 4 层链收敛为 1 层 | 三目录错误码 100% 登记；alias 字典只剩「非 BO 片段」项 |

**明确不做（登记 P8）**：`inline_time` 扩判据（实测 252 处 / 100 文件）、单号统一走 `NumberSequenceEngine`（需产品确认格式契约）、状态机 YAML 驱动、`org_function` 建 BO、`TenantScopedQuery`（守卫+执行合一的统一封装）、金额 `snapshot_fields` 读声明（声明覆盖率 7/39 单据，先由 P7-B0 矩阵旁证再定）。

## 1. 背景与 P7 的定位

P6 已把「同一段骨架各写一份」的四类主干（表名副本 / 租户谓词副本 / 错误类导入 / 金额回写 / 行序号）收口。剩下的缺口不是「副本」，而是**真源分散**：判定口径两套、读行 SQL 72 份无量化差异、`table_name` 仍强制传 fallback（等于每个调用点各存一份表名）、闸门只覆盖三分之一代码面。

P6 §10.3 的四条结论即 P7 的范围来源：「真正让事实源唯一的 4 件事留 P7，都需要先清存量」。

### 1.1 T0 实测（2026-12-12，真实树）

| # | 事实 | 实测值 | 证据 |
|---|---|---|---|
| T1 | 读行器 helper 定义 | **80 处 / 44 文件**（去测试 5、`core/amount_writer` 2、`scripts` 1 → 生产 **72**，与 P6 §1 B-5 一致） | `def _load_(order\|line\|header)\w*\(` |
| T2 | 租户私有 helper 定义 | **21 处**（生产 15 + core 3 + 测试替身 3）；形态 6 类：`exists` ×2 / `insert_parts` ×3 / 多表片段 ×2 / 守卫+执行 ×7 / 列值拼装 ×1 | §1.2 表 |
| T3 | `MetadataResolver.table_name(` 调用点 | **270 处 / 59 文件**（含测试与闸门自检 8 处） | P6-B1 把 17 处副本替换为 resolver 调用后上升，非新增冗余 |
| T4 | 租户判定两套口径 | `TENANT_SCOPED_TABLES = (LEGACY ∪ SCHEMA) − PLATFORM − EXEMPT − VIEWS`（[tenancy.py:274](file:///d:/filework/excel-to-diagram/meta/core/tenancy.py#L274)）；`is_tenant_scoped` **反向默认**（未登记=True）；`apply_tenant_scope` 用 **`table not in TENANT_SCOPED_TABLES` 即原样返回**（未登记=不筛） | 生成器漂移时 raw SQL 静默跨租户 |
| T5 | 错误码闸门覆盖面 | `collect_error_codes` 只扫 `meta/services`（[platform_check.py:783](file:///d:/filework/excel-to-diagram/meta/tools/platform_check.py#L783)） | `meta/api` / `meta/core` 的错误码无人拦 |
| T6 | 金额声明覆盖 | `snapshot_fields` 仅 **7 个 schema**（inventory_adjustment / inventory_count / purchase_order / receipt / sales_quotation / shipment / transfer_shipment） | 39 个事实单据里 7 → P8 |
| T7 | 表名 fallback 现状 | `table_name_fallback` WARN 闸门 **0 命中**（无「字面量 ≠ 声明」），即 270 处 fallback **全是声明值的副本** | P6-B0 实跑 |

### 1.2 租户变体 16 处（P7-B1 的迁移清单）

| 形态 | 站点 | 缺口 |
|---|---|---|
| 自拼 `exists` WHERE | [assignment_permission_grant_service.py:214](file:///d:/filework/excel-to-diagram/meta/services/assignment_permission_grant_service.py#L214)、[security_member_exception_service.py:176](file:///d:/filework/excel-to-diagram/meta/services/security_member_exception_service.py#L176) | 缺 `tenant_exists(...)` |
| 自拼 INSERT 列（逐字三副本） | [allocation_service.py:37](file:///d:/filework/excel-to-diagram/meta/services/allocation_service.py#L37)、[pricing_service.py:54](file:///d:/filework/excel-to-diagram/meta/services/pricing_service.py#L54)、[permission_service.py:38](file:///d:/filework/excel-to-diagram/meta/services/permission_service.py#L38) | 缺 `tenant_insert_parts(...)` |
| 多表片段 / 取值 | [org_membership_projection_service.py:133,141](file:///d:/filework/excel-to-diagram/meta/services/org_membership_projection_service.py#L133)、[workflow_engine.py:59,72](file:///d:/filework/excel-to-diagram/meta/core/workflow_engine.py#L59) | 缺「多表 × tenant_condition 组合」；`workflow_engine` 在 core，已可直用 `tenant_condition` → 本批先归 core 侧 |
| 守卫 + 执行合一 | [external_worker_account_service.py:76,87](file:///d:/filework/excel-to-diagram/meta/services/external_worker_account_service.py#L76)、[print_repository.py:76](file:///d:/filework/excel-to-diagram/meta/services/print_repository.py#L76)、[compliance_record_service.py:86,91,99](file:///d:/filework/excel-to-diagram/meta/services/compliance_record_service.py#L86)、[user_api.py:43](file:///d:/filework/excel-to-diagram/meta/api/user_api.py#L43)、[master_data_merge.py:826](file:///d:/filework/excel-to-diagram/meta/core/master_data_merge.py#L826)、[control_parameter_service.py:74](file:///d:/filework/excel-to-diagram/meta/core/control_parameter_service.py#L74) | 需 `TenantScopedQuery` 设计 → **P8**，本批只登记 |
| 列/值拼装 | [workflow_engine.py:59,72](file:///d:/filework/excel-to-diagram/meta/core/workflow_engine.py#L59) | 可并入 `tenant_insert_parts` 的 values 变体（B1） |

## 2. 范围与非目标

### 在范围内

- B0 只读矩阵（读行器 72 + 租户 16 分类）。
- B1 `tenant_exists` / `tenant_insert_parts`（+ values 变体）下沉 `core/tenant_sql_guard.py`，迁移 5 处 + core 侧 2 处。
- B2 租户判定口径统一（`apply_tenant_scope` 改用 `is_tenant_scoped`）+ 只读闸门 `tenant_scope_dual`。
- B3 读行器**同构簇**合并（`core/line_reader.py` 薄封装），异构簇登记。
- B4 `table_name(entity)` 单参 + 未声明 fail-fast（分批删 fallback 字面量）。
- B5 错误码闸门扩面 + `audit_derived_fields` 解析链收敛。

### 非目标

1. **不做 `inline_time` 扩判据**：实测 252 处 / 100 文件，且大量是「业务日 vs 系统时」混用，需先出时区口径文档 → P8。
2. **不做单号统一**：12 处单据号含周期/前缀/位数，属产品口径，改动即动单据编号。
3. **不做状态机 YAML 驱动**：`document_status` 补 `is_terminal/assert_transition` 会改动作可用性判定。
4. **不做 `TenantScopedQuery`**：守卫+执行合一涉及 7 个站点、3 类 `ds/conn` 入口签名，先设计再实施。
5. **不读金额声明**（`snapshot_fields`）：覆盖率 7/39 时读声明会造成「部分单据读、部分硬编码」的更差形态。
6. **不动 `table_name` 的 153→270 处之外新逻辑**：B4 只删「冗余 fallback」，不改解析顺序。

## 3. 批次设计

### 3.1 B0 只读矩阵（前置交付物）

**读行器矩阵**（72 行，列：文件:行 / 函数 / 表 / 列集合 / 过滤 / 别名 / 租户包装 / 返回形态）：

按「列集合 + 过滤 + 别名」三键做等价类划分，落成本 spec §3.1.1（执行期回填）。判据：

| 簇 | 判定 | 处置 |
|---|---|---|
| **同构** | 三键逐字相同（表名可有差异 → 参数化） | B3 合并到 `line_reader.load_lines(...)` |
| **近同构** | 仅 `status` 过滤或列顺序不同 | 显式参数化（`status_filter=`），不猜缺省 |
| **异构** | 列集合不同 / 有派生列 / `invoice_id AS order_id` 类别名 | 保留，登记 `READER_DIVERGENCE_ALLOWLIST` |

**租户变体分类**：§1.2 已给出，B0 只需为 `exists` / `insert_parts` 写「逐字对照」证明三副本相同（差异非零则各自保留）。

### 3.2 B1 租户原语（L0）

```python
def tenant_exists(data_source, table, *, row_id, id_column='id', tenant_id=None) -> bool
def tenant_insert_parts(data_source, table, *, tenant_id=None) -> tuple[str, list]  # (列片段, 参数)
def tenant_values_parts(data_source, table, *, tenant_id=None) -> tuple[str, list]  # VALUES 占位符片段
```

- 复用 `has_tenant_column` 探针 + `tenant_condition`，**不新增缓存**（沿用 `has_tenant_column` 的 per-ds 缓存）。
- `tenant_insert_parts` 三副本逐字相同才合并；若 `permission_service` 版本带 `created_at` 之类差异 → 保留差异并只合并租户列部分。
- 出口：5 处私有副本删除，`tenant_scope_copy` 闸门（P6-B1 已有）**仍为 0**；core 侧 `workflow_engine._tenant_scoped_columns/_values` 改调原语。

### 3.3 B2 租户判定单口径

- `apply_tenant_scope` 的 fail-open 分支（`table not in TENANT_SCOPED_TABLES → return sql`）改为 `is_tenant_scoped(table)` + `has_tenant_column` 双判据：
  - `is_tenant_scoped=False` → 原样返回（平台/共享表，语义不变）
  - `is_tenant_scoped=True` 但表上无 `tenant_id` → **原样返回**（保持现行为，255 视图/历史表依赖此行为）→ 因此「判据统一」只影响**生成器漂移**场景：旧分支会把已声明 `tenancy:` 但未进 `TENANT_SCOPED_TABLES` 的表当共享表放行，新分支会要求 `has_tenant_column` 后再决定。
- 新增闸门 `tenant_scope_dual`（ERROR）：要求 `apply_tenant_scope` 的判定源与 `is_tenant_scoped` 一致（AST 检查：`tenant_sql_guard` 内不得再出现 `not in TENANT_SCOPED_TABLES` 的 fail-open 分支）。
- 出口：`tools/gen_tenant_tables.py --check --tracked-only` 通过；226 处调用点定向测试全绿。

### 3.4 B3 读行器收敛

- 新增 `meta/core/line_reader.py`：
  ```python
  def load_lines(data_source, object_type, parent_id, *, columns=None, parent_field=None,
                 status_field=None, status_values=None, order_by=None, tenant_id=None) -> list
  ```
  列集合只接受**声明列**（`document.line_parent_field` / 字段 `db_column`），不接字面量 SQL。
- 仅合并 §3.1 的「同构」簇；「近同构」逐步参数化但**每簇单独提交**。
- 出口：至少 2 簇合并（sales / purchase 各 1），`service/sales` + `service/purchase` + `service/transfer` 定向测试全绿；异构簇数写入 allowlist（只减不增）。

### 3.5 B4 `table_name` 单参 + fail-fast

- 签名：`table_name(entity, fallback=None)`；`fallback` 为 `None` 且 `get_table_name` 返回 `None` → 抛 `MetadataError`（含 entity 名）。
- 分批（按「entity 能否静态解析」三类，逐批提交）：
  1. **可解析**（entity 在 registry 且声明 `table_name`）：删 fallback 字面量，改单参。
  2. **动态 entity**（`table` 由变量传入，如报表/导出）：保留双参，登记 allowlist。
  3. **非 BO 片段**（`_standard_actions` 等 15 个未声明表名的片段）：保留双参，登记 allowlist。
- 闸门 `table_name_fallback` 升级：**声明存在 + 传了字面量 fallback = ERROR**（当前 WARN 只报「不一致」）。
- 出口：270 处里可解析批全删；闸门 `table_name_fallback` = 0 ERROR；`meta/tests/architecture/` 全绿。

### 3.6 B5 闸门扩面 + 解析链收口

- `collect_error_codes`：扫描根从 `meta/services` 扩到 `meta/services` + `meta/api` + `meta/core`（排除 `tests`），先跑存量入基线（预计非 0），再「只减不增」。
- `audit_derived_fields` 4 层链：删硬编码 alias（`role → roles` 已退役表），改为 `materialization_registry → MetadataResolver → fail`；朴素复数兜底删除。
- 出口：`platform_check --all` 错误码项基线登记后 = 0 新增；`audit_derived_fields` 定向测试全绿。

## 4. 风险与回退

| 风险 | 触发条件 | 回退/缓解 |
|---|---|---|
| R1 B4 误删真在用 fallback | 某 entity 只在运行时注册（插件/动态 BO） | 命中 `MetadataError` 即暴露；每批只删一个域并跑该域定向测试；保留 allowlist 逃生口 |
| R2 B2 判据统一改变跨租户可见性 | `SCHEMA_TENANT_TABLES` 与 `TENANT_SCOPED_TABLES` 漂移 | 先跑 `gen_tenant_tables.py --check`；`has_tenant_column` 双判据保证「无列即不筛」；基线法（回退自有文件）取证 |
| R3 B3 合并引入列缺失 | 簇内列集合「看似相同」实则有 `_extra` | 矩阵三键逐字比对；每簇单独提交 + 该域全量测试 |
| R4 B1 `insert_parts` 三副本有隐藏差异 | 某副本带 `created_by` | 先做逐字 diff；有差异则只合并租户列部分 |
| R5 在途域冲突 | `fulfillment_*` / `work_order_*` 同时在改 | 字面排除；`git status` 逐文件核对 pathspec |

## 5. 验收

1. 静态闸门：`python -m meta.tools.platform_check --all`（含新增 `tenant_scope_dual`）无新增 ERROR；`table_name_fallback` = 0。
2. 生成器：`python tools/gen_tenant_tables.py --check --tracked-only` 通过。
3. 元模型 lint：`python meta\tools\lint_metamodel.py --all` 无新增（既有 `[numbering] freight_order` 他人项除外）。
4. 定向测试（`test.py --file`）：`service/purchase`、`service/sales`、`service/transfer`、`service/inventory`、`service/tenant`、`architecture/`。
5. 基线法：任何「改动后新增失败」必须用 `git diff --output` → `git checkout --`（仅自有文件）→ 跑同目录 → `git apply` 还原取证，禁用 `git stash`。
6. 每批独立提交：`git commit -- <自有 paths> [spec/INDEX]`。

## 6. 开放问题（需批准时确认）

| # | 问题 | 默认建议 |
|---|---|---|
| Q1 | B3 是否允许新增 `core/line_reader.py`（P6 曾判「B5 默认不做」） | 允许，但只合并同构簇；不做全量迁移 |
| Q2 | B4 是否接受「270 处大批量机械改动」 | 接受，但按域分批（sales → purchase → inventory → 其余），每批可独立回滚 |
| Q3 | B2 是否维持「无 `tenant_id` 列即不筛」 | 维持（视图/历史表依赖）；只改判定源，不改兜底 |
| Q4 | B5 错误码扩面后存量非 0 是否入基线 | 入基线（只减不增），不要求一次清零 |

## 7. 后续候选（P8）

1. `inline_time` 扩判据（252 处 / 100 文件，需先定「业务日 vs 系统时」口径）。
2. 单号统一走 `NumberSequenceEngine`（产品确认格式契约）。
3. 状态机 YAML 驱动（`document_status` 补 `is_terminal / assert_transition`）。
4. `org_function` 建 BO 声明 + `function_type.enum_values`（P5 §8 第 5 项）。
5. `TenantScopedQuery`（守卫 + 执行合一，7 站点）。
6. 金额 `snapshot_fields` 读声明（先补齐 7 → 39 单据）。
7. `audit_derived_fields` 之外的「朴素复数表名」兜底清理（P6 §10.1 F8 残留）。