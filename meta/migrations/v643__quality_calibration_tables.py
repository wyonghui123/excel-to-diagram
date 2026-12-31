# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按 YAML 声明用 SchemaGenerator 建表并播种枚举/编号/头类型（幂等）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的空表与种子（生产不执行 down migration）。
"""v643 — 设备校准主数据建表与字典/编号种子（P2-4a）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.2
范围:
  1. 新建两张表（表结构真源 = meta/schemas/equipment_calibration_spec.yaml /
     equipment_calibration.yaml，本迁移不手写 DDL，按声明用 SchemaGenerator 建表 + 索引）：
     · equipment_calibration_specs（校准规格/周期主数据）
     · equipment_calibrations（校准记录）
  2. 枚举播种（UD enum_types/enum_values）：
     · quality_calibration_spec_status（active / inactive）
     · quality_calibration_status（active / void）
     · quality_calibration_result（pass / fail / limited）
     · quality_calibration_cycle_unit（day / week / month / year）
  3. 编号序列：EQP_CAL（CAL-{DATE:yyyymm}-{SEQ:4}，date_field=calibrated_at）/
     EQP_CSPEC（CSP-{DATE:yyyymm}-{SEQ:4}，date_field=created_at）；
  4. 头类型（type_definitions header，绑定序列）：
     · equipment_calibration / EQP_CAL_STD
     · equipment_calibration_spec / EQP_CSPEC_STD

不变量:
  - 幂等：表/索引/枚举/序列/头类型已存在只打印 [SKIP]；
  - 回滚：表内有数据则保留表；种子按 code 精确删除。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v643__quality_calibration_tables'

#: (table_name, object_id)
TABLES = (
    ('equipment_calibration_specs', 'equipment_calibration_spec'),
    ('equipment_calibrations', 'equipment_calibration'),
)

_REQUIRED_TABLES = (
    'enum_types', 'enum_values', 'number_sequences', 'type_definitions',
)

ENUM_TYPES = (
    {
        'id': 'quality_calibration_spec_status',
        'name': '校准规格状态',
        'description': '设备校准规格启用状态（active 启用 / inactive 停用保留历史）',
        'values': (
            ('active', '启用', 'Active'),
            ('inactive', '停用', 'Inactive'),
        ),
    },
    {
        'id': 'quality_calibration_status',
        'name': '校准记录状态',
        'description': '设备校准记录状态（active 有效 / void 作废保留历史；不存 expired）',
        'values': (
            ('active', '有效', 'Active'),
            ('void', '已作废', 'Void'),
        ),
    },
    {
        'id': 'quality_calibration_result',
        'name': '校准结论',
        'description': '设备校准结论（pass 合格 / fail 不合格 / limited 限用）',
        'values': (
            ('pass', '合格', 'Pass'),
            ('fail', '不合格', 'Fail'),
            ('limited', '限用', 'Limited'),
        ),
    },
    {
        'id': 'quality_calibration_cycle_unit',
        'name': '校准周期单位',
        'description': '设备校准周期单位（月/年按月末截断计算下次到期日）',
        'values': (
            ('day', '日', 'Day'),
            ('week', '周', 'Week'),
            ('month', '月', 'Month'),
            ('year', '年', 'Year'),
        ),
    },
)

#: (code, name, pattern, date_field)
NUMBER_SEQUENCES = (
    ('EQP_CAL', '设备校准记录编号', 'CAL-{DATE:yyyymm}-{SEQ:4}', 'calibrated_at'),
    ('EQP_CSPEC', '设备校准规格编号', 'CSP-{DATE:yyyymm}-{SEQ:4}', 'created_at'),
)

#: (scope_bo, code, name, document_category, sequence_code)
HEADER_TYPES = (
    ('equipment_calibration', 'EQP_CAL_STD', '标准设备校准记录', 'standard', 'EQP_CAL'),
    ('equipment_calibration_spec', 'EQP_CSPEC_STD', '标准设备校准规格', 'standard',
     'EQP_CSPEC'),
)

_REQUIRED_COLUMNS = {
    'equipment_calibration_specs': {
        'id', 'spec_no', 'equipment_id', 'equipment_kind', 'cycle_value',
        'cycle_unit', 'first_due_days', 'standard_ref', 'method', 'tolerance',
        'is_required', 'status', 'note', 'tenant_id', 'uid',
    },
    'equipment_calibrations': {
        'id', 'calibration_no', 'equipment_id', 'calibration_spec_id',
        'calibrated_at', 'next_due_at', 'result', 'certificate_no', 'agency',
        'standard_ref', 'method', 'performed_by', 'environment', 'status',
        'evidence_ref', 'note', 'tenant_id',
    },
}

_REQUIRED_INDEXES = (
    'uq_equipment_calibration_spec_no',
    'uq_equipment_calibration_no',
    'uk_equipment_calibration_equip_date',
    'ix_equipment_calibration_equip_status_due',
    'ix_equipment_calibration_spec',
)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py']


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _generator(dialect: str = 'sqlite'):
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    return SchemaGenerator(dialect)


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
    _bootstrap()
    from meta.migrations._migration_schema import has_table
    return has_table(conn, name)


def _existing_columns(conn, table: str):
    checker = getattr(conn, 'schema_table_columns', None)
    if callable(checker):
        return list(checker(table))
    _bootstrap()
    from meta.migrations._migration_schema import table_columns
    return list(table_columns(conn, table))


def _has_index(conn, index_name: str) -> bool:
    _bootstrap()
    from meta.migrations._migration_schema import index_names
    for table, _object_id in TABLES:
        try:
            if index_name in set(index_names(conn, table)):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _one(conn, sql: str, params=()):
    cur = conn.execute(sql, tuple(params))
    return cur.fetchone()


# ────────────────────────────────────────────
# 子步骤
# ────────────────────────────────────────────

def _do_tables(conn, dialect: str = 'sqlite') -> None:
    generator = _generator(dialect)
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


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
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
            if _one(conn,
                    'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                    (type_id, code)):
                print('  - [SKIP] %s.%s 已存在' % (type_id, code))
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, ?)',
                (type_id, code, label, name_en, sort_order, _now()))
            print('  - [NEW] %s.%s' % (type_id, code))


def _do_numbering(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'number_sequences'):
        print('  - [SKIP] number_sequences 不存在')
        return
    for code, name, pattern, date_field in NUMBER_SEQUENCES:
        if _one(conn, 'SELECT 1 FROM number_sequences WHERE code = ?', (code,)):
            print('  - [SKIP] 编号序列 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO number_sequences (code, name, pattern, date_field, '
            'start_value, on_exhaust, status, description, created_at) '
            "VALUES (?, ?, ?, ?, 1, 'error', 'active', ?, ?)",
            (code, name, pattern, date_field,
             '设备校准编号（声明真源 meta/schemas/%s.yaml seeds.numbering）'
             % ('equipment_calibration' if code == 'EQP_CAL'
                else 'equipment_calibration_spec'),
             _now()))
        print('  - [NEW] 编号序列 %s（%s）' % (code, pattern))


def _do_header_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'type_definitions'):
        print('  - [SKIP] type_definitions 不存在')
        return
    for scope_bo, code, name, category, sequence_code in HEADER_TYPES:
        seq_row = _one(conn, 'SELECT id FROM number_sequences WHERE code = ?',
                       (sequence_code,)) if _table_exists(conn, 'number_sequences') else None
        if seq_row is None:
            raise RuntimeError('缺少编号序列 %s，无法登记头类型 %s'
                               % (sequence_code, code))
        if _one(conn,
                'SELECT 1 FROM type_definitions WHERE scope_bo = ? AND level = ? '
                'AND code = ?', (scope_bo, 'header', code)):
            print('  - [SKIP] 头类型 %s/%s 已存在' % (scope_bo, code))
            continue
        conn.execute(
            'INSERT INTO type_definitions (scope_bo, level, code, name, status, '
            'document_category, line_category, is_default, default_type_id, '
            "number_sequence_id) VALUES (?, 'header', ?, ?, 'active', ?, NULL, 0, NULL, ?)",
            (scope_bo, code, name, category, int(seq_row[0])))
        print('  - [NEW] 头类型 %s/%s → %s' % (scope_bo, code, sequence_code))


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上执行迁移（事务由调用方控制）。"""
    print('[v643] 开始: 设备校准主数据建表与字典/编号种子')
    _bootstrap()
    _do_tables(conn)
    _do_enums(conn)
    _do_numbering(conn)
    _do_header_types(conn)
    print('[v643] 完成')
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v643] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        _bootstrap()
        from meta.migrations._migration_schema import set_sqlite_foreign_keys
        set_sqlite_foreign_keys(conn, False)
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        set_sqlite_foreign_keys(conn, True)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v643] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True
    for table, required in _REQUIRED_COLUMNS.items():
        if not _table_exists(conn, table):
            print('[v643 verify] FAIL: 缺表 %s' % table)
            ok = False
            continue
        columns = set(_existing_columns(conn, table))
        missing = required - columns
        if missing:
            print('[v643 verify] FAIL: %s 缺列 %s' % (table, sorted(missing)))
            ok = False

    for index_name in _REQUIRED_INDEXES:
        if not _has_index(conn, index_name):
            print('[v643 verify] FAIL: 缺索引 %s' % index_name)
            ok = False

    if _table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values'):
        for item in ENUM_TYPES:
            type_id = item['id']
            if not _one(conn, 'SELECT 1 FROM enum_types WHERE id = ?', (type_id,)):
                print('[v643 verify] FAIL: 缺枚举类型 %s' % type_id)
                ok = False
                continue
            codes = {str(row[0]) for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id = ? AND is_active = 1',
                (type_id,)).fetchall()}
            expected = {value[0] for value in item['values']}
            if not expected <= codes:
                print('[v643 verify] FAIL: %s 缺枚举值 %s'
                      % (type_id, sorted(expected - codes)))
                ok = False

    if _table_exists(conn, 'number_sequences'):
        for code, _name, pattern, date_field in NUMBER_SEQUENCES:
            row = _one(
                conn,
                'SELECT pattern, date_field, status FROM number_sequences '
                'WHERE code = ?', (code,))
            if not row:
                print('[v643 verify] FAIL: 缺编号序列 %s' % code)
                ok = False
                continue
            if str(row[0]) != pattern or str(row[1]) != date_field or \
                    str(row[2]) != 'active':
                print('[v643 verify] FAIL: 编号序列 %s 配置不符 -> %s/%s/%s'
                      % (code, row[0], row[1], row[2]))
                ok = False

    if _table_exists(conn, 'type_definitions'):
        for scope_bo, code, _name, _category, sequence_code in HEADER_TYPES:
            row = _one(
                conn,
                'SELECT td.number_sequence_id, ns.code '
                'FROM type_definitions td '
                'LEFT JOIN number_sequences ns ON ns.id = td.number_sequence_id '
                "WHERE td.scope_bo = ? AND td.level = 'header' AND td.code = ? "
                "AND td.status = 'active'", (scope_bo, code))
            if not row:
                print('[v643 verify] FAIL: 缺头类型 %s/%s' % (scope_bo, code))
                ok = False
            elif str(row[1]) != sequence_code:
                print('[v643 verify] FAIL: 头类型 %s/%s 未绑定序列 %s（实际 %s）'
                      % (scope_bo, code, sequence_code, row[1]))
                ok = False
    return ok


