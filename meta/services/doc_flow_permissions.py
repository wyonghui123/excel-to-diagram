# -*- coding: utf-8 -*-
"""DocFlow 权限 helper（L25 S4-05）。

口径:
  · 管理操作权限码：doc_flow_rule:manage / doc_flow_lookup:manage（权限 owner 登记在 v674）；
  · 运行派生/试算强制源 BO 读 + 目标 BO 创建（复用 permission_gate.evaluate）；
  · 无当前用户上下文（CLI/内部调用/单测）时视为系统路径放行；有上下文则严格 fail-closed；
  · API 层在 login_required 后调用同一 helper（未登录交给 login_required 统一 401）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.permission_gate import evaluate, evaluate_code, is_admin_user
from meta.core.user_context import current_user

RULE_MANAGE_PERMISSION = 'doc_flow_rule:manage'
LOOKUP_MANAGE_PERMISSION = 'doc_flow_lookup:manage'
RULE_READ_PERMISSION = 'doc_flow_rule:read'
LOOKUP_READ_PERMISSION = 'doc_flow_lookup:read'


def current_user_info() -> Optional[Dict[str, Any]]:
    try:
        info = current_user()
    except Exception:  # noqa: BLE001
        info = None
    return info if isinstance(info, dict) else None


def user_has_permission(user: Optional[Dict[str, Any]], code: str) -> bool:
    return bool(evaluate_code(user, code))


def is_platform_admin(user: Optional[Dict[str, Any]]) -> bool:
    return is_admin_user(user)


def _forbidden(message: str, details: Optional[Dict[str, Any]] = None):
    from meta.services.doc_flow_service import DocFlowServiceError
    return DocFlowServiceError(
        'DOC_FLOW_FORBIDDEN', message, 403, details=details)


def check_service_permission(code: str, *,
                            user: Optional[Dict[str, Any]] = None) -> None:
    """服务层断言：有用户上下文但缺权限 → 抛 DOC_FLOW_FORBIDDEN（防绕过 API）。"""
    info = user if user is not None else current_user_info()
    if info is None:
        return
    if not user_has_permission(info, code):
        raise _forbidden(
            '无权执行 DocFlow 管理操作: 需要权限 %s' % code,
            {'required_permission': code})


def check_service_any_permission(codes, *,
                                 user: Optional[Dict[str, Any]] = None) -> None:
    info = user if user is not None else current_user_info()
    if info is None:
        return
    if not any(user_has_permission(info, code) for code in codes):
        raise _forbidden(
            '无权执行 DocFlow 操作: 需要权限之一 %s' % list(codes),
            {'required_permission_any': list(codes)})


def check_rule_derive_permissions(rule: Dict[str, Any], *,
                                  user: Optional[Dict[str, Any]] = None) -> None:
    """派生/试算：源 BO 读 + 目标 BO（及目标行 BO）创建。"""
    info = user if user is not None else current_user_info()
    if info is None:
        return
    source_bo = str(rule.get('source_bo') or '').strip()
    checks = []
    if source_bo:
        checks.append((source_bo, 'crud_read', 'read'))
    for key in ('target_bo', 'target_line_bo'):
        target_bo = str(rule.get(key) or '').strip()
        if target_bo:
            checks.append((target_bo, 'crud_create', 'create'))
    for bo_id, action, label in checks:
        decision = evaluate(info, bo_id, action)
        if not decision.allowed:
            raise _forbidden(
                '无权对对象 %s 执行 %s 操作' % (bo_id, label),
                {'object_type': bo_id, 'action': action,
                 'required_permission': decision.required})
