# 批次 F 平台基座（CAP-24~27）实施规范 — 草案

- 依据：`plan-domain-capability-consolidation-2026-11-29.md` §10 / §10.3 / §11（A~E 已交付：`6358eb3c`、`bc0387bc`）
- 二次研究：`research-batch-f-head-products-2026-11-29.md`（Oracle SLA / SAP / D365 / Odoo / NetSuite 对照）；其中 R1~R9 修正建议在本草案正式开工前统一回写，**财务类 CAP-24/25 归入后续规划，本次不排期**
- 状态：**草案，未开工**。开工前置 = §0.1 七项产品决策 + §5 迁移号批复
- 目标：补齐「所有过账类单据都依赖、但当前完全不存在」的四项平台基座：会计事件/分录、期间关账门禁、审批委托与超时升级、单据留言与活动
- 约束：
  - 测试唯一入口 `python d:\filework\test.py --file <path>`（禁 pytest，铁律 L1）；批次门禁同前：`test.py --failed`
  - 四个 CAP 各自独立可上线、独立回滚；上线顺序见 §6
  - 每个 CAP 只接 1~2 条试点链路，不一次性铺满全库（避免门禁误伤）
  - 新表全部走 `meta/migrations/vNNN__*.py`（`docs/MIGRATION_GUIDE.md` §1.1：`NNN` 三位、全表唯一）；core 层纯逻辑不读全局配置、不 fail-open（例外逐条标注）
  - 不修改批次 A~E 已收敛的 core 原语（`batch_runner` / `upsert_children` / `change_event_emitter` / `settlement_summary` / `rule_trace`）

## 0. 纳入 / 不纳入

沿用 `plan-domain-capability-consolidation` §10 判定口径：只收「平台基座」，单业务域完整功能移入 §11（本文件不再重复登记 G1~G7）。

| 判定 | 内容 |
|---|---|
| 纳入 | CAP-24 会计事件与分录层；CAP-25 期间关账门禁；CAP-26 审批委托与超时升级；CAP-27 单据留言与活动 |
| 不纳入 | 总账报表 / 多账簿 / 次级账簿（CAP-24 边界）；期末结转 / 汇兑重估（CAP-25 边界）；通用 BPM 引擎 / 图形化流程设计器（CAP-26 边界）；替代变更订阅 / 邮件网关（CAP-27 边界） |
| 已被既有能力覆盖、不重复立项 | 多级审批（`approval_policy_steps` 含 `stage_no/step_no/min_amount`）；任务委托（`meta/core/task_delegation.py`）；SLA 与超时（`meta/core/task_sla.py`、`meta/core/task_tick.py`）；变更订阅与通知（`change_event_worker` + `notification_rule_delivery`）；活动时间线读模型（`activity_timeline_service.py`，只读合并 `audit_logs` + `task_events`） |

### 0.1 决策前置（PM 必须逐项确认，未确认不写代码）

| # | 决策点 | 现状证据 | 建议默认（可直接采纳） |
|---|---|---|---|
| P1 | 首批「过账类单据」清单 | 金额落在 `customer_invoice` / `vendor_invoice` / `consignment_settlement` / `work_order_cost` 等 schema；无任何 GL 表（`generated_schema.sql` 检索 `journal|gl_account|fiscal` 0 命中） | 首批只 `customer_invoice`（销项）+ `vendor_invoice`（进项）2 类；其余按 P1 清单二期接 |
| P2 | 业务日期口径 `document_date` vs `posting_date` | 已有 `posting_date`（`customer_invoice.yaml:237`、`vendor_invoice.yaml:261`）与 `period_start/period_end`（`consignment_settlement.yaml:151`），口径未统一 | 有 `posting_date` 用 `posting_date`，否则回落单据日期；关账判定只用业务日期，不用 `created_at` |
| P3 | 会计科目来源 | 无科目表任何定义 | 内置最小科目表（`posting_rules` + `gl_accounts` 种子），不做外部 CoA 导入 |
| P4 | 期间粒度与财年起始 | 无期间表；`document_invariants.py:8` 注明「period_closed 属 D7 待定项，本轮不做」 | 期间 = 自然月 `YYYY-MM`，财年 = 自然年；先只支持 `open/closed` 两态 |
| P5 | 委托是否覆盖金额升级步骤 | `document_approval_service.py` 全文无 delegate/escalation 引用；委托能力在 `task_delegation.py:311 active_delegators_for` | 委托覆盖全部审批步骤（含金额升级），但**不**自动继承被委托人的上级升级链 |
| P6 | chatter 存储形态 | 无 chatter/feed 表；有只读 `activity_timeline`（`case.yaml:896-902` 声明 `sources:[audit_logs,task_events]`）；有 `annotations` 备注表 | 新增 `activity_log` 表作为**单据级人工协作唯一真源** + 在 `activity_timeline` 增加 `activity_log` 只读源；`annotations` 是元模型备注（`target_type/target_id/category/content`，架构建模辅助），**不复用、不改造、不双写** |
| P7 | 租户口径 | 全库走 `tenant_id`（`tenant_sql_guard.py:113-138`），`org_id` 为数据权限维度 | 新表统一 `tenant_id NOT NULL DEFAULT ''` + `org_id` 可空；全部读写走 `apply_tenant_scope` |

