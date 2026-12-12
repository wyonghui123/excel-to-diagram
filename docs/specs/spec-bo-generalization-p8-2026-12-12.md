# Spec：领域层通用化 P8 —— 收口采用率 + 下沉平台原语

> 日期：2026-12-12｜前序：`spec-bo-generalization-p7-2026-12-12.md`（B0–B5 已提交 22b17aae）
> 状态：执行中（B1 已落地）
> 硬约束（沿用 P5/P6/P7）：数值 / 文案 / 规则码 / 错误码**逐位不变**；不碰在途域（`attendance_*` / `absence_*` / `payroll_*` / `piece_rate*` / `freight_order*` / `work_order*` / `fulfillment_*` / `purchase_order_fulfillment_service.py`）；测试唯一入口 `python d:\filework\test.py --file|--single`（禁 pytest，L1）；只 `git add` 自有文件并 `git commit -- <paths>`；不新建 .md（spec 除外）；禁 `git stash`（L7）。

## 0. 实现契约摘要（执行期只读本节）

| 批次 | 做什么 | 新增/改动 API | 出口条件 |
|---|---|---|---|
| **B1** | 用户上下文包装 + 建单取 id 收口 | `core/action_kernel.created_id(result, error_cls, code, message=...)` | 25 处 `_set_user_context` 定义归零；4 处 `_created_id` 只留一行委托 |
| **B2** | 守卫拦截器 `_effective_data` 合并（**只合 V1**） | `core/interceptors/base.py` 的 `Interceptor.effective_row(context)` | V1/V4 共 5 处逐字副本归零、18 个调用点改 `self.effective_row`；V2/V3 保留并登记原因 |
| **B3** | 探针采用率：`repository_support` 补 `table_exists` | `meta/core/repository_support.table_exists(ds, table)` | 17 处自实现中 9 处同构 → 委托；`load_header` / `require_one` 不新增（证据见实施记录） |
| **B4** | 数据访问原语 `core/data_access.py`（租户作用域查询 + 事务包裹） | `scoped_query(data_source, table, sql, params=None)` / `atomic(data_source)` | 8 处 `_scoped_query` 改委托；3 处本地 `_atomic` 定义归零；租户双口径闸门仍 0 |
| **B5** | 权限栈端口化（不断模块搬家） | `core/pdp/ports.py` 定义 Protocol，`app_builder` 注入 services 实现 | `meta/core` 内 `from meta.services.permission|dimension` = 0（现有 16 条边） |

**明确不做**：转换类本地 helper 的批量替换（B6 候选，先出 lint）；`inline_time` / 单号 / 状态机 / 金额读声明（P7 已判 P8，需产品/时区口径）。

## 1. 定位：从“消灭副本”转为“提高采用率 + 断层级倒挂”

P5–P7 已把四类主干副本（表名 / 租户谓词 / 错误类导入 / 金额回写）收口，剩余缺口两条：

1. **自有单点已存在但采用率极低**：`repository_support` 的 `require_row` / `load_children` / `column_exists` 仅 3 个生产文件在用，而 `_load_lines` 17 处、`_load_order` 16 处、`_table_exists` 17 处仍在各写一份。
2. **层级方向倒挂**：`meta/core` 反向 import `meta/services` 的 permission / dimension / query / manage / display_name 共 **16 条边 / 10 个类 / 9 个模块**，平台层依赖域层。

## 2. B1 实施记录（2026-12-12）

实测（排除 8 个在途域前缀）：

| 项 | 数据 | 处置 |
|---|---|---|
| `_set_user_context` 定义 | 26 处（25 可改 + `freight_order_actions.py` 在途域跳过） | 删除定义，**74 个调用点**改为直接 `inject_user_context()`；无一处使用返回值（Grep `if/and/or/not/return/= _set_user_context(` = 0） |
| `_created_id` 定义 | 4 处，逐字相同但 **3 种错误类/码**（`InternalIsoPairingError`、`ConversionError` ×2、`QuotationConversionError` + `SQ_ERR_...`） | 逻辑下沉 `core/action_kernel.created_id`，类/码/文案由调用方注入；4 处各留一行 `@staticmethod` 委托 |
| 测试侧 | 5 个测试文件用 `monkeypatch.setattr(mod, '_set_user_context', ...)` 隔离用户上下文 | 10 处 patch 目标改为 `inject_user_context`（语义等价：handler 现在直接调用它） |

验证：`compileall meta/services` + `action_kernel` 通过；定向 7 个测试文件 **P=78 / F=0**（requisition 10 + quotation lifecycle 22 + return_order 16 + return_lifecycle 21 + disposition 4 + idempotency 4 + ratchet 1）；`test_context_injection_ratchet` 仍为 0 副本。

