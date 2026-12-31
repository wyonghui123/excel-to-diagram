# -*- coding: utf-8 -*-
"""v412：B3（发货行）会计时点取发货日（Spec §13.7 / V-10）。

覆盖:
  · shipped_at 优先，缺省回退 planned_date；
  · accrual_eligible 仍为 0（V-7），基数仍为计划量（V-11）；
  · migrate 幂等 / verify / rollback 恢复 NULL 口径。
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.migrations import v405__supplier_uninvoiced_view as v405
from meta.migrations import (
    v412__supplier_uninvoiced_view_shipment_date as v412,
)
from meta.tests.factories._vendor_invoice_helpers import (
    SHIPMENT_LINE_ID,
    SUPPLIER_ACCOUNT_ID,
    SUPPLIER_PARTY_ID,
    make_env,
    seed_purchase_order,
    seed_shipment_line,
    seed_vendor_account,
)

PLANNED_DATE = '2026-11-20'
SHIPPED_AT = '2026-11-22 10:00:00'


@pytest.fixture()
def env(tmp_path):
    ds = make_env(tmp_path)
    seed_vendor_account(ds)
    ds.execute(
        'UPDATE party_relations SET party1_id = 1, party2_id = ?, '
        "role = 'vendor' WHERE id = ?",
        [SUPPLIER_PARTY_ID, SUPPLIER_ACCOUNT_ID + 1000])
    ds.commit()
    ds.db_path = tmp_path / 'vendor_invoice_match.db'
    if getattr(ds, 'is_pg_shim', False):
        assert v405.migrate_conn(ds) is True
        assert v412.migrate_conn(ds) is True
        ds.commit()
    else:
        assert v405.migrate(ds.db_path) is True
        assert v412.migrate(ds.db_path) is True
    return ds


def _ledger(ds):
    rows = ds.query(
        'SELECT * FROM v_supplier_uninvoiced_line '
        "WHERE source_object = 'shipment_line' AND source_line_id = ?",
        [SHIPMENT_LINE_ID])
    assert len(rows) == 1, rows
    return rows[0]


def test_b3_posting_date_prefers_shipped_at(env):
    seed_purchase_order(env, unit_price=10.0)
    seed_shipment_line(env, planned_date=PLANNED_DATE, shipped_at=SHIPPED_AT)

    row = _ledger(env)

    assert str(row['posting_date']) == '2026-11-22'
    assert row['base_qty'] == pytest.approx(6.0)
    assert row['open_qty'] == pytest.approx(6.0)
    assert row['valuation_price'] == pytest.approx(10.0)
    assert row['open_amount'] == pytest.approx(60.0)
    assert row['match_mode'] == 'shipment_based'
    assert row['accrual_eligible'] == 0


def test_b3_posting_date_falls_back_to_planned_date(env):
    seed_purchase_order(env, unit_price=10.0)
    seed_shipment_line(env, planned_date=PLANNED_DATE, shipped_at=None)

    assert str(_ledger(env)['posting_date']) == PLANNED_DATE


def test_migrate_idempotent_verify_and_rollback(env):
    seed_purchase_order(env, unit_price=10.0)
    seed_shipment_line(env, planned_date=PLANNED_DATE, shipped_at=None)

    if getattr(env, 'is_pg_shim', False):
        assert v412.migrate_conn(env) is True
        env.commit()
        assert v412.verify_conn(env) is True

        assert v412.rollback_conn(env) is True
        env.commit()
        assert _ledger(env)['posting_date'] is None
        assert v412.verify_conn(env) is False

        assert v412.migrate_conn(env) is True
        env.commit()
    else:
        assert v412.migrate(env.db_path) is True
        assert v412.verify(env.db_path) is True

        assert v412.rollback(env.db_path) is True
        assert _ledger(env)['posting_date'] is None
        assert v412.verify(env.db_path) is False

        assert v412.migrate(env.db_path) is True
    assert str(_ledger(env)['posting_date']) == PLANNED_DATE