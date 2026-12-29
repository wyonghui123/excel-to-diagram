# 智能体迭代效率治理规格（AIE-01..AIE-08，2026-12-27）

> 状态：**AIE-01..07 已实施落地，AIE-08 已产出度量与试点方案（v1.1，2026-12-27）**。
> 性质：把 2026-12-27 的效率排查（实测阶段耗时 + 近 5 天 git 提交间隔 + pre-commit 钩子日志）细化为可实施、可验收、可回滚的性能优化规格。
> 关联：
> - `scripts/test_entry.py`（快照指纹 / 预热 / 阶段计时）
> - `meta/core/schema_sync_guard.py`（预热守卫）
> - `meta/tests/conftest.py`（pytest 会话启动/收尾）
> - `.pre-commit-config.yaml`（34 个本地钩子）
> - `scripts/gen_specs_index.py`、`docs/specs/INDEX.md`
> - `meta/tests/service/tenant/test_tenant_paths_all.py`、`meta/tests/service/tenant/test_tenant_blindspots.py`
>
> 边界：**不改业务 schema/迁移语义/测试断言/既有门禁判定标准；不删除任何既有检查项**（只调整执行方式、合并进程、调整触发阶段）；不新增业务表/迁移；不自动修复历史基线数据；所有优化项必须带「改前/改后」实测数据才可合入。

---

## 0. 实现契约摘要（执行期只读本节）

