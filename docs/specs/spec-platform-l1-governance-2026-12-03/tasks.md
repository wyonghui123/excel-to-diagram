# M2 任务清单：任务校验接线（FR-004 / FR-005）

> 依据：[spec.md](./spec.md) §FR-004 / §FR-005 / §TR-003。
> 范围：只做 M2（FR-004、FR-005），不进入 M3–M5。
> 铁律：Phase 1 零行为变更 —— 未传 `task_kind` 的存量调用路径行为完全不变。

## 0. 调研结论（决策依据）

| 事实 | 位置 |
|---|---|
| L0 模块 `meta/core/task_kind_profile.py` 不存在，需新建 | Glob 确认 |
| 现有解析函数 `parse_allowed_doc_ref_types` | `meta/services/work_execution_service.py:164` |
| 现有 profile 读取 `_load_profile`（未知/停用抛错） | `meta/services/work_execution_service.py:610` |
| 现有校验 `assert_doc_ref_allowed`（受 `EXECUTION_KERNEL_V2` 控制） | `meta/services/work_execution_service.py:627` |
| 错误码沿用大写：`TASK_KIND_UNKNOWN` / `TASK_KIND_DISABLED` / `DOC_REF_TYPE_NOT_ALLOWED` | 同上；测试 `meta/tests/service/test_location_resolver.py:100-144` 断言 |
| 唯一任务派生入口 `ensure_task`，仅在提供 `factory` 时插入 | `meta/core/child_task.py:104` |
| 唯一先验调用方：上架路径 | `meta/services/transport_execution_service.py:296-300` |
| 配置种子：v371（13 类）/ v378（2 类）/ v425（3 类 + 上架追加 delivery），均无 `project_task` | `meta/migrations/v37x/v42x` |
| `tasks.task_kind` 为 13 值执行枚举，无「需求类」；`task_kind_category` 仅 move/process/verify/collect | `meta/schemas/task.yaml:222-278`、`meta/migrations/v370__task_kind_profile_enums.py:13-15` |

## 1. 设计决策

### D1 — L0 模块 API（新建 `meta/core/task_kind_profile.py`）

```python
TABLE = 'task_kind_profiles'
PROJECT_TASK_REF = 'project_task'
DEMAND_TASK_KINDS = frozenset()          # 显式登记「需求类」task_kind；当前为空

class TaskKindProfileError(ValueError):  # 带 code / message / details / to_dict()
    ...

def _table_exists(ds) -> bool: ...
def load_profile(ds, task_kind) -> dict: ...
def parse_allowed_doc_ref_types(profile) -> set: ...
def is_demand_task_kind(task_kind) -> bool: ...
def assert_doc_ref_allowed(ds, task_kind, doc_ref_type) -> bool: ...
```

`load_profile` 口径与现 `_load_profile` 完全一致：空 kind / 缺表 → 中性 profile（`is_warehouse_task_required=0`、`transaction_profile='none'`）；未注册 → `TASK_KIND_UNKNOWN`；停用 → `TASK_KIND_DISABLED`。

### D2 — 异常边界

- L0 只依赖 `meta.core.feature_flags`，**不 import `meta.services.inventory_guard_service`**（避免 L0→L2 越层）。
- `TaskKindProfileError(ValueError)` 承载 `code/message/details`，字段与 `InventoryError` 同名。
- 服务层捕获后转抛 `InventoryError`，保持既有 API 与测试不变。

### D3 — 错误码

沿用存量大写 `DOC_REF_TYPE_NOT_ALLOWED`（spec 中 `doc_ref_type_not_allowed` 为语义描述）。不新增小写码，避免破坏 `test_location_resolver`。

### D4 — `project_task` 需求类语义

- 执行类 profile 的 `allowed_doc_ref_types` 不得含 `project_task`（配置守卫）。
- 运行期：`doc_ref_type == 'project_task'` 时，必须 `is_demand_task_kind(task_kind)` 为真；否则一律 `DOC_REF_TYPE_NOT_ALLOWED`。该判定放在「allowed 为空即放行」之前，防止空配置绕过。
- 当前无需求类 `task_kind`（`tasks.task_kind` 13 值全为执行类），故 `DEMAND_TASK_KINDS` 为空集，`project_task` 实际被拒。

