# Spec：财务域 Phase 0 —— 会计事件与过账契约（C 混合型）

- 文档版本：v0.1
- 日期：2026-12-03
- 状态：待确认（Spec + RFC 合并稿）
- 范围裁决：**Phase 0（契约先行，不建总账）+ C 混合型（按法人 internal / external 混用）**
- 关联：
  - [设计稿：财务模块边界与过账架构](spec-project-g15-finance-boundary-2026-11-04.md)（本稿是其 Phase 0 的实施级细化）
  - [TODO_LONGTERM.md §19 期初建模](../TODO_LONGTERM.md)（§19.2 明确后置，不在本期）
  - [返利域 P2 已提交](../../meta/services/rebate_settlement_service.py)（`doc_effect` 声明存在，但首期不过总账）

---

## 1. 背景与目标

### 1.1 背景

- 财务域目前**零对象落地**：`meta/schemas/` 中不存在 `ledger / gl_account / posting_rule / accounting_event / journal_entry / fiscal_period` 等 YAML。
- [g15 设计稿](spec-project-g15-finance-boundary-2026-11-04.md) 是 v0.1「仅研究」结论稿，缺少实施级字段、状态机、事件契约与验收判据，无法直接拆任务。
- 业务侧已具备接入条件：收货、发料、报工、完工、发货五类动作均已落库；`event_outbox`、`currency_rate` 快照、`tax_code/tax_rate`、`org_legal_entity`、`calendar`、`number_sequence`、`dimension_object_mapping` 均可复用。
- 风险现状：若继续按域各自写财务字段，将退化到 g15 §1 的失败模式 A/B/D（各自建账、事后补录、规则代码化）。

### 1.2 业务目标

1. 建立「业务动作 → 会计事件 → 过账规则 → 凭证草稿」的确定性链路，**Phase 0 只到草稿，不落 `journal_entries`**。
2. C 混合型下，同一套契约同时服务「平台自建账（internal）」与「外部财务系统（external）」两类法人，杜绝双账。
3. 规则元数据化：换客户/换科目只改 YAML 数据，不改 Python。

### 1.3 涉众目标

| 涉众 | 目标 |
|---|---|
| 总账会计 | 能导出可人工核对的凭证草稿；差异可定位到具体事件 |
| 财务经理 | 能按法人确认 internal / external 边界，外部账冻结平台写入口 |
| 实施顾问 | 科目表、规则、维度模板全部可配置，无需发版 |
| 平台研发 | 五类动作按统一契约接入，新增动作不改核心 |
| 审计 | 事件不可变、可回溯到业务单据；规则版本可复现历史结果 |

---

## 2. 需求类型总览

| 类型 | 适用 | 来源 |
|---|---|---|
| 业务需求 | 是 | g15 §0–§3；用户裁决 Phase 0 + C 混合 |
| 用户/涉众需求 | 是 | §1.3 |
| 解决方案需求 | 是 | §9 RFC |
| 功能需求 | 是 | §3 FR-001 ~ FR-012 |
| 非功能需求 | 是 | §4 NFR-001 ~ NFR-007 |
| 外部接口需求 | 是 | §5 IF-001 ~ IF-005 |
| 过渡需求 | 是 | §6 TR-001 ~ TR-003 |

---

## 3. 功能需求

### FR-001 账簿配置与唯一性守卫
- **描述**：系统 MUST 提供 `ledger` 对象，按法人配置记账主体；同一法人同一 `ledger_type` 只能有一个账簿；`primary` 的 `ledger_scope` 决定该法人走 internal 还是 external。
- **字段**：`code / name / legal_entity_id / ledger_type(primary|secondary|consolidation) / ledger_scope(internal|external) / functional_currency_id / fiscal_calendar_id / external_system_id(可空) / status(active|inactive)`。
- **接受标准**：
  - 同一 `legal_entity_id` 再建第二个 `primary` → 拒绝，错误码 `LEDGER_PRIMARY_EXISTS`。
  - `ledger_scope=external` 且 `external_system_id` 为空 → 拒绝，`LEDGER_EXTERNAL_SYSTEM_REQUIRED`。
  - `external` 法人的平台写入口（未来凭证/期间）一律拒绝，仅允许生成待推送草稿。
