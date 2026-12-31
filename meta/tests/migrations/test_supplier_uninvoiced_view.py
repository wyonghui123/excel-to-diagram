# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 视图元数据查询走 sqlite_master 并依赖兼容层翻译到 PG
"""v405 待开票台账视图：四分支口径 + 兼容列 + 负余量投影 + 迁移幂等/回滚。

覆盖:
  · B1 订单计划行 / B2 收货行 / B4 寄售结算行 的 base_qty 与暂估兼容列
  · concession 拒收处置不减基数（仅 return_to_supplier / scrap 减）
  · consumed 用关联子查询：多 source_item 边不放大台账行数
  · v_vendor_invoice_negative_open 改读台账视图（旧公式退役）
  · migrate 幂等 / verify / rollback 恢复旧负余量定义
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.doc_flow_schema import POOL_AP_MATCH, POOL_BILLING
from meta.migrations import v405__supplier_uninvoiced_view as v405
from meta.tests.factories._vendor_invoice_helpers import (
    ORG_ID,
    PO_ID,
    RECEIPT_ID,
    RECEIPT_LINE_ID,
    SCHEDULE_ID,
    SUPPLIER_ACCOUNT_ID,
    SUPPLIER_PARTY_ID,
    make_env,
    seed_purchase_order,
    seed_receipt_line,
    seed_vendor_account,
)
from meta.tests.factories._vendor_invoice_helpers import insert_edge

DAY = '2026-11-20'


@pytest.fixture()
def env(tmp_path):
    ds = make_env(tmp_path)
    seed_vendor_account(ds)
    # 补齐 supplier_map 的供应商 party（seed_vendor_account 只写 id/status）
    ds.execute(
        'UPDATE party_relations SET party1_id = 1, party2_id = ?, '
        "role = 'vendor' WHERE id = ?", [SUPPLIER_PARTY_ID, SUPPLIER_ACCOUNT_ID + 1000])
    ds.commit()
    ds.db_path = tmp_path / 'vendor_invoice_match.db'
    # make_env 只建台账视图；负余量视图走真实迁移创建
    if getattr(ds, 'is_pg_shim', False):
        assert v405.migrate_conn(ds) is True
        ds.commit()
    else:
        assert v405.migrate(ds.db_path) is True
    return ds


def _ledger(ds, source_object, line_id):
    rows = ds.query(
        'SELECT * FROM v_supplier_uninvoiced_line '
        'WHERE source_object = ? AND source_line_id = ?',
        [source_object, line_id])
    assert len(rows) == 1, rows
    return rows[0]


# ----------------------------------------------------------------------
# B1 订单计划行
# ----------------------------------------------------------------------
def test_purchase_order_schedule_branch(env):
    seed_purchase_order(env, promised_qty=10.0, returned_qty=2.0, unit_price=10.0)

    row = _ledger(env, 'purchase_order_schedule', SCHEDULE_ID)

    assert row['base_qty'] == pytest.approx(8.0)
    assert row['consumed_qty'] == pytest.approx(0.0)
    assert row['open_qty'] == pytest.approx(8.0)
    assert row['open_amount'] == pytest.approx(80.0)
    assert row['valuation_price'] == pytest.approx(10.0)
    assert row['price_source'] == 'po'
    assert row['currency_code'] == 'CNY'
    assert row['exchange_rate'] == pytest.approx(1.0)
    assert row['accrual_eligible'] == 0
    assert row['match_mode'] == 'po_based'
    assert row['pool'] == POOL_BILLING
    assert row['supplier_account_id'] == SUPPLIER_ACCOUNT_ID
    assert row['tenant_id'] == ORG_ID


def test_purchase_order_schedule_consumed_by_billing_pool(env):
    seed_purchase_order(env, promised_qty=10.0, returned_qty=0.0)
    insert_edge(env, source_bo='purchase_order_schedule', source_id=SCHEDULE_ID,
                target_line_id=9001, quantity=4.0, pool=POOL_BILLING)

    row = _ledger(env, 'purchase_order_schedule', SCHEDULE_ID)

    assert row['consumed_qty'] == pytest.approx(4.0)
    assert row['open_qty'] == pytest.approx(6.0)


# ----------------------------------------------------------------------
# B2 收货行：拒收处置决定是否减基数
# ----------------------------------------------------------------------
def test_receipt_line_concession_does_not_reduce_base(env):
    seed_purchase_order(env, promised_qty=10.0)
    seed_receipt_line(env, qty_received=10.0, qty_rejected=2.0,
                      disposition='concession')
    env.execute('UPDATE receipts SET receipt_date = ? WHERE id = ?',
                [DAY, RECEIPT_ID])
    env.commit()

    row = _ledger(env, 'receipt_line', RECEIPT_LINE_ID)

    assert row['base_qty'] == pytest.approx(10.0)
    assert row['open_qty'] == pytest.approx(10.0)
    assert row['accrual_eligible'] == 1
    assert row['posting_date'] == DAY
    assert row['pool'] == POOL_AP_MATCH
    assert row['match_mode'] == 'gr_based'
    assert row['schedule_id'] == SCHEDULE_ID
    assert row['order_id'] == PO_ID


def test_receipt_line_return_to_supplier_reduces_base(env):
    seed_purchase_order(env, promised_qty=10.0)
    seed_receipt_line(env, qty_received=10.0, qty_rejected=2.0,
                      disposition='return_to_supplier')

    row = _ledger(env, 'receipt_line', RECEIPT_LINE_ID)

    assert row['base_qty'] == pytest.approx(8.0)
    assert row['open_qty'] == pytest.approx(8.0)


def test_receipt_line_scrap_reduces_base(env):
    seed_purchase_order(env, promised_qty=10.0)
    seed_receipt_line(env, qty_received=10.0, qty_rejected=3.0,
                      disposition='scrap')

    assert _ledger(env, 'receipt_line', RECEIPT_LINE_ID)['base_qty'] == \
        pytest.approx(7.0)


# ----------------------------------------------------------------------
# consumed 关联子查询：多 source_item 不放大
# ----------------------------------------------------------------------
def test_multiple_source_items_do_not_amplify_rows(env):
    seed_purchase_order(env, promised_qty=10.0)
    seed_receipt_line(env, qty_received=10.0)
    for source_item, qty in (('A', 2.0), ('B', 3.0)):
        env.execute(
            'INSERT INTO doc_flow_edges '
            '(id, rule_id, source_bo, source_id, source_item, target_bo, '
            ' target_id, target_item, quantity, amount, currency, unit, '
            ' quantity_sign, edge_kind, pool, status, source_instance_id, '
            ' target_instance_id, derive_key, derived_by, derived_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ['edge-%s' % source_item, 'receipt_line_to_vendor_invoice_line',
             'receipt_line', str(RECEIPT_LINE_ID), source_item,
             'vendor_invoice_line', 'line-%s' % source_item,
             'line-%s' % source_item, qty, '', '1', 'normal', 'normal',
             POOL_AP_MATCH, 'active', '', '', '', 'test', DAY])
    env.commit()

    rows = env.query(
        'SELECT * FROM v_supplier_uninvoiced_line '
        'WHERE source_object = ? AND source_line_id = ?',
        ['receipt_line', RECEIPT_LINE_ID])

    assert len(rows) == 1
    assert rows[0]['consumed_qty'] == pytest.approx(5.0)
    assert rows[0]['base_qty'] == pytest.approx(10.0)
    assert rows[0]['open_qty'] == pytest.approx(5.0)


# ----------------------------------------------------------------------
# B4 寄售结算行：价格为空 → open_amount 为空；供应商由 supplier_map 解析
# ----------------------------------------------------------------------
def test_consignment_branch_and_null_price(env):
    env.execute(
        'INSERT INTO consignment_consumptions '
        '(id, consumption_no, supplier_party_id, consumption_date) '
        "VALUES (1, 'CNS-1', ?, ?)", [SUPPLIER_PARTY_ID, DAY])
    env.execute(
        'INSERT INTO consignment_consumption_lines '
        '(id, consignment_id, item_id, uom_id, qty, unit_price, price_source) '
        'VALUES (1, 1, 5001, 1, 4, NULL, NULL)')
    env.execute(
        'INSERT INTO consignment_settlements '
        '(id, settlement_no, supplier_party_id, currency_id, org_id, status) '
        "VALUES (1, 'CSL-1', ?, NULL, ?, 'issued')", [SUPPLIER_PARTY_ID, ORG_ID])
    env.execute(
        'INSERT INTO consignment_settlement_lines '
        '(id, settlement_id, consumption_line_id) VALUES (1, 1, 1)')
    env.commit()

    row = _ledger(env, 'consignment_settlement_line', 1)

    assert row['base_qty'] == pytest.approx(4.0)
    assert row['open_qty'] == pytest.approx(4.0)
    assert row['valuation_price'] is None
    assert row['open_amount'] is None
    assert row['price_source'] is None
    assert row['currency_code'] == 'CNY'
    assert row['exchange_rate'] == pytest.approx(1.0)
    assert row['accrual_eligible'] == 1
    assert row['posting_date'] == DAY
    assert row['match_mode'] == 'consignment_based'
    assert row['supplier_account_id'] == SUPPLIER_ACCOUNT_ID


# ----------------------------------------------------------------------
# 负余量视图
# ----------------------------------------------------------------------
def test_negative_view_projects_from_ledger(env):
    seed_purchase_order(env, promised_qty=2.0, returned_qty=0.0)
    insert_edge(env, source_bo='purchase_order_schedule', source_id=SCHEDULE_ID,
                target_line_id=9002, quantity=5.0, pool=POOL_BILLING)

    rows = env.query(
        'SELECT * FROM v_vendor_invoice_negative_open WHERE source_id = ?',
        [str(SCHEDULE_ID)])

    assert len(rows) == 1
    assert rows[0]['source_bo'] == 'purchase_order_schedule'
    assert rows[0]['pool'] == POOL_BILLING
    assert rows[0]['open_qty'] == pytest.approx(-3.0)


def test_concession_over_consumption_is_not_negative(env):
    """concession 不减基数 ⇒ 结论与旧公式相反（旧公式会误判为负余量）。"""
    seed_purchase_order(env, promised_qty=10.0)
    seed_receipt_line(env, qty_received=10.0, qty_rejected=2.0,
                      disposition='concession')
    insert_edge(env, source_bo='receipt_line', source_id=RECEIPT_LINE_ID,
                target_line_id=9003, quantity=9.0, pool=POOL_AP_MATCH)

    rows = env.query(
        'SELECT * FROM v_supplier_uninvoiced_line '
        'WHERE source_object = ? AND source_line_id = ?',
        ['receipt_line', RECEIPT_LINE_ID])
    assert rows[0]['open_qty'] == pytest.approx(1.0)
    assert env.query(
        'SELECT * FROM v_vendor_invoice_negative_open WHERE source_id = ?',
        [str(RECEIPT_LINE_ID)]) == []


# ----------------------------------------------------------------------
# 迁移行为
# ----------------------------------------------------------------------
def test_migrate_creates_views_and_is_idempotent(env):
    env.execute('DROP VIEW IF EXISTS v_vendor_invoice_negative_open')
    env.execute('DROP VIEW IF EXISTS v_supplier_uninvoiced_line')
    env.commit()

    if getattr(env, 'is_pg_shim', False):
        assert v405.migrate_conn(env) is True
        env.commit()
        assert v405.verify_conn(env) is True
        # 重复执行不报错
        assert v405.migrate_conn(env) is True
        env.commit()
        assert v405.verify_conn(env) is True
    else:
        assert v405.migrate(env.db_path) is True
        assert v405.verify(env.db_path) is True
        # 重复执行不报错
        assert v405.migrate(env.db_path) is True
        assert v405.verify(env.db_path) is True


def test_rollback_restores_legacy_negative_view(env):
    seed_purchase_order(env, promised_qty=10.0)
    seed_receipt_line(env, qty_received=10.0, qty_rejected=2.0,
                      disposition='concession')
    insert_edge(env, source_bo='receipt_line', source_id=RECEIPT_LINE_ID,
                target_line_id=9004, quantity=9.0, pool=POOL_AP_MATCH)

    if getattr(env, 'is_pg_shim', False):
        assert v405.rollback_conn(env) is True
        env.commit()
    else:
        assert v405.rollback(env.db_path) is True

    views = {row['name'] for row in env.query(
        "SELECT name FROM sqlite_master WHERE type = 'view'")}
    assert 'v_supplier_uninvoiced_line' not in views
    assert 'v_vendor_invoice_negative_open' in views
    # 旧公式减全部拒收量 ⇒ 10 - 2 - 9 = -1，出现在负余量视图
    legacy = env.query(
        'SELECT * FROM v_vendor_invoice_negative_open WHERE source_id = ?',
        [str(RECEIPT_LINE_ID)])
    assert legacy and legacy[0]['open_qty'] == pytest.approx(-1.0)

    # 再迁移回来：旧口径的负余量消失
    if getattr(env, 'is_pg_shim', False):
        assert v405.migrate_conn(env) is True
        env.commit()
    else:
        assert v405.migrate(env.db_path) is True
    assert env.query(
        'SELECT * FROM v_vendor_invoice_negative_open WHERE source_id = ?',
        [str(RECEIPT_LINE_ID)]) == []