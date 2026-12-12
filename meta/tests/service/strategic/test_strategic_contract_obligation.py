# -*- coding: utf-8 -*-
"""[v443 2026-12-03] 战略合同义务服务契约测试（§8.6 / §8.9 / AC-14）。

覆盖:
  · 创建门禁：类型 obligation_enabled + 合同 published + 必填字段；
  · 字段白名单：状态/完成时间不接受外部写入；
  · complete / waive 状态推进（updated_at_column=None）与幂等；
  · run_overdue：pending 且已过期 → overdue，单条失败不影响整批；
  · BO Action 回执。
"""

import types

import pytest

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.services import strategic_contract_obligation as ob


class FakeDS:
    def __init__(self, *, contract=None, contract_type=None,
                 obligations=None, overdue_rows=None):
        self.contract = contract
        self.contract_type = contract_type
        self.obligations = list(obligations or [])
        self.overdue_rows = list(overdue_rows or [])
        self.queries = []
        self.updates = []

    def query(self, sql, params=None):
        text = ' '.join(sql.lower().split())
        self.queries.append((text, list(params or [])))
        params = list(params or [])
        if 'from contracts where id' in text:
            row = self.contract
            return [row] if row and row.get('id') == params[0] else []
        if 'from contract_types where id' in text:
            row = self.contract_type
            return [row] if row and row.get('id') == params[0] else []
        if 'from contract_obligations where status =' in text:
            return list(self.overdue_rows)
        if 'from contract_obligations where id' in text:
            return [r for r in self.obligations if r['id'] == params[0]]
        raise AssertionError('unexpected query: ' + sql)

    def update(self, table_name, id_value, data):
        self.updates.append((table_name, id_value, dict(data)))
        for row in self.obligations:
            if row['id'] == id_value:
                row.update(data)
        return True


class FakeFramework:
    def __init__(self, success=True, message=''):
        self.success = success
        self.message = message
        self.creates = []

    def execute(self, object_type, action, data):
        self.creates.append((object_type, action, dict(data)))
        return types.SimpleNamespace(
            success=self.success, message=self.message,
            data={'id': 201} if self.success else None)


def make_contract(**overrides):
    data = {'id': 1, 'status': 'published', 'contract_type_id': 10}
    data.update(overrides)
    return data


def make_type(**overrides):
    data = {'id': 10, 'is_obligation_enabled': 1}
    data.update(overrides)
    return data


def make_obligation(**overrides):
    data = {'id': 31, 'contract_id': 1, 'status': 'pending'}
    data.update(overrides)
    return data


def test_create_success_whitelists_fields():
    ds = FakeDS(contract=make_contract(), contract_type=make_type())
    framework = FakeFramework()
    result = ob.ContractObligationService(ds, framework).create(1, {
        'obligation_type': 'payment', 'title': '首付款', 'due_date': '2026-12-31',
        'amount': 100, 'status': 'done', 'completed_at': 'x',
    })

    assert result == {'obligation_id': 201, 'contract_id': 1,
                      'status': 'pending'}
    object_type, action, data = framework.creates[0]
    assert (object_type, action) == ('contract_obligation', 'crud_create')
    assert data == {'obligation_type': 'payment', 'title': '首付款',
                    'due_date': '2026-12-31', 'amount': 100,
                    'contract_id': 1, 'status': 'pending'}


def test_create_rejected_when_type_disabled():
    ds = FakeDS(contract=make_contract(),
                contract_type=make_type(is_obligation_enabled=0))
    with pytest.raises(ContractError) as exc:
        ob.ContractObligationService(ds, FakeFramework()).create(1, {
            'obligation_type': 'payment', 'title': 'x', 'due_date': '2026-12-31'})
    assert exc.value.code == ContractErrorCode.OBLIGATION_DISABLED


def test_create_rejected_when_contract_not_published():
    ds = FakeDS(contract=make_contract(status='draft'),
                contract_type=make_type())
    with pytest.raises(ContractError) as exc:
        ob.ContractObligationService(ds, FakeFramework()).create(1, {
            'obligation_type': 'payment', 'title': 'x', 'due_date': '2026-12-31'})
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_PUBLISHED


def test_create_rejects_missing_required_fields():
    ds = FakeDS(contract=make_contract(), contract_type=make_type())
    with pytest.raises(ContractError) as exc:
        ob.ContractObligationService(ds, FakeFramework()).create(
            1, {'obligation_type': 'payment'})
    assert exc.value.code == ContractErrorCode.OBLIGATION_STATE_INVALID
    assert 'title' in str(exc.value)
    assert 'due_date' in str(exc.value)


