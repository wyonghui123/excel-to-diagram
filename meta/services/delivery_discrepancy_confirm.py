# -*- coding: utf-8 -*-
"""[K7b 2026-11-20] 签收确认 → 差异开案（T14 交付侧接入 Case 内核）。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §11.4 / §11.5
docs/specs/spec-delivery-t14-disposition-2026-11-19/spec.md §4.5

口径:
- 只处理 inbound 交付；`rejected_qty` 超出容差才开 `DELIVERY_DISCREPANCY` 案。
- 取号必须在业务事务外（`NumberSequenceEngine` 拒绝事务内取号）。
- 同一交付行已有未结案时复用 case_id，不重复开案。
- 函数自管事务：外层已在事务内时不 begin / commit。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional

from meta.core.delivery.lifecycle import DeliveryTypeConfig
from meta.core.number_sequence_engine import NumberSequenceEngine
from meta.core.tenant_context import current_tenant_id
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.case_service import CaseService

DLV_NOT_FOUND = 'DLV_NOT_FOUND'
DLV_DISCREPANCY_INVALID = 'DLV_DISCREPANCY_INVALID'
DLV_LINE_NOT_FOUND = 'DLV_LINE_NOT_FOUND'

CASE_TYPE_CODE = 'DELIVERY_DISCREPANCY'
CASE_REASON_DEFAULT = 'OTHER'
OPEN_CASE_STATUSES = ('closed', 'cancelled')


class DeliveryDiscrepancyError(Exception):
    """签收差异接入失败（携带 `DLV_*` / 业务错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


def _now() -> str:
    return datetime.now().isoformat(sep=' ', timespec='seconds')


def _tenant_id() -> int:
    return int(current_tenant_id() or 1)


def _first_row(data_source: Any, sql: str, params: list) -> Optional[Dict[str, Any]]:
    rows = data_source.query(sql, params)
    return rows[0] if rows else None


def _number_of(value: Any, default: float = 0.0) -> float:
    if value in (None, ''):
        return default
    return float(value)


def _load_delivery(data_source: Any, delivery_id: Any,
                   tenant_id: int) -> Optional[Dict[str, Any]]:
    return _first_row(
        data_source,
        'SELECT * FROM deliveries WHERE id = ? AND tenant_id = ?',
        [delivery_id, tenant_id])


def _load_lines(data_source: Any, delivery_id: Any) -> List[Dict[str, Any]]:
    return data_source.query(
        'SELECT * FROM delivery_lines WHERE delivery_id = ? ORDER BY line_no, id',
        [delivery_id])


def _load_type_config(data_source: Any, delivery: Mapping[str, Any]):
    type_id = delivery.get('document_type_id')
    if type_id in (None, ''):
        return DeliveryTypeConfig()
    row = _first_row(
        data_source, 'SELECT * FROM type_definitions WHERE id = ?', [type_id])
    return DeliveryTypeConfig.from_row(row)


def _existing_case_id(data_source: Any, line_id: Any, tenant_id: int) -> Optional[int]:
    row = _first_row(
        data_source,
        "SELECT id FROM cases WHERE tenant_id = ? "
        "AND source_object_type = 'delivery_line' AND source_object_id = ? "
        "AND status NOT IN (?, ?) ORDER BY id LIMIT 1",
        [tenant_id, str(line_id), OPEN_CASE_STATUSES[0], OPEN_CASE_STATUSES[1]])
    return int(row.get('id')) if row else None


