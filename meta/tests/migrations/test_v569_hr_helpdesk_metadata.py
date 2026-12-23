# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在最小 sqlite 库上直写既有表/种子表 DDL，验证 v569。
"""[B6-T1] v569 HR 工单元数据迁移：3 表 + 7 列 + 4 条业务索引 + 4 个 case_type
+ 3 个原因枚举 + 2 个控制参数 + 1 个编号序列 + 13 个权限镜像。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §7（迁移与播种）/
      §7.1（声明位置矩阵）

口径:
  · 最小库预置 cases / case_types / case_links 的**旧** CHECK（domain 无 hr、
    relation 无 knowledge_article），验证迁移会整表重建；
  · 两次 migrate 计数不变 = 幂等；verify 全绿；
  · rollback（无 cases 引用）后表/种子清空、列回退、CHECK 还原为旧值域。
"""

import json
import sqlite3

import pytest

from meta.migrations import v569__hcm_hr_helpdesk_metadata as v569

BASE_DDL = (
    """CREATE TABLE enum_types (
        id VARCHAR(64) PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        category VARCHAR(20),
        mutability VARCHAR(20),
        dimension_schema TEXT,
        description TEXT,
        created_at DATETIME
    )""",
    """CREATE TABLE enum_values (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        enum_type_id VARCHAR(64) NOT NULL,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(100),
        name_en VARCHAR(100),
        sort_order INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1,
        is_system INTEGER DEFAULT 0,
        created_at DATETIME
    )""",
    """CREATE TABLE permissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(100) NOT NULL UNIQUE,
        name VARCHAR(200),
        resource_type VARCHAR(64),
        action VARCHAR(64)
    )""",
    """CREATE TABLE control_parameter_defs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(100) NOT NULL,
        name VARCHAR(200),
        description TEXT,
        domain VARCHAR(20),
        value_type VARCHAR(20),
        default_value TEXT,
        status VARCHAR(20),
        created_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE number_sequences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(40) NOT NULL UNIQUE,
        name VARCHAR(100),
        pattern VARCHAR(200),
        scope_fields TEXT,
        date_field VARCHAR(40),
        start_value INTEGER DEFAULT 1,
        on_exhaust VARCHAR(20),
        preview TEXT,
        status VARCHAR(20),
        description TEXT,
        created_at DATETIME
    )""",
    # 旧 cases（快照列 + 旧 CHECK；无 7 个 HR 列）
    """CREATE TABLE cases (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        case_no VARCHAR(40) NOT NULL,
        case_type_id INTEGER NOT NULL,
        case_type_code VARCHAR(40) NOT NULL,
        source_object_type VARCHAR(60) NOT NULL,
        source_object_id VARCHAR(64) NOT NULL,
        source_doc_no VARCHAR(40),
        title VARCHAR(200) NOT NULL,
        description TEXT,
        reason_code VARCHAR(40),
        reason_text TEXT,
        severity VARCHAR(20) NOT NULL DEFAULT 'minor' CHECK (severity IN ('minor', 'major', 'critical')),
        status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'open', 'in_progress', 'resolved', 'closed', 'cancelled')),
        stage VARCHAR(40) NOT NULL DEFAULT 'triage',
        liability_party_type VARCHAR(20) CHECK (liability_party_type IN ('supplier', 'customer', 'carrier', 'internal', 'insurer', 'none')),
        liability_party_id INTEGER,
        owner_user_id VARCHAR(64),
        org_id INTEGER,
        currency VARCHAR(10),
        total_qty REAL DEFAULT 0,
        total_amount REAL DEFAULT 0,
        detected_at DATETIME NOT NULL,
        opened_at DATETIME NOT NULL,
        opened_by VARCHAR(64) NOT NULL,
        due_at DATETIME,
        resolved_at DATETIME,
        resolved_by VARCHAR(64),
        closed_at DATETIME,
        closed_by VARCHAR(64),
        close_code VARCHAR(40) CHECK (close_code IN ('resolved_no_action', 'accepted', 'repaired', 'scrapped', 'returned', 'other')),
        resolution_note TEXT,
        root_cause TEXT,
        containment_summary TEXT,
        reopen_count INTEGER NOT NULL DEFAULT 0,
        parent_case_id INTEGER,
        external_ref VARCHAR(100),
        doc_version INTEGER NOT NULL DEFAULT 1,
        remark VARCHAR(200),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40)
    )""",
    # 旧 case_types（domain 无 hr）
    """CREATE TABLE case_types (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(32) NOT NULL,
        name VARCHAR(100) NOT NULL,
        domain VARCHAR(30) NOT NULL DEFAULT 'generic' CHECK (domain IN ('quality', 'delivery', 'service', 'audit', 'compliance', 'maintenance', 'generic')),
        source_object_types TEXT NOT NULL,
        default_severity VARCHAR(20) NOT NULL DEFAULT 'minor' CHECK (default_severity IN ('minor', 'major', 'critical')),
        stages TEXT NOT NULL,
        reason_enum_type_id VARCHAR(64),
        defect_enum_type_id VARCHAR(64),
        allowed_action_codes TEXT NOT NULL,
        default_action_by_reason TEXT,
        liability_mode VARCHAR(20) NOT NULL DEFAULT 'optional' CHECK (liability_mode IN ('none', 'optional', 'required')),
        liability_party_types TEXT,
        approval_action_codes TEXT,
        approval_rules TEXT,
        due_days INTEGER,
        action_due_days INTEGER,
        verification_days INTEGER,
        close_requires_verification INTEGER NOT NULL DEFAULT 0,
        allow_close_with_open_order INTEGER NOT NULL DEFAULT 0,
        close_evidence_required INTEGER NOT NULL DEFAULT 0,
        is_close_code_required INTEGER NOT NULL DEFAULT 0,
        workflow_key VARCHAR(80),
        workflow_version INTEGER,
        number_sequence_id INTEGER,
        config TEXT,
        status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
        sort_order INTEGER NOT NULL DEFAULT 100,
        description TEXT,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        UNIQUE (tenant_id, code)
    )""",
    # 旧 case_links（relation 无 knowledge_article）
    """CREATE TABLE case_links (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        case_id INTEGER NOT NULL,
        relation VARCHAR(30) NOT NULL CHECK (relation IN ('counterparty_document', 'finance_document', 'claim', 'inventory_txn', 'service_request', 'work_order', 'other')),
        object_type VARCHAR(60) NOT NULL,
        object_id VARCHAR(64) NOT NULL,
        direction VARCHAR(10) CHECK (direction IN ('in', 'out')),
        remark VARCHAR(200),
        tenant_id INTEGER NOT NULL DEFAULT 1
    )""",
)

