# -*- coding: utf-8 -*-
"""[DTBO-05/06 2026-12-24] 转单规则常量生成 / 冲销档位单源测试。"""
from pathlib import Path

from meta.core import doc_flow_registry as reg
from meta.core import doc_flow_schema as dfs
from meta.core import reversal_contract
from meta.core import reversal_profiles
from meta.generated import doc_flow_rules
from meta.tools import doc_flow_rule_catalog as catalog
from meta.tools import domain_tx_bo_gate as gate

ROOT = Path(__file__).resolve().parents[3]

_APPROVAL = (
    'owner: platform-governance, reason: "test", expires_on: "2099-12-31", '
    'approved_by: platform-governance, decision_ref: TEST-REF')


def _write_config(root: Path, *, orchestrator_only: str = '[]',
                  literal_exemptions: str = '[]') -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'spec: docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n'
        '  enum_only_exemptions: []\n'
        '  no_declaration_exemptions: []\n'
        '  states_missing_exemptions: []\n'
        '  code_const_allowlist: []\n'
        'reversal:\n'
        '  orchestrator_only: %s\n'
        'doc_flow:\n'
        '  literal_rule_id_exemptions: %s\n' % (
            orchestrator_only, literal_exemptions),
        encoding='utf-8')
    lines = ['version: 1']
    for index in range(1, 13):
        lines.append('DTBO-%02d: []' % index)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')


def _write_schema(root: Path, name: str, text: str) -> None:
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / name).write_text(text, encoding='utf-8')


def test_generated_rule_catalog_in_sync_and_constants_usable():
    drift, _expected, rule_ids = catalog.rules_drift(ROOT)
    assert not drift, 'meta/generated/doc_flow_rules.py 与 meta/config/doc_flow_rules 不一致'
    assert len(rule_ids) == 24
    assert set(doc_flow_rules.RULE_IDS) == set(rule_ids)
    assert doc_flow_rules.RULE_ID_RECEIPT_LINE_TO_INVENTORY_TXN == 'receipt_line_to_inventory_txn'
    rule = doc_flow_rules.get_rule('receipt_line_to_inventory_txn')
    assert rule['source_bo'] == 'receipt_line'
    assert rule['target_bo'] == 'inventory_transaction'
    assert catalog.check(ROOT)['ok'] is True
    try:
        doc_flow_rules.get_rule('no_such_rule')
    except KeyError:
        pass
    else:
        raise AssertionError('get_rule 未登记 rule_id 必须抛 KeyError')


def test_reversal_profiles_single_source_and_facade():
    profiles = reversal_contract.get_all_profiles()
    assert len(profiles) == 12
    assert reversal_profiles.get_profile('receipt')['mode'] == 'red_reverse'
    # 惰性 facade 不再持有字典字面量
    assert reversal_profiles.REVERSAL_PROFILES['shipment']['mode'] == 'counter'
    try:
        reversal_profiles.get_profile('no_such_doc')
    except KeyError:
        pass
    else:
        raise AssertionError('未声明档位必须 KeyError')
    # [DTBO-M7] grir_accrual_run / rebate_accrual / rebate_settlement 档位已迁入 schema
    assert reversal_contract.get_profile('grir_accrual_run')['mode'] == 'red_reverse'
    assert reversal_contract.get_profile('rebate_accrual')['mode'] == 'red_reverse'
    assert reversal_contract.get_profile('rebate_settlement')['mode'] == 'red_reverse'
    # 两个委派对象档位来自 doc_effect.reversal_profile
    assert reversal_contract.get_profile('transfer_shipment')['mode'] == 'counter'
    assert reversal_contract.get_profile('inventory_count')['mode'] == 'red_reverse'
    assert reversal_contract.validate_all_profiles(
        allowed_rule_ids=doc_flow_rules.RULE_IDS) == []


def test_doc_flow_schema_has_no_default_pools_table():
    assert not hasattr(dfs, '_DEFAULT_POOLS_BY_SOURCE_BO')
    try:
        getattr(dfs, 'POOLS_BY_SOURCE_BO')
    except AttributeError:
        pass
    else:
        raise AssertionError('doc_flow_schema 不应再导出 POOLS_BY_SOURCE_BO')
    reg.reset()
    assert reg.get_pools('receipt_line') == ()


def test_gate_dtbo05_and_dtbo06_pass_on_repository():
    for rule_id in ('DTBO-05', 'DTBO-06'):
        report = gate.run_gate(ROOT, checks=[rule_id], strict=True)
        assert report['ok'], (rule_id, report['issues'])


