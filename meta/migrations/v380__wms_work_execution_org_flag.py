# -*- coding: utf-8 -*-
"""[v380 2026-11-26] 作业层「按仓启用」控制参数定义。

依据:
  - docs/specs/tasks-wms-work-execution-2026-11-25.md §14.9-4（M6 按仓启用）
  - docs/specs/spec-wms-confirm-payload-contract-2026-11-26.md §1 / §8

设计:
  · 只注册参数名，不写任何组织取值：注册后默认 false，需按 org 配 true 才放行；
  · 全局开关 `ENABLE_WMS_WORK_EXECUTION` 仍优先，关闭时按仓配置不生效；
  · 参数未注册（旧库 / 未执行本迁移）时服务端沿用全局开关，保持既有行为；
  · 维度口径复用 control_parameter_values.org_id（specificity_rank 数小优先）。

回滚:
  有组织取值时只置 inactive（避免打断已配置数据）；无取值时删除定义。
"""
import sqlite3
import sys
from pathlib import Path

PARAM_TABLE = 'control_parameter_defs'
VALUE_TABLE = 'control_parameter_values'
PARAM_CODE = 'wms_work_execution_enabled'
PARAM_NAME = '作业层按仓启用'
PARAM_DOMAIN = 'platform'
PARAM_DESCRIPTION = (
    'WMS 作业层按仓启用开关（bool，维度 org_id）。默认 false；'
    '全局 ENABLE_WMS_WORK_EXECUTION 关闭时不生效。')


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v380] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, PARAM_TABLE):
            print('[v380] %s 不存在，跳过' % PARAM_TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')
        hit = conn.execute(
            'SELECT id FROM %s WHERE tenant_id = 1 AND code = ?' % PARAM_TABLE,
            (PARAM_CODE,)).fetchone()
        if hit:
            print('    - [SKIP] 参数已存在: %s' % PARAM_CODE)
        else:
            conn.execute(
                'INSERT INTO %s (code, name, domain, value_type, default_value, '
                'description, status, created_at, tenant_id) '
                "VALUES (?, ?, ?, 'bool', 'false', ?, 'active', "
                "datetime('now'), 1)" % PARAM_TABLE,
                (PARAM_CODE, PARAM_NAME, PARAM_DOMAIN, PARAM_DESCRIPTION))
            print('    - [NEW] 控制参数定义 %s' % PARAM_CODE)
        conn.commit()
        print('[v380] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v380] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v380 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        row = conn.execute(
            'SELECT value_type, default_value, status FROM %s '
            'WHERE tenant_id = 1 AND code = ?' % PARAM_TABLE,
            (PARAM_CODE,)).fetchone() if _table_exists(conn, PARAM_TABLE) else None
        ok = bool(row) and row[0] == 'bool' \
            and str(row[1]).lower() == 'false' and row[2] == 'active'
        print('[v380 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, PARAM_TABLE):
            print('[v380 rollback] 参数表不存在，跳过')
            return True
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id = 1 AND code = ?' % PARAM_TABLE,
            (PARAM_CODE,)).fetchone()
        if not row:
            print('[v380 rollback] 参数不存在，跳过')
            return True
        conn.execute('BEGIN IMMEDIATE')
        has_values = _table_exists(conn, VALUE_TABLE) and conn.execute(
            'SELECT 1 FROM %s WHERE control_parameter_id = ?' % VALUE_TABLE,
            (row[0],)).fetchone()
        if has_values:
            conn.execute(
                'UPDATE %s SET status = ? WHERE id = ?' % PARAM_TABLE,
                ('inactive', row[0]))
            print('[v380 rollback] 有组织取值，已置 inactive')
        else:
            conn.execute('DELETE FROM %s WHERE id = ?' % PARAM_TABLE, (row[0],))
            print('[v380 rollback] 已删除参数定义')
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v380 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v380 作业层按仓启用参数')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
