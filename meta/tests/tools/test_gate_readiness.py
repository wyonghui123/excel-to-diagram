# -*- coding: utf-8 -*-
"""L23 C 23.8-23.11 质量门禁就绪检查测试（单一配置 owner + 统一 JSON/退出码）。

# ALLOW_RAW_SQL: 本测试用临时夹具连接构造门禁就绪检查的只读数据
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 分支保留 :memory:
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from meta.tools import gate_readiness as gr

REPO_ROOT = Path(__file__).resolve().parents[3]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _ready_root(tmp_path: Path) -> Path:
    root = tmp_path / 'ready'
    for rel in (
            'docs/specs/spec-governance-agent-native-execution-2026-12-21.md',
            'docs/specs/spec-quality-master-data-2026-12-20.md'):
        _write(root / rel, '# spec\n')
    _write(root / 'tools/lib/package_delivery_ops.py',
           'EVENT_ALERT_MAP = {}\n')
    _write(root / 'tools/config/deploy_topology.yaml', 'staging:\n  host: x\n')
    _write(root / 'docs/runbooks/quality-gate-enablement.md',
           '# runbook\n## 启用\n## 灰度\n## 回滚\n## 数据修复\n## 验证\n')
    _write(root / 'docs/masterdata/open-confirmations.yaml', '''
version: 1
items:
  - id: MDC-001
    status: confirmed
    decision_ref: ok
    reviewer: 质量总监 / PM
    reviewed_version: ANSI/ASQ Z1.4-2003
    reviewed_scope: 75 行基线
    review_date: "2026-12-21"
    conclusion_ref: ok
  - id: MDC-002
    status: confirmed
    decision_ref: ok
  - id: MDC-003
    status: confirmed
    decision_ref: ok
''')
    _write(root / 'meta/migrations/v001__quality_gate_params.py', '''
PARAM_DEFS = (
    ("quality.inspection.require_supplier_qualification", "n", "bool", "false", "d"),
    ("quality.inspection.qualification_check_at", "n", "string", "approve", "d"),
    ("quality.inspection.qualification_block_mode", "n", "string", "block", "d"),
    ("quality.qualification.scope_map", "n", "string", "{}", "d"),
    ("quality.inspection.require_equipment_calibration", "n", "bool", "false", "d"),
    ("quality.inspection.calibration_block_mode", "n", "string", "block", "d"),
    ("quality.inspection.calibration_gate_target", "n", "string", "instrument", "d"),
    ("quality.inspection.calibration_require_spec", "n", "bool", "true", "d"),
    ("quality.calibration.instrument_kinds", "n", "string", "INSPECTION", "d"),
)
''')
    _write(root / 'meta/config/gate_readiness.yaml',
           (REPO_ROOT / 'meta/config/gate_readiness.yaml').read_text(
               encoding='utf-8'))
    return root


def _make_conn(tmp_path):
    """每例独立连接：PG 隔离 schema / SQLite 内存库。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests.test_db_support import new_compat_conn
        conn = new_compat_conn('gate_readiness.db', tmp_path=tmp_path)
    else:
        conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    return conn


