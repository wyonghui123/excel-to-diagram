# -*- coding: utf-8 -*-
"""供应商生命周期定时作业与「待复评」派生判定（FR-P1-03 / FR-P1-07）。

覆盖：
  ① run_qualification_expiry：过期 → expired、提醒窗口 → expiring，并产出
     reminders（含 days_left）；
  ② run_blacklist_expiry：到期 → expired 并级联关系 exited；
  ③ 两个作业已注册到运维调度器 DEFAULT_JOBS（code/handler/cron 对齐）；
  ④ reassessment_required：仅强制资质**过期**才置待复评（缺失不算）。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date  # noqa: E402

import pytest  # noqa: E402

from meta.jobs import supplier_lifecycle_jobs as jobs  # noqa: E402
from meta.services.supplier_blacklist_service import (  # noqa: E402
    STATUS_EXPIRED,
    SupplierBlacklistService,
)
from meta.services.supplier_qualification_service import (  # noqa: E402
    SupplierQualificationService,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402

TODAY = date(2026, 12, 5)


@pytest.fixture(autouse=True)
def _tenant_context():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, [
        'supplier_qualification_types',
        'supplier_qualifications',
        'supplier_blacklists',
    ], backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _party(conn, name):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        ('SUP-J-%s' % name, name))
    return cursor.lastrowid


def _relation(conn, party2_id, stage='qualified', valid_from=None,
              valid_to=None):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, lifecycle_stage, '
        ' temporary_valid_from, temporary_valid_to) '
        "VALUES (1, ?, 'vendor', 'external', 'active', ?, ?, ?)",
        (party2_id, stage, valid_from, valid_to))
    return cursor.lastrowid


def _stage_and_validity(ds, relation_id):
    return ds.query(
        'SELECT lifecycle_stage, temporary_valid_from, temporary_valid_to '
        'FROM party_relations WHERE id = ?', [relation_id])[0]


def _type(conn, code):
    cursor = conn.execute(
        'INSERT INTO supplier_qualification_types '
        "(code, name, is_required_for_qualify, reminder_days, status) "
        "VALUES (?, ?, 1, 30, 'active')", (code, code))
    return cursor.lastrowid


def _cert(conn, relation_id, type_id, valid_to):
    cursor = conn.execute(
        'INSERT INTO supplier_qualifications '
        '(party_relation_id, qualification_type_id, cert_no, valid_to, status) '
        "VALUES (?, ?, ?, ?, 'valid')",
        (relation_id, type_id, 'CERT-%s' % type_id, valid_to))
    return cursor.lastrowid


def _status(ds, cert_id):
    return ds.query(
        'SELECT status FROM supplier_qualifications WHERE id = ?',
        [cert_id])[0]['status']


# ── ① 资质到期作业 ──

def test_qualification_expiry_marks_status_and_returns_reminders(env):
    conn, ds = env
    party = _party(conn, '甲')
    relation = _relation(conn, party)
    expired_type = _type(conn, 'BIZ_LICENSE')
    expiring_type = _type(conn, 'ISO9001')
    valid_type = _type(conn, 'BANK_ACCOUNT')
    expired_id = _cert(conn, relation, expired_type, '2026-12-01')
    expiring_id = _cert(conn, relation, expiring_type, '2027-01-04')
    valid_id = _cert(conn, relation, valid_type, '2027-06-01')

    result = jobs.run_qualification_expiry(TODAY, data_source=ds)

    assert result['expired_ids'] == [expired_id]
    assert result['expiring_ids'] == [expiring_id]
    assert result['expired'] == 1 and result['expiring'] == 1
    assert _status(ds, expired_id) == 'expired'
    assert _status(ds, expiring_id) == 'expiring'
    assert _status(ds, valid_id) == 'valid'
    reminder = result['reminders'][0]
    assert reminder['qualification_id'] == expiring_id
    assert reminder['type_code'] == 'ISO9001'
    assert reminder['days_left'] == 30


def test_qualification_expiry_is_idempotent(env):
    conn, ds = env
    relation = _relation(conn, _party(conn, '乙'))
    cert_id = _cert(conn, relation, _type(conn, 'BIZ_LICENSE'), '2026-12-01')

    jobs.run_qualification_expiry(TODAY, data_source=ds)
    second = jobs.run_qualification_expiry(TODAY, data_source=ds)

    assert second['expired_ids'] == []
    assert _status(ds, cert_id) == 'expired'


# ── ② 黑名单到期作业 ──

def test_blacklist_expiry_releases_and_cascades_exit(env):
    conn, ds = env
    party = _party(conn, '丙')
    relation = _relation(conn, party, stage='blacklisted')
    blacklist_id = SupplierBlacklistService(ds).ensure_active(
        party, relation_id=relation, reason='到期拉黑',
        effective_to='2026-12-01')

    result = jobs.run_blacklist_expiry(TODAY, data_source=ds)

    assert blacklist_id in result['expired_ids']
    assert relation in result['exited_relation_ids']
    row = ds.query('SELECT status FROM supplier_blacklists WHERE id = ?',
                   [blacklist_id])[0]
    assert row['status'] == STATUS_EXPIRED
    stage = ds.query('SELECT lifecycle_stage FROM party_relations WHERE id = ?',
                     [relation])[0]['lifecycle_stage']
    assert stage == 'exited'


# ── ②' 临时供应商到期作业（FR-P2-03）──

def _temporary(conn, name, valid_to, valid_from='2026-11-01'):
    return _relation(conn, _party(conn, name), stage='temporary',
                     valid_from=valid_from, valid_to=valid_to)


def test_temporary_expiry_falls_back_and_clears_validity(env):
    conn, ds = env
    relation = _temporary(conn, '戊', '2026-12-01')

    result = jobs.run_temporary_expiry(TODAY, data_source=ds)

    assert result['expired'] == 1
    row = _stage_and_validity(ds, relation)
    assert row['lifecycle_stage'] == 'prospective'
    assert row['temporary_valid_from'] is None
    assert row['temporary_valid_to'] is None


def test_temporary_expiry_emits_reminders_within_window(env):
    conn, ds = env
    expiring = _temporary(conn, '己', '2026-12-10')
    later = _temporary(conn, '庚', '2027-06-01')

    result = jobs.run_temporary_expiry(TODAY, data_source=ds)

    assert result['expired'] == 0 and result['expiring'] == 1
    assert [item['id'] for item in result['reminders']] == [expiring]
    assert _stage_and_validity(ds, expiring)['lifecycle_stage'] == 'temporary'
    assert _stage_and_validity(ds, later)['lifecycle_stage'] == 'temporary'


def test_temporary_expiry_is_idempotent(env):
    conn, ds = env
    relation = _temporary(conn, '辛', '2026-12-01')

    jobs.run_temporary_expiry(TODAY, data_source=ds)
    second = jobs.run_temporary_expiry(TODAY, data_source=ds)

    assert second['expired'] == 0
    assert _stage_and_validity(ds, relation)['lifecycle_stage'] == 'prospective'


# ── ③ 调度器注册 ──

@pytest.mark.unit
def test_supplier_jobs_registered_in_maintenance_scheduler():
    from meta.core.maintenance_scheduler import DEFAULT_JOBS

    by_code = {job['code']: job for job in DEFAULT_JOBS}
    expected = {
        'supplier_qualification_expiry': '10 5 * * *',
        'supplier_blacklist_expiry': '20 5 * * *',
        'supplier_temporary_expiry': '30 5 * * *',
    }
    for code, cron in expected.items():
        job = by_code[code]
        assert job['handler'] == code
        assert job['schedule'] == cron
        assert job['trigger_mode'] == 'cron'
        assert job['enabled'] is True


# ── ④ 待复评派生判定 ──

def test_reassessment_required_only_for_expired(env):
    conn, ds = env
    relation = _relation(conn, _party(conn, '丁'))
    type_id = _type(conn, 'BIZ_LICENSE')
    service = SupplierQualificationService(ds)

    assert service.reassessment_required(relation, today=TODAY) is False  # 缺失

    _cert(conn, relation, type_id, '2026-12-01')
    assert service.reassessment_required(relation, today=TODAY) is True   # 过期

    conn.execute('UPDATE supplier_qualifications SET valid_to = ?',
                 ('2027-06-01',))
    assert service.reassessment_required(relation, today=TODAY) is False  # 有效