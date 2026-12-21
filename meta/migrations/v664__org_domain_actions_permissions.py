# -*- coding: utf-8 -*-
"""[v629 2026-12-18] 组织层级/角色分派/岗位汇报线动作权限码镜像（OD-P2 / OD-P4）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.8 / §2.11.3 / §2.11.4

范围:
  · 按 meta/schemas/org_hierarchy_def.yaml / org_hierarchy_version.yaml /
    org_role_assignment.yaml / position_hierarchy_edge.yaml 的 actions、
    ui_actions、action_runtime 声明，写入对应权限码镜像（声明位置 = YAML seeds.permissions）；
  · 仅写权限码，不改写任何业务表。

幂等:
  权限码按 code 判存；重复执行无副作用。

回滚:
  删除本迁移写入的权限码镜像（业务/动作声明不变）。
"""
import sqlite3
from pathlib import Path

from meta.migrations import _seed_helper

PERMISSION_SEEDS = (
    ('org_hierarchy:read', '查询组织层级定义/版本'),
    ('org_hierarchy:create', '新建组织层级定义'),
    ('org_hierarchy:activate', '启用组织层级定义'),
    ('org_hierarchy:deactivate', '停用组织层级定义'),
    ('org_hierarchy:version_create', '创建组织层级草稿版本'),
    ('org_hierarchy:validate', '校验组织层级草稿'),
    ('org_hierarchy:publish', '发布组织层级版本'),
    ('org_hierarchy:archive', '归档组织层级版本'),
    ('org_role:read', '查询组织角色分派'),
    ('org_role:assign', '分派组织角色'),
    ('org_role:end', '结束组织角色分派'),
    ('org_role:activate', '启用组织角色分派'),
    ('org_role:deactivate', '停用组织角色分派'),
    ('position_hierarchy:read', '查询岗位汇报线'),
    ('position_hierarchy:write', '维护岗位汇报线'),
)


def _apply(conn):
    _seed_helper.ensure_permissions(conn, PERMISSION_SEEDS)


def migrate_conn(conn):
    _apply(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v629] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v629] 开始: 组织层级/角色/汇报线动作权限码镜像')
        _apply(conn)
        conn.commit()
        print('[v629] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v629] 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    missing = _seed_helper.verify_permissions(
        conn, [code for code, _name in PERMISSION_SEEDS])
    for message in missing:
        print('[v629 verify] FAIL: {0}'.format(message))
    ok = not missing
    print('[v629 verify] {0}'.format('PASS' if ok else 'FAIL'))
    return ok


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v629 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    _seed_helper.delete_permissions(
        conn, [code for code, _name in PERMISSION_SEEDS])
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v629 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        rollback_conn(conn)
        conn.commit()
        print('[v629 rollback] 完成（仅删除权限码镜像）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v629 rollback] 失败: {0}'.format(exc))
        return False
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
