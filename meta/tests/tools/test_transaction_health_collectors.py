# ALLOW_SQLITE_SYNTAX: 批227 双后端化：交易健康 collector 直连 SQLite 文件，PG 下模块级 skip
# ALLOW_RAW_SQL: 批227 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
# ALLOW_RAW_SQL: 领域 collector 测试使用临时 SQLite 夹具
# -*- coding: utf-8 -*-
"""T-9 / spec §5.1 领域 collector 插件测试（tenant 下沉、migration_pending、unknown domain）。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3
from pathlib import Path

from meta.tools import transaction_health as health
from meta.transaction import config as tcfg

import pytest
from meta.tests import test_db_support as _b227_tds

pytestmark = pytest.mark.skipif(
    _b227_tds.current_backend() != 'sqlite',
    reason='批227: 交易健康 collector 直连 SQLite 文件，PG 下模块级 skip')

MANIFEST_REL = 'meta/config/transaction_health_collectors.yaml'


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _setup(root: Path, manifest: str = '') -> None:
    _write(root / tcfg.CONFIG_REL, '''
version: 1
scope:
  categories: [business_document, business_document_line, transactional, relationship, fact]
  state_machine_categories: [business_document]
  status_field_patterns: ["status", "state", "*_status"]
declarations: {}
core_flows:
  - id: demo_flow
    objects: [doc_a]
domain_lint: {enabled: []}
''')
    _write(root / tcfg.BASELINE_REL,
           'version: 1\nbaselines: {TBG-01: [], TBG-02: [], TBG-03: [], TBG-05: []}\n')
    _write(root / 'meta/schemas/doc_a.yaml', '''id: doc_a
table_name: doc_a
semantics: {category: business_document}
fields:
  - {id: id}
  - {id: status}
''')
    if manifest:
        _write(root / MANIFEST_REL, manifest)


def _db(path: Path, script: str) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(script)
    conn.commit()
    conn.close()


BASE_MANIFEST = '''
version: 1
collectors:
  - id: TINV-H01
    domain: inventory
    table: inventory_balance
    object: inventory_balance
    severity: WARN
    columns: [qty_on_hand]
    sql: "SELECT COUNT(*) AS violations FROM inventory_balance WHERE ({tenant_predicate}) AND qty_on_hand < 0"
    fix_hint: "核对负结存"
  - id: TQL-H01
    domain: quality
    table: inspections
    object: inspection
    severity: WARN
    columns: [status, accepted_qty]
    sql: "SELECT COUNT(*) AS violations FROM inspections WHERE ({tenant_predicate}) AND status = 'accepted' AND accepted_qty IS NULL"
    fix_hint: "核对检验快照"
  - id: TFIN-H01
    domain: finance
    table: vendor_invoices
    object: vendor_invoice
    severity: WARN
    columns: [status, posting_date]
    sql: "SELECT COUNT(*) AS violations FROM vendor_invoices WHERE ({tenant_predicate}) AND status = 'posted' AND posting_date IS NULL"
    fix_hint: "核对过账日期"
'''


def _seed_db(path: Path) -> None:
    _db(path, '''
CREATE TABLE doc_a (id INTEGER, status TEXT);
INSERT INTO doc_a VALUES (1, 'open');
CREATE TABLE inventory_balance (id INTEGER, tenant_id INTEGER, qty_on_hand INTEGER);
INSERT INTO inventory_balance VALUES (1, 1, -5), (2, 2, 10);
CREATE TABLE inspections (id INTEGER, tenant_id INTEGER, status TEXT, accepted_qty INTEGER);
INSERT INTO inspections VALUES (1, 1, 'accepted', NULL), (2, 2, 'accepted', 3);
CREATE TABLE vendor_invoices (id INTEGER, tenant_id INTEGER, status TEXT, posting_date TEXT);
INSERT INTO vendor_invoices VALUES (1, 1, 'posted', NULL), (2, 2, 'posted', '2026-12-21');
''')


def test_domain_collectors_tenant_scoped_advisory_warn(tmp_path):
    _setup(tmp_path, BASE_MANIFEST)
    db = tmp_path / 'c.db'
    _seed_db(db)
    r1 = health.collect_health(tmp_path, db, tenant=1)
    assert r1['ok'] is True  # advisory WARN 不阻断
    ids = {i['rule_id'] for i in r1['issues']}
    assert {'TINV-H01', 'TQL-H01', 'TFIN-H01'} <= ids
    trt06 = [i for i in r1['issues'] if i['rule_id'] == 'TFIN-H01'][0]
    assert trt06['check_id'] == 'TRT-06' and trt06['fix_hint']
    assert trt06['severity'] == 'WARN'
    assert r1['summary']['domain_collectors'] == 3
    r2 = health.collect_health(tmp_path, db, tenant=2)
    assert r2['ok'] is True
    assert not any(i['rule_id'] in ('TINV-H01', 'TQL-H01', 'TFIN-H01')
                   for i in r2['issues'])
    assert all(c['violations'] == 0 for c in r2['domain_collectors'])


def test_domain_collector_missing_table_migration_pending(tmp_path):
    manifest = '''version: 1
collectors:
  - id: TINV-H02
    domain: inventory
    table: missing_ledger_table
    object: missing_ledger
    severity: WARN
    sql: "SELECT COUNT(*) AS violations FROM missing_ledger_table WHERE ({tenant_predicate}) AND qty < 0"
    fix_hint: "执行待迁移"
'''
    _setup(tmp_path, manifest)
    _write(tmp_path / 'meta/migrations/v671__create_missing_ledger.py',
           "SQL = 'CREATE TABLE missing_ledger_table (id INTEGER)'\n")
    db = tmp_path / 'c.db'
    _seed_db(db)
    report = health.collect_health(tmp_path, db, tenant=1)
    assert report['ok'] is True
    item = report['domain_collectors'][0]
    assert item['status'] == 'migration_pending'
    issue = [i for i in report['issues'] if i['rule_id'] == 'TINV-H02'][0]
    assert issue['reason'] == 'migration_pending' and issue['severity'] == 'WARN'


def test_domain_collector_missing_column_is_column_pending_warn_not_error(tmp_path):
    manifest = '''version: 1
collectors:
  - id: TQL-H02
    domain: quality
    table: inspections
    object: inspection
    severity: WARN
    columns: [status, accepted_qty, not_exist_col]
    sql: "SELECT COUNT(*) AS violations FROM inspections WHERE ({tenant_predicate}) AND accepted_qty < 0"
    fix_hint: "先修复缺列"
'''
    _setup(tmp_path, manifest)
    db = tmp_path / 'c.db'
    _seed_db(db)
    report = health.collect_health(tmp_path, db, tenant=1)
    assert report['ok'] is True
    item = report['domain_collectors'][0]
    assert item['status'] == 'column_pending'
    assert item['missing_columns'] == ['not_exist_col']
    issue = [i for i in report['issues'] if i['rule_id'] == 'TQL-H02'][0]
    assert issue['severity'] == 'WARN' and issue['reason'] == 'column_missing'


def test_domain_collector_unknown_domain_is_unsupported_error(tmp_path):
    manifest = '''version: 1
collectors:
  - id: TALIEN-H01
    domain: alien_domain
    table: doc_a
    object: doc_a
    severity: WARN
    sql: "SELECT COUNT(*) AS violations FROM doc_a WHERE ({tenant_predicate})"
    fix_hint: "删除未知 domain collector"
'''
    _setup(tmp_path, manifest)
    db = tmp_path / 'c.db'
    _seed_db(db)
    report = health.collect_health(tmp_path, db, tenant=1)
    assert report['ok'] is False
    issue = [i for i in report['issues'] if i['rule_id'] == 'TRT-06'][0]
    assert issue['severity'] == 'ERROR'
    assert issue['reason'] == 'unsupported_domain'