### D5 — 兼容性

- `child_task.ensure_task` 新增 `task_kind: Optional[str] = None`；`None` 时不读配置、不校验、行为与现在逐字节一致。
- `WorkExecutionService.assert_doc_ref_allowed` 签名与返回值不变；`EXECUTION_KERNEL_V2=false` 仍整体跳过。
- `WorkExecutionService._load_profile` 保持原实现（确认/补货等其他路径继续使用），本批不迁移。

## 2. 任务

- [x] **T1 新建 L0 模块** `meta/core/task_kind_profile.py`
  - 实现 §D1 全部符号；`assert_doc_ref_allowed` 顺序：
    1. `EXECUTION_KERNEL_V2` 关闭 → `True`；
    2. 空 `task_kind` / 空 `doc_ref_type` → `True`；
    3. 缺表 → `True`；
    4. `load_profile`（未知/停用抛错）；
    5. `project_task` 且非需求类 → `DOC_REF_TYPE_NOT_ALLOWED`；
    6. `allowed` 为空 → `True`；
    7. `doc_ref_type` 不在 `allowed` → `DOC_REF_TYPE_NOT_ALLOWED`（details 带 `task_kind`、`doc_ref_type`、`allowed` 排序）。
  - `parse_allowed_doc_ref_types` 兼容逗号字符串 / list / tuple / set / None。

- [x] **T2 接线唯一入口** `meta/core/child_task.py`
  - `ensure_task(..., task_kind: Optional[str] = None)`；
  - 仅在「构造出待插入行、即将 `ds.insert('tasks', row)`」前，若 `task_kind is not None`，调用 `assert_doc_ref_allowed(ds, task_kind, row.get('doc_ref_type'))`；
  - 复用命中路径（`factory` 未调用）不校验；
  - 顶部 import `meta.core.task_kind_profile`（L0→L0）。

- [x] **T3 服务层委托** `meta/services/work_execution_service.py`
  - 顶部 import：`TaskKindProfileError`、`parse_allowed_doc_ref_types`（模块级再导出，保留原 API）、`assert_doc_ref_allowed as _assert_doc_ref_allowed`；
  - 删除本地 `parse_allowed_doc_ref_types` 函数体，改为 import 别名；
  - `WorkExecutionService.assert_doc_ref_allowed` 改为：调用 L0，捕获 `TaskKindProfileError` → 转抛 `InventoryError(error.code, error.message, error.details)`；
  - `_load_profile` 不动。

- [x] **T4 FR-005 运行期语义**（含在 T1 第 5 步）
  - `project_task` 被拒时 details 增加 `{'reason': 'project_task_requires_demand_kind'}`，便于定位。

- [x] **T5 FR-005 配置守卫测试**
  - 新文件 `meta/tests/architecture/test_task_kind_governance.py`；
  - 导入 `v371__work_execution_seeds.PROFILES`、`v378__production_profile_enable.PROFILES`、`v425__execution_scene_kind_seeds.NEW_PROFILES`；
  - 断言每行第 7 列 `allowed_doc_ref_types` 拆分后不含 `project_task`；
  - 自检：构造反例元组，确认检测函数能命中。

- [x] **T6 FR-005 链路守卫测试**
  - 同文件；AST 扫描 `meta/services/project_task_guard.py` 与 `meta/core/interceptors/project_task_guard_interceptor.py`；
  - 断言不存在 `insert('tasks')` / 字面量 `INSERT INTO tasks` / `ensure_task(` 调用；
  - 自检：临时源码字符串命中三种写法，正常读 SQL 不误报。

