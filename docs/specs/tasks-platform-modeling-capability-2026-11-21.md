# 平台建模能力 — 实现方案与任务分解

> 版本：v1.0（2026-11-21）
> 上游：`spec-platform-modeling-capability-2026-11-21.md`（C1–C10）、`research-platform-modeling-head-products-2026-11-21.md`（S1–S3）
> 说明：本文只写「怎么落地」——文件落点、接口、数据形状、验收与回滚；需求与外部依据见上游两份文档。
> 执行约定：每个任务（TP）一个 commit；先跑新增测试，再跑受影响回归；不重启共享服务（3006/3010）。

---

## 0. 任务总览

复杂度：S（≤1 天等效改动）/ M（2–3 个文件 + 新测试）/ L（跨层，需要对照迁移）。

| ID | 任务 | 能力 | 批次 | 依赖 | 复杂度 |
|---|---|---|---|---|---|
| TP-01 | 声明键白名单 + 未知键校验 | C0/C1 | P0 | — | M |
| TP-02 | 引用完整性校验（S1） | C1 | P0 | TP-01 | M |
| TP-03 | 声明键 → 消费者登记表 | C1 | P0 | TP-01 | S |
| TP-04 | states 形态与跨块一致性 | C6 | P0 | TP-01 | S |
| TP-05 | 存量扫描与基线 | C1 | P0 | TP-01/02 | M |
| TP-06 | 两个寄售 BO 的 `seeds` 落地 | C8 | P0 | TP-01 | M |
| TP-07 | 双闸门测试与 test.py 接入 | C1 | P0 | TP-01..06 | S |
| TP-08 | doc_flow 池声明化（C2） | C2 | P1 | TP-01/02 | L |
| TP-09 | posting 正向原语 + 注册表 | C4 | P1 | TP-01/02 | M |
| TP-10 | DocumentLifecycleService 管线 | C3 | P1 | TP-09 | L |
| TP-11 | 守卫注册表泛化 + R2/R8 声明化 | C5 | P1 | TP-02 | L |
| TP-12 | UI detail 后端派生 | C9 | P1 | TP-01/02 | M |
| TP-13 | 寄售单据迁移到管线（验证复用） | C3 | P1 | TP-10/11 | L |
| TP-14 | document profile 全字段消费 | C7 | P2 | TP-03 | M |
| TP-15 | 报表/账龄复用 | C10 | P2 | — | M |
| TP-16 | 单一发布单元骨架（S3） | C8 | P2 | TP-06 | M |
| TP-17 | 菜单种子 | C8 | P2 | TP-06 | S |

### 依赖图

```
P0:  TP-01 ─┬─ TP-02 ─┬─ TP-05 ─┐
            ├─ TP-03  │          ├─ TP-07
            └─ TP-04  └─ TP-06 ─┘

P1:  TP-02 ── TP-08
     TP-02 ── TP-11 ─┐
     TP-09 ── TP-10 ─┴─ TP-13
     TP-02 ── TP-12

P2:  TP-03 ── TP-14
     TP-06 ── TP-16 / TP-17
     (TP-15 独立)
```

### 里程碑门禁

| 门禁 | 条件 |
|---|---|
| **G0（P0 完成）** | 4 类静默失效 + 悬空引用全部报 `ERROR`；`seeds` 检查 0 ERROR；新增测试全绿；基线外新增问题 = 0 |
| **G1（P1 完成）** | 新增 1 个池 / 1 个原语 / 1 个详情页均为 0 行 Python 或 0 行前端；R2/R8 纯声明；一个寄售单据跑在管线上，行为等价 |
| **G2（P2 完成）** | profile 12 字段全消费；余额 0 聚合 SQL；声明包骨架可 dry-run |

---

## 1. P0：先把「写错没人管」堵住

### TP-01 声明键白名单 + 未知键校验

**对应**：C0/C1；事故背景见 spec §2.3（`posting_states` 复数、`allow_reserve`、`document.numbering.fallback`）。

**新增文件**：`meta/core/declaration_schema.py`

```python
@dataclass(frozen=True)
class DeclarationIssue:
    level: str          # ERROR / WARN
    path: str           # 'document.posting_states'
    message: str
    suggestion: str     # difflib.get_close_matches 的第一个候选
    source: str         # 'customer_consignment_consumption.yaml'
    line: int = 0

# kind → 允许的键集合（与解析器同文件维护，避免第三处写点）
KNOWN_KEYS: dict[str, frozenset[str]] = {
    'bo': {...},             # 从 yaml_loader.py:3759-3830 的 MetaObject 构造清单生成
    'document': {...},       # 对应 parse_document_profile (yaml_loader.py:3506-3576)
    'state_item': {'code', 'label', 'category', 'seq', 'guards'},
    'seeds': {'bo', 'types', 'numbering', 'permissions', 'control_parameters', 'doc_flow', 'menus'},
    'seeds.type_item': {...},
    'posting': {'faces', 'primitives', 'reversal_primitives'},
    'doc_flow': {'pools', 'rules'},
    'ui_view_config': {...},
}

def validate_keys(kind: str, payload: Mapping, *, source: str,
                  enforce: bool = True) -> list[DeclarationIssue]: ...
```

