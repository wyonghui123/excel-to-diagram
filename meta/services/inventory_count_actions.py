# -*- coding: utf-8 -*-
"""库存盘点 BO Action（spec §25.11.3 / R-VI-60）。

仅注册 `inventory_count.correct`：

  · 盘点单过账后**保持 posted 且不可逆**（不声明 reversal、不修改已过账事实）；
  · 更正 = 对 post 时生成的「盘点差异调整单」发起红冲（inventory_adjustment.reverse），
    红字镜像行复制 `source_count_line_id` ⇒ 差异回写链闭合。

事务：红冲由 `ReversalOrchestrator` 自持事务，本模块不包外层事务。
"""

import logging
from typing import Any, Dict

from meta.services.inventory_count_service import InventoryCountService
from meta.services.inventory_guard_service import InventoryError

logger = logging.getLogger(__name__)


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _count_id(params: Dict[str, Any]) -> Any:
    return (params.get('count_id') or params.get('inventory_count_id')
            or params.get('id') or params.get('source_doc_id'))


def _current_user() -> Dict[str, Any]:
    try:
        from meta.services.auth_middleware import get_current_user
        return get_current_user() or {}
    except Exception:  # noqa: BLE001 - 无请求上下文时回落系统用户
        return {}


def _set_user_context() -> None:
    """把当前请求用户塞进 BO 框架上下文（审计 / 权限拦截器依赖）。"""
    try:
        from flask import request
        from meta.services.auth_middleware import get_current_user
        from meta.core.bo_framework import bo_framework
        current_user = get_current_user()
        if not current_user:
            return
        bo_framework.set_user_context(
            user_id=current_user.get('user_id'),
            user_name=current_user.get('display_name') or current_user.get(
                'username', 'unknown'),
            ip_address=request.remote_addr,
        )
    except Exception:  # noqa: BLE001
        pass


def _service() -> InventoryCountService:
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return InventoryCountService(
        get_data_source('sqlite', database=get_meta_db_path()))


def correct_handler(params: Dict[str, Any], context: Any = None) -> Dict[str, Any]:
    """BO Action：`inventory_count.correct`（反向调整单 + 差异回写链）。"""
    params = params or {}
    count_id = _count_id(params)
    if not count_id:
        return _fail('缺少盘点单 ID', 'INV_COUNT_NOT_FOUND')
    reason = (params.get('reason') or params.get('correction_reason')
              or params.get('reversal_reason') or '')
    if not reason:
        return _fail('盘点更正必须填写更正原因', 'INV_COUNT_REASON_REQUIRED')

    _set_user_context()
    service = _service()
    try:
        data = service.correct(count_id, reason=reason,
                               user_info=_current_user())
        return _ok(data, '盘点更正成功（差异调整单已红冲）')
    except InventoryError as exc:
        return _fail(exc.message, exc.code)
    except Exception as exc:  # noqa: BLE001 - 统一转业务失败，避免 500
        logger.exception('[inventory_count] correct failed')
        return _fail(str(exc), 'INV_COUNT_ACTION_FAILED')