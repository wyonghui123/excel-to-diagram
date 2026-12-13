# -*- coding: utf-8 -*-
"""[v442 2026-12-03] 战略合同修订服务契约测试（§8.4 / §8.9）。

覆盖:
  · start 前置校验（published / 类型 / amendment 版本绑定 / 必填项）；
  · 四类修订分流：administrative 不动合同、amendment 切当前版本、termination
    终止合同、price_update 仅置链接 out_of_sync；
  · apply 仅 approved、已 applied 幂等；
  · handler 参数与错误回执。
"""

import types

import pytest

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.services.strategic_contract_revision import (
    ContractRevisionService,
    revision_apply_handler,
    termination_request_handler,
)


class FakeDS:
    def __init__(self, *, contract=None, revisions=None, versions=None,
                 links=None):
        self.contract = contract
        self.revisions = list(revisions or [])
        self.versions = list(versions or [])
        self.links = list(links or [{'id': 101}, {'id': 102}])
        self.updates = []
        self.executes = []

    def query(self, sql, params=None):
        text = ' '.join(sql.lower().split())
        params = list(params or [])
        if 'from contracts where id' in text:
            row = self.contract
            return [row] if row and row.get('id') == params[0] else []
        if 'from contract_revisions where id' in text:
            return [r for r in self.revisions if r['id'] == params[0]]
        if 'from contract_versions where id' in text:
            return [v for v in self.versions
                    if v['id'] == params[0] and v['contract_id'] == params[1]]
        if 'from contract_links where contract_id' in text:
            return [dict(link) for link in self.links]
        raise AssertionError('unexpected query: ' + sql)

    def update(self, table_name, id_value, data):
        self.updates.append((table_name, id_value, dict(data)))
        return True

    def execute(self, command, params=None):
        # 租户守卫用 PRAGMA table_info 探测列，属基础设施调用，不计入业务写断言
        if not str(command).lstrip().upper().startswith('PRAGMA'):
            self.executes.append((command, list(params or [])))
        return types.SimpleNamespace(rowcount=1)


class FakeTransaction:
    def __init__(self, framework):
        self.framework = framework

    def __enter__(self):
        self.framework.entered += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        self.framework.exited += 1
        self.framework.rolled_back = exc_type is not None
        return False


class FakeFramework:
    def __init__(self):
        self.creates = []
        self.entered = 0
        self.exited = 0
        self.rolled_back = False

    def transaction(self):
        return FakeTransaction(self)

    def execute(self, object_type, action, data):
        assert object_type == 'contract_revision'
        assert action == 'crud_create'
        self.creates.append(dict(data))
        return types.SimpleNamespace(
            success=True, message='', data={'id': 700 + len(self.creates)})


@pytest.fixture
def state_calls(monkeypatch):
    calls = []

    def fake_apply(data_source, object_type, table, action, record_id, **kwargs):
        calls.append({'object_type': object_type, 'table': table,
                      'action': action, 'record_id': record_id,
                      'kwargs': kwargs})
        return {}

    monkeypatch.setattr('meta.core.state_action.apply_state', fake_apply)
    return calls


def make_contract(**overrides):
    data = {
        'id': 1,
        'status': 'published',
        'owner_id': 5,
        'current_version_id': 11,
        'effective_from': '2026-01-01',
    }
    data.update(overrides)
    return data


def make_revision(**overrides):
    data = {
        'id': 31,
        'contract_id': 1,
        'revision_type': 'amendment',
        'from_version_id': 11,
        'to_version_id': 12,
        'reason': '价格调整',
        'effective_date': '2026-02-01',
        'requested_by': 5,
        'status': 'approved',
    }
    data.update(overrides)
    return data


def make_version(**overrides):
    data = {'id': 12, 'contract_id': 1, 'version_no': 2,
            'status': 'published'}
    data.update(overrides)
    return data


def build(contract=None, revisions=None, versions=None):
    ds = FakeDS(contract=contract or make_contract(),
                revisions=revisions, versions=versions)
    framework = FakeFramework()
    return ContractRevisionService(ds, framework), ds, framework


def payload(**overrides):
    data = {'reason': '价格调整', 'effective_date': '2026-02-01',
            'requested_by': 5}
    data.update(overrides)
    return data


def test_start_rejects_unpublished_contract(state_calls):
    service, _ds, framework = build(contract=make_contract(status='draft'))

    with pytest.raises(ContractError) as excinfo:
        service.start(1, 'administrative', payload())

    assert excinfo.value.code == ContractErrorCode.CONTRACT_NOT_PUBLISHED
    assert framework.entered == 0


