# -*- coding: utf-8 -*-
"""[2026-12-05] CRM 上下游 / 金额链守卫回归（spec §6 #5/#14/#15、§9.3）。

覆盖:
  - 报价必须关联存在的商机（D2 不建 FK，服务层校验）
  - 同一商机至多一张有效报价
  - 报价含税金额不超商机金额（含币种一致性）
  - 活动客户与商机客户一致
  - 孤儿报价巡检

运行: python d:\\filework\\test.py --file meta/tests/service/test_crm_chain_guards.py
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.services.crm_chain_rules import (
    CODE_ACTIVITY_OWNERSHIP,
    CODE_AMOUNT_CURRENCY_MISMATCH,
    CODE_QUOTE_AMOUNT_EXCEEDED,
    CODE_QUOTE_OPPORTUNITY_NOT_FOUND,
    CODE_QUOTE_VALID_DUPLICATE,
    CrmChainError,
    find_orphan_quotes,
    validate_activity_ownership,
    validate_quote_amount,
    validate_quote_opportunity,
    validate_quote_single_valid,
)
from meta.tests.shared import schema_subset
from meta.tests.shared.crm_p0_support import (
    SqliteDS,
    insert_opportunity,
    new_connection,
)

pytestmark = pytest.mark.unit


def _conn():
    conn = new_connection()
    schema_subset.create_tables(conn, ('sales_quotations',))
    return conn


def _insert_quote(conn, **overrides):
    seq = conn.execute('SELECT COUNT(*) FROM sales_quotations').fetchone()[0] + 1
    data = {
        'quote_no': 'Q-T-%04d' % seq,
        'document_type_id': 1,
        'quote_date': '2026-12-05 00:00:00',
        'valid_to': '2026-12-31 00:00:00',
        'status': 'draft',
        'customer_account_id': 1,
        'org_id': 1,
        'sales_org_id': 1,
        'currency_id': 1,
        'exchange_rate': 1,
        'net_amount': 0,
        'gross_amount': 0,
        'tenant_id': 1,
    }
    data.update(overrides)
    cursor = conn.execute(
        'INSERT INTO sales_quotations ({0}) VALUES ({1})'.format(
            ','.join(data), ','.join(['?'] * len(data))),
        list(data.values()))
    return cursor.lastrowid


# ------------------------------------------------------------ 商机存在性

def test_quote_opportunity_must_exist():
    ds = SqliteDS(_conn())
    with pytest.raises(CrmChainError) as exc:
        validate_quote_opportunity(ds, {'opportunity_id': 9999}, {})
    assert exc.value.code == CODE_QUOTE_OPPORTUNITY_NOT_FOUND
    assert exc.value.field_name == 'opportunity_id'

    # 未挂接商机（非 CRM 报价）直接放行
    validate_quote_opportunity(ds, {'opportunity_id': None}, {})
    validate_quote_opportunity(ds, {}, {})


# ---------------------------------------------------------- 有效报价唯一

def test_quote_single_valid_per_opportunity():
    conn = _conn()
    ds = SqliteDS(conn)
    opportunity_id = insert_opportunity(conn, amount=1000)
    first = _insert_quote(conn, opportunity_id=opportunity_id,
                          status='submitted')

    # 第二张 submitted 冲突
    with pytest.raises(CrmChainError) as exc:
        validate_quote_single_valid(
            ds, None, {'opportunity_id': opportunity_id, 'status': 'submitted'}, {})
    assert exc.value.code == CODE_QUOTE_VALID_DUPLICATE

    # 更新自身（submitted → accepted）不误报
    validate_quote_single_valid(
        ds, first, {'status': 'accepted'},
        {'opportunity_id': opportunity_id, 'status': 'submitted'})

    # 非有效状态不占名额
    validate_quote_single_valid(
        ds, None, {'opportunity_id': opportunity_id, 'status': 'draft'}, {})
    validate_quote_single_valid(
        ds, None, {'opportunity_id': opportunity_id, 'status': 'rejected'}, {})


# ------------------------------------------------------------ 金额守恒

def test_quote_amount_not_exceed_opportunity():
    conn = _conn()
    ds = SqliteDS(conn)
    opportunity_id = insert_opportunity(conn, amount=1000, currency_id=1)

    # 等于上限放行
    validate_quote_amount(
        ds, {'opportunity_id': opportunity_id, 'gross_amount': 1000,
             'currency_id': 1}, {})

    with pytest.raises(CrmChainError) as exc:
        validate_quote_amount(
            ds, {'opportunity_id': opportunity_id, 'gross_amount': 1000.01,
                 'currency_id': 1}, {})
    assert exc.value.code == CODE_QUOTE_AMOUNT_EXCEEDED

    # 币种不一致直接阻断
    with pytest.raises(CrmChainError) as exc:
        validate_quote_amount(
            ds, {'opportunity_id': opportunity_id, 'gross_amount': 10,
                 'currency_id': 2}, {})
    assert exc.value.code == CODE_AMOUNT_CURRENCY_MISMATCH

    # 商机未设金额时不阻断
    blank = insert_opportunity(conn, amount=0)
    validate_quote_amount(
        ds, {'opportunity_id': blank, 'gross_amount': 99999}, {})


# -------------------------------------------------------- 活动归属一致性

def test_activity_ownership_must_match_opportunity():
    conn = _conn()
    ds = SqliteDS(conn)
    opportunity_id = insert_opportunity(conn, account_id=1)

    validate_activity_ownership(
        ds, {'opportunity_id': opportunity_id, 'account_id': 1})

    with pytest.raises(CrmChainError) as exc:
        validate_activity_ownership(
            ds, {'opportunity_id': opportunity_id, 'account_id': 2})
    assert exc.value.code == CODE_ACTIVITY_OWNERSHIP
    assert exc.value.field_name == 'account_id'

    # 缺任一关联时不做归属校验
    validate_activity_ownership(ds, {'opportunity_id': opportunity_id})
    validate_activity_ownership(ds, {'account_id': 2})


# ------------------------------------------------------------ 孤儿巡检

def test_find_orphan_quotes():
    conn = _conn()
    ds = SqliteDS(conn)
    opportunity_id = insert_opportunity(conn)
    _insert_quote(conn, opportunity_id=opportunity_id)
    orphan = _insert_quote(conn, opportunity_id=9999)
    assert find_orphan_quotes(ds) == [orphan]


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield