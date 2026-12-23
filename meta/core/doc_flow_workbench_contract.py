"""S9-5 通用推拉生单工作台契约（只读 DTO / 参数校验 / issues 统一形状）。

单一 owner：
- 规则元数据来自 ``meta/schemas/doc_flow_rule.yaml`` 与指标配置
  ``meta/config/doc_flow_metrics.yaml``，不在本模块硬编码规则可配字段；
- 目标字段的可编辑/只读/必填来自 BO 元数据 + ``FieldPolicyEngine``；
- 本模块不写库、不评估业务表达式、不实现聚合/分组公式（预览统一走后端
  simulate/批量引擎）。
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from meta.core import schema_metadata
from meta.core.doc_conversion_contract import (
    DIRECTIONS, EDGE_KINDS, REVERSAL_ANCHORS,
)

RULE_SCHEMA_NAME = 'doc_flow_rule'

#: 工作台统一错误码（API 响应与 issues 共用；fix_hint 供前端直接展示）
WORKBENCH_ERRORS: Dict[str, Dict[str, str]] = {
    'DOC_FLOW_WORKBENCH_PARAM_UNKNOWN': {
        'message': '请求包含未知参数',
        'fix_hint': '请刷新规则元数据后重试，勿提交契约未声明的字段',
    },
    'DOC_FLOW_TARGET_NOT_SAVED': {
        'message': '目标单据尚未保存，不能执行追加',
        'fix_hint': '请先保存目标单据后再选择上游追加',
    },
    'DOC_FLOW_APPEND_UNSUPPORTED': {
        'message': '当前规则不支持追加模式',
        'fix_hint': '仅头行模式规则支持追加生单；请改用创建模式或调整规则目标行对象',
    },
    'DOC_FLOW_SOURCE_ALREADY_LINKED': {
        'message': '上游行已挂到当前目标单据',
        'fix_hint': '请取消已挂载行或选择其他上游行；已在目标单据中的分配量不会重复派生',
    },
    'DOC_FLOW_GROUP_OVERRIDE_INVALID': {
        'message': '分组覆盖参数非法',
        'fix_hint': '请按服务端返回的分组与可编辑字段重新选择后重试',
    },
    'DOC_FLOW_HEAD_CONTEXT_MISMATCH': {
        'message': '目标头上下文与规则类型约束不一致',
        'fix_hint': '请确认目标单据类型/行类型与规则映射一致',
    },
    'DOC_FLOW_QTY_EXCEEDED': {
        'message': '本次派生数量超过未结量',
        'fix_hint': '请调低本次数量或取消其他占用后重试',
    },
    'DOC_FLOW_SELECTION_INVALID': {
        'message': '选单/派生模式或条件非法',
        'fix_hint': '请从服务端下发的枚举中选择合法模式',
    },
    'DOC_FLOW_TARGET_BO_MISMATCH': {
        'message': '目标对象与规则不匹配',
        'fix_hint': '请使用当前规则声明的目标对象',
    },
    'DOC_FLOW_TARGET_MODE_INVALID': {
        'message': '目标模式非法',
        'fix_hint': '请使用服务端下发的 target_modes 之一',
    },
    'DOC_FLOW_FORBIDDEN': {
        'message': '当前用户无权执行该操作',
        'fix_hint': '请联系管理员授予对应对象的读/写权限后重试',
    },
}

#: fix_hint 唯一真源在 meta/core/error_fix_hints.py；此处仅做同步兜底
try:
    from meta.core.error_fix_hints import FIX_HINTS as _REGISTERED_FIX_HINTS
    for _code, _meta in WORKBENCH_ERRORS.items():
        _registered = _REGISTERED_FIX_HINTS.get(_code)
        if isinstance(_registered, dict) and _registered.get('fix_hint'):
            _meta['fix_hint'] = str(_registered['fix_hint'])
except Exception:  # noqa: BLE001 - 注册表缺失时保留本地兜底文案
    pass

#: sources/query 与 rules/simulate 允许的顶层请求键
_QUERY_ALLOWED_KEYS = frozenset({
    'rule_id', 'mode', 'filters', 'page', 'page_size', 'sort_by', 'limit',
    'source_item', 'target_bo', 'target_id', 'head_context',
    'target_doc_type', 'target_line_type',
})
_SIMULATE_ALLOWED_KEYS = frozenset({
    'rule_id', 'mode', 'filters', 'sources', 'items', 'target',
    'group_overrides', 'page', 'page_size', 'sort_by',
})
_DERIVE_ALLOWED_KEYS = frozenset({
    'rule_id', 'mode', 'sources', 'items', 'target', 'group_overrides',
    'source_item',
})
_GROUP_OVERRIDE_KEYS = frozenset({'group_key', 'head', 'exclude'})
_SELECTION_CONDITION_KEYS = frozenset({'select', 'append'})
_QUERY_MODES = ('push', 'select', 'append')
_DERIVE_MODES = ('create', 'append')


def make_issue(
    path: str,
    code: str,
    message: Optional[str] = None,
    *,
    severity: str = 'error',
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构造统一 issue：``{path, code, message, severity, fix_hint}``。"""
    meta = WORKBENCH_ERRORS.get(code, {})
    issue: Dict[str, Any] = {
        'path': str(path or ''),
        'code': str(code or ''),
        'message': str(message or meta.get('message') or code or ''),
        'severity': str(severity or 'error'),
        'fix_hint': str(meta.get('fix_hint') or ''),
    }
    if context:
        issue['context'] = dict(context)
    return issue


