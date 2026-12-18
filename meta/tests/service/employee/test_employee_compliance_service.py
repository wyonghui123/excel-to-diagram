# -*- coding: utf-8 -*-
"""人员合规只读校验服务测试（HCM 资质合规 P0-2 / 人员查重 P0-4）

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §5.5 ④⑤、§6.1 伪代码、§3.6、§15.2

口径:
  · 内存 SQLite 真 SQL：资质要求生效区间、持有最新版本、法定资质验证、
    等级模型排序、查重强/弱匹配都必须用真表真 SQL 验证。
"""
import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.employee_compliance_service import (
    EmployeeComplianceError,
    can_assign,
    check_create_person_duplicate,
    external_onboarding_check,
    mobility_readiness,
    person_match_check,
    supplier_eligible,
)

_SCHEMA = """
CREATE TABLE qualification_defs (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    is_legally_required INTEGER DEFAULT 0,
    level_model TEXT,
    status TEXT DEFAULT 'active'
);
CREATE TABLE qualification_requirements (
    id INTEGER PRIMARY KEY,
    qualification_code TEXT,
    scope_type TEXT,
    scope_id INTEGER,
    is_mandatory INTEGER DEFAULT 1,
    min_level TEXT,
    is_require_valid INTEGER DEFAULT 1,
    effective_start_date TEXT,
    effective_end_date TEXT
);
CREATE TABLE qualification_holdings (
    id INTEGER PRIMARY KEY,
    holder_party_id INTEGER,
    qualification_code TEXT,
    issue_date TEXT,
    expiry_date TEXT,
    status TEXT,
    level TEXT,
    verification_status TEXT
);
CREATE TABLE parties (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    party_type TEXT,
    status TEXT
);
CREATE TABLE person_profiles (
    id INTEGER PRIMARY KEY,
    party_id INTEGER,
    email TEXT
);
CREATE TABLE person_contacts (
    id INTEGER PRIMARY KEY,
    person_id INTEGER,
    contact_type TEXT,
    value TEXT
);
CREATE TABLE person_identifications (
    id INTEGER PRIMARY KEY,
    person_id INTEGER,
    id_type TEXT,
    id_number_hash TEXT,
    issuing_country TEXT,
    issue_date TEXT,
    expiry_date TEXT,
    status TEXT
);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY,
    person_profile_id INTEGER
);
CREATE TABLE external_workers (
    id INTEGER PRIMARY KEY,
    supplier_party_id INTEGER,
    person_id INTEGER,
    engagement_id INTEGER,
    birth_date TEXT,
    start_date TEXT,
    end_date TEXT,
    status TEXT,
    classification_status TEXT,
    classification_review_date TEXT,
    is_do_not_rehire INTEGER DEFAULT 0
);
CREATE TABLE global_assignments (
    id INTEGER PRIMARY KEY,
    person_id INTEGER,
    assignment_type TEXT,
    host_employment_id INTEGER,
    host_country TEXT,
    host_position_id INTEGER,
    start_date TEXT,
    expected_end_date TEXT,
    status TEXT,
    headcount_treatment TEXT
);
CREATE TABLE assignment_packages (
    id INTEGER PRIMARY KEY,
    global_assignment_id INTEGER,
    effective_start TEXT,
    effective_end TEXT
);
CREATE TABLE engagements (
    id INTEGER PRIMARY KEY,
    supplier_party_id INTEGER,
    status TEXT,
    start_date TEXT,
    end_date TEXT
);
CREATE TABLE party_relations (
    id INTEGER PRIMARY KEY,
    party1_id INTEGER,
    party2_id INTEGER,
    role TEXT,
    status TEXT
);
CREATE TABLE do_not_rehires (
    id INTEGER PRIMARY KEY,
    person_id INTEGER,
    external_worker_id INTEGER,
    status TEXT
);
CREATE TABLE supplier_qualification (
    id INTEGER PRIMARY KEY,
    qualification_no TEXT,
    relation_id INTEGER,
    decision TEXT,
    valid_from TEXT,
    valid_to TEXT,
    status TEXT
);
"""

AS_OF = '2026-12-01'


def _connect():
    conn = _p2_mem_conn()
    conn.executescript(_SCHEMA)
    return conn