def _ready_db(conn) -> None:
    conn.executescript('''
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY, code TEXT, default_value TEXT,
    status TEXT, value_type TEXT, tenant_id INTEGER DEFAULT 0);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY, control_parameter_id INTEGER, value TEXT,
    tenant_id INTEGER DEFAULT 0);
CREATE TABLE orgs (id INTEGER PRIMARY KEY, org_type TEXT);
CREATE TABLE party_relations (
    id INTEGER PRIMARY KEY, role TEXT, party1_id INTEGER, party2_id INTEGER);
CREATE TABLE supplier_qualification (id INTEGER PRIMARY KEY, status TEXT);
CREATE TABLE equipment (id INTEGER PRIMARY KEY, equipment_kind TEXT);
CREATE TABLE equipment_calibration_specs (
    id INTEGER PRIMARY KEY, spec_no TEXT, equipment_id INTEGER,
    equipment_kind TEXT, cycle_value INTEGER, cycle_unit TEXT,
    first_due_days INTEGER, standard_ref TEXT, method TEXT, tolerance TEXT,
    is_required INTEGER, status TEXT, note TEXT);
CREATE TABLE equipment_calibrations (
    id INTEGER PRIMARY KEY, equipment_id INTEGER, status TEXT);
''')
    scope_map = json.dumps({
        'version': 'v1', 'groups': {'10': 20},
        'orgs': {'100': 200}, 'sites': {},
    })
    defs = [
        ('quality.inspection.require_supplier_qualification', 'false', 'bool'),
        ('quality.inspection.qualification_check_at', 'approve', 'string'),
        ('quality.inspection.qualification_block_mode', 'block', 'string'),
        ('quality.qualification.scope_map', scope_map, 'string'),
        ('quality.inspection.require_equipment_calibration', 'false', 'bool'),
        ('quality.inspection.calibration_block_mode', 'block', 'string'),
        ('quality.inspection.calibration_gate_target', 'instrument', 'string'),
        ('quality.inspection.calibration_require_spec', 'true', 'bool'),
        ('quality.calibration.instrument_kinds', 'INSPECTION', 'string'),
    ]
    for index, (code, default, vtype) in enumerate(defs, start=1):
        conn.execute(
            'INSERT INTO control_parameter_defs '
            '(id, code, default_value, status, value_type, tenant_id) '
            "VALUES (?, ?, ?, 'active', ?, 0)", (index, code, default, vtype))
    conn.execute("INSERT INTO orgs (id, org_type) VALUES (100, 'company')")
    conn.execute(
        'INSERT INTO party_relations (id, role, party1_id, party2_id) '
        "VALUES (1, 'vendor', 10, 20)")
    conn.execute("INSERT INTO supplier_qualification (id, status) "
                 "VALUES (1, 'active')")
    conn.execute("INSERT INTO equipment (id, equipment_kind) "
                 "VALUES (1, 'INSPECTION')")
    conn.execute(
        'INSERT INTO equipment_calibration_specs '
        '(id, spec_no, equipment_id, equipment_kind, cycle_value, cycle_unit, '
        'first_due_days, standard_ref, method, tolerance, is_required, status, note) '
        "VALUES (1, 'S1', 1, NULL, 12, 'month', 30, 'JJG', 'verification', '±1%', 1, 'active', '')")
    conn.execute(
        'INSERT INTO equipment_calibrations (id, equipment_id, status) '
        "VALUES (1, 1, 'active')")
    conn.commit()


def test_declaration_phase_passes_repo_config():
    report = gr.run_gate_readiness(REPO_ROOT, phase='declaration')
    assert report['ok'] is True, report['issues']
    assert report['config_owner'] == 'quality-platform'
    assert report['summary']['phase'] == 'declaration'


def test_declaration_rejects_second_owner_or_missing_runbook(tmp_path):
    root = _ready_root(tmp_path)
    config_path = root / 'meta/config/gate_readiness.yaml'
    text = config_path.read_text(encoding='utf-8')
    config_path.write_text(
        text.replace('single_owner: meta/config/gate_readiness.yaml',
                     'single_owner: meta/config/other.yaml'),
        encoding='utf-8')
    report = gr.run_gate_readiness(root, phase='declaration')
    assert report['ok'] is False
    assert any(item['rule_id'] == 'GATE-OWNER' for item in report['issues'])
    assert gr.main(['--phase', 'declaration', '--root', str(root),
                    '--json']) == 1
    assert gr.main(['--gate', 'unknown', '--root', str(root)]) == 2


def test_preflight_blocks_on_missing_data_and_human_signoff(tmp_path):
    conn = _make_conn(tmp_path)
    report = gr.run_gate_readiness(
        REPO_ROOT, phase='preflight', conn=conn)
    assert report['ok'] is False
    assert report['summary']['gates_blocked'] == 2
    rule_ids = {item['rule_id'] for item in report['issues']}
    assert {'GATE-DATA', 'GATE-MAPPING', 'GATE-SIGNOFF'}.issubset(rule_ids)
    assert all(item.get('fix_hint') for item in report['issues'])
    for gate in report['gates']:
        assert gate['ready'] is False
        assert gate['status'] == 'blocked'
        assert gate['human_signoff']['confirmed'] is False
        assert gate['fix_hints']


