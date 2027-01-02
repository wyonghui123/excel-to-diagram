# Spec：测试用例 DB 类型中性化与智能体防遗漏门禁（2027-01-02）

> 状态：草案（规划完成 · 未实施）
> 日期：2027-01-02
> 上位真源：[spec.md](./spec.md) §3.12.1（T-1..T-7）、§3.10 #22 / #25、§3.11.2；需求不另立口径，本文只做**细化实施设计**（规则语法 / CLI 契约 / 数据结构 / CI job / 里程碑 / 验收）。
> 输入复盘：[retro-test-suite-pg-adaptation-2026-12-28.md](./retro-test-suite-pg-adaptation-2026-12-28.md)（批 1–124 纳白+登记期 + 批 125–230 还债期，2027-01-02 债务清零 `7294b67a`）、[plan-batch-strategy-remaining-sqlite-only-debt-2026-12-30.md](./plan-batch-strategy-remaining-sqlite-only-debt-2026-12-30.md)（§1–§56 唯一批次台账）、[plan-full-suite-pg-adaptation-2026-12-18.md](./plan-full-suite-pg-adaptation-2026-12-18.md)（§11 批 1–124）。
> 关联交付物：`D:\filework\PG适配工作全面复盘报告-2027-01-02.html`（不随仓提交）。

---

## 0. 实现契约摘要（≤50 行）

1. **一句话目标**：新写/改写的测试默认在 SQLite 与 PG 双后端通过；豁免有主、有期、有账；门禁执行而非自声明；存量棘轮真实有效。
2. **四个失效模式（要堵的洞）**：F1 抄旧文件（整文件豁免 + 改旧文件不受登记检查）· F2 只跑 SQLite 就交付（CI 只跑 5 个核心 PG 文件）· F3 豁免零成本（子串判断、无元数据、无期限）· F4 棘轮过期（清零未重冻结，旧条目可重新登记）。
3. **P0-1 基线归零（WP-A）**：重冻结 `backend_manifest_baseline.json`（`snapshot_date=2027-01-02`、`excluded_tests={count:0,keys:[]}`）并同步 `SOURCE_SNAPSHOT_DATE`；`scripts/pg_debt.py` 新增 `check` 子命令（`total!=0` → exit 1）接入 pre-commit + CI；`test_backend_manifests.py` 加 `SQLITE_ONLY_TESTS == ()` 守卫。改棘轮类别为 `excluded_tests`/`excluded_scaffolds` 两类（D-1：`excluded_patterns` 是规则不是债务）。
4. **P0-2 执行门禁（WP-D）**：`scripts/lint_tests.py` 加 `--files <paths...>`；新增 `scripts/check_test_neutral.py`（单文件串联 lint → `--db sqlite` → `--db pg`，识别 module-level skip / 空收集）；CI `tests.yml` 新增观察 job `backend-pg-changed`（改动文件 ∩ manifest ready → PG 实跑，`continue-on-error: true`，`review_due: 2027-03-31`）。
5. **P0-3 模板与写法规约（WP-E）**：`test_file_template.py.tpl` 增 DoD 第 5 条（DB 中性化）、lint 命令补 `--sqlite-patterns`、示例改中性夹具 + 登记步骤；`.trae/rules/test-case-standards.md` 改掉 SQLite 反例与过时登记路径；`docs/testing/README.md` 修正登记入口（`backend_test_registry.py` / `TEST_READY_FILES`）。
6. **P1 豁免卫生（WP-B）**：结构化豁免头 `# ALLOW_SQLITE_SYNTAX: reason=…; owner=…; expires=YYYY-MM-DD; ref=…`；lint 校验字段齐全 / 未过期 / ref 存在；**裸头只保护 `meta/tests/lint_sqlite_allow_baseline.json` 冻结的存量命中**，新增命中一律 `sqlite-only-pattern`。
7. **P1 模式扩充（WP-C）**：`SQLITE_ONLY_PATTERNS` 7 → 22 条（新增 `:memory:` / `import sqlite3` / `sqlite3.*Error` / `row_factory` / `lastrowid` / `INSERT OR IGNORE|REPLACE` / `strftime(` / `IFNULL(` / `GROUP_CONCAT(` / `pragma_*` / `ATTACH` / `WITHOUT ROWID` / `sqlite_sequence` / `create_engine('sqlite` 等，扩展 `sqlite-now`）；新模式先 `severity=low` 观察 2 周再升 `medium`（D-2）。
8. **P1 提示语（WP-F）**：`unregistered-new-test` 文案改为「默认登记 `TEST_READY_FILES['pg']` + `gen_backend_manifests.py --write`」；`SQLITE_ONLY_TESTS` 冻结为空，重开走评审协议（§4.1 A4）。
9. **P2 收口（WP-G/H）**：`pg_debt.py metrics` 指标；`backed-pg-changed` 观察转阻塞；`PG_TEST_COMPAT=0` 转正评审（接 `backend-pg-strict` 的 `review_due`）；G-1（生产 `PostgreSQLAdapter` 与测试 `_AdapterCompatConnection` 方言实现合并）登记为后续。
10. **骨架原则**：真源仍只有三处 —— `meta/core/backend_test_registry.py`（模式/登记）、`scripts/lint_tests.py`（执行）、基线 JSON（棘轮）；本文不复制真值数字，所有计数以 2027-01-02 快照为准，运行时以命令输出为准。
11. **不做的**：不重写 332 个存量豁免文件；不改业务生产代码；不动 Phase 2–5 路线；T-6 种子一致性与 T-7 方言感知 SQL AST lint 不在本 spec（分别归 Phase 4 与后续 P3）。

## 1. 背景与证据

### 1.1 两次复盘结论（输入）

| 期 | 时间 | 做了什么 | 关键数字（快照，真源以命令为准） | 遗留缺口 |
|---|---|---|---|---|
| 期 1：纳白 + 登记期（批 1–124） | 2026-12-18 → 2026-12-29 | 建基线、按四种模式把测试纳入 PG 白名单、对不可迁移项做显式登记 | 测试文件 1870；PG 白名单 5 → 1753（约 95.3%）；`SQLITE_ONLY_TESTS` 债务人 2454 | 债务体量大；豁免头无元数据；模板/规则仍教 SQLite 写法；CI 不跑新增/改动测试（`retro §8.2` N-2/N-3/N-4） |
| 期 2：还债期（批 125–230） | 2026-12-29 → 2027-01-02 | 82 批回收 2454 条；生产侧修复（布尔改写表级判定、租户守卫方言别名、`OpsProvider` 维护能力等） | 债务 2454 → 0（`python scripts/pg_debt.py stats` → `total: 0 / files: 0 / whole_file_entries: 0`）；分支 `fix-sqlite-only-debt` 领先 merge-base 108 commits；517 个测试文件改动；最新提交 `7294b67a` | 清零后棘轮未重冻结（F4）；豁免文件 332 个（18%）；`excluded_patterns` 仅 7 条；CI 无改动测试 PG 实跑 |

### 1.2 现状事实快照（2027-01-02 实测）

| 指标 | 值 | 取证位置 |
|---|---|---|
| 测试文件数 | 1870 | `meta/tests/**/test_*.py` |
| PG 白名单 `TEST_READY_FILES['pg']` | 1783 | `meta/core/backend_test_registry.py:41` |
| `SQLITE_ONLY_TESTS` | 0（空元组） | `meta/core/backend_test_registry.py:2004` |
| `SQLITE_ONLY_SCAFFOLDS` | 18 | 同上 `:2086` |
| `SQLITE_ONLY_PATTERNS` | 7（`autoincrement` / `get-data-source-sqlite` / `pragma` / `sqlite-adapter` / `sqlite-master` / `sqlite-now` / `sqlite3-driver`） | 同上 `:2230`；生成物 `meta/core/backend_manifests/pg.json` |
| 冻结棘轮基线 | `snapshot_date=2026-12-28`，`excluded_tests.count=2454`（keys 全量旧 nodeid） | `docs/specs/spec-tenant-pg-rls-2026-12-16/backend_manifest_baseline.json` |
| 豁免头使用面 | 含 `ALLOW_SQLITE_SYNTAX` 子串的测试文件 332 个 | 文本扫描 `meta/tests/**/test_*.py` |
| 仍含 SQLite 语法的文本 | 600 个测试文件命中 `sqlite3.connect|SQLiteAdapter(|PRAGMA|AUTOINCREMENT|sqlite_master`（含注释/docstring） | 文本扫描 |
| CI PG 覆盖 | `tests.yml` `backend-pg` 只跑 `matrix.test_files`（5 个核心文件，`ci_backend_matrix.py` 派生）；`backend-pg-strict` 为 `PG_TEST_COMPAT=0` 观察 job（`continue-on-error: true`） | `.github/workflows/tests.yml` L145–287 |
| lint 豁免判定 | `scan()` 里 `allow_sqlite_syntax = "ALLOW_SQLITE_SYNTAX" in text`（整文件子串命中即整文件豁免） | `scripts/lint_tests.py` L1040–1070 |
| lint 登记检查 | `unregistered-new-test`（high）：全量校验所有文件、`--changed` 只查新增文件 | `scripts/lint_tests.py` L943–967 |
| pre-commit lint | `--changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns` | `.pre-commit-config.yaml` L118 |
| CI lint | 全量 `--fail-on high --baseline ... --sqlite-patterns`；changed `--fail-on medium --baseline ... --sqlite-patterns` | `.github/workflows/lint.yml` L65–88 |
| 模板 | DoD 4 条；lint 命令**不带** `--sqlite-patterns`；无 DB 中性化条目 | `meta/tests/_templates/test_file_template.py.tpl` L15–16 |
| 规则/文档残留 | `.trae/rules/test-case-standards.md` 第 6 条仍写旧登记入口 `meta/core/db_backends.py::PG_READY_TEST_FILES`，§8 模式 A 示例用 `get_data_source('sqlite', database=get_test_db_path())`；`docs/testing/README.md` L90 仍写 `PG_READY_TEST_FILES` / `SQLITE_ONLY_TESTS` 在 `db_backends.py` | 对应文件 |

