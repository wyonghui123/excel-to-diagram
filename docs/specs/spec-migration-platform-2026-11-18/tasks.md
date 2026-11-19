# 任务清单：统一迁移能力（Schema / Config / Data）

> 关联：[spec.md](./spec.md) v3（FR-001 ~ FR-016 / NFR / IF / TR）
> 设计三原则：**单一事实源 · 元数据模型驱动 · 能力复用**
> 执行约定：测试唯一入口 `python d:\filework\test.py --file <path>`（禁 pytest）；多 Agent 在独立 worktree 执行；每完成一个任务立即勾选并写一行实施记录。

**图例**：`[ ]` 未开始 · `[~]` 进行中 · `[x]` 完成

---

## 0. 里程碑总览

| 里程碑 | 目标 | 出口标准 | 依赖 |
|---|---|---|---|
| **M0** | 前置环境与接线复核 | 开发库已迁 v286；`job_definitions`/`job_handlers` 接线方式确认 | T5.5 |
| **M1** | 内核 + Schema 轨 | `migration.run` 可跑通 `schema` 的 plan/apply/verify/rollback；结果契约含 `partial/by_object` | M0 |
| **M2** | Data 轨 | `simulate` + 4 种 `import_mode` + 按 run 回滚 + 元数据派生 profile + rename 映射 | M1 |
| **M3** | Config 轨 | scope/release/compare/apply/verify/rollback + `app_deployments` 唯一事实 | M1 |
| **M4** | 收敛 | 统一对账 + CLI + 平台只读跨租户（API 视需要） | M2、M3 |

**并行建议**：M2 与 M3 可并行（互不依赖），但都要等 M1 的协议与内核冻结。

---

## 1. M0 前置（不新增能力，只消除不确定性）

| ID | 任务 | 产出 / 改动 | 依赖 | 验收 | 验证 |
|---|---|---|---|---|---|
| M0-01 | [x] 开发库迁移到 v286 并生成快照基线 | `meta/architecture.db`、快照文件 | T5.5 | `tenant_id` 列与 `tenants` 表存在；漂移由 201 降至 21（14 类型 + 7 CHECK，均为既有项） | `python -m meta.tools.sync_schema --check`；迁移后直接查 DB 版本 |
| M0-02 | [x] 复核作业接线方式 | 只读调研记录 | — | 确认 `build_default_job_registry(data_source)` 的注入点、`JobContext` 字段、`JobResult` 契约 | 读 `meta/handlers/job_handlers.py` §32-47；`meta/core/job_executor_registry.py` |
| M0-03 | [x] 确认迁移编号与并行会话占用 | 编号结论（写在本文件） | — | 取 `meta/migrations/` 最大号 +1；两张表拆两个文件 | `Glob meta/migrations/v*.py` 取最大号 |

**M0 决策记录**

- 迁移编号：**`v292__app_deployments.py` / `v293__migration_profiles.py`**（现存最大号 `v291`，2026-11-18 复核无并行会话占用）。
- seed 落点：与 `migration_profiles` 同文件；`code='migration.run'`、`handler='migration.run'`、`status='inactive'`、`concurrency_group='migration'`、`timeout_seconds=3600`、`max_attempts=1`、`backoff_seconds=0`、`record_mode='all'`；**不建触发器**（仅人工触发）。
- 唯一索引首列一律 `tenant_id`（v286 约定）：`uq_app_deployments_version(tenant_id, app_id, version, package_sha256, env)`、`uq_migration_profiles(tenant_id, object_type, profile_name, version)`；两表同时加入 `meta/core/tenancy.py::TENANT_SCOPED_TABLES`。
- 两表**不写入** `meta/schemas/generated_schema.sql`（与 `job_definitions` 同策略：平台表靠启动迁移补齐，避免快照与迁移双写）。
- 作业接线（M0-02 结论）：注入点 `meta/handlers/job_handlers.py::build_default_job_registry(data_source, registry=None)`（L32-47）；`registry.register(name, func, supports_cancel=bool)`；执行体签名 `def _run(ctx) -> JobResult`；`JobContext{run_id, job_code, params, attempt, deadline_monotonic, cancel_event, store, worker_id}`（`job_executor_registry.py:31-59`）；`JobResult{success, data, error}`，`data` 即 `task_runs.result`（`job_dispatcher.py:217-221`）。
- 租户写入：`JobRunStore.create_run` 增可选 `tenant_id=None` 关键字（提供时才写该列，缺省保持库默认 1，现有测试零影响）；`job_api.job_run_now` 传 `current_tenant_id()`；`job_dispatcher._process_trigger` 传 `trigger.get('tenant_id')`（旧库缺列为 None）。
- 迁移级幂等：`task_runs.run_key` 仍由 dispatcher/API 生成；**apply/verify/rollback/simulate 的幂等由 `options.plan_hash` + 现算 plan 比对保证**（不一致 → `PLAN_STALE`）。`migration:{kind}:{target}:{plan_hash}` 形态仅在 M4 CLI 自建 run 时使用。

