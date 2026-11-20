# Tasks: 平台级 Case 内核

> 依据: `docs/specs/spec-platform-case-2026-11-19/spec.md`
> 执行原则: 每个任务独立可验证、独立提交；先内核后 T14；不改无关文件。

## 0. 全局约定

- 测试唯一入口：`python d:\filework\test.py --single <测试文件>`（cwd = `d:\filework\excel-to-diagram`）；
- 迁移验证：复制临时库后跑 `python -m meta.core.migration_runner --db-path <tmp>`，连跑两次；
- schema 改动后：`python -m meta.tools.sync_schema --generate`，并 `--check` 零差异；
- 提交：`[pm-authorized]` 前缀；按 `feat(backend)` / `test` / `docs` 分类；
- 只 `git add` 本任务文件；不触碰其他会话的 `research-*-2026-11-19.md`；
- 禁止直接 `pytest`；禁止 `echo >` 写文件。

---

## K1 — Schema + 迁移 v316 + tenancy 注册

- [x] 已完成并提交（381933b0）

**目标**：五张表与索引落地，类型/权限/菜单种子可用。

**文件**

- 新增 `meta/schemas/case_type.yaml`
- 新增 `meta/schemas/case.yaml`
- 新增 `meta/schemas/case_line.yaml`
- 新增 `meta/schemas/case_action.yaml`
- 新增 `meta/schemas/case_link.yaml`
- 新增 `meta/migrations/v316__platform_case_kernel.py`
- 修改 `meta/core/tenancy.py`（`TENANT_SCOPED_TABLES` 加 5 表）
- 生成 `meta/schemas/generated_schema.sql`（由 sync_schema 生成）

**实现要点**

1. YAML 遵循现有惯例：`document` 六件套、`tenancy: tenant`、`aspects: [audit_aspect]`、
   `parent_object`、`import_export.auto_crud: false`、`ui_view_config.skip_auto_menu: true`
   （子表）、`skip_generic_api: true`（事务表；`case_type` 配置表可保留通用 CRUD）、
   `deletion_policy`、`indexes`（唯一索引用 `unique: true`）。
2. `case_action.yaml` 声明审批（不是 `case.yaml`）：
   ```yaml
   approval:
     table: case_actions
     amount_fields: [amount]
     title_prefix: 案例处置审批
     title_field: action_code
     id_key: case_action_id
     decision_actions:
       approve: case.approve_action
       reject: case.reject_action
   ```
3. 迁移建表 DDL 与 `sync_schema --generate` 输出一致；枚举 CHECK 与 YAML `enum_values` 一致。
4. 种子：
   - `number_sequences`：`name='案例编号'` / `code='CASE_NO'` / `pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}'` / `date_field='detected_date'` / `start_value=1` / `on_exhaust=error` / `status=active`；
   - `enum_types` + `enum_values`：`CASE_DELIVERY_REASON`（SHORT/OVER/DAMAGE/QUALITY/WRONG_ITEM/LATE/DOC_MISMATCH/OTHER）；
   - `case_types`：`DELIVERY_DISCREPANCY`（§11.1），引用上面的 `number_sequence_id` 与 `reason_enum_type_id`；
   - `permissions`：§9.1 全部权限码；
   - 菜单：顶级「案例中心」+ 子菜单「案例类型」。
5. `verify` 检查：5 表、关键索引、`CASE_DELIVERY_REASON` + 8 个值、
   `DELIVERY_DISCREPANCY` 的序列/枚举外键有效、权限码数量。
6. `rollback`：`cases` 非空时返回 `False`；空则删种子 + 表。

**验收**

```powershell
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check
Copy-Item meta\architecture.db $env:TEMP\case_kernel.db
python -m meta.core.migration_runner --db-path $env:TEMP\case_kernel.db
python -m meta.core.migration_runner --db-path $env:TEMP\case_kernel.db
```

预期：`--check` 零差异；两次迁移均成功且 `verify` PASS；重复种子不增加行数。

