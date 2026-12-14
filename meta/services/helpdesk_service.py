# -*- coding: utf-8 -*-
"""[B6-T1 2026-12-15] 服务台内核（域无关）：动作签名骨架，业务实现归 T2。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §3 / §9 T2

定位:
  本服务是「服务台类工单」的通用内核（HR / IT / 财务共享 / 行政均可复用），
  不出现任何 HR 专用分支。域差异全部由 `case_type.domain` + `case_type.config`
  表达（首响小时、关闭/重开天数、close_codes、kb_category、csat_enabled、
  eligible_org_types、work_calendar）。HR 只是一条 profile（4 个 case_type 行）。

为什么 T1 就有这个文件:
  `case.yaml` 的 6 个服务台动作以 `service:` 声明（T1 只落元数据），而
  action_runtime 的加载期守卫要求 `module:Class` 可解析、method 可调用。
  因此这里先给出**签名骨架**，方法体在 T2 实现。

边界（T2 落地时必须遵守）:
  · 状态/阶段/责任人/SLA 时间戳唯一写入口在本服务，内部调用 CaseService，
    不绕过、不另建状态白名单；
  · 服务不得按 domain 写 if/else：域差异只读 case_type.config（D-B6-24）；
  · case_messages 的 INTERNAL 分域在服务层与 API 层双重过滤（D-B6-04）；
  · 首响只写一次（cases.first_responded_at），改派不重置（D-B6-06）。
"""
from __future__ import annotations

from typing import Any, Optional

#: T2 前动作实际调用即 fail-closed，避免「按钮可用但静默成功」
HELPDESK_NOT_IMPLEMENTED = 'HELPDESK_NOT_IMPLEMENTED'


class HelpdeskServiceError(Exception):
    """服务台错误（携带业务错误码，动作回执按 error_map 透传）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


class HelpdeskService:
    """服务台内核（T1 骨架；方法签名与 case.yaml arg_map 对齐）。"""

    def __init__(self, data_source: Optional[Any] = None):
        self.data_source = data_source

    # ── T2 实现 ───────────────────────────────────────────────────────────

    def claim(self, case_id: Any, actor: str = '') -> Any:
        raise HelpdeskServiceError(
            HELPDESK_NOT_IMPLEMENTED, '认领（T2 实现）尚未落地')

    def assign(self, case_id: Any, owner_user_id: str, actor: str = '',
               org_id: Any = None) -> Any:
        raise HelpdeskServiceError(
            HELPDESK_NOT_IMPLEMENTED, '分派（T2 实现）尚未落地')

    def escalate(self, case_id: Any, severity: str, actor: str = '',
                 reason: str = '') -> Any:
        raise HelpdeskServiceError(
            HELPDESK_NOT_IMPLEMENTED, '升级（T2 实现）尚未落地')

    def resolve(self, case_id: Any, note: str, actor: str = '',
                close_code: Optional[str] = None) -> Any:
        raise HelpdeskServiceError(
            HELPDESK_NOT_IMPLEMENTED, '解决（T2 实现）尚未落地')

    def close(self, case_id: Any, actor: str = '') -> Any:
        raise HelpdeskServiceError(
            HELPDESK_NOT_IMPLEMENTED, '关闭（T2 实现）尚未落地')

    def reopen(self, case_id: Any, reason: str, actor: str = '') -> Any:
        raise HelpdeskServiceError(
            HELPDESK_NOT_IMPLEMENTED, '重开（T2 实现）尚未落地')