def test_preflight_ready_with_data_mapping_and_signoff(tmp_path):
    root = _ready_root(tmp_path)
    conn = _make_conn(tmp_path)
    _ready_db(conn)
    report = gr.run_gate_readiness(
        root, phase='preflight', conn=conn)
    assert report['ok'] is True, report['issues']
    assert report['summary']['gates_ready'] == 2
    for gate in report['gates']:
        assert gate['ready'] is True
        assert gate['data']['completeness'] == 1.0
        assert gate['mapping']['completeness'] == 1.0
        assert gate['rollback']['ready'] is True
        assert gate['rollback']['steps']
        assert gate['switch']['default_off'] is True
        assert gate['switch']['canary_plan']
        assert gate['decision_ref'] in ('MDC-002', 'MDC-003')
        assert gate['expires_on']
        assert gate['alerts']['reachable'] is True
        assert gate['runbook']['reachable'] is True
        assert gate['slo']['reachable'] is True
        assert gate['human_signoff']['confirmed'] is True
    out = tmp_path / 'report.json'
    assert gr.main(['--phase', 'preflight', '--root', str(root),
                    '--json', str(out)], conn=conn) == 0
    data = json.loads(out.read_text(encoding='utf-8'))
    assert data['ok'] is True
    assert data['aql_boundary']['auto_accept_reject_decision'] is False


def test_enable_canary_business_verify_rollback_drill(tmp_path):
    """23.11 演练：开启预检 → 灰度启用 → 业务校验 → 回滚关闭零回归。"""
    from meta.services import equipment_calibration_service as eq
    from meta.services import quality_qualification_service as qq

    root = _ready_root(tmp_path)
    conn = _make_conn(tmp_path)
    _ready_db(conn)
    # 统一租户 1 定义并重建取值表（含维度列，供控制参数解析命中）
    conn.execute('UPDATE control_parameter_defs SET tenant_id = 1')
    conn.executescript('''
DROP TABLE control_parameter_values;
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY, control_parameter_id INTEGER, value TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1,
    specificity_rank INTEGER DEFAULT 100, org_id INTEGER,
    document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER);
''')
    conn.commit()

    # 1) 开启前：预检就绪但门禁默认关闭（零回归基线）
    preflight = gr.run_gate_readiness(
        root, phase='preflight', conn=conn)
    assert preflight['ok'] is True
    assert qq.is_qualification_required(conn, 100) is False
    assert qq.should_check(conn, 100, 'approve') is False
    assert eq.is_calibration_required(conn, 100) is False

    # 2) 灰度启用（仅 org=100）
    conn.executescript('''
INSERT INTO control_parameter_values
    (control_parameter_id, value, tenant_id, specificity_rank, org_id)
    VALUES (1, 'true', 1, 100, 100), (2, 'both', 1, 100, 100),
           (3, 'block', 1, 100, 100), (5, 'true', 1, 100, 100),
           (6, 'block', 1, 100, 100);
''')
    conn.commit()
    assert qq.is_qualification_required(conn, 100) is True
    assert qq.should_check(conn, 100, 'approve') is True
    assert qq.should_check(conn, 100, 'receipt') is True
    assert qq.should_check(conn, 999, 'approve') is False
    assert qq.block_mode(conn, 100) == 'block'
    assert eq.is_calibration_required(conn, 100) is True
    assert eq.is_calibration_required(conn, 101) is False
    assert eq.block_mode(conn, 100) == 'block'

    # 3) 回滚关闭：恢复默认关闭且行为零回归
    conn.execute('DELETE FROM control_parameter_values')
    conn.commit()
    assert qq.is_qualification_required(conn, 100) is False
    assert qq.should_check(conn, 100, 'approve') is False
    assert eq.is_calibration_required(conn, 100) is False
    after = gr.run_gate_readiness(
        root, phase='preflight', conn=conn)
    assert after['ok'] is True
    for gate in after['gates']:
        assert gate['switch']['default_off'] is True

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