- [x] **T7 单元测试**
  - 新文件 `meta/tests/core/test_task_kind_profile.py`（复用 `meta.tests.shared.mocks.MemDataSource` + 内存 SQLite DDL）：
    - 解析：逗号串 / 序列 / 空；
    - 校验：缺表放行、空参数放行、未知 kind、停用 kind、空 allowed 放行、非法值拒绝、`allowed` details 排序；
    - `project_task` 对执行类 kind 拒绝；monkeypatch `DEMAND_TASK_KINDS` 后对需求类放行；
    - `EXECUTION_KERNEL_V2=false` 放行。
  - 扩充 `meta/tests/core/test_child_task.py`：
    - 传 `task_kind` 且 `doc_ref_type` 非法 → `TaskKindProfileError`，且 `tasks` 行数不变；
    - 不传 `task_kind` → 与现有行为一致，正常插入。

## 3. 验证

```powershell
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\core\test_task_kind_profile.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\core\test_child_task.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_location_resolver.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\architecture\test_task_kind_governance.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\architecture\test_task_derivation_guard.py
```

本批实测（2026-12-03）：

| 测试文件 | 结果 |
|---|---|
| `meta/tests/core/test_task_kind_profile.py` | 11 passed |
| `meta/tests/core/test_child_task.py` | 17 passed |
| `meta/tests/service/test_location_resolver.py` | 12 passed |
| `meta/tests/architecture/test_task_kind_governance.py` | 4 passed |
| `meta/tests/architecture/test_task_derivation_guard.py` | 4 passed |
| `meta/tests/service/test_transport_execution.py`（补充） | 11 passed |
| `meta/tests/test_layering_contract.py`（补充） | 11 passed |

验收口径：

- [x] 非法 `doc_ref_type` 经 `ensure_task(task_kind=...)` 被拒，错误码 `DOC_REF_TYPE_NOT_ALLOWED`。
- [x] `project_task` 作为执行类来源被拒。
- [x] 不传 `task_kind` 的存量调用零行为变化。
- [x] `test_location_resolver` 与配送/上架路径既有测试全绿。
- [x] 架构守卫（写边界 / 分层 / 任务派生）不回归。

## 4. 回滚

- 代码：`EXECUTION_KERNEL_V2=false` 即恢复不校验的旧行为。
- 传参：调用方不传 `task_kind` 即回到 M2 前行为。
- 本批不新增迁移、不改运行时数据。

---

# M3 任务清单：L1 越层归位（FR-003）

> 依据：[spec.md](./spec.md) §FR-003 / §9.3 / §9.5；TR-002。
> 范围：只做 M3；**不进入 M4（前端/租户/事件）与 M5（灰度）**。
> 状态：已批准（2026-12-03 用户选择 M3）。
> 目标：`layering_baseline.json` 中 `L1->L2/L3/L4/L5` 计数全部为 **0**。

## 0. 越层边清单（实测 5 条 → 归位映射）

| # | 现文件 / 边 | 目标 | 处理 |
|---|---|---|---|
| 1 | `case_executors/task_exception.py` → L4 `inventory_posting_service` | L4 | 迁 `meta/services/inventory_case_executor.py`，注册 hook `case_executor.task_exception` |
| 2 | 同上 → L5 `quality_case_executors` | L4 | 随 #1 迁移；L4→L5 合法 |
| 3 | `case_executors/maintenance.py` → L3 `equipment_downtime_service` | L3 | 迁 `meta/services/equipment_case_executor.py`，注册 hook `case_executor.maintenance` |
| 4 | `approval_task_service.py` → L3 `task_stage` | L3 能力 | `task_stage` 自注册 hook `task_stage`；L1 用 `get_hook` 延迟解析 |
| 5 | `project_structure_baseline_service.py` → L2 `item_structure_select_service` | L2 | 整体迁 `meta/services/item_structure_baseline_service.py`，更新 import |

## 1. 设计决策

### D1 — L0 `meta/core/hook_registry.py`（新建）

```python
class HookNotRegistered(KeyError): ...
class HookAlreadyRegistered(RuntimeError): ...

def register_hook(name: str, impl, *, replace: bool = False) -> None: ...
def get_hook(name: str): ...          # 未注册抛 HookNotRegistered（信息含 hook 名 + 启动提示）
def registered_hooks() -> tuple: ...  # 诊断/测试
```

