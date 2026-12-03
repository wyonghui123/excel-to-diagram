# -*- coding: utf-8 -*-
"""签署服务商适配器契约（平台中立）。

口径（spec §5.2）：
- 能力真源唯一在 ``capabilities()``；DB 的 ``capabilities_json`` 只能是其子集。
- 平台只依赖本文件的抽象与数据结构，不感知任何厂商字段/签名方式。
- 对 ``origin='external'`` 的请求，``create_request`` / ``remind`` /
  ``cancel_request`` 必须抛 ``NotSupported``（D-ES-14）。
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set


class ProviderError(Exception):
    """适配器不可用或配置非法。"""


class NotSupported(ProviderError):
    """适配器不支持该操作（如外部托管请求的发起/催办）。"""


class CallbackVerificationError(ProviderError):
    """回调验签失败（服务层应返回 401 且不落库）。"""


@dataclass(frozen=True)
class RateLimit:
    """厂商限频声明；服务层据此退避，禁止无界重试。"""

    per_hour: int
    burst_per_30s: int
    retry_after: int = 2


@dataclass(frozen=True)
class CallbackEvent:
    """适配器解析回调后的中立事件。"""

    event_type: str
    provider_event_id: str
    occurred_at: datetime
    payload: Dict[str, Any] = field(default_factory=dict)
    provider_request_id: Optional[str] = None
    provider_task_id: Optional[str] = None
    decline_reason: Optional[str] = None
    sign_ip: Optional[str] = None
    sign_user_agent: Optional[str] = None


class SignatureProviderAdapter:
    """所有厂商适配器的基类；未实现的方法默认拒绝，避免静默假成功。"""

    NAME = ''

    def capabilities(self) -> Set[str]:
        raise NotImplementedError

    def rate_limit(self) -> RateLimit:
        raise NotImplementedError

    def create_request(self, ds, request, participants: Iterable, documents: Iterable,
                       *, tenant_id) -> str:
        raise NotImplementedError

    def cancel_request(self, ds, request, *, tenant_id) -> None:
        raise NotImplementedError

    def remind(self, ds, request, *, tenant_id) -> None:
        raise NotImplementedError

    def query_status(self, ds, request, *, tenant_id) -> List[CallbackEvent]:
        raise NotImplementedError

    def download_signed(self, ds, request, document, *, tenant_id) -> bytes:
        raise NotImplementedError

    def download_evidence(self, ds, request, *, tenant_id) -> Optional[bytes]:
        raise NotImplementedError

    def verify_callback(self, headers, body) -> CallbackEvent:
        raise NotImplementedError

    # ------------------------------------------------------------ 共用守卫

    @staticmethod
    def _reject_external(request) -> None:
        """外部托管请求禁止平台再发起/催办/撤回。"""
        origin = _field(request, 'origin')
        if origin == 'external':
            raise NotSupported('外部托管请求只同步结果，平台不得发起/催办/撤回')


def _field(obj, name):
    """同时兼容 dict 与 sqlite3.Row。"""
    if isinstance(obj, dict):
        return obj.get(name)
    try:
        return obj[name]
    except (TypeError, IndexError, KeyError):
        return getattr(obj, name, None)