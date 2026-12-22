# -*- coding: utf-8 -*-
"""采购合同迁移验收：v289（释放规则）+ v288（类型 / 编号 / 控制参数种子）

依据: docs/specs/spec-purchase-contract-object-model-2026-11-16.md
      §6.1 doc_flow_rule 定义 / §4 编号与类型骨架 / §8 控制参数

口径: 全部用 tmp_path 下的真实 SQLite 文件库执行迁移（不触碰业务库），
      逐列断言 + 二次执行幂等 + rollback 清理。
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.doc_flow_schema import POOL_PURCHASE_CONTRACT
from meta.migrations import v215__doc_flow_stage2_rules as v215
from meta.migrations import v288__purchase_contract_type_seed as v288
from meta.migrations import v289__purchase_contract_doc_flow_rule as v289

NUMBER_SEQUENCES_DDL = """
CREATE TABLE IF NOT EXISTS number_sequences (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT,
    description TEXT,
    created_at TEXT
)
"""

TYPE_DEFINITIONS_DDL = """
CREATE TABLE IF NOT EXISTS type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    line_category TEXT,
    delivery_relevant INTEGER,
    default_type_id INTEGER,
    number_sequence_id INTEGER,
    status TEXT,
    description TEXT,
    created_at TEXT
)
"""

LINE_TYPE_ASSIGNMENTS_DDL = """
CREATE TABLE IF NOT EXISTS line_type_assignments (
    id INTEGER PRIMARY KEY,
    document_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER,
    line_type_id INTEGER,
    status TEXT,
    created_at TEXT
)
"""

CONTROL_PARAMETER_DEFS_DDL = """
CREATE TABLE IF NOT EXISTS control_parameter_defs (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    domain TEXT,
    value_type TEXT,
    target_bo TEXT,
    default_value TEXT,
    description TEXT,
    status TEXT,
    created_at TEXT
)
"""


def _connect(path):
    return sqlite3.connect(str(path))


def _db_with_rule_table(tmp_path):
    path = tmp_path / 'purchase_contract.db'
    conn = _connect(path)
    try:
        conn.execute(v215.RULE_TABLE_DDL)
        conn.commit()
    finally:
        conn.close()
    return path


def _seed_tables(path):
    conn = _connect(path)
    try:
        for ddl in (NUMBER_SEQUENCES_DDL, TYPE_DEFINITIONS_DDL,
                    LINE_TYPE_ASSIGNMENTS_DDL, CONTROL_PARAMETER_DEFS_DDL):
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()


def test_pool_constant():
    assert POOL_PURCHASE_CONTRACT == 'purchase_contract'


# ---------------- v289 ----------------

def test_v289_rule_columns_values_and_idempotency(tmp_path):
    path = _db_with_rule_table(tmp_path)
    assert v289.migrate(path) is True
    assert v289.verify(path) is True

    conn = _connect(path)
    try:
        row = conn.execute(
            'SELECT rule_id, source_bo, target_bo, source_qty_field, '
            'target_qty_field, pool, status, field_map, copied_fields, '
            'split_key, target_line_bo, head_fk_field, display_fields, '
            'created_at, updated_at FROM doc_flow_rule WHERE rule_id = ?',
            [v289.RULE_ID]).fetchone()
    finally:
        conn.close()
    assert row is not None
    assert len(row) == 15
    assert row[0] == 'purchase_contract_line_release'
    assert row[1] == 'purchase_contract_line'
    assert row[2] == 'purchase_order_line'
    assert row[3] == 'contract_qty'
    assert row[4] == 'qty'
    assert row[5] == 'purchase_contract'
    assert row[6] == 'active'
    assert row[7] == '{}'
    assert row[8] == '[]'
    assert row[9] == '[]'
    assert row[10] == ''
    assert row[11] == 'order_id'
    assert row[12] == '["line_no"]'
    assert row[13]
    assert row[14]

    # 二次执行：ON CONFLICT DO UPDATE 幂等（仍单行、配置不漂移）
    assert v289.migrate(path) is True
    assert v289.verify(path) is True
    conn = _connect(path)
    try:
        count = conn.execute(
            'SELECT COUNT(*) FROM doc_flow_rule WHERE rule_id = ?',
            [v289.RULE_ID]).fetchone()[0]
    finally:
        conn.close()
    assert count == 1

    # rollback：规则消失，verify 变 False
    assert v289.rollback(path) is True
    conn = _connect(path)
    try:
        remaining = conn.execute(
            'SELECT COUNT(*) FROM doc_flow_rule WHERE rule_id = ?',
            [v289.RULE_ID]).fetchone()[0]
    finally:
        conn.close()
    assert remaining == 0
    assert v289.verify(path) is False


def test_v289_skips_when_rule_table_missing(tmp_path):
    path = tmp_path / 'empty.db'
    _connect(path).close()
    assert v289.migrate(path) is True      # 表缺失 → SKIP 不阻断迁移链
    assert v289.verify(path) is False


# ---------------- v288 ----------------

def _rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def test_v288_seeds_and_idempotency(tmp_path):
    path = tmp_path / 'purchase_contract_seed.db'
    _connect(path).close()
    _seed_tables(path)

    assert v288.migrate(path) is True
    assert v288.verify(path) is True

    conn = _connect(path)
    try:
        seq = _rows(conn,
                    'SELECT id, name, pattern, date_field, start_value, '
                    'on_exhaust, status FROM number_sequences WHERE code = ?',
                    ['PC'])
        assert len(seq) == 1
        seq_id = seq[0][0]
        assert seq[0][1] == '采购合同编号'
        assert seq[0][2] == 'PC-{DATE:yyyymm}-{SEQ:5}'
        assert seq[0][3] == 'contract_date'
        assert int(seq[0][4]) == 1
        assert seq[0][5] == 'error'
        assert seq[0][6] == 'active'

        types = _rows(
            conn,
            'SELECT id, code, level, document_category, line_category, '
            'delivery_relevant, default_type_id, number_sequence_id, status '
            'FROM type_definitions WHERE scope_bo = ? ORDER BY code',
            ['purchase_contract'])
        assert [t[1] for t in types] == ['PC', 'PCL_STD', 'PCL_SVC']
        by_code = {t[1]: t for t in types}
        header = by_code['PC']
        assert header[2] == 'header'
        assert header[3] == 'standard'
        assert header[8] == 'active'
        assert int(header[6]) == int(by_code['PCL_STD'][0])
        assert int(header[7]) == int(seq_id)

        std = by_code['PCL_STD']
        assert std[2] == 'line'
        assert std[4] == 'material'
        assert int(std[5]) == 1
        assert std[8] == 'active'
        svc = by_code['PCL_SVC']
        assert svc[2] == 'line'
        assert svc[4] == 'service'
        assert int(svc[5]) == 0
        assert svc[8] == 'active'

        assignments = _rows(
            conn,
            'SELECT document_type_id, item_group_id, specificity_rank, '
            'line_type_id, status FROM line_type_assignments')
        assert len(assignments) == 1
        assert int(assignments[0][0]) == int(header[0])
        assert assignments[0][1] is None
        assert int(assignments[0][2]) == 100
        assert int(assignments[0][3]) == int(std[0])
        assert assignments[0][4] == 'active'

        params = _rows(
            conn,
            'SELECT code, domain, value_type, target_bo, default_value, status '
            'FROM control_parameter_defs ORDER BY code')
        assert [p[0] for p in params] == ['pc_approval_threshold',
                                          'pc_over_release_mode']
        threshold, mode = params
        assert threshold[1] == 'procurement'
        assert threshold[2] == 'decimal'
        assert threshold[3] == 'purchase_contract'
        assert threshold[4] == '0'
        assert threshold[5] == 'active'
        assert mode[2] == 'enum'
        assert mode[4] == 'warn'
        assert mode[5] == 'active'
    finally:
        conn.close()

    # 二次执行：全部 SKIP，不产生重复行
    assert v288.migrate(path) is True
    assert v288.verify(path) is True
    conn = _connect(path)
    try:
        assert _rows(conn, 'SELECT COUNT(*) FROM number_sequences')[0][0] == 1
        assert _rows(conn, 'SELECT COUNT(*) FROM type_definitions')[0][0] == 3
        assert _rows(
            conn, 'SELECT COUNT(*) FROM line_type_assignments')[0][0] == 1
        assert _rows(
            conn, 'SELECT COUNT(*) FROM control_parameter_defs')[0][0] == 2
    finally:
        conn.close()

    # rollback：参数 / assignment / 编号清除，类型行保留
    assert v288.rollback(path) is True
    conn = _connect(path)
    try:
        assert _rows(conn, 'SELECT COUNT(*) FROM number_sequences')[0][0] == 0
        assert _rows(
            conn, 'SELECT COUNT(*) FROM line_type_assignments')[0][0] == 0
        assert _rows(
            conn, 'SELECT COUNT(*) FROM control_parameter_defs')[0][0] == 0
        assert _rows(conn, 'SELECT COUNT(*) FROM type_definitions')[0][0] == 3
    finally:
        conn.close()


def test_v288_skips_when_tables_missing(tmp_path):
    path = tmp_path / 'empty_seed.db'
    _connect(path).close()
    assert v288.migrate(path) is True      # 表缺失 → SKIP
    assert v288.verify(path) is True       # 无表则不校验，视为通过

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
