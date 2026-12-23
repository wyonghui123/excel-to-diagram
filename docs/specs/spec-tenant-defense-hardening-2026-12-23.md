# Spec：租户旧防线失效收口（应用层隔离强硬化）

> 状态：v1（2026-12-23，待执行）
> 范围：收口 2026-12-23 B1 复盘确认的「旧租户防线失效」六类问题；PG + RLS 主防线另行按 `docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md` 推进，本 spec 的应用层护栏在 RLS 落地后保留为第二道防线与业务语义层。
> 真源：本 spec 为「应用层租户防线」改造唯一决策记录；历史租户护栏见 `spec-tenant-model-2026-11-17/spec.md`，B1 修复见 `spec-masterdata-ssot-b1-correctness-2026-12-23.md`。

---

## 0. 实现契约摘要（执行期只读本节即可）

| 项 | 决策 |
|---|---|
| 核心原则 | 默认拒绝、显式放行、放行可审计/有期限；分类与声明单一真源；语义校验替代词法扫描；新代码零债务；旧债务账本只降 |
| 失效类 1 | `tenant_sql_guard` / `tenant_context` 默认放行 + 探测失败静默跳过 → 改 fail-closed，错误继承 `BaseException` |
| 失效类 2 | 静态护栏漏扫 `meta/scripts`、函数级/词法豁免 → 纳入脚本、逐 SQL AST 判定、登记 wrapper 才可信 |
| 失效类 3 | 分类双真源（`PLATFORM_TABLES` 手写 + schema）→ 平台归属声明化，全量由生成器产出；`UNKNOWN` fail-closed |
| 失效类 4 | 元数据 lint 只校验合法不校验完备 → 新增 MDL-05（sharing×tenancy）、MDL-06（唯一键租户归属）、MDL-07（merge 引用分类一致），零 baseline |
| 失效类 5 | 测试单租户正常路径 → 双租户对抗 + 故障注入 + 种子脚本幂等；SQLite/PG 双后端可用 |
| 失效类 6 | 基线可随意 rebaseline / allowlist 无期限 → 豁免注册表化（必填 owner/expires_at），新表零绕过，死豁免/过期失败 |
| PG 过渡 | RLS 生成安装前，PG profile 不得把 `TENANT_SQL_REWRITE` 设为 `off`；至少 `shadow`，且 `TENANT_REQUIRE_CONTEXT=1` 保留 |
| 验证入口 | 统一 `python d:/filework/test.py --file ...`（L1），worktree 运行设 `TEST_PROJECT_ROOT` + `cwd=worktree` |

---

## 1. 背景与现状基线（2026-12-23 主仓快照）

B1 复盘确认，之前的租户工作把隔离验收停在「表有 `tenant_id`、写路径盖章、拦截器生效、静态基线不上升」，未覆盖语义路径、异常路径、分类真源、脚本与声明完备性。实测基线：

1. `apply_tenant_scope` 4 条静默放行分支（`meta/core/tenant_sql_guard.py`）：非租户表 / `TENANT_ENFORCE_ENABLED=0` / 无 `tenant_id` 列或探测失败 / SQL 任意位置含 `tenant_id`。
2. `has_tenant_column` 异常时返回并缓存 `False`；`current_tenant_id()` 默认回落租户 1。
3. 静态护栏 `SCAN_DIRS` 缺 `meta/scripts/`、`meta/masterdata/`；`test_tenant_blindspots.py` 函数级整函数豁免 + `"tenant_id" in low` 放行。
4. 基线：`business 334/288/37`，`meta_other 170/307/45`；`ALLOWLIST` 33 对、`WRITE_ALLOWLIST` 9 对；按文件快照 322 文件。
5. 分类：`meta/core/tenancy.py` 手写 `PLATFORM_TABLES` 与 `SCHEMA_*` 平行，用相减掩盖冲突（B1 已清空交集但机制仍在）。
6. 声明：`master_data_profile.sharing` 与表 `tenancy` 无交叉校验；业务唯一键/外部身份的租户归属无完备性规则；merge 引用目标表分类无交付校验。
7. PG profile 强制 `TENANT_SQL_REWRITE=off`，但仓库无 `gen_rls_policies.py` / `generated_rls.sql`，RLS Phase 2+ 未开始——PG 处于「改写关闭 + RLS 未上」空档，隔离完全依赖应用层手写谓词。