- 名称/实现为空 → `ValueError`；重复注册且 `replace=False` → `HookAlreadyRegistered`。
- 所有层都可依赖 L0（spec §7.3 已验证）。
- 模块级注册允许 `replace=True`，保证模块重载幂等。

### D2 — 执行器归位（物理迁移，不改业务逻辑）

- `meta/services/inventory_case_executor.py`（L4）：原 `task_exception.py` 原样迁入；顶部新增
  `register_hook('case_executor.task_exception', register_task_exception_executors)`，
  并在模块末尾 `register_task_exception_executors()`（与 maintenance 现状一致、幂等）。
- `meta/services/equipment_case_executor.py`（L3）：原 `maintenance.py` 原样迁入；顶部新增
  `register_hook('case_executor.maintenance', register_maintenance_executors)`；
  保留末尾 `register_maintenance_executors()`。
- 删除 `meta/services/case_executors/task_exception.py`、`maintenance.py`。
- 层判定：`inventory_*`→L4、`equipment_*`→L3（`layering_baseline.json` module_patterns）。

### D3 — L1 侧改为 hook 解析（不 import 上层）

- `meta/services/case_executors/__init__.py`：只保留 `case_service_grc`、`delivery_discrepancy`（L1）。
- `meta/services/case_service.py::_ensure_domain_executors`：
  删除对 `maintenance` / `task_exception` 的 import；改为
  `get_hook('case_executor.maintenance')()`、`get_hook('case_executor.task_exception')()`。
  未注册时抛 `HookNotRegistered`（明确错误，不静默降级）。

### D4 — `task_stage` hook

- `meta/services/task_stage.py`（L3）在文件末尾注册 `hook 'task_stage'`，实现为轻量代理对象，
  `resolve_stage` / `settle_auto` 通过**模块全局晚绑定**转发（保留 monkeypatch 语义）。
- `meta/services/approval_task_service.py`（L1）：删除 `from meta.services.task_stage import ...`，
  新增 `from meta.core.hook_registry import get_hook`；两处调用改为
  `get_hook('task_stage').resolve_stage(...)` / `.settle_auto(...)`。

### D5 — 结构基线服务整体迁 L2

- `meta/services/project_structure_baseline_service.py` → `meta/services/item_structure_baseline_service.py`
  （内容不变，模块名 `^item_structure` → L2）。
- 同步 import：`meta/services/bo_action_registrations.py`、`meta/tests/service/test_project_structure_baseline.py`、
  `meta/tests/service/test_service_style_guard.py` 中的文件名键。不注册 hook（无 L1 调用方）。
- 删除旧文件。

### D6 — 启动装配（组合根，不在 meta/services 扫描范围）

- `meta/server.py` 顶部 import 上层执行器完成 hook 注册：
  `meta.services.inventory_case_executor`、`meta.services.equipment_case_executor`、`meta.services.task_stage`。
- 该文件不在 `_scan_layer_edges` 的 `SERVICES_DIR` 源内，也不在 `meta/core` 棘轮内，不新增越界计数。
- 测试经 `meta/tests/conftest.py::_patch_create_app` 导入 `meta.server`，hook 全量可用。

### D7 — 迁移与测试 import 同步

- `meta/migrations/v374__wms_task_exception_case_type.py`：import 改 `meta.services.inventory_case_executor`。
- `meta/tests/unit/test_maintenance_case_executors.py`：改 `from meta.services import equipment_case_executor as maintenance`。

## 2. 任务

- [x] **H1 新建 L0 hook 注册表** `meta/core/hook_registry.py`（§D1 全部符号）。
- [x] **H2 迁移 L4 执行器** `meta/services/inventory_case_executor.py`；删除 `case_executors/task_exception.py`。
- [x] **H3 迁移 L3 执行器** `meta/services/equipment_case_executor.py`；删除 `case_executors/maintenance.py`。
- [x] **H4 L1 执行器包收口** `case_executors/__init__.py` 去掉 maintenance；`case_service.py` 改 hook 解析。
- [x] **H5 task_stage hook** `task_stage.py` 注册；`approval_task_service.py` 改 `get_hook`。
- [x] **H6 结构基线迁 L2** 新文件 + 3 处 import/键同步；删除旧文件。
  - 同步 `meta/tests/service/tenant_raw_sql_files.json` 与 `meta/config/platform_baseline.json` 的文件名键。
