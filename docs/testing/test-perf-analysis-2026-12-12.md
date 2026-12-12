# 测试套件性能与简化分析（2026-12-12）

> 数据来源：`meta/tests/duration_baseline.json`（1258 文件 / 6408s，串行口径）、
> `scripts/test_entry.py`、`meta/tests/slow_lane.py`、`meta/tests/conftest.py`，
> 以及全树正则扫描（DDL / fixture / skip / 替身）。
> 基线更新方式见 `docs/testing/README.md`；本文只记录**当前缺口与已否决的方案**。

## 1. 结论

1. 耗时极度集中：54 个文件（4.3%）占 2773s（43.3%），150 个文件（12%）占 64%。
   优化只值得对这 150 个文件做，全库铺开无意义。
2. 车道机制已到位，**不要重造**：`--fast`（`-m 'not slow'`）/`--slow`、slow 阈值 20s、
   慢车道用例级 `--dist=load`、worker 独立 `worker_<id>.db`（`base_test.db` 快照 + backup）、
   perf 目录独立串行入口、quarantine，均已存在并有历史决策记录（`slow_lane.py` 注释）。
3. 真正的结构性浪费在**文件内重复建库**：2786 处 `CREATE TABLE` 散在 507 个文件，
   63 个 fixture 是函数级建 schema（每用例重建），而 worker 层的“快照克隆”能力没有被它们利用。
4. **简化空间大于性能空间**：217/322 个子包只有 1–2 个文件；171 个 `class _Fake*` 散在 115 个文件；
   `_make_db` 有 63 份各自实现。这些是可删代码量，性能只是副产品。

## 2. 量化现状

| 维度 | 数据 |
|---|---|
| 总耗时 | 1258 文件 / 6408s；`service/` 886 文件 / 3580s（56%） |
| 集中度 | ≥60s：13 文件 / 1490s（23%）；≥20s：54 / 2773s（43%）；≥10s：150 / 4103s（64%）；≥5s：405 / 5873s（92%） |
| 分桶 | <1s 668；1–3s 163；3–10s 277；≥10s 150 |
| DDL 重复 | `CREATE TABLE` 2786 处 / 507 文件；单文件 ≥8 处者 114 个（合计 1504 处） |
| fixture 作用域 | 无 scope 1039 / 544 文件；module 200；session 48 |
| 建库 fixture | 83 个：函数级 **63**、module 14、session 0 |
| 替身重复 | `class _Fake*` 171 / 115 文件；`_make_db` 63 份、`_make_ds` 18 份、`_build_db` 14 份 |
| 子包碎片 | 322 子包：单文件 158、双文件 59、≥5 文件 50；最大 `sales` 27 |
| 代码量 | 326417 行，均值 357，最大 3271（`service/excel/test_excel_format.py`） |
| 静默跳过 | `pytest.skip(` 586 / 122 文件；`pytest.mark.skip` 29 |
| 人为等待 | `time.sleep(` 21 / 17 文件 |

## 3. 优化项（含已否决方案）

### P0-A 慢车道阈值：**已否决“降到 10s”**

`slow_lane.py` 的 P0-4 决策记录：阈值 5s + Top150 曾把 slow 车道撑到 13165 条用例、
墙钟 88 分钟仍未跑完尾部 12 个，因此收紧到 20s 并取消 Top-N。
按当前画像，10s 阈值会命中 150 文件 / 4103s（64% 时间），slow 车道将接近 2/3 全量，
大概率重蹈 5s 的覆辙。**结论：阈值维持 20s。**

可替代方案（择一实测后再定）：

- 提高 slow 车道 worker 数（`_slow_workers()`），让慢文件在用例级分发下更充分并行；
- 引入显式第三档 `--mid`（10–20s，96 文件 / 1330s），只在改动域命中时触发，不进默认 `--fast`；
- 用“fast 车道目标墙钟”反推阈值，而不是用文件数反推。

### P1 文件内 DDL/seed 收敛到模板库（最大收益 + 最大简化）

- 现状：507 个文件各写各的 DDL（`serial` 25 张、`permission` 24 张、`supplier` 23 张…），
  63 个函数级建库 fixture 每用例重建；worker 层已有 `base_test.db` 快照 + backup，
  说明“克隆比 DDL 快”在项目内已被验证，只是未推广到文件层。
