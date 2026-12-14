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

### 3. 使用覆盖率工具

运行覆盖率测试:
```bash
# 单元测试覆盖率
pytest --cov=meta.core --cov-report=term-missing tests/unit/

# 集成测试覆盖率
pytest --cov=meta --cov-report=html tests/integration/

# 生成 HTML 报告
pytest --cov=meta --cov-report=html tests/
```

---

## 测试分层执行命令

```bash
# 只运行单元测试
pytest -m unit tests/

# 只运行集成测试
pytest -m integration tests/

# 只运行 E2E 测试
pytest -m e2e tests/

# 跳过慢速测试
pytest -m "not slow" tests/

# 生成覆盖率报告
pytest --cov=meta tests/ --cov-report=html
```

---

## 覆盖率目标

| 阶段 | 覆盖率目标 | 时间 |
|------|:----------:|:----:|
| Phase 1 | 50% | 当前 |
| Phase 2 | 65% | 1 周 |
| Phase 3 | 75% | 2 周 |
| 最终 | 80%+ | 持续 |

---

## 相关工具

- pytest-cov: 覆盖率测量
- coverage.py: 覆盖率分析
- coverage.py html: HTML 报告生成
