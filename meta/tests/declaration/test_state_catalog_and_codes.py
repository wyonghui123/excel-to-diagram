# -*- coding: utf-8 -*-
"""[DTBO-03/04 2026-12-24] states 目录完备 / 枚举一致 / 状态常量单源测试。"""
from pathlib import Path

from meta.core import state_machine_contract as contract
from meta.core import yaml_compat as yaml
from meta.core import work_order_status
from meta.generated import state_codes
from meta.tools import domain_tx_bo_gate as gate
from meta.tools import sync_state_catalog as catalog

ROOT = Path(__file__).resolve().parents[3]

_APPROVAL = (
    'owner: platform-governance, reason: "test", expires_on: "2099-12-31", '
    'approved_by: platform-governance, decision_ref: TEST-REF')


def _write_config(root: Path, *, enum_only: str = '[]',
                  no_declaration: str = '[]',
                  allowlist: str = '[]') -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'spec: docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n'
        '  enum_only_exemptions: %s\n'
        '  no_declaration_exemptions: %s\n'
        '  states_missing_exemptions: []\n'
        '  code_const_allowlist: %s\n' % (enum_only, no_declaration, allowlist),
        encoding='utf-8')
    lines = ['version: 1']
    for index in range(1, 13):
        lines.append('DTBO-%02d: []' % index)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')


def _write_schema(root: Path, filename: str, text: str) -> Path:
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    path = schema_dir / filename
    path.write_text(text, encoding='utf-8')
    return path


def _demo_schema(with_states: bool = False, complete: bool = True) -> str:
    states = ''
    if with_states:
        codes = ['draft', 'submitted', 'closed'] if complete else ['draft', 'submitted']
        lines = ['states:']
        for index, code in enumerate(codes, start=1):
            category = 'terminal' if code == 'closed' else (
                'initial' if code == 'draft' else 'normal')
            lines.append('  - {code: %s, label: %s, category: %s, seq: %d}' % (
                code, code, category, index))
        states = '\n'.join(lines) + '\n'
    return (
        'id: demo\n'
        'document: {state_field: status}\n'
        'fields:\n'
        '  - id: status\n'
        '    name: 状态\n'
        '    enum_values:\n'
        '      - {value: draft, label: 草稿}\n'
        '      - {value: submitted, label: 已提交}\n'
        '      - {value: closed, label: 关闭}\n'
        + states +
        'transitions:\n'
        '  - {action: submit, from: [draft], to: submitted}\n'
        '  - {action: close, from: [submitted], to: closed}\n')


def test_state_catalog_complete_and_consistent_on_repository():
    result = catalog.check(ROOT)
    assert result['ok'], result['entries']
    blocking = [
        entry for entry in result['entries']
        if entry.get('missing_states') or entry.get('from_to_unknown')
        or (entry.get('status_enum_diff') or {}).get('only_states')
        or (entry.get('status_enum_diff') or {}).get('only_enum')
    ]
    assert blocking == []
    report = gate.run_gate(ROOT, checks=['DTBO-03'], strict=True)
    assert report['ok'], report['issues']
    assert report['checks']['DTBO-03']['errors'] == 0


def test_transitions_objects_have_states_and_enum_aligned():
    docs = catalog._load_docs(ROOT)
    missing_states = []
    enum_mismatch = []
    from_to_unknown = []
    for record in docs:
        raw = record['raw']
        transitions = raw.get('transitions') or []
        states = raw.get('states') or []
        if transitions and not states:
            missing_states.append(record['id'])
            continue
        if not states:
            continue
        codes = {str(item.get('code')) for item in states if isinstance(item, dict)}
        enum_codes = set(catalog.status_enum_codes(raw))
        if enum_codes and codes != enum_codes:
            enum_mismatch.append((record['id'], sorted(codes - enum_codes),
                                  sorted(enum_codes - codes)))
        edges, _ = contract.normalize_transitions(transitions)
        for edge in edges:
            for code in list(edge['from_states']) + [edge['to_state']]:
                if code not in ('', '*') and code not in codes:
                    from_to_unknown.append((record['id'], code))
    assert missing_states == []
    assert enum_mismatch == []
    assert from_to_unknown == []


def test_terminal_flags_and_work_order_catalog():
    for record in catalog._load_docs(ROOT):
        raw = record['raw']
        if not raw.get('states'):
            continue
        errors = [item for item in contract.validate(record['id'], raw, strict=True)
                  if item.severity == 'error']
        assert not errors, '%s: %s' % (record['id'], [e.reason for e in errors])
    work_order = next(item for item in catalog._load_docs(ROOT)
                      if item['id'] == 'work_order')
    items = {item['code']: item.get('category') for item in work_order['raw']['states']}
    assert list(items) == ['New', 'In Progress', 'Waiting', 'Resolved', 'Closed', 'Cancelled']
    assert items['Closed'] == 'terminal' and items['Cancelled'] == 'terminal'
    terminals = {code for code, category in items.items() if category == 'terminal'}
    assert terminals == {'Closed', 'Cancelled'}


def test_generated_state_codes_match_yaml_states():
    drift, expected = catalog.state_codes_drift(ROOT)
    assert not drift, 'meta/generated/state_codes.py 与 states 目录不一致'
    assert 'STATE_CODES' in expected
    assert state_codes.STATE_CODES['work_order'] == (
        'New', 'In Progress', 'Waiting', 'Resolved', 'Closed', 'Cancelled')
    assert state_codes.TERMINAL_STATES['work_order'] == ('Closed', 'Cancelled')
    assert state_codes.states_of('not_exists') == ()


