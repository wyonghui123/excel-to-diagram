# -*- coding: utf-8 -*-
"""平台级电子签署（E-Signature）。

分层（spec §0.1）：
- ``constants``  —— 平台中立枚举与状态机
- ``providers``  —— 厂商适配器注册表（能力真源）
- ``profile``    —— 场景档案（P1）
- ``targets``    —— BO 回写适配器（P1）
- ``service``    —— 事件溯源编排核心
"""

from meta.services.signature.service import (  # noqa: F401
    Conflict,
    NotFound,
    SignatureError,
    cancel_request,
    create_draft,
    get_request_detail,
    handle_callback,
    list_requests,
    rebuild_status,
    record_event,
    submit_request,
)

__all__ = [
    'Conflict',
    'NotFound',
    'SignatureError',
    'cancel_request',
    'create_draft',
    'get_request_detail',
    'handle_callback',
    'list_requests',
    'rebuild_status',
    'record_event',
    'submit_request',
]