### 1.3 四个失效模式（为什么债务会积累）

| 编号 | 失效模式 | 机制 | 复盘证据 | 对应工作包 |
|---|---|---|---|---|
| F1 | 抄旧文件 | 332 个文件有整文件 `ALLOW_SQLITE_SYNTAX` 子串豁免；agent 复制旧测试 / 在旧文件追加用例 → 不受任何 `sqlite-pattern` 检查 | 批 123–230 中大量迁移测试沿用 `new_compat_conn` 后必须补 `ALLOW_SQLITE_SYNTAX` 理由 | WP-B / WP-C |
| F2 | 只跑 SQLite 就交付 | CI PG job 只跑 5 个核心文件；新增/修改的测试文件从未在 PG 上执行；默认后端 sqlite → 本地全绿 | `retro §8.2` N-3；`tests.yml` `backend-pg` | WP-D |
| F3 | 豁免零成本 | `ALLOW_SQLITE_SYNTAX` 仅整文件子串判断：无 reason/owner/期限/ref；模式仅 7 条，`import sqlite3` / `:memory:` / `IFNULL(` 等不拦 | `retro §8.2` N-2；`lint_tests.py` L1040–1070 | WP-B / WP-C |
| F4 | 棘轮过期 | 债务清零后 `backend_manifest_baseline.json` 仍是 2454 条旧 keys：棘轮测试仍把旧 key 当"允许"，新登记可静默通过；`SQLITE_ONLY_TESTS` 为空未被守卫断言 | §1.2；`test_backend_manifests.py` L154–161、L661–682 | WP-A |

### 1.4 复盘缺口编号 → 工作包对照

| 缺口（retro §8） | 内容摘要 | 承接工作包 |
|---|---|---|
| N-1 | CI lint 未开 `--sqlite-patterns`（2026-12-29 批 123 已修 CI；模板 DoD 命令仍缺） | WP-E（模板/规则命令对齐） |
| N-2 | 模式面窄（7 条）+ `ALLOW_SQLITE_SYNTAX` 无元数据 | WP-B（结构化头+计数棘轮）+ WP-C（模式扩充） |
| N-3 | 登记是自声明，CI 不跑新登记文件 | WP-D（`check_test_neutral.py` + `backend-pg-changed`） |
| N-4 | 模板未教双后端写法 | WP-E（模板 DoD 第 5 条 + 中性示例 + 登记步骤） |
| N-5 | 兼容层/差异表可能假通过（`TEST_COMPAT_OBJECTS`、`PG_TEST_COMPAT=0` 仅观察） | WP-H（转正计划）+ §9 未决 Q4 |
| N-6 | 方言感知 SQL 解析 lint（sqlglot/sqlfluff）与种子一致性 | 不在本 spec（T-6/T-7 保留原条款，另行规划） |
| G-1 | 生产 `PostgreSQLAdapter` 与测试 `_AdapterCompatConnection` 两套方言实现漂移 | WP-H（登记为后续合并项，P2-8） |
| G-2/G-3/G-4/G-5/G-6/G-7 | 后端分派硬编码 / 迁移钩子写死 PG / schema-seed 资产 PG 专用 / provider 约定隐式 / 方言字符串分支 / CI 供给未模板化 | 已归 Phase 1.6 WP1–WP11 落地范围（spec.md §3.11.5），本 spec 不重复；仅 G-1 与测试中性化直接相关，纳入 WP-H |

---

## 2. 目标与非目标

### 2.1 目标（可度量）

| 编号 | 目标 | 度量口径（命令可复现） |
|---|---|---|
| G-A | 债务清零不可回退 | `python scripts/pg_debt.py stats` → `total: 0`；`python scripts/pg_debt.py check` → exit 0 |
| G-B | 棘轮与真相同步 | `backend_manifest_baseline.json` 的 `excluded_tests.count == 0`、`keys == []`，`snapshot_date == "2027-01-02"`；守卫断言 `len(registry.SQLITE_ONLY_TESTS) == 0` |
| G-C | 新增/修改测试经双后端实跑才准入 | `check_test_neutral.py --file <X>` 在 PG DSN 可用时返回 0；CI `backend-pg-changed` 对每个改动的 ready 测试文件在 `postgres:17` 上实跑（观察期后转阻塞） |
| G-D | 豁免有成本 | 新文件/改动文件新增 SQLite 命中 → 必须结构化头（四字段齐全、未过期、ref 存在）或改中性写法；裸头只保护基线冻结的存量命中 |
| G-E | 模式面覆盖常见 SQLite 专有写法 | `SQLITE_ONLY_PATTERNS` 7 → 22 条，每条带 `id/regex/reason/owner/removal_phase/severity`，`gen_backend_manifests.py --check` 通过 |
| G-F | 文档与模板不再误导 agent | 模板 DoD 5 条且 lint 命令含 `--sqlite-patterns`；`.trae/rules/test-case-standards.md` 无 SQLite 写法反例（或明确标注反例）；`docs/testing/README.md` 登记入口为 `backend_test_registry.py::TEST_READY_FILES` |

### 2.2 非目标

- 不重构/重写 332 个存量豁免文件（只做基线冻结计数，改动触碰时按新规则处理）。
- 不修改 `meta/` 生产代码（G-1 合并仅登记，不在本 spec 实施）。
- 不替代 Phase 2–5 路线图；不改 `PG_TEST_COMPAT` 默认值与 `backend-pg-strict` 观察状态（WP-H 只登记转正条件与评审日期）。
- 不引入新依赖（不安装 sqlglot/sqlfluff/pytest-testcontainers；T-7 留待后续）。
- 不改变 `test.py` / `test_entry.py` 的既有参数语义；`check_test_neutral.py` 只是其上层的编排脚本。

### 2.3 术语

| 术语 | 含义 |
|---|---|
| 中性测试（neutral test） | 不依赖 SQLite 专有语法/驱动/内存库语义、在全部 supported 测试后端可通过的测试 |
| 裸头（bare allow header） | 文件内仅出现 `ALLOW_SQLITE_SYNTAX` 子串、无结构化元数据的豁免 |
| 结构化豁免头（structured allow header） | 单行注释 `# ALLOW_SQLITE_SYNTAX: reason=…; owner=…; expires=YYYY-MM-DD; ref=…` |
| ready / excluded | per-backend manifest 的 `ready_test_files`（PG 可跑白名单）/ `excluded_tests`（SQLite-only 登记，现已冻结为空） |
| 观察 severity | pattern 条目可选字段 `severity: "low"`：仍上报但不阻断（2 周观察期后升 `medium`） |
| module-level skip | PG 下整文件被 `pytestmark = pytest.mark.skipif(...)` 或等价入口跳过（实际 0 用例运行） |
| 债务重开（reopen） | 清零后再次向 `SQLITE_ONLY_TESTS` 登记条目的行为（需评审协议，A4） |

---

## 3. 需求清单（P0 / P1 / P2）

> 每条需求映射到上位条款（spec.md §3.12.1 T-x）与工作包；验收标准（AC-x）见 §6。

