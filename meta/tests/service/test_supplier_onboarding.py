# -*- coding: utf-8 -*-
"""供应商准入单 P1 测试（FR-P1-01 / FR-P1-08）。

覆盖：
  ① 创建：编号规则 SUPONB-YYYYMM-NNNNNN、草稿状态、类型；
  ② submit：registered / prospective 可提交，exited 拒绝；
  ③ reject：原因必填，落 rejected；
  ④ approve：强制资质缺失阻断（单据保持 submitted），补齐后通过并推进到 qualified；
  ⑤ require_approved_for_qualify：未通过准入单阻断手工 qualify；
  ⑥ reapply：自动建 readmit 草稿单；存在 active 黑名单时拒绝。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import re  # noqa: E402

import pytest  # noqa: E402

from meta.services.supplier_lifecycle_service import (  # noqa: E402
    ERROR_BLACKLISTED,
    ERROR_ONBOARDING_REQUIRED,
    SupplierLifecycleError,
    SupplierLifecycleService,
)
from meta.services.supplier_blacklist_service import (  # noqa: E402
    SupplierBlacklistService,
)
from meta.services.supplier_onboarding_service import (  # noqa: E402
    ERROR_REASON_REQUIRED,
    ERROR_STAGE_INVALID,
    ONBOARDING_READMIT,
    STATUS_APPROVED,
    STATUS_DRAFT,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
    SupplierOnboardingError,
    SupplierOnboardingService,
)
from meta.services.supplier_qualification_service import (  # noqa: E402
    ERROR_QUALIFICATION_EXPIRED,
    SupplierQualificationError,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402


@pytest.fixture(autouse=True)
def _tenant_context():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, [
        'supplier_onboardings',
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
        ('SUP-O-%s' % name, name))
    return cursor.lastrowid


def _relation(conn, party2_id, stage='registered', status='inactive'):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) '
        "VALUES (1, ?, 'vendor', 'external', ?, ?)",
        (party2_id, status, stage))
    return cursor.lastrowid


def _type(conn, code='BIZ_LICENSE', required=1):
    cursor = conn.execute(
        'INSERT INTO supplier_qualification_types '
        '(code, name, is_required_for_qualify, reminder_days, status) '
        'VALUES (?, ?, ?, 30, ?)',
        (code, code, required, 'active'))
    return cursor.lastrowid


def _cert(conn, relation_id, type_id, valid_to='2027-12-01'):
    conn.execute(
        'INSERT INTO supplier_qualifications '
        '(party_relation_id, qualification_type_id, cert_no, valid_to, status) '
        "VALUES (?, ?, 'CERT-1', ?, 'valid')",
        (relation_id, type_id, valid_to))


def _onboarding_row(ds, onboarding_id):
    return ds.query(
        'SELECT status, submitted_by, approved_by, reject_reason '
        'FROM supplier_onboardings WHERE id = ?', [onboarding_id])[0]


def _stage_of(ds, relation_id):
    return ds.query(
        'SELECT lifecycle_stage FROM party_relations WHERE id = ?',
        [relation_id])[0]['lifecycle_stage']


# ── ① 创建 ──

def test_create_onboarding_number_and_draft(env):
    conn, ds = env
    party = _party(conn, '甲')
    relation = _relation(conn, party)

    created = SupplierOnboardingService(ds).create_onboarding(
        relation, actor='tester')
    assert created['status'] == STATUS_DRAFT
    assert re.match(r'^SUPONB-\d{6}-\d{6}$', created['onboarding_no'])
    row = _onboarding_row(ds, created['id'])
    assert row['status'] == STATUS_DRAFT


def test_create_onboarding_rejects_unknown_type(env):
    conn, ds = env
    party = _party(conn, '乙')
    relation = _relation(conn, party)

    with pytest.raises(SupplierOnboardingError):
        SupplierOnboardingService(ds).create_onboarding(
            relation, onboarding_type='unknown')


# ── ② submit ──

def test_submit_from_registered(env):
    conn, ds = env
    party = _party(conn, '丙')
    relation = _relation(conn, party, stage='registered')
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']

    result = service.submit(onboarding_id, actor='tester')
    assert result['status'] == STATUS_SUBMITTED
    assert _onboarding_row(ds, onboarding_id)['submitted_by'] == 'tester'


def test_submit_allowed_from_prospective(env):
    conn, ds = env
    party = _party(conn, '丁')
    relation = _relation(conn, party, stage='prospective')
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']

    assert service.submit(onboarding_id)['status'] == STATUS_SUBMITTED


def test_submit_rejected_from_exited(env):
    conn, ds = env
    party = _party(conn, '戊')
    relation = _relation(conn, party, stage='exited')
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']

    with pytest.raises(SupplierOnboardingError) as error:
        service.submit(onboarding_id)
    assert error.value.code == ERROR_STAGE_INVALID
    assert _onboarding_row(ds, onboarding_id)['status'] == STATUS_DRAFT


# ── ③ reject ──

def test_reject_requires_reason(env):
    conn, ds = env
    party = _party(conn, '己')
    relation = _relation(conn, party)
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']
    service.submit(onboarding_id)

    with pytest.raises(SupplierOnboardingError) as error:
        service.reject(onboarding_id)
    assert error.value.code == ERROR_REASON_REQUIRED


def test_reject_records_reason(env):
    conn, ds = env
    party = _party(conn, '庚')
    relation = _relation(conn, party)
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']
    service.submit(onboarding_id)

    result = service.reject(onboarding_id, actor='tester',
                            reject_reason='资质不全')
    assert result['status'] == STATUS_REJECTED
    assert _onboarding_row(ds, onboarding_id)['reject_reason'] == '资质不全'


# ── ④ approve ──

def test_approve_promotes_relation_to_qualified(env):
    conn, ds = env
    party = _party(conn, '辛')
    relation = _relation(conn, party, stage='registered')
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']
    service.submit(onboarding_id)

    result = service.approve(onboarding_id, actor='tester')
    assert result['lifecycle_stage'] == 'qualified'
    assert _stage_of(ds, relation) == 'qualified'
    assert _onboarding_row(ds, onboarding_id)['status'] == STATUS_APPROVED
    status = ds.query(
        'SELECT status FROM party_relations WHERE id = ?',
        [relation])[0]['status']
    assert status == 'active'


def test_approve_blocked_by_missing_required_cert(env):
    conn, ds = env
    party = _party(conn, '壬')
    relation = _relation(conn, party, stage='registered')
    _type(conn)
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']
    service.submit(onboarding_id)

    with pytest.raises(SupplierQualificationError) as error:
        service.approve(onboarding_id)
    assert error.value.code == ERROR_QUALIFICATION_EXPIRED
    assert _onboarding_row(ds, onboarding_id)['status'] == STATUS_SUBMITTED
    assert _stage_of(ds, relation) == 'registered'


def test_approve_with_valid_cert(env):
    conn, ds = env
    party = _party(conn, '癸')
    relation = _relation(conn, party, stage='registered')
    type_id = _type(conn)
    _cert(conn, relation, type_id)
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']
    service.submit(onboarding_id)

    service.approve(onboarding_id, actor='tester')
    assert _stage_of(ds, relation) == 'qualified'


def test_approve_from_prospective(env):
    conn, ds = env
    party = _party(conn, '子')
    relation = _relation(conn, party, stage='prospective')
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']
    service.submit(onboarding_id)

    service.approve(onboarding_id)
    assert _stage_of(ds, relation) == 'qualified'


# ── ⑤ require_approved_for_qualify ──

def test_manual_qualify_blocked_by_pending_onboarding(env):
    conn, ds = env
    party = _party(conn, '丑')
    relation = _relation(conn, party, stage='prospective')
    service = SupplierOnboardingService(ds)
    service.create_onboarding(relation)

    with pytest.raises(SupplierOnboardingError) as error:
        service.require_approved_for_qualify(relation)
    assert error.value.code == ERROR_ONBOARDING_REQUIRED

    with pytest.raises(SupplierLifecycleError) as lifecycle_error:
        SupplierLifecycleService(ds).qualify(relation)
    assert lifecycle_error.value.code == ERROR_ONBOARDING_REQUIRED


def test_manual_qualify_allowed_after_approved_onboarding(env):
    conn, ds = env
    party = _party(conn, '寅')
    relation = _relation(conn, party, stage='registered')
    service = SupplierOnboardingService(ds)
    onboarding_id = service.create_onboarding(relation)['id']
    service.submit(onboarding_id)
    service.approve(onboarding_id)

    # 已通过准入单，守卫放行（不再抛 ONBOARDING_REQUIRED）
    service.require_approved_for_qualify(relation)


# ── ⑥ reapply ──

def test_reapply_creates_readmit_draft(env):
    conn, ds = env
    party = _party(conn, '卯')
    relation = _relation(conn, party, stage='exited', status='inactive')

    result = SupplierLifecycleService(ds).reapply(
        relation, actor='tester', reason='整改后重新合作')
    assert result['to_stage'] == 'registered'

    latest = SupplierOnboardingService(ds).latest_for_relation(relation)
    assert latest is not None
    assert latest['onboarding_type'] == ONBOARDING_READMIT
    assert latest['status'] == STATUS_DRAFT


def test_reapply_blocked_by_active_blacklist(env):
    conn, ds = env
    party = _party(conn, '辰')
    relation = _relation(conn, party, stage='exited', status='inactive')
    SupplierBlacklistService(ds).ensure_active(
        party, reason='仍处黑名单期', effective_to='2027-01-01')

    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).reapply(
            relation, actor='tester', reason='尝试再准入')
    assert error.value.code == ERROR_BLACKLISTED
    assert _stage_of(ds, relation) == 'exited'