# 新增数据库后端插件清单（Backend Plugin Checklist）

> 依据: `docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md` WP10.3
> 配套契约: `meta/core/backend_contracts.py`、`meta/core/backend_manifests.py`
> 示例实现（仅测试）: `meta/tests/fake_backend_plugin.py`、`meta/tests/fake_test_provider.py`
> 契约测试: `meta/tests/service/sql/test_backend_plugin_contract.py`

本清单说明「新增一个数据库后端」需要提供什么，目标是把新增成本收敛为
**profile + provider 实现 + manifest 登记**，无需修改 `meta/core` 生产分派逻辑。
fake 后端是只用于测试的完整参考实现，导入时不得注册到生产注册表。

## 1. Profile 声明（`BackendProfile`）

在 `meta/core/backend_profiles/<name>.py` 构造 `Profile` 并注册（测试插件仅可在
fixture / 测试入口显式注册，且使用 `allow_override=True`）。

必需字段:

| 字段 | 说明 |
|---|---|
| `name` | 小写后端名（与 `dialects` 对应，禁止重复注册） |
| `status` | `supported` / `experimental` / `retired` |
| `runtime_env` | 运行时后端选择 env（不得与 `test_backend_env` 同名） |
| `dsn_env` | 运行时 DSN env；无则 `None` |
| `sqlite_path_env` | 仅 SQLite 兼容文件后端使用；其他后端必须 `None` |
| `sqlite_path_env_aliases` | 文件后端路径别名，其他后端为 `()` |
| `env_defaults` | 强制注入的默认值映射（只读） |
| `capabilities` | `BackendCapabilities` 能力位（见 §4） |
| `test_backend_env` | 测试后端选择 env（统一 `TEST_DB_BACKEND`） |
| `test_dsn_env` | 测试 DSN env；不得与 `dsn_env` 同名 |
| `test_dsn_env_aliases` | 测试 DSN 别名元组 |
| `test_dsn_suffix` | 测试库名后缀（用于隔离/清理） |
| `test_schema_prefix` | 测试 schema 前缀（无 schema 隔离则 `None`） |
| `min_version` | `supported` 必填；experimental/retired 可为 `None` |
| `providers` | `kind -> 'module:factory'`（懒加载，禁止循环依赖） |
| `dialects` | 适配器 `dialect` 别名元组（用于断言/反查后端） |
| `env_constants` | 后端 env 常量只读映射 |
| `capability_notes` | 缺项/限制说明（不替代能力位） |
| `schema_snapshot_name` | 测试 DDL 快照文件名，无则 `None` |
| `test_forbidden_adapters` / `test_forbidden_drivers` | 测试期禁止回落的适配器/驱动 |

状态准入约束:

- `supported`: 必须 `isolation_mechanism == 'rls'`、满足
  `REQUIRED_SUPPORTED_CAPABILITIES` 全部能力位、声明 `min_version`、声明前 6 类必需
  provider。
- `retired`: 必须声明前 6 类必需 provider，不得冒充 `supported`。
- `experimental`: 必须在 `providers` 或 `capability_notes` 中显式声明
  `dialect_strategy` 与 `test`；禁止生产 `DB_BACKEND` 选中，测试可显式选用。
- 任何缺少 RLS 隔离能力的后端都不得标记 `supported`。

## 2. 六类 Provider 最小契约

`PROVIDER_KINDS` = `dialect_strategy` / `schema_ddl` / `migration` /
`isolation` / `ops` / `runtime` / `test`（前 6 类为 supported/retired 必需）。

### 2.1 `DialectStrategy`（`meta/core/backend_contracts.py`）

- 属性 `backend` 与 profile 名一致；
- `normalize_sql(sql, has_params=True)`：参数占位/方言归一；
- `translate_statement(sql, has_params=True)`：语句/DDL 翻译入口；
- `forbidden_patterns(scope='both')`：返回 `ForbiddenSqlPattern` 元组，
  scope 仅允许 `runtime`/`migration`/`both`；
