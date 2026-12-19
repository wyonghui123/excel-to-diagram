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
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core.rule_keys import CONTROL_PARAMETER_DIM_FIELDS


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

#: 变体解析候选表列（owner，前端只消费 decision_meta，不手写第二份列清单）
VARIANT_CANDIDATE_FIELDS: Tuple[str, ...] = (
    'code', 'variant_key', 'priority', 'eligible', 'winner', 'reason')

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


def customization_decision_meta() -> Dict[str, Any]:
    """决策配置编辑器所需的 customization 元数据（owner + schema 派生）。

    ``rule_catalog_service`` 与 ``rule_model_audit`` 共用本函数，避免标签/轴/维度
    在两处各自手写；schema 只经 ``schema_metadata`` 读取。
    """
    from meta.core.schema_metadata import schema_field_labels, schema_field_meta

    variant_labels = schema_field_labels('decision_variant')
    parameter_dims = []
    for sort_index, spec in enumerate(PARAMETER_DIM_SPECS):
        meta = schema_field_meta('control_parameter_value', spec.dim) or {}
        parameter_dims.append({
            'dim': spec.dim,
            'context_attr': spec.context_attr,
            'label': meta.get('label') or spec.dim,
            'data_type': meta.get('type') or 'string',
            'nullable': bool(meta.get('nullable', True)),
            'max_length': meta.get('max_length'),
            'sort': sort_index,
        })
    return {
        'axes': [
            {
                'axis': spec.axis,
                'id': spec.axis,
                'scope_column': spec.scope_column,
                'context_fact': spec.context_fact,
                'data_type': spec.data_type,
                'specificity_rank': spec.specificity_rank,
                'label_key': spec.label_key,
                'label': variant_labels.get(spec.scope_column, spec.axis),
            }
            for spec in AXIS_SPECS
        ],
        'specificity_order': list(SPECIFICITY_ORDER),
        'target_types': list(VARIANT_TARGET_TYPES),
        'context_facts': [
            spec['field_id'] for spec in context_fact_specs()],
        'effective_at_fact': 'context.effective_at',
        'fields': variant_labels,
        'entry_fields': schema_field_labels('decision_table_entry'),
        'dependency_fields': schema_field_labels('decision_dependency'),
        'candidate_fields': list(VARIANT_CANDIDATE_FIELDS),
        'parameter_dims': parameter_dims,
    }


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


@dataclass(frozen=True)
class ParameterDimSpec:
    """控制参数维度 → 上下文属性的适配声明（M9d-1）。

    dim 集合/顺序恒等于 ``rule_keys.CONTROL_PARAMETER_DIM_FIELDS``；
    只有异名上下文属性（如 document_type）在此出现。
    """
    dim: str
    context_attr: str


#: 异名上下文属性映射（仅此处出现；同名的直接沿用 dim）
_PARAMETER_CONTEXT_ALIASES = {'document_type_id': 'document_type'}

PARAMETER_DIM_SPECS: Tuple[ParameterDimSpec, ...] = tuple(
    ParameterDimSpec(
        dim=dim,
        context_attr=_PARAMETER_CONTEXT_ALIASES.get(dim, dim),
    )
    for dim in CONTROL_PARAMETER_DIM_FIELDS
)


def control_parameter_dims(context: Any) -> Dict[str, Any]:
    """控制参数解析用的维度字典（由上下文经 PARAMETER_DIM_SPECS 适配）。

    缺失 / 空白维度省略；异名映射（document_type → document_type_id）只在此处
    出现；非法类型抛 RULE_CUSTOMIZATION_CONTEXT_INVALID。
    """
    if context is None:
        return {}
    dims: Dict[str, Any] = {}
    for spec in PARAMETER_DIM_SPECS:
        raw = _context_value(context, spec.context_attr)
        if raw is None and spec.context_attr != spec.dim:
            raw = _context_value(context, spec.dim)
        value = _normalize_axis_value(spec.dim, raw)
        if value is not None:
            dims[spec.dim] = value
    return dims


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


# ---------------------------------------------------------------------------
# 决策变体发布校验纯函数 / 冲突判定 / 缓存失效（§15.1.2 / M9a-2）
# ---------------------------------------------------------------------------

_VARIANT_CODE_RE = re.compile(r'^[a-z][a-z0-9_]*$')
_VARIANT_DEF_KEY_RE = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$')

_CUSTOMIZATION_CACHE_GENERATION = 0
_VARIANT_RESOLUTION_CACHE: Dict[Tuple[Any, ...], 'VariantResolution'] = {}