def _sequence_config(data_source: Any, tenant_id: int) -> Dict[str, Any]:
    type_row = _first_row(
        data_source,
        'SELECT * FROM case_types WHERE code = ? AND tenant_id = ?',
        [CASE_TYPE_CODE, tenant_id])
    sequence_id = (type_row or {}).get('number_sequence_id')
    if sequence_id not in (None, ''):
        rows = data_source.query(
            'SELECT * FROM number_sequences WHERE id = ? AND status = ? '
            'AND tenant_id = ?',
            [sequence_id, 'active', tenant_id])
    else:
        rows = data_source.query(
            'SELECT * FROM number_sequences WHERE code = ? AND status = ? '
            'AND tenant_id = ?',
            ['CASE_NO', 'active', tenant_id])
    if not rows:
        raise DeliveryDiscrepancyError(
            DLV_DISCREPANCY_INVALID,
            '类型 {0} 未配置可用的编号序列（number_sequence_id / CASE_NO）'.format(
                CASE_TYPE_CODE))
    row = rows[0]
    return {
        'code': row.get('code'),
        'pattern': row.get('pattern'),
        'start_value': row.get('start_value') or 1,
        'on_exhaust': row.get('on_exhaust') or 'error',
        'date_field': row.get('date_field') or 'detected_date',
        'scope_fields': row.get('scope_fields'),
    }


def _prepare_line_inputs(data_source: Any, delivery_id: Any,
                         lines: Optional[Iterable[Mapping[str, Any]]],
                         db_lines: Mapping[Any, Mapping[str, Any]]):
    """归一每行输入，返回 [{line_id, arrived_qty, rejected_qty, variance_reason}]。"""
    items: List[Dict[str, Any]] = []
    if lines is None:
        for line in db_lines.values():
            items.append({
                'line_id': line.get('id'),
                'arrived_qty': _number_of(line.get('arrived_qty')),
                'rejected_qty': None,
                'variance_reason': line.get('variance_reason'),
            })
        return items

    for raw in lines:
        line_id = (raw or {}).get('line_id')
        db_line = db_lines.get(line_id)
        if db_line is None:
            raise DeliveryDiscrepancyError(
                DLV_LINE_NOT_FOUND,
                '交付行不属于该交付: line_id={0!r} delivery_id={1!r}'.format(
                    line_id, delivery_id))
        arrived = raw.get('arrived_qty')
        if arrived is None:
            arrived = _number_of(db_line.get('arrived_qty'))
        rejected = raw.get('rejected_qty')
        items.append({
            'line_id': line_id,
            'arrived_qty': _number_of(arrived),
            'rejected_qty': None if rejected is None else max(_number_of(rejected), 0.0),
            'variance_reason': raw.get('variance_reason')
            or db_line.get('variance_reason'),
        })
    return items


