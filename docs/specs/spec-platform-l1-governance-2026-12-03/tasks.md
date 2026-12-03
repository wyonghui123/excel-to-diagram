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
