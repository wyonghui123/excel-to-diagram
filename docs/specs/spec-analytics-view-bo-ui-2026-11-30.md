# Spec：元数据驱动分析看板（view BO + 通用 AnalyticsBoard）

| 项 | 值 |
|---|---|
| 状态 | 实施中（M0 ✅ `2aef5b41` / M1 ✅ `1b31862d` / M2 ✅ `72c90745` / M3 ✅ `d2af1bda` + `5f9763f8`；M4-T0 ✅ `8245e53e`，M4-T1/T2/T3 ✅，剩 M4-T4 门禁记录） |
| 日期 | 2026-11-30 |
| 关联 | `spec-supplier-uninvoiced-ledger-2026-11-29.md`（M0–M5 已完成） |
| 竞品研究 | `docs/research/head-products-analytics-board-2026-11-30.md`（SAP Fiori ALP / Odoo pivot / Salesforce Report / Power BI Embedded） |
| 代码先例 | `meta/schemas/delivery_ledger.yaml`（view BO）、`meta/schemas/business_object.yaml`（`analytical_model`） |

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-01 | **M4 重定义**（研究结论）：① 新增 M4-T0 **[P0] 租户/组织口径**——分析视图 `po.org_id AS tenant_id`（v405/v416）+ 引擎注入 `users.tenant_id` + 前端同列下推 `org_id`，三者叠加导致「用户租户 ≠ 所选组织」时 KPI/合计静默为空（明细正常）；M3-T3 必须显式传 `tenant_id=ORG_ID` 才非空即为直接证据；② 取消「删除服务端 totals」——`/list` 契约 + 对账 oracle，前端已无消费不构成死代码；③ 浏览器 E2E 降级为前端纯函数单测 + 1 次手工冒烟 |
| 2026-11-30 | 初版：现状核对（含 3 个 P0 安全缺口）、YAML/API/组件三段契约、M0–M4 里程碑 |
| 2026-12-01 | M3 实施偏差（2 处）：① **OLAP 过滤契约扩展**（方案 A）：维度声明 `filter_ops`（`eq/in/gte/lte/contains`）、模型级 `search_columns`（OR-LIKE）与 `runtime_params`（`@as_of` 占位 → 参数占位符），guard 按声明算子/长度/日期校验；② 台账页**未替换为 `AnalyticsBoard` 分组表**：仅 KPI 卡片与合计块改由 2 个 OLAP 查询（`supplier×currency` / `basis×bucket×currency`）驱动，明细列表与 `/export` 不动（`include_inactive=false` 用 `basis=active_basis` 下推）。对账（M3-T3）5 组用例差值 = 0，含历史 `as_of`；M3-T4 的「切维度 → 小计」E2E 因未引入分组表而不适用，改为服务级对账 + 既有 CSV 行数断言 |
| 2026-11-30 | M2 实施偏差（3 处）：① 迁移号 **v414 → v416**（v414 已被 `equipment_runtime_p1` 占用，v415 为他人未提交修改）；② 分析事实表改为**新建分析口径视图** `v_supplier_uninvoiced_open_line`（`ABS(open_qty) > 1e-6` 过滤零余量行，保证 KPI/分组与列表页一致；基视图 `v_supplier_uninvoiced_line` 保持全量，因为 `supplier_uninvoiced_actions` 开票后仍需读到 0 行）；③ M2-T3 语义由「重建台账视图加列」改为「新建分析视图 + 不动基视图」，`bucket`/`aging_days`/`aging_bucket` 只存在于分析视图 |

---

## 0. 实现契约摘要

**目标**：把「台账页那一套 KPI + 分组 + 合计」抽成**一个通用组件**，数据来自**元数据声明**（view BO + `analytical_model`），而不是每个页面手写 SQL 和手写表格。

**交付物**

| 编号 | 交付物 | 位置 |
|---|---|---|
| D1 | 分析接口加固（鉴权 / 权限码 / 租户 / 上限 / 错误码 / 缓存隔离） | `meta/api/stats_api.py`、`meta/api/special_routes_api.py`、`meta/core/analytical_engine.py` |
| D2 | 通用组件 `AnalyticsBoard.vue` + `analyticsService.js` | `src/components/analytics/`、`src/services/` |
| D3 | 台账的 view BO + 分析模型声明 | `meta/schemas/supplier_uninvoiced_line.yaml`（新建） |
| D4 | 台账页接入通用组件（替换手写 KPI/分组表） | `src/views/Purchase/SupplierUninvoicedLedger.vue` |
| D5 | 测试 + 文档 | `meta/tests/...`、`tests/e2e/...`、本文档 §9 |

**硬约束**

- 测试唯一入口：`python d:\filework\test.py --file|--single|--all`（禁 pytest）。
- 不新增第二套聚合引擎；只扩展现有 `AnalyticalEngine`。
- 不引入前端图表库新依赖（`echarts@^5.5.1` 已装）。
- 不改台账现有只读 API 的语义（`/api/v1/supplier_uninvoiced/list|export` 保持）。

**非目标（明确不做）**

1. 交叉表 / 列维度（Odoo 的 row+col pivot）——本期只做**单轴分组 + 合计**。
2. `GROUPING SETS` / `CUBE` / ROLLUP（SQLite 不支持）。
3. 物化聚合表刷新调度（`analytical_model.aggregates` 保留声明，不接线）。
4. 自助拖拽式报表设计器（Salesforce Report Builder 级别）。
5. 把台账页整体改造成元数据列表页（另立项，见 §12 OQ-6）。

---

## 1. 现状核对（2026-11-30 实测，非推测）

> 前一版讨论中有一处假设需要修正：对象级分析声明在 YAML 里的键名是 **`analytical_model`**（不是 `analytics`；`analytics` 只是 `FieldDefinition` 上的字段级属性，见 `meta/core/yaml_loader.py` 两处不同位置的解析）。

| # | 能力 | 位置 | 现状 | 结论 |
|---|---|---|---|---|
| 1 | 台账视图 | `meta/migrations/v405__supplier_uninvoiced_view.py` + `v412__supplier_uninvoiced_view_shipment_date.py` | `v_supplier_uninvoiced_line` 已存在；外层 CTE 已给出 `open_qty`、`open_amount` | **可直接做分析事实表**，无需改视图即可跑 MVP |
| 2 | 台账 KPI / 分桶 / 账龄 / 合计 | `meta/services/supplier_uninvoiced_service.py:323` 起 | 全部在 Python 里逐行算；账龄桶 `aging_bucket` 是服务侧派生，不在视图列里 | 属于「页面私有逻辑」，通用化后应下沉到模型或前端 |
| 3 | 逐字段聚合接口 | `meta/api/special_routes_api.py:748` `POST /api/v1/analytics/<object_type>` | 基于 `AnalyticsQueryBuilder`，按 BO `fields` 做 GROUP BY | 只支持「字段 → 字段」，无 join、无层级、无下钻 |
| 4 | OLAP 接口族 | `meta/api/stats_api.py:281 / 325 / 373 / 418 / 433 / 459` | `/stats/olap`、`/drill-down`、`/roll-up`、`/stats/model`、`/navigation`、`/dimensions/<id>/members` | 能力最全：星型查询 + `join_path` + 下钻/上卷 + 缓存 |
| 5 | OLAP 引擎 | `meta/core/analytical_engine.py` | 读 `analytical_model`（fact/measures/dimensions/join_path/aggregates），`build_star_query` 拼 LEFT JOIN | **本期复用对象**；缺合计、缺上限、无租户 |
| 6 | 前端消费方 | `src/` 全量搜索 `stats/olap`、`/analytics/` | **0 命中** | 组件是纯新增，无兼容包袱 |
| 7 | view BO 先例 | `meta/schemas/delivery_ledger.yaml` | `object_type: view` + `table_name: v_...` + `fields` 显式声明；未声明 `analytical_model` | 本期是**首个**「view BO + 分析模型」组合 |
| 8 | 图表依赖 | `package.json` | `echarts@^5.5.1` 已安装 | 不需要新增依赖 |

