# -*- coding: utf-8 -*-
import pytest
"""B2-T7 Offer 接受 → 入职（A-11 / A-12）。

覆盖：接受后员工生成 + `hire_employee_id` 回填 + 申请投影 HIRED；
`hire()` 抛错时 handler 事务整体回滚，Offer 仍 `ISSUED`、无员工残留。
"""

from meta.services.offer_service import accept_offer, accept_offer_handler



def _state(db, offer_id):
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [offer_id])[0]
    application = db.ds.query('SELECT * FROM job_applications WHERE id = ?',
                              [offer['application_id']])[0]
    employees = db.ds.query('SELECT COUNT(*) AS c FROM employees')[0]['c']
    return offer, application, employees


def test_accept_creates_employee_and_projects_hired(db, make_issued_offer):
    created = make_issued_offer(proposed_start_date='2026-03-01')

    result = accept_offer(db.ds, created['offer_id'], actor='b2.tester')

    offer, application, employees = _state(db, created['offer_id'])
    assert employees == 1
    assert offer['status'] == 'ACCEPTED'
    assert offer['hire_employee_id'] == result['employee_id']
    assert application['stage'] == 'HIRED'
    assert application['stage_entered_at']

    employee = db.ds.query('SELECT * FROM employees WHERE id = ?',
                           [result['employee_id']])[0]
    assert str(employee['hire_date'])[:10] == '2026-03-01'
    assert employee['status'] == 'active'


def test_hire_failure_rolls_back_whole_accept(db, make_issued_offer, monkeypatch):
    created = make_issued_offer()
    offer_before, application_before, employees_before = _state(db, created['offer_id'])
    assert offer_before['status'] == 'ISSUED'
    assert employees_before == 0

    monkeypatch.setattr('meta.core.db_path.get_meta_db_path', lambda: db.path)

    def _boom(*args, **kwargs):
        raise RuntimeError('HIRE_DOWNSTREAM_FAILED')

    monkeypatch.setattr('meta.services.employee_lifecycle_service.hire', _boom)

    result = accept_offer_handler({'id': created['offer_id']})
    assert result['success'] is False

    offer_after, application_after, employees_after = _state(db, created['offer_id'])
    assert offer_after['status'] == 'ISSUED'
    assert not offer_after['hire_employee_id']
    assert not offer_after['responded_at']
    assert application_after['stage'] == application_before['stage']
    assert employees_after == 0


def test_accept_is_idempotent_on_second_call(db, make_issued_offer):
    created = make_issued_offer()
    first = accept_offer(db.ds, created['offer_id'])

    second = accept_offer(db.ds, created['offer_id'])

    assert second['idempotent'] is True
    assert second['employee_id'] == first['employee_id']
    _, _, employees = _state(db, created['offer_id'])
    assert employees == 1


def test_accept_handler_returns_failure_for_missing_offer(db, monkeypatch):
    monkeypatch.setattr('meta.core.db_path.get_meta_db_path', lambda: db.path)
    result = accept_offer_handler({})
    assert result['success'] is False


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
