# -*- coding: utf-8 -*-
"""[DTBO-13 2026-12-26] 组合根平台 Action 声明化门禁测试（含 mutant）。"""
import json
from pathlib import Path

from meta.governance.baseline import load_baselines
from meta.tools import domain_tx_bo_gate as gate

ROOT = Path(__file__).resolve().parents[3]

KEPT_PYTHON_BLOCKS = {
    'user.authenticate', 'user.logout', 'user.get_current',
    'user.change_password', 'user.update_profile',
    'batch_save', 'batch_delete', 'user.reset_password',
}

VALID_PLATFORM_YAML = (
    'version: 1\n'
    'actions:\n'
    '  - action_ref: demo.platform.query\n'
    '    handler: meta.services.demo_action_service:demo_handler\n'
    '    description: demo platform action\n'
    '    object_type: "*"\n'
    '    category: demo\n'
    '    governance: none\n'
    '    input_schema:\n'
    '      type: object\n'
    '      properties:\n'
    '        id:\n'
    '          type: integer\n'
    '    requires_auth: true\n'
    '    idempotent: true\n'
)

VALID_PYTHON_BLOCKS = (
    'def register_all_bo_actions(registry):\n'
    '    registry.register(\n'
    '        "user.authenticate",\n'
    '        handler,\n'
    '        governance="none",\n'
    '    )\n'
)


def _write_fixture(root: Path, *, platform_yaml: str = VALID_PLATFORM_YAML,
                   python_blocks: str = VALID_PYTHON_BLOCKS,
                   whitelist=('user.authenticate',),
                   schema_yaml: str = '') -> None:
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
    if whitelist:
        lines.append('%s:' % gate.PLATFORM_BLOCK_SEGMENT)
        for key in whitelist:
            lines.append('  - key: %s' % json.dumps(key))
            lines.append('    owner: platform-governance')
            lines.append('    reason: fixture whitelist')
            lines.append('    expires_on: "2027-06-30"')
            lines.append('    approved_by: platform-governance')
            lines.append('    decision_ref: DTBO-13-2026-12-26')
    else:
        lines.append('%s: []' % gate.PLATFORM_BLOCK_SEGMENT)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')
    (config_dir / 'platform_actions.yaml').write_text(
        platform_yaml, encoding='utf-8')

    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    schema = {
        'id': 'demo_object',
        'name': 'Demo Object',
        'table_name': 'demo_objects',
        'fields': [{'id': 'name', 'name': '名称', 'type': 'string'}],
    }
    (schema_dir / 'demo_object.yaml').write_text(
        json.dumps(schema, ensure_ascii=False, indent=2), encoding='utf-8')
    if schema_yaml:
        (schema_dir / 'demo_extra.yaml').write_text(schema_yaml, encoding='utf-8')

    handler_path = root / 'meta' / 'services' / 'demo_action_service.py'
    handler_path.parent.mkdir(parents=True, exist_ok=True)
    handler_path.write_text(
        'def demo_handler(params, context):\n'
        '    return {"success": True, "data": None, "message": ""}\n',
        encoding='utf-8')
    (root / 'meta' / 'services' / 'bo_action_registrations.py').write_text(
        python_blocks, encoding='utf-8')


def _run(root: Path, strict: bool = True) -> dict:
    return gate.run_gate(root, checks=['DTBO-13'], strict=strict)


def _reasons(report: dict) -> set:
    return {str(issue.get('reason') or '') for issue in report['issues']
            if issue.get('rule_id') == 'DTBO-13'}


def test_repository_dtbo13_gate_green():
    report = gate.run_gate(ROOT, checks=['DTBO-13'], strict=True)
    assert report['ok'] is True, report['issues'][:10]
    assert report['checks']['DTBO-13']['errors'] == 0


def test_repository_whitelist_matches_kept_python_blocks():
    baselines = load_baselines(ROOT, gate._BASELINE_SPEC)
    keys = {str(entry.get('key')) for entry in
            (baselines.get(gate.PLATFORM_BLOCK_SEGMENT) or [])}
    assert keys == KEPT_PYTHON_BLOCKS


def test_gate_valid_fixture_passes(tmp_path):
    _write_fixture(tmp_path)
    report = _run(tmp_path)
    assert report['ok'] is True, report['issues']


def test_mutant_empty_actions_fails(tmp_path):
    _write_fixture(tmp_path, platform_yaml='version: 1\nactions: []\n',
                   python_blocks='', whitelist=())
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_actions_empty' in _reasons(report)


def test_mutant_delete_declaration_with_python_block_left_fails(tmp_path):
    _write_fixture(tmp_path,
                   platform_yaml='version: 1\nactions: []\n',
                   whitelist=())
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_action_python_block_undeclared' in _reasons(report)


def test_mutant_unknown_item_key_fails(tmp_path):
    yaml_text = VALID_PLATFORM_YAML.replace(
        '    idempotent: true\n', '    idempotent: true\n    bogus_key: 1\n')
    _write_fixture(tmp_path, platform_yaml=yaml_text)
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_actions_invalid' in _reasons(report)


def test_mutant_handler_unresolved_fails(tmp_path):
    yaml_text = VALID_PLATFORM_YAML.replace(
        'meta.services.demo_action_service:demo_handler',
        'meta.services.missing_module:demo_handler')
    _write_fixture(tmp_path, platform_yaml=yaml_text)
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_action_handler_unresolved' in _reasons(report)


def test_mutant_contract_invalid_fails(tmp_path):
    yaml_text = VALID_PLATFORM_YAML.replace(
        '      properties:\n'
        '        id:\n'
        '          type: integer\n',
        '      required:\n'
        '        - missing_field\n'
        '      properties:\n'
        '        id:\n'
        '          type: integer\n')
    _write_fixture(tmp_path, platform_yaml=yaml_text)
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_action_contract_invalid' in _reasons(report)


def test_mutant_python_block_not_whitelisted_fails(tmp_path):
    blocks = VALID_PYTHON_BLOCKS + (
        '    registry.register(\n'
        '        "demo.legacy.action",\n'
        '        handler,\n'
        '        governance="none",\n'
        '    )\n')
    _write_fixture(tmp_path, python_blocks=blocks)
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_action_python_block_undeclared' in _reasons(report)


def test_mutant_python_block_shadowing_declaration_fails(tmp_path):
    blocks = VALID_PYTHON_BLOCKS + (
        '    registry.register(\n'
        '        "demo.platform.query",\n'
        '        handler,\n'
        '        governance="none",\n'
        '    )\n')
    _write_fixture(tmp_path, python_blocks=blocks)
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_action_python_block_shadowing' in _reasons(report)


def test_mutant_stale_whitelist_warn_then_strict_error(tmp_path):
    _write_fixture(tmp_path, whitelist=('user.authenticate', 'user.logout'))
    soft = _run(tmp_path, strict=False)
    assert soft['ok'] is True
    assert 'platform_action_python_block_stale' in _reasons(soft)
    strict = _run(tmp_path, strict=True)
    assert strict['ok'] is False
    assert 'platform_action_python_block_stale' in _reasons(strict)


def test_mutant_duplicate_with_schema_declaration_fails(tmp_path):
    schema_yaml = (
        'id: demo_extra\n'
        'action_runtime:\n'
        '  - action_ref: demo.platform.query\n'
        '    handler: meta.services.demo_action_service:demo_handler\n'
    )
    _write_fixture(tmp_path, schema_yaml=schema_yaml)
    report = _run(tmp_path)
    assert report['ok'] is False
    assert 'platform_action_duplicate' in _reasons(report)