---

## 2. 术语

| 术语 | 含义 |
|---|---|
| view BO | `object_type: view` 的只读业务对象，`table_name` 指向数据库视图，写请求由 `READ_ONLY_VIEW` 护栏拒绝 |
| 事实表（fact） | `analytical_model.fact.table`，所有 measure 的聚合来源 |
| 度量（measure） | 可聚合列 + 聚合函数（`sum/avg/count/min/max`）+ 展示名 + 格式 |
| 维度（dimension） | 可分组列；`hierarchy_level` 决定默认分组顺序与下钻顺序 |
| 合计（totals） | **不带任何维度的同口径聚合**（groups by nothing） |
| 小计（subtotal） | 维度前缀（`dims[0..k]`）的聚合结果，由前端按层级补行 |
| 看板（board） | 一个对象 + 一组 KPI + 一组维度/度量 + 展示配置 |

---

## 3. 缺口清单

| 编号 | 缺口 | 严重度 | 证据 |
|---|---|---|---|
| G1 | `stats_api.py` 全部 13 个路由**连 `@login_required` 都没有**（无 `before_request` 兜底，`server.py` 也无全局鉴权钩子） | **P0** | `grep login_required\|require_permission meta/api/stats_api.py` = 0 命中 |
| G2 | 两个分析入口都**没有 BO 权限码校验**（`/analytics` 只有 `@login_required`） | **P0** | `special_routes_api.py:748`；平台既有约定见 `manage_api.py:279` |
| G3 | 两个入口都**没有租户谓词**（`apply_tenant_scope` 未调用） | **P0** | 引擎生成 SQL 只有 `WHERE 1=1` + 过滤条件 |
| G4 | OLAP 缓存键 = `(object_type, dimensions, measures, filters, order_by, limit)`，**不含租户/用户** | **P0（串租户）** | `analytical_engine.py:161/180`；加租户后不改键会直接返回他人数据 |
| G5 | `/stats/olap` 强制「至少一个维度」，**拿不到合计** | P1 | `stats_api.py:299` |
| G6 | `limit` 无默认值、无上限（全表可拉回） | P1 | 请求原样透传 |
| G7 | SQL 异常被吞成空数组（页面显示「无数据」而不是报错） | P1 | 引擎 `except` 分支 |
| G8 | 视图无 `bucket` / `aging_bucket` / `supplier_name` 等画像列，服务侧 Python 派生无法参与前端筛选与下钻 | P1 | `supplier_uninvoiced_service.py:293` |
| G9 | 无聚合导出、无通用组件 | P2 | 前端 0 消费方 |
| G10 | OLAP 过滤只支持「键 = 标量」（隐式 `eq`），**无法表达区间 / 集合 / 关键字 / 运行期参数**；台账页的日期区间、桶多选、关键字、基准日（`as_of`）均无法下推 | **P1（M3 阻塞）** | M3 规划时核对 `analytical_engine._apply_filters` 仅等值分支 |

---

## 4. 设计决策

### D1：主路径选 OLAP（`/stats/olap/*`），不选 `/analytics/<bo>`

| 判据 | `/stats/olap` | `/analytics` |
|---|---|---|
| 建模来源 | YAML `analytical_model`（声明式） | BO 字段列表（隐式） |
| 维度 join | `join_path` 支持 | 不支持 |
| 层级 / 下钻 / 上卷 | 已实现 | 无 |
| 缓存 | 有 | 无 |
| 复用成本 | 补合计 + 加固 | 需从零补 join/层级/下钻 |

→ 组件只调 OLAP 族接口；`/analytics` 保留（有内部调用者），但**同等加固**（同一 helper），并在响应头标注 `X-Analytics-Legacy: 1`，后续评估下线。

### D2：职责三分

- **视图**负责「行」：把多源 UNION、余量算术（`open_qty`/`open_amount`）留在 SQL 视图里，保证明细与聚合**同源同口径**（头部产品共性规律之一）。
- **模型**只声明「哪些列可以怎么聚合」：measures/dimensions/format，不含任何 SQL。
- **前端**只做「取值 + 排版 + 交互」：合计用小计请求拼装，不做金额再运算（避免浮点二次累计与币种混加）。

### D3：合计 = 一次无维度请求

不引 `GROUPING SETS`（SQLite 不支持）。放开「空 dimensions → 单行聚合」，与 Odoo pivot 的 total、Salesforce 的 grand total 同口径。

### D4：小计 = 维度前缀请求，请求数 ≤ n+1

`dimensions=[A,B,C]` 时前端发 4 次：`[]`、`[A]`、`[A,B]`、`[A,B,C]`。次数上界 = 维度数 + 1（默认 3 维 → ≤4 次），并发发出，任一失败则整块降级为错误态（不展示半截数据）。

### D5：聚合结果导出在前端做

后端 CSV 导出已有 `/api/v1/export`（按 BO 字段导出明细）与台账专用 `/export`；**聚合结果的 CSV 由前端把已渲染的结果集转 Blob**（UTF-8 BOM），不新增后端端点。先例：Odoo pivot 导出、Salesforce 报表导出都在结果层做。

### D6：账龄等「派生维度」的落点

优先级：① 视图加列（需迁移）→ ② 模型 `dimensions` 指向已有列 → ③ 前端客户端派生（仅用于展示，不参与服务端过滤）。
MVP 只用已有列；`aging_bucket`/`bucket` 是否进视图见 §12 OQ-1。

---

## 5. YAML 契约

### 5.1 `analytical_model`（既有键，本期只增加可选字段）

```yaml
analytical_model:
  enabled: true
  fact:
    table: v_supplier_uninvoiced_open_line     # v416 分析口径视图（零余量行已过滤）
    alias: f
    measures:
      - id: open_amount
        field: f.open_amount
        aggregation: sum                  # sum|avg|count|min|max
        display_name: 未开票金额
        format: '#,##0.00'
      - id: open_qty
        field: f.open_qty
        aggregation: sum
        display_name: 未开票余量
        format: '#,##0.###'
      - id: line_count
        field: f.source_line_id
        aggregation: count
        display_name: 行数
        format: '#,##0'
  dimensions:
    - id: basis
      field: f.basis
      display_name: 口径
      hierarchy_level: 1
    - id: bucket
      field: f.bucket                 # 若视图无此列 → 见 OQ-1
      display_name: 桶
      hierarchy_level: 2
      parent_dimension: basis         # 新增（可选）：下钻父子关系
    - id: supplier_account_id
      field: f.supplier_account_id
      display_name: 供应商
      hierarchy_level: 3
      join_path:                      # 既有的星型 join，本对象可不填
        - table: supplier_accounts sa
          from: supplier_account_id
          to: id
```

新增可选键（只这两个，不扩 DSL）：