def _insert(conn, table, **values):
    columns = ', '.join(values.keys())
    placeholders = ', '.join('?' for _ in values)
    cursor = conn.execute(
        'INSERT INTO {0} ({1}) VALUES ({2})'.format(
            table, columns, placeholders), tuple(values.values()))
    return cursor.lastrowid


def _add_definition(conn, code='WELD', name='焊工证', legally_required=0,
                    level_model=None, status='active'):
    return _insert(
        conn, 'qualification_defs', code=code, name=name,
        is_legally_required=legally_required, level_model=level_model,
        status=status)


def _add_requirement(conn, code='WELD', scope_type='job', scope_id=10,
                     is_mandatory=1, min_level=None, is_require_valid=1,
                     start='2026-01-01', end=None):
    return _insert(
        conn, 'qualification_requirements', qualification_code=code,
        scope_type=scope_type, scope_id=scope_id, is_mandatory=is_mandatory,
        min_level=min_level, is_require_valid=is_require_valid,
        effective_start_date=start, effective_end_date=end)


def _add_holding(conn, person_id=100, code='WELD', issue='2026-01-01',
                 expiry='2027-01-01', status='valid', level=None,
                 verification='not_verified'):
    return _insert(
        conn, 'qualification_holdings', holder_party_id=person_id,
        qualification_code=code, issue_date=issue, expiry_date=expiry,
        status=status, level=level, verification_status=verification)


# ---------------------------------------------------------------- can_assign

def test_can_assign_allows_valid_mandatory():
    conn = _connect()
    _add_definition(conn)
    _add_requirement(conn)
    _add_holding(conn)

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result == {'allowed': True, 'reasons': []}


def test_can_assign_blocks_missing_qualification():
    conn = _connect()
    _add_definition(conn)
    _add_requirement(conn)

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is False
    assert result['reasons'][0]['code'] == 'QUALIFICATION_MISSING'
    assert result['reasons'][0]['mandatory'] is True


def test_can_assign_blocks_invalid_holding_status():
    conn = _connect()
    _add_definition(conn)
    _add_requirement(conn)
    _add_holding(conn, status='revoked')

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is False
    assert result['reasons'][0]['code'] == 'QUALIFICATION_REVOKED'


def test_can_assign_blocks_stale_expiry_when_is_require_valid():
    conn = _connect()
    _add_definition(conn)
    _add_requirement(conn, is_require_valid=1)
    _add_holding(conn, status='valid', expiry='2026-11-30')

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is False
    assert result['reasons'][0]['code'] == 'QUALIFICATION_EXPIRED'


def test_can_assign_ignores_expiry_when_not_is_require_valid():
    conn = _connect()
    _add_definition(conn)
    _add_requirement(conn, is_require_valid=0)
    _add_holding(conn, status='valid', expiry='2025-01-01')

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is True


def test_can_assign_blocks_legal_unverified():
    conn = _connect()
    _add_definition(conn, legally_required=1)
    _add_requirement(conn)
    _add_holding(conn, verification='not_verified')

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is False
    assert result['reasons'][0]['code'] == 'QUALIFICATION_LEGALLY_UNVERIFIED'


def test_can_assign_legal_verified_passes():
    conn = _connect()
    _add_definition(conn, legally_required=1)
    _add_requirement(conn)
    _add_holding(conn, verification='verified')

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is True


def test_can_assign_level_ordering():
    conn = _connect()
    _add_definition(conn, level_model='["初级", "中级", "高级"]')
    _add_requirement(conn, min_level='中级')
    _add_holding(conn, level='初级')

    low = can_assign(conn, 100, 'job', 10, AS_OF)
    assert low['allowed'] is False
    assert low['reasons'][0]['code'] == 'QUALIFICATION_LEVEL_INSUFFICIENT'

    _insert(conn, 'qualification_holdings', holder_party_id=101,
            qualification_code='WELD', issue_date='2026-01-01',
            expiry_date='2027-01-01', status='valid', level='高级',
            verification_status='not_verified')
    high = can_assign(conn, 101, 'job', 10, AS_OF)
    assert high['allowed'] is True


def test_can_assign_level_missing_blocks():
    conn = _connect()
    _add_definition(conn, level_model='["初级", "中级", "高级"]')
    _add_requirement(conn, min_level='中级')
    _add_holding(conn, level=None)

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is False
    assert result['reasons'][0]['code'] == 'QUALIFICATION_LEVEL_MISSING'


