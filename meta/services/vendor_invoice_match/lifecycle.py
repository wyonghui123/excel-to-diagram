# -*- coding: utf-8 -*-
"""LifecycleMixin：主流程 match/submit/post/cancel（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

from meta.core.document_lifecycle import ConfirmationSpec, DocumentLifecycleService
from meta.services.vendor_invoice_match.helpers import (
    Any,
    Dict,
    MATCH_EXCEPTION,
    MATCH_MATCHED,
    MATCH_OVERRIDDEN,
    Optional,
    STATUS_CANCELLED,
    STATUS_DRAFT,
    STATUS_POSTED,
    STATUS_SUBMITTED,
    TransitionConflict,
    TransitionService,
    VendorInvoiceError,
    _header_table,
    _int,
    _now,
)


class LifecycleMixin:
    # ------------------------------------------------------------------ 公共入口
    def match(self, invoice_id: Any, *, user_name: str = 'system',
              persist: bool = True) -> Dict[str, Any]:
        """计算匹配结果（只算不写边，Spec §6.1 draft→submitted 语义）。"""
        header = self._require_header(invoice_id)
        if header.get('status') not in (STATUS_DRAFT, STATUS_SUBMITTED):
            raise VendorInvoiceError(
                '当前状态不允许匹配: {0}'.format(header.get('status')), 'VI_STATE_INVALID', 'status')

        lines = self._load_lines(invoice_id)
        if not lines:
            raise VendorInvoiceError('采购发票至少需要一行明细', 'VI_EMPTY', 'lines')

        self._validate_anchors(lines)
        self._validate_source_policy(header, lines)
        self._validate_direction(header, lines)
        self._validate_currency(header, lines)
        self._validate_supplier(header, lines)

        normalized = [self._normalize_line_anchors(header, line) for line in lines]
        results = [self._match_line(header, line) for line in normalized]
        self._validate_price_source_consistency(header, normalized, results)
        self._validate_line_tax(header, normalized, results)
        # R-VI-41/42 会改写行级 match_status，须在聚合前执行
        charge_reason = self._validate_charge_reconciliation(header, normalized, results)

        match_status, match_reason = self._aggregate(results)
        if charge_reason:
            match_status, match_reason = MATCH_EXCEPTION, charge_reason
        if persist:
            for result in results:
                self._persist_line_result(result)
            header_status = MATCH_OVERRIDDEN if match_status == MATCH_OVERRIDDEN else match_status
            self.ds.execute(
                'UPDATE {0} SET match_status = ?, match_exception_reason = ?, '
                'match_matched_at = ?, match_matched_by = ?, updated_at = ? WHERE id = ?'.format(_header_table()),
                [header_status, match_reason, _now(), user_name, _now(), _int(invoice_id)],
            )
        return {
            'invoice_id': _int(invoice_id),
            'match_status': match_status,
            'match_exception_reason': match_reason,
            'lines': results,
        }

    def submit(self, invoice_id: Any, *, user_name: str = 'system') -> Dict[str, Any]:
        """draft → submitted：校验 + 只计算匹配结果，不写 doc_flow 边。"""
        header = self._require_header(invoice_id)
        if header.get('status') != STATUS_DRAFT:
            raise VendorInvoiceError(
                '只有草稿可提交，当前: {0}'.format(header.get('status')), 'VI_STATE_INVALID', 'status')
        lines = self._load_lines(invoice_id)
        if not lines:
            raise VendorInvoiceError('采购发票至少需要一行明细', 'VI_EMPTY', 'lines')
        self._validate_amounts(header, lines)
        self._validate_exchange_rate(header)
        self._validate_return_credit_limit(header, lines)
        # R-VI-55：提交时即校验供应商发票号（红字/调整单豁免）
        self._validate_supplier_invoice_no(header)

        result = self.match(invoice_id, user_name=user_name)
        if result.get('match_status') == MATCH_EXCEPTION:
            raise VendorInvoiceError(
                '匹配异常，需先处理或放行: {0}'.format(result.get('match_exception_reason') or ''),
                'VI_MATCH_EXCEPTION', 'match_status')

        # W8-P1：匹配通过后、置 submitted 前，把本票费用行摊到本票物料行
        self._allocate_charges(invoice_id, header)

        self._apply_header_transition(header, 'submit', STATUS_SUBMITTED)
        self._audit(invoice_id, 'submit', user_name=user_name,
                    extra={'match_status': result.get('match_status')})
        return dict(result, status=STATUS_SUBMITTED)

    def _allocate_charges(self, invoice_id: Any, header: Dict[str, Any]) -> None:
        """W8-P1：提交时把本票费用行摊到本票物料行（开关关闭则静默跳过）。"""
        from meta.services.vendor_invoice_charge_allocation_service import (
            ChargeAllocationError,
            VendorInvoiceChargeAllocationService,
        )
        try:
            VendorInvoiceChargeAllocationService(self.ds).apply(
                invoice_id, header=header)
        except ChargeAllocationError as exc:
            raise VendorInvoiceError(exc.message, exc.rule, exc.field)

    def _match_freight_lines(self, lines) -> None:
        """[P2-e] 运费/附加费行按 freight_match_key 反查计费行并回写引用。

        spec §7 D3「发票反查」：计费金额仍以运费单 rate 冻结值为准，这里只
        把 freight_order_lines.matched_invoice_line_id 回指到本发票行。
        键非空但未命中/已被其他发票行占用 ⇒ 抛错阻断过账（fail-closed）；
        键为空的历史行直接跳过（兼容存量与未挂计费来源的费用行）。
        """
        from meta.services.freight_order_service import (
            FreightOrderError,
            FreightOrderService,
        )
        service = None
        for line in lines:
            key = (line.get('freight_match_key') or '').strip()
            if not key:
                continue
            if service is None:
                service = FreightOrderService(data_source=self.ds)
            try:
                service.match_invoice_line(key, invoice_line_id=line.get('id'))
            except FreightOrderError as exc:
                raise VendorInvoiceError(
                    '运费计费行反查失败: {0}'.format(exc.message),
                    exc.rule or 'VI_FREIGHT_MATCH', 'freight_match_key')

    def post(self, invoice_id: Any, *, user_name: str = 'system') -> Dict[str, Any]:
        """submitted → posted：写 billing + ap_match 边（贷项/取消单写红字冲减）。"""

        def precheck(header: Dict[str, Any]) -> Dict[str, Any]:
            lines = self._load_lines(invoice_id)
            if not lines:
                raise VendorInvoiceError('采购发票至少需要一行明细', 'VI_EMPTY', 'lines')
            self._validate_exchange_rate(header)
            # W12 过账策略：发票号必填 / 期间窗口 / 供应商启用（R-VI-55/56/57）
            self._validate_supplier_invoice_no(header)
            self._validate_posting_window(
                header.get('posting_date') or header.get('invoice_date'), header)
            self._validate_supplier_active(header)
            return {'lines': lines}

        def work(header: Dict[str, Any], context: Dict[str, Any]):
            result = self.match(invoice_id, user_name=user_name)
            match_status = result.get('match_status')
            if match_status not in (MATCH_MATCHED, MATCH_OVERRIDDEN):
                raise VendorInvoiceError(
                    '匹配未通过，禁止过账: {0}'.format(result.get('match_exception_reason') or match_status),
                    'VI_MATCH_EXCEPTION', 'match_status')

            duplicate = self.find_duplicate(
                header.get('supplier_account_id'), header.get('supplier_invoice_no'),
                exclude_id=_int(invoice_id))
            if duplicate and not self._has_duplicate_override(invoice_id):
                raise VendorInvoiceError(
                    '重复发票: 供应商发票号 {0} 已存在于 {1}'.format(
                        header.get('supplier_invoice_no'), duplicate.get('invoice_no')),
                    'VI_DUPLICATE', 'supplier_invoice_no')

            normalized = [self._normalize_line_anchors(header, line)
                          for line in context['lines']]
            self._validate_return_credit_limit(header, normalized)
            self._write_edges(header, normalized)
            # P2-e 发票反查：运费行按 freight_match_key 回指计费行（同一事务）
            self._match_freight_lines(context['lines'])
            return {'match_status': match_status, 'lines': context['lines']}

        def apply_status(header: Dict[str, Any], context) -> None:
            # [P3-2b] 表头状态写入统一走 TransitionService（guard → CAS）；
            # posting_date 沿用原 COALESCE 语义：已存在则保持。
            posting_date = (header.get('posting_date')
                            or header.get('invoice_date') or _now())
            self._apply_header_transition(header, 'post', STATUS_POSTED,
                                          {'posting_date': posting_date})

        def after_commit(header: Dict[str, Any], result) -> None:
            self._audit(invoice_id, 'post', user_name=user_name,
                        extra={'match_status': result['match_status'],
                               'document_category': header.get('document_category')})

        outcome = DocumentLifecycleService(self.ds).run_confirmation(
            ConfirmationSpec(
                record_id=invoice_id,
                to_status=STATUS_POSTED,
                load=lambda: self._require_header(invoice_id),
                from_status=(STATUS_SUBMITTED,),
                replay=lambda header: {
                    'invoice_id': _int(invoice_id), 'status': STATUS_POSTED,
                    'match_status': header.get('match_status'),
                    'already_posted': True},
                precheck=precheck,
                work=work,
                apply_status=apply_status,
                # AP Payment Plan（R-VI-34~37）：过账即按期次生成；红字/取消单跳过
                after_write=lambda header, result: self._generate_schedules(
                    header, result.get('lines')),
                after_commit=after_commit,
                error=lambda message, current: VendorInvoiceError(
                    '只有已提交的发票可过账，当前: {0}'.format(current),
                    'VI_STATE_INVALID', 'status'),
            ))

        if outcome.replayed:
            return outcome.payload
        return {
            'invoice_id': _int(invoice_id),
            'status': STATUS_POSTED,
            'match_status': outcome.work['match_status'],
        }

    def cancel(self, invoice_id: Any, *, user_name: str = 'system') -> Dict[str, Any]:
        """draft / submitted → cancelled（posted 不可取消，Spec §6.1）。"""
        header = self._require_header(invoice_id)
        if header.get('status') == STATUS_CANCELLED:
            return {'invoice_id': _int(invoice_id), 'status': STATUS_CANCELLED, 'already_cancelled': True}
        if header.get('status') not in (STATUS_DRAFT, STATUS_SUBMITTED):
            raise VendorInvoiceError(
                '已过账发票不可取消，请走红冲: {0}'.format(header.get('status')),
                'VI_STATE_INVALID', 'status')
        self._apply_header_transition(header, 'cancel', STATUS_CANCELLED)
        self._audit(invoice_id, 'cancel', user_name=user_name)
        return {'invoice_id': _int(invoice_id), 'status': STATUS_CANCELLED}

    def _apply_header_transition(self, header: Dict[str, Any], action: str,
                                 to_state: str,
                                 extra_sets: Optional[Dict[str, Any]] = None) -> None:
        """[P3-2b] 发票头状态写入统一走 TransitionService（guard → CAS）。"""
        try:
            TransitionService(self.ds, 'vendor_invoice',
                              _header_table()).apply(
                action, header['id'],
                from_state=str(header.get('status') or ''),
                to_state=to_state, extra_sets=extra_sets or {})
        except TransitionConflict as error:
            raise VendorInvoiceError(
                '发票状态已被并发修改，请刷新后重试', 'VI_STATE_INVALID',
                'status') from error