- **优先级**：Must
- **类型**：功能 / 业务规则
- **来源**：g15 §3.2–§3.3；用户裁决 C 混合型

### FR-002 科目表与叶子校验
- **描述**：`gl_account` 按账簿维护科目树；只有叶子科目可被规则引用；`normal_balance` 决定余额方向。
- **字段**：`ledger_id / code / name / parent_id / account_type(asset|liability|equity|revenue|expense) / normal_balance(debit|credit) / is_leaf / external_account_code(可空) / valid_from / valid_to / status`。
- **接受标准**：
  - `(ledger_id, code)` 唯一。
  - 父节点形成环 → 拒绝，`GL_ACCOUNT_CYCLE`。
  - 规则引用非叶子科目 → 发布校验失败，`GL_ACCOUNT_NOT_LEAF`。
  - 被启用规则引用的科目禁止 `inactive`，`GL_ACCOUNT_IN_USE`。
- **优先级**：Must
- **类型**：功能
- **来源**：g15 §5.2

### FR-003 过账规则版本化
- **描述**：`posting_rule` 表达「事件类型 + 条件 → 凭证模板」；规则为版本化数据，历史事件永不重算。
- **字段**：`ledger_id / code / name / event_type / condition_key / priority / valid_from / valid_to / rule_version / status(draft|active|retired)`。
- **接受标准**：
  - 同一 `(ledger_id, event_type, condition_key)` 的生效区间不可重叠，`POSTING_RULE_OVERLAP`。
  - 修改已 `active` 规则 → 自动生成 `rule_version+1` 的新记录，旧版本置 `retired`，历史草稿的 `rule_version` 不变。
  - 匹配顺序：`priority` 升序 → `valid_from` 降序 → 首个命中即用。
- **优先级**：Must
- **类型**：功能 / 业务规则
- **来源**：g15 §5.2、§6.3

### FR-004 规则行与表达式白名单
- **描述**：`posting_rule_line` 定义借贷方向、科目来源、金额来源、维度模板；表达式只允许白名单 token，禁止脚本引擎。
- **字段**：`rule_id / line_no / side(debit|credit) / account_source(fixed|event_account) / account_id / amount_source / balance_group / project_source / task_source / org_source / rounding_scale`。
- **白名单 `amount_source`**：`event.net_amount / event.tax_amount / event.gross_amount / event.qty / event.unit_cost / event.fx_amount / const:<decimal>`。
- **接受标准**：
  - 含白名单外 token → 发布失败，`POSTING_RULE_EXPRESSION_INVALID`。
  - 同一 `balance_group` 的借方合计与贷方合计必须**结构可配平**（同一 token 两侧各出现一次，或常量两侧相等），`POSTING_RULE_NOT_BALANCED`。
  - 每行 `side` 与 `account_id` 必填；`account_source=event_account` 时 `account_id` 可空但事件必须携带该科目。
- **优先级**：Must
- **类型**：功能 / 非功能约束
- **来源**：g15 §6.1–§6.2

### FR-005 会计事件采集（五类动作）
- **描述**：收货、发料、报工、完工、发货五类业务动作 MUST 在**同一数据库事务**内写入 `accounting_event`。
- **事件类型**：`goods_receipt / material_issue / work_report / production_completion / shipment`。
- **字段**：`ledger_id / event_type / source_bo / source_doc_id / source_doc_no / event_date / posting_date / currency_id / exchange_rate / rate_date / net_amount / tax_amount / gross_amount / qty / unit_cost / project_id(可空) / task_id(可空) / org_id / payload_json / idempotency_key / status(pending|accounted|skipped|failed) / rule_version / late_event / created_at`。
- **接受标准**：
  - 业务动作回滚 → 事件不得残留（同事务）。
  - 事件写入失败 → 业务动作必须回滚（同事务）。
  - `posting_date` 默认取 `event_date`；落入已关期间按 TBD-F4 后置，本期仅记录 `late_event=1`。
- **优先级**：Must
- **类型**：功能 / 集成
- **来源**：g15 §4 硬点 ①、§7

### FR-006 幂等与重放
- **描述**：`idempotency_key = sha256(ledger_id | event_type | source_bo | source_doc_id | revision_no)`，唯一索引；重复投递只保留一条事件。
- **接受标准**：
  - 同一事件重放 100 次 → 事件表 1 行、草稿结果一致。
  - 键冲突时返回既有事件，不报 500。
