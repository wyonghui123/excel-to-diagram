# Spec：业务平台层（L1）治理规则与守卫细化（2026-12-03）

> 依据：`spec-platform-layering-execution-kernel-2026-12-01`、本轮缺口分析 G1–G8、`analysis-platform-l1-governance-competitive-2026-12-03`。
> 范围：只治理 **L1 业务平台**（org_* / party_scope / project* / approval* / message* / notification* / case_* / change_* / rule_*），打印平台（L0）不在本期。
> 原则：检测只能防新增；存量越界与规则空转必须靠结构性修复。Phase 1 守卫不改变运行时行为。

## 1. 背景与目标

### 1.1 背景

现有架构守卫只覆盖了部分层：

- 层依赖方向：`test_layering_contract.py` 覆盖 L0–L5，L1 有 5 条越层边被冻结。
- 跨层写表：`test_layer_write_boundaries.py` **只扫 L2/L3**，L1 完全未覆盖。
- 裸 `org_id IN`：仅扫 L2–L4，**L1 整体豁免**，与 Spec 只豁免权限/组织/规则内部的口径不一致。
- `allowed_doc_ref_types`：内核已有校验函数，但只有配送路径调用，唯一任务派生入口 `child_task.ensure_task` 未接线。
- 租户隔离、前端分层、事件完整性、`org_scope_enforce` 灰度：均无架构级门禁。

结果是：**新代码可以在 L1 写出越层依赖/越层写表/漏租户谓词而不触发 CI**，存量越层边也没有归属与收敛期限。

### 1.2 业务目标

1. L1 的治理规则从“文档约定”变为“CI 可执行”，新增越界一律失败。
2. 5 条 L1 越层边全部收敛到 0，而不是永久冻结。
3. 规则空转项（`allowed_doc_ref_types`、`project_task` 语义）在唯一入口生效。
4. 所有冻结项带 owner 与到期时间，防止“冻结即遗忘”。

### 1.3 涉众目标

- 架构/平台团队：能用一条命令看到 L1 是否越界、谁负责、何时收敛。
- 业务模块开发者：违规信息可定位到 file:line，并给出修复建议。
- PM/发布负责人：灰度（org_scope、租户运行时断言）可回退，不影响发版。

## 2. 需求类型概览

| 类型 | 适用 | 依据 |
|---|---|---|
| 业务需求 | 是 | 分层 Spec 的 L1 定义与治理缺口 |
| 涉众需求 | 是 | 架构团队维护成本、开发者反馈效率 |
| 解决方案需求 | 是 | 守卫矩阵 + 归位 + 唯一入口校验 |
| 功能需求 | 是 | FR-001–FR-010 |
| 非功能需求 | 是 | NFR-001–NFR-005 |
| 外部接口需求 | 是 | IF-001–IF-004（测试入口、基线、开关、事件登记） |
| 过渡需求 | 是 | TR-001–TR-004（基线冻结、归位、灰度、回滚） |

## 3. 功能需求

### FR-001：L1 跨层写表守卫

- **描述**：架构守卫 MUST 扫描 L1–L3 服务的写 SQL（INSERT/UPDATE/DELETE），禁止写入归属 L4 的业务表（sales/purchase/inventory/shipment/receipt/invoice 等）。对 `ds.insert/update/delete` 调用，表名 MUST 为字符串常量；变量表名视为违规（避免动态 SQL 绕过）。
- **验收标准**：
  - 在 L1 文件中新增 `UPDATE sales_orders ...`，测试失败并输出 `L1 -> L4 table` 与 file:line。
  - 现有 L2/L3 行为不回归；基线文件不得新增键或增大计数。
  - `ds.update(table_var, ...)` 出现在 L1 文件即失败。
- **优先级**：Must
- **类型**：解决方案 / 功能
- **来源**：缺口分析 G1；竞品：Dynamics model→assembly 只向下、SAP 禁改标准。

### FR-002：L1 组织谓词守卫（豁免收窄）

- **描述**：裸 `org_id IN` 扫描 MUST 从 L2–L4 扩展到 L1–L4；豁免 MUST 从“整层 L1”收窄为文件名白名单：`org_service.py`、`org_scope_service.py`、`org_admin_scope_service.py`、`org_context_resolver.py`、`party_scope_service.py`、`org_party_mirror_service.py`。其余 L1 模块与 L2–L4 同规。
- **验收标准**：
  - 在 `project_overview_service.py` 写入裸 `org_id IN`，测试失败。
  - 白名单文件内的存量不报错；新增白名单文件需修改 Spec 与基线。
  - 基线为 0 新增、只减不增。
