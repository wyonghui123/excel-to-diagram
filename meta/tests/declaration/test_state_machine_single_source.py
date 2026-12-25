# -*- coding: utf-8 -*-
"""[DTBO-01/02/12 2026-12-24] 状态机单一事实与门禁 mutant 自测。"""
from pathlib import Path
from types import SimpleNamespace

from meta.core import state_machine_contract as contract
from meta.core.state_machine_guard import _effective_rules, check_declared_state_transition
from meta.core.transition_engine import build_state_graph
from meta.tools import domain_tx_bo_gate as gate
from meta.tools import sync_transition_rules as sync_tool

ROOT = Path(__file__).resolve().parents[3]


def _config_dir(root: Path) -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'spec: docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n', encoding='utf-8')
    lines = ['version: 1']
    for index in range(1, 13):
        lines.append('DTBO-%02d: []' % index)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')


def _schema_yaml(with_close_rule: bool = False) -> str:
    rules = ''
    if with_close_rule:
        rules = (
            'rules:\n'
            '  - id: close_demo\n'
            '    name: 关闭\n'
            '    type: state_transition\n'
            '    action_ref: demo:close\n'
            '    state_field: status\n'
            '    from_states: [submitted]\n'
            '    to_state: closed\n'
            '    ui_hints: {label: 关闭}\n')
    else:
        rules = (
            'rules:\n'
            '  - id: submit_demo\n'
            '    name: 提交\n'
            '    type: state_transition\n'
            '    action_ref: demo:submit\n'
            '    state_field: status\n'
            '    from_states: [draft]\n'
            '    to_state: submitted\n'
            '    ui_hints: {label: 提交}\n')
    return (
        'id: demo\n'
        'document: {state_field: status}\n'
        'states:\n'
        '  - {code: draft, label: 草稿, category: initial, seq: 1}\n'
        '  - {code: submitted, label: 已提交, category: normal, seq: 2}\n'
        '  - {code: closed, label: 关闭, category: terminal, seq: 3}\n'
        'transitions:\n'
        '  - {action: submit, from: [draft], to: submitted}\n'
        '  - {action: close, from: [submitted], to: closed}\n'
        + rules)


def test_all_schema_dual_track_zero_divergence():
    docs = sync_tool._load_docs(ROOT)
    problems = []
    for record in docs:
        if not record['raw'].get('transitions'):
            continue
        comparison = contract.compare_rule_edges(record['id'], record['raw'])
        if comparison['missing'] or comparison['extra'] or comparison['edge_changed']:
            problems.append('%s: %s' % (record['id'], comparison))
    assert not problems, '存在双轨分叉：\n' + '\n'.join(problems)


def test_guard_edges_equal_graph_edges_for_all_transition_objects():
    docs = sync_tool._load_docs(ROOT)
    mismatches = []
    checked = 0
    for record in docs:
        raw = record['raw']
        if not raw.get('transitions'):
            continue
        object_id = record['id']
        graph = build_state_graph(object_id, use_cache=False)
        if graph is None:
            continue
        stub = SimpleNamespace(id=object_id, name=object_id, rules=[])
        guard_edges = set()
        for rule in _effective_rules(stub):
            for state in rule.from_states:
                guard_edges.add((rule.state_field, state, rule.to_state))
        graph_edges = {(graph.state_field, edge.from_state, edge.to_state)
                       for edge in graph.edges}
        checked += 1
        if guard_edges != graph_edges:
            mismatches.append(object_id)
    assert checked > 100, '参与对比的 transitions 对象过少: %d' % checked
    assert not mismatches, 'guard 边集与状态图不一致: %s' % mismatches


def test_guard_follows_graph_on_conflict_fixture(monkeypatch):
    machine = SimpleNamespace(
        state_field='status',
        rules=[SimpleNamespace(action='jump', from_states=('draft',), to_state='ghost')],
    )
    monkeypatch.setattr(
        'meta.core.state_machine_loader.get_state_machine',
        lambda object_id, state_field='status': machine if state_field == 'status' else None)
    stub = SimpleNamespace(id='demo', name='demo', rules=[])
    # 图允许 draft→ghost（即便对象 rules 未声明）
    assert check_declared_state_transition(
        stub, {'status': 'draft'}, {'status': 'ghost'}) is None
    # 图未声明的 draft→closed 被拒绝
    try:
        check_declared_state_transition(stub, {'status': 'draft'}, {'status': 'closed'})
        assert False, '应拒绝未在状态图声明的迁移'
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, 'code', '') == 'STATE_MACHINE_VIOLATION'


def test_sync_check_zero_diff_on_repository():
    result = sync_tool.sync(ROOT, write=False)
    assert result['ok'], result['entries']


