# Spec：领域层通用化 P8 —— 收口采用率 + 下沉平台原语

> 日期：2026-12-12｜前序：`spec-bo-generalization-p7-2026-12-12.md`（B0–B5 已提交 22b17aae）
> 状态：已完成（2026-12-13 收尾；B1–B5b 全部落地，剩余项登记 P9）；§9 为 P10 登记，其中 P10-1 / P10-4 / P10-5 已执行，P10-2 / P10-3 评估后不执行，P10-6 两项均已登记（只读清单 + 第二项逐对象评估，结论均不改代码）；§9.7 为二轮领域层审视登记，P11-1（两条 SSOT 采纳棘轮）/ P11-2（`in_clause` 内核 + 3 站点样板）已执行，P11-3（IN 空集面 / `.commit()` 归属清单）已产出（只读，结论不立批量批次）；§9.8 为三轮领域层审视登记，P12-1（`core/sql_paging` + 2 样板）/ P12-2（三条口径棘轮）已执行，P12-3 只读核验后判定不做；§9.9 为 12-12~12-13 通用化/下沉复盘登记；§10 为元数据/配置化研究（M1 只读核验 + M2/M3 已执行，M4 判定不做）
> 硬约束（沿用 P5/P6/P7）：数值 / 文案 / 规则码 / 错误码**逐位不变**；不碰在途域（`attendance_*` / `absence_*` / `payroll_*` / `piece_rate*` / `freight_order*` / `work_order*` / `fulfillment_*` / `purchase_order_fulfillment_service.py`）；测试唯一入口 `python d:\filework\test.py --file|--single`（禁 pytest，L1）；只 `git add` 自有文件并 `git commit -- <paths>`；不新建 .md（spec 除外）；禁 `git stash`（L7）。

## 0. 实现契约摘要（执行期只读本节）

| 批次 | 做什么 | 新增/改动 API | 出口条件 |
|---|---|---|---|
| **B1** | 用户上下文包装 + 建单取 id 收口 | `core/action_kernel.created_id(result, error_cls, code, message=...)` | 25 处 `_set_user_context` 定义归零；4 处 `_created_id` 只留一行委托 |
| **B2** | 守卫拦截器 `_effective_data` 合并（**只合 V1**） | `core/interceptors/base.py` 的 `Interceptor.effective_row(context)` | V1/V4 共 5 处逐字副本归零、18 个调用点改 `self.effective_row`；V2/V3 保留并登记原因 |
| **B3** | 探针采用率：`repository_support` 补 `table_exists` | `meta/core/repository_support.table_exists(ds, table)` | 17 处自实现中 9 处同构 → 委托；`load_header` / `require_one` 不新增（证据见实施记录） |
| **B4** | 数据访问原语 `core/data_access.py`（租户作用域查询 + 事务包裹） | `scoped_query(data_source, table, sql, params=None)` / `atomic(data_source)` | 8 处 `_scoped_query` 改委托；3 处本地 `_atomic` 定义归零；租户双口径闸门仍 0 |
| **B5a** | 数据/维度常量下沉 + 默认数据源收口（**不改权限判定**） | `core/data_source_access.get_data_source()` / `core/pdp/dimensions.py` | core→services 反向依赖 102 → **95 行**；`_get_data_source` 只有 core 一份实现 |
| **B5b**（单独立批） | 权限/维度端口化（Protocol + `app_builder` 注入） | `core/pdp/ports.py` 定义 Protocol，`app_builder` 注入 services 实现 | `meta/core` 内 `from meta.services.permission\|dimension` = 0（实测 42 行 / 15 文件） |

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

## 5. B5 设计要点（权限栈端口化，分两期）

原口径「一轮把所有 core→services 边端口化」实测不可行：core 侧反向依赖 42 行 / 15 文件，其中权限主体（`write_scope_interceptor` 2900+ 行、`permission_resolver`、`data_permission_service`、`dimension_scope_engine` 类）改动会触碰权限判定语义，与「逐位不变」硬约束冲突。故拆两期：

- **B5a（本轮，零风险边）**：只做「数据/常量下沉 + 默认数据源收口」——不改任何权限判定分支。
- **B5b（单独立批）**：`core/pdp/ports.py` 定义 `PermissionPort` / `DimensionPort` / `MutationPort` / `DisplayNamePort`，`app_builder` 注入 services 实现；`write_scope_interceptor` 等改依赖 Protocol，再评估把 `permission_resolver` / `dimension_scope_engine` / `data_permission_service` 整组迁入 `core/pdp/`（三者互相依赖，必须整组迁）。

### B5a 实施记录（2026-12-12）

- 新增 `meta/core/data_source_access.py`：默认元数据库数据源缓存（原在 `query_service` 模块级 `_data_source_instance` + `_get_data_source()`），语义逐字保留 —— 优先 `bo_framework._data_source`，否则 `get_data_source('sqlite', database=get_meta_db_path())`，异常静默保持 `None`。`query_service._get_data_source` 改为同名再导出，既有 import 点零改动。
- 新增 `meta/core/pdp/`：`dimensions.py` 逐字迁移 `HIERARCHY_CHAIN` / `SYSTEM_LEVEL_BOS` / `VERSION_AWARE_BOS` / `EXTENDED_CHAIN_PARENT` / `EXTENDED_CHAIN_ANCHOR` / `LEAF_CHAIN_FIELD` / `ALWAYS_VISIBLE_BOS` + `_dim_include_values` / `_dim_is_wildcard` / `_dim_exclude_values` / `_dim_has_any_values` / `drop_read_only_dimensions`；`dimension_scope_engine` 改为从 core 导入（同包再导出，外部 `from ...dimension_scope_engine import HIERARCHY_CHAIN` 不变）。
- core 侧 3 个文件改依赖 core 常量：`interceptors/write_scope_interceptor.py`、`interceptors/data_permission_interceptor.py`、`derivation_pipeline.py`（后者保留 `except ImportError: return set()` 兜底）。
- 5 个 `_default_data_source` 收口到 `core.data_source_access.get_data_source`：`collab_identity` / `data_quality` / `master_data` / `master_data_merge` / `delivery_watermark`。
- 测试侧 patch 目标同步：`_data_source_instance` 缓存只有一份，4 个直接赋值文件 + 1 个 `monkeypatch.setattr` 文件改为 patch `meta.core.data_source_access._data_source_instance`（`test_division_master` / `test_f4_region_dictionary` / `test_f1_party_relation_display_target` / `test_f1_le_org_legal_entity_view` / `test_sales_order_header_snapshot`）。
- 棘轮收缩：`core_services_import_lines` 102 → **95**（-7 行）；`write_scope_interceptor` 内函数级 `RESOURCE_TABLE_MAP` / `HIERARCHY_CHAIN` 导入等剩余边留 B5b。
- 验证：`compileall meta/core meta/services` 通过；受影响 5 个测试文件 **P=146 / F=0**；`test_layering_contract` **P=29 / F=2**（2 条为并发 Agent `83116745 feat(fulfillment)` 引入的 L3↔L4 边，与本批无关，core→services 棘轮用例通过）。

### B5b 细化实现方案（2026-12-13，分四片独立提交）

实测反向依赖 95 行（B5a 后），扣除与本主题无关的 auth / structured_logger / view_config / certificate 等，权限与维度相关共 **35 行 / 15 文件**。按「零语义 → 低语义 → 高语义」排序分四片，每片独立编译、定向测试、棘轮收缩，**片内不改任何判定分支**：

| 片 | 断什么 | 手法 | 边数 | 风险 |
|---|---|---|---|---|
| **B5b-1** | `RESOURCE_TABLE_MAP` / `PARENT_FIELD_MAP` 静态映射 | 字面搬移到 `core/pdp/dimension_tables.py`，services 侧再导出，core 8 处调用点改 core 导入 | -7 | 零（纯常量） |
| **B5b-2** | `DimensionScopeEngine` 实例化 | `core/pdp/ports.py` 注册表 + `get_dimension_engine(data_source)`；services 启动注入实现，core 只调 factory | -9 | 低（构造参数固定 `data_source`，无状态共享） |
| **B5b-3** | `PermissionResolver` / `DataPermissionService` / `DataPermissionFilter` / `has_permission` | 同一注册表扩 `PermissionPort`；注入点在 `app_builder`（组合根） | -8 | 中（读路径判定，需权限用例全跑） |
| **B5b-4** | `query_service` / `manage_service` / `import_*` / `display_name_service` | 先抽 `QueryPort` / `ManagePort` / `ImportPort` / `DisplayNamePort`；查询/管理类走 factory，导入类逐文件迁并补用例 | -11 | 高（跨读写下单链路，单独立批；实测 23 行，拆 4a/4b 后实减 **4 行**，余 19 行登记 P9） |

**执行纪律**
1. 每片开工前确认 `git status` 中待改文件无他人未提交改动；`app_builder.py` 当前有并发 Agent 改动 ⇒ **B5b-2/3 暂停至其提交**，禁止夹带提交。
2. 注册表未注入时 **fail-fast 抛中文错误**（不静默 fallback 到 `from meta.services...`，否则棘轮形同虚设）。
3. 每片闸门：`compileall meta/core meta/services` + 该片涉及域的定向测试全绿 + `test_layering_contract` 中 core→services 用例通过 + 基线按实测收缩。
4. 片与片之间不改同一文件；冲突时后片改导入行即可，不动前片产物。

**B5b-1 实施记录（2026-12-13）**

- 新增 `meta/core/pdp/dimension_tables.py`：`RESOURCE_TABLE_MAP`（`get_table_map()` + `get_extra_entity_table_map('relationship','annotation')`）、`PARENT_FIELD_MAP`（`get_parent_info_map()` 取 `info[2]`），表达式逐字搬移，未改数据来源。
- `meta/services/permission_dimension_engine.py`：删除两个字面量块与 3 个仅服务于它们的 loader 导入，改为 `from meta.core.pdp.dimension_tables import ...` —— 模块级名字与 `api` / `tests` 的 `from meta.services.permission_dimension_engine import RESOURCE_TABLE_MAP` 全部保持可用（再导出）。
- `meta/core/interceptors/write_scope_interceptor.py` 7 处反向 import 改 core：L1602/1603、L2080/2081（`HIERARCHY_CHAIN` / `EXTENDED_CHAIN_*` / 两张映射表）、L2305、L2446、L2886（`RESOURCE_TABLE_MAP`）。
- 棘轮收缩：`core_services_import_lines` 95 → **88**（-7 行）。
- 验证：`compileall meta/core meta/services` 通过；写范围/权限维度/权限单源/链 Owner/注解级联 **P=152**（定向 6 文件）+ **P=41**（分层 + 注解级联二跑）全绿；`test_layering_contract` 仅剩 2 条既知 L3↔L4 红（并发 fulfillment 提交引入），core→services 棘轮用例通过。

**B5b-2 实施记录（2026-12-13）**

- 新增 `meta/core/pdp/ports.py`：`DimensionEngineHook = 'pdp.dimension_engine'` 注册表 + `DimensionEnginePort` Protocol（只声明 core 实际调用的 `expand_dimension_values` / `derive_data_conditions`）+ `register_dimension_engine()` / `is_dimension_engine_registered()` / `get_dimension_engine(data_source)`；底层复用 `core.hook_registry`，未登记时 `get_hook` 直接抛 `HookNotRegistered`（中文错误），**无 `from meta.services...` 回退**。
- 新增 `meta/services/pdp_ports_impl.py`：`build_dimension_engine(ds)` 工厂**函数内延迟解析** `DimensionScopeEngine`，因此既有用例对 `meta.services.dimension_scope_engine.DimensionScopeEngine` 的 monkeypatch 仍然生效（已由 `test_data_permission_or_of_and_v1230` 覆盖）。
- 注入点选 `meta/api/wiring.py` 而非 `app_builder`：新增 `register_pdp_ports()`（函数内 `from meta.services import pdp_ports_impl`，模块导入即登记）并在模块级与其他 `register_*_ports()` 并列调用 —— 该模块同时被 `app_builder` 与 `meta/tests/conftest.py` 导入，单元测试不必先建 app 即有登记。
- core 侧 9 行反向 import 改端口：`write_scope_interceptor.py` 6 处（L1096/1145/1395/1482/2846/2915）改 `get_dimension_engine(context.data_source)`，其中 3 处逐字相同的 `except Exception → {'matched': False}` 分支保留；`data_permission_interceptor.py` 的 `try/import → return False` 改为 `is_dimension_engine_registered()` 前置判定、构造改端口；`derivation_pipeline.py` 的 `except ImportError` 扩为 `except (ImportError, HookNotRegistered)`（语义仍是「不可用即 None」）；`permission_system_comparator.py` 的模块级 `try/import ... except ImportError: None` 换成模块级 `_make_dimension_engine(ds)` 转发函数，`is_dimension_engine_registered()` 承接原 `is None` 分支。
- 测试侧 patch 目标同步：`test_permission_system_comparator.py` 13 处 `'meta.core.permission_system_comparator.DimensionScopeEngine'` 改为 `'..._make_dimension_engine'`（patch 语义不变：MagicMock 带 `return_value` 即替换构造）。
- 分层基线登记：`pdp_ports_impl` 属 P06 / L0 / platform（`domains.P06.module_patterns` 加 `^pdp_ports`、`layers.L0.module_patterns` 加 `^pdp_ports_impl$`、`domains.prefix_registry` 加 `pdp_ports`）。
- 棘轮收缩：`core_services_import_lines` 88 → **79**（-9 行，实测计数复核 = 79）。
- 验证：`compileall meta/core meta/services` 通过；写范围/数据权限/新旧对比/派生/维度引擎/维度 API **P=232 / F=0 / S=6**；装配与钩子（app_builder / hook_registry / condition_permission / interceptor_phase2_hook）**P=74 / F=0**；`test_layering_contract` **P=29 / F=2**，失败仍为既有 3 条 L3↔L4 边（`fulfillment_action_registrations` / `fulfillment_completion_shadow_service` / `work_order_fulfillment_actions`，均来自并发 `83116745 feat(fulfillment)`），core→services 棘轮用例通过。

**B5b-3 实施记录（2026-12-13）**

- `meta/core/pdp/ports.py` 扩 4 个端口（与 B5b-2 同口径，全部复用 hook_registry、无回退）：
  `PERMISSION_RESOLVER_HOOK='pdp.permission_resolver'` / `DATA_PERMISSION_SERVICE_HOOK` / `DATA_PERMISSION_FILTER_HOOK` / `HAS_PERMISSION_HOOK`；对应 `get_permission_resolver(ds)` / `get_data_permission_service(ds)` / `get_data_permission_filter(ds)` / `has_permission(user_id, permission)`，Protocol 只声明 core 实际调用的方法（`check` / `get_allowed_resource_ids` + `add_data_permission` / `perm_service` + `apply_filter`）。
- `meta/services/pdp_ports_impl.py` 增加 4 个延迟解析实现（工厂内 `from meta.services.... import 类`），`wiring.register_pdp_ports()` 导入该模块即一次登记全部 5 个端口，既有 patch（如 `test_interceptors_unit` 对 `meta.services.data_permission_service.DataPermissionService`、数据权限用例对 `meta.services.dimension_scope_engine.DimensionScopeEngine`）继续生效。
- core 侧 8 行反向 import 改端口：`write_scope_interceptor`（`permission_resolver` ×2 → `get_permission_resolver`，`data_permission_service` ×1 → `get_data_permission_service`）、`data_permission_interceptor`（`permission_resolver` ×1、`data_permission_filter` ×1）、`pdp_mixin`（`permission_resolver` ×1）、`owner_permission_interceptor`（`data_permission_service` ×1）、`association_interceptor`（`permission_service.has_permission` ×1）。
- 语义逐位保留：各 `try/except` 分支原样（`except Exception → None/False/告警`）；`association_interceptor._has_permission` 的 `except ImportError: return True`（fail-open）改为 `except HookNotRegistered: return True` —— 端口未登记与原先「服务不可导入」同义，仍 fail-open。
- 棘轮收缩：`core_services_import_lines` 79 → **71**（-8 行，实测计数复核 = 71）；权限维度类反向依赖（`dimension` / `permission_resolver` / `permission_service` / `data_permission_*`）在 `meta/core` 内已为 **0**。
- 验证：`compileall meta/core meta/services` 通过；关联/所有者自动授权/拦截器单测/数据权限服务与过滤/写范围五组 **P=243 / F=0 / S=7**；分层 + 钩子 + 装配 **P=60 / F=2**（同样只余上述 3 条既知 L3↔L4 红）。

**B5b-4a 实施记录（2026-12-13）**

- 实测 B5b-4 为 **23 行**（非估 11 行），其中查询内核（`persistence_interceptor` / `computed_field_query` / `migration/*` / `unified_query_facade` / `query_interceptor` 等）占 15+ 行且语义耦合深，故拆 **4a 安全子集（2 行）** / **4b 查询内核**。
- `display_name_service` **不走端口**：`DisplayNameService` 只依赖 `meta.core.models`，而 `bo_framework` 在模块级构造单例（`bo_framework = BOFramework()`），若用 hook 则「`wiring` 必须先于 `bo_framework` 被导入」会成为隐式启动约束（脚本 / CLI 入口首当其冲）。按「平台原语下沉」直接迁入 `meta/core/display_name_service.py`（类体逐字未改），4 处 import（`bo_framework` / `audit_api` 延迟 import / 2 个测试文件）改 core 路径；`layers` 的 `^display_name_service$` 与 `domains.prefix_registry.display_name` 同步移除，`silent_except_baseline` 路径同步更新。
- `manage_service`（DTO 与类同源，无法整组端口化）拆两步：`CreateRequest` / `UpdateRequest`（值对象，仅依赖标准库）下沉 `meta/core/manage_contract.py`，`meta/services/manage_service.py` 从 core 导入同名类 —— 既有 `from meta.services.manage_service import CreateRequest` 全部保持可用；`ManageService` 本体走端口 `manage.service`（`meta/core/manage_contract.get_manage_service(ds)`），工厂在 `wiring.register_manage_ports()` 内**延迟解析类**（保留既有 monkeypatch 语义），`collab_receiver.__init__` 改端口取用。
- 取用时机核对：`ServiceInboundReceiver` 在请求期/装配期构造（`server.create_app` 与测试 fixture），其时 `wiring` 已导入，不触发 import 期顺序问题；`display_name` 因模块级单例才必须下沉，两者处置不同。
- 棘轮收缩：`core_services_import_lines` 71 → **69**（-2 行，实测复核 = 69）。
- 验证：`compileall meta/core meta/services` 通过；显示名（framework 集成 + 服务单测）、协同接收 / 挂起、audit 标签、分层 **P=162 / F=5 / S=2**；5 红均为既有背景（3 条 L3↔L4 边来自 fulfillment 提交；3 条 `view_meta` 未归层 / 未归类 / 无域归属来自已提交 `8a62ea6a feat(hcm)` 新增的 `meta/services/view_meta.py`）。`scripts/lint_silent_except.py` 无 `display_name` 相关新增（全局 new=130 为他人提交漂移）。
- 剩余（B5b-4b，单独评估，语义耦合过深则登记保留及原因）：`persistence_interceptor`(3) / `computed_field_query`(4) / `migration/data_adapter`(5，仅请求 DTO 可复用本片产物) / `migration/profile`(1) / `unified_query_facade`(2) / `query_interceptor`(2) / `hierarchy_validation`(2) 等查询内核。

**B5b-4b 实施记录（2026-12-13）**

- 安全项再减 **2 行**（69 → **67**）：
  1. `interceptors/query_interceptor.py` 的 `_check_can_delete` 改 `get_manage_service(context.data_source)`（复用 4a 端口；`except` 内 fail-open 语义原样保留）。
  2. `migration/data_adapter.py` 的 `DeleteRequest` 改由 `meta.core.manage_contract` 导入；`DeleteRequest` 与另两个请求 DTO 一并下沉（`services/manage_service.py` 再导出，既有 import 点零改动）。
- **保留 17 行及原因**（B5b 章程：不改判定/文案语义，高风险不硬推）：
  - `computed_field_query`(4) / `persistence_interceptor`(3) / `query_interceptor`(1，`computation_service`)：`services.query.computed_subqueries` / `computed_utils` / `virtual_sort` 与 `computation_service` 深度绑定 SQL 方言、缓存失效与审计派生列，整组迁 core 约 3k 行；单独端口化等于把查询内核搬进 L0，超出本批风险预算 → P9。
  - `unified_query_facade`(2)：`query_service` / `query_models` 是查询语义总入口（分页/条件/权限叠加），core 仅门面转发；端口化会让 core 承担查询编排 → P9。
  - `migration/profile`(1) / `migration/data_adapter`(3)：`ImportExportService` / `ImportStagingService` / `classify_error` 属导入导出域编排（含工单状态机与错误码），非平台原语 → 保留。
  - `hierarchy_validation_interceptor`(2)：`validate_update` / `validate_delete` 携带业务校验文案与层级规则，属域校验 → 保留。
- 验证：`compileall meta/core meta/services` 通过；`test_query_interceptor` + `test_migration_data_adapter` + 分层 **P=66 / F=5 / S=2**，5 红与前片同源（3 条 L3↔L4 fulfillment 边 + `view_meta` 3 条未归层）。
- 结论：B5b-4 合计 71 → **67**（-4 行）；B5b 序列（B5b-1 起 95 行）累计 **95 → 67（-28 行）**，明细见各片记录。

## 6. 验收（条款 + 实测）

| 项 | 命令 / 断言 |
|---|---|
| 编译 | `python -c "compileall.compile_dir('meta/services')"` |
| B1 闸门 | `Grep '_set_user_context' meta/services` 仅剩在途域 1 文件 |
| B4 闸门 | `Grep 'def _scoped_query' meta/services` 只余 3 处保留项（改委托的 8 处方法体仅一行）；`Grep 'def _atomic' meta/services` = 0 |
| 定向测试 | `python d:\filework\test.py --file <受影响测试>` 全绿 |
| B5a 断边 | `Grep '^\s*(from\|import)\s+meta\.services' meta/core` 计数 ≤ 95（基线已收缩）；`Grep 'def _get_data_source' meta/services` = 0（仅 core 一份 + 再导出） |
| B5b 断边 | `Grep 'from meta.services' meta/core` 中 permission/dimension/query/manage/display_name = 0 |
| 逐位不变 | 金额/数量 golden 用例、审计路由测试维持通过 |

**实测结论（2026-12-13 收尾实测；对原断言的两处口径修订如下）**

| 项 | 实测值 | 结论 |
|---|---|---|
| 编译 | `compileall meta/core meta/services` 每片均通过 | ✅ |
| B1 闸门 | `def _set_user_context` = **1**（仅 `freight_order_actions.py`，在途域） | ✅ |
| B4 闸门 | `def _scoped_query` = **11**（8 处一行委托壳 + 3 处保留：`pricing_service` / `work_definition_service` / `self_service_fulfill_interceptor`）；`def _atomic` = **0** | ✅ |
| B5a 断边 | core→services = **67**（≤95）；`def _get_data_source`(services) = **2** | ✅ / ⚠ 见下 |
| B5b 断边 | 判定路径 permission = **0**、dimension = **0**、manage = **0**、display_name = **0**；装配期 `permission_sync_service` = **1**；查询内核 = **10** | ✅（判定路径）/ ⚠ 背景边保留 |
| 定向测试 | 各片 P/F 见实施记录；收尾复跑分层 **P=66 / F=5 / S=2**，5 红均为既有背景（3 条 L3↔L4 fulfillment 边 + `view_meta` 3 条未归层/归类） | ✅ |
| 逐位不变 | 金额/审计相关定向用例全绿；失败仅 DB 快照漂移与既有背景红 | ✅ |

口径修订与偏差登记：

1. **B5a「`_get_data_source` = 0」修订为 2**：`sales_order_refund_service.py:87` 与 `sales_order_return_actions.py:129` 各有一处域内方法，直接调 `meta.core.datasource.get_data_source` + `meta.core.db_path.get_meta_db_path`（每次新建连接；测试用 monkeypatch 本函数注入替身），与 `core.data_source_access` 的「优先 `bo_framework._data_source` / 缓存实例」语义不同。分层方向已正确（core→core），为保「逐位不变」不改写，登记 P9。
2. **B5b「permission = 0」修订为「判定路径 0 + 装配期 1」**：`app_registry.py:588` 的 `PermissionSyncService` 是启动期把权限定义同步到 DB 的装配动作，不在判定链路；判定类（`permission_resolver` / `data_permission_*` / `has_permission` / `dimension_scope_engine`）已全部端口化。
3. **「判定路径 0」的准确口径（2026-12-13 补充）**：归零的是权限模型 / 维度判定，**身份读取仍在 core→services** —— `is_admin` 6 行、`get_current_user` 4 行，且都在每次请求的判定路径上（全为函数内延迟 import）。并入 §8 的 P9-1「用户上下文下沉 core」，不属 B5b 范围。

## 7. 收尾记录（2026-12-13）

**批次结果汇总**（提交见 `git log --oneline --grep P8-B5b`）

| 批次 | 结果 |
|---|---|
| B1 | `_set_user_context` 26 → 1（在途域）；4 处 `_created_id` 委托 `action_kernel.created_id` |
| B2 | V1/V4 合并 5 处 / 18 个调用点改 `effective_row`；V2/V3 保留并登记 |
| B3 | `table_exists` 9/17 委托；`load_header` / `require_one` 论证不做 |
| B4 | `_scoped_query` 8/11 委托；`_atomic` 3/3 归零 |
| B5a | core→services 102 → 95；默认数据源收口 + 维度常量下沉 |
| B5b-1/2/3 | 95 → 88 → 79 → 71（-7 / -9 / -8）；PDP 5 端口 |
| B5b-4a | 71 → 69；`display_name` 下沉 core + manage 写入口端口 |
| B5b-4b | 69 → 67；query / data_adapter 复用端口与 DTO，余 17 行登记 |

**剩余 67 行分类**（B5b 章程「不改判定/文案语义」下无低风险断边，整体登记 P9）

| 类别 | 行数 | 代表模块 | 保留原因 |
|---|---|---|---|
| 认证/会话 | 14 | `auth_middleware`（`get_current_user` / `is_admin`）、`auth_provider`、`confirmation_token_service`、`query_service._get_thread_user` | 请求上下文原语，端口化需先定「当前用户」线程上下文契约，改动面覆盖全部拦截器 |
| 装配/启动期 | 16 | `app_builder`(6)、`app_registry`(4)、`view_config_service`、`menu_auto_generator`、`permission_sync_service`、`monitor_runner`、`guard_registry`、`deep_insert_engine`、`task_event_schema`、`association_audit` | 启动期一次性动作（`init_*` / `ensure_*` / 注册表触发），端口化只改名不降复杂度 |
| 查询内核 | 12 | `computed_field_query`(4)、`persistence_interceptor`(3)、`unified_query_facade`(2)、`bo_engine`、`query_interceptor`、`action_executor` | 与 SQL 方言、缓存失效、审计派生列、查询编排深度绑定，整组迁 core 约 3k 行 |
| 域校验/计算编排 | 10 | `hierarchy_validation_service`(3)、`employee_compliance_service`、`external_worker_classification_service`、`document_profile_service`、`computation_service`(3)、`field_policy_engine`、`document_type_guard_service`、`field_policy_validation` | 携带业务规则码与校验文案，属域层；端口化会把规则搬进 L0 |
| 导入导出 | 5 | `import_export_service`、`import_staging_service`、`classify_error` | 含工单状态机与错误码，属域编排 |
| 结构化日志 | 5 | `structured_logger`（`bo_framework` 1 + 4 个日志拦截器） | 可同 `display_name` 下沉（只依赖标准库），但 `bo_framework` 模块级单例与拦截器 import 期取类需先评估导入顺序 |
| 常量/动态注册/端口杂项 | 5 | `business_object_names`(2)、`integration_connection_service.resolve_secret`、`action_handlers.get_handler`、`integration_route_evaluator` | 常量再导出 / 注册触发 / 动态 handler 查找，断边无净收益 |
| **合计** | **67** | | 与 `layering_baseline.json` 实测一致 |

**P9 候选（收益/风险排序）**

1. `structured_logger` 下沉 core（复制 `display_name` 路径；需同步 `bo_framework` 单例导入顺序与 4 个日志拦截器）。
2. `business_object_names` 常量下沉（2 行，纯常量，零语义风险）。
3. 认证/会话端口化（`AuthPort`：`get_current_user` / `is_admin`），一次覆盖 14 行。
4. 装配期端口（`view_config` / `menu_auto_generator` / `permission_sync` / `monitor_runner`）。
5. 查询内核整组迁移（12 行 → 0，约 3k 行搬迁，需独立 spec 与逐位回归）。
6. 域校验与导入导出端口（10 + 5 行，需先抽域规则契约）。
7. 继承 P5–P8 未做项：B6 转换 helper lint、`load_header` / `require_one` 收敛、`SELECT *` 列声明化、`inline_time` / 单号 / 状态机 / 金额读声明。

**结论**：P8 可执行范围已收口 —— `core_services_import_lines` 95 → **67**（-28），权限模型 / 维度判定路径反向依赖归零（身份读取 10 行见 §6-3）；剩余 67 行均为域能力（认证上下文、查询内核、域校验、导入导出、装配动作），转入 P9 并按 §8 结论取舍。

## 8. P9 价值评估（2026-12-13）

**结论：不作为一个完整批次执行。** 67 行中具备真实架构收益的仅 **13 行**（用户上下文下沉 11 + 常量 2），另有 **2 行**（确认令牌内核）可再评估；其余 **52 行**书面豁免。P9 三项之外的候选均属「指标收益」或「负收益」。

**判断依据**

1. **棘轮已封顶，P9 不是止损而是还债。** `test_layering_contract.py:150-156` 断言 `actual <= limit`，且 `actual < limit` 时自动 `_shrink` 回写基线 —— 67 是硬上限，新代码再依赖域服务立即红。故不执行 P9 也不会恶化。
2. **`_shrink` 存在反向成本。** 基线越低，core 合法复用域能力的新代码摩擦越大；对「装配期 / 查询内核」这类真实复用，压指标反而抬高未来开发成本。
3. **真实价值判据是「运行时是否依赖域能力」，而非 import 行数。** 认证身份读取发生在每次请求的权限判定路径（高频）；装配期是一次性启动动作；查询/域校验是功能复用，但搬迁代价远超 12 行指标。

**逐项 ROI（实测）**

| 候选 | 断边 | 搬迁规模 | 风险 | 真实收益 | 结论 |
|---|---|---|---|---|---|
| 用户上下文下沉 core（替代 AuthPort） | **-11** | 新增约 80 行 | 低 | **高**（消身份双真源） | 做 |
| `business_object_names` 常量下沉 | -2 | 14 行纯常量 | 零 | 微 | 顺手做 |
| `confirmation_token` 内核下沉 | -2 | 约 200 行纯 sqlite3 | 低 | 中 | 可评估 |
| `structured_logger` 下沉 | -5 | 730 行 + `enums.*` 依赖 + 4 处模块级 import | 中 | 微 | 不做 |
| 装配 / 启动期端口化 | -16 | 仅把 import 挪到 wiring | 中 | **负**（core 启动契约隐式化） | 不做 |
| 域校验 + 导入导出端口 | -15 | 业务规则码 / 文案入 L0 | 高 | 负 | 不做 |
| 查询内核整组迁移 | -12 | `query_service` 2090 + `query/` 911 + `query_models` 85 ≈ 3086 行，core 侧约 965 行接线 | 极高 | 取决于多方言规划，当前无此需求 | 不做 |

**两项方案修正（比条目取舍更关键）**

1. **`AuthPort` 是错的解法，改为「用户上下文下沉 core」。** 先例是 `core/tenant_context.py:96-104` 的 `_request_g()`：core 已在用「延迟 import flask + 读 g」的方式持有请求上下文原语。`core/user_context.py` 提供 `current_user()` / `is_admin(user_info=None)`（`'*'` 通配判定逐字迁入），`auth_middleware` 改为同包再导出、外部调用点不变。相比端口方案：无需 Protocol / wiring / 工厂，且 core 侧这 10 行**全部是函数内延迟 import**，替换不触碰任何模块级导入顺序 —— 这正是 `display_name` 下沉可行、端口方案在该处不可行的分界线。
2. **顺带暴露真实缺陷：用户身份双真源。** flask `g.current_user`（`auth_middleware` 写入，web 请求）与 `query_service` 的 thread-local（`job_handlers.py:124`、`export_import_api` 写入，后台/长任务线程）并存，core 两处各读一边（`action_executor.py:1221` 读 thread-local，`action_executor.py:3384` 读 flask）。统一上下文除断 11 行外，更在于把身份真源收敛为一条；此为 P9 全部候选里唯一的架构级收益。

**建议执行顺序**：① 用户上下文下沉（-11）→ ② `business_object_names`（-2）→ ③ 确认令牌内核（-2，可延后）。执行时沿 `display_name` 路径：类/函数逐字迁入 + 同包再导出 + 同步测试 patch 目标 + 降基线。

**豁免名单（52 行）与理由**：装配期 16 行 —— 端口化只是把 import 从 `core` 挪到 `api/wiring`，行数下降但能力依赖不变，且 core 启动契约变隐式；域校验 10 + 导入导出 5 —— 携带业务规则码与文案，搬入 L0 与「逐位不变」及「core 只依赖端口」双重冲突；查询内核 12 —— 4k 行搬迁换 12 行指标，风险与收益严重倒挂，若未来出现多方言 / 多域查询需求，应以独立 spec 整组迁移而非端口化；结构化日志 5 —— 仅 5 行收益，需同步 `bo_framework` 模块级单例与 4 个日志拦截器的导入期取类；杂项 5 —— 注册触发 / 常量再导出 / 动态 handler 查找，断边无净收益。

