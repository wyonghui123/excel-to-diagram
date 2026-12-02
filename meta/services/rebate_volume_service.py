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
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from meta.core.datasource import get_data_source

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

#: 只有 released 合同参与聚合（RB-06）。
AGGREGATABLE_STATUSES = ('released',)
SUPPORTED_AMOUNT_BASES = ('net_value', 'list_value', 'quantity', 'weight', 'volume')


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
        if key in ('customer_id', 'customer_account_id', 'partner_id'):
            return header.get('customer_account_id')
        if key in ('org_id', 'sales_org_id'):
            return header.get('sales_org_id') or header.get('org_id')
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
        rows = self.ds.query(
            'SELECT credit_invoice_id FROM {0} WHERE credit_invoice_id IS NOT NULL'
            .format(SETTLEMENT_TABLE))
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
        basis_label = 'accrual_basis' if use_accrual_basis else 'settlement_basis'
        date_basis = date_basis or contract.get(basis_label) or 'invoice_date'
        if date_basis != 'invoice_date':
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

        rows = self.ds.query(
            'SELECT l.id AS line_id, l.invoice_id, l.item_id, l.qty, l.net_amount,'
            ' l.unit_price, i.invoice_no, i.customer_account_id, i.invoice_date,'
            ' i.direction, i.currency_id, i.exchange_rate, i.sales_org_id, i.org_id'
            ' FROM {0} l JOIN {1} i ON i.id = l.invoice_id'
            ' WHERE i.status = ? AND i.invoice_date >= ? AND i.invoice_date <= ?'
            .format(INVOICE_LINE_TABLE, INVOICE_TABLE),
            ('posted', str(period_from), str(period_to)))

        total_value = Decimal('0')
        total_qty = Decimal('0')
        rates = set()
        details: Dict[int, Dict[str, Any]] = {}
        computed_basis = None
        fact_count = 0

        for row in rows or []:
            header = {
                'invoice_id': row.get('invoice_id'),
                'invoice_no': row.get('invoice_no'),
                'customer_account_id': row.get('customer_account_id'),
                'invoice_date': row.get('invoice_date'),
                'direction': row.get('direction'),
                'currency_id': row.get('currency_id'),
                'exchange_rate': row.get('exchange_rate'),
                'sales_org_id': row.get('sales_org_id'),
                'org_id': row.get('org_id'),
            }
            if header['invoice_id'] in excluded_invoices:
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
                'value': Decimal('0'), 'fact_ids': [],
            })
            bucket['qty'] += qty * sign
            bucket['value'] += value
            bucket['fact_ids'].append(row.get('line_id'))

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