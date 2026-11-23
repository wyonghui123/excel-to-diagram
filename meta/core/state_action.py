# -*- coding: utf-8 -*-
"""[P4-0 2026-11-23] 统一状态写入入口（spec-bo-generalization-p4 §5 G1）。

替代各服务里手写的 `_apply_status` / `_apply_transition` 包装，固定顺序：

    ① 读当前状态（同一事务）——调用方不再传 from_state
    ② guard（声明中存在 (from, action)）
    ③ 声明式门控 gate + 状态原因码（[P4-2] T1/T2）
    ④ CAS（状态 + 时间戳 + extra_fields）
    ⑤ effects（按声明顺序执行；event 由 TransitionService 统一投递）
    ⑥ error_factory 映射为各域既有错误码

目标状态只来自 YAML `transitions:` 声明，调用方不可覆盖（单一事实源）。
`dry_run=True` 只返回执行计划，不落库、不执行 effects，供 UI 确认与一致性测试使用。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

from meta.core import concurrency_policy
from meta.core import effects_loader
from meta.core.transition_engine import predicate_fields
from meta.core.transition_service import (
    CODE_RECORD_NOT_FOUND,
    CODE_VERSION_CONFLICT,
    TransitionConflict,
    TransitionService,
)

logger = logging.getLogger(__name__)

#: 门控不满足（声明式条件拒绝本次迁移）
CODE_GATE_FAILED = 'E_TRANSITION_GATE_FAILED'
#: 声明了 reason_required 但未给出原因码
CODE_REASON_REQUIRED = 'E_REASON_REQUIRED'
#: 原因码不在声明的 reason_codes 取值域内
CODE_REASON_INVALID = 'E_REASON_INVALID'
#: effect 声明为 enforced 但平台没有对应执行器
CODE_EFFECT_NOT_IMPLEMENTED = 'E_EFFECT_NOT_IMPLEMENTED'
#: [P4-3 T3] validations 不满足（拒绝型，不落库）
CODE_VALIDATION_FAILED = 'E_VALIDATION_FAILED'
#: [P4-3 T3] determinations 计算失败（缺值 / 除零）
CODE_DETERMINATION_FAILED = 'E_DETERMINATION_FAILED'
#: [P4-5a] 声明 required 但调用方未带 version
CODE_VERSION_REQUIRED = 'E_VERSION_REQUIRED'


def _fetch_row(data_source, table: str, columns: Iterable[str],
               record_id: Any) -> Dict[str, Any]:
    """在同一事务内读取所需列；记录不存在抛 CODE_RECORD_NOT_FOUND。"""
    selected = list(dict.fromkeys(columns))
    sql = 'SELECT {0} FROM {1} WHERE id = ?'.format(', '.join(selected), table)
    row: Optional[Mapping[str, Any]] = None
    query = getattr(data_source, 'query', None)
    if callable(query):
        rows = query(sql, [record_id])
        if rows:
            row = rows[0]
    else:
        cursor = data_source.execute(sql, [record_id])
        fetched = cursor.fetchone()
        if fetched:
            names = [item[0] for item in (cursor.description or [])]
            row = dict(zip(names, fetched)) if names else None
    if row is None:
        raise TransitionConflict(
            '记录不存在: {0}#{1}'.format(table, record_id),
            code=CODE_RECORD_NOT_FOUND)
    if isinstance(row, Mapping):
        return dict(row)
    return dict(zip(selected, row))


def _gate_failure(gate, row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """返回第一个不满足的门控条件；全部满足返回 None。"""
    for condition in gate or ():
        field = condition['field']
        op = condition['op']
        value = condition['value']
        actual = row.get(field)
        if op == 'eq' and actual != value:
            return condition
        if op == 'ne' and actual == value:
            return condition
        if op == 'in' and actual not in (value or ()):
            return condition
        if op == 'not_in' and actual in (value or ()):
            return condition
        if op == 'is_null' and actual not in (None, ''):
            return condition
        if op == 'not_null' and actual in (None, ''):
            return condition
    return None


def _compare(op: str, actual: Any, value: Any) -> bool:
    """单条条件判定（gate / validations 共用；大小比较按数值优先）。"""
    if op == 'eq':
        return actual == value
    if op == 'ne':
        return actual != value
    if op == 'in':
        return actual in (value or ())
    if op == 'not_in':
        return actual not in (value or ())
    if op == 'is_null':
        return actual in (None, '')
    if op == 'not_null':
        return actual not in (None, '')
    if actual in (None, ''):
        return False
    try:
        left, right = float(actual), float(value)
    except (TypeError, ValueError):
        left, right = str(actual), str(value)
    if op == 'gt':
        return left > right
    if op == 'gte':
        return left >= right
    if op == 'lt':
        return left < right
    if op == 'lte':
        return left <= right
    return False


def _validation_failure(validations, pending: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """返回第一条不满足的 validations 条件；全部满足返回 None。"""
    for condition in validations or ():
        if not _compare(condition['op'], pending.get(condition['field']),
                        condition['value']):
            return condition
    return None


def _apply_determinations(determinations,
                          pending: Mapping[str, Any]) -> Dict[str, Any]:
    """按声明顺序计算派生字段；结果以字段 id 为键返回（调用方转物理列）。"""
    results: Dict[str, Any] = {}
    merged = dict(pending)
    for item in determinations or ():
        inputs = [merged.get(name) for name in item['inputs']]
        if item['op'] == 'copy':
            value = inputs[0]
        else:
            try:
                numbers = [float(value) for value in inputs]
            except (TypeError, ValueError):
                raise TransitionConflict(
                    '派生字段 {0} 的输入不是数值: {1}'.format(
                        item['field'], item['inputs']),
                    code=CODE_DETERMINATION_FAILED)
            if item['op'] == 'add':
                value = sum(numbers)
            elif item['op'] == 'sub':
                value = numbers[0] - sum(numbers[1:])
            elif item['op'] == 'mul':
                result = 1.0
                for number in numbers:
                    result *= number
                value = result
            else:  # div
                if any(number == 0 for number in numbers[1:]):
                    raise TransitionConflict(
                        '派生字段 {0} 除数为 0'.format(item['field']),
                        code=CODE_DETERMINATION_FAILED)
                result = numbers[0]
                for number in numbers[1:]:
                    result /= number
                value = result
        results[item['field']] = value
        merged[item['field']] = value
    return results


def _resolve_effects(transition, effect_handlers: Optional[Mapping[str, Callable]],
                     extra_effects: Iterable[Callable[[], Any]]) -> list:
    """按声明顺序解析 effect 执行器；enforced 却缺执行器时拒绝（防静默失效）。"""
    scheduled = list(extra_effects or ())
    for name in transition.effects if transition else ():
        if name == 'event':
            # 由 TransitionService 统一写入 outbox，无需额外执行器
            continue
        handler = (effect_handlers or {}).get(name)
        if handler is not None:
            scheduled.append(handler)
        elif effects_loader.is_enforced(name):
            raise TransitionConflict(
                'effect {0} 声明为 enforced 但缺少执行器'.format(name),
                code=CODE_EFFECT_NOT_IMPLEMENTED)
        else:
            logger.debug('[apply_state] effect %s 仅声明未实现，跳过执行', name)
    return scheduled


def apply_state(data_source, object_type: str, table: str, action: str,
                record_id: Any, *,
                extra_fields: Optional[Dict[str, Any]] = None,
                effects: Iterable[Callable[[], Any]] = (),
                effect_handlers: Optional[Mapping[str, Callable]] = None,
                reason_code: Optional[str] = None,
                expected_version: Any = None,
                error_factory: Optional[Callable[[TransitionConflict], Exception]] = None,
                status_column: str = 'status',
                updated_at_column: Optional[str] = 'updated_at',
                dry_run: bool = False,
                record: Optional[Mapping[str, Any]] = None,
                audit: bool = True,
                transitions: Optional[Iterable[Any]] = None) -> Dict[str, Any]:
    """按声明执行一次状态迁移；返回执行计划 / 迁移结果。

    `transitions` 仅供一致性测试 / 脚手架显式注入声明；生产调用传 None，
    由 TransitionService 从 YAML 加载（避免第二处真源）。
    `record` 为调用方已读记录快照；用于状态机变体（applies_when）选择并
    避免重复查询，缺失的列仍由本模块补齐读取。
    `audit=False` 只允许迁移/种子脚本显式关闭字段级审计（R10）。
    """
    service = TransitionService(
        data_source, object_type, table,
        status_column=status_column, updated_at_column=updated_at_column,
        transitions=tuple(transitions) if transitions is not None else None)

    try:
        # [P4-5a] 并发策略来自对象 YAML 声明；未声明 = 关闭（存量行为零变化）
        policy = concurrency_policy.get_policy(object_type)
        version_column = policy.field if policy and policy.enabled else None

        # 先读当前状态（含行版本与变体判别字段），再按 action + 状态解析声明
        columns = [status_column]
        if version_column and version_column != status_column:
            columns.append(version_column)
        # [P4-5c] applies_when 所需判别字段与状态同一次 SELECT 读取
        for name in predicate_fields(object_type, service.declarations):
            if name not in columns:
                columns.append(name)
        if record is not None:
            row = dict(record)
            missing = [name for name in columns if name not in row]
            if missing:
                row.update(_fetch_row(data_source, table, missing, record_id))
        else:
            row = _fetch_row(data_source, table, columns, record_id)
        from_state = row.get(status_column)

        # [P4-5a] dry_run 不校验版本；其余情况缺 version / 版本过期即拒绝
        if version_column and not dry_run:
            if policy.required and expected_version is None:
                raise TransitionConflict(
                    '动作 {0} 需要行版本 version'.format(action),
                    code=CODE_VERSION_REQUIRED, action=action,
                    from_state=from_state)
            if (expected_version is not None
                    and str(row.get(version_column)) != str(expected_version)):
                raise TransitionConflict(
                    '行版本已变更（当前 {0!r}，期望 {1!r}）'.format(
                        row.get(version_column), expected_version),
                    code=CODE_VERSION_CONFLICT, action=action,
                    from_state=from_state)

        transition = service.resolve(action, from_state, record=row)
        if transition is None:
            raise TransitionConflict(
                '{0} 未声明 transitions，无法执行 {1}'.format(object_type, action),
                action=action, from_state=from_state)

        # [P4-2 T2 / P4-3 T3] 一次读齐门控 / 校验 / 派生所需字段（同事务）
        needed = [condition['field'] for condition in transition.gate]
        needed += [condition['field'] for condition in transition.validations]
        for item in transition.determinations:
            needed.extend(item['inputs'])
        if needed and not all(name in row for name in needed):
            row = _fetch_row(data_source, table,
                             [status_column] + needed, record_id)

        failed = _gate_failure(transition.gate, row)
        if failed is not None:
            raise TransitionConflict(
                '门控未满足: {0} {1} {2!r}（实际 {3!r}）'.format(
                    failed['field'], failed['op'], failed['value'],
                    row.get(failed['field'])),
                action=action, from_state=from_state,
                code=CODE_GATE_FAILED)

        # [P4-2 T1] 状态原因码：声明了原因必须给出且落在取值域内
        if transition.reason_required:
            if reason_code in (None, ''):
                raise TransitionConflict(
                    '动作 {0} 需要状态原因码'.format(action),
                    code=CODE_REASON_REQUIRED, action=action,
                    from_state=from_state)
            if transition.reason_codes and str(reason_code) not in transition.reason_codes:
                raise TransitionConflict(
                    '原因码 {0!r} 不在声明取值域内'.format(reason_code),
                    code=CODE_REASON_INVALID, action=action,
                    from_state=from_state)

        # [P4-3 T3] determinations 先算（派生），validations 后判（拒绝，不落库）
        pending = dict(row)
        pending.update(extra_fields or {})
        derived = _apply_determinations(transition.determinations, pending)
        pending.update(derived)

        invalid = _validation_failure(transition.validations, pending)
        if invalid is not None:
            raise TransitionConflict(
                '校验未通过: {0} {1} {2!r}（实际 {3!r}）'.format(
                    invalid['field'], invalid['op'], invalid['value'],
                    pending.get(invalid['field'])),
                action=action, from_state=from_state,
                code=CODE_VALIDATION_FAILED)

        merged_fields = dict(extra_fields or {})
        merged_fields.update(derived)

        # [P4-5b] 审计需要写入字段的旧值：与状态读取合并为尽量少的 SELECT
        if not dry_run and merged_fields:
            missing = [name for name in merged_fields if name not in row]
            if missing:
                row.update(_fetch_row(data_source, table, missing, record_id))

        # [P4-2 T7] dry_run 只返回计划：不 CAS、不执行 effects、不投递事件
        if dry_run:
            return {
                'object_type': object_type,
                'id': record_id,
                'action': action,
                'from_state': '' if from_state is None else str(from_state),
                'to_state': transition.to_state,
                'extra_fields': merged_fields,
                'determinations': derived,
                'effects': list(transition.effects),
                'reason_code': reason_code,
                'dry_run': True,
            }

        scheduled = _resolve_effects(transition, effect_handlers, effects)
        return service.apply(action, record_id, from_state=from_state,
                             extra_sets=merged_fields, effects=scheduled,
                             expected_version=expected_version,
                             version_column=version_column, record=row,
                             audit=audit, reason_code=reason_code)
    except TransitionConflict as exc:
        if error_factory is not None:
            raise error_factory(exc)
        raise


__all__ = [
    'CODE_DETERMINATION_FAILED', 'CODE_EFFECT_NOT_IMPLEMENTED',
    'CODE_GATE_FAILED', 'CODE_REASON_INVALID', 'CODE_REASON_REQUIRED',
    'CODE_VALIDATION_FAILED', 'CODE_VERSION_CONFLICT', 'CODE_VERSION_REQUIRED',
    'apply_state',
]
