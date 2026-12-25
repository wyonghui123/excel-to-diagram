"""[DTBO-09 M5 2026-12-25] validation_guards 声明 ↔ handler ↔ 编目同步与门禁 mutant 测试。"""
import json
import subprocess
from pathlib import Path

import pytest

from meta.core import declaration_schema
from meta.core import state_machine_contract
from meta.core import yaml_compat as yaml
from meta.core import yaml_loader
from meta.tools import domain_tx_bo_gate as gate
from meta.tools import rule_catalog

ROOT = Path(__file__).resolve().parents[3]

PILOT_MODULES = (
    'meta/services/sales_order_guard_service.py',
    'meta/services/sales_order_guard_interceptor.py',
    'meta/services/purchase_order_guard_service.py',
    'meta/services/purchase_order_guard_interceptor.py',
    'meta/services/inventory_adjustment_guard_interceptor.py',
    'meta/services/inventory_count_guard_interceptor.py',
    'meta/services/inventory_guard_service.py',
)
PILOT_SCHEMAS = (
    'sales_order', 'purchase_order', 'inventory_adjustment',
    'inventory_count', 'inventory_issue',
)


def _entry(target: str, expires: str = '2099-12-31') -> str:
    return ('{object: "%s", owner: platform-governance, reason: "test", '
            'expires_on: "%s", approved_by: platform-governance, '
            'decision_ref: TEST-REF}' % (target, expires))


