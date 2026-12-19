# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件用裸 SQL 播种组织/岗位前置数据（db fixture 为真实迁移库）
"""B2-T3 招聘需求服务（§2.1 / §3.1 / §5.2）。

覆盖：
  · create_requisition：DRAFT + RQ 取号 + 软编制校验不阻断
  · submit_requisition：DRAFT → PENDING_APPROVAL + 审批任务（或 task_error 留痕）
  · hold / resume / close / cancel：状态机与 closed_at 回填
  · 非法迁移（未提交就 hold）抛 TransitionConflict
"""

import pytest

from meta.core.state_action import apply_state
from meta.services.recruiting_service import (
    cancel_requisition,
    close_requisition,
    create_requisition,
    hold_requisition,
    resume_requisition,
    submit_requisition,
)
from meta.core.transition_service import TransitionConflict

ORG_ID = 9101
USER_ID = 9101


@pytest.fixture
def org(db):
    db.conn.execute(
        "INSERT OR IGNORE INTO orgs (id, code, name, org_type, status, tenant_id) "
        "VALUES (?, 'ORG-RQ-T3', '招聘需求测试组织', 'department', 'active', 1)",
        (ORG_ID,))
    db.conn.execute(
        "INSERT OR IGNORE INTO users (id, username, email, display_name, status, tenant_id) "
        "VALUES (?, 'rq.tester', 'rq.tester@example.com', '招聘测试员', 'active', 1)",
        (USER_ID,))
    db.conn.commit()
    return ORG_ID


def _create(db, **overrides):
    payload = {
        'job_title': '后端工程师',
        'org_unit_id': ORG_ID,
        'requester_id': USER_ID,
        'headcount_planned': 2,
        'requisition_type': 'NEW',
        'target_start_date': '2026-02-01',
    }
    payload.update(overrides)
    return create_requisition(db.ds, payload)


def _to_open(db, requisition_id):
    """提交并模拟审批通过（approval 引擎按 transitions 迁移到 OPEN）。"""
    submit_requisition(db.ds, requisition_id, actor_id=USER_ID)
    apply_state(db.ds, 'recruiting_requisition', 'recruiting_requisitions',
                'approve', requisition_id)


def test_create_requisition_draft_with_number(db, org):
    result = _create(db)
    assert result['status'] == 'DRAFT'
    assert result['requisition_no'].startswith('RQ-')
    assert result['requisition']['version'] == 1
    # 软编制校验：无编制数据也不阻断创建
    assert result['admission']['ok'] in (True, False)


def test_create_requires_job_title_and_org(db, org):
    with pytest.raises(ValueError, match='JOB_TITLE_REQUIRED'):
        _create(db, job_title='')
    with pytest.raises(ValueError, match='ORG_UNIT_REQUIRED'):
        _create(db, org_unit_id=None)


def test_submit_then_open(db, org):
    requisition_id = _create(db)['id']
    submitted = submit_requisition(db.ds, requisition_id, actor_id=USER_ID)
    assert submitted['to_state'] == 'PENDING_APPROVAL'
    assert (submitted.get('task_id') or submitted.get('task_error')) is not None

    approved = apply_state(db.ds, 'recruiting_requisition',
                           'recruiting_requisitions', 'approve', requisition_id)
    assert approved['to_state'] == 'OPEN'


def test_hold_resume_and_close(db, org):
    requisition_id = _create(db)['id']
    _to_open(db, requisition_id)

    held = hold_requisition(db.ds, requisition_id, reason='预算复核')
    assert held['status'] == 'ON_HOLD'

    resumed = resume_requisition(db.ds, requisition_id)
    assert resumed['status'] == 'OPEN'

    closed = close_requisition(db.ds, requisition_id, reason='已招满')
    assert closed['status'] == 'CLOSED'
    assert closed['requisition']['closed_at']


def test_cancel_draft(db, org):
    requisition_id = _create(db)['id']
    cancelled = cancel_requisition(db.ds, requisition_id, reason='需求取消')
    assert cancelled['status'] == 'CANCELLED'


def test_hold_before_open_is_rejected(db, org):
    requisition_id = _create(db)['id']
    with pytest.raises(TransitionConflict):
        hold_requisition(db.ds, requisition_id)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
