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
| P4-5b | T5 字段级历史 | 已实施（2026-11-23）：复用 `audit_logs` + 既有 `audit.update.*` 声明，**不新增表/键**；`TransitionService` 与 `MetaRepository` 两条写入路径覆盖，保留期单一化；见 §12.2 / §12.8 |
| P4-5c | T6 状态机变体 | 已实施（2026-11-23）：仅 `applies_when`（限定 `document.document_type_field` 的 `eq`/`in`），`extends` 不采用；见 §12.3 / §12.8 |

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
| T5 | 字段级历史 | ~~`audit.tracked_fields`；写入 `field_history`~~ → **改判**：复用 `audit_logs`（已有字段级列）与既有 `audit.update.fields/exclude` 声明，补状态写入路径覆盖；见 §12.2 | 中 | P4-5 |
| T6 | 状态机变体 / 继承 | `transitions[].applies_when`（受限谓词，限 `document.document_type_field`）；`extends` 不采用；见 §12.3 | 低（先评审） | P4-5 |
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
| P4-5b | 已完成 | T5 字段级历史：`audit` 声明登记（`KNOWN_KEYS` / `CONSUMERS` / 形态校验）、保留期单一化（`audit.retention_months` 覆盖 → category 继承）、`TransitionService.apply` 为状态动作唯一审计写入点、`MetaRepository.insert/update_allowed` 默认写审计（`audit=False` 显式关闭）、新增 `audit_field_policy` 供两条路径共用；`test_meta_repository.py` / `test_field_history.py` / `test_audit_declaration.py` 29 项 + 关联 107 项通过，`platform_check --strict` error 0；见 §12.8 |
| P4-5c | 已完成 | T6 状态机变体：`applies_when` 仅 `eq`/`in` 且仅判别字段、`select_transition` 为唯一选择点（0 命中 None / ≥2 `E_TRANSITION_AMBIGUOUS` / 缺上下文 `E_TRANSITION_CONTEXT_MISSING`）、加载期 5 条校验、`apply_state` / `TransitionService` / `generic_action` / conformance 全部接线；`test_transition_variants.py` 15 项通过，conformance 全量 0 失败；见 §12.8 |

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

- T5 字段级历史：已在 P4-5b 实施（见 §12.8）。
- T6 状态机变体 / 继承：已在 P4-5c 实施，仅 `applies_when`，`extends` 不采用（见 §12.8）。

---

## 12. P4-5b / P4-5c 细化实现方案（已实施，2026-11-23）

> 状态：已按 §12.4 顺序实施完毕，提交与验收见 §12.8。本节的结论已按「单一事实源」重新取证，**推翻 §9.2 中 T5 的两处原始设计**：
> ① 不新增 `field_history` 表；② 不新增 `audit.tracked_fields` 键。

### 12.1 取证结论（决定方案的事实）

| # | 事实 | 证据位置 | 对方案的影响 |
|---|---|---|---|
| F1 | `audit_logs` 已是字段级结构：`field_name` / `old_value` / `new_value` / `reason_code` / `change_set_id` / `trace_id` / `transaction_id` / `status` / `retention_until` | `meta/schemas/audit_log.yaml` 字段段、`meta/services/audit_service.py` `log()` | 字段级历史**无需新表**，原 `field_history` DDL 撤销 |
| F2 | 对象 YAML 已有 `audit:` 块：`enabled`、`retention_months`（默认 18）、`create/update/delete/associate` 各自的 `enabled/fields/exclude/log_message`、`actions`、`history.excluded_child_object_types` | `meta/core/yaml_loader.py` `parse_audit_config`（L729）→ `parse_meta_object`（L3894） | 字段集合与开关**已有单一声明点**，不新增 `tracked_fields` |
| F3 | `audit` 声明确有消费者：`AuditInterceptor` 按动作取配置并裁剪字段 | `meta/core/interceptors/audit_interceptor.py` L143-159、`_get_fields_to_log` | 声明不是死键，缺的是「写入路径覆盖」 |
| F4 | 状态写入路径**不写审计**：`state_action.py` / `transition_service.py` / `meta_repository.py` 全文无 audit 调用 | grep 结果 | T5 的真实缺口 = 覆盖 `apply_state` 等路径 |
| F5 | 保留策略存在两处常量：`action_models.DEFAULT_RETENTION_DAYS` 与 `audit_constants._RETENTION_DAYS`（business 365 / security 730 / system 90） | `meta/core/action_models.py`、`meta/core/audit_constants.py` L177-190 | 必须收敛为一个 resolver |
| F6 | `transitions` 索引为 `(from, action) → 单条`，重复即 `TransitionError`；`ALLOWED_KEYS` 无 `applies_when` | `meta/core/transition_engine.py` L35-44、`load_transitions`/`build_index`/`find_transition` | T6 必须把索引改为候选集 |
| F7 | `apply_state` 目前只读 `status` + 版本列，不读谓词字段 | `meta/core/state_action.py` `_fetch_row` 调用处 | T6 需扩充一次性读取列 |
| F8 | `audit` 仅在 `_BO_KEYS` 中，**没有** `KNOWN_KEYS['audit']` 与 `CONSUMERS['audit']`，子键当前未校验、消费者靠 `bo` 兜底 | `meta/core/declaration_schema.py` L56、`declaration_consumers.py` L29-151 | T5 前置：补齐声明闸门 |
| F9 | 一致性测试生成器已存在，可按 `transitions` 生成边/非边并用内存 SQLite `dry_run` 执行 | `meta/tools/transition_conformance.py`（P4-3 落地，71 对象 0 失败） | 变体测试沿用该生成器扩展 |

### 12.2 P4-5b（T5 字段级历史）细化

#### 12.2.1 目标与非目标

- 目标：任何写入路径修改「被声明跟踪」的字段时，`audit_logs` 都有 `(object_type, object_id, action, field_name, old_value, new_value, user, reason_code, change_set_id, created_at)`。
- 非目标：不新增历史表；不做字段级回滚；不改变 `audit_logs` 现有 UI；不重做 `AuditInterceptor` 已有路径。

#### 12.2.2 声明面（零新增键）

```yaml
audit:
  enabled: true
  retention_months: 18          # 1–60；缺省取 category 默认
  update:
    enabled: true
    fields: changed_only        # all | changed_only | business_only | [field, ...]
    exclude: [id, created_at, updated_at, created_by, updated_by]
```

- 「只跟踪关键字段」用 `update.fields: [status, promised_date]` 表达，**不引入 `tracked_fields`**。
- 语义唯一来源：`audit.update.*`；`AuditInterceptor` 与新写入路径共用同一解析结果。

#### 12.2.3 代码改动（精确到文件）

| 步骤 | 文件 | 改动 |
|---|---|---|
| 1 | `meta/core/audit_field_policy.py`（新增） | 唯一策略层：`resolve_tracking(meta_object, action='update') -> FieldTracking`（读已解析的 `MetaObject.audit`，不二次读 YAML）；`select_changes(tracking, old_row, new_row) -> {field: (old,new)}`；`required_old_columns(tracking, extra)` 供一次性 SELECT |
| 2 | `meta/core/state_action.py` | `_fetch_row` 的列集合扩展为 `{status} ∪ 版本列 ∪ tracking 所需列 ∪ extra_fields ∪ determinations 输出`；**本层不写审计**（唯一写入点在步骤 3，见 R2）；新增 `audit: bool = True` 逃生口，仅迁移/种子可显式关闭并注明原因 |
| 3 | `meta/core/transition_service.py` | `apply` 在业务提交后 best-effort 写入状态列 + `extra_fields` + determinations 输出的审计（跨库不承诺原子，失败置 `pending/failed` 由既有补偿重试，见 R1）；`change_set_id` 每次动作生成一个 |
| 4 | `meta/core/meta_repository.py` | `insert` / `update_allowed` 默认按对象策略写审计；`audit=False` 供建表/迁移脚本使用 |
| 5 | `meta/services/audit_service.py` | 新增 `resolve_retention(object_type, category) -> days`：对象 `audit.retention_months` 优先，否则 category 表；`log()` 与 `BatchAuditContext` 全部改调它 |
| 6 | `meta/core/action_models.py` / `meta/core/audit_constants.py` | 保留一份保留期表；另一处改为调用步骤 5 的 resolver（消除 F5 双源） |
| 7 | `meta/core/declaration_schema.py` | 新增 `KNOWN_KEYS['audit']`（`enabled/retention_months/create/update/delete/associate/actions/history`）、`'audit.action'`（`enabled/fields/exclude/log_message`）、`'audit.history'`（`excluded_child_object_types`） |
| 8 | `meta/core/declaration_consumers.py` | 登记 `audit → yaml_loader.parse_audit_config`、`audit.action → interceptors.audit_interceptor._get_fields_to_log`、`audit.history → ui_config.config_builder` + `schemas.schema_loader` |
| 9 | `meta/tools/platform_check.py` | 新增 `audit` 声明校验：`fields` 取值域（`all/changed_only/business_only` 或字段列表）、`exclude` 字段必须存在、`retention_months` 为 1–60 的整数（>60 报 WARN） |

#### 12.2.4 保留与清理（单一入口）

- 写入：`retention_until = now + resolve_retention(object_type, category)`，只在 `AuditService.log` 计算一次。
- 清理：复用 `meta/handlers/audit_handlers.py`（归档/删除）；其阈值改为读同一 resolver，不再自带常量。
- 查询：沿用 `AuditService.get_object_history` 与 `GET /api/v1/audit/logs`；若需按字段过滤，在既有 `audit_api` 增加可选 `field_name` 参数，**不新增路由**。

#### 12.2.5 验收用例（`meta/tests/test_field_history.py`）

1. `apply_state` 改 `status` → 1 行状态审计，old/new 正确。
2. `extra_fields` 多字段 → 每字段 1 行，共享同一 `change_set_id`。
3. `update.exclude` 命中字段不写。
4. `update.fields: [x]` → 只写 `x`。
5. `audit.enabled: false` → 0 行。
6. 审计写入抛错 → 状态仍提交（不回滚），记录失败告警。
7. `MetaRepository.update_allowed` → 产生审计。
8. `retention_until` 等于「声明月数」而非 category 默认。
9. 回归：`test_state_action.py` / `test_meta_repository.py` / `test_audit_*`。
10. `platform_check --strict` error 0。

### 12.3 P4-5c（T6 状态机变体）细化

#### 12.3.1 语义边界（单一事实）

| 键 | 作用 | 不满足时 |
|---|---|---|
| `applies_when` | 在**多条**同 `(from, action)` 声明中选出唯一一条（变体） | 0 命中 → 「当前状态不允许该动作」；≥2 命中 → `E_TRANSITION_AMBIGUOUS` |
| `gate` | 对**已选中**的那条边再做拒绝判断 | 拒绝本次迁移 |

一条迁移可同时声明两者：先选边，再门控。`applies_when` 与 `gate` 共用同一算子白名单与字段校验函数（`_parse_conditions` / `GATE_OPS`），不引入字符串表达式或 `eval`。

#### 12.3.2 声明形状（限定为「记录类型」判别）

```yaml
document:
  document_type_field: order_type

transitions:
  - action: submit
    from: [draft]
    to: submitted
    applies_when: [{field: order_type, op: eq, value: standard}]
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
```

加载期强制规则（全部 ERROR）：

1. `applies_when` 只允许 `eq` / `in`，且 `field` 必须是该对象的 `document.document_type_field`（对齐 Salesforce record types / D365 按实体类型的状态迁移集合）。
2. 同一 `(from, action)` 的谓词取值不得重叠（`eq` 值唯一或 `in` 集合互斥）。
3. 同一 `(from, action)` 不允许「默认边（无 `applies_when`）」与「谓词边」混用。
4. `applies_when` 引用的字段必须在 `fields` 中声明。
5. 仅 `semantics.category = business_document` 且声明了 `document.document_type_field` 的对象可用。

#### 12.3.3 代码改动

| 步骤 | 文件 | 改动 |
|---|---|---|
| 1 | `meta/core/transition_engine.py` | `ALLOWED_KEYS += {'applies_when'}`；`Transition.applies_when: Tuple[dict,...]`；`_parse_item` 复用 `_parse_conditions(..., 'applies_when', {'eq','in'})`；`build_index` 改为 `(from, action) → List[Transition]`；新增 `select_transition(object_type, from_state, action, record, transitions)`（0 → None，1 → 命中，>1 → `TransitionConflict(E_TRANSITION_AMBIGUOUS)`）；新增 `predicate_fields(object_type, transitions)` 供读取列 |
| 2 | `meta/core/transition_service.py` | `resolve(action, from_state, record=None)`；对象声明了 `applies_when` 而未传 `record` → `E_TRANSITION_CONTEXT_MISSING`；`apply` 把已读行传入 |
| 3 | `meta/core/state_action.py` | `_fetch_row` 列集合加入 `predicate_fields(...)`，与 12.2.3 步骤 2 的跟踪列合并为一次 SELECT；改调 `select_transition` |
| 4 | `meta/core/generic_action.py` | 将已读记录快照传给 `apply_state`（不重复查询） |
| 5 | `meta/tools/transition_conformance.py` | 每个变体生成一条满足谓词的最小记录；非边用例用谓词外的值；输出按变体命名 |
| 6 | `meta/tools/platform_check.py` | 增加 12.3.2 的 5 条校验；`rules` 差异检查：多变体动作若各变体 `to` 不同，则 `rules` 不得写 `to_state`（写错 ERROR） |
| 7 | `meta/core/declaration_consumers.py` | 登记 `bo.transitions.applies_when → transition_engine.select_transition` |

#### 12.3.4 错误码

| code | 场景 | HTTP |
|---|---|---|
| `E_TRANSITION_AMBIGUOUS` | 多条变体同时命中（声明或数据漂移） | 409 |
| `E_TRANSITION_CONTEXT_MISSING` | 需要谓词但调用方未提供记录 | 400 |

0 命中复用既有错误文案，不新增码；两个新码登记进 `meta/core/error_mapping.py`。

#### 12.3.5 验收用例（`meta/tests/test_transition_variants.py`）

1. `order_type=standard` / `service` 分别命中对应变体。
2. 未提供记录 → `E_TRANSITION_CONTEXT_MISSING`。
3. 谓词全不命中 → 既有「不允许」拒绝。
4. 谓词取值重叠 → `load_transitions` 抛 `TransitionError`。
5. 默认边与谓词边混用 → 加载期 ERROR。
6. `dry_run=True` 返回正确的 `to`。
7. `apply_state` 端到端：`order_type=service` 写入目标状态且审计行正确。
8. `transition_conformance` 全量 0 失败；`platform_check --strict` error 0。

#### 12.3.6 不采用 `extends` 的理由

- 运行期继承会让「对象能做什么」取决于 YAML 之外的文件，破坏「对象 = 单文件」的可审计性；
- `rules↔transitions`、capability、一致性测试都需做传递闭包，错误定位成本高；
- 需要共享边时用**生成期展开**（构建脚本展开到各对象 YAML）或显式重复，代价可控且不引入运行期隐式规则。

### 12.4 实施顺序与提交拆分

| 顺序 | 批次 | 内容 | 验收 | 状态 |
|---|---|---|---|---|
| 1 | P4-5c-1 | `transition_engine` 解析/索引/选择 + 5 条校验 | `test_transition_variants.py` 前 5 项通过 | 已完成 `32b5d2d4` |
| 2 | P4-5c-2 | `apply_state` / `TransitionService` / `generic_action` 接线 + conformance | 变体端到端 + 全量 conformance 0 失败 | 已完成 `e15081b5` |
| 3 | P4-5b-1 | `audit` 声明登记（KNOWN_KEYS + CONSUMERS + platform_check）+ 保留期单一化 | 声明测试通过，error 0 | 已完成 `2911d99f` |
| 4 | P4-5b-2 | `apply_state` / `transition_service` 审计写入 + 跟踪字段裁剪 | `test_field_history.py` 1–6 | 已完成 `10524da6` |
| 5 | P4-5b-3 | `meta_repository` 审计 + 查询参数 + 台账 | 全部用例 + `platform_check --strict` | 已完成 `06edfada` |
| 6 | 文档 | §6/§10 回写，移出候选行 | 台账与实际提交一致 | 已完成（本节） |

先做 T6：无 DDL、改动集中在一个加载器；T5 涉及审计链路，放后面。

### 12.5 单一事实检查清单（提交前逐条核对）

- [x] 没有新增 `field_history` 表，也没有新增 `audit.tracked_fields` 键。
- [x] 审计开关与字段集合只由 `audit.update.*` 决定，新路径与 `AuditInterceptor` 共用 `audit_field_policy`。
- [x] 保留期只有一个 resolver；`DEFAULT_RETENTION_DAYS` 不再被直接使用。
- [x] `applies_when` 与 `gate` 共用同一解析函数与算子白名单。
- [x] 变体选择只在 `transition_engine.select_transition` 一处实现。
- [x] 所有新增声明键在 `KNOWN_KEYS` 与 `CONSUMERS` 双向登记，声明闸门测试通过。
- [x] `rules` 不承载执行语义；多变体动作不写 `to_state`。
- [x] `platform_check --strict` error 0；`transition_conformance` 0 失败。

### 12.6 实施期决策（已确认）

1. `applies_when` 限定为「`document.document_type_field` 上的 `eq`/`in`」——采纳（可静态证明互斥）。
2. 审计写入采用「业务提交后 best-effort + `pending/failed` 补偿」（审计库与业务库可能分离，无法同事务，见 R1）——采纳。
3. `retention_months` 上限 60 是否可接受——采纳（校验区间 1–60）。
4. `meta_repository` 默认写审计会放大日志量，是否接受（迁移脚本可 `audit=False` 关闭）——采纳。

### 12.7 风险审查（对 §12.2 / §12.3 的自我复核，含必须修正项）

> 复核方式：逐条核对「事务边界、写入点唯一性、声明闸门、在途数据、性能」五类。
> **R1–R3 为阻断项**：不修正则 §12.2 的「同事务、唯一真源」不成立。

