# -*- coding: utf-8 -*-
"""迁移错误码词表（spec FR-012）。

约定:
  · 前端 / CLI 只认错误码，不解析自由文本；
  · 每个错误码都给出处置建议，便于前端直接渲染「下一步做什么」。

行级错误码（`MISSING_REQUIRED` 等 6 个）沿用
`meta/services/import_staging_service.py`，不在本模块重复定义。
"""

# ── 迁移级错误码 ──────────────────────────────────────────────────────────
PLAN_STALE = 'PLAN_STALE'
PLAN_HASH_MISMATCH = 'PLAN_HASH_MISMATCH'
TARGET_DRIFT = 'TARGET_DRIFT'
DEPENDENCY_MISSING = 'DEPENDENCY_MISSING'
COMPARE_REQUIRED = 'COMPARE_REQUIRED'
APPLY_FAILED = 'APPLY_FAILED'
ROLLBACK_UNAVAILABLE = 'ROLLBACK_UNAVAILABLE'
MODE_NOT_ALLOWED = 'MODE_NOT_ALLOWED'
UNMAPPED_TARGET = 'UNMAPPED_TARGET'

#: 处置建议：retry=重新 plan 后重试 / manual=需人工介入 / rollback=需回滚。
RETRY = 'retry'
MANUAL = 'manual'
ROLLBACK = 'rollback'

REMEDIATION = {
    PLAN_STALE: RETRY,
    PLAN_HASH_MISMATCH: RETRY,
    TARGET_DRIFT: MANUAL,
    DEPENDENCY_MISSING: MANUAL,
    COMPARE_REQUIRED: RETRY,
    APPLY_FAILED: ROLLBACK,
    ROLLBACK_UNAVAILABLE: MANUAL,
    MODE_NOT_ALLOWED: MANUAL,
    UNMAPPED_TARGET: MANUAL,
}

#: 错误码 → 默认处置文案（前端提示用，非契约解析）。
MESSAGES = {
    PLAN_STALE: '计划已变化，请重新执行 plan 获取新的 plan_hash',
    PLAN_HASH_MISMATCH: 'plan_hash 与当前计划不一致',
    TARGET_DRIFT: '目标端与期望结构存在漂移',
    DEPENDENCY_MISSING: '缺少依赖对象，无法按计划执行',
    COMPARE_REQUIRED: '执行 apply 前必须先完成 compare',
    APPLY_FAILED: '执行失败，请检查工件后回滚或重试',
    ROLLBACK_UNAVAILABLE: '没有可回滚的版本或回滚失败',
    MODE_NOT_ALLOWED: '该轨道不支持此模式',
    UNMAPPED_TARGET: '目标字段缺少映射来源，已排除在 apply 之外',
}


class MigrationError(Exception):
    """带稳定错误码的迁移异常。"""

    def __init__(self, code: str, message: str = None):
        self.code = code
        self.remediation = REMEDIATION.get(code, MANUAL)
        super().__init__(message or MESSAGES.get(code, code))

    def to_dict(self, **extra) -> dict:
        payload = {
            'error_code': self.code,
            'message': str(self),
            'remediation': self.remediation,
        }
        payload.update(extra)
        return payload
