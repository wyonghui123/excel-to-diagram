# 测试文档入口（路由页）

> 用途：**只回答「读什么、何时读」**。测试规则、执行命令、事故记录各自有唯一真源，本文不复制其内容。
> 维护约定：结构变化时改本页；实现细节只写进 `test-efficiency-spec.md`。
> 最后更新：2026-11-10（v4.6，P1-1/P1-2）

---

## 1. 分层与阅读顺序

| 层 | 内容 | 何时读 | 真源 |
|---|---|---|---|
| L0 | 11 条铁律 + 会话体检/槽位 | **每次会话开始**（自动加载） | `d:\filework\.trae\rules\IRON-RULES-CHEATSHEET.md`、`SESSION_REMINDER.md`；环境/端口见 `docs/agent/ENV_AND_PORTS.md` |
| L1 | 测试执行规范（唯一入口、实时输出、用例规范、数据规范） | 写/跑任何测试前 | `.trae/rules/test_rules.md`、`test-observability-rules.md`、`test-case-standards.md`、`test-data-rules.md` |
| L1.5 | 测试工具与夹具用法 | 写测试代码时查夹具/工具 | `meta/tests/TESTING_TOOLS_GUIDE.md`、`meta/tests/shared/`（16 个模块） |
| L2 | 测试执行效率优化规格（20+ 项决策与实测证据） | 改测试基础设施 / 排查「慢、卡、结果不可信」 | 本目录 `test-efficiency-spec.md` |
| L3 | 启动分段基线数据 | 改 `create_app()` 链路或守卫/缓存后做对比 | 本目录 `startup-baseline.json`（**工具生成，禁止手改**） |

历史索引说明：`docs/rules/TESTING_INDEX.md`（2026-06-15）只登记「6 条测试铁律的权威源」，属 L1 的补充索引，与本文不冲突。

---

## 2. 按任务路由

| 我要做什么 | 先读 | 再执行 |
|---|---|---|
| 跑全量 / 修失败 | L0 + L1；spec §0 结论摘要 | `python d:\filework\test.py --all --chunks 8`（或 `--profile nightly`）→ `--failed`（修复后只跑 `--failed`）；不分段 `--all` 已被守卫拒绝（防拖死 IDE） |
| 本地快速反馈 / 分片 | L1「唯一入口」+ spec v4.8 | `--profile smoke`（已迁移契约层）/ `--profile pr`（分段跳过 slow）/ `--shard 2/8`（按文件分片） |
| 只跑本次改动相关的测试 | L1「唯一入口」 | `python d:\filework\test.py --changed [--base HEAD]`（合并 `git diff` 与未跟踪文件；优先用 `.runtime/test_import_index.json` 的 import 关系（含一跳）选测，索引缺失/过期时自动增量重建，失败退化为文件名匹配；未映射到测试时会提示补跑 `--fast`） |
| 只跑一个文件 | L1「唯一入口」 | `python d:\filework\test.py --file meta/tests/<x>.py`（多文件 `--file` 是同进程串行，**不能作为全量证据**） |
| 已知红点 / 隔离清单 | `meta/tests/quarantine.json`（nodeid 精确清单） | 所有模式下清单内用例标 skip（计入 Total/S，不再产生 F）；复跑用 `python d:\filework\test.py --quarantine`，本轮通过的条目按提示从清单删除。**禁止按文件整包静音** |
| 新增测试文件 | L1 用例规范（顶部「必读卡」7 步）+ L1.5 夹具指南 + 骨架 `meta/tests/_templates/test_file_template.py.tpl`（头部即 DoD 四条，含三层断言示例）+ 反例 `meta/tests/_templates/examples/` | **先 grep 同类再写**（防复制粘贴）→ **造数先 `python -m meta.tests.factories --list` 或用 `db` fixture** → 复制改名后填写 → 跑增量门禁 `python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium`（pre-commit 同款，medium 也拦）→ 全量 ratchet 复核 `--fail-on high --baseline ...`；「创建→回读→字段一致」用 `shared/assertions.assert_created_roundtrip` |
| 新增/修改测试态环境开关 | 本文 §3 + `meta/tests/shared/env_flags.py` 头部注释 | 在 `FLAGS` 加一条 → `python meta/tests/shared/env_flags.py --json` 自查 |
| 新增「声明内容哈希守卫」/缓存 | `meta/core/declaration_guard.py` 头部注释 + spec §11 v4.5 | 跑 `python scripts/debug/verify/startup_breakdown.py --skip-preflight --json docs/testing/startup-baseline.json` 与基线对比 |
| 排查「测试跑不完 / Total 为 0 / 假成功退出」 | spec §3 根因模型（R1-R12） | 按根因编号定位，不要先怀疑用例代码 |
| 判断某文件为何被整文件 skip | spec §11 v2.8-v3.5（raw-SQL 守卫恢复记录） + conftest 守卫 | 看文件头是否声明 `ALLOW_RAW_SQL`；DML 优先走 `factories/_raw_sql_bridge.py` |
| 查启动慢在哪一段 | `startup-baseline.json` 的 `runs[0].sections` | `python scripts/debug/verify/startup_breakdown.py --verbose` |

