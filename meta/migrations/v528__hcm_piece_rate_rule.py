# -*- coding: utf-8 -*-
"""v528 —— HCM 计件单价规则（piece_rate_rule / piece_rate_rule_tier + 记录快照列）。

依据:
  docs/specs/spec-hcm-piece-rate-2026-12-11.md §12.8.2（T8 规则解析 + 快照）

范围:
  1. 新表（DDL 与 meta/schemas/generated_schema.sql 同源；存量库由本迁移补齐）:
       piece_rate_rules       计件单价规则
       piece_rate_rule_tiers  计件单价阶梯
  2. 枚举字典（yaml 的 enum_values / value_help 消费者）:
       piece_rate_rule_status  DRAFT / ACTIVE / ARCHIVED
       piece_rate_tier_mode    NONE / MARGINAL
     注意：piece_rate_price_origin 已在 v526 播种，本迁移不重复。
  3. piece_rate_records 追加列（单价快照留痕，历史行按 INPUT 回填）:
       rule_id / rule_version / price_origin / rule_snapshot_json
     price_origin 带列级 CHECK（RULE / INPUT）；存量行由默认值 'INPUT' 落定。

幂等:
  · 建表 CREATE TABLE IF NOT EXISTS；索引 CREATE INDEX IF NOT EXISTS；
  · 列按 PRAGMA table_info 判重后再 ADD COLUMN；
  · 枚举按 (enum_type_id, code) 判重。
回滚:
  · 删除本迁移播种的枚举值/枚举类型；
  · 删除 piece_rate_records 新增的 4 列（整表重建，SQLite 无 DROP COLUMN CHECK 场景）；
  · 删除本迁移新建的两张规则表。
"""

import re
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    check_in_values,
    has_table,
    table_columns,
    table_sql,
)

MIGRATION_NAME = 'v528__hcm_piece_rate_rule'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
RECORD_TABLE = 'piece_rate_records'

#: 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('piece_rate_rule_status', '计件规则状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('ACTIVE', '生效', 'ACTIVE'),
        ('ARCHIVED', '已归档', 'ARCHIVED'),
    )),
    ('piece_rate_tier_mode', '计件阶梯模式', (
        ('NONE', '无阶梯', 'NONE'),
        ('MARGINAL', '分段累进', 'MARGINAL'),
    )),
)

#: piece_rate_records 追加列（顺序即 ADD COLUMN 顺序；与生成 DDL 列名一致）
RECORD_COLUMNS = (
    ('rule_id', 'INTEGER'),
    ('rule_version', 'INTEGER'),
    ('price_origin',
     "VARCHAR(16) NOT NULL DEFAULT 'INPUT' CHECK (price_origin IN ('RULE', 'INPUT'))"),
    ('rule_snapshot_json', 'TEXT'),
)

RULE_TABLE_SQL = """CREATE TABLE IF NOT EXISTS piece_rate_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(128) NOT NULL,
    work_definition_operation_id INTEGER,
    item_id INTEGER,
    process_code VARCHAR(64),
    base_price REAL NOT NULL,
    tier_mode VARCHAR(16) NOT NULL DEFAULT 'NONE' CHECK (tier_mode IN ('NONE', 'MARGINAL')),
    priority INTEGER NOT NULL DEFAULT 100,
    version INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'ARCHIVED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_definition_operation_id) REFERENCES work_definition_operations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)"""

