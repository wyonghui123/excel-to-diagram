# -*- coding: utf-8 -*-
"""[v318 2026-11-20] 身份键唯一索引（conflict_key / alternative_key）。

依据:
  docs/specs/spec-business-key-identity-2026-11-20/spec.md §5.2

问题:
  `import_export.conflict_key` 在 30+ schema 里声明了「业务唯一键」，但引擎
  从不据此建约束 —— 唯一性只靠运行期 SELECT 校验，并发/直连写入可绕过。

范围:
  对每个 BO 的 `resolve_index_keys()` 组（alternative_key / canonical business_key；
  字段级 legacy 仅无 canonical 时兜底；conflict_key 退出）建
  `CREATE UNIQUE INDEX (tenant_id?, <键列>)`。

前置检查（全有或全无）:
  1. 表/列不存在 → SKIP；
  2. 已有同列集合的唯一索引 → SKIP；
  3. 存量数据重复（同租户 + 键值全非空）→ 打印前 20 组后 **整体中止**，
     不创建任何索引。

幂等:
  `CREATE UNIQUE INDEX IF NOT EXISTS`；连跑两次结果一致。

回滚:
  索引可 `DROP INDEX <name>`；本迁移不自动回滚（唯一约束属于数据正确性，
  回滚需人工确认并把重复数据处置方案一并评估）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v318__business_key_unique_indexes'

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

DUPLICATE_LIMIT = 20


def _quote(identifier: str) -> str:
    return '"' + str(identifier).replace('"', '""') + '"'


def _table_columns(conn, table: str):
    from meta.migrations import _migration_schema as _ms
    return list(_ms.table_columns(conn, table))


def _unique_index_columns(conn, table: str):
    """返回该表所有唯一索引的列集合列表（用于「已有等价索引」判定）。"""
    from meta.migrations import _migration_schema as _ms
    if _ms._is_pg(conn):
        rows = conn.execute(
            'SELECT i.relname, a.attname '
            'FROM pg_index ix '
            'JOIN pg_class t ON t.oid = ix.indrelid '
            'JOIN pg_class i ON i.oid = ix.indexrelid '
            'JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(ix.indkey) '
            'WHERE t.relname = ? '
            "AND t.relnamespace = current_schema()::regnamespace "
            'AND ix.indisunique AND NOT ix.indisprimary', (table,)).fetchall()
        grouped = {}
        for name, col in rows:
            grouped.setdefault(name, []).append(col)
        return [cols for cols in grouped.values() if cols]
    result = []
    for row in conn.execute('PRAGMA index_list(%s)' % _quote(table)).fetchall():
        name, is_unique = row[1], row[2]
        if not is_unique:
            continue
        columns = [info[2] for info in conn.execute(
            'PRAGMA index_info(%s)' % _quote(name)).fetchall()]
        # 表达式索引的列名为 None，无法与普通列比较，直接跳过避免误判/崩溃
        if columns and all(col is not None for col in columns):
            result.append(columns)
    return result


def _load_objects():
    from meta.core.yaml_loader import load_yaml_directory
    objects = load_yaml_directory(str(SCHEMA_DIR))
    if isinstance(objects, tuple):
        objects = objects[0]
    return objects or []


def _key_entries(objects):
    """[(table, field_group, field_ids, db_columns)]，只用解析器口径。"""
    from meta.core.business_key_resolver import group_db_columns, resolve_index_keys

    entries = []
    for meta_object in objects:
        table = getattr(meta_object, 'table_name', '') or ''
        if not table:
            continue
        for group in resolve_index_keys(meta_object):
            columns = group_db_columns(meta_object, group)
            if not columns:
                continue
            entries.append((table, group, list(columns)))
    return entries


def _scan_entries(conn, entries):
    """只读扫描：返回 (planned, duplicates)，不创建任何索引。

    planned: [(table, key_columns, target_columns)]
    duplicates: [(table, key_id, values, count)]
    """
    planned = []
    duplicates = []

    for table, group, key_columns in entries:
        existing_columns = _table_columns(conn, table)
        if not existing_columns:
            print('[v318][SKIP] 表不存在: %s (%s)' % (table, group.key_id))
            continue
        missing = [c for c in key_columns if c not in existing_columns]
        if missing:
            print('[v318][SKIP] 列不存在: %s.%s (%s)' % (table, ','.join(missing), group.key_id))
            continue

        has_tenant = 'tenant_id' in existing_columns
        target = (['tenant_id'] if has_tenant else []) + list(key_columns)
        covered = any(
            sorted(cols) == sorted(target)
            or sorted([c for c in cols if c != 'tenant_id']) == sorted(key_columns)
            for cols in _unique_index_columns(conn, table)
        )
        if covered:
            print('[v318][SKIP] 已有等价唯一索引: %s (%s)' % (table, group.key_id))
            continue

        where = ' AND '.join('%s IS NOT NULL' % _quote(c) for c in key_columns)
        group_by = ', '.join(_quote(c) for c in target)
        rows = conn.execute(
            'SELECT %s, COUNT(*) FROM %s WHERE %s GROUP BY %s HAVING COUNT(*) > 1 LIMIT %d'
            % (group_by, _quote(table), where, group_by, DUPLICATE_LIMIT)
        ).fetchall()
        if rows:
            duplicates.extend(
                (table, group.key_id, tuple(row[:-1]), row[-1]) for row in rows
            )
            continue
        planned.append((table, key_columns, target))

    return planned, duplicates


def _print_duplicates(duplicates) -> None:
    print('[v318][ABORT] 存量数据存在重复键，未创建任何索引。请先清理以下记录：')
    for table, key_id, values, count in duplicates[:DUPLICATE_LIMIT]:
        print('  - %s %s=%s 共 %d 行' % (table, key_id, values, count))


def check_conn(conn) -> bool:
    try:
        objects = _load_objects()
        entries = _key_entries(objects)
    except Exception as exc:
        print('[v318][check] 加载 schema 失败: %s' % exc)
        return False

    _planned, duplicates = _scan_entries(conn, entries)

    if duplicates:
        _print_duplicates(duplicates)
        return False
    print('[v318][check] 未发现重复键，可执行迁移')
    return True


def check(db_path) -> bool:
    """只读预检：有重复键返回 False（不创建索引、不写库）。"""
    conn = sqlite3.connect(db_path)
    try:
        return check_conn(conn)
    finally:
        conn.close()


def migrate_conn(conn, skip_backup: bool = False) -> bool:
    try:
        objects = _load_objects()
        entries = _key_entries(objects)
        planned, duplicates = _scan_entries(conn, entries)

        if duplicates:
            _print_duplicates(duplicates)
            return False

        from meta.core.business_key_resolver import unique_index_name

        for table, key_columns, target in planned:
            name = unique_index_name(table, key_columns)
            conn.execute(
                'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(%s)'
                % (_quote(name), _quote(table), ', '.join(_quote(c) for c in target))
            )
            print('[v318] 已创建唯一索引 %s ON %s(%s)' % (name, table, ', '.join(target)))

        conn.commit()
        print('[v318] 完成：新建 %d 个唯一索引' % len(planned))
        return True
    except Exception as exc:
        conn.rollback()
        print('[v318] 失败: %s' % exc)
        return False


def migrate(db_path, skip_backup: bool = False) -> bool:
    try:
        _key_entries(_load_objects())
    except Exception as exc:  # 加载失败必须显式失败，不能静默跳过
        print('[v318] 加载 schema 失败: %s' % exc)
        return False

    conn = sqlite3.connect(db_path)
    try:
        return migrate_conn(conn, skip_backup=skip_backup)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    try:
        from meta.core.business_key_resolver import unique_index_name

        objects = _load_objects()
        entries = _key_entries(objects)
    except Exception as exc:
        print('[v318][verify] 加载 schema 失败: %s' % exc)
        return False

    ok = True
    for table, _group, key_columns in entries:
        existing_columns = _table_columns(conn, table)
        if not existing_columns:
            continue
        missing = [c for c in key_columns if c not in existing_columns]
        if missing:
            continue
        has_tenant = 'tenant_id' in existing_columns
        target = (['tenant_id'] if has_tenant else []) + list(key_columns)
        expected_name = unique_index_name(table, key_columns)
        covered = any(
            sorted(cols) == sorted(target)
            or sorted([c for c in cols if c != 'tenant_id']) == sorted(key_columns)
            for cols in _unique_index_columns(conn, table)
        )
        if not covered:
            print('[v318][verify] 缺少唯一索引: %s (%s)' % (table, expected_name))
            ok = False
    return ok


def verify(db_path) -> bool:
    """应有索引全部存在（或已有等价唯一索引）才算通过。"""
    conn = sqlite3.connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


if __name__ == '__main__':
    # 用法: python -m meta.migrations.v318__business_key_unique_indexes <db> [--check]
    # --check = 只读重复键预检（不建索引、不写库），部署前必跑。
    raw_args = sys.argv[1:]
    check_only = '--check' in raw_args
    positional = [a for a in raw_args if not a.startswith('--')]
    target = positional[0] if positional else 'data/app.db'
    if check_only:
        sys.exit(0 if check(target) else 1)
    sys.exit(0 if migrate(target) else 1)
