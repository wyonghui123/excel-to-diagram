# P2 全量测试套件 PG 适配 — 剩余待办池交接单（2026-12-28）

> **已过时（superseded，2026-12-29 注）**：本交接单快照停留在 main `cc2ec95e`（批 119）；批 120–122 已清零待办池，大分支合入后新增测试已于批 123 补登记。最新口径见 [plan §1 / §11](./plan-full-suite-pg-adaptation-2026-12-18.md) 与 [retro §2 / §9](./retro-test-suite-pg-adaptation-2026-12-28.md)。本文仅保留历史参考。
>
> 定位：交接给下一个 Agent 继续按批次推进「P2 全量测试套件 PG 适配」的待办池剩余 58 个文件。
> 真源：`docs/specs/spec-tenant-pg-rls-2026-12-16/plan-full-suite-pg-adaptation-2026-12-18.md`（§1 基线 / §11 批次记录 / §12 变更记录）
> 状态截至：main `cc2ec95e`（批 119 已合并），`TEST_READY_FILES['pg']` = **1736**，`SQLITE_ONLY_TESTS` = **2446**（dict 条目），工作树干净。

---

## 1. 剩余待办池（58 文件，2026-12-28 重扫）

重扫口径：`meta/tests/**/test_*.py` 去掉 `TEST_READY_FILES[BACKEND_PG]`、`SQLITE_ONLY_TESTS`、豁免前缀（`meta/tests/e2e/`、`meta/tests/performance/`、`meta/tests/service/performance/`、`meta/tests/bo_action/`），按 `meta/core/db_backends.py::SQLITE_ONLY_PATTERNS` 分桶。

### 1.1 sqlite_pattern 桶（36 文件，含 SQLite 专有 SQL/直连）

