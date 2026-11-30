# -*- coding: utf-8 -*-
"""v416：待开票台账分析口径视图（Spec analytics §5.3 / M2）。

覆盖:
  · 视图列清单（29 基础列 + bucket/aging_days/aging_bucket）；
  · 零余量行在分析视图被过滤，基视图仍保留（actions 依赖 0 行语义）；
  · bucket（F6）与 aging（F14）取值与旧服务口径一致；
  · YAML ``view_definition`` 与迁移 ``VIEW_SQL`` 同源；
  · migrate 幂等 / verify / rollback。
"""

import os
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.declaration_schema import ERROR, validate_declaration
from meta.core.tenancy import is_tenant_scoped
from meta.migrations import v405__supplier_uninvoiced_view as v405
from meta.migrations import (
    v412__supplier_uninvoiced_view_shipment_date as v412,
)
from meta.migrations import v416__supplier_uninvoiced_open_line as v416
from meta.tests.factories._vendor_invoice_helpers import (
    SUPPLIER_ACCOUNT_ID,
    SUPPLIER_PARTY_ID,
    SCHEDULE_ID,
    make_env,
    insert_edge,
    seed_purchase_order,
    seed_receipt_line,
    seed_vendor_account,
)

VIEW = v416.VIEW
BASE_VIEW = v416.LEDGER_VIEW
YAML_PATH = (Path(__file__).resolve().parents[3] / 'meta' / 'schemas'
             / 'supplier_uninvoiced_open_line.yaml')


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
    assert v405.migrate(ds.db_path) is True
    assert v412.migrate(ds.db_path) is True
    assert v416.migrate(ds.db_path) is True
    return ds


def _rows(ds, where='', params=()):
    sql = 'SELECT * FROM %s' % VIEW
    if where:
        sql += ' WHERE ' + where
    return ds.query(sql, list(params))


def _set_promised_date(ds, day):
    ds.execute('UPDATE purchase_order_schedules SET promised_date = ? '
               'WHERE id = ?', [day.isoformat(), SCHEDULE_ID])
    ds.commit()


def test_view_columns_match_contract(env):
    columns = tuple(row['name'] for row in env.query(
        'PRAGMA table_info(%s)' % VIEW))
    assert columns == v416.EXPECTED_COLUMNS
    assert len(columns) == 32
    assert set(v416.DERIVED_COLUMNS) <= set(columns)
    # M0-T7 收尾：分析事实表必须在租户域内，否则引擎不会注入租户谓词
    assert is_tenant_scoped(VIEW) is True


def test_zero_open_qty_filtered_from_view_but_kept_in_base(env):
    seed_purchase_order(env, promised_qty=10.0)
    assert len(_rows(env)) == 1

    env.execute('UPDATE purchase_order_schedules SET promised_qty = 0 '
                'WHERE id = ?', [SCHEDULE_ID])
    env.commit()

    assert _rows(env) == []
    base = env.query('SELECT open_qty FROM %s WHERE schedule_id = ?' % BASE_VIEW,
                     [SCHEDULE_ID])
    assert len(base) == 1 and base[0]['open_qty'] == pytest.approx(0.0)


def test_bucket_po_basis_is_ordered_unreceived(env):
    seed_purchase_order(env, promised_qty=10.0)

    row = _rows(env, 'source_object = ?', ['purchase_order_schedule'])[0]

    assert row['bucket'] == 'ordered_unreceived'
    assert row['open_qty'] == pytest.approx(10.0)
    assert row['aging_days'] is None
    assert row['aging_bucket'] == 'UNASSIGNED'


def test_bucket_and_aging_for_receipt_basis(env):
    seed_purchase_order(env, promised_qty=10.0)
    seed_receipt_line(env, qty_received=8.0)
    anchor = date.today() - timedelta(days=100)
    env.execute('UPDATE receipts SET receipt_date = ?', [anchor.isoformat()])
    env.commit()

    row = _rows(env, 'source_object = ?', ['receipt_line'])[0]

    assert row['bucket'] == 'uninvoiced_receipt'
    assert row['accrual_eligible'] == 1
    assert row['aging_days'] == pytest.approx(100)
    assert row['aging_bucket'] == '90+'


def test_bucket_negative_open_qty_is_invoiced_unreceived(env):
    seed_purchase_order(env, promised_qty=10.0)
    # 已开票 12 > 计划 10 → 负余量（billing 池消费，与旧服务同源）
    insert_edge(env, rule_id='po_schedule_to_vendor_invoice_line',
                source_bo='purchase_order_schedule', source_id=SCHEDULE_ID,
                target_line_id=9001, quantity=12.0, pool='billing')
    _set_promised_date(env, date.today() - timedelta(days=5))

    row = _rows(env, 'source_object = ?', ['purchase_order_schedule'])[0]

    assert row['open_qty'] == pytest.approx(-2.0)
    assert row['bucket'] == 'invoiced_unreceived'
    assert row['aging_bucket'] == '0-30'


def test_yaml_definition_matches_migration_and_declaration_is_clean(env):
    definition = yaml.safe_load(YAML_PATH.read_text(encoding='utf-8'))

    assert ' '.join(definition['view_definition'].split()) == \
        ' '.join(v416.VIEW_SQL.split())
    assert 'tenant_id' in definition['view_definition']

    errors = [issue for issue in validate_declaration(
        definition, source=str(YAML_PATH)) if issue.level == ERROR]
    assert errors == [], [issue.format() for issue in errors]


def test_aging_edges_and_zero_eps_in_sync_with_service():
    """R7 漂移护栏：视图 SQL 的边界/阈值必须与服务的唯一常量一致。"""
    from meta.services import supplier_uninvoiced_service as ledger

    assert v416.ZERO_EPS == ledger.ZERO_EPS
    sql = ' '.join(v416.VIEW_SQL.split())
    assert 'ABS(l.open_qty) > 0.000001' in sql
    for edge in ledger.AGING_EDGES:
        assert '<= %d THEN' % edge in sql
    for label in ('0-30', '31-60', '61-90', '90+', ledger.AGING_UNASSIGNED):
        assert "'%s'" % label in sql


def test_migrate_idempotent_verify_and_rollback(env):
    seed_purchase_order(env, promised_qty=10.0)

    assert v416.migrate(env.db_path) is True
    assert v416.verify(env.db_path) is True

    assert v416.rollback(env.db_path) is True
    assert env.query(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name = ?",
        [VIEW]) == []
    assert v416.verify(env.db_path) is False

    assert v416.migrate(env.db_path) is True
    assert v416.verify(env.db_path) is True
    assert len(_rows(env)) == 1