# Phase 0 冻结规则与豁免 / 旁路决策记录

> 日期：2026-12-16
> 关联 spec：[spec.md](./spec.md) §4 Phase 0
> 基线快照（生成物，勿手改）：[baseline-phase0.json](./baseline-phase0.json)
> 生成 / 校验：`python meta/tools/pg_readiness_report.py` / `--check`
> 状态：**G0 待评审**（数字已固化；owner、7 张豁免表去向、旁路承接方式待确认）

## 1. 清点数字（2026-12-16 快照）

扫描口径：git tracked 的 `meta/**.py` 生产文件（剔除 `meta/tests/`），共 2023 个；3 个文件 AST 解析失败未计入（`meta/api/API_TEMPLATE.py`、`meta/migrations/v141__customer_rate_table_defaults.py`、`meta/migrations/v533__hcm_absence_reason_dictionary.py`）。

| 类别 | 数值 | 真源 / 说明 |
|---|---|---|
| 表分类 | 租户表 486 / 平台表 26 / 豁免 7 / 平台视图 1 / schema shared 4 / 共 523 | `meta/core/tenancy.py`；scope 指纹 `aa85c8712115…` 与 raw SQL 账本一致 |
| raw SQL 运行面（business） | literal 334 / dynamic 288 / write 37 | 护栏账本 `tenant_raw_sql_baseline.json`（最近 2026-12-16） |
| raw SQL 其他（meta_other） | literal 170 / dynamic 307 / write 45 | 同上 |
| raw SQL 文件快照 | 322 文件：literal 504 / dynamic 595 / write 82 | `tenant_raw_sql_files.json` |
| `system_scope` 调用点 | 3 处 / 3 文件 | 待 Phase 1 收口为 `meta_ops` 独立池 |
| `current_tenant_id` 调用点 | 184 处 / 95 文件 | 回落计数器运行时快照 `count=0` |
| `sqlite3.connect` 直连 | 1538 处 / 660 文件 | 含迁移/脚本；Phase 1 收口到适配器 |
| `PRAGMA` | 776 处 / 456 文件 | SQLite 专有语法 |
| `sqlite_master` / `sqlite_temp_master` / `sqlite_sequence` | 1018 处 / 639 文件 | SQLite 专有语法 |
| `INSERT OR REPLACE` | 21 处 / 17 文件 | 需改 PG `ON CONFLICT` 语义 |
| `AUTOINCREMENT` | 343 处 / 148 文件 | 需改 PG 自增/序列 |
| `datetime('now')` | 641 处 / 243 文件 | 需改 `now()` / `CURRENT_TIMESTAMP` |
| `?` 占位符（SQL 字符串内） | 16910 处 / 1127 文件 | 适配器统一转 `%s`（spec §4 Phase 1） |
| 运行时 env 快照 | `TENANT_REQUIRE_CONTEXT` / `TENANT_SQL_REWRITE` / `TENANT_ENFORCE_ENABLED` 均未设置 | 进程内计数器初始值：fallback `{count:0}`，rewrite `{calls:0}` |
| 护栏测试 | paths_all 17 / blindspots 3 / core_all 47 / cross_tenant_boundary 126 / isolation 30 个 test def | 静态存在性与 sha256 见基线 JSON；未在本脚本执行 |

## 2. 冻结规则（可执行）

```powershell
python meta/tools/pg_readiness_report.py --check
```

- **冻结指标（只能降不能升）**：`sqlite3_connect.calls` / `sqlite3_connect.files_count`，以及 `PRAGMA`、`sqlite_master`、`INSERT OR REPLACE`、`AUTOINCREMENT`、`datetime_now`、`question_mark_placeholder` 的 occurrences；当前值对比 [baseline-phase0.json](./baseline-phase0.json)。
- **新表必须归类**：沿用 `meta/tests/service/tenant/test_tenant_core_all.py::test_every_table_is_classified`，未分类表即失败。
- **豁免表**：G0 拍板前不放宽 `EXEMPT_TABLES`；拍板后直接修改 `meta/core/tenancy.py` 集合，理由更新到本文 §3。
- **旁路代码**：新增文件写入/上传下载/临时文件/队列/缓存路径必须在 §4 清单登记归属，不得新增未登记租户数据旁路。
- 基线更新方式：仅当指标**下降**或分类变更经评审后，重新运行 `python meta/tools/pg_readiness_report.py` 生成新基线；禁止手改 JSON。

## 3. `EXEMPT_TABLES` 逐表建议决策（7 张，待 G0 拍板）

