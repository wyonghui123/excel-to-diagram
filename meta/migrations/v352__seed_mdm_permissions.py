# -*- coding: utf-8 -*-
"""v352 —— 播种 MDM-P1 新增的权限码（单一事实复审补齐）。

背景:
  门禁 R2（scripts/check_permission_consistency.py）报
  ``collab_identity_alias:create/read/update/delete`` 已由 schema 声明，
  但 permissions 表未播种 —— 权限矩阵里勾不到，strict 模式下必然 403。
  合并审批动作 ``master_data:merge_approve/reject`` 同理：
  ``bo_action_registrations`` 以 ``.format`` 拼码，检查器无法静态识别，
  但运行时确实按该码鉴权。

范围（6 条）:
  · collab_identity_alias 标准 CRUD（辅助身份表，无 UI 菜单，但 API/服务经此鉴权）
  · master_data 合并审批通过 / 驳回

幂等: INSERT OR IGNORE，重复执行为 no-op；权限表不存在时跳过。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v352__seed_mdm_permissions'

PERMISSIONS = 'permissions'

SEED = (
    ('collab_identity_alias:create', '跨实例身份别名创建'),
    ('collab_identity_alias:read', '跨实例身份别名查看'),
    ('collab_identity_alias:update', '跨实例身份别名更新'),
    ('collab_identity_alias:delete', '跨实例身份别名删除'),
    ('master_data:merge_approve', '主数据合并审批通过'),
    ('master_data:merge_reject', '主数据合并驳回'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v352] SKIP: database not found: %s' % path)
        return True
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v352] 开始: 播种 MDM-P1 权限码')
        if not _has_table(conn, PERMISSIONS):
            print('[v352] [SKIP] permissions 表不存在')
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
        print('[v352] 完成: 新增权限码 %d 条（共 %d 条候选）' % (created, len(SEED)))
        if not created:
            print('[v352] [SKIP] 全部已存在')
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
        print('[v352 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _has_table(conn, PERMISSIONS):
            print('[v352 verify] FAIL: permissions 表不存在')
            return False
        existing = {row[0] for row in conn.execute('SELECT code FROM %s' % PERMISSIONS)}
        missing = [code for code, _ in SEED if code not in existing]
        if missing:
            print('[v352 verify] FAIL: 缺失 %d 条: %s' % (len(missing), ', '.join(missing)))
            return False
        return True
    finally:
        conn.close()