- 手段：不动 507 个文件的写法，只在 `meta/tests/factories/` 内把“建表 + seed”改成
  按 schema 指纹缓存的模板库，测试从模板 `backup` 克隆。天然集中点：
  `_hcm_helpers.py`（34 处 DDL）、`_vendor_invoice_helpers.py`（24 处）。
- 预估：DDL+seed 通常占此类单测 30–50%，保守折算 **15–25min / 全量**。
- 风险：模板复用带来用例间状态泄漏，必须配写事务回滚或克隆隔离断言（可复用 `tenant_guard`）。

### P1 五个“非基准”极慢文件逐个画像

13 个 ≥60s 文件中 4 个是 performance（655s，已独立串行入口，不进日常回归）；
其余 `state_field_policy_all` 102s、`health_apps_visibility` 77s、`f1_party_view_facets` 73s、
`ref_graph` 66s、`app_table_name_collision_probe` 57s 属“大参数化 / 全表探测”。
先用 `--durations=0` 取用例级画像，区分“用例太多（拆文件）”与“单用例建库太重（模板库）”。

### P2 子包碎片合并

217/322 子包 ≤2 文件，每文件独立 import 域服务/registry/schema，收集开销被放大。
合并需改 nodeid → **必须同步 `quarantine.json` 与 `duration_baseline.json`**
（迁移期间已踩坑：quarantine 漏同步使 21 个用例重新变红）。成本高，置后。

### P2 替身与 skip 收敛

- 171 个 `class _Fake*` / 115 文件 → 收敛到 `factories/` 与已有 `*_test_doubles.py`。
- 586 处 `pytest.skip(` 混装“环境不满足”与“未实现” → 用 `requires_db` / `not_implemented`
  marker 区分，使 skip 成为可审计指标；当前 skipped 用例的真实耗时从未被测量。
- 21 处 `time.sleep(` 逐个确认后删除或改事件等待（需逐个看上下文，风险中等）。

### 附注：`pytest.ini` 的 `--dist=loadfile` 依赖 `-n`

`pytest.ini` 只声明 `--dist=loadfile`，没有 `-n`；裸跑 `pytest` 会静默退化为串行。
日常并发由 `test_entry.py` 注入。建议在该行注释标明这一依赖，避免误读为“已开启并行”。

## 4. 落地顺序

1. 文档定稿（本文件）。
2. 对 5 个非基准慢文件跑用例级画像，产出证据后决定“拆文件 / 模板库”。
3. `factories/` 模板库原型，先在 `state_field_policy_all` 上验证，再推广。
4. 车道侧（worker 数 / `--mid` 档）用实测墙钟决定，不与 1–3 混做。

## 5. ② 画像结论（2026-12-12 实测，隔离 worktree `perf-wt` @ `29b69f3e`）

口径：5 文件**串行、单进程、安静机器**一次进程跑完（`test.py --file ... --durations=0`），
墙钟 136.36s（90 用例：65 passed / 4 failed / 21 skipped）。逐文件实测取自本轮
`test_temp/test_durations.json`。

| 文件 | 基线 | 实测 | 差异 |
|---|---|---|---|
| `service/state/test_state_field_policy_all.py` | 102s | **7.17s** | −93% |
| `service/health/test_health_apps_visibility_20260925.py` | 77.4s | **109.35s**（冷）/ **8.47s**（热） | 见结论 3 |
| `service/f1/test_f1_party_view_facets.py` | 73s | **2.40s** | −97% |
| `service/ref/test_ref_graph.py` | 66s | **4.14s** | −94% |
| `service/app/test_app_table_name_collision_probe.py` | 57s | **11.08s** | −81% |

**结论**

1. **4/5 的基线已严重陈旧（高估 5–30 倍）**，这批文件当前不该继续待在 slow 车道。
   用例数本就少（34 / 32 / 5 / 5），耗时集中于 2–3 个全仓扫描用例
   （2.63s / 2.27s / 1.95s）和一次模块级 `create_app`（11.00s setup）；
   其余 230 项均 <5ms。**拆文件无意义**——拆开仍是同几个用例。
2. **DDL 近乎为零**：5 文件仅 2 处 `CREATE TABLE`，且都在 f1 的源码片段断言里，
   不是建库。因此第 4 节第 3 步「`factories/` 模板库原型先在 `state_field_policy_all`
   验证」**没有可测收益**：该文件 0 fixture、0 建库，模板库的收益前提
   （函数级建库 fixture）在这批文件上不成立。