## 0.2 契约摘要

| ID | 能力 | 新增/改动 | 新表 | 依赖 | 试点链路 |
|---|---|---|---|---|---|
| CAP-24 | 会计事件与分录层 | `core/accounting_event.py` + `core/posting_rule.py` + 2 服务接入 | `accounting_events` / `posting_rules` / `journal_entries` / `journal_lines` | P1/P2/P3 | `customer_invoice` 确认开票 |
| CAP-25 | 期间关账门禁 | `core/fiscal_period.py` + 过账/冲销/结算入口接入 | `period_close_status` | P2/P4 | 客户发票过账 + 供应商发票过账 |
| CAP-26 | 审批委托与超时升级 | 扩展 `services/document_approval_service.py`（解析审批人叠加委托）+ 审批任务侧升级接线 | 无（复用 `task_delegations`）；升级字段如需新列则 v4xx | P5 | 采购合同审批 |
| CAP-27 | 单据留言与活动 | `core/activity_log.py`（唯一写入口）+ `activity_timeline_service.py` 新增 `_log_items` 只读源 + 6 个 API 路由（2 读 / 3 写 / 1 软删）；系统事件不双写，仅合并展示 `audit_logs` / `task_events` | `activity_log`（唯一新增表） | P6/P7 | 销售订单详情页 |

---

## 1. CAP-24 会计事件与分录层

### 1.1 现状（取证 2026-11-29）

- 无 `journal_entry` / `gl_account` / `chart_of_accounts` / `posting_rule` 任何表或服务；`meta/core/` 无会计模块，`generated_schema.sql` 关键词检索 0 命中。
- 唯一痕迹：`meta/migrations/v252__vendor_invoice_object.py:201` 的 `gl_voucher_no` 仅单号占位，无分录数据。
- 唯一「过账」入口是库存：`inventory_posting_service.py:89-94 post(entries, ...)` 只写 `inventory_transactions`（`inventory_balances` 仅数量列，`generated_schema.sql:2603-2620`），**不写金额、不写分录**。
- 文档侧仅有草案：`spec-project-g15-finance-boundary-2026-11-04.md:203-207`（`gl_accounts` / `journal_entries`）。

### 1.2 目标接口

```python
# core/accounting_event.py
class AccountingError(ValueError):
    def __init__(self, message, *, rule='ACCOUNTING_INVALID', details=None): ...

def emit_event(ds, *, source_object, source_id, event_code, event_date,
               currency, amount, org_id=0, payload=None) -> int
# 幂等键唯一：f'{source_object}:{source_id}:{event_code}'
# 重复 emit 返回既有 event id（不新增、不抛错）

def post_event(ds, event_id, *, posting_date=None) -> dict
# 返回 {'entry_id', 'entry_no', 'total_debit', 'total_credit', 'lines'}

def reverse_entry(ds, entry_id, *, reason, reversed_at=None) -> dict
# 生成红字 entry，status='reversed'，原 entry 不变；仅允许未关账期间
```

```python
# core/posting_rule.py
def resolve(event_code, dims, *, ds=None, rules=None) -> list[dict]
# 每项：{'account_code','direction':'debit'|'credit','amount_field','amount','dims'}
# fail-closed：无匹配规则 → AccountingError('ACCOUNTING_RULE_MISSING')
# 解析后必须借贷平衡（sum(debit) == sum(credit)），否则 AccountingError('ACCOUNTING_UNBALANCED')
```

