# -*- coding: utf-8 -*-
"""[DTBO-14 2026-12-26] 数量守恒链注记（validation_guards.conservation_chain）门禁与声明校验测试。"""
import json
from pathlib import Path

from meta.core import declaration_schema
from meta.tools import domain_tx_bo_gate as gate

ROOT = Path(__file__).resolve().parents[3]

VALID_HANDLER = 'meta.services.demo_guard_service:DemoGuardService.check'
VALID_HANDLER_REF = 'meta.core.fulfillment_qty_materializer:recompute_line'


def _write_fixture(root: Path, guards: list) -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n',
        encoding='utf-8')
    lines = ['version: 1']
    for rule_id in gate.RULES:
        lines.append('%s: []' % rule_id)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    schema = {
        'id': 'demo_guard_object',
        'name': 'Demo Guard Object',
        'table_name': 'demo_guard_objects',
        'fields': [
            {'id': 'qty_up', 'name': '上', 'type': 'number'},
            {'id': 'qty_down', 'name': '下', 'type': 'number'},
        ],
        'validation_guards': guards,
    }
    (schema_dir / 'demo_guard_object.yaml').write_text(
        json.dumps(schema, ensure_ascii=False, indent=2), encoding='utf-8')
    guard_path = root / 'meta' / 'services' / 'demo_guard_service.py'
    guard_path.parent.mkdir(parents=True, exist_ok=True)
    guard_path.write_text(
        'class DemoGuardService:\n'
        '    def check(self, data):\n'
        '        return data\n',
        encoding='utf-8')
    core_path = root / 'meta' / 'core' / 'fulfillment_qty_materializer.py'
    core_path.parent.mkdir(parents=True, exist_ok=True)
    core_path.write_text(
        'def recompute_line(data_source, line_id):\n'
        '    return {}\n',
        encoding='utf-8')


def _guard(chain_block: dict) -> dict:
    return {
        'id': 'demo_guard',
        'type': 'guard_rule',
        'handler': VALID_HANDLER,
        'trigger': ['before_create'],
        'severity': 'error',
        'message': 'demo invariant',
        'conservation_chain': chain_block,
    }


def _valid_chain() -> dict:
    return {
        'chain': ['demo_guard_object.qty_up', 'demo_guard_object.qty_down'],
        'op': '>=',
        'scope': 'line',
        'handler_ref': VALID_HANDLER_REF,
    }


def _run(root: Path) -> dict:
    return gate.run_gate(root, checks=['DTBO-14'], strict=True)


def _reasons(report: dict) -> set:
    return {str(issue.get('reason') or '') for issue in report['issues']
            if issue.get('rule_id') == 'DTBO-14'}


def test_repository_conservation_chain_gate_green():
    report = gate.run_gate(ROOT, checks=['DTBO-14'], strict=True)
    assert report['ok'] is True, report['issues'][:10]
    assert report['checks']['DTBO-14']['errors'] == 0


def test_repository_shipment_conservation_chain_annotation_present():
    from meta.governance.schema_index import SchemaIndex
    index = SchemaIndex(ROOT)
    shipment = index.get('shipment')
    assert shipment is not None
    guards = shipment['raw'].get('validation_guards') or []
    annotated = [g for g in guards if isinstance(g, dict) and 'conservation_chain' in g]
    assert len(annotated) == 1
    chain = annotated[0]['conservation_chain']
    assert chain['chain'] == [
        'work_order_operation.qty_confirmed',
        'receipt_line.qty_received',
        'shipment_line.shipped_qty',
    ]
    assert chain['op'] == '>='
    assert chain['scope'] == 'line'
    assert chain['handler_ref'] == VALID_HANDLER_REF


def test_gate_valid_annotation_passes(tmp_path):
    _write_fixture(tmp_path, [_guard(_valid_chain())])
    report = _run(tmp_path)
    assert report['ok'] is True, report['issues']


def test_mutant_delete_chain_fails(tmp_path):
    block = _valid_chain()
    del block['chain']
    _write_fixture(tmp_path, [_guard(block)])
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'conservation_chain_invalid' in _reasons(report)


def test_mutant_reverse_op_fails(tmp_path):
    block = _valid_chain()
    block['op'] = '<='
    _write_fixture(tmp_path, [_guard(block)])
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'conservation_chain_op_invalid' in _reasons(report)


def test_mutant_delete_handler_ref_fails(tmp_path):
    block = _valid_chain()
    del block['handler_ref']
    _write_fixture(tmp_path, [_guard(block)])
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'conservation_chain_handler_unresolved' in _reasons(report)


def test_mutant_unresolvable_handler_ref_fails(tmp_path):
    block = _valid_chain()
    block['handler_ref'] = 'meta.core.not_exists_module:recompute_line'
    _write_fixture(tmp_path, [_guard(block)])
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'conservation_chain_handler_unresolved' in _reasons(report)


def test_mutant_unknown_chain_field_fails(tmp_path):
    block = _valid_chain()
    block['chain'] = ['demo_guard_object.qty_up', 'demo_guard_object.qty_missing']
    _write_fixture(tmp_path, [_guard(block)])
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'conservation_chain_segment_unresolved' in _reasons(report)


def test_mutant_invalid_scope_fails(tmp_path):
    block = _valid_chain()
    block['scope'] = 'document'
    _write_fixture(tmp_path, [_guard(block)])
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'conservation_chain_scope_invalid' in _reasons(report)


def test_declaration_schema_accepts_valid_chain():
    data = {
        'id': 'demo_guard_object',
        'fields': [],
        'validation_guards': [_guard(_valid_chain())],
    }
    issues = declaration_schema.validate_declaration(data, source='demo.yaml')
    assert [item for item in issues if 'conservation_chain' in item.path] == []


def test_declaration_schema_rejects_invalid_chain():
    block = _valid_chain()
    block['op'] = '<='
    block['scope'] = 'document'
    block['chain'] = ['only_one']
    block['unknown_key'] = 1
    data = {
        'id': 'demo_guard_object',
        'fields': [],
        'validation_guards': [_guard(block)],
    }
    issues = declaration_schema.validate_declaration(data, source='demo.yaml')
    paths = {item.path for item in issues}
    assert 'validation_guards[0].conservation_chain.unknown_key' in paths
    assert 'validation_guards[0].conservation_chain.chain' in paths
    assert 'validation_guards[0].conservation_chain.op' in paths
    assert 'validation_guards[0].conservation_chain.scope' in paths
