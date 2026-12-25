# -*- coding: utf-8 -*-
"""调拨发货单服务 —— 取号、建单、过账、取消（TBD-3 独立发货单）。

依据: `.trae/specs/excel-to-diagram/define-transfer-order-object-model/spec.md`
      TBD-3 / §7 发货与收货桥接

口径:
  · 发货单只承载「本次发货的调拨行 + 数量」这一事实，不写库存台账 /
    可用量 / 在途表，不存金额 / 币种 / 税率。
  · 取号在开事务之前完成（R-RC-8 同口径），允许跳号。
  · 建单只做校验 + 落草稿；调拨行 `qty_shipped` 只在 `post` 时由
    `TransferOrderService.ship` 累加，超发由 ship / 容差拒绝后整体回滚。
  · 状态机 draft → posted / cancelled；cancel 仅对 draft 生效。
"""

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.services.transfer_order_service import (
    STATUS_RELEASED,
    TOLERANCE_SHIP_PARAM,
    TransferOrderError,
    TransferOrderService,
    resolve_tolerance_ratio,
)

from meta.core.doc_flow_reversal import release_target_edges
from meta.core.document_lifecycle import ConfirmationSpec, DocumentLifecycleService
from meta.core.delivery.lifecycle import (
    DeliveryStateError,
    advance_milestone,
    apply_transit_defaults,
    delivery_facts,
    load_type_config,
    table_columns,
)
from meta.core.delivery.line_rules import add_quantity, assign_line_nos
from meta.core.bo_error import BoDomainError
from meta.core.guard_support import (
    REQUIRE_VALUE, as_decimal_or_raise, as_status as _status, is_blank as _blank)
from meta.core.coercion import as_decimal, now_str
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.generated.doc_flow_rules import (
    RULE_ID_TRANSFER_ORDER_LINE_TO_TRANSFER_SHIPMENT_LINE,
)

logger = logging.getLogger(__name__)

HEADER_TABLE = 'deliveries'
LINE_TABLE = 'delivery_lines'
TO_TABLE = 'transfer_orders'
TOL_TABLE = 'transfer_order_lines'

#: 统一交付口径（阶段二 M1）：调拨发货 = deliveries 上的 internal 方向子集
DOC_TYPE = 'internal_transfer'
DIRECTION = 'internal'

STATUS_DRAFT = 'draft'
STATUS_POSTED = 'posted'
STATUS_CANCELLED = 'cancelled'

#: 行号递增步长（与调拨行 10 / 20 / 30 同口径）
LINE_NO_STEP = 10

# [阶段二 M1] 表已统一到 deliveries / delivery_lines；SQL alias 保持旧输出列名
_HEADER_COLUMNS = (
    'id, delivery_no AS shipment_no, '
    'order_id AS transfer_order_id, '
    'COALESCE(shipped_at, planned_date) AS ship_date, '
    'carrier_name, waybill_no, status, remark')
_LINE_COLUMNS = (
    'id, delivery_id AS transfer_shipment_id, line_no, '
    'order_line_id AS transfer_order_line_id, planned_qty AS qty, remark')


