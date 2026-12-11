# -*- coding: utf-8 -*-
"""v495 —— 播种 HCM 假勤审批动作权限码。

背景:
  absence_request / overtime_request 两个 BO 的 YAML 已声明
  ``action_runtime`` 动作与 ``rules`` 状态迁移（submit / approve / reject），
  运行时由 bo_action_registry 按 ``permission_required`` 校验 ctx 权限。

  但 ``permission_sync_service.derive_object_permissions`` 只派生 CRUD 四码，
  不覆盖动作码；未播种时门禁 R1（引用集 ⊆ 声明集 ∪ 入库集）与 R7
  （需要 ``{bo}:approve``）均为红，且授予侧勾不到这些码。

范围（6 条）:
  · absence_request:submit / approve / reject
  · overtime_request:submit / approve / reject

幂等: INSERT OR IGNORE，重复执行为 no-op。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v495__hcm_attendance_approval_permissions'

PERMISSIONS = 'permissions'

SEED = (
    ('absence_request:submit', '请假申请提交'),
    ('absence_request:approve', '请假申请审批通过'),
    ('absence_request:reject', '请假申请驳回'),
    ('overtime_request:submit', '加班申请提交'),
    ('overtime_request:approve', '加班申请审批通过'),
    ('overtime_request:reject', '加班申请驳回'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v495] 开始: 播种 HCM 假勤审批动作权限码')
        if not _has_table(conn, PERMISSIONS):
            print('[v495] [SKIP] permissions 表不存在')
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
        print('[v495] 完成: 新增权限码 %d 条（共 %d 条候选）' % (created, len(SEED)))
        if not created:
            print('[v495] [SKIP] 全部已存在')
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
        print('[v495 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        existing = {row[0] for row in conn.execute('SELECT code FROM %s' % PERMISSIONS)}
        missing = [code for code, _ in SEED if code not in existing]
        if missing:
            print('[v495 verify] FAIL: 缺失 %d 条: %s' % (len(missing), ', '.join(missing)))
            return False
        return True
    finally:
        conn.close()