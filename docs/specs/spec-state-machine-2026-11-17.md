# 单据状态机收敛 Spec（State Machine P0）

> 版本：v0.1 ｜ 日期：2026-11-17 ｜ 状态：待评审（未实施）
> 定位：把「状态迁移合法性」从**分散的对象守卫**收敛为**YAML 声明的唯一边真源 + 通用写入口边校验**
> 判尺：单一事实源（SSOT）+ 元数据驱动；不造流程引擎、不做平台级状态枚举
> 复用底座：[`bo_framework.py`](../../meta/core/bo_framework.py)｜[`task_state_machine.py`](../../meta/core/task_state_machine.py)｜[`rule_executor.py`](../../meta/core/rule_executor.py)
> 关联 spec：[`spec-rule-model-2026-11-10.md`](./spec-rule-model-2026-11-10.md)｜[`spec-approval-workflow-2026-11-15.md`](./spec-approval-workflow-2026-11-15.md)｜[`spec-meta-driven-ui-2026-11-16.md`](./spec-meta-driven-ui-2026-11-16.md)
> 证据等级：`C` = 仓内已核实（含行号）；`F` = Oracle Fusion；`S` = SAP；`P` = 其他头部产品公开文档；`D` = 本 Spec 决策

---

## 0. 结论先行

### 0.1 一句话结论

规则模型里**已经声明了状态机**（YAML `state_transition`，112 处 / 40 个 schema，`C`），但**通用写入口不校验边**：`rule_executor` 只在「已到达目标态」时执行规则副作用，当前态不在 `from_states` 时规则被跳过，而状态写入已由持久化完成 ⇒ 直调 `PUT` 可产生非法跳变（`C`）。P0 只做一件事：**在已有挂点上补齐边校验**，不新建框架。

### 0.2 现状修正（相对上一轮口头结论的修正，必须先看）

| # | 上一轮判断 | 核对后的结论 | 证据 |
|---|---|---|---|
| 1 | `from_states` 完全不生效 | **半对**：规则引擎不校验边（`C`），但 `bo_framework` 已有通用守卫挂点，仅对 `requires_state_machine: true` 的 3 个对象生效（`C`） | `rule_executor.py#L1066-L1074`；`bo_framework.py#L186-L203` |
| 2 | 需要新增一个状态机拦截器 | **过度设计**。已有前置守卫挂点，且在拦截器链之前、`old_data` 之后，直接扩展即可（`C`） | `bo_framework.py#L183-L203`、`#L302`、`#L328` |
| 3 | `requires_state_machine` 是状态机总开关 | **只是历史开关**：仅 `task.yaml`、`engineering_change.yaml`、`engineering_change_line.yaml` 声明；其余对象有规则但未启用（`C`） | 全仓 grep 仅 3 处；`models.py#L1588-L1594` |
| 4 | 缺少「状态动作」基础设施 | **不缺**。`state_transition` 已含 `action_ref`（权限码）、`side_effects`、`preconditions`、`ui_hints`（`C`） | `models.py#L337-L372` |

### 0.3 Decision Log