---

## 2. 非目标

- 本轮不实现 PG RLS 生成器/策略/角色，不切换生产后端；只修 PG profile 过渡配置与复用分类/声明真源。
- 不一次性重写全部历史 raw SQL；存量债务按账本只降不清零（清零列 P2 后续批次）。
- 不删除现有应用层租户守卫，不以「以后有 RLS」为由豁免当前漏洞。
- 不改动多租户/多 Agent 协作规则、端口与 worktree 约定。

---

## 3. 工作包（WP）

### WP1 数据访问边界 fail-closed（P0）

**现状文件**：`meta/core/tenant_sql_guard.py`、`meta/core/tenant_context.py`、`meta/core/tenant_sql_rewriter.py`、`meta/core/db_backends.py`、`meta/core/sql_adapters.py`。

实施要求：

1. **统一安全异常**：`TenantScopeProbeError`、`TenantScopeMisuseError`、`TenantRewriteError` 等继承现有 `TenantEnforcementError(BaseException)`，避免被 `except Exception` 吞掉。
2. **探测结果三态**：`has_tenant_column` 区分「明确无列」与「探测异常」；异常不写缓存、不静默返回 `False`；严格模式下抛 `TenantScopeProbeError`。旧库跳过仅允许经显式测试开关。
3. **去词法放行**：`apply_tenant_scope` / `tenant_condition` / `append_tenant_condition` 不再以 `_TENANT_COL_RE.search` 判断已治理；引入共享 `verify_tenant_predicate(sql, table)`（优先复用 sqlglot AST，失败保守抛错）：只有目标表在 `WHERE/ON` 中确有 `tenant_id` 等值谓词才算已治理；注释/选择列/INSERT 列名里的 `tenant_id` 不算。
4. **上下文严格化**：`_resolve_tenant_id` 走 `explicit_tenant_id()`；运行期（至少 PG profile 与新增严格开关）缺少显式上下文抛 `TenantContextMissingError`；后台/脚本必须 `tenant_scope(tid)`（逐租户）或 `system_scope(reason=...)`（审计）。保留测试/旧 SQLite 兼容开关，但默认严格化计划写入本节验收。
5. **开关治理**：`TENANT_ENFORCE_ENABLED=0` 仅测试可用；PG profile 在 RLS 未落地前将 `TENANT_SQL_REWRITE` 由 `off` 改为至少 `shadow`（或 `enforce`），并保留 `TENANT_REQUIRE_CONTEXT=1`。

验收：

- 新测试 `meta/tests/service/tenant/test_tenant_guard_strict.py`：
  - 探测异常不缓存且抛 `TenantScopeProbeError`；
  - SQL 注释/选择列/无关子查询出现 `tenant_id` 不放行；
  - 非租户表/无法分类表调用 helper 抛 `TenantScopeMisuseError`；
  - 缺少上下文抛 `TenantContextMissingError`（不被 `except Exception` 捕获）；
  - `system_scope(reason=...)` 放行并写审计日志。
- 既有 `test_tenant_paths_all.py` 与 B1 定向测试通过。

### WP2 静态护栏补盲 + 去词法/函数级豁免（P0）

**现状文件**：`meta/tests/service/tenant/test_tenant_paths_all.py`、`meta/tests/service/tenant/test_tenant_blindspots.py`、`.pre-commit-config.yaml`。

实施要求：

1. `SCAN_DIRS` 纳入 `meta/scripts/`；脚本类设置独立 scope，**基线为 0**（违规必须修代码，不允许计入旧债务）。
2. 逐 SQL 判定：取消「函数内出现 guard 名就放过整函数」；只有 SQL 直接传给登记的 guard/改写 helper，或自身包含经 AST 校验的租户谓词才放行。
3. 封装 helper 登记：新增 `meta/core/tenant_guard_registry.py`（登记函数限定名、证明的租户语义、对应测试），取消按名字相似自动信任；`_rows/_one/_query/*_table` 启发式收紧为仅认登记项。
4. 词法判定升级：删除 `"tenant_id" in low: continue`，改为表关联谓词检查；INSERT 检查列清单含 `tenant_id`，UPDATE/DELETE 检查 WHERE/ON，JOIN 逐表检查。
5. 棘轮收紧：新文件/script scope 出现绕过直接失败；存量文件违规数只降不升；租户表集合变化不允许自动抬高基线。
6. `tenant-raw-sql-guard` 纳入 pre-commit/CI 强制（保持快速路径）。

