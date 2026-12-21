# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用一条 UPDATE 把岗位限额改成 1，构造「在途 Offer 占满编制」的硬拦截场景。
"""B2-T5 Offer 服务（§3.2 / §0 D3 D8 D9 D18）。

覆盖：创建（DRAFT + 首版快照 + 一申请一 Offer）、提交审批、接受 → hire（回填 +
投影 HIRED + 幂等）、拒绝 / 撤回原因码、批量过期、编制在途硬拦截、handler 接线。
"""

import pytest

from meta.core.state_action import apply_state
from meta.services.offer_service import (
    accept_offer,
    decline_offer,
    expire_offers,
    issue_offer,
    issue_offer_handler,
    mark_issued,
    submit_offer,
    submit_offer_handler,
    withdraw_offer,
)
from meta.services.recruiting_service import create_application


def test_issue_offer_creates_draft_with_snapshot(db, make_application):
    application = make_application()
    result = issue_offer(
        db.ds,
        application_id=application['id'],
        base_salary=25000,
        currency_id=9101,
        proposed_start_date='2026-03-01',
        probation_months=3,
        expires_on='2026-12-31',
        template_code='TPL-CN-01',
    )

    assert result['status'] == 'DRAFT'
    assert result['offer_no'].startswith('OF-')
    assert result['current_revision_no'] == 1
    assert result['headcount_warning']['ok'] is True
    assert result['offer']['template_code'] == 'TPL-CN-01'

    revisions = db.ds.query(
        'SELECT * FROM offer_revisions WHERE offer_id = ? ORDER BY revision_no',
        [result['offer_id']])
    assert len(revisions) == 1
    assert revisions[0]['revision_no'] == 1
    assert revisions[0]['change_reason'] == '首次签发快照'
    assert 'base_salary' in revisions[0]['snapshot_json']

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [result['offer_id']])[0]
    application_row = db.ds.query(
        'SELECT * FROM job_applications WHERE id = ?', [application['id']])[0]
    assert offer['candidate_id'] == application_row['candidate_id']
    assert offer['position_id'] == application_row['position_id']
    assert offer['org_unit_id'] == application_row['org_unit_id']


def test_issue_offer_rejects_duplicate_application(db, make_application):
    application = make_application()
    issue_offer(db.ds, application_id=application['id'], base_salary=20000,
                currency_id=9101, proposed_start_date='2026-03-01',
                expires_on='2026-12-31')
    with pytest.raises(ValueError) as exc:
        issue_offer(db.ds, application_id=application['id'], base_salary=21000,
                    currency_id=9101, proposed_start_date='2026-03-01',
                    expires_on='2026-12-31')
    assert 'RECRUITING_OFFER_DUPLICATE' in str(exc.value)


def test_issue_offer_requires_core_fields(db, make_application):
    application = make_application()
    with pytest.raises(ValueError) as exc:
        issue_offer(db.ds, application_id=application['id'], currency_id=9101,
                    proposed_start_date='2026-03-01', expires_on='2026-12-31')
    assert 'BASE_SALARY_REQUIRED' in str(exc.value)


def test_submit_offer_goes_pending_approval(db, make_offer):
    created = make_offer()
    result = submit_offer(db.ds, created['offer_id'], actor='b2.tester')

    assert result['status'] == 'PENDING_APPROVAL'
    assert result['from_state'] == 'DRAFT'
    assert result['to_state'] == 'PENDING_APPROVAL'

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    assert offer['status'] == 'PENDING_APPROVAL'

    revision = db.ds.query(
        'SELECT * FROM offer_revisions WHERE offer_id = ? AND revision_no = 1',
        [created['offer_id']])[0]
    assert revision['change_reason'] == '首次签发快照'


def test_accept_offer_hires_candidate_and_is_idempotent(db, make_issued_offer):
    created = make_issued_offer(proposed_start_date='2026-03-01')
    offer_id = created['offer_id']

    result = accept_offer(db.ds, offer_id, actor='b2.tester')

    assert result['status'] == 'ACCEPTED'
    assert result['from_state'] == 'ISSUED'
    assert result['to_state'] == 'ACCEPTED'
    assert result['employee_id'] > 0
    assert result['application_stage'] == 'HIRED'

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [offer_id])[0]
    assert offer['hire_employee_id'] == result['employee_id']
    assert offer['responded_at']

    application = db.ds.query(
        'SELECT * FROM job_applications WHERE id = ?', [offer['application_id']])[0]
    assert application['stage'] == 'HIRED'

    employee = db.ds.query(
        'SELECT * FROM employees WHERE id = ?', [result['employee_id']])[0]
    assert str(employee['hire_date']) == '2026-03-01' or str(
        employee['hire_date']).startswith('2026-03-01 00:00:00')

    parties = db.ds.query('SELECT * FROM parties WHERE id = ?',
                          [result['person_id']])[0]
    assert parties['party_type'] == 'person'

    again = accept_offer(db.ds, offer_id)
    assert again['idempotent'] is True
    assert again['employee_id'] == result['employee_id']


def test_accept_offer_requires_issued_and_unexpired(db, make_offer):
    draft = make_offer()
    with pytest.raises(ValueError) as exc:
        accept_offer(db.ds, draft['offer_id'])
    assert 'OFFER_NOT_ISSUED' in str(exc.value)


def test_decline_offer_requires_reason(db, make_issued_offer):
    created = make_issued_offer()
    with pytest.raises(ValueError) as exc:
        decline_offer(db.ds, created['offer_id'], decline_reason_code='')
    assert 'DECLINE_REASON_REQUIRED' in str(exc.value)

    with pytest.raises(ValueError) as exc:
        decline_offer(db.ds, created['offer_id'], decline_reason_code='OTHER')
    assert 'DECLINE_NOTE_REQUIRED' in str(exc.value)

    result = decline_offer(db.ds, created['offer_id'],
                           decline_reason_code='COMPETING_OFFER')
    assert result['status'] == 'DECLINED'
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    assert offer['decline_reason_code'] == 'COMPETING_OFFER'
    assert offer['responded_at']


