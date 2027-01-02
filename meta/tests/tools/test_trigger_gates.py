# -*- coding: utf-8 -*-
"""L23 F 23.20-23.22 trigger_gate 机器可判定记录测试。

# ALLOW_RAW_SQL: 测试用临时夹具连接构造 trigger_gate 查询夹具
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 分支保留 :memory:
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from meta.tools import trigger_gates as tg

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_conn(tmp_path, *, with_rows: bool = False):
    """每例独立连接：PG 隔离 schema / SQLite 内存库。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests.test_db_support import new_compat_conn
        conn = new_compat_conn('trigger_gates.db', tmp_path=tmp_path)
    else:
        conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript('''
CREATE TABLE package_deployments (id INTEGER PRIMARY KEY, components_json TEXT);
CREATE TABLE tenants (id INTEGER PRIMARY KEY, status TEXT);
CREATE TABLE equipment_calibrations (
    id INTEGER PRIMARY KEY, status TEXT, next_due_at TEXT);
CREATE TABLE governance_change_requests (
    id INTEGER PRIMARY KEY, status TEXT);
CREATE TABLE package_registry_artifacts (
    id INTEGER PRIMARY KEY, publisher TEXT, status TEXT);
''')
    if with_rows:
        conn.executescript('''
INSERT INTO package_deployments (id, components_json)
    VALUES (1, '{"target_key": "x"}');
INSERT INTO tenants (id, status) VALUES (1, 'active'), (2, 'active');
INSERT INTO equipment_calibrations (id, status, next_due_at)
    VALUES (1, 'active', '2000-01-01');
INSERT INTO governance_change_requests (id, status) VALUES (1, 'applied');
INSERT INTO package_registry_artifacts (id, publisher, status)
    VALUES (1, 'acme', 'active'), (2, 'globex', 'active');
''')
    conn.commit()
    return conn


def test_declaration_passes_repo_config(tmp_path):
    conn = _make_conn(tmp_path)
    report = tg.run_trigger_gates(REPO_ROOT, conn=conn)
    # 默认库不存在/空壳时不应崩溃；repo 配置声明应无 declaration issue
    assert report['config_owner'] == 'platform-governance'
    assert report['single_owner'] == 'meta/config/trigger_gates.yaml'


def test_registered_only_vs_triggered_records(tmp_path):
    conn = _make_conn(tmp_path)
    report = tg.run_trigger_gates(REPO_ROOT, conn=conn)
    assert report['ok'] is True, report['issues']
    gates = {item['gate_id']: item for item in report['gates']}
    rule = gates['TG-23.20-rule-model-m9c']
    assert rule['triggered'] is True
    assert rule['stage'] == 'triggered'
    assert rule['next_action'] == 'human_implementation_planning_required'
    assert rule['auto_implement'] is False
    assert rule['human_decision_required'] is True
    assert rule['decision_record']['decision_ref'] == 'D-01'
    assert rule['last_evaluated_at']
    assert rule['evidence_ref'].startswith('trigger_gate://')
    for gate_id in ('TG-23.20-where-used-dependency', 'TG-23.21-quality-p3',
                    'TG-23.22-governance-phase2',
                    'TG-23.22-governance-phase3'):
        gate = gates[gate_id]
        assert gate['triggered'] is False
        assert gate['next_action'] == 'register_only'
        assert gate['owner'] and gate['spec_ref']
        assert gate['condition']['predicates']
        for predicate in gate['condition']['predicates']:
            if predicate['type'] == 'sql_threshold':
                assert 'query' in predicate
                assert 'current_value' in predicate
                assert 'threshold' in predicate
                assert predicate['expression']
    assert report['summary']['auto_implement'] is False
    assert report['summary']['triggered'] >= 1


