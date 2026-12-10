# -*- coding: utf-8 -*-
"""v496 —— 播种 HCM 假勤取消动作权限码。

背景:
  absence_request / overtime_request 两个 BO 的 YAML 已声明 ``cancel``
  动作（SUBMITTED / APPROVED → CANCELLED），运行时由 bo_action_registry
  按 ``permission_required`` 校验 ctx 权限。派生只覆盖 CRUD 四码，动作码
  需显式播种，否则门禁 R1（引用集 ⊆ 声明集 ∪ 入库集）为红。

范围（2 条）:
  · absence_request:cancel
  · overtime_request:cancel

幂等: INSERT OR IGNORE，重复执行为 no-op。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v496__hcm_attendance_cancel_permissions'

PERMISSIONS = 'permissions'

SEED = (
    ('absence_request:cancel', '请假申请取消'),
    ('overtime_request:cancel', '加班申请取消'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v496] 开始: 播种 HCM 假勤取消动作权限码')
        if not _has_table(conn, PERMISSIONS):
            print('[v496] [SKIP] permissions 表不存在')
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
        print('[v496] 完成: 新增权限码 %d 条（共 %d 条候选）' % (created, len(SEED)))
        if not created:
            print('[v496] [SKIP] 全部已存在')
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
        print('[v496 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        existing = {row[0] for row in conn.execute('SELECT code FROM %s' % PERMISSIONS)}
        missing = [code for code, _ in SEED if code not in existing]
        if missing:
            print('[v496 verify] FAIL: 缺失 %d 条: %s' % (len(missing), ', '.join(missing)))
            return False
        return True
    finally:
        conn.close()