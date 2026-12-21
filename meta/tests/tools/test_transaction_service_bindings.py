# -*- coding: utf-8 -*-
"""T-8 交易快照 MG-05 绑定扩展测试（只增契约，不改业务）。"""
from __future__ import annotations

from pathlib import Path

from meta.governance import runtime
from meta.governance.schema_index import SchemaIndex
from meta.tools import masterdata_meta_gate as gate

ROOT = Path(__file__).resolve().parents[3]


def _tx_bindings():
    data = runtime.load_yaml_file(
        ROOT / 'meta/config/masterdata_service_bindings.yaml')
    bindings = [b for b in (data or {}).get('bindings') or [] if isinstance(b, dict)]
    return {str(b.get('id')): b for b in bindings
            if str(b.get('id') or '').startswith('tx.')}


def test_four_transaction_snapshot_bindings_registered_and_readonly():
    bindings = _tx_bindings()
    expected = {
        'tx.expense_claim': 'expense_claim',
        'tx.fulfillment_order_line': 'fulfillment_order_line',
        'tx.retail_transaction': 'retail_transaction',
        'tx.inventory_issue': 'inventory_issue',
    }
    assert set(bindings) == set(expected)
    idx = SchemaIndex(ROOT)
    for bid, schema_id in expected.items():
        binding = bindings[bid]
        assert binding['schema'] == schema_id
        snap = binding['snapshot']
        assert snap['schema'] == schema_id
        assert snap['readonly_always'] is True
        assert snap['write_point']
        assert snap['fields']
        rec = idx.get(schema_id)
        assert rec is not None
        for field_id in snap['fields']:
            raw_field = rec['field_map'][field_id]
            semantics = raw_field.get('semantics') or {}
            ui = raw_field.get('ui') or {}
            assert semantics.get('readonly_always') is True or ui.get('editable') is False


def test_mg05_passes_with_extended_bindings():
    report = gate.run_meta_gate(ROOT, checks=['MG-05'])
    assert report['ok'] is True
    assert not any(i.get('rule_id') == 'MG-05' for i in report.get('issues') or [])
