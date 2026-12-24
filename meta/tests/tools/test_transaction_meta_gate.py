# -*- coding: utf-8 -*-
"""交易元数据契约门禁 TBG-01..07 正反例与反作弊测试（v1.1）。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from meta.tools import transaction_meta_gate as gate
from meta.transaction import config as tcfg

CONFIG = '''
version: 1
scope:
  categories: [business_document, business_document_line, transactional, relationship, fact]
  state_machine_categories: [business_document]
  status_field_patterns: ["status", "state", "*_status"]
declarations:
  status_only_exemptions: []
  audit_exemptions: []
  immutable_ledgers: []
  internal_only: []
core_flows: []
domain_lint: {enabled: []}
'''

BASELINE = '''
version: 1
baselines:
  TBG-01: []
  TBG-02: []
  TBG-03: []
  TBG-05: []
'''


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _schema(
        name: str,
        *,
        category: str = 'business_document',
        fields: tuple = ('id', 'status'),
        transitions: bool = False,
        audit: bool = True,
        deletion: str = 'restrict',
        ui: bool = True,
        extra: str = '') -> str:
    lines = [
        'id: %s' % name,
        'table_name: %s' % name,
        'semantics:',
        '  category: %s' % category,
        'fields:',
    ]
    for field in fields:
        lines.append('  - {id: %s}' % field)
    if transitions:
        lines += ['transitions:', '  - {action: submit, from: draft, to: submitted}']
    if audit:
        lines += ['audit:', '  enabled: true']
    if deletion:
        lines.append('deletion_policy: %s' % deletion)
    if ui:
        lines += ['ui_view_config:', '  form:', '    sections: []']
    if extra:
        lines.append(extra)
    return '\n'.join(lines) + '\n'


def _setup(root: Path, schemas: dict, config: str = CONFIG,
           baseline: str = BASELINE) -> None:
    _write(root / tcfg.CONFIG_REL, config)
    _write(root / tcfg.BASELINE_REL, baseline)
    schema_dir = root / 'meta' / 'schemas'
    if schema_dir.exists():
        for old in schema_dir.glob('*.yaml'):
            old.unlink()
    for name, text in schemas.items():
        _write(schema_dir / ('%s.yaml' % name), text)


def _baseline_entry(rule: str, file_stem: str, obj: str, field: str,
                    *, approved_by: str = 'test-approver',
                    decision_ref: str = 'DEC-TEST',
                    expires_on: str = '2099-01-01') -> str:
    key = '%s|meta/schemas/%s.yaml|%s|%s' % (rule, file_stem, obj, field)
    return (
        '    - {key: "%s", owner: platform-governance, reason: test, '
        'expires_on: "%s", approved_by: "%s", decision_ref: "%s"}\n'
        % (key, expires_on, approved_by, decision_ref))


def _baseline_with(rule: str, entries: str) -> str:
    lines = ['version: 1', 'baselines:']
    for seg in ('TBG-01', 'TBG-02', 'TBG-03', 'TBG-05'):
        if seg == rule:
            lines.append('  %s:' % seg)
            lines.extend(entries.rstrip('\n').splitlines())
        else:
            lines.append('  %s: []' % seg)
    return '\n'.join(lines) + '\n'


def _decl_config(**decls) -> str:
    lines = ['version: 1', 'scope:', '  categories: [business_document, business_document_line, transactional, relationship, fact]',
             '  state_machine_categories: [business_document]',
             '  status_field_patterns: ["status", "state", "*_status"]',
             'declarations:']
    for key in ('status_only_exemptions', 'audit_exemptions',
                'immutable_ledgers', 'internal_only'):
        entries = decls.get(key) or []
        if not entries:
            lines.append('  %s: []' % key)
        else:
            lines.append('  %s:' % key)
            lines.extend(entries)
    lines += ['core_flows: []', 'domain_lint: {enabled: []}']
    return '\n'.join(lines) + '\n'


def _decl_entry(obj: str, *, extra_fields: str = '') -> str:
    return (
        '    - {object: %s, owner: platform-governance, reason: test, '
        'expires_on: "2099-01-01", approved_by: app-owner, decision_ref: DEC-1%s}'
        % (obj, extra_fields))


def test_tbg01_transitions_exemption_and_baseline(tmp_path):
    _setup(tmp_path, {'doc_a': _schema('doc_a')})
    report = gate.run_gate(tmp_path, checks=['TBG-01'])
    assert report['ok'] is False
    issue = report['issues'][0]
    assert issue['rule_id'] == 'TBG-01' and issue['file'] == 'meta/schemas/doc_a.yaml'
    assert issue['fix_hint']

    # 合法声明豁免（人工审批字段齐全）
    config = _decl_config(status_only_exemptions=[
        _decl_entry('doc_a')])
    _setup(tmp_path, {'doc_a': _schema('doc_a')}, config=config)
    assert gate.run_gate(tmp_path, checks=['TBG-01'])['ok'] is True

    # 基线命中：只减不增存量豁免
    baseline = _baseline_with('TBG-01', _baseline_entry(
        'TBG-01', 'doc_a', 'doc_a', 'status'))
    _setup(tmp_path, {'doc_a': _schema('doc_a')}, baseline=baseline)
    hit = gate.run_gate(tmp_path, checks=['TBG-01'])
    assert hit['ok'] is True and hit['summary']['baseline'] == 1
    assert hit['issues'][0]['baseline_hit'] is True

    # 有 transitions 通过；行对象即使有 status 也不强制
    _setup(tmp_path, {
        'doc_b': _schema('doc_b', transitions=True),
        'line_b': _schema('line_b', category='business_document_line'),
    })
    rep = gate.run_gate(tmp_path, checks=['TBG-01'])
    assert rep['ok'] is True, [(i['rule_id'], i['message']) for i in rep['issues']]


def test_tbg02_audit_and_exemption_class(tmp_path):
    _setup(tmp_path, {'doc_a': _schema('doc_a', audit=False)})
    report = gate.run_gate(tmp_path, checks=['TBG-02'])
    assert report['ok'] is False
    assert report['issues'][0]['field'] == 'audit.enabled'

    config = _decl_config(audit_exemptions=[
        _decl_entry('doc_a', extra_fields=', class: immutable_ledger')])
    _setup(tmp_path, {'doc_a': _schema('doc_a', audit=False)}, config=config)
    assert gate.run_gate(tmp_path, checks=['TBG-02'])['ok'] is True

    bad_config = _decl_config(audit_exemptions=[
        _decl_entry('doc_a', extra_fields=', class: unknown_class')])
    _setup(tmp_path, {'doc_a': _schema('doc_a', audit=False)}, config=bad_config)
    report = gate.run_gate(tmp_path, checks=['TBG-02', 'TBG-07'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'TBG-07' and 'class' in i['message']
               for i in report['issues'])


def test_tbg03_deletion_and_immutable_ledger(tmp_path):
    _setup(tmp_path, {'doc_a': _schema('doc_a', deletion='')})
    report = gate.run_gate(tmp_path, checks=['TBG-03'])
    assert report['ok'] is False
    assert report['issues'][0]['rule_id'] == 'TBG-03'

    config = _decl_config(immutable_ledgers=[_decl_entry('doc_a')])
    _setup(tmp_path, {'doc_a': _schema('doc_a', deletion='cascade')}, config=config)
    report = gate.run_gate(tmp_path, checks=['TBG-03', 'TBG-07'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'TBG-03' and 'cascade' in i['message']
               for i in report['issues'])


def test_tbg04_readonly_form_delegation(tmp_path):
    schema_bad = '''id: doc_a
table_name: doc_a
semantics:
  category: business_document
fields:
  - id: id
  - id: code
    semantics: {readonly_always: true}
ui_view_config:
  form:
    sections:
      - columns: [code]
audit: {enabled: true}
deletion_policy: restrict
'''
    schema_ok = schema_bad.replace('columns: [code]', 'columns: [{field: code, readonly: true}]')
    _setup(tmp_path, {'doc_a': schema_bad})
    report = gate.run_gate(tmp_path, checks=['TBG-04'])
    assert report['ok'] is False
    assert report['issues'][0]['rule_id'] == 'TBG-04'
    _setup(tmp_path, {'doc_a': schema_ok})
    assert gate.run_gate(tmp_path, checks=['TBG-04'])['ok'] is True

    # TBG-04 聚合 MG-05 交易快照绑定：交易绑定失效必须由 gate 聚合失败
    _write(tmp_path / 'meta/config/masterdata_service_bindings.yaml', '''
bindings:
  - id: tx.doc_a
    schema: doc_a
    module: meta.services.expense_service
    snapshot:
      schema: doc_a
      fields: [code]
      write_point: "no_such_write_point"
      readonly_always: true
''')
    report = gate.run_gate(tmp_path, checks=['TBG-04'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'TBG-04' and 'MG-05' in i['message']
               for i in report['issues'])


def test_tbg01_delegates_state_transition_structure(tmp_path):
    bad_state = '''id: doc_a
table_name: doc_a
semantics: {category: business_document}
fields:
  - {id: status}
states:
  - {code: open, category: normal}
transitions:
  - {from: ghost_state, to: open}
audit: {enabled: true}
deletion_policy: restrict
ui_view_config:
  form:
    sections: []
'''
    _setup(tmp_path, {'doc_a': bad_state})
    report = gate.run_gate(tmp_path, checks=['TBG-01'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'TBG-01' and ('委派' in i['message'] or '状态' in i['message'])
               for i in report['issues'])


def test_tbg05_ui_internal_only_and_conflict(tmp_path):
    _setup(tmp_path, {'payload_a': _schema('payload_a', ui=False)})
    report = gate.run_gate(tmp_path, checks=['TBG-05'])
    assert report['ok'] is False

    config = _decl_config(internal_only=[_decl_entry('payload_a')])
    _setup(tmp_path, {'payload_a': _schema('payload_a', ui=False)}, config=config)
    assert gate.run_gate(tmp_path, checks=['TBG-05'])['ok'] is True

    # 已有 ui_view_config 又声明 internal_only -> TBG-07 冲突
    _setup(tmp_path, {'payload_a': _schema('payload_a', ui=True)}, config=config)
    report = gate.run_gate(tmp_path, checks=['TBG-05', 'TBG-07'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'TBG-07' and 'internal_only' in i['message']
               for i in report['issues'])


def test_tbg07_baseline_meta_expiry_placeholder_stale_and_conflict(tmp_path):
    # 占位审批人
    bad_approval = _baseline_with('TBG-01', _baseline_entry(
        'TBG-01', 'doc_a', 'doc_a', 'status', approved_by='TBD'))
    _setup(tmp_path, {'doc_a': _schema('doc_a')}, baseline=bad_approval)
    report = gate.run_gate(tmp_path, checks=['TBG-01'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'BASELINE-META' for i in report['issues'])

    # 过期 + stale（strict 下 stale=ERROR）
    expired_stale = _baseline_with('TBG-01', _baseline_entry(
        'TBG-01', 'doc_pass', 'doc_pass', 'status', expires_on='2020-01-01'))
    _setup(tmp_path, {
        'doc_a': _schema('doc_a', transitions=True),
    }, baseline=expired_stale)
    loose = gate.run_gate(tmp_path, checks=['TBG-01'], strict=False)
    strict = gate.run_gate(tmp_path, checks=['TBG-01'], strict=True)
    assert any(i['rule_id'] == 'BASELINE-EXPIRED' for i in strict['issues'])
    assert any(i['rule_id'] == 'BASELINE-STALE' and i['severity'] == 'WARN'
               for i in loose['issues'])
    assert any(i['rule_id'] == 'BASELINE-STALE' and i['severity'] == 'ERROR'
               for i in strict['issues'])
    assert strict['ok'] is False

    # 同一 rule+object 同时声明与基线 -> TBG-07 冲突
    config = _decl_config(status_only_exemptions=[_decl_entry('doc_a')])
    baseline = _baseline_with('TBG-01', _baseline_entry(
        'TBG-01', 'doc_a', 'doc_a', 'status'))
    _setup(tmp_path, {'doc_a': _schema('doc_a')}, config=config, baseline=baseline)
    report = gate.run_gate(tmp_path, checks=['TBG-01', 'TBG-07'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'TBG-07' and '同时出现在声明与基线' in i['message']
               for i in report['issues'])

    # 基线条目引用未知对象 -> TBG-07 ERROR
    unknown = _baseline_with('TBG-01', _baseline_entry(
        'TBG-01', 'ghost_x', 'ghost_x', 'status'))
    _setup(tmp_path, {'doc_a': _schema('doc_a', transitions=True)}, baseline=unknown)
    report = gate.run_gate(tmp_path, checks=['TBG-01'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'TBG-07' and '未知' in i['message']
               for i in report['issues'])


def test_tbg_baseline_growth_rejected_via_git(tmp_path):
    _setup(tmp_path, {'doc_a': _schema('doc_a', transitions=True)})
    subprocess.run(['git', 'init'], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=str(tmp_path), check=True)
    subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=str(tmp_path), check=True)
    subprocess.run(['git', 'add', '.'], cwd=str(tmp_path), check=True)
    subprocess.run(['git', 'commit', '-m', 'init'], cwd=str(tmp_path), check=True,
                   capture_output=True)
    grown = _baseline_with('TBG-01', _baseline_entry(
        'TBG-01', 'doc_a', 'doc_a', 'status'))
    _write(tmp_path / tcfg.BASELINE_REL, grown)
    report = gate.run_gate(tmp_path, checks=['TBG-01'])
    assert report['ok'] is False
    assert any(i['rule_id'] == 'BASELINE-GROWTH' for i in report['issues'])
    # 删除/保持不新增即通过
    _write(tmp_path / tcfg.BASELINE_REL, BASELINE)
    assert gate.run_gate(tmp_path, checks=['TBG-01'])['ok'] is True


def test_changed_only_scopes_objects_and_forces_full_on_config(tmp_path):
    _setup(tmp_path, {
        'doc_a': _schema('doc_a'),
        'doc_b': _schema('doc_b'),
    })
    scoped = gate.run_gate(
        tmp_path, checks=['TBG-01'], changed_only=True,
        changed_files=['meta/schemas/doc_a.yaml'])
    assert scoped['evaluation_scope']['evaluated_objects'] == 1
    assert scoped['evaluation_scope']['skipped_unchanged_objects'] == 1
    assert [i['object'] for i in scoped['issues']] == ['doc_a']
    full = gate.run_gate(
        tmp_path, checks=['TBG-01'], changed_only=True,
        changed_files=[tcfg.CONFIG_REL])
    assert full['evaluation_scope']['force_full'] is True
    assert full['evaluation_scope']['evaluated_objects'] == 2


def test_emit_baseline_stdout_only_and_exit_codes(tmp_path, capsys):
    _setup(tmp_path, {'doc_a': _schema('doc_a')})
    before = (tmp_path / tcfg.BASELINE_REL).read_text(encoding='utf-8')
    rc = gate.main(['--root', str(tmp_path), '--check', 'TBG-01', '--emit-baseline'])
    out = capsys.readouterr().out
    assert rc == 0
    assert 'TBG-01|meta/schemas/doc_a.yaml|doc_a|status' in out
    assert 'approved_by: ""' in out
    assert (tmp_path / tcfg.BASELINE_REL).read_text(encoding='utf-8') == before

    missing = gate.main(['--root', str(tmp_path / 'nope'), '--json', '-'])
    assert missing == 2
    unknown = gate.main(['--root', str(tmp_path), '--check', 'TBG-99'])
    assert unknown == 2