3. `health` 的 77s 基线是**冷启动一次性成本**，不是用例成本：首轮该 worktree 没有
   `test_temp/base_test.db`，session 级 seed 现场建库 + `create_app` 全量迁移耗 109.35s；
   同 worktree 第二轮直接复用 `base_test.db`（13.8MB），6 个用例 **8.47s 全通过**。
4. 同一次冷启动还暴露一个**独立缺陷**（与性能无关，但会让「新 worktree / CI 首跑」
   又慢又红）：首轮 4 条用例 FAILED，日志为
   `Migration v166/v257/v287/v288 raised: error in view v_supplier_uninvoiced_open_line: no such table: main.v_supplier_uninvoiced_line`、
   `Migration v440 raised: table contract_types has no column named allow_release`，
   最终 `create_app() failed: no such table: menu_permissions` 与 `assert 500 == 200`。
   第二轮同一 worktree 全绿 ⇒ 冷 seed 首次构建不完整。

**对第 4 节落地顺序的修正**

- ② 已完成（本节数据）；evidence 日志 `test_temp/perf_probe.log`、`test_temp/perf_probe_health2.log`。
- ③ **取消**：模板库前提不成立。若要保留「模板库」方向，选点应回到
  「63 个函数级建库 fixture / 507 文件 2786 处 DDL」重新抽样，不再沿用这 5 个文件。
- ③′（新，优先）：修冷 seed 缺陷（结论 4）。**已完成，见 §5.1**——
  真正的致红原因是隔离实例的库路径解析，不是 seed 内容。
- ③″（新）：`duration_baseline.json` 里这 5 条等全量重跑后由脚本重新生成，不手改；
  在基线刷新前，它们仍会被 slow 车道收走（`_SLOW_DEMOTION_MIN_SECONDS` 防抖逻辑决定）。
- ④ 车道侧不变。

**测量口径限制**：以上是串行单进程、安静机器、热缓存数字。全量 4 worker 的争用会抬高
单文件耗时，但 15–30 倍差距无法用争用解释——主要成分是基线陈旧与冷启动一次性成本。

## 5.1 ③′ 冷 seed 缺陷定位与修复（2026-12-12，commit `58eb1081`）

**结论 4 的诊断需要修正**：4 条红不是「seed 建得不完整」导致的，而是**库路径解析缺陷**。

- 根因：`create_app(db_path=...)` 只把 `db_path` 用于部分初始化，而
  `init_auth_system()` / `run_migration()` / `init_menu_permissions()` 走
  `get_meta_db_path()` **独立**解析 env。健康用例故意 `pop('SQLITE_DB_PATH')` 后传
  `db_path`，于是三者落到仓库 `meta/architecture.db`（干净检出不存在）→ `sqlite3.connect`
  凭空建空库 → `no such table: menu_permissions` → `/health` 500（3 条）
  + 快照用例 1 条。
- 「第二轮 8.47s 全绿」是**假绿**：首轮的坏路径在仓库内留下了 480KB 假
  `architecture.db`，第二轮的 `base_test.db` 由它快照而来（因此碰巧有 menu 表）。
  即干净检出首跑会把后续轮次的前提改掉，比单纯的慢更危险。
- 修复（`58eb1081`）：`server.py` 的 `db_path` 解析收敛到 `get_meta_db_path()` 单一入口，
  `init_menu_permissions` / `init_auth_system` / `run_migration` 一律使用已解析的
  `db_path`；`init_auth.py` / `migrate_system_admin.py` 的 `get_db` 等接受可选 `db_path`。
- 顺带堵两处污染：`conftest._ensure_audit_union_view` 曾在 0 表空壳库上建
  `v_audit_all`（依赖缺失表的坏视图，后续任何 DDL 都会报 `no such table: main.audit_logs`），
  现先确认 `audit_logs` 存在；`test_entry._prepare_shared_db` 曾把 0 表空壳当快照源，
  现用 `_is_usable_source()` 拒绝。

**验证**（隔离 worktree，先清空 `base_test.db` / `platform_seed_*.db` / `architecture.db`）：

| 轮次 | 结果 |
|---|---|
| 冷跑 `test_health_apps_visibility_20260925.py` | **6 passed / 130.33s**（修复前 4 failed / 139.39s）；其中 ~118s 是 seed 首次构建 |
| 热跑同文件 | 6 passed / 16s |
| startup + auth 回归（4 文件） | 63 passed |
| 主树同组（有真实开发库） | 53 passed / 19.41s |

