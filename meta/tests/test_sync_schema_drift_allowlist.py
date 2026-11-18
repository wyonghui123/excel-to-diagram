# -*- coding: utf-8 -*-
"""P1：sync_schema 漂移豁免清单测试。"""

import json

import pytest

from meta.tools import sync_schema as tool

pytestmark = pytest.mark.unit


def test_load_allowlist_skips_meta_keys(tmp_path):
    path = tmp_path / 'allow.json'
    path.write_text(json.dumps({
        '_comment': '说明',
        't.a': '理由 A',
        't.b': '理由 B',
    }), encoding='utf-8')

    assert tool.load_drift_allowlist(str(path)) == {'t.a': '理由 A', 't.b': '理由 B'}


def test_load_allowlist_missing_or_broken_returns_empty(tmp_path):
    assert tool.load_drift_allowlist(str(tmp_path / 'nope.json')) == {}

    broken = tmp_path / 'broken.json'
    broken.write_text('{not json', encoding='utf-8')
    assert tool.load_drift_allowlist(str(broken)) == {}


def test_apply_allowlist_filters_typed_and_plain_items():
    report = {
        'type_mismatch': ['t.a: 期望 REAL, 实际 TEXT', 't.b: 期望 INTEGER, 实际 TEXT'],
        'missing_check': ['t.c', 't.a'],
    }
    allowlist = {'t.a': '既有问题'}

    filtered, ignored = tool.apply_drift_allowlist(report, allowlist)

    assert filtered == {
        'type_mismatch': ['t.b: 期望 INTEGER, 实际 TEXT'],
        'missing_check': ['t.c'],
    }
    assert sorted(ignored) == ['t.a', 't.a']


def test_apply_allowlist_empty_keeps_report_object():
    report = {'missing_column': ['t.x']}
    filtered, ignored = tool.apply_drift_allowlist(report, {})

    assert filtered is report
    assert ignored == []