def verify_conn(conn: sqlite3.Connection) -> bool:
    ok = _verify_rows(conn)
    print('[v643 verify]', 'PASS' if ok else 'FAIL')
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v643 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn: sqlite3.Connection) -> bool:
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

    if _table_exists(conn, 'type_definitions'):
        for scope_bo, code, _name, _category, _sequence_code in HEADER_TYPES:
            conn.execute(
                "DELETE FROM type_definitions WHERE scope_bo = ? "
                "AND level = 'header' AND code = ?", (scope_bo, code))
        print('  - [DELETE] 头类型 %s'
              % ', '.join(code for _s, code, *_r in HEADER_TYPES))

    if _table_exists(conn, 'number_sequences'):
        for code, _name, _pattern, _date_field in NUMBER_SEQUENCES:
            conn.execute('DELETE FROM number_sequences WHERE code = ?', (code,))
        print('  - [DELETE] 编号序列 %s'
              % ', '.join(code for code, *_r in NUMBER_SEQUENCES))

    if _table_exists(conn, 'enum_values'):
        for item in ENUM_TYPES:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?',
                         (item['id'],))
        if _table_exists(conn, 'enum_types'):
            for item in ENUM_TYPES:
                conn.execute('DELETE FROM enum_types WHERE id = ?',
                             (item['id'],))
        print('  - [DELETE] 枚举 %s'
              % ', '.join(item['id'] for item in ENUM_TYPES))

    print('[v643 rollback] 完成')
    return True


def rollback(db_path) -> bool:
    """回滚：表内有数据则保留表；枚举/序列/头类型按种子精确删除。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v643 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v643 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：按 YAML 声明建表/索引并补种枚举/编号/头类型。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    _do_tables(conn, dialect='postgresql')
    _do_enums(conn)
    _do_numbering(conn)
    _do_header_types(conn)
    return True


downgrade = rollback


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v643 设备校准主数据建表与字典种子')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify,
               'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