### 1.3 表设计（草案，DDL 细节在迁移脚本内定稿）

| 表 | 关键列 | 约束 |
|---|---|---|
| `accounting_events` | `id, source_object, source_id, event_code, event_date, org_id, tenant_id, currency, amount, status(pending/posted/reversed), idempotency_key, payload_json, created_at` | `UNIQUE(idempotency_key)`；只追加，不物理删除 |
| `posting_rules` | `id, event_code, account_code, direction, amount_field, dim_conditions_json, priority, enabled` | 同 `event_code` 下按 `priority` 取第一条命中 |
| `journal_entries` | `id, event_id, entry_no, posting_date, period, org_id, tenant_id, currency, total_debit, total_credit, status(posted/reversed), reversal_of_id, created_by, created_at` | `UNIQUE(entry_no)`；`reversal_of_id` 指回原 entry |
| `journal_lines` | `id, entry_id, line_no, account_code, debit, credit, description, dims_json` | 借贷不得同时非零 |

### 1.4 硬约束

1. 金额一律 `Decimal`，入库转字符串/定点；不新增舍入实现，复用 `core/rounding.py`。
2. `emit → post → reverse` 三段各自不开事务边界，由调用方包 `ds.transaction()`；`post_event` 内部先校验期间（CAP-25）再写分录，任一失败整体回滚。
3. `emit_event` 不读全局配置、不联网；`resolve` 允许从 `ds` 读 `posting_rules`，也接受调用方注入 `rules`（单测无 DB）。
4. 分录只追加：`status` 变化走 `UPDATE status`，禁止 `DELETE journal_lines`。
5. 幂等：重复 `post_event` 同 `event_id` 返回既有结果；`reverse_entry` 同 `entry_id` 重复调用返回既有红字 entry。
6. 不在本 CAP 做报表、余额表、多币种折算（外币金额按 P3 只记原币 + 汇率快照字段，折算另立 G6）。

### 1.5 验收

- `test_accounting_event.py`：幂等 emit / 借贷不平衡报错 / 无规则 fail-closed / 红字只追加 / 重复反冲幂等。
- `test_posting_rule.py`：优先级命中 / 维度条件不命中回落 / `enabled=0` 跳过。
- 试点链路：客户发票确认后 `accounting_events` 恰 1 条、`journal_lines` 借贷相等；财务字段（`gross_amount` 等）与改造前一致（golden 比对）。
- 回归：`test_customer_invoice_service.py`、`test_vendor_invoice_service.py`。

---

## 2. CAP-25 会计期间与关账门禁

### 2.1 现状

- 无期间表、无统一门禁；`document_invariants.py:8` 明示本期不做。
- 仅两处局部约束：`consignment_settlement_service.py` 的 `CONSIGN_PERIOD_CLOSED`（同供应商同期重复结算）；供应商发票测试中的 `VI_PERIOD_CLOSED`。
- 单据级日期字段已有：`posting_date` / `period_start,period_end` / `effective_period`。

### 2.2 目标接口

```python
# core/fiscal_period.py
class PeriodClosed(ValueError):
    def __init__(self, period, *, org_id=0): ...   # .details = {'period','org_id'}

def assert_open(ds, business_date, *, org_id=0) -> None
# 期间不存在 → 视为 open（fail-open，须在 docstring 与测试中显式标注）
# 状态 closed → PeriodClosed；locked → PeriodClosed（文案区分）

def close_period(ds, period, *, org_id=0, actor='') -> dict
def reopen_period(ds, period, *, org_id=0, actor='', reason='') -> dict
# 两者均要求 reason 非空；写 period_close_status 审计列
```

### 2.3 表设计

| 表 | 关键列 | 约束 |
|---|---|---|
| `period_close_status` | `id, org_id, period(YYYY-MM), status(open/closed/locked), closed_by, closed_at, reopened_by, reopened_at, reason, tenant_id` | `UNIQUE(org_id, period, tenant_id)` |

### 2.4 接入点（只在写路径入口调用，不在 core 内部重复调用）

1. `journal_entries` 写入前（CAP-24 `post_event` / `reverse_entry`）
2. 客户发票 / 供应商发票的过账动作（`posting_date`）
3. 寄售结算确认（`period_end`）
4. 库存调整的 `effective_period`（若 P1 纳入）

