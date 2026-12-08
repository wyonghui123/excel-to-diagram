# -*- coding: utf-8 -*-
"""PII 访问审计（子规格 D-PII-05/07）。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §5.2 / §7

口径:
  · 揭示目标由 ``meta.core.pii_targets`` 从 YAML ``semantics.pii`` 派生，
    本模块只保留审计 / 限流 / 用途码，不再维护对象或字段清单；
  · ``access_audit_logs`` 只追加：成功与拒绝都写一行，成功记录用途码与原因；
  · 审计写入失败不吞异常：调用方据此保证「无审计不揭示」；
  · [P2-②] 限流阈值来自控制参数 ``pii_reveal_rate_limit_per_hour``，
    本模块只声明参数码与合法范围，不保留默认值常量。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Optional

logger = logging.getLogger(__name__)

AUDIT_TABLE = 'access_audit_logs'
GRANT_TABLE = 'pii_reveal_grants'

#: 揭示动作标识（审计表 action 列）
AUDIT_ACTION = 'pii_reveal'
#: 审计查询动作（§7.2：查了谁的时间段）
QUERY_ACTION = 'query'
#: 导出动作（§8：每文件一条，含行数与 SHA-256 指纹）
EXPORT_ACTION = 'export'

#: [P2-②] 揭示限流控制参数（全局零维）：次数/小时/用户
RATE_LIMIT_PARAM = 'pii_reveal_rate_limit_per_hour'
#: 合法范围（默认值由参数定义 ``default_value`` 播种，代码不留第二份）
RATE_LIMIT_BOUNDS = (1, 600)

#: 控制参数不可用（定义缺失 / 库未迁移 / 默认值非法）→ fail-closed
CODE_POLICY_UNAVAILABLE = 'PII_POLICY_UNAVAILABLE'

#: 用途码内置码表（P0；P1 迁移到数据字典 `pii_purpose_code`）
PURPOSE_CODES = frozenset({
    'payroll_processing',
    'compliance_review',
    'onboarding_verification',
    'audit_investigation',
    'employee_service',
    'system_job',
})


def _as_bounded_int(raw: Any, low: int, high: int) -> Optional[int]:
    """把原始值转成区间内的整数；空值 / 非整数 / 越界一律返回 None。"""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        number = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


def _definition_default(ds, code: str) -> Any:
    """读取参数定义的默认值（原始值）；定义缺失 / 查询异常返回 None。"""
    try:
        from meta.core.control_parameter_service import ControlParameterResolver
        info = ControlParameterResolver(ds).candidates(code, {})
    except Exception as exc:  # noqa: BLE001 - 缺表 / 未迁移时按不可用处理
        logger.warning('[PII] 读取参数定义失败 code=%s: %s', code, exc)
        return None
    return info.get('default_value')


def read_bounded_int_param(ds, code: str, low: int, high: int) -> Optional[int]:
    """读取整数型控制参数并校验范围（P2-② 统一入口）。

    返回 None 仅表示「定义缺失 / 默认值本身非法」，调用方必须 fail-closed；
    命中值非法（0 / 负数 / 超上限）时回退定义默认值并告警。
    """
    from meta.core.parameter_reader import read_parameter

    raw = read_parameter(ds, code, default=None)
    value = _as_bounded_int(raw, low, high)
    if value is not None:
        return value
    if raw is not None:
        logger.warning('[PII] 参数 %s 取值 %r 超出范围 %s-%s，回退默认值',
                       code, raw, low, high)

    fallback = _definition_default(ds, code)
    value = _as_bounded_int(fallback, low, high)
    if value is not None:
        return value
    if fallback is not None:
        logger.warning('[PII] 参数 %s 默认值 %r 超出范围 %s-%s',
                       code, fallback, low, high)
    else:
        logger.warning('[PII] 参数 %s 未定义或库未迁移，策略不可用', code)
    return None


def rate_limit_per_hour(ds) -> Optional[int]:
    """揭示限流阈值（次/小时/用户）；None = 参数不可用（调用方返回 503）。"""
    return read_bounded_int_param(ds, RATE_LIMIT_PARAM, *RATE_LIMIT_BOUNDS)


def recent_reveal_count(ds, tenant_id: int, user_id: Any,
                        window_seconds: int = 3600) -> int:
    """统计窗口内该用户的揭示尝试次数（含成功与拒绝，用于限流）。"""
    since = (datetime.now() - timedelta(seconds=window_seconds)).isoformat()
    cursor = ds.execute(
        'SELECT COUNT(*) FROM %s WHERE tenant_id = ? AND user_id = ? '
        'AND action = ? AND created_at >= ?' % AUDIT_TABLE,
        (tenant_id, user_id, AUDIT_ACTION, since))
    row = cursor.fetchone()
    return int(row[0] or 0) if row else 0


def write_audit(ds, *, tenant_id: int, user_id: Any, user_name: str,
                object_type: str, object_id: Any, field_name: str,
                purpose_code: str, reason: str, result: str,
                deny_reason: str = '', ip_address: str = '',
                user_agent: str = '', trace_id: str = '',
                request_id: str = '',
                approval_instance_id: Optional[int] = None,
                action: str = AUDIT_ACTION) -> Any:
    """写入一条访问审计（只追加表，禁止 UPDATE/DELETE）。

    ``action`` 默认 ``pii_reveal``；查询/清理等动作显式传入（§7.2）。
    """
    row = {
        'tenant_id': int(tenant_id),
        'user_id': user_id,
        'user_name': (user_name or '')[:128],
        'action': action or AUDIT_ACTION,
        'object_type': object_type,
        'object_id': object_id,
        'field_name': field_name or '',
        'purpose_code': purpose_code or '',
        'reason': (reason or '')[:500],
        'result': result,
        'deny_reason': (deny_reason or '')[:64],
        'ip_address': (ip_address or '')[:64],
        'user_agent': (user_agent or '')[:255],
        'trace_id': (trace_id or '')[:64],
        'request_id': (request_id or '')[:64],
        'approval_instance_id': approval_instance_id,
        'created_at': datetime.now().isoformat(),
    }
    return ds.insert(AUDIT_TABLE, row)


def token_hash(token: str) -> str:
    """授权令牌只存哈希（P1 签发/消费共用口径）。"""
    from meta.core import pii_crypto
    return pii_crypto.sha256_hex(token or '')