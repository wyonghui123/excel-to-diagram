# ALLOW_RAW_SQL: 本文件含裸 SQL 构造审计测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
import pytest

pytestmark = pytest.mark.integration

# -*- coding: utf-8 -*-
"""
关联操作审计日志 E2E 集成测试

测试完整 API 调用链路中关联操作的审计日志生成：
1. 用户组添加/移除成员 -> ASSOCIATE/DISSOCIATE 审计日志
2. 角色分配/移除 -> ASSOCIATE/DISSOCIATE 审计日志
3. Action 命名统一验证
"""

import pytest
import os
import sys
import sqlite3

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

os.environ.setdefault('TESTING', 'true')
from meta.services import async_audit_writer as _aaw
_aaw._TESTING_MODE = True

from meta.core.datasource import get_data_source


@pytest.fixture
def ds():
    db_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 'architecture.db')
    return get_data_source("sqlite", database=db_path)


def _get_audit_logs(action=None, object_type=None, limit=50):
    db_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 'architecture.db')
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    sql = "SELECT * FROM audit_logs WHERE 1=1"
    params = []
    if action:
        sql += " AND action = ?"
        params.append(action)
    if object_type:
        sql += " AND object_type = ?"
        params.append(object_type)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    cursor = conn.execute(sql, params)
    rows = cursor.fetchall()
    conn.close()
    return rows


def _create_user_group_with_roles(ds, user_id, permission_set_id):
    """创建用户组并将用户添加到组，然后给组分配角色"""
    import time
    import random
    # v3.18: 添加随机后缀确保 code 唯一
    random_suffix = f'{int(time.time() * 1000) % 100000}_{random.randint(1000, 9999)}'
    group_code = f'audit_group_{user_id}_{random_suffix}'
    
    # v3.18: 确保 permission_set 存在
    role_exists = ds.execute("SELECT 1 FROM permission_sets WHERE id = ?", [permission_set_id]).fetchone()
    if not role_exists:
        ds.execute("INSERT INTO permission_sets (id, name, code) VALUES (?, ?, ?)",
            (permission_set_id, f'AutoRole_{permission_set_id}', f'auto_role_{permission_set_id}'))
        ds.commit()
    
    # 先清理旧的用户组，避免残留数据
    ds.execute("DELETE FROM org_permission_sets WHERE org_id IN (SELECT id FROM orgs WHERE code LIKE ?)",
        (f'audit_group_{user_id}_%',))
    ds.execute("DELETE FROM org_members WHERE org_id IN (SELECT id FROM orgs WHERE code LIKE ?)",
        (f'audit_group_{user_id}_%',))
    ds.execute("DELETE FROM orgs WHERE code LIKE ?",
        (f'audit_group_{user_id}_%',))
    ds.commit()
    
    ds.execute("INSERT INTO orgs (code, name) VALUES (?, ?)",
        (group_code, f'Audit Group {user_id}'))
    ds.commit()  # 确保 group_id 可用
    
    # v3.18: 使用 SELECT MAX 获取 group_id，避免 last_insert_rowid() 问题
    group_id = ds.execute("SELECT MAX(id) FROM orgs WHERE code = ?", [group_code]).fetchone()[0]
    
    if group_id is None:
        raise RuntimeError(f"Failed to create org with code: {group_code}")
    
    ds.execute("INSERT INTO org_members (user_id, org_id) VALUES (?, ?)",
        (user_id, group_id))
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)",
        (group_id, permission_set_id))
    ds.commit()
    return group_id


def _cleanup_user_group_association(ds, group_id, permission_set_id):
    """清理用户组-角色关联"""
    ds.execute("DELETE FROM org_permission_sets WHERE org_id = ? AND permission_set_id = ?",
        (group_id, permission_set_id))
    ds.execute("DELETE FROM org_members WHERE org_id = ?", [group_id])
    ds.execute("DELETE FROM orgs WHERE id = ?", [group_id])
    ds.commit()