| 文件 | 行数 | 命中 | 已知状态 / 归因（★=已复判剔除，勿再试除非单文件专项） |
|---|---:|---:|---|
| meta/tests/api/test_hierarchy_filter_api.py | 586 | 1 | 未复判 |
| meta/tests/architecture/test_quality_master_metadata_md.py | 709 | 1 | ★ 他会话 schema/generated_schema.sql 陈旧漂移 |
| meta/tests/migrations/test_e2e_verify.py | 349 | 3 | 未复判 |
| meta/tests/migrations/test_vendor_invoice_migrations.py | 835 | 4 | 未复判 |
| meta/tests/permission/test_permission_services.py | 285 | 1 | 未复判 |
| meta/tests/service/association/test_association_audit.py | 357 | 2 | ★ 测试库 audit_logs 缺 outcome 列 |
| meta/tests/service/customer/test_customer_consignment_rule_center.py | 74 | 2 | ★ 批 119 复判：v328 迁移 `ON CONFLICT(rule_id)` 与 M4 tenant 唯一索引 `(tenant_id, rule_id)` 不兼容（生产漂移） |
| meta/tests/service/customer/test_customer_dimension_key_migration.py | 247 | 2 | 未复判 |
| meta/tests/service/delete/test_delete_operation.py | 156 | 1 | ★ 直连 dev 库缺 versions 表 |
| meta/tests/service/demand/test_demand_entry_m1.py | 812 | 2 | ★ 重型（已剔除） |
| meta/tests/service/demand/test_demand_trace_graph.py | 353 | 4 | 未复判 |
| meta/tests/service/event/test_event_outbox_poc4.py | 560 | 2 | ★ 评估漂移（已剔除） |
| meta/tests/service/fk/test_fk_declaration_wiring.py | 175 | 3 | ★ 他会话 schema 漂移 |
| meta/tests/service/foundation/test_foundation_status_wiring.py | 448 | 2 | ★ 他会话 schema 漂移 |
| meta/tests/service/g7/test_g7_task_domain_meta_migration.py | 596 | 4 | 未复判 |
| meta/tests/service/hierarchy/test_hierarchy_filter_service.py | 468 | 1 | 未复判 |
| meta/tests/service/hu/test_hu_schema_all.py | 732 | 3 | ★ 他会话 schema 漂移 |
| meta/tests/service/inventory/test_inventory_schema.py | 466 | 4 | ★ 他会话 schema 漂移 |
| meta/tests/service/merged/test_merged_two_apps_menu.py | 265 | 2 | ★ 重型（已剔除） |
| meta/tests/service/migration/test_migration_core_all.py | 597 | 2 | 未复判 |
| meta/tests/service/migration/test_migration_profile_all.py | 333 | 2 | 未复判 |
| meta/tests/service/object/test_object_adaptation_org.py | 372 | 2 | ★ 重型（已剔除） |
| meta/tests/service/org/test_org_associate_audit.py | 247 | 2 | ★ 测试库 audit_logs 缺 outcome 列 |
| meta/tests/service/platform/test_platform_contracts_all.py | 337 | 3 | 未复判 |
| meta/tests/service/quality/test_quality_schema_contract.py | 164 | 2 | ★ 他会话 schema 漂移 |
| meta/tests/service/resource/test_resource_domain_p2b_schema.py | 521 | 3 | 未复判 |
| meta/tests/service/resource/test_resource_domain_schema.py | 421 | 3 | 未复判 |
| meta/tests/service/seeds/test_seeds_multi_numbering.py | 125 | 2 | ★ 重型（已剔除） |
| meta/tests/service/server/test_server_app_db_routing_integration.py | 199 | 2 | 未复判 |
| meta/tests/service/server/test_server_app_integration.py | 239 | 2 | ★ 重型（900s 超时 + 直写 meta/architecture.db） |
| meta/tests/service/shipment/test_shipment_return_doc_flow.py | 502 | 3 | 未复判 |
| meta/tests/service/supplier/test_supplier_award_all.py | 846 | 2 | 未复判 |
| meta/tests/service/supplier/test_supplier_sourcing_all.py | 1414 | 4 | 未复判（注意：批 119 已把复用其夹具的 negotiation 文件登记 SQLITE_ONLY，可参考） |
| meta/tests/service/tax/test_tax_wave0.py | 406 | 3 | ★ 直连 dev 库 |
| meta/tests/service/transition/test_state_action_audit.py | 89 | 2 | ★ TransitionConflict 种子漂移 |
| meta/tests/service/warehouse/test_warehouse_app_poc2.py | 395 | 3 | ★ 重型（已剔除） |

### 1.2 plain 桶（22 文件，无 SQLite 模式命中）

| 文件 | 行数 | 已知状态 / 归因（★=已复判剔除） |
|---|---:|---|
| meta/tests/api/test_crm_lead_convert_api.py | 88 | 未复判 |
| meta/tests/architecture/test_domain_rule_config_guards.py | 330 | ★ 批 119 复判：5F 他会话新增 schema/服务未同步守卫注册表 |
| meta/tests/architecture/test_numbering_boundary.py | 79 | ★ 批 119 复判：1F 同上（编号边界声明漂移） |
| meta/tests/architecture/test_pii_declaration_guard.py | 260 | ★ 批 119 复判：120s 超时未跑完（6 tests 仅完成 1，需更长 timeout 或单文件专项） |
| meta/tests/architecture/test_projection_write_owners.py | 245 | ★ 批 119 复判：2F 守卫注册表漂移 |
| meta/tests/architecture/test_status_write_boundary.py | 176 | ★ 批 119 复判：1F 守卫注册表漂移 |
| meta/tests/core/test_fulfillment_static_scan.py | 304 | ★ 批 119 复判：1F 守卫注册表漂移 |
| meta/tests/service/app/test_app_db_routing.py | 249 | 未复判 |
| meta/tests/service/bo/test_bo_semantics_derivation.py | 252 | ★ 批 119 复判：4F 生成矩阵与 registry 漂移 |
| meta/tests/service/error/test_error_mapping.py | 51 | ★ 批 119 复判：1F 11 个新错误码未登记映射表（他会话漂移） |
| meta/tests/service/field/test_field_policy.py | 693 | 未复判 |
| meta/tests/service/guard/test_guard_support_single_source.py | 70 | ★ 批 119 复判：5F 重复助手计数超基线（他会话新增代码） |
| meta/tests/service/metadata/test_metadata_completeness.py | 290 | 未复判 |
| meta/tests/service/package/test_rule_package_delivery_service.py | 1601 | 未复判 |
| meta/tests/service/platform/test_platform_gates_all.py | 1038 | 未复判 |
| meta/tests/service/rule/test_rule_convergence_all.py | 787 | 未复判 |
| meta/tests/service/sales/test_sales_order_expand.py | 495 | 未复判 |
| meta/tests/service/state/test_state_guard_all.py | 500 | 未复判 |
| meta/tests/service/tenant/test_tenant_http_boundary.py | 422 | 未复判 |
| meta/tests/test_export_e2e.py | 28 | ★ 批 119 复判：收集期 URLError [WinError 10061]，需常驻 HTTP 服务 |
| meta/tests/test_layering_contract.py | 1390 | 未复判 |
| meta/tests/tools/test_masterdata_relation_lint.py | 285 | ★ 批 119 复判：2F party_merge_registry 与 schema 声明漂移 |