| 编号 | 层级 | 需求 | 上位条款 | 工作包 | 验收 |
|---|---|---|---|---|---|
| P0-1 | P0 | 债务基线归零：重冻结 `backend_manifest_baseline.json`、同步 `SOURCE_SNAPSHOT_DATE`、`pg_debt.py check` 接入 pre-commit + CI、守卫断言 `SQLITE_ONLY_TESTS == ()`；`excluded_patterns` 退出棘轮类别（D-1） | T-2 | WP-A（§4.1） | AC-1、AC-2 |
| P0-2 | P0 | 执行门禁：`lint_tests.py --files`；`scripts/check_test_neutral.py`（lint → sqlite → pg，识别全量 skip / 空收集 / 缺 DSN）；CI `backend-pg-changed` 观察 job；pre-commit 可选本地 lint-only | T-3、T-1 | WP-D（§4.4） | AC-3、AC-4、AC-5 |
| P0-3 | P0 | 模板与写法规约：模板 DoD 第 5 条 + lint 命令带 `--sqlite-patterns` + 中性夹具示例 + 登记步骤；规则示例中性化；README 登记入口修正；契约测试守住 | T-4、T-1 | WP-E（§4.5） | AC-6 |
| P1-4 | P1 | 结构化豁免头语法 + lint 校验（字段齐全/未过期/ref 存在）+ 裸头存量计数棘轮 `lint_sqlite_allow_baseline.json` | T-2 | WP-B（§4.2） | AC-7 |
| P1-5 | P1 | 模式库扩充 7 → 22 条（D-2 观察 severity=low）；manifest 重新生成；schema 契约测试更新 | T-2 | WP-C（§4.3） | AC-8 |
| P1-6 | P1 | `unregistered-new-test` 与登记提示语更新：默认登记 `TEST_READY_FILES['pg']`；`SQLITE_ONLY_TESTS` 冻结为空、重开需评审 | T-2 | WP-F（§4.6） | AC-9 |
| P2-7 | P2 | CI 改动测试 PG 实跑观察转阻塞 + `PG_TEST_COMPAT=0` 转正评审（接 `backend-pg-strict` 的 `review_due: 2027-03-31`）+ PR 默认双跑 | T-3、T-5 | WP-H（§4.8） | AC-10 |
| P2-8 | P2 | G-1 方言实现合并立项（生产 `PostgreSQLAdapter` 与测试 `_AdapterCompatConnection` 共享方言兼容模块）；差异声明契约不重复 | T-5 | WP-H（§4.8） | AC-11 |
| P2-9 | P2 | 指标与周报：`pg_debt.py metrics` 输出豁免文件数 / 裸头数 / 结构化头数 / 各模式命中 / 存量债务 | T-2 | WP-G（§4.7） | AC-12 |
| W-1 | 流程 | 智能体固定 4 步工作流（写中性 → lint → 双跑 → 登记），写入规则与模板 | T-4 | §5 工作流 | 规则文件含该 4 步 |

## 4. 详细设计

### 4.0 决策（ADR 摘要）

| 编号 | 决策 | 理由 | 被否方案 |
|---|---|---|---|
| D-1 | `excluded_patterns` 退出「只降不升」棘轮类别；棘轮只约束 `excluded_tests` / `excluded_scaffolds`；pattern 清单仍由 schema 契约测试（元数据齐全、regex 可编译、数量与 registry 一致）守住 | pattern 是**规则**（新增规则会新增 key，语义上不是债务），继续放在只降不升棘轮会导致「加规则=抬高基线」的悖论 | 维持现棘轮 + 每次加规则人工抬基线（歧义大，容易被错用为抬高债务基线） |
| D-2 | 新 pattern 条目携带可选 `severity`（默认 `medium`）；P1 批次新增的 15 条先 `severity: "low"` 观察 ≥2 周，再升 `medium` | 避免一次性把存量 600 个文件全部变成阻断项，给存量迁移缓冲；规则面仍立即生效（只上报不拦） | 直接 `medium`（改动存量文件即被拦，摩擦大） |
| D-3 | 裸头豁免只保护 `meta/tests/lint_sqlite_allow_baseline.json` 冻结的存量命中；**结构化头**不受基线约束（有 owner/期限/ref 的显式授权） | 分层：存量冻结（不溯及）、增量显式授权（可审计、可到期） | 强制 332 个存量文件一次性补元数据（大爆炸、无收益） |
| D-4 | 双后端实跑校验由新脚本 `scripts/check_test_neutral.py` 统一编排，CI job 直接复用同一脚本 | 本地与 CI 一条命令、一个判定逻辑；避免 CI YAML 里散落 shell 判定 | 在 workflow 里写 shell 循环与 grep 解析（难维护、不可本地复用） |
| D-5 | `backend-pg-changed` 先进观察期（`continue-on-error: true`），转阻塞与 `backend-pg-strict` 同一个 `review_due: 2027-03-31` | 与现有 strict observer 的管理口径一致；先取证再阻塞 | 直接阻塞（若 PG 环境不稳会卡住普通 PR） |

### 4.1 WP-A：债务基线归零与防回潮（P0-1）

**A1 重冻结基线 JSON** `docs/specs/spec-tenant-pg-rls-2026-12-16/backend_manifest_baseline.json`

- `snapshot_date`: `"2026-12-28"` → `"2027-01-02"`
- `policy.scope`: `"excluded_tests / excluded_scaffolds"`（去掉 `excluded_patterns`，见 D-1）
- `backends.pg.excluded_tests`: `{"count": 0, "keys": []}`
- `backends.pg.excluded_scaffolds`：保持现有 18 条 keys 不变
- `backends.pg.excluded_patterns` 段：删除（不再受棘轮）；`sqlite` 后端的空段随同理
- 同步 `scripts/gen_backend_manifests.py::SOURCE_SNAPSHOT_DATE` → `'2027-01-02'`，执行 `python scripts/gen_backend_manifests.py --write` 刷新 `meta/core/backend_manifests/pg.json` / `sqlite.json` 的 `source_snapshot_date`；同步 `meta/tests/service/sql/test_backend_manifests.py::SNAPSHOT_DATE` → `"2027-01-02"`

**A2 守卫测试**（`meta/tests/service/sql/test_backend_manifests.py`）

| 改动 | 说明 |
|---|---|
| `RATCHET_CATEGORIES` → `("excluded_tests", "excluded_scaffolds")` | 与 D-1 一致；`STABLE_KEY_FIELD` 保留两项 |
| 新增 `test_sqlite_only_tests_frozen_empty` | `assert registry.SQLITE_ONLY_TESTS == ()`；`assert manifests.load_manifest('pg')['excluded_tests'] == []`；`assert baseline['backends']['pg']['excluded_tests'] == {"count": 0, "keys": []}` |
| 新增 `test_pattern_registry_contract` | `SQLITE_ONLY_PATTERNS` 每条含 `id/regex/reason/owner/removal_phase`（`severity` 可选，若存在只能取 `low/medium/high`）；`id` 不重复；`len(pg['excluded_patterns']) == len(registry.SQLITE_ONLY_PATTERNS)` |
| `test_pg_and_sqlite_snapshot_counts` | 把 `len(pg["ready_test_files"]) >= 1696` 改为 `== len(registry.TEST_READY_FILES['pg'])`（下限断言与真源重复）；`excluded_tests` 断言改为 `== 0` |
| `test_excluded_ratchet_baseline_schema_and_subset` | 基线 `policy.scope` 断言更新为不含 `excluded_patterns`；`excluded_tests.count == 0` |

**A3 `scripts/pg_debt.py` 新增 `check` 子命令**

```
python scripts/pg_debt.py check [--json] [--max N]
```
- 语义：读真源 `meta/core/backend_test_registry.py::SQLITE_ONLY_TESTS`（与 `stats` 同一读取函数），`total = 条目数`；若 `total > max`（默认 `max=0`）→ 打印每条的 `file::nodeid`（前 20 条）+ 修复指引（改中性夹具 / `ALLOW` 结构化头 / 重开评审）→ **exit 1**；否则 `[DEBT] ok (total=0)` → exit 0。
- `--json`：输出 `{"total": 0, "files": 0, "whole_file_entries": 0, "entries": []}`（与 `stats --json` 同 schema，供 CI 采集）。
- 用法失败（参数/读源失败）→ exit 2。
- 接入点：
  - `.pre-commit-config.yaml`：在 lint hook 之后新增 hook `sqlite-debt-zero`：`entry: python scripts/pg_debt.py check`，`language: system`，`pass_filenames: false`，`stages: [pre-commit]`（读注册表为本地文件，毫秒级）。
  - `.github/workflows/lint.yml`：`test-asset-lint` job 增加 step `python scripts/pg_debt.py check --json`（与 `--fail-on high` 的 lint 同 job，避免新增 job 启动成本）。

