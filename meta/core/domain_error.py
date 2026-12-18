# -*- coding: utf-8 -*-
"""领域错误基类（平台统一错误码 → HTTP 状态解析）。

唯一事实源：错误码映射集中在 `meta/core/error_mapping.py`。
领域服务只需声明错误 code / message，不要在本地再维护一份 HTTP 状态表。
"""
from __future__ import annotations

from typing import Any, Optional


class DomainError(ValueError):
    """平台领域业务错误基类。"""

    default_http_status = 500

    def __init__(self, code: str, message: str,
                 http_status: Optional[int] = None,
                 data: Any = None):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.data = data
        if http_status is None:
            from meta.core.error_mapping import http_status_for
            http_status = http_status_for(self.code,
                                          default=self.default_http_status)
        self.http_status = int(http_status)

    def as_dict(self) -> dict:
        payload = {'code': self.code, 'message': self.message}
        if self.data is not None:
            payload['data'] = self.data
        return payload


def fail(code: str, message: str, http_status: Optional[int] = None,
         data: Any = None) -> None:
    """抛出平台领域错误。"""
    raise DomainError(code, message, http_status, data)


__all__ = ['DomainError', 'fail']