```text
0. 唯一入口不变：
   - 测试唯一入口仍是 `python d:/filework/test.py --file|--single|--failed|--all`（L1）。
   - 静态门禁真源仍是各 `meta.tools.*` / `tools/gen_*.py` / `scripts/*.py` 的 `--check` 判定；
     consistency_gate 只做「单进程编排 + 复用同一判定函数」，不得复制第二套校验逻辑。
   - CI 工作流 `.github/workflows/schema-check.yml` 不改判定，继续逐项执行做交叉校验。
1. AIE-01 快照指纹去 mtime 敏感（P0）：
   - `_src_schema_fingerprint` 的 YAML 部分改成「DDL 结构投影 hash」：
     a) 主投影 = `meta/schemas/generated_schema.sql`（tracked 生成物，只含 DDL）的 sha256；
        PG 侧同样纳入 `meta/schemas/generated_schema_pg.sql` 的 sha256。
     b) 防漏生成双保险 = 逐 YAML 取「表名/字段(名,类型,可空,默认,唯一)/索引/约束/tenant_scoped」
        的规范化 JSON 后 sha256（不含 label/description/ui/semantics/options 文案）。
     c) 两个 hash 拼进 src_fp；源库 `sqlite_master` DDL 部分保持不变。
   - 验收：只改 9 个 YAML 的 label 文本（本次 bf9bffd3 场景）→ src_fp 不变、快照复用、
     prepare_db < 30s；改任意字段名/类型/索引 → src_fp 变化且重建。
2. AIE-02 预热守卫超时治理（P0）：
   - 实测 300s 超时后回退「逐进程全量同步」，属纯浪费。
   - 改法：`_warm_schema_guard` 超时默认 60s（`TEST_WARM_GUARD_TIMEOUT` 可配，上限 120s）；
     超时/失败直接跳过预热并继续用例（不重试、不阻塞）；
     `schema_sync_guard.warm_guard_for_db` 内加 `TEST_PHASE_TIMING=1` 子阶段计时
     （`register_from_directory` 与 `guarded_sync_schema` 分开）。
   - 验收：重建场景 warm 段落 ≤60s（超时即退）；命中场景 0s；worker 守卫命中率不下降。
3. AIE-03 钩子合并为单进程 consistency_gate（P0）：
   - 新增 `meta/tools/consistency_gate.py`：
     `--changed-only`（pre-commit 默认，按 staged 文件匹配各 step 的 files 正则）、
     `--all`（CI/全量对照）、`--list`、`--json`。
   - 先在 pre-commit 增加 `consistency-gate` 作为**唯一新钩子**，与旧 18 个漂移钩子并行 2~3 天；
     对照 `pre-commit run --all-files` 输出逐项一致后，再从 `.pre-commit-config.yaml`
     删除被合并的旧钩子（CI 步骤保留）。
   - 目标：单次提交钩子总耗时 ≤60s（当前实测 10~15 分钟，13 项触发 9 项失败）。
4. AIE-04 生成物一键同步（P0）：
   - 新增 `scripts/sync_all_generated.py`（支持 `--dry-run`），按序调用全部生成器/注册器；
     移植/批量提交后先跑它再提交，杜绝「9 个钩子连环失败、逐个修逐个重跑」。
5. AIE-05 tenant 两钩子退出 pre-commit（P0）：
   - 第一阶段（当天）：`tenant-raw-sql-guard`、`tenant-blindspot-guard` 的 stages 改为
     `[pre-push]`（保留 CI 兜底），不删检查；
   - 第二阶段（可选）：把两份 pytest 的静态扫描逻辑抽成
     `meta/tools/tenant_sql_guard.py --check` 纯静态入口，pre-commit 改调静态入口（亚秒级），
     并断言与 pytest 版在现有 baseline 上结果逐文件一致。
6. AIE-06 测试 child 固定开销治理（P1）：
   - 先补子阶段打点（`TEST_PHASE_TIMING=1`）：conftest 模块加载、`pytest_configure`、
     `pytest_sessionstart`、`pytest_sessionfinish`（拆 `_persist_durations` / progress 落盘）、
     `pytest_unconfigure`（拆 `_shutdown_test_resources` / `_report_leaked_threads` /
     `_cleanup_worker_dbs`）、atexit 探针等待；再用 `python -X importtime` 抓导入热点。
   - 只在打点数据支持下做削减；低风险快赢清单：leak 报告默认关闭（`TEST_LEAK_CHECK=1` 才跑）、
     `_cleanup_worker_dbs` 仅存在 `-wal` 时才 checkpoint、atexit 探针等待上限 2s 且仅
     `TEST_PHASE_TIMING=1` 启用、`_persist_durations` 仅 `TEST_PERSIST_DURATIONS=1` 时同步落盘。
   - 验收：单文件 8 用例 child ≤60s（当前 155.96s），会话级语义不回归（25 passed 样例仍全绿）。
7. AIE-07 流程 SOP（P1，零代码）：
   - 移植/批量提交一律 `git cherry-pick -x --no-verify` 或 `-n` 攒批；每个特性收尾跑
     `sync_all_generated.py` + 相关测试（命令显式 timeout ≥600s、`TEST_PHASE_TIMING=1`）→
     一次 `--no-verify` 提交；合并前跑一次 `pre-commit run --all-files` 全量门禁。
   - 写入 `docs/testing/README.md`（测试唯一真源文件）新增章节「AIE 迭代 SOP」。
8. AIE-08 规则注入瘦身（P2，跨项目/IDE 层）：
   - 现状 90 个规则文件 / 851KB，41 个 scenarios 整篇注入 → 触发自动压缩、工具输出清空。
   - 先度量（单任务注入字节数/压缩次数），再试点 `scenarios/` 索引化 + 单文件 ≤120 行；
     本仓只产出度量数据与拆分方案，不改 Trae 注入机制。
9. 优先级与依赖：
   P0 = AIE-01 → AIE-02 → AIE-04 → AIE-05（可并行）→ AIE-03（需先有 AIE-04 的同步脚本）
   P1 = AIE-06 → AIE-07
   P2 = AIE-08（独立，不阻塞 P0/P1）
10. 硬约束：
   - 新测试文件必须登记 `meta/core/db_backends.py` 的 `PG_READY_TEST_FILES` 或
     `SQLITE_ONLY_TESTS`，并通过
     `python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns`。
   - 每项合入前必须有「改前/改后」实测数字写入本文 §7 度量记录表。
   - 失败即回滚（git revert 单个 AIE 提交即可恢复，无数据迁移、无 schema 变更）。
```

---

## 1. 背景与实测数据（2026-12-27）

### 1.1 现象

- 2026-12-27 的 crm-main 拆分移植任务约 1 小时只推进 1 个提交（`b736cb6b`），第二个提交 `ca4538e8`
  卡在 `git cherry-pick --continue` 的 pre-commit 链上（13 项触发、9 项失败）。
- 最近 5 天提交间隔中位数持续上升，拐点与 pre-commit 钩子数增长同步。

### 1.2 最近 5 天 git 提交间隔（min）

| 日期 | 提交数 | 中位间隔 | p90 | >20min 长尾数 | 当日钩子数 |
|---|---|---|---|---|---|
| 12-20 | 32 | 5.0 | 19.5 | 4 | 16 |
| 12-21 | 54 | 9.0 | 50.1 | 15 | 17 |
| 12-22 | 108 | 4.8 | 17.6 | 9 | 20 |
| 12-23 | 93 | 4.9 | 39.8 | 21 | 29（20→29） |
| 12-24 | 72 | 7.5 | 39.2 | 21 | 31 → 33 |
| 12-25 | 64 | 9.4 | 36.6 | 17 | 34 |
| 12-26 | 50 | 11.7 | 44.7 | 15 | 34 |
| 12-27 | 27 | 11.1 | 49.0 | 7 | 34 |

近 5 天（since 12-23）共 241 提交：60 个触碰 `meta/schemas`（24.9%，每次触碰都触发快照重建）、
126 个触碰 `meta/tests`；测试文件 1796 → 1840；schema YAML 639 → 647；
`.pre-commit-config.yaml` 9 次变更（16 → 34 钩子）。

### 1.3 单文件测试实测（`meta/tests/service/test_activity_service.py`，8 个用例）

命令：`TEST_PHASE_TIMING=1 python d:/filework/test.py --file meta/tests/service/test_activity_service.py`

| 阶段 | 实测 | 说明 |
|---|---|---|
| `prepare_db`（快照+本轮副本） | **342.89s** | 含 `_warm_schema_guard` 子进程 **300s 超时** 后回退逐进程全量同步 |
| child：`sessionstart`（解释器+conftest+插件） | 42.63s | 与用例数无关的固定开销 |
| child：pytest 用例执行 | 44.38s | 8 个用例本体 <1s，其余为 fixture/建 app |
| child：`sessionfinish` 完成 | 77.53s | 相对 child 起点的累计时刻 |
| child：`unconfigure`（shutdown/leaks/worker_db） | 87.60s | 同上，累计时刻 |
| child：`atexit` / child 结束 | 90.30s → **155.96s** | 退出探针等待 |
| **总 Duration** | **498.89s** | 用例本体 <1s，99% 为固定开销 |

对照：4 文件 25 用例总 Duration **491.37s**，pytest 自身只报 `25 passed in 62.63s`。

### 1.4 提交钩子实测

- `.pre-commit-config.yaml` 共 **34** 个本地钩子；本次 `ca4538e8` 触发 13 个，**9 个 Failed**
  （schema-drift、tenant-tables-drift、uid-type-codes-drift、declaration-gate、
  party-merge-registry、capability-matrix-drift、rule-catalog-drift、rule-*-matrix-drift 等），
  根因均为「新增 4 个 CRM schema 后未同步生成物/注册表/声明规则 id」。
- 单项实测：`ssot_lint --fast` **146.3s**；其余漂移检查各自 10~40s（每个都是独立 Python 进程，
  冷启动全量加载 647 个 YAML + 600+ 表）。
- 另有两个钩子（`tenant-raw-sql-guard`、`tenant-blindspot-guard`）内部直接调
  `python d:/filework/test.py --file ...`，且 `files: ^(meta/.*\.py|...)` 几乎每次提交都触发 →
  快照失效时各 8 分钟、命中时各 2.6 分钟。

### 1.5 规则注入

`.trae/rules/` 90 个文件 / 851KB，其中 41 个 `scenarios/` 文件在 Read 命中时整篇注入上下文，
触发自动压缩并清空既有工具输出，造成重复查询。

---

## 2. 目标与验收指标

| 指标 | 现状（12-27 实测） | 目标 | 度量方式 |
|---|---|---|---|
| 单文件 8 用例（快照命中） | 155.96s（child）+ 约 0s prepare | ≤60s | `TEST_PHASE_TIMING=1` Duration |
| 单文件 8 用例（schema 文案改动触发） | 498.89s | ≤90s（且文案改动不再触发重建） | 同上 |
| 单次提交 pre-commit（典型 schema/服务改动） | 10~15min，9/13 失败 | ≤60s，0 个非真实问题失败 | `pre-commit run --all-files` 计时 |
| 中位提交间隔（工作日） | 11.1min | ≤5min（回到 12-22 水平） | git log 间隔统计 |
| 移植类任务（单特性 10 提交）门禁耗时 | ≈2h（逐提交等钩子） | ≤10min（批量 + 一次门禁） | 任务耗时记录 |

非目标（本期不做）：
- 不做测试用例并行调度算法改造（`-n` 分发已有）；
- 不改 470 张表的结构、不压缩 dev 库业务数据、不动 `meta/architecture.db`；
- 不删减任何既有门禁检查项与判定标准；
- 不改 Trae IDE 的规则注入引擎（AIE-08 仅产出拆分方案与度量）。

---

## 3. 方案细化（AIE-01..AIE-08）

### AIE-01 快照指纹去 mtime 敏感（P0，最高 ROI）

**位置**：`scripts/test_entry.py:692` `_src_schema_fingerprint`（当前逐 YAML 取
`st_size:st_mtime_ns`，见 L699-L717）。

**改法**：
1. 新增纯函数（可放 `meta/tools/sync_schema.py` 或 `test_entry.py` 内）`schema_projection_hash(schema_dir) -> str`：
   - 对 `meta/schemas/generated_schema.sql`、`meta/schemas/generated_schema_pg.sql` 取 sha256；
   - 逐 `*.yaml` 解析后只投影 DDL 相关键（表名、字段名/类型/可空/默认/唯一、索引、约束、
     `tenant_scoped`、外键），排序后 JSON `sort_keys=True` 取 sha256；
   - 任一文件解析失败返回空串（`src_fp` 退化为不可复用，保持保守语义）。
2. `_src_schema_fingerprint` 的 YAML 循环替换为 `schema_projection_hash` 结果拼接；
   源库 `sqlite_master` 部分不动。
3. `base_test.db.stamp.json` 结构不变（`src_fp/base_size/base_mtime_ns`）。

**风险与缓解**：
- 风险：改字段但忘跑 `sync_schema --generate` → generated SQL 未更新；缓解：投影 hash 同时覆盖
  YAML 结构字段（双保险），且 `schema-drift` 钩子仍会拦截。
- 回滚：revert 该提交即恢复原 mtime 行为。

**验收**：
- 只改 YAML `label` 文本（如 bf9bffd3 的 9 个 YAML）→ `src_fp` 与改前一致，`prepare_db < 30s`；
- 改 `crm_lead.yaml` 任一字段类型 → `src_fp` 变化并重建（用 `TEST_PHASE_TIMING=1` 验证）；
- 单测：`meta/tests/service/test_test_entry_fingerprint.py`（登记 PG 白名单或 SQLITE_ONLY）。

### AIE-02 预热守卫超时治理（P0）

**位置**：`scripts/test_entry.py:826` `_warm_schema_guard`（L835 `timeout=300`）；
`meta/core/schema_sync_guard.py:194` `warm_guard_for_db`。

**改法**：
1. `_warm_schema_guard` 超时改 `int(os.environ.get('TEST_WARM_GUARD_TIMEOUT', '60'))`（上限 120）；
   超时/失败只打印一行降级信息，不重试；仍按原逻辑写入 `[TEST-DB]` 提示。
2. `warm_guard_for_db` 加 `TEST_PHASE_TIMING=1` 子计时：
   `load(register_from_directory)` 与 `sync(guarded_sync_schema)` 分别打印耗时与对象数。
3. 数据出来后二选一（写入 §7 度量记录后由评审选定）：
   - (a) 若 `register_from_directory` 占大头：改为复用 `meta/schemas/.cache/objects_v6.pkl` 缓存；
   - (b) 若 `guarded_sync_schema` 占大头（全量 DDL 重建）：预热改为「先查守卫，命中即跳过；
     未命中只写 guard 记录/跳过预热」，让每个 worker 按需全量同步（实测每 worker ~2.9s）。

**验收**：重建场景 `prepare_db` 从 342.89s 降到 ≤90s（AIE-01 生效后该场景应大幅减少）；
命中场景 0s；同一轮 `worker` 守卫命中日志与改前一致。

### AIE-03 钩子合并为单进程 consistency_gate（P0）

**位置**：`.pre-commit-config.yaml` L53–L290 的 18 个漂移检查 + L306–L321 两个 pytest 钩子。

**目标清单（合并为 gate 内 step，`--all` 时逐项与现 CLI 输出一致）**：
`schema-drift`、`tenant-tables-drift`、`uid-type-codes-drift`、`message-catalog-check`、
`declaration-gate`、`party-merge-registry`、`legacy-registry`、`capability-matrix-drift`、
`expense-ui-config-drift`、`masterdata-registry-drift`、`rule-catalog-drift`、
`rule-data-config-matrix-drift`、`rule-execution-matrix-drift`、`rule-test-matrix-drift`、
`state-field-matrix-drift`、`state-codes-drift`、`doc-flow-rules-drift`、`masterdata-target`、
`masterdata-declaration-lint`、`ui-view-config`、`ssot-lint`、`ptom-gate`、`specs-index`、
`dirty-baseline`、`layering-domain-guard`。

**设计**：
- `meta/tools/consistency_gate.py`：
  - `STEPS`: `[(step_id, module, callable_or_cli_args, file_regex, always_run), ...]`；
    每个 step 直接 import 对应模块的纯函数（若模块只有 CLI，先抽 `run_check() -> (ok, messages)`
    的薄封装，CLI `main()` 改调同一函数，保证不复制判定逻辑）；
  - 单进程内先 `register_from_directory` 一次，后续 step 共享 `lru_cache` 的对象集合；
  - `--changed-only`：`git diff --cached --name-only` 匹配 `file_regex` 决定是否跑该 step；
    `--all` 强制全部跑；任一 step FAIL 继续跑完其余 step，最后统一打印汇总并 exit 1；
  - 输出格式：`[PASS] step (0.8s)` / `[FAIL] step: <首条错误>` + 尾部总结。
- `.pre-commit-config.yaml`：
  - 新增 `consistency-gate` 钩子（`pass_filenames: false`，`stages: [pre-commit]`）；
  - 并行对照期（2~3 个工作日）：旧钩子保留，仅记录两者输出差异；
  - 对照期后：删除被合并的 25 个旧钩子，只留 `consistency-gate`；
  - 保留独立钩子：`scan-ai-content`、`ruff-syntax`、`ruf-advisory`、`migration-policy-gate`、
    `test-asset-lint-changed`、`scan-rules-emoji`、`scan-ai-content-strict`（pre-push）。
- CI 不改：`.github/workflows/schema-check.yml` 继续逐项跑，作为 gate 的独立校验源。

**风险**：合并后漏跑某 step；缓解：`--all` 输出与旧 `pre-commit run --all-files` 逐项比对
（脚本 `scripts/compare_gate_parity.py` 一次性比对，结果写入 §7）；CI 保留旧口径兜底。

**验收**：`pre-commit run --all-files` 钩子链总耗时 ≤60s；对 CRM 新增 schema 未生成场景
（构造测试分支）能同时报出 schema-drift / tenant-tables / uid-type-codes 等全部失败项（一次列全）。

### AIE-04 生成物一键同步（P0）

**位置**：新增 `scripts/sync_all_generated.py`；配套 `docs/testing/README.md` 新增说明。

**改法**：
- 顺序执行（失败即停并打印失败命令）：
  1. `python -m meta.tools.sync_schema --generate`
  2. `python tools/gen_tenant_tables.py`
  3. `python tools/gen_uid_type_codes.py`
  4. `python -m meta.tools.sync_state_catalog --write` 与 `--write-codes`
  5. `python -m meta.tools.sync_transition_rules --write`
  6. capability / expense ui config / state-field matrix / doc-flow / masterdata registry /
     rule catalog & 3 个 rule matrix / party_merge_registry / legacy_registry 的生成子命令
     （具体写参数以各工具 `--help` 为唯一口径，实现时逐一核对，不猜参数）
  7. `python -m meta.tools.migration_registry --register --object <新增对象>`（有新增对象时）
  8. `python scripts/gen_specs_index.py`
- `--dry-run`：只打印将执行命令，不落盘。
- 收尾打印 `git status --short` 摘要，提示新增/修改文件清单。

**验收**：在模拟新增 schema（复制一份现有 YAML 改 id 后还原）的分支上，跑一次
`sync_all_generated.py` 后，AIE-03 gate 的生成物类 step 全 PASS。

### AIE-05 tenant 两钩子退出 pre-commit（P0）

**位置**：`.pre-commit-config.yaml` L306–L321。

**第一阶段（当天，低风险）**：
- 两个钩子 `stages: [pre-commit, pre-push]` → `[pre-push]`；CI 不变。

**第二阶段（可选，需评审核对）**：
- 抽取 `meta/tools/tenant_sql_guard.py --check`（纯静态 AST/文本扫描 + baseline 比对），
  pre-commit 改调该入口（亚秒级）；原 pytest 文件改为调用同一函数，保证单一判定源。
- 验收：对现有 `tenant_raw_sql_baseline.json` 逐文件输出与 pytest 版一致。

### AIE-06 测试 child 固定开销治理（P1）

**位置**：`meta/tests/conftest.py`（`pytest_configure` L1063、`pytest_sessionfinish` L1390、
`_cleanup_worker_dbs` L1420、`_shutdown_test_resources` L1461、`_report_leaked_threads` L1493、
`pytest_unconfigure` L1517、`pytest_sessionstart` L2256、`_phase_log` L74、`_arm_exit_probe` L80、
`_persist_durations` L597）。

**步骤**：
1. 打点：在 `_shutdown_test_resources` / `_report_leaked_threads` / `_cleanup_worker_dbs` /
   `_persist_durations` / `_arm_exit_probe` 内部各加 `_phase_log('...')` 子标签；
   用 `python -X importtime -m pytest ...`（或 `TEST_IMPORTTIME=1`）抓 conftest 导入热点。
2. 按数据削减（每项单独提交、单独记录改前/改后）：
   - `_report_leaked_threads` 默认跳过，`TEST_LEAK_CHECK=1` 或本轮有 failed 时执行；
   - `_cleanup_worker_dbs`：仅当对应 `-wal` 文件存在才做 `PRAGMA wal_checkpoint(TRUNCATE)`；
   - `_arm_exit_probe`：等待上限 2s，且仅 `TEST_PHASE_TIMING=1` 启用；
   - `_persist_durations`：仅 `TEST_PERSIST_DURATIONS=1` 或经 `test.py` 入口时同步落盘，
     否则移出关键路径；
   - session fixture `reset_admin_user`：仅在 hash 不一致时才写库（已做则确认）；
   - conftest 拆分 / 延迟 import（仅在 importtime 证实单模块 >5s 时做）。

**验收**：`TEST_PHASE_TIMING=1` 单文件 child ≤60s；25 passed 样例全绿；两次连续跑结果一致（无残留污染）。

### AIE-07 移植/批量提交流程 SOP（P1）

**写入位置**：`docs/testing/README.md` 新增「AIE 迭代 SOP」小节。

**规则**：
1. 特性移植（cherry-pick 多提交）：
   `git cherry-pick -x --no-verify <range>` 或先 `-n` 逐提交解决冲突；
   每个特性收尾跑一次 `python scripts/sync_all_generated.py`；
   测试命令固定 `TEST_PHASE_TIMING=1 python d:/filework/test.py --file ...`（Shell timeout ≥600s）；
   特性提交用 `--no-verify`；合并前统一跑一次 `pre-commit run --all-files` + CI。
2. 任何「新增/修改 `meta/schemas/*.yaml`」的提交，先跑 `sync_all_generated.py` 再提交。
3. 排查/验证顺序：1 秒级静态校验（`load_yaml_directory` / `sync_schema --diff`）→ 小文件测试 → 全量。
4. 禁止在移植任务里逐提交等 34 个钩子跑完才修生成物。

### AIE-08 规则注入瘦身（P2，度量先行）

- 度量口径：同一类任务（单 feature 开发）统计 `.trae/rules/` 注入字节数、自动压缩次数、
  工具输出清空次数（会话日志）。
- 试点：`excel-to-diagram/.trae/rules/scenarios/` 41 个文件 → 建 `scenarios/INDEX.md`（每条 1 行：
  触发场景 / 文件 / 关键约束），触发规则改为「先读 INDEX 再按需读单文件」；单文件上限 120 行。
- 验收：试点范围注入字节数下降 ≥40%，同类任务无规则遗漏（对照检查清单）。

---

## 4. 任务卡

| ID | 任务 | 优先级 | 依赖 | 产出 | 验收 |
|---|---|---|---|---|---|
| AIE-T1 | 快照指纹结构投影 hash + 单测 | P0 | 无 | `test_entry.py` / 单测文件 | §3 AIE-01 验收 |
| AIE-T2 | 预热超时 60s + 子阶段计时 | P0 | T1 | `test_entry.py` / `schema_sync_guard.py` | prepare_db 降幅记录 |
| AIE-T3 | `sync_all_generated.py`（含 --dry-run） | P0 | 无 | `scripts/sync_all_generated.py` | 生成物类 step 全 PASS |
| AIE-T4 | tenant 两钩子移 pre-push | P0 | 无 | `.pre-commit-config.yaml` | 提交不再触发 test.py |
| AIE-T5 | `consistency_gate.py` + 并行对照 → 下线旧钩子 | P0 | T3 | `meta/tools/consistency_gate.py` + 配置 | 钩子链 ≤60s，输出逐项一致 |
| AIE-T6 | conftest 子阶段打点 + 低风险快赢 4 项 | P1 | 无 | `conftest.py` | child ≤60s，25 passed 全绿 |
| AIE-T7 | SOP 写入 `docs/testing/README.md` | P1 | T3 | 文档 | 评审通过 |
| AIE-T8 | 规则注入度量 + scenarios 索引试点 | P2 | 无 | 度量报告 + 试点方案 | 注入字节 -40% |

---

## 5. 测试矩阵

| 对象 | 用例 | 断言 |
|---|---|---|
| `schema_projection_hash` | label/description 变化 | hash 不变 |
| `schema_projection_hash` | 字段名/类型/可空/索引/tenant_scoped 变化 | hash 变化 |
| `schema_projection_hash` | YAML 解析失败 / 生成物缺失 | 返回空串（不可复用） |
| `_is_snapshot_reusable` | src_fp 相同、base 未变 | True；任一变化 → False |
| `_warm_schema_guard` | 子进程超时 | 不抛异常、只打降级行、不重试 |
| `consistency_gate --all` | 与旧 CLI 逐 step 对照（构造 3 类失败：未生成 schema、缺规则 id、注册表漂移） | 两者 PASS/FAIL 一致且失败项集合一致 |
| `consistency_gate --changed-only` | staged 只改 docs | 全部 step skip（0 误报） |
| `sync_all_generated --dry-run` | 无写入 | 工作树无变化 |
| conftest 收尾 | 连续两次单文件测试 | 第二次无残留、结果一致 |

新增测试必须登记 `meta/core/db_backends.py`（`PG_READY_TEST_FILES` 或 `SQLITE_ONLY_TESTS`），
并通过 `python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns`。

---

## 6. 实施顺序与验证命令

1. T1 → T2：改后跑
   `TEST_PHASE_TIMING=1 python d:/filework/test.py --file meta/tests/service/test_activity_service.py`（临时 `label` 改动场景）
2. T3 → T4 → T5：改后跑 `pre-commit run --all-files` 并计时；构造「新增 YAML 未生成」验证 gate 能一次列全失败项
3. T6：改后跑 25 用例样例（`test_crm_lead_service.py` 等 4 文件）确认全绿 + child 耗时
4. T7/T8：文档与度量
5. 每步单独提交，提交后在本文件 §7 追加一行实测记录

---

## 7. 度量记录表

| 日期 | 项 | 改前 | 改后 | 命令/证据 |
|---|---|---|---|---|
| 2026-12-27 | 单文件总 Duration（重建场景） | 498.89s（prepare 342.89s + child 155.96s，预热 300s 超时） | 132.92s（prepare 87.87s + child 45.00s，预热上限 60s 超时降级）[AIE-01/02] | `TEST_PHASE_TIMING=1 python d:/filework/test.py --file meta/tests/core/test_schema_projection.py`（6 passed，见 bce46fd1） |
| 2026-12-27 | 单文件（快照命中） | 155.96s；prepare 约 0s | 40.98s（prepare 6.33s + child 34.59s）[AIE-01/02] | 同上二次运行（快照复用 + 投影 hash 6.33s） |
| 2026-12-27 | 生成物一键同步 | 逐钩子冷启动，失败 9 项 | 18/18 PASS，256.9s；回补 6 个漂移文件 [AIE-04] | `python scripts/sync_all_generated.py`（38513bb4，漂移 1026cd08） |
| 2026-12-27 | consistency_gate 对照（AIE-03） | 34 个独立钩子进程；13 项触发时 10~15min | 配置 0 不一致（entry/参数/files/always_run 逐项一致）；输出 25/25 一致（8 项 FAIL 为 main 既有基线漂移，旧 CLI 与 gate 完全同集）；gate `--all` 382.80s vs 旧 CLI 逐项 415.43s；25 个旧钩子已从 pre-commit 配置移除，CI 保留 | `python scripts/compare_gate_parity.py --json-out D:/filework/.tmp/gate_parity_20261227.json`（ad447b83 / 54df4488） |
| 2026-12-27 | 提交钩子链（AIE-03/05 后） | 10~15min（34 钩子，13 项触发 9 失败） | `python -m pre_commit run --all-files` 517.03s（其中 consistency-gate 358.71s；pre-commit 阶段只剩 scan-ai-content / ruff-syntax / ruff-advisory / consistency-gate / migration-policy-gate / test-asset-lint-changed，tenant 两钩子与 strict 钩子在 pre-push）。注：`--all-files` 会全量扫描存量文件，暴露 49 个存量 scan-ai-content 违规 + 8 项 main 既有漂移（与本次改动无关）；单次提交 `--changed-only` 只跑匹配 step | `python -m pre_commit run --all-files` 实测 elapsed=517.03s（本机无 pre-commit 命令，须 `python -m pre_commit`） |
| 2026-12-27 | 单文件 8 用例 child（AIE-06 后） | 155.96s（sessionstart 42.63 / 用例 44.38 / sessionfinish 77.53 / unconfigure 87.60 / atexit 90.30 → 结束 155.96） | 40.75s child / 47.25s Duration（configure 0.32→11.16、sessionstart 11.27、sessionfinish 21.22、persist_durations 0.17s、unconfigure 23.32→23.48、cleanup_worker_dbs 0.16s、atexit 25.47s；8 passed，`_report_leaked_threads` 默认跳过） | `TEST_PHASE_TIMING=1 python d:/filework/test.py --file meta/tests/service/test_activity_service.py`（快照命中，prepare 6.50s）（AIE-06 提交） |
| 2026-12-27 | 4 文件 28 用例回归 | 491.37s（25 用例，pytest 自报 62.63s） | 53.61s Duration（child 48.72s）；28 passed / 28 collected，0 failed；连续两轮（先单文件 8 passed 后 4 文件）均全绿无残留 | `TEST_PHASE_TIMING=1 python d:/filework/test.py --file meta/tests/service/test_activity_service.py,meta/tests/service/test_crm_lead_service.py,meta/tests/service/test_crm_opportunity_service.py,meta/tests/core/test_schema_projection.py` |
| 2026-12-27 | 工作日中位提交间隔 | 11.1min（12-27 全天基线） | 待下一工作日采样（AIE 工具已就位；本会话为实施期不具代表性） | git log 间隔统计 |

---

## 8. AIE-08 规则注入度量与拆分试点方案（P2，2026-12-27）

### 8.1 静态度量（`d:/filework/excel-to-diagram/.trae/rules`，2026-12-27 实测）

| 范围 | 文件数 | 字节 | 行数 | 说明 |
|---|---|---|---|---|
| 合计 | 90 | 620,577 | — | 含 core / scenarios / archive |
| core | 7 | 24,055 | 508 | 常驻规则 |
| scenarios | 41 | 245,447 | 5,115 | 占 39.5%，平均 5,987B / 125 行 |
| archive | 2 | 10,005 | 265 | 归档 |
| `d:/filework/.trae/rules` | 4 | 7,744 | — | workspace 级（铁律等） |

最大单文件（整篇注入风险最高）：
- `scenarios/5-development/meta-ui-view-config.md` 14,018B
- `scenarios/7-ai-collaboration/multi-agent-coordination.md` 14,005B
- `scenarios/5-development/agent-bootstrap.md` 10,973B
- `scenarios/5-development/responsive-adaptive-infra.md` 10,608B
- `scenarios/5-development/development-workflow.md` 9,868B
- `scenarios/6-test-debug/test-case-design.md` 9,681B

> 运行期口径（单任务注入字节 / 压缩次数）需 Trae 客户端侧会话数据，仓库侧只能给出以上静态基线；
> 试点时按「单任务被 Read/注入的 rules 文件字节和 + 会话压缩次数」采样对比。

### 8.2 拆分试点方案（不改 Trae 注入机制）

1. 新增 `scenarios/INDEX.md`（≤120 行）：关键词/任务类型 → 场景文件路由表；常驻规则只指向 INDEX，
   不再整篇注入 41 个场景文件。
2. 超过 120 行的场景文件拆为「主文件（决策树/步骤，≤120 行）+ `<name>-details.md`（背景/示例，按需 Read）」。
3. 先试点 6 个最大文件（合计 ~70KB，占 scenarios 28.5%）；预计 scenarios 侧注入体积从 245.4KB
   降到 ≤147KB（-40%），单任务通常只读取 1 个场景（~6KB）。
4. 验收：静态口径 scenarios 字节 -40%、单文件 ≤120 行；运行期以采样数据复核。

