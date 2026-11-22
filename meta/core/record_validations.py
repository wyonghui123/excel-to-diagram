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
    'regex', 'in',
})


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
                    mode: str = 'create') -> List[str]:
    """按声明校验单条记录；返回错误消息列表（未声明返回空）。"""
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
    return errors
