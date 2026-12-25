# -*- coding: utf-8 -*-
"""B13 领域规则配置守卫（spec-domain-rule-config-completion-p2-2026-12-15 §7.1）。

覆盖 6 类护栏：
  1. numbering：有 document.number_field 必须有 document.numbering 或登记在
     NUMBERING_CUSTOM_OBJECTS；
  2. taxonomy：禁 transitions 的类型同样禁 state_transition 规则 / action_runtime；
  3. field-policies：事实单据状态字段策略覆盖闭环（uncovered 为空）；
  4. doc-flow：business_document 必须有 document 画像（4 个日志/投影对象豁免），
     posted 可达对象必须有逆向能力或豁免；
  5. validation triggers：全部 validation 规则显式声明 triggers 且取值合法；
  6. deletion_policy：business_document / business_object / transactional 全覆盖；
     approval 候选必须登记在 APPROVAL_DECISION_REGISTRY。
"""
from pathlib import Path

import yaml

from meta.core import approval_meta_loader
from meta.services.document_number_service import CUSTOM_NUMBERING_REGISTRY
from meta.tools import gen_state_field_matrix, lint_metamodel, platform_check
from meta.tools.lint_metamodel import (
    DOCUMENT_PROFILE_EXEMPT_OBJECTS,
    NUMBERING_CUSTOM_OBJECTS,
    _iter_raw_docs,
    lint_doc_flow,
    lint_field_policies,
    lint_numbering,
    lint_rule_triggers,
)

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'

#: 4 个日志/投影对象：不补 document 画像（B3/B11/B13 口径一致）。
LOG_PROJECTION_OBJECTS = frozenset({
    'hu_transaction', 'kb_article', 'measurement_record', 'workflow_run',
})

#: 审批候选守卫的显式业务例外：动作名命中但语义不是审批决策。
NON_APPROVAL_DOMAIN_ACTIONS = {
    'inspection': 'reject 为质检拒收判定（inspection 域），非审批决策',
}

#: 平行会话 task.yaml WIP 尚未补 deletion_policy，B13 不碰他人工作树文件。
DELETION_POLICY_PENDING_ALLOWLIST = {
    'task': '平行会话 task.yaml WIP，待其合并后补齐 deletion_policy',
}


def _raw_docs():
    return [(label, raw) for label, raw in _iter_raw_docs()
            if isinstance(raw, dict) and raw.get('id')]


def _raw(object_id):
    with (SCHEMA_DIR / ('%s.yaml' % object_id)).open(encoding='utf-8') as handle:
        return yaml.safe_load(handle)


# ---- 1) numbering ----

def test_numbering_real_schemas_have_zero_violation():
    violations, scanned = lint_numbering()
    assert scanned > 0
    assert violations == [], violations


def test_numbering_custom_registry_aligned():
    assert NUMBERING_CUSTOM_OBJECTS == set(CUSTOM_NUMBERING_REGISTRY) | {'process_instance'}


def test_numbering_guard_rejects_declared_number_field_without_numbering():
    docs = [
        ('synthetic_missing.yaml',
         {'id': 'synthetic_missing', 'document': {'number_field': 'doc_no'}}),
    ]
    violations, _scanned = lint_numbering(docs)
    assert any(v[1] == 'document.numbering' for v in violations), violations

    exempt_docs = [
        ('task_group.yaml',
         {'id': 'task_group', 'document': {'number_field': 'group_no'}}),
    ]
    exempt_violations, _ = lint_numbering(exempt_docs)
    assert not any(v[1] == 'document.numbering' for v in exempt_violations)


# ---- 2) taxonomy：禁 transitions 类型 ----

def test_taxonomy_forbidden_objects_declare_no_state_machine_bypass():
    issues = platform_check.collect_taxonomy()
    guarded_items = {'transitions', 'rules.state_transition', 'action_runtime'}
    offenders = [
        issue for issue in issues
        if issue.get('level') == platform_check.ERROR
        and issue.get('item') in guarded_items
    ]
    assert offenders == [], offenders

    from meta.core.bo_capabilities import type_for_category

    for _label, raw in _raw_docs():
        category = str(((raw.get('semantics') or {}).get('category') or '')).strip()
        type_def = type_for_category(category)
        assert type_def is not None, (raw.get('id'), category)
        if not type_def.flag('forbid_transitions'):
            continue
        assert not raw.get('transitions'), raw['id']
        bad_rules = [
            rule for rule in (raw.get('rules') or [])
            if isinstance(rule, dict)
            and str(rule.get('type') or rule.get('rule_type') or '').lower()
            == 'state_transition'
            and str(rule.get('state_field') or 'status') == 'status'
        ]
        assert not bad_rules, raw['id']
        if type_def.flag('forbid_action_runtime'):
            assert not raw.get('action_runtime'), raw['id']


