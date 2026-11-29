# 作业层规则模型加固 — 实现方案

- 依据：`docs/specs/plan-asset-rule-model-wiring-2026-11-22.md`、`docs/specs/plan-work-order-closure-2026-11-28.md` 与 2026-11-28 全量调研结论
- 目标：把「规则定义 → 判定 → 留痕 → 呈现」四层链路收口，消除绕过路径，补齐追溯与可配置性
- 约束：测试唯一入口 `python d:\filework\test.py`；schema 先改 yaml → `sync_schema --generate` → `--check` 零漂移；不新增表（M3 的隔离点除外，且列为下期）；主工作树有其他会话在途文件，本方案只新增/修改下列文件

## 0. 契约摘要

| # | 变更 | 文件 | 影响面 | 验收 |
|---|---|---|---|---|
| M1-1 | status 字段禁止经 CRUD 写入 | `meta/core/interceptors/work_order_lifecycle_guard_interceptor.py` | 通用 PUT/批量更新/导入主路径 | 契约测试 + 全量工单测试 |
| M1-2 | 创建时忽略 payload.status | `meta/services/work_order_service.py` | 工单创建 | 服务测试 |
| M1-3 | hold/resume/resolve 专用 POST | `meta/api/work_order_api.py`、`src/components/bo/StateTransitionButtons.vue` | 状态按钮 | 生产流程测试 |
| M1-4 | 阻断清单查询接口 | `meta/services/work_order_closure_service.py`、`meta/api/work_order_api.py` | 关单/取消前端 | 闭包测试 |
| M2-1 | trace rule_key 统一取 RULES | `meta/services/work_order_service.py`、`meta/services/case_service.py` | 追溯聚合 | 断言 rule_key |
| M2-2 | 5 处 block 补 trace | permit / case / 拦截器 | 追溯完整性 | 许可测试 |
| M2-3 | RULES 补登记 6 个码 | `meta/core/asset_rule_codes.py` | 词汇表 | 契约测试 |
| M2-4 | trace 开关与体量观测 | `meta/core/rule_trace.py`、`scripts/service_manager.py` | 运维 | doctor 输出 |
| M3-1 | dims 接线（org 优先） | `meta/services/work_order_service.py` | 参数分档 | 参数测试 |
| M3-2 | 领料条件更新（CAS） | `meta/services/work_order_service.py` | 并发正确性 | 并发用例 |
| M3-3 | 隔离点 / 关闭结果分类 | 设计说明（下期） | 许可与关单语义 | — |

## 1. M1 入口收敛

### M1-1 status 只读（确定性优先，走拦截器而非 field_policies）

现状：`work_order_lifecycle_guard_interceptor`（priority=53）仅在 `crud_update` 且 `status ∈ {Closed, Cancelled}` 时拒绝；`accept/hold/resume/resolve` 经通用 PUT 可写，且不执行副作用。

改法：
- 拦截条件改为「请求体包含 `status` 且值与库中不一致」即拒绝，返回 `WO_STATUS_WRITE_FORBIDDEN`；值相同则放行（避免前端整对象回写被误伤）。
- 当前值取自拦截器上下文的 before 快照；若上下文未提供，则 `ds.query('SELECT status FROM work_orders WHERE id=?')` 兜底，仅一次查询。
- 保留 53 号优先级，不新增拦截器。

风险与验证：
- 内部状态写入（`transition_service.apply_state` 的 CAS、关单/取消直写 `ds.update`）不经过 `crud_update`，不受影响；上线前用 `test_work_order_production.py` 全流程回归确认。
- `field_policies` 方案（`purchase_order.yaml:78-96` 语法）留作 P2：现有 `when: {state: [...]}` 无法表达「永远只读」，且 `readonly_always` 是静默跳写而非拒绝。

### M1-2 创建忽略 status

- `create_work_order` 写库前固定 `status = 'New'`，从 payload 移除 `status`；如需导入历史工单，走单独的 `create_historical`（本期不做）。
- 同一处补 `ST_STATE_INVALID` 之外的说明注释：状态只能由转换产生。

### M1-3 三条专用路由

新增（与 start/close/cancel 同风格，`@require_permission('work_order:update')`，`with service.ds.transaction()`）：

| 路由 | 服务方法 | 要点 |
|---|---|---|
| `POST /work-orders/<id>/hold` | `pause_work_order` | 仅 In Progress |
| `POST /work-orders/<id>/resume` | `resume_work_order` | 仅 Waiting |
| `POST /work-orders/<id>/resolve` | `resolve_event` | 透传 payload 白名单键（故障码等），触发 TECO/故障码/预留释放 |

前端 `StateTransitionButtons.vue` 执行分支（现 :186-190 的 `apiV2.put` 兜底）改为 `action → 端点` 显式映射表；未映射的 action 直接报错，不再回落到 PUT。

### M1-4 阻断清单接口

`WorkOrderClosureService` 新增纯读方法：

```python
def list_blockers(self, work_order_id, mode='close') -> dict:
    # 复用 _pending_tasks/_pending_operations/_open_permits/_open_materials/_open_reservations
    # 不抛错、不写 trace、不写事件
    return {'id': ..., 'status': ..., 'closeable': bool,
            'blockers': [{'code': ..., 'message': ..., 'details': {...}}]}
```

- `mode='cancel'` 只算「已领未退 + 原因必填」。
- 路由：`GET /work-orders/<id>/close-blockers`、`GET /work-orders/<id>/cancel-blockers`，权限 `work_order:read`。
- 前端：点关闭/取消先拉清单；有阻断 → 弹窗逐项列出（每项可跳转到 tasks/permits/materials 子页），无阻断 → 原确认框。
- 同时把 `WO_CANCEL_REASON_REQUIRED` 登记进 RULES（`state_machine:work_order.cancel`，block）。

## 2. M2 留痕与键对齐

### M2-1 rule_key 单一来源

- 服务层不再调用 `bo_yaml_key(...)` 生成 trace 键，统一改为 `RULES[CODE]['rule_key']`（`work_order_closure_service.py` 已按此写法）。
- 需替换 4 组：TECO 计数点、设备生命周期、领料（`WO_ISSUE_*`）、case 关闭（`CASE_*`）。
- `RULES` 内的 `state_machine:*` 字符串保持不变（当前无 `state_machine_key()` 生成器，新增生成器属过度设计）；一致性由「消费方只读 RULES」保证。

### M2-2 补齐 5 处 block trace

- `work_order_service.py:1909-1936`（`record_permit`）：`WO_PERMIT_TYPE_REQUIRED`、`WO_PERMIT_STATUS_INVALID`；`:1946-1954`（`revoke_permit`）：`WO_PERMIT_NOT_FOUND`。三处均在 raise 前无 trace，且方法内无 trace_id 入参，需自行 `uuid4().hex` 并把 `trace_id` 放进 `WorkOrderError.details`。
- `case_service.py:311-315`：`CASE_EVIDENCE_REQUIRED` 直接 raise，缺 block trace。
- 拦截器：`WO_STATUS_WRITE_FORBIDDEN` —— 用 `context.trace_id or uuid4().hex` + `trace_rule(..., decision='block')`，写 trace 包在 try/except 内（fail-open），拒绝本身不受影响；`trace_id` 同时放进 `StateMachineViolationError.details`。
- 注：`_assert_release_permits`（`work_order_service.py:1977-2030`）释放侧 3 条许可阻断**已有** trace，不在补齐范围。

### M2-3 RULES 补登记

本期只补「业务规则」类，不把入参校验塞进 RULES：

| code | rule_key | severity |
|---|---|---|
| `WO_CANCEL_REASON_REQUIRED` | `state_machine:work_order.cancel` | block |
| `ST_STATE_INVALID` | `state_machine:work_order` | block |
| `CASE_TRANSITION_INVALID` | `state_machine:case` | block |
| `CASE_VERIFICATION_REQUIRED` | `state_machine:case.close` | block |
| `WO_ISSUE_CONFLICT`（新增，M3-2 依赖） | `state_machine:work_order.issue` | block |
| `WO_REOPEN_NOT_ALLOWED`（如做重开） | `state_machine:work_order.reopen` | block |

其余 `ST_*` 保持现状，在 `asset_rule_codes.py` 顶部注释里说明「入参/调度校验不入 RULES」。

### M2-4 trace 体量与开关

- `rule_trace.py` 读 `RULE_TRACE_MODE`：`full`（默认）/`block_only`/`off`；`block_only` 时 allow/skip 不落库。
- `service_manager.py doctor` 增加：`rule_traces` 总行数、近 7 天增量、最大单日增量；超阈值输出 warn。
- 不做自动清理（避免引入新定时任务），清理走运维 SQL。

## 3. M3 维度与并发

### M3-1 dims 接线

- 新增 `_dims_for_work_order(work_order, item_group_id=None)`：`org_id` **不能**直接取 `work_order['org_id']` —— `work_orders` 表没有该列（`generated_schema.sql:7084-7144` 与 `meta/migrations/` 均无），`work_order.yaml:110-114` 的 `org_scope.field: org_id` 只是声明；唯一口径是 `InventoryReservationService(self.ds).resolve_work_order_org(work_order)`（`:1217-1226`，项目 → SO 抬头 → SO 行库位 → 兜底）。`document_type_id` / `line_type_id` 在 work_order 表同样不存在，不接。
- 现状复核：备件预留**已经**传 `{'org_id','item_group_id'}`（`work_order_service.py:1831-1834`），M3-1 的真实缺口是其余 4 个参数仍传 `{}`：`_assert_release_ready`（min_operations，:1549）、`_assert_failure_code`（:1670）、`_assert_release_permits`（permit bypass，:2008）、`_assert_budget`（:1088-1101）。
- 每个参数接入后，在 `asset_rule_params.py` 的注释列标注「支持维度」，避免再次空转。

### M3-2 领料条件更新

- 现状：读 `qty_issued` / `qty_returned`（`work_order_service.py:888-922`）→ Python 计算 → `ds.update`（:927-937），读改写之间无任何并发保护；`work_order_component.yaml` 无 `version` 列，不能走乐观锁。
- 改法：改为单语句 CAS `ds.execute("UPDATE work_order_components SET qty_issued=?, qty_returned=? WHERE id=? AND qty_issued=? AND qty_returned=?")`，用读到的旧值做等值条件；`cursor.rowcount != 1` 时抛 `WO_ISSUE_CONFLICT`（details 带 `expected_qty_issued` / `expected_qty_returned` / `trace_id`），由调用方重试。
- 语义已核实：`SQLDataSource.execute` / `MemDataSource.execute`（`meta/tests/shared/mocks.py:420-424`）都返回带 `rowcount` 的 cursor，无需补实现；只需补一条单测固定该语义。
- 事务边界不变（`record_component_issue` 目前无 HTTP 路由、无外层事务）；单语句 CAS 本身原子，失败时写 trace 后抛错即可。
- 若后续要 HTTP 化领料，再补幂等键（`request_id` + `service_events` 去重）；本期只修正确性。

### M3-3 下期设计（本期只记录，不实现）

- **许可隔离点**：`work_order_permit_isolation(permit_id, isolation_type, tag_no, locked_by, verified_by, verified_at)`，释放前逐项验证。对照 Sphera / IntelliPERMIT 的「隔离计划 + 现场验证」，现有 `work_order_permits` 只有类型与有效期。
- **关闭结果分类**：`close_result ∈ {normal, incomplete, asset_scrapped, asset_returned}`。ServiceNow 的 Closed Complete/Closed Incomplete、Infor M3 关单的四种结果都表明「关闭」不只有归档一种含义。
- **重开路径**：Oracle `uncomplete`、Maximo `HISTEDIT`；至少提供「管理员反关单」并写 trace。

## 4. 二次对照要点（相对上轮新增）

| 产品 | 可借鉴点 | 与本项目差异 |
|---|---|---|
| IFS Cloud | 工作级 9 状态（Prepared/Released/Work Started/Work Done/Reported/Finished）+ On Hold 独立开关；取消条件：有交易或采购申请不可取消；有预留则取消时自动清预留并关闭物料行 | 我们无 Reported/Finished 分层，关单即归档 |
| Infor M3 | 关单前置：所有工序与物料行完成 + 服务已批准；关单四种结果（关闭 / 报废 / 回库存 / 回服务） | 我们只有一种关单结果 |
| ServiceNow FSM | 双终态 Closed Complete / Closed Incomplete；全部任务关闭自动关单；发货未到则阻断取消 | 我们只有 Closed，不区分完成质量 |
| Sphera / Enablon / IntelliPERMIT | 许可为独立工作流 + 逐项隔离点验证 + 能力校验签核 + 现场复核 | 我们是工单子表，只有类型/有效期 |

结论：本期不扩状态机（改动面大、需产品决策），但 M1-4 的阻断清单与 M3-3 的关闭结果分类，是最接近头部体验且成本可控的两处。

## 5. 验收矩阵

| 变更 | 测试文件 | 用例要点 |
|---|---|---|
| M1-1 | `test_lifecycle_schema_contracts.py`、`test_work_order_service.py` | PUT 改 status 任意值被拒；同值回写放行；专用接口不受影响 |
| M1-2 | `test_work_order_service.py` | payload 带 status=Closed 创建后仍为 New |
| M1-3 | `test_work_order_production.py` | hold/resume/resolve 走 POST 全流程通；PUT 路径失效 |
| M1-4 | `test_work_order_closure.py` | 5 类阻断各 1 条；无阻断 closeable=true；cancel 模式 |
| M2-1 | `test_work_order_service.py` | trace.rule_key == RULES[code]['rule_key'] |
| M2-2 | `test_work_order_permit.py` | 3 条许可阻断各产生 1 行 block trace |
| M2-3 | `test_lifecycle_schema_contracts.py` | RULES 条目字段完整 |
| M3-1 | `test_work_order_service.py` | 组织维覆盖生效 |
| M3-2 | `test_work_order_service.py` | 模拟并发第二次写入抛 WO_ISSUE_CONFLICT |
| 全局 | `sync_schema --check --against snapshot` | 零漂移（本方案不改表结构） |

## 6. 风险与回滚

| 风险 | 处置 |
|---|---|
| status 全禁写会打断前端 hold/resume/resolve | 后端 3 路由与前端映射必须同批上线，先合后端再合前端会导致按钮失效 |
| 拦截器需读当前状态，可能多一次查询 | 优先用上下文 before 快照；无快照才查库 |
| rule_key 换值影响既有追溯看板/查询 | 上线前检索 `rule_traces.rule_key` 的消费方（API/前端 tab） |
| CAS 用 `qty_issued` / `qty_returned` 等值匹配，SQLite REAL 是浮点 | 只比较「读到的原值」，不做算术后比较；写入值由旧值 + 增量得到，测试覆盖 0.1+0.2 场景 |
| `ds.execute` rowcount 语义已在 `SQLDataSource` 与 `MemDataSource` 一致 | 补 1 条单测固定语义，后续换适配器不会静默破坏 CAS |
| 本方案不改表结构 | 若 M3-3 落地则需新迁移号（以当时最高已提交号 +1 为准） |

## 7. 实现级细化（2026-11-28 复核后）

> 本章是执行手册：每条改动给出文件、锚点、目标代码或替换规则、验收断言。上文 §1-§3 保留为设计意图，冲突时以本章为准。

### 7.0 复核修正（覆盖上文）