def test_withdraw_offer_requires_reason(db, make_offer):
    created = make_offer()
    with pytest.raises(ValueError) as exc:
        withdraw_offer(db.ds, created['offer_id'], withdraw_reason_code='')
    assert 'WITHDRAW_REASON_REQUIRED' in str(exc.value)

    result = withdraw_offer(db.ds, created['offer_id'],
                            withdraw_reason_code='BUDGET_CUT')
    assert result['status'] == 'WITHDRAWN'
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    assert offer['withdraw_reason_code'] == 'BUDGET_CUT'


def test_expire_offers_is_idempotent(db, make_issued_offer):
    created = make_issued_offer(expires_on='2026-01-01')

    first = expire_offers(db.ds, today='2026-12-13')
    assert first['expired_count'] == 1
    assert first['expired'][0]['offer_id'] == created['offer_id']

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    assert offer['status'] == 'EXPIRED'

    second = expire_offers(db.ds, today='2026-12-13')
    assert second['expired_count'] == 0


def test_accept_blocked_when_inflight_offer_occupies_headcount(
        db, recruiting_seed, make_issued_offer):
    db.conn.execute('UPDATE position SET headcount_limit = 1 WHERE id = ?',
                    [recruiting_seed['position_id']])
    db.conn.commit()

    first = make_issued_offer()
    accepted = accept_offer(db.ds, first['offer_id'])
    assert accepted['employee_id'] > 0

    second = make_issued_offer()
    with pytest.raises(ValueError) as exc:
        accept_offer(db.ds, second['offer_id'])
    assert 'RECRUITING_HEADCOUNT_EXCEEDED' in str(exc.value)

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [second['offer_id']])[0]
    assert offer['status'] == 'ISSUED'
    assert offer['hire_employee_id'] is None


def test_accept_second_offer_when_capacity_still_available(
        db, recruiting_seed, make_issued_offer):
    """[D14-04] 容量 2：已接受 1 人占 1 → 接受第 2 份合法 Offer 不得误报超编。"""
    db.conn.execute('UPDATE position SET headcount_limit = 2 WHERE id = ?',
                    [recruiting_seed['position_id']])
    db.conn.commit()

    first = make_issued_offer()
    assert accept_offer(db.ds, first['offer_id'])['employee_id'] > 0

    second = make_issued_offer()
    result = accept_offer(db.ds, second['offer_id'])
    assert result['status'] == 'ACCEPTED'
    assert result['employee_id'] > 0


def test_handlers_wire_issue_submit_and_mark_issued(db, make_application,
                                                    monkeypatch):
    monkeypatch.setattr('meta.core.db_path.get_meta_db_path', lambda: db.path)
    application = make_application()

    created = issue_offer_handler({
        'application_id': application['id'],
        'base_salary': 18000,
        'currency_id': 9101,
        'proposed_start_date': '2026-03-01',
        'expires_on': '2026-12-31',
    })
    assert created['success'] is True
    assert created['data']['status'] == 'DRAFT'
    offer_id = created['data']['offer_id']

    submitted = submit_offer_handler({'id': offer_id, 'actor': 'b2.tester'})
    assert submitted['success'] is True

    apply_state(db.ds, 'offer', 'offers', 'approve', offer_id)
    issued = issue_offer_handler({'id': offer_id})
    assert issued['success'] is True
    assert issued['data']['status'] == 'ISSUED'
    assert issued['data']['issued_at']

    blocked = issue_offer_handler({})
    assert blocked['success'] is False


def test_accept_expired_offer_rejected(db, make_issued_offer):
    created = make_issued_offer(expires_on='2026-01-01')

    with pytest.raises(ValueError) as exc:
        accept_offer(db.ds, created['offer_id'])
    assert 'OFFER_EXPIRED' in str(exc.value)

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    assert offer['status'] == 'ISSUED'
    assert not offer['hire_employee_id']


def test_duplicate_hire_for_same_candidate_rejected(db, recruiting_seed,
                                                    make_requisition,
                                                    make_candidate):
    candidate = make_candidate()
    offers = []
    for _ in range(2):
        application = create_application(db.ds, {
            'candidate_id': candidate['id'],
            'requisition_id': make_requisition(),
        })
        created = issue_offer(db.ds, application_id=application['id'],
                              base_salary=20000,
                              currency_id=recruiting_seed['currency_id'],
                              proposed_start_date='2026-03-01',
                              expires_on='2026-12-31')
        submit_offer(db.ds, created['offer_id'], actor='b2.tester')
        apply_state(db.ds, 'offer', 'offers', 'approve', created['offer_id'])
        mark_issued(db.ds, created['offer_id'], actor='b2.tester')
        offers.append(created)

    first = accept_offer(db.ds, offers[0]['offer_id'])
    assert first['employee_id'] > 0
    employees_before = db.ds.query('SELECT COUNT(*) AS c FROM employees')[0]['c']

    with pytest.raises(ValueError) as exc:
        accept_offer(db.ds, offers[1]['offer_id'])
    assert 'RECRUITING_DUPLICATE_HIRE' in str(exc.value)

    assert db.ds.query('SELECT COUNT(*) AS c FROM employees')[0]['c'] == employees_before
    second = db.ds.query('SELECT * FROM offers WHERE id = ?',
                         [offers[1]['offer_id']])[0]
    assert not second['hire_employee_id']

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
