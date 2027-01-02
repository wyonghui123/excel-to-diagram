# Spec：G-1 方言实现合并立项（生产 `PostgreSQLAdapter` 与测试 `_AdapterCompatConnection` 共享方言兼容模块）

> 状态：立项（草案 · 未排期）
> 日期：2027-01-02
> owner: platform-core | 目标里程碑: Phase 4 / G4 之后（建议 2027-Q2） | review_due: 2027-06-30
> 上位真源：[spec.md](./spec.md) §3.12.1 T-5 / G-1、§3.11.2 N4（`DialectStrategy` 接口）/ N7（方言翻译有界）；[spec-test-db-neutrality-and-agent-guardrails-2027-01-02.md](./spec-test-db-neutrality-and-agent-guardrails-2027-01-02.md) §4.8 H4 / §6.1 AC-11。
> 输入复盘：[retro-test-suite-pg-adaptation-2026-12-28.md](./retro-test-suite-pg-adaptation-2026-12-28.md)（G-1 / N-5）。

---

## 0. 一句话

把「SQLite → PostgreSQL 方言翻译」从**生产适配器**和**测试兼容层**两套独立实现收敛为**一个共享方言兼容模块**；测试层只保留 sqlite3 API 形状，翻译规则统一在 `DIALECT_DIFFS` 登记。

本文只做**立项**：定义问题、边界、目标、里程碑、验收与风险；**不在本次实施编码**，编码排期在 Phase 4 / G4（compat 对象清零）之后评审启动。

## 1. 背景与证据

| 侧 | 位置 | 现状 | 证据 |
|---|---|---|---|
| 生产 | `meta/core/sql_adapters.py` | `translate_sql_to_postgres()`（:70）、`translate_sqlite_ddl_to_postgres()`（:75）、`PostgreSQLAdapter`（:1537）各自维护翻译规则 | 正则/字符串改写，与测试侧函数无共享 |
| 测试 | `meta/tests/test_db_support.py` | `_translate_ddl_for_pg()`（:61）、`_translate_sqlite_fns_for_pg()`（:216）、`_translate_pragma_for_pg()`（:330）、`_AdapterCompatConnection`（:1109） | 另一套独立翻译 + 布尔/日期归一 + sqlite3 API 兼容壳 |
| 差异登记 | `meta/core/db_backends.py` | `DIALECT_DIFFS` 18 条（含 owner/测试/里程碑字段），契约测试 `test_db_backends_contract.py` / `test_dialect_compat_matrix.py` 绑定 | 每条差异只要求「有处置与测试」，**未约束翻译代码只能有一份实现** |
| 兼容对象 | `meta/core/backend_profiles/pg.py` | `TEST_COMPAT_OBJECTS` 6 个对象（`sqlite_master` 视图、`json_valid`、`round(double,int)`、`json_extract`×2、`json_valid(jsonb)`），`PG_TEST_COMPAT=0` 关闭 | 测试专用兜底，生产无对应物 |
| PG 适配期 | 2026-12-29 → 2027-01-02 | 批 125–230 回收 2454 条债务，期间反复出现「测试侧/生产侧只改一边」的方言漂移（布尔归一、`json_extract`、`PRAGMA`→`information_schema`、`INSERT OR IGNORE` 等） | [retro-test-suite-pg-adaptation-2026-12-28.md](./retro-test-suite-pg-adaptation-2026-12-28.md) G-1 / N-5 |

**失效模式**：两套实现是两份真源——
1. 测试侧翻译覆盖了某写法，测试在 PG 上通过，但生产 `PostgreSQLAdapter` 没覆盖 → 生产 PG 失败或行为偏差被测试掩盖；
2. 生产侧修了某个方言差异，测试侧仍是旧逻辑 → 测试假失败，或测试不得不加豁免头绕过；
3. 新方言差异需要改两处，漏一处即漂移。

## 2. 目标与非目标

### 2.1 目标

