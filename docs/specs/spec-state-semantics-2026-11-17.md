# 状态语义统一与规则完备性 Spec（v0.1）

> 日期：2026-11-17
> 前置：`spec-state-machine-2026-11-17.md`（P0 写入口边守卫，已提交 `a39de15d`）
> 输入：59 对象 / 177 条 `state_transition` 静态审计 + Oracle Fusion / SAP 二次研究
> 范围：只改 YAML 声明、规则文案与校验脚本；不改服务层业务逻辑与前端交互结构

---

## 0. 结论摘要

1. **两轴分离**：单据状态（`status`）与审批结果（`approval_status`）是两条正交轴，不得用同一条状态边表达（PO 的 `approve`/`confirm` 双规则即反例）。
2. **驳回可重提**：`rejected` 不是终态，统一回退到 `draft` 可改可重提（对齐 Fusion "Rejected → Change → Resubmit" 与 SAP release indicator 的 changeability）。
3. **关闭不可逆、撤销走红冲**：`closed` 为业务关闭终态；已过账单据不允许回退，只允许 `posted → reversed`（对齐 SAP TECO/CLSD 与 Fusion Finally Closed）。
4. **词表统一**：状态值统一 snake_case 小写；动作动词收敛为 12 个标准动词；`name`/`label` 只写动词，不带对象名词。
5. **声明完备**：所有已实现的生命周期动作（尤其 transfer_order）必须在 YAML 有对应边；`action_ref` 有权限码的必须填写；所有规则必须有中文 `ui_hints.label`。

---

## 1. 目标与非目标

### 1.1 目标
- 让「同一语义在不同对象上叫法一致、同一动作在不同状态下效果一致」。
- 补齐审计发现的 6 处规则缺口，使状态机声明与已实现的业务动作一一对应。
- 把语义规范固化为可执行的 lint，防止新对象继续引入方言。

### 1.2 非目标
- 不重构服务层动作实现（`*_actions.py` 继续负责条件与事务）。
- 不迁移 `work_order` 存量状态值大小写（成本高、收益低，见 D-SU-06）。
- 不引入 Fusion 的三级关闭（Closed for Receiving/Invoicing/Finally Closed），见 D-SU-11、N-SU-04。
- 不新增 `withdrawn` 独立**单据状态**；撤回记在审批轴 `approval_status=withdrawn`，不声明状态边（见 D-SU-18）。

---

## 2. 事实基线

### 2.1 规则规模
- 59 个对象声明了 `state_transition`，共 177 条规则；声明状态与字段 `enum_values` 无不一致。
- 状态字段分布：`status` 54、`is_active` 2、`enabled` 1、`is_current` 1、`usage_status` 1。

### 2.2 语义审计（2026-11-17，脚本口径见 §7.2）

| 维度 | 现状 | 问题 |
|---|---|---|
| 状态值风格 | 54 对象 snake_case；`work_order` 为 Title Case（New / In Progress / Waiting / Resolved / Closed / Cancelled）；4 对象用布尔（True/False、1/0） | 三套风格并存 |
| 动作文案 | 停用 32、启用 29、取消 19、关闭 11；另有"作废/禁用/冻结/红冲/冲销/通过/批准/审批通过" | 同义词 6 组 |
| 规则名 | 每对象自带名词，如"提交采购申请/提交服务请求/提交订单/提交发票" | 冗余，无法跨对象复用 |
| `ui_hints.label` | 10 条缺失（`sales_order_schedule` 3、`serial_number` 7） | 前端只能回退 `name` |
| `action_ref` | 89/177 为空；其余为标准动作池 id 或命名空间权限码 | 权限校验覆盖不全 |
| 终态 | `closed/cancelled/reversed/applied/failed/scrapped/done/posted` 混用；`completed` 后还可 `closed` | 终态集合未文档化 |
| 死状态 | `attribute_definition.deprecated` 无入边 | 不可达 |

### 2.3 头部产品对照