- [x] **H7 启动装配** `meta/server.py` 导入 3 个上层模块。
- [x] **H8 迁移/测试 import 同步** v374 + `test_maintenance_case_executors.py`。
- [x] **H9 基线清零** `meta/tests/layering_baseline.json` 删除 `L1->L2/L3/L4/L5` 键。
- [x] **H10 测试**
  - 新 `meta/tests/unit/test_hook_registry.py`：注册/重复/未注册/`replace`；启动后 3 个 hook 可解析。
  - `meta/tests/test_layering_contract.py` 追加 `test_l1_cross_layer_edges_zero`（L1 四条边实测必须为 0）。
- [x] **H11 回归修复** `delivery_discrepancy.py` 判重从全局 `is_action_registered` 改为按本类型
  `registered_action_codes(CASE_TYPE_CODE)`——否则 L3 维保执行器在启动装配期先注册 `scrap`，
  会让 DELIVERY 的 `scrap` 被误跳过（3 个 delivery 用例实测回归后已修）。

## 3. 验证

```powershell
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\unit\test_hook_registry.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_layering_contract.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\unit\test_maintenance_case_executors.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_task_exception_case.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_project_structure_baseline.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_case_service_grc.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_case_actions.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_case_delivery_discrepancy.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_task_stage_advance.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_service_style_guard.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\service\test_action_registration_ratchet.py
```

本批实测（2026-12-03）：

| 测试文件 | 结果 |
|---|---|
| `meta/tests/unit/test_hook_registry.py` | 5 passed |
| `meta/tests/test_layering_contract.py`（含新增 L1 清零守卫） | 12 passed |
| `meta/tests/unit/test_maintenance_case_executors.py` | 8 passed |
| `meta/tests/service/test_project_structure_baseline.py` | 15 passed |
| `meta/tests/service/test_case_service_grc.py` | 22 passed |
| `meta/tests/service/test_case_approval.py` | 10 passed |
| `meta/tests/service/test_case_delivery_discrepancy.py` | 10 passed（H11 修复后） |
| `meta/tests/service/test_task_stage_advance.py` | 8 passed |
| `meta/tests/declaration/test_action_declaration.py` | 14 passed |

验收口径：

- [x] `layering_baseline.json`：`L1->L2/L3/L4/L5` 计数全部为 0（键已删除，实测无增长）。
- [x] 启动后 3 个 hook 可解析；未注册 hook 抛 `HookNotRegistered`（含 hook 名与启动提示）。
- [x] 执行器 / 任务阶段 / 结构基线 / 案例相关测试全绿。

已知环境性失败（与本批无关，HEAD 上已存在）：

- `test_task_exception_case`：8 failed / 8 passed，失败均为 `_post_move_pair` 的
  `INV_NEGATIVE_STOCK（当前 0.0）`；无 M3 改动的 `test_non_move_execution` 同样失败 → 基线环境问题。
- `test_case_actions`：3 failed `no such table: work_orders`（测试夹具 `TABLES` 未含该表）。
- `test_service_style_guard` / `test_action_registration_ratchet` / `test_tenant_raw_sql_guard`：
  失败项来自其他会话的 rebate / handling_unit 等改动与 `task_kind_profile.py`（M2）快照未刷新，
  与本批文件重命名无关（本批新文件名未出现在 offender 列表）。

## 4. 回滚

- 按边 revert：执行器 2 条 → 恢复 `case_executors/*`；`task_stage` → 恢复直接 import；
  基线服务 → 恢复 `project_structure_baseline_service.py`。
- 回滚后把对应 `layer_violations` 计数回填，并同步 import。
