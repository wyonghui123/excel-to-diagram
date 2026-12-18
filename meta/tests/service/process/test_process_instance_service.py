# -*- coding: utf-8 -*-
"""业务流程实例四态状态机（HCM P1-2 §5.6）单元测试。"""
import pytest

from meta.services import process_instance_service as svc
from meta.tests.factories import hcm_p1_flow_fixture as fx
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

EVENT_CREATED = 'process_instance.created'
EVENT_CHANGED = 'process_instance.state_changed'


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


def _row(conn, pid):
    return fx.fetch_rows(conn, 'process_instances', 'id = ?', [pid])[0]


def _advance(ds, pid, *states, **kwargs):
    result = None
    for state in states:
        result = svc.transition_state(ds, pid, state, **kwargs)
    return result


def test_create_defaults_to_draft(env):
    conn, ds = env
    created = svc.create_process_instance(
        ds, process_type='onboarding', title='新员工入职')
    assert created['state'] == 'draft'
    assert _row(conn, created['id'])['state'] == 'draft'
    assert len(fx.fetch_outbox(conn, EVENT_CREATED)) == 1


def test_happy_path_to_completed(env):
    conn, ds = env
    pid = svc.create_process_instance(
        ds, process_type='onboarding', title='新员工入职')['id']

    _advance(ds, pid, 'in_progress', 'pending_approval', 'approved')
    svc.transition_state(ds, pid, 'approved_waiting',
                         effective_date='2026-12-10')
    _advance(ds, pid, 'processing', 'completed')

    row = _row(conn, pid)
    assert row['state'] == 'completed'
    assert row['completed_at']
    assert len(fx.fetch_outbox(conn, EVENT_CHANGED)) == 6


def test_approved_waiting_requires_effective_date(env):
    conn, ds = env
    pid = svc.create_process_instance(
        ds, process_type='transfer', title='调动')['id']
    _advance(ds, pid, 'in_progress', 'pending_approval', 'approved')

    with pytest.raises(svc.ProcessStateError) as exc:
        svc.transition_state(ds, pid, 'approved_waiting')
    assert exc.value.code == 'effective_date_required'


def test_failed_requires_failed_step(env):
    conn, ds = env
    pid = svc.create_process_instance(
        ds, process_type='mobility', title='外派')['id']
    _advance(ds, pid, 'in_progress', 'pending_approval', 'approved')
    svc.transition_state(ds, pid, 'approved_waiting',
                         effective_date='2026-12-10')

    with pytest.raises(svc.ProcessStateError) as exc:
        svc.transition_state(ds, pid, 'failed')
    assert exc.value.code == 'failed_step_required'


def test_failed_reactivated_processing(env):
    conn, ds = env
    pid = svc.create_process_instance(
        ds, process_type='mobility', title='外派')['id']
    _advance(ds, pid, 'in_progress', 'pending_approval', 'approved')
    svc.transition_state(ds, pid, 'approved_waiting',
                         effective_date='2026-12-10')
    svc.transition_state(ds, pid, 'failed',
                         failed_step='create_assignment', is_retryable=True)

    row = _row(conn, pid)
    assert row['state'] == 'failed'
    assert row['failed_step'] == 'create_assignment'
    assert row['is_retryable'] == 1

    _advance(ds, pid, 'reactivated', 'processing')
    assert _row(conn, pid)['state'] == 'processing'


def test_invalid_transition_rejected(env):
    conn, ds = env
    pid = svc.create_process_instance(
        ds, process_type='onboarding', title='入职')['id']
    with pytest.raises(svc.ProcessStateError) as exc:
        svc.transition_state(ds, pid, 'completed')
    assert exc.value.code == 'invalid_transition'


def test_same_state_is_idempotent(env):
    conn, ds = env
    pid = svc.create_process_instance(
        ds, process_type='onboarding', title='入职')['id']
    svc.transition_state(ds, pid, 'in_progress')
    again = svc.transition_state(ds, pid, 'in_progress')

    assert again['changed'] is False
    assert _row(conn, pid)['state'] == 'in_progress'
    assert len(fx.fetch_outbox(conn, EVENT_CHANGED)) == 1


def test_rejected_is_terminal(env):
    conn, ds = env
    pid = svc.create_process_instance(
        ds, process_type='onboarding', title='入职')['id']
    _advance(ds, pid, 'in_progress', 'pending_approval', 'rejected')
    with pytest.raises(svc.ProcessStateError) as exc:
        svc.transition_state(ds, pid, 'approved')
    assert exc.value.code == 'invalid_transition'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