| ID | 决策 | 备选 | 理由 |
|---|---|---|---|
| **D-SM-01** | 状态机唯一真源 = 对象 YAML 的 `state_transition` 规则；不新建注册表、不在 Python 复制迁移表 | 新建 `state_machine_registry` 表 | 规则模型已是真源；再登记一次就是第二份真源 |
| **D-SM-02** | 扩展 `bo_framework.execute()` 现有守卫挂点，不新增拦截器 | 新增 `StateTransitionGuardInterceptor` | 现挂点在 `old_data` 载入后、拦截器链前，语义正好；拦截器链只覆盖部分写路径且顺序敏感 |
| **D-SM-03** | 启用规则：**对象声明了任一 `state_transition` 即自动启用边校验**；无规则时回落到 `requires_state_machine`（task/EC 过渡兼容） | 要求每个 YAML 手写 `requires_state_machine: true` | 避免改 40 个 schema；声明规则本身即表达「本对象有状态机」 |
| **D-SM-04** | 校验范围 = **结构边**（当前态 → 目标态是否有声明）；`validation_expression` / `preconditions` / 守卫业务判据仍由规则引擎与对象守卫负责 | 在守卫里重复求值全部条件 | 重复求值会产生第二套错误语义，且需要完整规则上下文 |
| **D-SM-05** | 错误契约复用 `STATE_MACHINE_VIOLATION`（HTTP 400），`details` 携带 from/to/可用目标态 | 新增 `STATE_TRANSITION_NOT_ALLOWED` | 错误码与 `_response_contract`、`error_codes` 已登记，前端零改造 |
| **D-SM-06** | 服务层用 `ds.execute` 直写状态视为**内部通道**，不纳入守卫（各自已有业务守卫） | 把服务层也强制走规则 | 服务层迁移伴随跨表副作用，规则引擎表达不了；强行收口会破坏事务边界 |
| **D-SM-07** | 内部旁路仅 `ActionContext.extra['state_transition_bypass']`，由内部调用方设置；**禁止从 HTTP 参数透传**；旁路必须打 warning | 开放 `force=true` 请求参数 | 请求级 escape hatch 等于没有状态机 |
| **D-SM-08** | 灰度开关 `STATE_MACHINE_GUARD_MODE`：`enforce`（默认） / `shadow`（只告警放行） / `off` | 无开关 | 40 个 schema 一次收紧，必须留一键回滚 |
| **D-SM-09** | 本轮不做 `closed_reason` / `closed_note` / 受控重开（P1） | 同期加字段与迁移 | 需 20+ schema 与前端表单改动，收益低于边校验 |
| **D-SM-10** | 本轮不统一 `work_order` 大写词表（P1） | 本轮改小写 + 数据迁移 | 涉及存量数据、枚举、规则、筛选、权限码，属独立迁移 |
| **D-SM-11** | 本轮不归一审批二模型（P1，仅文档化策略） | 本轮迁移 `requisition` / `service_request` | 涉及任务账本与历史单据，风险高于收益 |
| **D-SM-12** | 不引入平台级统一状态枚举 | 强制所有对象 draft/submitted/closed | 各对象业务语义不同（`C` 已证实无通用三件套） |

### 0.4 不采纳

| # | 不采纳项 | 出处 | 理由 |
|---|---|---|---|
| N-SM-01 | 平台级统一状态枚举（所有对象强制 draft/submitted/closed） | `P` ServiceNow/Salesforce 的每表状态模型 | 头部产品也是**对象级**状态；统一枚举会抹掉审批态/履约态差异 |
| N-SM-02 | `closed` 改为派生状态 | `P` NetSuite 的派生 status | 我方已用 `fulfillment_status` 承担派生；`closed` 是业务终态，改派生会破坏既有审计与版本锁 |
| N-SM-03 | 引入 BPMN / 流程引擎 | `F` BPM Workflow | 我方是「声明边 + 守卫」，流程引擎解决的是没有的问题 |
| N-SM-04 | `change_request` applied 时连带改目标状态 | 无（部分产品有） | 目标状态受版本锁与业务守卫约束，连带改会绕过 `RevisionGuard` 与关闭守卫 |
| N-SM-05 | 通用状态机注册表（DB 表） | 无 | YAML 已是声明真源，注册表只会漂移 |

---

## 1. 范围与非目标

### 1.1 P0 范围（本轮）

1. **通用边校验**：`crud_update` 改状态时，校验「当前态 → 目标态」在 YAML 中有声明边。
2. **启用与回落**：有 `state_transition` 规则自动启用；无规则回落 `requires_state_machine`。
3. **错误契约**：复用 `STATE_MACHINE_VIOLATION`（400），`details` 结构化可提示。
4. **灰度与旁路**：`STATE_MACHINE_GUARD_MODE` + 内部 `extra` 旁路。
5. **测试与回归**：单测 + 受影响对象回归 + 4 类单据冒烟。

