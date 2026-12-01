# -*- coding: utf-8 -*-
"""容器-余额一致性巡检（FR-006 / Phase B）。

ALLOW_RAW_SQL: 测试替身直接建 inventory_balances 并移动余额；仅豁免本文件。

巡检只读：取顶层 sealed 容器递归汇总 material，按 (item, batch, 容器 location)
比对 inventory_balances.qty_on_hand；仅当箱内 > 账面时记差异，重复运行幂等。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.feature_flags import clear_cache, set_flag  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    build_db,
    ds,
    service,
)

_BALANCE_DDL = """
CREATE TABLE inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER,
    location_id INTEGER,
    item_id INTEGER,
    batch_id INTEGER DEFAULT 0,
    stock_status TEXT DEFAULT 'unrestricted',
    qty_on_hand REAL DEFAULT 0
)
"""


@pytest.fixture(autouse=True)
def _reset_flags():
    set_flag('ENABLE_HU_SSOT_HARDENING', True)
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', True)
    yield
    clear_cache()


def _sealed_hu(conn, qty=10, location_id=7, hu_no='HU-B1'):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': hu_no, 'org_id': 1,
                        'location_id': location_id})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': qty}])
    svc.seal(hu['id'])
    return svc, hu['id']


def _balance(conn, qty=10, location_id=7, item_id=900, batch_id=0):
    ds(conn).execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand) VALUES (1, ?, ?, ?, ?)',
        [location_id, item_id, batch_id, qty])


def _drift_exceptions(conn):
    return ds(conn).query(
        "SELECT id FROM hu_exceptions WHERE error_code = 'BALANCE_HU_DRIFT' "
        "AND stage = 'patrol'")


def test_consistent_returns_no_drift():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    _balance(conn, qty=10)
    svc, _hu_id = _sealed_hu(conn)
    result = svc.check_hu_balance_consistency(1)
    assert result['checked'] == 1
    assert result['drifts'] == []
    assert _drift_exceptions(conn) == []


def test_balance_moved_elsewhere_reports_drift():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    _balance(conn, qty=10, location_id=8)
    svc, _hu_id = _sealed_hu(conn)
    result = svc.check_hu_balance_consistency(1)
    assert len(result['drifts']) == 1
    drift = result['drifts'][0]
    assert drift['location_id'] == 7
    assert drift['hu_qty'] == pytest.approx(10.0)
    assert drift['balance_qty'] == pytest.approx(0.0)
    assert len(_drift_exceptions(conn)) == 1


def test_repeated_run_is_idempotent():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    _balance(conn, qty=10, location_id=8)
    svc, _hu_id = _sealed_hu(conn)
    svc.check_hu_balance_consistency(1)
    svc.check_hu_balance_consistency(1)
    assert len(_drift_exceptions(conn)) == 1


def test_open_hu_not_counted():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-OPEN', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': 10}])
    result = svc.check_hu_balance_consistency(1)
    assert result['checked'] == 0
    assert result['drifts'] == []