- **优先级**：Must
- **类型**：功能 / 非功能
- **来源**：g15 §4 硬点 ②、§7.2

### FR-007 规则匹配与凭证草稿
- **描述**：对 `pending` 事件按 FR-003 顺序匹配规则，生成**不落库**的凭证草稿（JSON/CSV）。
- **草稿内容**：`event_id / ledger_id / posting_date / rule_version / lines[{account_code, side, amount, currency_id, amount_func, rate_snapshot, project_id, task_id, org_id}] / totals`。
- **接受标准**：
  - 无匹配规则 → 事件置 `skipped`，原因 `NO_POSTING_RULE`，进入待处理工作台，禁止静默丢弃。
  - 草稿不得写入 `journal_entries`（Phase 0 无该表）。
  - 同一事件多次导出结果逐字节一致（允许输出格式差异，金额与行序一致）。
- **优先级**：Must
- **类型**：功能
- **来源**：g15 §9 Phase 0 退出条件

### FR-008 配平与草稿校验
- **描述**：草稿必须通过三项断言：每行仅一侧非零；`sum(debit_func) == sum(credit_func)`；科目为叶子。
- **接受标准**：任一断言失败 → 事件置 `failed`，错误码 `VOUCHER_NOT_BALANCED / VOUCHER_LINE_BOTH_SIDES / GL_ACCOUNT_NOT_LEAF`，并在工作台可见。
- **优先级**：Must
- **类型**：功能
- **来源**：g15 §5.4、§10 V3

### FR-009 规则静态校验
- **描述**：规则发布（`draft → active`）前执行静态校验。
- **校验项**：表达式白名单、科目存在且为叶子、区间不重叠、`balance_group` 完整、单账簿启用规则数 ≤ 80（> 60 告警）。
- **接受标准**：任一失败禁止发布；告警不阻断但写审计。
- **优先级**：Must
- **类型**：功能 / 质量
- **来源**：g15 §11 R2/R3

### FR-010 事件-单据每日对账
- **描述**：每日任务比对「业务单据数」与「会计事件数」，按 `event_type + 业务日期` 维度输出差异清单。
- **接受标准**：人为漏发 1 条事件，下一次对账 MUST 检出；差异清单可按单据号下钻。
- **优先级**：Should
- **类型**：功能 / 可观测性
- **来源**：g15 §11 R10

### FR-011 外部法人边界（C 混合型）
- **描述**：`ledger_scope=external` 的法人，平台只生成 `external_pending` 状态的凭证草稿，不计算法定口径、不提供凭证写入口。
- **接受标准**：外部法人调用任何未来凭证写入 API → 拒绝且审计；内部与外部法人可同库共存，互不影响。
- **优先级**：Must
- **类型**：功能 / 业务规则
- **来源**：g15 §3.2–§3.3

### FR-012 权限与审计
- **描述**：新增权限资源 `finance.ledger / finance.gl_account / finance.posting_rule / finance.accounting_event / finance.voucher_draft`；金额字段受字段级权限；`accounting_event` 追加写，财务字段不可改。
- **接受标准**：无权限不可读金额/规则；事件更正只能追加新事件（带 `reversal_of_event_id`）；全部写操作入审计。
- **优先级**：Must
- **类型**：功能 / 安全
- **来源**：g15 §11 R9；平台权限规范

---

## 4. 非功能需求

### NFR-001 事务一致性
- **描述**：事件与业务写必须同事务提交/回滚。
- **度量**：故障注入测试 100 次（业务回滚/事件失败各 50 次），零残留、零丢失。

### NFR-002 幂等性
- **描述**：同一事件重复处理不产生第二条事件或第二份不同草稿。
- **度量**：重放 100 次，事件数 = 1，草稿哈希一致。

### NFR-003 性能
- **描述**：事件采集不得显著拖慢业务动作；批量草稿导出可用。
- **度量**：单事件采集附加耗时 P95 ≤ 100ms（本地 SQLite 基准）；10 万事件批量导出 ≤ 30s；单账簿规则匹配 ≤ 5ms/事件。

