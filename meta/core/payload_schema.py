# -*- coding: utf-8 -*-
"""目录项表单 schema 的通用校验（L0）。

单一真源：``service_catalog_items.payload_schema``（K20）。后端 ``validate``
与前端 ``/self/catalog`` 渲染共用同一份 JSON，handler 只保留需查库的跨字段规则。

schema 结构::

    {'version': 1, 'fields': [{'key': 'purpose', 'type': 'enum', ...}, ...]}

字段级支持:
    type / required / required_when / default / max_length / pattern
    enum         内联候选项列表
    enum_type    枚举类型 id（配合 ``enum_resolver`` 校验值域）
    allow_other  前端提示：允许「其他」并填写 other_key（校验不放松值域）
    ref          整数引用（接受数字或纯数字字符串，归一化为 int）

返回 ``(normalized, errors)``：未知字段丢弃、默认值补齐、键排序；
``errors`` 非空即调用方应返回 422。
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

_STRING_TYPES = ('string', 'text')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

Error = Dict[str, str]


def validate(payload: Any, schema: Any, *,
             enum_resolver: Optional[Callable[[str], Iterable[str]]] = None
             ) -> Tuple[Dict[str, Any], List[Error]]:
    """按 schema 校验并规范化 payload。

    Args:
        payload: 原始请求体（``dict``；``None`` 视为空对象）。
        schema: 目录项 ``payload_schema``。
        enum_resolver: ``enum_type_id -> 可选值集合``；未提供时跳过 enum_type 值域校验。
    """
    errors: List[Error] = []
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return {}, [_error('', 'invalid_payload', 'payload 必须是对象')]

    fields = _field_specs(schema)
    normalized: Dict[str, Any] = {}

    for spec in fields:
        key = str(spec.get('key') or '').strip()
        if not key:
            continue
        declared = str(spec.get('type') or 'string').strip().lower()
        value = payload.get(key)

        if _is_empty(value) and 'default' in spec:
            value = spec.get('default')

        if _is_empty(value):
            if _required(spec, payload):
                errors.append(_error(key, 'required', '{0} 必填'.format(_label(spec, key))))
            continue

        value, field_errors = _coerce(key, value, declared, spec, enum_resolver)
        errors.extend(field_errors)
        if field_errors:
            continue
        if declared in _STRING_TYPES and spec.get('max_length'):
            limit = int(spec.get('max_length'))
            if len(str(value)) > limit:
                errors.append(_error(
                    key, 'max_length', '{0} 长度不能超过 {1}'.format(_label(spec, key), limit)))
                continue
        pattern = spec.get('pattern')
        if pattern and isinstance(value, str):
            if re.fullmatch(str(pattern), value) is None:
                errors.append(_error(
                    key, 'pattern', '{0} 格式不合法'.format(_label(spec, key))))
                continue

        normalized[key] = value

    return dict(sorted(normalized.items())), errors


def _field_specs(schema: Any) -> List[Dict[str, Any]]:
    if isinstance(schema, dict):
        fields = schema.get('fields')
        if isinstance(fields, list):
            return [item for item in fields if isinstance(item, dict)]
        # 兼容「键 → 规则」的扁平写法
        return [dict(rules or {}, key=key) for key, rules in schema.items()
                if isinstance(rules, dict)]
    if isinstance(schema, list):
        return [item for item in schema if isinstance(item, dict)]
    return []


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _label(spec: Dict[str, Any], key: str) -> str:
    return str(spec.get('label') or key)


def _error(field: str, code: str, message: str) -> Error:
    return {'field': field, 'code': code, 'message': message}


def _required(spec: Dict[str, Any], payload: Dict[str, Any]) -> bool:
    if spec.get('required'):
        return True
    condition = spec.get('required_when')
    if not isinstance(condition, dict):
        return False
    field = condition.get('field')
    if not field:
        return False
    actual = payload.get(field)
    if 'eq' in condition:
        return str(actual) == str(condition.get('eq'))
    if 'equals' in condition:
        return str(actual) == str(condition.get('equals'))
    if 'in' in condition:
        return actual in (condition.get('in') or [])
    return not _is_empty(actual)


def _coerce(key: str, value: Any, declared: str, spec: Dict[str, Any],
            enum_resolver: Optional[Callable[[str], Iterable[str]]]
            ) -> Tuple[Any, List[Error]]:
    """类型归一化 + 值域校验；返回 (值, 错误列表)。"""
    label = _label(spec, key)

    if declared in _STRING_TYPES:
        if not isinstance(value, str):
            return value, [_error(key, 'invalid_type', '{0} 必须是字符串'.format(label))]
        return value.strip(), []

    if declared == 'date':
        if not isinstance(value, str) or _DATE_RE.match(value.strip()) is None:
            return value, [_error(key, 'invalid_type', '{0} 必须是 YYYY-MM-DD'.format(label))]
        return value.strip(), []

    if declared == 'integer':
        number = _as_int(value)
        if number is None:
            return value, [_error(key, 'invalid_type', '{0} 必须是整数'.format(label))]
        return number, []

    if declared == 'number':
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return value, [_error(key, 'invalid_type', '{0} 必须是数字'.format(label))]
        return value, []

    if declared == 'boolean':
        if not isinstance(value, bool):
            return value, [_error(key, 'invalid_type', '{0} 必须是布尔值'.format(label))]
        return value, []

    if declared == 'ref':
        number = _as_int(value)
        if number is None:
            return value, [_error(key, 'invalid_ref', '{0} 必须是有效引用'.format(label))]
        return number, []

    if declared == 'enum':
        if not isinstance(value, str):
            return value, [_error(key, 'invalid_type', '{0} 必须是字符串'.format(label))]
        text = value.strip()
        allowed = _enum_values(spec, enum_resolver)
        if allowed is not None and text not in allowed:
            return text, [_error(
                key, 'enum', '{0} 取值不在允许范围: {1}'.format(label, text))]
        return text, []

    return value, []


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r'-?\d+', value.strip()):
        return int(value.strip())
    return None


def _enum_values(spec: Dict[str, Any],
                 enum_resolver: Optional[Callable[[str], Iterable[str]]]
                 ) -> Optional[set]:
    inline = spec.get('enum') or spec.get('enum_values')
    if isinstance(inline, (list, tuple)):
        return {str(item) for item in inline}
    enum_type = spec.get('enum_type')
    if enum_type and enum_resolver is not None:
        try:
            return {str(item) for item in enum_resolver(str(enum_type))}
        except Exception:  # noqa: BLE001 - 枚举不可用时降级为不校验值域
            return None
    return None


__all__ = ['validate']