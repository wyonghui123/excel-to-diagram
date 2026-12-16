# -*- coding: utf-8 -*-
"""待开票台账 → 草稿采购发票（M2）。

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §6

约束：
  · 可开票量只读视图（经 `VendorInvoiceMatchService._open_qty_for`，F1–F3），
    本模块不重算余量；
  · 建单委派既有创建路径（`_insert_header` / `_insert_lines`），本模块不写 INSERT；
  · 只生成草稿、不写回源单：草稿不占可开票量（OQ-8），过账并匹配后才扣减；
  · 锚点落列按 `vendor_invoice.yaml` 的 `line_source_policy.invoice`
    （订单计划行 / 收货行 / 发货行 / 寄售消耗结算行）。

动作：`supplier_uninvoiced.generate_invoice`
入参：source_object、source_line_id、qty?、unit_price?、invoice_date?、
      supplier_invoice_no?、dry_run?
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.core.meta_repository import MetaRepository
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.supplier_uninvoiced_service import (
    LEDGER_VIEW,
    SupplierUninvoicedError,
    _to_float,
)
from meta.services.vendor_invoice_amount_service import VendorInvoiceAmountService
from meta.services.vendor_invoice_match_service import (
    ANCHOR_SPECS,
    MATCH_UNMATCHED,
    VendorInvoiceError,
    VendorInvoiceMatchService,
)
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import today_str

logger = logging.getLogger(__name__)

ACTION_ID = 'supplier_uninvoiced.generate_invoice'

TYPE_SCOPE_BO = 'vendor_invoice'
TYPE_INVOICE = 'VENDOR_INVOICE'

#: `line_source_policy.invoice` 允许的锚点（B5 委外不在其中）
SOURCE_SPECS = {
    spec.source_bo: spec for spec in ANCHOR_SPECS
    if spec.source_bo in (
        'purchase_order_schedule',
        'receipt_line',
        'shipment_line',
        'consignment_settlement_line',
    )
}

PRICE_SOURCE_VALUES = ('po', 'manual', 'adjustment')
ZERO_EPS = 1e-6

ERR_ANCHOR_UNSUPPORTED = 'SUPPLIER_UNINVOICED_ANCHOR_UNSUPPORTED'
ERR_ANCHOR_NOT_INVOICEABLE = 'SUPPLIER_UNINVOICED_ANCHOR_NOT_INVOICEABLE'
ERR_QTY_INVALID = 'SUPPLIER_UNINVOICED_QTY_INVALID'
ERR_QTY_EXCEEDED = 'SUPPLIER_UNINVOICED_QTY_EXCEEDED'
ERR_PRICE_REQUIRED = 'SUPPLIER_UNINVOICED_PRICE_REQUIRED'
ERR_VENDOR_MISSING = 'SUPPLIER_UNINVOICED_VENDOR_MISSING'
ERR_CURRENCY_MISSING = 'SUPPLIER_UNINVOICED_CURRENCY_MISSING'
ERR_TYPE_MISSING = 'SUPPLIER_UNINVOICED_TYPE_MISSING'
ERR_AMOUNT_FAILED = 'SUPPLIER_UNINVOICED_AMOUNT_FAILED'
ERR_NUMBER_UNAVAILABLE = 'SUPPLIER_UNINVOICED_NUMBER_UNAVAILABLE'
ERR_GENERATE_FAILED = 'SUPPLIER_UNINVOICED_GENERATE_FAILED'


class SupplierUninvoicedInvoiceError(Exception):
    """开票动作业务错误（code 供前端/测试断言）。"""

    def __init__(self, message, code, details=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


def _int_or_none(value):
    if _blank(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _num_or_none(value):
    """保留 None 语义的数值转换（`_to_float` 会把 None 变 0.0）。"""
    if _blank(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class SupplierUninvoicedInvoiceGenerator:
    """台账锚点 → 草稿采购发票（dry_run 返回预填值）。"""

    def __init__(self, data_source, *, amount_service=None,
                 number_allocator=None):
        self.ds = data_source
        self.invoice_service = VendorInvoiceMatchService(data_source)
        self.amount_service = amount_service or VendorInvoiceAmountService(data_source)
        self._number_allocator = number_allocator
        self._po_header_cache = {}

    # -------------------------------------------------------------- 入口
    def generate(self, *, source_object, source_line_id, qty=None,
                 unit_price=None, invoice_date=None, supplier_invoice_no=None,
                 dry_run=False):
        spec = SOURCE_SPECS.get(source_object)
        if spec is None:
            raise SupplierUninvoicedInvoiceError(
                '该锚点类型暂不支持生成发票: %s' % source_object,
                ERR_ANCHOR_UNSUPPORTED, {'source_object': source_object})
        anchor_id = _int_or_none(source_line_id)
        if anchor_id is None:
            raise SupplierUninvoicedInvoiceError(
                '缺少有效的 source_line_id', ERR_QTY_INVALID,
                {'source_line_id': source_line_id})

        row = self._ledger_row(source_object, anchor_id)
        if row is None:
            raise SupplierUninvoicedInvoiceError(
                '该锚点不在可开票台账中（不存在或当前不可开票）',
                ERR_ANCHOR_NOT_INVOICEABLE,
                {'source_object': source_object, 'source_line_id': anchor_id})

        # 守卫 + 路由 + 读视图（算术唯一真源）
        open_qty = self.invoice_service._open_qty_for(spec, anchor_id)
        if open_qty <= ZERO_EPS:
            raise SupplierUninvoicedInvoiceError(
                '该锚点没有可开票余量', ERR_ANCHOR_NOT_INVOICEABLE,
                {'source_object': source_object,
                 'source_line_id': anchor_id, 'open_qty': open_qty})

        requested = _to_float(qty) if not _blank(qty) else open_qty
        if requested <= ZERO_EPS:
            raise SupplierUninvoicedInvoiceError(
                '开票数量必须大于 0', ERR_QTY_INVALID, {'qty': qty})
        if requested > open_qty + ZERO_EPS:
            raise SupplierUninvoicedInvoiceError(
                '开票数量超过可开票余量', ERR_QTY_EXCEEDED,
                {'qty': requested, 'open_qty': open_qty})

        price = _num_or_none(unit_price)
        price_overridden = price is not None
        if price is None:
            price = _num_or_none(row.get('valuation_price'))
        if price is None:
            raise SupplierUninvoicedInvoiceError(
                '锚点缺少计价单价，请填写单价后重试', ERR_PRICE_REQUIRED,
                {'source_object': source_object, 'source_line_id': anchor_id})

        when = invoice_date or today_str()
        org_id = _int_or_none(row.get('tenant_id'))
        supplier_account_id = self._resolve_supplier_account(row)
        currency_code = row.get('currency_code')
        po_header = self._po_header(row)
        currency_id = (po_header or {}).get('currency_id') or \
            self._currency_id(currency_code)
        exchange_rate = (po_header or {}).get('exchange_rate') or \
            _to_float(row.get('exchange_rate')) or 1
        tax_code_id, description = self._source_line_tax(row)
        document_type_id = self._resolve_type_id(TYPE_INVOICE)
        if document_type_id is None:
            raise SupplierUninvoicedInvoiceError(
                '采购发票单据类型未配置（VENDOR_INVOICE）', ERR_TYPE_MISSING)

        line_values = self._line_values(
            spec=spec, row=row, anchor_id=anchor_id, qty=requested,
            unit_price=price, price_overridden=price_overridden,
            tax_code_id=tax_code_id, description=description,
            currency_id=currency_id, document_type_id=document_type_id,
            org_id=org_id, invoice_date=when)

        header_values = self._header_values(
            row=row, org_id=org_id, supplier_account_id=supplier_account_id,
            currency_id=currency_id, exchange_rate=exchange_rate,
            document_type_id=document_type_id, invoice_date=when,
            supplier_invoice_no=supplier_invoice_no,
            po_header=po_header or {}, line_values=line_values)

        if dry_run:
            return {
                'dry_run': True,
                'source_object': source_object,
                'source_line_id': anchor_id,
                'open_qty': open_qty,
                'qty': line_values['qty'],
                'unit_price': line_values['unit_price'],
                'currency_code': currency_code,
                'invoice_date': when,
                'tax_code_id': tax_code_id,
                'description': description,
                'net_amount': line_values['net_amount'],
                'tax_amount': line_values['tax_amount'],
                'gross_amount': line_values['gross_amount'],
                'price_source': line_values['price_source'],
                'header': header_values,
                'line': line_values,
                'open_qty_unchanged': True,
                'note': '保存为草稿不占可开票量，过账并匹配后才扣减',
            }

        invoice_no = self._allocate_number(when, document_type_id)
        now = MetaRepository.now()
        header_values = dict(header_values)
        header_values.update({
            'invoice_no': invoice_no,
            'created_at': now,
            'created_by': 'system',
            'updated_at': now,
            'updated_by': 'system',
        })
        invoice_id = self.invoice_service._insert_header(header_values)
        if not invoice_id:
            raise SupplierUninvoicedInvoiceError(
                '草稿采购发票创建失败', ERR_GENERATE_FAILED,
                {'invoice_no': invoice_no})
        line_values = dict(line_values)
        line_values.update({'created_at': now})
        line_ids = self.invoice_service._insert_lines(
            invoice_id, [line_values], now, negate=False,
            match_status=MATCH_UNMATCHED, link_original=False)
        self._audit(invoice_id, source_object, anchor_id)

        return {
            'dry_run': False,
            'invoice_id': invoice_id,
            'invoice_no': invoice_no,
            'invoice_line_id': line_ids[0] if line_ids else None,
            'source_object': source_object,
            'source_line_id': anchor_id,
            'open_qty': open_qty,
            'qty': line_values['qty'],
            'unit_price': line_values['unit_price'],
            'invoice_date': when,
            'net_amount': line_values['net_amount'],
            'tax_amount': line_values['tax_amount'],
            'gross_amount': line_values['gross_amount'],
            'open_qty_unchanged': True,
            'note': '已保存为草稿，草稿不占可开票量；过账并匹配后才扣减',
        }

    # -------------------------------------------------------------- 查询
    def _ledger_row(self, source_object, anchor_id):
        # 视图无 id 列；锚点 (source_object, source_line_id) 一行唯一，LIMIT 1 即可
        sql = ('SELECT * FROM {0} WHERE source_object = ? '
               'AND source_line_id = ? LIMIT 1').format(LEDGER_VIEW)
        try:
            rows = self.ds.query(sql, [source_object, anchor_id])
        except Exception as exc:  # noqa: BLE001
            raise SupplierUninvoicedInvoiceError(
                '台账视图不可用: %s' % exc,
                'VI_LEDGER_VIEW_MISSING') from exc
        return rows[0] if rows else None

    def _po_header(self, row):
        order_id = _int_or_none(row.get('order_id'))
        if order_id is None:
            return None
        if order_id in self._po_header_cache:
            return self._po_header_cache[order_id]
        try:
            rows = self.ds.query(
                'SELECT * FROM purchase_orders WHERE id = ? LIMIT 1', [order_id])
        except Exception:  # noqa: BLE001 - 表缺失按无抬头处理
            rows = []
        self._po_header_cache[order_id] = rows[0] if rows else None
        return self._po_header_cache[order_id]

    def _source_line_tax(self, row):
        """锚点行的描述 / 税码（B4 消耗行无这两列，返回 None）。"""
        order_line_id = _int_or_none(row.get('order_line_id'))
        if order_line_id is None:
            return None, None
        try:
            rows = self.ds.query(
                'SELECT * FROM purchase_order_lines WHERE id = ? LIMIT 1',
                [order_line_id])
        except Exception:  # noqa: BLE001
            rows = []
        if not rows:
            return None, None
        line = rows[0]
        return line.get('tax_code_id'), line.get('description')

    def _currency_id(self, code):
        try:
            rows = self.ds.query(
                'SELECT id FROM currencies WHERE code = ? ORDER BY id LIMIT 1',
                [code])
        except Exception:  # noqa: BLE001
            rows = []
        if not rows:
            raise SupplierUninvoicedInvoiceError(
                '未找到币种档案: %s' % code, ERR_CURRENCY_MISSING,
                {'currency_code': code})
        return rows[0].get('id')

    def _resolve_type_id(self, code):
        rows = MetaRepository(self.ds, 'type_definition').query(
            "scope_bo = ? AND level = 'header' AND code = ? AND status = 'active'",
            [TYPE_SCOPE_BO, code], columns='id', order_by='id', limit=1)
        return rows[0].get('id') if rows else None

    def _resolve_supplier_account(self, row):
        account_id = _int_or_none(row.get('supplier_account_id'))
        if account_id is not None:
            return account_id
        party_id = _int_or_none(row.get('supplier_party_id'))
        if party_id is None:
            raise SupplierUninvoicedInvoiceError(
                '锚点缺少供应商档案', ERR_VENDOR_MISSING)
        try:
            pr_sql, pr_params = tenant_condition(
                'party_relations', self.ds, column_prefix='pr.')
            va_sql, va_params = tenant_condition(
                'vendor_accounts', self.ds, column_prefix='va.')
            sql = (
                'SELECT va.id FROM vendor_accounts va '
                'JOIN party_relations pr ON pr.id = va.relation_id '
                "WHERE pr.role = 'vendor' AND pr.party2_id = ?"
            )
            if pr_sql:
                sql += ' AND ' + pr_sql
            if va_sql:
                sql += ' AND ' + va_sql
            rows = self.ds.query(
                sql + ' ORDER BY va.id LIMIT 1',
                [party_id] + list(pr_params) + list(va_params))
        except Exception:  # noqa: BLE001
            rows = []
        if not rows:
            raise SupplierUninvoicedInvoiceError(
                '该供应商无默认档案，无法生成发票', ERR_VENDOR_MISSING,
                {'supplier_party_id': party_id})
        return rows[0].get('id')

    # -------------------------------------------------------------- 组装
    def _line_values(self, *, spec, row, anchor_id, qty, unit_price,
                     price_overridden, tax_code_id, description,
                     currency_id, document_type_id, org_id, invoice_date):
        payload = {
            'item_id': row.get('item_id'),
            'description': description,
            'qty': float(qty),
            'uom_id': row.get('uom_id'),
            'unit_price': float(unit_price),
            'price_includes_tax': 0,
            'tax_code_id': tax_code_id,
        }
        order = {
            'currency_id': currency_id,
            'org_id': org_id,
            'document_type_id': document_type_id,
            'order_date': invoice_date,
        }
        try:
            amounts = self.amount_service.preview_line_values(payload, order)
        except Exception as exc:  # noqa: BLE001 - 税率缺失等金额异常按业务失败返回
            raise SupplierUninvoicedInvoiceError(
                '发票行金额计算失败: %s' % exc, ERR_AMOUNT_FAILED) from exc

        price_source = 'manual' if price_overridden else (
            row.get('price_source') if row.get('price_source') in PRICE_SOURCE_VALUES
            else 'po')
        values = {
            spec.field: int(anchor_id),
            'order_id': _int_or_none(row.get('order_id')),
            'order_line_id': _int_or_none(row.get('order_line_id')),
            'item_id': row.get('item_id'),
            'description': description,
            'qty': float(qty),
            'uom_id': row.get('uom_id'),
            'unit_price': float(unit_price),
            'price_includes_tax': 0,
            'price_source': price_source,
            'tax_code_id': tax_code_id,
            'tax_rate_percent': (float(amounts['tax_rate_percent'])
                                 if amounts.get('tax_rate_percent') is not None
                                 else None),
            'net_amount': float(amounts['net_amount']),
            'tax_amount': float(amounts['tax_amount']),
            'gross_amount': float(amounts['gross_amount']),
        }
        return values

    def _header_values(self, *, row, org_id, supplier_account_id,
                       currency_id, exchange_rate, document_type_id,
                       invoice_date, supplier_invoice_no, po_header,
                       line_values):
        return {
            'document_type_id': document_type_id,
            'document_category': 'invoice',
            'direction': 1,
            'invoice_date': invoice_date,
            'status': 'draft',
            'match_status': 'unmatched',
            'match_pricing_mode': 'manual',
            'match_mode': row.get('match_mode'),
            'supplier_account_id': supplier_account_id,
            'supplier_party_id': _int_or_none(row.get('supplier_party_id')),
            'supplier_invoice_no': supplier_invoice_no,
            'currency_id': currency_id,
            'exchange_rate': exchange_rate,
            'exchange_rate_type': po_header.get('exchange_rate_type'),
            'exchange_rate_date': po_header.get('exchange_rate_date'),
            'payment_term_id': po_header.get('payment_term_id'),
            'purchase_org_id': po_header.get('purchase_org_id'),
            'org_id': org_id,
            'net_amount': line_values['net_amount'],
            'tax_amount': line_values['tax_amount'],
            'gross_amount': line_values['gross_amount'],
            'rounding_diff': 0,
        }

    def _allocate_number(self, invoice_date, document_type_id):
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
            raise SupplierUninvoicedInvoiceError(
                '采购发票单号分配失败: %s' % exc, ERR_NUMBER_UNAVAILABLE) from exc

    def _audit(self, invoice_id, source_object, anchor_id):
        try:
            from meta.services.audit_service import AuditService
            AuditService(self.ds).log(
                'vendor_invoice', int(invoice_id), 'generate_from_ledger',
                user_name='system',
                extra_data={'source': source_object,
                            'source_line_id': anchor_id})
        except Exception as exc:  # noqa: BLE001 - 审计失败不阻断业务
            logger.warning('[supplier_uninvoiced] 发票生成审计失败: %s', exc)


def _error(message, code, details=None):
    payload = {'success': False, 'data': None, 'error_code': code,
               'message': message}
    if details:
        payload['details'] = details
    return payload


def supplier_uninvoiced_generate_invoice_handler(params: Dict[str, Any],
                                                 context=None) -> Dict[str, Any]:
    """BO Action 入口：`supplier_uninvoiced.generate_invoice`。"""
    p = params or {}
    inject_user_context()
    generator = SupplierUninvoicedInvoiceGenerator(_action_data_source())
    try:
        data = generator.generate(
            source_object=p.get('source_object'),
            source_line_id=p.get('source_line_id') or p.get('anchor_id'),
            qty=p.get('qty'),
            unit_price=p.get('unit_price'),
            invoice_date=p.get('invoice_date'),
            supplier_invoice_no=p.get('supplier_invoice_no'),
            dry_run=bool(p.get('dry_run')))
    except SupplierUninvoicedInvoiceError as exc:
        return _error(exc.message, exc.code, exc.details)
    except VendorInvoiceError as exc:
        return _error(getattr(exc, 'message', str(exc)),
                      getattr(exc, 'code', ERR_ANCHOR_NOT_INVOICEABLE))
    except SupplierUninvoicedError as exc:
        return _error(exc.message, exc.code, exc.details)
    except Exception as exc:  # noqa: BLE001 - 动作入口不放大 500 细节
        logger.exception('[supplier_uninvoiced] 生成草稿发票失败: %s', exc)
        return _error('生成草稿采购发票失败: %s' % exc, ERR_GENERATE_FAILED)
    return {'success': True, 'data': data}


def _action_data_source():
    """动作执行用 meta 库数据源（测试可 monkeypatch）。"""
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def register_supplier_uninvoiced_actions(registry) -> None:
    """注册 `supplier_uninvoiced.generate_invoice`（M2）。"""
    registry.register(
        ACTION_ID,
        supplier_uninvoiced_generate_invoice_handler,
        governance='audit',
        description='从待开票台账锚点生成草稿采购发票（不写回源单）',
        object_type='supplier_uninvoiced',
        category='procurement',
        permission_required='vendor_invoice:create',
        idempotent=False,
        requires_auth=True,
    )