### NFR-004 可复现
- **描述**：草稿保存 `rule_version` + 汇率/税快照，历史可重算。
- **度量**：改汇率、改规则后重导历史事件，金额与行序不变（V10 / V7）。

### NFR-005 可观测
- **描述**：事件状态分布、无规则事件数、对账差异数可查询；失败进工作台。
- **度量**：每日对账任务 + 指标接口可用；差异可定位到单据。

### NFR-006 安全
- **描述**：金额/规则字段权限隔离；跨法人数据隔离。
- **度量**：越权访问返 403；跨法人查询返回空。

### NFR-007 元数据驱动
- **描述**：对象、字段、状态、动作、权限、视图全部在 `meta/schemas/*.yaml` 声明，服务层只做编排。
- **度量**：schema lint 通过；代码中无裸表名/裸枚举。

---

## 5. 外部接口需求

### IF-001 配置类 API
- **类型**：API
- **入口**：通用元数据 CRUD `/api/v1/{ledger|gl_accounts|posting_rules|posting_rule_lines}`
- **动作**：`posting_rule.publish / retire`；`gl_account.activate / deactivate`
- **错误**：`LEDGER_PRIMARY_EXISTS / POSTING_RULE_OVERLAP / POSTING_RULE_NOT_BALANCED / GL_ACCOUNT_NOT_LEAF`

### IF-002 事件采集内部接口
- **类型**：服务内调用（非 HTTP）
- **入口**：`meta/services/finance/event_service.py::emit_event(ds, ledger_id, event_type, source, amounts, dimensions)`
- **行为**：同事务写入；返回 `event_id / status / idempotent`

### IF-003 草稿导出
- **类型**：API
- **入口**：`GET /api/v1/finance/accounting_events/{id}/voucher-draft`；批量 `POST /api/v1/finance/accounting_events/export`
- **响应**：JSON（默认）/ CSV；含 `rule_version`、行级金额与维度
- **错误**：`NO_POSTING_RULE / VOUCHER_NOT_BALANCED`

### IF-004 对账
- **类型**：CLI + API
- **入口**：`python -m meta.tools.finance_reconcile --date YYYY-MM-DD`；`GET /api/v1/finance/reconcile?date=`
- **输出**：差异清单（event_type、单据号、缺失方向）

### IF-005 外部投递契约（Phase 1 预留，本期不实现）
- **类型**：System Integration
- **约定**：复用 `event_outbox`；凭证草稿字段即未来投递报文最小集；`external_doc_link` 留待 Phase 1。

---

## 6. 过渡需求

### TR-001 迁移与种子
- **描述**：新增迁移建表 + 枚举 + 菜单 + 权限资源 + 编号规则；版本号以执行时最新版本为准（当前为 `v436`，预计 `v437+`）。
- **策略**：`verify` + 幂等；只新增不修改历史迁移。
- **回滚**：仅清理种子数据（菜单/权限/枚举），不删表、不删事件。

### TR-002 五动作灰度接入
- **描述**：按 `ledger_id` 开关控制事件采集；先「只记录事件」运行 1 个周期，再开启草稿生成。
- **策略**：`control_parameter` 开关 `finance_event_capture_enabled` / `finance_voucher_draft_enabled`；逐动作放量。
- **回滚**：关开关即停止采集，已采集事件保留可审计。

### TR-003 数据兼容
- **描述**：本期不改 `customer_invoice / vendor_invoice / inventory_transaction` 结构；AR/AP OPEN、库存估值、期初批次均后置（见 TBD-F4）。

---

## 7. 约束与假设

### 7.1 技术约束
- YAML 为唯一真源；服务层无裸表名、无裸枚举。
- 复用 `event_outbox`（不新建 outbox）、`currency_rate`（快照）、`calendar`、`tax_code/tax_rate`、`number_sequence`、`dimension_object_mapping`。
- Phase 0 **不建** `journal_entries / journal_lines / fiscal_period / opening_run / fixed_asset / gl_balances`。
- 不引入脚本引擎或通用维度引擎。
- 测试唯一入口 `python d:\filework\test.py --file <path>`；测试库用内存 SQLite。