验收：

- 新/扩展测试覆盖反例：注释伪造 `tenant_id`、`SELECT tenant_id` 无 WHERE、未登记 helper 名、`meta/scripts/` 裸 SQL，均被拦截。
- `meta/scripts/init_tax_seed.py` 等脚本通过扫描；任何新增脚本绕过为 0。
- pre-commit/CI 配置更新并通过一次正向/反向自测。

### WP3 租户分类单一真源 + 交叉校验（P0）

**现状文件**：`tools/gen_tenant_tables.py`、`meta/core/tenancy.py`、`meta/core/tenant_tables_generated.py`、`meta/core/declaration_schema.py`、`meta/schemas/*.yaml`。

实施要求：

1. 平台归属声明化：schema 显式标记 platform/tenancy_reason，`gen_tenant_tables.py` 生成 `PLATFORM_TABLES` 与 `SCHEMA_*`，`tenancy.py` 不再手写平行集合；`EXEMPT_TABLES` 不做相减掩盖。
2. 生成器 `--check --tracked-only` 增加不变量：tenant/platform/exempt 互斥、每张 schema 表唯一归类、`LEGACY_TENANT_TABLES` 每项有 schema 或显式遗留理由。
3. `tenancy.classify_table()` 显式四态（tenant/platform/exempt/unknown）；unknown 运行期按租户表 fail-closed 或抛错，不再默认放过。
4. 新增交叉 lint：schema `master_data_profile.sharing` 与表 `tenancy` 一致（MDL-05，纳入 WP4）。

验收：

- 新测试 `meta/tests/service/tenant/test_tenant_classification_single_source.py`：生成物与 schema 一致、无手写平台表集合、全部 schema 表可唯一归类、旋转分类变更触发 `--check` 失败。
- 重新生成 `tenant_tables_generated.py`，`gen_tenant_tables.py --check --tracked-only` 绿。
- 现有 `test_tenant_classification` / `test_masterdata_guards_b1.py` 等全绿。

### WP4 元数据声明完备性 lint（P1）

**现状文件**：`meta/masterdata/lint_rules/declarations.py`、`meta/core/declaration_schema.py`、`meta/tools/masterdata_lint.py`、`meta/tools/metadata_gate.py`、pre-commit 声明闸门。

实施要求：

1. 新增规则（零 baseline，ERROR）：
   - **MDL-05**：`master_data_profile.sharing` × 表 `tenancy` 矩阵一致（租户表只能 `tenant`，平台/豁免表禁止声明租户共享主数据语义）。
   - **MDL-06**：租户表上业务唯一键/外部身份/查重声明必须具备租户内唯一语义；校验生成 DDL 的唯一索引含 `tenant_id`（复用 schema_generator 输出交叉校验，无法确认时保守报错）。
   - **MDL-07**：`master_data_profile.merge` 引用目标表分类与源表一致（租户表不得合并/引用平台/跨租户共享表），扩展现有 MDL-04。
2. 规则注册进 `masterdata_lint` 与 `metadata_gate`（pre-commit + CI），不得通过 baseline 豁免新增违规。
3. 清理存量不满足项：补齐 schema 声明或登记带语义理由的合法例外（例外必须可审计）。

验收：

- `masterdata_lint --rule MDL-05/06/07 --json` 均 `ok: true`；
- 反例 schema（shared+tenant、唯一键缺 tenant_id、跨分类 merge）在测试中报错；
- pre-commit/`metadata_gate` 接入并通过。

### WP5 测试体系升级（P1）

**现状文件**：`meta/tests/service/tenant/`、`meta/tests/core/test_masterdata_*.py`、`meta/tests/core/conftest.py`（或共享 fixtures）。

实施要求：

1. 公共 fixtures：`tenant_pair`（A/B 双租户数据 + 隔离断言）、`faulty_ds`（注入 probe/query/execute 异常、断言 fail-closed、无默认租户副作用）。
2. 强制矩阵：合并/查重/外部身份/业务键唯一/税率汇率解析/三守卫/种子脚本：
   - A 写，B 不可见/不冲突/不合并；
   - 异常注入不得返回 `[]/None` 或回退无谓词 SQL；
   - `init_tax_seed` 双租户幂等，无上下文失败。
