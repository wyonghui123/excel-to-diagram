"""流程终态 → 旅程状态同步桥（PTOM J4）单元测试。

覆盖: 声明式映射 / 无阻断完成 / 阻断 enforce 拒绝（终态前校验）/ warn 放行+审计 /
cancel 映射 / force 权限+审计 / 幂等重放 / outbox 行事件形态。
"""
import json

import pytest

from meta.services import journey_bridge as bridge
from meta.services import journey_service as svc
from meta.services import process_instance_service as pi
from meta.tests import test_db_support as _tds
from meta.tests.factories import hcm_p1_flow_fixture as fx


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


pytestmark = pytest.mark.unit

EVENT_JOURNEY_COMPLETED = 'journey.completed'
EVENT_PROCESS_CHANGED = 'process_instance.state_changed'


class _DS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])

    def commit(self):
        self.conn.commit()


@pytest.fixture()
def env():
    conn = _tds.new_compat_conn()
    fx.create_flow_schema(conn)
    fx.create_outbox(conn)
    fx.create_audit_schema(conn)
    conn.commit()
    yield conn, _DS(conn)
    conn.close()


def _offboarding_with_blocker(ds, process_id):
    return svc.create_journey(
        ds, process_instance_id=process_id, journey_type='offboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=[
            dict(task_code='asset_return', task_name='归还资产',
                 assignee_role='it', due_date='2026-12-20', is_blocking=True),
            dict(task_code='other', task_name='离职访谈',
                 assignee_role='hr', due_date='2026-12-20', is_blocking=False),
        ])


def _onboarding(ds, process_id):
    return svc.create_journey(
        ds, process_instance_id=process_id, journey_type='onboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20',
        tasks=[dict(task_code='qualification_archive', task_name='收材料',
                    assignee_role='hr', due_date='2026-12-20',
                    is_blocking=False)])


def test_config_maps_terminal_process_states():
    assert bridge.action_for_process_state('completed') == 'complete'
    for state in ('rejected', 'withdrawn', 'cancelled', 'corrected', 'reversed'):
        assert bridge.action_for_process_state(state) == 'cancel'
    assert bridge.action_for_process_state('processing') is None
    assert bridge.resolve_gate_mode() == 'enforce'


def test_gate_mode_supports_tenant_override_and_validation():
    cfg = {'blocking_gate': {'default': 'enforce', 'tenants': {'2': 'warn'}}}
    assert bridge.resolve_gate_mode(1, config=cfg) == 'enforce'
    assert bridge.resolve_gate_mode(2, config=cfg) == 'warn'
    assert bridge.resolve_gate_mode(1, config=cfg, override='warn') == 'warn'
    with pytest.raises(svc.JourneyError) as exc:
        bridge.resolve_gate_mode(1, config=cfg, override='lenient')
    assert exc.value.code == 'invalid_blocking_gate'


def test_process_completed_completes_journey_and_is_idempotent(env):
    conn, ds = env
    process_id = fx.seed_process_instance(conn, state='processing')
    conn.commit()
    created = _onboarding(ds, process_id)

    result = pi.transition_state(ds, process_id, 'completed',
                                 actor='hr-op')
    assert result['changed'] is True

    journey = fx.fetch_rows(conn, 'journeys', 'id = ?',
                            [created['journey_id']])[0]
    assert journey['status'] == 'completed'
    events = fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)
    assert len(events) == 1
    assert '"forced": false' in events[0]['payload'].lower()

    # 幂等重放同一事件：不重复完成、不新增 journey.completed 事件
    replay = bridge.handle_outbox_event(ds, EVENT_PROCESS_CHANGED, {
        'entity_id': process_id,
        'payload': json.dumps({
            'process_instance_id': process_id, 'to_state': 'completed'}),
    })
    assert replay['action'] == 'complete'
    assert replay['results'][0]['changed'] is False
    assert len(fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)) == 1