**残余收口（第 2 轮）**：迁移抛错 8 → 4，其中第 1、2 项已修。

1. **已修（两阶段建库）**：`SchemaMigrator.migrate` / `sync_schema_from_meta` 增加
   `include_views`（默认 True，兼容旧调用），`conftest.platform_migrated_seed` 改为
   「`sync(仅表)` → `run_all_migrations` → `sync(全量)`」。同时把 `schema_generator.py`、
   `migration_runner.py` 纳入 seed 缓存哈希——否则旧缓存会长期掩盖修复效果。
   结果：`v160` / `v166` / `v287` / `v288` 由 FAILED 变 SUCCESS，依赖视图
   （`v_supplier_uninvoiced_line` 等）在迁移后由第二阶段补齐。
2. **已修（v440 列名）**：改为 YAML 现行列名 `is_allow_release` / `is_signature_required` /
   `is_auto_renew` / `is_obligation_enabled`，seed 中 7 条合同类型 + 17 个枚举类型齐备。
   代价：已执行过 v440 的库（主树 `meta/architecture.db`）每次启动记一条 checksum
   不一致告警，不重跑、不阻断（`migration_runner` 对不一致只 WARN + continue）。
3. **已修（第 3 轮收口，4 条全部转 SUCCESS）**：
   - `v257__align_types_and_checks`：冻结映射 `meta/migrations/data/v257_type_alignments.json`
     的 `control_parameter_defs.domain` 由 6 值补齐为 YAML 现行 9 值（增 `billing` /
     `document` / `hcm`）。另用主树库对映射全部 32 处 CHECK 做了存量值越界扫描：除
     `control_parameter_defs.domain` 外，其余越界值（`type_definitions.document_category`
     的 `prepayment`、`calendar_days.day_type` 的 `statutory_holiday` 等）均来自 v257 之后
     的迁移（v294 / v491），冷构建到 v257 时尚未写入，不影响。JSON 不参与 checksum，
     无漂移告警。
   - `v267__check_relax_receipts_work_orders`：列上没有任何 CHECK 时改为 `[SKIP]`
     （`_apply` 与 `verify` 用同一判据）。冷构建中 `receipts` 先是无 CHECK 的物理表，
     「放宽」本就无对象可放宽，不应 `RuntimeError`。
   - `v304__delivery_status_check_inline`：`__new` 表改名由 `str.replace` 改为正则
     （兼容 `CREATE TABLE "deliveries"` 带引号写法），改写失败显式报错，不再因为
     原名重建而报 `table "deliveries" already exists`。
   - `v325__supplier_sourcing`：3 条 `control_parameter_defs` 种子的 `value_type`
     由 YAML 不存在的 `text` 改为 `string`，CHECK 不再拒绝。
   代价：v267 / v304 / v325 改了 `.py`，主树开发库各多 1 条 checksum 不一致告警
   （连同 v440 共 4 条）；`migration_runner` 对不一致只 WARN + continue，不重跑、不阻断。
4. `meta/core/app_builder.py` 的 `_run_auth_init` 仍未传 `self._db_path`（同源缺陷）。
   该文件有其他会话的未提交改动，等其落库后再同步两行。

**第 2 轮验证**（隔离 worktree `perf-wt3` @ HEAD，删空 `test_temp/platform_seed_*.db`）：

| 轮次 | 结果 |
|---|---|
| 冷跑 health（含两阶段 + v440 修复） | **6 passed / 156.73s**，迁移 FAILED 8 → 4 |
| 热跑同文件（seed 命中） | 6 passed / 35.23s（该 worktree 无真实开发库，冷启动开销偏大） |
| startup + auth 回归（4 文件） | 72 passed / 49.05s |

**第 3 轮验证**（隔离 worktree `.wt-v257`，删空 `test_temp/platform_seed_*.db`）：

| 轮次 | 结果 |
|---|---|
| 冷跑 health | **6 passed**；seed 库 `schema_migrations` **513 条全部 SUCCESS**（FAILED 4 → 0），v267/v304/v325 `error_message` 为空，`control_parameter_defs.domain` CHECK 已是 9 值 |
| 热跑同文件（seed 命中） | 6 passed / 16.65s |
| startup + auth 回归（`startup_checks` / `app_startup_contracts` / `auth_permission` / `auth_middleware`） | 50 passed / 63.75s |
| auth 服务层补跑（`auth/test_auth_services` + `auth_helpers_eng`） | 36 passed / 2.47s |

