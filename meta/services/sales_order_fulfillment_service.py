# -*- coding: utf-8 -*-
"""销售订单履约状态 —— 计划行 → 订单行 → 订单抬头的派生回写。

依据: docs/superpowers/specs/2026-10-28-sales-order-fulfillment-status-writeback-spec.md v0.6
      §4.2 行派生规则 / §4.3 抬头派生规则 / §4.4 触发点 / §4.5 服务接口 / §4.8 不变式

口径（与 v145 迁移的回填 SQL 逐字同构，保证 INV-5「重算结果 = 现库」）:
  · 行：只看 `schedule_kind = 'delivery'` 的计划行，`cancelled` 视为不存在。
        无 delivery 计划行 → 行类型 `delivery_relevant` 为真则 `not_started`，
        否则 `not_applicable`（事实优先于配置，仅作历史数据兜底）；
        有 completed 且无 planned/confirmed → `fulfilled`；
        有 planned/confirmed 且无 completed → `not_started`；两者都有 → `partial`；
        无 completed 但存在 delivered_qty > 0（部分交付未兑现）→ `partial`（§10.4 D10）。
  · 抬头：只看 active 行（`status IN ('open','closed')`）。
        无任何行 → `not_started`；无 active 行 → `voided`；
        active 行全为 `not_applicable` → `not_applicable`；
        无 fulfilled → `not_started`；无 pending → `fulfilled`；否则 `partial`。

约束:
  · INV-1 唯一写入口：本服务是 `fulfillment_status` 的唯一写入方，
    拦截器 / 守卫 / 前端一律不得直接写该字段。
  · INV-2 派生顺序：行先写、抬头后写（`recompute_order` 内部即是此顺序）。
  · 事务边界由调用方控制（与 `SalesOrderAmountService` 同构，本服务不自行开事务）。
  · 幂等：同输入必同输出；只有值变化才落库，避免无谓的 updated_at 抖动。
  · billing / service 计划行不参与履约判定（开票与交付是两个正交事实）。
  · FR-011：每次派生确认都刷新 `fulfillment_derived_at`（UTC），作为巡检判定
    「陈旧数据」的水位；该时间戳刷新不改 `fulfillment_status`，也不动 `updated_at`。

覆写 `_load_*` / `_fetch_*` 即可注入测试数据；派生编排（行先写、抬头后写、
值变化才写状态 / 无变化只刷 `fulfillment_derived_at`）统一走 CAP-29 内核
`meta.core.derived_rollup`。
"""

import calendar
import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.derived_rollup import (
    RollupSpec,
    apply_line,
    recompute as rollup_recompute,
    recompute_all as rollup_recompute_all,
    scan as rollup_scan,
)
from meta.core.tenant_sql_guard import (
    apply_tenant_scope, tenant_scoped_execute, tenant_scoped_query,
)
from meta.core.guard_support import is_empty as _blank

logger = logging.getLogger(__name__)

LINE_TABLE = 'sales_order_lines'
ORDER_TABLE = 'sales_orders'
SCHEDULE_TABLE = 'sales_order_schedules'
TYPE_TABLE = 'type_definitions'

# 审计水位取数（陈旧判定）：热表 + 冷表合并，IN 列表分片避免 SQLite 变量上限
AUDIT_TABLE = 'audit_logs'
AUDIT_ARCHIVE_TABLE = 'audit_logs_archive'
SQL_PARAM_CHUNK = 500
#: 审计时间与派生时间均取秒精度，留 1 秒容差避免同秒写入被误判为陈旧
STALE_TOLERANCE_SECONDS = 1

LINE_STATUS_CANCELLED = 'cancelled'
SCHEDULE_STATUS_CANCELLED = 'cancelled'
SCHEDULE_STATUS_COMPLETED = 'completed'
SCHEDULE_STATUS_PENDING = ('planned', 'confirmed')

FULFILL_NA = 'not_applicable'
FULFILL_NOT_STARTED = 'not_started'
FULFILL_PARTIAL = 'partial'
FULFILL_DONE = 'fulfilled'
FULFILL_VOIDED = 'voided'

FULFILLMENT_FIELD = 'fulfillment_status'