def test_can_assign_requirement_effective_window():
    conn = _connect()
    _add_definition(conn)
    _add_requirement(conn, start='2027-01-01')

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is True
    assert result['reasons'] == []


def test_can_assign_non_mandatory_not_blocking():
    conn = _connect()
    _add_definition(conn)
    _add_requirement(conn, is_mandatory=0)

    result = can_assign(conn, 100, 'job', 10, AS_OF)

    assert result['allowed'] is True
    assert result['reasons'][0]['blocking'] is False
    assert result['reasons'][0]['mandatory'] is False


# ---------------------------------------------------------- person_match_check

def _add_party(conn, party_id, code, name, party_type='person',
               status='active'):
    _insert(conn, 'parties', id=party_id, code=code, name=name,
            party_type=party_type, status=status)


def test_person_match_check_strong_identification():
    conn = _connect()
    _add_party(conn, 100, 'P100', '张三')
    _insert(conn, 'person_profiles', id=5, party_id=100, email='z@x.com')
    _insert(conn, 'person_identifications', person_id=100,
            id_type='passport', id_number_hash='HASH-A')
    _insert(conn, 'employees', id=7, person_profile_id=5)

    result = person_match_check(conn, 'passport', 'HASH-A')

    assert result['matched'] is True
    assert result['strength'] == 'strong'
    candidate = result['candidates'][0]
    assert candidate['party_id'] == 100
    assert candidate['match_on'] == ['identification']
    assert candidate['employee_ids'] == [7]


def test_person_match_check_weak_email_with_birth_date():
    conn = _connect()
    _add_party(conn, 200, 'P200', '李四')
    _insert(conn, 'person_profiles', id=6, party_id=200, email='li@x.com')
    _insert(conn, 'external_workers', id=9, person_id=200,
            birth_date='1990-05-01', status='active')

    result = person_match_check(conn, email='LI@X.COM', birth_date='1990-05-01')

    assert result['matched'] is False
    assert result['strength'] == 'weak'
    candidate = result['candidates'][0]
    assert candidate['party_name'] == '李四'
    assert candidate['external_worker_ids'] == [9]
    assert candidate['birth_date_match'] is True


def test_person_match_check_email_from_contact_table():
    conn = _connect()
    _add_party(conn, 300, 'P300', '王五')
    _insert(conn, 'person_contacts', person_id=300,
            contact_type='email', value='wang@x.com')

    result = person_match_check(conn, email='wang@x.com')

    assert result['strength'] == 'weak'
    assert result['candidates'][0]['match_on'] == ['email']


def test_person_match_check_excludes_party():
    conn = _connect()
    _add_party(conn, 200, 'P200', '李四')
    _insert(conn, 'person_profiles', id=6, party_id=200, email='li@x.com')

    result = person_match_check(conn, email='li@x.com', exclude_party_id=200)

    assert result['matched'] is False
    assert result['strength'] == 'none'
    assert result['candidates'] == []


def test_person_match_check_no_hit():
    conn = _connect()

    result = person_match_check(conn, email='nobody@x.com')

    assert result == {'matched': False, 'strength': 'none', 'candidates': []}


def test_person_match_check_requires_consistent_input():
    conn = _connect()
    with pytest.raises(EmployeeComplianceError) as exc:
        person_match_check(conn, id_type='passport')
    assert exc.value.code == 'INVALID_IDENTITY_INPUT'

    with pytest.raises(EmployeeComplianceError):
        person_match_check(conn)


# ------------------------------------------- 建人前置查重（创建链路 §3.6）

def _seed_shared_identity(conn):
    """party 100 / party 200 持有同一证件；用于建人前置查重。"""
    _add_party(conn, 100, 'P100', '张三')
    _insert(conn, 'person_profiles', id=5, party_id=100, email='z@x.com')
    _insert(conn, 'person_identifications', person_id=100,
            id_type='passport', id_number_hash='HASH-A')
    _add_party(conn, 200, 'P200', '张三重复')
    _insert(conn, 'person_profiles', id=6, party_id=200, email='z2@x.com')
    _insert(conn, 'person_identifications', person_id=200,
            id_type='passport', id_number_hash='HASH-A')


def test_create_person_duplicate_blocks_external_worker_other_party():
    conn = _connect()
    _seed_shared_identity(conn)

    result = check_create_person_duplicate(
        conn, 'external_worker', {'person_id': 200})

    assert result['code'] == 'PERSON_IDENTITY_DUPLICATE'
    assert result['party_id'] == 200
    assert result['candidates'][0]['party_id'] == 100
    assert result['candidates'][0]['strength'] == 'strong'


