# -*- coding: utf-8 -*-
"""BO Action: master_data.merge.approve / master_data.merge.reject（MDM-P1 FR-7）

由 ``decision_effect`` 经任务 ``executor_config.decision_actions`` 调用：
- approve → ``execute_merge``，回执 ``new_status='retired'``；
- reject  → 只写审计，业务表零写入，回执 ``new_status='rejected'``。

信封沿用既有 BO Action：``{success, data, message}``，失败附 ``code`` / ``status_code``。
"""

from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)


def _actor(context: Dict[str, Any]) -> str:
    ctx = context or {}
    return str(ctx.get('actor') or ctx.get('user_id') or '')


def _plan(params: Dict[str, Any]) -> Dict[str, Any]:
    params = params or {}
    nested = params.get('merge_plan')
    if isinstance(nested, dict):
        return nested
    return params


def _envelope_error(message: str, code: str = None,
                    status_code: int = None) -> Dict[str, Any]:
    payload = {'success': False, 'data': None, 'message': message}
    if code:
        payload['code'] = code
    if status_code is not None:
        payload['status_code'] = status_code
    return payload


def master_data_merge_approve_handler(params: Dict[str, Any],
                                      context: Dict[str, Any]) -> Dict[str, Any]:
    from meta.core.master_data_merge import MergeError, execute_merge

    plan = _plan(params)
    try:
        result = execute_merge(plan, actor=_actor(context),
                               data_source=(context or {}).get('data_source'),
                               meta_obj=(context or {}).get('meta_obj'))
    except MergeError as e:
        return _envelope_error(e.message, e.code, e.status_code)
    except Exception as e:  # noqa: BLE001
        logger.exception('[master_data.merge] approve 失败: %s', e)
        return _envelope_error('合并执行失败: %s' % e)

    return {
        'success': True,
        'data': result,
        'message': '主数据合并已生效',
    }


def master_data_merge_reject_handler(params: Dict[str, Any],
                                     context: Dict[str, Any]) -> Dict[str, Any]:
    from meta.core.master_data_merge import MergeError, record_rejection

    plan = _plan(params)
    reason = str((params or {}).get('comment') or (params or {}).get('reason') or '')
    try:
        result = record_rejection(plan, actor=_actor(context), reason=reason,
                                  data_source=(context or {}).get('data_source'))
    except MergeError as e:
        return _envelope_error(e.message, e.code, e.status_code)
    except Exception as e:  # noqa: BLE001
        logger.exception('[master_data.merge] reject 失败: %s', e)
        return _envelope_error('合并拒绝落账失败: %s' % e)

    return {
        'success': True,
        'data': result,
        'message': '已拒绝合并申请',
    }
