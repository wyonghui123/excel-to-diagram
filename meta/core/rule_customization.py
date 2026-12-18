# -*- coding: utf-8 -*-
"""定制上下文 owner（spec-rule-model-evolution §15.1.1 / §15.0.1 / M9a-1）。

唯一持有：
  - 作用域轴元数据 ``AXIS_SPECS`` 及派生视图（``CUSTOMIZATION_AXES`` /
    ``SPECIFICITY_ORDER`` / ``scope_column_for`` / ``axis_for_scope_column``）；
  - 上下文事实清单 ``context_fact_specs()``；
  - 变体目标类型 ``VARIANT_TARGET_TYPES``；
  - 作用域匹配与特异性算法 ``matches_scope`` / ``specificity_key``；
  - 错误码常量。

schema 列、fact catalog、resolver、decision_meta、view config 均从本模块派生，
禁止在别处再写一份轴列表或特异性顺序。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Mapping, Optional, Tuple


@dataclass(frozen=True)
class AxisSpec:
    axis: str
    scope_column: str
    context_fact: str
    data_type: str
    specificity_rank: int
    label_key: str
    max_length: int


AXIS_SPECS: Tuple[AxisSpec, ...] = (
    AxisSpec(axis='org_id', scope_column='scope_org_id',
             context_fact='context.org_id', data_type='string',
             specificity_rank=3, label_key='org_id', max_length=64),
    AxisSpec(axis='document_type', scope_column='scope_document_type',
             context_fact='context.document_type', data_type='string',
             specificity_rank=2, label_key='document_type', max_length=64),
    AxisSpec(axis='role_code', scope_column='scope_role_code',
             context_fact='context.role_code', data_type='string',
             specificity_rank=1, label_key='role_code', max_length=64),
)

#: 派生视图：作用域轴顺序（与 AXIS_SPECS 声明顺序一致，禁止调用方另写）
CUSTOMIZATION_AXES: Tuple[str, ...] = tuple(spec.axis for spec in AXIS_SPECS)

#: 派生视图：具体性顺序（越具体越优先；按 specificity_rank 降序）
SPECIFICITY_ORDER: Tuple[str, ...] = tuple(
    spec.axis for spec in sorted(
        AXIS_SPECS, key=lambda item: (-item.specificity_rank, item.axis)))

#: 变体可特化的目标类型（owner，封闭词表）
VARIANT_TARGET_TYPES: Tuple[str, ...] = ('decision_table', 'decision_definition')

#: 错误码常量（owner 唯一定义；消费方禁止复制字符串字面量）
RULE_CUSTOMIZATION_CONTEXT_INVALID = 'RULE_CUSTOMIZATION_CONTEXT_INVALID'
RULE_VARIANT_TYPE_INVALID = 'RULE_VARIANT_TYPE_INVALID'
RULE_VARIANT_TARGET_UNAVAILABLE = 'RULE_VARIANT_TARGET_UNAVAILABLE'
RULE_VARIANT_SCOPE_INVALID = 'RULE_VARIANT_SCOPE_INVALID'
RULE_VARIANT_SCOPE_CONFLICT = 'RULE_VARIANT_SCOPE_CONFLICT'
RULE_VARIANT_AMBIGUOUS = 'RULE_VARIANT_AMBIGUOUS'
RULE_VARIANT_DEP_UNKNOWN = 'RULE_VARIANT_DEP_UNKNOWN'

RULE_CUSTOMIZATION_ERROR_CODES: Tuple[str, ...] = (
    RULE_CUSTOMIZATION_CONTEXT_INVALID,
    RULE_VARIANT_TYPE_INVALID,
    RULE_VARIANT_TARGET_UNAVAILABLE,
    RULE_VARIANT_SCOPE_INVALID,
    RULE_VARIANT_SCOPE_CONFLICT,
    RULE_VARIANT_AMBIGUOUS,
    RULE_VARIANT_DEP_UNKNOWN,
)

_CONTEXT_AXIS_SPECS_BY_AXIS = {spec.axis: spec for spec in AXIS_SPECS}
_CONTEXT_AXIS_SPECS_BY_COLUMN = {spec.scope_column: spec for spec in AXIS_SPECS}


def _context_error(message: str) -> ValueError:
    return ValueError('[%s] %s' % (RULE_CUSTOMIZATION_CONTEXT_INVALID, message))


def scope_column_for(axis: str) -> str:
    """轴名 → schema 作用域列名；未知轴抛 KeyError。"""
    return _CONTEXT_AXIS_SPECS_BY_AXIS[str(axis)].scope_column


def axis_for_scope_column(column: str) -> Optional[str]:
    """作用域列名 → 轴名；非作用域列返回 None。"""
    spec = _CONTEXT_AXIS_SPECS_BY_COLUMN.get(str(column))
    return spec.axis if spec else None


def context_fact_specs() -> Tuple[Dict[str, Any], ...]:
    """上下文事实清单（由 AXIS_SPECS 派生 + 非轴事实 context.effective_at）。"""
    items = []
    for spec in AXIS_SPECS:
        items.append({
            'field_id': spec.context_fact,
            'axis': spec.axis,
            'data_type': spec.data_type,
            'nullable': True,
            'max_length': spec.max_length,
            'label_key': spec.label_key,
        })
    items.append({
        'field_id': 'context.effective_at',
        'axis': None,
        'data_type': 'datetime',
        'nullable': True,
        'max_length': None,
        'label_key': 'effective_at',
    })
    return tuple(items)


#: 上下文事实保留前缀（业务字段/自定义字段不得使用）。
CONTEXT_FACT_PREFIX = 'context.'


def context_fact_spec(field_id: Any) -> Optional[Dict[str, Any]]:
    """按 field_id 取上下文事实声明；非上下文事实返回 None。"""
    text = str(field_id or '')
    if not text.startswith(CONTEXT_FACT_PREFIX):
        return None
    for item in context_fact_specs():
        if item['field_id'] == text:
            return dict(item)
    return None


def is_context_fact(field_id: Any) -> bool:
    """字段是否落在保留的 ``context.`` 命名空间。"""
    return isinstance(field_id, str) and field_id.startswith(CONTEXT_FACT_PREFIX)


def injected_customization(context: Any) -> Any:
    """从求值上下文中取注入的 customizing 对象/映射（只读）。

    支持 ``{'customization': ...}`` / ``{'customization_context': ...}``
    求值上下文，或直接传 :class:`CustomizationContext` / 带同名属性的对象。
    未注入返回 ``None``，不回退读取 record（避免业务字段伪造上下文）。
    """
    if context is None:
        return None
    if isinstance(context, CustomizationContext):
        return context
    if isinstance(context, Mapping):
        for key in ('customization', 'customization_context'):
            if key in context:
                value = context.get(key)
                if value is not None:
                    return value
        return None
    for attr in ('customization', 'customization_context'):
        value = getattr(context, attr, None)
        if value is not None:
            return value
    return None


def _safe_axis_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, bool) or isinstance(value, (dict, list, tuple, set)):
        return None
    return str(value)


def _safe_effective_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        parsed = _normalize_effective_at(value)
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed.isoformat(sep=' ')


def resolve_context_fact(context: Any, field_id: Any) -> Any:
    """解析 ``context.*`` 事实值（只读注入上下文；缺失/非法返回 None）。"""
    spec = context_fact_spec(field_id)
    if spec is None:
        return None
    injected = injected_customization(context)
    if injected is None:
        return None
    axis = spec.get('axis')
    if axis:
        return _safe_axis_text(_context_value(injected, str(axis)))
    return _safe_effective_text(_context_value(injected, 'effective_at'))


def mask_identifier(value: Any) -> Optional[str]:
    """敏感标识脱敏（稳定摘要，不泄露原值）。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]
    return '***' + digest


