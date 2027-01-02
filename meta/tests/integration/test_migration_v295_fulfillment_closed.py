# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批224 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
"""[P1-4] v295 重建 purchase_order_lines 的存量库兼容性

spec-platform-metadata-completeness-2026-11-17 §6.4。

真实存量库的列可能是 ALTER TABLE 追加的（sqlite_master 的 CREATE 语句里没有）。
v295 用「旧 CREATE 语句 + 追 CHECK」重建表，若不补列会丢列甚至 INSERT 失败。
本测试按该形态造库并验证：列/数据/索引保留，且 closed 可写入。

ALLOW_RAW_SQL: 本文件是结构定义型测试，需要构造存量 DDL 与 ALTER 追加列。
"""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]

_MIGRATION = (Path(__file__).resolve().parents[2]
              / 'migrations' / 'v295__purchase_order_line_fulfillment_closed.py')

# 存量形态：老 CREATE 语句（无 contract_line_id、CHECK 无 closed）
_LEGACY_DDL = (
    'CREATE TABLE purchase_order_lines (\n'
    '  id INTEGER PRIMARY KEY AUTOINCREMENT,\n'
    '  order_id INTEGER NOT NULL,\n'
    '  line_no VARCHAR(6) NOT NULL,\n'
    '  fulfillment_status VARCHAR(20) NOT NULL DEFAULT \'open\' '
    "CHECK (fulfillment_status IN ('open', 'partially_received', 'received'))\n"
    ')'
)


def _load_migration():
    spec = importlib.util.spec_from_file_location('v295_po_line_closed', _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build_legacy_db(path):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(_LEGACY_DDL)
        conn.execute('CREATE INDEX idx_po_lines_order ON purchase_order_lines(order_id)')
        # 后续迁移追加的列（不在 CREATE 语句里）
        conn.execute('ALTER TABLE purchase_order_lines ADD COLUMN contract_line_id INTEGER')
        conn.execute(
            "INSERT INTO purchase_order_lines (order_id, line_no, contract_line_id) "
            "VALUES (1, '10', 99)")
        conn.commit()
    finally:
        conn.close()


def test_rebuild_preserves_alter_added_column_and_data(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例直接操作 SQLite 文件/连接验证 SQLite 专有契约，PG profile 驱动守卫拦截')
    db_path = tmp_path / 'legacy.db'
    _build_legacy_db(db_path)

    mod = _load_migration()
    assert mod.migrate(db_path) is True
    assert mod.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        columns = {row[1] for row in conn.execute('PRAGMA table_info(purchase_order_lines)')}
        assert 'contract_line_id' in columns
        row = conn.execute(
            'SELECT order_id, line_no, contract_line_id FROM purchase_order_lines').fetchone()
        assert row == (1, '10', 99)
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(purchase_order_lines)')}
        assert 'idx_po_lines_order' in indexes
        conn.execute(
            "INSERT INTO purchase_order_lines (order_id, line_no, fulfillment_status) "
            "VALUES (2, '20', 'closed')")
        conn.commit()
    finally:
        conn.close()


def test_rebuild_is_idempotent(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例直接操作 SQLite 文件/连接验证 SQLite 专有契约，PG profile 驱动守卫拦截')
    db_path = tmp_path / 'legacy.db'
    _build_legacy_db(db_path)

    mod = _load_migration()
    mod.migrate(db_path)
    # 第二次执行应走 SKIP 分支且不报错
    assert mod.migrate(db_path) is True
    assert mod.verify(db_path) is True


# --- P2 PG 兼容（批 67）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