| 键 | 位置 | 语义 | 缺省 |
|---|---|---|---|
| `parent_dimension` | dimension | 下钻/上卷的父维度 id，必须出现在同一 `dimensions` 列表 | `null`（按 `hierarchy_level` 排序） |
| `format` | measure | 前端数字格式串（`#,##0.00` 等），仅展示 | 原样输出 |

### 5.2 `ui_view_config.analytics_board`（新块，最小集）

```yaml
ui_view_config:
  analytics_board:
    title: 未开票台账分析
    default_dimensions: [basis, bucket]     # 首屏分组顺序（≤3）
    default_measures: [open_amount, open_qty]
    kpis: [open_amount, open_qty, line_count]   # 卡片区，最多 4 个
    chart: bar                              # bar|line|none
    export_filename: 未开票台账汇总
```

约束：`kpis` / `default_measures` 必须引用 `analytical_model.measures[].id`；`default_dimensions` 必须引用 `dimensions[].id`；否则**加载期 lint 报错**（不静默降级）。

### 5.3 示例文件（D3 落地形态）

`meta/schemas/supplier_uninvoiced_open_line.yaml`（`table_name` 指向 v416 分析口径视图）：

```yaml
id: supplier_uninvoiced_open_line
name: 未开票台账分析
table_name: v_supplier_uninvoiced_open_line
object_type: view                  # 只读，写请求由 READ_ONLY_VIEW 拒绝
display_name_field: source_doc_no
description: 采购待开票余量行投影（PO 计划 / 收货 / 寄售三源 UNION）
import_export:
  import_enabled: false
  export_enabled: false            # 明细导出走 /api/v1/supplier_uninvoiced/export
  auto_crud: false
fields:                            # view BO 必须显式声明
  - id: source_object
    name: 来源类型
    type: string
  - id: source_doc_no
    name: 来源单据
    type: string
  - id: basis
    name: 口径
    type: string
  - id: supplier_account_id
    name: 供应商
    type: integer
  - id: currency_code
    name: 币种
    type: string
  - id: open_qty
    name: 未开票余量
    type: decimal
  - id: open_amount
    name: 未开票金额
    type: decimal
  - id: accrual_eligible
    name: 可计提
    type: integer
  - id: tenant_id
    name: 租户
    type: integer
# …其余列按 v412 视图实际列补齐；列名以视图为准，禁止臆造
analytical_model: …                # 见 5.1
ui_view_config:
  skip_auto_menu: true             # 不新增菜单，入口挂在台账页
  analytics_board: …               # 见 5.2
```

> 注意：`fields` 必须与 `v412` 视图真实列一一对应；`bucket` / `aging_bucket` 目前是服务侧派生（G8），未进视图前**不得**写进 `fields`，否则 lint 通过但运行期 500。

---

## 6. API 契约（在既有端点上加固，不新增路由）

### 6.1 统一准入 helper

新增 `meta/api/analytics_guard.py`（唯一实现，两处入口共用）：

```python
resolve_analytics_access(object_type, action='read')
  → (meta_obj | None, tenant_id, error_response | None)
```

规则（按顺序）：

1. `registry.get(object_type)` 不存在 → `404 ANALYTICS_OBJECT_NOT_FOUND`。
2. `meta_obj.authorization.check is True` → 取 `permissions[action]`，`permission_gate.evaluate_code(user, code)` 不过 → `403 ANALYTICS_FORBIDDEN`。
3. `authorization.check` 非真 → **维持** `@login_required` 但不静默放行：写 `WARNING analytics.no_permission_code` 审计日志（按对象聚合，每进程每对象一条）。
4. 取 `tenant_id`：`g.current_user.org_id` → 缺失 → `403 ANALYTICS_TENANT_UNSAFE`。
5. 事实表无 `tenant_id` 列（`has_tenant_column` 判定）→ `403 ANALYTICS_TENANT_UNSAFE`（**fail-closed**）。

所有 OLAP 路由（`/stats/olap*`、`/stats/model*`、`/stats/cache*`）加 `@login_required`；`/stats/cache/invalidate` 额外要求 `is_admin()`。

### 6.2 请求 / 响应

**`POST /api/v1/stats/olap/<object_type>`**

```jsonc
// 请求（在既有字段上放宽 dimensions 可为空）
{
  "dimensions": ["basis", "bucket"],      // [] = 合计
  "measures": ["open_amount", "open_qty"],
  "filters": { "currency_code": "CNY" },  // 键必须命中 dimension id
  "order_by": ["-open_amount"],           // 可选，前缀 "-" 表示 desc
  "limit": 200,
  "use_cache": true
}
// 响应 { success: true, data: { rows, row_count, truncated, total, elapsed_ms, cache_hit } }
```

变更点：

| 项 | 现状 | 目标 |
|---|---|---|
| `dimensions` | 空数组报错 | 空数组 = 合计，正常返回单行 |
| `limit` | 无默认无上限 | 默认 `500`；`>5000` → `400 ANALYTICS_LIMIT_EXCEEDED`；结果截断时 `truncated: true` |
| 维度数 | 不限 | `>3` → `400 ANALYTICS_TOO_MANY_DIMENSIONS` |
| 响应 | 裸数组 | 统一 `success/data` 信封（前端不用两套解析） |
| 失败 | 返回 `[]` | 抛错 → `500 ANALYTICS_QUERY_FAILED`（含 `trace_id`，不回显 SQL） |

**filters 文法（M3-T0 扩展，方案 A）**

```jsonc
{
  "filters": {
    "basis": "po",                                        // 标量 = eq
    "currency_code": {"in": ["CNY", "USD"]},              // 集合
    "ledger_date": {"gte": "2026-11-01", "lte": "2026-11-30"},
    "bucket": {"in": ["ordered_unreceived"]},
    "search": "PO-0001",                                  // 仅声明 search_columns 的对象可用
    "as_of": "2026-11-30"                                 // 运行期参数（runtime_params）
  }
}
```

| 项 | 规则 |
|---|---|
| 算子白名单 | `eq` / `in` / `gte` / `lte` / `contains` |
| 算子声明 | 每个维度在 YAML `filter_ops` 显式声明（默认 `[eq]`）；请求算子未声明 → `400 ANALYTICS_INVALID_FIELD`，未知算子同样 400 |
| `in` | 非空数组，元素为标量，最多 200 个 |
| `contains` | 非空字符串，≤100 字符；生成 `CAST(col AS TEXT) LIKE ? ESCAPE '\'` |
| `search` | 模型级 `search_columns` 声明的列做 OR-LIKE（同样 `ESCAPE '\'`）；未声明 `search_columns` 时传 `search` → 400 |
| `as_of` | `YYYY-MM-DD`；维度 / 度量表达式用 `@as_of` 占位，展开为参数占位符（SELECT → WHERE → GROUP BY → ORDER BY，参数按出现顺序追加）；缺省 = 当天 |
| 未知键 | 400（allowed = dimensions ∪ `version_id` ∪ runtime_params ∪ [`search`]） |

**`GET /api/v1/stats/model/<object_type>`**：补 `tenant_id` 与权限校验；响应中 measures/dimensions 带 `display_name` / `format` / `hierarchy_level` / `parent_dimension`，前端据此渲染（**前端不硬编码任何列名**）。

**`POST .../drill-down`、`.../roll-up`、`.../dimensions/<id>/members`**：鉴权同 §6.1；`limit` 上限同 6.2。

### 6.3 缓存（G4）