def customization_cache_generation() -> int:
    """缓存代数：发布/回滚/停用变体或目标时递增，供 M9a-3 解析缓存校验。"""
    return _CUSTOMIZATION_CACHE_GENERATION


def invalidate_customization_cache() -> int:
    """失效定制/变体解析缓存（由发布服务等写路径调用）。"""
    global _CUSTOMIZATION_CACHE_GENERATION
    _CUSTOMIZATION_CACHE_GENERATION += 1
    _VARIANT_RESOLUTION_CACHE.clear()
    return _CUSTOMIZATION_CACHE_GENERATION


def clear_variant_resolution_cache() -> None:
    """清空变体解析缓存但不变更代数（测试隔离用）。"""
    _VARIANT_RESOLUTION_CACHE.clear()


def variant_scope_key(scope: Mapping[str, Any]) -> Tuple[Tuple[str, str], ...]:
    """作用域归一为非空轴 (axis, value) 元组（按 AXIS_SPECS 声明顺序）。"""
    if not isinstance(scope, Mapping):
        raise TypeError('scope 必须是映射')
    items: List[Tuple[str, str]] = []
    for spec in AXIS_SPECS:
        value = _scope_value(scope, spec)
        if _is_wildcard(value):
            continue
        items.append((spec.axis, str(value).strip()))
    return tuple(items)


def _comparable_time(value: Any) -> Optional[datetime]:
    if value is None or value == '':
        return None
    try:
        parsed = _normalize_effective_at(value)
    except ValueError:
        return None
    if parsed is not None and parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def effective_windows_overlap(a_from: Any, a_to: Any,
                              b_from: Any, b_to: Any) -> bool:
    """[from, to) 半开生效窗口相交判定；空边界视为开放。"""
    start_a, end_a = _comparable_time(a_from), _comparable_time(a_to)
    start_b, end_b = _comparable_time(b_from), _comparable_time(b_to)
    if start_b is not None and end_a is not None and not (start_b < end_a):
        return False
    if start_a is not None and end_b is not None and not (start_a < end_b):
        return False
    return True


