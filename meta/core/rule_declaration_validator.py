# -*- coding: utf-8 -*-
"""加载期规则声明一致性校验（Rule Convergence M2 / FR-012）

覆盖四个规则域，错误码稳定，供 CI 测试与静态守卫使用：

  状态机  STATE_FIELD_MISSING / STATE_UNDECLARED / STATE_TERMINAL_OUTGOING /
          STATE_ORPHAN
  审批    APPROVAL_TABLE_UNKNOWN / APPROVAL_AMOUNT_FIELD_MISSING
  编号    NUMBERING_FIELD_MISSING
  单据流  DOC_FLOW_SOURCE_UNKNOWN / DOC_FLOW_TARGET_UNKNOWN /
          DOC_FLOW_QTY_FIELD_MISSING / DOC_FLOW_DUPLICATE
  动作    RULE_ACTION_INVALID
  类型    RULE_TYPE_UNKNOWN
  命中    RULE_HIT_POLICY_INVALID / RULE_HIT_POLICY_UNSUPPORTED / RULE_OVERLAP
          （WARNING 报告：RULE_OVERLAP_SUSPECT / RULE_OVERLAP_UNKNOWN）
  生命周期 RULE_EFFECTIVE_DATE_INVALID / RULE_EFFECTIVE_RANGE_INVALID /
          RULE_DRY_RUN_INVALID
  默认值  RULE_DEFAULT_TRIGGER_INVALID（D1）/
          RULE_DEFAULT_SOURCE_TYPE_INVALID / RULE_DEFAULT_PSEUDO_UNKNOWN（D2）
  聚合    RULE_COMBINE_MODE_INVALID / RULE_KEY_INVALID
  约束    RULE_HOLD_RELEASE_MISSING
  锚点    RULE_ANCHOR_INVALID / RULE_ANCHOR_FIELD_UNKNOWN
  数量    RULE_QUANTITY_LIMIT_INVALID / RULE_QUANTITY_LIMIT_FIELD_UNKNOWN
  度量    METRIC_DEFINITION_INVALID
  集成    INT_RULE_INVALID / INT_RULE_KEY_INVALID / INT_RULE_DUPLICATE /
          INT_RULE_TYPE_INVALID / INT_OBJECT_UNKNOWN / INT_EVENT_UNKNOWN /
          INT_CONNECTION_MISSING / INT_PAYLOAD_MAP_INVALID /
          INT_FIELD_UNKNOWN / INT_FAILURE_ACTION_INVALID

本模块只读声明与三元组，不查库、不写库；运行时不在请求链路内执行。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from meta.core.condition_converter import ConditionParseError, validate_condition_text
from meta.core.event_names import ALL_EVENTS
from meta.core.models import registry
from meta.core.models_enums import RuleTrigger, RuleType, ValidationSeverity
from meta.core.notification_contract import (
    DELIVERY_CHANNELS,
    DEDUPE_MODES as NOTIFICATION_DEDUPE_MODES,
    NOTIFICATION_TAG,
    RECIPIENT_KINDS as NOTIFICATION_RECIPIENT_KINDS,
)
from meta.core.rule_action_matrix import HOLD, validate_action
from meta.core.rule_combine_mode import validate_combine_mode
from meta.core.rule_constraint_evaluator import KEY_SEVERITIES
from meta.core.rule_decisions import FAILURE_ACTIONS
from meta.core.rule_hit_policy import (
    normalize_hit_policy,
    resolve_overlap_mode,
    RULE_OVERLAP,
    RULE_OVERLAP_ALLOWLIST_INVALID,
    RULE_OVERLAP_CONFLICT,
    RULE_OVERLAP_UNKNOWN,
    RULE_OVERLAP_WAIVED,
    RULE_OVERLAP_WAIVER_EXPIRED,
    validate_hit_policy,
)
from meta.core.rule_overlap_allowlist import (
    OverlapAllowlistError,
    allowlist_verdict,
    bo_rule_pair_key,
    load_overlap_allowlist,
)
from meta.core.rule_overlap_check import (
    LEVEL_EXACT,
    LEVEL_SUSPECT,
    LEVEL_UNKNOWN,
    find_overlaps,
)
from meta.core.rule_keys import bo_yaml_key
from meta.core.pseudo_variables import PSEUDO_VARIABLES
from meta.core.rule_scenarios import SCENARIOS
from meta.core.rule_type_registry import RULE_TYPE_SPECS, allowed_fields_for
from meta.core.safe_expr_evaluator import validate_expression


@dataclass(frozen=True)
class DeclarationError:
    code: str
    object_type: str
    message: str

    def __str__(self) -> str:
        return '[%s] %s: %s' % (self.code, self.object_type, self.message)


class RuleDeclarationError(Exception):
    """加载期规则声明校验失败（M7-1）。

    携带全部 :class:`DeclarationError`，``str()`` 逐条输出 ``[code] object: msg``，
    便于日志与 CI 直接定位。
    """

    def __init__(self, errors: Optional[List[DeclarationError]] = None):
        self.errors: List[DeclarationError] = list(errors or [])
        super().__init__('\n'.join(str(item) for item in self.errors))


#: 「选择型」规则类型（M7-1 / §11.1 #3）：只有它们声明 ``hit_policy=first``
#: 才有运行期消费，其余类型声明 ``first`` 报 ``RULE_HIT_POLICY_UNSUPPORTED``。
#:
#: 依据：``rule_executor.py`` 的 DEFAULT 域按 ``(priority, id)`` 升序执行，
#: 同一 ``target_field`` 组内首个命中获胜（未获胜者记
#: ``skip_reason=not_first_match``）。[R5 2026-11-21] 起 ``execute_rules``
#: 的单对象规则循环也消费 ``first``（该规则失败后停止求值后续规则），
#: 因此所有有执行器的规则类型都是「选择型」；没有执行器的类型（如
#: permission）声明 first 仍无消费点，保持报错。派生自注册表，不另立清单。
SELECTIVE_RULE_TYPE_VALUES = frozenset(
    spec.id for spec in RULE_TYPE_SPECS if spec.executor_key)


#: 系统/审计列：由 audit_aspect 等切面注入，对象 fields 里通常不显式声明，
#: 但物理表与运行期均存在（如 inspection_plans.created_at），可合法作为
#: numbering.date_field 等规则目标。与 validate_ui_view_config.SYSTEM_FIELDS
#: 保持同一口径。
SYSTEM_FIELD_NAMES = frozenset({
    'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
    'deleted_at', 'version',
})


def _objects(objects: Optional[Iterable[Any]] = None) -> List[Any]:
    if objects is not None:
        return list(objects)
    return list(registry.all())


def _field_names(meta_object: Any) -> set:
    names = set(SYSTEM_FIELD_NAMES)
    for field in (getattr(meta_object, 'fields', None) or []):
        for key in ('id', 'db_column'):
            value = getattr(field, key, None)
            if value:
                names.add(str(value))
    return names


def _state_rules(meta_object: Any) -> List[Any]:
    return [
        rule for rule in (getattr(meta_object, 'rules', None) or [])
        if getattr(rule, 'rule_type', None) == RuleType.STATE_TRANSITION
    ]


def validate_state_machines(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """状态机声明校验：字段存在、状态已声明、无重复边、终态无出边、无孤儿状态。"""
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        rules = _state_rules(meta_object)
        if not rules:
            continue

        object_id = str(getattr(meta_object, 'id', '') or '')
        names = _field_names(meta_object)
        catalog: Dict[str, Any] = {
            str(getattr(item, 'code', '') or ''): item
            for item in (getattr(meta_object, 'states', None) or [])
        }
        document = getattr(meta_object, 'document', None)
        main_state_field = (str(getattr(document, 'state_field', '') or '')
                            or 'status').strip() or 'status'
        field_defs = {
            str(getattr(field, 'id', '') or ''): field
            for field in (getattr(meta_object, 'fields', None) or [])
        }

        by_field: Dict[str, List[Any]] = {}
        for rule in rules:
            by_field.setdefault(str(getattr(rule, 'state_field', '') or ''),
                                []).append(rule)

        for state_field, field_rules in by_field.items():
            axis_field = state_field or main_state_field
            if axis_field not in names:
                errors.append(DeclarationError(
                    'STATE_FIELD_MISSING', object_id,
                    '状态字段 %r 不在对象字段' % state_field))
                continue

            # 辅助状态轴（如 party_relation.lifecycle_stage）：目录从字段 inline
            # enum_values 派生，只做成员校验（不沿用枚举终态/孤儿语义）
            if axis_field != main_state_field:
                field_def = field_defs.get(axis_field)
                field_type = getattr(field_def, 'field_type', None)
                is_boolean = str(
                    getattr(field_type, 'value', field_type) or '').lower() in (
                        'boolean', 'bool')
                aux_codes = set()
                for entry in (getattr(field_def, 'enum_values', None) or []):
                    value = entry.get('value') if isinstance(entry, dict) else entry
                    if value not in (None, ''):
                        code = str(value)
                        if is_boolean:
                            from meta.core.state_machine_contract import (
                                normalize_boolean_state,
                            )
                            code = normalize_boolean_state(value)
                        aux_codes.add(code)
                if not aux_codes:
                    continue
                for rule in field_rules:
                    codes = [str(item) for item in
                             (getattr(rule, 'from_states', None) or [])]
                    codes.append(str(getattr(rule, 'to_state', '') or ''))
                    for code in codes:
                        if is_boolean and code:
                            code = normalize_boolean_state(code)
                        if code and code not in aux_codes:
                            errors.append(DeclarationError(
                                'STATE_UNDECLARED', object_id,
                                '状态 %s 未在 %s 枚举目录声明'
                                % (code, axis_field)))
                continue

            edges = set()
            incoming = set()
            for rule in field_rules:
                to_state = str(getattr(rule, 'to_state', '') or '')
                for from_state in (getattr(rule, 'from_states', None) or []):
                    pair = (str(from_state), to_state)
                    # 同一 (from, to) 允许多条规则（不同 action_ref 落同一状态），
                    # Spec FR-012 只要求「无孤儿 / 无不可达 / 终态无出边」。
                    edges.add(pair)
                    incoming.add(to_state)

            if not catalog:
                continue

            for rule in field_rules:
                codes = [str(item) for item in
                         (getattr(rule, 'from_states', None) or [])]
                codes.append(str(getattr(rule, 'to_state', '') or ''))
                for code in codes:
                    if code and code not in catalog:
                        errors.append(DeclarationError(
                            'STATE_UNDECLARED', object_id,
                            '状态 %s 未在 states 目录声明' % code))

            terminal_outgoing = sorted({
                from_state for from_state, _ in edges
                if catalog.get(from_state) is not None
                and getattr(catalog[from_state], 'category', '') == 'terminal'
            })
            for code in terminal_outgoing:
                errors.append(DeclarationError(
                    'STATE_TERMINAL_OUTGOING', object_id,
                    '终态 %s 存在出边' % code))

            for code, definition in catalog.items():
                category = getattr(definition, 'category', '')
                if category in ('terminal', 'initial'):
                    continue
                if code not in incoming:
                    errors.append(DeclarationError(
                        'STATE_ORPHAN', object_id, '状态 %s 不可达' % code))
    return errors


def validate_approval(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """审批注册校验：表名已注册、金额字段至少一个存在。"""
    errors: List[DeclarationError] = []
    all_objects = _objects()
    table_names = {
        str(getattr(item, 'table_name', '') or '') for item in all_objects
    }

    for meta_object in (list(objects) if objects is not None else all_objects):
        raw = getattr(meta_object, 'approval', None) or {}
        if not raw:
            continue

        object_id = str(getattr(meta_object, 'id', '') or '')
        # [DTBO-M7 2026-12-25] 仅审批决策豁免声明（approval.exemption）不要求审批表
        if not str(raw.get('table') or '') and isinstance(
                raw.get('exemption'), dict) and raw['exemption'].get('decision'):
            continue
        table = str(raw.get('table') or '')
        if not table or table not in table_names:
            errors.append(DeclarationError(
                'APPROVAL_TABLE_UNKNOWN', object_id,
                '审批表 %r 未在已注册对象 table_name 中找到' % table))

        amount_fields = [str(item) for item in (raw.get('amount_fields') or [])]
        if amount_fields:
            names = _field_names(meta_object)
            if not any(item in names for item in amount_fields):
                errors.append(DeclarationError(
                    'APPROVAL_AMOUNT_FIELD_MISSING', object_id,
                    '金额字段 %s 均不在对象字段' % '/'.join(amount_fields)))
    return errors


def validate_numbering(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """编号声明校验：no_field / date_field 必须存在于对象字段。"""
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        raw = getattr(meta_object, 'numbering', None) or {}
        if not raw:
            continue

        object_id = str(getattr(meta_object, 'id', '') or '')
        names = _field_names(meta_object)
        for key in ('no_field', 'date_field'):
            value = str(raw.get(key) or '')
            if value and value not in names:
                errors.append(DeclarationError(
                    'NUMBERING_FIELD_MISSING', object_id,
                    '%s=%r 不在对象字段' % (key, value)))
    return errors


def validate_doc_flow_rules(
        rules: Iterable[Dict[str, Any]],
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """单据流规则校验：源 / 目标 BO 已注册、数量字段存在、直拷字段可解析、
    rule_id 唯一。"""
    errors: List[DeclarationError] = []
    known = {
        str(getattr(item, 'id', '') or ''): item
        for item in _objects(objects)
    }
    seen = set()

    for rule in rules:
        rule_id = str(rule.get('rule_id') or '')
        if rule_id in seen:
            errors.append(DeclarationError(
                'DOC_FLOW_DUPLICATE', rule_id, 'rule_id 重复'))
        seen.add(rule_id)

        # [CD-3 2026-12-19] doc_conversion 契约 owner：方向/合并策略/表达式/hook
        # 引用静态校验（不依赖 BO 注册表，统一收口到 doc_conversion_contract）
        from meta.core.doc_conversion_contract import validate_rule_definition
        for item in validate_rule_definition(rule, check_schema=False):
            errors.append(DeclarationError(
                item['code'], rule_id, item['message']))

        if not known:
            continue

        source_bo = str(rule.get('source_bo') or '')
        target_bo = str(rule.get('target_bo') or '')
        if source_bo not in known:
            errors.append(DeclarationError(
                'DOC_FLOW_SOURCE_UNKNOWN', rule_id,
                'source_bo %r 未注册' % source_bo))
            continue
        target_known = target_bo in known
        if not target_known:
            errors.append(DeclarationError(
                'DOC_FLOW_TARGET_UNKNOWN', rule_id,
                'target_bo %r 未注册' % target_bo))

        qty_field = str(rule.get('source_qty_field') or '')
        if qty_field and qty_field not in _field_names(known[source_bo]):
            errors.append(DeclarationError(
                'DOC_FLOW_QTY_FIELD_MISSING', rule_id,
                'source_qty_field %r 不在 %s 字段' % (qty_field, source_bo)))

        if not target_known:
            continue

        target_qty_field = str(rule.get('target_qty_field') or '')
        if target_qty_field and \
                target_qty_field not in _field_names(known[target_bo]):
            errors.append(DeclarationError(
                'DOC_FLOW_TARGET_QTY_FIELD_MISSING', rule_id,
                'target_qty_field %r 不在 %s 字段'
                % (target_qty_field, target_bo)))

        for fid in (rule.get('copied_fields') or []):
            if fid not in _field_names(known[source_bo]) or \
                    fid not in _field_names(known[target_bo]):
                errors.append(DeclarationError(
                    'DOC_FLOW_COPIED_FIELD_MISSING', rule_id,
                    'copied_fields %r 须同时存在于 %s 与 %s 字段'
                    % (fid, source_bo, target_bo)))

        # [M4 2026-11-16] 映射三钩子：目标字段须在目标 BO，表达式须静态合法
        target_names = _field_names(known[target_bo])
        for key in ('transform', 'lookup_ref'):
            mapping = rule.get(key) or {}
            if not isinstance(mapping, dict):
                errors.append(DeclarationError(
                    'DOC_FLOW_HOOK_INVALID', rule_id,
                    '%s 须为 {目标字段: 值} 对象' % key))
                continue
            for tgt_fid in sorted(mapping):
                if tgt_fid not in target_names:
                    errors.append(DeclarationError(
                        'DOC_FLOW_HOOK_TARGET_MISSING', rule_id,
                        '%s 目标字段 %r 不在 %s 字段'
                        % (key, tgt_fid, target_bo)))
        for tgt_fid, expr in sorted((rule.get('transform') or {}).items()):
            invalid = validate_expression(expr)
            if invalid:
                errors.append(DeclarationError(
                    'DOC_FLOW_TRANSFORM_INVALID', rule_id,
                    'transform[%s]=%r 不合法: %s' % (tgt_fid, expr, invalid)))
        condition = str(rule.get('condition') or '')
        invalid = validate_expression(condition)
        if invalid:
            errors.append(DeclarationError(
                'DOC_FLOW_CONDITION_INVALID', rule_id,
                'condition=%r 不合法: %s' % (condition, invalid)))
    return errors


def validate_rule_actions(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """处置动作校验：``rule_type × action`` 必须命中封闭矩阵（M1 / R-A1）。

    未声明 ``disposition`` 的规则视为「无处置动作」，不报错；
    声明了就必须是词表内动作且被该 ``rule_type`` 允许。
    """
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        for rule in (getattr(meta_object, 'rules', None) or []):
            reason = validate_action(
                getattr(rule, 'rule_type', None),
                getattr(rule, 'disposition', ''))
            if reason:
                rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
                errors.append(DeclarationError(
                    'RULE_ACTION_INVALID', object_id,
                    '%s：%s' % (rule_key, reason)))
    return errors


def _condition_signature(rule: Any) -> tuple:
    rule_type = getattr(rule, 'rule_type', None)
    return (
        str(getattr(rule_type, 'value', rule_type) or ''),
        ' '.join(str(getattr(rule, 'condition', '') or '').split()),
    )


def _full_bo_rule_key(object_id: str, rule_key: str) -> str:
    text = str(rule_key or '')
    prefix = str(object_id or '')
    if prefix and not text.startswith(prefix + '.'):
        return bo_yaml_key(prefix, text)
    return text


def _load_allowlist_safe(errors: Optional[List[DeclarationError]] = None,
                         object_id: str = 'rule_overlap') -> Dict[str, Any]:
    try:
        return load_overlap_allowlist()
    except OverlapAllowlistError as exc:
        if errors is not None:
            errors.append(DeclarationError(
                RULE_OVERLAP_ALLOWLIST_INVALID, object_id,
                'overlap allowlist 非法: %s' % exc))
        return {}


def validate_hit_policies(
        objects: Optional[Iterable[Any]] = None,
        *,
        overlap_mode: Optional[str] = None) -> List[DeclarationError]:
    """命中策略校验（M5 / FR-006 + TBD-4 / §13.4）。

    1. 显式 ``hit_policy`` 必须属于 ``first / all / unique``；
    2. 非选择型 ``rule_type`` 显式声明 ``first`` 报 ``RULE_HIT_POLICY_UNSUPPORTED``；
    3. ``unique`` 静态重叠按 ``rule_overlap_check`` 分级：
       - ``exact`` → ``RULE_OVERLAP`` ERROR（永不豁免）；
       - ``suspect`` → 默认 ``RULE_OVERLAP_CONFLICT`` ERROR，仅有效 allowlist 可豁免；
       - ``unknown`` → 默认仅 WARNING 报告，``strict`` 模式升级
         ``RULE_OVERLAP_UNKNOWN`` ERROR；
       - allowlist 过期 → ``RULE_OVERLAP_WAIVER_EXPIRED`` ERROR；非法结构报
         ``RULE_OVERLAP_ALLOWLIST_INVALID``。
    """
    mode = resolve_overlap_mode(domain='declaration', explicit=overlap_mode)
    errors: List[DeclarationError] = []
    allowlist = _load_allowlist_safe(errors)
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        unique_rules: List[Any] = []
        for rule in (getattr(meta_object, 'rules', None) or []):
            declared = getattr(rule, 'hit_policy', '')
            reason = validate_hit_policy(declared)
            rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
            if reason:
                errors.append(DeclarationError(
                    'RULE_HIT_POLICY_INVALID', object_id,
                    '%s：%s' % (rule_key, reason)))
                continue
            # 用原始声明值判「显式声明」：normalize 会把空值补成 first
            declared_text = str(declared or '').strip().lower()
            rule_type = getattr(rule, 'rule_type', None)
            rule_type_value = str(getattr(rule_type, 'value', rule_type) or '')
            if (declared_text == 'first'
                    and rule_type_value not in SELECTIVE_RULE_TYPE_VALUES):
                errors.append(DeclarationError(
                    'RULE_HIT_POLICY_UNSUPPORTED', object_id,
                    '%s：rule_type=%s 非选择型，命中策略 %s 无运行期消费'
                    % (rule_key, rule_type_value, declared_text)))
                continue
            if normalize_hit_policy(declared) == 'unique':
                unique_rules.append(rule)
        if len(unique_rules) < 2:
            continue
        for report in find_overlaps(
                unique_rules,
                levels=(LEVEL_EXACT, LEVEL_SUSPECT, LEVEL_UNKNOWN)):
            full_a = _full_bo_rule_key(object_id, report['rule_key'])
            full_b = _full_bo_rule_key(object_id, report['other_rule_key'])
            pair_key = bo_rule_pair_key(object_id, report['rule_key'],
                                        report['other_rule_key'])
            level = report['level']
            if level == LEVEL_EXACT:
                errors.append(DeclarationError(
                    RULE_OVERLAP, object_id,
                    '%s 与 %s 条件重叠（hit_policy=unique）'
                    % (full_a, full_b)))
                continue
            verdict = allowlist_verdict(pair_key, level, allowlist)
            if verdict.get('status') == 'waived':
                continue
            if verdict.get('status') == 'expired':
                entry = verdict.get('entry') or {}
                errors.append(DeclarationError(
                    RULE_OVERLAP_WAIVER_EXPIRED, object_id,
                    '%s 与 %s 重叠豁免已过期（expires_on=%s，owner=%s）：%s'
                    % (full_a, full_b, entry.get('expires_on'),
                       entry.get('owner'), entry.get('reason'))))
                continue
            if level == LEVEL_SUSPECT:
                errors.append(DeclarationError(
                    RULE_OVERLAP_CONFLICT, object_id,
                    '%s 与 %s：unique 语义重叠(suspect): %s'
                    % (full_a, full_b, report['reason'])))
            elif mode == 'strict':
                errors.append(DeclarationError(
                    RULE_OVERLAP_UNKNOWN, object_id,
                    '%s 与 %s：unique 无法判定重叠(unknown): %s'
                    % (full_a, full_b, report['reason'])))
    return errors


def validate_hit_policy_warnings(
        objects: Optional[Iterable[Any]] = None,
        *,
        overlap_mode: Optional[str] = None) -> List[DeclarationError]:
    """``hit_policy=unique`` 的不可判定提示与有效豁免留痕。

    返回 WARNING 级报告：``unknown`` 级别始终提示（strict 模式另由
    :func:`validate_hit_policies` 报 ``RULE_OVERLAP_UNKNOWN`` ERROR）；
    有效 allowlist 的 suspect/unknown 报 ``RULE_OVERLAP_WAIVED``；
    exact/未豁免 suspect 为阻断错误，不再在这里降级重复输出。
    """
    mode = resolve_overlap_mode(domain='declaration', explicit=overlap_mode)
    warnings: List[DeclarationError] = []
    allowlist = _load_allowlist_safe()
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        unique_rules = [
            rule for rule in (getattr(meta_object, 'rules', None) or [])
            if normalize_hit_policy(getattr(rule, 'hit_policy', '')) == 'unique'
        ]
        if len(unique_rules) < 2:
            continue
        for report in find_overlaps(
                unique_rules, levels=(LEVEL_SUSPECT, LEVEL_UNKNOWN)):
            full_a = _full_bo_rule_key(object_id, report['rule_key'])
            full_b = _full_bo_rule_key(object_id, report['other_rule_key'])
            pair_key = bo_rule_pair_key(object_id, report['rule_key'],
                                        report['other_rule_key'])
            verdict = allowlist_verdict(pair_key, report['level'], allowlist)
            status = verdict.get('status')
            if status == 'waived':
                entry = verdict.get('entry') or {}
                warnings.append(DeclarationError(
                    RULE_OVERLAP_WAIVED, object_id,
                    '%s 与 %s：%s 重叠已豁免至 %s（owner=%s，reason=%s）'
                    % (full_a, full_b, report['level'],
                       entry.get('expires_on'), entry.get('owner'),
                       entry.get('reason'))))
                continue
            if status == 'expired':
                # 过期项由 validate_hit_policies 报阻断错误，不在此重复
                continue
            if report['level'] == LEVEL_UNKNOWN:
                warnings.append(DeclarationError(
                    RULE_OVERLAP_UNKNOWN, object_id,
                    '%s 与 %s：%s%s'
                    % (full_a, full_b, report['reason'],
                       '（strict 模式将阻断）' if mode == 'strict' else '')))
    return warnings


#: DTBO-17 D1：DEFAULT 规则 triggers 白名单（与 validate_default_rule_triggers
#: docstring 保持一致；before_save 为通配，另两个为显式挂载点）。
DEFAULT_ALLOWED_TRIGGERS = frozenset({
    RuleTrigger.BEFORE_SAVE,
    RuleTrigger.BEFORE_CREATE,
    RuleTrigger.BEFORE_UPDATE,
})


def validate_default_rule_triggers(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """DEFAULT 规则 triggers 白名单校验（DTBO-17 D1 / spec §13.13.1）。

    ``type: default`` 的 ``triggers`` 仅接受
    ``{before_save, before_create, before_update}``：

    - ``before_save``  ：通配，create/update 挂载点均执行（缺省行为，兼容存量）；
    - ``before_create``：仅 create 挂载点（``action_executor`` L1796 传入）；
    - ``before_update``：仅 update 挂载点（``action_executor`` L2237 传入）。

    白名单之外的值（如 ``after_save``）**没有 DEFAULT 执行挂载点**，声明即「写了
    不生效」——运行期静默忽略、无告警（触发陷阱，spec §13.12 实测）。加载期直接
    报错，不静默忽略。

    空 triggers 不报错：``MetaDefaultRule.__post_init__`` 会补缺省
    ``[BEFORE_SAVE]``（通配），行为不变。
    """
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        for rule in (getattr(meta_object, 'rules', None) or []):
            if getattr(rule, 'rule_type', None) != RuleType.DEFAULT:
                continue
            triggers = getattr(rule, 'triggers', None) or []
            if not triggers:
                continue
            for trig in triggers:
                if trig in DEFAULT_ALLOWED_TRIGGERS:
                    continue
                rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
                errors.append(DeclarationError(
                    'RULE_DEFAULT_TRIGGER_INVALID', object_id,
                    '%s：triggers 含 %r，default 规则仅支持 '
                    '[before_save/before_create/before_update]（%r 无执行挂载点，'
                    '声明即不生效）'
                    % (rule_key, getattr(trig, 'value', trig),
                       getattr(trig, 'value', trig))))
    return errors


#: DTBO-17 D2：DEFAULT 规则 source_type 白名单（与 DefaultExecutor._resolve_source
#: 实际分支一一对应；白名单外值运行期 warning + 返回 None，声明即不生效）。
DEFAULT_ALLOWED_SOURCE_TYPES = frozenset({
    'constant', 'field', 'expression', 'cross_object', 'pseudo',
})


def validate_default_rule_sources(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """DEFAULT 规则 source_type / pseudo 变量校验（DTBO-17 D2 / spec §13.13.1）。

    1. ``source_type`` 必须在
       ``{constant, field, expression, cross_object, pseudo}`` 内
       （运行期未知值仅 warning + None，声明即「写了不生效」，加载期拦截）；
    2. ``source_type: pseudo`` 的 ``source_value`` 必须以 ``$`` 开头且在
       :data:`meta.core.pseudo_variables.PSEUDO_VARIABLES` 白名单内
       （未知 ``$foo`` 运行期原样返回，声明期拦截避免静默错误值）。
    """
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        for rule in (getattr(meta_object, 'rules', None) or []):
            if getattr(rule, 'rule_type', None) != RuleType.DEFAULT:
                continue
            source_type = str(getattr(rule, 'source_type', '') or 'constant') \
                .strip().lower()
            source_value = getattr(rule, 'source_value', '')
            if source_type not in DEFAULT_ALLOWED_SOURCE_TYPES:
                rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
                errors.append(DeclarationError(
                    'RULE_DEFAULT_SOURCE_TYPE_INVALID', object_id,
                    '%s：source_type=%r 不在白名单 [constant/field/expression/'
                    'cross_object/pseudo] 内（运行期将解析为空值）'
                    % (rule_key, source_type)))
                continue
            if source_type != 'pseudo':
                continue
            text = str(source_value or '').strip()
            if text not in PSEUDO_VARIABLES:
                rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
                errors.append(DeclarationError(
                    'RULE_DEFAULT_PSEUDO_UNKNOWN', object_id,
                    '%s：pseudo source_value=%r 不在伪变量白名单 %s 内'
                    % (rule_key, text, sorted(PSEUDO_VARIABLES))))
    return errors


def validate_rule_lifecycle(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """规则生命周期声明校验（R5 / spec §4.5）。

    1. ``effective_from`` / ``effective_to`` 必须是 ``YYYY-MM-DD``（闭区间）；
    2. ``effective_from`` 不得晚于 ``effective_to``；
    3. ``dry_run`` 必须是布尔值（字符串 "true" 之类不接受，避免加载期静默转换）。

    未声明（空串 / 缺省 False）不报错 —— 存量 YAML 行为与错误码逐字不变。
    """
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        for rule in (getattr(meta_object, 'rules', None) or []):
            rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
            parsed: Dict[str, str] = {}
            for field_name in ('effective_from', 'effective_to'):
                text = str(getattr(rule, field_name, '') or '').strip()
                if not text:
                    continue
                if not _is_iso_date(text):
                    errors.append(DeclarationError(
                        'RULE_EFFECTIVE_DATE_INVALID', object_id,
                        '%s：%s=%r 不是 YYYY-MM-DD'
                        % (rule_key, field_name, text)))
                    continue
                parsed[field_name] = text
            start = parsed.get('effective_from')
            end = parsed.get('effective_to')
            if start and end and start > end:
                errors.append(DeclarationError(
                    'RULE_EFFECTIVE_RANGE_INVALID', object_id,
                    '%s：effective_from=%s 晚于 effective_to=%s'
                    % (rule_key, start, end)))
            dry_run = getattr(rule, 'dry_run', False)
            if not isinstance(dry_run, bool):
                errors.append(DeclarationError(
                    'RULE_DRY_RUN_INVALID', object_id,
                    '%s：dry_run=%r 必须是布尔值' % (rule_key, dry_run)))
    return errors


def _is_iso_date(text: str) -> bool:
    """严格判定 ``YYYY-MM-DD``（正则 + 真实日期，拒绝 2026-13-01）。"""
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', text):
        return False
    try:
        datetime.strptime(text, '%Y-%m-%d')
    except ValueError:
        return False
    return True


def validate_combine_modes(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """判定聚合方式校验（M6b）。

    显式声明的 ``combine_mode`` 必须落在封闭词表 ``any / all`` 内；
    未声明视为默认 ``all``，不报错。
    """
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        for rule in (getattr(meta_object, 'rules', None) or []):
            reason = validate_combine_mode(getattr(rule, 'combine_mode', ''))
            if reason:
                rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
                errors.append(DeclarationError(
                    'RULE_COMBINE_MODE_INVALID', object_id,
                    '%s：%s' % (rule_key, reason)))
    return errors


def validate_constraint_keys(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """约束多 key 声明校验（M6b）。

    1. 每个 key 必须同时声明 ``parameter`` 与 ``metric``；
    2. key 级 ``severity`` 必须落在 ``error / warning / info`` 内；
    3. key 级 ``disposition`` 必须被 ``constraint × action`` 矩阵允许；
    4. 生效动作为 ``hold`` 时规则必须声明 ``release_action``（可存不可过）。
    """
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        for rule in (getattr(meta_object, 'rules', None) or []):
            # [R6a 2026-11-20] 字段合法性以注册表 allowed_fields 为准：只有声明了
            # ``keys`` 的规则类型（当前仅 constraint）才做 key 级校验。
            if 'keys' not in allowed_fields_for(getattr(rule, 'rule_type', None)):
                continue
            rule_key = bo_yaml_key(object_id, getattr(rule, 'id', ''))
            release_action = str(getattr(rule, 'release_action', '') or '').strip()
            rule_disposition = str(
                getattr(rule, 'disposition', '') or '').strip().lower()
            if rule_disposition == HOLD and not release_action:
                errors.append(DeclarationError(
                    'RULE_HOLD_RELEASE_MISSING', object_id,
                    '%s：hold 必须声明释放动作 release_action' % rule_key))
            for index, key in enumerate(getattr(rule, 'keys', None) or [], 1):
                prefix = '%s key#%d' % (rule_key, index)
                if not isinstance(key, dict) or not key.get('parameter') \
                        or not key.get('metric'):
                    errors.append(DeclarationError(
                        'RULE_KEY_INVALID', object_id,
                        '%s：key 必须是含 parameter 与 metric 的映射' % prefix))
                    continue
                severity = str(key.get('severity') or
                               ValidationSeverity.ERROR.value).strip().lower()
                if severity not in KEY_SEVERITIES:
                    errors.append(DeclarationError(
                        'RULE_KEY_INVALID', object_id,
                        '%s：severity %r 不在 %s 内'
                        % (prefix, severity, list(KEY_SEVERITIES))))
                disposition = str(key.get('disposition') or
                                  rule_disposition or '').strip().lower()
                if key.get('disposition'):
                    reason = validate_action(RuleType.CONSTRAINT, disposition)
                    if reason:
                        errors.append(DeclarationError(
                            'RULE_ACTION_INVALID', object_id,
                            '%s：%s' % (prefix, reason)))
                if disposition == HOLD and not release_action:
                    errors.append(DeclarationError(
                        'RULE_HOLD_RELEASE_MISSING', object_id,
                        '%s：hold 必须声明释放动作 release_action' % prefix))
    return errors


#: 锚点策略允许的组合方式（spec §4.3）。
ANCHOR_RESOLUTIONS = frozenset({'single', 'any_of'})


def validate_anchor_policies(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """锚点策略声明校验（spec §4.3 / R3a）。

    1. ``required_field`` / ``forbidden_fields`` 必须是本对象真实字段；
    2. ``resolution`` 必须落在 ``single / any_of``；
    3. ``max_anchors`` 必须是 ≥1 的整数；
    4. ``resolution=single`` 必须声明 ``required_field``；
    5. ``required_field`` 不得同时出现在 ``forbidden_fields``。
    """
    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        known_fields = _field_names(meta_object)
        for rule in (getattr(meta_object, 'rules', None) or []):
            rule_type = getattr(rule, 'rule_type', None)
            if str(getattr(rule_type, 'value', rule_type) or '') != \
                    RuleType.ANCHOR_POLICY.value:
                continue
            prefix = bo_yaml_key(object_id, getattr(rule, 'id', ''))

            required_field = str(getattr(rule, 'required_field', '') or '').strip()
            forbidden = [str(item) for item in
                         (getattr(rule, 'forbidden_fields', None) or [])]
            resolution = str(getattr(rule, 'resolution', '') or 'single').strip().lower()
            max_anchors = getattr(rule, 'max_anchors', 1)

            unknown = [name for name in [required_field] + forbidden
                       if name and name not in known_fields]
            for name in unknown:
                errors.append(DeclarationError(
                    'RULE_ANCHOR_FIELD_UNKNOWN', object_id,
                    '%s：锚点字段 %s 不属于对象' % (prefix, name)))

            if resolution not in ANCHOR_RESOLUTIONS:
                errors.append(DeclarationError(
                    'RULE_ANCHOR_INVALID', object_id,
                    '%s：resolution %r 不在 %s 内'
                    % (prefix, resolution, sorted(ANCHOR_RESOLUTIONS))))
            if not (isinstance(max_anchors, int)
                    and not isinstance(max_anchors, bool)
                    and max_anchors >= 1):
                errors.append(DeclarationError(
                    'RULE_ANCHOR_INVALID', object_id,
                    '%s：max_anchors 必须是 ≥1 的整数（当前 %r）'
                    % (prefix, max_anchors)))
            if resolution == 'single' and not required_field:
                errors.append(DeclarationError(
                    'RULE_ANCHOR_INVALID', object_id,
                    '%s：resolution=single 必须声明 required_field' % prefix))
            if required_field and required_field in forbidden:
                errors.append(DeclarationError(
                    'RULE_ANCHOR_INVALID', object_id,
                    '%s：required_field %s 不得同时出现在 forbidden_fields'
                    % (prefix, required_field)))
    return errors


def validate_quantity_limits(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """数量上限声明校验（spec §4.3 / R3c）。

    1. ``quantity_field`` 必须是本对象真实字段（未声明即报错）；
    2. 上限来源（``limit`` / ``limit_parameter`` / ``cap_field``）必须且只能声明一项，
       字面量 ``limit`` 必须可解析为数值，``cap_field`` 必须是本对象真实字段；
    3. ``source_bo`` 与 ``pool`` 必须成对声明，且须登记于
       ``doc_flow_registry.get_pools()``（声明优先，回落默认表）；
    4. ``disposition`` 必须落在该 rule_type 的动作矩阵内。
    """
    from decimal import Decimal, InvalidOperation

    from meta.core.doc_flow_registry import get_pools

    errors: List[DeclarationError] = []
    for meta_object in _objects(objects):
        object_id = str(getattr(meta_object, 'id', '') or '')
        known_fields = _field_names(meta_object)
        for rule in (getattr(meta_object, 'rules', None) or []):
            rule_type = getattr(rule, 'rule_type', None)
            if str(getattr(rule_type, 'value', rule_type) or '') != \
                    RuleType.QUANTITY_LIMIT.value:
                continue
            prefix = bo_yaml_key(object_id, getattr(rule, 'id', ''))

            quantity_field = str(getattr(rule, 'quantity_field', '') or '').strip()
            if not quantity_field or quantity_field not in known_fields:
                errors.append(DeclarationError(
                    'RULE_QUANTITY_LIMIT_FIELD_UNKNOWN', object_id,
                    '%s：数量字段 %r 不属于对象' % (prefix, quantity_field)))

            cap_field = str(getattr(rule, 'cap_field', '') or '').strip()
            limit = getattr(rule, 'limit', None)
            has_limit = limit is not None and str(limit).strip() != ''
            limit_parameter = str(getattr(rule, 'limit_parameter', '') or '').strip()
            sources = [has_limit, bool(limit_parameter), bool(cap_field)]
            if sum(sources) != 1:
                errors.append(DeclarationError(
                    'RULE_QUANTITY_LIMIT_INVALID', object_id,
                    '%s：上限来源必须且只能声明一项'
                    '（limit / limit_parameter / measure.cap）' % prefix))
            if has_limit:
                try:
                    Decimal(str(limit).strip())
                except (InvalidOperation, TypeError, ValueError):
                    errors.append(DeclarationError(
                        'RULE_QUANTITY_LIMIT_INVALID', object_id,
                        '%s：limit 必须是数值（当前 %r）' % (prefix, limit)))
            if cap_field and cap_field not in known_fields:
                errors.append(DeclarationError(
                    'RULE_QUANTITY_LIMIT_FIELD_UNKNOWN', object_id,
                    '%s：上限字段 %r 不属于对象' % (prefix, cap_field)))

            source_bo = str(getattr(rule, 'source_bo', '') or '').strip()
            pool = str(getattr(rule, 'pool', '') or '').strip()
            if bool(source_bo) != bool(pool):
                errors.append(DeclarationError(
                    'RULE_QUANTITY_LIMIT_INVALID', object_id,
                    '%s：source_bo 与 pool 必须成对声明' % prefix))
            elif source_bo:
                registered = get_pools(source_bo)
                if not registered:
                    errors.append(DeclarationError(
                        'RULE_QUANTITY_LIMIT_INVALID', object_id,
                        '%s：source_bo %r 未登记 POOLS_BY_SOURCE_BO'
                        % (prefix, source_bo)))
                elif pool not in registered:
                    errors.append(DeclarationError(
                        'RULE_QUANTITY_LIMIT_INVALID', object_id,
                        '%s：pool %r 未登记到 source_bo %r（已登记: %s）'
                        % (prefix, pool, source_bo, list(registered))))

            action_reason = validate_action(
                rule_type, getattr(rule, 'disposition', ''))
            if action_reason:
                errors.append(DeclarationError(
                    'RULE_QUANTITY_LIMIT_INVALID', object_id,
                    '%s：%s' % (prefix, action_reason)))
    return errors


def validate_metric_definitions(
        metric_registry: Any = None,
        known_fields: Optional[Dict[str, Iterable[str]]] = None,
        scopes: Optional[Iterable[str]] = None
) -> List[DeclarationError]:
    """派生度量定义校验（M3 / FR-003 / NFR-003）。

    结构化错误（空 code / 空 formula / precision 越界 / 重复定义）在
    ``MetricDefinition`` 构造与 ``register()`` 时即抛出；这里汇总整表问题：
    公式引用未声明输入、输入既非度量也非对象字段（仅在传入 known_fields 时查）、
    度量循环依赖。
    """
    from meta.core.rule_metrics import DEFAULT_METRIC_REGISTRY

    target = metric_registry if metric_registry is not None else DEFAULT_METRIC_REGISTRY
    return [DeclarationError('METRIC_DEFINITION_INVALID', '', message)
            for message in target.validate(known_fields=known_fields,
                                           scopes=scopes)]


# ── 通知路由规则（spec-rule-model §13.4 / M8-1） ─────────────────────────


def _notification_rules(objects: Optional[Iterable[Any]] = None):
    """产出 (object_type, rule)：仅 source_tags 含 notification 的规则。"""
    for obj in _objects(objects):
        object_type = str(getattr(obj, 'id', '') or '')
        for rule in (getattr(obj, 'rules', None) or []):
            if NOTIFICATION_TAG in (getattr(rule, 'source_tags', None) or []):
                yield object_type, rule


def validate_notification_rules(
        objects: Optional[Iterable[Any]] = None) -> List[DeclarationError]:
    """通知路由规则加载期校验（R-A13）。

    只检查 ``source_tags`` 含 ``notification`` 的规则；``template`` 缺失不报错
    （运行期回退事件名 + 平台默认文案，避免阻断加载）。
    """
    errors: List[DeclarationError] = []
    for object_type, rule in _notification_rules(objects):
        rule_id = str(getattr(rule, 'id', '') or '')
        prefix = '规则 %s' % rule_id if rule_id else '通知规则'

        event_name = str(getattr(rule, 'event_name', '') or '')
        if event_name not in ALL_EVENTS:
            errors.append(DeclarationError(
                'RULE_NOTIFICATION_EVENT_UNKNOWN', object_type,
                '%s: event_name %r 未登记（可选 %s）'
                % (prefix, event_name, sorted(ALL_EVENTS))))

        for channel in (getattr(rule, 'channels', None) or []):
            if str(channel) not in DELIVERY_CHANNELS:
                errors.append(DeclarationError(
                    'RULE_NOTIFICATION_CHANNEL_INVALID', object_type,
                    '%s: 渠道 %r 不合法（可选 %s）'
                    % (prefix, channel, list(DELIVERY_CHANNELS))))

        for item in (getattr(rule, 'recipients', None) or []):
            recipient = item if isinstance(item, dict) else {}
            kind = str(recipient.get('kind') or '')
            ref = recipient.get('ref')
            if kind not in NOTIFICATION_RECIPIENT_KINDS:
                errors.append(DeclarationError(
                    'RULE_NOTIFICATION_RECIPIENT_KIND_INVALID', object_type,
                    '%s: recipients[].kind %r 不合法（可选 %s）'
                    % (prefix, kind, sorted(NOTIFICATION_RECIPIENT_KINDS))))
            elif kind in ('role', 'user') and ref in (None, ''):
                errors.append(DeclarationError(
                    'RULE_NOTIFICATION_RECIPIENT_KIND_INVALID', object_type,
                    '%s: recipients[].kind=%s 缺少 ref' % (prefix, kind)))

        dedupe = str(getattr(rule, 'dedupe', '') or '')
        if dedupe and dedupe not in NOTIFICATION_DEDUPE_MODES:
            errors.append(DeclarationError(
                'RULE_NOTIFICATION_DEDUPE_INVALID', object_type,
                '%s: dedupe %r 不合法（可选 %s）'
                % (prefix, dedupe, sorted(NOTIFICATION_DEDUPE_MODES))))

        try:
            validate_condition_text(getattr(rule, 'condition', '') or '')
        except ConditionParseError as exc:
            errors.append(DeclarationError(
                getattr(exc, 'code', None) or 'RULE_CONDITION_INVALID',
                object_type,
                '%s: condition 无法解析（%s）' % (prefix, exc)))
    return errors


# ── 集成出站路由（spec-rule-model-platform-expansion §6.2 / P1-3） ─────────

INTEGRATION_ROUTE_TAG = 'integration_route'

#: `payload.map` 只允许「源路径 → 目标键」直取：new./old. + 单段字段名。
#: 出现函数、表达式、脚本即视为越界（§6.2 A-2 / G-10）。
_ROUTE_SOURCE_PATH_RE = re.compile(r'^(new|old)\.[A-Za-z_][A-Za-z0-9_]*$')


def integration_event_catalog(
        objects: Optional[Iterable[Any]] = None) -> frozenset:
    """集成路由可引用的事件目录：平台保留事件 + BO trigger 规则声明的事件名。

    F-2：事件名不得是自由字符串；目录是加载期唯一真源（订阅表在库里，
    加载期不查库，故不计入）。
    """
    names = set(ALL_EVENTS)
    for meta_object in _objects(objects):
        for rule in (getattr(meta_object, 'rules', None) or []):
            if getattr(rule, 'rule_type', None) != RuleType.TRIGGER:
                continue
            event_name = str(getattr(rule, 'event_name', '') or '').strip()
            if event_name:
                names.add(event_name)
    return frozenset(names)


def validate_integration_route_rules(
        rules: Iterable[Dict[str, Any]],
        objects: Optional[Iterable[Any]] = None,
        event_names: Optional[Iterable[str]] = None
) -> List[DeclarationError]:
    """集成路由规则加载期校验（P1-3 / G-6 / G-9 / F-2）。

    校验项：必需 connection；`failure_policy.then` 落在动作矩阵派生的失败
    动作闭集内；`payload.map` 只含合法字段路径；`event_name` 在事件目录内；
    映射源字段在该对象字段白名单内。同一校验器供发布与启动加载共用。
    """
    errors: List[DeclarationError] = []
    known = {
        str(getattr(item, 'id', '') or ''): item for item in _objects(objects)
    }
    catalog = (frozenset(event_names) if event_names is not None
               else integration_event_catalog(objects))
    seen = set()

    for rule in rules:
        if not isinstance(rule, dict):
            errors.append(DeclarationError(
                'INT_RULE_INVALID', '',
                '规则必须是映射，实际 %s' % type(rule).__name__))
            continue

        rule_key = str(rule.get('rule_key') or '').strip()
        if not rule_key:
            errors.append(DeclarationError(
                'INT_RULE_KEY_INVALID', '', '缺少 rule_key'))
        elif rule_key in seen:
            errors.append(DeclarationError(
                'INT_RULE_DUPLICATE', rule_key, 'rule_key 重复'))
        seen.add(rule_key)
        prefix = '规则 %s' % rule_key if rule_key else '集成路由规则'

        rule_type = str(rule.get('type') or '').strip()
        if rule_type != RuleType.TRIGGER.value:
            errors.append(DeclarationError(
                'INT_RULE_TYPE_INVALID', rule_key,
                '%s: type 必须是 %r，实际 %r'
                % (prefix, RuleType.TRIGGER.value, rule_type)))

        trigger = rule.get('trigger') or {}
        if not isinstance(trigger, dict):
            errors.append(DeclarationError(
                'INT_RULE_INVALID', rule_key, '%s: trigger 必须是映射' % prefix))
            trigger = {}
        event_name = str(trigger.get('event_name') or '').strip()
        if not event_name or event_name not in catalog:
            errors.append(DeclarationError(
                'INT_EVENT_UNKNOWN', rule_key,
                '%s: event_name %r 未登记（可选 %s）'
                % (prefix, event_name, sorted(catalog))))

        object_type = str(rule.get('object_type')
                          or trigger.get('object_type') or '').strip()
        if not object_type:
            errors.append(DeclarationError(
                'INT_OBJECT_UNKNOWN', rule_key,
                '%s: 缺少 object_type（映射字段白名单的唯一依据）' % prefix))
        elif known and object_type not in known:
            errors.append(DeclarationError(
                'INT_OBJECT_UNKNOWN', rule_key,
                '%s: object_type %r 未注册' % (prefix, object_type)))

        target = rule.get('target')
        if not isinstance(target, dict) or \
                not str(target.get('connection') or '').strip():
            errors.append(DeclarationError(
                'INT_CONNECTION_MISSING', rule_key,
                '%s: target.connection 必填（URL / 密钥只存在于连接元数据）'
                % prefix))

        payload = rule.get('payload') or {}
        mapping = payload.get('map') if isinstance(payload, dict) else None
        if not isinstance(mapping, dict) or not mapping:
            errors.append(DeclarationError(
                'INT_PAYLOAD_MAP_INVALID', rule_key,
                '%s: payload.map 必须是非空 {目标键: 源路径}' % prefix))
            mapping = {}
        object_fields = (_field_names(known[object_type])
                         if object_type in known else set())
        for target_key, source_path in sorted(mapping.items()):
            key = str(target_key or '').strip()
            path = str(source_path if isinstance(source_path, str) else '').strip()
            if not key or not _ROUTE_SOURCE_PATH_RE.match(path):
                errors.append(DeclarationError(
                    'INT_PAYLOAD_MAP_INVALID', rule_key,
                    '%s: payload.map[%r]=%r 只允许 new./old. 字段路径直取，'
                    '禁止函数与表达式' % (prefix, target_key, source_path)))
                continue
            field = path.split('.', 1)[1]
            if object_fields and field not in object_fields:
                errors.append(DeclarationError(
                    'INT_FIELD_UNKNOWN', rule_key,
                    '%s: payload.map[%r] 源字段 %r 不在 %s 字段白名单'
                    % (prefix, key, field, object_type)))

        policy = rule.get('failure_policy') or {}
        then = str(policy.get('then') or '').strip() \
            if isinstance(policy, dict) else ''
        if then not in FAILURE_ACTIONS:
            errors.append(DeclarationError(
                'INT_FAILURE_ACTION_INVALID', rule_key,
                '%s: failure_policy.then %r 不合法（可选 %s）'
                % (prefix, then, sorted(FAILURE_ACTIONS))))
    return errors


def validate_contract_clause_rules(
        target: Optional[List[Any]] = None) -> List[DeclarationError]:
    """合同条款规则无 BO 声明面。

    真源在 ``contract_clause_rules`` 表，由配置发布期
    :mod:`meta.services.rule_config_publish_service` 校验；BO YAML 不承载
    条款规则，故加载期无需校验。
    """
    return []


def validate_decision_table_rules(
        target: Optional[List[Any]] = None) -> List[DeclarationError]:
    """决策表无 BO 声明面（真源 decision_tables / decision_table_entries）。

    编译/发布期由 :mod:`meta.core.decision_table_compiler` 与配置发布服务校验，
    BO YAML 加载期 no-op（占位以满足场景校验器注册完整性）。
    """
    return []


def validate_decision_definition_rules(
        target: Optional[List[Any]] = None) -> List[DeclarationError]:
    """命名决策无 BO 声明面（真源 decision_definitions / decision_dependencies）。

    依赖图与来源由 :mod:`meta.core.decision_runtime` 与发布期校验，
    BO YAML 加载期 no-op。
    """
    return []


# ── 场景维度校验调度（F-4） ────────────────────────────────────────────────

#: 场景 → 声明校验器。新增场景必须在此登记；`validate_all` 只按本表调度，
#: 同一校验器被多个场景引用时只执行一次（避免重复报错）。
SCENARIO_VALIDATORS: Dict[
    str, Tuple[Callable[..., List[DeclarationError]], ...]] = {
    'default': (validate_rule_actions,),
    'control_parameter': (validate_rule_actions,),
    'line_type': (validate_rule_actions,),
    'approval': (validate_approval,),
    'state_transition': (validate_state_machines,),
    'doc_flow': (validate_doc_flow_rules,),
    'sourcing': (validate_rule_actions,),
    'notification': (validate_notification_rules,),
    # instrumented=False 也需要声明校验：载体已存在，只是尚未接 trace。
    'integration_route': (validate_integration_route_rules,),
    # 条款规则真源在 DB 表，BO YAML 无声明，no-op 仅满足注册完整性。
    'contract_clause': (validate_contract_clause_rules,),
    # 决策表 / 命名决策真源在 DB 表（M4/M5），BO YAML 无声明面。
    'decision_table': (validate_decision_table_rules,),
    'decision_definition': (validate_decision_definition_rules,),
}


def _missing_scenario_validators() -> Tuple[str, ...]:
    return tuple(
        spec.scenario for spec in SCENARIOS
        if (spec.instrumented or spec.configurable)
        and spec.scenario not in SCENARIO_VALIDATORS)


_MISSING_SCENARIO_VALIDATORS = _missing_scenario_validators()
if _MISSING_SCENARIO_VALIDATORS:
    raise RuntimeError(
        '场景缺少声明校验器: %s' % list(_MISSING_SCENARIO_VALIDATORS))


def _invoke_scenario_validator(
        validator: Callable[..., List[DeclarationError]],
        target: Optional[List[Any]],
        doc_flow_rules: Optional[Iterable[Dict[str, Any]]],
        integration_routes: Optional[Iterable[Dict[str, Any]]]
) -> List[DeclarationError]:
    if validator is validate_doc_flow_rules:
        if doc_flow_rules is None:
            return []
        return validator(doc_flow_rules, target)
    if validator is validate_integration_route_rules:
        if integration_routes is None:
            return []
        return validator(integration_routes, target)
    return validator(target)


def validate_all(
        objects: Optional[Iterable[Any]] = None,
        doc_flow_rules: Optional[Iterable[Dict[str, Any]]] = None,
        integration_routes: Optional[Iterable[Dict[str, Any]]] = None
) -> List[DeclarationError]:
    """按场景注册表聚合全部声明校验（F-4）。"""
    target = list(objects) if objects is not None else None
    errors: List[DeclarationError] = []
    invoked: List[Callable[..., List[DeclarationError]]] = []
    for spec in SCENARIOS:
        for validator in SCENARIO_VALIDATORS.get(spec.scenario, ()):
            if validator in invoked:
                continue
            invoked.append(validator)
            errors.extend(_invoke_scenario_validator(
                validator, target, doc_flow_rules, integration_routes))
    # 非场景维度的横向校验（对象声明本身，与规则场景无关）
    errors.extend(validate_numbering(target))
    errors.extend(validate_hit_policies(target))
    errors.extend(validate_rule_lifecycle(target))
    errors.extend(validate_combine_modes(target))
    errors.extend(validate_constraint_keys(target))
    errors.extend(validate_anchor_policies(target))
    errors.extend(validate_quantity_limits(target))
    # [DTBO-17 D1 2026-12-26] DEFAULT 规则 triggers 白名单：无挂载点的
    # 触发时机（如 after_save）加载期报错，不静默忽略（触发陷阱防线）。
    errors.extend(validate_default_rule_triggers(target))
    # [DTBO-17 D2 2026-12-26] DEFAULT 规则 source_type 白名单 + pseudo
    # 变量白名单：未知取值来源/伪变量加载期报错（防「写了不生效」）。
    errors.extend(validate_default_rule_sources(target))
    # [Rule Model M6a-3 2026-11-10] 传入对象字段表：度量的 inputs 必须
    # 是「已声明度量」或「该对象字段」，加载期即可拦下拼写错误。
    known_fields = {
        str(getattr(obj, 'id', '') or ''): _field_names(obj)
        for obj in (target if target is not None else _objects())
    }
    # [Rule Model M7-1 2026-11-12] 单文件加载时只校验本次对象作用域的度量：
    # 度量注册表是全局的，全表校验会把其他文件已注册的度量误报为本文件问题。
    scopes = None if target is None else set(known_fields)
    errors.extend(validate_metric_definitions(known_fields=known_fields,
                                              scopes=scopes))
    return errors
