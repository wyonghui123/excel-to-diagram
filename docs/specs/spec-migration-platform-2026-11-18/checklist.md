# 统一迁移平台 v3 — 验收清单

> 对照 `spec.md`（v3）与 `tasks.md`。全部条目已按 M0→M4 实施并实跑验证（2026-11-18）。

## 单一事实源

- [x] 迁移 run 只落 `task_runs`，`migration.run` 由 `job_definitions` 播种，未新建调度器/批次表/ETL。
- [x] `task_runs.status` 枚举未新增值；config partial 通过 `data.partial=True` 表达而非新状态。
- [x] `app_deployments`（v292）与 `migration_profiles`（v293）唯一索引首列均为 `tenant_id`，且两表都已加入 `TENANT_SCOPED_TABLES`。
- [x] 迁移模块无业务对象白名单（`meta/core/migration/` 内 grep 不到具体对象名硬编码分支）。

## 内核与协议

- [x] `MigrationAdapter` 五方法（plan/simulate/apply/verify/rollback）在 schema/data/config 三轨全部实现。
- [x] `compute_plan_hash` 只覆盖 kind/target/steps（去掉 `created_at`），同输入稳定；apply/verify/rollback 缺 `options.plan_hash` 或哈希不符 → `PLAN_STALE`。
- [x] 内核按 `kind` 取适配器，未注册 → `MODE_NOT_ALLOWED`；非法 mode 被拒。
- [x] `MigrationError` 九个错误码 + retry/manual/rollback 处置经 `_failed` 透传到 result。
- [x] result 归一化：`partial` + `by_object`，超 8KB 按 detail→mismatches→steps→by_object 顺序裁剪并标 `truncated`。
- [x] 审计失败只告警，不阻断 run；平台租户跨租户审计含 `actor_tenant_id/target_tenant_id`。

## 三轨行为

- [x] Schema：plan 只读；apply 以 `executed` 前后差集报告执行项；verify 输出漂移；rollback 只回滚最近一版，无历史 → `ROLLBACK_UNAVAILABLE`。
- [x] Data：`import_rows` 四模式（create/upsert/update_only/delete），delete 未授权 → `MODE_NOT_ALLOWED`；plan 只写 staging `pending` 且 `batch_no` 确定性幂等；simulate 不写业务表；rollback 只删本 run `created_ids`。
- [x] Config：plan 只读；apply 缺 compare → `COMPARE_REQUIRED`；同 release 共用 `release_id`；失败不写 applied 行（partial）；rollback 依 `previous_version + rollback_ref` 逆序复原并写 `rolled_back`。
- [x] profile 全部字段/必填/唯一/枚举/外键/依赖来自 `registry`；stored 结构与现算不一致 → `TARGET_DRIFT`；仅显式 `rename_from` 允许重命名，未映射 → `UNMAPPED_TARGET`。

## 工件与运维

- [x] `ArtifactStore` 落盘 `.runtime/migration/<tenant_id>/<run_key>/`，组件消毒防穿越，保留 30 天（`cleanup`）。
- [x] staging `purge_expired` 只清非错误批次；含 `invalid`/`error_code` 的批次永久保留。
- [x] CLI `python -m meta.tools.migration <kind> <mode> --target ...` 串起 `JobRunStore` + 内核，退出码 0/1/2。

## 测试证据（`python d:\filework\test.py --file <abs>`）

- [x] `test_import_behavior_lock.py` 12 passed
- [x] `test_migration_kernel.py` 13 passed（含 compare 模式 2 条）
- [x] `test_migration_schema_adapter.py` 7 passed
- [x] `test_migration_data_adapter.py` 13 passed
- [x] `test_migration_profile_derive.py` 12 passed
- [x] `test_migration_config_adapter.py` 7 passed
- [x] `test_migration_run_integration.py` 2 passed
- [x] `test_migration_cli.py` 4 passed
- [x] `test_migration_platform_scope.py` 4 passed
- [x] 回归：`test_job_handlers.py`、`test_job_admin_api.py`、`test_app_installer.py` 17 passed、`test_import_force_override_v2_1.py` 22 passed
- [x] `test_import_export_api.py` 147 passed / 5 skipped（慢测试，首次被 STALL-GUARD 终止后调高阈值复跑）

## 已知遗留

- [x] M0-01：开发库已完成迁移（2026-11-19）。`schema_migrations` 270 条 / max id 296，v286/v292/v293 均 SUCCESS；`tenants`、`task_runs.tenant_id`、`app_deployments`、`migration_profiles`、`job_definitions.code='migration.run'` 全部验证通过。漂移 201 → 21（14 类型 + 7 CHECK，均为既有）。剩余 28 个 pending 均为历史脚本（无 `migrate()`/prereq MISSING/6 个既有 FAILED）。执行中修复 v286 两处 bug（表级 `UNIQUE(a,b)` 解析、NULL 查重语义）。服务经 `launch_detached.ps1` 重启，doctor HEALTHY。
- [x] `test_import_export_api.py`（152 例）已复跑通过：147 P / 5 S / 0 F（50 分钟，属慢测试；首次 STALL-GUARD 为阈值过低）。
- [x] M4-03（HTTP API 文档草案）、M4-05（E2E）可选任务未实施，理由见 `tasks.md` M4 实施记录。
- [x] FR-008 独立权限点已落地（2026-11-19）：`migration:plan|apply|rollback|delete` 由 v299 播种；`job_run_now` 按 mode 动态校验（403 含 `required_permission`）；`job_admin` 仅兼容 plan/apply；rollback/delete 默认不授予；kernel 审计补 `started`；HTTP `compare` 枚举补齐；CLI 声明为本地运维通道。新增 `test_migration_permissions.py` 6 passed。
- [x] config apply 失败已自动复原：删除半安装目录，有本次备份则移回旧版本（见 `test_failed_install_restores_backup_and_removes_partial`）。
- [x] TTL 清理已提供可调度入口：`python -m meta.tools.migration maintenance [--staging-ttl 7] [--artifact-days 30]`（错误批次永久保留）。

## 二次检查补充（2026-11-19）

- [x] `compare` 模式已打通（kernel + CLI），config 可先生成 compare 工件再 apply，跨 run 按 plan_hash 复用。
- [x] Data `verify` 增加 `target_rows` 与 `orphans`（元数据外键），孤儿外键计入 mismatches。
- [x] Data/Config 取消点补齐（逐行/逐 app），Schema 保持 apply 前检查。
- [x] Spec 与实现对齐：唯一索引首列 `tenant_id`（两表）、`status` 含 `partial`、run_key 幂等口径改为 `options.plan_hash` 现算比对。
- [x] config 安装失败自动复原旧目录/清理半成品。
- [x] 新增 `maintenance` CLI 入口（staging TTL + 工件 30 天），`test_migration_maintenance.py` 1 passed。
- [x] 上述改动已回归：kernel 13、data 13、config 8、CLI 4、maintenance 1、platform 4 全绿。
