# -*- coding: utf-8 -*-
"""人员旅程 / 旅程任务 / 离场阻断（HCM P1-2 §3.5 / SS17）单元测试。"""
import sqlite3

import pytest

from meta.services import journey_service as svc
from meta.tests.factories import hcm_p1_flow_fixture as fx
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

EVENT_JOURNEY_CREATED = 'journey.created'
EVENT_JOURNEY_COMPLETED = 'journey.completed'
EVENT_TASK_COMPLETED = 'journey.task_completed'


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
    conn = _tds.new_compat_conn()
    fx.create_flow_schema(conn)
    fx.create_outbox(conn)
    process_id = fx.seed_process_instance(conn, state='approved')
    conn.commit()
    yield conn, _DS(conn), process_id
    conn.close()


def _tasks(*specs):
    return [
        dict(task_code=code, task_name=name, assignee_role=role,
             due_date='2026-12-20', is_blocking=blocking)
        for code, name, role, blocking in specs
    ]


def test_create_journey_with_tasks(env):
    conn, ds, process_id = env
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='onboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=_tasks(('doc_collect', '收材料', 'hr', False),
                     ('account_create', '开账号', 'it', False)))

    assert created['status'] == 'draft'
    assert len(created['task_ids']) == 2
    journeys = fx.fetch_rows(conn, 'journeys', 'id = ?', [created['journey_id']])
    assert journeys[0]['journey_type'] == 'onboarding'
    assert len(fx.fetch_rows(conn, 'journey_tasks', 'journey_id = ?',
                             [created['journey_id']])) == 2
    assert len(fx.fetch_outbox(conn, EVENT_JOURNEY_CREATED)) == 1


def test_invalid_journey_type(env):
    conn, ds, process_id = env
    with pytest.raises(svc.JourneyError) as exc:
        svc.create_journey(
            ds, process_instance_id=process_id, journey_type='promotion',
            subject_party_id=9001, owner_party_id=8001,
            due_date='2026-12-20')
    assert exc.value.code == 'invalid_journey_type'


def test_closed_process_rejects_new_journey(env):
    conn, ds, process_id = env
    closed = fx.seed_process_instance(conn, state='completed')
    conn.commit()
    with pytest.raises(svc.JourneyError) as exc:
        svc.create_journey(
            ds, process_instance_id=closed, journey_type='offboarding',
            subject_party_id=9001, owner_party_id=8001,
            due_date='2026-12-20')
    assert exc.value.code == 'process_instance_closed'


def test_complete_task_is_idempotent(env):
    conn, ds, process_id = env
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='onboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=_tasks(('doc_collect', '收材料', 'hr', False)))
    task_id = created['task_ids'][0]

    first = svc.complete_task(ds, task_id, actor='hr')
    second = svc.complete_task(ds, task_id, actor='hr')

    assert first['changed'] is True
    assert second['changed'] is False
    assert len(fx.fetch_outbox(conn, EVENT_TASK_COMPLETED)) == 1


def test_offboarding_blocked_by_open_blocking_task(env):
    conn, ds, process_id = env
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='offboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=_tasks(('asset_return', '归还资产', 'it', True),
                     ('interview', '离职访谈', 'hr', False)))

    blockers = svc.open_blocking_tasks(ds, created['journey_id'])
    assert len(blockers) == 1

    with pytest.raises(svc.JourneyError) as exc:
        svc.complete_journey(ds, created['journey_id'])
    assert exc.value.code == 'blocking_tasks_open'
    assert len(fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)) == 0


def test_offboarding_completes_after_blocker_done(env):
    conn, ds, process_id = env
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='offboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=_tasks(('asset_return', '归还资产', 'it', True)))

    svc.complete_task(ds, created['task_ids'][0], actor='it')
    result = svc.complete_journey(ds, created['journey_id'], actor='hr')

    assert result['changed'] is True
    assert fx.fetch_rows(conn, 'journeys', 'id = ?',
                         [created['journey_id']])[0]['status'] == 'completed'
    assert len(fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)) == 1


def test_force_complete_records_open_blockers(env):
    conn, ds, process_id = env
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='offboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=_tasks(('asset_return', '归还资产', 'it', True)))

    result = svc.complete_journey(ds, created['journey_id'], force=True)
    assert result['changed'] is True
    events = fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)
    assert len(events) == 1
    assert '"forced": true' in events[0]['payload'].lower()


def test_complete_task_rejected_when_journey_closed(env):
    """journey_active 守卫：父旅程已结束，清单项不可再完成。"""
    conn, ds, process_id = env
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='onboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=_tasks(('doc_collect', '收材料', 'hr', False)))
    svc.complete_journey(ds, created['journey_id'], actor='hr')

    with pytest.raises(svc.JourneyError) as exc:
        svc.complete_task(ds, created['task_ids'][0], actor='hr')
    assert exc.value.code == 'journey_closed'


def test_complete_task_rejects_undeclared_transition(env):
    """transitions 声明外的状态不得被手写更新（单一真源校验）。"""
    conn, ds, process_id = env
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='onboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=_tasks(('doc_collect', '收材料', 'hr', False)))
    task_id = created['task_ids'][0]
    from meta.core.state_action import apply_state
    apply_state(ds, 'journey_task', 'journey_tasks', 'skip', task_id)

    with pytest.raises(svc.JourneyError) as exc:
        svc.complete_task(ds, task_id, actor='hr')
    assert exc.value.code == 'invalid_transition'