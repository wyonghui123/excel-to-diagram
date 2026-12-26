# -*- coding: utf-8 -*-
"""告警元数据守卫（PTOM S1；spec §15.2.1 / §15.2.2 / §16.3.3）。

守卫点：
  1. alert_event.yaml inline enum 24 值与 task.yaml task_kind 互斥（S5 退役后
     task_kind 保留 29 值；告警类值与 ALERT_TYPE_SEEDS 静态真源一致）；
  2. transitions ↔ rules 双轨一致（state_machine_contract.compare_rule_edges）；
  3. 状态/迁移自洽：边端点都在 states 内、三终态均可 reopen、无 terminal 出边；
  4. 权限码命名 alert_event:<action>（§16.3.3）；
  5. alert_type_profile.yaml 唯一键 / is_enabled / 索引声明齐备。
"""
import re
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


def test_alert_type_enum_disjoint_from_task_kind():
    """S5：24 告警值已退役出 task_kind（保留 29 值），两枚举互斥。"""
    alert_doc = _load('alert_event.yaml')
    task_doc = _load('task.yaml')
    alert_values = {item['value'] for item in
                    (_field(alert_doc, 'alert_type').get('enum_values') or [])}
    task_values = {item['value'] for item in
                   (_field(task_doc, 'task_kind').get('enum_values') or [])}
    assert len(task_values) == 29
    overlap = sorted(alert_values & task_values)
    assert not overlap, 'alert_type 已退役值仍在 task_kind 枚举内: %r' % overlap


def test_alert_type_and_task_kind_static_truth():
    """S5：静态真源 — alert_type = ALERT_TYPE_SEEDS 24，task_kind 扣除退役后 29。"""
    from meta.migrations import v694__alert_event_metadata as v694
    from meta.tools.schema_lint import build_enum_truth
    truth = build_enum_truth(_SCHEMA_DIR.parent / 'migrations')
    alert_doc = _load('alert_event.yaml')
    task_doc = _load('task.yaml')
    alert_values = {item['value'] for item in
                    (_field(alert_doc, 'alert_type').get('enum_values') or [])}
    task_values = {item['value'] for item in
                   (_field(task_doc, 'task_kind').get('enum_values') or [])}
    seed_values = {row[0] for row in v694.ALERT_TYPE_SEEDS}
    assert truth['types']['alert_type'] == alert_values == seed_values
    # v693 历史大写旧名由 governance legacy_renamed 抵消，不入 schema
    legacy_upper = {'SELF_EVAL', 'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK',
                    'EMPLOYEE_ACK', 'APPROVAL'}
    assert truth['types']['task_kind'] - legacy_upper == task_values
    assert set(truth['retired']['task_kind']) == alert_values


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


# ── S4：读模型白名单 ⊆ schema / 标签元数据派生 / 禁前缀查询 ──────────────

_REPO_ROOT = _SCHEMA_DIR.parents[1]


def test_read_model_whitelist_subset_of_schema_fields():
    from meta.core.schema_metadata import schema_field_names
    from meta.services import alert_event_read_model as rm
    fields = set(schema_field_names('alert_event'))
    # v697 收尾：legacy_task_id 回链列已从 schema / 读模型全链路移除
    assert 'legacy_task_id' not in fields
    assert 'legacy_task_id' not in rm.FILTER_FIELDS
    assert set(rm.FILTER_FIELDS) <= fields, rm.FILTER_FIELDS - fields
    assert set(rm.ORDER_FIELDS) <= fields, rm.ORDER_FIELDS - fields
    # 输出字段 = schema 字段 + profile JOIN 派生字段
    derived = {'label', 'action_required', 'assignee_role'}
    assert set(rm._OUTPUT_FIELDS) <= fields | derived, (
        set(rm._OUTPUT_FIELDS) - fields - derived)
    assert {'label', 'reopen_count'} <= set(rm._OUTPUT_FIELDS)


def test_alert_type_label_comes_from_enum_metadata():
    from meta.core.alert_type_profile import (
        ALERT_TYPE_CODES, alert_type_label, alert_type_meta)
    meta = alert_type_meta()
    doc = _load('alert_event.yaml')
    expected = {item['value']: item['label']
                for item in _field(doc, 'alert_type')['enum_values']}
    assert set(ALERT_TYPE_CODES) <= set(meta)
    for code in ALERT_TYPE_CODES:
        assert alert_type_label(code) == expected[code], code
        assert alert_type_label(code) != code, code
    assert alert_type_label('no_such_alert_type') == 'no_such_alert_type'


def test_no_task_kind_prefix_query_guard():
    """禁止 task_kind LIKE 'channel%' 前缀查询（S4 读侧切换门禁）。

    仅扫描非 docstring 的字符串常量（避免注释/文档误报）。
    """
    import ast
    pattern = re.compile(r"LIKE\s+['\"]channel%", re.IGNORECASE)
    offenders = []
    for sub in ('meta/services', 'meta/api'):
        for path in (_REPO_ROOT / sub).rglob('*.py'):
            try:
                tree = ast.parse(path.read_text(encoding='utf-8'))
            except SyntaxError:  # 模板/占位脚本非可解析 Python
                continue
            docstrings = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.ClassDef,
                                     ast.FunctionDef, ast.AsyncFunctionDef)):
                    body = getattr(node, 'body', None) or []
                    if body and isinstance(body[0], ast.Expr) and \
                            isinstance(body[0].value, ast.Constant) and \
                            isinstance(body[0].value.value, str):
                        docstrings.add(id(body[0].value))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and \
                        isinstance(node.value, str) and \
                        id(node) not in docstrings and \
                        pattern.search(node.value):
                    offenders.append('%s:%s' % (
                        path.relative_to(_REPO_ROOT), node.lineno))
    assert not offenders, '存在 channel 前缀查询: %r' % offenders
