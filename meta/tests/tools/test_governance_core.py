# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批223 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
"""共享治理内核契约测试（T-00）：fail-closed、基线审批/只减不增、命名中性。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import datetime as dt
import subprocess
from pathlib import Path

import pytest

from meta.governance import runtime
from meta.governance.baseline import (
    BaselineSpec,
    baseline_growth_issues,
    baseline_meta_issues,
    load_baselines,
)
from meta.governance.health import DataSourceUnavailable, SqliteReadOnlyDataSource
from meta.governance.schema_index import SchemaIndex


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _git(root: Path, *args: str) -> str:
    outcome = subprocess.run(
        ['git', *args], cwd=str(root), capture_output=True, text=True,
        encoding='utf-8', errors='replace')
    assert outcome.returncode == 0, outcome.stderr
    return outcome.stdout


def _baseline_entry(key: str, *, approved_by: str = 'approver',
                    decision_ref: str = 'DEC-1', expires: str = '2099-01-01') -> dict:
    return {
        'key': key, 'owner': 'owner', 'reason': 'legacy',
        'expires_on': expires, 'approved_by': approved_by,
        'decision_ref': decision_ref,
    }


def test_make_issue_requires_fix_hint_and_normalizes_file():
    with pytest.raises(ValueError):
        runtime.make_issue('X-1', 'boom')
    issue = runtime.make_issue(
        'X-1', 'boom', fix_hint='fix it', source_path='meta/a.yaml',
        object='a', field='f')
    assert issue['file'] == 'meta/a.yaml'
    assert 'source_path' not in issue
    assert issue['fix_hint'] == 'fix it'


def test_build_report_strict_fails_on_skipped(tmp_path):
    skipped = runtime.skipped_check('C-1', 'not run')
    loose = runtime.build_report('tool', tmp_path, [skipped], strict=False)
    assert loose['ok'] is True
    strict = runtime.build_report('tool', tmp_path, [skipped], strict=True)
    assert strict['ok'] is False
    assert strict['strict_blocked'] is True
    assert strict['skipped_checks'] == ['C-1']
    assert runtime.report_exit_code(strict) == 1
    not_run = runtime.build_report(
        'tool', tmp_path, [runtime.not_run_check('C-2', 'crash')], strict=False)
    assert not_run['ok'] is False


def test_baseline_requires_approval_and_rejects_placeholders(tmp_path):
    spec = BaselineSpec(
        path='meta/config/test_baselines.yaml', segments=('gate',),
        owner='test-owner', spec_ref='spec', require_approval=True)
    _write(tmp_path / spec.path, '''
version: 1
gate:
  - {key: "k1", owner: o, reason: r, expires_on: "2099-01-01", approved_by: "pending-human-review", decision_ref: "TBD"}
  - {key: "k2", owner: o, reason: r, expires_on: "2099-01-01", approved_by: approver, decision_ref: DEC-1}
  - {key: "k3", owner: o, reason: r, expires_on: "2020-01-01", approved_by: approver, decision_ref: DEC-2}
''')
    baselines = load_baselines(tmp_path, spec)
    issues = baseline_meta_issues(
        baselines, spec=spec, today=dt.date(2026, 12, 21))
    messages = ' | '.join(i['message'] for i in issues)
    assert 'approved_by' in messages
    assert 'k3' in messages and '已过期' in messages
    assert all(i['fix_hint'] for i in issues)


def test_baseline_growth_rejects_new_or_expanded_entries(tmp_path):
    spec = BaselineSpec(
        path='meta/config/test_baselines.yaml', segments=('gate',),
        owner='test-owner', spec_ref='spec', require_approval=True)
    _git(tmp_path, 'init')
    _git(tmp_path, 'config', 'user.email', 'test@example.com')
    _git(tmp_path, 'config', 'user.name', 'Test')
    old = 'version: 1\ngate:\n  - {key: k1, owner: o, reason: r, expires_on: "2099-01-01", approved_by: a, decision_ref: d}\n'
    _write(tmp_path / spec.path, old)
    _git(tmp_path, 'add', '.')
    _git(tmp_path, 'commit', '-m', 'init baseline')
    # 新增 k2 -> ERROR
    new = old + '  - {key: k2, owner: o, reason: r, expires_on: "2099-01-01", approved_by: a, decision_ref: d}\n'
    _write(tmp_path / spec.path, new)
    baselines = load_baselines(tmp_path, spec)
    issues, status = baseline_growth_issues(tmp_path, spec, 'HEAD', baselines)
    assert status['status'] == 'checked'
    assert any(i['rule_id'] == 'BASELINE-GROWTH' and i['severity'] == 'ERROR' for i in issues)
    # 删除 k1 合法
    _write(tmp_path / spec.path, 'version: 1\ngate: []\n')
    baselines = load_baselines(tmp_path, spec)
    issues, _ = baseline_growth_issues(tmp_path, spec, 'HEAD', baselines)
    assert not any(i['rule_id'] == 'BASELINE-GROWTH' for i in issues)
    # 首次引入基线（base 中不存在文件）允许 bootstrap
    _write(tmp_path / spec.path, old)
    baselines = load_baselines(tmp_path, spec)
    issues, status = baseline_growth_issues(tmp_path, spec, 'HEAD~0', baselines)
    assert not issues


def test_schema_index_single_lookup_by_id_and_table(tmp_path):
    _write(tmp_path / 'meta/schemas/demo_orders.yaml', '''
id: demo_order
table_name: demo_orders
semantics:
  category: business_document
fields:
  - {id: id}
  - {id: status}
transitions:
  - {from: draft, to: done}
audit: {enabled: true}
deletion_policy: restrict
''')
    index = SchemaIndex(tmp_path)
    rec = index.get('demo_order')
    assert rec is index.get('demo_orders')
    assert rec['table'] == 'demo_orders'
    assert 'status' in rec['fields']
    assert rec['category'] == 'business_document'


def test_sqlite_readonly_datasource_rejects_writes(tmp_path):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='SqliteReadOnlyDataSource 只读契约仅 SQLite 实现，PG profile 禁止 sqlite3 连接')
    db = tmp_path / 'ro.db'
    import sqlite3
    conn = sqlite3.connect(str(db))
    conn.execute('CREATE TABLE t (id INTEGER)')
    conn.commit()
    conn.close()
    ds = SqliteReadOnlyDataSource(db)
    assert ds.table_exists('t')
    with pytest.raises(DataSourceUnavailable):
        ds.query('INSERT INTO t (id) VALUES (1)')
    with pytest.raises(DataSourceUnavailable):
        SqliteReadOnlyDataSource(tmp_path / 'missing.db').ensure_available()
