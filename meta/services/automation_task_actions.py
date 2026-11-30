# -*- coding: utf-8 -*-
"""自动化任务 BO Action（设备集成层 P2）。

声明于 `meta/schemas/automation_task.yaml` 的 `action_runtime:` 块，共 3 个：

  · `automation_task.dispatch` —— CREATED→DISPATCHED（attempt_count+1）
  · `automation_task.cancel`   —— 非终态→CANCELLED
  · `automation_task.retry`    —— FAILED→DISPATCHED（retryable 且未超上限）

口径：状态写入全部委托 `AutomationTaskService`（唯一写入方）；本模块只做参数
收敛、用户上下文注入与错误翻译；事务边界由服务层自持。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.services.automation_task_service import (
    AutomationTaskError,
    AutomationTaskService,
)

logger = logging.getLogger(__name__)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _task_id(params: Dict[str, Any]) -> Any:
    return params.get('id') or params.get('task_id')


def _service() -> AutomationTaskService:
    return AutomationTaskService()


def _task_no(result: Dict[str, Any]) -> str:
    return ((result or {}).get('task') or {}).get('task_no') or ''


def dispatch_handler(params: Dict[str, Any],
                     context=None) -> Dict[str, Any]:
    """BO Action：`automation_task.dispatch`（下发任务）。"""
    inject_user_context()
    task_id = _task_id(params)
    if _blank(task_id):
        return _fail('缺少任务 id', 'INVALID_ARGUMENT')
    try:
        result = _service().dispatch(task_id)
    except AutomationTaskError as error:
        return _fail(str(error), error.code)
    return _ok(result, '任务已下发：{0}'.format(_task_no(result)))


def cancel_handler(params: Dict[str, Any],
                   context=None) -> Dict[str, Any]:
    """BO Action：`automation_task.cancel`（取消任务）。"""
    inject_user_context()
    task_id = _task_id(params)
    if _blank(task_id):
        return _fail('缺少任务 id', 'INVALID_ARGUMENT')
    try:
        result = _service().cancel(task_id)
    except AutomationTaskError as error:
        return _fail(str(error), error.code)
    return _ok(result, '任务已取消：{0}'.format(_task_no(result)))


def retry_handler(params: Dict[str, Any],
                  context=None) -> Dict[str, Any]:
    """BO Action：`automation_task.retry`（重试失败任务）。"""
    inject_user_context()
    task_id = _task_id(params)
    if _blank(task_id):
        return _fail('缺少任务 id', 'INVALID_ARGUMENT')
    try:
        result = _service().retry(task_id)
    except AutomationTaskError as error:
        return _fail(str(error), error.code)
    return _ok(result, '任务已重试：{0}'.format(_task_no(result)))