# -*- coding: utf-8 -*-
"""B2C 电商渠道域（D13）共享工具。"""
from __future__ import annotations

import hashlib
import uuid
from typing import Any, Dict, List, Optional

from meta.services.omni_common import (  # noqa: F401 - 复用错误与通用工具
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now,
    parse_date, rows, scoped_rows, table_has_column, tenant_clause, tenant_id,
    today, transaction_scope,
)

PLATFORM_CODES = frozenset({
    'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs',
    'kuaishou', 'dewu',
})
INTERNAL_EVENTS = frozenset({
    'confirm', 'cancel', 'close', 'ship', 'complete', 'ignore',
})


def sha256_hex(text: str) -> str:
    return hashlib.sha256(str(text or '').encode('utf-8')).hexdigest()


def write_audit(data_source: Any, object_type: str, object_id: int,
                action: str, old: Any = None, new: Any = None,
                actor: Any = None, extra: Any = None) -> None:
    if not table_has_column(data_source, 'audit_logs', 'action'):
        return
    try:
        data_source.execute(
            'INSERT INTO audit_logs (created_by, updated_by, log_category, '
            'log_level, object_type, object_id, action, field_name, old_value, '
            'new_value, extra_data, created_at) '
            "VALUES (?, ?, 'business', 'INFO', ?, ?, ?, '*', ?, ?, ?, ?)",
            [str(actor or 'system'), str(actor or 'system'), object_type,
             as_int(object_id), action,
             dumps_json(old) if old is not None else None,
             dumps_json(new) if new is not None else None,
             dumps_json(extra) if extra is not None else None, now()])
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass


def create_exception_task(data_source: Any, title: str, description: str,
                          biz_type: str = 'ecommerce', biz_id: Any = None,
                          priority: str = 'P1') -> Optional[str]:
    """异常闭环：写 tasks（表不可用时返回 None，不阻断主流程）。"""
    if not table_has_column(data_source, 'tasks', 'id'):
        return None
    task_id = 'ECOM-%s' % uuid.uuid4().hex[:16]
    try:
        data_source.insert('tasks', {
            'id': task_id, 'code': task_id, 'title': title[:200],
            'description': description,
            'type': 'exception', 'status': 'pending', 'priority': priority,
            'executor_type': 'human',
            'inputs': dumps_json({'biz_type': biz_type, 'biz_id': biz_id}),
        })
    except Exception:  # noqa: BLE001
        return None
    return task_id