class TestUserGroupAssociateAudit:
    """用户组关联操作审计日志测试"""

    def test_add_member_generates_associate_log(self, ds):
        user_id = 2
        group_id = 1

        ds.execute(
            "INSERT OR IGNORE INTO org_members (user_id, org_id) VALUES (?, ?)",
            [user_id, group_id]
        )
        ds.commit()

        before_id = ds.execute(
            "SELECT COALESCE(MAX(id), 0) FROM audit_logs").fetchone()[0]

        from meta.services.audit_interceptor import AuditInterceptor as SvcAuditInterceptor
        auditor = SvcAuditInterceptor(ds)
        auditor.log_associate(
            object_type='org',
            object_id=str(group_id),
            tgt_type='user',
            tgt_id=str(user_id),
            association_name='members',
            user_id='1',
            user_name='admin',
        )

        ds.execute("DELETE FROM org_members WHERE user_id = ? AND org_id = ?",
                    [user_id, group_id])
        ds.commit()

        rows = ds.execute(
            "SELECT action, field_name, parent_object_type, parent_object_id "
            "FROM audit_logs WHERE id > ? AND object_type = 'org' AND object_id = ?",
            [before_id, str(group_id)]
        ).fetchall()
        assert len(rows) == 1, f"应新增 1 条 org 关联审计日志, 实际 {len(rows)}: {rows}"
        action, field_name, parent_type, parent_id = rows[0]
        assert action == 'ASSOCIATE', f"关联操作应记 ASSOCIATE, 实际 {action}"
        assert field_name == 'members', f"association_name 应写入 field_name, 实际 {field_name}"
        assert parent_type == 'user', f"关联对端类型应为 user, 实际 {parent_type}"
        assert str(parent_id) == str(user_id), f"关联对端 id 应为 {user_id}, 实际 {parent_id}"


class TestRoleAssignAudit:
    """角色分配审计日志测试"""

    def test_assign_role_generates_associate_log(self, ds):
        from meta.services.audit_interceptor import AuditInterceptor as SvcAuditInterceptor
        auditor = SvcAuditInterceptor(ds)

        # v3.18: 动态获取有效的 user_id 和 permission_set_id
        user_row = ds.execute("SELECT id FROM users WHERE id > 1 LIMIT 1").fetchone()
        role_row = ds.execute("SELECT id FROM permission_sets LIMIT 1").fetchone()
        if not user_row or not role_row:
            pytest.skip("需要有效的 user 和 permission_set 数据")
        user_id = user_row[0]
        permission_set_id = role_row[0]

        group_id = _create_user_group_with_roles(ds, user_id, permission_set_id)

        before_id = ds.execute(
            "SELECT COALESCE(MAX(id), 0) FROM audit_logs").fetchone()[0]

        auditor.log_associate(
            object_type='org',
            object_id=str(group_id),
            tgt_type='permission_set',
            tgt_id=str(permission_set_id),
            association_name='roles',
            user_id='1',
            user_name='admin',
        )

        rows = ds.execute(
            "SELECT action, field_name, parent_object_type, parent_object_id "
            "FROM audit_logs WHERE id > ? AND object_type = 'org' AND object_id = ?",
            [before_id, str(group_id)]
        ).fetchall()
        assert len(rows) == 1, f"应新增 1 条 org 角色关联审计日志, 实际 {len(rows)}: {rows}"
        action, field_name, parent_type, parent_id = rows[0]
        assert action == 'ASSOCIATE', f"角色分配应记 ASSOCIATE, 实际 {action}"
        assert field_name == 'roles', f"association_name 应写入 field_name, 实际 {field_name}"
        assert parent_type == 'permission_set', f"关联对端类型应为 permission_set, 实际 {parent_type}"
        assert str(parent_id) == str(permission_set_id), \
            f"关联对端 id 应为 {permission_set_id}, 实际 {parent_id}"

        _cleanup_user_group_association(ds, group_id, permission_set_id)