def _is_dict(value: Any) -> bool:
    return isinstance(value, dict)


def _validate_group_overrides(
    overrides: Any,
    *,
    group_keys: Optional[Iterable[Any]] = None,
    allowed_head_fields: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if overrides in (None, '', []):
        return issues
    if not isinstance(overrides, list):
        return [make_issue('group_overrides', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                           'group_overrides 必须是数组')]
    known_groups = None
    if group_keys is not None:
        known_groups = {str(item) for item in group_keys}
    allowed = None
    if allowed_head_fields is not None:
        allowed = {str(item) for item in allowed_head_fields}
    seen = set()
    for index, item in enumerate(overrides):
        path = 'group_overrides[%d]' % index
        if not _is_dict(item):
            issues.append(make_issue(
                path, 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                '分组覆盖项必须是对象',
                context={'row': index}))
            continue
        group_key = item.get('group_key')
        key_text = '' if group_key in (None, '') else str(group_key)
        base_ctx = {'row': index, 'group_key': key_text}
        extra = set(item.keys()) - _GROUP_OVERRIDE_KEYS
        if extra:
            first_extra = sorted(extra)[0]
            issues.append(make_issue(
                path, 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                '分组覆盖项包含未知键: %s' % ','.join(sorted(extra)),
                context=dict(base_ctx, field=first_extra)))
        if group_key in (None, ''):
            issues.append(make_issue(
                path + '.group_key', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                '缺少 group_key',
                context=dict(base_ctx, field='group_key')))
        else:
            if key_text in seen:
                issues.append(make_issue(
                    path + '.group_key', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                    'group_key 重复: %s' % key_text,
                    context=dict(base_ctx, field='group_key')))
            seen.add(key_text)
            if known_groups is not None and key_text not in known_groups:
                issues.append(make_issue(
                    path + '.group_key', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                    'group_key 不在服务端分组中: %s' % key_text,
                    context=dict(base_ctx, field='group_key')))
        head = item.get('head')
        if head is not None and not _is_dict(head):
            issues.append(make_issue(
                path + '.head', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                'head 必须是对象',
                context=dict(base_ctx, field='head')))
        elif _is_dict(head) and allowed is not None:
            unknown = set(head.keys()) - allowed
            if unknown:
                first_unknown = sorted(unknown)[0]
                issues.append(make_issue(
                    path + '.head', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                    '组头覆盖包含不可编辑字段: %s' % ','.join(sorted(unknown)),
                    context=dict(base_ctx, field=first_unknown)))
        if 'exclude' in item and not isinstance(item.get('exclude'), bool):
            issues.append(make_issue(
                path + '.exclude', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
                'exclude 必须是布尔值',
                context=dict(base_ctx, field='exclude')))
    return issues


def validate_head_context(
    rule: Any,
    head_context: Any,
) -> List[Dict[str, Any]]:
    """校验目标头上下文与规则类型约束是否一致（只读）。"""
    issues: List[Dict[str, Any]] = []
    if not _is_dict(rule) or not _is_dict(head_context):
        return issues
    checks = (
        'target_doc_type', 'target_line_type',
        'source_doc_type', 'source_line_type',
    )
    for key in checks:
        expected = str(rule.get(key) or '').strip()
        actual = head_context.get(key)
        if expected and actual not in (None, '') \
                and str(actual).strip() != expected:
            issues.append(make_issue(
                'head_context.%s' % key, 'DOC_FLOW_HEAD_CONTEXT_MISMATCH',
                '头上下文 %s=%s 与规则约束 %s 不一致'
                % (key, actual, expected),
                context={'field': key, 'expected': expected,
                         'actual': str(actual)}))
    return issues


def canonical_group_key(split_values: Optional[Dict[str, Any]]) -> str:
    """分组键的规范序列化（仅用于请求期匹配，不落库）。"""
    values = dict(split_values or {})
    try:
        return json.dumps(values, sort_keys=True, ensure_ascii=False,
                          separators=(',', ':'), default=str)
    except Exception:  # noqa: BLE001 - 极端不可序列化值降级为 str
        return str(values)


def build_source_columns(rule: Any) -> List[Dict[str, str]]:
    """上游列元数据（display_fields + 源 BO 元数据，不硬编码标签）。"""
    if not _is_dict(rule):
        return []
    from meta.core.models import registry
    obj = registry.get(rule.get('source_bo'))
    columns: List[Dict[str, str]] = []
    if obj is None:
        return columns
    for fid in rule.get('display_fields') or []:
        field = obj.get_field(fid)
        if field is None:
            continue
        columns.append({
            'field': str(fid),
            'label': str(getattr(field, 'name', '') or fid),
        })
    return columns


def validate_workbench_payload(
    payload: Any,
    rule: Optional[Dict[str, Any]] = None,
    *,
    context: str = 'query',
    group_keys: Optional[Iterable[Any]] = None,
    allowed_head_fields: Optional[Iterable[str]] = None,
    allowed_target_fields: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """工作台请求参数统一校验（simulate/derive/sources 共用，fail-closed）。

    仅校验契约结构与枚举；不写库、不做权限判定、不计算数量。
    """
    issues: List[Dict[str, Any]] = []
    if not _is_dict(payload):
        return [make_issue('', 'DOC_FLOW_WORKBENCH_PARAM_UNKNOWN',
                           '请求体必须是对象')]
    allowed = {
        'query': _QUERY_ALLOWED_KEYS,
        'simulate': _SIMULATE_ALLOWED_KEYS,
        'derive': _DERIVE_ALLOWED_KEYS,
    }.get(context)
    if allowed is not None:
        unknown = set(payload.keys()) - allowed
        for key in sorted(unknown):
            issues.append(make_issue(
                key, 'DOC_FLOW_WORKBENCH_PARAM_UNKNOWN',
                '未知参数: %s' % key))

    rule = rule if _is_dict(rule) else {}
    mode = payload.get('mode')
    if mode not in (None, ''):
        if context == 'query' and mode not in _QUERY_MODES:
            issues.append(make_issue(
                'mode', 'DOC_FLOW_SELECTION_INVALID',
                '选单模式必须是 %s 之一' % '/'.join(_QUERY_MODES)))
        elif context == 'derive' and mode not in _DERIVE_MODES:
            issues.append(make_issue(
                'mode', 'DOC_FLOW_TARGET_MODE_INVALID',
                '派生模式必须是 %s 之一' % '/'.join(_DERIVE_MODES)))
    if context == 'derive' and mode == 'append':
        target = payload.get('target')
        target_id = target.get('id') if _is_dict(target) else None
        if target_id in (None, '') and payload.get('target_id') in (None, ''):
            issues.append(make_issue(
                'target.id', 'DOC_FLOW_TARGET_NOT_SAVED',
                '追加模式必须提供已保存目标单据 id'))
    if context == 'query' and mode == 'append':
        if not str(rule.get('target_line_bo') or '').strip():
            issues.append(make_issue(
                'mode', 'DOC_FLOW_APPEND_UNSUPPORTED',
                '当前规则无目标行对象，不支持追加模式'))

    target = payload.get('target')
    target_dict = target if _is_dict(target) else {}
    target_mode = target_dict.get('mode')
    if target_mode not in (None, '') and target_mode not in _DERIVE_MODES:
        issues.append(make_issue(
            'target.mode', 'DOC_FLOW_TARGET_MODE_INVALID',
            'target.mode 必须是 %s 之一' % '/'.join(_DERIVE_MODES)))
    if target_mode == 'append' and target_dict.get('id') in (None, ''):
        issues.append(make_issue(
            'target.id', 'DOC_FLOW_TARGET_NOT_SAVED',
            '追加模式必须提供已保存目标单据 id'))
    if target_mode == 'append' and rule and not str(
            rule.get('target_line_bo') or '').strip():
        issues.append(make_issue(
            'target.mode', 'DOC_FLOW_APPEND_UNSUPPORTED',
            '当前规则无目标行对象，不支持追加模式'))

    target_bo = payload.get('target_bo')
    if target_bo in (None, '') and target_dict:
        target_bo = target_dict.get('bo') or target_dict.get('bo_id')
    rule_target_bo = str(rule.get('target_bo') or '').strip()
    if target_bo not in (None, '') and rule_target_bo \
            and str(target_bo) != rule_target_bo:
        issues.append(make_issue(
            'target_bo', 'DOC_FLOW_TARGET_BO_MISMATCH',
            '目标对象 %s 与规则目标 %s 不一致' % (target_bo, rule_target_bo)))

    for key in ('head_context',):
        value = payload.get(key)
        if value is not None and not _is_dict(value):
            issues.append(make_issue(
                key, 'DOC_FLOW_HEAD_CONTEXT_MISMATCH',
                'head_context 必须是对象'))
        elif _is_dict(value) and rule:
            issues.extend(validate_head_context(rule, value))

    issues.extend(_validate_group_overrides(
        payload.get('group_overrides'), group_keys=group_keys,
        allowed_head_fields=allowed_head_fields))

    target_data = target_dict.get('data')
    if target_data is not None and not _is_dict(target_data):
        issues.append(make_issue(
            'target.data', 'DOC_FLOW_TARGET_MODE_INVALID',
            'target.data 必须是对象'))
    elif _is_dict(target_data):
        target_allowed = (allowed_target_fields
                          if allowed_target_fields is not None
                          else allowed_head_fields)
        if target_allowed is not None:
            allowed = {str(item) for item in target_allowed}
            unknown = set(target_data.keys()) - allowed
            if unknown:
                issues.append(make_issue(
                    'target.data', 'DOC_FLOW_TARGET_MODE_INVALID',
                    '目标数据包含不可编辑字段: %s'
                    % ','.join(sorted(unknown))))
    return issues


def validate_rule_selection_metadata(rule: Any) -> List[Dict[str, Any]]:
    """校验规则 ``selection_conditions`` 元数据（只读；发布校验入口复用）。"""
    issues: List[Dict[str, Any]] = []
    if not _is_dict(rule):
        return issues
    raw = rule.get('selection_conditions')
    if raw in (None, '', '{}', '[]'):
        return issues
    if isinstance(raw, str):
        try:
            import json
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001 - 结构非法统一报错
            return [make_issue(
                'selection_conditions', 'DOC_FLOW_SELECTION_INVALID',
                'selection_conditions 必须是 JSON 对象')]
    if not _is_dict(raw):
        return [make_issue(
            'selection_conditions', 'DOC_FLOW_SELECTION_INVALID',
            'selection_conditions 必须是对象')]
    extra = set(raw.keys()) - _SELECTION_CONDITION_KEYS
    for key in sorted(extra):
        issues.append(make_issue(
            'selection_conditions.%s' % key, 'DOC_FLOW_SELECTION_INVALID',
            'selection_conditions 未知键: %s' % key))
    return issues


@lru_cache(maxsize=1)
def _flow_direction_map() -> Dict[str, str]:
    try:
        from meta.core.doc_flow_metrics import load_metric_config
        config = load_metric_config()
        mapping = config.get('flow_direction_by_edge_kind')
        if isinstance(mapping, dict) and mapping:
            return {str(k): str(v) for k, v in mapping.items()}
    except Exception:  # noqa: BLE001 - 配置不可用时回退安全默认
        pass
    return {'normal': 'forward', 'reversal': 'reverse'}


@lru_cache(maxsize=1)
def _metric_kind_metadata() -> Dict[str, Any]:
    """数量/外部 kind 枚举与流向口径（唯一真源：投影 config_context）。"""
    try:
        from meta.core.doc_flow_projection import config_context
        ctx = config_context()
        return {
            'quantity_fact_edge_kinds': list(
                ctx.get('quantity_edge_kinds') or []),
            'non_quantity_edge_kinds': list(
                ctx.get('non_quantity_edge_kinds') or []),
            'external_flow_direction': str(
                ctx.get('external_flow_direction') or 'external'),
            'unknown_flow_direction': str(
                ctx.get('unknown_flow_direction') or 'unknown'),
        }
    except Exception:  # noqa: BLE001 - 配置不可用时回退安全默认
        return {
            'quantity_fact_edge_kinds': [
                'counter', 'normal', 'red_ink', 'reversal'],
            'non_quantity_edge_kinds': ['collab'],
            'external_flow_direction': 'external',
            'unknown_flow_direction': 'unknown',
        }


def configurable_rule_fields() -> List[Dict[str, Any]]:
    """由 doc_flow_rule schema 派生的可配字段描述（不存在幽灵字段）。"""
    items: List[Dict[str, Any]] = []
    for raw in schema_metadata.schema_fields(RULE_SCHEMA_NAME):
        field_id = str(raw.get('id'))
        item: Dict[str, Any] = {
            'field': field_id,
            'name': str(raw.get('name') or ''),
            'type': str(raw.get('type') or ''),
            'required': bool(raw.get('required')),
            'source': 'schema:%s' % RULE_SCHEMA_NAME,
        }
        if 'default' in raw:
            item['default'] = raw.get('default')
        if 'max_length' in raw:
            item['max_length'] = raw.get('max_length')
        if 'enum' in raw:
            item['enum'] = list(raw.get('enum') or [])
        elif 'enum_values' in raw:
            values = []
            for entry in raw.get('enum_values') or []:
                value = entry.get('value') if isinstance(entry, dict) else entry
                if value is not None:
                    values.append(str(value))
            item['enum'] = values
        if 'description' in raw:
            item['description'] = str(raw.get('description') or '')
        if isinstance(raw.get('ui'), dict):
            item['widget'] = str(raw['ui'].get('widget') or '')
        items.append(item)
    return items


def build_target_fields(
    bo_id: Optional[str],
    *,
    roles: Sequence[str] = (),
    scope: str = 'head',
) -> List[Dict[str, Any]]:
    """目标 BO 字段元数据（BO 元数据 + FieldPolicyEngine，不硬编码字段）。"""
    if not bo_id:
        return []
    from meta.core.models import registry
    from meta.services.field_policy_engine import (
        FieldPolicyEngine,
        ObjectContext,
        PolicyContext,
        UserContext,
    )
    meta_obj = registry.get(str(bo_id))
    if meta_obj is None:
        return []
    try:
        from meta.core.models import MetaField  # noqa: F401
        all_fields = list(meta_obj.get_persistent_fields())
    except Exception:  # noqa: BLE001
        all_fields = list(getattr(meta_obj, 'fields', []) or [])
    engine = FieldPolicyEngine(meta_object=meta_obj)
    ctx = PolicyContext(
        object_context=ObjectContext(object_type=str(bo_id)),
        action='create',
        user_context=UserContext(roles=list(roles or ())),
    )
    result: List[Dict[str, Any]] = []
    for field in all_fields:
        field_id = str(getattr(field, 'id', '') or '')
        if not field_id:
            continue
        try:
            if not engine.is_field_visible(field_id, ctx):
                continue
            editable = bool(engine.is_field_editable(field_id, ctx))
            required = bool(engine.is_field_required(field_id, ctx))
        except Exception:  # noqa: BLE001 - 策略求值异常按只读展示
            editable = False
            required = bool(getattr(field, 'required', False))
        field_type = getattr(field, 'field_type', None)
        type_text = getattr(field_type, 'value', field_type)
        result.append({
            'field': field_id,
            'label': str(getattr(field, 'label', '') or getattr(field, 'name', '') or field_id),
            'type': str(type_text or getattr(field, 'type', '') or ''),
            'required': required,
            'readonly': not editable,
            'editable': editable,
            'scope': scope,
            'source': 'bo_metadata+field_policy',
        })
    return result


def build_effective_rule_dto(
    rule: Dict[str, Any],
    *,
    permissions: Optional[Dict[str, Any]] = None,
    roles: Sequence[str] = (),
    field_policy: Optional[Callable[[str, str], List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """把规则行 + 派生能力 + 字段元数据合成 effective DTO。

    - ``configurable_fields`` 仅来自规则 schema；
    - ``derived_capabilities`` 显式标注派生值（如 allow_append/target_modes）；
    - ``flow_direction`` 来自指标配置（缺失回退安全默认）；
    - ``target_fields`` 来自 BO 元数据 + FieldPolicyEngine（可注入 provider 便于测试）。
    """
    rule = dict(rule or {})
    target_line_bo = str(rule.get('target_line_bo') or '').strip()
    two_level = bool(target_line_bo)
    perms = dict(permissions or {})
    target_create = perms.get('target_create', True)
    target_update = perms.get('target_update', True)
    append_supported = two_level
    append_available = bool(append_supported and target_create and target_update)
    edge_kind = str(rule.get('edge_kind') or 'normal')
    direction_map = _flow_direction_map()
    flow_direction = direction_map.get(edge_kind, 'forward')
    kind_meta = _metric_kind_metadata()

    head_bo = str(rule.get('target_bo') or '').strip()
    if field_policy is not None:
        head_fields = list(field_policy(head_bo, 'head') or [])
        line_fields = list(field_policy(target_line_bo, 'line') or []) if two_level else []
    else:
        head_fields = build_target_fields(head_bo, roles=roles, scope='head')
        line_fields = build_target_fields(target_line_bo, roles=roles, scope='line') if two_level else []

    append_blocked_reason = ''
    if not two_level:
        append_blocked_reason = 'DOC_FLOW_APPEND_UNSUPPORTED'
    elif not target_create or not target_update:
        append_blocked_reason = 'DOC_FLOW_FORBIDDEN'

    dto = dict(rule)
    dto.update({
        'effective_source': 'derived',
        'configurable_fields': configurable_rule_fields(),
        'derived_capabilities': {
            'two_level': two_level,
            'append_supported': append_supported,
            'target_modes': ['create', 'append'] if two_level else ['create'],
            'selection_modes': ['push', 'select'] + (['append'] if two_level else []),
            'flow_direction': flow_direction,
            'flow_direction_source': 'metric_config:flow_direction_by_edge_kind',
        },
        'flow_direction': flow_direction,
        'enums': {
            'direction': list(DIRECTIONS),
            'target_modes': ['create', 'append'] if two_level else ['create'],
            'selection_modes': ['push', 'select'] + (['append'] if two_level else []),
            'edge_kind': list(EDGE_KINDS),
            'reversal_anchor': list(REVERSAL_ANCHORS),
            'flow_direction': sorted(set(direction_map.values())),
            'flow_direction_by_edge_kind': dict(direction_map),
            'quantity_fact_edge_kinds': list(
                kind_meta['quantity_fact_edge_kinds']),
            'non_quantity_edge_kinds': list(
                kind_meta['non_quantity_edge_kinds']),
            'external_flow_direction': kind_meta['external_flow_direction'],
            'unknown_flow_direction': kind_meta['unknown_flow_direction'],
        },
        'target_fields': {'head': head_fields, 'line': line_fields},
        'rule_permissions': {
            'source_read': perms.get('source_read', True),
            'target_create': bool(target_create),
            'target_update': bool(target_update),
            'append': bool(target_create and target_update),
        },
        'append_available': append_available,
        'append_blocked_reason': append_blocked_reason,
        'blocked_reason': append_blocked_reason,
        'metadata_issues': validate_rule_selection_metadata(rule),
        'field_sources': {
            'configurable_fields': 'schema:%s' % RULE_SCHEMA_NAME,
            'derived_capabilities': 'derived:rule+metric_config',
            'flow_direction': 'metric_config:flow_direction_by_edge_kind',
            'enums': 'derived:rule+metric_config',
            'target_fields': 'bo_metadata+field_policy',
            'rule_permissions': 'permission_layer',
            'append_available': 'derived:rule+permission_layer',
            'append_blocked_reason': 'derived:rule+permission_layer',
            'blocked_reason': 'derived:rule+permission_layer',
            'metadata_issues': 'schema:%s' % RULE_SCHEMA_NAME,
        },
    })
    return dto


def build_effective_rules(
    rules: Iterable[Dict[str, Any]],
    *,
    permissions_for: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    roles: Sequence[str] = (),
    field_policy: Optional[Callable[[str, str], List[Dict[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """批量构造 effective DTO；``permissions_for(rule)`` 由权限层注入。"""
    result: List[Dict[str, Any]] = []
    for rule in rules or []:
        perms = permissions_for(rule) if permissions_for is not None else None
        result.append(build_effective_rule_dto(
            rule, permissions=perms, roles=roles, field_policy=field_policy))
    return result
