# -*- coding: utf-8 -*-
"""[W2 2026-12-02] 返利业务量聚合与快照冻结

依据:
  docs/superpowers/specs/2026-12-02-rebate-domain-spec.md v0.7 FR-006
  docs/superpowers/plans/2026-12-02-rebate-domain-execution-plan.md RB-09 ~ RB-12

职责:
  - aggregate: 按合同资格条件从已过账销售事实聚合业务量（含排除/优先级/多币种）。
  - create_snapshot: 冻结一次聚合结果（config_hash + fact_count + detail_json）。
  - get_snapshot / ensure_snapshot: 结算只能读取快照，不重新聚合。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from meta.core.datasource import get_data_source
from meta.core.tenant_sql_guard import tenant_condition

CONTRACT_TABLE = 'rebate_contract'
ELIGIBILITY_TABLE = 'rebate_eligibility'
CONDITION_TABLE = 'rebate_condition'
SNAPSHOT_TABLE = 'rebate_volume_snapshot'
KEY_SCHEMA_TABLE = 'key_schemas'
RATE_RECORD_TABLE = 'rate_records'
SETTLEMENT_TABLE = 'rebate_settlement'
CONTRACT_TYPE_TABLE = 'rebate_contract_type'
INVOICE_TABLE = 'customer_invoices'
INVOICE_LINE_TABLE = 'customer_invoice_lines'
CURRENCY_TABLE = 'currencies'
ITEM_TABLE = 'items'
#: 采购侧事实源：收货（accrual 口径）与供应商发票（settlement 口径）。
DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'
PO_TABLE = 'purchase_orders'
PO_LINE_TABLE = 'purchase_order_lines'
VENDOR_INVOICE_TABLE = 'vendor_invoices'
VENDOR_INVOICE_LINE_TABLE = 'vendor_invoice_lines'
PURCHASE_DOC_TYPES = ('purchase_delivery', 'purchase_return')
PURCHASE_FACT_BASES = ('invoice_date', 'receipt_date')

#: 只有 released 合同参与聚合（RB-06）。
AGGREGATABLE_STATUSES = ('released',)
SUPPORTED_AMOUNT_BASES = ('net_value', 'list_value', 'quantity', 'weight', 'volume')

#: 合同范围下推（TBD-6 / B1）：把资格条件编译进事实查询的 WHERE。
#: 只做"超集"过滤，Python 侧 _pick_rule 保留，用于保证结果等价；置 0 可整体关闭。
FACT_SCOPE_PUSHDOWN_ENV = 'REBATE_FACT_SCOPE_PUSHDOWN'
FACT_SOURCE_CUSTOMER_INVOICE = 'customer_invoice'
FACT_SOURCE_RECEIPT = 'receipt'
FACT_SOURCE_VENDOR_INVOICE = 'vendor_invoice'

_ITEM_JOIN = 'LEFT JOIN {0} sub ON sub.id = l.item_id'.format(ITEM_TABLE)

#: 资格键 → 各事实源的 SQL 表达式。
#: 键缺失 = 该事实源不携带此列，Python 侧 _fact_value 会返回 None，规则必然不命中。
_SCOPE_COLUMNS = {
    FACT_SOURCE_CUSTOMER_INVOICE: {
        'item_id': 'l.item_id',
        'item_group_id': 'sub.item_group_id',
        'category_id': 'sub.item_group_id',
        'customer_id': 'i.customer_account_id',
        'customer_account_id': 'i.customer_account_id',
        'partner_id': 'i.customer_account_id',
        'currency_id': 'i.currency_id',
        'org_id': 'COALESCE(i.sales_org_id, i.org_id)',
        'sales_org_id': 'COALESCE(i.sales_org_id, i.org_id)',
        'purchase_org_id': 'i.org_id',
        'inventory_org_id': 'i.org_id',
    },
    FACT_SOURCE_RECEIPT: {
        'item_id': 'l.item_id',
        'item_group_id': 'sub.item_group_id',
        'category_id': 'sub.item_group_id',
        'supplier_id': 'd.from_party_id',
        'supplier_party_id': 'd.from_party_id',
        'supplier_account_id': 'd.from_party_id',
        'partner_id': 'd.from_party_id',
        'currency_id': 'po.currency_id',
        'org_id': 'd.org_id',
        'sales_org_id': 'd.org_id',
        'purchase_org_id': 'COALESCE(d.purchase_org_id, d.org_id)',
        'inventory_org_id': 'd.org_id',
    },
    FACT_SOURCE_VENDOR_INVOICE: {
        'item_id': 'l.item_id',
        'item_group_id': 'sub.item_group_id',
        'category_id': 'sub.item_group_id',
        'supplier_id': 'COALESCE(i.supplier_party_id, i.supplier_account_id)',
        'supplier_party_id': 'COALESCE(i.supplier_party_id, i.supplier_account_id)',
        'supplier_account_id': 'COALESCE(i.supplier_party_id, i.supplier_account_id)',
        'partner_id': 'COALESCE(i.supplier_party_id, i.supplier_account_id)',
        'currency_id': 'i.currency_id',
        'org_id': 'i.org_id',
        'sales_org_id': 'i.org_id',
        'purchase_org_id': 'COALESCE(i.purchase_org_id, i.org_id)',
        'inventory_org_id': 'i.org_id',
    },
}


def _pushdown_enabled() -> bool:
    raw = os.environ.get(FACT_SCOPE_PUSHDOWN_ENV)
    if raw is None:
        return True
    return raw.strip().lower() not in ('0', 'false', 'off', 'no')


class RebateVolumeError(ValueError):
    """业务量聚合错误；消息统一为 ``CODE: message``。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


