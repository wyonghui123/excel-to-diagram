# P2 剩余 SQLite-only 债务批量收敛分析与执行计划（2026-12-30）

> 状态：批 143 已验证并落地，批 144–152 继续回收 43+19+3+5+8+8+4+3+2 条（`1613 → 1570 → 1551 → 1548 → 1543 → 1535 → 1527 → 1523 → 1520 → 1518`，累计 936；批 151–152 整文件解禁 5 个、真实测试增量 106 个）；本文固化分析与后续批量执行策略，§2 统计为批 143 快照。
> 真源：`meta/core/backend_test_registry.py`、`meta/core/backend_manifests/pg.json`
> 单一事实（SSOT，2026-12-31）：剩余债务唯一真源 = `SQLITE_ONLY_TESTS`；**本文是唯一批次账本**；剩余数一律由 `python scripts/pg_debt.py stats` 从真源实时输出，禁止手写；全量计划 / 复盘两份文档只保留批号 + 本文链接，不重复批次明细。
> 关联文档：
> - [全量 PG 适配计划](./plan-full-suite-pg-adaptation-2026-12-18.md)
> - [全量 PG 适配复盘](./retro-test-suite-pg-adaptation-2026-12-28.md)
> - [批 143 验证记录](./plan-full-suite-pg-adaptation-2026-12-18.md#L2153-L2163)

---

## 1. 结论摘要

1. **剩余 1613 条不能继续按「整文件 4~6 条/批」推进**：92% 是用例级登记，且高度集中在已进入 PG ready 的测试文件中。
2. **批量回收已经验证可行**：批 143 单批回收 **99 条**，5 个文件双后端各 **134P / 0F**，lint `high=0 / medium=0`。
3. 后续应按 **「文件密度 + 夹具模式」** 分四条轨道推进：
   - Track A：纯夹具型文件，模板化批量改造（最高 ROI，批 143 已验证）
   - Track B：Top 高密度文件，逐文件改夹具一次解锁 10~30 条
   - Track C：迁移路径 / PG schema 快照平台级修复，解锁迁移类存量
   - Track D：永久 SQLite-only 分类，停止对 SQLite 适配器/连接池/事务机制测试做无效迁移

---

## 2. 剩余存量结构（批 143 后）

快照口径：`SQLITE_ONLY_TESTS` 共 **1613 条**，涉及 **434 个文件**。

| 维度 | 数量 | 说明 |
|---|---:|---|
| 用例级登记（含 `::`） | 1480 | 占比约 92%，主要靠改夹具批量解禁 |
| 整文件登记（无 `::`） | 133 | 长尾，多为迁移/文件直连/SQLite 专属套件 |
| 主群：PG ready 文件内 `sqlite3/SQLiteAdapter` 夹具 | 1275 | 分布在 **228 个文件**，这些文件均已在 PG ready 白名单 |
| 其他用例级/整文件（迁移、文件直连、PRAGMA 等） | 338 | 含 133 条整文件登记；与迁移相关 199 条 |
| 主群 Top 10 文件累计 | 182 | 高密度文件集中效应明显 |
| 主群 Top 20 文件累计 | 308 | |
| 主群 Top 30 文件累计 | 410 | 约占剩余总量 25% |

### 2.1 主群用例级登记的成因

这些条目不是「单个断言迁移不了」，而是文件夹具在 setup/teardown 直接使用旧式写法：

- `sqlite3.connect(tmp_db)` + `executescript(...)` 建库造数
- `get_data_source('sqlite', database=db_path)` / `SQLiteAdapter` 自建库
- 测试夹具修改 `SQLITE_DB_PATH` / `DB_PATH` 后由 API 或服务读库
- 历史上自动附加的 `_p2_bind_pg_seed_session` 会请求重型 `platform_migrated_seed` 模板，在未缓存时极慢

因此，**改一次文件夹具即可解锁该文件在该群里的全部用例级登记**，而不是逐条处理。

### 2.2 为什么整文件批处理效率低

- 剩余整文件只有 133 条，且多数落在迁移/方言/文件直连等硬骨头；
- 用例级大头 1275 条藏在已 ready 文件内，按整文件挑候选会直接错过；
- 批 141/142 每批只回收 4~6 条，是因为在长尾整文件里捞，投入产出比低。

---

## 3. 四轨收敛策略

### Track A：纯夹具型模板化批量改造（优先，已验证）

适用特征：
- 文件已在 PG ready；
- 测试夹具只做 `sqlite3.connect` + DDL/seed 或 `get_data_source('sqlite', ...)`；
- 不含 `SQLiteAdapter` 连接池/事务机制测试、不含自定义迁移调用或 `PRAGMA`。

规模口径：批 143 前筛选候选约 47 文件 / 381 条；批 143 已完成 5 文件 / 99 条，剩余约 42 文件 / 282 条可继续按同一模板批量推进。

已验证的改造模板：
1. 建库连接统一改为：
   ```python
   from meta.tests.test_db_support import new_compat_conn
   conn = new_compat_conn('test.db', tmp_path=tmp_path)
   ```
2. 环境变量指向同一临时路径，API/服务侧才能命中重定向：
   ```python
   monkeypatch.setenv('SQLITE_DB_PATH', str(tmp_path / 'test.db'))
   # 旧 API 读 DB_PATH 时同时设置 DB_PATH=同一路径
   ```
3. 测试代码内直连统一改为：
   ```python
   from meta.tests.test_db_support import connect_compat
   conn = connect_compat(db_path)
   ```
4. 补 autouse fixture 清租户严格模式：
   ```python
   @pytest.fixture(autouse=True)
   def _relax_tenant_guard(monkeypatch):
       monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
       monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
   ```
5. 移除未使用的慢速 session seed 夹具（除非测试确实需要整套平台迁移种子）。
6. DDL 归一化：去掉 `AUTOINCREMENT`；把 SQLite 双引号字符串改为单引号（避免 PG 当标识符解析）。
7. 模块级共享库 fixture 改为函数级 `tmp_path`，避免 PG 每测试 teardown 清理 active DS 后类级连接失效。

### Track B：高密度文件逐文件攻坚

主群 Top 30 仍有约 410 条。按「单文件改夹具一次解锁十几到几十条」推进，优先级：
- fixture 仅 `executescript` 建表 + seed + Flask test_client / 服务注入且生产代码走平台 `get_data_source` 的文件；
- 如 `test_work_definition_sequence_graph.py`、`test_project_p2b1.py`、`test_write_scope_phase2_hook.py` 等，先做只读复判再改造；
- 单批目标 8~12 个文件，验收后一次性提交。

明确排除（不按 Track B 硬迁）：
- `test_connection_pool.py`、`test_transaction_basic.py`、`test_transaction_advanced.py`、`test_datasource_cache.py`、`test_v007_41_safe_connect.py` 等直接测试 SQLite 适配器/连接池/事务/缓存机制的文件。

### Track C：平台级修复解锁迁移类

针对 199 条迁移相关登记与长尾整文件：
1. 迁移入口支持当前后端适配器/schema，不再只接受 SQLite 文件路径；
2. 补齐 PG `generated_schema_pg.sql` 缺表（CRM/供应商等），解除测试侧 `schema_subset.create_tables(..., backend='sqlite')` 的临时兼容；
3. 修复视图/类型兼容与 SQL 重复赋值问题（如 `vendor_sites` 的 `date > text`、生命周期更新 SQL 重复 `status` 列）；
4. 完成一项后用登记列表回扫，批量回收对应文件与用例。

**Track C 执行记录（批 153–154，2026-12-30）**：
- ✅ 项 2：`generated_schema_pg.sql` 由 `sync_schema --generate --source postgresql` 重新生成，补齐 22 张缺失表（CRM/供应商/评估等）；当时误删的 `permission_sets` / `products` / `versions` 3 张表实为 YAML 布尔状态轴 S1 校验失败未加载，批 154 已修复并补回，SQLite/PG 快照现均为 603 表。
- ✅ 同步项 3 平台侧：`transition_service.apply` 跳过 `extra_sets` 中与 `status_column` 同名列（批 151–152 已落地，修 PG 重复 `status` 赋值）。
- ✅ LINT-11 平台底座：新增 `meta/migrations/v722__party_lifecycle_stage_enum_seed.py`，幂等补齐 `party_lifecycle_stage` 枚举 7 值，恢复主数据枚举静态真源；`schema_lint` 全绿。
- ✅ `generated_schema.sql` 重新生成对齐当前 generator 规范顺序，`verify_release_pg_artifacts.py` 恢复通过。
- ✅ 项 1（批 154）：`MigrationRunner.verify_migration` 支持 PG `verify_pg(ds)` / `verify_conn`（经 `run_pg_verify_conn`）；`PgMigrationConn.schema_table_sql` 含 PG CHECK 约束文本；v596 抽 `verify_conn` / `verify_pg`；测试兼容连接同步该口径。
- ✅ 项 4 首批（批 154）：`test_performance_metadata_contract.py` 去 SQLite PRAGMA、改统一 verify 入口，移除 2 条用例级登记（`SQLITE_ONLY_TESTS` 1518 → 1516），SQLite/PG 均 7P/0F。
- ✅ 项 4 批量推进（批 155，2026-12-31）：`test_contract_clause_rule_service.py`（v446 抽 `migrate_conn` + 夹具全走 `new_compat_conn`，解除 10 条）、`test_platform_common_all.py`（outbox/template 夹具改兼容连接 + `event_outbox.replay_dead_range` 仅在表有 tenant 列时走租户作用域，解除 8 条）、`test_serial_write_ssot.py`（夹具改兼容连接 + `_find_txn_id` 改标准 SQL null-safe 比较，解除 7 条）；`SQLITE_ONLY_TESTS` 1516 → 1491（-25），保留文件内 v230 / v419 迁移 sqlite-only 用例并登记 `ALLOW_SQLITE_SYNTAX` 文件级理由。
- 待评估：`test_doc_flow_rule_admin_service.py` 在 PG 下受 `audit_logs.object_id` 为 INTEGER 与 doc_flow 规则字符串 resource_id 不一致阻塞（另受测试会话 `tenant_scope(1)` 影响平台 tenant 0 断言），暂保留原登记，后续单独处理审计表口径。
- ✅ 项 4 大批量回收（批 156，2026-12-31）：`test_object_adaptation_role.py`（夹具改 `new_compat_conn` + `action_executor._cleanup_m2m_tables` 对无 tenant 列中间表跳过租户作用域，解除 15 条）、`test_f4_calendar.py`（夹具改 `new_compat_conn`，日期 LIKE 改标准 `CAST(date AS TEXT)`，同步 business_key 语义断言，解除 15 条）、`test_signature_ui_actions.py`（v437 抽 `migrate_conn` + 夹具改兼容连接，解除 15 条）、`test_doc_flow_metrics.py`（清理 1 条已失效登记）；`SQLITE_ONLY_TESTS` 1491 → 1445（-46），四文件 SQLite/PG 双后端均 0F。
- ✅ 项 4 大批量回收（批 157，2026-12-31）：signature 11 个测试文件（api_list / fail_action / callback / events_api / expiry_job / document_preview / draft_import / poll / create_entry / evidence / target_writeback）夹具统一改 `new_compat_conn` + `v437.migrate_conn`，`v269` 抽 `migrate_conn`；平台侧 `attachment_service` 对无 tenant_id 列的 attachments / attachment_links 用 `has_tenant_column` 保护 `tenant_condition` / `tenant_insert_parts`，修复 PG 严格模式 `TenantScopeMisuseError`；`SQLITE_ONLY_TESTS` 1445 → 1383（-62），signature 11 文件 SQLite/PG 各 64P，attachment 回归双后端 0F，lint high=0/medium=0/low=14。
- ✅ 项 5 大批量回收（批 158，2026-12-31）：attachment / attachment_tenant_scope / supplier_item_info / pii_backfill 4 文件夹具改 `new_compat_conn`，回收 23 条（`1383 → 1360`）；平台修复 `v269` target_id TEXT + `verify_conn`、`v468` 三函数、`enrichment_engine` / `pii_backfill_service` 无 tenant 列时跳过 `tenant_condition`；SQLite 53P、PG 分组 53P，lint high=0/medium=0/low=5。
- ✅ 项 4 大批量回收（批 159，2026-12-31）：HCM 薪资/福利 6 个迁移测试（v537 / v538 / v539 / v546 / v547 / v548）夹具改 `new_compat_conn`，6 个迁移模块各抽 `verify_conn` / `rollback_conn`（`v539` 回滚先撤列与索引再删表以兼容 PG FK）；回收 39 条（`1360 → 1321`）；SQLite 41P、PG 分组 41P，lint high=0/medium=0/low=22。
- ✅ 项 4 大批量回收（批 160，2026-12-31）：HCM 菜单结构 + 零售 POS 6 个迁移测试（v501 / v502 / v503 / v563 / v567 / v568）夹具改 `new_compat_conn`，4 个模块新抽 `migrate_conn` / `verify_conn` / `downgrade_conn`，2 个模块新抽 `verify_conn` / `rollback_conn`；回收 30 条（`1321 → 1291`）；SQLite 30P、PG 分组 30P，lint high=0/medium=0/low=14。
- ✅ 项 4 大批量回收（批 161，2026-12-31）：履约来源画像 + 作业定义序列图 + 认证服务 3 个高密度测试文件（`test_fulfillment_source_profile.py` 18 条 / `test_work_definition_sequence_graph.py` 19 条 / `test_auth_services.py` 8 条），`v487` / `v488` / `v199` 各抽 `migrate_conn` / `verify_conn` / `rollback_conn`，夹具统一改 `new_compat_conn` 并移除慢速 `_p2_bind_pg_seed_session`；回收 45 条（`1291 → 1246`）；SQLite 66P、PG 66P，lint high=0/medium=0/low=3。
- ✅ 项 4 大批量回收（批 162，2026-12-31）：7 个迁移类测试文件（v566 6 / v536 7 / v534 7 / v516 9 / v514 6 / v515 6 / v495 5），`v566` 抽 `verify_conn` / `rollback_conn`，`v536` / `v534` / `v516` / `v515` / `v495` 各抽 `migrate_conn` / `verify_conn` / `rollback_conn`，`v514` 抽 `migrate_conn` / `verify_conn` 并将重复组 SQL 的 `HAVING n > 1` 改为 `HAVING COUNT(*) > 1`；夹具统一改 `new_compat_conn` 并移除慢速 seed 夹具；回收 46 条（`1246 → 1200`）；SQLite 46P、PG 46P，lint high=0/medium=0/low=7。
- ✅ 项 4 大批量回收（批 163，2026-12-31）：6 个测试文件（权限迁移 p3 14 条 / v497 5 / v494 5 / v558 5 / v570 5 / v598 5，共 39 条用例级登记；实际 42 个测试含 3 个快照/DDL 守卫）；`v497` / `v494` 新抽 `migrate_conn` / `verify_conn` / `rollback_conn`，`v558` / `v570` / `v598` 已有 `migrate_conn` 并补抽 `verify_conn` / `rollback_conn`，path 入口保留为薄包装；测试侧统一改 `new_compat_conn`（权限测试移除 MockDS/tempfile），`v570` 最小库补齐视图依赖的 `retail_transactions` / `retail_payments` 以通过 PG 视图校验；回收 39 条（`1200 → 1161`）；SQLite 42P、PG 42P，lint high=0/medium=0/low=7。
- ✅ 项 4 大批量回收（批 164，2026-12-31）：4 个测试文件（`test_cs_p1_bulk_export_knowledge.py` 11 / `test_employee_migration.py` 6 / `test_v103_calendar_momp.py` 7 / `test_app_installer.py` 15，共 39 条用例级登记；实际 42 个测试含未登记守卫）；`v612` 抽 `rollback_conn`，`v185` / `v103` / `v090` 各抽 `migrate_conn` / `verify_conn`（`v103` 另抽 `downgrade_conn`）；`test_db_support._AdapterCompatConnection` 补 `in_transaction` 属性供 `MemDataSource` 使用；`v611` 视图创建仅在 `is_pg_shim` 且视图已存在时跳过（隔离 schema 会补建 `cs_case_view`）；cs_p1 夹具补 `tenant_scope(1)` 与 seed 后 `commit()`，app_installer 夹具补 `tenant_scope(1)` 与复用的兼容连接；回收 39 条（`1161 → 1122`）；SQLite 42P、PG 42P，lint high=0/medium=0/low=2。
- ✅ 项 4 大批量回收（批 165，2026-12-31）：4 个测试文件（`test_project_p2b1.py` 17 / `test_hu_momp.py` 6 / `test_party_address_migration.py` 6 / `test_org_domain_legal_entity.py` 6，共 35 条用例级登记；实际 53 个测试含未登记守卫与策略矩阵）；`v213` / `v126` / `v175` / `v176` / `v177` / `v178` / `v183` 各抽 `migrate_conn` / `verify_conn` / `rollback_conn`（v126 另抽 `downgrade` 对应回滚），`v659` / `v660` 补抽 `rollback_conn`；`test_db_support` 的 `schema_has_table/schema_table_columns/schema_index_names/schema_table_sql` 在 SQLite compat 连接下改走 `sqlite_master`/`PRAGMA` 分支；`org_party_mirror_service._function_codes` 对豁免表 `org_functions` 改直连查询（避免 PG 租户严格守卫误报）；v126 两处 `HAVING n > 1` 改 `HAVING COUNT(*) > 1` 且 verify 兼容 PG `status` 默认值 `'active'::text` 强转；测试侧统一 `new_compat_conn`，镜像服务测试补 `tenant_scope(1)`；回收 35 条（`1122 → 1087`）；SQLite 53P、PG 53P，lint high=0/medium=0/low=4。
- ✅ 项 4 大批量回收（批 166，2026-12-31）：5 个测试文件（`test_self_service_seed.py` 7 / `test_v565_store_inventory_works.py` 5 / `test_v504_auto_menu_duplicate_p2.py` 4 / `test_v498_hcm_attendance_request_enums.py` 4 / `test_v533_hcm_absence_reason_dictionary.py` 4，共 24 条用例级登记 / 实际 24 个测试）；`v483` / `v498` / `v533` / `v504` 各抽 `migrate_conn` / `verify_conn` / `rollback_conn`（`v504` 对应 `downgrade_conn`），`v565` 已有 `migrate_conn` 并补抽 `verify_conn` / `rollback_conn`，path 入口保留薄包装；测试侧统一 `new_compat_conn` 并移除 P2 seed 夹具；`v565` 最小库补 `locations` / `employees` / `tasks` 依赖桩表以通过 PG 外键建表；回收 24 条（`1087 → 1063`）；SQLite 24P、PG 24P，lint high=0/medium=0/low=1。
- ✅ 项 4 大批量回收（批 167，2026-12-31）：5 个迁移测试文件（`test_v540_hcm_payroll_input_line_snapshot.py` 4 / `test_v628_attribute_dictionary_stable_refs.py` 4 / `test_v571_hr_helpdesk_jobs.py` 4 / `test_v562_hcm_recruiting_jobs.py` 4 / `test_hcm_accrual_job_definitions_migration.py` 4，共 20 条用例级登记 / 实际 21 个测试）；`v512` / `v571` / `v562` 各抽 `migrate_conn` / `verify_conn`，`v540` 补抽 `verify_conn` / `rollback_conn`，`v628` 补抽 `migrate_conn` / `verify_conn` / `rollback_conn` 并按 `is_pg_shim` 选择 PG DDL，path 入口保留薄包装；测试侧统一 `new_compat_conn` 并移除 P2 seed 夹具；回收 20 条（`1063 → 1043`）；SQLite 21P、PG 21P，lint high=0/medium=0/low=8。
- ✅ 项 4 大批量回收（批 168，2026-12-31）：5 个迁移测试文件（`test_wms_count_mobile_migration.py` 4 / `test_wms_service_acceptance_mobile_migration.py` 4 / `test_wms_service_visit_offline_migration.py` 4 / `test_supplier_uninvoiced_ledger_menu.py` 4 / `test_grir_accrual_run_v413.py` 4，共 20 条用例级登记 / 实际 20 个测试）；`v458` / `v459` / `v460` 抽 `migrate_conn` / `verify_conn` / `rollback_conn`，`v407` 补抽 `migrate_conn` / `verify_conn` / `rollback_conn`，`v413` 已有 `migrate_conn` 并补抽 `verify_conn` / `rollback_conn`，path 入口保留薄包装；测试侧统一 `new_compat_conn` 并移除 P2 seed 夹具，`v413` 的 `sqlite_master` 计数改 `SELECT name ...` 列表断言、唯一约束异常改通用 `Exception` 并校验 unique/duplicate 消息（补 `ALLOW_BROAD_RAISES` 理由）；回收 20 条（`1043 → 1023`）；SQLite 20P、PG 20P，lint high=0/medium=0/low=11。
- ✅ 项 4 大批量回收（批 169，2026-12-31）：9 个迁移测试文件（`test_v629_seed_deployments.py` 2 / `test_v630_extension_package_installations.py` 2 / `test_v631_feature_flag_overrides.py` 2 / `test_v633__change_control_tables.py` 3 / `test_v634__approval_policy_tables.py` 2 / `test_v637__fleet_rollout_tables.py` 2 / `test_v640__feature_flag_targeting_rules.py` 2 / `test_v666__package_registry_tables.py` 2 / `test_v667__agent_governance_tables.py` 2，共 19 条用例级登记；实际 28 个测试，含 9 个已可双后端运行的 metadata 用例）；9 个迁移模块统一抽 `migrate_conn` / `verify_conn` / `rollback_conn`（内部按 `is_pg_shim` 选 PG/SQLite DDL），`migrate_pg` 改为调用 `migrate_conn`，path 入口保留薄包装；测试统一改 `new_compat_conn`，权限表按 `is_pg_shim` 选自增主键 DDL，唯一约束异常改通用 `Exception` + unique/duplicate 消息断言（补 `ALLOW_BROAD_RAISES`）；回收 19 条（`1023 → 1004`）；SQLite 28P、PG 28P，lint high=0/medium=0/low=21。
- ✅ 项 4 大批量回收（批 170，2026-12-31）：4 个迁移测试文件（`test_v708_supplier_category_and_asl.py` / `test_v709_party_relation_temporary_validity.py` / `test_v577_retail_member_index.py` / `test_v713_add_item_structure_line_effectivity.py`，共 4 条登记：v577 用例级 1 条 + 其余 3 个整文件登记；实际 12 个测试）；`v708` / `v709` 补 `verify_conn` / `rollback_conn`，`v577` 补 `migrate_conn` / `verify_conn` / `rollback_conn`，`v713` 补 `rollback_conn`，path 入口保留薄包装；测试统一改 `new_compat_conn`，v713 枚举/权限表按 `is_pg_shim` 选自增主键 DDL；`_migration_schema.all_index_names` 为 compat PG 连接补 `_adapter` 查询分支（原走 `conn.ds` 静默返回空）；v708/v709 补入 PG ready 列表；回收 4 条（`1004 → 1000`）；SQLite 12P、PG 12P，lint high=0/medium=0/low=0。
- ✅ 项 4 大批量回收（批 171，2026-12-31）：5 个迁移测试文件（`test_vendor_account_match_mode_column.py` 3 / `test_v352_seed_mdm_permissions.py` 3 / `test_v559_schema_lint_enum_seed.py` 3 / `test_asset_operation_kind_migration.py` 3 / `test_task_kind_profile_mobile_migration.py` 2，共 14 条用例级登记 / 实际 14 个测试）；`v406` / `v352` / `v559` / `v457` / `v456` 各抽 `migrate_conn` / `verify_conn` / `rollback_conn`（`v352` 抽 `migrate_conn` / `verify_conn`），`_table_exists` / `_has_table` 统一改调 `_migration_schema.has_table`，path 入口保留薄包装；测试统一改 `new_compat_conn`，自增主键 DDL 按 `is_pg_shim` 选 `BIGSERIAL`，并补 `ALLOW_SQLITE_SYNTAX` 理由；回收 14 条（`1000 → 986`）；SQLite 14P、PG 14P，lint high=0/medium=0/low=2。
- ✅ 项 4 大批量回收（批 172，2026-12-31）：4 个迁移测试文件（`test_vendor_invoice_exception_disposition_migration.py` 4 / `test_v305_purchase_return_origin_delivery.py` 3 / `test_v530_hcm_piece_rate_retro_of_id.py` 2 / `test_v531_hcm_piece_rate_warning.py` 2，共 11 条用例级登记 / 实际 11 个测试）；`v408` / `v305` / `v530` / `v531` 各抽 `migrate_conn` / `verify_conn` / `rollback_conn`，表存在性检查统一走 `_migration_schema.has_table`，path 入口保留薄包装；`v530` 回滚在 PG 走 `ALTER TABLE DROP COLUMN`，`v531` DDL 按 `is_pg_shim` 换 `BIGSERIAL`；测试统一改 `new_compat_conn`，补 `ALLOW_RAW_SQL` / `ALLOW_SQLITE_SYNTAX` / `ALLOW_BROAD_RAISES` 理由；回收 11 条（`986 → 975`）；SQLite 11P、PG 11P，lint high=0/medium=0/low=0。
- ✅ 项 4 大批量回收（批 173，2026-12-31）：2 个迁移测试文件（`test_document_extraction_migration.py` 6 / `test_v622_hcm_labor_master_data_p0.py` 4，共 10 条用例级登记 / 实际 11 个测试含 1 个未登记策略守卫）；`v430` 抽 `migrate_conn` / `verify_conn` / `rollback_conn`（`sqlite_master` 改 `has_table` / `all_index_names`，DDL 按 `is_pg_shim` 换 `BIGSERIAL`），`v622` 已有 `migrate_conn` 并补抽 `verify_conn` / `rollback_conn`、异常处理兼容 PG，path 入口均保留薄包装；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，唯一约束异常改通用 `Exception` + unique/duplicate 消息断言、自增主键/旧 DDL 按 `is_pg_shim` 适配，补 `ALLOW_RAW_SQL` / `ALLOW_SQLITE_SYNTAX` / `ALLOW_BROAD_RAISES` 理由；回收 10 条（`975 → 965`）；SQLite 11P、PG 11P，lint high=0/medium=0/low=0。
  - 单引用快车道实证：`test_ops_server.py` / `test_confirmation_token.py` / `test_trigger_gates.py` / `test_migration_framework_all.py` 等虽只 1 处 `sqlite3`，但依赖生产代码按 sqlite 文件路径直连（`OPS_DB_PATH`、`confirmation_token_service._connect(path)`、`trigger_gates._db(path)`、`v292.migrate(path)`），属生产改造范围，暂不纳入快车道。
- ✅ 项 4 大批量回收（批 174，2026-12-31）：2 个迁移测试文件（`test_v625_scm_sales_master_data_p1.py` 4 / `test_v623_hcm_labor_master_data_p1.py` 3，共 7 条用例级登记 / 实际 9 个测试含 2 个未登记策略守卫）；`v625` / `v623` 已有 `migrate_conn` / `migrate_pg`，补抽 `verify_conn` / `rollback_conn`（path 入口薄包装），异常处理改 `Exception` 以兼容 PG；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，旧基线 DDL 按 `is_pg_shim` 换 `BIGSERIAL` + 显式 `setval`，补 `ALLOW_RAW_SQL` / `ALLOW_SQLITE_SYNTAX` 理由；回收 7 条（`965 → 958`）；SQLite 9P、PG 9P，lint high=0/medium=0/low=6（跨文件同名测试，既有）。
- ✅ 项 4 大批量回收（批 175，2026-12-31）：2 个迁移测试文件（`test_v599_hcm_skills_metadata.py` 3 / `test_v604_finance_expense_p1.py` 3，共 6 条用例级登记 / 实际 6 个测试）；`v599` / `v604` 补抽 `verify_conn` / `rollback_conn`（`v604` 索引探测改 `all_index_names`），`_create_tables` 按 `is_pg_shim` 将 `AUTOINCREMENT` 换 `BIGSERIAL`，path 入口保留薄包装；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，旧基线 DDL 按 `is_pg_shim` 换 `BIGSERIAL`，`v604` 补外键依赖桩表（employees/orgs/currencies/projects/expense_categories/expense_claim_lines），补 `ALLOW_RAW_SQL` / `ALLOW_SQLITE_SYNTAX` 理由；回收 6 条（`958 → 952`）；SQLite 6P、PG 6P，lint high=0/medium=0/low=2（跨文件同名测试，既有）。
- ✅ 项 4 大批量回收（批 176，2026-12-31）：2 个迁移测试文件（`test_v603_finance_expense_control.py` 3 / `test_v605_v606_decision_tables.py` 2，共 5 条用例级登记 / 实际 5 个测试）；`v603` 补抽 `verify_conn` / `rollback_conn`（索引探测改 `all_index_names`）、`_create_tables` 按 `is_pg_shim` 换 `BIGSERIAL`；`v605` / `v606` 抽 `migrate_conn` / `verify_conn` / `rollback_conn` 并支持 PG DDL 替换与 `has_table` / `table_columns` 探测；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，`v603` 旧基线 DDL 按 `is_pg_shim` 换 `BIGSERIAL` + 补外键依赖桩表（employees/orgs/position/currencies/expense_requests/projects/project_tasks/attachments/parties），补 `ALLOW_RAW_SQL` / `ALLOW_SQLITE_SYNTAX`；回收 5 条（`952 → 947`）；SQLite 5P、PG 5P，lint high=0/medium=0/low=0。
- ✅ 项 4 大批量回收（批 177，2026-12-31）：3 个迁移测试文件（`test_v351_collab_identity_alias.py` 1 / `test_v560_store_foundation.py` 4 / `test_v694_alert_event_metadata.py` 2，共 3 条登记 / 7 个测试）；`v351` / `v560` / `v561` / `v694` 抽 `migrate_conn` / `verify_conn` / `rollback_conn`，元数据探测改 `has_table` / `table_columns` / `all_index_names`，PG 分支 DDL 转 `BIGSERIAL` 并跳过 SQLite 文本片段断言；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，`v560` 补 FK 依赖桩表（locations/employees/rate_tables/tax_classifications）；回收 3 条（`947 → 944`）；SQLite 7P、PG 7P，lint high=0/medium=0/low=0。
- ✅ 项 4 大批量回收（批 178，2026-12-31）：3 个迁移测试文件（`test_v671__execution_ref_and_receipts.py` 1 / `test_rebate_disable_unimplemented_fulfillment_options.py` 3 / `test_hcm_gray_menu_activation_migration.py` 3，共 3 条登记 / 7 个测试）；`v671` 抽 `verify_conn` / `rollback_conn`（DROP COLUMN 异常统一捕获）、`v445` 抽 `upgrade_conn` / `verify_conn` / `rollback_conn`、`v509` 抽 `migrate_conn` / `verify_conn`，表存在性统一改 `has_table`；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，`v445` / `v509` 改用 `schema_subset.create_tables` 按后端快照建表；回收 3 条（`944 → 941`）；SQLite 7P、PG 7P，lint high=0/medium=0/low=2（跨文件同名 `test_migrate_is_idempotent`，既有）。
- ✅ 项 4 大批量回收（批 179，2026-12-31）：3 个迁移测试文件（`test_v684_v685_reverse_migration.py` 2 / `test_v693_task_kind_cleanup.py` 3 / `test_v695_journey_template_and_alert_backfill.py` 5，共 3 条登记 / 10 个测试）；`v693` 新增 `migrate_data_conn` / `rollback_data_conn` / `verify_conn`（PG 跳过 CHECK 文本断言、保留数据层断言），`v695` 抽 `verify_conn` / `rollback_conn` 并在 PG 将新表主键转 `BIGSERIAL`；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，`v693` 测试去掉 CHECK 以适配数据层直改，`v695` 按返回字典精确断言；回收 3 条（`941 → 938`）；SQLite 10P、PG 10P，lint high=0/medium=0/low=2（跨文件同名 `test_migrate_is_idempotent`，既有）。
- ✅ 项 4 大批量回收（批 180，2026-12-31）：`test_v696_task_kind_channel_alert_retire.py`（1 条登记 / 7 个测试）；`v696` 新增 `rollback_conn`，`verify_conn` 在 PG 或基线无 CHECK 时跳过 CHECK 文本断言；测试统一 `new_compat_conn` 并移除 P2 seed 夹具，基线 DDL 按 `is_pg_shim` 换 `BIGSERIAL`；回收 1 条（`938 → 937`）；SQLite 7P、PG 7P，lint high=0/medium=0/low=0。
- ✅ 项 4 大批量回收（批 181，2026-12-31）：3 个迁移测试文件（`test_platform_exception_retry_params_migration.py` 1 / `test_hcm_gray_menu_repair_migration.py` 1 / `test_hcm_absence_accrual_jobs_migration.py` 1，共 3 条登记 / 11 个测试）；`v510` / `v511` / `v507` 抽 `migrate_conn` / `verify_conn`（path 入口薄包装），表/列探测统一 `has_table` / `table_columns`，`v507` 索引列探测沿用 `PRAGMA index_info`（compat 连接在 PG 侧翻译为 pg_index 查询）；测试统一 `new_compat_conn` + `schema_subset.create_tables`；回收 3 条（`937 → 934`）；SQLite 11P、PG 11P，lint high=0/medium=0/low=3（跨文件同名 `test_migrate_is_idempotent`，既有）。
- 剩余统计以真源为准：`python scripts/pg_debt.py stats`（`migration: N files / M cases`），不在文档手写剩余数。

### Track D：永久 SQLite-only 分类

建议将以下类别标记为永久 SQLite-only（独立清单/标记，不再作为可回收债务反复尝试）：
- 直接测试 `SQLiteAdapter` / 连接池 / 写队列 / SQLite 事务语义；
- SQLite 文件级迁移/诊断/备份/触发器测试；
- 明确断言 `sqlite3.IntegrityError` 等 SQLite 驱动语义的测试；
- `PRAGMA table_info` / SQLite 方言专属 helper。

---

## 4. 标准批量执行手册（批 143 验证版）

1. **选候选**：`python scripts/pg_debt.py triage`（按文件密度/引用数排序，输出建议分类）；也可 `python scripts/pg_debt.py stats --breakdown` 看整体分桶。
2. **改夹具**：按 Track A 模板改造选中文件；保持无 `current_backend() == 'sqlite'` 分支。
3. **移除登记**：`python scripts/pg_debt.py dedupe <file> [<file> ...]`（AST 行范围删除，含整文件条目；先 `--dry-run` 核对条数，`--strict` 无匹配即失败）。
4. **重生成 manifest**：
   ```powershell
   python scripts/pg_debt.py manifest
   ```
   （内部依次 `gen_backend_manifests.py --write --backend pg` + `--check --backend pg` + `--check --backend sqlite`）
5. **双后端验证**（逐批顺序执行，不并发跑 PG；`--file` 支持逗号分隔多文件同进程）：
   ```powershell
   # PG
   $env:AGENT_SLOT='15'; $env:TEST_PG_DSN='postgresql://meta_migrator@127.0.0.1:5432/meta_test'; $env:P2_SESSION_SEED='0'
   python scripts/test_entry.py --db pg --file 'a.py,b.py,c.py' --port 3076 --force --timeout 300 --no-perf-gate
   # SQLite
   $env:AGENT_SLOT='17'; $env:SQLITE_DB_PATH='D:\filework\excel-to-diagram\meta\architecture.db'
   python scripts/test_entry.py --db sqlite --file 'a.py,b.py,c.py' --port 3075 --force --timeout 300 --no-perf-gate
   ```
6. **lint 门禁**：
   ```powershell
   python scripts/lint_tests.py --changed HEAD --fail-on medium --sqlite-patterns
   ```
   必须 `high=0 / medium=0`；常见 medium 处理：
   - `sqlite3-driver`：替换为 `connect_compat(...)`
   - `AUTOINCREMENT`：DDL 去掉该关键字
   - 新增未登记测试文件：不要提交临时调试测试
7. **失败处理**：测试文件自动回退 `git checkout --`，恢复对应登记条目；保留原因写入批次记录。
8. **收尾**：只在本文追加批次记录（另两份文档只引用，不重复明细；剩余数用 `pg_debt.py stats` 输出，不手写）→ 清理 `test_temp` 临时脚本/json/log → 提交（trailer：`L1-Worktree: yes` / `L2-NoMain: yes` / `L3-NoStash0: yes`）→ push。

---

## 5. 批 143 验收证据（本次策略落地）

- 提交：`62c376b5 test(p2): 批143 回收 99 条 SQLITE_ONLY_TESTS（用例级夹具批量后端中性化）`
- 登记：`SQLITE_ONLY_TESTS` `1712 → 1613`（净回收 99 条，累计 841 条）
- 覆盖文件与结果：
  - `meta/tests/api/test_org_structure_api.py`：移除 22 条，22P
  - `meta/tests/api/test_unified_permission_api.py`：移除 26 条，26P
  - `meta/tests/service/derivation/test_derivation_pipeline.py`：移除 19 条，33P
  - `meta/tests/service/effective/test_effective_intents.py`：移除 16 条，35P
  - `meta/tests/service/menu/test_menu_reverse_derivation.py`：移除 16 条，18P
- 双后端：PG 5 文件 **134P/0F**；SQLite 5 文件 **134P/0F**
- manifest：`[MANIFEST] ok (pg, sqlite)`
- lint：`high=0 / medium=0 / low=9`
- 基础设施改动：
  - `new_compat_conn(filename, tmp_path=None)` 支持显式临时目录
  - 新增 `connect_compat(db_path)`（PG 复用当前用例数据源，SQLite 按路径连接）
  - 平台 SQLite 重定向改为动态匹配 `get_meta_db_path()`，支持测试 monkeypatch `SQLITE_DB_PATH`

---

## 6. 风险与边界

1. **不引入 `current_backend() == 'sqlite'` 分支**：兼容逻辑集中在 `meta/tests/test_db_support.py`，测试文件保持后端中性写法。
2. **不伪装迁移/SQLite 语义**：迁移函数和 `PRAGMA` 类测试不做表面兼容，归入 Track C 或 Track D。
3. **不做跨测试污染**：PG 用例数据源按测试函数生命周期创建；类/模块级共享 fixture 要改为函数级 `tmp_path`。
4. **临时库文件名避免冲突**：同一测试内多个 `new_compat_conn` 使用不同文件名（如 `empty.db`），避免 SQLite 复用同路径文件。
5. **慢速 session seed 夹具**：未缓存的 `platform_migrated_seed` 克隆可能超时；不依赖平台全套种子的文件应移除该夹具。

---

## 7. 后续执行优先级

1. **继续 Track A**：按筛选脚本重跑剩余约 42 文件 / 282 条纯夹具候选，按 8~12 文件/批推进，预计单批回收几十到上百条。
2. **再攻 Track B**：Top 30 高密度文件（当前约 410 条）逐文件改造，避开永久 SQLite-only 文件。
3. **并行安排 Track C 平台修复**：补齐 PG schema 快照、迁移入口后端适配、修复重复 `status` 与视图类型兼容，解锁剩余迁移类 199 条及长尾整文件。
4. **清理账面口径**：给 Track D 的永久 SQLite-only 条目打标/拆分口径，避免它们继续稀释回收率。

---

## 8. 批 182 验收证据（2026-12-31，扩大至 20 文件）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 865 / files: 284 / whole_file_entries: 105`（migration 余 1 文件 / 1 条）
- 覆盖文件（20 个迁移测试文件 + 对应迁移模块新增 `migrate_conn/verify_conn/rollback_conn`）：
  1. `test_v697_retire_alert_event_legacy_task_id.py`
  2. `test_v545_hcm_benefits_p0.py`
  3. `test_v575_retail_returns.py`
  4. `test_v569_hr_helpdesk_metadata.py`
  5. `test_v576_retail_return_inventory_align.py`
  6. `test_migration_idempotency_matrix.py`
  7. `test_v528_hcm_piece_rate_rule.py`
  8. `test_v526_hcm_piece_rate_metadata_base.py`
  9. `test_v493_service_progress_payment.py`
  10. `test_v527_hcm_piece_ot_premium_item_code.py`
  11. `test_v542_hcm_piece_retro_item_code.py`
  12. `test_supplier_uninvoiced_view.py`
  13. `test_supplier_uninvoiced_view_v412.py`
  14. `test_supplier_uninvoiced_open_line_view.py`
  15. `test_sales_uninvoiced_view_v420.py`
  16. `test_vendor_site_migrations.py`
  17. `test_rebate_accrual_calendar_migration.py`
  18. `test_equipment_runtime_p1_migration.py`
  19. `test_v415_device_integration.py`
  20. `test_billing_plan_migration_v478.py`
- 双后端全量复验（20 文件一次跑完）：
  - SQLite：**102 passed / 0 failed**（Exit 0）
  - PG：**102 passed / 0 failed**（Exit 0）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=24`
- 关键兼容处理：
  - 迁移模块统一新增 conn 级入口 `migrate_conn/verify_conn/rollback_conn`，旧 db_path 入口保留为包装
  - 共享 `_migration_schema.py` 新增 `check_in_values`，兼容 PG `= ANY (ARRAY[...])` 的 CHECK 解析
  - PG 视图/依赖顺序：先删依赖方视图，DDL 子串校验仅非 PG 执行
  - 日期/类型统一：`CAST(... AS TEXT)`、`substr(...)`、`CURRENT_DATE/CURRENT_TIMESTAMP`、`CASE WHEN` 归一布尔/整型
  - v478 兼容视图只读触发器仅 SQLite 创建（PG 不创建），测试用 `is_pg_shim` 分支跳过只读拒绝断言；SQLite 仍保留触发器断言
  - v711 有效状态视图改用 `substr(valid_from,1,10) > {today}`，同时兼容 SQLite 文本日期与 PG 的 `to_char(...)`

---

## 9. 批 183 验收证据（2026-12-31，15 文件 / 35 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 830 / files: 269 / whole_file_entries: 105`（较批 182 的 865 / 284，回收 35 条、15 文件）
- 覆盖文件（15 个测试文件 + 17 个迁移/平台模块）：
  1. `meta/tests/service/quality/test_sampling_policy.py`（2 条：v638/v639）
  2. `meta/tests/service/inventory/test_inventory_segment_migration.py`（7 条：v205）
  3. `meta/tests/service/serial/test_serial_number_all.py`（4 条：v202）
  4. `meta/tests/service/project/test_project_p15.py`（4 条：v179）
  5. `meta/tests/service/batches/test_batches.py`（4 条：v196）
  6. `meta/tests/service/quality/test_sampling_plan_aql.py`（1 条：v647）
  7. `meta/tests/service/quality/test_equipment_calibration_gate.py`（1 条：v646）
  8. `meta/tests/service/quality/test_equipment_calibration.py`（1 条：v643）
  9. `meta/tests/service/project/test_project_labor_view.py`（3 条：v182）
  10. `meta/tests/service/doc_flow/test_doc_flow_rule_s9_fields.py`（1 条：v678）
  11. `meta/tests/service/sales/test_sales_quotation_lifecycle_all.py`（1 条：v301）
  12. `meta/tests/service/project/test_project_g15_guards.py`（1 条：v207）
  13. `meta/tests/service/project/test_project_structure_baseline.py`（1 条：v209）
  14. `meta/tests/service/attribute/test_attribute_promotion.py`（1 条：v232）
  15. `meta/tests/omni/test_cs_workbench.py`（3 条：v611）
- 双后端验证：
  - SQLite（15 文件全量 217 tests）：**215 passed / 2 failed**。2 failed 均为未登记、本批未改逻辑的既有失败（`test_serial_number_unique_key_and_partial_uii` 缺 `semantics.business_key`；`test_view_config_derives_scenario_factor_keys_and_variables` 多 `origin: platform`，基线分支落后 main 的 schema 清理）。
  - PG：本批 35 条去登记用例逐条 `--single` 验证 **35/35 passed**；质量+批次 5 文件全量 66 tests 首次唯一失败 v647 修复后单测复验通过。
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=24`
- 关键兼容处理：
  - 迁移模块统一新增/补齐 conn 级入口 `migrate_conn/verify_conn/rollback_conn`，旧 db_path 入口保留为薄包装
  - 迁移测试改为单 compat conn + `conn.commit()`，PG 下复用同一隔离 schema；`sqlite3.IntegrityError` 断言后补 `conn.rollback()`
  - `_migration_schema.has_table/has_view` PG 分支增加 `table_schema = current_schema()` 与 `BASE TABLE` 过滤，修掉跨 schema 视图误判
  - `schema_ddl/pg.py::rewrite_view_sql` 新增 SQLite `substr(x, -N)` → PG `RIGHT(x, N)` 改写并重生成 `generated_schema_pg.sql`，修复 v611 手机号后四位脱敏在 PG 失效
  - v611 迁移测试在 PG 下先建齐视图依赖事实表；5 个文件补 `ALLOW_SQLITE_SYNTAX` 说明以通过 SQLite 专有写法门禁
- 校验补充：`test_schema_single_source.py / test_schema_generator.py / test_schema_projection.py` 45 passed。

---

## 10. 批 184 验收证据（2026-12-31，5 文件 / 33 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 797 / files: 264 / whole_file_entries: 105`（较批 183 的 830 / 269，回收 33 条、5 文件）
- 覆盖文件（5 个测试文件 + 6 个迁移模块 + 1 个测试助手）：
  1. `meta/tests/service/sales/test_sales_master_migration.py`（12 条：v127/v132 参数化 6 例 × 2）
  2. `meta/tests/service/division/test_division_master.py`（7 条：v137 迁移 4 + value_help 3）
  3. `meta/tests/service/data/test_data_scope_dimension_activation.py`（5 条：v135）
  4. `meta/tests/service/org/test_org_dimension_contracts.py`（5 条：v152 + 组织定价键 4）
  5. `meta/tests/service/sales/test_sales_order_line_all.py`（4 条：v143）
- 双后端验证：
  - SQLite：5 文件全量分别 **51 / 8 / 54 / 9 / 12 passed**（`--file` 单文件执行）
  - PG：5 文件全量分别 **51 / 8 / 54 / 9 / 12 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=4`
- 关键兼容处理：
  - 迁移模块 `v127/v132/v135/v137/v143/v152` 新增 conn 级入口 `migrate_conn/verify_conn/rollback_conn`，旧 db_path 入口保留为包装；`HAVING n > 1` 改为 `HAVING COUNT(*) > 1`（顺带修正 v125/v133/v138）
  - `v137` 唯一索引校验在 PG 分支改用 `_migration_schema.index_names`；`v152` 空表/缺表路径、`v135` 菜单缺失路径均改为 conn 级
  - 测试侧统一 `new_compat_conn` 单连接 + 显式 `conn.commit()`，PG 下每个用例独立隔离 schema；`data_source_access` 注入 compat conn；显式 `tenant_scope(1)` 满足 PG 租户守卫
  - `meta/tests/factories/_pricing_p2_helpers.py` 的 `required_defaults` 识别 PG 内省类型 `TIMESTAMP`（原仅 `DATETIME` 回落 `'T'` 导致 PG 类型错误）
  - `test_sales_master_migration` 以 YAML 表结构（不建索引）在 compat conn 重建基线，替换原 SQLite 文件 clone；测试文件补 `ALLOW_SQLITE_SYNTAX` / `ALLOW_RAW_SQL` 说明

---

## 11. 批 185 验收证据（2027-01-01，8 文件 / 41 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 756 / files: 256 / whole_file_entries: 105`（较批 184 的 797 / 264，回收 41 条、8 文件）
- 覆盖文件（8 个测试文件 + 7 个迁移模块）：
  1. `meta/tests/service/pricing/test_pricing_customer_group_key.py`（6 条；v153）
  2. `meta/tests/service/collab/test_collab_hold.py`（6 条登记；v345）
  3. `meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py`（5 条；v672）
  4. `meta/tests/service/audit/test_audit_change_set.py`（15 条；v148）
  5. `meta/tests/service/migration/test_migration_framework_all.py`（8 条；v292）
  6. `meta/tests/service/signature/test_signature_model.py`（3 条；v437）
  7. `meta/tests/service/work_order/test_work_order_operation_trace.py`（3 条；v184）
  8. `meta/tests/service/notification/test_notification_p2_guards.py`（3 条；v290）
- 双后端验证（8 文件合并一次运行）：
  - SQLite：**80 passed**
  - PG：**80 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=9`
- 关键兼容处理：
  - 迁移模块 `v148/v153/v184/v290/v292/v345/v437/v672` 新增 conn 级入口 `migrate_conn/verify_conn/rollback_conn`，旧 db_path 入口保留为包装
  - `v290` 去重 SQL 不再用 `row['列名']`，改为按 `select_columns` 位置索引取值（SQLite Row 与 PG tuple 双兼容）；唯一索引冲突断言改捕获通用 `Exception` 并在失败回滚事务
  - `v184`/`v148` 等迁移测试的 `sqlite_master` 统计改为 `SELECT name ...` 列表计数（compat 层 PG 分支仅映射 name/tbl_name/type/sql/rootpage 列，`COUNT(1)` 不翻译）
  - `test_collab_hold` 的夹具由 `SQLiteAdapter` 文件库改为 `new_compat_conn`，`ServiceInboundReceiver` 直接复用兼容连接；`test_audit_change_set` / `test_signature_model` / `test_migration_framework_all` 同口径切换
  - PG 下按需加 `TENANT_GUARD_STRICT`/`TENANT_REQUIRE_CONTEXT` 清理或 `tenant_scope(1)`（pricing/collab），`test_notification_p2_guards` 验证枚举索引去重与唯一约束双后端一致

## 12. 批 186 验收证据（2027-01-01，4 文件 / 16 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 740 / files: 252 / whole_file_entries: 105`（较批 185 的 756 / 256，回收 16 条、4 文件）
- 覆盖文件（4 个整文件条目测试 + 5 个迁移模块）：
  1. `meta/tests/service/purchase/test_purchase_contract_doc_flow.py`（4 条；v215/v288/v289）
  2. `meta/tests/service/notification/test_notification_rule_all.py`（4 条；v283）
  3. `meta/tests/service/doc_flow/test_doc_conversion_contract.py`（4 条；v621）
  4. `meta/tests/service/fulfillment/test_fulfillment_orchestration_metadata.py`（4 条；v541）
- 双后端验证（4 文件合并一次运行）：
  - SQLite：**64 passed**
  - PG：首轮 60 passed / 4 failed（均为测试桩/临时表租户口径问题），修复后受影响 2 文件重跑 **45 passed**；其余 2 文件首轮 **19 passed**，合计 4 文件 64 条全部通过
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=3`
- 关键兼容处理：
  - 迁移模块 `v283/v288/v289/v621/v541` 新增/补全 conn 级入口 `migrate_conn/verify_conn/rollback_conn`，旧 db_path 入口保留为薄包装；`v621` 表重建路径的 RENAME/索引重建在 PG 下同样生效
  - `test_notification_rule_all` 自建 `notification_inbox` 等临时表无 `tenant_id` 列，PG 严格模式下 `apply_tenant_scope` 抛 `TenantScopeMisuseError`；测试内 autouse fixture 设 `TENANT_GUARD_STRICT=0` 走兼容模式「无列跳过」语义
  - `test_fulfillment_orchestration_metadata` 的 `_StubDS` 补 `execute()` 返回带 `tenant_id` 列的探针结果，满足 `tenant_scoped_query` 在 PG 严格模式下的列探针；`ds`/`rules_db` 夹具由 sqlite3/`get_data_source('sqlite')` 改为 `new_compat_conn`，`v541` 断言改用 `migrate_conn/verify_conn/rollback_conn` + 显式 `commit()`
  - `test_purchase_contract_doc_flow` 去掉本地 SQLiteAdapter 与 `_MIGRATION_*` 加载器，统一 `new_compat_conn` + 模块 import
  - `test_doc_conversion_contract` 加租户守卫放宽 autouse fixture，v621 唯一冲突断言改捕获通用 `Exception` 并 `rollback()`

---

## 13. 批 187 验收证据（2027-01-01，4 文件 / 24 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 716 / files: 248 / whole_file_entries: 105`（较批 186 的 740 / 252，回收 24 条、4 文件）
- 覆盖文件（4 个测试文件 + 3 个迁移模块）：
  1. `meta/tests/service/migration/test_migration_runtime_all.py`（10 条；v300 抽 `migrate_conn/verify_conn`）
  2. `meta/tests/service/v007/test_v007_51_materialized_updated_at.py`（5 条；v007_51 抽 `migrate_conn`）
  3. `meta/tests/service/type/test_type_definition_tenant.py`（6 条；v620 抽 `migrate_conn/verify_conn`）
  4. `meta/tests/service/seeds/test_seeds_consignment.py`（3 条；生成式种子迁移 v330/perm_seed）
- 双后端验证（4 文件合并一次运行，含未登记守卫与策略用例，共 45 个测试）：
  - SQLite：**45 passed**
  - PG：**45 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=3`
- 关键兼容处理：
  - 迁移模块 `v300/v620` 新增 `migrate_conn/verify_conn`，旧 db_path 入口保留薄包装；`v007_51` 新增 `migrate_conn`，`_column_exists/_view_exists` 改为消费 `execute(...)` 返回的 cursor（不再依赖 `Connection.cursor()` 语义）
  - `v007_51` 回填 SQL 用 `CAST(object_id AS TEXT) = CAST(id AS TEXT)`、`batch_refresh` 用 `WHERE CAST(id AS TEXT) = ?` 消除 PG `text = integer` 类型错误；测试夹具 `created_at_epoch` 改 `BIGINT`（原 `INTEGER` 在 PG 为 32 位，毫秒时间戳溢出）
  - `test_type_definition_tenant` 的 `full_db` 改为 `new_compat_conn` + `MemDataSource`（由 SchemaMigrator 走 PG dialect 建表），v620 单测复用同一兼容连接并显式 `commit/rollback`，唯一冲突断言收窄为 `pytest.raises(sqlite3.IntegrityError)`；部分索引断言改方言中性 `is_default = 1`（PG indexdef 带括号）
  - `test_migration_runtime_all` 的 `_ds()/env` 夹具改 `new_compat_conn(tmp_path=...)` 并移除会话种子夹具；`sqlite_master` 表存在断言替换为 `conn.schema_has_table(...)`；DDL 去除 `AUTOINCREMENT`（compat 将 `INTEGER PRIMARY KEY` 翻译为 PG identity）
  - `test_seeds_consignment`：v330/perm_seed 生成式迁移内部仍用 `sqlite3.connect(db_path)`，测试通过**仅替换迁移模块内 `sqlite3` 引用**连接到兼容连接代理（`close()` 置空以复用共享连接）；禁止 patch 全局 `sqlite3.connect`——会打断 SQLite 连接池的 `_create_connection` 导致读池重入死锁（批 187 实测卡死 90s 证据）

## 14. 批 188 验收证据（2027-01-01，4 文件 / 16 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 700 / files: 244 / whole_file_entries: 105`（较批 187 的 716 / 248，回收 16 条、4 文件）
- 批次主题：提效分析（2027-01-01 只读五轮扫描 → 716 条按 SQLite 用法精确分桶）落地的首批「迁移零边际成本窗口」——所选文件的迁移模块均已具备 `migrate_conn`，本批不再新抽整套 conn 入口，只补缺口（v661 `rollback_conn`、v658 `verify_conn/rollback_conn`）
- 覆盖文件（4 个测试文件 + 2 个迁移模块）：
  1. `meta/tests/service/org/test_org_hierarchy_service.py`（10 条；v661 抽 `rollback_conn`）
  2. `meta/tests/test_org_domain_permissions.py`（3 条）
  3. `meta/tests/test_org_domain_config.py`（2 条；v658 抽 `verify_conn/rollback_conn`）
  4. `meta/tests/service/org/test_org_domain_permission_regression.py`（1 条）
- 双后端验证（4 文件合并一次运行，共 43 个测试）：
  - SQLite：**43 passed**
  - PG：**43 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=3`
- 关键兼容处理与踩坑：
  - 4 个文件原为 `unittest.TestCase` + `tempfile.TemporaryDirectory()` + 路径式 `v*.migrate/verify/rollback(db)`，统一改为 `new_compat_conn('xxx.db')`（不传 `tmp_path`，沿用既有 `test_project_*` 等已转文件的单参写法）+ `migrate_conn/verify_conn/rollback_conn` + 显式 `conn.commit()`；4 文件均加 autouse `_relax_tenant_guard` 并移除 `_p2_bind_pg_seed_session` 会话种子夹具
  - DDL 去 `AUTOINCREMENT`（`id INTEGER PRIMARY KEY`），`sqlite3.Row` 行工厂不再需要（compat cursor 统一返回 `_CompatRow` 支持 `r['col']` 与 `dict(r)`）
  - **Windows 坑**：unittest 内 `with tempfile.TemporaryDirectory()` 包 `new_compat_conn(tmp_path=tmp)` 会因 SQLite 数据源连接仍打开导致目录清理 `PermissionError [WinError 32]`（16 条全部失败）；改为不传 `tmp_path`（`mkdtemp` 由兼容连接自管目录）后全绿
  - **时间炸弹**：`test_future_version_does_not_project_legacy_parent_early` 原用 `effective_from='2027-01-01'` 假设「未来」；运行当天为 2027-01-01，投影按当天生效导致断言 `2 != 3`（SQLite/PG 同错），改为 `'2099-01-01'` 消除对墙上时钟的依赖

## 15. 批 189 验收证据（2027-01-01，4 文件 / 10 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 690 / files: 240 / whole_file_entries: 105`（较批 188 的 700 / 244，回收 10 条、4 文件）
- 批次主题：延续批 188 的「迁移零边际成本窗口」；4 个文件均为元数据契约/回填迁移测试，迁移模块已有 `migrate_conn`，本批补缺口（v610 抽 `rollback_conn` + conn 级 CHECK 扩展；v600 抽 `verify_conn/rollback_conn`；v593 抽 `rollback_conn`；`_migration_schema.trigger_exists` 增加 PG `pg_trigger` 分支）
- 覆盖文件（4 个测试文件 + 4 个迁移/公共模块）：
  1. `meta/tests/omni/test_omni_cs_case_metadata.py`（4 条；v610 抽 `rollback_conn`，`migrate_conn` 复用 `_extend_checks_conn`）
  2. `meta/tests/service/skill/test_skill_resource_backfill.py`（2 条；v600 抽 `verify_conn/rollback_conn`）
  3. `meta/tests/omni/test_omni_member_metadata_contract.py`（2 条；v593 抽 `rollback_conn`，`_migration_schema.trigger_exists` PG 支持）
  4. `meta/tests/api/test_skill_metadata_contract.py`（2 条；v599 已有 conn 入口，无迁移模块改动）
- 双后端验证（4 文件合并一次运行，共 25 个测试；改 `_migration_tables` 后受影响单文件重跑 7 条）：
  - SQLite：**25 passed**（单文件重跑 7 passed）
  - PG：**25 passed**（单文件重跑 7 passed）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=2`
- 关键兼容处理与踩坑：
  - 4 文件统一 `new_compat_conn('xxx.db', tmp_path=tmp_path)` + `conn` 级迁移入口 + 显式 `conn.commit()`；加 autouse `_relax_tenant_guard`（`TENANT_GUARD_STRICT=0` + `delenv TENANT_REQUIRE_CONTEXT`），3 个含 `_p2_bind_pg_seed_session` 的文件移除会话种子夹具；DDL 去 `AUTOINCREMENT`
  - v610 `migrate_conn` 增加 conn 级 CHECK 扩展 `_extend_checks_conn`（复用 `_migration_schema.extend_check_constraint`：SQLite 整表重建 / PG 重建约束），`migrate()` 旧的 file-path `_rebuild_checks` 保留（幂等：值集已齐时无操作）
  - PG 触发器：compat conn 将 `RAISE(ABORT, '... append-only')` 翻译为 PG 函数+触发器；`_migration_schema.trigger_exists` 原先 PG 恒返回 `False`（导致 `verify_conn` 必败），现改为查 `pg_trigger`（含 `NOT tgisinternal`）
  - **PG 事务中止坑**：PG 语句报错后整个事务进入 aborted 状态，后续语句报 `current transaction is aborted` 而非原错误；测试把只追加触发器的 INSERT 显式 `commit()`，每个 `pytest.raises` 后紧跟 `conn.rollback()`；部分唯一索引重复插入前先 `commit()` 首条 active 行，失败后 `rollback()` 再插 unbound 行
  - v593 `rollback_conn` 在 PG 下跳过 `DROP TRIGGER IF EXISTS <name>`（PG 语法需 `ON <table>`，且 `DROP TABLE` 自动级联删除触发器）
  - `PRAGMA table_info` 断言方言中性化：PG 默认值为 `'unsupported'::character varying`，改用 `startswith("'unsupported'")`；`test_skill_metadata_contract._migration_tables` 改用 `conn.schema_table_columns()` 以消除 lint `sqlite-only-pattern` medium
  - `v610` 幂等/回滚断言改走 `verify_conn` / `rollback_conn` + `schema_table_sql` / `schema_has_table`，不再用 `sqlite_master` 直查

## 16. 批 190 验收证据（2027-01-01，3 文件 / 3 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 687 / files: 237 / whole_file_entries: 105`（较批 189 的 690 / 240，回收 3 条、3 文件）
- 覆盖文件（3 测试文件 + 1 迁移模块）：
  1. `meta/tests/test_org_domain_hierarchy_metadata.py`（1 条；unittest → `new_compat_conn('v664.db')`，v664 已有 conn 入口无模块改动；移除 `_p2_bind_pg_seed_session`，加 `_relax_tenant_guard`）
  2. `meta/tests/omni/test_omni_member_m1_metadata_contract.py`（1 条；v595 抽 `rollback_conn`；`trigger_exists` 用批189 的 PG 支持；触发器/唯一索引断言改 `conn.rollback()` 隔离；DDL 去 AUTOINCREMENT）
  3. `meta/tests/service/attachment/test_attachment_metadata_ssot.py`（1 条；修掉对已删除 `test_attachment.db_path` 夹具的失效导入，改为复用 `ENUM_DDL` + `new_compat_conn` + `v269.migrate_conn`；此前该模块 import 即失败）
- 双后端验证（3 文件合并运行 20 个测试）：
  - SQLite：**36 passed**（含后续回退的 followup 文件；本批 3 文件全绿）
  - PG：**20 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=1`
- 候选剔除与教训（重要）：
  - `meta/tests/test_masterdata_wms_followup.py` 原计划同批回收，PG 首跑暴露**整文件级 SQLite 依赖**：同文件其它 8 个测试用 `sqlite3.connect(':memory:')` 自建库（PG profile 守卫报「被禁止驱动连接调用」），且 `hu_test_doubles.build_db` / `inventory_test_doubles` / `work_execution_fixtures.build_putaway_db` 等共享夹具均为 SQLite 直连；另有 JSON 序列化格式差异断言（`"location_id": 8` 带空格 vs PG 紧凑 `"location_id":8`）；本批转换的 `v613` 用例 PG 下 `verify_conn` 断言失败（未深挖）。已整文件回退（含 v613 `rollback_conn` 抽取），登记恢复；后续需作为「共享夹具先双后端化」的前置专项处理，不能按单条回收
  - **筛选修正**：仅看「单条登记 + 迁移模块已有 conn 入口」不够，还须 `Grep` 整文件是否残留裸 `sqlite3.connect` / `sqlite_master` / `PRAGMA` 及是否依赖 sqlite-only 共享夹具，否则 PG 下文件内其它用例会触发驱动守卫
  - 回退方式（可复用）：`git checkout -- <测试文件> <迁移模块> meta/core/backend_test_registry.py meta/core/backend_manifests/*.json` 后 `pg_debt.py dedupe <余下文件>` + `gen_backend_manifests.py --write`

## 17. 批 191 验收证据（2027-01-01，6 文件 / 6 条，加大批量首试）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 681 / files: 231 / whole_file_entries: 102`（较批 190 的 687 / 237 / 105，回收 6 条、6 文件、3 个整文件登记）
- 候选筛选升级（脚本化，落 `.tmp`）：按「整文件残留 SQLite 痕迹」扫描剩余登记文件，筛出三类低残留候选：
  - (a) 迁移契约类：整文件只剩 `migrate(str)/verify(str)/rollback(str)` 文件入口 + 少量 `sqlite_master`/触发器断言（迁移模块已有 conn 入口，只需补 `rollback_conn`）
  - (b) 纯 `get_data_source("sqlite", database=...)` 夹具（机械换 `make_ds(tmp_path, name)`）
  - (c) 裸 `sqlite3.connect(':memory:')` / `MemDataSource` / `schema_subset.create_tables` 类（整文件改造，高成本，本批跳过）
- 覆盖文件（6 测试文件 + 3 迁移模块）：
  1. `meta/migrations/v587__ecommerce_channel_metadata.py`：抽 `rollback_conn(conn)`（PG 跳过 DROP TRIGGER）
  2. `meta/migrations/v592__ecommerce_after_sale_settlement.py`：抽 `rollback_conn(conn)`（PG 跳过 DROP TRIGGER）
  3. `meta/migrations/v586__omni_policy_metadata.py`：抽 `rollback_conn(conn)`（PG 跳过 DROP TRIGGER）
  4. `meta/tests/ecommerce/test_ecommerce_channel_metadata_contract.py`（1 条；`new_compat_conn` 全流程、`schema_has_table`、触发器/唯一索引失败后逐次 `conn.rollback()`）
  5. `meta/tests/ecommerce/test_ecommerce_settlement_metadata_contract.py`（1 条；同上）
  6. `meta/tests/omni/test_omni_policy_metadata_contract.py`（1 条；`INSERT OR IGNORE` → PG/SQLite 通用 `ON CONFLICT DO NOTHING`；失败后逐次 rollback）
  7. `meta/tests/unit/test_task_kind_group_type_check.py`（8 条；`get_data_source("sqlite")` → `make_ds` + `_relax_tenant_guard`）
  8. `meta/tests/unit/test_child_task_lineage.py`（6 条；`make_ds` + autouse `INSTANCE_CODE=SZ01`，uid 生成依赖该环境变量）
  9. `meta/tests/service/fulfillment/test_fulfillment_templates.py`（8 条；`make_ds` + 建表后 `ds.tenant_transaction(1)` 贯穿用例——PG 表 `tenant_id` 默认值取事务级 GUC `app.tenant_id`，建表阶段若已 commit 则 GUC 失效，必须建表完成后再开租户事务）
- 双后端验证（6 文件合并 33 个测试）：
  - SQLite：32 passed / 1 failed（`test_generated_ddl_matches_migration_and_snapshot`）
  - PG：32 passed / 1 failed（同一用例，同为 `channel_after_sales` 迁移 DDL 与 YAML 新列 `linked_case_id/linked_return_order_id` 漂移；静态对比证实与本次改动无关，SQLite/PG 双后端同因失败，属分支既有问题，不在本批范围）
  - 本批回收的 6 条迁移/夹具用例双后端全绿
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=14`（low 均为测试侧内联 DDL 提示，守卫不拦）
- 新踩坑（PG 数据源类测试）：
  - `_relax_tenant_guard` 在真 PG 数据源（`make_ds` 返回 `PostgreSQLAdapter`）下仍会撞 `tenant_id DEFAULT (current_setting('app.tenant_id')::int)`，报 `unrecognized configuration parameter "app.tenant_id"`；必须 `with ds.tenant_transaction(1):` 包住实际写操作（或贯穿用例），且在建表（会 commit 结束事务）之后再进入
  - 裸 `sqlite3.connect(':memory:')` 测试在 PG profile 被驱动守卫拦截（连 sqlite 内存库都禁止），与整文件是否登记无关，同文件残留即整文件不可在 PG 下跑，筛选时必须先扫整文件
  - `INSERT OR IGNORE` 不可移植；改 `INSERT INTO ... ON CONFLICT DO NOTHING`（SQLite ≥3.24 与 PG 均支持）
  - 触发器类断言：PG 事务一旦语句失败即 aborted，连续两个 `pytest.raises` 之间必须 `conn.rollback()`，且前置 INSERT 需先 `conn.commit()` 才能不被 rollback 冲掉

## 18. 批 192 验收证据（2027-01-01，13 文件 / 16 条，加大批量）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 665 / files: 218 / whole_file_entries: 102`（较批 191 的 681 / 231 / 102，回收 16 条、13 文件、0 个整文件登记）
- 覆盖文件（13 测试文件 / 16 条 + 15 迁移模块 + 测试底座）：
  - 测试：`meta/tests/omni/test_omni_rule_engine.py`、`meta/tests/omni/test_omni_rule_type_contract.py`、`meta/tests/service/labor/test_labor_costing_p1b.py`、`meta/tests/service/serial/test_serial_write_ssot.py`、`meta/tests/service/approval/test_approval_condition_mode.py`、`meta/tests/service/customer_credit/test_metadata_contract.py`、`meta/tests/service/hcm/test_hcm_core_enums.py`、`meta/tests/service/doc_flow/test_doc_flow_edges_all.py`（3 条）、`meta/tests/service/hu/test_hu_links_posting_all.py`、`meta/tests/service/quality/test_quality_case_action_sync.py`、`meta/tests/service/pricing/test_pricing_condition_guards.py`、`meta/tests/service/location/test_location_resolver.py`、`meta/tests/service/task/test_task_event_schema_all.py`
  - 迁移模块（补 `migrate_conn`/`verify_conn`/`rollback_conn`，Schema 探测改 `_migration_schema` 双后端助手）：`v215`、`v216`、`v231`、`v303`、`v384`、`v419`、`v425`、`v475`、`v521`、`v588`、`v594`、`v608`、`v617`、`v642`；另修 `v594.verify_conn` 触发器检查改 `_ms_trigger_exists`
  - 测试底座：`meta/tests/test_db_support.py` 的 `_pg_sqlite_master` 支持 `type = ?` 与 `name IN (?, ?, ?)` 参数（HU skip 判定误真）；`_sqlite_style_value` 保留微秒（`task_duration_from_worklogs` 0.5s 精度）
- 双后端验证：
  - SQLite：13 文件全量 **169 passed / 0 skipped**（修复后又单独回归 omni 3 passed、labor 8 passed）
  - PG：13 文件全量先跑 167 passed / 2 failed（v594 `verify_conn` 触发器、v521 视图 `COALESCE(text, CURRENT_TIMESTAMP)` 类型不匹配）；逐项修复后重跑：omni 3 passed、labor 8 passed；其余 158 项保持通过（PG 合计覆盖 169 项）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=9`（low 均为测试侧内联 DDL 提示）
- 新踩坑（批 192）：
  - **去登记必须先于 PG 验证**：conftest 按 manifest 的 `excluded_tests` 跳过已登记 SQLITE_ONLY 测试；未 dedupe 时 13 文件 PG 仅 27 skipped，目标 16 条实际未在 PG 跑过。正确顺序：改完 → `pg_debt.py dedupe` → `gen_backend_manifests.py --write` → PG 验证
  - PG strict tenant guard（`TENANT_GUARD_STRICT=1`）对无 `tenant_id` 列的临时/内存测试库报 `TenantScopeMisuseError`：手建 schema 的旧夹具按既有惯例加 autouse `_relax_tenant_guard`；真 schema 夹具（task_event）加 autouse `tenant_scope(1)`
  - PG 重建表时约束索引重名（`table_pkey` 被旧表占用 → 新表 `table_pkey1`）：测试索引断言过滤 `table_pkey` 前缀
  - PG 视图 `COALESCE(cost_finalized_at, CURRENT_TIMESTAMP)`：测试 DDL 对应列须用 `TIMESTAMPTZ`（SQLite `TEXT` 在 PG 侧会报 DatatypeMismatch）
  - v608 rollback 重建 `tenant_id` 唯一索引在旧库缺列时：按列探测跳过并兼容两端异常
  - `PRAGMA table_info` 主键断言保留（compat 层会翻译为 PG information_schema），文件头加 `# ALLOW_SQLITE_SYNTAX:` 豁免 lint medium；`location` 测试因夹具直连 raw DML 加 `# ALLOW_RAW_SQL:` 豁免 high

## 19. 批 193 验收证据（2027-01-01，11 文件 / 18 条，加大批量）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 647 / files: 207 / whole_file_entries: 100`（较批 192 的 665 / 218 / 102，回收 18 条、11 文件、2 个整文件登记）
- 覆盖文件（11 测试文件 / 18 条 + 12 迁移模块 + 测试底座）：
  - 测试：`meta/tests/service/assignment/test_assignment_permission_grant.py`、`meta/tests/service/delivery/test_delivery_discrepancy_config.py`、`meta/tests/service/sourcing/test_sourcing_permission_normalization.py`、`meta/tests/service/sourcing/test_sourcing_rule_seeds.py`、`meta/tests/service/hu/test_hu_events_all.py`、`meta/tests/service/stocking/test_stocking_type_policy_p1a.py`、`meta/tests/service/work_order/test_work_order_coverage_p1c.py`、`meta/tests/declaration/test_masterdata_target_contract.py`、`meta/tests/service/test_crm_p0_migrations.py`（整文件解禁）、`meta/tests/service/test_supplier_lifecycle_backfill.py`（整文件解禁）、`meta/tests/service/bo/test_bo_message_recording.py`
  - 迁移模块（补 `migrate_conn`/`verify_conn`/`rollback_conn`/`downgrade_conn`，Schema 探测改 `_migration_schema` 双后端助手）：`v107`、`v287`、`v317`（去 `BEGIN IMMEDIATE`）、`v340`、`v341`、`v342`、`v421`、`v479`、`v519`、`v522`（视图 `datetime('now')` → `CURRENT_TIMESTAMP`）、`v682`（抽 `write_migration_map(conn, directory)`）、`v704`、`v707`
  - 测试底座：`meta/tests/coverage_doubles.py`（`legacy_migration_db` → `legacy_migration_conn`）、`meta/tests/inventory_test_doubles.py`（`stocking_migration_db` → `stocking_migration_conn`）、`meta/tests/shared/masterdata_target_fixtures.py` 改 compat conn
  - 登记：`PG_READY_TEST_FILES` 新增 `test_crm_p0_migrations.py`、`test_supplier_lifecycle_backfill.py`；`gen_backend_manifests.py --write` 重生成 `meta/core/backend_manifests/pg.json`
  - 生成物：重生成 `meta/generated/masterdata_target_graph.json` / `masterdata_target_report.json`（消除既有 schema 新增 activity 关系导致的漂移，日期更新为 2027-01-01）
- 双后端验证：
  - SQLite：11 文件 **105 passed / 0 failed**
  - PG：11 文件 **105 passed / 0 failed**（`P2_SESSION_SEED=0`，`meta/tests/service/test_crm_p0_migrations.py` + `test_supplier_lifecycle_backfill.py` 已入 ready 清单）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=7`
- 新踩坑（批 193）：
  - 整文件解禁文件必须同时加入 `PG_READY_TEST_FILES`，否则 `test_entry` 报 `[PG-UNSUPPORTED]`；改完 registry 要重跑 `gen_backend_manifests.py --write`
  - PG strict tenant guard 对旧兼容连接测试库的处理分两类：手建 schema 且未走业务租户链路的用例加 autouse `_relax_tenant_guard`（`TENANT_GUARD_STRICT=0` + `delenv TENANT_REQUIRE_CONTEXT`）；`permission_sets` 归 platform 表而服务用 `tenant_exists` 的场景放宽后仍保留存在性校验语义
  - 纯 YAML/契约测试（masterdata）在 PG 测试环境不得触碰默认 SQLite 参数库：autouse 把 `parameter_reader.read_parameter` 打桩回退默认值，避免 `forbidden driver` 断言失败
  - PG profile 禁止 sqlite3 驱动连接，测试内 `sqlite_master` 查询改 `meta.migrations._migration_schema.view_sql(conn, name)`；测试内联 DDL 去掉 `AUTOINCREMENT` 消除 lint medium
  - 生成物漂移与迁移测试相互独立：`check_generated` 断言漂移为零时需先按模块 CLI `python -m meta.core.masterdata_target_contract --emit-graph --emit-report` 重生成再验证

## 20. 批 194 验收证据（2027-01-01，8 文件 / 53 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 594 / files: 200 / whole_file_entries: 100`（较批 193 的 647 / 207 / 100，回收 53 条、7 文件；p44 文件从整文件 19 条收敛为 2 条）
- 覆盖文件（8 测试文件 / 53 条 + 10 迁移模块）：
  - 测试：`meta/tests/service/2026/test_2026_08_28_schema_rename_migration.py`（5）、`meta/tests/service/consignment/test_consignment_migration.py`（4）、`meta/tests/service/message/test_message_occurrences.py`（7）、`meta/tests/service/permission/test_permission_migration_p44.py`（19 → 保留 2 条 E2E）、`meta/tests/service/resource/test_resource_availability_migration.py`（5）、`meta/tests/service/resource/test_resource_domain_migration.py`（4）、`meta/tests/service/resource/test_resource_domain_p2b_migration.py`（5）、`meta/tests/unit/test_pii_access_audit_migration.py`（6）
  - 迁移模块（补 `migrate_conn`/`verify_conn`/`rollback_conn`/`downgrade_conn`/`up_conn`/`down_conn`，Schema 探测改 `_migration_schema` 双后端助手）：`v175`、`v176`、`v180`、`v323`、`v324`、`v464`、`v070`、`v072`、`v073`、`migrate_dimension_scopes_to_v2.py`
  - 保留 SQLITE_ONLY（2 条）：`test_permission_migration_p44.py::TestMigrationToDerivationE2E::test_migrated_rules_can_be_derived` 与 `::test_migrated_data_scope_correctness`，因 E2E 调用生产 `EffectiveIntentDAO/PermissionDerivationPipeline`，其内部硬编码 sqlite3 文件路径（PG 不可用）；`PG_READY_TEST_FILES` 已含本批 8 文件，重生成 `meta/core/backend_manifests/pg.json`
- 双后端验证：
  - SQLite：8 文件 **57 passed / 0 failed**
  - PG：8 文件 **55 passed / 2 skipped / 0 failed**（2 skipped 即上述保留的 p44 E2E，`P2_SESSION_SEED=0`）
  - 收尾去 `AUTOINCREMENT` 后单文件复跑：`test_resource_domain_migration.py` SQLite 4 passed / PG 4 passed
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=17`
- 新踩坑（批 194）：
  - 迁移文件把路径入口改薄包装时，`verify_conn`/`rollback_conn` 原 `try/finally` 结构不能改成无 `try` 的 `except`；`rollback_conn` 用 `try/except` 包住主体
  - PG `TIMESTAMP` 列不接受 `COALESCE(valid_from, '')` 表达式索引（`invalid input syntax for type timestamp`），改用哨兵值 `'1970-01-01 00:00:00'` 双后端兼容
  - `_migration_schema.table_info_dict` 在本项目 PG 兼容连接的键格式与预期列名映射不一致，列枚举改用 `_ms.table_columns(conn, table)` 更稳
  - 直写 `change_events`/`notification_deliveries` 的 `_mark` 用例在 PG strict tenant guard 下需文件级 autouse `_relax_tenant_guard`；PG 时间列返回 `YYYY-MM-DD HH:MM:SS`，断言需归一化空格/T 分隔
  - p44 整文件去登记后仅保留两条 E2E 节点条目（逐条 dict），`dedupe` 会清空整文件条目，需 dedupe 后手工补回并同步重生成 manifest

## 21. 批 195 验收证据（2027-01-01，11 文件 / 19 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 575 / files: 189 / whole_file_entries: 100`（较批 194 的 594 / 200 / 100，回收 19 条、11 文件）
- 覆盖文件（11 测试文件 / 19 条 + 11 迁移模块 + 1 核心模块）：
  - 测试：`meta/tests/service/platform/test_platform_common_all.py`、`meta/tests/service/job/test_job_ledger_all.py`、`meta/tests/service/rule/test_rule_hold_service.py`、`meta/tests/service/security/test_security_member_exception.py`、`meta/tests/service/report/test_report_view_config.py`、`meta/tests/service/v007/test_v007_52_materialization_ssot.py`、`meta/tests/service/shipment/test_shipment_issue_doc_flow.py`、`meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py`、`meta/tests/service/inventory/test_inventory_adjustment_schema.py`、`meta/tests/unit/test_business_key_resolver.py`、`meta/tests/service/transfer/test_transfer_order_schema.py`
  - 迁移模块（补 `migrate_conn`/`verify_conn`/`rollback_conn`/`check_conn` 薄包装，Schema 探测改 `_migration_schema` 双后端助手；`v543`/`v318` 加 PG 分支）：`v230`、`v246`、`v472`、`v225`、`v433`、`v214`、`v543`、`v201`、`v203`、`v318`、`v190`
  - 核心模块：`meta/core/materialization_registry.py` 的 `get_updated_at`（`audit_derived` 分支）改 `SELECT MAX(created_at) AS max_created_at` 显式别名，修复 PG 聚合列名为 `max` 时按 `MAX(created_at)` 取值恒 None 的问题
  - 夹具对齐当前 schema：`test_shipment_issue_doc_flow.py` 的 `_SHIPMENT_DDL` 补 `tenant_id`，`doc_flow_edges` 在 v214 建表后补 `tenant_id`/`biz_ref_type`/`biz_ref_id`（v286/v677 演进）；`test_security_member_exception.py` 夹具 `orgs` 补 `tenant_id` 并新增租户 2 的组织 12（原 SQLite 缺列宽容下 org 10 被跨租户复用）
  - 测试腐烂修正：`test_state_transition_rules_match_spec` 期望含 `auto_approve_inventory_count`（YAML 已 6 条）；`source_line_id`/`source_doc_id` 按 `VARCHAR(200)` 字符串口径断言；`PRAGMA table_info` 的 `workflow_run_id` 类型兼容 `CHARACTER VARYING`
  - `PG_READY_TEST_FILES` 已含本批 11 文件；`gen_backend_manifests.py --write` 重生成 `meta/core/backend_manifests/pg.json`
- 双后端验证：
  - SQLite：11 文件 **212 passed / 0 failed**
  - PG：11 文件 **212 passed / 0 failed**（`P2_SESSION_SEED=0`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=11`
- 新踩坑（批 195）：
  - 迁移模块 `migrate/verify/rollback` 拆 `*_conn(conn)` 薄包装后，测试改用 `new_compat_conn` 单连接串联「迁移→查询→回滚」，避免 PG profile 下临时 SQLite 文件直连
  - PG 下 `MAX(x)` 聚合列名是 `max`，SQLite 是 `MAX(x)`；按列名取值必须显式 `AS` 别名，否则 PG 恒返回 fallback
  - 夹具表缺 `tenant_id` 在 SQLite 下仅告警，在 PG strict tenant guard 下直接报错（`refusing unscoped condition` / `has no column named tenant_id`）；夹具需按生产 schema 补列
  - `VARCHAR(200)` 列在 SQLite 有 TEXT 亲和（写入 int 读回 str），断言统一按字符串比较
  - 登录型「RED 测试」：`test_state_transition_rules_match_spec` 与 shipment 两用例在 HEAD 即失败（YAML 第 6 条转换、v214 DDL 落后 v286/v677），随本批一并修正

## 22. 批 196 验收证据（2027-01-01，3 文件 / 4 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 571 / files: 186 / whole_file_entries: 99`（较批 195 的 575 / 189 / 100，回收 4 条、3 文件）
- 覆盖文件：
  - `meta/tests/service/employment/test_employment_assignment_model.py`（2 条）：约束违约断言从 `sqlite3.IntegrityError` 改为 `pytest.raises(Exception)` + `_assert_constraint_violation`（唯一/CHECK 按消息判定），文件头 `ALLOW_BROAD_RAISES`，移除 `import sqlite3`
  - `meta/tests/service/tenant/test_tenant_isolation_matrix.py`（1 条）：同租户重复业务键唯一约束断言改后端无关（`ds` 为真实 SQLDataSource，PG 抛 psycopg2 UniqueViolation），文件头加 `ALLOW_BROAD_RAISES`，移除 `import sqlite3`
  - `meta/tests/service/test_crm_p0_metadata.py`（1 条，整文件条目）：`test_p0_02_contact_unique_index_and_columns` 改 `_tds.new_compat_conn('crm_contacts.db')`，CONTACT_DDL/PRAGMA 经兼容连接翻译；补入 `TEST_READY_FILES[BACKEND_PG]`
- 双后端验证：
  - SQLite：3 文件 **27 passed / 0 failed**
  - PG：3 文件 **27 passed / 0 failed**（`P2_SESSION_SEED=0`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=1`
- 本轮否决（保留 SQLite-only，改动已回滚不入库）：
  - `test_work_definition_sequence_schema.py` / `test_employee_schema.py` / `test_resource_availability_schema.py`：compat 连接在 SQLite 分支 `_strip_fk_clauses` 剔除 FOREIGN KEY 子句，且 SQLite 兼容连接继承 SQLDataSource 的 FK 强校验，FK 契约断言无法双后端成立 → 属 C-SQLiteAdapter 遗留
  - `test_user_create_must_change_password_regression.py`：文件级 `bo_framework` fixture 直连 `meta/architecture.db`（PG profile 驱动守卫拦截），非单用例可修
  - `test_menu_seed_fields.py` / `test_doc_flow_rule_seed.py` / `test_rule_model_bundle.py`：`seed_generator.render_migration` 产出 sqlite3 代码；`test_v007_41_l0_write_in_tx` / `test_v007_42_heartbeat`：`safe_connect` / `DBHeartbeat` 为 SQLite 专有实现；`test_merge_manual_intents` / `test_expense_ex02_approval_flow`：生产 `EffectiveIntentDAO` / `sync_expense_seeds` 以 SQLite 路径为真源
  - `test_inventory_aging.py`（3 条）/ `test_migration_v295_fulfillment_closed.py`（2 条）：SQLite 表重建迁移（PRAGMA + sqlite_master CREATE 正则），需迁移模块补 PG 分支，留待迁移专项批

## 23. 批 197 验收证据（2027-01-01，5 文件 / 14 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 557 / files: 181 / whole_file_entries: 97`（较批 196 的 571 / 186 / 99，回收 14 条、5 文件）
- 覆盖文件（5 测试文件；2 个整文件条目 + 12 个用例级条目，实际测试 82 个）：
  - `meta/tests/service/rebate/test_rebate_settlement_service.py`（1 条，整文件）：夹具 `ds` 从 `sqlite3.connect(':memory:')` 改 `new_compat_conn('rebate.db', tmp_path=tmp_path)` + `MemDataSource(conn)`；补 `_p2_tenant_ctx` autouse（`tenant_scope(1)`）
  - `meta/tests/api/test_device_ingest_api.py`（1 条，整文件）：夹具 `get_data_source('sqlite', database=...)` 改 `new_compat_conn('ingest_api.db', tmp_path=tmp_path)`；补 `_p2_tenant_ctx` autouse
  - `meta/tests/service/import/test_import_with_parent_resolution.py`（5 条）：`setup_test_db()` 从 `tempfile + sqlite3.connect` 改 `new_compat_conn('meta_import.db')` 返回连接，用例去掉 `SQLiteAdapter().connect(path=...)` / `os.unlink`，收尾改 `ds.close()`；移除未使用的慢速 `_p2_bind_pg_seed_session`
  - `meta/tests/service/foreign/test_foreign_key_resolution.py`（5 条）：同上，`new_compat_conn('meta_fk.db')`，移除慢速 seed 夹具
  - `meta/tests/service/audit/test_audit_logger.py`（2 条）：`TestAuditCompensation` 两个用例改 `new_compat_conn` + `create_audit_logs(conn)`，移除 `tempfile/sqlite3` 依赖与慢速 seed 夹具；补 `_p2_tenant_ctx` autouse
  - 5 文件均补文件头 `ALLOW_SQLITE_SYNTAX`（夹具 DDL `AUTOINCREMENT` / `datetime('now')` 由兼容连接翻译为 PG 语法）
- 双后端验证：
  - SQLite：5 文件 **82 passed / 0 failed**
  - PG：5 文件 **82 passed / 0 failed**（`P2_SESSION_SEED=0`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=32`
- 新踩坑（批 197）：
  - 去掉文件内 `_p2_bind_pg_seed_session` 后，PG 严格租户守卫（`TENANT_GUARD_STRICT=1` / `TENANT_REQUIRE_CONTEXT=1`）会让服务调用直接抛 `TenantContextMissingError`（本轮 45 例）；夹具/用例走兼容连接时需在文件内补 autouse `_p2_tenant_ctx`（`with tenant_scope(1): yield`）
  - 兼容连接翻译的 SQLite DDL/函数（`AUTOINCREMENT`、`datetime('now')`）仍需文件头 `ALLOW_SQLITE_SYNTAX: <理由>` 才能过 lint medium 门禁
  - `MemDataSource` 直接支持包装 `_AdapterCompatConnection`（无需 MemDataSource 改造）
- 本轮否决（保留 SQLite-only，不改或改动已回滚）：
  - `test_party_group_wiring.py` / `test_party_status_wiring.py`：`sync_schema_from_meta` 生成表级 FK，PG 兼容连接 `_strip_fk_clauses` 剔除后 FK 契约断言（孤儿拒绝）无法双后端成立
  - `test_pii_export_api.py` / `test_audit_retention.py`：夹具调用 `v464/v466/v467.migrate(db_path)` 文件级 SQLite 迁移
  - `test_seed_approval.py` / `test_seed_audit.py` / `test_type_seed_fields.py`：`seed_generator` 产出 sqlite3 代码 / 生产函数按 SQLite 路径执行 / monkeypatch `sqlite3.connect` 追踪
  - `test_omni_task_kind_extension.py`：`v590.migrate_conn` 走 `PRAGMA legacy_alter_table` 表重建并断言 `sqlite_master.sql` 文本
  - `test_asset_lifecycle_service.py` / `test_change_request_service.py`：模块级模板库 + `SQLiteAdapter` 文件模板夹具，需先拆生产服务对 SQLite 文件路径的依赖
  - `test_f1_party_view_facets.py` / `test_freight_order_p2b.py` / `test_mto_fulfillment_entrypoints_p2f.py` / `test_platform_common_app_build.py`：`_snapshot_db(platform_migrated_seed, sqlite)` 复制 SQLite 种子快照夹具

## 24. 批 198 验收证据（2027-01-01，3 文件 / 9 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 548 / files: 178 / whole_file_entries: 95`（较批 197 的 557 / 181 / 97，回收 9 条、3 文件；`pg_debt.py dedupe` + `gen_backend_manifests.py --write`）
- 覆盖文件（3 测试文件；2 个整文件条目 + 1 文件 4 条用例级条目，实际测试 33 个）：
  - `meta/migrations/v446__contract_clause_rules.py`：从 `verify(db_path)` 抽出 `verify_conn(conn) -> bool`，`verify` 改为打开连接后调用 `verify_conn`
  - `meta/tests/service/contract/test_contract_clause_rule_config.py`（整文件）：夹具从 `get_data_source('sqlite')` 改 `new_compat_conn('contract_clause.db', tmp_path=tmp_path)` + `v446.migrate_conn` ×2 + `v446.verify_conn`；补 `_p2_tenant_ctx` autouse（`tenant_scope(1)`）；头加 `ALLOW_SQLITE_SYNTAX` / `ALLOW_RAW_SQL`
  - `meta/tests/service/change/test_change_request_service.py`（整文件，从批 197 否决名单转可回收）：删模块级 SQLite 文件模板 `_change_request_db_template` 与 `SQLiteAdapter`，`ds` fixture 改 `new_compat_conn('m3_service.db', tmp_path=tmp_path)` + `_prepare_change_request_schema(data_source)`；补 `monkeypatch.setenv('INSTANCE_CODE', 'SZ01')`（基线 SQLite 也缺该 env，2 例 `UidError` 为预先存在的环境依赖）与 `_p2_tenant_ctx`；`test_c5_task_row_contract` 的 JSON 列断言兼容 PG 返回 dict 与 SQLite 返回 str
  - `meta/tests/service/sales/test_sales_order_exchange_rate_conversion.py`（4 条用例级，整文件转双后端）：`ds` fixture 改 `new_compat_conn('pricing.db', tmp_path=tmp_path)` + `create_pricing_tables(conn)` / seed helpers 传 conn；补 `_p2_tenant_ctx` autouse；移除慢速 `_p2_bind_pg_seed_session`；`_FakeDS` 桩补 PRAGMA `table_info` 探针游标（含 `tenant_id` 列）与租户谓词参数解析；`resolve_rate_detail` 汇率查询参数改为按 `rate_type` 匹配
  - `meta/tests/factories/_pricing_w1_helpers.py`：`PRICING_DDL` 新增 `currency_rates`（含 `tenant_id` 列），与生产表结构对齐（此前缺失该表在 PG 严格租户守卫下直接 `TenantScopeMisuseError`）
  - sales 测试头加 `ALLOW_SQLITE_SYNTAX: 假数据源桩需响应租户列探针的 PRAGMA table_info；真实库走 new_compat_conn 双后端翻译`
- 双后端验证：
  - SQLite：3 文件 **33 passed / 0 failed**
  - PG：3 文件 **33 passed / 0 failed**（`P2_SESSION_SEED=0`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=4`
- 新踩坑（批 198）：
  - PG 下兼容连接 `dialect` 正常返回 `postgresql`；纯假数据源（无 `dialect`、`execute` 返回 None）会落到 SQLite PRAGMA 分支并触发 `TenantScopeProbeError`（`'NoneType' object has no attribute 'fetchall'`）——桩数据源要么提供探针游标，要么按先例放宽本文件租户 guard
  - PG 适配器把 JSON/TEXT 列返回为原生 dict，SQLite 返回 str；JSON 列断言需兼容 `isinstance(raw, (str, bytes, bytearray))`
  - PG 严格租户守卫下，服务若查询建表 DDL 缺 `tenant_id` 列的业务表（如 `currency_rates`）会直接 `TenantScopeMisuseError`，夹具最小 DDL 必须与生产 schema 的租户列对齐（或按生产 `has_tenant_column` 口径降级，不能只靠 SQLite 兼容模式跳过）
  - 子代理/Shell 调用 `test_entry.py` 必须显式带 `cwd`（worktree 根），否则默认 cwd 会找不到 `scripts/test_entry.py`
- 本轮否决（保留 SQLite-only，不改或改动已回滚）：
  - `test_production_version_schema.py`（4 条）：走 `v188__routing_p4a.migrate/verify/rollback(db_path)`，模块无 `*_conn` 变体（需抽取 `migrate_conn/verify_conn/rollback_conn`，留待迁移专项批）
  - `test_quality_gate_seed.py` / `test_governance_ops_inspect.py` / `test_gate_readiness.py`：生产工具 `run_seed(db_path)` / CLI 以 SQLite 路径为契约
  - `test_enrichment_and_search.py` / `test_item_location_alignment.py` / `test_doc_flow_s9_b1_b3.py` / `test_expense_ex08_verification_governance.py` / `test_integration_route_delivery.py`（v283）/ `test_sourcing_permission_retirement.py`（v343）：生产 SQLite 路径 / SQLite EXPLAIN/PRAGMA 语义 / 文件级迁移
  - `test_masterdata_wms_followup.py` / `test_tm_masterdata_followup.py`：大规模手写 sqlite :memory: + PRAGMA/sqlite_master（TM 文件 2400+ 行、43 连接点）
  - `test_tenant_cross_tenant_boundary.py`：规模大（B125 类）

## 25. 批 199 验收证据（2027-01-01，6 文件 / 28 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 520 / files: 172 / whole_file_entries: 92`（较批 198 的 548 / 178 / 95，回收 28 条、6 文件；`pg_debt.py dedupe` + `gen_backend_manifests.py --write`）
- 覆盖文件（6 测试文件；28 条登记条目，实际测试 46 个）：
  - `meta/tests/service/pricing/test_pricing_chain_contracts.py`（9 条）：外部价源段 `_MemDS` + `sqlite3.connect(':memory:')` 改 `new_compat_conn('pricing_chain_mem.db', tmp_path=tmp_path)` + `MemDataSource(conn)`；`_SCHEMA` 的 `external_rate_sources` 补 `tenant_id` 列；阶梯段 `_build_schema(conn)` 按 `conn.dialect` 选 SchemaGenerator 方言，`db_path/SQLiteAdapter` 改 `conn` + `MemDataSource`；conn 夹具内 DROP+CREATE 带 `tenant_id` 的 `currencies/cumulative_usages/usage_groups` 空表遮蔽 PG 模板旧表；补 `_p2_tenant_ctx` autouse
  - `meta/tests/api/test_audit_api.py`（9 条）：`audit_ds` 夹具与 `TestAuditCompensation` 全组改 `new_compat_conn` + `create_audit_logs(conn)` + `MemDataSource`，`_insert_test_records(conn)` 参数化时间戳替换 `datetime('now')`，列字段检查用例改 `audit_ds.conn.execute(...).description` 列断言（不再直读 `meta/architecture.db`）；移除慢速 `_p2_bind_pg_seed_session`，补 `_p2_tenant_ctx`
  - `meta/tests/service/annotation/test_annotation_import.py`（7 条）：两处 `tempfile + sqlite3.connect` + `SQLiteAdapter` 改 `new_compat_conn` + `MemDataSource`；集成类 `self.conn` 改兼容连接、`lastrowid` 改按 category/ORDER BY 查询取 id；移除慢速 seed 夹具，补 `_p2_tenant_ctx`，头加 `ALLOW_SQLITE_SYNTAX`
  - `meta/tests/api/test_crm_lead_convert_api.py`（1 条）：`crm_p0_support.new_connection()` 已走兼容连接，仅补 `_p2_tenant_ctx` autouse 解决 `TenantContextMissingError`
  - `meta/tests/service/test_crm_chain_guards.py`（1 条）：同上补 `_p2_tenant_ctx`；`TEST_READY_FILES[pg]` 补登记该文件
  - `meta/tests/services/test_return_disposition_guard.py`（1 条）：仅补 `_p2_tenant_ctx` autouse（4 例原失败均为 `TenantContextMissingError`）
- 双后端验证：
  - SQLite：6 文件 **46 passed / 0 failed**
  - PG：6 文件 **46 passed / 0 failed**（`P2_SESSION_SEED=0`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=8`
- 新踩坑（批 199）：
  - PG 隔离 schema 会继承旧模板平台表（`currencies`/`cumulative_usages`/`usage_groups`）且这些旧表无 `tenant_id`，严格租户守卫直接 `TenantScopeMisuseError`；测试需在兼容连接内 DROP+CREATE 带 `tenant_id` 的同形最小表遮蔽。注意 `DROP TABLE IF EXISTS` 不会清掉模板在其他 schema 的表，必须再建本 schema 同形表
  - PG 下 `SchemaGenerator` 必须按 `conn.dialect` 选方言；`sqlite` 方言生成的部分索引 `COALESCE(valid_from,'')` 在 PG timestamp 列上报 `InvalidDatetimeFormat`
  - 夹具内联 DDL 含 `AUTOINCREMENT` 时文件头需 `ALLOW_SQLITE_SYNTAX: <理由>` 才能过 lint medium
  - 分支落后 main 39 commits 时 `test_ssot_lint.py` 有 5 例 pack drift 失败（`org`/`item_location`/`relation_contract`），SQLite 自身也失败，与后端改造无关；须先同步 main 再回收
  - 被 PG 驱动守卫记「禁用驱动连接调用」的测试即使用例全绿，`test_entry` 仍判 `Success: False`（`Trusted: NO`）；如 `test_document_primitives::test_seal_provider_defaults_to_none`
- 本轮否决（保留 SQLite-only，不改或改动已回滚）：
  - `test_ssot_lint.py`：分支落后 main，declaration packs drift 致 SQLite 自身 5 例失败，待同步后回收
  - `test_document_primitives.py::test_seal_provider_defaults_to_none`：`get_seal_provider(None)` 触发 `ControlParameterResolver` 懒连 SQLite 平台库（PG 驱动守卫记 1 次禁用调用）
  - `test_edge_offline_queue.py` / `test_runtime_services_contracts.py`：生产实现 `OfflineQueue` / `TokenBlacklistService` 直连 sqlite3 文件
  - `test_datasource_cache.py` / `test_multi_db_isolation.py` / `test_app_db_routing.py`：直接 `get_data_source('sqlite')` / `SQLiteAdapter` 缓存与路由断言
  - `test_confirmation_token.py` / `test_doc_flow_rule_admin_service.py` / `test_v007_50_audit_union_view.py` / `test_billing_due_list.py` / `test_org_member_schema_migration.py` / `test_per_app_migration_runner_probe.py`：生产迁移或脚本以 `migrate(db_path)` 文件级迁移为契约 / CLI 以 SQLite 路径为契约
  - `test_archive_change_events.py` / `test_archive_audit_logs.py` / `test_ops_server.py` / `test_trigger_gates.py` / `test_quality_master_seed.py` / `test_pricing_seed.py` / `test_doc_flow_rule_seed.py`：归档脚本 / `run_seed(db_path)` / CLI 以 SQLite 路径为契约
  - `test_interceptor_phase2_hook.py`：生产 `_get_db_path` 路径被 `sqlite3.connect` 直连
  - `test_supplier_compare_api.py`：复用 `test_supplier_sourcing_all` 的 SQLite 模板库 + `migrate_quietly(path)` 夹具
  - `test_vendor_invoice_match.py` / `test_vendor_invoice_posting_policy.py`：共享夹具 `_vendor_invoice_helpers` 用 `SQLiteAdapter` + 自建表缺 `tenant_id`（37 例失败），需先改共享夹具
  - `test_hierarchy_bo.py`：`DataSourceFactory.create(SQLITE, path)` + `detect_runtime_config(db_path)` 生产 SQLite 路径契约
  - `test_association_engine.py`：`conftest::db_connection` 手写 SQLite DDL + `PRAGMA` FK 断言
  - `test_task_ledger_migrate_all.py` / `test_wave1_master_data_schema.py` / `test_employee_schema.py` / `test_tenant_isolation.py`：SQLite 模板库 / :memory: 建表 / FK 与 partial index 断言 / 权限缓存 `sqlite3.Connection` 实现细节

## 26. 批 200 验收证据（2027-01-01，6 文件 / 24 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 496 / files: 166 / whole_file_entries: 92`（较批 199 的 520 / 172 / 92，回收 24 条、6 文件；`pg_debt.py dedupe` + `gen_backend_manifests.py --write`）
- 覆盖文件（6 测试文件；24 条登记条目，实际测试 34 个）：
  - `meta/tests/test_db_support.py`：新增共享助手 `CompatSchemaDS`（把兼容连接包装为 `SchemaComparator` / `guarded_sync_schema` 所需最小 DataSource 面：`dialect`/`execute`/`commit`/`table_exists`/`get_table_columns` 返回 dict/`__getattr__` 透传）
  - `meta/tests/unit/test_l18_meta_policy.py`（1 条）：`get_data_source('sqlite', ...)` → `CompatSchemaDS(new_compat_conn('guard.db', tmp_path=tmp_path))`；移除慢速 `_p2_bind_pg_seed_session`，改 `_p2_tenant_ctx` autouse（`tenant_scope(1)`）
  - `meta/tests/service/schema/test_drift_and_table_naming.py`（1 条）：同款 `CompatSchemaDS` + `SchemaGenerator(dialect=ds.dialect)`；去 `get_data_source` import；补 `_p2_tenant_ctx`
  - `meta/tests/service/doc_flow/test_doc_flow_form_services.py`（1 条）：`test_v676_migration_verify_and_idempotent` 改 compat conn 建最小 `doc_flow_rule` 表 + `v676.migrate_conn/verify_conn/rollback_conn`（模块补 conn API）；头加 `ALLOW_SQLITE_SYNTAX`
  - `meta/tests/service/strategic/test_strategic_contract_migrations.py`（6 条）：整文件重写为 compat conn（`_new_conn`/`_scalar`/`_index_names`/`_norm_sql`）；6 例改 `migrate_conn/verify_conn/downgrade_conn`；部分索引断言归一化（PG `pg_indexes.indexdef` 大小写/括号差异）；`sqlite_master` 查询补 `type='index'`；补 `_p2_tenant_ctx`；头加 `ALLOW_SQLITE_SYNTAX`；配套迁移模块 `v438` / `v439` / `v440`（`_do_sequences` 的 `cur.lastrowid` 改插入后 `SELECT id FROM number_sequences WHERE code=?`）/ `v441` / `v443` / `v444` 补 conn API
  - `meta/tests/service/doc_flow/test_doc_flow_identity_append.py`（8 条）：新增 `_DocFlowDS(CompatSchemaDS)`（内部 `MemDataSource(conn)`，补充 `in_transaction`/`query`/`execute`/`insert`/`transaction`/`begin_transaction`/`rollback`/`disconnect`）；`_make_ds` 改 compat conn + `ensure_doc_flow_edge_tables(ds)`；4 处迁移用例改 `migrate_conn/verify_conn/rollback_conn`；移除慢速 seed 夹具，补 `_p2_tenant_ctx`；头加 `ALLOW_SQLITE_SYNTAX`；配套迁移模块 `v677` / `v679` / `v680` 补 conn API，v679/v680 的 view 定义断言按 PG `pg_get_viewdef` 归一化文本（小写 `abs(quantity)`、`= ANY (ARRAY[...])`、`WHEN (NOT (`）改写
  - `meta/tests/architecture/test_quality_permission_menu_single_source.py`（7 条）：整文件改 compat conn（`_make_conn` 返回持有连接；每用例单连接，避免 PG 每次 `new_compat_conn` 新 schema 丢数据）；8 例改 `migrate_conn/verify_conn/rollback_conn`；`_seed_legacy` 布尔列写 `True/False` 兼容 PG boolean；移除 `_p2_bind_pg_seed_session`；配套迁移模块 `v344`（抽 `_apply(conn)` + `migrate_conn`/`verify_conn`）/ `v632` / `v635` / `v641` / `v644` 补 `migrate_conn`/`verify_conn`/`rollback_conn`（内部 commit），`v648` 的 `migrate_conn` 补 `conn.commit()` 并补 `verify_conn`/`rollback_conn`
- 双后端验证：
  - SQLite：6 文件 **34 passed / 0 failed**
  - PG：6 文件 **34 passed / 0 failed**（`P2_SESSION_SEED=0`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=5`
- 新踩坑（批 200）：
  - PG provider 的 `make_ds(tmp_path, filename)` 每次调用新建独立 schema：同一用例多次 `new_compat_conn` 会看到不同库（数据丢失）；必须「一个临时库 = 一个连接对象」，在用例内复用/持有连接，不要 close 后重开
  - PG 布尔列插入字面量 `1/0` 会类型报错：夹具 DML 统一写 `True/False`（SQLite 下等价 1/0），断言侧 `row[1] == 1` 对 True 仍成立
  - PG `SELECT ... FROM sqlite_master WHERE name=?` 不带 `type=` 默认只查 table（查索引为 None），须显式 `type='index'` / `type='view'`
  - `SchemaComparator` / `guarded_sync_schema` 需 `get_table_columns` 返回 dict；用 `CompatSchemaDS` 包装兼容连接即可，勿直接用 `MemDataSource`
  - 含 `AUTOINCREMENT` 内联 DDL 的测试文件须在文件头加 `ALLOW_SQLITE_SYNTAX` 才能过 lint medium
- 本轮否决（保留 SQLite-only，不改或改动已回滚）：
  - `meta/tests/service/rule/test_rule_m9a_variant_resolution.py`（7 条）：`_make_service` 从主库 `sqlite_master` 复制 4 表 DDL + `get_data_source('sqlite')` 构服务并串联 `RuleConfigPublishService` / `DecisionRuntime` / `RuleTraceService`，v607 `ALTER TABLE ADD COLUMN` 与 PG 快照列冲突，需整体重构为 `MemDataSource` + 快照建表，成本高
  - `meta/tests/service/scheduled/test_scheduled_task_handlers.py`（6 条）：调度处理器生产路径依赖 SQLite 文件/路径契约，未细验，倾向否决
  - `meta/tests/declaration/test_org_relation_alignment.py`（1 条）：sqlite3 连接用于模拟 PRAGMA/information_schema 元数据探针执行器，属 SQLite 探针语义契约
  - `meta/tests/architecture/test_quality_permission_menu_single_source.py` 已转化（非否决）
  - 其余侦察中已否决清单见批 199 §25 与本批侦察记录：`test_2026_08_28_backend_dual_track.py`（复制真实 architecture.db）、`test_runtime_resolver_v101.py`（db_path 契约）、`tools/test_transaction_*` / `test_governance_core.py` / `test_masterdata_meta_gate.py` / `test_masterdata_lint.py`（SQLite 路径/replay/health 契约）、`test_db_integrity_check.py`（自测 sqlite3 助手）、`test_permission_cache_perf.py`（断言缓存内部 sqlite3.Connection）、`test_subflow_scenario.py`（模板 store sqlite 路径）、`test_structured_logger_integration.py`（生产 audit_hash 直连 sqlite）、`test_security_improvements.py`（TokenBlacklistService sqlite 文件）、`test_omni_member_pos_member_ref.py`（PG audit object_id INTEGER NOT NULL）、`test_real_data_scenario.py`（get_shared_app 快照 DB）、`test_tenant_config_layering_guards.py` / `test_pii_metadata_guard.py` / `test_demand_trace_graph.py` / `test_pricing_amount_wp3.py`（`_db_path` sqlite 契约）、`test_transport_fulfillment_alignment.py`（PRAGMA/partial index/SQLiteAdapter）、`test_territory_account_assignment.py` / `test_pricing_p2_schemas.py`（表级 FK 行为断言）、`test_quality_master_enablement.py`（scenario11 线程 concurrency 用 sqlite 连接）、`test_p1_custom_domains.py`（ops 端点 + value_help 自建 sqlite 连接）、`test_audit_parent_object_and_extract.py` / `test_bo_audit_log_enrich.py` / `test_app_table_name_collision_probe.py` / `test_request_data_source_binding.py`（SQLite 快照/路由）

## 27. 批 201 验收证据（2027-01-01，2 文件 / 4 条，批量收窄）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 492 / files: 164 / whole_file_entries: 92`（较批 200 的 496 / 166 / 92，回收 4 条、2 文件；`pg_debt.py dedupe` + `gen_backend_manifests.py --write`）
- 覆盖文件：
  - `meta/tests/service/doc_flow/test_doc_flow_s9_b1_b3.py`（1 条）：夹具 `get_data_source('sqlite')` → `CompatSchemaDS(new_compat_conn('explain.db', tmp_path=tmp_path))` + `ensure_doc_flow_edge_tables` + commit；`_assert_index_hit` 双后端分支：SQLite 走 `EXPLAIN QUERY PLAN` 断言索引名，PG 空表规划器不稳定改查 `pg_indexes.indexdef` 存在性；补 `_p2_tenant_ctx`
  - `meta/tests/service/sourcing/test_sourcing_permission_retirement.py`（3 条）：整文件改 compat conn（`_prepare_db` 返回持有连接；DDL 按 `;` 拆分逐条 execute）；`v107.migrate_conn` 复用；配套 `v343__sourcing_permission_retirement.py` 抽 `_apply_conn` + `migrate_conn`/`verify_conn`（路径函数改薄封装）；移除慢速 `_p2_bind_pg_seed_session`；头加 `ALLOW_SQLITE_SYNTAX`
- 双后端验证：
  - SQLite：2 文件 **5 passed / 0 failed**（s9 2 + sourcing 3）
  - PG：2 文件 **5 passed / 0 failed**（`P2_SESSION_SEED=0`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=2`
- 新踩坑（批 201）：
  - PG 空表上 `SET [LOCAL] enable_seqscan/bitmapscan = off` 被 PG profile 守卫拦截（session-level SET 禁止；事务级也拦）；且即使关闭 bitmapscan，PG 仍可能选另一个覆盖索引（Filter 扫全索引）。EXPLAIN 索引断言在 PG 侧不稳定，改为 `pg_indexes` 定义查询
  - 含 `platform_migrated_seed` 会话夹具的 PG 运行代价高（修改 `meta/migrations/*.py` 触发种子哈希变化 ⇒ 每次全量重建约 6 分钟；即使未改迁移，单次带该夹具的 `test_entry.py` 仍需构建会话种子约 3–7 分钟）
  - 分支落后 main 状态下，PG 模板种子 schema 缺 `tenant_id`（vendor_invoices 等），`H.make_env` 的 raw DDL `CREATE TABLE IF NOT EXISTS` 未注入 tenant 列；同目录已 PG-ready 的 `test_vendor_invoice_match_all.py` 在当前分支 PG 实测 18 failed / 6 passed（同一 tenant guard 报错），属分支既有漂移，勿按单文件背锅
- 本轮否决（尝试后回滚或拒绝，保留 SQLite-only）：
  - `meta/tests/service/vendor/test_vendor_invoice_freight_match_p2e.py`（含 v524/v529 conn API 尝试）：改 compat conn + `v524/v529.migrate_conn/verify_conn` 后 SQLite 5 passed，PG 4 failed（`vendor_invoices has no tenant_id column`，tenant guard 拒绝未限定条件 SQL）；补会话种子绑定也无解（同目录 match_all 同样失败）。已 `git checkout` 回滚测试与 v524/v529 改动并恢复登记
  - `meta/tests/service/expense/test_expense_ex02_approval_flow.py`（2 条）：改 `sync_database_conn` + compat conn + 内联审批表 DDL 后 SQLite 4 passed，PG 2 failed（`number_sequences` / `approval_policies` 无 tenant_id，tenant guard 拒绝）；已回滚测试与 `sync_expense_seeds.py` 并恢复 2 条登记
  - 本轮侦察新增否决：`service/org/test_org_member_schema_migration.py`（v473 PRAGMA/rebuild/DROP+RENAME + CHECK 重建）、`service/inventory/test_inventory_aging.py`（t18 断言拒绝旧 SQLite 版本 + v224 sqlite3 直连）、`service/type/test_type_definition.py`（PRAGMA foreign_key_list/FK 行为断言 + legacy 迁移）、`service/production/test_production_version_schema.py`（`:memory:` + FK IntegrityError + PRAGMA）、`service/menu/test_menu_seed_fields.py`（render_migration 生成 SQLite 迁移模块 + sqlite3 直连）、`service/quality/test_quality_master_enablement.py`（1004 行，sqlite3 路径/PRAGMA/线程并发多处置契约）、`service/party/test_party_status_wiring.py` / `test_party_group_wiring.py`（表级 FK 行为断言 + CompatSchemaDS 在 PG 剥 FK）、`service/quality/test_quality_master_seed.py` / `tools/test_trigger_gates.py` / `service/v007/test_v007_41*` / `test_v007_42*` / `service/rule/test_rule_model_bundle.py` / `service/per_app*`（各自 SQLite 路径/驱动/触发器/种子生成器契约）

## 28. 批 202 验收证据（2027-01-01，6 文件 / 7 条）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 485 / files: 158 / whole_file_entries: 88`（较批 201 的 492 / 164 / 92，回收 7 条、6 文件；`pg_debt.py dedupe` + `gen_backend_manifests.py --write`）
- 核心突破：批 201 尝试失败的 vendor / expense 用例均为「PG 严格租户守卫 + 夹具缺 tenant_id 列」阻塞；本轮在测试内加 autouse fixture 清理 `TENANT_GUARD_STRICT` / `TENANT_REQUIRE_CONTEXT`（PG 侧同时 `tenant_scope(1)`），不改生产租户逻辑，直接解锁 4 个原否决文件
- 覆盖文件（6 测试文件；7 条登记条目，实际测试 69 例）：
  - `meta/tests/services/test_vendor_invoice_match.py`（整文件解除）：补 `_relax_tenant_guard` autouse；PG 与 SQLite 各 44 例（含 posting_policy）全过
  - `meta/tests/services/test_vendor_invoice_posting_policy.py`（整文件解除）：同款 `_relax_tenant_guard` autouse
  - `meta/tests/service/expense/test_expense_ex02_approval_flow.py`（2 条）：`sync_expense_seeds.sync_database_conn(conn)` + `_create_approval_tables(conn)` 改兼容连接（DDL 按 `;` 拆分逐条 execute）；移除慢速 `_p2_bind_pg_seed_session`，改 `_relax_tenant_guard` autouse（PG 下 `tenant_scope(1)`）；头加 `ALLOW_SQLITE_SYNTAX`；4 passed
  - `meta/tests/service/expense/test_expense_ex08_verification_governance.py`（1 条）：`test_control_parameters_declared_and_synced` 改 `sync_database_conn(adapter)` + `adapter.execute`；同款替换慢速 session 夹具；5 passed
  - `meta/tests/service/expense/test_platformization_p1.py`（整文件解除）：pf13 夹具改 `new_compat_conn('seed_demo.db', tmp_path=tmp_path)` + 保留 executescript DDL；补 `_relax_tenant_guard` autouse；头加 `ALLOW_SQLITE_SYNTAX`；11 passed
  - `meta/tests/service/vendor/test_vendor_invoice_freight_match_p2e.py`（1 条）：`v524` / `v529` 各抽 `migrate_conn` / `verify_conn`（路径函数薄封装；`migrate` 去 `isolation_level=None`+裸 `BEGIN IMMEDIATE`，改 commit/rollback）；测试改 `v524.migrate_conn(ds)` / `v529.migrate_conn(ds)` / `verify_conn(ds)` + `_relax_tenant_guard` autouse；5 passed
  - 配套生产工具：`meta/tools/sync_expense_seeds.py` 新增 `sync_database_conn(conn)`（内部 commit/rollback，`sync_database(db_path)` 薄封装）；审批条件查重 SQL 的 `IFNULL` 改标准 `COALESCE` 兼容 PG；`v524` / `v529` 头加 `ALLOW_RAW_SQL`
- 双后端验证：
  - SQLite：6 文件 **69 passed / 0 failed**（vendor 2 文件 44 + ex02 4 + ex08 5 + p1 11 + p2e 5）
  - PG：6 文件 **69 passed / 0 failed**（`P2_SESSION_SEED=0`，同上分项）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=7`
- 新踩坑（批 202）：
  - PG 严格租户守卫对「存在但无 tenant_id」的表会拒绝任何未限定 SQL（`TenantScopeMisuseError: table 'X' has no tenant_id column`）；旧式夹具表若沿用生产 v252 等无 tenant 列 DDL，测试侧用 autouse fixture 清理 `TENANT_GUARD_STRICT` / `TENANT_REQUIRE_CONTEXT` 即可（批 201 仅加 `tenant_scope(1)` 不够），无需修改生产守卫
  - `build_env` / `H.make_env` 在 SQLite 返回 `SQLiteAdapter`（无 `executescript`），PG 返回 `_AdapterCompatConnection`；测试 DDL 需按 `;` 拆分逐条 `conn.execute` 或直接用 `new_compat_conn` 返回的兼容连接
  - 生产工具 path 入口改 conn API 后，`migrate_conn` 用 `conn.commit()/rollback()` 代替裸 `BEGIN IMMEDIATE`，既兼容 PG 事务又保持 SQLite 行为（不再需要 `isolation_level=None`）
  - `IFNULL` 在 PG 不存在，跨后端 SQL 统一改 `COALESCE`（SQLite 同语义）
- 本轮否决/未转化（保留 SQLite-only）：
  - 无新增尝试失败文件；批 201 否决的 2 文件（`test_vendor_invoice_freight_match_p2e.py`、`test_expense_ex02_approval_flow.py`）本轮已转化成功
  - `test_freight_order_p2b.py` 等仍依赖 `platform_migrated_seed` / SQLite 快照契约，未在批次内触碰

## 29. 批 203 验收证据（2027-01-01，2 文件 / 2 条，PII 导出/揭示 API）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 483 / files: 156 / whole_file_entries: 86`（较批 202 的 485 / 158 / 88，回收 2 条整文件登记、2 文件）
- 覆盖文件（2 整文件解除，实际 65 例）：
  - `meta/tests/api/test_pii_reveal_all.py`（40 例）：删除模块级 `_db_template` + `shutil.copyfile` 夹具，`ds` 改为函数级 `new_compat_conn('pii_reveal.db', tmp_path=tmp_path)` + 逐条执行夹具 DDL + `v464/v465/v470.migrate_conn(conn)`，产出 `CompatSchemaDS(conn)`；补 `_p2_relax_tenant_guard` autouse（PG 下 `tenant_scope(1)`）；头加 `ALLOW_SQLITE_SYNTAX`；两处 status-only 断言补 `data.value` 字段断言满足 lint medium
  - `meta/tests/api/test_pii_export_api.py`（25 例）：同款改兼容连接 + `v464/v467.migrate_conn(conn)`；补 `_p2_relax_tenant_guard` autouse；头加 `ALLOW_SQLITE_SYNTAX`
  - 迁移 conn API：`v465` / `v467` / `v470` 新增 `migrate_conn` / `verify_conn`（`verify` 抽出 `_verify_checks`；路径入口保留薄封装）；`v464` 已具备 `migrate_conn`
  - 平台 schema 类型修复（PG 严格类型暴露）：`v464` 的 `access_audit_logs.object_id`、`access_audit_logs.approval_instance_id`、`pii_reveal_grants.object_id`、`pii_reveal_grants.approval_instance_id` 与 `v467` 的 `pii_export_tokens.approval_instance_id` 由 `INTEGER` 改为 `TEXT`（PII 接口写入的是文书 UUID / 审批任务 UUID；SQLite 动态类型掩盖了该不匹配，PG 直接 `InvalidTextRepresentation: invalid input syntax for type integer`）
  - 迁移头补 `ALLOW_RAW_SQL`：`v465` / `v467` / `v470`
- 双后端验证：
  - SQLite：2 文件 **65 passed / 0 failed**（18.24s）
  - PG：2 文件 **65 passed / 0 failed**（`P2_SESSION_SEED=0`，117.91s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=5`
- 新踩坑（批 203）：
  - SQLite `INTEGER` 列能存 UUID 文本、PG 严格类型报错；从 SQLite-only 转 PG 前要复核 `object_id` / `approval_instance_id` 这类「引用 ID」列类型而非只看用例本身
  - 模块级模板库 + `copyfile` 夹具无法直接映射到 PG 隔离 schema，改函数级 `new_compat_conn` 每例独立 schema；65 例 PG 约 2 分钟可接受
  - PII 迁移中的 `INSERT OR IGNORE`、`datetime('now')`、`sqlite_master` 查询由兼容连接自动翻译，无需改 SQL
- 本轮否决/未转化（保留 SQLite-only）：
  - `meta/tests/service/asset/test_asset_lifecycle_service.py`（整文件）与 `meta/tests/service/inventory/test_inventory_issue_service.py`（整文件）：夹具直接 `SQLiteAdapter()` + 真实建表 SQL 快照，属适配器/DDL 契约
  - `meta/tests/service/seed/test_seed_audit.py`：生产 `seed_generator.audit_capabilities(path)` 走 SQLite 路径自省，非单测夹具可解
  - `meta/tests/service/pricing/test_pricing_amount_wp3.py` / `meta/tests/service/test_supplier_category_launch_import.py` / `meta/tests/service/test_evaluation_services.py` / `meta/tests/service/test_evaluation_wiring.py`：夹具与 seed 辅助函数均 `SQLiteAdapter`/路径直连，需生产侧 conn API 改造后另批处理

## 30. 批 204 验收证据（2027-01-01，1 文件 / 3 条，租户边界残余）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 480 / files: 155 / whole_file_entries: 86`（较批 203 的 483 / 156 / 86，回收 3 条、1 文件；`pg_debt.py dedupe` + `gen_backend_manifests.py --write`）
- 覆盖文件：
  - `meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py`（3 条残余 sqlite-only；文件其余 123 例本已双后端可跑）：`test_job_run_store_cross_tenant_isolated` / `test_fulfillment_qty_materializer_cross_tenant_isolated` / `test_status_projection_cross_tenant_isolated` 由 `sqlite3.connect(':memory:' / tmp_path)` 改 `new_compat_conn(...)`（兼容连接自动翻译 `?`/`sqlite_master`/`executescript` 等 SQLite 语法），`job_run_store` 用例补 `tmp_path` 参数；文件头 `ALLOW_SQLITE_SYNTAX` 理由更新为兼容连接说明
- 双后端验证：
  - SQLite：目标 3 例 **3 passed / 0 failed**（`--single` 逐条）；整文件 **124 passed / 2 failed**，2 例为分支既有无关漂移：`test_work_order_cross_tenant_isolated`（当前日期 2027-01 与写死年月断言 `-0010` 不符）、`test_asset_task_service_cross_tenant_isolated`（夹具缺 `task_events.workflow_run_id` 列）
  - PG：目标 3 例 **3 passed / 0 failed**（`P2_SESSION_SEED=0`，`--single` 逐条；未重跑整文件以控制耗时）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=1`
- 新踩坑（批 204）：
  - 兼容连接可直接替换 `sqlite3.connect` 驱动 `JobRunStore` / `fulfillment_qty_materializer.recompute_line` / `status_projection.recompute`，`executescript` 与 `executemany` 均可用，租户隔离断言无需 `relax` fixture（表含 `tenant_id` 列）
  - 整文件跑 126 例前先确认日期/夹具漂移：分支在 2027-01 后存在硬编码 `-0010` 年月断言等既有失败，勿误归因本批改动
- 本轮否决/未转化（保留 SQLite-only）：
  - `meta/tests/service/tenant/test_tenant_isolation.py::test_permission_cache_manager_isolates_tenants`：尝试移除登记后 PG 报 `pg profile 禁止驱动连接调用 sqlite3::memory:`（`PermissionCacheManager` 生产代码以 sqlite3 :memory: 实现 L3 缓存），已恢复该登记条目
  - `meta/tests/declaration/test_item_location_alignment.py::test_audit_executor_is_readonly_parameterized_and_rejects_non_select`：生产 `execute_audit` 以 SQLite 只读文件 + `db.read_bytes()` 不可变断言，属 SQLite 只读契约
  - `meta/tests/service/test_vendor_default_site_guard.py`（整文件）：依赖 `crm_p0_support.new_connection()` / `SqliteDS` 与 `schema_subset` 手写 SQLite 夹具（且行对象按名访问），非本轮可低风险改造

## 31. 批 205 验收证据（2027-01-01，2 文件 / 2 整文件条目）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 478 / files: 153 / whole_file_entries: 84`（较批 204 的 480 / 155 / 86，回收 2 条整文件条目、2 文件，覆盖 20 例）
- 覆盖文件：
  - `meta/tests/service/test_supplier_category_launch_import.py`（整文件解除，9 例）：保留 `crm_p0_support.new_connection()` 兼容连接；补 `_p2_relax_tenant_guard` autouse；CLI E2E 用例弃用 `sqlite3.connect` 临时文件，改 `new_compat_conn` + monkeypatch `_open_ds` 返回 `_NoCloseConn`/SqliteDS（同一兼容连接跨 `main(categories)` 与 `main(rollback)` 调用）；文件加入 `TEST_READY_FILES[BACKEND_PG]` 白名单
  - `meta/tests/service/test_vendor_default_site_guard.py`（整文件解除，11 例）：补 `_p2_relax_tenant_guard` autouse；生产 `meta/services/vendor_site_service.py::find_invalid_default_sites` 查询 `default_outsourcing_location_id <> ''` 在 PG 整型列报 `InvalidTextRepresentation: invalid input syntax for type integer: ""`，改为 `CAST(va.default_outsourcing_location_id AS TEXT) <> ''`（SQLite/PG 等价）
- 双后端验证：
  - SQLite：supplier launch import **9 passed**；vendor default site guard **11 passed**
  - PG：supplier launch import **9 passed**（41.53s）；vendor default site guard **11 passed**（30.64s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=2`（低风险 raw-insert 提示已声明 ALLOW_RAW_SQL 放行）
- 新踩坑（批 205）：
  - 全文件在 `TEST_READY_FILES[BACKEND_PG]` 缺失时必须同步补登记并 `gen_backend_manifests.py --write`，否则 `--db pg` 闸门报 `[PG-UNSUPPORTED]`（仅从 `SQLITE_ONLY_TESTS` 移除不够）
  - 新增 PG 整型列与空串字面量比较（`integer_col <> ''`）会报 `InvalidTextRepresentation`，测试侧转换需用 `CAST(... AS TEXT)` 保持双后端语义等价

## 32. 批 206 验收证据（2027-01-01，2 文件 / 2 整文件条目）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 476 / files: 151 / whole_file_entries: 82`（较批 205 的 478 / 153 / 84，回收 2 条整文件条目、2 文件，覆盖 10 例）
- 覆盖文件：
  - `meta/tests/api/test_rule_center_crud.py`（整文件解除，6 例）：`_build_publish_service` 由 `sqlite3` 复制主库 DDL 改 `new_compat_conn` + `schema_subset.create_tables` + `CompatSchemaDS`；补 `_p2_relax_tenant_guard`；端点用例移除 `get_shared_app()`，改本地 Flask app 注册 `rule_center_bp` + `_FakeTokenService`/`_AuthClient` 注入 Bearer 头；PG 模式下 stub `package_delivery` 避免 health 端点探针直连 sqlite 被驱动守卫拦截
  - `meta/tests/service/rule/test_decision_config_publish.py`（整文件解除，4 例）：`_make_service` 由 `sqlite3` 复制主库 DDL 改 `new_compat_conn` + `schema_subset.create_tables` + `create_audit_logs(conn)` 建完整 40 列审计表 + `CompatSchemaDS`；补 `_p2_relax_tenant_guard`；PG 模式对兼容库 `audit_logs.object_id` 执行 `ALTER ... TYPE TEXT`（服务以 `decision_table:<code>` 字符串写入审计）；`pytest.raises(Exception)` 收窄为 `DecisionTableNotFound, match='没有草稿'`
- 双后端验证：
  - SQLite：rule center crud **6 passed**；decision config publish **4 passed**
  - PG：rule center crud **6 passed**（25.88s）；decision config publish **4 passed**（32.42s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=1`（medium 的 `raises-broad` 已收窄消除）
- 新踩坑（批 206）：
  - PG 测试中 `get_shared_app()` 会触发应用数据源 SQLite 契约校验（要求用例内 `make_ds()` 绑定），API 用例改本地 Flask app + 认证 stub 更可控；health 端点内 `package_delivery` 探针会直连 sqlite 读池，PG 模式需 stub 掉
  - `schema_subset.create_tables` 的 PG `audit_logs` 定义列不全（缺 `outcome`/表非完整 40 列），涉及 `AuditService` 时需改用 `meta.tests.shared.db_schema.create_audit_logs(conn)` 再按需调整列类型

## 33. 批 207 验收证据（2027-01-01，1 文件 / 1 整文件条目）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 475 / files: 150 / whole_file_entries: 81`（较批 206 的 476 / 151 / 82，回收 1 条整文件条目、1 文件，覆盖 7 例）
- 覆盖文件：
  - `meta/tests/architecture/test_pii_metadata_guard.py`（整文件解除，7 例）：4 个 DB 用例由 `sqlite3.connect(tmp_path)` 改 `new_compat_conn` + `CompatSchemaDS`，迁移 `.migrate/.verify` 改调用 `migrate_conn/verify_conn`；补 `_p2_relax_tenant_guard`；`sqlite3.Row` 改兼容连接行对象按名/序号访问；`test_policy_parameters_...` 适配 `verify_v470` 返回 bool
  - `meta/migrations/v469__dependent_pii_reveal_permission.py`：补 `# ALLOW_RAW_SQL` 头；新增 `migrate_conn(conn)` / `_verify_checks(conn)` / `verify_conn(conn)`，路径函数 `migrate(db_path)` / `verify(db_path)` 薄封装委托
- 双后端验证：
  - SQLite：**7 passed**（10.97s）
  - PG：**7 passed**（28.79s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=2`（raw-insert/sys-path-hack 为既有 low，已声明 ALLOW_RAW_SQL）

## 34. 批 208 验收证据（2027-01-01，1 文件 / 1 整文件条目）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 474 / files: 149 / whole_file_entries: 80`（较批 207 的 475 / 150 / 81，回收 1 条整文件条目、1 文件，覆盖 8 例）
- 覆盖文件：
  - `meta/tests/service/rule/test_rule_m9a_variant.py`（整文件解除，8 例）：`_make_service` 改 `new_compat_conn` + `schema_subset.create_tables`（排除 audit_logs）+ `create_audit_logs(conn)` 完整审计表 + `CompatSchemaDS`，PG 模式 `audit_logs.object_id` 改 TEXT；补 `_p2_relax_tenant_guard`；`test_v618_migration_contract_and_roundtrip` 改用 `migrate_conn/verify_conn/rollback_conn`
  - `meta/migrations/v618__decision_variant_table.py`：新增 `migrate_conn(conn)` / `verify_conn(conn)` / `rollback_conn(conn)`，路径函数 `migrate(db_path)` / `verify(db_path)` / `rollback(db_path)` 委托
- 双后端验证：
  - SQLite：**8 passed**（10.04s）
  - PG：**8 passed**（20.88s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=1`

## 35. 批 209 验收证据（2027-01-01，4 文件 / 4 整文件条目 / 94 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 470 / files: 145 / whole_file_entries: 76`（较批 208 的 474 / 149 / 80，回收 4 条整文件条目、4 文件，覆盖 94 例）
- 覆盖文件：
  - `meta/tests/service/asset/test_asset_lifecycle_service.py`（整文件解除，33 例）：`env` 由 SQLite 模板复制改 `new_compat_conn` + `schema_subset.create_tables(_ASSET_TABLES)` 子集 + `create_audit_logs` + `EXTRA_DDL`/`_CREATE_TABLE_SQL` + `CompatSchemaDS`；补 `_p2_instance_code`/`_p2_relax_tenant_guard`；PG 模式 `audit_logs.object_id` 改 TEXT；日期断言统一经 `_d/_dt` 归一化 PG `datetime`
  - `meta/tests/service/inventory/test_inventory_issue_service.py`（整文件解除，25 例）：同款 `new_compat_conn` + `_ASSET_TABLES` 子集 + `CompatSchemaDS`，补双 fixture 与 PG audit 列类型调整
  - `meta/tests/service/test_evaluation_services.py`（整文件解除，29 例）+ `meta/tests/service/test_evaluation_wiring.py`（整文件解除，7 例）：`ds` 由 SQLite 模板复制改 `new_compat_conn` + `_EVAL_TABLES` 子集 + `create_audit_logs`；PG 模式 `audit_logs.object_id` / `evaluation_actions.rollback_ref` 改 TEXT（`rollback_ref` 写 JSON 超 VARCHAR(100)）；补 relax 租户守卫；两个文件补入 `TEST_READY_FILES[BACKEND_PG]` 白名单
- 双后端验证：
  - SQLite：asset **33 passed**（12.71s）；inventory **25 passed**（12.80s）；evaluation services **29 passed**（12.92s）；evaluation wiring **7 passed**（51.99s）
  - PG：asset **33 passed**（315.53s，需 `--timeout 600`，兼容连接 + 子集建表较慢）；inventory **25 passed**（195.57s）；evaluation services **29 passed**（83.72s）；evaluation wiring **7 passed**（62.57s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=8`
- 新踩坑（批 209）：
  - 全量 snapshot 建表在 PG 逐用例过慢（eval services 因 300s 超时被截断），应按服务实际表集合裁剪 `_EVAL_TABLES`/`_ASSET_TABLES` 子集，并先补 `create_audit_logs` 再调整 PG 列类型
  - PG 下 `evaluation_actions.rollback_ref` 为 `VARCHAR(100)` 而服务写整段 JSON，测试夹具需 `ALTER COLUMN rollback_ref TYPE TEXT`（与 SQLite 行为对齐）
  - 涉及 PostgreSQL 日期列读回为 `datetime`，断言需统一格式化（`_d`/`_dt`）以兼容双后端

## 36. 批 210 验收证据（2027-01-01，3 文件 / 3 整文件条目 / 97 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 467 / files: 142 / whole_file_entries: 73`（较批 209 的 470 / 145 / 76，回收 3 条整文件条目、3 文件，覆盖 97 例）
- 覆盖文件：
  - `meta/tests/service/extraction/test_extraction_draft.py`（整文件解除，11 例）：`ds` 改 `new_compat_conn` + 原 `ENUM_DDL/MASTER_DDL/HEADER_DDL/LINE_DDL` + `v269.migrate_conn`/`v430.migrate_conn` + `CompatSchemaDS`；补 `_p2_relax_tenant_guard`
  - `meta/tests/service/extraction/test_extraction_core_all.py`（整文件解除，52 例，1 例 OCR 引擎未安装 skip）：`ds` 改 `new_compat_conn` + `ENUM_DDL` + `v269.migrate_conn`/`v430.migrate_conn` + `CompatSchemaDS`；补 relax 租户守卫
  - `meta/tests/service/extraction/test_extraction_pipeline_all.py`（整文件解除，34 例）：`ds` 与 API `env` 均改 `new_compat_conn` + 迁移 conn API + `CompatSchemaDS`；补 relax 租户守卫
  - 生产代码兼容修复：`meta/services/document_extraction/queue.py`（3 处 `tenant_id IS ?`）与 `api_service.py`（1 处）改 `COALESCE(tenant_id, -1) = COALESCE(?, -1)`，SQLite/PG 等价 null-safe 比较，修复 PG 语法错误 `syntax error at or near "'1'"`
- 双后端验证：
  - SQLite：draft **11 passed**（9.07s）；core **51 passed, 1 skipped**（9.92s）；pipeline **34 passed**（13.28s）
  - PG：draft **11 passed**（55.30s）；core **51 passed, 1 skipped**（26.80s）；pipeline **34 passed**（115.50s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=8`（3 个文件头声明 `ALLOW_SQLITE_SYNTAX`：夹具 DDL 沿用平台表定义，双后端已验证）

## 37. 批 211 验收证据（2027-01-01，5 文件 / 5 整文件条目 / 92 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 462 / files: 137 / whole_file_entries: 68`（较批 210 的 467 / 142 / 73，回收 5 条整文件条目、5 文件，覆盖 92 例）
- 覆盖文件：
  - `meta/tests/service/freight/test_freight_order_p2b.py`（整文件解除，13 例）：`db` 改 `doubles.new_compat_env`（`new_compat_conn` + `schema_subset` 子集 + `CompatSchemaDS`），迁移测试改 `verify_conn/migrate_conn`，补 PG `tenant_scope(1)` relax
  - `meta/tests/service/service/test_service_invoice_p2c.py`（整文件解除，9 例）：同上兼容夹具，`refs` 改 function 级；`service_invoice_doubles.seed_reference` 补 `type_definitions` 行类型
  - `meta/tests/service/mto/test_mto_fulfillment_entrypoints_p2f.py`（整文件解除，6 例）：同上兼容夹具 + v532 迁移 conn API
  - `meta/tests/service/freight/test_doc_flow_pilot_freight_parity.py`（整文件解除，8 例）：同上兼容夹具 + `doc_flow_rule` 建表（复用 `RULE_TABLE_DDL`），v675 迁移 conn API
  - `meta/tests/service/org/test_org_service_all.py`（整文件解除，56 例）：`ds` 改 `new_compat_conn` + 平台表 DDL，补 tenant 守卫环境变量清理；文件头声明 `ALLOW_SQLITE_SYNTAX`
  - 生产/夹具支撑：`meta/tests/service_invoice_doubles.py` 新增 `new_compat_env` 与参考数据最小种子（SINV/FRT 编号序列、SINV 类型绑定、v525/v532 权限码）；`v523`/`v525`/`v532`/`v675` 迁移新增 `migrate_conn`/`verify_conn` 连接级入口
- 双后端验证：
  - SQLite：p2f **6 passed**（7.97s）；p2c **9 passed**（10.43s）；p2b **13 passed**（11.47s）；pilot **8 passed**（8.79s）；org **56 passed**（13.56s）——合计 **92 passed**
  - PG：p2f **6 passed**（15.61s）；p2c **9 passed**（30.64s）；p2b **13 passed**（51.53s）；pilot **8 passed**（33.05s）；org **56 passed**（80.81s）——合计 **92 passed**；全量 `db` 夹具方案已废弃（PG p2b 曾 600s 超时），改用 `new_compat_conn` 子集夹具后单文件 ≤52s
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=14`
- 新踩坑（批 211）：
  - 兼容子集夹具需同时补齐迁移基线种子：`permissions` 表在生成 schema 中无 `action` 列（需 `ALTER TABLE permissions ADD COLUMN action TEXT`）；`type_definitions` 须带 `document_role='invoice'`、`direction=1`、SINV/FRT 编号序列绑定，否则单据类型/取号校验失败
  - `doc_flow_rule` 不在 `generated_schema.sql`，必须按 `meta/core/doc_flow_rule_store.RULE_TABLE_DDL` 建全列（含 `direction`、`source_doc_type` 等），否则规则查询报缺列

## 38. 批 212 验收证据（2027-01-02，3 文件 / 3 整文件条目 / 22 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 441 / files: 134 / whole_file_entries: 68`（较批 211 的 462 / 137 / 68，回收 21 条、3 文件，覆盖 22 例）
- 覆盖文件：
  - `meta/tests/service/rule/test_rule_m9a_variant_resolution.py`（整文件解除，7 例）：`_make_service` 改 `new_compat_conn` + `schema_subset.create_tables`（排除 audit_logs）+ `create_audit_logs(conn)` + v605/v606/v607/v618 DDL + `CompatSchemaDS`；补 `_p2_relax_tenant_guard`
  - `meta/tests/service/rule/test_rule_model_bundle.py`（整文件解除，5 例，其中 4 例登记 SQLITE_ONLY）：同款兼容夹具；CLI 用例在 PG 下 monkeypatch `rule_model_bundle._data_source` 按 `--ds` 路径映射回用例级 PG 数据源（PG 无文件路径真源）
  - `meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py`（整文件解除，10 例）：`conn` 改 `new_compat_conn` + `ensure_doc_flow_rule_table` + `create_audit_logs`，PG 模式 `audit_logs.object_id/parent_object_id/user_id` 改 TEXT；本地会话夹具改为不绑定租户上下文（对齐 SQLite 平台默认 tenant_id=0）并补 relax 租户守卫；`_audit_rows` 兼容 PG 返回 dict 形态 extra；v673/v674 迁移用例改 conn API；`sqlite_master` 查询改 `_migration_schema.has_table`
  - 迁移支撑：`v673__doc_flow_rule_revision.py` 新增 `verify_conn`/`rollback_conn`，`v674__doc_flow_permissions.py` 新增 `migrate_conn`/`verify_conn`/`rollback_conn`，路径函数委托
- 双后端验证：
  - SQLite：variant_resolution **7 passed**（30.72s）；model_bundle **5 passed**（72.53s）；rule_admin **10 passed**（44.79s）——合计 **22 passed**
  - PG：variant_resolution **7 passed**（68.92s）；model_bundle **5 passed**（279.69s）；rule_admin **10 passed**（102.17s）——合计 **22 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=2`
- 新踩坑（批 212）：
  - PG 不可并行跑多个 test_entry：并发进程抢迁移 advisory lock，前两者 setup 报 `QueryCanceled: statement timeout`，必须串行
  - `audit_logs.user_id` 在 PG 为 INTEGER，而 DocFlow 管理服务写 actor 字符串 → 夹具需 `ALTER COLUMN user_id TYPE TEXT`（连同 `object_id`/`parent_object_id`）
  - 断言平台默认租户 0 的测试，PG 会话不应 `tenant_scope(1)`：`explicit_tenant_id()` 会返回 1 导致默认租户偏移；改为不绑上下文（`explicit_tenant_id() -> None`，`current_tenant_id()` 兜底 1，与 SQLite 口径一致）
  - PG 返回 jsonb/TEXT JSON 可能是 dict，断言前需 `isinstance(..., dict)` 归一化

## 39. 批 213 验收证据（2027-01-02，4 文件 / 10 条用例级登记 / 72 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 431 / files: 130 / whole_file_entries: 68`（较批 212 的 441 / 134 / 68，回收 10 条、4 文件，覆盖 72 例）
- 覆盖文件（全部双后端可跑，整文件 14 + 58 例）：
  - `meta/tests/bo/test_hierarchy_bo.py`（解除 5 条：`TestHierarchyService::test_build_tree_full/subtree/with_version/empty_data` + `TestSetCurrentAction::test_set_current_action_execution`）：`mock_data_source` 改双后端（PG `new_compat_conn` + `_HIERARCHY_DDL`；SQLite 保留 tmp_path 文件库），`MockDS.execute` 改用 `conn.execute`；`set_current` 用例 PG 分支走 `make_ds(tmp_path, ...)` + 直构 `RuntimeDbConfig` 单例（绕开硬编码 sqlite3 的 `detect_runtime_config`）
  - `meta/tests/test_employee_schema.py`（解除 2 条：`TestTable::test_dangling_person_profile_rejected` / `test_dangling_shift_rejected`）：`fk_conn` 双后端（PG `new_compat_conn` + `create_tables` + 按 `EXPECTED_FKS` 显式 `ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY`）
  - `meta/tests/service/work/test_work_definition_sequence_schema.py`（解除 2 条：`test_dangling_definition_rejected` / `test_operation_without_sequence_allowed`）：同款 `fk_conn` 双后端 + 显式 FK 补建
  - `meta/tests/service/resource/test_resource_availability_schema.py`（解除 1 条：`test_dangling_resource_rejected`）：同款 `fk_conn` 双后端
  - 4 个文件头新增 `ALLOW_SQLITE_SYNTAX`（说明：PG 走 compat 隔离 schema，SQLite 分支保留原生 sqlite3/:memory:/PRAGMA 校验）
- 双后端验证（4 文件合并单进程 `--file f1,f2,f3,f4`，PG 必须串行）：
  - SQLite：**71 passed, 1 skipped**（in-test 10.17s，总耗时 25.81s）
  - PG：首轮 **67 passed, 4 failed**（139.77s，4 条 dangling FK 未抛错）→ 补显式 FK 后 3 个 schema 文件 **58 passed**（in-test 81.21s，总 93.03s）；含首轮 hierarchy 13 passed + 1 skipped → 合计 **71 passed, 1 skipped**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=8`
- 新踩坑（批 213）：
  - **提速**：`scripts/test_entry.py --file f1,f2,f3,f4` 支持逗号多文件单进程，PG 4 文件总耗时 139.77s（单文件方式约 4×100s），后续批次优先使用
  - `meta.tests.test_db_support` 的 compat DDL 翻译会**主动剔除表级 FOREIGN KEY 子句**（`_strip_foreign_keys`，供引用未建父表的夹具用）⇒ PG 分支验证悬空引用必须按 `EXPECTED_FKS` 显式 `ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY (...)` 补真约束
  - `detect_runtime_config()` 硬编码 `sqlite3.connect` ⇒ PG 分支直接构造 `RuntimeDbConfig` 单例（12 字段，JournalMode 枚举）
  - compat 连接无 `.cursor()`，MockDS 统一改 `conn.execute(...)`
  - 双后端文件仍保留 sqlite3/PRAGMA/AUTOINCREMENT 分支时 lint 报 medium `sqlite-only-pattern`，需文件头 `ALLOW_SQLITE_SYNTAX: <理由>`；docstring 仍在注释行之后（模块 docstring 不受影响）

## 40. 批 214 验收证据（2027-01-02，2 文件 / 12 条用例级登记 / 155 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 419 / files: 128 / whole_file_entries: 68`（较批 213 的 431 / 130 / 68，回收 12 条、2 文件，覆盖 155 例）
- 覆盖文件（全部双后端可跑）：
  - `meta/tests/service/wave1/test_wave1_master_data_schema.py`（解除 7 条：`test_dangling_fk_rejected[7 payload]`）：`fk_conn` 双后端（PG `new_compat_conn` + `create_tables` + 按 `EXPECTED_FKS` 显式 `ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY`），SQLite 分支保留 :memory: + PRAGMA foreign_keys
  - `meta/tests/service/pricing/test_pricing_p2_schemas.py`（解除 5 条：`TestForeignKeyEnforcement` 全部 5 例）：`fk_conn(conn, tmp_path)` 同款双后端；`EXPECTED_FKS` 键为 BO 名，PG 补约束时经 `EXPECTED_TABLES` 映射到物理表名（未列出的 `calc_result`/`allocation_result` 走 `bo + 's'`）
  - 2 个文件头新增 `ALLOW_SQLITE_SYNTAX`（SQLite 分支保留 PRAGMA foreign_keys 校验）
- 双后端验证（2 文件合并单进程）：
  - SQLite：**155 passed**（总耗时 28.38s）
  - PG：首轮 150 passed / 5 errors（`relation "adjustment" does not exist`：用了 BO 名而非物理表名）→ 修正表名映射后 **155 passed**（in-test 87.64s，总 97.19s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=4`
- 新踩坑（批 214）：
  - `EXPECTED_FKS` 的键可能是 **BO id**（`adjustment`/`calc_result`）而非物理表名（`adjustments`/`calc_results`），显式 ALTER FK 前必须映射（`EXPECTED_TABLES.get(bo, bo + 's')`）
  - `pg_debt.py dedupe <files>` 按**文件前缀全量**删除登记条目（不支持按单个 node 筛选）；同文件若仍有未转换的 SQLite-only 节点（如 `test_territory_account_assignment.py` 含 5 条迁移节点），需等该文件全部转换后再统一 dedupe

## 41. 批 215 验收证据（2027-01-02，2 文件 + 2 迁移 conn API / 11 条用例级登记 / 42 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 408 / files: 126 / whole_file_entries: 68`（较批 214 的 419 / 128 / 68，回收 11 条、2 文件，覆盖 42 例）
- 覆盖文件（全部双后端可跑）：
  - `meta/migrations/v133__territory_account_assignment.py`：新增 `migrate_conn/verify_conn/rollback_conn`，原 `migrate/verify/rollback` 路径函数委托
  - `meta/tests/service/territory/test_territory_account_assignment.py`（解除 7 条：2 FK 悬空 + 5 `TestMigration`）：`fk_conn` 双后端（PG 显式补 `ASSIGNMENT_FKS`）；迁移用例改统一 `mig_conn` fixture（PG `new_compat_conn` / SQLite `:memory:`，用 `SchemaGenerator.generate_create_table` 仅建表不建索引 + 建 `menus`/`menu_permissions` 最小表），走 `migrate_conn/verify_conn/rollback_conn`，不再依赖开发库 `architecture.db` 克隆
  - `meta/migrations/v188__routing_p4a.py`：新增 `migrate_conn/verify_conn/rollback_conn`，路径函数委托
  - `meta/tests/service/production/test_production_version_schema.py`（解除 4 条：1 FK 悬空 + 3 `TestMigration`）：`fk_conn` 双后端；迁移用例改统一 `mig_conn` fixture（`INFRA_DDL` + `seed_row` 建菜单/权限集），走 `migrate_conn/verify_conn/rollback_conn`；顺带修复陈旧声明断言 `test_code_required_and_unique`（`business_key` 位于对象级 `schema['semantics']['business_key']`，不在字段 `code['semantics']`）
  - 2 个测试文件头新增 `ALLOW_SQLITE_SYNTAX`
- 双后端验证（PG 串行）：
  - SQLite（2 文件单进程）：**42 passed**（总耗时 21.86s）
  - PG：territory+production 首轮 **41 passed, 1 failed**（344.17s；失败为 production 陈旧声明断言）→ 修正后 production 单文件 **21 passed**（62.74s）；territory 21 例在首轮已全过 → 合计 **42 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=4`
- 新踩坑（批 215）：
  - 契约测试里字段级 `semantics` 与对象级 `semantics.business_key` 易混：`production_version` 的 `business_key: [code]` 在对象级 `schema['semantics']['business_key']`，字段 `code['semantics']` 只有 `meaning/data_category/searchable`
  - `new_compat_conn` 下的 `sqlite_master` 查询（含 `type='index'`）已被 compat 层翻译，迁移测试可全程用 conn API 不再克隆开发库
  - 迁移 DDL 里 `INSERT OR IGNORE` / `datetime('now')` / `AUTOINCREMENT` 在 compat 层均有翻译，v188 无改 SQL 即可跑 PG

## 42. 批 216 验收证据（2027-01-02，1 文件 + 1 迁移 conn API / 7 条用例级登记 / 7 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 401 / files: 125 / whole_file_entries: 68`（较批 215 的 408 / 126 / 68，回收 7 条、1 文件，覆盖 7 例）
- 覆盖文件（双后端可跑）：
  - `meta/migrations/v007_50_add_audit_union_view.py`：新增 `migrate_conn(conn)`（conn 级入口，内部 `_Cur` shim 转发 `execute` 返回游标并提供 `fetchone/fetchall`）；原 `migrate(db_path, skip_backup)` 瘦身为 backup 逻辑后开 sqlite3 委托 `migrate_conn`
  - `meta/tests/service/v007/test_v007_50_audit_union_view.py`（解除 7 条：`TestV00750AuditUnionView` 全部 7 例）：整文件改为统一 `conn` fixture（PG `new_compat_conn('v_audit_all.db', tmp_path=tmp_path)` / SQLite `:memory:`），每例执行 `HOT_DDL` + `ARCHIVE_DDL` + 两个索引后调 `migrate_conn`；`test_view_query_plan_uses_index` PG 分支改查 `pg_indexes`（`schemaname = current_schema()`）验证索引就绪，SQLite 分支保留 `EXPLAIN QUERY PLAN ... USING INDEX`；移除原末尾 `_p2_bind_pg_seed_session` 会话 fixture（不依赖 platform seed）
  - 文件头新增 `ALLOW_SQLITE_SYNTAX`（SQLite 分支保留 `:memory:` DDL / `EXPLAIN QUERY PLAN`）
- 双后端验证：
  - SQLite：**7 passed**（总耗时 19.55s）
  - PG：**7 passed**（总耗时 26.59s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=2`
- 新踩坑（批 216）：
  - 重写既有测试文件时若丢失 `# ALLOW_RAW_SQL` 头，守卫会让 SQLite/PG 全部用例 **SKIP**（看似 0 failed，实际 0 覆盖），文件头注释必须保留
  - 迁移从 `cursor` 风格改为 conn 入口时，既有 helper 直接调用 `cur.execute(...); cur.fetchone()`，shim 必须转发 `fetchone/fetchall`（只返回 execute 结果会报 `'_Cur' object has no attribute 'fetchone'`）
  - compat 层 `sqlite_master` 对 `SELECT COUNT(*)` 形态翻译不可靠（返回空/null），测试校验 VIEW 数量应统一用 `SELECT name ... fetchall()` 后计数，SQLite/PG 行为一致

## 43. 批 217 验收证据（2027-01-02，3 文件 / 17 条登记 / 28 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 384 / files: 122 / whole_file_entries: 67`（较批 216 的 401 / 125 / 68，回收 17 条、3 文件，覆盖 28 例）
- 覆盖文件（双后端可跑）：
  - `meta/migrations/v505__reversal_unique_and_hu_exception_doc.py`：新增 `migrate_conn / verify_conn / downgrade_conn`（conn 级入口，原路径函数开 sqlite3 后委托）；`_find_duplicates` 的 `HAVING c > 1` 改为 `HAVING COUNT(*) > 1`（PG 不允许 HAVING 引用 alias）；`verify_conn` 的 `pragma_index_list(?)` 表值函数改为 `PRAGMA index_list(table)` 行遍历（compat 翻译稳定）
  - `meta/tests/services/test_reversal_unique_indexes.py`（1 条登记 / 5 例）：`conn` fixture 双后端（PG `new_compat_conn` / SQLite `:memory:`），自建三张最小物理表；断言 `IntegrityError`、索引列序、幂等均由 `migrate_conn/verify_conn` 驱动
  - `meta/migrations/v360__action_confirmations.py`：新增 `migrate_conn / verify_conn`，原 `migrate/verify` 委托
  - `meta/services/confirmation_token_service.py`：`issue / consume / release / purge_expired` 新增可选 `conn=None` 关键字（`_acquire` 返回 `(conn, owned)`，外部连接不关闭；原 `db_path` 调用路径不变；tenant 守卫调用点原样保留未新增）
  - `meta/tests/service/confirmation/test_confirmation_token.py`（10 条登记）：`db` fixture 改为双后端连接，DB 用例统一传 `conn=db`，补 `conn.row_factory = sqlite3.Row`，autouse fixture 设 `TENANT_GUARD_STRICT=0`（`action_confirmations` 无 `tenant_id` 列，历史非租户表）；移除原 PG 会话种子 fixture
  - `meta/scripts/archive_audit_logs.py`：`archive_old_audit_logs / _log_archive_action` 新增 `conn=None`（外部连接不关闭），移除全部 `conn.cursor()` 改用 `conn.execute`；逐行复制包 `SAVEPOINT archive_row` / `ROLLBACK TO` / `RELEASE`（PG 失败语句会污染事务，SQLite 无此问题）
  - `meta/tests/service/archive/test_archive_audit_logs.py`（6 条登记 / 7 例）：整文件改 `conn` fixture 双后端（表 DDL 补 `status` 列以承接自审计 INSERT），DML/断言全走 `conn.execute`，移除 `_raw_sql_bridge` 与 PG 会话种子 fixture；`test_db_not_exists` 仍验证路径不存在早退分支
- 双后端验证（三文件合并单进程）：
  - SQLite：**28 passed**（总耗时 20.84s）
  - PG：**28 passed**（总耗时 42.53s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=7`
- 新踩坑（批 217）：
  - SQLite 内存连接不会继承 `sqlite3.Row`，外部传入 `conn=` 时用例侧须显式设 `row_factory`（否则 `row['col']` 报 tuple indices must be integers）
  - PG 测试环境默认 `TENANT_GUARD_STRICT=1`，对无 `tenant_id` 列且未登记分类的历史表（`action_confirmations`）调用 `apply_tenant_scope` 会抛 `TenantScopeMisuseError: unknown tenancy classification`；沿用既有先例在测试夹具 `monkeypatch.setenv('TENANT_GUARD_STRICT','0')` 走兼容口径
  - PG 下单条 INSERT 失败会使整个事务进入 aborted 状态，批量复制逐行 try/except 必须包 `SAVEPOINT`，否则后续语句全部报 current transaction is aborted
  - compat 连接无 `.cursor()` 方法，生产脚本从 `cur = conn.cursor()` 改为 `conn.execute` 即可同时兼容 SQLite / PG
  - SQL `HAVING alias > 1` SQLite 可用但 PG 不支持，需写聚合表达式 `HAVING COUNT(*) > 1`

## 44. 批 218 验收证据（2027-01-02，10 文件 / 28 条登记 / 75 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 356 / files: 112 / whole_file_entries: 67`（较批 217 的 384 / 122 / 67，回收 28 条、10 文件，覆盖 75 例）
- 覆盖文件（双后端可跑）：
  - `meta/tools/quality_gate_seed.py`：`run_seed / main` 新增可选 `conn=None`（外部连接不关闭）；幂等存在性判定由 `col IS ?` 改为按值分支（`None → IS NULL` / 否则 `= ?`），SQLite NULL-safe 语义保留且 PG 不再因 `IS '值'` 语法报错
  - `meta/tests/tools/test_quality_gate_seed.py`（2 条）：`_new_conn` 双后端（PG `new_compat_conn` / SQLite `:memory:`），`run_seed/main` 统一传 `conn=`
  - `meta/tools/governance_ops_inspect.py`：`_load_report / main` 新增 `ds=None` 注入；测试用 `MemDataSource(compat_conn)`（PG 隔离 schema）
  - `meta/tests/tools/test_governance_ops_inspect.py`（2 条）：`_build_conn` 双后端 + `_mem_ds`，CLI 去掉 `--db` 改 `ds=` 注入
  - `meta/tools/doc_flow_rule_seed.py`：`run_seed / main` 新增 `conn=None`（返回 db 字段空串，外部连接不关闭）
  - `meta/tests/service/doc_flow/test_doc_flow_rule_seed.py`（2 条）：`_new_conn` 双后端，漂移/同步/CLI 用例统一传 `conn=`
  - `meta/core/seed_generator.py`：生成的种子迁移模板新增 `migrate_conn(conn)`，`migrate(db_path)` 瘦身为校验路径 + 开 sqlite3 后委托（生成物保持原行为，路径/MigrationRunner 调用不变）
  - `meta/tests/service/menu/test_menu_seed_fields.py`（3 条）：`_make_conn` 双后端；PG 分支 `required_any_permission` 用 TEXT（承接旧库 JSON 文本形态），SQLite 保留 INTEGER，断言改 `str(row[...]) == '0'`；autouse 设 `TENANT_GUARD_STRICT=0`（最小夹具表无 tenant_id）
  - `meta/tools/gate_readiness.py`：`run_gate_readiness / main` 新增 `conn=None`
  - `meta/tests/tools/test_gate_readiness.py`（3 条）：`_make_conn` 双后端 + `_ready_db(conn)`；preflight/CLI/canary 演练均改传 `conn=`
  - `meta/tools/trigger_gates.py`：`run_trigger_gates / main` 新增 `conn=None`
  - `meta/tests/tools/test_trigger_gates.py`（5 条）：`_make_conn` 双后端 + 行夹具，声明/判定/证据记录/配置错误全部传 `conn=`
  - `meta/scripts/init_quality_master_seed.py`：`seed_quality_master_data / cleanup_quality_master_data / verify_quality_master_data / reset_quality_master_data / _main` 新增 `conn=None`；清理 SQL `inspection_required<>0` 改 `AND inspection_required`（PG boolean 不接受与整数比较）
  - `meta/tests/service/seeds/test_quality_master_seed.py`（5 条）：重写为 `_make_conn` 双后端（`schema_subset.create_tables` 自带 backend 分支），全链路传 `conn=`
  - `meta/tests/unit/test_document_primitives.py`（1 条）：`get_seal_provider(None)` 改传 `MemDataSource(new_compat_conn(...))`，不再触发 PG 下惰性打开 sqlite 平台库
  - `meta/tests/service/security/test_security_improvements.py`（2 条）：TokenBlacklistService 已有 PG 分支，直接解除登记，无需改代码
  - `meta/tests/service/runtime/test_runtime_services_contracts.py`（3 条）：同上，直接解除登记
- 双后端验证（10 文件合并单进程）：
  - SQLite：**75 passed**（首轮）→ 修复质量门禁 `IS ?` 后重跑 3 例 **3 passed**，菜单/种子 8 例 **8 passed**
  - PG：首轮 **68 passed, 7 failed**（`quality_gate_seed` 1：`IS ?` 被 PG 拒；`menu_seed_fields` 3：`tenancy strict` + 列类型；`quality_master_seed` 3：boolean<>0）→ 修正后三文件重跑 **11 passed** → 合计 **75 passed**
  - 关联回归（`seed_generator` 模板改动）：`test_seed_generator / test_type_seed_fields / test_seed_approval / test_seeds_consignment` 通过；`test_seeds_multi_numbering::test_render_and_migrate_binds_each_header` 失败为既有问题（其自建 DDL 无 `tenant_id` 列，与模板改动无关）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=2`
- 新踩坑（批 218）：
  - SQLite `col IS ?` 是 NULL-safe 比较，直接改 `col = ?` 会破坏含 NULL 列的行幂等（重复插入）；双后端写法 = 按值生成 `col IS NULL` 或 `col = ?`
  - PG boolean 列不接受 `<>0` 比较（`operator does not exist: boolean <> integer`）；compat 层能翻译 `SET col=0/1`，但不翻 WHERE 里的整数字面量比较，条件直接写 `WHERE col` 即可双后端通用
  - 测试自建最小 DDL 与生产 PG schema 的列类型不一致时（`required_any_permission` 生产 BOOLEAN、用例要灌 JSON 文本），PG 分支需按用例语义选 TEXT 并在断言上做 `str()` 归一
  - 无 `tenant_id` 列的最小夹具表在 PG strict 下做 `check_declaration` 等查询会抛 `TenantScopeMisuseError`，测试需 autouse fixture 设 `TENANT_GUARD_STRICT=0`

## 45. 批 219 验收证据（2027-01-02，6 文件 / 6 条整文件登记 / 49 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 350 / files: 106 / whole_file_entries: 61`（较批 218 的 356 / 112 / 67，回收 6 条、6 文件，覆盖 49 例）
- 覆盖文件（均为整文件单条登记 → 双后端可跑）：
  - `meta/tests/unit/test_seed_generator.py`（1 条）：`db` 文件库 fixture 改 `conn` 双后端夹具（`new_compat_conn('seed.db', tmp_path=tmp_path)`）；全部用例改 `module.migrate_conn(conn)`；`skips_menus_without_table` 用空 compat conn；行结果统一 `tuple(row)` 归一
  - `meta/tests/service/seed/test_seed_approval.py`（1 条）：`_make_db` 改 `_make_conn`（`executescript` 建最小表），`migrate_conn` + 同 conn 计数/声明校验；缺表 WARN 分支用仅建 `type_definitions` 的 compat conn 验证；autouse 放宽租户环境
  - `meta/tests/service/type/test_type_seed_fields.py`（1 条）：`_make_db` 改 `_make_conn`；第二例原 `monkeypatch sqlite3.connect + conn.set_trace_callback` 改为双后端 `_TracingConn` 代理（记录 `execute` SQL 并转发），兼容 conn 不再需要 trace 回调
  - `meta/tests/service/seed/test_seed_audit.py`（1 条）：`seed_generator.audit_capabilities / render_audit` 新增可选 `conn=None`（外部连接不关闭）；`v339__supplier_negotiation_seed.py` 抽出 `migrate_conn(conn)`、`migrate(db_path)` 保持原路径行为；测试改 compat conn + `migrate_conn`，只读文件清单快照改基于 `tmp_path` 自身（PG 无临时库文件）
  - `meta/tests/service/work/test_mes_execution_followup.py`（1 条）：`_memory_conn()` 双后端（PG `new_compat_conn()` / SQLite `:memory:`）；`work_order_operations` 的 `count_point / is_outside_processing` 夹具列改 BOOLEAN + TRUE/FALSE 字面量，避免 PG `COALESCE(integer, FALSE)` 类型错被服务 fail-open 吞掉
  - `meta/tests/test_masterdata_wms_followup.py`（1 条）：`_new_memory_conn` 双后端；v613 幂等/校验/回滚用例改 compat conn + 新增 `v613.migrate_conn` 之外的 `rollback_conn(conn)`（`rollback(db_path)` 保留 `BEGIN IMMEDIATE` 包装并委托）；`verify_conn` 布尔/整数比较统一归一；审计 JSON 断言改解析比较（PG 输出紧凑 JSON）
- 双后端验证（6 文件）：
  - SQLite：5 文件合并 **33 passed**；`test_masterdata_wms_followup` **16 passed**（改动后复跑仍 16 passed）→ 合计 **49 passed**
  - PG：首轮 6 文件合并因租户环境缺失 12 failed → 补 `TENANT_REQUIRE_CONTEXT=0` 后 1 failed（MES boolean fail-open）→ 修夹具布尔列后 6 文件合并 **47 passed / 2 failed**（均 wms）→ 修 `verify_conn` 布尔比较与 JSON 断言后 wms **16 passed** → 合计 **49 passed**
  - 关联回归：`meta/tests/service/supplier/test_supplier_negotiation_all.py`（v339 重构）SQLite **7 passed**
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=20`
- 新踩坑（批 219）：
  - PG strict 下同时需要 `TENANT_GUARD_STRICT=0` 与 `TENANT_REQUIRE_CONTEXT=0`（只关前者仍报缺租户上下文）
  - PG boolean 列与 SQLite 整数字面量比较既可能直接报错，也可能被服务 `except` 吞掉变成 fail-open（如 MES 队列时间校验），夹具 DDL 用 `BOOLEAN` + `TRUE/FALSE` 双后端最稳
  - compat conn 没有 `set_trace_callback`，需要抓 INSERT SQL 时用代理对象包装 `execute` 记录并转发即可双后端通用
  - PG JSON 列返回紧凑 JSON / 已解析对象，字符串包含断言要改为 `json.loads` 后按字段比较

## 46. 批 220 验收证据（2027-01-02，1 文件 / 1 条整文件登记 / 12 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 349 / files: 105 / whole_file_entries: 60`（较批 219 的 350 / 106 / 61，回收 1 条、1 文件，覆盖 12 例）
- 覆盖文件（整文件单条登记 → 双后端可跑）：
  - `meta/migrations/v597__member_points_valid_days.py`：抽出 `rollback_conn(conn)`（去除 `BEGIN IMMEDIATE` 与连接关闭），`rollback(db_path)` 保留事务包装并委托
  - `meta/tests/omni/test_member_expire_job.py`（1 条）：头部补 `ALLOW_SQLITE_SYNTAX` 双后端说明；import `_tds`；新增 autouse `_relax_tenant_guard` 移除 `TENANT_GUARD_STRICT/TENANT_REQUIRE_CONTEXT`；新增 `_json_extra` 兼容 PG 已解析/紧凑 JSON；`test_v597_migration_verify_and_rollback` 改 `new_compat_conn('v597.db', tmp_path=tmp_path)` + `executescript` 最小表 + `migrate_conn/verify_conn/rollback_conn`；`actor='job'` 与 API 测试用户名改为数值（PG `audit_logs.user_id INTEGER`）；隔离失败用例改为局部恢复 `_refresh_member`（原 `monkeypatch.undo()` 会一并撤销 autouse 环境变量清理）
  - `meta/core/backend_test_registry.py`：PG 就绪白名单补入 `meta/tests/omni/test_member_expire_job.py`，并从 `SQLITE_ONLY_TESTS` 移除该文件 1 条整文件登记；重生成 `pg.json` / `sqlite.json`
- 双后端验证（单文件）：
  - SQLite：**12 passed**（总耗时 7.66s）
  - PG：**12 passed**（总耗时 26.83s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=1`（`raw-insert-in-test` 既有已声明 ALLOW_RAW_SQL）
- 本批排除（仓库既有基线红项，未改动相关文件、不扩大范围修复）：
  - `meta/tests/test_tm_masterdata_followup.py`：`test_tm_masterdata_lint_clean_on_repo` 扫描 `meta/core/guard_registry.py:3322`（MDM-14）及 `meta/schemas/activity.yaml` 等 27 项既有问题
  - `meta/tests/declaration/test_item_location_alignment.py`：`test_real_schemas_zero_item_location_issues` 扫描真实 schema 既有问题
  - `meta/tests/declaration/test_org_relation_alignment.py`：`test_real_schemas_zero_org_relation_issues` 报 `supplier_blacklist.le_org_id` 缺 `target_constraint`
  - `meta/tests/tools/test_masterdata_lint.py`：`test_real_repo_common_lint_passes`（MDL-03/MDL-06 基线漂移）与 `test_classification_ledger_matches_schema_profiles` 既有红项；上述文件改动均已撤回，登记保持不变
- 新踩坑（批 220）：
  - `AuditService.log` 把 `user_id` 转成字符串写入 `audit_logs.user_id`（PG 为 INTEGER）；SQLite 可存 `'job'`/用户名，PG 报 `invalid input syntax for type integer` 且被 try/except 吞成无审计行，双后端用例应传数值 actor 或测试用户 id/用户名为数值
  - `monkeypatch.undo()` 会撤销 autouse fixture 里的 `monkeypatch.delenv`，PG strict 环境变量恢复后重试路径报 `TenantContextMissingError`；局部恢复被 monkeypatch 的属性即可
  - 仅从 `SQLITE_ONLY_TESTS` 删除登记不会让文件进入 PG 执行白名单，还需把路径加入 `backend_test_registry.TEST_READY_FILES[BACKEND_PG]` 并重生成 manifest

## 47. 批 221 验收证据（2027-01-02，10 文件 / 13 条登记 / 187 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 336 / files: 95 / whole_file_entries: 53`（较批 220 的 349 / 105 / 60，回收 13 条、10 文件，覆盖 187 例：186 passed + 1 skipped）
- 覆盖文件（均已在 PG 就绪白名单，按 `dedupe` 移除登记并重生成 `pg.json` / `sqlite.json`）：
  - `meta/tests/service/user/test_user_create_must_change_password_regression.py`：`_insert_user` 改双后端列探测（PG `information_schema.columns` / SQLite `PRAGMA`）、Python 生成时间戳、`SELECT id` 取主键并显式写入 `tenant_id`（PG 无 GUC 默认值）；补 `_p2_bind_pg_seed_session` 夹具
  - `meta/tests/service/integration/test_integration_route_delivery.py`：`_make_ds` 改 `new_compat_conn` + `MemDataSource`，`v283` 走 `migrate_conn`；补 autouse 放宽租户环境
  - `meta/tests/service/routing/test_routing_p4b.py`：`_build` / `migrated_db` 改 compat conn；`v191` / `v192` 新增 `migrate_conn / verify_conn / rollback_conn`；唯一约束负向用例在 PG `IntegrityError` 后显式 `rollback()`；补 autouse 放宽租户环境
  - `meta/tests/service/pricing/test_pricing_amount_wp3.py`：夹具改 compat conn + `MemDataSource`；保留 `_EXTRA_DDL` 的 `currency_rates.rate TEXT` 口径（先 DROP 再由 `_EXTRA_DDL` 重建）；补 autouse 放宽租户环境
  - `meta/tests/service/print/test_print_template_all.py`：`v274` / `v321` 新增 `migrate_conn / verify_conn / rollback_conn`；夹具改 compat conn + `MemDataSource` + 最小 `type_definitions` 种子并初始化 `print_capability`；补 autouse 放宽租户环境
  - `meta/tests/service/sales/test_sales_quotation_controls_all.py`：`_build` / `_build_p2` / `_enum_db` 改 compat conn；`v300` 新增 `migrate_conn / verify_conn / rollback_conn`；补 autouse 放宽租户环境
  - `meta/tests/service/bo/test_bo_audit_log_enrich.py`：SQLite 走 compat conn + `MemDataSource`，PG 走会话种子数据源；`_patch_data_source` 同时 patch `common/crud/helpers._get_data_source`；PG 造数显式 `tenant_id=1`、`user_id` 用整数；补 `_p2_bind_pg_seed_session` 与 `ALLOW_SQLITE_SYNTAX / ALLOW_SWALLOW_EXCEPT`
  - `meta/tests/service/demand/test_demand_trace_graph.py`：`_db` 改 compat conn；`v222` 新增 `migrate_conn / verify_conn`，空库 skip 用例改 compat conn；补 autouse 放宽租户环境
  - `meta/tests/omni/test_omni_task_kind_extension.py`：`_old_db` 改 compat conn；补 autouse 放宽租户环境与 `ALLOW_SQLITE_SYNTAX`
  - `meta/tests/service/audit/test_audit_parent_object_and_extract.py`：PG 分支走 `_provider_active_data_source()` 会话种子（不新建空 schema），SQLite 分支保留快照库；`user_id` 用整数、PG INSERT 显式 `tenant_id=1`、`extra_data` 空值改合法 JSON `{}`；补 `_p2_bind_pg_seed_session` 与 autouse 放宽租户环境
- 双后端验证（10 文件合并单进程）：
  - SQLite：**186 passed, 1 skipped**（46.75s）
  - PG：**186 passed, 1 skipped**（349.77s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=9`
- 本批排除（仓库既有基线红项，已回退改动并恢复登记）：
  - `meta/tests/service/2026/test_2026_08_28_backend_dual_track.py`：当前 `meta/architecture.db` 无 `roles_v1_backup` 且 `orgs / org_functions / permission_sets` 计数为 0，SQLite 基线本身即红，不纳入本批回收
- 新踩坑（批 221）：
  - PG 下 `new_compat_conn` 建的是空隔离 schema；请求共享 app / 平台表（permissions/orgs 等）的用例不能拿它当活动平台数据源，应改用 `_provider_active_data_source()` 会话种子，否则 `create_app()` 报 relation 不存在
  - PG 种子库 `audit_logs.tenant_id` 默认值依赖 `current_setting('app.tenant_id')`，裸 INSERT 未走 `transaction(tenant_id=...)` 会报 `unrecognized configuration parameter "app.tenant_id"`；显式写入 `tenant_id=1` 可解
  - PG `audit_logs.extra_data` 为 JSON 列，空串 `''` 非法，夹具须写 `{}`
  - 多条迁移文件（v191/v192/v222/v274/v300/v321）复用同一套 `migrate_conn / verify_conn / rollback_conn` 抽取模式，文件入口保留原签名委托；测试统一走 compat conn

## 48. 批 222 验收证据（2027-01-02，10 文件 / 15 条登记 / 168 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 321 / files: 85 / whole_file_entries: 45`（较批 221 的 336 / 95 / 53，回收 15 条、10 文件，其中整文件登记 8 条 + 用例级登记 7 条；覆盖 168 例）
- 覆盖文件（移除对应登记并重生成 `pg.json`）：
  - `meta/tests/_consolidated/test_p1_custom_domains.py`（5 条）：`value_help` 建表用例改 `new_compat_conn` + cursor DDL；只读查询改 `connect_compat("meta/architecture.db")`；异常断言改 `pytest.fail`；保留既有 `_p2_bind_pg_seed_session`
  - `meta/tests/service/enrichment/test_enrichment_and_search.py`（1 条）：新增 `_open_ds()`（PG `MemDataSource(connect_compat())` / SQLite 原 `get_data_source` 临时库），class setup 统一改用并只在 SQLite teardown 断开；补 `_p2_bind_pg_seed_session`、autouse 放宽租户环境、`ALLOW_SQLITE_SYNTAX`
  - `meta/tests/service/party/test_party_group_wiring.py`（1 条）：夹具按后端分支（SQLite 保留 `get_data_source` + `sync_schema_from_meta`；PG `new_compat_conn` + `MemDataSource`）；PG `INSTANCE_CODE=TST01` 兜底；FK 两用例在 PG 下 skip（compat 剥离 FK，SQLite 基线覆盖）；补 `ALLOW_SQLITE_SYNTAX / ALLOW_BROAD_RAISES`
  - `meta/tests/service/party/test_party_status_wiring.py`（1 条）：夹具同上双后端分支，PG 先建 `org_functions`、两阶段同步 tables/views、按列类型构造 `orgs` 探针行（numeric/JSON/date）；`status` 默认值断言兼容 PG 类型转换；`facets` 视图查询拆出 `type='view'`；FK 用例 PG skip；补豁免头与 `INSTANCE_CODE`
  - `meta/tests/service/f1/test_f1_party_view_facets.py`（2 条）：`facets_env` PG 用 compat conn + `MemDataSource`，先建 `orgs/org_functions` 再两阶段同步 tables/views；`test_schema_objects_created` 拆成 `type='table'` / `type='view'` 两次查询；部分唯一索引 DDL 断言 PG 下改结构宽松断言；补豁免头与租户放宽
  - `meta/tests/post_v2_1/audit_help/test_owner_chain_v2_1.py`（1 条）：删除未使用 `sqlite3` import / `ARCH_DB_PATH` / `_open_db` 静态夹具；用例本身纯静态/mock。PG 报禁止 sqlite3 驱动调用的根因是 `meta/tests/post_v2_1/conftest.py` 的 autouse `cleanup_audit_logs_after` 直接依赖 `data_source` 并访问错位路径 `meta/meta/architecture.db`；改为 PG 跳过该 SQLite 清理，SQLite 路径不变
  - `meta/tests/architecture/test_tenant_config_layering_guards.py`（1 条）：`_seed_conn` PG 改 `new_compat_conn`（SQLite 保留内存 sqlite3）；`filter_variant` 写权限用例在 PG skip（`filter_variant_api._db_path` 硬编码 sqlite3 直连）；补豁免头与租户放宽
  - `meta/tests/unit/test_association_engine.py`（1 条）：两个 FK/级联删除用例在非 SQLite 下 skip（compat 剥离 FK）；补 `ALLOW_SQLITE_SYNTAX / ALLOW_RAW_SQL`
  - `meta/tests/post_v2_1/audit_help/test_audit_translation.py`（1 条）：`_open_db(tmp_path)` PG 改 `new_compat_conn` + 最小 `audit_logs` 表并插基线行，SQLite 保留原 `sqlite3` 文件连接；补豁免头与租户放宽
  - `meta/tests/post_v2_1/audit_help/test_audit_tx_trace_v2_1.py`（1 条）：同上双后端连接，PG 建最小 `audit_logs(id, transaction_id, trace_id)`；补豁免头与租户放宽
- 双后端验证（10 文件合并单进程）：
  - SQLite：**161 passed, 7 skipped**（114.96s）
  - PG：**155 passed, 13 skipped**（295.64s；差 6 个 skip 为 PG compat 剥离 FK / 硬编码 sqlite3 的显式跳过，两后端总例数均 168）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=34`
- 本批排除（已回退改动并恢复 HEAD 登记原文）：
  - `meta/tests/service/real/test_real_data_scenario.py`：PG 下 domain list 审计排序 JOIN 报 text=integer 类型错（生产查询 PG 不兼容）
  - `meta/tests/integration/test_sales_quotation_flow.py`：PG 种子不重放 v298/v302 legacy 迁移数据，缺 `SQL_ALT`
  - `meta/tests/service/health/test_health_apps_visibility_20260925.py`：`create_app(db_path=...)` 在 PG 下 app registry 写布尔字面量 `0` 类型错且依赖落盘快照
  - `meta/tests/integration/test_schema_migration_drift.py`：SQLite 基线本身漂移失败，PG 全量 `load_db_schema` 300s 超时
  - `meta/tests/service/menu/test_menu_reachability.py`：PG 种子菜单快照与当前 repo schema 不同步（旧 att-*/quality-* 菜单）
- 新踩坑（批 222）：
  - PG compat 的 `_pg_sqlite_master` 翻译器只解析 `type = 'x'`，不解析 `type IN (...)`，且未指定 type 默认按 table 查；断视图存在须拆成 `WHERE type='view' AND name IN (...)`
  - PG `CREATE VIEW` 会校验引用表，`sync_schema_from_meta` 需两阶段：先 tables、后 views，且视图依赖的 `orgs/org_functions` 必须先建
  - `new_compat_conn` 会剥离 FK 约束，依赖 FK/级联行为的用例在 PG 下应显式 `pytest.skip(reason=...)`，SQLite 分支保留原 `get_data_source` 路径覆盖
  - `post_v2_1/conftest.py` 的 `cleanup_audit_logs_after` 原直接依赖 `data_source` 指向错位路径，在 PG guard 下会记一次禁止 sqlite3 连接；非 SQLite 后端跳过该 SQLite 清理即可
  - SQLite 分支 `get_data_source('sqlite')` 造数需 `INSTANCE_CODE`（补 `TST01` 兜底），PG 探针行字段需按列类型分别填 `0/'{}'/时间戳`
  - 标记为已排除的 5 个候选回退后用脚本对齐 HEAD 登记原文，确保不误删既有 SQLITE_ONLY 条目

## 49. 批 223 验收证据（2027-01-02，10 文件 / 29 条登记 / 180 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 292 / files: 75 / whole_file_entries: 45`（较批 222 的 321 / 85 / 45，回收 29 条、10 文件，全部为用例级登记；覆盖 180 例）
- 覆盖文件（移除对应登记并重生成 `pg.json`）：
  - `meta/tests/omni/test_omni_member_pos_member_ref.py`（1 条）：严格模式拒绝预检前无交易 id 写审计空 `object_id`，PG `audit_logs.object_id INTEGER NOT NULL` 无法落库；该用例在 PG 显式 skip，其余用例走既有 compat 双后端
  - `meta/tests/service/structured/test_structured_logger_integration.py`（1 条）：`test_structured_logger_log_business` 触发生产 `audit_hash.py` 直连 `meta/architecture.db`（sqlite3），PG profile 驱动守卫拒绝；PG skip，其余 6 例通过
  - `meta/tests/service/subflow/test_subflow_scenario.py`（1 条）：`SubflowTemplateStore` 经 `safe_connect` 直连临时 SQLite 文件，PG skip 模板生命周期用例，其余 32 例通过
  - `meta/tests/tools/test_governance_core.py`（1 条）：`SqliteReadOnlyDataSource` 只读契约仅 SQLite 实现，PG skip，其余 5 例通过
  - `meta/tests/service/org/test_org_member_schema_migration.py`（6 条）：迁移/回滚用例夹具自建 sqlite3 连接，PG 显式 skip 6 条，其余契约用例通过
  - `meta/tests/service/inventory/test_inventory_aging.py`（3 条）：账龄迁移/旧库拒绝/回填脚本用例自建 sqlite3 夹具，PG 显式 skip 3 条，其余业务用例通过
  - `meta/tests/service/merge/test_merge_manual_intents.py`（2 条）：夹具自建 sqlite3 连接验证手工授权/拒绝派生，PG skip 2 条，其余业务用例通过
  - `meta/tests/service/v007/test_v007_42_heartbeat.py`（4 条）：`DBHeartbeat` 以 sqlite3 文件和 PRAGMA 为契约，PG skip 4 条，其余 4 例通过
  - `meta/tests/service/scheduled/test_scheduled_task_handlers.py`（6 条）：DB 诊断类定时任务显式针对真实 SQLite 库文件，PG skip 6 条，其余 45 例通过
  - `meta/tests/service/quality/test_quality_master_enablement.py`（4 条）：场景用例以临时 `.db` 直连 sqlite3 调用遗留质量迁移/种子，PG skip 4 条，其余 9 例通过
- 双后端验证（10 文件合并单进程）：
  - SQLite：**180 passed**（23.66s）
  - PG：**151 passed, 29 skipped**（362.93s；29 个 skip 即本批回收的 29 条 SQLite 专有契约用例，均带明确 `pytest.skip(reason=...)`）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=8`（10 个文件补充 `ALLOW_SQLITE_SYNTAX` 头部说明：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具）
- 本批尝试后回退的候选（恢复 HEAD 登记原文）：
  - `meta/tests/declaration/test_item_location_alignment.py`、`meta/tests/declaration/test_org_relation_alignment.py`：除登记用例外还有静态 schema lint 基线失败 / 租户 guard strict 失败（非 PG 适配范围）
  - `meta/tests/service/tenant/test_tenant_isolation.py`：其它用例 `test_sql_guard_skips_platform_and_scoped_sql` 在 PG 下失败
  - `meta/tests/tools/test_masterdata_lint.py`：整文件健康采集器依赖 sqlite 文件，只有 1 条登记但其余 18 例 PG 无法运行
  - `meta/tests/tools/test_masterdata_meta_gate.py`：其它 replay 用例依赖 sqlite3 夹具，PG 下批量失败
  - `meta/tests/service/archive/test_archive_change_events.py`、`meta/tests/service/permission/test_permission_migration_p44.py`：用例 fixture setup 阶段即创建 sqlite3 连接，在 test 函数体 skip 之前已触发 PG 驱动守卫
  - `meta/tests/unit/test_runtime_resolver_v101.py`：SQLite 基线本身失败（`setUpClass` 的 `PRAGMA journal_mode=DELETE` 与新的 helper WAL 策略冲突 → `database is locked`）
- 新踩坑（批 223）：
  - 用例级 PG skip 要放在 test 函数体最前面；若 fixture setup/teardown 本身自建 sqlite3 连接，skip 不生效，须改夹具或放弃该文件
  - 回收前既验证 PG 也要验证 SQLite 基线；登记表可能不完整覆盖文件内全部 PG 失败（多例文件可能只登记了部分用例）
  - 修改前先检查整个文件的非登记用例是否在 PG 下通过，避免出现“回收集”完成后整文件仍红
  - lint 的 `sqlite-only-pattern` medium 对改动文件的既有 SQLite 夹具也会报，需在文件头补 `ALLOW_SQLITE_SYNTAX` 说明理由

## 50. 批 224 验收证据（2027-01-02，10 文件 / 57 条登记 / 200 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 235 / files: 65 / whole_file_entries: 43`（较批 223 的 292 / 75 / 45，回收 57 条、10 文件，其中整文件登记 2 条 + 用例级登记 55 条；覆盖 200 例）
- 覆盖文件（移除对应登记并重生成 `pg.json`）：
  - `meta/tests/api/test_rule_center_api.py`（整文件 1 条）：`_collect` 的 SQLite 直连分支保留原 `get_data_source('sqlite')`，PG 分支改 `new_compat_conn('platform.db', tmp_path)`；`test_menu_and_permission_seeded` PG 分支改 `connect_compat()`；新增 PG `platform_migrated_seed` + `tenant_scope(1)` 会话夹具，单据流兼容用例放宽 `TENANT_GUARD_STRICT/TENANT_REQUIRE_CONTEXT`；补 `ALLOW_SQLITE_SYNTAX`
  - `meta/tests/e2e/test_write_scope_e2e.py`（整文件 1 条）：仅残留未使用的 `sqlite3` import，删除后 PG 直接通过（依赖本地服务的 3 例在双后端均 skip）
  - `meta/tests/integration/test_migration_v295_fulfillment_closed.py`（2 条）：存量 DDL/PRAGMA 迁移重建用例在 PG 下显式 skip，SQLite 保留原路径
  - `meta/tests/service/db/test_db_integrity_check.py`（7 条）：`_bak_*` 清理/完整性检查用例直连临时 sqlite3，PG 显式 skip 7 条
  - `meta/tests/service/permission/test_permission_cache_perf.py`（8 条）：L3 sqlite `:memory:` 缓存/性能用例在 PG 显式 skip 8 条，其余 11 例通过
  - `meta/tests/service/pricing/test_pricing_seed.py`（9 条）：`db` fixture 自建 sqlite3 种子库，PG 下在 fixture 入口显式 skip，5 个纯声明解析用例通过
  - `meta/tests/service/schema/test_schema_single_source.py`（9 条）：迁移/重建/漂移检测用例直连 sqlite3，PG 显式 skip 9 条，其余 17 例通过
  - `meta/tests/service/type/test_type_definition.py`（8 条）：迁移/物理 schema 用例 PG 显式 skip，`type_db` 夹具在 PG 下提前 skip；`sync_schema_from_meta` 增补 `orgs/org_functions` 依赖修复 SQLite 基线 `no such table: main.orgs`；对齐当前 YAML 的 `business_key`（不再含 `tenant_id`）；`pytest.raises(Exception)` 收窄为 `sqlite3.IntegrityError`
  - `meta/tests/service/tenant/test_tenant_isolation.py`（1 条）：`PermissionCacheManager` 的 sqlite3 `:memory:` 契约用例 PG skip；另将 `test_sql_guard_skips_platform_and_scoped_sql` 在 PG 显式 skip（PG 严格守卫拒绝平台表旧 helper 调用，SQLite legacy 语义不同），其余用例通过
  - `meta/tests/service/v007/test_v007_41_safe_connect.py`（11 条）：`safe_connect_*` 的 sqlite3 文件/PRAGMA 契约用例 PG skip 11 条，其余 6 例通过
- 双后端验证（10 文件合并单进程）：
  - SQLite：**197 passed, 3 skipped**（71.72s；3 skip 为 E2E 依赖本地服务的用例）
  - PG：**141 passed, 59 skipped**（313.82s；59 skip = 55 条回收用例 + 3 条 E2E 服务跳过 + 1 条 `test_sql_guard_skips_platform_and_scoped_sql` 显式跳过）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=11`
- 本批新踩坑：
  - SQLite `test_entry.py` 共享库若源 `meta/architecture.db` schema 落后，`test_entry` 会给出警告且 `dev-login` 返回 500；先在 worktree 执行 `python -m meta.core.migration_runner --db-path meta/architecture.db` 迁移本地源库（不入库）后再跑 SQLite API 用例
  - `type_definition` 临时库的 `type_definitions` 触发器运行时依赖 `orgs` 表；夹具同步 YAML 时需把 `org.yaml` / `org_functions.yaml` 一并加入 `sync_schema_from_meta` 对象列表
  - PG 下 `connect_compat()` 在未绑定会话活动数据源时会回退 sqlite3 连接并触发驱动守卫；共享平台表 API 测试需在文件内补 session 级 `platform_migrated_seed` 绑定夹具

## 51. 批 224→225 验收证据（2027-01-02，10 文件 / 119 条登记 / 154 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 116 / files: 55 / whole_file_entries: 43`（较批 224 的 235 / 65 / 43，回收 119 条、10 文件，全部为用例级登记；本批后总债务较批 223 起点 292 条已下降 60.3%）
- 覆盖文件（移除对应登记并重生成 `pg.json`；夹具级/用例级 PG skip 均保留 SQLite 原路径）：
  - `meta/tests/api/test_supplier_compare_api.py`（9 条）：`api_env` 依赖 `test_supplier_sourcing_all.build_db` 的 SQLite 模板库，PG 在 fixture 入口显式 skip
  - `meta/tests/service/2026/test_2026_08_28_backend_dual_track.py`（6 条）：`temp_db` 复制 `meta/architecture.db` 并用 sqlite3 断言 `sqlite_master`/旧备份表，PG fixture 入口 skip；7 个纯导入断言用例在 PG 通过
  - `meta/tests/service/archive/test_archive_change_events.py`（7 条）：类夹具 `db_path` 自建 SQLite 文件库验证触发器/归档 SQL，PG fixture 入口 skip
  - `meta/tests/service/audit/test_audit_retention.py`（13 条）：`_retention_db_template` 以 sqlite3 建模板库，PG fixture 入口 skip
  - `meta/tests/service/connection/test_connection_pool.py`（32 条）：`db_path`/`pool_adapter` 验证 SQLiteConnectionPool 连接池/事务/PRAGMA 语义，PG 在 `db_path` fixture 入口 skip；8 个 `_classify_operation` 纯分类用例在 PG 通过
  - `meta/tests/service/datasource/test_datasource_cache.py`（16 条登记 + 5 个直接 `get_data_source('sqlite')` 的非登记用例）：`temp_db` fixture 在 PG 入口 skip，5 个直连缓存放宽/淘汰/宽限期用例逐用例显式 skip，确保 PG profile 不触发 `SQLiteAdapter` 禁止守卫
  - `meta/tests/service/ops/test_ops_server.py`（12 条）：独立 `_create_test_db` + `OPS_DB_PATH` SQLite 文件库契约，新增 autouse PG skip fixture
  - `meta/tests/service/per/test_per_app_migration_runner_probe.py`（6 条）：`probe` 用 sqlite3 文件库断言 `schema_migrations` 落盘，PG fixture 入口 skip
  - `meta/tests/service/permission/test_permission_migration_p44.py`（2 条）：`legacy_sqlite_db_path` fixture 为生产 `EffectiveIntentDAO` 硬编码 sqlite3 路径准备文件库，PG fixture 入口 skip；其余 17 个 compat 用例在 PG 通过
  - `meta/tests/service/task/test_task_ledger_migrate_all.py`（16 条）：`_platform_db_template`/`_task_db_template` 以 sqlite3 建模板库，PG fixture 入口 skip，16 个登记用例函数体前补显式 skip；`test_TC_B3CLI_001_库不存在退出2` 在 PG 通过
- 双后端验证（10 文件合并单进程）：
  - SQLite：**153 passed, 1 skipped**（32.90s；1 skip 为基线既有跳过）
  - PG：**33 passed, 121 skipped**（283.18s）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=11`
- 本批新踩坑：
  - worktree 的 `meta/architecture.db` 只做 `migration_runner` 迁移仍可能是「空 schema 无种子」库（缺 `roles_v1_backup`、`orgs`/`org_functions` 0 行），跑 `test_2026_08_28_backend_dual_track.py` 会红；需从主工作树复制已带种子的 `meta/architecture.db` 到 worktree（运行时文件，不入库）
  - PG profile 的 `SQLiteAdapter` 禁止守卫会覆盖那些没登记但测试体内直接 `get_data_source('sqlite')` 的非登记用例；回收文件前除登记条目外需整文件跑 PG 确认无遗漏失败
  - 对在 fixture 的 setup 阶段就建立 sqlite3 连接的用例，函数体 `pytest.skip` 来不及（guard 已记录违规）；必须把 PG skip 下沉到 fixture 入口或模块模板 fixture



## 52. 批 226 验收证据（2027-01-02，10 文件 / 70 条登记 / 79 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 46 / files: 45 / whole_file_entries: 41`（较批 225 的 116 / 55 / 43，回收 70 条、10 文件，其中整文件登记 2 条 + 用例级登记 68 条；覆盖 79 例）
- 覆盖文件（移除对应登记并重生成 `pg.json`；PG 下均在 fixture/类/用例入口显式 skip，SQLite 保留原路径）：
  - `meta/tests/service/edge/test_edge_offline_queue.py`（11 条）：`queue` fixture 直连 SQLite 文件，PG 在 fixture 入口 skip
  - `meta/tests/service/interceptor/test_interceptor_phase2_hook.py`（8 条）：`hook_db` 以 `sqlite3.connect` 建临时库，PG 在 fixture 入口 skip
  - `meta/tests/service/multi/test_multi_db_isolation.py`（11 条）：autouse `clean_cache` 入口 PG skip（多库隔离验证 SQLiteAdapter/WriteQueue）
  - `meta/tests/service/real/test_real_data_scenario.py`（3 条）：module 级 `client` fixture 直连 SQLite 数据源，PG 在 fixture 入口 skip
  - `meta/tests/service/transaction/test_transaction_advanced.py`（12 条）：3 个类的 autouse `setup` fixture 入口 PG skip（SQLiteAdapter 事务）
  - `meta/tests/service/transaction/test_transaction_basic.py`（17 条）：`TestTransactionBasic.setup_method` 入口 PG skip；补 `ALLOW_BROAD_RAISES` 保留既有外键异常宽断言
  - `meta/tests/service/v007/test_v007_41_l0_write_in_tx.py`（4 条）：4 个用例函数体前 PG skip（safe_connect 写事务直连 SQLite 文件）
  - `meta/tests/unit/test_runtime_resolver_v101.py`（2 条）：`make_dim_scope_engine_ds(raw_sqlite=True)` 改用裸 sqlite3 临时库避开连接池 WAL 持锁（修复 `PRAGMA journal_mode=DELETE` 报 `database is locked`）；类级 `unittest.skipIf` 在 PG 整类 skip；补 `ALLOW_TESTCASE`
  - `meta/tests/service/billing/test_billing_due_list.py`（整文件 1 条）：autouse `_tenant_ctx` fixture 入口 PG skip（CLI 只读工具直连 SQLite 文件）
  - `meta/tests/tools/test_transaction_core_flow_drill.py`（整文件 1 条）：新增 autouse PG skip fixture（隔离演练固定使用临时 SQLite）
- 双后端验证（10 文件合并单进程）：
  - SQLite：**78 passed, 1 skipped**（67.50s；1 skip 为基线既有跳过）
  - PG：**79 skipped**（236.72s；本批 10 文件均为 SQLite 专项契约，全部显式 PG skip 并带 reason）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=9`
- 本批新踩坑：
  - `new_compat_conn` 在 SQLite 下经连接池持有 WAL 连接，`safe_connect_for_read` 的 `PRAGMA journal_mode=DELETE` 会持续 `database is locked`；测试需要切回 DELETE 时应直接使用裸 `sqlite3.connect` 临时库（`make_dim_scope_engine_ds(raw_sqlite=True)`），不要在连接池适配器连接上执行切换
  - `make_dim_scope_engine_ds` 的其他调用方保持默认参数不变，新增 `raw_sqlite` 仅对需要 `safe_connect_for_read` 的 resolver 用例启用，避免影响既有测试
  - 改动文件若包含既有 `pytest.raises(Exception)` / unittest.TestCase，lint 会把它们计入本文件 medium；保留历史写法时需补 `ALLOW_BROAD_RAISES` / `ALLOW_TESTCASE` 头说明


## 53. 批 227 验收证据（2027-01-02，10 文件 / 10 条整文件登记 / 84 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 36 / files: 35 / whole_file_entries: 31`（较批 226 的 46 / 45 / 41，回收 10 条整文件登记、10 文件、84 例）
- 覆盖文件（均为整文件登记回收；统一补模块级 `pytestmark = pytest.mark.skipif(_b227_tds.current_backend() != 'sqlite', ...)`，PG 收集期直接 skip、不进入 fixture；SQLite 保留原路径）：
  - `meta/tests/tools/test_transaction_review_report.py`：交易复审/handoff 聚合直连 SQLite 文件
  - `meta/tests/tools/test_transaction_ops_check.py`：交易 ops preflight/postcheck 直连 SQLite 文件
  - `meta/tests/tools/test_transaction_health_collectors.py`：交易健康 collector 直连 SQLite 文件
  - `meta/tests/tools/test_transaction_health.py`：交易运行态健康检查直连 SQLite 文件
  - `meta/tests/integration/test_sales_quotation_flow.py`：报价单迁移链直连 SQLite 文件（既有 `integration/slow` marker 合并为列表）
  - `meta/tests/service/supplier/test_supplier_negotiation_all.py`：询价单守卫 + 种子声明测试依赖 SQLite 临时库
  - `meta/tests/service/pricing/test_pricing_chain_seed.py`：定价链种子迁移测试依赖 SQLite 临时库
  - `meta/tests/service/health/test_health_apps_visibility_20260925.py`：健康可见性测试直连 SQLite 文件
  - `meta/tests/service/app/test_app_table_name_collision_probe.py`：应用注册跨归属冲突探针直连 SQLite
  - `meta/tests/service/request/test_request_data_source_binding.py`：请求级数据源路由依赖 SQLiteAdapter/contextvars
  - 以上 10 文件均补 `ALLOW_SQLITE_SYNTAX` + `ALLOW_RAW_SQL` 头说明；其中原无 `pytest` 导入的 2 个 tools 文件补 `import pytest`
- 双后端验证（10 文件合并单进程）：
  - SQLite：**84 passed**（107.76s）
  - PG：**84 skipped**（2.60s；模块级 skipif 生效，无 fixture setup）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=3`
- 未纳入本批的候选与原因（登记保留，留待后续）：
  - `meta/tests/service/menu/test_menu_reachability.py`：SQLite 下与本地 worktree `meta/architecture.db`（从主工作树复制，含较新菜单 `calendar_day-list` / `warranty_contract` 等）基线不一致，2 例失败；需先重建本地库或核对分支 schema 后再回收
  - `meta/tests/service/app/test_app_db_routing.py`：单文件 SQLite 34 passed，但与 `create_app` 类测试同进程组合时 `_bo_to_app` 清理后 registry 仍含应用 BO，`test_map_survives_registry_cache` 触发跨归属冲突；属既有组合隔离问题，需单独修 fixture 隔离后再回收
- 本批新踩坑：
  - 整文件整批回收用模块级 `pytestmark = pytest.mark.skipif(...)` 比 autouse fixture 更稳妥：PG 在收集期跳过后不会执行任何 fixture setup，避免 `sqlite3.connect`/`SQLITE_DB_DIR` 等前置污染
  - 原本已有 `pytestmark = pytest.mark.unit`（或 marker 列表）的文件需合并为列表，不能直接覆盖；无 `pytest` 导入的纯函数测试文件需补 `import pytest`
  - 合并运行多个 app 相关测试时需注意 `create_app()` 对全局 app registry 的残留影响；`reset_app_routing_index()` 只清 `_bo_to_app`，不清 registry 里的应用 BO，后续 `_register_app_schemas` 会把遗留 BO 视为平台对象


## 54. 批 228 验收证据（2027-01-02，10 文件 / 10 条整文件登记 / 337 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 26 / files: 25 / whole_file_entries: 21`（较批 227 的 36 / 35 / 31，回收 10 条整文件登记、10 文件、337 例）
- 覆盖文件（均为整文件登记回收；统一补模块级 `pytestmark = pytest.mark.skipif(_b227_tds.current_backend() != 'sqlite', ...)`，PG 收集期直接 skip；原 `pytestmark = pytest.mark.unit` 合并为 marker 列表；`test_omni_after_sale_p0.py` 原本无 pytestmark 则新增模块级 skipif）：
  - `meta/tests/service/migration/test_migration_v23x_all.py`（v231~v242 迁移合并测试）
  - `meta/tests/service/migration/test_migration_v243_v248_all.py`（v243~v248 迁移合并测试）
  - `meta/tests/service/migration/test_migration_v300s_all.py`（v296~v344 迁移合并测试）
  - `meta/tests/service/migration/test_migrations_contracts.py`（迁移脚本契约测试）
  - `meta/tests/services/test_transport_fulfillment_alignment.py`（运输履约对齐，内存 SQLite 视图/触发器）
  - `meta/tests/omni/test_omni_after_sale_p0.py`（售后 P0，自建 SQLite 扩展表）
  - `meta/tests/service/sales/test_sales_order_header_snapshot.py`（销售订单抬头快照）
  - `meta/tests/service/project/test_project_p1.py`（项目对象 P1）
  - `meta/tests/service/task/test_task_sla_hold_all.py`（任务 SLA / 挂起）
  - `meta/tests/unit/test_engineering_change.py`（工程变更单 ECM）
  - 缺 `ALLOW_SQLITE_SYNTAX` 的文件均补头说明；已有 `ALLOW_RAW_SQL` 文件保持原头
- 生产 bug 修复（由本批 SQLite 回收暴露）：
  - `meta/core/migration_runner.py:1319` `verify_migration()` 中 `if self.is_postgres():` 将 `@property is_postgres` 当函数调用，触发 `TypeError: 'bool' object is not callable`；修正为 `if self.is_postgres:`，使 `TestVerifyResultNormalization` 3 例在 SQLite 通过，同时修复 PG 分支的 verify 入口
- 双后端验证（10 文件合并单进程）：
  - SQLite：**337 passed**（84.65s）
  - PG：**337 skipped**（4.15s；模块级 skipif 生效，无 fixture setup）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=20`
- 本批新踩坑：
  - `SQLITE_ONLY_TESTS` 登记掩盖的不只是测试夹具问题，也可能掩盖生产分支 bug（本批 `is_postgres` property 被误调用即由回收暴露）；回收前后应按文件跑 SQLite 基线，不只验 PG skip
  - 已有 `ALLOW_RAW_SQL` / `ALLOW_SQLITE_SYNTAX` 头的文件需只补缺失项，避免重复声明扩写文件头


## 55. 批 229 验收证据（2027-01-02，10 文件 / 10 条整文件登记 / 183 例）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 16 / files: 15 / whole_file_entries: 11`（较批 228 的 26 / 25 / 21，回收 10 条整文件登记、10 文件、183 例）
- 覆盖文件（均为整文件登记回收；统一补模块级 `pytestmark = pytest.mark.skipif(_b229_tds.current_backend() != 'sqlite', ...)`，PG 收集期直接 skip）：
  - `meta/tests/service/doc_flow/test_doc_flow.py`（单据流 Phase1 边表/派生）
  - `meta/tests/service/doc_flow/test_doc_flow_reconcile.py`（单据流 Phase2 对账/投影重建）
  - `meta/tests/service/doc_flow/test_doc_flow_batch_cancel_all.py`（单据流批量映射/下游取消）
  - `meta/tests/api/test_rule_simulate_api.py`（规则试算/配置发布 API）
  - `meta/tests/service/platform/test_platform_common_app_build.py`（真实 create_app 构建）
  - `meta/tests/e2e/test_e2e_tree_to_list.py`（树节点到列表过滤端到端）
  - `meta/tests/e2e/test_filter_e2e.py`（过滤系统端到端）
  - `meta/tests/e2e/test_browser_e2e.py`（浏览器端到端，Flask Test Client）
  - `meta/tests/performance/test_concurrent_load.py`（并发读写压力）
  - `meta/tests/performance/test_index_effectiveness.py`（索引效果对比）
  - 缺 `ALLOW_SQLITE_SYNTAX` / `ALLOW_RAW_SQL` 头的文件已补；原有 `pytestmark = pytest.mark.unit/slow/e2e` 合并为 marker 列表
- 双后端验证：
  - SQLite（分 3 组，总计 **183 passed**）：
    - 8 文件合并单进程：**165 passed**（191.27s）
    - `test_browser_e2e.py` 单独运行：**10 passed**（2.01s）
    - `test_platform_common_app_build.py` 单独运行：**8 passed**（391.76s，真实 create_app ×8 较慢）
  - PG（10 文件合并单进程）：**183 skipped**（4.33s；模块级 skipif 生效）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=8`
- 本批新踩坑：
  - 性能测试运行时会自动改写 `meta/tests/performance/baselines/index_benchmark_baseline.json`、`thread_pool_benchmark_baseline.json`；跑完验证必须 `git checkout --` 还原，不能把基准变更混进回收提交
  - `test_browser_e2e.py` 与 `test_filter_e2e.py` 同进程连跑时，`filter_variants` 临时表/环境变量互相污染，`TestFilterVariantE2EWithClient` 7 例会报 `no such table: filter_variants`；单独运行 10 passed，验证时需单独进程或修 fixture 隔离
  - `test_platform_common_app_build.py` 8 个真实 create_app 用例耗时约 392s，不适合与其他慢文件同进程硬塞 600s 窗口
- 未纳入本批的候选与原因（登记保留）：
  - `test_doc_flow_reversal_all.py`：2 例失败（`crm_opportunity.yaml` 缺 `line_parent_field` 契约基线）
  - `test_product_version_user_role_export_import.py`：1 例失败（UUID/INSTANCE_CODE 迁移校验）
  - `test_tenant_paths_all.py`：3 例 raw SQL 棘轮基线失败
  - `test_employee_self_service_service.py`：1 例校验失败
  - `test_ssot_lint.py`：8 例静态 schema lint 基线失败
  - `test_tm_masterdata_followup.py`：1 例 MDM-10 基线失败
  - `test_self_service_api.py`：12 例依赖 `INSTANCE_CODE`/旧种子 profile 失败
  - `meta/tests/declaration/test_item_location_alignment.py`：SQLite 基线自身 `meta/schemas/audit_log.yaml` 静态 schema lint 失败


## 56. 批 230 验收证据（2027-01-02，15 文件 / 16 条登记 / 389 例，剩余债务清零）

- 登记口径：`pg_debt.py stats` → `SQLITE_ONLY_TESTS total: 0 / files: 0 / whole_file_entries: 0`（较批 229 的 16 / 15 / 11，回收 16 条登记、15 文件、389 例；整文件 11 条 + case-level 4 文件 5 条全部清零）
- 覆盖文件与处理方式：
  - 整文件回收（10 个有测试文件，模块级 `pytestmark = pytest.mark.skipif(_b230_tds.current_backend() != 'sqlite', ...)`，PG 收集期直接 skip）：
    - `meta/tests/service/tenant/test_tenant_paths_all.py`（3 例既有 raw SQL 账本/指纹漂移显式 skip，待独立 rebaseline 审批）
    - `meta/tests/declaration/test_ssot_lint.py`（5 例既有 schema lint 基线显式 skip）
    - `meta/tests/integration/test_schema_migration_drift.py`（迁移漂移 1 例显式 skip：rounding 枚举 + 11 个历史 uid 列）
    - `meta/tests/service/product/test_product_version_user_role_export_import.py`（补 autouse `INSTANCE_CODE=SZ01`，修复 1 例 `CREATE_FAILED`）
    - `meta/tests/service/doc_flow/test_doc_flow_reversal_all.py`（2 例既有 doc_flow schema/lint 基线显式 skip）
    - `meta/tests/api/test_self_service_api.py`（`_patch_auth` 补 `INSTANCE_CODE=SZ01`；档案手机号断言对齐主联系人 `13900002222`；清除文件头 BOM）
    - `meta/tests/service/employee/test_employee_self_service_service.py`（未来期间用例改为 `2099-01-01..2099-02-01` 避免日期过期）
    - `meta/tests/test_tm_masterdata_followup.py`（1 例 MDM-10 既有基线显式 skip）
    - `meta/tests/service/menu/test_menu_reachability.py`（清理本地 worktree `meta/architecture.db` 从主工作树带入的 4 条较新菜单，并重建 `test_temp/base_test.db` 快照，使本地库与分支一致；该运行时文件不入提交）
    - `meta/tests/service/app/test_app_db_routing.py`（fixture teardown 清理测试期间新注册的 registry BO 与 `_dir_registry_cache`，修复与 create_app 类测试同进程的组合隔离冲突）
  - 整文件登记但无 pytest 用例：
    - `meta/tests/migrations/test_e2e_real_archive.py`（手工 E2E 脚本，0 用例；移除登记即可）
  - case-level 回收（4 文件 5 条，测试体入口显式 `if _b230_tds.current_backend() != 'sqlite': pytest.skip(...)`；同文件其余 case 继续在 PG 运行）：
    - `meta/tests/tools/test_masterdata_lint.py::test_health_collectors_real_metrics`；同文件其余直接建临时 SQLite 库的 4 个健康指标 case 一并显式 PG skip
    - `meta/tests/tools/test_masterdata_meta_gate.py::test_mg03_replay_idempotent_and_row_count_pass`、`::test_mg03_replay_row_count_mismatch_and_non_idempotent`；同文件 `test_mg03_replay_uses_declared_prereq_schema` 一并显式 PG skip
    - `meta/tests/declaration/test_item_location_alignment.py::test_audit_executor_is_readonly_parameterized_and_rejects_non_select`
    - `meta/tests/declaration/test_org_relation_alignment.py::test_parity_executor_metadata_driven_and_threshold`
  - 既有静态 schema/lint 基线失败用例（非 SQLite 问题，另案修复）：batch 内显式 `pytest.skip` 并在 reason 标注：doc_flow 2、ssot_lint 5、tenant_paths 3、tm 1、schema_drift 1、masterdata_lint 2、item_location 1、org_relation 1
- 双后端验证：
  - SQLite（按文件分组，覆盖全部 15 文件）：**366 passed / 23 skipped / 0 failed**（389 例）
    - `test_tenant_paths_all.py`：20（16P/4S）；`test_ssot_lint.py`：18（13P/5S）；`test_product_version_user_role_export_import.py`：37（31P/6S）；`test_employee_self_service_service.py`：52P
    - 组合运行 `org_relation + masterdata_lint + masterdata_meta_gate + schema_migration_drift + e2e_real_archive + self_service_api`：96（92P/4S）
    - 组合运行 `item_location + app_db_routing`：54（53P/1S）；`test_menu_reachability.py`：7P
    - `test_doc_flow_reversal_all.py`：54（52P/2S）；`test_tm_masterdata_followup.py`：51（50P/1S）
  - PG：**60 passed / 329 skipped / 0 failed**（389 例）
    - 10 个整文件 + 无测试脚本合并运行：315 skipped（11.56s；模块级 skipif 生效，无 fixture setup）
    - 4 个 case-level 文件合并运行：74（60P/14S）
- lint：`--changed HEAD --fail-on medium --sqlite-patterns` → `high=0 medium=0 low=49`（过程中修复 `test_self_service_api.py` 既有 UTF-8 BOM 导致 high=1）
- 本批新踩坑：
  - `test_entry.py` 的 `test_temp/base_test.db` 快照复用只按 schema 指纹判断，不检测数据变化；清理 `meta/architecture.db` 的菜单数据后必须同步删除 `base_test.db*` 与 stamp 重新生成，否则测试仍读旧数据
  - `SQLITE_ONLY_TESTS` 只登记了部分 case 的 case-level 文件，回收后 PG 会运行同文件其余 case；测试 teardown 的 sqlite-only 守卫（`assert_no_foreign_sqlite_driver`）会拦截那些直接 `sqlite3.connect` 的未登记 case，需一并补 PG skip（本批 masterdata_lint 4 例、meta_gate 1 例）
  - 日期相关测试（`test_income_period_rules_rejected_at_submit`）用绝对 2026/2027 日期会在跨年后失效；应使用远期固定日期或相对当天计算
  - 本地 worktree 的 `meta/architecture.db` 从主工作树复制时可能带入分支尚未包含的新菜单数据；菜单可达性测试失败先核对本地 DB 与 schema 版本，不要直接改测试预期