---

## 3. 测试基础设施资产（新增，勿重复造）

| 资产 | 作用 | 入口 |
|---|---|---|
| `meta/core/declaration_guard.py` | 统一守卫工具包：确定性哈希、版本+内容双因子、存在性前提、失败降级、全量成功后才落守卫、`GUARD_FORCE=1` 逃生 | `python -m meta.core.declaration_guard --db <db> --status` |
| `meta/tests/shared/env_flags.py` | 测试态环境开关注册表（**单一声明源**），conftest 只调用 `apply_early_flags()` / `apply_test_flags()` | `python meta/tests/shared/env_flags.py --json` |
| `scripts/lint_tests.py` | 30 项可执行 lint（syntax-error / duplicate-file / duplicate-test-def / inline-sql / sleep / class-not-test / weak-status-assert / skip-without-reason / assert-return-only / data-volume-fixture / template-header-literal / quarantine-entry-incomplete / quarantine-expired / missing-marker / no-assert / direct-create-app / hardcoded-version-id / inline-ddl / status-only-assert / no-error-path / local-db-builder / duplicate-fixture-def / raw-insert-in-test / fixed-literal-code / testcase-class / sys-path-hack / setup-swallow-except / raises-broad / real-db-dependency / status-any）；支持 `--baseline` ratchet（存量按 `code\|file` 计数冻结，只降不升）、`--write-baseline`、`--changed [BASE]` 增量模式与 `--strict`；`duplicate-test-def` 为 **low 提示**（同名 test 常绑定各自模块级常量，见 spec v5.33，禁止自动合并）；`no-error-path` 仅 `--strict` 下 info；`local-db-builder` 为 info、其余 DATA-PREP（duplicate-fixture-def / raw-insert-in-test / fixed-literal-code）为 low（提示级，不阻断 `--fail-on medium`）；`testcase-class` 为 medium（TestCase 子类无法按参数注入 fixture，新用例用模块级 `test_*`，确需时文件头 `ALLOW_TESTCASE` + 理由），`sys-path-hack` 为 low（模块级改写 `sys.path`），`setup-swallow-except` 为 medium（setup 类 helper / fixture 准备段的 except 静默吞掉，确需容错用 `ALLOW_SWALLOW_EXCEPT` + 理由），`raises-broad` 为 medium（`pytest.raises(Exception)` 未收窄，TypeError/AttributeError 会被当作预期错误，确需兜底用 `ALLOW_BROAD_RAISES` + 理由），`real-db-dependency` 为 medium（测试直连开发库 `architecture.db`，改用 `db` fixture / `tmp_path` 快照，只读场景用 `ALLOW_REAL_DB` + 理由） | 全量 `python scripts/lint_tests.py --fail-on high --baseline meta/tests/lint_baseline.json`；增量 `python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium` |
| `meta/tests/_templates/test_file_template.py.tpl` | 新用例骨架（`.tpl` 不被 pytest / lint 收集）：DoD 四条 + 真断言示例（创建→回读→列表副作用） | 复制为 `meta/tests/<layer>/test_<行为>.py` 后填写 |
| `meta/tests/_templates/examples/*.py.tpl` | 4 个断言/跳过反例（`bad_status_only` / `bad_skip_without_reason` / `bad_return_as_assert`）与正例 `good_assert_contract`，每个头注写明命中的 lint code 与改法 | 写用例前对照，`.tpl` 不被收集 |
| `meta/tests/shared/assertions.py::assert_created_roundtrip` | 创建→断言 201→回读详情→断言字段一致；只断言创建响应发现不了「写库丢字段 / 单位换算 / 默认值覆盖」 | `from meta.tests.shared.assertions import assert_created_roundtrip` |
| `meta/tests/conftest.py::db` fixture | 每用例一份「全量 YAML + 全量迁移」真实 schema 库：`platform_migrated_seed`（内容哈希缓存，冷建 ~110s）经 SQLite backup 拷到 `tmp_path`（setup ≈1s）；`db.conn` 直接查/写，`db.ds` 惰性 DataSource | 用例签名写 `def test_x(db):`；禁在文件内自写 `_make_db()` 玩具 schema（lint `local-db-builder`） |
| `meta/tests/factories/`（14 个工厂） | 造数唯一入口：`build()` 只构造、`create()` 走真实 API（失败会静默 `id=-1`，必须断言）、`cleanup()` 逆序清理；注册表可枚举 | `python -m meta.tests.factories --list` → `from meta.tests.factories import ProductFactory` |
| `meta/tests/quarantine.json` | 已知失败隔离清单：**每条必须有 `owner` + `expires_at`**；过期由 lint 判 high 阻断，收集期打印 `[QUARANTINE-EXPIRED]` | `python d:\filework\test.py --quarantine`（复跑通过的条目立即删除） |
| `scripts/dirty_baseline.py` | 主工作树多会话「在途改动归属基线」：`save` 记录本会话 dirty 文件，`check --staged` 在 pre-commit 阶段提示 staged 是否混入基线内文件（advisory，不阻断） | `python scripts/dirty_baseline.py save` / `status` |
| `scripts/sync_all_generated.py` | 生成物一键同步（AIE-04，2026-12-27）：按序调用 sync_schema / sync_state_catalog / gen_tenant_tables / gen_uid_type_codes / capability / rule_* 等 18 个生成器，把「改完 meta/schemas/*.yaml 忘记重生成」导致的 N 个漂移钩子连环失败收敛为一条命令；失败即停，幂等可重跑；`--migration-objects <id,...>` 追加 migration_registry 注册 | `python scripts/sync_all_generated.py [--dry-run]` |
| `meta/tools/consistency_gate.py` | 一致性门禁单进程编排（AIE-03，2026-12-27）：把原 25 个漂移/守卫 pre-commit 钩子合并为单进程 step（直接 import 既有工具 `main()`，不复制判定逻辑；warmup `register_from_directory` 共享对象缓存）；`--changed-only` 按 staged 文件匹配各 step 的 files 正则（staged 为空回退全量），FAIL 不中断、末尾汇总 exit 1 | `python -m meta.tools.consistency_gate --changed-only\|--all\|--list [--json]` |
| `scripts/compare_gate_parity.py` | consistency_gate 与旧 pre-commit 钩子对照脚本（AIE-03）：配置对照（entry/参数/files/always_run 逐项）+ 输出对照（旧 CLI 逐 step vs `gate --all`），`--skip-cli` 只做秒级配置对照 | `python scripts/compare_gate_parity.py [--skip-cli] [--json-out <path>]` |
| `meta/tools/layer_acceptance.py` | 分层交付（L0-L5）验收命令集/检查清单统一入口（AI-L2，spec-layered-config-delivery §7）；命令统一走 `test.py`、schema/migration 门禁、`rule_model_audit --strict`、前端 lint | `python -m meta.tools.layer_acceptance --list`（`--layer L0 [--json|--run]`） |
| `scripts/debug/verify/startup_breakdown.py` | `create_app()` 分段计时探针，输出 first/warm 两轮基线 | `python scripts/debug/verify/startup_breakdown.py --skip-preflight --json docs/testing/startup-baseline.json` |

约束提醒：
- 统一测试入口**真源** = `scripts/test_entry.py`（已入库）；仓外 `d:\filework\test.py` 仅是 runpy 兼容包装，改逻辑请改真源。
- `scripts/debug/` 整目录被 `.gitignore` 忽略，新增脚本需 `git add -f` 才入库（当前 `verify/startup_breakdown.py` 已强制入库）。
- 新增测试态开关**只改** `env_flags.py`，不要在测试文件里散落 `os.environ[...] = ...`；需要反例的用例自行保存-修改-恢复。
- 守卫命中前提必须是「哈希一致 **且** 期望对象存在」；只比哈希会在库被删表后永久跳过（见 spec v4.0 §③）。

---

## 4. 文件清单

| 文件 | 类型 | 说明 |
|---|---|---|
| `README.md` | 手写 | 本路由页 |
| `test-efficiency-spec.md` | 手写 | 实现规格 + §11 变更记录（唯一决策日志，只追加不改写） |
| `startup-baseline.json` | 工具生成 | `startup_breakdown.py` 输出；改链路后重新生成并 review diff |

---

## 5. AIE 迭代 SOP（移植 / 批量提交，AIE-07，2026-12-27）

> 依据 `docs/specs/spec-agent-iteration-efficiency-2026-12-27.md` §3 AIE-07；目标是消除
> 「逐提交等 34 个钩子跑完 + 逐个修生成物再重跑」的循环。

1. 特性移植（ cherry-pick 多提交）：
   - `git cherry-pick -x --no-verify <range>`；冲突多时用 `git cherry-pick -n <commit>` 逐个解冲突，
     攒批后再一次性提交；**禁止**在移植任务里逐提交等 pre-commit 钩子跑完再修生成物。
   - 每个特性收尾先跑一次生成物同步：`python scripts/sync_all_generated.py`
     （`--dry-run` 可预演；失败即停、幂等可重跑；新增对象可加 `--migration-objects <id,...>`）。
   - 相关测试：`TEST_PHASE_TIMING=1 python d:/filework/test.py --file <rel>`（Shell timeout ≥600s）；
     新增测试文件必须登记 `meta/core/backend_test_registry.py::TEST_READY_FILES['pg']` →
     `python scripts/gen_backend_manifests.py --write` → `--check`；`SQLITE_ONLY_TESTS` 已冻结为空
     （清零，2027-01-02），不得新增；写完用 `python scripts/check_test_neutral.py --file <X>` 双跑。
   - 测试/同步通过后用 `git commit --no-verify` 做一次特性提交；合并前统一跑一次全量门禁：
     `python -m pre_commit run --all-files`（本机若无 `pre-commit` 命令，用 `python -m pre_commit`）+ CI。
2. 任何新增/修改 `meta/schemas/*.yaml` 的提交：先 `python scripts/sync_all_generated.py`，
   再把生成物与 YAML 一起 `git add` 提交。
3. 排查/验证顺序：秒级静态校验（`python -m meta.tools.sync_schema --check --against snapshot --tracked-only` /
   `python -m meta.tools.consistency_gate --changed-only`）→ 单文件小测试 → 全量。
4. 提交钩子现状（AIE-03/05）：pre-commit 仅保留 1 个聚合门禁 `consistency-gate`
   （`python -m meta.tools.consistency_gate --changed-only`，等价原 25 个漂移/守卫钩子）+ 轻量独立钩子
   （scan-ai-content / ruff-* / migration-policy-gate / test-asset-lint-changed）；
   tenant 两个 pytest 钩子与 scan-ai-content-strict / scan-rules-emoji 在 `pre-push`。
   `--changed-only` 只跑与 staged 文件匹配的 step，`--all` 强制全量；改动门禁自身时用
   `python scripts/compare_gate_parity.py --skip-cli` 核对与旧口径配置一致。