**修改点**
- `meta/core/yaml_loader.py:3715`（`parse_meta_object` 入口）：解析前先 `validate_keys('bo', data, ...)`；`document` / `states` 各项 / `seeds` 同理在各自解析函数入口调用。
- 错误汇总：沿用 S1 现有的 `raise ValueError` 风格（首错即抛）**不适用**——需要一次看到全部问题，因此新增 `collect_issues()` 并在 `load_yaml_directory`（`:4303-4368`）末尾汇总，`enforce` 时抛 `DeclarationError(issues)`。
- 模式开关：复用 spec 18 的 `METADATA_CONTRACT=enforce|warn`（默认 `warn` 用于存量，新对象目录强制 `enforce`；实现上以 TP-05 的基线文件判断是否为存量）。

**验收**
- 新增 `meta/tests/test_declaration_gate.py`：未知键 / 近似键（`posting_states` vs `posting_state` 给出建议）/ `states` 残留 `id` 键 / `seeds` 未知键 → 各 1 条 `ERROR` 断言。
- 现有测试全绿（`test_metadata_contract.py`、`test_lifecycle_schema_contracts.py`）。

**回滚**：`METADATA_CONTRACT=warn` 即回到告警模式，不阻断加载。

---

### TP-02 引用完整性校验（S1）

**对应**：C1 增补项；依据 Odoo `ParseError`、Power Platform 依赖校验。

**新增文件**：`meta/core/declaration_refs.py`

```python
def validate_references(obj, snapshot: RegistrySnapshot) -> list[DeclarationIssue]:
    """snapshot 提供 object/field/pool/guard/primitive 的存在性查询。"""
```

校验矩阵（每条都是 `ERROR`）：

| 声明位置 | 必须存在 |
|---|---|
| `document.line_object` | 对象；且 `line_parent_field` 是该对象字段 |
| `document.state_field / number_field / business_date_field / document_type_field` | 本对象字段 |
| `document.snapshot_fields[*]` | 本对象字段（已有部分校验在 `validate_document_profiles` :3579-3596，合并） |
| `states[*].guards[*]` | `GUARD_REGISTRY`（TP-11 前先校验 `task_state_machine.GUARDS`） |
| `doc_flow.pools[*].pool` | `ALL_POOLS`（TP-08 后从声明汇总） |
| `posting.primitives[*].name` | `POSTING_PRIMITIVES`（TP-09） |
| `ui_view_config.*.actions[*].action` | `<object>.<action>` 已注册 |
| 规则表达式中的 `exists('<object>', ...)` / `edge_consumed('<bo>', ...)` 字面量 | 对象已注册（只校验字面量，不解析动态拼接） |

**修改点**
- `meta/core/yaml_loader.py:4303-4368`（`load_yaml_directory` 汇总阶段）调用；此时 registry 已装齐，可跨对象校验。
- 注意目录缓存：校验结果不得进入 `_dir_declaration_hash` 缓存（只缓存解析结果）。

**验收**
- 新增 `meta/tests/test_declaration_references.py`：悬空 `line_object` / 未知池 / 未知 primitive / 未知 action 各 1 条。
- 现网 269 个 YAML 扫描仅剩基线内问题（TP-05）。

---

### TP-03 声明键 → 消费者登记

**对应**：C1「不存在无人读的键」。

**新增文件**：`meta/core/declaration_consumers.py`

```python
CONSUMERS: dict[str, tuple[str, ...]] = {
    'document.posting_state': ('action_executor._document_posting_entry',
                               'document_invariants.readonly_fields'),
    'document.snapshot_fields': ('document_invariants.readonly_fields',),
    'document.reversal_profile': (),          # 故意为空 → TP-14 之前会报 WARN
    ...
}

def unconsumed_keys() -> dict[str, str]: ...
```

**修改点**：启动期 `WARN`（不阻断），测试断言 `KNOWN_KEYS` 中除白名单外都有消费者。

**验收**
- 新增 `meta/tests/test_declaration_consumers.py`：`document.reversal_profile` 在 TP-14 前为 `WARN`，TP-14 后为 `PASS`。

---

### TP-04 states 形态与跨块一致性

**对应**：C6。

**修改点**
- `meta/core/yaml_loader.py:3849-3870`（states 解析）：补 `seq` 必填、`label` 非空；残留 `id/name/sequence` → `ERROR`（由 TP-01 的 `state_item` 白名单兜底，这里补语义校验）。
- `_validate_derived_state_field`（`:3727` 附近）：补 `document.state_field` 与 `document_profile.state_field` 一致性。
- 现有 S1（`:3443-3478`）保留不动。

**验收**
- `meta/tests/test_lifecycle_schema_contracts.py` 增 3 条：缺 `seq`、`label` 空、状态字段引用不存在。

---

### TP-05 存量扫描与基线

**新增文件**：`scripts/audit_declaration.py`（只读）

```powershell
python scripts/audit_declaration.py --json .runtime/declaration_audit.json
```

输出：`{unknown_keys: [...], dangling_refs: [...], unconsumed_keys: [...], by_file: {...}}`。

**基线**：`meta/schemas/.declaration_baseline.json`（问题指纹列表）。规则：基线内 → `WARN`；基线外新增 → `ERROR`。基线只允许缩小，不允许扩大（审计脚本 `--fail-on-new`）。

**验收**
- 基线文件生成并提交；`--fail-on-new` 在干净工作区退出码 0。

---

### TP-06 两个寄售 BO 的 `seeds` 落地

**对应**：C8。