| 语义 | Oracle Fusion | SAP | 我方结论 |
|---|---|---|---|
| 审批与状态 | 文档状态与 Pending Approval/Rejected/Withdrawn 分离 | 状态 + release indicator 分离 | 两轴分离 |
| 驳回 | Rejected/Returned 需 Change 后重提 | 按 changeability 可修改重提 | 统一 `rejected→draft` |
| 关闭 | Closed for Receiving / Invoicing / Finally Closed | TECO（可撤销）→ CLSD（不可逆） | 本期单 `closed` 不可逆，红冲代替回退 |
| 转移单 | 头 Open/Closed；行 Open/Closed/Canceled；履约状态独立 | STO 走 PO + 交货层 | 补齐 TO 生命周期边 |
| 已拣未发 | ship confirm 前可取消 Staged/Picked | PGI 前可取消交货 | 补 `staged→cancelled` |
| 挂起 | On Hold（暂停收发货，可恢复） | 业务事务挂起/取消 | 主数据 `inactive→active`；单据挂起记 TBD-3 |

---

## 3. 统一语义模型

### 3.1 三轴模型

```
业务状态 status        ：draft → submitted → approved/confirmed → ... → closed / cancelled
审批结果 approval_status：not_required / pending / approved / rejected（正交，只读投影仅 PO/TO）
生命周期标记            ：posted（已过账）、reversed（已冲销）、failed（技术失败）——只前进，不回退
```

规则：**任何一条 `state_transition` 只允许改 `status` 一轴**；审批结果由 `approval_status` 承载，状态边通过 `preconditions` 引用它。

### 3.2 状态词表（保留字）

| 状态 | 语义 | 是否终态 | 允许出边 |
|---|---|---|---|
| `draft` | 草稿/未提交 | 否 | submit、cancel |
| `submitted` | 已提交待处理 | 否 | approve、reject、cancel（撤回走审批轴，不占状态边） |
| `approved` | 已批准待执行 | 否 | execute/apply、close、cancel |
| `rejected` | 已驳回 | 否 | revise（回 `draft`） |
| `cancelled` | 已取消/撤回 | 是 | 无 |
| `closed` | 已关闭（业务结束） | 是 | 无 |
| `posted` | 已过账 | 是 | reverse |
| `reversed` | 已冲销 | 是 | 无 |
| `applied` | 已生效 | 否（需归档） | close |
| `failed` | 技术失败 | 否 | retry（回 `approved`） |
| `completed` / `done` | 业务完成 | 否 | close |
| `active` / `inactive` | 主数据启用/停用 | 否 | 双向 |
| `deprecated` | 已废弃 | 是 | 无（须有入边） |

### 3.3 标准动作动词（12 个）

| 动词 | 含义 | 目标态 |
|---|---|---|
| `submit` | 提交 | submitted |
| `approve` | 审批通过 | approved / confirmed |
| `reject` | 驳回（可修改重提） | rejected → draft |
| `withdraw` | 撤回（提交人主动收回，尚待处理） | `approval_status=withdrawn`，单据回 `draft` |
| `cancel` | 取消（业务终止） | cancelled |
| `close` | 关闭（业务结束） | closed |
| `post` | 过账 | posted |
| `reverse` | 冲销/红冲 | reversed |
| `complete` | 完成作业 | completed / done |
| `enable` / `disable` | 启用/停用（主数据） | active / inactive |
| `freeze` / `unfreeze` | 冻结/解冻（事务阻断） | frozen / active |
| `lock` / `unlock` | 锁定/解锁（账号） | locked / active |

同义收敛：作废→`cancel`；红冲/冲销→`reverse`；通过/批准/审批通过→`approve`；驳回/审批驳回→`reject`；禁用→`disable`；激活→`enable`（用户对象保留 `activate` 文案，动作码仍 `activate`）。

### 3.4 命名规范

- 状态值：`snake_case` 全小写 ASCII；禁止空格、Title Case、布尔值。
- 规则 id：`<verb>_<object>`，如 `cancel_purchase_order`、`serial_to_scrapped`。
- `name`：中文动词 + 可选限定（"审批通过""序列号报废"），不带对象名。
- `ui_hints.label`：UI 短文案（≤4 字），必填。
- `action_ref`：存在权限码时必填；无独立权限的状态维护动作填标准动作池 id（`activate`/`deactivate`/`freeze`/…）。

---

## 4. 规则整改清单

### 4.1 P0（本轮必改，只补声明）

