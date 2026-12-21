# -*- coding: utf-8 -*-
"""交易治理配置加载与声明校验测试（TBG spec §4.3 / §8）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from meta.transaction import config as tcfg


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def test_load_config_missing_or_invalid_root(tmp_path):
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)
    _write(tmp_path / tcfg.CONFIG_REL, 'version: 1\nscope: []\n')
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)
    _write(tmp_path / tcfg.CONFIG_REL, '''
version: 1
scope:
  categories: [business_document]
  state_machine_categories: [business_document]
  status_field_patterns: [status]
declarations: []
''')
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)


def test_load_config_normalizes_defaults(tmp_path):
    _write(tmp_path / tcfg.CONFIG_REL, '''
version: 1
scope:
  categories: [business_document]
  state_machine_categories: [business_document]
  status_field_patterns: [status]
declarations: {}
''')
    cfg = tcfg.load_config(tmp_path)
    assert cfg['categories'] == ['business_document']
    assert cfg['declarations']['audit_exemptions'] == []
    assert cfg['core_flows'] == []


def test_status_field_patterns_and_baseline_key():
    rec = {'fields': {'id', 'status', 'approval_status', 'state', 'note'},
           'filename': 'demo.yaml', 'object_id': 'demo'}
    cfg = {'status_field_patterns': ['status', 'state', '*_status']}
    assert tcfg.status_fields(rec, cfg) == ['approval_status', 'state', 'status']
    assert tcfg.baseline_key('TBG-01', rec, 'status') == \
        'TBG-01|meta/schemas/demo.yaml|demo|status'


def test_placeholder_and_date_helpers():
    assert tcfg.is_placeholder('pending-human-review') is True
    assert tcfg.is_placeholder('real-approver') is False
    assert tcfg.parse_date('2027-03-31') is not None
    assert tcfg.parse_date('bad-date') is None


def test_unknown_keys_and_bad_flow_shapes_rejected(tmp_path):
    base = '''
version: 1
scope:
  categories: [business_document]
  state_machine_categories: [business_document]
  status_field_patterns: [status]
declarations: {}
'''
    _write(tmp_path / tcfg.CONFIG_REL, base + 'unexpected: 1\n')
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)
    _write(tmp_path / tcfg.CONFIG_REL, base.replace(
        '  status_field_patterns: [status]\n',
        '  status_field_patterns: [status]\n  extra_scope_key: 1\n'))
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)
    _write(tmp_path / tcfg.CONFIG_REL, base.replace(
        'declarations: {}', 'declarations: {unknown_decl: []}'))
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)
    _write(tmp_path / tcfg.CONFIG_REL, base + 'core_flows:\n  - id: bad\n')
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)
    _write(tmp_path / tcfg.CONFIG_REL, base + 'domain_lint: {enabled: not-a-list}\n')
    with pytest.raises(tcfg.ConfigError):
        tcfg.load_config(tmp_path)
