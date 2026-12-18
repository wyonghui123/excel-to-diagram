# -*- coding: utf-8 -*-
"""技能域服务（HCM P1-1 技能 / 人员技能持有 / 技能要求）单元测试。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §3.2 / §11.2 P1 验收 / §14 SS9

口径:
  · 内存 SQLite 真 SQL：唯一约束、层级 / 防环、生效区间、到期日与 as_of
    都必须用真表真 SQL 验证，不用桩替代。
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
    create_skill,
    deactivate_skill,
    evaluate_skill_match,
    get_skill,
    list_person_skills,
    remove_skill_requirement,
    revoke_person_skill,
    update_skill,
)

_SCHEMA = """
CREATE TABLE skills (
    created_by TEXT,
    updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'trade',
    parent_id INTEGER,
    requires_certification INTEGER NOT NULL DEFAULT 0,
    default_validity_months INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT,
    UNIQUE (tenant_id, code)
);
CREATE TABLE person_skills (
    created_by TEXT,
    updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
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
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT,
    UNIQUE (holder_party_id, skill_id, acquired_date)
);
CREATE TABLE skill_requirements (
    created_by TEXT,
    updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id INTEGER NOT NULL,
    min_level INTEGER,
    is_mandatory INTEGER DEFAULT 1,
    is_require_valid INTEGER DEFAULT 1,
    effective_start_date TEXT NOT NULL,
    effective_end_date TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT,
    UNIQUE (skill_id, scope_type, scope_id, effective_start_date)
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


def test_create_skill_validates_and_deduplicates(conn):
    with pytest.raises(SkillServiceError) as exc:
        create_skill(conn, 'weld', '焊接')
    assert exc.value.code == 'skill_code_invalid'

    with pytest.raises(SkillServiceError) as exc:
        create_skill(conn, 'WELD', '焊接', category='unknown')
    assert exc.value.code == 'skill_category_invalid'

    created = create_skill(
        conn, 'WELD', '焊接', category='trade',
        requires_certification=True, default_validity_months=12)
    row = get_skill(conn, created['skill_id'])
    assert row['status'] == 'active'
    assert row['requires_certification'] == 1
    assert row['default_validity_months'] == 12

    with pytest.raises(SkillServiceError) as exc:
        create_skill(conn, 'WELD', '焊接二')
    assert exc.value.code == 'skill_code_duplicate'


def test_skill_hierarchy_max_depth_and_cycle(conn):
    root = _skill(conn, 'ROOT', '根')
    level2 = _skill(conn, 'L2', '二级', parent_id=root)
    level3 = _skill(conn, 'L3', '三级', parent_id=level2)

    with pytest.raises(SkillServiceError) as exc:
        _skill(conn, 'L4', '四级', parent_id=level3)
    assert exc.value.code == 'skill_hierarchy_too_deep'

    with pytest.raises(SkillServiceError) as exc:
        update_skill(conn, root, parent_id=level3)
    assert exc.value.code == 'skill_parent_cycle'

    with pytest.raises(SkillServiceError) as exc:
        update_skill(conn, root, parent_id=root)
    assert exc.value.code == 'skill_parent_cycle'

    with pytest.raises(SkillServiceError) as exc:
        update_skill(conn, level3, parent_id=999)
    assert exc.value.code == 'skill_parent_not_found'

    assert update_skill(conn, level3, parent_id=root)['changed'] is True


def test_update_and_deactivate_skill(conn):
    skill_id = _skill(conn)
    assert update_skill(conn, skill_id)['changed'] is False
    assert update_skill(conn, skill_id, name='焊接（改）')['changed'] is True
    assert get_skill(conn, skill_id)['name'] == '焊接（改）'

    with pytest.raises(SkillServiceError) as exc:
        update_skill(conn, skill_id, code='OTHER')
    assert exc.value.code == 'skill_field_not_updatable'

    with pytest.raises(SkillServiceError) as exc:
        update_skill(conn, 999, name='不存在')
    assert exc.value.code == 'skill_not_found'

    assert deactivate_skill(conn, skill_id)['changed'] is True
    assert deactivate_skill(conn, skill_id)['changed'] is False
    assert get_skill(conn, skill_id)['status'] == 'inactive'

    with pytest.raises(SkillServiceError) as exc:
        add_skill_requirement(conn, skill_id, 'project', 10)
    assert exc.value.code == 'skill_inactive'


def test_add_person_skill_validation_and_duplicate(conn):
    skill_id = _skill(conn)

    with pytest.raises(SkillServiceError) as exc:
        add_person_skill(conn, 1001, skill_id, level=6)
    assert exc.value.code == 'person_skill_level_invalid'

    with pytest.raises(SkillServiceError) as exc:
        add_person_skill(
            conn, 1001, skill_id, acquired_date='2026-01-01',
            expiry_date='2025-01-01')
    assert exc.value.code == 'person_skill_expiry_before_acquired'

    first = add_person_skill(
        conn, 1001, skill_id, level=4, acquired_date='2026-01-01',
        status='valid')
    assert first['person_skill_id']
    assert first['status'] == 'valid'

    with pytest.raises(SkillServiceError) as exc:
        add_person_skill(conn, 1001, skill_id, acquired_date='2026-01-01')
    assert exc.value.code == 'person_skill_duplicate'

    # 不同取得日期可再录一条（历史等级）
    assert add_person_skill(
        conn, 1001, skill_id, level=3, acquired_date='2025-01-01')[
            'person_skill_id']

    with pytest.raises(SkillServiceError) as exc:
        add_person_skill(conn, 1001, 999)
    assert exc.value.code == 'skill_not_found'


def test_revoke_person_skill_is_idempotent(conn):
    skill_id = _skill(conn)
    person_skill_id = add_person_skill(
        conn, 1001, skill_id, acquired_date='2025-01-01', status='valid')[
            'person_skill_id']

    assert revoke_person_skill(conn, person_skill_id)['changed'] is True
    assert revoke_person_skill(conn, person_skill_id)['changed'] is False
    assert list_person_skills(conn, 1001)[0]['status'] == 'revoked'
    assert list_person_skills(conn, 1001, only_valid=True) == []


def test_skill_requirement_scope_validation_and_duplicate(conn):
    skill_id = _skill(conn)

    created = add_skill_requirement(
        conn, skill_id, 'project', 10, min_level=2,
        effective_start_date='2026-01-01')
    assert created['requirement_id']

    with pytest.raises(SkillServiceError) as exc:
        add_skill_requirement(conn, skill_id, 'project', 99,
                              effective_start_date='2026-01-01')
    assert exc.value.code == 'skill_requirement_scope_not_found'

    with pytest.raises(SkillServiceError) as exc:
        add_skill_requirement(conn, skill_id, 'team', 10)
    assert exc.value.code == 'skill_requirement_scope_type_invalid'

    with pytest.raises(SkillServiceError) as exc:
        add_skill_requirement(conn, skill_id, 'project', 10, min_level=0,
                              effective_start_date='2026-02-01')
    assert exc.value.code == 'skill_requirement_min_level_invalid'

    with pytest.raises(SkillServiceError) as exc:
        add_skill_requirement(conn, skill_id, 'project', 10,
                              effective_start_date='2026-01-01')
    assert exc.value.code == 'skill_requirement_duplicate'

    assert remove_skill_requirement(conn, created['requirement_id'])[
        'deleted'] is True
    with pytest.raises(SkillServiceError) as exc:
        remove_skill_requirement(conn, created['requirement_id'])
    assert exc.value.code == 'skill_requirement_not_found'


def test_evaluate_skill_match_level_and_optional(conn):
    weld = _skill(conn, 'WELD', '焊接')
    fork = _skill(conn, 'FORK', '叉车')
    add_skill_requirement(
        conn, weld, 'project', 10, min_level=3, is_mandatory=True,
        effective_start_date='2026-01-01')
    add_skill_requirement(
        conn, fork, 'project', 10, min_level=2, is_mandatory=False,
        effective_start_date='2026-01-01')
    add_person_skill(conn, 1001, weld, level=2, status='valid',
                     acquired_date='2025-01-01')
    add_person_skill(conn, 1001, fork, level=2, status='valid',
                     acquired_date='2025-01-01')

    result = evaluate_skill_match(conn, 1001, 'project', 10,
                                  as_of='2026-06-01')
    assert result['allowed'] is False
    assert result['missing_skill_ids'] == [weld]
    assert result['matched_skill_ids'] == [fork]
    reasons = {item['code']: item for item in result['reasons']}
    assert reasons['skill_level_insufficient']['blocking'] is True
    assert reasons['skill_level_insufficient']['mandatory'] is True

    # 等级达标后强制要求满足；可选要求即使不满足也不阻断
    add_person_skill(conn, 1001, weld, level=5, status='valid',
                     acquired_date='2026-02-01')
    passed = evaluate_skill_match(conn, 1001, 'project', 10,
                                  as_of='2026-06-01')
    assert passed['allowed'] is True
    assert passed['missing_skill_ids'] == []


def test_evaluate_skill_match_expiry_and_as_of(conn):
    skill_id = _skill(conn)
    add_skill_requirement(
        conn, skill_id, 'project', 10, effective_start_date='2024-01-01',
        effective_end_date='2026-12-31')
    add_person_skill(conn, 1001, skill_id, level=4, status='valid',
                     acquired_date='2025-01-01', expiry_date='2026-03-01')

    before_expiry = evaluate_skill_match(conn, 1001, 'project', 10,
                                         as_of='2026-02-01')
    assert before_expiry['allowed'] is True

    after_expiry = evaluate_skill_match(conn, 1001, 'project', 10,
                                        as_of='2026-06-01')
    assert after_expiry['allowed'] is False
    assert [item['code'] for item in after_expiry['reasons']] == ['skill_expired']

    # 取得日之前视为缺少技能
    before_acquired = evaluate_skill_match(conn, 1001, 'project', 10,
                                           as_of='2024-06-01')
    assert [item['code'] for item in before_acquired['reasons']] == ['skill_missing']

    # 要求本身不在生效窗口内 → 无要求，直接允许
    outside_window = evaluate_skill_match(conn, 1001, 'project', 10,
                                          as_of='2027-06-01')
    assert outside_window['allowed'] is True
    assert outside_window['reasons'] == []


def test_evaluate_skill_match_ignores_revoked_holding(conn):
    skill_id = _skill(conn)
    add_skill_requirement(conn, skill_id, 'project', 10,
                          effective_start_date='2026-01-01')
    add_person_skill(conn, 1001, skill_id, level=5, status='revoked',
                     acquired_date='2025-01-01')

    result = evaluate_skill_match(conn, 1001, 'project', 10,
                                  as_of='2026-06-01')
    assert result['allowed'] is False
    assert result['missing_skill_ids'] == [skill_id]
    assert [item['code'] for item in result['reasons']] == ['skill_revoked']

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