def _write_fixture(root: Path, *, guards: list, service_source: str = '',
                   baseline: str = '[]', extra_modules: dict = None,
                   with_catalog: bool = True) -> None:
    """最小 DTBO 根：config + baseline + schema + guard 服务 + 可选用编目。"""
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n'
        'guards:\n'
        '  modules_baseline: %s\n' % baseline,
        encoding='utf-8')
    lines = ['version: 1']
    for index in range(1, 13):
        lines.append('DTBO-%02d: []' % index)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')
    schema = {
        'id': 'demo_guard_object',
        'name': 'Demo Guard Object',
        'table_name': 'demo_guard_objects',
        'validation_guards': guards,
    }
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / 'demo_guard_object.yaml').write_text(
        json.dumps(schema, ensure_ascii=False, indent=2), encoding='utf-8')
    service_path = root / 'meta' / 'services' / 'demo_guard_service.py'
    service_path.parent.mkdir(parents=True, exist_ok=True)
    service_path.write_text(
        service_source or (
            'class DemoGuardService:\n'
            '    def check(self, data):\n'
            '        return data\n'),
        encoding='utf-8')
    for rel, text in (extra_modules or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    if with_catalog:
        catalog_path = root / 'meta' / 'generated' / 'rule_catalog.json'
        catalog_path.parent.mkdir(parents=True, exist_ok=True)
        rule_catalog.write_catalog(path=catalog_path, root=root)


def _guard(handler: str = 'meta.services.demo_guard_service:DemoGuardService.check',
           slug: str = 'demo_rule') -> dict:
    return {
        'id': slug, 'type': 'guard_rule', 'handler': handler,
        'trigger': ['before_create'], 'severity': 'error',
        'message': 'demo invariant',
    }


def _reasons(root: Path) -> set:
    report = gate.run_gate(root, checks=['DTBO-09'], base='HEAD')
    return {str(issue.get('reason') or '') for issue in report['issues']}


def test_repository_validation_guards_registry_is_consistent():
    report = gate.run_gate(ROOT, checks=['DTBO-09'], strict=True)
    assert report['ok'] is True, report['issues'][:10]
    assert report['checks']['DTBO-09']['errors'] == 0

    # 试点主链路声明存在且可被 yaml_loader 解析
    for name in PILOT_SCHEMAS:
        raw = yaml.safe_load(
            (ROOT / 'meta' / 'schemas' / ('%s.yaml' % name))
            .read_text(encoding='utf-8'))
        guards = raw.get('validation_guards')
        assert isinstance(guards, list) and guards, name
        parsed = yaml_loader.parse_validation_guards(
            guards, raw.get('id'), '%s.yaml' % name)
        assert len(parsed) == len(guards)

    # sales_order W0-R1~R13 已从注释迁为 13 条 validation_guards
    sales_order = yaml.safe_load(
        (ROOT / 'meta' / 'schemas' / 'sales_order.yaml')
        .read_text(encoding='utf-8'))
    ids = [item['id'] for item in sales_order['validation_guards']]
    pilot_ids = [item for item in ids if item.startswith('w0_r')]
    assert len(pilot_ids) == 13
    assert pilot_ids[0] == 'w0_r1_order_no_immutable'
    assert pilot_ids[-1] == 'w0_r13_exchange_rate_date_required'
    # [DTBO-M7] 追加客户信用/修订守卫登记
    assert {'customer_credit', 'revision'} <= set(ids)
    for item in sales_order['validation_guards']:
        ok, _module = gate.resolve_guard_handler(ROOT, item['handler'])
        assert ok, item

    # 编目包含全部 guard 条目，且 handler 作为 consumer、关联测试入 tests
    catalog = json.loads(
        (ROOT / 'meta' / 'generated' / 'rule_catalog.json')
        .read_text(encoding='utf-8'))
    guard_items = [item for item in catalog['rules'] if item['kind'] == 'guard']
    by_id = {item['id']: item for item in guard_items}
    w0_r1 = by_id['sales_order:guard:w0_r1_order_no_immutable']
    assert any('validate_order_write' in consumer
               for consumer in w0_r1['consumers'])
    assert w0_r1['tests']
    assert catalog['summary']['by_kind']['guard'] == len(guard_items) == 123

    # [DTBO-M7] 存量守卫基线已清零：全部 guard/interceptor 模块在对象 YAML 登记
    config = yaml.safe_load(
        (ROOT / 'meta' / 'config' / 'domain_tx_bo_governance.yaml')
        .read_text(encoding='utf-8'))
    baseline_modules = {entry['object']
                        for entry in config['guards']['modules_baseline']}
    scanned = set(gate.scan_guard_modules(ROOT))
    assert baseline_modules == set()
    assert set(PILOT_MODULES) <= scanned
    assert scanned - baseline_modules == scanned


def test_yaml_loader_delegates_trigger_vocabulary():
    vocabulary = set(state_machine_contract.trigger_vocabulary())
    assert {'before_create', 'before_update', 'after_create'} <= vocabulary
    parsed = yaml_loader.parse_validation_guards(
        [_guard()], 'demo_guard_object', 'demo_guard_object.yaml')
    assert parsed[0].handler.endswith(':DemoGuardService.check')
    assert parsed[0].trigger == ['before_create']
    with pytest.raises(ValueError):
        yaml_loader.parse_validation_guards(
            [_guard() | {'trigger': ['never_trigger']}],
            'demo_guard_object', 'demo_guard_object.yaml')
    with pytest.raises(ValueError):
        yaml_loader.parse_validation_guards(
            {'id': 'not_a_list'}, 'demo_guard_object', 'demo_guard_object.yaml')


def test_declaration_schema_validates_validation_guard_items():
    good = {'id': 'demo_guard_object', 'validation_guards': [_guard()]}
    assert [issue for issue in declaration_schema.validate_declaration(
        good, source='demo_guard_object.yaml')
        if issue.key in ('validation_guards', 'id', 'type', 'handler',
                         'trigger', 'severity', 'message')] == []
    bad = {'id': 'demo_guard_object', 'validation_guards': [{
        'id': '', 'type': 'other', 'handler': 'no_colon',
        'trigger': ['never_trigger'], 'severity': 'fatal', 'message': '',
    }]}
    issues = declaration_schema.validate_declaration(
        bad, source='demo_guard_object.yaml')
    paths = {issue.path for issue in issues}
    assert 'validation_guards[0].type' in paths
    assert 'validation_guards[0].handler' in paths
    assert 'validation_guards[0].severity' in paths
    assert 'validation_guards[0].trigger' in paths
    assert 'validation_guards[0].message' in paths


def test_unresolved_handler_mutant_fails(tmp_path):
    root = tmp_path / 'unresolved'
    _write_fixture(root, guards=[_guard(
        handler='meta.services.demo_guard_service:DemoGuardService.missing')])
    assert 'validation_guard_unresolved' in _reasons(root)


def test_missing_catalog_mutant_fails(tmp_path):
    root = tmp_path / 'no_catalog'
    _write_fixture(root, guards=[_guard()], with_catalog=False)
    assert 'guard_not_in_catalog' in _reasons(root)


def test_unregistered_guard_module_mutant_fails(tmp_path):
    root = tmp_path / 'unregistered'
    _write_fixture(root, guards=[_guard()], extra_modules={
        'meta/services/new_guard_service.py': (
            'class NewGuardService:\n    def check(self, data):\n        return data\n'),
    })
    report = gate.run_gate(root, checks=['DTBO-09'], base='HEAD')
    unregistered = [issue for issue in report['issues']
                    if issue.get('reason') == 'guard_module_unregistered']
    assert any(issue.get('file') == 'meta/services/new_guard_service.py'
               for issue in unregistered), unregistered


def test_unmapped_rule_constant_mutant_fails(tmp_path):
    root = tmp_path / 'rule_const'
    _write_fixture(
        root, guards=[_guard()],
        service_source=(
            'class DemoGuardService:\n'
            '    def check(self, data):\n'
            '        return data\n'
            "_NEW_RULE = 'unmapped_rule_id'\n"))
    report = gate.run_gate(root, checks=['DTBO-09'], base='HEAD')
    hits = [issue for issue in report['issues']
            if issue.get('reason') == 'guard_module_unregistered'
            and issue.get('field') == '_NEW_RULE']
    assert hits, report['issues']


def test_baseline_growth_rejected_against_base(tmp_path):
    root = tmp_path / 'growth'
    _write_fixture(root, guards=[_guard()], baseline='[]')
    git = ['git', '-C', str(root)]
    subprocess.run(git + ['init', '-q'], check=True)
    subprocess.run(git + ['config', 'user.email', 'test@example.com'], check=True)
    subprocess.run(git + ['config', 'user.name', 'Test'], check=True)
    subprocess.run(git + ['add', '-A'], check=True)
    subprocess.run(git + ['commit', '-q', '-m', 'init'], check=True)
    assert 'baseline_growth' not in _reasons(root)
    config_path = root / 'meta' / 'config' / 'domain_tx_bo_governance.yaml'
    text = config_path.read_text(encoding='utf-8')
    config_path.write_text(
        text.replace(
            '  modules_baseline: []',
            '  modules_baseline:\n    - %s' % _entry(
                'meta/services/legacy_guard_service.py')),
        encoding='utf-8')
    assert 'baseline_growth' in _reasons(root)