- 缓存键 **追加** `tenant_id` 与 `model_version`（YAML mtime 或 registry revision）。
- `use_cache=false` 时既不算命中也不写入。
- `invalidate(object_type, tenant_id=None)`：不带 tenant 时仅清当前租户。

### 6.4 租户谓词落地

```python
sql, params = engine.build_star_query(meta_obj, dimensions, measures, filters)
sql, params = apply_tenant_scope(sql, params, fact_table, tenant_id=tenant_id, data_source=ds)
```

`apply_tenant_scope` 只在「表属于租户表 + 有 `tenant_id` 列 + SQL 未出现租户字面量」时插入谓词；因此 §6.1 第 5 步的 **fail-closed 判定必须前置**，不能依赖它静默跳过。

### 6.5 错误码表

| `error_code` | HTTP | 触发 |
|---|---|---|
| `ANALYTICS_OBJECT_NOT_FOUND` | 404 | object_type 未注册 |
| `ANALYTICS_MODEL_DISABLED` | 409 | `analytical_model.enabled != true` |
| `ANALYTICS_FORBIDDEN` | 403 | 权限码不过 |
| `ANALYTICS_TENANT_UNSAFE` | 403 | 无租户上下文 / 事实表无租户列 |
| `ANALYTICS_INVALID_FIELD` | 400 | 维度/度量/过滤键不在模型中 |
| `ANALYTICS_TOO_MANY_DIMENSIONS` | 400 | 维度数 > 3 |
| `ANALYTICS_LIMIT_EXCEEDED` | 400 | limit > 5000 |
| `ANALYTICS_QUERY_FAILED` | 500 | SQL 执行失败（含 trace_id） |
| `ANALYTICS_TIMEOUT` | 504 | 单查询 > 10s |

---

## 7. 组件契约 `AnalyticsBoard.vue`

**文件**：`src/components/analytics/AnalyticsBoard.vue`（视图）+ `src/services/analyticsService.js`（`getModel` / `queryOlap` / `drillDown` / `rollUp` / `getMembers`）。

### 7.1 Props

```js
{
  objectType: String,        // 必填
  filters: Object,           // v-model:filter，键 = dimension id
  dimensions: Array,         // 受控；缺省取 analytics_board.default_dimensions
  measures: Array,           // 受控；缺省取 analytics_board.default_measures
  showKpis: { type: Boolean, default: true },
  chartType: String,         // bar|line|none；缺省取配置
  pageSize: { type: Number, default: 100 },
  exportFilename: String,
  drillTo: Function,         // (row, dimension) => RouteLocationRaw | null
  readOnly: { type: Boolean, default: false }
}
```

### 7.2 事件

| 事件 | 载荷 | 用途 |
|---|---|---|
| `update:filters` | `Object` | v-model |
| `drill` | `{ dimension, value, row }` | 宿主未提供 `drillTo` 时由宿主决定跳转 |
| `row-click` | `row` | 明细抽屉 |
| `error` | `{ code, message, traceId }` | 宿主统一 toast |

### 7.3 状态机

`loading → ready | empty | error`；切换筛选/维度时保持旧数据 + `refreshing` 遮罩（避免闪白）。**四态都要有 UI**，空态必须区分「无数据」与「被过滤光」（用合计请求判断）。

### 7.4 请求预算

| 场景 | 请求数 |
|---|---|
| 首屏（含 KPI 与合计） | `维度数 + 1`（含空维度合计） |
| KPI 由合计请求派生 → | 不额外请求（`kpis ⊆ measures`） |
| 展开/下钻一级 | +1 |
| 导出 | 0（复用已加载结果） |
| 上限 | **`维度数 + 2`**，超出即视为组件缺陷（单测断言） |

### 7.5 渲染

- KPI 卡片：读合计行，按 `format` 格式化；金额类**按币种分组展示**，不做跨币种求和（沿用台账 F12 约定）。
- 分组表：维度列 + 度量列 + 小计行（层级前缀结果插入，缩进一级，默认展开一层）。
- 图表：`echarts` 柱/线，取当前维度第一级的 top-N（`pageSize` 截断，展示 `truncated` 提示）。
- 导出：当前结果集（含小计行、不含合计行）→ CSV，UTF-8 BOM，文件名 `{export_filename}_{YYYYMMDD}.csv`。

### 7.6 下钻

单元格点击 → 若 `drillTo` 返回路由则 `router.push`；否则 `emit('drill')`。**组件不拼 URL**（菜单路径由菜单注册决定，不存在固定 `/list/<bo>` 静态路由）。

---

## 8. 与台账页的关系（M3）

保留现有页面外壳（筛选区 + 自定义 `mode-drift` 面板 + `/list`、`/export` 调用），替换其中两块：

| 区块 | 现状 | 目标（M3 实际落地） |
|---|---|---|
| KPI 卡片 | `totals` 来自 `/list` 响应 | OLAP 查询：维度 `supplier_account_id × currency_code`，度量与 `/list.metrics` 逐字段同口径 |
| 合计块 | `totals` 来自 `/list` 响应 | OLAP 查询：维度 `basis × bucket × currency_code`，与 `/list.totals` 逐字段一致 |
| 明细列表 | `/list` 分页 | 不变（本轮不引入 `AnalyticsTable` 维度切换） |
| 明细导出 | `/export`（本轮已实现） | 不变 |
| `mode-drift` 面板 | 自定义端点 | 不变（非聚合语义，不塞进模型） |

原则：**明细走列表接口，聚合走分析接口，两者同源**（明细读基视图 `v_supplier_uninvoiced_line`，聚合读 v416 分析口径视图 `v_supplier_uninvoiced_open_line`；后者在前者之上过滤零余量行）。

> M3 范围裁剪：`AnalyticsBoard` 保持为通用组件（M1 产出），台账页本轮只消费其「KPI / 合计」能力对应的 OLAP 请求，**明细与导出保持原路径**；`include_inactive=false` 时以 `/list.mode_summary[].active_basis` 作为 `basis=…` 过滤下推，保证与列表同口径。分组透视（维度切换 + 小计）留待后续按需启用。

---

## 9. 测试计划

### 9.1 后端（`meta/tests/api/test_stats_api.py` 扩展 + 新 `test_analytics_guard.py`）

| 用例 | 断言 |
|---|---|
| 未登录访问 `/stats/olap/*` | 401 |
| 无权限码访问（`authorization.check=true` 的 BO） | 403 `ANALYTICS_FORBIDDEN` |
| 跨租户读取 | 只返回当前租户行（造 2 租户数据） |
| 事实表无 `tenant_id` | 403 `ANALYTICS_TENANT_UNSAFE` |
| `dimensions: []` | 200，`rows.length == 1`，数值 = 分组结果之和 |
| `limit: 99999` | 400 `ANALYTICS_LIMIT_EXCEEDED` |
| 4 个维度 | 400 `ANALYTICS_TOO_MANY_DIMENSIONS` |
| 模型不存在的字段 | 400 `ANALYTICS_INVALID_FIELD` |
| 相同查询不同租户 | 命中各自缓存（`cache_hit` 各为 true，数据不串） |
| SQL 失败 | 500 `ANALYTICS_QUERY_FAILED`（非空数组） |
| 视图 BO 写请求 | `READ_ONLY_VIEW` 拒绝（复用既有护栏测试） |
| 台账对账（M3-T3） | `AnalyticalEngine` 的 `metrics/totals` 与 `SupplierUninvoicedService.list()` 逐字段差值 = 0；覆盖默认 `as_of`、历史 `as_of`（90+ 漂移）、桶 / 关键字 / 账龄过滤、`include_inactive=false`（`basis=active_basis`） |

