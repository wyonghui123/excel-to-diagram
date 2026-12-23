# -*- coding: utf-8 -*-
"""战略合同域迁移契约测试（v438 / v439 / v440 / v441 / v443 / v444）。

在 tmp SQLite 上空库重放迁移，校验：
  - v438：11 表 + 56 索引落地，部分唯一索引保留 WHERE 子句，可重复执行；
  - v439：运营合同挂接列 + 索引落地，可重复执行；
  - v440：16 组枚举 / 7 个合同类型种子落地，可重复执行，回滚可清理；
  - v441：编号序列 + 类型绑号 + 52 权限 + 父菜单 & 5 入口落地，可重复执行；
  - v443：contract_sync_status 补 out_of_sync 枚举，可重复执行；
  - v444：7 个布尔列统一 is_ 前缀（LINT-6），可重复执行，回滚可还原。

ALLOW_RAW_SQL：本文件是迁移契约测试，必须在 tmp 空库上直接重放 DDL 与最小种子行，
Factory 面向既有业务库，不适用于迁移回放场景。
"""

import os
import sqlite3
import sys

import pytest

pytestmark = pytest.mark.unit

PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.migrations import (  # noqa: E402
    v438__strategic_contract_core as v438,
)
from meta.migrations import (  # noqa: E402
    v439__strategic_contract_links as v439,
)
from meta.migrations import (  # noqa: E402
    v440__strategic_contract_seed as v440,
)
from meta.migrations import (  # noqa: E402
    v441__strategic_contract_config as v441,
)
from meta.migrations import (  # noqa: E402
    v443__contract_link_out_of_sync_enum as v443,
)
from meta.migrations import (  # noqa: E402
    v444__strategic_contract_rename_boolean_columns as v444,
)

MINIMAL_SCHEMA = """
CREATE TABLE sales_contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT);
CREATE TABLE purchase_contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT);
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    mutability TEXT,
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT,
    code TEXT,
    name TEXT,
    name_en TEXT,
    sort_order INTEGER,
    is_active INTEGER,
    is_system INTEGER,
    created_at DATETIME
);
CREATE TABLE contract_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT,
    allow_release INTEGER,
    requires_signature INTEGER,
    default_template_id INTEGER,
    approval_route_id INTEGER,
    required_clause_codes TEXT,
    renewal_remind_days INTEGER,
    auto_renew INTEGER,
    renewal_term_months INTEGER,
    obligation_enabled INTEGER,
    retention_years INTEGER,
    status TEXT,
    tenant_id INTEGER,
    created_at DATETIME,
    UNIQUE (tenant_id, code)
);
"""


def _scalar(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def test_v438_creates_tables_indexes_and_partial_index(tmp_path):
    db = tmp_path / 'architecture.db'
    assert v438.migrate(db) is True
    assert v438.verify(db) is True

    conn = sqlite3.connect(str(db))
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert set(v438.TABLES) <= tables
        assert _scalar(conn, "SELECT count(*) FROM sqlite_master "
                             "WHERE type='index' AND name IN (%s)"
                             % ','.join('?' * len(v438.INDEX_NAMES)),
                       v438.INDEX_NAMES) == len(v438.INDEX_NAMES)
        sql = _scalar(conn, "SELECT sql FROM sqlite_master WHERE name=?",
                      ('uq_contract_external_ref',))
        assert 'WHERE external_ref is not null' in sql
        sql = _scalar(conn, "SELECT sql FROM sqlite_master WHERE name=?",
                      ('uq_contract_version_published',))
        assert "WHERE status = 'published'" in sql
    finally:
        conn.close()

    assert v438.migrate(db) is True
    assert v438.verify(db) is True


def test_v439_adds_links_idempotently(tmp_path):
    db = tmp_path / 'architecture.db'
    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(MINIMAL_SCHEMA)
        conn.commit()
    finally:
        conn.close()

    assert v439.migrate(db) is True
    assert v439.verify(db) is True
    assert v439.migrate(db) is True
    assert v439.verify(db) is True

    conn = sqlite3.connect(str(db))
    try:
        for table, column, index in v439.COLUMNS:
            cols = [row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table)]
            assert column in cols
            assert _scalar(conn, "SELECT count(*) FROM sqlite_master "
                                 "WHERE type='index' AND name=?", (index,)) == 1
    finally:
        conn.close()


