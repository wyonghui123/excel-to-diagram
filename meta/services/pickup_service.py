# -*- coding: utf-8 -*-
"""提货服务 —— OMS 统一架构 T10 / T23：取号、备货、核销、到期回收。

依据: docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
      §6.7 提货与核销 / §2.9.7 动作矩阵（fulfillment_order.verify_pickup）

口径:
  · 提货单与履约单 1:1；pickup_code 走 E6 统一取号（document.numbering → PKU），
    服务内不拼号。
  · 核销流水落 fulfillment_pickup_lines（多次部分提货）；履约行 qty_fulfilled
    由流水 SUM 派生，不直接接受调用方传数量。
  · 幂等：同一 request_id 重放直接返回既有结果，不重复累计；已核销的提货单
    再提交（新 request_id）按「重复核销」拒绝。
  · 代提双因子：提货单登记了 authorized_pickup_name / phone 时，核销必须同时
    提供姓名与手机后四位并匹配。
  · 头状态派生（§6.2 H）：全部履约行核销后履约单才 completed；pickup.picked_up_at
    是首提时间只读投影，之后不再覆盖。
"""

import logging
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.change_event_emitter import ChangeEventEmitter
from meta.core.derived_rollup import RollupSpec
from meta.core.derived_rollup import recompute as rollup_recompute
from meta.core.fulfillment_qty_materializer import (
    MODE_APPLY,
    current_mode,
    recompute_line,
    shadow_compare,
)
from meta.core.fulfillment_source_profile import CHANNEL_BY_FULFILLMENT_TYPE
from meta.core.fulfillment_source_profile import FulfillmentProfileError
from meta.core.fulfillment_source_profile import resolve_profile
from meta.core.state_action import apply_state
from meta.core.transition_engine import select_transition
from meta.services.document_number_service import DocumentNumberService
from meta.core.bo_error import BoDomainError
from meta.core.guard_support import is_empty as _blank
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_scoped_query

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'fulfillment_pickup'
ORDER_OBJECT_TYPE = 'fulfillment_order'
LINE_OBJECT_TYPE = 'fulfillment_order_line'
PICKUPS_TABLE = 'fulfillment_pickups'
PICKUP_LINES_TABLE = 'fulfillment_pickup_lines'
ORDER_LINES_TABLE = 'fulfillment_order_lines'
ORDERS_TABLE = 'fulfillment_orders'

QTY_EPS = 1e-4
FULFILLED_STATES = frozenset({'fulfilled', 'delivered', 'picked_up'})
CANCELLED_STATES = frozenset({'cancelled'})
INITIAL_STATES = frozenset({'pending'})
PLANNED_STATES = frozenset({'allocated', 'released'})
#: [P2] 旧单没有 execution_channel 列，按 fulfillment_type 还原通道（定义在 profile 模块）