def test_create_maps_framework_failure():
    ds = FakeDS(contract=make_contract(), contract_type=make_type())
    framework = FakeFramework(success=False, message='constraint')
    with pytest.raises(ContractError) as exc:
        ob.ContractObligationService(ds, framework).create(1, {
            'obligation_type': 'payment', 'title': 'x', 'due_date': '2026-12-31'})
    assert exc.value.code == ContractErrorCode.OBLIGATION_STATE_INVALID
    assert 'constraint' in str(exc.value)


def test_complete_pending(monkeypatch):
    ds = FakeDS(obligations=[make_obligation()])
    calls = []
    monkeypatch.setattr(ob, 'apply_state',
                        lambda *a, **k: calls.append((a, k)))

    result = ob.ContractObligationService(ds, FakeFramework()).complete(31)

    assert result == {'obligation_id': 31, 'status': 'done'}
    assert calls[0][0] == (ds, 'contract_obligation', 'contract_obligations',
                           'complete', 31)
    assert calls[0][1]['updated_at_column'] is None
    assert calls[0][1]['extra_fields']['completed_at']


def test_complete_is_idempotent(monkeypatch):
    ds = FakeDS(obligations=[make_obligation(status='done')])
    monkeypatch.setattr(ob, 'apply_state',
                        lambda *a, **k: pytest.fail('不应重复推进'))
    result = ob.ContractObligationService(ds, FakeFramework()).complete(31)
    assert result == {'obligation_id': 31, 'status': 'done',
                      'already_done': True}


def test_complete_rejected_from_waived():
    ds = FakeDS(obligations=[make_obligation(status='waived')])
    with pytest.raises(ContractError) as exc:
        ob.ContractObligationService(ds, FakeFramework()).complete(31)
    assert exc.value.code == ContractErrorCode.OBLIGATION_STATE_INVALID


def test_waive_overdue(monkeypatch):
    ds = FakeDS(obligations=[make_obligation(status='overdue')])
    calls = []
    monkeypatch.setattr(ob, 'apply_state',
                        lambda *a, **k: calls.append((a, k)))
    result = ob.ContractObligationService(ds, FakeFramework()).waive(31)
    assert result == {'obligation_id': 31, 'status': 'waived'}
    assert calls[0][0][3] == 'waive'


def test_run_overdue_marks_and_records_failure(monkeypatch):
    ds = FakeDS(overdue_rows=[
        {'id': 31, 'contract_id': 1, 'status': 'pending',
         'due_date': '2026-11-30'},
        {'id': 32, 'contract_id': 2, 'status': 'pending',
         'due_date': '2026-11-29'},
    ])

    def fake_apply_state(ds_, object_type, table, action, record_id,
                         record=None, extra_fields=None,
                         updated_at_column=None):
        if record_id == 32:
            raise RuntimeError('race')

    monkeypatch.setattr(ob, 'apply_state', fake_apply_state)

    result = ob.ContractObligationService(ds, FakeFramework()).run_overdue(
        '2026-12-03')

    assert result['scanned'] == 2
    assert result['changed'] == 1
    assert result['obligations'][0]['obligation_id'] == 31
    assert result['failed'][0]['obligation_id'] == 32
    assert result['failed'][0]['code'] == \
        ContractErrorCode.OBLIGATION_STATE_INVALID


def test_create_handler_and_id_guards(monkeypatch):
    service = ob.ContractObligationService()
    monkeypatch.setattr(service, 'create',
                        lambda contract_id, payload: {'obligation_id': 201})
    monkeypatch.setattr(
        'meta.services.strategic_contract_obligation.ContractObligationService',
        lambda: service)

    assert ob.obligation_create_handler({})['code'] == \
        ContractErrorCode.ACTION_ERROR
    receipt = ob.obligation_create_handler({'contract_id': 1})
    assert receipt['success'] is True
    assert receipt['data']['obligation_id'] == 201


def test_complete_handler(monkeypatch):
    service = ob.ContractObligationService()
    monkeypatch.setattr(service, 'complete',
                        lambda obligation_id: {'obligation_id': obligation_id,
                                               'status': 'done'})
    monkeypatch.setattr(
        'meta.services.strategic_contract_obligation.ContractObligationService',
        lambda: service)

    assert ob.obligation_complete_handler({})['code'] == \
        ContractErrorCode.ACTION_ERROR
    receipt = ob.obligation_complete_handler({'obligation_id': 31})
    assert receipt['success'] is True
    assert receipt['message'] == '义务已完成'