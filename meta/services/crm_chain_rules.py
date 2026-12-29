# -*- coding: utf-8 -*-
"""[2026-12-05] CRM 上下游与金额链守卫（spec-crm-platform §6 #5/#14/#15、§9.3）。

已落地的链路（挂接字段已核实）:
  商机 → 报价: sales_quotations.opportunity_id

暂不覆盖:
  合同 → 报价、发票 → 订单 目前没有直连字段，待字段确认后再扩展，
  不在此伪造校验（宁缺毋滥）。

设计:
  - 只在 CRM 挂接字段非空时触发，非 CRM 单据零影响；
  - 金额比较统一使用含税 gross_amount，币种不一致直接阻断（不猜测折算）；
  - 错误码保留在 CrmChainError.code，由 ServiceGuardInterceptor 透传到
    ValidationFailedError.details.rule。
"""
from typing import Any, Dict, Mapping, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope

QUOTE_TABLE = 'sales_quotations'
OPPORTUNITY_TABLE = 'crm_opportunities'

#: 有效报价状态：同一商机同一时刻至多一张
VALID_QUOTE_STATUS = ('submitted', 'accepted')

CODE_QUOTE_OPPORTUNITY_NOT_FOUND = 'CRM_QUOTE_OPPORTUNITY_NOT_FOUND'
CODE_QUOTE_VALID_DUPLICATE = 'CRM_QUOTE_VALID_DUPLICATE'
CODE_QUOTE_AMOUNT_EXCEEDED = 'CRM_AMOUNT_CHAIN_EXCEEDED'
CODE_AMOUNT_CURRENCY_MISMATCH = 'CRM_AMOUNT_CURRENCY_MISMATCH'
CODE_ACTIVITY_OWNERSHIP = 'CRM_ACTIVITY_OWNERSHIP_MISMATCH'


class CrmChainError(ValueError):
    """上下游 / 金额链领域错误。"""

    def __init__(self, code: str, message: str, *,
                 field_name: Optional[str] = None,
                 rule: Optional[str] = None):
        self.code = code
        self.field_name = field_name
        self.rule = rule or code
        super().__init__('{0}: {1}'.format(code, message))


def _pick(params: Mapping, old: Mapping, name: str) -> Any:
    """params 显式出现时以其为准（含显式置空），否则回退旧值。"""
    if name in params:
        return params.get(name)
    return old.get(name)


def _fetch(ds, table: str, record_id: Any,
           columns: str = '*') -> Optional[Dict[str, Any]]:
    sql = 'SELECT {cols} FROM {table} WHERE id = ? LIMIT 1'.format(  # noqa: S608
        cols=columns, table=table)
    sql, args = apply_tenant_scope(sql, [record_id], table, data_source=ds)
    rows = ds.query(sql, args)
    return dict(rows[0]) if rows else None


def validate_quote_opportunity(ds, params: Mapping, old: Mapping) -> None:
    """报价关联的商机必须存在（D2 决策：不建 FK，用服务层校验）。"""
    opportunity_id = _pick(params, old, 'opportunity_id')
    if opportunity_id in (None, ''):
        return
    if _fetch(ds, OPPORTUNITY_TABLE, opportunity_id, 'id') is None:
        raise CrmChainError(
            CODE_QUOTE_OPPORTUNITY_NOT_FOUND,
            '报价关联的商机 {0} 不存在'.format(opportunity_id),
            field_name='opportunity_id')


def validate_quote_single_valid(ds, quote_id: Any,
                                params: Mapping, old: Mapping) -> None:
    """同一商机同一时刻至多一张有效报价（submitted / accepted）。"""
    opportunity_id = _pick(params, old, 'opportunity_id')
    status = _pick(params, old, 'status') or 'draft'
    if opportunity_id in (None, '') or status not in VALID_QUOTE_STATUS:
        return
    sql = ('SELECT id FROM ' + QUOTE_TABLE +
           ' WHERE opportunity_id = ? AND status IN (?, ?) AND id <> ? LIMIT 1')
    sql, args = apply_tenant_scope(
        sql,
        [opportunity_id, VALID_QUOTE_STATUS[0], VALID_QUOTE_STATUS[1],
         quote_id if quote_id not in (None, '') else -1],
        QUOTE_TABLE, data_source=ds)
    rows = ds.query(sql, args)
    if rows:
        raise CrmChainError(
            CODE_QUOTE_VALID_DUPLICATE,
            '该商机已存在有效报价（id={0}），同一商机只能有一张有效报价'.format(
                rows[0].get('id')),
            field_name='status')


def validate_quote_amount(ds, params: Mapping, old: Mapping) -> None:
    """金额守恒第一层：报价含税金额 ≤ 商机金额。"""
    if 'gross_amount' not in params:
        return
    opportunity_id = _pick(params, old, 'opportunity_id')
    if opportunity_id in (None, ''):
        return
    opportunity = _fetch(ds, OPPORTUNITY_TABLE, opportunity_id,
                         'id, amount, currency_id')
    if opportunity is None:
        return  # 存在性由 validate_quote_opportunity 负责
    limit = float(opportunity.get('amount') or 0)
    if limit <= 0:
        return  # 商机未设金额，不阻断
    actual = float(params.get('gross_amount') or 0)

    quote_currency = _pick(params, old, 'currency_id')
    opp_currency = opportunity.get('currency_id')
    if (quote_currency not in (None, '') and opp_currency not in (None, '')
            and str(quote_currency) != str(opp_currency)):
        raise CrmChainError(
            CODE_AMOUNT_CURRENCY_MISMATCH,
            '报价币种({0})与商机币种({1})不一致，请先统一币种'.format(
                quote_currency, opp_currency),
            field_name='currency_id')
    if actual > limit:
        raise CrmChainError(
            CODE_QUOTE_AMOUNT_EXCEEDED,
            '报价含税金额 {0:.2f} 超过商机金额 {1:.2f}'.format(actual, limit),
            field_name='gross_amount')


def validate_activity_ownership(ds, payload: Mapping) -> None:
    """活动归属一致性：活动客户必须与所关联商机的客户一致。"""
    opportunity_id = payload.get('opportunity_id')
    account_id = payload.get('account_id')
    if opportunity_id in (None, '') or account_id in (None, ''):
        return
    opportunity = _fetch(ds, OPPORTUNITY_TABLE, opportunity_id,
                         'id, account_id')
    if opportunity is None:
        return  # 存在性由 validate_refs 负责
    opp_account = opportunity.get('account_id')
    if opp_account in (None, ''):
        return
    if str(opp_account) != str(account_id):
        raise CrmChainError(
            CODE_ACTIVITY_OWNERSHIP,
            '活动客户({0})与商机所属客户({1})不一致'.format(
                account_id, opp_account),
            field_name='account_id')


def find_orphan_quotes(ds):
    """孤儿巡检：返回引用不存在商机的报价 id（运维 / 测试用）。"""
    sql = ('SELECT q.id FROM ' + QUOTE_TABLE + ' q '
           'LEFT JOIN ' + OPPORTUNITY_TABLE + ' o '
           'ON o.id = q.opportunity_id AND o.tenant_id = q.tenant_id '
           'WHERE q.opportunity_id IS NOT NULL AND o.id IS NULL')
    return [row.get('id') for row in ds.query(sql, [])]