**A4 债务重开协议（评审例外，不新增代码机制）**

清零后若确需重新登记 SQLite-only 条目，唯一合法路径：
1. 在同一 PR 中修改 `SQLITE_ONLY_TESTS`（带 `reason/owner/removal_phase`）+ 更新 `test_backend_manifests.py` 的冻结断言（二者必须同时出现在 diff，否则 CI 红）；
2. PR 描述必须含 `reason:`、`到期日:`（YYYY-MM-DD）、审批人；
3. `backend_manifest_baseline.json` 的 `excluded_tests.keys` 只允许由评审 PR 追加，并在 PR 说明为何不能中性化；
4. 到期未回收视同违规，由 `removal_phase` 追踪（季度检查）。

### 4.2 WP-B：结构化豁免头 + 裸头计数棘轮（P1-4）

**B1 语法**（唯一合法形式，单行注释、位于文件前 30 行内且早于首个 `def/class`）：

```python
# ALLOW_SQLITE_SYNTAX: reason=验证 PG 兼容层 sqlite_master 视图回填; owner=test-infra; expires=2027-06-30; ref=meta/tests/service/sql/test_x.py
```

- 解析正则（`scripts/lint_tests.py` 新增）：

```python
ALLOW_HEADER_RE = re.compile(
    r"^\s*#\s*ALLOW_SQLITE_SYNTAX\s*:\s*(?P<meta>.+?)\s*$", re.MULTILINE
)
ALLOW_FIELD_RE = re.compile(r"(?P<k>reason|owner|expires|ref)\s*=\s*(?P<v>[^;]+?)\s*(?:;|$)")
```
- 取文件中**第一条**匹配 `ALLOW_HEADER_RE` 的注释作为结构化头；取不到但全文含 `ALLOW_SQLITE_SYNTAX` 子串 → 判定为裸头（legacy）。
- 字段语义：
  - `reason`：非空短句，说明为什么不能用中性写法；
  - `owner`：责任团队/角色（如 `test-infra`、`platform-core`）；
  - `expires`：`YYYY-MM-DD`，必须 > 当天；
  - `ref`：相对路径或 `路径::函数名`；校验目标文件存在、若带 `::` 则校验符号存在（复用现有 AST 探测逻辑）。
- 行为矩阵：

| 头状态 | 文件命中 SQLite 模式时 | lint finding | 级别 |
|---|---|---|---|
| 结构化头且字段齐全、未过期、ref 存在 | 允许（不产生 `sqlite-only-pattern`）；仍计入 metrics | 无 | — |
| 结构化头但缺字段 / 字段格式错（含 `expires` 非法日期） | 不豁免 → 照常上报命中 + 头本身报错 | `sqlite-allow-header-malformed` | medium（`--changed` 下阻断） |
| 结构化头但 `expires < today` | 不豁免 + 报错 | `sqlite-allow-header-expired` | high（全量/增量均阻断） |
| 结构化头但 `ref` 不存在 | 不豁免 + 报错 | `sqlite-allow-header-orphan-ref` | medium |
| 裸头（存量，在基线内） | 仅当该文件该 pattern 命中数 ≤ 基线计数时允许；超出部分上报 | `sqlite-only-pattern`（仅超出部分） | medium |
| 裸头（不在基线内 / 新增文件） | 不豁免 | `sqlite-only-pattern` | medium |

**B2 裸头计数棘轮** `meta/tests/lint_sqlite_allow_baseline.json`（非生成物，评审维护，只降不升）

```json
{
  "schema_version": 1,
  "snapshot_date": "2027-01-02",
  "policy": "only_decrease",
  "note": "裸头 ALLOW_SQLITE_SYNTAX 文件存量命中计数：只保护基线内命中，新增命中即报 sqlite-only-pattern",
  "files": {
    "meta/tests/service/sql/test_example.py": {"autoincrement": 2, "pragma": 1}
  }
}
```
- 生成方式：P1 实施批次一次性写入（`scripts/lint_tests.py --write-sqlite-allow-baseline meta/tests/lint_sqlite_allow_baseline.json`，新增 CLI 参数；脚本在写入时遍历 `meta/tests/**/test_*.py`，仅收录「含裸头且命中 > 0」的文件）。
- 棘轮规则（lint 内置）：
  - `--changed` / `--files` 模式：对改动文件中裸头的每个 pattern，允许 ≤ baseline 计数，超出部分逐条报 `sqlite-only-pattern`；基线外的新裸头文件直接报。
  - 全量模式：当前计数 > 基线 → 报 `sqlite-only-pattern`（中等，配合 `--fail-on high --baseline meta/tests/lint_baseline.json` 的 CI 全量 job：不影响现网；由 `--fail-on medium` 的增量 job 兜住）。
  - 基线只允许减少（删除或下调计数）；`--write-sqlite-allow-baseline` 写出的计数若比原基线大 → 需显式 `--allow-raise --reason "…"` 才生效并在输出标注 `[RAISE]`（评审可见）。
- 存量豁免文件数（332）本身也纳入 P2 metrics 追踪（不新增第二份基线）。

**B3 既有实现改造点**（`scripts/lint_tests.py`）

| 位置 | 现状 | 改为 |
|---|---|---|
| L1040–1070 `scan()` | `allow_sqlite_syntax = "ALLOW_SQLITE_SYNTAX" in text` 整文件布尔 | 解析头：`allow_info = _parse_allow_header(text, relpath)` → 返回 `{kind: structured|bare|none, valid, expires_ok, ref_ok, meta}`；命中计数按 pattern 分组 |
| L171–182 规则表 | 无豁免相关规则 | 追加 `sqlite-allow-header-malformed` medium、`sqlite-allow-header-expired` high、`sqlite-allow-header-orphan-ref` medium |
| L1483–1581 `main()` | 无 `--files`、无 allow-baseline 参数 | 追加 `--files`、`--sqlite-allow-baseline PATH`（默认 `meta/tests/lint_sqlite_allow_baseline.json`，存在则启用）、`--write-sqlite-allow-baseline PATH` |
| 全量 CI lint | `--baseline meta/tests/lint_baseline.json` | 不动；新规则的 finding 由 `lint_baseline.json` 的 ratchet 计数吸收（需在 P1 批次重新生成一次 `lint_baseline.json`，并 review diff 只增豁免相关 code 的计数不增高价值 code） |

### 4.3 WP-C：模式库扩充（P1-5）

**C1 新增/扩展 pattern**（写入 `meta/core/backend_test_registry.py::SQLITE_ONLY_PATTERNS`，每条带 `id/regex/reason/owner/removal_phase/severity`）

| # | id | regex | 为什么不是中性的 |
|---|---|---|---|
| 1 | `memory-db-uri` | `['"]:memory:['"]` | 内存库生命周期/隔离语义仅 SQLite 有 |
| 2 | `sqlite3-import` | `^\s*(?:import|from)\s+sqlite3\b` | 直连驱动；PG/其他后端无对应模块（需 `(?m)` 或逐行匹配） |
| 3 | `sqlite3-exception` | `\bsqlite3\.(?:Error|OperationalError|IntegrityError|DatabaseError|InterfaceError)\b` | 捕获具体驱动异常会让其他后端异常逃逸 |
| 4 | `row-factory` | `\brow_factory\b` | `sqlite3.Connection` 专有 API |
| 5 | `lastrowid` | `\.lastrowid\b` | 仅 sqlite3/MySQL 风格；PG 用 `RETURNING` |
| 6 | `insert-or-ignore` | `\bINSERT\s+OR\s+IGNORE\b` | SQLite/MySQL 语法；标准为 `ON CONFLICT DO NOTHING`（即使 compat 层会翻译，也说明用例依赖非标准 SQL） |
| 7 | `insert-or-replace` | `\bINSERT\s+OR\s+REPLACE\b` | 同上，标准为 `ON CONFLICT DO UPDATE` |
| 8 | `sqlite-strftime` | `\bstrftime\s*\(` | SQLite 日期函数；标准用 `to_char` / 参数化计算 |
| 9 | `ifnull-func` | `\bIFNULL\s*\(` | 标准为 `COALESCE(` |
| 10 | `group-concat` | `\bGROUP_CONCAT\s*\(` | SQLite 函数；标准为 `string_agg`（已在 `DIALECT_DIFFS` 登记翻译，但用例仍应显式） |
| 11 | `pragma-function` | `\bpragma_(?:table_info|index_list|foreign_key_list|index_info|database_list)\b` | SQLite 专有表值函数；中性做法用 `db_introspection` / provider |
| 12 | `attach-database` | `\bATTACH\s+DATABASE\b` | SQLite 专有 |
| 13 | `without-rowid` | `\bWITHOUT\s+ROWID\b` | SQLite 专有表选项 |
| 14 | `sqlite-sequence` | `\bsqlite_sequence\b` | SQLite 系统表 |
| 15 | `sqlalchemy-sqlite-url` | `create_engine\(\s*['"]sqlite|sqlite(?:\+\w+)?://` | 若测试用 SQLAlchemy 建 SQLite 引擎则绑定后端 |
| — | 扩展现有 `sqlite-now` | `\b(?:datetime|date|time)\s*\(\s*'now'\s*[,)]` | 覆盖 `datetime('now','-1 day')` 等变体 |

