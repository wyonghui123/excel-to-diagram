# -*- coding: utf-8 -*-
"""伪变量解析（单一实现）—— ``$`` 前缀动态值（DTBO-17 D2 / spec §13.13.1）。

迁移来源：``meta/core/action_executor.py`` 的 ``PseudoVariableResolver``
（历史仅服务 ``field.semantics.auto_fill``）。本模块成为唯一真源：

- ``PseudoVariableResolver``：解析 ``$today / $now / $user.id / $user.name /
  $uuid``（``$org.id`` 上下文不可得，登记 TBD，不硬造）；
- ``PSEUDO_VARIABLES``：变量白名单（加载期校验 ``source_value`` 用）；
- ``resolve_pseudo_variable``：纯函数版解析（供 ``DefaultExecutor`` 等
  无状态调用点使用，user 上下文显式传入）。

``action_executor.PseudoVariableResolver`` 改为从本模块再导出，调用方
（``_pseudo_resolver`` 注入 / auto_fill 解析）零改动。
"""

import uuid
from datetime import date, datetime
from typing import Any, Dict, Optional

#: 伪变量白名单（与 resolve 分支一一对应；加载期校验 source_value 用）。
#: 值为业务语义描述（声明校验报错信息引用）。
PSEUDO_VARIABLES: Dict[str, str] = {
    "$today": "当前日期（YYYY-MM-DD）",
    "$now": "当前时间（ISO 8601）",
    "$user.id": "当前登录用户 ID（未登录为空串）",
    "$user.name": "当前登录用户名（未登录为空串）",
    "$uuid": "随机 UUID4",
}


def user_context_from_dict(user: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把调用方 user dict 归一为解析器上下文（``user_id`` / ``user_name``）。

    兼容三类来源（缺省空 dict，解析为空串）：
    - ``audit_logger._current_user``：键 ``user_id`` / ``user_name``；
    - ``meta.core.user_context.current_user()``：键 ``user_id`` 或 ``id``、
      ``user_name`` 或 ``username`` / ``display_name``。
    """
    user = user or {}
    user_id = user.get("user_id")
    if user_id in (None, ""):
        user_id = user.get("id", "")
    user_name = user.get("user_name") or user.get("display_name") \
        or user.get("username") or ""
    return {"user_id": user_id if user_id is not None else "",
            "user_name": str(user_name)}


def resolve_pseudo_variable(expression: Any,
                            user_context: Optional[Dict[str, Any]] = None) -> Any:
    """解析单个伪变量；非 ``$`` 前缀原样返回（与历史 auto_fill 行为一致）。

    Args:
        expression: 待解析表达式（通常为字符串）。
        user_context: ``user_context_from_dict`` 归一后的上下文（可省略，
            省略时按未登录处理）。
    """
    if not isinstance(expression, str) or not expression.startswith("$"):
        return expression
    ctx = user_context or {}
    if expression == "$now":
        return datetime.now().isoformat()
    if expression == "$today":
        return date.today().isoformat()
    if expression == "$user.id":
        return ctx.get("user_id", "")
    if expression == "$user.name":
        return ctx.get("user_name", "")
    if expression == "$uuid":
        return str(uuid.uuid4())
    # 未知伪变量：原样返回（运行期宽容）；声明期由 PSEUDO_VARIABLES
    # 白名单校验拦截（不静默放行）。
    return expression


class PseudoVariableResolver:
    """面向实例持有 user 上下文的解析器（action_executor 历史接口）。

    ``resolve(expr, user_context=None)``：显式传入 user_context 时优先生效
    （规则引擎按调用透传），否则用实例持有的上下文（auto_fill 历史路径）。
    """

    def __init__(self, user_context: Optional[Dict[str, Any]] = None):
        # 与历史 action_executor 行为一致：falsy 入参落为新空 dict；
        # 非 falsy 时保留原引用（调用方 set_audit_user 会整体替换再同步）。
        self._user_context = user_context or {}

    @property
    def user_context(self) -> Dict[str, Any]:
        return self._user_context

    @user_context.setter
    def user_context(self, value: Optional[Dict[str, Any]]) -> None:
        self._user_context = value or {}

    def resolve(self, expression: str,
                user_context: Optional[Dict[str, Any]] = None) -> Any:
        if user_context is not None:
            return resolve_pseudo_variable(expression, user_context)
        return resolve_pseudo_variable(expression, self._user_context)