def masked_context_snapshot(customization: Any) -> Dict[str, Any]:
    """explain/snapshot 用脱敏上下文快照（tenant_id 只输出摘要）。"""
    if customization is None:
        customization = {}
    snapshot: Dict[str, Any] = {
        'tenant_id': mask_identifier(_context_value(customization, 'tenant_id')),
    }
    for spec in AXIS_SPECS:
        snapshot[spec.axis] = _safe_axis_text(
            _context_value(customization, spec.axis))
    snapshot['item_group_id'] = _safe_axis_text(
        _context_value(customization, 'item_group_id'))
    snapshot['line_type_id'] = _safe_axis_text(
        _context_value(customization, 'line_type_id'))
    snapshot['effective_at'] = _safe_effective_text(
        _context_value(customization, 'effective_at'))
    return snapshot


def _context_value(context: Any, key: str) -> Any:
    if isinstance(context, Mapping):
        value = context.get(key)
        if value is None and key in ('document_type',):
            value = context.get('document_type_id')
        return value
    return getattr(context, key, None)


def _is_wildcard(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _scope_value(scope: Mapping[str, Any], spec: AxisSpec) -> Any:
    if spec.scope_column in scope:
        return scope.get(spec.scope_column)
    return scope.get(spec.axis)


def matches_scope(scope: Mapping[str, Any], context: Any) -> bool:
    """统一作用域匹配：空/None 为通配，非空必须等于 context 对应轴。"""
    if not isinstance(scope, Mapping):
        raise TypeError('scope 必须是映射')
    for spec in AXIS_SPECS:
        expected = _scope_value(scope, spec)
        if _is_wildcard(expected):
            continue
        actual = _context_value(context, spec.axis)
        if _is_wildcard(actual) or str(actual) != str(expected).strip():
            return False
    return True


def specificity_key(scope: Mapping[str, Any]) -> Tuple[int, ...]:
    """作用域特异性向量（按 SPECIFICITY_ORDER，1=该轴已指定，0=通配）。

    逐维比较时向量越大越具体；只描述作用域，不包含 priority/effective_from/id。
    """
    if not isinstance(scope, Mapping):
        raise TypeError('scope 必须是映射')
    values = []
    for axis in SPECIFICITY_ORDER:
        spec = _CONTEXT_AXIS_SPECS_BY_AXIS[axis]
        values.append(0 if _is_wildcard(_scope_value(scope, spec)) else 1)
    return tuple(values)


def _normalize_axis_value(axis: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, (dict, list, tuple, set)):
        raise _context_error('context 轴 %s 类型非法: %r' % (axis, type(value).__name__))
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, int):
        return str(value)
    raise _context_error('context 轴 %s 类型非法: %r' % (axis, type(value).__name__))