### 1.2 P1 / P2（记录，不实施）

| 级别 | 项 | 说明 |
|---|---|---|
| P1 | `closed_reason` / `closed_note` | 关闭类对象增加可选字段；沿用现有 `input_fields` 机制收集 |
| P1 | 受控重开（reopen） | 仅在 YAML 声明 `closed → X` 边时开放；需产品确认哪些对象可重开 |
| P1 | `work_order` 词表小写化 | `New/In Progress/Waiting/Resolved/Closed/Cancelled` → 小写；含数据迁移 |
| P1 | 审批二模型归一 | 有 `approval:` 段的对象统一用 `approval_status` 只读投影；其余才用 `approved` 状态值 |
| P1 | `engineering_change` 双源收敛 | 删除 `task_state_machine` 中的 EC 硬编码，改为 YAML 规则 |
| P2 | 整体状态派生 | `overall_status` 由子状态派生，只读，不新增写路径 |

### 1.3 非目标

- 流程画布 / 可视化状态机编辑器。
- 状态迁移的定时器、SLA、并行分支。
- 关闭审批链 / 审批快照结构变更。
- 任何前端页面重做（错误提示沿用现有消息通道）。

---

## 2. 事实基线（取证）

### 2.1 写入链路（现状）

```
HTTP PUT /api/v1/{object}/{id}
  └─ BOApi → BOFramework.execute(crud_update)
       ├─ L184 _load_old_data(context)                 # 旧值已就绪
       ├─ L186-L203 G7 守卫（仅 requires_state_machine）
       ├─ L231-L246 事务 + 拦截器链
       │     ├─ P51/52/53 对象守卫（PO/Receipt/TO/Invoice…）
       │     ├─ P95 PersistenceInterceptor（真正落库）
       │     └─ P93 BoStatusInterceptor（写后发事件）
       └─ L248-L267 异常映射 → ActionResult(code, status_code)
```

- 守卫位置 `C`：`bo_framework.py#L183-L203`；`old_data` 在拦截器前载入 `C`：`#L184`、`#L302`、`#L306-L324`。
- 规则执行位置 `C`：`rule_executor.py#L1066-L1074`（Case 3 仅按 `to_state` 匹配，不校验 `from_states`）；`status_entered_at` 写入 `C`：`#L1109-L1112`。
- 现有通用守卫 `C`：`task_state_machine.py#L298-L316`，内部 `require_transition(from, to)` 只认任务硬编码表。

### 2.2 现状守卫矩阵

| 对象族 | YAML 规则 | 现有守卫 | 本次缺口 |
|---|---|---|---|
| `task` | 无（G7 硬编码表） | `requires_state_machine` + `require_transition` | 保留现状 |
| `engineering_change(_line)` | 有（5/…） | `requires_state_machine` + G7 表 | **双源**（P1 收敛） |
| `sales_order` | 有 | `sales_order_guard_service`（关闭/冻结） | 通用更新无边校验 |
| `purchase_order` | 有（6） | `_STATUS_TRANSITIONS` + 审批门禁 | 仅服务/拦截器路径生效 |
| `requisition` / `service_request` | 有（5/…） | 审批决策 + 部分状态检查 | 通用更新无边校验 |
| `transfer_order` | 有（1 条 reverse） | 拦截器**直接拒绝** status 直改 | 已拒绝，但错误码不统一 |
| `work_order` | 有（7，大写词表） | 无 | 边校验缺失 + 词表不一致（P1） |
| `change_request` | 有（6） | 服务层 `INVALID_TRANSITION` | 服务路径已校验；通用更新未校验 |
| `customer_invoice` / `vendor_invoice` / `receipt` | 有 | 各自拦截器/服务 | 通用更新无边校验 |
| `inventory_count` / `inventory_adjustment` / `shipment` | 有 | 各自拦截器/服务 | 通用更新无边校验 |
| 主数据（`address` / `currency` / `org` / `party` …） | 有（2，启用/停用） | 无 | 启用/停用边校验 |
| 行对象（`*_line`） | 部分有 | 行守卫 | 按声明启用 |