**修改点**（YAML）：`meta/schemas/customer_consignment_site.yaml`、`customer_consignment_consumption.yaml`、`customer_consignment_consumption_line.yaml` 增加：

```yaml
seeds:
  types:
    - {level: header, code: CC_CONS, name: 客户寄售消耗, default_type: CC_STD}
  numbering: {code: CCC, name: 客户寄售消耗编号}
  permissions: [customer_consignment_consumption:create, ...]
  control_parameters:
    - {code: cc_auto_invoice, name: 消耗确认后自动开票}
```

**生成迁移**
```powershell
python -m meta.core.seed_generator --bo customer_consignment_consumption --dry-run
python -m meta.core.seed_generator --bo customer_consignment_consumption --out meta/migrations/v330__customer_consignment_seed.py
```
（生成前以 `meta/migrations` 实际最大版本为准；截至二次核查为 `v333`，下一号从 `v334` 起。生成后人工审阅，再跑一次确认幂等。）

**注意**：编号已在 `document.numbering` 声明，`seeds.numbering` 只补序列本身，避免双写（由 `declaration_consumers` 登记归属）。

**验收**
- `seed_declaration.check_declaration` 对两个 BO 返回 0 `ERROR`
- 迁移连续执行两次，第二次 0 变更
- 新增 `meta/tests/test_seeds_consignment.py`

---

### TP-07 双闸门测试与 test.py 接入

- 新增测试文件按命名自动被 `test.py` 收集；如需开关，只在 `meta/tests/env_flags.py` 登记（唯一真源，不改测试基础设施）。
- 回归子集：
  ```powershell
  python d:\filework\test.py --single meta/tests/test_declaration_gate.py
  python d:\filework\test.py --single meta/tests/test_declaration_references.py
  python d:\filework\test.py --single meta/tests/test_seeds_consignment.py
  python d:\filework\test.py --single meta/tests/test_lifecycle_schema_contracts.py
  python d:\filework\test.py --single meta/tests/test_metadata_contract.py
  ```

---

## 2. P1：把平台能力接上

### TP-08 doc_flow 池声明化（C2）

**关键约束（务必先读）**：`POOLS_BY_SOURCE_BO` 目前有 3 个消费点，其中 2 处是**模块级 import 值拷贝**，运行期改字典无效：

| 消费点 | 行号 | 处理 |
|---|---|---|
| `doc_flow_schema.validate_pool_registry` | `:111-134` | 改为调用 `get_pools(source_bo)` |
| `rule_declaration_validator`（数量限制） | `:609-672` | 改为 `get_pools()` |
| `rule_atoms.edge_consumed` | `:190-208` | 改为 `get_pools()` |

**方案**
1. 新增 `meta/core/doc_flow_registry.py`：
   ```python
   def build(declarations) -> dict[str, tuple[str, ...]]   # 从 seeds.doc_flow 或 BO doc_flow.pools 汇总
   def get_pools(source_bo: str) -> tuple[str, ...]         # 优先声明，回落默认表
   def all_pools() -> frozenset[str]
   def refresh(declarations) -> None                        # 启动期调用一次
   ```
2. `doc_flow_schema.POOLS_BY_SOURCE_BO` 降级为 `_DEFAULT_POOLS_BY_SOURCE_BO`（仅回落），保留同名导出一个版本周期，`DeprecationWarning`。
3. 12 个 source_bo 的池写入对应 BO YAML；**没有对应 YAML 的**（如 `demand_allocation`）先留在默认表并在基线登记，TP 完成后清零。
4. `validate_pool_registry` 在启动期用汇总结果校验；不一致 → `ERROR`（带差异）。

**验收**
- `meta/tests/test_doc_flow_registry.py`：迁移前快照 vs 迁移后汇总逐项相等。
- 新增 1 个池只改 YAML 的演练（临时文件，不提交）。
- `test_customer_consignment_consumption.py` / `test_consignment_settlement_match.py` 全绿。

---

### TP-09 posting 正向原语（C4）

**新增文件**：`meta/core/posting_primitives.py`

```python
@dataclass(frozen=True)
class PostingContext:
    bo: str; header: dict; lines: list[dict]; params: dict

Primitive = Callable[[PostingContext], list[dict]]   # 返回 entry 列表
REGISTRY: dict[str, Primitive] = {}

def register(name: str): ...
def build_entries(posting_decl: dict, ctx: PostingContext) -> list[dict]:
    """按声明顺序调用原语；未知原语 → PostingPrimitiveError（加载期已 fail-closed）。"""
```

首批原语（覆盖 receipt 的最小集）：`inventory_in`、`ap_accrual`。**只做纯函数生成 entry，不调 `InventoryPostingService.post`**——过账仍由调用方执行，保证替换可回滚。

**接线**：`receipt_service` 中选 1 处手写 entry 组装替换为 `build_entries(...)`，账务结果逐笔对比。

**验收**
- `meta/tests/test_posting_primitives.py`：原语输出与手写结果逐笔相等；未知原语加载期 `ERROR`。

---

### TP-10 DocumentLifecycleService（C3）

**新增文件**：`meta/core/document_lifecycle.py`