- **优先级**：Must
- **类型**：功能
- **来源**：缺口分析 G2；分层 Spec §FR-007；竞品：ServiceNow 默认私有 scope。

### FR-003：L1 越层依赖收敛到 0

- **描述**：5 条 L1 越层边 MUST 按下述归属归位，不再以冻结形式长期存在：

  | 现文件（L1） | 目标归属 | 处理 |
  |---|---|---|
  | `case_executors/task_exception.py` | L4 | 迁为 `inventory_case_executor.py`，通过 L0 hook 注册到 case 执行器注册表 |
  | `case_executors/maintenance.py` | L3 | 迁为 `equipment_case_executor.py`，同上注册 |
  | `approval_task_service.py → task_stage` | L3 能力 | L3 启动时向 L0 hook 注册 `task_stage`，L1 延迟解析 |
  | `project_structure_baseline_service.py → item_structure_select_service` | L2 | 整体迁为 `item_structure_baseline_service.py`；唯一生产调用方 `bo_action_registrations` 与测试同步改 import，不引入 hook |

- **验收标准**：
  - `layering_baseline.json` 中 `L1->L2/L3/L4/L5` 计数全部为 0。
  - 归位后的模块可在应用启动时完成注册；不启动上层模块时，L1 调用返回明确错误而不是静默降级。
  - 相关服务测试与行为测试保持通过。
- **优先级**：Must
- **类型**：解决方案
- **来源**：缺口分析 G1/G3；竞品：Dynamics model split、SAP released API。

### FR-004：`allowed_doc_ref_types` 在唯一入口生效

- **描述**：
  1. 将 `parse_allowed_doc_ref_types`、profile 读取与校验下沉到 `meta/core/task_kind_profile.py`（L0）。
  2. `child_task.ensure_task` 新增可选参数 `task_kind`；传入时 MUST 在插入 `tasks` 前校验 `doc_ref_type`。
  3. `WorkExecutionService.assert_doc_ref_allowed` 改为委托 L0 实现，保留原 API。
  4. 未配置 profile 或列为空时放行（兼容存量）。
- **验收标准**：
  - 非法 `doc_ref_type` 通过 `child_task.ensure_task(task_kind=...)` 被拒，错误码 `doc_ref_type_not_allowed`。
  - 配送路径现有测试与 `test_location_resolver` 保持通过。
  - 无 profile 的历史调用行为不变。
- **优先级**：Must
- **类型**：功能
- **来源**：缺口分析 G4；分层 Spec FR-008；竞品：Odoo manifest 依赖由加载器统一校验。

### FR-005：`project_task` 只产需求、不产执行任务

- **描述**：
  1. 配置层：执行类 `kind_code` 的 `allowed_doc_ref_types` MUST NOT 包含 `project_task`。
  2. 运行期：`doc_ref_type='project_task'` 只在 `task_kind` 明确标记为需求类时允许；否则按 FR-004 拒绝。
  3. 守卫：断言 `project_task` 的保存/审核链路不产生 `tasks` 行。
- **验收标准**：
  - 用 `project_task` 作为执行任务的 `doc_ref_type` 创建任务被拒。
  - 现有项目概览/任务看板测试通过。
- **优先级**：Should
- **类型**：功能
- **来源**：缺口分析 G5；分层 Spec FR-009/FR-010。

### FR-006：租户隔离静态守卫 + 影子运行时断言

- **描述**：
  1. 新增架构测试：扫 L1–L4 的字面量 SQL，命中租户域表时 MUST 出现 `tenant_id` 或使用 `tenant_condition` / `_tenant_scoped_sql`。
  2. 运行时：`TENANT_GUARD_SHADOW=1` 时，`tenant_sql_guard` 对漏谓词查询记录 `tenant_guard_shadow` 指标/日志，不阻断。
  3. 静态基线只减不增；影子模式观察一版后由单独 Spec 决定 enforce。
- **验收标准**：
  - 新增 L1 裸租户表查询触发静态测试失败。
  - shadow 模式不改变查询结果，只产生一条计数。