def _normalize_effective_at(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            raise _context_error('context.effective_at 非法日期时间: %r' % value)
    raise _context_error('context.effective_at 类型非法: %r' % type(value).__name__)


@dataclass(frozen=True)
class CustomizationContext:
    """求值/试算上下文；tenant_id 必须来自会话，禁止请求体覆盖。"""

    tenant_id: Optional[Any] = None
    org_id: Optional[str] = None
    document_type: Optional[str] = None
    role_code: Optional[str] = None
    item_group_id: Optional[str] = None
    line_type_id: Optional[str] = None
    effective_at: Optional[datetime] = None

    @classmethod
    def from_context(cls, context: Any, *,
                     tenant_id: Optional[Any] = None,
                     effective_at: Any = None) -> 'CustomizationContext':
        if context is None:
            context = {}
        if not isinstance(context, Mapping) and not hasattr(context, '__dict__'):
            raise _context_error('context 必须是映射或对象')
        axes = {
            spec.axis: _normalize_axis_value(
                spec.axis, _context_value(context, spec.axis))
            for spec in AXIS_SPECS
        }
        item_group_id = _normalize_axis_value(
            'item_group_id', _context_value(context, 'item_group_id'))
        line_type_id = _normalize_axis_value(
            'line_type_id', _context_value(context, 'line_type_id'))
        raw_tenant = tenant_id if tenant_id is not None else _context_value(
            context, 'tenant_id')
        if raw_tenant is not None and isinstance(
                raw_tenant, (dict, list, tuple, set, bool)):
            raise _context_error('tenant_id 类型非法')
        raw_effective = effective_at if effective_at is not None else (
            _context_value(context, 'effective_at'))
        parsed_effective = _normalize_effective_at(raw_effective)
        if parsed_effective is None:
            parsed_effective = datetime.now()
        return cls(
            tenant_id=raw_tenant,
            org_id=axes.get('org_id'),
            document_type=axes.get('document_type'),
            role_code=axes.get('role_code'),
            item_group_id=item_group_id,
            line_type_id=line_type_id,
            effective_at=parsed_effective,
        )

    def axis_values(self) -> Dict[str, Optional[str]]:
        return {axis: getattr(self, axis) for axis in CUSTOMIZATION_AXES}

    def snapshot(self) -> Dict[str, Any]:
        return {
            'tenant_id': self.tenant_id,
            **self.axis_values(),
            'item_group_id': self.item_group_id,
            'line_type_id': self.line_type_id,
            'effective_at': (
                self.effective_at.isoformat() if self.effective_at else None),
        }