| 对象 | 现状 | 目标边 |
|---|---|---|
| `transfer_order` | 仅 `released→reversed` | `draft→released`（release）、`released→closed`（close）、`draft\|released→cancelled`（cancel） |
| `project` | `inactive` 无回边；无 pending_close | `inactive→active`（enable）；`active→pending_close`、`pending_close→closed`（新增状态，见 D-SU-13） |
| `attribute_definition` | `deprecated` 无入边 | `active→deprecated`（disable→deprecated）或删除该状态 |
| `purchase_order` | `submitted→confirmed` 两条（approve/confirm） | 保留一条 `confirm`；审批结果走 `approval_status` + `preconditions` |
| `requisition` / `service_request` / `change_request` | `rejected` 终态 | `rejected→draft`（revise） |
| `shipment` | `staged` 无取消 | `staged→cancelled`（cancel） |

### 4.2 P1（完备性）

| 对象 | 目标边 |
|---|---|
| `change_request` | `failed→approved`（retry）、`applied→closed`（archive） |
| `work_order` | 合并 `New→In Progress` 双规则为一条；"受理/开始"差异改用动作属性或 user status |
| `purchase_order_line` 等 4 类行 | 统一 `closed→cancelled` 为一条规则，文案统一"取消行" |

### 4.3 P2（文案与元数据）

- 补 10 条缺失 `ui_hints.label`。
- 收敛 6 组同义文案（§3.3）。
- 为 89 条空 `action_ref` 按 §3.4 策略补值。

### 4.4 记录不改

- `work_order` Title Case 状态值：记技术债 D-SU-06，新增对象禁止效仿。
- 布尔状态机 4 对象：短期保留，label 统一"启用/停用"；单据禁用布尔状态（D-SU-14）。
- PO 提交段的"取消"实为撤回：`cancelled` 边去掉 `submitted`；撤回由审批轴承担（`approval_status=withdrawn`，单据回 `draft`），YAML 不再声明与 `reject` 重复的 `submitted→draft` 边（D-SU-18）。

### 4.5 实际落地（2026-11-17）

| 对象 | 落地内容 |
|---|---|
| `transfer_order` | 新增 `release`（draft→released）、`close`（released→closed）、`cancel`（draft\|released→cancelled） |
| `project` | 新增 `pending_close` 状态；`activate` 放开 `inactive`；新增 `complete`/`reopen`；`close` 改为 `pending_close→closed` |
| `attribute_definition` | 新增 `deprecate`（active→deprecated）；`deactivate` 移除 `deprecated` 出边 |
| `purchase_order` | 删除 `approve` 重复边，保留 `confirm`；审批轴由采购服务层守卫（R-PO-12），YAML 不重复声明 precondition；撤回不声明状态边，`approval_status` 新增 `withdrawn`（写入方唯一 `withdraw_approval`）；`cancel` 移除 `submitted` |
| `requisition` / `service_request` / `change_request` | 新增 `revise`（rejected→draft） |
| `shipment` | `cancel` 放开 `staged` |
| `change_request` | 新增 `retry`（failed→approved）、`archive`（applied→closed）；状态枚举补 `closed` |
| `work_order` | 删除 `start_work_order`，`New→In Progress` 仅保留 `accept` 一条边 |
| 4 类行对象 | 删除 `closed→cancelled`；`cancel` 仅 `open`；名称统一"取消" |
| 全部对象 | 177 条规则补齐 `action_ref`（覆盖率 100%）；10 条缺失 `ui_hints.label` 补齐；规则 `name` 去对象名词，审批动词统一"审批通过/审批驳回" |

Lint 新增 `meta/tests/test_state_semantics_lint.py`，5 条断言全绿；`work_order` Title Case 与布尔状态对象为显式豁免（带理由常量）。

---

## 5. 统一语义检查结果（逐项判定）

| # | 发现 | 判定 | 处置 |
|---|---|---|---|
| S-01 | 状态值三种风格（snake_case / Title Case / 布尔） | 违规 | 新增对象强制 snake_case；存量仅 work_order 豁免 |
| S-02 | `True/False`、`1/0` 作为状态 | 违规 | 单据禁用布尔状态；主数据允许 `is_active`（D-SU-14） |
| S-03 | 停用/禁用/冻结、取消/作废、红冲/冲销、通过/批准混用 | 违规 | 按 §3.3 收敛文案，状态值不动 |
| S-04 | PO `submitted` 的"取消"实为撤回 | 语义偏差 | `cancelled` 去掉 `submitted`；撤回走审批轴，不声明重复状态边（D-SU-18） |
| S-05 | `close` 粒度单一 | 可接受 | 不引入三级关闭；粒度用属性字段（D-SU-11） |
| S-06 | `rejected` 既有终态又有回退（PO） | 违规 | 统一回退 `draft`；不设终态驳回（D-SU-15） |
| S-07 | `action_ref` 89 条为空 | 风险 | 有权限码必填，纳入 lint |
| S-08 | 10 条 `label` 缺失 | 违规 | 补齐并纳入 lint |
| S-09 | 状态字段 5 种命名（`usage_status`/`is_active`/…） | 违规 | 单据统一 `status`；`rate_table.usage_status` → `status` |
| S-10 | 终态集合未文档化；`completed` 后仍可 `closed` | 可接受 | §3.2 文档化；`completed→closed` 视为正常两段式 |
| S-11 | `attribute_definition.deprecated` 不可达 | 缺陷 | §4.1 补边 |
| S-12 | 行对象允许 `closed→cancelled` | 违规 | 删除该边，取消仅限未了结状态（D-SU-16） |