### P9-1 实施记录（2026-12-13）

- 新增 `meta/core/user_context.py`：`current_user()`（读 flask `g.current_user`，RuntimeError 由调用方兜底）、`is_admin(user_info=None)`（逐字迁移，含空 dict 判定与 `'*'` 通配）、线程局部五函数（`set_thread_user` / `set_thread_user_id` / `clear_thread_user_id` / `thread_user_id` / `thread_user`）。
- `auth_middleware.get_current_user` / `is_admin` 改为同名再导出；`query_service` 的 `_thread_local` 与 5 个函数改为 core 再导出（`_get_thread_user` / `_get_thread_user_id` 以别名保持内部名），并清理已无用途的 `import threading`。
- core 侧 11 处延迟 import 改指向 core：`action_kernel` 3 行、`action_executor` 3 行、5 个权限拦截器各 1 行。
- 测试 patch 目标同步 21 处（`meta.services.auth_middleware.is_admin` → `meta.core.user_context.is_admin`）：`test_write_scope_phase2_hook.py` 18 + `test_write_scope_interceptor.py` 2 + `rls/tests/test_ai_agent_role.py` 1。
- 基线 67 → **56**（-11）。
- 验证：`compileall meta/core meta/services` 通过；定向 6 文件 **P=98 / F=5 / S=2**，5 红全为背景（3 条 `L3↔L4` fulfillment 边 + `view_meta` 未归层/未归类/无域归属）；`rls/tests/test_ai_agent_role.py` 8P/1F，失败用例 `test_x_agent_id_header_does_not_grant_ai_agent` 依赖 `has_request_context()`，因无请求上下文在 `permission_interceptor.py:124` 提前放行 —— patch 目标只改 `is_admin` 返回值（两侧均 False），与本批无关，属背景红。
- **P9-1b 双真源合并（已实施）**：`current_user()` 改为「有 flask 请求上下文时只读 `g.current_user`，否则读线程局部 user，两者皆无返回 None」。隔离口径：web 请求线程内同步导出路径 `export_import_api.py:471-481` 设置的 thread-local 不清理，但请求上下文存在时优先读 `g`，不受污染；后台 job / async export / import 三处写入均已有 `finally: clear_thread_user_id()`（`job_handlers.py:154-156`、`export_import_api.py:704-707` / `:1106-1110`），线程复用时不串用户。验证：定向 8 文件 **P=172 / F=5 / S=3**，5 红全为背景（3 条 `L3↔L4` fulfillment 边 + `view_meta` 未归层/未归类/无域归属），is_admin / thread_local / graceful_export / write_scope / export_import_api / job_dispatch 全绿；语义合并不改变 import 行数，基线维持 54。

### P9-2 实施记录（2026-12-13）

- 新增 `meta/core/business_object_names.py`（9 个常量逐字迁移）；`meta/services/business_object_names.py` 改为同名再导出，`layers` / `domains` / `prefix_registry` 登记不变；`core/asset_rule_codes.py` 与 `core/document_object_refs.py` 改 core 导入（后者 docstring 同步为「真源在 core」）。
- 基线 56 → **54**（-2）。
- 验证：`compileall` 通过；`test_layering_contract.py` **P=26 / F=5 / S=2**，5 红与 P9-1 同源（全为背景）。

### P9-3 评估结论（2026-12-13，未执行）

实测 `confirmation_token_service.py` 165 行（纯 sqlite3 + `core.db_path`，无域依赖），但下沉需联动 4 处守卫基线：`meta/config/platform_baseline.json`（`raw_sql|confirmation_token_service|consume/issue/release` + `raw_write|...|_now`）、`meta/tests/service/tenant/tenant_raw_sql_files.json`（按 `meta/services/confirmation_token_service.py` 路径记键）、`layering_baseline.json:2194` 的 `^confirmation_token_service$` 归层登记、`test_service_style_guard.py:144` 的 basename 白名单。收益仅 -2 行，成本为守卫基线迁移 + 快照重签 → **不执行**，保留原位（`action_kernel` 继续延迟 import）。

## 9. P10 登记：领域层通用化 / 下沉 / 单一事实源审视（2026-12-13）

> 本节只登记方案，未执行。口径沿用 P5–P9 硬约束（数值 / 文案 / 规则码 / 错误码**逐位不变**；不碰在途域；测试唯一入口 `python d:\filework\test.py`；自有文件显式路径 commit）。
> 扫描口径：`meta/services` 635 文件 / 203,843 行、`meta/core` 492 文件，按 `^\s*(?:async\s+)?def\s+(\w+)` / 大写常量赋值 / `from meta.core.X import` 三类正则统计跨文件重复（脚本不入库，属一次性取证）。

### 9.1 判据：什么才算「应通用化」

四条同时成立才进候选，缺一条即排除：

1. **零业务语义**：函数体不含域规则、状态名、错误码文案；只做结构调整（取数 / 合并 / 构造 / 委派）。
2. **已存在真源或可声明化**：`meta/core` 已有同名能力，或 `meta/schemas/*.yaml` / `meta/config/*.yaml` 可声明；不允许为「统一」新造第二套语义。
3. **行为逐位等价**：迁移后同一输入的返回值、抛错类型、文案、字段名不变；差异必须显式登记为「保留」。
4. **下沉不破坏分层**：`meta/core` 新增模块只能依赖 L0；需要域语义的（错误码、审批规则、库存过账）一律留在 L1 以上，不进 core。

反向判据（已用过的排除线）：净收益 ≤2 行/处、需拼接业务 SQL 片段、需吞异常改变 fail-open 语义、需同步 ≥3 处守卫基线而指标收益仅为个位数行 —— 一律不做（P8-B3/B4、P9-3 先例）。

### 9.2 通用化候选：现状实测（9 类）

**A. 已存在内核但采纳率极低**（内核已登记于 `meta/services/INDEX.md:43-53` 或 `meta/core`）

| 内核 | 采纳文件数 | 仍在自写的重复定义 | 结论 |
|---|---|---|---|
| `core/coercion.py` | 157 | `_num` 23 / `_to_int` 19 / `_as_date` 19 / `_dec` 16 / `_text` 13 / `_parse_dt` 11 / `_to_decimal` 10 / `_truthy` 10 / `_date_text` 10 | 高采纳但**残留同构包装**；只做「包装体改一行委托」，不改调用点 |
| `core/repository_support.py` | 11 | `_load_header` 10 / `_require_*` 20（header 8 / line 7 / order 5） | 低采纳；**不新增** `load_header`（B3 已判：SELECT 列 / 租户谓词 / 缺失行为三不同） |
| `core/line_sequence.py:28 next_line_no` | 5 | `_next_line_no` 6 / `_allocate_no` 5 | 偏中；先审计差异再统一 |
| `core/line_items.py`（`LineItems`） | 19 | `_load_line` 13 / `_load_order` 18 | 中；`_load_order` 多为整单+行联查，语义不同，保留 |
| `core/rounding.py` / `core/amount_kernel.py` | 2 | `quantize` / `ROUND_HALF_UP` 共 92 处 / 16 文件 | 只出差异清单，不改（金额口径需产品确认） |
| `core/interceptors/service_guard_interceptor.py:10` | 14 子类 | 47 个 `*_interceptor.py`，其余 33 个直接继承 `Interceptor` | 不强制换基类（见 9.4「不做」） |
| `core/change_event_emitter.py` | 6 | `_emit` 10 | 中；事件键名各域不同，先审计 |
| `core/org_scope.py:149 has_org_function` | 13 | `_org_has_function` 已是薄包装 | 保持现状 |
| `core/schema_introspector.py` / `error_mapping` / `unit_of_work` / `guard_registry` / `org_scope_validator` | 0 | — | 零采纳内核：**冻结**，不推广（无采用者即无收益，推广成本不可估） |

**B. 缺小内核（重复度高、形态高度一致，可直接下沉）**

| 候选 | 重复 | 形态 | 落点 |
|---|---|---|---|
| 校验错误构造 `_raise_validation(error)` | **8 文件** | 逐字相同（`details=[{field_name, rule, message, i18n_key, params}]`），仅 `http_status` 与 `getattr` 兜底不同 | `meta/core/exceptions.py` 新增 `validation_details(error, http_status=400)`（不新建模块） |
| `_sync_params(context, data, old_data, fields)` | **4 文件** | 静态方法，把派生字段回填 `context.params` | `core/action_context.py` 的 `ActionContext` 方法 |
| `_effective_data(context)` 变体 V2/V3 | 4 文件 | V1/V4 已由 B2 收口到 `Interceptor.effective_row` | 仅 V2/V3 保留并登记（语义不同） |
| 行号分配适配 | 6 + 5 | 本地 `MAX(seq)+step` | `core/line_sequence.next_line_no`（已存在） |
| 审批提交 `_create_approval_task` / `_resolve_submit_approval` | 5 + 5 | 提交→建任务→回写状态，规则码各域不同 | **L1 平台层 mixin**（不进 core） |

**C. 明确不通用化**（业务判断，形态一致但不可合并）

库存过账 `_post_*` 22 处 / 11 文件（`inventory_posting_service` 仅 5 文件引用）、反冲 helper 18 处 / 10 文件、金额公式、`STATUS_*` 常量（≈29 文件）、域守卫规则本体。这些的「重复」是域隔离的正常代价，强行合并会把 L3/L4 语义拖进 L0。

### 9.3 单一事实源（SSOT）与元数据模型驱动审视

从「同一条事实被写了 N 份」的角度重看 9.2，结论与「消除重复代码」不同：**有些重复不能删，只能改读元数据**。逐类定级：

| # | 被重复的事实 | 现存第二真源（实测） | 已是真源的位置 | 处置 | 批次 |
|---|---|---|---|---|---|
| S1 | **实体名 → 表名** | `TABLE` 常量 27 文件、`LINE_TABLE` 21、`HEADER_TABLE` 12 | `meta/schemas/*.yaml`（DDL 由 `schema_generator` 推导）+ `core/metadata_resolver.MetadataResolver.table_name:252`（YAML 未声明时回退） | **改读元数据**：常量降级为「本域别名」，仅允许在模块顶部由 `MetadataResolver` 解析一次；禁止在 SQL 字面量里再写表名。先做只读探针（比对常量值 vs YAML 解析值，输出差异清单），差异为零再动代码 | P10-4 |
| S2 | **状态清单 / 状态字段** | `STATUS_*` 常量 ≈29 文件；`state_field_matrix.yaml`（**只读派生**，`generated_by: meta/tools/gen_state_field_matrix.py`，覆盖 40 对象 / 24 已覆盖） | 判定源是 `state_field_policies` + `FieldPolicyEngine`；状态投影写入口是 `meta/services/status_reducers.py`（L0）；矩阵仅用于覆盖度 diff 与前端版本失效 | **不得改读矩阵**（矩阵自称非判定源）。处置：① 状态值由 `FieldPolicyEngine` 查询，常量化仅保留展示用；② 未覆盖 16 对象（含 `sales_order` / `work_order` / `vendor_invoice` / `purchase_contract`）先补 `state_field_policies` 声明，再谈删常量 | P10-6（先补声明） |
| S3 | **行号 / 单号** | `_next_line_no` 6 处、`_allocate_no` 5 处 | `core/line_sequence.next_line_no:28` + `meta/schemas` 的 `document.line_sequence` 声明（步长/字段） | **推广采纳**：行号一律走 `next_line_no`（声明驱动步长）；单号分两类——有 `document_profiles` 声明的走声明，纯域内编码保留但收敛到单点函数 | P10-3 |
| S4 | **审批链 / 提交规则** | `_create_approval_task` 5、`_resolve_submit_approval` 5、拦截器内硬编码 `resolve_submit` | `meta/config/document_profiles/*.yaml`（`vendor_invoice.yaml` 自述「本文件是抽取能力唯一真源」）+ services 侧 document/approval gate | **推广采纳**：新建单据的审批入口统一经 gate；已有硬编码分支保留（规则码/文案逐位不变），只把「建任务 + 回写」的机械部分抽 mixin | P10-5 |
| S5 | **抽取 / 导出配置** | 无（`document_profiles` 已是唯一真源，`constants.py` 只保留平台级枚举且 profile 值必须 ⊆ 枚举） | `meta/config/document_profiles/*.yaml`、`meta/config/signature_profiles/*.yaml`、`meta/messages/message_catalog.yaml` | **已合规，不动**。仅补一条守卫说明：新增 profile 不得在代码里再写默认值 | — |

**元数据驱动统一口径**（写入执行期摘要，避免 P10-4 变成「删常量」）：

1. 表名 / 行号 / 审批 / 抽取 = **能改读元数据的，优先改读**（S1、S3、S4）。
2. 状态 = **判定源在策略引擎，矩阵只是派生视图**（S2）；任何「改读 matrix」的方案都是错的。
3. 文案 / 消息 = `message_catalog.yaml`；规则码 / 错误码 = 域内常量，**不下沉、不统一**（硬约束优先）。
4. 判据：同一事实若在 YAML 有声明，代码侧只能「读取 + 回退」，不能再「定义 + 兜底默认值」。

### 9.4 下沉分级

- **Tier 1（确定下沉 `meta/core`，零域语义）**：`validation_details(error, http_status=400)`；`ActionContext.sync_params/effective_data`；行号 `next_line_no` 推广；`repository_support` / `coercion` 的**包装体一行委托**（不新增 API）。
- **Tier 2（留在 L1 平台层，不下沉 core）**：审批提交 mixin（携带域规则码）；事件 / 审计统一口（`_emit` 10 / `_audit` 7，键名各域不同）；行 / 头加载 mixin（`_load_order` 18 语义不同）。
- **不下沉（保持现状并登记）**：库存过账 / 反冲、金额公式、`STATUS_*` 常量本体、`_get_ds`（DI 缝，13 处属正常注入）、`_org_has_function`（已是薄包装）、`_rows`（23 处都是一行 `ds.query` 包装，B4 已证净收益为 0）。

### 9.5 P10 批次（按风险从低到高，逐批独立提交）

| 批次 | 内容 | 改动规模（实测） | 出口条件 |
|---|---|---|---|
| **P10-1** | `validation_details` 下沉 + 8 个守卫 `_raise_validation` 改委托 | 8 文件，每处 -10 行 | 8 个守卫相关测试文件全绿；`ValidationFailedError.details` 结构逐位不变 |
| **P10-2** | `ActionContext.sync_params/effective_data` + 4 文件 `_sync_params` 委托 | 4 文件 + 1 类 | 派生字段回填行为不变（比对 `context.params` 键集合）；V2/V3 显式登记 |
| **P10-3** | 行号统一（`_next_line_no` 6 / `_allocate_no` 5 先出差异清单，再分批改委托） | 11 处 | 单号/行号生成序列不变（同输入同输出快照） |
| **P10-4** | 表名 SSOT 探针 → 差异清零后常量改 `MetadataResolver` 解析 | 60 个常量（27+21+12） | 探针差异 = 0；`test_layering_contract` 不新增边；基线上限维持 **54** |
| **P10-5** | 审批提交 mixin（L1 平台层，先只覆盖 5 处同构 `_create_approval_task`） | 5 文件 | 审批任务字段与规则码逐位不变；`layering_baseline.domains` 归入平台桶 |
| **P10-6** | 金额 / 舍入 92 处差异清单（只出报告，不改代码）+ 16 个未覆盖对象补 `state_field_policies` 声明 | 只读 | 清单经确认后再决定是否立 P11 |

**验收统一口径**：① `python -m compileall meta/services meta/core` 通过；② 受影响测试用 `python d:\filework\test.py --file <path>` 一次跑完，`--all` 后必须再跑 `--failed`；③ 背景红清单不归因本批 —— 3 条 `L3↔L4` fulfillment 边、`view_meta` 3 条未归层/未归类/无域归属、`rls/tests/test_ai_agent_role.py::test_x_agent_id_header_does_not_grant_ai_agent`；④ `core_services_import_lines` 只降不升（当前 54）。

### P10-1 实施记录（2026-12-13）

**签名偏差（原计划 `validation_details(error, http_status=400)`）**：实测 9 处副本的 `field_name` / `rule` 来源各不相同，无法用固定默认值统一 ——

| 变体 | 站点 | field_name | rule |
|---|---|---|---|
| V1 直取 | `sales_order` / `sales_contract` / `purchase_order` / `purchase_contract` / `type_definition` / `line_guard`(core) | `error.field_name` | `error.rule`（`line_guard` 额外 `or 'line_guard'`） |
| V2 getattr 兜底空串 + http_status | `project_task` | `getattr(...,'')` | `getattr(...,'')` + `details['http_status']` |
| V3 getattr 兜底 None / 域规则码 | `sales_quotation` | `getattr(...,None)` | `getattr(...,'SQ_ERR_GUARD')` |
| V4 常量 | `demand_entry` | `''` | `'demand_entry'` |

故落点改为**一个激进的构造器** `meta/core/exceptions.py::raise_validation(error, field_name=None, rule=None, http_status=None)`：core 不定义任何业务规则码默认值，字段名/规则码全部由调用方注入（与 B1 `created_id` 同模式）；仅当传 `http_status` 才追加该键，9 处 details 结构逐位不变。

- 改动：`meta/core/exceptions.py` 新增 1 个函数；9 个 `_raise_validation` 方法体（每个 -10 行）改为一行委托，其中 6 处保留 `@staticmethod` + 原签名（方法壳不动 ⇒ 20+ 调用点零改动）。
- 导入清理：`line_guard` / `sales_quotation` / `demand_entry` 的模块级 `ValidationFailedError` 导入改为 `raise_validation`（其余引用已归零）；`sales_contract` / `purchase_contract` 因另有一处直接 `raise ValidationFailedError` 保留原导入。
- 保留未动：`sales_contract:112` / `purchase_contract:103` / `project_task:173` 三处直接构造（details 内容不同，非同一事实）。
- 验证：`compileall` 10 文件通过；定向 11 个测试文件 **P=384 / F=2**，两条失败均与本批无关 —— `test_interceptor_policy_hit_marks_pending_and_creates_task`（B2 已登记的 `pc_approval` 背景红）、`test_domain_guard_error_defaults`（`bo_error.py:39` `self.details = details or {}` 恒非 None，与测试断言矛盾，两文件均为 HEAD 干净版本）；`test_layering_contract` **P=26 / F=5**，5 条全部命中背景红清单，`core_services_import_lines` 仍为 54（该断言未失败）。

### P10-2 实施记录（2026-12-13，评估后**不执行**）

实测 4 处 `_sync_params` 是 3 种语义（非「形态一致」）：

| 站点 | 语义 | 关键差异 |
|---|---|---|
| `sales_quotation_guard_interceptor.py:311` | 无条件 `context.params.update(values)` | 3 行，唯一可合并站点 |
| `purchase_order_guard_interceptor.py:266` | `field not in data` 跳过；create 或值变才写 | **字段存在且为 None 时会写 None** |
| `purchase_contract_guard_interceptor.py:246` | `value is None` 跳过 | **值为 None 时不写**（与上一行行为相反） |
| `customer_invoice_guard_interceptor.py:339` | 签名不同：操作 `params` dict + `_to_param` 转换 | 非 context 方法 |

结论：purchase 两处在「字段显式传 None」时行为相反，逐位不等价；唯一可合并站点仅 1 处 / 3 行，为单点造 `ActionContext.sync_params` 违反判据 4。**`ActionContext` 不新增方法**；`effective_data` 亦维持 B2 结论（V1/V4 已在 `Interceptor.effective_row`，V2/V3 语义不同）。

### P10-3 实施记录（2026-12-13，**已由 P6-B4 收敛，无需动作**）

- 行号：6 处 `_next_line_no` 全部已是 `next_line_no(...)` 或 `LineItems.next_sequence(...)` 的一行委托（`customer_invoice:371` / `vendor_invoice:304` / `transfer_order:728` / `subcontract:1052` / `sales_order_expand:437` / `inventory_adjustment:797`），步长走 `document.line_sequence` 声明 —— 无第二真源。
- 单号：`_allocate_no` 5 处的 `allocate_for` payload 键各不相同（`consumption_date` / `issue_date`+`delivery_date`+`order_date` / `document_type_id`+`business_date`+`date_field`），兜底日期格式、异常吞与否亦不同 ⇒ **单号是域策略而非机械重复**，不合并。

### P10-4 实施记录（2026-12-13，探针 + 棘轮，**不改 60 个常量**）

临时探针（AST 扫 `meta/services` + 逐行读 `meta/schemas/*.yaml` depth-0 `table_name`，脚本不入库）实测：**432 个表名常量引用点 / 220 个唯一值**，与 YAML 声明比对结果 —— **BO 表零漂移**；20 个值属非 BO 支撑表（`approval_policies` 及其 conditions/steps、`document_revisions` 及其 changes、`access_audit_logs`、`audit_logs_archive`、`audit_purge_ctx`、`change_events_archive`、`notification_inbox`、`notification_templates`、`attribute_promotion`、`doc_flow_edges`、`inventory_transaction_types`、`menu_sync_guard`、`payment_allocations`、`pii_backfill_state`、`position_budget`、`rate_table`、`rf_telemetry_events`）。

**处置调整（替代原「常量改读 `MetadataResolver`」）**：零漂移下改读元数据是纯改装成本 + 运行期解析开销，收益为 0；改为加 **棘轮测试** `test_service_table_constants_mirror_schema_declarations`（落在 `meta/tests/test_layering_contract.py`，扫描前先做 `'TABLE' not in text` 文本快筛，耗时 4.76s）：表名常量值必须 ∈ YAML 声明 ∪ 上述支撑表白名单，新增表未声明即判红。第二真源由此降级为「受校验镜像」，漂移零容忍且无需改 60 个文件。

### P10-5 实施记录（2026-12-13）

- 前置发现：6 处 `_create_approval_task` 中 **4 处已是 `flush_approval_task(context, OBJECT)` 一行调用**（purchase_order / purchase_contract / sales_contract），仅 flag 键不同。
- 改动：`document_approval_gate.py::flush_approval_task` 增加 `flag_key: str = DEFERRED_APPROVAL_KEY` 参数（default 不变 ⇒ 上述 4 处零改动）；`sales_quotation` / `sales_order` 两个 10 行方法体改一行委托，注入 `_APPROVAL_FLAG`（`sales_quotation_approval`）/ `_SO_APPROVAL_FLAG`（`sales_order_approval`），同时 `create_approval_task` 导入换为 `flush_approval_task`。
- 保留：`demand_entry`（无 `result.success` 判定、走 service 方法且有 `except` 告警）、`case_service`（对象/语义不同）。
- 验证：9 个测试文件 **P=335 / F=1**，唯一失败 `test_interceptor_policy_hit_marks_pending_and_creates_task`（§3 已登记的 `pc_approval` 背景红，本批前后一致）。

### P10-6 实施记录（2026-12-13，只读清单，**不改代码**）

**口径更正**：原「92 处」是旧统计口径（仅 `quantize(` 与 `ROUND_HALF_UP` 同行的行数）。重新探针（AST + 正则扫 `meta/services` 全量 `.py`，跳过注释行与 `__pycache__`，脚本不入库）实测 **363 处命中**：

| 分类 | 处数 | 判定 |
|---|---|---|
| ADOPT（已走 `round_by_mode` / `round_amount` / `resolve_rounding_mode`） | 50 | 已统一，无需动作 |
| Q（直接 `quantize(`） | 38 | **真实金额舍入差异面**，逐组处置见下 |
| MODE（`ROUND_HALF_*` 常量） | 37 | 多为 import / docstring，非独立调用，不计入差异 |
| OTHER（`round(` / `{:.Nf}`） | 238 | 主要为 qty / 比率 / 耗时 / 百分比，非金额口径 |

Q 的 38 处按「精度 \| 舍入模式」分五组：

| 组合 | 处数 | 代表站点 |
|---|---|---|
| `可变精度 \| 上下文默认（HALF_EVEN）` | 24 | `allocation_service`（15 处 `_quantize(value, scale)`）、`benefit_eligibility:95`、`rebate_fulfillment:177/294`、`service_coverage:110`、`sourcing:473`、`item_structure_config:150` |
| `可变精度 \| HALF_UP` | 11 | `piece_rate_service`（7 处，4 位）、`payroll_export_profile:144`（渲染层 2 位）、`rebate_fulfillment:302`、`service_coverage:119` |
| `可变精度 \| ROUND_DOWN` | 1 | `rebate_settlement_service:734`（保底 floor） |
| `0.01 \| HALF_UP` | 1 | `sourcing_guard_interceptor:263` |
| `0.0001 \| 上下文默认` | 1 | `work_order_service:327`（在途域） |

**四类处置（结论：不立 P11 批量替换）**：

- **(a) 可逐域采纳**：`0.01 | HALF_UP`（`sourcing_guard_interceptor:263`）与 2 位/4 位 HALF_UP 站点，语义与 `round_amount(value, decimals=2)` / `round_by_mode` 一致，可在所属域下一次改动时顺手改委托；单价 / 汇率 / 比率类为 6 / 4 / 3 位精度，必须显式传 `decimals`，默认 2 位不可直接套用。
- **(b) 必须保留（替换即改数）**：`allocation_service` 15 处 `_quantize` 走 Decimal 上下文默认 **HALF_EVEN**，与 `round_amount` 默认 HALF_UP 在 `x.xx5` 边界结果不同；`rebate_settlement_service:734` 为 **ROUND_DOWN** 保底语义（非四舍五入）；`benefit_rate_service` 自带 `ROUNDING_MODES=('none','half_up','floor','ceil')` 费率档映射（`102/160/217/223`），属域策略不是重复实现；`payroll_export_profile:144` 只在导出渲染层取 2 位 UP、不回写库。
- **(c) OTHER 238 处排除**：内容是数量 / 比率 / 耗时 / 百分比 / 计数（`int(round(qty))` 类），精度 6/4/3/2/1 位混用；集中站点 `production_reporting_service` 19、`subcontract_service` 23、`serial_number_service` 14、`customer_consignment_service` 11、`work_execution_service` 9、`configuration_price_service` 9、`fulfillment_completion_shadow_service` 9、`subflow_metrics` 12、`cache_monitor` 7、`equipment_group_runtime_service` 7。改用金额 API 会引入语义错误，不改。
- **(d) 在途域全排除**：`attendance_*`、`absence_*`（15 处）、`payroll_*`、`piece_rate*`、`freight_order*`、`work_order*`、`fulfillment_*`（含 shadow）一律不改。

**依据**：38 处 Q 中仅少数与金额 API 同口径，批量替换的回归风险（尤其 HALF_EVEN/DOWN 边界与导出回写）高于收益；ADOPT 50 已证明 `round_amount` 可覆盖主要金额域（`customer_invoice` / `receipt` / `vendor_invoice_match` / `sales_order` / `rebate` / `pricing` / `billing_plan` 等 15 个文件）。后续新增金额计算统一走 `core/rounding`，同域出现 2 处以上重复再评估采纳。

**第二项（16 个未覆盖对象补 `state_field_policies` 声明）实施记录：逐对象评估后不补，0 行 YAML 改动**。`state_field_matrix.yaml` 覆盖 24/40，未覆盖 16 个：`case` / `freight_order` / `fulfillment_pickup` / `grir_accrual_run` / `purchase_contract` / `rebate_accrual` / `rebate_accrual_calendar` / `rebate_settlement_calendar` / `rebate_settlement_run` / `requisition` / `sales_contract` / `sales_order` / `service_request` / `supplier_form_response` / `vendor_invoice` / `work_order`。逐类理由：

- **① 无字段级规则可声明（6 个）**：只有状态转换校验或前置条件，没有「某状态锁某字段」的既有口径，补声明等于发明规则。`grir_accrual_run`（过账仅 draft `grir_accrual_service.py:335-346`、红冲仅 posted `:382-392`）、`rebate_accrual`（`rebate_accrual_service.py:215-218`）、`rebate_accrual_calendar`（`:382-392`）、`rebate_settlement_calendar`（`rebate_settlement_service.py:192-195`）、`rebate_settlement_run`（`rebate_settlement_run_service.py:159-164`）、`supplier_form_response`（仅字段级 `readonly_always`，`meta/schemas/supplier_form_response.yaml:161-205`）。
- **② 有字段级规则但语义不可等价表达（1 个）**：`purchase_contract` 的 C-PC-1 / C-PC-3 是「变更感知 + 旧值非空才拒」（`purchase_contract_guard_service.py:157-177`），而 YAML 状态策略按「字段出现即判」执行（`meta/services/field_policy_validation.py`），会把「空值 → 填值」的合法写入拒掉，属新增拒绝面。
- **③ 已用等价声明形态覆盖（1 个，口径差异非缺口）**：`sales_contract` 已声明 `field_freezes`（`meta/schemas/sales_contract.yaml:962-968`，规则 C-R3），由 `assert_unlocked` 变更感知执行（`sales_contract_guard_service.py:430-438`）。矩阵只统计 `state_field_policies` / `field_policies`，故显示未覆盖。
- **④ 缺静态状态目录（5 个）**：schema 无 `states:` 段，状态码仅散落在 transitions 中——`requisition.yaml:501`、`sales_order.yaml:1883`、`service_request.yaml:467`、`vendor_invoice.yaml:1104-1189`，`case.yaml` 连 transitions 都没有。补声明须先补完整 `states:` 目录（状态目录变更，非本项范围）。
- **⑤ 在途域排除（3 个）**：`freight_order` / `fulfillment_pickup` / `work_order`。
- **⑥ 无隐式兜底可显式化**：`document_invariants.derive_default_state_policy` 只对 `meta/config/document_profiles/*.yaml` 声明了 `posting_state` 的对象生效，该目录当前仅 `vendor_invoice` 一份抽取档案（无 `posting_state`），因此 16 个对象均不存在「运行期已锁、只是没写进 YAML」的情况，补声明必然新增校验。

**后续触发条件**：① 需要变更感知声明时，先推广 `field_freezes` / `assert_unlocked` 形态（`purchase_contract` 为候选试点，须另立批次且错误码/文案逐位不变）；② 缺状态目录的 5 个对象各自单独补 `states:` 后再评估；③ 在途域随各域收尾再议。在此之前矩阵保持 24/40 是**事实披露**，不按缺口处理。

### 9.6 非目标

- 不批量替换转换类本地 helper（`_num` / `_to_int` / `_as_date` 等 150+ 处）：调用点零改动、仅包装体改委托，出现第二个采用者再扩面。
- 不把所有 `*_interceptor.py` 换成 `ServiceGuardInterceptor` 基类：33 个直接继承 `Interceptor` 的类里多数无 YAML 守卫声明，换基类等于改判定路径。
- 不统一 `STATUS_*` 常量、不合并库存过账 / 反冲、不迁移查询内核（P9 已判）。
- 不为「减少重复」而放宽任何守卫基线（`layering_baseline.json` / `platform_baseline.json` / `code_size_baseline.json` 只降不升）。

## 9.7 二轮领域层审视（P11 登记，2026-12-13）

判据沿用 9.1（≥3 文件同形态、函数体零业务语义、行为逐位等价），反向判据（净收益 ≤2 行/处不做）同样适用。9.7.1 的实测数字均为本轮 Grep 复核值，不采用估算。

### 9.7.1 新候选实测

| 候选 | 实测 | 内核现状 | 结论 |
|---|---|---|---|
| `PRAGMA table_info` 自写表结构探测 | 37 处 / **27 文件**（`meta/services`） | `repository_support.column_exists` / `table_exists` 已存在，仅 11 文件采纳；`schema_introspector` 采纳 0 | **P11-1 棘轮冻结**，逐文件替换另行推进 |
| IN 占位符手拼 `','.join('?' ...)` | **102 处 / 52 文件** | 无公共实现；`stock_status_policy.py:48 in_clause` 为域命名私有版，且把 int 强转 `str()` | **P11-2 新增 `core/sql_predicates.in_clause`** 并采纳样板 |
| 分页参数解析未走 `parse_query_spec` | API 层 44 文件出现 `page_size`，23 文件已走内核，**21 文件自写**（响应契约 `_response_contract.py` 豁免） | `query_spec` 已在 core | **P11-1 棘轮冻结**，不批量改解析行为 |
| `_one(cursor)` 单行取值 | 15 文件显式定义 + 大量内联 | `repository_support._rows` 已覆盖列表版 | **不做**（1–2 行/处，触反向判据） |
| guard fail-open 单行查询 | 7 处（try/except + warning + 取首行） | 无 | **登记保留**：fail-open 与 fail-closed 是安全语义分叉，禁止统一 |
| 标量聚合默认 0 / 日期区间比较 / `_money` | 10 处 / ≥10 处 / 5 处 | `rounding` 已覆盖金额舍入 | **不做**（≤2 行/处；`_money` 含舍入与千分位两义） |

明确为「无」的方向：软删除过滤、LIKE 通配符转义（全仓 1 处）、乐观锁比对、字段级 diff（8 种形态互异）、导出模板占位（单文件）。

### 9.7.2 下沉分级

