# -*- coding: utf-8 -*-
import pytest
"""B2-T4 面试服务（§2.5 / §3.1）。

覆盖：排期（round_no 自增 / 申请阶段投影 INTERVIEW / 参与者行）、面试官时间冲突、
改期 reschedule_count、提交反馈 SCHEDULED→COMPLETED、取消需原因码、no_show。
"""

from meta.services.recruiting_service import (
    close_interview,
    reschedule_interview,
    schedule_interview,
    submit_interview_feedback,
)
from meta.tests.service.recruiting.conftest import INTERVIEWER_ID, PANEL_ID


def _schedule(db, application_id, **overrides):
    payload = {
        'application_id': application_id,
        'mode': 'ONSITE',
        'scheduled_start': '2026-02-03 10:00:00',
        'scheduled_end': '2026-02-03 11:00:00',
        'interviewer_id': INTERVIEWER_ID,
    }
    payload.update(overrides)
    return schedule_interview(db.ds, payload)


def test_schedule_interview_projects_stage(db, make_application):
    application = make_application()
    result = _schedule(db, application['id'])

    assert result['id']
    assert result['round_no'] == 1
    assert result['status'] == 'SCHEDULED'
    assert result['projected_stage']['to'] == 'INTERVIEW'

    # §2.5.1：主面试官唯一由 interviews.interviewer_id 承载，不落参与者行
    participants = db.ds.query(
        'SELECT * FROM interview_participants WHERE interview_id = ?', [result['id']])
    assert participants == []

    # 追加面试委员 → 只增 interview_participants 行（role=PANEL）
    extra = _schedule(db, application['id'], scheduled_start='2026-02-07 10:00:00',
                      scheduled_end='2026-02-07 11:00:00', participant_ids=[PANEL_ID])
    panel = db.ds.query(
        'SELECT * FROM interview_participants WHERE interview_id = ?', [extra['id']])
    assert len(panel) == 1
    assert panel[0]['interviewer_id'] == PANEL_ID
    assert panel[0]['role'] == 'PANEL'


def test_second_round_auto_increments(db, make_application):
    application = make_application()
    _schedule(db, application['id'])
    second = _schedule(db, application['id'], scheduled_start='2026-02-04 10:00:00',
                       scheduled_end='2026-02-04 11:00:00')
    assert second['round_no'] == 2


def test_interviewer_conflict_rejected(db, make_application):
    first = make_application()
    second = make_application()
    _schedule(db, first['id'])
    try:
        _schedule(db, second['id'], scheduled_start='2026-02-03 10:30:00',
                  scheduled_end='2026-02-03 11:30:00')
        assert False, '同一面试官时间重叠应被拒绝'
    except ValueError as error:
        assert 'INTERVIEWER_CONFLICT' in str(error)


def test_reschedule_increments_count(db, make_application):
    application = make_application()
    scheduled = _schedule(db, application['id'])
    moved = reschedule_interview(db.ds, scheduled['id'],
                                 scheduled_start='2026-02-05 14:00:00',
                                 scheduled_end='2026-02-05 15:00:00',
                                 reason='候选人临时有事')
    assert moved['reschedule_count'] == 1
    assert moved['scheduled_start'] == '2026-02-05 14:00:00'


def test_submit_feedback_completes_interview(db, make_application):
    application = make_application()
    scheduled = _schedule(db, application['id'])
    result = submit_interview_feedback(db.ds, scheduled['id'], score=4,
                                       recommendation='YES', feedback='基础扎实')
    assert result['status'] == 'COMPLETED'

    row = db.ds.query('SELECT * FROM interviews WHERE id = ?', [scheduled['id']])[0]
    assert row['score'] == 4
    assert row['recommendation'] == 'YES'

    # 已完成的面试不得重复提交
    try:
        submit_interview_feedback(db.ds, scheduled['id'], score=5)
        assert False, '非 SCHEDULED 状态不允许提交反馈'
    except ValueError as error:
        assert 'INTERVIEW_NOT_SCHEDULED' in str(error)


def test_cancel_requires_reason_and_no_show(db, make_application):
    first = make_application()
    scheduled = _schedule(db, first['id'])
    try:
        close_interview(db.ds, scheduled['id'])
        assert False, '取消必须带原因码'
    except ValueError as error:
        assert 'CANCEL_REASON_REQUIRED' in str(error)

    cancelled = close_interview(db.ds, scheduled['id'],
                                cancel_reason_code='CANDIDATE_REQUEST')
    assert cancelled['status'] == 'CANCELLED'

    second = make_application()
    scheduled2 = _schedule(db, second['id'], scheduled_start='2026-02-06 10:00:00',
                           scheduled_end='2026-02-06 11:00:00')
    no_show = close_interview(db.ds, scheduled2['id'], outcome='no_show')
    assert no_show['status'] == 'NO_SHOW'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
