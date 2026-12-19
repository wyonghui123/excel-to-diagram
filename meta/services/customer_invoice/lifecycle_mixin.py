# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 发票生命周期（提交/过账/红冲/彻底回滚）

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from typing import Any, Dict, Optional

from meta.core.data_access import atomic as _atomic
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_invoice.constants import (
    SCHEDULE_TABLE,
    SCOPE_BO,
    STATUS_DRAFT,
    STATUS_SUBMITTED,
    STATUS_POSTED,
    STATUS_CANCELLED,
    STATUS_REVERSED,
    DOCUMENT_CATEGORY_INVOICE
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _now,
    _today,
    _blank,
    _date_text,
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoiceLifecycleMixin:
    """发票生命周期（提交/过账/红冲/彻底回滚）。"""

    def recalc(self, invoice_id: Any) -> Dict[str, Any]:
        header = self._require_header(invoice_id)
        if header['status'] not in (STATUS_DRAFT, STATUS_SUBMITTED):
            raise CustomerInvoiceError(
                '仅草稿 / 已提交发票可重算金额', field_name='status',
                rule='INVOICE_STATE_INVALID')
        with _atomic(self.ds):
            return self._recalc_impl(invoice_id)

    # ================================================================ 状态流转

    def load(self, invoice_id: Any) -> Dict[str, Any]:
        """只读加载（action 层幂等预检用，不写库）。"""
        header = self._require_header(invoice_id)
        return {'header': header, 'lines': self._load_invoice_lines(invoice_id)}

    def find_reversal(self, invoice_id: Any) -> Optional[Dict[str, Any]]:
        """返回原票的红字发票头（id/invoice_no/status），无则 None。"""
        return self._find_red_invoice(invoice_id)

    def submit(self, invoice_id: Any) -> Dict[str, Any]:
        with _atomic(self.ds):
            header = self._require_header(invoice_id)
            if header['status'] != STATUS_DRAFT:
                raise CustomerInvoiceError(
                    '仅草稿发票可提交', field_name='status',
                    rule='INVOICE_STATE_INVALID')
            lines = self._load_invoice_lines(invoice_id)
            if not lines:
                raise CustomerInvoiceError('发票没有任何行，禁止提交',
                                           field_name='lines',
                                           rule='INVOICE_SOURCE_INVALID')
            role = self._resolve_document_meta(
                header.get('document_type_id'))['document_role']
            if role == DOCUMENT_CATEGORY_INVOICE and not self._is_red(header):
                self._assert_lines_available(lines)
            self._apply_status(header, 'submit')
        return {'id': int(invoice_id), 'status': STATUS_SUBMITTED}

    def cancel(self, invoice_id: Any) -> Dict[str, Any]:
        with _atomic(self.ds):
            header = self._require_header(invoice_id)
            if header['status'] not in (STATUS_DRAFT, STATUS_SUBMITTED):
                raise CustomerInvoiceError(
                    '仅草稿 / 已提交发票可取消', field_name='status',
                    rule='INVOICE_STATE_INVALID')
            self._apply_status(header, 'cancel')
        return {'id': int(invoice_id), 'status': STATUS_CANCELLED}

    def post(self, invoice_id: Any,
             posting_date: Optional[str] = None) -> Dict[str, Any]:
        """submitted → posted：期次 + billed 回写 + doc_flow + billing_status。"""
        with _atomic(self.ds):
            header = self._require_header(invoice_id)
            if header['status'] != STATUS_SUBMITTED:
                raise CustomerInvoiceError(
                    '仅已提交发票可过账', field_name='status',
                    rule='INVOICE_STATE_INVALID')
            lines = self._load_invoice_lines(invoice_id)
            if not lines:
                raise CustomerInvoiceError('发票没有任何行，禁止过账',
                                           field_name='lines',
                                           rule='INVOICE_SOURCE_INVALID')
            role = self._resolve_document_meta(
                header.get('document_type_id'))['document_role']
            is_invoice = role == DOCUMENT_CATEGORY_INVOICE
            is_red = self._is_red(header)
            if is_invoice and not is_red:
                self._assert_lines_available(lines)
            totals = self._assert_header_totals(header, lines)
            # [CUSTOMER_CREDIT P0] 过账前同一事务信用检查（未迁移库自动跳过）
            self._run_customer_credit_guard_for_post(header)

            post_date = posting_date or header.get('posting_date') \
                or _date_text(header['invoice_date'])
            if _date_text(post_date) < _date_text(header['invoice_date']):
                raise CustomerInvoiceError(
                    '过账日期不能早于发票日期 %s' % header['invoice_date'],
                    field_name='posting_date',
                    rule='INVOICE_POSTING_DATE_INVALID')

            if not is_red:
                self._generate_schedules(header, totals['gross_amount'])

            if is_red:
                self._apply_billed(lines, sign=-1)
                self._write_doc_flow_edges(header, lines)
            elif is_invoice:
                self._apply_billed(lines, sign=1)
                self._write_doc_flow_edges(header, lines)
            elif any(not _blank(line.get('shipment_line_id'))
                     or not _blank(line.get('schedule_id')) for line in lines):
                # 借项等非发票正向单据不得回写开票进度（防御性 fail-closed）
                raise CustomerInvoiceError(
                    '非发票正向单据不得引用发货行 / 开票计划期次',
                    field_name='document_type_id',
                    rule='INVOICE_DEBIT_BILLED_WRITEBACK_FORBIDDEN')

            self._apply_status(header, 'post', extra_sets={
                'posting_date': post_date,
                'net_amount': self._db_value(totals['net_amount']),
                'tax_amount': self._db_value(totals['tax_amount']),
                'gross_amount': self._db_value(totals['gross_amount'])})
            if is_invoice or is_red:
                self._recompute_orders_for_lines(lines)
        self._emit_accounting_event_hook(header)
        logger.info('[customer_invoice] posted id=%s no=%s gross=%s',
                    invoice_id, header.get('invoice_no'),
                    totals['gross_amount'])
        return {'id': int(invoice_id), 'status': STATUS_POSTED,
                'posting_date': post_date, 'amounts': totals}

    def _run_customer_credit_guard_for_post(self, header: Dict[str, Any]) -> None:
        """过账信用守卫：同事务先锁档案行再算投影敞口；阻断抛结构化错误。"""
        try:
            from meta.services.customer_credit.common import credit_tables_ready
        except Exception:  # noqa: BLE001
            return
        if not credit_tables_ready(self.ds):
            return
        from meta.services.customer_credit.check_service import (
            CustomerCreditCheckService,
        )
        result = CustomerCreditCheckService(self.ds).check_invoice(
            int(header['id']), persist=True)
        if result.get('skipped'):
            return
        if not result.get('action_allowed', True):
            error = result.get('error') or {}
            raise CustomerInvoiceError(
                error.get('message') or '客户信用检查未通过',
                field_name='credit',
                rule=error.get('code') or 'CREDIT_BLOCKED',
                code=error.get('code') or 'CREDIT_BLOCKED',
                details=error.get('data'))

    def reverse(self, invoice_id: Any, reason: str,
                invoice_date: Optional[str] = None) -> Dict[str, Any]:
        """posted → reversed：生成红字发票并回滚开票进度。"""
        if _blank(reason):
            raise CustomerInvoiceError('红冲原因必填', field_name='reversal_reason',
                                       rule='INVOICE_REVERSE_INVALID')
        # 取号必须在独立事务外（NumberSequenceEngine 硬约束），先做只读预检
        pre_header = self._require_header(invoice_id)
        red_type_id = self._assert_reversible(pre_header)
        red_direction = self._resolve_document_meta(red_type_id)['direction']
        red_date = invoice_date or _today()
        original_posting = _date_text(pre_header.get('posting_date')
                                      or pre_header.get('invoice_date'))
        if red_date < original_posting:
            raise CustomerInvoiceError(
                '红字发票日期不能早于原过账日期 %s' % original_posting,
                field_name='invoice_date',
                rule='INVOICE_POSTING_DATE_INVALID')
        # 统一逆向引擎：副作用顺序 / 事务 / 状态推进由 doc_effect.reversal 声明，
        # 本服务只负责事务外预检与取号（NumberSequenceEngine 硬约束）。
        from meta.core import reversal_orchestrator
        from meta.core.reversal_orchestrator import ReversalError

        red_no = self._allocate_number(red_date, red_type_id)

        try:
            outcome = reversal_orchestrator.execute(
                self.ds, schema_id=SCOPE_BO, doc_id=invoice_id, reason=reason,
                params={'invoice_no': red_no, 'invoice_date': red_date,
                        'direction': red_direction})
        except ReversalError as error:
            raise CustomerInvoiceError(
                str(error), field_name=error.field_name,
                rule=error.rule or error.code) from error

        document = dict(outcome.document or {})
        red_header_id = document.get('id')
        logger.info('[customer_invoice] reversed id=%s -> red=%s no=%s',
                    invoice_id, red_header_id,
                    document.get('invoice_no') or red_no)
        return {'id': int(invoice_id), 'status': STATUS_REVERSED,
                'red_invoice_id': red_header_id,
                'red_invoice_no': document.get('invoice_no') or red_no,
                'red_line_ids': list(document.get('line_ids') or []),
                'amounts': dict(document.get('amounts') or {})}

    # ================================================================ 逆向平台

    def create_red_document(self, invoice_id: Any, *, invoice_no: str,
                            invoice_date: Any,
                            reason: str) -> Dict[str, Any]:
        """红字单创建器：镜像原发票 + 负数量/负金额行，直接置 posted。

        单号与业务日期由调用方在事务外预分配后经 ``params`` 透传；
        状态推进（原单 → reversed）由编排器统一执行。
        """
        if _blank(invoice_no):
            raise CustomerInvoiceError(
                '红字发票单号未由调用方预分配', field_name='invoice_no',
                rule='INVOICE_NUMBER_UNAVAILABLE')
        header = self._require_header(invoice_id)
        red_type_id = self._assert_reversible(header)
        red_direction = self._resolve_document_meta(red_type_id)['direction']
        lines = self._load_invoice_lines(invoice_id)
        if not lines:
            raise CustomerInvoiceError('原发票没有行，无法红冲',
                                       field_name='lines',
                                       rule='INVOICE_SOURCE_INVALID')

        original_posting = _date_text(header.get('posting_date')
                                      or header.get('invoice_date'))
        red_header = dict(header)
        for key in ('id', 'created_at', 'updated_at', 'created_by',
                    'updated_by', 'invoice_no', 'status'):
            red_header.pop(key, None)
        red_header.update({
            'invoice_no': invoice_no,
            'document_type_id': red_type_id,
            'invoice_date': invoice_date,
            'posting_date': max(_date_text(invoice_date), original_posting),
            'reversal_of_invoice_id': header['id'],
            'reversal_reason': reason,
            'status': STATUS_DRAFT,
        })
        red_header = self.prepare_header(red_header, for_reversal=True)

        red_header_id = self._insert_header(red_header)
        red_lines = [self._negate_line(line, index + 1,
                                       direction=red_direction)
                     for index, line in enumerate(lines)]
        red_line_ids = self._insert_lines(red_header_id, red_lines)
        totals = self._recalc_impl(red_header_id)
        self._write_status(red_header_id, STATUS_POSTED)
        logger.info('[customer_invoice] red letter id=%s no=%s <- %s',
                    red_header_id, red_header['invoice_no'], invoice_id)
        return {'id': red_header_id, 'invoice_no': red_header['invoice_no'],
                'line_ids': red_line_ids, 'direction': red_direction,
                'reversal_of_invoice_id': int(invoice_id),
                'amounts': totals}

    def release_billed_for_invoice(self, invoice_id: Any,
                                   sign: int = -1) -> Dict[str, Any]:
        """按发票行回滚/回写开票进度（发货行 / 订单行 / 计划期次累计）。"""
        lines = self._load_invoice_lines(invoice_id)
        if lines:
            self._apply_billed(lines, sign=sign)
        return {'count': len(lines)}

    def cancel_schedules_for_invoice(self, invoice_id: Any) -> Dict[str, Any]:
        """取消原发票的全部应收期次（红冲后不再计划收款）。"""
        clause, extra = tenant_condition(SCHEDULE_TABLE, self.ds)
        sql = ("UPDATE %s SET status = 'cancelled', updated_at = ? "
               'WHERE invoice_id = ?' % SCHEDULE_TABLE)
        params = [_now(), invoice_id]
        if clause:
            sql += ' AND ' + clause
            params += extra
        cursor = self.ds.execute(sql, params)
        return {'count': int(getattr(cursor, 'rowcount', 0) or 0)}

    def write_doc_flow_for_invoice(self, invoice_id: Any) -> Dict[str, Any]:
        """写该发票行的转单事实边（红字口径为反向引用边，幂等）。"""
        header = self._require_header(invoice_id)
        lines = self._load_invoice_lines(invoice_id)
        if lines:
            self._write_doc_flow_edges(header, lines)
        return {'count': len(lines)}

    def recompute_billing_for_invoice(self, invoice_id: Any) -> Dict[str, Any]:
        """按该发票行重算关联销售订单的派生开票状态。"""
        lines = self._load_invoice_lines(invoice_id)
        if lines:
            self._recompute_orders_for_lines(lines)
        return {'count': len(lines)}

    # ================================================================ 期次

    def _assert_reversible(self, header: Dict[str, Any]) -> int:
        """红冲前置条件：仅正向发票、无既有红字、仅已过账、无活跃核销。

        返回红字单据类型 id（源类型 `reversal_type_id`）。角色不合法时
        一律 `INVOICE_REVERSE_ROLE_UNSUPPORTED`，不做兜底猜测。
        """
        meta = self._resolve_document_meta(header.get('document_type_id'))
        reversal_type_id = meta.get('reversal_type_id')
        if (meta.get('document_role') != DOCUMENT_CATEGORY_INVOICE
                or int(meta.get('direction') or 0) != 1
                or _blank(reversal_type_id)):
            raise CustomerInvoiceError(
                '单据类型 %s 不支持红冲（仅正向发票且配置 reversal_type_id）'
                % (meta.get('code') or header.get('document_type_id')),
                field_name='document_type_id',
                rule='INVOICE_REVERSE_ROLE_UNSUPPORTED')
        red_meta = self._resolve_document_meta(reversal_type_id)
        if int(red_meta.get('direction') or 0) != -1:
            raise CustomerInvoiceError(
                '红冲目标类型 %s 方向必须为 -1'
                % (red_meta.get('code') or reversal_type_id),
                field_name='document_type_id',
                rule='INVOICE_REVERSE_ROLE_UNSUPPORTED')
        # 一致性（AC-10.3）：类型元数据声明可红冲 ⇔ YAML 声明 doc_effect.reversal，
        # 任一缺失均 fail-closed，不做兜底猜测。
        from meta.core import reversal_orchestrator

        if not reversal_orchestrator.supports(SCOPE_BO):
            raise CustomerInvoiceError(
                '单据类型 %s 配置了 reversal_type_id=%s，但 customer_invoice.yaml '
                '未声明 doc_effect.reversal'
                % (meta.get('code') or header.get('document_type_id'),
                   reversal_type_id),
                field_name='document_type_id',
                rule='REVERSAL_NOT_DECLARED')
        if self._find_red_invoice(header['id']):
            raise CustomerInvoiceError(
                '该发票已存在红字发票，禁止重复红冲',
                field_name='reversal_of_invoice_id',
                rule='INVOICE_REVERSE_EXISTS')
        if header['status'] != STATUS_POSTED:
            raise CustomerInvoiceError(
                '仅已过账发票可红冲', field_name='status',
                rule='INVOICE_STATE_INVALID')
        self._assert_no_active_allocation(header['id'])
        return int(reversal_type_id)

    def _allocate_number(self, invoice_date: Any,
                         document_type_id: Any) -> str:
        """事务外取号；序列缺失 / 分配失败统一转域错误。"""
        from meta.services.document_number_service import (
            DocumentNumberError, DocumentNumberService)
        try:
            number = DocumentNumberService(self.ds).allocate_for(
                'customer_invoice',
                {'invoice_date': invoice_date,
                 'document_type_id': document_type_id},
                required=True)
        except DocumentNumberError as error:
            raise CustomerInvoiceError(
                str(error), field_name='invoice_no',
                rule='INVOICE_NUMBER_UNAVAILABLE') from error
        if not number:
            raise CustomerInvoiceError(
                '发票取号失败', field_name='invoice_no',
                rule='INVOICE_NUMBER_UNAVAILABLE')
        return number