---

## 2. M1 内核 + Schema 轨

| ID | 任务 | 产出 / 改动 | 依赖 | 验收 |
|---|---|---|---|---|
| M1-01 | [x] `app_deployments` 迁移脚本 | `meta/migrations/v292__app_deployments.py` | M0-03 | 幂等 DDL；`uq_app_deployments_version(tenant_id,app_id,version,package_sha256,env)`；字段与 spec §9.3.5 一致 |
| M1-02 | [x] `migration_profiles` 迁移脚本 + seed `migration.run` | `meta/migrations/v293__migration_profiles.py` | M1-01 | 幂等建表 + `INSERT OR IGNORE` 一条 `job_definitions`（`status='inactive'`、`concurrency_group='migration'`） |
| M1-03 | [x] 协议与数据类 | `meta/core/migration/protocol.py` | — | `MigrationAdapter` 五方法；`MigrationPlan{kind,target,steps,plan_hash,artifacts}`；`StepResult`；`VerificationReport` |
| M1-04 | [x] 适配器注册表 | `meta/core/migration/registry.py` | M1-03 | `register(adapter)` / `get(kind)`；未注册 kind 报 `MODE_NOT_ALLOWED`；内核无 `if kind ==` 分支 |
| M1-05 | [x] 迁移内核 | `meta/core/migration/kernel.py` | M1-03/04 | 选适配器 → 校验 `plan_hash` → `tenant_scope` → 调 adapter → 写 `task_runs.result` → 发审计；不写业务规则 |
| M1-06 | [x] plan_hash 与 run_key | `meta/core/migration/kernel.py` | M1-03 | 规范化 steps（键排序、去时间戳）→ sha256；过期 hash → `PLAN_STALE`（run_key 口径见 M0 决策） |
| M1-07 | [x] SchemaAdapter | `meta/core/migration/schema_adapter.py` | M1-05 | plan=`sync_schema` diff（只读）；apply=`run_pending_migrations()`；verify=同一比对；rollback=`rollback_migration()` 且限最近一版 |
| M1-08 | [x] 执行器注册 | `meta/handlers/job_handlers.py` | M1-05 | `registry.register('migration.run', make_migration_executor(data_source), supports_cancel=True)`；handler 内无业务逻辑 |
| M1-09 | [x] 错误码词表 | `meta/core/migration/errors.py` | — | FR-012 全部词码（含 `UNMAPPED_TARGET`）+ 处置建议；CLI/前端不解析自由文本 |
| M1-10 | [x] 结果契约（FR-016） | `meta/core/migration/kernel.py` | M1-05 | `result.partial` + `result.by_object[]`；`task_runs.status` 枚举值不新增；result < 8KB |
| M1-11 | [x] 单测：内核 + Schema 轨 | `meta/tests/test_migration_kernel.py`、`test_migration_schema_adapter.py` | M1-01~10 | `tmp_path` 临时库覆盖：正常/失败/幂等/过期 hash/未注册 kind/租户写入 |
| M1-12 | [x] 集成：seed → run → 结果 | `meta/tests/test_migration_run_integration.py` | M1-11 | 创建 run → 执行 → `task_runs.result` 与 `schema_migrations` 一致 |

**M1 实施记录（2026-11-18）**

- 新增内核包 `meta/core/migration/`：`__init__.py`、`protocol.py`、`errors.py`、`registry.py`、`kernel.py`、`schema_adapter.py`。
- 新增迁移 `v292__app_deployments.py`（含 `verify`；唯一索引 `tenant_id` 首列）、`v293__migration_profiles.py`（建表 + 索引 + seed `migration.run` inactive）。
- `tenancy.TENANT_SCOPED_TABLES` 增补 `app_deployments` / `migration_profiles`。
- `job_handlers.build_default_job_registry` 注册 `migration.run`（`supports_cancel=True`）。
- `job_run_store.create_run` 增可选 `tenant_id`（列缺失时 fail-open）；`job_admin_api.job_run_now` / `job_dispatcher._process_trigger` 传租户。
- 测试：`test_migration_kernel.py` 11 passed；`test_migration_schema_adapter.py` 7 passed；`test_migration_run_integration.py` 2 passed；回归 `test_job_run_store.py`、`test_job_dispatcher.py`、`test_job_handlers.py`、`test_job_admin_api.py` 全绿。
- 偏差：M1-01 原验收写死 `(app_id,version,package_sha256,env)`，实施为 `tenant_id` 首列（v286 约定，避免跨租户撞唯一键）。
- M0-01 已完成（2026-11-19）：停后端 → 手工备份 → 跑 `migration_runner` → 复验 → detached 重启，详见文末「M0-01 实施记录」。内核仍按 NFR-005 在无 `tenant_id` 列时 fail-open。

