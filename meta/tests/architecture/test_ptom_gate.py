# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于 AST 检测，不执行任何 SQL
"""PTOM M0 门禁测试（T0-09）：正例/反例/CLI 契约。"""
import copy
import datetime as _dt
from pathlib import Path

import pytest

from meta.governance import runtime
from meta.governance.schema_index import SchemaIndex
from meta.tools import ptom_gate

_ROOT = Path(__file__).resolve().parents[3]
_M0_CHECKS = [
    'PTOM-01', 'PTOM-02', 'PTOM-03', 'PTOM-05', 'PTOM-06', 'PTOM-07',
    'PTOM-10', 'PTOM-11', 'PTOM-12', 'OC-01', 'OC-03', 'OC-04', 'OC-06',
]


def test_m0_check_set_passes():
    report = ptom_gate.run_gate(_ROOT, checks=_M0_CHECKS, strict=True)
    assert report['ok'], [
        (i.get('rule_id'), i.get('file'), i.get('message'))
        for i in report.get('issues') or []
        if i.get('severity') == 'ERROR' and not i.get('baseline_hit')
    ]
    for rule_id in _M0_CHECKS:
        assert report['checks'][rule_id]['status'] == 'pass', rule_id


def test_unknown_check_id_raises():
    with pytest.raises(ValueError):
        ptom_gate.run_gate(_ROOT, checks=['PTOM-99'])


def test_all_checks_implemented_and_full_strict_passes():
    assert set(ptom_gate.RULES) == set(ptom_gate.IMPLEMENTED)
    assert ptom_gate.DEFERRED_BATCH == {}
    report = ptom_gate.run_gate(_ROOT, strict=True)
    assert not report.get('skipped_checks')
    assert report['ok'], [
        (i.get('rule_id'), i.get('file'), i.get('field'), i.get('message'))
        for i in report.get('issues') or []
        if i.get('severity') == 'ERROR' and not i.get('baseline_hit')
    ]


def test_scan_task_derivation_detects_direct_insert(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'x.py').write_text(
        "def f(ds):\n    ds.insert('tasks', {'id': 1})\n", encoding='utf-8')
    hits = ptom_gate.scan_task_derivation(tmp_path)
    assert hits == {'x.py': {'insert'}}


def test_scan_event_writes_constant_alias(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'x.py').write_text(
        "EVENT_TABLE = MetadataResolver.table_name('task_event', 'task_events')\n\n"
        "def f(ds):\n    ds.insert(EVENT_TABLE, {'id': '1'})\n", encoding='utf-8')
    hits = ptom_gate.scan_event_direct_writes(tmp_path)
    assert hits == {'meta/services/x.py': {'task_events'}}


def test_scan_event_writes_wrapper_percent_alias(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'x.py').write_text(
        "EVENT_TABLE = MetadataResolver.table_name('task_event', 'task_events')\n\n"
        "def f(ds):\n"
        "    tenant_scoped_execute(ds, 'INSERT INTO %s (id) VALUES (?)' % EVENT_TABLE, ['1'])\n",
        encoding='utf-8')
    hits = ptom_gate.scan_event_direct_writes(tmp_path)
    assert hits == {'meta/services/x.py': {'task_events'}}


def test_ptom12_missing_config_key_flagged():
    cfg = runtime.load_yaml_file(_ROOT / 'meta' / 'config' / 'ptom_governance.yaml')
    broken = copy.deepcopy(cfg)
    broken.pop('layers', None)
    issues = ptom_gate._check_ptom12(
        _ROOT, SchemaIndex(_ROOT), broken, _dt.date.today(), False)
    assert any(i.get('field') == 'layers' for i in issues)
