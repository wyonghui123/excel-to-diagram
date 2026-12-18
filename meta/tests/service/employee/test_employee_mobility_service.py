# -*- coding: utf-8 -*-
"""全球外派完结 / 回国计划联动（HCM P1-1 §5.3）单元测试。"""
import json
import pytest

from meta.services import employee_mobility_service as svc
from meta.tests.factories import hcm_p1_mobility_fixture as fx
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

EVENT_NAME = 'global_assignment.completed'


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
    fx.create_schema(conn)
    fx.create_outbox(conn)
    conn.commit()
    yield conn, _DS(conn)
    conn.close()


def _completed_events(conn):
    return fx.fetch_outbox(conn, EVENT_NAME)


def test_complete_restores_headcount_for_host_only(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(
        conn, status='active', headcount_treatment='host_only',
        expected_end_date='2026-12-31')
    fx.seed_repatriation_plan(
        conn, global_assignment_id=assignment_id,
        planned_return_date='2026-12-01')
    conn.commit()

    result = svc.complete_global_assignment(
        ds, assignment_id, as_of='2026-12-06', actor='hr')

    assert result['completed'] is True
    assert result['status'] == 'completed'
    assert result['headcount_restore']['release_host'] is True
    assert result['headcount_restore']['resume_home'] is True

    assignment = fx.get_global_assignment(conn, assignment_id)
    assert assignment['status'] == 'completed'
    assert assignment['actual_end_date'] == '2026-12-06'
    # C9：原编制口径字段不得被覆盖
    assert assignment['headcount_treatment'] == 'host_only'

    events = _completed_events(conn)
    assert len(events) == 1
    payload = json.loads(events[0]['payload'])
    assert payload['assignment_id'] == assignment_id
    assert payload['headcount_treatment'] == 'host_only'
    assert payload['headcount_restore']['release_host'] is True
    assert payload['headcount_restore']['treatment_after'] == 'home_only'
    assert payload['completed_by'] == 'hr'


def test_complete_home_only_has_no_headcount_action(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(
        conn, headcount_treatment='home_only')
    fx.seed_repatriation_plan(
        conn, global_assignment_id=assignment_id,
        planned_return_date='2026-11-01')
    conn.commit()

    result = svc.complete_global_assignment(ds, assignment_id, as_of='2026-12-06')

    restore = result['headcount_restore']
    assert restore['release_host'] is False
    assert restore['resume_home'] is False


def test_complete_without_plan_rejected(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn)
    conn.commit()

    with pytest.raises(svc.MobilityError) as exc:
        svc.complete_global_assignment(ds, assignment_id, as_of='2026-12-06')
    assert exc.value.code == 'repatriation_plan_missing'


def test_complete_before_planned_return_rejected(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn)
    fx.seed_repatriation_plan(
        conn, global_assignment_id=assignment_id,
        planned_return_date='2026-12-31')
    conn.commit()

    with pytest.raises(svc.MobilityError) as exc:
        svc.complete_global_assignment(ds, assignment_id, as_of='2026-12-06')
    assert exc.value.code == 'return_not_reached'
    assert fx.get_global_assignment(conn, assignment_id)['status'] == 'active'


def test_waiver_requires_reason(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn)
    conn.commit()

    with pytest.raises(svc.MobilityError) as exc:
        svc.complete_global_assignment(
            ds, assignment_id, as_of='2026-12-06', waived=True)
    assert exc.value.code == 'waiver_reason_required'


def test_waiver_with_reason_completes_without_plan(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn)
    conn.commit()

    result = svc.complete_global_assignment(
        ds, assignment_id, as_of='2026-12-06', waived=True,
        waived_reason='员工提前终止外派并直接离职')

    assert result['completed'] is True
    payload = json.loads(_completed_events(conn)[0]['payload'])
    assert payload['waived'] is True
    assert payload['waived_reason'] == '员工提前终止外派并直接离职'


def test_draft_assignment_not_closable(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='draft')
    conn.commit()

    with pytest.raises(svc.MobilityError) as exc:
        svc.complete_global_assignment(ds, assignment_id, as_of='2026-12-06')
    assert exc.value.code == 'assignment_not_closable'


def test_already_completed_is_idempotent(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(
        conn, status='completed', actual_end_date='2026-11-20')
    conn.commit()

    result = svc.complete_global_assignment(ds, assignment_id, as_of='2026-12-06')

    assert result['completed'] is False
    assert result['reason'] == 'already_completed'
    assert result['event_id'] is None
    assert _completed_events(conn) == []


def test_missing_assignment_rejected(env):
    _conn, ds = env
    with pytest.raises(svc.MobilityError) as exc:
        svc.complete_global_assignment(ds, 999999, as_of='2026-12-06')
    assert exc.value.code == 'assignment_not_found'


def test_mark_pending_return_moves_and_reports_missing_plan(env):
    conn, ds = env
    movable = fx.seed_global_assignment(
        conn, status='active', expected_end_date='2026-12-20')
    fx.seed_repatriation_plan(
        conn, global_assignment_id=movable, planned_return_date='2026-12-15')
    no_plan = fx.seed_global_assignment(
        conn, status='active', expected_end_date='2026-12-18')
    far_future = fx.seed_global_assignment(
        conn, status='active', expected_end_date='2027-06-01')
    conn.commit()

    result = svc.mark_pending_return(
        ds, tenant_id=1, as_of='2026-12-06', lead_days=30)

    assert result['moved'] == 1
    assert result['assignment_ids'] == [movable]
    assert result['missing_plan_ids'] == [no_plan]
    assert fx.get_global_assignment(conn, movable)['status'] == 'pending_return'
    assert fx.get_global_assignment(conn, no_plan)['status'] == 'active'
    assert fx.get_global_assignment(conn, far_future)['status'] == 'active'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