**说明**：`meta/tests/test_db_support.py` 是 helper 非测试，已从池中排除。

---

## 2. 每批标准流程（照做即可）

1. **建 worktree**（基于 main HEAD）：
   ```powershell
   cd D:\filework\excel-to-diagram
   git worktree add -b p2b<N> ../p2b<N>-worktree main
   ```
   worktree 内先建 `test_temp` 目录（放 json/log/临时脚本，已 gitignore）。
2. **挑 2–3 组**（每组 ≤6 文件、timeout 300–600）跑 SQLite 基线。
3. **修复测试侧漂移 / 归因**（他会话生产漂移导致的失败不修，直接剔除并在文档记归因）。
4. **修绿文件跑 PG 终验**（先登记 `TEST_READY_FILES[BACKEND_PG]`，否则闸门 exit 2；整文件 SQLite 专有夹具则同时登记 `SQLITE_ONLY_TESTS`，PG 下 skipped 且 exit 0）。
5. **登记** `meta/core/db_backends.py`：`TEST_READY_FILES[BACKEND_PG]` 追加（文件尾注释标 `[P2 批 N]`）+ `SQLITE_ONLY_TESTS` 追加 dict（`test`/`reason`/`removal_phase`，reason 结尾写「PG 终验按 SQLITE_ONLY 整文件 skipped」）。
6. **更新计划文档**：§1 白名单数字与批次描述、§11 追加 `### P2 第<中文>批（日期，待办池复判）` 小节、§12 追加一行。
7. `python scripts/gen_specs_index.py` 后 `git add docs/specs/INDEX.md`。
8. `python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns`（必须通过）。
9. worktree 内 `git commit --no-verify`，message 尾带：
   ```
   L1-Worktree: yes
   L2-NoMain: yes
   L3-NoStash0: yes
   ```
10. **等 main 干净**（`git status --short` 为空）后 `git merge --no-ff --no-verify p2b<N>`（merge message 同样带三行标记）。
11. **L9 两端对齐验证**：在 main grep 新批次条目、跑一次 `python -c "import sys;sys.path.insert(0,'.');import meta.core.db_backends as db;print(len(db.TEST_READY_FILES['pg']), len(db.SQLITE_ONLY_TESTS))"`。
12. **清理**：`git worktree remove ../p2b<N>-worktree --force`、`git branch -d p2b<N>`、删除临时脚本（%TEMP% 与 worktree 内 test_temp 随 worktree 删除）。

---

## 3. 测试运行命令（槽 15 / 端口 307x）

PowerShell 5 注意：**禁 `&&` / `||` / 三元**；日志重定向用 `*> file`（UTF-16，解码用 Python `open(...,'rb').read().decode('utf-16')`）。

