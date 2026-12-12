# -*- coding: utf-8 -*-
"""LoadMixin：加载 / 读模型（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

from meta.core.line_reader import load_lines
from meta.services.vendor_invoice_match.helpers import (
    ANCHOR_SOURCE_OBJECT,
    ANCHOR_SPECS,
    AnchorSpec,
    Any,
    Dict,
    ERR_LEDGER_VIEW_MISSING,
    ERR_SOURCE_STATUS,
    LEDGER_VIEW,
    List,
    MODE_CONSIGNMENT_BASED,
    MODE_GR_BASED,
    MODE_PO_BASED,
    MODE_SHIPMENT_BASED,
    Optional,
    PO_STATUS_BILLABLE,
    RECEIPT_STATUS_MATCHABLE,
    SHIPMENT_STATUS_MATCHABLE,
    VendorInvoiceError,
    _delivery_line_table,
    _delivery_table,
    _f,
    _header_table,
    _int,
    _line_table,
    _order_line_table,
    _order_table,
    _receipt_line_table,
    _receipt_table,
    _s,
    _schedule_table,
    _shipment_line_table,
    apply_tenant_scope,
    line_available,
    logger,
    tenant_condition,
)


class LoadMixin:
    # ------------------------------------------------------------------ 数据源
    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def platform_ds(self):
        if self._platform_ds is not None:
            return self._platform_ds
        try:
            from meta.core.datasource import get_platform_data_source
            return get_platform_data_source()
        except Exception:
            return self.ds

    # ------------------------------------------------------------------ 基础查询
    def _rows(self, sql: str, params: Optional[list] = None,
              table: str = '') -> List[Dict[str, Any]]:
        try:
            if table:
                sql, params = apply_tenant_scope(
                    sql, list(params or []), table, data_source=self.ds)
            return self.ds.query(sql, params or []) or []
        except Exception as exc:  # 表缺失等场景按空处理，由调用方给业务错误
            logger.warning('[vendor_invoice] query failed: %s | %s', sql, exc)
            return []

    def _one(self, sql: str, params: Optional[list] = None,
             table: str = '') -> Optional[Dict[str, Any]]:
        rows = self._rows(sql, params, table)
        return rows[0] if rows else None

    def _columns(self, table: str) -> set:
        try:
            return set(self.ds.get_table_columns(table) or [])
        except Exception:
            return set()

    def _require_header(self, invoice_id: Any) -> Dict[str, Any]:
        if not invoice_id:
            raise VendorInvoiceError('缺少采购发票 ID', 'VI_NOT_FOUND', 'id')
        row = self._one('SELECT * FROM {0} WHERE id = ?'.format(_header_table()), [_int(invoice_id)],
                        _header_table())
        if not row:
            raise VendorInvoiceError('采购发票不存在: {0}'.format(invoice_id), 'VI_NOT_FOUND', 'id')
        return row

    def _load_lines(self, invoice_id: Any) -> List[Dict[str, Any]]:
        try:
            return load_lines(self.ds, 'vendor_invoice', _int(invoice_id))
        except Exception as exc:  # 表缺失等场景按空处理，由调用方给业务错误
            logger.warning('[vendor_invoice] load lines failed: %s', exc)
            return []

    def _load_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_line_table()), [_int(line_id)],
                         _line_table())

    def _schedule(self, schedule_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_schedule_table()), [_int(schedule_id)],
                         _schedule_table())

    def _order_line(self, order_line_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_order_line_table()), [_int(order_line_id)],
                         _order_line_table())

    def _order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_order_table()), [_int(order_id)],
                         _order_table())

    def _receipt_line(self, receipt_line_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_receipt_line_table()), [_int(receipt_line_id)],
                         _receipt_line_table())

    def _shipment_line(self, shipment_line_id: Any) -> Optional[Dict[str, Any]]:
        """直发锚点：shipment_lines 为 delivery_lines 只读视图（qty = planned_qty）。"""
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_shipment_line_table()),
                         [_int(shipment_line_id)], _shipment_line_table())

    def _delivery(self, delivery_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_delivery_table()),
                         [_int(delivery_id)], _delivery_table())

    # ------------------------------------------------------------------ 工序委外（GAP-02）
    def _subcontract_delivery_line(self, delivery_line_id: Any
                                   ) -> Optional[Dict[str, Any]]:
        """委外收货行（`delivery_lines` + `doc_type='subcontract_receipt'`）。

        委外收货不走 `receipt_lines`，发票行以 `receipt_line_id` 存
        `delivery_lines.id`（与 R-OS-17 `_assert_not_invoiced` 同口径）。
        """
        if not delivery_line_id:
            return None
        # join 查询的 tenant 谓词需限定别名，否则与 deliveries.tenant_id 歧义
        where, tenant_params = tenant_condition(
            _delivery_line_table(), data_source=self.ds, column_prefix='dl.')
        clause = (' AND ' + where) if where else ''
        sql = (
            'SELECT dl.* FROM {delivery_line} dl '
            'JOIN {delivery} d ON d.id = dl.delivery_id '
            "WHERE dl.id = ? AND d.doc_type = 'subcontract_receipt'{clause}"
        ).format(delivery_line=_delivery_line_table(),
                 delivery=_delivery_table(), clause=clause)
        return self._one(sql, [_int(delivery_line_id)] + tenant_params)

    def _subcontract_po_line(self, order_line_id: Any
                             ) -> Optional[Dict[str, Any]]:
        """委外工序 PO 行（`subcontract_scope='operation'`）。"""
        if not order_line_id:
            return None
        row = self._order_line(order_line_id)
        if row and str(row.get('subcontract_scope') or '') == 'operation':
            return row
        return None

    def _consignment_settlement_line(self,
                                     settlement_line_id: Any) -> Optional[Dict[str, Any]]:
        """寄售结算行（发票行的唯一应付锚点，1:1 指向消耗行）。"""
        return self._one('SELECT * FROM consignment_settlement_lines WHERE id = ?',
                         [_int(settlement_line_id)],
                         'consignment_settlement_lines')

    def _consignment_consumption_line(self,
                                      settlement_line_id: Any) -> Optional[Dict[str, Any]]:
        """结算行 → 消耗行（数量 / 单价快照的唯一事实）。"""
        row = self._consignment_settlement_line(settlement_line_id)
        if not row:
            return None
        return self._one(
            'SELECT * FROM consignment_consumption_lines WHERE id = ?',
            [_int(row.get('consumption_line_id'))],
            'consignment_consumption_lines')

    def _consignment_settlement(self,
                                settlement_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM consignment_settlements WHERE id = ?',
                         [_int(settlement_id)], 'consignment_settlements')

    def _consumed_qty(self, source_bo: str, source_id: Any, pool: str) -> float:
        """已消耗量（含红字冲减），口径与 v_doc_flow_consumed_qty 一致。"""
        rows = self._rows(
            'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
            'WHERE source_bo = ? AND source_id = ? AND pool = ?',
            [source_bo, str(source_id), pool],
        )
        return sum(_f(r.get('consumed_qty')) for r in rows)

    def _assert_source_status(self, schedule_id: Any = None,
                              receipt: Optional[Dict[str, Any]] = None) -> None:
        """R-VI-38：PO 仅 confirmed、收货单仅 posted 可参与匹配（事实约束，不可 override）。"""
        if receipt:
            receipt_id = receipt.get('receipt_id')
            if receipt_id:
                row = self._one(
                    'SELECT status, receipt_no FROM {0} WHERE id = ?'.format(_receipt_table()),
                    [_int(receipt_id)], _receipt_table()) or {}
                status = _s(row.get('status')).lower()
                if status and status not in RECEIPT_STATUS_MATCHABLE:
                    raise VendorInvoiceError(
                        '收货单 {0} 当前状态为 {1}，仅 posted 可匹配'.format(
                            row.get('receipt_no') or receipt_id, status),
                        ERR_SOURCE_STATUS, 'status')
        if not schedule_id:
            return
        schedule = self._schedule(schedule_id) or {}
        order_id = schedule.get('order_id')
        if not order_id:
            return
        order = self._order(order_id) or {}
        status = _s(order.get('status')).lower()
        if status and status not in PO_STATUS_BILLABLE:
            raise VendorInvoiceError(
                '采购订单 {0} 当前状态为 {1}，仅 confirmed 可匹配'.format(
                    order.get('order_no') or order_id, status),
                ERR_SOURCE_STATUS, 'status')

    def _open_qty(self, schedule_id: Any = None, mode: str = MODE_PO_BASED,
                  receipt_line_id: Any = None,
                  shipment_line_id: Any = None,
                  settlement_line_id: Any = None) -> float:
        """可开票余量读取入口（Spec §22.8 G-5）。

        算术唯一实现在视图 `v_supplier_uninvoiced_line`（v405）；本方法只做：
          ① R-VI-38 源单状态守卫（不可 override，保持原顺序）；
          ② 锚点 → (source_object, source_line_id) 路由；
          ③ 读视图 `open_qty`，并沿用既有 `max(..., 0)` 语义（匹配只消费非负余量）。
        视图保留原始负值，供 `v_vendor_invoice_negative_open` 与台账告警使用。
        """
        if mode == MODE_CONSIGNMENT_BASED:
            if not settlement_line_id:
                return 0.0
            return self._open_qty_from_view(MODE_CONSIGNMENT_BASED, settlement_line_id)
        if mode == MODE_GR_BASED:
            if not receipt_line_id:
                return 0.0
            receipt = self._receipt_line(receipt_line_id) or {}
            self._assert_source_status(receipt.get('schedule_id'), receipt)
            return self._open_qty_from_view(MODE_GR_BASED, receipt_line_id)
        if mode == MODE_SHIPMENT_BASED:
            if not shipment_line_id:
                return 0.0
            shipment = self._shipment_line(shipment_line_id) or {}
            self._assert_shipment_status(shipment)
            return self._open_qty_from_view(MODE_SHIPMENT_BASED, shipment_line_id)
        if not schedule_id:
            return 0.0
        self._assert_source_status(schedule_id)
        return self._open_qty_from_view(MODE_PO_BASED, schedule_id)

    def _open_qty_from_view(self, mode: str, anchor_id: Any) -> float:
        """按模式路由到台账视图读取 open_qty；视图缺失即硬错，不静默回退旧公式。"""
        source_object = ANCHOR_SOURCE_OBJECT.get(mode)
        if not source_object:
            return 0.0
        sql = ('SELECT open_qty FROM {0} WHERE source_object = ? '
               'AND source_line_id = ?').format(LEDGER_VIEW)
        try:
            rows = self.ds.query(sql, [source_object, _int(anchor_id)])
        except Exception as exc:
            logger.error('[vendor_invoice] ledger view unavailable: %s', exc)
            raise VendorInvoiceError(
                '待开票台账视图 {0} 不可用，请先执行迁移 v405'.format(LEDGER_VIEW),
                ERR_LEDGER_VIEW_MISSING, 'open_qty')
        if not rows:
            return 0.0
        return float(line_available(rows[0].get('open_qty')))

    def _open_qty_for(self, spec: AnchorSpec, anchor_id: Any) -> float:
        """按锚点描述符取可开票余量（复用 `_open_qty` 唯一实现）。"""
        if spec.open_kwarg == 'schedule_id':
            return self._open_qty(anchor_id, spec.mode)
        return self._open_qty(None, spec.mode, **{spec.open_kwarg: anchor_id})

    def _anchor_targets(self, line: Dict[str, Any]) -> List[tuple]:
        """按 ANCHOR_SPECS 解析行上的锚点 → [(spec, anchor_id, open_qty)]。"""
        targets: List[tuple] = []
        for spec in ANCHOR_SPECS:
            anchor_id = line.get(spec.field)
            if not anchor_id:
                continue
            targets.append((spec, anchor_id, self._open_qty_for(spec, anchor_id)))
        return targets

    def _assert_shipment_status(self, shipment: Dict[str, Any]) -> None:
        """直发锚点状态守卫：发运行及其发运单必须已发货 / 签收。"""
        if not shipment:
            raise VendorInvoiceError(
                '发运行不存在', 'AP_SHIPMENT_ANCHOR_NOT_FOUND', 'shipment_line_id')
        line_status = _s(shipment.get('status'))
        if line_status not in SHIPMENT_STATUS_MATCHABLE:
            raise VendorInvoiceError(
                '发运行未发货（status=%s）' % (line_status or '-'),
                'AP_SHIPMENT_NOT_SHIPPED', 'shipment_line_id')
        delivery = self._delivery(shipment.get('delivery_id')) or {}
        if _s(delivery.get('status')) not in SHIPMENT_STATUS_MATCHABLE:
            raise VendorInvoiceError(
                '发运单未发货（status=%s）' % (_s(delivery.get('status')) or '-'),
                'AP_SHIPMENT_NOT_SHIPPED', 'shipment_line_id')
