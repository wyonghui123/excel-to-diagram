# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v682：资质品类参考主数据表 + 存量 category_id 迁移映射。

依据：docs/specs/spec-masterdata-target-dependency-2026-12-23.md §4.4 / §6.1

步骤：
  1. 建表 ``qualification_categories``（与 qualification_category schema 同构）+ 索引；
  2. 汇总存量 ``supplier_qualification.category_id`` 去重值与
     ``quality.qualification.scope_map`` 的 ``groups`` 值，按旧 id 原值写入
     ``qualification_categories``（``code='QC-<old_id>'``、``name='资质品类 <old_id>'``），
     保持 ``supplier_qualification.category_id`` 与 ``qualification_categories.id`` 对齐；
  3. 无法映射为合法正整数 id 的非空 ``category_id`` 建 ``LEGACY-<id>`` 记录并列入 parity 待清理清单；
  4. 在 DB 同目录输出 ``migration_map.json``（映射表 + parity 清单），供业务补名与后续清理。
"""
import datetime as _dt
import json
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    index_names,
    sqlite_ddl_with_autoincrement,
)

MIGRATION_NAME = 'v682__qualification_category_seed'

CATEGORY_TABLE = 'qualification_categories'
QUALIFICATION_TABLE = 'supplier_qualification'
SCOPE_MAP_PARAM = 'quality.qualification.scope_map'
MIGRATION_MAP_FILENAME = 'migration_map.json'

CATEGORY_DDL = """CREATE TABLE IF NOT EXISTS qualification_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(100) NOT NULL,
    description TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)"""

INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_qualification_category_code '
    'ON qualification_categories(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_qualification_category_status '
    'ON qualification_categories(status)',
    'CREATE INDEX IF NOT EXISTS idx_qualification_categories_name '
    'ON qualification_categories(name)',
    'CREATE INDEX IF NOT EXISTS idx_qualification_categories_sort_order '
    'ON qualification_categories(sort_order)',
    'CREATE INDEX IF NOT EXISTS idx_qualification_categories_tenant '
    'ON qualification_categories(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_qualification_categories_uid '
    'ON qualification_categories(uid)',
)


def _has_table(conn, name):
    return has_table(conn, name)


def _now_text():
    return _dt.datetime.now().isoformat(sep=' ', timespec='seconds')


def _normalize_id(value):
    """合法正整数 id → int；其余返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or '').strip()
    if not text.isdigit():
        return None
    number = int(text)
    return number if number > 0 else None


def _collect_scope_map_ids(conn):
    """从 control_parameter_defs 默认值与 control_parameter_values 读取 scope_map.groups 的 category_id。"""
    ids = set()
    if not (_has_table(conn, 'control_parameter_defs')
            and _has_table(conn, 'control_parameter_values')):
        return ids
    raws = []
    for (raw,) in conn.execute(
            'SELECT default_value FROM control_parameter_defs WHERE code=?',
            (SCOPE_MAP_PARAM,)).fetchall():
        raws.append(raw)
    for (raw,) in conn.execute(
            'SELECT v.value FROM control_parameter_values v '
            'JOIN control_parameter_defs d ON d.id = v.control_parameter_id '
            'WHERE d.code=?', (SCOPE_MAP_PARAM,)).fetchall():
        raws.append(raw)
    for raw in raws:
        try:
            data = json.loads(raw or '')
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        groups = data.get('groups')
        if not isinstance(groups, dict):
            continue
        for value in groups.values():
            normalized = _normalize_id(value)
            if normalized is not None:
                ids.add(normalized)
    return ids


def _collect_qualification_ids(conn):
    """存量 supplier_qualification.category_id 去重原始值。"""
    if not _has_table(conn, QUALIFICATION_TABLE):
        return []
    rows = conn.execute(
        'SELECT DISTINCT category_id FROM %s WHERE category_id IS NOT NULL '
        'ORDER BY category_id' % QUALIFICATION_TABLE).fetchall()
    return [row[0] for row in rows]


