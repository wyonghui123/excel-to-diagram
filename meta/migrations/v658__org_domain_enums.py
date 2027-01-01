# -*- coding: utf-8 -*-
"""[v623 2026-12-18] 组织域元数据枚举注册（OD-P0）。

依据:
  docs/specs/spec-org-domain-unification-2026-12-18.md §2.1 / §2.11.2
  meta/core/org_domain_enums.py（seed 唯一代码真源）

范围:
  · 仅向 enum_types / enum_values 播种组织域字典，不改表结构；
  · 值/label/排序/启停归元数据枚举（策略矩阵在 meta/config/org_domain.yaml）。

幂等: 按 (enum_type_id) / (enum_type_id, code) 判存。
回滚: 只删除本迁移注册的枚举类型/值。
"""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from meta.core.org_domain_enums import ENUMS, ENUM_TYPE_IDS, ENUM_VALUE_METADATA
from meta.migrations._migration_schema import has_table


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _table_exists(conn, name):
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(name))
    return has_table(conn, name)


def _do_enums(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    now = _now()
    for enum_type_id, enum_type_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, ?)",
                (enum_type_id, enum_type_name, enum_type_name, now))
            print('  + INSERT enum_type {0}'.format(enum_type_id))
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            meta = ENUM_VALUE_METADATA.get((enum_type_id, code))
            meta_json = json.dumps(meta, ensure_ascii=False) if meta else None
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, metadata, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?)',
                (enum_type_id, code, name, name_en, sort_order, meta_json, now))
            print('    + INSERT enum_value {0}.{1}'.format(enum_type_id, code))


def _do_remove_enums(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_values WHERE enum_type_id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_types WHERE id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    print('  - DELETE {0} 个枚举类型'.format(len(ENUM_TYPE_IDS)))


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate_conn(conn):
    _do_enums(conn)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v623] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v623] 开始: 组织域元数据枚举注册')
        _do_enums(conn)
        conn.commit()
        print('[v623] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v623] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        print('[v623 rollback] 开始: 回收组织域枚举')
        _do_remove_enums(conn)
        conn.commit()
        print('[v623 rollback] 回滚提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v623 rollback] 失败: {0}'.format(e))
        raise


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v623 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('[v623 verify] FAIL: 缺 enum_types / enum_values')
        return False
    for enum_type_id, _, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?',
                (enum_type_id,)).fetchone():
            print('[v623 verify] FAIL: 缺枚举类型 {0}'.format(enum_type_id))
            return False
        rows = conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=? AND is_active=1',
            (enum_type_id,)).fetchall()
        have = {row[0] for row in rows}
        want = {code for code, _, _ in values}
        if not want.issubset(have):
            print('[v623 verify] FAIL: 枚举 {0} 缺值 {1}'.format(
                enum_type_id, sorted(want - have)))
            return False
    print('[v623 verify] PASS')
    return True


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v623 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()