def test_work_order_constants_are_derived_from_generated_codes():
    assert work_order_status.WORK_ORDER_STATUSES == state_codes.states_of('work_order')
    assert work_order_status.TERMINAL_STATUSES == state_codes.terminal_states_of('work_order')
    assert work_order_status.TERMINAL_STATUSES == ('Closed', 'Cancelled')


def test_sync_write_adds_missing_states_and_generates_codes(tmp_path):
    _write_config(tmp_path)
    schema_file = _write_schema(tmp_path, 'demo.yaml', _demo_schema(with_states=False))
    before = catalog.check(tmp_path)
    assert before['ok'] is False
    assert before['entries'][0]['missing_states'] == [
        'draft', 'submitted', 'closed']

    written = catalog.write_states(tmp_path)
    assert written['ok'], written
    assert written['written'] == ['demo']
    reloaded = yaml.safe_load(schema_file.read_text(encoding='utf-8'))
    assert [item['code'] for item in reloaded['states']] == [
        'draft', 'submitted', 'closed']
    categories = {item['code']: item['category'] for item in reloaded['states']}
    assert categories == {
        'draft': 'initial', 'submitted': 'normal', 'closed': 'terminal'}
    assert catalog.check(tmp_path)['ok'] is True

    codes_result = catalog.write_codes(tmp_path)
    assert codes_result['ok'], codes_result
    generated = tmp_path / catalog.STATE_CODES_REL
    assert generated.exists()
    assert 'draft' in generated.read_text(encoding='utf-8')
    assert catalog.state_codes_drift(tmp_path)[0] is False


def test_gate_dtbo03_mutants_missing_states_enum_and_no_declaration(tmp_path):
    _write_config(tmp_path)
    _write_schema(tmp_path, 'demo.yaml', _demo_schema(with_states=False))
    report = gate.run_gate(tmp_path, checks=['DTBO-03'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'transitions_without_states'
               for item in report['issues'])

    # mutant：states 缺失枚举中的 closed
    _write_schema(tmp_path, 'demo.yaml', _demo_schema(with_states=True, complete=False))
    report = gate.run_gate(tmp_path, checks=['DTBO-03'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'status_enum_mismatch' for item in report['issues'])

    # 正例：补齐 closed 且不重复
    fixed_schema = (
        'id: demo\n'
        'document: {state_field: status}\n'
        'states:\n'
        '  - {code: draft, label: draft, category: initial, seq: 1}\n'
        '  - {code: submitted, label: submitted, category: normal, seq: 2}\n'
        '  - {code: closed, label: closed, category: terminal, seq: 3}\n'
        'fields:\n'
        '  - id: status\n'
        '    name: 状态\n'
        '    enum_values:\n'
        '      - {value: draft, label: 草稿}\n'
        '      - {value: submitted, label: 已提交}\n'
        '      - {value: closed, label: 关闭}\n'
        'transitions:\n'
        '  - {action: submit, from: [draft], to: submitted}\n'
        '  - {action: close, from: [submitted], to: closed}\n')
    _write_schema(tmp_path, 'demo.yaml', fixed_schema)
    assert gate.run_gate(tmp_path, checks=['DTBO-03'], strict=True)['ok'] is True

    # 无声明 document 未登记豁免 → FAIL；登记后 PASS
    _write_schema(
        tmp_path, 'demo_doc.yaml',
        'id: demo_doc\n'
        'document: {state_field: status}\n'
        'fields:\n'
        '  - id: status\n'
        '    name: 状态\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-03'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'no_declaration_unregistered'
               for item in report['issues'])
    _write_config(tmp_path, no_declaration='[{object: demo_doc, %s}]' % _APPROVAL)
    assert gate.run_gate(tmp_path, checks=['DTBO-03'], strict=True)['ok'] is True


def test_gate_dtbo04_mutants_consts_drift_and_expired_allowlist(tmp_path):
    _write_config(tmp_path)
    _write_schema(tmp_path, 'demo.yaml', _demo_schema(with_states=True))
    catalog.write_codes(tmp_path)
    assert gate.run_gate(tmp_path, checks=['DTBO-04'], strict=True)['ok'] is True

    # mutant：新增未登记的自持状态全集常量模块
    services_dir = tmp_path / 'meta' / 'services'
    services_dir.mkdir(parents=True, exist_ok=True)
    const_file = services_dir / 'demo_consts.py'
    const_file.write_text(
        'DEMO_STATUSES = ("draft", "submitted", "closed")\n', encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-04'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'standalone_state_consts'
               for item in report['issues'])

    # 登记白名单（带审批字段）→ PASS
    _write_config(
        tmp_path,
        allowlist='[{key: "meta/services/demo_consts.py", %s}]' % _APPROVAL)
    assert gate.run_gate(tmp_path, checks=['DTBO-04'], strict=True)['ok'] is True

    # 白名单过期 → allowlist_expired
    _write_config(
        tmp_path,
        allowlist=(
            '[{key: "meta/services/demo_consts.py", owner: platform-governance, '
            'reason: "test", expires_on: "2020-01-01", approved_by: platform-governance, '
            'decision_ref: TEST-REF}]'))
    report = gate.run_gate(tmp_path, checks=['DTBO-04'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'allowlist_expired' for item in report['issues'])

    # 生成物漂移 → state_codes_drift
    _write_config(tmp_path)
    generated = tmp_path / catalog.STATE_CODES_REL
    generated.write_text('# stale\n', encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-04'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'state_codes_drift' for item in report['issues'])
