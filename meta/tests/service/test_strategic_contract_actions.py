# -*- coding: utf-8 -*-
"""契约：战略合同 action_runtime 声明完整性（v441 服务动作补全）。

校验 contract.yaml 声明的动作与 transitions 一一对应，且续约 handler
可解析、缺参时返回结构化失败回执。
"""

from pathlib import Path

from meta.core import yaml_compat as yaml

SCHEMA = (Path(__file__).resolve().parents[3]
          / 'meta' / 'schemas' / 'contract.yaml')

REQUIRED_ACTIONS = {
    'contract.submit', 'contract.publish', 'contract.reject',
    'contract.start_amendment', 'contract.submit_amendment',
    'contract.terminate', 'contract.close', 'contract.expire',
    'contract.hold', 'contract.resume', 'contract.cancel',
}
RENEW_HANDLER = 'meta.services.strategic_contract_actions:renew_handler'
TERMINATE_HANDLER = ('meta.services.strategic_contract_revision:'
                     'termination_request_handler')


def _declarations():
    raw = yaml.safe_load(SCHEMA.read_bytes()) or {}
    return {item['action_ref']: item
            for item in raw.get('action_runtime') or []}


def test_contract_transitions_all_exposed():
    """每个 transition 都必须有同名 action_runtime（否则 API 不可调用）。"""
    raw = yaml.safe_load(SCHEMA.read_bytes()) or {}
    transitions = {'contract.' + item['action'] for item in raw.get('transitions') or []}
    declared = set(_declarations())
    assert transitions - declared == set()
    assert REQUIRED_ACTIONS <= declared


def test_terminate_declares_handler_and_schema():
    item = _declarations()['contract.terminate']
    assert item['handler'] == TERMINATE_HANDLER
    assert item['idempotent'] is False
    assert item.get('reason')
    assert item['input_schema']['properties']['id']['type'] == 'integer'


def test_terminate_handler_resolves():
    from meta.core.action_runtime_loader import resolve_handler
    assert callable(resolve_handler(TERMINATE_HANDLER))


def test_close_only_from_expired():
    raw = yaml.safe_load(SCHEMA.read_bytes()) or {}
    close = next(item for item in raw['transitions']
                 if item['action'] == 'close')
    assert close['from'] == ['expired']


def test_renew_declares_handler_reason_and_schema():
    item = _declarations()['contract.renew']
    assert item['handler'] == RENEW_HANDLER
    assert item.get('reason')
    assert item['input_schema']['properties']['id']['type'] == 'integer'
    assert item['output_schema']['properties']['new_contract_id']['type'] == 'integer'


def test_renew_handler_resolves():
    from meta.core.action_runtime_loader import resolve_handler
    assert callable(resolve_handler(RENEW_HANDLER))


def test_renew_handler_missing_id_returns_error():
    from meta.services.strategic_contract_actions import renew_handler
    result = renew_handler({})
    assert result['success'] is False
    assert result['code'] == 'SC_ERR_INVALID_ARGUMENT'


# ---------------------------------------------------------------- renew 逻辑

class _FakeDataSource:
    def __init__(self, contract, contract_type, renewals=None):
        self._contract = contract
        self._contract_type = contract_type
        self._renewals = list(renewals or [])

    def query(self, sql, params=None):
        if 'previous_contract_id' in sql:
            return [dict(row) for row in self._renewals]
        if 'FROM contracts' in sql:
            return [dict(self._contract)]
        if 'FROM contract_types' in sql:
            return [dict(self._contract_type)]
        raise AssertionError('unexpected sql: %s' % sql)


class _FakeResult:
    success = True
    message = ''

    def __init__(self, data):
        self.data = data


class _FakeFramework:
    def __init__(self):
        self.created = []

    def transaction(self):
        import contextlib
        return contextlib.nullcontext()

    def execute(self, object_type, action, data):
        self.created.append((object_type, action, dict(data)))
        return _FakeResult({'id': 88})


def _contract(**overrides):
    base = {
        'id': 1, 'contract_no': 'SC-202601-00001', 'title': '年度框架协议',
        'contract_type_id': 7, 'counterparty_type': 'customer',
        'customer_id': 11, 'supplier_id': None, 'counterparty_name': '甲方',
        'org_id': 2, 'owner_id': 3, 'currency_id': 'CNY', 'amount': 1000,
        'source_template_version_id': 5, 'is_signature_required': 1,
        'status': 'published', 'effective_from': '2026-01-01',
        'effective_to': '2026-12-31',
    }
    base.update(overrides)
    return base


