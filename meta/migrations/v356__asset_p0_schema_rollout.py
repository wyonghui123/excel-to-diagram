# -*- coding: utf-8 -*-
"""[P0-2/P0-5 2026-11-23] 资产域 schema 定向补齐（主库 rollout）

依据:
  docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §5 实现切片
  meta/tools/sync_schema.py --check --against db --diff 漂移报告

范围（只做资产域，不碰其它会话的 collab_* / inspection* / work_plan* 对象）:
  1. 建缺失表: equipment / equipment_bom_lines / equipment_installations /
     work_order_equipments / asset_financial_links（含索引）
  2. 补缺失列: items / item_groups / requisition_lines / delivery_lines /
     work_orders / work_order_components / work_order_operations / locations
  3. 重建 receipt_lines 视图（它是 delivery_lines 的只读视图，
     新增的 4 列必须进视图 SQL 才能在收货行上看到）

单一真源:
  DDL 一律由 SchemaGenerator 从 meta/schemas/*.yaml 现场生成，不在本文件手抄列定义，
  避免迁移与声明漂移。

幂等: 表/列/视图逐项先查后建；重复执行打印 [SKIP]。
回滚: 新表有数据时拒绝；否则删新表。列扩展受 SQLite 限制不可自动回退
      （带 CHECK 的列不能 DROP COLUMN），需用迁移前 .runtime 备份恢复。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v356__asset_p0_schema_rollout'

#: 新建表（顺序即依赖顺序：equipment 先于引用它的表）
NEW_TABLES = (
    'equipment',
    'equipment_bom_lines',
    'equipment_installations',
    'work_order_equipments',
    'asset_financial_links',
)

#: 既有表补列: 表名 -> 需要的列（声明里的 db_column）
ADD_COLUMNS = {
    'items': (
        'asset_managed', 'asset_category_code',
        'requires_installation', 'maintainable', 'inspection_required',
    ),
    'item_groups': ('default_charge_basis', 'default_asset_category_code'),
    'requisition_lines': (
        'expected_charge_basis', 'estimated_amount', 'asset_category_code',
    ),
    'delivery_lines': (
        'charge_basis', 'asset_category_code',
        'capitalization_flag', 'asset_card_status',
    ),
    'work_orders': (
        'equipment_id', 'forecast_id', 'work_plan_id', 'work_plan_line_id',
        'failure_required', 'released_by', 'released_at',
        'technically_completed_at', 'cost_finalized_at', 'reopen_count',
        'source_case_id', 'teco_override_reason',
    ),
    'work_order_components': (
        'deviation_reason', 'issue_cost_amount', 'issue_unit_cost',
        'qty_issued', 'qty_returned',
    ),
    'work_order_operations': (
        'control_key', 'count_point', 'qty_confirmed',
        'planned_duration_minutes',
    ),
    'locations': ('object_level', 'serials_allowed'),
}

#: 需要重建的视图（视图定义来自 yaml 的 view_definition）
REBUILD_VIEWS = ('receipt_lines',)

#: 需要补齐列级 CHECK 的表（期望值从 yaml 声明反推，不手抄枚举）
CHECK_REBUILD_TABLES = ('work_definitions', 'case_links')

#: 视图里必须出现的新列（验收锚点）
VIEW_REQUIRED_COLUMNS = {
    'receipt_lines': (
        'charge_basis', 'asset_category_code',
        'capitalization_flag', 'asset_card_status',
    ),
}


# ────────────────────────────────────────────
# 基础设施
# ────────────────────────────────────────────

def _bootstrap() -> None:
    """把仓库根加入 sys.path（脚本方式运行时可 import meta.*）。"""
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _generator():
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    return SchemaGenerator('sqlite')


def _objects_by_table():
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects
    mapping = {}
    for obj in get_all_meta_objects():
        table = getattr(obj, 'table_name', None)
        if not table:
            continue
        # 同一张表可能有多个对象（写锚/视图），物理对象优先
        current = mapping.get(table)
        if current is None or _is_view(current):
            if not _is_view(obj) or current is None:
                mapping[table] = obj
    return mapping


def _is_view(obj) -> bool:
    from meta.core.models import ObjectType
    return getattr(obj, 'object_type', None) == ObjectType.VIEW or bool(
        getattr(obj, 'is_view', False))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _view_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'view'


def _existing_columns(conn: sqlite3.Connection, table: str):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _normalize_sql(sql: str) -> str:
    """归一化 SQL 文本：去 IF NOT EXISTS、压缩空白，用于视图是否为最新定义的判断。"""
    return ' '.join(sql.replace('IF NOT EXISTS', '').split()).strip()


def _column_defs(generator, obj) -> dict:
    """从生成的 CREATE TABLE 里提取「列名 -> 列定义」。"""
    sql = generator.generate_create_table(obj)
    if not sql:
        return {}
    body = sql[sql.index('(') + 1: sql.rindex(')')]
    defs = {}
    for raw in body.split(',\n'):
        part = raw.strip().rstrip(',').strip()
        if not part:
            continue
        name = part.split()[0].strip('"`[]')
        if name.upper() in ('UNIQUE', 'FOREIGN', 'PRIMARY', 'CHECK', 'CONSTRAINT'):
            continue
        defs[name] = part
    return defs


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def _expected_checks():
    """从声明反推 CHECK_REBUILD_TABLES 的 {表: {列: 允许值列表}}。"""
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects, build_expected_schema
    expected = build_expected_schema(get_all_meta_objects())
    result = {}
    for table in CHECK_REBUILD_TABLES:
        columns = expected.get(table, {}).get('columns', {})
        checks = {name: info['check'] for name, info in columns.items()
                  if info.get('check')}
        if checks:
            result[table] = checks
    return result


def _rebuild_checks(db_path) -> None:
    """重建表以替换列级 CHECK（共享工具只在「无 CHECK」时补，扩展既有 CHECK 需本函数）。"""
    for table, checks in _expected_checks().items():
        if _rebuild_table_check(str(db_path), table, checks):
            print('  - [REBUILD] CHECK %s' % table)
        else:
            print('  - [SKIP] CHECK %s 已一致' % table)


def _rebuild_table_check(db_path, table, checks) -> bool:
    import re

    _bootstrap()
    from meta.core.schema_generator import parse_column_definition, split_top_level

    conn = sqlite3.connect(db_path, timeout=30)
    conn.isolation_level = None
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        if not row or not row[0]:
            return False
        create_sql = row[0]
        start = create_sql.find('(')
        end = create_sql.rfind(')')
        if start < 0 or end <= start:
            return False

        updated = []
        changed = False
        for definition in split_top_level(create_sql[start + 1:end]):
            name, info = parse_column_definition(definition)
            if not name or name not in checks:
                updated.append(definition)
                continue
            values = checks[name]
            current = (info or {}).get('check')
            if current and set(current) == set(values):
                updated.append(definition)
                continue
            # 去掉列上已有的 CHECK（通常在定义末尾），再追加声明枚举
            base = definition
            idx = base.upper().find(' CHECK')
            if idx >= 0:
                base = base[:idx]
            quoted = ', '.join("'%s'" % v.replace("'", "''") for v in values)
            updated.append('%s CHECK (%s IN (%s))' % (
                base.rstrip(), name, quoted))
            changed = True

        if not changed:
            return False

        index_sqls = [item[0] for item in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('index','trigger') "
            "AND tbl_name=? AND sql IS NOT NULL", (table,))]
        # 引用本表的视图需先降后升（DROP TABLE 后视图会失效）
        view_sqls = [
            (item[0], item[1]) for item in conn.execute(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type='view' AND sql IS NOT NULL")
            if re.search(r"\b%s\b" % re.escape(table), item[1], re.IGNORECASE)
        ]

        conn.execute('PRAGMA foreign_keys=OFF')
        try:
            conn.execute('BEGIN')
            for view_name, _sql in view_sqls:
                conn.execute('DROP VIEW IF EXISTS %s' % view_name)
            conn.execute('CREATE TABLE %s__new (%s)' % (table, ','.join(updated)))
            conn.execute('INSERT INTO %s__new SELECT * FROM %s' % (table, table))
            conn.execute('DROP TABLE %s' % table)
            conn.execute('ALTER TABLE %s__new RENAME TO %s' % (table, table))
            for sql in index_sqls:
                conn.execute(sql)
            for _view_name, sql in view_sqls:
                conn.execute(sql)
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        finally:
            conn.execute('PRAGMA foreign_keys=ON')
        return True
    finally:
        conn.close()


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v356] DB 不存在: %s' % db_path)
        return False
    generator = _generator()
    by_table = _objects_by_table()
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v356] 开始: 资产域 schema 定向补齐')
        conn.execute('BEGIN IMMEDIATE')

        # 1) 建表 + 索引
        for table in NEW_TABLES:
            if _table_exists(conn, table):
                print('  - [SKIP] 表 %s 已存在' % table)
                continue
            obj = by_table.get(table)
            if obj is None:
                raise RuntimeError('声明缺对象: %s' % table)
            create_sql = generator.generate_create_table(obj)
            if not create_sql:
                raise RuntimeError('生成 DDL 为空: %s' % table)
            conn.execute(create_sql)
            for index_sql in generator.generate_create_index(obj):
                if index_sql and index_sql.strip():
                    conn.execute(index_sql)
            print('  - [NEW] 表 %s' % table)

        # 2) 既有表补列
        for table, columns in ADD_COLUMNS.items():
            if not _table_exists(conn, table):
                raise RuntimeError('缺表 %s（无法补列）' % table)
            obj = by_table.get(table)
            if obj is None:
                raise RuntimeError('声明缺对象: %s' % table)
            existing = _existing_columns(conn, table)
            defs = _column_defs(generator, obj)
            for column in columns:
                if column in existing:
                    print('  - [SKIP] 列 %s.%s 已存在' % (table, column))
                    continue
                column_def = defs.get(column)
                if not column_def:
                    raise RuntimeError('声明缺列定义: %s.%s' % (table, column))
                conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, column_def))
                print('  - [NEW] 列 %s.%s' % (table, column))

        # 3) 重建视图
        for view in REBUILD_VIEWS:
            obj = by_table.get(view)
            if obj is None:
                raise RuntimeError('声明缺视图对象: %s' % view)
            create_sql = generator.generate_create_table(obj)
            if not create_sql:
                raise RuntimeError('生成视图 SQL 为空: %s' % view)
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
                (view,)).fetchone()
            old_sql = row[0] if row and row[0] else ''
            if old_sql and _normalize_sql(old_sql) == _normalize_sql(create_sql):
                print('  - [SKIP] 视图 %s 已是最新' % view)
                continue
            conn.execute('DROP VIEW IF EXISTS %s' % view)
            conn.execute(create_sql)
            print('  - [REBUILD] 视图 %s' % view)

        conn.commit()
        print('  - [DONE] 表/列/视图变更已提交')

        # 4) 列级 CHECK 重建（需 autocommit + 独立连接，重建会先降后升关联视图）
        _rebuild_checks(db_path)

        print('[v356] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v356] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    generator = _generator()
    by_table = _objects_by_table()
    ok = True

    # 1) 新表存在，且列集合与声明一致
    for table in NEW_TABLES:
        if not _table_exists(conn, table):
            print('[v356 verify] FAIL: 缺表 %s' % table)
            ok = False
            continue
        expected = set(_column_defs(generator, by_table[table]))
        actual = _existing_columns(conn, table)
        missing = expected - actual
        if missing:
            print('[v356 verify] FAIL: %s 缺列 %s' % (table, sorted(missing)))
            ok = False

    # 2) 既有表新列已补齐
    for table, columns in ADD_COLUMNS.items():
        if not _table_exists(conn, table):
            print('[v356 verify] FAIL: 缺表 %s' % table)
            ok = False
            continue
        actual = _existing_columns(conn, table)
        missing = [c for c in columns if c not in actual]
        if missing:
            print('[v356 verify] FAIL: %s 缺列 %s' % (table, missing))
            ok = False

    # 3) 视图已重建且含新列
    for view, required in VIEW_REQUIRED_COLUMNS.items():
        if not _view_exists(conn, view):
            print('[v356 verify] FAIL: 缺视图 %s' % view)
            ok = False
            continue
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
            (view,)).fetchone()
        view_sql = row[0] if row and row[0] else ''
        for column in required:
            if column not in view_sql:
                print('[v356 verify] FAIL: 视图 %s 缺列 %s' % (view, column))
                ok = False

    # 4) 列级 CHECK 已包含声明枚举
    for table, checks in _expected_checks().items():
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        table_sql = row[0] if row and row[0] else ''
        if not table_sql:
            print('[v356 verify] FAIL: 缺表 %s' % table)
            ok = False
            continue
        for column, values in checks.items():
            missing = [v for v in values if "'%s'" % v not in table_sql]
            if missing:
                print('[v356 verify] FAIL: %s.%s 缺 CHECK 值 %s'
                      % (table, column, missing))
                ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v356 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v356 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """只回退新表；列扩展需用迁移前备份恢复。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v356 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for table in reversed(NEW_TABLES):
            if not _table_exists(conn, table):
                continue
            count = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            if count:
                print('[v356 rollback] REFUSED: %s 有 %d 行数据' % (table, count))
                return False
        conn.execute('BEGIN IMMEDIATE')
        for table in reversed(NEW_TABLES):
            if _table_exists(conn, table):
                conn.execute('DROP TABLE %s' % table)
                print('  - [DROP] 表 %s' % table)
        conn.commit()
        print('[v356 rollback] 已删除新表；列扩展与视图变更需用迁移前备份恢复')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v356 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
