# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: SLA 事件用例需要把 stage_entered_at 回拨到历史时点。
import pytest
"""B2-T13 事件口径（§12.7 冻结，D15）：10 个事件名 + 载荷最小键集。"""

import json

from meta.core.state_action import apply_state
from meta.services.offer_service import (
    accept_offer,
    decline_offer,
    mark_issued,
    submit_offer,
)
from meta.services.recruiting_service import (
    close_interview,
    move_application_stage,
    purge_candidate,
    reschedule_interview,
    schedule_interview,
    scan_stage_sla,
)


def _decode(value):
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value or '{}')


def _event(db, object_type, event_type):
    rows = db.ds.query(
        'SELECT * FROM change_events WHERE object_type = ? AND event_type = ? '
        'ORDER BY id DESC', [object_type, event_type])
    assert rows, 'missing event {0}/{1}'.format(object_type, event_type)
    payload = _decode(rows[0]['new_values'])
    return rows[0], payload


def test_application_and_stage_events(db, make_application):
    application = make_application()

    _, created = _event(db, 'job_application', 'application_created')
    assert set(created) >= {'candidate_id', 'requisition_id', 'attempt_no'}
    assert created['requisition_id'] is not None

    move_application_stage(db.ds, [application['id']], 'REJECTED',
                           reason_code='SALARY_MISMATCH', note='预算不匹配')
    _, changed = _event(db, 'job_application', 'stage_changed')
    assert changed['stage'] == 'REJECTED'
    assert changed['reason_code'] == 'SALARY_MISMATCH'

    row = db.ds.query(
        'SELECT old_values FROM change_events WHERE object_type = ? '
        "AND event_type = 'stage_changed' ORDER BY id DESC LIMIT 1",
        ['job_application'])[0]
    assert _decode(row['old_values'])['stage'] == 'APPLIED'


def test_interview_events_round_schedule_reschedule_cancel(db, make_application,
                                                           recruiting_seed):
    application = make_application()
    scheduled = schedule_interview(db.ds, {
        'application_id': application['id'],
        'mode': 'VIDEO',
        'scheduled_start': '2026-12-20 10:00:00',
        'scheduled_end': '2026-12-20 11:00:00',
        'interviewer_id': recruiting_seed['user_id'],
    })

    _, payload = _event(db, 'interview', 'interview_scheduled')
    assert payload['round_no'] == 1
    assert payload['scheduled_start'] == '2026-12-20 10:00:00'

    reschedule_interview(db.ds, scheduled['id'],
                         scheduled_start='2026-12-21 10:00:00',
                         scheduled_end='2026-12-21 11:00:00')
    _, payload = _event(db, 'interview', 'interview_rescheduled')
    assert payload['scheduled_start'] == '2026-12-21 10:00:00'
    assert payload['reschedule_count'] == 1

    close_interview(db.ds, scheduled['id'],
                    cancel_reason_code='INTERVIEWER_UNAVAILABLE')
    _, payload = _event(db, 'interview', 'interview_cancelled')
    assert payload['cancel_reason_code'] == 'INTERVIEWER_UNAVAILABLE'


def test_offer_events_issued_accepted_declined(db, make_issued_offer,
                                               recruiting_seed):
    issued = make_issued_offer()
    _, payload = _event(db, 'offer', 'offer_issued')
    assert payload['revision_no'] == 1
    assert str(payload['expires_on'])[:10] == '2026-12-31'

    accepted = accept_offer(db.ds, issued['offer_id'])
    _, payload = _event(db, 'offer', 'offer_accepted')
    assert payload['hire_employee_id'] == accepted['employee_id']


def test_offer_declined_event(db, make_issued_offer):
    issued = make_issued_offer()
    decline_offer(db.ds, issued['offer_id'], decline_reason_code='COMPETING_OFFER')

    _, payload = _event(db, 'offer', 'offer_declined')
    assert payload['decline_reason_code'] == 'COMPETING_OFFER'


def test_candidate_anonymized_and_stage_sla_events(db, make_candidate,
                                                   make_application):
    candidate = make_candidate()
    purge_candidate(db.ds, candidate['id'], reason='retention_expired')

    _, payload = _event(db, 'candidate', 'candidate_anonymized')
    assert payload['candidate_no']
    assert payload['candidate_no'] != candidate['candidate_no']
    assert payload['anonymized_at']

    application = make_application(candidate_id=make_candidate()['id'])
    db.conn.execute(
        "UPDATE job_applications SET stage_entered_at = '2026-12-01 00:00:00' "
        'WHERE id = ?', [application['id']])
    db.conn.commit()
    scan_stage_sla(db.ds, as_of_date='2026-12-20 00:00:00')

    _, payload = _event(db, 'job_application', 'stage_sla_breached')
    assert payload['stage'] == 'APPLIED'
    assert payload['days_in_stage'] == 19


def test_offer_submit_does_not_emit_frozen_event(db, make_offer):
    created = make_offer()
    submit_offer(db.ds, created['offer_id'], actor='b2.tester')
    apply_state(db.ds, 'offer', 'offers', 'approve', created['offer_id'])
    mark_issued(db.ds, created['offer_id'], actor='b2.tester')

    # 审批动作本身不写 Frozen 事件集之外的噪音；issued 只发一次
    rows = db.ds.query(
        "SELECT id FROM change_events WHERE object_type = 'offer' "
        "AND event_type = 'offer_issued'")
    assert len(rows) == 1


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
