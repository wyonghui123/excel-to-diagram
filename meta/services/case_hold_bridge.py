# -*- coding: utf-8 -*-
"""[K4 2026-11-20] 平台级 Case — critical 案件挂起/释放桥。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §5.6
分层纪律:
- 只调 `RuleHoldService`（holds 的唯一写入口），不直接写 holds、不 commit。
- 调用方（case_service）保证处于业务写同一事务中。
"""
from __future__ import annotations

from typing import Any, Mapping

from meta.services.rule_hold_service import RuleHoldService

#: critical 案件挂起规则键（spec §5.6 固定）
CASE_HOLD_RULE_KEY = 'case_critical_hold'
#: 挂起对象类型
CASE_HOLD_OBJECT_TYPE = 'case'


def on_case_opened(data_source: Any, case: Mapping[str, Any],
                   actor: str = '') -> bool:
    """critical 案件开案即挂起；非 critical 不写 holds。返回是否新建挂起。"""
    if (case or {}).get('severity') != 'critical':
        return False
    record_id = (case or {}).get('id')
    if record_id is None:
        return False
    return RuleHoldService(data_source).apply(
        CASE_HOLD_OBJECT_TYPE,
        record_id,
        CASE_HOLD_RULE_KEY,
        code=(case or {}).get('case_no'),
        reason='critical case opened',
        applied_by=actor or None,
    )


def on_case_closed(data_source: Any, case_id: Any, actor: str = '') -> int:
    """关闭/取消案件时释放 critical 挂起；返回释放条数。"""
    return RuleHoldService(data_source).release(
        object_type=CASE_HOLD_OBJECT_TYPE,
        record_id=case_id,
        rule_key=CASE_HOLD_RULE_KEY,
        released_by=actor or None,
    )
