# -*- coding: utf-8 -*-
"""ScheduleMixin：排程生成（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

from meta.services.vendor_invoice_match.helpers import (
    Any,
    CATEGORY_ADJUSTMENT,
    CATEGORY_CANCELLATION,
    CATEGORY_CREDIT_MEMO,
    CATEGORY_DEBIT_MEMO,
    Decimal,
    Dict,
    List,
    Optional,
    SCHEDULE_AMOUNT_EPSILON,
    VendorInvoiceError,
    _blank,
    _date_text,
    _db_value,
    _dec,
    _header_table,
    _int,
    _invoice_schedule_table,
    _now,
    _payment_term_line_table,
    _payment_term_table,
    _s,
    apply_tenant_scope,
    plan_periods,
    round_amount,
)


class ScheduleMixin:
    # -------------------------------------------------------------- 应付期次（§23）
    def _generate_schedules(self, header: Dict[str, Any],
                            lines: Optional[List[Dict[str, Any]]] = None
                            ) -> List[Dict[str, Any]]:
        """过账时按付款条件生成应付期次（R-VI-34~35、R-VI-49，修订 R-VI-36）。

        · 蓝票按付款条件摊分（R-VI-34）；`cancellation` 仍不生成（从未生成过期次）
        · 红字 / 贷项 / 借项 / 调整单按期次镜像生成带符号期次（R-VI-49）：
          原期次只读，负额 / 正额期次追加，净额由求和表达，不就地扣减
        · Σ 期次金额 = 发票 gross_amount，尾差归最后一期（R-VI-34）
        · 头表付款条件为空时按带出链补（PO → 供应商默认 → 即期），并回写快照
        · 全额即期：空条件或条件无行 ⇒ 1 期 100%，due_date = invoice_date
        · 期次到期日早于发票日期 ⇒ VENDOR_INVOICE_TERM_INVALID
        """
        category = _s(header.get('document_category'))
        if category == CATEGORY_CANCELLATION:
            return []
        if (category in (CATEGORY_CREDIT_MEMO, CATEGORY_DEBIT_MEMO,
                         CATEGORY_ADJUSTMENT)
                or _int(header.get('direction')) < 0):
            return self._generate_mirror_schedules(header)

        invoice_date_text = _date_text(header.get('invoice_date'))
        payment_term_id = header.get('payment_term_id')
        if _blank(payment_term_id):
            payment_term_id = self._resolve_payment_term(header, lines)
            if not _blank(payment_term_id):
                header['payment_term_id'] = payment_term_id
                self.ds.execute(
                    'UPDATE {0} SET payment_term_id = ?, updated_at = ? '
                    'WHERE id = ?'.format(_header_table()),
                    [payment_term_id, _now(), _int(header.get('id'))],
                )
        term = None
        term_lines: List[Dict[str, Any]] = []
        if not _blank(payment_term_id):
            term = self._load_payment_term(payment_term_id)
            if term is not None:
                term_lines = self._load_payment_term_lines(payment_term_id)
        if not term or not term_lines:
            periods = [{
                'ratio': Decimal('100'),
                'due_date': invoice_date_text,
                'payment_term_line_id': None,
            }]
        else:
            periods = self._build_periods(term, term_lines, header.get('invoice_date'))

        for period in periods:
            if period['due_date'] < invoice_date_text:
                raise VendorInvoiceError(
                    '期次到期日 {0} 早于发票日期 {1}'.format(
                        period['due_date'], invoice_date_text),
                    'VENDOR_INVOICE_TERM_INVALID', 'payment_term_id')

        gross = _dec(header.get('gross_amount'))
        decimals = self._amount_decimals(header)
        amounts = self._allocate_schedule_amounts(gross, periods, decimals)
        total = sum((item['amount'] for item in amounts), Decimal('0'))
        if abs(total - gross) > SCHEDULE_AMOUNT_EPSILON:
            raise VendorInvoiceError(
                '期次金额合计 {0} 不等于发票价税合计 {1}'.format(total, gross),
                'VENDOR_INVOICE_AMOUNT_MISMATCH', 'gross_amount')

        now = _now()
        rows = []
        for index, item in enumerate(amounts):
            row = {
                'invoice_id': _int(header.get('id')),
                'schedule_no': index + 1,
                'payment_term_line_id': item['payment_term_line_id'],
                'ratio_percent': float(round_amount(item['ratio'], 4)),
                'due_date': item['due_date'],
                # 期次金额按币种精度落库，非固定 4 位
                'amount': float(round_amount(item['amount'], decimals)),
                'amount_applied': 0,
                'status': 'open',
                'created_at': now,
                'updated_at': now,
            }
            row['id'] = self._insert_schedule(row)
            rows.append(row)
        return rows

    def _resolve_payment_term(self, header: Dict[str, Any],
                              lines: Optional[List[Dict[str, Any]]]
                              ) -> Optional[int]:
        """带出链（§23.5）：行锚点回溯 PO → 供应商档案默认 → None（即期）。"""
        from meta.services.vendor_payment_term_service import (
            VendorPaymentTermService,
        )
        return VendorPaymentTermService(self.ds).resolve(
            header.get('supplier_account_id'), lines or [])

    def _build_periods(self, term: Dict[str, Any],
                       term_lines: List[Dict[str, Any]],
                       invoice_date: Any) -> List[Dict[str, Any]]:
        from meta.services.payment_term_guard_service import PaymentTermGuardError
        from meta.services.payment_term_schedule_service import (
            compute_due_date, resolve_base_date)
        try:
            base = resolve_base_date(term, invoice_date)
            periods = []
            for line in sorted(term_lines, key=lambda r: int(r.get('seq') or 0)):
                periods.append({
                    'ratio': _dec(line.get('percentage')),
                    'due_date': compute_due_date(base, line).strftime('%Y-%m-%d'),
                    'payment_term_line_id': line.get('id'),
                })
        except PaymentTermGuardError as error:
            raise VendorInvoiceError(
                str(error), 'VENDOR_INVOICE_TERM_INVALID', 'payment_term_id') from error
        return periods

    @staticmethod
    def _allocate_schedule_amounts(gross: Decimal,
                                   periods: List[Dict[str, Any]],
                                   decimals: int) -> List[Dict[str, Any]]:
        """前 N-1 期按比例舍入到币种精度，最后一期吸收尾差；非正期次顺延合并。

        算法唯一实现 = `core.schedule_generator.plan_periods`（CAP-02），
        本方法只负责把期次元数据按 `index` 回挂。
        """
        plan = plan_periods(
            gross, [period['ratio'] for period in periods],
            decimals=decimals, skip_non_positive=True)
        return [dict(periods[item['index']], amount=item['amount'],
                     ratio=item['ratio']) for item in plan]

    def _generate_mirror_schedules(self, header: Dict[str, Any]
                                   ) -> List[Dict[str, Any]]:
        """R-VI-49：红字 / 调整单按期次镜像生成带符号期次（原期次只读）。

        · 源单 = `reversal_of_invoice_id` 或 `adjustment_of_invoice_id`
        · 按源期次 `ratio_percent` 把本单带符号 gross 摊到各期，尾差归最后一期
        · `due_date` / `payment_term_line_id` 沿用源期次；负额期次 `ratio_percent` 取负
        · 源单无期次（缺付款条件 / 无回指）⇒ 不生成，audit 记
          `schedule_skip_reason='source_has_no_schedule'`
        """
        invoice_id = _int(header.get('id'))
        source_id = _int(header.get('reversal_of_invoice_id')
                         or header.get('adjustment_of_invoice_id'))
        source_rows = []
        if source_id:
            source_rows = self._rows(
                'SELECT payment_term_line_id, ratio_percent, due_date FROM {0} '
                'WHERE invoice_id = ? ORDER BY schedule_no'.format(
                    _invoice_schedule_table()),
                [source_id], _invoice_schedule_table())
        if not source_rows:
            self._audit(invoice_id, 'schedule_skip', extra={
                'schedule_skip_reason': 'source_has_no_schedule',
                'source_invoice_id': source_id or None,
            })
            return []

        gross = _dec(header.get('gross_amount'))
        decimals = self._amount_decimals(header)
        now = _now()
        allocated = Decimal('0')
        rows = []
        for index, source in enumerate(source_rows):
            ratio = _dec(source.get('ratio_percent'))
            if index < len(source_rows) - 1:
                amount = round_amount(
                    gross * ratio / Decimal('100'), decimals)
                allocated += amount
            else:
                amount = round_amount(gross - allocated, decimals)
            row = {
                'invoice_id': invoice_id,
                'schedule_no': index + 1,
                'payment_term_line_id': source.get('payment_term_line_id'),
                'ratio_percent': float(round_amount(
                    -abs(ratio) if amount < 0 else ratio, 4)),
                'due_date': source.get('due_date'),
                'amount': float(round_amount(amount, decimals)),
                'amount_applied': 0,
                'status': 'open',
                'created_at': now,
                'updated_at': now,
            }
            row['id'] = self._insert_schedule(row)
            rows.append(row)
        return rows

    def _load_payment_term(self, term_id: Any) -> Optional[Dict[str, Any]]:
        table = _payment_term_table()
        sql, params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE id = ?'.format(table), [term_id], table,
            data_source=self.ds)
        rows = self.ds.query(sql, params)
        return rows[0] if rows else None

    def _load_payment_term_lines(self, term_id: Any) -> List[Dict[str, Any]]:
        table = _payment_term_line_table()
        sql, params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE payment_term_id = ? ORDER BY seq'.format(table),
            [term_id], table, data_source=self.ds)
        return self.ds.query(sql, params)