def variants_conflict(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """同租户同 (target_type, base_key) 的精确同作用域 + 重叠窗口 + 同 priority。"""
    if str(a.get('target_type') or '') != str(b.get('target_type') or ''):
        return False
    if str(a.get('base_key') or '') != str(b.get('base_key') or ''):
        return False
    try:
        priority_a = int(a.get('priority') if a.get('priority') not in (None, '')
                         else 0)
        priority_b = int(b.get('priority') if b.get('priority') not in (None, '')
                         else 0)
    except (TypeError, ValueError):
        return False
    if priority_a != priority_b:
        return False
    if variant_scope_key(a) != variant_scope_key(b):
        return False
    return effective_windows_overlap(
        a.get('effective_from'), a.get('effective_to'),
        b.get('effective_from'), b.get('effective_to'))


def validate_variant_payload(
        data: Mapping[str, Any]) -> List[Tuple[str, str]]:
    """变体定义纯校验：返回 [(error_code, message)]（owner 错误码）。"""
    errors: List[Tuple[str, str]] = []
    if not isinstance(data, Mapping):
        return [(RULE_VARIANT_SCOPE_INVALID, '变体定义必须是对象')]

    target_type = str(data.get('target_type') or '').strip()
    if target_type not in VARIANT_TARGET_TYPES:
        errors.append((
            RULE_VARIANT_TYPE_INVALID,
            'target_type 必须是 %s 之一: %r'
            % ('/'.join(VARIANT_TARGET_TYPES), target_type)))

    code = str(data.get('code') or '').strip()
    if not code or not _VARIANT_CODE_RE.match(code):
        errors.append((
            RULE_VARIANT_SCOPE_INVALID,
            'code 必须是小写 slug: %r' % code))

    key_re = (_VARIANT_CODE_RE if target_type == 'decision_table'
              else _VARIANT_DEF_KEY_RE)
    base_key = str(data.get('base_key') or '').strip()
    variant_key = str(data.get('variant_key') or '').strip()
    if not base_key or not key_re.match(base_key):
        errors.append((
            RULE_VARIANT_SCOPE_INVALID,
            'base_key 格式非法: %r' % base_key))
    if not variant_key or not key_re.match(variant_key):
        errors.append((
            RULE_VARIANT_SCOPE_INVALID,
            'variant_key 格式非法: %r' % variant_key))
    if base_key and variant_key and base_key == variant_key:
        errors.append((
            RULE_VARIANT_SCOPE_INVALID,
            'variant_key 不得等于 base_key（禁止自引用）'))

    if not variant_scope_key(data):
        errors.append((
            RULE_VARIANT_SCOPE_INVALID,
            'scope 至少指定一个轴（全通配变体无意义）'))

    priority = data.get('priority')
    if priority not in (None, ''):
        if isinstance(priority, bool):
            errors.append((
                RULE_VARIANT_SCOPE_INVALID, 'priority 必须为整数'))
        else:
            try:
                int(priority)
            except (TypeError, ValueError):
                errors.append((
                    RULE_VARIANT_SCOPE_INVALID, 'priority 必须为整数'))

    start_raw = data.get('effective_from')
    end_raw = data.get('effective_to')
    start = None
    end = None
    if start_raw not in (None, ''):
        start = _comparable_time(start_raw)
        if start is None:
            errors.append((
                RULE_VARIANT_SCOPE_INVALID,
                'effective_from 非法日期时间: %r' % start_raw))
    if end_raw not in (None, ''):
        end = _comparable_time(end_raw)
        if end is None:
            errors.append((
                RULE_VARIANT_SCOPE_INVALID,
                'effective_to 非法日期时间: %r' % end_raw))
    if start is not None and end is not None and not (start < end):
        errors.append((
            RULE_VARIANT_SCOPE_INVALID,
            'effective_from 必须早于 effective_to'))
    return errors


# ---------------------------------------------------------------------------
# 决策变体解析（§15.1.3 / M9a-3）
# ---------------------------------------------------------------------------

class VariantResolutionError(ValueError):
    """变体解析 fail-closed 错误（带 owner 错误码）。"""

    def __init__(self, message: str, *,
                 code: str = RULE_VARIANT_TARGET_UNAVAILABLE):
        self.code = code
        self.message = message
        super().__init__('[%s] %s' % (code, message))


@dataclass(frozen=True)
class VariantResolution:
    """变体解析结果（explain / trace / simulate 共用信封）。"""

    target_type: str
    base_key: str
    resolved_key: str
    matched_variant_id: Optional[Any] = None
    matched_variant_code: Optional[str] = None
    specificity: Tuple[str, ...] = ()
    priority: Optional[int] = None
    candidates: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)
    context: Dict[str, Any] = field(default_factory=dict)
    ambiguous: bool = False

    @property
    def matched(self) -> bool:
        return self.matched_variant_id is not None

    def to_dict(self) -> Dict[str, Any]:
        return {
            'target_type': self.target_type,
            'base_key': self.base_key,
            'resolved_key': self.resolved_key,
            'matched_variant_id': self.matched_variant_id,
            'matched_variant_code': self.matched_variant_code,
            'matched': self.matched,
            'specificity': list(self.specificity),
            'priority': self.priority,
            'candidates': [dict(item) for item in self.candidates],
            'context': dict(self.context),
            'ambiguous': bool(self.ambiguous),
        }


def _variant_target_active(data_source: Any, target_type: str,
                           key: str) -> bool:
    from meta.core.tenant_sql_guard import tenant_scoped_query

    spec = {
        'decision_table': ('decision_tables', 'code'),
        'decision_definition': ('decision_definitions', 'key'),
    }.get(target_type)
    if not spec:
        return False
    table, column = spec
    try:
        rows = tenant_scoped_query(
            data_source,
            "SELECT status FROM %s WHERE %s = ? AND status = 'active'"
            % (table, column), (key,)) or []
    except Exception:  # noqa: BLE001 - 目标表不可用按 fail-closed
        return False
    return bool(rows)


def _variant_effective_ok(row: Mapping[str, Any],
                          effective_at: Optional[datetime]) -> bool:
    start = _comparable_time(row.get('effective_from'))
    end = _comparable_time(row.get('effective_to'))
    if effective_at is None:
        return start is None and end is None
    if start is not None and effective_at < start:
        return False
    if end is not None and not (effective_at < end):
        return False
    return True


def _variant_specificity_axes(scope: Mapping[str, Any]) -> Tuple[str, ...]:
    axes: List[str] = []
    for axis in SPECIFICITY_ORDER:
        spec = _CONTEXT_AXIS_SPECS_BY_AXIS[axis]
        if not _is_wildcard(_scope_value(scope, spec)):
            axes.append(axis)
    return tuple(axes)


