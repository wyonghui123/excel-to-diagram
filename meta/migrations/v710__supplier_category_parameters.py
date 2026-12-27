# [ALLOW_DESTRUCTIVE] rollback 删除本迁移创建且无取值的控制参数定义
# -*- coding: utf-8 -*-
"""[v710 2026-12-05] 供应商分类与品类控制参数（P0）。

依据: docs/superpowers/specs/2026-12-05-supplier-category-spec.md §4.4
定义 4 个行为参数（domain=procurement）:

  · supplier.category.gate_mode       提交闸门模式（off/warn/enforce，默认 warn）
  · supplier.category.gate_objects    启用闸门的单据类型（JSON 数组）
  · supplier.category.max_depth       品类树最大层级（默认 4）
  · supplier.category.expiry_warn_days 授权临期预警窗口（天，默认 30）

不播种取值：未配置时服务 / 作业按代码默认值运行，保持默认 warn 与既有行为。
幂等：按 code 判存在，存在则刷新元数据，不重置 status。
回滚：删除本迁移创建且无取值的定义。
"""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from meta.migrations._migration_schema import has_table

MIGRATION_NAME = 'v710__supplier_category_parameters'

DOMAIN = 'procurement'

PARAM_DEFS = (
    ('supplier.category.gate_mode', '供应商品类提交闸门模式', 'string', 'warn',
     'off=不校验；warn=写授权事件并放行；enforce=拒绝并回滚提交'),
    ('supplier.category.gate_objects', '启用供应商品类闸门的单据类型', 'string',
     '["purchase_order","purchase_contract","supplier_award"]',
     'JSON 数组，可取值 purchase_order / purchase_contract / supplier_award'),
    ('supplier.category.max_depth', '供应商品类树最大层级', 'int', '4',
     '新建 / 移动品类时允许的最大 depth（path 段数）'),
    ('supplier.category.expiry_warn_days', '供应商品类授权临期预警天数', 'int', '30',
     '到期作业输出临期清单的提前天数窗口'),
)


def requires_tables():
    return ['control_parameter_defs']


def prerequisites():
    return []


def _param_id(conn, code):
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code = ?', (code,)
    ).fetchone()
    return row[0] if row else None


def migrate_conn(conn):
    if not has_table(conn, 'control_parameter_defs'):
        print('[v710] 缺少 control_parameter_defs，跳过')
        return False
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(
        sep=' ', timespec='seconds')
    for code, name, value_type, default_value, desc in PARAM_DEFS:
        if _param_id(conn, code):
            conn.execute(
                'UPDATE control_parameter_defs SET name = ?, domain = ?, '
                'value_type = ?, default_value = ?, description = ? '
                'WHERE code = ?',
                (name, DOMAIN, value_type, default_value, desc, code))
            print('  ~ UPDATE def %s' % code)
        else:
            conn.execute(
                'INSERT INTO control_parameter_defs '
                '(code, name, domain, value_type, target_bo, default_value, '
                ' status, description, created_at) '
                'VALUES (?, ?, ?, ?, NULL, ?, \'active\', ?, ?)',
                (code, name, DOMAIN, value_type, default_value, desc, now))
            print('  + INSERT def %s' % code)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v710] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        print('[v710] 开始: 供应商品类控制参数')
        ok = migrate_conn(conn)
        conn.commit()
        if ok:
            print('[v710] 迁移提交完成')
        return ok
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v710] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v710 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        missing = [code for code, *_ in PARAM_DEFS if not _param_id(conn, code)]
        if missing:
            print('[v710 verify] FAIL: 定义缺失 %s' % missing)
            return False
        print('[v710 verify] OK: %s 条控制参数定义已就位' % len(PARAM_DEFS))
        return True
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v710 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for code, *_ in PARAM_DEFS:
            param_id = _param_id(conn, code)
            if not param_id:
                continue
            remain = conn.execute(
                'SELECT COUNT(*) FROM control_parameter_values '
                'WHERE control_parameter_id = ?', (param_id,)).fetchone()[0]
            if remain:
                print('  ! 定义 %s 仍有 %s 条取值，保留' % (code, remain))
                continue
            conn.execute('DELETE FROM control_parameter_defs WHERE id = ?',
                         (param_id,))
            print('  - DELETE def %s' % code)
        conn.commit()
        print('[v710 rollback] 完成')
        return True
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='v710 供应商品类控制参数')
    parser.add_argument('db_path', nargs='?', default='meta/meta.db')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    path = Path(args.db_path)
    if args.verify:
        raise SystemExit(0 if verify(path) else 1)
    if args.rollback:
        raise SystemExit(0 if rollback(path) else 1)
    raise SystemExit(0 if migrate(path) else 1)