def test_completed_blocked_by_open_blocking_task_before_state_change(env):
    conn, ds = env
    process_id = fx.seed_process_instance(conn, state='processing')
    conn.commit()
    created = _offboarding_with_blocker(ds, process_id)

    with pytest.raises(svc.JourneyError) as exc:
        pi.transition_state(ds, process_id, 'completed', actor='hr-op')
    assert exc.value.code == 'blocking_tasks_open'

    # 终态前校验：流程状态未被推进，旅程仍 open，无 completed 事件
    process = fx.fetch_rows(conn, 'process_instances', 'id = ?', [process_id])[0]
    assert process['state'] == 'processing'
    journey = fx.fetch_rows(conn, 'journeys', 'id = ?',
                            [created['journey_id']])[0]
    assert journey['status'] == 'draft'
    assert len(fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)) == 0


def test_process_completed_passes_after_blocker_completed(env):
    conn, ds = env
    process_id = fx.seed_process_instance(conn, state='processing')
    conn.commit()
    created = _offboarding_with_blocker(ds, process_id)
    svc.complete_task(ds, created['task_ids'][0], actor='it')

    pi.transition_state(ds, process_id, 'completed', actor='hr-op')

    journey = fx.fetch_rows(conn, 'journeys', 'id = ?',
                            [created['journey_id']])[0]
    assert journey['status'] == 'completed'
    assert len(fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)) == 1


def test_warn_gate_logs_audits_and_forces_completion(env):
    conn, ds = env
    process_id = fx.seed_process_instance(conn, state='processing')
    conn.commit()
    created = _offboarding_with_blocker(ds, process_id)

    result = bridge.on_process_state(ds, {
        'process_instance_id': process_id, 'to_state': 'completed',
    }, gate_mode='warn')
    assert result['action'] == 'complete'
    assert result['results'][0]['changed'] is True

    journey = fx.fetch_rows(conn, 'journeys', 'id = ?',
                            [created['journey_id']])[0]
    assert journey['status'] == 'completed'
    events = fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)
    assert len(events) == 1
    payload = json.loads(events[0]['payload'])
    assert payload['forced'] is True
    assert payload['open_blocking_tasks']
    audits = fx.fetch_rows(conn, 'audit_logs',
                           'object_type = ? AND action = ?',
                           ['journey', 'force_complete'])
    assert len(audits) == 1


def test_process_rejected_cancels_journey_and_open_tasks(env):
    conn, ds = env
    process_id = fx.seed_process_instance(conn, state='pending_approval')
    conn.commit()
    created = svc.create_journey(
        ds, process_instance_id=process_id, journey_type='onboarding',
        subject_party_id=9001, owner_party_id=8001, due_date='2026-12-20')

    pi.transition_state(ds, process_id, 'rejected', actor='approver')

    journey = fx.fetch_rows(conn, 'journeys', 'id = ?',
                            [created['journey_id']])[0]
    assert journey['status'] == 'cancelled'
    tasks = fx.fetch_rows(conn, 'journey_tasks', 'journey_id = ?',
                          [created['journey_id']])
    assert tasks and all(t['status'] == 'cancelled' for t in tasks)
    assert len(fx.fetch_outbox(conn, EVENT_JOURNEY_COMPLETED)) == 0


def test_force_requires_permission_and_audit(env):
    conn, ds = env
    process_id = fx.seed_process_instance(conn, state='approved')
    conn.commit()
    created = _offboarding_with_blocker(ds, process_id)

    with pytest.raises(svc.JourneyError) as exc:
        svc.complete_journey(ds, created['journey_id'], force=True,
                             actor='hr-op')
    assert exc.value.code == 'permission_denied'
    assert fx.fetch_rows(conn, 'journeys', 'id = ?',
                         [created['journey_id']])[0]['status'] == 'draft'

    result = svc.complete_journey(
        ds, created['journey_id'], force=True, actor='hr-admin',
        actor_permissions={'journey:force_complete'}, remark='紧急离场')
    assert result['changed'] is True
    audits = fx.fetch_rows(conn, 'audit_logs',
                           'object_type = ? AND action = ?',
                           ['journey', 'force_complete'])
    assert len(audits) == 1
    assert '紧急离场' in (audits[0]['extra_data'] or '')
