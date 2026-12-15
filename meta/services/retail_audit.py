"""零售敏感动作审计统一薄封装（D-R101 / §12.7.16 A2）。

口径:
  · 唯一真源 = 平台 ``audit_logs``，统一经 ``write_business_audit``（禁止直插）；
  · 四要素与前后值固定写入 ``extra_data`` 键（actor_id 由 user_id 落库）:
    device_id / register_id / store_id / before / after / reason_code /
    approval_ref / trace_id；
  · 审计失败只记告警、不影响业务结果（audit-compliance：不因审计回滚业务）；
  · 零售服务不重写脱敏/保留期逻辑，本模块只做参数组装。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from meta.core.audit_service import write_business_audit

logger = logging.getLogger(__name__)


def log_retail_event(data_source: Any, *, object_type: str,
                     object_id: Any, action: str,
                     actor: Optional[str] = None,
                     device_id: Any = None,
                     register_id: Any = None,
                     store_id: Any = None,
                     before: Optional[Dict[str, Any]] = None,
                     after: Optional[Dict[str, Any]] = None,
                     reason_code: Optional[str] = None,
                     approval_ref: Any = None,
                     trace_id: Optional[str] = None,
                     extra: Optional[Dict[str, Any]] = None) -> bool:
    """记录一条零售业务审计；返回是否写入成功（失败不抛给业务）。"""
    payload: Dict[str, Any] = {
        'device_id': None if device_id in (None, '') else str(device_id),
        'register_id': register_id,
        'store_id': store_id,
        'before': before,
        'after': after,
        'reason_code': reason_code,
        'approval_ref': None if approval_ref in (None, '') else str(approval_ref),
        'trace_id': trace_id,
    }
    if extra:
        payload.update({key: value for key, value in extra.items()
                        if value is not None})
    payload = {key: value for key, value in payload.items()
               if value is not None}
    try:
        return bool(write_business_audit(
            data_source, object_type, object_id, action,
            user_id=actor, extra=payload))
    except Exception as error:  # noqa: BLE001 - 审计失败不得影响业务
        logger.warning('[retail_audit] 写入失败 %s:%s %s -> %s',
                       object_type, object_id, action, error)
        return False