# ---- T15 异步建行 / 拆行编排（§2.7.9.5 C4） ----
FOL_TABLE = 'fulfillment_order_lines'
FO_TABLE = 'fulfillment_orders'
ITEM_STRUCTURE_TABLE = 'item_structures'
ITEM_STRUCTURE_LINE_TABLE = 'item_structure_lines'
ORCHESTRATION_QTY_EPS = 1e-4
#: 不占计划行额度的履约行状态（终态中的取消/拒绝）
FOL_RELEASING_STATUSES = ('cancelled', 'rejected')
#: 履约单可继续建行的状态边界（与履约行服务一致）
FO_CLOSED_STATUSES = ('completed', 'cancelled')

BUNDLE_SINGLE = 'single'
BUNDLE_PRE_PACKED = 'pre_packed'
BUNDLE_EXPLODE = 'explode'
BUNDLE_BACKORDER = 'backorder'
BUNDLE_POLICY_EXPLODE_ONLY = 'explode_only'
BUNDLE_POLICY_PRE_PACKED_OR_EXPLODE = 'pre_packed_or_explode'
BUNDLE_POLICY_PRE_PACKED_OR_BACKORDER = 'pre_packed_or_backorder'


class FulfillmentOrchestrationError(ValueError):
    """编排建行 / 拆行守卫拒绝。`rule` 供调用方与前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.details = details or {}


def _chunks(seq: List[Any], size: int):
    for start in range(0, len(seq), size):
        yield seq[start:start + size]


def _norm_id(value: Any) -> Any:
    """审计/业务两侧 id 对齐：能转 int 就转 int，否则保留原值。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def _utc_epoch(value: Any) -> Optional[int]:
    """`YYYY-MM-DD HH:MM:SS`（UTC）→ epoch 秒；解析失败返回 None。"""
    if not value:
        return None
    text = str(value)[:19].replace('T', ' ')
    try:
        return calendar.timegm(time.strptime(text, '%Y-%m-%d %H:%M:%S'))
    except (TypeError, ValueError):
        return None


def _epoch_text(epoch: int) -> str:
    return time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(epoch))


def _local_time_epoch(value: Any) -> Optional[int]:
    """本地时间文本 → epoch 秒（等价 SQLite ``strftime('%s', ts, 'utc')``）。"""
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()[:19].replace('T', ' ')
        try:
            dt = datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        return int(time.mktime(dt.timetuple()))
    return int(dt.timestamp())


