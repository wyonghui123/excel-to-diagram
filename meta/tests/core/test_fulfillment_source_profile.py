# -*- coding: utf-8 -*-
"""履约来源配置（fulfillment_source_profiles）单元测试

覆盖 spec §3.3 / §13.14 M1-M3：
  · 解析顺序（显式 key 优先）与 fail-closed 错误码
  · 通道白名单 / 禁用 / 多命中歧义
  · 种子迁移的幂等与回滚
  · self_check 对枚举与种子完整性的检查

ALLOW_RAW_SQL: 纯内存 sqlite 建表/插数，不触碰应用库；按 conftest raw-SQL
守卫的「文件自身声明放行」约定豁免。
"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_REPO_ROOT))

from meta.core.fulfillment_source_profile import (
    ERR_AMBIGUOUS, ERR_CHANNEL, ERR_DISABLED, ERR_MISSING, ERR_TABLE,
    FulfillmentProfileError, resolve_profile, self_check,
)
from meta.migrations import v487__fulfillment_source_profile_seed as seed_mod
from meta.migrations import v488__fulfillment_source_profile_enums as enum_mod

DDL = """
CREATE TABLE fulfillment_source_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    profile_key VARCHAR(64) NOT NULL,
    source_object_type VARCHAR(32) NOT NULL,
    source_line_object_type VARCHAR(32) NOT NULL,
    allowed_channels TEXT NOT NULL,
    default_direction VARCHAR(16) NOT NULL DEFAULT 'outbound',
    open_qty_action VARCHAR(120),
    validate_action VARCHAR(120),
    writeback_action VARCHAR(120),
    completion_basis VARCHAR(32) NOT NULL DEFAULT 'fulfilled_qty',
    acceptance_source VARCHAR(32) NOT NULL DEFAULT 'none',
    service_settlement_mode VARCHAR(16),
    enabled BOOLEAN NOT NULL DEFAULT 1,
    description VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME
);
CREATE UNIQUE INDEX uidx_fulfillment_source_profile_key
    ON fulfillment_source_profiles(profile_key);