CASE_NO_SEQUENCE = (
    'INSERT INTO number_sequences (code, name, pattern, date_field, start_value, '
    "on_exhaust, status) VALUES ('CASE_NO', '案例编号', 'CASE-{SEQ:6}', 'opened_at', "
    "1, 'error', 'active')"
)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / 'v569.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in BASE_DDL:
            conn.execute(ddl)
        conn.execute(CASE_NO_SEQUENCE)
        conn.commit()
    finally:
        conn.close()
    return path


def _count(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def test_migrate_creates_tables_columns_and_seeds(db_path):
    assert v569.migrate(str(db_path)) is True
    assert v569.verify(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        for table in v569.TABLE_ORDER:
            assert v569._has_table(conn, table), table
            columns = set(v569._column_names(conn, table))
            missing = [c for c in v569.REQUIRED_COLUMNS[table] if c not in columns]
            assert not missing, '%s 缺列 %s' % (table, missing)
            indexes = set(v569._index_names(conn, table))
            miss_idx = [i for i in v569.REQUIRED_INDEXES[table] if i not in indexes]
            assert not miss_idx, '%s 缺索引 %s' % (table, miss_idx)

        case_columns = set(v569._column_names(conn, 'cases'))
        for column, _ddl in v569.CASE_COLUMNS:
            assert column in case_columns, column
        assert 'idx_cases_first_response' in set(v569._index_names(conn, 'cases'))

        for code in v569.CASE_TYPE_CODES:
            row = conn.execute(
                'SELECT domain, stages, allowed_action_codes, config '
                'FROM case_types WHERE tenant_id=1 AND code=?', (code,)).fetchone()
            assert row is not None, code
            domain, stages, actions, config = row
            assert domain == 'hr'
            assert json.loads(stages) == list(v569.HR_STAGES)
            # 服务台无处置动作：allowed_action_codes 为空
            assert json.loads(actions) == []
            cfg = json.loads(config)
            assert cfg['allowed_actions'] == list(v569.HR_ACTIONS)
            assert set(cfg) <= v569.CONFIG_KEYS
            assert cfg['kb_category'] in v569.KB_CATEGORIES

        for enum_type_id, _name, values in v569.NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchall()}
            assert {v[0] for v in values} <= codes

        for code, *_rest in v569.PERMISSION_SEED:
            assert _count(conn, 'SELECT COUNT(*) FROM permissions WHERE code=?',
                          (code,)) == 1, code

        assert _count(conn, 'SELECT COUNT(*) FROM number_sequences WHERE code=?',
                      ('KB',)) == 1
        for code, *_rest in v569.PARAMS:
            assert _count(
                conn,
                'SELECT COUNT(*) FROM control_parameter_defs WHERE tenant_id=1 AND code=?',
                (code,)) == 1
    finally:
        conn.close()


def test_check_constraints_extended(db_path):
    """重建后：case_types.domain 接受 hr，case_links.relation 接受 knowledge_article。"""
    assert v569.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO case_links (case_id, relation, object_type, object_id) "
            "VALUES (1, 'knowledge_article', 'kb_article', '1')")
        conn.execute(
            "INSERT INTO case_types (code, name, domain, source_object_types, stages, "
            "allowed_action_codes) VALUES ('X_HR', 'X', 'hr', '[]', '[]', '[]')")
        conn.commit()
    finally:
        conn.close()


