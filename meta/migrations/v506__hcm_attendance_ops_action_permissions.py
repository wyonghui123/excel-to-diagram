# -*- coding: utf-8 -*-
"""v506 —— 播种考勤运维动作权限码（P0-4）。

背景:
  attendance_period_summary.yaml / attendance_payroll_input.yaml /
  attendance_daily_result.yaml 新增了运维动作（关账 / 生成明细 / 导出 / 重算），
  运行时由 bo_action_registry 按 permission 校验。派生只覆盖 CRUD 四码，
  动作码需显式播种，否则门禁 R1（引用集 ⊆ 声明集 ∪ 入库集）为红。

范围（4 条）:
  · attendance_period_summary:close
  · attendance_payroll_input:build
  · attendance_payroll_input:export
  · attendance_daily_result:recalculate

幂等: 先按 code 查重再插入；permissions 列在不同版本库里不一致（部分库无
action 列、code 无唯一约束），因此按实际列裁剪并显式判重。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v506__hcm_attendance_ops_action_permissions'

PERMISSIONS = 'permissions'

SEED = (
    ('attendance_period_summary:close', '考勤周期汇总关账'),
    ('attendance_payroll_input:build', '薪资输入批次生成明细'),
    ('attendance_payroll_input:export', '薪资输入批次导出'),
    ('attendance_daily_result:recalculate', '日考勤结果重算'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def seed_permissions(conn, seed):
    """按 code 幂等播种权限码；返回新增条数。"""
    columns = {row[1] for row in conn.execute('PRAGMA table_info(%s)' % PERMISSIONS)}
    insert_cols = [c for c in ('code', 'name', 'resource_type', 'action') if c in columns]
    created = 0
    for code, name in seed:
        if conn.execute(
                'SELECT 1 FROM %s WHERE code=? LIMIT 1' % PERMISSIONS, [code]).fetchone():
            continue
        values = {'code': code, 'name': name,
                  'resource_type': code.split(':', 1)[0],
                  'action': code.split(':', 1)[1]}
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSIONS, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        created += 1
    return created


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v506] 开始: 播种考勤运维动作权限码')
        if not _has_table(conn, PERMISSIONS):
            print('[v506] [SKIP] permissions 表不存在')
            return True
        conn.execute('BEGIN')
        created = seed_permissions(conn, SEED)
        conn.commit()
        print('[v506] 完成: 新增权限码 %d 条（共 %d 条候选）' % (created, len(SEED)))
        if not created:
            print('[v506] [SKIP] 全部已存在')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v506 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        existing = {row[0] for row in conn.execute('SELECT code FROM %s' % PERMISSIONS)}
        missing = [code for code, _ in SEED if code not in existing]
        if missing:
            print('[v506 verify] FAIL: 缺失 %d 条: %s' % (len(missing), ', '.join(missing)))
            return False
        return True
    finally:
        conn.close()