> 说明：`sqlite3.connect(` 已由现有 `sqlite3-driver` 覆盖；`PRAGMA xxx` 已由 `pragma` 覆盖；`sqlite_master/schema` 已由 `sqlite-master` 覆盖。新增条目总数 15，清单总量 7 → 22。

**C2 severity 机制**（lint 读取，`D-2`）

- pattern 条目可选字段 `severity`（`low|medium|high`，缺省 `medium`）。
- `_sqlite_only_pattern_hits()` 返回值附带该 pattern 的 severity；`sqlite-only-pattern` finding 的实际级别 = pattern.severity（写入 finding 的 `severity` 字段，不改变 code）。
- P1 落地时 15 条新 pattern 均 `severity: "low"`；观察期 2 周（或到 M4 评审）内收集命中数据，由 `pg_debt.py metrics` 输出；评审后统一改 `medium`（一次提交，改 registry + 重生成 manifest）。

**C3 manifest / 契约更新**

- `python scripts/gen_backend_manifests.py --write` 重新生成 `pg.json`（`excluded_patterns` 从 7 条变 22 条，每条含 `severity`）；`--check` 通过。
- `test_backend_manifests.py`：`test_pattern_registry_contract` 校验 `severity` 取值；因 D-1 已移除 `excluded_patterns` 棘轮，不需要修改基线 keys。
- `meta/tests/service/sql/test_db_backends_contract.py` 中若有断言 `len(excluded_patterns) == 7` 或计数，改为 `== len(registry.SQLITE_ONLY_PATTERNS)`（实施时 grep 确认）。

### 4.4 WP-D：双后端实跑门禁（P0-2）

**D1 `scripts/lint_tests.py` 新增 `--files`**（供 `check_test_neutral.py` 与单文件自检复用）

```
python scripts/lint_tests.py --files <path> [<path> ...] [--sqlite-patterns] [--fail-on {low,medium,high}] [--json]
```
- 与 `--changed` 共享同一过滤/扫描逻辑：只扫传入路径（校验必须位于 `meta/tests/` 且为 `test_*.py`，否则 exit 2）；不读 `lint_baseline.json` 计数（零容忍自检），但会读取 `lint_sqlite_allow_baseline.json`（裸头存量保护，与 `--changed` 同语义）。
- 输出沿用现有 finding 文本格式（`code|severity|path:line|message`），`--json` 输出数组。

**D2 `scripts/check_test_neutral.py`（新增）CLI 契约**

```
python scripts/check_test_neutral.py --file <path> [--file <path> ...]
       [--db both|sqlite|pg]          默认 both
       [--no-lint]                    跳过步骤 1
       [--require-pg]                 缺 PG_TEST_DSN 时 exit 2（默认也是 exit 2；仅语义显式化）
       [--skip-sqlite]                只跑 PG（CI 场景）
       [--timeout SEC]                单次后端运行超时，默认 300
       [--json PATH]                  结果落盘（CI artifact 用）
```

执行步骤（顺序固定）：

| 步骤 | 动作 | 判定 |
|---|---|---|
| 0 前置 | 校验路径在 `meta/tests/` 且为 `test_*.py`；读取 `TEST_READY_FILES['pg']`（仅提示，不阻断） | 违规 exit 2 |
| 1 lint | 调 `lint_tests.py --files <path> --sqlite-patterns --fail-on medium`（除非 `--no-lint`） | findings 非空 → 打印并 exit 1 |
| 2 SQLite 跑 | `python scripts/test_entry.py --file <path> --db sqlite`（子进程 env 设 `TEST_ENTRY=1`；解析 `passed/skipped/failed/collected`） | 退出码非 0 或 `collected == 0` → exit 1 |
| 3 PG 跑 | `python scripts/test_entry.py --file <path> --db pg`（要求 `PG_TEST_DSN` 环境变量；缺 → 打印「PG 未验证，不得宣称双后端通过」exit 2） | 退出码非 0 → exit 1 |
| 4 skip 判定 | 步骤 2/3 结果统计：`passed == 0 and skipped > 0` → `module-level-skip` 违规；`deselected == collected` → `all-deselected` 违规；`skipped > 0 and passed > 0` → `[WARN] partial skip`（不失败，计入输出） | 违规 exit 1 |

- 退出码：`0` 全部通过（含 `--db sqlite` 时 PG 未跑）；`1` lint 违规 / 测试失败 / 入口 skip 违规；`2` 环境或参数问题（无 `PG_TEST_DSN`、路径非法、runner 启动失败）。
- `--json` 输出 schema：
```json
{"file": "meta/tests/.../test_x.py", "lint": {"violations": 0, "findings": []},
 "sqlite": {"collected": 5, "passed": 5, "failed": 0, "skipped": 0, "exit": 0},
 "pg": {"collected": 5, "passed": 5, "failed": 0, "skipped": 0, "exit": 0},
 "verdict": "pass|fail|env", "reasons": []}
```
- 说明：`module-level-skip` 判定针对**现状**——`SQLITE_ONLY_TESTS` 已清零，ready 白名单内不应存在整文件 PG skip；若实施时发现白名单内仍有整文件 skip（例：批 230 遗留的少量 `pytestmark` skip 容器），必须先按 A4「债务重开协议」或改为用例级 `skipif` 并登记，再启用该判定（实施批次内先 grep 全量确认，见 §8 风险 R-3）。

**D3 CI job `backend-pg-changed`**（`.github/workflows/tests.yml` 追加，置于 `backend-pg` 之后）

```yaml
  # [CHANGED-PG-PLAN]
  # owner: platform-core
  # status: observer
  # created: 2027-01-02
  # target_milestone: Phase 4 / P2-7
  # review_due: 2027-03-31
  backend-pg-changed:
    name: Backend (changed tests on PostgreSQL)
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
    timeout-minutes: 20
    continue-on-error: true        # 观察期；P2-7 转阻塞时删除
    services:
      postgres:
        image: postgres:17
        env: {POSTGRES_USER: meta_migrator, POSTGRES_PASSWORD: meta_migrator_test_pw, POSTGRES_DB: meta_test}
        ports: ['5432:5432']
        options: >-
          --health-cmd "pg_isready -U meta_migrator -d meta_test"
          --health-interval 10s --health-timeout 5s --health-retries 10
    env:
      TEST_DB_BACKEND: pg
      PG_TEST_DSN: 'postgresql://meta_migrator:meta_migrator_test_pw@localhost:5432/meta_test'
      TEST_ENTRY: '1'
      PYTHONIOENCODING: 'utf-8'
    steps:
      - uses: actions/checkout@v4
        with: {fetch-depth: 0}
      - uses: actions/setup-python@v5
        with: {python-version: '3.11', cache: pip, cache-dependency-path: requirements*.txt}
      - run: |
          python -m pip install --upgrade pip
          pip install -r requirements-dev.txt
          python -m meta.tools.sync_schema --source sqlite --local meta/architecture.db
          python scripts/gen_backend_manifests.py --check
      - name: Select changed tests (ready ∩ PR diff)
        id: changed
        run: |
          python scripts/check_test_neutral.py --changed "${{ github.event.pull_request.base.sha }}" \
            --db pg --skip-sqlite --no-lint --list-only --github-output "$GITHUB_OUTPUT"
      - name: Run changed tests on PostgreSQL
        if: steps.changed.outputs.count != '0'
        run: |
          python scripts/check_test_neutral.py --changed "${{ github.event.pull_request.base.sha }}" \
            --db pg --skip-sqlite --no-lint --require-pg --json test_temp/pg_changed.json
      - name: Summary
        if: always()
        run: |
          {
            echo "## backend-pg-changed (observer)";
            echo "- changed ready test files: ${{ steps.changed.outputs.count }}";
            echo "- outcome: ${{ steps.changed.outcome }}";
          } >> "$GITHUB_STEP_SUMMARY"
```