```python
@dataclass
class LifecycleHooks:
    validate: Callable | None = None       # (header, lines) -> list[Issue]
    compute: Callable | None = None        # (header, lines) -> None
    posting_params: Callable | None = None # (header, lines) -> dict
    qty_basis: Callable | None = None      # (line) -> float
    post: Callable | None = None           # (header, lines, params) -> dict
    # 第 5 钩子（TP-13 追加）：在管线托管事务内执行领域过账，
    # 提供时替代声明式 doc_effect.posting；未提供且未声明 posting 时该步不做事。

class DocumentLifecycleService:
    def confirm(self, bo: str, header_id: Any, *,
                hooks: LifecycleHooks, actor: str) -> LifecycleResult: ...
```

9 步严格对应 spec §5.1；每步失败即停并返回统一 `LifecycleResult(success, step, error_code)`。步内只调用既有能力（规则引擎、`document_profile_service`、`posting_primitives`、`state_transition`、`doc_flow`），**不新增业务语义**。

**验收**
- `meta/tests/test_document_lifecycle.py`：9 步各 1 用例（含钩子缺省）。
- 不得修改任何现有单据行为（只加新入口，不替换）。

---

### TP-11 守卫注册表泛化（C5）

**新增文件**：`meta/core/guard_registry.py`

```python
GUARDS: dict[str, Callable[[GuardContext], GuardResult]] = {}
def register(name: str): ...
def resolve(names: Sequence[str]) -> list[Callable]   # 未注册 → GuardNotImplemented（加载期已拦截）
```

**改动**
1. `states` 项支持 `guards`（`yaml_loader.py:3849-3870` 解析 + TP-02 校验存在性）。
2. 新增通用拦截器 `meta/core/interceptors/declarative_guard_interceptor.py`：读对象的 `states[*].guards` 与行操作声明，替代 `customer_consignment_guard_interceptor` 的专用逻辑；注册位置照现有双路径（`server.py:748-751`、`app_builder.py:432-435`）。
3. R2/R8 声明化：
   ```yaml
   # 行新增/修改守卫
   guards:
     - {name: parent_state_is_draft, when: "action in ('add_line','update_line')"}
     - {name: consumed_not_exceed_available, params: {source_bo: customer_consignment_consumption_line, pool: billing}}
   ```
   其中 `consumed_not_exceed_available` 内部调用 `rule_atoms.edge_consumed`。

**验收**
- `test_customer_consignment_guard.py`（23 条）全绿，且专用拦截器分支删除后仍绿。
- 声明未实现守卫名 → 加载期 `ERROR`（1 条新测试）。

---

### TP-12 UI detail 后端派生（C9）

**新增文件**：`meta/core/ui_view_derivation.py`

```python
def derive_detail(meta_obj) -> dict:
    """字段类型→控件；引用→value_help；states→状态徽标；actions→按钮(visible_when)。"""
```

**接线**：`meta/core/bo_framework.py:623-625`（`ui_view_config` 输出前）：`detail` 缺省时用派生结果补位；显式 `detail` 优先，不覆盖。

**验收**
- E2E：两个寄售对象详情页 4 项断言（字段、动作可见性、状态徽标、行分区）。
- 删除手动 `detail` 后仍正确渲染。

---

### TP-13 寄售单据迁移到管线（C3 验证）

**目标**：两个寄售消耗单据的 confirm 改走 `DocumentLifecycleService.confirm`，领域 service 只留 5 个钩子（validate / compute / posting_params / qty_basis / post）。

**改动文件**

1. `meta/core/document_lifecycle.py`
   - `LifecycleHooks` 追加 `post(header, lines, params) -> Mapping`；`_post` 优先执行该钩子，返回值写入 `LifecycleResult.posting`，不再要求 `doc_effect.posting`。
   - `confirm` 把 2–9 步包进 `ds.transaction()`（DS 无 transaction 时退化为 nullcontext），失败整体回滚：header 保持 draft、库存无半截扣减。
   - `_validate` / `_compute` / `_post` 捕获领域异常时，优先用异常的 `rule` / `code` 属性作为 `error_code`（缺省仍为原通用码），保证 `CC_STOCK_INSUFFICIENT` / `CC_PRICE_MISSING` 等透传。
2. `meta/services/customer_consignment_service.py`
   - `confirm` 保留「不存在 / 已确认幂等返回」前置判断，其余交管线：
     - validate：状态 draft、行非空、`_assert_site`（R2/R8）
     - compute：`_resolve_price` 逐行取价，回写行 `unit_price/price_source/price_ref_id/amount`，汇总 `total_qty/total_amount` 与 `confirmed_at/confirmed_by/updated_at`
     - posting_params：`org_id/location_id/transaction_date`
     - qty_basis：行 `qty`
     - post：逐行 `CONSIGN_CONSUME` out + owned，事件键 `ccc:{id}:{line_no}`（不变），`InventoryError` 映射 `CC_STOCK_INSUFFICIENT`，`_assert_txn_qty` 后回写行快照并收集 `transaction_ids`
   - 失败时按 `LifecycleResult.error_code` 抛 `CustomerConsignmentError(rule=...)`；`reverse` 不动。
3. `meta/services/consignment_consumption_service.py`（供应商寄售消耗）
   - 同构迁移 `confirm`：validate（状态/行/目标 handler/物料寄售开关）、compute（取价+金额）、posting_params（交易日期）、qty_basis、post（`_handle_owned` / `_handle_scrap` + 行快照 `transaction_out_id/transaction_in_id`）。