def test_v440_seeds_enums_and_contract_types(tmp_path):
    db = tmp_path / 'architecture.db'
    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(MINIMAL_SCHEMA)
        conn.commit()
    finally:
        conn.close()

    assert v440.migrate(db) is True
    assert v440.verify(db) is True

    conn = sqlite3.connect(str(db))
    try:
        assert _scalar(conn, 'SELECT count(*) FROM contract_types WHERE tenant_id=1') == 7
        assert _scalar(conn, 'SELECT count(*) FROM enum_types') == len(v440.ENUM_SEEDS)
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM contract_types WHERE tenant_id=1')}
        assert codes == {'sales', 'purchase', 'service_frame', 'nda',
                         'cooperation', 'lease', 'labor'}
    finally:
        conn.close()

    assert v440.migrate(db) is True
    assert v440.verify(db) is True

    assert v440.downgrade(db) is True
    conn = sqlite3.connect(str(db))
    try:
        assert _scalar(conn, 'SELECT count(*) FROM contract_types') == 0
        assert _scalar(conn, 'SELECT count(*) FROM enum_types') == 0
        assert _scalar(conn, 'SELECT count(*) FROM enum_values') == 0
    finally:
        conn.close()


V441_SCHEMA = """
CREATE TABLE contract_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    tenant_id INTEGER,
    UNIQUE (tenant_id, code)
);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT,
    description TEXT,
    created_at DATETIME
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    name TEXT,
    resource_type TEXT,
    action TEXT
);
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    is_active INTEGER DEFAULT 1
);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    permission_id INTEGER NOT NULL,
    granted INTEGER DEFAULT 1,
    created_at DATETIME
);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE NOT NULL,
    menu_name TEXT,
    menu_path TEXT DEFAULT '',
    page_type TEXT DEFAULT 'object_list',
    object_types TEXT DEFAULT '[]',
    primary_object_type TEXT DEFAULT '',
    bo_bindings TEXT DEFAULT '[]',
    required_permissions TEXT DEFAULT '[]',
    parent_menu TEXT DEFAULT '',
    icon TEXT DEFAULT '',
    color TEXT DEFAULT '',
    description TEXT DEFAULT '',
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    show_in_sidebar INTEGER DEFAULT 1,
    auto_generated INTEGER DEFAULT 0
);
CREATE TABLE menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE NOT NULL,
    menu_name TEXT,
    menu_path TEXT,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    parent_menu TEXT,
    icon TEXT,
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    data_permission_hint TEXT
);
"""