| 上文表述 | 复核结论 | 依据 |
|---|---|---|
| 测试 `test_production_work_order_flow.py` | 文件不存在，正确名为 `test_work_order_production.py` | `meta/tests/service/` 实际清单 |
| 前端「开始」已走专用 POST | **未生效**：YAML 规则 id 是 `accept_work_order`，组件判断的是 `start_work_order`，属死分支，实际仍走通用 PUT | `work_order.yaml:1107` vs `StateTransitionButtons.vue:164-165` |
| M2-2 许可 trace 缺 3 处 | 缺口在 `record_permit` / `revoke_permit`；释放侧 `_assert_release_permits` 已有 trace | `work_order_service.py:1909-1954` / `:1977-2030` |
| M3-1 dims 只有备件预留传 | 成立；备件预留已传 `org_id + item_group_id`，其余 4 个参数仍传 `{}` | `work_order_service.py:1831-1834` |
| M3-2 需补 `MemDataSource.execute` rowcount | 已支持，无需实现，只需补一条语义单测 | `meta/tests/shared/mocks.py:420-424` |
| M2-3「RULES 补 6 码」 | 收敛为 4 条业务码 + 1 条新增码；`CASE_*` 入参/调度校验码**不**进 RULES | `asset_rule_codes.py` 文件头注释 |

### 7.1 M1-1 拦截器：全边拒绝 + 创建拒绝非法初态

