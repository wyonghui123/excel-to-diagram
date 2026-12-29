# -*- coding: utf-8 -*-
"""ReceiptReversePrepareMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.services.receipt.constants import (
    REJECTION_DISPOSITIONS,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
    _write_header_table,
    _write_line_table,
)

class ReceiptReversePrepareMixin:
    """ReceiptReversePrepareMixin。"""

    def _load_reverse_shipment(self, shipment_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(shipment_id):
            return None
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT s.id, s.delivery_no, s.order_id, s.status, '
                's.ship_from_location_id, '
                "COALESCE(t.document_category, '') AS document_category "
                'FROM shipments s '
                'LEFT JOIN type_definitions t ON t.id = s.document_type_id '
                'WHERE s.id = ?', [shipment_id])
        except Exception:  # noqa: BLE001 - 未启用销售发运
            return None
        if not rows:
            return None
        row = rows[0]
        # 交货单未落类型时（历史数据 / 旧入口建单），回退来源订单类别：
        # 与 shipment_service._is_return_shipment 同口径，避免误判为正向后拒收。
        if _blank(row.get('document_category')) and not _blank(row.get('order_id')):
            try:
                order_rows = tenant_scoped_query(self.ds, 
                    'SELECT t.document_category FROM sales_orders o '
                    'LEFT JOIN type_definitions t ON t.id = o.document_type_id '
                    'WHERE o.id = ?', [row.get('order_id')])
            except Exception:  # noqa: BLE001
                order_rows = []
            if order_rows and not _blank(order_rows[0].get('document_category')):
                row = dict(row)
                row['document_category'] = order_rows[0]['document_category']
        return row

    def _load_shipment_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT id, delivery_id, order_line_id, item_id, uom_id, qty, '
                'lot_no, serial_no FROM shipment_lines WHERE id = ?', [line_id])
        except Exception:  # noqa: BLE001
            return None
        return rows[0] if rows else None

    def _load_sales_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(order_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, order_no, org_id, ship_to_party_id '
            'FROM sales_orders WHERE id = ?', [order_id])
        return rows[0] if rows else None

    def _reverse_received_qty(self, source_line_id: Any,
                              source_doc_type: Any = None,
                              exclude_line_id: Any = None) -> float:
        """同一发运行在本来源下已登记的实收数量（草稿 + 已过账，口径不变）。"""
        from meta.services.reverse_consumption import consumed_qty_for_source_line
        return consumed_qty_for_source_line(
            self.ds, source_line_id, source_doc_type, exclude_line_id,
            basis='posted+draft')

    def _has_return_in_txn(self, source_line_id: Any) -> bool:
        """该发运行是否已由旧路径 / 新路径写入 RETURN_IN（T7 双计判定）。"""
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT 1 FROM inventory_transactions '
                'WHERE source_line_id = ? '
                "AND source_event_key LIKE 'shipment:%:return' LIMIT 1",
                [source_line_id])
            if rows:
                return True
            rows = tenant_scoped_query(self.ds, 
                'SELECT 1 FROM inventory_transactions t '
                'JOIN receipt_lines l ON CAST(l.id AS TEXT) = CAST(t.source_line_id AS TEXT) '
                'JOIN receipts r ON r.id = l.receipt_id '
                "WHERE l.source_line_id = ? "
                "AND t.source_event_key = 'receipt:' || r.id || ':post' "
                "AND r.status = 'posted' LIMIT 1", [source_line_id])
            return bool(rows)
        except Exception:  # noqa: BLE001 - 库存表缺失时按未过账处理
            return False

    def _validate_reverse_line(self, line: Dict[str, Any],
                               header: Dict[str, Any],
                               doc_type: Dict[str, Any],
                               contract: Dict[str, Any],
                               for_post: bool = False) -> Dict[str, Any]:
        """逆向行校验（R-RV-1 / 3 / 5 / 6 / 8 / 9）。"""
        line = dict(line or {})
        # R-RV-1：不得挂采购计划行
        if not _blank(line.get('schedule_id')):
            raise ReceiptError('该来源不得挂载到货计划行',
                               field_name='schedule_id',
                               rule='RV_SCHEDULE_INVALID')

        source_line_id = line.get('source_line_id')
        if _blank(source_line_id):
            raise ReceiptError('该来源收货行必须挂载来源单据行',
                               field_name='source_line_id',
                               rule='RV_SOURCE_LINE_REQUIRED')
        source_line = self._load_shipment_line(source_line_id)
        shipment = self._load_reverse_shipment(header.get('source_doc_id'))
        if source_line is None or shipment is None \
                or str(source_line.get('delivery_id')) != str(shipment.get('id')):
            raise ReceiptError('来源单据行不存在或不属于当前来源单据',
                               field_name='source_line_id',
                               rule='RV_SHIPMENT_LINE_INVALID')

        # R-RV-3：物料 / 单位一致（映射自契约 consistency）
        for field in (contract.get('consistency') or ('item_id', 'uom_id')):
            value = line.get(field)
            expected = source_line.get(field)
            if _blank(value):
                line[field] = expected
                continue
            if not _blank(expected) and str(value) != str(expected):
                raise ReceiptError('收货行 %s 与来源单据行不一致' % field,
                                   field_name=field, rule='RV_FIELD_MISMATCH')

        # R-RV-8：批次 / 序列必须与发运一致（为空则继承）
        for field in ('lot_no', 'serial_no'):
            expected = source_line.get(field)
            if _blank(expected):
                continue
            if _blank(line.get(field)):
                line[field] = expected
            elif str(line.get(field)) != str(expected):
                raise ReceiptError('批次 / 序列与原发运不一致',
                                   field_name=field, rule='RV_LOT_MISMATCH')

        try:
            received = float(line.get('qty_received'))
        except (TypeError, ValueError):
            raise ReceiptError('实收数量必须为数字', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        try:
            rejected = float(line.get('qty_rejected') or 0)
        except (TypeError, ValueError):
            raise ReceiptError('拒收数量必须为数字', field_name='qty_rejected',
                               rule='RC_QTY_INVALID')
        if received <= 0:
            raise ReceiptError('实收数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量必须满足 0 <= 拒收 <= 实收',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')) \
                    or _blank(line.get('rejection_disposition')):
                raise ReceiptError('拒收必须填写原因与处置方式',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INVALID')
            if line.get('rejection_disposition') not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置方式不合法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INVALID')

        # T7：已由旧路径入库的发运行禁止再次收货
        if self._has_return_in_txn(source_line_id):
            raise ReceiptError('该来源单据行已入库，禁止重复收货',
                               field_name='source_line_id',
                               rule='RV_ALREADY_POSTED')

        # R-RV-5：累计实收不得超过来源行数量
        limit_source = ((contract.get('limit') or {}).get('source') or '')
        if limit_source.endswith('.qty'):
            from meta.services.reverse_policy_service import evaluate_line_limit
            already = self._reverse_received_qty(
                source_line_id, header.get('source_doc_type'),
                exclude_line_id=line.get('id'))
            decision = evaluate_line_limit(contract, source_line=source_line,
                                           used=already, increment=received)
            if decision.applicable and not decision.allowed:
                raise ReceiptError(
                    '累计收货 %.4f 超过来源行数量 %.4f'
                    % (decision.total, decision.cap),
                    field_name='qty_received', rule='RV_RECEIVE_EXCEEDED')

        return {'line': line, 'shipment_line': source_line,
                'shipment': shipment, 'net': received - rejected,
                'rejected': rejected}

    def _normalized_reverse_payload(self, checked: Dict[str, Any]) -> Dict[str, Any]:
        line = checked['line']
        source_line = checked['shipment_line']
        shipment = checked['shipment']
        return {
            'schedule_id': None,
            'source_line_id': source_line.get('id'),
            'order_id': shipment.get('order_id'),
            'order_line_id': source_line.get('order_line_id'),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty_received': float(line.get('qty_received') or 0),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    # ---------------------------------------- 统一交付逆向（delivery_line）
    def _load_delivery(self, delivery_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(delivery_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, delivery_no, doc_type, direction, status, org_id '
            'FROM %s WHERE id = ?' % _write_header_table(), [delivery_id])
        return rows[0] if rows else None

    def _load_delivery_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, delivery_id, order_line_id, item_id, uom_id, '
            'arrived_qty, rejected_qty, lot_no, serial_no '
            'FROM %s WHERE id = ?' % _write_line_table(), [line_id])
        return rows[0] if rows else None

    def _reverse_consumed_qty(self, source_line_id: Any,
                              limit: Dict[str, Any],
                              exclude_line_id: Any = None,
                              item_id: Any = None) -> float:
        """契约 `limit.basis` 口径下的已退数量（group_by 含 item_id 时附加过滤）。"""
        from meta.services.reverse_consumption import (
            consumed_qty_for_source_line)
        return consumed_qty_for_source_line(
            self.ds, source_line_id, None, exclude_line_id,
            basis=(limit or {}).get('basis'), item_id=item_id)

    def _validate_reverse_delivery_line(self, line: Dict[str, Any],
                                        header: Dict[str, Any],
                                        doc_type: Dict[str, Any],
                                        contract: Dict[str, Any]
                                        ) -> Dict[str, Any]:
        """统一交付逆向行校验（R-RV-16 ~ R-RV-21）。"""
        line = dict(line or {})
        # R-RV-23：逆向行可挂退货订单计划行（供投影定位），但不得写正向累加；
        # 计划行必须属于本单来源订单。
        if not _blank(line.get('schedule_id')):
            schedule = self._load_schedule(line.get('schedule_id'))
            if schedule is None or str(schedule.get('order_id')) != str(
                    header.get('source_doc_id')):
                raise ReceiptError('计划行不存在或不属于该退货来源订单',
                                   field_name='schedule_id',
                                   rule='RC_SCHEDULE_INVALID')
            if _blank(line.get('order_id')):
                line['order_id'] = schedule.get('order_id')
            if _blank(line.get('order_line_id')):
                line['order_line_id'] = schedule.get('line_id')

        line_field = ((contract.get('reference') or {}).get('line_field')
                      or 'source_line_id')
        source_line_id = line.get(line_field)
        if _blank(source_line_id):
            raise ReceiptError('该来源收货行必须挂载来源单据行',
                               field_name=line_field,
                               rule='RV_SOURCE_LINE_REQUIRED')
        source_line = self._load_delivery_line(source_line_id)
        origin = self._load_delivery(
            (source_line or {}).get('delivery_id'))
        if source_line is None or origin is None:
            raise ReceiptError('来源单据行不存在',
                               field_name=line_field,
                               rule='RV_SOURCE_LINE_INVALID')
        # R-RV-16：来源交付方向必须与契约相反（蓝字到货才能退货）
        if str(origin.get('direction') or '') == str(
                contract.get('direction') or ''):
            raise ReceiptError('来源单据不是反向的蓝字交付',
                               field_name=line_field,
                               rule='RV_SOURCE_DIRECTION_INVALID')

        # R-RV-18：物料 / 单位一致（映射自契约 consistency）
        for field in (contract.get('consistency') or ('item_id', 'uom_id')):
            value = line.get(field)
            expected = source_line.get(field)
            if _blank(value):
                line[field] = expected
                continue
            if not _blank(expected) and str(value) != str(expected):
                raise ReceiptError('退货行 %s 与来源单据行不一致' % field,
                                   field_name=field, rule='RV_FIELD_MISMATCH')

        # R-RV-21：批次 / 序列必须与来源行一致（为空则继承）
        for field in ('lot_no', 'serial_no'):
            expected = source_line.get(field)
            if _blank(expected):
                continue
            if _blank(line.get(field)):
                line[field] = expected
            elif str(line.get(field)) != str(expected):
                raise ReceiptError('批次 / 序列与原到货不一致',
                                   field_name=field, rule='RV_LOT_MISMATCH')

        try:
            received = float(line.get('qty_received'))
        except (TypeError, ValueError):
            raise ReceiptError('退货数量必须为数字', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        if received <= 0:
            raise ReceiptError('退货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        if float(line.get('qty_rejected') or 0):
            raise ReceiptError('退货出库不允许拒收数量',
                               field_name='qty_rejected',
                               rule='RC_RETURN_REJECTED_NOT_ALLOWED')

        # R-RV-19：同一 group_by 键的累计已退量（含本单）≤ 原行净到货量
        limit = contract.get('limit') or {}
        if str(limit.get('source') or '').endswith('net_arrived_qty'):
            from meta.services.reverse_policy_service import evaluate_line_limit
            group_by = limit.get('group_by') or []
            already = self._reverse_consumed_qty(
                source_line_id, limit, exclude_line_id=line.get('id'),
                item_id=(line.get('item_id') if 'item_id' in group_by else None))
            decision = evaluate_line_limit(contract, source_line=source_line,
                                           used=already, increment=received,
                                           epsilon=1e-9)
            if decision.applicable and not decision.allowed:
                raise ReceiptError(
                    '退货数量超过可退量（可退 %s，已退 %s，本次 %s）'
                    % (decision.cap, decision.used, decision.increment),
                    field_name='qty_received', rule='RV_RETURN_OVER_LIMIT')

        return {'line': line, 'source_line': source_line, 'origin': origin,
                'net': received, 'rejected': 0.0}

    def _normalized_reverse_delivery_payload(self, checked: Dict[str, Any]
                                             ) -> Dict[str, Any]:
        line = checked['line']
        source_line = checked['source_line']
        return {
            'schedule_id': line.get('schedule_id') or None,
            'source_line_id': source_line.get('id'),
            'order_id': line.get('order_id'),
            'order_line_id': line.get('order_line_id'),
            'item_id': line.get('item_id') or source_line.get('item_id'),
            'uom_id': line.get('uom_id') or source_line.get('uom_id'),
            'qty_received': float(line.get('qty_received') or 0),
            'qty_rejected': 0,
            'rejection_reason_code': None,
            'rejection_disposition': None,
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    def _assert_single_source(self, contract: Dict[str, Any],
                              checked: List[Dict[str, Any]]) -> None:
        """R-RV-17：`single_source=true` 时一张单只挂一张来源单据。"""
        if not contract.get('single_source'):
            return
        origins = {str((item.get('origin') or {}).get('id') or '')
                   for item in checked}
        if len(origins) > 1:
            raise ReceiptError('退货行不得混挂多张来源单据',
                               field_name='source_line_id',
                               rule='RV_MIXED_SOURCE')
