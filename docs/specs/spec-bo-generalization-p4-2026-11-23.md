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

能力矩阵本身必须是**元数据**：落在 `meta/config/bo_capabilities.yaml`，检查器、脚手架、通用执行器统一读取，禁止在 Python 里写死「某类型允许/禁止什么」。新增类型只需改这一份声明。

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

**派生方向（单向，不允许反向写回）**：

```
transitions  ──生成──▶  rules（仅 ui_hints / action_ref）
             ──生成──▶  actions[]（按钮 label / permission）
             ──校验──▶  action_runtime（简单动作必须无 handler）
```

- 提供 `python -m meta.tools.emit_ui_meta --object <id>`：从 `transitions` 生成 `rules` 的 UI 片段，人工只补文案与图标。
- 存量对象不强制重写，但 G6 检查器要求：`rules` 中出现的 `(from, to)` 必须在 `transitions` 中存在；反向不要求（声明了未接 UI 合法）。
- `action_runtime` 中带 handler 的动作，必须能说明「为什么不能通用执行」（`reason` 字段，G6 校验非空）。

---

## 5. 设计

### G1 统一状态写入入口

新增 `meta/core/state_action.py`：

```python
def apply_state(ds, object_type: str, table: str, action: str, record_id,
                *, extra_fields=None, effects=(), error_factory=None,
                updated_at_column='updated_at'):
    """同一事务内读取当前状态 → guard → CAS → extra_fields → effects → 事件。

    目标状态只能来自 YAML 声明，调用方不得覆盖（消除第二处真源）。
    error_factory: (TransitionConflict) -> Exception，用于保留各域既有错误码。
    未传 error_factory 时抛出 TransitionConflict。
    """
```