**提交**：`[pm-authorized] feat(backend): 平台 Case 内核 schema + v316 迁移`

---

## K2 — 类型配置与生命周期纯逻辑

- [x] 已完成并提交（f4bb171a）

**目标**：不依赖 DB 的配置装载/校验与状态迁移，供服务层复用。

**文件**

- 新增 `meta/core/case_kernel/__init__.py`
- 新增 `meta/core/case_kernel/config.py`
- 新增 `meta/core/case_kernel/lifecycle.py`
- 新增 `meta/core/case_kernel/events.py`
- 修改 `meta/core/event_names.py`（登记 10 个 `case.*`）
- 新增 `meta/tests/test_case_kernel.py`

**实现要点**

1. `CaseTypeConfig.from_row(row)`：解析 JSON 列；非法 JSON 抛 `CaseConfigError('CASE_TYPE_INVALID')`。
2. `lint_config(cfg)` 实现 spec §4.1 L1–L12；通过注入的 `sequence_exists` /
   `enum_type_exists` / `enum_value_exists` / `action_exists` 回调判定，纯逻辑模块不查库。
3. `lifecycle.py` 提供：
   - `CASE_STATUSES` / `CASE_TRANSITIONS`（§5.1）；
   - `ACTION_STATUSES` / `ACTION_TRANSITIONS`（§5.3）；
   - `can_transition(from,to)` / `assert_transition(...)`；
   - `next_stage(cfg, current, target)`：只前进，回退抛 `CASE_STAGE_REGRESS`；
   - `requires_approval(cfg, action_code, qty, amount)`。
4. 事件名常量**只在** `meta/core/event_names.py` 定义并加入 `ALL_EVENTS`（10 个 `case.*`）；
   `case_kernel/events.py` 只负责 `build_case_event_payload(...)`，不重复定义字符串。

**验收**

```powershell
python d:\filework\test.py --single meta/tests/test_case_kernel.py
```

覆盖：L1–L12 每条至少一正一反；状态/动作非法迁移；阶段跳阶/回退；审批阈值边界；
原因码必须来自 `enum_values.code`。

**提交**：`[pm-authorized] feat(backend): Case 类型配置与生命周期纯逻辑`

---

## K3 — Executor Registry + 内置执行器

- [x] 已完成并提交（e117f301）

**目标**：动作码到领域执行器的注册/查找，契约稳定且 fail-closed。

**文件**

- 新增 `meta/core/case_kernel/executors.py`
- 新增 `meta/tests/test_case_executors.py`

**实现要点**

1. `CaseActionContext` / `CaseExecutionResult` / `CaseActionDef` / `CaseActionExecutor` 按 spec §6.1。
2. `register_case_executor(executor, definition: CaseActionDef, case_type_code='*')`：
   - `definition.code` 必须等于 `executor.action_code`；
   - 重复键抛 `CASE_EXECUTOR_DUPLICATE`；
   - 精确类型优先于 `*`。
3. `get_case_action_def(...)` / `get_case_executor(...)`：无则返回 `None`，
   由服务抛 `CASE_ACTION_NOT_SUPPORTED`；`action_group` / `executor_key` 只在注册表定义。
4. 内置 `accept` / `credit_only` / `noop` / `effectiveness_verify` 四个通配执行器
   （`accept` 无副作用；`credit_only` 要求 `external_ref`，写
   `case_links(relation='finance_document')`，`side_effects=()`；`noop` 留痕；
   `effectiveness_verify` 留痕且 `action_group='verification'`）。
5. 提供测试辅助 `clear_registry()`（仅测试用，生产不调用）。

**验收**

```powershell
python d:\filework\test.py --single meta/tests/test_case_executors.py
```

覆盖：精确优先、重复注册、未知动作、返回值形状。

**提交**：`[pm-authorized] feat(backend): Case 执行器注册表`

---

## K4 — Case 服务（开案 / 行 / 链接 / 动作 / 关闭）

