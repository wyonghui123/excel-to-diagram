# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 临时夹具验证初始化种子校验与幂等应用
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 分支保留 :memory:
"""L23 23.8/23.9：质量门禁初始化种子校验/请求确认/幂等应用测试。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from meta.tools import quality_gate_seed as seed

REPO_ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = REPO_ROOT / 'meta' / 'config' / 'quality_gate_seed.template.yaml'

pytestmark = pytest.mark.unit


def _new_conn(tmp_path: Path):
    """每例独立连接：PG 隔离 schema / SQLite 内存库。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests.test_db_support import new_compat_conn
        conn = new_compat_conn('seed.db', tmp_path=tmp_path)
    else:
        conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    return conn


def _create_tables(conn, *, skip=()):
    ddl = {
        'category': 'code TEXT, name TEXT',
        'site': 'code TEXT, name TEXT',
        'supplier_qualification': (
            'relation_id INTEGER, category_id INTEGER, org_id INTEGER, '
            'site_id INTEGER, decision TEXT, status TEXT, valid_from TEXT, '
            'valid_to TEXT, conditions TEXT, next_review_at TEXT, '
            'evidence_ref TEXT'),
        'party_relations': 'role TEXT, party1_id INTEGER, party2_id INTEGER',
        'equipment': (
            'equipment_no TEXT, equipment_name TEXT, equipment_kind TEXT, '
            'status TEXT'),
        'equipment_calibration_specs': (
            'spec_no TEXT, equipment_id INTEGER, equipment_kind TEXT, '
            'cycle_value INTEGER, cycle_unit TEXT, first_due_days INTEGER, '
            'standard_ref TEXT, method TEXT, tolerance TEXT, '
            'is_required INTEGER, status TEXT, note TEXT'),
        'equipment_calibrations': (
            'calibration_no TEXT, equipment_id INTEGER, '
            'calibration_spec_id INTEGER, calibrated_at TEXT, '
            'next_due_at TEXT, result TEXT, certificate_no TEXT, agency TEXT, '
            'standard_ref TEXT, method TEXT, performed_by TEXT, '
            'environment TEXT, status TEXT, evidence_ref TEXT, note TEXT'),
    }
    for table, cols in ddl.items():
        if table not in skip:
            conn.execute('CREATE TABLE "%s" (%s)' % (table, cols))
    conn.commit()


def _confirmed_manifest(tmp_path: Path) -> Path:
    text = TEMPLATE.read_text(encoding='utf-8').replace(
        'status: draft', 'status: confirmed')
    path = tmp_path / 'seed_confirmed.yaml'
    path.write_text(text, encoding='utf-8')
    return path


def test_template_dry_run_valid_and_apply_requires_confirmed(tmp_path):
    conn = _new_conn(tmp_path)
    _create_tables(conn)
    template_result = seed.run_seed(
        str(TEMPLATE), apply=False, conn=conn)
    assert template_result['ok'] is True
    assert template_result['status'] == 'draft'
    draft_apply = seed.run_seed(
        str(TEMPLATE), apply=True, conn=conn)
    assert draft_apply['ok'] is False
    assert any(i['rule_id'] == 'SEED-NOT-CONFIRMED'
               for i in draft_apply['issues'])
    assert draft_apply['applied'] == {}


def test_confirmed_apply_missing_tables_then_idempotent(tmp_path, capsys):
    conn = _new_conn(tmp_path)
    _create_tables(conn, skip=('category', 'site'))
    manifest = _confirmed_manifest(tmp_path)
    blocked = seed.run_seed(str(manifest), apply=True, conn=conn)
    assert blocked['ok'] is False
    assert blocked['missing_tables'] == ['category', 'site']
    assert any(i['rule_id'] == 'SEED-TABLE-MISSING'
               for i in blocked['issues'])

    conn.execute('CREATE TABLE category (code TEXT, name TEXT)')
    conn.execute('CREATE TABLE site (code TEXT, name TEXT)')
    conn.commit()
    assert seed.main(['--input', str(manifest),
                      '--apply', '--json'], conn=conn) == 0
    out = json.loads(capsys.readouterr().out)
    assert out['ok'] is True
    assert out['applied']['equipment'] == 1
    assert out['applied']['equipment_calibration_specs'] == 1
    assert out['applied']['equipment_calibrations'] == 1
    again = seed.run_seed(str(manifest), apply=True, conn=conn)
    assert again['ok'] is True
    assert all(v == 0 for v in again['applied'].values())
    counts = {
        t: conn.execute('SELECT COUNT(*) FROM %s' % t).fetchone()[0]
        for t in ('category', 'site', 'supplier_qualification',
                  'party_relations', 'equipment',
                  'equipment_calibration_specs', 'equipment_calibrations')
    }
    assert all(v == 1 for v in counts.values())


def test_validation_rejects_spec_scope_and_bad_dates(tmp_path):
    manifest = tmp_path / 'bad.yaml'
    manifest.write_text('''
schema_version: '1.0'
status: confirmed
equipment:
  - equipment_no: EQ1
    equipment_kind: INSPECTION
equipment_calibration_specs:
  - spec_no: S1
    equipment_id: 1
    equipment_kind: INSPECTION
    cycle_value: 0
    cycle_unit: month
    status: active
equipment_calibrations:
  - equipment_id: 1
    calibrated_at: '2026-01-01'
    next_due_at: '2025-12-31'
    result: unknown
    status: active
''', encoding='utf-8')
    result = seed.run_seed(str(manifest), apply=False)
    assert result['ok'] is False
    ids = {i['rule_id'] for i in result['issues']}
    assert {'SEED-SPEC-SCOPE', 'SEED-SPEC', 'SEED-CALIBRATION'} <= ids


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