4. `meta/tests/inventory_test_doubles.py`
   - `MemDS` 补齐 `find_by_id` / `find` / `update`（镜像 DataSource 契约，`update` 在非事务态提交），供管线 load/transition 使用。
5. 测试
   - `meta/tests/test_customer_consignment_consumption.py`：原 12 条全绿；新增「post 失败 → header 仍 draft、库存不变、行价格快照未写入」。
   - `meta/tests/test_consignment_consumption.py`：全绿。
   - `meta/tests/test_document_lifecycle.py`：新增第 5 钩子 `post` 用例与失败回滚用例。

**度量**：`customer_consignment_service.py` 740 → ≤500；`consignment_consumption_service.py` 645 → ≤450。

**实测（2026-11-21）**：迁移后 `customer_consignment_service.py` 781 行、`consignment_consumption_service.py` 695 行（净 +41 / +50）。确认编排已全部收敛到管线；剩余体量集中在领域取价（`_resolve_price` / `_price_from_*`）、余额聚合与冲销，行数目标由 TP-14/TP-15 继续收敛。

**验收**：原 12 条 consumption 测试 + 23 条守卫测试全绿；账务与库存结果逐笔相等（事件键、行快照、余额不变）。

**验证命令**（唯一入口，禁 pytest）：

```
python d:\filework\test.py --single meta/tests/test_customer_consignment_consumption.py
python d:\filework\test.py --single meta/tests/test_customer_consignment_guard.py
python d:\filework\test.py --single meta/tests/test_document_lifecycle.py
python d:\filework\test.py --single meta/tests/test_consignment_consumption.py
```

---

## 3. P2：补齐与治理

### TP-14 document profile 全字段消费（C7）

- `reversal_profile` → `meta/core/reversal_orchestrator.py`：按 profile 选择冲销策略（现在按服务内分支）。
- `snapshot_fields` → `document_invariants.readonly_fields`（已有部分，补齐 `number_field` 之外的字段）。
- `declaration_consumers` 中把空元组清空为有消费者。
- 验收：12 字段各有 1 条行为测试；`test_document_profile.py` 扩充。

**实测（2026-11-21）**：
- `reversal_orchestrator` 新增 `resolve_profile()`：优先读 `document.reversal_profile`，未声明回落对象名；档位分派改为 `STRATEGIES` 注册表（`red_reverse / red_ink / counter`），`reverse_document` 不再内联 if/elif。
- `receipt` / `shipment` / `transfer_shipment` 三个 YAML 的 `document:` 补 `reversal_profile`；`resolve_profile('receipt')` 运行期可读到 `red_reverse`。
- `document_invariants` 新增 `readonly_fields()`，`derive_default_state_policy` 改为调用它；`number_field + snapshot_fields` 去重保序。
- `declaration_consumers`：`document.reversal_profile` 登记到 `resolve_profile` 并移出 `PLANNED`；同时补 `guard_item`（TP-11 遗留）消费者，`test_declaration_consumers.py` 恢复全绿。
- `MetaDocumentProfile` 实为 11 个字段（spec 写 12 为计数口径差异）；`test_document_profile.py` 24 条全绿，含 reversal_profile / snapshot_fields 行为测试。


### TP-15 报表/账龄复用（C10）

- `customer_consignment_service.balance()` 改调 `InventoryAgingService.detail()`，新增维度参数 `customer_id` / `site_id`（`inventory_aging_service.py:248`），不新增聚合 SQL。
- 验收：`test_customer_consignment_balance.py`（5 条）与新旧结果逐行相等。

**实测（2026-11-21）**：
- `balance()` 已移除自有聚合 SQL，改为复用 `InventoryAgingService.report()`：站点映射表解析 `customer_id / site_id`，按 `org_id` 调平台库龄报表，内存归并 `owned + unrestricted` 余额。
- `detail()` 是**单键 FIFO 钻取**（需 org + 全部余额键），不适合列表级余额；列表级复用 `report()`，单键精确对账仍可另调 `detail()`。
- `test_customer_consignment_balance.py` 5 条全绿，聚合结果与旧 SQL 逐行相等（含 segment/status 过滤与 uom 回填）。


### TP-16 单一发布单元骨架（S3）

- 新增 `meta/core/declaration_package.py`：`build_manifest(bo_list)`（元数据文件 + seeds + 依赖闭包 JSON）；`verify(manifest)` dry-run。
- 本批次**不接管部署**，只产出 manifest 与依赖闭包校验。
- 验收：对两个寄售 BO 生成 manifest，依赖闭包完整；缺依赖 → `ERROR`。

**实测（2026-11-21）**：
- `build_manifest()` 广度优先汇总 `objects / files / seeds / dependencies`，静态闭包锚点为 `document.line_object`；`verify()` 返回 `PackageIssue`，覆盖文件缺失、依赖未入闭包、`seeds` 非映射。
- 两个寄售 BO 的 manifest 自动带入 `customer_consignment_consumption_line`，`missing=[]`，dry-run 0 问题。
- `test_migrations_contracts.py` 新增 3 条，20 条全绿。

### TP-17 菜单种子（C8）

- `seeds.menus` 键（TP-01 白名单已预留）；生成菜单种子写入 `app_registry` / `menu_auto_generator` 路径。
- 三个寄售 BO 去掉 `skip_auto_menu: true` 或显式声明菜单项。
- 验收：菜单种子幂等；E2E 菜单可见。

