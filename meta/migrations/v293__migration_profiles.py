# -*- coding: utf-8 -*-
"""v293 —— 迁移对象定义表 `migration_profiles` + seed 作业定义 `migration.run`。

依据:
  docs/specs/spec-migration-platform-2026-11-18/spec.md
    §9.3.4 元数据模型驱动 / §9.3.5 数据模型 / §9.3.6 作业定义 / FR-013

约定:
  · 迁移对象定义是数据，不是代码；三轨 plan 直接读取本表；
  · 唯一索引首列 `tenant_id`（v286 约定）；
  · `migration.run` 默认 `status='inactive'`（TR-006 灰度），只人工触发，
    不建触发器；实现细节见 tasks.md M0 决策记录。

幂等: 建表 IF NOT EXISTS；索引先比对列；作业定义按 `code` 判断后插入。
"""

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v293__migration_profiles'

TABLE = 'migration_profiles'
INDEX_NAME = 'uq_migration_profiles'
INDEX_COLUMNS = ['tenant_id', 'object_type', 'profile_name', 'version']

JOB_TABLE = 'job_definitions'
JOB_CODE = 'migration.run'

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS migration_profiles (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type         VARCHAR(200) NOT NULL,
    profile_name        VARCHAR(200) NOT NULL DEFAULT 'default',
    version             INTEGER NOT NULL DEFAULT 1,
    source_structure    TEXT,
    target_structure    TEXT,
    bindings            TEXT NOT NULL,
    validation_rules    TEXT,
    dependencies        TEXT,
    idempotency_key     TEXT,
    import_mode_default VARCHAR(50) DEFAULT 'upsert',
    created_at          DATETIME NOT NULL,
    tenant_id           INTEGER NOT NULL DEFAULT 1
)
"""

CREATE_INDEX = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_migration_profiles '
    'ON migration_profiles (tenant_id, object_type, profile_name, version)'
)

#: IF-001 参数契约（job_params.sanitize_params 按 properties/required 校验）。
PARAMS_SCHEMA = {
    'type': 'object',
    'properties': {
        'kind': {'type': 'string', 'enum': ['schema', 'config', 'data']},
        'mode': {'type': 'string',
                 'enum': ['plan', 'compare', 'simulate', 'apply', 'verify',
                          'rollback']},
        'target': {'type': 'string'},
        'options': {'type': 'object'},
    },
    'required': ['kind', 'mode', 'target'],
}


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


def _do_job_definition(conn: sqlite3.Connection) -> None:
    """播种 `migration.run`（按 code 幂等；不建触发器）。"""
    if not _table_exists(conn, JOB_TABLE):
        print('  - [SKIP] 表 %s 不存在，跳过作业定义' % JOB_TABLE)
        return
    row = conn.execute(
        'SELECT 1 FROM %s WHERE code=?' % JOB_TABLE, [JOB_CODE]).fetchone()
    if row:
        print('  - [SKIP] 作业定义 %s 已存在' % JOB_CODE)
        return
    conn.execute(
        'INSERT INTO %s (code, name, description, executor_type, handler, '
        'params_schema, timeout_seconds, max_attempts, backoff_seconds, '
        'concurrency_group, record_mode, status, created_at) '
        "VALUES (?, ?, ?, 'python', ?, ?, 3600, 1, 0, 'migration', 'all', "
        "'inactive', datetime('now'))" % JOB_TABLE,
        [JOB_CODE, '统一迁移作业',
         'Schema / Config / Data 三轨统一入口（plan/apply/verify/rollback）',
         JOB_CODE,
         json.dumps(PARAMS_SCHEMA, ensure_ascii=False, sort_keys=True)])
    print('  - [NEW] 作业定义 %s (inactive)' % JOB_CODE)


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v293] SKIP: database not found: %s' % path)
        return False

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        print('[v293] 开始: migration_profiles + migration.run seed')
        _do_table(conn)
        _do_index(conn)
        _do_job_definition(conn)
        conn.commit()
        print('[v293] 完成')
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
        print('[v293 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v293 verify] FAIL: 表 %s 不存在' % TABLE)
            return False
        columns = _index_columns(conn, INDEX_NAME)
        if columns != INDEX_COLUMNS:
            print('[v293 verify] FAIL: 索引列为 %s' % columns)
            return False
        if _table_exists(conn, JOB_TABLE):
            row = conn.execute(
                'SELECT status, concurrency_group FROM %s WHERE code=?'
                % JOB_TABLE, [JOB_CODE]).fetchone()
            if not row:
                print('[v293 verify] FAIL: 缺作业定义 %s' % JOB_CODE)
                return False
            if row[0] != 'inactive' or row[1] != 'migration':
                print('[v293 verify] FAIL: 作业定义状态/并发组不符: %s' % (row,))
                return False
        return True
    finally:
        conn.close()
