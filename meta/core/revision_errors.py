# -*- coding: utf-8 -*-
"""[跨层收敛 B5 2026-12-03] 版本异常下沉 L0。

`RevisionError` 被 `meta/core/action_executor.py` 的 except/raise 直接使用，
放在 L0 以避免 core → services 的异常类型依赖；`revision_service` 原地再导出。
"""


class RevisionError(Exception):
    """带业务错误码的版本异常（API 层据此映射 HTTP 状态码）"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message