> 统计口径：Grep `type: state_transition` = 112 处 / 40 个 schema（含少量注释/文档行，精确数以 loader 为准）；`from_states: []` 零实例（`C`）。
> 声明一致性审计（2026-11-17）：按 `meta/schemas/*.yaml` 解析 `rules[type=state_transition]`，共 **59 个对象 / 177 条规则**，`from_states` 与 `to_state` 全部落在对应字段 options 内，不一致 **0** 条（`C`）。

### 2.3 状态字段与词表

- 状态字段由 YAML 显式声明（`MetaStateTransition.state_field` 必填，空值构造即报错，`C`：`models.py#L345-L369`）。
- 多数对象用 `status`；`fulfillment_status` 是**派生只读**，不参与本次边校验（无 `state_transition` 声明）。
- 词表：单据对象小写（`draft/submitted/...`）；`work_order` 大写（`New/In Progress/...`），`C`：`work_order.yaml#L568-L588`、`#L711-L805`。

### 2.4 审批与关闭的既有语义（本次不改）

| 项 | 结论 | 证据 |
|---|---|---|
| 审批接入点 | 仅 4 个对象有 `approval:`（PO / requisition / SR / TO） | `purchase_order.yaml:201`、`requisition.yaml:83`、`service_request.yaml:79`、`transfer_order.yaml:104` |
| 审批态两模型 | A：`approved` 作为 status 值；B：`approval_status` 只读投影（仅 PO/TO） | `purchase_order.yaml:1115`、`transfer_order.yaml:198` |
| `closed` 语义 | 业务终态，普通 `state_transition` 边 + 对象守卫；不等于审批通过 | `sales_order.yaml#L1519`、`purchase_order_guard_service.py#L56,L266-L270` |
| 关闭守卫 | SO：履约/开票（D46 例外）；PO：跳变表；TO：仅 released + 在途=0 + 已收货；SR：仅 completed→closed | `sales_order_guard_service.py#L360-L385`；`transfer_order_service.py#L676-L716` |
| 变更申请 | `applied` **不改**目标 status；字段白名单仅 `revision_policy.fields` 中 `editable: true` 且非派生 | `change_request_service.py#L138-L151,L256-L265`；`revision_service.py#L25-L33` |

### 2.5 错误契约

| 项 | 现状 | 证据 |
|---|---|---|
| 异常类 | `StateMachineViolationError`，`code='STATE_MACHINE_VIOLATION'` | `exceptions.py#L38-L45` |
| HTTP 映射 | 400 | `bo_framework.py#L254-L258`；`error_codes.py#L129,L220` |
| 响应契约白名单 | 已登记 | `_response_contract.py#L98` |
| 既有测试 | 任务域非法迁移已断言该错误码 | `test_g7_task_domain_meta_migration.py#L518,L545` |

---

## 3. 统一口径（本次要固化的语义）

### 3.1 状态定义

状态是**对象属性**（存库字段），不是平台级枚举。每个对象自行声明 `state_field` 与取值词表；平台只提供「边校验 + 动作权限 + 副作用」三件套。

### 3.2 状态动作

- 一次状态动作 = 一次带目标态的 `crud_update`（或调用服务层生命周期方法）。
- 合法动作集合 = YAML 中 `to_state` 命中目标态、且当前态 ∈ `from_states` 的规则并集（同目标态多条规则 = 多条入口，如 PO 的 `confirm` / `approve`）。
- 动作权限由规则 `action_ref` 走 `ActionPermissionInterceptor`，不在本次改动范围。
- 规则 `condition` / `validation_expression` / `preconditions` 仍由规则引擎与对象守卫执行；边校验**不重复求值**。

### 3.3 审批与状态

