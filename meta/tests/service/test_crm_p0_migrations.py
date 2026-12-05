# -*- coding: utf-8 -*-
"""[2026-12-05] CRM P0 迁移测试：v704 联系方式回填（P0-14）。

运行: python d:\\filework\\test.py --file meta/tests/service/test_crm_p0_migrations.py
"""
# ALLOW_SQLITE_SYNTAX: 迁移回填契约用临时 SQLite 库直连验证（已登记 SQLITE_ONLY_TESTS）
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3  # noqa: E402

import pytest  # noqa: E402

from meta.migrations.v704__contact_info_backfill import migrate, verify  # noqa: E402
from meta.tests.shared import schema_subset  # noqa: E402

pytestmark = pytest.mark.unit

_TABLES = ('parties', 'person_profiles', 'party_relations', 'contacts')


def _build_db(path):
    conn = sqlite3.connect(str(path))
    schema_subset.create_tables(conn, _TABLES)
    conn.execute(
        "INSERT INTO parties (id, code, name, party_type, status, source) "
        "VALUES (1, 'ORG-SELF', '我方主体', 'organization', 'active', 'org')")
    # 有客商关系的自然人（应回填）
    conn.execute(
        "INSERT INTO parties (id, code, name, party_type, status, source) "
        "VALUES (2, 'PER-2', '张三', 'person', 'active', 'customer')")
    conn.execute(
        "INSERT INTO person_profiles (party_id, mobile, email, tenant_id) "
        "VALUES (2, '13900000000', 'zs@example.com', 1)")
    conn.execute(
        "INSERT INTO party_relations "
        "(party1_id, party2_id, role, internal_mark, status) "
        "VALUES (1, 2, 'customer', 'external', 'active')")
    # 无客商关系的自然人（应跳过，原值保留）
    conn.execute(
        "INSERT INTO parties (id, code, name, party_type, status, source) "
        "VALUES (3, 'PER-3', '李四', 'person', 'active', 'customer')")
    conn.execute(
        "INSERT INTO person_profiles (party_id, mobile, email, tenant_id) "
        "VALUES (3, '13700000000', 'ls@example.com', 1)")
    conn.commit()
    conn.close()


def test_v704_backfills_contacts_and_skips_without_relation(tmp_path):
    db = tmp_path / 'crm_mig.db'
    _build_db(db)

    assert migrate(db) is True
    assert verify(db) is True

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    rows = [dict(row) for row in conn.execute('SELECT * FROM contacts')]
    conn.close()

    assert len(rows) == 1
    contact = rows[0]
    assert contact['party_id'] == 2
    assert contact['contact_no'].startswith('CON-MIG-')
    assert contact['mobile'] == '13900000000'
    assert contact['email'] == 'zs@example.com'
    assert contact['is_primary'] == 0
    assert contact['status'] == 'active'

    # 无关系的档案保留原值，不落 contacts
    conn = sqlite3.connect(str(db))
    profile = conn.execute(
        'SELECT mobile FROM person_profiles WHERE party_id = 3').fetchone()
    conn.close()
    assert profile[0] == '13700000000'


def test_v704_is_idempotent_and_keeps_manual_edits(tmp_path):
    db = tmp_path / 'crm_mig_idempotent.db'
    _build_db(db)
    assert migrate(db) is True

    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE contacts SET name = '人工维护' WHERE party_id = 2")
    conn.commit()
    conn.close()

    assert migrate(db) is True

    conn = sqlite3.connect(str(db))
    rows = conn.execute(
        'SELECT name FROM contacts WHERE party_id = 2').fetchall()
    total = conn.execute('SELECT COUNT(*) FROM contacts').fetchone()[0]
    conn.close()

    assert total == 1
    assert rows[0][0] == '人工维护'