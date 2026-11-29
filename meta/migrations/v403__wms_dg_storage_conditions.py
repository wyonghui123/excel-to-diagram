# -*- coding: utf-8 -*-
"""[作业层规则模型 2026-11-29] 危险品与存储条件（W10）

依据:
  docs/specs/spec-wms-work-execution-impl-2026-11-23.md §15.5.1 / SOT-29 / SOT-36

内容:
  1) 建表 `storage_conditions`（温区标准字典）与 `dangerous_goods`
     （物料危险品属性 1:1 扩展），DDL 与 `generated_schema.sql` 完全一致；
  2) 加列：
       items.storage_condition_id             INTEGER          物料要求温区（权威）
       location_classes.storage_condition_id  INTEGER          库位分类可提供温区
       location_classes.is_capacity_override  INTEGER NOT NULL DEFAULT 0
  3) 播种 W10 的 2 个参数（默认 off，零行为突变）：
       asset.wms.dg_segregation_mode     string  off
       asset.wms.storage_condition_mode  string  off

单一真源:
  参数码 / 名称 / 域 / 类型 / 默认值取自 `meta/core/asset_rule_params.py` 的
  `PARAMETERS`；表结构以 `python -m meta.tools.sync_schema --generate` 输出为准。

不变量:
  幂等：建表 / 索引 / 加列全部先探测后执行，参数按 (tenant_id, code) 先查后写；
  `downgrade` 只回收本次参数，不删表、不删列（只增不回溯）。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v403__wms_dg_storage_conditions'

TENANT_ID = 1

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core.asset_rule_params import (  # noqa: E402
    PARAM_WMS_DG_SEGREGATION_MODE,
    PARAM_WMS_STORAGE_CONDITION_MODE,
    PARAMETERS,
)

MIGRATION_CODES = (
    PARAM_WMS_DG_SEGREGATION_MODE,
    PARAM_WMS_STORAGE_CONDITION_MODE,
)

# 与 generated_schema.sql 逐字对齐（仅去注释）
CREATE_STORAGE_CONDITIONS = """
CREATE TABLE IF NOT EXISTS storage_conditions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) UNIQUE NOT NULL,
    name VARCHAR(60) NOT NULL,
    temp_min REAL,
    temp_max REAL,
    humidity_max REAL,
    is_temp_controlled INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME
)
"""

CREATE_DANGEROUS_GOODS = """
CREATE TABLE IF NOT EXISTS dangerous_goods (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER UNIQUE NOT NULL,
    un_no VARCHAR(10),
    hazard_class VARCHAR(20) NOT NULL,
    packing_group VARCHAR(10),
    segregation_group VARCHAR(20) NOT NULL,
    created_at DATETIME,
    updated_at DATETIME
)
"""

INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_storage_condition_code '
    'ON storage_conditions(code)',
    'CREATE INDEX IF NOT EXISTS idx_storage_condition_status '
    'ON storage_conditions(status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_dangerous_goods_item '
    'ON dangerous_goods(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_dangerous_goods_hazard_class '
    'ON dangerous_goods(hazard_class)',
)

# (表, 列, 列定义)
ADDED_COLUMNS = (
    ('items', 'storage_condition_id', 'INTEGER'),
    ('location_classes', 'storage_condition_id', 'INTEGER'),
    ('location_classes', 'is_capacity_override',
     'INTEGER NOT NULL DEFAULT 0'),
)


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    if not _table_exists(conn, table):
        return False
    rows = conn.execute('PRAGMA table_info(%s)' % table).fetchall()
    return any(row[1] == column for row in rows)


def _target(code: str):
    for item in PARAMETERS:
        if item[0] == code:
            return item
    raise RuntimeError('参数未注册: %s' % code)


def _do_parameters(conn: sqlite3.Connection, code: str) -> None:
    name, domain, value_type, default_value, desc = _target(code)[1:]
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
        (TENANT_ID, code)).fetchone()
    if row:
        conn.execute(
            'UPDATE control_parameter_defs SET name=?, domain=?, value_type=?, '
            'default_value=?, description=? WHERE id=?',
            (name, domain, value_type, default_value, desc, row[0]))
        print('  - [SYNC] 参数 %s' % code)
        return
    conn.execute(
        'INSERT INTO control_parameter_defs (code, name, domain, value_type, '
        'default_value, description, status, created_at, tenant_id) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (code, name, domain, value_type, default_value, desc, _now(), TENANT_ID))
    print('  - [NEW] 参数 %s' % code)


def _do_parameter_values(conn: sqlite3.Connection, code: str) -> None:
    default_value = _target(code)[4]
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
        (TENANT_ID, code)).fetchone()
    if not row:
        raise RuntimeError('参数定义缺失: %s' % code)
    def_id = row[0]
    value_row = conn.execute(
        'SELECT id FROM control_parameter_values WHERE control_parameter_id=? '
        'AND tenant_id=? AND org_id IS NULL AND document_type_id IS NULL '
        'AND line_type_id IS NULL AND item_group_id IS NULL',
        (def_id, TENANT_ID)).fetchone()
    if value_row:
        conn.execute(
            "UPDATE control_parameter_values SET value=?, status='active' "
            'WHERE id=?', (default_value, value_row[0]))
        print('  - [SYNC] 参数值 %s' % code)
        return
    conn.execute(
        'INSERT INTO control_parameter_values (control_parameter_id, '
        'specificity_rank, value, status, created_at, tenant_id) '
        "VALUES (?, 100, ?, 'active', ?, ?)",
        (def_id, default_value, _now(), TENANT_ID))
    print('  - [NEW] 参数值 %s' % code)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v403] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v403] 开始: 危险品与存储条件')
        conn.execute('BEGIN IMMEDIATE')
        if not _table_exists(conn, 'control_parameter_defs'):
            raise RuntimeError('control_parameter_defs 不存在')
        if not _table_exists(conn, 'control_parameter_values'):
            raise RuntimeError('control_parameter_values 不存在')

        conn.execute(CREATE_STORAGE_CONDITIONS)
        print('  - [DDL] storage_conditions')
        conn.execute(CREATE_DANGEROUS_GOODS)
        print('  - [DDL] dangerous_goods')
        for sql in INDEXES:
            conn.execute(sql)
        print('  - [DDL] 索引 x%d' % len(INDEXES))

        for table, column, definition in ADDED_COLUMNS:
            if not _table_exists(conn, table):
                raise RuntimeError('%s 不存在' % table)
            if _column_exists(conn, table, column):
                print('  - [SYNC] 列 %s.%s' % (table, column))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                         % (table, column, definition))
            print('  - [NEW] 列 %s.%s' % (table, column))

        for code in MIGRATION_CODES:
            _do_parameters(conn, code)
            _do_parameter_values(conn, code)
        conn.commit()
        print('[v403] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v403] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v403 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for table in ('storage_conditions', 'dangerous_goods'):
            if not _table_exists(conn, table):
                print('[v403 verify] FAIL: 缺表 %s' % table)
                return False
        for table, column, _definition in ADDED_COLUMNS:
            if not _column_exists(conn, table, column):
                print('[v403 verify] FAIL: 缺列 %s.%s' % (table, column))
                return False
        for code in MIGRATION_CODES:
            _n, domain, value_type, default_value, _d = _target(code)[1:]
            row = conn.execute(
                'SELECT id, domain, value_type, default_value, status '
                'FROM control_parameter_defs WHERE tenant_id=? AND code=?',
                (TENANT_ID, code)).fetchone()
            if not row:
                print('[v403 verify] FAIL: 缺参数 %s' % code)
                return False
            if (row[1] != domain or row[2] != value_type or row[4] != 'active'
                    or str(row[3]) != str(default_value)):
                print('[v403 verify] FAIL: 参数定义不符 %s' % code)
                return False
            value_row = conn.execute(
                'SELECT value, status FROM control_parameter_values '
                'WHERE control_parameter_id=? AND tenant_id=? AND org_id IS NULL '
                'AND document_type_id IS NULL AND line_type_id IS NULL '
                'AND item_group_id IS NULL', (row[0], TENANT_ID)).fetchone()
            if not value_row:
                print('[v403 verify] FAIL: 缺全局参数值 %s' % code)
                return False
            if str(value_row[0]) != str(default_value) or value_row[1] != 'active':
                print('[v403 verify] FAIL: 全局参数值不符 %s' % code)
                return False
        print('[v403 verify]', 'PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v403 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for code in MIGRATION_CODES:
            row = conn.execute(
                'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
                (TENANT_ID, code)).fetchone()
            if not row:
                continue
            def_id = row[0]
            conn.execute(
                'DELETE FROM control_parameter_values WHERE control_parameter_id=? '
                'AND org_id IS NULL AND document_type_id IS NULL '
                'AND line_type_id IS NULL AND item_group_id IS NULL', (def_id,))
            left = conn.execute(
                'SELECT 1 FROM control_parameter_values WHERE control_parameter_id=? '
                'LIMIT 1', (def_id,)).fetchone()
            if not left:
                conn.execute('DELETE FROM control_parameter_defs WHERE id=?', (def_id,))
        conn.commit()
        print('[v403 rollback] 完成（表 / 列保留，只回收参数）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v403 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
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