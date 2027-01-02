# ALLOW_SQLITE_SYNTAX: 批227 双后端化：交易 ops 检查直连 SQLite 文件，PG 下模块级 skip
# ALLOW_RAW_SQL: 批227 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
# ALLOW_RAW_SQL: 交易运维检查测试使用临时 SQLite 夹具
# -*- coding: utf-8 -*-
"""交易 ops preflight/postcheck 复用同一门禁与健康检查测试（N-5）。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3
from pathlib import Path

import pytest

from meta.tools import transaction_ops_check as ops
from meta.transaction import config as tcfg

from meta.tests import test_db_support as _b227_tds

pytestmark = pytest.mark.skipif(
    _b227_tds.current_backend() != 'sqlite',
    reason='批227: 交易 ops 检查直连 SQLite 文件，PG 下模块级 skip')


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


def _setup(root: Path, names=('doc_a',), transitions=True) -> None:
    _write(root / tcfg.CONFIG_REL, _config(names))
    _write(root / tcfg.BASELINE_REL, BASELINE)
    for name in names:
        _write(root / ('meta/schemas/%s.yaml' % name),
               _schema(name, transitions=transitions))


def _db(path: Path, script: str) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(script)
    conn.commit()
    conn.close()


def test_preflight_pass_with_data_and_postcheck(tmp_path):
    _setup(tmp_path)
    db = tmp_path / 'ok.db'
    _db(db, "CREATE TABLE doc_a (id INTEGER, status TEXT); INSERT INTO doc_a VALUES (1, 'open');")
    report = ops.run_ops_check(tmp_path, phase='preflight', db_path=db)
    assert report['ok'] is True
    assert report['gate']['ok'] is True
    post = ops.run_ops_check(tmp_path, phase='postcheck', db_path=db)
    assert post['ok'] is True
    assert post['health']['db']['readonly'] is True
    assert post['before_after']['before_available'] is True
    assert post['before_after']['delta']['error'] == 0
    assert post['before_after']['after']['health_ok'] is True


def test_preflight_blocks_migration_pending_core_table(tmp_path):
    _setup(tmp_path)
    _write(tmp_path / 'meta/migrations/v670__create_doc.py',
           "SQL = 'CREATE TABLE doc_a (id INTEGER, status TEXT)'\n")
    db = tmp_path / 'missing.db'
    _db(db, 'CREATE TABLE schema_migrations (version INTEGER); INSERT INTO schema_migrations VALUES (648);')
    report = ops.run_ops_check(tmp_path, phase='preflight', db_path=db)
    assert report['ok'] is False
    assert 'migration_pending' in report['blocked_reason']
    assert report['health']['migration_pending']
    assert report['gate']['ok'] is True
    assert ops.main(['--root', str(tmp_path), '--phase', 'preflight', '--db', str(db)]) == 1


def test_postcheck_health_missing_db_is_blocked_not_skipped_pass(tmp_path):
    _setup(tmp_path)
    report = ops.run_ops_check(tmp_path, phase='postcheck', db_path=tmp_path / 'nope.db')
    assert report['ok'] is False
    issues = [i for c in report['checks'] for i in c['issues']]
    assert any(i['rule_id'] == 'OPS-HEALTH-DB' and i['fix_hint'] for i in issues)
    assert not any(c.get('status') == 'skipped' for c in report['checks'])
    assert report['before_after']['before_available'] is False
    assert report['before_after']['note']
    assert ops.main(['--root', str(tmp_path), '--phase', 'postcheck',
                     '--db', str(tmp_path / 'nope.db')]) == 1


def test_ops_requires_db(tmp_path):
    _setup(tmp_path)
    with pytest.raises(tcfg.ConfigError):
        ops.run_ops_check(tmp_path, phase='preflight', db_path=None)
    with pytest.raises(SystemExit) as exc:
        ops.main(['--root', str(tmp_path), '--phase', 'preflight'])
    assert exc.value.code == 2