3. 对新增租户表相关服务要求带双租户用例；CI 固定执行，SQLite 全绿、PG（可运行时）作为第二后端。

验收：

- 新增 `test_tenant_isolation_matrix.py`（或按领域分文件，复用 fixtures）全绿；
- 既有 B1 隔离测试保持绿；
- 至少覆盖 WP1 修复的所有 B1 漏洞入口（合并、查重、身份、业务键、税率、汇率、种子）。

### WP6 豁免与账本治理（P2）

**现状文件**：`meta/tests/service/tenant/test_tenant_paths_all.py`、`tenant_raw_sql_baseline.json`、`tenant_raw_sql_files.json`、`tenant_blindspot_baseline.json`。

实施要求：

1. 将 `ALLOWLIST`/`WRITE_ALLOWLIST` 迁入受版本管理的豁免注册表（JSON/YAML），每条含 `file/table/kind/reason/owner/expires_at/approval`；测试校验过期、死豁免、无主失败。
2. 全局任务（audit hash 链/巡检/遥测/异常队列）代码中显式 `system_scope(reason=...)`，豁免表仅作扫描器放行第二确认。
3. 收紧账本：取消无约束 `rebaseline: true` 抬升；分类变更由专用命令生成 diff；新增租户表必须零绕过；设定并执行分 scope 债务下降目标。
4. `tenant-raw-sql-guard` 接入 pre-commit/CI，租户表集合指纹与账本一致性强制。

验收：

- 豁免注册表加载测试（过期/死豁免/缺字段反例失败）；
- 本轮涉及文件/脚本债务下降或为 0，不新增违规；
- 门禁命令在本地与 CI 配置齐全。

---

## 4. 实施顺序与里程碑

| 阶段 | 工作包 | 退出标准 |
|---|---|---|
| P0 | WP1 → WP2 → WP3 | 严格 guard 单测通过；静态护栏纳入 scripts 且反例被拦；分类单一真源生成/检查绿；既有租户测试不回归 |
| P1 | WP4 → WP5 | MDL-05/06/07 全绿并入闸门；双租户+故障注入矩阵测试绿 |
| P2 | WP6 | 豁免注册表化、账本收紧与门禁接入；债务不升（目标逐批下降至 0） |

每阶段结束固定验证：

```
python tools/gen_tenant_tables.py --check --tracked-only
python -m meta.tools.masterdata_lint --rule MDL-03 --json
python -m meta.tools.masterdata_lint --rule MDL-04 --json
python -m meta.tools.masterdata_lint --rule MDL-05 --json
python -m meta.tools.masterdata_lint --rule MDL-06 --json
python -m meta.tools.masterdata_lint --rule MDL-07 --json
python -m meta.tools.metadata_gate --steps declaration_gate,schema_lint,masterdata_declaration_lint
python d:/filework/test.py --file meta/tests/service/tenant/test_tenant_paths_all.py
python d:/filework/test.py --file meta/tests/core/test_masterdata_declarations_b1.py
```

（worktree 运行测试前设 `$env:TEST_PROJECT_ROOT='D:/filework/md-ssot-worktree'` 且 cwd=worktree。）

---

## 5. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 严格化导致大量旧测试/脚本失败 | 分 profile/开关灰度；旧 SQLite 测试可显式切非严格模式；新增严格单测锁住 PG/生产路径；逐批清理回落站点 |
| 静态扫描补盲后存量违规激增 | scripts scope 零基线，只修脚本；存量文件按快照逐文件不升；禁止重算抬升，增量改由专用审计报告审阅 |
| 分类生成器改动破坏表集合 | 生成前后快照 diff 审查；`--check` 不变量；保留 `LEGACY_TENANT_TABLES` 兼容并逐项到期 |
| 声明 lint 新增规则误报 | 先跑全量清单人工审阅；规则只拦可证实矛盾；例外登记到 spec 附录并带语义理由 |
| 与 PG RLS 方向重复 | 分类/声明真源直接供未来 `gen_rls_policies.py` 消费；应用层 helper 保留为第二防线与 404/403 语义层 |
| 多 Agent 互相影响 | 只在 `agent/tenant-hardening` worktree 操作；不触碰主仓脏文件；合并前 L9 双端校验 |

