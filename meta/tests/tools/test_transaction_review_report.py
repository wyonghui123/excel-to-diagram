# ALLOW_SQLITE_SYNTAX: 批227 双后端化：交易复审报告测试直连 SQLite 文件，PG 下模块级 skip
# ALLOW_RAW_SQL: 批227 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
# ALLOW_RAW_SQL: handoff 测试使用临时 SQLite 夹具
# -*- coding: utf-8 -*-
"""交易复审/handoff 聚合测试（T-6，N-4）。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import importlib.util
import json
import sqlite3
from pathlib import Path

from meta.transaction import config as tcfg

import pytest
from meta.tests import test_db_support as _b227_tds

pytestmark = pytest.mark.skipif(
    _b227_tds.current_backend() != 'sqlite',
    reason='批227: 交易复审报告测试直连 SQLite 文件，PG 下模块级 skip')


def _load_report_module():
    root = Path(__file__).resolve().parents[3]
    path = root / 'scripts' / 'transaction_review_report.py'
    spec = importlib.util.spec_from_file_location('transaction_review_report', path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


report_mod = _load_report_module()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _schema(name: str, *, transitions: bool = True) -> str:
    lines = [
        'id: %s' % name, 'table_name: %s' % name,
        'semantics: {category: business_document}',
        'fields:', '  - {id: id}', '  - {id: status}',
    ]
    if transitions:
        lines += ['transitions:', '  - {action: finish, from: id, to: status}']
    lines += ['audit: {enabled: true}', 'deletion_policy: restrict',
              'ui_view_config:', '  form:', '    sections: []']
    return '\n'.join(lines) + '\n'


def _config(objs=('doc_a',)) -> str:
    return '''
version: 1
scope:
  categories: [business_document, business_document_line, transactional, relationship, fact]
  state_machine_categories: [business_document]
  status_field_patterns: ["status", "state", "*_status"]
declarations: {}
core_flows:
  - id: demo_flow
    objects: [%s]
domain_lint: {enabled: []}
''' % ', '.join(objs)


BASELINE = '''
version: 1
baselines:
  TBG-01: []
  TBG-02: []
  TBG-03: []
  TBG-05: []
'''


def _setup(root: Path, *, transitions: bool = True) -> None:
    _write(root / tcfg.CONFIG_REL, _config())
    _write(root / tcfg.BASELINE_REL, BASELINE)
    _write(root / 'meta/schemas/doc_a.yaml', _schema('doc_a', transitions=transitions))


def test_handoff_aggregates_gate_health_and_fix_hints(tmp_path):
    _setup(tmp_path)
    db = tmp_path / 'ok.db'
    conn = sqlite3.connect(str(db))
    conn.executescript(
        "CREATE TABLE doc_a (id INTEGER, status TEXT); INSERT INTO doc_a VALUES (1, 'open');")
    conn.commit()
    conn.close()
    report = report_mod.build_report(tmp_path, db_path=db)
    assert report['ok'] is True
    handoff = report['handoff']
    for key in ('fail_items', 'not_run', 'skipped', 'changed_objects',
                'health_summary', 'db', 'pending_exemptions', 'migration_pending',
                'empty_flows', 'next_commands', 'skipped_checks', 'health', 'gate'):
        assert key in handoff
    assert handoff['health']['status'] == 'ok'
    assert handoff['db']['readonly'] is True
    assert handoff['health_summary']['error'] == 0
    assert handoff['not_run'] == []

    # gate 失败 -> ok=false，handoff 带 fix_hint，退出码 1
    _setup(tmp_path, transitions=False)
    failed = report_mod.build_report(tmp_path, db_path=db)
    assert failed['ok'] is False
    assert any(i.get('fix_hint') for i in failed['handoff']['fail_items'])
    handoff_file = tmp_path / 'handoff.json'
    rc = report_mod.main([
        '--root', str(tmp_path), '--db', str(db), '--handoff', str(handoff_file)])
    assert rc == 1
    saved = json.loads(handoff_file.read_text(encoding='utf-8'))
    assert saved['fail_items']


def test_handoff_without_db_marks_health_not_run(tmp_path):
    _setup(tmp_path)
    report = report_mod.build_report(tmp_path, db_path=None)
    assert report['ok'] is False
    assert report['handoff']['health']['status'] == 'not_run'
    assert report['summary']['health_status'] == 'not_run'
    assert report['handoff']['not_run']
    assert report['handoff']['health_summary']['status'] == 'not_run'
    assert report['handoff']['db'] is None