def test_renew_creates_new_contract_and_marks_old(monkeypatch):
    from meta.services.strategic_contract_actions import StrategicContractActions

    monkeypatch.setattr(
        'meta.services.document_number_service.DocumentNumberService.allocate_for',
        lambda self, *args, **kwargs: 'SC-202701-00001')
    applied = []
    monkeypatch.setattr(
        'meta.core.state_action.apply_state',
        lambda ds, object_type, table, action, record_id, **kwargs:
            applied.append((object_type, table, action, record_id)))

    framework = _FakeFramework()
    service = StrategicContractActions(
        data_source=_FakeDataSource(_contract(), {'id': 7, 'is_signature_required': 1,
                                                  'renewal_term_months': 12}),
        framework=framework)

    result = service.renew(1, effective_from='2027-01-01')

    assert result == {'old_contract_id': 1, 'new_contract_id': 88,
                      'contract_no': 'SC-202701-00001', 'status': 'renewed'}
    (object_type, action, data), = framework.created
    assert (object_type, action) == ('contract', 'crud_create')
    assert data['previous_contract_id'] == 1
    assert data['status'] == 'draft'
    assert data['contract_no'] == 'SC-202701-00001'
    assert data['effective_from'] == '2027-01-01'
    assert data['effective_to'] == '2028-01-01'
    assert data['is_signature_required'] == 1
    assert applied == [('contract', 'contracts', 'renew', 1)]


def test_renew_rejects_non_renewable_status(monkeypatch):
    from meta.services.strategic_contract_actions import (
        StrategicContractActions, StrategicContractError)

    service = StrategicContractActions(
        data_source=_FakeDataSource(_contract(status='draft'),
                                    {'id': 7, 'renewal_term_months': 12}),
        framework=_FakeFramework())

    try:
        service.renew(1)
    except StrategicContractError as error:
        assert error.code == 'SC_RENEWAL_STATE_INVALID'
    else:  # pragma: no cover - 未抛异常即失败
        raise AssertionError('draft 合同不应允许续约')


# ------------------------------------------------------ 续约并发 / 到期收敛
def test_contract_declares_partial_unique_renewal_index():
    raw = yaml.safe_load(SCHEMA.read_bytes()) or {}
    index = next(item for item in raw['indexes']
                 if item['name'] == 'uq_contracts_previous')
    assert index['unique'] is True
    assert index['type'] == 'partial'
    assert index['fields'] == ['previous_contract_id']
    assert 'is not null' in index['condition']


def test_expire_allows_on_hold_contracts():
    raw = yaml.safe_load(SCHEMA.read_bytes()) or {}
    expire = next(item for item in raw['transitions']
                  if item['action'] == 'expire')
    assert expire['from'] == ['published', 'on_hold']


def test_renew_rejects_when_renewal_already_exists(monkeypatch):
    from meta.services.strategic_contract_actions import (
        StrategicContractActions, StrategicContractError)

    monkeypatch.setattr(
        'meta.services.document_number_service.DocumentNumberService.allocate_for',
        lambda self, *args, **kwargs: 'SC-202701-00001')
    framework = _FakeFramework()
    service = StrategicContractActions(
        data_source=_FakeDataSource(
            _contract(),
            {'id': 7, 'renewal_term_months': 12},
            renewals=[{'id': 88, 'contract_no': 'SC-202701-00001'}]),
        framework=framework)

    try:
        service.renew(1, effective_from='2027-01-01')
    except StrategicContractError as error:
        assert error.code == 'SC_RENEWAL_STATE_INVALID'
        assert 'SC-202701-00001' in str(error)
    else:  # pragma: no cover - 未抛异常即失败
        raise AssertionError('已有续约合同时不应重复续约')
    assert framework.created == []


def test_renew_maps_unique_constraint_conflict(monkeypatch):
    import types

    from meta.services.strategic_contract_actions import (
        StrategicContractActions, StrategicContractError)

    monkeypatch.setattr(
        'meta.services.document_number_service.DocumentNumberService.allocate_for',
        lambda self, *args, **kwargs: 'SC-202701-00001')

    class ConflictFramework(_FakeFramework):
        def execute(self, object_type, action, data):
            return types.SimpleNamespace(
                success=False,
                message='UNIQUE constraint failed: contracts.previous_contract_id')

    service = StrategicContractActions(
        data_source=_FakeDataSource(_contract(),
                                    {'id': 7, 'renewal_term_months': 12}),
        framework=ConflictFramework())

    try:
        service.renew(1, effective_from='2027-01-01')
    except StrategicContractError as error:
        assert error.code == 'SC_RENEWAL_STATE_INVALID'
        assert '并发续约' in str(error)
    else:  # pragma: no cover - 未抛异常即失败
        raise AssertionError('唯一约束冲突应映射为续约状态无效')