| 编号 | 目标 | 度量 |
|---|---|---|
| G1-A | 翻译规则单点真源：生产与测试共用同一方言兼容模块，测试层不再自带独立翻译实现 | `test_db_support.py` 不再定义 `_translate_*_for_pg`；共享模块有唯一入口；漂移守卫测试通过 |
| G1-B | `DIALECT_DIFFS` 与实现一一对应：每条差异映射到共享模块中的策略/handler，测试仍双向验证 | 契约测试断言每条 `DIALECT_DIFFS` 的 impl 可解析且落在共享模块 |
| G1-C | 测试兼容层只保留「sqlite3 API 形状」：连接/游标/execute/fetchall/commit/rollback/rowcount/row_factory 等壳；方言翻译全部下沉 | `_AdapterCompatConnection` 行数显著下降（目标 ≤ 现状 40%），壳内无 SQL 改写逻辑 |
| G1-D | 不回归：现有双后端测试结果不劣化；`PG_TEST_COMPAT=0` 依赖与 Phase 4 对齐 | 全量 PG ready 文件无新增失败；strict/changed 观察数据不倒退 |

### 2.2 非目标

- 不在本次实施任何生产/测试代码改动（只立项、登记、契约守卫）。
- 不重写 332 个存量豁免文件，不清理 `TEST_COMPAT_OBJECTS`（归 Phase 4 / G4）。
- 不引入新依赖（sqlglot/sqlfluff 归 T-7，另行评估）。
- 不改变 `DIALECT_DIFFS` 的条目语义与既有 18 条契约测试的行为断言。

## 3. 方案概要（待评审细化）

1. **抽共享模块**（名称草案 `meta/core/pg_dialect_compat.py`，或并入 `meta/core/db_backends.py` 的方言策略族，评审定）：
   - 承载：DDL/类型改写（`AUTOINCREMENT`、`INTEGER PRIMARY KEY`、`WITHOUT ROWID`、索引/FK/触发器）、SQL 函数翻译（`IFNULL`/`strftime`/`GROUP_CONCAT`/`json_*`/`round` 等）、`PRAGMA` → `information_schema` 查询改写、`sqlite_master` 兼容视图、`INSERT OR IGNORE/REPLACE`、布尔/日期参数与结果归一。
   - 只暴露纯函数/策略类，不依赖测试基础设施；生产 `PostgreSQLAdapter` 与测试兼容层都调用它。
2. **生产侧接入**：`PostgreSQLAdapter` 删除/委托现有 `translate_sql_to_postgres` / `translate_sqlite_ddl_to_postgres`，行为由既有 + 新增双后端测试守卫。
3. **测试侧收敛**：`_AdapterCompatConnection` 只保留 sqlite3 API 形状与 `row_factory` 适配；`new_compat_conn` / `make_ds` 接口不变，存量测试零改动迁移。
4. **登记与守卫**：
   - `DIALECT_DIFFS` 每条差异的 impl 指向共享模块策略；
   - 新增漂移守卫测试：禁止测试层重新定义 `_translate_*_for_pg` / 复制方言改写正则；
   - `scripts/lint_tests.py` 的 `SQLITE_ONLY_PATTERNS`（22 条）保持不变，不因本项放宽。

## 4. 里程碑（待评审排期）

| 阶段 | 内容 | 产出 / 退出条件 |
|---|---|---|
| M0 差异盘点 | 对照生产/测试两套实现的逐条差异矩阵（输入→行为→覆盖测试），冻结共享模块 API 草案；差异矩阵见 [M0 差异盘点](./spec-g1-dialect-diff-inventory-2027-01-02.md) | 差异清单 + API 草案 + 评审记录（差异矩阵已产出，API 草案与评审记录待评审） |
| M1 共享模块骨架 | 新建共享模块 + 契约测试（策略可解析、与 `DIALECT_DIFFS` 对齐），生产/测试暂不接入；模块结构/API/Profile/管线方案见 [M0 差异盘点 §7–§8](./spec-g1-dialect-diff-inventory-2027-01-02.md) | 单测通过，零行为变化 |
| M2 生产接入 | `PostgreSQLAdapter` 委托共享模块；双后端核心测试（含 `backend-pg-strict` 观察）不回归 | 生产路径行为等价 + 观察 job 无新增失败 |
| M3 测试收敛 | `_AdapterCompatConnection` 去翻译逻辑改薄壳；漂移守卫测试上线 | 测试侧 `_translate_*_for_pg` 删除，双后端测试全绿 |
| M4 清理与文档 | 旧函数/注释/文档清理；更新 `docs/testing/README.md`、`DIALECT_DIFFS` 说明、反例说明 | 文档与守卫一致；无僵尸代码 |