def test_create_person_duplicate_employee_resolves_profile():
    conn = _connect()
    _seed_shared_identity(conn)
    _insert(conn, 'employees', id=7, person_profile_id=5)

    result = check_create_person_duplicate(
        conn, 'employee', {'person_profile_id': 6})

    assert result['code'] == 'PERSON_IDENTITY_DUPLICATE'
    assert result['candidates'][0]['party_id'] == 100
    assert result['candidates'][0]['employee_ids'] == [7]


def test_create_person_duplicate_ignores_same_party():
    conn = _connect()
    _add_party(conn, 100, 'P100', '张三')
    _insert(conn, 'person_profiles', id=5, party_id=100, email='z@x.com')
    _insert(conn, 'person_identifications', person_id=100,
            id_type='passport', id_number_hash='HASH-A')

    # 排除自身后不再命中，允许为该 party 建档。
    assert check_create_person_duplicate(
        conn, 'external_worker', {'person_id': 100}) is None
    assert check_create_person_duplicate(
        conn, 'employee', {'person_profile_id': 5}) is None


def test_create_person_duplicate_skips_non_target_object():
    conn = _connect()
    _seed_shared_identity(conn)

    assert check_create_person_duplicate(
        conn, 'party', {'person_id': 200}) is None


def test_create_person_duplicate_skips_missing_identity_or_reference():
    conn = _connect()
    _add_party(conn, 300, 'P300', '王五')
    _insert(conn, 'person_profiles', id=8, party_id=300, email='w@x.com')

    # 无证件：不阻断。
    assert check_create_person_duplicate(
        conn, 'external_worker', {'person_id': 300}) is None
    # 缺人员引用：不阻断。
    assert check_create_person_duplicate(
        conn, 'external_worker', {}) is None
    assert check_create_person_duplicate(
        conn, 'employee', {}) is None


# ------------------------------------------------------- mobility_readiness

def _add_assignment(conn, **overrides):
    values = dict(
        id=1, person_id=100, assignment_type='long_term',
        host_country='JP', start_date=AS_OF,
        expected_end_date='2027-06-30', status='approved',
        headcount_treatment='home_only')
    values.update(overrides)
    _insert(conn, 'global_assignments', **values)


def _ready_mobility(conn):
    _add_assignment(conn)
    _insert(conn, 'assignment_packages', global_assignment_id=1,
            effective_start='2026-01-01', effective_end=None)
    _insert(conn, 'person_identifications', person_id=100, id_type='visa',
            issuing_country='JP', issue_date='2026-01-01',
            expiry_date='2027-01-01', status='active')


def _blocker_codes(result):
    return [item['code'] for item in result['blockers']]


def test_mobility_readiness_ready():
    conn = _connect()
    _ready_mobility(conn)

    result = mobility_readiness(conn, 1)

    assert result == {'ready': True, 'blockers': []}


def test_mobility_readiness_assignment_not_found():
    conn = _connect()
    with pytest.raises(EmployeeComplianceError) as exc:
        mobility_readiness(conn, 999)
    assert exc.value.code == 'GLOBAL_ASSIGNMENT_NOT_FOUND'


def test_mobility_readiness_missing_identification():
    conn = _connect()
    _add_assignment(conn)
    _insert(conn, 'assignment_packages', global_assignment_id=1,
            effective_start='2026-01-01')

    result = mobility_readiness(conn, 1)

    assert result['ready'] is False
    assert 'MOBILITY_IDENTIFICATION_MISSING' in _blocker_codes(result)


def test_mobility_readiness_expired_identification():
    conn = _connect()
    _ready_mobility(conn)
    conn.execute("UPDATE person_identifications SET expiry_date = '2026-11-30'")

    result = mobility_readiness(conn, 1)

    assert 'MOBILITY_IDENTIFICATION_EXPIRED' in _blocker_codes(result)


def test_mobility_readiness_inactive_identification():
    conn = _connect()
    _ready_mobility(conn)
    conn.execute("UPDATE person_identifications SET status = 'revoked'")

    result = mobility_readiness(conn, 1)

    assert 'MOBILITY_IDENTIFICATION_INACTIVE' in _blocker_codes(result)