class SalesOrderFulfillmentService:
    """履约状态派生与回写（行 / 抬头 / 全量 / 取消级联）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def _spec(self) -> RollupSpec:
        """本单据的派生规格（钩子绑定实例方法，保留单测覆写能力）。"""
        return RollupSpec(
            header_table=ORDER_TABLE,
            line_table=LINE_TABLE,
            parent_field='order_id',
            header_fields=(),
            status_field=FULFILLMENT_FIELD,
            line_status_field=FULFILLMENT_FIELD,
            derive_line=self._line_status,
            derive_header=lambda header, lines: {
                FULFILLMENT_FIELD: self._order_status(lines)},
            load_header=lambda ds, spec, header_id: self._load_order(header_id),
            fetch_lines=lambda ds, spec, header_id: self._fetch_line_stats(
                'l.order_id = ?', [header_id]),
        )

    # ---------------- 行 ----------------

    def recompute_line(self, line_id: Any) -> Optional[str]:
        """重算单行并落库，返回新状态；行不存在返回 None。"""
        if _blank(line_id):
            return None
        rows = self._fetch_line_stats('l.id = ?', [line_id])
        if not rows:
            return None
        return apply_line(self.ds, self._spec(), rows[0])

    # ---------------- 抬头（含所有行） ----------------

    def recompute_order(self, order_id: Any) -> Optional[str]:
        """重算该订单所有行 + 抬头，返回抬头新状态；订单不存在返回 None。"""
        if _blank(order_id):
            return None
        updates = rollup_recompute(self.ds, self._spec(), order_id)
        if updates is None:
            return None
        return updates.get(FULFILLMENT_FIELD)

    # ---------------- 全量重算 ----------------

    def recompute_all(self, batch_size: int = 500) -> Dict[str, int]:
        """幂等全量重算（INV-5 巡检 / 修复入口）。"""
        stats = rollup_recompute_all(
            self.ds, self._spec(), batch_size=batch_size)
        return {'orders': stats['headers'],
                'lines_written': stats['lines_written'],
                'orders_written': stats['headers_written']}

    # ---------------- 巡检（只读，FR-008） ----------------

    def check_drift(self, order_id: Any = None,
                    batch_size: int = 500) -> Dict[str, Any]:
        """巡检：列出 `fulfillment_status` 与派生值不符的行 / 抬头。

        只读，不写库。`order_id` 为空时全量扫描（按 order 分页以避免一次性载入）。
        返回: {'lines': [...], 'orders': [...], 'stale': {'lines','orders'},
               'scanned': {'orders','lines'}}
        """
        result = rollup_scan(self.ds, self._spec(), header_id=order_id,
                             limit=None, batch_size=batch_size)
        report: Dict[str, Any] = {
            'lines': [], 'orders': [], 'stale': {'lines': [], 'orders': []},
            'scanned': {'orders': result['scanned']['headers'],
                        'lines': result['scanned']['lines']}}
        for item in result['drift']:
            if item['level'] == 'header':
                report['orders'].append({
                    'order_id': item['id'],
                    'stored': item['stored'],
                    'expected': item['expected'],
                })
            else:
                report['lines'].append({
                    'line_id': item['id'],
                    'order_id': item['header_id'],
                    'stored': item['stored'],
                    'expected': item['expected'],
                })
        report['stale'] = self._detect_stale(
            result['header_ids'], result['line_owner'])
        return report

    # ---------------- 取消级联（FR-014） ----------------

    def cascade_cancel(self, order_id: Any) -> Optional[Dict[str, Any]]:
        """订单取消级联：未终态订单行 / delivery 计划行置 cancelled，再派生一次。

        - 订单行：`status <> 'cancelled'` 的全部行（含 closed），
          使 INV-4「voided ⇔ 所有行 cancelled」成立；
        - 计划行：仅 `schedule_kind = 'delivery'` 且 `status IN ('planned','confirmed')`，
          `completed` 保持不动（已发生的交付事实不可改写，验收第 24 项）。
        事务由调用方与订单取消动作打包在一起。
        """
        if _blank(order_id):
            return None
        order = self._load_order(order_id)
        if not order:
            return None

        lines_cancelled = self._count(
            'SELECT COUNT(*) AS n FROM %s WHERE order_id = ? AND status <> ?'
            % LINE_TABLE, [order_id, LINE_STATUS_CANCELLED])
        if lines_cancelled:
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET status = ?, updated_at = datetime(\'now\') '
                'WHERE order_id = ? AND status <> ?' % LINE_TABLE,
                [LINE_STATUS_CANCELLED, order_id, LINE_STATUS_CANCELLED])

        schedules_cancelled = self._count(
            'SELECT COUNT(*) AS n FROM %s WHERE order_id = ? '
            'AND schedule_kind = \'delivery\' AND status IN (\'planned\', \'confirmed\')'
            % SCHEDULE_TABLE, [order_id])
        if schedules_cancelled:
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET status = ?, updated_at = datetime(\'now\') '
                'WHERE order_id = ? AND schedule_kind = \'delivery\' '
                'AND status IN (\'planned\', \'confirmed\')' % SCHEDULE_TABLE,
                [SCHEDULE_STATUS_CANCELLED, order_id])

        status = self.recompute_order(order_id)
        # INV-2：订单取消 → 释放该单全部活跃预留（未建预留表时为空操作）
        from meta.services.inventory_reservation_service import (
            InventoryReservationService,
        )
        reservations_released = InventoryReservationService(
            self.ds).release_by_source(
                'sales_order', order_id, reason='销售订单取消')
        return {
            'lines_cancelled': lines_cancelled,
            'schedules_cancelled': schedules_cancelled,
            'reservations_released': reservations_released,
            'fulfillment_status': status,
        }

    # ---------------- 异步建行 / 拆行编排（T15） ----------------

    def create_fulfillment_lines(self, schedule_line_id: Any, decision_key: Any,
                                 lines: List[Dict[str, Any]],
                                 fulfillment_order_id: Any = None
                                 ) -> Dict[str, Any]:
        """按决策事件幂等建履约行（§2.7.9.5 C4 / N6 / P2）。

        - 幂等键：`(schedule_line_id, decision_key)`；同键重放直接回放已建行，
          不重复建行。一个事件产生多行时，行级键派生为 `<decision_key>#<n>`。
        - 行锁：建行前把计划行 `orchestration_started_at` 置为首次时间（写一次），
          并读回该行做额度校验，使并发 worker 串行化。
        - 防超分（公式②）：`promised_qty - delivered_qty >=
          Σ(未取消履约行 qty_requested) + 本次申请量`。
        """
        key = decision_key.strip() if isinstance(decision_key, str) else ''
        if not key:
            raise FulfillmentOrchestrationError(
                '建行必须提供决策键', field_name='decision_key',
                rule='FOL_DECISION_KEY_REQUIRED')
        payloads = [dict(x) for x in (lines or [])]
        if not payloads:
            raise FulfillmentOrchestrationError(
                '至少需要一条履约行', field_name='lines',
                rule='FOL_LINES_REQUIRED')

        schedule = self._load_schedule_line(schedule_line_id)
        if str(schedule.get('schedule_kind')) != 'delivery':
            raise FulfillmentOrchestrationError(
                '仅交付计划行可编排建行：%s' % schedule.get('schedule_kind'),
                field_name='schedule_line_id',
                rule='FOL_SCHEDULE_KIND_INVALID')

        replayed = self._fetch_decision_lines(schedule['id'], key)
        if replayed:
            return self._replay_result(schedule['id'], key, replayed)

        now = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())
        # 行锁 + 编排水位：COALESCE 保证只写第一次
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET orchestration_started_at = '
            'COALESCE(orchestration_started_at, ?), updated_at = ? WHERE id = ?'
            % SCHEDULE_TABLE, [now, now, schedule['id']])
        schedule = self._load_schedule_line(schedule['id'])

        # 双重检查：并发下另一 worker 可能刚建完
        replayed = self._fetch_decision_lines(schedule['id'], key)
        if replayed:
            return self._replay_result(schedule['id'], key, replayed)

        self._assert_schedule_capacity(schedule, payloads)

        order_line_id = schedule.get('line_id')
        for index, payload in enumerate(payloads):
            payload.setdefault('order_line_id', order_line_id)
            payload['schedule_line_id'] = schedule['id']
            payload['decision_key'] = (
                key if len(payloads) == 1 else '%s#%d' % (key, index + 1))
            payload['decided_at'] = now

        target_fo = fulfillment_order_id or self._resolve_fulfillment_order_id(
            schedule)
        from meta.services.fulfillment_order_line_service import (
            FulfillmentOrderLineService,
        )
        from meta.services.fulfillment_orchestration_service import (
            FulfillmentOrchestrationService,
            OrchestrationStartError,
        )
        try:
            # 行创建 + 启动编排同事务（D2）：任一失败整单回滚，不留「单已建、run 没起」
            with self.ds.transaction():
                created = FulfillmentOrderLineService(self.ds).create_lines(
                    target_fo, payloads)
                try:
                    orchestration = FulfillmentOrchestrationService(
                        self.ds).start_for_order(
                            target_fo,
                            created_by=str(schedule.get('created_by') or 'system'))
                except OrchestrationStartError as exc:
                    raise FulfillmentOrchestrationError(
                        str(exc), field_name=exc.field_name, rule=exc.rule,
                        details=exc.details) from exc
        except Exception as exc:  # 唯一索引竞态 → 按重放处理
            if 'unique' in str(exc).lower():
                replayed = self._fetch_decision_lines(schedule['id'], key)
                if replayed:
                    return self._replay_result(schedule['id'], key, replayed)
            raise
        return {
            'replayed': False,
            'schedule_line_id': schedule['id'],
            'decision_key': key,
            'orchestration_started_at': schedule.get('orchestration_started_at'),
            'lines': created,
            'orchestration': orchestration,
        }

    def resolve_bundle_decision(self, order_line_id: Any,
                                available_qty: Any = None,
                                phase: str = 'confirm') -> Dict[str, Any]:
        """组合品在订单确认时点的处理判定（§2.7.14.1 / U4）。

        - 判定只在 `phase='confirm'` 时按成品可用量 + `bundle_fulfillment_policy`
          计算：`explode_only` 恒展开；`pre_packed_or_explode` 成品够则不建子行，
          否则展开；`pre_packed_or_backorder` 成品不够则整行欠量等待。
        - 履约中（`phase != 'confirm'`）不回看可用量：已有子行 → 沿用展开；
          否则沿用确认时的成品履约决定，**不二次展开**。
        """
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, order_id, item_id, qty FROM %s WHERE id = ?' % LINE_TABLE,
            [order_line_id])
        if not rows:
            raise FulfillmentOrchestrationError(
                '销售订单行不存在', field_name='order_line_id',
                rule='FOL_ORDER_LINE_NOT_FOUND')
        line = rows[0]
        children = self._count(
            'SELECT COUNT(*) AS n FROM %s WHERE parent_line_id = ?' % LINE_TABLE,
            [order_line_id])
        components = self._load_bundle_components(line.get('item_id'))
        result = {
            'order_line_id': order_line_id,
            'item_id': line.get('item_id'),
            'qty': float(line.get('qty') or 0),
            'phase': phase,
            'components': components,
        }
        if children:
            result.update(decision=BUNDLE_EXPLODE, reused=True,
                          reason='children_already_expanded')
            return result
        if not components:
            result.update(decision=BUNDLE_SINGLE, reused=False,
                          reason='no_sales_structure')
            return result
        if phase != 'confirm':
            # 确认时点已锁定：无子行即当时选了成品履约，履约中不再展开
            result.update(decision=BUNDLE_PRE_PACKED, reused=True,
                          reason='decision_locked_at_confirmation')
            return result

        policy = components[0].get('bundle_fulfillment_policy') \
            or BUNDLE_POLICY_EXPLODE_ONLY
        qty = float(line.get('qty') or 0)
        covered = available_qty is not None and \
            float(available_qty) + ORCHESTRATION_QTY_EPS >= qty
        if policy == BUNDLE_POLICY_EXPLODE_ONLY:
            decision = BUNDLE_EXPLODE
        elif policy == BUNDLE_POLICY_PRE_PACKED_OR_BACKORDER:
            decision = BUNDLE_PRE_PACKED if covered else BUNDLE_BACKORDER
        else:
            decision = BUNDLE_PRE_PACKED if covered else BUNDLE_EXPLODE
        result.update(decision=decision, reused=False,
                      policy=policy, available_qty=available_qty)
        return result

    # ---------------- 编排内部 ----------------

    def _load_schedule_line(self, schedule_line_id: Any) -> Dict[str, Any]:
        if _blank(schedule_line_id):
            raise FulfillmentOrchestrationError(
                '计划行 id 不能为空', field_name='schedule_line_id',
                rule='FOL_SCHEDULE_NOT_FOUND')
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % SCHEDULE_TABLE,
            [schedule_line_id])
        if not rows:
            raise FulfillmentOrchestrationError(
                '计划行不存在', field_name='schedule_line_id',
                rule='FOL_SCHEDULE_NOT_FOUND')
        return rows[0]

    def _fetch_decision_lines(self, schedule_line_id: Any,
                              decision_key: str) -> List[Dict[str, Any]]:
        """按事件键取已建行：`key` 或 `key#n`（多行事件）。"""
        escaped = decision_key.replace('\\', '\\\\').replace(
            '%', '\\%').replace('_', '\\_')
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE schedule_line_id = ? '
            "AND (decision_key = ? OR decision_key LIKE ? ESCAPE '\\') "
            'ORDER BY id' % FOL_TABLE,
            [schedule_line_id, decision_key, escaped + '#%'])

    @staticmethod
    def _replay_result(schedule_line_id: Any, decision_key: str,
                       lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {
            'replayed': True,
            'schedule_line_id': schedule_line_id,
            'decision_key': decision_key,
            'orchestration_started_at': lines[0].get('decided_at'),
            'lines': lines,
        }

    def _assert_schedule_capacity(self, schedule: Dict[str, Any],
                                  payloads: List[Dict[str, Any]]) -> None:
        promised = float(schedule.get('promised_qty') or 0)
        delivered = float(schedule.get('delivered_qty') or 0)
        remaining = promised - delivered
        used = float(tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(qty_requested), 0) AS used FROM %s '
            'WHERE schedule_line_id = ? AND superseded_by_line_id IS NULL '
            'AND status NOT IN (?, ?)' % FOL_TABLE,
            [schedule['id'], *FOL_RELEASING_STATUSES])[0].get('used') or 0)
        requested = sum(float(p.get('qty_requested') or 0) for p in payloads)
        if used + requested - remaining > ORCHESTRATION_QTY_EPS:
            raise FulfillmentOrchestrationError(
                '计划行额度不足：承诺 %s - 已交付 %s - 已占用 %s < 本次 %s'
                % (promised, delivered, used, requested),
                field_name='qty_requested',
                rule='FOL_SCHEDULE_OVER_ALLOCATED',
                details={'promised_qty': promised, 'delivered_qty': delivered,
                         'used_qty': used, 'requested_qty': requested})

    def _resolve_fulfillment_order_id(self, schedule: Dict[str, Any]) -> Any:
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE order_id = ? AND status NOT IN (?, ?) '
            'ORDER BY id LIMIT 1' % FO_TABLE,
            [schedule.get('order_id'), *FO_CLOSED_STATUSES])
        if rows:
            return rows[0]['id']
        from meta.services.fulfillment_order_service import (
            FulfillmentOrderService,
        )
        created = FulfillmentOrderService(self.ds).create_fulfillment_order(
            {'order_id': schedule.get('order_id')})
        return created['id']

    def _load_bundle_components(self, item_id: Any) -> List[Dict[str, Any]]:
        if _blank(item_id):
            return []
        structures = tenant_scoped_query(self.ds, 
            "SELECT id, bundle_fulfillment_policy, bundle_ship_mode "
            "FROM %s WHERE item_id = ? AND usage = 'sales' AND status = 'active' "
            'ORDER BY id DESC LIMIT 1' % ITEM_STRUCTURE_TABLE, [item_id])
        if not structures:
            return []
        structure = structures[0]
        rows = tenant_scoped_query(self.ds, 
            'SELECT component_item_id, qty_per, fixed_qty '
            'FROM %s WHERE structure_id = ? ORDER BY line_no, id'
            % ITEM_STRUCTURE_LINE_TABLE, [structure['id']])
        result = []
        for row in rows:
            result.append({
                'component_item_id': row.get('component_item_id'),
                'qty_per': row.get('qty_per'),
                'fixed_qty': row.get('fixed_qty'),
                'bundle_fulfillment_policy': structure.get(
                    'bundle_fulfillment_policy'),
                'bundle_ship_mode': structure.get('bundle_ship_mode'),
            })
        return result

    # ---------------- 派生规则 ----------------

    @staticmethod
    def _line_status(row: Dict[str, Any]) -> str:
        """§4.2：单行履约状态。"""
        if not row.get('active_cnt'):
            return FULFILL_NOT_STARTED if row.get('delivery_relevant', 1) \
                else FULFILL_NA
        if not row.get('done_cnt'):
            # §10.4：存在交付量但计划行未 completed（部分交付）→ partial
            if row.get('delivered_any'):
                return FULFILL_PARTIAL
            return FULFILL_NOT_STARTED
        if not row.get('pending_cnt'):
            return FULFILL_DONE
        return FULFILL_PARTIAL

    @staticmethod
    def _order_status(lines: List[Dict[str, Any]]) -> str:
        """§4.3：抬头履约状态。"""
        if not lines:
            return FULFILL_NOT_STARTED
        active = [x for x in lines if x.get('status') != LINE_STATUS_CANCELLED]
        if not active:
            return FULFILL_VOIDED
        done = sum(1 for x in active
                   if x.get('fulfillment_status') == FULFILL_DONE)
        pending = sum(1 for x in active
                      if x.get('fulfillment_status') in (FULFILL_NOT_STARTED,
                                                         FULFILL_PARTIAL))
        if not done and not pending:
            return FULFILL_NA
        if not done:
            return FULFILL_NOT_STARTED
        if not pending:
            return FULFILL_DONE
        return FULFILL_PARTIAL

    # ---------------- 查询 / 写入（可覆写，便于单测注入） ----------------

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, fulfillment_status FROM %s WHERE id = ?' % ORDER_TABLE,
            [order_id])
        return rows[0] if rows else None

    def _fetch_line_stats(self, where: str, params: list) -> List[Dict[str, Any]]:
        """单条 SQL 聚合每行的 delivery 计划行统计（禁止逐行查询）。"""
        sql = (
            'SELECT l.id, l.order_id, l.status, l.fulfillment_status, '
            '       COALESCE(t.delivery_relevant, 1) AS delivery_relevant, '
            '       COALESCE(SUM(CASE WHEN s.status = ? THEN 1 ELSE 0 END), 0) '
            '           AS done_cnt, '
            '       COALESCE(SUM(CASE WHEN s.status IN (?, ?) THEN 1 ELSE 0 END), 0) '
            '           AS pending_cnt, '
            '       COALESCE(SUM(CASE WHEN s.status <> ? THEN 1 ELSE 0 END), 0) '
            '           AS active_cnt, '
            '       COALESCE(MAX(CASE WHEN COALESCE(s.delivered_qty, 0) > 0 '
            '                    THEN 1 ELSE 0 END), 0) AS delivered_any '
            'FROM %s l '
            'LEFT JOIN %s t ON t.id = l.line_type_id '
            'LEFT JOIN %s s ON s.line_id = l.id AND s.schedule_kind = \'delivery\' '
            'WHERE %s '
            'GROUP BY l.id, l.order_id, l.status, l.fulfillment_status, '
            '         t.delivery_relevant'
            % (LINE_TABLE, TYPE_TABLE, SCHEDULE_TABLE, where)
        )
        args = [SCHEDULE_STATUS_COMPLETED, SCHEDULE_STATUS_PENDING[0],
                SCHEDULE_STATUS_PENDING[1], SCHEDULE_STATUS_CANCELLED]
        return tenant_scoped_query(self.ds, sql, args + list(params))

    def _count(self, sql: str, params: list) -> int:
        rows = tenant_scoped_query(self.ds, sql, params)
        try:
            return int((rows[0] or {}).get('n') or 0) if rows else 0
        except (TypeError, ValueError):
            return 0

    # ---------------- 陈旧判定（FR-011，只读） ----------------

    def _audit_ds(self):
        """审计表与业务表可能分库（APP_DB_ROUTING=1），取审计侧数据源。"""
        try:
            from meta.core.datasource import resolve_audit_data_source
            ds = resolve_audit_data_source(self.ds)
            return ds if ds is not None else self.ds
        except Exception as e:  # 路由模块不可用 → 回落业务库
            logger.debug('[fulfillment] 审计数据源解析失败，回落业务库: %s', e)
            return self.ds

    def _derived_at_map(self, table: str, ids: List[Any]) -> Dict[Any, Any]:
        """批量读 `fulfillment_derived_at`；缺列/缺表时返回空（整体降级）。"""
        result: Dict[Any, Any] = {}
        if not ids:
            return result
        keys = [_norm_id(x) for x in ids]
        for chunk in _chunks(keys, SQL_PARAM_CHUNK):
            sql = ('SELECT id, fulfillment_derived_at FROM %s WHERE id IN (%s)'
                   % (table, ','.join(['?'] * len(chunk))))
            try:
                rows = tenant_scoped_query(self.ds, sql, list(chunk))
            except Exception as e:
                logger.debug('[fulfillment] 读取 %s.fulfillment_derived_at 失败: %s',
                             table, e)
                return {}
            for row in rows or []:
                result[_norm_id(row.get('id'))] = row.get('fulfillment_derived_at')
        return result

    def _audit_watermarks(self, object_type: str, ids: List[Any],
                          parent: bool = False) -> Dict[Any, int]:
        """批量取审计变更水位（epoch 秒，任意 action 的最近一次）。

        `parent=True` 时按 `parent_object_type/parent_object_id` 归属取数
        （订单行 / 计划行的变更挂在订单名下）。热表 + 冷表合并取大。
        """
        if not ids:
            return {}
        id_col = 'parent_object_id' if parent else 'object_id'
        type_col = 'parent_object_type' if parent else 'object_type'
        ds = self._audit_ds()
        result: Dict[Any, int] = {}
        keys = [_norm_id(x) for x in ids]
        for table in (AUDIT_TABLE, AUDIT_ARCHIVE_TABLE):
            for chunk in _chunks(keys, SQL_PARAM_CHUNK):
                sql = (
                    "SELECT {id_col} AS oid, MAX(created_at) AS wm_text "
                    "FROM {table} WHERE {type_col} = ? AND {id_col} IN ({ph}) "
                    "GROUP BY {id_col}"
                ).format(id_col=id_col, table=table, type_col=type_col,
                         ph=','.join(['?'] * len(chunk)))
                sql, sql_params = apply_tenant_scope(
                    sql, [object_type] + list(chunk), table, data_source=ds)
                try:
                    rows = ds.query(sql, sql_params)
                except Exception as e:
                    logger.debug('[fulfillment] 审计水位不可用（%s）: %s', table, e)
                    continue
                for row in rows or []:
                    try:
                        oid = _norm_id(row.get('oid'))
                        wm = _local_time_epoch(row.get('wm_text'))
                        if wm is None:
                            continue
                    except (TypeError, ValueError, AttributeError):
                        continue
                    if wm > result.get(oid, 0):
                        result[oid] = wm
        return result

    def _schedule_ids_by_line(self, line_ids: List[Any]) -> Dict[Any, List[Any]]:
        """delivery 计划行 id 按订单行分组（只读；缺表返回空）。"""
        mapping: Dict[Any, List[Any]] = {}
        keys = [_norm_id(x) for x in line_ids]
        for chunk in _chunks(keys, SQL_PARAM_CHUNK):
            sql = ('SELECT id, line_id FROM %s WHERE line_id IN (%s) '
                   'AND schedule_kind = \'delivery\''
                   % (SCHEDULE_TABLE, ','.join(['?'] * len(chunk))))
            try:
                rows = tenant_scoped_query(self.ds, sql, list(chunk))
            except Exception as e:
                logger.debug('[fulfillment] 读取 delivery 计划行失败: %s', e)
                return {}
            for row in rows or []:
                mapping.setdefault(_norm_id(row.get('line_id')), []).append(
                    _norm_id(row.get('id')))
        return mapping

    def _detect_stale(self, order_ids: List[Any],
                      line_owner: Dict[Any, Any]) -> Dict[str, List[Dict[str, Any]]]:
        """陈旧判定：审计水位晚于 `fulfillment_derived_at` 即视为陈旧。

        水位 = 该对象及其子对象最近一次审计变更（任意 action）；
        订单取自身 + 其下订单行/计划行，订单行取自身 + 其 delivery 计划行。
        列/表缺失、查询异常一律降级为空 —— 不影响漂移巡检主体。
        """
        stale: Dict[str, List[Dict[str, Any]]] = {'lines': [], 'orders': []}
        oids = [_norm_id(x) for x in order_ids if not _blank(x)]
        if not oids:
            return stale
        try:
            order_derived = self._derived_at_map(ORDER_TABLE, oids)
            order_wm = self._audit_watermarks('sales_order', oids)
            child_wm = self._audit_watermarks('sales_order', oids, parent=True)
        except Exception as e:
            logger.debug('[fulfillment] 订单陈旧判定降级: %s', e)
            return stale

        for oid in oids:
            derived_epoch = _utc_epoch(order_derived.get(oid))
            if derived_epoch is None:
                continue
            wm = max(order_wm.get(oid, 0), child_wm.get(oid, 0))
            if wm > derived_epoch + STALE_TOLERANCE_SECONDS:
                stale['orders'].append({
                    'order_id': oid,
                    'derived_at': order_derived.get(oid),
                    'changed_at': _epoch_text(wm),
                })

        line_ids = [_norm_id(x) for x in line_owner]
        owner = {_norm_id(k): v for k, v in line_owner.items()}
        if not line_ids:
            return stale
        try:
            line_derived = self._derived_at_map(LINE_TABLE, line_ids)
            line_wm = self._audit_watermarks('sales_order_line', line_ids)
            sched_map = self._schedule_ids_by_line(line_ids)
        except Exception as e:
            logger.debug('[fulfillment] 行陈旧判定降级: %s', e)
            return stale

        all_sched_ids = [sid for ids in sched_map.values() for sid in ids]
        sched_wm = self._audit_watermarks(
            'sales_order_schedule', all_sched_ids) if all_sched_ids else {}

        for line_id in line_ids:
            derived_epoch = _utc_epoch(line_derived.get(line_id))
            if derived_epoch is None:
                continue
            wm = line_wm.get(line_id, 0)
            for sid in sched_map.get(line_id, []):
                wm = max(wm, sched_wm.get(sid, 0))
            if wm > derived_epoch + STALE_TOLERANCE_SECONDS:
                stale['lines'].append({
                    'line_id': line_id,
                    'order_id': owner.get(line_id),
                    'derived_at': line_derived.get(line_id),
                    'changed_at': _epoch_text(wm),
                })
        return stale
