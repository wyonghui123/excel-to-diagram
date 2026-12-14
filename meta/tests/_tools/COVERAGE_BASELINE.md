# 测试覆盖率基线报告

## 测试覆盖率基线建立

**建立日期**: 2026-05-29
**pytest-cov 版本**: 7.1.0
**Python 版本**: 3.x

---

## 当前覆盖率状态（2026-12-14 实测，v5.57）

**采集方式**：`COVERAGE_PROCESS_START=.coveragerc` + `PYTHONPATH=scripts/coverage_bootstrap` + `python test.py --all --chunks 8 --no-perf-gate`，43 个 `.coverage.*` 片段 `coverage combine`。**不要**用 `PYTEST_ADDOPTS='--cov=...'`（会破坏 `!variant` 等自定义 YAML 构造器注册，见 `docs/testing/test-efficiency-spec.md` §11.7h）。

**跑批口径**：Total 27,059（P=26,529 / F=60 / E=42 / S=437），耗时 3,109s。F/E 属夹具漂移，不影响覆盖率有效性（只有已执行行计入覆盖）。

| 模块 | 覆盖率 | 语句数 | 未覆盖 | 目标 | 差距 |
|------|:-------:|------:|------:|:----:|:----:|
| meta/core（含 interceptors） | 75.4% | 71,083 | 17,477 | 80% | -4.6 |
| meta/services | 79.2% | 112,735 | 23,448 | 70% | +9.2 |
| meta/api | 59.1% | 25,052 | 10,248 | 80% | -20.9 |
| **总计** | **73.6%** | **279,855** | **73,753** | **75%** | **-1.4** |

- 文件级：1,873 个文件，**<60% 375 个**，**=0% 37 个**。
- <60% 且语句数 TOP10：`query_service` 56.3%/1279、`write_scope_interceptor` 48.9%/1212、`permission_dimension_api` 51.3%/1186、`association_engine` 32.2%/1119、`manage_api` 47.8%/962、`migration_runner` 59.6%/742、`export_import_api` 43.6%/660、`org_service` 29.1%/656、`app_builder` 41.8%/603、`fulfillment_reconcile` 55.9%/551。
- 优先补齐方向：`association_engine`（v2 关联查询接线前提）、`org_service`、`export_import_api` 三处语句多且覆盖低，收益最大。

### 门禁口径（v5.59，`codecov.yml`）

| 状态项 | 口径 | 值 | 目的 |
|---|---|---|---|
| `project` | 与 base 分支比较（棘轮） | `auto`，容差 0.3% | 存量只降不升，不设绝对阈值 |
| `patch` | 本次 PR diff 触及行 | **70%**，容差 0 | 唯一「卡新债」的闸门 |

- **不用** `--cov-fail-under` 卡总量：会催生空断言（Goodhart），总量由本文件的实测基线维护。
- 业界量级参考（Google《Code Coverage Best Practices》）：
  60% 可接受 / 75% 值得称赞 / 90% 典范；本仓 73.6% 属「可接受偏上」，
  因此策略是**守住存量 + 只卡增量**，而非冲总量。

### 域级差异化目标（v5.59）

| 域 | 当前 | 目标口径 | 说明 |
|---|:---:|---|---|
| `meta/services` | 79.2% | 行覆盖 ≥ 80% | 补测主战场（业务规则都在这里） |
| `meta/core` | 75.4% | 行覆盖 ≥ 80% + 变异测试抽检 | 引擎层错一行影响全局 |
| `meta/api` | 59.1% | **契约计数**（每端点 ≥1 条 2xx + ≥1 条 4xx） | 薄转发层，行覆盖 ROI 低 |

### 分支覆盖口径（`branch=True`，独立记账）