def test_start_rejects_unknown_type(state_calls):
    service, _ds, _framework = build()

    with pytest.raises(ContractError) as excinfo:
        service.start(1, 'unknown', payload())

    assert excinfo.value.code == ContractErrorCode.REVISION_TYPE_MISMATCH


def test_start_amendment_requires_to_version(state_calls):
    service, _ds, _framework = build()

    with pytest.raises(ContractError) as excinfo:
        service.start(1, 'amendment', payload())

    assert excinfo.value.code == ContractErrorCode.REVISION_TYPE_MISMATCH


def test_start_non_amendment_rejects_version_binding(state_calls):
    service, _ds, _framework = build(versions=[make_version()])

    with pytest.raises(ContractError) as excinfo:
        service.start(1, 'administrative', payload(to_version_id=12))

    assert excinfo.value.code == ContractErrorCode.REVISION_TYPE_MISMATCH


def test_start_administrative_creates_revision_without_contract_transition(
        state_calls):
    service, _ds, framework = build()

    result = service.start(1, 'administrative', payload())

    assert result['revision_id'] == 701
    assert result['status'] == 'draft'
    assert len(framework.creates) == 1
    created = framework.creates[0]
    assert created['revision_type'] == 'administrative'
    assert created['from_version_id'] == 11
    assert 'to_version_id' not in created
    assert '"reason": "价格调整"' in created['payload_json']
    assert state_calls == []


def test_apply_administrative_skips_business_writes(state_calls):
    revision = make_revision(revision_type='administrative', to_version_id=None)
    service, ds, framework = build(revisions=[revision])

    result = service.apply(31)

    assert result == {
        'revision_id': 31,
        'contract_id': 1,
        'revision_type': 'administrative',
        'status': 'applied',
        'already_applied': False,
    }
    # AC-04：不切当前版本、不终止合同、不置链接 out_of_sync，仅记录修订单应用。
    assert ds.updates == []
    assert ds.executes == []
    assert framework.entered == 1 and framework.exited == 1
    assert len(state_calls) == 1
    assert state_calls[0]['object_type'] == 'contract_revision'
    assert state_calls[0]['action'] == 'apply'
    assert state_calls[0]['record_id'] == 31
    assert state_calls[0]['kwargs']['extra_fields']['applied_at']


def test_apply_already_applied_is_idempotent(state_calls):
    revision = make_revision(revision_type='administrative',
                             to_version_id=None, status='applied')
    service, ds, framework = build(revisions=[revision])

    result = service.apply(31)

    assert result == {'revision_id': 31, 'status': 'applied',
                      'already_applied': True}
    assert ds.updates == []
    assert framework.entered == 0
    assert state_calls == []


def test_start_amendment_moves_contract_to_draft_amendment(state_calls):
    service, _ds, framework = build(versions=[make_version(status='draft')])

    result = service.start(1, 'amendment', payload(to_version_id=12))

    assert result['to_version_id'] == 12
    assert framework.creates[0]['to_version_id'] == 12
    assert state_calls[0]['object_type'] == 'contract'
    assert state_calls[0]['action'] == 'start_amendment'
    assert state_calls[0]['record_id'] == 1


def test_apply_requires_approved(state_calls):
    service, _ds, framework = build(
        revisions=[make_revision(status='submitted')])

    with pytest.raises(ContractError) as excinfo:
        service.apply(31)

    assert excinfo.value.code == ContractErrorCode.REVISION_STATE_INVALID
    assert framework.entered == 0


def test_apply_is_idempotent_when_already_applied(state_calls):
    service, _ds, framework = build(
        revisions=[make_revision(status='applied')])

    result = service.apply(31)

    assert result['already_applied'] is True
    assert result['status'] == 'applied'
    assert framework.entered == 0
    assert state_calls == []


def test_apply_amendment_requires_published_version(state_calls):
    service, _ds, _framework = build(
        revisions=[make_revision()],
        versions=[make_version(status='pending')])

    with pytest.raises(ContractError) as excinfo:
        service.apply(31)

    assert excinfo.value.code == ContractErrorCode.REVISION_STATE_INVALID
    assert excinfo.value.details['version_status'] == 'pending'


