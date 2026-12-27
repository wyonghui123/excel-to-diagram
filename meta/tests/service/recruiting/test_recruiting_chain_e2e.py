# -*- coding: utf-8 -*-
"""B2 主链端到端（§13.1 第 12 项，服务级替代浏览器 E2E）。

一条链走完：需求提交/审批 → 候选人 → 申请 → 面试排期/反馈 →
Offer 签发/审批/接受 → 既有 `hire` 入职，并校验报表与事件口径。
"""

from meta.core.state_action import apply_state
from meta.services.offer_service import (
    accept_offer,
    issue_offer,
    mark_issued,
    submit_offer,
)
from meta.services.recruiting_service import (
    compute_funnel,
    compute_time_to_hire,
    count_hired_applications,
    create_application,
    create_requisition,
    register_candidate,
    schedule_interview,
    submit_interview_feedback,
    submit_requisition,
)


def test_recruiting_main_chain_requisition_to_hire(db, recruiting_seed):
    seed = recruiting_seed

    # 1) 需求：DRAFT → 提交审批 → 审批通过 OPEN
    requisition = create_requisition(db.ds, {
        'job_title': '高级后端工程师',
        'org_unit_id': seed['org_id'],
        'position_id': seed['position_id'],
        'requester_id': seed['user_id'],
        'headcount_planned': 1,
        'budgeted_fte': 1.0,
    })
    assert requisition['status'] == 'DRAFT'
    submitted = submit_requisition(db.ds, requisition['id'],
                                   actor_id=seed['user_id'])
    assert submitted['to_state'] == 'PENDING_APPROVAL'
    approve = apply_state(db.ds, 'recruiting_requisition', 'recruiting_requisitions',
                          'approve', requisition['id'])
    assert approve['to_state'] == 'OPEN'

    # 2) 候选人 + 申请
    candidate = register_candidate(db.ds, {
        'name': '陈一鸣',
        'phone': '13700001234',
        'email': 'chenyiming@example.com',
        'source_channel': 'REFERRAL',
        'consent_scope': 'CURRENT_ONLY',
    })
    application = create_application(db.ds, {
        'candidate_id': candidate['id'],
        'requisition_id': requisition['id'],
    })
    assert application['stage'] == 'APPLIED'
    assert application['attempt_no'] == 1

    # 3) 面试：排期 → 反馈完成（阶段投影 INTERVIEW）
    interview = schedule_interview(db.ds, {
        'application_id': application['id'],
        'mode': 'VIDEO',
        'scheduled_start': '2026-12-20 10:00:00',
        'scheduled_end': '2026-12-20 11:00:00',
        'interviewer_id': seed['user_id'],
    })
    assert interview['projected_stage']['to'] == 'INTERVIEW'
    feedback = submit_interview_feedback(db.ds, interview['id'], score=5,
                                         recommendation='STRONG_YES',
                                         feedback='技术深度与沟通均达标')
    assert feedback['status'] == 'COMPLETED'

    # 4) Offer：创建 DRAFT → 提交审批 → 审批 ISSUED → 签发确认投影 OFFER
    offer = issue_offer(db.ds, application_id=application['id'],
                        base_salary=32000, currency_id=seed['currency_id'],
                        proposed_start_date='2027-01-05', expires_on='2026-12-31',
                        template_code='TPL-CN-01')
    assert offer['status'] == 'DRAFT'
    assert offer['current_revision_no'] == 1
    assert submit_offer(db.ds, offer['offer_id'], actor='b2.tester')['to_state'] \
        == 'PENDING_APPROVAL'
    assert apply_state(db.ds, 'offer', 'offers', 'approve',
                       offer['offer_id'])['to_state'] == 'ISSUED'
    issued = mark_issued(db.ds, offer['offer_id'], actor='b2.tester')
    assert issued['status'] == 'ISSUED'

    stage_after_issue = db.ds.query('SELECT stage FROM job_applications WHERE id = ?',
                                    [application['id']])[0]['stage']
    assert stage_after_issue == 'OFFER'

    # 5) 接受 Offer → 既有 hire() 入职
    accepted = accept_offer(db.ds, offer['offer_id'], actor='b2.tester')
    assert accepted['status'] == 'ACCEPTED'
    assert accepted['application_stage'] == 'HIRED'
    assert accepted['employee_id'] > 0

    employee = db.ds.query('SELECT * FROM employees WHERE id = ?',
                           [accepted['employee_id']])[0]
    # PG timestamptz 回读为 '2027-01-05 00:00:00'，SQLite 为 '2027-01-05'：只比日期部分
    assert str(employee['hire_date'])[:10] == '2027-01-05'
    assert employee['status'] == 'active'

    # 6) 报表与事件口径
    assert count_hired_applications(db.ds, requisition['id']) == 1
    funnel = compute_funnel(db.ds, requisition_id=requisition['id'])
    assert funnel['counts']['HIRED'] == 1
    assert funnel['counts']['APPLIED'] == 1
    metrics = compute_time_to_hire(db.ds, requisition_id=requisition['id'])
    assert metrics['samples']['tth'], 'TTH 应至少一条样本'
    assert metrics['samples']['ttf'], 'TTF 应至少一条样本'

    event_names = {row['event_type'] for row in db.ds.query(
        'SELECT event_type FROM change_events')}
    for expected in ('application_created', 'stage_changed', 'interview_scheduled',
                     'offer_issued', 'offer_accepted'):
        assert expected in event_names