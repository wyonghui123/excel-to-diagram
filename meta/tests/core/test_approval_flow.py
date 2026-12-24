# -*- coding: utf-8 -*-
"""CAP-07：审批编排门面 + 撤回注册表。

覆盖：
  1. 6 类单据撤回（状态型 5 类 + 调拨单审批状态型）
  2. 幂等 / 非法状态 / 单据不存在
  3. 未注册类型 fail-closed（ApprovalWithdrawUnsupported）
  4. submit / decide 只做委托（不复制单据逻辑）
"""

from types import SimpleNamespace

import pytest

import meta.core.approval_flow as approval_flow
from meta.core.approval_flow import (
    ApprovalFlow,
    ApprovalFlowUnsupported,
    ApprovalWithdrawUnsupported,
)


class _FakeDS:
    """按 id 返回单行；记录写入次数。"""

    instances = []

    def __init__(self, row=None):
        self.row = dict(row) if row else None
        self.writes = 0
        _FakeDS.instances.append(self)

    def query(self, sql, params=None):
        if self.row is None:
            return []
        record_id = params[0] if params else None
        if record_id is not None and str(self.row.get('id')) != str(record_id):
            return []
        return [dict(self.row)]

    def execute(self, sql, params=None):
        self.writes += 1
        return SimpleNamespace(rowcount=1, lastrowid=1)


@pytest.fixture(autouse=True)
def _reset_instances():
    _FakeDS.instances = []
    yield
    _FakeDS.instances = []


@pytest.fixture(autouse=True)
def _fixed_table(monkeypatch):
    """表名解析走固定字面量，测试不加载元模型。"""
    monkeypatch.setattr(approval_flow, '_table_name',
                        lambda object_type, fallback: fallback)


@pytest.fixture
def bo_execute(monkeypatch):
    """替换 BO 执行器：按 payload 回写 FakeDS，返回成功。"""
    calls = []

    def fake_execute(object_type, action, payload):
        calls.append((object_type, action, dict(payload)))
        for ds in _FakeDS.instances:
            if ds.row and str(ds.row.get('id')) == str(payload.get('id')):
                for key, value in payload.items():
                    if key != 'id':
                        ds.row[key] = value
        return SimpleNamespace(success=True, message='ok', error=None, data=None)

    from meta.core.bo_framework import bo_framework
    monkeypatch.setattr(bo_framework, 'execute', fake_execute)
    return calls


# ---------------------------------------------------------------- 状态型单据

@pytest.mark.parametrize('object_type,has_approval', [
    ('purchase_order', True),
    ('sales_quotation', True),
    ('customer_invoice', False),
    ('vendor_invoice', False),
    ('sales_order', True),
])
def test_withdraw_rolls_status_back_to_draft(object_type, has_approval, bo_execute):
    row = {'id': 1, 'status': 'submitted', 'approval_status': 'pending'}
    ds = _FakeDS(row)
    flow = ApprovalFlow(ds)

    result = flow.withdraw(object_type, 1, actor='u1', reason='填错')

    assert result['success'] is True
    assert result['data']['new_status'] == 'draft'
    assert result['data']['{0}_id'.format(object_type)] == 1
    expected_approval = 'withdrawn' if has_approval else 'not_required'
    assert result['data']['approval_status'] == expected_approval
    _, action, payload = bo_execute[0]
    assert action == 'crud_update'
    assert payload['status'] == 'draft'
    assert ('approval_status' in payload) is has_approval


def test_withdraw_is_idempotent_when_already_draft(monkeypatch):
    ds = _FakeDS({'id': 1, 'status': 'draft', 'approval_status': 'withdrawn'})

    from meta.core.bo_framework import bo_framework

    def fail_execute(*args, **kwargs):
        raise AssertionError('幂等撤回不应写库')

    monkeypatch.setattr(bo_framework, 'execute', fail_execute)
    result = ApprovalFlow(ds).withdraw('purchase_order', 1)
    assert result['success'] is True
    assert result['data']['idempotent'] is True


def test_withdraw_rejects_non_withdrawable_status(bo_execute):
    ds = _FakeDS({'id': 1, 'status': 'confirmed', 'approval_status': 'approved'})
    result = ApprovalFlow(ds).withdraw('purchase_order', 1)
    assert result['success'] is False
    assert result['code'] == 'INVALID_STATUS'
    assert bo_execute == []


def test_withdraw_returns_not_found():
    ds = _FakeDS(None)
    result = ApprovalFlow(ds).withdraw('customer_invoice', 9)
    assert result['success'] is False
    assert result['code'] == 'NOT_FOUND'


# ---------------------------------------------------------------- 调拨单

