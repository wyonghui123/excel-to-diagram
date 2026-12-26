# -*- coding: utf-8 -*-
"""告警元数据守卫（PTOM S1；spec §15.2.1 / §15.2.2 / §16.3.3）。

守卫点：
  1. alert_event.yaml inline enum 24 值与 task.yaml task_kind 收口一致；
  2. transitions ↔ rules 双轨一致（state_machine_contract.compare_rule_edges）；
  3. 状态/迁移自洽：边端点都在 states 内、三终态均可 reopen、无 terminal 出边；
  4. 权限码命名 alert_event:<action>（§16.3.3）；
  5. alert_type_profile.yaml 唯一键 / is_enabled / 索引声明齐备。
"""
from pathlib import Path

import pytest
import yaml

from meta.core.state_machine_contract import compare_rule_edges

pytestmark = pytest.mark.unit

_SCHEMA_DIR = Path(__file__).resolve().parents[4] / 'meta' / 'schemas'


def _load(name):
    with open(_SCHEMA_DIR / name, 'r', encoding='utf-8') as fh:
        return yaml.safe_load(fh)


def _field(doc, field_id):
    for field in doc.get('fields') or []:
        if field.get('id') == field_id:
            return field
    raise AssertionError('缺字段 %s' % field_id)


def test_alert_type_enum_has_24_unique_values():
    doc = _load('alert_event.yaml')
    values = [item['value'] for item in
              (_field(doc, 'alert_type').get('enum_values') or [])]
    assert len(values) == 24
    assert len(set(values)) == 24


def test_alert_type_enum_subset_of_task_kind():
    """24 值来自 task_kind 收口，必须全部存在于 task.yaml 枚举值域内。"""
    alert_doc = _load('alert_event.yaml')
    task_doc = _load('task.yaml')
    alert_values = {item['value'] for item in
                    (_field(alert_doc, 'alert_type').get('enum_values') or [])}
    task_values = {item['value'] for item in
                   (_field(task_doc, 'task_kind').get('enum_values') or [])}
    missing = sorted(alert_values - task_values)
    assert not missing, 'alert_type 值不在 task_kind 枚举内: %r' % missing


def test_transitions_and_rules_dual_track_consistent():
    doc = _load('alert_event.yaml')
    result = compare_rule_edges('alert_event', doc)
    assert result['dual_track'] is True
    assert not result['missing'], result['missing']
    assert not result['extra'], result['extra']
    assert not result['edge_changed'], result['edge_changed']


def test_states_and_transitions_self_consistent():
    doc = _load('alert_event.yaml')
    states = doc.get('states') or []
    codes = {s['code'] for s in states}
    assert codes == {'open', 'acknowledged', 'resolved', 'ignored', 'expired'}
    initial = [s['code'] for s in states if s.get('category') == 'initial']
    assert initial == ['open']
    # 生成器禁止 terminal 出边（三终态均可 reopen，全部标 normal）
    assert all(s.get('category') != 'terminal' for s in states)

    transitions = doc.get('transitions') or []
    assert len(transitions) == 6
    actions = {t['action'] for t in transitions}
    assert actions == {'alert_acknowledge', 'alert_resolve', 'alert_ignore',
                       'alert_expire', 'alert_reopen', 'alert_escalate'}
    for transition in transitions:
        assert transition['to'] in codes, transition
        for source in transition['from']:
            assert source in codes, transition
    # 三终态均有 reopen 出边（§16.3.1）
    reopen = next(t for t in transitions if t['action'] == 'alert_reopen')
    assert set(reopen['from']) == {'resolved', 'ignored', 'expired'}
    assert reopen['to'] == 'open'


def test_transition_permissions_match_spec():
    doc = _load('alert_event.yaml')
    expected = {
        'alert_acknowledge': 'alert_event:acknowledge',
        'alert_resolve': 'alert_event:resolve',
        'alert_ignore': 'alert_event:ignore',
        'alert_expire': 'alert_event:expire',
        'alert_reopen': 'alert_event:reopen',
        'alert_escalate': 'alert_event:escalate',
    }
    for transition in doc.get('transitions') or []:
        assert transition.get('permission') == expected[transition['action']]


def test_alert_type_profile_schema_contract():
    doc = _load('alert_type_profile.yaml')
    alert_type = _field(doc, 'alert_type')
    assert alert_type.get('required') is True
    assert alert_type.get('unique') is True
    assert _field(doc, 'is_enabled').get('default') is True
    assert _field(doc, 'is_action_required').get('default') is True
    assert _field(doc, 'severity').get('default') == 'minor'
    indexes = {idx.get('name') for idx in (doc.get('indexes') or [])}
    assert 'uq_alert_type_profiles_type' in indexes
    assert 'idx_alert_type_profiles_severity' in indexes
    assert doc.get('master_data_profile'), '缺 master_data_profile 声明'
