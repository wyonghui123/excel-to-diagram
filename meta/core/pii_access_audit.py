# -*- coding: utf-8 -*-
"""PII 访问审计（子规格 D-PII-05/07）。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §5.2 / §7

口径:
  · 揭示目标由 ``meta.core.pii_targets`` 从 YAML ``semantics.pii`` 派生，
    本模块只保留审计 / 限流 / 用途码，不再维护对象或字段清单；
  · ``access_audit_logs`` 只追加：成功与拒绝都写一行，成功记录用途码与原因；
  · 审计写入失败不吞异常：调用方据此保证「无审计不揭示」。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

AUDIT_TABLE = 'access_audit_logs'
GRANT_TABLE = 'pii_reveal_grants'

#: 揭示动作标识（审计表 action 列）
AUDIT_ACTION = 'pii_reveal'
#: 审计查询动作（§7.2：查了谁的时间段）
QUERY_ACTION = 'query'
#: 导出动作（§8：每文件一条，含行数与 SHA-256 指纹）
EXPORT_ACTION = 'export'

#: 默认限流：60 次/小时/用户（子规格 §5.2）
RATE_LIMIT_PER_HOUR = 60

#: 用途码内置码表（P0；P1 迁移到数据字典 `pii_purpose_code`）
PURPOSE_CODES = frozenset({
    'payroll_processing',
    'compliance_review',
    'onboarding_verification',
    'audit_investigation',
    'employee_service',
    'system_job',
})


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