- **优先级**：Should
- **类型**：功能 / 非功能
- **来源**：缺口分析 G6；竞品：Salesforce governor 运行时硬约束。

### FR-007：前端业务平台分层守卫

- **描述**：
  1. 新增前端分层测试：`src/views/**` 不得直连 axios/fetch；`src/components/**` 不得 import `src/views/**`。
  2. 以当前 **8 个生产越层文件**为基线（1 个 view + 7 个 components；另有 2 个测试文件匹配但排除），只减不增。
  3. 逐个消除：view 改走 service；components 依赖的逻辑抽到 composables 或 common 组件。
- **验收标准**：
  - 新增越层引用导致测试失败。
  - 基线文件每消除一项必须同步删除对应条目。
- **优先级**：Should
- **类型**：功能
- **来源**：缺口分析 G7；分层 Spec TR-006；竞品：ArchUnit 分层测试。

### FR-008：事件类型登记完整性 + `masterdata.changed.v1`

- **描述**：
  1. `change_event_types` 暴露 `is_registered(event_type)`，作为事件词表真源。
  2. 守卫测试扫描 `publish(` 调用中的字面量 `event_type`，未登记即失败。
  3. 实现 `masterdata.changed.v1`：payload 至少 `{entity, id, version, changed_fields, org_id}`；幂等键 `entity:id:version`；由 `master_data_change_service` 在提交后发出。
  4. 运行期遇到未登记类型：测试环境拒绝，生产记录 `event_type_unknown` 指标并跳过。
- **验收标准**：
  - 新增未登记事件类型导致测试失败。
  - 主数据变更每次版本变化恰好发出一次事件；重放不重复消费。
- **优先级**：Should
- **类型**：功能
- **来源**：缺口分析 G8；分层 Spec FR-006；竞品：Odoo manifest 缺依赖即失败。

### FR-009：`org_scope_enforce` 分域灰度

- **描述**：
  1. compat 模式下记录“本应过滤但未过滤”的差异计数（按模块维度）。
  2. 每个域提供“compat 与 enforce 结果一致”的门禁测试；差异为 0 才允许把该域参数切为 enforce。
  3. 顺序：主数据/项目 → 库存/财务；`party_scope_service.intra_trade` 从桩改为 `visible_org_ids_for_function()`。
  4. 回滚：参数切回 off 即恢复兼容模式。
- **验收标准**：
  - 项目概览在 compat/enforce 下结果一致。
  - 差异计数为 0 前，切换脚本拒绝执行。
- **优先级**：Could（Phase 2）
- **类型**：过渡 / 功能
- **来源**：缺口分析 G9；竞品：SAP A–D 成熟度、Dynamics app sealing。

### FR-010：基线治理（Owner + 到期）

- **描述**：所有架构基线 MUST 记录 `count`、`owner`、`expires_at`、`reason`；CI 规则：新增键或计数增大失败；到期只告警并输出到期清单。
- **验收标准**：
  - 5 条 L1 越层边、7 处 L1 状态写豁免、前端 9 文件均带 owner 与到期日。
  - 到期后测试输出 `BASELINE_EXPIRED` 清单，不影响其他断言。
- **优先级**：Must
- **类型**：解决方案
- **来源**：缺口分析 G3 的“冻结无归属”。

## 4. 非功能需求

### NFR-001：守卫性能

- **描述**：全部架构守卫串行执行时间 ≤ 15s（不含被测业务测试）。
- **测量**：`test.py --file` 逐个计时求和。
- **优先级**：Should

### NFR-002：Phase 1 零行为变更

- **描述**：FR-001/002/007/010 只新增测试与基线，不修改运行时路径。
- **测量**：对同一数据集，改造前后接口响应与 DB 快照一致。
- **优先级**：Must

### NFR-003：可定位性

- **描述**：每条违规输出 `rule_id`、`file:line`、`当前值/允许值`、修复建议一行。
- **优先级**：Must

### NFR-004：确定性

- **描述**：扫描顺序、基线输出稳定排序，重复运行结果一致。
- **优先级**：Should

### NFR-005：无新增第三方依赖

- **描述**：使用 Python `ast` 与现有测试框架；前端守卫使用现有 Node/Vitest。
- **优先级**：Must