def test_mobility_readiness_missing_package():
    conn = _connect()
    _ready_mobility(conn)
    conn.execute('DELETE FROM assignment_packages')

    result = mobility_readiness(conn, 1)

    assert 'DISPATCH_PACKAGE_MISSING' in _blocker_codes(result)


def test_mobility_readiness_localization_requires_host_employment():
    conn = _connect()
    _ready_mobility(conn)
    conn.execute("UPDATE global_assignments SET assignment_type = 'localization'")

    result = mobility_readiness(conn, 1)

    assert 'HOST_EMPLOYMENT_REQUIRED' in _blocker_codes(result)


def test_mobility_readiness_host_only_requires_host_position():
    conn = _connect()
    _ready_mobility(conn)
    conn.execute("UPDATE global_assignments SET headcount_treatment = 'host_only'")

    result = mobility_readiness(conn, 1)

    assert 'HOST_POSITION_MISSING' in _blocker_codes(result)


def test_mobility_readiness_completed_assignment_blocked():
    conn = _connect()
    _ready_mobility(conn)
    conn.execute("UPDATE global_assignments SET status = 'completed'")

    result = mobility_readiness(conn, 1)

    assert 'ASSIGNMENT_STATUS_INVALID' in _blocker_codes(result)


# ----------------------------------------------- external_onboarding_check

def _add_supplier(conn, party_id=500, name='供应商甲', status='active'):
    _add_party(conn, party_id, 'V{0}'.format(party_id), name,
               party_type='organization', status=status)
    _insert(conn, 'party_relations', party1_id=1, party2_id=party_id,
            role='vendor', status='active')


def _add_worker(conn, **overrides):
    values = dict(
        id=30, supplier_party_id=500, person_id=100, engagement_id=20,
        start_date=AS_OF, end_date='2026-12-31', status='onboarding',
        classification_status='contractor',
        classification_review_date='2027-03-01')
    values.update(overrides)
    _insert(conn, 'external_workers', **values)


def _ready_worker(conn):
    _add_supplier(conn)
    _insert(conn, 'engagements', id=20, supplier_party_id=500,
            status='approved', start_date='2026-01-01',
            end_date='2027-12-31')
    _add_party(conn, 100, 'P100', '张三')
    _add_worker(conn)


def test_external_onboarding_ready():
    conn = _connect()
    _ready_worker(conn)

    result = external_onboarding_check(conn, 30)

    assert result == {'ready': True, 'blockers': []}


def test_external_onboarding_worker_not_found():
    conn = _connect()
    with pytest.raises(EmployeeComplianceError) as exc:
        external_onboarding_check(conn, 999)
    assert exc.value.code == 'EXTERNAL_WORKER_NOT_FOUND'


def test_external_onboarding_inactive_supplier():
    conn = _connect()
    _ready_worker(conn)
    conn.execute("UPDATE parties SET status = 'inactive' WHERE id = 500")

    result = external_onboarding_check(conn, 30)

    assert 'SUPPLIER_INVALID' in _blocker_codes(result)


def test_external_onboarding_missing_vendor_relation():
    conn = _connect()
    _ready_worker(conn)
    conn.execute('DELETE FROM party_relations')

    result = external_onboarding_check(conn, 30)

    assert 'SUPPLIER_RELATION_INACTIVE' in _blocker_codes(result)


def test_external_onboarding_engagement_not_approved():
    conn = _connect()
    _ready_worker(conn)
    conn.execute("UPDATE engagements SET status = 'draft'")

    result = external_onboarding_check(conn, 30)

    assert 'ENGAGEMENT_NOT_APPROVED' in _blocker_codes(result)


def test_external_onboarding_blocks_missing_qualification():
    conn = _connect()
    _ready_worker(conn)
    _add_definition(conn)
    _add_requirement(conn, scope_type='external_engagement', scope_id=20)

    result = external_onboarding_check(conn, 30)

    assert 'QUALIFICATION_MISSING' in _blocker_codes(result)


def test_external_onboarding_classification_pending():
    conn = _connect()
    _ready_worker(conn)
    conn.execute("UPDATE external_workers SET classification_status = 'pending_review'")

    result = external_onboarding_check(conn, 30)

    assert 'CLASSIFICATION_PENDING' in _blocker_codes(result)