| 表 | 现状 / 原因 | 建议去向 | 说明 |
|---|---|---|---|
| `attribute_definitions` | 已有 `tenant_id`（0=平台定义 / N=租户私有）；历史豁免，避免拦截器/改写器再次加工 | 并入租户表（PG 特殊策略） | 标准策略 + 平台只读策略：`SELECT` 允许 `tenant_id = current OR tenant_id = 0`；`WITH CHECK` 仅本租户；平台行由 `meta_ops`/`meta_migrator` 写 |
| `attribute_scopes` | 同上 | 并入租户表（PG 特殊策略） | 同上 |
| `batch_attribute_values` | 同上 | 并入租户表（PG 特殊策略） | 同上 |
| `party_attribute_values` | 同上 | 并入租户表（PG 特殊策略） | 同上 |
| `item_attribute_values` | 无 `tenant_id`，按 `org` 隔离（原始 tenant spec §1.2 明确） | 并入租户表（推荐） | PG 迁移时补 `tenant_id` 并回填所属租户，与 `(tenant_id, 原唯一列)` 复合键一起做；备选：保留无列 + 经父表策略，但行级硬边界弱化，不推荐 |
| `supplier_form_answer` | schema 声明 `tenancy: exempt`：答案随 `supplier_form_response` 隔离，无独立 `tenant_id` | 并入租户表（补 `tenant_id` 回填） | 与父表同租户；PG 迁移补列回填。备选：不加列、用父表 `EXISTS` 策略（策略生成器需支持子表引用策略，复杂度更高） |
| `supplier_form_template_version` | schema 声明：模板版本为平台级配置，由 `supplier_form_response.template_version_id` 锁定，无租户维度 | 明确归平台表（加入 `PLATFORM_TABLES`） | 平台配置、仅 `meta_ops`/`meta_migrator` 写、`meta_app` 只读；从 `EXEMPT_TABLES` 移除 |

> 拍板后：修改 `meta/core/tenancy.py` 集合并更新 [baseline-phase0.json](./baseline-phase0.json)（重跑脚本），在本文把「建议去向」改为「决定」并记日期/决策人。Phase 0 不直接改分类集合。

## 4. 非 DB 旁路候选清单（运行时模块，待 G0 指定 owner）

> 口径：静态匹配，已剔除 `meta/tools/`、`meta/scripts/`、`meta/dev/`、`meta/migrations/`；全量 Top 文件列表见 [baseline-phase0.json](./baseline-phase0.json) `non_db_bypass_candidates`。承接设计见 spec §3.7。

| 类别 | 数字 | 主要涉及模块（示例） | owner / 承接方式 |
|---|---|---|---|
| 文件写入（`open(..., 'w'/'a')` / `write_text` / `write_bytes`） | 32 文件 | `meta/services/attachment_storage.py`、`meta/services/self_service_evidence_storage.py`、`meta/core/async_audit_writer.py`、`meta/services/audit_export.py`、`meta/services/import_staging_service.py`、`meta/core/sql_slow_query_logger.py`、`meta/services/token_service.py`、`meta/core/task_scheduler.py` | 待 G0 指定 |
| 上传 / 下载 / 导入导出 API | 8 文件 | `meta/api/attachment_api.py`、`meta/api/export_import_api.py`、`meta/api/self_service_api.py`、`meta/api/integration_module_api.py`、`meta/api/signature_api.py`、`meta/api/consignment_settlement_api.py`、`meta/api/supplier_sourcing_api.py` | 待 G0 指定 |
| 临时文件（`tempfile`） | 4 文件 | `meta/services/document_extraction/parsers/ocr_cn.py`、`meta/services/supplier_sourcing_import_service.py`、`meta/services/cache_monitor.py`、`meta/core/db_heartbeat.py` | 待 G0 指定 |
| 队列 / 异步线程 | 17 文件 | `meta/core/task_queue_manager.py`、`meta/core/sql_write_queue.py`、`meta/core/async_audit_writer.py`、`meta/core/async_interceptor_engine.py`、`meta/services/document_extraction/worker.py`、`meta/services/document_extraction/pool.py`、`meta/services/print_service.py` | 待 G0 指定 |
| 缓存模块（模块名含 cache） | 8 文件 | `meta/core/cache.py`、`meta/core/perm_cache.py`、`meta/core/query_plan_cache.py`、`meta/core/bo_yaml_cache.py`、`meta/core/enums/cache_manager.py`、`meta/services/permission_cache.py` | 待 G0 指定 |
| 搜索索引模块（模块名含 search） | 0 文件 | 无 | — |
| 文件日志（`FileHandler`） | 0 文件 | 无 | — |

## 5. G0 待确认清单

- [ ] 认可 §1 数字与 §2 冻结规则（基线由 `--check` 强制执行）。
- [ ] §3 的 7 张表去向拍板（重点：`item_attribute_values`、`supplier_form_answer` 是否补 `tenant_id`；`supplier_form_template_version` 是否归平台表）。
- [ ] 为 §1 / §4 各类型指定 owner（至少：表分类与 RLS 策略、数据访问收口、非 DB 旁路、迁移与运维）。
- [ ] 指定是否将 `--check` 接入 CI（目前仅本地脚本可执行）。