---

## 6. 兼容性与迁移

- **前端**：`StateTransitionButtons` 已按 `label || name || id` 回退，文案调整不破坏渲染；新增边会直接出现按钮，需与产品确认可见性。
- **服务层**：`*_actions.py` 走 `ds.execute` 直写，不受新守卫影响；新增声明只影响通用 PUT 与状态按钮。
- **存量数据**：本期不改状态值，无数据迁移；`rate_table.usage_status` 改名需单独迁移脚本（D-SU-17）。
- **灰度**：整改先在 `STATE_MACHINE_GUARD_MODE=shadow` 下跑一轮，确认无新增 bypass 告警后再 `enforce`。

---

## 7. 验收

### 7.1 功能验收
- P0 六项边补齐后：对应对象在目标状态都能看到动作按钮；非法跳变返回 400 `STATE_MACHINE_VIOLATION`。
- `requisition`/`service_request`/`change_request` 驳回后可改可重提。
- PO 审批流：`approval_status` 未通过时 `confirm` 被拒（服务层守卫），通过后可确认。

### 7.2 语义 lint（新增测试）
新增 `meta/tests/test_state_semantics_lint.py`，断言：
1. 新增/非豁免对象的状态值全部 `^[a-z][a-z0-9_]*$`。
2. 所有规则有 `name` 与 `ui_hints.label`。
3. 同一 `(state_field, from, to)` 不重复；同边多动作属双事实，审批轴动作（撤回等）不得声明为状态边（D-SU-18）。
4. 无不可达状态、无终态出边（`posted→reversed` 除外）。
5. `action_ref` 覆盖率 = 100%（无权限码的填标准动作池 id）。
6. `action_ref` 必须有声明来源：标准动作 id 或 `<object>:<verb>`，verb 登记在 `meta/schemas/_transition_actions.yaml`，且前缀必须等于所属对象 id（D-SU-19）。

### 7.3 回归
- `python d:\filework\test.py --file meta/tests/test_state_machine_guard.py,meta/tests/test_state_semantics_lint.py --force`
- 采购/销售/工单/变更申请/交货守卫测试串行全绿。
- shadow 跑 BO API 用例，bypass 告警 0。

---

## 8. Decision Log