**实测（2026-11-21）**：
- `SeedDeclaration` 新增 `menus` 并解析 `seeds.menus`；`check_declaration` 校验 `menu_code` 是否已落 `menus` 表（缺表 `WARN`，缺行 `ERROR`）。
- 三个寄售 BO（客户消耗 / 客户站点 / 供应商消耗）补 `seeds.menus` 并移除 `skip_auto_menu: true`，菜单由 `MenuAutoGenerator` 的 `INSERT OR IGNORE` 路径产出。
- 新增 3 条测试：声明可读、缺菜单报 `ERROR`、生成器连续执行两次行数不变；`test_seeds_consignment.py` 6 条全绿（此前整文件被 raw-SQL 守卫静默 skip，已改走真实落库路径）。
- E2E 菜单可见未在本批次跑（需前端环境），留待集成回归。

---

## 4. P3：存量对象适配与平台加固（v1.1 增补）

> 上游：`spec-platform-modeling-capability-2026-11-21.md` §14（C11）。
> 目标：让 TP-01..TP-17 的能力从「寄售可用」扩到「任意 BO 按声明可用」。
> 范围：6 项平台加固（TP-18..TP-22）+ 3 类存量铺开（TP-23..TP-25）。
> 实测基线：257 个 BO；`document` 21、`reversal_profile` 3、`seeds` 4、`skip_auto_menu` 165（9 行对象 / 156 非行对象，其中 128 有 list）。

| ID | 任务 | 能力 | 依赖 | 复杂度 |
|---|---|---|---|---|
| TP-18 | `reversal_profile` 加载期校验 + `resolve_profile` 错误语义 | C7 加固 | — | S |
| TP-19 | `declaration_package` 依赖锚点扩展 | S3 加固 | — | M |
| TP-20 | `seed_generator` 支持 `menus` | C8 加固 | — | M |
| TP-21 | 消费者精确登记（document 子键） | C1 加固 | — | S |
| TP-22 | 菜单资格策略与首批放开 | C8 加固 | — | M |
| TP-23 | `doc_effect` 档位补全 + 首批过账面声明 | C4/C7 | TP-18 | M |
| TP-24 | seeds 迁移首批（3 个高变更 BO） | C8 | TP-20 | L |
| TP-25 | detail 派生首批验证（10 个仅 list BO） | C9 | TP-12 | S |

### TP-18 `reversal_profile` 加载期校验 + 错误语义

**对应**：A1 / A2。

**修改点**
- `meta/core/yaml_loader.py` `parse_document_profile`：`profiles = dict(REVERSAL_PROFILES); profiles.update(data.get('reversal_profiles') or {})`；声明值不在集合内 → `ValueError`，消息带对象 id、声明值、`difflib.get_close_matches` 候选。
- `meta/core/declaration_schema.py` `_BO_KEYS`：加入 `reversal_profiles`（实测当前 `_BO_KEYS` 没有这个键，而 `document` 块已有单数 `reversal_profile`），防止自定义档位被未知键闸门误杀。
- `meta/core/reversal_orchestrator.py` `resolve_profile`：区分「未声明且无同名档位」与「声明值未知」，抛 `ValueError` 并附可用档位；保留「声明优先、对象名回落」。

**现状核实（二检）**
- 平台档位共 5 个：`receipt / shipment / transfer_shipment / customer_invoice / vendor_invoice`。
- YAML 显式声明 `reversal_profile` 的只有 3 个：`receipt / shipment / transfer_shipment`；`customer_invoice / vendor_invoice` 靠对象名回落。
- 全仓 0 个 YAML 写 `reversal_profiles`，所以「自定义档位」路径目前无存量可回归，只需新增用例。

**验收**
- `test_document_profile.py` 新增 3 条：拼错档位加载失败且含建议、自定义档位可通过、`transfer_order` 调用 `resolve_profile` 得可读错误。
- receipt / customer_invoice / vendor_invoice 行为不变（现有测试全绿）。
- `METADATA_CONTRACT=warn` 时降级为 `WARN`，不阻断加载。

### TP-19 `declaration_package` 依赖锚点扩展

**对应**：A3。

**修改点**
- `meta/core/declaration_package.py`：
  - `dependencies_of(data)` 收集四类锚点：`document.line_object`、字段 `object_id` / `value_help.object_id`、`doc_flow.pools[*].source_bo`、规则表达式 `exists('...')` / `edge_consumed('...')`。
  - 目标 YAML 存在 → 入闭包；不存在（共享对象/平台对象）→ 记 `unresolved` 并返回 `WARN`，不阻断。
  - manifest 增加 `unresolved` 与 `anchors` 字段，便于 dry-run 审阅。

**验收**
- `test_migrations_contracts.py` 新增：`transfer_order` / `inventory_count` / `purchase_order` 的 manifest 包含其引用对象；手工注入未知依赖仍 `ERROR`。
- 现有两个寄售 BO 的 manifest 结果不回归。

### TP-20 `seed_generator` 支持 `menus`

**对应**：A4。

**修改点**
- `meta/core/seed_generator.py`：
  - create 路径新增 `MENUS = <decl.menus>` 常量与渲染段（`render_migration` 当前只渲染 TYPES/NUMBERING/PERMISSIONS/CONTROL_PARAMETERS/DOC_FLOW）。
  - 生成迁移执行 `INSERT OR IGNORE INTO menus (menu_code, menu_name, menu_path, ...)`；先 `_table_exists('menus')`，缺表跳过。
  - `menu_code` 与 `MenuAutoGenerator` 保持同一口径（`<bo-id>-list`）。

