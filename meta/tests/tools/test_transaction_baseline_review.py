# -*- coding: utf-8 -*-
"""T-7 存量基线评审台账测试（只读、63 条覆盖、不伪造审批）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_review_module():
    root = Path(__file__).resolve().parents[3]
    path = root / 'scripts' / 'transaction_baseline_review.py'
    spec = importlib.util.spec_from_file_location('transaction_baseline_review', path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


review_mod = _load_review_module()


def test_ledger_covers_all_baseline_items_without_fake_approval():
    ledger = review_mod.build_ledger()
    assert ledger['total'] == 63
    assert ledger['counts_by_rule'] == {
        'TBG-01': 21, 'TBG-02': 24, 'TBG-03': 6, 'TBG-05': 12,
    }
    assert ledger['all_pending_human_decision'] is True
    assert ledger['baseline_unchanged'] is True
    assert ledger['schema_unchanged'] is True
    for item in ledger['items']:
        assert item['decision'] == 'pending-domain-owner'
        assert item['approved_by'] == '' and item['decision_ref'] == ''
        assert item['candidate_actions']
        assert item['evidence'].get('schema_found') is True
    md = review_mod.to_markdown(ledger)
    assert 'pending-domain-owner' in md
    assert md.count('| decision=pending-domain-owner |') == 63
