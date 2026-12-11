# -*- coding: utf-8 -*-
"""v500 —— 播种考勤异常申诉（attendance_exception_appeal）动作权限码。

背景:
  meta/schemas/attendance_exception_appeal.yaml 已声明 submit / approve / reject / cancel
  四个动作（审批回调 + 自助提交），运行时由 bo_action_registry 按 permission 校验。
  派生只覆盖 CRUD 四码，动作码需显式播种，否则门禁 R1（引用集 ⊆ 声明集 ∪ 入库集）为红。

范围（4 条）:
  · attendance_exception_appeal:submit
  · attendance_exception_appeal:approve
  · attendance_exception_appeal:reject
  · attendance_exception_appeal:cancel

幂等: INSERT OR IGNORE，重复执行为 no-op。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v500__hcm_attendance_appeal_permissions'

PERMISSIONS = 'permissions'

SEED = (
    ('attendance_exception_appeal:submit', '考勤异常申诉提交'),
    ('attendance_exception_appeal:approve', '考勤异常申诉审批通过'),
    ('attendance_exception_appeal:reject', '考勤异常申诉审批驳回'),
    ('attendance_exception_appeal:cancel', '考勤异常申诉取消'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v500] 开始: 播种考勤异常申诉动作权限码')
        if not _has_table(conn, PERMISSIONS):
            print('[v500] [SKIP] permissions 表不存在')
            return True
        conn.execute('BEGIN')
        created = 0
        for code, name in SEED:
            resource_type, action = code.split(':', 1)
            cur = conn.execute(
                'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
                'VALUES (?, ?, ?, ?)', [code, name, resource_type, action])
            if cur.rowcount and cur.rowcount > 0:
                created += 1
        conn.commit()
        print('[v500] 完成: 新增权限码 %d 条（共 %d 条候选）' % (created, len(SEED)))
        if not created:
            print('[v500] [SKIP] 全部已存在')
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
        print('[v500 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        existing = {row[0] for row in conn.execute('SELECT code FROM %s' % PERMISSIONS)}
        missing = [code for code, _ in SEED if code not in existing]
        if missing:
            print('[v500 verify] FAIL: 缺失 %d 条: %s' % (len(missing), ', '.join(missing)))
            return False
        return True
    finally:
        conn.close()