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
- 优先补齐方向：见下方「补测排期（高杠杆清单）」——按「语句多 + 覆盖低」排序，不再按文件百分比排序（小文件 0% 没有杠杆）。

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

### 补测排期（高杠杆清单，v5.61）

口径：语句 ≥300 且行覆盖 <60%，按「未执行行」降序 —— 这 25 个文件吃掉 **8,991 行 = 全仓缺失的 12.2%**，
是补测 ROI 最高的部分；34 个 0% 小文件不在其中（补一个 386 行的未接线文件不如先判「删/接」）。

| 域 | 文件（未执行行） | 域小计 |
|---|---|--:|
| core 引擎/拦截 | `association_engine`(759) · `interceptors/write_scope_interceptor`(619) · `app_builder`(351) · `migration_runner`(310) · `async_audit_writer`(254) · `fulfillment_reconcile`(243) | 2,536 |
| services | `query_service`(580) · `org_service`(465) · `subflow_engine`(364) | 1,409 |
| api | `permission_dimension_api`(577) · `manage_api`(502) · `special_routes_api`(419) · `role_menu_api`(386) · `export_import_api`(372) · `user_api`(337) · `bo/architecture`(332) · `integration_module_api`(282) · `role_api`(253) · `permission_set_menu_api`(252) · `bo_action_api`(231) · `bo/permissions`(217) · `bo/helpers`(211) · `management_dimension_api`(180) | 5,051 |
| tools / migrations | `sync_schema`(238) · `v227__purchase_return_object`(257) | 495 |

逐文件明细（含分支口径）用脚本现取，不要手抄：

```powershell
python scripts/coverage_snapshot.py --mode branch --gaps --top 30 `
    --from-json test_temp/coverage-branch.json
