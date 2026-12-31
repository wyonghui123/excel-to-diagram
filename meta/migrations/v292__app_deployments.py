# -*- coding: utf-8 -*-
"""v292 —— 配置迁移唯一事实表 `app_deployments`。

依据:
  docs/specs/spec-migration-platform-2026-11-18/spec.md
    §9.3.3 单一事实源矩阵 / §9.3.5 数据模型 / FR-004

约定:
  · 一次 release 由同一 `release_id` 的多行聚合表达，不设可变汇总列；
  · "当前已部署版本" = `status='applied'` 中 `applied_at` 最大的一行；
  · 唯一索引首列 `tenant_id`（v286 约定：命名唯一索引一律租户复合键）。

幂等: 建表 IF NOT EXISTS；索引先比对列，不一致时 DROP 后重建。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v292__app_deployments'

TABLE = 'app_deployments'
INDEX_NAME = 'uq_app_deployments_version'
INDEX_COLUMNS = ['tenant_id', 'app_id', 'version', 'package_sha256', 'env']

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS app_deployments (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    release_id       VARCHAR(200) NOT NULL DEFAULT '',
    scope            TEXT,
    app_id           VARCHAR(200) NOT NULL,
    version          VARCHAR(200) NOT NULL,
    package_sha256   VARCHAR(200) NOT NULL,
    env              VARCHAR(200) NOT NULL DEFAULT 'default',
    status           VARCHAR(200) NOT NULL,
    previous_version VARCHAR(200),
    rollback_ref     VARCHAR(200),
    plan_hash        VARCHAR(200),
    applied_at       DATETIME,
    created_at       DATETIME NOT NULL,
    tenant_id        INTEGER NOT NULL DEFAULT 1
)
"""

CREATE_INDEX = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_app_deployments_version '
    'ON app_deployments (tenant_id, app_id, version, package_sha256, env)'
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [table]
    ).fetchone() is not None


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", [name]
    ).fetchone() is not None


def _index_columns(conn: sqlite3.Connection, name: str):
    if not _index_exists(conn, name):
        return None
    return [info[2] for info in conn.execute('PRAGMA index_info(%s)' % name)]


def _do_table(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, TABLE):
        print('  - [SKIP] 表 %s 已存在' % TABLE)
        return
    conn.execute(CREATE_TABLE)
    print('  - [NEW] 表 %s' % TABLE)


def _do_index(conn: sqlite3.Connection) -> None:
    columns = _index_columns(conn, INDEX_NAME)
    if columns == INDEX_COLUMNS:
        print('  - [OK] 索引 %s 已是租户复合键' % INDEX_NAME)
        return
    if columns is not None:
        conn.execute('DROP INDEX IF EXISTS %s' % INDEX_NAME)
    conn.execute(CREATE_INDEX)
    print('  - [NEW] 索引 %s → (%s)' % (INDEX_NAME, ', '.join(INDEX_COLUMNS)))


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v292] SKIP: database not found: %s' % path)
        return False

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        print('[v292] 开始: app_deployments（配置迁移唯一事实）')
        _do_table(conn)
        _do_index(conn)
        conn.commit()
        print('[v292] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


#: 部分历史迁移以 `upgrade()` 命名；保留别名便于手工调用。
upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v292 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v292 verify] FAIL: 表 %s 不存在' % TABLE)
            return False
        columns = _index_columns(conn, INDEX_NAME)
        if columns != INDEX_COLUMNS:
            print('[v292 verify] FAIL: 索引列为 %s' % columns)
            return False
        table_columns = {
            row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)}
        missing = {'release_id', 'scope', 'status', 'previous_version',
                   'rollback_ref', 'plan_hash', 'tenant_id'} - table_columns
        if missing:
            print('[v292 verify] FAIL: 缺列 %s' % sorted(missing))
            return False
        return True
    finally:
        conn.close()


def migrate_conn(conn, skip_backup=True) -> bool:
    """在既有连接上执行 v292（不 commit / 不 close）。"""
    try:
        print('[v292] 开始: app_deployments（配置迁移唯一事实）')
        _do_table(conn)
        _do_index(conn)
        print('[v292] 完成')
        return True
    except Exception:
        conn.rollback()
        raise


def verify_conn(conn) -> bool:
    """在既有连接上校验 v292（不 close）。"""
    if not _table_exists(conn, TABLE):
        print('[v292 verify] FAIL: 表 %s 不存在' % TABLE)
        return False
    columns = _index_columns(conn, INDEX_NAME)
    if columns != INDEX_COLUMNS:
        print('[v292 verify] FAIL: 索引列为 %s' % columns)
        return False
    table_columns = {
        row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)}
    missing = {'release_id', 'scope', 'status', 'previous_version',
               'rollback_ref', 'plan_hash', 'tenant_id'} - table_columns
    if missing:
        print('[v292 verify] FAIL: 缺列 %s' % sorted(missing))
        return False
    return True
