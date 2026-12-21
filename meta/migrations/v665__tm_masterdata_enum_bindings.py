# -*- coding: utf-8 -*-
"""[v665 2026-12-21] TM 主数据枚举 UD 绑定（合并收口）。

背景:
  after-sales-main 分支的 TM 主数据（MD-T5/T6/T7）在 schema_lint LINT-2 门禁前提交，
  carrier_qualification / transport_zone 等字段只声明了本地 enum_values，缺 UD 绑定。
  本迁移补齐对应 UD 枚举类型与值；status 字段复用既有 active_status（v490）。

范围（仅 UD 枚举种子，不改表结构）:
  · carrier_qualification_type / carrier_qualification_status
  · transport_zone_type / transport_zone_member_level
"""
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from meta.migrations._migration_schema import has_table

MIGRATION_NAME = 'v665__tm_masterdata_enum_bindings'


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')

ENUM_TYPES = (
    ('carrier_qualification_type', '承运商资质类型', (
        ('insurance', '保险', 'insurance'),
        ('business_license', '营业执照', 'business_license'),
        ('hazmat', '危化品运输资质', 'hazmat'),
        ('iso', 'ISO 体系认证', 'iso'),
        ('gdp', 'GDP 良好配送规范', 'gdp'),
        ('other', '其他', 'other'),
    )),
    ('carrier_qualification_status', '承运商资质状态', (
        ('active', '有效', 'active'),
        ('suspended', '暂停', 'suspended'),
        ('revoked', '吊销', 'revoked'),
    )),
    ('transport_zone_type', '运输区域类型', (
        ('postal_cluster', '邮编集群', 'postal_cluster'),
        ('region_cluster', '区域集群', 'region_cluster'),
        ('location_cluster', '地点集群', 'location_cluster'),
        ('custom', '自定义', 'custom'),
    )),
    ('transport_zone_member_level', '运输区域成员层级', (
        ('location', '地点', 'location'),
        ('postal3', '邮编前三位', 'postal3'),
        ('postal5', '邮编前五位', 'postal5'),
        ('city', '城市', 'city'),
        ('state', '省/州', 'state'),
        ('country', '国家', 'country'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUM_TYPES)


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
    for enum_type_id, enum_type_name, values in ENUM_TYPES:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, ?)",
                (enum_type_id, enum_type_name, enum_type_name, now))
            print('  + INSERT enum_type %s' % enum_type_id)
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, metadata, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, NULL, ?)',
                (enum_type_id, code, name, name_en, sort_order, now))
            print('    + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_remove_enums(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_values WHERE enum_type_id IN (%s)' % placeholders,
                 ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_types WHERE id IN (%s)' % placeholders, ENUM_TYPE_IDS)
    print('  - DELETE %d 个 TM 枚举类型' % len(ENUM_TYPE_IDS))


def migrate_conn(conn):
    _do_enums(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup=False):  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v665] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        _do_enums(conn)
        conn.commit()
        print('[v665] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('[v665 verify] FAIL: 缺 enum_types / enum_values')
        return False
    problems = []
    for enum_type_id, _, values in ENUM_TYPES:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            problems.append('缺枚举类型 %s' % enum_type_id)
            continue
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=?', (enum_type_id,))}
        for code, _, _ in values:
            if code not in codes:
                problems.append('缺枚举值 %s.%s' % (enum_type_id, code))
    if problems:
        print('[v665 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v665 verify] OK: TM 主数据枚举绑定')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(target):
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v665 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _do_remove_enums(conn)
        if close_after:
            conn.commit()
        print('[v665 rollback] 完成')
        return True
    except Exception:
        if conn is not None and close_after:
            conn.rollback()
        raise
    finally:
        if close_after and conn is not None:
            conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':  # coverage: no cover
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
