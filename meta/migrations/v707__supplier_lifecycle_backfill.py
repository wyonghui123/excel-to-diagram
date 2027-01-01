# -*- coding: utf-8 -*-
"""[v707 2026-12-05] 供应商生命周期 P0：存量回填 + 灰度开关种子

依据: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md §7 / §9

范围:
  1. party_relations 中 role='vendor' 且 lifecycle_stage IS NULL 的关系：
       status='active'   → 'qualified'
       status='inactive' → 'suspended'
       其余（未知状态）  → 'registered'
  2. customer 关系阶段恒为 NULL（清掉历史误写值）；
  3. 种子控制参数 supplier.lifecycle.enforcement：enum(warn/enforce)，默认 warn；
  4. 幂等：只补 NULL，不覆盖人工调整后的阶段；参数已存在则跳过。

回滚:
  · 阶段回填不自动回退（无法区分人工维护与本次回填，误清会丢业务数据）；
  · 仅将控制参数置为 inactive，重新启用需人工处理。
"""
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from meta.migrations._migration_schema import has_table, table_columns

MIGRATION_NAME = 'v707__supplier_lifecycle_backfill'

PARAM_CODE = 'supplier.lifecycle.enforcement'
PARAM_NAME = '供应商生命周期校验模式'
PARAM_DESC = ('供应商承诺类单据的生命周期校验灰度：'
              'warn 仅告警（默认） / enforce 硬校验')

#: status → lifecycle_stage 的存量投影
STAGE_BY_STATUS = (('active', 'qualified'), ('inactive', 'suspended'))


def requires_tables():
    """前置表：业务伙伴关系表（lifecycle_stage 列由对象模型提供）。"""
    return ['party_relations']


def prerequisites():
    """前置迁移：无（列由 schema 初始化建表，存量回填在本迁移完成）。"""
    return []


def _column_exists(conn, table, column):
    try:
        return column in table_columns(conn, table)
    except Exception:  # noqa: BLE001 - 方言差异按列不存在处理
        return False


def _backfill_stages(conn) -> dict:
    counters = {'qualified': 0, 'suspended': 0, 'registered': 0,
                'customer_cleared': 0}
    if not has_table(conn, 'party_relations') \
            or not _column_exists(conn, 'party_relations', 'lifecycle_stage'):
        print('  - [SKIP] party_relations.lifecycle_stage 不存在')
        return counters

    for status, stage in STAGE_BY_STATUS:
        cursor = conn.execute(
            'UPDATE party_relations SET lifecycle_stage=? '
            " WHERE role = 'vendor' AND lifecycle_stage IS NULL "
            '   AND status = ?', (stage, status))
        counters[stage] = cursor.rowcount or 0

    cursor = conn.execute(
        'UPDATE party_relations SET lifecycle_stage=? '
        " WHERE role = 'vendor' AND lifecycle_stage IS NULL", ('registered',))
    counters['registered'] = cursor.rowcount or 0

    cursor = conn.execute(
        'UPDATE party_relations SET lifecycle_stage = NULL '
        " WHERE role = 'customer' AND lifecycle_stage IS NOT NULL")
    counters['customer_cleared'] = cursor.rowcount or 0

    print('  - [BACKFILL] vendor → qualified=%d / suspended=%d / registered=%d；'
          'customer 清理=%d'
          % (counters['qualified'], counters['suspended'],
             counters['registered'], counters['customer_cleared']))
    return counters


def _seed_param(conn) -> None:
    if not has_table(conn, 'control_parameter_defs'):
        print('  - [SKIP] control_parameter_defs 不存在')
        return
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code = ?',
        (PARAM_CODE,)).fetchone()
    if row:
        print('  - [SKIP] 参数 %s 已存在 (id=%s)' % (PARAM_CODE, row[0]))
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(
        sep=' ', timespec='seconds')
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(code, name, domain, value_type, target_bo, default_value, status, '
        ' description, created_at) '
        "VALUES (?, ?, 'procurement', 'enum', 'party_relation', 'warn', "
        "'active', ?, ?)",
        (PARAM_CODE, PARAM_NAME, PARAM_DESC, now))
    print('  - [CREATE] 参数 %s（默认 warn）' % PARAM_CODE)


def migrate_conn(conn):
    """在已打开连接上执行（SQLite / PG shim / 测试通用；事务由调用方控制）。"""
    counters = _backfill_stages(conn)
    _seed_param(conn)
    return counters


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v707] DB 不存在: %s' % db_path)
        return False
    print('[v707] 开始: 供应商生命周期存量回填 + 灰度参数种子')
    conn = sqlite3.connect(str(db_path))
    try:
        migrate_conn(conn)
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v707] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()
    print('[v707] 完成')
    return True


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify_conn(conn) -> bool:
    if has_table(conn, 'party_relations') \
            and _column_exists(conn, 'party_relations', 'lifecycle_stage'):
        pending = conn.execute(
            'SELECT COUNT(*) FROM party_relations '
            " WHERE role = 'vendor' AND lifecycle_stage IS NULL").fetchone()[0]
        if pending:
            print('[v707] 校验失败：仍有 %d 条 vendor 关系无生命周期阶段' % pending)
            return False
    if has_table(conn, 'control_parameter_defs'):
        row = conn.execute(
            'SELECT 1 FROM control_parameter_defs WHERE code = ?',
            (PARAM_CODE,)).fetchone()
        if not row:
            print('[v707] 校验失败：缺少参数 %s' % PARAM_CODE)
            return False
    return True


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v707 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    print('[v707] 回滚: 停用供应商生命周期灰度参数')
    if has_table(conn, 'control_parameter_defs'):
        conn.execute(
            "UPDATE control_parameter_defs SET status = 'inactive' "
            ' WHERE code = ?', (PARAM_CODE,))
        print('  - [ROLLBACK] 参数 %s 已停用；阶段回填保留'
              '（无法区分人工维护，需人工处理）' % PARAM_CODE)
    conn.commit()
    return True


def rollback(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v707 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='v707 供应商生命周期回填')
    parser.add_argument('db_path', nargs='?', default='meta/meta.db')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    path = Path(args.db_path)
    if args.verify:
        sys.exit(0 if verify(path) else 1)
    if args.rollback:
        sys.exit(0 if rollback(path) else 1)
    sys.exit(0 if migrate(path) else 1)
