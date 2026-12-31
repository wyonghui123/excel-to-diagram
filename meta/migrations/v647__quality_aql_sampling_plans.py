# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按 YAML 声明用 SchemaGenerator 建表、扩列并播种 AQL 基线方案（幂等）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新建/扩列对象与种子（生产不执行 down migration）。
"""v647 — AQL 抽样方案主数据建表、选择器/快照扩列与基线种子（P2-5 / T-Q8 P2-B1）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.3 P2-B1
范围:
  1. 新建 sampling_plans（表结构真源 = meta/schemas/sampling_plan.yaml，
     本迁移不手写 DDL，按声明用 SchemaGenerator 建表 + 索引）；
  2. 枚举播种（UD enum_types/enum_values）：
     · quality_aql_inspection_level（I / II / III / S1 / S2 / S3 / S4）
     · quality_sampling_plan_status（active / inactive）
  3. 追加选择器/快照物理列（additive DDL，与 generated_schema.sql 同口径）：
     · inspection_plans：sampling_standard_code / sampling_standard_edition /
       inspection_level / aql
     · inspection_plan_lines：同上 4 列（行覆盖，空 = 继承计划头）
     · inspections：sampling_standard_code / sampling_standard_edition /
       inspection_level / aql / sample_size_code / accept_number / reject_number
  4. 种子：ANSI/ASQ Z1.4-2003 一般检验水平 II、单次正常抽样、AQL 0.65/1.0/1.5/2.5/4.0，
     15 个批量区间 × 5 个 AQL = 75 行（基线数据待业务复核）。

不变量:
  - 幂等：表/索引/枚举/列/种子按主键探测，已存在即 [SKIP]；
  - 运行时代码不内置 AQL 数值表：本文件是唯一基线种子真源，但解析只查 sampling_plans；
  - 回滚：空表才 DROP sampling_plans，非空保留；枚举按 code 精确删除；
    扩列仅开发/测试库尝试 DROP COLUMN。
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

MIGRATION_NAME = 'v647__quality_aql_sampling_plans'

STANDARD_CODE = 'ANSI_Z1_4'
STANDARD_EDITION = '2003'
INSPECTION_LEVEL = 'II'
SEED_NOTE = ('ANSI/ASQ Z1.4-2003 Table I/II-A 单次正常检验基线（一般水平 II，AQL 0.65/1.0/1.5/2.5/4.0）；'
             '版本与数值待业务复核')

# ── ANSI/ASQ Z1.4-2003 Table II-A 基线构造（仅本迁移种子用，运行时禁止复用） ──
CODE_ORDER: Tuple[str, ...] = (
    'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'J', 'K', 'L', 'M', 'N', 'P', 'Q', 'R')
SAMPLE_SIZES: Dict[str, int] = {
    'A': 2, 'B': 3, 'C': 5, 'D': 8, 'E': 13, 'F': 20, 'G': 32, 'H': 50,
    'J': 80, 'K': 125, 'L': 200, 'M': 315, 'N': 500, 'P': 800, 'Q': 1250, 'R': 2000,
}
#: 各码字 Ac=0 起始列索引（AQL 序列 0.010 起，列索引 0 = 0.010）
START_AQL_INDEX: Dict[str, int] = {
    'A': 16, 'B': 15, 'C': 14, 'D': 13, 'E': 12, 'F': 11, 'G': 10, 'H': 9,
    'J': 8, 'K': 7, 'L': 6, 'M': 5, 'N': 4, 'P': 3, 'Q': 2, 'R': 1,
}
#: AQL 序列 → 列索引（仅基线 5 列）
AQL_COLUMN_INDEX: Dict[str, int] = {'0.65': 9, '1.0': 10, '1.5': 11, '2.5': 12, '4.0': 13}
#: 通用 (Ac, Re) 对序列
AC_PAIRS: Tuple[Tuple[int, int], ...] = (
    (0, 1), (1, 2), (2, 3), (3, 4), (5, 6), (7, 8), (10, 11), (14, 15),
    (21, 22), (30, 31), (44, 45), (65, 66), (95, 96), (143, 144),
)
AQL_BASELINE: Tuple[str, ...] = ('0.65', '1.0', '1.5', '2.5', '4.0')
#: General Level II 批量区间 → 码字（闭区间；末区间 lot_qty_max=null）
LOT_LEVEL_II: Tuple[Tuple[str, int, int | None], ...] = (
    ('A', 2, 8), ('B', 9, 15), ('C', 16, 25), ('D', 26, 50), ('E', 51, 90),
    ('F', 91, 150), ('G', 151, 280), ('H', 281, 500), ('J', 501, 1200),
    ('K', 1201, 3200), ('L', 3201, 10000), ('M', 10001, 35000),
    ('N', 35001, 150000), ('P', 150001, 500000), ('Q', 500001, None),
)

#: (table_name, object_id)
TABLES = (
    ('sampling_plans', 'sampling_plan'),
)

ENUM_TYPES = (
    {
        'id': 'quality_aql_inspection_level',
        'name': 'AQL 检验水平',
        'description': 'AQL 抽样检验水平（一般 I/II/III 与特殊 S1~S4）',
        'values': (
            ('I', '一般 I', 'General I'),
            ('II', '一般 II', 'General II'),
            ('III', '一般 III', 'General III'),
            ('S1', '特殊 S1', 'Special S1'),
            ('S2', '特殊 S2', 'Special S2'),
            ('S3', '特殊 S3', 'Special S3'),
            ('S4', '特殊 S4', 'Special S4'),
        ),
    },
    {
        'id': 'quality_sampling_plan_status',
        'name': 'AQL 抽样方案状态',
        'description': 'AQL 抽样方案行状态（active 启用 / inactive 停用保留历史）',
        'values': (
            ('active', '启用', 'Active'),
            ('inactive', '停用', 'Inactive'),
        ),
    },
)

#: 表 → ((列定义 SQL, 列名), ...)
_INSPECTION_LEVEL_DDL = (
    "inspection_level VARCHAR(16) "
    "CHECK (inspection_level IN ('I', 'II', 'III', 'S1', 'S2', 'S3', 'S4'))"
)

EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'inspection_plans': (
        ('sampling_standard_code VARCHAR(32)', 'sampling_standard_code'),
        ('sampling_standard_edition VARCHAR(32)', 'sampling_standard_edition'),
        (_INSPECTION_LEVEL_DDL, 'inspection_level'),
        ('aql REAL', 'aql'),
    ),
    'inspection_plan_lines': (
        ('sampling_standard_code VARCHAR(32)', 'sampling_standard_code'),
        ('sampling_standard_edition VARCHAR(32)', 'sampling_standard_edition'),
        (_INSPECTION_LEVEL_DDL, 'inspection_level'),
        ('aql REAL', 'aql'),
    ),
    'inspections': (
        ('sampling_standard_code VARCHAR(32)', 'sampling_standard_code'),
        ('sampling_standard_edition VARCHAR(32)', 'sampling_standard_edition'),
        (_INSPECTION_LEVEL_DDL, 'inspection_level'),
        ('aql REAL', 'aql'),
        ('sample_size_code VARCHAR(8)', 'sample_size_code'),
        ('accept_number INTEGER', 'accept_number'),
        ('reject_number INTEGER', 'reject_number'),
    ),
}

_REQUIRED_COLUMNS = {
    'sampling_plans': {
        'id', 'standard_code', 'standard_edition', 'inspection_level', 'aql',
        'lot_qty_min', 'lot_qty_max', 'sample_size_code', 'sample_size',
        'accept_number', 'reject_number', 'status', 'note', 'tenant_id', 'uid',
    },
    'inspection_plans': {
        'sampling_standard_code', 'sampling_standard_edition', 'inspection_level', 'aql',
    },
    'inspection_plan_lines': {
        'sampling_standard_code', 'sampling_standard_edition', 'inspection_level', 'aql',
    },
    'inspections': {
        'sampling_standard_code', 'sampling_standard_edition', 'inspection_level', 'aql',
        'sample_size_code', 'accept_number', 'reject_number',
    },
}

_REQUIRED_INDEXES = (
    'uq_sampling_plan_interval',
    'ix_sampling_plan_lookup',
)


def build_seed_rows() -> List[dict]:
    """构造 75 行基线种子（ANSI/ASQ Z1.4-2003 一般水平 II 单次正常）。"""
    rows: List[dict] = []
    for row_code, lot_min, lot_max in LOT_LEVEL_II:
        start = START_AQL_INDEX[row_code]
        for aql_key in AQL_BASELINE:
            col = AQL_COLUMN_INDEX[aql_key]
            if col >= start:
                effective = row_code
                pair_index = col - start
            else:
                effective = next(
                    (code for code in CODE_ORDER if START_AQL_INDEX[code] == col),
                    None)
                if effective is None:
                    raise RuntimeError('无法定位 AQL 码字: row=%s aql=%s' % (row_code, aql_key))
                pair_index = 0
            accept, reject = AC_PAIRS[pair_index]
            rows.append({
                'standard_code': STANDARD_CODE,
                'standard_edition': STANDARD_EDITION,
                'inspection_level': INSPECTION_LEVEL,
                'aql': float(aql_key),
                'lot_qty_min': lot_min,
                'lot_qty_max': lot_max,
                'sample_size_code': effective,
                'sample_size': SAMPLE_SIZES[effective],
                'accept_number': accept,
                'reject_number': reject,
                'status': 'active',
                'note': SEED_NOTE,
            })
    return rows


SEED_ROWS = build_seed_rows()


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _generator():
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    return SchemaGenerator('sqlite')


def _object_by_table(table: str):
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'table_name', None) == table:
            return obj
    raise RuntimeError('声明缺对象: %s' % table)


def _table_exists(conn, name: str) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(name))
    if hasattr(conn, 'execute'):
        m = getattr(conn, 'schema_has_table', None)
        if callable(m):
            return bool(m(name))
    from meta.migrations._migration_schema import has_table
    try:
        return bool(has_table(conn, name))
    except Exception:  # noqa: BLE001
        return False


def _columns(conn, table: str) -> set:
    getter = getattr(conn, 'schema_table_columns', None)
    if callable(getter):
        return set(getter(table))
    try:
        from meta.migrations._migration_schema import table_columns
        return set(table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _one(conn, sql: str, params=()):
    cur = conn.execute(sql, tuple(params))
    if hasattr(cur, 'fetchone'):
        return cur.fetchone()
    return None


def _do_tables(conn) -> None:
    generator = _generator()
    for table, _object_id in TABLES:
        if _table_exists(conn, table):
            print('  - [SKIP] 表 %s 已存在' % table)
            continue
        obj = _object_by_table(table)
        create_sql = generator.generate_create_table(obj)
        if not create_sql:
            raise RuntimeError('生成 DDL 为空: %s' % table)
        conn.execute(create_sql)
        for index_sql in generator.generate_create_index(obj):
            if index_sql and index_sql.strip():
                conn.execute(index_sql)
        print('  - [NEW] 表 %s（含索引）' % table)


def _do_columns(conn) -> None:
    for table, columns in EXTEND_COLUMNS.items():
        if not _table_exists(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = _columns(conn, table)
        for ddl, name in columns:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, ddl))
            print('  - [NEW] %s.%s' % (table, name))


def _do_enums(conn) -> None:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('  - [SKIP] 缺平台字典表（新库由快照建表）')
        return
    for item in ENUM_TYPES:
        type_id = item['id']
        if not _one(conn, 'SELECT 1 FROM enum_types WHERE id = ?', (type_id,)):
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, ?)",
                (type_id, item['name'], item['description'], _now()))
            print('  - [NEW] 枚举类型 %s' % type_id)
        else:
            print('  - [SKIP] 枚举类型 %s 已存在' % type_id)
        for sort_order, (code, label, name_en) in enumerate(item['values'], start=1):
            if _one(conn, 'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                    (type_id, code)):
                print('  - [SKIP] %s.%s 已存在' % (type_id, code))
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, ?)',
                (type_id, code, label, name_en, sort_order, _now()))
            print('  - [NEW] %s.%s' % (type_id, code))


def _do_seed(conn) -> None:
    if not _table_exists(conn, 'sampling_plans'):
        print('  - [SKIP] sampling_plans 不存在')
        return
    inserted = 0
    for row in SEED_ROWS:
        exists = _one(
            conn,
            'SELECT 1 FROM sampling_plans WHERE standard_code=? AND standard_edition=? '
            'AND inspection_level=? AND aql=? AND lot_qty_min=?',
            (row['standard_code'], row['standard_edition'], row['inspection_level'],
             row['aql'], row['lot_qty_min']))
        if exists:
            continue
        conn.execute(
            'INSERT INTO sampling_plans (standard_code, standard_edition, inspection_level, '
            'aql, lot_qty_min, lot_qty_max, sample_size_code, sample_size, '
            'accept_number, reject_number, status, note, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (row['standard_code'], row['standard_edition'], row['inspection_level'],
             row['aql'], row['lot_qty_min'], row['lot_qty_max'], row['sample_size_code'],
             row['sample_size'], row['accept_number'], row['reject_number'],
             row['note'], _now()))
        inserted += 1
    print('  - [SEED] sampling_plans 新增 %d 行（基线总计 %d 行）'
          % (inserted, len(SEED_ROWS)))


def migrate_conn(conn) -> bool:
    _do_tables(conn)
    _do_columns(conn)
    _do_enums(conn)
    _do_seed(conn)
    return True


def requires_tables() -> list:
    return ['enum_types', 'enum_values', 'inspection_plans',
            'inspection_plan_lines', 'inspections']


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py']


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v647] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v647] 开始: AQL 抽样方案建表/扩列/枚举/基线种子')
        from meta.migrations._migration_schema import set_sqlite_foreign_keys
        set_sqlite_foreign_keys(conn, False)
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        set_sqlite_foreign_keys(conn, True)
        print('[v647] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v647] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn) -> bool:
    ok = True
    for table, required in _REQUIRED_COLUMNS.items():
        if not _table_exists(conn, table):
            print('[v647 verify] FAIL: 缺表 %s' % table)
            ok = False
            continue
        missing = required - _columns(conn, table)
        if missing:
            print('[v647 verify] FAIL: %s 缺列 %s' % (table, sorted(missing)))
            ok = False
    from meta.migrations._migration_schema import index_names
    existing_indexes = set(index_names(conn, 'sampling_plans'))
    for index_name in _REQUIRED_INDEXES:
        if index_name not in existing_indexes:
            print('[v647 verify] FAIL: 缺索引 %s' % index_name)
            ok = False
    if _table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values'):
        for item in ENUM_TYPES:
            type_id = item['id']
            if not _one(conn, 'SELECT 1 FROM enum_types WHERE id = ?', (type_id,)):
                print('[v647 verify] FAIL: 缺枚举类型 %s' % type_id)
                ok = False
                continue
            cur = conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=? AND is_active=1',
                (type_id,))
            codes = {str(row[0]) for row in cur.fetchall()}
            expected = {value[0] for value in item['values']}
            if not expected <= codes:
                print('[v647 verify] FAIL: %s 缺枚举值 %s'
                      % (type_id, sorted(expected - codes)))
                ok = False
    if _table_exists(conn, 'sampling_plans'):
        cur = conn.execute(
            'SELECT standard_code, standard_edition, inspection_level, aql, lot_qty_min, '
            'lot_qty_max, sample_size_code, sample_size, accept_number, reject_number, '
            "status FROM sampling_plans WHERE standard_code=? AND standard_edition=? "
            "AND inspection_level=? AND note LIKE 'ANSI/ASQ Z1.4-2003%'",
            (STANDARD_CODE, STANDARD_EDITION, INSPECTION_LEVEL))
        actual = {}
        for row in cur.fetchall():
            key = (float(row[3]), int(row[4]))
            actual[key] = (row[5], row[6], int(row[7]), int(row[8]), int(row[9]), row[10])
        for row in SEED_ROWS:
            key = (row['aql'], row['lot_qty_min'])
            expected = (row['lot_qty_max'], row['sample_size_code'], row['sample_size'],
                        row['accept_number'], row['reject_number'], row['status'])
            if key not in actual:
                print('[v647 verify] FAIL: 缺种子行 aql=%s lot_min=%s' % key)
                ok = False
            elif actual[key] != expected:
                print('[v647 verify] FAIL: 种子行不符 aql=%s lot_min=%s -> %s'
                      % (key[0], key[1], actual[key]))
                ok = False
    return ok


def verify_conn(conn) -> bool:
    ok = _verify_rows(conn)
    print('[v647 verify]', 'PASS' if ok else 'FAIL')
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v647 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    """在已打开连接上回滚（事务由调用方控制）。"""
    for table, _object_id in TABLES:
        if not _table_exists(conn, table):
            continue
        used = conn.execute('SELECT 1 FROM %s LIMIT 1' % table).fetchone()
        if used:
            print('  - [KEEP] 表 %s 已有数据，跳过删除' % table)
        else:
            conn.execute('DROP TABLE %s' % table)
            print('  - [DROP] 表 %s' % table)
    if _table_exists(conn, 'enum_values'):
        for item in ENUM_TYPES:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?', (item['id'],))
        if _table_exists(conn, 'enum_types'):
            for item in ENUM_TYPES:
                conn.execute('DELETE FROM enum_types WHERE id = ?', (item['id'],))
        print('  - [DELETE] 枚举 %s' % ', '.join(item['id'] for item in ENUM_TYPES))
    for table, columns in EXTEND_COLUMNS.items():
        if not _table_exists(conn, table):
            continue
        existing = _columns(conn, table)
        for _ddl, name in columns:
            if name not in existing:
                continue
            try:
                conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
                print('  - [DROP] %s.%s' % (table, name))
            except Exception as exc:  # noqa: BLE001
                print('  ! 无法删除 %s.%s（%s），保留' % (table, name, exc))
    print('[v647 rollback] 完成')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v647 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v647 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


downgrade = rollback


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v647 AQL 抽样方案主数据建表与基线种子')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