- 有独立审批任务的对象：审批真源 = `tasks(type='approval')`；`approval_status` 只是只读投影，**不参与**边校验。
- 无独立审批任务的对象：允许 `approved` 作为状态值，但必须在 YAML 声明 `submitted → approved` 边。
- `approved` 与 `closed` 无派生关系：审批通过 ≠ 关闭；关闭走独立边与对象守卫。

### 3.4 关闭

- `closed` 是业务终态；进入前的前置条件由对象守卫负责（履约、开票、在途、收货等）。
- 本轮**不提供**关闭原因字段与重开路径；`closed` 在声明层无出边即不可离开。
- 后续重开必须以「新增 `closed → X` 声明边」的方式开放，不允许代码硬编码。

### 3.5 变更申请

`change_request` applied 只改内容字段与版本号，不改目标 status；目标状态变更必须另走状态动作（保持现状，写入本文档作为长期约束）。

---

## 4. 收敛设计

### 4.1 新模块 `meta/core/state_machine_guard.py`

职责单一：给定 `meta_object`、旧记录、变更字典，校验结构边。**不查库、不求值条件。**

```python
# meta/core/state_machine_guard.py（示意，非最终代码）
from meta.core.exceptions import StateMachineViolationError
from meta.core.models import RuleType

def resolve_state_fields(meta_object) -> list[str]:
    fields = {r.state_field for r in getattr(meta_object, "rules", [])
              if getattr(r, "rule_type", None) == RuleType.STATE_TRANSITION and r.state_field}
    return sorted(fields) or ["status"]

def check_declared_state_transition(meta_object, old_record, changes, *, bypass=False):
    rules = [r for r in getattr(meta_object, "rules", [])
             if getattr(r, "rule_type", None) == RuleType.STATE_TRANSITION]
    if not rules:
        if meta_object.requires_state_machine():
            _fallback_task_machine(meta_object, old_record, changes)  # TaskTransitionError → StateMachineViolationError
        return
    for field in resolve_state_fields(meta_object):
        if field not in changes:
            continue
        old = (old_record or {}).get(field)
        new = changes.get(field)
        if old in (None, "") or str(old) == str(new):
            continue
        matched = [r for r in rules if r.state_field == field and str(r.to_state) == str(new)]
        if not matched:
            raise _violation(meta_object, field, old, new, "目标状态未声明迁移", rules)
        wildcard = any(not r.from_states for r in matched)
        if not wildcard and str(old) not in {str(x) for r in matched for x in r.from_states}:
            raise _violation(meta_object, field, old, new, "当前状态不允许迁移到目标状态", rules)
```

`_violation()` 组装：

```json
{
  "field_name": "status",
  "rule": "STATE_MACHINE_VIOLATION",
  "message": "采购订单当前状态 draft 不允许迁移到 confirmed",
  "object_type": "purchase_order",
  "from_state": "draft",
  "to_state": "confirmed",
  "allowed_from": ["submitted"],
  "allowed_targets": ["submitted", "cancelled"]
}
```

- `allowed_targets` = 当前态可到达的去重 `to_state` 列表（给前端/调用方自解释）。
- `bypass=True` 时不抛错，返回结构化的 `violation` 供调用方记日志（shadow 模式复用）。

### 4.2 `bo_framework` 接线

替换 `bo_framework.py#L186-L203` 现有 G7 专用块：

```python
if action == CRUD_UPDATE and isinstance(params, dict):
    from meta.core.state_machine_guard import (
        BYPASS_KEY, check_declared_state_transition, resolve_guard_mode)
    if BYPASS_KEY in params:            # 请求体同名键一律忽略
        logger.warning('[BOFramework] ignore request-level %s', BYPASS_KEY)
        params.pop(BYPASS_KEY, None)
    mode = resolve_guard_mode()          # enforce / shadow / off（非法值回落 enforce）
    if mode != "off":
        bypass = bool((context.extra or {}).get(BYPASS_KEY))
        try:
            check_declared_state_transition(
                meta_object, context.old_data, params,
                bypass=(bypass or mode == "shadow"),
                trace_id=context.trace_id or '',
                actor=context.user_name or context.user_id)
        except StateMachineViolationError as e:
            return ActionResult(success=False, message=str(e), errors=e.details,
                                code=StateMachineViolationError.code, status_code=400)
```

