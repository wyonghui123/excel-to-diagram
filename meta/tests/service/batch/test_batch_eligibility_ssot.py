# -*- coding: utf-8 -*-
"""批次候选集 SSOT 测试（spec-batch-domain-2026-12-01 FR-01 / FR-04 / FR-08）。

覆盖:
  · 三个候选入口（eligible_batches / select_batches / wave）同一参数下
    batch_id 集合完全一致；
  · 过期默认排除、include_expired 放开；
  · allow_blocked 放开质量状态、closed 永远排除；
  · 返回项固定键与剩余保质期；
  · derive_expiry / is_expired 纯函数。
"""

import json
import os
import pathlib
import sqlite3
import sys
from datetime import date

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

ROOT = pathlib.Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import stock_status_policy  # noqa: E402
from meta.core.batch_eligibility import derive_expiry, is_expired  # noqa: E402
from meta.services.batch_selection_service import BatchSelectionService  # noqa: E402
from meta.services.stock_availability_service import (  # noqa: E402
    StockAvailabilityService,
)
from meta.services.wave_allocation_service import WaveAllocationService  # noqa: E402

from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

BASE_SCHEMA = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT,
    base_uom INTEGER, item_group_id INTEGER, batch_tracked INTEGER DEFAULT 0
);
CREATE TABLE orgs (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT);
CREATE TABLE uoms (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT,
                   uom_group_id INTEGER);