def test_external_onboarding_classification_review_expired():
    conn = _connect()
    _ready_worker(conn)
    conn.execute(
        "UPDATE external_workers SET classification_review_date = '2026-11-01'")

    result = external_onboarding_check(conn, 30)

    assert 'CLASSIFICATION_REVIEW_EXPIRED' in _blocker_codes(result)


def test_external_onboarding_do_not_rehire():
    conn = _connect()
    _ready_worker(conn)
    conn.execute('UPDATE external_workers SET is_do_not_rehire = 1')

    result = external_onboarding_check(conn, 30)

    assert 'DO_NOT_REHIRE' in _blocker_codes(result)


def test_external_onboarding_duplicate_identity():
    conn = _connect()
    _ready_worker(conn)
    _add_party(conn, 101, 'P101', '张三(重复)')
    _insert(conn, 'person_identifications', person_id=100, id_type='passport',
            id_number_hash='HASH-D')
    _insert(conn, 'person_identifications', person_id=101, id_type='passport',
            id_number_hash='HASH-D')

    result = external_onboarding_check(conn, 30)

    assert 'DUPLICATE_PERSON_IDENTIFICATION' in _blocker_codes(result)


def test_external_onboarding_terminal_worker_status():
    conn = _connect()
    _ready_worker(conn)
    conn.execute("UPDATE external_workers SET status = 'blocked'")

    result = external_onboarding_check(conn, 30)

    assert 'WORKER_STATUS_INVALID' in _blocker_codes(result)


# --------------------------------------------------------- supplier_eligible

def _add_supplier_qualification(conn, relation_id=1, decision='qualified',
                                valid_from='2026-01-01',
                                valid_to='2027-01-01', status='active'):
    _insert(conn, 'supplier_qualification', qualification_no='SQ-1',
            relation_id=relation_id, decision=decision,
            valid_from=valid_from, valid_to=valid_to, status=status)


def _ready_supplier(conn):
    _add_supplier(conn)
    relation_id = conn.execute(
        'SELECT id FROM party_relations').fetchone()[0]
    _add_supplier_qualification(conn, relation_id=relation_id)


def test_supplier_eligible_qualified():
    conn = _connect()
    _ready_supplier(conn)

    assert supplier_eligible(conn, 500, AS_OF) == {'eligible': True, 'reasons': []}


def test_supplier_eligible_not_found():
    conn = _connect()

    result = supplier_eligible(conn, 999, AS_OF)

    assert result['eligible'] is False
    assert result['reasons'][0]['code'] == 'SUPPLIER_NOT_FOUND'


def test_supplier_eligible_inactive_party():
    conn = _connect()
    _add_supplier(conn, status='inactive')

    result = supplier_eligible(conn, 500, AS_OF)

    assert result['eligible'] is False
    assert 'SUPPLIER_INACTIVE' in [item['code'] for item in result['reasons']]


def test_supplier_eligible_relation_inactive():
    conn = _connect()
    _add_supplier(conn)
    conn.execute("UPDATE party_relations SET status = 'inactive'")

    result = supplier_eligible(conn, 500, AS_OF)

    assert result['eligible'] is False
    assert [item['code'] for item in result['reasons']] == [
        'SUPPLIER_RELATION_INACTIVE']


def test_supplier_eligible_missing_qualification():
    conn = _connect()
    _add_supplier(conn)

    result = supplier_eligible(conn, 500, AS_OF)

    assert result['eligible'] is False
    assert 'SUPPLIER_NOT_QUALIFIED' in [item['code'] for item in result['reasons']]


def test_supplier_eligible_conditionally_qualified_not_blocking():
    conn = _connect()
    _add_supplier(conn)
    relation_id = conn.execute('SELECT id FROM party_relations').fetchone()[0]
    _add_supplier_qualification(
        conn, relation_id=relation_id, decision='conditionally_qualified')

    result = supplier_eligible(conn, 500, AS_OF)

    assert result['eligible'] is True
    assert result['reasons'][0]['code'] == 'SUPPLIER_CONDITIONALLY_QUALIFIED'
    assert result['reasons'][0]['blocking'] is False


def test_supplier_eligible_expired_qualification():
    conn = _connect()
    _ready_supplier(conn)

    result = supplier_eligible(conn, 500, '2027-06-01')

    assert result['eligible'] is False
    assert 'SUPPLIER_NOT_QUALIFIED' in [item['code'] for item in result['reasons']]