- 保留原 `except` 块对 `StateMachineViolationError` 的映射（`#L254-L258`）作为兜底。
- `STATE_MACHINE_GUARD_MODE=shadow` 时不返回失败，但 guarded 函数内部 `logging.warning` 记录 `trace_id / object_type / object_id / from / to / allowed_targets`。

### 4.3 回落策略（过渡期）

| 条件 | 行为 |
|---|---|
| 对象有 `state_transition` 规则 | 走 YAML 边校验（新逻辑） |
| 对象无规则 + `requires_state_machine()` 为真 | 走 `check_meta_object_status_update`，`TaskTransitionError` 转为 `StateMachineViolationError` |
| 对象无规则 + 未声明 `requires_state_machine` | 不校验（保持现状） |

### 4.4 旁路与审计

- 唯一旁路键：`ActionContext.extra['state_transition_bypass']`，由内部调用方（导入/种子/修复脚本）设置。
- HTTP 入口不透传该键；若请求体出现同名键，直接忽略并记 warning。
- 旁路命中时写结构化 warning：`state_transition_bypass object=… id=… from=… to=… actor=…`；不新增 DB 表。

### 4.5 灰度与回滚

| 值 | 行为 | 使用场景 |
|---|---|---|
| `enforce`（默认） | 非法边返回 400 | 正常生产 |
| `shadow` | 只告警，请求继续 | 存量路径盘点 / 紧急回滚 |
| `off` | 完全跳过 | 极端故障 |

回滚 = 改环境变量并重启后端，无需回滚代码。

---

## 5. 兼容性影响面

| 对象族 | 风险 | 验证方式 |
|---|---|---|
| 单据头（SO/PO/requisition/SR/CR/EC） | 前端若直接 PUT 非法 status 将被拒 | 接口回归 + 4 类单据冒烟 |
| `transfer_order` | 已拒绝直改；错误码从对象守卫错误变为统一码 | 单测断言新错误码 |
| 行对象（`*_line`） | 若前端批量改行状态，可能首次被拒 | 行级回归（SO/PO/invoice line） |
| 主数据（启用/停用） | 管理页可能直接改 status | 主数据启停冒烟 |
| `task` | 无变化（回落 G7） | 既有 `test_g7_*` 全绿 |
| 服务层生命周期动作 | 直写 SQL，不受影响 | 各服务既有测试全绿 |

---

## 6. 头部对标与取舍

| 产品 | 状态定义 | 状态动作 | 审批与状态 | 关闭语义 |
|---|---|---|---|---|
| Salesforce `P` | 对象级 Picklist | 校验规则 + 记录锁 | Approval Process 独立，审批中锁记录 | 无统一 closed |
| ServiceNow `P` | 每表 Choice + state model | UI Action + Business Rule | Approval 独立表，不写 record state | Closed Complete / Incomplete / Skipped + close notes |
| SAP `S` | 系统状态 + 用户状态 | Status profile 允许/禁止业务事务 | 审批工作流独立 | 系统状态 CLSD 由业务完成驱动 |
| Oracle Fusion `F` | Lookup + 生命周期 | 动作按钮 + 状态守卫 | 审批任务独立 | Cancel 仅处理中；Closed 走 Return |
| NetSuite `P` | 交易状态 + 履约/开票派生 | 按钮 + 校验 | Pending Approval 融入 status | Close / Reopen 受权限控制 |
| Odoo `P` | Selection + workflow | button method + 守卫 | 审批模块独立 | 无统一 closed，由方法迁移 |
| Dynamics 365 `P` | `statecode` + `statuscode` | 业务规则 + 插件 | 审批独立 | `statecode` 终态 + `statuscode` 细分 |

**对标结论**：