def test_gate_dtbo05_mutants_profile_incomplete_invalid_and_literal_dict(tmp_path):
    _write_config(tmp_path)
    schema_base = (
        'id: demo_doc\n'
        'document: {state_field: status}\n'
        'fields:\n'
        '  - id: status\n'
        '    name: 状态\n'
        'doc_effect:\n'
        '  reversal:\n'
        '    from_states: [posted]\n'
        '    to_state: reversed\n')
    _write_schema(tmp_path, 'demo_doc.yaml', schema_base)
    report = gate.run_gate(tmp_path, checks=['DTBO-05'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'reversal_profile_incomplete'
               for item in report['issues'])

    # 完整合法档位 → PASS
    _write_schema(
        tmp_path, 'demo_doc.yaml',
        schema_base +
        '    mode: red_reverse\n'
        '    commitment: no_revert\n'
        '    close_guard: true\n'
        '    reason_required: true\n'
        '    edges: []\n')
    assert gate.run_gate(tmp_path, checks=['DTBO-05'], strict=True)['ok'] is True

    # 非法 mode → reversal_profile_invalid
    _write_schema(
        tmp_path, 'demo_doc.yaml',
        schema_base +
        '    mode: bogus\n'
        '    commitment: no_revert\n'
        '    close_guard: true\n'
        '    reason_required: true\n'
        '    edges: []\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-05'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'reversal_profile_invalid'
               for item in report['issues'])

    # reversal_profiles.py 出现字典字面量 → reversal_literal_dict
    _write_schema(
        tmp_path, 'demo_doc.yaml',
        schema_base +
        '    mode: red_reverse\n'
        '    commitment: no_revert\n'
        '    close_guard: true\n'
        '    reason_required: true\n'
        '    edges: []\n')
    core_dir = tmp_path / 'meta' / 'core'
    core_dir.mkdir(parents=True, exist_ok=True)
    (core_dir / 'reversal_profiles.py').write_text(
        'REVERSAL_PROFILES = {"receipt": {"mode": "red_reverse"}}\n',
        encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-05'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'reversal_literal_dict'
               for item in report['issues'])

    # orchestrator_only 登记（带审批字段）可豁免档位完备
    (core_dir / 'reversal_profiles.py').unlink()
    _write_schema(tmp_path, 'demo_doc.yaml', schema_base)
    _write_config(
        tmp_path,
        orchestrator_only='[{object: demo_doc, %s}]' % _APPROVAL)
    assert gate.run_gate(tmp_path, checks=['DTBO-05'], strict=True)['ok'] is True


def test_gate_dtbo06_mutants_literal_drift_unknown_ref_and_default_pools(tmp_path):
    _write_config(tmp_path)
    # 复制真实规则目录，生成 tmp 生成物
    src_dir = ROOT / 'meta' / 'config' / 'doc_flow_rules'
    dst_dir = tmp_path / 'meta' / 'config' / 'doc_flow_rules'
    dst_dir.mkdir(parents=True)
    for path in sorted(src_dir.glob('*.yaml')):
        (dst_dir / path.name).write_text(path.read_text(encoding='utf-8'), encoding='utf-8')
    _write_schema(
        tmp_path, 'demo.yaml',
        'id: demo\n'
        'fields:\n'
        '  - id: status\n'
        '    name: 状态\n')
    assert catalog.write(tmp_path)['ok'] is True
    assert gate.run_gate(tmp_path, checks=['DTBO-06'], strict=True)['ok'] is True

    # 未登记字面量 → docflow_rule_literal；登记豁免（带审批）→ PASS
    services_dir = tmp_path / 'meta' / 'services'
    services_dir.mkdir(parents=True, exist_ok=True)
    const_file = services_dir / 'demo_flow.py'
    const_file.write_text(
        "RULE = 'receipt_line_to_inventory_txn'\n", encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-06'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'docflow_rule_literal' for item in report['issues'])
    _write_config(
        tmp_path,
        literal_exemptions='[{key: "meta/services/demo_flow.py", %s}]' % _APPROVAL)
    assert gate.run_gate(tmp_path, checks=['DTBO-06'], strict=True)['ok'] is True
    const_file.unlink()
    _write_config(tmp_path)

    # 生成物漂移 → docflow_rules_drift
    generated = tmp_path / catalog.RULES_REL
    original = generated.read_text(encoding='utf-8')
    generated.write_text('# stale\n', encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-06'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'docflow_rules_drift' for item in report['issues'])
    generated.write_text(original, encoding='utf-8')

    # schema 引用未知规则 → docflow_rule_ref_unknown
    _write_schema(
        tmp_path, 'demo_edge.yaml',
        'id: demo_edge\n'
        'doc_effect:\n'
        '  reversal:\n'
        '    edges:\n'
        '      - {rule_id: ghost_rule, source_bo: demo_line}\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-06'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'docflow_rule_ref_unknown'
               for item in report['issues'])
    (tmp_path / 'meta' / 'schemas' / 'demo_edge.yaml').unlink()

    # 默认池表字面量 → docflow_default_pools
    core_dir = tmp_path / 'meta' / 'core'
    core_dir.mkdir(parents=True, exist_ok=True)
    (core_dir / 'doc_flow_schema.py').write_text(
        "_DEFAULT_POOLS_BY_SOURCE_BO = {'receipt_line': ('billing',)}\n",
        encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-06'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'docflow_default_pools'
               for item in report['issues'])
