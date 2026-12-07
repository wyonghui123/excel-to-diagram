# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件为迁移结构测试，需要构造存量 DDL 并直接断言建成后表/触发器结构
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

from meta.migrations.v464__access_audit_log import (  # noqa: E402
    MIGRATION_NAME, PERMISSIONS, migrate, rollback, verify,
)


def _bootstrap(db_path):
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE,
                name TEXT,
                resource_type TEXT,
                action TEXT
            );
            CREATE TABLE person_identifications (id INTEGER PRIMARY KEY AUTOINCREMENT);
            CREATE TABLE person_bank_accounts (id INTEGER PRIMARY KEY AUTOINCREMENT);
            """
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def db(tmp_path):
    path = str(tmp_path / 'v464.db')
    _bootstrap(path)
    return path


def test_migrate_is_idempotent(db):
    assert migrate(db) is True
    assert migrate(db) is True  # 第二次全部 SKIP，不重复建表

    result = verify(db)
    assert result['ok'] is True, result['checks']
    assert MIGRATION_NAME == 'v464__access_audit_log'


def test_permissions_seeded(db):
    migrate(db)
    conn = sqlite3.connect(db)
    try:
        codes = {row[0] for row in conn.execute('SELECT code FROM permissions')}
    finally:
        conn.close()
    for code, _name in PERMISSIONS:
        assert code in codes
    assert 'person_bank_account:decrypt' in codes


def test_last4_columns_added(db):
    migrate(db)
    conn = sqlite3.connect(db)
    try:
        ident_cols = {r[1] for r in conn.execute(
            'PRAGMA table_info(person_identifications)')}
        bank_cols = {r[1] for r in conn.execute(
            'PRAGMA table_info(person_bank_accounts)')}
    finally:
        conn.close()
    assert 'id_number_last4' in ident_cols
    assert {'account_no_last4', 'iban_last4'} <= bank_cols


def test_audit_is_append_only(db):
    migrate(db)
    conn = sqlite3.connect(db)
    try:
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
    finally:
        conn.rollback()
        conn.close()


def test_grant_token_unique(db):
    migrate(db)
    conn = sqlite3.connect(db)
    try:
        sql = ("INSERT INTO pii_reveal_grants "
               "(tenant_id, user_id, object_type, field_name, purpose_code, "
               " token_hash, expires_at, created_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
        args = (1, 9, 'person_document', 'document_no', 'background_check',
                'hash-1', '2026-12-07T00:05:00Z', '2026-12-07T00:00:00Z')
        conn.execute(sql, args)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, args)
    finally:
        conn.rollback()
        conn.close()


def test_rollback_keeps_audit_tables(db):
    migrate(db)
    assert rollback(db) is True
    assert verify(db)['ok'] is True