def confirm_received(data_source: Any, delivery_id: Any,
                     lines: Optional[Iterable[Mapping[str, Any]]] = None,
                     actor: str = '', case_service: Any = None) -> Dict[str, Any]:
    """确认签收：更新实收/拒收，按容差为超差行开 `DELIVERY_DISCREPANCY` 案。"""
    tenant_id = _tenant_id()
    delivery = _load_delivery(data_source, delivery_id, tenant_id)
    if not delivery:
        raise DeliveryDiscrepancyError(
            DLV_NOT_FOUND, '交付不存在: id={0!r}'.format(delivery_id))
    if str(delivery.get('direction') or '') != 'inbound':
        raise DeliveryDiscrepancyError(
            DLV_DISCREPANCY_INVALID,
            '仅 inbound 交付支持签收差异，实际 {0!r}'.format(
                delivery.get('direction')))

    db_lines = {line.get('id'): line
                for line in _load_lines(data_source, delivery_id)}
    items = _prepare_line_inputs(data_source, delivery_id, lines, db_lines)
    cfg = _load_type_config(data_source, delivery)

    prepared: List[Dict[str, Any]] = []
    for item in items:
        line = db_lines[item['line_id']]
        planned = _number_of(line.get('planned_qty'))
        rejected = item['rejected_qty']
        if rejected is None:
            rejected = max(planned - item['arrived_qty'], 0.0)
        threshold = cfg.tolerance_qty + planned * cfg.tolerance_pct / 100.0
        prepared.append({
            'line_id': item['line_id'],
            'arrived_qty': item['arrived_qty'],
            'rejected_qty': rejected,
            'variance_reason': item['variance_reason'],
            'needs_case': rejected > 0 and rejected > threshold,
            'case_id': None,
        })

    # 去重：同一交付行已有未结案 → 复用，不再取号
    for item in prepared:
        if item['needs_case']:
            item['case_id'] = _existing_case_id(
                data_source, item['line_id'], tenant_id)

    new_items = [item for item in prepared
                 if item['needs_case'] and item['case_id'] is None]

    # 取号必须在事务外（引擎拒绝事务内取号）
    numbers: Dict[Any, str] = {}
    now = _now()
    if new_items:
        sequence_cfg = _sequence_config(data_source, tenant_id)
        engine = NumberSequenceEngine(data_source)
        for item in new_items:
            numbers[item['line_id']] = engine.allocate(
                sequence_cfg, date_values={'detected_date': datetime.now()})

    owns_tx = not getattr(data_source, 'in_transaction', False)
    if owns_tx:
        data_source.begin_transaction()
    try:
        for item in prepared:
            data_source.execute(
                'UPDATE delivery_lines SET arrived_qty = ?, rejected_qty = ?, '
                'variance_reason = ?, updated_at = ? WHERE id = ?',
                [item['arrived_qty'], item['rejected_qty'],
                 item['variance_reason'], now, item['line_id']])

        delivery_row = _first_row(
            data_source, 'SELECT status FROM deliveries WHERE id = ?',
            [delivery_id])
        try:
            # [P3-2b] 表头状态写入走 CAS（声明 released/shipped → arrived）
            TransitionService(data_source, 'delivery', 'deliveries').apply(
                'confirm_received', delivery_id,
                from_state=str((delivery_row or {}).get('status') or ''),
                to_state='arrived', extra_sets={'arrived_at': now})
        except TransitionConflict as error:
            raise DeliveryDiscrepancyError(
                'DELIVERY_STATE_INVALID',
                '交付单状态已变化，无法确认收货：%s' % error) from error

        if new_items:
            service = case_service or CaseService(data_source)
            for item in new_items:
                line = db_lines[item['line_id']]
                payload = {
                    'case_type_code': CASE_TYPE_CODE,
                    'case_no': numbers.get(item['line_id']),
                    'source_object_type': 'delivery_line',
                    'source_object_id': str(item['line_id']),
                    'source_doc_no': delivery.get('delivery_no'),
                    'reason_code': item['variance_reason']
                    or line.get('rejection_reason_code')
                    or CASE_REASON_DEFAULT,
                    'severity': 'major',
                    'liability_party_type': 'supplier',
                    'currency': delivery.get('currency'),
                    'org_id': delivery.get('org_id'),
                    'project_id': delivery.get('project_id'),
                    'title': '签收差异 {0} 行 {1}'.format(
                        delivery.get('delivery_no'), line.get('line_no')),
                    'detected_at': now,
                    'lines': [{
                        'line_no': 1,
                        'source_line_type': 'delivery_line',
                        'source_line_id': str(item['line_id']),
                        'item_id': line.get('item_id'),
                        'uom_id': line.get('uom_id'),
                        'qty_affected': item['rejected_qty'],
                        'batch_key': '',
                    }],
                }
                opened = service.open_case(payload, actor=actor, commit=False)
                item['case_id'] = opened.get('id')

        if owns_tx:
            data_source.commit()
    except Exception:
        if owns_tx and data_source.in_transaction:
            data_source.rollback()
        raise

    case_ids = [item['case_id'] for item in prepared
                if item['needs_case'] and item['case_id'] is not None]
    return {
        'status': 'arrived',
        'case_ids': case_ids,
        'pending_decision': any(item['needs_case'] for item in prepared)
        and cfg.backorder_policy == 'ask',
        'lines': [{
            'line_id': item['line_id'],
            'rejected_qty': item['rejected_qty'],
            'variance_reason': item['variance_reason'],
            'case_id': item['case_id'],
        } for item in prepared],
    }
