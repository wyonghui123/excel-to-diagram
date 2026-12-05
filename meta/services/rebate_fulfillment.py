# -*- coding: utf-8 -*-
"""返利兑现适配器（F-2 / TBD-13）
=================================

兑现形态：
- ``credit_note``：贷项通知单（客户冲应收 / 供应商冲应付）
- ``ap_offset``：应收应付冲销（引用既有单据，不重复造单）
- ``cash``：客户退款 / 供应商收款（引用付款单据）

方向约束由 ``FULFILLMENT_DOC_TYPES`` 决定；未配置方向或形态直接报错。
每个形态由注入的 issuer 落实，issuer 返回已生成单据 id（或 ``{'doc_id': id}``）。
兑现失败抛异常，由结算服务捕获为可重试错误，不回滚已过账分录。
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Dict, Optional
from meta.core.coercion import now_iso
from meta.core.guard_support import as_decimal as _dec

FULFILLMENT_METHODS = ('credit_note', 'ap_offset', 'cash')
DEFAULT_METHOD = 'credit_note'

_Q4 = Decimal('0.0001')
_Q6 = Decimal('0.000001')


#: 方向 × 兑现形态 → 兑现单据类型（与 rebate_settlement.fulfillment_doc_type 口径一致）
FULFILLMENT_DOC_TYPES = {
    'customer': {
        'credit_note': 'customer_invoice',
        'ap_offset': 'ap_offset',
        'cash': 'payment',
    },
    'supplier': {
        'credit_note': 'supplier_invoice',
        'ap_offset': 'ap_offset',
        'cash': 'payment',
    },
}


class RebateFulfillmentError(ValueError):
    """带业务错误码的兑现异常。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_doc_type(direction: Optional[str],
                     method: Optional[str]) -> str:
    """解析兑现单据类型，校验方向与形态组合。"""
    matrix = FULFILLMENT_DOC_TYPES.get((direction or '').lower())
    if not matrix:
        raise RebateFulfillmentError(
            'FULFILLMENT_DIRECTION_INVALID',
            '未知返利方向: {0}'.format(direction))
    resolved = (method or DEFAULT_METHOD).lower()
    doc_type = matrix.get(resolved)
    if not doc_type:
        raise RebateFulfillmentError(
            'FULFILLMENT_METHOD_INVALID',
            '方向 {0} 不支持兑现形态 {1}'.format(direction, method))
    return doc_type


class RebateFulfillmentService:
    """按兑现形态分派 issuer 的适配器（无状态，可单测）。"""

    def __init__(self,
                 issuers: Optional[Dict[str, Callable[[Dict[str, Any]], Any]]] = None):
        self.issuers: Dict[str, Callable[[Dict[str, Any]], Any]] = dict(issuers or {})

    def register(self, method: str,
                 issuer: Callable[[Dict[str, Any]], Any]) -> None:
        if method not in FULFILLMENT_METHODS:
            raise RebateFulfillmentError(
                'FULFILLMENT_METHOD_INVALID',
                '非法兑现形态: {0}'.format(method))
        self.issuers[method] = issuer

    def resolve_doc_type(self, direction: Optional[str],
                         method: Optional[str]) -> str:
        return resolve_doc_type(direction, method)

    def issue(self, settlement: Dict[str, Any],
              direction: Optional[str] = None) -> Dict[str, Any]:
        """执行兑现，返回 ``{method, doc_type, doc_id}``。"""
        method = (settlement.get('settlement_method') or DEFAULT_METHOD).lower()
        doc_type = resolve_doc_type(direction, method)
        issuer = self.issuers.get(method)
        if issuer is None:
            raise RebateFulfillmentError(
                'FULFILLMENT_ADAPTER_MISSING',
                '未配置兑现适配器: {0}'.format(method))
        result = issuer(settlement)
        doc_id = result.get('doc_id') if isinstance(result, dict) else result
        if doc_id in (None, ''):
            raise RebateFulfillmentError(
                'FULFILLMENT_DOC_MISSING', '兑现入口未返回单据 id')
        return {'method': method, 'doc_type': doc_type, 'doc_id': doc_id}


