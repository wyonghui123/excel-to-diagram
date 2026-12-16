# -*- coding: utf-8 -*-
"""履约行服务 —— OMS 统一架构 SP2：拆行 / 状态推进 / 数量不变式。

依据: docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
      §6.2 字段契约 / §2.9.7 单一事实 / §2.9.8 元数据驱动

口径:
  · 一条销售订单行可拆成 1..N 条履约行；拆行只拆履约行，**不回写订单行数量**。
  · 单节点约束：一条履约行只有一个 location_id；多地点必须拆行。
  · 状态迁移只读 YAML `transitions:`（transition_engine），服务层不另维护流转表。
  · 数量写入：qty_allocated / qty_shipped / qty_fulfilled / qty_cancelled 只由本服务
    对应动作推进；qty_open 为派生量，不落库。
"""

import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.change_event_emitter import ChangeEventEmitter
from meta.core.fulfillment_qty_materializer import shadow_compare
from meta.core.fulfillment_source_profile import (
    CHANNEL_BY_FULFILLMENT_TYPE,
    SALES_LINE_SOURCE_TYPE,
    SOURCE_LINE_OBJECT_TYPES,
    is_sales_line_source,
)
from meta.core.sql_columns import existing_columns, filter_columns
from meta.core.transition_engine import select_transition
from meta.core.bo_error import BoDomainError
from meta.core.guard_support import is_empty as _blank
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'fulfillment_order_line'
LINES_TABLE = 'fulfillment_order_lines'
ORDERS_TABLE = 'fulfillment_orders'
SALES_ORDER_LINES_TABLE = 'sales_order_lines'

STATUS_PENDING = 'pending'
TERMINAL_STATES = frozenset({'fulfilled', 'cancelled', 'rejected'})
#: 拆行只允许发生在尚未执行（未拣货/未发运）的行上
SPLITTABLE_STATES = frozenset({'pending', 'allocated', 'released'})
#: 父履约单处于这些状态时不允许再建行
CLOSED_HEADER_STATES = frozenset({'completed', 'cancelled'})

QTY_EPS = 1e-4

#: 物化器接管的数量字段（仅这些字段变动时触发影子比对）
MATERIALIZED_QTY_FIELDS = frozenset({'qty_shipped', 'qty_fulfilled'})


