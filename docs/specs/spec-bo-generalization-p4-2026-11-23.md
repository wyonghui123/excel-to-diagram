# Spec：BO 通用化与元数据驱动（P4）

- 日期：2026-11-23
- 状态：待评审
- 前置：`spec-action-kernel-p3-2026-11-23.md`（P3-2b 已收口：68 对象 transitions 全覆盖，执行侧 15 批接入）
- 目标：把「每个新 BO 都要重写一遍」的样板代码收敛为通用层，使新 BO 的开发成本集中在**业务算法**，而不是状态写入、事务、错误映射、租户过滤。

---

## 1. 背景与问题

P3-2b 完成后，状态语义已经有单一真源（YAML `transitions`），但**执行侧仍是每域一份**。实测重复量：

| 重复模式 | 规模 | 代价 |
|---|---|---|
| `_apply_status` / `_apply_transition` 包装 | 16 个文件各写一遍 | 每接一域复制 15~25 行 + 自定义错误映射 |
| `with ds.transaction()` / `_transaction()` | 113 处 / 32 文件 | 事务边界风格不一，嵌套语义靠约定 |
| 领域错误类 `XxxError(Exception)` | 40 类 / 38 文件 | `rule / field_name / details / to_dict` 反复实现 |
| `_tenant_scope` / `_fetch_one` / `_insert` | 多服务整段复制 | 租户谓词、列白名单、tenant_id 注入重复 |
| 简单动作仍需 handler | `action_runtime` 22 条 | 「改状态 + 写时间戳」也要写代码 |

同时存在**三份状态语义**（`rules[].state_transition`、`transitions:`、服务内 if/else），靠 `platform_check --transitions` 人工对齐。

---

## 2. 范围与非目标

### 在范围内

1. BO 类型模型（taxonomy）与「类型 × 能力」矩阵。
2. 通用状态写入入口（G1）与领域错误基类（G2）。
3. 元数据仓储（G3）。
4. `transitions` 扩展（`extra_fields` / `effects`）与通用动作执行器（G4）。
5. BO 脚手架与检查器补强（G5 / G6）。

### 非目标（明确不抽象）

- 分配算法（`allocation_service`）、成本/定价引擎（`pricing_service`、`calc_*`）。
- 跨对象级联（授标 → PO/合同状态回写、`advance_milestone` 派生链路）。
- 审批流实现（保持 `in_review + approve` 作为接入点）。
- 前端渲染层。

理由：这些是领域知识，元数据化会丢失可读性与可测性。

---

## 3. BO 类型模型（taxonomy）

沿用现有 `semantics.category`，归并为 6 类。**类型决定能力**，而不是由服务自行决定。

| 类型 | 现有 category 取值 | 典型对象 | 状态机 | 行编辑 | 过账/反冲 | 通用 CRUD | 事件 |
|---|---|---|---|---|---|---|---|
| 单据头 | `business_document`、`business_object` | sales_order、receipt、customer_invoice | 必须 | 有行对象 | 部分 | 受限（`skip_generic_api` 优先） | 状态事件 |
| 单据行 | `business_document_line` | sales_order_line、receipt_line | 无 | 随头 | 无 | 经头 | 无 |
| 主数据 | `core_entity`、`master_data` | item、customer、supplier | 可选（启停用） | 无 | 无 | 是 | 变更事件 |
| 交易/流水 | `transactional` | inventory_transaction、hu_transaction | 无（只追加） | 无 | 红冲新增反向行 | 只读 | 记账事件 |
| 配置 | `business_config` | configuration、config_rule | 发布流（draft→published） | 无 | 版本回滚 | 是 | 发布事件 |
| 系统/辅助 | `system_entity`、`auxiliary`、`security_entity` | audit_log、attachment、data_permission | 无 | 无 | 无 | 内部 | 无 |

### 约束（由 G6 检查器强制）

1. `transactional` 对象**禁止**声明 `transitions` 之外的更新动作；冲正只能追加反向记录。
2. `business_document` 若声明 `rules`，必须同时有 `document.state_field` 与 `transitions`。
3. `business_document_line` 禁止独立 `transitions` / `action_runtime`。
4. `master_data` 若声明状态机，只允许 `active/inactive` 两态（停用不删除）。
5. `business_config` 的状态迁移只允许 `draft→published→archived`，且必须声明 `effects: [event]`。

---

## 4. 单一事实源消费矩阵

| 声明 | 后端消费者 | 前端消费者 | 允许重复表达 |
|---|---|---|---|
| `transitions:` | TransitionService / 通用执行器 | 状态图 | 否（执行唯一真源） |
| `rules[].state_transition` | 通用状态机兜底 | 按钮/提示 | 仅 UI 文案与 `ui_hints` |
| `action_runtime:` | 动作路由 | 无 | 否（动作元数据唯一真源） |
| `document:` 六件套 | 取号 / 行对象 / 生效日 | 表单分组 | 否 |
| `deletion_policy` | 删除守卫 | 删除按钮 | 否 |

规则：`rules` 中的 `from_states/to_state` 必须能由 `transitions` 派生（`platform_check --transitions` 已实现）；P4 起新增 `rules` 不再承载执行语义，仅保留 `ui_hints` 与 `action_ref`。

---

## 5. 设计

### G1 统一状态写入入口

新增 `meta/core/state_action.py`：

```python
def apply_state(ds, object_type: str, table: str, action: str, record_id,
                *, from_state, to_state=None, extra_fields=None,
                effects=(), error_factory=None, updated_at_column='updated_at'):
    """guard → CAS → extra_fields → effects → 事件投递。

    error_factory: (TransitionConflict) -> Exception，用于保留各域既有错误码。
    未传 error_factory 时抛出 TransitionConflict。
    """
```