class CustomerCreditNoteIssuer:
    """客户方向贷项通知单：复用开票域 ``create_credit_on_account``。"""

    def __init__(self, data_source: Any = None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            self._ds = get_data_source()
        return self._ds

    def __call__(self, settlement: Dict[str, Any]) -> Any:
        from meta.core.parameter_reader import read_parameter
        from meta.services.customer_invoice_service import CustomerInvoiceService

        contract = self.ds.find_by_id(
            'rebate_contract', settlement.get('contract_id')) or {}
        if (contract.get('direction') or 'customer') != 'customer':
            raise RebateFulfillmentError(
                'FULFILLMENT_ADAPTER_MISSING',
                '供应商贷项兑现需注入 AP 侧适配器')
        lines = self.ds.find(
            'rebate_settlement_line', {'settlement_id': settlement.get('id')}) or []
        if not lines:
            raise RebateFulfillmentError(
                'FULFILLMENT_NO_LINES', '结算单无结算行，无法兑现')

        org_id = contract.get('org_id') or read_parameter(
            self.ds, 'default_org_id')
        customer_id = contract.get('partner_id')
        currency_id = self._currency_id(
            settlement.get('currency') or contract.get('currency'))
        if org_id in (None, '') or customer_id in (None, '') or currency_id in (None, ''):
            raise RebateFulfillmentError(
                'FULFILLMENT_MASTER_DATA_MISSING',
                '兑现缺少主数据（org/客户/币种）')

        debit = _dec(settlement.get('net_amount')) < 0
        sign = Decimal('1') if debit else Decimal('-1')
        payload = {
            'invoice_date': settlement.get('period_to'),
            'customer_account_id': customer_id,
            'currency_id': currency_id,
            'org_id': org_id,
            'reason': '返利结算 {0}'.format(settlement.get('code')),
            'lines': [self._line(line, contract, sign) for line in lines],
        }
        invoice_service = CustomerInvoiceService(self.ds)
        result = (invoice_service.create_debit_memo(payload) if debit
                  else invoice_service.create_credit_on_account(payload))
        return result.get('id') if isinstance(result, dict) else result

    def _currency_id(self, code: Optional[str]) -> Any:
        if not code:
            return None
        rows = self.ds.find('currencies', {'code': code}) or []
        return rows[0].get('id') if rows else None

    def _line(self, line: Dict[str, Any],
              contract: Dict[str, Any],
              sign: Decimal = Decimal('-1')) -> Dict[str, Any]:
        item_id = line.get('item_id')
        item = self.ds.find_by_id('items', item_id) if item_id else None
        uom_id = (item or {}).get('base_uom')
        tax_code_id = line.get('tax_code_id') or contract.get('tax_code_id')
        if uom_id in (None, '') or tax_code_id in (None, ''):
            raise RebateFulfillmentError(
                'FULFILLMENT_MASTER_DATA_MISSING',
                '结算行缺少商品/单位/税码')
        qty = abs(Decimal(str(line.get('volume_qty') or '1'))) or Decimal('1')
        amount = abs(Decimal(str(line.get('amount') or '0')))
        unit_price = (sign * amount / qty).quantize(
            Decimal('0.000001'), rounding=ROUND_HALF_UP)
        return {
            'description': '返利 {0}'.format(line.get('line_no') or ''),
            'item_id': item_id,
            'uom_id': uom_id,
            'tax_code_id': tax_code_id,
            'qty': str(qty),
            'unit_price': str(unit_price),
            'tax_rate_percent': str(line.get('tax_rate_percent') or 0),
        }


class SupplierCreditMemoIssuer:
    """供应商方向贷项凭证：生成负向采购贷项凭证（draft）并返回单据 id。

    采购发票域已有 ``credit_memo`` 单据类别与 ``direction=-1`` 语义，
    这里直接落 ``vendor_invoices`` + 结算行（头金额 = Σ行，R-VI-7）。
    """

    type_code = 'VENDOR_CREDIT_MEMO'

    def __init__(self, data_source: Any = None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            self._ds = get_data_source()
        return self._ds

    def __call__(self, settlement: Dict[str, Any]) -> Any:
        from meta.core.parameter_reader import read_parameter

        contract = self.ds.find_by_id(
            'rebate_contract', settlement.get('contract_id')) or {}
        if (contract.get('direction') or 'customer') != 'supplier':
            raise RebateFulfillmentError(
                'FULFILLMENT_ADAPTER_MISSING',
                '客户贷项兑现需注入 AR 侧适配器')
        lines = self.ds.find(
            'rebate_settlement_line', {'settlement_id': settlement.get('id')}) or []
        if not lines:
            raise RebateFulfillmentError(
                'FULFILLMENT_NO_LINES', '结算单无结算行，无法兑现')

        org_id = contract.get('org_id') or read_parameter(
            self.ds, 'default_org_id')
        supplier_account_id = contract.get('partner_id')
        currency_id = self._id_by_code(
            'currencies', settlement.get('currency') or contract.get('currency'))
        debit = _dec(settlement.get('net_amount')) < 0
        sign = Decimal('1') if debit else Decimal('-1')
        type_code = 'VENDOR_DEBIT_MEMO' if debit else self.type_code
        type_id = self._document_type_id(type_code)
        if (org_id in (None, '') or supplier_account_id in (None, '')
                or currency_id in (None, '') or type_id in (None, '')):
            raise RebateFulfillmentError(
                'FULFILLMENT_MASTER_DATA_MISSING',
                '兑现缺少主数据（org/供应商/币种/单据类型）')

        remark = '返利结算 {0}'.format(settlement.get('code'))
        existing = self.ds.find('vendor_invoices', {'remark': remark}) or []
        if existing:
            return existing[0].get('id')

        now = now_iso()
        invoice_date = settlement.get('period_to') or now[:10]
        invoice_no = self._invoice_no(
            settlement, invoice_date, type_id,
            'VDM-RB' if debit else 'VCM-RB')
        invoice_lines = [self._line(line, contract, sign) for line in lines]
        net = sum((_dec(item['net_amount']) for item in invoice_lines),
                  Decimal('0'))
        tax = sum((_dec(item['tax_amount']) for item in invoice_lines),
                  Decimal('0'))
        gross = sum((_dec(item['gross_amount']) for item in invoice_lines),
                    Decimal('0'))
        invoice_id = self.ds.insert('vendor_invoices', {
            'invoice_no': invoice_no,
            'document_type_id': type_id,
            'document_category': 'debit_memo' if debit else 'credit_memo',
            'direction': 1 if debit else -1,
            'invoice_date': invoice_date,
            'status': 'draft',
            'supplier_account_id': supplier_account_id,
            'supplier_party_id': self._supplier_party_id(supplier_account_id),
            'currency_id': currency_id,
            'exchange_rate': settlement.get('settlement_rate') or 1,
            'org_id': org_id,
            'net_amount': float(net),
            'tax_amount': float(tax),
            'gross_amount': float(gross),
            'rounding_diff': 0,
            'remark': remark,
            'created_at': now,
            'created_by': settlement.get('created_by'),
            'updated_at': now,
            'updated_by': settlement.get('created_by'),
        })
        for index, item in enumerate(invoice_lines, 1):
            payload = dict(item)
            payload.update({
                'invoice_id': invoice_id,
                'line_no': index,
                'currency_id': currency_id,
                'created_at': now,
                'updated_at': now,
            })
            self.ds.insert('vendor_invoice_lines', payload)
        return invoice_id

    def _line(self, line: Dict[str, Any],
              contract: Dict[str, Any],
              sign: Decimal = Decimal('-1')) -> Dict[str, Any]:
        qty = abs(_dec(line.get('volume_qty'))) or Decimal('1')
        net = sign * abs(_dec(line.get('amount')))
        raw_tax = line.get('tax_amount')
        if raw_tax not in (None, ''):
            tax = sign * abs(_dec(raw_tax))
        else:
            rate = _dec(line.get('tax_rate_percent'))
            tax = (net * rate / Decimal('100')).quantize(
                _Q4, rounding=ROUND_HALF_UP)
        return {
            'description': '返利 {0}'.format(line.get('line_no') or ''),
            'item_id': line.get('item_id'),
            'uom_id': self._uom_id(line.get('item_id')),
            'tax_code_id': line.get('tax_code_id') or contract.get('tax_code_id'),
            'qty': float(qty),
            'unit_price': float((net / qty).quantize(_Q6, rounding=ROUND_HALF_UP)),
            'tax_rate_percent': float(_dec(line.get('tax_rate_percent'))),
            'net_amount': float(net),
            'tax_amount': float(tax),
            'gross_amount': float(net + tax),
        }

    def _invoice_no(self, settlement: Dict[str, Any], invoice_date: Any,
                    type_id: Any, prefix: str = 'VCM-RB') -> str:
        """采购贷项/借项单号：优先序列，未绑定/失败回落稳定合成号。"""
        from meta.services.document_number_service import DocumentNumberService

        number, _via_facade = DocumentNumberService(
            self.ds).allocate_or_fallback(
                'vendor_invoice',
                {'invoice_date': invoice_date, 'document_type_id': type_id},
                lambda: '{0}-{1}'.format(prefix, settlement.get('id')))
        return number

    def _document_type_id(self, code: str) -> Any:
        rows = self.ds.find('type_definitions', {
            'code': code,
            'scope_bo': 'vendor_invoice',
            'level': 'header',
            'status': 'active',
        }) or []
        return rows[0].get('id') if rows else None

    def _id_by_code(self, table: str, code: Optional[str]) -> Any:
        if not code:
            return None
        rows = self.ds.find(table, {'code': code}) or []
        return rows[0].get('id') if rows else None

    def _supplier_party_id(self, supplier_account_id: Any) -> Any:
        account = self.ds.find_by_id('vendor_accounts', supplier_account_id) or {}
        relation_id = account.get('relation_id')
        if relation_id:
            relation = self.ds.find_by_id('party_relations', relation_id) or {}
            party_id = relation.get('party2_id') or relation.get('party1_id')
            if party_id:
                return party_id
        return supplier_account_id

    def _uom_id(self, item_id: Any) -> Any:
        if item_id in (None, ''):
            return None
        item = self.ds.find_by_id('items', item_id) or {}
        return item.get('base_uom')


class DirectionalCreditNoteIssuer:
    """按合同方向分派 AR / AP 贷项适配器。"""

    def __init__(self, data_source: Any = None):
        self._ds = data_source
        self.customer = CustomerCreditNoteIssuer(data_source)
        self.supplier = SupplierCreditMemoIssuer(data_source)

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            self._ds = get_data_source()
        return self._ds

    def __call__(self, settlement: Dict[str, Any]) -> Any:
        contract = self.ds.find_by_id(
            'rebate_contract', settlement.get('contract_id')) or {}
        if (contract.get('direction') or 'customer') == 'supplier':
            return self.supplier(settlement)
        return self.customer(settlement)


def build_default_fulfillment(data_source: Any = None) -> RebateFulfillmentService:
    """生产默认兑现装配：贷项按合同方向路由 AR/AP；冲抵/现金需外部注入 issuer。"""
    return RebateFulfillmentService({
        'credit_note': DirectionalCreditNoteIssuer(data_source),
    })


__all__ = [
    'FULFILLMENT_METHODS',
    'FULFILLMENT_DOC_TYPES',
    'RebateFulfillmentError',
    'RebateFulfillmentService',
    'CustomerCreditNoteIssuer',
    'SupplierCreditMemoIssuer',
    'DirectionalCreditNoteIssuer',
    'resolve_doc_type',
    'build_default_fulfillment',
]