class TransferShipmentError(BoDomainError, ValueError):
    """调拨发货单业务拒绝。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 *, code: Optional[str] = None, details: Any = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)


def _dec(value: Any, field_name: str = 'qty') -> Decimal:
    return as_decimal_or_raise(
        value, default=REQUIRE_VALUE, error_cls=TransferShipmentError,
        message='数量必须是数字', field_name=field_name, rule='TRS_QTY_INVALID')


def _num(value: Any) -> Decimal:
    return as_decimal(value, Decimal('0'))


class TransferShipmentService:
    """调拨发货单生命周期动作。"""

    def __init__(self, data_source=None, order_service=None,
                 platform_data_source=None):
        self._ds = data_source
        self._order_service = order_service
        # 平台库（doc_flow_rule）；单库部署时与 self.ds 相同
        self._platform_ds = platform_data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def platform_ds(self):
        """平台库（doc_flow_rule）；未注入时回退平台库单例，再回退应用库。"""
        if self._platform_ds is None:
            try:
                from meta.core.datasource import get_platform_data_source
                self._platform_ds = get_platform_data_source() or self.ds
            except Exception:  # noqa: BLE001 - 平台库不可用按单库处理
                self._platform_ds = self.ds
        return self._platform_ds

    @property
    def order_service(self) -> TransferOrderService:
        if self._order_service is None:
            self._order_service = TransferOrderService(self.ds)
        return self._order_service

    # ------------------------------------------------------------------
    # 取号
    # ------------------------------------------------------------------
    def allocate_shipment_no(self, ship_date: Any) -> str:
        """按发货单头类型指向的序列取号（必须在开事务前调用，允许跳号）。"""
        date = str(ship_date or '').strip()
        if _blank(date):
            raise TransferShipmentError(
                '发货日期缺失，无法取号', field_name='ship_date',
                rule='TRS_DATE_REQUIRED')

        from meta.services.document_number_service import (
            DocumentNumberError, DocumentNumberService)
        try:
            return DocumentNumberService(self.ds).allocate_for(
                'transfer_shipment', {'ship_date': date}, required=True)
        except DocumentNumberError as error:
            raise TransferShipmentError(
                str(error), field_name='shipment_no',
                rule='TRS_NUMBER_REQUIRED') from error

    # ------------------------------------------------------------------
    # 建单
    # ------------------------------------------------------------------
    def create(self, transfer_order_id: Any, ship_date: Any,
               lines: List[Dict[str, Any]], carrier_name: Any = None,
               waybill_no: Any = None, remark: Any = None) -> Dict[str, Any]:
        """创建草稿发货单；只校验并落头 / 行，不动调拨行已发量。"""
        if _blank(transfer_order_id):
            raise TransferShipmentError(
                '缺少 transfer_order_id', field_name='transfer_order_id',
                rule='TRS_ORDER_REQUIRED')
        date = str(ship_date or '').strip()
        if _blank(date):
            raise TransferShipmentError(
                '发货日期必填', field_name='ship_date',
                rule='TRS_DATE_REQUIRED')
        items = self._normalize_lines(lines)

        # 取号必须在事务外完成（号段独立提交，回滚不吞号）
        number = self.allocate_shipment_no(date)

        with self.ds.transaction():
            order = self._require_order(transfer_order_id)
            if _status(order.get('status')) != STATUS_RELEASED:
                raise TransferShipmentError(
                    '仅已下达的调拨单可发货', field_name='transfer_order_id',
                    rule='TRS_ORDER_NOT_RELEASED')

            order_lines = self._load_order_lines(order['id'])
            ratio = resolve_tolerance_ratio(self.ds, TOLERANCE_SHIP_PARAM, order)
            for order_line_id, qty in items.items():
                line = order_lines.get(order_line_id)
                if line is None:
                    raise TransferShipmentError(
                        '调拨行 %s 不属于该调拨单' % order_line_id,
                        field_name='transfer_order_line_id',
                        rule='TRS_LINE_NOT_FOUND')
                if _status(line.get('status')) != 'open':
                    raise TransferShipmentError(
                        '调拨行 %s 已关闭 / 已取消，禁止发货' % order_line_id,
                        field_name='transfer_order_line_id',
                        rule='TRS_LINE_NOT_OPEN')
                remain = (_num(line.get('qty')) * (Decimal('1') + ratio)
                          - _num(line.get('qty_shipped')))
                if qty > remain:
                    raise TransferShipmentError(
                        '调拨行 %s 本次发货量 %s 超过可发上限 %s（已发 %s）'
                        % (order_line_id, qty, remain,
                           line.get('qty_shipped') or 0),
                        field_name='qty', rule='TRS_SHIP_QTY_EXCEEDED')

            now = now_str()
            from meta.services.transport_masterdata_service import (
                TransportMasterdataService)
            carrier_fields = TransportMasterdataService(
                self.ds).resolve_carrier_fields(carrier_name=carrier_name)
            if carrier_fields.get('carrier_id') is not None:
                carrier_name = carrier_fields.get('carrier_name')
                cursor = tenant_scoped_execute(self.ds,
                    'INSERT INTO %s (delivery_no, doc_type, direction, order_id, '
                    'order_no, from_location_id, to_location_id, planned_date, '
                    'carrier_id, carrier_name, waybill_no, status, remark, '
                    'created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                    % HEADER_TABLE,
                    [number, DOC_TYPE, DIRECTION, order['id'],
                     order.get('transfer_order_no'),
                     order.get('from_location_id'), order.get('to_location_id'),
                     date, carrier_fields['carrier_id'], carrier_name,
                     waybill_no, STATUS_DRAFT, remark, now, now])
            else:
                cursor = tenant_scoped_execute(self.ds,
                    'INSERT INTO %s (delivery_no, doc_type, direction, order_id, '
                    'order_no, from_location_id, to_location_id, planned_date, '
                    'carrier_name, waybill_no, status, remark, created_at, '
                    'updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                    % HEADER_TABLE,
                    [number, DOC_TYPE, DIRECTION, order['id'],
                     order.get('transfer_order_no'),
                     order.get('from_location_id'), order.get('to_location_id'),
                     date, carrier_name, waybill_no,
                     STATUS_DRAFT, remark, now, now])
            shipment_id = int(getattr(cursor, 'lastrowid', 0) or 0)

            # [T13a] 在途承载模式快照（内部调拨默认 memo，配好库位后可切 inventory）
            apply_transit_defaults(
                self.ds, shipment_id, doc_type=DOC_TYPE, direction=DIRECTION)

            created_lines = []
            line_nos = assign_line_nos(len(items), step=LINE_NO_STEP)
            for line_no, (order_line_id, qty) in zip(line_nos, items.items()):
                order_line = order_lines.get(order_line_id) or {}
                cursor = tenant_scoped_execute(self.ds, 
                    'INSERT INTO %s (delivery_id, line_no, order_line_id, '
                    'item_id, uom_id, planned_qty, status, remark, '
                    'created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)' % LINE_TABLE,
                    [shipment_id, line_no, order_line_id,
                     order_line.get('item_id'), order_line.get('uom_id'),
                     float(qty), STATUS_DRAFT, None, now, now])
                created_lines.append(
                    (order_line_id, qty,
                     int(getattr(cursor, 'lastrowid', 0) or 0)))
            self._write_order_edges(created_lines)

        logger.info('[transfer_shipment] created id=%s order=%s lines=%s',
                    shipment_id, order['id'], len(items))
        return {'id': shipment_id, 'shipment_no': number,
                'status': STATUS_DRAFT, 'transfer_order_id': order['id'],
                'line_count': len(items)}

    def _write_order_edges(self, created_lines) -> None:
        """调拨行 → 调拨发货行（attach 模式，失败降级不阻断建单）。"""
        from meta.core.doc_flow_attach import attach_edge
        for order_line_id, qty, line_id in created_lines:
            if not line_id:
                continue
            attach_edge(
                self.ds, self.platform_ds,
                RULE_ID_TRANSFER_ORDER_LINE_TO_TRANSFER_SHIPMENT_LINE,
                order_line_id, line_id, float(qty),
                target_item=str(line_id), unit='',
                derived_by='transfer_shipment_service')

    # ------------------------------------------------------------------
    # 过账 / 取消
    # ------------------------------------------------------------------
    def post(self, shipment_id: Any) -> Dict[str, Any]:
        """draft → posted：调 ship 累加调拨行已发量，成功后写里程碑事实派生状态。"""
        def load() -> Dict[str, Any]:
            return self._require_header(shipment_id)

        def precheck(header: Dict[str, Any]) -> Dict[str, Any]:
            lines = self._load_lines(header['id'])
            if not lines:
                raise TransferShipmentError(
                    '发货单没有任何行，禁止过账', field_name='lines',
                    rule='TRS_NO_LINES')
            return {'lines': lines}

        def work(header: Dict[str, Any],
                 context: Dict[str, Any]) -> Dict[str, Any]:
            lines = context['lines']
            payload = [{
                'line_id': line.get('transfer_order_line_id'),
                'qty': line.get('qty'),
                'ship_date': header.get('ship_date'),
                'carrier_name': header.get('carrier_name'),
                'waybill_no': header.get('waybill_no'),
            } for line in lines]

            # ship 自带事务与超发守卫；抛错时外层整体回滚，发货单保持 draft
            # [T13b] 传 delivery_id 让调拨发货按发货单在途模式决定是否走 transit 段
            order_result = self.order_service.ship(
                header.get('transfer_order_id'), payload,
                delivery_id=header['id'])

            now = now_str()
            facts = delivery_facts(self.ds, header['id']) or {}
            fields = {
                'shipped_at': (facts.get('shipped_at')
                               or facts.get('planned_date') or now),
                'posted_out_at': now,
            }
            cfg = load_type_config(self.ds, facts.get('document_type_id'),
                                   facts.get('doc_type') or DOC_TYPE,
                                   direction=facts.get('direction') or DIRECTION)
            try:
                advance_milestone(self.ds, header['id'], fields, cfg=cfg,
                                  allowed_from=(STATUS_DRAFT,))
            except DeliveryStateError as error:
                raise TransferShipmentError(
                    '发货单状态已变更，过账失败', field_name='status',
                    rule='TRS_STATE_INVALID') from error
            return {'order_result': order_result, 'lines': lines}

        def state_error(_message: str, current: str) -> TransferShipmentError:
            return TransferShipmentError(
                '仅草稿态发货单可过账', field_name='status',
                rule='TRS_STATE_INVALID')

        outcome = DocumentLifecycleService(self.ds).run_confirmation(
            ConfirmationSpec(
                record_id=shipment_id,
                to_status=STATUS_POSTED,
                load=load,
                from_status=(STATUS_DRAFT,),
                precheck=precheck,
                work=work,
                action='post',
                error=state_error))
        header = outcome.row
        context = outcome.work
        lines = context['lines']
        order_result = context['order_result']
        logger.info('[transfer_shipment] posted id=%s order=%s lines=%s',
                    header['id'], header.get('transfer_order_id'), len(lines))
        return {'id': header['id'], 'shipment_no': header.get('shipment_no'),
                'status': self._view_status(header['id']),
                'transfer_order_id': header.get('transfer_order_id'),
                'fulfillment_status': order_result.get('fulfillment_status'),
                'line_count': len(lines)}

    def cancel(self, shipment_id: Any) -> Dict[str, Any]:
        """draft → cancelled；仅草稿可取消，不触碰调拨单数量。"""
        with self.ds.transaction():
            header = self._require_header(shipment_id)
            if _status(header.get('status')) != STATUS_DRAFT:
                raise TransferShipmentError(
                    '仅草稿态发货单可取消', field_name='status',
                    rule='TRS_STATE_INVALID')

            now = now_str()
            if 'cancelled_at' in table_columns(self.ds, HEADER_TABLE):
                try:
                    advance_milestone(
                        self.ds, header['id'], {'cancelled_at': now},
                        allowed_from=(STATUS_DRAFT,))
                except DeliveryStateError as error:
                    raise TransferShipmentError(
                        '仅草稿态发货单可取消', field_name='status',
                        rule='TRS_STATE_INVALID') from error
            else:
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET status = ?, updated_at = ? '
                    'WHERE id = ? AND doc_type = ?'
                    % HEADER_TABLE,
                    [STATUS_CANCELLED, now, header['id'], DOC_TYPE])
            # 取消 → 释放调拨行被本发货行占用的量（边保留，视图不计）
            line_ids = [row['id'] for row in tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE delivery_id = ?' % LINE_TABLE,
                [header['id']])]
            release_target_edges(
                self.ds, 'transfer_shipment_line', line_ids,
                reversed_by='transfer_shipment_service.cancel')

        logger.info('[transfer_shipment] cancelled id=%s', header['id'])
        return {'id': header['id'], 'shipment_no': header.get('shipment_no'),
                'status': self._view_status(header['id'])}

    def _view_status(self, shipment_id: Any) -> str:
        """回查兼容视图状态（internal departure 的 shipped → posted 由视图映射）。"""
        rows = tenant_scoped_query(self.ds, 
            'SELECT status FROM transfer_shipments WHERE id = ?', [shipment_id])
        return str(rows[0].get('status')) if rows else ''

    # ------------------------------------------------------------------
    # 入参归一
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_lines(lines: Optional[List[Dict[str, Any]]
                                    ]) -> Dict[Any, Decimal]:
        """同一调拨行多次出现时按合计处理（与 TO ship 同口径）。"""
        items: Dict[Any, Decimal] = {}
        for item in (lines or []):
            item = dict(item or {})
            line_id = (item.get('transfer_order_line_id')
                       or item.get('line_id'))
            if _blank(line_id):
                raise TransferShipmentError(
                    '发货行缺少 transfer_order_line_id',
                    field_name='transfer_order_line_id',
                    rule='TRS_LINE_REQUIRED')
            qty = _dec(item.get('qty'))
            if qty <= 0:
                raise TransferShipmentError(
                    '发货数量必须大于 0', field_name='qty',
                    rule='TRS_QTY_POSITIVE')
            items = add_quantity(items, line_id, qty)
        if not items:
            raise TransferShipmentError(
                '发货单至少需要一行', field_name='lines',
                rule='TRS_NO_LINES')
        return items

    # ------------------------------------------------------------------
    # 读取 / 校验（可覆写，便于单测注入）
    # ------------------------------------------------------------------
    def _load_header(self, shipment_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(shipment_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT %s FROM %s WHERE id = ? AND doc_type = ?'
            % (_HEADER_COLUMNS, HEADER_TABLE), [shipment_id, DOC_TYPE])
        return rows[0] if rows else None

    def _require_header(self, shipment_id: Any) -> Dict[str, Any]:
        header = self._load_header(shipment_id)
        if header is None:
            raise TransferShipmentError('发货单不存在', field_name='id',
                                        rule='TRS_NOT_FOUND')
        return header

    def _load_lines(self, shipment_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(self.ds, 
            'SELECT %s FROM %s WHERE delivery_id = ? '
            'ORDER BY line_no, id' % (_LINE_COLUMNS, LINE_TABLE),
            [shipment_id])

    def _require_order(self, transfer_order_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, transfer_order_no, document_type_id, status, '
            'from_org_id, to_org_id, from_location_id, to_location_id '
            'FROM %s WHERE id = ?' % TO_TABLE,
            [transfer_order_id])
        if not rows:
            raise TransferShipmentError('调拨单不存在',
                                        field_name='transfer_order_id',
                                        rule='TRS_ORDER_NOT_FOUND')
        return rows[0]

    def _load_order_lines(self, transfer_order_id: Any) -> Dict[Any, Dict[str, Any]]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, transfer_order_id, item_id, uom_id, qty, '
            'qty_shipped, status '
            'FROM %s WHERE transfer_order_id = ?' % TOL_TABLE,
            [transfer_order_id])
        return {row.get('id'): row for row in rows}


__all__ = ['TransferShipmentError', 'TransferShipmentService',
           'TransferOrderError']
