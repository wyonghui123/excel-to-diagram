# ALLOW_RAW_SQL: 用例在内存库自建 locations / inventory_balances / inventory_reservations 最小表
# -*- coding: utf-8 -*-
"""零售 R2：门店可售量唯一口径（retail_availability_service）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.11 / §7 R2 /
      §12.7.2 SSOT #10

硬验收（R2 ④）：可售量 = 余额 − 预占 − 锁定，口径只有一处。
  · 锁定 = 质量状态非 unrestricted（冻结 / 检验中）与库存段非 owned 的余额桶；
  · 预占只来自活跃预留（inventory_reservations），不读余额表缓存列。
"""

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
pytestmark = pytest.mark.unit

from meta.services.retail_availability_service import (  # noqa: E402
    RetailAvailabilityService,
)
from meta.services.retail_common import RetailError  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
OTHER_STORE_ID = 13
NON_STORE_ID = 11
ORG_ID = 1

LOCATIONS_DDL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    location_type TEXT,
    warehouse_role TEXT,
    status TEXT DEFAULT 'active',
    org_id INTEGER,
    tenant_id INTEGER
)
"""

BALANCE_DDL = """
CREATE TABLE IF NOT EXISTS inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER NOT NULL DEFAULT 0,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted',
    qty_on_hand REAL NOT NULL DEFAULT 0,
    qty_reserved REAL NOT NULL DEFAULT 0,
    stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned',
    project_id INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    sales_order_line_id INTEGER NOT NULL DEFAULT 0,
    owner_party_id INTEGER NOT NULL DEFAULT 0,
    custodian_party_id INTEGER NOT NULL DEFAULT 0,
    updated_at DATETIME,
    tenant_id INTEGER
)
"""

RESERVATION_DDL = """
CREATE TABLE IF NOT EXISTS inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER,
    item_id INTEGER,
    qty_reserved REAL DEFAULT 0,
    qty_fulfilled REAL DEFAULT 0,
    status TEXT DEFAULT 'open',
    batch_id INTEGER,
    location_id INTEGER,
    stock_segment_type VARCHAR(20) DEFAULT 'owned',
    project_id INTEGER DEFAULT 0,
    project_task_id INTEGER DEFAULT 0,
    sales_order_line_id INTEGER DEFAULT 0,
    owner_party_id INTEGER DEFAULT 0,
    custodian_party_id INTEGER DEFAULT 0,
    valid_to TEXT,
    tenant_id INTEGER
)
"""


def _build_env():
    conn = _p2_mem_conn()
    conn.execute(LOCATIONS_DDL)
    conn.execute(BALANCE_DDL)
    conn.execute(RESERVATION_DDL)
    ds = MemDataSource(conn)
    for loc_id, role, status in ((STORE_ID, 'store', 'active'),
                                 (OTHER_STORE_ID, 'store', 'active'),
                                 (NON_STORE_ID, 'storage', 'active')):
        ds.insert('locations', {
            'id': loc_id, 'code': 'L%s' % loc_id, 'name': '地点%s' % loc_id,
            'location_type': 'warehouse', 'warehouse_role': role,
            'status': status, 'org_id': ORG_ID, 'tenant_id': 1})

    def balance(item_id, qty_on_hand, stock_status='unrestricted',
                segment='owned', location_id=STORE_ID):
        ds.insert('inventory_balances', {
            'org_id': ORG_ID, 'location_id': location_id, 'item_id': item_id,
            'stock_status': stock_status, 'qty_on_hand': qty_on_hand,
            'stock_segment_type': segment, 'tenant_id': 1})

    balance(100, 10)                    # 可售桶
    balance(100, 5, stock_status='blocked')      # 冻结：锁定
    balance(100, 2, stock_status='inspection')   # 检验中：锁定
    balance(100, 7, segment='sales_order_line')  # 非自有段：不计
    balance(100, 4, location_id=OTHER_STORE_ID)  # 他店库存：不计
    balance(200, 3)

    ds.insert('inventory_reservations', {
        'org_id': ORG_ID, 'item_id': 200, 'qty_reserved': 4,
        'qty_fulfilled': 1, 'status': 'open', 'location_id': STORE_ID,
        'stock_segment_type': 'owned', 'tenant_id': 1})
    return {'conn': conn, 'ds': ds,
            'availability': RetailAvailabilityService(ds)}


@pytest.fixture
def env():
    context = _build_env()
    yield context
    context['conn'].close()


def _error_code(exc_info):
    return exc_info.value.code


def test_available_excludes_locked_and_foreign_segments(env):
    """可售 = unrestricted × owned × 本店：冻结 / 检验中 / 非自有段 / 他店都不计。"""
    row = env['availability'].available_qty(STORE_ID, 100)
    assert row['item_id'] == 100
    assert row['on_hand'] == 10
    assert row['reserved'] == 0
    assert row['available'] == 10


def test_available_subtracts_active_reservations(env):
    """预占只来自活跃预留（qty_reserved − qty_fulfilled）。"""
    row = env['availability'].available_qty(STORE_ID, 200)
    assert row['on_hand'] == 3
    assert row['reserved'] == 3
    assert row['available'] == 0


def test_available_of_missing_item_is_zero(env):
    row = env['availability'].available_qty(STORE_ID, 999)
    assert (row['on_hand'], row['reserved'], row['available']) == (0.0, 0.0, 0.0)


def test_available_batch_returns_all_items(env):
    rows = env['availability'].available(STORE_ID, '100,200,999')
    assert [row['item_id'] for row in rows] == [100, 200, 999]
    assert [row['available'] for row in rows] == [10, 0, 0]


def test_available_rejects_non_store_location(env):
    with pytest.raises(RetailError) as exc_info:
        env['availability'].available_qty(NON_STORE_ID, 100)
    assert _error_code(exc_info) == 'STORE_LOCATION_NOT_STORE'


def test_available_rejects_missing_location(env):
    with pytest.raises(RetailError) as exc_info:
        env['availability'].available_qty(999, 100)
    assert _error_code(exc_info) == 'STORE_LOCATION_NOT_FOUND'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