**M1 验收命令**

```powershell
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_migration_kernel.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_migration_schema_adapter.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_migration_run_integration.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_job_run_store.py
python -m meta.tools.sync_schema --check
```

**M1 实现契约摘要（冻结）**

| 文件 | 必须存在的符号 | 关键约束 |
|---|---|---|
| `meta/core/migration/__init__.py` | 空包（无副作用导入） | 不 import 适配器，避免循环 |
| `meta/core/migration/protocol.py` | `MigrationStep{object,action,depends_on,reason,destructive,params}`、`MigrationPlan{kind,target,steps,plan_hash,artifacts,created_at}`、`StepResult{step,ok,affected,error_code,message}`、`VerificationReport{ok,checked,by_object,mismatches,partial}`、`MigrationAdapter` Protocol（`kind` + 五方法） | `simulate` 仅 data 轨实现，其余轨抛 `MODE_NOT_ALLOWED` |
| `meta/core/migration/errors.py` | `PLAN_STALE`…`UNMAPPED_TARGET` 常量、`REMEDIATION` 映射、`MigrationError(code,message)` | 词表与 FR-012 一一对应 |
| `meta/core/migration/registry.py` | `AdapterRegistry.register(adapter)/get(kind)/kinds()`、模块级 `adapter_registry` | `get` 未注册 → `MODE_NOT_ALLOWED` |
| `meta/core/migration/kernel.py` | `compute_plan_hash(plan)->str`、`MigrationKernel(data_source, store=None, registry=None)`、`run(ctx)->JobResult`、`make_migration_executor(data_source)` | 内核无 `if kind ==` 业务分支；`with tenant_scope(run.tenant_id)`；审计失败只告警 |
| `meta/core/migration/schema_adapter.py` | `SchemaAdapter(kind='schema')` | plan 只读；apply 仅 `run_pending_migrations()`；rollback 只允许最近一版 |
| `meta/handlers/job_handlers.py` | `build_default_job_registry` 末尾注册 `migration.run` | `supports_cancel=True`；handler 内不写业务逻辑 |
| `meta/core/job_run_store.py` | `create_run(..., tenant_id=None)` | 仅当入参非 None 时写 `tenant_id` 列 |
| `meta/api/job_admin_api.py` | `job_run_now` 传 `tenant_id=current_tenant_id()` | — |
| `meta/core/job_dispatcher.py` | `_process_trigger` 传 `tenant_id=trigger.get('tenant_id')` | 旧库缺列时为 None，不改变默认行为 |

结果契约（M1-10）：`{ok, partial, kind, mode, target, plan_hash, by_object:[{object,total,ok,failed,skipped}], error_code?, detail?}`；`failed=0 → partial=false`；序列化 >8KB 时裁剪 `detail` 并置 `truncated=true`；**不新增 `task_runs.status` 枚举值**。

Schema 轨映射（M1-07）：plan = `build_expected_schema(get_all_meta_objects())` + `load_db_schema(ds)` + `compare_schema()`；verify = 同一比对 + `MigrationRunner.list_applied()` 一致性；apply = `MigrationRunner(data_source).run_pending_migrations()`；rollback = `list_applied()[-1]` + `rollback_migration(name)`。

---

## 3. M2 Data 轨