1. 头部产品全部是**对象级状态定义**，没有平台级统一三件套 ⇒ 支持 D-SM-12。
2. 状态动作都**以声明/配置为中心**并配合守卫，而不是散落代码 ⇒ 支持 D-SM-01/04。
3. 审批普遍独立于主状态 ⇒ 支持 D-SM-11（本轮只文档化，不做迁移）。
4. 关闭原因与重开是成熟产品的常见能力 ⇒ 列为 P1，而不是伪造为 P0。
5. 派生状态（NetSuite 的履约/开票）我方已有 `fulfillment_status` / `billing_status` ⇒ 不重复造。

---

## 7. 测试与验收

### 7.1 新增单测 `meta/tests/test_state_machine_guard.py`

| # | 用例 | 期望 |
|---|---|---|
| 1 | `sales_order` draft → submitted | 通过 |
| 2 | `sales_order` draft → confirmed | 400 `STATE_MACHINE_VIOLATION`，`allowed_targets` 含 submitted/cancelled |
| 3 | `purchase_order` submitted → confirmed（两条规则 confirm/approve） | 通过 |
| 4 | `purchase_order` draft → closed | 400，`allowed_from=['confirmed']` |
| 5 | `work_order` `"New"` → `"In Progress"` | 通过（大小写不归一） |
| 6 | `work_order` `"New"` → `"Closed"` | 400 |
| 7 | 无规则对象（如 `currency` 若确无规则） | 不校验，通过 |
| 8 | 同值回写（status 未变化） | 不校验，通过 |
| 9 | `requires_state_machine` 任务对象非法迁移 | 仍返回 400，错误码不变 |
| 10 | `extra['state_transition_bypass']=True` | 放行 + warning |
| 11 | `STATE_MACHINE_GUARD_MODE=shadow` | 非法边放行 + warning |
| 12 | `STATE_MACHINE_GUARD_MODE=off` | 完全跳过 |
| 13 | `BOFramework.execute(sales_order, crud_update)` 非法状态 | 返回 `success=False` / `code=STATE_MACHINE_VIOLATION` / 400（接线验证） |

### 7.2 回归

```powershell
python d:\filework\test.py --file meta/tests/test_state_machine_guard.py --force
python d:\filework\test.py --file meta/tests/test_g7_task_domain_meta_migration.py --force
python d:\filework\test.py --file meta/tests/test_purchase_order_guard.py --force
python d:\filework\test.py --failed
```

### 7.3 冒烟（后端 3010 / 私有槽）

| 场景 | 操作 | 期望 |
|---|---|---|
| 采购订单 | draft → submitted → confirm | 成功；draft → closed 被拒 |
| 销售订单 | confirmed → close（履约满足） | 成功；draft → closed 被拒 |
| 工单 | New → 受理 → 挂起 → 恢复 → 解决 → 关闭 | 全链路成功 |
| 变更申请 | draft → submitted → approve → apply | 成功；apply 后目标 status 不变 |
| 主数据 | 启用 → 停用 | 成功 |

### 7.4 验收口径

- 单测 13 条契约用例全绿（实际文件含 2 条辅助用例，共 15 passed）；`--failed` 无新增失败。
- 冒烟 5 场景全通过。
- `shadow` 模式跑一轮真实流量，告警清单为空（或已逐条处理）。
- spec 与本文件 §2 事实基线无漂移。

### 7.5 验收结果（2026-11-17）

