# -*- coding: utf-8 -*-
"""采购合同期次 → 采购发票动作（Wave B / 阶段 12）。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §4.3

注册动作 `purchase_contract.generate_invoice`：
  · 入参 `schedule_id`（必填）、`invoice_date`（可选，默认今天）、`dry_run`（可选）；
  · 前置：合同 `status='active'`、期次 `status='planned'`、
    `milestone_type ∈ {advance, milestone, final}`；
  · 幂等：`schedule.invoice_id` 非空直接返回该发票（`ALREADY_INVOICED`）；
  · 类型映射：`advance` → `VENDOR_PREPAYMENT`，其余 → `VENDOR_INVOICE`；
  · 金额：`ratio_percent/100 × line.net_amount`，无比例时 `planned_qty × unit_price`，
    统一走 `VendorInvoiceAmountService.preview_line_values` 按币种精度舍入；
  · 回写：单事务内 `schedule.status='invoiced'` + `schedule.invoice_id`；
  · `dry_run` 只算不落库。

边界（本波不做）：预付款冲抵 / 核销、质保金、合同级付款计划对象。
"""

import logging
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from meta.services.vendor_invoice_amount_service import VendorInvoiceAmountService

logger = logging.getLogger(__name__)

SCHEDULE_TABLE = 'purchase_contract_schedules'
LINE_TABLE = 'purchase_contract_lines'
CONTRACT_TABLE = 'purchase_contracts'
HEADER_TABLE = 'vendor_invoices'
INVOICE_LINE_TABLE = 'vendor_invoice_lines'

TYPE_SCOPE_BO = 'vendor_invoice'
TYPE_PREPAYMENT = 'VENDOR_PREPAYMENT'
TYPE_INVOICE = 'VENDOR_INVOICE'

MILESTONE_TYPES = ('advance', 'milestone', 'final')
STATUS_PLANNED = 'planned'
STATUS_INVOICED = 'invoiced'