def test_taxonomy_guard_rejects_state_transition_rule_on_line_object(monkeypatch):
    synthetic = [{
        'id': 'synthetic_line',
        'semantics': {'category': 'business_document_line'},
        'transitions': [{'action': 'go', 'from': 'a', 'to': 'b'}],
        'rules': [{'id': 'r_go', 'type': 'state_transition', 'from': 'a', 'to': 'b'}],
        'action_runtime': [{'id': 'go', 'handler': 'x:y'}],
    }]
    monkeypatch.setattr(platform_check, '_schema_documents', lambda: synthetic)
    issues = platform_check.collect_taxonomy()
    items = {(issue['item'], issue['level']) for issue in issues
             if issue['bo'] == 'synthetic_line'}
    assert ('transitions', platform_check.ERROR) in items
    assert ('rules.state_transition', platform_check.ERROR) in items
    assert ('action_runtime', platform_check.ERROR) in items


# ---- 3) field-policies ----

def test_field_policies_real_schemas_have_zero_violation_and_full_coverage():
    violations, scanned, report = lint_field_policies()
    assert scanned > 0
    assert violations == [], violations
    assert report['uncovered'] == [], report['uncovered']
    assert report['covered'] == report['total'], report


def test_field_policies_guard_flags_uncovered_fact_object(tmp_path, monkeypatch):
    (tmp_path / 'synthetic_fact.yaml').write_text(
        'id: synthetic_fact\n'
        'semantics:\n'
        '  category: business_document\n'
        'fields:\n'
        '  - id: status\n'
        '    type: string\n'
        'states:\n'
        '  - code: draft\n'
        'document:\n'
        '  state_field: status\n',
        encoding='utf-8')
    monkeypatch.setattr(lint_metamodel, 'SCHEMAS_DIR', tmp_path)
    monkeypatch.setattr(gen_state_field_matrix, 'SCHEMAS_DIR', tmp_path)
    monkeypatch.setattr(lint_metamodel, '_FIELD_POLICY_CACHE', {})
    violations, _scanned, _report = lint_field_policies()
    assert any(
        v[0] == 'synthetic_fact' and v[1] == 'field_policies'
        for v in violations), violations


# ---- 4) doc-flow：document 画像 + posted 逆向能力 ----

def test_doc_flow_real_schemas_have_zero_violation():
    violations, scanned, _facts, _declared = lint_doc_flow()
    assert scanned > 0
    assert violations == [], violations
    assert DOCUMENT_PROFILE_EXEMPT_OBJECTS == LOG_PROJECTION_OBJECTS


def test_doc_flow_guard_requires_document_and_reversal_on_synthetic(tmp_path, monkeypatch):
    (tmp_path / 'synthetic_no_doc.yaml').write_text(
        'id: synthetic_no_doc\n'
        'semantics:\n'
        '  category: business_document\n'
        'fields:\n'
        '  - id: status\n'
        '    type: string\n',
        encoding='utf-8')
    (tmp_path / 'synthetic_posted.yaml').write_text(
        'id: synthetic_posted\n'
        'semantics:\n'
        '  category: business_document\n'
        'fields:\n'
        '  - id: doc_no\n'
        '    type: string\n'
        '  - id: status\n'
        '    type: string\n'
        'states:\n'
        '  - code: draft\n'
        '  - code: posted\n'
        'document:\n'
        '  state_field: status\n'
        '  number_field: doc_no\n',
        encoding='utf-8')
    monkeypatch.setattr(lint_metamodel, 'SCHEMAS_DIR', tmp_path)
    violations, _scanned, _facts, _declared = lint_doc_flow()
    assert any(v[0] == 'synthetic_no_doc.yaml' and v[1] == 'document'
               for v in violations), violations
    assert any(v[0] == 'synthetic_posted.yaml' and v[1] == 'doc_effect.reversal'
               for v in violations), violations


# ---- 5) validation triggers ----

def test_validation_rules_real_schemas_have_explicit_valid_triggers():
    from meta.core.yaml_loader import RULE_TRIGGER_MAP

    valid = {str(key).lower() for key in RULE_TRIGGER_MAP}
    violations, scanned = lint_rule_triggers()
    assert scanned == 10, scanned
    assert violations == [], violations

    objects = set()
    for _label, raw in _raw_docs():
        for rule in raw.get('rules') or []:
            if not isinstance(rule, dict):
                continue
            if str(rule.get('type') or rule.get('rule_type') or 'validation').lower() \
                    != 'validation':
                continue
            objects.add(raw['id'])
            assert 'trigger' not in rule, (raw['id'], rule.get('id'))
            triggers = rule.get('triggers')
            assert isinstance(triggers, list) and triggers, (raw['id'], rule.get('id'))
            assert {str(token).lower() for token in triggers} <= valid, (raw['id'], triggers)

    assert objects == {
        'contract', 'contract_revision', 'contract_template_version',
        'contract_version', 'relationship', 'vendor_invoice_line',
    }, objects