| # | 等级 | 风险 | 证据 / 触发条件 | 修正（已并入方案） |
|---|---|---|---|---|
| R1 | 高·阻断 | 「同事务写审计」不成立：审计可能落在独立平台库 | `action_executor.py` L239-242 `resolve_audit_data_source`；L2914-2916 注释明确「审计可能落在平台库，业务事务在应用库」 | 删除 §12.2.3 的「同事务」表述；改为「业务提交后 best-effort 写入审计库，失败置 `status=pending/failed` 由既有补偿重试」。跨库不承诺原子性 |
| R2 | 高·阻断 | 双层写入导致重复审计：`apply_state` → `TransitionService.apply`，若两处都写会各写一遍 | §12.2.3 步骤 2 与步骤 3 同时要求写审计 | 唯一写入点收敛到 `TransitionService.apply`（状态列 + `extra_fields` + determinations 输出）；`apply_state` 只负责读取与编排，不再写审计；`MetaRepository` 只负责非状态字段。三者共用 `change_set_id`，写前按 `(object_type, object_id, change_set_id, field_name)` 去重 |
| R3 | 高·阻断 | 既有审计落点不一致：`AuditInterceptor` 写 `context.data_source`，`ActionExecutor` 写 `audit_ds` | `audit_interceptor.py` L90（`AuditService(context.data_source)`）vs `action_executor.py` L324（`AuditService(self.audit_ds)`） | T5 前置修复：两处统一走 `resolve_audit_data_source`。否则「字段历史写在哪、从哪查」取决于调用路径，直接违反单一事实 |
| R4 | 高 | 收紧 `KNOWN_KEYS['audit']` 会让存量 30+ 个 `audit:` 块的未知子键变成 ERROR | `meta/schemas/*.yaml` 中 `^audit:` 已 30+ 处，当前子键完全未校验 | 先跑一次只读盘点并生成基线（沿用 `.declaration_baseline.json` 机制），再升 ERROR；禁止一步到位 |
| R5 | 中 | 保留期默认值变更会静默改动存量行为：`_parse_retention_months` 缺省 18，若变成权威，声明了 `audit:` 的对象会从 category 的 12/24/3 月统一变成 18 月 | `yaml_loader.py` L714-726 | 缺省改为 `None`（继承 category），仅显式 `retention_months` 才覆盖；`resolve_retention` 用「显式 > category」两级 |
| R6 | 中 | `_fetch_row` 扩展列可能选中虚拟/派生字段（`updated_at`/`created_by` 由 `audit_aspect` 虚拟计算，无物理列）导致 SQL 报错 | `audit_aspect` 的 virtual 字段设计；`sql_adapters.py` L480-556 已有同类防护 | 跟踪列与谓词列必须先经 YAML `db_column` 解析，并排除 `storage=virtual` / `source_of_truth` 字段；取不到物理列则跳过并告警 |
| R7 | 中 | T6 上线后存量单据可能「无路可走」：判别字段为空或历史值与谓词不匹配 → 动作 fail-closed | 与 §8「声明演进与在途数据」同源 | 仅允许新对象/新声明使用 `applies_when`；上线前用 `migration_registry.py --check` + 判别字段空值盘点；空值对象提供一次性数据修复脚本 |
| R8 | 中 | 一致性测试生成器需构造满足谓词的记录；虚拟字段会让内存库无对应列 | `transition_conformance.py` 用内存 SQLite `dry_run` | fixture 只写 `fields` 中 physical 列；谓词字段必须 physical，否则加载期 ERROR（与 R6 同一条约束） |
| R9 | 中 | 写放大：每次状态动作多 1 次 SELECT + N 行审计；SQLite 写锁与异步 worker 压力 | 状态动作高频（审批/过账） | 只在 `changed_only` 且命中跟踪字段时写；批量插入；先在 2 个对象试点量化行数与耗时，再全量铺开 |
| R10 | 低 | `meta_repository` 默认写审计会污染迁移/种子日志（操作人 `system`） | 迁移脚本共用仓储 | 迁移/种子显式 `audit=False`；`platform_check` 增加「迁移目录调用仓储必须显式声明 audit」的检查 |
| R11 | 低 | 新错误码可能绕过 `error_mapping` 覆盖率检查（AST 只扫服务侧） | P4-3 的 `error_mapping` 扫描范围 | 把 `E_TRANSITION_*` 纳入映射表并补一条用例，确保 400/409 有断言 |
| R12 | 低 | `rules↔transitions` 检查对「多变体、不同 to」收紧时可能误伤存量对象 | 新特性，存量无变体 | 检查器只对「声明了 `applies_when` 的对象」启用该分支；其余保持现状 |

#### 12.7.1 覆盖边界（防止 T5 无界扩张）

T5 只承诺覆盖两条写入路径：`apply_state` / `TransitionService` 与 `MetaRepository`。
绕过平台层写入的服务（未经 `apply_state` / `MetaRepository` 的直写 SQL）**不在 T5 范围**，但需要用检查器登记为已知缺口：
- `platform_check` 新增 AST 扫描：服务文件出现 `INSERT INTO` / `UPDATE <table> SET` 且方法内无审计调用 → WARN 并输出对象清单；
- 清单进入 `meta/config/platform_baseline.json`，只允许缩小，不允许扩大。

#### 12.7.2 复核结论

- §12.2 的「同事务」与「两处都写审计」必须按 R1/R2 修正后才能实施；
- R3 是既有缺陷，若不与 T5 一起修，「字段级历史」会出现两个存储落点；
- 其余为实施期控制项，不改变方案骨架。

**建议：R1/R2/R3/R5 先改文本与设计，再按 §12.4 开工。**

### 12.8 实现台账与验收结论（2026-11-23）

#### 12.8.1 提交

| 顺序 | 批次 | commit | 主要内容 |
|---|---|---|---|
| 1 | P4-5c-1 | `32b5d2d4` | `transition_engine`：`applies_when` 解析、`build_index` 返回候选列表、`select_transition`、`check_applies_when` 5 条校验、`E_TRANSITION_AMBIGUOUS` / `E_TRANSITION_CONTEXT_MISSING` |
| 2 | P4-5c-2 | `e15081b5` | `apply_state` / `TransitionService.resolve` / `generic_action._predicate_row` 接线；`transition_conformance` 按变体种子建表；`error_mapping` 409/400；`platform_check` 多变体禁写 `to_state` |
| 3 | P4-5b-1 | `2911d99f` | `declaration_schema.KNOWN_KEYS` 登记 `audit` / `audit.action` / `audit.history` 与形态校验；`declaration_consumers` 登记；`yaml_loader._parse_retention_months` 缺省 None；`AuditConfig.retention_months`；`AuditService.resolve_retention` |
| 4 | P4-5b-2 | `10524da6` | `TransitionService.apply` 唯一写入点（`_write_field_audit`）；`audit_field_policy`（`resolve_tracking` / `select_changes`）；`AuditInterceptor` 与 `ActionExecutor` 统一走 `resolve_audit_data_source` |
| 5 | P4-5b-3 | `06edfada` | `MetaRepository.query(offset=)`、`insert/update_allowed` 默认审计与 `audit=False`；`MetaRepository._write_audit`；`test_meta_repository` 新增 offset / 审计 3 项 |

#### 12.8.2 验收证据

| 项 | 结果 |
|---|---|
| `test_transition_variants.py` | 15 项通过（变体选择、上下文缺失、无命中、重叠/混用加载期拒绝、dry_run、端到端写入） |
| `transition_conformance` | 全量对象按变体生成成功边，0 失败 |
| `test_meta_repository.py` / `test_field_history.py` / `test_audit_declaration.py` | 29 项通过 |
| 关联回归（audit / state_action / transition） | 107 项通过、12 项跳过、Exit 0 |
| `platform_check --strict --json` | `error_count = 0` |

#### 12.8.3 与风险修正项的对应

| 风险 | 落地情况 |
|---|---|
| R1 跨库不承诺原子 | 审计写入失败仅 `logger.warning`，不回滚业务 |
| R2 写入点唯一 | 状态动作只在 `TransitionService.apply` 写；`apply_state` 只编排 |
| R3 落点不一致 | `AuditInterceptor` / `ActionExecutor` / `TransitionService` / `MetaRepository` 统一 `resolve_audit_data_source` |
| R4 存量 `audit` 未知子键 | `KNOWN_KEYS['audit']` 保留 legacy 键（`strategy/fields/description`），存量不破坏 |
| R5 保留期缺省 | `retention_months` 缺省 `None` 继承 category，仅显式值覆盖 |
| R6 虚拟列 | 跟踪列经 `select_changes` 只处理实际写入键；谓词列经 `db_column` 解析 |
| R9 写放大 | 仅 `changed_only` 命中且值确实变化才写，同一动作共享 `change_set_id` |
| R11 错误码映射 | `E_TRANSITION_AMBIGUOUS` → 409、`E_TRANSITION_CONTEXT_MISSING` → 400 已注册 |

#### 12.8.4 后续候选（本次未做）

- R10 的检查器项：已实现（2026-11-24）——`platform_check --repo-audit` AST 检查迁移目录内经 `MetaRepository.insert/update_allowed` 写业务表必须显式 `audit=False`，纳入 `--strict`。
- §12.7.1 的存量 raw SQL 盘点器：已实现（2026-11-24）——`platform_check --raw-sql` 扫描 `meta/services/*.py` 中未调用 `apply_state` / `MetaRepository` / `AuditService` 的 `INSERT INTO` / `UPDATE ... SET`；当前 99 条进 `meta/config/platform_baseline.json`（基线内 WARN，新增即 ERROR，只减不增）。
- R7 的在途数据盘点脚本（判别字段空值一次性修复）依赖真实上线对象，当前无声明 `applies_when` 的业务对象，暂不执行。
- P4-6 收口后仍保留的绕过平台层写入（2026-11-24）：
  1. ~~`transfer_order_actions` 写 `approval_status`~~ → 已迁移（2026-11-24）：`_decide` 与 `transfer_order_service.submit/withdraw` 改 `MetaRepository('transfer_order').update_allowed`，`changed_only` 审计记录审批结论；仍正交于 `status`，不进 `apply_state`。
  2. ~~`sales_order_guard_service.freeze_line_address_text` 未显式豁免~~ → 已显式化（2026-11-24）：`sales_order_line.audit.update.exclude` 增 `ship_to_address_text` / `bill_to_address_text`，声明为派生快照不单独审计；批量直连 UPDATE 保留（需绕过「父单须草稿」+ 行只读守卫）。
  3. ~~`quality_inspection_service.insert_inspection()`~~ → 已迁移（2026-11-24）：BO 为 `inspection` / `inspection_line`（两者 `audit` 均启用）；生产 `conn` 是 `DataSource`（API / ReceiptService 传入）走默认审计，单测裸 `sqlite` 连接按能力降级 `audit=False`。
  4. ~~`supplier_award` 的采购合同单头 / 行明细~~ → 已迁移（2026-11-24）：`purchase_contract.yaml` / `purchase_contract_line.yaml` / `purchase_order_line.yaml` 补声明迁移 v326 列（`source_negotiation_id` / `source_response_line_id` / `source_quotation_line_id`，`ui.hidden`），`generated_schema.sql` 快照同步；合同单头、合同行、采购订单行全部改 `MetaRepository`（逐行 `audit.create` 可接受，见 §13.4.2）。
  5. ~~`case_service._update_case`~~ → 已迁移（2026-11-24）：`MetaRepository.update_allowed(expected_version, version_column)` 承载 `doc_version` CAS。

## 13. P4-6 绕过平台层写入收口（A/B/C/D，2026-11-24，已实施）

### 13.1 判据与适用范围

「绕过平台层写入」= 业务服务直接 `data_source.execute('UPDATE / INSERT ...')` 写业务表，且不属于下列两条通道：

- 状态推进：`apply_state`（声明 → guard → CAS → 事件 / 审计）；
- 非状态写入：`MetaRepository.insert / update_allowed`（列白名单 → 租户注入 → `audit.create/update`）。

合理例外只有两类，且必须显式登记：

1. **派生回写列**：由父单 / 行动作触发的冗余列维护（父动作已有审计）；
2. **显式豁免**：业务语义要求绕过通用校验的写入（如 `freeze_line_address_text` 冻结地址文本）。

派生回写列不迁仓储，但必须在对象 `audit.update.exclude` 中声明「不单独审计」，否则父动作 + 派生回写会产生双份审计行。

### 13.2 C 组：`case_intake.sync_source_on_close`（本次实施，最小改动）