### 2.5 硬约束

1. **不做批量回填**：存量单据不补期间记录；无记录视为 open。
2. 关账只拦「新增/过账/冲销」，不拦查询与红冲已关账期间的原分录（红冲要求原分录期间 open 或走 `reopen_period`）。
3. 拒绝异常必须是 `PeriodClosed`（服务层再映射为各自错误码），core 不直接生成 HTTP 码。
4. `close_period` 前必须校验该期间无 `pending` 状态的 `accounting_events`（有则拒绝，防止漏过账）。

### 2.6 验收

- `test_fiscal_period.py`：未建期间放行 / closed 拒绝 / locked 拒绝 / close 前有 pending 事件拒绝 / reopen 需 reason / 幂等 close。
- 误伤回归：关账后仅查询、仅草稿保存不受影响；`posting_date` 为空的存量单据不因关账报错。
- 回归：结算与发票主流程测试各 1 组。

---

## 3. CAP-26 审批委托与超时升级

### 3.1 现状（关键：能力已有，接线缺失）

- `document_approval_service.py` 只是策略解析器：`DocumentApprovalResolver.resolve_requirement:90` / `resolve:96`；全文无 delegate/escalation。
- 委托已实现：`meta/core/task_delegation.py:311 active_delegators_for(ds, actor, task, ...)`、`is_delegate_for:338`、`create/revoke`；表 `task_delegations`。
- SLA/超时已有：`task.yaml:109-133`（`timeout_seconds/due_at/sla`）、`core/task_sla.py`、`core/task_tick.py:244-256`（`sla_on_breach` 默认关闭）。
- 审批实例 = `tasks`（`task.yaml:7`，`status` 含 `waiting_approval`，`doc_ref_type/doc_ref_id` 关联单据）；发起 `approval_task_service.py:40`、决策 `task_decision_api.py:139`、撤回 `approval_flow.py:279`。

### 3.2 改造（两期，互相独立）

**F-1 委托接线（零 DDL，先做）— 已实现 2026-11-29（on-behalf 口径）**

单一事实（SSOT）：
- 委托配置唯一真源 = `task_delegations`（`active_delegators_for` 按有效期 + 范围命中判定）。
- 代投留痕唯一真源 = `task_participations.on_behalf_of`（`decided_by` 记实际操作人）。
- **不写 `executor_config.delegation`、不改 `executor_candidates`**：委托只授予准入身份，
  不替换处理人，也不产生第二份委托事实（`task_stage` / `approval_task_service` 不感知委托）。
- 权限真源仍是 `{doc_ref_type}:approve`：受托人须**自身**具备该权限，不因委托提权，
  `task_decision_api` 不为委托做权限兜底。

接线（全部复用 M4-3 既有能力，不新增实现）：
- 取人：`task_stage.resolve_stage` 只按策略/显式指定解析，委托不参与候选池。
- 可见性：`task_inbox._visible` / `_derive_buckets` 对有效受托人放开「看得到 + 我的待办/待审」，
  归属（`executor_assignee` / `executor_candidates`）原样不动。
- 代投：`decide_with_participation` 在 actor 非参与人时，经 `active_delegators_for` 找到委托人，
  记录选票并写 `on_behalf_of`（只一层，不递归）。
- 四眼：受托人 = 任务提交人 → 409 拒绝。规则定义单处在
  `task_state_machine`（`submitter_id` 校验，由 `decision_effect` 注入）；参与层在记录选票前
  做同条件入口守卫，因为 `all` 未齐时不会进入状态机。
- 受托人停用/离职 → 委托自然失效（无权限、无法代投），候选池不变、不回落改写。

**F-2 超时升级（需小迁移）**

- 策略步骤扩展：`escalate_after_hours`、`escalate_to`（角色或指定人）；字段落在 `approval_policies`/`approval_policy_steps`，如现有 JSON 条件列可承载则**不加列**。
- 升级触发复用 `task_tick`：到 `due_at + escalate_after_hours` 仍 `waiting_approval` → 写 `task_events`（`event_type='escalated'`）+ 改派；`sla_on_breach` 默认仍关闭，升级单独开关 `approval.escalation_enabled`（默认关闭）。
- 升级不改变金额/步骤编号，只追加「当前处理人」与事件。

### 3.3 硬约束