## 5. 外部接口需求

### IF-001：测试入口

- **类型**：CLI
- **入口**：`python d:\filework\test.py --file <绝对路径>`
- **交互**：逐个运行 `meta/tests/architecture/test_*.py` 与前端守卫测试。
- **错误处理**：非零退出码 + 违规明细。

### IF-002：基线文件

- **类型**：文件契约
- **路径**：`meta/tests/architecture/baselines/<rule>.json`
- **Schema**：`{ "rule_id": str, "items": [{ "key": str, "count": int, "owner": str, "expires_at": "YYYY-MM-DD", "reason": str }] }`
- **错误处理**：schema 非法即测试失败。

### IF-003：运行时开关

- **类型**：环境变量 / 控制参数
- **键**：`TENANT_GUARD_SHADOW`、`ORG_SCOPE_ENFORCE`（沿用）、`EXECUTION_KERNEL_V2`（沿用）
- **行为**：未设置时保持现状；shadow 只记录不阻断。

### IF-004：事件登记

- **类型**：Python API
- **入口**：`meta/core/change_event_types.is_registered(event_type) -> bool`
- **错误处理**：未登记返回 False；发布端按 FR-008 处理。

## 6. 过渡需求

### TR-001：基线冻结先行

- **描述**：先测量并冻结 L1 违规（越层 5、状态写 7、前端 9、组织谓词 0），再启用新守卫。
- **策略**：一个 PR 只加守卫与基线，不改业务代码。
- **回滚**：revert 该 PR，无运行时影响。

### TR-002：越层归位

- **描述**：每条越层边一个 PR，含 import 调整、启动注册、相关测试。
- **策略**：先 L4/L5 执行器，再 L3 回调，最后 L2 基线服务。
- **回滚**：按边 revert；`layering_baseline.json` 计数回填。

### TR-003：任务校验接线

- **描述**：`child_task.ensure_task` 的 `task_kind` 为可选参数，存量调用不传即保持原行为。
- **策略**：先新增 L0 实现与测试，再逐路径传参。
- **回滚**：`EXECUTION_KERNEL_V2=false` 或移除传参。

### TR-004：org_scope 灰度

- **描述**：按域切换，参数即开关。
- **策略**：差异计数为 0 才切；先主数据/项目。
- **回滚**：参数回 off，无需发版。

## 7. 约束与假设

### 7.1 技术约束

- 测试唯一入口是 `test.py`，禁止直接 pytest。
- 仅用 Python AST，不引入新扫描框架。
- 分层定义以 `layering_baseline.json` 为唯一真源。
- L1 不得 import L2–L5；跨层回调一律经 L0 hook（所有层都允许依赖 L0）。

### 7.2 业务约束

- Phase 1 不允许改变现有接口行为。
- 冻结项必须带 owner 与到期日。

### 7.3 假设

- 5 条 L1 越层边的来源已核对（本轮 grep 验证）—— Verified。
- 前端越层基线已实测：1 个生产 view + 7 个生产 components（另有 2 个测试文件不计入）—— Verified（2026-12-03）。
- `project_structure_baseline_service` 无 L1 生产调用方（唯一调用方为 `bo_action_registrations`）—— Verified（2026-12-03）。
- M1 实测（2026-12-03）：L1–L3 直写 L4 表 0 处；L1 无法静态解析的 `ds.*` 表名 0 处（支持模块常量与同包常量导入）；L1 白名单外裸 `org_id IN` 0 处（仅 org_service.py 4 处、org_scope_service.py 3 处，均在白名单内）—— Verified。
- `masterdata.changed` 尚未实现（Spec 标为缺口）—— Assumed，实施前复核。
- 所有层可直接依赖 L0 hook 注册表—— Verified（L0 为最低层）。

## 8. 优先级与里程碑

| ID | 需求 | 优先级 | 理由 |
|---|---|---|---|
| FR-001 | L1 写表守卫 | Must | 当前最大盲区 |
| FR-002 | L1 组织谓词守卫 | Must | 统一口径，零存量成本 |
| FR-010 | 基线治理 | Must | 防冻结遗忘 |
| FR-003 | 越层收敛 | Must | 真实越界，需结构性修复 |
| FR-004 | 任务校验接线 | Must | 规则空转 |
| FR-005 | project_task 语义 | Should | 依赖 FR-004 |
| FR-007 | 前端分层 | Should | 独立可并行 |
| FR-006 | 租户守卫 | Should | 先静态后影子 |
| FR-008 | 事件完整性 | Should | 含新事件实现 |
| FR-009 | org_scope 灰度 | Could | Phase 2 |

