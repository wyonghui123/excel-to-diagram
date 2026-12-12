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