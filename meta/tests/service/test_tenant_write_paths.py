# -*- coding: utf-8 -*-
"""P2 补充：4 条未防护写路径的租户谓词最小验证。

覆盖:
  · inventory_count_service.cancel → DELETE document_serial_links
  · sales_order_header_discount_service._invalidate_traces → UPDATE allocation_results
  · stock_segment_service.prune_empty_balances → SELECT/DELETE inventory_balances
  · filter_variant_api._tenant_condition 列探针

口径：仅当目标表确有 ``tenant_id`` 列时追加谓词；旧库/最小替身保持原行为。
"""

import os
import re
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core import tenant_sql_guard
from meta.services.inventory_count_service import InventoryCountService
from meta.services.sales_order_header_discount_service import (
    SalesOrderHeaderDiscountService,
)
from meta.services.stock_segment_service import StockSegmentService
from meta.tests.inventory_test_doubles import MemDS


@pytest.fixture(autouse=True)
def _clear_column_cache():
    tenant_sql_guard.reset_tenant_column_cache()
    yield
    tenant_sql_guard.reset_tenant_column_cache()


# ----------------------------------------------------------------------
# 通用：记录 SQL 的桩数据源
# ----------------------------------------------------------------------

class _Cursor(object):
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    @property
    def lastrowid(self):
        return 1


class _Recorder(object):
    """记录全部 execute，并按 PRAGMA 探针返回列信息。"""

    def __init__(self, tmp_path, tables_with_tenant):
        self._db_path = str(tmp_path / 'recorder.db')
        self.tables_with_tenant = set(tables_with_tenant)
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, list(params or [])))
        if sql.lstrip().upper().startswith('PRAGMA TABLE_INFO'):
            match = re.search(r'"([^"]+)"', sql)
            table = match.group(1) if match else ''
            rows = [(0, 'id', 'INTEGER', 0, None, 0)]
            if table in self.tables_with_tenant:
                rows.append((1, 'tenant_id', 'INTEGER', 1, '1', 0))
            return _Cursor(rows)
        return _Cursor()

    def query(self, sql, params=None):
        return []


def _last_sql(recorder, fragment):
    for sql, params in reversed(recorder.executed):
        if fragment in sql:
            return sql, params
    raise AssertionError('未找到包含 %r 的 SQL：%s' % (fragment, recorder.executed))


# ----------------------------------------------------------------------
# 1. 盘点单取消：DELETE document_serial_links
# ----------------------------------------------------------------------