def _envelope_error(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _num(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _blank(value: Any) -> bool:
    return value is None or value == ''


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _set_user_context() -> None:
    """把当前请求用户塞进 BO 框架上下文（审计 / 权限拦截器依赖）。"""
    try:
        from flask import request
        from meta.services.auth_middleware import get_current_user
        from meta.core.bo_framework import bo_framework
        current_user = get_current_user()
        if not current_user:
            return
        bo_framework.set_user_context(
            user_id=current_user.get('user_id'),
            user_name=current_user.get('display_name') or current_user.get(
                'username', 'unknown'),
            ip_address=request.remote_addr,
        )
    except Exception:  # noqa: BLE001 - 无请求上下文（任务链路）时跳过
        pass


class PurchaseContractInvoiceError(Exception):
    """带业务错误码的生成失败。"""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message = message
        self.code = code


class PurchaseContractInvoiceGenerator:
    """期次 → 草稿采购发票（只写发票域两张表 + 期次回写）。"""

    def __init__(self, ds, *, amount_service=None,
                 number_allocator: Optional[Callable[..., str]] = None):
        self.ds = ds
        self.amount_service = amount_service or VendorInvoiceAmountService(ds)
        self._number_allocator = number_allocator

    # ------------------------------------------------------------------ 入口
    def generate(self, schedule_id: Any, *, invoice_date: Any = None,
                 dry_run: bool = False) -> Dict[str, Any]:
        if _blank(schedule_id):
            return _envelope_error('缺少 schedule_id', 'INVALID_ARGUMENT')
        try:
            data = self._run(int(schedule_id),
                             invoice_date=_blank(invoice_date) and None
                             or str(invoice_date)[:10],
                             dry_run=bool(dry_run))
        except PurchaseContractInvoiceError as exc:
            return _envelope_error(exc.message, exc.code)
        return data

    # ------------------------------------------------------------------ 主流程
    def _run(self, schedule_id: int, *, invoice_date: Optional[str],
             dry_run: bool) -> Dict[str, Any]:
        schedule = self._one(
            'SELECT id, contract_line_id, period_from, period_to, planned_qty, '
            'ratio_percent, milestone_type, status, invoice_id '
            'FROM {0} WHERE id = ?'.format(SCHEDULE_TABLE), [schedule_id])
        if not schedule:
            raise PurchaseContractInvoiceError('合同期次不存在', 'SCHEDULE_NOT_FOUND')

        existing_id = schedule.get('invoice_id')
        if not _blank(existing_id):
            existing = self._one(
                'SELECT id, invoice_no, document_type_id, document_category, '
                'net_amount, status FROM {0} WHERE id = ?'.format(HEADER_TABLE),
                [existing_id]) or {}
            return {
                'success': True,
                'data': {
                    'invoice_id': int(existing_id),
                    'invoice_no': existing.get('invoice_no'),
                    'document_type_id': existing.get('document_type_id'),
                    'document_category': existing.get('document_category'),
                    'net_amount': _num(existing.get('net_amount')) or 0.0,
                    'status': existing.get('status'),
                    'already_invoiced': True,
                },
                'message': '该期次已生成发票，直接返回既有发票',
                'code': 'ALREADY_INVOICED',
            }

        line = self._one(
            'SELECT id, contract_id, item_id, description, uom_id, unit_price, '
            'tax_code_id, tax_rate_percent, net_amount, contract_amount, '
            'contract_qty, status FROM {0} WHERE id = ?'.format(LINE_TABLE),
            [schedule.get('contract_line_id')])
        if not line:
            raise PurchaseContractInvoiceError('合同行不存在', 'CONTRACT_LINE_MISSING')

        contract = self._one(
            'SELECT id, contract_no, status, supplier_party_id, '
            'supplier_account_id, currency_id, exchange_rate, '
            'exchange_rate_type, exchange_rate_date, payment_term_id, '
            'purchase_org_id, org_id FROM {0} WHERE id = ?'.format(CONTRACT_TABLE),
            [line.get('contract_id')])
        if not contract:
            raise PurchaseContractInvoiceError('采购合同不存在', 'CONTRACT_NOT_FOUND')
        if str(contract.get('status') or '') != 'active':
            raise PurchaseContractInvoiceError(
                '合同非 active 状态，禁止生成发票', 'CONTRACT_NOT_ACTIVE')

        if str(schedule.get('status') or '') != STATUS_PLANNED:
            raise PurchaseContractInvoiceError(
                '期次非 planned 状态，禁止生成发票', 'SCHEDULE_NOT_PLANNED')

        milestone = str(schedule.get('milestone_type') or '').strip()
        if milestone not in MILESTONE_TYPES:
            raise PurchaseContractInvoiceError(
                '期次缺少合法的里程碑类型（advance/milestone/final）',
                'MILESTONE_REQUIRED')

        type_code = TYPE_PREPAYMENT if milestone == 'advance' else TYPE_INVOICE
        document_type_id = self._resolve_type_id(type_code)
        if _blank(document_type_id):
            raise PurchaseContractInvoiceError(
                '缺少采购发票类型 {0}'.format(type_code), 'INVOICE_TYPE_MISSING')

        supplier_account_id = self._resolve_supplier_account(contract)

        invoice_date = invoice_date or datetime.now().strftime('%Y-%m-%d')
        line_values = self._line_values(schedule, line, contract,
                                        document_type_id, invoice_date)

        header_values = self._header_values(
            contract, supplier_account_id, document_type_id,
            type_code, invoice_date, line_values)

        if dry_run:
            return {
                'success': True,
                'data': {
                    'schedule_id': schedule_id,
                    'contract_id': contract.get('id'),
                    'contract_line_id': line.get('id'),
                    'document_type_id': document_type_id,
                    'document_type_code': type_code,
                    'document_category': header_values['document_category'],
                    'invoice_date': invoice_date,
                    'line': line_values,
                    'net_amount': header_values['net_amount'],
                    'tax_amount': header_values['tax_amount'],
                    'gross_amount': header_values['gross_amount'],
                    'dry_run': True,
                },
                'message': 'dry_run：仅返回将生成的发票类型与金额',
            }

        invoice_no = self._allocate_number(invoice_date, document_type_id)
        now = _now()
        with self.ds.transaction():
            invoice_id = self._insert_header(
                dict(header_values, invoice_no=invoice_no, created_at=now))
            self._insert_line(invoice_id, dict(line_values, created_at=now))
            cursor = self.ds.execute(
                'UPDATE {0} SET status = ?, invoice_id = ?, updated_at = ? '
                'WHERE id = ? AND status = ?'.format(SCHEDULE_TABLE),
                [STATUS_INVOICED, invoice_id, now, schedule_id, STATUS_PLANNED])
            if getattr(cursor, 'rowcount', 1) == 0:
                raise PurchaseContractInvoiceError(
                    '期次状态已变化，发票生成回滚', 'SCHEDULE_NOT_PLANNED')

        self._audit(invoice_id)

        return {
            'success': True,
            'data': {
                'invoice_id': invoice_id,
                'invoice_no': invoice_no,
                'schedule_id': schedule_id,
                'contract_id': contract.get('id'),
                'contract_line_id': line.get('id'),
                'document_type_id': document_type_id,
                'document_type_code': type_code,
                'document_category': header_values['document_category'],
                'invoice_date': invoice_date,
                'line': line_values,
                'net_amount': header_values['net_amount'],
                'tax_amount': header_values['tax_amount'],
                'gross_amount': header_values['gross_amount'],
                'dry_run': False,
            },
            'message': '已由合同期次生成草稿采购发票',
        }

    # ------------------------------------------------------------------ 金额
    def _line_values(self, schedule: Dict[str, Any], line: Dict[str, Any],
                     contract: Dict[str, Any], document_type_id: Any,
                     invoice_date: str) -> Dict[str, Any]:
        ratio = _num(schedule.get('ratio_percent'))
        planned_qty = _num(schedule.get('planned_qty'))
        unit_price = _num(line.get('unit_price')) or 0.0
        currency_id = contract.get('currency_id')

        if ratio is not None and ratio > 0:
            base = _num(line.get('net_amount'))
            if base is None:
                base = _num(line.get('contract_amount')) or 0.0
            target_net = round(base * ratio / 100.0,
                               self.amount_service._currency_decimals(currency_id))
            if unit_price > 0:
                qty = round(target_net / unit_price, 6)
            else:
                qty = 1.0
                unit_price = target_net
        else:
            qty = planned_qty or 0.0

        payload = {
            'qty': qty,
            'unit_price': unit_price,
            'price_includes_tax': 0,
            'tax_code_id': line.get('tax_code_id'),
        }
        order = {
            'currency_id': currency_id,
            'org_id': contract.get('org_id'),
            'document_type_id': document_type_id,
            'order_date': invoice_date,
        }
        try:
            amounts = self.amount_service.preview_line_values(payload, order)
        except Exception as exc:  # noqa: BLE001 - 税率缺失等金额异常按业务失败返回
            raise PurchaseContractInvoiceError(
                '发票行金额计算失败: {0}'.format(exc), 'AMOUNT_CALC_FAILED') from exc

        return {
            'contract_line_id': line.get('id'),
            'contract_schedule_id': schedule.get('id'),
            'item_id': line.get('item_id'),
            'description': line.get('description'),
            'qty': float(qty),
            'uom_id': line.get('uom_id'),
            'unit_price': float(unit_price),
            'price_includes_tax': 0,
            'tax_code_id': line.get('tax_code_id'),
            'tax_rate_percent': float(amounts['tax_rate_percent'])
            if amounts.get('tax_rate_percent') is not None else None,
            'net_amount': float(amounts['net_amount']),
            'tax_amount': float(amounts['tax_amount']),
            'gross_amount': float(amounts['gross_amount']),
        }

    # ------------------------------------------------------------------ 抬头
    def _header_values(self, contract: Dict[str, Any], supplier_account_id: Any,
                       document_type_id: Any, type_code: str, invoice_date: str,
                       line_values: Dict[str, Any]) -> Dict[str, Any]:
        category = 'prepayment' if type_code == TYPE_PREPAYMENT else 'invoice'
        return {
            'document_type_id': document_type_id,
            'document_category': category,
            'direction': 1,
            'invoice_date': invoice_date,
            'status': 'draft',
            'match_status': 'unmatched',
            'match_pricing_mode': 'manual',
            'supplier_account_id': supplier_account_id,
            'supplier_party_id': contract.get('supplier_party_id'),
            'currency_id': contract.get('currency_id'),
            'exchange_rate': contract.get('exchange_rate'),
            'exchange_rate_type': contract.get('exchange_rate_type'),
            'exchange_rate_date': contract.get('exchange_rate_date'),
            'payment_term_id': contract.get('payment_term_id'),
            'purchase_org_id': contract.get('purchase_org_id'),
            'org_id': contract.get('org_id'),
            'contract_id': contract.get('id'),
            'net_amount': line_values['net_amount'],
            'tax_amount': line_values['tax_amount'],
            'gross_amount': line_values['gross_amount'],
            'rounding_diff': 0,
        }

    # ------------------------------------------------------------------ 落库
    def _insert_header(self, data: Dict[str, Any]) -> int:
        columns = [key for key, value in data.items() if value is not None]
        payload = [data[key] for key in columns]
        names = ', '.join(columns)
        marks = ', '.join('?' for _ in columns)
        cursor = self.ds.execute(
            'INSERT INTO {0} ({1}) VALUES ({2})'.format(HEADER_TABLE, names, marks),
            payload)
        invoice_id = int(getattr(cursor, 'lastrowid', 0) or 0)
        if not invoice_id:
            raise PurchaseContractInvoiceError(
                '发票头写入失败', 'INVOICE_INSERT_FAILED')
        return invoice_id

    def _insert_line(self, invoice_id: int, data: Dict[str, Any]) -> None:
        data = dict(data, invoice_id=invoice_id, line_no=1,
                    match_status='unmatched', updated_at=data.get('created_at'))
        columns = [key for key, value in data.items() if value is not None]
        payload = [data[key] for key in columns]
        names = ', '.join(columns)
        marks = ', '.join('?' for _ in columns)
        self.ds.execute(
            'INSERT INTO {0} ({1}) VALUES ({2})'.format(
                INVOICE_LINE_TABLE, names, marks), payload)

    def _allocate_number(self, invoice_date: str, document_type_id: Any) -> str:
        if self._number_allocator is not None:
            return self._number_allocator(invoice_date, document_type_id)
        try:
            from meta.services.document_number_service import DocumentNumberService
            return DocumentNumberService(self.ds).allocate_for(
                TYPE_SCOPE_BO,
                {'invoice_date': invoice_date,
                 'document_type_id': int(document_type_id)},
                required=True)
        except Exception as exc:  # noqa: BLE001
            raise PurchaseContractInvoiceError(
                '采购发票单号分配失败: {0}'.format(exc),
                'NUMBER_UNAVAILABLE') from exc

    # ------------------------------------------------------------------ 查询
    def _resolve_type_id(self, code: str) -> Any:
        rows = self.ds.query(
            "SELECT id FROM type_definitions WHERE scope_bo = ? AND level = 'header' "
            "AND code = ? AND status = 'active' ORDER BY id LIMIT 1",
            [TYPE_SCOPE_BO, code])
        return rows[0].get('id') if rows else None

    def _resolve_supplier_account(self, contract: Dict[str, Any]) -> Any:
        account_id = contract.get('supplier_account_id')
        if not _blank(account_id):
            return account_id
        party_id = contract.get('supplier_party_id')
        if _blank(party_id):
            raise PurchaseContractInvoiceError(
                '合同缺少供应商，无法生成发票', 'VENDOR_ACCOUNT_MISSING')
        try:
            rows = self.ds.query(
                'SELECT va.id FROM vendor_accounts va '
                'JOIN party_relations pr ON pr.id = va.relation_id '
                "WHERE pr.role = 'vendor' AND pr.party2_id = ? "
                'ORDER BY va.id LIMIT 1', [party_id])
        except Exception:  # noqa: BLE001 - 表缺失按无档案处理
            rows = []
        if not rows:
            raise PurchaseContractInvoiceError(
                '合同未指定供应商档案，且该供应商无默认档案',
                'VENDOR_ACCOUNT_MISSING')
        return rows[0].get('id')

    def _one(self, sql: str, params) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(sql, params)
        return rows[0] if rows else None

    def _audit(self, invoice_id: int) -> None:
        try:
            from meta.services.audit_service import AuditService
            AuditService(self.ds).log(
                'vendor_invoice', int(invoice_id), 'generate_from_contract',
                user_name='system',
                extra_data={'source': 'purchase_contract_schedule'})
        except Exception as exc:  # noqa: BLE001 - 审计失败不阻断业务
            logger.warning('[purchase_contract] 发票生成审计失败: %s', exc)


def purchase_contract_generate_invoice_handler(params: Dict[str, Any],
                                               context=None) -> Dict[str, Any]:
    """BO Action 入口：`purchase_contract.generate_invoice`。"""
    p = params or {}
    schedule_id = p.get('schedule_id') or p.get('purchase_contract_schedule_id')
    _set_user_context()
    generator = PurchaseContractInvoiceGenerator(_get_ds())
    return generator.generate(
        schedule_id,
        invoice_date=p.get('invoice_date'),
        dry_run=bool(p.get('dry_run')))
