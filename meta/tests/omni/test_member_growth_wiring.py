# ALLOW_RAW_SQL: 会员积分 POS 接线测试用内存 sqlite 直查账本/审计/任务表验证副作用
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 经 new_compat_conn 翻译到 PG，双后端已验证
# -*- coding: utf-8 -*-
"""MP-T1 / MP-T2：POS 成交入账、作废/退货冲正接线测试。"""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from datetime import datetime, timedelta

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

from meta.migrations import v586__omni_policy_metadata as v586  # noqa: E402
from meta.migrations import v593__omni_member_metadata as v593  # noqa: E402
from meta.migrations import v595__omni_member_attribution as v595  # noqa: E402
from meta.migrations import v597__member_points_valid_days as v597  # noqa: E402
from meta.migrations.v568__retail_transactions import (  # noqa: E402
    INDEX_SQLS, TABLE_SQLS,
)
from meta.services.member_account_service import MemberAccountService  # noqa: E402
from meta.services.member_growth_service import MemberGrowthService  # noqa: E402
from meta.services.retail_return_service import RetailReturnService  # noqa: E402
from meta.services.retail_transaction_service import (  # noqa: E402
    RetailTransactionService,
)
from meta.tests.service.retail.test_retail_transaction_service import (  # noqa: E402
    FIXTURE_DDL, ITEM_A, REGISTER_ID, SHIFT_ID, STORE_ID, UOM_ID, _payload,
    _today,
)
from meta.tests.shared.db_schema import create_audit_logs  # noqa: E402
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import new_compat_conn  # noqa: E402

MEMBER_EXT_DDL = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(200) NOT NULL,
    party_type VARCHAR(30) NOT NULL DEFAULT 'person',
    source VARCHAR(50),
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS person_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    mobile VARCHAR(50),
    email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    created_at VARCHAR(30),
    created_by VARCHAR(50),
    updated_by VARCHAR(50)
);
CREATE TABLE IF NOT EXISTS control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, domain TEXT, value_type TEXT,
    default_value TEXT, description TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    control_parameter_id INTEGER, org_id INTEGER,
    specificity_rank INTEGER DEFAULT 100, value TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS retail_returns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_transaction_id INTEGER,
    refund_total REAL DEFAULT 0,
    status TEXT DEFAULT 'posted',
    reversal_of_return_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
