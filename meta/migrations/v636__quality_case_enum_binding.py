# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐质量议题 UD 枚举并绑定 case_types(QUALITY)（零 DDL）。
"""v636 — 质量议题 UD 代码目录（P1 T-Q6 枚举种子 + 绑定）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §4.7 T-Q6 / §10.4 阶段5
范围（零 DDL，数据行对齐，可重复执行）:
  1. 新增枚举类型 quality_nonconformance_reason（不合格原因）与
     quality_defect_code（缺陷代码）及 enum_values（基线目录，业务可在枚举主数据维护）；
  2. 绑定 case_types(QUALITY).reason_enum_type_id = quality_nonconformance_reason、
     defect_enum_type_id = quality_defect_code（原为 NULL）。

回滚（rollback）：case_types(QUALITY) 两列复位 NULL 并删除新增枚举类型/值。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

CASE_TYPE_CODE = 'QUALITY'
REASON_ENUM_TYPE = 'quality_nonconformance_reason'
DEFECT_ENUM_TYPE = 'quality_defect_code'

ENUM_TYPES: Tuple[Dict[str, Any], ...] = (
    {
        'id': REASON_ENUM_TYPE,
        'name': '质量不合格原因',
        'description': '质量议题/不合格原因码（case_types(QUALITY).reason_enum_type_id 取值）',
        'values': (
            ('incoming_material', '来料不良', 'Incoming Material'),
            ('process_deviation', '过程偏差', 'Process Deviation'),
            ('supplier_issue', '供应商问题', 'Supplier Issue'),
            ('equipment_failure', '设备故障', 'Equipment Failure'),
            ('human_error', '人员操作', 'Human Error'),
            ('other', '其他', 'Other'),
        ),
    },
    {
        'id': DEFECT_ENUM_TYPE,
        'name': '质量缺陷代码',
        'description': '质量议题/缺陷代码（case_types(QUALITY).defect_enum_type_id 取值）',
        'values': (
            ('appearance', '外观不良', 'Appearance'),
            ('dimension', '尺寸偏差', 'Dimension'),
            ('performance', '性能不达标', 'Performance'),
            ('packaging', '包装破损', 'Packaging'),
            ('labeling', '标识错误', 'Labeling'),
            ('material', '材质不符', 'Material'),
            ('other', '其他', 'Other'),
        ),
    },
)

_REQUIRED_TABLES = ('enum_types', 'enum_values', 'case_types')


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py']


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn, table: str) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(table))
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row is not None


def _rows(conn, sql: str, params: Sequence[Any] = ()) -> List[tuple]:
    cur = conn.execute(sql, tuple(params))
    return list(cur.fetchall() or [])


def _one(conn, sql: str, params: Sequence[Any] = ()) -> Optional[tuple]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def _apply(conn) -> dict:
    missing = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing))
    if not _one(conn, 'SELECT id FROM case_types WHERE code=?', (CASE_TYPE_CODE,)):
        raise RuntimeError('缺少 case_types(%s) 行' % CASE_TYPE_CODE)

    for item in ENUM_TYPES:
        type_id = item['id']
        if not _one(conn, 'SELECT 1 FROM enum_types WHERE id=?', (type_id,)):
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, ?)",
                (type_id, item['name'], item['description'], _now()))
        for sort_order, (code, label, name_en) in enumerate(item['values'], start=1):
            if _one(conn, 'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)):
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, ?)',
                (type_id, code, label, name_en, sort_order, _now()))

    conn.execute(
        'UPDATE case_types SET reason_enum_type_id=?, defect_enum_type_id=? '
        'WHERE code=?',
        (REASON_ENUM_TYPE, DEFECT_ENUM_TYPE, CASE_TYPE_CODE))
    return {'enum_types': len(ENUM_TYPES)}


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v636] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v636] 完成: 枚举类型=%s case_types(%s) 已绑定原因/缺陷枚举'
              % (result['enum_types'], CASE_TYPE_CODE))
        return True
    except Exception as error:
        conn.rollback()
        print('[v636] 失败: %s' % error)
        raise
    finally:
        conn.close()


def _verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v636 verify] FAIL: %s' % '; '.join(problems))
        return False
    for item in ENUM_TYPES:
        type_id = item['id']
        if not _one(conn, 'SELECT 1 FROM enum_types WHERE id=?', (type_id,)):
            problems.append('缺枚举类型 %s' % type_id)
            continue
        rows = _rows(conn, 'SELECT code FROM enum_values WHERE enum_type_id=?',
                     (type_id,))
        codes = {str(row[0]) for row in rows}
        expected = {value[0] for value in item['values']}
        if not expected <= codes:
            problems.append('%s 缺枚举值 %s' % (type_id, sorted(expected - codes)))
    row = _one(
        conn,
        'SELECT reason_enum_type_id, defect_enum_type_id FROM case_types '
        'WHERE code=?', (CASE_TYPE_CODE,))
    if row is None:
        problems.append('缺 case_types(%s)' % CASE_TYPE_CODE)
    elif row[0] != REASON_ENUM_TYPE or row[1] != DEFECT_ENUM_TYPE:
        problems.append('case_types(%s) 绑定不一致: %s' % (CASE_TYPE_CODE, row))
    if problems:
        print('[v636 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v636 verify] PASS')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v636 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        conn.execute(
            'UPDATE case_types SET reason_enum_type_id=NULL, '
            'defect_enum_type_id=NULL WHERE code=?', (CASE_TYPE_CODE,))
        for item in ENUM_TYPES:
            type_id = item['id']
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
            conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
        conn.commit()
        print('[v636 rollback] 完成（case_types(%s) 枚举绑定复位 NULL）'
              % CASE_TYPE_CODE)
        return True
    except Exception as error:
        conn.rollback()
        print('[v636 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v636 pg] 失败: %s' % error)
        return False


downgrade = rollback