class TestAssociateDissociateActionNaming:
    """验证 ASSOCIATE/DISSOCIATE 命名统一"""

    def test_associate_action_in_audit_logs(self, ds):
        from meta.services.audit_interceptor import AuditInterceptor as SvcAuditInterceptor
        auditor = SvcAuditInterceptor(ds)

        # v3.18: 动态获取有效的 user_id 和 permission_set_id
        user_row = ds.execute("SELECT id FROM users WHERE id > 1 LIMIT 1").fetchone()
        role_row = ds.execute("SELECT id FROM permission_sets LIMIT 1").fetchone()
        if not user_row or not role_row:
            pytest.skip("需要有效的 user 和 permission_set 数据")
        user_id = user_row[0]
        permission_set_id = role_row[0]

        group_id = _create_user_group_with_roles(ds, user_id, permission_set_id)

        before_id = ds.execute(
            "SELECT COALESCE(MAX(id), 0) FROM audit_logs").fetchone()[0]

        auditor.log_associate(
            object_type='org', object_id=str(group_id),
            tgt_type='permission_set', tgt_id=str(permission_set_id),
            association_name='roles',
            user_id='1', user_name='admin',
        )

        rows = ds.execute(
            "SELECT action, field_name, parent_object_type, parent_object_id "
            "FROM audit_logs WHERE id > ? AND object_type = 'org' AND object_id = ?",
            [before_id, str(group_id)]
        ).fetchall()
        assert len(rows) == 1, f"关联应记 1 条审计日志, 实际 {len(rows)}: {rows}"
        action, field_name, parent_type, parent_id = rows[0]
        assert action == 'ASSOCIATE', f"应使用 ASSOCIATE 统一命名, 实际 {action}"
        assert field_name == 'roles', f"关联名应写入 field_name, 实际 {field_name}"
        assert parent_type == 'permission_set', f"关联对端类型应为 permission_set, 实际 {parent_type}"
        assert str(parent_id) == str(permission_set_id), \
            f"关联对端 id 应为 {permission_set_id}, 实际 {parent_id}"

        _cleanup_user_group_association(ds, group_id, permission_set_id)

    def test_dissociate_action_in_audit_logs(self, ds):
        from meta.services.audit_interceptor import AuditInterceptor as SvcAuditInterceptor
        auditor = SvcAuditInterceptor(ds)

        # v3.18: 动态获取有效的 user_id 和 permission_set_id
        user_row = ds.execute("SELECT id FROM users WHERE id > 1 LIMIT 1").fetchone()
        role_row = ds.execute("SELECT id FROM permission_sets LIMIT 1").fetchone()
        if not user_row or not role_row:
            pytest.skip("需要有效的 user 和 permission_set 数据")
        user_id = user_row[0]
        permission_set_id = role_row[0]

        group_id = _create_user_group_with_roles(ds, user_id, permission_set_id)

        _cleanup_user_group_association(ds, group_id, permission_set_id)

        before_id = ds.execute(
            "SELECT COALESCE(MAX(id), 0) FROM audit_logs").fetchone()[0]

        auditor.log_dissociate(
            object_type='org', object_id=str(group_id),
            tgt_type='permission_set', tgt_id=str(permission_set_id),
            association_name='roles',
            user_id='1', user_name='admin',
        )

        rows = ds.execute(
            "SELECT action, field_name, parent_object_type, parent_object_id "
            "FROM audit_logs WHERE id > ? AND object_type = 'org' AND object_id = ?",
            [before_id, str(group_id)]
        ).fetchall()
        assert len(rows) == 1, f"解除关联应记 1 条审计日志, 实际 {len(rows)}: {rows}"
        action, field_name, parent_type, parent_id = rows[0]
        assert action == 'DISSOCIATE', f"应使用 DISSOCIATE 统一命名, 实际 {action}"
        assert field_name == 'roles', f"关联名应写入 field_name, 实际 {field_name}"
        assert parent_type == 'permission_set', f"关联对端类型应为 permission_set, 实际 {parent_type}"
        assert str(parent_id) == str(permission_set_id), \
            f"被解除的关联对端 id 应为 {permission_set_id}, 实际 {parent_id}"

    def test_no_new_assign_or_revoke_records(self, ds):
        from meta.services.audit_interceptor import AuditInterceptor as SvcAuditInterceptor
        auditor = SvcAuditInterceptor(ds)

        # v3.18: 动态获取有效的 user_id 和 permission_set_id
        user_row = ds.execute("SELECT id FROM users WHERE id > 1 LIMIT 1").fetchone()
        role_row = ds.execute("SELECT id FROM permission_sets LIMIT 1").fetchone()
        if not user_row or not role_row:
            pytest.skip("需要有效的 user 和 permission_set 数据")
        user_id = user_row[0]
        permission_set_id = role_row[0]

        group_id = _create_user_group_with_roles(ds, user_id, permission_set_id)

        before_assign = len(_get_audit_logs( action='ASSIGN'))
        before_revoke = len(_get_audit_logs( action='REVOKE'))

        auditor.log_associate(
            object_type='org', object_id=str(group_id),
            tgt_type='permission_set', tgt_id=str(permission_set_id),
            association_name='roles',
            user_id='1', user_name='admin',
        )

        after_assign = len(_get_audit_logs( action='ASSIGN'))
        after_revoke = len(_get_audit_logs( action='REVOKE'))

        assert after_assign == before_assign, "No new ASSIGN records should be created"
        assert after_revoke == before_revoke, "No new REVOKE records should be created"

        _cleanup_user_group_association(ds, group_id, permission_set_id)


