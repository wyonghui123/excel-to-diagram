# -*- coding: utf-8 -*-
"""[P4-5b 2026-11-23] 字段级历史：策略单一解析点 + TransitionService 写入路径。"""
import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core import audit_field_policy
from meta.core import transition_engine as engine
from meta.core.state_action import apply_state
from meta.tests.shared import transition_event_fixtures as fixtures


VARIANTS = """
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
"""


class _ActionConfig:
    def __init__(self, fields='changed_only', exclude=(), enabled=True):
        self.fields = fields
        self.exclude = list(exclude)
        self.enabled = enabled
        self.log_message = None


class _AuditConfig:
    def __init__(self, config=None, enabled=True):
        self.enabled = enabled
        self._config = config or _ActionConfig()

    def get_action_config(self, action):
        return self._config if action == 'crud_update' else None


class _Meta:
    def __init__(self, config=None, enabled=True):
        self.audit = _AuditConfig(config, enabled)


class _Recorder:
    """替身 AuditService：记录调用参数，不接触真实表结构。"""

    calls = []
    fail = False

    def __init__(self, data_source):
        self.data_source = data_source

    def log(self, object_type, object_id, action, **kwargs):
        if self.fail:
            raise RuntimeError('audit backend down')
        _Recorder.calls.append((object_type, object_id, action, kwargs))
        return True


@pytest.fixture()
def recorder(monkeypatch):
    _Recorder.calls = []
    _Recorder.fail = False
    monkeypatch.setattr('meta.services.audit_service.AuditService', _Recorder)
    monkeypatch.setattr('meta.core.datasource.resolve_audit_data_source',
                        lambda data_source: data_source)
    monkeypatch.setattr('meta.core.yaml_loader.get_meta_object',
                        lambda object_type: _Meta())
    return _Recorder


def _transitions(tmp_path):
    text = '\n'.join([
        'id: demo',
        'semantics:',
        '  category: business_document',
        'document:',
        '  document_type_field: order_type',
        'fields:',
        '  - id: order_type',
        '    type: string',
        '  - id: status',
        '    type: string',
        'transitions:',
        VARIANTS,
    ])
    (tmp_path / 'demo.yaml').write_text(text, encoding='utf-8')
    return engine.load_transitions(tmp_path)['demo']


def test_business_only_skips_system_fields():
    tracking = audit_field_policy.FieldTracking(True, 'business_only')
    names = audit_field_policy.resolve_field_names(
        tracking, ['status', 'order_type', 'updated_at', 'version', 'id'])
    assert names == ['status', 'order_type']


def test_changed_only_skips_unchanged_values():
    tracking = audit_field_policy.FieldTracking(True, 'changed_only')
    changes = audit_field_policy.select_changes(
        tracking, {'status': 'draft', 'order_type': 'service'},
        {'status': 'submitted', 'order_type': 'service'})
    assert changes == {'status': ('draft', 'submitted')}


def test_explicit_field_list_is_honoured():
    config = _ActionConfig(fields=['status'])
    tracking = audit_field_policy.tracking_from_config(config)
    assert tracking.mode == 'explicit'
    changes = audit_field_policy.select_changes(
        tracking, {'status': 'draft', 'order_type': 'service'},
        {'status': 'submitted', 'order_type': 'enterprise'})
    assert changes == {'status': ('draft', 'submitted')}


def test_apply_state_writes_one_audit_per_changed_field(tmp_path, recorder):
    transitions = _transitions(tmp_path)
    connection = fixtures.new_variant_connection('service')
    try:
        apply_state(connection, 'demo', fixtures.VARIANT_TABLE, 'submit', 1,
                    extra_fields={'order_type': 'enterprise'},
                    transitions=transitions)
    finally:
        connection.close()

    captured = {call[3]['field_name']: (call[3]['old_value'], call[3]['new_value'])
                for call in recorder.calls}
    assert captured == {
        'status': ('draft', 'submitted_for_review'),
        'order_type': ('service', 'enterprise'),
    }
    change_sets = {call[3]['change_set_id'] for call in recorder.calls}
    assert len(change_sets) == 1


def test_audit_can_be_disabled_per_call(tmp_path, recorder):
    transitions = _transitions(tmp_path)
    connection = fixtures.new_variant_connection('service')
    try:
        apply_state(connection, 'demo', fixtures.VARIANT_TABLE, 'submit', 1,
                    transitions=transitions, audit=False)
        assert fixtures.variant_status_of(connection) == 'submitted_for_review'
    finally:
        connection.close()
    assert recorder.calls == []


def test_audit_failure_does_not_rollback_business(tmp_path, recorder):
    recorder.fail = True
    transitions = _transitions(tmp_path)
    connection = fixtures.new_variant_connection('service')
    try:
        result = apply_state(connection, 'demo', fixtures.VARIANT_TABLE,
                             'submit', 1, transitions=transitions)
        assert result['to_state'] == 'submitted_for_review'
        assert fixtures.variant_status_of(connection) == 'submitted_for_review'
    finally:
        connection.close()
