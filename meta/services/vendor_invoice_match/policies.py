# -*- coding: utf-8 -*-
"""PolicyMixin：匹配参数 / 容差 / 模式（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

from meta.core.amount_errors import SalesOrderAmountError
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.vendor_invoice_match.helpers import (
    Any,
    ControlParameterResolver,
    Dict,
    List,
    MODE_CONSIGNMENT_BASED,
    MODE_GR_BASED,
    MODE_PO_BASED,
    MODE_SHIPMENT_BASED,
    Optional,
    PRICING_MANUAL,
    PRICING_PO_PRICE,
    PRICING_RECEIPT_PRICE,
    SCHEDULE_KIND_SERVICE,
    VendorInvoiceError,
    _f,
    _int,
    _opt_float,
    _s,
    _truthy,
    logger,
    read_parameter,
)


class PolicyMixin:
    # ------------------------------------------------------------------ 参数解析
    #: 供应商级容差覆盖（§13.4 M3）：控制参数码 → vendor_accounts 覆盖列。
    #: 仅价格 / 数量两类容差支持供应商覆盖；其余容差码沿用四维解析链。
    SUPPLIER_TOLERANCE_OVERRIDE_COLUMNS = {
        'vi_price_tolerance': 'invoice_price_tolerance_override',
        'vi_qty_tolerance_receipt': 'invoice_qty_tolerance_override',
        'vi_qty_tolerance_order': 'invoice_qty_tolerance_override',
    }

    def resolve_param(self, code: str, *, org_id=None, document_type_id=None,
                      line_type_id=None, item_group_id=None,
                      supplier_account_id=None, default: float = 0.0) -> float:
        """容差解析：供应商覆盖层 → 四维参数链（唯一入口）。

        供应商覆盖优先于四维链（§13.4 M3）：vendor_accounts 上有非空覆盖值
        时直接返回；否则沿用平台 `ControlParameterResolver` 的四维解析。
        覆盖列未建（旧库）时自动跳过，行为与改造前一致。
        """
        column = self.SUPPLIER_TOLERANCE_OVERRIDE_COLUMNS.get(code)
        if supplier_account_id and column:
            override = self._supplier_tolerance_override(
                supplier_account_id, column)
            if override is not None:
                return override
        dims = {
            'org_id': org_id or 0,
            'document_type_id': document_type_id or 0,
            'line_type_id': line_type_id or 0,
            'item_group_id': item_group_id or 0,
        }
        value = read_parameter(self.ds, code, None, dims=dims,
                               empty_as_default=False)
        return default if value is None else _f(value)

    def _resolve_match_mode(self, header: Dict[str, Any]) -> str:
        """匹配模式兜底（Spec §22.8.6 / 待开票台账 §4.2，唯一解析入口）。

        解析链：发票头快照 → 供应商档案 → 四维参数命中 → def.default → po_based。
        """
        modes = (MODE_PO_BASED, MODE_GR_BASED, MODE_SHIPMENT_BASED,
                 MODE_CONSIGNMENT_BASED)
        mode = _s(header.get('match_mode'))
        if mode in modes:
            return mode
        supplier_mode = self._supplier_match_mode(header.get('supplier_account_id'))
        if supplier_mode in modes:
            return supplier_mode
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
        }
        try:
            resolved = _s(ControlParameterResolver(self.ds)
                          .resolve('vi_match_mode', dims))
        except Exception:
            resolved = ''
        return resolved if resolved in modes else MODE_PO_BASED

    def _supplier_match_mode(self, supplier_account_id: Any) -> str:
        """供应商档案的默认匹配模式；未配置 / 未建列时返回空串（继续向下继承）。"""
        if not supplier_account_id:
            return ''
        rows = self._rows(
            'SELECT invoice_match_mode FROM vendor_accounts WHERE id = ?',
            [_int(supplier_account_id)])
        return _s(rows[0].get('invoice_match_mode')) if rows else ''

    def _supplier_tolerance_override(self, supplier_account_id: Any,
                                     column: str) -> Optional[float]:
        """供应商级容差覆盖值；未配置（NULL / 空串）或列未建时返回 None。"""
        if column not in self._columns('vendor_accounts'):
            return None
        rows = self._rows(
            'SELECT {0} FROM vendor_accounts WHERE id = ?'.format(column),
            [_int(supplier_account_id)])
        if not rows:
            return None
        value = rows[0].get(column)
        return None if value in (None, '') else _f(value)

    def _resolve_match_modes(self, supplier_ids: List[Any], *, org_id: Any = None,
                             document_type_id: Any = None) -> Dict[int, str]:
        """批量解析（台账用）：一次 IN 查询 + 一次参数解析，避免 N+1。

        返回 {supplier_account_id: mode}；未配置供应商统一回落到组织参数 / po_based。
        """
        modes = (MODE_PO_BASED, MODE_GR_BASED, MODE_SHIPMENT_BASED,
                 MODE_CONSIGNMENT_BASED)
        ids = []
        for value in supplier_ids or []:
            if value in (None, ''):
                continue
            try:
                ids.append(_int(value))
            except (TypeError, ValueError):
                continue
        result: Dict[int, str] = {sid: '' for sid in ids}
        if ids:
            placeholders = ','.join('?' * len(ids))
            rows = self._rows(
                'SELECT id, invoice_match_mode FROM vendor_accounts '
                'WHERE id IN ({0})'.format(placeholders), ids)
            for row in rows:
                result[_int(row.get('id'))] = _s(row.get('invoice_match_mode'))
        fallback = ''
        try:
            resolved = _s(ControlParameterResolver(self.ds).resolve(
                'vi_match_mode',
                {'org_id': org_id or 0, 'document_type_id': document_type_id or 0}))
            if resolved in modes:
                fallback = resolved
        except Exception:
            fallback = ''
        fallback = fallback or MODE_PO_BASED
        return {sid: (mode if mode in modes else fallback)
                for sid, mode in result.items()}

    def _service_two_way(self, line: Dict[str, Any]) -> bool:
        """服务行是否走 2-way（发票 ↔ 订单，不要求验收单）。

        Spec §10.1（方案 C）：收货单统一承担「货物收货 / 服务验收」双语义，
        服务是否必须验收由 `purchase_order_lines.service_acceptance_required`
        （默认 1 = 3-way）决定；派生判定，不新增物理列。
        """
        schedule_id = line.get('schedule_id')
        if schedule_id in (None, ''):
            return False
        try:
            ps_sql, ps_params = tenant_condition(
                'purchase_order_schedules', self.ds, column_prefix='ps.')
            pl_sql, pl_params = tenant_condition(
                'purchase_order_lines', self.ds, column_prefix='pl.')
            sql = (
                'SELECT ps.schedule_kind, '
                'COALESCE(pl.service_acceptance_required, 0) AS acceptance_required '
                'FROM purchase_order_schedules ps '
                'JOIN purchase_order_lines pl ON pl.id = ps.line_id '
                'WHERE ps.id = ?'
            )
            if ps_sql:
                sql += ' AND ' + ps_sql
            if pl_sql:
                sql += ' AND ' + pl_sql
            rows = self.ds.query(
                sql, [_int(schedule_id)] + list(ps_params) + list(pl_params))
        except Exception as exc:
            logger.debug('[vendor_invoice] 判定服务 2-way 失败: %s', exc)
            return False
        if not rows:
            return False
        row = rows[0]
        return (_s(row.get('schedule_kind')) == SCHEDULE_KIND_SERVICE
                and not _int(row.get('acceptance_required')))

    def _resolve_match_pricing_mode(self, header: Dict[str, Any]) -> str:
        """定价模式解析（Spec §22.10）：头部快照 → 四维命中 → 硬编码兜底 po_price。

        receipt_price 保留头部快照直取，交由 _match_line 抛 VI_PRICING_MODE_UNSUPPORTED，
        避免历史数据静默降级为 po_price。
        """
        mode = _s(header.get('match_pricing_mode'))
        if mode in (PRICING_PO_PRICE, PRICING_MANUAL, PRICING_RECEIPT_PRICE):
            return mode
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
        }
        try:
            resolved = _s(ControlParameterResolver(self.ds)
                          .resolve('vi_match_pricing_mode', dims))
        except Exception as exc:
            logger.warning('[vendor_invoice] resolve vi_match_pricing_mode failed: %s', exc)
            resolved = ''
        return resolved if resolved in (PRICING_PO_PRICE, PRICING_MANUAL) else PRICING_PO_PRICE

    def _net_unit_price(self, header: Dict[str, Any], line: Dict[str, Any]) -> float:
        """不含税单价（价格比较唯一口径，Spec §22.2 规则 7）：复用金额内核。"""
        from meta.services.vendor_invoice_amount_service import VendorInvoiceAmountService
        unit_price = _f(line.get('unit_price'))
        if not _truthy(line.get('price_includes_tax')):
            return unit_price
        kernel = VendorInvoiceAmountService(self.ds)
        rate = line.get('tax_rate_percent')
        if rate in (None, ''):
            rate = kernel._lookup_rate_percent(
                line.get('tax_code_id'), header.get('invoice_date'))
        try:
            return float(kernel.net_unit_price(
                unit_price=unit_price, price_includes_tax=True,
                tax_rate_percent=rate,
                decimals=kernel._currency_decimals(header.get('currency_id'))))
        except SalesOrderAmountError as exc:
            # 含税行缺税率（A3）：转成 VI 契约错误，避免 500
            raise VendorInvoiceError(
                str(exc), getattr(exc, 'rule', '') or 'VI_TAX_RATE_REQUIRED',
                'tax_rate_percent')

    def _amount_decimals(self, header: Dict[str, Any]) -> int:
        """金额精度：币种 decimal_places（舍入唯一入口 round_amount 的位数来源）。"""
        from meta.services.vendor_invoice_amount_service import VendorInvoiceAmountService
        kernel = VendorInvoiceAmountService(self.ds)
        return kernel._currency_decimals(header.get('currency_id'))

    def _allowed_bounds(self, base: float, code: str, **dims):
        """容差上下界（CAP-30 唯一求值器）：percent → base×(1±tol%)；absolute → base±tol。

        供应商覆盖层先于参数读取解析成显式容差，再交给内核；返回 (lower, upper)，
        不生效的一侧为 None（float，保持调用方比较口径不变）。
        """
        from meta.core.tolerance import ToleranceResolver

        tolerance = None
        column = self.SUPPLIER_TOLERANCE_OVERRIDE_COLUMNS.get(code)
        supplier_account_id = dims.get('supplier_account_id')
        if supplier_account_id and column:
            tolerance = self._supplier_tolerance_override(
                supplier_account_id, column)
        bounds = ToleranceResolver(self.ds).bounds(
            code, base, dims=dims, overrides=tolerance)
        return (_opt_float(bounds.lower), _opt_float(bounds.upper))
