# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] 错误码 → HTTP 状态映射（spec-bo-generalization-p4 §5 G6）。

问题：错误码散落在 30+ 服务里，新增错误码若忘记映射，API 层会静默回落 500。
做法：映射表集中在本模块，platform_check 用 AST 扫描 `meta/services` + `meta/api` +
`meta/core`（[P7-B5] 扩面）中出现的错误码，覆盖率不足 100% 直接报 ERROR
（不是运行时才发现的 500）。

新增错误码的流程：先在服务里使用，再把它登记到本表并选定状态码。
"""
from __future__ import annotations

import ast
import logging
from pathlib import Path
from typing import Dict, Iterable, List, Set

from meta.core.error_codes import ERROR_HTTP_STATUS as _PLATFORM_STATUS

logger = logging.getLogger(__name__)

#: 未登记错误码的回落状态（仅作运行时兜底；检查器要求覆盖率为 100%）
DEFAULT_HTTP_STATUS = 500

#: 领域码 → HTTP 状态（只登记 `ErrorCode` 枚举之外的业务码；
#: 平台码的默认状态见 `meta/core/error_codes.py`，此处不重复声明）。
#: [R3-1] 历史上 `auth_service_error=500`、`STATE_MACHINE_VIOLATION=400` 等
#: 与平台表重复且取值不同，已统一以平台表为准，避免双源。
BO_HTTP_STATUS: Dict[str, int] = {
    # 平台通用
    'INVALID_ARGUMENT': 400,
    'NOT_FOUND': 404,
    'E_TRANSITION_NOT_ALLOWED': 409,
    'E_STATE_CONFLICT': 409,
    'E_RECORD_NOT_FOUND': 404,
    # [P4-5a] 状态动作行版本（乐观锁）
    'E_VERSION_CONFLICT': 412,
    'E_VERSION_REQUIRED': 428,
    'E_TRANSITION_GATE_FAILED': 409,
    'E_REASON_REQUIRED': 400,
    'E_REASON_INVALID': 400,
    'E_VALIDATION_FAILED': 400,
    'E_EFFECT_NOT_IMPLEMENTED': 500,
    # [P4-5c] 状态机变体（applies_when）
    'E_TRANSITION_AMBIGUOUS': 409,
    'E_TRANSITION_CONTEXT_MISSING': 400,
    # 组织
    'ORG_NOT_RESOLVED': 400,
    # 配置域
    'CONFIG_CONFLICT': 409,
    'CONFIG_INCOMPLETE': 400,
    'CONFIG_INVALID_VALUE': 400,
    'CONFIG_PRICE_MISSING': 400,
    'CONFIG_VERSION_MISMATCH': 409,
    # 字段策略 / 层级
    'FIELD_NOT_EDITABLE': 409,
    'field_not_writable_in_state': 409,
    'field_set_unknown': 400,
    'invalid_params': 400,
    'OBJECT_NOT_CREATABLE': 403,
    'OBJECT_NOT_UPDATABLE': 403,
    'OBJECT_NOT_DELETABLE': 403,
    'OBJECT_NOT_FOUND': 404,
    'PARENT_FIELD_IMMUTABLE': 409,
    'HAS_CHILDREN': 409,
    # 单据动作
    'DOCUMENT_NUMBER_UNAVAILABLE': 503,
    'TO_APPROVE_FAILED': 500,
    'TO_REJECT_FAILED': 500,
    'TRS_CREATE_FAILED': 500,
    'TRS_POST_FAILED': 500,
    'TRS_CANCEL_FAILED': 500,
    'VI_ACTION_FAILED': 500,
    'VI_NOT_FOUND': 404,
    'VI_RED_QTY_EXCEEDED': 409,
    'VI_ADJUSTMENT_EXCEEDED': 409,
    # 组织范围（PermissionDenied 子类）
    'ORG_SCOPE_DENIED': 403,
    'ORG_FUNCTION_MISSING': 403,
    # 批次 / 容器
    'BATCH_MRSL_SHORT': 409,
    'HU_REVERSE_FAILED': 500,
    # [P4] 域错误信封：数值解析非法 → 400（文案不变，只让出口给出 4xx）
    'AMOUNT_NOT_NUMERIC': 400,
    'SCHEDULE_NOT_NUMERIC': 400,
    'TO_QTY_INVALID': 400,
    'TRS_QTY_INVALID': 400,
    'RC_QTY_INVALID': 400,
    'PICKUP_QTY_INVALID': 400,
    'PI_NUMERIC_INVALID': 400,
    'INVALID_NUMBER': 400,
    'INVALID_QTY': 400,
    # [P4] 数量 / 金额口径不符 → 409
    'DN_QTY_EXCEED': 409,
    'INVOICE_AMOUNT_MISMATCH': 409,
    # [HCM 自助/考勤桥接] 批量运维与外部桥接失败统一 5xx；参数/口径冲突 4xx/409
    'ABSENCE_OPS_FAILED': 500,
    'ATTENDANCE_RECALC_FAILED': 500,
    'AUDIT_WRITE_FAILED': 500,
    'LABOR_TYPE_INVALID': 400,
    'TIMESHEET_BRIDGE_HOURS_INVALID': 400,
    'TIMESHEET_BRIDGE_TIME_ENTRY_MISSING': 409,
    'TIMESHEET_BRIDGE_HOURS_MISMATCH': 409,
    # [QMS] 质量判定值非法 → 400
    'QUALITY_RESULT_INVALID': 400,
    # [供应商协同] 供应商订单时间录入被锁定 → 409
    'SUPPLIER_ORDER_TIME_ENTRY_BLOCKED': 409,
    # [财务费控 P0 2026-12-18] 报销 / 政策 / 合规 / 付款错误码（spec §8.4）
    'expense_claim_not_found': 404,
    'expense_policy_not_found': 404,
    'expense_line_not_found': 404,
    'expense_payment_not_found': 404,
    'expense_finding_not_found': 404,
    'expense_invalid_status_transition': 409,
    'expense_concurrent_modification': 409,
    'expense_line_required': 422,
    'expense_currency_mismatch': 422,
    'expense_fx_missing': 422,
    'expense_policy_blocked': 422,
    'expense_receipt_required': 422,
    'expense_allocation_sum_mismatch': 422,
    'expense_advance_insufficient': 409,
    'expense_advance_currency_mismatch': 422,
    'expense_card_transaction_matched': 409,
    'expense_payment_already_exists': 409,
    'expense_line_amount_conflict': 422,
    'expense_funding_source_required': 422,
    'expense_line_invalid_approved_amount': 422,
    'expense_budget_exceeded': 422,
    'expense_invoice_verification_failed': 422,
    'expense_advance_over_applied': 409,
    'expense_sod_violation': 403,
    'expense_assistant_write_forbidden': 403,
    'expense_permission_denied': 403,
    'expense_category_in_use': 409,
    'expense_policy_in_use': 409,
    'expense_policy_rule_in_use': 409,
    'expense_policy_invalid_state': 409,
    'expense_claim_not_editable': 409,
    'expense_finding_invalid_action': 422,
    'expense_finding_reason_required': 422,
    'expense_finding_block_cannot_waive': 422,
    'expense_payment_invalid_state': 409,
    'expense_payment_payee_invalid': 422,
    'expense_audit_open_findings': 422,
    'expense_validation_error': 422,
    'expense_request_not_found': 404,
    'expense_advance_not_found': 404,
    'expense_advance_application_not_found': 404,
    'expense_card_not_found': 404,
    'expense_corporate_card_not_found': 404,
    'expense_card_transaction_not_found': 404,
    'expense_budget_not_found': 404,
    'expense_document_verification_not_found': 404,
    'expense_card_in_use': 409,
    # [客户信用 P0 2026-12-19] 实时敞口 / 检查 / 特批错误码（spec FR-004：业务阻断 422，状态冲突 409）
    'CREDIT_BLOCKED': 422,
    'CREDIT_FROZEN': 422,
    'CREDIT_NO_PROFILE': 422,
    'CREDIT_LIMIT_EXCEEDED': 422,
    'CREDIT_SINGLE_ORDER_LIMIT_EXCEEDED': 422,
    'CREDIT_OVERDUE': 422,
    'CREDIT_RELEASE_REQUIRED': 422,
    'CREDIT_CURRENCY_RATE_MISSING': 422,
    'CREDIT_ACTION_INVALID': 422,
    'CREDIT_SOURCE_DOC_INVALID': 422,
    'CREDIT_INVALID_DATE': 422,
    'CREDIT_READ_ONLY_OBJECT': 422,
    'CREDIT_PROFILE_VALIDATION': 422,
    'CREDIT_PROFILE_INVALID_SCOPE': 422,
    'CREDIT_RELEASE_VALIDATION': 422,
    'CREDIT_RELEASE_INVALID': 422,
    'CREDIT_RELEASE_NOT_ALLOWED': 422,
    'CREDIT_RELEASE_NOT_REQUIRED': 422,
    'CREDIT_RELEASE_FINGERPRINT_MISMATCH': 422,
    'CREDIT_CONCURRENT_CONFLICT': 409,
    'CREDIT_PROFILE_DUPLICATE': 409,
    'CREDIT_PROFILE_REFERENCED': 409,
    'CREDIT_RELEASE_DUPLICATE': 409,
    'CREDIT_RELEASE_STATE_INVALID': 409,
    'CREDIT_RELEASE_DUPLICATE_CONSUME': 409,
    'CREDIT_RELEASE_EXPIRED': 409,
    'CREDIT_PROFILE_NOT_FOUND': 404,
    'CREDIT_RELEASE_NOT_FOUND': 404,
    'CREDIT_SOURCE_NOT_FOUND': 404,
}

_CONFLICTS = {
    code: (status, _PLATFORM_STATUS[code])
    for code, status in BO_HTTP_STATUS.items()
    if code in _PLATFORM_STATUS and _PLATFORM_STATUS[code] != status
}
if _CONFLICTS:
    logger.error(
        '[error_mapping] 领域码与平台码状态冲突（以平台码为准）: %s', _CONFLICTS)

#: 错误码 → HTTP 状态（唯一查询表 = 领域码 ∪ 平台码，平台码优先）。
#: 新增错误码流程：先在服务里使用，再登记到 `BO_HTTP_STATUS` 或 `ErrorCode`。
KNOWN_HTTP_STATUS: Dict[str, int] = {**BO_HTTP_STATUS, **_PLATFORM_STATUS}

#: 扫描时视为「错误码」的关键字参数名
CODE_KEYWORDS = frozenset({
    'code', 'error_code', 'fallback_code', 'domain_code', 'unexpected_code',
    'missing_id_code',
})

#: 成功信封码（如 `code='OK'`）：不是错误码，覆盖率检查跳过。
NON_ERROR_CODES = frozenset({'OK'})


def http_status_for(code: str, default: int = DEFAULT_HTTP_STATUS) -> int:
    """错误码 → HTTP 状态；未登记回落调用方给定 default（缺省 500）。"""
    return KNOWN_HTTP_STATUS.get(str(code), default)


def register_error_codes(mapping: Dict[str, int]) -> None:
    """领域模块启动期登记错误码（单一映射表 = KNOWN_HTTP_STATUS）。"""
    for code, status in (mapping or {}).items():
        if code in BO_HTTP_STATUS and BO_HTTP_STATUS[code] != int(status):
            logger.warning('[error_mapping] 重复登记错误码 %s: %s -> %s',
                           code, BO_HTTP_STATUS[code], status)
        BO_HTTP_STATUS[str(code)] = int(status)
        KNOWN_HTTP_STATUS[str(code)] = int(status)


def collect_service_codes(services_dir: Path) -> Dict[str, List[str]]:
    """AST 扫描服务代码中的错误码（关键字参数 + 类属性 `code`）。

    返回 {code: [file:line, ...]}；语法错误的文件跳过（由 lint 负责）。
    """
    found: Dict[str, List[str]] = {}
    for path in sorted(Path(services_dir).rglob('*.py')):
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg in CODE_KEYWORDS and isinstance(
                            keyword.value, ast.Constant) and isinstance(
                            keyword.value.value, str):
                        found.setdefault(keyword.value.value, []).append(
                            '{0}:{1}'.format(path.as_posix(), node.lineno))
            elif isinstance(node, ast.ClassDef):
                for stmt in node.body:
                    if not isinstance(stmt, ast.Assign):
                        continue
                    if not isinstance(stmt.value, ast.Constant) or not isinstance(
                            stmt.value.value, str):
                        continue
                    for target in stmt.targets:
                        if isinstance(target, ast.Name) and target.id == 'code':
                            found.setdefault(stmt.value.value, []).append(
                                '{0}:{1}'.format(path.as_posix(), stmt.lineno))
    return found


def missing_codes(codes: Iterable[str]) -> Set[str]:
    """返回未登记在映射表内的错误码集合（覆盖率检查用）。

    [P7-B5] 空串不是错误码（DTO 的 `code=""` 占位、成功信封等），直接跳过，
    避免把 `errors|<platform>|` 这种空键写进基线。
    成功信封码（NON_ERROR_CODES，如 `code='OK'`）同理跳过。
    """
    return {code for code in codes
            if code and code not in NON_ERROR_CODES
            and code not in KNOWN_HTTP_STATUS}


__all__ = [
    'CODE_KEYWORDS', 'DEFAULT_HTTP_STATUS', 'KNOWN_HTTP_STATUS',
    'NON_ERROR_CODES', 'collect_service_codes', 'http_status_for',
    'missing_codes', 'register_error_codes',
]
