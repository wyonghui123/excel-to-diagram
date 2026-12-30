# -*- coding: utf-8 -*-
"""供应商退出前置 P1 测试（FR-P1-05）。

覆盖：
  ① 在途承诺（采购订单 / 采购合同）阻断退出；
  ② 未结清发票阻断退出；
  ③ 草稿 / 已取消发票不计入；
  ④ force=True 可强制退出并保留原因；
  ⑤ 无未结清单据时正常退出。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

from meta.services.supplier_lifecycle_service import (  # noqa: E402
    ERROR_HAS_UNSETTLED,
    SupplierLifecycleError,
    SupplierLifecycleService,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, [
        'purchase_orders',
        'purchase_contracts',
        'vendor_accounts',
        'vendor_invoices',
        'vendor_categories',
    ], backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _party(conn, name):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        ('SUP-E-%s' % name, name))
    return cursor.lastrowid


def _relation(conn, party2_id, stage='qualified', status='active'):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) '
        "VALUES (1, ?, 'vendor', 'external', ?, ?)",
        (party2_id, status, stage))
    return cursor.lastrowid


def _account(conn, relation_id):
    cursor = conn.execute(
        'INSERT INTO vendor_accounts (relation_id, name) VALUES (?, ?)',
        (relation_id, '账户-%s' % relation_id))
    return cursor.lastrowid


def _open_po(conn, party_id, status='confirmed'):
    conn.execute(
        'INSERT INTO purchase_orders (order_no, order_date, status, '
        'supplier_party_id, org_id, purchase_org_id, currency_id) '
        "VALUES (?, '2026-12-05', ?, ?, 1, 1, 1)",
        ('PO-%s' % status, status, party_id))


def _contract(conn, party_id, status='active'):
    conn.execute(
        'INSERT INTO purchase_contracts (contract_no, supplier_party_id, '
        'purchase_org_id, org_id, document_type_id, contract_date, '
        'effective_from, effective_to, currency_id, status) '
        "VALUES (?, ?, 1, 1, 1, '2026-12-05', '2026-12-05', '2027-12-05', 1, ?)",
        ('PC-%s' % status, party_id, status))


def _invoice(conn, party_id, account_id, status='submitted'):
    conn.execute(
        'INSERT INTO vendor_invoices (invoice_no, document_type_id, '
        ' invoice_date, status, supplier_account_id, supplier_party_id, '
        ' currency_id, org_id, net_amount, tax_amount, gross_amount) '
        "VALUES (?, 1, '2026-12-01', ?, ?, ?, 1, 1, 100, 0, 100)",
        ('VI-%s' % status, status, account_id, party_id))


def _stage_of(ds, relation_id):
    return ds.query(
        'SELECT lifecycle_stage, lifecycle_reason '
        'FROM party_relations WHERE id = ?', [relation_id])[0]


# ── ① 在途承诺 ──

def test_exit_blocked_by_open_po(env):
    conn, ds = env
    party = _party(conn, '甲')
    relation = _relation(conn, party)
    _open_po(conn, party)

    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).exit(relation, actor='tester',
                                          reason='终止合作')
    assert error.value.code == ERROR_HAS_UNSETTLED
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'qualified'


def test_exit_blocked_by_active_contract(env):
    conn, ds = env
    party = _party(conn, '乙')
    relation = _relation(conn, party)
    _contract(conn, party)

    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).exit(relation, actor='tester',
                                          reason='终止合作')
    assert error.value.code == ERROR_HAS_UNSETTLED


def test_exit_allowed_when_commitments_closed(env):
    conn, ds = env
    party = _party(conn, '丙')
    relation = _relation(conn, party)
    _open_po(conn, party, status='closed')
    _contract(conn, party, status='terminated')

    result = SupplierLifecycleService(ds).exit(
        relation, actor='tester', reason='终止合作')
    assert result['to_stage'] == 'exited'


# ── ② 未结清发票 ──

def test_exit_blocked_by_unpaid_invoice(env):
    conn, ds = env
    party = _party(conn, '丁')
    relation = _relation(conn, party)
    account = _account(conn, relation)
    _invoice(conn, party, account, status='submitted')

    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).exit(relation, actor='tester',
                                          reason='终止合作')
    assert error.value.code == ERROR_HAS_UNSETTLED


def test_exit_ignores_draft_and_cancelled_invoices(env):
    conn, ds = env
    party = _party(conn, '戊')
    relation = _relation(conn, party)
    account = _account(conn, relation)
    _invoice(conn, party, account, status='draft')
    _invoice(conn, party, account, status='cancelled')

    result = SupplierLifecycleService(ds).exit(
        relation, actor='tester', reason='终止合作')
    assert result['to_stage'] == 'exited'


# ── ③ force 强制退出 ──

def test_exit_force_bypasses_unsettled(env):
    conn, ds = env
    party = _party(conn, '己')
    relation = _relation(conn, party)
    account = _account(conn, relation)
    _open_po(conn, party)
    _invoice(conn, party, account, status='submitted')

    result = SupplierLifecycleService(ds).exit(
        relation, actor='tester', reason='战略终止', force=True)
    assert result['to_stage'] == 'exited'
    assert result['forced'] is True
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'exited'
    assert row['lifecycle_reason'] == '战略终止'


# ── ④ 无未结清正常退出 ──

def test_exit_without_documents(env):
    conn, ds = env
    party = _party(conn, '庚')
    relation = _relation(conn, party)

    result = SupplierLifecycleService(ds).exit(
        relation, actor='tester', reason='合作到期')
    assert result['to_stage'] == 'exited'
    assert result['status'] == 'inactive'