### 7.2 业务约束
- 每法人一个 `primary`；C 混合允许不同法人分别 internal/external。
- Phase 0 不产出法定账簿；外部账以外部系统为准。
- 首期单功能币记账；多币种折算仅在事件层存快照（Phase 3 再展开）。

### 7.3 假设
| # | 假设 | 来源 |
|---|---|---|
| A1 | 五类动作均可取到 net/tax/gross/qty/unit_cost/currency 字段 | Assumed（TBD-F1 验证） |
| A2 | `org_legal_entity` 可由业务单据的 org 推导 | Assumed |
| A3 | 默认功能币 = `ledger.functional_currency_id` | Assumed |
| A4 | `gl_account` 按账簿各自维护（不跨账簿共享） | Assumed（TBD-F3） |

---

## 8. 优先级与里程碑

| ID | 需求 | 优先级 | 理由 |
|---|---|---|---|
| FR-001 | 账簿与唯一性 | Must | C 混合的边界基础 |
| FR-002 | 科目表 | Must | 规则依赖 |
| FR-003 | 规则版本化 | Must | 可复现前提 |
| FR-004 | 规则行/白名单 | Must | 配平与安全 |
| FR-005 | 五动作事件采集 | Must | Phase 0 主体 |
| FR-006 | 幂等 | Must | 硬点 |
| FR-007 | 草稿生成 | Must | Phase 0 退出条件 |
| FR-008 | 草稿校验 | Must | 可交付前提 |
| FR-009 | 静态校验 | Must | 防规则倒退 |
| FR-010 | 每日对账 | Should | 兜底观测 |
| FR-011 | 外部边界 | Must | 双账红线 |
| FR-012 | 权限审计 | Must | 合规 |

**里程碑**
- M0.1：FR-001/002 + 迁移骨架（账簿、科目可维护）
- M0.2：FR-003/004/009（规则可配、发布校验通过）
- M0.3：FR-005/006（五动作事件接入 + 幂等）
- M0.4：FR-007/008/010/011/012 + 草稿导出与验收（Phase 0 退出）

---

## 9. 变更/设计提案（RFC）

### 9.1 As-Is 分析
- **现状架构**：业务域各自落库；`doc_effect` 仅在少数对象（如 `rebate_settlement`）声明，但无统一事件与规则链路；`event_outbox` 已具备同事务入队/重试/死信/幂等键。
- **问题**：无会计事件 = 无法解释业务动作的会计含义；无规则元数据 = 每个域写死财务字段（失败模式 D）；无快照 = 历史不可复现（失败模式 B）。
- **相关代码路径**：`meta/core/event_outbox.py`（复用）；`meta/schemas/*.yaml`（新增 5 对象）；`meta/services/rebate_settlement_service.py`（本期仅登记事件，不接总账）。

### 9.2 目标状态
- **架构**：业务动作 → `accounting_event`（同事务）→ `posting_rule` 匹配 → 凭证草稿（内存/导出）→ （Phase 1 outbox 投递 / Phase 2 落 `journal_entries`）。
- **关键变化**：
  1. 新增 5 个财务对象（`ledger/gl_account/posting_rule/posting_rule_line/accounting_event`）。
  2. 五类动作接入 `emit_event`。
  3. 新增草稿导出与对账工具。
  4. 不改任何既有业务表结构。

### 9.3 详细设计
**模块**
```
meta/schemas/{ledger,gl_account,posting_rule,posting_rule_line,accounting_event}.yaml
meta/services/finance/{ledger_service,gl_account_service,posting_rule_service,event_service,voucher_draft_service}.py
meta/api/finance_api.py
meta/handlers/finance_handlers.py        # 每日对账任务
meta/migrations/v437__finance_phase0.py  # 表由 sync_schema 生成，迁移只补种子/权限/菜单
meta/tests/service/test_finance_*.py
```

**对象要点**

| 对象 | 表 | 关键约束 |
|---|---|---|
| `ledger` | `ledgers` | `unique(legal_entity_id, ledger_type)`；primary 唯一；external 必须绑 `external_system_id` |
| `gl_account` | `gl_accounts` | `unique(ledger_id, code)`；只有叶子可记账；无环 |
| `posting_rule` | `posting_rules` | `(ledger_id, event_type, condition_key)` 生效区间不重叠；版本递增 |
| `posting_rule_line` | `posting_rule_lines` | 借/贷二选一；`balance_group` 结构配平 |
| `accounting_event` | `accounting_events` | `idempotency_key` 唯一；追加写；`status/rule_version` |