def test_rule_trigger_guard_rejects_legacy_and_missing_and_invalid():
    legacy = [('legacy.yaml', {'id': 'legacy_obj', 'rules': [
        {'id': 'r1', 'type': 'validation', 'trigger': ['before_save']}]})]
    violations, scanned = lint_rule_triggers(legacy)
    assert scanned == 1
    assert any(v[1] == 'trigger' for v in violations), violations
    assert any(v[1] == 'triggers' for v in violations), violations

    missing = [('missing.yaml', {'id': 'missing_obj', 'rules': [
        {'id': 'r2', 'type': 'validation'}]})]
    violations, _ = lint_rule_triggers(missing)
    assert len(violations) == 1 and violations[0][1] == 'triggers', violations

    invalid = [('invalid.yaml', {'id': 'invalid_obj', 'rules': [
        {'id': 'r3', 'type': 'validation', 'triggers': ['not_a_trigger']}]})]
    violations, _ = lint_rule_triggers(invalid)
    assert len(violations) == 1 and violations[0][1] == 'triggers', violations

    valid = [('valid.yaml', {'id': 'valid_obj', 'rules': [
        {'id': 'r4', 'type': 'validation', 'triggers': ['before_save']}]})]
    violations, scanned = lint_rule_triggers(valid)
    assert scanned == 1
    assert violations == [], violations


# ---- 6) deletion_policy + approval 决策登记 ----

def test_deletion_policy_covers_document_object_and_transactional_categories():
    missing = []
    for _label, raw in _raw_docs():
        category = str(((raw.get('semantics') or {}).get('category') or '')).strip()
        if category not in ('business_document', 'business_object', 'transactional'):
            continue
        if not raw.get('deletion_policy'):
            missing.append(raw['id'])
    leftover = sorted(set(missing) - set(DELETION_POLICY_PENDING_ALLOWLIST))
    assert leftover == [], leftover


def _approval_candidates():
    """扫描存在 approve/reject 动作或 approval_status/instance 字段且无 approval 段的对象。"""
    candidates = set()
    for _label, raw in _raw_docs():
        if raw.get('approval'):
            continue
        object_id = str(raw['id'])
        if object_id in NON_APPROVAL_DOMAIN_ACTIONS:
            continue
        action_names = set()
        for transition in raw.get('transitions') or []:
            if isinstance(transition, dict) and transition.get('action'):
                action_names.add(str(transition['action']).strip().lower())
        for state in raw.get('states') or []:
            if not isinstance(state, dict):
                continue
            for action in state.get('actions') or []:
                if isinstance(action, dict) and action.get('id'):
                    action_names.add(str(action['id']).strip().lower())
                elif isinstance(action, str):
                    action_names.add(action.strip().lower())
        fields = {str(item.get('id')) for item in (raw.get('fields') or [])
                  if isinstance(item, dict) and item.get('id')}
        if action_names & {'approve', 'reject'} \
                or fields & {'approval_status', 'approval_instance_id'}:
            candidates.add(object_id)
    return candidates


def test_approval_decision_registry_covers_all_candidates():
    """[DTBO-07 M3] 决策豁免元数据化：读治理配置 approval.decision_exemptions。"""
    registry = approval_meta_loader.decision_exemptions()
    assert len(registry) == 15, sorted(registry)
    valid_decisions = {'custom_domain_approval', 'action_name_only',
                       'child_of_approval_header', 'external_sync_exempt'}
    hygiene = ('owner', 'reason', 'expires_on', 'approved_by', 'decision_ref')
    for object_id, entry in registry.items():
        assert isinstance(entry, dict), object_id
        assert entry.get('decision') in valid_decisions, (object_id, entry)
        assert str(entry.get('reason') or '').strip(), object_id
        for key in hygiene:
            assert str(entry.get(key) or '').strip(), (object_id, key)
        path = SCHEMA_DIR / ('%s.yaml' % object_id)
        assert path.exists(), object_id

    candidates = _approval_candidates()
    unregistered = sorted(candidates - set(registry))
    assert unregistered == [], unregistered
    # 兼容只读访问器与元数据同源
    assert dict(approval_meta_loader.APPROVAL_DECISION_REGISTRY) == registry
