# -*- coding: utf-8 -*-
"""全量应计 / 到期动作（作业入口）声明与 handler。"""

from pathlib import Path

import yaml

import meta.services.absence_batch_ops_service as batch
from meta.core.action_runtime_loader import load_declarations

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'


def _declarations():
    return {decl.action_ref: decl for decl in load_declarations()}


def _runtime_action_names(schema_file):
    data = yaml.safe_load((SCHEMA_DIR / schema_file).read_text(encoding='utf-8'))
    actions = ((data.get('detail') or {}).get('actions') or [])
    return {str(item.get('action') or item.get('action_ref')) for item in actions}


def test_run_all_declared_backend_only():
    decl = _declarations()['absence_accrual_rule.run_all']
    assert decl.handler_ref == (
        'meta.services.absence_batch_ops_service:accrual_run_all_handler')
    assert decl.kwargs.get('permission_required') == 'absence_accrual_rule:run'
    assert decl.kwargs.get('visibility') == 'backend'
    assert decl.kwargs.get('idempotent') is True
    # 作业入口不进入单据按钮
    assert 'run_all' not in _runtime_action_names('absence_accrual_rule.yaml')


def test_expire_all_declared_backend_only():
    decl = _declarations()['absence_plan.expire_all']
    assert decl.handler_ref == (
        'meta.services.absence_batch_ops_service:accrual_expire_all_handler')
    assert decl.kwargs.get('permission_required') == 'absence_plan:expire'
    assert decl.kwargs.get('visibility') == 'backend'
    assert 'expire_all' not in _runtime_action_names('absence_plan.yaml')


def test_run_all_handler_uses_full_scope(monkeypatch):
    monkeypatch.setattr(batch, '_tenant_id', lambda: 9)
    monkeypatch.setattr(batch, '_run_in_transaction', lambda work: work('DS'))
    captured = {}

    def fake_run(ds, tenant_id, as_of_date=None):
        captured['args'] = (ds, tenant_id, as_of_date)
        return {'granted_count': 2, 'skipped_count': 1, 'granted': [],
                'skipped': [], 'unsupported': []}

    monkeypatch.setattr(batch, 'run_accrual', fake_run)

    receipt = batch.accrual_run_all_handler({'as_of_date': '2026-12-01'})

    assert receipt['success'] is True
    assert captured['args'] == ('DS', 9, '2026-12-01')
    assert '发放 2 条' in receipt['message']


def test_run_all_handler_reports_unsupported_basis(monkeypatch):
    monkeypatch.setattr(batch, '_tenant_id', lambda: 9)
    monkeypatch.setattr(batch, '_run_in_transaction', lambda work: work('DS'))
    monkeypatch.setattr(batch, 'run_accrual', lambda *a, **kw: {
        'granted_count': 0,
        'skipped_count': 1,
        'granted': [],
        'skipped': [{'rule_id': 3, 'reason': 'UNSUPPORTED_BASIS'}],
        'unsupported': [{'rule_id': 3, 'basis': 'ATTENDANCE'}],
    })

    receipt = batch.accrual_run_all_handler({})

    assert receipt['success'] is True
    assert '未在 spec 定义口径' in receipt['message']
    assert 'ATTENDANCE' in receipt['message']


def test_expire_all_handler_and_failure_envelope(monkeypatch):
    monkeypatch.setattr(batch, '_tenant_id', lambda: 9)
    monkeypatch.setattr(batch, '_run_in_transaction', lambda work: work('DS'))
    monkeypatch.setattr(batch, 'expire_ledger', lambda *a, **kw: {
        'expired_count': 3, 'expired': []})

    receipt = batch.accrual_expire_all_handler({})
    assert receipt['success'] is True
    assert '过期 3 条' in receipt['message']

    def boom(*args, **kwargs):
        raise RuntimeError('db down')

    monkeypatch.setattr(batch, 'expire_ledger', boom)
    failed = batch.accrual_expire_all_handler({})
    assert failed['success'] is False
    assert failed['code'] == 'ABSENCE_OPS_FAILED'