"""


@pytest.fixture
def env():
    conn = new_compat_conn('member_growth_wiring.db')
    conn.execute(
        'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, name TEXT, '
        'org_id INTEGER, warehouse_role TEXT, status TEXT, tenant_id INTEGER)')
    for ddl in FIXTURE_DDL:
        conn.execute(ddl)
    conn.executescript(MEMBER_EXT_DDL)
    create_audit_logs(conn)
    for sql in TABLE_SQLS:
        conn.execute(sql)
    # v598 增量列（离线补传标记 / 派生折扣是否计入应付合计）
    conn.execute('ALTER TABLE retail_transactions ADD COLUMN '
                 'is_offline INTEGER NOT NULL DEFAULT 0')
    conn.execute('ALTER TABLE retail_transaction_discounts ADD COLUMN '
                 'affects_total INTEGER NOT NULL DEFAULT 1')
    for sql in INDEX_SQLS:
        conn.execute(sql)
    with redirect_stdout(io.StringIO()):
        v586.migrate_conn(conn)
        v593.migrate_conn(conn)
        v595.migrate_conn(conn)
        v597.migrate_conn(conn)
    ds = MemDataSource(conn)
    ds.insert('locations', {'id': STORE_ID, 'code': 'S010', 'name': '门店10',
                            'org_id': 1, 'warehouse_role': 'store',
                            'status': 'active', 'tenant_id': 1})
    ds.insert('store_profiles', {'id': 100, 'location_id': STORE_ID,
                                 'status': 'active', 'day_cutoff_time': '00:00',
                                 'tenant_id': 1})
    ds.insert('store_cash_registers', {'id': REGISTER_ID, 'store_id': STORE_ID,
                                       'device_id': 'POS-03', 'status': 'active',
                                       'tenant_id': 1})
    ds.insert('store_shifts', {'id': SHIFT_ID, 'store_id': STORE_ID,
                               'register_id': REGISTER_ID, 'status': 'open',
                               'business_date': _today(), 'tenant_id': 1})
    ds.insert('items', {'id': ITEM_A, 'code': 'I-A', 'name': '商品A',
                        'base_uom': UOM_ID, 'is_weighted': 0, 'tenant_id': 1})
    ds.insert('item_listings', {'item_id': ITEM_A, 'location_id': STORE_ID,
                                'status': 'listed', 'tenant_id': 1})
    ds.insert('promotion_rules', {'id': 77, 'promotion_id': 9,
                                  'version': 3, 'tenant_id': 1})
    yield conn, ds
    conn.close()


def _rows(conn, sql, params=()):
    cursor = conn.execute(sql, params)
    keys = [item[0] for item in cursor.description]
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def _member(ds, phone='13800138701'):
    return MemberAccountService(ds).register(
        {'phone': phone, 'name': 'POS会员'}, actor='tester')


def _hundred_payload(member_ref=None, local_seq=2001, receipt_no=None):
    receipt_no = receipt_no or ('S010-POS03-%08d' % local_seq)
    payload = _payload(
        local_seq=local_seq, receipt_no=receipt_no,
        lines=[{'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
                'quantity': '10', 'unit_price': '10.00',
                'price_source': 'rate_table'}],
        payments=[{'line_no': 1, 'tender_type': 'cash', 'amount': '100.00'}],
    )
    if member_ref:
        payload['member_ref'] = member_ref
    return payload


# ------------------------------------------------------------ MP-T1 成交入账
def test_pos_submit_earns_points_and_growth(env):
    conn, ds = env
    member = _member(ds)
    receipt = RetailTransactionService(ds).submit(
        _hundred_payload(member_ref=member['member_no']), actor='1001')
    txn_id = receipt['transaction_id']

    entries = _rows(
        conn, 'SELECT * FROM member_growth_ledgers WHERE member_id = ?',
        (member['id'],))
    assert len(entries) == 1
    entry = entries[0]
    assert entry['change_type'] == 'earn'
    assert entry['biz_key'] == 'retail_transaction:%s:earn' % txn_id
    assert entry['status'] == 'posted'
    assert entry['points_delta'] == pytest.approx(100.0)
    assert entry['growth_delta'] == pytest.approx(100.0)
    assert entry['source_doc_type'] == 'retail_transaction'
    assert entry['source_doc_id'] == txn_id
    assert entry['expires_at'] in (None, '')
    basis = json.loads(entry['calc_basis'])
    assert basis['event'] == 'order_completed'
    assert basis['paid_amount'] == pytest.approx(100.0)

    account = _rows(
        conn, 'SELECT points_balance, growth_total FROM member_accounts '
        'WHERE id = ?', (member['id'],))[0]
    assert account['points_balance'] == pytest.approx(100.0)
    assert account['growth_total'] == pytest.approx(100.0)


def test_pos_replay_does_not_double_earn(env):
    conn, ds = env
    member = _member(ds, '13800138702')
    payload = _hundred_payload(member_ref=member['member_no'], local_seq=2002)
    service = RetailTransactionService(ds)
    first = service.submit(payload, actor='1001')
    second = service.submit(payload, actor='1001')
    assert second['duplicate'] is True
    assert second['transaction_id'] == first['transaction_id']
    count = _rows(
        conn, "SELECT COUNT(*) AS n FROM member_growth_ledgers "
        "WHERE change_type = 'earn'")[0]['n']
    assert count == 1


def test_pos_without_member_ref_skips_earn_with_audit(env):
    conn, ds = env
    receipt = RetailTransactionService(ds).submit(_payload(), actor='1001')
    assert receipt['status'] == 'posted'
    txn_id = receipt['transaction_id']

    assert _rows(
        conn, "SELECT * FROM member_growth_ledgers WHERE change_type = 'earn'"
    ) == []
    audits = _rows(
        conn, "SELECT * FROM audit_logs "
        "WHERE action = 'omni.member.points_earn_skipped'")
    assert len(audits) == 1
    assert audits[0]['object_type'] == 'retail_transaction'
    assert audits[0]['object_id'] == txn_id
    extra = json.loads(audits[0]['extra_data'])
    assert extra['reason'] == 'member_ref_missing'
    assert extra['transaction_id'] == txn_id


def test_pos_frozen_member_skips_earn(env):
    conn, ds = env
    member = _member(ds, '13800138703')
    MemberAccountService(ds).change_status(
        member['id'], 'frozen', reason='风控', actor='tester')
    receipt = RetailTransactionService(ds).submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2003),
        actor='1001')
    assert receipt['status'] == 'posted'
    assert receipt['member_usable'] is False

    assert _rows(
        conn, 'SELECT * FROM member_growth_ledgers WHERE member_id = ?',
        (member['id'],)) == []
    audits = _rows(
        conn, "SELECT * FROM audit_logs "
        "WHERE action = 'omni.member.points_earn_skipped'")
    assert len(audits) == 1
    extra = json.loads(audits[0]['extra_data'])
    assert extra['reason'] == 'member_not_active'
    assert extra['member_id'] == member['id']


def test_earn_payload_contract(env, monkeypatch):
    conn, ds = env
    member = _member(ds, '13800138704')
    captured = []
    original_earn = MemberGrowthService.earn_for_order

    def spy(self, payload, actor=None):
        captured.append(dict(payload))
        return original_earn(self, payload, actor=actor)

    monkeypatch.setattr(MemberGrowthService, 'earn_for_order', spy)
    RetailTransactionService(ds).submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2004),
        actor='1001')
    assert len(captured) == 1
    payload = captured[0]
    assert payload['channel'] == 'pos'
    assert payload['event'] == 'order_completed'
    assert payload['paid_amount'] == pytest.approx(100.0)
    assert payload['shipping_amount'] == 0
    assert payload['source_doc_type'] == 'retail_transaction'
    assert 'member_tier_rank' not in payload
    assert 'order_source' not in payload


def test_pos_earn_uses_points_valid_days_parameter(env):
    conn, ds = env
    member = _member(ds, '13800138705')
    service = RetailTransactionService(ds)
    first = service.submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2005),
        actor='1001')
    first_rows = _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE source_doc_id = ? AND change_type = 'earn'",
        (first['transaction_id'],))
    assert len(first_rows) == 1
    assert first_rows[0]['expires_at'] in (None, '')

    conn.execute(
        "UPDATE control_parameter_defs SET default_value = '30' "
        "WHERE code = 'member.points_valid_days'")
    second = service.submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2006),
        actor='1001')
    second_rows = _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE source_doc_id = ? AND change_type = 'earn'",
        (second['transaction_id'],))
    assert len(second_rows) == 1
    occurred_at = second['transaction']['occurred_at']
    expected = (
        datetime.strptime(str(occurred_at)[:19], '%Y-%m-%d %H:%M:%S')
        + timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    assert second_rows[0]['expires_at'] == expected


def test_earn_failure_isolated_and_retry_idempotent(env, monkeypatch):
    conn, ds = env
    member = _member(ds, '13800138706')
    original_earn = MemberGrowthService.earn_for_order
    state = {'fail': True}

    def fake_earn(self, payload, actor=None):
        if state['fail']:
            raise RuntimeError('积分服务暂时不可用')
        return original_earn(self, payload, actor=actor)

    monkeypatch.setattr(MemberGrowthService, 'earn_for_order', fake_earn)
    service = RetailTransactionService(ds)
    receipt = service.submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2007),
        actor='1001')
    txn_id = receipt['transaction_id']
    assert receipt['status'] == 'posted'
    assert _rows(
        conn, 'SELECT * FROM member_growth_ledgers WHERE member_id = ?',
        (member['id'],)) == []

    audits = _rows(
        conn, "SELECT * FROM audit_logs "
        "WHERE action = 'omni.member.points_earn_failed'")
    assert len(audits) == 1
    extra = json.loads(audits[0]['extra_data'])
    assert extra['member_id'] == member['id']
    assert 'RuntimeError' in extra['error']
    tasks = _rows(
        conn, 'SELECT * FROM tasks WHERE id = ?',
        ('member_points_earn_failed:retail_transaction:%s' % txn_id,))
    assert len(tasks) == 1

    state['fail'] = False
    txn = service.require_transaction(txn_id)
    ctx = {'usable': True, 'member_id': member['id'], 'reason': None,
           'member_ref': member['member_no']}
    service._post_member_points(txn, ctx, actor='1001')
    service._post_member_points(txn, ctx, actor='1001')
    earns = _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE member_id = ? AND change_type = 'earn'", (member['id'],))
    assert len(earns) == 1
    assert earns[0]['points_delta'] == pytest.approx(100.0)


# ------------------------------------------------------------ MP-T2 作废/退货冲正
def test_pos_void_reverses_points(env):
    conn, ds = env
    member = _member(ds, '13800138707')
    service = RetailTransactionService(ds)
    receipt = service.submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2008),
        actor='1001')
    txn_id = receipt['transaction_id']
    result = service.void(txn_id, {'reason': '误操作'}, actor='1001')
    reversal_id = result['reversal']['id']

    entries = _rows(
        conn, 'SELECT * FROM member_growth_ledgers WHERE member_id = ? '
        'ORDER BY id', (member['id'],))
    assert [item['change_type'] for item in entries] == ['earn', 'reverse']
    reverse = entries[1]
    assert reverse['biz_key'] == 'retail_return:%s:reverse' % reversal_id
    assert reverse['points_delta'] == pytest.approx(-100.0)
    assert reverse['growth_delta'] == pytest.approx(-100.0)
    assert reverse['source_doc_type'] == 'retail_return'
    assert reverse['source_doc_id'] == reversal_id
    assert str(reverse['remark']).startswith('void_reverse: ')
    basis = json.loads(reverse['calc_basis'])
    assert basis['void_reverse'] is True
    assert basis['original_source_doc_type'] == 'retail_transaction'
    assert basis['original_source_doc_id'] == txn_id

    reversal_earns = _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE source_doc_type = 'retail_transaction' AND source_doc_id = ?",
        (reversal_id,))
    assert reversal_earns == []
    account = _rows(
        conn, 'SELECT points_balance, growth_total FROM member_accounts '
        'WHERE id = ?', (member['id'],))[0]
    assert account['points_balance'] == pytest.approx(0.0)
    assert account['growth_total'] == pytest.approx(0.0)


def test_pos_void_without_earn_skips_reverse(env):
    conn, ds = env
    service = RetailTransactionService(ds)
    receipt = service.submit(
        _payload(local_seq=2009, receipt_no='S010-POS03-00002009'),
        actor='1001')
    txn_id = receipt['transaction_id']
    result = service.void(txn_id, {'reason': '无会员单'}, actor='1001')
    assert result['original']['status'] == 'voided'

    assert _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE change_type = 'reverse'") == []
    skipped = _rows(
        conn, "SELECT * FROM audit_logs "
        "WHERE action = 'omni.member.points_reverse_skipped'")
    assert len(skipped) == 1
    extra = json.loads(skipped[0]['extra_data'])
    assert extra['reason'] == 'no_original_earn'
    assert extra['return_type'] == 'retail_return'
    assert extra['original_source_doc_type'] == 'retail_transaction'
    assert extra['original_source_doc_id'] == txn_id


def test_reverse_for_return_partial_cumulative(env):
    conn, ds = env
    member = _member(ds, '13800138708')
    receipt = RetailTransactionService(ds).submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2010),
        actor='1001')
    txn_id = receipt['transaction_id']
    growth = MemberGrowthService(ds)
    base = {
        'original_source_doc_type': 'retail_transaction',
        'original_source_doc_id': txn_id,
        'return_type': 'retail_return',
        'reason': '部分退货',
    }
    first = growth.reverse_for_return(
        dict(base, return_id=9001, refund_amount=30,
             original_paid_amount=100), actor='tester')
    assert first['posted'] is True
    assert first['entry']['points_delta'] == pytest.approx(-30.0)
    assert first['entry']['source_doc_type'] == 'retail_return'
    assert first['entry']['source_doc_id'] == 9001
    assert str(first['entry']['remark']).startswith('return reverse: ')

    second = growth.reverse_for_return(
        dict(base, return_id=9002, refund_amount=50,
             original_paid_amount=100), actor='tester')
    assert second['posted'] is True
    assert second['entry']['points_delta'] == pytest.approx(-20.0)
    basis = second['entry']['calc_basis']
    assert basis['target_cum_points'] == pytest.approx(50.0)
    assert basis['refund_amount'] == pytest.approx(50.0)
    assert basis['original_paid_amount'] == pytest.approx(100.0)

    third = growth.reverse_for_return(
        dict(base, return_id=9003, refund_amount=50,
             original_paid_amount=100), actor='tester')
    assert third['posted'] is False
    assert third['skipped'] is True
    assert third['reason'] == 'nothing_to_reverse'

    reverses = _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE change_type = 'reverse' ORDER BY id")
    assert len(reverses) == 2
    assert all(abs(item['points_delta']) > 0 for item in reverses)


def test_return_hook_accumulates_refund_total(env):
    conn, ds = env
    member = _member(ds, '13800138709')
    receipt = RetailTransactionService(ds).submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2011),
        actor='1001')
    txn_id = receipt['transaction_id']
    hook = RetailReturnService(ds)

    conn.execute(
        'INSERT INTO retail_returns (id, original_transaction_id, refund_total, '
        "status, reversal_of_return_id) VALUES (501, ?, 30, 'posted', NULL)",
        (txn_id,))
    hook._reverse_member_points(
        {'id': 501, 'original_transaction_id': txn_id, 'refund_total': 30},
        actor='tester')
    conn.execute(
        'INSERT INTO retail_returns (id, original_transaction_id, refund_total, '
        "status, reversal_of_return_id) VALUES (502, ?, 20, 'posted', NULL)",
        (txn_id,))
    hook._reverse_member_points(
        {'id': 502, 'original_transaction_id': txn_id, 'refund_total': 20},
        actor='tester')

    reverses = _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE change_type = 'reverse' ORDER BY id")
    assert [item['points_delta'] for item in reverses] == pytest.approx(
        [-30.0, -20.0])
    assert [item['source_doc_id'] for item in reverses] == [501, 502]


def test_return_hook_skips_reversal_of_return(env):
    conn, ds = env
    member = _member(ds, '13800138710')
    receipt = RetailTransactionService(ds).submit(
        _hundred_payload(member_ref=member['member_no'], local_seq=2012),
        actor='1001')
    txn_id = receipt['transaction_id']
    RetailReturnService(ds)._reverse_member_points(
        {'id': 503, 'original_transaction_id': txn_id,
         'refund_total': 10, 'reversal_of_return_id': 501}, actor='tester')
    assert _rows(
        conn, "SELECT * FROM member_growth_ledgers "
        "WHERE change_type = 'reverse'") == []
