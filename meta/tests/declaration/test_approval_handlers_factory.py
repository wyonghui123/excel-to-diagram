# -*- coding: utf-8 -*-
"""[DTBO-07 M3 2026-12-25] 审批处理器元数据派生 / 决策豁免元数据化 / 门禁 mutant 测试。"""
from pathlib import Path

from meta.core import approval_handlers_factory as factory
from meta.core import approval_meta_loader
from meta.core import yaml_compat as yaml
from meta.tools import domain_tx_bo_gate as gate

ROOT = Path(__file__).resolve().parents[3]

_APPROVAL = (
    'owner: platform-governance, reason: "test", expires_on: "2099-12-31", '
    'approved_by: platform-governance, decision_ref: TEST-REF')


def _write_config(root: Path, *, decision_exemptions: str = '[]',
                  extra_approval: str = '') -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'spec: docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n'
        'approval:\n'
        '  decision_exemptions: %s\n' % decision_exemptions
        + extra_approval,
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


def _approval_schemas():
    schemas = {}
    for path in sorted((ROOT / 'meta' / 'schemas').glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        approval = raw.get('approval') if isinstance(raw, dict) else None
        # [DTBO-M7] 仅 exemption 的 approval 块不是审批接入声明
        if isinstance(approval, dict) and approval and set(approval.keys()) - {'exemption'}:
            schemas[str(raw.get('id') or path.stem)] = raw
    return schemas


def test_all_declared_approval_objects_derivable():
    schemas = _approval_schemas()
    assert len(schemas) == 31, sorted(schemas)
    handler_ids = set(factory.handler_object_ids())
    assert set(schemas) <= handler_ids
    assert len(handler_ids) == 33, sorted(handler_ids)
    for object_id, raw in schemas.items():
        submit_spec, withdraw_spec = factory.derive_specs_from_raw(object_id, raw)
        assert submit_spec is not None, object_id
        assert withdraw_spec is not None, object_id
        assert factory.derive_submit_spec(object_id) is not None, object_id
        assert factory.derive_withdraw_spec(object_id) is not None, object_id
        assert factory.build_handlers(object_id) is not None, object_id
    # 无 approval 声明但 action_name_only + submit 动作的旧行为对象保留派生
    for object_id in ('customer_invoice', 'vendor_invoice'):
        assert object_id in handler_ids
        submit_spec = factory.derive_submit_spec(object_id)
        assert submit_spec.mode == 'action'
        assert submit_spec.action == 'submit'


def test_legacy_six_eight_handlers_equivalent_specs():
    submit_expected = {
        'purchase_order': ('status_update', '', 'submitted'),
        'sales_order': ('status_update', '', 'submitted'),
        'customer_invoice': ('action', 'submit', ''),
        'vendor_invoice': ('action', 'submit', ''),
        'sales_quotation': ('action', 'submit', ''),
        'transfer_order': ('action', 'submit', ''),
        'absence_request': ('action', 'submit', ''),
        'overtime_request': ('action', 'submit', ''),
    }
    for object_id, (mode, action, status) in submit_expected.items():
        spec = factory.derive_submit_spec(object_id)
        assert spec is not None, object_id
        assert (spec.mode, spec.action, spec.status) == (mode, action, status), (
            object_id, spec)

    withdraw_expected = {
        'purchase_order': ('status_revert', 'draft', True),
        'sales_order': ('status_revert', 'draft', True),
        'sales_quotation': ('status_revert', 'draft', True),
        'customer_invoice': ('status_revert', 'draft', False),
        'vendor_invoice': ('status_revert', 'draft', False),
        'transfer_order': ('transfer_order', '', True),
    }
    for object_id, (strategy, target, has_approval) in withdraw_expected.items():
        spec = factory.derive_withdraw_spec(object_id)
        assert spec is not None, object_id
        assert (spec.strategy, spec.target, spec.has_approval_status) == (
            strategy, target, has_approval), (object_id, spec)

    from meta.core.approval_flow import withdraw_transfer_order
    pair = factory.build_handlers('transfer_order')
    assert pair is not None
    assert pair.withdraw is withdraw_transfer_order


def test_exemption_only_approval_blocks_do_not_create_handlers():
    """[DTBO-M7] 15 个对象豁免迁入 YAML approval.exemption：除 action_name_only 外不派生处理器。"""
    exemption_only = {}
    for path in sorted((ROOT / 'meta' / 'schemas').glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        approval = raw.get('approval') if isinstance(raw, dict) else None
        if isinstance(approval, dict) and approval and set(approval.keys()) <= {'exemption'}:
            exemption_only[str(raw.get('id') or path.stem)] = raw
    assert len(exemption_only) == 15, sorted(exemption_only)
    assert 'customer_invoice' in exemption_only
    assert 'vendor_invoice' in exemption_only
    handler_ids = set(factory.handler_object_ids())
    for object_id in ('customer_invoice', 'vendor_invoice'):
        assert object_id in handler_ids
        assert factory.derive_submit_spec(object_id).mode == 'action'
    for object_id in sorted(set(exemption_only) - {'customer_invoice', 'vendor_invoice'}):
        assert object_id not in handler_ids, object_id
        assert factory.derive_submit_spec(object_id) is None, object_id
        assert factory.derive_withdraw_spec(object_id) is None, object_id


def test_decision_exemptions_metadata_single_source():
    registry = approval_meta_loader.decision_exemptions()
    assert len(registry) == 15, sorted(registry)
    assert registry['customer_invoice']['decision'] == 'action_name_only'
    for key in ('owner', 'reason', 'expires_on', 'approved_by', 'decision_ref'):
        assert str(registry['customer_invoice'].get(key) or '').strip(), key
    assert approval_meta_loader.decision_exemption(
        'customer_invoice', 'action_name_only') is not None
    assert approval_meta_loader.decision_exemption(
        'customer_invoice', 'custom_domain_approval') is None
    assert approval_meta_loader.decision_exemption('purchase_order') is None
    compat = approval_meta_loader.APPROVAL_DECISION_REGISTRY
    assert dict(compat) == registry
    try:
        compat['customer_invoice']['decision'] = 'changed'
    except TypeError:
        pass
    else:
        raise AssertionError('只读访问器不得允许修改决策豁免')


def test_gate_dtbo07_passes_on_repository():
    report = gate.run_gate(ROOT, checks=['DTBO-07'], strict=True)
    assert report['ok'], report['issues']


def test_gate_dtbo07_mutants_underived_static_and_exemption(tmp_path):
    _write_config(tmp_path)
    valid_schema = (
        'id: demo\n'
        'fields:\n'
        '  - {id: status}\n'
        '  - {id: approval_status}\n'
        'approval:\n'
        '  table: demos\n')
    _write_schema(tmp_path, 'demo.yaml', valid_schema)
    assert gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)['ok'] is True

    # 非法撤回策略 → approval_handler_underived
    _write_schema(
        tmp_path, 'demo.yaml',
        valid_schema +
        '  withdraw:\n'
        '    strategy: bogus\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'approval_handler_underived'
               for item in report['issues'])
    _write_schema(tmp_path, 'demo.yaml', valid_schema)

    # approval_handlers.py 静态字典 → approval_static_registry
    services_dir = tmp_path / 'meta' / 'services'
    services_dir.mkdir(parents=True, exist_ok=True)
    handlers = services_dir / 'approval_handlers.py'
    handlers.write_text(
        "WITHDRAW_HANDLERS = {'demo': lambda *a: None}\n", encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'approval_static_registry'
               for item in report['issues'])
    handlers.unlink()

    # approval_meta_loader.py 硬编码决策字典 → approval_static_registry
    core_dir = tmp_path / 'meta' / 'core'
    core_dir.mkdir(parents=True, exist_ok=True)
    loader = core_dir / 'approval_meta_loader.py'
    loader.write_text(
        "APPROVAL_DECISION_REGISTRY = {'demo': {'decision': 'x', 'reason': 'y'}}\n",
        encoding='utf-8')
    report = gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'approval_static_registry'
               for item in report['issues'])
    loader.unlink()

    # 治理配置出现对象级静态 handler 映射 → approval_static_registry
    _write_config(tmp_path, extra_approval='  submit_handlers: []\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'approval_static_registry'
               for item in report['issues'])
    _write_config(tmp_path)

    # 审批候选无 approval 且未登记豁免 → approval_exemption_required
    _write_schema(
        tmp_path, 'candidate.yaml',
        'id: candidate\n'
        'fields:\n'
        '  - {id: status}\n'
        'transitions:\n'
        '  - {action: approve, from: [draft], to: approved}\n'
        'states:\n'
        '  - {code: draft}\n'
        '  - {code: approved}\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'approval_exemption_required'
               for item in report['issues'])

    # 登记合法豁免（带卫生字段）→ PASS
    _write_config(
        tmp_path,
        decision_exemptions='[{object: candidate, decision: custom_domain_approval, %s}]'
        % _APPROVAL)
    assert gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)['ok'] is True

    # 非法 decision → approval_exemption_required
    _write_config(
        tmp_path,
        decision_exemptions='[{object: candidate, decision: bogus, %s}]' % _APPROVAL)
    report = gate.run_gate(tmp_path, checks=['DTBO-07'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'approval_exemption_required'
               for item in report['issues'])
