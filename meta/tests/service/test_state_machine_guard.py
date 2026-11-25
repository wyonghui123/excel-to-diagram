# -*- coding: utf-8 -*-
"""[State Machine 2026-11-17] 通用状态迁移边校验单测。

覆盖 spec §7.1 的 12+ 用例：合法边、非法边、无规则对象、同值回写、
任务域回落、旁路、灰度开关。
"""
import json

import pytest

from meta.core.exceptions import StateMachineViolationError
from meta.core.models import registry
from meta.core.state_machine_guard import (
    GUARD_MODE_ENV,
    check_declared_state_transition,
    resolve_guard_mode,
)


@pytest.fixture(scope='module', autouse=True)
def _loaded_schemas():
    from meta.tests.conftest import get_shared_app
    get_shared_app()


def _meta(object_id):
    meta_object = registry.get(object_id)
    assert meta_object is not None, f'schema {object_id} not loaded'
    return meta_object


class _NoRuleObject:
    id = 'stub_no_rules'
    name = '无状态机对象'
    rules = []

    @staticmethod
    def requires_state_machine():
        return False


def test_sales_order_draft_to_submitted_allowed():
    check_declared_state_transition(
        _meta('sales_order'), {'status': 'draft'}, {'status': 'submitted'})


def test_sales_order_draft_to_confirmed_rejected():
    with pytest.raises(StateMachineViolationError) as exc_info:
        check_declared_state_transition(
            _meta('sales_order'), {'status': 'draft'}, {'status': 'confirmed'})

    error = exc_info.value
    assert getattr(error, 'code', '') == 'STATE_MACHINE_VIOLATION'
    detail = error.details[0]
    assert detail['rule'] == 'STATE_MACHINE_VIOLATION'
    assert detail['object_type'] == 'sales_order'
    assert detail['from_state'] == 'draft'
    assert detail['to_state'] == 'confirmed'
    assert {'submitted', 'cancelled'} <= set(detail['allowed_targets'])


def test_purchase_order_submitted_to_confirmed_allowed():
    check_declared_state_transition(
        _meta('purchase_order'), {'status': 'submitted'}, {'status': 'confirmed'})


def test_purchase_order_draft_to_closed_rejected():
    with pytest.raises(StateMachineViolationError) as exc_info:
        check_declared_state_transition(
            _meta('purchase_order'), {'status': 'draft'}, {'status': 'closed'})

    detail = exc_info.value.details[0]
    assert detail['reason'] == 'from_state_not_allowed'
    assert 'confirmed' in detail['allowed_from']


def test_work_order_new_to_in_progress_allowed():
    check_declared_state_transition(
        _meta('work_order'), {'status': 'New'}, {'status': 'In Progress'})


def test_work_order_new_to_closed_rejected():
    with pytest.raises(StateMachineViolationError):
        check_declared_state_transition(
            _meta('work_order'), {'status': 'New'}, {'status': 'Closed'})


def test_object_without_rules_is_not_checked():
    assert check_declared_state_transition(
        _NoRuleObject(), {'status': 'a'}, {'status': 'b'}) is None


def test_same_status_is_skipped():
    check_declared_state_transition(
        _meta('sales_order'), {'status': 'draft'}, {'status': 'draft'})


class _TaskMachineStub:
    """无 YAML state_transition 规则、但 requires_state_machine=True 的回落对象。"""

    id = 'task'
    name = '任务'
    rules = []

    @staticmethod
    def requires_state_machine():
        return True


def test_task_fallback_rejects_illegal_transition():
    from meta.core.task_state_machine import TRANSITIONS

    assert TRANSITIONS, 'task transitions not loaded'
    old_state = 'pending' if 'pending' in TRANSITIONS else next(iter(TRANSITIONS))
    legal_targets = TRANSITIONS.get(old_state, frozenset())
    illegal_target = next(
        state for state in ('draft', 'closed', 'archived', 'unknown')
        if state not in legal_targets)

    with pytest.raises(StateMachineViolationError) as exc_info:
        check_declared_state_transition(
            _TaskMachineStub(), {'status': old_state}, {'status': illegal_target})

    detail = exc_info.value.details[0]
    assert detail['reason'] == 'task_state_machine'
    assert detail['to_state'] == illegal_target