- **调用方不再传 `from_state` / `to_state`**：当前状态由 `SELECT ... WHERE id=?` 在同一事务读取，紧随 CAS；`to_state` 一律取声明值。这条同时修掉 `TransitionService.apply` 允许覆盖 `to_state` 的口子（改为：传了且与声明不一致 → 立即报错）。
- 需要「先校验再迁移」的域，可在调用前自行读一次（用于文案），但**不得把读到的状态传给 `apply_state`**。
- 各域只需：
  ```python
  apply_state(self.ds, 'handling_unit', _hu_table(), 'seal', hu_id,
              error_factory=_hu_error)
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
- `effects`：枚举 `doc_flow / audit / event / numbering`；`event` 为默认（P3 已实现）。枚举本身也由 `meta/config/effects.yaml` 声明（含 `implemented / enforced` 两列），检查器据此区分「已实现」「仅命名未实现」，与 `ENFORCED_POLICIES` 同一机制，禁止只写字符串。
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
- taxonomy 约束（§3 的 5 条），且规则来自 `meta/config/bo_capabilities.yaml`。
- 每个对象 `semantics.category` 必填且取值在能力矩阵内（新 BO 缺分类直接拒绝）。
- 未声明 handler 的动作必须能被通用执行器覆盖（无 `extra_fields` 之外的隐式写入）。
- 带 handler 的动作必须填 `reason`（说明为何不能通用）。
- 同一对象 `rules` 与 `transitions` 的 from/to 差异必须为 0（现有 WARN 升为 ERROR）。
- `rule → http_status` 映射覆盖率 100%：服务中出现的错误码必须在映射表内，防止静默 500。
- **一致性测试生成**：`python -m meta.tools.transition_conformance [--object id]` 按 `transitions` 生成边/非边用例（每条声明边必须成功；每个非法组合必须拒绝），作为「元数据即测试」的常驻校验。

---

## 6. 迁移批次与验收

| 批次 | 内容 | 验收 |
|---|---|---|
| P4-0 | G2 错误基类 + G1 `apply_state`；替换 16 份包装 | `platform_check --strict` 0 error；P3 的 15 批回归全绿；行为零变化 |
| P4-1 | G3 仓储；先迁 `delivery_discrepancy_confirm` / `purchase_contract_invoice_action` / `supplier_response_service` | 三服务无手写表/列名；租户用例通过 |
| P4-2 | G4 `extra_fields` + 通用执行器；试点 `purchase_contract_schedule` / `delivery` / `handling_unit`；落地 T1 状态原因码、T2 声明式门控（受限表达式）、T7 `dry_run`；删除 `service_request.approve/reject`、`requisition.approve/reject` 4 条 handler | 至少 3 个 `action_runtime` handler 被删除；状态事件仍正常入 outbox；门控与原因码在 `apply_state` 强制执行 |
| P4-3 | G5 脚手架 + G6 检查器 + 一致性测试生成；T3 validations/determinations 分离 | 用脚手架新建 1 个演示 BO，从 YAML 到测试全绿，手写代码 ≤ 30 行；`transition_conformance` 对 71 个对象全量运行 0 失败 |
| P4-4 | 文档与台账；T8 声明版本与迁移注册表 | 更新 `docs/specs/` 索引；本 spec 进展表回写；`deprecated_from` 宽限期可演练 |
| P4-5a | T4 状态动作行版本 CAS（复用 `document.version_field`，不新增物理列）；T9 `ui_hints` 回执声明 | 已实施（2026-11-23）：声明式开启、缺省零变化；412/428 错误映射；见 §11 |
| P4-5b（候选） | T5 字段级历史 | 需 DDL（`field_history` 表）+ 保留策略，先评审 |
| P4-5c（候选） | T6 状态机变体/继承 | 先评审；仅评估 `applies_when`，`extends` 不采用 |

### 量化目标

| 指标 | 现状 | 目标 |
|---|---|---|
| 状态写入包装 | 16 处 | 1 处（`apply_state`） |
| 领域错误类 | 40 | 1 基类 + ≤5 特化 |
| 简单动作 handler | 116 条（P4-3 基线） | 纯状态动作删除 4 条（`service_request.approve/reject`、`requisition.approve/reject`），其余带领域副作用者保留并留 `reason` |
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

## 8. 单一事实 / 元数据驱动自审

以「同一语义只有一个可执行真源」「能力差异由声明而非代码表达」两条标准回审 §5，发现 7 处缺口，已在本文修正：

| # | 原设计的缺口 | 判定 | 修正位置 |
|---|---|---|---|
| S1 | 能力矩阵写在 spec 与检查器代码里，新增类型要改代码 | 违反元数据驱动 | §3 前置：`meta/config/bo_capabilities.yaml` 为唯一来源 |
| S2 | `apply_state` 仍让调用方传 `from_state`/`to_state`，声明可被绕过 | 违反单一事实 | §5 G1：状态由记录读取，目标只取声明值；`TransitionService` 覆盖 `to_state` 改为报错 |
| S3 | `rules` 与 `transitions` 双写，检查器只做「差异告警」 | 双源 | §4 派生方向：`transitions → rules/actions[]`，提供 `emit_ui_meta` |
| S4 | `effects` 是字符串枚举，无法区分「已实现 / 仅命名」 | 声明可能与执行脱节 | §5 G4：`meta/config/effects.yaml` 带 `implemented/enforced` |
| S5 | `rule → http_status` 映射在代码表里，新增错误码易漏 | 静默 500 风险 | §5 G6：覆盖率 100% 检查 |
| S6 | 声明了边但没有系统性验证，靠人写用例 | 元数据未被验证 | §5 G6：`transition_conformance` 按声明生成边/非边测试 |
| S7 | `semantics.category` 允许缺省，能力矩阵无法适用 | 分类不可强制 | §5 G6：category 必填且在矩阵内 |

### 仍未决（不在本 spec 承诺范围）

- **声明演进与在途数据**：`transitions` 变更后，库里处于旧状态的在途单据可能变成「无处可去」。需在 P4-4 前决定方案（候选：transition 项增加 `deprecated_from` 宽限期，检查器对宽限期内非法边只 WARN；或提供一次性状态映射脚本）。
- **`rules` 生成器落地前的过渡期**：通用状态机仍读 `rules`，双读窗口存在；G6 只保证两者不冲突，不做执行期收敛。
- **跨对象效果**：`effects: [doc_flow]` 需要目标对象声明，属于领域契约而非平台元数据，维持显式 handler。

---

## 9. 头部产品对标与补充项

对标对象：SAP S/4HANA RAP（behavior definition）、Salesforce 元数据平台（Metadata API）、ServiceNow（State Model / ACL / Business Rule）、Microsoft Dynamics 365（State + State Reason 框架）。

### 9.1 对标结论

| 机制 | 头部产品做法 | 我们的现状 | 结论 |
|---|---|---|---|
| 状态门控放置位置 | ServiceNow 明确规定：**transition 条件属于状态模型，禁止写在 Business Rule 里** | `transitions` 只校验 from/action，字段级条件散落在服务代码 | 方向一致，需把条件声明化（P3-3 升级为 P4 必做） |
| 校验与派生分离 | RAP：`validations` 只报错不改数据，`determinations` 只派生不拒绝 | `extra_fields` 混合了「派生」与「随动作写入」 | 建议拆成两类声明 |
| 状态原因 | D365：`State + State Reason + ReadOnly` 三元组；原因必填可配置 | 只有状态，原因在 `remark` 自由文本 | 值得补：`reason_codes` / `reason_required` |
| 乐观锁 | RAP eTag：每次更新带版本，冲突即拒绝 | `bo_framework` 路径已有 `LockInterceptor`（`version` 字段，乐观/悲观）；状态动作此前只按状态列 CAS | P4-5a 已补：状态动作按声明 `concurrency` 带版本 CAS（复用 `version` 字段），冲突 412 / 缺版本 428 |
| 字段级历史 | Salesforce：字段级 `trackHistory` 开关 | `audit_aspect` 只记单据级变更 | 值得补：`tracked_fields` |
| 类型/变体 | Salesforce record types；D365 entity 自定义状态迁移集合；ServiceNow 表继承（task → incident） | 单一状态机，无变体；无 BO 继承 | 中期补 `applies_when` 与 `extends` |
| 权限 | ServiceNow ACL（资源 × 操作 × 条件）；RAP authorization | `permission` + `org_scope` 已有，但条件在代码里 | 补声明式条件（与门控同源） |
| UI 副作用 | RAP `@Common.SideEffects`；D365 business events | 无声明，靠前端自行刷新 | P4-5a 已补：`action_runtime[].ui_hints`（`refresh` / `toast`），成功回执注入；不复用 `side_effects`（已被业务副作用占用） |
| 试运行 | SAP 测试运行 / NetSuite 预览 | 无 | 低成本高价值：`dry_run` 返回执行计划 |
| 元数据部署 | Salesforce Metadata API / NetSuite SDF：声明可打包、可版本化、可回滚 | 只有 `schema_version.json` | 中期：`declaration_version` + 迁移脚本注册表 |

### 9.2 补充项（按优先级）

| # | 补充项 | 设计要点 | 优先级 | 落点 |
|---|---|---|---|---|
| T1 | 状态原因码 | `transitions[].reason_codes: [...]`、`reason_required: true`；`apply_state` 校验 `reason_code` 必填且在取值域内（P4-2 已执行校验；写审计留待 P4-3 字段级历史） | 高（成本低） | P4-2 |
| T2 | 声明式门控 | 已落地为结构化条件列表 `transitions[].gate: [{field, op, value}]`（eq/ne/in/not_in/is_null/not_null 合取），比字符串表达式更易静态校验且无 eval 注入面；原文的 `condition: "..."` 字符串形式不采用 | 高 | P3-3 → P4-2 |
| T3 | validations / determinations 分离 | `validations:` 拒绝型；`determinations:` 派生字段（如 `amount = qty * price`），执行器内按序、只读 pending 数据 | 中 | P4-3 |
| T4 | 状态动作乐观锁 | 不新增列：复用 `document.version_field`（默认 `version`），对象顶层 `concurrency: {field?, strategy, required}` 声明式开启；`apply_state` / `TransitionService` 带 `expected_version` 做 CAS，冲突 412 / 缺版本 428；缺省关闭保证存量零变化（P4-5a 已落地） | 中 | P4-5a |
| T5 | 字段级历史 | `audit.tracked_fields`；写入 `field_history`（对象/记录/字段/前后值/操作人） | 中 | P4-5 |
| T6 | 状态机变体 / 继承 | `transitions[].applies_when: "order_type == 'service'"`；`extends: task` 继承公共边 | 低（先评审） | P4-5 |
| T7 | 试运行 | `apply_state(..., dry_run=True)` 返回 `{from, to, extra_fields, effects}`，不落库；供 UI 确认与一致性测试使用 | 高（成本低） | P4-2 |
| T8 | 声明版本与迁移 | 已落地：`meta/migrations/registry.yaml` 登记每个对象的 transitions 语义指纹与 `declaration_version`（`migration_registry.py --check/--register`）；`deprecated_from` + `deprecated_until` 宽限期在 `transition_engine` 静态校验（期内 WARN / 到期 ERROR），`meta/migrations/` 作为在途数据迁移登记位置 | 中 | P4-4 |
| T9 | UI 副作用 | 已落地为 `action_runtime[].ui_hints`：`refresh: [header\|lines\|list\|detail\|tasks]`、`toast`（≤100 字）；成功回执 `data.ui_hints`，失败不注入；未声明不新增键（P4-5a 已落地） | 低 | P4-5a |

### 9.3 反向教训（避免照搬）

- **Odoo 演化**：早期声明式 workflow 最终被移除，复杂流程回到代码。结论：只把**状态、门控、原因、副作用**声明化；任何含算法或跨对象的流程继续写 handler，并在 `action_runtime.reason` 中说明。
- **Salesforce 校验规则**在数据加载/集成场景经常被绕过（需 `bypass` 开关）。结论：门控必须在**执行入口**（`apply_state`）强制，而不是只在 UI 层。
- **D365 的 Reason 字段**如果不做枚举约束会退化为自由文本。结论：T1 必须配 `reason_codes` 白名单，禁止空实现。

---

## 10. 进展台账

| 批次 | 状态 | 说明 |
|---|---|---|
| P4-0 | 已完成 | `bo_error.py`（BoDomainError）、`state_action.py`（apply_state：读状态→guard→CAS→effects→error_factory，支持 dry_run，兼容 DataSource/裸连接）、`TransitionService.apply` 拒绝与声明不一致的显式 to_state 已完成，`test_state_action.py` 6 项用例通过；7 处 `_apply_status` / `_apply_transition` 包装全部改为委托 `apply_state`（supplier_negotiation / quality_inspection / consignment_settlement / customer_invoice / inventory_count / work_order / transfer_order），调用点不再传 `to_state`；`platform_check --strict` error 0 |
| P4-1 | 已完成 | 新增 `meta_repository.py`（`fetch` / `insert` / `update_allowed` / `query`；表名、列白名单、租户列全部取自 YAML，字段 id 与物理列名双向归一，未声明列报错，系统列白名单，`tenant_sql_guard` 自动追加租户谓词；兼容 DataSource 与裸连接）；三个试点服务改为仓储读写（`delivery_discrepancy_confirm` / `supplier_response_service` / `purchase_contract_invoice_action`），表头状态同步切到 `apply_state`；新增 `test_meta_repository.py` 6 项用例（表/列解析、租户注入与过滤、列白名单）；补齐 `MemDS.get_table_columns` 并恢复 `_insert_lines` 的 `match_status` / `link_original` 契约，81 项相关测试全绿 |
| P4-2 | 已完成 | 已落地：① G4 声明扩展——`transition_engine` 接受 `extra_fields` / `reason_codes` / `reason_required` / `gate`（受限条件列表，仅 eq/ne/in/not_in/is_null/not_null），加载期校验字段与 effect 取值域；② `meta/config/effects.yaml` 声明 `event/audit/doc_flow/numbering` 并带 `implemented/enforced` 两列，新增 `effects_loader`；③ 新增 `generic_action.py` 通用执行器（解析 ID → 读状态 → `apply_state` → 返回 kernel 回执），`action_runtime` 允许省略 `handler`（带 handler 需 `reason`，当前 WARN，P4-3 升 ERROR），`platform_check` 校验「无 handler 必须命中 transitions」；④ T1/T2/T7 在 `apply_state` 强制执行（原因码必填/取值域、声明式 gate、dry_run 返回计划且不落库不执行 effects）。新增 4 个测试文件相关 47 项全绿，`platform_check --strict` error 0。⑤ 收口（P4-4 后）：通用执行器补幂等 no-op（当前态已是声明目标时按成功返回，审批任务重试不报错）；`service_request.approve/reject`、`requisition.approve/reject` 4 条 handler 删除并交通用执行器，`demand_entry_decision.py` 及其基线行、对应 handler 用例一并移除；`test_generic_action` 新增幂等用例，声明测试跳过无 handler 条目。**偏差**：`purchase_contract_schedule` / `delivery` / `handling_unit` 三个试点对象当前仍无 `action_runtime` handler（动作由服务方法暴露），且其迁移均带领域副作用（里程碑事实、事务流水、建发票），删除会改变行为，维持现状 |
| P4-3 | 已完成 | ① G5：新增 `meta/tools/scaffold_bo.py`，按已有 YAML 生成服务层（事务 + `apply_state` + `BoDomainError` 子类，每个声明动作一个方法）与一致性测试；复杂动作用 `--complex-actions` 生成 handler 骨架并打印 `action_runtime` 片段（不擅自改 YAML）。用临时演示 BO 验证：生成物可编译、单动作服务 ≤45 行、无手写状态写入代码；② G6：新增 `meta/config/bo_capabilities.yaml`（6 类 taxonomy + 能力矩阵 + 5 条约束）与 `meta/core/bo_capabilities.py`（未知能力列/约束键加载期报错）；`platform_check` 新增 `taxonomy` / `errors` 两个 ERROR 级机制，`validate_schema`、rules↔transitions 差异、handler 缺 `reason` 统一升为 ERROR；新增 `meta/core/error_mapping.py`（错误码→HTTP 状态，AST 扫描服务侧错误码，覆盖率 100%）；③ 新增 `meta/tools/transition_conformance.py`：按 `transitions` 生成成功边/非边并用内存 SQLite `dry_run` 执行，当前 71 个对象 / 0 失败；④ T3：`transition_engine` 新增 `validations`（拒绝型，支持 gt/gte/lt/lte）与 `determinations`（copy/add/sub/mul/div 派生），`apply_state` 先派生后校验、失败码 `E_VALIDATION_FAILED` / `E_DETERMINATION_FAILED`，dry_run 返回派生结果。**偏差**：存量违规 149 条（116 条 handler 缺 reason + 33 条 taxonomy）进入 `meta/config/platform_baseline.json` 基线，命中降级 WARN，新增对象/条目仍 ERROR；演示 BO 放在测试临时目录而非 `meta/schemas`，避免为演示对象引入建表/种子副作用 |
| P4-4 | 已完成 | ① 文档索引：`docs/README.md` 补 P3/P4 spec 条目并刷新计数；② T8 声明版本：`transition_engine` 新增 `deprecated_from` / `deprecated_until`（宽限期内 platform_check 报 WARN，到期或未配对被 `validate_schema` 判 ERROR），新增 `deprecation_notices` 辅助；③ 迁移注册表：新增 `meta/tools/migration_registry.py` 与 `meta/migrations/registry.yaml`（71 个对象登记 transitions 语义指纹 + `declaration_version`），`--check` 发现指纹漂移即要求评估在途数据并 bump 版本，`--register` 自动递增；④ 新增 `test_migration_registry.py` 9 项用例（指纹稳定/变更、登记回环、漂移检测、宽限期/到期/子集/配对约束） |
| P4-5a | 已完成 | T4 / T9 实施结果见 §11（2026-11-23） |

---

## 11. P4-5a 实现台账（2026-11-23）

### 11.1 T4 状态动作行版本 CAS

| 项 | 落地 |
|---|---|
| 声明 | 对象顶层 `concurrency: {field?, strategy, required}`；`field` 缺省取 `document.version_field`（默认 `version`），**不新增物理列** |
| 加载校验 | `meta/core/concurrency_policy.py`：未知键 / `strategy` 枚举 / `required` 布尔 / `strategy: none` 与 `required: true` 冲突 / 字段存在且类型 ∈ integer·int·bigint；`platform_check` 接入 `concurrency_policy.collect_errors()` |
| 执行 | `apply_state(..., expected_version=)` 与 `TransitionService.apply(..., expected_version=, version_column=)`：读状态时一并读版本列，写语句追加 `SET {col} = COALESCE({col}, 0) + 1`，CAS 条件追加 `AND {col} = ?`；成功回执带 `new_version` |
| 错误码 | 版本不匹配 `E_VERSION_CONFLICT` → HTTP 412；`required: true` 未传 `E_VERSION_REQUIRED` → HTTP 428；`dry_run` 跳过版本校验 |
| 试点 | `service_request` / `purchase_order` 开启 `strategy: optimistic`、`required: false` |
| 与既有机制边界 | 状态动作走 `apply_state`；普通字段更新仍由 `LockInterceptor`（`bo_framework` 路径）负责，不双实现 |
| 验收 | `test_concurrency_policy.py` 8 项 + `test_state_action.py` 新增 5 项 + `test_transition_service.py` / `test_error_mapping.py` 合计 33 项通过；`platform_check --strict` error 0 |

### 11.2 T9 UI 副作用声明

| 项 | 落地 |
|---|---|
| 声明 | `action_runtime[].ui_hints`：`refresh`（非空列表，取值 ⊆ `header/lines/list/detail/tasks`）与 `toast`（非空字符串且 ≤100 字）；仅允许这两个键，形状非法在加载期报 `DeclarationError` |
| 注入 | 声明存在时包装 handler（通用执行器与显式 handler 一致）：成功回执把 `ui_hints` 写入 `data`；`data` 为 `None` 时补 `{'ui_hints': ...}`；失败回执保持原样；未声明时不包装、不新增键 |
| 注册表 | `ui_hints` 不进入 `BoActionRegistry` 元数据（`register` 无该形参），只影响回执 |
| 试点 | `service_request.approve`（通用执行器）与 `purchase_order.approve`（显式 handler）均声明 `refresh: [header, list]` + `toast` |
| 验收 | `test_action_declaration.py` 新增 7 项（试点声明、成功注入、未声明回执形状不变、失败不注入、未知键 / 非法刷新面 / 超长 toast 拒绝），该文件 14 项全绿；`platform_check --strict` error 0 |

### 11.3 提交

| commit | 内容 |
|---|---|
| `cef3e7b7` | `concurrency_policy` 加载器 + `platform_check` 接入 + 8 项单测 |
| `1c205e80` | `apply_state` / `TransitionService` 版本 CAS + 412/428 映射 + 两对象声明 + 5 项单测 |
| `4f9c9a68` | `ui_hints` 声明校验 + 回执注入 + 双试点声明 + 7 项单测 |

### 11.4 未纳入 P4-5a

- T5 字段级历史：需 `field_history` DDL 与保留策略 → P4-5b，待评审。
- T6 状态机变体 / 继承：→ P4-5c，仅评估 `applies_when`，`extends` 不采用。