**事件净额口径**：一律以「不含税净额」为主金额，税额单列；`gross_amount = net + tax`，不允许三值互相推导出矛盾（写入前校验）。

**主流程**
1. 业务动作在同一事务内调用 `emit_event(conn, ...)`。
2. `emit_event` 计算幂等键 → 查重 → 写 `pending` 事件。
3. 若 `finance_voucher_draft_enabled`：同步匹配规则并生成草稿；成功置 `accounted`，失败置 `failed/skipped`。
4. 导出接口按需生成 JSON/CSV；不落库。
5. 每日对账比对单据数与事件数。

**错误码**：`LEDGER_PRIMARY_EXISTS / LEDGER_EXTERNAL_SYSTEM_REQUIRED / GL_ACCOUNT_CYCLE / GL_ACCOUNT_NOT_LEAF / GL_ACCOUNT_IN_USE / POSTING_RULE_OVERLAP / POSTING_RULE_EXPRESSION_INVALID / POSTING_RULE_NOT_BALANCED / NO_POSTING_RULE / VOUCHER_NOT_BALANCED / VOUCHER_LINE_BOTH_SIDES`

### 9.4 备选方案

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A. 各业务域直接写凭证字段 | 快 | 失败模式 D，换客户改代码 | 拒绝 |
| B. 本期直接建总账（Phase 2 前置） | 一步到位 | 范围过大，期初/期间未定，风险高 | 拒绝 |
| C. 外部系统为准，不做平台事件 | 最省 | C 混合与运营决策需要平台能解释业务 | 拒绝 |
| D. 事件+规则契约，草稿不落库（本稿） | 范围可控、可对接、可演进 | 需五域接入 | **选定** |

### 9.5 实施与迁移计划
- **实施顺序**：M0.1 对象与迁移 → M0.2 规则与校验 → M0.3 五动作事件（先收货/发货，再发料/报工/完工）→ M0.4 草稿/对账/权限/验收。
- **风险缓解**：
  - R1 事件 payload 字段不齐 → 逐域确认映射表（TBD-F1），缺字段动作暂缓接入。
  - R2 规则膨胀 → 单账簿 > 60 告警、> 80 阻断。
  - R3 双写拖慢业务 → 事件采集 P95 ≤ 100ms，超限降级为异步记录（仅记录不生成草稿）。
  - R4 灰度回滚 → 开关关闭即停，不删数据。
- **测试策略**：
  - 单元：五个服务（账簿/科目/规则/事件/草稿）+ 表达式白名单。
  - 集成：五类动作各 1 条正常 + 1 条回滚 + 1 条重复投递。
  - 基线：20–30 个黄金场景草稿逐行断言（g15 V1）。
  - 验收：V1 黄金集、V2 幂等、V3 配平、V7 规则版本回放、V10 汇率快照；V4/V5/V6 属 Phase 2 不验收。
- **回滚**：关开关 → 回滚迁移（仅清种子）→ 保留事件表供审计。

---

## 10. TBD 清单

| ID | 事项 | 缺失信息 | 下一步 |
|---|---|---|---|
| TBD-F1 | 五类动作的金额/数量字段映射 | 各域实际字段名与口径（net/tax/qty/unit_cost） | 实现前逐域确认，产出映射表 |
| TBD-F2 | 表达式白名单最终语法 | 是否需要 `qty*unit_cost`、条件函数 | 评审后定稿（建议 ≤ 8 个 token） |
| TBD-F3 | `gl_account` 是否跨账簿共享 | 多法人是否共用科目表 | 暂定 per-ledger，M0.1 前确认 |
| TBD-F4 | Phase 2 及期初域 | `fiscal_period / opening_run / AR-AP OPEN / fixed_asset / 库存估值` | 明确后置（TODO §19.2），本期不细化 |
| TBD-F5 | 外部对接形态 | API / 中间表 / 文件 | Phase 1 决定，本期仅留契约 |
| TBD-F6 | 多法人库设计 | 单库多法人 vs 分库 | 暂定单库 + 法人隔离谓词 |