def test_bypass_returns_violation_and_warns(caplog):
    with caplog.at_level('WARNING'):
        detail = check_declared_state_transition(
            _meta('sales_order'), {'status': 'draft'}, {'status': 'confirmed'},
            bypass=True, trace_id='t-test', actor='tester')

    assert detail is not None
    assert detail['reason'] == 'from_state_not_allowed'
    assert 'submitted' in detail['allowed_from']
    assert any(
        'state_transition_bypass' in record.getMessage()
        for record in caplog.records)


def test_guard_mode_shadow_uses_bypass(monkeypatch):
    monkeypatch.setenv(GUARD_MODE_ENV, 'shadow')
    assert resolve_guard_mode() == 'shadow'

    detail = check_declared_state_transition(
        _meta('sales_order'), {'status': 'draft'}, {'status': 'confirmed'},
        bypass=(resolve_guard_mode() == 'shadow'))
    assert detail is not None


def test_guard_mode_off(monkeypatch):
    monkeypatch.setenv(GUARD_MODE_ENV, 'off')
    assert resolve_guard_mode() == 'off'


def test_guard_mode_invalid_falls_back_to_enforce(monkeypatch):
    monkeypatch.setenv(GUARD_MODE_ENV, 'unexpected')
    assert resolve_guard_mode() == 'enforce'


def test_bo_framework_rejects_illegal_status_update(monkeypatch):
    """接线验证：BO 通用更新入口命中守卫并返回 400。"""
    from meta.core.bo_framework import BOFramework

    class _FakeDataSource:
        pass

    monkeypatch.delenv(GUARD_MODE_ENV, raising=False)
    monkeypatch.setattr(BOFramework, '_ds', lambda self: _FakeDataSource())
    monkeypatch.setattr(
        BOFramework, '_load_old_data',
        lambda self, context: setattr(
            context, 'old_data', {'id': 1, 'status': 'draft'}))

    framework = BOFramework(data_source=_FakeDataSource())
    result = framework.execute(
        'sales_order', 'crud_update', {'id': 1, 'status': 'confirmed'})

    assert result.success is False
    assert result.status_code == 400
    assert result.code == 'STATE_MACHINE_VIOLATION'
    assert result.errors and result.errors[0]['to_state'] == 'confirmed'


def _admin_headers():
    from meta.services.auth_provider import UserInfo
    from meta.services.token_service import TokenService

    user = UserInfo(
        user_id='1', username='test_user', display_name='Test User',
        email='test@example.com', roles=['admin'], permissions=['*'])
    token, _ = TokenService.create_token(user)
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token}',
        'X-User-Id': '1',
        'X-User-Name': 'test_user',
    }


def test_api_put_rejects_illegal_status():
    """HTTP 冒烟：BO v2 更新入口返回 400 STATE_MACHINE_VIOLATION。"""
    from meta.tests.conftest import get_shared_app

    _, client = get_shared_app()
    headers = _admin_headers()
    listing = client.get(
        '/api/v2/bo/sales_order?page=1&page_size=1', headers=headers)
    assert listing.status_code == 200, listing.get_data(as_text=True)

    payload = listing.get_json() or {}
    data = payload.get('data') if isinstance(payload.get('data'), dict) else payload
    items = data.get('items') or data.get('records') or []
    if not items:
        pytest.skip('no sales_order seed record')

    record_id = items[0].get('id')
    resp = client.put(
        f'/api/v2/bo/sales_order/{record_id}',
        data=json.dumps({'status': '__illegal__'}),
        headers=headers,
    )
    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert 'STATE_MACHINE_VIOLATION' in resp.get_data(as_text=True)
