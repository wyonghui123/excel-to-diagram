# -*- coding: utf-8 -*-
"""M1 验收：job_family / job_grade / position 主数据（规格 §3.3 / §3.4）。

覆盖：
  - 职务族 / 职级编码租户内唯一，状态仅 active / inactive；
  - 职位编码唯一，容量与编制上限有默认值；
  - hiring_status / status 仅允许规格枚举；
  - 职位通过 job_family_code / job_grade_code 引用主数据，不冗余名称。
"""
import sqlite3

import pytest

from meta.tests.factories import _hcm_helpers as h
from meta.tests.shared.schema_subset import create_tables


def _make_ds():
    conn = h.connect()
    create_tables(conn, ['org_unit', 'job_family', 'job_grade', 'position'],
                  with_indexes=True)
    h.seed(conn, 'org_unit', [
        {'id': 1, 'code': 'HQ', 'name': '总部', 'org_type': 'company'},
    ])
    return conn


def test_job_family_code_unique_and_status_enum():
    conn = _make_ds()
    h.seed(conn, 'job_family', [
        {'code': 'ENG', 'name': '研发'},
        {'code': 'SALES', 'name': '销售'},
    ])
    assert conn.execute('SELECT COUNT(*) FROM job_family').fetchone()[0] == 2

    with pytest.raises(sqlite3.IntegrityError):
        h.seed(conn, 'job_family', [{'code': 'ENG', 'name': '重复'}])

    with pytest.raises(sqlite3.IntegrityError):
        h.seed(conn, 'job_family', [
            {'code': 'OPS', 'name': '运营', 'status': 'disabled'}])


def test_job_grade_level_and_unique_code():
    conn = _make_ds()
    h.seed(conn, 'job_grade', [
        {'code': 'P5', 'name': 'P5', 'level': 5},
        {'code': 'P6', 'name': 'P6', 'level': 6},
    ])
    levels = [row[0] for row in conn.execute(
        'SELECT level FROM job_grade ORDER BY level').fetchall()]
    assert levels == [5, 6]

    with pytest.raises(sqlite3.IntegrityError):
        h.seed(conn, 'job_grade', [{'code': 'P5', 'name': '重复', 'level': 5}])


def test_position_defaults_and_enum_checks():
    conn = _make_ds()
    h.seed(conn, 'position', [
        {'code': 'POS-001', 'title': '后端工程师', 'org_unit_id': 1,
         'job_family_code': 'ENG', 'job_grade_code': 'P5'},
    ])
    row = conn.execute(
        'SELECT fte_capacity, headcount_limit, hiring_status, status '
        'FROM position WHERE code = ?', ('POS-001',)).fetchone()
    assert row == (1.0, 1, 'open', 'active')

    with pytest.raises(sqlite3.IntegrityError):
        h.seed(conn, 'position', [
            {'code': 'POS-001', 'title': '重复编码', 'org_unit_id': 1}])

    with pytest.raises(sqlite3.IntegrityError):
        h.seed(conn, 'position', [
            {'code': 'POS-002', 'title': '非法招聘状态', 'org_unit_id': 1,
             'hiring_status': 'paused'}])


def test_position_inactive_status_allowed_and_reference_visible():
    conn = _make_ds()
    h.seed(conn, 'position', [
        {'code': 'POS-010', 'title': '历史岗位', 'org_unit_id': 1,
         'status': 'inactive', 'hiring_status': 'closed', 'headcount_limit': 0,
         'job_grade_code': 'P5'},
    ])
    row = conn.execute(
        'SELECT status, hiring_status, headcount_limit, job_grade_code '
        'FROM position WHERE code = ?', ('POS-010',)).fetchone()
    assert row == ('inactive', 'closed', 0, 'P5')