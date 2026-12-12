# -*- coding: utf-8 -*-
"""AdjustmentMixin：override / 红字 / 调整 / 冲销（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

import logging

from meta.core.amount_errors import SalesOrderAmountError
from meta.services.vendor_invoice_match.helpers import (
    ADJUSTMENT_DIRECTIONS,
    ADJUSTMENT_INCREASE,
    Any,
    CATEGORY_ADJUSTMENT,
    CATEGORY_CANCELLATION,
    CATEGORY_CREDIT_MEMO,
    CATEGORY_DEBIT_MEMO,
    CATEGORY_INVOICE,
    Dict,
    EPS,
    List,
    MATCH_EXCEPTION,
    MATCH_MATCHED,
    MATCH_NO_RECEIPT,
    MATCH_OVERRIDDEN,
    MATCH_UNMATCHED,
    Optional,
    PRICE_SOURCE_ADJUSTMENT,
    SCOPE_BO,
    STATUS_DRAFT,
    STATUS_POSTED,
    STATUS_REVERSED,
    STATUS_SUBMITTED,
    VendorInvoiceError,
    _ADJUSTMENT_HEADER_DROP,
    _ADJUSTMENT_LINE_DROP,
    _RED_HEADER_DROP,
    _f,
    _header_table,
    _int,
    _line_table,
    _now,
    _s,
    _today,
    json,
    normalize_supplier_invoice_no,
    reverse_edge,
)


logger = logging.getLogger(__name__)


class AdjustmentMixin:
    # ------------------------------------------------------------------ 例外放行
    #: 例外处置允许值（与 vendor_invoice.yaml enum_values / v408 CHECK 一致，OQ-6 / OQ-10）
    EXCEPTION_DISPOSITIONS = ('return_to_supplier', 'price_adjust',
                              'partial_accept', 'hold')

    #: 超差原因前缀：命中即要求「例外责任人 + 处置码」，否则拒绝放行。
    EXCEPTION_TOLERANCE_PREFIXES = ('price_', 'qty_')

    def _is_tolerance_exception(self, line: Dict[str, Any]) -> bool:
        """该行是否为超差例外（match_exception_reason 以 price_ / qty_ 开头）。"""
        return _s(line.get('match_exception_reason')).startswith(
            self.EXCEPTION_TOLERANCE_PREFIXES)

    def override_match(self, invoice_id: Any, *, reason: str, user_name: str = 'system',
                       line_ids: Optional[List[Any]] = None,
                       exception_owner_id: Any = None,
                       exception_disposition: Any = None) -> Dict[str, Any]:
        """行级例外放行（R-VI-16）：写 override_reason 并聚合头状态为 overridden。

        §13.4 M3 / OQ-6 / OQ-10：被放行行含超差原因（price_* / qty_*）时，
        必须同时指派 exception_owner_id 与 exception_disposition，否则拒绝；
        两列的唯一写入点即本动作。
        """
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError('例外放行必须填写原因', 'VI_OVERRIDE_REASON_REQUIRED', 'reason')
        disposition = _s(exception_disposition)
        if disposition and disposition not in self.EXCEPTION_DISPOSITIONS:
            raise VendorInvoiceError(
                '例外处置码无效: {0}'.format(disposition),
                'VI_EXCEPTION_DISPOSITION_INVALID', 'exception_disposition')
        header = self._require_header(invoice_id)
        if header.get('status') not in (STATUS_DRAFT, STATUS_SUBMITTED):
            raise VendorInvoiceError(
                '当前状态不允许例外放行: {0}'.format(header.get('status')),
                'VI_STATE_INVALID', 'status')

        lines = self._load_lines(invoice_id)
        target_ids = {_int(i) for i in line_ids} if line_ids else None
        pending = []
        for line in lines:
            if target_ids is not None:
                if _int(line.get('id')) not in target_ids:
                    continue
            elif line.get('match_status') not in (
                    MATCH_EXCEPTION, MATCH_UNMATCHED, MATCH_NO_RECEIPT):
                continue
            pending.append(line)

        owner_id = _int(exception_owner_id)
        if any(self._is_tolerance_exception(line) for line in pending) \
                and not (owner_id and disposition):
            raise VendorInvoiceError(
                '超差行例外放行必须指派例外责任人并选择处置码',
                'VI_EXCEPTION_DISPOSITION_REQUIRED', 'exception_disposition')

        touched = 0
        now = _now()
        for line in pending:
            self.ds.execute(
                'UPDATE {0} SET match_status = ?, override_reason = ?, overridden_by = ?, '
                'overridden_at = ?, updated_at = ? WHERE id = ?'.format(_line_table()),
                [MATCH_OVERRIDDEN, reason, user_name, now, now, _int(line.get('id'))],
            )
            touched += 1

        sets = ['match_status = ?', 'match_matched_at = ?',
                'match_matched_by = ?', 'updated_at = ?']
        params = [MATCH_OVERRIDDEN, now, user_name, now]
        header_columns = self._columns(_header_table())
        if owner_id and 'exception_owner_id' in header_columns:
            sets.append('exception_owner_id = ?')
            params.append(owner_id)
        if disposition and 'exception_disposition' in header_columns:
            sets.append('exception_disposition = ?')
            params.append(disposition)
        params.append(_int(invoice_id))
        self.ds.execute(
            'UPDATE {0} SET {1} WHERE id = ?'.format(
                _header_table(), ', '.join(sets)),
            params,
        )
        extra = {'reason': reason,
                 'line_ids': sorted(target_ids) if target_ids else 'all'}
        if owner_id:
            extra['exception_owner_id'] = owner_id
        if disposition:
            extra['exception_disposition'] = disposition
        self._audit(invoice_id, 'override_match', user_name=user_name,
                    extra=extra)
        return {'invoice_id': _int(invoice_id), 'match_status': MATCH_OVERRIDDEN,
                'overridden_lines': touched}

    # ------------------------------------------------------------------ 重复发票
    def find_duplicate(self, supplier_account_id: Any, supplier_invoice_no: Any,
                       exclude_id: Any = None) -> Optional[Dict[str, Any]]:
        """按 supplier_account_id + 归一化供应商发票号查重（R-VI-14）。"""
        key = normalize_supplier_invoice_no(supplier_invoice_no)
        if not key or supplier_account_id is None:
            return None
        rows = self._rows(
            "SELECT id, invoice_no, supplier_invoice_no, status FROM {0} "
            "WHERE supplier_account_id = ? AND status IN ('submitted', 'posted')".format(_header_table()),
            [_int(supplier_account_id)], _header_table(),
        )
        for row in rows:
            if exclude_id is not None and _int(row.get('id')) == _int(exclude_id):
                continue
            if normalize_supplier_invoice_no(row.get('supplier_invoice_no')) == key:
                return row
        return None

    def override_duplicate(self, invoice_id: Any, *, reason: str,
                           user_name: str = 'system') -> Dict[str, Any]:
        """重复发票放行留痕（头表无列，写 audit_logs）。"""
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError('重复发票放行必须填写原因', 'VI_OVERRIDE_REASON_REQUIRED', 'reason')
        header = self._require_header(invoice_id)
        duplicate = self.find_duplicate(
            header.get('supplier_account_id'), header.get('supplier_invoice_no'),
            exclude_id=_int(invoice_id))
        logged = self._audit(
            invoice_id, 'override_duplicate', user_name=user_name,
            extra={'reason': reason, 'duplicate_of': (duplicate or {}).get('id'),
                   'supplier_invoice_no': header.get('supplier_invoice_no')})
        if not logged:
            raise VendorInvoiceError('重复发票放行留痕失败（audit_logs 不可写）', 'VI_AUDIT_FAILED')
        return {'invoice_id': _int(invoice_id), 'override_duplicate': True,
                'duplicate_of': (duplicate or {}).get('id')}

    def _has_duplicate_override(self, invoice_id: Any) -> bool:
        if not self.ds.table_exists('audit_logs'):
            return False
        rows = self._rows(
            "SELECT id FROM audit_logs WHERE object_type = 'vendor_invoice' AND object_id = ? "
            "AND action = 'override_duplicate' AND outcome = 'success' LIMIT 1",
            [str(_int(invoice_id))], 'audit_logs',
        )
        return bool(rows)

    # ------------------------------------------------------------------ 红冲
    def reverse(self, invoice_id: Any, *, reason: str, invoice_date: Optional[str] = None,
                user_name: str = 'system') -> Dict[str, Any]:
        """红冲已过账采购发票：生成红字采购贷项凭证并冲减原票消耗量。

        事务边界：先事务外预取红字单号（单号服务自持事务），随后交由
        reversal_orchestrator 按 doc_effect.reversal 自持事务执行为固定 7 步。
        """
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError('红冲必须填写原因', 'VI_REVERSAL_REASON_REQUIRED', 'reason')
        header = self._require_header(invoice_id)
        self._assert_reversible(header)

        source_meta = self._resolve_document_meta(header.get('document_type_id'))
        red_type_id = _int(source_meta.get('reversal_type_id'))
        if not red_type_id:
            raise VendorInvoiceError(
                '采购发票类型未声明红字类型', 'VI_REVERSAL_NOT_DECLARED', 'document_type_id')
        red_meta = self._resolve_document_meta(red_type_id)
        # R-VI-52：红字方向必须与原单相反（发票→贷项 -1；贷项→借项 +1）
        if _int(red_meta.get('direction')) * _int(header.get('direction')) != -1:
            raise VendorInvoiceError(
                '红字类型方向必须与原单相反', 'VI_TYPE_INVALID', 'document_type_id')

        posting_date = _s(header.get('posting_date') or header.get('invoice_date'))[:10]
        red_date = _s(invoice_date)[:10] or _today()
        if posting_date and red_date < posting_date:
            raise VendorInvoiceError(
                '红字日期不能早于原发票过账日期', 'VI_REVERSAL_DATE_INVALID', 'invoice_date')
        # R-VI-56：红字日期同样受开放期间 / 未来日期窗口约束
        self._validate_posting_window(red_date, header)

        red_no = self._allocate_number(red_date, red_type_id)

        from meta.core.reversal_orchestrator import ReversalError, execute
        try:
            outcome = execute(
                self.ds, schema_id=SCOPE_BO, doc_id=_int(invoice_id),
                reason=reason, user_info={'name': user_name or 'system'},
                params={'invoice_no': red_no, 'invoice_date': red_date,
                        'direction': _int(red_meta.get('direction'))})
        except ReversalError as exc:
            raise VendorInvoiceError(exc.message, exc.code, exc.field_name) from exc

        document = outcome.document or {}
        red_id = _int(document.get('id'))
        self._audit(invoice_id, 'reverse', user_name=user_name,
                    extra={'reason': reason, 'red_invoice_id': red_id,
                           'red_invoice_no': document.get('invoice_no') or red_no})
        # 运费计费行反查只写引用（P2-b）：发票红冲即解除引用；仍「已开票」但
        # 不再全部匹配的运费单退回 rated（closed 不回退）。失败不阻断红冲。
        try:
            from meta.services.freight_order_service import FreightOrderService
            FreightOrderService(self.ds).release_invoice_lines(
                [_int(line.get('id')) for line in self._load_lines(invoice_id)])
        except Exception as exc:  # noqa: BLE001 - 释放失败不得回滚已完成的红冲
            logger.warning('[vendor_invoice] 运费计费行释放失败 invoice=%s: %s',
                           invoice_id, exc)
        return {
            'invoice_id': _int(invoice_id),
            'status': STATUS_REVERSED,
            'reversal_reason': reason,
            'red_invoice_id': red_id,
            'red_invoice_no': document.get('invoice_no') or red_no,
            'red_line_ids': document.get('line_ids') or [],
        }

    def create_red_document(self, invoice_id: Any, *, invoice_no: Optional[str],
                            invoice_date: Optional[str],
                            reason: str) -> Dict[str, Any]:
        """由 reversal_orchestrator 调用：复制原票生成红字贷项凭证（status=posted）。"""
        invoice_no = _s(invoice_no)
        if not invoice_no:
            raise VendorInvoiceError('红字单号未预分配', 'VI_NUMBER_UNAVAILABLE', 'invoice_no')
        original = self._require_header(invoice_id)
        self._assert_reversible(original)
        lines = self._load_lines(invoice_id)
        if not lines:
            raise VendorInvoiceError('原发票无明细行，无法红冲', 'VI_LINES_EMPTY', 'lines')

        source_meta = self._resolve_document_meta(original.get('document_type_id'))
        red_meta = self._resolve_document_meta(source_meta.get('reversal_type_id'))
        red_direction = _int(red_meta.get('direction'))
        # R-VI-52：红字方向必须与原单相反（贷项红冲生成借项 +1）
        if red_direction * _int(original.get('direction')) != -1:
            raise VendorInvoiceError(
                '红字类型方向必须与原单相反', 'VI_TYPE_INVALID', 'document_type_id')
        # R-VI-52：document_category 必须由类型严格派生，不得硬写兜底
        red_category = _s(red_meta.get('document_category'))
        if red_category not in (CATEGORY_CREDIT_MEMO, CATEGORY_DEBIT_MEMO):
            raise VendorInvoiceError(
                '红字类型未声明可用的 document_category', 'VI_TYPE_INVALID',
                'document_type_id')

        now = _now()
        red_date = _s(invoice_date)[:10] or _today()
        data: Dict[str, Any] = {
            key: value for key, value in original.items()
            if key not in _RED_HEADER_DROP
        }
        data.update({
            'invoice_no': invoice_no,
            'document_type_id': _int(red_meta.get('id')),
            'document_category': red_category,
            'direction': red_direction,
            'invoice_date': red_date,
            'posting_date': red_date,
            'status': STATUS_POSTED,
            'match_status': MATCH_MATCHED,
            'match_matched_at': now,
            'match_matched_by': 'system',
            'supplier_invoice_no': '',
            'reversal_of_invoice_id': _int(invoice_id),
            'reversal_reason': _s(reason),
            # R-VI-52：金额镜像取反（发票→贷项为负；贷项→借项为正）
            'net_amount': -_f(original.get('net_amount')),
            'tax_amount': -_f(original.get('tax_amount')),
            'gross_amount': -_f(original.get('gross_amount')),
            'rounding_diff': -_f(original.get('rounding_diff')),
            'created_at': now,
            'created_by': 'system',
            'updated_at': now,
            'updated_by': 'system',
        })
        red_id = self._insert_header(data)
        if not red_id:
            raise VendorInvoiceError('红字贷项凭证创建失败', 'VI_REVERSAL_FAILED', 'invoice_no')
        red_line_ids = self._insert_lines(red_id, lines, now)
        # R-VI-49：红字单绕过 post()，直接插入 posted，期次在此镜像生成
        self._generate_schedules(dict(data, id=red_id))
        return {
            'id': red_id,
            'invoice_id': red_id,
            'invoice_no': invoice_no,
            'line_ids': red_line_ids,
            'red_line_ids': red_line_ids,
            'reversal_of_invoice_id': _int(invoice_id),
            'net_amount': data['net_amount'],
            'tax_amount': data['tax_amount'],
            'gross_amount': data['gross_amount'],
        }

    # -------------------------------------------------------- 正向调整单（Phase 2）
    def create_adjustment(self, invoice_id: Any, *, direction: str, reason: str,
                          invoice_date: Optional[str] = None,
                          lines: Optional[List[Dict[str, Any]]] = None,
                          user_name: str = 'system') -> Dict[str, Any]:
        """创建正向调整单（draft）：原票保持 posted，调整单走正常单据链。

        increase：行金额为正，过账写 normal 边追加消耗；
        decrease：行金额为负（数量仍存正数幅值），过账写红字边冲减。
        事务边界：先事务外取号（编号服务自持事务），再单事务插入头 + 行。
        """
        direction = _s(direction)
        if direction not in ADJUSTMENT_DIRECTIONS:
            raise VendorInvoiceError(
                '调整方向必须为 increase / decrease', 'VI_ADJUSTMENT_DIRECTION_INVALID',
                'direction')
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError(
                '调整单必须填写调整原因', 'VI_ADJUSTMENT_REASON_REQUIRED', 'adjustment_reason')

        original = self._require_header(invoice_id)
        original_category = _s(original.get('document_category'))
        # R-VI-52：发票 / 贷项 / 借项 / 调整单均可作为调整原单
        if original_category not in (CATEGORY_INVOICE, CATEGORY_CREDIT_MEMO,
                                     CATEGORY_DEBIT_MEMO, CATEGORY_ADJUSTMENT):
            raise VendorInvoiceError(
                '只有发票 / 贷项 / 借项 / 调整单可创建调整单', 'VI_ADJUSTMENT_SOURCE_INVALID',
                'adjustment_of_invoice_id')
        if _s(original.get('status')) != STATUS_POSTED:
            raise VendorInvoiceError(
                '原单未过账，不可调整', 'VI_ADJUSTMENT_SOURCE_NOT_POSTED',
                'adjustment_of_invoice_id')
        if direction == ADJUSTMENT_INCREASE and original_category != CATEGORY_INVOICE:
            # 贷项 / 借项 / 调整单无正向消耗边，上调只能对原发票行做 increase
            raise VendorInvoiceError(
                '仅发票原单支持上调调整，请对原发票行做 increase 调整',
                'VI_ADJUSTMENT_INCREASE_UNSUPPORTED', 'direction')

        adjustment_meta = self._adjustment_type_meta()
        originals = self._load_lines(invoice_id)
        if not originals:
            raise VendorInvoiceError('原单无明细行，无法调整', 'VI_LINES_EMPTY', 'lines')
        adjustment_date = _s(invoice_date)[:10] or _today()
        # 税率按调整日期回退取值；其余解析维度（org / 单据类型）沿用原票
        calc_header = dict(original)
        calc_header['invoice_date'] = adjustment_date
        built = self._build_adjustment_lines(originals, direction, lines, calc_header)
        if not built:
            raise VendorInvoiceError('调整行不能为空', 'VI_LINES_EMPTY', 'lines')

        invoice_no = self._allocate_number(adjustment_date, adjustment_meta.get('id'))

        now = _now()
        data = {key: value for key, value in original.items()
                if key not in _ADJUSTMENT_HEADER_DROP}
        data.update({
            'invoice_no': invoice_no,
            'document_type_id': _int(adjustment_meta.get('id')),
            'document_category': CATEGORY_ADJUSTMENT,
            'direction': _int(adjustment_meta.get('direction')) or 1,
            'invoice_date': adjustment_date,
            'posting_date': None,
            'status': STATUS_DRAFT,
            'match_status': MATCH_UNMATCHED,
            'match_matched_at': None,
            'match_matched_by': None,
            'supplier_invoice_no': '',
            'adjustment_of_invoice_id': _int(invoice_id),
            'adjustment_direction': direction,
            'adjustment_reason': reason,
            'reversal_of_invoice_id': None,
            'reversal_reason': None,
            'net_amount': sum(_f(row.get('net_amount')) for row in built),
            'tax_amount': sum(_f(row.get('tax_amount')) for row in built),
            'gross_amount': sum(_f(row.get('gross_amount')) for row in built),
            'rounding_diff': 0.0,
            'created_at': now,
            'created_by': 'system',
            'updated_at': now,
            'updated_by': 'system',
        })
        with self.ds.transaction():
            adjustment_id = self._insert_header(data)
            if not adjustment_id:
                raise VendorInvoiceError(
                    '调整单创建失败', 'VI_ADJUSTMENT_FAILED', 'invoice_no')
            line_ids = self._insert_adjustment_lines(adjustment_id, built, now)
            # 头金额统一由金额内核按已落库行汇总（含 rounding_diff），
            # 不再在此手工求和 / 硬编码 rounding_diff=0（Spec §22.3）。
            from meta.services.vendor_invoice_amount_service import (
                VendorInvoiceAmountService,
            )
            header_values = VendorInvoiceAmountService(self.ds).recompute_order(
                adjustment_id)
        if header_values:
            for key in ('net_amount', 'tax_amount', 'gross_amount', 'rounding_diff'):
                if key in header_values:
                    data[key] = _f(header_values[key])

        self._audit(adjustment_id, 'create_adjustment', user_name=user_name,
                    extra={'adjustment_of_invoice_id': _int(invoice_id),
                           'adjustment_direction': direction, 'reason': reason})
        return {
            'invoice_id': adjustment_id,
            'id': adjustment_id,
            'invoice_no': invoice_no,
            'status': STATUS_DRAFT,
            'document_category': CATEGORY_ADJUSTMENT,
            'adjustment_of_invoice_id': _int(invoice_id),
            'adjustment_direction': direction,
            'adjustment_reason': reason,
            'line_ids': line_ids,
            'net_amount': data['net_amount'],
            'tax_amount': data['tax_amount'],
            'gross_amount': data['gross_amount'],
        }

    def _adjustment_type_meta(self) -> Dict[str, Any]:
        rows = self._rows(
            'SELECT id, code, document_role, document_category, direction, '
            'reversal_type_id FROM type_definitions '
            "WHERE scope_bo = ? AND level = 'header' AND document_role = 'adjustment' "
            "AND status = 'active' ORDER BY id LIMIT 1",
            [SCOPE_BO], 'type_definitions',
        )
        if not rows:
            raise VendorInvoiceError(
                '缺少采购发票调整单类型', 'VI_TYPE_UNKNOWN', 'document_type_id')
        return rows[0]

    def _build_adjustment_lines(self, originals: List[Dict[str, Any]], direction: str,
                                requested: Optional[List[Dict[str, Any]]],
                                header: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """按原行生成调整行；requested 为空表示整单全额调整。

        金额一律由金额内核 `compute_adjustment_line` 计算（Spec §22.5 T1/T2/T3），
        本层只负责选行、回填锚点与价格轨迹：不做算术、不做 `round(x, 2)`、
        不再按数量比例缩放金额（G-4 / R-VI-31）。
        """
        from meta.services.vendor_invoice_amount_service import (
            VendorInvoiceAmountService,
        )

        by_id = {_int(row.get('id')): row for row in originals}
        explicit = bool(requested)
        picks: List[Any] = []
        if explicit:
            seen = set()
            for item in requested:
                line_id = _int(item.get('invoice_line_id') or item.get('id'))
                if not line_id or line_id not in by_id:
                    raise VendorInvoiceError(
                        '调整行必须回指原单明细行', 'VI_ADJUSTMENT_ANCHOR_REQUIRED',
                        'invoice_line_id')
                if line_id in seen:
                    raise VendorInvoiceError(
                        '同一原行不能重复调整', 'VI_ADJUSTMENT_LINE_DUPLICATE', 'invoice_line_id')
                seen.add(line_id)
                picks.append((line_id, item))
        else:
            picks = [(lid, {}) for lid in by_id]

        kernel = VendorInvoiceAmountService(self.ds)
        built: List[Dict[str, Any]] = []
        for line_id, override in picks:
            source = by_id[line_id]
            # 整单模式跳过零数量零金额行；显式指定则由内核报 VI_ADJUSTMENT_EMPTY_LINE
            if (not explicit and abs(_f(source.get('qty'))) <= EPS
                    and abs(_f(source.get('net_amount'))) <= EPS):
                continue
            try:
                computed = kernel.compute_adjustment_line(
                    header or {}, source,
                    qty=override.get('qty'),
                    unit_price=override.get('unit_price'),
                    net_amount=override.get('net_amount'),
                    tax_amount=override.get('tax_amount'),
                    direction=direction)
            except SalesOrderAmountError as exc:
                raise VendorInvoiceError(
                    str(exc), getattr(exc, 'rule', '') or 'VI_AMOUNT_ERROR',
                    getattr(exc, 'field_name', '')) from exc
            # §22.5 规则 2：qty=0 且 net_amount=0 的调整行禁止占位
            if (abs(_f(computed['qty'])) <= EPS
                    and abs(_f(computed['net_amount'])) <= EPS):
                raise VendorInvoiceError(
                    '调整行不能为空', 'VI_ADJUSTMENT_EMPTY_LINE', 'net_amount')
            row = {
                key: value for key, value in source.items()
                if key not in _ADJUSTMENT_LINE_DROP
            }
            row.update({
                'original_line_id': line_id,
                'qty': _f(computed['qty']),
                'unit_price': _f(computed['unit_price']),
                'price_includes_tax': computed['price_includes_tax'],
                'net_amount': _f(computed['net_amount']),
                'tax_amount': _f(computed['tax_amount']),
                'gross_amount': _f(computed['gross_amount']),
                'tax_base_amount': _f(computed['net_amount']),
                'tax_rate_percent': (None if computed.get('tax_rate_percent') is None
                                     else _f(computed['tax_rate_percent'])),
                'price_source': PRICE_SOURCE_ADJUSTMENT,
                'price_trace': self._adjustment_price_trace(source, line_id),
            })
            built.append(row)
        return built

    @staticmethod
    def _adjustment_price_trace(source: Dict[str, Any], line_id: Any) -> str:
        """调整单价格轨迹：保留原行 PO 键整段，再标记 adjustment + 原行回指。"""
        trace: Dict[str, Any] = {}
        raw = source.get('price_trace')
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    trace = parsed
            except (TypeError, ValueError):
                trace = {}
        trace['original_line_id'] = _int(line_id)
        trace['price_source'] = PRICE_SOURCE_ADJUSTMENT
        trace['snapshot_at'] = _now()
        return json.dumps(trace, ensure_ascii=False, sort_keys=True)

    def _insert_adjustment_lines(self, invoice_id: int,
                                 lines: List[Dict[str, Any]], now: str) -> List[int]:
        """调整行保持正数数量与带符号金额，不做红字取负。"""
        return self._insert_lines(invoice_id, lines, now, negate=False)

    def write_red_edges_for_red_doc(self, red_invoice_id: Any) -> Dict[str, Any]:
        """face 原语：为红字凭证写消耗边（幂等）。

        credit_memo / cancellation：逐行写红字冲减边（C 档 red_ink_edge）；
        debit_memo（R-VI-52，贷项的红字）：逐行撤销贷项留下的 active 红字边
        （A 档 reverse_edge，恢复原边可用量）。
        """
        header = self._require_header(red_invoice_id)
        category = _s(header.get('document_category'))
        written = 0
        if category in (CATEGORY_CREDIT_MEMO, CATEGORY_CANCELLATION):
            for line in self._load_lines(red_invoice_id):
                if _s(line.get('invoice_line_id')) == '':
                    continue
                self._write_credit_red_edges(header, line)
                written += 1
        elif category == CATEGORY_DEBIT_MEMO:
            for line in self._load_lines(red_invoice_id):
                credit_line_id = _int(line.get('invoice_line_id'))
                if credit_line_id <= 0:
                    continue
                written += self._revoke_credit_red_edges(credit_line_id)
        else:
            raise VendorInvoiceError(
                '仅贷项 / 借项 / 取消凭证可写红字消耗边', 'VI_RED_INK_INVALID',
                'document_category')
        return {'invoice_id': _int(red_invoice_id), 'red_edges': written}

    def _revoke_credit_red_edges(self, credit_line_id: int) -> int:
        """R-VI-52：借项单撤销贷项行留下的 active 红字边（A 档 reverse_edge）。"""
        edges = self._rows(
            "SELECT id FROM doc_flow_edges WHERE status = 'active' "
            "AND quantity_sign = 'red' AND derive_key LIKE ? ORDER BY rowid",
            ['red:%:{0}'.format(credit_line_id)], 'doc_flow_edges',
        )
        revoked = 0
        for edge in edges:
            try:
                reverse_edge(self.ds, edge.get('id'),
                             reversed_by='vendor_invoice_match_service')
            except Exception as exc:
                raise VendorInvoiceError(
                    '借项撤销贷项红字边失败: {0}'.format(exc), 'VI_RED_INK_FAILED',
                    'invoice_line_id')
            revoked += 1
        return revoked