| ID | 任务 | 产出 / 改动 | 依赖 | 验收 |
|---|---|---|---|---|
| M2-01 | [x] 特征测试锁定现有导入行为（抽取前置） | `meta/tests/test_import_behavior_lock.py` | M1 | 覆盖 `import_from_excel` / `import_cascade` 的成功、坏行、级联顺序、staging 状态流转 |
| M2-02 | [x] 抽取 `import_rows` 内核（TR-005） | `meta/services/import_export_service.py` | M2-01 | `import_from_excel` 变薄壳；`import_cascade` 复用同一内核；行为特征测试全绿 |
| M2-03 | [x] DataAdapter：plan / simulate | `meta/core/migration/data_adapter.py` | M2-02 | plan 解析文件写 `pending`（幂等键 `batch_no+object_type+row_no`）；simulate 只置 `valid/invalid`，不写业务表，可重复跑 |
| M2-04 | [x] DataAdapter：apply（4 种模式） | 同上 | M2-03 | `create` 已存在报错；`update_only` 不存在报错；`upsert` 默认；`delete` 必须显式清单 + 独立权限，否则 `MODE_NOT_ALLOWED` |
| M2-05 | [x] DataAdapter：verify / rollback | 同上 | M2-04 | verify 输出对象级 `total/ok/failed/skipped` + 孤儿 FK；rollback 仅反删本 run insert 行，update 行输出补偿清单（TBD-4） |
| M2-06 | [x] staging TTL 清理排除错误批次（TBD-5） | `meta/services/import_staging_service.py` | — | 清理 SQL 排除含 `invalid/error` 行的批次；新增单测证明错误批次在 TTL 后仍存在 |
| M2-07 | [x] profile 读取与元数据派生（FR-013） | `meta/core/migration/profile.py` | M1-03 | 目标结构/映射候选/必填/唯一/枚举/外键/依赖全部来自元模型；`derived` 现算并与元模型比对，不一致 plan 失败 |
| M2-08 | [x] 依赖写入 `plan.steps`（FR-014） | `meta/core/migration/profile.py` | M2-07 | 复用 `_get_cascade_object_types/_sort_by_hierarchy`；steps 含 `depends_on/reason`；`plan_hash` 覆盖 steps；缺依赖 → `DEPENDENCY_MISSING` |
| M2-09 | [x] 重命名显式映射（FR-015） | `meta/core/migration/profile.py` | M2-07 | `bindings[].rename_from` 生效生成 update；未声明 → `UNMAPPED_TARGET` 告警 + 排除；`destructive:true` 只能来自 `delete_manifest` |
| M2-10 | [x] 工件落盘（FR-009） | `meta/core/migration/artifacts.py` | M1-05 | `.runtime/migration/<tenant_id>/<run_key>/`；`result` 仅存指针；30 天保留；单 result < 8KB |
| M2-11 | [x] 单测：Data 轨全链路 | `meta/tests/test_migration_data_adapter.py`、`test_migration_profile_derive.py` | M2-03~10 | simulate 不写表；幂等；4 模式；派生规则；rename；TTL 豁免 |

**M2 实现契约摘要（冻结 2026-11-18）**

| 文件 | 必须存在的符号 | 关键约束 |
|---|---|---|
| `meta/services/import_export_service.py` | `IMPORT_MODES=('create','upsert','update_only','delete')`、`import_rows(object_type, rows, import_mode='upsert', context=None, progress_callback=None, allow_delete=False) -> dict` | rows 项为 `{row_no, data}` 或裸 dict；返回 `{object_type,total,success,failed,skipped,created,updated,deleted,rows,errors,successes,skipped_items}`；`delete` 必须 `allow_delete=True` 否则 `PermissionError('MODE_NOT_ALLOWED')`；底层只调 `_upsert_record/_update_record/_delete_record/manage_service.create` |
| 同上 | `import_from_excel` 薄壳 | 保留原有解析/映射/`_convert_value`，写库改为 `import_rows(..., 'create')` 并映射回 `BatchOperationResult`；`import_cascade/_import_sheet` 不改写（已复用同一底层原语，偏差见记录） |
| `meta/services/import_staging_service.py` | `purge_expired(ttl_days=TTL_DAYS, now=None) -> int`、`has_batch(batch_no) -> bool` | 清理 SQL 必须排除含 `status='invalid'` 或 `error_code IS NOT NULL` 行的批次；`has_batch` 供 plan 幂等 |
| `meta/core/migration/data_adapter.py` | `DataAdapter(kind='data')`，ctor `(data_source, import_service=None, staging_service=None, artifact_store=None)` | plan 只写 staging `pending`（batch_no 确定性、`has_batch` 幂等）；simulate 只置 `valid/invalid`；apply 按 steps 顺序调 `import_rows`；delete 需 `options.delete_manifest` 显式清单；rollback 只删本 run 新增记录 |
| `meta/core/migration/profile.py` | `derive_profile(object_types)`、`load_profile(ds, object_type, profile_name=None)`、`build_steps(ds, object_types)`、`apply_rename(bindings, headers)` | 全部字段/必填/唯一/枚举/外键/依赖来自 `registry` 元模型；stored `derived` 与现算不一致 → `TARGET_DRIFT`；未声明 `rename_from` → `UNMAPPED_TARGET` 并排除；`destructive=True` 只来自 `delete_manifest` |
| `meta/core/migration/artifacts.py` | `ArtifactStore(root=None)`、`write(tenant_id, run_key, name, payload)->dict{name,path,sha256,size}`、`read(...)`、`cleanup(days=30)->int` | 根目录 `.runtime/migration/<tenant_id>/<run_key>/`；组件必须做路径穿越消毒；`result` 仅存指针；保留 30 天 |