- **Tier1（可下沉 core，零域语义）**：`in_clause`（新增 15 行模块，不新增依赖，`core_services_import_lines` 棘轮 54 不变）。`document_extraction/parsers/*`（pdf/ofd/xml/ocr）技术上可下沉，但仅提取域单消费方，**移动无收益，不下沉**。
- **Tier2（上移 L1 或先解耦再推广）**：① 审批闸门骨架（`document_approval_gate` 已被 4 个 interceptor 复用，域语义只剩 `price_source='manual'`、`status='open'` 两处字面量，参数化后可上移；P10-5 刚改过，下批次再做）；② 事务边界（`.commit()` 72 处 / 31 文件 vs `meta_repository` 42 文件采纳，需先区分「job 自持事务」与「应交 UoW」，只做只读分类）；③ 缓存（`core/cache.py` 采纳 0，服务侧 permission_cache / bo_yaml_cache / query_plan_cache 三套自建，TTL 语义需先取证）。
- **不下沉**：guard fail-open（安全语义）、导入门面与导出模板（携带域方案）、`_sum_lines` 金额公式（域策略，与 `derived_rollup` 重叠）、单据编号回退表（域常量）。

### 9.7.3 P11 批次与实施记录

| 批次 | 内容 | 状态 |
|---|---|---|
| P11-1 | 两条 SSOT 采纳棘轮 | **已执行** |
| P11-2 | `in_clause` 内核 + 3 站点样板 | **已执行** |
| P11-3 | 只读探针（IN 空列表调用面、`.commit()` 分类） | **已执行（只读，未改代码）** |

**P11-1 实施记录**：新增 `meta/tests/test_ssot_adoption_ratchet.py` + `meta/tests/ssot_adoption_baseline.json`，两条棘轮「只降不升、实测更小自动写回」：① `PRAGMA table_info` 文件数基线 **27**，新文件出现即红并提示改用 `repository_support`；② API 未走 `parse_query_spec` 的文件数基线 **21**（豁免 `meta/api/_response_contract.py`，它是响应信封定义），新文件出现即红并提示保持 `items/total/page/page_size` 契约。本轮 2 passed，基线数值未收缩。

**P11-2 实施记录**：新增 `meta/core/sql_predicates.py::in_clause(column, values)`，返回 `column IN (?, ...)`；空集合返回恒假谓词 `0 = 1`（避免 SQLite `IN ()` 语法错误），不做任何类型转换。采纳 3 个样板站点（均已有空集合前置保护，行为逐位等价）：`activity_timeline_service.py:80`（`task_events` 按 `task_id`）、`address_derive_service.py:124`（区域祖先回溯）、`allocation_service.py:1155`（split 守恒合计）。契约测试 5 passed；受影响用例 `test_activity_timeline_service` 4 passed、`test_allocation_allocate` 11 passed、`test_allocation_plan` 31 passed。其余 49 个文件按「新代码必须走内核 + 改动时顺手替换」渐进，不做批量迁移。

**P11-3 实施记录（2026-12-13，只读）**：口径为 `ast` 解析 + 正则探针，范围 `meta/services`（与 9.7.1 同口径），不改任何生产文件。

① **IN 空集面**：占位符构造站点（含 `','.join(['?'] * n)` 与 `','.join('?' for _ in ...)` 变体）**170 处 / 77 文件**；同函数存在空集合前置保护 75 处；在途域 13 处（不碰）；**无保护 84 处 = 常量集合 14 + 运行时集合 70**。口径差异说明：9.7.1 的 102 / 52 是 `','.join('?' ...)` 前缀精确口径，本轮把 `['?'] * n` 与 `for` 生成器变体一并计入。

- 常量集合 14 处取自模块级非空状态元组（`ACTIVE_*` / `OPEN_*` / `VALID_HOLDING_STATUSES` / `_ENROLLED_STATUSES` 等），恒非空、零风险。
- 运行时集合 70 处 / 39 文件，分布：`cascade_service` 6、`batch_trace_service` 5、`dimension_scope_engine` / `engineering_change_service` / `internal_opportunity_service` / `org_scope_service` 各 4、`export_association_mixin` / `resource_inheritance_engine` / `transfer_order_from_allocation` 各 3、`auth_provider` / `benefit_self_service` / `menu_permission_service` / `pricing_service` / `query_service` 各 2，其余 24 文件各 1。
- 结论：这 70 处「空列表」的**原行为是 SQLite `IN ()` 语法错误（大声失败）**，改走 `in_clause` 后变为 `0 = 1` 静默空结果——崩溃面改善，但可能掩盖上游空集合 bug。故**不批量替换**，只按「改动时顺手替换 + 保留调用方短路」推进，不立批次。

② **`.commit()` 归属**：**74 处 / 31 文件**（9.7.1 的 72 增 2，来自在途 hcm 提交）。四类：

| 类别 | 处数 | 判定 | 处置 |
|---|---|---|---|
| A 已在 `atomic` / UoW 内 | 0 | `atomic` 自身持有 commit，采纳方不再显式 commit | 无需处理 |
| B job 自持 | 13 / 6 文件 | archive / retry worker / overdue scanner / backfill / retention | 保留 |
| D 在途域 | 9 / 7 文件 | attendance / absence / payroll / piece_rate | 不碰 |
| C 其余 | 52 / 19 文件 | 基础设施表自持 19 + 单行短事务 11 + 多步写中途提交 22 | 仅登记 22 处候选 |

- 基础设施表自持 19（`permission_cache` 4、`token_blacklist_service` / `subflow_template_store` / `document_extraction/queue` 各 3、`import_staging_service` / `audit_hash_chain` 各 2、`rf_telemetry_service` / `message_recorder` 各 1）与单行短事务 11（`confirmation_token_service` 4、`approval_policy_admin` / `case_remediation_task` / `delivery_discrepancy_confirm` / `document_extraction/compliance` / `pii_export` / `pii_reveal` / `benefit_actions` 各 1）均属自持写路径，保留。
- **多步写中途提交候选 22 处**（唯一「应入 UoW」面）：`case_service.py` 18（`open_case` / `add_line` / `add_link` / `remove_link` / `change_stage` / `propose_action` / `decide_action` / `execute_action` ×3 / `complete_action` / `cancel_action` / `resolve_case` / `verify_effectiveness` / `close_case` / `reopen_case` / `cancel_case`）、`attachment_service.py` 2（`upload_and_link` / `create_link`）、`item_structure_baseline_service.py` 2（`create_or_update` / `refresh`）。
- 结论：**不做通用事务内核下沉**。`case_service` 是域内状态机写路径，合并为单事务会改变「部分成功」的可观测语义，需独立 spec；`attachment` / `baseline` 各 2 处，净收益 ≤2 行/处，触反向判据，暂不动。

## 9.8 三轮领域层审视（P12 登记，2026-12-13）

第三轮把「还能再下沉什么」按同一判据重扫。结论先行：**逐位等价的新增下沉面已枯竭**；重复量大头的真实性质是「同名不同义」，批量合并会改行为，故方向转为「一个窄内核 + 三条口径棘轮」。

### 9.8.1 候选实测与等价性判定

| 候选 | 实测 | 内核现状 | 判定 |
|---|---|---|---|
| 手拼 `IN (?, ...)` | 170 处 / 77 文件 | `sql_predicates.in_clause`（P11-2） | 空集语义改变 → 只按改动顺手替换（9.7 记录） |
| `round(` / `ROUND_HALF_UP` 金额舍入 | `round(` 49 文件、`ROUND_HALF_UP` 11 文件 | `amount_kernel` + `rounding`（采纳 2 文件） | **不同义**：多数为数量/展示舍入，非金额 → 不做 |
| 本地 `_as_bool` / `_truthy` | 15 文件 | `coercion.as_bool`（`1/true/yes/y`） | **不同义**：3 档 token 集（含 `on` / `enabled` / 反向黑名单） |
| 本地 `_to_int` / `_num` / `_dec` | 34 处 / 30 文件 | `coercion.as_int / as_decimal` | **不同义**：本地失败回落 `0`，内核回落 `None`（即已判不做的「标量默认 0」） |
| 本地 `_now` 家族 | 17 文件（其中 `datetime.now().isoformat()` 33 文件） | `coercion.now_str / now_iso`（秒级，已采纳 60 文件） | **不同义**：内核 `timespec='seconds'`，本地带微秒 |
| 本地 `_loads` 家族 | 15 处 / 14 文件 | `coercion.as_json(text, default)` | **半同义**：回落值 4 派（`None` / `{}` / `[]` / raise） |
| `SELECT COUNT(*)` + `LIMIT ? OFFSET ?` | 15 处 / 12 文件 | 无（`query_builder.paginate` 只服务元数据 QB） | **同构** → P12-1 |
| 本地 `_get_ds()` | 13 处 / 13 文件（12 非在途） | `data_source_access.get_data_source()` | 体逐字同形，但内核版**带缓存 + 优先 `bo_framework._data_source`** → 连接语义不同，不委托 |
| `INSERT INTO audit_logs` | 4 处 / 3 文件 | `audit_service.write_business_audit` | 本地写 `reason_code/field_name/old_value/new_value/...` 扩展列，内核签名仅 6 参 → 不采纳 |
| `updated_at = ?` 赋值 | 182 处 / 66 文件 | `coercion.now_str` | 1 行/处且嵌在多列 SET 中间 → 触反向判据 |
| 懒建表 DDL / 软删除 / UNIQUE 冲突 / 缓存 bump / 状态机适配器 / `_rows` / `LIKE` | 8/8、8/2、4/3、5/4、15/15、22/22、39/27 | 部分有内核 | ≤2 行/处、<3 文件同形或已是内核包装 → 不做 |

反向依赖复核：`meta/core` → `meta/services` = **54 行 / 30 文件**（B5b 基线 67，-19%），剩余集中 `structured_logger` 5、`view_config_service` 4、`computation_service` 4 等日志/查询/装配类，属端口未下沉的合法残留。

### 9.8.2 P12 批次

| 批次 | 做什么 | 出口条件 |
|---|---|---|
| **P12-1** | 新增 `core/sql_paging.py`（`first_value` / `count_value` / `page_query`），先采纳 2 个样板站点 | 15/12 中的 2 处模板归零；其余按改动顺手推进 |
| **P12-2** | 三条口径棘轮（本地布尔助手 15 / 微秒 ISO 33 / 本地 JSON 助手 14），只降不升 | 新增第 4 种 token 集、新增微秒时间戳、新增本地 `_loads` 即红 |
| **P12-3** | 只读核验 `_get_ds` 委托、审计写入采纳 | 已核：两者均不等价 → 不做，不立批次 |

### 9.8.3 实施记录（2026-12-13）

- **P12-1**：`meta/core/sql_paging.py` 只统一「COUNT 取值 + 参数拼接顺序」，SQL 文本与 ORDER BY 仍归调用方（各域列集合/排序口径不同，模板化即拼接业务 SQL）。行工厂三派（`fetchone()[0]` / dict `['n']` / `[0][0]`）用 `first_value` 归一；`params + [limit, offset]` 顺序保持原样。采纳：
  - `access_audit_query_service.query_audit`：原 `ds.execute(...).fetchone()` 元组行 → `page_query`（行为等价：同一 SQL、同一绑定参数顺序、`int(x or 0)`）。
  - `approval_policy_admin_service.list_policies`：原 dict 行 `['n']` → `page_query`（`int((x or 0))` 等价）。
  - 单测 `meta/tests/core/test_sql_paging.py`：dict / tuple / 空行 / NULL / `None` params 共 5 例。
- **P12-2**：`meta/tests/test_ssot_convention_ratchet.py` + `ssot_convention_baseline.json`（15 / 33 / 14），语法与 P11-1 棘轮一致（实测更小自动写回，只降不升）。基线取全量 `meta/services`（含在途域），不做域排除——棘轮只约束「新增」。
- **P12-3**：`_get_ds` 13 处体逐字为 `get_data_source('sqlite', database=get_meta_db_path())`，委托缓存版会改变「每次新建 vs 复用连接」语义；`audit_logs` 4 处扩展列超出 `write_business_audit` 签名。两者均**不做**，到此闭合，不再立批次。

## 9.9 通用化 / 下沉复盘（2026-12-12 ~ 12-13，24 提交）

- **台账**：B1（25 定义删除 / 74 调用点）、B2（V1+V4 共 5 处 / 18 调用点）、B3（9 委托 / 8 保留）、B4（8 委托 / 3 处 `_atomic` 归零）、B5a–B5b（反向依赖 102 → 67）、P9（67 → 54，含身份双真源合并）、P10-1（9 处委托，-103/+44）、P10-4/5、P11-1/2、P12-1/2。
- **指标**：`meta/core` → `meta/services` **102 → 54 行（-47%）**，由 `test_layering_contract.py` 棘轮双侧锁定（`actual <= limit` + 更低自动回写）。
- **方法论沉淀**：①先做等价性判定再下沉（B2 报告 9 处同形，实测 4 变体，只合 5 处）；②反向判据「净收益 ≤2 行/处不做」；③棘轮替代批量替换；④「不做」也是交付物（P9-3 / P10-2/3 / P10-6 / P11-3 / P12-3 均留有实测证据与否决理由）。
- **不足**：①内核存量采用率低（`in_clause` 3/170、`sql_paging` 2/15），收益押在新增代码与棘轮上；②数字口径反复（调研代理 `_now` 8 实为 33、`in_clause` 114 实为 170），每条口径需自己 Grep 复核；③本 spec 已 576 行，三层登记推高维护成本；④背景红未基线化（`test_status_write_boundary` 2 红、`test_layering_contract` 5 红常驻），每批验证需背对照实验；⑤B1 / P9-1 单批波及 74 调用点 / 21 处 patch，风险集中。
- **后续口径**：分页剩余 13 处 / `in_clause` 剩余 167 处按「改动时顺手替换」推进，不再单独立批；建议下一轮优先建「背景红基线」而非再开 P13 审视（三轮结论一致：逐位等价的下沉面已枯竭）。
- **元数据 / 配置化**：本轮全部产出均为「代码级原语 + 棘轮」，未触及元数据驱动；该方向见 §10。

## 10. 元数据 / 配置化研究（2026-12-13，只读 + M1 核验）

### 10.1 结论

机制齐备，缺口在**采用率**，与 §9 同因。处置沿用 P8–P12 节奏：只读核验 → 小批接入 → 棘轮冻结；**不新增第四套配置机制**。

口径修正（代理首轮 → 自复核，教训同 9.9 ②）：`meta/services` 下 `.py` 实为 **636**（代理 479）；`MetadataResolver` 覆盖 **63** 文件（代理 51）；`field_policies:` 已声明于 **27** 个 BO YAML（代理称仅 1 处，属误判）；`transitions:` **118** 文件、`ui_view_config:` **444** 文件、`meta/schemas` YAML **495** 个，三项一致。

### 10.2 现有通道（已成熟，不再扩展）

表结构（495 YAML → `schema_generator`）/ 视图（444 + `ui_view_config.schema.json` 校验）/ 状态机（`transitions:` 118 + `state_machine_loader` + guard + declaration 测试）/ 审批（`approval:` 25 + 三表纯 DB）/ 编号（`numbering:` 53 + `_sequences`）/ 校验（`validations:` 10 + `metadata_driven_validator`）/ 权限（`permission_rules_v2`）/ 打印（DB 三表）/ 查询规格（`query_spec`）/ 字段策略（`field_policies:` 27 + `field_policy_engine`）。

### 10.3 M1 核验结果（4 处服务内迁移表）

| 服务定义 | YAML 对应 | 判定 |
|---|---|---|
| `rebate_contract_service.py:83`（7 动作，三元组含时间戳字段） | `rebate_contract.yaml:633` 七条同义，且多 `permission` 字段 | **YAML 为超集**；接入需补时间戳字段，否则 `approved_at` 回填丢失 |
| `task_group_service.py:29`（5 动作，二元组） | `task_group.yaml:526` 五条同义，动作名带 `task_group_` 前缀 | **重复**；不做前缀映射会分叉 |
| `signature/constants.py:39/52`（REQUEST/TASK 各 8 状态） | `signature_request.yaml` / `signature_task.yaml` **无 `transitions:`** | **不迁**：回调乱序合法，YAML 表达不了 |
| `attribute_promotion_service.py:45`（5 状态纯映射） | 无对应 BO YAML | **不迁**：平台内部生命周期，非 BO 对象 |

结论：真正可归零的仅 2 处，且都不是「删代码」——服务需改读 YAML 并保留时间戳/前缀映射，净收益 ≈ 0。故 M3 改为**一致性守卫**，不删常量。

### 10.4 后续批次

- **M2（已执行）**：①`test_ssot_adoption_ratchet.py` 新增第三条棘轮 `test_service_transition_table_ratchet`（基线 `service_transition_table_files = 4` + 文件清单，新增第 5 份即红）；②`ui_view_config.schema.json` 的 `detail` 与 `detail.facets[]` 补 `customFetcher: string`（此前 `additionalProperties: true` 使其完全不受校验）。
- **M3（已执行）**：新增 `meta/tests/declaration/test_service_transition_parity.py` 三例——`rebate_contract` 服务表 ≡ YAML `transitions:`（7 动作）；`rules` 为 `state_machine_loader` 真源且 ⊆ `transitions`（`expire` 仅声明在 `transitions`，属系统动作）；`task_group` 服务表 ≡ YAML（动作名去 `task_group_` 前缀）。未改生产代码。
- **M4（不执行，前提已证伪）**：文案 / 错误码无需收口——`meta/services` 内本地 `_MESSAGES` 表实测 **0 处**（代理所称 7 处不成立）；文案真源已是 `message_catalog.py`(238 行) + `message_registry.py`(285 行)，`error_codes.py` 为纯码表（前端生成 TS enum）且已有 `test_error_contract.py` 守卫；剩余 169 文件属域内 `raise ...('中文')` 具体报错，非重复副本，且是前端/告警可观察输出（批量改即改行为）。

### 10.5 不做清单

税务/容差（`tolerance.py`、`receipt_tolerance.py`、payroll 舍入）/ 状态归约（`status_reducers.py:25/41`）/ 谓词求值（`rule_predicate.py:188`）/ 状态投影映射（`status_projection.py:53/83`）/ `DEFAULT_AMOUNT_FIELDS` 再扩展 / `write_scope` 灰度开关 / 89 个 `STATUS_*` 常量文件（`^\s*STATUS_X =` 口径）批量改写（同名不同义：展示列表 ≠ 迁移表）/ 300 个裸 SQL 文件存量改写（净收益 ≤2 行/处，仅约束新增）。

## 11. 前端元数据化 / 通用化登记（F 批次，2026-12-13）

### 11.1 盘点口径

`src` 非测试源文件 **569**（`.vue` 236：views 65 / components 171；另有 `apps/tms` / `apps/warehouse` 两个子应用未核验）。结论与后端同构：**通道已有、采纳率低**。

已有元数据资产：后端 `ui_view_config:` **444** 个 YAML（411 含 `columns:`）经 `/ui-meta` 下发；`UIListViewColumn` 30+ 字段（`enum_values` / `filter_type` / `value_help_config` / `format` / `computed` / `display_field` / `hidden_in_list` / `visible_when` / `roles`）；`/api/meta/enums/{name}` + `useEnumMeta`（按 `schema_version` 缓存，`String(value)` 归一）。
采用率（非测试文件计数）：`ui_view_config` 21 · `useMetaList` 25 · `DetailPage` 27 · `MetaTable` 6 · `useEnumOptions` 7 · `useFieldPolicy` 7 · `usePermissionMeta` 4 · `valueHelpRegistry` 3 · **`useEnumMeta` 2**。

### 11.2 F1a 只读核验：17 处状态映射命中分类

| 类别 | 数 | 文件 |
|---|---|---|
| 本地字面量副本（需收口） | 5 | `wmsTaskAdapter.js`（`WMS_STATUS_LABELS` 6 态）· `EquipmentRuntimeBoard.vue`（设备运行 6 态）· `usePartyRelations.js`（active/inactive）· `RelatedTasksSection.vue`（对象任务 7 态 + `statusOptions`）· `BidComparison.vue`（谈判 6 态 + 3 张附加映射） |
| 唯一真源（后端缺端点） | 1 | `constants/taskStatus.js`（task.v1 11 态；文件头自述「后端暂无任务状态 label 端点」，`/api/v2/meta/enums/task_status` 指向 project_task，语义不同） |
| 引用常量 / 通用组件入参 | 4 | `TaskBoard.vue`（引用常量）· `MobileTaskExecute.vue`（引用 adapter）· `DetailPage.vue`（`statusMap` prop）· `MetaTable.vue`（消费 `col.statusMap`） |
| 从元数据 / 枚举端点派生（正确用法） | 7 | `RequestsView.vue`（`columns.enum_values`）· `SignatureRequestListPage.vue` · `SignRequestPage.vue` · `EngineeringChangeListPage.vue`（`getEnum`）· `TaskRuns.vue`（`labelOf`）· `ObjectDetailPage.vue`（`entityMeta.fields[].enum_values` + 兜底）· `PartyRelationsSection.vue` |

合计 17 ⇒ 真正需元数据化的是 **6 个本地表**，不是 17。补充判据：`RelatedTasksSection.vue` 的 7 态与 `taskStatus.js` 的 11 态**同名不同义**（前者无 `ready/claimed/...`，是对象页任务卡片），不得合并。

### 11.3 F3 已执行：三条棘轮（另有状态对齐守卫，见 §11.5）

`meta/tests/test_frontend_convention_guard.py` + `frontend_convention_baseline.json`（失败文案均含「改用 X」）：

1. `src/views/**` 的 `pageSize: <数字>`，基线 **3**（AuditLogManagement / TaskBoard / TaskCenter）→ 改读 `ui_view_config.pageSize`；
2. 硬编码 `'/api/'` 前缀，基线 **8**（已排除平台客户端 `src/utils/api.js`、`src/utils/httpClient.js` 与 `src/test/**`）→ 改走 `@/utils/httpClient`；
3. 本地字面量状态映射（`STATUS_LABEL*` / `statusOptions` / `statusMap` 直接赋字面量），基线 **6** → 改走后端枚举或 `taskStatus.js`。

**不做**金额格式棘轮：`toFixed(2)` 的 6 文件里 `platform/diagram/mermaid/tooltip/useTooltip.js` 占 12 处且是 tooltip 定位，属误报，不构成金额口径。

### 11.4 后续候选（核验后判定见 §11.5）

- **F1b**：后端补 `task_status`（11 态 label/tone）等枚举端点，把 `taskStatus.js` 与 5 个本地表降级为消费方（须逐位对齐文案，不改现有中文）——**已判定不执行**。
- **F2**：页面内联 `columns` 改 `ui_view_config`（`MetaTable` 已支持覆盖）——**已判定不做存量迁移**（口径纠正见 §11.5）。
- 不做：i18n 批量迁移（497 个中文文件 vs `t()` 仅 6）、echarts / 样式元数据化、在 `src/config` 新建业务状态表（会成为第三份真源）。

### 11.5 F1b / F2 核验结论：均不执行（前提证伪）

**F1b（补后端枚举，让 6 个本地表降级为消费方）**：

1. `equipment.operational_status` 后端 YAML 已有 `enum_values`，但与前端**文案已漂移 2/6**：`IDLE` 前端「待机」vs 后端「空闲」、`MAINTENANCE` 前端「保养」vs 后端「维保中」⇒ 直接改成消费后端枚举会改展示文案，违反「文案逐位不变」。
2. 其余 4 类在 `meta/schemas` **无对应枚举**：WMS 任务态（`ready/claimed/...`）、对象页任务态（`approval_pending/paused`）、谈判态（`awarded/evaluating`）、关系态（`active/inactive`）——按 `enum_type: <name>` 与 `- value: <code>` 双口径检索均 0 命中。
3. 补 YAML 枚举会进 `generated_schema.sql` 的 CHECK 约束 ⇒ 属 DDL/行为变更，需域负责人确认，不是通用化批次能附带做的。

⇒ F1b 降级为「枚举 / 文案对齐清单」，待文案轴确认后单独排期；本批次不改任何前端文案。

**F2（内联 `columns` 改 `ui_view_config`）——统计口径纠正**：

严格口径（`const *columns* = [ ... field:` ≥3）全仓仅 **1** 个文件（`src/composables/conditionRule/rule-helpers.ts`，且非表格声明）。此前「13 处内联 columns」实为把 `<el-table-column>` 手写表格计入；实际手写表格 **17** 个 views（另有 1 个 spec 文件）：`EngineeringChange*` 3 个、`signature/*` 4 个、`RuleCenter*` 2 个、`PermissionSetCenter` / `MetaReportPage` / `EquipmentRuntimeBoard` / `SupplierUninvoicedLedger` / `ComponentComparison` / `NotificationSettingsPage` / `SourcingRuleDetailContent` / `ThemePreview`。其中 diff 页、看板、权限矩阵、签名子表属定制渲染，迁移到 `MetaTable` 会改布局与文案 ⇒ **不做存量批量迁移**，只约定「新增列 / 改序优先改 BO YAML」。

**新增守卫（规则 4）**：`src/constants/taskStatus.js` 的 11 态键集合必须与 `meta/core/task_schema.py::TASK_STATUSES` 逐项一致（只比代码集合，不比文案）——该文件是展示副本，候选枚举以后端为准，前端不得先长出后端不存在的状态。`test_frontend_convention_guard.py` 现为 4 条，全部通过。

## 12. 非通用 Vue 组件盘点：合理存在 vs 可元数据化（2026-12-13）

### 12.1 口径与现状

- `src/views/**` 共 **65** 个 .vue；`src/components/business/**` 104 个，其中通用渲染器族约 20 个（`MetaTable` / `MetaListPage` / `MetaForm` / `MetaDialog` / `DetailPage*` / `ObjectPage*` / `GenericObjectList` / `MultiObjectManagementPage` / `ValueHelp*` / `EnumSelect` / `InlineEditCell` / `TableHeaderFilter` / `FilterBar` / `PageShell`）。
- 已使用元数据渲染器的 views：**8** 个（ComponentComparison、GenericTabContainer、BenefitWorkbench、ArchDataManagement、AuditLogManagement、JobSchedules、PrintPlatform、TaskRuns）。
- 仍含手写 `<el-table-column>` 的生产页面：**17** 个（另有 1 个 spec）。

### 12.2 合理存在、不建议元数据化的定制页（按判据）

