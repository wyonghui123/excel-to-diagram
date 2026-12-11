# -*- coding: utf-8 -*-
"""ValidationMixin：校验（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

from datetime import date, timedelta

from meta.core.tenant_sql_guard import tenant_condition

from meta.services.vendor_invoice_match.helpers import (
    ANCHOR_FIELDS,
    ANCHOR_SPECS,
    Any,
    BASE_CURRENCY_CODE,
    CATEGORY_ADJUSTMENT,
    CATEGORY_CREDIT_MEMO,
    CATEGORY_DEBIT_MEMO,
    CATEGORY_INVOICE,
    CHARGE_LINE_TYPE_CODES,
    ControlParameterResolver,
    Decimal,
    Dict,
    EPS,
    ERR_CHARGE_MULTI_PO,
    ERR_EXCHANGE_RATE_REQUIRED,
    ERR_RETURN_EXCEEDED,
    ERR_RETURN_LINE_INVALID,
    ERR_UOM,
    List,
    MATCH_EXCEPTION,
    MATCH_OVERRIDDEN,
    Optional,
    PRICE_SOURCE_MANUAL,
    PRICE_SOURCE_PO,
    QUANTITY_ANCHOR_FIELDS,
    REASON_CHARGE_EXHAUSTED,
    REASON_CHARGE_UNANCHORED,
    REASON_FREIGHT,
    REASON_PO_TAX,
    REASON_PRICE_SOURCE_INCONSISTENT,
    REASON_TAX,
    SCOPE_BO,
    TAX_MODE_LINE_DIRECT,
    TAX_MODE_RATE_CALC,
    VendorInvoiceError,
    _blank,
    _f,
    _header_table,
    _int,
    _line_table,
    _now,
    _order_line_table,
    _order_table,
    _round_tax,
    _s,
    _truthy,
    format_reasons,
    logger,
    parse_reasons,
    round_amount,
    tenant_condition,
)

#: R-VI-56 过账日期窗口兜底（真实取值走 control_parameter_defs 播种的参数）
DEFAULT_PERIOD_OPEN_MONTHS_BACK = 2
DEFAULT_POSTING_DATE_FORWARD_DAYS = 0


class ValidationMixin:
    # ------------------------------------------------------------------ 费用行 / 直录税额（W6）
    def _line_type_code(self, line_type_id: Any) -> str:
        """行类型编码（type_definitions.code）；实例级缓存，查不到返回空串。"""
        if not line_type_id:
            return ''
        key = _int(line_type_id)
        if key not in self._line_type_cache:
            row = self._one(
                'SELECT code FROM type_definitions WHERE id = ?', [key],
                'type_definitions') or {}
            self._line_type_cache[key] = _s(row.get('code'))
        return self._line_type_cache[key]

    def _is_charge_line(self, line: Dict[str, Any]) -> bool:
        """费用行判定（Spec §22.6）：freight / surcharge / discount 三类行类型。"""
        return self._line_type_code(line.get('line_type_id')) in CHARGE_LINE_TYPE_CODES

    def _resolve_tax_settings(self, header: Dict[str, Any]):
        """税模式与税额绝对容差（Spec §22.10）：四维命中 → 定义默认。"""
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
        }
        mode, tolerance = '', None
        try:
            resolver = ControlParameterResolver(self.ds)
            mode = _s(resolver.resolve('vi_tax_mode', dims))
            tolerance = resolver.resolve('vi_tax_tolerance_abs', dims)
        except Exception as exc:
            logger.warning('[vendor_invoice] resolve tax settings failed: %s', exc)
        if mode not in (TAX_MODE_LINE_DIRECT, TAX_MODE_RATE_CALC):
            mode = TAX_MODE_LINE_DIRECT
        # 默认值唯一来源 = control_parameter_defs.default_value（v264 播种）；
        # 定义缺失时按 0 严格校验，不在代码里复制政策默认值。
        return mode, (_f(tolerance) if tolerance not in (None, '') else 0.0)

    def _tax_rounding(self, line: Dict[str, Any]) -> Optional[str]:
        tax_code_id = line.get('tax_code_id')
        if not tax_code_id:
            return None
        rows = self._rows('SELECT rounding FROM tax_codes WHERE id = ?',
                          [_int(tax_code_id)], 'tax_codes')
        return _s(rows[0].get('rounding')) if rows else None

    def _line_tax_mismatch(self, header: Dict[str, Any], line: Dict[str, Any],
                           decimals: int) -> bool:
        """直录税额校验（Spec §22.2 规则 2）：|tax − R(net×r/100)| ≤ viable 容差。"""
        mode, tolerance = self._resolve_tax_settings(header)
        if mode != TAX_MODE_LINE_DIRECT or _truthy(line.get('price_includes_tax')):
            return False
        declared = line.get('tax_amount')
        rate = line.get('tax_rate_percent')
        if declared in (None, '') or rate in (None, ''):
            return False
        net = line.get('net_amount')
        if net in (None, ''):
            net = _f(line.get('qty')) * _f(line.get('unit_price'))
        expected = _round_tax(
            Decimal(str(_f(net))) * Decimal(str(_f(rate))) / Decimal('100'),
            decimals, self._tax_rounding(line))
        return abs(Decimal(str(_f(declared))) - expected) > Decimal(str(tolerance))

    def _validate_line_tax(self, header: Dict[str, Any], lines: List[Dict[str, Any]],
                           results: List[Dict[str, Any]]) -> None:
        """行级税额异常：invoice / debit_memo / adjustment 直录超容差置 exception（可 override）。

        调整行同样按「新净额 × 原税率」校验（Spec §22.5 T1 容差校验 / §22.7）。
        R-VI-46：开启 vi_po_tax_compare 时追加「发票税额 vs PO 行税率重算」比对。
        """
        if _s(header.get('document_category')) not in (
                CATEGORY_INVOICE, CATEGORY_DEBIT_MEMO, CATEGORY_ADJUSTMENT):
            return
        decimals = self._amount_decimals(header)
        for line, result in zip(lines, results):
            if result.get('match_status') == MATCH_OVERRIDDEN:
                continue
            reasons: List[str] = []
            if self._line_tax_mismatch(header, line, decimals):
                reasons.append(REASON_TAX)
            if self._po_tax_mismatch(header, line, decimals):
                reasons.append(REASON_PO_TAX)
            if not reasons:
                continue
            merged = parse_reasons(result.get('match_exception_reason')) + reasons
            result['match_status'] = MATCH_EXCEPTION
            result['match_exception_reason'] = format_reasons(merged)
            result['tax_mismatch'] = True

    def _po_tax_mismatch(self, header: Dict[str, Any], line: Dict[str, Any],
                         decimals: int) -> bool:
        """R-VI-46：expected_tax = R(行不含税金额 × PO 行税率)，偏差 > vi_tax_tolerance_abs。"""
        if not self._po_tax_compare(header):
            return False
        order_line_id = line.get('order_line_id')
        if not order_line_id:
            return False
        po_line = self._order_line(order_line_id) or {}
        rate = po_line.get('tax_rate_percent')
        if rate in (None, ''):
            return False
        declared = line.get('tax_amount')
        if declared in (None, ''):
            return False
        net = line.get('net_amount')
        if net in (None, ''):
            net = _f(line.get('qty')) * _f(line.get('unit_price'))
        expected = round_amount(
            Decimal(str(_f(net))) * Decimal(str(_f(rate))) / Decimal('100'), decimals)
        _, tolerance = self._resolve_tax_settings(header)
        return abs(Decimal(str(_f(declared))) - expected) > Decimal(str(tolerance))

    def _po_tax_compare(self, header: Dict[str, Any]) -> bool:
        """R-VI-46 开关解析（布尔参数不能用 _f 归一，否则 'true' → 0）。"""
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
            'line_type_id': 0,
            'item_group_id': 0,
        }
        try:
            value = ControlParameterResolver(self.ds).resolve('vi_po_tax_compare', dims)
        except Exception as exc:
            logger.warning('[vendor_invoice] resolve vi_po_tax_compare failed: %s', exc)
            return False
        return _truthy(value)

    def _charge_line_type_ids(self) -> List[int]:
        codes = sorted(CHARGE_LINE_TYPE_CODES)
        rows = self._rows(
            'SELECT id FROM type_definitions WHERE code IN ({0})'.format(
                ','.join('?' * len(codes))), codes, 'type_definitions')
        return [_int(row.get('id')) for row in rows
                if row.get('id') not in (None, '')]

    def _line_order_id(self, line: Dict[str, Any]) -> Optional[int]:
        """非费用行 → 采购订单 id（order_line → schedule → receipt 三级兜底）。"""
        order_line_id = line.get('order_line_id')
        if not order_line_id:
            schedule_id = line.get('schedule_id')
            if schedule_id:
                order_line_id = (self._schedule(schedule_id) or {}).get('line_id')
            if not order_line_id and line.get('receipt_line_id'):
                receipt = self._receipt_line(line.get('receipt_line_id')) or {}
                order_line_id = receipt.get('order_line_id')
                if not order_line_id and receipt.get('schedule_id'):
                    order_line_id = (self._schedule(receipt.get('schedule_id'))
                                     or {}).get('line_id')
        if not order_line_id:
            return None
        order_id = (self._order_line(order_line_id) or {}).get('order_id')
        return _int(order_id) if order_id not in (None, '') else None

    def _posted_charge_total(self, order_id: int) -> float:
        """R-VI-41：同一 PO 已过账发票（含反向红字贷项）的费用行净额合计。"""
        type_ids = self._charge_line_type_ids()
        if not type_ids or not order_id:
            return 0.0
        placeholders = ','.join('?' * len(type_ids))
        sql = (
            'SELECT COALESCE(SUM(l.net_amount), 0) AS total '
            'FROM {0} l JOIN {1} h ON h.id = l.invoice_id '
            "WHERE h.status IN ('posted', 'reversed') "
            "AND h.document_category IN ('invoice', 'credit_memo') "
            'AND l.line_type_id IN ({2}) '
            'AND EXISTS (SELECT 1 FROM {0} g WHERE g.invoice_id = h.id '
            'AND g.order_line_id IN (SELECT id FROM {3} WHERE order_id = ?))'.format(
                _line_table(), _header_table(), placeholders, _order_line_table()))
        params = list(type_ids) + [_int(order_id)]
        line_clause, line_params = tenant_condition(
            _line_table(), self.ds, column_prefix='l.')
        header_clause, header_params = tenant_condition(
            _header_table(), self.ds, column_prefix='h.')
        for clause in (line_clause, header_clause):
            if clause:
                sql += ' AND ' + clause
        params.extend(line_params + header_params)
        rows = self._rows(sql, params) or []
        return _f(rows[0].get('total')) if rows else 0.0

    def _mark_charge_exception(self, lines: List[Dict[str, Any]],
                               results: List[Dict[str, Any]], reason: str) -> None:
        """费用行例外（R-VI-41/42）：行级标记，已 override 的行不覆盖。"""
        for line, result in zip(lines, results):
            if not self._is_charge_line(line):
                continue
            if result.get('match_status') == MATCH_OVERRIDDEN:
                continue
            merged = parse_reasons(result.get('match_exception_reason')) + [reason]
            result['match_status'] = MATCH_EXCEPTION
            result['match_exception_reason'] = format_reasons(merged)

    def _validate_charge_reconciliation(self, header: Dict[str, Any],
                                        lines: List[Dict[str, Any]],
                                        results: List[Dict[str, Any]]) -> str:
        """费用行合计 vs PO 头附加费 / 折扣（Spec §22.6 / §24 R-VI-39~42）。

        · R-VI-39：费用发票的非费用行锚定 PO 必须唯一；多 PO 且费用非 0 → 硬错；
        · R-VI-40：target = header_surcharge_amount + header_discount_amount（折扣负值存储），
          禁止「附加费非 0 就不看折扣」的回退；超 vi_freight_tolerance_abs 返回异常码；
        · R-VI-41：同一 PO 已过账费用合计超上限 → 行例外 VI_CHARGE_EXHAUSTED（可 override）；
        · R-VI-42：无 PO 锚点的费用发票合计非 0 → 行例外 VI_CHARGE_UNANCHORED（可 override）。
        """
        if _s(header.get('document_category')) != CATEGORY_INVOICE:
            return ''
        charge_lines = [line for line in lines if self._is_charge_line(line)]
        if not charge_lines:
            return ''
        tolerance = self.resolve_param(
            'vi_freight_tolerance_abs', default=0.0,
            org_id=header.get('org_id'), document_type_id=header.get('document_type_id'),
            supplier_account_id=header.get('supplier_account_id'))
        total = sum(_f(line.get('net_amount')) for line in charge_lines)
        order_ids: List[int] = []
        for line in lines:
            if self._is_charge_line(line):
                continue
            order_id = self._line_order_id(line)
            if order_id and order_id not in order_ids:
                order_ids.append(order_id)
        if not order_ids:
            if abs(total) > tolerance + EPS:
                self._mark_charge_exception(
                    lines, results, REASON_CHARGE_UNANCHORED)
            return ''
        targets: Dict[int, float] = {}
        for order_id in order_ids:
            order = self._one(
                'SELECT header_surcharge_amount, header_discount_amount '
                'FROM {0} WHERE id = ?'.format(_order_table()), [_int(order_id)],
                _order_table()) or {}
            targets[order_id] = (_f(order.get('header_surcharge_amount'))
                                 + _f(order.get('header_discount_amount')))
        if len(order_ids) > 1:
            if abs(total) > tolerance + EPS or \
                    any(abs(value) > tolerance + EPS for value in targets.values()):
                raise VendorInvoiceError(
                    '费用行无法归属到多张采购订单（{0} 张），请按 PO 拆票'.format(
                        len(order_ids)), ERR_CHARGE_MULTI_PO, 'line_type_id')
            return ''
        order_id = order_ids[0]
        target = targets[order_id]
        if abs(total - target) > tolerance + EPS:
            logger.info('[vendor_invoice] charge lines %s vs PO header %s over tolerance %s',
                        total, target, tolerance)
            return REASON_FREIGHT
        used = self._posted_charge_total(order_id)
        if abs(used + total) > abs(target) + tolerance + EPS:
            logger.info('[vendor_invoice] charge lines exhausted: used %s + current %s > %s',
                        used, total, abs(target))
            self._mark_charge_exception(lines, results, REASON_CHARGE_EXHAUSTED)
        return ''

    # ------------------------------------------------------------------ 校验
    def _validate_anchors(self, lines: List[Dict[str, Any]]) -> None:
        """R-VI-2：schedule / receipt_line / shipment_line / settlement_line /
        invoice_line / return_line 锚点至多一个。"""
        for line in lines:
            anchors = [line.get(k) for k in ANCHOR_FIELDS]
            if len([a for a in anchors if a]) > 1:
                # 允许「订单计划行 + 一个数量锚点」并存（gr_based / shipment_based 追踪），
                # 但两个数量锚点、或冲销锚点混用禁止。
                schedule_id = bool(line.get('schedule_id'))
                quantity_anchors = [bool(line.get(k))
                                    for k in QUANTITY_ANCHOR_FIELDS]
                others = bool(line.get('invoice_line_id')) or bool(line.get('return_line_id'))
                allowed_pair = (schedule_id and sum(quantity_anchors) == 1 and not others)
                if not allowed_pair:
                    raise VendorInvoiceError(
                        '行 {0} 匹配锚点互斥'.format(line.get('line_no')), 'VI_ANCHOR_CONFLICT', 'anchor')
            # Spec §22.6：费用行不挂数量锚点（订单排程 / 收货行 / 发运行 / 结算行）
            if self._is_charge_line(line) and any(
                    line.get(spec.field) for spec in ANCHOR_SPECS):
                raise VendorInvoiceError(
                    '费用行 {0} 不得挂采购订单 / 收货 / 发运 / 结算锚点'.format(line.get('line_no')),
                    'VI_ANCHOR_CONFLICT', 'anchor')

    def _source_kind(self, line: Dict[str, Any]) -> str:
        for spec in ANCHOR_SPECS:
            if line.get(spec.field):
                return spec.source_bo
        if line.get('invoice_line_id'):
            return 'invoice_line'
        if line.get('return_line_id'):
            return 'return_line'
        return 'manual'

    def _line_source_policy(self) -> Dict[str, Any]:
        """读取 YAML `line_source_policy`（元数据单一事实源，Spec §4.3）。"""
        from meta.core.yaml_loader import (
            get_meta_object,
            get_yaml_schema_dir,
            register_from_directory,
        )

        meta = get_meta_object(SCOPE_BO)
        if meta is None:
            try:
                register_from_directory(get_yaml_schema_dir())
            except Exception:  # pragma: no cover - 元数据损坏属部署故障
                logger.exception('加载 %s 元数据失败，行来源策略未启用', SCOPE_BO)
            meta = get_meta_object(SCOPE_BO)
        raw = dict(getattr(meta, 'line_source_policy', None) or {}) if meta else {}
        return {
            str(category): {str(kind) for kind in (kinds or [])}
            for category, kinds in raw.items()
        }

    def _validate_source_policy(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        allowed = self._line_source_policy().get(category)
        if allowed is None:
            raise VendorInvoiceError('未知单据类别: {0}'.format(category), 'VI_SOURCE_POLICY', 'document_category')
        for line in lines:
            kind = self._source_kind(line)
            if line.get('schedule_id') and line.get('receipt_line_id'):
                kinds = {'purchase_order_schedule', 'receipt_line'}
            else:
                kinds = {kind}
            if not kinds.issubset(allowed):
                raise VendorInvoiceError(
                    '行 {0} 来源 {1} 不被 {2} 允许（允许: {3}）'.format(
                        line.get('line_no'), ','.join(sorted(kinds)), category, ','.join(sorted(allowed))),
                    'VI_SOURCE_POLICY', 'line_source_policy')

    def _validate_price_source_consistency(self, header: Dict[str, Any],
                                           normalized: List[Dict[str, Any]],
                                           results: List[Dict[str, Any]]) -> None:
        """R-VI-27：同一单据内 po / manual 价格来源混用 → 未放通行置异常。

        调整单整单 price_source=adjustment，不参与混用判定。
        已 override 的行保留人工放行结论，不降级（与 post 内重算口径一致）。
        """
        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        if category == CATEGORY_ADJUSTMENT:
            return
        # 费用行不参与价格来源混用判定（Spec §22.6：无 PO 锚点 → manual）
        priced = [line for line in normalized if not self._is_charge_line(line)]
        sources = {_s(line.get('price_source')) for line in priced} - {''}
        if not ({PRICE_SOURCE_PO, PRICE_SOURCE_MANUAL} <= sources):
            return
        for line, result in zip(normalized, results):
            if self._is_charge_line(line):
                continue
            if result.get('match_status') == MATCH_OVERRIDDEN:
                continue
            result['match_status'] = MATCH_EXCEPTION
            result['match_exception_reason'] = REASON_PRICE_SOURCE_INCONSISTENT

    def _validate_direction(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-17：一次匹配只能同 direction（贷项行方向必须与头相反）。

        借项单（debit_memo）按原发票行补收，方向与原票一致，不适用本规则。
        """
        if _s(header.get('document_category')) in (CATEGORY_DEBIT_MEMO, CATEGORY_ADJUSTMENT):
            return
        header_direction = _int(header.get('direction')) or 1
        for line in lines:
            if line.get('invoice_line_id'):
                original = self._load_line(line.get('invoice_line_id'))
                if original:
                    original_header = self._one(
                        'SELECT direction, document_category FROM {0} WHERE id = ?'.format(_header_table()),
                        [_int(original.get('invoice_id'))], _header_table())
                    if original_header and _int(original_header.get('direction')) == header_direction:
                        raise VendorInvoiceError(
                            '核销行方向必须与头方向相反（R-VI-17）', 'VI_DIRECTION_INVALID', 'direction')

    def _validate_currency(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-4 / R-VI-8：头币种 = 来源 PO 币种；行币种为空或等于头币种。"""
        header_currency = header.get('currency_id')
        if not header_currency:
            raise VendorInvoiceError('发票币种必填', 'VI_CURRENCY_REQUIRED', 'currency_id')
        for line in lines:
            if line.get('currency_id') and _int(line.get('currency_id')) != _int(header_currency):
                raise VendorInvoiceError(
                    '行 {0} 币种与头不一致'.format(line.get('line_no')), 'VI_CURRENCY_MISMATCH', 'currency_id')
            schedule_id = line.get('schedule_id')
            if not schedule_id:
                continue
            schedule = self._schedule(schedule_id) or {}
            order = self._order(schedule.get('order_id')) if schedule.get('order_id') else None
            if order and order.get('currency_id') and _int(order.get('currency_id')) != _int(header_currency):
                raise VendorInvoiceError(
                    '发票币种必须等于采购订单币种', 'VI_CURRENCY_MISMATCH', 'currency_id')

    def _validate_exchange_rate(self, header: Dict[str, Any]) -> float:
        """R-VI-53：外币必须填写 > 0 汇率；本位币归一为 1。

        币种真源 = currencies.code（跨 BO 查询，规则引擎无跨 BO metric，
        故按 §25.11 判据落 L3 代码）。币种行缺失按平台默认本位币兜底。
        """
        rows = self._rows(
            'SELECT code FROM currencies WHERE id = ?', [_int(header.get('currency_id'))],
            'currencies')
        code = (_s(rows[0].get('code')).upper() if rows else '') or BASE_CURRENCY_CODE
        rate = header.get('exchange_rate')
        if code == BASE_CURRENCY_CODE:
            if _blank(rate) or abs(_f(rate) - 1.0) > EPS:
                self.ds.execute(
                    'UPDATE {0} SET exchange_rate = 1, updated_at = ? WHERE id = ?'.format(
                        _header_table()),
                    [_now(), _int(header.get('id'))],
                )
                header['exchange_rate'] = 1.0
            return 1.0
        if _blank(rate) or _f(rate) <= 0:
            raise VendorInvoiceError(
                '外币发票（{0}）必须填写大于 0 的汇率'.format(code),
                ERR_EXCHANGE_RATE_REQUIRED, 'exchange_rate')
        return _f(rate)

    def _validate_return_credit_limit(self, header: Dict[str, Any],
                                      lines: List[Dict[str, Any]]) -> None:
        """R-VI-51：退货贷项按 return_line 锚点累计，不得超过退货行未贷金额。

        amount_open 唯一来源 = v_vendor_return_open_amount（W11-2 / v273），
        只累计已过账贷项，故本单在提交 / 过账前置校验时不会被自身计入。
        """
        if _s(header.get('document_category')) != CATEGORY_CREDIT_MEMO:
            return
        credited: Dict[int, float] = {}
        for line in lines:
            return_line_id = _int(line.get('return_line_id'))
            if return_line_id <= 0:
                continue
            credited[return_line_id] = (
                credited.get(return_line_id, 0.0) + abs(_f(line.get('net_amount'))))
        for return_line_id, amount in credited.items():
            row = self._one(
                'SELECT amount_open FROM v_vendor_return_open_amount '
                'WHERE return_line_id = ?', [return_line_id])
            if not row:
                raise VendorInvoiceError(
                    '退货行不存在或不是已过账的退货收货行: {0}'.format(return_line_id),
                    ERR_RETURN_LINE_INVALID, 'return_line_id')
            amount_open = _f(row.get('amount_open'))
            if amount > amount_open + EPS:
                raise VendorInvoiceError(
                    '退货行 {0} 贷项金额 {1:.4f} 超过未贷余量 {2:.4f}'.format(
                        return_line_id, amount, amount_open),
                    ERR_RETURN_EXCEEDED, 'net_amount')

    def _validate_supplier(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-13：供应商一致性（头快照 vs 来源 PO）。"""
        if not header.get('supplier_account_id'):
            raise VendorInvoiceError('供应商必填', 'VI_SUPPLIER_REQUIRED', 'supplier_account_id')
        for line in lines:
            schedule_id = line.get('schedule_id')
            if not schedule_id:
                continue
            schedule = self._schedule(schedule_id) or {}
            order = self._order(schedule.get('order_id')) if schedule.get('order_id') else None
            if not order:
                continue
            order_account = order.get('supplier_account_id')
            order_party = order.get('supplier_party_id')
            if order_account and _int(order_account) != _int(header.get('supplier_account_id')):
                raise VendorInvoiceError(
                    '供应商与采购订单不一致', 'VI_SUPPLIER_MISMATCH', 'supplier_account_id')
            if order_party and _int(order_party) != _int(header.get('supplier_party_id')):
                raise VendorInvoiceError(
                    '供应商主体与采购订单不一致', 'VI_SUPPLIER_MISMATCH', 'supplier_party_id')

    # ------------------------------------------------------------------ 过账策略（W12）
    def _validate_supplier_invoice_no(self, header: Dict[str, Any]) -> None:
        """R-VI-55：供应商发票号非空方可 submit / post（开关默认开，可关闭）。

        红字单 / 调整单由原票派生（reversal_of / adjustment_of），不承载外部
        发票号，业务键沿用原票，故不参与本校验。
        """
        if (header.get('reversal_of_invoice_id')
                or header.get('adjustment_of_invoice_id')):
            return
        if _s(header.get('supplier_invoice_no')):
            return
        required = self.resolve_param(
            'vi_require_supplier_invoice_no',
            org_id=header.get('org_id'),
            document_type_id=header.get('document_type_id'),
            default=1.0,
        ) >= 1
        if required:
            raise VendorInvoiceError(
                '供应商发票号必填（可由参数 vi_require_supplier_invoice_no 关闭）',
                'VI_SUPPLIER_NO_REQUIRED', 'supplier_invoice_no')

    def _validate_posting_window(self, date_value: Any,
                                 header: Dict[str, Any]) -> None:
        """R-VI-56：posting_date ∈ [当前月 − N 月, 系统日 + M 天]（org + document_type 维度）。"""
        date_str = _s(date_value)[:10]
        if not date_str:
            return
        dims = {
            'org_id': header.get('org_id'),
            'document_type_id': header.get('document_type_id'),
        }
        months = int(self.resolve_param(
            'vi_period_open_months_back',
            default=float(DEFAULT_PERIOD_OPEN_MONTHS_BACK), **dims))
        forward = int(self.resolve_param(
            'vi_posting_date_forward_days',
            default=float(DEFAULT_POSTING_DATE_FORWARD_DAYS), **dims))
        lower = _month_start_back(months)
        upper = _date_plus_days(forward)
        if date_str < lower:
            raise VendorInvoiceError(
                '过账日期 {0} 早于开放期间下界 {1}'.format(date_str, lower),
                'VI_PERIOD_CLOSED', 'posting_date')
        if date_str > upper:
            raise VendorInvoiceError(
                '过账日期 {0} 晚于允许的未来日期上界 {1}'.format(date_str, upper),
                'VI_POSTING_DATE_INVALID', 'posting_date')

    def _validate_supplier_active(self, header: Dict[str, Any]) -> None:
        """R-VI-57：供应商须 active 才可过账（草稿可暂存）。

        状态真源在关系层：`vendor_accounts.relation_id → party_relations.status`。
        取不到主数据时 fail-open，不阻断过账。
        """
        account_id = header.get('supplier_account_id')
        if not account_id:
            return
        try:
            tenant_where, tenant_params = tenant_condition(
                'vendor_accounts', self.ds, column_prefix='va.')
            sql = ('SELECT pr.status AS status FROM vendor_accounts va '
                   'JOIN party_relations pr ON pr.id = va.relation_id '
                   'WHERE va.id = ?')
            if tenant_where:
                sql += ' AND ' + tenant_where
            rows = self.ds.query(
                sql, list(tenant_params) + [_int(account_id)])
        except Exception as exc:  # noqa: BLE001 - 读侧异常不阻断过账
            logger.warning('[vendor_invoice] 供应商状态查询失败: %s', exc)
            return
        if not rows:
            return
        if _s(rows[0].get('status')).lower() != 'active':
            raise VendorInvoiceError(
                '供应商已停用/冻结，禁止过账', 'VI_SUPPLIER_INACTIVE', 'supplier_account_id')

    def _validate_amounts(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-7：头金额 = Σ 行金额；行 gross = net + tax。"""
        rounding_tolerance = self.resolve_param('vi_rounding_tolerance_abs', default=0.01)
        amount_tolerance = self.resolve_param(
            'vi_amount_tolerance_abs',
            org_id=header.get('org_id'), document_type_id=header.get('document_type_id'),
            supplier_account_id=header.get('supplier_account_id'),
            default=0.0)

        net_sum = tax_sum = gross_sum = 0.0
        for line in lines:
            net = _f(line.get('net_amount'))
            tax = _f(line.get('tax_amount'))
            gross = _f(line.get('gross_amount'))
            if abs(gross - (net + tax)) > max(rounding_tolerance, EPS):
                raise VendorInvoiceError(
                    '行 {0} 金额不自洽: gross != net + tax'.format(line.get('line_no')),
                    'VI_LINE_AMOUNT_MISMATCH', 'gross_amount')
            net_sum += net
            tax_sum += tax
            gross_sum += gross

        if abs(_f(header.get('net_amount')) - net_sum) > max(amount_tolerance, EPS):
            raise VendorInvoiceError('头净额 != 行净额合计', 'VI_AMOUNT_MISMATCH', 'net_amount')
        if abs(_f(header.get('tax_amount')) - tax_sum) > max(amount_tolerance, EPS):
            raise VendorInvoiceError('头税额 != 行税额合计', 'VI_AMOUNT_MISMATCH', 'tax_amount')
        if abs(_f(header.get('gross_amount')) - gross_sum) > max(amount_tolerance, EPS):
            raise VendorInvoiceError('头价税合计 != 行价税合计合计', 'VI_AMOUNT_MISMATCH', 'gross_amount')

    # ------------------------------------------------------------------ 行匹配
    def _assert_uom_consistent(self, line: Dict[str, Any], source_uom: Any) -> None:
        """R-VI-43：行单位必须等于源单单位（禁止静默覆盖 / 自动换算）。

        源单 uom 为空时以发票行值为准（历史数据兜底）。
        """
        line_uom = line.get('uom_id')
        if _blank(line_uom) or _blank(source_uom):
            return
        if _int(line_uom) != _int(source_uom):
            raise VendorInvoiceError(
                '行 {0} 单位 {1} 与源单单位 {2} 不一致，请按源单单位开票'.format(
                    line.get('line_no'), line_uom, source_uom),
                ERR_UOM, 'uom_id')


def _month_start_back(months: int) -> str:
    """当前月往前推 months 个月的月初（R-VI-56 窗口下界口径）。"""
    today = date.today()
    total = today.year * 12 + (today.month - 1) - max(int(months), 0)
    return '{0:04d}-{1:02d}-01'.format(total // 12, total % 12 + 1)


def _date_plus_days(days: int) -> str:
    """系统日 + days 天（R-VI-56 窗口上界口径）。"""
    return (date.today() + timedelta(days=max(int(days), 0))).strftime('%Y-%m-%d')