## 6 执行清单（2026-12-12 细化）

> 顺序：T1 → T2 → T3。T1 低成本且立即验证基线修正；T2 解决冷启动单次最大成本；
> T3 依赖抽样证据再决定是否推广。每项独立提交，互不混做。

### T1 刷新陈旧耗时基线（把 4 个误判文件移出 slow）

- **现状**：`meta/tests/duration_baseline.json` 无生成脚本（`duration_profile.py` 只读取），
  上一版由临时脚本 + 全量并集产生；`state_field_policy_all` 102s / `f1_party_view_facets` 73s /
  `ref_graph` 66s / `app_table_name_collision_probe` 57s 实测为 7.17 / 2.40 / 4.14 / 11.08s，
  仍被 20s 阈值收进 slow 车道。`health` 的 77.4s 是冷启动一次性成本，同样不该按文件耗时判慢。
- **做法**
  1. 新增 `scripts/update_duration_baseline.py`：输入 `test_temp/test_durations.json` +
     现有 baseline，按实测覆盖同名键、未覆盖键保留旧值（并集）、沿用
     `duration_profile.EXCLUDED_PREFIX` 排除口径，写回 `files` 字段并打印
     `新增/更新/保留/减少` 摘要；`generated_at` / `source` 由脚本写入。
  2. 用 `test.py --file` 串行实测上述 5 个文件（生成运行时画像）。
  3. 跑脚本更新基线，确认 4 个文件落到 20s 以下，`health` 用热跑值入档。
- **验收**：基线 diff 只含预期条目；4 文件不再命中 slow（`slow_lane` 判定）；
  改动文件 `test.py --file` 复跑全绿。
- **风险**：未实测的旧条目仍可能陈旧（接受，逐批覆盖）；脚本必须幂等，重跑不产生噪声 diff。
- **实测结论（2026-12-12）**：隔离 worktree `.wt-t1` 热跑 5 文件 69 passed / 51.9s，
  基线更新 5 条（`state_field_policy_all` 102.34→11.4、`f1_party_view_facets` 72.83→3.91、
  `ref_graph` 65.95→6.6、`app_table_name_collision_probe` 57.43→16.76、
  `health` 77.39→12.17），`slow_lane` 判定这 5 个文件全部 `slow=False`；
  脚本重复执行输出「无变化」且不改 `generated_at`（幂等）。冷跑时这些秒数会被
  首个建库用例的 setup 吸收（本次 probe 冷 setup 197.76s，主树 185.46s），
  正是 T2 要消除的重复成本。

### T2 冷 seed 缓存分发（`PLATFORM_SEED_CACHE_DIR`）

- **现状**：`conftest._platform_seed_path()` 只在 `<repo>/test_temp/platform_seed_<hash16>.db`
  本地构建，冷构建 ~150–170s；每个新 worktree / CI 首跑都要重建一次。
- **做法**
  1. `_platform_seed_path()` 增加外部缓存：本地缺失时若
     `PLATFORM_SEED_CACHE_DIR/platform_seed_<hash16>.db` 存在且 `PRAGMA quick_check`
     通过 → 复制到本地使用；本地构建完成后以「临时文件 + 原子 rename」回写缓存。
  2. 哈希构成不变（`schemas/*.yaml` + `migrations/*.py` +
     `schema_generator.py` + `migration_runner.py`），保证代码变更必然换 key。
  3. 日志打印 `[SEED-CACHE] hit / miss / publish`，便于 CI 观测命中率。
     fixture setup 期间 pytest 的 fd capture 会吞掉普通 print（只在用例失败时可见），
     故日志先 `capturemanager.suspend_global_capture()` 再打印、随后恢复。
  4. 本地已有种子库而共享缓存缺该 key 时顺手回填（`publish`），
     热 worktree 也能为后续 worktree / CI 播种，不必等下一次冷跑。
- **验收**：worktree A 冷跑 → `miss` + `publish`；worktree B 冷跑 → `hit` 且构建阶段显著缩短；
  两处 health 6 passed；seed 库 `schema_migrations` 513 条 SUCCESS 一致。