class PickupError(BoDomainError, ValueError):
    """提货守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 details: Optional[Dict[str, Any]] = None,
                 *, code: Optional[str] = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)


def _num(value: Any, field_name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise PickupError('数量必须是数字：%s' % value,
                          field_name=field_name, rule='PICKUP_QTY_INVALID')


def _phone_tail(value: Any) -> str:
    digits = re.sub(r'\D', '', str(value or ''))
    return digits[-4:] if len(digits) >= 4 else digits


def _qty_equal(left: float, right: float) -> bool:
    return abs(float(left) - float(right)) <= QTY_EPS


def _scoped_rows(ds: Any, sql: str, params=()) -> list:
    return list(tenant_scoped_query(ds, sql, params) or [])


class PickupService:
    """提货最小闭环：取号 / 备货完成 / 核销 / 到期回收 / 取消。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------ 取号 / 建单

    def ensure_pickup(self, order_id: Any, pickup_mode: str = 'in_store',
                      pickup_location_id: Any = None, ready_at: Any = None,
                      pickup_expires_at: Any = None,
                      authorized_pickup_name: Any = None,
                      authorized_pickup_phone: Any = None,
                      operator_id: Any = None) -> Dict[str, Any]:
        """为履约单创建或返回 1:1 提货单（pickup_code 统一取号）。

        `ready_at` 既是备货完成时间也是取号日期；未传时按当天取号。
        curbside / locker 允许 pickup_location_id 为空（提货点可为空门店地址）。
        """
        header = self._require_order(order_id)
        existing = self._find_pickup_by_order(header['id'])
        if existing:
            return existing

        date_value = str(ready_at or now_str())[:10]
        # 取号必须在事务外（NumberSequenceEngine 硬约束）
        pickup_code = DocumentNumberService(self.ds).allocate_for(
            OBJECT_TYPE, {'ready_at': date_value}, required=True)

        now = now_str()
        row = {
            'fulfillment_order_id': header['id'],
            'pickup_code': pickup_code,
            'pickup_mode': pickup_mode or 'in_store',
            'pickup_location_id': pickup_location_id,
            'authorized_pickup_name': authorized_pickup_name,
            'authorized_pickup_phone': authorized_pickup_phone,
            'ready_at': ready_at,
            'pickup_expires_at': pickup_expires_at,
            'status': 'pending',
            'created_at': now,
            'updated_at': now,
            'created_by': operator_id,
            'updated_by': operator_id,
        }
        pickup_id = self._insert(PICKUPS_TABLE, row)
        ChangeEventEmitter(self.ds, OBJECT_TYPE, logger_=logger).emit(
            pickup_id, 'created', {'status': (None, 'pending')})
        return self._require_pickup(pickup_id)

    # ------------------------------------------------------------ 状态迁移

    def mark_ready(self, pickup_id: Any, operator_id: Any = None) -> Dict[str, Any]:
        """备货完成：pending → ready，写入 ready_at（取号日期字段）。"""
        pickup = self._require_pickup(pickup_id)
        if pickup.get('status') == 'ready':
            return pickup
        self._assert_status(pickup, 'mark_ready')
        now = now_str()
        apply_state(
            self.ds, OBJECT_TYPE, PICKUPS_TABLE, 'mark_ready', pickup['id'],
            extra_fields={'ready_at': pickup.get('ready_at') or now,
                          'updated_by': operator_id},
            record=pickup)
        ChangeEventEmitter(self.ds, OBJECT_TYPE, logger_=logger).emit(
            pickup['id'], 'mark_ready', {'status': ('pending', 'ready')})
        return self._require_pickup(pickup['id'])

    def expire(self, pickup_id: Any, operator_id: Any = None) -> Dict[str, Any]:
        """到期回收：pending / ready → expired。"""
        pickup = self._require_pickup(pickup_id)
        self._assert_status(pickup, 'expire')
        return self._simple_transition(pickup, 'expire', operator_id)

    def cancel(self, pickup_id: Any, operator_id: Any = None) -> Dict[str, Any]:
        """取消提货：pending / ready → cancelled。"""
        pickup = self._require_pickup(pickup_id)
        self._assert_status(pickup, 'cancel')
        return self._simple_transition(pickup, 'cancel', operator_id)

    # ------------------------------------------------------------ 核销

    def confirm_pickup(self, order_id: Any, request_id: Any,
                       lines: Iterable[Dict[str, Any]],
                       pickup_code: Any = None,
                       verify_name: Any = None,
                       verify_phone_tail: Any = None,
                       operator_id: Any = None,
                       picked_at: Any = None) -> Dict[str, Any]:
        """核销提货（支持多次部分提货，幂等）。

        `lines`: `[{fulfillment_line_id, qty_picked}]`；同一 request_id 重放直接
        返回既有结果；提货单已完成后再核销按重复核销拒绝。
        """
        header = self._require_order(order_id, allow_closed=True)
        pickup = self._find_pickup_by_order(header['id'])
        if not pickup:
            raise PickupError('履约单尚未生成提货单',
                              field_name='fulfillment_order_id',
                              rule='PICKUP_NOT_FOUND')
        if pickup.get('status') == 'completed':
            raise PickupError('提货单已核销，不能重复核销',
                              field_name='pickup_code',
                              rule='PICKUP_ALREADY_CONFIRMED')
        if str(header.get('status')) in ('completed', 'cancelled'):
            raise PickupError('履约单已结束，不能提货',
                              field_name='fulfillment_order_id',
                              rule='PICKUP_ORDER_CLOSED')
        self._assert_status(pickup, 'confirm_pickup')

        if not _blank(pickup_code) and str(pickup_code) != str(pickup.get('pickup_code')):
            raise PickupError('提货码不匹配', field_name='pickup_code',
                              rule='PICKUP_CODE_MISMATCH')
        self._assert_authorized_factor(pickup, verify_name, verify_phone_tail)

        # 幂等键默认取 pickup_code（§2.9.7）；多次部分提货由调用方传 request_id 区分
        effective_request = request_id if not _blank(request_id) else pickup.get('pickup_code')
        parsed = self._parse_lines(lines)
        keys = [self._idempotency_key(effective_request, item['line_id'])
                for item in parsed]
        replay = self._find_replay(pickup['id'], keys)
        if replay:
            # 重放先于余量校验：首次已把数量计入 qty_fulfilled，再校验会误报超量
            return self._snapshot(header['id'], pickle=replay, idempotent=True)
        items = self._validate_items(header['id'], parsed)
        apply_mode = current_mode() == MODE_APPLY

        now = picked_at or now_str()
        emitter = ChangeEventEmitter(self.ds, OBJECT_TYPE, logger_=logger)
        with self.ds.transaction():
            for item, key in zip(items, keys):
                seq = self._next_seq(pickup['id'], item['line_id'])
                self._insert(PICKUP_LINES_TABLE, {
                    'fulfillment_pickup_id': pickup['id'],
                    'fulfillment_line_id': item['line_id'],
                    'seq': seq,
                    'qty_picked': item['qty'],
                    'picked_at': now,
                    'operator_id': operator_id,
                    'idempotency_key': key,
                    'created_at': now,
                    'created_by': operator_id,
                })
                total = self._sum_picked(pickup['id'], item['line_id'])
                self._update_line_fulfilled(item['line_id'], total, now,
                                            write_qty=not apply_mode)
                if apply_mode:
                    # apply 期：数量唯一写入口是物化器，同事务内回写
                    recompute_line(self.ds, item['line_id'],
                                   reason='pickup_confirm', write=True)
            self._refresh_pickup_after_confirm(pickup, now, operator_id)
            self._derive_order_status(header['id'])

        # P1 影子期：旧写路径已回写 qty_fulfilled，这里只读重算对账、不写库；
        # apply 期数量已由物化器回写，无需再比对。
        if not apply_mode:
            shadow_compare(self.ds, [item['line_id'] for item in items],
                           reason='pickup_confirm')

        for item, key in zip(items, keys):
            emitter.emit(item['line_id'], 'pickup_confirmed',
                         {'qty_picked': (None, item['qty']),
                          'idempotency_key': (None, key)})
        return self._snapshot(header['id'], idempotent=False)

    # ------------------------------------------------------------ 内部：校验

    def _require_order(self, order_id: Any,
                       allow_closed: bool = False) -> Dict[str, Any]:
        rows = _scoped_rows(self.ds, 
            'SELECT id, fulfillment_no, status FROM %s WHERE id = ?' % ORDERS_TABLE,
            [order_id])
        if not rows:
            raise PickupError('履约单不存在', field_name='fulfillment_order_id',
                              rule='PICKUP_ORDER_NOT_FOUND')
        header = rows[0]
        if not allow_closed and str(header.get('status')) in ('completed', 'cancelled'):
            raise PickupError('履约单已结束，不能提货',
                              field_name='fulfillment_order_id',
                              rule='PICKUP_ORDER_CLOSED')
        return header

    def _require_pickup(self, pickup_id: Any) -> Dict[str, Any]:
        rows = _scoped_rows(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % PICKUPS_TABLE, [pickup_id])
        if not rows:
            raise PickupError('提货单不存在', field_name='id', rule='PICKUP_NOT_FOUND')
        return rows[0]

    def _find_pickup_by_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        rows = _scoped_rows(self.ds, 
            'SELECT * FROM %s WHERE fulfillment_order_id = ? ORDER BY id' % PICKUPS_TABLE,
            [order_id])
        return rows[0] if rows else None

    @staticmethod
    def _assert_status(pickup: Dict[str, Any], action: str) -> None:
        """[P2] 前置断言：动作是否可用以 YAML transitions 为唯一真源，本方法不写状态。"""
        if select_transition(OBJECT_TYPE, pickup.get('status'), action, pickup) is None:
            raise PickupError(
                '当前提货单状态不允许 %s：%s' % (action, pickup.get('status')),
                field_name='status', rule='PICKUP_STATE_INVALID')

    @staticmethod
    def _assert_authorized_factor(pickup: Dict[str, Any], verify_name: Any,
                                  verify_phone_tail: Any) -> None:
        authorized_name = pickup.get('authorized_pickup_name')
        authorized_phone = pickup.get('authorized_pickup_phone')
        if _blank(authorized_name) and _blank(authorized_phone):
            return
        if _blank(verify_name) or _blank(verify_phone_tail):
            raise PickupError('代提需同时提供姓名与手机后四位（双因子）',
                              field_name='verify_name',
                              rule='PICKUP_AUTH_FACTOR_REQUIRED')
        if str(verify_name).strip() != str(authorized_name or '').strip() or \
                _phone_tail(verify_phone_tail) != _phone_tail(authorized_phone):
            raise PickupError('代提人信息不匹配',
                              field_name='verify_name',
                              rule='PICKUP_AUTH_FACTOR_MISMATCH')

    def _parse_lines(self, lines: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """解析幂等键所需的行标识与数量（不做余量校验，重放可跳过）。"""
        payloads = list(lines or [])
        if not payloads:
            raise PickupError('至少需要一条核销行', field_name='lines',
                              rule='PICKUP_LINES_REQUIRED')
        parsed: List[Dict[str, Any]] = []
        for payload in payloads:
            line_id = payload.get('fulfillment_line_id', payload.get('line_id'))
            if _blank(line_id):
                raise PickupError('缺少 fulfillment_line_id',
                                  field_name='fulfillment_line_id',
                                  rule='PICKUP_LINE_REQUIRED')
            qty = _num(payload.get('qty_picked', payload.get('qty')), 'qty_picked')
            if qty <= 0:
                raise PickupError('核销数量必须大于 0', field_name='qty_picked',
                                  rule='PICKUP_QTY_INVALID')
            parsed.append({'line_id': line_id, 'qty': qty})
        return parsed

    def _validate_items(self, order_id: Any,
                        parsed: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        prepared: List[Dict[str, Any]] = []
        requested: Dict[Any, float] = {}
        for item in parsed:
            line_id, qty = item['line_id'], item['qty']
            line = self._require_line(line_id)
            if int(line.get('fulfillment_order_id') or 0) != int(order_id):
                raise PickupError('履约行不属于该履约单',
                                  field_name='fulfillment_line_id',
                                  rule='PICKUP_LINE_MISMATCH')
            if line.get('superseded_by_line_id'):
                raise PickupError('履约行已被取代，不能核销',
                                  field_name='fulfillment_line_id',
                                  rule='PICKUP_LINE_SUPERSEDED')
            requested[line_id] = requested.get(line_id, 0.0) + qty
            prepared.append({'line_id': line_id, 'line': line, 'qty': qty})
        for line_id, qty in requested.items():
            line = next(item['line'] for item in prepared if item['line_id'] == line_id)
            self._assert_remaining(line, qty)
        return prepared

    @staticmethod
    def _assert_remaining(line: Dict[str, Any], extra_qty: float) -> None:
        requested = float(line.get('qty_requested') or 0)
        cancelled = float(line.get('qty_cancelled') or 0)
        fulfilled = float(line.get('qty_fulfilled') or 0)
        remaining = requested - cancelled - fulfilled
        if remaining <= QTY_EPS:
            raise PickupError('履约行已全部核销', field_name='qty_picked',
                              rule='PICKUP_LINE_DONE')
        if extra_qty - remaining > QTY_EPS:
            raise PickupError(
                '核销数量超过未核销量（剩余 %s）' % remaining,
                field_name='qty_picked', rule='PICKUP_QTY_EXCEEDED',
                details={'remaining': remaining, 'requested': extra_qty})

    def _require_line(self, line_id: Any) -> Dict[str, Any]:
        rows = _scoped_rows(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % ORDER_LINES_TABLE, [line_id])
        if not rows:
            raise PickupError('履约行不存在', field_name='fulfillment_line_id',
                              rule='PICKUP_LINE_NOT_FOUND')
        return rows[0]

    # ------------------------------------------------------------ 内部：幂等

    @staticmethod
    def _idempotency_key(request_id: Any, line_id: Any) -> str:
        if _blank(request_id):
            raise PickupError('缺少 request_id（幂等键）', field_name='request_id',
                              rule='PICKUP_REQUEST_ID_REQUIRED')
        return '%s:%s' % (str(request_id).strip(), line_id)

    def _find_replay(self, pickup_id: Any, keys: List[str]) -> List[Dict[str, Any]]:
        if not keys:
            return []
        placeholders = ', '.join('?' * len(keys))
        rows = _scoped_rows(self.ds, 
            'SELECT * FROM %s WHERE fulfillment_pickup_id = ? '
            'AND idempotency_key IN (%s)' % (PICKUP_LINES_TABLE, placeholders),
            [pickup_id] + keys)
        return rows

    # ------------------------------------------------------------ 内部：写库

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        return int(self.ds.insert(table, row) or 0)

    def _simple_transition(self, pickup: Dict[str, Any], action: str,
                           operator_id: Any) -> Dict[str, Any]:
        apply_state(
            self.ds, OBJECT_TYPE, PICKUPS_TABLE, action, pickup['id'],
            extra_fields={'updated_by': operator_id}, record=pickup)
        updated = self._require_pickup(pickup['id'])
        ChangeEventEmitter(self.ds, OBJECT_TYPE, logger_=logger).emit(
            pickup['id'], action,
            {'status': (pickup.get('status'), updated.get('status'))})
        return updated

    def _next_seq(self, pickup_id: Any, line_id: Any) -> int:
        rows = _scoped_rows(self.ds, 
            'SELECT COALESCE(MAX(seq), 0) AS seq FROM %s '
            'WHERE fulfillment_pickup_id = ? AND fulfillment_line_id = ?'
            % PICKUP_LINES_TABLE, [pickup_id, line_id])
        return int(rows[0]['seq'] or 0) + 1 if rows else 1

    def _sum_picked(self, pickup_id: Any, line_id: Any) -> float:
        rows = _scoped_rows(self.ds, 
            'SELECT COALESCE(SUM(qty_picked), 0) AS picked FROM %s '
            'WHERE fulfillment_pickup_id = ? AND fulfillment_line_id = ?'
            % PICKUP_LINES_TABLE, [pickup_id, line_id])
        return float(rows[0]['picked'] or 0) if rows else 0.0

    def _update_line_fulfilled(self, line_id: Any, total: float,
                               now: str, write_qty: bool = True) -> None:
        """核销后把流水汇总写回履约行；状态迁移走 YAML transitions（§6.2 D）。

        部分核销 → partially_fulfilled（partial），全部核销 → fulfilled（complete）；
        数量口径仍以流水 SUM 为准，不经状态机累加。
        `write_qty=False`（apply 模式）时数量由物化器统一回写，这里只推状态。
        """
        line = self._require_line(line_id)
        requested = float(line.get('qty_requested') or 0)
        cancelled = float(line.get('qty_cancelled') or 0)
        open_qty = requested - cancelled
        fields = {'picked_up_at': line.get('picked_up_at') or now}
        if write_qty:
            fields['qty_fulfilled'] = total
        if _qty_equal(total, open_qty) or total > open_qty:
            action, target = 'complete', 'fulfilled'
        elif total > QTY_EPS:
            action, target = 'partial', 'partially_fulfilled'
        else:
            action, target = None, None
        if action and str(line.get('status')) != target:
            # [P2] 提货通道上下文：complete 仅在 pickup / acceptance 通道可用
            apply_state(
                self.ds, LINE_OBJECT_TYPE, ORDER_LINES_TABLE, action, line['id'],
                extra_fields=fields,
                record=dict(line, execution_channel='pickup'),
                error_factory=lambda exc: PickupError(
                    '履约行当前状态不允许核销：%s' % line.get('status'),
                    field_name='fulfillment_line_id',
                    rule='PICKUP_LINE_STATE_INVALID',
                    details={'status': line.get('status'), 'action': action}))
        else:
            fields['updated_at'] = now
            self.ds.update(ORDER_LINES_TABLE, line['id'], fields)

    def _refresh_pickup_after_confirm(self, pickup: Dict[str, Any], now: str,
                                      operator_id: Any) -> None:
        done = self._order_all_fulfilled(pickup['fulfillment_order_id'])
        fields = {
            'picked_up_at': pickup.get('picked_up_at') or now,
            'pickup_operator_id': pickup.get('pickup_operator_id') or operator_id,
            'updated_by': operator_id,
        }
        if done:
            apply_state(
                self.ds, OBJECT_TYPE, PICKUPS_TABLE, 'confirm_pickup',
                pickup['id'], extra_fields=fields, record=pickup)
        else:
            fields['updated_at'] = now
            self.ds.update(PICKUPS_TABLE, pickup['id'], fields)

    def _rollup_spec(self) -> RollupSpec:
        """履约单头状态派生规格（CAP-29）：行事实只读，头状态单一回写点。"""
        return RollupSpec(
            header_table=ORDERS_TABLE,
            line_table=ORDER_LINES_TABLE,
            parent_field='fulfillment_order_id',
            status_field='status',
            # 行状态由核销迁移维护，这里只派生抬头，不回写行
            line_status_field=None,
            line_derived_at_field=None,
            derived_at_field='fulfillment_derived_at',
            line_filter='superseded_by_line_id IS NULL',
            derive_header=lambda header, lines: self._derive_header_status(header, lines),
        )

    def _completion_basis(self, header: Dict[str, Any]) -> str:
        """[P2] 完成口径由来源配置决定；旧单（无来源/通道）沿用 fulfilled_qty。

        建单侧的配置缺失由 fulfillment_source_profile.resolve_profile fail-closed
        拦截；这里只做派生，配置不可用时不阻断在途履约单，降级为数量/状态口径。
        """
        source_type = str(header.get('source_object_type') or '').strip()
        if not source_type and not _blank(header.get('order_id')):
            source_type = 'sales_order'
        if not source_type:
            return 'fulfilled_qty'
        channel = str(header.get('execution_channel') or '').strip()
        if not channel:
            channel = CHANNEL_BY_FULFILLMENT_TYPE.get(
                str(header.get('fulfillment_type') or '').strip(), '')
        if not channel:
            return 'fulfilled_qty'
        try:
            profile = resolve_profile(
                self.ds, source_type, channel,
                profile_key=header.get('source_profile_key') or None)
        except FulfillmentProfileError as exc:
            logger.warning('履约来源配置不可用 order=%s，完成口径沿用 fulfilled_qty：%s',
                           header.get('id'), exc)
            return 'fulfilled_qty'
        return str(profile.get('completion_basis') or 'fulfilled_qty')

    @staticmethod
    def _qty_closed(lines: List[Dict[str, Any]]) -> bool:
        """验收口径：未取消行的已履约数量是否已覆盖应履约数量。"""
        active = [row for row in lines
                  if str(row.get('status')) not in CANCELLED_STATES]
        if not active:
            return True
        for row in active:
            requested = float(row.get('qty_requested') or 0)
            cancelled = float(row.get('qty_cancelled') or 0)
            fulfilled = float(row.get('qty_fulfilled') or 0)
            if fulfilled + cancelled < requested - QTY_EPS:
                return False
        return True

    def _derive_header_status(self, header: Dict[str, Any],
                              lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        """§6.2 H：头状态只由未取代行状态派生，不单独写入。

        [P2] 完成口径参数化：accepted_qty 来源还需数量闭合，避免行状态先行而
        验收数量未齐就置 completed。
        """
        statuses = [str(row.get('status')) for row in lines]
        if not statuses:
            return {}
        if all(state in FULFILLED_STATES for state in statuses):
            if self._completion_basis(header) == 'accepted_qty' \
                    and not self._qty_closed(lines):
                derived = 'in_progress'
            else:
                derived = 'completed'
        elif any(state == 'rejected' for state in statuses):
            derived = 'exception'
        elif all(state in CANCELLED_STATES for state in statuses):
            derived = 'cancelled'
        elif all(state in INITIAL_STATES for state in statuses):
            derived = 'draft'
        elif all(state in PLANNED_STATES for state in statuses):
            derived = 'planned'
        else:
            derived = 'in_progress'
        return {'status': derived}

    def _derive_order_status(self, order_id: Any) -> None:
        before = self._order_status(order_id)
        updates = rollup_recompute(self.ds, self._rollup_spec(), order_id)
        if not updates:
            return
        after = updates.get('status')
        if after and after != before:
            ChangeEventEmitter(self.ds, ORDER_OBJECT_TYPE, logger_=logger).emit(
                order_id, 'state_changed', {'status': (before, after)})

    def _order_status(self, order_id: Any) -> Any:
        rows = _scoped_rows(self.ds, 
            'SELECT status FROM %s WHERE id = ?' % ORDERS_TABLE, [order_id])
        return rows[0].get('status') if rows else None

    def _order_all_fulfilled(self, order_id: Any) -> bool:
        rows = _scoped_rows(self.ds, 
            'SELECT status FROM %s WHERE fulfillment_order_id = ? '
            'AND superseded_by_line_id IS NULL' % ORDER_LINES_TABLE, [order_id])
        statuses = [str(row.get('status')) for row in rows]
        return bool(statuses) and all(state in FULFILLED_STATES for state in statuses)

    def _snapshot(self, order_id: Any, pickle: Optional[List[Dict[str, Any]]] = None,
                  idempotent: bool = False) -> Dict[str, Any]:
        pickup = self._find_pickup_by_order(order_id) or {}
        lines = _scoped_rows(self.ds, 
            'SELECT id, fulfillment_line_id, seq, qty_picked, picked_at, '
            'idempotency_key FROM %s WHERE fulfillment_pickup_id = ? ORDER BY id'
            % PICKUP_LINES_TABLE, [pickup.get('id')])
        order_lines = _scoped_rows(self.ds, 
            'SELECT id, qty_requested, qty_fulfilled, status FROM %s '
            'WHERE fulfillment_order_id = ? AND superseded_by_line_id IS NULL'
            % ORDER_LINES_TABLE, [order_id])
        header = _scoped_rows(self.ds, 
            'SELECT id, status FROM %s WHERE id = ?' % ORDERS_TABLE, [order_id])
        return {
            'pickup_id': pickup.get('id'),
            'pickup_status': pickup.get('status'),
            'pickup_code': pickup.get('pickup_code'),
            'picked_up_at': pickup.get('picked_up_at'),
            'order_status': header[0].get('status') if header else None,
            'lines': order_lines,
            'pickup_lines': pickle if pickle is not None else lines,
            'idempotent': idempotent,
        }