## 5. 验收标准（AC）

| AC | 验收方法 | 通过条件 |
|---|---|---|
| AC-G1-1 | 搜索 `meta/tests/test_db_support.py` 中 `def _translate_` | 0 处（翻译逻辑全部移入共享模块） |
| AC-G1-2 | `python scripts/test_entry.py --file meta/tests/service/sql/test_db_backends_contract.py --db sqlite` 与 `--db pg` | 均通过；`DIALECT_DIFFS` 每条 impl 解析到共享模块 |
| AC-G1-3 | 漂移守卫测试（M3 新增） | 测试层重新定义方言翻译函数/复制翻译正则即失败 |
| AC-G1-4 | 改动文件跑 `python scripts/check_test_neutral.py --file <path>` | 双后端通过；无新增 `ALLOW_SQLITE_SYNTAX` 裸头 |
| AC-G1-5 | `PG_TEST_COMPAT=0` 观察数据（Phase 4 / G4 评审输入） | 共享模块为 compat 对象清零提供单点实现，strict 观察无倒退 |

## 6. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| 生产路径改动引入回归 | 影响 PG 下真实业务 SQL | 分阶段：先 M1 骨架不改行为，再 M2 生产接入并依赖现有双后端 + 核心 PG CI；保留原函数名委托一个版本周期 |
| 测试侧行为差异（布尔/日期归一、row_factory） | 存量 PG 测试假失败 | 差异矩阵逐条对照 + 双后端全量回归；薄壳改造先迁移小批文件验证 |
| 共享模块职责膨胀 | 变成第二个「大杂烩」 | 只放方言翻译纯逻辑；API 按差异类别拆分策略类，禁止依赖测试/业务上下文 |
| 与 Phase 4 冲突 | compat 对象清理时改两套 | 排期在 Phase 4 / G4 之后或合并评审；M0 差异矩阵作为 Phase 4 输入 |

**回滚**：本项未实施前无生产影响；实施后 M2/M3 各自可单独 revert（共享模块保留或随回滚移除）。

## 7. 关联文件

- 生产适配器：`meta/core/sql_adapters.py`
- 差异注册：`meta/core/db_backends.py`（`DIALECT_DIFFS`）、`meta/core/backend_profiles/pg.py`（`TEST_COMPAT_OBJECTS`）
- 测试兼容层：`meta/tests/test_db_support.py`
- 契约测试：`meta/tests/service/sql/test_db_backends_contract.py`、`meta/tests/service/sql/test_dialect_compat_matrix.py`
- M0 差异盘点：`docs/specs/spec-tenant-pg-rls-2026-12-16/spec-g1-dialect-diff-inventory-2027-01-02.md`
- 上位 spec：`docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md`（T-5 / G-1 / N4 / N7）

## 8. 待确认

| 编号 | 问题 | 建议 |
|---|---|---|
| Q1 | 共享模块归属：新建 `meta/core/pg_dialect_compat.py` 还是并入 `meta/core/db_backends.py` 的策略族？ | 独立模块（职责单一），由 `db_backends.py` 的策略对象委托调用 |
| Q2 | 编码启动条件：是否必须等 `PG_TEST_COMPAT=0` 对象清零后再做？ | 先做 M0/M1（不改行为）；M2/M3 与 Phase 4 / G4 同评审启动 |
| Q3 | 谁维护差异矩阵？ | platform-core（owner），M0 产出后评审冻结 |
