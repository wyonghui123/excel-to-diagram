# -*- coding: utf-8 -*-
import pytest
"""B2-T5 两处审批接入（§13 T5 / A-1 A-2）。

覆盖：需求提交生成 `tasks(type=approval)`、审批驳回回到 DRAFT、审批通过置 OPEN
且 `headcount_planned` 不变；Offer 提交 → 审批 → ISSUED → 签发确认投影 OFFER。
"""

from meta.core.approval_meta_loader import get_approval_meta
from meta.core.state_action import apply_state
from meta.services.approval_task_service import ApprovalTaskService
from meta.services.offer_service import mark_issued, submit_offer
from meta.services.recruiting_service import (
    create_requisition,
    submit_requisition,
)


def _approval_tasks(db, object_type, record_id):
    return db.ds.query(
        "SELECT * FROM tasks WHERE type = 'approval' AND doc_ref_type = ? "
        'AND doc_ref_id = ? ORDER BY id DESC', [object_type, str(record_id)])


def test_submit_requisition_creates_approval_task(db, recruiting_seed):
    created = create_requisition(db.ds, {
        'job_title': '高级后端工程师',
        'org_unit_id': recruiting_seed['org_id'],
        'position_id': recruiting_seed['position_id'],
        'requester_id': recruiting_seed['user_id'],
        'headcount_planned': 2,
        'budgeted_fte': 1.0,
    })

    result = submit_requisition(db.ds, created['id'],
                                actor_id=recruiting_seed['user_id'])
    assert result['to_state'] == 'PENDING_APPROVAL'

    tasks = _approval_tasks(db, 'recruiting_requisition', created['id'])
    assert len(tasks) == 1
    assert tasks[0]['status'] not in ('approved', 'rejected', 'cancelled')

    # 在途任务唯一：重复建任务返回 None，不产生第二条
    duplicate = ApprovalTaskService(db.ds).create_task(
        'recruiting_requisition', created['id'], actor='b2.tester')
    assert duplicate is None
    assert len(_approval_tasks(db, 'recruiting_requisition', created['id'])) == 1


def test_requisition_approve_opens_without_headcount_drift(db, recruiting_seed):
    created = create_requisition(db.ds, {
        'job_title': '产品经理',
        'org_unit_id': recruiting_seed['org_id'],
        'requester_id': recruiting_seed['user_id'],
        'headcount_planned': 3,
    })
    submit_requisition(db.ds, created['id'])

    reject = apply_state(db.ds, 'recruiting_requisition', 'recruiting_requisitions',
                         'reject', created['id'])
    assert reject['to_state'] == 'DRAFT'

    submit_requisition(db.ds, created['id'])
    approve = apply_state(db.ds, 'recruiting_requisition', 'recruiting_requisitions',
                          'approve', created['id'])
    assert approve['to_state'] == 'OPEN'

    row = db.ds.query('SELECT status, headcount_planned FROM recruiting_requisitions '
                      'WHERE id = ?', [created['id']])[0]
    assert row['status'] == 'OPEN'
    assert row['headcount_planned'] == 3


def test_approval_meta_resolves_both_objects():
    requisition_meta = get_approval_meta('recruiting_requisition')
    assert requisition_meta['table'] == 'recruiting_requisitions'
    assert requisition_meta['decision_actions']['approve'] == 'recruiting_requisition.approve'
    assert requisition_meta['approve_permission'] == 'recruiting_requisition:approve'

    offer_meta = get_approval_meta('offer')
    assert offer_meta['table'] == 'offers'
    assert offer_meta['decision_actions']['approve'] == 'offer.approve'
    assert offer_meta['title_prefix']


def test_offer_submit_then_approve_issues_and_projects_stage(db, make_offer):
    created = make_offer()
    submitted = submit_offer(db.ds, created['offer_id'], actor='b2.tester')
    assert submitted['to_state'] == 'PENDING_APPROVAL'

    tasks = _approval_tasks(db, 'offer', created['offer_id'])
    assert len(tasks) == 1

    approve = apply_state(db.ds, 'offer', 'offers', 'approve', created['offer_id'])
    assert approve['to_state'] == 'ISSUED'

    issued = mark_issued(db.ds, created['offer_id'], actor='b2.tester')
    assert issued['issued_at']

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    application = db.ds.query('SELECT * FROM job_applications WHERE id = ?',
                              [offer['application_id']])[0]
    assert offer['status'] == 'ISSUED'
    assert application['stage'] == 'OFFER'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
