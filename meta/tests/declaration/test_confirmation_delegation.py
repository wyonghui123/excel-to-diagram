# -*- coding: utf-8 -*-
"""[DTBO-08/11 M4 2026-12-25] 确认骨架单源委托 / 确认管线台账 / 门禁 mutant 测试。"""
import ast
from pathlib import Path

from meta.core import document_confirmation
from meta.core import document_lifecycle
from meta.core import yaml_compat as yaml
from meta.tools import domain_tx_bo_gate as gate

ROOT = Path(__file__).resolve().parents[3]


def _entry(target: str, expires: str = '2099-12-31') -> str:
    return ('{object: "%s", owner: platform-governance, reason: "test", '
            'expires_on: "%s", approved_by: platform-governance, '
            'decision_ref: TEST-REF}' % (target, expires))


def _write_config(root: Path, *, pending: str = '[]', migrated: str = '[]',
                  legacy: str = '[]') -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'spec: docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n'
        'pipeline:\n'
        '  pending_services: %s\n'
        '  migrated_services: %s\n'
        'confirmation:\n'
        '  legacy_services: %s\n' % (pending, migrated, legacy),
        encoding='utf-8')
    lines = ['version: 1']
    for index in range(1, 13):
        lines.append('DTBO-%02d: []' % index)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')


