# -*- coding: utf-8 -*-
"""[运输域规则模型 2026-11-28] 运输参数种子（P0-2）

依据:
  docs/specs/spec-tm-rule-model-2026-11-28.md §4.1 / §8 P0-2

内容:
  `control_parameter_defs` + `control_parameter_values`：只播种 P0 的 7 个
  「模式/开关/阈值」参数，默认值全部维持现状（off / true / 0），上线零行为突变：
    - asset.transport.appointment_conflict_mode     string  off
    - asset.transport.appointment_window_minutes    int     0
    - asset.transport.seal_required                 bool    true
    - asset.transport.discrepancy_reason_required   bool    true
    - asset.transport.dock_capacity_mode            string  off
    - asset.transport.dock_capacity_per_slot        int     0
    - asset.transport.ship_over_tolerance_pct       decimal 0
  P3 预留的 8 个参数（差异/签收/运费容差、再招标、不相容、变更重算）**本迁移不播种**，
  随数据模型扩展落地时另配迁移，避免死参数。

单一真源:
  参数码 / 名称 / 域 / 类型 / 默认值全部取自 `meta/core/asset_rule_params.py`
  的 `PARAMETERS`，本文件不重复写默认值。

不变量:
  幂等：按业务键 (tenant_id, code) 与全局维度先查后写，重复执行 [SYNC]；
  只写数据，不改表结构。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v400__transport_rule_parameters_seed'

TENANT_ID = 1

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core.asset_rule_params import (  # noqa: E402
    PARAM_TM_APPOINTMENT_CONFLICT_MODE,
    PARAM_TM_APPOINTMENT_WINDOW_MINUTES,
    PARAM_TM_DISCREPANCY_REASON_REQUIRED,
    PARAM_TM_DOCK_CAPACITY_MODE,
    PARAM_TM_DOCK_CAPACITY_PER_SLOT,
    PARAM_TM_SEAL_REQUIRED,
    PARAM_TM_SHIP_OVER_TOLERANCE_PCT,
    PARAMETERS,
)

MIGRATION_CODES = (
    PARAM_TM_APPOINTMENT_CONFLICT_MODE,
    PARAM_TM_APPOINTMENT_WINDOW_MINUTES,
    PARAM_TM_SEAL_REQUIRED,
    PARAM_TM_DISCREPANCY_REASON_REQUIRED,
    PARAM_TM_DOCK_CAPACITY_MODE,
    PARAM_TM_DOCK_CAPACITY_PER_SLOT,
    PARAM_TM_SHIP_OVER_TOLERANCE_PCT,
)


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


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
        print('[v400] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v400] 开始: 运输域参数种子')
        conn.execute('BEGIN IMMEDIATE')
        if not _table_exists(conn, 'control_parameter_defs'):
            raise RuntimeError('control_parameter_defs 不存在')
        if not _table_exists(conn, 'control_parameter_values'):
            raise RuntimeError('control_parameter_values 不存在')
        for code in MIGRATION_CODES:
            _do_parameters(conn, code)
            _do_parameter_values(conn, code)
        conn.commit()
        print('[v400] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v400] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v400 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for code in MIGRATION_CODES:
            _n, domain, value_type, default_value, _d = _target(code)[1:]
            row = conn.execute(
                'SELECT id, domain, value_type, default_value, status '
                'FROM control_parameter_defs WHERE tenant_id=? AND code=?',
                (TENANT_ID, code)).fetchone()
            if not row:
                print('[v400 verify] FAIL: 缺参数 %s' % code)
                return False
            if (row[1] != domain or row[2] != value_type or row[4] != 'active'
                    or str(row[3]) != str(default_value)):
                print('[v400 verify] FAIL: 参数定义不符 %s' % code)
                return False
            value_row = conn.execute(
                'SELECT value, status FROM control_parameter_values '
                'WHERE control_parameter_id=? AND tenant_id=? AND org_id IS NULL '
                'AND document_type_id IS NULL AND line_type_id IS NULL '
                'AND item_group_id IS NULL', (row[0], TENANT_ID)).fetchone()
            if not value_row:
                print('[v400 verify] FAIL: 缺全局参数值 %s' % code)
                return False
            if str(value_row[0]) != str(default_value) or value_row[1] != 'active':
                print('[v400 verify] FAIL: 全局参数值不符 %s' % code)
                return False
        print('[v400 verify]', 'PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v400 rollback] DB 不存在: %s' % db_path)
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
        print('[v400 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v400 rollback] 失败: %s' % exc)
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