里程碑：

- M1（守卫 + 基线）：FR-001、FR-002、FR-010；不改行为。
- M2（唯一入口）：FR-004、FR-005。
- M3（越层归位）：FR-003；L1 基线清零。
- M4（外围门禁）：FR-007、FR-006、FR-008。
- M5（灰度）：FR-009。

## 9. 变更/设计提案（RFC）

### 9.1 As-Is 分析

- 分层定义：`meta/tests/layering_baseline.json`（L0–L5、`may_import`、`cross_layer_exceptions`）。
- 方向守卫：`meta/tests/test_layering_contract.py`；L1 冻结 5 条边。
- 写边界：`meta/tests/architecture/test_layer_write_boundaries.py` 只扫 L2/L3。
- 组织谓词：同一文件只扫 L2–L4。
- 任务派生：`meta/tests/architecture/test_task_derivation_guard.py` 只拦表名/INSERT。
- 状态写：`test_status_write_boundary.py` 覆盖全服务，L1 存量豁免 7 处。
- 任务校验：`work_execution_service.assert_doc_ref_allowed` 仅 `transport_execution_service` 调用；`meta/core/child_task.py` 无校验。
- 前端：未找到分层守卫测试；分层 Spec TR-006 列出 9 个越层文件。
- 事件：`meta/core/change_event_types.py` 只做词表归一；无发布端完整性校验。

### 9.2 目标态

1. **守卫矩阵**：L1–L4 统一受写边界、组织谓词、租户谓词约束；前端有独立分层守卫；事件发布受登记表约束。
2. **跨层回调**：新增 L0 `meta/core/hook_registry.py`（`register_hook/get_hook`），上层在启动时注册，L1 只通过 hook 调用，不 import 上层。
3. **唯一入口**：`child_task.ensure_task` 是任务创建的唯一校验点；`task_kind_profile` 是声明式配置真源。
4. **基线治理**：统一 `baselines/*.json`，带 owner/到期。

### 9.3 详细设计

**Hook 注册表（L0）**

- `register_hook(name: str, impl: Callable) -> None`；重复注册覆盖需显式 `replace=True`。
- `get_hook(name)` 未注册时抛 `HookNotRegistered`，错误信息提示需要加载的模块。
- 启动顺序：`meta/api/app.py` 导入上层执行器模块 → 完成注册 → 再对外提供 API。

**越层归位**

- `inventory_case_executor.py`（L4）：迁入原 `task_exception.py`，import `inventory_posting_service`、`quality_case_executors`（L4→L5 合法），注册 `hook 'case_executor.task_exception'`。
- `equipment_case_executor.py`（L3）：迁入原 `maintenance.py`，注册 `hook 'case_executor.maintenance'`。
- L1 `case_executors/__init__.py` 改为从 hook 注册表解析执行器；未注册时返回明确错误。
- `task_stage`：L3 模块启动时注册 `hook 'task_stage'`；`approval_task_service` 用 `get_hook('task_stage')`。
- `item_structure_baseline_service.py`（L2）：整体迁入结构基线计算，更新 `bo_action_registrations` 与测试的 import；不注册 hook（无 L1 调用方）。

**任务校验**

- `meta/core/task_kind_profile.py`：`load_profile(ds, task_kind)`、`parse_allowed_doc_ref_types(profile)`、`assert_doc_ref_allowed(ds, task_kind, doc_ref_type)`。
- `child_task.ensure_task(..., task_kind=None)`：有 kind 且配置非空时校验；错误码 `doc_ref_type_not_allowed`。
- `WorkExecutionService.assert_doc_ref_allowed` 委托 L0；`transport_execution_service` 不动。

**租户守卫**

- 静态：复用 AST 工具；表归属沿用写边界守卫的 L4 表集合 + 各层自有租户表；命中后要求同一条语句字符串含 `tenant_id` 或同函数调用 `tenant_condition`。
- 运行时 shadow：`tenant_sql_guard` 增加 `guard_enabled()` 与 `record_shadow(table, sql_hash)`；只记日志/指标。