class FulfillmentOrderLineError(BoDomainError, ValueError):
    """履约行守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 details: Optional[Dict[str, Any]] = None,
                 *, code: Optional[str] = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)


def _num(value: Any, field_name: str, rule: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise FulfillmentOrderLineError(
            '数量必须是数字：%s' % value, field_name=field_name, rule=rule)


class FulfillmentOrderLineService:
    """履约行最小闭环：建行 / 拆行 / 状态推进。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------ 建行

    def create_lines(self, fulfillment_order_id: Any,
                     lines: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """为履约单批量建行。

        每行必填 `order_line_id`、`qty_requested`；`item_id` / `uom_id` 未传时
        继承来源销售订单行。同一订单行的在建数量不得超过订单行数量。
        """
        header = self._require_header(fulfillment_order_id)
        payloads = list(lines or [])
        if not payloads:
            raise FulfillmentOrderLineError(
                '至少需要一条履约行', field_name='lines', rule='FOL_LINES_REQUIRED')

        prepared = [self._prepare_line(header, payload) for payload in payloads]
        return self._insert_lines(header, prepared)

    def split_line(self, line_id: Any, splits: Iterable[Dict[str, Any]],
                   reason: str = 'insufficient_inventory') -> Dict[str, Any]:
        """把一条履约行按数量/地点拆成多条。

        `splits` 的数量合计必须等于原行 qty_requested；原行被标记为
        `superseded_by_line_id`（保留为历史版本，不再参与执行）。
        """
        line = self._require_line(line_id)
        if line.get('superseded_by_line_id'):
            raise FulfillmentOrderLineError(
                '该履约行已被取代，不能再次拆分',
                field_name='superseded_by_line_id', rule='FOL_ALREADY_SUPERSEDED')
        if str(line.get('status')) not in SPLITTABLE_STATES:
            raise FulfillmentOrderLineError(
                '当前状态不允许拆行：%s' % line.get('status'),
                field_name='status', rule='FOL_SPLIT_STATE_INVALID')
        if _num(line.get('qty_shipped') or 0, 'qty_shipped', 'FOL_QTY_INVALID') > QTY_EPS \
                or _num(line.get('qty_fulfilled') or 0, 'qty_fulfilled', 'FOL_QTY_INVALID') > QTY_EPS:
            raise FulfillmentOrderLineError(
                '已发运/已完成的履约行不能拆行，请走变更或退货',
                field_name='status', rule='FOL_SPLIT_AFTER_SHIP')

        split_rows = list(splits or [])
        if len(split_rows) < 2:
            raise FulfillmentOrderLineError(
                '拆行至少需要两条目标行',
                field_name='splits', rule='FOL_SPLIT_MIN_LINES')

        requested = _num(line.get('qty_requested'), 'qty_requested', 'FOL_QTY_INVALID')
        split_total = 0.0
        for index, split in enumerate(split_rows):
            qty = _num(split.get('qty_requested'), 'splits[%d].qty_requested' % index,
                       'FOL_QTY_INVALID')
            if qty <= 0:
                raise FulfillmentOrderLineError(
                    '拆行数量必须大于 0',
                    field_name='splits[%d].qty_requested' % index,
                    rule='FOL_QTY_INVALID')
            split_total += qty
        if abs(split_total - requested) > QTY_EPS:
            raise FulfillmentOrderLineError(
                '拆行数量合计 %s 必须等于原行数量 %s' % (split_total, requested),
                field_name='splits', rule='FOL_SPLIT_QTY_MISMATCH',
                details={'split_total': split_total, 'requested': requested})

        header = self._require_header(line.get('fulfillment_order_id'))
        prepared: List[Dict[str, Any]] = []
        for index, split in enumerate(split_rows):
            payload = {
                'order_line_id': line.get('order_line_id'),
                'item_id': split.get('item_id') or line.get('item_id'),
                'uom_id': split.get('uom_id') or line.get('uom_id'),
                'qty_requested': split.get('qty_requested'),
                'location_id': split.get('location_id', line.get('location_id')),
                'lot_id': split.get('lot_id', line.get('lot_id')),
                'promised_ship_date': split.get('promised_ship_date',
                                                line.get('promised_ship_date')),
                'promised_delivery_date': split.get('promised_delivery_date',
                                                    line.get('promised_delivery_date')),
                'split_reason': split.get('split_reason') or reason,
                'parent_line_id': line.get('id'),
                'change_version': int(line.get('change_version') or 1) + 1,
            }
            prepared.append(self._prepare_line(header, payload))

        created = self._insert_lines(header, prepared,
                                     exclude_line_id=line.get('id'))
        first_new_id = created[0]['id'] if created else None

        now = now_str()
        self.ds.update(LINES_TABLE, line.get('id'), {
            'superseded_by_line_id': first_new_id,
            'status_reason': 'split:%s' % reason,
            'updated_at': now,
        })
        ChangeEventEmitter(self.ds, OBJECT_TYPE, logger_=logger).emit(
            line.get('id'), 'updated',
            {'superseded_by_line_id': (None, first_new_id),
             'status_reason': (line.get('status_reason'), 'split:%s' % reason)})
        return {'parent_line_id': line.get('id'), 'lines': created}

    # ------------------------------------------------------------ 序列号预占

    def link_serials(self, line_id: Any, serials: Iterable[Any],
                     direction: str = 'out') -> Dict[str, Any]:
        """[§17 G-14b] 履约行序列号预占：只引用 `document_serial_links`，不改数量。

        同一 serial_id 不得同时挂在两条有效履约行（已取消 / 已被取代除外）；
        写入仍由 `SerialNumberService.link_serials` 单点完成，本方法只校验后委派。
        """
        line = self._require_line(line_id)
        if str(line.get('status')) in ('cancelled', 'rejected') \
                or line.get('superseded_by_line_id'):
            raise FulfillmentOrderLineError(
                '已终止或被取代的履约行不能预占序列号',
                field_name='id', rule='FOL_LINE_NOT_LINKABLE')

        serial_ids: List[Any] = []
        for ref in serials or []:
            serial_id = ref.get('serial_id') if isinstance(ref, dict) else ref
            if _blank(serial_id):
                raise FulfillmentOrderLineError(
                    '序列号不能为空', field_name='serial_no',
                    rule='FOL_SERIAL_REQUIRED')
            serial_ids.append(serial_id)
        if not serial_ids:
            raise FulfillmentOrderLineError(
                '至少需要一个序列号', field_name='serial_no',
                rule='FOL_SERIAL_REQUIRED')

        self._assert_serials_not_preempted(serial_ids, line.get('id'))
        # 延迟导入：serial_number_service 与本服务无顶层依赖，避免循环引用
        from meta.services.serial_number_service import (
            DOC_FULFILLMENT_LINE, SerialNumberService)

        header = self._require_header(line.get('fulfillment_order_id'))
        SerialNumberService(self.ds).link_serials(
            DOC_FULFILLMENT_LINE, header.get('id'), line.get('id'),
            serial_ids, direction)
        return {'line_id': line.get('id'), 'linked': len(serial_ids)}

    def _assert_serials_not_preempted(self, serial_ids: List[Any],
                                      line_id: Any) -> None:
        placeholders = ', '.join('?' for _ in serial_ids)
        rows = tenant_scoped_query(self.ds, 
            'SELECT dsl.serial_id, l.status, l.superseded_by_line_id '
            'FROM document_serial_links dsl '
            'LEFT JOIN %s l ON l.id = dsl.line_id '
            'WHERE dsl.doc_type = ? AND dsl.serial_id IN (%s) '
            'AND dsl.line_id <> ?' % (LINES_TABLE, placeholders),
            ['fulfillment_order_line'] + list(serial_ids) + [line_id])
        for row in rows:
            if str(row.get('status')) == 'cancelled' \
                    or row.get('superseded_by_line_id'):
                continue
            raise FulfillmentOrderLineError(
                '序列号 %s 已被其它有效履约行预占' % row.get('serial_id'),
                field_name='serial_no', rule='FOL_SERIAL_PREEMPTED',
                details={'serial_id': row.get('serial_id')})

    # ------------------------------------------------------------ 状态推进

    def transition(self, line_id: Any, action: str,
                   quantity: Any = None, reason: str = '') -> Dict[str, Any]:
        """按 YAML transitions 推进状态，并写入对应动作的数量/时间戳。

        `quantity` 用于 ship / deliver / pickup 的部分数量；缺省为剩余可执行量。
        """
        line = self._require_line(line_id)
        transition = select_transition(OBJECT_TYPE, line.get('status'), action,
                                       self._transition_context(line))
        if transition is None:
            raise FulfillmentOrderLineError(
                '当前状态 %s 不允许动作 %s' % (line.get('status'), action),
                field_name='status', rule='FOL_TRANSITION_INVALID',
                details={'status': line.get('status'), 'action': action})

        updates: Dict[str, Any] = {'status': transition.to_state}
        now = now_str()
        qty_requested = _num(line.get('qty_requested'), 'qty_requested', 'FOL_QTY_INVALID')
        qty_cancelled = _num(line.get('qty_cancelled') or 0, 'qty_cancelled', 'FOL_QTY_INVALID')
        qty_allocated = _num(line.get('qty_allocated') or 0, 'qty_allocated', 'FOL_QTY_INVALID')
        qty_shipped = _num(line.get('qty_shipped') or 0, 'qty_shipped', 'FOL_QTY_INVALID')
        qty_fulfilled = _num(line.get('qty_fulfilled') or 0, 'qty_fulfilled', 'FOL_QTY_INVALID')

        if action == 'allocate':
            if _blank(line.get('location_id')):
                raise FulfillmentOrderLineError(
                    '分配前必须指定履约地点',
                    field_name='location_id', rule='FOL_LOCATION_REQUIRED')
            updates['qty_allocated'] = qty_requested - qty_cancelled
            if _blank(line.get('allocated_at')):
                updates['allocated_at'] = now
        elif action == 'ship':
            available = qty_allocated - qty_shipped
            ship_qty = available if quantity is None else _num(
                quantity, 'quantity', 'FOL_QTY_INVALID')
            if ship_qty <= 0 or ship_qty > available + QTY_EPS:
                raise FulfillmentOrderLineError(
                    '发运数量必须在 (0, 已预留 %s] 区间' % available,
                    field_name='qty_shipped', rule='FOL_SHIP_QTY_INVALID',
                    details={'quantity': ship_qty, 'available': available})
            updates['qty_shipped'] = qty_shipped + ship_qty
            updates['shipped_at'] = line.get('shipped_at') or now
        elif action == 'deliver':
            available = qty_shipped - qty_fulfilled
            done_qty = available if quantity is None else _num(
                quantity, 'quantity', 'FOL_QTY_INVALID')
            if done_qty <= 0 or done_qty > available + QTY_EPS:
                raise FulfillmentOrderLineError(
                    '签收数量必须在 (0, 已发运 %s] 区间' % available,
                    field_name='qty_fulfilled', rule='FOL_DELIVER_QTY_INVALID',
                    details={'quantity': done_qty, 'available': available})
            updates['qty_fulfilled'] = qty_fulfilled + done_qty
            updates['delivered_at'] = line.get('delivered_at') or now
        elif action == 'pickup':
            available = qty_requested - qty_cancelled - qty_fulfilled
            done_qty = available if quantity is None else _num(
                quantity, 'quantity', 'FOL_QTY_INVALID')
            if done_qty <= 0 or done_qty > available + QTY_EPS:
                raise FulfillmentOrderLineError(
                    '核销数量必须在 (0, 待提货 %s] 区间' % available,
                    field_name='qty_fulfilled', rule='FOL_PICKUP_QTY_INVALID',
                    details={'quantity': done_qty, 'available': available})
            updates['qty_fulfilled'] = qty_fulfilled + done_qty
            updates['picked_up_at'] = now
        elif action == 'complete':
            # 完成时把未取消的剩余量全部计入已完成（自提无发运量）
            updates['qty_fulfilled'] = qty_requested - qty_cancelled
        elif action == 'cancel':
            remaining = qty_requested - qty_cancelled - qty_shipped - qty_fulfilled
            if remaining <= QTY_EPS:
                raise FulfillmentOrderLineError(
                    '没有可取消的剩余数量',
                    field_name='qty_cancelled', rule='FOL_CANCEL_NOTHING_LEFT')
            updates['qty_cancelled'] = qty_cancelled + remaining
            updates['cancelled_at'] = now
        elif action == 'reject':
            if _blank(reason):
                raise FulfillmentOrderLineError(
                    '拒绝必须填写原因',
                    field_name='reject_reason', rule='FOL_REJECT_REASON_REQUIRED')
            updates['reject_reason'] = reason
            updates['rejected_at'] = now
        elif action == 'partial':
            done_qty = qty_fulfilled if quantity is None else _num(
                quantity, 'quantity', 'FOL_QTY_INVALID')
            if done_qty <= 0 or done_qty > qty_requested - qty_cancelled + QTY_EPS:
                raise FulfillmentOrderLineError(
                    '部分完成数量超出可执行范围',
                    field_name='qty_fulfilled', rule='FOL_PARTIAL_QTY_INVALID')
            updates['qty_fulfilled'] = done_qty

        if reason:
            updates['status_reason'] = reason
        updates['updated_at'] = now
        self._update_line(line.get('id'), updates)
        ChangeEventEmitter(self.ds, OBJECT_TYPE, logger_=logger).emit(
            line.get('id'), 'state_changed',
            {'status': (line.get('status'), transition.to_state)})
        return self.get_line(line.get('id'))

    # ------------------------------------------------------------ 查询

    def get_line(self, line_id: Any) -> Dict[str, Any]:
        return self._require_line(line_id)

    # ------------------------------------------------------------ 内部：建行

    def _resolve_line_source(self, header: Dict[str, Any],
                             payload: Dict[str, Any]):
        """[v495] 解析行来源；只传 order_line_id 时双写销售订单行来源。"""
        order_line_id = payload.get('order_line_id')
        source_type = payload.get('source_line_object_type')
        source_id = payload.get('source_line_id')
        explicit = not _blank(source_type) or not _blank(source_id)
        if explicit:
            if _blank(source_type) != _blank(source_id):
                raise FulfillmentOrderLineError(
                    '行来源类型与行来源必须同空或同非空',
                    field_name='source_line_id', rule='FOL_SOURCE_PAIR_REQUIRED')
            source_type = str(source_type)
            if source_type not in SOURCE_LINE_OBJECT_TYPES:
                raise FulfillmentOrderLineError(
                    '行来源类型非法：%s' % source_type,
                    field_name='source_line_object_type',
                    rule='FOL_SOURCE_LINE_TYPE_INVALID')
            if is_sales_line_source(source_type):
                order_line_id = order_line_id or source_id
            if _blank(order_line_id):
                raise FulfillmentOrderLineError(
                    '履约行必须关联来源订单行（当前 schema 仍要求 order_line_id）',
                    field_name='order_line_id', rule='FOL_ORDER_LINE_REQUIRED')
            return source_type, source_id, order_line_id or None

        if _blank(order_line_id):
            raise FulfillmentOrderLineError(
                '履约行必须关联销售订单行',
                field_name='order_line_id', rule='FOL_ORDER_LINE_REQUIRED')
        return SALES_LINE_SOURCE_TYPE, order_line_id, order_line_id

    def _prepare_line(self, header: Dict[str, Any],
                      payload: Dict[str, Any]) -> Dict[str, Any]:
        source_type, source_id, order_line_id = self._resolve_line_source(
            header, payload)
        if is_sales_line_source(source_type):
            order_line = self._require_order_line(order_line_id,
                                                  header.get('order_id'))
        else:
            # 非销售来源不查销售行（来源单据类型由 profile 约束）
            order_line = {}

        qty_requested = _num(payload.get('qty_requested'), 'qty_requested',
                             'FOL_QTY_INVALID')
        if qty_requested <= 0:
            raise FulfillmentOrderLineError(
                '需求数量必须大于 0',
                field_name='qty_requested', rule='FOL_QTY_INVALID')

        item_id = payload.get('item_id') or order_line.get('item_id')
        uom_id = payload.get('uom_id') or order_line.get('uom_id')
        if _blank(item_id):
            raise FulfillmentOrderLineError(
                '履约行必须指定物料',
                field_name='item_id', rule='FOL_ITEM_REQUIRED')
        if _blank(uom_id):
            raise FulfillmentOrderLineError(
                '履约行必须指定单位',
                field_name='uom_id', rule='FOL_UOM_REQUIRED')

        location_id = self._optional_positive(payload.get('location_id'),
                                              'location_id')
        lot_id = self._optional_positive(payload.get('lot_id'), 'lot_id')
        if lot_id is not None and not tenant_scoped_query(self.ds, 
                'SELECT id FROM batches WHERE id = ?', [lot_id]):
            # [§17 G-14a] 承诺批次必须解析到主数据；非批次管理物料允许为空
            raise FulfillmentOrderLineError(
                '批次不存在：%s' % lot_id,
                field_name='lot_id', rule='FOL_LOT_NOT_FOUND')
        parent_line_id = self._optional_positive(payload.get('parent_line_id'),
                                                 'parent_line_id')
        parent = None
        if parent_line_id is not None:
            parent = self._require_line(parent_line_id)
            if int(parent.get('fulfillment_order_id') or 0) != int(header.get('id') or 0):
                raise FulfillmentOrderLineError(
                    '父履约行不属于当前履约单',
                    field_name='parent_line_id', rule='FOL_PARENT_NOT_IN_ORDER')

        return {
            'order_line_id': order_line_id,
            'source_line_object_type': source_type,
            'source_line_id': source_id,
            'item_id': item_id,
            'uom_id': uom_id,
            'qty_requested': qty_requested,
            'location_id': location_id,
            'lot_id': lot_id,
            'parent_line_id': parent_line_id,
            # [v495/F18] 拆行继承父行快照（含 NULL），不重算；普通行在插入前计算
            'open_qty_at_build': (
                parent.get('open_qty_at_build')
                if parent is not None and 'open_qty_at_build' in parent else None),
            'change_version': int(payload.get('change_version') or 1),
            'promised_ship_date': payload.get('promised_ship_date'),
            'promised_delivery_date': payload.get('promised_delivery_date'),
            'split_reason': payload.get('split_reason'),
            # [v481/T15] 异步编排建行：计划行 + 决策键（幂等）+ 决策时间
            'schedule_line_id': self._optional_positive(
                payload.get('schedule_line_id'), 'schedule_line_id'),
            'decision_key': (str(payload.get('decision_key'))
                             if not _blank(payload.get('decision_key')) else None),
            'decided_at': payload.get('decided_at'),
            # [T16] 寻源决策时的可用量快照，供单点/拆单审计回溯
            'allocated_available_qty': (
                float(payload.get('allocated_available_qty'))
                if payload.get('allocated_available_qty') not in (None, '')
                else None),
        }

    def _assert_order_line_capacity(self, header: Dict[str, Any],
                                    prepared: List[Dict[str, Any]],
                                    exclude_line_id: Any = None) -> None:
        """同一订单行的有效履约行合计不得超过订单行数量（拆行不产生额外需求）。"""
        requested_by_line: Dict[Any, float] = {}
        for item in prepared:
            key = item['order_line_id']
            if key is None:
                # 非销售来源没有销售行容量约束（由来源 profile 兜底）
                continue
            if not is_sales_line_source(item.get('source_line_object_type')):
                # 多态来源跳过销售行存在性与容量校验（F17）
                continue
            requested_by_line[key] = requested_by_line.get(key, 0.0) \
                + float(item['qty_requested'])

        for order_line_id, new_qty in requested_by_line.items():
            order_line = self._require_order_line(order_line_id, header.get('order_id'))
            active_qty = self._active_requested(order_line_id, exclude_line_id)
            ordered_qty = _num(order_line.get('qty'), 'qty', 'FOL_ORDER_LINE_QTY_INVALID')
            if active_qty + new_qty > ordered_qty + QTY_EPS:
                raise FulfillmentOrderLineError(
                    '履约行数量合计 %s 超过订单行数量 %s（已建 %s）'
                    % (new_qty, ordered_qty, active_qty),
                    field_name='qty_requested', rule='FOL_QTY_EXCEEDED',
                    details={'order_line_id': order_line_id,
                             'ordered_qty': ordered_qty,
                             'active_qty': active_qty,
                             'new_qty': new_qty})

    def _active_requested(self, order_line_id: Any, exclude_line_id: Any = None) -> float:
        sql = ('SELECT qty_requested FROM %s WHERE order_line_id = ? '
               'AND superseded_by_line_id IS NULL AND status NOT IN '
               "('cancelled', 'rejected')" % LINES_TABLE)
        params = [order_line_id]
        if exclude_line_id is not None:
            sql += ' AND id <> ?'
            params.append(exclude_line_id)
        rows = tenant_scoped_query(self.ds, sql, params)
        return sum(_num(row.get('qty_requested') or 0, 'qty_requested',
                        'FOL_QTY_INVALID') for row in rows)

    def _open_qty_snapshots(self, header: Dict[str, Any],
                            prepared: List[Dict[str, Any]],
                            exclude_line_id: Any = None) -> Dict[Any, float]:
        """[v495/F18] 建行敞口快照 = 来源行数量 − 有效在建量（同基数于容量校验）。

        同一批行共享同一快照；拆行继承父行值、不重算；非销售来源留 NULL。
        """
        snapshots: Dict[Any, float] = {}
        for item in prepared:
            order_line_id = item['order_line_id']
            if order_line_id is None:
                continue
            if not is_sales_line_source(item.get('source_line_object_type')):
                continue
            if item.get('parent_line_id') is not None:
                continue
            if item.get('open_qty_at_build') is not None:
                continue
            if order_line_id in snapshots:
                continue
            order_line = self._require_order_line(order_line_id,
                                                  header.get('order_id'))
            ordered_qty = _num(order_line.get('qty'), 'qty',
                               'FOL_ORDER_LINE_QTY_INVALID')
            snapshots[order_line_id] = ordered_qty - self._active_requested(
                order_line_id, exclude_line_id)
        return snapshots

    def _insert_lines(self, header: Dict[str, Any],
                      prepared: List[Dict[str, Any]],
                      exclude_line_id: Any = None) -> List[Dict[str, Any]]:
        self._assert_order_line_capacity(header, prepared, exclude_line_id)
        header_no = header.get('fulfillment_no') or ('FO-%s' % header.get('id'))
        seq = self._next_line_seq(header_no)
        split_seq_by_order_line: Dict[Any, int] = {}
        columns = existing_columns(self.ds, LINES_TABLE)
        open_qty_snapshots = self._open_qty_snapshots(
            header, prepared, exclude_line_id)
        now = now_str()
        created_ids: List[int] = []
        for offset, item in enumerate(prepared):
            order_line_id = item['order_line_id']
            if order_line_id not in split_seq_by_order_line:
                split_seq_by_order_line[order_line_id] = \
                    self._next_split_seq(order_line_id)
            row = {
                'fulfillment_order_id': header.get('id'),
                'fulfillment_line_no': '%s-%02d' % (header_no, seq + offset),
                'order_line_id': order_line_id,
                'source_line_object_type': item.get('source_line_object_type'),
                'source_line_id': item.get('source_line_id'),
                'parent_line_id': item.get('parent_line_id'),
                'split_seq': split_seq_by_order_line[order_line_id],
                'change_version': item.get('change_version') or 1,
                'superseded_by_line_id': None,
                'item_id': item['item_id'],
                'uom_id': item['uom_id'],
                'location_id': item.get('location_id'),
                'lot_id': item.get('lot_id'),
                'qty_requested': item['qty_requested'],
                'qty_allocated': 0,
                'qty_shipped': 0,
                'qty_fulfilled': 0,
                'qty_cancelled': 0,
                'qty_backordered': 0,
                'status': STATUS_PENDING,
                'promised_ship_date': item.get('promised_ship_date'),
                'promised_delivery_date': item.get('promised_delivery_date'),
                'split_reason': item.get('split_reason'),
                'created_at': now,
                'updated_at': now,
            }
            # [T16] 寻源可用量快照仅在提供时写入，存量调用方不受影响
            if item.get('allocated_available_qty') is not None:
                row['allocated_available_qty'] = item.get('allocated_available_qty')
            # [v481/T15] 仅编排建行时写幂等三元组，存量调用方不受影响
            if item.get('decision_key'):
                row['schedule_line_id'] = item.get('schedule_line_id')
                row['decision_key'] = item.get('decision_key')
                row['decided_at'] = item.get('decided_at') or now
            # [v495/F18] 建行敞口快照：普通行按来源行数量 − 有效在建量计算
            if item.get('open_qty_at_build') is not None:
                row['open_qty_at_build'] = item['open_qty_at_build']
            elif order_line_id in open_qty_snapshots:
                row['open_qty_at_build'] = open_qty_snapshots[order_line_id]
            row = filter_columns(row, columns)
            created_ids.append(self._insert(LINES_TABLE, row))
            split_seq_by_order_line[order_line_id] += 1

        emitter = ChangeEventEmitter(self.ds, OBJECT_TYPE, logger_=logger)
        for line_id in created_ids:
            emitter.emit(line_id, 'created', {'status': (None, STATUS_PENDING)})
        return [self._require_line(line_id) for line_id in created_ids]

    def _next_split_seq(self, order_line_id: Any) -> int:
        rows = tenant_scoped_query(self.ds, 
            'SELECT MAX(split_seq) AS max_seq FROM %s WHERE order_line_id = ?'
            % LINES_TABLE, [order_line_id])
        try:
            return int(rows[0].get('max_seq') or 0) + 1
        except (TypeError, ValueError, AttributeError):
            return 1

    def _next_line_seq(self, header_no: str) -> int:
        prefix = '%s-' % header_no
        rows = tenant_scoped_query(self.ds, 
            'SELECT fulfillment_line_no FROM %s WHERE fulfillment_line_no LIKE ? '
            'ORDER BY id DESC LIMIT 1' % LINES_TABLE, [prefix + '%'])
        if not rows:
            return 1
        tail = str(rows[0].get('fulfillment_line_no')).rsplit('-', 1)[-1]
        try:
            return int(tail) + 1
        except ValueError:
            return 1

    # ------------------------------------------------------------ 内部：校验/写库

    def _transition_context(self, line: Dict[str, Any]) -> Dict[str, Any]:
        """[P2] 为 applies_to 过滤补充头部通道/来源上下文（缺失即视为不命中）。"""
        context = dict(line or {})
        order_id = context.get('fulfillment_order_id')
        if not _blank(order_id):
            rows = tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE id = ?' % ORDERS_TABLE, [order_id])
            header = rows[0] if rows else {}
            channel = str(header.get('execution_channel') or '').strip()
            if not channel:
                channel = CHANNEL_BY_FULFILLMENT_TYPE.get(
                    str(header.get('fulfillment_type') or '').strip(), '')
            source_type = str(header.get('source_object_type') or '').strip()
            if not source_type and not _blank(header.get('order_id')):
                source_type = 'sales_order'
            context['execution_channel'] = channel
            context['source_object_type'] = source_type
        return context

    def _require_header(self, fulfillment_order_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % ORDERS_TABLE,
            [fulfillment_order_id])
        if not rows:
            raise FulfillmentOrderLineError(
                '履约单不存在', field_name='fulfillment_order_id',
                rule='FOL_ORDER_NOT_FOUND')
        header = rows[0]
        if str(header.get('status')) in CLOSED_HEADER_STATES:
            raise FulfillmentOrderLineError(
                '履约单已结束，不能再建履约行',
                field_name='fulfillment_order_id', rule='FOL_HEADER_CLOSED')
        return header

    def _require_line(self, line_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % LINES_TABLE, [line_id])
        if not rows:
            raise FulfillmentOrderLineError(
                '履约行不存在', field_name='id', rule='FOL_LINE_NOT_FOUND')
        return rows[0]

    def _require_order_line(self, order_line_id: Any,
                            order_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, order_id, item_id, uom_id, qty FROM %s WHERE id = ?'
            % SALES_ORDER_LINES_TABLE, [order_line_id])
        if not rows:
            raise FulfillmentOrderLineError(
                '销售订单行不存在', field_name='order_line_id',
                rule='FOL_ORDER_LINE_NOT_FOUND')
        row = rows[0]
        if int(row.get('order_id') or 0) != int(order_id or 0):
            raise FulfillmentOrderLineError(
                '销售订单行不属于履约单来源订单',
                field_name='order_line_id', rule='FOL_ORDER_LINE_MISMATCH')
        return row

    @staticmethod
    def _optional_positive(value: Any, field_name: str) -> Optional[int]:
        if _blank(value):
            return None
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            raise FulfillmentOrderLineError(
                '必须是正整数：%s' % value, field_name=field_name,
                rule='FOL_ID_INVALID')
        if parsed <= 0:
            raise FulfillmentOrderLineError(
                '必须是正整数：%s' % value, field_name=field_name,
                rule='FOL_ID_INVALID')
        return parsed

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        columns = list(row.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = tenant_scoped_execute(self.ds, sql, [row[c] for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _update_line(self, line_id: Any, updates: Dict[str, Any]) -> None:
        # [v495/F18] 建行快照只读：通用更新路径显式传入即拒绝（验收 62）
        if 'open_qty_at_build' in (updates or {}):
            raise FulfillmentOrderLineError(
                'open_qty_at_build 是建行快照，创建后只读',
                field_name='open_qty_at_build',
                rule='FOL_OPEN_QTY_READONLY')
        self.ds.update(LINES_TABLE, line_id, dict(updates))
        # P1 影子比对：旧写路径已落库，仅数量字段变动时只读重算对账，不写库
        if MATERIALIZED_QTY_FIELDS & set(updates):
            shadow_compare(self.ds, [line_id], reason='line_service_update')