## 3. B2 前置更正（上一轮分析的口径修正）

上一轮按“骨架相同”报告 `_effective_data` 9 处逐字相同，**实测为 4 种变体**：

| 变体 | 返回 | 站点数 | 处置 |
|---|---|---|---|
| V1 | `(params 或 merged, context.old_data)` | 4 | 下沉基类 `effective_row(context)` |
| V2 | `(merged, context.object_id or params['id'])` | 3 | 语义不同（回传 object_id），保留并登记 |
| V3 | 只回 `params` / `merged`，无 old | 1 | 保留 |
| V4 | 无 docstring 的 V1 | 1 | 随 V1 合并 |

结论：B2 合并 V1 与 V4 共 **5 处 / 18 个调用点**，不追求“9 处归一”。

### B2 实施记录（2026-12-12）

- helper 落点更正：9 个守卫类均直接继承 `Interceptor`，而非 `ServiceGuardInterceptor`；若放在后者，5 个 V1 类无法继承到。故实现落在 `core/interceptors/base.py` 的 `Interceptor.effective_row`（`@staticmethod`，逐字保留 V1 语义：非 `crud_update` 回 `(params, old_data)`，`crud_update` 回 `(old 合并 params, old_data)`）。
- 归零范围：`purchase_contract`(5) / `purchase_order`(4) / `sales_contract`(3) / `sales_order`(3) / `sales_quotation`(2) 五个守卫的本地 `_effective_data` 删除，18 个 `self._effective_data(context)` 改为 `self.effective_row(context)`。
- 保留：V2（`configuration` / `item_structure` / `territory` 回传 `object_id`）/ V3（`consignment` 只回 data）语义不同，不并入。
- 测试侧无引用（`meta/tests` 内 `_effective_data(` 匹配 0），无需改 patch 目标。
- 验证：`compileall meta/services` + `meta/core/interceptors` 通过；11 个守卫相关测试文件 P=425 / F=3，3 个失败均与本批无关（`test_interceptor_policy_hit_...` 断言 `extra['pc_approval']`，但 `04429477` 审批内核收口后生产代码已无该键写入；`test_sales_order_line_all` 两条状态机用例断言 DB 种子，纯 Python 改动不涉及）。

### B3 实施记录（2026-12-12）

- 实测 `_table_exists` 共 **17 处**（非 15），形态四分：`DataSource.query + sqlite_master`（9）、原生连接/游标 `.execute`（3）、`SELECT 1 FROM`（2）、适配器 `ds.table_exists`（3），另有 2 处特殊（白名单旁路、fail-open）。
- 新增 `repository_support.table_exists(ds, table)`：查 `sqlite_master`（`type IN ('table','view')`，表名**参数化**，替代原 `'SELECT 1 FROM %s'` 字符串拼接）；兼容 `.query`（数据源适配器）与 `.execute`（原生连接/游标）两类入参，探针失败返回 False。
- 委托 9 处：`asset_task` / `production_reporting` / `customer_consignment` / `stock_segment` / `work_execution` / `purchase_order_guard` / `headcount_check` / `permission_migration` / `org_membership_projection`（各自保留方法壳，调用点零改动）。
- 保留 8 处及原因：`invoice_pricing_adapter`（只用适配器 API，不持有 ds）、`pii_backfill`（探测失败 **fail-open=True**，与缺表语义相反）、`org_party_mirror`（**故意**绕过适配器白名单，注释已说明）、`location_resolver`（适配器优先，跨后端回落）、`customer_invoice/lookup_mixin`（PRAGMA + 双重探测）、`change_event_archive` / `skill_service`（原生游标且不吞异常，迁移期需大声失败）、`compliance_record_service`（经 `_tenant_scoped_one` 租户闸门）。
- **不新增** `load_header` / `require_one`：10 处 `_load_header` 的 SELECT 列、租户谓词、缺失时行为（抛域错 / 回 None / 回 {}）各不相同，通用化必须拼接 SQL 片段，违反 `repository_support` 章程（「不拼接业务 SQL 片段」）；15 处 `_one` 中 6 处是游标版、4 处是同构 fail-open（可收敛，但需保留 except+warning，净收益 ≤2 行/处），留作 P9 候选。
- 验证：`compileall meta/services` + `meta/core` 通过；10 个受影响测试文件 P=199 / F=5 + work_execution P=31 / F=10，失败全部为 `sqlite3.OperationalError: no such column`（DB 快照漂移）与 `INV_NEGATIVE_STOCK` 库存种子缺失，**回退本批改动后失败数不变**（对照实验）；`test_layering_contract` 的 3 条 L3↔L4 新边来自 `83116745 feat(fulfillment)`，与本批无关（本批新增 import 仅 9 行 `meta.core.repository_support`）。

