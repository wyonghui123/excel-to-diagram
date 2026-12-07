# -*- coding: utf-8 -*-
"""PII 访问审计与揭示目标解析（子规格 D-PII-05/07）。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §5.2 / §7

口径:
  · 揭示目标由本模块集中声明（对象 → 表 / 密文列 / 解密权限码 / 级别），
    新增可揭示对象只改 ``TARGETS``，不在 API 层散落第二份字段清单；
  · ``access_audit_logs`` 只追加：成功与拒绝都写一行，成功记录用途码与原因；
  · L4 对象在 P0 一律拒绝（授权签发与消费在 P1 落地，见子规格 §13）；
  · 审计写入失败不吞异常：调用方据此保证「无审计不揭示」。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Optional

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

#: L3 可揭示目标：object_type → 对象级配置
TARGETS: Dict[str, Dict[str, Any]] = {
    'person_identification': {
        'table': 'person_identifications',
        'permission': 'person_identification:decrypt',
        'level': 'L3',
        'fields': {
            'id_number': 'id_number_encrypted',
        },
    },
    'person_bank_account': {
        'table': 'person_bank_accounts',
        'permission': 'person_bank_account:decrypt',
        'level': 'L3',
        'fields': {
            'account_no': 'account_no_encrypted',
            'iban': 'iban',
        },
    },
}

#: L4 对象：需双人授权后单次揭示（授权签发/消费见 P1）
L4_OBJECT_TYPES = frozenset({'person_document'})

#: L4 可揭示字段（person_doc 的引用/编号；仅 is_sensitive=1 的文书适用）
TARGETS['person_document'] = {
    'table': 'person_documents',
    'permission': 'person_document:sensitive_read',
    'level': 'L4',
    # 文书引用/编号当前未做列加密：授权后直接返回原值
    'encrypted': False,
    'fields': {
        'document_ref': 'document_ref',
        'document_no': 'document_no',
    },
}


def resolve_target(object_type: Any, field: Any
                   ) -> Optional[Dict[str, Any]]:
    """解析揭示目标；非法/未声明对象或字段返回 None。

    返回 ``{'table', 'permission', 'level', 'column', 'encrypted'}``。
    ``encrypted=False`` 表示该列未做列加密，授权后直接返回原值。
    """
    target = TARGETS.get(str(object_type or ''))
    if not target:
        return None
    column = target['fields'].get(str(field or ''))
    if not column:
        return None
    return {
        'table': target['table'],
        'permission': target['permission'],
        'level': target['level'],
        'column': column,
        'encrypted': bool(target.get('encrypted', True)),
    }


def is_l4_object(object_type: Any) -> bool:
    return str(object_type or '') in L4_OBJECT_TYPES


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