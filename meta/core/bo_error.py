# -*- coding: utf-8 -*-
"""[P4-0 2026-11-23] BO 领域错误基类（spec-bo-generalization-p4 §5 G2）。

目标：把 40 个各写一遍的 `XxxError(Exception)` 收敛为一个基类。
只统一结构（code / rule / field_name / details / http_status / to_dict），
不改变任何既有错误码与文案；各域可继续用子类保留自己的默认值。
"""
from __future__ import annotations

from typing import Any, Dict, Optional


class BoDomainError(Exception):
    """业务对象领域错误基类。

    子类可覆盖类属性 `code / rule / http_status` 提供默认值；
    实例化时显式传入的优先级更高。
    """

    #: [P4] 缺省空串：未显式给 code 的错误由信封出口回落 `rule`，
    #: 避免所有领域错误共享同一个无意义码（E_BO_DOMAIN 不再作为默认）。
    code: str = ''
    rule: str = ''
    http_status: int = 409

    def __init__(self, message: str, *,
                 code: Optional[str] = None,
                 rule: Optional[str] = None,
                 field_name: Optional[str] = None,
                 details: Optional[Dict[str, Any]] = None,
                 http_status: Optional[int] = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if rule is not None:
            self.rule = rule
        self.field_name = field_name
        self.details = details or {}
        if http_status is not None:
            self.http_status = http_status

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'rule': self.rule,
            'field_name': self.field_name,
            'message': self.message,
            'details': self.details,
        }


__all__ = ['BoDomainError']
