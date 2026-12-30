# -*- coding: utf-8 -*-
"""SASS B2 自然人联系方式单一真源（D-SS-2）测试。

覆盖：
  1. contact 保存 → 单向同步 person_contacts（自然人 / 已存在主记录更新 / is_verified 重置）；
  2. 组织联系人不同步；
  3. 三读路径一致：自助档案、外部人员邮箱、contact 同步均以 person_contacts 为准；
  4. v715 回填迁移幂等（person_profiles → person_contacts，不覆盖已有记录）。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


from meta.migrations import v715__person_contact_backfill as backfill  # noqa: E402
from meta.services import compliance_record_service  # noqa: E402
from meta.services import employee_self_service_service as self_service  # noqa: E402
from meta.services import external_worker_account_service as external  # noqa: E402
from meta.services.contact_service import (  # noqa: E402
    ContactService,
    sync_person_contact,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402

TODAY = date.today().isoformat()


def _new_env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, [
        'person_contacts',
        'person_profiles',
        'users',
        'employees',
        'assignment',
        'dependents',
        'person_identifications',
        'qualification_holdings',
    ], backend='sqlite')
    return conn


@pytest.fixture()
def env():
    conn = _new_env()
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _party(conn, party_type='person', name='自然人'):
    cursor = conn.execute(
        'INSERT INTO parties (code, name, party_type, status, source) '
        "VALUES (?, ?, ?, 'active', 'crm')",
        ('PC-%s-%s' % (party_type, name), name, party_type))
    return cursor.lastrowid


def _relation(conn, party_id):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status) '
        "VALUES (1, ?, 'customer', 'external', 'active')",
        (party_id,))
    return cursor.lastrowid


def _contacts(conn, party_id):
    return conn.execute(
        'SELECT id, contact_type, value, is_primary, is_verified, '
        'effective_start_date FROM person_contacts WHERE person_id = ? '
        'ORDER BY contact_type',
        (party_id,)).fetchall()


# ── 1. contact 保存 → 单向同步 ──

def test_create_contact_syncs_primary_person_contact(env):
    conn, ds = env
    party_id = _party(conn)
    relation_id = _relation(conn, party_id)
    result = ContactService(ds).create_contact({
        'party_relation_id': relation_id,
        'party_id': party_id,
        'name': '张三',
        'mobile': '13800001111',
        'email': 'zhangsan@example.com',
        'is_primary': 1,
        'status': 'active',
    })
    rows = {row['contact_type']: row for row in _contacts(conn, party_id)}
    assert set(rows) == {'mobile', 'email'}
    assert rows['mobile']['value'] == '13800001111'
    assert rows['email']['value'] == 'zhangsan@example.com'
    for row in rows.values():
        assert row['is_primary'] == 1
        assert row['is_verified'] == 0
        assert row['effective_start_date'] == TODAY
    assert result['id']


def test_resave_updates_primary_and_resets_verified(env):
    conn, ds = env
    party_id = _party(conn)
    relation_id = _relation(conn, party_id)
    service = ContactService(ds)
    created = service.create_contact({
        'party_relation_id': relation_id,
        'party_id': party_id,
        'name': '李四',
        'mobile': '13800002222',
        'email': 'lisi@example.com',
        'is_primary': 1,
        'status': 'active',
    })
    conn.execute(
        "UPDATE person_contacts SET is_verified = 1, "
        "effective_start_date = '2020-01-01' WHERE person_id = ?",
        (party_id,))
    conn.commit()
    mobile_id = conn.execute(
        "SELECT id FROM person_contacts WHERE person_id = ? "
        "AND contact_type = 'mobile'", (party_id,)).fetchone()[0]

    ds.update('contacts', created['id'], {'mobile': '13900003333'})
    synced = sync_person_contact(ds, created['id'], today='2026-12-29')
    assert synced['mobile']['action'] == 'updated'
    rows = {row['contact_type']: row for row in _contacts(conn, party_id)}
    assert len(rows) == 2  # 不新增重复主记录
    assert rows['mobile']['id'] == mobile_id
    assert rows['mobile']['value'] == '13900003333'
    assert rows['mobile']['is_verified'] == 0
    assert rows['mobile']['effective_start_date'] == '2026-12-29'
    # 未变更的 email 不在本次同步范围内，保持原值
    assert rows['email']['value'] == 'lisi@example.com'


def test_org_contact_not_synced(env):
    conn, ds = env
    party_id = _party(conn, party_type='organization', name='某公司')
    relation_id = _relation(conn, party_id)
    ContactService(ds).create_contact({
        'party_relation_id': relation_id,
        'party_id': party_id,
        'name': '王经理',
        'mobile': '13800004444',
        'email': 'org@example.com',
        'is_primary': 1,
        'status': 'active',
    })
    assert _contacts(conn, party_id) == []


# ── 2. 三读路径一致 ──

def _seed_self_service(conn, party_id):
    conn.execute(
        'INSERT INTO person_profiles (id, party_id, mobile, email) '
        "VALUES (11, ?, '13800009999', 'legacy@example.com')", (party_id,))
    conn.execute(
        'INSERT INTO users (id, username, email, display_name, party_id) '
        "VALUES (1, 'u1', 'u1@example.com', '张三', ?)", (party_id,))
    conn.execute(
        'INSERT INTO employees (id, employee_no, name, person_profile_id, '
        "org_id, status, hire_date) VALUES (5, 'E001', '张三', 11, 9, "
        "'active', '2024-01-01')")
    conn.execute(
        'INSERT INTO assignment (id, employment_id, org_unit_id, is_primary, '
        "status, effective_start_date) VALUES (7, 5, 9, 1, 'active', "
        "'2024-01-01')")


def test_three_read_paths_consistent(env, monkeypatch):
    conn, ds = env
    party_id = _party(conn)
    relation_id = _relation(conn, party_id)
    _seed_self_service(conn, party_id)
    monkeypatch.setattr(
        compliance_record_service, 'compliance_overview',
        lambda *args, **kwargs: {})

    ContactService(ds).create_contact({
        'party_relation_id': relation_id,
        'party_id': party_id,
        'name': '张三',
        'mobile': '13900005555',
        'email': 'sync@example.com',
        'is_primary': 1,
        'status': 'active',
    })
    # 1) 自助档案：读 person_contacts，忽略 person_profiles 旧列
    ctx = self_service.resolve_self_context(conn, 1)
    snapshot = self_service.profile_snapshot(conn, ctx)
    assert snapshot['profile']['mobile'] == '13900005555'
    assert snapshot['profile']['email'] == 'sync@example.com'
    # 2) 外部人员邮箱：读 person_contacts，忽略旧列 legacy@example.com
    assert external._person_email(ds, party_id) == 'sync@example.com'

    # 3) 回填后仍一致：person_profiles 旧列不覆盖已同步的主记录
    _seed_profile_legacy(conn, party_id=201, mobile='13800007777',
                         email='legacy2@example.com')
    backfill.migrate_conn(conn)
    assert external._person_email(ds, 201) == 'legacy2@example.com'


def _seed_profile_legacy(conn, party_id, mobile, email):
    conn.execute(
        'INSERT INTO person_profiles (party_id, mobile, email) '
        'VALUES (?, ?, ?)', (party_id, mobile, email))


# ── 3. v715 回填迁移幂等 ──

def test_backfill_migration_idempotent(env):
    conn, ds = env
    _seed_profile_legacy(
        conn, 301, '13600006666', 'backfill@example.com')
    backfill.migrate_conn(conn)
    rows = _contacts(conn, 301)
    assert {row['contact_type'] for row in rows} == {'mobile', 'email'}
    for row in rows:
        assert row['is_primary'] == 1
        assert row['is_verified'] == 0
        assert row['effective_start_date']
    assert external._person_email(ds, 301) == 'backfill@example.com'

    # 二次执行不新增行（NOT EXISTS 幂等）
    conn.execute(
        "INSERT INTO person_profiles (party_id, mobile, email) "
        "VALUES (302, NULL, '  ')")
    before = conn.execute(
        'SELECT COUNT(*) FROM person_contacts').fetchone()[0]
    backfill.migrate_conn(conn)
    after = conn.execute(
        'SELECT COUNT(*) FROM person_contacts').fetchone()[0]
    assert after == before
    assert _contacts(conn, 302) == []


def test_backfill_keeps_existing_contact_per_type(env):
    conn, ds = env
    _seed_profile_legacy(conn, 401, '13500008888', 'profile@example.com')
    backfill.migrate_conn(conn)
    # 人工把 email 改成手工维护值后重新回填，不改写既有记录
    conn.execute(
        "UPDATE person_contacts SET value = 'manual@example.com' "
        "WHERE person_id = 401 AND contact_type = 'email'")
    backfill.migrate_conn(conn)
    rows = {row['contact_type']: row['value'] for row in _contacts(conn, 401)}
    assert len(_contacts(conn, 401)) == 2
    assert rows['email'] == 'manual@example.com'
    assert rows['mobile'] == '13500008888'