def _dec(value: Any, default: str = '0') -> Decimal:
    if value is None or value == '':
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise RebateVolumeError(
            'INVALID_NUMBER', '无法解析数值: {0!r}'.format(value))


def _json(value: Any, default: Any) -> Any:
    if value is None or value == '':
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class RebateVolumeService:
    """返利业务量聚合（销售侧事实源：已过账客户发票行）。"""

    def __init__(self, data_source: Any = None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = get_data_source()
        return self._ds

    # ------------------------------------------------------------------ 查询
    def get_contract(self, contract_id: Any) -> Dict[str, Any]:
        contract = self.ds.find_by_id(CONTRACT_TABLE, contract_id)
        if not contract:
            raise RebateVolumeError(
                'CONTRACT_NOT_FOUND', '合同不存在: {0}'.format(contract_id))
        return contract

    def _assert_aggregatable(self, contract: Dict[str, Any]) -> None:
        status = contract.get('status')
        if status not in AGGREGATABLE_STATUSES:
            raise RebateVolumeError(
                'CONTRACT_NOT_AGGREGATABLE',
                '仅 released 合同可聚合，当前 {0}'.format(status))

    def _eligibility_rows(self, contract_id: Any) -> Tuple[List[Dict[str, Any]],
                                                          List[Dict[str, Any]]]:
        rows = self.ds.find(ELIGIBILITY_TABLE, {'contract_id': contract_id}) or []
        actives = [r for r in rows if (r.get('status') or 'active') == 'active']
        includes = [r for r in actives
                    if (r.get('include_exclude') or 'include') != 'exclude']
        excludes = [r for r in actives if r.get('include_exclude') == 'exclude']
        includes.sort(key=lambda r: (r.get('priority') or 100, r.get('id') or 0))
        return includes, excludes

    def _key_fields(self, key_schema_id: Any) -> List[str]:
        if not key_schema_id:
            return []
        row = self.ds.find_by_id(KEY_SCHEMA_TABLE, key_schema_id)
        if not row:
            return []
        fields = _json(row.get('key_fields'), [])
        return [str(f) for f in fields] if isinstance(fields, list) else []

    def _fact_value(self, key: str, line: Dict[str, Any], header: Dict[str, Any],
                    item: Optional[Dict[str, Any]]) -> Any:
        if key == 'item_id':
            return line.get('item_id')
        if key in ('item_group_id', 'category_id'):
            return (item or {}).get('item_group_id')
        if key in ('customer_id', 'customer_account_id'):
            return header.get('customer_account_id')
        if key in ('supplier_id', 'supplier_party_id', 'supplier_account_id'):
            return (header.get('supplier_party_id')
                    or header.get('supplier_account_id'))
        if key == 'partner_id':
            return (header.get('customer_account_id')
                    or header.get('supplier_party_id')
                    or header.get('supplier_account_id'))
        if key in ('org_id', 'sales_org_id'):
            return header.get('sales_org_id') or header.get('org_id')
        if key in ('purchase_org_id', 'inventory_org_id'):
            return header.get(key) or header.get('org_id')
        if key == 'currency_id':
            return header.get('currency_id')
        mapped = line.get(key)
        return mapped if mapped is not None else header.get(key)

    def _matches(self, rule: Dict[str, Any], line: Dict[str, Any],
                 header: Dict[str, Any], item: Optional[Dict[str, Any]]) -> bool:
        if (rule.get('match_level') or 'all') == 'all':
            return True
        values = _json(rule.get('match_values'), None)
        if values is None:
            return True
        keys = self._key_fields(rule.get('key_schema_id'))
        if not keys:
            keys = ['item_id'] if rule.get('match_level') == 'item' else ['item_group_id']
        if isinstance(values, list):
            values = {keys[0]: values}
        if not isinstance(values, dict):
            return False
        for key in keys:
            expected = values.get(key)
            if expected is None:
                return False
            actual = self._fact_value(key, line, header, item)
            if isinstance(expected, (list, tuple)):
                if actual not in expected:
                    return False
            elif actual != expected:
                return False
        return True

    def _pick_rule(self, includes: List[Dict[str, Any]], excludes: List[Dict[str, Any]],
                   line: Dict[str, Any], header: Dict[str, Any],
                   item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for rule in excludes:
            if self._matches(rule, line, header, item):
                return None
        if not includes:
            return {}
        for rule in includes:
            if self._matches(rule, line, header, item):
                return rule
        return None

    def _rebate_credit_invoice_ids(self) -> set:
        scope, scope_params = tenant_condition(SETTLEMENT_TABLE, self.ds)
        sql = ('SELECT credit_invoice_id FROM {0} WHERE credit_invoice_id IS NOT NULL'
               .format(SETTLEMENT_TABLE))
        if scope:
            sql += ' AND ' + scope
        rows = self.ds.query(sql, tuple(scope_params))
        return {r.get('credit_invoice_id') for r in rows or []}

    def _currency_code(self, currency_id: Any) -> Optional[str]:
        if currency_id is None:
            return None
        row = self.ds.find_by_id(CURRENCY_TABLE, currency_id)
        return (row or {}).get('code')

    def _item(self, item_id: Any, cache: Dict[Any, Optional[Dict[str, Any]]]):
        if item_id not in cache:
            cache[item_id] = self.ds.find_by_id(ITEM_TABLE, item_id) if item_id else None
        return cache[item_id]

    # ------------------------------------------------------------------ 事实源
    def _customer_invoice_rows(self, period_from: Any, period_to: Any,
                               fact_scope: Optional[Dict[str, Any]] = None
                               ) -> List[Dict[str, Any]]:
        scope, scope_params = tenant_condition(
            INVOICE_TABLE, self.ds, column_prefix='i.')
        fact_scope = fact_scope or {}
        sql = (
            'SELECT l.id AS line_id, l.invoice_id AS fact_id, l.item_id, l.qty,'
            ' l.net_amount, l.unit_price, i.invoice_no AS doc_no,'
            ' i.customer_account_id, i.invoice_date AS fact_date, i.direction,'
            ' i.currency_id, i.exchange_rate, i.sales_org_id, i.org_id'
            ' FROM {0} l JOIN {1} i ON i.id = l.invoice_id')
        if fact_scope.get('joins'):
            sql += ' ' + fact_scope['joins']
        sql += (' WHERE i.status = ? AND i.invoice_date >= ?'
                ' AND i.invoice_date <= ?')
        params: List[Any] = ['posted', str(period_from), str(period_to)]
        if fact_scope.get('where'):
            sql += ' AND ' + fact_scope['where']
            params.extend(fact_scope.get('params') or [])
        if scope:
            sql += ' AND ' + scope
        params.extend(scope_params)
        rows = self.ds.query(
            sql.format(INVOICE_LINE_TABLE, INVOICE_TABLE), tuple(params))
        return [dict(r) for r in rows or []]

    def _receipt_rows(self, period_from: Any, period_to: Any,
                      fact_scope: Optional[Dict[str, Any]] = None
                      ) -> List[Dict[str, Any]]:
        """采购收货事实（accrual 口径）：到货数量 × 采购订单单价。"""
        scope, scope_params = tenant_condition(
            DELIVERY_TABLE, self.ds, column_prefix='d.')
        fact_scope = fact_scope or {}
        sql = (
            'SELECT l.id AS line_id, l.delivery_id AS fact_id, l.item_id,'
            ' COALESCE(l.arrived_qty, 0) AS qty,'
            ' COALESCE(l.rejected_qty, 0) AS rejected_qty,'
            ' pol.unit_price, d.delivery_no AS doc_no,'
            ' d.planned_date AS fact_date, d.doc_type,'
            ' d.from_party_id AS supplier_party_id, d.from_party_id'
            ' AS supplier_account_id, d.org_id, d.purchase_org_id,'
            ' po.currency_id, po.exchange_rate'
            ' FROM {0} l JOIN {1} d ON d.id = l.delivery_id'
            ' LEFT JOIN {2} pol ON pol.id = l.order_line_id'
            ' LEFT JOIN {3} po ON po.id = d.order_id')
        if fact_scope.get('joins'):
            sql += ' ' + fact_scope['joins']
        sql += (' WHERE d.status = ?'
                ' AND d.doc_type IN (?, ?)'
                ' AND d.planned_date >= ? AND d.planned_date <= ?')
        params: List[Any] = ['posted', PURCHASE_DOC_TYPES[0],
                             PURCHASE_DOC_TYPES[1],
                             str(period_from), str(period_to)]
        if fact_scope.get('where'):
            sql += ' AND ' + fact_scope['where']
            params.extend(fact_scope.get('params') or [])
        if scope:
            sql += ' AND ' + scope
        params.extend(scope_params)
        rows = self.ds.query(
            sql.format(DELIVERY_LINE_TABLE, DELIVERY_TABLE,
                       PO_LINE_TABLE, PO_TABLE), tuple(params))
        result = []
        for r in rows or []:
            row = dict(r)
            qty = _dec(row.get('qty')) - _dec(row.get('rejected_qty'))
            unit_price = _dec(row.get('unit_price'))
            row['qty'] = str(qty)
            row['net_amount'] = str(qty * unit_price)
            row['unit_price'] = str(unit_price)
            # 采购退货单据冲减业务量；采购收货正常累加。
            row['direction'] = -1 if row.get('doc_type') == 'purchase_return' else 1
            result.append(row)
        return result

    def _vendor_invoice_rows(self, period_from: Any, period_to: Any,
                             fact_scope: Optional[Dict[str, Any]] = None
                             ) -> List[Dict[str, Any]]:
        """供应商发票事实（settlement 口径）；贷项通知单按 direction 冲减。"""
        scope, scope_params = tenant_condition(
            VENDOR_INVOICE_TABLE, self.ds, column_prefix='i.')
        fact_scope = fact_scope or {}
        sql = (
            'SELECT l.id AS line_id, l.invoice_id AS fact_id, l.item_id, l.qty,'
            ' l.net_amount, l.unit_price, i.invoice_no AS doc_no,'
            ' i.supplier_account_id, i.supplier_party_id,'
            ' i.invoice_date AS fact_date, i.direction, i.currency_id,'
            ' i.exchange_rate, i.purchase_org_id, i.org_id'
            ' FROM {0} l JOIN {1} i ON i.id = l.invoice_id')
        if fact_scope.get('joins'):
            sql += ' ' + fact_scope['joins']
        sql += (' WHERE i.status = ? AND i.invoice_date >= ?'
                ' AND i.invoice_date <= ?')
        params: List[Any] = ['posted', str(period_from), str(period_to)]
        if fact_scope.get('where'):
            sql += ' AND ' + fact_scope['where']
            params.extend(fact_scope.get('params') or [])
        if scope:
            sql += ' AND ' + scope
        params.extend(scope_params)
        rows = self.ds.query(
            sql.format(VENDOR_INVOICE_LINE_TABLE, VENDOR_INVOICE_TABLE),
            tuple(params))
        return [dict(r) for r in rows or []]

    def _fact_source(self, contract: Dict[str, Any], date_basis: str) -> str:
        """事实源选择：与 _fact_rows 的分支保持一致。"""
        if (contract.get('direction') or 'customer') != 'supplier':
            return FACT_SOURCE_CUSTOMER_INVOICE
        if date_basis == 'receipt_date':
            return FACT_SOURCE_RECEIPT
        return FACT_SOURCE_VENDOR_INVOICE

    def _scope_rule(self, rule: Dict[str, Any],
                    columns: Dict[str, str]) -> Tuple[Optional[str], List[Any], bool]:
        """把单条资格规则编译为 SQL；返回 (片段, 参数, 是否可安全下推)。

        片段为 ``None`` 表示无法保证等价（如匹配值含 NULL），调用方必须放弃下推。
        ``0=1`` 表示该规则在 SQL 语义下永不命中（与 Python 侧一致）。
        """
        if (rule.get('match_level') or 'all') == 'all':
            return '1=1', [], True
        values = _json(rule.get('match_values'), None)
        if values is None:
            return '1=1', [], True
        keys = self._key_fields(rule.get('key_schema_id'))
        if not keys:
            keys = (['item_id'] if rule.get('match_level') == 'item'
                    else ['item_group_id'])
        if isinstance(values, list):
            values = {keys[0]: values}
        if not isinstance(values, dict):
            return '0=1', [], True
        parts: List[str] = []
        params: List[Any] = []
        for key in keys:
            expected = values.get(key)
            if expected is None:
                return '0=1', [], True
            expr = columns.get(key)
            if expr is None:
                # 该事实源不携带此列：Python 侧 _fact_value 返回 None，规则不命中。
                return '0=1', [], True
            if isinstance(expected, (list, tuple)):
                candidate = list(expected)
                if not candidate or any(v is None for v in candidate):
                    return None, [], False
                parts.append('{0} IN ({1})'.format(
                    expr, ','.join('?' * len(candidate))))
                params.extend(candidate)
            else:
                parts.append('{0} = ?'.format(expr))
                params.append(expected)
        return ' AND '.join(parts), params, True

    def build_fact_scope(self, contract: Dict[str, Any], source: str,
                         includes: Optional[List[Dict[str, Any]]] = None,
                         excludes: Optional[List[Dict[str, Any]]] = None
                         ) -> Dict[str, Any]:
        """将合同资格条件编译为事实查询的 WHERE 片段（宽松超集）。

        返回 ``{where, params, joins, complete}``；``complete=False`` 时调用方
        不应使用该片段（回退到 Python 过滤）。结果正确性由 Python 侧兜底，
        该片段只负责在 SQL 层裁剪行数。
        """
        unsupported = {'where': None, 'params': [], 'joins': '', 'complete': False}
        if not _pushdown_enabled():
            return unsupported
        columns = _SCOPE_COLUMNS.get(source)
        if not columns:
            return unsupported
        if includes is None or excludes is None:
            includes, excludes = self._eligibility_rows(contract['id'])

        include_parts: List[str] = []
        include_params: List[Any] = []
        for rule in includes or []:
            fragment, params, ok = self._scope_rule(rule, columns)
            if not ok:
                return unsupported
            if fragment and fragment != '0=1':
                include_parts.append('({0})'.format(fragment))
                include_params.extend(params)

        exclude_parts: List[str] = []
        exclude_params: List[Any] = []
        for rule in excludes or []:
            fragment, params, ok = self._scope_rule(rule, columns)
            if not ok:
                return unsupported
            if fragment and fragment != '0=1':
                exclude_parts.append('({0})'.format(fragment))
                exclude_params.extend(params)

        where_parts: List[str] = []
        if includes:
            # 有 include 规则但全部不命中 → 无任何事实可通过。
            where_parts.append(
                '({0})'.format(' OR '.join(include_parts))
                if include_parts else '0=1')
        if exclude_parts:
            where_parts.append('NOT ({0})'.format(' OR '.join(exclude_parts)))
        if not where_parts:
            return {'where': None, 'params': [], 'joins': '',
                    'complete': True}

        where = ' AND '.join(where_parts)
        joins = _ITEM_JOIN if 'sub.' in where else ''
        return {'where': where,
                'params': include_params + exclude_params,
                'joins': joins,
                'complete': True}

    def _fact_rows(self, contract: Dict[str, Any], period_from: Any,
                   period_to: Any, date_basis: str,
                   fact_scope: Optional[Dict[str, Any]] = None
                   ) -> List[Dict[str, Any]]:
        if (contract.get('direction') or 'customer') != 'supplier':
            return self._customer_invoice_rows(period_from, period_to, fact_scope)
        if date_basis == 'receipt_date':
            return self._receipt_rows(period_from, period_to, fact_scope)
        return self._vendor_invoice_rows(period_from, period_to, fact_scope)

    # ------------------------------------------------------------------ 聚合
    def aggregate(self, contract_id: Any, period_from: Any, period_to: Any,
                  date_basis: Optional[str] = None,
                  use_accrual_basis: bool = False) -> Dict[str, Any]:
        """聚合 [period_from, period_to] 内的业务量。

        返回 ``{total_value, total_qty, currency, exchange_rate, fact_count,
        details, amount_basis, date_basis}``；金额为合同币种。
        """
        contract = self.get_contract(contract_id)
        self._assert_aggregatable(contract)
        direction = contract.get('direction') or 'customer'
        basis_label = 'accrual_basis' if use_accrual_basis else 'settlement_basis'
        date_basis = date_basis or contract.get(basis_label) or 'invoice_date'
        if direction == 'supplier':
            if date_basis not in PURCHASE_FACT_BASES:
                date_basis = 'invoice_date'
        elif date_basis != 'invoice_date':
            # 销售侧事实仅携带开票日期；其他口径暂回退，不臆造装运/订单日期。
            date_basis = 'invoice_date'

        includes, excludes = self._eligibility_rows(contract_id)
        if not includes and not excludes:
            raise RebateVolumeError(
                'ELIGIBILITY_MISSING', '合同缺少有效资格条件: {0}'.format(contract_id))

        excluded_invoices = self._rebate_credit_invoice_ids()
        contract_currency = contract.get('currency') or 'CNY'
        # 是否允许负数返利（退货冲减）由合同类型下沉；合同本身不重复声明。
        contract_type = self.ds.find_by_id(
            CONTRACT_TYPE_TABLE, contract.get('contract_type_id')) or {}
        allow_negative = bool(contract_type.get('allow_negative_rebate', 1))
        item_cache: Dict[Any, Optional[Dict[str, Any]]] = {}
        currency_cache: Dict[Any, Optional[str]] = {}

        fact_scope = self.build_fact_scope(
            contract, self._fact_source(contract, date_basis),
            includes, excludes)
        rows = self._fact_rows(
            contract, period_from, period_to, date_basis,
            fact_scope if fact_scope.get('complete') else None)

        total_value = Decimal('0')
        total_qty = Decimal('0')
        rates = set()
        details: Dict[int, Dict[str, Any]] = {}
        computed_basis = None
        fact_count = 0

        for row in rows or []:
            header = {
                'fact_id': row.get('fact_id'),
                'invoice_id': row.get('fact_id'),
                'invoice_no': row.get('doc_no'),
                'customer_account_id': row.get('customer_account_id'),
                'supplier_account_id': row.get('supplier_account_id'),
                'supplier_party_id': row.get('supplier_party_id'),
                'invoice_date': row.get('fact_date'),
                'direction': row.get('direction'),
                'currency_id': row.get('currency_id'),
                'exchange_rate': row.get('exchange_rate'),
                'sales_org_id': row.get('sales_org_id'),
                'org_id': row.get('org_id'),
                'purchase_org_id': row.get('purchase_org_id'),
            }
            if direction == 'customer' and header['invoice_id'] in excluded_invoices:
                continue
            item = self._item(row.get('item_id'), item_cache)
            rule = self._pick_rule(includes, excludes, row, header, item)
            if rule is None:
                continue

            sign = Decimal('-1') if _dec(header.get('direction'), '1') < 0 else Decimal('1')
            if sign < 0 and not allow_negative:
                continue

            if header.get('currency_id') not in currency_cache:
                currency_cache[header['currency_id']] = self._currency_code(
                    header.get('currency_id'))
            fact_currency = currency_cache[header['currency_id']] or contract_currency
            if fact_currency == contract_currency:
                fx = Decimal('1')
            else:
                fx = _dec(header.get('exchange_rate'))
                if fx <= 0:
                    raise RebateVolumeError(
                        'MISSING_EXCHANGE_RATE',
                        '发票 {0} 缺少 {1}->{2} 汇率'.format(
                            header.get('invoice_no'), fact_currency, contract_currency))
            rates.add(fx)

            amount_basis = rule.get('amount_basis') or 'net_value'
            if amount_basis not in SUPPORTED_AMOUNT_BASES:
                raise RebateVolumeError(
                    'AMOUNT_BASIS_UNSUPPORTED',
                    '不支持的业务量口径: {0}'.format(amount_basis))
            computed_basis = computed_basis or amount_basis
            factor = _dec(rule.get('uom_factor'), '1')
            qty = _dec(row.get('qty')) * factor
            if amount_basis == 'quantity':
                raw = qty
            elif amount_basis == 'net_value':
                raw = _dec(row.get('net_amount'))
            elif amount_basis == 'list_value':
                raw = _dec(row.get('unit_price')) * qty
            elif amount_basis == 'weight':
                raw = _dec((item or {}).get('net_weight')) * qty
            else:  # volume
                raw = _dec((item or {}).get('volume')) * qty

            value = raw * sign * fx
            total_value += value
            total_qty += qty * sign
            fact_count += 1

            item_id = row.get('item_id')
            bucket = details.setdefault(item_id or 0, {
                'item_id': item_id, 'qty': Decimal('0'),
                'value': Decimal('0'), 'fact_ids': [], 'facts': [],
            })
            bucket['qty'] += qty * sign
            bucket['value'] += value
            bucket['fact_ids'].append(row.get('line_id'))
            bucket['facts'].append({
                'line_id': row.get('line_id'),
                'doc_no': row.get('doc_no'),
                'fact_date': row.get('fact_date'),
                'qty': str(qty * sign),
                'value': str(value),
            })

        exchange_rate = None
        if len(rates) == 1:
            exchange_rate = str(rates.pop())
        elif rates:
            exchange_rate = str(sum(rates) / len(rates))

        return {
            'contract_id': contract_id,
            'contract_version': contract.get('version'),
            'currency': contract_currency,
            'amount_basis': computed_basis or 'net_value',
            'date_basis': date_basis,
            'period_from': str(period_from),
            'period_to': str(period_to),
            'rate_date': str(period_to),
            'exchange_rate': exchange_rate,
            'total_value': total_value,
            'total_qty': total_qty,
            'fact_count': fact_count,
            'details': [
                {
                    'item_id': d['item_id'],
                    'qty': str(d['qty']),
                    'value': str(d['value']),
                    'fact_ids': d['fact_ids'],
                    'facts': d['facts'],
                }
                for d in sorted(details.values(), key=lambda x: x['item_id'] or 0)
            ],
        }

    # ------------------------------------------------------------------ 快照
    def _config_hash(self, contract: Dict[str, Any]) -> str:
        includes, excludes = self._eligibility_rows(contract['id'])
        conditions = self.ds.find(CONDITION_TABLE, {'contract_id': contract['id']}) or []
        payload = {
            'contract_version': contract.get('version'),
            'eligibility': sorted(
                [dict(r) for r in includes + excludes],
                key=lambda r: str(r.get('id'))),
            'conditions': sorted(
                [dict(r) for r in conditions],
                key=lambda r: str(r.get('id'))),
        }
        text = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
        return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]

    def create_snapshot(self, contract_id: Any, period_from: Any, period_to: Any,
                        date_basis: Optional[str] = None,
                        use_accrual_basis: bool = False,
                        actor: Optional[str] = None) -> Dict[str, Any]:
        contract = self.get_contract(contract_id)
        self._assert_aggregatable(contract)
        result = self.aggregate(
            contract_id, period_from, period_to,
            date_basis=date_basis, use_accrual_basis=use_accrual_basis)
        now = datetime.now().isoformat(timespec='seconds')
        date_basis = result['date_basis']
        row = {
            'contract_id': contract_id,
            'contract_version': contract.get('version'),
            'period_from': result['period_from'],
            'period_to': result['period_to'],
            'amount_basis': result['amount_basis'],
            'currency': result['currency'],
            'accrual_basis': contract.get('accrual_basis') or date_basis,
            'settlement_basis': contract.get('settlement_basis') or date_basis,
            'total_volume': str(result['total_value']),
            'total_qty': str(result['total_qty']),
            'fact_count': result['fact_count'],
            'exchange_rate': result['exchange_rate'],
            'rate_date': result.get('rate_date'),
            'detail_json': json.dumps(result['details'], ensure_ascii=False),
            'config_hash': self._config_hash(contract),
            'computed_at': now,
            'created_at': now,
            'created_by': actor,
            'updated_at': now,
            'updated_by': actor,
        }
        snapshot_id = self.ds.insert(SNAPSHOT_TABLE, row)
        saved = self.ds.find_by_id(SNAPSHOT_TABLE, snapshot_id)
        return saved or dict(row, id=snapshot_id)

    def get_snapshot(self, snapshot_id: Any) -> Dict[str, Any]:
        snapshot = self.ds.find_by_id(SNAPSHOT_TABLE, snapshot_id)
        if not snapshot:
            raise RebateVolumeError(
                'SNAPSHOT_NOT_FOUND', '业务量快照不存在: {0}'.format(snapshot_id))
        return snapshot

    def ensure_snapshot(self, snapshot_id: Any) -> Dict[str, Any]:
        """结算前置：无快照不得继续。"""
        if not snapshot_id:
            raise RebateVolumeError('SNAPSHOT_REQUIRED', '结算必须提供业务量快照')
        return self.get_snapshot(snapshot_id)