def test_transfer_order_withdraw_resets_approval_status(monkeypatch):
    row = {'id': 3, 'status': 'released', 'approval_status': 'pending'}
    ds = _FakeDS(row)
    captured = {}

    class _FakeRepo:
        def __init__(self, data_source, object_type):
            captured['ds'] = data_source
            captured['object_type'] = object_type

        def update_allowed(self, record_id, values):
            captured['values'] = dict(values)
            ds.row.update(values)
            return True

    import meta.core.meta_repository as meta_repository
    monkeypatch.setattr(meta_repository, 'MetaRepository', _FakeRepo)

    result = ApprovalFlow(ds).withdraw('transfer_order', 3)

    assert result['success'] is True
    assert captured['object_type'] == 'transfer_order'
    assert captured['values'] == {'approval_status': 'not_required'}
    # 业务状态不因撤回而变化
    assert result['data']['new_status'] == 'released'
    assert ds.row['status'] == 'released'
    assert ds.row['approval_status'] == 'not_required'


def test_transfer_order_withdraw_idempotent_without_approval(monkeypatch):
    ds = _FakeDS({'id': 3, 'status': 'draft', 'approval_status': 'not_required'})

    class _FakeRepo:
        def __init__(self, *args, **kwargs):
            raise AssertionError('幂等撤回不应写库')

    import meta.core.meta_repository as meta_repository
    monkeypatch.setattr(meta_repository, 'MetaRepository', _FakeRepo)

    result = ApprovalFlow(ds).withdraw('transfer_order', 3)

    assert result['success'] is True
    assert result['data']['idempotent'] is True


def test_transfer_order_withdraw_rejects_decided_approval():
    ds = _FakeDS({'id': 3, 'status': 'released', 'approval_status': 'approved'})
    result = ApprovalFlow(ds).withdraw('transfer_order', 3)
    assert result['success'] is False
    assert result['code'] == 'INVALID_STATUS'


# ---------------------------------------------------------------- fail-closed

def test_unregistered_type_raises():
    flow = ApprovalFlow(_FakeDS())
    with pytest.raises(ApprovalWithdrawUnsupported):
        flow.withdraw('lead', 1)


def test_registry_covers_legacy_document_types_via_factory():
    """[DTBO-07 M3] 兼容视图由 approval_handlers_factory 派生的处理器映射组成。"""
    from meta.core import approval_handlers_factory as factory
    from meta.services.approval_handlers import SUBMIT_HANDLERS, WITHDRAW_HANDLERS
    legacy_withdraw = {
        'purchase_order', 'customer_invoice', 'vendor_invoice',
        'sales_order', 'sales_quotation', 'transfer_order',
    }
    legacy_submit = legacy_withdraw | {'absence_request', 'overtime_request'}
    assert legacy_withdraw <= set(WITHDRAW_HANDLERS)
    assert legacy_submit <= set(SUBMIT_HANDLERS)
    assert set(WITHDRAW_HANDLERS) == set(factory.handler_object_ids())
    assert set(SUBMIT_HANDLERS) == set(factory.handler_object_ids())


# ---------------------------------------------------------------- submit / decide

def test_submit_purchase_order_delegates_to_status_update(bo_execute):
    flow = ApprovalFlow(_FakeDS())
    result = flow.submit('purchase_order', 7, actor='u1')
    assert result['success'] is True
    assert bo_execute[0] == ('purchase_order', 'crud_update',
                             {'id': 7, 'status': 'submitted'})


def test_submit_declared_action_delegates(bo_execute):
    flow = ApprovalFlow(_FakeDS())
    flow.submit('sales_quotation', 8)
    assert bo_execute[0] == ('sales_quotation', 'submit', {'id': 8})


def test_submit_unregistered_type_raises():
    with pytest.raises(ApprovalFlowUnsupported):
        ApprovalFlow(_FakeDS()).submit('lead', 1)


def test_decide_delegates_to_decision_effect(monkeypatch):
    captured = {}

    def fake_decide(data_source, task_id, **kwargs):
        captured['ds'] = data_source
        captured['task_id'] = task_id
        captured['kwargs'] = kwargs
        return {'success': True}

    import meta.core.decision_effect as decision_effect
    monkeypatch.setattr(decision_effect, 'decide_and_apply', fake_decide)

    ds = _FakeDS()
    result = ApprovalFlow(ds).decide('t-1', 'approve', actor='reviewer',
                                     reason='符合要求')

    assert result == {'success': True}
    assert captured['ds'] is ds
    assert captured['task_id'] == 't-1'
    assert captured['kwargs']['decision'] == 'approve'
    assert captured['kwargs']['actor'] == 'reviewer'
    assert captured['kwargs']['comment'] == '符合要求'