- [x] 已完成并提交（887d85fb、8da46a6e）

**目标**：完整业务闭环，事件与业务写同事务。

**文件**

- 新增 `meta/services/case_service.py`
- 新增 `meta/services/case_hold_bridge.py`（critical 挂起/释放，K6 只补测试与扫描）
- 新增 `meta/tests/test_case_actions.py`
- 修改 `meta/services/bo_action_registrations.py`（注册 `case.*` 动作）

**实现要点**

1. `open_case`：
   - 装载并 lint 类型；校验来源在 `source_object_types`；
   - `reason_code` 在类型原因枚举的启用值内（未配置枚举不限制）→ 否则 `CASE_REASON_INVALID`；
   - 取号 `NumberSequenceEngine`：必须在业务事务**之前**调用（引擎拒绝事务内取号），
     传 `date_values={'detected_date': detected_at}`；回滚只留空号；调用方已开事务时
     （交付同事务接入）由调用方先取号并传 `case_no`；
   - 写 `cases` + `case_lines`（`qty_affected`）；**来源只写 `cases.source_*`**，
     不写 `case_links(relation='source')`；
   - 汇总 `total_qty` / `total_amount`；`due_at = opened_at + due_days`；
   - `enqueue_event(case.opened)`，使用 §7 的 dedupe key；
   - `severity='critical'` → 同事务调 `case_hold_bridge.on_case_opened`（K6）；
   - 支持传入外部 `data_source` 并 `commit=False`，供交付模块同事务调用。
2. `add_line` / `add_link`：仅 `draft/open/in_progress`；`defect_code` 按类型枚举校验
   （`CASE_DEFECT_INVALID`）；唯一键冲突映射 `CASE_LINK_INVALID`。
3. `propose_action`：
   - 动作必须在 `allowed_action_codes`，且能在注册表取到 `CaseActionDef`
     （内核保留的 `effectiveness_verify` 不经此校验，由 `verify_effectiveness` 单独建）；
   - `action_group` / `executor_key` 从注册表快照写入；
   - 行级动作校验数量守恒（§5.4）与 `dedupe_key`；头级动作 `seq_no` 取同键最大值 +1；
   - `liability_mode='required'` 且动作 `action_group='disposition'` 时缺责任方
     → `CASE_LIABILITY_REQUIRED`（按分组判定，不硬编码领域动作码）；
   - `requires_approval` 为真 → 建审批任务（K5），否则自动 `approved`；
   - 事件 `case.action_proposed`。
4. `execute_action`：
   - `approved → executing` CAS（`UPDATE ... WHERE id=? AND status='approved'`）；
   - 查执行器；调 `validate` + `execute`；
   - 同步完成 → `executed`，写 `external_ref/result/executed_*`，重算
     `case_lines.qty_dispositioned`；
   - 重复调用且已 `executed` → 返回既有结果（不抛错）；
   - 执行器异常 → `failed`，抛 `CASE_EXECUTOR_FAILED`；
   - 事件 `case.action_executed`。
5. `resolve_case` / `verify_effectiveness` / `close_case` / `reopen_case` / `cancel_case`：
   - 按 §5.6 校验；关闭写 `close_code` / `closed_*`；
   - `verify_effectiveness` 建并执行 `effectiveness_verify` 动作，不写案件头验证字段；
   - `close_case` / `cancel_case` 同事务调 `case_hold_bridge.on_case_closed`（K6）；
   - `reopen` 校验 `closed`、`reopen_count+1`。
6. 所有更新用 `doc_version` 乐观锁，冲突 `CASE_CONFLICT`。

**验收**

```powershell
python d:\filework\test.py --single meta/tests/test_case_actions.py
```

覆盖：开案编号/事件、加行汇总、数量守恒、重复执行幂等、关闭阻断、重开计数、
事务回滚无 Case/动作/outbox。

**提交**：`[pm-authorized] feat(backend): Case 服务与动作闭环`

