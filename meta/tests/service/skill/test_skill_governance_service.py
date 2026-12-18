# -*- coding: utf-8 -*-
"""技能治理服务单元测试：别名 / 关系 / 等级描述 / 合并 / 废弃 / 外部映射。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §5.1 / §6.3 / §6.6 / §6.7
口径: 内存 SQLite 真 SQL，覆盖防环、终态保护、合并迁移与冲突合并。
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
    get_skill,
    list_skill_requirements,
    update_skill,
)
from meta.services import skill_governance_service as gov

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
CREATE TABLE skill_relations (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_skill_id INTEGER NOT NULL,
    to_skill_id INTEGER NOT NULL,
    relation_type TEXT NOT NULL,
    strength REAL,
    description TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (tenant_id, from_skill_id, to_skill_id, relation_type)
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
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (tenant_id, skill_id, level)
);
CREATE TABLE skill_external_mappings (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    taxonomy TEXT NOT NULL,
    external_code TEXT NOT NULL,
    external_name TEXT,
    confidence REAL,
    mapped_at TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (tenant_id, skill_id, taxonomy, external_code)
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


def _skill(conn, code, name=None, **kwargs):
    return create_skill(conn, code, name or code, **kwargs)['skill_id']


def _levels(prefix='L'):
    return [{'level': i, 'label': '%s%d' % (prefix, i),
             'description': 'desc %d' % i} for i in range(1, 6)]


def test_alias_normalize_conflict_and_delete(conn):
    a = _skill(conn, 'WELD', '焊接')
    b = _skill(conn, 'ARC', '电弧焊')
    added = gov.add_alias(conn, a, ' ＷＥＬＤＩＮＧ ', locale='en')
    assert added['normalized_alias'] == 'welding'
    # 同技能同别名冲突
    with pytest.raises(SkillServiceError) as exc:
        gov.add_alias(conn, a, 'welding')
    assert exc.value.code == 'skill_alias_conflict'
    # 指向其他技能同样冲突
    with pytest.raises(SkillServiceError) as exc:
        gov.add_alias(conn, b, 'Welding')
    assert exc.value.code == 'skill_alias_conflict'
    with pytest.raises(SkillServiceError) as exc:
        gov.add_alias(conn, a, 'ok', source='unknown')
    assert exc.value.code == 'skill_alias_source_invalid'
    assert len(gov.list_aliases(conn, a)) == 1
    assert gov.delete_alias(conn, added['alias_id'])['deleted'] is True
    with pytest.raises(SkillServiceError) as exc:
        gov.delete_alias(conn, added['alias_id'])
    assert exc.value.code == 'skill_alias_not_found'


def test_relations_validation_cycle_and_normalize(conn):
    a = _skill(conn, 'SK_A')
    b = _skill(conn, 'SK_B')
    c = _skill(conn, 'SK_C')
    with pytest.raises(SkillServiceError) as exc:
        gov.add_relation(conn, a, a, 'related')
    assert exc.value.code == 'skill_relation_self'
    with pytest.raises(SkillServiceError) as exc:
        gov.add_relation(conn, a, b, 'unknown')
    assert exc.value.code == 'skill_relation_type_invalid'

    first = gov.add_relation(conn, a, b, 'prerequisite')
    with pytest.raises(SkillServiceError) as exc:
        gov.add_relation(conn, a, b, 'prerequisite')
    assert exc.value.code == 'skill_relation_duplicate'
    gov.add_relation(conn, b, c, 'prerequisite')
    with pytest.raises(SkillServiceError) as exc:
        gov.add_relation(conn, c, a, 'prerequisite')
    assert exc.value.code == 'skill_relation_cycle'

    # 非先修关系按 from<to 归一，双向重复被拒
    rel = gov.add_relation(conn, b, a, 'related')
    assert rel['from_skill_id'] == a and rel['to_skill_id'] == b
    with pytest.raises(SkillServiceError) as exc:
        gov.add_relation(conn, a, b, 'related')
    assert exc.value.code == 'skill_relation_duplicate'
    listed = gov.list_relations(conn, a)
    assert {r['relation_type'] for r in listed} == {'prerequisite', 'related'}
    assert gov.remove_relation(conn, first['relation_id'])['deleted'] is True
    with pytest.raises(SkillServiceError) as exc:
        gov.remove_relation(conn, first['relation_id'])
    assert exc.value.code == 'skill_relation_not_found'


def test_proficiency_levels_validation_and_fallback(conn):
    skill_id = _skill(conn, 'WELD')
    with pytest.raises(SkillServiceError) as exc:
        gov.set_proficiency_levels(conn, skill_id, _levels()[:4])
    assert exc.value.code == 'skill_level_description_invalid'
    bad = _levels()
    bad[1]['level'] = 1
    with pytest.raises(SkillServiceError) as exc:
        gov.set_proficiency_levels(conn, skill_id, bad)
    assert exc.value.code == 'skill_level_description_invalid'
    saved = gov.set_proficiency_levels(conn, skill_id, _levels('焊'))
    assert len(saved) == 5
    # 幂等 upsert
    again = gov.set_proficiency_levels(
        conn, skill_id,
        [dict(item, label='改' + item['label']) for item in _levels()])
    assert len(again) == 5
    listed = gov.list_proficiency_levels(conn, skill_id)
    assert [row['label'] for row in listed][0] == '改L1'
    # 无专属描述的技能回落内置 5 档
    other = _skill(conn, 'FORK')
    fallback = gov.list_proficiency_levels(conn, other)
    assert len(fallback) == 5 and fallback[0]['label'] == '入门'


def test_merge_skill_migrates_and_protects_terminal(conn):
    src = _skill(conn, 'SRC', '旧技能')
    dst = _skill(conn, 'DST', '新技能')
    with pytest.raises(SkillServiceError) as exc:
        gov.merge_skill(conn, src, src)
    assert exc.value.code == 'skill_merge_target_invalid'

    # 持有：holder1 仅 src（迁移）；holder2 src 4 级 + dst 2 级（保留高者并撤销 src）
    add_person_skill(conn, 1, src, level=3, acquired_date='2026-01-01')
    add_person_skill(conn, 2, src, level=4, acquired_date='2026-01-01')
    add_person_skill(conn, 2, dst, level=2, acquired_date='2026-01-01')
    # 要求：同作用域同起始日合并取最严；另一作用域直接迁移
    add_skill_requirement(conn, src, 'job', 1, min_level=3,
                          is_critical=True, effective_start_date='2026-01-01')
    add_skill_requirement(conn, dst, 'job', 1, min_level=4,
                          effective_start_date='2026-01-01')
    add_skill_requirement(conn, src, 'org', 10, min_level=2,
                          effective_start_date='2026-01-01')
    # 关系与别名、等级描述
    other = _skill(conn, 'OTH', '其它')
    gov.add_relation(conn, src, other, 'prerequisite')
    gov.add_alias(conn, src, 'legacy-alias')
    gov.set_proficiency_levels(conn, src, _levels('源'))
    all_rels = gov.list_relations(conn, dst)
    assert all_rels == []

    result = gov.merge_skill(conn, src, dst)
    assert result['moved_person_skills'] == 1
    assert result['revoked_duplicates'] == 1
    assert result['moved_requirements'] == 2

    holdings = conn.execute(
        'SELECT holder_party_id, skill_id, level, status FROM person_skills '
        'ORDER BY holder_party_id, id').fetchall()
    assert (1, dst, 3, 'unverified') in holdings
    holder2 = [h for h in holdings if h[0] == 2]
    assert any(h[1] == dst and h[2] == 4 for h in holder2)
    assert any(h[1] == src and h[3] == 'revoked' for h in holder2)

    reqs = list_skill_requirements(conn, skill_id=dst)
    assert len(reqs) == 2
    job_req = [r for r in reqs if r['scope_type'] == 'job'][0]
    assert job_req['min_level'] == 4 and job_req['is_critical'] == 1
    assert list_skill_requirements(conn, skill_id=src) == []

    assert gov.list_relations(conn, dst)[0]['from_skill_id'] == dst
    aliases = {r['normalized_alias'] for r in gov.list_aliases(conn, dst)}
    assert {'legacy-alias', '旧技能'} <= aliases
    assert len(gov.list_proficiency_levels(conn, dst)) == 5
    assert [r['label'] for r in gov.list_proficiency_levels(conn, dst)] == \
        ['源1', '源2', '源3', '源4', '源5']

    src_row = get_skill(conn, src)
    assert src_row['status'] == 'inactive'
    assert src_row['deprecated_at']
    assert src_row['merged_into_skill_id'] == dst
    with pytest.raises(SkillServiceError) as exc:
        gov.merge_skill(conn, src, other)
    assert exc.value.code == 'skill_deprecated'
    with pytest.raises(SkillServiceError) as exc:
        update_skill(conn, src, status='active')
    assert exc.value.code == 'skill_deprecated'
    with pytest.raises(SkillServiceError) as exc:
        update_skill(conn, src, parent_id=None)
    assert exc.value.code == 'skill_deprecated'
    # 幂等：终态下降低等级/启停
    assert update_skill(conn, src, description='终态说明')['skill_id'] == src


def test_merge_rejects_inactive_or_hierarchy_target(conn):
    parent = _skill(conn, 'PARENT')
    child = _skill(conn, 'CHILD', parent_id=parent)
    inactive = _skill(conn, 'OFF', status='inactive')
    with pytest.raises(SkillServiceError) as exc:
        gov.merge_skill(conn, child, parent)
    assert exc.value.code == 'skill_merge_target_invalid'
    with pytest.raises(SkillServiceError) as exc:
        gov.merge_skill(conn, parent, child)
    assert exc.value.code == 'skill_merge_target_invalid'
    with pytest.raises(SkillServiceError) as exc:
        gov.merge_skill(conn, parent, inactive)
    assert exc.value.code == 'skill_merge_target_invalid'


def test_retire_skill_constraints(conn):
    skill_id = _skill(conn, 'WELD')
    with pytest.raises(SkillServiceError) as exc:
        gov.retire_skill(conn, skill_id, '')
    assert exc.value.code == 'skill_retire_reason_required'
    add_skill_requirement(conn, skill_id, 'job', 1, min_level=2,
                          effective_start_date='2026-01-01')
    with pytest.raises(SkillServiceError) as exc:
        gov.retire_skill(conn, skill_id, '岗位取消')
    assert exc.value.code == 'skill_retire_has_active_references'
    # 要求已过期 → 可废弃
    conn.execute("UPDATE skill_requirements SET effective_end_date='2025-12-31'")
    result = gov.retire_skill(conn, skill_id, '岗位取消')
    assert result['status'] == 'inactive' and result['deprecated_at']
    with pytest.raises(SkillServiceError) as exc:
        gov.retire_skill(conn, skill_id, '再次废弃')
    assert exc.value.code == 'skill_deprecated'

    parent = _skill(conn, 'PARENT')
    _skill(conn, 'CHILD', parent_id=parent)
    with pytest.raises(SkillServiceError) as exc:
        gov.retire_skill(conn, parent, '含子技能')
    assert exc.value.code == 'skill_retire_has_active_references'


def test_external_mappings_crud(conn):
    skill_id = _skill(conn, 'WELD')
    with pytest.raises(SkillServiceError) as exc:
        gov.add_external_mapping(conn, skill_id, 'unknown', 'X1')
    assert exc.value.code == 'skill_external_taxonomy_invalid'
    created = gov.add_external_mapping(
        conn, skill_id, 'esco', 'ESCO-7212', external_name='Welder',
        confidence=0.9)
    with pytest.raises(SkillServiceError) as exc:
        gov.add_external_mapping(conn, skill_id, 'esco', 'ESCO-7212')
    assert exc.value.code == 'skill_external_mapping_duplicate'
    assert len(gov.list_external_mappings(conn, skill_id)) == 1
    assert gov.delete_external_mapping(conn, created['mapping_id'])[
        'deleted'] is True
    with pytest.raises(SkillServiceError) as exc:
        gov.delete_external_mapping(conn, created['mapping_id'])
    assert exc.value.code == 'skill_external_mapping_not_found'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
