# -*- coding: utf-8 -*-
"""[资产规则模型接线 2026-11-28] 严格 schema 校验参数种子（批次 8 第 10 个参数）

依据:
  docs/specs/plan-asset-rule-model-wiring-2026-11-22.md §批次 8

内容:
  `control_parameter_defs` + `control_parameter_values`：新增
  `asset.strict_schema`（bool，默认 false），供 doctor 判定字典/表漂移是否阻断。

单一真源:
  默认值真源 = `meta/core/asset_rule_params.py`（PARAM_STRICT_SCHEMA）。

不变量:
  幂等：按业务键 (tenant_id, code) 先查后写，重复执行 [SYNC]；
  不改 v388，本迁移只补第 10 个参数。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v394__strict_schema_parameter'

TENANT_ID = 1

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core.asset_rule_params import PARAM_STRICT_SCHEMA, PARAMETERS  # noqa: E402


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _target():
    for item in PARAMETERS:
        if item[0] == PARAM_STRICT_SCHEMA:
            return item
    raise RuntimeError('参数未注册: %s' % PARAM_STRICT_SCHEMA)


def _do_parameters(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        raise RuntimeError('control_parameter_defs 不存在')
    code, name, domain, value_type, default_value, desc = _target()
    now = _now()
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
        (code, name, domain, value_type, default_value, desc, now, TENANT_ID))
    print('  - [NEW] 参数 %s' % code)


def _do_parameter_values(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_values'):
        raise RuntimeError('control_parameter_values 不存在')
    code, _name, _domain, _vt, default_value, _desc = _target()
    now = _now()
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
        (def_id, default_value, now, TENANT_ID))
    print('  - [NEW] 参数值 %s' % code)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v394] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v394] 开始: 严格 schema 校验参数种子')
        conn.execute('BEGIN IMMEDIATE')
        _do_parameters(conn)
        _do_parameter_values(conn)
        conn.commit()
        print('[v394] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v394] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v394 verify] FAIL: DB 不存在')
        return False
    code, _n, domain, value_type, default_value, _d = _target()
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        row = conn.execute(
            'SELECT id, domain, value_type, default_value, status '
            'FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if not row:
            print('[v394 verify] FAIL: 缺参数 %s' % code)
            return False
        ok = (row[1] == domain and row[2] == value_type and row[4] == 'active'
              and str(row[3]) == str(default_value))
        value_row = conn.execute(
            'SELECT value, status FROM control_parameter_values '
            'WHERE control_parameter_id=? AND tenant_id=? AND org_id IS NULL '
            'AND document_type_id IS NULL AND line_type_id IS NULL '
            'AND item_group_id IS NULL', (row[0], TENANT_ID)).fetchone()
        if not value_row:
            print('[v394 verify] FAIL: 缺全局参数值 %s' % code)
            return False
        if str(value_row[0]) != str(default_value) or value_row[1] != 'active':
            print('[v394 verify] FAIL: 全局参数值不符 %s' % code)
            return False
        print('[v394 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v394 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, PARAM_STRICT_SCHEMA)).fetchone()
        if row:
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
        print('[v394 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v394 rollback] 失败: %s' % exc)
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