1. 不新建审批表、不改 `tasks` 主键语义；委托数据只读 `task_delegations`。
2. 代投必须写 `task_participations.on_behalf_of`（可追溯）；升级必须写 `task_events`。两者都不静默改派。
3. 撤回/驳回路径不受委托影响（仍只有发起人可撤回）。
4. 未配置升级字段 = 行为与现状完全一致（向后兼容）。

### 3.4 验收

- `test_document_approval_delegation.py`（4 例，已通过）：有效委托不改候选池（且无
  `executor_config.delegation`）/ 过期无影响 / 范围不符无影响 / 委托表缺失不阻断建单
  —— 锁住「建单不写第二份委托事实」。
- `test_task_delegation.py::TestDelegatedDecision`（7 例，已通过）：有效期命中代投 +
  `on_behalf_of` 留痕 / 过期与撤销 409 / 范围不符 409 / 受托人=提交人 409（四眼）/
  委托人自投不记代投 / 受托人收件箱可见。
- `test_approval_escalation.py`（F-2 待做）：未开启 → 无变化 / 开启且超时 → 生成 `escalated` 事件且处理人变更 / 已审批不升级。
- 回归（2026-11-29 实测 99 passed）：上述 5 个文件 + `test_task_stage_advance.py`、
  `test_task_inbox.py`、`test_task_action_type.py`、`test_task_decision_reconcile.py`。

---

## 4. CAP-27 单据留言与活动

### 4.1 现状与边界（为什么不是复用 annotations）

| 存储 | 唯一职责 | 本 CAP 关系 |
|---|---|---|
| `audit_logs` | 字段级变更审计（自动、不可编辑） | 只读合并进时间线；**不写入** |
| `change_events` | 业务变更广播 / 通知触发 | 仅用于 @提及与到期提醒；**不存留言** |
| `task_events` | 任务状态机迁移流水 | 只读合并；**不写入** |
| `annotations` | **元模型**备注（`target_type/target_id/category/content`，架构建模辅助） | **不复用、不改造、不双写**：它不是单据协作流 |
| `activity_timeline_service` | 只读合并视图（无存储） | 新增 `activity_log` 源 |

- 现有时间线：`DEFAULT_SOURCES=('audit_logs','task_events')`，`find_timeline_config` 读对象 YAML `detail.tabs[type=activity_timeline]`；`case.yaml:896-902` 是唯一已挂载对象；前端 `DetailPage.vue:1138-1147` + `ActivityTimeline.vue`。
- 通知链路已具备：`ChangeEventEmitter.emit` → `ChangeNotificationService.publish_event`（`change_event_emitter.py:5,33`；`change_notification_service.py:109,511`），但**没有幂等键**，到期提醒需自带投递水位。

结论：`activity_log` 是「单据级人工协作」的唯一真源；系统事件仍由既有表承载，时间线只合并展示。

### 4.2 语义

| 类型 | 含义 | 必填 | 可变性 |
|---|---|---|---|
| `note` | 人工留言（补充说明、驳回原因、追问） | `body`、`author_id` | 正文不可改；软删 |
| `activity` | 人工待办（补材料、跟催） | `subject`、`assignee_id`、`author_id` | 可完成；软删 |

- `visibility`：`internal`（内部）/ `customer`（对外）。首期只允许 `internal`；`customer` 保留列与校验占位，不开放 UI。
- 不做：follower / subtype / 已读回执 / IM / 全文检索 / 邮件网关。
- 系统事件不产生 `activity_log` 行，`kind` 只有 `note/activity`。

### 4.3 表设计（v410）

```sql
CREATE TABLE IF NOT EXISTS activity_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  object_type VARCHAR(64) NOT NULL,
  object_id INTEGER NOT NULL,
  kind VARCHAR(16) NOT NULL CHECK (kind IN ('note','activity')),
  visibility VARCHAR(16) NOT NULL DEFAULT 'internal'
      CHECK (visibility IN ('internal','customer')),
  subject VARCHAR(200),
  body TEXT,
  author_id VARCHAR(64) NOT NULL,
  assignee_id VARCHAR(64),
  mentions_json TEXT,
  due_at DATETIME,
  status VARCHAR(16) NOT NULL DEFAULT 'open'
      CHECK (status IN ('open','done')),
  done_at DATETIME,
  due_reminded_at DATETIME,
  deleted_at DATETIME,
  deleted_by VARCHAR(64),
  org_id INTEGER,
  tenant_id INTEGER NOT NULL DEFAULT 1,
  created_at DATETIME,
  updated_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_activity_log_object
  ON activity_log(object_type, object_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_activity_log_due
  ON activity_log(kind, status, due_at);
CREATE INDEX IF NOT EXISTS idx_activity_log_tenant ON activity_log(tenant_id);
```