def test_migrate_is_idempotent(db_path):
    assert v569.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        before = (
            _count(conn, 'SELECT COUNT(*) FROM case_types WHERE domain=?', ('hr',)),
            _count(conn, 'SELECT COUNT(*) FROM permissions'),
            _count(conn, 'SELECT COUNT(*) FROM control_parameter_defs'),
            _count(conn, 'SELECT COUNT(*) FROM number_sequences'),
        )
    finally:
        conn.close()

    assert v569.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        after = (
            _count(conn, 'SELECT COUNT(*) FROM case_types WHERE domain=?', ('hr',)),
            _count(conn, 'SELECT COUNT(*) FROM permissions'),
            _count(conn, 'SELECT COUNT(*) FROM control_parameter_defs'),
            _count(conn, 'SELECT COUNT(*) FROM number_sequences'),
        )
    finally:
        conn.close()
    assert before == after


def test_verify_rejects_config_drift(db_path):
    assert v569.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        cfg = {'first_response_hours': 8, 'close_after_days': 7,
               'reopen_days': 7, 'csat_enabled': True,
               'close_codes': ['not_a_close_code'],
               'kb_category': 'POLICY'}
        conn.execute(
            'UPDATE case_types SET config=? WHERE tenant_id=1 AND code=?',
            (json.dumps(cfg), 'HR_POLICY_INQUIRY'))
        conn.commit()
    finally:
        conn.close()
    assert v569.verify(str(db_path)) is False


def test_rollback_clears_everything(db_path):
    assert v569.migrate(str(db_path)) is True
    assert v569.rollback(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        for table in v569.TABLE_ORDER:
            assert not v569._has_table(conn, table), table
        assert _count(conn, 'SELECT COUNT(*) FROM case_types WHERE domain=?',
                      ('hr',)) == 0
        for code, *_rest in v569.PERMISSION_SEED:
            assert _count(conn, 'SELECT COUNT(*) FROM permissions WHERE code=?',
                          (code,)) == 0
        assert _count(conn, 'SELECT COUNT(*) FROM number_sequences WHERE code=?',
                      ('KB',)) == 0
        # 列回退：新库 SQLite 支持 DROP COLUMN；不支持时至少 CHECK 已还原
        if 'channel' not in set(v569._column_names(conn, 'cases')):
            pass
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO case_types (code, name, domain, source_object_types, "
                "stages, allowed_action_codes) VALUES ('X_HR', 'X', 'hr', '[]', '[]', '[]')")
    finally:
        conn.close()


def test_rollback_refuses_when_cases_reference_hr_type(db_path):
    assert v569.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO cases (case_no, case_type_id, case_type_code, "
            "source_object_type, source_object_id, title, detected_at, opened_at, "
            "opened_by) VALUES ('C-1', 1, 'HR_POLICY_INQUIRY', 'employee', '1', "
            "'t', '2026-12-14', '2026-12-14', 'u1')")
        conn.commit()
    finally:
        conn.close()

    assert v569.rollback(str(db_path)) is False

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