### 9.2 前端

- 组件单测（Vitest + MSW）：四态渲染、KPI 取合计、小计插入、请求数 = 维度数+1、CSV 导出内容含 BOM。
- 台账页映射单测（M4 降级）：`toKpiRow` / `toTotalRow` / `analyticsFilters` 抽为可导出纯函数 + Vitest，覆盖后端对账覆盖不到的字段拼写与过滤下推。
- 手工冒烟（M4，1 次）：台账页 KPI / 合计与 `/list` 同筛选数值一致 → 导出 CSV 行数 = 表体行数 + 表头。（2026-12-01 已完成，结果见 §9.4）
  - **M3 范围裁剪**：本轮未在台账页引入 `AnalyticsTable` 维度切换，原「切维度 → 小计出现」用例不适用；数值一致性由服务级对账（§9.1 台账对账）覆盖，CSV 行数由既有导出用例断言。全栈浏览器 E2E 不再作为验收项（`tests/e2e/` 仅 1 个无关用例、无台账种子，成本高于收益）。

### 9.3 门禁

`sync_schema --check`（新 YAML）、`declaration_gate`、`schema_lint`；台账既有 API 测试全绿（含本轮 `/export` 3 例）。

### 9.4 执行记录（M3 / M4-T0，2026-12-01）

| 项 | 结果 |
|---|---|
| M3-T3 对账 | `meta/tests/service/test_supplier_uninvoiced_metrics.py` 新增 5 例 OLAP 对账：默认 `as_of`、历史 `as_of`（90+ 漂移）、桶 + 关键字、账龄过滤、`include_inactive=false`（`basis=active_basis`）；`metrics` / `totals` 逐字段差值 = 0。另保留 KPI 分组、草稿行/合计组数 2 例 |
| M4-T0 口径 | v417 拆分 `org_id`（基视图组织语义）与 `tenant_id`（源单据真实租户）；引擎租户谓词命中真实租户列，组织筛选仍由 `filters.org_id` 下推，两者不再互相覆盖 |
| M4-T0 回归 | `test_olap_scopes_by_real_tenant_not_org`：tenant=1/org=10 与 tenant=2/org=20 各返回 1 行，交叉 tenant=1/org=20 为 `[]`；迁移测试 9 例（33 列含 `org_id`、YAML↔v417 同源、org/tenant 分离、零余量过滤、bucket/aging、幂等/verify/rollback）全绿；metrics 15 例全绿 |
| 门禁 | `sync_schema --check --against snapshot` exit 0；`gen_tenant_tables --check` exit 0（分析视图仍在租户域）；`schema_lint` LINT-1–7 全绿；`declaration_gate` 仅剩非本域 `customer_invoice_line` / `sales_*` 的 `field_freezes` 4 条，`migration_registry` 仅剩 WMS 未登记指纹，均非本变更引入 |
| M4-T1 | `supplier_uninvoiced_service.list()` 的 `metrics` / `totals` 保留为 API 契约与 M3-T3 对账 oracle，并在返回处注明保留原因；无删除改动，metrics 15 例继续绿 |
| M4-T3 | 抽出 `src/views/Purchase/supplierUninvoicedLedgerModel.js`（`round6` / `activeBasisOf` / `analyticsFilters` / `toKpiRow` / `toTotalRow`），页面改为 import；`src/views/Purchase/__tests__/supplierUninvoicedLedgerModel.spec.js` 8 例全绿（过滤文法 / include_inactive / 空筛选 / KPI 与合计映射 / 数值归一） |
| 台账 API | 依赖模块落地后补跑 `test_supplier_uninvoiced_api.py` **10 例全绿**（含 `/export` 3 例），关闭台账 spec §7.9 待补测项 |
| M4-T3 冒烟 | 浏览器真实页面（PlaywrightCLI，headless）打开 `/purchase/supplier-uninvoiced-ledger`，UI 选组织「上海用友YonBIP有限公司」+ 供应商「突突突」+ 日期区间 2000-01-01~2030-12-31 → 查询：KPI `#4 CNY 6 行 / 未开票金额 3,000.00 / 可计提 0.00 / 90+ 6 行 / 3,000.00`，合计 `订单 · 已订购未开票（仅催票）· CNY 6 行 / 数量 30 / 金额 3,000.00`，表体 6 行；与同筛选 `/list`（metrics 6/3000、totals 6/30/3000）及 OLAP 两查询逐项一致；`/export` CSV 7 行 = 6 行 + 表头；无前端运行时错误 |
| 冒烟环境 | 开发库 `meta/architecture.db` 落后 52 个待执行迁移（含 v405/v412/v416/v417），直接冒烟会因视图不存在失败；故复制为 `.runtime/smoke-417.db` 并在副本上执行待应用迁移，后端以 `SQLITE_DB_PATH` 指向副本启动，**共享开发库未改动**。另因非本域 `customer_invoice_line.yaml` / `sales_*` 的 `field_freezes` 4 条导致启动自检失败，临时用 `DECLARATION_GATE_ON_START=0` 应急开关（未修改他人文件） |
| 提交 | `8245e53e`（v417 + YAML + 夹具 + 两个测试文件） |

---

## 10. 里程碑

| 里程碑 | 内容 | 验收 |
|---|---|---|
| **M0 后端加固** | §6.1–§6.5 全部；`analytics_guard.py`；`limit`/维度数/合计/错误码/缓存键；`/analytics` 同源加固 | §9.1 全绿；两个入口对未登录、越权、跨租户均 4xx |
| **M1 组件** | `analyticsService.js` + `AnalyticsBoard.vue`（KPI/分组/小计/图表/导出/四态） | §9.2 组件单测绿；可挂任意已有 `analytical_model` 的对象 |
| **M2 台账模型** | `supplier_uninvoiced_open_line.yaml`（view BO + 模型 + board 配置）；**v416 新建分析口径视图**（零余量过滤 + `bucket` / `aging_days` / `aging_bucket`，不动基视图） | `sync_schema --check` + lint 通过；`/stats/model/supplier_uninvoiced_open_line` 返回正确 measures/dimensions |
| **M3 接入** | 扩展 OLAP 过滤契约（M3-T0）；台账页 KPI / 合计改由 OLAP 两查询驱动；明细与导出不动 | 页面数值与改造前逐项一致（M3-T3 对账 5 组差值 = 0，含历史 `as_of`）；导出行为不变 |
| **M4 收口** | P0 租户/组织口径验证与修复、文档回填、前端纯函数单测、门禁 | 口径回归绿（OLAP 非空 ⟺ `/list` 非空）；§9 全绿 |

依赖顺序：M0 → M1 → M2 → M3 → M4（M1 可与 M0 并行开发，但联调需 M0 完成）。

---

## 11. 风险与回退

| 风险 | 影响 | 处置 |
|---|---|---|
| 加固后既有内部调用方（若有）被打断 | 500/403 | M0 上线前先查 `/analytics`、`/stats/*` 的调用日志；保留 `AUTH_ENABLED=false` 本地豁免（与全平台一致） |
| 缓存键变更后首轮全 miss | 首屏变慢 | 属预期一次性；`/stats/cache` 可观测 |
| 视图列名与 YAML `fields` 漂移 | 运行期 500 | M2 加一致性测试：`fields[].id ⊆ PRAGMA table_info(v_...)` |
| 前端多次请求放大 | 慢网下抖动 | 请求并行 + `refreshing` 遮罩 + 失败整块降级 |
| 新建分析口径视图（`v416`） | 排期风险 | 与 M2 同批，只加视图、不动基表；回滚 = `DROP VIEW`，基视图与明细接口不受影响 |
| 回退 | — | 每个里程碑独立可回退：M3 之前台账页未改；M0 可按路由维度关掉新校验（不改契约） |

