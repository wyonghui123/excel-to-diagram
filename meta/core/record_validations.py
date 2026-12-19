# -*- coding: utf-8 -*-
"""[DP-05 2026-11-22] 声明式字段校验。

YAML::

    validations:
      - {field: period_end, rule: required}
      - {field: qty, rule: min, value: 0}
      - {field: status, rule: in, values: [draft, active]}
      - {field: end_date, rule: min, other_field: start_date}
      - {field: memo, rule: max_length, value: 200}
      - {field: code, rule: regex, value: '^[A-Z]{2}-\\d+$'}
      - {field: reason, rule: required_if, other_field: status, value: cancelled}

更新（mode='update'）只校验本次提交的字段，避免部分更新误报；
`required_if` 在触发字段出现时恒校验。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Mapping

logger = logging.getLogger(__name__)

RULES = frozenset({
    'required', 'required_if', 'min', 'max', 'min_length', 'max_length',
    'regex', 'in', 'exists_in',
})

_IDENTIFIER_RE = re.compile(r'^[a-z_][a-z0-9_]*$')


def _empty(value: Any) -> bool:
    return value is None or value == '' or value == []


def _as_number(value: Any):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _message(item: Mapping[str, Any], field: str) -> str:
    return str(item.get('message') or '字段 {0} 不满足 {1} 校验'.format(
        field, item.get('rule')))


def validate_record(meta_obj: Any, record: Mapping[str, Any],
                    mode: str = 'create',
                    data_source: Any = None) -> List[str]:
    """按声明校验单条记录；返回错误消息列表（未声明返回空）。

    ``data_source`` 供 `exists_in` 规则查库；声明了 `exists_in` 的写入口必须传入，
    缺失时不静默放行（按声明 message 报错）。
    """
    items = [item for item in (getattr(meta_obj, 'validations', None) or ())
             if isinstance(item, Mapping) and item.get('field') and item.get('rule')]
    errors: List[str] = []
    for item in items:
        field = str(item['field'])
        rule = str(item['rule'])
        if rule not in RULES:
            logger.warning('[validations] 不支持的规则: %s', rule)
            continue
        value = record.get(field)
        present = field in record

        if rule == 'required':
            if mode == 'update' and not present:
                continue
            if _empty(value):
                errors.append(_message(item, field))
            continue

        if rule == 'required_if':
            other = item.get('other_field')
            accepted = item.get('values')
            if accepted is None:
                accepted = [item.get('value')]
            if other in record and record.get(other) in accepted and _empty(value):
                errors.append(_message(item, field))
            continue

        # 其余规则：更新模式下未提交的字段视为不校验
        if mode == 'update' and not present:
            continue
        if _empty(value):
            continue

        if rule in ('min', 'max'):
            right_raw = record.get(item['other_field']) if item.get('other_field') \
                else item.get('value')
            if right_raw is None:
                continue
            left_num = _as_number(value)
            right_num = _as_number(right_raw)
            if left_num is not None and right_num is not None:
                left, right = left_num, right_num
            else:
                # 日期等可字典序比较的字段按字符串比较（YYYY-MM-DD）
                left, right = str(value), str(right_raw)
            if (rule == 'min' and left < right) or (rule == 'max' and left > right):
                errors.append(_message(item, field))
        elif rule in ('min_length', 'max_length'):
            try:
                limit = int(item.get('value'))
            except (TypeError, ValueError):
                continue
            length = len(value)
            if (rule == 'min_length' and length < limit) or \
                    (rule == 'max_length' and length > limit):
                errors.append(_message(item, field))
        elif rule == 'regex':
            pattern = item.get('value')
            if pattern and not re.match(str(pattern), str(value)):
                errors.append(_message(item, field))
        elif rule == 'in':
            accepted = item.get('values') or []
            if value not in accepted:
                errors.append(_message(item, field))
        elif rule == 'exists_in':
            error = _validate_exists_in(item, field, value, data_source)
            if error:
                errors.append(error)
    errors.extend(_validate_declaration_rules(meta_obj, record))
    return errors


def _validate_exists_in(item: Mapping[str, Any], field: str, value: Any,
                        data_source: Any) -> str:
    """`exists_in`：字段值必须在目标表中存在（可租户隔离 / 附加等值过滤）。"""
    message = _message(item, field)
    if data_source is None:
        logger.warning('[validations] exists_in 缺少 data_source: %s', field)
        return message
    table = str(item.get('table') or '')
    value_column = str(item.get('value_column') or 'id')
    if not _IDENTIFIER_RE.match(table) or not _IDENTIFIER_RE.match(value_column):
        logger.warning('[validations] exists_in 非法表/列名: %s.%s', table, value_column)
        return message
    sql = 'SELECT 1 FROM %s WHERE %s = ?' % (table, value_column)
    params: List[Any] = [value]
    filters = item.get('filters')
    if isinstance(filters, Mapping):
        for column, expected in filters.items():
            if not _IDENTIFIER_RE.match(str(column)):
                logger.warning('[validations] exists_in 非法过滤列: %s', column)
                return message
            sql += ' AND %s = ?' % column
            params.append(expected)
    if item.get('tenant_scoped', True):
        try:
            from meta.core.tenant_context import current_tenant_id
            from meta.core.tenant_sql_guard import has_tenant_column
            if has_tenant_column(data_source, table):
                sql += ' AND tenant_id = ?'
                params.append(current_tenant_id())
        except Exception as exc:  # noqa: BLE001 - 探测失败按无租户列处理
            logger.warning('[validations] exists_in 租户列探测失败: %s', exc)
    try:
        row = data_source.execute(sql + ' LIMIT 1', tuple(params)).fetchone()
    except Exception as exc:  # noqa: BLE001 - 查询失败按校验失败（fail-closed）
        logger.warning('[validations] exists_in 查询失败: %s', exc)
        return message
    return '' if row else message


def _validate_declaration_rules(meta_obj: Any,
                                record: Mapping[str, Any]) -> List[str]:
    """执行对象 `rules[type=validation]`（trigger=before_save）声明。

    [B5] 通用 CRUD / 动作 / 批量 / 深插入都汇聚到 validate_record，这里是
    `rules[type=validation]` 的唯一执行入口；manual 触发的规则由既有守卫拦截器执行。
    无声明或规则对象不可求值时零影响。
    """
    rules = getattr(meta_obj, 'rules', None) or ()
    from meta.core.models import RuleTrigger, RuleType
    if not any(getattr(rule, 'rule_type', None) == RuleType.VALIDATION
               for rule in rules):
        return []
    try:
        from meta.core.rule_executor import ExpressionEvaluator, RuleContext
    except Exception as error:  # noqa: BLE001 - 规则执行异常不打断既有字段校验
        logger.warning('[validations] 规则执行器不可用: %s', error)
        return []
    # 记录缺省字段补 None；同时提供 YAML 表达式里的 null 别名
    data = dict(record)
    for field in getattr(meta_obj, 'fields', None) or ():
        field_id = getattr(field, 'id', None)
        if field_id and field_id not in data:
            data[field_id] = None
    data.setdefault('null', None)
    context = RuleContext(meta_obj, data)
    errors: List[str] = []
    for rule in rules:
        if getattr(rule, 'rule_type', None) != RuleType.VALIDATION:
            continue
        triggers = getattr(rule, 'triggers', None) or ()
        if triggers and RuleTrigger.BEFORE_SAVE not in triggers:
            continue
        condition = getattr(rule, 'condition', None) or ''
        action = getattr(rule, 'action', None) or ''
        try:
            if condition and not ExpressionEvaluator.evaluate(condition, context):
                continue
            if condition and not action:
                # 旧口径：仅声明 violation condition，命中即失败
                errors.append(getattr(rule, 'message', '') or 'Validation failed')
                continue
            if action and not ExpressionEvaluator.evaluate(action, context):
                errors.append(getattr(rule, 'message', '') or 'Validation failed')
        except Exception as error:  # noqa: BLE001 - 单条规则求值失败不影响其余规则
            logger.warning('[validations] 规则 %s 求值失败: %s',
                           getattr(rule, 'id', ''), error)
    return errors