CREATE TABLE item_groups (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT);
"""

BALANCE_DDL = """
CREATE TABLE inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER NOT NULL DEFAULT 0,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted',
    qty_on_hand REAL NOT NULL DEFAULT 0,
    qty_reserved REAL NOT NULL DEFAULT 0,
    updated_at DATETIME,
    stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned',
    project_id INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    sales_order_line_id INTEGER NOT NULL DEFAULT 0,
    owner_party_id INTEGER NOT NULL DEFAULT 0
);
"""

FUTURE = '2099-12-31'
PAST = '2000-01-01'


class MemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _build_db():
    conn = _tds.new_compat_conn()
    conn.executescript(BASE_SCHEMA)
    conn.executescript(BALANCE_DDL)
    from meta.migrations import v196__batch_foundation as v196
    from meta.migrations import v199__routing_p5 as v199
    for _name, ddl in v196.TABLES:
        conn.execute(ddl)
    for table, column, ddl in v199.ADDED_COLUMNS:
        if table == 'batches':
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}')
    for _name, ddl in v199.TABLES:
        conn.execute(ddl)
    for table, name, sql in v199.INDEXES:
        if table == 'batch_selection_policies':
            conn.execute(sql)
    conn.execute("INSERT INTO items (id, code, base_uom, item_group_id) "
                 "VALUES (1, 'ITEM1', 1, 1)")
    conn.execute("INSERT INTO orgs (id, code) VALUES (1, 'PLANT1')")
    conn.execute("INSERT INTO uoms (id, code, uom_group_id) "
                 "VALUES (1, 'PCS', 1)")
    conn.execute("INSERT INTO item_groups (id, code) VALUES (1, 'FG')")
    return conn


def _add_batch(conn, batch_id, batch_no, *, status='planned',
               quality='unrestricted', expiry=FUTURE, qty=10.0,
               balance_status=None, bal_qty=None):
    conn.execute(
        'INSERT INTO batches (id, batch_no, item_id, org_id, qty, qty_uom_id, '
        'status, quality_status, source, expiry_date) '
        "VALUES (?, ?, 1, 1, ?, 1, ?, ?, 'manual', ?)",
        [batch_id, batch_no, qty, status, quality, expiry])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, stock_status, qty_on_hand) VALUES (1, 1, 1, ?, ?, ?)',
        [batch_id, balance_status or quality,
         qty if bal_qty is None else bal_qty])


def _add_default_policy(conn):
    conn.execute(
        'INSERT INTO batch_selection_policies '
        '(code, name, scope_type, scope_ref, rule_json, priority, status) '
        "VALUES ('P1', 'P1', 'item', 'ITEM1', ?, 1, 'active')",
        [json.dumps({'version': 1})])


def _seed(conn):
    _add_batch(conn, 1, 'B-OK')
    _add_batch(conn, 2, 'B-BLOCKED', quality='blocked')
    _add_batch(conn, 3, 'B-EXPIRED', expiry=PAST)
    _add_batch(conn, 4, 'B-CLOSED', status='closed')
    _add_batch(conn, 5, 'B-ZERO', qty=1.0, bal_qty=0.0)
    _add_default_policy(conn)


def _ids(rows):
    return {row['batch_id'] for row in rows}


def test_three_entry_points_same_candidate_set():
    conn = _build_db()
    _seed(conn)
    ds = MemDS(conn)

    eligible = StockAvailabilityService(ds).eligible_batches(1, 1)
    selected = BatchSelectionService(ds).select_batches(1, 1)
    wave_rows = WaveAllocationService(ds)._candidate_balances(1, 1, 'fefo')

    assert _ids(eligible) == {1}
    assert set(selected.batch_ids) == {1}
    assert {row['batch_id'] for row in wave_rows} == {1}


def test_eligible_result_keys_and_shelf_life():
    conn = _build_db()
    _seed(conn)
    rows = StockAvailabilityService(MemDS(conn)).eligible_batches(1, 1)
    assert len(rows) == 1
    row = rows[0]
    for key in ('batch_id', 'batch_no', 'grade_code', 'quality_status',
                'expiry_date', 'qty_available', 'remaining_shelf_life_days'):
        assert key in row
    assert row['batch_no'] == 'B-OK'
    assert row['qty_available'] == pytest.approx(10.0)
    assert row['remaining_shelf_life_days'] > 0


def test_expired_excluded_by_default_and_included_on_flag():
    conn = _build_db()
    _seed(conn)
    service = StockAvailabilityService(MemDS(conn))
    assert 3 not in _ids(service.eligible_batches(1, 1))
    assert 3 in _ids(service.eligible_batches(1, 1, include_expired=True))


def test_allow_blocked_includes_inspection_but_never_closed():
    conn = _build_db()
    _seed(conn)
    conn.execute(
        "UPDATE batches SET quality_status = 'inspection' WHERE id = 2")
    conn.execute(
        "UPDATE inventory_balances SET stock_status = 'inspection' "
        'WHERE batch_id = 2')
    service = StockAvailabilityService(MemDS(conn))
    statuses = stock_status_policy.pickable_statuses(True)
    ids = _ids(service.eligible_batches(1, 1, stock_status=statuses,
                                        allow_blocked=True))
    assert 2 in ids
    assert 4 not in ids


def test_include_zero_qty_flag():
    conn = _build_db()
    _seed(conn)
    service = StockAvailabilityService(MemDS(conn))
    assert 5 not in _ids(service.eligible_batches(1, 1))
    assert 5 in _ids(service.eligible_batches(1, 1, include_zero_qty=True))


def test_min_remaining_shelf_life_filters():
    conn = _build_db()
    _seed(conn)
    service = StockAvailabilityService(MemDS(conn))
    assert not service.eligible_batches(
        1, 1, min_remaining_shelf_life_days=36500)
    assert _ids(service.eligible_batches(1, 1,
                                         min_remaining_shelf_life_days=1)) \
        == {1}


def test_derive_expiry():
    assert derive_expiry('2026-12-01', 30) == date(2026, 12, 31)
    assert derive_expiry('2026-12-01', None) is None
    assert derive_expiry(None, 30) is None
    assert derive_expiry('2026-12-01', -1) is None


def test_is_expired():
    assert is_expired('2000-01-01', '2026-12-01') is True
    assert is_expired('2099-12-31', '2026-12-01') is False
    assert is_expired(None, '2026-12-01') is False