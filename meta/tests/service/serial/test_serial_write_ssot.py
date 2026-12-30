# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译到 PG；v419 迁移用例仍登记 SQLite-only，双后端已验证。
"""M5 统一写入口（SSOT）回归：建号幂等 / 事件幂等 / 反冲还原 / 投影重建。

依据: docs/specs/spec-serial-domain-2026-12-01.md §7.8 T-22 ~ T-29
"""

import os
import sqlite3

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import meta.migrations.v202__serial_number_model as v202  # noqa: E402
import meta.migrations.v419__serial_txn_unique_anchor as v419  # noqa: E402
from meta.services.serial_number_service import (  # noqa: E402
    SerialNumberService, normalize_serial_no,
)
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.tests.receipt_test_doubles import MemDS  # noqa: E402

NOW = '2026-12-01 00:00:00'
ITEM_ID = 900
ORG_ID = 1
LOCATION_ID = 7


# ----------------------------------------------------------------------------
# 夹具
# ----------------------------------------------------------------------------
def _db():
    conn = _tds.new_compat_conn('serial_write_ssot.db')
    conn.executescript(
        """
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            code TEXT,
            name TEXT,
            status TEXT,
            base_uom INTEGER,
            serial_tracked INTEGER DEFAULT 0,
            require_on_receipt INTEGER DEFAULT 0,
            require_on_issue INTEGER DEFAULT 0,
            batch_tracked INTEGER DEFAULT 0
        );
        CREATE TABLE orgs (id INTEGER PRIMARY KEY, status TEXT DEFAULT 'active');
        CREATE TABLE locations (id INTEGER PRIMARY KEY, org_id INTEGER);
        """)
    for _name, ddl in v202.TABLES:
        conn.executescript(ddl)
    for _table, _name, ddl in v202.INDEXES:
        conn.executescript(ddl)
    conn.executescript(v419.CREATE_INDEX_SQL)
    conn.execute(
        'INSERT INTO items (id, code, name, status, base_uom, serial_tracked) '
        "VALUES (?, 'ITEM900', '物料900', 'active', 3, 1)", [ITEM_ID])
    conn.execute('INSERT INTO orgs (id) VALUES (?)', [ORG_ID])
    conn.execute('INSERT INTO locations (id, org_id) VALUES (?, ?)',
                 [LOCATION_ID, ORG_ID])
    return conn


def _add_serial(conn, serial_no='SN-001', usage_status='defined',
                location_id=None, batch_id=None):
    cursor = conn.execute(
        'INSERT INTO serial_numbers (item_id, org_id, serial_no, usage_status, '
        ' current_location_id, batch_id, source_type, created_at, updated_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'received', ?, ?)",
        [ITEM_ID, ORG_ID, serial_no, usage_status, location_id, batch_id,
         NOW, NOW])
    return cursor.lastrowid


def _add_txn(conn, serial_id, txn_type='receive', doc_type='receipt',
             doc_id=1, line_id=1, usage_from=None, usage_to='in_stores',
             location_from_id=None, location_to_id=LOCATION_ID,
             batch_to_id=None, inv_tx=None):
    conn.execute(
        'INSERT INTO serial_transactions (serial_id, txn_type, txn_date, '
        ' inventory_transaction_id, location_from_id, location_to_id, '
        ' batch_to_id, usage_from, usage_to, doc_type, doc_id, line_id, '
        ' created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [serial_id, txn_type, NOW, inv_tx, location_from_id, location_to_id,
         batch_to_id, usage_from, usage_to, doc_type, doc_id, line_id, NOW])


def _service(conn):
    return SerialNumberService(MemDS(conn))


# ----------------------------------------------------------------------------
# T-23 幂等建号
# ----------------------------------------------------------------------------
def test_create_or_get_is_idempotent_and_normalizes():
    conn = _db()
    svc = _service(conn)
    first = svc.create_or_get({
        'item_id': ITEM_ID, 'org_id': ORG_ID,
        'serial_no': '  SN-001\u3000'})
    second = svc.create_or_get({
        'item_id': ITEM_ID, 'org_id': ORG_ID, 'serial_no': 'SN-001'})
    assert first['id'] == second['id']
    assert first['serial_no'] == 'SN-001'
    assert conn.execute(
        'SELECT COUNT(*) FROM serial_numbers').fetchone()[0] == 1
    events = svc.ds.query(
        'SELECT txn_type FROM serial_transactions WHERE serial_id = ?',
        [first['id']])
    assert [row['txn_type'] for row in events] == ['create']


def test_create_or_get_conflict_returns_existing(monkeypatch):
    conn = _db()
    existing_id = _add_serial(conn, 'SN-002')
    svc = _service(conn)
    real_find = svc._find_serial
    state = {'calls': 0}

    def fake_find(item_id, org_id, serial_no):
        state['calls'] += 1
        if state['calls'] <= 2:  # 首次查重 + 建号前复查均未命中，模拟并发
            return None
        return real_find(item_id, org_id, serial_no)

    monkeypatch.setattr(svc, '_find_serial', fake_find)
    row = svc.create_or_get({
        'item_id': ITEM_ID, 'org_id': ORG_ID, 'serial_no': 'SN-002'})
    assert row['id'] == existing_id
    assert state['calls'] >= 3
    assert conn.execute(
        'SELECT COUNT(*) FROM serial_numbers').fetchone()[0] == 1


