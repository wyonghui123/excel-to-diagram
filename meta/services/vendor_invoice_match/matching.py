# -*- coding: utf-8 -*-
"""MatchingMixin：行匹配 + 边写入（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

from meta.services.vendor_invoice_match.helpers import (
    ADJUSTMENT_DIRECTIONS,
    ADJUSTMENT_INCREASE,
    AnchorSpec,
    Any,
    CATEGORY_ADJUSTMENT,
    CATEGORY_CANCELLATION,
    CATEGORY_CREDIT_MEMO,
    CATEGORY_DEBIT_MEMO,
    CATEGORY_INVOICE,
    CONSIGN_ANCHOR_INVALID,
    CONSIGN_OWNER_MISMATCH,
    CONSIGN_SETTLEMENT_INVALID,
    Dict,
    EDGE_RULE_IDS,
    EPS,
    ERR_UOM,
    List,
    MATCH_EXCEPTION,
    MATCH_MATCHED,
    MATCH_NO_RECEIPT,
    MATCH_OVERRIDDEN,
    MATCH_UNMATCHED,
    MODE_ANCHOR_SPECS,
    MODE_CONSIGNMENT_BASED,
    MODE_GR_BASED,
    MODE_PO_BASED,
    MODE_SHIPMENT_BASED,
    Optional,
    PRICE_SOURCE_ADJUSTMENT,
    PRICE_SOURCE_MANUAL,
    PRICE_SOURCE_PO,
    PRICING_MANUAL,
    PRICING_PO_PRICE,
    PRICING_RECEIPT_PRICE,
    REASON_MANUAL_PRICING,
    REASON_NO_RECEIPT,
    REASON_PRICE,
    REASON_PRICE_UNDER,
    VendorInvoiceError,
    _blank,
    _f,
    _header_table,
    _int,
    _line_table,
    _now,
    _s,
    distribute,
    evaluate,
    first,
    format_reasons,
    json,
    logger,
    parse_reasons,
    quantity_check,
    red_ink_edge,
    round_amount,
)


class MatchingMixin:
    def _normalize_line_anchors(self, header: Dict[str, Any], line: Dict[str, Any]) -> Dict[str, Any]:
        """R-VI-3：按锚点回填 order_line_id / item / uom / po_unit_price 快照。"""
        result = dict(line)
        schedule_id = result.get('schedule_id')
        if schedule_id:
            schedule = self._schedule(schedule_id) or {}
            order_line_id = result.get('order_line_id') or schedule.get('line_id')
            if order_line_id:
                result['order_line_id'] = order_line_id
                po_line = self._order_line(order_line_id) or {}
                # R-VI-3 / §22.8.3：快照一律以源单为准，禁止信任行入参
                result['item_id'] = po_line.get('item_id') or result.get('item_id')
                self._assert_uom_consistent(result, po_line.get('uom_id'))
                result['uom_id'] = po_line.get('uom_id') or result.get('uom_id')
                if po_line.get('unit_price') is not None:
                    result['po_unit_price'] = po_line.get('unit_price')
                if not result.get('line_type_id'):
                    result['line_type_id'] = po_line.get('line_type_id')
        receipt_line_id = result.get('receipt_line_id')
        if receipt_line_id:
            # 委外收货行不在 receipt_lines，回退按 delivery_lines 解析（GAP-02）
            receipt = self._receipt_line(receipt_line_id)
            if not receipt:
                receipt = self._subcontract_delivery_line(receipt_line_id)
            receipt = receipt or {}
            if not result.get('schedule_id') and receipt.get('schedule_id'):
                result['schedule_id'] = receipt.get('schedule_id')
            if not result.get('order_line_id') and receipt.get('order_line_id'):
                result['order_line_id'] = receipt.get('order_line_id')
            result['item_id'] = receipt.get('item_id') or result.get('item_id')
            self._assert_uom_consistent(result, receipt.get('uom_id'))
            result['uom_id'] = receipt.get('uom_id') or result.get('uom_id')
            # gr_based 快照：收货行回填 order_line_id 后仍需取 PO 单价做价格容差比对
            order_line_id = result.get('order_line_id')
            if order_line_id:
                po_line = self._order_line(order_line_id) or {}
                if po_line.get('unit_price') is not None:
                    result['po_unit_price'] = po_line.get('unit_price')
                if not result.get('line_type_id'):
                    result['line_type_id'] = po_line.get('line_type_id')
        settlement_line_id = result.get('consignment_settlement_line_id')
        if settlement_line_id:
            consumption = self._consignment_consumption_line(settlement_line_id) or {}
            if result.get('item_id') in (None, ''):
                result['item_id'] = consumption.get('item_id')
            if result.get('uom_id') in (None, ''):
                result['uom_id'] = consumption.get('uom_id')
            if consumption.get('unit_price') is not None:
                result['po_unit_price'] = consumption.get('unit_price')
        if result.get('item_group_id') in (None, ''):
            result['item_group_id'] = self._item_group_id(result.get('item_id'))
        return self._price_snapshot(header, result)

    def _price_snapshot(self, header: Dict[str, Any],
                        line: Dict[str, Any]) -> Dict[str, Any]:
        """R-VI-27：按锚点快照行价格来源（po / manual / adjustment）。

        · 有 PO 锚（order_line_id + PO 单价）→ po，并记录 po_id / 计划行 / PO 单价；
        · 无 PO 锚 → manual；
        · 调整行（已落库 price_source=adjustment）不覆盖，保留原快照；
        · 历史行（price_source 为空）按锚点近似回填（与 v262 口径一致）。
        空值写 None，不写空串。
        """
        existing = _s(line.get('price_source')).lower()
        if existing == PRICE_SOURCE_ADJUSTMENT:
            return line
        order_line_id = line.get('order_line_id')
        po_price = line.get('po_unit_price')
        trace: Dict[str, Any] = {}
        if order_line_id not in (None, '') and po_price not in (None, ''):
            source = PRICE_SOURCE_PO
            po_line = self._order_line(order_line_id) or {}
            trace = {
                'po_id': _int(po_line.get('order_id')) if po_line.get('order_id') else None,
                'order_line_id': _int(order_line_id),
                'schedule_id': _int(line.get('schedule_id')) if line.get('schedule_id') else None,
                'po_unit_price': float(_f(po_price)),
                'price_source': source,
                'snapshot_at': _now(),
            }
        else:
            source = PRICE_SOURCE_MANUAL
            trace = {'price_source': source, 'snapshot_at': _now()}
        line['price_source'] = source
        line['price_trace'] = json.dumps(trace, ensure_ascii=False, sort_keys=True)
        return line

    def _item_group_id(self, item_id: Any) -> Optional[int]:
        """§22.8.3：item_group_id 由物料反查（四维容差维度，不允许为空锚）。"""
        if item_id in (None, ''):
            return None
        try:
            rows = self.ds.query(
                'SELECT item_group_id FROM items WHERE id = ?', [_int(item_id)])
        except Exception as exc:
            logger.debug('[vendor_invoice] 反查 item_group_id 失败: %s', exc)
            return None
        return rows[0].get('item_group_id') if rows else None

    @staticmethod
    def _line_result(line: Dict[str, Any], *, open_qty: float = 0.0,
                     qty_over: Optional[float] = None,
                     price_diff_amount: Optional[float] = None,
                     price_diff_percent: Optional[float] = None,
                     status: str = MATCH_MATCHED,
                     reasons: Optional[List[str]] = None) -> Dict[str, Any]:
        """匹配结果统一构造（字段契约唯一实现，避免多处同构返回漂移）。"""
        overridden = status == MATCH_OVERRIDDEN
        return {
            'id': line.get('id'),
            'line_no': line.get('line_no'),
            'schedule_id': line.get('schedule_id'),
            'order_line_id': line.get('order_line_id'),
            'receipt_line_id': line.get('receipt_line_id'),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'po_unit_price': line.get('po_unit_price'),
            'price_source': line.get('price_source'),
            'price_trace': line.get('price_trace'),
            'qty': _f(line.get('qty')),
            'open_qty': open_qty,
            'qty_over_receipt': qty_over,
            'price_diff_amount': price_diff_amount,
            'price_diff_percent': price_diff_percent,
            'match_status': status,
            'match_exception_reason':
                None if overridden else format_reasons(reasons or []),
            'override_reason': line.get('override_reason') if overridden else None,
            'overridden_by': line.get('overridden_by') if overridden else None,
            'overridden_at': line.get('overridden_at') if overridden else None,
        }

    def _check_open_qty(self, line: Dict[str, Any], spec: AnchorSpec,
                        anchor_id: Any, qty: float, overridden_now: bool,
                        reasons: List[str], dims: Dict[str, Any]) -> float:
        """数量容差统一校验（R-VI-47）：返回可开票余量。

        超容差硬拦 `VI_QTY_EXCEEDED`（override 后放行）；仅超余量记
        `spec.over_reason`，由状态裁决决定 exception。
        """
        open_qty = self._open_qty_for(spec, anchor_id)
        _, allowed = self._allowed_bounds(open_qty, spec.tolerance_code, **dims)
        # R-VI-47：数量容差只校验上界（不支持 lower/both，避免少开票被误拦）
        allowed = open_qty if allowed is None else allowed
        if not overridden_now:
            reason = first(evaluate([quantity_check(
                'VI_QTY_EXCEEDED',
                '行 {0} 开票数量 {1} 超过可开票余量 {2} + 容差'.format(
                    line.get('line_no'), qty, open_qty),
                qty, allowed, tolerance=EPS, field='qty')]))
            if reason:
                raise VendorInvoiceError(reason['message'], reason['code'],
                                         reason['field'])
        if qty > open_qty + EPS:
            reasons.append(spec.over_reason)
        return open_qty

    def _match_line(self, header: Dict[str, Any], line: Dict[str, Any]) -> Dict[str, Any]:
        mode = self._resolve_match_mode(header)
        # 服务行且不要求服务验收 → 2-way：以订单计划行余量为锚，不等验收单
        if mode == MODE_GR_BASED and self._service_two_way(line):
            mode = MODE_PO_BASED
        pricing = self._resolve_match_pricing_mode(header)
        dims = {
            'org_id': header.get('org_id'),
            'document_type_id': header.get('document_type_id'),
            'line_type_id': line.get('line_type_id'),
            'item_group_id': line.get('item_group_id'),
            # §13.4 M3：供应商级容差覆盖（resolve_param 内前置命中）
            'supplier_account_id': header.get('supplier_account_id'),
        }
        qty = _f(line.get('qty'))
        reasons: List[str] = []
        open_qty = 0.0
        override_reason = line.get('override_reason')
        overridden_by = line.get('overridden_by')
        overridden_at = line.get('overridden_at')
        overridden_now = line.get('match_status') == MATCH_OVERRIDDEN and bool(override_reason)

        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        if self._is_charge_line(line):
            # Spec §22.6：费用行不参与数量 / 价格匹配，只参与头金额与税额校验；
            # 无数量锚点 → qty_over_receipt 恒为 0（豁免收货量核对）。
            return self._line_result(
                line, open_qty=qty, qty_over=0.0,
                status=MATCH_OVERRIDDEN if overridden_now else MATCH_MATCHED)
        if category in (CATEGORY_CREDIT_MEMO, CATEGORY_DEBIT_MEMO,
                        CATEGORY_CANCELLATION, CATEGORY_ADJUSTMENT):
            # 冲销 / 补收类单据按原发票行核销，不做量价匹配；
            # 红字可用量在写边时由 _red_available 兜底，避免超冲。
            return self._line_result(line, open_qty=qty, status=MATCH_MATCHED)

        # 工序委外（GAP-02 / R-OS-09）：按委外结算口径核量核价，
        # 不进入标准 PO/GR 三单匹配分支（委外收货不在 receipt_lines）。
        subcontract_line = self._subcontract_po_line(line.get('order_line_id'))
        if subcontract_line:
            return self._match_subcontract_line(
                header, line, subcontract_line, pricing, dims, qty,
                overridden_now, override_reason, overridden_by, overridden_at)

        no_receipt = False
        if mode == MODE_CONSIGNMENT_BASED:
            settlement_line_id = line.get('consignment_settlement_line_id')
            if not settlement_line_id:
                raise VendorInvoiceError(
                    '按寄售结算匹配需要结算行锚点（行 {0}）'.format(line.get('line_no')),
                    CONSIGN_ANCHOR_INVALID, 'consignment_settlement_line_id')
            settlement_line = self._consignment_settlement_line(settlement_line_id)
            if not settlement_line:
                raise VendorInvoiceError(
                    '寄售结算行不存在: {0}'.format(settlement_line_id),
                    CONSIGN_SETTLEMENT_INVALID, 'consignment_settlement_line_id')
            settlement = self._consignment_settlement(
                settlement_line.get('settlement_id')) or {}
            if _s(settlement.get('status')) != 'issued':
                raise VendorInvoiceError(
                    '寄售结算单未发布（status={0}），不能开票'.format(
                        _s(settlement.get('status')) or '-'),
                    CONSIGN_SETTLEMENT_INVALID, 'consignment_settlement_line_id')
            if _int(settlement.get('supplier_party_id')) != \
                    _int(header.get('supplier_party_id')):
                raise VendorInvoiceError(
                    '寄售结算单供应商与发票供应商不一致',
                    CONSIGN_OWNER_MISMATCH, 'supplier_party_id')
            consumption = self._consignment_consumption_line(settlement_line_id) or {}
            if line.get('item_id') and _int(consumption.get('item_id')) != \
                    _int(line.get('item_id')):
                raise VendorInvoiceError(
                    '结算行物料与发票行不一致（行 {0}）'.format(line.get('line_no')),
                    'VI_ITEM_MISMATCH', 'item_id')
            if line.get('uom_id') and _int(consumption.get('uom_id')) != \
                    _int(line.get('uom_id')):
                raise VendorInvoiceError(
                    '结算行单位与发票行不一致（行 {0}）'.format(line.get('line_no')),
                    ERR_UOM, 'uom_id')
            open_qty = self._check_open_qty(
                line, MODE_ANCHOR_SPECS[MODE_CONSIGNMENT_BASED],
                settlement_line_id, qty, overridden_now, reasons, dims)
            # 价格基线 = 消耗时点快照的协议价（D4：结算不重新取价）
            line = dict(line)
            line['po_unit_price'] = consumption.get('unit_price')
        elif mode == MODE_SHIPMENT_BASED:
            shipment_line_id = line.get('shipment_line_id')
            if not shipment_line_id:
                # 与 gr_based 同构：无发运锚点 → 行例外 no_receipt（可 override）
                no_receipt = True
                reasons.append(REASON_NO_RECEIPT)
            else:
                open_qty = self._check_open_qty(
                    line, MODE_ANCHOR_SPECS[MODE_SHIPMENT_BASED],
                    shipment_line_id, qty, overridden_now, reasons, dims)
        elif mode == MODE_PO_BASED:
            schedule_id = line.get('schedule_id')
            if not schedule_id:
                raise VendorInvoiceError(
                    '按订单匹配需要订单计划行锚点（行 {0}）'.format(line.get('line_no')),
                    'VI_ANCHOR_REQUIRED', 'schedule_id')
            open_qty = self._check_open_qty(
                line, MODE_ANCHOR_SPECS[MODE_PO_BASED], schedule_id,
                qty, overridden_now, reasons, dims)
        else:
            receipt_line_id = line.get('receipt_line_id')
            if not receipt_line_id:
                # R-VI-45：gr_based 无收货锚点 → 行例外 no_receipt（可 override），
                # 兼容「先开票后收货」；不做 VI_ANCHOR_REQUIRED 硬拦。
                no_receipt = True
                reasons.append(REASON_NO_RECEIPT)
            else:
                receipt = self._receipt_line(receipt_line_id) or {}
                receipt_schedule = receipt.get('schedule_id')
                if line.get('schedule_id') and receipt_schedule and \
                        _int(line.get('schedule_id')) != _int(receipt_schedule):
                    raise VendorInvoiceError(
                        '收货行与发票行计划行不一致', 'VI_RECEIPT_SCHEDULE_MISMATCH', 'schedule_id')
                open_qty = self._check_open_qty(
                    line, MODE_ANCHOR_SPECS[MODE_GR_BASED], receipt_line_id,
                    qty, overridden_now, reasons, dims)

        qty_over = max(qty - open_qty, 0.0)

        # 价格比较一律用 22.2 归一后的不含税单价（含税价倒算走金额内核）
        unit_price = self._net_unit_price(header, line)
        po_price = line.get('po_unit_price')
        price_diff_amount = None
        price_diff_percent = None
        if po_price is not None:
            po_price = _f(po_price)
            decimals = self._amount_decimals(header)
            price_diff_amount = float(round_amount(
                (unit_price - po_price) * qty, decimals))
            if po_price > 0:
                price_diff_percent = float(round_amount(
                    (unit_price - po_price) / po_price * 100.0, 4))
                if pricing == PRICING_PO_PRICE:
                    # R-VI-47：方向由 tolerance_direction 决定（默认 upper，仅拦高于 PO 价）
                    lower, upper = self._allowed_bounds(
                        po_price, 'vi_price_tolerance', **dims)
                    if upper is not None and unit_price > upper + EPS:
                        reasons.append(REASON_PRICE)
                    if lower is not None and unit_price < lower - EPS:
                        reasons.append(REASON_PRICE_UNDER)

        if pricing == PRICING_RECEIPT_PRICE:
            raise VendorInvoiceError(
                '暂不支持按收货价定价（receipt_price），请使用 po_price 或 manual',
                'VI_PRICING_MODE_UNSUPPORTED', 'match_pricing_mode')
        if pricing == PRICING_MANUAL:
            # 手工定价：不自动校验，必须 override 才能过账
            if overridden_now:
                status = MATCH_OVERRIDDEN
            elif no_receipt:
                status = MATCH_NO_RECEIPT
            else:
                status = MATCH_UNMATCHED
                reasons = reasons or [REASON_MANUAL_PRICING]
        elif overridden_now:
            # 保留历史放行结论（post 内重算不覆盖人工 override）
            status = MATCH_OVERRIDDEN
        elif no_receipt:
            status = MATCH_NO_RECEIPT
        else:
            status = MATCH_EXCEPTION if reasons else MATCH_MATCHED

        return self._line_result(
            line, open_qty=open_qty,
            qty_over=qty_over if mode in (MODE_GR_BASED, MODE_SHIPMENT_BASED) else None,
            price_diff_amount=price_diff_amount,
            price_diff_percent=price_diff_percent,
            status=status, reasons=reasons)

    def _match_subcontract_line(self, header: Dict[str, Any],
                                line: Dict[str, Any],
                                po_line: Dict[str, Any],
                                pricing: str, dims: Dict[str, Any],
                                qty: float, overridden_now: bool,
                                override_reason: Any, overridden_by: Any,
                                overridden_at: Any) -> Dict[str, Any]:
        """工序委外行匹配（GAP-02 / R-OS-09）。

        · 数量：≤ 该收货行可结算量（`resolve_settlement`，含 R-OS-18 检验终态
          门禁与 R-OS-26 拒收倒冲门禁），超出抛 `OS_SETTLE_QTY_EXCEEDED`；
        · 价格：缺陷档（`settle_defect != good`）单价必须等于档位价，否则抛
          `OS_PRICE_MISMATCH`；good 档沿用 PO 价格容差。
        """
        from meta.services.subcontract_service import (
            SubcontractError,
            SubcontractService,
        )
        receipt_line_id = line.get('receipt_line_id')
        if not receipt_line_id:
            raise VendorInvoiceError(
                '委外结算行缺少收货行锚点（行 {0}）'.format(line.get('line_no')),
                'OS_SETTLE_ANCHOR_INVALID', 'receipt_line_id')
        service = SubcontractService(self.ds)
        try:
            settlement = service.resolve_settlement(receipt_line_id)
        except SubcontractError as exc:
            raise VendorInvoiceError(exc.message, exc.rule, 'receipt_line_id')
        if not settlement.get('settleable'):
            raise VendorInvoiceError(
                '收货行当前处置不可结算（行 {0}）'.format(line.get('line_no')),
                'OS_SETTLE_NOT_ALLOWED', 'qty')
        defect = _s(settlement.get('defect_type')) or 'good'
        tier_price = settlement.get('unit_price')
        available = _f(settlement.get('qty')) - \
            self._subcontract_invoiced_qty(receipt_line_id, line.get('id'))
        if qty > available + EPS:
            raise VendorInvoiceError(
                '结算量超过该缺陷档可结算收货量: 开票 {0} / 可结算 {1}'
                .format(qty, available), 'OS_SETTLE_QTY_EXCEEDED', 'qty')

        unit_price = self._net_unit_price(header, line)
        po_price = line.get('po_unit_price')
        price_diff_amount = None
        price_diff_percent = None
        if po_price is not None:
            po_price = _f(po_price)
            decimals = self._amount_decimals(header)
            price_diff_amount = float(round_amount(
                (unit_price - po_price) * qty, decimals))
            if po_price > 0:
                price_diff_percent = float(round_amount(
                    (unit_price - po_price) / po_price * 100.0, 4))

        reasons: List[str] = []
        if defect != 'good':
            # R-OS-09：非合格档必须取档位价，不允许容差
            if tier_price is None or abs(unit_price - _f(tier_price)) > EPS:
                raise VendorInvoiceError(
                    '缺陷档 {0} 单价必须等于委外价目档位价 {1}（行 {2} 单价 {3}）'
                    .format(defect, tier_price, line.get('line_no'), unit_price),
                    'OS_PRICE_MISMATCH', 'unit_price')
            status = MATCH_OVERRIDDEN if overridden_now else MATCH_MATCHED
        elif pricing == PRICING_MANUAL:
            if overridden_now:
                status = MATCH_OVERRIDDEN
            else:
                status = MATCH_UNMATCHED
                reasons = [REASON_MANUAL_PRICING]
        elif pricing == PRICING_PO_PRICE and po_price is not None and po_price > 0:
            lower, upper = self._allowed_bounds(
                po_price, 'vi_price_tolerance', **dims)
            if upper is not None and unit_price > upper + EPS:
                reasons.append(REASON_PRICE)
            if lower is not None and unit_price < lower - EPS:
                reasons.append(REASON_PRICE_UNDER)
            if overridden_now:
                status = MATCH_OVERRIDDEN
            else:
                status = MATCH_EXCEPTION if reasons else MATCH_MATCHED
        else:
            status = MATCH_OVERRIDDEN if overridden_now else MATCH_MATCHED

        return self._line_result(
            line, open_qty=available, qty_over=0.0,
            price_diff_amount=price_diff_amount,
            price_diff_percent=price_diff_percent,
            status=status, reasons=reasons)

    def _subcontract_invoiced_qty(self, receipt_line_id: Any,
                                  exclude_line_id: Any = None) -> float:
        """同一委外收货行已开票量（仅 submitted / posted，排除红字）。"""
        sql = (
            'SELECT COALESCE(SUM(vil.qty), 0) AS qty '
            'FROM {line} vil JOIN {header} vi ON vi.id = vil.invoice_id '
            'WHERE vil.receipt_line_id = ? '
            "AND vi.status IN ('submitted', 'posted') "
            'AND COALESCE(vi.reversal_of_invoice_id, 0) = 0'
        ).format(line=_line_table(), header=_header_table())
        params: List[Any] = [_int(receipt_line_id)]
        if exclude_line_id not in (None, ''):
            sql += ' AND vil.id <> ?'
            params.append(_int(exclude_line_id))
        rows = self._rows(sql, params)
        return _f(rows[0].get('qty')) if rows else 0.0

    @staticmethod
    def _aggregate(results: List[Dict[str, Any]]) -> tuple:
        """头级聚合（Spec §5.5 / R-VI-44）：异常优先，原因取全部行并集。"""
        statuses = [r.get('match_status') for r in results]
        if MATCH_EXCEPTION in statuses:
            reasons: List[str] = []
            for r in results:
                if r.get('match_status') == MATCH_EXCEPTION:
                    reasons.extend(parse_reasons(r.get('match_exception_reason')))
            return MATCH_EXCEPTION, format_reasons(reasons)
        if statuses and all(s in (MATCH_MATCHED, MATCH_OVERRIDDEN) for s in statuses):
            if MATCH_OVERRIDDEN in statuses:
                reason = next((r.get('override_reason') for r in results
                               if r.get('match_status') == MATCH_OVERRIDDEN), None)
                return MATCH_OVERRIDDEN, reason
            return MATCH_MATCHED, None
        reasons = []
        for r in results:
            if r.get('match_status') in (MATCH_UNMATCHED, MATCH_NO_RECEIPT):
                reasons.extend(parse_reasons(r.get('match_exception_reason')))
        return MATCH_UNMATCHED, format_reasons(reasons)

    def _persist_line_result(self, result: Dict[str, Any]) -> None:
        self.ds.execute(
            'UPDATE {0} SET schedule_id = ?, order_line_id = ?, po_unit_price = ?, '
            'price_source = ?, price_trace = ?, '
            'qty_over_receipt = ?, price_diff_amount = ?, price_diff_percent = ?, '
            'match_status = ?, match_exception_reason = ?, override_reason = ?, '
            'overridden_by = ?, overridden_at = ?, updated_at = ? WHERE id = ?'.format(_line_table()),
            [result.get('schedule_id'), result.get('order_line_id'), result.get('po_unit_price'),
             result.get('price_source'), result.get('price_trace'),
             result.get('qty_over_receipt'), result.get('price_diff_amount'),
             result.get('price_diff_percent'), result.get('match_status'),
             result.get('match_exception_reason'), result.get('override_reason'),
             result.get('overridden_by'), result.get('overridden_at'), _now(), _int(result.get('id'))],
        )

    # ------------------------------------------------------------------ 边写入
    def _write_edges(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        if category in (CATEGORY_CREDIT_MEMO, CATEGORY_CANCELLATION):
            for line in lines:
                if self._is_charge_line(line):
                    continue  # R-VI-29：费用行不写 doc_flow 边
                self._write_credit_red_edges(header, line)
            return

        if category == CATEGORY_DEBIT_MEMO:
            # R-VI-52 / §25.2.3：借项单不写 billing / ap_match 消耗边，
            # 其逆向只影响金额台账与期次（不影响可开票余量）
            return

        if category == CATEGORY_ADJUSTMENT:
            direction = _s(header.get('adjustment_direction'))
            if direction not in ADJUSTMENT_DIRECTIONS:
                raise VendorInvoiceError(
                    '调整方向必须为 increase / decrease', 'VI_ADJUSTMENT_DIRECTION_INVALID',
                    'adjustment_direction')
            original_category = self._adjustment_source_category(header)
            if direction == ADJUSTMENT_INCREASE and original_category != CATEGORY_INVOICE:
                raise VendorInvoiceError(
                    '仅发票原单支持上调调整，当前原单: {0}'.format(original_category or '未知'),
                    'VI_ADJUSTMENT_INCREASE_UNSUPPORTED', 'adjustment_direction')
            for line in lines:
                if self._is_charge_line(line):
                    continue  # R-VI-29：费用行不写 doc_flow 边
                if direction == ADJUSTMENT_INCREASE:
                    self._write_adjustment_increase_edges(header, line)
                elif original_category in (CATEGORY_INVOICE, CATEGORY_ADJUSTMENT):
                    self._write_adjustment_decrease_edges(header, line)
                # 贷项 / 借项原单无正向消耗边：调整只落金额台账与期次
            return

        for line in lines:
            if self._is_charge_line(line):
                continue  # R-VI-29：费用行不写 doc_flow 边
            if self._subcontract_po_line(line.get('order_line_id')):
                # 委外结算行：收货锚点为 delivery_lines，不写标准 receipt_line 消耗边，
                # 可结算量已在 _match_subcontract_line 内校验（GAP-02）。
                continue
            line_id = line.get('id')
            qty = _f(line.get('qty'))
            if qty <= 0 or not line_id:
                continue
            net_amount = _f(line.get('net_amount'))
            unit = _s(line.get('uom_id'))
            overridden = (line.get('match_status') == MATCH_OVERRIDDEN
                          and bool(line.get('override_reason')))

            for spec, anchor_id, open_qty in self._anchor_targets(line):
                self._attach_consumption_edge(
                    line, source_id=anchor_id, rule_id=spec.rule_id,
                    open_qty=open_qty, net_amount=net_amount, unit=unit,
                    overridden=overridden)

    def _adjustment_source_category(self, header: Dict[str, Any]) -> str:
        """R-VI-52：调整单原单类别（increase 仅发票原单可用）。"""
        original_id = header.get('adjustment_of_invoice_id')
        if _blank(original_id):
            return ''
        row = self._one(
            'SELECT document_category FROM {0} WHERE id = ?'.format(_header_table()),
            [_int(original_id)], _header_table())
        return _s(row.get('document_category')) if row else ''

    def _attach_consumption_edge(self, line: Dict[str, Any], *, source_id: Any,
                                 rule_id: str, open_qty: float, net_amount: float,
                                 unit: str, overridden: bool,
                                 qty: Optional[float] = None,
                                 error_code: str = 'VI_QTY_EXCEEDED',
                                 error_message: Optional[str] = None) -> None:
        """写 normal 消耗边（Spec §22.8.2）：超量显式拒绝，禁止 `min(qty, open)` 静默截断。

        容差内超量在匹配阶段已置 exception，post 不会到达这里；人工 override 显式放行，
        按全额写边（边是事实投影，不是判定输入的唯一副本）。
        """
        qty = _f(line.get('qty')) if qty is None else _f(qty)
        if qty > open_qty + EPS and not overridden:
            raise VendorInvoiceError(
                error_message or '行 {0} 开票数量 {1} 超过可开票余量 {2}'.format(
                    line.get('line_no'), qty, open_qty),
                error_code, 'qty')
        from meta.core.doc_flow_attach import attach_edge
        attach_edge(
            self.ds, self.platform_ds, rule_id, source_id, line.get('id'), qty,
            target_item=str(line.get('id')), unit=unit,
            amount=net_amount,
            derived_by='vendor_invoice_match_service',
        )

    def _red_ink_against_original(self, line: Dict[str, Any], *, qty: float,
                                  error_code: str, label: str,
                                  error_prefix: str = '红字冲减失败') -> bool:
        """对原发票行的 active normal 边按 rule 顺序写红字冲减（FIFO 分摊）。

        返回是否写过边；严格校验可冲减总量（Spec §22.8.2 / R-VI-28），
        超出即显式拒绝，不再 `min(qty, available)` 静默少冲。
        """
        original_line_id = line.get('invoice_line_id')
        wrote = False
        for rule_id in EDGE_RULE_IDS:
            edges = self._find_active_edges(rule_id, original_line_id)
            if not edges:
                continue
            limits = [(edge, self._red_available(edge)) for edge in edges]
            total_available = sum(limit for _edge, limit in limits)
            if qty > total_available + EPS:
                raise VendorInvoiceError(
                    '{0}数量 {1} 超过可冲减余量 {2}'.format(
                        label, qty, total_available),
                    error_code, 'qty')
            takes, _shortage = distribute(qty, limits, epsilon=EPS)
            for edge, red_qty in takes:
                try:
                    red_ink_edge(
                        self.ds, edge.get('id'), quantity=float(red_qty),
                        ref_id=str(line.get('id')),
                        derived_by='vendor_invoice_match_service')
                except Exception as exc:  # noqa: BLE001 - 统一转业务异常
                    raise VendorInvoiceError(
                        '{0}: {1}'.format(error_prefix, exc), 'VI_RED_INK_FAILED',
                        'invoice_line_id')
            wrote = True
        return wrote

    def _write_credit_red_edges(self, header: Dict[str, Any], line: Dict[str, Any]) -> None:
        """贷项 / 取消单：对原发票行的 billing / ap_match 边写红字冲减（净额归零）。"""
        qty = abs(_f(line.get('qty')))
        if not line.get('invoice_line_id') or qty <= 0:
            return
        self._red_ink_against_original(
            line, qty=qty, error_code='VI_RED_QTY_EXCEEDED', label='红冲')

    def _write_adjustment_increase_edges(self, header: Dict[str, Any],
                                        line: Dict[str, Any]) -> None:
        """increase：对原行锚点写 normal 边追加消耗（严格校验 open，不截断）。"""
        original_line_id = line.get('invoice_line_id')
        if not original_line_id:
            raise VendorInvoiceError(
                '调整行必须回指原发票行', 'VI_ADJUSTMENT_ANCHOR_REQUIRED', 'invoice_line_id')
        qty = abs(_f(line.get('qty')))
        if qty <= 0:
            return  # 纯金额调整不写边
        original = self._load_line(original_line_id) or {}
        resolved = self._normalize_line_anchors(header, original)
        unit = _s(line.get('uom_id') or resolved.get('uom_id'))
        net_amount = _f(line.get('net_amount'))
        targets = self._anchor_targets(resolved)
        if not targets:
            raise VendorInvoiceError(
                '原发票行没有可追加的订单 / 收货锚点', 'VI_ADJUSTMENT_ANCHOR_MISSING',
                'invoice_line_id')
        for spec, anchor_id, open_qty in targets:
            self._attach_consumption_edge(
                line, source_id=anchor_id, rule_id=spec.rule_id,
                open_qty=open_qty, net_amount=net_amount, unit=unit,
                overridden=False, qty=qty,
                error_code='VI_ADJUSTMENT_EXCEEDED',
                error_message='调整数量 {0} 超过可开票余量 {1}'.format(qty, open_qty))

    def _write_adjustment_decrease_edges(self, header: Dict[str, Any],
                                        line: Dict[str, Any]) -> None:
        """decrease：对原行 active 边写红字冲减（严格校验可用量，不截断）。"""
        original_line_id = line.get('invoice_line_id')
        if not original_line_id:
            raise VendorInvoiceError(
                '调整行必须回指原发票行', 'VI_ADJUSTMENT_ANCHOR_REQUIRED', 'invoice_line_id')
        qty = abs(_f(line.get('qty')))
        if qty <= 0:
            return  # 纯金额调整不写边
        wrote = self._red_ink_against_original(
            line, qty=qty, error_code='VI_ADJUSTMENT_EXCEEDED', label='冲减',
            error_prefix='调整红字冲减失败')
        if not wrote:
            raise VendorInvoiceError(
                '原发票行没有可冲减的过账边', 'VI_ADJUSTMENT_ANCHOR_MISSING', 'invoice_line_id')

    def _find_active_edges(self, rule_id: str, target_line_id: Any) -> List[Dict[str, Any]]:
        """按 id 升序返回该原行的全部 active normal 边（increase 可能追加多条）。

        规则 ID 已唯一确定 source_bo，不再维护第二份来源白名单（曾漏寄售结算行）。
        """
        return self._rows(
            'SELECT id, quantity, rule_id FROM doc_flow_edges '
            'WHERE rule_id = ? '
            "AND target_bo = 'vendor_invoice_line' AND target_id = ? "
            "AND status = 'active' AND quantity_sign = 'normal' AND edge_kind = 'normal' "
            'ORDER BY rowid',
            [rule_id, str(target_line_id)], 'doc_flow_edges',
        )

    def _red_available(self, edge: Dict[str, Any]) -> float:
        rows = self._rows(
            'SELECT COALESCE(SUM(quantity), 0) AS q FROM doc_flow_edges '
            "WHERE status = 'active' AND quantity_sign = 'red' AND derive_key LIKE ?",
            ['red:{0}:%'.format(edge.get('id'))], 'doc_flow_edges',
        )
        red_sum = _f(rows[0].get('q')) if rows else 0.0
        return max(_f(edge.get('quantity')) - red_sum, 0.0)
