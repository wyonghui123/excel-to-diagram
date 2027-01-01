# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件为迁移结构测试，需要构造存量 DDL 并直接断言建成后表/触发器结构
# ALLOW_SQLITE_SYNTAX: 触发器 RAISE(ABORT) DDL 由兼容连接翻译为 PG 触发器
"""v464 迁移测试：审计表不可篡改、权限播种、末四位列幂等补齐。"""
import os
import sqlite3
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.migrations import _migration_schema as _ms  # noqa: E402
from meta.migrations.v464__access_audit_log import (  # noqa: E402
    MIGRATION_NAME, PERMISSIONS, migrate_conn, rollback_conn, verify_conn,
)
from meta.tests import test_db_support as _tds  # noqa: E402


def _bootstrap(conn):
    conn.executescript(
        """
        CREATE TABLE permissions (
            id INTEGER PRIMARY KEY,
            code TEXT UNIQUE,
            name TEXT,
            resource_type TEXT,
            action TEXT
        );
        CREATE TABLE person_identifications (id INTEGER PRIMARY KEY);
        CREATE TABLE person_bank_accounts (id INTEGER PRIMARY KEY);
        """
    )
    conn.commit()


@pytest.fixture()
def conn(tmp_path):
    c = _tds.new_compat_conn('v464.db', tmp_path=tmp_path)
    _bootstrap(c)
    return c


def test_migrate_is_idempotent(conn):
    assert migrate_conn(conn) is True
    assert migrate_conn(conn) is True  # 第二次全部 SKIP，不重复建表

    result = verify_conn(conn)
    assert result['ok'] is True, result['checks']
    assert MIGRATION_NAME == 'v464__access_audit_log'


def test_permissions_seeded(conn):
    migrate_conn(conn)
    codes = {row[0] for row in conn.execute('SELECT code FROM permissions')}
    for code, _name in PERMISSIONS:
        assert code in codes
    assert 'person_bank_account:decrypt' in codes


def test_last4_columns_added(conn):
    migrate_conn(conn)
    ident_cols = set(_ms.table_columns(conn, 'person_identifications'))
    bank_cols = set(_ms.table_columns(conn, 'person_bank_accounts'))
    assert 'id_number_last4' in ident_cols
    assert {'account_no_last4', 'iban_last4'} <= bank_cols


def test_audit_is_append_only(conn):
    migrate_conn(conn)
    conn.execute(
        "INSERT INTO access_audit_logs "
        "(tenant_id, action, object_type, purpose_code, result, created_at) "
        "VALUES (1, 'reveal', 'person_bank_account', 'payroll_processing', "
        "'success', '2026-12-07T00:00:00Z')")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE access_audit_logs SET result='denied'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute('DELETE FROM access_audit_logs')


def test_grant_token_unique(conn):
    migrate_conn(conn)
    sql = ("INSERT INTO pii_reveal_grants "
           "(tenant_id, user_id, object_type, field_name, purpose_code, "
           " token_hash, expires_at, created_at) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    args = (1, 9, 'person_document', 'document_no', 'background_check',
            'hash-1', '2026-12-07T00:05:00Z', '2026-12-07T00:00:00Z')
    conn.execute(sql, args)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, args)


def test_rollback_keeps_audit_tables(conn):
    migrate_conn(conn)
    assert rollback_conn(conn) is True
    assert verify_conn(conn)['ok'] is True