def _write_py(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


class _NoTxDS:
    """门面若自开事务会立即失败；只用于断言委托路径不触碰事务。"""

    def transaction(self):  # pragma: no cover - 被调用即测试失败
        raise AssertionError('Confirmation 门面不得自行开启事务')


def test_confirmation_delegates_to_document_lifecycle_service(monkeypatch):
    captured = {}

    def _fake_run(self, spec):
        captured['ds'] = self.ds
        captured['spec'] = spec
        return document_lifecycle.ConfirmationOutcome(
            row={'id': 1, 'status': 'posted'}, work={'ok': True})

    monkeypatch.setattr(
        document_lifecycle.DocumentLifecycleService, 'run_confirmation',
        _fake_run)
    ds = _NoTxDS()
    outcome = document_confirmation.Confirmation(
        ds, 1, 'posted', lambda: {'id': 1, 'status': 'draft'},
        replay=lambda row: {'already': True}).run()
    assert captured['ds'] is ds
    assert captured['spec'].to_status == 'posted'
    assert captured['spec'].record_id == 1
    assert callable(captured['spec'].replay)
    assert outcome.work == {'ok': True}


def test_document_confirmation_has_no_ordering_implementation():
    tree = ast.parse((ROOT / 'meta' / 'core' / 'document_confirmation.py')
                     .read_text(encoding='utf-8'))
    imports_facade = any(
        isinstance(node, ast.ImportFrom)
        and node.module == 'meta.core.document_lifecycle'
        and any(alias.name == 'DocumentLifecycleService' for alias in node.names)
        for node in ast.walk(tree))
    assert imports_facade is True
    attributes = {node.attr for node in ast.walk(tree)
                  if isinstance(node, ast.Attribute)}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    functions = {node.name for node in ast.walk(tree)
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert 'transaction' not in attributes
    assert 'TransitionService' not in names
    assert not ({'_transition', '_confirmation_transition'} & functions)


def test_gate_dtbo08_and_dtbo11_pass_on_repository():
    report = gate.run_gate(ROOT, checks=['DTBO-08', 'DTBO-11'], strict=True)
    assert report['ok'] is True, report['issues']
    assert report['checks']['DTBO-08']['errors'] == 0
    assert report['checks']['DTBO-11']['errors'] == 0


def test_pipeline_ledger_matches_code_scan():
    scan = gate.scan_service_pipelines(ROOT)
    assert scan['self_built'] == []
    assert set(scan['migrated']) == {
        'meta/services/asset_task_service.py',
        'meta/services/consignment_consumption_service.py',
        'meta/services/consignment_settlement_service.py',
        'meta/services/customer_consignment_service.py',
        'meta/services/grir_accrual_service.py',
        'meta/services/inventory_adjustment_service.py',
        'meta/services/inventory_count_service.py',
        'meta/services/rebate_accrual_service.py',
        'meta/services/rebate_settlement_service.py',
        'meta/services/retail_transaction_service.py',
        'meta/services/transfer_shipment_service.py',
        'meta/services/transport_appointment_service.py',
    }
    assert scan['confirmation'] == []

    config = yaml.safe_load(
        (ROOT / 'meta' / 'config' / 'domain_tx_bo_governance.yaml')
        .read_text(encoding='utf-8'))
    pending = {entry['object'] for entry in
               config['pipeline']['pending_services']}
    migrated = {entry['object'] for entry in
                config['pipeline']['migrated_services']}
    legacy = {entry['object'] for entry in
              config['confirmation']['legacy_services']}
    assert pending == set(scan['self_built'])
    assert migrated == set(scan['migrated'])
    assert legacy == set(gate.scan_confirmation_callers(ROOT))
    for entry in (config['pipeline']['pending_services']
                  + config['pipeline']['migrated_services']
                  + config['confirmation']['legacy_services']):
        for key in ('owner', 'reason', 'expires_on', 'approved_by',
                    'decision_ref'):
            assert str(entry.get(key) or '').strip(), (entry, key)


def test_gate_dtbo08_mutants_unregistered_expired_stale_regression(tmp_path):
    _write_config(tmp_path)
    _write_py(tmp_path, 'meta/services/demo_service.py',
              'class DemoService:\n'
              '    def post(self, doc_id):\n'
              '        with self.ds.transaction():\n'
              '            self._apply_status(doc_id)\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-08'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'pipeline_unregistered'
               for item in report['issues'])

    # 登记 pending（带审批字段）→ PASS
    _write_config(tmp_path, pending='[%s]'
                  % _entry('meta/services/demo_service.py'))
    assert gate.run_gate(tmp_path, checks=['DTBO-08'], strict=True)['ok'] is True

    # pending 过期 → pending_expired（非 strict 也 ERROR）
    _write_config(tmp_path, pending='[%s]'
                  % _entry('meta/services/demo_service.py', '2020-01-01'))
    report = gate.run_gate(tmp_path, checks=['DTBO-08'], strict=False)
    assert report['ok'] is False
    assert any(item['reason'] == 'pending_expired'
               for item in report['issues'])

    # 已登记 migrated_services 但仍自建管线 → migrated_regression
    _write_config(tmp_path, migrated='[%s]'
                  % _entry('meta/services/demo_service.py'))
    report = gate.run_gate(tmp_path, checks=['DTBO-08'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'migrated_regression'
               for item in report['issues'])

    # 接入 lifecycle → migrated 登记后 PASS；未登记 → migrated_unregistered
    _write_config(tmp_path)
    _write_py(tmp_path, 'meta/services/demo_service.py',
              'from meta.core.document_lifecycle import DocumentLifecycleService\n'
              '\n'
              'class DemoService:\n'
              '    def confirm(self, doc_id):\n'
              '        return DocumentLifecycleService(self.ds).confirm(\n'
              "            'demo', doc_id)\n")
    report = gate.run_gate(tmp_path, checks=['DTBO-08'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'migrated_unregistered'
               for item in report['issues'])
    _write_config(tmp_path, migrated='[%s]'
                  % _entry('meta/services/demo_service.py'))
    assert gate.run_gate(tmp_path, checks=['DTBO-08'], strict=True)['ok'] is True

    # 迁移后 pending 仍留着 → pending_stale（strict 下 ERROR）
    _write_config(tmp_path, pending='[%s]'
                  % _entry('meta/services/demo_service.py'),
                  migrated='[%s]'
                  % _entry('meta/services/demo_service.py'))
    report = gate.run_gate(tmp_path, checks=['DTBO-08'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'pending_stale'
               for item in report['issues'])


def test_gate_dtbo11_mutants_facade_caller_second_orchestrator(tmp_path):
    _write_config(tmp_path)
    # 门面仍自持事务/状态写入 → confirmation_second_orchestrator
    _write_py(tmp_path, 'meta/core/document_confirmation.py',
              'class Confirmation:\n'
              '    def run(self):\n'
              '        with self.ds.transaction():\n'
              '            self.apply_status()\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-11'], strict=True)
    assert report['ok'] is False
    reasons = {item['reason'] for item in report['issues']}
    assert 'confirmation_second_orchestrator' in reasons

    # 委托门面 → PASS
    _write_py(tmp_path, 'meta/core/document_confirmation.py',
              'from meta.core.document_lifecycle import DocumentLifecycleService\n'
              '\n'
              'class Confirmation:\n'
              '    def run(self):\n'
              '        return DocumentLifecycleService(self.ds).run_confirmation(\n'
              '            self.spec())\n')
    assert gate.run_gate(tmp_path, checks=['DTBO-11'], strict=True)['ok'] is True

    # 新增未登记调用方 → confirmation_caller_unregistered
    caller = 'meta/services/caller_service.py'
    _write_py(tmp_path, caller,
              'from meta.core.document_confirmation import Confirmation\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-11'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'confirmation_caller_unregistered'
               for item in report['issues'])

    # 登记调用方白名单 → PASS；过期 → confirmation_caller_expired
    _write_config(tmp_path, legacy='[%s]' % _entry(caller))
    assert gate.run_gate(tmp_path, checks=['DTBO-11'], strict=True)['ok'] is True
    _write_config(tmp_path, legacy='[%s]' % _entry(caller, '2020-01-01'))
    report = gate.run_gate(tmp_path, checks=['DTBO-11'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'confirmation_caller_expired'
               for item in report['issues'])

    # 白名单条目失效（调用方已移除）→ confirmation_caller_stale
    (tmp_path / caller).unlink()
    _write_config(tmp_path, legacy='[%s]' % _entry(caller))
    report = gate.run_gate(tmp_path, checks=['DTBO-11'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'confirmation_caller_stale'
               for item in report['issues'])
    _write_config(tmp_path)

    # 新增第二套确认编排骨架类 → confirmation_second_orchestrator
    _write_py(tmp_path, 'meta/services/rogue_service.py',
              'class RogueConfirmation:\n'
              '    def run(self):\n'
              '        self.apply_status()\n'
              '        self.after_commit()\n')
    report = gate.run_gate(tmp_path, checks=['DTBO-11'], strict=True)
    assert report['ok'] is False
    assert any(item['reason'] == 'confirmation_second_orchestrator'
               for item in report['issues'])
