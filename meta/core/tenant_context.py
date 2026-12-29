# -*- coding: utf-8 -*-
"""租户上下文工具（P2）

依据: docs/specs/spec-tenant-model-2026-11-17/spec.md §6.1 / §6.2

优先级: ``flask.g.tenant_id`` → ``session['tenant_id']`` → DEFAULT_TENANT_ID (1)。
无请求上下文（后台任务 / 单测）时返回默认租户，调用方可显式传入。
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Optional

from meta.core.backend_contracts import (
    ENV_TENANT_GUARD_STRICT,
    ENV_TENANT_REQUIRE_CONTEXT,
)
from meta.core.tenancy import DEFAULT_TENANT_ID, PLATFORM_TENANT_ID

logger = logging.getLogger(__name__)

_SESSION_KEY = 'tenant_id'

#: 后台线程 / 异步 worker 的显式租户覆盖（优先于 g/session）
_TENANT_OVERRIDE: ContextVar[Optional[int]] = ContextVar('tenant_override', default=None)

#: 系统作用域（跨租户 / 平台运维 / 登录认证）显式旁路，值为理由（用于审计）
_SYSTEM_SCOPE: ContextVar[Optional[str]] = ContextVar('system_scope', default=None)

_audit_logger = logging.getLogger('meta.tenant.audit')


@contextmanager
def tenant_scope(tenant_id: Optional[int]):
    """在无请求上下文的线程中显式指定租户（退出后自动还原）。"""
    token = _TENANT_OVERRIDE.set(None if tenant_id is None else int(tenant_id))
    try:
        yield
    finally:
        _TENANT_OVERRIDE.reset(token)


def _operator() -> str:
    """当前操作者标识（审计用）；拿不到返回 ``anonymous``。"""
    g = _request_g()
    if g is not None:
        operator = getattr(g, 'user_id', None)
        if operator is not None:
            return str(operator)
    try:
        from flask import session

        operator = session.get('user_id')
        if operator is not None:
            return str(operator)
    except Exception:  # noqa: BLE001 - 无 session
        pass
    return 'anonymous'


@contextmanager
def system_scope(reason: str = 'system'):
    """显式声明系统作用域：跨租户 / 平台运维 / 登录认证。

    进入后租户改写钩子不注入单租户谓词（SQL 原样执行），退出自动还原。
    每次进入都写审计日志（理由 + 操作者 + 进入前租户），平台运维按租户 0 记录。
    """
    reason_text = str(reason or 'system')
    _audit_logger.warning(
        '[TenantAudit] system_scope enter reason=%s operator=%s tenant=%s',
        reason_text,
        _operator(),
        explicit_tenant_id(),
    )
    token = _SYSTEM_SCOPE.set(reason_text)
    try:
        yield
    finally:
        _SYSTEM_SCOPE.reset(token)


def is_system_scope() -> bool:
    """当前是否处于 ``system_scope`` 显式旁路中。"""
    return _SYSTEM_SCOPE.get() is not None


def is_enforce_enabled() -> bool:
    """租户强制隔离开关（``TENANT_ENFORCE_ENABLED``，默认开）。"""
    raw = os.environ.get('TENANT_ENFORCE_ENABLED', '1')
    return str(raw).strip().lower() not in ('0', 'false', 'off', 'no')


def is_guard_strict() -> bool:
    """租户应用层严格模式（``TENANT_GUARD_STRICT``）。

    PG profile 默认开启；SQLite 兼容期默认关闭（旧测试/旧库），
    严格模式下探测异常 / 分类错用 / 缺上下文一律 fail-closed。
    """
    raw = os.environ.get(ENV_TENANT_GUARD_STRICT, '0')
    return str(raw).strip().lower() not in ('0', 'false', 'off', 'no', '')


def _request_g():
    """返回当前请求的 flask.g；无请求上下文时返回 None。"""
    try:
        from flask import g, has_request_context

        return g if has_request_context() else None
    except Exception:  # noqa: BLE001 - Flask 未安装 / 无上下文
        return None


def set_tenant_context(tenant_id: int) -> None:
    """显式设置当前请求租户（拦截器 / 切换接口 / 后台任务使用）。"""
    g = _request_g()
    if g is not None:
        g.tenant_id = int(tenant_id)


def explicit_tenant_id() -> Optional[int]:
    """调用方显式提供的租户 ID（override → g → session）；无上下文返回 None。

    与 :func:`current_tenant_id` 的区别：不回落默认租户 1，供 fail-closed 路径
    （``TENANT_SQL_REWRITE=enforce`` 的改写/写入钩子）判断「上下文是否真的存在」。
    """
    override = _TENANT_OVERRIDE.get()
    if override is not None:
        return int(override)

    g = _request_g()
    if g is not None:
        cached = getattr(g, 'tenant_id', None)
        if cached is not None:
            return int(cached)

    try:
        from flask import session

        raw = session.get(_SESSION_KEY)
    except Exception:  # noqa: BLE001 - 无 session
        raw = None

    if raw is not None:
        tenant_id = int(raw)
        set_tenant_context(tenant_id)
        return tenant_id
    return None


def current_tenant_id() -> int:
    """当前租户 ID。override → g → session → 默认租户 1（兼容旧调用）。

    ``TENANT_REQUIRE_CONTEXT=1``（A1b）时不再回落：无显式上下文直接抛
    ``TenantContextMissingError``（继承 ``BaseException``，不会被业务
    ``except Exception`` 吞掉）。默认关闭，等回落探针清单为空再开。
    """
    tenant_id = explicit_tenant_id()
    if tenant_id is None:
        if is_system_scope():
            return PLATFORM_TENANT_ID
        if _require_context():
            from meta.core.tenant_errors import TenantContextMissingError

            raise TenantContextMissingError(
                'tenant context is required (TENANT_REQUIRE_CONTEXT=1 / TENANT_GUARD_STRICT=1)'
            )
        _record_fallback()
        return DEFAULT_TENANT_ID
    return tenant_id


def _require_context() -> bool:
    """是否强制要求显式租户上下文（``TENANT_REQUIRE_CONTEXT`` 或严格模式）。"""
    if is_guard_strict():
        return True
    raw = os.environ.get(ENV_TENANT_REQUIRE_CONTEXT, '0')
    return str(raw).strip().lower() not in ('0', 'false', 'off', 'no')


_FALLBACK_SITES: set = set()
_FALLBACK_COUNT = 0
_fallback_logger = logging.getLogger('meta.tenant.fallback')


def _fallback_site() -> str:
    """回落发生的位置：第一个不在本模块内的调用帧。"""
    frame = sys._getframe(1)
    while frame is not None and frame.f_globals.get('__name__') == __name__:
        frame = frame.f_back
    if frame is None:
        return 'unknown'
    return '%s:%d' % (frame.f_code.co_filename, frame.f_lineno)


def _record_fallback() -> None:
    """记录一次「无上下文回落默认租户」；同一调用点只告警一次。"""
    global _FALLBACK_COUNT
    _FALLBACK_COUNT += 1
    raw = os.environ.get('TENANT_FALLBACK_PROBE', '1')
    if str(raw).strip().lower() in ('0', 'false', 'off', 'no'):
        return
    site = _fallback_site()
    if site in _FALLBACK_SITES:
        return
    _FALLBACK_SITES.add(site)
    _fallback_logger.warning(
        '[TenantFallback] no tenant context, fallback to %s at %s', DEFAULT_TENANT_ID, site
    )


def get_fallback_stats() -> Dict[str, Any]:
    """探针统计：回落次数 + 去重后的调用点（A1b 影响面清单）。"""
    return {'count': _FALLBACK_COUNT, 'sites': sorted(_FALLBACK_SITES)}


def reset_fallback_stats() -> None:
    global _FALLBACK_COUNT
    _FALLBACK_COUNT = 0
    _FALLBACK_SITES.clear()


if os.environ.get('TENANT_FALLBACK_STATS'):
    atexit.register(
        lambda: print(
            '[TenantFallback][stats] ' + json.dumps(get_fallback_stats(), ensure_ascii=False),
            file=sys.stderr,
        )
    )


def resolve_user_tenant(user_id: Any, data_source: Any = None) -> Optional[int]:
    """查询 ``users.tenant_id``；用户不存在或无列时返回 None。"""
    if user_id is None:
        return None
    try:
        ds = data_source
        if ds is None:
            from meta.core.datasource import get_platform_data_source

            ds = get_platform_data_source()
        with system_scope('auth:resolve_user_tenant'):
            cursor = ds.execute(
                "SELECT tenant_id FROM users WHERE id = ?", [int(user_id)]
            )
            row = cursor.fetchone()
        if not row or row[0] is None:
            return None
        return int(row[0])
    except Exception as e:  # noqa: BLE001 - 兼容未迁移库 / 测试库
        logger.warning('[TenantContext] resolve_user_tenant(%s) failed: %s', user_id, e)
        return None


def is_platform_tenant(tenant_id: Optional[int] = None) -> bool:
    """是否平台层租户（0）。普通会话不得持有。"""
    tid = current_tenant_id() if tenant_id is None else int(tenant_id)
    return tid == PLATFORM_TENANT_ID


def tenant_summary(tenant_id: Optional[int] = None, data_source: Any = None) -> Dict[str, Any]:
    """会话返回体使用的租户摘要（id/code/name/tenant_type）。"""
    tid = current_tenant_id() if tenant_id is None else int(tenant_id)
    try:
        ds = data_source
        if ds is None:
            from meta.core.datasource import get_platform_data_source

            ds = get_platform_data_source()
        row = ds.execute(
            "SELECT id, code, name, tenant_type FROM tenants WHERE id = ?", [tid]
        ).fetchone()
        if row:
            return {
                'id': int(row[0]),
                'code': row[1],
                'name': row[2],
                'tenant_type': row[3],
            }
    except Exception as e:  # noqa: BLE001 - 未迁移库 / 测试库
        logger.debug('[TenantContext] tenant_summary(%s) failed: %s', tid, e)
    return {'id': tid, 'code': '', 'name': '', 'tenant_type': ''}


def tenant_status(tenant_id: Optional[int] = None, data_source: Any = None) -> Optional[str]:
    """查询 ``tenants.status``；表/行缺失返回 None（视为不拦截，兼容旧库）。"""
    tid = current_tenant_id() if tenant_id is None else int(tenant_id)
    try:
        ds = data_source
        if ds is None:
            from meta.core.datasource import get_platform_data_source

            ds = get_platform_data_source()
        row = ds.execute(
            "SELECT status FROM tenants WHERE id = ?", [tid]
        ).fetchone()
        if not row:
            return None
        return row[0]
    except Exception as e:  # noqa: BLE001 - 未迁移库 / 测试库
        logger.debug('[TenantContext] tenant_status(%s) failed: %s', tid, e)
        return None