Data 轨 batch 口径：`batch_no = 'STG-' + sha256(target + profile + 文件指纹)[:10] + '-' + object_type`；`uq_import_staging_row(batch_no,row_no)` 决定**一个 batch 只放一个对象的行**。rollback 依据 `artifacts` 中的 `created_ids.json`（按对象 → 记录 id 列表），缺失 → `ROLLBACK_UNAVAILABLE`；update 行只产出补偿清单，不做自动回滚（TBD-4）。

**M2 偏差记录**

- `import_cascade/_import_sheet`（约 700 行 Excel 预处理）不在 M2 改写；其写库路径已统一走 `_upsert_record/_update_record/_delete_record`，`import_rows` 与 `import_from_excel` 共用同一组原语，满足「单一写入口径」的最小实现。
- staging 幂等键沿用既有唯一索引 `(batch_no,row_no)`，因此 batch_no 按对象分桶（契约见上）。

**M2 实施记录（2026-11-18）**

- 新增 `meta/services/import_export_service.py::import_rows`（四模式 + 行级结果）与 `IMPORT_MODES`；`import_from_excel` 薄壳化（解析保留，写库走 `import_rows('create')`）。
- 新增 `meta/services/import_staging_service.py::has_batch` / `purge_expired`（错误批次永久保留）。
- 新增 `meta/core/migration/artifacts.py`（`ArtifactStore`）、`profile.py`（`derive_profile/load_profile/build_steps/apply_rename`）、`data_adapter.py`（`kind='data'` 五方法）；`build_default_registry` 注册 schema + data。
- 测试：`test_import_behavior_lock.py` 12 passed；`test_migration_data_adapter.py` 13 passed；`test_migration_profile_derive.py` 12 passed；回归 `test_migration_kernel.py` 11、`test_migration_schema_adapter.py` 7、`test_import_force_override_v2_1.py` 22 全绿。
- 偏差：`migration_profiles` 实际 DDL 无 `derived/options/status` 列，漂移比对用 `target_structure/dependencies`（值为 `"derived"` 视作现算）；内核 apply/verify 不传 options，故 plan 将 `import_mode/delete_manifest/allow_delete/profile` 固化进 `step.params.options` 并纳入 `plan_hash`；delete 模式 verify 跳过 `target_record_id` 漂移判定；唯一性仅做批内校验（跨批冲突由 apply 的 create 报错体现）。
- 环境备注：`test_import_export_api.py`（152 例）首次触发 `STALL-GUARD`（601s 无新 report）被终止；调高 `TEST_STALL_TIMEOUT` 后复跑结果为 **147 passed / 5 skipped / 0 failed**（耗时 50 分钟，属慢测试非失败）。

**M2 验收命令**

```powershell
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_import_behavior_lock.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_migration_data_adapter.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_migration_profile_derive.py
```

---

## 4. M3 Config 轨

| ID | 任务 | 产出 / 改动 | 依赖 | 验收 |
|---|---|---|---|---|
| M3-01 | [x] ConfigAdapter：plan / preflight | `meta/core/migration/config_adapter.py` | M1 | `load_manifest` + 平台版本 + BO 依赖校验；读 `app_deployments` 算目标 diff；只读 |
| M3-02 | [x] compare 与 `COMPARE_REQUIRED` | 同上 | M3-01 | compare 报告落工件；无 compare 的 apply 被拒绝 |
| M3-03 | [x] apply：scope + release + 原子 | 同上 | M3-02 | 按 steps 顺序 `install_app`；同一 `release_id` 写 `app_deployments`；任一失败不写 `applied` 行（FR-016 禁止 partial） |
| M3-04 | [x] verify | 同上 | M3-03 | scope 内 app 版本/对象存在性对账；漂移 → `TARGET_DRIFT` |
| M3-05 | [x] rollback | 同上 | M3-03 | 按 `previous_version + rollback_ref` 逆序重装；写 `rolled_back` 行 + 审计 |
| M3-06 | [x] 单测：Config 轨 | `meta/tests/test_migration_config_adapter.py` | M3-01~05 | 临时 apps 根目录 + 临时库；重复 apply no-op；半安装回滚；依赖失败拒绝 |