- 内部复用 `TransitionService.apply`，不新增执行路径。
- 各域只需：
  ```python
  apply_state(self.ds, 'handling_unit', _hu_table(), 'seal', hu_id,
              from_state=hu['status'], error_factory=_hu_error)
  ```
- 迁移完成后删除 16 份 `_apply_status` / `_apply_transition` 包装。

### G2 领域错误基类

`meta/core/bo_error.py`：

```python
class BoDomainError(Exception):
    code: str          # 业务错误码（如 HU_STATUS_INVALID）
    rule: str          # 平台规则键
    field_name: str | None
    details: dict
    http_status: int = 409
    def to_dict(self) -> dict: ...
```

- 集中映射表 `meta/core/error_mapping.py`：`rule → http_status`，API 层只查表。
- 现有 40 个错误类分阶段继承（保留类名与既有 `code`，不改 API 契约）。

### G3 元数据仓储

`meta/core/meta_repository.py`：

```python
repo = MetaRepository(ds, 'handling_unit')
repo.fetch(id)                      # 含租户谓词
repo.insert(values)                 # 列白名单 + tenant_id 注入
repo.update_allowed(id, values)     # 只允许 YAML 声明字段
repo.query(where_sql, params)       # 自动追加租户条件
```

- 表名 / 列名 / 租户列全部来自 `yaml_loader`，禁止手写。
- 替换各服务的 `_tenant_scope` / `_fetch_one` / `_insert` 复制段。

### G4 transitions 扩展与通用执行器

`transition_engine.ALLOWED_KEYS` 增加两个键（严格白名单）：

```yaml
- action: post
  from: [submitted]
  to: posted
  extra_fields: [posting_date, net_amount, tax_amount]
  effects: [doc_flow, audit]
```

- `extra_fields`：同事务写入的字段名，加载期校验必须是该对象字段。
- `effects`：枚举 `doc_flow / audit / event / numbering`；`event` 为默认（P3 已实现）。
- `action_runtime` 未声明 handler 时，`action_executor` 使用**通用执行器**：
  1. 读取记录当前状态；
  2. 调 `apply_state`；
  3. 按 `effects` 顺序执行；
  4. 返回统一 receipt（P3-1 的 kernel receipt，不新增格式）。
- 复杂动作（算法/多表）继续使用 `action_runtime.handler`，二者共存。

### G5 脚手架

`python -m meta.tools.scaffold_bo <object_id>` 生成：

1. `meta/services/{id}_service.py`：事务基类 + `apply_state` 用法 + 错误类（继承 G2）。
2. `action_runtime` 条目（仅复杂动作）。
3. `meta/tests/test_{id}_service.py`：状态机两端用例（成功边 + 非法边）。

验收：脚手架产物 + YAML 必须一次通过 `platform_check --strict`。

### G6 检查器补强

`platform_check` 新增（全部为 ERROR，纳入 `--strict`）：

- `extra_fields` / `effects` 键白名单与字段存在性。
- taxonomy 约束（§3 的 5 条）。
- 未声明 handler 的动作必须能被通用执行器覆盖（无 `extra_fields` 之外的隐式写入）。
- 同一对象 `rules` 与 `transitions` 的 from/to 差异必须为 0（现有 WARN 升为 ERROR）。

---

## 6. 迁移批次与验收

| 批次 | 内容 | 验收 |
|---|---|---|
| P4-0 | G2 错误基类 + G1 `apply_state`；替换 16 份包装 | `platform_check --strict` 0 error；P3 的 15 批回归全绿；行为零变化 |
| P4-1 | G3 仓储；先迁 `delivery_discrepancy_confirm` / `purchase_contract_invoice_action` / `supplier_response_service` | 三服务无手写表/列名；租户用例通过 |
| P4-2 | G4 `extra_fields` + 通用执行器；试点 `purchase_contract_schedule` / `delivery` / `handling_unit` | 至少 3 个 `action_runtime` handler 被删除；状态事件仍正常入 outbox |
| P4-3 | G5 脚手架 + G6 检查器 | 用脚手架新建 1 个演示 BO，从 YAML 到测试全绿，手写代码 ≤ 30 行 |
| P4-4 | 文档与台账 | 更新 `docs/specs/` 索引；本 spec 进展表回写 |

### 量化目标

| 指标 | 现状 | 目标 |
|---|---|---|
| 状态写入包装 | 16 处 | 1 处（`apply_state`） |
| 领域错误类 | 40 | 1 基类 + ≤5 特化 |
| 简单动作 handler | 22 条中多数 | 减少 ≥50% |
| 新 BO「提交/审批/取消」代码行数 | ~150 | ≤30 |
| 三源状态语义差异 | 由检查器兜底 | 0（ERROR 级） |

---

## 7. 风险与对策

| 风险 | 对策 |
|---|---|
| YAML 键白名单收紧导致存量声明失效 | 两阶段：先 WARN 一个迭代，再升 ERROR；`--strict` 只在新批次启用 |
| 通用执行器降低可调试性 | 每次执行记 `action_ref + receipt`；保留 `handler` 覆盖能力 |
| 抽象错位（把算法域当通用动作） | §2 非目标清单 + G6 taxonomy 约束 |
| 错误基类迁移破坏 API 契约 | 只换实现不换 `code/message/rule`；API 层快照测试 |
| 事务风格统一引入嵌套问题 | `apply_state` 不自开事务，沿用调用方事务；新增用例覆盖嵌套 |

---

## 8. 进展台账

| 批次 | 状态 | 说明 |
|---|---|---|
| P4-0 | 未开始 | |
| P4-1 | 未开始 | |
| P4-2 | 未开始 | |
| P4-3 | 未开始 | |
| P4-4 | 未开始 | |