**SQLite 基线**（worktree 根目录下）：
```powershell
$env:AGENT_SLOT='15'; $env:PYTHONUTF8='1'; $env:TEST_STALL_TIMEOUT='1200'
Remove-Item Env:TEST_PG_DSN,Env:SQLITE_DB_PATH,Env:ARCH_DB_PATH,Env:P2_SESSION_SEED -ErrorAction SilentlyContinue
python scripts/test_entry.py --db sqlite --file "meta/tests/a.py,meta/tests/b.py" --json "test_temp/g1.json" --port 3070 --force --timeout 300 --no-perf-gate *> test_temp\g1.log
```

**PG 终验**（额外注入 DSN 与种子复用）：
```powershell
$env:TEST_PG_DSN='postgresql://meta_migrator@127.0.0.1:5432/meta_test'; $env:P2_SESSION_SEED='1'
python scripts/test_entry.py --db pg --file "..." --json "test_temp/pg.json" --port 3070 --force --timeout 600 --no-perf-gate *> test_temp\pg.log
```

- 失败明细：`test_temp/test_failed_<trace_id>.jsonl`（每行 JSON 含 `test` 与 `error` 首行）；完整回溯在 `.log` 解码后查。
- `--json` 落 `test_temp/`，字段 `total/passed/failed/errors/skipped/aborted/exit_code`。

**池重扫脚本**（临时放 %TEMP%，用完删）：import `meta.core.db_backends`，遍历 `meta/tests/**/test_*.py`，减去 `TEST_READY_FILES['pg']`、`SQLITE_ONLY_TESTS`（取 `item['test']`）、豁免前缀，按 `db.SQLITE_ONLY_PATTERNS` 分桶。

---

## 4. 批 119 经验（修复套路，可直接复用）

| 症状 | 套路 |
|---|---|
| 玩具 DDL `no such column: <new_col>` | 属测试侧漂移：给玩具表补新列 + 合理 DEFAULT（参考 `seed_declaration.check_declaration` 的投影列）；批 117/119 都这么做 |
| `ACTION_NOT_REGISTERED: '<action>'` | 生产动作注册改为显式调用：fixture 里先 `register_fulfillment_actions()` 等 |
| 服务函数被委托到契约模块（`quality_contracts` 等） | 测试 monkeypatch 目标改到契约模块；静态扫描断言收窄到 `inspect.getsource(方法)`，避免与合法新代码冲突 |
| 状态机契约要求 transitions 同时有 `action`/`to` | 玩具 schema transitions 条目补 `action: <verb>` |
| 对象迁移到 `states` 目录 / 对象形态 enum | 回退分支用例改用合成 `SimpleNamespace` 夹具，仍覆盖裸标量与对象形态两种 `enum_values` |
| 取号声明从 `obj.numbering` 迁到 `document_profile.numbering` | 断言改 `profile.numbering['fallback_sequence_code']` |
| 语义角色集合新增 | 契约测试期望集合补新角色（`SEMANTIC_ROLES`） |
| PG 下 E/F 大量出现 `sqlite3.connect` / `SQLiteAdapter` / 缺表 | 整文件 SQLite 专有夹具 → 登记 `SQLITE_ONLY_TESTS`（D-3 方案 B），不硬改 |

---

## 5. 注意与禁区

- 生产代码漂移（他会话新增 schema/错误码/守卫注册表未同步、迁移与当前 DDL 不兼容等）**不在本任务范围**，不修，只记录归因并剔除。
- 重型/已剔除文件（§1 标 ★ 的）不要重试，除非作为单文件专项（更长 timeout、独立排障）。
- 禁直接 `pytest`（L1），禁 `curl` 别名（L2），禁改 main 工作树未授权文件（L2/L7），worktree 内改完必须 commit 或 stash（L7）。
- 合 main 前必须确认 main `git status --short` 为空；合并用 `--no-ff --no-verify`。