def build_mapping(conn):
    """计算迁移映射：返回 (mapped_ids, legacy_raw_ids)。"""
    scope_ids = _collect_scope_map_ids(conn)
    mapped = set(scope_ids)
    legacy = set()
    for raw in _collect_qualification_ids(conn):
        normalized = _normalize_id(raw)
        if normalized is None:
            legacy.add(str(raw))
        else:
            mapped.add(normalized)
    return sorted(mapped), sorted(legacy)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    conn.execute(sqlite_ddl_with_autoincrement(CATEGORY_DDL))
    for statement in INDEXES:
        conn.execute(statement)
    mapped_ids, legacy_ids = build_mapping(conn)
    existing_ids = {row[0] for row in conn.execute(
        'SELECT id FROM %s' % CATEGORY_TABLE).fetchall()}
    existing_codes = {row[0] for row in conn.execute(
        'SELECT code FROM %s' % CATEGORY_TABLE).fetchall()}
    now = _now_text()

    for old_id in mapped_ids:
        code = 'QC-%s' % old_id
        if old_id in existing_ids or code in existing_codes:
            print('  - [SKIP] qualification_category %s' % code)
            continue
        conn.execute(
            'INSERT INTO %s (id, code, name, status, sort_order, created_at, '
            "updated_at, tenant_id) VALUES (?, ?, ?, 'active', 100, ?, ?, 1)"
            % CATEGORY_TABLE,
            (old_id, code, '资质品类 %s' % old_id, now, now))
        print('  + INSERT qualification_category %s (id=%s)' % (code, old_id))

    for raw_id in legacy_ids:
        code = 'LEGACY-%s' % raw_id
        if code in existing_codes:
            print('  - [SKIP] qualification_category %s' % code)
            continue
        legacy_int = None
        try:
            legacy_int = int(raw_id)
        except (TypeError, ValueError):
            legacy_int = None
        if legacy_int is not None and legacy_int in existing_ids:
            print('  - [SKIP] qualification_category %s（id=%s 已存在）'
                  % (code, legacy_int))
            continue
        if legacy_int is not None:
            conn.execute(
                'INSERT INTO %s (id, code, name, status, sort_order, created_at, '
                "updated_at, tenant_id) VALUES (?, ?, ?, 'inactive', 100, ?, ?, 1)"
                % CATEGORY_TABLE,
                (legacy_int, code, '待清理资质品类 %s' % raw_id, now, now))
        else:
            conn.execute(
                'INSERT INTO %s (code, name, status, sort_order, created_at, '
                "updated_at, tenant_id) VALUES (?, ?, 'inactive', 100, ?, ?, 1)"
                % CATEGORY_TABLE,
                (code, '待清理资质品类 %s' % raw_id, now, now))
        print('  + INSERT qualification_category %s（parity 待清理）' % code)

    return True


def _write_migration_map(db_path: Path, payload) -> Path:
    target = db_path.parent / MIGRATION_MAP_FILENAME
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding='utf-8')
    return target


def _map_payload(conn) -> dict:
    mapped_ids, legacy_ids = build_mapping(conn)
    return {
        'version': 1,
        'object': 'qualification_category',
        'source_table': QUALIFICATION_TABLE,
        'mapping': [{
            'old_id': old_id,
            'id': old_id,
            'code': 'QC-%s' % old_id,
            'name': '资质品类 %s' % old_id,
            'status': 'mapped',
        } for old_id in mapped_ids],
        'legacy_parity_pending_cleanup': [{
            'old_id': raw_id,
            'code': 'LEGACY-%s' % raw_id,
            'name': '待清理资质品类 %s' % raw_id,
            'status': 'parity_pending_cleanup',
        } for raw_id in legacy_ids],
    }


def write_migration_map(conn, directory: Path) -> Path:
    return _write_migration_map(
        Path(directory) / MIGRATION_MAP_FILENAME, _map_payload(conn))


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v682] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v682] 开始: 资质品类参考主数据')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        payload = _map_payload(conn)
        conn.commit()
        _write_migration_map(path, payload)
        print('[v682] 迁移提交完成，映射表: %s' % MIGRATION_MAP_FILENAME)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn) -> bool:
    problems = []
    if not has_table(conn, CATEGORY_TABLE):
        problems.append('缺表 %s' % CATEGORY_TABLE)
    else:
        existing_indexes = set(index_names(conn, CATEGORY_TABLE))
        if 'uq_qualification_category_code' not in existing_indexes:
            problems.append('缺索引 uq_qualification_category_code')
        if has_table(conn, QUALIFICATION_TABLE):
            dangling = conn.execute(
                'SELECT COUNT(*) FROM %s q WHERE q.category_id IS NOT NULL '
                'AND NOT EXISTS (SELECT 1 FROM %s c WHERE c.id = q.category_id)'
                % (QUALIFICATION_TABLE, CATEGORY_TABLE)).fetchone()[0]
            if dangling:
                problems.append('存在 %s 条 category_id 未命中 qualification_categories'
                                % dangling)
    if problems:
        print('[v682 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v682 verify] OK: qualification_categories 与 category_id 映射一致')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    if has_table(conn, CATEGORY_TABLE):
        conn.execute('DROP TABLE IF EXISTS %s' % CATEGORY_TABLE)
        print('  - [DROP] %s' % CATEGORY_TABLE)
    conn.commit()
    print('[v682 rollback] 完成')
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v682 rollback] DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        return rollback_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':  # coverage: no cover
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
