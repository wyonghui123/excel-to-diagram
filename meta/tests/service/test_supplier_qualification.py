# -*- coding: utf-8 -*-
"""供应商资质 P1 测试（FR-P1-02 / FR-P1-03）。

覆盖：
  ① compute_status：空有效期 / 已过期 / 提醒窗口 / 有效；
  ② required_types：只取启用且准入强制；
  ③ missing_or_expired / verify_for_qualify：缺失、过期、有效三类；
  ④ mark_expiring：过期 → expired、窗口内 → expiring；
  ⑤ 生命周期 qualify 接入：缺强制资质阻断、补齐后放行。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date  # noqa: E402

import pytest  # noqa: E402

from meta.services.supplier_lifecycle_service import (  # noqa: E402
    SupplierLifecycleError,
    SupplierLifecycleService,
)
from meta.services.supplier_qualification_service import (  # noqa: E402
    ERROR_CONCLUSION_STATE_INVALID,
    ERROR_DECISION_INVALID,
    ERROR_OVERLAP,
    ERROR_QUALIFICATION_EXPIRED,
    STATUS_EXPIRED,
    STATUS_EXPIRING,
    STATUS_VALID,
    SupplierQualificationError,
    SupplierQualificationService,
    compute_status,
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
    ], backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _party(conn, name):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        ('SUP-Q-%s' % name, name))
    return cursor.lastrowid


def _relation(conn, party2_id, stage='prospective'):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) '
        "VALUES (1, ?, 'vendor', 'external', 'inactive', ?)",
        (party2_id, stage))
    return cursor.lastrowid


def _type(conn, code='BIZ_LICENSE', required=1, reminder_days=30,
          status='active'):
    cursor = conn.execute(
        'INSERT INTO supplier_qualification_types '
        '(code, name, is_required_for_qualify, reminder_days, status) '
        'VALUES (?, ?, ?, ?, ?)',
        (code, code, required, reminder_days, status))
    return cursor.lastrowid


def _cert(conn, relation_id, type_id, valid_to=None, status='valid'):
    cursor = conn.execute(
        'INSERT INTO supplier_qualifications '
        '(party_relation_id, qualification_type_id, cert_no, valid_to, status) '
        'VALUES (?, ?, ?, ?, ?)',
        (relation_id, type_id, 'CERT-1', valid_to, status))
    return cursor.lastrowid


# ── ① compute_status ──

@pytest.mark.parametrize('valid_to, reminder_days, expected', [
    (None, 30, STATUS_VALID),
    ('2026-12-04', 30, STATUS_EXPIRED),
    ('2026-12-05', 30, STATUS_EXPIRING),
    ('2027-01-04', 30, STATUS_EXPIRING),
    ('2027-06-01', 30, STATUS_VALID),
    ('2027-01-10', 7, STATUS_VALID),
])
def test_compute_status(valid_to, reminder_days, expected):
    assert compute_status(valid_to, reminder_days, today=TODAY) == expected


def test_status_of_static_helper():
    assert SupplierQualificationService.status_of('2026-01-01') == STATUS_EXPIRED


# ── ② required_types ──

def test_required_types_filters_flags(env):
    conn, ds = env
    required = _type(conn, code='BIZ_LICENSE', required=1)
    _type(conn, code='ISO9001', required=0)
    _type(conn, code='SAFETY', required=1, status='inactive')

    codes = [row['code'] for row in
             SupplierQualificationService(ds).required_types()]
    assert codes == ['BIZ_LICENSE']
    assert required


# ── ③ missing_or_expired / verify_for_qualify ──

def test_missing_required_cert_reports_missing(env):
    conn, ds = env
    party = _party(conn, '甲')
    relation = _relation(conn, party)
    _type(conn)

    problems = SupplierQualificationService(ds).missing_or_expired(
        relation, today=TODAY)
    assert len(problems) == 1
    assert problems[0]['reason'] == 'missing'


def test_expired_cert_reports_expired(env):
    conn, ds = env
    party = _party(conn, '乙')
    relation = _relation(conn, party)
    type_id = _type(conn)
    _cert(conn, relation, type_id, valid_to='2026-12-01')

    problems = SupplierQualificationService(ds).missing_or_expired(
        relation, today=TODAY)
    assert problems[0]['reason'] == 'expired'


def test_expired_status_cert_ignored_even_if_date_future(env):
    conn, ds = env
    party = _party(conn, '丙')
    relation = _relation(conn, party)
    type_id = _type(conn)
    _cert(conn, relation, type_id, valid_to='2027-12-01', status='expired')

    problems = SupplierQualificationService(ds).missing_or_expired(
        relation, today=TODAY)
    assert problems[0]['reason'] == 'expired'


def test_valid_cert_passes(env):
    conn, ds = env
    party = _party(conn, '丁')
    relation = _relation(conn, party)
    type_id = _type(conn)
    _cert(conn, relation, type_id, valid_to='2027-12-01')

    service = SupplierQualificationService(ds)
    assert service.missing_or_expired(relation, today=TODAY) == []
    service.verify_for_qualify(relation, today=TODAY)  # 不抛异常


def test_verify_for_qualify_raises_with_code(env):
    conn, ds = env
    party = _party(conn, '戊')
    relation = _relation(conn, party)
    _type(conn)

    with pytest.raises(SupplierQualificationError) as error:
        SupplierQualificationService(ds).verify_for_qualify(
            relation, today=TODAY)
    assert error.value.code == ERROR_QUALIFICATION_EXPIRED
    assert error.value.details


# ── ④ mark_expiring ──

def test_mark_expiring_updates_statuses(env):
    conn, ds = env
    party = _party(conn, '己')
    relation = _relation(conn, party)
    type_id = _type(conn, reminder_days=30)
    expired = _cert(conn, relation, type_id, valid_to='2026-12-01')
    expiring = _cert(conn, relation, type_id, valid_to='2026-12-20')
    still_valid = _cert(conn, relation, type_id, valid_to='2027-06-01')

    result = SupplierQualificationService(ds).mark_expiring(today=TODAY)
    assert expired in result['expired_ids']
    assert expiring in result['expiring_ids']
    assert still_valid not in result['expired_ids']
    assert still_valid not in result['expiring_ids']

    statuses = {row['id']: row['status'] for row in ds.query(
        'SELECT id, status FROM supplier_qualifications')}
    assert statuses[expired] == STATUS_EXPIRED
    assert statuses[expiring] == STATUS_EXPIRING
    assert statuses[still_valid] == STATUS_VALID


# ── ⑤ 生命周期 qualify 接入 ──

def test_qualify_blocked_by_missing_required_cert(env):
    conn, ds = env
    party = _party(conn, '庚')
    relation = _relation(conn, party, stage='prospective')
    _type(conn)

    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).qualify(relation, actor='tester')
    assert error.value.code == ERROR_QUALIFICATION_EXPIRED
    stage = ds.query(
        'SELECT lifecycle_stage FROM party_relations WHERE id = ?',
        [relation])[0]['lifecycle_stage']
    assert stage == 'prospective'


def test_qualify_allowed_with_valid_cert(env):
    conn, ds = env
    party = _party(conn, '辛')
    relation = _relation(conn, party, stage='prospective')
    type_id = _type(conn)
    _cert(conn, relation, type_id, valid_to='2027-12-01')

    result = SupplierLifecycleService(ds).qualify(relation, actor='tester')
    assert result['to_stage'] == 'qualified'
    row = ds.query(
        'SELECT lifecycle_stage, status FROM party_relations WHERE id = ?',
        [relation])[0]
    assert row['lifecycle_stage'] == 'qualified'
    assert row['status'] == 'active'


# ── ⑥ 资格结论收口（B1 / D-SS-1 = A） ──

def _conclusions(ds, relation_id):
    return [dict(row) for row in ds.query(
        'SELECT * FROM supplier_qualification WHERE relation_id = ? ORDER BY id',
        [relation_id])]


def test_qualify_records_active_conclusion_with_cert_valid_to(env):
    conn, ds = env
    party = _party(conn, '壬')
    relation = _relation(conn, party, stage='prospective')
    type_id = _type(conn)
    _cert(conn, relation, type_id, valid_to='2027-12-01')

    result = SupplierLifecycleService(ds).qualify(
        relation, actor='tester', qualification_category_id=21,
        qualification_org_id=31, qualification_conditions='首单复评')

    rows = _conclusions(ds, relation)
    assert len(rows) == 1
    row = rows[0]
    assert row['status'] == 'active'
    assert row['decision'] == 'qualified'
    assert row['category_id'] == 21
    assert row['org_id'] == 31
    assert row['valid_to'] == '2027-12-01'
    assert row['valid_from'] == date.today().strftime('%Y-%m-%d')
    assert row['qualification_no'].startswith('SQ-')
    assert row['conditions'] == '首单复评'
    assert result['qualification']['id'] == row['id']


def test_qualify_rejects_not_qualified_decision(env):
    conn, ds = env
    party = _party(conn, '癸')
    relation = _relation(conn, party, stage='prospective')
    type_id = _type(conn)
    _cert(conn, relation, type_id, valid_to='2027-12-01')

    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).qualify(
            relation, actor='tester', qualification_decision='not_qualified')
    assert error.value.code == ERROR_DECISION_INVALID
    assert ds.query(
        'SELECT lifecycle_stage FROM party_relations WHERE id = ?',
        [relation])[0]['lifecycle_stage'] == 'prospective'
    assert _conclusions(ds, relation) == []


def test_record_conclusion_supersedes_old_active_same_scope(env):
    conn, ds = env
    party = _party(conn, '子')
    relation = _relation(conn, party, stage='qualified')
    service = SupplierQualificationService(ds)

    first = service.record_conclusion(
        relation, 'qualified', actor='tester', valid_from='2026-01-01',
        valid_to='2027-01-01', category_id=21, org_id=31)
    second = service.record_conclusion(
        relation, 'conditionally_qualified', actor='tester',
        valid_from='2026-12-01', valid_to='2027-12-01',
        category_id=21, org_id=31)

    rows = {row['id']: row for row in _conclusions(ds, relation)}
    assert rows[first['id']]['status'] == 'superseded'
    assert rows[first['id']]['valid_to'] == '2026-12-01'
    assert rows[first['id']]['superseded_by_id'] == second['id']
    assert rows[second['id']]['status'] == 'active'
    assert rows[second['id']]['decision'] == 'conditionally_qualified'


def test_record_conclusion_overlap_with_expired_rejected(env):
    conn, ds = env
    party = _party(conn, '丑')
    relation = _relation(conn, party, stage='qualified')
    ds.insert('supplier_qualification', {
        'qualification_no': 'SQ-OLD-1', 'relation_id': relation,
        'category_id': None, 'org_id': None, 'site_id': None,
        'decision': 'qualified', 'status': 'expired',
        'valid_from': '2026-01-01', 'valid_to': '2026-12-31',
    })

    with pytest.raises(SupplierQualificationError) as error:
        SupplierQualificationService(ds).record_conclusion(
            relation, 'qualified', actor='tester', valid_from='2026-12-01',
            valid_to='2027-12-01')
    assert error.value.code == ERROR_OVERLAP


def test_record_conclusion_overlap_with_later_active_rejected(env):
    conn, ds = env
    party = _party(conn, '寅')
    relation = _relation(conn, party, stage='qualified')
    service = SupplierQualificationService(ds)
    service.record_conclusion(
        relation, 'qualified', actor='tester', valid_from='2027-03-01',
        valid_to='2027-12-01')

    with pytest.raises(SupplierQualificationError) as error:
        service.record_conclusion(
            relation, 'qualified', actor='tester', valid_from='2027-01-01',
            valid_to='2027-06-01')
    assert error.value.code == ERROR_OVERLAP


def test_refresh_and_revoke_conclusion(env):
    conn, ds = env
    party = _party(conn, '卯')
    relation = _relation(conn, party, stage='qualified')
    service = SupplierQualificationService(ds)
    created = service.record_conclusion(
        relation, 'qualified', actor='tester', valid_from='2026-01-01',
        valid_to='2026-06-01')

    expired_ids = service.refresh_conclusion_status(today='2026-07-01')
    assert expired_ids == [created['id']]
    row = _conclusions(ds, relation)[0]
    assert row['status'] == 'expired'

    revoked = service.revoke_conclusion(
        created['id'], actor='auditor', reason='证书造假',
        revoked_by_process_id=None)
    assert revoked['status'] == 'revoked'
    assert revoked['revoked_reason'] == '证书造假'
    assert revoked['revoked_at']

    with pytest.raises(SupplierQualificationError) as error:
        service.revoke_conclusion(created['id'], actor='auditor')
    assert error.value.code == ERROR_CONCLUSION_STATE_INVALID


def test_employee_compliance_reader_sees_lifecycle_conclusion(env):
    conn, ds = env
    from meta.services.employee_compliance_service import (
        _supplier_qualification_decision)

    party = _party(conn, '辰')
    relation = _relation(conn, party, stage='prospective')
    type_id = _type(conn)
    _cert(conn, relation, type_id, valid_to='2027-12-01')
    today_text = date.today().strftime('%Y-%m-%d')

    assert _supplier_qualification_decision(
        conn, [relation], today_text) is None

    SupplierLifecycleService(ds).qualify(relation, actor='tester')
    decision = _supplier_qualification_decision(
        conn, [relation], today_text)
    assert decision is not None
    assert decision['decision'] == 'qualified'

    SupplierQualificationService(ds).refresh_conclusion_status(
        today='2027-12-02')
    assert _supplier_qualification_decision(
        conn, [relation], today_text) is None