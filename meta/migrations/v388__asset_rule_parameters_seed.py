# -*- coding: utf-8 -*-
"""[资产规则模型接线 2026-11-27] 规则阈值参数种子（G1/G3/G6/G7 的 @cp 引用目标）

依据:
  docs/specs/spec-asset-rule-model-wiring-2026-11-22.md §5「参数化边界」

内容:
  `control_parameter_defs` + `control_parameter_values`：9 个规则阈值参数，
  全局默认（维度全空 + specificity_rank=100），供规则里的 `@cp:` 引用取用。

单一真源:
  - 阈值默认值真源 = `meta/core/asset_rule_params.py`，服务层守卫同源引用；
  - v357 已种 11 个资产生命周期参数，本迁移只补规则判定用的 9 个，不重复；
  - 清理 4 个无消费方的历史参数码（见 LEGACY_PARAM_CODES）。

不变量:
  - 幂等：按业务键 (tenant_id, code) 先查后写，重复执行 [SYNC]；
  - domain 不扩平台 CHECK（沿 v357 §6.6 决议），按语义借用
    procurement / tolerance / demand / platform。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v388__asset_rule_parameters_seed'

TENANT_ID = 1

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core.asset_rule_params import LEGACY_PARAM_CODES, PARAMETERS  # noqa: E402


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


# ────────────────────────────────────────────
# migrate 子步骤
# ────────────────────────────────────────────

def _do_cleanup_legacy(conn: sqlite3.Connection) -> None:
    """清理建立后确认无消费方的历史参数码（含 definitions 与全局取值）。"""
    for code in LEGACY_PARAM_CODES:
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if not row:
            continue
        conn.execute(
            'DELETE FROM control_parameter_values WHERE control_parameter_id=?',
            (row[0],))
        conn.execute('DELETE FROM control_parameter_defs WHERE id=?', (row[0],))
        print('  - [DROP] 遗留参数 %s' % code)


def _do_parameters(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        raise RuntimeError('control_parameter_defs 不存在')
    now = _now()
    for code, name, domain, value_type, default_value, desc in PARAMETERS:
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE control_parameter_defs SET name=?, domain=?, value_type=?, '
                'default_value=?, description=? WHERE id=?',
                (name, domain, value_type, default_value, desc, row[0]))
            print('  - [SYNC] 参数 %s' % code)
            continue
        conn.execute(
            'INSERT INTO control_parameter_defs (code, name, domain, value_type, '
            'default_value, description, status, created_at, tenant_id) '
            "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (code, name, domain, value_type, default_value, desc, now, TENANT_ID))
        print('  - [NEW] 参数 %s' % code)


def _do_parameter_values(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_values'):
        raise RuntimeError('control_parameter_values 不存在')
    now = _now()
    for code, _name, _domain, _vt, default_value, _desc in PARAMETERS:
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
            continue
        conn.execute(
            'INSERT INTO control_parameter_values (control_parameter_id, '
            'specificity_rank, value, status, created_at, tenant_id) '
            "VALUES (?, 100, ?, 'active', ?, ?)",
            (def_id, default_value, now, TENANT_ID))
        print('  - [NEW] 参数值 %s' % code)


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v388] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v388] 开始: 资产规则阈值参数种子')
        conn.execute('BEGIN IMMEDIATE')
        _do_cleanup_legacy(conn)
        _do_parameters(conn)
        _do_parameter_values(conn)
        conn.commit()
        print('[v388] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v388] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True
    for code, _name, domain, value_type, default_value, _desc in PARAMETERS:
        row = conn.execute(
            'SELECT id, domain, value_type, default_value, status '
            'FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if not row:
            print('[v388 verify] FAIL: 缺参数 %s' % code)
            ok = False
            continue
        if row[1] != domain or row[2] != value_type or row[4] != 'active':
            print('[v388 verify] FAIL: 参数属性不符 %s' % code)
            ok = False
        if str(row[3]) != str(default_value):
            print('[v388 verify] FAIL: 参数默认值不符 %s (%r != %r)'
                  % (code, row[3], default_value))
            ok = False
        value_row = conn.execute(
            'SELECT value, status FROM control_parameter_values '
            'WHERE control_parameter_id=? AND tenant_id=? AND org_id IS NULL '
            'AND document_type_id IS NULL AND line_type_id IS NULL '
            'AND item_group_id IS NULL', (row[0], TENANT_ID)).fetchone()
        if not value_row:
            print('[v388 verify] FAIL: 缺全局参数值 %s' % code)
            ok = False
        elif str(value_row[0]) != str(default_value) or value_row[1] != 'active':
            print('[v388 verify] FAIL: 全局参数值不符 %s' % code)
            ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v388 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v388 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回退本迁移写入的参数（仅删除全局默认取值，不动维度覆盖值）。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v388 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for code, _n, _d, _vt, _dv, _desc in PARAMETERS:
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
            if left:
                print('  - [KEEP] 参数 %s 存在维度覆盖值' % code)
                continue
            conn.execute('DELETE FROM control_parameter_defs WHERE id=?', (def_id,))
            print('  - [DROP] 参数 %s' % code)
        conn.commit()
        print('[v388 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v388 rollback] 失败: %s' % exc)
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