def _variant_rank_key(row: Mapping[str, Any]) -> Tuple[Any, ...]:
    try:
        priority = int(row.get('priority')
                       if row.get('priority') not in (None, '') else 0)
    except (TypeError, ValueError):
        priority = 0
    start = _comparable_time(row.get('effective_from'))
    time_rank = (1, start) if start is not None else (0, datetime.min)
    try:
        row_id = int(row.get('id') or 0)
    except (TypeError, ValueError):
        row_id = 0
    return (specificity_key(row), priority, time_rank, row_id)


def _same_tie_rank(first: Mapping[str, Any],
                   second: Mapping[str, Any]) -> bool:
    if specificity_key(first) != specificity_key(second):
        return False
    first_priority = _variant_rank_key(first)[1]
    second_priority = _variant_rank_key(second)[1]
    if first_priority != second_priority:
        return False
    return _comparable_time(first.get('effective_from')) == \
        _comparable_time(second.get('effective_from'))


def variants_ambiguous(first: Mapping[str, Any],
                       second: Mapping[str, Any]) -> bool:
    """同作用域/同 priority/同 effective_from 的 active 变体歧义对。"""
    return variants_conflict(first, second) and _same_tie_rank(
        first, second)


def resolve_variant_rows(target_type: str, base_key: str, context: Any,
                         variants: Sequence[Mapping[str, Any]],
                         *, target_available=None) -> VariantResolution:
    """从给定变体行解析（纯逻辑，dry-run 快照与 DB 解析共用同一排序）。

    ``target_available`` 可传回调校验命中目标；返回 False 时 fail-closed
    抛 ``RULE_VARIANT_TARGET_UNAVAILABLE``。传 None 时跳过目标可用性校验。
    """
    from meta.core.tenant_context import current_tenant_id

    target_type = str(target_type or '').strip()
    if target_type not in VARIANT_TARGET_TYPES:
        raise VariantResolutionError(
            'target_type 必须是 %s 之一: %r'
            % ('/'.join(VARIANT_TARGET_TYPES), target_type),
            code=RULE_VARIANT_TYPE_INVALID)
    base_key = str(base_key or '').strip()
    if not base_key:
        raise VariantResolutionError('base_key 不能为空',
                                     code=RULE_VARIANT_SCOPE_INVALID)

    tenant = current_tenant_id()
    provided_tenant = _context_value(
        context if context is not None else {}, 'tenant_id')
    if provided_tenant not in (None, '') and str(provided_tenant) != str(tenant):
        raise VariantResolutionError(
            'context.tenant_id 与当前租户不一致',
            code=RULE_CUSTOMIZATION_CONTEXT_INVALID)
    ctx = CustomizationContext.from_context(context, tenant_id=tenant)

    rows = [
        row for row in (variants or [])
        if isinstance(row, Mapping)
        and str(row.get('target_type') or '') == target_type
        and str(row.get('base_key') or '') == base_key
        and str(row.get('status') or 'active') == 'active'
    ]
    effective_at = _comparable_time(ctx.effective_at)
    evaluated: List[Tuple[Mapping[str, Any], bool, bool]] = []
    for row in rows:
        scope_ok = matches_scope(row, ctx)
        window_ok = _variant_effective_ok(row, effective_at)
        evaluated.append((row, scope_ok, window_ok))

    eligible = [
        row for row, scope_ok, window_ok in evaluated
        if scope_ok and window_ok]
    winner = max(eligible, key=_variant_rank_key) if eligible else None
    ambiguous = False
    if winner is not None:
        ambiguous = any(
            row is not winner and _same_tie_rank(row, winner)
            for row in eligible)

    winner_id = winner.get('id') if winner is not None else None
    ranked = sorted(
        [row for row in rows], key=_variant_rank_key, reverse=True)
    candidates: List[Dict[str, Any]] = []
    eval_by_id = {id(row): (scope_ok, window_ok)
                  for row, scope_ok, window_ok in evaluated}
    for row in ranked:
        scope_ok, window_ok = eval_by_id.get(id(row), (False, False))
        is_winner = winner is not None and row is winner
        if not window_ok:
            reason = 'not_effective'
        elif not scope_ok:
            reason = 'scope_mismatch'
        elif is_winner:
            reason = 'tie_id_desc' if ambiguous else 'winner'
        else:
            reason = 'outranked'
        scope_snapshot = {}
        for spec in AXIS_SPECS:
            value = _scope_value(row, spec)
            scope_snapshot[spec.axis] = (
                None if _is_wildcard(value) else str(value).strip())
        try:
            priority_value = int(row.get('priority')
                                 if row.get('priority') not in (None, '')
                                 else 0)
        except (TypeError, ValueError):
            priority_value = 0
        candidates.append({
            'variant_id': row.get('id'),
            'code': str(row.get('code') or ''),
            'variant_key': str(row.get('variant_key') or ''),
            'priority': priority_value,
            'effective_from': row.get('effective_from'),
            'effective_to': row.get('effective_to'),
            'scope': scope_snapshot,
            'specificity': list(_variant_specificity_axes(row)),
            'eligible': bool(scope_ok and window_ok),
            'winner': bool(is_winner),
            'reason': reason,
        })

    snapshot = masked_context_snapshot(ctx)
    if winner is None:
        return VariantResolution(
            target_type=target_type,
            base_key=base_key,
            resolved_key=base_key,
            candidates=tuple(candidates),
            context=snapshot,
        )

    variant_code = str(winner.get('code') or '')
    resolved_key = str(winner.get('variant_key') or '').strip()
    if not resolved_key:
        raise VariantResolutionError(
            '变体 %s 缺少 variant_key' % variant_code,
            code=RULE_VARIANT_TARGET_UNAVAILABLE)
    if target_available is not None and not target_available(resolved_key):
        raise VariantResolutionError(
            '变体 %s 指向的目标不可用: %s' % (variant_code, resolved_key),
            code=RULE_VARIANT_TARGET_UNAVAILABLE)

    return VariantResolution(
        target_type=target_type,
        base_key=base_key,
        resolved_key=resolved_key,
        matched_variant_id=winner_id,
        matched_variant_code=variant_code,
        specificity=_variant_specificity_axes(winner),
        priority=_variant_rank_key(winner)[1],
        candidates=tuple(candidates),
        context=snapshot,
        ambiguous=ambiguous,
    )