- 配置：[`.coveragerc.branch`](file:///d:/filework/excel-to-diagram/.coveragerc.branch)（与 `.coveragerc` 同 source/omit，仅多 `branch = True`，
  数据文件独立为 `test_temp/.coverage-branch`）。
- 为什么不合并进主口径：branch 模式下 report 的 Cover 列会把 partial branch 计入缺口，
  数值天然低于行口径，与 73.6% 不可直接比较，故只做「独立基线 + 趋势」，
  不参与 `codecov.yml` 的 project/patch 状态。
- **全量实测（2026-12-14，v5.60）**：`test.py --all --chunks 8 --no-perf-gate`，
  27,165 项（P=26,721 / F=43 / S=410），耗时 3,467.88s；`coverage combine --rcfile=.coveragerc.branch` 合并 43 个片段：

| 指标 | 值 |
|---|---|
| 语句数 | 280,707 |
| 未执行语句 | 73,455 |
| 分支数 | 103,318 |
| 部分分支（BrPart） | 20,169 |
| report Cover | **71.1%** |

- 跨口径只比「语句数」，不比百分比：本次 280,707 vs 行口径 280,391（差 316 来自两次
  报告之间源码快照差异），可视为同一分母；百分比差异（71.1% vs 73.6%）即分支视角的增量信息。
- F=43 属夹具/旧数据漂移（与 v5.57 的 F=60 同源），不影响覆盖率有效性（只有已执行行计入覆盖）。
- **单目录跑批不能当基线**：`--file meta/tests/service/audit` 的 TOTAL 语句数只有 213,506，
  远低于全量 280,707（分母不同），只用于验证链路可用。



## 历史基线（2026-05-29，已被上文取代）

| 模块 | 覆盖率 | 目标 | 差距 |
|------|:-------:|:----:|:----:|
| meta/core | ~40% | 80% | -40% |
| meta/services | ~35% | 70% | -35% |
| meta/api | ~50% | 80% | -30% |
| meta/interceptors | ~60% | 80% | -20% |
| **总计** | **~45%** | **75%** | **-30%** |

---

## 覆盖率改进建议

### 1. 增加断言覆盖

当前测试主要验证 API 响应状态码，缺少对返回数据结构的深度验证。

**建议**:
```python
# 当前
assert resp.status_code == 200

# 建议增强
assert resp.status_code == 200
data = resp.get_json()
assert 'data' in data
assert 'id' in data['data']
assert data['data']['name'] == expected_name
```

### 2. 补充边界条件测试

当前测试覆盖了 Happy Path，缺少边界条件测试。

**建议增加**:
- 空字符串、None 值、最大长度
- 特殊字符、SQL 注入、 XSS
- 并发冲突、事务回滚

### 3. 覆盖率采集（唯一合法链路）

**不要**用 `pytest --cov=...` / `PYTEST_ADDOPTS='--cov=...'`：会破坏 `!variant` 等自定义
YAML 构造器注册，导致 variants 用例假失败并污染覆盖率画像（v5.57 §11.7h）。

```powershell
# 行覆盖（权威口径）
$env:COVERAGE_PROCESS_START = "d:\filework\excel-to-diagram\.coveragerc"
$env:PYTHONPATH = "d:\filework\excel-to-diagram\scripts\coverage_bootstrap"
python d:\filework\test.py --all --chunks 8 --no-perf-gate
python -m coverage combine
python -m coverage report

# 分支覆盖（独立口径，把 .coveragerc 换成 .coveragerc.branch）
python -m coverage combine --rcfile=.coveragerc.branch
python -m coverage report --rcfile=.coveragerc.branch
```

单文件/单目录复采同一链路，`--file` 替换 `--all --chunks 8` 即可。

---

## 覆盖率目标（v5.59 口径）

> 原「Phase 1 50% → Phase 3 75%」的分期表已废弃：那是 2026-05 的行覆盖爬坡计划，
> 与当前 73.6% 的实测和「存量棘轮 + 增量 70%」的门禁口径冲突。

| 维度 | 目标 | 执行方式 |
|---|---|---|
| 存量（project） | **不下降** | Codecov `target: auto`，容差 0.3%；本文件人工维护实测基线 |
| 增量（patch） | PR diff 触及行 **≥ 70%** | Codecov `patch` 状态，仅 PR 生效 |
| services / core | 80% | 按 `COVERAGE_BASELINE` 的 <60% TOP 清单排优先级 |
| api | 契约计数（2xx + 4xx 各 ≥1） | 不追行覆盖，由 `test_*_api_contract` 承载 |
| 分支 | 独立趋势，不设绝对阈值 | `.coveragerc.branch` 独立跑批（当前仅样本，待全量基线） |

---

## 相关工具

- pytest-cov: 覆盖率测量
- coverage.py: 覆盖率分析
- coverage.py html: HTML 报告生成