**现状核实（二检）**
- `UPDATE_WHITELIST` 已含 `menus` / `menu_permissions`，说明 `--update` 路径已认识这两张表；本任务只补 create 路径，不要重写 update 白名单。

**验收**
- 生成 `--dry-run` diff 可见 menus 段；对已声明 menus 的 3 个寄售 BO 重新生成，menus 段与库内一致。
- 连续执行两次迁移，第二次 0 变更。
- `test_migrations_contracts.py` / `test_seeds_consignment.py` 全绿。

### TP-21 消费者精确登记

**对应**：A5。

**修改点**
- `meta/core/declaration_consumers.py` 为 `document.number_field` / `business_date_field` / `state_field` / `document_type_field` 增加显式消费者：
  - `number_field` / `numbering` → `meta.services.document_number_service.resolve_document_numbering`
  - `business_date_field` → 同上（日期基准）
  - `state_field` → `meta.services.document_invariants`
  - `document_type_field` → `meta.services.print_service`
- 保留 `document` 兜底，但测试不再接受「仅解析」作为上述键的消费者。

**验收**
- `test_declaration_consumers.py` 新增断言：上述 4 个键的消费者列表不含 `parse_meta_object`。
- 全量 YAML 加载 0 ERROR。

### TP-22 菜单资格策略与首批放开

**对应**：A6。

**修改点**
- `meta/services/menu_auto_generator.py` 增加 `menu_eligibility(obj)`：
  - 有 `document.line_object` → `False`（行对象）
  - 其余 → `True`（显式 `skip_auto_menu` 在调用方先判，优先级不变）
- 二次核查纠正：`generate_all`（`:375`）已经只在 `ui_view_config.list.columns` 非空时生成菜单，「无 list 不生成」是既有行为，不需要也不应重复实现。
- `generate_all` 先看显式 `skip_auto_menu`，再看 `menu_eligibility`；保持存量 skip 行为不变。
- 首批放开 10 个高频表头 BO：sales_order、purchase_order、transfer_order、inventory_adjustment、inventory_count、requisition、receipt、shipment、customer_invoice、vendor_invoice（逐个核对 73 个手写 menus 迁移，冲突则不放开）。

**验收**
- 新增 `meta/tests/test_menu_eligibility.py`：行对象 / 有 list 的表头 / 无 list 的表头 各 1 条（其中无 list 用例断言沿用既有生成条件）。
- 首批 BO 菜单生成后与手写菜单 `menu_code` 不重复；`MenuAutoGenerator` 连续执行两次行数不变。

### TP-23 `doc_effect` 档位补全 + 首批过账面声明

**对应**：P3-A / P3-B。

**修改点**
- `meta/core/reversal_profiles.py` 补 3 个平台档位（结构照现有条目，`edges` 先空）：
  - `transfer_order` → `counter`
  - `inventory_count` → `red_reverse`
  - `inventory_adjustment` → `red_reverse`
- 三个 YAML 的 `document:` 补 `reversal_profile`。
- 首批 5 个单据补 `posting_state` / `snapshot_fields`（先确认目标状态已存在于 `states`）：receipt、shipment、transfer_shipment、inventory_adjustment、inventory_count；快照至少包含编号、业务日期、往来方、金额。
- 若某个对象当前无 `document:`，先补最小 `document:`（编号/日期/状态/行对象）再加字段。

**验收**
- 8 个 `doc_effect` 对象的 `resolve_profile` 全部可解析（3 个新档位 + 5 个既有）。
- `posting_state` 全部能在 `states` 找到；`snapshot_fields` 全部能在本地字段或 aspects 展开后找到。
- `test_document_profile.py` / `test_lifecycle_schema_contracts.py` 全绿。

### TP-24 seeds 迁移首批（3 个高变更 BO）

**对应**：P3-C。

**范围**：`sales_order`、`purchase_order`、`transfer_order`（优先选手写迁移多、变更频繁的对象）。

**步骤**
1. 每个 BO 声明 `seeds.types / numbering / permissions / control_parameters`（按现状迁移内容逐项对齐）。
2. `python -m meta.core.seed_generator --bo <bo> --dry-run`，与现有迁移 diff 对比；差异只允许「同值不同写法」。
3. 生成迁移文件（独立版本号，需先查当前最大版本），连续执行两次确认 0 变更。
4. 原手写迁移保留一个版本周期，不立即删除。

**验收**
- 3 个 BO 的 `check_declaration` 0 ERROR。
- 生成迁移两次幂等；`test_seeds_consignment.py` + `test_migrations_contracts.py` 全绿。

### TP-25 detail 派生首批验证（10 个仅 list BO）

**对应**：P3-D。

**说明**：TP-12 已实现「无显式 detail 时后端派生」；本任务只验证 59 个仅 list 对象中的 10 个，不新增前端代码。

**步骤**
- 从 59 个对象中选 10 个高频表头 BO，逐个调用 detail 派生入口，核对字段集合 = list 列 + 主键 + 状态。
- 派生结果异常的对象补 1 条 `ui_view_config.detail` 显式声明作为兜底。
- 新增 `meta/tests/test_detail_derivation_samples.py`（参数化 10 个对象）。