def resolve_variant(target_type: str, base_key: str, context: Any = None,
                    *, data_source: Any = None,
                    use_cache: bool = True) -> VariantResolution:
    """按上下文解析基础目标对应的 active 变体（fail-closed，确定性排序）。

    排序：特异性向量 DESC（owner SPECIFICITY_ORDER）→ priority DESC →
    effective_from DESC（空最小）→ id DESC。无候选回退 base_key。
    """
    from meta.core.tenant_context import current_tenant_id
    from meta.core.tenant_sql_guard import tenant_scoped_query

    target_type = str(target_type or '').strip()
    if target_type not in VARIANT_TARGET_TYPES:
        raise VariantResolutionError(
            'target_type 必须是 %s 之一: %r'
            % ('/'.join(VARIANT_TARGET_TYPES), target_type),
            code=RULE_VARIANT_TYPE_INVALID)
    base_key = str(base_key or '').strip()
    if not base_key:
        raise VariantResolutionError('base_key 不能为空',
                                     code=RULE_VARIANT_SCOPE_INVALID)
    tenant = current_tenant_id()
    provided_tenant = _context_value(
        context if context is not None else {}, 'tenant_id')
    if provided_tenant not in (None, '') and str(provided_tenant) != str(tenant):
        raise VariantResolutionError(
            'context.tenant_id 与当前租户不一致',
            code=RULE_CUSTOMIZATION_CONTEXT_INVALID)
    ctx = CustomizationContext.from_context(context, tenant_id=tenant)
    axis_values = tuple(
        (axis, getattr(ctx, axis)) for axis in CUSTOMIZATION_AXES)
    effective_iso = (ctx.effective_at.isoformat()
                     if ctx.effective_at else '')
    cache_key = (
        id(data_source), str(tenant), target_type, base_key,
        axis_values, effective_iso, _CUSTOMIZATION_CACHE_GENERATION)
    if use_cache and cache_key in _VARIANT_RESOLUTION_CACHE:
        return _VARIANT_RESOLUTION_CACHE[cache_key]

    rows: List[Dict[str, Any]] = []
    if data_source is not None:
        try:
            rows = list(tenant_scoped_query(
                data_source,
                "SELECT * FROM decision_variants "
                "WHERE target_type = ? AND base_key = ? "
                "AND status = 'active' ORDER BY id DESC",
                (target_type, base_key)) or [])
        except Exception:  # noqa: BLE001 - 未迁移/无表时按无变体回退 base
            rows = []
    resolution = resolve_variant_rows(
        target_type, base_key, context, rows,
        target_available=lambda key: _variant_target_active(
            data_source, target_type, key))
    if use_cache:
        _VARIANT_RESOLUTION_CACHE[cache_key] = resolution
    return resolution