- `--changed <base>` 语义（在 `check_test_neutral.py` 内实现，避免额外脚本）：`git diff --name-only --diff-filter=AMR <base>...HEAD` ∩ `meta/tests/**/test_*.py` ∩ `manifest.ready_test_files[pg]`；排除 `SQLITE_ONLY_TESTS`（当前为空）；输出空格分隔列表与 `count`。
- `--list-only`：只做选择并写 `GITHUB_OUTPUT`（`files=...`、`count=N`），不执行测试；无文件时 `count=0`，job 后续 step 跳过（整体 job 绿）。
- 观察期要求：连续 10 次 PR 运行无假失败（且至少有 3 次真实执行记录）后，P2-7 评审转阻塞（删 `continue-on-error`，并更新 `[CHANGED-PG-PLAN]` 注释状态）。
- 对应契约测试（新增，放 WP-E 的新测试文件）：断言 `.github/workflows/tests.yml` 含 job `backend-pg-changed`、含 `continue-on-error: true`、含 `review_due: 2027-03-31` 注释（与 `backend-pg-strict` 的守卫风格一致）。

**D4 pre-commit 本地挂钩**（可选、低摩擦）

- 在 lint hook 之后追加 `test-neutral-lint`：`entry: python scripts/lint_tests.py --files`（`files: ^meta/tests/.*\.py$`、`pass_filenames: true`、`args: [--sqlite-patterns, --fail-on, medium]`）。
- 不加本地 PG 实跑（依赖外部 PG 实例，不符 pre-commit 低延迟约束）；双跑由 agent 4 步工作流或 CI 保证。

### 4.5 WP-E：模板 / 规则 / 文档修正（P0-3）

| 文件 | 现状问题 | 改为 |
|---|---|---|
| `meta/tests/_templates/test_file_template.py.tpl` | DoD 4 条、无 DB 中性化要求；lint 命令 L15–16 无 `--sqlite-patterns`；示例只用 `api_client` | ① DoD 增第 5 条「DB 中性化：只用 `db` fixture / `make_ds` / `new_compat_conn`；禁止 `import sqlite3`、`PRAGMA`、`sqlite_master`、`AUTOINCREMENT`、`datetime('now')`、`:memory:`、`IFNULL(` 等 SQLite 专有写法（清单见 `SQLITE_ONLY_PATTERNS`）；新文件登记 `TEST_READY_FILES['pg']` 并运行 `python scripts/gen_backend_manifests.py --write`；本地双跑 `python scripts/check_test_neutral.py --file <路径>`，无 PG 时用 `--db sqlite` 并注明未验 PG」；② lint 命令补 `--sqlite-patterns`；③ 示例段增「中性夹具用法」小节（`db` fixture / `make_ds` 二选一示例） |
| `.trae/rules/test-case-standards.md` | 第 6 条写旧入口 `meta/core/db_backends.py::PG_READY_TEST_FILES`；§8 模式 A 示例 L101 仍教 `get_data_source('sqlite', database=get_test_db_path())` | 第 6 条改为 `meta/core/backend_test_registry.py::TEST_READY_FILES['pg']`（登记后 `gen_backend_manifests.py --write`；`SQLITE_ONLY_TESTS` 已冻结为空，重开需评审）；L101 示例改为中性（`make_ds(...)` 或 `db` fixture），原 SQLite 写法移入「❌ 反例」并注明原因 |
| `docs/testing/README.md` | L90 写「新增测试文件必须登记 `meta/core/db_backends.py`（`PG_READY_TEST_FILES` 或 `SQLITE_ONLY_TESTS`）」 | 改为：「登记 `meta/core/backend_test_registry.py::TEST_READY_FILES['pg']` → `python scripts/gen_backend_manifests.py --write` → `--check`；`SQLITE_ONLY_TESTS` 已冻结为空（清零，2027-01-02），不得新增；写完用 `check_test_neutral.py --file <X>` 双跑」 |
| `.trae/rules/test-case-standards.md` 新增 4 步工作流 | 无 | 增「新增/改动测试 4 步：写中性 → lint（`--sqlite-patterns`）→ 双跑（`check_test_neutral.py`）→ 登记（`TEST_READY_FILES['pg']` + manifest）」 |

**契约测试**（新增 `meta/tests/service/sql/test_test_neutral_contract.py`，并登记 `TEST_READY_FILES['pg']`，SQLite + PG 双通过）：
- 断言模板文本含 `--sqlite-patterns`、`DoD` 第 5 条关键词（`SQLITE_ONLY_PATTERNS` / `check_test_neutral`）；
- 断言 `docs/testing/README.md` 不含 `PG_READY_TEST_FILES`；`.trae/rules/test-case-standards.md` 不含 `get_data_source('sqlite'`；
- 断言 `meta/core/backend_manifests/pg.json` 的 `excluded_tests == []` 且 `backend_manifest_baseline.json` 的 `excluded_tests.count == 0`；
- 断言 `scripts/check_test_neutral.py` 存在且 `--help` 列出 `--changed/--file/--db/--require-pg`（子进程或 argparse 检查）；
- 断言 `.github/workflows/tests.yml` 含 `backend-pg-changed` 观察 job 标记（与 D3 一致）。

### 4.6 WP-F：登记提示语语义修正（P1-6）

| 位置 | 现状 | 改为 |
|---|---|---|
| `scripts/lint_tests.py::_unregistered_new_test_findings`（L943–967） | 提示加入 `PG_READY_TEST_FILES` 或 `SQLITE_ONLY_TESTS`（已过时/债务口径） | 提示：「登记到 `meta/core/backend_test_registry.py::TEST_READY_FILES['pg']`，并运行 `python scripts/gen_backend_manifests.py --write`；`SQLITE_ONLY_TESTS` 已清零冻结（新增需评审协议，见 spec §4.1 A4）；写完用 `python scripts/check_test_neutral.py --file <路径>` 验证双后端」 |
| `scripts/lint_tests.py` 规则说明 docstring | 未提登记默认口径 | 补一行说明默认登记语义 |
| `meta/core/backend_test_registry.py` 中 `SQLITE_ONLY_TESTS` 上方注释 | 已有空表注释 | 追加冻结声明与重开协议链接（指向本文档 §4.1 A4） |

### 4.7 WP-G：指标与周报（P2-9）

**G1 `scripts/pg_debt.py metrics [--json] [--since <rev>]`**

输出字段：

```json
{
  "debt_total": 0,
  "debt_files": 0,
  "allow_header_files": 332,
  "allow_structured_files": 0,
  "allow_bare_files": 332,
  "sqlite_pattern_hits": {"autoincrement": 0, "pragma": 0},
  "new_hits_since": {"rev": null, "count": 0},
  "changed_ready_ratio": null
}
```
- 采集口径：`allow_*` = 扫 `meta/tests/**/test_*.py`（与 lint 同解析器，直接 import `scripts/lint_tests.py` 的函数）；`sqlite_pattern_hits` = 全量命中按 pattern id 聚合；`new_hits_since` = 以 `git diff <rev>...HEAD` 的改动测试文件计数（可选）；`changed_ready_ratio` 由 CI `backend-pg-changed` 的 `--json` 结果填，本地为 `null`。
- 周报载体：CI `backend-pg-changed` job 的 `GITHUB_STEP_SUMMARY` 追加 metrics 行；不落新文件、不发通知。
- 阈值告警（P2，仅指标展示不阻断）：`allow_bare_files` 上升、或 `allow_structured_files / 测试文件数 > 10%`、或 `new_hits_since.count > 0`（升 medium 后）。

### 4.8 WP-H：P2 收口（P2-7 / P2-8）

| 项 | 内容 | 触发/日期 |
|---|---|---|
| H1 | `backend-pg-changed` 观察转阻塞：删除 `continue-on-error: true`，更新 `[CHANGED-PG-PLAN]` 状态与契约测试 | 2027-03-31 评审（与 `backend-pg-strict` 同一 `review_due`；期间≥10 次 PR 无假失败、≥3 次真实执行） |
| H2 | `PG_TEST_COMPAT=0` 转正：`backend-pg-strict` 去观察态（N-5 / `T-5`）；此转正还依赖 compat 对象清零（Phase 4 / G4），本 spec 只登记依赖与评审，不抢跑 | 与 H1 同评审会 |
| H3 | PR 默认双跑：CI 覆盖 = `backend-pg` 5 核心 + `backend-pg-changed` 改动文件；`backend-fast`（unit，默认 SQLite）保持不变；夜间 `schedule` 可另行加白名单抽样全量（不在本 spec 强制） | H1 转阻塞时同 PR |
| H4 | G-1 方言实现合并立项：生产 `PostgreSQLAdapter` 与测试 `_AdapterCompatConnection` 抽共享方言兼容模块（布尔/日期归一、`PRAGMA→information_schema`、`sqlite_master` 兼容视图、`INSERT OR IGNORE`、触发器、DDL/索引/FK 改写）；兼容层只保留 sqlite3 API 形状；迁移到 `DIALECT_DIFFS` 单点 | 开独立 spec/计划，属 Phase 1.6 WP9 后续；本 spec 仅登记（Q4） |

