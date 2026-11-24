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


def _resolve_approver(params: Mapping[str, Any], context,
                      field: str) -> Optional[int]:
    """审批人优先级：显式字段 → approved_by → 决策上下文 actor / run_as。"""
    value = (params or {}).get(field)
    if value in (None, ''):
        value = (params or {}).get('approved_by')
    if value in (None, ''):
        ctx = context or {}
        value = ctx.get('actor') or ctx.get('run_as')
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _approval_values(options: Mapping[str, Any], params: Mapping[str, Any],
                     context, repo: MetaRepository):
    """把声明解析为审批投影字段值（物理列）；缺审批人时返回失败回执。"""
    target = options.get('approval_status')
    try:
        values: Dict[str, Any] = {repo.column('approval_status'): target}
        approver_field = options.get('approver_field')
        if approver_field:
            approver = _resolve_approver(params, context, approver_field)
            if approver is None:
                return {}, failure(
                    '缺少审批人（{0}）'.format(approver_field),
                    'APPROVER_REQUIRED')
            values[repo.column(approver_field)] = approver
            decided_at_field = options.get('decided_at_field')
            if decided_at_field:
                values[repo.column(decided_at_field)] = MetaRepository.now()
        # [G-B] 字面入参映射：如 reject_reason ← comment；缺失/空串不写
        for field, source in (options.get('copy_fields') or {}).items():
            value = (params or {}).get(source)
            if value in (None, ''):
                continue
            values[repo.column(field)] = value
    except MetaRepositoryError as exc:
        return {}, failure(str(exc), exc.code)
    return values, None


def _apply_framework_update(repo: MetaRepository, object_type: str,
                            target_id: Any, record: Mapping[str, Any],
                            approval_values: Mapping[str, Any],
                            options: Mapping[str, Any],
                            params: Mapping[str, Any],
                            dry_run: bool) -> Dict[str, Any]:
    """经 BO 框架推进状态（[G-B2] 守卫在服务层的对象）。

    `apply_state` 只跑声明式守卫；采购订单等对象的 R-PO-8 / R-PO-12 在服务层，
    因此这类动作必须回到 `bo_framework.execute('crud_update')`，否则会绕开守卫。
    目标状态由声明 `bo_status` 给出，审批投影与状态在同一次 update 落库。
    """
    target_status = str(options.get('bo_status') or '')
    current = str(record.get('status') or '')
    data = {
        'new_status': target_status,
        'approval_status': options.get('approval_status'),
        'object_type': object_type,
        'id': target_id,
    }
    if current == target_status:
        return success(data, '状态已是 {0}（幂等）'.format(current))

    required = options.get('require_status')
    if required:
        allowed = (required,) if isinstance(required, str) else tuple(required)
        if current not in [str(item) for item in allowed]:
            return failure(
                '当前状态 {0} 不允许该动作（只接受 {1}）'.format(
                    current or '空', '/'.join(str(i) for i in allowed)),
                'INVALID_STATUS')
    if dry_run:
        return success(dict(data, dry_run=True), '试运行：未落库')

    from meta.core.bo_framework import bo_framework

    payload: Dict[str, Any] = {'id': target_id, 'status': target_status}
    if options.get('approval_status'):
        payload['approval_status'] = options['approval_status']
    for field, source in (options.get('copy_fields') or {}).items():
        value = (params or {}).get(source)
        if value not in (None, ''):
            payload[field] = value

    result = bo_framework.execute(object_type, 'crud_update', payload)
    if not getattr(result, 'success', False):
        return failure(
            getattr(result, 'message', None) or '状态更新未生效',
            getattr(result, 'error', None) or 'EFFECT_NOT_APPLIED')

    actual = repo.fetch(target_id) or {}
    if str(actual.get('status')) != target_status:
        return failure(
            '状态更新未生效（当前仍为 {0}）'.format(actual.get('status')),
            'EFFECT_NOT_APPLIED')
    data['approval_status'] = (actual.get('approval_status')
                               or options.get('approval_status'))
    return success(data, '状态已推进到 {0}'.format(target_status))


