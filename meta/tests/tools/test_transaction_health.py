# ALLOW_SQLITE_SYNTAX: 批227 双后端化：交易健康检查直连 SQLite 文件，PG 下模块级 skip
# ALLOW_RAW_SQL: 批227 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
# ALLOW_RAW_SQL: 交易健康检查测试使用临时 SQLite 夹具
# -*- coding: utf-8 -*-
"""交易运行态健康检查 TRT-01/02/03 测试（只读、migration_pending、tenant）。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3
from pathlib import Path

import pytest

from meta.governance.health import DataSourceUnavailable
from meta.tools import transaction_health as health
from meta.transaction import config as tcfg

from meta.tests import test_db_support as _b227_tds

pytestmark = pytest.mark.skipif(
    _b227_tds.current_backend() != 'sqlite',
    reason='批227: 交易健康检查直连 SQLite 文件，PG 下模块级 skip')


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _schema(name: str, fields=('id', 'status')) -> str:
    lines = [
        'id: %s' % name, 'table_name: %s' % name,
        'semantics: {category: business_document}',
        'fields:',
    ]
    lines += ['  - {id: %s}' % f for f in fields]
    lines += ['audit: {enabled: true}', 'deletion_policy: restrict',
              'ui_view_config:', '  form:', '    sections: []']
    return '\n'.join(lines) + '\n'


def _config(core_objects=('doc_a',)) -> str:
    flow = ', '.join(core_objects)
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
''' % flow


def _baseline() -> str:
    return '''
version: 1
baselines:
  TBG-01: []
  TBG-02: []
  TBG-03: []
  TBG-05: []
'''


def _setup(root: Path, schemas: dict, core_objects=('doc_a',)) -> None:
    _write(root / tcfg.CONFIG_REL, _config(core_objects))
    _write(root / tcfg.BASELINE_REL, _baseline())
    for name, text in schemas.items():
        _write(root / ('meta/schemas/%s.yaml' % name), text)


def _db(path: Path, script: str) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(script)
    conn.commit()
    conn.close()


def test_missing_db_is_explicit_error_exit2(tmp_path, capsys):
    _setup(tmp_path, {'doc_a': _schema('doc_a')})
    with pytest.raises(DataSourceUnavailable):
        health.collect_health(tmp_path, tmp_path / 'missing.db')
    rc = health.main(['--root', str(tmp_path), '--db', str(tmp_path / 'missing.db'),
                      '--json'])
    out = capsys.readouterr().out
    assert rc == 2
    assert 'db_unavailable' in out


def test_columns_and_tenant_aware_empty_flow(tmp_path):
    _setup(tmp_path, {'doc_a': _schema('doc_a', fields=('id', 'status', 'tenant_id'))})
    db = tmp_path / 'ok.db'
    _db(db, '''
CREATE TABLE doc_a (id INTEGER, status TEXT, tenant_id INTEGER);
INSERT INTO doc_a (id, status, tenant_id) VALUES (1, 'open', 2);
''')
    r1 = health.collect_health(tmp_path, db, tenant=1)
    assert r1['db']['readonly'] is True
    assert r1['evaluation_scope']['objects_in_scope'] == 1
    assert 'TRT-01' in r1['evaluation_scope']['checks']
    trt02 = [c for c in r1['collectors'] if c['id'] == 'TRT-02'][0]
    assert {'reason', 'fix_hint', 'source_path', 'issues'} <= set(trt02)
    assert r1['collectors'][1]['status'] == 'ok'
    assert r1['empty_flows'] and r1['empty_flows'][0]['id'] == 'demo_flow'
    trt03 = [i for i in r1['issues'] if i['rule_id'] == 'TRT-03']
    assert trt03 and trt03[0]['severity'] == 'WARN'
    assert r1['ok'] is True

    r2 = health.collect_health(tmp_path, db, tenant=2)
    assert r2['empty_flows'] == []
    assert r2['collectors'][2]['status'] == 'ok'

    # 缺列 -> TRT-02 ERROR
    db2 = tmp_path / 'missing_col.db'
    _db(db2, 'CREATE TABLE doc_a (id INTEGER, tenant_id INTEGER);')
    r3 = health.collect_health(tmp_path, db2, tenant=1)
    assert r3['ok'] is False
    assert any(i['rule_id'] == 'TRT-02' for i in r3['issues'])


def test_missing_table_migration_pending_vs_ghost_error(tmp_path):
    _setup(tmp_path, {'missing_doc': _schema('missing_doc')},
           core_objects=('missing_doc',))
    _write(tmp_path / 'meta/migrations/v670__create_missing.py',
           "SQL = 'CREATE TABLE missing_doc (id INTEGER, status TEXT)'\n")
    db = tmp_path / 'pending.db'
    _db(db, 'CREATE TABLE schema_migrations (version INTEGER); INSERT INTO schema_migrations VALUES (648);')
    report = health.collect_health(tmp_path, db, tenant=1)
    assert report['db']['version'] == 648
    assert report['db']['repo_version'] == 670
    assert report['db']['version_gap'] == 22
    assert report['migration_pending'][0]['object'] == 'missing_doc'
    trt01 = [i for i in report['issues'] if i['rule_id'] == 'TRT-01']
    assert trt01 and trt01[0]['severity'] == 'WARN'
    assert report['collectors'][0]['status'] == 'warn'
    assert {c['id']: c['status'] for c in report['checks']}['TRT-01'] == 'warn'
    assert report['ok'] is True

    # 表缺失且无迁移 -> ERROR，不是 skipped/PASS
    _setup(tmp_path, {'ghost_doc': _schema('ghost_doc')}, core_objects=('ghost_doc',))
    report2 = health.collect_health(tmp_path, db, tenant=1)
    assert report2['ok'] is False
    assert any(i['rule_id'] == 'TRT-01' and i['severity'] == 'ERROR'
               for i in report2['issues'])


def _parent_schema() -> str:
    return '''id: parent_doc
table_name: parent_docs
semantics: {category: business_document}
fields:
  - {id: id}
  - {id: status}
'''


def _child_schema() -> str:
    return '''id: child_doc
table_name: child_docs
parent_object: parent_doc
semantics: {category: business_document_line}
fields:
  - {id: id}
  - {id: parent_id}
  - id: status
    enum_values:
      - {value: open}
      - {value: closed}
'''


def test_trt04_orphans_error_and_trt05_status_drift_warn(tmp_path):
    _setup(tmp_path, {
        'parent_doc': _parent_schema(),
        'child_doc': _child_schema(),
    }, core_objects=('parent_doc',))
    db = tmp_path / 'orphan.db'
    _db(db, '''
CREATE TABLE parent_docs (id INTEGER, status TEXT);
CREATE TABLE child_docs (id INTEGER, parent_id INTEGER, status TEXT);
INSERT INTO parent_docs (id, status) VALUES (1, 'open');
INSERT INTO child_docs (id, parent_id, status) VALUES (1, 1, 'open');
INSERT INTO child_docs (id, parent_id, status) VALUES (2, 999, 'bogus');
''')
    report = health.collect_health(tmp_path, db, tenant=1)
    assert report['ok'] is False  # TRT-04 孤儿是 ERROR
    trt04 = [i for i in report['issues'] if i['rule_id'] == 'TRT-04']
    assert trt04 and trt04[0]['severity'] == 'ERROR'
    assert report['orphans'][0]['count'] == 1
    assert report['orphans'][0]['parent_object'] == 'parent_doc'
    trt05 = [i for i in report['issues'] if i['rule_id'] == 'TRT-05']
    assert trt05 and trt05[0]['severity'] == 'WARN'
    assert report['status_drift'][0]['unknown_values'] == ['bogus']
    assert report['summary']['orphan_count'] == 1
    assert report['summary']['status_drift_count'] == 1

    # 合法父行 + 合法枚举 -> 无孤儿/漂移
    db2 = tmp_path / 'clean.db'
    _db(db2, '''
CREATE TABLE parent_docs (id INTEGER, status TEXT);
CREATE TABLE child_docs (id INTEGER, parent_id INTEGER, status TEXT);
INSERT INTO parent_docs (id, status) VALUES (1, 'open');
INSERT INTO child_docs (id, parent_id, status) VALUES (1, 1, 'closed');
''')
    clean = health.collect_health(tmp_path, db2, tenant=1)
    assert clean['ok'] is True
    assert clean['orphans'] == []
    assert clean['status_drift'] == []


def _rel_schema() -> str:
    return '''id: rel_child
table_name: rel_children
semantics: {category: business_document_line}
fields:
  - {id: id}
  - {id: parent_ref_id}
  - {id: status}
relations:
  - id: rel_child_to_parent
    type: reference
    target: parent_doc
    source_field: parent_ref_id
    target_field: id
'''


def test_trt04_reference_relations_in_scope(tmp_path):
    _setup(tmp_path, {
        'parent_doc': _parent_schema(),
        'rel_child': _rel_schema(),
    }, core_objects=('parent_doc',))
    db = tmp_path / 'rel.db'
    _db(db, '''
CREATE TABLE parent_docs (id INTEGER, status TEXT);
CREATE TABLE rel_children (id INTEGER, parent_ref_id INTEGER, status TEXT);
INSERT INTO parent_docs (id, status) VALUES (1, 'open');
INSERT INTO rel_children (id, parent_ref_id, status) VALUES (1, 999, 'open');
''')
    report = health.collect_health(tmp_path, db, tenant=1)
    assert report['ok'] is False
    trt04 = [i for i in report['issues'] if i['rule_id'] == 'TRT-04']
    assert trt04 and any(i['object'] == 'rel_child' for i in trt04)
    assert report['orphans'][0]['relation'] == 'rel_child_to_parent'
    assert report['orphans'][0]['parent_object'] == 'parent_doc'


def test_health_cli_exit_codes(tmp_path):
    _setup(tmp_path, {'doc_a': _schema('doc_a')})
    db = tmp_path / 'ok.db'
    _db(db, 'CREATE TABLE doc_a (id INTEGER, status TEXT);')
    assert health.main(['--root', str(tmp_path), '--db', str(db)]) == 0
    _setup(tmp_path, {'ghost_doc': _schema('ghost_doc')}, core_objects=('ghost_doc',))
    assert health.main(['--root', str(tmp_path), '--db', str(db)]) == 1
