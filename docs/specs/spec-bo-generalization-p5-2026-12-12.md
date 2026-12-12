# Spec：领域层通用化 P5 —— 组织法人上溯下沉 + 数值解析收尾

> 日期：2026-12-12｜前序：`spec-bo-generalization-p4-2026-11-23.md`（错误信封 + `numeric_guard` 基线）
> 状态：待批准（T0 取证可先执行，不改变行为）

## 1. 背景与问题

P4 已把「解析失败 → 域错误（带登记码）」收敛到 `meta.core.guard_support.as_decimal_or_raise`，
并用 `platform_check --numeric-guard` 守住「try 内 return Decimal(...) 且 handler 含 raise」这一种形态。
但仍有两类存量：

**P-1 组织法人/职能上溯没有单一实现，且存在跨域借私有方法**

| 位置 | 现状 |
|---|---|
| [purchase_order_guard_service.py:229](file:///d:/filework/excel-to-diagram/meta/services/purchase_order_guard_service.py#L229) | `TransferOrderGuardService(self.ds)._resolve_org_legal_entity(org_id)` —— 采购域反向实例化调拨域私有方法 |
| [receipt/header_meta_mixin.py:88-91](file:///d:/filework/excel-to-diagram/meta/services/receipt/header_meta_mixin.py#L88) | 同上（收货域借调拨域私有方法） |
| [sourcing_service.py:850](file:///d:/filework/excel-to-diagram/meta/services/sourcing_service.py#L850) | 自建 `find_ancestor_org` + 自己的 `_org_has_function` + 私有缓存 |
| [inventory_guard_service.py:141-145](file:///d:/filework/excel-to-diagram/meta/services/inventory_guard_service.py#L141) | raw SQL `org_functions`，异常 fail-open |
| [customer_sales_org_guard_service.py:55-57](file:///d:/filework/excel-to-diagram/meta/services/customer_sales_org_guard_service.py#L55) | raw SQL `org_functions`，异常 fail-open |
| [transfer_order_guard_service.py:787-797](file:///d:/filework/excel-to-diagram/meta/services/transfer_order_guard_service.py#L787) | `_org_has_function` 原始实现（被上面两域借用） |

`meta/core/org_scope.py` 现有 `ancestor_org_ids / child_org_ids / descendant_org_ids / effective_org_ids /
subtree_user_ids`，**只有 id 集合，没有「职能判定」与「法人上溯」**；`find_ancestor_org` 虽已存在
（[org_service.py:49](file:///d:/filework/excel-to-diagram/meta/services/org_service.py#L49)）却埋在 `services`，
导致上域只能反向 import 下域。

**P-2 数值解析残留（P4 漏网）**

`platform_check --numeric-guard` 的判据只覆盖「try 末句 return Decimal(...)」，以下形态仍在闸门外：
- `isinstance` 分派后 `Decimal(str(v))`（`allocation_service._to_decimal`，已 allowlist）；
- `Decimal(str(v).strip())` + `except InvalidOperation` 再翻译为域错误（`assignment_package_service:68`、
  `payment_term_guard_service:45`、`item_structure_guard_service:108`、`document_extraction/draft_service:60/118`、
  `customer_invoice_guard_interceptor:148`）。
这些地方抛出的错误**未必带登记码**，出口会回落 500，绕过了 P4 的信封。

## 2. 范围与非目标

### 在范围内

- **G1** `core/org_scope` 增「组织职能判定 + 法人上溯」，并消灭 P-1 表中的跨域私有调用与重复 SQL。
- **G2** `numeric_guard` 判据扩到「模块 import 了 `InvalidOperation` 且函数内出现 `Decimal(`、handler 含 raise」，
  按域分批把残留迁到 `as_decimal_or_raise`，迁完保持 ERROR 级。
- **G3** 新增 2 类回归闸门（单测形态）：① 禁止 `services` 跨域 import 他域 Service 调私有方法；
  ② `core/org_scope` 契约测试（自身具备 / 上溯命中 / 职能表缺失 fail-open / 成环）。

### 非目标（明确不做）

- 不动单号生成（`_next_*`）、容差解析（`ToleranceResolver` 接线）、状态机声明化、`inline_time` 扩判据 —— 属 P6 候选。
- 不改任何**业务口径**：上溯最大深度、fail-open/fail-closed、空值默认值、错误文案与 `rule`/`code` 逐位不变。
- 不碰在途域：`attendance_*`、`absence_*`、`payroll_*`、`piece_rate*`、`freight_order*`、`work_order*`。

## 3. 单一事实源

| 能力 | 真源（本 spec 后） | 消费方 |
|---|---|---|
| 组织祖先链 / 子树 | `core/org_scope`（已有） | L0 权限、L1 services |
| 组织职能判定 | `core/org_scope.has_org_function`（新） | inventory / sales_org / transfer_order / purchase_order |
| 法人上溯 | `core/org_scope.legal_entity_of`（新） | purchase_order / receipt / sourcing / transfer_order |
| 上溯算法 | `core/org_scope.find_ancestor_org`（从 `services/org_service` 迁入） | 上述全部 |
| 数值解析 | `core/guard_support.as_decimal_or_raise`（已有） | 全库 |
| 组织职能码（12 个） | `core/org_function.py`（新，唯一**代码**真源） | org_function_service / receipt / transfer_order / sourcing / party_mirror |
| `org_functions` 物理表 | 元模型 `org_function`（T0 实测）→ 未建模时回退字面量并登记 | 全库 |

### 3.1 元模型 / 单一事实审视结论

| 平面 | 判定 | 证据 | P5 动作 |
|---|---|---|---|
| 表名 | **部分覆盖** | `meta/schemas/org.yaml:546` 以 `target_type: org_function` 引用该 BO，但 `meta/schemas/` 无独立声明、`.schema_version.json` 无 `org_function` 实体 | T0 实测 `MetadataResolver.get_table_name('org_function')`；返回空则按 `table_const` 例外条款「未建模物理表」回退字面量 + 注释登记 |
| 枚举 / 职能码 | **缺失（硬编码）** | 合法值集合写在 [org_function_service.py:66-70](file:///d:/filework/excel-to-diagram/meta/services/org_function_service.py#L66)；另 [receipt/constants.py:21](file:///d:/filework/excel-to-diagram/meta/services/receipt/constants.py#L21)、[transfer_order_guard_service.py:83-84](file:///d:/filework/excel-to-diagram/meta/services/transfer_order_guard_service.py#L83)、[org_party_mirror_service.py:52](file:///d:/filework/excel-to-diagram/meta/services/org_party_mirror_service.py#L52)、[sourcing_service.py:852](file:///d:/filework/excel-to-diagram/meta/services/sourcing_service.py#L852) 各写一份 | 新建 `core/org_function.py` 常量，5 处改为引用；YAML `enum_values` 声明列 P6 |
| 数值解析 | 已覆盖 | `core/guard_support.py` | 只做残留迁移（G2），不新增能力 |
| 错误码 | 已覆盖 | `core/error_mapping.py` | 迁移必须复用登记码，B4 加 AST 校验 |
| 状态 / 生命周期 / 单号 | 缺失 / 空转 | `document_status` 仅 2 个常量；`document_number_service` 未被强制 | 不在 P5（P6） |

> 结论：P5 **不宣称**「元数据驱动已完成」。职能码当前真源是代码集合（判定：部分覆盖），因此**禁止**在
> `core/org_scope` 里出现 `'legal_entity'` / `'inventory'` 字面量 —— 一律引用 `core/org_function.py`。
> 「先硬编码进 core 再等 YAML」是被本 spec 明确否决的路径（会把第二真源扩散到平台层）。

## 4. 设计

### 4.1 G1：`core/org_scope` 新增契约

```python
# meta/core/org_function.py —— 组织职能码唯一代码真源（YAML 尚未声明，判定：部分覆盖）
LEGAL_ENTITY = 'legal_entity'
INVENTORY = 'inventory'
# 其余 10 个：administrative / management_unit / procurement / accounting /
#              profit_center / cost_center / sales / warehouse / manufacturing / storage
ALL = frozenset({...})   # 与 org_function_service.valid_types 逐位一致（12 个）

# meta/core/org_scope.py 新增
# 表名：T0 实测元模型；未建模时回退字面量并登记（table_const 例外条款）
def _org_function_table() -> str: ...   # MetadataResolver.get_table_name('org_function') or 'org_functions'

def has_org_function(ds, org_id, function_type, *, fail_open) -> bool:
    """SELECT 1 FROM <org_function_table> WHERE org_id=? AND function_type=? LIMIT 1

    fail_open **必填**：调用点必须显式声明既有口径，禁止用默认值掩盖差异。
    """

def legal_entity_of(ds, org_id, *, max_depth=50) -> Optional[Any]:
    """沿 parent_id 上溯，返回首个具 LEGAL_ENTITY 职能的组织 id；解析不到返回 None。

    内部 = find_ancestor_org(org_id, load_org, has_org_function(..., org_function.LEGAL_ENTITY)).
    """

def find_ancestor_org(org_id, load_org, has_function, max_depth=50) -> Optional[Any]:
    """（从 services/org_service 原样迁入，纯函数，逻辑逐字不动）"""
```

约束：

1. **SQL 语义不变**：不做 tenant 条件的「顺手加成」（现有 3 处均无）；`LIMIT 1` 保留。
2. **不新增错误码**：`legal_entity_of` 只返回 `None`，错误口径由调用方维持（PO/receipt 留空不阻断、sourcing 按 TR-003 降级）。
3. **不搬迁即不改**：`transfer_order_guard._resolve_org_legal_entity / _org_has_function` 保留为**一行委托**（它们是子类覆写点与测试注入点），但不再被外域实例化调用。
4. **职能码单点**：`org_function_service` 的合法集合改为引用 `core.org_function.ALL`（同一对象，单测断言 identity）；`receipt/constants.FUNCTION_INVENTORY`、`transfer_order_guard.FUNCTION_*`、`org_party_mirror.LEGAL_ENTITY_FUNCTION`、`sourcing_service:852` 字面量统一改引用。UI 标签 `org_scope_interceptor._FUNCTION_LABELS` 暂留原处（属展示层，不扩散）。

`services/org_service.find_ancestor_org` 处理：执行期先 Grep 全库 import 点；若无外部/测试依赖 → 直接删除并从
`core.org_scope` 导入；若测试直接 import → 保留一行委托并标注 sunset（`# [P5] 迁移至 core.org_scope`）。

### 4.2 G2：`numeric_guard` 判据扩展

```python
def _own_decimal_parse(node) -> bool:
    # 形态 A（已有）：try 末句 return Decimal(...) 且 handler 含 raise
    # 形态 B（新增）：函数内出现 Decimal(...) 调用，且同函数存在
    #   ① except InvalidOperation（或元组内含它）分支含 raise；或
    #   ② 函数内 `raise <DomainError>(...)` 直接位于 Decimal(...) 之后的 except 分支
```

误报抑制：仅当模块 `from decimal import ... InvalidOperation` 或 `import decimal` 时启用形态 B；
参考实现文件（`core/guard_support.py`、`core/coercion.py`）跳过；新增保留项必须写理由进
`NUMERIC_GUARD_ALLOWLIST`（当前 2 条）。

### 4.3 分批与迁移模板

| 批次 | 范围 | 出口条件 |
|---|---|---|
| B0 | 扩判据 + 生成清单（只读，不迁） | `--numeric-guard --json` 输出 issue 清单，按域标注负责人 |
| B1 | 财务 / 发票 / 结算域（customer_invoice 其余 mixin、payment_term_guard、服务类发票、返利） | 该域定向测试通过 + 命中数下降 |
| B2 | 库存 / 发运 / 收货 / 调拨域 | 同上 |
| B3 | 其余域（含 `document_extraction`） | 同上 |
| B4 | 收尾：命中 0（除 allowlist），闸门保持 ERROR | `issues: []` |

迁移模板（签名、默认值、文案逐位不变）：

```python
def _dec(value, field_name='qty'):
    if _blank(value):                     # 保留原前置判断，不要用 REQUIRE_VALUE 替换「返回默认」口径
        return None
    return as_decimal_or_raise(
        value, error_cls=XxxError, message='<原文案>',
        field_name=field_name, rule='<原 rule>', code='<登记码>')
```

判定「空值即错」的旧口径 → `default=REQUIRE_VALUE`；「空值 → 0」→ 保留前置判断或 `default=Decimal('0')`。

## 5. 验收

| 项 | 命令 / 断言 |
|---|---|
| 静态闸门 | `python -m meta.tools.platform_check --numeric-guard --decimal-copy --json` → `issues: []`、`error_count: 0` |
| 编译 | 所有改动文件 `py_compile` |
| 契约单测 | `core/org_scope` 4 例（自身具备 / 上溯 3 层 / 职能表缺失 fail_open / parent_id 成环） |
| 职能码单点 | 单测断言 `org_function_service` 的合法集合 `is core.org_function.ALL`；AST 扫描 `meta/services` 不再出现职能字面量 `'legal_entity'`/`'inventory'`（先 WARN，B4 起 ERROR） |
| 错误码登记 | 单测断言 `as_decimal_or_raise(..., code=...)` 的每个 `code` 字面量都命中 `error_mapping` 登记表（B4 起 ERROR），防止新增未登记码回落 500 |
| 回归闸门单测 | 静态 AST 断言：`purchase_order_guard_service`、`receipt/*` 不再 import `TransferOrderGuardService` 借私有方法 |
| 定向测试 | `python d:\filework\test.py --file meta/tests/service/transfer`、`.../shipment`、`.../purchase`、`.../inventory`、`.../receipt`、`meta/tests/service/test_platform_gates_all.py` |
| 逐位不变 | 迁移批次涉及的金额/数量 golden 用例（如 `test_amount_kernel_golden.py`）全部通过 |

失败基线说明：`test_inline_time_real_tree_is_clean`（他人 `payroll_period_service` 已提交的内联时间）、
shipment 侧 2 例 `ship_lines` 签名不匹配、`delivery_lines.accepted_amount` 列缺失 —— 均为 HEAD 基线既有失败，
判定方法：`git worktree add --detach <tmp> HEAD` + `test.py --root <tmp>` 复现。

## 6. 风险与对策

| 风险 | 对策 |
|---|---|
| `legal_entity_of` 合并后 fail-open 口径被误改（某域原为 fail-closed） | `fail_open` 设为**必填关键字**，迁移时逐点对照现有 `except` 分支声明，无默认值可依赖 |
| 职能表名走 `MetadataResolver` 后，替身/旧库无元模型 | 与 `transfer_order_guard._table_name` 相同：解析失败回退字面量 `org_functions` |
| 形态 B 判据把「有意保底」误判 | 先 WARN 一轮人工核验清单，再翻 ERROR；保留项写明理由 |
| 迁移改变空值语义 | 统一用「前置判断 / REQUIRE_VALUE」二选一并写进 PR 说明；golden 用例守门 |
| 并发 Agent 再次全量 `git add` 扫走改动 | 分批提交，每批 pathspec 提交（`git commit -- <paths>`）；提交后核对 `git show --stat` |

## 7. 提交拆分

1. `refactor(core): 组织法人/职能上溯下沉 org_scope`（G1 + 契约单测 + 跨域 import 清理）
2. `feat(tools): numeric_guard 判据扩展（形态 B）`（闸门 + 单测，清单以 WARN 输出）
3. `refactor(services): 数值解析残留迁移 B1`、`B2`、`B3`（每批一个提交，含该域定向测试）

每批只 `git add` 自有文件；主工作树存在他人脏文件，一律 pathspec 提交。

## 8. 后续候选（P6，不在本 spec 承诺）

1. 容差解析下沉 `core/tolerance.ToleranceResolver`（`transfer_order_service.resolve_tolerance_ratio` + `inventory_count_service.resolve_tolerance` 两套合一）。
2. `inline_time` 补 `datetime.now().isoformat()` / 无参 `strftime` 判据（存量约 150 处 / 80 文件）。
3. 单号生成收口 `document_number_service`（20+ 域自建 `_next_*`，需先盘点格式）。
4. 状态机 YAML 驱动（`document_status` 缺 `is_terminal/assert_transition`）。
5. `org_function` 建 BO 声明 + `function_type` 的 `enum_values` 声明（把 §3.1 的「部分覆盖」翻「已覆盖」，`core/org_function.ALL` 届时改为从 YAML 派生）。
6. 错误码登记 gate 通用化（任何 `code=` 字面量必须登记），P5 B4 仅先覆盖数值路径。

## 9. 实施记录（2026-12-12）

### 9.1 T0 实测结论（§3.1 表名判定落实）

- `registry.reload(meta/schemas)` 后 `MetadataResolver.get_table_name('org_function')` → `None`，
  `registry.get('org_function')` → `None`：`meta/schemas/*.yaml` 确无该实体声明。
- 故 `core/org_scope._org_function_table()` 走 `org_functions` 字面量回退 + 注释登记（`table_const` 例外条款），
  P6 第 5 项建 BO 声明后改为元模型派生。
- 12 个职能码实测与 spec §4.1 逐一一致（`org_function_service.valid_types`），无需修正回写。

### 9.2 G1 落地

- 新增 `core/org_function.py`（12 码 + `ALL`）；5 处副本改引用；`core/org_scope.py` 新增
  `has_org_function(..., fail_open=<必填>)`、`legal_entity_of`、`find_ancestor_org`（自 `org_service` 原样迁移）。
- 消灭 3 处 raw SQL 职能校验 + 2 处「外域实例化 TransferOrderGuardService 借私有方法」。
- 保留项：`sourcing_service._org_has_function`（带生效期窗口 + 缓存，另一能力，P6 候选）；
  `purchase_order_guard_service` 内 `'purchasing'` 字面量为既存异常（不在 12 码内，超 P5 范围）。
- 契约单测 `meta/tests/service/guard/test_org_scope_single_source.py`：16 passed / 1 skipped。
- 定向回归：transfer / purchase / receipt / org / sales 目录失败均为 HEAD 基线（用
  `_wt_baseline_p5` worktree 绝对路径交叉核验，含 inventory 18 例逐条一致），非 P5 引入。

### 9.3 G2 实际命中面（B1/B2/B3 合并）

扩判据后全树命中 **8** 处（财务 / 发票 / 结算 / 库存 / 发运域均 **0** 处，故原 B1/B2/B3 分批实际无事可做）：

| 文件:函数 | 处理 | 理由 |
|---|---|---|
| `core/amount_kernel.py:_checked_decimals` | 迁移 | `AmountError` 具备完整信封关键字；补 `is_finite()` 保留 NaN/Inf 口径 |
| `core/schedule_generator.py:_checked_decimals` | 迁移 | 同上（`ScheduleError`） |
| `core/currency_convert.py:resolve_rate` | allowlist | `CurrencyRateMissing(LookupError)` 无 rule/code/details |
| `core/rule_executor.py:_number` | allowlist | `_QuantityLimitDeclaredError` 无信封字段 + 另有 `is_finite` 判定 |
| `services/assignment_package_service.py:_decimal` | allowlist | `PackageError(code, message)` 位置参数 |
| `services/quality_decision.py:to_decimal` | allowlist | `QualityError(code, message, field)` 位置参数 + 结果舍入 |
| `services/item_structure_config_service.py:_coerce_scalar` | allowlist | `ItemStructureConfigError` 无 `details` 关键字 |
| `services/sales_config_guard_service.py:_validate_typed_value` | allowlist | `SalesConfigGuardError` 无 `code`/`details` 关键字 |

误报抑制：`Decimal(<常量>)`（如 `Decimal(0)`）不计入形态 B，避免把常量构造当解析入参。
6 条 allowlist 的共同根因是「错误类不接收信封关键字」，收敛动作归 P6（错误类信封化），不属 P5 数值迁移。
最终 `python -m meta.tools.platform_check --numeric-guard --json` → `issues: []`、`error_count: 0`。