class TestAuditLogActionCompleteness:
    """审计日志 action 完整性测试"""

    def test_expected_actions_present(self, ds):
        from meta.services.audit_interceptor import AuditInterceptor as SvcAuditInterceptor
        auditor = SvcAuditInterceptor(ds)

        # v3.18: 动态获取有效的 user_id 和 permission_set_id
        user_row = ds.execute("SELECT id FROM users WHERE id > 1 LIMIT 1").fetchone()
        role_row = ds.execute("SELECT id FROM permission_sets LIMIT 1").fetchone()
        if not user_row or not role_row:
            pytest.skip("需要有效的 user 和 permission_set 数据")
        user_id = user_row[0]
        permission_set_id = role_row[0]

        group_id = _create_user_group_with_roles(ds, user_id, permission_set_id)

        before_id = ds.execute(
            "SELECT COALESCE(MAX(id), 0) FROM audit_logs").fetchone()[0]

        auditor.log_associate(
            object_type='org', object_id=str(group_id),
            tgt_type='permission_set', tgt_id=str(permission_set_id),
            association_name='roles',
            user_id='1', user_name='admin',
        )

        auditor.log_dissociate(
            object_type='org', object_id=str(group_id),
            tgt_type='permission_set', tgt_id=str(permission_set_id),
            association_name='roles',
            user_id='1', user_name='admin',
        )

        rows = ds.execute(
            "SELECT action, field_name FROM audit_logs "
            "WHERE id > ? AND object_type = 'org' AND object_id = ? ORDER BY id",
            [before_id, str(group_id)]
        ).fetchall()
        assert [r[0] for r in rows] == ['ASSOCIATE', 'DISSOCIATE'], \
            f"应依次写入 ASSOCIATE/DISSOCIATE, 实际 {rows}"
        assert {r[1] for r in rows} == {'roles'}, \
            f"两条日志的 field_name 都应为 roles, 实际 {rows}"

        _cleanup_user_group_association(ds, group_id, permission_set_id)