def test_thresholds_trigger_but_never_auto_implement(tmp_path):
    conn = _make_conn(tmp_path, with_rows=True)
    report = tg.run_trigger_gates(REPO_ROOT, conn=conn)
    assert report['ok'] is True, report['issues']
    gates = {item['gate_id']: item for item in report['gates']}
    for gate_id in ('TG-23.20-where-used-dependency', 'TG-23.21-quality-p3',
                    'TG-23.22-governance-phase2',
                    'TG-23.22-governance-phase3'):
        gate = gates[gate_id]
        assert gate['triggered'] is True, gate_id
        assert gate['auto_implement'] is False
        assert gate['next_action'] == 'human_approval_required'
        assert gate['human_decision_required'] is True
        assert gate['decision_record'] is None
    assert tg.main([
        '--root', str(REPO_ROOT),
        '--gate', 'TG-23.21-quality-p3', '--fail-on-trigger', '--json'],
        conn=conn) == 1


def test_record_evidence_and_config_errors(tmp_path):
    conn = _make_conn(tmp_path)
    root = tmp_path / 'root'
    (root / 'meta/config').mkdir(parents=True)
    (root / 'docs/specs').mkdir(parents=True)
    (root / 'docs/specs/spec-governance-agent-native-execution-2026-12-21.md'
     ).write_text('# spec\n', encoding='utf-8')
    (root / 'docs/adr').mkdir(parents=True)
    (root / 'docs/adr/ADR-0002-rule-package-alm-boundary.md').write_text(
        '# adr\n', encoding='utf-8')
    (root / 'docs/specs/spec-quality-master-data-2026-12-20.md').write_text(
        '# quality\n', encoding='utf-8')
    (root / 'docs/specs/spec-saas-transport-agent-governance-2026-12-20.md'
     ).write_text('# saas\n', encoding='utf-8')
    (root / 'docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md'
     ).write_text('# doc-flow\n', encoding='utf-8')
    config = (REPO_ROOT / 'meta/config/trigger_gates.yaml').read_text(
        encoding='utf-8')
    config_path = root / 'meta/config/trigger_gates.yaml'
    config_path.write_text(config, encoding='utf-8')

    report = tg.run_trigger_gates(
        root, gate_id='TG-23.20-rule-model-m9c', conn=conn,
        record=True, now='2026-12-21T00:00:00+00:00')
    assert report['ok'] is True
    evidence_rel = report['gates'][0]['evidence_ref']
    assert evidence_rel.startswith('var/trigger_gates/evidence/')
    evidence_path = root / evidence_rel
    assert evidence_path.exists()
    saved = json.loads(evidence_path.read_text(encoding='utf-8'))
    assert saved['evaluated_at'] == '2026-12-21T00:00:00+00:00'
    assert saved['gates'][0]['gate_id'] == 'TG-23.20-rule-model-m9c'

    config_path.write_text(
        config.replace('SELECT COUNT(*) FROM tenants', 'DELETE FROM tenants',
                       1), encoding='utf-8')
    bad = tg.run_trigger_gates(root, conn=conn)
    assert bad['ok'] is False
    rule_ids = {item['rule_id'] for item in bad['issues']}
    assert 'TG-SQL' in rule_ids
    assert tg.main(['--root', str(root), '--json'], conn=conn) == 1
    assert tg.main(['--root', str(root), '--gate', 'UNKNOWN']) == 2
    missing = tmp_path / 'missing'
    missing.mkdir()
    assert tg.main(['--root', str(missing), '--json']) == 2


def test_l25_s8_doc_flow_evaluation_gates_registered(tmp_path):
    """[L25 S8] 四项评估门禁仅登记（manual pending），不自动实现。"""
    conn = _make_conn(tmp_path)
    report = tg.run_trigger_gates(REPO_ROOT, conn=conn)
    assert report['ok'] is True, report['issues']
    gates = {item['gate_id']: item for item in report['gates']}
    for gate_id in (
            'TG-L25-S8-01-tail-difference',
            'TG-L25-S8-02-uom-translator',
            'TG-L25-S8-03-org-scope',
            'TG-L25-S8-04-lineage-visualization'):
        gate = gates[gate_id]
        assert gate['triggered'] is False, gate_id
        assert gate['stage'] == 'registered'
        assert gate['next_action'] == 'register_only'
        assert gate['auto_implement'] is False
        assert gate['decision_record'] is None
    assert (REPO_ROOT
            / 'docs/specs/research-doc-flow-s8-evaluation-2026-12-22.md').exists()

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
