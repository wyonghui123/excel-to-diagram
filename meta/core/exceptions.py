# -*- coding: utf-8 -*-
"""
核心异常定义

定义数据源和事务相关的异常类型。
"""


class ConcurrentModificationError(Exception):
    """并发修改异常 — 乐观锁版本不匹配"""
    pass


class FieldPolicyViolationError(Exception):
    """字段策略违反异常 — FieldPolicy 校验失败

    [R-MM-03 R12] 状态矩阵导致的写入拒绝使用 `field_not_writable_in_state`，
    与普通 `FIELD_NOT_EDITABLE` 区分，便于前端定位「已过账不可改」而非权限不足。
    """

    code = 'FIELD_NOT_EDITABLE'
    status_code = 400

    def __init__(self, message: str = "", code: str = None):
        super().__init__(message)
        if code:
            self.code = code


class ValidationFailedError(Exception):
    """校验失败异常 — 元数据驱动校验或约束校验失败"""

    def __init__(self, message: str = "", details: list = None):
        super().__init__(message)
        self.details = details or []


def raise_validation(error, field_name=None, rule=None,
                     http_status: int = None) -> None:
    """拼装单元素 details 后抛出 ValidationFailedError（P10-1）。

    字段名 / 规则码由调用方注入（core 不定义任何业务规则码默认值）；
    仅当传入 `http_status` 时才追加该键，保持既有 8 处 details 结构逐位不变。
    """
    detail = {
        'field_name': field_name,
        'rule': rule,
        'message': str(error),
        'i18n_key': '',
        'params': {},
    }
    if http_status is not None:
        detail['http_status'] = http_status
    raise ValidationFailedError(message=str(error), details=[detail])


class StateMachineViolationError(Exception):
    """状态机违规 — 目标状态在当前状态没有声明过的迁移边。"""

    code = 'STATE_MACHINE_VIOLATION'

    def __init__(self, message: str = "", details: list = None):
        super().__init__(message)
        self.details = details or []