---

## 12. 待决项（结论 + 头部产品依据）

| 编号 | 问题 | 结论（定稿建议） | 头部产品依据 |
|---|---|---|---|
| OQ-1 | `bucket` / `aging_bucket` 进视图还是前端派生？ | **进视图**（`v414` 加计算列），不改基表。账龄桶要参与服务端筛选、下钻与合计口径，必须与明细同源；只有纯展示短标签才允许前端派生。落地前先核对 `v412` 是否已含 `bucket`，有则免迁移 | Odoo 的 pivot `group by` **只接受落库字段**（`store=True` 的计算字段才行，非存储计算字段不可分组）；Power BI 维度只能来自语义模型字段；Salesforce 的 bucket field 虽是报表层派生，但有条数硬上限（5 个/报表、20 桶、250 源值）且不改变底层明细口径，不适合承载账龄这类账务语义 |
| OQ-2 | `authorization.check=false` 的对象怎么办？ | **改为严格：非管理员一律 403** + 审计日志 + 季度清理清单。前置条件已具备：`src/` 内分析接口 0 消费者，不存在破坏面 | Odoo 的 **access rights 是模型/操作级 default-deny**（无授权即拒绝），只有 record rules 才是 default-allow；我们不应把「无权限码」当成放行理由 |
| OQ-3 | 是否允许前端任意传 `dimensions`？ | **白名单**：只接受 `analytical_model.dimensions[].id`，且 ≤3 维；`default_dimensions` 仅决定首屏顺序 | SAP Fiori ALP 只消费 CDS 注解暴露的 dimensions/measures（注解即白名单）；Power BI 字段窗格限于语义模型；Odoo 也是「字段可分组」的模型级约束 |
| OQ-4 | 聚合导出是否含合计行？ | **不含**。CSV 平铺「维度 + 度量」，小计/合计不写入；需要带层级布局时另走 xlsx「当前布局」导出（二期） | Power BI 官方明确：**CSV 导出不包含任何小计或总计行**；Salesforce 把「明细导出」与「格式化导出（含分组/汇总）」拆成两条路径；Odoo pivot 的下载是 xlsx（保留透视结构），说明「带层级」属于另一种格式而非 CSV |
| OQ-5 | `/analytics/<bo>` 何时下线？ | **标记 legacy，本 Spec 内不下线**：响应加 `Deprecation: true` + `Sunset: <日期>` + `X-Analytics-Legacy: 1`；连续两个季度零调用后删除 | IETF 的 `Deprecation` / `Sunset`（RFC 9745 / RFC 8594）就是为「先宣告、后关停」设计的，避免直接断流 |
| OQ-6 | 台账页是否整体改元数据列表页？ | **本期不做**。设立项门槛：M3 完成后页面剩余自定义代码 >150 行、且同类页面 ≥3 个时才立项；否则元数据化收益低于维护成本 | Odoo 的 list/pivot 全元数据化收益来自「零代码新增报表」；我们已用「view BO + 通用组件」拿到大部分收益，再改列表页属边际优化 |

### 12.1 检索证据（2026-11-30）

