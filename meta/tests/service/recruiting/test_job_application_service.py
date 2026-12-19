# -*- coding: utf-8 -*-
import pytest
"""B2-T4 求职申请服务（§2.4 / §3.1 / §0 D16）。

覆盖：建申请（JA 取号 / APPLIED / attempt_no）、同候同需求进行中唯一、
批量推进阶段逐条结果、拒绝需原因码、OFFER 等投影阶段只能由 Offer 服务写。
"""

from meta.services.recruiting_service import (
    create_application,
    move_application_stage,
    reject_application,
)


def test_create_application_applied(db, make_application):
    result = make_application()
    assert result['stage'] == 'APPLIED'
    assert result['application_no'].startswith('JA-')
    assert result['attempt_no'] == 1

    row = db.ds.query('SELECT * FROM job_applications WHERE id = ?', [result['id']])[0]
    assert row['stage_entered_at']
    assert row['applied_at']
    assert row['closed_at'] is None


def test_create_application_requires_open_requisition(db, make_requisition, make_candidate):
    draft_requisition = make_requisition(submit=False)
    candidate = make_candidate()
    try:
        create_application(db.ds, {'candidate_id': candidate['id'],
                                    'requisition_id': draft_requisition})
        assert False, 'DRAFT 需求不允许建申请'
    except ValueError as error:
        assert 'REQUISITION_NOT_OPEN' in str(error)


def test_active_application_guard_and_reapply_attempt(db, make_requisition, make_candidate):
    requisition_id = make_requisition()
    candidate = make_candidate()
    created = create_application(db.ds, {'candidate_id': candidate['id'],
                                         'requisition_id': requisition_id})
    try:
        create_application(db.ds, {'candidate_id': candidate['id'],
                                   'requisition_id': requisition_id})
        assert False, '进行中的申请不允许重复创建'
    except ValueError as error:
        assert 'ACTIVE_APPLICATION_EXISTS' in str(error)

    # 终止后可再投递，attempt_no 递增
    rejected = reject_application(db.ds, created['id'], reason_code='SKILL_MISMATCH')
    assert rejected['to'] == 'REJECTED'
    again = create_application(db.ds, {'candidate_id': candidate['id'],
                                       'requisition_id': requisition_id})
    assert again['attempt_no'] == 2


def test_batch_move_stage_returns_per_row_results(db, make_application):
    first = make_application()
    second = make_application()

    result = move_application_stage(db.ds, [first['id'], second['id'], 999999], 'SCREENING')
    assert result['moved'] == 2
    assert result['failed'] == 1
    codes = [item.get('code') for item in result['results']]
    assert 'APPLICATION_NOT_FOUND' in codes

    rows = db.ds.query('SELECT stage, stage_entered_at FROM job_applications WHERE id IN (?, ?)',
                       [first['id'], second['id']])
    assert all(row['stage'] == 'SCREENING' for row in rows)


def test_reject_requires_reason_code(db, make_application):
    application = make_application()
    try:
        move_application_stage(db.ds, [application['id']], 'REJECTED')
        assert False, '拒绝必须带原因码'
    except ValueError as error:
        assert 'REJECT_REASON_REQUIRED' in str(error)

    result = move_application_stage(db.ds, [application['id']], 'REJECTED',
                                    reason_code='OTHER', note='岗位取消')
    assert result['results'][0]['to'] == 'REJECTED'


def test_projected_stage_requires_offer_service(db, make_application):
    application = make_application()
    try:
        move_application_stage(db.ds, [application['id']], 'OFFER')
        assert False, 'OFFER 阶段只能由 Offer 服务投影'
    except ValueError as error:
        assert 'STAGE_REQUIRES_OFFER_PROJECTION' in str(error)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