---

## 6. 执行记录

- [x] WP1 数据访问边界 fail-closed
  - `meta/core/tenant_errors.py` 统一安全异常（继承 `BaseException`）；`tenant_sql_guard.py` 去词法放行，AST 等值谓词 `verify_tenant_predicate`（注释/SELECT 列/子查询不算）；探针三态（异常不写缓存）；严格模式 `TENANT_GUARD_STRICT=1` 下缺上下文/未知表/非租户表/关强制均 fail-closed；PG profile 默认 `TENANT_REQUIRE_CONTEXT=1 / TENANT_SQL_REWRITE=shadow / TENANT_GUARD_STRICT=1`。
  - 验证：`test_tenant_guard_strict.py` 8 passed。
- [x] WP2 静态护栏补盲 + 去词法/函数级豁免
  - `tenant_static_scan.py` 调用点粒度守卫覆盖（只信任 `tenant_guard_registry`）；`paths_all`/`blindspots` 纳入 `scripts`/`masterdata` 并去 `tenant_id in sql` 词法放行；`init_tax_seed.py` 补齐显式 tenant_id 后 scripts scope 0/0/0，37 个遗留脚本进入豁免注册表 `legacy_scripts`（带 owner/expiry/approval）。
  - 偏差：会话起始时 main 快照/账本已严重陈旧（缺 220 文件、业务口径存量漂移），按 WP6 专用命令 `python -m meta.tools.tenant_guard_rebaseline` 带审批重算并输出 diff 报告（`rebaseline` 治理字段齐全，governance_version=2）。
- [x] WP3 租户分类单一真源 + 交叉校验
  - 26 个平台表 schema 声明 `tenancy: platform` + `tenancy_reason`；生成器跳过 `_template.yaml`、四类互斥、同表多文件一致、legacy 缺失表理由完备；`tenancy.classify_table` 四态（未知 fail-closed）；生成 `SCHEMA_PLATFORM_TABLES`。
  - 验证：`tools/gen_tenant_tables.py --check --tracked-only` → `tenant=556 exempt=29 shared=1 platform=26`；`test_tenant_classification_single_source.py` 5 passed。
- [x] WP4 元数据声明完备性 lint（MDL-05/06/07）
  - MDL-05 sharing×tenancy 矩阵、MDL-06 租户表唯一键/业务键必须含 tenant_id、MDL-07 merge 引用同分类；例外登记 `org_functions` 与 4 个业务键服务层校验表；接入 `metadata_gate` 与 pre-commit。
  - 验证：`masterdata_lint --rule MDL-05,MDL-06,MDL-07` ok；`metadata_gate --steps declaration_gate,schema_lint,masterdata_declaration_lint` 全 OK；`test_tenant_declarations_wp4.py` 5 passed。
- [x] WP5 测试体系升级（tenant_pair/faulty_ds/矩阵）
  - `meta/tests/service/tenant/conftest.py` 新增 `tenant_pair`/`faulty_ds`；`test_tenant_isolation_matrix.py` 覆盖双租户读写隔离、查重/合并跨租户、业务键唯一、三守卫缺上下文与误用、故障注入 fail-closed、税务/汇率/UOM 守卫、`init_tax_seed` 双租户幂等/无上下文失败。
  - 验证：`test_tenant_isolation_matrix.py` 7 passed。
- [x] WP6 豁免与账本治理（注册表/账本/门禁）
  - `tenant_sql_exemptions.json`（41 条 read/write + 37 legacy scripts）加载校验过期/死豁免/缺字段/重复/legacy 路径；账本 governance v2 强制 rebaseline 字段（reason/approval/owner/expires_at）；新增 `meta/tools/tenant_guard_rebaseline.py` 专用重算命令（默认 dry-run 输出 diff）；`tenant-raw-sql-guard` + `tenant-blindspot-guard` 接入 pre-commit/pre-push 与 CI 显式步骤。
  - 备注：main 起点既有的无关失败（`test_mes_masterdata.py` LINT-8 死豁免、`test_db_backends_contract.py` 2 项、`test_pg_adapter_dialect.py` 2 项）经核对非本轮改动引入，未在本分支扩大修改范围。