TIER_TABLE_SQL = """CREATE TABLE IF NOT EXISTS piece_rate_rule_tiers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    from_qty REAL NOT NULL,
    factor REAL NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (rule_id) REFERENCES piece_rate_rules(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_work_definition_operation_id '
    'ON piece_rate_rules(work_definition_operation_id)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_item_id ON piece_rate_rules(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_org_id ON piece_rate_rules(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_operation '
    'ON piece_rate_rules(work_definition_operation_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_item '
    'ON piece_rate_rules(item_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_org ON piece_rate_rules(org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_name ON piece_rate_rules(name)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_priority ON piece_rate_rules(priority)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_tenant ON piece_rate_rules(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_piece_rate_rule_tier_rule_from '
    'ON piece_rate_rule_tiers(tenant_id, rule_id, from_qty)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rule_tiers_rule_sort '
    'ON piece_rate_rule_tiers(rule_id, sort_order)',
    'CREATE INDEX IF NOT EXISTS idx_piece_rate_rule_tiers_tenant '
    'ON piece_rate_rule_tiers(tenant_id)',
)

_PRICE_ORIGIN_CHECK_RE = re.compile(
    r"CHECK\s*\(\s*[\"`\[]?price_origin[\"`\]]?\s+IN\s*\(([^)]*)\)\s*\)", re.IGNORECASE)


def _has_table(conn, name):
    return has_table(conn, name)


def _table_sql(conn, table):
    return table_sql(conn, table) or None


def _column_names(conn, table):
    return table_columns(conn, table)


def _add_record_columns(conn):
    if not _has_table(conn, RECORD_TABLE):
        print('  - [SKIP] %s 不存在（旧库不含计件记录表）' % RECORD_TABLE)
        return
    existing = set(_column_names(conn, RECORD_TABLE))
    for column, ddl in RECORD_COLUMNS:
        if column in existing:
            print('  - [SKIP] 列 %s.%s 已存在' % (RECORD_TABLE, column))
            continue
        conn.execute('ALTER TABLE "{0}" ADD COLUMN {1} {2}'.format(
            RECORD_TABLE, column, ddl))
        print('  + ALTER ADD COLUMN %s.%s' % (RECORD_TABLE, column))


def _insert_enum_type(conn, enum_type_id, enum_type_name):
    if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,)).fetchone():
        print('  - [SKIP] enum_type %s' % enum_type_id)
        return
    conn.execute(
        'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
        "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
        "datetime('now'))" % ENUM_TYPE_TABLE,
        (enum_type_id, enum_type_name, enum_type_name))
    print('  + INSERT enum_type %s' % enum_type_id)


def _append_enum_values(conn, enum_type_id, values):
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
        (enum_type_id,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in values:
        if conn.execute(
                'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                (enum_type_id, code)).fetchone():
            print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
            continue
        sort_order += 1
        conn.execute(
            'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
            "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
            "datetime('now'))" % ENUM_VALUE_TABLE,
            (enum_type_id, code, name, name_en, sort_order))
        print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        _insert_enum_type(conn, enum_type_id, enum_type_name)
        _append_enum_values(conn, enum_type_id, values)


def _do_tables(conn):
    conn.execute(RULE_TABLE_SQL)
    conn.execute(TIER_TABLE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE piece_rate_rules / piece_rate_rule_tiers（含索引）')


def migrate_conn(conn):
    _do_tables(conn)
    _add_record_columns(conn)
    _do_enums(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v528] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v528] 开始: 计件单价规则表 + 记录单价快照列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v528] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _price_origin_values(conn):
    if not _has_table(conn, RECORD_TABLE):
        return None
    return check_in_values(conn, RECORD_TABLE, 'price_origin') or []


def verify_conn(conn):
    problems = []
    for table in ('piece_rate_rules', 'piece_rate_rule_tiers'):
        if not _has_table(conn, table):
            problems.append('表 %s 缺失' % table)
    if _has_table(conn, RECORD_TABLE):
        columns = set(_column_names(conn, RECORD_TABLE))
        for column, _ddl in RECORD_COLUMNS:
            if column not in columns:
                problems.append('列 %s.%s 缺失' % (RECORD_TABLE, column))
        values = _price_origin_values(conn)
        if values is None:
            problems.append('表 %s 缺失' % RECORD_TABLE)
        elif set(values) != {'RULE', 'INPUT'}:
            problems.append('price_origin CHECK 不符（实际 %s）' % values)
    for enum_type_id, _name, values in NEW_ENUMS:
        for code, _label, _en in values:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code)).fetchone():
                problems.append('%s.%s 缺失' % (enum_type_id, code))
    if problems:
        print('[v528 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v528 verify] OK: 2 张规则表 + 4 个快照列 + %d 个枚举字典' % len(NEW_ENUMS))
    return True


def verify(db_path):
    """校验表 / 列 / 列级 CHECK / 枚举值落地（只读）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v528 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def _split_top_level(body):
    """按顶层逗号切分 CREATE TABLE 括号内的定义段（CHECK 内的逗号不切）。"""
    segments = []
    depth = 0
    start = 0
    for idx, char in enumerate(body):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ',' and depth == 0:
            segments.append(body[start:idx])
            start = idx + 1
    segments.append(body[start:])
    return [segment.strip() for segment in segments if segment.strip()]


