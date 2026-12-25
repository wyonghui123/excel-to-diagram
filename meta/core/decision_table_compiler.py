# -*- coding: utf-8 -*-
"""决策表编译器（spec-rule-model-evolution §9.4 / FR-005 / M4）。

纯逻辑模块：不查库、不写库、无副作用。
职责：
  - 校验决策表头/行（规范 AST + typed output + 封闭词表 + unique 重叠）；
  - 按固定行序 ``seq ASC, id ASC`` 编译为内存行集；
  - 求值复用 :func:`meta.core.rule_predicate.evaluate`，
    选择复用 :func:`meta.core.rule_hit_policy.select`；
  - 输出按 ``decision_type`` 构造现有 typed decision（validation/default/integration_route）。

不新建执行引擎、不执行副作用；处置动作仍由调用方 / RuleDispatcher 负责。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from meta.core.models import registry
from meta.core.rule_action_matrix import (
    BLOCK,
    WARN_ACK,
    allowed_actions,
)
from meta.core.rule_decisions import (
    DECISION_TABLE_DECISION_TYPES,
    DECISION_TABLE_OUTPUT_SEVERITIES,
    DECISION_TYPES,
    DecisionError,
    DefaultDecision,
    IntegrationRouteDecision,
    RouteTarget,
    ValidationDecision,
    ValidationFinding,
)
from meta.core.rule_hit_policy import (
    HIT_POLICIES,
    RULE_OVERLAP,
    RULE_OVERLAP_ALLOWLIST_INVALID,
    RULE_OVERLAP_CONFLICT,
    RULE_OVERLAP_UNKNOWN,
    RULE_OVERLAP_WAIVED,
    RULE_OVERLAP_WAIVER_EXPIRED,
    normalize_hit_policy,
    resolve_overlap_mode,
    select,
)
from meta.core.rule_overlap_allowlist import (
    OverlapAllowlistError,
    allowlist_verdict,
    decision_table_pair_key,
    load_overlap_allowlist,
)
from meta.core.rule_overlap_check import (
    LEVEL_EXACT,
    LEVEL_SUSPECT,
    LEVEL_UNKNOWN,
    analyze_overlap,
)
from meta.core.rule_predicate import (
    evaluate,
    normalize_condition,
    validate_condition,
)

#: 兼容别名：词表 owner 见 rule_decisions.DECISION_TABLE_DECISION_TYPES
MVP_DECISION_TYPES: Tuple[str, ...] = DECISION_TABLE_DECISION_TYPES

#: validation 输出允许的处置动作：动作矩阵 validation 允许集合 ∩ {block, warn_ack}
VALIDATION_DISPOSITIONS: Tuple[str, ...] = tuple(sorted(
    allowed_actions('validation') & {BLOCK, WARN_ACK}))

#: 行序唯一声明（与 rule_hit_policy.ORDER_BY 分离；不新增 order_by 词表）
ROW_ORDER: Tuple[str, ...] = ('seq ASC', 'id ASC')
ROW_ORDER_SQL = ', '.join(ROW_ORDER)
ROW_ORDER_PY = tuple(
    (item.split()[0], item.split()[1]) for item in ROW_ORDER)

_DT_DRAFT = 'draft'
_DT_ACTIVE = 'active'
_DT_INACTIVE = 'inactive'
VALID_TABLE_STATUSES = (_DT_DRAFT, _DT_ACTIVE, _DT_INACTIVE)
SLUG_RE = re.compile(r'^[a-z][a-z0-9_]*$')
VALIDATION_OUTPUT_SEVERITIES: Tuple[str, ...] = DECISION_TABLE_OUTPUT_SEVERITIES

_SYSTEM_FIELDS = frozenset({
    'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
    'tenant_id', 'uid', 'version', 'deleted_at',
})

_TABLE_CACHE: Dict[str, Dict[str, Any]] = {}


class DecisionTableError(ValueError):
    """决策表编译 / 校验 / 求值错误。"""

    def __init__(self, message: str, *, code: str = 'DECISION_TABLE_INVALID',
                 errors: Optional[Iterable[str]] = None):
        self.code = code
        self.errors = list(errors or [message])
        super().__init__(message)


class DecisionTableCompileError(DecisionTableError):
    """决策表校验失败（错误含 table_code + entry_seq）。"""


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ('', '0', 'false', 'no', 'off')
    return bool(value)


def canonical_json(value: Any) -> str:
    """规范 JSON：sort_keys + 紧凑分隔符，供审计 diff 与试算比较。"""
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), default=str)


def parse_json_field(value: Any) -> Any:
    """把 JSON 列解析为 Python 对象；已是 dict/list 则原样返回。"""
    if isinstance(value, (dict, list, tuple)):
        return value
    if value is None or str(value).strip() == '':
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValueError('非法 JSON: %s' % exc) from exc
    return value


def allowed_fields_for_object(
        object_id: Any,
        *,
        custom_fields: Optional[Iterable[Any]] = None,
) -> Optional[Set[str]]:
    """从事实目录派生对象可引用事实（字段/系统字段/派生度量/自定义字段）。"""
    object_id = str(object_id or '').strip()
    if not object_id:
        return None
    meta_object = registry.get(object_id)
    if meta_object is None:
        return None
    try:
        from meta.core.rule_fact_catalog import object_facts
        catalog = object_facts(object_id, custom_fields=custom_fields)
        if catalog is not None:
            return {item['field_id'] for item in catalog.get('facts') or []}
    except Exception:  # noqa: BLE001 - 目录不可用时退回字段集合
        pass
    fields: Set[str] = set(_SYSTEM_FIELDS)
    for field in (getattr(meta_object, 'fields', None) or []):
        for key in ('id', 'db_column'):
            value = getattr(field, key, None)
            if value:
                fields.add(str(value))
    return fields


def _writable_fields_for_object(object_id: Any) -> Optional[Set[str]]:
    """对象可写默认字段集合（存储态自有字段，排除计算/虚拟/系统只读字段）。"""
    object_id = str(object_id or '').strip()
    if not object_id:
        return None
    meta_object = registry.get(object_id)
    if meta_object is None:
        return None
    result: Set[str] = set()
    for field in (getattr(meta_object, 'fields', None) or []):
        if getattr(field, 'computed', False):
            continue
        storage = getattr(field, 'storage', None)
        storage_value = getattr(storage, 'value', storage)
        if storage_value not in (None, 'stored'):
            continue
        source = getattr(field, 'source', None)
        source_value = getattr(source, 'value', source)
        if source_value not in (None, 'own'):
            continue
        for key in ('id', 'db_column'):
            value = getattr(field, key, None)
            if value:
                result.add(str(value))
    result -= {
        'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
        'deleted_at', 'version', 'tenant_id',
    }
    return result


def _parse_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace('T', ' ')
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _effective_ok(row: Any, now: Optional[date]) -> bool:
    if now is None:
        return True
    start = _parse_date(_get(row, 'effective_from'))
    end = _parse_date(_get(row, 'effective_to'))
    if start is not None and now < start:
        return False
    if end is not None and now > end:
        return False
    return True


def _within_effective(row: Any, now: Any) -> bool:
    current = _parse_date(now) if now is not None else None
    if now is not None and current is None and not isinstance(now, datetime):
        return True
    if isinstance(now, datetime):
        current = now.date()
    return _effective_ok(row, current)


def _collect_field_refs(node: Any, refs: Set[str]) -> None:
    if isinstance(node, Mapping):
        children = node.get('children')
        if children is None:
            children = node.get('conditions')
        if isinstance(children, (list, tuple)):
            for child in children:
                _collect_field_refs(child, refs)
            return
        field_id = node.get('field_id', node.get('field'))
        if field_id:
            refs.add(str(field_id))
    elif isinstance(node, (list, tuple)):
        for child in node:
            _collect_field_refs(child, refs)


def _validate_output(decision_type: str, output: Any, *,
                     allowed_fields: Optional[Set[str]],
                     writable_fields: Optional[Set[str]] = None,
                     entry_key: str) -> List[str]:
    errors: List[str] = []
    if not isinstance(output, Mapping):
        return ['output_json 必须是 JSON 对象']
    if decision_type == 'validation':
        severity = str(output.get('severity') or '').strip().lower()
        if severity not in VALIDATION_OUTPUT_SEVERITIES:
            errors.append(
                'validation.severity 必须是 %s 之一，收到 %r'
                % ('/'.join(VALIDATION_OUTPUT_SEVERITIES), output.get('severity')))
        disposition = output.get('disposition')
        if disposition is not None:
            disposition = str(disposition).strip()
            if disposition not in VALIDATION_DISPOSITIONS:
                errors.append(
                    'validation.disposition 仅允许 %s，收到 %r'
                    % ('/'.join(VALIDATION_DISPOSITIONS), disposition))
        message = output.get('message')
        if not isinstance(message, str) or not message.strip():
            errors.append('validation.message 不能为空')
        field_id = output.get('field')
        if field_id:
            if allowed_fields is not None and str(field_id) not in allowed_fields:
                errors.append('validation.field %r 不在对象字段白名单' % field_id)
        explain = output.get('explain')
        if explain is not None and not isinstance(explain, (list, tuple)):
            errors.append('validation.explain 必须是数组')
        elif explain and any(not isinstance(item, Mapping)
                             for item in explain):
            errors.append('validation.explain 元素必须是对象')
        try:
            finding = ValidationFinding(
                code=str(output.get('code') or entry_key),
                severity=severity,
                message=str(message or ''),
                field=str(field_id or ''),
                explain=tuple(explain or ()),
            )
            ValidationDecision((finding,))
        except (DecisionError, ValueError, TypeError) as exc:
            errors.append('validation 输出无法构造 typed decision: %s' % exc)
    elif decision_type == 'default':
        fields = output.get('fields')
        if not isinstance(fields, Mapping) or not fields:
            errors.append('default.fields 必须是非空对象 {field: value}')
        else:
            writable = (writable_fields if writable_fields is not None
                        else allowed_fields)
            for field_id, value in fields.items():
                key = str(field_id or '').strip()
                if not key:
                    errors.append('default.fields 包含空字段名')
                    continue
                if writable is not None and key not in writable:
                    errors.append(
                        'default.fields 字段 %r 不在对象可写字段白名单' % key)
                try:
                    DefaultDecision(field=key, value=value,
                                    source_rule=entry_key)
                except (DecisionError, ValueError, TypeError) as exc:
                    errors.append('default 输出无法构造 typed decision: %s' % exc)
    elif decision_type == 'integration_route':
        allowed_keys = {
            'decision', 'rule_key', 'targets', 'payload_keys',
            'failure_action', 'explain', 'idempotency',
        }
        unknown = sorted(set(output) - allowed_keys)
        if unknown:
            errors.append('integration_route 输出含未知字段: %s' % unknown)
        targets = output.get('targets') or []
        route_targets = []
        if not isinstance(targets, (list, tuple)):
            errors.append('integration_route.targets 必须是数组')
        else:
            for item in targets:
                if not isinstance(item, Mapping):
                    errors.append('integration_route.targets 元素必须是对象')
                    continue
                try:
                    route_targets.append(RouteTarget(
                        connection=item.get('connection'),
                        endpoint=item.get('endpoint') or '',
                        method=item.get('method') or 'POST',
                    ))
                except DecisionError as exc:
                    errors.append('integration_route.target 非法: %s' % exc)
        explain = output.get('explain')
        if explain is not None and not isinstance(explain, (list, tuple)):
            errors.append('integration_route.explain 必须是数组')
        elif explain and any(not isinstance(item, Mapping)
                             for item in explain):
            errors.append('integration_route.explain 元素必须是对象')
        try:
            IntegrationRouteDecision(
                decision=str(output.get('decision') or ''),
                rule_key=str(output.get('rule_key') or entry_key),
                targets=tuple(route_targets),
                payload_keys=tuple(output.get('payload_keys') or ()),
                failure_action=output.get('failure_action') or '',
                explain=tuple(explain or ()),
                idempotency=output.get('idempotency'),
            )
        except (DecisionError, ValueError, TypeError) as exc:
            errors.append('integration_route 输出无法构造 typed decision: %s' % exc)
    else:
        errors.append('不支持的决策类型 %r（MVP: %s）'
                      % (decision_type, list(MVP_DECISION_TYPES)))
    return errors


def _normalize_entry(entry: Any, *, table_code: str,
                     allowed_fields: Optional[Set[str]],
                     writable_fields: Optional[Set[str]] = None,
                     decision_type: str,
                     index: int) -> Tuple[Dict[str, Any], List[str]]:
    errors: List[str] = []
    if not isinstance(entry, Mapping):
        return {}, ['[table_code=%s entry_seq=#%d] 行必须是对象' % (table_code, index)]
    seq = entry.get('seq')
    try:
        seq_int = int(seq) if seq not in (None, '') else index + 1
    except (TypeError, ValueError):
        seq_int = index + 1
        errors.append('[table_code=%s entry_seq=%r] seq 必须为整数'
                      % (table_code, seq))
    if seq_int < 1:
        errors.append('[table_code=%s entry_seq=%s] seq 必须 >= 1'
                      % (table_code, seq_int))
    entry_key = '%s#%s' % (table_code, seq_int)
    prefix = '[table_code=%s entry_seq=%s] ' % (table_code, seq_int)

    raw_condition = entry.get('condition_json')
    if 'condition_json' not in entry and 'condition' in entry:
        raw_condition = entry.get('condition')
    normalized_condition = None
    condition_text = 'null'
    if raw_condition in (None, '') or (
            isinstance(raw_condition, str) and not raw_condition.strip()):
        errors.append(prefix + 'condition_json 不能为空')
    else:
        try:
            parsed_condition = parse_json_field(raw_condition)
            if parsed_condition is None:
                errors.append(prefix + 'condition_json 不能为 null')
            normalized_condition = normalize_condition(parsed_condition)
            condition_errors = validate_condition(
                normalized_condition,
                allowed_fields=allowed_fields if allowed_fields is not None else None)
            for item in condition_errors:
                errors.append('%s[%s] %s' % (
                    prefix, item.get('code', ''), item.get('message', '')))
        except ValueError as exc:
            errors.append('%scondition_json 非法: %s' % (prefix, exc))
        try:
            condition_text = canonical_json(normalized_condition)
        except (TypeError, ValueError):
            condition_text = 'null'

    raw_output = entry.get('output_json')
    if 'output_json' not in entry and 'output' in entry:
        raw_output = entry.get('output')
    parsed_output: Any = None
    output_text = 'null'
    if raw_output in (None, '') or (
            isinstance(raw_output, str) and not raw_output.strip()):
        errors.append(prefix + 'output_json 不能为空')
    else:
        try:
            parsed_output = parse_json_field(raw_output)
        except ValueError as exc:
            errors.append('%soutput_json 非法 JSON: %s' % (prefix, exc))
        if parsed_output is not None:
            for message in _validate_output(
                    decision_type, parsed_output,
                    allowed_fields=allowed_fields,
                    writable_fields=writable_fields,
                    entry_key=entry_key):
                errors.append(prefix + message)
            output_text = canonical_json(parsed_output)

    effective_from = _get(entry, 'effective_from')
    effective_to = _get(entry, 'effective_to')
    start, end = _parse_date(effective_from), _parse_date(effective_to)
    if start and end and start > end:
        errors.append(prefix + 'effective_from 不能晚于 effective_to')

    normalized = {
        'id': _get(entry, 'id'),
        'seq': seq_int,
        'is_enabled': _as_bool(_get(entry, 'is_enabled', entry.get('enabled')), True),
        'condition': normalized_condition,
        'condition_json': condition_text,
        'output': parsed_output,
        'output_json': output_text,
        'effective_from': str(effective_from) if effective_from else None,
        'effective_to': str(effective_to) if effective_to else None,
    }
    return normalized, errors


def validate_table(table: Any, entries: Sequence[Any], *,
                   allowed_fields: Optional[Iterable[str]] = None,
                   custom_fields: Optional[Iterable[Any]] = None,
                   strict: bool = False,
                   overlap_mode: Optional[str] = None,
                   allowlist: Optional[Mapping[str, Mapping[str, Any]]] = None,
                   ) -> Dict[str, List[str]]:
    """校验决策表头与行，返回 ``{'errors': [...], 'warnings': [...]}``。

    [spec-rule-model §13.4 / M7a] ``unique`` 分级：
    - exact → ``RULE_OVERLAP`` ERROR；
    - suspect → 默认 ``RULE_OVERLAP_CONFLICT`` ERROR（有效 allowlist 可豁免）；
    - unknown → 默认 WARNING，strict 模式升级 ERROR；
    - allowlist 过期/非法必须显式报错，不静默忽略。
    """
    effective_mode = resolve_overlap_mode(
        strict=strict, domain='decision_table', explicit=overlap_mode)
    errors: List[str] = []
    warnings: List[str] = []
    table_code = str(_get(table, 'code') or '').strip() or '<unknown>'
    prefix = '[table_code=%s] ' % table_code

    if not table_code or table_code == '<unknown>' or not SLUG_RE.match(table_code):
        errors.append(prefix + 'code 必须是小写 slug（^[a-z][a-z0-9_]*$）')
    if not str(_get(table, 'name') or '').strip():
        errors.append(prefix + 'name 不能为空')
    object_id = str(_get(table, 'object_id') or '').strip()
    if not object_id:
        errors.append(prefix + 'object_id 不能为空')
    facts: Optional[Set[str]] = None
    if allowed_fields is not None:
        facts = set(str(item) for item in allowed_fields)
    elif object_id:
        facts = allowed_fields_for_object(
            object_id, custom_fields=custom_fields)
        if facts is None:
            errors.append(prefix + 'object_id 引用的对象不存在: %s' % object_id)
    writable_fields = None
    if object_id and allowed_fields is None:
        writable_fields = _writable_fields_for_object(object_id)

    decision_type = str(_get(table, 'decision_type') or '').strip()
    if decision_type not in MVP_DECISION_TYPES:
        errors.append(
            prefix + 'decision_type 必须是 %s 之一，收到 %r'
            % ('/'.join(MVP_DECISION_TYPES), decision_type))
    raw_hit_policy = _get(table, 'hit_policy')
    hit_policy = normalize_hit_policy(raw_hit_policy)
    if hit_policy not in HIT_POLICIES:
        errors.append(prefix + 'hit_policy %r 不在封闭词表 %s'
                      % (raw_hit_policy, list(HIT_POLICIES)))
    status = str(_get(table, 'status') or 'draft').strip().lower()
    if status not in VALID_TABLE_STATUSES:
        errors.append(prefix + 'status 必须是 %s 之一'
                      % '/'.join(VALID_TABLE_STATUSES))
    start = _parse_date(_get(table, 'effective_from'))
    end = _parse_date(_get(table, 'effective_to'))
    if start and end and start > end:
        errors.append(prefix + 'effective_from 不能晚于 effective_to')

    normalized_entries: List[Dict[str, Any]] = []
    seen_seqs = set()
    for index, entry in enumerate(list(entries or [])):
        normalized, entry_errors = _normalize_entry(
            entry, table_code=table_code, allowed_fields=facts,
            writable_fields=writable_fields,
            decision_type=decision_type, index=index)
        errors.extend(entry_errors)
        if normalized:
            if normalized['seq'] in seen_seqs:
                errors.append(
                    '[table_code=%s entry_seq=%s] seq 重复'
                    % (table_code, normalized['seq']))
            seen_seqs.add(normalized['seq'])
            normalized_entries.append(normalized)

    # unique 重叠检查复用 rule_overlap_check（不复制区间/枚举逻辑）
    if hit_policy == 'unique' and decision_type in MVP_DECISION_TYPES:
        active_entries = [item for item in normalized_entries
                          if item.get('is_enabled', True)]
        if allowlist is None:
            try:
                allowlist = load_overlap_allowlist()
            except OverlapAllowlistError as exc:
                errors.append(
                    prefix + '[%s] overlap allowlist 非法: %s'
                    % (RULE_OVERLAP_ALLOWLIST_INVALID, exc))
                allowlist = {}
        for index, left in enumerate(active_entries):
            for right in active_entries[index + 1:]:
                result = analyze_overlap(
                    {'condition': left['condition'],
                     'effective_from': left.get('effective_from'),
                     'effective_to': left.get('effective_to')},
                    {'condition': right['condition'],
                     'effective_from': right.get('effective_from'),
                     'effective_to': right.get('effective_to')},
                )
                seq_prefix = (
                    '[table_code=%s entry_seq=%s,%s] '
                    % (table_code, left['seq'], right['seq']))
                if result.level == LEVEL_EXACT:
                    errors.append(
                        seq_prefix + '[%s] unique 行条件完全重叠: %s'
                        % (RULE_OVERLAP, result.reason))
                    continue
                if result.level not in (LEVEL_SUSPECT, LEVEL_UNKNOWN):
                    continue
                pair_key = decision_table_pair_key(
                    table_code, left['seq'], right['seq'])
                verdict = allowlist_verdict(pair_key, result.level, allowlist)
                status = verdict.get('status')
                if status == 'waived':
                    entry = verdict.get('entry') or {}
                    warnings.append(
                        seq_prefix + '[%s] unique 行%s重叠已豁免至 %s'
                        '（owner=%s，reason=%s）'
                        % (RULE_OVERLAP_WAIVED, result.level,
                           entry.get('expires_on'), entry.get('owner'),
                           entry.get('reason')))
                    continue
                if status == 'expired':
                    entry = verdict.get('entry') or {}
                    errors.append(
                        seq_prefix + '[%s] unique 行%s重叠豁免已过期'
                        '（expires_on=%s，owner=%s）：%s'
                        % (RULE_OVERLAP_WAIVER_EXPIRED, result.level,
                           entry.get('expires_on'), entry.get('owner'),
                           entry.get('reason')))
                    continue
                if result.level == LEVEL_SUSPECT:
                    errors.append(
                        seq_prefix + '[%s] unique 行语义重叠(suspect): %s'
                        % (RULE_OVERLAP_CONFLICT, result.reason))
                else:
                    message = (
                        seq_prefix + '[%s] unique 行无法判定重叠(unknown): %s'
                        % (RULE_OVERLAP_UNKNOWN, result.reason))
                    if effective_mode == 'strict':
                        errors.append(message)
                    else:
                        warnings.append(message)

    if not normalized_entries:
        warnings.append(prefix + '决策表没有行')
    return {'errors': errors, 'warnings': warnings}


def _sort_entries(entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def _int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
    return sorted(
        entries,
        key=lambda item: (int(item.get('seq') or 0), _int(item.get('id'))))


def compile_table(table: Any, entries: Sequence[Any], *,
                  allowed_fields: Optional[Iterable[str]] = None,
                  custom_fields: Optional[Iterable[Any]] = None,
                  strict: bool = False,
                  overlap_mode: Optional[str] = None,
                  allowlist: Optional[Mapping[str, Mapping[str, Any]]] = None,
                  ) -> Dict[str, Any]:
    """校验并编译决策表为只读内存模型；失败抛 ``DecisionTableCompileError``。"""
    report = validate_table(
        table, entries, allowed_fields=allowed_fields,
        custom_fields=custom_fields, strict=strict,
        overlap_mode=overlap_mode, allowlist=allowlist)
    if report['errors']:
        raise DecisionTableCompileError(
            report['errors'][0], code='DECISION_TABLE_INVALID',
            errors=report['errors'])
    table_code = str(_get(table, 'code') or '').strip()
    facts: Optional[Set[str]] = None
    if allowed_fields is not None:
        facts = set(str(item) for item in allowed_fields)
    else:
        facts = allowed_fields_for_object(
            _get(table, 'object_id'), custom_fields=custom_fields)
    decision_type = str(_get(table, 'decision_type') or '').strip()
    writable_fields = None
    if allowed_fields is None:
        writable_fields = _writable_fields_for_object(_get(table, 'object_id'))
    normalized_entries: List[Dict[str, Any]] = []
    refs: Set[str] = set()
    for index, entry in enumerate(list(entries or [])):
        normalized, _ = _normalize_entry(
            entry, table_code=table_code, allowed_fields=facts,
            writable_fields=writable_fields,
            decision_type=decision_type, index=index)
        normalized['is_enabled'] = bool(normalized.get('is_enabled', True))
        _collect_field_refs(normalized.get('condition'), refs)
        normalized_entries.append(normalized)
    ordered = _sort_entries(normalized_entries)
    header = {
        'id': _get(table, 'id'),
        'code': table_code,
        'name': str(_get(table, 'name') or '').strip(),
        'object_id': str(_get(table, 'object_id') or '').strip(),
        'decision_type': decision_type,
        'hit_policy': normalize_hit_policy(_get(table, 'hit_policy')),
        'status': str(_get(table, 'status') or 'draft').strip().lower(),
        'version': str(_get(table, 'version') or ''),
        'effective_from': _get(table, 'effective_from'),
        'effective_to': _get(table, 'effective_to'),
        'description': _get(table, 'description') or '',
    }
    return {
        'table': header,
        'entries': ordered,
        'warnings': list(report['warnings']),
        'field_references': sorted(refs),
        'source_version': header['version'] or table_code,
    }


def row_order_sig(entries: Sequence[Mapping[str, Any]]) -> List[Tuple[int, int]]:
    return [(int(item.get('seq') or 0), int(item.get('id') or 0))
            for item in entries]


def _build_typed_decisions(header: Mapping[str, Any],
                           selected: Sequence[Mapping[str, Any]]
                           ) -> Tuple[List[Any], Dict[str, Any]]:
    decision_type = header.get('decision_type')
    table_code = header.get('code') or ''
    decisions: List[Any] = []
    fields_merged: Dict[str, Any] = {}
    findings: List[Dict[str, Any]] = []
    targets_merged: List[Dict[str, Any]] = []
    payload_keys: List[str] = []
    failure_action = ''
    idempotency = None

    for entry in selected:
        output = entry.get('output') or {}
        entry_key = '%s#%s' % (table_code, entry.get('seq'))
        explain = tuple(entry.get('explain') or ())
        if decision_type == 'validation':
            finding = ValidationFinding(
                code=str(output.get('code') or entry_key),
                severity=str(output.get('severity') or 'error'),
                message=str(output.get('message') or entry_key),
                field=str(output.get('field') or ''),
                explain=explain,
            )
            decision = ValidationDecision((finding,))
            decisions.append(decision)
            findings.append(finding.as_dict())
        elif decision_type == 'default':
            fields = output.get('fields') or {}
            for field_id in sorted(fields.keys()):
                decision = DefaultDecision(
                    field=str(field_id), value=fields[field_id],
                    source_rule=entry_key)
                decisions.append(decision)
                fields_merged[str(field_id)] = fields[field_id]
        elif decision_type == 'integration_route':
            route_targets = tuple(
                RouteTarget(
                    connection=item.get('connection'),
                    endpoint=item.get('endpoint') or '',
                    method=item.get('method') or 'POST',
                )
                for item in (output.get('targets') or [])
                if isinstance(item, Mapping)
            )
            decision = IntegrationRouteDecision(
                decision=str(output.get('decision') or 'route'),
                rule_key=str(output.get('rule_key') or entry_key),
                targets=route_targets,
                payload_keys=tuple(output.get('payload_keys') or ()),
                failure_action=output.get('failure_action') or '',
                explain=explain,
                idempotency=output.get('idempotency'),
            )
            decisions.append(decision)
            for target in route_targets:
                targets_merged.append(target.as_dict())
            for key in decision.payload_keys:
                if key not in payload_keys:
                    payload_keys.append(key)
            failure_action = decision.failure_action or failure_action
            idempotency = decision.idempotency or idempotency

    if decision_type == 'validation':
        word = ('blocked'
                if any(item.get('severity') == 'error' for item in findings)
                else 'passed')
    elif decision_type == 'default':
        word = 'applied' if decisions else 'not_matched'
    else:
        word = decisions[0].decision if decisions else 'not_matched'

    final = {
        'table_code': table_code,
        'decision_type': decision_type,
        'matched': bool(selected),
        'fields': fields_merged,
        'findings': findings,
        'targets': targets_merged,
        'payload_keys': payload_keys,
        'failure_action': failure_action,
        'idempotency': idempotency,
    }
    return decisions, {'decision': word, 'final': final}


def evaluate_table(compiled: Mapping[str, Any], record: Mapping[str, Any], *,
                   context: Any = None,
                   now: Any = None) -> Dict[str, Any]:
    """按编译模型求值：候选行 → 命中行 → 选择行 → typed decision。"""
    header = compiled.get('table') or {}
    entries = compiled.get('entries') or []
    table_code = header.get('code') or ''
    decision_type = header.get('decision_type') or ''
    hit_policy = header.get('hit_policy') or 'first'
    candidates: List[Dict[str, Any]] = []

    if now is not None and not _within_effective(header, now):
        return {
            'table_code': table_code,
            'decision_type': decision_type,
            'hit_policy': hit_policy,
            'candidates': [],
            'hit_entries': [],
            'selected': [],
            'decisions': [],
            'decision': 'not_matched',
            'final': {
                'table_code': table_code, 'decision_type': decision_type,
                'matched': False, 'fields': {}, 'findings': [],
                'targets': [], 'payload_keys': [], 'failure_action': '',
                'idempotency': None,
            },
            'explain': [],
            'unmatched_reason': 'table_not_effective',
        }

    enabled_count = 0
    for entry in entries:
        if not entry.get('is_enabled', True):
            candidates.append({
                'entry_id': entry.get('id'), 'seq': entry.get('seq'),
                'hit': False, 'skipped': True, 'skip_reason': 'disabled',
                'condition_json': entry.get('condition_json'),
                'output_json': entry.get('output_json'),
                'explain': [],
            })
            continue
        if now is not None and not _within_effective(entry, now):
            candidates.append({
                'entry_id': entry.get('id'), 'seq': entry.get('seq'),
                'hit': False, 'skipped': True, 'skip_reason': 'outside_effective',
                'condition_json': entry.get('condition_json'),
                'output_json': entry.get('output_json'),
                'explain': [],
            })
            continue
        enabled_count += 1
        result = evaluate(record, entry.get('condition'), context=context)
        candidates.append({
            'entry_id': entry.get('id'),
            'seq': entry.get('seq'),
            'hit': bool(result.passed),
            'skipped': False,
            'condition_json': entry.get('condition_json'),
            'output_json': entry.get('output_json'),
            'explain': list(result.explain),
        })

    hits = [item for item in candidates if item.get('hit')]
    # 按固定行序（候选已按 seq ASC, id ASC 遍历，保持同序）
    hit_lookup = {
        (candidate.get('entry_id'), candidate.get('seq')): candidate
        for candidate in hits
    }
    ordered_hits = []
    for entry in entries:
        key = (entry.get('id'), entry.get('seq'))
        candidate = hit_lookup.get(key)
        if candidate is None:
            continue
        matched_entry = dict(entry)
        matched_entry['explain'] = candidate.get('explain') or []
        ordered_hits.append(matched_entry)

    if hit_policy == 'unique':
        if len(ordered_hits) > 1:
            raise DecisionTableError(
                '决策表 %s hit_policy=unique 命中多行（entry_seq=%s）'
                % (table_code, ','.join(
                    str(item.get('seq')) for item in ordered_hits)),
                code='DECISION_TABLE_OVERLAP')
        selected_entries = ordered_hits[:1]
    else:
        selected_entries = select(ordered_hits, hit_policy)

    typed_decisions, summary = _build_typed_decisions(header, selected_entries)
    explain: List[Dict[str, Any]] = []
    for entry in selected_entries:
        explain.extend(entry.get('explain') or [])
    if not selected_entries:
        if enabled_count == 0:
            unmatched = 'no_enabled_entries'
        else:
            unmatched = 'no_entry_matched'
    else:
        unmatched = ''
    return {
        'table_code': table_code,
        'decision_type': decision_type,
        'hit_policy': hit_policy,
        'candidates': candidates,
        'hit_entries': [
            {'entry_id': entry.get('id'), 'seq': entry.get('seq'),
             'condition_json': entry.get('condition_json'),
             'output_json': entry.get('output_json')}
            for entry in ordered_hits
        ],
        'selected': [
            {'entry_id': entry.get('id'), 'seq': entry.get('seq'),
             'condition_json': entry.get('condition_json'),
             'output_json': entry.get('output_json'),
             'output': entry.get('output')}
            for entry in selected_entries
        ],
        'decisions': typed_decisions,
        'decision': summary['decision'],
        'final': summary['final'],
        'explain': explain,
        'unmatched_reason': unmatched,
    }


def serialize_evaluation(result: Mapping[str, Any]) -> Dict[str, Any]:
    """把 evaluate_table 结果转为可 JSON 序列化字典（typed decision → as_dict）。"""
    payload = dict(result)
    decisions = []
    for item in (result.get('decisions') or []):
        decisions.append(item.as_dict() if hasattr(item, 'as_dict') else item)
    payload['decisions'] = decisions
    return payload


def cache_table(code: str, compiled: Dict[str, Any]) -> None:
    _TABLE_CACHE[str(code)] = compiled


def cached_table(code: str) -> Optional[Dict[str, Any]]:
    return _TABLE_CACHE.get(str(code))


def invalidate_decision_table_cache(code: Optional[str] = None) -> None:
    """发布 / 回滚 / 草稿变更后失效编译缓存。"""
    if code is None:
        _TABLE_CACHE.clear()
        return
    _TABLE_CACHE.pop(str(code), None)
    for key in list(_TABLE_CACHE):
        if key.endswith(':' + str(code)):
            _TABLE_CACHE.pop(key, None)