**M3 验收命令**

```powershell
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_migration_config_adapter.py
```

**M3 实施记录（2026-11-18）**

- 新增 `meta/core/migration/config_adapter.py`（`kind='config'`，ctor 可注入 `installer`）；`build_default_registry` 已注册 schema/data/config 三轨。
- plan 只读（不解包、不写盘、不写 `app_deployments`）；compare 写 `compare.json` 工件；apply 缺 compare → `COMPARE_REQUIRED`，`ok=False` 且未 `allow_drift` → `TARGET_DRIFT`。
- `app_deployments` 写入口径：同一 apply 共用 `release_id='REL-'+sha256(plan_hash|env)[:12]`；`status` applied/partial/rolled_back；`rollback_ref` 取 `install_app` 的 `backup_path`，无备份回退旧版本号；`plan_hash/applied_at/tenant_id` 落库，`INSERT OR REPLACE` 幂等。
- 测试：`test_migration_config_adapter.py` 7 passed；回归 `test_app_installer.py` 17、`test_migration_kernel.py` 11 全绿。
- 偏差：rollback 原地更新 applied 行（保留 `release_id`，`rollback_ref` 改为当前版本）而非新增行，避免唯一索引冲突；app 级依赖直接解析包内 `app.yaml`（`app_loader` 未暴露该字段）；事实表探测基于 `sqlite_master`（本项目仅 SQLite）。

---

## 5. M4 收敛

| ID | 任务 | 产出 / 改动 | 依赖 | 验收 |
|---|---|---|---|---|
| M4-01 | [x] 统一 `VerificationReport`（FR-011） | `meta/core/migration/protocol.py`、三适配器 | M2、M3 | `ok/checked/by_object/mismatches` 三轨同构；mismatch 使 run 失败（可配 warning） |
| M4-02 | [x] CLI | `meta/tools/migration.py` | M1 | `python -m meta.tools.migration <kind> <mode> --target ...`；退出码 0/1/2；输出 plan/结果摘要 |
| M4-03 | [x] HTTP API 契约（可选，未实施） | 仅文档/接口草案 | M4-02 | 若启用：只做创建 run + `task_runs` 只读投影，无迁移逻辑 |
| M4-04 | [x] 平台租户只读跨租户（TBD-7） | `meta/core/migration/kernel.py`、权限点 | T4.1 | 平台租户可 plan/verify 全部租户；apply 必须带目标 `tenant_id` + 审计；跨租户写未开 |
| M4-05 | [x] E2E（可选，未实施） | `tests/e2e/...` | M4-02 | CLI 三轨各一次；失败路径有明确错误码 |

**M4 实施记录（2026-11-18）**

- `protocol.py`：`VerificationReport.to_dict` 统一输出 `ok/checked/by_object/mismatches/partial`，新增 `normalize_by_object`。
- `kernel.py`：`options.mismatch_policy`（默认 `fail`，`warn` 时 `success=True` + `data['warning']='MISMATCHES_FOUND'`）；平台租户(0) 只读跨租户 plan/simulate/verify；apply/rollback 必须显式 `options.tenant_id`；审计 `extra_data` 含 `tenant_id/actor_tenant_id/target_tenant_id`。
- 新增 `meta/tools/migration.py`：`python -m meta.tools.migration <kind> <mode> --target ...`，退出码 0/1/2，内部走 `JobRunStore.create_run` + `make_migration_executor`，不复制迁移逻辑。
- 测试：`test_migration_cli.py` 4 passed；`test_migration_platform_scope.py` 4 passed；回归 kernel 11 / run_integration 2 / schema 7 / config 7 / data 13 全绿。
- 可选任务说明：M4-03 HTTP API 仅文档/草案、M4-05 E2E 未实施；现有 `job_admin_api` 的 run 触发与 `task_runs` 只读投影已覆盖「创建 run + 观测」需求，CLI 已提供可脚本化入口。
- 偏差：CLI 自建 run 的 `run_key` 终态冲突时追加随机后缀以支持重跑；`AuditLogger` 在内存库上告警属噪声，不影响断言。

**二次检查补充（2026-11-19）**