_COUNT_SCHEMA = """
CREATE TABLE inventory_counts (
    id INTEGER PRIMARY KEY, status TEXT, count_no TEXT,
    org_id INTEGER, location_id INTEGER, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE inventory_count_lines (
    id INTEGER PRIMARY KEY, count_id INTEGER, line_no INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE document_serial_links (
    id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, serial_no TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def test_cancel_deletes_serial_links_scoped_to_tenant():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(_COUNT_SCHEMA)
    conn.execute("INSERT INTO inventory_counts (id, status, count_no) "
                 "VALUES (1, 'draft', 'CNT-000001')")
    conn.execute("INSERT INTO document_serial_links (doc_type, doc_id, serial_no, tenant_id) "
                 "VALUES ('inventory_count', 1, 'SN-1', 1)")
    conn.execute("INSERT INTO document_serial_links (doc_type, doc_id, serial_no, tenant_id) "
                 "VALUES ('inventory_count', 1, 'SN-2', 2)")
    conn.commit()

    service = InventoryCountService(MemDS(conn))
    service._serial_ready = lambda: True

    service.cancel(1)

    remaining = conn.execute(
        'SELECT serial_no, tenant_id FROM document_serial_links '
        'ORDER BY id').fetchall()
    assert remaining == [('SN-2', 2)]
    conn.close()


# ----------------------------------------------------------------------
# 2. 抬头折扣：UPDATE allocation_results（含 allocation_rules 子查询）
# ----------------------------------------------------------------------

def test_invalidate_traces_scoped_to_tenant(tmp_path):
    recorder = _Recorder(tmp_path, {'allocation_results', 'allocation_rules'})
    service = SalesOrderHeaderDiscountService(recorder)

    service._invalidate_traces(7)

    sql, params = _last_sql(recorder, 'UPDATE allocation_results')
    assert sql.count('tenant_id = ?') == 2      # 规则子查询 + 主表
    assert params == ['sales_order', 7, 'AR_HDR_DISC_BY_NET', 1, 1]


def test_invalidate_traces_keeps_legacy_sql_without_tenant_column(tmp_path):
    recorder = _Recorder(tmp_path, set())
    service = SalesOrderHeaderDiscountService(recorder)

    service._invalidate_traces(7)

    sql, params = _last_sql(recorder, 'UPDATE allocation_results')
    assert 'tenant_id' not in sql
    assert params == ['sales_order', 7, 'AR_HDR_DISC_BY_NET']


# ----------------------------------------------------------------------
# 3. 库存段：prune_empty_balances 只清本租户的余额行
# ----------------------------------------------------------------------

_SEGMENT_SCHEMA = """
CREATE TABLE inventory_balances (
    id INTEGER PRIMARY KEY, qty_on_hand REAL, location_id INTEGER,
    batch_id INTEGER, stock_segment_type TEXT, project_id INTEGER,
    project_task_id INTEGER, sales_order_line_id INTEGER,
    owner_party_id INTEGER, custodian_party_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE inventory_reservations (
    id INTEGER PRIMARY KEY, status TEXT, valid_to TEXT, qty_reserved REAL,
    qty_fulfilled REAL, location_id INTEGER, batch_id INTEGER,
    stock_segment_type TEXT, project_id INTEGER, project_task_id INTEGER,
    sales_order_line_id INTEGER, owner_party_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _segment_payload():
    return {
        'stock_segment_type': 'owned', 'project_id': 0, 'project_task_id': 0,
        'sales_order_line_id': 0, 'owner_party_id': 0,
    }


def test_prune_empty_balances_scoped_to_tenant():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(_SEGMENT_SCHEMA)
    conn.execute("INSERT INTO inventory_balances "
                 "(id, qty_on_hand, stock_segment_type, project_id, "
                 " project_task_id, sales_order_line_id, owner_party_id, "
                 " custodian_party_id, tenant_id) "
                 "VALUES (1, 0, 'owned', 0, 0, 0, 0, 0, 1)")
    conn.execute("INSERT INTO inventory_balances "
                 "(id, qty_on_hand, stock_segment_type, project_id, "
                 " project_task_id, sales_order_line_id, owner_party_id, "
                 " custodian_party_id, tenant_id) "
                 "VALUES (2, 0, 'owned', 0, 0, 0, 0, 0, 2)")
    conn.commit()

    service = StockSegmentService(MemDS(conn))
    removed = service.prune_empty_balances(_segment_payload())

    remaining = conn.execute(
        'SELECT id, tenant_id FROM inventory_balances ORDER BY id').fetchall()
    assert removed == 1
    assert remaining == [(2, 2)]
    conn.close()


# ----------------------------------------------------------------------
# 4. 过滤变体：列探针
# ----------------------------------------------------------------------

def test_filter_variant_tenant_condition_probe(tmp_path, monkeypatch):
    from meta.api import filter_variant_api as api

    db_path = str(tmp_path / 'filter.db')
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.execute('CREATE TABLE filter_variants (id INTEGER PRIMARY KEY, '
                 'tenant_id INTEGER NOT NULL DEFAULT 1)')
    conn.close()

    monkeypatch.setattr(api, '_get_db_path', lambda: db_path)
    assert api._tenant_condition() == ('tenant_id = ?', [1])

    tenant_sql_guard.reset_tenant_column_cache()

    old_path = str(tmp_path / 'legacy.db')
    conn = sqlite3.connect(old_path, isolation_level=None)
    conn.execute('CREATE TABLE filter_variants (id INTEGER PRIMARY KEY)')
    conn.close()

    monkeypatch.setattr(api, '_get_db_path', lambda: old_path)
    assert api._tenant_condition() == ('', [])