def test_create_or_get_skips_create_event_for_production_path():
    """生产完工复用 create_or_get 时不得新增 create 事件（保持 {receive}）。"""
    conn = _db()
    svc = _service(conn)
    payload = {'item_id': ITEM_ID, 'org_id': ORG_ID, 'serial_no': 'SN-007',
               'source_type': 'produced', 'usage_status': 'in_stores',
               'write_create_event': False}
    row = svc.create_or_get(dict(payload))
    assert row['usage_status'] == 'in_stores'
    events = svc.ds.query(
        'SELECT COUNT(*) AS n FROM serial_transactions WHERE serial_id = ?',
        [row['id']])
    assert events[0]['n'] == 0
    assert svc.create_or_get(dict(payload))['id'] == row['id']


# ----------------------------------------------------------------------------
# T-27 规范化
# ----------------------------------------------------------------------------
def test_normalize_serial_no_strips_wide_spaces():
    assert normalize_serial_no('  SN\u3000001\u00a0') == 'SN 001'
    assert normalize_serial_no('\tSN-01\r\n') == 'SN-01'
    assert normalize_serial_no(None) == ''
    assert normalize_serial_no('sn-01') != normalize_serial_no('SN-01')


# ----------------------------------------------------------------------------
# T-25 容器反冲还原在库
# ----------------------------------------------------------------------------
def test_restore_to_stores_is_idempotent():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-003', usage_status='shipped')
    svc = _service(conn)
    doc = {'doc_type': 'shipment', 'doc_id': 5, 'line_id': 9}
    first = svc.restore_to_stores([serial_id], LOCATION_ID, doc=doc)
    second = svc.restore_to_stores([serial_id], LOCATION_ID, doc=doc)
    assert first['restored'] == 1
    assert second['restored'] == 0
    serial = svc.ds.query(
        'SELECT usage_status, current_location_id, shipped_at '
        'FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert serial['usage_status'] == 'in_stores'
    assert serial['current_location_id'] == LOCATION_ID
    assert serial['shipped_at'] is None
    adjust = svc.ds.query(
        "SELECT COUNT(*) AS n FROM serial_transactions "
        "WHERE serial_id = ? AND txn_type = 'adjust'", [serial_id])
    assert adjust[0]['n'] == 1


# ----------------------------------------------------------------------------
# T-28 投影重建 / 对账
# ----------------------------------------------------------------------------
def test_rebuild_projection_repairs_tampered_projection():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-004', usage_status='shipped',
                            location_id=None)
    _add_txn(conn, serial_id, usage_to='in_stores')
    svc = _service(conn)
    fixed = svc.rebuild_projection(serial_id)
    assert fixed == 1
    serial = svc.ds.query(
        'SELECT usage_status, current_location_id FROM serial_numbers '
        'WHERE id = ?', [serial_id])[0]
    assert serial['usage_status'] == 'in_stores'
    assert serial['current_location_id'] == LOCATION_ID
    assert svc.rebuild_projection(serial_id) == 0


def test_verify_projection_reports_diff():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-005', usage_status='in_transit',
                            location_id=LOCATION_ID)
    _add_txn(conn, serial_id, usage_to='in_stores')
    svc = _service(conn)
    issues = svc.verify_projection('receipt', 1)
    assert len(issues) == 1
    assert issues[0]['serial_id'] == serial_id
    assert issues[0]['serial_no'] == 'SN-005'
    assert 'usage_status' in issues[0]['diff']
    assert issues[0]['expected']['usage_status'] == 'in_stores'
    assert issues[0]['actual']['usage_status'] == 'in_transit'


# ----------------------------------------------------------------------------
# T-23 事件锚点幂等（v419 唯一索引兜底）
# ----------------------------------------------------------------------------
def test_insert_txn_same_anchor_is_idempotent():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-006')
    svc = _service(conn)
    kwargs = dict(doc_type='receipt', doc_id=2, line_id=3,
                  usage_to='in_stores', location_to_id=LOCATION_ID)
    first = svc._insert_txn(serial_id, 'receive', NOW, **kwargs)
    second = svc._insert_txn(serial_id, 'receive', NOW, **kwargs)
    assert first == second
    rows = svc.ds.query(
        "SELECT COUNT(*) AS n FROM serial_transactions WHERE serial_id = ? "
        "AND txn_type = 'receive'", [serial_id])
    assert rows[0]['n'] == 1


# ----------------------------------------------------------------------------
# T-22 迁移 v419
# ----------------------------------------------------------------------------
def test_v419_migration_dedups_and_rolls_back(tmp_path):
    db_path = tmp_path / 'mig.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(dict(v202.TABLES)['serial_transactions'])
    for inv_tx, remark in ((None, 'first'), (55, 'second'), (None, 'third')):
        conn.execute(
            'INSERT INTO serial_transactions (serial_id, txn_type, txn_date, '
            ' inventory_transaction_id, doc_type, doc_id, line_id, remark) '
            "VALUES (1, 'receive', ?, ?, 'receipt', 10, 20, ?)",
            [NOW, inv_tx, remark])
    conn.commit()
    conn.close()

    assert v419.migrate(str(db_path)) is True
    assert v419.migrate(str(db_path)) is True  # 幂等：第二次 SKIP

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute('SELECT * FROM serial_transactions').fetchall()
    assert len(rows) == 1
    assert rows[0]['id'] == 1
    assert rows[0]['inventory_transaction_id'] == 55
    assert '[v419] 合并重复事件 2 条' in rows[0]['remark']
    conn.close()

    assert v419.verify(str(db_path)) is True
    assert v419.rollback(str(db_path)) is True
    assert v419.verify(str(db_path)) is False

# --- P2 PG 兼容（批 64）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