- Odoo 记录规则 default-allow / 访问权限 default-deny：[Security in Odoo](https://www.odoo.com/documentation/19.0/developer/reference/backend/security.html)
- Odoo 计算字段默认不落库、`store=True` 才能搜索/分组：[ORM API](https://www.odoo.com/documentation/17.0/developer/reference/backend/orm.html)、[group by computed field 讨论](https://www.odoo.com/ca_ES/forum/ajuda-1/odoo-13-ce-group-by-computed-field-189846)
- Odoo pivot 下载为 xlsx（保留透视结构）：[Reporting](https://www.odoo.com/documentation/17.0/zh_CN/applications/essentials/reporting.html)
- Salesforce 报表元数据中的 bucket 字段类型：[Report (Metadata API)](https://developer.salesforce.com/docs/atlas.en-us.238.0.api_meta.meta/api_meta/meta_report.htm)；桶数量上限（第三方整理）：[Bucketing in Salesforce](https://salesforcedictionary.com/terms/bucketing)
- Salesforce 明细导出 vs 格式化导出：[Export Salesforce Report to Excel](https://sfdcdevelopers.com/2026/05/06/export-salesforce-report-to-excel/)
- Power BI CSV 导出不含小计/总计：[Export data from a Power BI visualization](https://learn.microsoft.com/en-us/power-bi/visuals/power-bi-visualization-export-data)
- SAP `PresentationVariant` 的 `Total` 属性决定哪些度量出合计（合计是**声明**出来的）：[Table Groupings](https://sapui5.hana.ondemand.com/sdk/docs/topics/d344c5aa5c81483482dbbed5b3abb142.html)
- SAP Fiori ALP 的图表/表格配置与下钻状态：[Analytical List Page](https://experience.sap.com/fiori-design-web/v1-120/analytical-list-page/)
- 弃用与关停响应头：[RFC 8594 Sunset](https://datatracker.ietf.org/doc/rfc8594/)、[RFC 9745 Deprecation](https://ftp.nic.ad.jp/rfc/rfc9745.pdf)

---

## 13. 实施任务清单

> 粒度：一个任务 = 一次可独立提交的改动（≤1 天）。每项都给「验证命令」，不写「完成」这种无法验收的措辞。
> 标 **[P]** 的任务之间无依赖，可并行；标 **[S]** 的必须串行。

### M0 后端加固（P0，先做）

| 任务 | 改动 | 验证 |
|---|---|---|
| M0-T1 **[S]** | 新建 `meta/api/analytics_guard.py`：`resolve_analytics_access(object_type, action)` → `(meta_obj, tenant_id, err)`；错误码常量集中在 `meta/core/analytics_errors.py`；审计 `WARNING analytics.no_permission_code`（每进程每对象一条） | `meta/tests/api/test_analytics_guard.py` 单测（不存在/无码/无租户/无租户列 四路径） |
| M0-T2 **[S]** 依赖 T1 | `stats_api.py` 6 组路由加 `@login_required` + guard；`/stats/cache*` 加 `is_admin()`；统一 `success/data` 信封 | 未登录 401；越权 403；`test_stats_api.py` 改造后全绿 |
| M0-T3 **[P]** 依赖 T1 | `special_routes_api.py:748` `/analytics/<bo>` 复用 guard；响应加 `Deprecation: true` / `Sunset: <日期>` / `X-Analytics-Legacy: 1` | 401/403 用例；头存在断言 |
| M0-T4 **[S]** | `analytical_engine.py`：`build_star_query` 之后统一 `apply_tenant_scope(sql, params, fact_table, tenant_id, ds)`；缓存键追加 `tenant_id` + `model_version`；`invalidate(object_type, tenant_id=None)` | 双租户同查询的 `cache_hit` 独立、数据不串 |
| M0-T5 **[P]** | 放开空 `dimensions`（= 合计）；`limit` 默认 500、上限 5000；维度 ≤3；`truncated`、`elapsed_ms`、`trace_id` | 合计行 = 各分组之和（造数断言）；`limit: 99999` → 400 |
| M0-T6 **[P]** | SQL 异常不再吞成 `[]`：`ANALYTICS_QUERY_FAILED` + trace_id；单查询 >10s → `ANALYTICS_TIMEOUT` | 故障注入用例（临时改表名） |
| M0-T7 **[P]** | 分析事实表进租户域：`v_supplier_uninvoiced_open_line` 必须出现在 `TENANT_SCOPED_TABLES`（见 §14-R2） | `gen_tenant_tables --check`；断言 `is_tenant_scoped('v_supplier_uninvoiced_open_line')` |

### M1 通用组件

| 任务 | 改动 | 验证 |
|---|---|---|
| M1-T1 | `src/services/analyticsService.js`：`getModel` / `queryOlap` / `drillDown` / `rollUp` / `getMembers`；错误归一成 `{code,message,traceId}` | 单测（MSW 模拟 4 类响应） |
| M1-T2 | `src/components/analytics/AnalyticsBoard.vue`：加载模型 → 编排 `维度数+1` 个请求 → 组装小计行 | 请求数断言（spy 调用次数 = 维度数+1） |
| M1-T3 | `AnalyticsKpi.vue`（卡片，读合计行）与 `AnalyticsTable.vue`（分组 + 小计缩进）；`AnalyticsChart.vue`（echarts 柱/线，top-N） | 组件快照 + 空态/错误态渲染 |
| M1-T4 | 导出：结果集 → CSV（UTF-8 BOM，不含合计行），文件名取 `export_filename` | 内容断言（首字节 BOM、行数、无「合计」行） |
| M1-T5 | 下钻：单元格点击 → `drillTo(row, dim)` 有值则 `router.push`，否则 `emit('drill')`；组件不拼 URL | 事件断言 |
| M1-T6 | 四态 + `refreshing` 遮罩；整块失败不展示半截数据 | 失败态用例 |

### M2 台账模型

| 任务 | 改动 | 验证 |
|---|---|---|
| M2-T1 | 新建 `meta/schemas/supplier_uninvoiced_open_line.yaml`：`object_type: view` + `fields`（与视图列一一对应）+ `analytical_model` + `ui_view_config.analytics_board` | `sync_schema --check`、`schema_lint` |
| M2-T2 | `meta/core/yaml_loader.py` 的 `ui_view_config` 解析新增 `analytics_board` 分支并加入未知键白名单（现会在 :4222 一次列全未知键 → 不加会直接加载失败） | 加载成功 + 未知子键仍被拒 |
| M2-T3 | `v416` 迁移：**新建**分析口径视图 `v_supplier_uninvoiced_open_line`（`ABS(open_qty) > 1e-6` + `bucket` / `aging_days` / `aging_bucket`）；基视图 v412 原样不动；回滚 = `DROP VIEW` | 迁移升/降各跑一次；`PRAGMA table_info`；零余量行被过滤而基视图仍保留 |
| M2-T4 | 视图 DDL 单一真源：分析视图 SQL 写入 YAML `view_definition`（迁移内联同一份 `VIEW_SQL`），`scripts/rebuild_tenant_views.py` 的 `VIEWS` 加入该视图（见 §14-R1） | `rebuild_tenant_views.py --check` 无漂移 |
| M2-T5 | 一致性测试 `meta/tests/migrations/test_supplier_uninvoiced_open_line_view.py`：`PRAGMA table_info` == 32 列；`YAML view_definition` 与迁移 `VIEW_SQL` 归一化后相等；bucket/aging 取值与零行过滤 | 故意改一个列名 → 测试红 |
| M2-T6 | `tools/gen_tenant_tables.py` 重新生成 + `--check` | 视图进 `TENANT_SCOPED_TABLES`，不进 `PLATFORM_VIEWS` |

### M3 台账页接入

| 任务 | 改动 | 验证 |
|---|---|---|
| M3-T0 **[S]**（新增，方案 A） | OLAP 过滤契约扩展：`DimensionDef.filter_ops`、模型级 `search_columns` / `runtime_params`（`@as_of`）；guard 按声明算子 / `in` 上限 200 / `search` ≤100 / `as_of` 日期校验；YAML 增 `currency_code` / `org_id` / `ledger_date` / `aging_bucket` 维度与 `amount_missing_count` / `accrual_open_amount` / `draft_row_count` / `aged_90_plus_*` 度量；`declaration_schema` 校验 `filter_ops` / `@name` 声明 | `meta/tests/unit/test_analytical_filters.py` 20 例全绿 |
| M3-T1 | KPI 卡片与合计块改由 2 个 OLAP 查询驱动（`supplier×currency` / `basis×bucket×currency`）；金额 / 数量 / 计数逐项映射 `/list.metrics` / `/list.totals`；失败时不展示旧值 | 与改造前同日期同筛选逐项一致 |
| M3-T2 | 明细列表、`/export`、`mode-drift` 不动；`include_inactive=false` 用 `/list.mode_summary[].active_basis` 作 `basis` 过滤下推；空 `search` / 空桶集合不下推 | eslint 通过；手工核对 |
| M3-T3 | 数值对账用例：改造前后 `metrics` / `totals` 逐字段差异 = 0（默认 + 历史 `as_of` + 桶 / 关键字 / 账龄 / 激活口径共 5 组） | `test_supplier_uninvoiced_metrics.py` 15 例全绿（差异 >0 即失败） |
| M3-T4 | E2E：台账页数值一致 + 导出 CSV 行数 = 表体 + 表头；维度切换用例随 M3 范围裁剪移出（未引入分组表） | 服务级对账已覆盖；浏览器 E2E 归入 M4 |

### M4 收口

| 任务 | 改动 | 验证 |
|---|---|---|
| M4-T0 **[P0]**（新增：租户/组织口径） | 先定口径再改。现状：分析视图把组织当租户（`po.org_id AS tenant_id`，v405/v416），引擎注入 `f.tenant_id = users.tenant_id`（`TENANT_ENFORCE_ENABLED` 默认开），前端又下推 `org_id` 到同一列 → 用户租户 ≠ 所选组织时 KPI/合计静默为空，而 `/list` 正常。验证：`tenant_id=1` 用户选 `org_id≠1` 的组织，同参数对比 `/list` 与 `/stats/olap/supplier_uninvoiced_open_line`。修复按结论三选一：A 组织即租户（用所选 `org_id` 作 `tenant_id` + org 访问校验）；B 视图改用基表真实 `tenant_id` 作隔离列、`org_id` 独立维度（v417 + 漂移测试）；C 该模型豁免通用租户谓词 + API 层单点校验（不推荐） | 新增回归：同筛选下 OLAP 非空 ⟺ `/list` 非空；口径与 §14 R5 对齐（`g.current_user.org_id` vs `users.tenant_id` 二选一定稿） |
| M4-T1 | **取消删除**：`/list` 的 `totals`/`metrics` 保留，作为 API 契约与 M3-T3 对账 oracle（前端已无消费 ≠ 死代码），在 `supplier_uninvoiced_service` 注明保留原因 | 无删除改动；既有对账 14 例继续绿 |
| M4-T2 | 文档回填：台账 spec 新增 §7.10（M3 OLAP 接入 + M4-T0 租户/组织口径记录）；本 spec §9.4 补 M3 对账与 M4-T0 执行结果 | 文档与代码路径一致 |
| M4-T3 | 浏览器 E2E **降级**：`toKpiRow` / `toTotalRow` / `analyticsFilters` 抽为可导出纯函数 + Vitest；浏览器仅保留 1 次手工冒烟（KPI/合计与 `/list` 一致、导出 CSV 行数 = 表体 + 表头） | Vitest 全绿；冒烟记录入 §9 |
| M4-T4 | 门禁全跑：`sync_schema --check`、`gen_tenant_tables --check`、`declaration_gate`、`schema_lint`、`migration_registry` | 本域相关项全绿（`schema_lint` LINT-1–7、`sync_schema --check --against snapshot`、`gen_tenant_tables --check`）；`declaration_gate` 仅剩非本域 `field_freezes` 4 条、`migration_registry` 仅剩 WMS 对象未登记，均记录于 §9.4 |

---

## 14. 单一事实源（SSOT）审视

> 判据：同一事实在系统里只应有一处「可编辑的真源」，其余都是**派生或复制**；复制必须由测试/门禁证明未漂移。
> 结论：**2 处 P0 冲突（R1 视图 DDL、R2 租户名单）必须先解决**，否则 M0 的「租户过滤」会变成假安全。

| # | 事实 | 期望唯一真源 | 当前实际 | 冲突 / 风险 | 处置 | 强制手段 |
|---|---|---|---|---|---|---|
| R1 | 视图 DDL | 多数对象的约定是 YAML `view_definition`（`sync_schema --generate` 产出 `generated_schema.sql`，`rebuild_tenant_views.py` 落到已有库） | 基视图 `v_supplier_uninvoiced_line` 只存在于迁移（v405，v412 又整段复制一遍）；**新增分析口径视图** `v_supplier_uninvoiced_open_line`（v416）以 YAML `view_definition` 为真源，迁移内联同一份 `VIEW_SQL` | 若再写一份不带 YAML 的视图就是第 3 份副本；两边漂移时无人发现 | 分析视图 SQL 写进 `supplier_uninvoiced_open_line.yaml`，迁移逐字复制；视图加入 `rebuild_tenant_views.VIEWS` | 漂移测试：YAML 归一化 SQL == 迁移 `VIEW_SQL`（M2-T5）；基视图不在本次范围，保持 v412 |
| R2 | 哪些表受租户过滤 | YAML 字段声明 → `tools/gen_tenant_tables.py` → `meta/core/tenancy.py` | `apply_tenant_scope` 只在 `table ∈ TENANT_SCOPED_TABLES` 时生效；名单是否含本视图未验证 | **假安全**：视图有 `tenant_id` 列（能过 fail-closed 探针），但不在名单 → 谓词静默不插入 | M0-T7 重新生成并断言；不要手写表名进名单 | `gen_tenant_tables --check` + `is_tenant_scoped()` 单测 |
| R3 | 可聚合的维度/度量 | `analytical_model`（YAML） | 引擎已有读取逻辑；本对象尚未声明 | 前端若自造维度名 → 与模型脱节 | 组件只认 `/stats/model/<bo>` 返回的 id | `ANALYTICS_INVALID_FIELD` 单测 |
| R4 | 权限码 | BO `authorization.permissions[action]` | 分析入口目前无任何校验 | 若在 guard 里硬编码 `'supplier_uninvoiced:read'` 就产生第二真源 | guard 只从 BO 元数据读码，禁止传字符串 | guard 单测（换 BO 即换码） |
| R5 | 租户上下文 | `g.current_user.org_id` | 分析入口未取 | 取别处（如请求体 tenant_id）可被伪造 | guard 唯一取数点；请求体不接受 tenant_id | 传 `tenant_id` 字段 → 被忽略的用例 |
| R6 | 度量口径 | 视图列 `open_qty` / `open_amount` | 服务 `SELECT *` 不重算；Python 里另有 totals 汇总 | 汇总公式存在于 SQL 与 Python 两处（同源列，允许），但**不得**出现第二套算术（如再乘汇率） | 只允许对同列做 `SUM`；禁止二次换算 | M3-T3 对账用例 |
| R7 | 账龄分桶边界 | 目前 `AGING_EDGES=(30,60,90)` 在 `supplier_uninvoiced_service.py` | 分析视图 SQL 里落了 30/60/90 字面量（`aging_days` 为客观值，`aging_bucket` 为派生标签） | 改边界要改两处，必漂移 | 视图同时出 `aging_days`（客观值）与 `aging_bucket`；**用例断言** SQL 中的边界集合 == `AGING_EDGES`、`ZERO_EPS` 一致，漂移即红 | M2-T5 边界/阈值漂移用例 |
| R8 | 看板展示配置 | `ui_view_config.analytics_board` | 尚不存在；组件 props 也有默认值 | 三处默认（YAML / props / 页面）会互相打架 | YAML 为真源；props 仅覆盖；页面**不传**默认 | 组件单测：不传 props 时取 YAML 值 |
| R9 | 聚合入口 | `/stats/olap/*` | `/analytics/<bo>` 仍可用 | 两个入口两套语义，调用方会选错 | 按 OQ-5 标 legacy + Sunset；文档只推 OLAP | 响应头 + 调用计数 |
| R10 | 限额 | 按用途分别定义（`MAX_PAGE_SIZE` 明细分页 / `EXPORT_MAX_ROWS` 导出 / `ANALYTICS_LIMIT_MAX` 聚合） | 分散在三处 | 名字相近易误用；语义不同**不应**强行合并 | 保持独立，命名带用途后缀；集中写进 §6.2 与本表 | code review 检查项 |
| R11 | 错误码 | 按域前缀（`SUPPLIER_UNINVOICED_*` / `ANALYTICS_*`） | 一致 | 无 | 维持前缀制，测试断言 `error_code` 而非文案 | 测试断言 |

**额外发现（需在 M0 一并处理）**

1. `stats_api.py` 无任何鉴权装饰器，且 `server.py` 无全局 `before_request` 兜底 —— 属「无真源」而非「多真源」，按 M0-T2 补齐。
2. `ui_view_config` 解析对未知键是**硬失败**（`yaml_loader.py:4222` 一次列全），所以 `analytics_board` 不是「加个键就行」，必须改解析器（M2-T2）。
3. `v412` 迁移已在文件内整段复制 v405 的 SQL（为保证可独立重放）——这个做法本身合理，但**必须**由 R1 的漂移测试兜底，否则重放与线上会分叉。

---

## 15. 参考

1. 竞品研究：`docs/research/head-products-analytics-board-2026-11-30.md`（SAP Fiori ALP / Odoo pivot / Salesforce Report Builder / Power BI Embedded；六条共性规律；反面教训）。
2. 代码：`meta/core/analytical_engine.py`（星型查询、`drill_down`/`roll_up`、`OlapQueryCache`）。
3. 代码：`meta/api/stats_api.py:281/325/373/418/433/459`（OLAP 路由族，全部无鉴权）。
4. 代码：`meta/api/special_routes_api.py:748`（`/analytics/<object_type>`，仅 `login_required`）。
5. 代码：`meta/core/tenant_sql_guard.py`（`apply_tenant_scope` 的生效条件与参数追加语义）。
6. 先例：`meta/schemas/delivery_ledger.yaml`（view BO）、`meta/schemas/business_object.yaml`（`analytical_model` 全量示例）。
7. 台账：`meta/migrations/v405`、`v412`（视图与 `open_qty`/`open_amount`）、`meta/services/supplier_uninvoiced_service.py`（KPI 口径与币种不可加总约定）。