def test_sync_tracked_only_flag_on_repository():
    """[DTBO-01 补遗] sync_transition_rules 支持 --tracked-only（git 索引内 schema）。"""
    assert sync_tool.main(['--root', str(ROOT), '--check', '--tracked-only']) == 0
    result = sync_tool.sync(ROOT, write=False, tracked_only=True)
    assert result['ok'], result['entries']


def test_sync_write_generates_missing_rule(tmp_path):
    _config_dir(tmp_path)
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    schema_file = schema_dir / 'demo.yaml'
    schema_file.write_text(_schema_yaml(with_close_rule=False), encoding='utf-8')

    check_before = sync_tool.sync(tmp_path, write=False)
    assert check_before['ok'] is False
    assert check_before['entries'][0]['generated'] == ['close_demo']

    written = sync_tool.sync(tmp_path, write=True)
    assert written['ok'] is True
    text = schema_file.read_text(encoding='utf-8')
    assert 'id: close_demo' in text
    assert 'from_states:\n    - submitted' in text or 'from_states: [submitted]' in text
    assert sync_tool.sync(tmp_path, write=False)['ok'] is True


def test_gate_passes_active_rules_on_repository():
    report = gate.run_gate(ROOT, checks=['DTBO-01', 'DTBO-02', 'DTBO-12'], strict=True)
    assert report['ok'], report['issues']
    assert set(report['checks']) == {'DTBO-01', 'DTBO-02', 'DTBO-12'}


def test_all_dtbo_rules_implemented():
    """M6 收口后 DTBO-01..12 全部实现，无 deferred 假绿。"""
    assert set(gate.IMPLEMENTED) == set(gate.RULES)
    assert not gate.DEFERRED_BATCH


def test_gate_full_strict_fails_closed_for_deferred_rules(monkeypatch):
    """未实现规则不得假绿：模拟规则未实现时全量 --strict 必须因 skipped 阻断。"""
    monkeypatch.setattr(gate, 'IMPLEMENTED', gate.IMPLEMENTED - {'DTBO-10'})
    report = gate.run_gate(ROOT, strict=True)
    assert report['ok'] is False
    assert report['strict_blocked'] is True
    assert report['summary']['skipped'] >= 1
    assert report['checks']['DTBO-10']['status'] == 'skipped'


def test_gate_dtbo01_mutant_missing_derived_rule_fails(tmp_path):
    _config_dir(tmp_path)
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    schema_file = schema_dir / 'demo.yaml'
    schema_file.write_text(_schema_yaml(with_close_rule=False), encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-01'], strict=True)
    assert report['ok'] is False
    assert any(item['rule_id'] == 'DTBO-01' for item in report['issues'])
    assert sync_tool.sync(tmp_path, write=True)['ok'] is True
    assert gate.run_gate(tmp_path, checks=['DTBO-01'], strict=True)['ok'] is True


def test_gate_dtbo02_mutant_rules_first_guard_fails(tmp_path):
    _config_dir(tmp_path)
    core_dir = tmp_path / 'meta' / 'core'
    core_dir.mkdir(parents=True)
    guard_file = core_dir / 'state_machine_guard.py'
    guard_file.write_text(
        'def _state_rules(meta_object):\n'
        '    return meta_object.rules\n'
        'def _effective_rules(meta_object):\n'
        '    return _state_rules(meta_object)\n', encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-02'], strict=True)
    assert report['ok'] is False
    assert any(item['rule_id'] == 'DTBO-02' for item in report['issues'])

    guard_file.write_text(
        'def _graph_rules(meta_object, fields):\n'
        '    return []\n'
        'def _effective_rules(meta_object):\n'
        '    return _graph_rules(meta_object, ["status"])\n', encoding='utf-8')
    assert gate.run_gate(tmp_path, checks=['DTBO-02'], strict=True)['ok'] is True


def test_gate_dtbo12_mutant_non_delegated_or_duplicate_fails(tmp_path):
    _config_dir(tmp_path)
    delegating = (
        'from meta.core.state_machine_contract import validate\n'
        'def run():\n'
        '    return validate("demo", {})\n')
    for rel in gate.DELEGATING_FILES:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(delegating, encoding='utf-8')
    assert gate.run_gate(tmp_path, checks=['DTBO-12'], strict=True)['ok'] is True

    # mutant 1：调用方删除委派
    target = tmp_path / gate.DELEGATING_FILES[0]
    target.write_text('def run():\n    return []\n', encoding='utf-8')
    assert gate.run_gate(tmp_path, checks=['DTBO-12'], strict=True)['ok'] is False

    # mutant 2：内核之外重复定义派生函数
    target.write_text(delegating, encoding='utf-8')
    dup = tmp_path / 'meta' / 'core' / 'dup_validator.py'
    dup.write_text(
        'def derive_rule_edges(transitions):\n'
        '    return []\n', encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-12'], strict=True)
    assert report['ok'] is False
    assert any('derive_rule_edges' in item['message'] for item in report['issues'])