- **compare 打通**：`kernel.SUPPORTED_MODES` 与 CLI 增加 `compare`（config 专用；适配器无 `compare()` → `MODE_NOT_ALLOWED`）。compare 工件按 plan_hash 确定性命名，apply 可在另一次 run 中读取，解决「config 无法生成 compare 报告」的可用性缺口。
- **FR-011 补强**：Data `verify` 增加 `target_rows`（目标表行数）与 `orphans`（按元数据外键统计孤儿行），孤儿外键计入 mismatches（上限 50 条）。
- **FR-010 补强**：Data apply 逐 step 检查 + `import_rows` 逐行 `progress_callback` 检查；Config apply/rollback 按 app 粒度检查。Schema 仍仅在 apply 前检查（`MigrationRunner` 内部逐条执行）。
- **回归**：kernel 13（新增 2 条 compare 用例）、data 13、config 8、CLI 4、maintenance 1、platform 4 全绿；`test_import_export_api.py` 147 P / 5 S。
- **已实施（2026-11-19）**：FR-008 独立权限点 `migration:plan|apply|rollback|delete`（v299 播种到 `permissions`，不预授予任何权限集）；`job_run_now` 按 `mode` 与 `import_mode=delete` 动态校验，403 返回 `required_permission`；`job_admin` 仅对 plan/apply 兼容，rollback/delete 不继承；kernel 增 `event=started` 审计；`migration.run` 参数枚举补 `compare`；CLI 明确为本地运维通道（不额外鉴权，但走同一审计）。
- **已知限制**：config apply 失败已自动复原（见续补）；Schema 取消仅在 apply 前检查。
- **M0-01**：已完成，见下节「M0-01 实施记录」。

**续补（2026-11-19）**

- Spec 对齐实现：`app_deployments` / `migration_profiles` 唯一索引首列改为 `tenant_id`，`app_deployments.status` 注释改为 `applied/partial/rolled_back`，FR-006 幂等口径改为「dispatcher 建 run + `options.plan_hash` 现算比对」。
- Config apply 失败自动复原：删除半安装目录；有本次新增备份则移回旧版本（`_restore_after_failure`），新增用例 `test_failed_install_restores_backup_and_removes_partial`（config 8 passed）。
- TTL 运维入口：`python -m meta.tools.migration maintenance [--staging-ttl 7] [--artifact-days 30]`，调用 `purge_expired` + `ArtifactStore.cleanup`（错误批次永久保留），新增 `test_migration_maintenance.py` 1 passed。
- 工程卫生：删除测试残留 `MagicMock/` 目录（mock 路径未打桩产生）。
- 回归：kernel 13、data 13、config 8、CLI 4、maintenance 1、platform 4 全绿。

**M0-01 实施记录（2026-11-19）**

- 执行顺序：`doctor` 确认无活跃会话 → `service_manager.py stop`（杀掉 stale backend PID 31608）→ 手工备份 `meta/backups/architecture.db.backup-20261119-051512.bak`（196,943,872 字节）→ `python -m meta.core.migration_runner`。
- 迁移结果：`schema_migrations` 270 条、max id 296；`v292__app_deployments`、`v293__migration_profiles`、`v286__tenant_foundation` 均为 SUCCESS。
- 复验：`tenants` 2 行（0=platform / 1=self）；`task_runs.tenant_id` 存在；`app_deployments` / `migration_profiles` 表与 `tenant_id` 列齐备；`job_definitions.code='migration.run'`（inactive / handler=migration.run / concurrency_group=migration）。
- 剩余 pending 28 个：22 个历史脚本无 `migrate()` 或签名不符（跳过不记录）、1 个 `create_org_functions.py` prereq MISSING（runner 按 SKIPPED 不阻断）、6 个历史 FAILED（`2026_06_28_bug_v031_sm_domain_id_trigger.sql`、`fix_and_migrate.py` 文件缺失、`v227__purchase_return_object.py`、`v231__work_order_mts.py`、`v259__vendor_invoice_adjustment.py`、`v264__vendor_invoice_charge_line_seed.py`）；失败原因均为既有 CHECK 约束值域或表已存在，v227/v259/v264 已回滚无残留。
- **v286 两处修复**（本次执行暴露）：① 表级约束 `UNIQUE(a, b)`（`UNIQUE` 与 `(` 之间无空格）被误判为列级 UNIQUE，重建表残留裸括号导致 `near "(" syntax error`（首个卡点 `data_permissions`）——`_first_token` 截断到 `(`，并把表级 UNIQUE 列清单收集为复合唯一索引；② `_has_duplicates` 用 `GROUP BY` 查重会把 `(NULL, NULL)` 误判为重复（SQLite 唯一索引视 NULL 互不相等，卡点 `sales_order_lines.uidx_sales_order_line_component`）——查重前剔除含 NULL 行。
- 漂移：迁移前备份 201 处（179 列缺失 + 14 类型 + 8 CHECK）→ 迁移后 21 处（0 列缺失 + 14 类型 + 7 CHECK），剩余项与 tenant spec T5.5 记录的既有 type/CHECK 漂移一致（vendor_invoice* 的 `NUMERIC(18,x)` vs REAL、projects/purchase_orders/change_requests/vendor_invoices 的 CHECK 值域），未在本轮范围内动 DDL。
- 服务：`launch_detached.ps1` 脱离 toolhost job 重启（直接 `restart` 的进程会被 job 回收），`doctor` = HEALTHY，`/health` 200、前端 3006 = 200。
- 测试：`test_tenant_migration.py` 11 passed。