"""

ENUM_DDL = """
CREATE TABLE enum_types (
    id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    category VARCHAR(32),
    mutability VARCHAR(32),
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id VARCHAR(64) NOT NULL,
    code VARCHAR(100) NOT NULL,
    name VARCHAR(100),
    name_en VARCHAR(100),
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    is_system INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME
);
"""


def _connect():
    conn = sqlite3.connect(':memory:')
    conn.executescript(DDL)
    return conn


def _insert(conn, key, object_type, channels, line_type=None,
            direction='outbound', basis='fulfilled_qty', enabled=1):
    conn.execute(
        'INSERT INTO fulfillment_source_profiles '
        '(tenant_id, profile_key, source_object_type, source_line_object_type, '
        'allowed_channels, default_direction, completion_basis, enabled) '
        'VALUES (1, ?, ?, ?, ?, ?, ?, ?)',
        (key, object_type, line_type or (object_type + '_line'),
         channels, direction, basis, enabled))
    conn.commit()


class TestResolveProfile(unittest.TestCase):

    def setUp(self):
        self.conn = _connect()
        _insert(self.conn, 'sales_order.ship', 'sales_order', '["ship","pickup"]')
        _insert(self.conn, 'transfer_order.receipt', 'transfer_order',
                '["receipt"]', direction='inbound')

    def test_resolve_by_type_and_channel(self):
        profile = resolve_profile(self.conn, 'sales_order', 'ship')
        self.assertEqual(profile['profile_key'], 'sales_order.ship')
        self.assertEqual(profile['allowed_channels'], ['ship', 'pickup'])
        self.assertTrue(profile['enabled'])

    def test_resolve_by_explicit_key(self):
        profile = resolve_profile(self.conn, 'transfer_order', 'receipt',
                                  profile_key='transfer_order.receipt')
        self.assertEqual(profile['default_direction'], 'inbound')

    def test_missing_profile_is_fail_closed(self):
        with self.assertRaises(FulfillmentProfileError) as ctx:
            resolve_profile(self.conn, 'service_order', 'acceptance')
        self.assertEqual(ctx.exception.code, ERR_MISSING)
        self.assertEqual(ctx.exception.to_dict()['source_object_type'], 'service_order')

    def test_disabled_profile_rejected(self):
        _insert(self.conn, 'sales_return.receipt', 'sales_return', '["receipt"]',
                direction='inbound', enabled=0)
        with self.assertRaises(FulfillmentProfileError) as ctx:
            resolve_profile(self.conn, 'sales_return', 'receipt',
                            profile_key='sales_return.receipt')
        self.assertEqual(ctx.exception.code, ERR_DISABLED)

    def test_channel_not_allowed(self):
        with self.assertRaises(FulfillmentProfileError) as ctx:
            resolve_profile(self.conn, 'sales_order', 'receipt',
                            profile_key='sales_order.ship')
        self.assertEqual(ctx.exception.code, ERR_CHANNEL)

    def test_ambiguous_profiles(self):
        _insert(self.conn, 'sales_order.ship.alt', 'sales_order', '["ship"]')
        with self.assertRaises(FulfillmentProfileError) as ctx:
            resolve_profile(self.conn, 'sales_order', 'ship')
        self.assertEqual(ctx.exception.code, ERR_AMBIGUOUS)

    def test_invalid_channel_rejected(self):
        with self.assertRaises(FulfillmentProfileError):
            resolve_profile(self.conn, 'sales_order', 'teleport')

    def test_csv_channels_fallback(self):
        _insert(self.conn, 'service_order.acceptance', 'service_order',
                'acceptance,onsite', line_type='service_order_line',
                direction='inbound', basis='accepted_qty')
        profile = resolve_profile(self.conn, 'service_order', 'onsite')
        self.assertEqual(profile['allowed_channels'], ['acceptance', 'onsite'])


class TestSelfCheck(unittest.TestCase):

    def test_missing_table(self):
        conn = sqlite3.connect(':memory:')
        report = self_check(conn)
        conn.close()
        self.assertFalse(report['ok'])
        self.assertIn(ERR_TABLE, report['issues'][0])

    def test_clean_rows_pass(self):
        conn = _connect()
        _insert(conn, 'sales_order.ship', 'sales_order', '["ship","pickup"]')
        report = self_check(conn)
        conn.close()
        self.assertTrue(report['ok'], report['issues'])
        self.assertEqual(report['count'], 1)

    def test_bad_basis_flagged(self):
        conn = _connect()
        _insert(conn, 'sales_order.ship', 'sales_order', '["ship"]',
                basis='whatever')
        report = self_check(conn)
        conn.close()
        self.assertFalse(report['ok'])
        self.assertTrue(any('completion_basis' in item for item in report['issues']))

    def test_inbound_with_ship_flagged(self):
        conn = _connect()
        _insert(conn, 'sales_return.receipt', 'sales_return', '["ship"]',
                direction='inbound')
        report = self_check(conn)
        conn.close()
        self.assertFalse(report['ok'])


class TestSeedMigration(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / 'app.db'
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(DDL)
        conn.close()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_seed_and_verify(self):
        self.assertTrue(seed_mod.migrate(self.db_path))
        self.assertTrue(seed_mod.verify(self.db_path))
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute(
                'SELECT profile_key, allowed_channels FROM fulfillment_source_profiles '
                'ORDER BY id').fetchall()
            report = self_check(conn)
        finally:
            conn.close()
        self.assertEqual(len(rows), 4)
        self.assertTrue(report['ok'], report['issues'])
        self.assertIn('service_order.acceptance', [row[0] for row in rows])

    def test_migrate_is_idempotent(self):
        self.assertTrue(seed_mod.migrate(self.db_path))
        self.assertTrue(seed_mod.migrate(self.db_path))
        conn = sqlite3.connect(str(self.db_path))
        try:
            count = conn.execute(
                'SELECT COUNT(*) FROM fulfillment_source_profiles').fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 4)

    def test_rollback_removes_seeds(self):
        self.assertTrue(seed_mod.migrate(self.db_path))
        self.assertTrue(seed_mod.rollback(self.db_path))
        conn = sqlite3.connect(str(self.db_path))
        try:
            count = conn.execute(
                'SELECT COUNT(*) FROM fulfillment_source_profiles').fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 0)


class TestEnumMigration(unittest.TestCase):
    """M4：fulfillment_* 枚举注册（LINT-2 口径）。"""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / 'app.db'
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(ENUM_DDL)
        conn.close()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_register_and_verify(self):
        self.assertTrue(enum_mod.migrate(self.db_path))
        self.assertTrue(enum_mod.verify(self.db_path))
        conn = sqlite3.connect(str(self.db_path))
        try:
            types = conn.execute(
                'SELECT id FROM enum_types ORDER BY id').fetchall()
            values = conn.execute(
                "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='fulfillment_direction'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(len(types), 4)
        self.assertEqual(values, 2)

    def test_migrate_is_idempotent(self):
        self.assertTrue(enum_mod.migrate(self.db_path))
        self.assertTrue(enum_mod.migrate(self.db_path))
        conn = sqlite3.connect(str(self.db_path))
        try:
            values = conn.execute(
                'SELECT COUNT(*) FROM enum_values').fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(values, 13)

    def test_rollback_removes_enums(self):
        self.assertTrue(enum_mod.migrate(self.db_path))
        self.assertTrue(enum_mod.rollback(self.db_path))
        conn = sqlite3.connect(str(self.db_path))
        try:
            types = conn.execute('SELECT COUNT(*) FROM enum_types').fetchone()[0]
            values = conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0]
        finally:
            conn.close()
        self.assertEqual((types, values), (0, 0))


if __name__ == '__main__':
    unittest.main()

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