def _apply_approval_only(data_source, repo: MetaRepository, object_type: str,
                         target_id: Any, record: Mapping[str, Any],
                         approval_values: Mapping[str, Any],
                         options: Mapping[str, Any],
                         dry_run: bool) -> Dict[str, Any]:
    """只推进审批投影、不改 status 的动作（[G-A] reject / withdraw 等）。"""
    target = options.get('approval_status')
    try:
        column = repo.column('approval_status')
    except MetaRepositoryError as exc:
        return failure(str(exc), exc.code)
    current = record.get(column)
    data = {
        'new_status': record.get('status'),
        'approval_status': target,
        'object_type': object_type,
        'id': target_id,
    }
    # [G-B] 前置状态白名单（如只允许 submitted 的报价单被审批）
    required = options.get('require_status')
    if required:
        allowed = (required,) if isinstance(required, str) else tuple(required)
        current_status = str(record.get('status') or '')
        if current_status not in [str(item) for item in allowed]:
            return failure(
                '当前状态 {0} 不允许该审批动作（只接受 {1}）'.format(
                    current_status or '空', '/'.join(str(i) for i in allowed)),
                'INVALID_STATUS')

    if str(current or '') == str(target):
        return success(data, '审批状态已是 {0}（幂等）'.format(target))

    expected = options.get('approval_from') or 'pending'
    if str(current or '') != expected:
        return failure(
            '当前审批状态 {0} 不允许决策（只接受 {1}）'.format(
                current or '空', expected),
            'INVALID_STATUS')
    if dry_run:
        return success(dict(data, dry_run=True), '试运行：未落库')

    transaction = getattr(data_source, 'transaction', None)
    with (transaction() if callable(transaction) else nullcontext()):
        updated = repo.update_allowed(target_id, approval_values)
    if not updated:
        return failure('审批状态未生效（记录不存在）', 'EFFECT_NOT_APPLIED')
    return success(data, '审批状态已更新为 {0}'.format(target))


def execute(data_source, object_type: str, action: str,
            params: Optional[Mapping[str, Any]] = None, *,
            context: Optional[Mapping[str, Any]] = None,
            effect_handlers: Optional[Mapping[str, Callable]] = None,
            dry_run: bool = False,
            options: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """执行一次声明式动作，返回 kernel 回执（不抛业务异常）。

    `options` 来自 `action_runtime` 的审批推进声明（[G-A]/[G-B]）：
    `approval_status` / `approval_only` / `approval_from` /
    `approver_field` / `decided_at_field` / `copy_fields` / `require_status`。
    """
    params = dict(params or {})
    options = dict(options or {})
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

        approval_values: Dict[str, Any] = {}
        if options.get('approval_status'):
            approval_values, approval_error = _approval_values(
                options, params, context, repo)
            if approval_error is not None:
                return approval_error

        # [G-B2] 守卫在服务层的对象：回到 BO 框架推进状态，避免绕开 R-PO-8/12
        if options.get('framework_update'):
            return _apply_framework_update(
                repo, object_type, target_id, record, approval_values,
                options, params, dry_run)

        from_state = record.get('status')
        snapshot = _predicate_row(record, object_type, repo)
        transition = transition_engine.select_transition(
            object_type, from_state, action, snapshot)
        if transition is None:
            # [G-A] 只改审批投影、不改 status 的动作（transitions 无自环）
            if options.get('approval_only') and approval_values:
                return _apply_approval_only(
                    data_source, repo, object_type, target_id, record,
                    approval_values, options, dry_run)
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

        extra = _extra_values(transition, params, repo)
        extra.update(approval_values)
        transaction = getattr(data_source, 'transaction', None)
        with (transaction() if callable(transaction) else nullcontext()):
            result = apply_state(
                data_source, object_type, repo.table, action, target_id,
                extra_fields=extra,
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
    if approval_values:
        data['approval_status'] = options.get('approval_status')
    if dry_run:
        data['dry_run'] = True
    return success(data, '状态已推进到 {0}'.format(new_status))


def make_handler(object_type: str, action: str,
                 options: Optional[Mapping[str, Any]] = None
                 ) -> Callable[..., Dict[str, Any]]:
    """生成 registry 可注册的 handler（签名与既有 handler 一致）。"""
    declared = dict(options or {})

    def handler(params: Dict[str, Any], context: Dict[str, Any] = None) -> Dict[str, Any]:
        data_source = _default_data_source()
        if data_source is None:
            return failure('数据源未初始化', 'DATA_SOURCE_UNAVAILABLE')
        return execute(data_source, object_type, action, params or {},
                       context=context, options=declared)

    handler.__name__ = 'generic_{0}_{1}_handler'.format(
        object_type.replace('.', '_'), action.replace('.', '_'))
    return handler


__all__ = ['execute', 'make_handler']
