# -*- coding: utf-8 -*-
"""编制校验服务（HCM P1-2 C7 / C5 / R4）单元测试。"""
import pytest

from meta.services import headcount_check_service as svc
from meta.tests.factories import hcm_p1_flow_fixture as fx
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

EVENT_NAME = 'headcount.check_blocked'


class _DS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])


@pytest.fixture()
def env():
    conn = _p2_mem_conn()
    fx.create_flow_schema(conn)
    fx.create_outbox(conn)
    conn.commit()
    yield conn, _DS(conn)
    conn.close()


def _seed_home_employee_with_assignment(conn, treatment):
    employee_id = fx.seed_employee(conn, org_id=100, position='工程师')
    fx.seed_assignment(
        conn, home_employment_id=employee_id, host_org_id=200,
        headcount_treatment=treatment, start_date='2026-01-01',
        actual_end_date=None)
    conn.commit()
    return employee_id


def _occupied(ds, org_id):
    return svc.count_occupied(ds, org_id=org_id, as_of_date='2026-12-06')['occupied']


def test_home_only_does_not_add_host(env):
    conn, ds = env
    _seed_home_employee_with_assignment(conn, 'home_only')
    assert _occupied(ds, 100) == 1
    assert _occupied(ds, 200) == 0


def test_host_only_moves_headcount_to_host(env):
    conn, ds = env
    _seed_home_employee_with_assignment(conn, 'host_only')
    assert _occupied(ds, 100) == 0
    assert _occupied(ds, 200) == 1


def test_split_counts_both_sides(env):
    conn, ds = env
    _seed_home_employee_with_assignment(conn, 'split')
    assert _occupied(ds, 100) == 1
    assert _occupied(ds, 200) == 1


def test_excluded_removes_from_both(env):
    conn, ds = env
    _seed_home_employee_with_assignment(conn, 'excluded')
    assert _occupied(ds, 100) == 0
    assert _occupied(ds, 200) == 0


def test_block_warn_off_strength(env):
    conn, ds = env
    fx.seed_employee(conn, org_id=100)
    conn.commit()

    blocked = svc.headcount_check(
        ds, org_id=100, delta=1, as_of_date='2026-12-06',
        mode='block', budgeted_fte=1, checkpoint='onboarding')
    assert blocked['ok'] is False
    assert blocked['detail']['reason'] == 'exceeded'
    assert len(fx.fetch_outbox(conn, EVENT_NAME)) == 1

    warned = svc.headcount_check(
        ds, org_id=100, delta=1, as_of_date='2026-12-06',
        mode='warn', budgeted_fte=1, checkpoint='onboarding')
    assert warned['ok'] is True
    assert warned['detail']['warned'] is True

    off = svc.headcount_check(
        ds, org_id=100, delta=1, as_of_date='2026-12-06',
        mode='off', budgeted_fte=1, checkpoint='onboarding')
    assert off['ok'] is True
    assert off['detail']['reason'] == 'mode_off'


def test_no_budget_is_ok(env):
    conn, ds = env
    fx.seed_employee(conn, org_id=100)
    conn.commit()

    result = svc.headcount_check(
        ds, org_id=100, delta=5, as_of_date='2026-12-06', mode='block')
    assert result['ok'] is True
    assert result['detail']['reason'] == 'no_budget'


def test_admission_check_validates_checkpoint(env):
    conn, ds = env
    fx.seed_employee(conn, org_id=100)
    conn.commit()

    result = svc.admission_check(
        ds, checkpoint='external_admission', org_id=100, delta=0,
        as_of_date='2026-12-06', budgeted_fte=10)
    assert result['detail']['checkpoint'] == 'external_admission'

    with pytest.raises(ValueError):
        svc.admission_check(ds, checkpoint='unknown_point', org_id=100)


def test_position_filter(env):
    conn, ds = env
    fx.seed_employee(conn, org_id=100, position='工程师')
    fx.seed_employee(conn, org_id=100, position='设计师')
    conn.commit()

    counts = svc.count_occupied(
        ds, org_id=100, position='工程师', as_of_date='2026-12-06')
    assert counts['occupied'] == 1
    assert counts['home_employees'] == 1