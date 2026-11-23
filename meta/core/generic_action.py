# -*- coding: utf-8 -*-
"""[P4-2 2026-11-23] 通用动作执行器（spec-bo-generalization-p4 §5 G4）。

`action_runtime` 未声明 `handler` 的动作走本模块，不再为「改状态 + 写字段」
写 Python handler：

    ① 解析目标 ID（复用 action_kernel.ActionSpec）
    ② 读当前状态并解析 transitions 声明（目标状态只来自 YAML）
    ③ 调 apply_state（gate / reason_codes / CAS / effects 全部由声明驱动）
    ④ 返回 P3-1 kernel 回执（不新增格式）

带 handler 的动作保持原样，二者共存；哪些动作能通用执行由声明决定，
不在代码里维护白名单。
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import Any, Callable, Dict, Mapping, Optional

from meta.core.action_kernel import (
    ActionSpec,
    failure,
    inject_user_context,
    resolve_target_id,
    success,
)
from meta.core.meta_repository import MetaRepository, MetaRepositoryError
from meta.core.state_action import apply_state
from meta.core import transition_engine
from meta.core.transition_service import TransitionConflict

logger = logging.getLogger(__name__)


def _default_data_source():
    """运行期解析业务数据源（不依赖 Flask 请求上下文）。"""
    from meta.services.action_audit import resolve_action_data_source

    return resolve_action_data_source()


def _extra_values(transition, params: Mapping[str, Any],
                  repo: MetaRepository) -> Dict[str, Any]:
    """把声明的 extra_fields 从入参映射为物理列值（缺失即不写，避免清空列）。"""
    values: Dict[str, Any] = {}
    for field in getattr(transition, 'extra_fields', ()) or ():
        column = repo.column(field)
        if field in params:
            values[column] = params[field]
        elif column in params:
            values[column] = params[column]
    return values


def _is_declared_target(object_type: str, action: str, status: str) -> bool:
    """当前状态是否已是该动作某个声明边的目标（幂等 no-op 判定，只读声明）。"""
    for candidate in transition_engine.load_transitions().get(object_type, ()):
        if (candidate.action == action
                and str(candidate.to_state) == str(status)):
            return True
    return False


def _predicate_row(record: Mapping[str, Any], object_type: str,
                   repo: MetaRepository) -> Dict[str, Any]:
    """把 applies_when 字段 id 映射到已读快照（物理列名不同也能命中）。"""
    snapshot = dict(record)
    for field in transition_engine.predicate_fields(object_type):
        if field in snapshot:
            continue
        try:
            column = repo.column(field)
        except MetaRepositoryError:
            continue
        if column in record:
            snapshot[field] = record[column]
    return snapshot


def execute(data_source, object_type: str, action: str,
            params: Optional[Mapping[str, Any]] = None, *,
            context: Optional[Mapping[str, Any]] = None,
            effect_handlers: Optional[Mapping[str, Callable]] = None,
            dry_run: bool = False) -> Dict[str, Any]:
    """执行一次声明式动作，返回 kernel 回执（不抛业务异常）。"""
    params = dict(params or {})
    spec = ActionSpec(
        action_ref='{0}.{1}'.format(object_type, action),
        object_type=object_type,
        missing_id_code='INVALID_ARGUMENT',
    )
    target_id = resolve_target_id(params, spec)
    if target_id is None:
        return failure('缺少目标对象 ID', 'INVALID_ARGUMENT')

    inject_user_context()

    try:
        repo = MetaRepository(data_source, object_type)
        record = repo.fetch(target_id)
        if record is None:
            return failure(
                '{0} 不存在: {1}'.format(object_type, target_id), 'NOT_FOUND')
        from_state = record.get('status')
        snapshot = _predicate_row(record, object_type, repo)
        transition = transition_engine.select_transition(
            object_type, from_state, action, snapshot)
        if transition is None:
            # [P4-2] 与既有 handler 的幂等语义一致：当前状态已是该动作的声明目标时，
            # 重复执行按成功 no-op 返回（审批任务重试不会因目标态已达成而报错）。
            if from_state not in (None, '') and _is_declared_target(
                    object_type, action, from_state):
                return success(
                    {'new_status': from_state, 'object_type': object_type,
                     'id': target_id},
                    '状态已是 {0}（幂等）'.format(from_state))
            return failure(
                '当前状态 {0} 不允许执行 {1}'.format(from_state or '空', action),
                'E_TRANSITION_NOT_ALLOWED')

        transaction = getattr(data_source, 'transaction', None)
        with (transaction() if callable(transaction) else nullcontext()):
            result = apply_state(
                data_source, object_type, repo.table, action, target_id,
                extra_fields=_extra_values(transition, params, repo),
                effect_handlers=effect_handlers,
                reason_code=params.get('reason_code'),
                expected_version=params.get('version'),
                dry_run=dry_run,
                record=snapshot,
            )
    except TransitionConflict as exc:
        return failure(str(exc), exc.code)
    except MetaRepositoryError as exc:
        return failure(str(exc), exc.code)
    except Exception as exc:  # noqa: BLE001 - 未捕获异常统一转失败回执
        logger.exception('[generic-action] %s.%s 执行失败', object_type, action)
        return failure('动作执行失败: {0}'.format(exc), 'action_handler_error')

    new_status = result.get('to_state')
    data = {
        'new_status': new_status,
        'object_type': object_type,
        'id': target_id,
    }
    if dry_run:
        data['dry_run'] = True
    return success(data, '状态已推进到 {0}'.format(new_status))


def make_handler(object_type: str, action: str) -> Callable[..., Dict[str, Any]]:
    """生成 registry 可注册的 handler（签名与既有 handler 一致）。"""

    def handler(params: Dict[str, Any], context: Dict[str, Any] = None) -> Dict[str, Any]:
        data_source = _default_data_source()
        if data_source is None:
            return failure('数据源未初始化', 'DATA_SOURCE_UNAVAILABLE')
        return execute(data_source, object_type, action, params or {},
                       context=context)

    handler.__name__ = 'generic_{0}_{1}_handler'.format(
        object_type.replace('.', '_'), action.replace('.', '_'))
    return handler


__all__ = ['execute', 'make_handler']