| 项 | 结果 |
|---|---|
| 新增单测 | `meta/tests/test_state_machine_guard.py` **15 passed**（13 条契约用例 + HTTP 层非法跳变、shadow 放行两条辅助） |
| 守卫与相邻回归 | 6 文件 **115 passed**（`test_state_machine_guard` / `test_g7_task_domain_meta_migration` / `test_purchase_order_guard` / `test_meta_api` / `test_user_api_extended` / `test_cleanup_integrity`） |
| 采购/销售单据回归 | `test_sales_order_guard` + `test_sales_order_line_state_transition` **125 passed** |
| 变更申请回归 | `test_change_request_apply` + `test_change_request_decision` + `test_change_request_service` **31 passed**（apply 链路未被守卫改变） |
| HTTP 冒烟 | Flask test client：`PUT /api/v2/bo/sales_order/{id}` draft→confirmed 返回 **400 `STATE_MACHINE_VIOLATION`**，消息为可读中文；draft→submitted 成功（对照） |
| `shadow` 清单 | `STATE_MACHINE_GUARD_MODE=shadow` 跑 BO API **111 用例**，bypass warning **0 条**；静态审计 59 对象 / 177 条规则 / 声明不一致 **0 条** |
| `--all` 全量 | 至 99.8% 后长尾用例卡住（约 14 分钟无进度）被终止：16832 passed / 90 failed / 25 errors |
| `--all` 失败归因 | 33 条 `doc_flow_rule has no column named condition` = 另一会话未提交的规则 schema 改动（测试库缺列）；19 条 `ConnectionRefusedError` = 依赖常驻后端的用例；6 条 `no such table: filter_variants` = 同类 schema 漂移；其余 400/数据权限断言串行重跑全绿，属并发假失败。**全量失败记录中 `STATE_MACHINE_VIOLATION` / `from_state_not_allowed` / `state_machine_guard` 命中数均为 0** |
| 冒烟方式说明 | live 页面冒烟未执行（共享槽后端 commit 落后、私有槽后端无法拉起），以单测 + HTTP 冒烟替代；页面级回归留待私有槽可用时补做 |

---

## 8. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| 存量前端直接 PUT status 的路径被拒 | 页面操作失败 | 先 `shadow` 收集清单；逐条改为动作接口 |
| 部分对象规则只覆盖部分边 | 原本允许的直改被拒 | 在 YAML 补声明边（唯一真源），不改代码 |
| 多状态字段对象误判 | 错误拒绝 | 按 `state_field` 分别校验；无规则字段不纳入 |
| 规则 `condition` 与边校验语义混淆 | 用户看到「不允许」但条件是主因 | 错误消息只描述结构边；条件错误仍由规则引擎返回 |
| 回滚 | — | `STATE_MACHINE_GUARD_MODE=off` 即时生效，无需回滚代码 |

---

## 9. 任务拆分

见 [`tasks-state-machine-2026-11-17.md`](./tasks-state-machine-2026-11-17.md)（T1–T9）。

---

## 10. 待确认（TBD）

| ID | 问题 | 推荐 |
|---|---|---|
| TBD-1 | 首版默认 `enforce` 还是先 `shadow` 一周？ | 默认 `enforce`，验收前用 `shadow` 跑一轮真实流量 |
| TBD-2 | 本轮是否只做 P0（边校验），P1 全部延后？ | 是（按 §1.2 分期） |
| TBD-3 | 是否接受「服务层直写 SQL 不纳入守卫」？ | 是（D-SM-06，各服务已有业务守卫） |
| TBD-4 | 是否保留内部旁路 `state_transition_bypass`？ | 保留，但仅限内部调用方，HTTP 不透传 |

---

## 11. 参考资料

- 仓内：`meta/core/bo_framework.py`、`meta/core/rule_executor.py`、`meta/core/task_state_machine.py`、`meta/core/models.py`、`meta/core/exceptions.py`、`meta/core/error_codes.py`、`meta/api/_response_contract.py`、`meta/schemas/*.yaml`、`meta/services/*_guard_service.py`、`meta/services/change_request_service.py`、`meta/services/revision_service.py`。
- 产品公开文档（`P`/`S`/`F`）：Salesforce Approval Process 与 Validation Rules；ServiceNow State Transitions / Close notes；SAP Status Profile / User Status；Oracle Fusion Order Management 生命周期与审批；NetSuite Transaction Status / Close / Reopen；Odoo Workflow / Button Method；Dynamics 365 `statecode` / `statuscode`。
