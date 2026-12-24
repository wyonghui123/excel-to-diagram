# -*- coding: utf-8 -*-
"""[Skills T11] 绩效能力项只读读取技能等级与差距提示（不写技能表）。"""
# ALLOW_RAW_SQL: 本测试用隔离临时库建最小表并直接造数。

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core.tenant_context import tenant_scope
from meta.services import performance_admin_service as admin
from meta.tests import test_db_support as _tds
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

TABLES = ['employees', 'person_profiles', 'skills', 'skill_requirements',
          'person_skills']


@pytest.fixture(autouse=True)
def _tenant_context():
    with tenant_scope(1):
        yield


def test_competency_items_include_level_and_gap_hint():
    conn = _tds.new_compat_conn('perf_competency.db')
    create_tables(conn, TABLES)
    conn.execute(
        'INSERT INTO person_profiles (id, party_id, tenant_id) '
        'VALUES (11, 101, 1)')
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, "
        "org_id, position_id, status, hire_date, tenant_id) VALUES "
        "(21, 'E001', '张三', 11, 7, 5, 'active', '2024-01-01', 1)")
    conn.execute(
        "INSERT INTO skills (id, code, name, category, skill_type, status, "
        "requires_certification, tenant_id) VALUES "
        "(1, 'WELD', '焊接', 'trade', 'specialist', 'active', 0, 1)")
    conn.execute(
        "INSERT INTO skill_requirements (id, skill_id, scope_type, "
        "scope_id, min_level, is_mandatory, is_require_valid, is_critical, "
        "effective_start_date, tenant_id) VALUES "
        "(1, 1, 'position', 5, 3, 1, 1, 1, '2020-01-01', 1)")
    conn.execute(
        "INSERT INTO person_skills (holder_party_id, holder_ref_id, "
        "skill_id, level, declared_level, level_source, acquired_date, "
        "status, verification_status, source, tenant_id) VALUES "
        "(101, 21, 1, 2, 2, 'self_declared', '2026-01-01', 'valid', "
        "'verified', 'self_report', 1)")
    conn.commit()
    employee = {'id': 21, 'person_profile_id': 11, 'org_id': 7,
                'position_id': 5}
    items = admin._pull_competency_items(
        conn, employee, {'section_type': 'COMPETENCY'})
    assert len(items) == 1
    item = items[0]
    assert item['ref_id'] == 1
    assert item['title_snapshot'] == '焊接'
    assert '要求 3 级' in item['description_snapshot']
    assert '当前 2 级' in item['description_snapshot']
    assert '差距 1 级' in item['description_snapshot']
    assert item['target_snapshot'] == 3
    assert item['actual_snapshot'] == 2
    assert item['unit_snapshot'] == '级'