---

## 5. 智能体工作流（固定 4 步，写入规则 §4.5）

> 规则文件（`.trae/rules/test-case-standards.md`）与模板（`test_file_template.py.tpl`）写入同一份 4 步，agent 不再靠记忆。

| 步 | 动作 | 命令 / 约束 |
|---|---|---|
| 1 写 | 用中性写法：`db` fixture / `make_ds` / `new_compat_conn`；断言用中性异常与 SQL（`COALESCE` / `ON CONFLICT` / 标准日期计算）；不 `import sqlite3`、不用 `:memory:`、不写 `PRAGMA` / `sqlite_master` / `AUTOINCREMENT` / `datetime('now')` / `IFNULL(` | 模板 `test_file_template.py.tpl` |
| 2 查 | 跑 lint（带 `--sqlite-patterns`） | `python scripts/lint_tests.py --files <path> --sqlite-patterns --fail-on medium`（或 `--changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns`） |
| 3 双跑 | 有 PG DSN 时跑 `check_test_neutral.py --file <path>`（sqlite+pg）；无 PG 时至少 `--db sqlite` 并在交付说明中注明「PG 未验证」，不得宣称双后端通过 | `python scripts/check_test_neutral.py --file <path>`；缺 `PG_TEST_DSN` 返回 exit 2 |
| 4 登记 | 新文件登记 `TEST_READY_FILES['pg']` → 重生成 manifest → `--check` | `python scripts/gen_backend_manifests.py --write` → `--check` |

> 改动存量带裸头豁免的文件：若新增命中超过基线，二选一 —— 改中性写法，或在文件头改/补**结构化豁免头**（`expires` 必填，到期前回收）。禁止新增裸头。

---

## 6. 验收与门禁

### 6.1 验收标准（AC）

| AC | 对应需求 | 验收方法（命令 / 断言） | 通过条件 |
|---|---|---|---|
| AC-1 | P0-1 | `python scripts/pg_debt.py stats`；`python scripts/pg_debt.py check` | `total: 0`；`check` exit 0；人为插入 1 条登记 → exit 1（单测覆盖） |
| AC-2 | P0-1 | `pytest meta/tests/service/sql/test_backend_manifests.py`；读 `backend_manifest_baseline.json` | 冻结守卫通过；基线 `snapshot_date=2027-01-02`、`excluded_tests={count:0,keys:[]}`；`policy.scope` 不含 `excluded_patterns` |
| AC-3 | P0-2 | pre-commit 新增 hook 生效（`git commit` 触发）；探针新测试文件含 `sqlite3.connect(` → `lint_tests.py --files` exit 1 | 探针被拦，code=`sqlite-only-pattern`；合法中性文件 exit 0 |
| AC-4 | P0-2 | 有 `PG_TEST_DSN`：`python scripts/check_test_neutral.py --file <探针>`；无 DSN：同命令；探针文件为 `pytestmark = pytest.mark.skipif(current_backend() != 'sqlite')` | 合规文件 exit 0 且 JSON 中 `pg.passed > 0`；无 DSN exit 2；module-level skip 探针 exit 1 且 reason=`module-level-skip` |
| AC-5 | P0-2 | `python -c "import yaml;yaml.safe_load(open('.github/workflows/tests.yml',encoding='utf-8'))"`（或用仓库既有 workflow 校验）；契约测试断言 job 名与观察标记 | YAML 合法；`backend-pg-changed` 存在、`continue-on-error: true`、`review_due: 2027-03-31`；`ci_backend_matrix.py --check` 仍通过 |
| AC-6 | P0-3 | `pytest meta/tests/service/sql/test_test_neutral_contract.py` | 模板/规则/README/manifest/基线/CI 断言全部通过；新测试文件在 SQLite 与 PG 双通过 |
| AC-7 | P1-4 | 构造探针：新文件带裸头 `# ALLOW_SQLITE_SYNTAX` + `PRAGMA x`；老裸头文件改动新增 1 条 `IFNULL(`；过期结构化头；`ref` 不存在 | 新裸头 → `sqlite-only-pattern` 阻断；老裸头新增命中超出基线 → 阻断；过期 → `sqlite-allow-header-expired` (high)；ref 不存在 → `sqlite-allow-header-orphan-ref`；完整结构化头 → 放行且计入 metrics |
| AC-8 | P1-5 | `python scripts/gen_backend_manifests.py --check`；`pytest meta/tests/service/sql/test_backend_manifests.py`；`python scripts/pg_debt.py metrics --json` | 22 条 pattern 元数据齐全；`severity` 取值合法；观察期条目为 `low`；`--check` exit 0 |
| AC-9 | P1-6 | 探针：新增未登记测试文件 → `lint_tests.py --files`（或 `--changed`） | `unregistered-new-test` 提示语包含 `TEST_READY_FILES['pg']`、`gen_backend_manifests.py --write`、`SQLITE_ONLY_TESTS` 冻结说明 |
| AC-10 | P2-7 | CI 运行记录（≥10 次 PR、≥3 次真实执行无假失败）；评审记录 | `backend-pg-changed` 去 `continue-on-error`；契约测试摘要同步更新 |
| AC-11 | P2-8 | 独立 spec/计划文档立项并登记 `docs/specs/INDEX.md` | G-1 有 owner 与里程碑 |
| AC-12 | P2-9 | `python scripts/pg_debt.py metrics --json` | 字段齐全（§4.7 schema）；数值与手工扫描一致（同一解析器） |

### 6.2 门禁接入点总览

| 层 | 位置 | 触发时机 | 判定 |
|---|---|---|---|
| pre-commit | `.pre-commit-config.yaml`（现有 lint hook，L118） | 每次提交 | `lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns`（不变） |
| pre-commit | 新增 hook `sqlite-debt-zero` | 每次提交 | `pg_debt.py check`（A3） |
| pre-commit | 新增 hook `test-neutral-lint` | 改动 `meta/tests/*.py` | `lint_tests.py --files <staged> --sqlite-patterns --fail-on medium`（D4） |
| CI lint | `.github/workflows/lint.yml`（L65–88） | push / PR | 现规则不变 + 新增 `pg_debt.py check --json` step |
| CI tests | `tests.yml` `backend-pg` | push / PR | 5 核心文件（不变） |
| CI tests | `tests.yml` `backend-pg-changed`（新增，D3） | PR | 改动 ready 测试文件 PG 实跑（观察期） |
| 契约测试 | `meta/tests/service/sql/test_backend_manifests.py` + `test_test_neutral_contract.py` | 全量/增量测试（unit 车道） | 冻结断言、pattern 契约、模板/规则/CI 断言 |

### 6.3 测试计划（守卫脚本自身要有单测）

| 被测对象 | 新增/修改测试 | 关键断言 |
|---|---|---|
| `pg_debt.py check` | `meta/tests/service/sql/test_pg_debt_check.py`（或并入 `test_test_neutral_contract.py`） | `total=0` → exit 0；注入条目（monkeypatch registry 或临时 JSON）→ exit 1 + 输出指向评审；`--json` schema |
| `lint_tests.py --files` + 结构化头解析 | `meta/tests/service/sql/test_lint_sqlite_allow_header.py` | malformed / expired / orphan-ref / bare 基线内允许 / bare 基线外阻断 五种用例 |
| `check_test_neutral.py` | `meta/tests/service/sql/test_check_test_neutral.py` | `--list-only` 选择集合（临时 git 仓库或 fixture 文件）；无 DSN → exit 2；module-level skip 检测（mock runner 输出） |
| 模板/文档/CI 契约 | `meta/tests/service/sql/test_test_neutral_contract.py` | §4.5 列出的断言 |

> 约定：以上新测试文件均登记 `TEST_READY_FILES['pg']`，SQLite 与 PG 双通过；不依赖真实 PG 的单测用注入/mock，不直连生产库。

---

## 7. 里程碑与批次拆分

