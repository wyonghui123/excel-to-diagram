# -*- coding: utf-8 -*-
"""M1 验收：employment / assignment / probation 三层与生效段（规格 §3.5–§3.7 / C2 / C4 / C6）。

覆盖：
  - employment 同一员工唯一，但允许同一自然人同法人多段雇佣（Q1）；
  - assignment (employment_id, effective_start_date) 唯一，默认值与枚举校验；
  - 主职 / 兼岗共存（is_primary 由服务保证唯一，表级只约束枚举）；
  - probation 挂 assignment，延期产生新版本（生效日唯一历史）。
"""
# ALLOW_BROAD_RAISES: 约束违约双后端异常类型不同（sqlite3.IntegrityError / psycopg2），按消息判定。
import pytest

from meta.tests.factories import _hcm_helpers as h
from meta.tests.shared.schema_subset import create_tables

_TABLES = ['employees', 'employment', 'assignment', 'probation']


def _assert_constraint_violation(exc_info):
    msg = str(exc_info.value).lower()
    assert any(k in msg for k in ('unique', 'duplicate', 'check', 'constraint')), msg


def _prepare_schema(conn):
    create_tables(conn, _TABLES, with_indexes=True)


def _make_ds():
    from meta.tests.shared.db_schema import memory_template_conn
    return memory_template_conn(
        'hcm_employment_assignment', _prepare_schema, autocommit=False)


def _seed_employment(conn):
    h.seed(conn, 'employment', [
        {'id': 1, 'person_id': 100, 'employee_id': 11, 'legal_entity_id': 1,
         'employment_type': 'full_time', 'service_start_date': '2026-01-01',
         'status': 'active'},
        {'id': 2, 'person_id': 100, 'employee_id': 12, 'legal_entity_id': 1,
         'employment_type': 'part_time', 'service_start_date': '2026-03-01',
         'status': 'active'},
    ])


def test_employment_employee_unique_but_person_can_have_multiple():
    conn = _make_ds()
    _seed_employment(conn)

    # Q1：同一自然人、同一法人，允许两段雇佣
    assert conn.execute(
        'SELECT COUNT(*) FROM employment WHERE person_id = 100').fetchone()[0] == 2

    with pytest.raises(Exception) as exc_info:
        h.seed(conn, 'employment', [
            {'id': 3, 'person_id': 101, 'employee_id': 11, 'legal_entity_id': 1,
             'employment_type': 'full_time', 'service_start_date': '2026-05-01',
             'status': 'planned'}])
    _assert_constraint_violation(exc_info)


def test_assignment_unique_effective_start_and_defaults():
    conn = _make_ds()
    _seed_employment(conn)
    h.seed(conn, 'assignment', [
        {'id': 1, 'employment_id': 1, 'org_unit_id': 10,
         'effective_start_date': '2026-01-01'},
    ])
    row = conn.execute(
        'SELECT fte, assignment_type, is_primary, status, probation_status, source '
        'FROM assignment WHERE id = 1').fetchone()
    assert row == (1.0, 'primary', 0, 'planned', 'none', 'hire')

    with pytest.raises(Exception) as exc_info:
        h.seed(conn, 'assignment', [
            {'id': 2, 'employment_id': 1, 'org_unit_id': 10,
             'effective_start_date': '2026-01-01'}])
    _assert_constraint_violation(exc_info)


def test_assignment_type_enum_and_secondary_coexistence():
    conn = _make_ds()
    _seed_employment(conn)
    h.seed(conn, 'assignment', [
        {'id': 1, 'employment_id': 1, 'org_unit_id': 10, 'is_primary': 1,
         'assignment_type': 'primary', 'status': 'active',
         'effective_start_date': '2026-01-01'},
        {'id': 2, 'employment_id': 1, 'org_unit_id': 11, 'is_primary': 0,
         'assignment_type': 'secondment', 'status': 'active',
         'effective_start_date': '2026-04-01'},
    ])
    primary_count = conn.execute(
        "SELECT COUNT(*) FROM assignment WHERE employment_id = 1 AND is_primary = 1"
    ).fetchone()[0]
    assert primary_count == 1

    with pytest.raises(Exception) as exc_info:
        h.seed(conn, 'assignment', [
            {'id': 3, 'employment_id': 2, 'org_unit_id': 12,
             'assignment_type': 'acting', 'status': 'active',
             'effective_start_date': '2026-04-01'}])
    _assert_constraint_violation(exc_info)


def test_probation_extension_creates_new_effective_version():
    conn = _make_ds()
    _seed_employment(conn)
    h.seed(conn, 'assignment', [
        {'id': 1, 'employment_id': 1, 'org_unit_id': 10, 'is_primary': 1,
         'assignment_type': 'primary', 'status': 'active',
         'effective_start_date': '2026-01-01'},
    ])
    h.seed(conn, 'probation', [
        {'id': 1, 'assignment_id': 1, 'start_date': '2026-01-01',
         'review_date': '2026-04-01', 'outcome': 'extended', 'extended_count': 1,
         'effective_start_date': '2026-01-01'},
    ])

    # 延期：封口旧周期，开新周期
    h.update_row(conn, 'probation', {'effective_end_date': '2026-03-31'},
                 {'assignment_id': 1, 'effective_start_date': '2026-01-01'})
    h.seed(conn, 'probation', [
        {'id': 2, 'assignment_id': 1, 'start_date': '2026-04-01',
         'review_date': '2026-07-01', 'outcome': 'pending', 'extended_count': 1,
         'effective_start_date': '2026-04-01', 'effective_sequence': 2},
    ])
    current = conn.execute(
        'SELECT outcome FROM probation WHERE assignment_id = 1 '
        'AND effective_end_date IS NULL').fetchall()
    assert [row[0] for row in current] == ['pending']

    with pytest.raises(Exception) as exc_info:
        h.seed(conn, 'probation', [
            {'id': 3, 'assignment_id': 1, 'start_date': '2026-04-01',
             'review_date': '2026-07-01', 'outcome': 'pending',
             'effective_start_date': '2026-04-01'}])
    _assert_constraint_violation(exc_info)

    with pytest.raises(Exception) as exc_info:
        h.seed(conn, 'probation', [
            {'id': 4, 'assignment_id': 1, 'start_date': '2026-10-01',
             'review_date': '2027-01-01', 'outcome': 'cancelled',
             'effective_start_date': '2026-10-01'}])
    _assert_constraint_violation(exc_info)


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