**前端守卫**

- Node 脚本扫描 `src/views/**/*.vue`（禁止 `axios`/`fetch(`）与 `src/components/**/*.vue`（禁止 `from '@/views/`）；基线 JSON 只减。

**事件登记**

- `EVENT_TYPES` 常量集合 + `is_registered`；`change_event_dispatcher.publish` 校验；测试扫描字面量。
- `masterdata.changed.v1` 在 `master_data_change_service` 事务提交后发出，带幂等键。

### 9.4 方案对比

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A 只加守卫，存量继续冻结 | 成本最低、零风险 | 越界永久存在，冻结无期限 | 拒绝 |
| B 守卫 + 归位 + 唯一入口（本 Spec） | 存量清零、规则落地、可灰度 | 需要跨模块改 import | **选用** |
| C 一次性运行时 enforce | 最快见效 | 误伤面大、回滚成本高 | 拒绝（FR-009 分域做） |

| 组织谓词豁免 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| 豁免整个 L1 | 实现简单 | 项目/审批/案例全部失守 | 拒绝 |
| 文件名白名单 | 精确、可审计 | 新增文件需显式登记 | **选用** |

### 9.5 实施与迁移

实施顺序：

1. 度量并冻结基线（FR-010）。
2. 扩展写边界与组织谓词守卫到 L1（FR-001/002）。
3. 下沉任务校验并接 `child_task`（FR-004），再收紧 `project_task`（FR-005）。
4. 执行器与基线服务归位（FR-003），L1 越层计数清零。
5. 前端守卫（FR-007）→ 租户守卫（FR-006）→ 事件完整性（FR-008）。
6. `org_scope` 分域灰度（FR-009）。

风险与缓解：

- 归位导致启动顺序缺失 → hook 未注册时抛明确错误；启动集成测试覆盖。
- 任务校验误伤存量 → `task_kind` 可选 + `EXECUTION_KERNEL_V2` 开关；先在配送路径验证。
- 租户 shadow 误报 → 只记录不改写；先观察一版。
- 前端基线遗漏 → 实施前重新扫描，以实测数字更新 Spec。

测试策略：

- 单元：hook 注册/未注册、task profile 校验、事件登记。
- 架构：写边界、组织谓词、租户、前端、层方向（L1 计数为 0）。
- 集成：项目概览、审批提交、案例执行器、主数据变更事件、配送建任务。
- 回归：`test_layering_contract`、`test_layer_write_boundaries`、`test_task_derivation_guard`、`test_status_write_boundary`、`test_location_resolver`、print 四件套。

回滚：

- 守卫类：revert PR，无运行时影响。
- 归位类：按边 revert，回填基线计数。
- 校验类：`task_kind=None` 或开关关闭。
- 灰度类：参数回 off。

## 10. TBD 清单

| ID | 事项 | 研究结论 / 建议 | 状态 |
|---|---|---|---|
| TBD-1 | `project_structure_baseline_service` 归 L2 还是 L1+hook | 唯一生产调用方是 `bo_action_registrations`，无 L1 消费者；按 Dynamics/SAP「代码归位到拥有依赖的层」原则，**整体迁 L2，不引 hook** | 已决策 |
| TBD-2 | 前端越层文件数量 | 实测 **8 个生产文件**（1 view + 7 components），另有 2 个测试文件排除；基线按 8 冻结 | 已决策 |
| TBD-3 | 未登记事件类型的生产处理 | Schema Registry 类做法是生产端注册/校验失败即拒绝（默认 BACKWARD）。建议**测试与生产都 fail-fast**；存量未登记类型建 legacy 白名单（带到期），白名单外拒绝 | 建议采纳（待灰度确认） |
| TBD-4 | 动态 SQL 表名禁用范围 | OWASP/Microsoft 要求动态标识符走应用内固定 allowlist、未知即拒绝。建议复用已有 `platform_baseline.json` 的 `table_const` 基线：**L1 新增零容忍，L2–L3 存量冻结** | 已决策 |
| TBD-5 | 5 条 L1 越层边的 owner 与到期日 | 参考 ArchUnit/fitness function 与债务登记：owner = 模块负责人、架构组仲裁；统一到期 **2027-03-31**，每季度复核 | 建议采纳 |