def _rebuild_without_columns(conn, table, drop_columns):
    """整表重建并移除指定列（SQLite 无 DROP COLUMN 且列带 CHECK 时的回退路径）。

    按顶层逗号解析创建语句（兼容单行与多行 DDL，也兼容 ALTER ADD COLUMN 追加的
    定义片段），丢弃被删列的定义段及引用被删列的表级约束段。
    """
    sql = _table_sql(conn, table)
    if not sql:
        return False
    columns = _column_names(conn, table)
    keep = [c for c in columns if c not in drop_columns]
    if len(keep) == len(columns):
        return False
    if getattr(conn, 'is_pg_shim', False):
        for column in drop_columns:
            if column in columns:
                conn.execute('ALTER TABLE "%s" DROP COLUMN "%s"' % (table, column))
        return True

    header_pattern = re.compile(
        r'^(?P<header>\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?'
        r'["`\[]?' + re.escape(table) + r'["`\]]?\s*\()', re.IGNORECASE)
    match = header_pattern.match(sql)
    if not match:
        raise RuntimeError('无法解析 CREATE TABLE 语句: %s' % table)

    depth = 1
    close_idx = None
    for idx in range(match.end(), len(sql)):
        char = sql[idx]
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth == 0:
                close_idx = idx
                break
    if close_idx is None:
        raise RuntimeError('CREATE TABLE 语句括号不配对: %s' % table)

    body = sql[match.end():close_idx]
    trailer = sql[close_idx + 1:]
    drop_re = re.compile(
        r'\b(?:%s)\b' % '|'.join(re.escape(c) for c in drop_columns), re.IGNORECASE)

    kept = []
    for segment in _split_top_level(body):
        name_match = re.match(r'["`\[]?(\w+)["`\]]?', segment)
        if name_match and name_match.group(1) in drop_columns:
            continue
        if drop_re.search(segment):
            # 跳过引用被删列的表级约束（如 CHECK (price_origin IN ...)）
            continue
        kept.append(segment)

    new_table = table + '__new'
    new_header = re.sub(
        r'["`\[]?' + re.escape(table) + r'["`\]]?', new_table,
        match.group('header'), count=1, flags=re.IGNORECASE)
    new_sql = '%s\n    %s\n)%s' % (new_header, ',\n    '.join(kept), trailer)

    index_sqls = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index','trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    kept_index_sqls = [
        idx_sql for idx_sql in index_sqls
        if not any(re.search(r'\b%s\b' % re.escape(c), idx_sql, re.IGNORECASE)
                   for c in drop_columns)
    ]

    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(new_sql)
        conn.execute('INSERT INTO "{0}" ({1}) SELECT {1} FROM "{2}"'.format(
            new_table, ', '.join('"%s"' % c for c in keep), table))
        conn.execute('DROP TABLE "{0}"'.format(table))
        conn.execute('ALTER TABLE "{0}" RENAME TO "{1}"'.format(new_table, table))
        for idx_sql in kept_index_sqls:
            conn.execute(idx_sql)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
    return True


def rollback_conn(conn):
    for enum_type_id, _name, values in NEW_ENUMS:
        for code, _label, _en in values:
            conn.execute(
                'DELETE FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                (enum_type_id, code))
        conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE, (enum_type_id,))
    if not getattr(conn, 'is_pg_shim', False):
        conn.commit()

    if _has_table(conn, RECORD_TABLE):
        _rebuild_without_columns(
            conn, RECORD_TABLE, [c for c, _ddl in RECORD_COLUMNS])

    conn.execute('DROP TABLE IF EXISTS piece_rate_rule_tiers')
    conn.execute('DROP TABLE IF EXISTS piece_rate_rules')
    return True


def rollback(db_path):
    """删除本次新增枚举 / 规则表 / 记录快照列（幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v528 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v528 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target)
    verify(target)