- **风险**：缓存目录不可写 → 静默降级为本地构建；每份缓存约 14MB+，需定期清理旧 key。
- **实测结论（2026-12-12）**：对照组均为 `meta/tests/service/health/test_health_apps_visibility_20260925.py`，
  `PLATFORM_SEED_CACHE_DIR=%TEMP%\platform_seed_cache`：
  1. 冷跑 + 空缓存目录（worktree `.wt-t2`，缓存目录不存在）：`235.30s`，首个建库用例 setup
     `234.28s`，日志 `[SEED-CACHE] miss` → 构建后 `[SEED-CACHE] publish`（目录自动创建）；
     6 passed。另一 worktree `.wt-t1` 冷跑 `183.99s` 同口径（冷构建耗时随机器负载波动）。
  2. 同文件 + 已填充缓存、本地种子库删除：`13.54s`（setup `12.89s`），日志 `[SEED-CACHE] hit`；
     相对冷跑省 ~220s，用例 6 passed 与冷跑一致。
  3. 缓存库校验：`PRAGMA quick_check = ok`；`schema_migrations` 513 条全部 `SUCCESS`；
     477 表 / 32 视图，与本地构建产物一致。
  4. 降级：把 `PLATFORM_SEED_CACHE_DIR` 指向普通文件 → `[SEED-CACHE] publish skipped (WinError 183)`，
     用例仍 6 passed（仅少一次缓存回写）。
  5. 哈希构成未改（`meta/schemas` + `meta/migrations` + `schema_generator.py` + `migration_runner.py`），
     改这些文件必然换 key，不会误用旧种子库。

### T3 模板库抽样（依赖 T1/T2 完成）

- **选点**：`meta/tests/factories/_hcm_helpers.py`（34 处 DDL）、
  `_vendor_invoice_helpers.py`（24 处 DDL），各取 1 个代表测试文件，先量测
  「DDL + seed」在用例墙钟中的占比，再决定是否做模板库（前 5 个慢文件已证明不适用）。
- **做法**：factories 内提供按 schema 指纹缓存的模板库（首次建库 → `backup` 快照 →
  后续克隆），测试侧写法不变；配写事务回滚或克隆隔离断言防状态泄漏。
- **验收**：抽样文件耗时下降且全绿；无跨用例状态泄漏；模板 key 覆盖表/列/索引变化。
- **风险**：状态泄漏、指纹遗漏；若占比低于预期则取消（记录证据）。
- **实测结论（2026-12-12，结论：不做通用模板库）**：取样用 cProfile 临时插件
  （`PYTHONPATH=%TEMP%` + `PYTEST_ADDOPTS=-p ddl_prof`，profile 落 `%TEMP%`，不落仓）
  在隔离 worktree `.wt-t2` 跑，两次取样都在同一条命令口径下完成：
  1. `service/org/test_org_hierarchy_closure.py`（hcm 助手 34 处 DDL）：
     4 passed / 1.71s（profile 口径 1.28s），`_hcm_helpers` 全部函数累计 **~0.015s**
     （`seed` 7 次 1ms、`backup` 4 次 <1ms）。DDL+seed 占比 **<2%**，
     模板库对它没有意义 → **取消**。
  2. `service/vendor/test_vendor_invoice_adjustment.py`（vendor 助手 24 处 DDL）：
     30 passed / 20.2s（profile 口径 19.5s，基线热跑 12.4s）。`_vendor_invoice_helpers`
     **已经有模板库**：`_build_template()` 建一次 1.14s、`make_env()` 克隆 29 次（`backup` 0.51s）。
     残余可省项是 `seed_type_definitions()` 被调用 **26 次 / 累计 3.73s**（≈19% 墙钟）：
     它每次都 `DELETE` 再重插 5 个序列 + 6 条类型字典，属「静态字典重复播种」，
     模板里建一次即可（保留 `reversal_type_id` 参数化的少数用例单独重播种）。
  3. 判定：通用模板库框架 **不推广**（hcm 无收益、vendor 已有实现）；
     vendor 的静态字典重复播种是唯一有具体收益的点（估 ~2–3s/文件），
     涉及 26 处调用语义，另立任务处理，不并入本次收尾 → 已由 T4 落地。

### T4 vendor 静态字典播种批处理（T3 遗留项）

