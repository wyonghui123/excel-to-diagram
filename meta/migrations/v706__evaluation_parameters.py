# -*- coding: utf-8 -*-
"""[v706 2026-12-06] 通用绩效评估引擎控制参数（P2）。

依据: docs/superpowers/specs/2026-12-05-supplier-performance-evaluation-spec.md §19.5
定义 5 个行为参数（domain=procurement，control_parameter_defs.domain 无 evaluation 取值）:

  · evaluation.plan.max_subjects        单次计划最大评估对象数（默认 5000）
  · evaluation.missing.default_policy   指标缺失值默认策略（默认 exclude_renormalize）
  · evaluation.override.expiry_days     人工调整默认有效期（天，默认 90）
  · evaluation.action.auto_execute      建议型动作是否自动执行（默认 false）
  · evaluation.veto.min_level           一票否决生效的最低层级（默认 overall）

不播种取值：未配置时服务 / 作业按代码默认值运行，保持默认“不自动执行、不放宽否决”。
幂等：按 code 判存在，存在则刷新元数据，不重置 status。
回滚：删除本迁移创建且无取值的定义。
"""
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import has_table

MIGRATION_NAME = 'v706__evaluation_parameters'

DOMAIN = 'procurement'

PARAM_DEFS = (
    ('evaluation.plan.max_subjects', '评估计划单次最大评估对象数', 'int', '5000',
     '计划执行时单次允许纳入的被评估对象上限，超出需拆分计划或分批执行'),
    ('evaluation.missing.default_policy', '评估指标缺失值默认策略', 'string',
     'exclude_renormalize',
     'exclude_renormalize=剔除该指标并重归一权重；zero=记 0 分；fail=整单失败；'
     'manual=转人工评分（指标级 missing_policy 优先）'),
    ('evaluation.override.expiry_days', '评估人工调整默认有效期（天）', 'int', '90',
     '人工调整未显式设置 expires_at 时的默认有效天数；0 表示永久有效'),
    ('evaluation.action.auto_execute', '评估建议型动作自动执行', 'bool', 'false',
     '仅对 mode=recommend 的动作生效；mode=blocking 动作始终需审批后执行'),
    ('evaluation.veto.min_level', '一票否决生效的最低层级', 'string', 'overall',
     'indicator=指标级；dimension=维度级；overall=总体级；'
     '低于该层级的 veto_scope 仅扣分，不阻断结果确认'),
)


def requires_tables() -> List[str]:
    """前置表：平台控制参数定义表 control_parameter_defs。"""
    return ['control_parameter_defs']


def prerequisites() -> List[str]:
    """前置迁移：无（参数定义由本迁移播种）。"""
    return []


def _table_exists(conn, name):
    return has_table(conn, name)


def _param_id(conn, code):
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code = ?', (code,)
    ).fetchone()
    return row[0] if row else None


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    if not _table_exists(conn, 'control_parameter_defs'):
        print('[v706] 缺少 control_parameter_defs，跳过')
        return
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
                "VALUES (?, ?, ?, ?, NULL, ?, 'active', ?, ?)",
                (code, name, DOMAIN, value_type, default_value, desc, now))
            print('  + INSERT def %s' % code)


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v706] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        print('[v706] 开始: 绩效评估引擎控制参数')
        if not _table_exists(conn, 'control_parameter_defs'):
            print('[v706] 缺少 control_parameter_defs，跳过')
            return False
        migrate_conn(conn)
        conn.commit()
        print('[v706] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v706] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v706 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        missing = [code for code, *_ in PARAM_DEFS if not _param_id(conn, code)]
        if missing:
            print('[v706 verify] FAIL: 定义缺失 %s' % missing)
            return False
        print('[v706 verify] OK: %s 条控制参数定义已就位' % len(PARAM_DEFS))
        return True
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v706 rollback] FAIL: DB 不存在')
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
        print('[v706 rollback] 完成')
        return True
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='v706 绩效评估引擎控制参数')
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