- `type_mapping()`：字段类型映射；
- `introspect_columns(conn, table)`：返回 `ColumnInfo` 元组。

### 2.2 `SchemaDDLProvider`（`meta/core/schema_ddl/__init__.py`）

最小覆盖点: `type_mapping()`、`sql_type(field)`、`identity_clause(field)`；
按需覆盖列默认值/CHECK/视图/索引表达式/整库生成与迁移内省钩子。
`SchemaGenerator(profile=...)` 通过 profile 的 `schema_ddl` 引用懒加载。

### 2.3 `MigrationProvider`（`meta/core/migration_providers/__init__.py`）

- 基线: `baseline_paths()` / `baseline_migration_name()` /
  `baseline_schema_relpath()` / `baseline_rls_relpath()` / `apply_baseline(...)`；
- 记录表与锁: `migrations_table()`（必需 DDL）、`lock_config()`（默认
  `MigrationLockConfig(mode='table')`）；
- 兼容与版本: `compat_patterns()`、`legacy_max_version()`、
  `new_migration_min_version()`；
- 租户上下文: `tenant_guc_name()`（无 GUC 返回 `None`）；
- 迁移执行前支持 dry-run 计划（参考 fake 的 `build_dry_run_plan`）。

### 2.4 `IsolationProvider`（`meta/core/isolation_providers/__init__.py`）

- `mechanism()`：隔离机制名（无隔离为 `none`）；
- `bind_transaction_tenant(conn, tenant_id)`：事务内租户上下文绑定；
- `transaction_tenant_guc()`：事务级 GUC 名或 `None`；
- `required_rls()`：是否强制 RLS；
- `verify_context(conn)`：上下文校验。

### 2.5 `RuntimeProvider`（`meta/core/runtime_providers/__init__.py`）

- 元信息: `label` / `is_file_based` / `supports_runtime_init` /
  `passes_db_path_to_services` / `mechanism()`；
- 路径与数据源: `default_db_path()` / `resolve_db_path()` /
  `data_source_argument(ctx)` / `create_data_source(ctx)`；
- 启动钩子: `prepare_database` / `startup_preflight` /
  `server_startup_checks` / `configure_audit_store` / `post_startup`；
- 健康监控: `create_health_monitor(ctx)` 返回带 `collect_snapshot()` 的监控对象；
- 连接串与收尾: `handles_connection_string(value)` / `finalize_data_source` /
  `shutdown`。

### 2.6 `OpsProvider`（`meta/core/ops_providers/__init__.py`）

- 展示: `label` / `is_file_based` / `backup_suffixes` /
  `can_recover_in_place` / `backup_source_label`；
- DSN: `resolve_dsn(role, dsn, env, allow_runtime_dsn)` / `mask_dsn(dsn)` /
  `default_mask_dsn(env)`（脱敏必须遮蔽口令）；
- 健康: `health_checks(...)` / `diagnose(db_path, env)`；
- 备份: `backup(...)` / `backup_to(output_path, ...)` / `verify_backup(path)`；
- 恢复: `restore_drill(...)` / `recover(...)`；
- 清单: `list_backups(backup_dir)` / `cleanup_old_backups(backup_dir, keep)`。

### 2.7 `BackendTestProvider`（`meta/tests/test_db_support.py` 协议）

命名约定模块 `meta/tests/<backend>_test_provider.py`（由
`test_db_support.get_provider` 懒加载）：

- `preflight()`：启动预检（DSN/驱动/版本/隔离清扫）；
- `make_ds(tmp_path, filename)`：用例级隔离数据源（`dialect` 必须归属该后端）；
- `make_seed(request)` / `clone_seed(source, tmp_path)`：会话/用例种子；
- `cleanup_all()` / `cleanup_case_state()`：资源回收与用例态重置；
- `prepare_test_backend(profile, args) -> int`：入口准备（返回非 0 阻断）；
- 应用绑定: `app_data_source(db_path)` / `app_scope_key()` / `active_data_source()`；
- 可选守卫钩子: `bind_session_seed` / `release_session_seed` /
  `wrap_platform_data_source` / `case_ds_used` /
  `platform_sqlite_redirect_enabled`。

