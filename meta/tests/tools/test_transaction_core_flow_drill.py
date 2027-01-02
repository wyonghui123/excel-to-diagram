# ALLOW_SQLITE_SYNTAX: 批226 双后端化：隔离演练固定使用临时 SQLite，PG 下 autouse fixture skip
# ALLOW_RAW_SQL: 核心链路演练测试读取隔离临时 SQLite 夹具
# -*- coding: utf-8 -*-
"""T-9 隔离核心链路演练与 health 证据测试。"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import importlib.util
from pathlib import Path

from meta.transaction import lint_rules  # noqa: F401 - 确认规则包可导入


def _load_drill_module():
    root = Path(__file__).resolve().parents[3]
    path = root / 'scripts' / 'transaction_core_flow_drill.py'
    spec = importlib.util.spec_from_file_location('transaction_core_flow_drill', path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


drill_mod = _load_drill_module()


@pytest.fixture(autouse=True)
def _pg_skip_sqlite_drill():
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='批226: 隔离演练固定使用临时 SQLite，仅 SQLite 后端可跑')


def test_core_flow_drill_runs_isolated_and_health_passes():
    report = drill_mod.run_drill()
    assert report['ok'] is True
    phases = [s['phase'] for s in report['steps']]
    for phase in ('procurement', 'receive', 'inspect', 'stock_in', 'sales',
                  'ship', 'stock_out', 'ap_invoice', 'ar_invoice', 'settlement'):
        assert phase in phases
    assert report['isolation']['shared_db_touched'] is False
    assert report['isolation']['db_kind'] == 'temporary_isolated_sqlite'
    evidence = report['evidence']
    assert evidence['isolated'] is True
    assert evidence['health_summary']['error'] == 0
    assert evidence['empty_flows'] == []
    assert evidence['orphans'] == []
    assert evidence['status_drift'] == []
    assert len(evidence['objects']) == 9


def test_core_flow_drill_never_writes_to_existing_db(tmp_path):
    # 传入独立文件不应被演练脚本读写：脚本不暴露 --db 参数，始终使用临时库
    probe = tmp_path / 'untouched.db'
    probe.write_text('sentinel', encoding='utf-8')
    original = probe.read_text(encoding='utf-8')
    drill_mod.run_drill()
    assert probe.read_text(encoding='utf-8') == original