| ID | 决策 | 理由 |
|---|---|---|
| D-SU-01 | 两轴分离：status 与 approval_status 不共边 | 对齐 Fusion/SAP，消除 PO 双规则 |
| D-SU-02 | `rejected→draft` 统一可重提 | Fusion Rejected/Returned 必须 Change 后重提 |
| D-SU-03 | `closed` 不可逆，回退走 `reverse` | SAP CLSD 不可逆；Fusion Finally Closed 不可编辑 |
| D-SU-04 | PO 提交段"取消"文案改"撤回"，状态不拆 | 避免新增状态与迁移；语义先对齐 |
| D-SU-05 | 状态值统一 snake_case，新增对象强制 | 一致性；work_order 存量豁免 |
| D-SU-06 | 不迁移 work_order Title Case 状态值 | 迁移成本 > 收益；前端展示已中文 |
| D-SU-07 | 动作文案统一，不改状态值 | 低风险达成"统一语义" |
| D-SU-08 | `action_ref` 覆盖率纳入 lint | 权限校验完整性 |
| D-SU-09 | 本期不做三级关闭 | 业务未提出；避免过度设计 |
| D-SU-10 | 不新增 `withdrawn`；PO 撤回=复用 `submitted→draft` | D365 撤回即退回重审；Fusion Withdrawn 与 draft 重叠 |
| D-SU-11 | 不新增 `finally_closed`；关闭粒度用属性字段 | ServiceNow 关闭结果码 / NetSuite 单一 Closed |
| D-SU-12 | 本期不做 `on_hold`；未来用单状态 + `hold_reason` | Coupa Hold 是原因码差异，不是多状态 |
| D-SU-13 | project 引入 `pending_close`（两段式关单） | Fusion/SAP/D365 三家一致 |
| D-SU-14 | 布尔状态按对象类别分层 | 主数据对齐 NetSuite Inactive；单据必须 `status` |
| D-SU-15 | 不设 `rejected_final`；驳回统一回 draft | Jira resolution 与状态分离 |
| D-SU-16 | 行对象禁止 `closed→cancelled` | D365 只取消剩余未了结数量 |
| D-SU-17 | `rate_table.usage_status` 改名 `status`（P2） | 词表统一；需迁移脚本 |
| D-SU-18 | 撤回不声明状态边；`approval_status` 新增 `withdrawn`，单据回 `draft` | Salesforce `allowRecall` 是审批请求动作、不改记录状态；Workday Rescind 回滚数据；同边多动作会让拦截器首条命中，撤回按钮校验到驳回权限 |
| D-SU-19 | `action_ref` 必须有声明来源：标准动作 id 或 `<object>:<verb>`，verb 登记在 `_transition_actions.yaml` | Workday 三类安全策略 / Fusion duty role / SAP release code 均为动作级授权；此前 89 条码无声明来源，非 admin 恒 403 |

不采纳：
- N-SU-01 全量重命名状态值（含 work_order）：破坏存量数据与前端。
- N-SU-02 引入 `withdrawn` 独立**单据状态**：审批轴字段可用（D-SU-18），状态轴不加。
- N-SU-03 把审批结果并入 `status`：违反两轴模型。
- N-SU-04 引入 `closed_for_receiving` / `closed_for_invoicing` / `finally_closed` 多级状态：改用 `close_scope` 属性。

---

## 9. TBD 结论（Fusion/SAP 之外的头部产品）

### 9.1 新增对标事实

| 产品 | 关键事实 | 用途 |
|---|---|---|
| Jira | **状态与 resolution 分离**：Done 是状态，`Fixed / Won't Do` 是 resolution；Closed 可 reopen | 终态驳回不应是状态（TBD-6） |
| ServiceNow Change | New→Assess→Authorize→Scheduled→Implement→Review→**Closed**；关闭结果码 **Complete / Incomplete / Skipped** | 关闭结果用码，不用多状态（TBD-2） |
| NetSuite PO | Pending Receipt / Pending Billing / Fully Billed / **Closed**；官方帮助页把 Closed 解释为"订单已被取消"；**关闭按行勾选、可重开** | 关闭可逆、行级关闭（TBD-2/TBD-7） |
| D365 SCM | 审批状态（Draft/In review/Rejected/Approved/Confirmed/Finalized）与订单状态（Open order/Received/Invoiced/Canceled）分离；取消只取消**未登记/未收货/未开票**的剩余数量，行转 Canceled；变更须走 change management 重新审批 | 撤回=退回重审；取消按剩余量（TBD-1/TBD-7） |
| Coupa PO | 状态含 **Buyer Hold / Currency Hold** / Cancelled / Closed；API 提供 `cancel` / `close` / **`reopen`** | Hold 是真实状态且带原因码（TBD-3） |
| Ariba PR/PO | PR：Submitted→Approved→Ordering，另有 **Canceling→Canceled** 与 **Deactivate**（仅 Approved/Ordering 可用）；PO 有 **closed for changes** 与 **closed for all actions** | 撤回≠取消；关闭分"可改/全锁"（TBD-1/TBD-2） |

### 9.2 逐项结论

