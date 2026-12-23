# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写旧版 DDL 与种子，验证加列/seed/幂等。
"""v456：task_kind_profiles 移动端字段（加列 + seed + 幂等）。"""

import sqlite3

from meta.migrations import v456__task_kind_profile_mobile_fields as v456

LEGACY_PROFILE_DDL = (
    'CREATE TABLE task_kind_profiles ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'kind VARCHAR(40) NOT NULL, label VARCHAR(50) NOT NULL,'
    'category VARCHAR(20) NOT NULL,'
    'is_warehouse_task_required INTEGER NOT NULL DEFAULT 0,'
    'transaction_profile VARCHAR(30) NOT NULL,'
    "stock_mode VARCHAR(10) NOT NULL DEFAULT 'any',"
    'allowed_doc_ref_types VARCHAR(200), allowed_group_types VARCHAR(200),'
    "result_profile VARCHAR(30) NOT NULL DEFAULT 'none',"
    "phase VARCHAR(10) NOT NULL DEFAULT 'P1',"
    'is_enabled INTEGER NOT NULL DEFAULT 1,'
    'created_at DATETIME NOT NULL,'
    'tenant_id INTEGER NOT NULL DEFAULT 1,'
    'UNIQUE (tenant_id, kind))')

SEEDS = ('wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
         'wms_count', 'wms_pack')


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(LEGACY_PROFILE_DDL)
        for kind in SEEDS:
            conn.execute(
                'INSERT INTO task_kind_profiles (kind, label, category, '
                'is_warehouse_task_required, transaction_profile, stock_mode, '
                'result_profile, phase, is_enabled, created_at, tenant_id) '
                "VALUES (?, ?, 'move', 1, 'move_pair', 'any', 'none', 'P1', 1, "
                "datetime('now'), 1)", [kind, kind])
        conn.commit()
    finally:
        conn.close()
    return db_path


def _row(db_path, kind):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            'SELECT is_mobile_enabled, mobile_profile, is_offline_allowed '
            'FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
            [kind]).fetchone()
    finally:
        conn.close()


def _columns(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {r[1] for r in conn.execute('PRAGMA table_info(task_kind_profiles)')}
    finally:
        conn.close()


def test_加列并按kind写入seed(tmp_path):
    db_path = _make_db(tmp_path)
    assert v456.migrate(db_path) is True

    assert {'is_mobile_enabled', 'mobile_profile',
            'is_offline_allowed'} <= _columns(db_path)
    for kind in v456.MOBILE_SEEDS:
        assert _row(db_path, kind) == (1, 'wms_default', 1)
    assert _row(db_path, 'wms_count') == (0, 'count_default', 1)
    assert _row(db_path, 'wms_pack') == (0, 'none', 0)
    assert v456.verify(db_path) is True


def test_重复执行幂等且终态一致(tmp_path):
    db_path = _make_db(tmp_path)
    assert v456.migrate(db_path) is True
    first = {kind: _row(db_path, kind) for kind in SEEDS}
    assert v456.migrate(db_path) is True
    second = {kind: _row(db_path, kind) for kind in SEEDS}
    assert first == second
    assert v456.verify(db_path) is True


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