## 4. B4 设计要点（数据访问原语）

```python
# meta/core/data_access.py —— 只做“加租户谓词 + 执行 + 回溯取行”，不接管 SQL 拼接
def scoped_query(data_source, table: str, sql: str,
                 params: Optional[Iterable[Any]] = None) -> List[Dict[str, Any]]: ...
@contextmanager
def atomic(data_source): ...
```

约束：`apply_tenant_scope` 判定源仍是 `is_tenant_scoped`（P7-B2 已单口径）；`SELECT *` 保留现状（列声明化属 P9）；异常不吞（维持调用方现有 except 分支）。

**为什么不提供 `query` / `rows` / `one`**（原设计已删）：

- `query`：`ds.query` 本身就是原语，再包一层等于改名，净收益为 0；真正需要平台化的是「加租户谓词」这一步（11 处 `_scoped_query` 各自复制）。
- `rows`：实测 20 处 `_rows` 全部是 `ds.query(...)` 的一行包装（部分带 `list(...)` 容错），合并只是把一行换成一行。
- `one`：15 处里 6 处是原生游标版、4 处是同构 fail-open（需保留 `except` + warning），收敛净收益 ≤2 行/处，且 fail-open 语义需要调用方显式声明，留作 P9。

### B4 实施记录（2026-12-12）

- `_scoped_query` 实测 11 处，改委托 **8 处**：`consignment_consumption` / `consignment_service` / `consignment_settlement` / `customer_consignment` / `grir_accrual` / `receipt/access_mixin` / `stock_segment` / `employee_self_service`（模块级函数，签名 `(ds, sql, params, table)` 保持，调用点零改动）。
- 保留 3 处及原因：`pricing_service`（`self._query` 走 `ds.execute` + `cursor.description` 自建字典，非 `ds.query`）、`work_definition_service`（吞异常 + logger 的 fail-open 语义与 `scoped_query` 相反）、`self_service_fulfill_interceptor`（履约邻近域）。
- 孤儿导入清理：5 个文件（`consignment_consumption` / `consignment_service` / `consignment_settlement` / `customer_consignment` / `receipt/access_mixin`）的 `apply_tenant_scope` 只有「导入 + 唯一用法」，改导入为 `scoped_query`；`stock_segment` 的合并导入拆为 `tenant_condition` + `scoped_query`；`grir_accrual` / `employee_self_service` 仍有其他用法，保留原导入。
- `_atomic` 3 处本地定义全部删除：`billing_plan_service` / `shipment_service` 改为 `with atomic(self.ds)`（原 `_atomic` 语义逐字保留在 `core`）；`customer_invoice/common.py` 的 `_atomic` 删除后，`creation` / `lifecycle` / `schedule` / `consumption` 四个 mixin 与 `customer_invoice_service` 改为 `from meta.core.data_access import atomic as _atomic`（本包 `__all__` 导出的名字不变）。
- 验证：`compileall meta/services` + `meta/core` 通过；定向两批 —— 寄售/GRIR/收货/库存段 **P=104 / F=5**（5 条 `test_inventory_segment_posting` 失败经 HEAD worktree 对照复现，与 B4 无关）、账单/发运/员工自助/客户发票 **P=180 / F=0**。

## 5. B5 设计要点（权限栈端口化）

不搬 8 个模块，先断边：`core/pdp/ports.py` 定义 `PermissionPort` / `DimensionPort` / `MutationPort` / `DisplayNamePort`，`app_builder` 注入 services 实现；`write_scope_interceptor` 等 6 个 core 文件改依赖 Protocol。断边后再评估把 `permission_resolver` / `dimension_scope_engine` / `data_permission_service` 迁入 `core/pdp/`（三者互相依赖，必须整组迁）。

## 6. 验收

| 项 | 命令 / 断言 |
|---|---|
| 编译 | `python -c "compileall.compile_dir('meta/services')"` |
| B1 闸门 | `Grep '_set_user_context' meta/services` 仅剩在途域 1 文件 |
| B4 闸门 | `Grep 'def _scoped_query' meta/services` 只余 3 处保留项（改委托的 8 处方法体仅一行）；`Grep 'def _atomic' meta/services` = 0 |
| 定向测试 | `python d:\filework\test.py --file <受影响测试>` 全绿 |
| B5 断边 | `Grep 'from meta.services' meta/core` 中 permission/dimension/query/manage/display_name = 0 |
| 逐位不变 | 金额/数量 golden 用例、审计路由测试维持通过 |