| TBD | 结论 | 依据 | 落点 |
|---|---|---|---|
| TBD-1 `withdrawn` | **不新增单据状态**。PO 提交段的"取消"收敛为**撤回**：`cancel_purchase_order.from_states` 去掉 `submitted`；撤回由审批轴写 `approval_status=withdrawn` + 单据回 `draft`，YAML 不声明状态边（Salesforce/Workday 二次研究后修正原"复用回退边"方案） | Salesforce `allowRecall` 不改记录状态、Final Actions 才写记录；Workday Rescind 回滚数据；Fusion 合同撤回回 Draft；同边声明第二个动作会触发拦截器首条命中 | D-SU-18；改 `purchase_order.yaml` + `document_approval_decision.py` |
| TBD-2 `finally_closed` | **不新增状态、不引入三级关闭**。关闭粒度用属性表达（`close_scope`/`close_reason`）；财务归档用 `archived_at` 时间戳 | ServiceNow 用关闭结果码；NetSuite/Coupa 单一 Closed；Ariba 的两级是"可改/全锁"，不是两个生命周期状态 | D-SU-11；N-SU-04 |
| TBD-3 PO `on_hold` | **本期不引入**。若后续确需暂停收发货，采用"**单一 `on_hold` 状态 + `hold_reason` 枚举**（buyer/currency/supplier）"，并成对补 `hold`/`resume` 两条边与收发货守卫 | Coupa 两个 Hold 是同一状态的两个原因码；Fusion On Hold 可恢复 | D-SU-12 |
| TBD-4 project `pending_close` | **建议采纳**（待拍板）：新增 `pending_close`，补 `active→pending_close`(complete)、`pending_close→closed`(close)、`pending_close→active`(reopen) | Fusion Pending Close→Closed；SAP TECO→CLSD 且 TECO 可撤销；D365 Project Ops **Complete→Close** 两段式 | D-SU-13；改 `project.yaml` |
| TBD-5 布尔状态机 | **分层结论**：`business_document` 必须用 `status`；`master_data`/`reference` 允许 `is_active`，label 统一"启用/停用"。4 个对象不改 | NetSuite 主数据普遍用 Inactive 勾选框；无产品用布尔表达单据状态 | D-SU-14；改 lint 判据 |
| TBD-6 终态驳回 | **不设 `rejected_final`**。驳回统一回 `draft` 可重提；"终态否决"用 `cancel` + 原因表达 | Jira 用 resolution(Won't Do) 而非状态；ServiceNow 用关闭结果码；NetSuite 的 `_rejectedBySupervisor` 未被行业普遍复用 | D-SU-15；改 S-06 处置 |
| TBD-7 行 `closed→cancelled` | **建议禁止**（待拍板）：删除 4 条边。取消只允许未了结状态；部分取消减数量、全额取消置 `cancelled`；已关闭行需先 reopen 再取消 | D365 只取消剩余未登记/未收货/未开票量；NetSuite 关闭后需清勾才能重开 | D-SU-16；改 4 个行对象 |
| TBD-8 `usage_status` 改名 | **建议改名 `status`**，排在 P2：迁移脚本 + 兼容读一期；确认无外部报表/视图引用后执行 | 头部产品统一 `status` / Active-Inactive，无 `usage_status` 命名 | D-SU-17 |

### 9.3 需拍板的 3 点

1. **TBD-1**（已决）：PO 提交段的"取消"改为"撤回"（`cancelled` 边去掉 `submitted`），撤回走审批轴、不声明状态边（D-SU-18）。
2. **TBD-4**：project 是否新增 `pending_close`（新增状态 + 3 条边）。
3. **TBD-7**：4 类行对象是否禁止 `closed→cancelled`（删 4 条边）。

---

## 10. 参考

- Oracle Fusion Purchase Order Statuses（26B）
- Oracle Fusion Manage Project Statuses（26B）
- Oracle Fusion Transfer Order Statuses（24D）
- Oracle iProcurement：Rejected/Returned 请购单需 Change 后重提
- Jira：Work item statuses / resolutions（Done 与 Won't Do 分属两轴）
- ServiceNow Change Management：Closed Complete / Incomplete / Skipped
- NetSuite：Viewing the Status of a Purchase Order（Closed = 订单已取消）、Closing Line Items on Purchase Orders（可重开）
- Dynamics 365 SCM：Approve and confirm purchase orders（审批状态与订单状态分离；按剩余量取消）
- Coupa：Purchase Orders API（cancel / close / reopen）、Supplier Portal PO 状态（Buyer Hold / Currency Hold）
- SAP Ariba：Requisition statuses（Canceling/Canceled、Deactivate）、PO closed for changes / all actions
- SAP 采购订单 release indicator 与 changeability（IMG OLMEOMGS_2）
- SAP TECO 可撤销 / CLSD 不可逆
- 本文档 §2.2 审计数据：`meta/schemas/*.yaml`（2026-11-17 快照）
