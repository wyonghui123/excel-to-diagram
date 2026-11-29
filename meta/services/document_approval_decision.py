# -*- coding: utf-8 -*-
"""审批任务撤回的单据回退副作用（withdraw）。

[G-B2 2026-11-24] `purchase_order.approve` / `.reject` 已收敛为 `action_runtime`
声明（`framework_update: true` + `bo_status`），经 BO 框架推进状态，R-PO-8 /
R-PO-12 服务层守卫照常生效。

[CAP-07 2026-11-29] 撤回回退处理器统一收口到 `meta.core.approval_flow`
（`WITHDRAW_HANDLERS` 注册表，首批 6 类单据）；本模块只保留任务层的
DataSource / 用户上下文装配与「未注册 → fail-closed」信封映射，保持
`POST /tasks/{id}/withdraw` 的回执契约不变。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.core.approval_flow import ApprovalFlow, ApprovalWithdrawUnsupported

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'purchase_order'


def _envelope_error(message: str, code: str = None) -> Dict[str, Any]:
    payload = {'success': False, 'data': None, 'message': message}
    if code:
        payload['code'] = code
    return payload


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _set_user_context():
    """写入审计日志的用户上下文（无请求上下文时静默跳过）。"""
    return inject_user_context()


def withdraw_approval(object_type: str, record_id: Any) -> Dict[str, Any]:
    """撤回审批：按单据类型分派回退处理器（幂等：已回退 → 同值 no-op success）。

    未注册类型保持 fail-closed（返回 `WITHDRAW_NOT_SUPPORTED`），避免
    「任务已取消但单据仍挂 submitted」的悬挂。回执沿用决策信封
    （`success` + `data.new_status`）。
    """
    _set_user_context()
    try:
        ds = _get_ds()
        return ApprovalFlow(ds).withdraw(object_type, record_id)
    except ApprovalWithdrawUnsupported as error:
        return _envelope_error(str(error), 'WITHDRAW_NOT_SUPPORTED')
    except Exception as error:  # noqa: BLE001 - 统一转为失败信封
        logger.exception('[document_approval] 撤回失败: %s', error)
        return _envelope_error('撤回失败: {0}'.format(error))