- **手段**：`seed_type_definitions()` 原在 autocommit 连接上逐条 `execute`
  （12 条语句各自 fsync）。改为 `begin_transaction()` 包住整段、复用末尾既有
  `ds.commit()` 一次落盘；`in_transaction` 为真（已有外层事务）时不重复 `begin`，
  异常先 `rollback` 再重抛。语句与顺序不变，仅抽出 `_seed_type_definition_rows()`。
  与 `SQLDataSource.batch_insert` 同口径（同一连接语义，非新机制）。
- **不做**：不把字典搬进 `_build_template()`（会让所有 `make_env` 消费者凭空多
  10 行 `type_definitions`，影响断言行数/查询口径）；不做幂等跳过
  （`test_vendor_invoice_reversal_platform.py:154` 用 `reversal_type_id=None`，依赖每次重插）。
- **实测 A/B（串行单进程 `-n 0`，同机同一时段，`test_vendor_invoice_adjustment.py`
  30 用例，26 次调用）**：

  | 版本 | 第 1 次 | 第 2 次 | 中位 |
  |---|---|---|---|
  | 旧（autocommit 逐语句） | 13.26s | 10.69s | 11.98s |
  | 新（整段单事务） | 9.05s | 9.79s | 9.42s |

  中位 −2.56s / **−21%**，与 profile 口径折算的播种成本（3.73s ÷ 约 1.5 倍放大 ≈ 2.5s）
  吻合；两次重复跑的单次波动 ±20%，故用中位对照。
- **回归面**：8 个 `seed_type_definitions` 调用方文件一次跑完 **170 passed**
  （并行口径 38.18s）；逐文件实测 match 4.83 / posting_policy 4.13 /
  reversal_platform 2.10 / match_all 3.76 / freight_p2e 4.00 / charge_all 5.43 /
  adjustment 6.09 / uninvoiced_ledger 5.56（parallel 口径，不与串行基线直接比较）。
- **风险**：若调用方在 `seed_type_definitions` 之前已开事务且随后依赖中途可见性，
  会被并入外层事务；当前 8 个调用方均为「建库→播种→用例」顺序，无此用法。

**执行状态**：T1 已完成 → T2 已完成（`bd954f05`）→ T3 已完成（结论：取消通用模板库）
→ T3 遗留项已落地（T4，`6dc26f57`）。

## 7 第二轮复盘：性能轨道收口 + 顺序依赖修复（2026-12-12）

### 7.1 第二轮量测结论（`--all` 43 文件跑的口径，串行 509.57s）

- 合并本轮实测后基线总量 **6083s → 4895s**。分布：<1s 676 文件/185s、
  1–3s 171/284s、3–10s 288/1922s（39.3%）、10–20s 109/1509s（30.8%）、
  20–60s 9/246s、≥60s 5/750s。
- ≥20s 尾部 14 文件 996s（20.3%），其中 6 个 `performance/`（618s，独立车道）
  属压测基线，不参与优化；**非 performance 尾部仅 8 文件 279s**。
- 3–10s 带 288 文件均摊 6.7s/文件 = 进程启动 + 建库 + import app，无单点大头；
  继续压只能合并子包（nodeid 迁移 + quarantine/baseline 同步），成本高于收益 → 维持否决。
- **基线混入冷成本**：integration 两文件基线 125.0s / 98.4s，实测 ~1–2s，
  差值即首次冷建 `platform_migrated_seed`（约 110s/次，T2 缓存后热跑 <1s）。
  这是「基线高估尾部」的主因，不是代码慢。
- **B 组（import_export / api 7 文件）画像**：264 用例 139.5s（0.53s/用例），
  68% 集中在 4 项（深创建 35.87s、`main_export_wb` module setup 24.93s、
  `annotation_export_wb` class setup 22.33s、`get_shared_app()` 一次性 11.54s），
  模块/类级作用域本已正确 → **该组无可回收空间**。

### 7.2 T5 深创建用例的顺序/状态依赖 + 35–45s 单点

- **现象**：`test_import_export_structure_api.py::TestDeepCreateImport::test_01_deep_create_domain_to_bo`
  在 43 文件混跑时断言失败（`domain ... 应被创建`），日志只有子领域/业务对象的外键
  告警、**领域 sheet 完全无日志**；同一前缀 5 文件子集跑与单跑均通过 → 不可稳定复现，
  属「静默失败 + 数据漂移」，不是确定的顺序依赖。
