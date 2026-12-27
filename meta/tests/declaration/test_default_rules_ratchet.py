# -*- coding: utf-8 -*-
"""[DTBO-17 D4 2026-12-26] DEFAULT 规则采用率棘轮（governance min_count 只增不减）门禁测试。"""
from pathlib import Path

from meta.governance import runtime
from meta.tools import domain_tx_bo_gate as gate

ROOT = Path(__file__).resolve().parents[3]
# 棘轮历史下限：min_count 只增不减；上调须同 commit 附迁移证据（spec §13.13.1 D4）
MIN_COUNT_FLOOR = 15


def _write_config(root: Path, min_count: int = 2, target: int = 10,
                  include_default_rules: bool = True) -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    text = (
        'version: 1\n'
        'spec: docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n')
    if include_default_rules:
        text += (
            'default_rules:\n'
            '  min_count: %d\n'
            '  target: %d\n' % (min_count, target))
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(text, encoding='utf-8')
    lines = ['version: 1']
    for rule_id in gate.RULES:
        lines.append('%s: []' % rule_id)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')


def _schema_yaml(default_rules: int = 0, ui_default: bool = False) -> str:
    lines = ['id: demo', 'fields:', '  - {id: status, type: string}']
    if default_rules:
        lines.append('rules:')
        for index in range(default_rules):
            lines.append('  - id: default_demo_%d' % index)
            lines.append('    name: 默认值%d' % index)
            lines.append('    type: default')
            lines.append('    target_fields: [status]')
            lines.append('    source_type: constant')
            lines.append('    source_value: draft')
    if ui_default:
        lines.extend(['ui:', '  actions:', '    - {id: demo_ui, type: default}'])
    return '\n'.join(lines) + '\n'


def test_repository_default_rules_gate_green():
    report = gate.run_gate(ROOT, checks=['DTBO-17'], strict=True)
    assert report['ok'], report['issues']
    assert report['checks']['DTBO-17']['status'] == 'pass'


def test_min_count_monotonic_floor():
    cfg = runtime.load_yaml_file(ROOT / gate.CONFIG_REL)
    block = cfg.get('default_rules')
    assert isinstance(block, dict)
    assert block['min_count'] >= MIN_COUNT_FLOOR
    assert block['target'] >= block['min_count']


def test_repository_default_rule_count_meets_min_count():
    cfg = runtime.load_yaml_file(ROOT / gate.CONFIG_REL)
    index = gate.SchemaIndex(ROOT)
    assert gate._count_default_rules(index) >= cfg['default_rules']['min_count']


def test_mutant_missing_default_rule_fails(tmp_path):
    _write_config(tmp_path, min_count=2)
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    schema_file = schema_dir / 'demo.yaml'
    schema_file.write_text(_schema_yaml(default_rules=2), encoding='utf-8')
    assert gate.run_gate(tmp_path, checks=['DTBO-17'], strict=True)['ok'] is True

    schema_file.write_text(_schema_yaml(default_rules=1), encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-17'], strict=True)
    assert report['ok'] is False
    assert any(
        item['rule_id'] == 'DTBO-17' and item.get('reason') == 'default_rules_count'
        for item in report['issues'])


def test_ui_actions_default_not_counted(tmp_path):
    _write_config(tmp_path, min_count=2)
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    (schema_dir / 'demo.yaml').write_text(
        _schema_yaml(default_rules=1, ui_default=True), encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-17'], strict=True)
    assert report['ok'] is False
    assert any(
        item['rule_id'] == 'DTBO-17' and item.get('reason') == 'default_rules_count'
        for item in report['issues'])


def test_missing_default_rules_config_fails(tmp_path):
    _write_config(tmp_path, include_default_rules=False)
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    (schema_dir / 'demo.yaml').write_text(_schema_yaml(default_rules=2), encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-17'], strict=True)
    assert report['ok'] is False
    assert any(
        item['rule_id'] == 'DTBO-17' and item.get('config_fatal')
        for item in report['issues'])


def test_invalid_default_rules_config_fails(tmp_path):
    _write_config(tmp_path, min_count=5, target=3)
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    (schema_dir / 'demo.yaml').write_text(_schema_yaml(default_rules=5), encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-17'], strict=True)
    assert report['ok'] is False
    assert any(
        item['rule_id'] == 'DTBO-17' and item.get('config_fatal')
        for item in report['issues'])
