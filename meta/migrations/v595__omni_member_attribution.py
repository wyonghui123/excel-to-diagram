"""v595 — 会员归属留痕（MP-T16）：member_attributions 事件表 + 权限增量。

依据: docs/specs/spec-member-points-and-membership-2026-12-16.md §3.9 / §8.2

内容:
  · member_attributions 表（DDL 与 meta/schemas/generated_schema.sql 逐字一致）
  · 索引：uidx_mattr_biz / idx_mattr_member_latest / idx_mattr_shop_action
    + 生成器标准索引（tenant / uid）
  · 只追加触发器（BEFORE UPDATE / DELETE 拦截，RAISE ABORT）
  · 2 组 locked 枚举种子（member_attribution_action /
    member_attribution_source_doc_type；channel 复用 channel_code，不重复种子）
  · 3 个权限码种子（member_account:resolve / member_attribution:read /
    member_attribution:create）

幂等: CREATE ... IF NOT EXISTS；枚举/权限按主键或 code 判重跳过。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    object_names as _ms_object_names,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    trigger_exists as _ms_trigger_exists,
)

TENANT_ID = 1
PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
SEED_TS = '2026-12-15 00:00:00'

TABLE_SQLS = (
    """
    CREATE TABLE IF NOT EXISTS member_attributions (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        member_id INTEGER NOT NULL,
        action VARCHAR(16) NOT NULL CHECK (action IN ('bind', 'rebind', 'release')),
        shop_id INTEGER NOT NULL,
        staff_ref VARCHAR(100),
        channel VARCHAR(32) NOT NULL DEFAULT 'global' CHECK (channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
        source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('member_register', 'pos_transaction', 'manual')),
        source_doc_id VARCHAR(64),
        reason VARCHAR(200),
        biz_key VARCHAR(128) NOT NULL,
        occurred_at DATETIME NOT NULL,
        created_at DATETIME NOT NULL,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (member_id) REFERENCES member_accounts(id),
        FOREIGN KEY (shop_id) REFERENCES locations(id)
    )
    """,
)

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_mattr_biz ON member_attributions(tenant_id, biz_key)',
    'CREATE INDEX IF NOT EXISTS idx_mattr_member_latest ON member_attributions(tenant_id, member_id, id DESC)',
    'CREATE INDEX IF NOT EXISTS idx_mattr_shop_action ON member_attributions(tenant_id, shop_id, action)',
    'CREATE INDEX IF NOT EXISTS idx_member_attributions_tenant ON member_attributions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_attributions_uid ON member_attributions(uid)',
)

APPEND_ONLY_TRIGGERS = (
    (
        'trg_member_attributions_no_update',
        """
        CREATE TRIGGER IF NOT EXISTS trg_member_attributions_no_update
        BEFORE UPDATE ON member_attributions
        BEGIN
            SELECT RAISE(ABORT, 'member_attributions is append-only');
        END
        """,
    ),
    (
        'trg_member_attributions_no_delete',
        """
        CREATE TRIGGER IF NOT EXISTS trg_member_attributions_no_delete
        BEFORE DELETE ON member_attributions
        BEGIN
            SELECT RAISE(ABORT, 'member_attributions is append-only');
        END
        """,
    ),
)

TRIGGER_NAMES = tuple(name for name, _ in APPEND_ONLY_TRIGGERS)

#: 新增 locked 枚举（YAML enum_values ↔ 本种子 ↔ DDL CHECK 三处一致）
NEW_ENUMS = (
    ('member_attribution_action', '会员归属动作', 'locked', (
        ('bind', '绑定', 'BIND'),
        ('rebind', '改绑', 'REBIND'),
        ('release', '释放', 'RELEASE'),
    )),
    ('member_attribution_source_doc_type', '会员归属来源单据类型', 'locked', (
        ('member_register', '会员注册', 'MEMBER_REGISTER'),
        ('pos_transaction', 'POS 交易', 'POS_TRANSACTION'),
        ('manual', '手工', 'MANUAL'),
    )),
)

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('member_account:resolve', '会员识别解析', 'member_account'),
    ('member_attribution:read', '查看会员归属留痕', 'member_attribution'),
    ('member_attribution:create', '追加会员归属留痕', 'member_attribution'),
)

REQUIRED_COLUMNS = {
    'member_attributions': (
        'id', 'member_id', 'action', 'shop_id', 'staff_ref', 'channel',
        'source_doc_type', 'source_doc_id', 'reason', 'biz_key',
        'occurred_at', 'created_at', 'tenant_id', 'uid'),
}

REQUIRED_INDEXES = {
    'member_attributions': (
        'uidx_mattr_biz', 'idx_mattr_member_latest', 'idx_mattr_shop_action'),
}

TABLES = tuple(REQUIRED_COLUMNS.keys())


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _column_names(conn, table):
    return _ms_table_columns(conn, table)


def _index_names(conn, table):
    return _ms_index_names(conn, table)


def _do_tables(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql.strip())
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %d 张（含 %d 条索引）'
          % (len(TABLE_SQLS), len(INDEX_SQLS)))


def _do_triggers(conn):
    for name, sql in APPEND_ONLY_TRIGGERS:
        conn.execute(sql.strip())
        print('  + TRIGGER %s' % name)


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在，跳过枚举播种')
        return
    for enum_type_id, enum_type_name, mutability, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', ?, NULL, ?, CURRENT_TIMESTAMP)"
                % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, mutability, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "CURRENT_TIMESTAMP)" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在，跳过权限播种' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    for code, name, resource_type in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = {'code': code, 'name': name, 'resource_type': resource_type,
                  'action': code.split(':', 1)[1]}
        insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                       if c in columns]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限 %s' % code)


def migrate_conn(conn):
    _do_tables(conn)
    _do_triggers(conn)
    _do_enums(conn)
    _do_permissions(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v595] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v595] 开始: 会员归属留痕（member_attributions/枚举/权限/只追加触发器）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v595] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    for table, columns in REQUIRED_COLUMNS.items():
        if not _has_table(conn, table):
            problems.append('缺表 %s' % table)
            continue
        existing = set(_column_names(conn, table))
        missing = [c for c in columns if c not in existing]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
        indexes = set(_index_names(conn, table))
        missing_indexes = [name for name in REQUIRED_INDEXES.get(table, ())
                           if name not in indexes]
        if missing_indexes:
            problems.append('%s 缺索引: %s' % (table, ', '.join(missing_indexes)))
    for name in TRIGGER_NAMES:
        if not _ms_trigger_exists(conn, name):
            problems.append('缺触发器 %s' % name)
    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, values in NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                (enum_type_id,)).fetchall()}
            expected = {value[0] for value in values}
            if codes != expected:
                problems.append('枚举 %s 值集漂移' % enum_type_id)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                % PERMISSION_TABLE, (code,)).fetchone():
                problems.append('缺权限码: %s' % code)
    if problems:
        print('[v595 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v595 verify] OK: 1 表 / 2 只追加触发器 / 2 组枚举 / 3 权限码')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    if not getattr(conn, 'is_pg_shim', False):
        for name in TRIGGER_NAMES:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
    for table in reversed(TABLES):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE,
                         (code,))
    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE enum_type_id=?'
                         % ENUM_VALUE_TABLE, (enum_type_id,))
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                         (enum_type_id,))
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v595 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v595 rollback] 已回滚 member_attributions / 触发器 / 枚举 / 权限码')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


TABLE_SQLS = _ms_ddl(TABLE_SQLS)


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
