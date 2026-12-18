# -*- coding: utf-8 -*-
"""技能证据链 / 核验 / 等级重算 / 状态刷新 / 差距计算 单元测试。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §5 / §6.1 / §6.2 / §6.5
口径: 内存 SQLite 真 SQL，覆盖证据权重、唯一性、锁定、核验流转与差距派生。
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

from meta.services.skill_service import (
    SkillServiceError,
    add_person_skill,
    add_skill_requirement,
    compute_skill_gaps,
    create_skill,
    list_person_skills,
    refresh_person_skill_status,
    revoke_person_skill,
    search_skills,
)
from meta.services import skill_evidence_service as ev
from meta.services.skill_evidence_service import SkillEvidenceError

_SCHEMA = """
CREATE TABLE skills (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'trade',
    skill_type TEXT NOT NULL DEFAULT 'specialist',
    parent_id INTEGER,
    requires_certification INTEGER NOT NULL DEFAULT 0,
    default_validity_months INTEGER,
    review_cycle_months INTEGER,
    steward_party_id INTEGER,
    merged_into_skill_id INTEGER,
    deprecated_at TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    description TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (tenant_id, code)
);
CREATE TABLE person_skills (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    declared_level INTEGER,
    level_source TEXT NOT NULL DEFAULT 'self_declared',
    acquired_date TEXT NOT NULL,
    expiry_date TEXT,
    status TEXT NOT NULL DEFAULT 'unverified',
    verification_status TEXT NOT NULL DEFAULT 'not_verified',
    verification_source TEXT,
    verified_at TEXT,
    verified_by INTEGER,
    next_review_date TEXT,
    source TEXT NOT NULL DEFAULT 'self_report',
    evidence_ref TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (holder_party_id, skill_id, acquired_date)
);
CREATE TABLE skill_requirements (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id INTEGER NOT NULL,
    min_level INTEGER,
    is_mandatory INTEGER DEFAULT 1,
    is_require_valid INTEGER DEFAULT 1,
    is_critical INTEGER NOT NULL DEFAULT 0,
    effective_start_date TEXT NOT NULL,
    effective_end_date TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (skill_id, scope_type, scope_id, effective_start_date)
);
CREATE TABLE person_skill_evidences (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_skill_id INTEGER NOT NULL,
    holder_party_id INTEGER NOT NULL,
    evidence_type TEXT NOT NULL,
    title TEXT NOT NULL,
    issuer TEXT,
    evidence_date TEXT NOT NULL,
    evidence_level INTEGER NOT NULL,
    weight REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source_system TEXT,
    source_ref TEXT,
    file_ref TEXT,
    verified_by INTEGER,
    verified_at TEXT,
    reject_reason TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT
);
CREATE TABLE skill_proficiency_levels (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL,
    label TEXT NOT NULL,
    description TEXT,
    behavior_indicators TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT
);
CREATE TABLE skill_aliases (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    alias TEXT NOT NULL,
    normalized_alias TEXT NOT NULL,
    locale TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT
);
CREATE TABLE projects (
    id INTEGER PRIMARY KEY,
    name TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


@pytest.fixture()
def conn():
    connection = _p2_mem_conn()
    connection.executescript(_SCHEMA)
    connection.execute(
        "INSERT INTO projects (id, name, tenant_id) VALUES (10, '项目A', 1)")
    yield connection
    connection.close()


def _skill(conn, code='WELD', name='焊接', **kwargs):
    return create_skill(conn, code, name, **kwargs)['skill_id']


def _holding(conn, party_id, skill_id, **kwargs):
    return add_person_skill(conn, party_id, skill_id, **kwargs)['person_skill_id']


def test_evidence_accept_recalculates_level(conn):
    skill_id = _skill(conn)
    ps = _holding(conn, 300, skill_id, level=2, acquired_date='2026-01-01')
    created = ev.create_evidence(conn, ps, {
        'evidence_type': 'certificate', 'title': '焊工中级证',
        'evidence_date': '2026-02-01', 'evidence_level': 4})
    assert created['status'] == 'pending'
    # pending 证据不参与等级
    assert ev.recalculate_level(conn, ps)['level'] == 2
    accepted = ev.accept_evidence(conn, created['evidence_id'], actor=9)
    assert accepted['status'] == 'accepted'
    assert accepted['level'] == 4
    assert accepted['level_source'] == 'evidence_computed'
    row = conn.execute('SELECT level, level_source FROM person_skills WHERE id=?',
                       (ps,)).fetchone()
    assert row == (4, 'evidence_computed')


def test_evidence_weight_rules_and_reject(conn):
    skill_id = _skill(conn)
    ps = _holding(conn, 301, skill_id, level=2, acquired_date='2026-01-01')
    assert ev.EVIDENCE_TYPE_WEIGHTS['endorsement_peer'] == 0.3
    peer = ev.create_evidence(conn, ps, {
        'evidence_type': 'endorsement_peer', 'title': '同伴背书',
        'evidence_date': '2026-02-01', 'evidence_level': 5})
    ev.accept_evidence(conn, peer['evidence_id'])
    # 0.3 < 0.5 不参与等级计算 → 保持自评等级
    info = ev.recalculate_level(conn, ps)
    assert info['level'] == 2
    assert info['level_source'] == 'self_declared'

    pending = ev.create_evidence(conn, ps, {
        'evidence_type': 'course', 'title': '焊接课程',
        'evidence_date': '2026-03-01', 'evidence_level': 4})
    assert pending['evidence_id']
    with pytest.raises(SkillEvidenceError) as exc:
        ev.reject_evidence(conn, pending['evidence_id'], '')
    assert exc.value.code == 'skill_evidence_reason_required'
    rejected = ev.reject_evidence(conn, pending['evidence_id'], '证书模糊')
    assert rejected['status'] == 'rejected'
    # 已处理证据不可重复接受
    with pytest.raises(SkillEvidenceError) as exc:
        ev.accept_evidence(conn, pending['evidence_id'])
    assert exc.value.code == 'skill_evidence_not_pending'


def test_evidence_duplicate_and_auto_accept(conn):
    skill_id = _skill(conn)
    ps = _holding(conn, 302, skill_id, level=1, acquired_date='2026-01-01')
    payload = {
        'evidence_type': 'course', 'title': '课程A', 'evidence_date': '2026-02-01',
        'evidence_level': 3, 'source_ref': 'COURSE-1'}
    ev.create_evidence(conn, ps, payload)
    with pytest.raises(SkillEvidenceError) as exc:
        ev.create_evidence(conn, ps, payload)
    assert exc.value.code == 'skill_evidence_duplicate'

    # 非背书类不允许 auto_accept
    with pytest.raises(SkillEvidenceError) as exc:
        ev.create_evidence(conn, ps, dict(
            payload, source_ref='X', auto_accept=True))
    assert exc.value.code == 'skill_evidence_auto_accept_invalid'

    direct = ev.create_evidence(conn, ps, {
        'evidence_type': 'endorsement_manager', 'title': '主管背书',
        'evidence_date': '2026-03-01', 'evidence_level': 4, 'auto_accept': True})
    assert direct['status'] == 'accepted'
    assert direct['level'] == 4


def test_adjust_level_and_calculate_flow(conn):
    skill_id = _skill(conn)
    ps = _holding(conn, 303, skill_id, level=2, acquired_date='2026-01-01')
    with pytest.raises(SkillEvidenceError) as exc:
        ev.adjust_level(conn, ps, 4, '')
    assert exc.value.code == 'skill_adjust_reason_required'
    adjusted = ev.adjust_level(conn, ps, 4, '主管评估')
    assert adjusted == {'person_skill_id': ps, 'level': 4,
                        'level_source': 'hr_adjusted'}
    # 无新证据重算保持人工调级
    assert ev.recalculate_level(conn, ps)['level'] == 4
    evidence = ev.create_evidence(conn, ps, {
        'evidence_type': 'assessment', 'title': '技能测评',
        'evidence_date': '2026-04-01', 'evidence_level': 5})
    accepted = ev.accept_evidence(conn, evidence['evidence_id'])
    assert accepted['level'] == 5
    assert accepted['level_source'] == 'evidence_computed'


def test_submit_locking_and_verify_flow(conn):
    skill_id = _skill(conn)
    ps = _holding(conn, 304, skill_id, level=2, acquired_date='2026-01-01')
    with pytest.raises(SkillEvidenceError) as exc:
        ev.submit_for_verification(conn, ps)
    assert exc.value.code == 'person_skill_evidence_required'
    # 非本人禁止操作
    with pytest.raises(SkillEvidenceError) as exc:
        ev.submit_for_verification(conn, ps, holder_party_id=999)
    assert exc.value.code == 'skill_forbidden'
    evidence = ev.create_evidence(conn, ps, {
        'evidence_type': 'certificate', 'title': '证书',
        'evidence_date': '2026-02-01', 'evidence_level': 3})
    ev.accept_evidence(conn, evidence['evidence_id'])
    submitted = ev.submit_for_verification(conn, ps, holder_party_id=304)
    assert submitted['verification_status'] == 'pending'
    # 待核验锁定修改
    with pytest.raises(SkillEvidenceError) as exc:
        ev.update_self_person_skill(conn, ps, 304, {'level': 3})
    assert exc.value.code == 'person_skill_locked'

    verified = ev.verify_person_skill(conn, ps, verification_source='issuer',
                                      actor=9)
    assert verified['verification_status'] == 'verified'
    assert verified['status'] == 'valid'
    assert verified['level'] == 3
    row = conn.execute(
        'SELECT verification_status, verification_source, status, verified_by '
        'FROM person_skills WHERE id=?', (ps,)).fetchone()
    assert row == ('verified', 'issuer', 'valid', 9)
    with pytest.raises(SkillEvidenceError) as exc:
        ev.submit_for_verification(conn, ps, holder_party_id=304)
    assert exc.value.code == 'person_skill_locked'
    assert evidence['evidence_id']


def test_reject_person_skill_allows_resubmit(conn):
    skill_id = _skill(conn)
    ps = _holding(conn, 305, skill_id, level=2, acquired_date='2026-01-01')
    ev.create_evidence(conn, ps, {
        'evidence_type': 'certificate', 'title': '证书',
        'evidence_date': '2026-02-01', 'evidence_level': 3})
    ev.submit_for_verification(conn, ps, holder_party_id=305)
    with pytest.raises(SkillEvidenceError) as exc:
        ev.reject_person_skill(conn, ps, '')
    assert exc.value.code == 'skill_verify_reason_required'
    rejected = ev.reject_person_skill(conn, ps, '材料不全')
    assert rejected['verification_status'] == 'failed'
    # 驳回后可修改并重新提交
    updated = ev.update_self_person_skill(conn, ps, 305, {'level': 3})
    assert updated['level'] == 3
    assert ev.submit_for_verification(conn, ps, holder_party_id=305)[
        'verification_status'] == 'pending'


def test_self_update_expiry_limits_and_withdraw(conn):
    skill_id = _skill(conn, default_validity_months=12)
    ps = _holding(conn, 306, skill_id, level=2, acquired_date='2026-01-01')
    row = conn.execute(
        'SELECT expiry_date, next_review_date FROM person_skills WHERE id=?',
        (ps,)).fetchone()
    assert row[0] == '2027-01-01'
    with pytest.raises(SkillServiceError) as exc:
        ev.update_self_person_skill(
            conn, ps, 306,
            {'acquired_date': '2026-01-01', 'expiry_date': '2028-01-01'})
    assert exc.value.code == 'person_skill_expiry_exceeds_default'
    # 无证据未核验可撤回
    assert ev.withdraw_self_person_skill(conn, ps, 306)['deleted'] is True
    assert list_person_skills(conn, 306) == []


def test_list_verifications_pagination_and_filter(conn):
    skill_a = _skill(conn, code='SK_A', name='焊接')
    skill_b = _skill(conn, code='SK_B', name='叉车')
    ps_a = _holding(conn, 310, skill_a, level=2, acquired_date='2026-01-01')
    ps_b = _holding(conn, 311, skill_b, level=2, acquired_date='2026-01-01')
    ev.create_evidence(conn, ps_a, {
        'evidence_type': 'certificate', 'title': 'A证',
        'evidence_date': '2026-02-01', 'evidence_level': 3})
    ev.submit_for_verification(conn, ps_a, holder_party_id=310)
    result = ev.list_verifications(conn, status='pending', page=1, page_size=1)
    assert result['total'] == 1
    assert result['items'][0]['person_skill_id'] == ps_a
    assert result['items'][0]['skill_code'] == 'SK_A'
    assert len(result['items'][0]['evidences']) == 1
    filtered = ev.list_verifications(conn, status='not_verified', skill_id=skill_b)
    assert filtered['total'] == 1
    assert filtered['items'][0]['person_skill_id'] == ps_b


def test_refresh_person_skill_status(conn):
    skill_id = _skill(conn)
    ps_ok = _holding(conn, 320, skill_id, level=2, acquired_date='2025-01-01',
                     expiry_date='2027-02-01', status='unverified')
    ps_warn = _holding(conn, 321, skill_id, level=2, acquired_date='2025-01-01',
                       expiry_date='2026-12-05', status='unverified')
    ps_exp = _holding(conn, 322, skill_id, level=2, acquired_date='2025-01-01',
                      expiry_date='2026-11-01', status='unverified')
    ps_rev = _holding(conn, 323, skill_id, level=2, acquired_date='2025-01-01',
                      expiry_date='2025-02-01')
    revoke_person_skill(conn, ps_rev)
    conn.execute("UPDATE person_skills SET verification_status='verified' "
                 'WHERE id=?', (ps_ok,))
    result = refresh_person_skill_status(conn, as_of='2026-12-01')
    assert result['scanned'] == 3
    statuses = {row[0]: row[1] for row in conn.execute(
        'SELECT id, status FROM person_skills')}
    assert statuses[ps_ok] == 'valid'
    assert statuses[ps_warn] == 'expiring'
    assert statuses[ps_exp] == 'expired'
    assert statuses[ps_rev] == 'revoked'
    # 幂等
    assert refresh_person_skill_status(conn, as_of='2026-12-01')['updated'] == 0


def test_compute_skill_gaps_multi_scope_and_order(conn):
    meet = _skill(conn, code='SK_MEET', name='已达标')
    low = _skill(conn, code='SK_LOW', name='等级不足')
    missing = _skill(conn, code='SK_MISS', name='缺失')
    expired = _skill(conn, code='SK_EXP', name='过期')
    optional = _skill(conn, code='SK_OPT', name='选填')
    add_skill_requirement(conn, meet, 'job', 1, min_level=2,
                          effective_start_date='2026-01-01')
    add_skill_requirement(conn, low, 'job', 1, min_level=4,
                          effective_start_date='2026-01-01')
    add_skill_requirement(conn, low, 'org', 10, min_level=3,
                          effective_start_date='2026-01-01')
    add_skill_requirement(conn, missing, 'job', 1, min_level=3,
                          is_critical=True, effective_start_date='2026-01-01')
    add_skill_requirement(conn, expired, 'job', 1, min_level=2,
                          effective_start_date='2026-01-01')
    add_skill_requirement(conn, optional, 'job', 1, min_level=2,
                          is_mandatory=False, effective_start_date='2026-01-01')
    _holding(conn, 330, meet, level=3, acquired_date='2026-01-01',
             verification_status='verified', status='valid')
    _holding(conn, 330, low, level=3, acquired_date='2026-01-01',
             expiry_date='2026-12-31')
    _holding(conn, 330, expired, level=3, acquired_date='2025-01-01',
             expiry_date='2026-06-01', status='expired')

    result = compute_skill_gaps(
        conn, 330, [{'scope_type': 'job', 'scope_id': 1},
                    {'scope_type': 'org', 'scope_id': 10}],
        as_of='2026-12-01')
    by_skill = {item['skill_id']: item for item in result['items']}
    # 多作用域取最严：job 4 级 > org 3 级
    assert by_skill[low]['required_level'] == 4
    assert by_skill[low]['status'] == 'level_insufficient'
    assert by_skill[low]['gap'] == 1
    assert by_skill[low]['blocking'] is True
    assert by_skill[meet]['status'] == 'met' and by_skill[meet]['gap'] == 0
    assert by_skill[meet]['verified'] is True
    assert by_skill[missing]['status'] == 'missing'
    assert by_skill[missing]['gap'] == 3
    assert by_skill[expired]['status'] == 'expired'
    assert by_skill[optional]['status'] == 'optional_missing'
    assert by_skill[optional]['blocking'] is False
    # 排序：blocking 优先、critical 在前
    first = result['items'][0]
    assert first['is_critical'] is True
    assert result['summary'] == {
        'total': 5, 'met': 1, 'missing': 1, 'insufficient': 1, 'blocking': 3}


def test_verification_item_employee_name_and_resolve_holder_scopes(conn):
    from meta.services.skill_service import resolve_holder_scopes
    skill_id = _skill(conn, code='SK_E', name='电工')
    ps = _holding(conn, 340, skill_id, level=2, acquired_date='2026-01-01')
    conn.execute(
        'CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT, '
        'person_profile_id INTEGER, org_id INTEGER, position_id INTEGER, '
        'status TEXT, tenant_id INTEGER DEFAULT 1)')
    conn.execute(
        'CREATE TABLE person_profiles (id INTEGER PRIMARY KEY, '
        'party_id INTEGER, tenant_id INTEGER DEFAULT 1)')
    conn.execute(
        'CREATE TABLE assignment (id INTEGER PRIMARY KEY, employment_id INTEGER, '
        'position_id INTEGER, org_unit_id INTEGER, status TEXT, '
        'tenant_id INTEGER DEFAULT 1)')
    conn.execute(
        "INSERT INTO person_profiles (id, party_id) VALUES (40, 340)")
    conn.execute(
        "INSERT INTO employees (id, name, person_profile_id, org_id, "
        "position_id, status) VALUES (41, '李四', 40, 9, 88, 'active')")
    conn.execute(
        "INSERT INTO assignment (id, employment_id, position_id, org_unit_id, "
        "status) VALUES (1, 41, 88, 7, 'active')")
    conn.execute('UPDATE person_skills SET holder_ref_id = 41 WHERE id = ?', (ps,))
    evidence = ev.create_evidence(conn, ps, {
        'evidence_type': 'certificate', 'title': '电工证',
        'evidence_date': '2026-02-01', 'evidence_level': 3})
    ev.accept_evidence(conn, evidence['evidence_id'])
    ev.submit_for_verification(conn, ps, holder_party_id=340)

    queue = ev.list_verifications(conn, status='pending')
    assert queue['items'][0]['employee_id'] == 41
    assert queue['items'][0]['employee_name'] == '李四'

    scopes = resolve_holder_scopes(conn, 340)
    assert scopes == [
        {'scope_type': 'position', 'scope_id': 88},
        {'scope_type': 'org', 'scope_id': 9},
        {'scope_type': 'org', 'scope_id': 7},
    ]
    # 无档案/员工的外部 party 返回空，不报错
    assert resolve_holder_scopes(conn, 999) == []


def test_search_skills_ranking_and_inactive(conn):
    welding = _skill(conn, code='WELD', name='焊接')
    _skill(conn, code='WELD_ARC', name='电弧焊接')
    _skill(conn, code='OLD', name='焊接旧', status='inactive')
    conn.execute(
        "INSERT INTO skill_aliases (skill_id, alias, normalized_alias) "
        "VALUES (?, 'Welding', 'welding')", (welding,))
    assert [r['code'] for r in search_skills(conn, '焊接')] == \
        ['WELD', 'WELD_ARC']
    assert [r['code'] for r in search_skills(conn, 'welding')] == ['WELD']
    assert [r['code'] for r in search_skills(conn, 'old', include_inactive=True)] \
        == ['OLD']
    assert search_skills(conn, 'old') == []

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