```

**分域处置策略**：

| 域 | 策略 | 理由 |
|---|---|---|
| services | 按业务规则补 parametrize 组合 | 规则密集，缺口就是漏测的边界 |
| core | 先补 `association_engine`（v2 关联查询切换的前置依赖），再补拦截器 | 切换前无等价性用例 = 无保护重构 |
| api | 不追行覆盖，改「每端点 2xx + 4xx 契约」 | 薄转发层，行覆盖 ROI 低 |
| 0% 文件（34 个） | 先判「删 / 接 / 补 smoke」，再谈覆盖率 | `role_menu_api`(386)、`subflow_engine`(364) 属整文件未接线 |

### API 契约计数（v5.68 实算，`scripts/api_contract_audit.py`）

api 域的口径不是行覆盖而是「每端点 ≥1 条 2xx + ≥1 条 4xx」，此前只是原则，现在有可复算的脚本：

```powershell
python scripts/api_contract_audit.py --top 30      # 汇总 + test_temp/api_contract_audit.md
python scripts/api_contract_audit.py --missing     # 只列未覆盖端点
python scripts/api_contract_audit.py --json        # 机器可读
```

| 指标 | 值 |
|---|---|
| 端点总数（method × rule） | 755 |
| 有测试调用（≥1 条 2xx 路径） | **324（42.9%）** |
| 有 4xx 断言 | **244（32.3%）** |
| 测试里的 client 调用 | 1,947（未匹配到路由 391） |

- **口径说明**：静态启发式——枚举 `@bp.route/get/post/...` 装饰器（前缀按 `Blueprint(url_prefix=...)` 解析，跨文件按蓝图变量名兜底）→ 扫描测试里的 `client.<method>('<字面量路径>')` → 规则 `<int:id>` 段匹配任意段；4xx 判定 = 同一测试函数体内出现 400/401/403/404/409/422 字面量。
- **局限**：拼接/变量路径、`url_for` 调用统计不到（391 条未匹配即此类 + 少量前缀推断失败）；不同蓝图同前缀会合并计数。要运行时证据另加探针，**不要拿本表当行覆盖**。
- **处置顺序**：先补「0 调用」且属核心业务读写的模块（`signature_api` 21 / `integration_module_api` 20 / `task_inbox_api` 15 / `role_api` 14），再补「有调用但无 4xx」的模块（如 `org_api` 5 调用 0 条 4xx）。

### 0% 模块处置清单（v5.62，34 个逐个取证）

判定方法：`meta\.(api|services|core|schemas)\.<模块名>` 全仓引用扫描 + 字符串/动态注册二次扫描 + 实际路由实现位置比对。
**0% ≠ 死代码**：34 个里只有 5 个确定是死代码，其余 29 个"有入口但测试没跑到"或"只在官方收集范围外有测试"。

**进展（v5.63）**：已点亮 4 个（223 语句）
| 模块 | 语句 | 行覆盖 | 分支覆盖 | 做法 |
|---|--:|--:|--:|---|
| `core/query_plan_cache` | 57 | 100% | 100% | 新增 `meta/tests/core/test_query_plan_cache.py`（命中/TTL/LRU/失效/签名） |
| `core/_descendant_subquery` | 40 | 100% | 100% | 新增 `meta/tests/core/test_descendant_subquery.py`（SQL 形状 + 三种 None 兜底） |
| `core/service_executor` | 77 | 94.8% | 88.9% | `tests/unit/` → `meta/tests/core/`（**有测试但不在收集范围**） |
| `core/menu_bo_linker` | 49 | 87.8% | 68.8% | 同上 |

> 后两个暴露的是**收集口径问题**而非缺测试：`tests/unit/` 不在 `test.py` 的收集路径内。若还有同类，优先迁目录而不是重写用例。

**进展（v5.64）**：子流程场景簇（537 语句，按业务场景补测，而非按行补）

| 模块 | 语句 | 行覆盖 | 分支覆盖 | 覆盖的业务场景 |
|---|--:|--:|--:|---|
| `services/subflow_engine` | 364 | 45.6% | 41.6% | dry-run 只出计划不调用动作 / 空步骤业务错误 / 串行 + `$alias.data.x` 传参 / `skip_if` 条件跳过 / 单步失败判整体失败 / SSE 进度事件序列 |
| `services/subflow_template_store` | 105 | 83.8% | 77.3% | 命名模板 set→get→list→`{{param}}` 渲染→delete→二次删除幂等失败 / 未知模板渲染返回 `[]` |
| `services/subflow_metrics` | 68 | 95.6% | 71.4% | 成功+失败两次执行后的聚合（executions/steps/unique/failure_rate/按 action/最近列表最新在前）/ 空态归零 |

> 场景补测顺带挖出真 bug：`eval_skip_if` 对布尔值生成 JS 风格 `true/false` 再 `eval` → `NameError` 被 except 吞掉，**条件跳过静默失效**（等价于 `skip_if` 没写）。已改 `repr()`；全仓无 YAML 使用 `skip_if`，行为变更面为零。
> 引擎剩余缺口集中在：并行步组、atomic 事务回滚、timeout/retry、`on_error` 补偿、嵌套模板展开——都属"多步编排进阶场景"，下一批按此推进。

**进展（v5.65）**：子流程编排进阶场景（引擎 45.6% → **85.8%**，分支 41.6% → **86.2%**；用例 9 → 35 项）

| 模块 | 语句 | 行覆盖 | 分支覆盖 | 覆盖的业务场景 |
|---|--:|--:|--:|---|
| `services/subflow_engine` | 372 | 85.8% | 86.2% | 并行步组（组内全执行、串行优先）/ atomic（成功 COMMIT、失败 ROLLBACK 且中断后续）/ on_error 补偿（非原子也执行、补偿失败只记录）/ timeout+retry（三种 backoff 恢复、重试耗尽、异常兜住、超时降级）/ 嵌套模板（params 合并、alias 透传、缺失显式失败）/ dry-run 副作用预测 / 编排层异常兜底 / 变量引用与条件表达式兜底语义 |
| `services/subflow_template_store` | 105 | 83.8% | 77.3% | 同上轮（本轮无新增缺口） |
| `services/subflow_metrics` | 68 | 95.6% | 71.4% | 同上轮 |

> 本轮又挖出 3 个编排层缺陷（均为「声明了但静默不生效」）：
> ① 并行组失败时把**结果**当**步骤**传给 `_run_on_error`，`r.get('on_error')` 恒为 `None` → 并行组声明的补偿**从未执行**；改为按 `step_index` 反查原始 step。
> ② `on_error` 只在 `atomic=True` 分支被调用，非原子子流程声明补偿也**静默忽略**；改为任何失败步都补偿（跳过步 `success=None` 不触发）。
> ③ 嵌套模板名不存在时整步被丢弃、流程仍报「全部成功」（`templates` 由请求体传入，拼错即静默少跑一步）；改为产出失败步 → `SUBFLOW_STEP_FAILED`。
>
> 引擎剩余 ~14% 缺口属「不可达 / 需重环境」：`_write_audit`（需真实 DB + 用户上下文）、并行组 Flask `app_context` 分支、`signal.SIGALRM` 超时块（Windows 无该信号）。

**进展（v5.66）**：查询装配簇（360 语句，按业务场景补测）

| 模块 | 语句 | 行覆盖 | 分支覆盖 | 覆盖的业务场景 |
|---|--:|--:|--:|---|
| `core/association_expander` | 134 | 95.5% | 93.1% | `?expand=user(id,name):products(...)` 解析 / N 条主记录只发 1 条 IN 查询 / 空外键注入 `None` 保留 key / 白名单字段 + tuple 行按字段名回填 / 深度与关联数护栏 / 元数据未声明关联时的默认外键兜底 / 关联查询失败不打断主结果 / 双层路径只注入第一层 |
| `core/analytics_query_builder` | 156 | 100% | 90.3% | 物理维度 GROUP BY + 度量 / 虚拟字段 SQL 表达式当维度并自动补 6 个 LEFT JOIN / 9 种操作符映射 + `IS NULL`/`IS NOT NULL` 特判 / `in` 标量包裹 / 排序 + LIMIT / 非法维度与聚合被忽略 / `execute()` 按 `cursor.description` 映射 dict |
| `services/dim_scope_relationship_includer` | 70 | 100% | 95.8% | 关系另一头 BO 引入后沿 BO→SM→SD→D 反推 / 反向关系 / camelCase 键兼容 / 关系缺一端忽略 / 多跳关系收敛 / 三层反查各自失败时降级不抛异常 |

> 又挖出一个真 bug：`AssociationExpander._expand_one` 的 dict 行分支只取了 `pk_value` 却没赋值 `row_dict`，下一行 `rows_by_pk[pk_value] = row_dict` 抛 `UnboundLocalError`，被外层 `except` 吞掉 → **关联数据从来没注入成功过**（只有 tuple 行 + 白名单字段这一条路径能跑通，SQLite 默认返回 tuple 才没暴露）。修法：dict 行补 `row_dict = dict(row)`。

**进展（v5.67）**：运行期基础设施簇（377 语句，按故障场景补测）

| 模块 | 语句 | 行覆盖 | 分支覆盖 | 覆盖的业务场景 |
|---|--:|--:|--:|---|
| `core/async_interceptor_engine` | 129 | 96.1% | 89.2% | 四组分类（只读/读写/写/异步，未登记类型默认读写组）/ before 依赖顺序、after 逆序 / `should_execute=False` 跳过 / 无 hook 容错 / 异步审计投递与被拒降级同步 / error 阶段逆序且单点异常不扩散 / 只读超时不阻断 |
| `core/sql_slow_query_logger` | 85 | 100% | 100% | 阈值判定 / 记录字段归一（SQL 截 500、params 截 200、耗时留 3 位）/ 环形缓冲只留最近 N 条但累计计数 / 同分钟达阈值告警、回调异常隔离 / avg+p95 与空态归零 / JSON Lines 落盘与落盘失败吞掉 |
| `core/orphan_tx_detector` | 106 | 91.5% | 82.1% | 拿不到写连接跳过 / SQLite 在事务而应用层说不在 → 强制 ROLLBACK + 重置标志 / ROLLBACK 失败兜底关连接 / 反向标志污染只重置不回滚 / 探测异常记 probe_error / 状态一致 clean / 关闭配置、重复 start、stop join、循环异常吞掉 |
| `core/doc_flow_mapping_hooks` | 57 | 100% | 100% | 上下文只暴露 source/head/now/user / condition 空表达式恒成立、求值失败按不成立 / transform 非法表达式与运行期异常均为字段级错误 / lookup_ref 整表载入并实例内缓存、未命中字段级错误 / 码表载入失败降级空表 |

> 本轮无源码改动：`orphan_tx_detector` 的 `_reset_app_state` 写 `_in_transaction`、读 `in_transaction` 属性，与真实 `SqlAdapter`（属性由 `_write_queue.in_transaction` → `_in_transaction` 派生）一致；最初按"扁平属性"写假对象导致用例红，属**测试脚手架与实现不同构**，已按真实结构对齐（这条经验对后续补数据源相关模块通用）。

**进展（v5.69）**：`core/association_engine` 分派与批量层（1,119 语句，6.5% → **16.6%**，分支 13.1%）

| 覆盖面 | 内容 |
|---|---|
| 分派表 | `_DISPATCH_TABLE` 全部 19 条 `operation × type` 映射逐条参数化验证明到正确私有实现 |
| kind 过滤 | 非法 kind 报错；与声明 kind 不一致时 query 返回空、count 返回 0；一致时正常下钻 |
| 未声明关联 | associate / assign / dissociate / unassign / query 各自走 fallback，count 返回 0（不会 500） |
| composition | dissociate / unassign 返回可执行提示（"删除子对象"/"不支持取消关联"），而非"未知类型" |
| 批量 | 空 target_ids 短路；非 m2m 逐条回退；部分失败如实计入 `success_count` |
| bulk m2m | assign 单条多值 `INSERT OR IGNORE`；unassign 先查现存再 `DELETE`（无现存不发 DELETE）；SQL 异常回退逐条；元数据不完整（缺 through/source_key/target_key/src_id）一律回退 |
| 批量查询 | 空 source_ids / 无元数据 → 空结果；m2m / composition / one_to_many / reverse_m2m 四类分派；未知类型返回空 |

> **真 bug（本轮修复）**：`_batch_operation` 逐条回退时用 `ActionContext(object_type=...)` 构造上下文，而 `object_type` 是只读属性（`= meta_object.id`）不是字段 → `TypeError` 被端点层吞成 500。也就是说 **reference / composition 类型的批量 assign / unassign 从来没成功过**（m2m 走 bulk 分支，恰好绕开）。修复：传 `meta_object`，并透传 `user_id/tenant_id/user_name/ip_address/trace_id/user_info`（逐条子操作的审计需要）。
>
> **仍未覆盖（约 83%）**：各私有实现里的真实 SQL 执行路径（`_associate_m2m` / `_assign_reference` / `_query_composition` 等）、enrich 计算列、审计异步写。这些需要真 DB fixture（m2m 中间表 + FK 表），下一步按「m2m assign/dissociate/query + 反向查询」四条主链路补。






**进展（v5.70）**：`core/association_engine` 真实 SQL 主链路（1,120 语句，16.6% → **44.9%**，分支 13.1% → **33.3%**；30 项）

| 覆盖面 | 内容 |
|---|---|
| m2m 写入 | assign 落中间表 / 重复分配幂等（"已关联，无需重复操作"）/ associate 写 `metadata_fields` 默认值 + 目标显示名取 `display_name_field` / unassign、dissociate 真删行 / 源或目标不存在时明确报错且不写库 |
| m2m 查询 | `INNER JOIN` 中间表（`j.*` 只取非冲突列）+ 默认 `ORDER BY id DESC` / `filters` 编译后加 `t.` 别名 / `search` 多文本字段 OR / `ordering` 白名单字段 / 分页 / 源无关联返回空 |
| reverse_m2m | 目标侧反查（角色→订单）走 `t.id IN (SELECT ...)` + 搜索过滤 |
| reference | assign 回写源表 FK / unassign 清空 FK / FK 声明必填时**拒绝取消且不动库** / 按 FK 查目标 / FK 为空返回空 |
| composition | 查子对象（过滤 / 搜索 / 默认排序）/ count / assign 把已有子行改挂到新父对象 |
| 基数约束 | `max_cardinality=1` + `allow_reassign` → 先清旧 FK 再分配；不允许 → 拒绝且中间表不变 |

> **真 bug（本轮修复）**：`_count_reference` 写成 `cursor.fetchone()[0] if cursor.fetchone() else 0`——条件先消费掉唯一一行，再取 `[0]` 得到 `None` → `TypeError` 被下方 `except` 吞掉 → **reference 关联的 count 恒为 0**（前端角标永远不显示；SQL 本身没问题，是取值写错）。修复：只取一次行再判断。
>
> **脚手架**：数据源是真实内存 sqlite（建表造数在 `meta/tests/association_engine_doubles.py`，避免测试文件带 raw SQL 被 conftest 整文件 skip）；元数据用 `SimpleNamespace` 替身，只覆盖引擎实际读取的 `id / name / table_name / display_name_field / fields / associations / get_field`——`registry.get` 是同一单例，引擎与 validators 共享，因此一次 patch 覆盖全链路。
>
> **仍未覆盖**：`_batch_query_*` 的 SQL 细节、enrich 的 computed count 列、审计异步写入（本轮是真实调用，但目标表不存在 → 走的是"吞异常"分支）。

**进展（v5.71）**：`core/association_engine` 过滤/排序编译与批量查询（44.9% → **69.3%**，分支 33.3% → **59.9%**；用例 30 → 53 项）

| 覆盖面 | 内容 |
|---|---|
| filters 编译 | 精确 / `__in` 逗号串 / `__like` / `__gte` / `__lte` / `_start`+`_end` 日期区间配对 / 保留键（page、keyword）不参与过滤 |
| computed count | `menus_count__gte` 走 through 表 COUNT 子查询（`(SELECT COUNT(*) ... = t.id)`）；`ordering=menus_count` 走同一子查询排序；enrich 真实注入 `menus_count` |
| 排序编译 | 声明字段排序 / Element Plus `:N` 后缀剥离 / 虚拟审计字段（`updated_at`）无物理列时回退 `id DESC` / 非法字段名（含 `;`）被丢弃且不炸 SQL |
| 错误路径 | 元数据缺 through/source_key/target_key → 查询返回空（不 500）/ 中间表不存在 → 关联写入报错而非静默成功 / 源对象不存在 → reference 查询返回空 |
| reference 内存过滤 | 精确 + `__in` + `__like` + 搜索 + `_start`/`_end` 日期区间 + 排序（`-name`）+ 空值条件跳过 |
| 批量查询 | m2m / composition / reverse_m2m 三类 counts + items + total；搜索过滤；无目标行 / 元数据不完整 / 空 source_ids 返回空 |

> **又两个真 bug（本轮修复）**：
> 1. `_batch_query_reverse_m2m` 用 **target_key** 过滤 `source_ids`（把「权限集 id」当「组织 id」用）、再用 target_key 取反向 id —— 单条 `_query_reverse_m2m` 用的是 source_key。结果：**批量查询（一屏多行的角标/列表）对 reverse_many_to_many 恒为空**，只有点进详情看单条才正常。已对齐单条口径。
> 2. `_apply_assoc_list_post_filter` 的 `gte`/`lte` 只做 `float()`：日期/编码等非数值字段抛 `ValueError` → 条件恒不成立 → **reference 关联按「创建时间区间」过滤永远返回空**。改为非数值降级字符串比较（ISO 日期字典序即时间序）。

**① 已删除（5 个，633 行）** —— 全部满足「零代码引用 + 零覆盖 + 路由实现已在别处」：

| 文件 | 语句 | 证据 |
|---|--:|---|
| `meta/api/role_menu_api.py` | 386 | `role_menu_bp` 从未注册；`/menu-permissions` 实现在 `api/bo/permissions.py` + `permission_set_menu_api.py`，用例打的是这些端点 |
| `meta/api/role_dimension_scope_api.py` | 91 | 同上，`role_dim_bp` 从未注册；`ARCHITECTURE_V3.md:290` 已列其为 dead code |
| `meta/api/audit_operation_api.py` | 71 | 零引用零注册（`models.py:1706` 只剩注释提到名字） |
| `meta/api/_problem_details.py` | 67 | 唯一引用方是上一条（同为死代码） |
| `meta/schemas/model_registry.py` | 18 | `ModelRegistry` 类零引用 |

**② 有引用但没跑到（16 个，保留，补测试或补接线）**：

| 模块 | 引用点 | 备注 |
|---|---|---|
| `services/subflow_engine`(364) / `subflow_template_store`(105) / `subflow_metrics`(68) | `api/bo_action_api.py:390,445` / `:380,503,528,550,567` / `:589` | 全是**函数内延迟导入**，用例没走到该分支 |
| `core/association_expander`(133) / `query_plan_cache`(57) | `unified_query_facade.py:263` / `:181` | v2 查询链路的可选分支 |
| `core/analytics_query_builder`(156) | `special_routes_api.py:791` | 特殊路由分支 |
| `core/async_interceptor_engine`(129) | `bo_framework.py:160` | 异步拦截器开关分支 |
| `core/sql_slow_query_logger`(85) | `sql_adapters.py:852` | 慢查询阈值分支 |
| `core/_descendant_subquery`(40) | `persistence_interceptor.py:1382` | 层级过滤分支 |
| `core/doc_flow_mapping_hooks`(57) | `doc_flow_derive_engine.py:353` | 单据流映射分支 |
| `core/orphan_tx_detector`(106) | `tools/test_v007_15_e2e_deploy.py` ×3 | 只在部署脚本里用 |
| `services/dim_scope_relationship_includer`(70) | `api/bo/architecture.py:90` | 维度范围分支 |
| `core/permission_benchmark_suite`(171) | `meta/tests/performance/...` ×21 | **performance 目录默认排除**，跑 `--perf` 才有覆盖 |
| `core/service_executor`(77) / `core/menu_bo_linker`(49) | `tests/unit/test_*.py` | 测试存在但 `tests/unit/` **不在官方收集范围**（只用 `meta/tests`） |
| `core/declaration_guard`(183) | 仅自身 `python -m meta.core.declaration_guard` | 纯 CLI 工具，无调用方 |

**③ 零引用但暂不删（13 个，待 owner 确认）**：

- SQL 运维观测族（疑似「设计了没接线」）：`sql_monitor`(123)、`sql_prometheus_exporter`(102)、`sql_maintenance_scheduler`(93)、`sql_checkpoint_manager`(126)
- 索引/变更/事务族：`deep_mutation_engine`(178)、`incremental_index_strategy`(164)、`cross_object_chain`(139)、`transaction_verifier`(53)、`list_service`(27)
- 互引孤岛：`unit_of_work`(91) + `unified_mutation_facade`(120)（只互相引用，无外部入口）
- 兼容壳（**不可删**，`layering_baseline.json` 有登记，删需同步改基线文件）：`services/action_audit`(3)、`services/business_object_names`(1)

> 这批删除会牵动 `layering_baseline.json`（并行会话占用），故只登记不执行；确认后按「先删 → 再跑 `test_layering_contract` → 清理基线陈旧前缀」流程走。


### 采集策略：两级跑批（v5.61）

一次全量 27,165 项耗时约 58 分钟，不能挂在每次改动上。两级分工：

| 层级 | 触发 | 命令 | 用途 |
|---|---|---|---|
| 全量 | 夜间 / 发版前 | `python scripts/coverage_snapshot.py --mode line --scope all` | 刷基线、刷 <60% 清单 |
| 影响面 | PR / 本地改动 | `python scripts/coverage_snapshot.py --mode line --scope changed` | 快速看本次改动是否被覆盖 |
| 单域 | 定位问题 | `python scripts/coverage_snapshot.py --mode line --scope file --paths meta/tests/service/audit` | 验证链路（**结果不能当基线**，分母不全） |

脚本已内置三步：`coverage erase`（防旧数据引用已删模块导致 exit 1）→ 采集 → `combine` + `json`；
百分比只用 JSON 原子字段计算（行 = `covered_lines/num_statements`，分支 = `(num_branches-missing_branches)/num_branches`），
**不使用** `coverage report` 的 Cover 混合列。md 片段落在 `test_temp/coverage_snapshot_<mode>.md`，贴文档无需手抄。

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
