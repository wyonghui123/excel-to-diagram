# -*- coding: utf-8 -*-
"""
BO 业务 Action: user.reset_password
=====================================

管理员重置指定用户密码 (admin 限定, 强制 must_change_password=1)。
业务逻辑与 user_api.py:446-491 (reset_password) 完全一致。
"""
import logging
from typing import Any, Dict

from flask import g
from meta.core.db_path import get_meta_db_path

logger = logging.getLogger(__name__)


def user_reset_password_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """
    user.reset_password Action 处理器

    Args:
        params: {
            'user_id': int,
            'new_password': str (min 6 chars),
        }
        context: { user_id, user_name, ip_address, permissions }
    """
    from meta.services.auth_middleware import get_current_user

    user_id = params.get('user_id')
    new_password = params.get('new_password', '')

    # 校验
    if not user_id:
        return {'success': False, 'data': None, 'message': 'user_id 必填'}
    if not new_password or len(new_password) < 6:
        return {'success': False, 'data': None, 'message': '新密码长度不能少于6位'}

    # 引入 db
    from meta.core.datasource import get_data_source
    import os
    db_path = get_meta_db_path()
    ds = get_data_source("sqlite", database=db_path)
    if not ds:
        return {'success': False, 'data': None, 'message': '数据源未初始化'}

    # 查用户存在（租户边界：跨租户按不存在处理）
    from meta.core.tenant_sql_guard import apply_tenant_scope
    lookup_sql, lookup_params = apply_tenant_scope(
        "SELECT username FROM users WHERE id = ?", [user_id], 'users', data_source=ds)
    cursor = ds.execute(lookup_sql, lookup_params)
    row = cursor.fetchone()
    if not row:
        return {'success': False, 'data': None, 'message': '用户不存在'}

    # 哈希密码 (复用 user_api 的 pbkdf2 实现)
    from meta.api.user_api import _hash_password_pbdkdf2
    password_hash = _hash_password_pbdkdf2(new_password)

    # 写库 (事务)
    reset_sql, reset_params = apply_tenant_scope(
        "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
        [password_hash, user_id], 'users', data_source=ds)
    try:
        with ds.transaction():
            ds.execute(reset_sql, reset_params)

        # 写审计（FR-004：统一走 AuditService.log，自动获得 transaction_id）
        operator_id = context.get('user_id')
        operator_name = context.get('user_name') or 'unknown'
        ip_addr = context.get('ip_address', '')
        try:
            from meta.core.datasource import resolve_audit_data_source
            from meta.services.audit_service import AuditService
            AuditService(resolve_audit_data_source(ds)).log(
                object_type='user',
                object_id=user_id,
                action='UPDATE',
                old_data={'password_hash': '***'},
                new_data={'password_hash': f'reset by {operator_name}'},
                user_id=operator_id,
                user_name=operator_name,
                ip_address=ip_addr,
            )
        except Exception as audit_err:
            logger.warning(f"[user.reset_password] audit failed (non-blocking): {audit_err}")

        return {
            'success': True,
            'data': {
                'user_id': user_id,
                'must_change_password': True,
            },
            'message': '密码重置成功，用户下次登录需修改密码'
        }
    except Exception as e:
        logger.exception(f"[user.reset_password] failed: {e}")
        return {'success': False, 'data': None, 'message': f'重置失败: {e}'}