## 3. Manifest 登记与测试入口

- 在 `meta/core/backend_manifests/<backend>.json` 登记 manifest（由生成器维护，
  字段集合固定，见 `meta/core/backend_manifests.py`）:
  `schema_version` / `backend` / `scope_mode` / `source_snapshot_date` /
  `ready_test_files` / `excluded_tests` / `excluded_scaffolds` /
  `excluded_patterns` / `compat_objects` / `dialect_diffs` / `ci_core_test_files`；
- `ready_test_files` 条目必须带 `path + reason + owner + removal_phase`；
- 非 SQLite 后端统一 `scope_mode=allowlist`：`scripts/test_entry.py --db=<backend>`
  仅接受白名单内 `--file` 目标，宽范围 selector（`--all/--unit/--profile/--shard`
  等）直接退出 2，禁止静默跳过造成假绿；
- 测试入口注册后 `--db` choices 自动包含新后端，无需修改 `scripts/test_entry.py`；
- CI 建议先跑 `scripts/gen_backend_manifests.py --check` 与
  `scripts/check_db_ssot.py --check`，再跑 `<backend>` 就绪套件。

## 4. 能力位与两级准入映射

| 能力位 | 含义 | supported 要求 |
|---|---|---|
| `isolation_mechanism` | `rls` / `row_filter_app_only` / `none` | 必须 `rls` |
| `rls_force` | 强制行级安全 | 必备 |
| `tenant_context_fail_closed` | 租户上下文缺失即拒绝 | 必备 |
| `transactions` | 事务 | 必备 |
| `savepoints` | 保存点 | 必备 |
| `platform_default_readonly` | 平台默认只读 | 可选 |
| `advisory_lock` | advisory lock | 可选 |
| `migration_ddl` | 迁移 DDL | 必备 |
| `backup_restore` | 备份恢复 | 必备 |
| `health_check` | 健康检查 | 必备 |
| `test_isolation` | `schema` / `temp_file` 等测试隔离形态 | 必填非空 |

两级准入:

1. **注册准入**（`validate_profile`）：字段/状态/能力位/provider 引用合法；实验后端
   缺 provider 必须在 `capability_notes` 显式说明，否则拒绝注册。
2. **运行准入**：
   - `resolve_runtime_backend` 拒绝 `experimental`，生产 `DB_BACKEND` 不可选中；
   - `resolve_test_backend` 可在测试入口显式选用 `experimental`；
   - `validate_profile` 拒绝无 RLS 后端标记 `supported`；
   - `supported` 后端上线前必须通过契约测试（最小 6+1 provider 可消费、负例、
     manifest 门禁与 `--db=<backend>` 只跑就绪文件的冒烟）。

## 5. 契约测试与自检清单

提交新后端前确认:

- [ ] 模块 import 不注册 profile（仅注册入口显式注册）；
- [ ] `validate_profile` 正例通过，缺失 provider/能力位/重复注册负例被拒绝；
- [ ] 7 类 provider 均可经 `resolve_provider` 懒加载并通过最小能力断言；
- [ ] `SchemaGenerator(profile=...)` 可生成含方言类型/身份子句的 DDL；
- [ ] 迁移 provider 基线/记录表/锁/兼容规则/租户 GUC 契约与 dry-run 计划成立；
- [ ] runtime 钩子与 health monitor、ops 健康/备份/校验/恢复演练可运行；
- [ ] test provider 实现 `make_ds`/`preflight`/`cleanup_*`/`prepare_test_backend`；
- [ ] manifest 已登记且 `--db=<backend>` 门禁只放行就绪文件；
- [ ] 契约测试参考 `meta/tests/service/sql/test_backend_plugin_contract.py`，
      无 emoji，失败信息使用 `[OK]` / `[WARNING]` / `[X]` 文本标记。