| 里程碑 | 范围 | 交付物 | 验收 | 回滚 |
|---|---|---|---|---|
| **M1 止血（P0-1）** | WP-A + WP-E | 基线重冻结 + `SOURCE_SNAPSHOT_DATE` 同步 + `pg_debt.py check` + pre-commit/CI 接入 + 守卫测试 + 模板/规则/README 修正 + `test_test_neutral_contract.py` | AC-1、AC-2、AC-6（WP-E 部分） | 单 commit revert；基线 JSON 有 git 历史 |
| **M2 执行门禁（P0-2）** | WP-D + WP-F | `lint_tests.py --files` + `check_test_neutral.py` + CI `backend-pg-changed` 观察 job + 契约测试 + 提示语修正 | AC-3、AC-4、AC-5、AC-9 | 删除 CI job（观察期不阻塞）；脚本可独立 revert |
| **M3 豁免卫生（P1）** | WP-B + WP-C | 结构化头解析与 3 条 finding + 裸头基线 `lint_sqlite_allow_baseline.json` + 15 条新 pattern（`low` 观察）+ manifest 重生成 + 单测 | AC-7、AC-8 | pattern `severity` 回 `low` 或删除条目；allow-baseline 可 revert |
| **M4 收口（P2）** | WP-G + WP-H | `pg_debt.py metrics` + 观察转阻塞评审 + `PG_TEST_COMPAT=0` 转正评审 + G-1 立项 | AC-10、AC-11、AC-12 | 转阻塞回退为 `continue-on-error: true`；metrics 只读无副作用 |

- 批次建议：M1 1 批、M2 1–2 批、M3 1 批、M4 按评审日期（`review_due: 2027-03-31`）。每批均按仓库流程在独立 worktree 提交、带 `L1/L2/L3` trailers、更新 `docs/specs/INDEX.md` 与台账（如涉及批号）。
- 先用命令复核「现状快照」再开工（§1.2 数字以开工日实跑为准；若有漂移，先更新本文档 §1.2 再实施）。

---

## 8. 风险与回滚

| 编号 | 风险 | 可能性 | 影响 | 缓解 | 回滚 |
|---|---|---|---|---|---|
| R-1 | 重冻结基线/`SNAPSHOT_DATE` 改动与现有 `test_backend_manifests.py` 的 `source_snapshot_date == SNAPSHOT_DATE` 断言冲突 | 中 | 测试红 | A1 同步改 3 处（生成器、基线、测试常量）并 `--write` 重生成 manifest；开工先跑 `--check` | revert 该批 |
| R-2 | 新 pattern 立即 `medium` 导致普通改动被大量误拦 | 高 | 摩擦 | D-2：新条目 `severity: low` 观察 ≥2 周；旧 7 条不变；只对新增/改动文件生效 | 改回 `low` |
| R-3 | 白名单内仍有整文件 PG skip（批 230 遗留 `pytestmark` skip 容器），`module-level-skip` 判定上线即红 | 中 | 门禁不可用 | M2 开工先全量 grep `skipif` / `pytest.mark.skip` 于 `TEST_READY_FILES['pg']` 命中文件；先按 A4 处理或降级为 `[WARN]` 观察 | 判定降 `[WARN]` |
| R-4 | 新增 CI `backend-pg-changed` 拉长 PR 时长 / PG service 启动不稳 | 中 | 观察数据不足 | `timeout-minutes: 20`、只跑改动文件、`--changed` 空集跳过；观察期 `continue-on-error: true` | 删除 job |
| R-5 | 结构化头解析正则误伤注释/docstring 中恰好出现 `ALLOW_SQLITE_SYNTAX:` 的文本 | 低 | 误判 | 只取**行首注释行**匹配（`^\s*#\s*ALLOW_SQLITE_SYNTAX\s*:`）；测试覆盖 | 修 parser |
| R-6 | 裸头基线生成时把 332 文件全收录，之后有人用 `--write-sqlite-allow-baseline` 抬高计数绕过 | 低 | 棘轮失效 | 默认拒抬（raise 需 `--allow-raise --reason`），输出 `[RAISE]` 供评审 | — |
| R-7 | CI `lint.yml` 全量 job 因 `lint_baseline.json` 未同步新 code 而红 | 中 | 阻断 | P1 批次重生成 `lint_baseline.json` 并 review diff；全量 job 是 `--fail-on high`，新规则 medium 不阻断 | 重新生成基线 |
| R-8 | 文档/模板改完但 agent 仍照旧文件写 | 中 | 效果打折 | 4 步工作流 + pre-commit `--files` + `backend-pg-changed` 兜底 | 持续 metrics 观察 |

---

## 9. 未决问题（Open Questions）

| 编号 | 问题 | 建议默认 | 需谁定 |
|---|---|---|---|
| Q1 | `excluded_patterns` 棘轮分离（D-1）是否被接受？基线 JSON 删该段后，现有 `test_backend_manifests.py` 的 `test_excluded_ratchet_baseline_schema_and_subset` 断言需同步改 | 接受 D-1（规则≠债务） | 评审（M1 开工前确认） |
| Q2 | 存量 332 个裸头豁免文件是否需要限期（如 2027-06-30 前全部补结构化头或中性化）？ | 不设硬期限；先观察 `allow_bare_files` 指标，若 3 个月不降再设期限 | 复盘责任人（M4 评审） |
| Q3 | `module-level-skip` 判定是 P0（M2 即阻断）还是 P1（先 `[WARN]` 再升）？依赖 R-3 的 grep 结果 | 若 grep 命中为 0 → M2 阻断；否则先 `[WARN]` | 实施批次现场定 |
| Q4 | G-1 方言合并归属：并入 Phase 1.6 WP9 后续，还是单独立 spec？ | 单独立 spec（跨生产/测试两域，改动面大） | M4 评审 |
| Q5 | `Lint` 结构化头的 `ref` 是否要求必须在 `TEST_READY_FILES['pg']` 中？ | 不强制（豁免文件可能是 SQLite 专用登记，已清零后应罕见，强制会误伤测试自身夹具文件） | 评审 |
| Q6 | `backend-pg-changed` 观察期是否需要夜间全量白名单抽样 job？ | 不做（超出本 spec 范围，归 `T-3` 后续） | M4 评审 |

---

## 10. 附录：证据索引

| 证据 | 位置 |
|---|---|
| 主线 spec（T-1..T-7、§3.12.1 测试基础设施适配、§3.10 #17–#23、§3.11.2 多 DB 兼容策略、§4 Phase 1.6 DB 类型逻辑中性化） | `docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md` |
| 复盘（G-1..G-7、N-1..N-6、§8.4 优先级） | `docs/specs/spec-tenant-pg-rls-2026-12-16/retro-test-suite-pg-adaptation-2026-12-28.md` |
| 全量计划（§11 批 1–124、§12 变更记录） | `docs/specs/spec-tenant-pg-rls-2026-12-16/plan-full-suite-pg-adaptation-2026-12-18.md` |
| 批次台账（§1–§56，唯一） | `docs/specs/spec-tenant-pg-rls-2026-12-16/plan-batch-strategy-remaining-sqlite-only-debt-2026-12-30.md` |
| 债务清零提交 | `7294b67a`（分支 `fix-sqlite-only-debt`，2027-01-02） |
| 真源注册表（TEST_READY_FILES / SQLITE_ONLY_TESTS / SQLITE_ONLY_SCAFFOLDS / SQLITE_ONLY_PATTERNS） | `meta/core/backend_test_registry.py` |
| 生成 manifest（`--write` 写 / `--check` 校验） | `meta/core/backend_manifests/pg.json`、`sqlite.json`；生成器 `scripts/gen_backend_manifests.py` |
| 冻结棘轮基线 | `docs/specs/spec-tenant-pg-rls-2026-12-16/backend_manifest_baseline.json` |
| 棘轮/契约测试 | `meta/tests/service/sql/test_backend_manifests.py`（L154–161 `_ratchet_violations`、L64–72 `RATCHET_CATEGORIES`、L239 计数断言） |
| lint 实现（规则定义 L171–182、excluded 模式读取 L186–213、unregistered-new-test L943–967、scan 豁免 L1040–1070、CLI L1483–1581） | `scripts/lint_tests.py` |
| CI 门禁 | `.github/workflows/lint.yml` L65–88；`.github/workflows/tests.yml` L30–91、L145–287；`.pre-commit-config.yaml` L118 |
| 模板与规则 | `meta/tests/_templates/test_file_template.py.tpl`；`.trae/rules/test-case-standards.md`；`docs/testing/README.md` L90 |
| 外部复盘报告（不随仓） | `D:\filework\PG适配工作全面复盘报告-2027-01-02.html` |