def test_v441_configures_sequence_permissions_and_menus(tmp_path):
    db = tmp_path / 'architecture.db'
    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(V441_SCHEMA)
        for code in v441.TYPE_CODES:
            conn.execute(
                'INSERT INTO contract_types (code, name, tenant_id) '
                "VALUES (?, ?, 1)", (code, code))
        conn.execute(
            "INSERT INTO permission_sets (code, is_active) VALUES ('admin', 1)")
        conn.commit()
    finally:
        conn.close()

    assert v441.migrate(db) is True
    assert v441.verify(db) is True

    conn = sqlite3.connect(str(db))
    try:
        seq_id = _scalar(conn, 'SELECT id FROM number_sequences WHERE code=?',
                         (v441.SEQUENCE[0],))
        assert _scalar(conn, 'SELECT count(*) FROM contract_types '
                             'WHERE tenant_id=1 AND number_sequence_id=?',
                       (seq_id,)) == len(v441.TYPE_CODES)
        assert _scalar(conn, 'SELECT count(*) FROM permissions') == len(v441.PERMISSIONS)
        assert _scalar(conn, 'SELECT count(*) FROM permission_set_permissions') == len(
            v441.PERMISSIONS)
        assert _scalar(conn, "SELECT count(*) FROM menus WHERE menu_code=?",
                       (v441.SCOPE_ROOT,)) == 1
        assert _scalar(conn, "SELECT count(*) FROM menus WHERE parent_menu=?",
                       (v441.SCOPE_ROOT,)) == len(v441.MENUS)
        assert _scalar(conn, "SELECT count(*) FROM menu_permissions WHERE parent_menu=?",
                       (v441.SCOPE_ROOT,)) == len(v441.MENUS)
    finally:
        conn.close()

    assert v441.migrate(db) is True
    assert v441.verify(db) is True

    assert v441.downgrade(db) is True
    conn = sqlite3.connect(str(db))
    try:
        assert _scalar(conn, 'SELECT status FROM number_sequences WHERE code=?',
                       (v441.SEQUENCE[0],)) == 'inactive'
        assert _scalar(conn, 'SELECT count(*) FROM contract_types '
                             'WHERE number_sequence_id IS NOT NULL') == 0
        assert _scalar(conn, 'SELECT count(*) FROM menus WHERE is_active=1') == 0
    finally:
        conn.close()


def test_v443_adds_out_of_sync_enum_idempotently(tmp_path):
    db = tmp_path / 'architecture.db'
    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(MINIMAL_SCHEMA)
        conn.execute(
            "INSERT INTO enum_types (id, name) VALUES ('contract_sync_status', '合同同步状态')")
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
            "sort_order, is_active, is_system) VALUES (?, ?, ?, ?, ?, 1, 0)",
            ('contract_sync_status', 'synced', '已同步', 'Synced', 3))
        conn.commit()
    finally:
        conn.close()

    assert v443.migrate(db) is True
    assert v443.verify(db) is True

    conn = sqlite3.connect(str(db))
    try:
        row = conn.execute(
            'SELECT name, name_en, sort_order, is_active FROM enum_values '
            'WHERE enum_type_id=? AND code=?',
            ('contract_sync_status', 'out_of_sync')).fetchone()
        assert row == ('待重新下发', 'Out Of Sync', 4, 1)
    finally:
        conn.close()

    # 幂等：重复执行不新增行，也不改变排序
    assert v443.migrate(db) is True
    assert v443.verify(db) is True
    conn = sqlite3.connect(str(db))
    try:
        assert _scalar(conn, 'SELECT count(*) FROM enum_values '
                             'WHERE enum_type_id=? AND code=?',
                       ('contract_sync_status', 'out_of_sync')) == 1
    finally:
        conn.close()


V444_SCHEMA = """
CREATE TABLE contract_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    allow_release INTEGER DEFAULT 0,
    requires_signature INTEGER DEFAULT 1,
    auto_renew INTEGER DEFAULT 0,
    obligation_enabled INTEGER DEFAULT 0
);
CREATE TABLE contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signature_required INTEGER DEFAULT 1
);
CREATE TABLE contract_clauses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mandatory INTEGER DEFAULT 0
);
CREATE TABLE contract_template_clauses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    required INTEGER DEFAULT 0
);
"""


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def test_v444_renames_boolean_columns_to_is_prefix(tmp_path):
    db = tmp_path / 'architecture.db'
    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(V444_SCHEMA)
        conn.commit()
    finally:
        conn.close()

    assert v444.migrate(db) is True
    assert v444.verify(db) is True

    conn = sqlite3.connect(str(db))
    try:
        for table, old_column, new_column in v444.COLUMNS:
            cols = _columns(conn, table)
            assert new_column in cols
            assert old_column not in cols
    finally:
        conn.close()

    assert v444.migrate(db) is True
    assert v444.verify(db) is True

    assert v444.downgrade(db) is True
    conn = sqlite3.connect(str(db))
    try:
        for table, old_column, new_column in v444.COLUMNS:
            cols = _columns(conn, table)
            assert old_column in cols
            assert new_column not in cols
    finally:
        conn.close()

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
