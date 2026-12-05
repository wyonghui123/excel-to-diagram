# -*- coding: utf-8 -*-
"""[v444 2026-12-03] 战略合同域统一错误码与异常（D-SC-15）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.6 §8.8 / §8.9

约定:
  · 错误码只在此处定义，服务只引用常量，禁止各服务自写字面量；
  · 可预期失败抛 ContractError；handler 用 to_receipt() 转成动作回执；
  · details 只放结构化上下文（缺失条款编码、审批状态等），不放堆栈。
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class ContractErrorCode:
    """§8.8 错误码单一来源。"""

    # 发布门禁（S-02）
    PUBLISH_GATE_APPROVAL = 'SC_PUBLISH_GATE_APPROVAL'
    PUBLISH_GATE_SIGNATURE = 'SC_PUBLISH_GATE_SIGNATURE'
    PUBLISH_GATE_CLAUSE = 'SC_PUBLISH_GATE_CLAUSE'
    #: 金额/日期不合法（S-02 第四项）
    PUBLISH_GATE_INVALID = 'SC_PUBLISH_GATE_INVALID'

    # 版本 / 快照
    VERSION_IMMUTABLE = 'SC_VERSION_IMMUTABLE'
    VERSION_CONFLICT = 'SC_VERSION_CONFLICT'
    SNAPSHOT_WRITE_FAILED = 'SC_SNAPSHOT_WRITE_FAILED'

    # 引用 / 修订 / 续约
    CONTRACT_NOT_PUBLISHED = 'SC_CONTRACT_NOT_PUBLISHED'
    #: 已发布但不在生效区间内（S-05：仅 published 且生效的战略合同可被运营合同引用）
    CONTRACT_NOT_EFFECTIVE = 'SC_CONTRACT_NOT_EFFECTIVE'
    CONTRACT_NOT_FOUND = 'SC_CONTRACT_NOT_FOUND'
    CONTRACT_TYPE_NOT_FOUND = 'SC_CONTRACT_TYPE_NOT_FOUND'
    VERSION_NOT_FOUND = 'SC_VERSION_NOT_FOUND'
    SIGNATURE_STATE_INVALID = 'SC_SIGNATURE_STATE_INVALID'
    REVISION_TYPE_MISMATCH = 'SC_REVISION_TYPE_MISMATCH'
    REVISION_STATE_INVALID = 'SC_REVISION_STATE_INVALID'
    RENEWAL_STATE_INVALID = 'SC_RENEWAL_STATE_INVALID'
    RENEWAL_DATE_INVALID = 'SC_RENEWAL_DATE_INVALID'
    RENEWAL_NUMBER_UNAVAILABLE = 'SC_RENEWAL_NUMBER_UNAVAILABLE'
    RENEWAL_CREATE_FAILED = 'SC_RENEWAL_CREATE_FAILED'
    RENEWAL_FAILED = 'SC_RENEWAL_FAILED'

    # 运营下发 / 到期 / 义务
    LINK_SYNC_FAILED = 'SC_LINK_SYNC_FAILED'
    EXPIRY_STATE_INVALID = 'SC_EXPIRY_STATE_INVALID'
    OBLIGATION_DISABLED = 'SC_OBLIGATION_DISABLED'
    OBLIGATION_STATE_INVALID = 'SC_OBLIGATION_STATE_INVALID'

    # 租户 / 取号 / 兜底
    TENANT_FORBIDDEN = 'SC_TENANT_FORBIDDEN'
    NUMBER_ALLOCATE_FAILED = 'SC_NUMBER_ALLOCATE_FAILED'
    INVALID_ARGUMENT = 'SC_ERR_INVALID_ARGUMENT'
    ACTION_ERROR = 'SC_ACTION_ERROR'


class ContractError(Exception):
    """战略合同域可预期失败。

    Attributes:
        code: ContractErrorCode 中的常量值。
        details: 结构化上下文（可为空字典）。
    """

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_receipt(self) -> Dict[str, Any]:
        """转成动作层回执（失败）。"""
        receipt = {
            'success': False,
            'data': None,
            'code': self.code,
            'message': self.message,
        }
        if self.details:
            receipt['details'] = self.details
        return receipt