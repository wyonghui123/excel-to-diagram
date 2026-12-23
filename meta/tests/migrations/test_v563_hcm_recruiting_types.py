# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v563：招聘 ATS 单头类型定义 + 编号序列挂接。"""

import sqlite3

import pytest

from meta.migrations import v563__hcm_recruiting_types as v563

DDLS = (
    """CREATE TABLE IF NOT EXISTS type_definitions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    code               TEXT    NOT NULL,
    name               TEXT    NOT NULL,
    scope_bo           TEXT    NOT NULL,
    level              TEXT    NOT NULL DEFAULT 'header',
    is_default         INTEGER NOT NULL DEFAULT 0,
    number_sequence_id INTEGER,
    document_category  TEXT    NOT NULL DEFAULT 'standard')""",
    """CREATE TABLE IF NOT EXISTS number_sequences (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    code   TEXT    NOT NULL UNIQUE,
    status TEXT    NOT NULL DEFAULT 'active')""",
)


def _make_db(tmp_path, with_sequences=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDLS:
            conn.execute(ddl)
        if with_sequences:
            for _code, _name, _bo, seq in v563.TYPES:
                conn.execute("INSERT INTO number_sequences (code, status) VALUES (?, 'active')",
                             [seq])
        conn.commit()
    finally:
        conn.close()
    return db_path


def _types(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0]: row[1:] for row in conn.execute(
            'SELECT code, scope_bo, is_default, number_sequence_id '
            'FROM type_definitions')}
    finally:
        conn.close()


def test_seeds_four_header_types_and_links_sequences(tmp_path):
    db_path = _make_db(tmp_path)
    assert v563.migrate(str(db_path)) is True

    types = _types(db_path)
    assert set(types) == {code for code, _n, _b, _s in v563.TYPES}
    for code, _name, scope_bo, _seq in v563.TYPES:
        stored_bo, is_default, seq_id = types[code]
        assert stored_bo == scope_bo
        assert is_default == 1
        assert seq_id is not None
    assert v563.verify(str(db_path)) is True


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v563.migrate(str(db_path)) is True
    assert v563.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute('SELECT COUNT(*) FROM type_definitions').fetchone()[0] == len(
            v563.TYPES)
    finally:
        conn.close()
    assert v563.verify(str(db_path)) is True


def test_missing_sequence_raises(tmp_path):
    db_path = _make_db(tmp_path, with_sequences=False)
    with pytest.raises(RuntimeError) as exc:
        v563.migrate(str(db_path))
    assert '编号序列缺失' in str(exc.value)
    assert _types(db_path) == {}


def test_downgrade_removes_new_types(tmp_path):
    db_path = _make_db(tmp_path)
    assert v563.migrate(str(db_path)) is True
    assert v563.downgrade(str(db_path)) is True
    assert _types(db_path) == {}
    assert v563.verify(str(db_path)) is False


def test_verify_detects_wrong_sequence(tmp_path):
    db_path = _make_db(tmp_path)
    assert v563.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE type_definitions SET number_sequence_id=NULL "
                     "WHERE code='OF_STD'")
        conn.commit()
    finally:
        conn.close()

    assert v563.verify(str(db_path)) is False


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