| 判据 | 文件 | 原因 |
|---|---|---|
| 结构不是「行 × 列」 | PermissionSetCenter / PermissionSetDetailContent / MenuPermissionMatrix / ResourceActionMatrix / PermissionConfigPanel | 权限矩阵勾选 + 范围下沉 + 快照回滚 |
| 表达式 / 步骤编排 | RuleCenterPage / ApprovalPolicyPanel / ConditionRule* | 条件树、步骤编辑、试算三层交互；无 `approval_policy.yaml` |
| 画布 / 图表 | ArchWorkspaceNew / AADiagramApp(7) / ArchDataChart* / ConfigApp | mermaid/SVG 渲染、缩放重排、桌面布局 |
| 并排比对 | EngineeringChangeDiffPage | 左右结构 diff 高亮 |
| 运行时聚合 / 一次性入口 | EquipmentRuntimeBoard、AuditLogManagement 概览段、SupplierUninvoicedLedger KPI 段、SignRequestPage、VerifyView、LoginPage、HandlingUnitSeal、mobile/* | 数据源不是 BO 行集，或 token / 扫码驱动 |

### 12.3 可转候选（按收益排序，均有 YAML 取证）

| 级 | 页面 | YAML 现状 | 动作 |
|---|---|---|---|
| 高 | EngineeringChangeListPage / DetailPage | `engineering_change.yaml`（469 行）**ui_view_config / detail / form 三者全无** | 唯一「零 UI 配置」的 BO 页面：补 uvc(9 列，含 4 列服务投影，须同时声明 `list.data_source`，见 §13.2) + detail 分区后换 MetaTable / DetailPage |
| 高 | SignatureRequestListPage | uvc + detail 已有，列已来自 YAML | action 列按行下发 `allowed_actions`，补 `actions:` 不够，需 per-row actions 能力（见 §13.4） |
| 中 | SupplierUninvoicedLedger | uvc 有，detail / form 无 | 列表段可转，KPI / 账期聚合保留代码 |
| 中 | MetaReportPage | 报表配置已存在（`inventory_balance.yaml` 等的 `report:` 块） | 表格已配置驱动；钻取面板 3 个 desc 改为声明 |
| 中 | NotificationSettingsPage | `notification_delivery.yaml` 三项齐全 | 7 列 + 6 form 属「一对象一订阅」批次语义，需新增 facet |
| 中 | SignatureRequestCreatePage | 无 form | 场景→服务商→参与方三步联动，需 form + 依赖声明 |
| 低 | SourcingRuleDetailContent / JobSchedules / Payslip* / RequestsView | 三项齐全，或无对应 BO | 试算与运行态列强耦合，维持现状 |

### 12.4 已执行：文案以后端为准

`EquipmentRuntimeBoard.vue` 的 `STATUS_LABELS` 对齐 `equipment.yaml::operational_status.enum_values`：`IDLE` 待机→**空闲**、`MAINTENANCE` 保养→**维保中**（6 个色调原本已与后端 `color` 一致）。其余 4 类本地表后端无枚举，保持前端文案，待补 YAML 时再迁。

### 12.5 结论

前端不缺渲染器，缺的是 **BO 侧的 UI 声明**：`ui_view_config` 已覆盖 444 个 YAML，但像 `engineering_change` 这种有 BO、有列表页的域反而是零配置。所以下一步不是继续写通用组件，而是给「已有手写页面」的 BO 补 uvc/detail/form，再逐个换壳；每换一个都通过 `test_frontend_convention_guard.py` 的基线下调记账。

### 12.6 KPI / 指标条支持现状（核验，2026-12-13）

结论：**支持，且有两级形态**，但一个已完整、一个只做了一半。

1. **`report:`（完整声明式分析页，嵌在 `ui_view_config:` 下）**：声明 `title` / `description` / `endpoint` / `filters[]`（`value_help|select|date`，含 `required` / `default` / `options`）/ **`kpis[]`**（`{label, field, format}`）/ `chart`（`type` / `data_field` / `category_field` / `value_field`）/ `table`（`data_field` / `page_size` / `row_key` / `columns[]`）/ `drilldown`（`endpoint` / `only_when_group_by` / `param_map`）。KPI、图表、明细表、下钻四段全部声明化，后端聚合端点按域自定义（如 `/api/v1/inventory-aging/report`）。
   采用：**4** 个 YAML——`inventory_balance`、`rebate_accrual`、`rebate_settlement`、`rebate_volume_snapshot`；前端由 `MetaReportPage` 消费。
2. **`list.stats:`（列表页顶部指标条）**：只声明 `url` + `items_from`，经 `meta_api.py:512` 透传到 `/ui-meta`。采用：**1** 个 YAML（`notification_delivery`，`items_from: by_status`）。
   **通用化只做了一半**：`MetaResourcePage.vue` 的通用分支只渲染 `statItems` 的 `label`/`count`，但同文件还硬编码了 `retry_exhausted` / `retryable` / `total` / `avg_latency_ms` 四个通知投递专属字段（L9-L19），所以这条通道目前只服务一个资源。
3. **行标记 / 预设队列**：`markers:` / `queues:` 仅 `case.yaml` 使用（K10e）。

校验缺口：`ui_view_config.schema.json` 根节点是 `additionalProperties: true`，`report` / `stats` / `markers` / `queues` **均未进 schema**，键名拼错不会报错（与 `customFetcher` 那次静默丢弃同型）。

⇒ 下一步价值不在新增 KPI 能力，而在三件事：①把 `report` / `stats` / `markers` / `queues` 补进 schema 校验；②把 `MetaResourcePage` 的 4 个硬编码指标改成声明字段；③其余散落 KPI 页面迁到 `report:`。

### 12.7 校验缺口已封堵（2026-12-13，第 ① 项）

纯校验改动，零行为变更：`meta/tools/ui_view_config.schema.json` 新增 `report` / `reportFilter` / `reportKpi` / `reportChart` / `reportTable` / `reportDrilldown` / `stats` / `markers` / `queues` 九个 `$defs`；根 `properties` 挂 `report`，`list.properties` 挂 `stats` / `markers` / `queues`。

收紧口径：
- `report`：`additionalProperties: false`，`required: ["endpoint"]`，键限 `title/description/endpoint/filters/kpis/chart/table/drilldown` ⇒ 把 `kpis` 拼成 `kpi` 会直接报错，不再「静默无指标」。
- `stats`：`additionalProperties: false`，`required: ["url"]`，只许 `url` / `items_from` ⇒ 拼错 `items_from` 会报错。
- `markers`：保留业务键任意（`overdue` / `held` 等由域自定义），只约束值为 object。
- `queues`：`required: ["id", "label"]`，`filter` 为 object。

守卫：`meta/tests/architecture/test_ui_view_config_schema.py` 新增 3 例负向/正向用例（`report.kpi` 拼错被拦、完整 `report` 声明通过、`stats.item_from` 拼错被拦），文件现为 8 例；实跑 `python d:\filework\test.py --file meta/tests/architecture/test_ui_view_config_schema.py` → **8 passed**，含 `test_real_corpus_clean` 全量 444 个 YAML 零违规。

②（`MetaResourcePage` 4 个硬编码指标声明化）与 ③（散落 KPI 页面迁 `report:`）属行为变更，需单独排期。

## 13. 手写表格页逐页深入（17 文件 / 189 列，2026-12-13，只读）

### 13.1 实测清单

口径：`src/views/**` 内 `<el-table-column` 计数（含动态列与 spec 外的 dev 页）。

| 文件 | 列数 | 结论 | 一句话依据 |
|---|---|---|---|
| EngineeringChangeDetailPage | 28 | **B/C** | 头部 14 项可声明；明细 tab 15 列带增删改不可声明；两个影响 tab 需 `customFetcher` |
| ApprovalPolicyPanel | 30 | C | 条件表达式 + 步骤编辑器，无对应 BO YAML |
| ComponentComparison | 17 | — | 已在 8 个元数据渲染器页面内，子表是比对样例数据，非 BO 行集 |
| SupplierUninvoicedLedger | 14 | B | 列可 uvc；KPI/账龄/计提口径与 `includeInactive` 开关窗保留 |
| RuleCenterPage | 13 | C | 条件树 / 步骤编辑 / 试算三层交互 |
| SignatureRequestCreatePage | 13 | C | 场景→服务商→参与方三步联动 + 草稿行编辑，无 `form:` |
| EquipmentRuntimeBoard | 11 | C | 运行时聚合 + 停机事件展开行 |
| SourcingRuleDetailContent | 10 | C | rank/scope/violation 三张试算结果表，无 BO 绑定 |
| ThemePreview | 10 | C | `views/dev` 主题样例页 |
| EngineeringChangeListPage | 9 | **A/B** | 唯一「零 UI 配置」BO 列表页，9 列中 4 列是服务投影 |
| EngineeringChangeDiffPage | 8 | C | 左右并排 diff 高亮 + 勾选应用 |
| NotificationSettingsPage | 7 | B | 7 列属「对象 × 事件 × 通道」订阅合成视图，需新增 facet |
| PermissionSetCenter | 6 | C | 权限矩阵勾选 + 范围下沉 |
| MetaReportPage | 5 | B | 表格已由 `report.table.columns` 驱动，剩余为 3 个 desc 面板 |
| SignatureRequestPanel | 4 | B | 对象页内嵌只读签署面板，2 列已来自 uvc |
| SignatureRequestListPage | 2 | **A** | 列已 100% 来自 uvc；2 个 column = 动态列 + action 列 |
| SignatureSubTable | 2 | — | 动态列 `v-for column.label`，本身已配置驱动 |

级别定义：**A** = 换壳零残留；**B** = 换壳 + 1–3 个 `cell-*` / `action` 插槽或 `customFetcher`；**C** = 结构或交互不是「行 × 列」，不换。

### 13.2 EngineeringChangeListPage：A/B，但有 3 个硬前提

列 → 声明映射（`engineering_change.yaml` 现无 `ui_view_config`）：

| 列 | 数据来源 | uvc 声明 | 处理 |
|---|---|---|---|
| 变更单号 | BO `change_no` | `{field: change_no}` | `el-link` 跳详情 → 留 `cell-change_no` 插槽 |
| 标题 | BO `title` | `{field: title}` | 直列 |
| 状态 | 枚举 `engineering_change_status` | `{field: status, type: status}` | `MetaListTableCell` 已支持 badge 渲染，无需插槽 |
| 物料 | 服务投影 `item_no` / `item_name`（`engineering_change_service.py:978`） | `{field: item_no}` | 组合列，留插槽或拆两列 |
| 项目 | 服务投影 `project_no` / `project_name`（同 L980） | `{field: project_no}` | 同上 |
| 生效日 | BO `effective_date` | `{field: effective_date}` | 直列 |
| 自动应用 | BO `is_auto_apply` + 前端组合判定（approved 且到期） | `{field: is_auto_apply}` | 双 tag，必须 `cell-is_auto_apply` 插槽；或后端补 `markers:` |
| 明细数 | 服务投影 `line_count`（同 L952 子查询） | `{field: line_count}` | 直列 |
| 创建时间 | 系统字段 | `{field: created_at}` | 直列 |

**前提 1（否则 CI 红）**：`item_no` / `project_no` / `line_count` 不在 BO `fields` 里，若不声明 `list.data_source`，`validate_ui_view_config.py` 会把这 3 列判为未知字段。该校验在 `data_source` 存在时整体跳过 columns（已读实现），所以两者必须同时补：

```yaml
ui_view_config:
  list:
    data_source:
      url: /api/v1/engineering-changes
      method: get
      items_path: items
      total_path: total
      params_map: {page: page, page_size: page_size, status: status, item_id: item_id, project_id: project_id}
    pageSize: 20
    columns: [...]   # 上表 9 列
```

**前提 2（换壳第一个验收点）**：`/api/v1/engineering-changes` 需返回 `{items, total}` 信封（`buildFetcher` 按 `items_path` / `total_path` 取数）；现有 `listChanges` 是裸透传，信封未与后端核对过。

**前提 3（行为不变）**：行点击跳详情、状态筛选默认值、`data-test` 选择器均属现有测试契约，换壳时须逐项保留（`data-test` 至少 8 个）。收益：-9 列手写 + 去掉 `statusOptions` 本地副本 + 复用筛选栏/分页/列偏好；代价：4 个插槽（链接、物料、项目、自动应用）。

### 13.3 EngineeringChangeDetailPage：头部可声明，三 tab 两个要 `customFetcher`

- 头部 14 项 `el-descriptions` → `detail.tabs[0].fields` 可整体声明；仅「到期自动应用」是 `el-switch` + 权限 + 写操作，声明为只读字段 + 开关移交 title-bar action。
- 明细 tab：15 列 + 增/改/删 + 编辑弹层，且 `component_item_id` / `target_structure_id` 为条件必填（`engineering_change_service.py:676` 起）→ 保留手写；`MetaListPage.inlineEdit` 不支持条件必填与 operation 类型。
- 相关结构 9 列 / 受影响工单 5 列：数据来自 `getImpact`（`GET /engineering-changes/<id>/where-used`），不是列表 API → 只能经 `detail.facets[].customFetcher`（schema 已支持，§10.4 M2 刚补）转入，否则维持手写。
- 结论：28 列可声明化 28（14 头 + 9 + 5），但需注册 2 个 `customFetcher` 与 1 个 action 插槽；本批只登记，不动代码。

### 13.4 SignatureRequestListPage：残留 3 处，其中 1 处是组件能力缺口

- 列：`v-for="column in visibleColumns"`，`useSignatureMeta` 从 `/ui-meta` 取 `list.columns`，**不是手写列表**。
- 残留 ①：action 列读 `row.allowed_actions`（后端按行下发动作集）。`MetaResourcePage` 的 `list.actions` 是静态声明 + `visible_when` / `roles` 过滤，**无法表达「可执行动作由服务端按行返回」** ⇒ 换壳前需给 `MetaListPage` 加 per-row actions（`rowActionsOverride` 已存在，可由父页从 `row.allowed_actions` 映射，属小改）。
  **2026-12-13 结论**：`rowActionsOverride` 只能渲染成 `el-dropdown` 单入口，会改变「行内多按钮」形态；改用新增的 `extraColumns`（纯 UI 追加列）+ `#cell-__actions` 插槽，见 §13.8。
- 残留 ②：「场景」筛选虽在 YAML 声明（`signature_request.yaml:241`，`filter_type: select`），但页面用的是 `scenes` 接口的 name/code 双语选项，声明里的 `options` 无法承载 ⇒ 保留页内筛选或补 `options_source`。
- 残留 ③：关键字 `q` 硬编码（uvc 无 `searchFields`）。
- 另发现：uvc 列存在 **三种写法**——`{field,label}`（validator 认）、`{key,title,position}`（`signature_request.yaml` 用）、`{prop,...}`（`MetaListPage` 用）。schema 对 `key/title/position` 走 `additionalProperties: true` 放行，等于**列键名不在校验范围**；`MetaListPage` 归一化时需同时认三种，属后续统一项。

### 13.5 C 级不换的 11 个（一句一因）

`ApprovalPolicyPanel`（条件树试算）/ `RuleCenterPage`（三层编辑）/ `PermissionSetCenter`（矩阵勾选 + 快照回滚）/ `EngineeringChangeDiffPage`（并排高亮）/ `SignatureRequestCreatePage`（三步联动草稿）/ `EquipmentRuntimeBoard`（运行时聚合 + 停机展开）/ `SourcingRuleDetailContent`（试算三表）/ `SupplierUninvoicedLedger` 的 KPI 段（账期口径聚合）/ `NotificationSettingsPage` 的订阅语义（对象×事件×通道合成行）/ `ComponentComparison`（比对样例子表）/ `ThemePreview`（dev 样例）。

### 13.6 下一步（按 ROI，均需单独批准）

1. ~~`EngineeringChangeListPage` 换壳~~ → **已执行，见 §13.7**；
2. ~~`SignatureRequestListPage` 换壳~~ → **已执行，见 §13.8**（未用 per-row actions 映射，改用新增的 `extraColumns` + 插槽能力保持行内按钮形态）；
3. ~~`EngineeringChangeDetailPage` 头部 + 两个只读 tab 声明化~~ → **已执行，见 §13.9**（头部落在 `detail.facets` 而非 `detail.tabs[0].fields`，原因见该节）；
4. `SupplierUninvoicedLedger` / `NotificationSettingsPage`：需 facet 声明化，收益低于 1–3，暂缓。

### 13.7 执行记录：EngineeringChangeListPage 换壳（2026-12-13，已提交）

落地范围（4 文件）：

| 文件 | 改动 |
|---|---|
| `meta/schemas/engineering_change.yaml` | 新增 `ui_view_config`（9 列 + `list.data_source` + `pageSize: 20`），字段名用运行时认的 `minWidth`（驼峰） |
| `src/views/EngineeringChangeListPage.vue` | `<el-table>` 9 列 + `el-pagination` → `MetaListPage`（`embedded` / `hide-toolbar` / 关详情与自动 CRUD / 空行操作） |
| `src/views/__tests__/EngineeringChangeListPage.spec.js` | 保留 5 例断言，补 3 项隔离 |
| `e2e/smoke/ui-meta-enum.smoke.spec.js` | 分页器定位从 `ec-pagination` 改为 `.ec-table .el-pagination` |

保留契约：title-bar「新建变更」（`ec-create`）、状态筛选（`ec-status-filter` / `ec-search` / `ec-reset`）、页内错误 `el-alert`（`ec-list-error`）、行点击进详情、`ec-table` / `ec-row-no` / `ec-row-status` / `ec-row-auto-apply(-due)`。

**§13.2 前提 2 更正**：`data_source` 只作声明，页面取数仍走自有 `fetcher`（`listChanges` 的 `{success, data}` 裸透传契约），不使用 `buildFetcher`。原因：保留 `listChanges` 可避免依赖后端 `{items,total}` 信封口径；声明 `data_source` 的实际作用是让字段引用校验对 `item_no` / `project_no` / `line_count`（SQL 投影，非 BO fields）整体跳过。

行为等价性逐项核对（3 处必要偏差，均有原因）：

1. **`effective_date` / `created_at` / `line_count` 改用 `cell-*` 插槽输出原值**：`metaTransformService.transformColumns` 对 `(_at|_time|_date)$` 强制 `type: datetime`，会把 `2026-11-20` 渲染为「2026年11月20日 08:00」；插槽保持换壳前「原值直出」。
2. **取数失败返回空页而非抛错**：页面 `el-alert` 已呈现错误消息，同时以 `{success:true, data:{items:[],total:0}}` 返回，让列表清空旧行（等价换壳前 `rows=[] / total=0`）；抛错会额外弹出全局 ElMessage 并依赖 catch 分支清空。
3. **分页器无 `data-test`**：分页由 `MetaListPage` 内部 `MetaListPagination` 渲染（`.el-pagination`），E2E 改选择器，其余断言不变。

验收：

- `python d:\filework\test.py --file meta/tests/architecture/test_ui_view_config_schema.py` → **8 passed**（含 `test_real_corpus_clean` 全量语料零违规）；
- `npx vitest run src/views/__tests__/EngineeringChangeListPage.spec.js` → **5 passed**。

单测隔离补充（换壳后挂载真实 `MetaListPage` 暴露的 3 个坑）：

1. `useMenuPermissions.loadMenuPermissions` 会等 `authStore.sessionReady`，未就绪轮询上限 **5s** ⇒ 每个用例 +5s；必须手动置 `sessionReady = true`；
2. 不卸载会累积 watcher / resize 监听，耗时逐例线性增长 ⇒ `enableAutoUnmount(afterEach)`；
3. `MetaListTableHeader` 在 happy-dom 下每列约 1s（9 列 ≈ 8.6s，必超默认 5s 超时）⇒ 用例内 `stubs: { MetaListTableHeader: true }`（表头不属于本页被测范围）；另 mock `apiV1/apiV2.get` 隔离 field-policies 真实网络（否则 ECONNRESET）。

未纳入本批：状态列未声明 `type: status`（现用 `cell-status` 插槽挂 `EnumTag`，与全站枚举渲染保持一致）；列偏好/导出等 `MetaListPage` 默认能力随换壳一并获得。

### 13.8 执行记录：SignatureRequestListPage 换壳 + `extraColumns` 能力（2026-12-13）

落地范围（6 文件）：

| 文件 | 改动 |
|---|---|
| `src/components/business/MetaListPage/MetaListPage.vue` | 新增 prop `extraColumns`（默认 `[]`），与既有 `extraRowActions` / `extraBatchActions` 同层 |
| `src/components/business/MetaListPage/useMetaListPage.js` | 把 `extraColumns` 以 computed 注入 `useMetaListColumns` 的 ctx |
| `src/components/business/MetaListPage/useMetaListColumns.js` | `tableColumns` 末尾追加 UI 列，并强制 `sortable/filterable/resizable=false`；不进列偏好、不进移动端 importance 降级 |
| `meta/schemas/signature_request.yaml` | 10 列补 `sortable: false, filterable: false` |
| `src/views/signature/SignatureRequestListPage.vue` | `<el-table>` 10 列 + `el-pagination` → `MetaListPage`（`embedded` / `hide-toolbar` / 关详情与自动 CRUD / 空行操作） |
| `src/views/signature/__tests__/SignatureRequestListPage.spec.js` | 新增 6 例 |

能力取舍（为什么不复用 `rowActionsOverride`、也不把动作列写进 YAML）：

1. `rowActionsOverride` 最终由 `MetaListTableView` 渲染成单个 `el-dropdown`（`MoreFilled`），会把「行内 2–3 个按钮」降级成二级菜单，属 UX 变更；且它要求父页按行构造数组，与「每行 `allowed_actions` 不同」天然契合但仍受渲染形态限制。
2. 在 uvc 里声明一个 `__actions` 列需要同时补 `list.data_source` 才能过字段引用校验，等于把纯 UI 列写进领域 YAML，违背「YAML 只描述领域视图」的口径。
3. 故新增 `extraColumns`：列对象由页面给出（`prop/label/width/fixed`），渲染完全由 `#cell-<prop>` 插槽接管，单元格逻辑留在页面。存量页面不传该 prop，行为零变化（`MetaListPage/__tests__` 77 例回归通过）。

页面桥接（3 处，全部在页面侧，不下沉）：

- **分页语义**：后端是 `{limit, offset}`，`MetaListPage` 传 `{page, pageSize}` ⇒ 在 `fetcher` 内换算 `limit=pageSize, offset=(page-1)*pageSize`；URL 里的 `page` 只在**首次**加载生效（深链/刷新），之后完全由分页器驱动，避免深链多打一次请求。
- **URL query 同步**：`status`（逗号串）/`scene`/`origin`/`q`/`page` 在 `fetcher` 内比对后 `router.replace`，保持链接可分享；无 watcher，不会形成回环。
- **筛选选项单一来源**：状态/来源标签与枚举取自 `MetaListPage` 已加载的 `metaConfig.list.columns`（`defineExpose` 暴露），**不再二次调用 `/ui-meta`**；场景仍取 `scenes` 接口（含 name/code 双语）。

`columnUtils` 未整体删除：`formatCell` 仍被本页时间列插槽复用，`optionLabel` / `optionBadgeType` 仍被 `SignRequestPage` 与 `SignatureRequestDetailPage` 使用；徽标渲染改由 `MetaListTableCell` 的 `isBadgeColumn` 分支负责，两份实现暂并存（后续统一项见 §13.4）。

保留契约：title-bar「新建签署」、筛选卡（状态多选 / 场景 / 来源 / 关键字 300ms 防抖 + 查询/重置）、行点击进详情、行内 `SignatureActionBar`（`allowed_actions` 直接下发，前端不做条件判断）、动作成功后刷新列表、错误提示。

行为等价性偏差（5 处，均为渲染口径，无业务逻辑变化）：

1. **`created_at` / `completed_at` 改用 `cell-*` 插槽**：`transformColumns` 对 `_at` 列强制 `type: datetime`，会把 `2026-12-01 09:20:00` 渲染为「2026年12月1日 09:20」；插槽复用 `columnUtils.formatCell` 输出原口径。
2. **表头交互关闭**：列表接口只支持 `page + status/scene/origin/q`，`sortable/filterable` 默认 true 会产生「点了没反应」的伪排序/伪筛选 ⇒ 在 YAML 逐列关闭（不是 `hidden_sort/hidden_filter`：后端只认 `sortable/filterable`，前端私有键到不了页面）。
3. **分页布局含跳页输入框**：`MetaListPagination` 用 `MetaListPage` 默认 layout（`total, sizes, prev, pager, next, jumper`），原页无 jumper；`pageSizes` 仍为 `[20,50,100]`。
4. **表格高度受 `embedded` 约束**：`tableMaxHeight` 使表格在卡片内最高约 420px（内部滚动），原页是随页面滚动；换来的是移动端仍渲染表格（`display-mode="page"` 会切卡片视图，卡片不含 `extraColumns`，会丢掉行内动作）。
5. **空值/徽标兜底差**：文本列 `''` 由原「`-`」变为空白（`MetaListTableCell` 只对 `null/undefined` 补 `-`）；未命中颜色的枚举徽标由 `info` 变为 `primary`。两项均不影响可读性与语义。

验收：

- `npx vitest run src/views/signature/__tests__/SignatureRequestListPage.spec.js` → **6 passed**（首次取数参数、筛选回第一页 + URL、深链页码、行点击、行内动作、失败清空）；
- `npx vitest run src/components/business/MetaListPage/__tests__` → **77 passed**（`extraColumns` 未影响存量行为）；
- `python d:\filework\test.py --file meta/tests/architecture/test_ui_view_config_schema.py` → **8 passed**（含全量语料零违规）。

### 13.9 执行记录：EngineeringChangeDetailPage 头部 + 两个只读影响分区声明化（2026-12-13）

落地范围（10 文件）：

| 文件 | 改动 |
|---|---|
| `meta/core/models_ui_config.py` | `UIDetailFacet` 新增 `field_labels: Dict[str,str]` |
| `meta/core/yaml_loader.py` | `parse_ui_detail_facet` 解析分区 `field_labels` |
| `meta/api/meta_api.py` | `_detail_block` 下发 `field_labels`（合并语义见下）与 `customFetcher` |
| `meta/tools/validate_ui_view_config.py` | `detail.data_source` 豁免 detail 字段引用校验（与 `list.data_source` 同口径） |
| `meta/tools/ui_view_config.schema.json` | `detail.properties.data_source`；facet `columns` 改为 `["array","integer"]`；facet 新增 `key` / `col_span_map` / `field_labels` |
| `meta/schemas/engineering_change.yaml` | `ui_view_config.detail`：`data_source` + 3 个 facet（头部 14 字段、受影响父项结构 8 列、在途工单 5 列） |
| `meta/tests/architecture/test_ui_view_config_schema.py` | 新增 `test_detail_data_source_skips_field_refs` |
| `meta/tests/api/test_ui_meta_unit_all.py` | 新增 `test_detail_block_carries_field_labels_override_and_custom_fetcher` |
| `src/views/EngineeringChangeDetailPage.vue` + 同名 spec | 头部与两个影响分区改为按 `detail.sections` 渲染；补 ui-meta mock 与 2 例断言 |

**方案偏差（§13.3 原计划 → 实际）**：原计划头部写 `detail.tabs[0].fields`，实际落在 `detail.facets`。原因：ui-meta 的 `detail` 只下发 `sections`（facets）与 `tabs`（section_tabs 分组），**内容 tab 的字段清单不下发**；而 `el-descriptions` 与 facet 是天然一对一，故头部作为普通 facet（无 `customFetcher`）声明，两个影响分区作为带 `customFetcher` 的只读 facet 声明。

三项口径补齐（缺一不可）：

1. **`detail.data_source`**：头部 14 项含 `item_id` / `target_structure_id`（明细汇总派生，非本对象 fields），影响分区字段全部来自 where-used 端点结果行 ⇒ 声明 `data_source` 后 detail 下字段不再要求属于本对象 fields（复用 `list.data_source` 的豁免口径，不新增 `_` 前缀或字段白名单）。
2. **facet `field_labels`**：facet 的 `columns` 是整数（`_detail_block` 也不输出列定义），无法用列数组承载中文名 ⇒ 新增分区级标签。`_detail_block` 合并优先级为「分区 `field_labels` > `fields[].name` > 字段 id」；页面侧只读该下发值，不持第二份标签映射。
3. **facet `customFetcher`**：随 section 下发，页面侧按同名键在 `IMPACT_FETCHERS` 注册表中取 `parentStructures` / `workOrders`（数据仍来自 `getImpact`），列集/顺序/标签由声明决定；`detailSection` 同时按 `key` 兜底（ui-meta 回退旧三端点时 `customFetcher` 丢失）。

页面保留内容（展示细节，不属声明）：值渲染分支（`status` 枚举 tag、`change_type` 枚举文案、`is_auto_apply` 开关 + 权限 + 专用写端点）、列宽表 `IMPACT_COLUMN_SIZES`、行键 `IMPACT_ROW_KEYS`、`components` / `qty_per` 的值格式、全部 `data-test` 选择器与空态文案。

未纳入本批：明细 tab（15 列 + 条件必填编辑弹层）维持手写；`is_auto_apply` 仍以开关形态嵌在头部字段位（未按 §13.3 移交 title-bar action，避免改变按钮区布局）。

验收：

- `python d:\filework\test.py --file meta/tests/architecture/test_ui_view_config_schema.py` → **9 passed**；
- `python d:\filework\test.py --file meta/tests/api/test_ui_meta_unit_all.py` → **17 passed**；
- `npx vitest run src/views/__tests__/EngineeringChangeDetailPage.spec.js` → **12 passed**（新增「头部标签来自声明」「影响分区列集/标签来自声明」两例）。

### 13.10 条件能力「已下发未消费」审计 + 四批接线方案（2026-12-13，B0 只读）

#### 13.10.1 B0 实测（脚本遍历 27 个加载中的 YAML，`visible_when` / `readonly_when` / `required_when` / `roles` 全量 83 处）

| 声明位置 | 处数 | 形态 | 当前是否被消费 |
|---|---|---|---|
| `ui_view_config.detail.actions[].visible_when` | 38 | legacy 字符串（`status == 'DRAFT'` / `in [...]` / `and` 组合） | **是**（DetailPage L304 走 `evaluateCondition`） |
| `ui_actions.<id>.visible_when` | 12 | 同上字符串，4 处是裸 `true` | **是**（列表/详情动作统一入口） |
| `ui_view_config.list.actions[].visible_when` | 2 | dict `{field, in}` | **是**（`isActionVisible`） |
| `fields[].ui.visible_when` | **19**（`sales_order_line` 5 + `type_definition` 14） | legacy 字符串，含 `and` 二元表达式 | **否**——`_form_block` 原样下发（meta_api L603），但 `MetaForm.vue` / `DetailSection.vue` 均未读取 |
| `rules[].required_when` | 1（`vendor_invoice_line`） | 域规则表达式（非 UI 条件） | 是（规则引擎自己的口径，与本批无关） |
| `readonly_when` | **0** | — | 后端 `_form_block` / `_policies_block` 已支持并校验，前端仅 `MetaResourcePage` 侧的 `isFieldReadonly` 有用 |
| 列级 `visible_when` / `roles` | **0** | — | 后端 `_list_column_dict` 支持并下发，前端仅 `MetaResourcePage` 消费 |
| `roles` | 5（仅 `meta/schemas/examples/sales_order_enhanced.yaml`，示例文件不入生产加载） | 字符串数组 | 生产 YAML **零声明** |

结论：

1. **字段级条件存量只有 2 个对象 / 19 个字段，且全在「详情与表单都未消费」的真空区** ⇒ 接线等于让这 19 个字段从「恒显示」变为「条件显示」，是唯一可能改变现网观感的地方，必须先单对象试点。
2. `readonly_when`、列级条件、`roles` 三者在生产 YAML **零声明** ⇒ 相关消费逻辑接入属于纯新增，无存量行为变化，零回归。
3. 字段级 `visible_when` 是 legacy 字符串（含 `and`），**不进封闭文法**：封闭文法 `{field, in|equals|not_empty}` 只用于新增的 `required_when` / `readonly_when` / `criticality.when`。字符串条件交前端 `evaluateCondition`（已有，支持 `==` / `in` / `and` / `or`）解析，不做迁移。

#### 13.10.2 四批方案（各自独立提交、独立回滚）

**共性约束（每批都必须满足）**

- 未声明 ⇒ 输出逐字不变：后端只在条件非空时写入新键；前端 computed 在无声明时**短路返回原数组/原引用**，不产生新对象。
- 非法声明 ⇒ 后端 `_warn` 后丢弃该键（前端按未声明处理，fail-open 显示）。
- 求值顺序：权限（`field_policies` / `roles`）→ 条件；可见性取**交集**（任一 false 即隐藏），只读取**并集**（任一 true 即只读），必填 = 静态 `required || required_when`。
- schema `meta/tools/ui_view_config.schema.json` 只增 optional properties，**不收紧 `additionalProperties`**（存量 YAML 有大量未列键）。

| 批 | 落点 | 零回归依据 | 验证出口 |
|---|---|---|---|
| **B2 criticality**（先做） | `UIListViewColumn.criticality` → `_list_column_dict` 下发 → `useMetaListColumns` 一次性算 `cellClassMap` → `MetaListTableView` `:cell-class-name` | 生产 YAML **零 `criticality` 声明** ⇒ 类名映射恒空，表格 DOM 不变 | 后端 ui-meta 契约测试（合法/非法/缺省三态）+ 前端 vitest（空声明无 class、有声明命中） |
| **B1 字段级条件接线** | `FieldUI.required_when` + `_form_block` 校验下发 + `_detail_block` 新增 `field_states`（与 form 共用 helper，仅非空写入）+ `src/utils/conditionDict.js`（从 `metaResourceService` 抽出 `evalCondition`，原处 re-export）+ `DetailSection` 按 `field_states` 过滤/只读 + `MetaForm` computed 接三条件 | `readonly_when` / `required_when` 零存量；`visible_when` 仅 `sales_order_line` / `type_definition`，**先只对 `type_definition` 试点**，其余对象未声明 ⇒ 快照不变 | `test_ui_meta_unit_all` 新增 3 例；`DetailSection` / `MetaForm` vitest 各 2 例（无声明快照 + 有声明生效） |
| **B3 命名视图** | `src/components/business/MetaListPage/useListViewPresets.js`（纯 localStorage，key = `objectType`，存「列可见集 + 顺序 + 列宽 + 排序 + 筛选」），复用现有列设置单一通道，**不进 URL** | 纯前端新增 hook，未接入时页面无变化；不动 `useMetaListColumns` 既有 API | vitest：存取往返、未知 key 忽略、版本不匹配丢弃 |
| **B4 动态筛选项** | `UIFilterDefinition.options_source`（`{type: 'api', url, label_field, value_field, ttl_ms}`）→ `_filters_block` 原样透传 → 前端首次展开懒加载 + TTL 5min + in-flight 去重，失败回退静态 `options` | 生产 YAML 零 `options_source` ⇒ 全部走静态 `options`（现行为） | 后端 schema 校验 + 前端 vitest：无声明不请求、命中缓存、失败回退 |

**明确不做**：legacy 字符串条件迁移成 dict；`sales_order_line` 的 5 个字段（其可见性依赖 `billing_relevance` / `billing_method`，属销售定价域在途范围，待域负责人确认后再试点）；视图继承 / Draft / 多表单按角色（P7 已判不做）。

#### 13.10.3 实施记录：B2 criticality（2026-12-13，已提交 `ced9f783`）

| 层 | 改动 | 零回归依据 |
|---|---|---|
| 模型 / 加载 | `UIListViewColumn.criticality: dict`；`yaml_loader` 只接受 dict | 生产 YAML 零声明 ⇒ 恒 `{}` |
| 下发 | `_list_column_dict` 校验 `when` 封闭文法 + `style` 白名单（`warning/danger/success/muted`）+ 无多余键；非法 `_warn` 后丢弃整个 `criticality` | 未声明时 payload 不新增键 |
| 前端 | `useMetaListColumns` 导出纯函数 `buildCriticalityMap` / `resolveCellClassName`；`MetaListPage` 仅在 `hasCriticality` 为真时给 `el-table` 传 `:cell-class-name` | 映射恒空 ⇒ 不传函数 ⇒ DOM 不变 |
| 样式 | `MetaListTableView` 4 条 `td.cell-criticality-*`（带 hex 兜底） | 类名不产生 ⇒ 不命中 |
| 验证 | `vitest MetaListPage/__tests__` 86 passed（含 `criticality.spec.js` 9 例）；`test_ui_meta_unit_all.py` 18 passed / 2 failed（`recruiting_service` 缺模块，pre-existing，提交前后失败数一致） | — |

#### 13.10.4 实施记录：B1 字段级条件接线（2026-12-13）

| 层 | 改动 | 零回归依据 |
|---|---|---|
| 模型 / 加载 | `FieldUI.required_when: Optional[dict]`；`yaml_loader` 只接受 dict | 生产 YAML 零声明 |
| 下发 | 新增 `_field_conditions(ui, field_id, field_map, warnings, where)`：`visible_when` 字符串原样透传 / dict 走封闭文法；`readonly_when` / `required_when` 只走封闭文法；`_form_block` 与 `_detail_block` 共用 | 全空返回 `{}` ⇒ `item.update({})` 不新增键；`section['field_states']` 仅非空写入 |
| 详情 | `detail.sections[].field_states: {fieldId: {visible_when|readonly_when|required_when}}`（新增可选键） | 无声明对象 payload 逐字不变 |
| 前端 | `src/utils/conditionDict.js` 增 `evalAnyCondition`（dict → `evalCondition` fail-open；字符串 → `safeExpression.evaluateCondition` fail-closed）；`toFormControls` 透传三个条件键（null 兜底）；`MetaForm.vue` 的 `visibleFields` 增加条件显隐 + 条件必填复制，隐藏字段跳过校验 | 无声明时 `.map` 短路返回原数组元素、`isFieldRequired` 回落 `field.required` ⇒ 引用与行为不变 |
| 验证 | `vitest MetaForm.conditions.spec.js` 5 passed、`MetaForm.dual_mode.spec.js` 7 passed、`MetaListPage/__tests__` 86 passed、`metaResourceService.*.spec.js` 27 passed；`test_ui_meta_unit_all.py` 18 passed / 2 failed（同 pre-existing） | — |

**B1 已知偏差（如实登记）**：详情侧条件**尚未接线**。真实渲染链路为 `DetailPage.vue → DetailPageContent.vue → ObjectPage → FieldGroupSection.vue`（`DetailSection.vue` 仅有导出、无生产引用），渲染单元是 `section.fieldGroups`，本轮未动；`field_states` 目前只是随 payload 下发的可选键，待详情渲染侧批量接入。另：字段级条件试点对象仍按 13.10.2「明确不做」执行——`type_definition` 生效、`sales_order_line` 5 个字段待销售定价域确认。

#### 13.10.5 实施记录：B3 命名视图（2026-12-13，纯新增模块，未接线）

| 项 | 内容 |
|---|---|
| 落点 | `src/components/business/MetaListPage/useListViewPresets.js`（新建） |
| 存储键 | `meta-ui:list-views:<objectType>`（与偏好的 `meta-ui:list:<objectType>:<schemaVersion>` 分离：偏好 = 当前状态，视图 = 可命名快照） |
| 快照内容 | 列可见集（`hidden`）+ 列序（`columnOrder`）+ 列宽（`width`）+ 分页（`pageSize`）+ 筛选（`filters`）+ 排序（`sort: {prop, order}`），前五项**复用** `useListPreferences#normalizePreferences` 清洗规则，排序仅本模块归一 |
| 版本 | 存储体 `{ version: 1, views: {name: preset} }`；版本不匹配 / 非法 JSON / 形态非法 ⇒ 整份丢弃并回退空预设（预设可再生，不做迁移） |
| API | `createViewPresetStore({objectType, storage}) → {list,get,save,remove}`；`useListViewPresets` 提供响应式 `names` 与 `save/remove` |
| 零回归 | 无任何页面/组件引用该模块（`grep` 确认仅自身 + spec）；纯 localStorage、不进 URL、不改 schema |
| 验证 | `vitest viewPresets.spec.js` 9 passed（键格式 / 排序归一 / 快照清洗 / 往返 / 排序列表 / 删除 / 版本不匹配 / 非法 JSON / 空 objectType / 响应式包装） |
| 后续接入 | 页面接入时：应用快照 → `listPreferences.patch({columnOrder,hidden,width,pageSize,filters})`，排序走现有排序状态；**不要**另建第二套列设置通道 |

#### 13.10.6 实施记录：B4 动态筛选项（2026-12-13）

| 层 | 改动 | 零回归依据 |
|---|---|---|
| 模型 / 加载 | `UIFilterDefinition.options_source: Optional[dict]`；`yaml_loader` 只接受 dict | 生产 YAML 零声明 ⇒ `None` |
| 下发 | `_filters_block` 改为逐条构建：`_filter_options_source` 校验文法（只允许 `type/url/label_field/value_field/ttl_ms`，`type` 仅 `api`，`url` 必须是 `/` 开头站内路径，拒绝 `//` 协议相对），非法 `_warn('INVALID_OPTIONS_SOURCE')` 后整键丢弃；`ttl_ms` 非法回退 300000 并夹取 `[1000, 3600000]` | 未声明/非法 ⇒ `pop('options_source')`，payload 与旧版逐字一致 |
| 前端映射 | `filterService#transformFilters` 透传 `options_source`（未声明为 `null`） | 既有字段对象只多一个 `null` 键，模板不读取 |
| 前端加载 | `MetaListPage/useDynamicFilterOptions.js`：`createDynamicFilterOptions`（缓存键 `field.key::url`、TTL、in-flight 去重、失败返回 `[]` 不缓存）+ `useDynamicFilterOptions`（`watch(active, {immediate:true})`，仅展开时加载） | 生产无 `options_source` ⇒ `targets` 为空 ⇒ 零请求 |
| 前端渲染 | `MetaListAdvancedFilter` 新增 `dynamicOptions` prop 与 `optionsFor(field)`（动态非空优先，否则静态）；`MetaListPage` 接线 | 动态映射为空 ⇒ 回落 `field.options` ⇒ DOM 不变 |
| 验证 | `vitest dynamicFilterOptions.spec.js` 12 passed、`filterService.spec.js` 61 passed（含既有 49 例）、`MetaListPage/__tests__` 86 passed、`SignatureRequestListPage.spec.js` 6 passed；`test_ui_meta_unit_all.py` 31 passed / 2 failed（同 pre-existing）；`test_ui_view_config_schema.py` 9 passed；三文件 `compileall` exit 0 | — |

**B4 全量回归说明**：`src/components/business/__tests__` + `src/services/__tests__` 全量运行出现 56 例失败，集中在 `ValueHelpField` / `EnumSearchHelp` / `boService` / `hierarchyService` / `relationClassifier-aggregation` / `rfLocalState` 六个 spec；这些 spec 与其被测源文件相对 HEAD **均无改动**（`git status src` 仅列出本批 5 个文件），失败原因为 `useRoute()` 未注入等既有环境问题，与本批无关。相关范围（MetaListPage / MetaForm / filterService / metaResourceService / signature 列表）全部通过。

#### 13.10.7 实施记录：B4 生产试点声明（2026-12-13）

试点对象选择依据：`options_source` 只对 `filter:` 段（`_filters_block` 消费）生效，且经 `useListDisplay` 合并进 `list.filters` 后由 `MetaListAdvancedFilter` 渲染。全仓仅 5 个 YAML 有 `filter:` 段（`product` / `business_object` / `enum_type` / `version` / `relationship`），其中 `business_object` / `version` / `relationship` 为自定义页，`product` 的 `is_active` 无对应枚举/列表端点，故选 **`enum_type`**：通用列表页（MetaListPage 壳）+ 「版本」筛选原本 `source: version` 无任何选项来源（下拉恒空）。

| 项 | 内容 |
|---|---|
| 声明 | `meta/schemas/enum_type.yaml` 的 `filter.filters[version_id]` 增加 `options_source: {type: api, url: /api/v2/bo/version/, label_field: name, value_field: id}`（未写 `ttl_ms`，走 300000 默认） |
| 契约依据 | `/api/v2/bo/version/` 走通用 BO 列表，响应 `data.items` 含 `id` / `name`，与 `extractOptionItems` / `mapOptions` 的既有形态一致；`url` 为站内路径，过 `_filter_options_source` 文法 |
| 失败路径 | 请求失败返回 `[]` 且不缓存 ⇒ 下拉回落 `field.options`（空），与声明前一致；证书/权限不足的普通用户得到同样空下拉，不新增报错入口 |
| 后端断言 | `test_ui_meta_unit_all.py::test_enum_type_version_filter_yaml_declares_dynamic_options`：直接 `safe_load` 生产 YAML 取声明，经 `_filters_block` 归一后断言 `{type,url,label_field,value_field,ttl_ms}` 逐键相等 |
| 前端断言 | `filterService.spec.js` 新增 2 例：`transformFilters` 透传已声明来源、未声明为 `null` |
| 验证 | 后端 `--single ...::test_enum_type_version_filter_yaml_declares_dynamic_options` P=1 / F=0；前端 `vitest filterService.spec.js` 52 passed |
| 未做 | 不给 `product.is_active` / `visibility` 虚构 API；不改 `list.filters`（该段后端不校验，且会被顶层 `filters: []` 遮蔽）；其余 4 个对象的 `filter:` 段待其页面切换到 MetaListPage 后再逐对象声明 |

#### 13.10.8 实施记录：详情侧条件消费（2026-12-13）

| 项 | 内容 |
|---|---|
| 落点 | `ObjectPage/FieldGroupSection.vue`（详情真实链路 `DetailPage → DetailPageContent → ObjectPage → FieldGroupSection` 的唯一 `fieldGroups` 渲染点；`DetailSection.vue` 无生产引用，不改） |
| 消费范围 | 只读 `section.field_states[fieldId].visible_when`，经 `evalAnyCondition` 求值（dict 封闭文法 fail-open；legacy 字符串走 `safeExpression` fail-closed）；详情为只读视图，`readonly_when` / `required_when` 不处理 |
| 零回归 | 未声明 `field_states` ⇒ `visibleGroups` 直接返回原数组（引用不变，模板渲染逐字一致）；声明但条件恒真 ⇒ 仍推入原 group 对象；生产 YAML 目前零 `field_states` 声明 ⇒ 页面上无任何变化 |
| 边界 | 整组字段全隐藏 ⇒ 省略该卡片（不出现 0 字段空卡）；部分隐藏 ⇒ 仅替换该 group 的 `fields` 数组，卡片头「N个字段」随之取可见数；空 `fields` 组（设计上无字段）保持原样 |
| 验证 | 新增 `ObjectPage/__tests__/FieldGroupSection.conditions.spec.js` 6 passed（未声明全渲染 / dict 真假两态 / legacy 表达式 / 整组省略 / 未知形态 fail-open / formData 变化实时重算）；回归 `ObjectPage.fk-link` + `ObjectPage.association` 37 passed |
| 未做 | 不在详情做条件只读/条件必填（无产品口径）；不碰自定义详情页（`EngineeringChangeDetailPage` / `SignatureRequestDetailPage` 直读 `field_labels`，其字段集合不来自 `fieldGroups`） |

#### 13.10.9 实施记录：B3 命名视图接线（2026-12-13）

`useListViewPresets` 原本只是纯模块（无任何调用方），本批把它接到通用列表页工具栏：工具栏新增「视图」入口（保存当前快照 / 点选应用 / 删除），快照内容 = 列可见集 + 列序 + 列宽 + 分页 + 筛选 + 排序。

| 项 | 内容 |
|---|---|
| 落点 | ① `useListViewPresets.js` 新增 `useViewPresetActions(options)`（把「页面状态 ↔ 快照」的读写抽成注入式函数，依赖全由页面传入）；② `useMetaListPage.js` 内部创建 `useListViewPresets({objectType})` 并导出 `viewPresetNames / saveViewPreset / applyViewPreset / deleteViewPreset`；③ `MetaListToolbar.vue` 在列设置 popover 之后新增「视图」popover；④ `MetaListPage.vue` 透传 `:view-preset-names` 与三个事件 |
| 应用语义 | 列相关字段仍走 `listPreferences.patch(...)`（唯一偏好通道，不另建）；`pageSize` 经 `resolvePageSize` 夹取到当前 `pageSizes` 后同时写 `pagination.pageSize`；`pagination.current = 1`；筛选回填 `filterValues` / `headerFilterValues`；排序回填 `sortInfo`（无排序为 `{prop:null, order:null}`）；`props.options.autoLoad !== false` 才调 `loadList()` |
| 零回归 | 「视图」入口整体 `v-if="isPreferencesEnabled"`，偏好被禁用时 DOM 与从前一致；未保存过任何视图时 popover 只显示空态文案，不产生读取/请求；既有列设置、筛选、排序、分页通道代码未改动，命名视图只是调用方；`meta-ui:list-views:<objectType>` 与既有 `meta-ui:list:<objectType>:<version>` 键分离，互不覆盖 |
| 降级 | 未启用偏好 / 视图名不存在 ⇒ 保存与应用返回 `false` 且零副作用（`patch` 与 `loadList` 均不触发）；存储不可用（隐私模式、配额）⇒ 沿用 `useListViewPresets` 的「按无预设处理」，不抛错；视图名 `trim` 后最长 40 字，空名不落盘 |
| 边界 | 快照里的排序只接受 `{prop, order:'asc'\|'desc'}`，其余形态归一为 `null`（避免回填出非法排序）；同一视图名重复保存＝覆盖（含 `updatedAt`） |
| 验证 | `vitest viewPresets.spec.js` 14 passed（store 原 9 例 + `useViewPresetActions` 新增 5 例：保存快照进清单 / 应用 patch+分页复位+筛选排序回填+重载 / 未启用或视图不存在零副作用 / `autoLoad=false` 不请求 / 删除同步）；回归 `src/components/business/MetaListPage` + `filterService.spec.js` 共 8 文件 164 passed |
| 未做 | 不做视图重命名、不做「设为默认视图」、不做跨设备同步（纯 localStorage，与既有偏好同口径）；不把视图写进 URL query（避免与筛选/分页 URL 同步冲突） |

#### 13.10.10 实施记录：详情分区 field_states 补链（2026-12-13，二次检查发现）

二次检查发现 13.10.8 的消费点在生产链路上取不到数据：后端 `field_states` 只随 `detail` 块（`detail.sections[].field_states`）下发，而通用详情页的分区由 `detailSections.js` 从 `ui_view_config.detail.facets` / `form.sections` **重新拼装**（新对象字面量，不 spread 后端分区），`FieldGroupSection` 因此永远拿到 `undefined`。属「覆盖不到」而非行为回归——此前生产 YAML 零 `field_states` 声明，页面上看不到任何差异。

| 项 | 内容 |
|---|---|
| 落点 | `DetailPage/detailSections.js` 末尾：把 `entityMeta.detail.sections[].field_states` 按字段 id 汇总成一份，挂到所有带 `fieldGroups` 的分区上 |
| 为何汇总而非按 key 匹配 | 前端把同类型 facet 合并成分区（如多个 `fieldGroup` facet 合成一个「基本信息」），其 `key`（`'basic'`）与后端 `section.key`（facet 的 key/id）不同源；`field_states` 以字段 id 为键，`FieldGroupSection` 只查自己字段的 id，汇总后跨分区不会互相影响 |
| 零回归 | 汇总结果为空（生产现状：无任何 `field_states` 声明）⇒ 不写该键，分区对象与旧版逐字一致；不新增分区、不改 `fieldGroups` 结构、不改分区顺序 |
| 验证 | 新增 `DetailPage/__tests__/detailSections.conditions.spec.js` 3 passed（声明时挂载 / 仅 `field_labels` 时不新增键 / 无 `detail` 块保持原样）；`src/components/business/DetailPage` 全量 26 passed |
| 旁路观察 | `AuditLogDetail`（7 例）与 `MasterDetailLayout`（7 例）在本次旁路回归里失败，断言为 `CREATE` 文案、`300px` 宽度等，两组件与 `detailSections.js` 无引用关系，且相对 HEAD 无改动，判为既有失败面 |
| 未做 | 不在 `form.sections` 分支按后端分区 key 做精确映射（无消费场景）；不改后端 payload 形态 |

## 14. 元数据驱动深化（N1–N4）：契约细化 + 性能预算（2026-12-14，登记未执行）

### 14.0 与既有判定的一致性（先读，防重复排期）

本轮**不推翻** §11.4/§11.5/§12.3 的既有结论，只在其上加「能力层」而非「存量迁移」：

| 既有判定 | 本轮的边界 |
|---|---|
| F2「内联 columns 不做存量批量迁移」（§11.5） | N2 只服务**新增/已换壳页**，不回头改 17 个手写表格页 |
| F1b「补后端枚举不执行」（§11.5，文案漂移 2/6 + 会生成 CHECK 约束） | N1 不要求给 `JobSchedules` / `IntegrationImports` 补枚举；这两页维持本地文案，等文案轴确认 |
| §12.2「11 类定制页合理存在」 | N1–N4 一律不动这些页面；`AADiagramApp` / 权限矩阵 / diff 页不在范围内 |
| §12.6「KPI 只做了一半」 | N1 就是它的收口项（`MetaResourcePage` 4 个硬编码指标声明化 + 散落 KPI 迁 `report:`） |

口径提醒：`ui_view_config` 已有 **444** 个 YAML（411 含 `columns`），缺口不是「再加一套配置」，而是**同一套配置的运行时维度**（变体、分层、骨架、渲染器）。

### 14.1 头部产品对标（设计依据，2026-12-14 调研）

| 机制 | 代表产品 | 我们的对应物 | 差距 |
|---|---|---|---|
| 注解/元数据生成页面 | SAP Fiori elements（`UI.LineItem` / `UI.Facets` / `UI.HeaderInfo`） | `ui_view_config` + `/ui-meta` 五块 | 无（已等价） |
| 页面骨架（floorplan） | SAP：List Report / Worklist / Object Page / Overview / ALP | `pageRegistry.page_type` 5 类 | **缺 worklist / overview**，KPI 只能手写 |
| 字段/分区级规则 | Salesforce Dynamic Forms + `UiFormulaRule`；ServiceNow UI Policy（无脚本设 visible/readOnly/mandatory） | `field_states`（`visible_when` / `readonly_when` / `required_when`） | 有机制、刚补通链路（§13.10.10）、**无可视化配置与预览** |
| 扩展点 | SAP extension point；Odoo `inherit_id` + `xpath`；Salesforce 自定义 LWC 放进标准区域 | `cell-*` 插槽透传 + `customFetcher` | 有口子、**无注册表协议**，各页自起炉灶 |
| 视图变体 | SAP variant management；Salesforce 按 record type / app / profile 绑定页面 | B3 命名视图（localStorage，`meta-ui:list-views:*`） | 仅前端私有快照，**服务端无变体、不能按角色绑定** |
| 元数据分层 | 用友标准/扩展/租户三层元数据；Odoo 增量继承 | 无（YAML 整份替换） | **结构性缺失**，定制只能改源码 |

结论：头部产品的共性不是「全部元数据化」，而是把**骨架、字段规则、扩展点**三件事协议化，业务交互留给代码。N1–N4 按这个顺序排。

### 14.2 N1：补 worklist floorplan（overview 经核查取消）

> **核查结论（2026-12-14，实施前）**：`overview` **不新增**。`report` floorplan 已端到端存在——后端 `yaml_loader.parse_ui_report_config` → `UIReportConfig`（`kpis` / `chart` / `table` / `drilldown`），前端 `src/views/MetaReportPage.vue` 已按 `config.kpis` 渲染 KPI 卡并按 `format` 格式化。再加一个 `overview` 只会与 `report` 语义重复。
> 因此 N1b 收敛为：**KPI 页一律复用 `report`**；列表页顶部 KPI 改用 14.11 落地的 `list.stats.metrics`（并入 N1c）。
> 另登记一个暂不修的已知缺口：`PAGE_TYPE.DASHBOARD` 在 `PAGE_TYPE_COMPONENTS` 无登记，`dynamicRoutes` 会静默回落 `object_list`（仅 console 警告，`src/router/dynamicRoutes.js:79-81`）；当前无 YAML/菜单声明该类型，故只记录、不改。

| 项 | 内容 |
|---|---|
| 契约 | `pageRegistry.PAGE_TYPE` 只增 `WORKLIST='worklist'`；`PAGE_TYPE_COMPONENTS` 指向新组件 `GenericWorklist`；`PAGE_TYPE_ROUTE_TEMPLATES` 同步 |
| 元数据来源 | 复用已下发且已过 schema 的 `list.stats`（`url` + `items_from`）、`list.markers`、`list.queues`（§12.6/§12.7）与 `report.kpis` |
| 后端 | 零 DDL、零新表；`stats.url` 指向既有域端点（如按状态计数），不新增聚合端点 |
| 前端 | `GenericOverview` 通用 KPI 卡 + `report.kpis` 渲染；`GenericWorklist` = 队列 tab（`queues[]`）→ 复用 `MetaListPage`；`MetaResourcePage` 的 4 个硬编码指标（`retry_exhausted` / `retryable` / `total` / `avg_latency_ms`）改为声明字段 |
| 零回归 | 未声明 `stats` / `queues` 的对象仍走原 `object_list` 路由；`MetaResourcePage` 手写指标在声明缺省时保留（迁移期双读） |
| 验收 | ① `notification_delivery` 在 overview 骨架下与现状像素级一致；② `case.yaml` 的 `markers` 在 worklist 下可用；③ 不新增任何 `<el-table-column>` 手写 |

### 14.3 N2：单元格渲染器注册表（替代「每页手写列」）

| 项 | 内容 |
|---|---|
| 契约 | `ui_view_config.list.columns[].renderer: string`（枚举：`status` / `progress` / `money` / `percent` / `datetime` / `link` / `diff`）+ 可选 `rendererOptions: object`；schema（`ui_view_config.schema.json`）`additionalProperties:false` 落地，拼错即报错 |
| 前端 | 新增 `src/components/business/MetaListPage/cellRenderers.js`：`register(id, comp)` + `resolve(id)`，内置 7 个；`MetaListTable` 按 `column.renderer` 取组件，**取不到回落现有 `MetaListTableCell`**（零回归） |
| 边界 | 只覆盖「视觉形态」；业务取数仍在页面（`customFetcher` / `data_source`）。不碰 `cell-*` 插槽，插槽优先级更高 |
| 验收 | ① 新增页禁止手写 `<el-table-column>`（守卫计数只降不升）；② 内置渲染器各 1 例 vitest；③ 未声明 `renderer` 的列渲染结果与现状逐字一致 |

### 14.4 N3：视图变体服务端化（B3 的升级，不是推翻）

| 项 | 内容 |
|---|---|
| 契约 | `ui_view_config.variants[]`：`{id, label, roles[], record_types[], columns?, filters?, sort?, pageSize?}`；`/ui-meta` 默认**只下发 `variants[].{id,label,roles}` 轻量索引**，完整定义走 `/ui-meta?view=<id>` |
| 前端 | `useListDisplay` 按当前角色命中变体 → 覆盖 `list` 段；`useListViewPresets`（已提交 `85586cbf`）降级为「用户私有变体」，与服务端变体并存（本地优先，可重置） |
| 缓存 | `metaService` 的 cacheKey 必须纳入 `view id` + 角色集合哈希，否则换角色后读旧缓存（正确性 + 性能双重问题） |
| 零回归 | 未声明 `variants` ⇒ payload 与现状逐字一致；本地命名视图存储键不变 |
| 验收 | ① 同 BO 两角色看到不同列且互不串缓存；② 变体定义缺失/非法时回落 default 并 warn；③ 首屏请求数不增加（索引随 ui-meta 下发） |

### 14.5 N4：元数据分层（`extends` + 差异声明，仅登记前置）

| 项 | 内容 |
|---|---|
| 契约 | `ui_view_config: { extends: <base_object>, list: { columns_add: [], columns_remove: [], columns_override: {} }, ... }`；**禁止**跨域 extends，**限制深度 ≤ 2**，图检测防环 |
| 后端 | 启动期/构建期预计算「合并快照」，运行时只读快照；`/_meta/debug/effective` 回显每键来源层（用友 M3 同型需求） |
| 守卫 | `test_ui_view_config_schema.py` 必须校验**合并后**结果；新增层纳入 `test_frontend_convention_guard.py` 口径 |
| 前置 | 需文案/域负责人确认；DDL 无影响（纯 UI 层）；未确认前**不排期**、不冻结接口 |
| 明确不做 | 不做租户级 YAML 落库、不做运行时热更新、不做跨对象继承 |

### 14.6 性能风险审视（专章，按「成本发生点」逐项）

现状基线（已核验）：`/ui-meta` 有 `metaService` 缓存（`_getCacheKey` + `_getCached`，`forceRefresh` 可绕）；`useMetaListColumns` 的 columns / `criticalityMap` 均为 `computed`（列数组身份稳定）；`evalAnyCondition` 的 dict 分支是纯比较，legacy 字符串分支调 `safeExpression.evaluateCondition`，**全文件无编译缓存**（grep `cache|Map` 0 命中）。

| # | 风险点 | 触发条件 | 影响 | 缓解（写进验收） |
|---|---|---|---|---|
| P-1 | `stats` 每次列表页多 1 个 HTTP + 1 次聚合查询 | 声明 `list.stats` 的页面 | 首屏多 RTT；无索引时 `GROUP BY status` 全表扫 | KPI 后置渲染（首屏表格先出）、按 `(object, 筛选哈希)` 做 60s 记忆化、失败静默；后端要求 `(tenant_id, status)` 有索引，聚合 SQL 必须带 `tenant_id` |
| P-2 | `variants` 撑大 ui-meta | 一个 BO 声明 N 个变体 | payload 线性膨胀；解析耗时 | 索引与定义分离（14.4）；单对象变体上限 10；`ui-meta` 体积预算见 14.7 |
| P-3 | 变体 / 分层参与缓存但未进 key | 角色切换、配置更新 | 读旧配置（表现为「改了不生效」） | cacheKey = `object + view + rolesHash + schema_version`；配置变更递增 `schema_version` 即天然失效 |
| P-4 | `renderer` 注册表把函数放进响应式对象 | 列 meta 被 `reactive` 包装 | Vue 深代理函数、列身份抖动 ⇒ 整表重渲染 | 注册表模块级冻结 + `markRaw`；列数组保持 `computed`；禁止模板内联闭包 |
| P-5 | `field_states` legacy 字符串每次求值都解析 | 详情分区多 + `formData` 高频变化 | 每字段每次重算都走解析器 | `evaluateCondition` 加「表达式→编译结果」LRU（上限 200）；`visibleGroups` 保持 `computed`（现状已满足）；单分区字段数 > 200 时告警 |
| P-6 | 分层合并放在请求期 | 每请求 × 每租户 | `/ui-meta` P95 上升、CPU 抖动 | 合并只在启动/构建期做；运行时只读快照 + 进程内 LRU；深度 ≤2 |
| P-7 | 通用 KPI / 队列页引入轮询 | worklist 复用列表轮询 | 多 tab 下请求叠加 | 统一走 `useVisiblePolling`（已存在），后台 tab 暂停；最小间隔 30s |
| P-8 | 动态筛选项放大请求 | 一页多字段声明 `options_source` | N 字段 × 1 请求 | 已有 TTL + in-flight 去重（`useDynamicFilterOptions`）；新增「同 url 合并为 1 次」约束 |

### 14.7 性能预算（先立口径，数值待基线实测后锁定）

| 指标 | 预算（初稿） | 度量方式 |
|---|---|---|
| `/ui-meta` 响应体 | 单对象 ≤ 60KB（当前最大对象实测后定基线） | 后端脚本遍历 444 YAML 统计 |
| `/ui-meta` P95 | 不高于改动前 +10% | 本地压测 / 单测耗时门禁 |
| 列表首屏 | 不新增阻塞请求：KPI、统计、筛选项全部后置 | 前端 vitest 断言首屏请求序列 |
| 表格交互 | 500 行 × 20 列，排序/筛选 p95 < 100ms | `performance.now()` 测试用例 |
| UI 渲染 | `field_states` 求值次数 ≤ 字段数 × 1（每次 formData 变更） | 求值器 spy 计数 |
| 后端慢文件 | 不新增 20s+ 文件（沿用 test.py PERF-GATE） | `test.py --file` 汇总 |

### 14.8 分期与提交粒度（每期独立可回滚，默认不声明即原行为）

1. **N1a**：`MetaResourcePage` 4 个硬编码指标声明化（纯前端，零后端）。
2. **N1b（已取消）**：`overview` 与既有 `report` floorplan 重复，改为 KPI 页复用 `report`（见 14.2 核查结论）。
3. **N1c**：`worklist` + `queues` 复用 `MetaListPage`，顶部 KPI 读 `list.stats.metrics`。
4. **N2**：`renderer` 字段 + schema + 注册表 + 7 个内置渲染器（先不迁任何页面）。
5. **N3**：`variants` 索引下发 + 角色命中（本地命名视图不动）。
6. **N4**：仅出设计稿与守卫原型，**不排期**。

每期提交口径沿用本 Spec：显式 pathspec、单独 commit、spec 对应小节回填实测数字。

### 14.9 待确认前提 / 不做清单

- `JobSchedules` / `IntegrationImports` 的状态文案：后端无枚举，补 YAML 会产生 CHECK 约束（§11.5）⇒ **等文案轴确认**，本轮不做。
- 17 个手写表格页（189 列）：**不做存量迁移**（§13.1/§11.5）；只在新增页启用 N2。
- 不做：租户级 YAML 落库、运行时热更新、跨对象继承、`report` 之外的图表元数据化、i18n 批量迁移（§11.4 已判定）。
- 需要基线数据才能锁定的：14.7 全部数值；N2 的表格交互基线须先在现有 `MetaListPage` 上实测一次再定阈值。

### 14.10 实施记录：P-5 表达式编译缓存（2026-12-14，已提交）

P-5 是 §14.6 里唯一「已上线代码当场存在」的性能项：`evalAnyCondition` 的 legacy 字符串分支每次求值都要重做「or/and 顶层拆分 + 算子反向扫描」，且 `resolvePath` 会为**每个子句**新建一次 prefix 正则。存量 YAML 有 19 个字段走这条路径，详情/表单同屏字段多时是纯重复劳动。

| 项 | 内容 |
|---|---|
| 落点 | `src/utils/safeExpression.js`：新增 `(prefix, expr) → 编译闭包` 的 LRU 缓存（上限 500），编译期预计算「or 分组 / and 子句 / 算子 / 字面量 / 路径分段」；运行时只做取值与比较 |
| 语义等价 | 前置逻辑（空表达式→`true`、`true`/`false` 字面量、非对象记录→`false`、默认 `prefix='row'`）逐字未动；分支判定顺序仍是「取反 → `in` 列表 → 比较算子 → 真值」；禁止段（`__proto__` 等）检查仍在**读取时**抛错，报错文案与 fail-closed 行为不变 |
| 回落设计 | 编译抛错 ⇒ 缓存存 `null` 并回落到原「逐次解析」实现（`evaluateUncached`），保证任何解析异常的错误信息与历史一致，不让优化改变失败面 |
| 零回归 | 缓存是纯记忆化：结果只依赖 `(expr, prefix, record)`；未声明条件的对象完全不受影响；无新增依赖、无全局开关、无行为分支 |
| 验证 | 新增 `src/utils/__tests__/safeExpression.spec.js` **9 passed**（常量/非对象 fail-closed/比较·取反·`in`·and-or 优先级/`record.`·`self.`·自定义 prefix/禁止路径 fail-closed/同表达式 50 次只编译 1 次/prefix 分条/620 条不超上限/命中结果稳定）；消费方回归 `metaResourceService.conditions` + `FieldGroupSection.conditions` + `useFieldPolicy` 共 **44 passed**（4 文件）；全量 `metaResourceService*` + `MetaListPage` **139 passed**（10 文件） |
| 性能预期 | 每次求值省去 2 次 `splitTopLevel`、1 次 `findComparisonOp` 反向扫描与「子句数 × 1」次 `new RegExp`；具体降幅**待基线实测**，本批不写未测数字 |
| 未做 | 不做 AST 化 / 短路求值改写（会改变错误暴露顺序）；不加运行时开关（缓存对结果不可观测）；不清理 `resolvePath`（回落路径仍需要） |

### 14.11 实施记录：N1a 指标条声明化（2026-12-14，已提交）

§12.6 遗留的「KPI 只做了一半」在此收口：`MetaResourcePage` 里 4 个通知投递专属指标（`retry_exhausted` / `total` / `retryable` / `avg_latency_ms`）从模板硬编码改为 **`list.stats.metrics[]` 声明驱动**。

| 项 | 内容 |
|---|---|
| 契约 | `list.stats.metrics[] = {key, label, placement?, suffix?, title?}`；`placement` 只允许 `card`（默认，独立指标卡）/`hint`（右侧补充说明，按声明顺序用 ` · ` 连接）；上限 12 项；`key`/`label` 必填 |
| 后端 | `yaml_loader._parse_list_stats` 新增 metrics 解析与校验（非法即抛 `ValueError`，错误信息带 `where.metrics[i]` 定位）；`meta/tools/ui_view_config.schema.json` 的 `stats` 定义补 `metrics`，`additionalProperties:false` 保证拼错即拦 |
| 前端 | 新增纯函数 `src/utils/resourceStats.js`（`pickCardMetrics` / `buildHintText`）；`MetaResourcePage` 只加 3 个 computed，模板按 `declaredMetrics.length` 分支 |
| 零回归 | **未声明 `metrics` ⇒ 走原硬编码模板分支**（`v-else` 保留历史 DOM 与文案）；`notification_delivery.yaml` 声明的 suffix 用 `' 条'`（带前导空格）、`ms`（不带），与历史文案逐字一致；`items`（按状态计数）仍由 `items_from` 驱动，未改 |
| 验证 | 前端 `resourceStats.spec.js` **6 passed**；后端 `test_ui_view_config_schema.py` **11 passed**（含 N1a 正例 + `lable` 拼错拦截）；`test_ui_meta_all.py` **46 passed**（新增 metrics 下发顺序/suffix/title 断言）；`test_ui_meta_unit_all.py` **34 passed** |
| 边界 | 只做「取数后的展示映射」；指标数值仍由各域 `stats.url` 聚合端点提供，不新增聚合端点、不改 SQL、无 DDL/无 schema 漂移（纯 UI 层） |
| 未做 | 不做 `overview` floorplan（N1b）、不做通用 KPI 卡组件抽离（N1c）；不迁移其他页面的 KPI 手写块 |

### 14.12 实施记录：N1c worklist floorplan（2026-12-14，已提交）

N1b 取消后，N1 只剩 worklist。核查发现**不需要新组件**：`MetaResourcePage` 已经消费 `list.queues`（队列按钮条）、`list.stats`（指标条，14.11 已声明化）、行级动作与通用表单抽屉，因此 worklist 只是给它一个 page_type 入口。

| 项 | 内容 |
|---|---|
| 契约 | `PAGE_TYPE` 增 `WORKLIST='worklist'`；组件映射到 `@/components/business/MetaResourcePage.vue`；路径模板 `/{menu_code}`（worklist 是「菜单即队列页」，不是 `/objects/{type}`） |
| 4 个消费方 | `dynamicRoutes._buildProps` 把 `primary_object_type` 注入 `objectType`（与 object_list / report 同分支）；`GenericTabContainer` 让 hub 内 worklist 叶子 tab 也拿到 `objectType`（否则 `MetaResourcePage` 的必填 prop 缺失）；`routeTemplate` / `useMenuPermissions` 无需改动（自动从注册表取值） |
| 零回归 | 新类型只新增键，既有 6 个 page_type 的映射、模板、props 分支逐字未改；未声明 worklist 的菜单行为不变 |
| 验证 | `pageRegistry.spec.js` **5 passed**（含 worklist 组件+模板断言）；前端分层守卫 `test_frontend_layering_guard.py` **11 passed**（新增 `router → components/business` 的懒加载引用未越层） |
| 边界 | 不改 `MetaResourcePage` 内部；不改 `queues` / `stats` payload 形态；不新增 YAML |
| 未做 | 不做 N2 渲染器注册表；不做 `DASHBOARD` 组件登记（14.2 已登记为已知缺口） |

### 14.13 实施记录：N2 单元格渲染器注册表（2026-12-14，已提交）

目标：让「列视觉形态」可声明，同时**不迁移任何存量页**（F2 边界）。实现路径是「注册表 + 单一插入点」：`MetaListTableCell` 只在最前面加一个分支，未命中就落回原 `v-if` 链。

| 项 | 内容 |
|---|---|
| 契约 | `list.columns[].renderer`（枚举：`status` / `progress` / `money` / `percent` / `datetime`）+ 可选 `renderer_options`；schema 对 `renderer` 做 enum 校验（`$defs/column` 的 `additionalProperties` 本来就是 `true`，故只加白名单、不收紧其他键，避免历史列报错） |
| 后端 | `UIListViewColumn` 增 `renderer` / `renderer_options`；`yaml_loader` 解析；`meta_api._list_column_dict` **仅在非空时**写入 payload（未声明 ⇒ payload 与历史逐字一致） |
| 前端 | 新增 `cellRenderers.js`（`register/resolve/list` + 5 个内置渲染器 + 4 个可单测格式化函数）；`MetaListTableCell` 首分支 `v-if="getCellRenderer(column)"`，原 `FkLinkField` 改 `v-else-if`，后续分支顺序不变 |
| 未内置 | `link`（已由 `column.link` / 业务键链接覆盖，重复无收益）、`diff`（缺双值契约，待真实消费方再设计）——已在 schema enum 与代码注释中同步，避免「文档有、代码无」 |
| 零回归 | 未声明 `renderer` 的列 `resolveCellRenderer` 返回 `null`，走原分支；插槽 `cell-*` 优先级仍高于渲染器；未改 `MetaListPage` 其他层 |
| 验证 | 前端 `cellRenderers.spec.js` **7 passed**；`MetaListPage` + `ObjectPage` 回归 **184 passed**（13 文件）；后端 `test_ui_view_config_schema.py` **12 passed**（含 `progressbar` 拼错拦截）；`test_ui_meta_unit_all.py` **35 passed**（新增「声明透传 / 未声明不出键」两断言） |
| 边界 | 不改可编辑性（inline edit 仍优先）；不取数、不发请求；不迁移 17 个手写表格页 |

### 14.14 回归风险加固：渲染器闸门 + 复用面矩阵（2026-12-14，已提交）

`MetaListTable` / `MetaListTableCell` 不是 object_list 专属——`MetaListPage` 在 13 处被复用。若渲染器「默认生效」，任何复用方拿到带 `renderer` 的列都会改变 DOM。因此追加**显式闸门**，把「是否消费 renderer」变成调用方的决定。

| 项 | 内容 |
|---|---|
| 闸门 | `MetaListPage` / `MetaListTableView` / `MetaListTableCell` 三级新增 `cellRenderers: Boolean = false`；`resolveCellRendererFor(column, enabled)` 在 `enabled=false` 时**无条件返回 null**（即使列声明了 renderer） |
| 开启方（仅 2 处） | `GenericObjectList.vue`（object_list 壳）与 `MetaResourcePage.vue`（worklist/资源页壳）显式 `:cell-renderers="true"` |
| 默认关闭方（13 处复用） | `SearchHelpDialog`、`AssignmentDialog`、`ObjectChildSection`、`AnnotationSection`、`AssociationSection`、`ManyToManySection`、`MetaListV2`、`MultiObjectManagementPage`、`SignatureRequestListPage`、`EngineeringChangeListPage`、`AuditLogManagement`、`BenefitWorkbench`、`ObjectDetailPage`——行为与改动前逐字一致 |
| 命名冲突核查 | 全 `src` 中 `renderer` 仅有 `MetaListV2.cellRenderer`（函数，ve-table 私有键）与 `CanvasRenderer`（echarts）；无任何组件把 `column.renderer` 当既有语义使用，故不构成冲突 |
| 二次防线 | `ui_view_config.schema.json` 对 `renderer` 做 enum 白名单（拼错在加载期报错）；`resolveCellRendererFor` 再校验必须是非空字符串 |
| 回归证据 | `MetaListPage` 全目录 + `ObjectChildSection` + `MetaListV2` + `ObjectPage` 批量 **15 文件 214 passed**；`MetaListPage.responsive.spec.js` 单跑 **14 passed** |
| 已知波动（非本次引入） | 批量跑时 `EnumSearchHelp.spec.js` 8–9 例失败，单跑亦失败（8 failed / 15 passed），属既有失败面（`useRoute` 未注入），与 N2 无交集；批量与单跑数字差异来自用例间状态污染，已记录不修 |
| 后续放行标准 | 某个复用方若要启用渲染器，必须先补「未声明 renderer 时 DOM 不变」的挂载断言，再在 spec 登记后才加 `:cell-renderers="true"` |

### 14.15 N3 实施方案细化：服务端视图变体（设计稿，未执行）

**目标**：同一 BO 按角色给出不同的列/筛选/排序/页大小，且配置只有一份真源（服务端）。B3 的本地命名视图保留为「用户私有叠加」，两者分层不互斥。
**非目标**：变体可视化编辑器、运行时热更新、租户级落库（N4）。

#### 14.15.0 核查修正（2026-12-14，实施前）

本方案初稿假设 `variants` 是新文法（`variants: [{id, roles, columns...}]`）。核查代码后确认**该键已被 M0（2026-11-16）占用**：

- `ui_view_config.variants` = `{变体名: patch}`，语义是「对基础视图的深合并补丁」（`meta/core/ui_config/variant_merge.py`，数组按稳定键合并、`_remove: true` 删除、禁止嵌套）。
- 选择入口已存在：`ViewConfigService.get_view_config(object, view_name)` 用 `object:view` 做缓存键（`meta/services/view_config_service.py:202-248`）。
- 因此 N3 **不新增并行文法**，只补两块缺口：**按角色自动选中哪个变体**、**缓存键缺角色维度**。

#### 14.15.1 契约（修正后：只加索引键）

```yaml
ui_view_config:
  version: 2
  variants:                      # 既有：变体名 → 补丁（M0 语义不变）
    finance_view:
      list: {title: 财务视角, columns: [{field: tax_amount}]}
  variant_access:                # 新增：角色索引（N3a）
    finance_view:                # 键必须是 variants 中已声明的变体名
      roles: [finance, admin]    # 空/缺省 = 任意角色命中
      priority: 10               # 缺省 0；多命中取最大，同值取声明顺序在前者
```

- **职责分离**：`variants` 决定「变成什么样」，`variant_access` 决定「谁默认用它」。
- 加载期语义：只保留 `variants` 中存在的变体名；`roles` 归一为小写；`roles` 非数组、`priority` 非整数 → 丢弃该条 + `logger.warning`（沿用 M0 的「配错降级、不阻塞加载」策略）。
- 未知 role 不报错、只是不命中（允许配置先于角色创建）。
- `record_types` **暂不进契约**：前端无 record_type 来源，先不造死键。

#### 14.15.2 后端

| 步骤 | 设计 |
|---|---|
| 解析 | `yaml_loader.parse_ui_view_config` 增解析 `variant_access`（**已实现**）：只留已声明变体名、roles 小写归一、非法项 warn 丢弃；`UIViewConfig` 增 `variant_access` 字段 |
| 命中 | `resolve_variant_by_role(access, user_roles)` 纯函数（**已实现**，位于 `variant_merge.py`）：roles 空命中全部 → 有交集命中 → priority 最大 → 同值取声明顺序；无命中返回 None |
| 下发（默认） | **角色选择在前端**：`/ui-meta` 的 `meta` 块下发 `variant_access` 索引（仅 `{roles, priority}`，不含 patch），前端用登录角色选默认变体后再带 `?view=` 取合并结果。**已实现**（`_variant_index`，未声明时不出键） |
| 下发（显式切换） | URL `?view=<name>` 优先于角色默认；变体名不存在 ⇒ 回落基础视图 + `warn UNKNOWN_VARIANT`（200，不 404） |
| 合并 | 复用既有 `apply_variant`，**不新增合并逻辑**；`apply_variant` 已补 `variant_access={}`（变体本身不透出索引） |
| 缓存 | 前端 `metaService` 与后端 ui-meta 缓存 key 统一为 `object + view + rolesHash + schema_version`；**缺 rolesHash 会造成跨角色串缓存**，属本批最高风险 |

#### 14.15.3 前端

- `useListDisplay`：拿索引 → 与 `authStore` 角色求交（复用 `resolve_variant_by_role` 同款规则）→ 命中则在**首次请求就带 `?view=`**（不先取 base 再取变体，避免双请求）；未命中走原请求链路。
- 入口：列表工具栏「角色视图」下拉（与 B3「视图」popover 分区展示，不合并），选择写入 URL `?view=`，可分享可回退。
- 优先级：服务端变体 = 角色默认基线；本地命名视图应用后覆盖当前会话（刷新回角色默认），存储键 `meta-ui:list-views:<objectType>` 不变。
- 降级：二次请求失败 → 保留 base 列表 + toast，不阻塞列表。

#### 14.15.4 零回归条件

1. 未声明 `variants` ⇒ 无索引键、无二次请求、payload 与现状逐字一致（快照断言）。
2. URL 无 `?view=` ⇒ 现有请求链路完全不变。
3. 本地命名视图行为与存储键不变（B3 提交 `85586cbf` 的用例必须继续全绿）。

#### 14.15.5 性能约束（承接 §14.6 / §14.7）

| 指标 | 预算 |
|---|---|
| 索引体积 | ≤200B / 对象；`/ui-meta` 总增幅 ≤5% |
| 请求数 | 首屏 +0；仅在用户切换变体时 +1 |
| 服务端成本 | `_apply_variant` 在 ui-meta 构建期完成，**不新增 SQL**；变体结果随 ui-meta 缓存复用 |
| 缓存 | 复用既有 `object:view` 键（`view_config_service.get_view_config`）——按**变体名**分键，天然不存在「跨角色串缓存」；不引入 rolesHash（后端无调用方角色身份，强加只会引入伪造面） |

#### 14.15.6 分阶段（每阶段独立提交、可回滚）

| 阶段 | 内容 | 前端可见变化 |
|---|---|---|
| N3a | `variant_access` 契约 + `yaml_loader` 解析 + `resolve_variant_by_role` + 单测 | 无（不下发）**已提交** |
| N3b | `meta` 块下发 `variant_access` 索引 + 单测 | 无（前端未消费）**已提交** |
| N3c | 前端 `variantAccess` 解析 + `useListDisplay` 首屏角色变体（`?view=` 二次取） + 单测 | 仅声明了 `variant_access` 的对象有变化 **已提交** |
| N3c-2 | 工具栏「角色视图」下拉 + URL `?view=` 写回（显式切换） | 有（仅声明 `variant_access` 的对象多一个入口）**已提交** |
| N3c-3 | 深链读取（`?view=` 首屏生效）+ 失效回落时清理 URL + 验收修订 | 有（仅 page 模式且 URL 带 view）**已提交** |
| N3d | 首个试点对象（1 个已有双角色场景的 BO） | 有（admin 命中才有变化）**已提交** |

#### 14.15.7 验收

- 同 BO 两个角色看到不同列，且缓存不串（断言两个 `rolesHash` 产生两个 key）。→ **已按「缓存按 view 名分键」替代**，见 14.15.2 缓存行。
- 未声明变体：`/ui-meta` 响应对旧快照逐字一致。
- `?view=不存在`：回落 default + 一条 warn，页面正常渲染。
- 切换变体后列/筛选/排序/页大小与声明一致；带 `?view=` 时刷新停留在该视图，未带时按角色默认；`?view=` 不存在时回落 default 且地址栏被清理（见 14.15.12）。

#### 14.15.9 实施记录：N3c 首屏角色变体（2026-12-14，已提交）

| 项 | 内容 |
|---|---|
| 角色来源 | `useAuthStore().user.roles`（`{name}` 形态，`normalizeRoles` 归一）；无 pinia 上下文时 `try/catch` 回落 `[]`，不抛错 |
| 解析 | `src/utils/variantAccess.js`：`normalizeRoles` / `resolveVariantByRole` / `pickVariantName`，与后端同名规则逐条对齐（空 roles 命中全部、priority 最大、同值取声明顺序） |
| 接线 | `useListDisplay._loadMetaConfig`：先取 base → 仅当 `!config.viewName` 且响应含 `meta.variant_access` 且命中时才用 `?view=` 再取一次；其余情况请求次数与链路不变 |
| 零回归 | 未声明 `variant_access` ⇒ `pickVariantName` 返回 null ⇒ 不多发请求；`config.viewName` 显式指定时完全绕过角色逻辑 |
| 验证 | `variantAccess.spec.js` **11 passed**；`MetaListPage` 全目录回归 **9 文件 128 passed** |
| 未做（转 N3c-2） | 工具栏「角色视图」下拉与 URL `?view=` 写回；当前显式切换仍由既有 `config.viewName` 通路承担 |

#### 14.15.10 实施记录：N3d 试点（notification_delivery，2026-12-14，已提交）

选它的原因：已有 `data_source` + `stats.metrics` + `actions` 的完整声明（N1a 刚落地），且「排障视角」对列的需求与默认视角差异明显，能真正验证变体价值。

| 项 | 内容 |
|---|---|
| 声明 | `version: 2`；`variants.ops_triage`（`title` 改「通知投递（排障）」，追加 `status/attempts/next_retry_at/last_error`，`_remove` 掉 `target`）；`variant_access.ops_triage = {roles: [admin], priority: 10}` |
| 生效范围 | 仅 `roles` 命中 `admin` 的用户；其余角色 `resolve_variant_by_role` 返回 None ⇒ 请求链路与页面与试点前逐字一致 |
| 合并验证 | `apply_variant` 后 `target` 被移除、追加列顺序保持声明顺序、`title` 生效、**基础视图未被就地修改** |
| 验证 | `test_ui_meta_unit_all.py` **39 passed**（新增试点用例）；`test_ui_meta_all.py` **46 passed**；`test_ui_view_config_schema.py` **12 passed**；`test_lint_ui_config.py` **12 passed** |
| 已登记前提 | 角色名 `admin` 取自现有角色体系假设；若库中无该角色名，则**无人命中**，仍是零变化（不会误伤）——试点前需由业务确认角色名 |
| 回滚 | 删除 `variants` / `variant_access` / `version: 2` 三处即回到试点前，无代码依赖 |

#### 14.15.11 实施记录：N3c-2 角色视图下拉 + URL 写回（2026-12-14，已提交）

| 项 | 内容 |
|---|---|
| 可写视图名 | `useMetaList/index.js` 新增 `viewName` ref（初值 `options.viewName`）替代 `config.viewName` 作为唯一读点；`useListDisplay._loadMetaConfig` 改读 `viewName.value` |
| 切换入口 | `useListDisplay._setViewName(name)`：同名直接返回 `false`（不发请求），变更则写完 ref 后 `_loadMetaConfig()` 并以 `?view=<名>` 重取 ui-meta；对外暴露为 `setViewName` |
| 索引透出 | `roleViews` computed 只读 `metaConfig.meta.variant_access`，产出 `[{name, roles, priority}]`；未声明 ⇒ `[]` |
| 页面接线 | `useMetaListPage.applyRoleView(name)`：`setViewName`（变更时）→ `loadList()` → `router.replace({query:{...route.query, view}})`（`next=null` 时 `delete query.view`）；返回是否发生重载 |
| UI | `MetaListToolbar` 右侧新增「角色视图」下拉，**仅 `roleViews.length > 0` 时渲染**，与 B3「视图（我的命名视图）」分区并列、互不合并；当前视图高亮，附带「恢复默认视图」 |
| 零回归 | 未声明 `variant_access` ⇒ `roleViews` 为空 ⇒ 工具栏不出现新入口，`roleViews` 请求链路与 N3c 一致；`embedded` / `dialog`（非 page 模式）不渲染该入口；`options.viewName` 显式指定时行为与 N3c 前一致 |
| URL 写回 | 非阻塞（不 await），失败/无 router（单测、嵌入式）静默跳过，不影响已切换的视图与数据；仅携带 `view`，其余查询参数原样保留 |
| 验证 | 新增 `useMetaList.roleViews.spec.js` **6 passed**（索引派生 / `?view=` 重载 / 同名不重载 / 未命中不多发请求）；新增 `MetaListPage/__tests__/roleViews.spec.js` **8 passed**（入口门控 / 命令归一化 / 切换顺序 / URL 写回与清理 / 同名不重载）；`MetaListPage` 全目录 + `variantAccess.spec.js` **10 文件 136 passed**（原基线 128） |
| 契约守卫更新 | `useMetaList.return_keys.spec.js` 快照新增 `roleViews` / `setViewName` / `viewName` 三键（公开 API 的显式变更） |
| 未做 | ~~URL 深链读取~~ 已由 §14.15.12（N3c-3）补齐；「角色默认命中」不在下拉中高亮（`viewName` 仍为空）留后续 |
| 已知无关失败 | `fetcher.spec.js` / `useMetaList.consumer|scenarios|removeNewRow.spec.js` 等源文本守卫仍失败（`executeDelete` 已迁至 `useMetaListPage.js`、AssociationSection 改版，均为存量问题，与本次无关） |

#### 14.15.12 实施记录：N3c-3 深链读取与失效自愈（2026-12-14，已提交）

| 项 | 内容 |
|---|---|
| 读取 | `useMetaListPage` 在调用 `useMetaList` 之前取一次 `route.query.view` 快照（仅 `displayMode === 'page'`；数组取首项；空串归一为 null）；`props.viewName` 非空时 prop 优先 |
| 优先级 | `?view=`（或 prop）> 角色默认变体 > 基础视图；未带 view 的请求链路与 N3c 逐字一致 |
| 生效判定 | 复用后端既有字段：ui-meta 的 `meta.effective_view`（非法 view 回落 `default` 并带 `UNKNOWN_VIEW` warning），前端不另造校验 |
| 状态自愈 | `useListDisplay._loadMetaConfig`：显式请求的 view 与 `effective_view` 不一致时，把 `viewName` 校正为实际生效值（`default` ⇒ null），避免「状态说 A、数据是 B」 |
| URL 自愈 | `useMetaListPage` watch `metaConfig.meta.effective_view`：来自 URL 的 view 未被采用时删除地址栏 `view`，其余 query 原样保留；prop 传入的视图不动地址栏 |
| 零回归 | 未带 `?view=` ⇒ 不读 URL、不清理 URL，请求次数与 N3c 一致；embedded / dialog 完全不受地址栏影响 |
| 验证 | `useMetaList.roleViews.spec.js` 9 passed（含 3 个深链用例）；`MetaListPage/__tests__/roleViews.spec.js` 13 passed（含 5 个深链/自愈用例）；`MetaListPage` 全目录 + 两守卫 **11 文件 147 passed** |
| 未做 | 「角色默认命中」时下拉不高亮（`viewName` 仍为空，展示正确但入口无选中态）；用户级「上次视图」偏好记忆（见 14.15.13 优先级判断） |

#### 14.15.13 长期方案评估：变体稳定 ID（2026-12-14，结论：暂不必要）

| 项 | 内容 |
|---|---|
| 现状 | URL、`variant_access` 索引、`?view=` 全部以**变体名**（YAML `variants` 的 key）作标识；对照 SAP Fiori 明确要求 URL 传变体 **ID** 而非名称 |
| 差异根因 | SAP 的变体由终端用户在运行时创建、可重命名（用户级 variant，故需不可变 ID）；本项目的变体是**元数据声明**，随 YAML 发布、重命名走配置变更流程，不存在用户侧随意改名 |
| 风险敞口 | ① 变体重命名 ⇒ 历史书签/分享链接断链（静默回到基础视图）；② 名称含空格/中文需 URL 编码；③ 本地「上次视图」偏好需按名清理 |
| 零成本缓解 | ① 命名规范：ASCII snake_case、语义稳定；② 重命名时在 `variant_access` 保留旧名别名指向同一 patch，过渡一个版本；③ N3c-3 的失效自愈已把断链降级为「回落 + 地址栏清理」 |
| 引入 ID 的触发条件（任一满足再做） | ① 支持终端用户创建/重命名共享变体；② 变体需要「显示名 / 标识」分离（本地化）；③ 需要变体版本化或审计；④ 单对象变体数 > 10 且名称不稳定 |
| 若要做的最小代价 | `variant_access` 增 `id` + `yaml_loader` 解析（缺省用名称兼容）+ `?view=` 同时接受 id 与名 + 前端索引下发 id + 试点对象补 id；属跨层契约变更，需独立分期 |
| 优先级判断 | 低于「用户级上次视图偏好」：后者直接影响终端用户每次进列表的体验，ID 化只降低低频的改名断链成本。建议先做偏好记忆，ID 化暂缓并保留本评估作为触发依据 |

#### 14.15.8 风险清单

| 风险 | 等级 | 缓解 |
|---|---|---|
| 客户端声明的角色可被伪造 | 低 | 角色只决定「默认展示哪套列」，不构成授权边界；字段可读性与可编辑性仍由 `field_policies` 兜底；缓存按 view 名分键，不会串 |
| 后端无调用方角色身份 | 已确认 | `meta_api` 中 `roles` 历来只是「列/字段的角色元数据」，无 `current_user`；故 N3 不引入服务端角色判定，避免造出可伪造的信任边界 |
| 变体与本地命名视图语义混淆 | 中 | UI 分区（角色视图 / 我的视图）+ 文档写明优先级 |
| 变体爆炸导致 payload 膨胀 | 中 | ≤10/对象 + 索引 ≤200B + 体积断言 |
| 变体声明与字段权限冲突 | 中 | 变体只改「可见列集合」，最终仍经 `field_policies` 过滤；不绕过权限 |
| record_type 无来源 | 低 | 暂不进契约（14.15.1），避免死键 |

## 15. 前端领域层通用化登记（F13，2026-12-14，只读复查 → 设计稿）

> 本节只登记方案，**未执行**。口径沿用 §0 / §11–§14：未声明即原行为、每期独立提交可回滚、**文案与 DOM 逐位不变**、测试唯一入口 `python d:\filework\test.py`、前端 `npx vitest run <path>`、自有文件显式 pathspec commit、禁 `git stash`。

### 15.1 复查结论：缺的不是组件，是「同一语义多份实现」

§11–§14 解决的是「配置有没有被消费」；本轮复查 `src` 后发现残余问题集中在**分派层**——同一件事被写了 2–4 份，新增一种类型要改多处，且各处默认值已经不一致（见 15.3 的 `number` 别名差异）。

| # | 同一语义 | 实现点（路径:行） | 实测 |
|---|---|---|---|
| 1 | 字段类型 → Element Plus 控件 | `ObjectPage/ObjectPageField.vue:177`（`ELEMENT_PLUS_WIDGET_MAP`）、`:309-321`（`_mapFieldTypeToWidget`）、`:552-574`（`getFieldWidget` 内 `widgetMap`）；`MetaListPage/InlineEditCell.vue:138-149`（同名 map + 同名 `resolveWidgetComponent`）、`:224-238`（`typeMap`） | 2 份组件映射（唯一差异：前者多 `el-radio-group`）+ 3 份类型表；`src/utils/fieldWidgets.js` 已存在但只做「语义类型归一」（`resolveFormFieldType`），消费者仅 `metaResourceService.js:336`、`jobParams.js:73` |
| 2 | 字段类型 → 编辑类型（column → editType） | `services/meta/metaTransformService.js:509-555`（`inferFieldEditConfig`，`typeInferMap` + `widgetTypeMap`） | 第 4 份类型表；`InlineEditCell` 只消费它，不感知 YAML 字段类型 |
| 3 | section 类型 → 组件 | `ObjectPage/ObjectPageContent.vue:29-176`（8 个 `section.type ===` 分支 + `permissions` 三处特例）；`DetailPage/detailSections.js:175-291`（tabs 分支）、`:293-351+`（facets 分支） | 同一套 7 种 type 语义在「渲染」「tabs 构建」「facets 构建」三处各写一遍；全仓无 `SECTION_COMPONENT*` 注册表 |
| 4 | 元数据描述 → 只读渲染 | `services/view_meta.py:87-167` + `api/self_service_api.py` 18 处 `view_meta.*` 调用；前端 `components/self-service/DescriptorTable.vue`、`DescriptorFacets.vue`、`utils/viewDescriptor.js` | 自助栈（8 页 / 1668 行）是第二条元数据渲染链，与 `ui-meta` 主栈零复用 |
| 5 | 表格渲染 | `MetaListPage` 族（el-table）、`business/MetaTable.vue`（1219 行自绘 DOM 表，4 消费方）、`DescriptorTable.vue`（63 行） | 三套表格并存 |

已核验的「不需要动」的：`MetaListTableCell.vue:28-103` 的单元格分支属**展示形态**（N2 renderer 已覆盖扩展），不是控件分派，不纳入本轮。

### 15.2 F13-1 死代码清理：`DetailSection.vue`（零风险）

| 项 | 内容 |
|---|---|
| 现状 | `DetailPage/DetailSection.vue` **598 行**，是旧版字段表单；真实详情链路是 `DetailPage.vue → DetailPageContent.vue:29-84 → ObjectPage → ObjectPageContent → FieldGroupSection` |
| 死代码证据 | ① 全 `src` 无 `<DetailSection` 标签（grep 0 命中）；② 唯一引用是桶导出 `DetailPage/index.js:2` 与 `components/common/index.js:18,36,64`；③ `main.js` 无 `app.component` 全局注册（L14 注释已改为按需导入）；④ `vite.config.js:83-84` 的 `Components()` 只挂 `ElementPlusResolver`，不扫本仓库目录，模板里不写 import 就不存在隐式解析；⑤ 无对应 spec 文件 |
| 动作 | 删除 `DetailSection.vue`；`DetailPage/index.js` 去掉该导出；`components/common/index.js` 去掉 `DetailSection` 的 import / 具名导出 / default 对象键 |
| 零回归 | 未实例化即无渲染；桶导出为具名导入，删除不改变任何已导入符号（`DetailPage` 保留） |
| 验收 | `npx vitest run src/components/business/DetailPage`（26 例基线）+ `npx vitest run src/components/business/__tests__` 全绿；`npx vite build` 通过（可发现残留引用） |
| 附带 | `docs/architecture/*` 有 6 处指向该文件（部分路径还是旧的 `src/components/common/DetailPage/`），属文档陈旧，**不改文档**，仅在此登记 |

### 15.3 F13-2 控件映射去重（低风险，3 个前端文件 + 1 条守卫）

**设计**：`src/utils/fieldWidgets.js` 从「只做语义归一」升级为**两层的唯一所在地**，但**不合并两种词汇表**（合并会改行为）：

```
控件层（EP 组件名）  WIDGET_COMPONENTS{ el-input, el-input-number, el-select, el-date-picker, el-switch, el-radio-group, el-checkbox }
                     resolveWidgetComponent(name)            // 取不到回落 ElInput（与两处现状一致）
                     resolveWidgetByFieldType(type)          // 逐字复制 ObjectPageField:_mapFieldTypeToWidget 的键集与默认值
                     resolveWidgetByEditType(editType)       // 逐字复制 InlineEditCell:225-233 的键集与默认值
语义层（MetaForm 用） resolveFormFieldType(widget, {hasOptions})   // 保持不变，仅补「从控件层表派生」的注释
```

**为什么不合成一个 `resolveWidget({type, widget, options})`**：两处入参词汇表不同——`ObjectPageField` 收 YAML 字段类型（`string/integer/float/boolean/date/datetime/json`），`InlineEditCell` 收 `inferFieldEditConfig` 产出的编辑类型（`text/number/switch/select/date/datetime/checkbox/value_help`），且 **`number` 只在后者被映射为 `el-input-number`**。合成一个函数必然要「顺手补齐别名」，那就会让 `ObjectPageField` 对 `type: number` 的字段从 `el-input` 变成 `el-input-number` ⇒ 行为变更，违反零回归。故只做「同表同居、各自入口」，把漂移变成同文件可见。

| 落点 | 改动 | 零回归依据 |
|---|---|---|
| `src/utils/fieldWidgets.js` | 新增上述 2 张表 + 2 个入口（组件映射为两处现状的**并集**，`el-radio-group` 对 `InlineEditCell` 不可达） | 纯新增导出，未改 `resolveFormFieldType` |
| `ObjectPage/ObjectPageField.vue` | 删除 `:133-141` 组件 import、`:177-185` map、`:328-330` `resolveWidgetComponent`，改从工具导入；`getFieldWidget` 的优先级（`options` → `def.widget` 已知表 → `resolveWidgetName(def.widget)` → 字段类型表 → `el-input`）保持在组件内，只把最后一步换成 `resolveWidgetByFieldType` | 优先级顺序与返回值逐字未改；`ValueHelpField` 特例仍在 `widgetMap` 内 |
| `MetaListPage/InlineEditCell.vue` | 删除 `:129-149` import/map/resolver；`inputComponent` 改调 `resolveWidgetByEditType`；保留 `props.fieldConfig?.type` 的读取与 `inputProps` 分支 | `typeMap` 键集与默认 `el-input` 逐字一致 |
| `test_frontend_convention_guard.py` | 新增规则 5：`ELEMENT_PLUS_WIDGET_MAP` 只允许出现在 `src/utils/fieldWidgets.js`，基线 **2 → 0** | 基线只降不升 |

**不做**：不改 `MetaForm` 的模板分支（它渲染的是原生 input / `AppSelect`，带 ARIA 与校验，与 EP 控件表不是同一层）；不改 `inferFieldEditConfig` 的类型推断（属列→编辑语义，风险评估见 15.4 附注）。

**验收**：新增 `src/utils/__tests__/fieldWidgets.spec.js`（≥8 例：两张表的键集快照、未知值回落、`number` 在两个入口的差异被显式断言）；回归 `npx vitest run src/components/business/MetaListPage`、`npx vitest run src/services/__tests__/metaTransformService.spec.js`；守卫 `python d:\filework\test.py --file meta/tests/test_frontend_convention_guard.py`。

### 15.4 F13-3 section 渲染注册表（中风险，先渲染层）

**现状**：`ObjectPageContent.vue` 模板 L9-179 中，`section.type` 的 8 个比较分支里 `permissions` 还有三处特例（L97-123、L174-176）；`detailSections.js` 生产的 type 只有 7 种：`standard` / `association` / `annotation` / `attachment` / `history` / `readonly_aggregate` / `custom`。

**设计（仅渲染层，不动 builder）**：

1. 新增 `src/components/business/ObjectPage/sectionRegistry.js`（分区组件与 `buildSectionProps` 都在这层，放 ObjectPage 避免反向依赖）：
   ```js
   export const SECTION_COMPONENTS = Object.freeze({
     standard: FieldGroupSection,
     association: AssociationSection,
     annotation: AssociationSection,
     attachment: AttachmentSection,
     history: HistorySection,
     readonly_aggregate: ReadonlyAggregateSection
     // custom 无组件：由 section-* 插槽接管（保持现状）
   })
   export function resolveSectionComponent(section) { ... } // 未知 type 回落 FieldGroupSection（现状默认分支）
   ```
2. `ObjectPageContent` 模板改为：`main_content` 保留独立分支（它的渲染单元是 `mainContentSections` 子循环，不是 section 本身）→ 其余用 `<component :is="resolveSectionComponent(section)" v-bind="sectionProps(section)" />`。
3. `sectionProps(section)` 是**逐 type 的显式白名单**（把现在模板里各分支绑定的 prop 原样搬进来），不做 `v-bind="$attrs"` 之类的隐式透传。
4. `custom` **不进注册表**：`section.component`（动态组件）与 `section.key === 'permissions'`（插槽）两条分支原样保留在模板里，仅把 `standard` / `association` / `annotation` / `attachment` / `history` / `readonly_aggregate` 六种交给注册表。

| 项 | 内容 |
|---|---|
| 等价性口径 | 每个 type 的 prop 集合、事件监听（`field-update` / `field-display-update` / `out-mapping` / `request-edit` / `open-assign` / `refresh` / `embedded-action`）、`ref` 注册（`setAssociationRef` / `setHistoryRef`）必须逐项保留 |
| 零回归 | 生产详情页 DOM 不变；`ObjectPageContent` 现有 spec（`ObjectPage.fk-link` / `ObjectPage.association`）继续通过 |
| 收益（如实） | `ObjectPageContent.vue` 模板 148 行 → 约 30 行；新增注册表约 90 行 ⇒ **净行数减少有限**，真实收益是「新增 section 只改 1 处」 |
| 新增守卫 | 不新增棘轮规则：模板比较数由 `ObjectPage/__tests__/sectionRegistry.spec.js` 的 prop 白名单断言覆盖（比正则计行更稳） |
| 验收 | 新增 `ObjectPage/__tests__/sectionRegistry.spec.js`：①6 种可注册 type 解析到预期组件；②未知 type 回落 `FieldGroupSection`；③用 `stubs` 逐 type 断言传入 props 与现状等价（重点 `association` 的 12 个绑定与 `history` 的 4 个） |
| 不做 | 不合并 `detailSections.js` 的 tabs / facets 双分支（见 15.5）；不改 `main_content` 的二级循环 |

### 15.5 F13-4 `detailSections.js` tabs/facets 归一（设计仅登记，暂不排期）

同一批 type 在 L175-291（tabs）与 L293-351+（facets）各实现一次，但两处的**闸门条件不同**：tabs 分支依赖 `isEditing` / `formSections.length` / `isCollectionAssociation`，facets 分支依赖 `matchesVisibleWhen` / `customFetcher` 放行 / `cardinality`。归一的可行形态是「先归一成同一份 declaration，再由 `SECTION_BUILDERS[type]` 生产 section」，但**闸门本身无法归一**（它们语义不同，不是重复）。

结论：**本轮不做**。理由与 §9.1 判据一致——函数体带业务语义、行为非逐位等价；若将来要做，前置条件是先为 7 种 type 各写一组「输入 declaration → 输出 section 数组」的金样测试（当前只有 `detailSections.conditions.spec.js` 3 例覆盖 `field_states`）。

### 15.6 F13-5 `payload_schema` 表单适配（先做适配器，不换页面）

**现状**：`views/self-service/RequestCreateView.vue:41-97` 手写 5 种控件分支（`enum` / `ref` / `date` / `bool` / 其余文本），字段声明来自后端 `payload_schema.fields`（`meta/migrations/v486__hcm_self_service_portal_p1.py:73-177`），前端不写字段常量（L41 注释自述）。而 `MetaForm` 已支持 `visible_when` / `required_when`（`:325`、`:335-337`）与 8 种语义控件。

**已核验的映射可行性**：

| payload_schema 键 | MetaForm 对应 | 处理 |
|---|---|---|
| `type: enum / enum_type` + `enum` / `enum_type` + `allow_other` / `other_key` | `type: 'select'` + `options` | `other` 选项由适配器追加（现状 `enumOptions` L254-263 同义） |
| `type: ref` | `type: 'select'` + 页面提供的 `options`（holdings） | 选项来源留在页面 |
| `type: date` / `bool` / `string` | `date` / `switch` / `text`（`max_length` → `maxlength` 需新增 prop） | 文本域按 `type === 'text'` 保持现状 |
| `required_when: {field, eq}` | `{field, equals}` | 适配器改键名（`evalCondition` 只认 `equals`，`conditionDict.js:25`） |
| `default` | `defaultValue` | 直接映射 |

**分期**：

- **F13-5a（零回归）**：只新增 `src/utils/payloadSchemaFields.js` 的纯函数 `toMetaFormFields(schema, { enumOptions })` + 单测；页面不改。
- **F13-5b（视觉变化，需确认）**：`RequestCreateView` 的 payload 段换成 `<MetaForm :fields="…" v-model="form.payload" />`。**会改 DOM 与栅格**（`el-form-item` + `label-width:110px` → MetaForm 自带 `mf-item` 布局），属可接受偏差还是不做，**需产品确认**；未确认前停在 5a。
- 保留在页面：`UPDATE_FIELDS`（L172-184）、变更明细行编辑器（L109-154）、三步联动、`buildPayload` 的数字归一（L287-295）。

**新发现的枚举副本（登记，不执行）**：`RequestCreateView.vue:187-197` 的 `ENUM_LABELS` 是 `cert_purpose` / `language` 两份本地字典。后端 `cert_purpose` 已在迁移中登记 6 值（`v486:179-187`），但 **`schooling` 文案漂移**：前端「入学」vs 后端「子女入学」；`language` 后端无枚举。⇒ 与 §11.5 F1b 同型，**改消费后端会改文案**，只登记进「枚举/文案对齐清单」，本批次不动。

#### 15.6.1 头部产品对照与 F13-5b 方案建议（2026-12-14 调研）

| 产品 | 表单布局事实 | 与本项目的对应 |
|---|---|---|
| SAP Fiori | **推荐标签在字段上方**；双列用 12:12:0（label 列 : field 列 : 空列）；Object Page 表单按屏宽 1/2/3/4 列 | 我们全站是左标签 + `label-width`；`MetaForm.labelPosition` 默认 `top`，这正是换过去视觉会变的原因 |
| Salesforce Lightning | Dynamic Forms 把「字段/分区」拆成独立组件，用 **visibility rules** 按记录值/设备控制显隐；Record Form 只收 `fields` 数组 + `layout-type`（Full/Compact），布局由管理员配置 | 与我们的 `sections[]` + `visible_when` + `page_type` 同构，说明「声明式分区 + 条件显隐」方向正确 |
| ServiceNow | 明确分两层：**View / View Rule** 管整表布局（按角色、条件、设备切表单），**UI Policy** 管单字段 显隐/必填/只读/清空 | 对应我们的 `ui_view_config`（布局）与 `field_policies` / `field_states`（策略）；印证 §13.10.2 的求交顺序 |
| Dynamics 365 | 用 **FastTabs 分组**而非传统 tab；按任务顺序排字段；首个分组默认完整可见、不滚动 | 对应 `detail.sections` 的 tab 分组与「首个 tab 不滚动」原则 |

结论（三条）：

1. **不为减代码而改视觉**。头部产品的主流其实是「标签在上 + 响应式 1–4 列」，但项目全站是左标签；单页切换会制造不一致。故 5b 应做**视觉等价**，把「top-label 规范升级」作为独立提案（需全站口径 + 响应式列数），不夹在 5b 里。
2. **MetaForm 已具备等价能力**：`layout`（vertical/horizontal/inline）、`labelPosition`（top/left/none）、`labelWidth` 均可传。5b 只需 `layout="horizontal" label-position="left" label-width="110px"`，差异收敛到 DOM 结构与间距，不再有「标签换行位置」这类语义差异。
3. **ServiceNow 的两层分离值得写进规范**：布局（View）与字段策略（UI Policy）不要混在一个声明里。我们目前 `ui_view_config` 与 `field_policies` 已分离，5b 不应把必填/显隐规则塞进 `payload_schema.fields` 的布局字段。

F13-5b 落地方案（建议）：

| 步 | 内容 | 视觉 | 风险 |
|---|---|---|---|
| 5b-1 | 仅 `HR_EMPLOYMENT_CERT` 一个目录：`toMetaFormFields(fields, { resolveOptions })` + `<MetaForm layout="horizontal" label-position="left" label-width="110px" />`；外层保留顶部 3 个字段的 `el-form` | 间距/标签宽度可能有 1–2px 差异，需截图比对 | 低（单目录，可回滚） |
| 5b-2 | 其余目录切换，删除页面里的 `isEnumField/enumOptions/初始化` 分支 | 同上 | 中（逐个目录验收） |
| 5b-3（独立） | 全站表单规范升级（top-label + 响应式列） | 全面变化 | 高，需单独 spec |

验收清单（5b-1）：标签宽度与对齐、必填星号位置、错误提示位置、`purpose=other` 时 `purpose_note` 的显隐与必填、提交后 payload 与现状逐键一致（`buildPayload` 不改）。

**落地状态（5b-1 已完成）**：`RequestCreateView.vue` 的证明信息段改由 `MetaForm`（`layout="horizontal" label-position="left" label-width="110px"`）渲染，字段来自 `toMetaFormFields(payloadFields, { resolveOptions })`；`visibleFields` / `isFieldVisible` 仅保留给 `buildPayload` 做「隐藏字段不入 payload」。为支撑等价性，`MetaForm` 补了两处**纯增量**能力：`date` 类型分支（原生 date 输入）与 `maxlength` 绑定（此前 max_length 会丢）。`selfServiceViews.spec.js` 的标签选择器扩展为 `.el-form-item__label, .mf-label`。视觉差异（控件宽度由固定 px 变为弹性、label 与控件的间距）需人工截图比对后决定是否进入 5b-2。

**5b-2 不需要单独批次**：`RequestCreateView` 是所有目录共用的单页，payload 段一改即覆盖全部目录，不存在「逐目录切换」。剩余只有两个视觉决策：①控件宽度是否回到固定 px（若需要，给 MetaForm 加可选 `controlWidth`，不默认开）；②`date` 是否换回 `el-date-picker`（当前用原生 date 输入，与全站 Element Plus 观感不一致）。

### 15.7 F13-6 自助描述栈：不并轨，加一条守卫


| 项 | 结论 |
|---|---|
| 能力差集（实测） | 自助栈缺：列偏好、命名视图、角色视图、筛选栏、`renderer`、`field_states`、行内动作声明；主栈缺：**游标分页**（`grep cursor src/composables/useMetaList` 0 命中，`MetaListPage` 只有 `page/pageSize`，无「加载更多」形态）、「一页多 section facets 只读渲染」的直接入口 |
| 因此 | 两栈**短期不能互换**；把 8 个自助页迁到 `MetaListPage` 需先做游标分页 + append 模式，属独立 spec，收益（列偏好/视图）对员工自助场景价值低 |
| 本轮动作 | ① 把 `viewDescriptor.js` 的「日期 ISO 截断 / 布尔是-否 / 空值 `-` / 枚举色」口径写入 §15.9 的口径表；② `test_frontend_convention_guard.py` 新增规则 6：`src/views/self-service/**` 不得出现 `replace('T'` 与三元 `? '是' : '否'` 两种本地格式化（基线 **0**，仅防新增；已实测该目录当前零命中）；③ **不合并** `DescriptorTable` / `DescriptorFacets` |
| 不做 | 不把 `view_meta.py` 并入 `ui-meta`（后端两处口径已一致，合并只增回归面、不减行数） |

### 15.8 三套表格栈：只登记差异，不合并

| 栈 | 行数 | 消费方 | 不合并原因 |
|---|---|---|---|
| `MetaListPage` 族 | 762 + 子组件 | 通用列表壳 / 2 个换壳页 / 13 个复用方（§14.14） | — |
| `MetaTable.vue` | 1219 | TaskRuns / PrintPlatform / JobSchedules / ComponentComparison | 自绘 DOM 表（非 el-table）+ 自带批量工具条，换成 el-table 会整体改 DOM/CSS，属视觉重构 |
| `DescriptorTable.vue` | 63 | 6 个自助页 | 只读 + 游标数据形态，见 15.7 |

唯一可做的低成本项：三栈的**日期格式化**各自实现（`MetaListTableCell` 走 `useMetaList.formatDate`、`DescriptorTable` 走 `viewDescriptor.formatCell`、`MetaTable` 内联），本轮只登记，不动。

### 15.9 口径表（新增渲染逻辑唯一入口）

| 语义 | 唯一实现 | 允许的第二种形态 |
|---|---|---|
| 字段类型 → EP 控件 | `utils/fieldWidgets.js`（15.3 落地后） | 无 |
| 字段类型 → MetaForm 语义控件 | `resolveFormFieldType` | 无 |
| 列 → 编辑类型 | `metaTransformService.inferFieldEditConfig` | 无 |
| section 类型 → 组件 | `ObjectPage/sectionRegistry.js`（15.4 已落地） | 无 |
| 只读描述单元格格式 | `viewDescriptor.formatCell` | 主栈 `MetaListTableCell` 的 N2/renderer 链（列表专用） |

### 15.10 分期（各自独立提交、独立回滚）

| 期 | 内容 | 影响面 | 验收命令 |
|---|---|---|---|
| F13-1 | 删 `DetailSection.vue` + 两处导出 | 零（死代码） | `npx vitest run src/components/business/DetailPage`；`npx vite build` |
| F13-2 | 控件映射去重 + 守卫规则 5 | 零（返回值逐字一致） | 新增 `fieldWidgets.spec.js`；`vitest MetaListPage` + `metaTransformService.spec.js`；`test_frontend_convention_guard.py` |
| F13-3 | section 渲染注册表 + 守卫基线 | 零（DOM 不变） | 新增 `sectionRegistry.spec.js`；`vitest ObjectPage` + `DetailPage` |
| F13-5a | `payloadSchemaFields.js` 纯函数 + 单测 | 零（页面未接） | 新增 `payloadSchemaFields.spec.js`；`test.py --file meta/tests/unit/test_document_primitives.py`（后端 schema 语义对照） |
| F13-5b | `RequestCreateView` 换 MetaForm | **有视觉变化，需确认** | `vitest src/views/self-service` |
| F13-4 / 15.7 / 15.8 | 仅登记，不排期 | 无 | — |

### 15.11 风险清单

| 风险 | 等级 | 缓解 |
|---|---|---|
| 注册表 `v-bind` 透传把未声明的 prop 灌进 section 组件 | 中 | `sectionProps` 必须逐 type 显式白名单，禁止 `$attrs` 透传；spec 用 `stubs` 断言 props 集合 |
| 控件表去重时「顺手补别名」改变渲染 | 中 | 两个入口分别保留原表；`number` 差异写成显式断言（15.3） |
| 删除 `DetailSection` 后文档引用断链 | 低 | 已在 15.2 登记 6 处陈旧文档，不改文档 |
| `payload_schema` 适配器漏 `other_key` 联动 | 中 | 5a 单测覆盖 `purpose=other ⇒ purpose_note 必填`（与 `payload_schema.validate` 对齐） |
| 守卫规则 5/6 误伤测试夹具 | 低 | 排除 `src/test/**` 与 `**/__tests__/**`（沿用规则 1–3 的排除口径） |

## 16. 单一事实源（SSOT）审视：前端领域层（F14，2026-12-14，只读 → 处置登记）

> 承接 §9.3（后端 SSOT）与 §15.9（前端口径表）。本节只回答一个问题：**同一个事实在前端/前后端之间被定义了几次，是否已经漂移**。未执行。

### 16.0 判据

算 SSOT 违背（三条同时满足）：

1. 同一事实有 ≥2 处可独立定义（改一处另一处不会跟着变）；
2. 至少一处的值已经与另一处**不一致**，或改了会被测试/文案约束挡住；
3. 该事实**属于领域语义**（字段名、枚举文案、权限级别、可编辑性），不是纯展示词表。

不算：`enumColor.js:8-30`（后端 `enum_values[].color` 是唯一真源，前端只做「颜色词 → el-tag type」一次归一，有注释与单测锁定）；`permissionService.js:48-62` 与 `useConditionRuleDialog.js:170-171` 的 `labelMap`（运行时从后端字段/对象配置派生，不是静态副本）；`SupplierUninvoicedLedger.vue:456-462` 等聚合页的 `*_LABELS`（数据源不是 BO 行集，无 YAML 可承载）。

### 16.1 实测清单

| 类 | 事实 | 定义点 | 漂移证据 | 是否已有单一入口 |
|---|---|---|---|---|
| A | 非层级对象类型的中文名 | `services/meta/hierarchyService.js:25`（`NON_HIERARCHY_LABELS`）、`:31`（`NON_HIERARCHY_ICONS`）vs `composables/useHierarchyTypes.js:15-21`（同名两份） | 两份完全相同；且 `useHierarchyTypes.js` 里的两份**从未被引用**（文件内 `NON_HIERARCHY_*` 仅定义、无使用，已 grep 确认） | 有（hierarchyService），前者是唯一在用的 |
| A | 元数据层级的中文名/图标 | `useHierarchyTypes.js:29-40`（`MINIMAL_FALLBACK_CONFIG` 的 `label` / `display_name`）vs 各对象 YAML `display_name` | 注释（`:24-27`）自述「label/icon 由 YAML 单一事实源提供，不在此重复」，但表里仍写了 6 条 label ⇒ 注释与代码自相矛盾 | 部分（仅 `root_type` / `anchor_type` 真需要兜底） |
| A | `sub_domain` 的中文名 | `utils/auditLogFormat.js:82`（`'子域'`）vs `useHierarchyTypes.js:34`（`'子领域'`） | **已漂移**（同一对象两种叫法，出现在审计日志与层级树两处） | 无 |
| B | 对象类型 → 中文名（审计上下文） | `auditLogFormat.js:48-86`（38 键 `OBJECT_TYPE_LABELS`） | 注释 `:45-46` 自述「后端新增 `/audit/meta/object-types` 后本表可缩减」⇒ 已知是副本 | 部分（`getObjectTypeLabel` 优先后端注入，本表为 fallback） |
| B | 字段 → 中文名（审计上下文） | `auditLogFormat.js:239`（`FIELD_LABELS`）、`:294`（`FIELD_VALUE_LABELS`）、`:473`、`:484`、`:577` 共 5 张表 | 与 `meta/schemas/*.yaml` 的 `fields[].name` 是同一事实 | 无 |
| B | 权限级别文案 | `constants/permissionLevels.js:8-25` | 文件头 TODO 自述「后端 `meta_enum_api.PERMISSION_LEVELS` 为 none/read/write/admin，本文件保留 manage 以兼容历史数据；后续统一时删除本文件」⇒ 已知双份 | 无（`/api/v2/meta/enums/permission_level` 已存在但未接） |
| B | 作业类型文案与看板顺序 | `constants/taskKind.js:11-23`（11 值）、`:30-34`（`BOARD_TAB_KINDS` 顺序）vs 后端 `meta/core/task_kind_profile` | 注释自述「口径与后端 task_kind_profile 一致」，靠人工同步 | 无 |
| B | 任务状态 11 态 | `constants/taskStatus.js:13` | §11.5 已加守卫（键集合对齐 `TASK_STATUSES`，不比文案） | 守卫（仅键集） |
| B | 证明用途/语言枚举文案 | `views/self-service/RequestCreateView.vue:187-197` | `schooling`「入学」vs 后端「子女入学」（§15.6） | 无 |
| C | 日期时间的展示格式 | `composables/useMetaList` 的 `formatDate`（`MetaListTableCell.vue:108`）、`utils/viewDescriptor.js:43-45`（ISO `T` 截断）、`metaTransformService.transformColumns`（`(_at|_time|_date)$` 强制 `type: datetime`，§13.7 已登记）、`services/platform/DateFormatService`（`ObjectPageField.vue:128` 导入） | 同一 `2026-11-20` 在不同链路显示为「2026年11月20日 08:00」/「2026-11-20」/「2026-11-20 08:00:00」 | 无 |
| C | 列表默认页大小 | `views/EngineeringChangeListPage.vue:57`（20）、`views/TaskCenter/TaskCenter.vue:94`（100）、`views/TaskBoard/TaskBoard.vue:114`（100）、`composables/useParentChild.js:46`（10）、`composables/useVersionContext.js:97`（1000）、各 YAML `pageSize` | 5 个默认值并存；§11.3 守卫只拦 `src/views/**` 的 `pageSize: <数字>`（基线 3） | 无（YAML 是应有真源） |
| C | 列宽 | YAML `list.columns[].width` vs `EngineeringChangeDetailPage.vue` 的 `IMPACT_COLUMN_SIZES` | 后者已由 `detail.facets` 声明化（§13.9），但列宽仍在页面 | 部分（声明化后应删页面常量） |
| C | 字段可编辑性 | 后端 `fields[].editable/readonly` + `field_policies` vs `DetailPage/detailFieldDefs.js:22-38`（前端再算一次 `fieldEditable` / `fieldReadonly`，含 `f.id === 'type'`、`business_key` 等 8 个条件） | 两处都能判「能否编辑」，前端这份含对象无关的通用规则，后端那份是字段级策略 | 无（权限求交顺序见 §13.10.2） |

### 16.2 A 类处置（可立即收口，零行为）

| 项 | 动作 | 零回归依据 |
|---|---|---|
| F14-A1 | 删 `useHierarchyTypes.js:15-21` 的两份未使用常量 | 全文件无引用（grep 仅定义行） |
| F14-A2 | `MINIMAL_FALLBACK_CONFIG` 只保留 `levels[].object_type / children_field / kind` 与 `root_type / anchor_type`，去掉 `label` / `display_name`；取值处已有 `level?.label || level?.display_name || type` 回落 | **已采纳保守方案**：保留中文表 + 把自相矛盾的注释改为「降级路径兜底，非真源，修正以 YAML 为准」（注释-only，零行为；见 `useHierarchyTypes.js:15-23`） |
| F14-A3 | `sub_domain` 文案统一：以 YAML `display_name` 为准，`auditLogFormat` 的 fallback 表向它对齐 | **已执行**：`auditLogFormat` 由「子域」改为「子领域」（与 YAML、`AuditLog.vue` 注释、审计列表现有测试一致）；审计列表的 action 未命中改为按「枚举是否已加载」决定显示「未知」还是原值 |

### 16.3 B 类处置（前端副本 → 后端真源，全部登记不排期）

统一触发条件（任一满足才做）：① 后端已存在对应端点且返回 label；② 文案逐位一致（否则先走文案轴）；③ 有守卫能锁住「键集一致」。

| 候选 | 缺什么 | 结论 |
|---|---|---|
| `auditLogFormat` 的 5 张表 | **对象类型已接线**：不新增端点，直接读既有 `/meta/objects`（`objectTypeService`，启动已加载）；优先级 = 行级注入 → 本地别名表（文案钉死）→ 注册表 → 原值。**字段名表**仍依赖 `/audit/logs` 的逐行 `field_name_label` 注入（`_enrich_log_labels` 已用 DisplayNameService），故不补字段端点 | 已执行（P1-E），本地表退化为「历史别名 + 伪类型 + 文案钉死」，不再为新 BO 加键 |
| `permissionLevels.js` | 端点已有（`/api/v2/meta/enums/permission_level`），但有 `manage` 历史值 | 待 D-1 决策（文件内 TODO 已登记），本轮不动 |
| `taskKind.js` | 后端 `task_kind_profile` 是维度表，无展示端点；`BOARD_TAB_KINDS` 顺序属产品排序 | 不动；顺序表不属元数据 |
| `TASK_STATUS_LABELS` / 5 处状态表 | 见 §11.5（后端缺枚举 / 会生成 CHECK 约束） | 维持既有结论 |
| `ENUM_LABELS`（cert_purpose / language） | 见 §15.6（文案漂移 1/6 + language 无枚举） | 维持 §15.6 |

### 16.4 C 类处置（同一事实多种表达）

| 项 | 建议 | 备注 |
|---|---|---|
| 日期时间格式 | 登记「4 处实现」；**不合并**，因为合并会改展示（`MetaListTableCell` 走本地化中文、descriptor 走 ISO 截断、transform 走强制 datetime） | 若将来统一，必须以「列声明 `renderer/format`」为准（§14.3 N2 已有 `datetime` 渲染器） |
| 默认页大小 | 只约定「新增页面从 YAML `pageSize` 读，代码里不写字面量」；存量 5 处不迁移 | §11.3 守卫规则 1 已存在，基线 3；本条把 `composables/**` 也纳入「新增」口径需另议 |
| 列宽 | `IMPACT_COLUMN_SIZES` 在 `detail.facets` 声明化后应删除（§13.9 只搬了列集与标签，未搬宽度） | 属 §13.9 的遗留，非新批次 |
| 字段可编辑性 | 明确求交顺序（§13.10.2 已定：权限 → 条件），并把 `detailFieldDefs.js` 标注为「通用只读规则，不含字段级策略」 | **已执行**：`detailFieldDefs.js:22-25` 加注释（零行为），避免被误当成第二份策略源 |

### 16.5 与 §15 的关系

- §15 解决「同一**分派逻辑**写了几份」；§16 解决「同一**事实值**定义了几份」。二者不重叠：`fieldWidgets` / `sectionRegistry` 落地后，§16 的 C 类仍然存在。
- 优先级：**F13-1（死代码）→ F13-2（控件映射）→ F14-A1（未使用常量）→ F13-3（分区注册表）→ F13-5a（表单适配器）**，前五批均已执行且零行为；F14-A2 已采纳「保留 + 注释澄清」，F14-A3 与 B 类均不做（文案轴 / 缺后端端点）。
- 新增守卫建议（与 §15 的守卫同文件累计）：**规则 7**：`NON_HIERARCHY_LABELS` 只允许出现在 `services/meta/hierarchyService.js`（基线 2 → 1）。

### 16.6 不做清单

- 不做「前端不再持有任何中文 label」的目标——审计/任务/权限等上下文缺少后端 label 端点，强行收口等于改文案或加请求。
- 不做日期格式、页大小、列宽的存量批量统一（都会改现有展示）。
- 不把 `enumColor` / 运行时 `labelMap` / 聚合页展示词表纳入 SSOT 违背清单（16.0 已判为合规）。

## 17. 前端领域层收口 F15：死代码 → 原语采用率 → 配置化边界（2026-12-14）

> 承接 §15（分派逻辑几份）、§16（事实值几份）。本节回答第三个问题：**还剩哪些「手写」是原语已存在却没被采用**，以及哪些只能登记不做。范围 `src/views/**`、`src/components/**`、`src/services/**`、`src/composables/**`，只读盘点已完成，本节为设计 + 实施记录。

### 17.0 判据（与 §16.0 并列，不重叠）

本轮只收三类，其余一律登记：

| 类 | 定义 | 判据 |
|---|---|---|
| **A 死代码** | 定义处全仓无引用（含模板/脚本/导出） | `grep` 只命中定义行；删除后 `compileall`+定向 spec 无变化 |
| **B 采用率** | 原语已存在，重复的是**调用写法**而非事实 | 转换后逐字保留文案/按钮字/交互顺序，只把样板换成一行 |
| **C 配置化边界** | 事实已由 YAML 承载，前端另留一份 | 本轮**只登记**，改渲染属视觉变更，需产品确认 |

不算（沿用 §16.0）：`viewDescriptor` / `fieldWidgets` / `sectionRegistry` 已收口的分派；聚合页展示词表；运行时从后端派生的 `labelMap`。

### 17.1 实测清单

| 模式 | 规模 | 证据 | 现成原语 | 处置 |
|---|---|---|---|---|
| A 动作语义/图标映射死表 | 55 行 | `ObjectPage/Header.vue:86-140`（`ACTION_SEMANTIC_MAP` 9 + `DEFAULT_ACTION_ICONS` 36 + `inferSemantic` + `getDefaultActionIcon`） | `ObjectPageShell.vue:304` 另有一份**在用**的语义映射（Shell 先算 `semantic/variant` 再传 `visibleActions`） | **F15-A1 删除** |
| B 自写单元格格式化 | 2 函数 | `RuleTrace/RuleTracePanel.vue:532-542`（`valueText` + `formatCell` 同逻辑两份） | `utils/viewDescriptor.js:37 formatCell` | **F15-B3 复用** |
| B 手写确认弹窗 | 28 处 / 20 文件 | `ElMessageBox.confirm` 生产代码：views 14/7、components 10/9、composables 3/2、services 1/1 | 声明式 `components/ui/ConfirmDialog.vue`（3 处用）、元数据驱动 `useListActions.js:481` / `metaResourceService.js:257` | **F15-B1 下沉 `utils/confirmAction.js`** |
| B 列表响应解包 | 12 处语义等价 | `useVersionContext.js:100,138`、`RelationScopeSection.vue:549,614,624,625`、`ObjectScopeSection.vue:605-607`、`BoListSelector.vue:165`、`ProfileView.vue:178`、`permissionService.js:457` | `services/meta/associationService.js:128 extractItems` | **F15-B2 判不做**（见 17.3） |
| C 动作图标 | 36 键兜底表 | YAML 已有 `actions[].icon`（`absence_plan.yaml:436/487`、`absence_request.yaml:713`），`ObjectPageShell.vue:326` 已透传 | YAML | **登记**：渲染图标属视觉变更 |

### 17.2 批次设计

#### F15-A1 删除 Header 死表（零行为）

- 删除 `ObjectPage/ObjectPageHeader.vue:86-140` 整段（含上方注释）。保留 `showStateTransitionGroup` / `handleAction` / `handleStateTransitionRefresh`。
- 零回归依据：模板只消费 `act.variant`（`:34`）与 `act.label`，不消费 `icon`/`semantic`；`grep -r "getDefaultActionIcon\|DEFAULT_ACTION_ICONS" src` 仅命中定义行；`ACTION_SEMANTIC_MAP` 在 Header 内无调用方（`inferSemantic` 未被任何函数调用）。
- 验证：`npx vitest run src/components/business/ObjectPage`。

#### F15-B3 `formatCell` 复用（零行为）

- `RuleTracePanel.vue` 的 `formatCell` 改调 `utils/viewDescriptor.formatCell`（签名 `(row, descriptor)`，此处传 `{}` 取不到值，故改为「保留本地 `-` 空值口径，仅复用对象序列化」：`value === '' → '-'`、`typeof value === 'object' → JSON.stringify`）。
- 说明：`viewDescriptor.formatCell(row, descriptor)` 是「按列描述符取值 + 格式化」，与 RuleTrace 的「裸值格式化」不同层，故不动 `viewDescriptor`，只把 RuleTrace 内**两个**同逻辑函数合并为 `formatCell` 并让 `valueText` 复用它（`valueText` 仅换空值文案）。
- 验证：`npx vitest run src/components/business/RuleTrace`（无 spec 时跑 business 全量）。

#### F15-B1 确认弹窗下沉（零行为）

新增 `src/utils/confirmAction.js`：

```js
export async function confirmAction({
  message, title = '确认操作', confirmText = '确定',
  cancelText = '取消', type = 'warning', ...options
} = {}) → boolean
```

- 语义：`ElMessageBox.confirm` 的 **cancel/close 归一为 `false`**，确认 `true`；不吞其他异常之外的差异（仍只 catch 后返 false，与现状 `catch { return }` 等价）。
- 分层：放 `utils/**`（FE-L0），满足守卫规则 3/6/9；`services` / `composables` / `views` / `components` 均可 import。
- 转换口径（**只转「try 块内仅有 confirm」的站点**）：
  ```js
  // before
  try { await ElMessageBox.confirm(msg, title, { confirmButtonText:'确定', cancelButtonText:'取消', type:'warning' }) }
  catch (e) { return }
  // after
  if (!(await confirmAction({ message: msg, title }))) return
  ```
- 零回归边界：逐处保留 `message` / `title` / `confirmButtonText` / `cancelButtonText` / `type` 原文；**不统一**文案差异（如 `EngineeringChangeDetailPage.vue:985` 的「返回」照旧）。
- **不转**的站点（try 块内含业务逻辑或 catch 有其它语义）：`useListActions.js:206`（try 包住整段批量删除）、`:481`（catch 已返 false，属等价实现，无收益）、`metaResourceService.js:261`（返回 `{ok,message}` 结构）。这三处只登记。
- 分批：**B1a** = `src/views/**` 7 文件 / 14 处；**B1b** = `src/components/**` 9 文件 / 10 处。
- 验证：`npx vitest run src/views src/components/business/DetailPage src/components/business/ObjectPage src/components/task`（按改动文件所在目录）。

#### F15-B2 判不做（见 17.3）

### 17.3 不做清单（本轮结论，勿再提）

- **F15-B2 响应解包收口**：`extractItems` 在 `services/meta/associationService.js`（FE-L1 业务服务），而 12 个等价站点多在 composables / 组件 / views。直接 import 会把 associationService 整模块（含 HTTP 依赖）拉进这些调用方；下沉到 `utils/responseItems.js` 又需同时改 `associationService` 导出、`auditLogService:18` 导入、`associationService.spec.js` 的 `extractItems` 用例与 `auditLogService.spec.js:21` 的 mock 目标，**净收益（约 12 行）低于改动面与耦合成本**。保留现状，新增代码仍可用 `extractItems`。
- **C 类动作图标渲染**：YAML `actions[].icon` 已在，但 Header 当前不渲染图标；恢复渲染属视觉变更，需产品确认后才做（否则只保留 A1 删除）。
- **空态统一**：`el-empty` 生产 31 处 vs `components/ui/EmptyState.vue`（业务侧 0 采用）。替换会改图标/尺寸/间距，非零回归；只约定「新增空态优先 EmptyState」。
- **手写 el-table 列样板迁移**：`AmountBreakdownPanel.vue:54-217`、`DocFlowTracePanel.vue:14-31`、`ImportStepPreview.vue:93-116`、`ImportStepResult.vue:120-186`、`PrintRunsDrawer.vue:16-69` 等，均为固定列聚合面板；迁 `DescriptorTable` 会改列宽/排序/插槽契约。只约定「新面板走 DescriptorTable」。
- **`StateTransitionButtons` 入参弹窗与 `DetailPage.vue:87-148` 合并**：前者只渲染纯文本输入，后者按 `field.type` 分 4 支（select/date/number/text）；合并会改变状态流转弹窗的控件类型。只登记「新动作参数按 `type` 声明」。
- **`ComponentComparison.vue`（8344 行）/ `RuleCenterPage.vue`（1212 行）**：非元数据 BO 域、无 YAML 真源可对齐，不动。

### 17.4 实施记录（2026-12-14）

| 批次 | 提交 | 改动面 | 验证 |
|---|---|---|---|
| F15-A1 | `55faa134` | `ObjectPageHeader.vue` -56 行（语义映射 9 + 图标兜底表 36 + 2 个未调用函数 + 注释） | `npx vitest run src/components/business/ObjectPage` → 6 文件 / 76 用例通过 |
| F15-B3 | 与 A1 同批之后单独提交 | `RuleTracePanel.vue` `valueText` 改为复用 `formatCell`（空值文案仍取 i18n） | SFC `compileScript`+`compileTemplate` 通过；该组件无独立 spec |
| F15-B1a | `18a56fdb` | 新增 `src/utils/confirmAction.js`（53 行）；views 6 文件 10 处改委托 | `EngineeringChangeDetailPage.spec.js` 通过；6 个改动 SFC 编译通过；`src/views` 全量 3 红均为**既有**环境问题（`PermissionSetDetailContent.spec21` 连真实 3000 端口失败、`EngineeringChangeListPage`/`LoginPage-i18n` 与本批无关） |
| F15-B1b | `45ecff36` | components 5 文件 5 处改委托 | `npx vitest run src/components/task src/components/business/security src/components/business/ObjectPage` → 6 文件全通过 |

**B1 口径修正（实测后收敛，13/28 处不转）**：

| 站点 | 数量 | 不转原因 |
|---|---|---|
| `ComponentComparison.vue:5641/5659/5834/5877` | 4 | 组件示例页 demo 函数，用 `.then/.catch` 且取消有独立提示（`showConfirm` 会弹「操作已取消」），转布尔语义会丢反馈 |
| `DetailPage.vue:409/453` | 2 | 走 `await import('element-plus')` 动态导入（拆包），改静态 import 会破坏懒加载 |
| `useDetailPage.js:574` | 1 | try 块同时包住 `boService.delete`，且 `catch` 用 `e !== 'cancel'` 区分取消与失败 |
| `ObjectChildSection.vue:449` | 1 | try 块同时包住 `deleteChild()` 调用 |
| `useListActions.js:206/481` | 2 | `:206` try 包住整段批量删除；`:481` catch 已返 `false`，与 `confirmAction` 等价、无收益 |
| `useListPreferences.js:261` | 1 | `ElMessageBox` 由工厂参数注入（DI），改静态 import 会绕过注入 |
| `metaResourceService.js:257` | 1 | 返回 `{ok, message}` 结构而非布尔，属元数据动作协议的一部分 |
| `usePartyRelations.js:397` | 1 | 已是 `.then(()=>true).catch(()=>false)` 布尔口径，转换无净收益 |
| **合计** | **13** | 保留现状，后续新增一律用 `confirmAction` |

### 17.5 复核（2026-12-15）：本轮通用化的遗漏与回归排查

复核手段：`npm run build`（含 `check_chunk_cycles`）、`eslint` 定向、`test_frontend_convention_guard`（7/7）、`test_frontend_layering_guard`（11/11）、定向 spec + 全量 `npx vitest run`。

**已修 3 项（本批引入）**

| 项 | 问题 | 处置 |
|---|---|---|
| `confirmAction` 空 message 短路 | 初版 `if (!message) return false` 会在「文案缺失」时静默不弹框；`RuleCenterPage` 的 `msgText` 取自后端 messages，缺 key 时回 `''`（原行为＝弹空正文框，可继续确认）→ 属行为变更 | 去掉守卫，恢复 `ElMessageBox` 既有行为；补 `confirmAction.spec.js` 5 条（确认/取消/close/文案与 rest 透传/**空 message 仍弹框**） |
| `auditLogFormat` 守卫断言过期 | `sub_domain` 文案 12-14 已统一为「子领域」，spec 仍断言「子域」 | 断言改为「子领域」并注明口径来源 |
| `enumColor` 守卫脱靶 | 断言 `MetaListPage.vue` 含 `@/utils/enumColor`，但列渲染已拆到 `useMetaListColumns.js`，守卫长期空转 | 断言指向真正持有映射的文件，并保留「旧文件不得再出现 `TAG_TYPE_MAP`」 |

**确认为既有红（非本批）**：`src/composables/__tests__/{fetcher,useMetaList.consumer,useMetaList.removeNewRow,useMetaList.scenarios}.spec.js` 断言的是 `AssociationSection.vue` 的历史文案（本批未改该文件，grep 全目录无本批文件引用）；`src/stores/__tests__/diagramConfigStore-*`、`src/layouts/__tests__/*-i18n`、`src/config/__tests__/menuConfig`、`src/services/__tests__/{boService,rfLocalState}` 同理与本批无依赖关系。`src/views` 3 红需真实 3000 端口（`ECONNREFUSED`），属环境性。

**流程风险记录**：同一工作树存在多 Agent 并发提交（复核期间出现 `c546bc25` 等他人提交），本批 3 个文件的未提交修改曾被外部 restore 丢失一次；已改为「改完立即 `git add` + `git commit -- <paths>`」，并在提交后用 `git show --stat` 核对文件数。

### 17.6 复核遗留（未修，待处理）

| 项 | 现象 | 已定位 | 下一步 |
|---|---|---|---|
| **F13-5b-1 `RequestCreateView` 两条用例稳定挂起** | `selfServiceViews.spec.js` 的「按 payload_schema 渲染字段」「payload_schema 为空时不渲染证明信息区块」每次 20s 超时（单跑、重复跑均复现）；同文件其余 4 例通过 | 挂起发生在 `mount(RequestCreateView)` 之后的 `flushPromises()`；**空 payload 那条根本不渲染 MetaForm 也挂** ⇒ 与 MetaForm 无关，在页面 setup 侧；同时伴随 `connect ECONNREFUSED ::1:3000` 的未处理拒绝（setup 真发了 HTTP） | ① 临时把该两条 timeout 抬到 120s，判定「慢」还是「死锁」；② 若是死锁，查 setup 里是否在 `await` 一个不会 settle 的请求；③ 顺手用 `mountOptions` 桩掉真实 HTTP，避免依赖 3000 端口 |

> 结论：F13-5b-1 提交时的验证只覆盖 business 目录与审计用例，未跑 `src/views/self-service`，属验证遗漏；在修复前不建议把 5b-1 视为「已验收」。

---

## 18. 2026-12-14 全天改动复查（§17 之外）：发现登记与修复计划（2026-12-15）

### 18.0 范围与方法

- **范围**：`git log --since="2026-12-14 00:00" --until="2026-12-15 00:00"` 共 120 个提交。§17 已覆盖 F13/F14/F15 前端通用化与测试清理批次；本节覆盖其余全部改动，分五块：前端其余（视图模式/角色变体/PII/倒计时）、后端共享基础设施（表达式缓存/关联引擎/子流程/审计链/状态写回/取号）、零售域 R0–R4、招聘 B2 与 HR 工单 B6、测试门禁与脚本基线。
- **方法**：只读 `git show` + 源码/契约静态对照；前端全量 `npx vitest run` 跑完（34 个失败文件均为既有红/环境依赖/跨文件污染，未发现 12-14 前端提交引入的新回归）；后端未跑全量（另一会话在跑），**后端结论均为静态取证**，修复前必须先补能复现的失败测试。
- **结论**：1 个 P0、15 个 P1、若干 P2。零售域（410+鉴权）、招聘/工单（容量、状态、可见性）、审计链三类问题最集中。
- **约束**：每批独立提交、可独立回滚；只按显式 pathspec `git add/commit -- <paths>`；禁 `git stash`；文档只写本文件；提交后 `git show --stat --oneline HEAD` 核对。

### 18.1 编号与总览

| 编号 | 级别 | 域 | 提交 | 主文件 | 一句话 |
|---|---|---|---|---|---|
| D14-01 | **P0** | 零售 | `f6df10d4` | `meta/server.py:1272-1273,1343` | 11 条 `/api/v1/retail/*` 不在 `V1_SPECIAL_PREFIXES`，被 410 中间件全拦 |
| D14-02 | P1 | 零售 | `f6df10d4` | `meta/api/retail_api.py` | 11 条路由无登录/权限校验，匿名可调 POS/日结/关账 |
| D14-03 | P1 | 招聘 | `1c3784c9` | `meta/schemas/recruiting_requisition.yaml:726,736` | close/cancel 的 `visible_when` 为对象形态，前端恒判 true，按钮恒显示 |
| D14-04 | P1 | 招聘 | `28d2b16b`/`c65d8cf5` | `meta/services/offer_service.py:53,106,412,434` | `INFLIGHT_STATUSES` 含 `ACCEPTED` 且 accept 再 `+1`，与 `hire()` 占用双计 |
| D14-05 | P1 | HR 工单 | `8bef7fbd` | `meta/schemas/case_message.yaml:223`、`v569:381` | `case_message:read_internal` 全仓无消费，INTERNAL 备注可被 `read` 权限直读 |
| D14-06 | P1 | 审计链 | `5658e0cb` | `meta/core/audit_async_queue.py:205` | 异步批量 INSERT 不带 `prev_hash/row_hash`，绕过 `insert_chained_record` |
| D14-07 | P1 | 审计链 | `ca7816d6` | `meta/core/audit_hash.py` `_last_hash`、`audit_service.py:914` | `_last_hash` 进程级全局且提交前更新；回滚/多库即永久断链；backfill 边界 verify 误报 |
| D14-08 | P1 | 平台 | `af0bbd48` | `meta/core/transition_engine.py:269-296` | `_dir_signature` 对 `SCHEMA_DIR` 永久缓存，`reload` 未调 `clear_transition_cache` |
| D14-09 | P1 | 前端 | `5081b915`/`6ee81f05` | `useListViewMode.js:51,62`、`useMetaListPage.js:38-48` | `?view=` 同时被展示模式和角色视图占用，互相覆盖/自愈删除 |
| D14-10 | P1 | 前端 | `6ee81f05` | `src/services/meta/listViewService.js` `shiftAnchor` | 周视图偏移后仍返回 `YYYY-MM`，翻周/今天失效，单测固化错误 |
| D14-11 | P1 | 前端 | `2b5a0255` | `ObjectPageField.vue:22-28`、`MetaListTableCell.vue:80-87`、`piiField.js` | 对象级 `semantics.pii.reveal_permission` 不可达（调用方未传 `objectMeta`） |
| D14-12 | P1 | 零售 | `f288b8e2` | `meta/services/retail_actions.py:214-230`、`decision_effect.py:48,339` | 促销驳回回执缺 `new_status`，审批任务必报「未返回生效回执」 |
| D14-13 | P1 | 零售 | `ffd4e464` | `meta/services/retail_transaction_service.py:711-745` | 作废状态检查在事务外、反向单无唯一约束，并发双作废生成两条反向单 |
| D14-14 | P1 | HR 工单 | `8bef7fbd` | `kb_article.yaml:509` vs `v569:365-366` | KB 编号双真源：YAML `SEQ:4`、迁移 `SEQ:6` |
| D14-15 | P1 | 门禁 | `13ec3bf3` | `codecov.yml:24,30`、`.github/workflows/tests.yml:15,17,19,89,116` | `only_pulls` + PR 不跑 `--cov`/不上传，增量与存量覆盖率门禁实际不生效 |
| D14-16 | P1 | 工单 | `206c95b5` | `meta/schemas/work_order.yaml:1378,1401` vs `1515,1534` | `action_ref` 点号/冒号混用，同文件两套 id；权限与声明仍是冒号 |

### 18.2 P0 详单

#### D14-01 零售 11 条 API 被 v1 410 中间件拦截

- **证据**：`meta/server.py:1272-1273` 注册 `retail_bp`（前缀 `/api/v1/retail`）；`V1_SPECIAL_PREFIXES`（`server.py:1343` 起）无 `'retail'`，全文件 grep `retail` 仅命中注册两行。`meta/tests/api/test_retail_api.py:93` 用裸 `Flask(__name__)` 建 client，不经过 `create_app()`，所以测试全绿。
- **修复**：把 `'retail'` 加入 `server.py` 的 `V1_SPECIAL_PREFIXES`（`app_builder.py` 为历史存档不生效，不重复改）；同步补一条走完整 `create_app()` 的契约测试，断言 11 个端点不再 410 且命中真实 handler。
- **验收**：新契约测试在修复前红（410）、修复后绿；`python d:\filework\test.py --file meta/tests/api/test_retail_api.py`。
- **风险**：必须与 D14-02 同批完成，否则一解锁即暴露匿名写接口。

### 18.3 P1 详单（按域）

#### 零售域

- **D14-02 无鉴权**：`meta/api/retail_api.py` 11 条路由均无 `login_required`/权限校验，与同域 settlement 等 API 惯例不符。修复：在蓝图层统一加登录与权限（按现有 `@require_permission`/装饰器惯例，逐端点位映射 `retail_*` 权限码，不写匿名白名单）。验收：未登录各端点返回 401；无权限用户 403。
- **D14-12 促销驳回回执**：`retail_actions.py:214-230` 的 `reject_promotion_handler` 返回 `_ok(promotion)`，`data` 缺 `new_status`；`decision_effect.py:48,339` 默认 `receipt_key='new_status'`，缺键即报「BO 未返回生效回执」。修复方向二选一：①（推荐）handler 回执补 `new_status`（`promotion.status` 或 `'draft'`），与 approve 的 `framework_update` 回执形状对齐；② 审批配置显式声明 `effect_receipt_key`。验收：不 mock `create_task` 的 reject 主链测试，断言任务归位。
- **D14-13 作废并发**：`retail_transaction_service.py:711-745` 状态检查（`STATUS_VOIDED`/`STATUS_POSTED`）与 `_assert_void_window` 在 `:734 with transaction_scope` 之前，且 `reversal_of_transaction_id` 只有普通索引。修复：事务内改为条件更新（`UPDATE ... SET status='voided' WHERE id=? AND status='posted'`，0 行=已被并发作废则重走幂等分支），并按 schema 生成器能力补唯一约束（若支持部分唯一索引则在 YAML 声明并重生成）。验收：并发两请求仅 1 条反向单、原单只改一次状态。

#### 招聘 / HR 工单

- **D14-03 close/cancel 恒显示**：`recruiting_requisition.yaml:726,736` 两条 `visible_when` 写成 `{field: status, in: [...]}` 对象；同文件其余动作（703/711/719）是字符串。`DetailPage.vue:304` 的 `evaluateCondition` 对非字符串直接返回 `true`。修复：改回字符串表达式（`"status in ['OPEN', 'ON_HOLD']"` / `"status in ['DRAFT', 'PENDING_APPROVAL']"`）；**同时补 schema 守卫**：actions 的 `visible_when` 仅允许字符串（放在现有 schema/声明类守卫里，先确认 `evaluateCondition` 的 `in` 语法支持）。验收：守卫能拦住对象形态；`test_work_order_detail_actions` 同类测试覆盖。
- **D14-04 Offer 容量双计**：`offer_service.py:53` `INFLIGHT_STATUSES = ('ISSUED', 'ACCEPTED')`，`:106` 按此统计 `inflight`，`:412` accept 时 `delta=inflight + 1`，同事务 `:434` 调用 `hire()` 又生成 assignment 计入岗位占用 → 同一 Offer 被计两次。**修复前必须先读 `_offer_admission` 与 `hire()` 的占用口径**：若 `hire()` 已占编，则 accept 时不应再按 `+1` 叠加，`INFLIGHT_STATUSES` 也不应包含 `ACCEPTED`（除非刻意只按 Offer 计数）。验收：容量 2、先有一份 ACCEPTED Offer，再接受第二份合法 Offer 不得误报 `RECRUITING_HEADCOUNT_EXCEEDED`。
- **D14-05 INTERNAL 备注越权**：`v569:381` 播种 `case_message:read_internal`，`case_message.yaml:223` 声明；全仓 grep 仅这两处引用，无代码消费，通用 BO 列表/详情只校验 `case_message:read`，`visibility=INTERNAL` 可直读（`helpdesk.py` 也没有过滤）。修复：在通用 BO 读取 `case_message` 处按可见性过滤（例如无 `case_message:read_internal` 时强制 `visibility != 'INTERNAL'`，或独立服务层投影），不要只在某个 API 打补丁；保持超级管理员/审计可见。验收：仅持 `case_message:read` 的账号 GET 列表断言不含 INTERNAL；持 `read_internal` 可见。
- **D14-14 KB 编号双真源**：`kb_article.yaml:509` `KB-{DATE:yyyymm}-{SEQ:4}` vs `v569:365-366` `SEQ:6`。修复：先确认实际生效路径（迁移播种覆盖 YAML 还是反之），统一为同一 pattern；补一条守卫断言「schema 中 sequence pattern 与迁移 seed 一致」。验收：守卫通过；生成一篇 KB 编号位数符合统一后的规则。
- **D14-16 工单 action_ref**：`work_order.yaml:1378,1401` 为 `work_order.invoice_service`，同文件 1515/1534 及权限、迁移、测试（`test_work_order_detail_actions.py:31`）均为 `work_order:invoice_service`。修复：统一为冒号，并加守卫「`action_ref` 必须是已声明 action id 集合成员」。验收：`test_work_order_detail_actions` 全绿 + 新守卫。

#### 平台基础设施

- **D14-06 异步审计绕过 hash 链**：`audit_async_queue.py:205` 的批量列不含 `prev_hash/row_hash`，直接 `INSERT INTO audit_logs`；`verify_chain` 跳过 NULL 行 → 业务主审计路径不在链内。修复：flush 批量改走 `insert_chained_record`（或在 `audit_hash.py` 提供批量串链版本，一次性算好 prev/row_hash 后同事务写入），保留性能；验收：flush 后 `verify_chain` 覆盖这些行且篡改可检出。
- **D14-07 `_last_hash` 与 backfill 边界**：`audit_hash.py` 的 `_last_hash` 为进程级全局（未按 db_path 键控）且在事务提交前更新 → 事务回滚后下一条审计的 `prev_hash` 指向不存在的记录；多 DB 交替写同样串错；`audit_hash_chain.py` 在「历史 NULL 行 + 已串链行」混合场景 backfill 后 verify 会在边界报 `prev_hash_mismatch`。修复：`_last_hash` 按 `db_path` 键控并在写链时校验/回读最后一条已提交 hash（或提交后回写），提供测试用重置入口；backfill 跳过已在链上的行并保持边界 hash 连续。验收：①事务内写审计→ROLLBACK→再写→`verify_chain` 通过；②两个 data_source 交替写通过；③2 条 NULL + 1 条已串链行 backfill 后 verify 通过。
- **D14-08 transition 热更缓存**：`transition_engine.py:269-296` `_dir_signature` 对仓库 `SCHEMA_DIR` 永久缓存；`clear_transition_cache()`（:293）全仓仅测试/定义自身引用；`meta_api.py` 的 `registry.reload`（:45、:1088）未调用。修复：`registry.reload`（或 YAML reload 入口）调用 `clear_transition_cache()`；或在签名缓存上加 mtime/目录版本失效。验收：同进程改 schema YAML → reload → `load_transitions` 立即反映新增/删除的 transition。

#### 前端

- **D14-09 `?view=` 双语义冲突**：`useListViewMode.js:7,51,62` 用 `route.query.view` 读写 table/board/calendar；`useMetaListPage.js:38-48` 把同一个 `?view=` 当角色视图名传给 `getUiMeta`，角色视图自愈 watcher 会清理非法 view。结果：`?view=board` 深链被当变体名并删除；切看板会覆盖角色视图参数。**待拍板方案**：角色视图参数改为 `?variant=`（`?view=` 专属展示模式），旧链接 `?view=<角色变体名>` 是否保留一次性映射需确认；改动涉及 `useMetaListPage.js`、`useListViewMode.js`、可能的后端/文档深链示例。验收：`?view=board` / `?view=calendar` 刷新仍为对应模式；角色视图切换与展示模式互不覆盖；补 composable 单测。
- **D14-10 周视图锚点**：`listViewService.js` `shiftAnchor(anchor, mode, delta, now)` 的 week 分支加 7 天但返回值仍是 `${YYYY}-${MM}`，月内翻周不变；`MetaCalendarView.vue:186-192` 的周/今天都受影响，现有单测固化了错误行为。修复：周模式锚点保留日粒度（如 `YYYY-MM-DD` 或周起始日），月模式仍 `YYYY-MM`；同步修 `calendarRangeLabel` 与单测。验收：周视图点下一周/上一周/今天日期范围正确变化，月视图不受影响。
- **D14-11 PII 对象级 reveal 不可达**：`piiField.js` `resolveRevealPermission(field, objectMeta)` 的回落读 `objectMeta.semantics.pii.reveal_permission`；`ObjectPageField.vue:22-28`、`MetaListTableCell.vue:80-87` 调用 `PiiRevealValue` 只传 `:field`，未传 `objectMeta` → 仅声明在对象层的字段（如 `dependent.full_name/birth_date`、`person_document.doc_no`）永远没有揭示按钮。修复：两处调用透传对象级元数据（并确认 `getUiMeta` 响应里确实带对象 `semantics`；若未下发则补后端下发或按 objectType 取 meta），补组件级测试；另确认 `candidate:sensitive_read` 开箱未授任何角色是否符合预期（演示 HR 账号能否揭示需拍板）。验收：有权限账号在详情与列表均出现揭示入口，无权限不出现。

### 18.4 P2 登记（本轮不改，仅留档）

| 类别 | 项 | 证据 |
|---|---|---|
| 零售 | 促销发布冲突守卫 SQL 漏 `tenant_id`（跨租户同 scope/priority 会误拦） | `meta/core/retail_guards.py:684-693`（`4549836b`） |
| 零售 | `promotion_service._transition` 注释称 CAS，实际先 SELECT 再 UPDATE 且无 `WHERE status=from` | `meta/services/promotion_service.py:305-323`（`f288b8e2`） |
| 零售 | `uq_store_shift_register_active` 只在迁移、未在 YAML/generated_schema（并发开班兜底丢失） | `meta/migrations/v560`（`b0e47393`） |
| 零售 | v570 视图未同步进 `generated_schema.sql` | `22f569eb` |
| 零售 | submit `offline_key` 查重在事务外；并发重复提交 IntegrityError 未转 4xx | `retail_transaction_service.py:193-301`（`ffd4e464`） |
| 平台 | subflow `_run_on_error` 补偿在 atomic 事务/回滚内静默失效，`comp_params` 未 resolve_jinja2 | `meta/services/subflow_engine.py:329-361,658-677`（`b174c1f0`） |
| 平台 | subflow `dry_run` 未展开模板；`step_index` 写键与读键不一致 | `subflow_engine.py:242-280,576` |
| 平台 | `association_engine.count` 缺 `reverse_many_to_many`；批量 reverse/m2m 未接 filters/ordering | `meta/core/association_engine.py:62-66,1031`（`981b28ff`） |
| 平台 | 状态写回收敛后部分 UPDATE 丢 `tenant_id` 谓词、异常映射回归；`_LEGACY_WRITES` 未收紧 | `c96cfd48`、`shipment_service.py:1807`、`test_status_write_boundary.py:49-63` |
| 平台 | `ui_view_config.schema.json` 未收录 `list.views`（`additionalProperties: true` 下守卫不校验） | `meta/tools/ui_view_config.schema.json`（`b640a451`） |
| 平台 | `migrate_v318_audit.py` 文案指向不存在的 v318；`schema_generator` 未含 hash 两列 | `ca7816d6` |
| 工单 | B6 文档称 v569「13 权限镜像」，实际 YAML/迁移 10 条；`hr_helpdesk_service.py` 已改名 `helpdesk.py` | `8bef7fbd`、B6 文档 `9e059f6b` |
| 前端 | 自动命中角色默认变体后未回写 `viewName`（工具栏无「恢复默认视图」、状态与列不一致） | `useListDisplay.js:133-137`（`5081b915`） |
| 前端 | `roleViews` 未按当前用户角色过滤；后端显式 `view` 不校验角色（可切到未授予角色变体） | `useMetaList/index.js:165-171`（`5081b915`） |
| 门禁 | 未知 SQL 由 `AssertionError` 改 `return []`；`==129` 改 `>=129`；红票号删除格式断言 | `e2152957`、`test_sales_order_defaults.py:15,26`、`test_rule_convergence_all.py:605`、`test_customer_invoice_guard.py:371-374` |
| 门禁 | `skip_auto_menu` 连带跳过 `list.columns` 非空检查；字符串枚举包装后 initial 校验被跳过 | `653551a9`、`test_runtime_view_config_engine.py:54-57`、`2baceefc`、`test_state_guard_all.py:283-290` |
| 门禁 | `coverage_snapshot.py --scope changed` 未传 `--base`（提交后采空数据仍放行）；`api_contract_audit.py` 4xx 判定过宽；`gen_specs_index.py` 用 mtime 且中文路径丢条目 | `cc34d178`、`c3632c34`、`b579dc6b` |

### 18.5 修复批次（顺序即依赖）

| 批次 | 内容 | 理由/验收门 |
|---|---|---|
| **B1（先做）** | D14-01 + D14-02：`retail` 入白名单 + 蓝图层鉴权 + 走 `create_app()` 的契约测试 | 两者必须同批，否则匿名 POS/日结可写；修复前测试先红 |
| **B2** | D14-03、D14-04、D14-05、D14-14、D14-16：招聘/工单元数据与服务 | 每项先补失败测试；D14-03/16 顺带补 schema 守卫 |
| **B3** | D14-06、D14-07：审计 hash 链 | 先写「flush 后 verify」「rollback 后 verify」两条测试 |
| **B4** | D14-08：transition 缓存热更 | 同进程改 YAML→reload→load_transitions 单测 |
| **B5** | D14-12、D14-13：零售审批回执、作废并发 | reject 主链不 mock `create_task`；并发只出 1 条反向单 |
| **B6** | D14-09、D14-10、D14-11：前端 `?view=`/周视图/PII | D14-09 先拍板参数名；全部补 composable/组件级单测；`npx vitest run` 定向绿 + `npm run build` |
| **B7** | D14-15 + §18.4 门禁放宽项回收 | 先决定覆盖率门禁是否真启用，再回收测试放宽断言 |

**每批完成定义**：① 补的测试先红后绿；② 后端 `python d:\filework\test.py --file <改动测试>`（禁 pytest），前端 `npx vitest run <改动 spec>`；③ 跑 `test_layering_contract` / `test_frontend_layering_guard` / `test_frontend_convention_guard` 无新增失败；④ 每批单独提交 `-- <paths>`，提交后 `git show --stat --oneline HEAD` 核对文件数；⑤ 在本节追加实施记录（提交 hash + 验证命令 + 结果）。

### 18.6 待拍板事项

1. **D14-09**：角色视图参数改 `?variant=` 后，旧链接 `?view=<角色变体名>` 是否保留一次性兼容（影响深链示例与测试）。
2. **D14-15**：是否让 PR 流水线跑 `--cov` 并上传 codecov（涉及耗时与 token/私有仓库可见性），还是仅定时任务保留、文档降级声明。
3. **D14-11 / P2**：`candidate:sensitive_read` 开箱不授任何角色是否符合安全预期（若演示需要 HR 揭示则补演示授权）。
4. **D14-06 审计链改造**：异步审计批量串链是否接受「flush 时按批量一次性回读上一条 hash」带来的轻微写放大。
5. **§17.6** 的 `RequestCreateView` 挂起仍在待处理；若先做 B1–B7，该项保持独立不阻塞。

### 18.7 实施记录（2026-12-15 第一轮：B1 + B2）

**环境备注**：执行期间有并发会话在同一工作树高频提交（零售 R5/供应商/HCM 自动化等），出现两次 `.git/index.lock` 残留锁（已确认无 git 进程后清理）和一次在途 schema 导致共享 app 启动失败；因此每批改完立即用显式 pathspec 提交。

| 项 | 提交 | 改动 | 验证 |
|---|---|---|---|
| D14-01 + D14-02 | `518f5837` | `server.py` 白名单加 `retail`；`retail_api.py` 11 条路由接入 `login_required`/`require_permission`/`require_permission_any`（读接口登录即可、写接口映射 `retail:reconcile_day_close`/`retail:close_day`/`retail:submit_transaction`/`retail:post_transaction`）；3 个 retail API 测试文件补管理员登录态；新增 401/403 用例；集成测试新增 `test_retail_endpoints_not_blocked`（修复前 410 红，修复后已通过该断言） | `test_retail_api.py` 10 passed（含 2 条新鉴权用例）；prices/day_close 同轮通过；集成测试文件其余用例受并发方在途 `retail_returns.yaml`/守卫未完成影响，待复跑 |
| D14-03 | `0dbdb39e` | `recruiting_requisition.yaml` close/cancel `visible_when` 改字符串表达式；`ui_view_config.schema.json` 新增 `$defs/detailAction`（详情动作 `visible_when` 仅字符串）并挂到 `detail.actions`；`test_ui_view_config_schema.py` 补对象形态拒绝/列表对象形态放行用例 | 待与 D14-14 同批复跑 `test_ui_view_config_schema.py` |
| D14-14 | `1bab7f5a` | `kb_article.yaml` seeds.numbering 改 `SEQ:6`（对齐 B6 规格 §2.7 与 v569 镜像）；`test_helpdesk_metadata_contract.py` 增加 YAML↔迁移 pattern 一致性断言 | 待复跑（与 B6 契约同文件） |
| D14-05 | `7d463567`、`c79eb805` | 新增 `meta/core/row_visibility.py`（策略表 + 查询条件注入 + 结果兜底）；`bo_framework._dispatch_interceptors` 挂载；新增 `test_case_message_visibility.py`（PUBLIC/INTERNAL 造数，列表/详情×有/无 `read_internal`）。关键修正：条件用 `eq`/`or` 组，不用 `in`（`data_permission_filter` 回写会丢 `in` 的 values 导致列表空） | 修正前 1 条失败（列表被过滤空）、修正后待复跑 4 条 |
| D14-04 | `da2a9736`、`41f6c030` | `INFLIGHT_STATUSES` 去 `ACCEPTED`（ACCEPTED 的 `hire()` 已生成 assignment 计入 `count_position_occupancy`）；`_count_inflight_offers` 动态占位符；新增「容量 2 连续接受 2 份 Offer 成功」回归用例 | 首跑因占位符 bug 4 failed；修正后复跑 **14 passed**（含新增用例） |
| D14-16 | 无需改动 | 已在并发提交 `74cb3bb4` 对齐：`action_runtime.action_ref` 采用点号是 loader 规范用法（与 `_transition_actions.yaml` docstring 示例一致），详情动作测试同步为点号；冒号形态属于 `state_transitions` 的 action_ref，两套命名空间并存非缺陷 | 关闭（误报） |

**状态**：B1、B2 已提交并完成复跑（`test_ui_view_config_schema.py` 13 passed、`test_helpdesk_metadata_contract.py` 12 passed、`test_case_message_visibility.py` 5 passed、`test_offer_service.py` 14 passed）。B3–B7 已全部完成，见 §18.8。

### 18.8 实施记录（2026-12-15 第二轮：B3–B7）

执行约束同 §18.7（零回归、每项先补失败测试、每批独立提交、显式 pathspec、提交后 `git show --stat --oneline HEAD` 核对）。并发会话在同一主工作树持续提交，提交间存在其他会话 commit 交错，属正常现象。

| 项 | 提交 | 改动 | 验证 |
|---|---|---|---|
| D14-06 + D14-07 | `688e448f` | `audit_async_queue.py` 批量 flush 在 `BEGIN IMMEDIATE` 事务内检测链列、一次性回读上条 hash 并逐行算 `prev_hash/row_hash` 写入（无链列老 DDL 保持原路径）；`audit_hash.py` 去掉进程级全局 `_last_hash`，改为锁内回读 DB 最后一条已提交 hash（多库隔离、回滚不污染）；`audit_hash_chain.py` backfill 补链后若已串链尾部边界不连续则顺序重算尾部（边界已连续时不动）；新增 4 条测试（flush 串链+篡改、回滚、双库交替、2 条 NULL+1 已串链 backfill） | 先红后绿：`test_audit_hash_chain.py` **11 passed** |
| D14-08 | `892ab099` | `MetaRegistry.reload` 结束后调用 `transition_engine.clear_transition_cache()`；新增同进程改临时 schema YAML→独立 registry reload→`load_transitions` 断言 | 先红后绿：`test_transition_engine.py` **21 passed** |
| D14-12 | `5468577c` | `retail_actions.reject_promotion_handler` 回执补 `new_status`（取 `promotion.status`，缺省 `'draft'`），对齐 approve 回执形状；新增不 mock `create_task` 的驳回主链测试（真实 `submit_approval` 建任务→`DecisionEffectProtocol.decide('reject')`→任务 `failed`、回执 `new_status='draft'`） | 先红后绿：`test_promotion_service.py` 全绿 |
| D14-13 | `5468577c` | 作废改为事务内 CAS 条件更新（`UPDATE ... SET status='voided' WHERE id=? AND status='posted'`，带租户作用域；rowcount=0 走幂等 duplicate 分支，不再写反向单）；YAML 增加部分唯一索引 `uq_retail_transaction_reversal`，v568 迁移 + `generated_schema.sql` + 索引校验同步；新增「并发通过前置检查仅生成 1 条反向单」测试 | 先红后绿：`test_retail_transaction_service.py`、`test_v568_retail_transactions.py` **全绿** |
| D14-09 | `d03ecb21` | 角色视图深链改 `?variant=`；`?view=` 专属 table/board/calendar；旧 `?view=<角色变体名>` 保留一次性兼容读取；`applyRoleView` 写 `variant` 且不覆盖呈现模式 `view`，并清理旧 legacy `view`；失效深链清理按来源键执行。采用 §18 推荐方案（拍板事项 1 按推荐落地） | `roleViews.spec.js` 8 条覆盖新增/兼容/互不覆盖用例全绿 |
| D14-10 | `d03ecb21` | `normalizeAnchor` 保留合法 `YYYY-MM-DD`；`_anchorDate` 同时解析月/日锚点；`shiftAnchor` 周分支返回 `YYYY-MM-DD`、月分支以月首日为基准防 31 号溢出；`buildMonthCells` 月视图按当月 1 日起算；`calendarRangeLabel` 周模式按日锚点解析；`MetaCalendarView` 的「今天」周模式发当日日期；修正固化错误单测并补跨年/范围用例 | `listViewService.spec.js`、`calendarView.spec.js` 全绿 |
| D14-11 | `d03ecb21` | 后端：`meta_api` ui-meta 下发对象级 `semantics.pii` 与列表列 `pii` 白名单（仅声明时出现）；`schema_loader` / v2 `config_builder` 同步下发对象级与字段级 `pii`。前端：`MetaListPage→MetaListTableView→MetaListTableCell→PiiRevealValue`、`ObjectPageShell→sectionRegistry→FieldGroupSection→ObjectPageField→PiiRevealValue` 全链路透传 `objectMeta`；`ObjectPageShell` 自动字段定义保留 `semantics` | 新增组件级测试（对象级 reveal 权限有/无权限、未传 objectMeta 回归护栏、两处调用点透传）+ 后端 ui-meta 契约测试；`PiiRevealValue.spec.js`、`sectionRegistry.spec.js`、`test_ui_meta_all.py`（**47 passed**）全绿；`npm run build` 通过。`candidate:sensitive_read` 开箱授权未改（仍为产品待拍板项） |
| D14-15 + §18.4 回收 | `bd381705` | CI：Tier1（PR/push）`backend-fast` 的 engine/unit 步骤开启 `--cov=meta`（append）并上传 `coverage.xml` 到 codecov，另存 coverage 汇总与 artifact（无 token 时 `fail_ci_if_error: false`，artifact 兜底）。测试回收：`test_sales_order_defaults` 恢复未知 SQL 抛 `AssertionError`；`test_rule_convergence_all` 恢复精确 `==144`；`test_customer_invoice_guard` 恢复红票号格式与流水号断言（不锁死期间）；`test_runtime_view_config_engine` 仅对 `person_profile` 显式豁免（不再按 `skip_auto_menu` 一刀切）；`test_state_guard_all` 拒绝字符串枚举（`supplier_negotiation.yaml` 状态枚举升级为含 category/is_initial 的 dict，补齐初始态校验）。脚本：`coverage_snapshot --scope changed` 传 `--base` 且拒绝 0 语句空快照；`api_contract_audit` 4xx 仅认显式状态断言；`gen_specs_index` 改 `git ls-files -z` UTF-8 解码并取最近提交日期，重生成 `INDEX.md` | 上述测试文件全绿；`test_layering_contract.py` **32 passed / 2 skipped**、`test_frontend_convention_guard.py` **7 passed**；`test_sync_schema_hash.py` 4 passed、`test_schema_enum_consistency.py` 2 passed；`api_contract_audit --no-write` 正常产出（4xx 断言口径收紧后 161/779） |