约束：

- `kind='activity'` ⇒ `subject`、`assignee_id` 非空；`due_at` 可空（无期限活动不参与到期扫描）。
- `kind='note'` ⇒ `body` 非空且 ≤ 10000 字符；`assignee_id / due_at / done_at` 必须为空。
- 所有读路径默认 `deleted_at IS NULL`；不提供硬删 API。
- `status` 是活动完成的唯一判据；`done_at` 只记录完成时间，不参与判定。
- `due_reminded_at` 是提醒投递水位，不是业务真值；`due_at` 变更时清空。
- 不注册为通用 BO（避免绕过软删与权限），只走 §4.4 的专用 API。

### 4.4 接口契约

```python
# meta/core/activity_log.py
class ActivityError(ValueError): ...

def add_note(ds, *, object_type, object_id, body, author_id,
             mentions=None, visibility='internal', org_id=0) -> dict
def add_activity(ds, *, object_type, object_id, subject, assignee_id,
                 author_id, due_at=None, body=None, mentions=None,
                 visibility='internal', org_id=0) -> dict
def complete_activity(ds, activity_id, *, actor) -> dict   # 幂等：已完成原样返回
def delete_entry(ds, entry_id, *, actor) -> dict           # 软删；写 deleted_at/deleted_by
def list_by_object(ds, *, object_type, object_id, kinds=None,
                   visibility=None, limit=50, before_id=None) -> dict
```

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/bo/<object_type>/<obj_id>/activities` | 现有时间线（合并只读） |
| GET | `/api/v1/bo/<object_type>/<obj_id>/activity-log` | 精确列表：`kinds` / `before_id` / `limit` |
| POST | `/api/v1/bo/<object_type>/<obj_id>/notes` | 留言 |
| POST | `/api/v1/bo/<object_type>/<obj_id>/activities` | 建活动 |
| POST | `/api/v1/bo/activity-log/<id>/complete` | 完成活动（幂等） |
| DELETE | `/api/v1/bo/activity-log/<id>` | 软删（作者本人或 admin） |

- `author_id` 一律取当前登录用户，请求体指定无效。
- `mentions` 接受用户名数组；`@name` 解析在 API 层完成，核心层只校验用户存在性（失败忽略并 WARNING，不阻断留言）。
- 列表返回 `{items, next_before_id}`；`before_id` 用 `id < ?` 倒序，不返回总数（避免全表 count）。

### 4.5 时间线合并（只读、不双写）

- 新增 `_log_items` 适配器：
  - `note` → 1 条 `{at: created_at, actor: author_id, source:'log', title:'留言', detail: body}`。
  - `activity` → 创建项 1 条（`status:'open'`）；若 `done_at` 非空，**从同一行派生**完成项（`at: done_at`，`status:'done'`），不落第二条记录。
- 合并项统一带 `key`（`activity_log:{id}:create|done`），沿用现有 `at` 倒序 + `limit ≤ 200`；精确翻页走 §4.4 的 `activity-log` 列表。
- 对象 YAML 未声明 `activity_log` 源时行为不变（向后兼容）；首批只为销售订单加 `sources`。

### 4.6 到期提醒

- `task_tick` 新增扫描：`kind='activity' AND status='open' AND deleted_at IS NULL AND due_at IS NOT NULL AND due_at <= now AND due_reminded_at IS NULL`。
- 逐条发 `change_event(event_type='activity_due')`；发布成功后置 `due_reminded_at=now`（投递水位）。重复扫描不会重复提醒。
- 开关 `activity.due_reminder.enabled` 默认 `false`；不改 `status`、不新建提醒表。

### 4.7 权限与租户

- `login_required` + 现有对象级读权限（`_check_single_bo_in_dim_scope`）；写操作同样先校验对象可见。
- 读写统一经 `apply_tenant_scope`；`org_id` 仅记录，不参与鉴权（沿用 P7）。
- 删除仅作者本人或 admin；其他 403。
- `visibility='customer'` 首期 API 返回 400（列保留），不开放门户场景。

### 4.8 验收

- `test_activity_log.py`：note/activity 必填矩阵；activity 无 `due_at` 不入扫描；完成幂等；软删后列表不可见但库中仍在；`before_id` 分页与 `kinds` 过滤；租户隔离；`customer` 被拒。
- `test_activity_timeline_service.py` 增补：三源合并排序；activity 完成派生项；未声明 `activity_log` 的对象行为不变。
- `test_activity_due_reminder.py`：到期只提醒一次；改 `due_at` 后可再提醒；开关关闭无事件。
- 前端联调 1 个对象（销售订单）：留言、建活动、完成活动、时间线倒序。

### 4.9 SSOT 审视（本 CAP 新增事实的唯一真源）

| 事实 | 唯一真源 | 读取方 | 禁止 |
|---|---|---|---|
| 留言正文 | `activity_log.body` | 时间线 / 详情 | 不复制到 `annotations` 或单据备注字段 |
| 留言可见性 | `activity_log.visibility` | 列表 / 时间线 | 不建第二份可见性配置 |
| 活动负责人 / 到期 | `activity_log.assignee_id` / `due_at` | 列表 / 提醒 | 不建 `activity` 影子表 |
| 活动完成 | `activity_log.status` | 完成 API / 提醒扫描 | 不以 `done_at` 判完成 |
| 完成时间 | `activity_log.done_at` | 时间线展示 | 不作为判据 |
| 提醒已发 | `activity_log.due_reminded_at` | `task_tick` | 不新建提醒表，不反查 `change_events` |
| 系统事件 | `audit_logs` / `task_events` | 时间线（只读） | 不写入 `activity_log` |
| 提及名单 | `activity_log.mentions_json` | 通知 fan-out | 不存投递状态 |
| 删除 | `deleted_at` / `deleted_by` | 所有读路径 | 无硬删，无 `is_deleted` 双列 |
| 权限 | 对象级数据权限（现有维度守卫） | API | 不做留言级 ACL |

审视结论：新增仅 1 张表、1 个核心模块、1 个时间线源；无状态复制、无双写、无平行状态机。

---

## 5. 迁移号申请

`meta/migrations` 当前最大 `v407__supplier_uninvoiced_ledger_menu.py`；**v408+ 未被占用**（已确认无同名文件）。工作区另有其他会话在途的旧号文件（v388/v389/v391~v394），与本批次无关，禁止改动。

| 迁移号 | 用途 | 关联 CAP | 说明 |
|---|---|---|---|
| `v408` | `accounting_events` + `posting_rules` + `journal_entries` + `journal_lines` | CAP-24 | 纯建表 + 种子规则；幂等 `IF NOT EXISTS` |
| `v409` | `period_close_status` | CAP-25 | 建表 + 唯一索引 |
| `v410` | `activity_log` | CAP-27 | 建表 + 3 索引：`(object_type, object_id, id DESC)` / `(kind, status, due_at)` / `(tenant_id)`；关键列 `kind/visibility/subject/body/assignee_id/due_at/status/done_at/due_reminded_at/deleted_at/deleted_by/mentions_json`（详见 §4.3） |
| `v411`（条件） | 审批升级字段 | CAP-26 F-2 | 仅当现有策略表无 JSON 承载列时才申请 |

**批复规则**：开工前由 PM 在本文档 §5 表格「批复」列签字；若 408~410 被其他会话占用，按递增顺延并在 §5 留痕（不得复用旧号）。

**留痕（2026-11-30）**：

- `v408` 已被其他会话占用（`meta/migrations/v408__vendor_invoice_exception_disposition.py`），本批次**不得复用**；`v409`/`v410`/`v411` 当时空闲。
- 批复：CAP-27（U-F2）使用 `v410` 开工；CAP-24 / CAP-25 的迁移号在财务排期时按当时最大号 +1 重新申请并在此留痕。

回滚：每个迁移附 `down` 或在 `docs/specs/` 记录下线 DDL；CAP-24/25 数据保留（停用开关 `accounting.enabled=false`、`fiscal_period.enabled=false`），删表只在 PM 明确授权后执行。

## 6. 实施顺序与门禁

| 顺序 | 单元 | 理由 | 单元门禁 |
|---|---|---|---|
| 1 | U-F1 CAP-26 F-1 委托接线 | 零 DDL、风险最低、独立价值（审批到达率） | ✅ 2026-11-29 完成（on-behalf）：新测试 4 例 + 委托/审批链路回归 99 passed |
| 2 | U-F2 CAP-27 留言与活动 | 独立于财务，可并行前端 | `test_activity_log.py`（CRUD / 软删过滤 / `customer` 400 / 游标翻页）+ 时间线三源回归 + `test_activity_due_reminder.py`（到期只提醒一次）+ 1 个对象前端联调 |
| 3 | U-F3 CAP-25 期间门禁 | 依赖 P2/P4，是 CAP-24 的前置 | 新测试 + 发票/结算回归 |
| 4 | U-F4 CAP-24 事件与分录 | 最重，依赖 P1/P3 + CAP-25 | 新测试 + golden 比对 + 发票回归 |
| 5 | U-F5 CAP-26 F-2 超时升级 | 依赖 U-F1 与策略表结论 | 新测试 + 审批回归 |

批次门禁（沿用 consolidation §14.2）：每个单元提交后跑 `test.py --failed`；本批次结束再跑一次，要求串行全绿。回滚以 CAP 为单位，互不牵连。

> 排期口径（2026-11-29 二次研究）：U-F1 / U-F2（CAP-26 F-1、CAP-27）不依赖财务，可先做；U-F3 / U-F4（CAP-25 / CAP-24）属财务后续规划，需 P1~P4 决策后另行立项，不在本文件承诺排期。

## 7. 风险与未决

| 风险 | 影响 | 缓解 |
|---|---|---|
| P1 清单不全导致关账误伤 | 业务单据无法保存 | 无期间记录视为 open；先只接 2 类试点；灰度开关 |
| 分录规则遗漏导致 fail-closed 抛错 | 开票失败 | 试点期 `accounting.enabled=false` 默认关闭；规则种子先覆盖试点单据全部金额字段 |
| 委托链递归/循环 | 审批人解析死循环 | 只展开一层；显式去重；测试覆盖「A 委托 B、B 委托 A」 |
| chatter 数据膨胀 | 表增长快 | 列表 `limit` + `before_id` 游标；不做全文检索；归档策略另立 |
| `activity_log` 与 `annotations` 语义混淆 | 同一单据出现两套留言，前端分不清 | §4.1 固化边界：`annotations` 只服务架构建模且不注册为时间线源；`activity_log` 不提供「通用备注」入口，仅挂在单据详情时间线 |
| 期间重开权限过大 | 财务合规风险 | `reopen_period` 要求 reason + 审计列；后续接入角色权限 |

未决：P1~P7 未确认前不开工；CAP-24 是否需要 `entry_no` 取号规则（走 `DocumentNumberService`）待 P3 一并确认。

## 8. 参考证据（取证 2026-11-29，行号随改动可能漂移）

- 无 GL：`meta/schemas/generated_schema.sql` 检索 `journal|posting_rule|fiscal|period_close|gl_account` 0 命中；`meta/migrations/v252__vendor_invoice_object.py:201` 仅 `gl_voucher_no` 占位
- 库存过账只写数量：`meta/services/inventory_posting_service.py:89-94`、`:654-662`；`generated_schema.sql:2603-2620`
- 关账待定：`meta/services/document_invariants.py:8`；局部拒绝 `consignment_settlement_service.py:39,250`
- 审批解析器：`meta/services/document_approval_service.py:80,90,96`；多级步骤 `:276-282`
- 委托：`meta/core/task_delegation.py:311,338`；SLA `meta/core/task_sla.py`；升级扫尾 `meta/core/task_tick.py:244-256`
- 审批实例：`meta/schemas/task.yaml:7,47-53,196-210`；发起 `approval_task_service.py:40`；决策 `task_decision_api.py:139`；撤回 `meta/core/approval_flow.py:279`
- 时间线：`meta/services/activity_timeline_service.py:2-27`；`meta/schemas/case.yaml:896-902`；前端 `DetailPage.vue:1138-1147`
- 通知链路：`meta/core/change_event_emitter.py:5,33`；`change_notification_service.py:109,511`
- 租户：`meta/core/tenant_sql_guard.py:113-138`
- 迁移命名：`docs/MIGRATION_GUIDE.md:57-68`；最新迁移 `v407__supplier_uninvoiced_ledger_menu.py`