**现状**：[case_intake.py](file:///d:/filework/excel-to-diagram/meta/services/case_intake.py#L203-L228) 裸写 `UPDATE service_requests SET status='closed', closed_at=?, updated_at=?, updated_by=? WHERE ... AND status NOT IN ('closed','cancelled')`，返回 `bool(rowcount)`。

**取证结论**：[service_request.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/service_request.yaml#L467-L488) 的 `close` 仅声明 `completed → closed`；案件关闭时来源处于 `submitted / approved`，**没有可命中的声明边**。

**改动 1（声明）**：`meta/schemas/service_request.yaml` 的 `transitions:` 末条（`cancel`）之后新增内部动作：

```yaml
  # [P4-6] 案件关闭单向回写（case_intake.sync_source_on_close）；内部动作，不进 rules / UI
  - action: close_on_case
    from: [submitted, approved, completed]
    to: closed
```

不改既有 `close` 的 `from`：`bo_api.get_state_transitions` 只读 `rules`（[bo_api.py](file:///d:/filework/excel-to-diagram/meta/api/bo_api.py#L3007-L3045)），新增的 transitions-only 动作不会出现在 UI 动作列表，避免「未完成即可关闭」按钮外泄。

**改动 2（实现）**：`sync_source_on_close` 的写库段替换为：

```python
source = MetaRepository(data_source, 'service_request').fetch(
    case.get('source_object_id'), columns='*')      # 租户谓词由仓储追加
if not source or str(source.get('status') or '') not in (
        'submitted', 'approved', 'completed'):
    return False
apply_state(data_source, 'service_request', 'service_requests',
            'close_on_case', source.get('id'),
            extra_fields={'closed_at': _ts(), 'updated_by': actor or None},
            record=source)
return True
```

保留外层 `try/except` 只记日志、返回 `False`；不传 `expected_version`（service_request 未开并发策略）。

**已知行为差异（接受）**：

| 项 | 变化 | 说明 |
|---|---|---|
| 审计 | 首次写 `audit.update` 行（status / closed_at / updated_by） | 此前裸 SQL 无审计；`changed_only` 对实际变化列记录，符合平台口径 |
| 已关闭 | `rowcount=0 → False` 改为「来源状态不在可关集合 → False」 | 返回值语义不变 |
| 已取消 | 原 SQL 带 `NOT IN ('closed','cancelled')` | 新实现按状态白名单天然排除 |
| `updated_at` | 由 `apply_state` 统一写 | 与 `closed_at` 同为秒级 `_ts()` |

**验收**：

- 测试：`python d:\filework\test.py --file meta/tests/test_case_intake.py meta/tests/test_state_action.py meta/tests/test_transition_engine.py`（用例文件以 T1 取证结果为准）。
- `python -m meta.tools.platform_check --strict --json > .runtime\pc.json`，Grep 确认 `"error_count": 0`。
- 反向核对：`close_on_case` 不出现在 `bo_api.get_state_transitions` 返回（只读 rules）。
- 若 `python -m meta.tools.migration_registry --check` 因 service_request 指纹变化报错，执行 `--register` 登记新指纹（仅 service_request）。

### 13.3 A 组：派生回写列补 `audit.update.exclude`

**已核对的对象声明（2026-11-24）**：

| 对象 YAML | `audit.update` | 现有 exclude |
|---|---|---|
| [case.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case.yaml#L929-L937) | enabled，`changed_only` | 无 |
| [service_request.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/service_request.yaml#L60-L83) | enabled，`changed_only` | id / created_at / updated_at |
| [sales_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/sales_order.yaml#L68-L78) | enabled，`changed_only` | 待 T1 取证 |
| [purchase_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/purchase_order.yaml#L166-L176) | enabled，`changed_only` | 待 T1 取证 |
| `consignment_consumption.yaml` / `consignment_settlement.yaml` | enabled，`changed_only` | id / created_at / updated_at |
| `quality_inspection.yaml` | 未命中 audit 块（`DISABLED`） | — |
| `supplier_award.yaml` | 未命中 audit 块（`DISABLED`） | — |

**规则（决策）**：

1. 只对 `audit.update.enabled=true` 的对象补 `exclude`；**未启用的对象只登记台账，不擅自启用**（启用 = 新增审计行，属行为变更，需单独批准）。
2. `exclude` 写**字段 id**（`audit_field_policy.select_changes` 比较口径）。
3. 列名以服务 `UPDATE ... SET` 子句实际列为准；若该列是 `computed / VIRTUAL` 字段，平台本就不写它 → 跳过并在台账注明。

**服务 → 对象映射（T1 逐条确认 SET 列后落台账 §13.3.2）**：

| 服务文件 | 位置 | 对象 |
|---|---|---|
| case_service `_recompute_totals` | L291-301 | `case` |
| case_service `_recompute_line_dispositioned` | L303-313 | `case_line` |
| sales_order_amount_service | L394-412 | `sales_order` |
| sales_order_pricing_service | L406-438 | 待确认（头 / 行） |
| purchase_pricing_service | L612-630 | 待确认（头 / 行） |
| sales_order_header_discount_service | L536-554 | `sales_order` |
| sales_order_expand_service `_write_parent` | L402-419 | `sales_order` |
| purchase_order_guard_service | L144-186 | `purchase_order` |

#### 13.3.2 派生回写列台账（T1 已填充，2026-11-24）

| 对象 | 列（字段 id） | 来源服务:行 | exclude 动作 |
|---|---|---|---|
| `case` | total_qty、total_amount | case_service `_recompute_totals` L291-301 | 加入 `audit.update.exclude`（原无 exclude） |
| `case_line` | qty_dispositioned | case_service `_recompute_line_dispositioned` L303-313 | 加入 `audit.update.exclude` |
| `sales_order` | net_amount、tax_amount、gross_amount、header_discount_amount、header_surcharge_amount、price_list_id、pricing_procedure_id、pricing_status、exchange_rate、exchange_rate_type、exchange_rate_date | sales_order_amount_service L394-412；sales_order_header_discount_service L536-554；sales_order_pricing_service L406-438 | 追加 exclude |
| `sales_order_line` | net_amount、tax_base_amount、tax_rate_percent、tax_amount、gross_amount、header_discount_amount、header_surcharge_amount | sales_order_amount_service L394-412；sales_order_pricing_service L406-438；sales_order_header_discount_service L536-554；sales_order_expand_service `_write_parent` L402-419 | 追加 exclude（`unit_price` / `price_source` / `price_trace` / `configuration_id` / `pricing_mode` 保留审计：用户可手工改价） |
| `purchase_order` | net_amount、tax_amount、gross_amount、header_discount_amount、header_surcharge_amount、price_list_id | purchase_pricing_service L612-630；purchase_order_guard_service L144-186 | 追加 exclude |
| `purchase_order_line` | net_amount、tax_base_amount、tax_rate_percent、tax_amount、gross_amount、header_discount_amount、header_surcharge_amount、non_recoverable_tax_amount | purchase_pricing_service L612-630；purchase_order_guard_service L144-186 | 追加 exclude（`unit_price` / `price_source` / `price_trace` 保留审计） |
| `quality_inspection` | — | quality_inspection_service.create() L468-505 | **仅登记**：`meta/schemas` 无该 BO 声明（`audit` DISABLED），B3 无法走 `MetaRepository` |
| `supplier_award` | — | supplier_award_service L906-937 / L1100-1127 | **仅登记**：无该 BO 声明；B5 只对已声明的 `purchase_order` 单头走仓储 |

### 13.4 B 组：创建 / 编辑裸 SQL 迁 `MetaRepository`

按风险从低到高分批，每批独立提交：

| 批次 | 调用点 | 迁移方式 | 保留语义 |
|---|---|---|---|
| B1 | consignment_consumption_service.create() L229-250 | `MetaRepository(ds,'consignment_consumption').insert(values)`，行表 `consignment_consumption_line` 同批 | 返回主键 / 行数；租户列由仓储注入 |
| B2 | consignment_settlement_service.create() L253-270 | `MetaRepository(ds,'consignment_settlement')` + `consignment_settlement_line` | 同上 |
| B3 | quality_inspection_service.insert_inspection() | `MetaRepository(conn,'inspection')` + `inspection_line` | 对象为 `inspection` / `inspection_line`（audit 均启用）；生产 conn 为 DataSource 走审计，单测裸连接降级 `audit=False` |
| B4 | case_service `_update_case` L281-289 / `_insert_line` L325-354 | `MetaRepository(ds,'case').update_allowed(...)` / `MetaRepository(ds,'case_line').insert(...)` | 编辑非状态字段；`case` 已开 update 审计 → 首次产生审计行（与本任务目标一致） |
| B5 | supplier_award_service（建 PO / 合同，含行明细） | 全部改 `MetaRepository(...).insert(...)`（`purchase_order` / `purchase_order_line` / `purchase_contract` / `purchase_contract_line`） | v326 列已补声明 + 快照同步；逐行审计评估见 §13.4.2 |

**约束**：不得改变既有返回结构、时间戳来源（`_ts()` / `now`）、租户取值（`current_tenant_id()`）与事务边界；调用方已开事务时仓储复用同一 `data_source`。

#### 13.4.2 审计放大评估（2026-11-24）

- 结论：授标行明细（采购订单行 / 合同行）改逐行 `MetaRepository.insert` 并保留默认 `audit.create`；单次授标行数受谈判行数约束，与 B1/B2 行明细口径一致，不做批量忽略。
- 如未来出现大批量导入场景（单次 >500 行），再评估对象级 `audit.create` 收敛或仓储批量口径。
- `MetaRepository.insert` 返回自增主键，语义与既有 `lastrowid` 一致（已核对）。

#### 13.4.3 实施结果（2026-11-24）

| 批次 | 结果 | 说明 |
|---|---|---|
| B1 | 已迁移 | `consignment_consumption_service.create()` 头/行均改 `MetaRepository` |
| B2 | 已迁移 | `consignment_settlement_service.create()` 头/行均改 `MetaRepository` |
| B3 | 已迁移 | `inspection` / `inspection_line` 头 + 行改 `MetaRepository`；生产 `conn` 为 `DataSource` 走默认审计，单测裸连接按能力降级 `audit=False` |
| B4 | 已迁移 | `case_service._insert_line` 改 `MetaRepository('case_line')`；`_update_case` 改 `MetaRepository('case').update_allowed(expected_version, version_column='doc_version')` 承载 CAS |
| B5 | 已迁移 | 采购订单 / 合同单头 + 行明细全部改 `MetaRepository`；`source_negotiation_id` / `source_response_line_id` / `source_quotation_line_id` 已补声明 + 快照同步 |

### 13.5 D 组：文档与豁免登记

- §12.7.1 判据由「无审计调用」改为「绕过平台层写入」（含 `MetaRepository` 通道）。
- §12.8.4 增加两条缺口登记（2026-11-24 均已处理：`approval_status` 改仓储 + `changed_only` 审计；地址快照列进 `audit.update.exclude`）：
  1. `transfer_order_actions` 写 `approval_status`（与 `status` 正交）→ 不进 `apply_state`；
  2. `sales_order_guard_service.freeze_line_address_text` → 需绕过「父单须草稿」，显式豁免。

### 13.6 任务清单（执行顺序）

- [x] T1 前置取证：确认 A 组各服务 `UPDATE ... SET` 实际列与目标对象、B3/B5 对象 id、相关测试文件名；填充 §13.3.2 台账。
- [x] T2 C：service_request.yaml 增加 `close_on_case` + case_intake 改造 + 相关测试 + platform_check + 提交。
- [x] T3 A：按台账为已启用对象补 `exclude` + 声明测试 + platform_check + 提交。
- [x] T4 B1 + B2（consignment 两处）+ 对象测试 + 提交。
- [x] T5 B3（quality inspection）：`insert_inspection` 头 + 行改 `MetaRepository('inspection' / 'inspection_line')`；单测裸连接按能力降级审计。
- [x] T6 B4（case_service 创建 / 编辑）：`_insert_line` 已迁；`_update_case` 经 `update_allowed` 版本 CAS 已迁。
- [x] T7 B5（supplier_award）：采购订单 / 合同单头 + 行明细全部改 `MetaRepository`；v326 列已补声明 + 快照同步。
- [x] T8 D：spec §12.7.1 / §12.8.4 回写 + 提交。

### 13.7 提交与验证约束

- 主工作树存在其他会话 WIP：只 `git add <本任务文件>` 并 `git commit --only -m "..." -- <paths>`；提交后 `git log --oneline -1` 验证。
- 测试唯一入口 `python d:\filework\test.py --file <paths>`（禁 pytest）。
- 每批结束：`python -m meta.tools.platform_check --strict --json > .runtime\pc.json` + Grep `"error_count": 0`。
- **需批准的三处决策**：① C 新增内部动作 `close_on_case`；② A 只改 `audit.update.enabled` 对象、不擅自启用；③ B5 允许降级为「只补创建审计 + 台账登记」。

### 13.8 实施台账与验收（2026-11-24）

| 顺序 | 批次 | commit | 内容 |
|---|---|---|---|
| 1 | C | `3090c417` | `service_request.yaml` 新增 `close_on_case`（submitted/approved/completed → closed）；`case_intake.sync_source_on_close` 改 `MetaRepository.fetch + apply_state`，保留 `bool` 语义；`migration_registry` 重登记 |
| 2 | A | `4e668621` | `case` / `case_line` / `sales_order` / `sales_order_line` / `purchase_order` / `purchase_order_line` 补派生列 `audit.update.exclude` |
| 3 | B1/B2 | `1b2c94f1` | 寄售消耗、寄售结算创建（头 + 行）改 `MetaRepository` |
| 4 | B4 | `9ba9359e` | `case_line` 创建改 `MetaRepository`；`_update_case` 因 `doc_version` CAS 保留 |
| 5 | B5 | `755417b3` | 授标生成采购订单单头改 `MetaRepository`；合同/行保留（未声明列 + 批量审计放大） |
| 6 | 检查器 | `d168b6a6` | `platform_check` 新增 `--repo-audit` / `--raw-sql`（纳入 `--strict`），基线 247 条只减不增 |
| 7 | B4 补 | `4ee6fef2` | `MetaRepository.update_allowed` 支持 `expected_version` + `version_column` CAS；`_update_case` 迁移（`doc_version` 自增），`case.audit.update.exclude` 增补 `doc_version` |
| 8 | B5 补（②） | `d0e8eab8` | `purchase_contract` / `purchase_contract_line` 补声明 v326 列（`ui.hidden`）并同步 `generated_schema.sql`；`supplier_award` 合同单头改 `MetaRepository('purchase_contract')` |
| 9 | B3 补（①） | `c2fcc99e` | `quality_inspection_service.insert_inspection` 头 + 行改 `MetaRepository('inspection' / 'inspection_line')`；`conn` 为 `DataSource` 时默认审计，裸连接降级 |
| 10 | B5 补（④） | `2558c2fa` | 采购订单行 / 合同行改 `MetaRepository`；`purchase_order_line` 补声明 `source_quotation_line_id` 并同步快照；审计放大评估见 §13.4.2 |
| 11 | 长期缺口① | 本次提交 | `transfer_order` 审批结论（submit / withdraw / approve / reject）改 `MetaRepository.update_allowed`，`changed_only` 审计记录 `approval_status` 变更 |
| 12 | 长期缺口② | 本次提交 | `sales_order_line.audit.update.exclude` 增 `ship_to_address_text` / `bill_to_address_text`，B7 地址快照豁免显式化（批量直连 UPDATE 保留） |

验收证据：

| 项 | 结果 |
|---|---|
| C：`test_case_service_grc` / `test_state_action` / `test_transition_engine` | 全绿 |
| A：`test_audit_declaration` / `test_field_history` / `test_meta_repository` | 全绿 |
| B1/B2：`test_consignment_consumption` / `test_consignment_settlement_match` / `test_consignment_guards` | 全绿 |
| B4：`test_case_service_grc` / `test_case_actions` | 全绿 |
| B5：`test_supplier_award` / `test_supplier_award_contract` / `test_supplier_sourcing_flow` | 全绿 |
| `platform_check --strict --json`（每批提交后） | `error_count = 0` |
| `migration_registry --check`（C 后） | 通过（service_request 指纹已重登记） |

## 14. 应用层通用化盘点（2026-11-24，分析，待批准）

> 目标：回答「哪些应用层代码应该通用化，使新 BO / 新流程只需声明、领域层变薄」。
> 本节只做盘点与方案，不改代码；§14.8 的三个决策需批准后才进入实施。

### 14.0 结论

平台侧能力不缺，缺的是**采用**。四类运行时（动作 / 审批 / 确认 / 仓储）都已有通用实现，
但采用率分别是：22 个 YAML 已声明 `action_runtime`，却有 113 处仍挂 Python handler；
审批决策 4 份复制；确认管线仅 2 个寄售服务采用；仓储仅 11 个文件采用（`_now()` 仍有 48 份）。
因此本轮不新增抽象，而是：

1. 把已有运行时补到「能承接审批型 / 无状态变更型动作」；
2. 把重复的 4 份审批决策、48 份 `_now()` 写入样板收口到平台；
3. 用 `platform_check` 闸门阻止新代码重新长出这些样板。

### 14.1 取证（实测，2026-11-24）

| 指标 | 实测 | 含义 |
|---|---|---|
| `meta/services/` 文件数 | ≥200 个 `.py` | 应用层体量已远大于平台层 |
| `def _now()` 自定义 | 48 个文件各写一份（含 1 处返回 `datetime`） | 最大的单点重复；时间格式 48 份 |
| `def _inserted_id(` | 1 个文件（`supplier_negotiation_service.py:164`） | 取号样板已基本收敛，不再是主要问题 |
| `begin_transaction(` | 10 处 | 事务边界手写（部分为合法嵌套，迁移时需逐处判定） |
| 使用 `MetaRepository` | 11 个文件 | 仓储采用率约 1/5 |
| 使用 `apply_state` | 11 个文件 | 状态写入入口未统一 |
| 手写 `UPDATE <t> SET status` | 16 处，其中**业务单据状态 7 处**（`case_actions`、`inspection_plans`×3、`purchase_orders`、`purchase_contracts`、`supplier_negotiations`），缓存 / 任务 / 审计 9 处 | 前 7 处应走 `apply_state`；后 9 处（`calc_results` / `allocation_results` / `tasks` / `audit_logs`）属合理例外，不纳入 |
| `submit` 类动作 | 7 个 service 方法 + 4 个 `*_actions.submit_handler` | 同义动作 11 套实现 |
| `cancel` 类动作 | 10 个 service 方法 + 5 个 handler | 同义动作 15 套实现 |
| 确认入口命名 | `confirm` / `confirm_supplier` / `confirm_received` / `confirm_handler` 并存 | 命名不一致，注册表无法按动作名统一路由 |
| `*_guard_service.py` | 21 个 | 大量常量与规则可声明化 |
| 采用 `DocumentLifecycleService` | 2 个（`customer_consignment` / `consignment_consumption`） | 其余确认入口各写一遍 |
| 审批决策模块 | 4 个（`document_approval_decision` / `purchase_contract_approval_decision` / `sales_contract_approval_decision` / `sales_quotation_approval_decision`） | `_envelope_error` / `_record_id` / `_get_ds` / `_set_user_context` / `_decide` 骨架近乎复制 |
| `action_runtime:` 声明 | 22 个 YAML | 声明面已铺开 |
| `handler: meta.services...` | 113 处，21 个文件 | 声明了却仍挂 Python handler |
| `_standard_actions.yaml` 动作数 | 23（无 submit / withdraw / cancel / close） | 单据生命周期动作未纳入标准动作 |
| `enqueue_event(` | 4 个文件 | 领域事件触发点分散 |

### 14.2 通用化机会（按收益 / 风险排序）

先用一张矩阵说明「七个通用化面」各自的现状与缺口，再逐项展开：

| 通用化面 | 今天新 BO 要写 | 平台已有 | 缺口 |
|---|---|---|---|
| 写入 / 审计 / 租户 | 自写 INSERT/UPDATE、`_now()`、事务 | `MetaRepository`、`unified_mutation_facade`、`apply_tenant_scope` | 缺 `now()` / `transaction()` / `batch_insert()` |
| 状态推进 | 自写 handler + `UPDATE t SET status` | `apply_state`、`transition_engine`、`generic_action` | 不支持 approval-only；审批人 / 时间不自动填 |
| 审批 | 自写 `*_approval_decision.py` | `approval_meta_loader`、`ApprovalTaskService`、`DocumentApprovalResolver` | 无统一 start / decide / withdraw / close |
| 确认 | 自写 load / guard / post / snapshot / audit | `DocumentLifecycleService`（9 步 4 钩子） | 采用率 2；缺 `post_commit`；入口命名不一 |
| 字段守卫 | 自写 guard 常量与分支 | `state_machine_guard`、`field_policy_engine`、`document_invariants` | 无 YAML `guards:` 解析器 |
| 标准动作 | YAML `handler:` 指向 Python | `_standard_actions.yaml`（23 个）+ `action_runtime_loader` | 缺 submit / withdraw / cancel / close |
| 回执 / 错误码 | 自写 `_envelope_error` | `action_kernel.success/failure` | 4 份复制 |

#### G-A（P0）单据动作运行时：`submit / withdraw / approve / reject / cancel`

- 现状：`meta/core/action_runtime_loader.py` 已支持「无 `handler` ⇒ `generic_action.make_handler`」，
  `meta/core/generic_action.py` 已能走 `apply_state` + `transitions` + `extra_fields` + 幂等 no-op；
  但 113 处仍挂 handler，且 `generic_action` 有三处缺口使它接不住审批型动作：
  ① 只改 `approval_status`、不改 `status` 的动作无法表达（`transitions` 不支持自环）；
  ② 审批人 / 审批时间（`approved_by` / `approved_at`）只能靠 `extra_fields` 透传，语义不在声明里；
  ③ 无 `before/after` 钩子（如采购合同 `draft → active` 需同时写审批人与时间）。
- 通用化后：YAML 侧写 `action_runtime: [{action: submit, ...}]` 即可，领域层删掉 handler。
- 重复证据（可直接定位）：
  - 审批决策：`purchase_contract_approval_decision.py:80-146` 的 `_decide` 与
    `document_approval_decision.py:77-146` 同构；`sales_contract_approval_decision.py`、
    `sales_quotation_approval_decision.py` 同样骨架。
  - 动作 handler：`transfer_order_actions.py`（`cancel:144` / `submit:203` / `withdraw:218`）、
    `inventory_issue_actions.py`（`submit:90` / `cancel:148`）、
    `vendor_invoice_actions.py`（`submit:142` / `cancel:152`）、
    `customer_invoice_actions.py:331`。
  - 服务方法：`transfer_order_service.py`（`submit:219` / `withdraw:278` / `cancel:765`）、
    `customer_invoice_service.py`（`submit:1599` / `cancel:1618`）、
    `vendor_invoice_match_service.py`（`submit:809` / `cancel:904`）、
    `inventory_count_service.py`（`submit:322` / `cancel:666`）、
    `inventory_issue_service.py`（`submit:462` / `cancel:528`）、
    `engineering_change_service.py`（`submit:705` / `cancel:750`）。
- 改动点：
  - `meta/schemas/_standard_actions.yaml`：新增 `submit` / `withdraw` / `cancel` / `close` 四个标准动作定义
    （`object_types: document`、`preconditions`、`effects`、`emits`、`audit` 与既有动作同格式）。
  - `meta/core/generic_action.py`：`execute()` 增加 `approval_only` 分支（`approval_status` 写入 + 不要求 `to_state`）；
    `extra_fields` 增加保留键 `approver` / `decided_at` 由 `inject_user_context` + `now` 自动填充。
  - `meta/core/action_runtime_loader.py`：允许声明 `approval_only: true` 与 `effects: [approval_task_close]`。
  - 首个试点：`meta/schemas/purchase_contract.yaml` 的 `approve` / `reject` 去掉 `handler:`，
    删除 `meta/services/purchase_contract_approval_decision.py`（约 190 行）中仅做状态推进的部分。
- 新 BO 省什么：每个审批型单据少 1 个 `*_approval_decision.py`（150–200 行）+ 2 个 handler 注册；
  YAML 只增 8–12 行。
- 验收：`test_document_approval_flow`、`test_purchase_contract_*`、`test_bo_action_registry` 全绿；
  `platform_check --policy --json` 的 `actions` 机制 `error_count = 0`。

#### G-B（P0）审批链路单点化：`ApprovalFlowService`

- 现状：`meta/core/approval_meta_loader.py`（YAML `approval:` 真源）+ `meta/services/approval_task_service.py`
  + `DocumentApprovalResolver` 已具备三件套，但每条业务线仍各自写 start / decide / withdraw / close。
- 通用化后：新增 `meta/core/approval_flow.py`，只暴露 `start(object_type, id)` / `decide(...)` /
  `withdraw(...)` / `close_on_terminal(...)` 四个入口；状态推进一律委托 G-A 的通用动作。
- 改动点：4 个 `*_approval_decision.py` 改为薄适配（≤30 行）或直接删除并在 YAML 指向 `generic`。
- 新 BO 省什么：审批零 Python 代码，只需 YAML `approval:` 段（策略 / 层级 / 决策动作）。
- 验收：`test_approval_*`、`test_document_approval_flow`、`test_approval_task_service` 全绿；
  审批任务在 approve / reject / withdraw 后均归位（`closed` / `cancelled`）。

#### G-C（P1）确认管线收口到 `DocumentLifecycleService`

- 现状：`meta/core/document_lifecycle.py` 固定 9 步（load/validate/guard/compute/post/transition/edges/snapshot/audit），
  领域层只需 4 个钩子（`validate` / `compute` / `posting_params` / `qty_basis`），但只有 2 个寄售服务采用；
  收货、发货、客户发票、供应商发票、调拨发运、质检、采购订单确认各写一遍。
- 通用化后：逐服务替换 `def confirm(`，样板（加载 / 守卫 / 状态 / 边 / 快照 / 审计）由管线承担。
- 改动点：`meta/services/receipt_service.py`（首个，约 3776 行中的 confirm 段）、
  `shipment_service.py`、`customer_invoice_service.py`、`transfer_shipment_service.py`；
  管线需补 1 个可选钩子 `post_commit`（发货 / 收货的库存过账在事务提交后触发事件）。
- 新 BO 省什么：每个单据少 150–300 行样板，只写 4 个纯函数钩子；新增
  「确认后不得修改」「确认幂等」「确认快照」自动继承。
- 验收：每迁一个跑该服务全部 `test_*_confirm*`；`amount` / `qty` / 库存余额前后对比一致。
- **实施结论（2026-11-24）：未实施，前提不成立（结构性阻塞）。** 取证：
  1. `meta/services/` 全目录只有 2 个 `def confirm(`：`customer_consignment_service.py:307`、
     `consignment_consumption_service.py:304` —— 即已采用管线的两个寄售服务，无第三个可迁；
  2. `receipt` / `shipment` / `transfer_shipment` 三个对象均为 `object_type: view` +
     `write_anchor`（[receipt.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt.yaml#L55-L56)、`shipment.yaml:55-56`、
     `transfer_shipment.yaml:24`），物理表在 `deliveries`；管线 `_load` 的
     `ds.find_by_id(table, id)` 与 `_transition` 的 `ds.update(table, id, ...)` 都直写对象表，
     不识别 `write_anchor`，迁入会绕开读写面分离；
  3. 收货确认的实体是 `ReceiptService.post()`（[receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L1215-L1328)），
     内有 5 条来源分支（transfer_order / work_order / unordered / 逆向契约 / 标准），
     事务边界由 BO Action 的 `framework.transaction()` 托管（同文件 `:20-21`），
     与管线「9 步固定 + 自持事务」的模型冲突。
  结论：G-C 需要先做「管线支持 `write_anchor` + 分支路由」这一前置改造，不属本轮范围；
  本轮不迁任何确认管线，避免绕过 `write_anchor` 破坏读写面分离。后续若启动，
  应先补 `LifecycleHooks.branch`（返回实际写入 BO）与 `post_commit` 两个钩子。

#### G-D（P1）守卫声明化：状态集合 / 冻结字段 / 不可变字段

- 现状：21 个 guard 服务中，`purchase_order_guard_service.py` 的
  `ORDER_STATUSES`、`LINE_STATUSES`、`_ORDER_FROZEN_FIELDS`、`_LINE_FROZEN_FIELDS`、
  `_ORDER_IMMUTABLE_FIELDS` 是纯常量规则，与 YAML 字段声明重复。
- 通用化后：YAML 增 `guards:` 段（`statuses` / `frozen_after: [confirmed, closed]` /
  `immutable_after: [draft]` / `date_order` / `amount_bounds`），由新增
  `meta/core/declarative_guard.py` 统一解析，`state_machine_guard` 在写前调用。
- 改动点：`meta/schemas/purchase_order.yaml` + `purchase_order_line.yaml` 增 `guards:`；
  `purchase_order_guard_service.py` 删除上述常量与对应分支，只保留跨对象规则
  （需求分配、计划行、法人快照）。
- 新 BO 省什么：单对象字段级守卫零 Python；跨对象规则才需要写 guard。
- 验收：`test_purchase_order_guard`、`test_purchase_order_*` 全绿；
  `platform_check --policy` 的 `schema-drift` 不新增未知守卫。

#### G-E（P1）仓储 / 事务骨架全覆盖

- 现状：51 个文件 60 处手写 `_now` / `_inserted_id` / `begin_transaction`；11 个文件 16 处手写状态 UPDATE。
- 通用化后：`meta/core/meta_repository.py` 补三个能力 —— `now()`（统一时间格式）、
  `transaction()`（复用 `DataSource.transaction` 且识别嵌套）、`batch_insert(rows)`（单事务批量 + 批量审计）。
- 改动点：优先迁移「创建即写状态」的服务（`shipment_service`、`customer_invoice_service`、
  `vendor_invoice_match_service`、`engineering_change_service`、`inventory_count_service`）。
- 新 BO 省什么：取号 / 时间 / 事务 / 租户 / 审计 / 列白名单全部由仓储保证，新服务只写业务字段。
- 验收：迁移文件不再命中 `_inserted_id` / `UPDATE \w+ SET status`；
  `test_meta_repository` + 对应业务测试全绿；`platform_check --raw-sql --json` 基线只减不增。

#### G-F（P2）回执 / 错误码 / 事件

- `_envelope_error` 在 4 个审批决策模块中各写一份 → 收敛到 `meta/core/action_envelope.py`
  （`error(message, code)` / `ok(data, message)`），由 `action_kernel` 复用。
- `enqueue_event(` 仅 4 处 → 由 `apply_state` 的 `effects` 与仓储写路径统一触发，领域层不再手调。
- 收益较小，排在 G-A~G-E 之后。

### 14.4 新 BO 起手对比（估算，用于判断投入产出）

| 产物 | 今天（带审批的单据 BO） | 通用化后 |
|---|---|---|
| schema YAML（字段 + transitions + approval） | 150–300 行（必需） | 180–350 行（多 action_runtime / guards） |
| `*_service.py` | 400–800 行 | 100–300 行（仅业务钩子） |
| `*_actions.py`（4–6 个 handler） | 120–250 行 | 0 |
| `*_approval_decision.py` | 150–200 行 | 0 |
| `*_guard_service.py` | 100–400 行 | 0（单对象）/ ≤100（跨对象） |
| `_now` / 状态 UPDATE / 回执样板 | 30–60 行 | 0 |
| **Python 合计** | **约 800–1700 行** | **约 100–400 行** |

结论：通用化的收益不在"少写 YAML"，而在**把 Python 从 ~1000 行压到 ~200 行**，
且新增能力（CAS、审计口径、审批归位、确认幂等）自动继承。

### 14.5 建议落地顺序与提交拆分

| 顺序 | 批次 | 内容 | 风险 |
|---|---|---|---|
| 1 | G-E 平台骨架 | `MetaRepository.now/transaction/batch_insert`（无行为变更） | 低 |
| 2 | G-A 试点 | `_standard_actions.yaml` 补 4 动作；`generic_action` 支持 `approval_only`；`purchase_contract` 去 handler | 中 |
| 3 | G-B | `meta/core/approval_flow.py` + 4 个 decision 模块收口 | 中 |
| 4 | G-D 试点 | `purchase_order` 守卫声明化 | 中 |
| 5 | G-C | `receipt_service.confirm` 迁 `DocumentLifecycleService`（逐个推进） | 高 |
| 6 | 闸门 | `platform_check` 新增 `raw-write` 机制 + 基线 | 低 |

### 14.6 明确不通用化的边界

- 金额算术（`sales_order_amount_service`）、定价、库存过账、三单匹配（`vendor_invoice_match_service`）
  保留领域实现，只共享仓储与确认管线。
- 跨对象业务规则（如 PO → Receipt 法人与组织一致性、需求分配）继续留在 guard。
- 不改前端动作白名单语义：`_standard_actions.yaml` 新增动作必须同时确认前端是否按 `object_types` 过滤。

### 14.7 建议新增的检查器闸门（防回退）

`meta/tools/platform_check.py` 新增 `raw-write` 机制（纳入 `--strict`，基线 `meta/config/platform_baseline.json` 只减不增）：

| 规则 | 判据 | 处置 |
|---|---|---|
| 新服务禁自带时间 / 取号 | 新文件出现 `def _now(` 或 `def _inserted_id(` | error |
| 禁手写状态 UPDATE | 新文件出现 `UPDATE \w+ SET status` | error |
| 动作必须声明 | `action_runtime` 中 `handler` 指向 `meta.services.*` 且函数体仅做状态写入 | warn（提示可转通用） |

### 14.8 需批准的决策

1. **顺序**：是否按 G-E → G-A → G-B → G-D → G-C 推进（先补运行时与审批，再动确认管线）。
2. **标准动作扩容**：`_standard_actions.yaml` 新增 `submit` / `withdraw` / `cancel` / `close`，需确认前端动作白名单按 `object_types` 过滤，不会误放行。
3. **闸门强度**：`raw-write` 对新文件直接 `error`（存量入基线），还是先 `warn` 观察一个批次。

### 14.9 实施台账（2026-11-24）

状态：**已批准并实施**；获批决策 = 顺序按 14.5、标准动作扩容 4 个、`raw-write` 新文件直接 `error`（存量入基线）。

| 批次 | 提交 | 落地内容 | 偏差 / 备注 |
|---|---|---|---|
| G-E | `5a04bc11` | `MetaRepository.now()`（统一 `%Y-%m-%d %H:%M:%S`）/ `transaction()`（复用 `DataSource.transaction`，裸 sqlite 用显式 `BEGIN`，否则降级 yield）/ `batch_insert(rows, *, audit=True)`；夹具 `new_connection()` 补 `commit()`；新增 4 项测试 | 无 |
| G-A | `ceb26722` | `generic_action` 支持 `options.approval_only` / `approval_status` / `approver_field` / `decided_at_field`，审批人解析 `params → approved_by → context.actor`，缺人报 `APPROVER_REQUIRED`；`action_runtime_loader` 增 5 个键白名单 + 加载期校验；`_standard_actions.yaml` 补 `submit`/`withdraw`/`cancel`/`close`；`purchase_contract` 的 approve/reject 去 handler，删除 `purchase_contract_approval_decision.py` | transition 分支仍走 `apply_state`（带审批字段并入 `extra_fields`），非纯 approval 投影 |
| G-B | `403dda55` | `sales_contract` approve/reject 改声明；删除 `sales_contract_approval_decision.py` | 首批仅迁 `sales_contract` |
| G-B2 | `0e9b9c42` | 通用执行器补 `copy_fields`（字面入参 → 物理列，如 `reject_reason ← comment`）与 `require_status`（前置状态白名单）；加载期校验两键；`sales_quotation.approve` / `.approval_reject` 去 handler 改声明，删除 `sales_quotation_approval_decision.py`；夹具补 `reject_reason` 列；新增 5 项测试 | 入参别名 `quote_id` 不再支持（全仓库无调用方，余 `sales_quotation_id` / `source_doc_id` / `id`） |
| G-B3 | `64c19c1b` | 通用执行器补 `framework_update` + `bo_status`：经 `bo_framework.execute('crud_update')` 推进状态，保住服务层守卫（R-PO-8 / R-PO-12）；`purchase_order.approve` / `.reject` 去 handler 改声明，`document_approval_decision.py` 仅保留 `withdraw_approval` | 未走 `apply_state`，因为该路径只跑声明式守卫，会绕开服务层守卫；新增声明期校验：`framework_update` 必须带 `bo_status` 且不能与 `approval_only` 并存 |
| 闸门 | `a67c5fbd` | `platform_check` 新增 `raw_write` 机制（`_now`/`_inserted_id`、`UPDATE <doc_table> SET ... status`）；`NON_DOCUMENT_STATUS_TABLES` 放行 tasks/audit_logs/calc_results/allocation_results；`RAW_WRITE_SKIP_FILES={'audit_service.py'}`；53 条存量入 `meta/config/platform_baseline.json`；新增 5 项测试 | 基线只减不增；`--raw-write` 当前 0 ERROR |
| G-D | `a144e228` | 新增 `state_field_immutability` 守卫（`immutable_unless` + `frozen_when`）；`meta/core/declarative_field_policy.py` 从 YAML `guards:` 读同一份声明；`purchase_order_guard_service` 常量改为声明派生；`purchase_order.yaml` 增 `guards:` 段 | 行级冻结（`_LINE_FROZEN_FIELDS`，依赖头状态）当前 guard 无法表达，保留服务内；**该提交同时带入了另一会话未提交的主数据守卫**（见下） |
| G-C | 未提交 | 评估后不实施 | 结构性阻塞，取证见 §G-C「实施结论」 |

**提交 `a144e228` 的额外内容（需知悉）**：该提交 `meta/core/guard_registry.py` 显示 +312 行，
其中约 50 行为 G-D 的 `state_field_immutability`，其余 262 行为另一会话正在开发的
主数据守卫（`location_class_requires_bin` / `warehouse_role_requires_warehouse` /
`location_class_policy_invariants` / `work_area_warehouse_is_warehouse` /
`work_area_member_same_warehouse` / `warehouse_reference_is_warehouse` /
`_location_warehouse` / `_is_true`）。原因：共享工作树中该文件已被对方修改，`git add` 整文件带上。
处置：**不回滚**（回滚会删除对方未提交成果）；其对应 YAML（`location_class.yaml` / `work_area.yaml` /
`inventory_lock.yaml` / `location_format.yaml`）仍未跟踪，未被任何 `guards:` 引用，
因此当前无运行期影响。归属会话提交这些 YAML 时即自动对齐。

**验证证据（2026-11-24，`python d:\filework\test.py --file ...`）**：

| 测试文件 | 结果 |
|---|---|
| `meta/tests/test_meta_repository.py` | 14 passed |
| `meta/tests/test_generic_action.py` | 12 passed（含 copy_fields / require_status） |
| `meta/tests/test_platform_write_guard.py` | 12 passed |
| `meta/tests/test_declarative_guard.py` | 16 passed |
| `meta/tests/test_purchase_order_guard.py` | 39 passed |
| `meta/tests/test_purchase_contract_guard.py` | 54 passed |
| `meta/tests/test_sales_contract_guard.py` | 39 passed |
| `meta/tests/test_sales_quotation_actions.py` | 13 passed（审批改走 generic_action） |
| `meta/tests/test_action_declaration.py` | 14 passed |
| `meta/tests/test_action_policy_fields.py` | 12 passed |
| `meta/tests/test_asset_spec_contract.py` | 8 passed |
| `meta/tests/test_document_approval.py` | 30 passed（审批改走 generic_action，含声明接线） |
| `meta/tests/test_task_query_read.py` | 40 passed（撤回回退链路） |
| `platform_check --policy` / `--schema` | 0 问题 |
| `platform_check --raw-write` | 0 ERROR（53 条存量在基线内） |

**遗留（不在本轮范围）**：

1. G-C 需前置「管线支持 `write_anchor` + 分支路由 + `post_commit`」；
2. `document_approval_decision.py` 只剩 `withdraw_approval`（约 140 行）——**收尾结论：保持现状**。
   它已是单一职责模块（任务撤回的单据回退），并入 `meta/core/task_withdraw.py` 只会把服务层逻辑
   挪进 core，无功能收益、且会搅动撤回测试，不做；
3. `platform_check --strict` 仍会因其他会话的 `location_class.yaml` / `inventory_lock.yaml` 报漂移，非本批引入。

#### 14.10 收尾结论（2026-11-24）

本轮 §14 通用化全部落地，累计删除 4 个 decision/专用服务模块：
`purchase_contract_approval_decision`、`sales_contract_approval_decision`、
`sales_quotation_approval_decision`，以及 `document_approval_decision` 的 approve/reject 段。
审批类动作统一收敛为三种声明形态：

| 形态 | 适用 | 落库方式 | 代表 |
|---|---|---|---|
| `approval_only` | 审批轴与状态轴正交（状态不变） | `MetaRepository.update_allowed` | `sales_quotation.approve` |
| `transition + approval_status` | 有声明式状态边 | `apply_state` | `purchase_contract.approve` |
| `framework_update + bo_status` | 守卫在服务层 | `bo_framework.execute('crud_update')` | `purchase_order.approve` |

新增 BO / 新流程的起手成本：审批类动作不再写 Python，只需 `action_runtime` 声明 + （必要时）
`transitions` 一条边；字段冻结/不可变由 `guards: state_field_immutability` 声明，服务层用
`declarative_field_policy.field_policy()` 读同一份声明。

**验证**：`test_purchase_order_schema.py` 12 passed、`test_purchase_order_fulfillment_service.py` 9 passed；
其余批次证据见上表。

**唯一未完成项**：G-C（确认管线统一），前提是管线支持视图对象的 `write_anchor` 与分支路由，
建议作为下一份 spec 单独立项，不在本轮强行改造。

#### 14.11 方案 A：确认骨架（2026-11-24）

G-C 评估后选择低成本路径：**不统一视图/分支，只收口固定顺序**。

新增 `meta/core/document_confirmation.py`（`Confirmation`）：
`幂等回放 → 状态闸门 → 预检 → 事务（领域写入 → CAS 状态 → 事务内后置）→ 提交后副作用`。
缺省 CAS 走 `TransitionService`，服务可注入自己的状态写入与领域异常（保留错误码/字段）。

首批迁移（保持行为与事务边界不变）：

| 服务 | 原重复段 | 迁移后 |
|---|---|---|
| `inventory_adjustment_service.post` | 幂等回放 + 状态闸门 + 事务 + TS CAS + 序列号登记（~30 行） | 全部走骨架，`after_write` 保留序列号顺序 |
| `vendor_invoice_match_service.post` | 幂等回放 + 状态闸门 + 事务 + TS CAS + 期次生成（~25 行） | 全部走骨架，`after_write` 保留期次生成顺序 |

**验证**：`test_document_confirmation.py` 6 passed；`test_inventory_adjustment_service.py` 17 passed；
`test_serial_adjustment_count_posting.py` 7 passed；`test_vendor_invoice_schedule.py` 13 passed；
`test_vendor_invoice_guard.py` 20 passed；`test_vendor_invoice_match_gaps.py` 15 passed。

**边界不变**：视图对象 `write_anchor`、来源分支路由、跨单据编排仍由各服务负责；
待出现第 3 个视图型确认单据或横切需求重复 ≥3 次时，再评估 G-C 立项。

## 15. 上层通用化第二轮（2026-11-24）

### 15.1 取证基线

| 指标 | 数值 |
|---|---|
| BO YAML / 对象 | 301 / 289 |
| 服务文件 | 320；最大 `import_export_service` 7843 行、`customer_invoice_service` 3583、`receipt_service` 3430 |
| `action_runtime` | 116 条声明，**106 条仍带 handler**（91% 动作仍 Python） |
| 服务内 `*_TABLE = '...'` | 312 处；`MetadataResolver.get_table_name` 仅 63 处引用 |
| `transitions:` 声明对象 | 77；手写 `status == '...'` 36 处 |
| 行明细辅助函数变体 | 16 组 |
| `meta/api` 路由注册 | 仅 `_dual_route` / `_response_contract` 含路由声明（API 层已通用） |

### 15.2 分期与验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| P1（本轮） | 表名 SSOT：`platform_check` 新增 `table_const` 闸门（存量入基线、新增 ERROR）；首个域 `inventory_adjustment` 改用 `MetadataResolver` | `--table-const` 0 ERROR；调整单测试全绿；基线只减不增 |
| P2 | 行明细内核 `meta/core/line_items.py`：读行 / 读单行 / 取序号 / 插行（见 §15.4 收窄说明）；首个采用者 `inventory_adjustment` | 采用服务裸 SQL 减少且测试全绿 |
| P3 | 确认家族声明化：**不迁视图对象**（`transfer_shipment` 为 view + `write_anchor`，同 §14.3 G-C 结论）；改用 `consignment_settlement.issue/close` 作为 `Confirmation` 第三采用者 | 该域测试全绿、幂等回执与错误码不变 |
| P4 | 动作 handler 再收口：`void/reverse` 复用 `reversal_profiles`，再评估 `close`（收窄为只迁 `inventory_issue.reverse`，见 §15.8 / §15.9） | 每类动作声明化后 handler 数下降 |
| P5（仅评估） | `import_export_service` 内部重复取证 | 输出评估结论，不排期 |

**约束**：每阶段独立提交；迁移必须保持 API 契约与错误码；不触碰视图 `write_anchor` 与来源分支。

### 15.3 P1 实施记录

- `platform_check`：新增机制 `table_const`，扫描 `meta/services/*.py` 模块级 `XXX_TABLE = '<literal>'`；存量进 `platform_baseline.json`。
- 首个域迁移：`inventory_adjustment_service` 的 `ADJ_TABLE` / `ADJ_LINE_TABLE` / `CNT_TABLE` 改为
  `MetadataResolver.get_table_name(<object_id>) or <原字面量>`；`TX_TABLE`（库存流水表无 BO 声明）保留字面量并注明原因。
- 验收：`python -m meta.tools.platform_check --table-const` **0 ERROR / 265 WARN（基线）**，基线合并后总条目 565；
  `--raw-write` 仍 0 ERROR；`test_inventory_adjustment_service.py` 17 passed；`test_platform_table_const.py` 3 passed。

### 15.4 P2 细化（行明细内核，执行前定稿）

**取证结论（决定收窄范围）**：

- 320 个服务文件中「整组删行再重插」只有 1 处（`consignment_settlement.reverse` 释放消耗行占用），
  不存在“批量替换 / 序号重排”的重复实现；按 YAGNI **本轮不实现 `replace` / `resequence`**，
  等出现第二个真实采用者再补（届时以 `delete + insert(seq 从 1)` 组合表达）。
- 合计已有单一真源：`meta/core/computed_fields.py` + YAML `computed:`（DP-04）。
  320 个服务里只有 1 个对象声明了 `computed`，其余 `_total_*` 是跨表 JOIN 聚合（领域口径），
  因此 **内核不提供 `totals`**，避免造第二个合计实现；后续按域补 `computed:` 声明即可。
- 真正重复且形状一致的是「按父键读行 / 读单行（带父键校验）/ 取下一个序号 / 插行（补父键与序号）」
  四件事，散落在 16 组 `_load_lines`、`_next_line_no`、裸 `INSERT INTO *_lines`。

**内核 API（`meta/core/line_items.py`）**：

```python
items = LineItems(ds, 'inventory_adjustment')      # 行对象/父字段/序号字段取自 document:
items.load(parent_id)                              # ORDER BY <seq>, id
items.load_one(line_id, parent_id=None)            # 带父键校验，越父返回 None
items.next_sequence(parent_id)                     # MAX(seq)+1
items.insert(parent_id, rows, audit=False)         # 补父键；行内已带 seq 则保留
```

- 表名 / 列名 / 父字段 / 序号字段全部来自 `document:` 声明，禁止调用方手写；
  写入统一走 `MetaRepository`（列白名单 + 租户谓词）。
- 行对象缺失、`document.line_object` 未声明 → 构造期报 `LineItemsError`（code 明确）。
- 不新开事务：批量插入由 `MetaRepository.batch_insert` 复用调用方事务。

**首个采用者：`inventory_adjustment_service`**（同域已在 P1 迁移，回归成本最低）：

| 原实现 | 迁移后 |
|---|---|
| `_load_lines` 裸 `SELECT * ... ORDER BY line_no` | `self.lines.load(id)` |
| `_next_line_no` 裸 `MAX(line_no)` | `self.lines.next_sequence(id)` |
| `_insert_line_from` 裸 `INSERT`（15 列手写） | `self.lines.insert(id, [row], audit=False)` |
| `prepare_line_update` 裸 `SELECT ... id + adjustment_id` | `self.lines.load_one(line_id, parent_id)` |

**行为保持**：沿用行对象既有错误码与字段名；`audit=False` 保持“行写入不写字段级审计”的现状
（行审计接入另立需求，不在本轮改变事件量）；`ADJ_LINE_TABLE` 常量保留（`inventory_count_service`
仍从此模块导入）。

**验收**：`meta/tests/test_line_items.py` 覆盖 load / load_one（含越父）/ next_sequence / insert（自动序号、
显式序号保留、父键补齐、未声明列拒绝）；`test_inventory_adjustment_service.py` 全绿；`--table-const` 基线不增。

### 15.5 P2 实施记录（2026-11-24）

- 新增 `meta/core/line_items.py`（`LineItems` / `LineItemsError`）：行对象、父字段、序号字段取自
  `document:` 声明；读写经 `MetaRepository`（列白名单 + 租户谓词）；批量插入复用 `batch_insert` 的事务。
- `inventory_adjustment_service` 迁移：`_load_lines` / `_next_line_no` / `_insert_line_from`
  （15 列手写 INSERT → 一次 `insert`）/ `prepare_line_update` 行读取；`ADJ_LINE_TABLE` 常量保留
  （`inventory_count_service` 仍从此模块导入）。行写入传 `audit=False`，事件量与迁移前一致。
- 新增 `meta/tests/test_line_items.py`：7 用例。
- 验收：`test_line_items.py` 7 passed；`test_inventory_adjustment_service.py` 17 passed；
  `test_inventory_count_service.py` 21 passed（同表导入方回归）；`platform_check --table-const`
  ERROR 0 / WARN 265（基线不增）。

### 15.6 P3 实施记录（2026-11-24，提交 be8966bb）

- **放弃 `transfer_shipment` 采用者**：该对象为 view + `write_anchor`，确认写入必须经里程碑与视图映射，
  与 §14.3 G-C「本轮不触碰视图确认」结论一致；原计划中的 `source_router` 也因缺少非视图多分支确认而取消。
- `consignment_settlement.issue/close` 迁入 `Confirmation`（第三个采用者）：
  - 新增 `_require_header`（不存在 → `CONSIGN_INVALID`）与 `_confirmation`（拼装配幂等回放 / 状态闸门 /
    预检 / 事务 / 状态写入 / 错误工厂）；
  - `_state_error` 把骨架的状态前提失败统一映射为 `CONSIGN_STATE_INVALID` / `field_name='status'`；
  - `issue` 的合计冻结仍在事务外预检完成，经上下文传给 `apply_state` 的 `extra_sets`；
  - 状态写入继续走 `_apply_transition → apply_state`，目标状态仍只来自 YAML。
- 行为保持：幂等回执（`idempotent: true` 与合计）、错误 rule、`closed/issued` 顺序校验均不变；
  仅「非法状态」的提示文案来自骨架（字段与错误码不变）。
- 验收：`test_consignment_settlement_match.py` 9 passed；`test_consignment_guards.py` 10 passed。

### 15.7 P5 评估结论（只评估，不排期）

- 取证：`import_export_service.py` 7843 行、单类 80+ 方法；5 条长管线
  （`import_rows` 215 行、`export_template` 208 行、`export_selected_types` 501 行、
  `export_cascade` 401 行、`_write_child_sheet` 371 行），重复形状集中在
  「遍历对象类型 → 取列 → 写表头/样式 → 逐行写值」与「读表头 → 自动映射 → 枚举转换」。
- 已有可复用件：`_get_table_name_for_object`、`_build_parent_fk_columns`、`_convert_value`、
  `_auto_map_fields`，说明字段映射层已部分收敛。
- 结论：可按「字段映射 / 导入管线 / 导出管线」三块拆分，但三块都是行为密集区，
  缺的是 Excel 级契约测试（列顺序、样式、枚举/BO 显示映射、级联 sheet 顺序）。
  **本轮不拆**；建议以后仅在新增导出能力时按块抽取，并先补契约测试再动。

### 15.8 P4 取证与建议（待决）

- `reverse` 共 10 个实现：1 个是库存事务引擎（`inventory_posting.reverse`，不属单据级），
  9 个单据级中 **5 个已走 `ReversalOrchestrator` + YAML `reversal` 声明**
  （`inventory_adjustment`、`receipt`、`shipment`、`customer_invoice`、`vendor_invoice_match`）；
  未接入的 4 个分两类：
  - **有红字单**：`inventory_issue`（手工建红字单 + REVERSAL 事务 + 序列回库），
    与已声明的 `reversal.create_document` 形状一致，属真实可迁移项；
  - **纯状态作废**：`consignment_consumption`、`consignment_settlement`、`customer_consignment`，
    没有红字单，`reversal_profile` 只能包裹一次状态翻转。
- 建议：P4 收窄为「只迁 `inventory_issue.reverse`（有红字单），3 个纯作废保留现状并在 YAML 标注
  `reversal: void_only` 供前端显示」；或直接关闭 P4、把 `close` 的评估并入后续。需确认后再执行。

### 15.9 P4 实施记录（2026-11-24，只迁 `inventory_issue.reverse`）

**取证收窄**：9 个单据级 `reverse` 中 5 个已走编排器；未接入的 4 个里仅 `inventory_issue`
有红字单 + REVERSAL 事务 + 序列回库，属真实可迁移项；其余 3 个（`consignment_consumption` /
`consignment_settlement` / `customer_consignment`）为纯状态作废，保持现状，`reversal: void_only`
标注未落地（无消费方，属纯展示，避免新增无读取者的声明）。

**服务层收口**（`meta/services/inventory_issue_service.py`）：

- `reverse()` 只保留：幂等（`reversed` 直接回执）、状态闸门（仅 `issued`）、原事务存在性
  （`source_event_key='inventory_issue:{id}:issue' AND reversal_of_transaction_id IS NULL`）、
  事务外 `reverse_guard()` 与红字单号预分配，随后调
  `reversal_orchestrator.execute(ds, schema_id='inventory_issue', doc_id=..., params={issue_no, issue_date, remark, actor})`；
  失败经 `_reversal_error()` 映射回既有错误码（`ISSUE_NOT_REVERSIBLE` / `ISSUE_STATE_INVALID`）。
- 新增 `create_reversal_document()`（红字头 + 行镜像，幂等）；`reverse_guard()` / `retire_cards()`
  公开供原语复用；删除私有 `_reverse_serials()`。
- 领域事件仍由服务层在编排器返回后 `_emit(INVENTORY_ISSUE_REVERSED, dedupe_key=...)`，保持原有时机（事务后）。

**声明层**（`meta/schemas/inventory_issue.yaml` + `meta/core/reversal_primitives.py`）：

- `doc_effect.faces` 六面：`inventory`（`inventory_reverse_by_event`）、`serial`
  （新原语 `inventory_issue_reverse_serials`，逐个原事务回库）、`doc_flow`
  （`edge_compensate_by_source`，按原单行补偿）、`lines`（新原语 `inventory_issue_reverse_lines`）、
  `equipment`（新原语 `equipment_cards_reverse`，前置矩阵 + 在库卡退役）、
  `version`（新原语 `bump_version`，保留既有乐观锁递增语义）。
- `reversal.create_document` 注册 `inventory_issue_red_letter` 创建器。
- **声明闭包修正**：`doc_effect_validator` V2 要求 `to_state=reversed` 存在同 `from_states`
  的 `state_transition` 规则；按 spec §14「动作级 `transitions` 单一真源、`rules` 为派生产物」
  补齐顶层 `transitions:`（submit/approve/issue/close/cancel/reverse）与对应 `rules:` 六条。
  副作用：该对象自此启用写入口状态边校验（`state_machine_guard`），与 `actions[].from_states` 一致。

**语义差异处理**：序列回库未复用 `serial_reverse_completion`（工单完工口径），改用按事务
逐个 `SerialNumberService.reverse_serial_event`；`version` 递增用写面原语保留（编排器状态写入
不递增 version）；红字单 `transaction_date` 由创建器回传给 `inventory` 面，保持原出库日期语义。

**验收**：

- `python d:\filework\test.py --file meta/tests/test_inventory_issue_service.py`：
  **24 passed**。期间定位到 4 个 `UidError: 表未在 uid_type_codes.yaml 登记类型码: equipment`，
  根因为并行 tenant/uid 任务把 `equipment` 等 18 张表纳入租户范围（`tenant_tables_generated.py`
  未提交改动 + 快照新增 `uid` 列）但注册表未增量补齐；已按「保留已发布码、只补新表」的安全增量
  模式修复生成器并重新生成（`inventory_counts`/`inventory_issues` 等已发布码不变），
  `tools/gen_uid_type_codes.py --check` 恢复 OK，`test_uid_identity.py` 19 passed。
- `test_doc_effect_declarations.py` 9 passed；`test_reversal_orchestrator.py` 9 passed；
  `python -m meta.tools.platform_check --transitions` **0 问题（0 ERROR）**。

## 16. 第三轮通用化实施方案（2026-11-24，二次核验后定稿）

### 16.1 二次核验：修正上一轮判断

| 机制 | 实测现状 | 证据 |
|---|---|---|
| 通用动作执行器 | **已存在**（无 `handler` 即走 `generic_action`：transitions/审批/框架更新/copy_fields） | `meta/core/generic_action.py` 全文；`action_runtime_loader.py` L51-57 |
| 动作声明采用率 | 116 条 `action_ref` 中 **106 条仍带 `handler`**，仅 ~10 条走通用执行器 | `meta/schemas/*.yaml` 计数 |
| `service` 调用型声明 | **不存在**（YAML 中 0 条；`ALLOWED_ITEM_KEYS` 无该键） | `action_runtime_loader.py` L39-58 |
| 行明细内核前提 | 22 个对象已声明 `document.line_object`，具备 `LineItems` 使用条件 | `meta/schemas/*.yaml` 22 处 |
| 手写行 SQL | 34 个服务出现 `FROM *_lines`，其中含只读消费/跨对象，不能一概迁移 | `meta/services/*` 计数 |
| 声明消费闸门 | 每个 YAML 键都已登记消费者，无死声明 | `meta/core/declaration_consumers.py` |

结论修正三条：

1. R1 缺的不是「执行器」，而是 **service 调用型声明** 与 **采用率**；纯状态动作已可零代码。
2. 「handler 全部可删」不成立：动作是否有领域副作用决定归类，需逐动作判定（§16.2.1）。
3. R2 的适用面不是 34 个服务，而是「已声明 `line_object` 且服务只做头下主子 CRUD」的子集（§16.3）。

### 16.2 R1 动作声明化

#### 16.2.1 三层判定（不新增白名单，按声明能力归类）

| 层 | 动作特征 | 承载方式 | 判定标准 |
|---|---|---|---|
| A 纯声明 | 只改状态 / 审批投影 / 字面字段映射，无跨表副作用 | `transitions` + `generic_action`（`framework_update` / `approval_only` / `copy_fields`） | 服务方法体内除状态/字段 UPDATE 外无其他写 |
| B 服务调用 | 有领域副作用（取号、过账、建单、冲销、跨表回写），但只是「取 id → 调服务方法 → 回执」 | 新增 `service` / `method` / `arg_map` / `error_map` 声明（§16.2.2） | 服务方法签名满足 `(id, **kwargs) -> dict`，**且自身持有事务边界**（§16.9） |
| C 保留 handler | 入参整形、组织范围推导、多服务编排、特殊回执 | 现有 `handler:` 不变 | 不满足 A/B |

以 `inventory_issue` 七个 handler 为例的逐项核验（`inventory_issue_actions.py` 7 个 `def *_handler`，
服务实现在 `inventory_issue_service.py` L464-575）：

| 动作 | 副作用 | 归类 |
|---|---|---|
| `submit` | 事务外取号 + 行非空校验 + 状态/version | B |
| `approve` | 状态 + `approved_by` + version（无跨表写） | A 或 B（version 由谁递增需先定口径） |
| `close` | 状态 + `closed_at` + version | B（`closed_at=now()` 不属字面入参映射） |
| `cancel` | 状态 + remark + 分配解除指向（跨表） | B |
| `issue` | 过账 + 序列 + 行/头 + 分配回写 + 建卡 | B（单事务领域编排） |
| `create_from_allocation` | 入参整形 + 组织推导 + 建头建行 + attach_edge | C |
| `reverse` | 红字单建单 + 六面冲销（已走 `reversal_orchestrator`） | C（保留：改声明需先整形 `reason`/改动面入参） |

A/B 试点范围为 `submit` / `approve` / `close` / `cancel` / `issue` 五个；`create_from_allocation`
与 `reverse` 保留 handler，故本对象预期 7 → 2。

结论：`version` 递增口径必须先统一。已核验 `meta/core/state_action.py` 只在动作入口做 CAS
**校验**（`expected_version` 比对），**不做 +1**；现有服务在 `ds.update` 里手写 `version+1`。
若 A 层接管写状态，必须显式声明 version 递增策略，否则乐观锁失效；B 层则保留服务内递增。
**本轮以 B 层为主，A 层只做无 version 依赖的对象**。

#### 16.2.2 B 层设计：service 调用型声明

YAML 契约（只加键，不改 `actions[]` 的 path/permission）：

```yaml
action_runtime:
  - action_ref: inventory_issue.issue
    service: "meta.services.inventory_issue_service:InventoryIssueService"
    method: issue
    arg_map:
      issue_id: "{id}"
      actor: "{actor}"
    error_map:
      ISSUE_STATE_INVALID: "ISSUE_STATE_INVALID"
    success_message: "领料出库单 {issue_no} 已提交"
    idempotent: true
    governance: audit_scope
```

- **加载期**（`action_runtime_loader.py`）：
  - `ALLOWED_ITEM_KEYS` 增 `service` / `method` / `arg_map` / `error_map` / `success_message`；
  - 校验：`service` 与 `method` 必须成对；`service` 形如 `module:Class`（复用 `resolve_handler` 同一解析器）；
    `method` 不得以 `_` 开头；`handler` 与 `service` 互斥；`arg_map` 占位符只允许 `{id}` / `{actor}` / `{run_as}` / `{params.<field>}`；
  - 注册：解析为内置 handler 引用（如 `meta.core.service_action:invoke`）写入 `ActionMeta`，与现有注册表同构。
- **运行期**（新增 `meta/core/service_action.py`）：
  1. `inject_user_context` → `resolve_target_id`（复用 `action_kernel`）；
  2. 实例化服务（构造签名统一为 `(data_source)`；数据源复用 `resolve_action_data_source`）；
  3. 按 `arg_map` 组装 kwargs（只映射声明项，不透传整个 params）；
  4. 调 `method(**kwargs)`；异常带 `.code` → `failure(str(exc), code)`，否则按 `error_map` 映射，仍未命中则原样抛出（500，不吞）；
  5. 返回值经 `success(result, message=ui_hints)` 包装，**回执结构与现有 handler 一致**。
- **边界**：服务方法必须是公开、幂等、自带事务；`service_action` 不开事务、不做补偿；
  禁止声明 `method` 指向跨对象编排方法（跨对象仍需 C 层 handler）。
- **单一事实**：动作语义仍由 `transitions` + `actions[]` 声明；`service` 只是「执行通道」，
  不复制 from/to 状态——后者继续由 `transitions` 校验。

#### 16.2.3 实施与验收

| 步骤 | 内容 | 验收 |
|---|---|---|
| 1 | loader 增 4 键 + 校验 + 内置 handler 注册 | `test_standard_action_loader.py`、`test_action_declaration.py` + 新增非法声明用例 |
| 2 | `meta/core/service_action.py` + 单测（成功/带 code 异常/未知异常/参数白名单） | 新测试文件全绿 |
| 3 | 试点 `inventory_issue`：submit/close/cancel/issue/approve 改声明，删对应 handler | `test_inventory_issue_service.py` 24 passed；`test_action_dispatcher.py`、`test_generic_action.py` 全绿 |
| 4 | 灰度 2–3 个对象，统计 handler 减少量 | 每个改声明动作的测试全绿；不按行数比例强制（C 层占比高的对象收益天然更小，见 §16.9） |

预期收益：182 个 handler 中预计 **60–100 个**可归 B 层；仅 `inventory_issue` 即 7 → 2
（保留 `create_from_allocation` / `reverse`），`inventory_issue_actions.py` 由 143 行压到 102 行。
不承诺一次清空，按对象灰度。

### 16.3 R2 LineItems 铺开

**可迁判定**（同时满足）：① 对象声明 `document.line_object`；② 服务存在「按父键读行 / 插行 / 续号」；
③ 行无独立状态机（有则保留行状态写，只迁读/插/序号）。

**批次**：

| 批次 | 对象/服务 | 风险 |
|---|---|---|
| B1 | `receipt`、`shipment`、`transfer_order`、`case`、`inventory_count` | 低（主子结构清晰） |
| B2 | `purchase_order`、`sales_order`、`sales_quotation`、`requisition`、`purchase_contract`、`sales_contract` | 中（行校验/金额逻辑保留） |
| B3 | `inspection`、`inspection_plan`、`service_request`、`change_request`、`engineering_change`、`transfer_shipment` | 低收益，按需 |

**明确不迁**（只读消费行或非主子结构）：`vendor_invoice_match_service`、`purchase_pricing_service`、
`stock_segment_service`、`inventory_posting_service`、`sourcing_service`、`demand_entry_service`、
`project_overview_service`。

> 2026-11-24 修订：B2 落地时发现 `sales_order_*_service`（取价/金额/守卫）与
> `purchase_order_guard_service` 的 `_load_line` 就是各域唯一的行读取入口，且都是固定列子集，
> 已一并迁移（只换读口径，金额/校验/失败兜底逻辑零改动，见 §16.15–§16.16），故从"明确不迁"移除。

**验收**：`FROM *_lines` 的服务文件数 34 → <20；每批对应测试文件全绿；
`platform_check --table-const` 不新增 ERROR、WARN 不增；行对象 API 契约不变。
**当前进度（2026-11-24）**：B1 + B2 完成后为 **31 个文件 / 80 处字面量**（基线 34 文件）；
剩余多为 JOIN / 聚合 / UPDATE 与"明确不迁"清单，B3 为按需项。

### 16.4 本轮不做（二次确认）

- `computed:` 铺开、确认管线合一（Confirmation × DocumentLifecycle）、纯作废 `void` 模式、
  事件发送收口：保留结论，不实施（前者改动面大，后者需先定事件契约）。
- 不拆 `import_export_service`（P5 结论不变）。
- 不为展示用途新增无消费者的声明键（C1 闸门）。

### 16.5 风险与回滚

- **version 口径**：`state_action.py` 仅做 CAS 校验、不递增；A 层声明前必须显式定义递增策略，
  同一动作只允许一处递增（B 层保留在服务内）。
- **加载期严格性**：新键加入 `ALLOWED_ITEM_KEYS` 后，非法声明（缺 method、占位符越界、handler 与 service 并存）
  必须在加载期报错，避免运行期 500。
- **权限/组织范围**：`actions[]` 的 permission 与 `org_scope` 不变；`service_action` 不绕过 `governance: audit_scope`。
- **回滚**：按对象回退 YAML 并将 handler 注册条目恢复；两类改动同批次提交，便于单点回滚。

### 16.6 提交切分

1. `feat(action-runtime): service 调用型声明（loader + service_action + 单测）`
2. `refactor(inventory-issue): 动作改 service 声明，删 5 个 handler 样板`
3. `refactor(<bo>): 动作灰度声明化`（每对象一提交）
4. `refactor(<bo>): 行明细迁 LineItems`（每批一提交）

每步验收命令：`python d:\filework\test.py --file <对应测试>` + `python -m meta.tools.platform_check --actions`
（新增声明键后必须跑，确保注册表与 YAML 对齐）。

### 16.7 实施记录：R1b 步骤 1（2026-11-24，内核就绪）

- 新增 `meta/core/service_action.py`：`make_handler` / `invoke`；按 `arg_map` 白名单组装 kwargs
  （`{id}` / `{actor}` / `{run_as}` / `{params.<field>}`，其余字面量原样传）；领域异常按
  `rule`/`code`/`error_code` 取码，命中 `error_map` 则改名，无码异常原样抛出；
  `success_message` 支持 `{result_key}` 渲染。
- 改造 `meta/core/action_runtime_loader.py`：新增 `SERVICE_KEYS` 与 `_validate_service`
  （handler/service 互斥、`module:Class` 形态、method 非私有、占位符白名单、`error_map`/`success_message` 校验），
  `is_service` 分流注册，service 键不进入 registry 元数据。
- 验收：`test_service_action.py` **11 passed**；`test_generic_action.py` 12 passed；
  `test_action_declaration.py` 14 passed；`platform_check --actions` 无新增问题
  （仍有 5 个存量 ERROR：purchase_contract.reject / purchase_order.approve / sales_contract.reject /
  sales_quotation.approve / sales_quotation.approval_reject，均为 generic 缺 transitions）。
- 已知存量失败（与本轮无关）：`test_standard_action_loader.py` 9 failed——标准动作数 23→27，
  另一任务新增 submit/approve/cancel/close/withdraw 后未同步该测试。
- 下一步：§16.2.3 步骤 3，试点 `inventory_issue` 五个动作改 service 声明并删除对应 handler。

### 16.8 实施记录：R1b 步骤 3（2026-11-24，inventory_issue 试点）

- `meta/schemas/inventory_issue.yaml`：`submit` / `approve` / `issue` / `close` / `cancel`
  由 `handler:` 改为 `service` + `method` + `arg_map` + `success_message`；
  `arg_map` 只映射 `issue_id`（`{id}`）、`actor`（`{actor}`）与必要入参
  （`approve` 的 `{params.approved_by}`、`cancel` 的 `{params.remark}`）。
- `meta/services/inventory_issue_actions.py`：7 → 2 个 handler（143 → 102 行）；
  保留 `create_from_allocation_handler`（入参整形/组织推导）与 `reverse_handler`
  （红字单回执取嵌套 `red_letter`），删除 5 个转发样板及其调用。
- `meta/tools/platform_check.py`：`collect_actions` 跳过 `is_service` 声明
  （无 `handler_ref`，`service`/`method` 已在加载期校验），避免 `resolve_handler(None)` 崩溃。
- `meta/config/platform_baseline.json`：移除 5 条已消失的
  `actions|inventory_issue.{submit,approve,issue,close,cancel}|reason` 基线（基线只减不增）。
- `meta/tests/test_action_declaration.py`：`test_handlers_are_importable` 增加 service 分支，
  校验 `module:Class` 与方法可解析（加载期只校验形态）。
- 验收（均实际运行）：
  - `test_inventory_issue_service.py` **24 passed**；
  - `test_action_dispatcher.py` 8 passed；`test_generic_action.py` 12 passed；
    `test_action_declaration.py` 14 passed；`test_service_action.py` 11 passed；
  - `platform_check --actions` 问题 109 → 104，**无新增 ERROR**（仍为 §16.7 的 5 个存量）。
- 回滚路径：把 5 个动作的 `service/method/arg_map/success_message` 还原为 `handler:`，
  并恢复被删的 handler 与基线条目（同批次提交，可单点回滚）。

### 16.9 实施记录：R1b 步骤 4（2026-11-24，灰度第二对象 receipt）

- 逐动作核验结论：`receipt` 5 个动作中只有 `cancel` 属 B 层——
  `ReceiptService.cancel` 自带 `ds.transaction()`，handler 外层事务是冗余包裹。
- `cancel` 改 service 声明（`service` + `method` + `arg_map: {receipt_id: "{id}"}`
  + `success_message: "收货单 {id} 已取消"`），删除 `cancel_handler`；5 → 4 个 handler。
- `post` / `reverse` 保留 handler 并补 `reason`（此前靠基线压制，现改为显式声明）：
  - `post`：§6 六步依赖调用方事务，服务内部不开事务；`service_action` 明确不持有事务边界。
  - `reverse`：红字单号须在开事务前分配（R-RC-8），再进事务编排，非单方法机械转发。
- 基线同步移除 `actions|receipt.{cancel,post,reverse}|reason` 三条（基线只减不增）。
- 验收：`test_receipt_service.py` 35 passed；`test_receipt_reversal.py` 11 passed；
  `test_action_declaration.py` 14 passed；`platform_check --actions` 104 → 101，无新增 ERROR。
- 结构性结论（写入判定标准）：**需要调用方事务边界的动作不可归 B 层**，必须保留 handler；
  B 层判定再加一条——目标服务方法自身开事务（或纯读/单语句写）。

### 16.10 实施记录：R2 B1 首对象 inventory_count（2026-11-24）

- `InventoryCountService` 新增 `self.lines = LineItems(data_source, 'inventory_count')`，
  表名/父键/序号全部来自 YAML `document:` 声明。
- `start()` 的快照行由「`enumerate` + 手写 `INSERT INTO inventory_count_lines`（15 列）」
  改为先组装 dict 列表、再 `self.lines.insert(count_id, entries, audit=False)`：
  序号由内核按 `MAX(line_no)+1` 续号；显式 `audit=False` 保持原有「快照批量生成不写字段级审计」口径。
  物料基本单位校验仍在组装阶段完成，异常语义与事务回滚不变。
- 删除 `_load_lines` / `_load_line` / `_next_line_no` 三个复制方法（共 18 行），
  调用点改为 `lines.load(count_id)` / `lines.load_one(line_id, parent_id)` / `lines.next_sequence(count_id)`。
- 保留：`submit` 内 `UPDATE inventory_count_lines SET variance_qty`（批量写非内核职责）、
  `post` 内写入 `inventory_adjustment_lines`（跨对象，属 `inventory_adjustment` 的行域）。
- 验收：`test_inventory_count_service.py` **21 passed**；`test_line_items.py` 7 passed；
  文件内 `FROM inventory_count_lines` / `INSERT INTO inventory_count_lines` 手写量 → 0
  （仅剩 1 处 `UPDATE`）。
- 下一步：B1 其余对象 `transfer_order` → `receipt` → `shipment` → `case`。

### 16.11 实施记录：R2 B1 transfer_order（2026-11-24）

- `TransferOrderService` 增加惰性属性 `self.lines`（首次访问才构造 `LineItems`）：
  该类允许 `data_source=None` 并在首次 `self.ds` 时解析默认库，构造期不能提前连库。
- 删除 `_load_lines` / `_load_line`（12 行），9 处调用改为
  `lines.load(id, columns=_LINE_COLUMNS)` / `lines.load_one(line_id, columns=_LINE_COLUMNS)`；
  列子集与 `ORDER BY line_no, id`（YAML 声明的默认排序）完全保持。
- `reverse()` 红字镜像行的手写 INSERT 改为 `lines.insert(new_id, rows, audit=False)`：
  **保留 `line_no = index * 10` 的显式步长**（非续号，内核只对缺省行号续号），
  `qty_shipped/qty_received=0`、`status=open` 与时间戳显式传入，行为不变。
- 保留：`ship` / `apply_receipt` 的条件累加 UPDATE（原子 CAS 语义非内核职责）、
  `cancel` / `close` 的批量行状态 UPDATE、`recompute_fulfillment` 的派生回写。
- 验收：`test_transfer_order_service.py` 28 passed；`test_transfer_order_guard.py` 32 passed；
  `test_transfer_ship_reversal.py` 3 passed；`test_inventory_transfer_bridge.py` 9 passed；
  `test_serial_transfer_posting.py` 5 passed。
- 已知存量失败（与本轮无关，已用 `stash` 对照 HEAD 复现）：
  `test_transfer_order_tbd.py::test_receipt_rejects_org_mismatching_po_legal_entity`
  （收货法人上溯用例，失败原因在 receipt/org 侧，不在调拨单服务）。
- 下一步：`receipt`。

### 16.12 实施记录：R2 B1 receipt（2026-11-24）

- `ReceiptService` 增加惰性属性 `self.lines`（`LineItems(self.ds, 'receipt')`），
  与 `TransferOrderService` 同因：构造期允许 `data_source=None`，不能提前连库。
- `_load_lines` / `_require_line` 保留签名但内部改为委托内核：
  `lines.load(receipt_id, columns=_LINE_COLUMNS)` + Python 侧 `status` 过滤；
  列集提取为模块常量 `_LINE_COLUMNS`，8 处 `_load_lines` 与 2 处 `_require_line`
  调用点零改动，异常码 `RC_NOT_FOUND` 不变。
- **不迁写入**：`_insert_line` 落 `delivery_lines`（`_write_line_table()`），
  读走 `receipt_lines` 兼容视图——这是跨对象写入，属 `delivery` 行域，留给后续批次；
  迁到 `LineItems('receipt')` 会写错表，已明确排除。
- 验收：`test_receipt_service.py` 35 passed；`test_receipt_reversal.py` 11 passed；
  `test_receipt_unordered.py` 10 passed；`test_receipt_allocation.py` 6 passed；
  `test_receipt_quality_hook.py` 3 passed；`test_inventory_receipt_bridge.py` 7 passed；
  `test_transfer_order_receipt_bridge.py` 13 passed。
- 下一步：`shipment`。

### 16.13 实施记录：R2 B1 shipment（2026-11-24）

- `ShipmentService.__init__` 构造 `self.lines = LineItems(data_source, 'shipment')`
  （该类 `data_source` 必传，可即时构造）。
- `_load_lines` 改为 `self.lines.load(delivery_id)`（`SELECT *` + 默认按 `id` 排序，
  与旧 `ORDER BY id` 一致；YAML 未声明 `line_sequence_field`，内核返回 `id` 排序）。
- `_require_line` 改为 `self.lines.load_one(line_id, columns=<10 列子集>)`，
  `DN_NOT_FOUND` 异常语义不变。
- **不迁写入**：`_insert_line` 的 `INSERT` 带「触发器/视图下 `lastrowid=0` 回查」兜底，
  且行写入需按 `item` 结构补 `schedule_id`，属服务算法；`LineItems.insert` 不接管该兜底，
  迁入会改变异常路径，故保留。
- 验收：`test_shipment_service.py` 34 passed；`test_shipment_reverse.py` 6 passed；
  `test_shipment_single_fact.py` 6 passed；`test_shipment_guard_interceptor.py` 19 passed；
  `test_shipment_issue_doc_flow.py` 6 passed。
- 已知存量失败：`test_shipment_return_doc_flow.py::test_reconcile_detects_orphan_return_txn_and_dangling_edge`
  —— `base_test.db` 被其他并行任务的 schema 改动（`location.yaml` / `items.yaml` /
  `generated_schema.sql` 未提交）带偏，`reconcile` 先报 `EDGE_TABLE_COLUMNS_MISSING`；
  已用 `stash` 对照 HEAD 复现，与本轮无关。
- 下一步：`case`（B1 最后一个对象）。

### 16.14 实施记录：R2 B1 case（2026-11-24）— B1 收口

- `CaseService` 增加 `self.lines` 属性：每次按当前租户构造
  `LineItems(self._ds, 'case', tenant_id=self._tenant_id)`。
  **不使用缓存**：`_tenant_id` 来自 `current_tenant_id()`，服务实例可能跨请求复用，
  缓存会把构造时的租户固化进仓储。
- `_load_line` 改为 `lines.load_one(line_id)`（租户谓词由内核注入，原有 `tenant_id = ?` 语义不变；
  `None/''` 短路保留）；`add_line` 的 `COALESCE(MAX(line_no), 0) + 1` 改为 `lines.next_sequence(case_id)`。
- **保留**：`_insert_line` 已使用 `MetaRepository('case_line').insert`（无手写 SQL），
  行号由调用方显式传入，不再叠加内核续号。
- 验收：`test_case_service_grc.py` 15 passed；`test_case_actions.py` 12 passed；
  `test_case_approval.py` 10 passed；`test_case_delivery_discrepancy.py` 10 passed；
  `test_case_p1_ui.py` 8 passed；`test_case_overdue.py` 6 passed；`test_case_kernel.py` 27 passed；
  `test_case_ui_contracts.py` 8 passed；`test_case_remediation_task.py` 6 passed；
  `test_case_executors.py` 10 passed。
- **B1 完成**：`inventory_count` / `transfer_order` / `receipt` / `shipment` / `case` 五个对象
  各自独立提交（`9b61527c` inventory_count / `36200659` transfer_order /
  `fe9a70d9` receipt / `f5c5e334` shipment / case 本次提交）。B1 结论：
  - 读路径（按父键读行 / 读单行 / 续号）已全部由 `LineItems` 接管；
  - 写路径仅在「无兜底、无步长、无跨对象」时迁入内核（`inventory_count.start`、
    `transfer_order.reverse` 红字行），其余保留服务的算法/兜底/条件更新；
  - 下一步：B2（`purchase_order` / `sales_order` / `sales_quotation` / `requisition` /
    `purchase_contract` / `sales_contract`），行金额与校验逻辑保留。

### 16.15 实施记录：R2 B2 purchase_order（2026-11-24）

- 入口不在独立 service：采购订单的创建/行写入已在 `supplier_award_service` 使用
  `MetaRepository`，`purchase_order_fulfillment_service` 只做聚合；本轮处理
  `purchase_order_guard_service` 内两处 `_load_line`。
- `_PurchaseOrderAmountService._load_line`（金额重算用 8 列子集）与
  `PurchaseOrderGuardService._load_line`（校验用 12 列子集）改为
  `LineItems(self.ds, 'purchase_order').load_one(line_id, columns=...)`；
  两处原有的 `_tenant_scope` / `_query_scoped` 租户谓词由 `MetaRepository` 等价接管。
- 保留：`_load_order`（订单头，不是行域）、金额合计 SQL、行写入（`supplier_award_service`）。
- 验收：`test_purchase_order_guard.py` 39 passed；`test_purchase_order_schedule.py` 14 passed；
  `test_purchase_order_fulfillment_service.py` 9 passed。
- 下一步：`sales_order`。

### 16.16 实施记录：R2 B2 sales_order（2026-11-24）

- 四个服务各改一处读口径，全部委托 `LineItems(self.ds, 'sales_order')`：
  - `sales_order_pricing_service`：`_load_line`（9 列）、`_lines_for_order`（7 列，
    `ORDER BY line_no, id` 与内核默认排序一致）；
  - `sales_order_amount_service`：`_load_line`（7 列）、`_sum_lines`（3 列金额合计）；
  - `sales_order_expand_service`：`_load_line`（16 列，`LINE_TABLE` 字面量移除）；
  - `sales_order_guard_service`：`_load_line`（15 列），外层 `try/except` fail-open 保留。
- **明确不迁**：
  - `sales_order_expand_service._next_line_no`：`MAX(CAST(line_no AS INTEGER))` +
    `NOT GLOB '*[^0-9]*'` + `LINE_NO_STEP=10` 步长，与内核「MAX+1」语义不同，保留；
  - `_has_children`（按 `parent_line_id` 反查，不是父键读取）、退货行 JOIN 查询、
    金额写回 UPDATE、行插入（`ds.insert` + `LINE_TABLE`）。
- 验收：`test_sales_order_guard.py` 113 passed；`test_sales_order_amount.py` 19 passed；
  `test_sales_order_expand.py` 28 passed；`test_sales_order_pricing_wire.py` 27 passed；
  `test_sales_order_pricing_e2e.py` 4 passed；`test_sales_order_fulfillment_status.py` 35 passed。
- 下一步：`sales_quotation`。

### 16.17 实施记录：R2 B2 sales_quotation（2026-11-24）

- 父键差异：报价行父键是 `quote_id`，而金额/取价基类按 `order_id` 读。
  迁移后保留**显式别名映射**（`line['order_id'] = line.get('quote_id')`），
  避免为父键差异修改基类；额外出现的 `quote_id` 键对调用方无影响。
- 改动：
  - `sales_quotation_amount_service`：`_load_line` / `_sum_lines`；
  - `sales_quotation_pricing_service`：`_load_line` / `_lines_for_order`（含别名回填）；
  - `sales_quotation_conversion_service`：`_load_lines`（`SELECT *`，默认排序一致）；
  - `sales_quotation_guard_service`：`quote_lines`（外层 `try/except` 保留原 `_query` fail-open）。
- **明确不迁**：
  - `next_line_no`（步长 10 + 非数字行号过滤，语义不同）；
  - `unpriced_lines`（`JOIN items`，非父键读取）；
  - `sales_quotation_actions.reject_line_handler` 的行读取（函数式 handler，
    自带 `apply_tenant_scope` 与错误信封，迁移收益低）；`_write_line` 的 UPDATE。
- 验收：`test_sales_quotation_guard.py` 27 passed；`test_sales_quotation_conversion.py` 14 passed；
  `test_sales_quotation_pricing.py` 10 passed；`test_sales_quotation_actions.py` 13 passed；
  `test_sales_quotation_p2_actions.py` 9 passed。
- 下一步：`requisition`。

### 16.18 实施记录：R2 B2 requisition（2026-11-24）

- 唯一父键读取在 `requisition_po_conversion._resolve_lines`：改为
  `LineItems(self.ds, 'requisition').load(requisition_id, columns=<11 列>)`；
  `ORDER BY line_no, id` 与内核默认排序一致。
- 删除因此失效的 `_requisition_line_table()`（唯一调用点已迁走）。
- 保留：`_remaining_qty`（按 `demand_line_no` 汇总 PO 行，跨对象聚合）、
  `_build_line`（PO 行载荷构造）、`_allocate_order_no`（序列引擎需独立事务）。
- 验收：`test_requisition_po_conversion.py` 10 passed；
  `test_requisition_contract_sourcing.py` 10 passed。
- 下一步：`purchase_contract`。

### 16.19 实施记录：R2 B2 purchase_contract（2026-11-24）

- `purchase_contract_price_action._ContractLinePricingAdapter` 是唯一合同行读取点：
  - `_load_line` 改为 `LineItems(self.ds, 'purchase_contract').load_one(...)`，
    并在 Python 侧还原取价服务行形状：`contract_id → order_id`、
    `contract_qty → qty`、`deliver_to_location_id = None`；
  - `_lines_for_order` 改为 `load(contract_id, columns='id, price_source, status')`
    + Python 侧 `status <> 'cancelled'` 过滤。
- 保留：`_load_order`（合同头 + 列别名）、`_contract_consumed_qty`（消费水位视图）、
  `_write_line` 的 UPDATE；`purchase_contract_guard_service` 只有表名常量，无行读取。
- 验收：`test_purchase_contract_price_break.py` 13 passed；
  `test_purchase_contract_guard.py` 54 passed；`test_purchase_contract_doc_flow.py` 5 passed。
- 下一步：`sales_contract`。

### 16.20 实施记录：R2 B2 sales_contract（2026-11-24）— B2 收口

- 唯一合同行读取在 `sales_contract_guard_service._load_contract_line`：
  改为 `LineItems(self.ds, 'sales_contract').load_one(line_id, columns=<15 列>)`，
  外层 `try/except` fail-open 保留；删除随之失效的 `CONTRACT_LINE_TABLE` 常量。
- 保留：`_load_contract_previous`（合同头）、`_schedule_totals`（期次表，非行域）、
  释放量计算与 JOIN 查询、行写入。
- 验收：`test_sales_contract_guard.py` 39 passed。
- **B2 完成**：`purchase_order` / `sales_order` / `sales_quotation` / `requisition` /
  `purchase_contract` / `sales_contract` 六对象各自独立提交。B2 结论：
  - 六个对象的读路径均已走 `LineItems`；父键差异统一用「读后显式别名」处理，
    未改任何基类契约；
  - 行金额、取价、校验、期次、步长编号（10 号步进 / 非数字行号过滤）全部保留，
    未做语义改写；
  - 失败兜底（guard 的 fail-open）逐个保留，未因迁移收紧或放宽。

---

## 17. 通用化再盘点（2026-11-24，审计结论，未改业务代码）

> 口径：只回答两个问题——「新 BO 还要手写什么」「同一语义是否只有一个可执行真源」。
> 证据均来自当前工作区代码；本轮只读，不改业务代码。

### 17.1 已通用化能力（新 BO 应直接复用，禁止再写一份）

| 能力 | 单一入口 | 状态 |
|---|---|---|
| 单表读写 / 租户 / 列白名单 / 审计 / 事务 | `meta/core/meta_repository.py` | 已落地（P4-1 / P4-5b） |
| 行明细读行 / 续号 / 插行 | `meta/core/line_items.py` | 已落地，11 对象接入（§16.10–16.20） |
| 状态写入（guard / CAS / effects / reason） | `meta/core/state_action.py` | 已落地（G1 / T1 / T4） |
| 声明式动作（含审批投影） | `meta/core/generic_action.py` | 已落地（G4 / G-A / G-B / G-B3） |
| service 调用型动作（handler 声明化） | `meta/core/service_action.py` | 已落地（R1b） |
| 取号声明消费 | `meta/core/declaration_consumers.py:49-74` → `meta/services/document_number_service.py` | 已落地 |
| 统一错误出口（Flask 级） | `meta/core/error_handlers.py:154` | 已落地，但未识别领域异常（见 17.3-1） |
| 领域错误基类 / 错误码→HTTP 表 | `meta/core/bo_error.py`、`meta/core/error_mapping.py` | 已建，业务侧采用率≈0 |

结论：**新 BO 的读写、取号、状态、动作、审计已有单一入口**；剩余重复集中在「错误契约」「取号旧路径」「状态包装旧对象」「租户样板旧服务」。

### 17.2 仍存在的重复点（按可收敛度排序）

| # | 重复模式 | 证据 | 规模 |
|---|---|---|---|
| 1 | 错误码→HTTP 状态存在**两张表** | `error_mapping.py:20-73`（仅 platform_check/scaffold/tests 使用，grep 11 处） vs `error_codes.py:141` `ERROR_HTTP_STATUS`（被 `error_handlers.py:23`、`_response_contract.py:58` 使用），另有 `_response_contract.py:64` 第三处历史别名 | 2 张表 + 1 别名表 |
| 2 | 领域异常不进全局出口，API 层手工映射 | `error_handlers.py:161-165` 非 `HTTPException` 一律 500；`BoDomainError.http_status`、`http_status_for()` 无人调用；`meta/api` 中 `except ... as` 598 处 / 79 文件 | 598 处，新增 BO 自定义 API 会被迫复制 |
| 3 | 状态写入包装残留 | `consignment_settlement_service.py:100`、`customer_invoice_service.py:3162`、`inventory_count_service.py:856`、`quality_inspection_service.py:139`、`supplier_negotiation_service.py:112`、`transfer_order_service.py:1195`、`work_order_service.py:1316` | 7 处（原 16） |
| 4 | 取号实现 5 套 | `inventory_document_sequence.py:48`、`demand_entry_service.py:119`、`quality_inspection_service.py:166`、`variant_item_materialize_service.py:257`、`number_sequence_engine.py` | 5 套 / 9 文件引用 |
| 5 | 审批投影手写 | `meta/services` 中 `approval_status|approved_by|approved_at` 146 处 / 23 文件；声明式能力已在 `generic_action.py:96-229`，但只覆盖部分 `action_runtime` | 146 处 |
| 6 | 租户 / 取行 / 插行样板 | `_tenant_scope`：`sales_order_guard_service.py:354`、`purchase_order_guard_service.py:120/953`、`org_service.py:47`、`engineering_change_service.py:175`、`data_permission_service.py:51`；模块级变体 6 处（`pricing_service.py:53`、`allocation_service.py:36`、`print_repository.py:76`、`workflow_engine.py:57/70`、`user_api.py:42`）；`_fetch_one/_fetch_all/_insert` 10 处 / 8 文件 | 12 + 10 处 |
| 7 | BO→取号码表写死在 Python | `meta/core/bo_completeness.py:43-244` 逐个 BO 写 `numbering: 'PC'/'CT'/...` | 8 个 BO |
| 8 | 「registry→schema 文件回落」读取重复（与取号无关） | `state_machine_loader.py:10` 注释声称与 `document_number_service._read_numbering` 同口径，但模块内已无 numbering 代码；实际重复是两处各自的 registry→YAML 回落加载 | 2 处读取 + 1 处过期注释 |
| 9 | 行表读取残留 | `FROM *_lines`：`meta/services` 31 文件 / 80 处（R2 后基线） | 多为 JOIN / 聚合 / 跨对象 |

### 17.3 单一事实缺口（违反「一个语义一个真源」）

- **S-a 错误状态码双源**：`error_mapping.KNOWN_HTTP_STATUS` 与 `error_codes.ERROR_HTTP_STATUS` 可给出不同状态码；G6 只检查前者，运行时用后者 → 检查通过 ≠ 线上正确。
- **S-b 声明能力与执行脱节**：G2 基类、G6 映射表已建，但执行入口（`error_handlers`）不消费，等于「设计了但没接线」。
- **S-c 新 BO 完整性仍要改代码**：`bo_completeness.py` 的码表是 Python 常量，新增 BO 必须改代码，与「元数据驱动」冲突。

### 17.4 分层结论与批次建议

**A 级：单点替换、可零行为变化，先做**

| 批次 | 内容 | 涉及文件 | 验收 |
|---|---|---|---|
| R3-1 | 错误码单一真源：`error_mapping` 改为从 `error_codes` 派生（或删表保留 `http_status_for` 薄封装），`_response_contract` 别名表并入 | `error_mapping.py`、`error_codes.py`、`_response_contract.py` | `python -m meta.tools.platform_check --table-const` ERROR 0；`python d:\filework\test.py --file meta/tests/test_error_mapping.py`；`--file meta/tests/test_error_contract.py` |
| R3-2 | 全局出口识别领域异常：`error_handlers` 增加 `code/http_status` 分支，未登记码仍 500，保留 `PLATFORM_ERROR_CONTRACT_MODE=off` 回滚 | `meta/core/error_handlers.py` | 同上 + `--file meta/tests/test_error_contract.py`；新增 2 条用例（BoDomainError→409、未知码→500） |
| R3-3 | `bo_completeness` 码表元数据化：从 BO YAML / 声明读取，Python 只保留读取逻辑 | `bo_completeness.py:43-244` | `python -m meta.tools.platform_check --strict` 0 error |
| R3-4 | 声明读取单一入口：抽 `load_declaration(object)`（registry 优先、YAML 回落），`state_machine_loader` 与 `document_number_service` 共用；同时修正 `state_machine_loader.py:10` 过期注释 | `meta/core/declaration_loader.py`（新增）、`state_machine_loader.py`、`document_number_service.py` | `test.py --file meta/tests/test_rule_catalog_states_numbering.py` + `test_number_sequence.py` + `test_document_lifecycle.py` |

**B 级：需小设计或逐对象验证**

| 批次 | 内容 | 影响面 | 验收 |
|---|---|---|---|
| R3-5 | 7 处状态包装改 `apply_state`（逐对象、逐提交） | 7 服务 | 各对象测试 + `test.py --file meta/tests/test_state_action.py` |
| R3-6 | 取号统一到 `document_number_service`（4 套旧实现） | 4 服务 / 9 引用 | `test_inventory_issue_service.py`、`test_inventory_count*`、报价/需求相关用例 |
| R3-7 | 审批投影声明化：先挑 4 个纯投影动作（submit/withdraw/reject 无副作用者），其余保留并写 `reason` | 23 文件 / 146 处中约 1/3 | `test_action_kernel.py` + `test_generic_api_mode.py` |
| R3-8 | `BoServiceBase`（`repo` + `lines` + `transition` + `transaction`）供 `scaffold_bo` 产物使用；若脚手架产物已满足则只做基类 | 新 BO 服务 ≤30 行 | `test.py --file meta/tests/test_scaffold_bo.py` |
| R3-9 | 租户样板只迁仍在演进的 3 个服务（`engineering_change` / `org_service` / `work_order`） | 3 服务 | 各自测试；guard 服务不动 |

**C 级：明确不抽象（维持现状）**

- 域规则守卫（`purchase_order_guard` R-PO-8/12、`sales_order_guard`、各 `*_guard_service`）。
- 算法域：`allocation_service`、`pricing_service`、`purchase_pricing_service`、`amount_recalc`、反冲/红冲编排。
- 行表 JOIN / 聚合 / 跨对象读取（R2 后剩余 80 处中的绝大多数）。
- 跨对象效果 `doc_flow`、审批流实例、反冲链路。

### 17.5 量化目标（本轮审计后）

| 指标 | 现状 | 目标 |
|---|---|---|
| 错误码→HTTP 表 | 2 张 + 1 别名表 | 1 张 |
| 领域异常全局映射 | 0（全落 500） | 1 处入口，服务/API 零手写 |
| 状态包装 | 7 | 0 |
| 取号实现 | 5 套 | 1 套（声明驱动） |
| BO 完整性码表 | Python 常量 | YAML/配置 |
| 新 BO 服务手写量 | 参考 §6（≤30 行） | 保持 ≤30 行，含审批/取号零样板 |

### 17.6 执行纪律与待确认

- 工作区存在他人未提交改动（61 个文件），本轮及后续批次**只 add 本任务文件**、`commit --no-verify`，禁 stash 他人改动。
- 每批次单独提交，测试统一入口 `python d:\filework\test.py`；`platform_check` 沿用既有 flag（`--table-const` / `--strict` / `--transitions`）。
- 待用户确认：①是否按 R3-1 → R3-2 → R3-3 → R3-4 顺序实施 A 级；②B 级是否从 R3-5（状态包装 7 处）开始；③`scaffold_bo` 当前产物是否需要补 `MetaRepository`/`LineItems` 模板。

---

## 18. R3 实施细化方案（2026-11-24，待执行）

### 18.0 总原则

1. 每批一个提交；提交前只 `git add` 本批文件（工作区有他人 61 个未提交文件，禁 stash）。
2. 先补测试再改实现；每批结束跑 `python d:\filework\test.py --failed` 串行确认。
3. 行为变化只允许「错误状态码从 400 修正为声明值」这一处（R3-1），其余批次零行为变化。
4. 回滚手段统一为 `PLATFORM_ERROR_CONTRACT_MODE=off`（R3-1/R3-2）与逐提交 revert；不新增开关。
5. 存量已知失败 2 条（transfer_order org mismatch、shipment_return reconcile）不归因本方案，保持原样。

### 18.1 R3-1 错误码单一真源

**现状缺陷**：`_response_contract.error_response` 的缺省状态只查 `error_codes.ERROR_HTTP_STATUS`，查不到回落 400；因此 `E_VERSION_CONFLICT`（表里 412）、`E_TRANSITION_GATE_FAILED`（409）、`DOCUMENT_NUMBER_UNAVAILABLE`（503）在调用方不显式传 status 时全部返回 400。

**改动**

| 文件 | 具体改动 |
|---|---|
| `meta/core/error_mapping.py` | ① 顶部 `from meta.core.error_codes import ERROR_HTTP_STATUS as _PLATFORM_STATUS`；② 原 `KNOWN_HTTP_STATUS` 字面量改名为 `BO_HTTP_STATUS`，**只保留枚举表没有的领域码**（`E_*`、`OBJECT_NOT_*`、`PARENT_FIELD_IMMUTABLE`、`HAS_CHILDREN`、`FIELD_NOT_EDITABLE`、`DOCUMENT_NUMBER_UNAVAILABLE`、`ORG_NOT_RESOLVED` 等）；③ 合并：`KNOWN_HTTP_STATUS = {**_PLATFORM_STATUS, **BO_HTTP_STATUS}`；④ 同键不同值 → import 时 `logger.error` 且以**枚举表为准**，`platform_check` 报 ERROR；⑤ `http_status_for` 语义不变（未知回 500） |
| `meta/api/_response_contract.py` | `error_response` 缺省状态改为 `KNOWN_HTTP_STATUS.get(final_code, 400)`（import `KNOWN_HTTP_STATUS`）；`_LEGACY_CODE_ALIASES` 保留（历史码收敛），不并入状态表 |
| `meta/tools/platform_check.py` | 覆盖率检查改读合并后的 `KNOWN_HTTP_STATUS`（若已 import 则无需改，仅验证） |

**删除清单（逐个核对后才删）**：`NOT_FOUND`、`STATE_MACHINE_VIOLATION`、`INVALID_QUERY` 等若已在 `ErrorCode`，从 `BO_HTTP_STATUS` 删除；`unauthorized/forbidden/token_*` 小写键在枚举表中为同名小写，保留枚举侧。

**新增测试**（`meta/tests/test_error_mapping.py`）

- `test_no_conflict_between_platform_and_bo_tables`：同键状态必须一致。
- `test_domain_code_status`：`http_status_for('E_VERSION_CONFLICT') == 412`、`('E_TRANSITION_GATE_FAILED') == 409`、`('DOCUMENT_NUMBER_UNAVAILABLE') == 503`。
- `test_unknown_code_falls_back_500`：保持现状。

**新增测试**（`meta/tests/test_error_contract.py`）

- `error_response('x', error_code='E_VERSION_CONFLICT')` → 412；不传 error_code → 400（零变化）。

**验收**

```
python -m meta.tools.platform_check --table-const
python d:\filework\test.py --file meta/tests/test_error_mapping.py
python d:\filework\test.py --file meta/tests/test_error_contract.py
```

### 18.2 R3-2 全局出口识别领域异常

**改动**（仅 `meta/core/error_handlers.py`）

新增 `_domain_response(exc)`，在 `register_error_handlers` 的 `Exception` 分支中、`_build_unhandled_response` 之前调用：

```python
code = str(getattr(exc, 'code', '') or '')
if not code or code not in KNOWN_HTTP_STATUS:
    return None                      # 未登记 → 维持 500 现状
status = exc.__dict__.get('http_status') or KNOWN_HTTP_STATUS[code]
message = getattr(exc, 'message', '') or str(exc)
```

- 只认**已登记码**：`BoDomainError` 类默认 `http_status=409` 不得绕过登记表；未登记码（含 `META_REPO_INVALID` 等内部错）仍 500。
- 4xx：`logger.info`，`details` 恒为 `None`；5xx：`logger.error`，非生产才附异常类型。
- `error_contract_mode() == OFF` → `_legacy_response(status, type(exc).__name__, message)`。
- 调 `_observe_error(status, code)`，保持告警/指标口径。
- 消息只取 `exc.message`（`BoDomainError` 已定义）；无 `message` 的异常不进入本分支。

**新增测试**（`test_error_contract.py`）

1. 路由内抛 `BoDomainError('x', code='E_VERSION_CONFLICT')` → 412，`error_code` 原样输出。
2. 抛 `BoDomainError('x', code='E_NOT_REGISTERED')` → 500 `internal_error`，不泄露原 message。
3. `PLATFORM_ERROR_CONTRACT_MODE=off` → 旧式 `{success:false,error,message,status_code}`。
4. 非生产 + 409 → 响应无 `traceback` 字段。

**明确不做**：不批量删除 `meta/api` 现有 598 处 `except`；新端点/新 BO 依赖全局出口即可，旧端点按需增量清理。

**验收**：R3-1 三条命令 + `python d:\filework\test.py --file meta/tests/test_action_executor_error_translation.py`。

### 18.3 R3-3 种子要求元数据化

**新增** `meta/config/bo_seed_requirements.yaml`：

```yaml
requirements:
  purchase_contract:
    types: [[header, PC], [line, PCL_STD], [line, PCL_SVC]]
    numbering: PC            # 省略 = 从 BO YAML 顶层 numbering 派生；显式 null = 不适用
    permissions: [...]
    doc_flow_rules: [...]
    doc_flow_source_bo: [...]
    control_parameters: [...]
    approval_policy: PC_APPROVAL_DEFAULT
exemptions:
  fulfillment_order:
    reason: ...
    owner: platform-metadata
    justification: ...
    approved_by: PM
    expire_date: 2027-03-31
```

**改动 `meta/core/bo_completeness.py`**

1. `BO_SEED_REQUIREMENTS` / `EXEMPTIONS` 改为 `_load_requirements()` 的返回值（模块级常量保留同名，兼容测试与调用方）。
2. 加载规则：文件缺失或顶层键非法 → 抛 `RuntimeError`（禁止静默空表）；`requirements` 项出现未知键 → ERROR。
3. `numbering` 键缺省时读 `get_meta_object(bo).numbering`（与取号同一真源）；显式 `null` 记为「不适用」。
4. `EXEMPTIONS` 校验：字段齐全、`expire_date` 可解析、过期恢复 ERROR（沿用现有逻辑）。
5. `--check` 输出格式与 Level 不变。

**验收**

```
python -m meta.core.bo_completeness --check
python d:\filework\test.py --file meta/tests/test_bo_completeness.py
python d:\filework\test.py --file meta/tests/test_metadata_completeness.py
```

> **已实施（2026-11-24）**：`BO_SEED_REQUIREMENTS`/`EXEMPTIONS` 已迁入
> `meta/config/bo_seed_requirements.yaml`，Python 仅加载与判定；未知 requirements
> 键记为 `config_issues`（`--check` 报 ERROR）。`numbering` 派生值口径为编号**序列**
> code，因此 `_check_numbering` 增加回落：显式值优先按头类型 code 校验，找不到时
> 再按「序列 code → 头类型是否绑定」校验。

### 18.4 R3-4 声明读取单一入口

**新增** `meta/core/declaration_loader.py`：

```python
def load_declaration(object_type: str) -> dict | None:
    """registry 优先；未加载时读 meta/schemas/{id}.yaml（yaml_compat）。"""
```

- `state_machine_loader` 与 `document_number_service._read_numbering` 改为调用它，各自只保留「取需要的键」。
- `document_number_service` 保留 `_read_numbering` 名称（内部转调），避免外部 import 断裂。
- 删除 `state_machine_loader.py:10` 的过期注释，改为「声明读取见 declaration_loader」。
- 缓存策略沿用调用方现有 cache（不新增全局缓存，避免测试间串数据）。

**验收**

```
python d:\filework\test.py --file meta/tests/test_rule_catalog_states_numbering.py
python d:\filework\test.py --file meta/tests/test_number_sequence.py
python d:\filework\test.py --file meta/tests/test_document_lifecycle.py
```

> **已实施（2026-11-24）**：为让 `load_declaration` 真正「registry 优先」，
> `MetaObject` 增加 `raw_declaration`（加载期快照，`repr=False/compare=False`），
> 由 `parse_meta_object` 写入；未注册时读 YAML 并进程内缓存。
> `state_machine_loader.reload()` 同时清空该缓存。新增
> `meta/tests/test_declaration_loader.py`（3 条 L0 用例）。

### 18.5 R3-5 状态包装 7 处 → `apply_state`

| 对象 | 文件:行 | 回归测试 |
|---|---|---|
| consignment_settlement | `consignment_settlement_service.py:100` | `test_consignment_settlement_match.py` |
| customer_invoice | `customer_invoice_service.py:3162` | `test_customer_invoice_service.py`、`test_customer_invoice_actions.py` |
| inventory_count | `inventory_count_service.py:856` | `test_inventory_count_service.py`、`test_inventory_counting_freeze.py` |
| quality_inspection | `quality_inspection_service.py:139` | `test_quality_inspection_service.py` |
| supplier_negotiation | `supplier_negotiation_service.py:112` | `test_supplier_negotiation_guard.py`、`test_supplier_negotiation_seeds.py` |
| transfer_order | `transfer_order_service.py:1195` | `test_transfer_order_service.py`、`test_transfer_order_guard.py` |
| work_order | `work_order_service.py:1316` | `test_work_order_service.py`、`test_work_order_production.py` |

**逐文件步骤**

1. 读包装函数，确认它只做「读当前状态 → 校验 → UPDATE status/updated_at → 事件」。
2. 若还有额外写入，先拆：额外字段走 `extra_fields`，副作用走 `effects`，拆不动的留在本对象并记 `reason`。
3. 包装体改为 `apply_state(self.ds, OBJECT, TABLE, action, record_id, error_factory=...)`；保留原错误类与错误码。
4. `grep` 确认包装函数无其他调用后删除；有调用则保留为一行转调。
5. 对象测试 + `test_state_action.py` 全绿后提交，**一个对象一个提交**。

> **盘点结论（2026-11-24）**：7 处包装已在 P4-0 / P4-2 全部改为 `apply_state`
> 的一行转调（保留各域 `error_factory` 与错误码），无旧 SQL 状态写入残留；
> 逐对象提交的要求由那两批承担，本批次无需再改代码。验收见 §18.11。

### 18.6 R3-6 取号统一（范围修正为 3 套）

| 项 | 处理 |
|---|---|
| `inventory_document_sequence.py:48`（inventory_count/adjustment/reservation） | 三个 YAML 已有 `document.number_field` 但无 `document.numbering`；补 `numbering: {code: <序列>, pattern: ...}`，让 `resolve_document_numbering` 返回含 `code` 的配置 |
| `demand_entry_service.py:119` | 改调 `NumberSequenceEngine.allocate(resolve_document_numbering('demand_entry'))` |
| `quality_inspection_service.py:166` | 同上 |
| `variant_item_materialize_service.py:257` | **归类 C（物料变体命名算法）**，不统一 |

**关键约束**：`NumberSequenceEngine.allocate` 禁止在调用方事务内执行（`number_sequence_engine.py:135-138`）。实施时把取号调用**提升到 `with transaction()` 之前**；若当前调用点在事务内，先调整边界再替换，禁止 `peek` 代替。

**验收**

```
python d:\filework\test.py --file meta/tests/test_number_sequence.py
python d:\filework\test.py --file meta/tests/test_inventory_count_service.py
python d:\filework\test.py --file meta/tests/test_seeds_multi_numbering.py
python d:\filework\test.py --file meta/tests/test_quality_inspection_service.py
```

> **已实施（2026-11-24，部分）**：`inventory_count` / `inventory_adjustment` 在
> `document.numbering` 补 `code + pattern`；`inspection` 在顶层 `numbering` 补
> `code + pattern`。**事实修正**：`inventory_reservation` 并无 `document` 六件套，
> 故只增加顶层 `numbering`（不伪造 document 声明）。
>
> **替换引擎项暂缓（R3-6b）**：`demand_entry_service._next_document_no` 与
> `quality_inspection_service._next_no` 的调用点均在调用方事务内（create/submit
> 拦截器、收货过账逐行建检验单），而 `NumberSequenceEngine.allocate` 硬性拒绝事务内
> 取号；一张收货单还可能生成多张检验单，无法在事务外预取固定数量。需先做
> 「取号边界上提 + 批量预取」专项，禁止退化为 `peek`。验收：上述 91 passed。

### 18.7 R3-7 审批投影声明化（先盘点后改）

1. 盘点：`grep -n "handler" meta/schemas/*.yaml` 与 `grep -n "approval_status\|approved_by\|approved_at" meta/services/*.py`，输出「动作 → handler → 写入字段」清单，判定是否纯投影（只写 `approval_status / approver_field / decided_at_field / copy_fields`）。
2. 纯投影动作改 YAML `action_runtime` 选项（`generic_action.py:241-242` 已支持）：`approval_status`、`approval_only`、`approval_from`、`approver_field`、`decided_at_field`、`copy_fields`、`require_status`。
3. 首批目标 4 个：`service_request.approve/reject`、`requisition.approve/reject`（若仍带 handler）；不足 4 个则从合同/报价审批中补，**以盘点清单为准**。
4. 有跨对象副作用（回写上游、生成下游）的动作保留 handler，并补 `reason`。

**验收**：`test_action_kernel.py`、`test_generic_api_mode.py`、对应对象审批测试；`platform_check --actions`（若 flag 不存在则用 `--strict`）。

> **盘点结论（2026-11-24）**：`sales_contract` / `purchase_order` / `sales_quotation`
> 审批动作已声明为 `approval_status + approval_only/copy_fields` 通用投影；
> `service_request` / `requisition` 的 approve/reject 是 `type: state_transition`
> （`before_update` 通用状态机），对象无 `approval_status` 字段、无 handler。
> 4 个目标动作的纯投影 handler 已不存在，R3-7 无需代码改动。

### 18.8 R3-8 脚手架补 repo/lines

**改 `meta/tools/scaffold_bo.py:render_service`**

1. 生成头加 `from meta.core.meta_repository import MetaRepository`；YAML 声明 `document.line_object` 时加 `from meta.core.line_items import LineItems`。
2. 构造器：`self.repo = MetaRepository(data_source, OBJECT_TYPE)`；有行对象时 `self.lines = LineItems(data_source, OBJECT_TYPE)`。
3. 删除生成的 `TABLE = '{table}'` 常量；`apply_state` 的 table 参数改 `self.repo.table`，事务改 `with self.repo.transaction():`。
4. `render_test` 增加 2 条断言：`service.repo.table == '<table>'`；声明行对象时 `service.lines.line_object_id == '<line>'`。

**验收**

```
python -m meta.tools.scaffold_bo --id demo_bo --dry-run
python d:\filework\test.py --file meta/tests/test_scaffold_bo.py
```

> **已实施（2026-11-24）**：`render_service` 注入 `MetaRepository`（声明
> `document.line_object` 时再注入 `LineItems`），删除生成的 `TABLE` 常量，
> `apply_state` / 事务改用 `self.repo.table` / `self.repo.transaction()`；
> `render_test` 增加仓储/行对象接线断言。`test_scaffold_bo.py` 5 passed，
> 临时对象 `--dry-run` 输出两文件路径正常。

### 18.9 R3-9 租户样板（只迁 3 个演进中服务）

| 文件 | 迁移点 | 保留 |
|---|---|---|
| `engineering_change_service.py` | `_tenant_scope:175`、`_fetch_one:185`、`_fetch_all:189`、`_insert:192` → `MetaRepository` | 变更单业务校验、审批编排 |
| `org_service.py` | `_tenant_scope:47` → 仓储租户谓词 | 组织树算法、非租户表判断 |
| `work_order_service.py` | `_fetch_one:1373` → `repo.fetch` | 工序/派工算法；R3-5 已完成后再动 |

**不迁**：`purchase_order_guard`、`sales_order_guard`、`data_permission`、`pricing`、`allocation`、`print_repository`、`workflow_engine`（C 级）。

> **盘点结论（2026-11-24）**：三项均不适用 / 已满足——`org_service._tenant_scope`
> 已委托平台 `tenant_sql_guard.tenant_condition`（单一真源在平台层，无重复谓词）；
> `work_order_service` 无 `_fetch_one`（行号漂移，仅有带列可用性回退的 `_insert`，
> 属历史兼容，换仓会改变行为）；`engineering_change_service` 的 39 处辅助函数跨
> `engineering_changes / item_structures / ...` 多表且 `_insert` 带列回退，
> `MetaRepository` 只按单 BO 构造、无 table→object 反查。迁移需先补反查与多表语义，
> 收益低于风险，转 R3-9b（可选，不阻塞本 spec）。

**验收**：`test_engineering_change.py`、`test_org_service.py`、`test_org_service_edge.py`、`test_work_order_service.py`。

### 18.10 执行顺序与提交拆分

```
R3-1 ──▶ R3-2 ──▶ R3-3 ──▶ R3-4 ──▶ R3-5(7 个提交) ──▶ R3-6 ──▶ R3-7 ──▶ R3-8 ──▶ R3-9
```

- R3-1、R3-2 必须相邻（同一错误链路，合跑一次全量 `--failed`）。
- R3-5 与 R3-9 都改 `work_order_service.py`，必须先 R3-5 后 R3-9。
- 每批提交信息格式：`refactor(r3-N): <一句话>`，body 写明「行为变化：无」或「行为变化：<码> 400→<声明值>」。

### 18.11 全量验收清单

```
python -m meta.tools.platform_check --table-const     # ERROR 0，WARN 不超过 264
python -m meta.core.bo_completeness --check           # ERROR 0
python d:\filework\test.py --failed                   # 串行，0 新增失败
python d:\filework\test.py --all                      # 收尾一次；并发假失败再跑 --failed
```

- 允许保留的既有失败仅 2 条（`test_transfer_order_tbd.py::test_receipt_rejects_org_mismatching_po_legal_entity`、`test_shipment_return_doc_flow.py::test_reconcile_detects_orphan_return_txn_and_dangling_edge`）。
- 任一批次出现新增失败 → 先 revert 该批，不跨批修复。

### 18.12 明确不做

- 不重写 `action_runtime` 全部 handler；不为算法域建通用表达式引擎。
- 不迁移 `FROM *_lines` 的 JOIN/聚合查询；不抽象 guard 规则。
- 不动前端代码；不改 `skip_generic_api` 的 10 个对象。
- 不引入新的全局开关；回滚只用既有 `PLATFORM_ERROR_CONTRACT_MODE`。



