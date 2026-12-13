# -*- coding: utf-8 -*-
"""用户上下文原语：当前请求用户 / 管理员判定 / 后台线程用户上下文。

依据: docs/specs/spec-bo-generalization-p8-2026-12-12.md §8（P9-1 用户上下文下沉 core）

口径（P9-1b 双真源收敛）：
  · `current_user()`：有 flask 请求上下文时只读 `g.current_user`；否则读线程局部
    user；两者皆无返回 None（调用方保留原有兜底，不在本模块抛异常）；
  · `is_admin(user_info=None)`：拥有 `'*'` 通配权限即视为管理员，判定收敛到
    `core.permission_gate.is_admin_user`；
  · 线程局部 user：供无 flask.g 的 async export/import / 后台作业线程使用，
    必须保存完整 user dict（含 permissions），否则 is_admin 永远返回 False。

迁移来源（调用方零改动，原模块同名再导出）：
  · `meta/services/auth_middleware.get_current_user` / `is_admin`
  · `meta/services/query_service` 的 `_thread_local` 与 `set_thread_user` 等
"""

import threading
from typing import Any, Dict, Optional

#: 线程局部 user 容器（后台线程无 flask.g，由 export/import 进入时写入）
_thread_local = threading.local()


def current_user() -> Optional[Dict[str, Any]]:
    """当前用户：flask 请求上下文优先，其次后台线程局部（job / export / import）。

    [P8-P9-1b] 双真源收敛口径：
      · 有请求上下文时**只读** `g.current_user` —— 后台线程遗留的 thread-local
        不会污染 web 请求（`export_import_api` 同步导出路径在线程内设置后不清理）；
      · 无请求上下文（job / export / import 线程）读 `_thread_local.user`，
        使后台线程的 `is_admin` / 审计用户不再退化为「未登录」；
      · 两者都没有时返回 None（原实现抛 RuntimeError，调用方均已有 try/except
        兜底，对外行为等价）。
    """
    try:
        from flask import g, has_app_context, has_request_context

        if has_app_context() and has_request_context():
            return getattr(g, 'current_user', None)
    except Exception:  # noqa: BLE001 - flask 不可用或上下文探测失败时走线程局部
        pass
    return getattr(_thread_local, 'user', None)


def is_admin(user_info: Optional[Dict[str, Any]] = None) -> bool:
    """是否拥有 `'*'` 通配权限（V1 简化口径：只查通配）。

    Args:
        user_info: 可选用户信息 dict；为 None 时取 `current_user()`（请求上下文
            优先，后台线程局部兜底）。纯单元测试等均无上下文场景视为未登录。
    """
    if user_info is None:
        try:
            info = current_user()
        except RuntimeError:
            # 在 Flask app context 之外调用（例如纯单元测试）视为未登录
            info = None
    else:
        info = user_info
    if not info:
        return False
    # [FR-005] 通配判定收敛到 PermissionGate
    from meta.core.permission_gate import is_admin_user

    return is_admin_user(info)


def set_thread_user_id(user_id: Any) -> None:
    """[DEPRECATED v1.2.12] 仅传 user_id 无法让 is_admin() 正确判断 admin 身份。

    新代码请用 `set_thread_user(user_dict)`。
    """
    _thread_local.user_id = user_id
    _thread_local.user = None


def set_thread_user(user: Optional[Dict[str, Any]]) -> None:
    """在当前线程设置完整 user dict（含 permissions），供后台线程使用。"""
    _thread_local.user = user
    _thread_local.user_id = user.get('user_id') if user else None


def clear_thread_user_id() -> None:
    """清理当前线程的 user / user_id。"""
    _thread_local.user_id = None
    _thread_local.user = None


def thread_user_id() -> Any:
    """线程局部 user_id（供后台线程的权限兜底路径使用）。"""
    return getattr(_thread_local, 'user_id', None)


def thread_user() -> Optional[Dict[str, Any]]:
    """线程局部完整 user dict。"""
    return getattr(_thread_local, 'user', None)