---

## K5 — 审批与待办接线

- [x] 已完成并提交（7139775e）

**目标**：动作审批复用 `approval_policies` + `tasks`，不新建审批引擎。

**文件**

- 修改 `meta/services/case_service.py`
- 新增 `meta/tests/test_case_approval.py`

**实现要点**

1. `DocumentApprovalResolver.resolve('case_action', action_id, trigger_action='case_action')`
   解析“谁审”（策略 `scope_bo='case_action'`，条件引用动作行字段 `action_code/qty/amount/case_id`）；
   无策略且需审批 → `CASE_APPROVAL_POLICY_MISSING`。
2. `ApprovalTaskService.create_task('case_action', action_id, policy_snapshot=..., actor=...)`；
   任务 id 写 `case_actions.approval_task_id`；`tasks.doc_ref_type='case_action'`、
   `doc_ref_id=action_id`；审批快照只存 `tasks`。
3. `case.approve_action` / `case.reject_action`：
   - 校验任务归属与 `approval_pending`；
   - approve → `approved` + `case.action_approved`；reject → `rejected`；
   - 审批快照只存 `tasks`（建任务时冻结）；`case_actions` 仅保留 `approval_task_id`
     与决策回调写入的 `decided_by` / `decided_at`，不另存快照。
4. 免审：`decided_by='system:auto'`，不发审批任务。

**验收**

```powershell
python d:\filework\test.py --single meta/tests/test_case_approval.py
```

覆盖：恒需审批、阈值审批、无策略 fail-closed、approve/reject、快照不回溯。

**提交**：`[pm-authorized] feat(backend): Case 动作审批接线`

---

## K6 — 超期扫描 + hold bridge

- [x] 已完成并提交（19a5e913）

**目标**：时限可观测；critical 案件自动挂起/释放。

**文件**

- 新增 `meta/services/case_overdue_scanner.py`
- 新增 `meta/tests/test_case_overdue.py`

**实现要点**

1. `scan_overdue(now=None)`：
   - 扫 `status NOT IN ('closed','cancelled') AND due_at < now`；
   - 扫 `case_actions.status IN ('proposed','approval_pending','approved') AND due_at < now`；
   - 每个 `(case_id, due_at)` / `(action_id, due_at)` 只发一次 `case.overdue`（outbox dedupe）；
   - 缺 `due_at` / `due_days` 跳过，不报错。
2. `case_hold_bridge`（K4 已建）：本任务只补测试，验证 critical 开案挂起、关闭/取消释放；
   不新建 hook 框架，由 `case_service` 同事务直接调用。
3. 扫描器不自动改状态，只发事件。

**验收**

```powershell
python d:\filework\test.py --single meta/tests/test_case_overdue.py
```

覆盖：案件超期、动作超期、重复扫描不重复发事件、critical 挂起与关闭释放。

**提交**：`[pm-authorized] feat(backend): Case 超期扫描与 hold 桥接`

---

## K7 — T14 交付签收差异（首个 Case 类型）

- [x] 已完成并提交（K7a 800bae50、K7b 79167107）

**目标**：签收差异走 Case 内核，完成原 §34.4 八条验收。

**文件**

- 新增 `meta/migrations/v317__delivery_discrepancy_config.py`
- 修改 `meta/schemas/type_definition.yaml`（4 个容差/策略字段）
- `delivery.yaml` 的 `variance_reason` 无需新增（v303 已提供）
- 修改 `meta/core/delivery/lifecycle.py`（`DeliveryTypeConfig` 增加 4 字段）
- 新增 `meta/services/case_executors/__init__.py`
- 新增 `meta/services/case_executors/delivery_discrepancy.py`
- 新增 `meta/services/delivery_discrepancy_confirm.py`（不改 `receipt_service.py`，避免与其他会话冲突）
- 新增 `meta/tests/test_case_delivery_discrepancy.py`

**实现要点**

