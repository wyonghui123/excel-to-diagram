# -*- coding: utf-8 -*-
"""[DTBO-12 2026-12-24] 状态机声明单一校验 / 派生 / 构建内核。

唯一真源：BO YAML 顶层 ``states``（状态目录）与 ``transitions``（动作级迁移）。
``rules[type=state_transition]`` 降级为派生展示元数据，边字段必须可由
``transitions`` 机械派生（由 ``meta.tools.sync_transition_rules`` 维护）。

本模块只做纯声明解析与校验，不写库、不执行副作用；全部校验工具 / 门禁 /
运行期状态图构建均委派到这里，禁止在调用方重写集合比较 / 派生 / 终态判断。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

DEFAULT_STATE_FIELD = 'status'
STATE_CATEGORIES = ('initial', 'normal', 'terminal', 'system')

#: StateIssue.reason 受控词表（新增需同步 §12.1 与门禁表）
REASON_CODES = frozenset({
    'invalid_states_shape',
    'invalid_transitions_shape',
    'unknown_from_state',
    'unknown_to_state',
    'unknown_state_field',
    'duplicate_transition_edge',
    'duplicate_rule_edge',
    'terminal_has_outgoing',
    'missing_terminal_flag',
    'action_ref_unknown',
    'rule_edge_not_derivable',
    'transition_edge_missing_in_rules',
})

#: 构建运行期状态图时必须拦截的结构/成员问题（校验与非校验性差异分界）
STRUCTURAL_REASONS = frozenset({
    'invalid_states_shape',
    'invalid_transitions_shape',
    'unknown_from_state',
    'unknown_to_state',
    'unknown_state_field',
    'duplicate_transition_edge',
    'terminal_has_outgoing',
})

TRANSITION_KINDS = ('state_transition',)

#: [DTBO-09 M5 2026-12-25] validation_guards.trigger 词表唯一真源 = RuleTrigger 枚举
def trigger_vocabulary() -> Tuple[str, ...]:
    """返回守卫 trigger 受控词表（与运行期 RuleTrigger 同源，不另维护副本）。"""
    from meta.core.models_enums import RuleTrigger
    return tuple(item.value for item in RuleTrigger)


def validate_trigger_list(raw: Any, *, object_id: str = '',
                          path: str = 'validation_guards') -> List[StateIssue]:
    """校验单条 validation_guards 的 trigger：非空字符串数组且全部落在词表内。"""
    issues: List[StateIssue] = []
    vocabulary = set(trigger_vocabulary())
    if not isinstance(raw, (list, tuple)) or not raw:
        issues.append(_issue(
            object_id, path + '.trigger', 'invalid_guard_triggers',
            'trigger 必须是非空字符串数组（允许：%s）' % '/'.join(sorted(vocabulary)),
            rule_id='DTBO-09',
            fix_hint='按受控词表填写 trigger，如 [before_create, before_update]'))
        return issues
    seen = set()
    for item in raw:
        value = item.strip() if isinstance(item, str) else ''
        if not value:
            issues.append(_issue(
                object_id, path + '.trigger', 'invalid_guard_triggers',
                'trigger 项必须是非空字符串', rule_id='DTBO-09',
                fix_hint='修正 validation_guards.trigger 声明'))
            continue
        if value in seen:
            issues.append(_issue(
                object_id, path + '.trigger', 'invalid_guard_triggers',
                'trigger 重复声明 %r' % value, rule_id='DTBO-09',
                fix_hint='去除重复的 trigger'))
            continue
        seen.add(value)
        if value not in vocabulary:
            issues.append(_issue(
                object_id, path + '.trigger', 'unknown_guard_trigger',
                '未知 trigger %r（允许：%s）' % (value, '/'.join(sorted(vocabulary))),
                rule_id='DTBO-09',
                fix_hint='改用受控 trigger 词表值'))
    return issues


@dataclass(frozen=True)
class StateIssue:
    """状态机声明校验问题（统一字段，供门禁映射为 TBG/DTBO issue）。"""

    rule_id: str
    object: str
    field: str
    severity: str
    reason: str
    message: str
    fix_hint: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {
            'rule_id': self.rule_id,
            'object': self.object,
            'field': self.field,
            'severity': self.severity,
            'reason': self.reason,
            'message': self.message,
            'fix_hint': self.fix_hint,
        }


def _issue(obj_id: str, field: str, reason: str, message: str,
           *, severity: str = 'error', rule_id: str = 'DTBO-12',
           fix_hint: str = '') -> StateIssue:
    return StateIssue(
        rule_id=rule_id, object=str(obj_id or ''), field=str(field or DEFAULT_STATE_FIELD),
        severity=severity, reason=reason, message=message,
        fix_hint=fix_hint or '修正 BO YAML 状态机声明（states/transitions）')


def doc_state_field(raw_doc: Mapping[str, Any]) -> str:
    """对象默认状态字段：document.state_field 或 status。"""
    document = raw_doc.get('document') if isinstance(raw_doc, Mapping) else None
    if isinstance(document, Mapping):
        value = str(document.get('state_field') or '').strip()
        if value:
            return value
    return DEFAULT_STATE_FIELD


def auxiliary_state_fields(raw_doc: Mapping[str, Any]) -> List[str]:
    """除主状态字段外，在 transitions / rules 中显式声明的辅助状态轴（保序去重）。"""
    main = doc_state_field(raw_doc)
    result: List[str] = []
    for item in raw_doc.get('transitions') or ():
        if not isinstance(item, Mapping):
            continue
        axis = str(item.get('state_field') or '').strip()
        if axis and axis != main and axis not in result:
            result.append(axis)
    for raw in raw_doc.get('rules') or ():
        if not _is_state_transition_rule(raw):
            continue
        axis = str(raw.get('state_field') or '').strip()
        if axis and axis != main and axis not in result:
            result.append(axis)
    return result


def _is_boolean_field(raw_doc: Mapping[str, Any], field: str) -> bool:
    for item in raw_doc.get('fields') or ():
        if not isinstance(item, Mapping):
            continue
        if str(item.get('id') or '').strip() != field:
            continue
        return str(item.get('type') or '').strip().lower() in ('boolean', 'bool')
    return False


def normalize_boolean_state(value: Any) -> str:
    """布尔状态轴统一到小写 true/false，兼容 YAML 布尔与 1/0 枚举写法。"""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    text = str(value).strip().lower()
    if text in ('true', '1', '1.0', 'yes', 'on'):
        return 'true'
    if text in ('false', '0', '0.0', 'no', 'off'):
        return 'false'
    return str(value).strip()


def _field_enum_states(raw_doc: Mapping[str, Any],
                       field: str) -> Tuple[List[str], Dict[str, str]]:
    """辅助状态轴目录：从字段 inline enum_values 派生 codes / categories。

    枚举 category 语义（如 terminal）不等同状态机终态锁定，辅助轴统一按 normal 处理，
    避免把「枚举终态仍有合规出边」误报为 terminal_has_outgoing。
    """
    for item in raw_doc.get('fields') or ():
        if not isinstance(item, Mapping):
            continue
        if str(item.get('id') or '').strip() != field:
            continue
        is_boolean = str(item.get('type') or '').strip().lower() in ('boolean', 'bool')
        codes: List[str] = []
        categories: Dict[str, str] = {}
        # 部分对象（如 serial_number）未声明 document.state_field，但顶层 states
        # 实际描述的就是该字段轴：同码状态继承 states 目录类别（terminal 等），
        # 避免「已报废」终态因统一按 normal 处理被误报 missing_terminal_flag。
        declared_categories = {
            str(state.get('code') or '').strip(): str(state.get('category') or '').strip()
            for state in (raw_doc.get('states') or ())
            if isinstance(state, Mapping) and state.get('code')
        }
        for entry in item.get('enum_values') or ():
            if isinstance(entry, Mapping):
                value = entry.get('value')
                if value in (None, ''):
                    continue
                code = normalize_boolean_state(value) if is_boolean else str(value).strip()
            else:
                code = normalize_boolean_state(entry) if is_boolean else str(entry).strip()
            if not code or code in codes:
                continue
            codes.append(code)
            declared_category = declared_categories.get(code, '')
            categories[code] = (
                declared_category if declared_category in STATE_CATEGORIES else 'normal')
        return codes, categories
    return [], {}


def _is_state_transition_rule(raw: Any) -> bool:
    if not isinstance(raw, Mapping):
        return False
    return str(raw.get('type') or raw.get('rule_type') or '').lower() == 'state_transition'


def state_transition_rules(raw_doc: Mapping[str, Any],
                           state_field: Optional[str] = None) -> List[Mapping[str, Any]]:
    """返回 raw_doc 的 state_transition 规则（可按 state_field 过滤）。"""
    result = []
    for raw in raw_doc.get('rules') or []:
        if not _is_state_transition_rule(raw):
            continue
        field = str(raw.get('state_field') or DEFAULT_STATE_FIELD).strip() or DEFAULT_STATE_FIELD
        if state_field is not None and field != state_field:
            continue
        result.append(raw)
    return result


def normalize_transitions(raw: Any) -> Tuple[List[Dict[str, Any]], List[StateIssue]]:
    """解析 transitions 原始列表为统一边描述；返回 (edges, shape_issues)。"""
    issues: List[StateIssue] = []
    edges: List[Dict[str, Any]] = []
    if raw in (None, ''):
        return edges, issues
    if not isinstance(raw, list):
        issues.append(_issue('', 'transitions', 'invalid_transitions_shape',
                             'transitions 必须是列表'))
        return edges, issues
    for index, item in enumerate(raw):
        field = 'transitions[%d]' % index
        if not isinstance(item, Mapping):
            issues.append(_issue('', field, 'invalid_transitions_shape',
                                 '%s 必须是映射' % field))
            continue
        action = str(item.get('action') or '').strip()
        to_state = str(item.get('to') or '').strip()
        raw_from = item.get('from')
        if raw_from in (None, ''):
            from_values: List[str] = []
        elif isinstance(raw_from, (list, tuple)):
            from_values = [str(x) for x in raw_from if x not in (None, '')]
        else:
            from_values = [str(raw_from)]
        if not action or not to_state:
            issues.append(_issue('', field, 'invalid_transitions_shape',
                                 '%s 缺少 action / to' % field))
            continue
        if not from_values:
            issues.append(_issue('', field, 'invalid_transitions_shape',
                                 '%s from 不能为空' % field))
            continue
        edges.append({
            'action': action,
            'from_states': from_values,
            'to_state': to_state,
            'permission': str(item.get('permission') or '').strip(),
            'state_field': str(item.get('state_field') or '').strip(),
            'has_applies_when': bool(item.get('applies_when')),
            'source': field,
        })
    return edges, issues


def derive_rule_edges(transitions: Sequence[Mapping[str, Any]], *,
                      state_field: str = DEFAULT_STATE_FIELD,
                      default_state_field: Optional[str] = None,
                      object_id: str = '') -> List[Dict[str, Any]]:
    """由 transitions 机械派生 rules[state_transition] 边集合。

    同一 (action, to, permission) 的多条 from 合并为一条边（from_states 保序并集）；
    ``action_ref`` 缺省 ``{object_id}:{action}``（有 permission 时以 permission 为准）。
    未显式声明 state_field 的迁移归属对象主状态轴（default_state_field / 主字段），
    不会因为按辅助轴过滤而被误归入辅助轴。
    """
    edges, _ = normalize_transitions(list(transitions or ()))
    fallback_field = default_state_field or state_field or DEFAULT_STATE_FIELD
    grouped: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    order: List[Tuple[str, str, str]] = []
    for edge in edges:
        field = edge.get('state_field') or fallback_field
        if field != (state_field or DEFAULT_STATE_FIELD):
            continue
        permission = edge.get('permission') or ''
        key = (edge['action'], edge['to_state'], permission)
        if key not in grouped:
            action_ref = permission or (
                '%s:%s' % (object_id, edge['action']) if object_id else edge['action'])
            grouped[key] = {
                'action': edge['action'],
                'action_ref': action_ref,
                'permission': permission,
                'from_states': [],
                'to_state': edge['to_state'],
                'state_field': field,
            }
            order.append(key)
        bucket = grouped[key]['from_states']
        for state in edge['from_states']:
            if state not in bucket:
                bucket.append(state)
    return [grouped[key] for key in order]


def rule_action_keys(rule: Mapping[str, Any], object_id: str) -> set:
    """规则可匹配的动作键：action_ref 全名/动词、id 及去掉 ``_<object>`` 后缀的动词。"""
    actions: set = set()
    action_ref = str(rule.get('action_ref') or '').strip()
    if action_ref:
        actions.add(action_ref)
        actions.add(action_ref.rsplit(':', 1)[-1])
    rule_id = str(rule.get('id') or '').strip()
    if rule_id:
        actions.add(rule_id)
        suffix = '_' + object_id if object_id else ''
        if suffix and rule_id.endswith(suffix):
            actions.add(rule_id[:-len(suffix)])
    actions.discard('')
    return actions


def _rule_matches_edge(rule: Mapping[str, Any], edge: Mapping[str, Any],
                       object_id: str) -> bool:
    state_field = str(rule.get('state_field') or DEFAULT_STATE_FIELD).strip()
    if state_field != str(edge.get('state_field') or DEFAULT_STATE_FIELD):
        return False
    if str(rule.get('to_state') or '') != str(edge.get('to_state') or ''):
        return False
    keys = rule_action_keys(rule, object_id)
    if edge.get('action') in keys:
        return True
    edge_ref = str(edge.get('action_ref') or '').strip()
    action_ref = str(rule.get('action_ref') or '').strip()
    if edge_ref and (edge_ref == action_ref or edge_ref in keys):
        return True
    permission = str(edge.get('permission') or '').strip()
    if permission and (permission == action_ref or permission in keys):
        return True
    return False


def _rule_from_states(rule: Mapping[str, Any]) -> List[str]:
    return [str(s) for s in (rule.get('from_states') or [])]


def _compare_rule_edges_on_axis(obj_id: str, edges: Sequence[Mapping[str, Any]],
                                rules: Sequence[Mapping[str, Any]],
                                result: Dict[str, Any]) -> None:
    """单状态轴内的 transitions 派生边 vs rules 比对（结果并入 result）。"""
    for edge in edges:
        # 边覆盖口径：rules 是边级展示元数据（一条边一个规则），同 (状态字段, to)
        # 的既有规则并集已覆盖的 from 状态视为已覆盖；同边多动作（如 approve 别名）
        # 由 transitions 动作级真源表达，不重复造规则（D-SU-18）。
        edge_candidates = [
            rule for rule in rules
            if str(rule.get('state_field') or DEFAULT_STATE_FIELD).strip()
            == str(edge.get('state_field') or DEFAULT_STATE_FIELD)
            and str(rule.get('to_state') or '') == str(edge.get('to_state') or '')
        ]
        covered: List[str] = []
        for rule in edge_candidates:
            for state in _rule_from_states(rule):
                if state not in covered:
                    covered.append(state)
        uncovered = [state for state in edge['from_states'] if state not in covered]
        if not uncovered:
            continue
        action_candidates = [
            rule for rule in rules if _rule_matches_edge(rule, edge, obj_id)
        ]
        if action_candidates:
            result['edge_changed'].append({
                'action': edge['action'],
                'to_state': edge['to_state'],
                'state_field': edge['state_field'],
                'expected': list(edge['from_states']),
                'actual': covered,
            })
        else:
            result['missing'].append({
                'action': edge['action'],
                'action_ref': edge['action_ref'],
                'permission': edge['permission'],
                'from_states': uncovered,
                'to_state': edge['to_state'],
                'state_field': edge['state_field'],
            })

    for rule in rules:
        derivable = any(
            _rule_matches_edge(rule, edge, obj_id)
            and set(_rule_from_states(rule)) <= set(edge['from_states'])
            for edge in edges)
        if derivable:
            continue
        if any(_rule_matches_edge(rule, edge, obj_id) for edge in edges):
            continue  # 已由 edge_changed 报告
        result['extra'].append({
            'id': str(rule.get('id') or ''),
            'action_ref': str(rule.get('action_ref') or ''),
            'from_states': _rule_from_states(rule),
            'to_state': str(rule.get('to_state') or ''),
        })


def compare_rule_edges(obj_id: str, raw_doc: Mapping[str, Any]) -> Dict[str, Any]:
    """比较 transitions 派生边与 legacy rules 边（单一比较实现，逐状态轴聚合）。

    主状态轴 + 辅助状态轴（transitions/rules 中显式声明 state_field != 主字段）
    各自独立比对；只有同轴同时存在 transitions 与 rules 时才构成双轨比较。
    transitions-only（如费控对象）视为合法单轨。
    """
    field = doc_state_field(raw_doc)
    axes: List[str] = [field]
    for axis in auxiliary_state_fields(raw_doc):
        if axis not in axes:
            axes.append(axis)
    edges_by_axis = {
        axis: derive_rule_edges(raw_doc.get('transitions') or (),
                                state_field=axis, default_state_field=field,
                                object_id=obj_id)
        for axis in axes
    }
    edges_any = any(edges_by_axis.values())
    rules_all = state_transition_rules(raw_doc)
    result: Dict[str, Any] = {
        'object': obj_id,
        'state_field': field,
        'axes': list(axes),
        'missing': [],
        'extra': [],
        'edge_changed': [],
        'legacy_rules_only': False,
        'dual_track': False,
    }
    if not edges_any:
        if rules_all:
            result['legacy_rules_only'] = True
        return result

    for axis in axes:
        edges = edges_by_axis[axis]
        rules = state_transition_rules(raw_doc, state_field=axis)
        if not edges or not rules:
            continue
        result['dual_track'] = True
        _compare_rule_edges_on_axis(obj_id, edges, rules, result)
    return result


def rule_edge_gaps(rule: Mapping[str, Any], transitions: Sequence[Any],
                   object_id: str = '') -> List[str]:
    """返回 rule 中无法由 transitions 派生的 (from, action→to) 描述（兼容旧口径）。"""
    action_ref = str(rule.get('action_ref') or '').strip()
    verb = action_ref.rsplit(':', 1)[-1] if action_ref else ''
    rule_id = str(rule.get('id') or '')
    to_state = str(rule.get('to_state') or '')
    from_states = [str(state) for state in (rule.get('from_states') or [])]
    if not from_states:
        return ['规则无 from_states（通配边无法用 transitions 表达）']
    actions = rule_action_keys(rule, object_id)
    if not actions:
        return ['规则未声明 action_ref 且无 id（无法对齐 transitions）']
    state_field = str(rule.get('state_field') or DEFAULT_STATE_FIELD).strip()
    missing: List[str] = []
    for from_state in from_states:
        found = False
        for transition in transitions:
            t_action = str(getattr(transition, 'action', '') or '')
            t_from = [str(s) for s in (getattr(transition, 'from_states', ()) or ())]
            t_to = str(getattr(transition, 'to_state', '') or '')
            t_perm = str(getattr(transition, 'permission', '') or '')
            t_field = str(getattr(transition, 'state_field', '') or state_field)
            if t_field != state_field or t_to != to_state:
                continue
            action_ok = (t_action in actions
                         or (action_ref and t_perm == action_ref)
                         or (t_perm and t_perm in actions)
                         or (action_ref and t_action == action_ref))
            if action_ok and from_state in t_from:
                found = True
                break
        if not found:
            missing.append('{0} --{1}--> {2}'.format(
                from_state, verb or rule_id or '?', to_state))
    return missing


def _check_edge_membership(obj_id: str, edges: Sequence[Mapping[str, Any]],
                           declared: Sequence[str], categories: Mapping[str, str],
                           *, field: str) -> List[StateIssue]:
    """边集成员 / 终态出边 / 重复 (from, action) 校验（validate 与 build_graph 共用）。"""
    issues: List[StateIssue] = []
    declared_set = set(declared)
    terminal = {code for code, cat in categories.items() if cat == 'terminal'}
    seen: Dict[Tuple[str, str], Mapping[str, Any]] = {}
    for edge in edges:
        source = str(edge.get('source') or edge.get('action') or '?')
        edge_field = str(edge.get('source') or field)
        action = str(edge.get('action') or '')
        to_state = str(edge.get('to_state') or '')
        from_states = [str(s) for s in (edge.get('from_states') or ())]
        if declared_set:
            for from_state in from_states:
                if from_state in ('', '*'):
                    continue
                if from_state not in declared_set:
                    issues.append(_issue(
                        obj_id, edge_field, 'unknown_from_state',
                        'transition %s 引用了未在 states 声明的状态 %s' % (
                            source, from_state),
                        fix_hint='在 states 目录补齐状态 %s，或修正 transitions 的 from' % from_state))
            if to_state and to_state not in declared_set:
                issues.append(_issue(
                    obj_id, edge_field, 'unknown_to_state',
                    'transition %s 引用了未在 states 声明的状态 %s' % (source, to_state),
                    fix_hint='在 states 目录补齐状态 %s，或修正 transitions 的 to' % to_state))
            for from_state in from_states:
                if from_state in terminal and from_state != to_state:
                    issues.append(_issue(
                        obj_id, edge_field, 'terminal_has_outgoing',
                        '终态 %s 不允许出边 → %s' % (from_state, to_state),
                        fix_hint='删除终态出边，或调整 states 的 category'))
        for from_state in from_states:
            key = (from_state, action)
            previous = seen.get(key)
            if previous is not None:
                both_variants = bool(edge.get('has_applies_when')) and bool(
                    previous.get('has_applies_when'))
                if not both_variants:
                    issues.append(_issue(
                        obj_id, edge_field, 'duplicate_transition_edge',
                        '重复声明 (%s, %s)' % (from_state, action),
                        fix_hint='删除重复 transition，变体请使用 applies_when 区分'))
            seen[key] = edge
    if declared_set and edges:
        outgoing = {
            str(state) for edge in edges for state in (edge.get('from_states') or ())
        }
        for code in declared:
            if code in outgoing:
                continue
            category = categories.get(code, 'normal')
            if category in ('terminal', 'system'):
                continue
            issues.append(_issue(
                obj_id, field, 'missing_terminal_flag',
                '状态 %s 无出边但 category=%s（建议标注 terminal）' % (code, category),
                severity='warning',
                fix_hint='为无出边状态补充 category: terminal'))
    return issues


def declared_state_codes(raw_doc: Mapping[str, Any]) -> Tuple[str, ...]:
    """对象 `states` 目录声明的状态码全集（未声明目录时返回空元组）。

    [DTBO-10 2026-12-25] 供 `when.state` 成员校验复用，避免各工具自解析 states。
    """
    if not isinstance(raw_doc, Mapping):
        return ()
    codes: List[str] = []
    for item in raw_doc.get('states') or ():
        if not isinstance(item, Mapping):
            continue
        code = str(item.get('code') or '').strip()
        if code and code not in codes:
            codes.append(code)
    return tuple(codes)


def validate(obj_id: str, raw_doc: Mapping[str, Any], *,
             strict: bool = True) -> List[StateIssue]:
    """校验对象状态声明（states 结构 / transitions 结构 / 成员 / 重复 / 终态 / 规则派生）。"""
    if not isinstance(raw_doc, Mapping):
        return []
    issues: List[StateIssue] = []

    # ── states 结构 ──
    raw_states = raw_doc.get('states')
    declared: List[str] = []
    categories: Dict[str, str] = {}
    if raw_states is not None and not isinstance(raw_states, list):
        issues.append(_issue(obj_id, 'states', 'invalid_states_shape',
                             'states 必须是列表'))
        raw_states = []
    for index, item in enumerate(raw_states or []):
        field_name = 'states[%d]' % index
        if not isinstance(item, Mapping):
            issues.append(_issue(obj_id, field_name, 'invalid_states_shape',
                                 'states[%d] 必须是映射' % index))
            continue
        code = str(item.get('code') or '').strip()
        if not code:
            issues.append(_issue(obj_id, field_name, 'invalid_states_shape',
                                 'states[%d] 缺少 code' % index))
            continue
        if code in declared:
            issues.append(_issue(obj_id, field_name, 'invalid_states_shape',
                                 'states 重复声明 %r' % code))
            continue
        if not str(item.get('label') or '').strip():
            issues.append(_issue(obj_id, field_name, 'invalid_states_shape',
                                 'state %r 缺少 label' % code, severity='warning'))
        seq = item.get('seq')
        if seq is None or seq == '':
            issues.append(_issue(obj_id, field_name, 'invalid_states_shape',
                                 'state %r 缺少 seq' % code, severity='warning'))
        else:
            try:
                seq_value = int(seq)
            except (TypeError, ValueError):
                issues.append(_issue(
                    obj_id, field_name, 'invalid_states_shape',
                    'state %r 的 seq=%r 不是整数' % (code, seq), severity='warning'))
            else:
                if seq_value < 0:
                    issues.append(_issue(
                        obj_id, field_name, 'invalid_states_shape',
                        'state %r 的 seq=%r 不能为负' % (code, seq), severity='warning'))
        category = str(item.get('category') or 'normal').strip() or 'normal'
        if category not in STATE_CATEGORIES:
            issues.append(_issue(
                obj_id, field_name, 'invalid_states_shape',
                'state %r 的 category=%r 非法（只允许 initial/normal/terminal/system）' % (
                    code, category)))
            category = 'normal'
        declared.append(code)
        categories[code] = category

    # ── transitions 结构 / 成员 / 重复 / 终态（按状态轴分组校验）──
    field = doc_state_field(raw_doc)
    field_ids = {
        str(item.get('id')) for item in (raw_doc.get('fields') or ())
        if isinstance(item, Mapping) and item.get('id')
    }
    edges, shape_issues = normalize_transitions(raw_doc.get('transitions'))
    for issue in shape_issues:
        issues.append(replace(issue, object=str(obj_id or '')))
    edges_by_axis: Dict[str, List[Dict[str, Any]]] = {field: []}
    for edge in edges:
        edge_field = str(edge.get('state_field') or '').strip() or field
        if edge_field != field and field_ids and edge_field not in field_ids:
            issues.append(_issue(
                obj_id, 'transitions', 'unknown_state_field',
                'transition %s 的 state_field=%s 未在对象 fields 声明（主状态字段 %s）' % (
                    edge['source'], edge_field, field)))
            edge_field = field
        if edge_field != field and not field_ids and edge_field != field:
            # 无 fields 声明时无法确认辅助轴字段存在，保守按未知轴报错
            if not _field_enum_states(raw_doc, edge_field)[0]:
                issues.append(_issue(
                    obj_id, 'transitions', 'unknown_state_field',
                    'transition %s 的 state_field=%s 无法解析（主状态字段 %s）' % (
                        edge['source'], edge_field, field)))
                edge_field = field
        edge['state_field'] = edge_field
        if _is_boolean_field(raw_doc, edge_field):
            edge['from_states'] = [
                state if state in ('', '*') else normalize_boolean_state(state)
                for state in edge.get('from_states') or ()
            ]
            edge['to_state'] = normalize_boolean_state(edge.get('to_state'))
        edges_by_axis.setdefault(edge_field, []).append(edge)
    issues.extend(_check_edge_membership(
        obj_id, edges_by_axis.get(field, []), declared, categories, field=field))
    for axis in sorted(k for k in edges_by_axis if k != field):
        axis_codes, axis_categories = _field_enum_states(raw_doc, axis)
        if not axis_codes:
            continue
        issues.extend(_check_edge_membership(
            obj_id, edges_by_axis[axis], axis_codes, axis_categories, field=axis))

    # ── rules[state_transition] 成员 / 重复 / 派生一致 ──
    axis_catalog: Dict[str, List[str]] = {field: declared}
    for axis in auxiliary_state_fields(raw_doc):
        if axis != field:
            axis_catalog[axis] = _field_enum_states(raw_doc, axis)[0]
    seen_edges: Dict[Tuple[str, str, Tuple[str, ...], str], str] = {}
    for index, raw in enumerate(raw_doc.get('rules') or []):
        if not _is_state_transition_rule(raw):
            continue
        rule_field = str(raw.get('state_field') or DEFAULT_STATE_FIELD).strip() or DEFAULT_STATE_FIELD
        bool_axis = _is_boolean_field(raw_doc, rule_field)
        from_states = [str(s) for s in (raw.get('from_states') or ())]
        raw_to_state = raw.get('to_state')
        to_state = '' if raw_to_state in (None, '') else str(raw_to_state)
        if bool_axis:
            from_states = [
                state if state in ('', '*') else normalize_boolean_state(state)
                for state in from_states
            ]
            if to_state:
                to_state = normalize_boolean_state(to_state)
        label = str(raw.get('id') or 'rules[%d]' % index)
        check_codes = axis_catalog.get(rule_field) or []
        if not check_codes and rule_field != field and field_ids and rule_field not in field_ids \
                and rule_field != DEFAULT_STATE_FIELD:
            issues.append(_issue(
                obj_id, 'rules[%d]' % index, 'unknown_state_field',
                '%s 的 state_field=%s 未在对象 fields 声明' % (label, rule_field)))
        if check_codes:
            check_set = set(check_codes)
            for state in from_states:
                if state in ('', '*'):
                    continue
                if state not in check_set:
                    issues.append(_issue(
                        obj_id, 'rules[%d]' % index, 'unknown_from_state',
                        '%s 引用了未在状态目录声明的状态 %s' % (label, state)))
            if to_state and to_state not in check_set:
                issues.append(_issue(
                    obj_id, 'rules[%d]' % index, 'unknown_to_state',
                    '%s 引用了未在状态目录声明的状态 %s' % (label, to_state)))
        edge_key = (rule_field, str(raw.get('action_ref') or ''), tuple(from_states), to_state)
        if edge_key in seen_edges:
            issues.append(_issue(
                obj_id, 'rules[%d]' % index, 'duplicate_rule_edge',
                '状态迁移规则边重复：%s 与 %s' % (label, seen_edges[edge_key])))
        else:
            seen_edges[edge_key] = label

    comparison = compare_rule_edges(obj_id, raw_doc)
    if comparison['dual_track']:
        for edge in comparison['missing']:
            issues.append(_issue(
                obj_id, 'rules', 'transition_edge_missing_in_rules',
                'transitions 边未被 rules[state_transition] 覆盖：%s %s -> %s' % (
                    edge['action'], '/'.join(edge['from_states']), edge['to_state']),
                fix_hint='执行 python -m meta.tools.sync_transition_rules --write'))
        for rule in comparison['extra']:
            issues.append(_issue(
                obj_id, 'rules', 'rule_edge_not_derivable',
                '规则 %s 的边无法由 transitions 派生' % (rule.get('id') or '?'),
                fix_hint='删除该规则或补齐 transitions 动作级声明'))
        for change in comparison['edge_changed']:
            issues.append(_issue(
                obj_id, 'rules', 'rule_edge_not_derivable',
                '规则边 from_states 与 transitions 不一致：%s -> %s（期望 %s / 实际 %s）' % (
                    change['action'], change['to_state'],
                    change['expected'], change['actual']),
                fix_hint='执行 python -m meta.tools.sync_transition_rules --write'))

    if not strict:
        issues = [item for item in issues if item.severity == 'error']
    return issues


def build_graph(obj_id: str, state_field: str = DEFAULT_STATE_FIELD, *,
                schema_dir: Any = None, use_cache: bool = True) -> Any:
    """唯一状态图构建器：states 目录 + transitions（legacy rules 只读兜底）。"""
    from pathlib import Path

    from meta.core import transition_engine as engine

    base = Path(schema_dir) if schema_dir else engine.SCHEMA_DIR
    cache_key = (str(base), obj_id, state_field)
    if use_cache and cache_key in engine._STATE_GRAPH_CACHE:
        return engine._STATE_GRAPH_CACHE[cache_key]

    data = engine._raw_declaration(obj_id, schema_dir)
    if data is None:
        if use_cache:
            engine._STATE_GRAPH_CACHE[cache_key] = None
        return None

    document = data.get('document') or {}
    doc_field = (str(document.get('state_field') or DEFAULT_STATE_FIELD)
                 if isinstance(document, dict) else DEFAULT_STATE_FIELD)
    if state_field == DEFAULT_STATE_FIELD and doc_field and doc_field != DEFAULT_STATE_FIELD:
        state_field = doc_field

    # 统一入口校验：结构/成员/重复/终态问题统一转为 TransitionError
    structural = [item for item in validate(obj_id, data, strict=False)
                  if item.reason in STRUCTURAL_REASONS]
    if structural:
        raise engine.TransitionError('；'.join(
            '%s: %s' % (obj_id, item.message) for item in structural))

    declared = engine.load_transitions(schema_dir).get(obj_id) or []
    axis_declared = [
        item for item in declared
        if str(getattr(item, 'state_field', '') or DEFAULT_STATE_FIELD).strip()
        == state_field
    ]
    source = 'transitions'
    if axis_declared:
        transitions = list(axis_declared)
    else:
        transitions = engine._rules_as_transitions(obj_id, data, state_field)
        source = 'rules'
    if not transitions:
        if use_cache:
            engine._STATE_GRAPH_CACHE[cache_key] = None
        return None

    if state_field == (doc_field or DEFAULT_STATE_FIELD):
        catalog = [item for item in (data.get('states') or []) if isinstance(item, dict)]
        state_codes: List[str] = [str(item.get('code')) for item in catalog if item.get('code')]
        categories: Dict[str, str] = {
            str(item.get('code')): str(item.get('category') or '')
            for item in catalog if item.get('code')
        }
    else:
        state_codes, categories = _field_enum_states(data, state_field)

    # rules 回落字段的边集同样走统一成员/重复/终态校验
    if source == 'rules':
        rule_edges = []
        for transition in transitions:
            rule_edges.append({
                'action': transition.action,
                'from_states': list(transition.from_states),
                'to_state': transition.to_state,
                'permission': transition.permission or '',
                'state_field': state_field,
                'source': transition.source,
                'has_applies_when': bool(transition.applies_when),
            })
        rules_problems = _check_edge_membership(
            obj_id, rule_edges, state_codes, categories, field=state_field)
        if rules_problems:
            raise engine.TransitionError('；'.join(
                '%s: %s' % (obj_id, item.message) for item in rules_problems))

    order: List[str] = []
    for code in state_codes:
        if code and code not in order:
            order.append(code)
    edges: List[Any] = []
    targets_by_from: Dict[str, List[str]] = {}
    for transition in transitions:
        for from_state in transition.from_states:
            if from_state not in order:
                order.append(from_state)
            if transition.to_state not in order:
                order.append(transition.to_state)
            bucket = targets_by_from.setdefault(from_state, [])
            if transition.to_state not in bucket:
                bucket.append(transition.to_state)
            edges.append(engine.StateEdge(
                action=transition.action, from_state=from_state,
                to_state=transition.to_state,
                permission=transition.permission, transition=transition))
    for code in order:
        targets_by_from.setdefault(code, [])

    terminal_declared = {code for code, cat in categories.items() if cat == 'terminal'}
    if terminal_declared and state_codes:
        terminal = tuple(code for code in order if code in terminal_declared)
    else:
        terminal = tuple(code for code in order if not targets_by_from.get(code))

    editable_raw = document.get('editable_states') if isinstance(document, dict) else None
    editable = tuple(str(item) for item in (editable_raw or ()))

    graph = engine.StateGraph(
        object_type=obj_id, state_field=state_field,
        states=tuple(order),
        transitions={k: tuple(v) for k, v in targets_by_from.items()},
        edges=tuple(edges), terminal=terminal, categories=categories,
        editable_states=editable, rules=tuple(transitions), source=source)
    if use_cache:
        engine._STATE_GRAPH_CACHE[cache_key] = graph
    return graph


# ── action_ref 词表校验（rule_ids 委派入口）────────────────────────────────
def action_ref_issues(obj_id: str, rules: Iterable[Mapping[str, Any]], *,
                      standard: Sequence[str], verbs: Sequence[str],
                      namespaces: Mapping[str, str],
                      declared: Mapping[str, set]) -> List[StateIssue]:
    """校验 rules[].action_ref 是否在声明词表内（标准动作 / 本对象 verb / 命名空间）。"""
    standard_set = set(standard or ())
    verbs_set = set(verbs or ())
    allowed_declared = set((declared or {}).get(obj_id, ()))
    allowed_prefixes = {obj_id}
    namespace = (namespaces or {}).get(obj_id)
    if namespace:
        allowed_prefixes.add(str(namespace))
    issues: List[StateIssue] = []
    for index, rule in enumerate(rules or ()):
        action_ref = str(rule.get('action_ref') or '').strip()
        if not action_ref:
            continue
        if action_ref in standard_set or action_ref in allowed_declared:
            continue
        if ':' in action_ref:
            prefix, _, verb = action_ref.partition(':')
            if verb in verbs_set and prefix in allowed_prefixes:
                continue
        issues.append(_issue(
            obj_id, 'rules[%d].action_ref' % index, 'action_ref_unknown',
            'action_ref 悬空（既非标准动作也非本对象/命名空间已登记 verb）: %r' % action_ref,
            fix_hint='改为 _standard_actions.yaml 标准动作，或先在 _transition_actions.yaml 登记 verb'))
    return issues