**FR-008 实施记录（2026-11-19）**

- 设计取舍：权限按"动作"切 4 码（`migration:plan|apply|rollback|delete`），不按 kind 拆 12 码；`plan/compare/simulate/verify` 归 `migration:plan`。依据 Salesforce / Argo CD 的 action 级 RBAC。
- 默认授予：v299 只播种 `permissions`，不写 `permission_set_permissions`（`granted sets = 0`）；管理员 `'*'` 天然放行；`job_admin` 仅兼容 plan/apply，rollback/delete 不继承。
- 注入点：`job_run_now` 在参数校验通过后按 `params.mode` 与 `options.import_mode=delete` 计算所需权限码，未授权返回 403 + `details.required_permission`；其余作业仍由 `job_admin` 装饰器覆盖。
- 审计：kernel 在 `_execute` 前写 `{'event': 'started', kind, mode, target, plan_hash}`，与终态事件构成 run_id 时间线。
- 顺带修复：`migration.run` 的 `params_schema.mode` 缺 `compare`（HTTP 无法调 compare），v293 源定义与已落库定义同步补齐。
- 执行：停后端（陈旧会话 PID 10644 已死，`--force` 放行）→ `migration_runner` → v299 SUCCESS（4 条权限码）→ `launch_detached.ps1 start backend`，`/health` 200。
- 测试：`test_migration_permissions.py` 6 passed；`test_job_admin_api.py` 20 passed；`test_migration_kernel.py` 13 passed。
- 遗留：`platform.*` 跨租户仍未落成独立权限码，当前由 kernel 租户裁决（TBD-7）覆盖，spec 已注明。

---

## 6. 完成定义（DoD）

- [x] `spec.md` 中 FR-001 ~ FR-016 全部有对应实现或明确的里程碑归属。
- [x] 三轨均满足：`task_runs` 唯一作业事实、无第二个批次表。
- [x] 迁移模块无业务对象白名单（`grep` 不到对象名硬编码分支）。
- [x] `task_runs.status` 枚举未新增值（FR-016）。
- [x] 所有新增测试经 `test.py --file` 通过；`--all` 后如出现并发假失败，用 `--failed` 串行复核。
- [x] 工件目录、审计、权限点按租户隔离可验证。

## 7. 不做什么（复用边界）

| 不新建 | 复用 |
|---|---|
| 调度器 / 重试 | `job_dispatcher / job_run_store / JobContext` |
| 迁移批次表 | `task_runs` |
| staging 表 | `import_staging_rows` |
| ETL / 映射引擎 | `ImportExportService.import_rows` + 元模型 |
| DDL 执行器 | `MigrationRunner` |
| 配置安装器 | `app_installer.install_app` |
| 对象白名单 | `registry` + `migration_profiles` |
| 租户表分类 | `tenancy.py` |
| 审批工作流 | 权限 + 显式清单 + 审计（TBD-8） |

## 8. 风险与验证

| 风险 | 缓解 | 验证方式 |
|---|---|---|
| 开发库未迁 v286 | M0-01 先完成；未迁移时 fail-open + 告警 | 查 DB 版本 + 日志 |
| `import_rows` 抽取引入回归 | M2-01 特征测试先行 | 特征测试全绿后再改 |
| 元模型变更导致 profile 漂移 | plan 现算 derived 并比对 | `test_migration_profile_derive.py` |
| 配置半安装 | `install_app` 既有 `apps/_backup/` + 失败不写 `applied` | 失败用例断言目录/登记 |
| 并行会话占用迁移编号 | 取最大号 +1、拆文件、合入前复核 | `Glob meta/migrations/v*.py` |
| 错误批次被 TTL 误删 | 清理 SQL 排除错误批次 | TTL 单元测试 |