**验收**
- 10 个对象派生成功；显式 detail 对象不受影响；前端 0 改动。

---

## 5. 横切约定

### 5.1 提交策略

| 阶段 | commit 粒度 | message 前缀 |
|---|---|---|
| P0 | TP-01/02 合并 1 个，TP-03/04 合并 1 个，TP-05/06/07 各 1 个 | `feat(metadata-gate):` |
| P1 | 每个 TP 1 个 | `feat(platform-modeling):` |
| P2 | 每个 TP 1 个 | `feat(platform-modeling):` |
| P3 | 平台加固每个 TP 1 个；存量铺开每个 BO 1 个 | `feat(platform-modeling):` / `chore(metadata-adoption):` |

每个 commit 必须通过 pre-commit；提交前跑对应 `--single` 测试。

### 5.2 测试矩阵（受影响面）

| 测试文件 | 受影响任务 |
|---|---|
| `test_lifecycle_schema_contracts.py` | TP-01/02/04/11/23 |
| `test_metadata_contract.py` | TP-01/02/03 |
| `test_document_profile.py` | TP-02/14/18/23 |
| `test_customer_consignment_schema.py` | TP-01/06 |
| `test_customer_consignment_guard.py` | TP-11/13 |
| `test_customer_consignment_consumption.py` | TP-08/10/13 |
| `test_consignment_settlement_match.py` | TP-08 |
| `test_customer_consignment_balance.py` | TP-15 |
| `test_migrations_contracts.py` | TP-06/16/19/20/24 |
| `test_declaration_consumers.py` | TP-03/21 |
| `test_menu_eligibility.py`（新） | TP-22 |
| `test_detail_derivation_samples.py`（新） | TP-25 |

### 5.3 风险登记

| 风险 | 任务 | 缓解 |
|---|---|---|
| 269 个 YAML 一次性报错 | TP-01/05 | `WARN` 默认 + 基线文件；基线只减不增 |
| 模块级 import 快照导致池声明不生效 | TP-08 | 消费点全部改函数调用；保留默认表回落 |
| 管线改动引发单据回归 | TP-10/13 | 新入口先行，单据逐个迁移；账务逐笔比对 |
| 守卫泛化误伤存量状态迁移 | TP-11 | 只对声明了 `guards` 的对象生效；未声明零影响 |
| UI 派生覆盖人工配置 | TP-12 | 显式 `detail` 永远优先 |
| 生成迁移与手写迁移冲突 | TP-06/24 | 先 `--dry-run` 对比 diff，人工确认后替换 |
| 新档位校验误杀自定义 `reversal_profiles` | TP-18 | 平台档位 ∪ 本文件档位；`warn` 可降级 |
| 菜单自动放开与 73 个手写迁移重复 | TP-22 | 先出冲突清单，逐 BO 确认后再删 `skip_auto_menu` |
| aspect 字段被判定为悬空 | TP-19/23 | 引用与审计统一展开 aspects；补回归用例 |
| 测试文件被 raw-SQL 守卫整文件 skip | 全部 | 验收看 `P=` 通过数，不只看 exit 0 |

### 5.4 待决定（实施前确认）

1. 存量基线粒度：按「文件 + 键指纹」还是按对象整包豁免？（建议前者）
2. `doc_flow.pools` 的落点：各 BO YAML 内，还是独立 `meta/schemas/doc_flow.yaml`？（建议 BO 内，无 YAML 的少数先留默认表）
3. UI 派生放后端还是前端？（建议后端，前端零改动）
4. 是否允许在 TP-08 中修改 `POOLS_BY_SOURCE_BO` 的 3 个消费点签名？（建议允许，一次性改完）
5. P3 首放开菜单的 10 个 BO 最终名单，以及是否允许删除对应 `skip_auto_menu`？（建议先 dry-run 出冲突清单再定）

---

### 5.5 二次核查补遗（实施时必看）

1. **对象数口径**：`meta/schemas` 269 个 YAML 文件，顶层 `id` 只有 257 个；审计、基线一律按对象计，不按文件计。
2. **A6 已有一半**：`MenuAutoGenerator.generate_all` 只在 `ui_view_config.list.columns` 非空时生成菜单；TP-22 只补「行对象不得生成」一条。
3. **迁移版本**：当前最大 `v333`，TP-06 文中 `v330` 示例与旧 `v329` 说明均已过期；P3 生成迁移前先查实际最大值。
4. **`seed_generator` 的 update 白名单已覆盖 menus**：TP-20 只补 create 路径，避免重复劳动。
5. **aspect 字段**：`snapshot_fields` 可能引用 aspect 提供字段（如 `purchase_order.document_type_id`）；引用校验/审计必须展开 aspects，否则假阳性。
6. **raw-SQL 守卫**：测试文件内联 `INSERT INTO` 会导致整文件 skip；验收必须看 `P=` 通过数，不能只看 exit 0。

---

## 6. CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-11-21 | 初稿：17 个任务、P0/P1/P2 批次、依赖图、验收与风险 |
| v1.1 | 2026-11-21 | 增补 P3 存量对象适配与平台加固：TP-18..TP-25、257 BO 基线、6 项平台加固、二次核查补遗（A6 既有行为 / 迁移 v333 / seed_generator update 白名单 / aspect / raw-SQL 验收） |