def test_apply_amendment_switches_current_version_and_links(state_calls):
    service, ds, _framework = build(
        revisions=[make_revision()],
        versions=[make_version()])

    result = service.apply(31)

    assert result['status'] == 'applied'
    assert ds.updates == [('contracts', 1, {'current_version_id': 12})]
    link_params = [params for sql, params in ds.executes
                   if 'UPDATE contract_links' in sql]
    assert link_params == [
        ['out_of_sync', 12, 5, 101],
        ['out_of_sync', 12, 5, 102],
    ]
    assert state_calls[-1]['object_type'] == 'contract_revision'
    assert state_calls[-1]['action'] == 'apply'
    assert state_calls[-1]['kwargs']['extra_fields']['applied_at']


def test_apply_termination_transitions_contract_and_version(state_calls):
    service, ds, _framework = build(
        revisions=[make_revision(revision_type='termination',
                                 to_version_id=None)],
        versions=[make_version(id=11)])

    service.apply(31)

    assert ds.updates == []
    assert [c['object_type'] for c in state_calls] == [
        'contract', 'contract_version', 'contract_revision']
    assert state_calls[0]['action'] == 'terminate'
    extra = state_calls[0]['kwargs']['extra_fields']
    assert extra['terminated_reason'] == '价格调整'
    assert extra['terminated_at']
    assert state_calls[1]['action'] == 'terminate'
    assert state_calls[1]['record_id'] == 11
    assert state_calls[-1]['action'] == 'apply'
    link_params = [params for sql, params in ds.executes
                   if 'UPDATE contract_links' in sql]
    assert link_params == [
        ['out_of_sync', 11, 5, 101],
        ['out_of_sync', 11, 5, 102],
    ]


def test_apply_termination_skips_non_published_version(state_calls):
    service, ds, _framework = build(
        revisions=[make_revision(revision_type='termination',
                                 to_version_id=None)],
        versions=[make_version(id=11, status='superseded')])

    service.apply(31)

    assert ds.updates == []
    assert [c['object_type'] for c in state_calls] == [
        'contract', 'contract_revision']
    link_params = [params for sql, params in ds.executes
                   if 'UPDATE contract_links' in sql]
    assert link_params == [
        ['out_of_sync', 11, 5, 101],
        ['out_of_sync', 11, 5, 102],
    ]


def test_apply_price_update_only_marks_links(state_calls):
    service, ds, _framework = build(
        revisions=[make_revision(revision_type='price_update',
                                 to_version_id=None)])

    service.apply(31)

    assert ds.updates == []
    link_params = [params for sql, params in ds.executes
                   if 'UPDATE contract_links' in sql]
    assert link_params == [
        ['out_of_sync', None, 5, 101],
        ['out_of_sync', None, 5, 102],
    ]
    assert [c['action'] for c in state_calls] == ['apply']


def test_handler_requires_revision_id():
    receipt = revision_apply_handler({})

    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.ACTION_ERROR


def test_handler_wraps_service_result(monkeypatch):
    class StubService:
        def apply(self, revision_id):
            return {'revision_id': revision_id, 'status': 'applied',
                    'already_applied': False}

    monkeypatch.setattr(
        'meta.services.strategic_contract_revision.ContractRevisionService',
        lambda: StubService())

    receipt = revision_apply_handler({'id': 31})

    assert receipt['success'] is True
    assert receipt['data']['revision_id'] == 31


def test_handler_returns_contract_error_code(monkeypatch):
    class StubService:
        def apply(self, revision_id):
            raise ContractError(ContractErrorCode.REVISION_STATE_INVALID,
                                '状态不允许', {'revision_status': 'draft'})

    monkeypatch.setattr(
        'meta.services.strategic_contract_revision.ContractRevisionService',
        lambda: StubService())

    receipt = revision_apply_handler({'revision_id': 31})

    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.REVISION_STATE_INVALID
    assert receipt['details']['revision_status'] == 'draft'


def test_termination_handler_requires_contract_id():
    receipt = termination_request_handler({})

    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.ACTION_ERROR


def test_termination_handler_creates_revision(monkeypatch):
    calls = []

    class StubService:
        def start(self, contract_id, revision_type, payload):
            calls.append((contract_id, revision_type, dict(payload)))
            return {'revision_id': 71, 'contract_id': contract_id,
                    'revision_type': revision_type, 'status': 'draft'}

    monkeypatch.setattr(
        'meta.services.strategic_contract_revision.ContractRevisionService',
        lambda: StubService())

    receipt = termination_request_handler(
        {'id': 1, 'reason': '业务终止', 'effective_date': '2026-03-01'})

    assert receipt['success'] is True
    assert receipt['data']['revision_id'] == 71
    assert calls == [(1, 'termination',
                      {'reason': '业务终止', 'effective_date': '2026-03-01',
                       'requested_by': None, 'from_version_id': None})]