1. v317 给 `type_definitions` 加 `tolerance_qty` / `tolerance_pct` /
   `backorder_policy` / `claim_window_days`；给 `delivery_lines` 加 `variance_reason`
   （值域 = `CASE_DELIVERY_REASON`）。这些键**只**存交付侧，
   `DELIVERY_DISCREPANCY.config` 保持 `{}`，执行器按 `delivery.document_type_id` 读取。
2. `confirm_received`：
   - 计算 `rejected_qty` 与容差；
   - `rejected_qty > 0` 或超容差 → 进入事务**前**先用 `NumberSequenceEngine` 取 `case_no`，
     再同事务 `case_service.open_case(..., case_no=...)`；
   - 行 `qty_affected = rejected_qty`；`reason_code = delivery_lines.variance_reason`；
   - 同 `(delivery_line, reason)` 已存在未关闭 Case 时复用，不重复开案。
3. 执行器注册（`case_type_code='DELIVERY_DISCREPANCY'`）：
   - `accept` / `credit_only` 用内置 `*:accept` / `*:credit_only`，不重复注册；
   - `return_credit` / `return_to_party`：`resolve_reverse_contract` + 既有 BO 创建服务；
   - `replace`：新建正向交付单；
   - `repair`：方向单 + 维修库位；
   - `scrap`：`inventory_adjustment`；
   - `backorder_create` / `backorder_close`：按 `open_qty` 建后续单 / 归零。
4. 执行成功后回写 `delivery_lines.rejection_disposition`（只读冗余）；
   禁止前端直写。
5. 不创建 `delivery_dispositions` 表；不实现三段式事件。

**验收**

```powershell
python d:\filework\test.py --single meta/tests/test_case_delivery_discrepancy.py
```