- **手段**（语义不变，仅去掉对库内数据的依赖）：
  1. `export_cascade('domain', ...)` 全库导出（约 1.7 万行、单次 35–45s）
     → `export_template(['domain','sub_domain','business_object'], {'include_operation_mode': True})`
     仅表头模板；删除「删掉除表头外所有行」的 `delete_rows` 循环。
  2. 缺 sheet 由 `continue` 静默跳过 → 断言 `not missing_sheets` 并打印实际 sheet 列表。
  3. 断言 `SELECT code ... AND version_id = ?` → 先按 `code` 查，失败时把
     `import_result.success` / `errors[:5]` 写进消息，并把「未创建」与
     「创建到别的 version」区分开（后者附实际 `version_id`）。同文件 `test_02` 同步。
- **为何不削弱覆盖**：导出格式兼容由 `test_import_export_export_api.py` 与同文件
  `TestExcelFileContent::test_14_main_export_sheet_header_style` 覆盖；本用例只验
  「domain→sub_domain→business_object 级联创建深度」，模板化后仍走真实
  `export_template` 列定义 + 真实 `import_cascade` 全链路。
- **实测（同 5 文件前缀，串行 `-n 0`，重库状态）**：

  | 版本 | 前缀总时长 | `test_01` 单点 | 结果 |
  |---|---|---|---|
  | 改前 | 341.73s | 45.26s | 132 passed / 2 skipped |
  | 改后 | 127.50s | 4.72s | 132 passed / 2 skipped |

  前缀总时长 −214.2s（**−63%**）；`test_01` −40.5s（**−89%**）。文件单跑
  54 passed / 1 skipped in 5.53s。
- **改后仍未根治**：同一代码在重库状态 3 次跑里 **1 次失败**，失败信息为
  `domain DEEP_DM_84C236 未创建; success=True; errors=[]`，日志仍只有子领域/业务对象
  的外键告警、领域 sheet 无日志。即「静默未创建」的概率下降但没有消失，
  根因（模板无「版本ID」列、version 只能靠 `context` 兜底；`import_cascade` 对
  无权限/外键缺失只 `warning` 不置 `success=False`）尚未定位。
- **本轮补强（可诊断性）**：
  1. 断言覆盖三层（`domains` / `sub_domains` / `business_objects`），失败消息附
     `import_result.success` / `errors[:5]` / `warnings[:5]`，不再只报「domain 未创建」。
  2. 写行前校验模板表头包含所有待写列（缺列直接失败并打印实际表头），
     避免 `版本ID` 这类不存在的列被**静默丢弃**（原本写了也不落盘）。
  3. 去掉 4 处临时 `_deep_diag` 诊断落盘与 `read_only` 重开校验。

### 7.3 基线纠偏与第三轮量化（2026-12-12）

- `duration_baseline.json` 的 `structure_api` 条目 **93.84s → 6.46s**（本轮实测，
  54 passed / 1 skipped，pytest 侧 8.25s / `test.py` 墙钟 20.83s，含快照准备）。
  该条目从 ≥20s 尾部移出，非 performance 尾部由 8 文件 279s 降为 7 文件 185s。
- **口径提醒**：该文件剩余成本集中在 `main_export_wb`（module 级 `export_cascade`
  全库导出），耗时随测试库数据量漂移——重库状态约 29–46s，轻库/预热快照 <1s。
  6.46s 是当前快照下的实测值；重库跑仍可能让该文件回到 20s 以上，
  排查大文件慢跑时应先看 `--durations` 里 `main_export_wb` 的 setup 时序。
- 第三轮全树量化（`duration_baseline.json` 4895s / 1252 个非 performance 文件 /
  20428 个 `def test_`）：均值 **0.20s/用例**；3–10s 带 288 文件 1922s（39.3%）、
  10–20s 带 109 文件 1509s（30.8%）。「每文件固定开销」已证伪：≥3s 且 ≤3 用例的
  文件仅 10 个 / 76s（1.8%），说明 3–10s 带的成本摊在用例内而非进程启动。
  可回收上限 ≤120s（约 2.4%），分散在 4–14 个 20–35s 单点（单项 <1%），
  继续优化的性价比低于简化（`pytest.skip` 597 处 / `class _Fake` 171 处）。

**执行状态**：T5 部分完成——单点 45s → 4.7s 已达成、静默失败已变可诊断；
「重库偶发未创建」根因未定位，基线已按当前实测合并。