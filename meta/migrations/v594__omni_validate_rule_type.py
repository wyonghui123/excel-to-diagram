# -*- coding: utf-8 -*-
"""v594 — 全渠道规则类型 CHECK 扩展：新增 validate（预占前资格校验）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §4.6.1 / §11.2 / §11.6 M-OC-1

内容（不新增表）:
  · 重建 order_processing_rules / rule_hit_logs 的 rule_type CHECK，纳入 validate；
    保留行数据、索引、rule_hit_logs 只追加触发器；
  · enum_values(order_processing_rule_type) 幂等补种 validate；
  · migrate/migrate_conn/verify/rollback（rollback 仅撤销枚举值，CHECK 保留防丢数据）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    trigger_exists as _ms_trigger_exists,
)

TENANT_ID = 1
ENUM_TYPE_ID = 'order_processing_rule_type'

#: 与 meta/core/omni_rules_dsl.py RULE_TYPES、YAML enum_values 三处一致
ALL_RULE_TYPES = (
    'review', 'route', 'split_merge', 'gift', 'after_sale', 'redispatch',
    'settlement', 'member_earn', 'validate',
)

NEW_ENUM_VALUES = (
    ('validate', '预占前校验', 'VALIDATE'),
)

_RULE_TYPE_CHECK = 'rule_type IN (%s)' % ', '.join(
    "'%s'" % code for code in ALL_RULE_TYPES)

TABLE_DDLS = {
    'order_processing_rules': """
    CREATE TABLE IF NOT EXISTS order_processing_rules (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        rule_key VARCHAR(64) NOT NULL,
        name VARCHAR(100) NOT NULL,
        rule_type VARCHAR(24) NOT NULL CHECK (%s),
        channel VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (channel IN ('all', 'b2b', 'retail', 'ecommerce')),
        shop_id INTEGER,
        priority INTEGER NOT NULL DEFAULT 100,
        condition TEXT NOT NULL,
        action TEXT NOT NULL,
        is_stop_on_match INTEGER NOT NULL DEFAULT 0,
        valid_from DATETIME,
        valid_to DATETIME,
        is_enabled INTEGER NOT NULL DEFAULT 1,
        version INTEGER NOT NULL DEFAULT 1,
        description VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40)
    )
    """ % _RULE_TYPE_CHECK,
    'rule_hit_logs': """
    CREATE TABLE IF NOT EXISTS rule_hit_logs (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        rule_id INTEGER,
        rule_version INTEGER,
        rule_type VARCHAR(24) NOT NULL CHECK (%s),
        biz_object_type VARCHAR(32) NOT NULL,
        biz_object_id INTEGER NOT NULL,
        biz_line_id INTEGER,
        trace_key VARCHAR(128) NOT NULL,
        is_matched INTEGER NOT NULL DEFAULT 0,
        outcome VARCHAR(16) NOT NULL CHECK (outcome IN ('applied', 'fallback', 'blocked', 'skipped')),
        action_result TEXT,
        decided_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40)
    )
    """ % _RULE_TYPE_CHECK,
}

TABLES = tuple(TABLE_DDLS.keys())

TABLE_INDEX_SQLS = {
    'order_processing_rules': (
        'CREATE UNIQUE INDEX IF NOT EXISTS uidx_opr_key ON order_processing_rules(tenant_id, rule_key)',
        'CREATE INDEX IF NOT EXISTS idx_opr_match ON order_processing_rules(rule_type, channel, is_enabled, priority)',
        'CREATE INDEX IF NOT EXISTS idx_order_processing_rules_tenant ON order_processing_rules(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_order_processing_rules_uid ON order_processing_rules(uid)',
    ),
    'rule_hit_logs': (
        'CREATE UNIQUE INDEX IF NOT EXISTS uidx_rule_hit_trace ON rule_hit_logs(tenant_id, trace_key, rule_id, rule_version)',
        'CREATE INDEX IF NOT EXISTS idx_rule_hit_biz ON rule_hit_logs(biz_object_type, biz_object_id)',
        'CREATE INDEX IF NOT EXISTS idx_rule_hit_type_time ON rule_hit_logs(rule_type, decided_at)',
        'CREATE INDEX IF NOT EXISTS idx_rule_hit_logs_id ON rule_hit_logs(id)',
        'CREATE INDEX IF NOT EXISTS idx_rule_hit_logs_tenant ON rule_hit_logs(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_rule_hit_logs_uid ON rule_hit_logs(uid)',
    ),
}

#: rule_hit_logs 只追加触发器（与 v586 一致）
APPEND_ONLY_TRIGGERS = (
    (
        'trg_rule_hit_logs_no_update',
        """
        CREATE TRIGGER IF NOT EXISTS trg_rule_hit_logs_no_update
        BEFORE UPDATE ON rule_hit_logs
        BEGIN
            SELECT RAISE(ABORT, 'rule_hit_logs is append-only');
        END
        """,
    ),
    (
        'trg_rule_hit_logs_no_delete',
        """
        CREATE TRIGGER IF NOT EXISTS trg_rule_hit_logs_no_delete
        BEFORE DELETE ON rule_hit_logs
        BEGIN
            SELECT RAISE(ABORT, 'rule_hit_logs is append-only');
        END
        """,
    ),
)
TRIGGER_NAMES = tuple(name for name, _ in APPEND_ONLY_TRIGGERS)


def _has_table(conn, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table: str) -> list:
    return _ms_table_columns(conn, table)


def _table_sql(conn, table: str) -> str:
    return _ms_table_sql(conn, table)


def _rebuild_table(conn, table: str) -> bool:
    ddl = TABLE_DDLS[table]
    if not _has_table(conn, table):
        conn.execute(ddl)
        for sql in TABLE_INDEX_SQLS[table]:
            conn.execute(sql)
        if table == 'rule_hit_logs':
            for _, sql in APPEND_ONLY_TRIGGERS:
                conn.execute(sql)
        return True
    sql = _table_sql(conn, table)
    if "'validate'" in sql:
        return False
    indexes = _ms_index_sqls(conn, table)
    old = '%s_v594_old' % table
    conn.execute('DROP TABLE IF EXISTS %s' % old)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (table, old))
    conn.execute(ddl)
    new_cols = set(_columns(conn, table))
    old_cols = _columns(conn, old)
    common = [col for col in old_cols if col in new_cols]
    if common:
        cols_sql = ', '.join('"%s"' % col for col in common)
        conn.execute(
            'INSERT INTO %s (%s) SELECT %s FROM %s'
            % (table, cols_sql, cols_sql, old))
    conn.execute('DROP TABLE %s' % old)
    for index_sql in indexes:
        conn.execute(index_sql)
    for index_sql in TABLE_INDEX_SQLS[table]:
        conn.execute(index_sql)
    if table == 'rule_hit_logs':
        for _, trigger_sql in APPEND_ONLY_TRIGGERS:
            conn.execute(trigger_sql)
    return True


def _seed_enum_values(conn) -> int:
    if not (_has_table(conn, 'enum_types')
            and _has_table(conn, 'enum_values')):
        return 0
    if not conn.execute(
            'SELECT 1 FROM enum_types WHERE id=?', (ENUM_TYPE_ID,)).fetchone():
        return 0
    cols = set(_columns(conn, 'enum_values'))
    max_sort = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values '
        'WHERE enum_type_id=?', (ENUM_TYPE_ID,)).fetchone()[0]
    inserted = 0
    for code, name, name_en in NEW_ENUM_VALUES:
        if conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                (ENUM_TYPE_ID, code)).fetchone():
            continue
        max_sort += 1
        row = {
            'enum_type_id': ENUM_TYPE_ID, 'code': code, 'name': name,
            'name_en': name_en, 'sort_order': max_sort,
            'is_active': 1, 'is_system': 0,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO enum_values (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def migrate_conn(conn):
    rebuilt = {}
    for table in TABLES:
        rebuilt[table] = _rebuild_table(conn, table)
    enums = _seed_enum_values(conn)
    return {'rebuilt': rebuilt, 'enum_values': enums}


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v594] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        result = migrate_conn(conn)
        conn.commit()
        print('[v594] 规则类型 CHECK 扩展完成: %s' % result)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    for table in TABLES:
        if not _has_table(conn, table):
            problems.append('缺表 %s' % table)
            continue
        sql = _table_sql(conn, table)
        if "'validate'" not in sql:
            problems.append('%s.rule_type CHECK 缺值: validate' % table)
        if "'allocation'" in sql:
            problems.append('%s.rule_type CHECK 不应包含: allocation' % table)
        existing = set(_ms_index_names(conn, table))
        for index_sql in TABLE_INDEX_SQLS[table]:
            name = index_sql.split('EXISTS ', 1)[1].split(' ', 1)[0]
            if name not in existing:
                problems.append('%s 缺索引: %s' % (table, name))
    if _has_table(conn, 'rule_hit_logs'):
        for name in TRIGGER_NAMES:
            if not _ms_trigger_exists(conn, name):
                problems.append('rule_hit_logs 缺触发器: %s' % name)
    if _has_table(conn, 'enum_values'):
        rows = conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=?',
            (ENUM_TYPE_ID,)).fetchall()
        if rows:
            codes = {row[0] for row in rows}
            for code, _, _ in NEW_ENUM_VALUES:
                if code not in codes:
                    problems.append('enum_values(%s) 缺值: %s'
                                    % (ENUM_TYPE_ID, code))
            if 'allocation' in codes:
                problems.append('enum_values(%s) 不应包含: allocation'
                                % ENUM_TYPE_ID)
    if problems:
        print('[v594 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v594 verify] OK: 两表 rule_type 9 值（含 validate，无 allocation）')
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
    """向前兼容回滚：仅撤销 enum_values 新值，已扩展的 CHECK 保留（防丢数据）。"""
    if _has_table(conn, 'enum_values'):
        for code, _, _ in NEW_ENUM_VALUES:
            conn.execute(
                'DELETE FROM enum_values WHERE enum_type_id=? AND code=?',
                (ENUM_TYPE_ID, code))
    return True


def rollback(db_path):
    """向前兼容回滚：仅撤销 enum_values 新值，已扩展的 CHECK 保留（防丢数据）。"""
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v594 rollback] 已撤销 enum_values 新值（CHECK 扩展保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


TABLE_DDLS = _ms_ddl(TABLE_DDLS)


def migrate_pg(data_source):
    """PG 基线两表 rule_type 无 CHECK 约束，跳过 SQLite 表重建，仅补枚举种子。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    _seed_enum_values(conn)
    return True