必须覆盖 spec §11.5 八条；另加：同一差异重复确认不重复开案。
审批路径（§11.5 #3/#4）先在夹具中建 `approval_policies(scope_bo='case_action',
trigger_action='case_action')`；迁移不播种审批策略，未配置时由 K5 的 fail-closed 覆盖。

**提交**：`[pm-authorized] feat(backend): T14 签收差异接入 Case 内核`

---

## K8 — 权限 / 菜单 / 只读 UI / 全量回归

- [x] 已完成并提交（b150363d）

**目标**：可用的管理入口与回归证据。

**文件（实际）**

- `meta/migrations/v316__platform_case_kernel.py`：无需修改（K1 已播种案例中心 / 案例类型菜单与权限码）
- 无需新增前端页面：菜单 `page_type=object_list` + `primary_object_type=case` 走现有元驱动页面
- 修改 `meta/schemas/case.yaml` / `case_line.yaml` / `case_action.yaml` / `case_link.yaml`：
  `skip_generic_api: true` → `generic_api_mode: read_only`（列表/详情可读，写面仍关闭）
- 修改 `meta/api/bo_api.py`：`read_only` 对象的 `/bo/<type>/<id>/actions/<action>` 放行（BO Action 是唯一合法写面）
- 修改 `meta/tests/test_generic_api_mode.py`：补 Action 路径放行用例
- 更新 `docs/specs/spec-unified-delivery-2026-11-18.md` §34.4：标注由 Case 内核实现
- 更新本 spec 状态为「已实现」

**实现要点**

1. 菜单：案例中心 / 案例类型；权限码 `case:read` / `case:create` / `case:update` / `case:delete`
   与 `case_type:*` 已随 v316 播种。
2. 列表只读展示：`case_no / case_type_code / source_doc_no / severity / status / stage /
   liability_party_type / due_at / owner_user_id`（`ui_view_config.list`）。
3. 详情页展示行、动作、链接（`child_sections`，`rowMutability: readonly`、`enableAutoCrud: false`），
   时间线沿用 audit / 事件，不新增历史表。
4. 动作按钮由 `case_types.allowed_action_codes` × 注册表计算可选项，前端不硬编码动作码。

**验收**

```powershell
python d:\filework\test.py --all
python d:\filework\test.py --failed
```

`--all` 的并发假失败必须再用 `--failed` 串行确认；交付回归：
`test_delivery_transit` / `test_shipment_service` / `test_receipt_service` 全绿。

**提交**：`[pm-authorized] feat(backend): Case 只读 UI 与 BO Action 写面放行`

---

## K9 — 服务案例与 GRC 案例（K9a–K9d）

> 依据：`spec-k9-service-case-draft.md`（v3）。不新建对象、不新增表/列/权限码；
> 动作实现只在执行器注册表，严重度阈值只在 `control_parameter_defs`。

### K9a — 迁移 `v322__case_service_grc_types.py`

- [x] 新增 `meta/migrations/v322__case_service_grc_types.py`（fb215b43）

**内容**：`CASE_COMPLAINT_REASON`（8 值）/ `CASE_FINDING_REASON`（6 值）两个枚举、
2 个控制参数（`case.severity.critical_threshold`=5、`case.severity.major_threshold`=4，
`value_type='int'`、`domain='platform'`）、3 个 case_type（`CUSTOMER_COMPLAINT` / `AUDIT_FINDING` /
`CONTROL_DEFICIENCY`，字段值见草案 §4.3，`reason_enum_type_id`/`number_sequence_id` 按 code 查 id）。
`migrate/verify/rollback/__main__`，幂等；rollback 先查 `cases` 引用再删种子。

**验收**：临时库连跑两次迁移均 PASS；`verify` 计数与 lint 断言通过。

**提交**：`[pm-authorized] feat(backend): v322 服务与 GRC 案例类型`

### K9b — 执行器 `case_executors/case_service_grc.py`

- [x] 新增 `meta/services/case_executors/case_service_grc.py`（174731b1）
- [x] 修改 `meta/services/case_executors/__init__.py`、`meta/services/case_service.py`（`_ensure_domain_executors`）

**内容**：`replace` / `repair` / `recall` / `quarantine` / `corrective_action` / `preventive_action` /
`compensating_control` / `risk_accept` 8 个执行器，按 case_type_code 精确登记；确定性单号
（`RP-{case_id}-{line_no}`、`REP-{case_no}-{line_no}`）；hold 键 `case_recall_hold` /
`case_quarantine_hold` 经受 `RuleHoldService`；执行器不 commit、不改案件状态。
`action_group` 必须落在 `case_actions` CHECK 内（`corrective` / `preventive`，非 `correction`）。

**验收**：`python d:\filework\test.py --single meta/tests/test_case_service_grc.py`（K9d 落地后）。

**提交**：`[pm-authorized] feat(backend): 服务与 GRC 案例领域执行器`

### K9c — 开案钩子与状态回写

- [x] 新增 `meta/services/case_intake.py`
- [x] 修改 `meta/services/case_hold_bridge.py`（`on_case_closed` 释放三个键，含 `case_line` 级）
- [x] 修改 `meta/services/case_service.py`（`open_case` 写 `parent_case_id` + 责任方/父子校验；`case_close_handler` 调回写）
- [x] 修改 `meta/core/case_kernel/config.py`（L13：同一动作不得同时出现在 `approval_action_codes` 与 `approval_rules`）

**内容**：`open_from_source` + `_ADAPTERS`（`service_request` 启用、`delivery` 登记不启用）；
SR 状态 `submitted/approved`；幂等去重；按 `service_request_lines` 建行；责任方必填/禁止；
`impact+urgency` 经 `ControlParameterResolver` 派生严重度，参数缺失回落 `default_severity`；
`sync_source_on_close` 单向回写 SR `closed`，失败只记日志。

**提交**：`[pm-authorized] feat(backend): 服务案例开案钩子与关闭回写`

### K9d — 测试与回归

- [x] 新增 `meta/tests/test_case_service_grc.py`（草案 §9 的 14 条，逐条落 DB 事实）

**验收**

```powershell
python d:\filework\test.py --single meta/tests/test_case_service_grc.py
python d:\filework\test.py --single meta/tests/test_case_actions.py
python d:\filework\test.py --single meta/tests/test_case_approval.py
python d:\filework\test.py --single meta/tests/test_case_delivery_discrepancy.py
python d:\filework\test.py --single meta/tests/test_case_overdue.py
python d:\filework\test.py --single meta/tests/test_case_kernel.py
```

**提交**：`[pm-authorized] test(backend): 服务与 GRC 案例 14 条验收`

---

## K10 — 平台 UI 能力（Case 作为首个接入对象）

> 依据：`spec-k10-case-ui-draft.md` v2（待审批）。原则：能力做通用、差异进 YAML、
> **零 Case 专属 Vue 组件**；不新增表 / 列 / 权限码；写面只经 BO Action。

### K10a — 平台通用读模型（P0）

- [x] 新增 `meta/services/ui_action_availability.py`（通用动作可用性 + 领域注册）
- [x] 新增 `meta/services/case_action_policy.py`（Case 状态/类型/审批规则 + 入参选项）
- [x] 新增 `meta/services/related_tasks_service.py`（头 + 子对象任务聚合）
- [x] 新增 `meta/services/object_relations_service.py`、`meta/services/object_ref_resolver.py`
- [x] 修改 `meta/api/bo_api.py`（详情注入 `available_actions`；`/bo/<type>/<id>/related-tasks`；`/bo/<type>/<id>/relations`）
- [x] 修改 `meta/services/approval_task_service.py`、`meta/api/task_api.py`（`approve_permission` / `context_object`）

**验收**：`meta/tests/test_case_ui_contracts.py` 全绿（草案 §9）。→ **8 passed**
→ 二次检查修正：可用性 provider 用 `meta_obj.id` 查找（`name` 为中文显示名）；`execute_action` 仅 approved 可用。

**提交**：`[pm-authorized] feat(backend): 平台动作可用性/关联任务/对象关系读模型`

### K10b — 平台通用组件（P0）

- [x] `DetailPage.vue`：按 `available_actions` 过滤；富入参 `select/number/date/textarea/search_help`
- [x] `MetaResourcePage.vue`：`dialog: form` 支持 `dialog_fields` 子集
- [x] 新增 `src/components/common/ObjectPage/RelatedTasksSection.vue`
- [x] 新增 `src/components/common/ObjectPage/ObjectRelationsSection.vue`
- [x] `AssociationSection.vue`：分派 `related_tasks` / `object_relations`
- [x] `TaskDetailDrawer.vue`：审批权限回退 + `context_object` 链接

**验收**：`npm run build` 通过；`k10_platform_ui.spec.js` 14 passed。
→ 二次检查修正：`transformActions` 保留 `dialog_fields`；`dialogMetaFields` 按 ui-meta 的 `key` 匹配。

**提交**：`[pm-authorized] feat(frontend): 通用任务/关系分区与动作可用性`

### K10c — 元数据与动作注册（P0）

- [x] `meta/schemas/case.yaml`：`list.actions` 快建 + `dialog_fields`；`detail.actions` 8 个；
      tab 重排（概览/受影响/处置/任务/关联/时限）；`tasks_config` / `relation_config`
- [x] `meta/schemas/case_action.yaml`：`approve_permission` / `context_object`、行动作、`detail`
- [x] `bo_action_registrations.py`：Case 展示元数据 + `case.add_line / add_link / remove_link`
- [x] `case_link` 子分区由关系 tab 取代

**验收**：`python -m meta.tools.sync_schema --check` 零差异；详情 tab 渲染无报错。
→ 校验结果：本次新增对象零漂移；仍有 6 处 **既有** 漂移（consignment 两表、print_templates.field_set、
vendor_invoice_lines 列与 2 个 CHECK），与 K10 无关。
→ 二次检查补齐：快建加 `permission: case:create`；`case.verify_effectiveness` 声明；
tab / child_section 统一 `order` 排序（概览→来源→受影响→处置→任务→关联→时限）。

**提交**：`[pm-authorized] feat(meta): Case UI 声明与补充动作`

### K10d — 测试与回归（P0）

- [x] 新增 `meta/tests/test_case_ui_contracts.py`（8 passed，含真实 YAML 声明契约）
- [x] 新增前端单测（可用性过滤 / dialog_fields / 任务分区 / 关系分区 / 审批权限；77 passed）
- [ ] 浏览器手工验收 6 条（草案 §9）— 待 PM 手工
- [x] K9 六个 Case 套件回归 + yaml_loader / ui_config（155 passed）
- [x] `npm run build` + chunk 循环检查通过（exit 0）

**提交**：`[pm-authorized] test(case): 平台 UI 能力与 Case 接入验收`

### K10e — P1（规格见草案 §13，已实现）

**E1 整改任务 1:1（D3-A）**
- [x] `meta/schemas/case_action.yaml`：`approval.remediation_task` 声明
- [x] `meta/core/approval_meta_loader.py`：透传 `remediation_task`
- [x] 新增 `meta/services/case_remediation_task.py`（`create_for_action` / `complete`）
- [x] `meta/services/case_service.py`：`decide_action` approved 分支同事务建任务
- [x] `meta/api/task_inbox_api.py`：`POST /api/v1/tasks/<task_id>/complete`
- [x] 新增 `meta/tests/test_case_remediation_task.py`

**E2 来源对象反向「相关案例」**
- [x] `meta/services/object_relations_service.py`：`_related_cases_group` + 分组装配
- [x] `meta/schemas/delivery.yaml`、`delivery_line.yaml`：`relation_config.related_cases`

**E3 通用 `stage_indicator` / `activity_timeline`**
- [x] 新增 `meta/services/stage_indicator_service.py`、`activity_timeline_service.py`
- [x] `meta/api/bo_api.py`：`read_bo` 注入 `stage_info`；新增 `/activities`
- [x] 新增 `StageIndicator.vue`、`ActivityTimeline.vue`；`DetailPage.vue` 分派
- [x] `meta/schemas/case.yaml`：`stage`（order 5）/ `history`（order 80）tab

**E4 列表标记 / 我的队列 / hold 释放**
- [x] 新增 `meta/services/row_markers_service.py`；`bo_api.query_bo` 注入 `_markers`
- [x] `meta/schemas/case.yaml`：`list.markers` + `list.queues`
- [x] `MetaResourcePage.vue`：队列切换；`ObjectRelationsSection.vue`：hold 释放

**验收**
- [x] `test_case_p1_ui.py` + `test_case_remediation_task.py` 全绿
- [x] `test_case_ui_contracts.py` / `test_case_service_grc.py` / yaml+ui 回归无退化
- [x] 前端单测 + `npm run build` 通过
- [ ] 征得用户授权后再提交（不自动提交）

### K10f — P2

- [ ] 相似案例推荐
- [ ] 批量动作
- [ ] `case_types` 保存前 lint 预览
- [ ] SLA 看板

---

## 依赖顺序

```
K1 → K2 → K3 → K4 → K5 → K6 → K7 → K8 → K9a → K9b → K9c → K9d
                └──── K5 可与 K4 并行开发，但合并顺序在后
K9d → K10a → K10b → K10c → K10d →（评审）→ K10e → K10f
```

## 完成定义（DoD）

- [ ] 五表 + 索引 + 类型/权限/菜单种子落地，迁移幂等；
- [ ] 类型 lint L1–L10、状态/阶段/动作迁移、数量守恒、审批、幂等执行全部有单测；
- [ ] T14 八条验收全过；
- [ ] 交付既有回归无退化；
- [ ] 无 `delivery_dispositions` 表、无三段式事件名；
- [ ] spec 状态更新，提交分类清晰。