文件：[work_order_lifecycle_guard_interceptor.py](file:///d:/filework/excel-to-diagram/meta/core/interceptors/work_order_lifecycle_guard_interceptor.py)（整文件替换，`priority` 保持 53、注册方式不变）

行为矩阵：

| action | params.status | 结果 |
|---|---|---|
| `crud_update` | 缺失 / 等于库中值 | 放行（整单保存带原值） |
| `crud_update` | 任意其他值 | 拒绝 `WO_STATUS_WRITE_FORBIDDEN` |
| `crud_create` | 缺失 / `New` | 放行 |
| `crud_create` | 其他值 | 拒绝 `WO_STATUS_WRITE_FORBIDDEN` |
| 其他 action | — | 不执行 |

目标代码：

```python
# -*- coding: utf-8 -*-
"""工单生命周期入口守卫 —— 状态只能由专用命令迁移。

拒绝面：crud_update 写任何非当前状态；crud_create 写非 New 初态。
放行面：同值回写；context.extra[INTERNAL_LIFECYCLE_KEY] 内部放行标记。
拓扑兜底仍由 state_machine_guard 负责（校验边是否合法），职责不重叠。
"""

import logging
import uuid

from meta.core.asset_rule_codes import RULES, WO_STATUS_WRITE_FORBIDDEN
from meta.core.exceptions import StateMachineViolationError
from meta.core.interceptors.base import Interceptor
from meta.core.rule_trace import trace_rule

logger = logging.getLogger(__name__)

OBJECT = 'work_order'
STATUS_FIELD = 'status'
STATUS_NEW = 'New'
INTERNAL_LIFECYCLE_KEY = 'work_order.lifecycle.internal'

#: 目标状态 → 唯一合法入口（写进错误 details，前端可直接提示）
_ENTRYPOINT = {
    'In Progress': 'POST /api/v1/work-orders/<id>/start',
    'Waiting': 'POST /api/v1/work-orders/<id>/hold',
    'Resolved': 'POST /api/v1/work-orders/<id>/resolve',
    'Closed': 'POST /api/v1/work-orders/<id>/close',
    'Cancelled': 'POST /api/v1/work-orders/<id>/cancel',
}


class WorkOrderLifecycleGuardInterceptor(Interceptor):
    @property
    def priority(self) -> int:
        return 53

    def should_execute(self, context) -> bool:
        if getattr(context.meta_object, 'id', None) != OBJECT:
            return False
        if context.action not in ('crud_update', 'crud_create'):
            return False
        params = context.params if isinstance(context.params, dict) else {}
        return STATUS_FIELD in params

    def before_action(self, context) -> None:
        extra = getattr(context, 'extra', None) or {}
        if extra.get(INTERNAL_LIFECYCLE_KEY):
            return
        params = context.params if isinstance(context.params, dict) else {}
        target = str(params.get(STATUS_FIELD) or '').strip()

        if context.action == 'crud_create':
            if target in ('', STATUS_NEW):
                return
            self._reject(context, target, None, action='create')
            return

        current = self._current_status(context)
        if current is not None and target == current:
            return
        self._reject(context, target, current, action='update')

    def _current_status(self, context):
        old = getattr(context, 'old_data', None)
        if isinstance(old, dict) and old.get(STATUS_FIELD):
            return str(old[STATUS_FIELD])
        object_id = getattr(context, 'object_id', None)
        if object_id is None:
            return None
        try:
            rows = context.data_source.query(
                f'SELECT {STATUS_FIELD} FROM work_orders WHERE id = ?', [object_id])
            return str(rows[0][STATUS_FIELD]) if rows else None
        except Exception:  # noqa: BLE001 —— 读不到按「无法确认」保守拒绝
            logger.warning('读取工单当前状态失败: id=%s', object_id, exc_info=True)
            return None

    def _reject(self, context, target, current, action):
        rule = RULES[WO_STATUS_WRITE_FORBIDDEN]
        trace_id = getattr(context, 'trace_id', None) or uuid.uuid4().hex
        detail = {
            'field_name': STATUS_FIELD,
            'rule': WO_STATUS_WRITE_FORBIDDEN,
            'message': rule['message'],
            'i18n_key': '',
            'params': {'status': target, 'current_status': current,
                       'action': action,
                       'allowed_endpoint': _ENTRYPOINT.get(target)},
            'trace_id': trace_id,
        }
        try:  # fail-open：痕迹失败不影响拒绝
            trace_rule(
                context.data_source, trace_id=trace_id,
                rule_key=rule['rule_key'], object_type=OBJECT,
                object_id=getattr(context, 'object_id', None),
                decision='block', violation_code=WO_STATUS_WRITE_FORBIDDEN,
                inputs={'action': context.action, 'target_status': target,
                        'current_status': current},
                message=rule['message'], actor=getattr(context, 'user_name', None),
            )
        except Exception:  # noqa: BLE001
            logger.warning('写 WO_STATUS_WRITE_FORBIDDEN trace 失败', exc_info=True)
        raise StateMachineViolationError(message=rule['message'], details=[detail])

    def after_action(self, context) -> None:
        return None
```

边界：`crud_update` 若 `params` 无 `id`（批量更新），`object_id` 为空 → `_current_status` 返回 None → 拒绝（保守）。批量更新写 status 本就应禁止。

### 7.2 M1-2 创建入口固定 New

文件：[work_order_service.py](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py)

| 锚点 | 现状 | 改为 |
|---|---|---|
| `:416`（`_create_manual` 或同类） | `'status': payload.get('status') or STATUS_NEW` | `'status': STATUS_NEW` |
| `:653`（`_create_from_production`） | 同上 | 同上 |

在赋值前加一行：`if payload.get('status') not in (None, '', STATUS_NEW): logger.warning('[work_order] 创建忽略外部 status=%s', payload.get('status'))`。

说明：通用 BO 创建（`POST /api/v1/bo/work_order`）不经过本服务，由 7.1 拦截器拒绝；两条路径覆盖后，系统内不存在「创建即终态」的入口。

### 7.3 M1-3 补齐 3 个命令入口（后端）

文件：[work_order_api.py](file:///d:/filework/excel-to-diagram/meta/api/work_order_api.py)

复用现有 `_actor()` / `_get_service()` / `with service.ds.transaction()` / `error_response` 风格，新增统一映射 helper：

```python
def _wo_error(e, *, action_label, default_code):
    if isinstance(e, WorkOrderError):
        status = 404 if e.rule == 'ST_NOT_FOUND' else 400
        return error_response(
            str(e), code=e.rule or 'INVALID_PARAMETER', status=status,
            details=e.details or ({'field': e.field_name} if e.field_name else None))
    logger.exception('[work_order] %s失败', action_label)
    return error_response(f'{action_label}失败', code=default_code, status=500,
                          details=str(e))
```

| 路由 | 权限 | 调用 | 请求体映射 |
|---|---|---|---|
| `POST /<int:id>/hold` | `work_order:update` | `service.pause(id, actor=_actor(), note=...)` | `note` ← `note` \| `reason` |
| `POST /<int:id>/resume` | `work_order:update` | `service.resume(id, actor=_actor(), note=...)` | `note` ← `note` \| `reason` |
| `POST /<int:id>/resolve` | `work_order:update` | `service.resolve_event(id, actor=_actor(), payload=payload, note=..., override_reason=...)` | `note`、`override_reason` 原样 |
| `GET /<int:id>/close-blockers` | `work_order:read` | `WorkOrderClosureService(ds).list_blockers(id, for_cancel=False)` | — |
| `GET /<int:id>/cancel-blockers` | `work_order:read` | `WorkOrderClosureService(ds).list_blockers(id, for_cancel=True)` | — |

`resolve` 必须走 `resolve_event`：它同时结算 SLA/计划行并执行 `resolve` 边；直接写 status 会丢结算。

前端映射（[StateTransitionButtons.vue](file:///d:/filework/excel-to-diagram/src/components/bo/StateTransitionButtons.vue#L160-L191)）：把 3 个 `isWorkOrderXxx` 布尔换成表驱动，并**修正 accept 死分支**：

```js
const WO_ENDPOINTS = {
  accept_work_order: 'start',
  hold_work_order: 'hold',
  resume_work_order: 'resume',
  resolve_work_order: 'resolve',
  close_work_order: 'close',
  cancel_work_order: 'cancel',
}
const woAction = props.objectType === 'work_order' ? WO_ENDPOINTS[transition.id] : null
if (woAction) {
  const body = {}
  for (const key of ['reason', 'note', 'override_reason']) {
    if (payload[key]) body[key] = payload[key]
  }
  data = await apiV1.post(`/work-orders/${props.objectId}/${woAction}`, body)
} else {
  data = await apiV2.put(`/bo/${props.objectType}/${props.objectId}`, payload)
}
```

同步修正过期用例 [StateTransitionButtons.start.spec.js](file:///d:/filework/excel-to-diagram/src/components/bo/__tests__/StateTransitionButtons.start.spec.js)：`start_work_order` → `accept_work_order`，`toState: 'Accepted'` → `'In Progress'`。

### 7.4 M1-4 阻断清单

文件：[work_order_closure_service.py](file:///d:/filework/excel-to-diagram/meta/services/work_order_closure_service.py)

只读、不抛业务异常（除工单不存在）；查询函数直接复用现有 5 个 `_pending_tasks/_pending_operations/_open_permits/_open_materials/_open_reservations`。

```python
def list_blockers(self, work_order_id, *, for_cancel: bool = False) -> dict:
    work_order = self._work_order_or_404(work_order_id)  # 现有取数逻辑抽一层
    if for_cancel:
        checks = ((WO_CANCEL_MATERIAL_OPEN, 'material',
                   self._open_materials, '存在已领未退物料'),)
    else:
        checks = (
            (WO_CLOSE_TASK_PENDING, 'task', self._pending_tasks, '存在未结执行任务'),
            (WO_CLOSE_OPERATION_PENDING, 'operation', self._pending_operations, '存在未结工序'),
            (WO_CLOSE_PERMIT_OPEN, 'permit', self._open_permits, '存在未关闭许可'),
            (WO_CLOSE_MATERIAL_OPEN, 'material', self._open_materials, '存在未清物料'),
            (WO_CLOSE_RESERVATION_OPEN, 'reservation', self._open_reservations, '存在未释放预留'),
        )
    blockers = []
    for code, kind, query, message in checks:
        try:
            items = query(work_order_id) or []
        except Exception:  # noqa: BLE001 —— 单项查询失败降级为「有阻断」
            logger.exception('[work_order] blocker 查询失败: %s', kind)
            items = [{'error': 'check_failed'}]
        if items:
            blockers.append({'code': code, 'kind': kind, 'message': message,
                             'count': len(items), 'items': items[:20]})
    return {
        'id': work_order_id,
        'status': work_order.get('status'),
        'closeable': not blockers if not for_cancel else None,
        'cancellable': not blockers if for_cancel else None,
        'blockers': blockers,
    }
```

返回示例：

```json
{"success": true, "data": {"id": 12, "status": "Resolved", "closeable": false,
 "blockers": [{"code": "WO_CLOSE_MATERIAL_OPEN", "kind": "material", "count": 2,
               "message": "存在未清物料", "items": [{"component_id": 3, "qty_open": 1.5}]}]}}
```

不改 `close_work_order` / `cancel_work_order` 的校验链（避免动已通过 15 条 closure 测试的行为）；用一条测试断言「blockers 为空 ⇔ close 成功」防止两套口径漂移。

### 7.5 M2-1 rule_key 对齐（4 组 8 处）

规则：trace 的 `rule_key` 一律取 `RULES[<本次 violation_code>]['rule_key']`，不再用 `bo_yaml_key(...)`。

| 文件:行 | 现写 | 改为 |
|---|---|---|
| `work_order_service.py:1555` | `bo_yaml_key('work_order', 'resolve')` | `RULES[WO_TECO_COUNT_POINT_PENDING]['rule_key']` |
| `work_order_service.py:1584` | `bo_yaml_key('equipment', 'lifecycle')` | `RULES[WO_RELEASE_EQUIPMENT_RETIRED]['rule_key']` |
| `work_order_service.py:838`（`issue_rule_key`） | `bo_yaml_key('work_order_component', 'issue')` | 删除变量，各 trace 点用 `RULES[WO_ISSUE_*]['rule_key']` |
| `case_service.py:381` | `bo_yaml_key('case', 'close')` | 各 raise 点用 `RULES[CASE_CLOSE_OPEN_WORK_ORDER / CASE_CLOSE_CODE_REQUIRED / CASE_EVIDENCE_REQUIRED]['rule_key']` |

保留 `bo_yaml_key` 的其他用途（若有），只改上述 trace 赋值。

### 7.6 M2-2 补 5 处 block trace

| 文件:行 | code | 做法 |
|---|---|---|
| `work_order_service.py:1909-1936` | `WO_PERMIT_TYPE_REQUIRED` / `WO_PERMIT_STATUS_INVALID` | 方法开头 `trace_id = trace_id or uuid.uuid4().hex`；raise 前 `self._trace(trace_id, RULES[code]['rule_key'], 'block', object_id=..., violation_code=code, message=...)`；`details['trace_id']=trace_id` |
| `work_order_service.py:1946-1954` | `WO_PERMIT_NOT_FOUND` | 同上 |
| `case_service.py:311-315` | `CASE_EVIDENCE_REQUIRED` | 同上（服务内已有 `_trace` 等价写法时复用） |
| 拦截器 `_reject` | `WO_STATUS_WRITE_FORBIDDEN` | 见 7.1 代码 |

注意：`record_permit` / `revoke_permit` / `record_component_issue` / `expand_components` 当前无 HTTP 路由（不可达）。本期只补痕迹，不补路由；补路由另立任务。

### 7.7 M2-3 RULES 登记与一致性

新增 4 条（`WO_CANCEL_REASON_REQUIRED`、`ST_STATE_INVALID`、`CASE_TRANSITION_INVALID`、`CASE_VERIFICATION_REQUIRED`）+ M3-2 的 `WO_ISSUE_CONFLICT`，字段与现有条目一致（`rule_key / severity / message`）。

一致性用例（加到 [test_rule_trace.py](file:///d:/filework/excel-to-diagram/meta/tests/core/test_rule_trace.py)，避免新建测试文件触发 env_flags 登记）：

```python
_ALLOWED_PREFIXES = ('state_machine:', 'control_parameter:', 'bo_yaml:')
_EXCLUDE = {'FAILURE_CODE_ENUM_TYPE'}          # 字典类型常量，非规则码
_WO_CODES = {v for k, v in vars(asset_rule_codes).items()
             if k.isupper() and isinstance(v, str) and v.startswith(('WO_', 'CASE_', 'ST_'))}

def test_every_business_code_registered():
    assert _WO_CODES - _EXCLUDE <= set(asset_rule_codes.RULES)

def test_rule_keys_well_formed():
    for code, meta in asset_rule_codes.RULES.items():
        assert meta.get('rule_key'), code
        assert meta['rule_key'].startswith(_ALLOWED_PREFIXES), (code, meta['rule_key'])
        assert meta.get('severity') in ('block', 'warn', 'info'), code
```

`CASE_*` 的 28 个错误响应码不进 RULES：它们由 `case_service` 直接 raise、不经规则判定；在 `asset_rule_codes.py` 顶部注释写明排除理由，并在用例里用 `_EXCLUDE` 之外的白名单固定（只允许 `CASE_` 前缀且非 3 个已登记码）。

### 7.8 M2-4 trace 开关

文件：[rule_trace.py](file:///d:/filework/excel-to-diagram/meta/core/rule_trace.py)

```python
import os

def _mode() -> str:
    # 每次读环境变量：模块级缓存会让 monkeypatch 失效，trace 调用频率低，开销可忽略
    mode = (os.getenv('RULE_TRACE_MODE') or 'full').strip().lower()
    return mode if mode in ('full', 'block_only', 'off') else 'full'

def trace_rule(data_source, *, decision='skip', **kwargs):
    mode = _mode()
    if mode == 'off' or (mode == 'block_only' and decision != 'block'):
        return
    ...  # 现有实现
```

`service_manager.py doctor` 增加只读统计（`SELECT COUNT(*)`、近 7 天 `GROUP BY date(created_at)`），超 50 万行或单日 5 万行给 warn；不做自动清理。

### 7.9 M3-1 dims 接线

```python
def _dims_for_work_order(self, work_order, item_group_id=None):
    org_id = work_order.get('org_id')
    if not org_id:
        try:  # 与备件预留同一套组织口径（库存服务已有公开入口）
            org_id = InventoryReservationService(self.ds).resolve_work_order_org(work_order)
        except Exception:  # noqa: BLE001
            org_id = None
    dims = {'org_id': org_id} if org_id else {}
    if item_group_id:
        dims['item_group_id'] = item_group_id
    return dims
```

读参数时用现成的 `self._rule_parameter_with_dims(code, default, dims)`（`:1530`），不要改 `_rule_parameter` 的签名。

替换点（都只改「读参数」那一行，`dims` 传入 `_rule_parameter(..., dims=...)`）：

| 方法 | 行 | 参数 |
|---|---|---|
| `_assert_release_ready` | `:1549` | `PARAM_RELEASE_MIN_OPERATIONS` |
| `_assert_failure_code` | `:1670` | `PARAM_FAILURE_CODE_ENFORCED` |
| `_assert_release_permits` | `:2008` | `PARAM_PERMIT_BYPASS_ALLOWED` |
| `_assert_budget` | `:1088-1101` | `PARAM_BUDGET_CONTROL_MODE` / `PARAM_BUDGET_OVERRUN_TOLERANCE`（签名改收 `dims`，由调用方传 work_order 的 dims） |

`_assert_budget` 的调用方要能拿到 work_order：`record_component_issue` 的 head 查询（`:821`）补选 `org_id`，若其他调用方只有 id，允许传 `dims=None` 保持现状。

### 7.10 M3-2 领料 CAS

文件：[work_order_service.py](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L888-L937)

```python
old_issued = _num(component.get('qty_issued'))
old_returned = _num(component.get('qty_returned'))
# ... 现有校验（已退 / 超领 / 成本锁定）不变 ...
cursor = self.ds.execute(
    'UPDATE work_order_components SET qty_issued = ?, qty_returned = ? '
    'WHERE id = ? AND qty_issued = ? AND qty_returned = ?',
    [new_issued, new_returned, component_id, old_issued, old_returned])
if cursor.rowcount != 1:
    self._trace(trace_id, RULES[WO_ISSUE_CONFLICT]['rule_key'], 'block',
                object_id=work_order_id, violation_code=WO_ISSUE_CONFLICT,
                message='领料并发冲突，请重试')
    raise WorkOrderError(
        '领料并发冲突，请重试', rule=WO_ISSUE_CONFLICT,
        details={'component_id': component_id, 'trace_id': trace_id,
                 'expected_qty_issued': old_issued})
```

`new_returned` 若本次动作不变，直接传 `old_returned`；不要用「`qty_returned` 不参与更新」而省略条件列，否则条件不完整。

### 7.11 测试清单（按文件）

| 文件 | 新增/修改用例 | 断言 |
|---|---|---|
| `meta/tests/service/test_work_order_closure.py` | `test_list_blockers_closeable`、`test_list_blockers_five_kinds`、`test_list_blockers_cancel_mode`、`test_blockers_agree_with_close` | 5 类各 1 条命中；无阻断 `closeable=true`；cancel 模式只查物料；blockers 空 ⇔ close 成功 |
| `meta/tests/service/test_work_order_service.py` | `test_create_ignores_status`、`test_issue_conflict_on_stale_qty`、`test_dims_org_scoped_parameter`、`test_issue_rule_key_matches_rules` | 创建恒 New；CAS 第二次抛 `WO_ISSUE_CONFLICT`；组织维覆盖生效；trace.rule_key 等于 RULES |
| `meta/tests/service/test_work_order_production.py` | `test_hold_resume_resolve_commands` | 三个命令全流程通过，状态与副作用正确 |
| `meta/tests/service/test_lifecycle_schema_contracts.py` | `test_put_status_rejected_for_all_edges`、`test_create_status_rejected`、`test_same_status_put_allowed` | 5 个目标状态全拒；同值放行；错误 details 带 `allowed_endpoint` |
| `meta/tests/service/test_work_order_permit.py` | `test_record_permit_block_trace`、`test_revoke_permit_block_trace` | 3 条许可码各产生 1 行 block trace |
| `meta/tests/core/test_rule_trace.py` | `test_every_business_code_registered`、`test_rule_keys_well_formed`、`test_trace_mode_off` | 7.7 / 7.8 断言 |
| `src/components/bo/__tests__/StateTransitionButtons.start.spec.js` | 改写为 `accept_work_order`；新增 hold/resume/resolve 三例 | 命中 `apiV1.post`，URL 与 body 正确 |

执行命令（唯一入口，禁 pytest）：

```
python d:\filework\test.py --file meta/tests/service/test_work_order_closure.py
python d:\filework\test.py --file meta/tests/service/test_work_order_service.py
python d:\filework\test.py --file meta/tests/service/test_work_order_production.py
python d:\filework\test.py --file meta/tests/service/test_lifecycle_schema_contracts.py
python d:\filework\test.py --file meta/tests/service/test_work_order_permit.py
python d:\filework\test.py --file meta/tests/core/test_rule_trace.py
```

前端：`npx vitest run src/components/bo/__tests__/StateTransitionButtons.start.spec.js`。

本方案不改 YAML / 表结构 → **不需要** `sync_schema --generate`。门禁改为（§8.4）：先在 `excel-to-diagram` 下 `python -m meta.tools.sync_schema --check` 记录当前基线（现为 45 处），实施后重跑，**只允许不新增漂移**；绝对零漂移在当前工作树不可达。

### 7.12 批次与上线门禁

| 批次 | 内容 | 合并条件 |
|---|---|---|
| A（后端 M1） | 7.1 + 7.2 + 7.3 后端 + 7.4 | **前置**：目标环境补齐 `work_orders` 7 列 + `service_events` CHECK（§8.4）；6 个后端测试文件全绿 |
| B（前端 M1） | 7.3 前端映射 + 用例修正 | vitest 绿；**必须与 A 同版本发布** |
| C（M2） | 7.5 + 7.6 + 7.7 + 7.8 | 回归 A 的全部用例 + `test_rule_trace.py` |
| D（M3） | 7.9 + 7.10 | 回归 A/C 用例 + 并发冲突用例 |

禁止：只合 A 不合 B（hold/resume/resolve 按钮会 400）；先合 7.1 再合 7.3 后端路由中间态（resolve 按钮直接失效）。

### 7.13 明确不做（本期）

- 不加 `version` 列、不改任何 YAML、不新增表（M3-3 的设计另立迁移）。
- 不补 `record_permit` / `expand_components` 的 HTTP 路由（只补 trace）。
- 不扩状态机（无 `WMATL/WSCH/WPCOND` 等价态、无重开、无关闭结果分类）。
- 不重构 `close_work_order` / `cancel_work_order` 的校验链。
- 不给前端补全量 `WO_*` 错误码文案（先靠后端 `message` + `allowed_endpoint`，文案表另立）。

## 8. 单一事实（SSOT）审视

### 8.0 结论

1. 规则码 / 参数码 / 状态常量 / 状态机边 / 组织口径 **都已有单源**，本方案不得新开第二份（§8.1）。
2. 但 §7 原稿会**新引入 3 处重复定义**（命令入口、`'New'` 字面量、阻断判定），必须在实施前收敛（§8.2）。
3. 代码里已存在 **4 处「声明了但不是真源」** 的现状（前端死分支、`transitionInfo` 无对齐测试、`org_scope` 声明失效、只写不用的 rule_key 前缀），属存量缺口（§8.3）。
4. 运行时 DB 对 YAML 名义 SSOT **存在 45 处未迁移漂移**；`work_orders.is_permit_required` 缺失会让许可规则静默降级——这是实施前置条件，不是本方案的代码改动（§8.4）。

一句话：**YAML 是声明真源，`RULES` 是规则码真源，`work_order_commands`（待建）是入口真源；三者之间必须靠测试锁死，不能靠人记。**

### 8.1 A 类：已成立的单一来源（保持，勿改）

| 事实 | 唯一真源 | 现状证据 |
|---|---|---|
| 违规码 / `rule_key` / `severity` / `message` | `meta/core/asset_rule_codes.py::RULES` | 29 个业务码全部有登记项；`CASE_*` 响应码按文件注释不入 RULES |
| 控制参数码 | `meta/core/asset_rule_params.py` | `work_order_service` 里 `CONTROL_PARAM_* = PARAM_*` 是**别名**，不是第二定义 |
| 工单 6 个状态值 | `work_order_service.STATUS_*`（:173-179） | `work_order_closure_service` 从 service 导入复用；同属 services 层，可接受 |
| 状态机 6 条边 | `meta/schemas/work_order.yaml` `rules:`（:1106-1194） | 运行时经 `state_action.apply_state` 执行 |
| 组织口径 | `InventoryReservationService.resolve_work_order_org()` | `work_orders` 无 `org_id` 列（见 §7.9 修正） |
| 四维参数读取 | `_rule_parameter_with_dims(code, default, dims)` | 已有入口，禁止改 `_rule_parameter` 签名绕开 |
| 留痕写库 | `meta.core.rule_trace.trace_rule` | `trace_id=None` 即 skip；fail-open |

### 8.2 B 类：本方案会引入的重复（实施前必须先收敛）

**B1 — 命令入口会有三份定义（最严重）**

§7.1 的 `_ENTRYPOINT`（action → 允许的 endpoint）、§7.3 的前端 `WO_ENDPOINTS`（id → url）、YAML 的 `action_ref`（边 → 动作名），三者描述的是同一件事。任何一处漏改都会出现「按钮 400 / 拦截器放行 / YAML 仍声明可迁移」的漂移。

收敛方案：新增 `meta/core/work_order_commands.py`（**纯数据，无业务 import**，避免 core→services 反向依赖）：

```python
# -*- coding: utf-8 -*-
"""工单命令单一注册表：api / 拦截器 / bo_api.transitionInfo 共用。"""
WORK_ORDER_COMMANDS = {
    'accept_work_order': dict(action='accept', endpoint='/start',
                              from_states=('New',), to_state='In Progress'),
    'hold_work_order':   dict(action='hold',   endpoint='/hold',
                              from_states=('In Progress',), to_state='Waiting'),
    'resume_work_order': dict(action='resume', endpoint='/resume',
                              from_states=('Waiting',), to_state='In Progress'),
    'resolve_work_order': dict(action='resolve', endpoint='/resolve',
                               from_states=('New', 'In Progress', 'Waiting'),
                               to_state='Resolved'),
    'close_work_order':  dict(action='close',  endpoint='/close',
                              from_states=('Resolved',), to_state='Closed'),
    'cancel_work_order': dict(action='cancel', endpoint='/cancel',
                              from_states=('New', 'In Progress', 'Waiting'),
                              to_state='Cancelled'),
}
```

- 拦截器：`allowed = {c['endpoint'] for c in WORK_ORDER_COMMANDS.values()}` + 状态校验都用这张表，删掉手写 `_ENTRYPOINT`。
- `bo_api.transitionInfo`：每条边追加 `commandEndpoint` 字段（如 `/api/v2/bo/work_orders/{id}/start`）。
- 前端：删掉 `WO_ENDPOINTS` 常量，直接 `apiV1.post(transition.commandEndpoint)`。

**B2 — `'New'` 字面量会散落两处**

`work_order_service.STATUS_NEW` 与 §7.1 拦截器里的 `'New'` 是同一事实。interceptor 若 `from meta.services.work_order_service import STATUS_NEW` 会造成 core→services 反向依赖。

收敛方案：新建 `meta/core/work_order_status.py`（纯常量 6 个值 + `TERMINAL_STATUSES`），`work_order_service` 改为从它导入并保留现有名字（`STATUS_NEW = WORK_ORDER_STATUS_NEW` 或直接 re-export）。**注意**：`work_order_closure_service` 现有 import 不需改。

**B3 — 阻断判定两套实现**

§7.4 的 `list_blockers` 与 `close_work_order` / `cancel_work_order` 内部的 `_assert_*` 判定同一组条件。这是**受控重复**，本期接受，但必须：
- 在 `list_blockers` docstring 注明「与 `_assert_*` 同源，改动需同步」；
- 加一条等价测试：`list_blockers(id)['blockers']` 为空 ⇔ `close_work_order(id)` 不抛（对 5 类条件各造一条）；
- 下期再让 `_assert_*` 退化为 `list_blockers` 的包装并删除。

**B4 — `bo_yaml:` 前缀会让两套 rule_key 来源长期并存**

§7.5 把 trace 的 rule_key 统一到 `RULES[code]['rule_key']`，但 §7.7 的 `_ALLOWED_PREFIXES` 仍允许 `bo_yaml:`，等于允许回退。改为：`bo_yaml:` 只允许出现在**存量豁免清单**（显式列出 `文件:行` 或 code），清单只减不增；新代码用 `bo_yaml:` 直接判失败。

**B5 — 取消原因两条独立声明**

`work_order.yaml:1193-1194` 的 `input_fields.reason.required: true` 与 service 的 `WO_CANCEL_REASON_REQUIRED` 是两条声明，靠注释关联（:1192）。加一条声明测试：读 YAML `cancel_work_order.ui_hints.input_fields`，断言 required 字段名集合与 service 校验的必填参数一致。

### 8.3 C 类：既有单源缺口（存量，非本方案引入）

| 编号 | 缺口 | 证据 | 处置 |
|---|---|---|---|
| C1 | 前端按 `start_work_order` 判断，真实边 id 是 `accept_work_order` | `StateTransitionButtons.vue:165`；`__tests__/StateTransitionButtons.start.spec.js:34,45` 还用了虚构的 `toState: 'Accepted'`（YAML 是 `In Progress`） | 本期必须改（属 §7.3 前端批次），否则专用 POST 永远不触发 |
| C2 | `transitionInfo` 与命令注册表 / 路由的漂移 | 早期 `bo_api.py:3022-3037` 手工维护 6 条；现由 `WORK_ORDER_COMMANDS` + YAML `rules` 派生 | 已由 `test_work_order_command_registry_matches_yaml` 覆盖 YAML↔注册表；本次补 `test_work_order_command_endpoints_exist_in_routes` 覆盖注册表↔蓝图路由（T11） |
| C3 | `work_order.yaml` 的 `org_scope.field: org_id` 无对应列 | YAML:110-114；`generated_schema.sql` 的 `work_orders` 无该列 | 本期用 resolver（§7.9）；YAML 修正放下期，避免本期动 schema |
| C4 | 3 个 service 方法无 HTTP 路由 | `record_permit` / `revoke_permit` / `record_component_issue` / `expand_components` | 规则码可被测试触发但生产不可达；本期只补 trace，不补路由 |

### 8.4 D 类：迁移漂移（YAML 是名义 SSOT，运行时未强制）

实测（`cwd=excel-to-diagram`，`python -m meta.tools.sync_schema --check`）：**exit 1，45 处漂移**（表缺失 10 / 列缺失 29 / CHECK 6），其中 21 处已豁免。

与本方案直接相关的 3 项：

| 漂移 | 影响 |
|---|---|
| `work_orders` 缺 7 列：`budget_amount` / `budget_currency` / `budget_override_task_id` / `failure_code` / `finalized_by` / `is_permit_required` / `release_override_reason` | `is_permit_required` 缺失 ⇒ 许可要求静默降级为「不需要」；预算守护写列会失败 |
| `service_events.event_type` CHECK 缺 `wo.material_shortage` / `permit_bypassed` / `wo.budget_warn` | 备件短缺 / 许可绕过 / 预算告警三类事件写不进去（YAML 与 `generated_schema.sql:5429` 都已声明） |
| `demand_allocations.target_bo` / `resource_groups.group_kind` / `supplier_negotiations.negotiation_type` / `vendor_invoices.match_mode` / `work_definitions.definition_kind` | 与本方案无关，但说明「YAML 声明 → DB」链路上有多处已断 |

结论：**「零漂移」不是当前事实**，§7.11 的验收口径必须改为「不新增漂移 + 目标环境先补齐 `work_orders` 7 列与 `service_events` CHECK」。迁移属环境前置条件，不写进本方案代码范围。

### 8.5 对 §7 的修订清单（实施时按此执行）

| 编号 | 位置 | 修订 |
|---|---|---|
| S1 | §7.1 | 删手写 `_ENTRYPOINT`，改为从 `meta/core/work_order_commands.py` 派生（action→endpoint 与 from_states 都取自该表） |
| S2 | §7.1 | `'New'` 改为从 `meta/core/work_order_status.py` 导入的 `STATUS_NEW` |
| S3 | §7.3 | 删除前端 `WO_ENDPOINTS`；改为消费 `transition.commandEndpoint` |
| S4 | §7.3 | 后端 `transitionInfo` 每条边追加 `commandEndpoint`（唯一拼接点） |
| S5 | §7.3 / C1 | 前端判断改用 `transition.id === 'accept_work_order'`；同步修正 `StateTransitionButtons.start.spec.js` 的 id 与 `toState: 'In Progress'` |
| S6 | §7.4 | docstring 标注「与 `_assert_*` 受控重复」，补 5 类条件各一条等价测试 |
| S7 | §7.7 | `bo_yaml:` 改为存量豁免清单（只减不增），新代码命中即失败 |
| S8 | §7.11 | 「确认零漂移」改为「对比基线不新增漂移」；并新增 C2 对齐测试与 B5 声明测试 |
| S9 | §7.12 | 批次 A 增加前置条件：目标环境补齐 `work_orders` 7 列 + `service_events` CHECK，否则 A 的验收不成立 |

### 8.6 修订后的真源边界

```
声明真源   meta/schemas/work_order.yaml  ──┐
                                          ├─ 测试锁死（C2 对齐测试）
入口真源   meta/core/work_order_commands.py ┤
                                          ├─ 测试锁死（S1/S3，无手写映射）
规则真源   meta/core/asset_rule_codes.py   ┤
                                          ├─ 测试锁死（§7.7 一致性）
状态真源   meta/core/work_order_status.py  ┘（待建，6 个值）
```

唯一允许存在的「派生」：`transitionInfo.commandEndpoint`（由注册表拼出）、`RULES[code]['rule_key']`（由规则码查出）、`resolve_work_order_org()`（由工单查组织）。派生值不得再被手工复制到第二处。

## 9. 库位守卫（W7/W8）下期待办

> 记录于 2026-11-29。本轮已完成并提交（`36df1693`）：DG 独立规则码 `LOC_DG_SEGREGATION_VIOLATION`、档位词表 `MODE_VALUES` 上移、`stock_status` 接入库位混装、`_location_context` 单一读取点、温区 trace 补区间、容量文案补体积。
> 以下 4 项均为**判定语义或数据模型变更**，不属本轮 SOT 收敛范围。

| 编号 | 待办 | 前置条件 | 触发条件 | 验收口径 |
|---|---|---|---|---|
| L1 | 货主隔离（`prevent_multiple_owners` 真正生效） | `inventory_balances` 有货主列；`LOCATION_MIXING_DIMENSIONS` 扩 `owner_id`；`LOCATION_MIXING_FLAGS` 加 `('owner_id','allow_mixed_owner')` | 出现多货主同库位业务诉求 | 多货主合位被 block；单货主零误拦；trace 冲突维度含 `owner_id` |
| L2 | 温区由「ID 相等」升级为「区间交叉」 | `storage_conditions` 区间完整（`temp_min/temp_max` 非空） | 出现同区间不同 ID 被误拦，或区间重叠仍要拦截的诉求 | 区间重叠放行、不重叠拦截；ID 不等但区间相交不再误拦；旧 ID 相等用例显式标注为兼容分支 |
| L3 | DG 交叉矩阵（替代单维度隔离组） | 新增 DG 相容矩阵（表或 YAML 声明）+ `meta/core/` 独立 Evaluator；**不扩** `MIXING_DIMENSIONS` | 危险品品类 >2 且需要 A-B 可同放、A-C 不可 | 矩阵查表命中即判定；未登记组合按保守策略（默认冲突）；矩阵是唯一真源，服务不写死组合 |
| L4 | 计划层（时间分段 / 候选优化） | 判定内核与候选选择层已稳定（当前已完成） | 出现「同日多批次上架排程」等优化诉求 | 计划层只消费 `allow/deny` 与优先级链结果，不反向改判定；求解器可替换 |

边界不变：L1–L3 均不得引入 DSL / 规则引擎；L4 不在判定内核内实现。

## 10. 领域层通用能力候选（2026-11-29 只读调研）

> 证据来自 `meta/services` 全量 grep 与 `meta/core` 结构核对；序号即建议实施顺序。只列有 ≥2 处重复或明显散落的项。

| # | 候选通用能力 | 现状证据 | 建议落点 | 优先级 |
|---|---|---|---|---|
| U1 | 事务外 block trace 补写 | 4 处：`work_execution_service:_trace_blocked_rule`、`production_reporting_service:_trace_after_rollback`、`transport_appointment_service:_trace_error`、`transport_execution_service:_trace_error`（后两者近乎逐字相同） | 扩展 `meta/core/rule_trace.py`：`trace_blocked(ds, error, trace_id, *, object_type, object_id=None)`；`object_id` 与要剥离的 details 键显式传参 | **P0** |
| U2 | 规则档位读取/归一 | 4 处 3 写法：`work_execution_service._rule_mode`（全局→org 二次解析）、`transport_appointment_service._mode_for`、`production_reporting_service`（非法→off 无 warn）、`work_order_service`（直接字面量比较，仅两档） | 新 `meta/core/rule_mode.py`：`read_mode(ds, code, *, dims=None, allowed=MODE_VALUES, fallback='off')`；`allowed` 参数化以兼容两档场景 | **P0** |
| U3 | client_token 幂等重放 | 3 处：`work_execution_service._event_posted`、`production_reporting_service._event_posted`、`asset_task_service`（`_write_event` 另 2 份）；已有 `meta/core/idempotency.py` / `task_idempotency.py` 未被复用 | 扩展 `task_idempotency`：`has_posted` / `write_once`，表名与列名参数化 | P1 |
| U4 | 事件广播旁路模板 | 7 处 `ChangeNotificationService.publish_event + try/except log` 样板（work_execution / work_order / fulfillment_order / engineering_change / change_event_dispatcher / manage_service / notification_task_bridge） | 新 `meta/core/change_publish.py`：`safe_publish(ds, request, *, logger)`，只收拢 fail-open 样板 | P1 |
| U5 | 库位占用快照 | 仅 1 处实现（`work_execution_service._location_occupancy`），但月台容量 `PARAM_TM_DOCK_CAPACITY_MODE` 已入参未实现 | 抽 `meta/core/location_occupancy.py`：`snapshot(ds, location_id)`；**待第二个消费方出现再做** | P2 |
| U6 | 状态白名单断言 | 106 处 `status not in ...`（40 文件）；`state_machine_guard` 只校验 YAML 迁移边，不覆盖命令级白名单 | `meta/core/status_guard.py`：`require_status(record, allowed, code)`；**只对新代码生效**，不批量改造存量 | P2 |

> 2026-11-29 更新：U1 / U2 已实施并提交 `0e0bad24`（`rule_trace.trace_blocked` + `rule_mode.read_mode/normalize_mode`，附 8 条契约测试）；U3–U6 保持待办。

明确**不要**抽象：`EXCEPTION_MATRIX`（单源且 API 已派生）、`_next_exception_case_no`（与编号服务收敛即可）。

## 11. 领域层通用能力实现级细化（2026-11-29）

> 范围：BO 平台之上的业务/财务域（销售、采购、交付、WMS、TMS、开票、结算）。
> 总原则：**能力已在 core 的不重建**；本节只做「接线、纯函数收敛、声明补齐」。每批 1 commit / 1 PR，可独立回滚。

### 11.0 不变量（所有批次适用）

1. 金额 / 数量：改动前后逐位一致；任何小数位变化必须先有业务口径确认，不允许「顺手统一」。
2. 单据号：已签发单号格式逐字符不变；新入口只影响新建记录。
3. 写模型：仍只用 `ds.insert / ds.update`，状态只经投影（AGENTS.md §7）。
4. 不引入 DSL / 规则引擎；不产生第二真源。
5. 回滚：每批保持「旧实现一版本内可回退」（先并存标注 deprecated，下一批删除）。

### 11.1 N1 单据取号收敛（P0）

**现状：同色三套机制并存**

| 机制 | 落点 | 已接入 |
|---|---|---|
| `DocumentNumberService.allocate_for` → `NumberSequenceEngine.allocate`（原子 + 立即提交） | `meta/services/document_number_service.py` / `meta/core/number_sequence_engine.py` | customer_invoice、consignment_settlement、consignment_consumption、customer_consignment_consumption 等 6 处 |
| `inventory_document_sequence` | `meta/services/inventory_document_sequence.py` | 库存单据 |
| 手写 `_next_*`（`LIKE 前缀 + 倒序 + 先查后插`） | 13 处：work_order / shipment / quality_inspection / demand_entry / engineering_change / fulfillment_order / subcontract / billing_plan / … | 其余 |

**声明真源（唯一解析入口）**

`resolve_document_numbering(object_type)` 是唯一解析入口；任何消费方不得直接读 YAML 的 `numbering`。

同一对象的声明目前允许出现在两个位置，**优先级固定、且禁止同时定义重叠键**：

| 位置 | 读取方 | 裁定 |
|---|---|---|
| `document.numbering`（仅当 `document.number_field` 非空） | `resolve_document_numbering` 的 profile 分支（`config.update(profile.numbering)` 覆盖其余键） | **新对象唯一写法**：与 `number_field` / `business_date_field` 同块 |
| 顶层 `numbering:` | `_read_numbering()` / `get_numbering_map()`（18 个存量 schema） | **legacy 只读**：随 B2/B3 迁移并入 `document.numbering`，迁完删顶层键 |

```yaml
# 新写法（唯一）
document:
  number_field: consumption_no
  business_date_field: consumption_date
  numbering:
    scope_bo: customer_consignment_consumption
    fallback_sequence_code: CCC

# legacy（只读，迁移期保留；与新写法不得重叠 pattern/no_field/code）
numbering:
  enabled: true
  code: CCC
  pattern: 'CCC-{DATE:yyyymm}-{SEQ:6}'
  no_field: consumption_no
  date_field: consumption_date
```

- 冲突禁止：同一对象两处同时声明 `pattern / no_field / date_field / code` 等重叠键 → `lint_metamodel.py --numbering` 报错。存量双写 4 例（`consignment_consumption` / `consignment_settlement` / `customer_consignment_consumption` / `transfer_shipment`，重叠键均为 `scope_bo` + `fallback_sequence_code`）登记在 `NUMBERING_OVERLAP_BASELINE`（只减不增，新增重叠键仍报错）；迁移时**以 `document.numbering` 为准并删除顶层重叠键**，不做两份合并。
- `get_numbering_map()` 降级为「索引辅助」，不构成第二真源：`bo_api` 列表接口已 union `registry.all()` 全量再按对象调用 `resolve_document_numbering()`，对象迁到 `document.numbering` 后列表仍完整；不再新增 `get_numbering_map()` 调用方。

**状态表与配置表各司其职**

| 表 | 角色 | 写入方 |
|---|---|---|
| `number_sequences` | **仅配置**（code / pattern / scope_fields / start_value / on_exhaust） | 后台维护 / seed |
| `_sequences` | **唯一流水状态**（`sequence_name` 主键 + `current_value`） | `NumberSequenceEngine`、`inventory_document_sequence` |

`inventory_document_sequence.next_document_no` 复用同一张 `_sequences`，但**键派生缺租户前缀**：引擎对 `tenant_id != 1` 生成 `t{n}:{code}:...`，它固定 `{code}:default:{period}`。两者写同一行会**跨租户串号**，属 bug 级缺口（§13 C1）。其自写的 `_DATE_TOKEN_RE / _SEQ_TOKEN_RE / _DATE_FMT` 与引擎重复，改为调用引擎的渲染与键派生函数，不保留第二套正则。

落地方式（2026-11-29 已实施）：引擎新增 `allocate_in_transaction()`（内部 `_next_value_in_tx → _next_value` 拆出公共自增），库存适配器直接委托它；C1 已修复，见 §13.6 T1/T2。

**迁移规则**

1. 先补 YAML `numbering`，`pattern` 与现有格式逐字符对齐；测试断言「同日期同前缀下，新号 == 旧算法结果」。
2. 调用点改 `allocate_for(object_type, payload, required=True)`。`required` 语义以实测为准并随本批修正 docstring：**未声明取号规则的对象一律抛 `DocumentNumberError`（`required` 不生效）**；`required` 只控制「已声明但缺日期 / 未绑定序列 / 序列不存在 / 分配失败」是否抛（`_fail`，`document_number_service.py:341-346`）；`required=False` 时这些情况返回 None，调用方保留旧兜底（仅迁移期）。
3. 顺序（低风险 → 核心）：quality_inspection → demand_entry → shipment（ORG-DN 恒定前缀）→ work_order。
4. 旧 `_next_*` 保留一个版本，docstring 标 `[deprecated: N1]`，下一批删除。

**已定取舍**：`NumberSequenceEngine.allocate` 取号即提交，**允许号段空洞**（事务回滚不回退号）。若业务要求无空洞，另立议题（同事务取号 + 锁竞争评估），不进本批；法规/审计要求连续号的单据（如凭证）走 **gapless**（过账时赋号）分支，列为待定项（§12.3）。

**验收**：同 scope 并发 20 次取号 → 20 个唯一值；格式黄金用例；`number_sequences` 配置值正确；**跨租户隔离**：tenant 1 与 tenant 2 同 `code` 取号互不递增（C1 回归）。

### 11.2 N2 值转换补全（P0，纯机械）

- 缺口：`_to_decimal` 8 份（allocation_service:88、shipment_service:131、customer_invoice/common:56、billing_plan_service:97、sourcing_service:185、item_structure_guard:114、payment_term_guard:48、sales_order_guard:321），同名不同语义；`_blank / _is_blank` 实测 **40+ 份**（`meta/services` 下，2026-11-29 grep）。
- 已成立单源：`meta/core/coercion.is_blank` **已存在** → `_blank` 只做迁用，不新增同名函数；`coercion.as_float` 已存在但无 `as_decimal`，故 `to_decimal` 是补缺口而非重复。
- 设计：`meta/core/coercion.py` 增一个签名承载三种现存语义：
  `to_decimal(value, *, default=Decimal('0'), error_factory=None, field_name=None)`

  | 现状用法 | 参数组合 |
  |---|---|
  | 静默 0（`sales_order_amount_service._dec`） | `to_decimal(v)` |
  | 非法返回 None（`billing_plan_service._to_decimal`） | `to_decimal(v, default=None)` |
  | 抛域异常 + 字段名（`customer_invoice.common._to_decimal`） | `to_decimal(v, error_factory=CustomerInvoiceError, field_name='qty')` |

  `error_factory(message) -> Exception` 由调用方提供，core 不 import services（保住分层）。
- 迁移：先 shipment / billing_plan / customer_invoice.common 三处，覆盖上表三种用法；其余随所属模块下次改动顺带。
- 验收：非法值抛出的异常类型 / 文案 / `field_name` / `rule` 与现状逐字一致；`is_blank` 迁移前后判定集合等价（None / '' / 全空格）。

### 11.3 N3 金额内核定位与精度口径（P0，涉及钱）

**现状纠正（相对 §10 初稿）**：`compute_line_amounts` 已是 SO / PO / VI / 合同守卫共用的唯一算术纯函数（`sales_order_amount_service.py:102-123`），**不重写内核**。

剩余三个真实缺口：

| 缺口 | 证据 | 处理 |
|---|---|---|
| 客户发票 4 位小数自成一套 | `customer_invoice/common.py:66` `_round(..., places=4)` | 先产出「字段 × 精度」表，确认 4 位属于单价/数量还是金额；确认前**只加注释、不改值** |
| VI 容差两口径 | 常量 `0.01` vs 参数 `vi_tax_tolerance_abs` | 参数为唯一真源，常量降为参数缺省值；trace 记录实际生效值 |
| 精度常量 4 处重复 | `DEFAULT_DECIMALS = 2` 在 `amount_trace_service.py:36`、`customer_invoice/constants.py:129`、`sales_order_guard_service.py:257`（`_DEFAULT_DECIMALS`）、`sales_order_amount_service.py:39`；而 `meta/core/rounding.py:35` 已有 `DEFAULT_AMOUNT_DECIMALS = 2` | 唯一真源 = `rounding.DEFAULT_AMOUNT_DECIMALS`；4 处改为 import 并保留本地别名（调用点零改动），**不再新造 `amount_kernel.DEFAULT_DECIMALS`** |
| `_round` 各自 quantize | `sales_order_amount_service.py:63`、`billing_plan_service.py:106`（百分比 2 位）、`customer_invoice/common.py:66`（4 位） | 委托 `rounding.round_amount / round_by_mode`，各自只显式传 `decimals`；算法与输出不变 |
| 内核挂名在销售订单域 | `VendorInvoiceAmountService(SalesOrderAmountService)` | 纯函数迁 `meta/core/amount_kernel.py`（**只搬函数、不改算术；精度/舍入一律 import `meta/core/rounding.py`**），`sales_order_amount_service` 仅 re-export（调用点零改动） |

**验收**：金额 golden（不含税 / 含税倒算 / 负数 / 税舍入 none·ceil·floor / 直录税额）× SO 与 VI 同输入同输出；一位小数变化即失败。

**边界（§12.3）**：舍入属「计算」、容差属「拦截」，两者参数不共用；容差以 `vi_tax_tolerance_abs` 为唯一真源，trace 记录实际生效值。

**实现层门禁（P1，已落地 2026-11-29）**：`test_service_style_guard.py::test_no_new_amount_precision_constant`
递归扫描 `meta/core` + `meta/services`，禁止用数字字面量定义
`DEFAULT_DECIMALS` / `_DEFAULT_DECIMALS` / `DEFAULT_AMOUNT_DECIMALS` / `MAX_AMOUNT_DECIMALS`：
白名单仅 `meta/core/rounding.py`，存量 4 文件（`amount_trace_service` / `customer_invoice/constants` /
`sales_order_guard_service` / `sales_order_amount_service`）登记为基线（只减不增）。
`quantize` 暂不入守卫（实测 28 处、`allocation_service` 自身占 10 处且必须保留），
留待 §11.3 表格里 `_round` 迁移完成后按「金额类文件清单」再收敛。

### 11.4 N4 分期/排程（P1）

- 现状 5 处：billing_plan（均分 / 按日比例 / add_months + lead_days）、payment_term_schedule（月末 / cutoff / 固定日 / offset）、customer_invoice.schedule_mixin（按比例分摊吸尾差）、VI schedule、PO guard 排程行。
- **宿主不合并**：开票计划与收付款计划是两类对象（§12.1），本节只抽金额分配值计算。
- 设计边界：**只抽金额分配，不抽日历规则**。
  函数签名 `split_amount(total, ratios, *, decimals=2, rounding='none') -> list[Decimal]`
  —— 按比例分配，Σ 恒等于 total；尾差按 `plan` 的最大余数法落到余数最大的行（不固定压末行，
  与「末行吸尾差」Σ 相同但分布更均匀）。
  **禁止第三套分摊算法**：`meta/services/allocation_service.py` 已有 `plan(total, weights, scale=2)`（:108）与 `plan_floor(total, weights, floor=None)`（:181，最大余数/floor 分摊）。`split_amount` 只是 `plan` 的薄封装；不得再写一份 `ROUND_HALF_UP` 循环。
  日历推进（夹月末、lead_days）差异过大，保留各域实现；出现第 3 个相同日历规则再抽。
- 迁移：billing_plan 与 customer_invoice.schedule_mixin 先行（尾差算法最接近）；payment_term 的日历部分不动。
- 验收：Σ 分配 == total（含负数、零、0.01 尾差）；与现有用例逐行一致。
- **实现层门禁（P1，已落地 2026-11-29）**：`test_split_amount_only_in_allocation_service`
  禁止在 `meta/services/allocation_service.py` 之外定义 `split_amount`（当前存量 0 处，基线为空）。
- **实现位置修正（2026-11-29）**：`split_amount` 落在 `meta/services/allocation_service.py`（`plan` 之后），
  不放 `meta/core/schedule_plan.py` —— 层级上 core 不得 import services；把 `plan/plan_floor`
  上移 core 属独立重构，本期不做。若后续上移，需同步更新 `_SPLIT_AMOUNT_ALLOW`，而不是放宽守卫。

### 11.5 N5 守卫骨架（P1）

- 现状：12 个 guard / interceptor 同构（`_guard_header / _guard_line / _tighten_transition_params / _sync_params / _require_draft_parent`），错误类 9 份；仅 4 个引用 `guard_support`；`rule_trace` 零接入。
- 只做两件：
  1. `meta/core/guard_error.py`：`GuardError(code, message, *, field_name='', rule='')` + 到 `ValidationFailedError(details=[...])` 的唯一转换。
  2. `meta/core/interceptors/document_guard_interceptor.py`：抽公共编排；三个 interceptor 改为「声明 + 调用基类」。
- **两轨边界（唯一裁定）**：
  | 轨道 | 适用 | 真源 |
  |---|---|---|
  | YAML 声明式（`guards:` → `guard_registry`） | 条件可用「字段 / 关联 / 状态」直接表达（如 `consumption_site_consistency`、`record_state_is_draft`） | YAML `guards:` |
  | 命令式 guard / interceptor | 需跨表计算、金额累加或外部上下文 | 对应 service 方法 |

  重叠判定：同一校验两条轨道都能表达时**以 YAML 为准**，命令式实现删除或退化为 `guard_registry` 调用；新增命令式守卫必须在 docstring 写明「为何不能声明化」。本期不改 `guard_registry` 语义，但要把现有重叠项列成清单（§13 C2，B6 前置）。
- **不强制**接入 `rule_trace / parameter_reader`；作为可选扩展点记录在 §10 U1 / U2 之后。
- 验收：3 个 interceptor 的错误 code / message / details 顺序快照级等价；guard 单测全绿。

### 11.6 N6 冲销 / 核销声明补齐（P1，不新建能力）

> 两者是不同能力，互不替代：冲销 = 反向单据 + 原因留痕；核销 = 数量 / 金额占用回写（§12.3）。

**11.6a 冲销（5 域自写 → 声明）**

- 域：consignment_settlement / consignment_consumption / internal_iso_return / asset_lifecycle / inventory_count。
- 动作：YAML 补 `doc_effect.reversal` → 调 `reversal_orchestrator.execute`；先做 inventory_count 验证声明链路。
- **真源裁定**：`execute` 只读 schema `doc_effect.reversal`（`meta/core/reversal_profiles.py` 模块文档已声明「execute 不读本表」，`lint_metamodel.py:41-42` 禁按单据类型分支）。`REVERSAL_PROFILES` 是**另一条路径**（`reverse_document` / `reverse_document_edges` 消费 `mode / reason_required / edges`）的策略表，不是 execute 的第二真源。
- 边界：目标域若只走 `execute`，**不需要**加 profile 行；若同时走 `reverse_document`，profile 行必填。存量 profile（receipt / shipment / transfer_* / inventory_* / customer_invoice / vendor_invoice）标为**存量豁免清单，只减不增**；新增单据一律先补 `doc_effect.reversal`，需要策略表时再补一行。
- 验收：冲销后原单标记 / 反向单关联 / 原因可追溯；`doc_flow_reconcile.scan` 零新增差异。

**11.6b 核销数量回写（绕原语 → 走原语）**

- `shipment` 直 `UPDATE delivered_qty`、`customer_invoice.billing_mixin` 直写 `billed_qty` 又写边 → 改 `recompute_*` 原语 + `doc_flow_attach` 单路径。
- 验收：源单已核销量 == 汇总边口径；金额守恒。

### 11.7 N7 状态机真源（P2，顺手）

- `task_group_service.TRANSITIONS` 与 `task_group.yaml` 逐条相同 → 删常量，改走 `transition_engine`。
- `transport_appointment.yaml` 补 `transitions`（confirm / check_in / complete / cancel 四条边），删除服务内常量。
- `attribute_promotion_service` 为内部迁移机，**不动**。
- 验收：引擎加载的边集合 == 原常量集合。

### 11.8 批次与门禁

| 批次 | 内容 | 前置 | 门禁 |
|---|---|---|---|
| B1 | 11.2 + 11.7 | 无 | 单测全绿；E9 lint |
| B2 | 11.1 前 2 个域 + C1 租户前缀修复 | YAML 声明就位 | 并发取号 + 格式黄金 + 跨租户不串号 |
| B3 | 11.1 剩余 2 个域 | B2 通过 | 同上 |
| B4 | 11.3 | 精度口径确认 | 金额 golden |
| B5 | 11.4 | B4 通过 | Σ 一致性 |
| B6 | 11.5 + 11.6 | 无（可并行） | 快照等价 / 守恒 |

统一门禁：`python d:\filework\test.py --file <受影响文件>`；`python -m meta.tools.sync_schema --check --against snapshot` 不新增漂移。

### 11.9 明确不做

沿用 §10 末段，并补充：不抽日历规则引擎、不重写金额内核、不建期间账套 / 期间主数据、不合并 `receipt_allocations`、不做全量幂等框架、不再抽第三层维度解析（已收敛为 2 份实现 + 2 个委派）。

## 12. 头部产品对标（2026-11-29 二次调研）

> 对象：SAP S/4HANA、Oracle Fusion / NetSuite、Microsoft Dynamics 365 F&O、用友 BIP、金蝶苍穹。
> 用途：校验 §11 的能力边界，标出「我们做窄了 / 做宽了」的地方。

### 12.1 机制对照

| 能力 | 头部机制名与做法 | 对齐结论 |
|---|---|---|
| ① 取号 | SAP **Number Range Object**（Basis 组件，按对象 + 年度子区间，内部/外部编号）；Oracle **Document Sequence**（Automatic / **Gapless** / Manual）；MS **Number sequence**（Shared / Company / Legal entity / OU 四级 + 连续/非连续 + 预分配）；用友「分布式单据号」服务；金蝶编码规则（保存时生成 + 唯一校验） | 一致：取号是平台基础设施。**补一条**：连续/非连续必须显式选择，财务单据可能要求 gapless（过账时赋号） |
| ② 金额 | 三层分离：精度（币别 / 公司代码）／舍入规则（税码 `rounding rule`、条件类型 M/06）／容差（阈值 + Hold 或差额科目，如 Oracle Invoice Tolerances、MS penny difference） | 一致：已有精度与税码舍入。**修正**：容差不与舍入共用参数——容差是「拦截」，不是「计算」 |
| ③ 排程 | 开票计划（SAP **Billing Plan**、NetSuite **Billing Schedule**）与收付款计划（MS **Payment schedule**、Oracle installment/split payment）是**两类对象**，分属不同域 | **修正**：只抽「计划行值对象」，不合并两类宿主；各域自持计划对象 |
| ④ 校验 | SAP **Validation(GGB0) / Substitution(GGB1)** 挂 BOI 事件；金蝶校验规则挂提交按钮；用友「强制 / 警告 / 提示」三级 + 容差 | 一致：我们的 `block / warn / info` 三级与之同构；不引入 GGB0 级任意前置条件表达式 |
| ⑤ 冲销 | 原因码 + 方法（SAP reversal reason；MS **Storno**（负数）vs **Reverse**（借贷对调）；Oracle Change Sign / Switch Dr-Cr）+ 新单据 + 单据流边（SAP VBFA） | 一致：`reversal_orchestrator` 已是声明式。**补**：冲销 ≠ 核销/清账，保持两个能力 |
| ⑥ 状态 | SAP 系统状态（硬编码不可配）+ **用户状态 profile**（BS02）+ 门禁矩阵；Oracle/MS 主要靠审批流 + Holds / posting restrictions | 我们的 YAML `transitions` 等价于「系统状态」硬门禁；用户状态 profile 本期不做（P2） |

### 12.2 三条共同抽象原则

1. **取号出领域层**：领域只声明「用哪个号段、何时取号（保存/提交/过账）」，编号不承载业务语义（客户/地区等语义应落字段）。
2. **金额三层分离**：精度 / 舍入 / 容差独立配置；禁止一个全局 `round(x,2)`，禁止把容差写进金额字段。
3. **生命周期动作声明化**：冲销 = 原因码 + 方法 + 单据流边；校验 = 挂操作事件；状态 = 系统状态 + 门禁矩阵。业务域只提供映射 / 钩子，机制由平台执行。

### 12.3 对标后对 §11 的调整

| 项 | §11 原写法 | 调整 |
|---|---|---|
| ② 容差 | 与舍入同节，易被读成同一能力 | 拆开：舍入属计算（税码 / 币别）；容差属拦截（参数为唯一真源 + trace 记录生效值） |
| ③ 计划 | 只写「5 处排程」 | 明确两类宿主（开票计划 / 收付款计划）不合并；`split_amount` 只抽金额分配 |
| ⑤ 冲销 / 核销 | 同一小节 | 拆为 11.6a 冲销（声明 + 原因码）与 11.6b 核销数量回写（原语），互不替代 |
| ① 连续号 | 已定「允许空洞」 | 补充：若法规 / 审计要求连续号，走 **gapless**（过账时赋号）分支，列为待定项，不默认全量连续 |
| ⑥ 状态 | 仅 YAML 声明补齐 | 明确 YAML = 系统状态（不可配）；用户状态 profile 不在本期 |
| ④ 校验表达力 | 统一 `GuardError` + 骨架 | 维持 `block/warn/info` 三级；不引入任意条件表达式 |

### 12.4 未检索到可靠来源

- 用友 BIP 的金额精度 / 结算计划机制、金蝶苍穹的结算计划与状态 profile 命名机制，未获得可引用的官方抽象；上述结论不依赖这些条目。

### 12.5 来源

- [SAP SNRO（Number Range Object）](https://www.sapdatasheet.org/abap/tran/snro.html) — 取号属 Basis 组件
- [Oracle Document Sequences](https://docs.oracle.com/en/cloud/saas/financials/26b/fafcf/document-sequences.html) — Automatic / Gapless / Manual
- [Oracle 会计序列与 gapless](https://docs.oracle.com/en/cloud/saas/financials/25c/faiac/overview-of-accounting-and-reporting-sequences.html) — 过账/关账时赋号
- [MS Number sequence 概览](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/number-sequence-overview) — 四级 scope、连续/非连续、预分配
- [MS 销售税计算与舍入](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/sales-tax-calculation-rounding) — 税组 Rounding by / 税码 rounding rule
- [Oracle 发票容差](https://docs.oracle.com/cd/A60725_05/html/comnls/us/ap/toleranc.htm) — 金额/百分比/税额容差
- [MS penny difference](https://learn.microsoft.com/en-us/dynamics365/finance/cash-bank-management/configure-settlement) — 差额过差额科目
- [SAP Billing Plan 配置](https://www.sapdatasheet.org/abap/cus0/simg_olpr_tfplawbs1.html) — 计划类型 01/02
- [NetSuite Billing Schedules](https://docs.cloud.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N1250795.html) — 开票计划独立于收付款
- [SAP Validation / Substitution](https://www.sapdatasheet.org/abap/devc/gval.html) — 挂 BOI 事件
- [金蝶业务校验方式](https://developer.kingdee.com/article/225551382106406144?productLineId=29) — 校验规则挂提交操作
- [SAP 冲销原因](https://www.sapdatasheet.org/abap/cus0/w_wlfa_0009.html) — 原因随冲销单传入凭证
- [SAP VBFA 单据流](https://thesdvault.com/sap-sd-tables) — 前驱/后继单据链
- [Oracle GL 日记账冲销](https://docs.oracle.com/en/cloud/saas/financials/23d/faugl/journal-reversals.html) — Change Sign / Switch Dr-Cr
- [MS Storno 与 Reverse](https://learn.microsoft.com/en-us/dynamics365/finance/localizations/emea-storno) — 两种冲销原语
- [SAP 状态管理](https://sapinsider.org/business-transaction-control-through-status-management/) — 系统状态 + 用户状态 profile

## 13. 单一事实（SSOT）复检 — 领域层通用能力（2026-11-29）

> 触发：§11 / §12 定稿后，从「同一事实只能有一个真源」复检。分类方法与 §8 一致：A 已成立 / B 本方案会新增的重复 / C 存量缺口 / D 声明优先级。**本节只裁决归属与边界，不新增能力。**

### 13.0 结论

1. §11 初稿会新增 **4 处第二真源**：`split_amount` 与 `allocation_service.plan/plan_floor` 并行、`amount_kernel.DEFAULT_DECIMALS` 与 `rounding.DEFAULT_AMOUNT_DECIMALS` 并行、`schedule_plan` 自写分摊、`GuardError` 与 `guard_registry` 边界未定 —— 已在 §11.2–11.5 就地改正。
2. 取号现状是 **2 个声明位置 + 1 张状态表 + 2 套 token 渲染**：裁定「`resolve_document_numbering()` 唯一入口、`document.numbering` 唯一新写法、顶层 `numbering` legacy、`_sequences` 唯一状态表」（§11.1）。
3. 金额精度 / 舍入的 core 真源**已经存在**（`meta/core/rounding.py`），初稿拟新建 `amount_kernel.DEFAULT_DECIMALS` 属重复，已改为复用。
4. 现存 **1 个 bug 级单源缺口**：`inventory_document_sequence` 键派生缺租户前缀，与引擎共用 `_sequences` → 跨租户串号（C1，B2 必修）。

### 13.1 A 类：已成立的单源（保持，不得另建）

| 事实 | 唯一真源 | 证据 |
|---|---|---|
| 取号解析（no_field / date_field / scope / 序列绑定） | `document_number_service.resolve_document_numbering()` | 所有消费方经它；`_read_numbering` 仅为其回落分支 |
| 取号流水状态 | `_sequences`（`key_template_engine._SEQUENCES_TABLE`） | 引擎与 `inventory_document_sequence` 同表，仅键派生不一致（C1） |
| 取号配置 | `number_sequences` | 只存 code / pattern / scope_fields / start_value / on_exhaust |
| 金额精度常量 | `meta/core/rounding.DEFAULT_AMOUNT_DECIMALS` (:35) | `MAX_AMOUNT_DECIMALS` (:37) 同源 |
| 舍入模式与取整 | `meta/core/rounding.round_by_mode` (:79) / `round_amount` (:120) / `resolve_rounding_mode` (:54) | `ROUNDING_MODES` (:40) 为词表真源 |
| 空值判定 | `meta/core/coercion.is_blank` | 已存在，`_blank` 40+ 份一律迁用 |
| 金额算术 | `sales_order_amount_service.compute_line_amounts` (:102-123) | SO / PO / VI / 合同守卫共用 |
| 金额分摊 | `allocation_service.plan` (:108) / `plan_floor` (:181) | 最大余数 / floor 分摊；`split_amount` 必须委托 |
| 冲销执行 | schema `doc_effect.reversal` | `reversal_orchestrator` 只读它；`lint_metamodel.py:41-42` 禁止按类型分支 |
| 状态机边 | YAML `transitions` + `transition_engine` | `task_group_service.TRANSITIONS` 是待删副本（§11.7） |

### 13.2 B 类：初稿会引入的重复（已修正，实施以修正版为准）

| 编号 | 初稿写法 | 风险 | 修正 |
|---|---|---|---|
| B1 | 新增 `schedule_plan.split_amount` 独立实现 | 第三套分摊，尾差口径漂移 | §11.4 改为委托 `allocation_service.plan/plan_floor` 或上移 core |
| B2 | 新建 `amount_kernel.DEFAULT_DECIMALS` | 与 `rounding.DEFAULT_AMOUNT_DECIMALS` 双常量 | §11.3 改为 import `rounding`，4 处本地常量收敛 |
| B3 | 新增 `to_decimal` 并保留 `_blank` 多份 | `coercion.is_blank` 已存在，易再写一份 | §11.2 明确只迁用 `is_blank`；`to_decimal` 一签名三语义 |
| B4 | `GuardError` 与 `guard_registry` 未定边界 | 同一校验两轨各写一份 | §11.5 给出「YAML 优先」裁定与理由字段 |
| B5 | 两种 `numbering` 声明并列无优先级 | 同日取号可能读不同块 | §11.1 固定解析优先级 + lint 禁重叠键 |

### 13.3 C 类：存量单源缺口（按批次收敛）

| 编号 | 缺口 | 证据 | 处置 |
|---|---|---|---|
| C1 | `inventory_document_sequence` 键缺租户前缀，且自写 token 正则 | 键 `'{code}:default:{period}'` vs 引擎 `t{n}:{code}:...`；`_DATE_TOKEN_RE/_SEQ_TOKEN_RE` 与引擎重复 | **已实施**：引擎 `allocate_in_transaction` + 适配器委托；T15/T16 覆盖回滚归池与跨租户隔离 |
| C2 | 命令式 guard 与 YAML `guards:` 可能重叠 | 9 份错误类，仅 4 个用 `guard_support`；`customer_consignment_consumption.yaml` 已声明两条 | **已盘点**（§13.7）：44 条 YAML 全有 registry 实现，真正两轨仅 O1/O2/O3 三处；重叠以 YAML 为准，删除顺序见 §13.7 |
| C3 | `_blank` 40+ 份 | `meta/services` grep（2026-11-29） | 随所属模块改动迁 `coercion.is_blank`；已随 C4 迁 `billing_plan_service` / `customer_invoice/common` 两处（改为 `import is_blank as _blank`），余量按模块顺带 |
| C4 | `_round` 3 套 quantize | `sales_order_amount_service:63`、`billing_plan_service:106`、`customer_invoice/common:66` | **已实施**：三处改调 `rounding.round_by_mode(..., 'round')`；`sales_order_amount_service.DEFAULT_DECIMALS` 改为 `rounding.DEFAULT_AMOUNT_DECIMALS` 别名；`test_customer_invoice_amount_precision` / `test_sales_order_amount` / `test_billing_plan_*` 全绿 |
| C5 | `get_numbering_map()` 只读顶层，与运行时优先级不一致 | `bo_api` 列表已 union `registry.all()` 再走 `resolve_document_numbering` | 降级为辅助索引；lint 禁新增调用方 |
| C6 | `allocate_for` docstring 与实现不一致 | docstring「required=True 才抛」vs 代码未声明即抛 | B2 改 docstring，不改行为 |
| C7 | `inventory_posting_service._next_transaction_no` 第二套取号实现 | 自建 token 正则 / `_DATE_FMT` / 状态表建表语句；键 `'{code}:default:{period}'` 无租户前缀；未走 `document.numbering` 绑定 | **已实施**：委托 `inventory_document_sequence.next_document_no`（同事务、gapless），删本地常量与正则 |

### 13.4 D 类：声明优先级（唯一裁定）

| 事实 | 允许位置 | 优先级 | 冲突处理 |
|---|---|---|---|
| 取号 | `document.numbering` / 顶层 `numbering` | document 优先 | 重叠键 lint 报错；迁移期并存但键不重叠 |
| 金额精度 | 币种精度 / 税码 rounding / 单据 `decimal_places` | 字段级（币种）> 税额级（税码）> 默认常量 | 任一字段精度变化需业务确认（§11.0-1） |
| 容差 | `vi_tax_tolerance_abs` 参数 / 常量缺省 | 参数优先 | trace 记录生效值 |
| 冲销 | `doc_effect.reversal` / `REVERSAL_PROFILES` | execute 只读前者；后者只服务 `reverse_document*` | 新增只加前者 |
| 守卫 | YAML `guards:` / 命令式 | YAML 优先 | 命令式需写明不可声明化理由 |

### 13.5 与批次的关系

- C1 / C7 已随本批修复（2026-11-29）；C6 已修正 docstring。
- 取号能力已加**实现层门禁**：CI 跑 `--numbering`；`test_service_style_guard.py` 禁止服务层直写 `_sequences` 与自建 `{DATE:}/{SEQ:}` 正则（新增 T8）。
- B1/B2/B3 的收敛已在 §11.2–§11.4 生效，随 B1/B4 批实施；B4 进 B6 批。
- C2 清单为 B6 前置；C3/C4 已按「随模块顺带」执行首批（C4 三处全部完成，C3 两处），余量不设独立批次。
- `split_amount` 已在 `allocation_service` 落地（薄封装 `plan`），N4 迁移调用方可直接复用（T10）。

### 13.6 可执行任务清单（2026-11-29）

| 任务 | 内容 | 文件 | 验收 | 状态 |
|---|---|---|---|---|
| T1 | 引擎补 `allocate_in_transaction()`（gapless，不自建事务），拆出 `_next_value` 复用自增 | `meta/core/number_sequence_engine.py` | 回滚归池 / 提交持久 / 租户隔离 | 已实施 |
| T2 | 库存取号适配器收敛：删本地 token 正则与键派生，委托引擎；键带租户前缀 | `meta/services/inventory_document_sequence.py` | 默认模式结果一致；跨租户不串号 | 已实施 |
| T3 | `allocate_for` docstring 与实现对齐（未声明即抛，`required` 只覆盖已声明场景） | `meta/services/document_number_service.py` | 注释与行为一致 | 已实施 |
| T4 | 契约测试：`allocate_in_transaction` 3 例 + 库存适配器 4 例 | `meta/tests/service/test_number_sequence.py` | 42 例全绿 | 已实施 |
| T5 | YAML 取号声明重叠键 lint（存量双写豁免 4 例，只减不增；`document.numbering` 缺 `number_field` 亦报错） | `meta/tools/lint_metamodel.py` | 新增重叠即失败 | 已实施 |
| T6 | `get_numbering_map()` 标记为辅助索引，禁止新增调用方 | `meta/services/document_number_service.py` | 无新增引用 | 已实施 |
| T7 | 库存过账取号第二套实现收敛（C7）：委托适配器，删本地 `_DATE_FMT` / token 正则 / 建表 SQL | `meta/services/inventory_posting_service.py` | 过账号格式不变；回滚不占号；`test_inventory_posting` 全绿 | 已实施 |
| T8 | 门禁落地：CI 增加 `--numbering`；风格守卫新增「禁直写 `_sequences`」「禁自建 token 正则」两条 | `.github/workflows/lint.yml`、`meta/tests/service/test_service_style_guard.py` | 负例可命中；CI 绿 | 已实施 |
| T9 | 金额 / 分摊实现层门禁：递归扫描 `core + services`，禁复制精度常量（白名单 rounding.py，存量 4 文件基线）、禁 `allocation_service` 外定义 `split_amount` | `meta/tests/service/test_service_style_guard.py` | 负例命中；存量零新增 | 已实施 |
| T10 | C4 `_round` 三套 quantize 收敛到 `rounding.round_by_mode`；C3 顺带把两处 `_blank` 改为 `coercion.is_blank`；`split_amount` 作为 `plan` 薄封装落地 | `sales_order_amount_service.py`、`billing_plan_service.py`、`customer_invoice/common.py`、`allocation_service.py` | 既有金额/计划/开票用例逐位一致 | 已实施 |
| T11 | C2 补齐命令 endpoint ↔ 蓝图路由对齐测试（`transitionInfo` 两颗漂移点：YAML↔注册表、注册表↔路由） | `meta/tests/service/test_lifecycle_schema_contracts.py` | 任一 endpoint 无路由即失败 | 已实施 |
| T12 | B6 删 O1 头字段冻结命令式副本；O2 经复核**保留**（confirm 命令通道不在声明式覆盖面内） | `purchase_order_guard_service.py`、`test_declarative_guard.py` | 声明式守卫错误码 `PO_FIELD_IMMUTABLE` / `PO_FROZEN_AFTER_CONFIRM` 逐条对齐 | 已实施 |
| T13 | O3 方案细化：工单项目/任务归属「派生 / 校验 / 持久化」三层拆分，声明式与服务路径共用单一校验实现 | `docs/specs/...hardening-2026-11-28.md` §13.8 | 实现契约已细化（§13.8.8-§13.8.12），待 O3-1..O3-6 分批实施 | 方案已细化 |

**T10/T11 验证（2026-11-29）**：`test_service_style_guard` / `test_allocation_plan` / `test_lifecycle_schema_contracts` / `test_sales_order_amount` / `test_billing_plan_service` / `test_billing_plan_trigger` / `test_customer_invoice_amount_precision` = 102 passed；`test_customer_invoice_service` / `test_customer_invoice_schedule` / `test_sales_order_schedule_billing_amount` = 102 passed；`ruff --select E9,F` 通过。`split_amount` 新增 4 例（1/3 分摊、0.05 分币守恒、与 `plan` 等价、非法权重抛错）。

**本轮验证**：`test_number_sequence.py` + `test_work_order_permit.py` + `test_service_style_guard.py` = 50 passed；`test_inventory_count_service` / `test_inventory_adjustment_service` / `test_inventory_reservation_service` / `test_inventory_posting` = 100 passed。

**T9 验证（2026-11-29）**：`test_service_style_guard.py` = 6 passed（新增 2 例）；负例自检 10/10 符合预期（4 种精度常量名命中、`= SOME_CONST` 与非目标名不命中、函数内局部定义仍命中；`def split_amount` 与类内 `async def split_amount` 命中、`def plan` 不命中）；`rounding.py` 白名单生效；`ruff --select E9,F` 通过。

**T7/T8 验证（2026-11-29）**：`test_service_style_guard.py` + `test_inventory_posting.py` = 27 passed；守卫负例自检 5/5 符合预期（裸写 / `% _SEQUENCES_TABLE` 写命中，只读 SELECT 与普通正则不命中）；`ruff --select E9,F` 通过。

**T5/T6 验证（2026-11-29）**：`python meta/tools/lint_metamodel.py --numbering` → `[numbering] 22 schema(s) scanned, 0 violation(s)`；负例自检 2/2 命中（`document.numbering` 缺 `number_field`、非基线文件重复声明 `scope_bo`）。`--all` 中 `[numbering]` 0 违规；其余 14 条 capabilities 违规为存量（`fact` / `relation` 未入受控枚举），与本次改动无关。

### 13.7 C2 重叠清单（命令式 guard vs YAML `guards:`，B6 前置）

实测基线（2026-11-29，只读盘点）：YAML `guards:` 共 **44 条 / 29 文件**，全部已有 `meta/core/guard_registry.py` 的 `@register` 实现，由 `declarative_guard_interceptor.py:44` 统一执行（未实现即 fail-closed）。命令式侧另有 14 个 `*_guard_interceptor.py`（35 个 `_guard_*`）与 25 个 guard 服务模块。

**真正两轨重叠仅 3 处**（其余 YAML 声明无命令式副本；其余命令式实现无 YAML 声明，属未迁移）：

| # | 重叠条件 | YAML | 命令式 | 裁定 |
|---|---|---|---|---|
| O1 | PO 离草稿后关键字段不可改、确认后汇率冻结 | `purchase_order.yaml:244` `state_field_immutability`（Immutable/Frozen 两组字段） | `purchase_order_guard_service.py:229-242` | **已实施**：删除 R-PO-2 / R-PO-7 两组循环与无引用常量；保留 R-PO-1 `order_no` 硬校验（YAML `immutable_unless: draft` 允许草稿改单号，服务层更严，错误码仍为 `PO_ORDER_NO_IMMUTABLE`） |
| O2 | 客户寄售消耗 site 的 org / customer 一致 | `customer_consignment_consumption.yaml:441` `consumption_site_consistency` | `customer_consignment_service.py:494-502` | **复核后保留（非真重叠）**：`confirm` 走 `DocumentLifecycleService._transition` → `ds.update` 命令通道，不经过 crud 声明式拦截器；YAML 只覆盖 `crud_create/crud_update`。删两段会使 `test_confirm_rejects_customer_site_mismatch` 失效（TP 规格 R2 确认时点不变量） |
| O3 | 工单 project_task 必须与项目同属 | `work_order.yaml:1496` `work_order_project_task_same_project`（无 params，仅覆盖 1 条窄规则） | `work_order_service.py:343`（`validate_project_scope` G1-G5）、`:545-553`、`project_task_guard_interceptor.py:73` | **非简单重叠**：声明式只覆盖 MD-G22 一条，命令式覆盖 G1-G5 且服务路径（`fulfillment_action_registrations.py:405/445`）不经 crud 拦截器。按 §13.8 改为「单一校验实现 + 两入口 + 派生下沉」，不做删除式收敛 |

**B6 执行顺序**：O1 删副本 → O2 回收两段 → O3 拆分「校验 / 回填」职责后再统一。删除前逐条跑对应服务测试，确认 YAML 轨错误码与消息一致。

**B6 实施记录（2026-11-29）**：O1 已删除 `purchase_order_guard_service.py` 的 R-PO-2 / R-PO-7 副本（声明式拦截器 priority 48 先于本守卫 50 执行，生产路径本就不触达）；原两条直调服务断言迁移为 `test_declarative_guard.py` 的 `test_purchase_order_yaml_blocks_currency_after_draft` / `test_purchase_order_yaml_freezes_exchange_rate_after_confirm`，直接读取 `field_policy('purchase_order')` 断言错误码 `PO_FIELD_IMMUTABLE` / `PO_FROZEN_AFTER_CONFIRM`。O2 经证据复核不改（见上表）。验证：`test_purchase_order_guard.py` 37 passed、`test_declarative_guard.py` 18 passed、`test_customer_consignment_consumption.py` 13 passed（含确认时点客户不一致拒绝），`ruff --select E9,F` 通过。
**不纳入重叠**：`task.yaml` 的 11 条 `guards:` 是状态机迁移边守卫（`task_state_machine.py:123-194`），属另一机制。

### 13.8 O3 细化方案：工单「项目 / 任务归属」的派生 / 校验 / 持久化分离

#### 13.8.1 现状与差距（2026-11-29 实测）

| 维度 | 现状 | 差距 |
|---|---|---|
| 声明式 | `work_order.yaml:1496` 仅有 `name` + `actions`，**无 params** | 无法表达字段名 / 表名 / 规则码 |
| registry 实现 | `guard_registry.py:1338` `work_order_project_task_same_project` 只判 `source_demand_type=project_task` 且 `project_id == 来源任务.project_id` | 只覆盖 MD-G22 **1 条**；G1 任务必带项目、G3 可执行、G4 engineered 必带任务、G5 发布后锁定均未覆盖 |
| 命令式 | `work_order_service.py:343-388` `validate_project_scope` 覆盖 G1-G5，G5 用 `old.status == released` 锁「项目 + 任务」组合 | 规则判断与「归一化返回值」耦合在同一方法 |
| 派生 | `_create_production:545-576` 回填 project/task/order_line；`_create_service:394-406` 回填 order/order_line；`project_task_guard_interceptor.py:103-107` 回填 8 个字段 | 派生散落 3 处，优先级与幂等未统一 |
| 错误码 | 同一「项目与来源任务不一致」：声明式给 `MD_G22`，服务路径给 `ST_PROJECT_MISMATCH` | 前端按 code 分支会漂移 |
| 写入口 | `fulfillment_action_registrations.py:405/445` 直接调 `create_work_order`，不经 crud 拦截器 | 服务路径是生产写入口，**不能**用「以 YAML 为准」删除命令式（与 O2 同因） |

#### 13.8.2 头部产品事实

| 产品 | 归属载体 | 派生（系统写） | 校验（只读拒绝） | 锁定 |
|---|---|---|---|---|
| Oracle Project Manufacturing | WIP 工单的 project / task references | Task Auto Assignment Workbench 按物料 / 资源规则自动分配任务 | 领料地点 project/task 必须与工单**精确匹配**；`Project Control Level=Task` 时 task 必填 | 已存在来源单据时默认项目 / 任务不可改 |
| Oracle Work in Process | 工单 project / task | 由计划 / 销售订单 / 看板带出默认值 | 组织启用 Project References 才允许选项目 | 已录来源（计划 / 订单行 / 看板）时默认值锁定 |
| Microsoft Dynamics 365（Asset Management） | work order project + activity | **自动创建**工单项目与活动（派生是系统写） | 工单生命周期状态必须映射到该项目组的有效项目阶段 | 生命周期推进后由项目阶段约束 |
| 用友 U9 cloud | 项目号 + WBS 任务 | WBS 任务产出作为 PRP / MRP 需求来源，自动下传项目信息 | 项目号贯穿销售、计划、采购、生产、服务全链 | 任务状态驱动可执行性 |
| 金蝶（云星空 / 苍穹） | 项目 + WBS 任务 | 项目物料需求清单从任务**自动继承**核算 / 收货 / 执行组织，自制供应方式转生产工单 | 项目为唯一主线，单据须挂项目口径 | 生产订单变更走变更流程 |

来源：[Oracle PJM Implementation Guide](http://docs.oracle.com/cd/E18727_01/doc.121/e13685/T635081T635128.htm)、[Oracle PJM Task Auto Assignment](http://docs.oracle.com/cd/E18727-01/doc.121/e13685/T635081T635084.htm)、[Oracle WIP 定义离散任务](https://docs.oracle.com/cd/E26401_01/doc.122/e48905/T228107T228113.htm)、[D365 Forecasts, work orders, and projects](https://learn.microsoft.com/en-us/dynamics365/supply-chain/asset-management/integration-to-project-management-and-accounting/forecasts-work-orders-and-projects)、[用友 U9 WBS+PRP+MRP](https://u9cloud.yonyou.com/news/detailes/news/1000.html)、[金蝶项目制造全链路](https://club.kdcloud.com/knowledge/879792980222546688)。

#### 13.8.3 共性模式（设计原则）

1. **P1 归属单向**：需求源（项目任务 / 项目需求 / 计划行）→ 工单继承归属；派生优先于手填，冲突即拒绝。
2. **P2 派生与约束分离**：派生是系统写（resolver），约束是只读判定（guard）；同一约束在**所有写入口复用同一实现**，不由声明式单独垄断。
3. **P3 控制级别参数化**：task 是否必填由项目模式 / 组织参数决定（对应本项目 G4 `engineered`）。
4. **P4 状态锁**：发布 / 下达 / 来源确定后归属冻结，变更须走变更流程（对应 G5 `released`）。

#### 13.8.4 目标架构：三层职责

```
Resolve（派生）  payload + 需求来源 → Assignment(project_id, project_task_id, order_line_id, derived_from)
Validate（约束） Assignment + old + 项目模式 → check_assignment() 只读判定（不写库），G1-G5 + 来源一致性，返回 CheckResult(ok, rule, field_name, message, details)
Persist（写入）  拦截器：把 Assignment 写回 context.params；service：写入工单行；两者都不做规则判断
```

- 单一校验实现：`project_task_guard.check_assignment(ds, assignment, old=None)`，声明式 guard、`validate_project_scope`、`ProjectTaskGuardInterceptor` 三处共用。
- 派生优先级固定：**payload 显式值 > 旧值 > 需求来源派生值 > 空**；显式值与来源冲突时按校验规则拒绝，不静默覆盖。
- 派生幂等：resolve 只读不写；重复调用结果一致；`derived_from`（`demand:<type>:<id>` / `schedule:<id>` / `manual`）仅随结果返回供断言与审计，不落库、不改变 8 键回填契约。

#### 13.8.5 改造步骤（小步、可回滚）

| 步 | 内容 | 文件 | 验收 |
|---|---|---|---|
| O3-1 | YAML 补 params：只声明 5 个字段名 `project_field` / `task_field` / `source_type_field` / `source_type_value` / `source_id_field` | `meta/schemas/work_order.yaml` | params 恰为 5 键（测试守护） |
| O3-2 | registry 改为调用 `check_assignment`，只读 5 个字段名；规则码 / 状态集合 / 表名全部来自 `project_task_guard` 与 `MetadataResolver` | `meta/core/guard_registry.py` | 声明式路径 G1-G5 逐条命中 |
| O3-3 | 命令式瘦身：`validate_project_scope` = `resolve + check_assignment`，删本地重复判断，保持返回 `{project_id, project_task_id}` 契约 | `meta/services/work_order_service.py` | `test_project_g15_guards` / `test_project_p15` 全绿 |
| O3-4 | 错误码统一：同义条件 `MD_G22` → `ST_PROJECT_MISMATCH`（新增常量 `RULE_SOURCE_MISMATCH`）；G2 保留 `PROJECT_TASK_PROJECT_MISMATCH`（语义不同） | `project_task_guard.py`、`test_mes_masterdata.py` | 仅此 1 处对外 code 变更，其余不变 |
| O3-5 | 派生下沉：`_prepare_production` 用 `resolve_assignment(payload, source)` 取归属；拦截器只调用 service 回填，无自有派生，不改 | `meta/services/work_order_service.py` | 8 字段回填结果逐字段一致 |
| O3-6 | 差分测试：同一夹具下声明式与服务路径对 G1-G5 的 `(ok, rule, field)` 全等；派生优先级 / 冲突 / 发布后锁定各 1 例 | 新增 `meta/tests/service/test_work_order_assignment_contract.py` | 5 规则 × 2 入口矩阵全绿 |

**错误码映射表**（O3-4 后）：

| 条件 | 规则码 | 说明 |
|---|---|---|
| 填任务但未填项目 | `PROJECT_TASK_PROJECT_REQUIRED` | G1 |
| 任务不属于该项目 / 任务不存在 | `PROJECT_TASK_PROJECT_MISMATCH` | G2（含来源任务） |
| 任务非 activity 或状态不可执行 | `PROJECT_TASK_NOT_EXECUTABLE` | G3 |
| engineered 多任务项目未挂任务 | `PROJECT_TASK_REQUIRED` | G4 |
| 已发布后改项目 / 任务 | `PROJECT_TASK_LOCKED` | G5 |
| 工单项目与需求来源项目不一致 | `ST_PROJECT_MISMATCH` | 原 `MD_G22` 并入此码 |

#### 13.8.6 不做什么

- **不**把回填写进声明式 guard：声明式守卫只读（`GuardContext` 无写通道），回填属 Persist。
- **不**在工单侧自动创建 project / activity（D365 的「自动建子项目」是重资产选择；本项目项目域独立管理，工单只引用）。
- **不**用 `state_field_immutability` 表达 G5：它锁单字段且条件是 `immutable_unless`，G5 锁的是「项目 + 任务」组合且条件是 `status == released`。
- **不**保留 create / update 两套规则：同一 `check_assignment`，G5 仅 update 且 `old` 存在时生效。
- **不**为 `MD_G22` 加别名兼容层：直接改断言，避免双码长期漂移。

#### 13.8.7 验收与回归

- 定向：`test_project_g15_guards` / `test_project_p15` / `test_mes_masterdata` / `test_work_order_service` / `test_work_order_production` / `test_work_order_mts` / `test_work_order_rework` / `test_fulfillment_orchestration_e2e`。
- 差分：O3-6 矩阵 10 例（5 规则 × 声明式 / 服务路径）+ 派生 4 例。
- `ruff --select E9,F` 通过；每步单独提交，O3-4 的 code 变更在提交信息中标注。

#### 13.8.8 实现契约摘要（实现期只读，50 行内）

```
【SSOT 三条唯一真源】
规则码   meta/services/project_task_guard.RULE_*（YAML 不重复声明）
状态集合 project_task_guard.EXECUTABLE_STATUSES / LOCKED_STATUSES
表名     MetadataResolver（task_table() / project_table()），YAML 不重复声明
判定     check_assignment()  ——声明式 guard 与服务路径都只做取数 + 结果映射
派生     resolve_assignment() ——仅服务建单路径使用；声明式入口不派生

【三层】
Resolve  resolve_assignment(ds, payload, source=None, old=None, params=None) -> Assignment
                                                              只读、幂等、不抛错；priority: payload > old > source > 空
Check    check_assignment(ds, assignment, old=None, params=None, source=None) -> CheckResult
                                                              只读、不写库、返回首个失败
Persist  声明式 guard：只做 Check（crud 路径字段已由前端显式提交，不派生）
         服务建单：_prepare_production 用 Resolve 结果落库
         project_task_guard_interceptor：不改（派生已由 _prepare_production 完成）

【单一判定实现】meta/services/project_task_guard.py
  + @dataclass(frozen=True) Assignment / CheckResult
  + resolve_assignment(...) / check_assignment(...)
  · 沿用既有 load_task / table_exists / to_int / assert_*；assert_* 签名与行为不变

【两入口】
  ① 声明式：guard_registry.work_order_project_task_same_project（priority=48）
     读 ctx.declaration['params'] 的 5 个字段名 → 组装 Assignment → check_assignment
     → CheckResult 映射为 GuardResult（message / field_name / rule 原样透传）
  ② 服务路径：work_order_service.validate_project_scope（:343）改为 Resolve + Check，
     再映射为 WorkOrderError；签名与返回 {project_id, project_task_id} 不变
     _prepare_production（:518）同样改为 Resolve + Check，project_id / task_id 取 Assignment

【规则顺序】G5（仅 old 存在）→ S1（来源项目一致性，原 MD-G22）→ G1 → G2 → G3 → G4

【错误码（模块常量，唯一真源）】
          G1 PROJECT_TASK_PROJECT_REQUIRED｜G2 PROJECT_TASK_PROJECT_MISMATCH｜
          G3 PROJECT_TASK_NOT_EXECUTABLE｜G4 PROJECT_TASK_REQUIRED｜G5 PROJECT_TASK_LOCKED｜
          S1 ST_PROJECT_MISMATCH（RULE_SOURCE_MISMATCH，原 MD_G22 并入）

【改动文件】5 个，无表 / 列 / 迁移改动
  1 meta/schemas/work_order.yaml              （O3-1 只加 5 个字段名 params）
  2 meta/core/guard_registry.py                （O3-2 实现改为调用 check_assignment）
  3 meta/services/project_task_guard.py        （O3-2/3 新增 2 类 + 2 函数 + 2 常量）
  4 meta/services/work_order_service.py        （O3-3/5 两入口瘦身 + 派生下沉）
  5 meta/tests/service/test_work_order_assignment_contract.py（O3-6 新增）
  另：meta/tests/test_mes_masterdata.py:381 断言码 MD_G22 → ST_PROJECT_MISMATCH（O3-4）

【不变量（回归红线）】
  · validate_project_scope(payload, existing=None) 签名不变，返回键恒为 project_id / project_task_id
  · validate_production_create 返回键集不变（demand_type/demand_id/order_id/order_line_id/
    customer_account_id/project_id/project_task_id/schedule_id/item_id/planned_qty）
  · 拦截器 8 键回填不变（本轮不改拦截器）
  · assert_task_scope / assert_task_executable / assert_engineered_task_required 对外行为不变
  · G5 判定口径 = 「归属值是否与旧行不同」，payload 携带同值不视为变更（G15 A5 红线）
```

**为什么声明式入口不派生**：`crud_create/crud_update` 的 payload 已是前端整表单值，服务端再做派生会与
「显式值优先」冲突，且 `GuardContext` 是只读上下文。派生只发生在服务建单 `_prepare_production`，
其输出在本步之前就是回填语义（`:518-532`）。`project_task_guard_interceptor` 因此无需改动。

#### 13.8.9 YAML params 完整声明（O3-1）

`meta/schemas/work_order.yaml:1494-1507` 现状只有 `name` + `actions`，改为**只声明 5 个字段名**：

```yaml
# [MD-G22 2026-11-25 / O3-1 2026-11-29] 工单项目归属守卫（G1-G5 + 来源一致性 S1）
# params 只声明「字段名」。规则码 / 状态集合 / 表名不在 YAML 重复声明：
# 唯一真源为 project_task_guard 模块常量与 MetadataResolver。
guards:
  - name: work_order_project_task_same_project
    actions: [crud_create, crud_update]
    params:
      project_field: project_id
      task_field: project_task_id
      source_type_field: source_demand_type
      source_type_value: project_task
      source_id_field: source_demand_id
```

| 键 | 类型 | 缺省（`ctx.param` 未取到时） | 消费位置 |
|---|---|---|---|
| `project_field` | str | `project_id` | S1 / G1 的 field_name |
| `task_field` | str | `project_task_id` | G2-G5 的 field_name |
| `source_type_field` / `source_type_value` | str | `source_demand_type` / `project_task` | S1 触发条件 |
| `source_id_field` | str | `source_demand_id` | S1 读取来源主键 |

- **不再声明** `rules.*` / `executable_states` / `engineered_mode` / `locked_states` /
  `task_table` / `project_table` / `activity_type`：这些在 YAML 里再写一遍就是第二真源，
  漂移风险大于可配置收益。判定所需的码与集合一律从 `project_task_guard` 导入。
- 漂移守护：`test_yaml_params_declare_only_field_names` 断言 params 恰好为上述 5 键字典，
  且 `actions == ['crud_create', 'crud_update']`（新增键即失败，防止真源回流）。

#### 13.8.10 函数契约（O3-3 / O3-5）

新增于 `meta/services/project_task_guard.py`（与现有 `assert_*` 并存，不替换其签名）：

```python
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

@dataclass(frozen=True)
class Assignment:
    """归属归一化结果。0 / None 表示「未填」，不表示「空字符串」。"""
    project_id: int = 0
    project_task_id: int = 0
    order_line_id: Any = None
    derived_from: str = 'manual'   # manual | demand:<type>:<id> | schedule:<id>

@dataclass(frozen=True)
class CheckResult:
    ok: bool = True
    rule: str = ''
    field_name: str = ''
    message: str = ''
    details: Dict[str, Any] = field(default_factory=dict)


def resolve_assignment(ds, payload: Dict[str, Any],
                       source: Optional[Dict[str, Any]] = None,
                       params: Optional[Dict[str, Any]] = None) -> Assignment:
    """派生归属：payload 显式值 > source 派生值 > 0/None。只读、幂等、不抛错。"""


def check_assignment(ds, assignment: Assignment,
                     old: Optional[Dict[str, Any]] = None,
                     params: Optional[Dict[str, Any]] = None,
                     source: Optional[Dict[str, Any]] = None) -> CheckResult:
    """G5 → S1 → G1 → G2 → G3 → G4，返回首个失败；只读、不写库。"""
```

**`resolve_assignment` 契约**

| 项 | 约定 |
|---|---|
| `payload` 键 | `project_id` / `project_task_id` / `order_line_id`；空串与 `None` 均视为未填（`_blank`） |
| `source` 键 | `project_id` / `project_task_id` / `order_line_id` / `demand_type` / `demand_id` / `schedule_id`；生产需求来源由 `_resolve_demand` 返回的 dict 直接传入 |
| 优先级 | 逐字段独立判断：`payload` 非空用 payload，其次 `old`，再次 `source`，都空则 `0` / `None`；不做「整组优先」 |
| `derived_from` | 至少一个字段取自 source 时为 `demand:<type>:<id>`；仅 `schedule_id` 来源时为 `schedule:<id>`；全取 payload 或全空为 `manual` |
| 副作用 | 无：不写库、不写 trace、不缓存；`ds` 参数预留给后续来源解析（当前实现可不使用，保留签名以稳定调用方） |
| 异常 | 不抛：数值经 `to_int` 归零，无法解析的类型按未填处理 |

**`check_assignment` 契约**

| 顺序 | 规则 | 触发条件 | 返回 |
|---|---|---|---|
| 1 | G5 | `old` 非空 且 `old.status ∈ LOCKED_STATUSES` 且 `project_id` 或 `project_task_id` 与 `old` 不同 | `RULE_TASK_LOCKED`，field=`task_field`，details 含 `work_order_id` |
| 2 | S1 | `source` 非空 且 `source.project_id` 非空 且 `assignment.project_id` 非空且不等 | `RULE_SOURCE_MISMATCH`，field=`project_field` |
| 3 | G1 | `project_task_id` 非 0 且 `project_id` 为 0 | `RULE_PROJECT_REQUIRED`，field=`project_field` |
| 4 | G2 | 任务表存在但任务行不存在；或 `行.project_id != project_id` | `RULE_PROJECT_MISMATCH`，field=`task_field` |
| 5 | G3 | `task_type` 非空且 `!= TASK_TYPE_ACTIVITY`；或 `status ∉ EXECUTABLE_STATUSES` | `RULE_NOT_EXECUTABLE`，field=`task_field` |
| 6 | G4 | `project_id` 非 0 且 `project_task_id` 为 0 且项目 `design_mode == DESIGN_MODE_ENGINEERED` 且 activity 任务数 > 1 | `RULE_TASK_REQUIRED`，field=`task_field` |
| — | fail-open | 任务 / 项目表不存在，或项目行不存在（旧库 / 测试替身） | `ok=True` |

- `project_task_id` 为 0 时跳过 G1 / G2 / G3；`old` 为空时跳过 G5。
- **G5 口径 = 值变化**：`project_id` / `project_task_id` 与旧行不同才算变更；payload 携带同值放行
  （`test_project_g15_guards.py::test_a5_released_work_order_locks_project_scope` 红线）。
- G2 / G3 仅在 `table_exists(ds, task_table())` 为真时执行；缺表视为旧库 / 精简夹具，fail-open。
  G4 始终执行（其内部同样对缺表 fail-open，由 `assert_engineered_task_required` 保证）。

**两入口映射（Persist 层，实际实现）**

```python
# 声明式（guard_registry.work_order_project_task_same_project）
params = ctx.declaration.get('params') or {}          # 只有 5 个字段名
data = ctx.effective_data
source = {'project_id': row['project_id'], 'project_task_id': source_id, ...} \
    if is_task_source else None                       # _load_one 查 project_tasks
assignment = guard.Assignment(project_id=_to_int(data[project_field]),
                              project_task_id=task_id,
                              order_line_id=data.get('order_line_id'))
result = guard.check_assignment(ctx.data_source, assignment,
                                old=dict(ctx.old_data or {}) or None,
                                params=params, source=source)
return GuardResult.pass_() if result.ok else \
    GuardResult.fail(result.message, result.field_name, result.rule)

# 服务路径（validate_project_scope）
assignment = resolve_assignment(self.ds, data, old=old or None)
result = check_assignment(self.ds, assignment, old=old or None)   # 用模块常量默认值
if not result.ok:
    raise WorkOrderError(result.message, field_name=result.field_name,
                         rule=result.rule, details=result.details)
return {'project_id': assignment.project_id or None,
        PROJECT_TASK_COLUMN: assignment.project_task_id or None}

# 服务路径（_prepare_production）
source = dict(demand or {}) | {'demand_type': demand_type, 'demand_id': demand_id}
if demand_type == 'project_task' and _blank(source.get('project_task_id')):
    source['project_task_id'] = demand_id
assignment = resolve_assignment(self.ds, payload, source=source)
result = check_assignment(self.ds, assignment, source=source)
...
project_id, task_id = assignment.project_id or None, assignment.project_task_id or None
```

- 声明式入口从 YAML 只取字段名；判定参数（状态集合 / 表名 / 规则码）全部走模块常量，
  两条路径不会因为「读不到 YAML params」而产生行为分叉。
- 声明式入口的 `source` 仅在 `source_demand_type == project_task` 时查询，
  `_load_one` 的 SQL 固定为 `SELECT id, project_id FROM project_tasks WHERE id = ?`（与既有 stub 兼容）。
- `validate_project_scope` 返回 `None`（而非 `0`）以保持现有落库行为（`_blank` 判空）。

#### 13.8.11 测试用例矩阵（O3-6）

新增 `meta/tests/service/test_work_order_assignment_contract.py`。夹具在文件内复制 `test_project_g15_guards.py:238-306` 的 5 个 helper（`_MemDS` / `_db` / `_add_project` / `_add_task` / `_service_payload`），不跨测试模块 import。

| # | 场景 | 夹具 | 声明式入口断言 | 服务入口断言 |
|---|---|---|---|---|
| 1 | G1 填任务未填项目 | activity/planned 任务 | `rule == PROJECT_TASK_PROJECT_REQUIRED`，`field == project_id` | 同（`validate_project_scope` 抛 `WorkOrderError`） |
| 2 | G2 任务属别的项目 | 两项目各一任务 | `PROJECT_TASK_PROJECT_MISMATCH` | 同 |
| 3 | G2 任务不存在（旧行为 pass，**新行为拒绝**） | 表存在、无该 id | `PROJECT_TASK_PROJECT_MISMATCH` | 同 |
| 4 | G3 非 activity 任务 | `task_type='standard_operation'` | `PROJECT_TASK_NOT_EXECUTABLE` | 同 |
| 5 | G3 终态任务 | `status='done'` | `PROJECT_TASK_NOT_EXECUTABLE` | 同 |
| 6 | G4 engineered 多任务未挂任务 | `design_mode='engineered'`，2 个 activity | `PROJECT_TASK_REQUIRED` | 同 |
| 7 | G4 豁免 | `design_mode='standard'`，无任务 | `ok=True` | 不抛，返回 `{project_id, project_task_id: None}` |
| 8 | G5 发布后改任务 | `old.status='released'`，task 变更 | `PROJECT_TASK_LOCKED` | 同 |
| 9 | G5 同值回写 | `old.status='released'`，project/task 不变 | `ok=True` | 不抛 |
| 10 | S1 来源项目不一致 | `source.project_id=100`，payload `project_id=200` | `ST_PROJECT_MISMATCH` | 同 |
| 11 | D1 payload 优先 | payload 有 project/task，source 不同 | —（不派生） | `resolve_assignment` 输出等于 payload 值，`derived_from='manual'` |
| 12 | D2 来源派生 | payload 空，source 含 project/task/line | — | 输出等于 source 值，`derived_from='demand:project_task:<id>'` |
| 13 | D3 冲突不静默覆盖 | payload project 与 source 不同 | — | `check_assignment` 返回 `ST_PROJECT_MISMATCH`（非 `ok`） |
| 14 | D4 计划行派生 + 幂等 | `schedule_id` 来源 | — | `order_line_id` 来自计划行，`derived_from='schedule:<id>'`；连调两次结果相等 |
| 15 | YAML 仅声明字段名 | — | `test_yaml_params_declare_only_field_names` 断言 params 恰为 5 键、actions 恰为 2 值（新增键即失败） | — |

**入口调用方式**

- 声明式列：`GuardContext(object_id='work_order', action='crud_create'|'crud_update', params=payload, old_data=old, data_source=ds, declaration={'params': params})` 直调 `GUARDS['work_order_project_task_same_project']`；另补 1 例经 `declarative_guard_interceptor` 全链路，确认 priority 48 生效。
- 服务列：`WorkOrderService(ds).validate_project_scope(payload, existing=old)`，用 `pytest.raises(WorkOrderError)` 断言 `rule` / `field_name`。
- 断言统一比较三元组 `(ok, rule, field_name)`，不比较 message 文本（消息可优化，码不可漂移）。

**执行结果（2026-11-29）**

```
python d:\filework\test.py --file meta/tests/service/test_work_order_assignment_contract.py
→ 15 passed
```

- 文件头需 `os.environ.setdefault('ALLOW_RAW_SQL', '1')`（`test.py` 对含 `sqlite3.connect`
  的测试默认整文件 SKIP，与 `test_project_g15_guards.py` 同口径）。
- 回归：`test_project_g15_guards`（含 A5 发布锁）、`test_mes_masterdata`、`test_declarative_guard`、
  `test_work_order_service`、`test_work_order_production`、`test_project_p15`、
  `test_sales_order_line_project_task` 全绿；`test_time_entry` 存在**存量**失败
  （断言 `note VARCHAR(200)`，YAML 已是 `max_length: 500`），与 O3 无关，未在本轮修。

#### 13.8.12 迁移与回滚

| 步 | 变更性质 | 对外可见变化 | 回滚方式 |
|---|---|---|---|
| O3-1 | YAML 纯增量，无读取方 | 无（params 暂无人读） | 单文件 revert |
| O3-2 | 声明式判定从 1 条扩到 G1-G5 + S1 | **CRUD 路径新增拒绝**：G3 / G4 / S1 可能拦截此前放行的请求；G2「任务不存在」由 pass 改 fail | revert 该 commit；上线前必须跑 `test_declarative_guard` + `test_work_order_service` + 建单 E2E |
| O3-3 | 内部重构（Resolve + Check） | 无：签名、返回键、异常字段不变 | revert；`test_project_g15_guards.py:383-405` 直调断言可即时暴露漂移 |
| O3-4 | 码值 `MD_G22` → `ST_PROJECT_MISMATCH` | 仅 1 处对外 code；`src/` 检索 `MD_G22` 结果为 **0**（已确认），前端无分支依赖 | revert 单 commit；同步回滚 `meta/tests/test_mes_masterdata.py:381` |
| O3-5 | 派生下沉到 `resolve_assignment`（仅 `_prepare_production`；拦截器只调用 service 并回填，无自有派生逻辑，故不改） | 无：`validate_production_create` 返回键集与 8 键回填结果不变 | revert；用 `test_work_order_production` 对 8 键逐字段断言 |
| O3-6 | 新增测试文件 | 无 | 删除文件 |

**实施顺序与提交**：O3-1 → O3-2 → O3-3 → O3-4 → O3-5 → O3-6，每步单独 commit，message 前缀 `feat(guard): O3-N ...`；O3-4 额外在正文标注「对外错误码变更」。

**实施前检查清单**

```
□ grep -rn "MD_G22" src/ meta/  → 仅 guard_registry 2 处 + 1 处测试断言（已确认）
□ grep -rn "validate_project_scope" meta/  → 4 个调用点（:416 / :560 / :632 / :675）+ 拦截器 1 处
□ 确认 project_tasks / projects 表经 MetadataResolver 解析出的名字与 params 缺省一致
□ O3-2 前先跑 test_declarative_guard.py（18 例基线）与 test_work_order_service.py
□ 每步完成后 ruff --select E9,F + python d:\filework\test.py --file <受影响测试>
```

