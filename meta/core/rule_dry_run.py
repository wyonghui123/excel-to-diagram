# -*- coding: utf-8 -*-
"""域规则 dry-run 预演（B20）。

给定「对象 + 动作 + 状态快照」，复用现有运行时引擎预演规则判定，
不落库、不写序列、不投事件：
  - 状态迁移：复用 `state_action.apply_state(..., dry_run=True)`；
  - 字段校验：复用 `record_validations.validate_record`；
  - 删除判定：复用 `ReferenceRestrictChecker.check_counts`（引用计数快照）；
  - 取号：复用 `NumberSequenceEngine.preview`（纯渲染）；
  - 审批触发：复用 `rule_predicate.evaluate_conditions` / `rule_hit_policy.select`；
  - 字段状态策略：复用 `FieldPolicyEngine.is_field_editable`。

所有函数均不访问数据库；缺少必要快照字段时返回明确错误码而非查库。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional

from meta.core.coercion import as_float
from meta.core.declaration_loader import load_declaration
from meta.core.number_sequence_engine import NumberSequenceEngine, NumberSequenceError
from meta.core.record_validations import validate_record
from meta.core.reference_restrict_checker import ReferenceRestrictChecker
from meta.core.rule_hit_policy import DEFAULT_HIT_POLICY, select
from meta.core.rule_customization import masked_context_snapshot
from meta.core.approval_condition import (
    DEFAULT_CONDITION_MODE,
    approval_customization_context,
    approval_effective_time,
    approval_policy_matches,
    approval_policy_sort_key,
    condition_groups_snapshot,
    evaluate_approval_conditions,
    normalize_condition_mode,
)
from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict
from meta.core.yaml_loader import parse_deletion_policy, parse_meta_object

E_DRY_RUN_SNAPSHOT_INCOMPLETE = 'E_DRY_RUN_SNAPSHOT_INCOMPLETE'
E_NUMBERING_NOT_DECLARED = 'E_NUMBERING_NOT_DECLARED'
E_NUMBERING_PREVIEW_FAILED = 'E_NUMBERING_PREVIEW_FAILED'


class _NoDatabaseError(RuntimeError):
    """dry-run 期间任何数据源访问都视为违规（证明无副作用）。"""


class _NoDatabase:
    """禁止访问的数据源替身：被调用即抛错，避免 dry-run 隐式查库。"""

    in_transaction = False

    def execute(self, *args, **kwargs):
        raise _NoDatabaseError('dry-run 不允许访问数据源')

    def query(self, *args, **kwargs):
        raise _NoDatabaseError('dry-run 不允许访问数据源')

    def transaction(self, *args, **kwargs):
        raise _NoDatabaseError('dry-run 不允许访问数据源')

    def commit(self, *args, **kwargs):
        raise _NoDatabaseError('dry-run 不允许访问数据源')


def _meta_object(object_id: str, meta_object=None, declaration=None):
    """离线构造 MetaObject（优先调用方显式传入）。"""
    if meta_object is not None:
        return meta_object
    raw = declaration if declaration is not None else load_declaration(object_id)
    if not raw:
        return None
    return parse_meta_object(raw)


# ----------------------------------------------------------------------
# 状态迁移
# ----------------------------------------------------------------------
def dry_run_transition(object_type: str, action: str,
                       record: Optional[Mapping[str, Any]] = None, *,
                       record_id: Any = 1,
                       reason_code: Optional[str] = None,
                       extra_fields: Optional[Dict[str, Any]] = None,
                       transitions: Optional[Iterable[Any]] = None,
                       declaration: Optional[Dict[str, Any]] = None,
                       status_column: str = 'status',
                       updated_at_column: Optional[str] = 'updated_at',
                       table: Optional[str] = None) -> Dict[str, Any]:
    """预演状态迁移：成功返回下一状态/派生/副作用计划，拒绝返回错误码。"""
    raw = declaration if declaration is not None else (load_declaration(object_type) or {})
    table_name = table or raw.get('table_name') or object_type
    snapshot = dict(record or {})
    try:
        plan = apply_state(
            _NoDatabase(), object_type, table_name, action, record_id,
            extra_fields=extra_fields, reason_code=reason_code,
            status_column=status_column, updated_at_column=updated_at_column,
            dry_run=True, record=snapshot, audit=False,
            transitions=transitions,
        )
    except TransitionConflict as exc:
        return {
            'ok': False, 'allowed': False, 'record_id': record_id,
            'action': action, 'code': getattr(exc, 'code', None),
            'message': str(exc),
            'from_state': getattr(exc, 'from_state', None),
            'to_state': None, 'effects': [], 'determinations': {},
            'extra_fields': {}, 'reason_code': reason_code, 'dry_run': True,
        }
    except _NoDatabaseError as exc:
        return {
            'ok': False, 'allowed': False, 'record_id': record_id,
            'action': action, 'code': E_DRY_RUN_SNAPSHOT_INCOMPLETE,
            'message': str(exc),
            'from_state': snapshot.get(status_column),
            'to_state': None, 'effects': [], 'determinations': {},
            'extra_fields': {}, 'reason_code': reason_code, 'dry_run': True,
        }
    return {
        'ok': True, 'allowed': True, 'record_id': record_id,
        'action': action, 'code': None, 'message': '',
        'from_state': plan.get('from_state'),
        'to_state': plan.get('to_state'),
        'effects': plan.get('effects') or [],
        'determinations': plan.get('determinations') or {},
        'extra_fields': plan.get('extra_fields') or {},
        'reason_code': plan.get('reason_code'),
        'dry_run': True,
    }


# ----------------------------------------------------------------------
# 字段校验
# ----------------------------------------------------------------------
def dry_run_validation(object_id: str, record: Mapping[str, Any], *,
                       mode: str = 'create',
                       meta_object=None,
                       declaration: Optional[Dict[str, Any]] = None,
                       data_source=None) -> Dict[str, Any]:
    """预演声明式字段校验（不修改传入 record）。"""
    meta = _meta_object(object_id, meta_object, declaration)
    if meta is None:
        return {'ok': False, 'valid': False, 'errors': [],
                'code': 'E_DECLARATION_NOT_FOUND', 'message': '对象声明不存在'}
    snapshot = dict(record or {})
    errors = validate_record(meta, snapshot, mode=mode, data_source=data_source)
    return {'ok': True, 'valid': not errors, 'errors': list(errors),
            'mode': mode, 'code': None, 'message': ''}


# ----------------------------------------------------------------------
# 字段状态策略
# ----------------------------------------------------------------------
def dry_run_field_policy(object_id: str, field_id: str, *,
                         state: Optional[str],
                         action: str = 'update',
                         meta_object=None,
                         declaration: Optional[Dict[str, Any]] = None,
                         row: Optional[Mapping[str, Any]] = None,
                         user_context=None) -> Dict[str, Any]:
    """预演字段在给定状态下是否可编辑。"""
    from meta.services.field_policy_engine import FieldPolicyEngine, PolicyContext

    meta = _meta_object(object_id, meta_object, declaration)
    if meta is None:
        return {'ok': False, 'editable': None,
                'code': 'E_DECLARATION_NOT_FOUND', 'message': '对象声明不存在'}
    engine = FieldPolicyEngine(meta, None)
    context = PolicyContext(
        row=dict(row) if row is not None else None,
        state=state, action=action, user_context=user_context,
    )
    editable = bool(engine.is_field_editable(field_id, context))
    return {'ok': True, 'editable': editable, 'field_id': field_id,
            'state': state, 'action': action, 'code': None, 'message': ''}


# ----------------------------------------------------------------------
# 删除判定
# ----------------------------------------------------------------------
def _policy_mode(policy, declaration: Optional[Dict[str, Any]]) -> str:
    raw = (declaration or {}).get('deletion_policy') if isinstance(declaration, dict) else None
    if isinstance(raw, dict) and raw.get('mode'):
        return str(raw.get('mode'))
    if isinstance(policy, dict) and policy.get('mode'):
        return str(policy.get('mode'))
    return 'restrict' if policy else 'none'


def dry_run_deletion(object_id: str, *,
                     references: Optional[Mapping[Any, int]] = None,
                     policy=None,
                     meta_object=None,
                     declaration: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按引用计数快照预演删除判定（不查库）。"""
    raw = declaration if declaration is not None else (load_declaration(object_id) or {})
    resolved = policy
    if resolved is None:
        if meta_object is not None:
            resolved = getattr(meta_object, 'deletion_policy', None)
        elif raw:
            resolved = parse_deletion_policy(raw)
    violations = ReferenceRestrictChecker.check_counts(resolved, dict(references or {}))
    if resolved is None:
        cascade: List[str] = []
    elif isinstance(resolved, dict):
        cascade = list(resolved.get('cascade_delete') or [])
    else:
        cascade = list(getattr(resolved, 'cascade_delete', None) or [])
    return {
        'ok': True, 'deletable': not violations, 'allowed': not violations,
        'blocked_by': violations, 'cascade_delete': cascade,
        'mode': _policy_mode(resolved, raw), 'code': None, 'message': '',
    }


# ----------------------------------------------------------------------
# 取号预演
# ----------------------------------------------------------------------
def dry_run_numbering(object_id: str, *,
                      sequence: Optional[Dict[str, Any]] = None,
                      field_values: Optional[Dict[str, Any]] = None,
                      date_values: Optional[Dict[str, Any]] = None,
                      current_value: Optional[int] = None,
                      declaration: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """预演取号（纯渲染；序列当前值由 `current_value` 快照提供）。"""
    raw = declaration if declaration is not None else (load_declaration(object_id) or {})
    document = raw.get('document') or {}
    numbering: Dict[str, Any] = {}
    if isinstance(raw.get('numbering'), dict):
        numbering.update(raw['numbering'])
    if isinstance(document.get('numbering'), dict):
        numbering.update(document['numbering'])
    seeds_numbering = (raw.get('seeds') or {}).get('numbering')
    if isinstance(seeds_numbering, dict):
        for key, value in seeds_numbering.items():
            numbering.setdefault(key, value)
    if document.get('number_field'):
        numbering.setdefault('no_field', document['number_field'])
    if document.get('business_date_field'):
        numbering.setdefault('date_field', document['business_date_field'])
    config = numbering or None
    if declaration is None:
        try:
            from meta.services.document_number_service import resolve_document_numbering
            resolved = resolve_document_numbering(object_id)
        except Exception:
            resolved = None
        if resolved:
            merged = dict(config or {})
            for key, value in resolved.items():
                if value is None or key == 'id':
                    continue
                if key == 'no_field':
                    merged['no_field'] = value
                else:
                    merged.setdefault(key, value)
            config = merged
    if sequence:
        merged = dict(config or {})
        merged.update(sequence)
        config = merged
    if not config:
        return {'ok': False, 'code': E_NUMBERING_NOT_DECLARED,
                'message': '对象未声明编号规则', 'sample': None, 'dry_run': True}

    start_value = config.get('start_value')
    try:
        start_int = int(start_value) if start_value is not None else 1
    except (TypeError, ValueError):
        start_int = 1
    next_value = start_int if current_value is None else max(
        int(current_value) + 1, start_int)

    try:
        engine = NumberSequenceEngine(data_source=None)
        sample = engine.preview(
            config, field_values=field_values, date_values=date_values,
            current_value=current_value,
        )
    except NumberSequenceError as exc:
        return {'ok': False, 'code': E_NUMBERING_PREVIEW_FAILED,
                'message': str(exc), 'sample': None,
                'pattern': config.get('pattern'), 'dry_run': True}
    return {
        'ok': True, 'code': None, 'message': '', 'sample': sample,
        'pattern': config.get('pattern'),
        'number_field': config.get('no_field') or config.get('number_field'),
        'date_field': config.get('date_field') or '',
        'sequence_code': config.get('code'),
        'next_value': next_value,
        'current_value': current_value,
        'dry_run': True,
    }


# ----------------------------------------------------------------------
# 审批触发预演
# ----------------------------------------------------------------------
def _amount_of(record: Mapping[str, Any], amount_fields) -> float:
    for field in (amount_fields or ()):
        value = as_float(record.get(field))
        if value is not None:
            return value
    return 0.0


def _parse_dt(value: Any) -> Optional[datetime]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _step_in_band(step: Mapping[str, Any], amount: float) -> bool:
    low, high = as_float(step.get('min_amount')), as_float(step.get('max_amount'))
    if low is not None and amount < low:
        return False
    if high is not None and amount > high:
        return False
    return True


def _dry_decision_context(decision_context: Any) -> Any:
    """将命名决策结果快照/DecisionContext 转为谓词 context（零 DB）。"""
    if decision_context is None:
        return None
    from meta.core.decision_runtime import DecisionContext

    if isinstance(decision_context, DecisionContext):
        dc = decision_context
    elif isinstance(decision_context, Mapping):
        dc = DecisionContext()
        for key, value in decision_context.items():
            dc.set(str(key), value)
    else:
        dc = decision_context
    resolver = getattr(dc, 'decision_resolver', None)
    if callable(resolver):
        return {'decision_resolver': resolver}
    from meta.services.document_approval_service import (
        DocumentApprovalResolver,
    )
    return {'decision_resolver':
            DocumentApprovalResolver._decision_resolver(dc)}


def dry_run_approval(object_type: str, record: Mapping[str, Any], *,
                     policies: Optional[Iterable[Mapping[str, Any]]] = None,
                     trigger_action: str = 'submit',
                     now: Optional[datetime] = None,
                     decision_context: Any = None,
                     customization_context: Any = None) -> Dict[str, Any]:
    """按策略快照预演审批是否触发（不查库；不判审批开关参数）。"""
    from meta.core.approval_meta_loader import get_approval_meta

    meta = get_approval_meta(object_type)
    snapshot_time = now or datetime.now()
    customization = approval_customization_context(
        record or {}, injected=customization_context, effective_at=snapshot_time)
    effective_time = approval_effective_time(customization, snapshot_time)
    predicate_context = dict(_dry_decision_context(decision_context) or {})
    predicate_context['customization'] = customization
    raw_amount = _amount_of(record or {}, meta.get('amount_fields') or ())
    base = {
        'ok': True, 'required': False, 'policy_id': None, 'policy_code': None,
        'steps': [], 'amount': raw_amount, 'reason': '', 'code': None,
        'message': '', 'dry_run': True,
        'customization': masked_context_snapshot(customization),
    }
    if not meta.get('table'):
        return dict(base, reason='invalid_object')
    if not policies:
        return dict(base, reason='no_policy_snapshot')

    hits: List[Mapping[str, Any]] = []
    for policy in policies:
        if not isinstance(policy, Mapping):
            continue
        if str(policy.get('status') or 'active') != 'active':
            continue
        if policy.get('scope_bo') != object_type:
            continue
        if str(policy.get('trigger_action') or 'submit') != trigger_action:
            continue
        if not approval_policy_matches(policy, customization):
            continue
        start = _parse_dt(policy.get('effective_from'))
        end = _parse_dt(policy.get('effective_to'))
        if start and effective_time < start:
            continue
        if end and effective_time > end:
            continue
        conditions = list(policy.get('conditions') or [])
        condition_mode = normalize_condition_mode(
            policy.get('condition_mode') or DEFAULT_CONDITION_MODE,
            strict=False)
        if conditions and not evaluate_approval_conditions(
                dict(record or {}), conditions, condition_mode,
                context=predicate_context).passed:
            continue
        hits.append(policy)
    if not hits:
        return dict(base, reason='no_policy')
    hits.sort(key=approval_policy_sort_key, reverse=True)
    policy = select(hits, DEFAULT_HIT_POLICY)[0]
    steps = [dict(step) for step in (policy.get('steps') or [])]
    matched = [step for step in steps if _step_in_band(step, raw_amount)]
    if steps and not matched:
        matched = steps
    conditions = list(policy.get('conditions') or [])
    condition_mode = normalize_condition_mode(
        policy.get('condition_mode') or DEFAULT_CONDITION_MODE, strict=False)
    explain = evaluate_approval_conditions(
        dict(record or {}), conditions, condition_mode,
        context=predicate_context).explain if conditions else []
    return dict(
        base,
        required=True, reason='matched',
        policy_id=policy.get('id'), policy_code=policy.get('code'),
        condition_mode=condition_mode,
        condition_groups=condition_groups_snapshot(conditions),
        steps=matched, conditions_explain=explain,
    )


# ----------------------------------------------------------------------
# 决策表预演（M4 / FR-005：编译快照 → 纯求值，不查库）
# ----------------------------------------------------------------------
def dry_run_decision_table(compiled: Optional[Mapping[str, Any]],
                           record: Mapping[str, Any], *,
                           now: Optional[datetime] = None,
                           customization_context: Any = None) -> Dict[str, Any]:
    """用已编译的决策表快照预演求值（纯逻辑，不访问数据库）。"""
    from meta.core.decision_table_compiler import (
        DecisionTableError,
        evaluate_table,
        serialize_evaluation,
    )
    from meta.core.rule_customization import masked_context_snapshot

    if not isinstance(compiled, Mapping) or 'table' not in compiled:
        return {
            'ok': False, 'code': E_DRY_RUN_SNAPSHOT_INCOMPLETE,
            'message': '决策表编译快照缺失', 'candidates': [],
            'selected': [], 'decisions': [], 'explain': [],
            'dry_run': True,
        }
    eval_context = None
    if customization_context is not None:
        eval_context = {'customization_context': customization_context}
    try:
        raw = evaluate_table(
            compiled, dict(record or {}), context=eval_context, now=now)
    except DecisionTableError as exc:
        return {
            'ok': False, 'code': exc.code, 'message': str(exc),
            'candidates': [], 'selected': [], 'decisions': [], 'explain': [],
            'dry_run': True,
        }
    payload = serialize_evaluation(raw)
    payload.update({'ok': True, 'code': None, 'message': '', 'dry_run': True})
    snapshot_resolution = compiled.get('customization')
    if isinstance(snapshot_resolution, Mapping):
        payload['customization'] = dict(snapshot_resolution)
    elif customization_context is not None:
        from meta.core.rule_customization import CustomizationContext
        from meta.core.tenant_context import current_tenant_id
        table_code = str((compiled.get('table') or {}).get('code') or '')
        context_snapshot = masked_context_snapshot(
            CustomizationContext.from_context(
                customization_context,
                tenant_id=current_tenant_id()))
        payload['customization'] = {
            'target_type': 'decision_table',
            'base_key': table_code,
            'resolved_key': table_code,
            'matched': False,
            'matched_variant_id': None,
            'matched_variant_code': None,
            'specificity': [],
            'priority': None,
            'candidates': [],
            'context': context_snapshot,
            'ambiguous': False,
        }
    return payload


def dry_run_decision_definition(snapshot: Optional[Mapping[str, Any]],
                                record: Optional[Mapping[str, Any]],
                                now: Any = None,
                                customization_context: Any = None
                                ) -> Dict[str, Any]:
    """命名决策纯快照试算（零 DB 写；缺依赖/定义快照返回 missing_context）。"""
    from meta.core.decision_runtime import (
        DecisionRuntime,
        DecisionRuntimeError,
    )
    from meta.core.rule_customization import (
        VariantResolution,
        VariantResolutionError,
        masked_context_snapshot,
        resolve_variant_rows,
    )

    key = str((snapshot or {}).get('key') or '').strip() if isinstance(
        snapshot, Mapping) else ''
    definitions = (snapshot or {}).get('definitions') if isinstance(
        snapshot, Mapping) else None
    if not key or not definitions:
        return {
            'ok': False,
            'status': 'missing_context',
            'code': E_DRY_RUN_SNAPSHOT_INCOMPLETE,
            'dry_run': True,
            'key': key or None,
            'required': ['decision_definition'],
        }
    dependencies = (snapshot or {}).get('dependencies') or {}
    runtime = DecisionRuntime(
        definitions=list(definitions),
        dependencies=dict(dependencies),
        table_service=(snapshot or {}).get('table_service'))
    resolved_key = key
    resolution: Any = (snapshot or {}).get('customization')
    variants = (snapshot or {}).get('variants')
    if (resolution is None and customization_context is not None
            and isinstance(variants, list)):
        definition_keys = set()
        for item in definitions or []:
            if isinstance(item, Mapping):
                item_key = str(item.get('key') or '').strip()
                if item_key:
                    definition_keys.add(item_key)
        try:
            resolution = resolve_variant_rows(
                'decision_definition', key, customization_context, variants,
                target_available=lambda target: target in definition_keys)
        except VariantResolutionError as exc:
            return {
                'ok': False,
                'status': 'error',
                'code': exc.code,
                'dry_run': True,
                'key': key,
                'reason': exc.message,
            }
    if isinstance(resolution, VariantResolution):
        resolved_key = resolution.resolved_key
        customization_payload: Any = resolution.to_dict()
    elif isinstance(resolution, Mapping):
        resolved_key = str(resolution.get('resolved_key') or key)
        customization_payload = dict(resolution)
    elif customization_context is not None:
        from meta.core.rule_customization import CustomizationContext
        from meta.core.tenant_context import current_tenant_id
        customization_payload = {
            'target_type': 'decision_definition',
            'base_key': key,
            'resolved_key': resolved_key,
            'matched': False,
            'matched_variant_id': None,
            'matched_variant_code': None,
            'specificity': [],
            'priority': None,
            'candidates': [],
            'context': masked_context_snapshot(
                CustomizationContext.from_context(
                    customization_context,
                    tenant_id=current_tenant_id())),
            'ambiguous': False,
        }
    else:
        customization_payload = None
    try:
        evaluated = runtime.evaluate(
            resolved_key, dict(record or {}), now=now,
            customization_context=customization_context)
    except DecisionRuntimeError as exc:
        return {
            'ok': False,
            'status': 'error',
            'code': exc.code,
            'dry_run': True,
            'key': key,
            'reason': exc.message,
        }
    result = {
        'ok': True,
        'status': 'ok',
        'dry_run': True,
        'key': key,
        'matched': bool(evaluated.get('matched')),
        'decision': evaluated.get('decision'),
        'outputs': evaluated.get('outputs') or {},
        'results': evaluated.get('results') or {},
        'warnings': evaluated.get('warnings') or [],
        'unmatched_reason': evaluated.get('unmatched_reason') or '',
    }
    if resolved_key != key:
        result['resolved_key'] = resolved_key
    if customization_payload is not None:
        result['customization'] = customization_payload
    return result


# ----------------------------------------------------------------------
# 聚合预演
# ----------------------------------------------------------------------
def simulate(object_type: str, action: Optional[str] = None, *,
             record: Optional[Mapping[str, Any]] = None,
             record_id: Any = 1,
             reason_code: Optional[str] = None,
             extra_fields: Optional[Dict[str, Any]] = None,
             mode: str = 'create',
             references: Optional[Mapping[Any, int]] = None,
             policies: Optional[Iterable[Mapping[str, Any]]] = None,
             trigger_action: str = 'submit',
             current_value: Optional[int] = None,
             field_values: Optional[Dict[str, Any]] = None,
             date_values: Optional[Dict[str, Any]] = None,
             field_id: Optional[str] = None,
             field_state: Optional[str] = None,
             transitions: Optional[Iterable[Any]] = None,
             decision_table: Optional[Mapping[str, Any]] = None,
             decision_definition: Optional[Mapping[str, Any]] = None,
             customization_context: Any = None,
             now: Optional[datetime] = None) -> Dict[str, Any]:
    """给定对象 + 动作 + 快照，聚合返回各规则预演结果（全部无副作用）。"""
    result: Dict[str, Any] = {'object_type': object_type, 'dry_run': True}
    if record is not None:
        result['validation'] = dry_run_validation(object_type, record, mode=mode)
    if action:
        result['transition'] = dry_run_transition(
            object_type, action, record or {}, record_id=record_id,
            reason_code=reason_code, extra_fields=extra_fields,
            transitions=transitions,
        )
    result['deletion'] = dry_run_deletion(object_type, references=references)
    result['numbering'] = dry_run_numbering(
        object_type, field_values=field_values, date_values=date_values,
        current_value=current_value,
    )
    approval_decision_context = None
    if decision_definition is not None:
        if (isinstance(decision_definition, Mapping)
                and ('definitions' in decision_definition
                     or 'key' in decision_definition)):
            decision_result = dry_run_decision_definition(
                decision_definition, record or {}, now=now,
                customization_context=customization_context)
            result['decision_definition'] = decision_result
            if decision_result.get('ok'):
                mapping: Dict[str, Any] = {}
                for dep_key, dep_value in (decision_result.get('results')
                                           or {}).items():
                    if isinstance(dep_value, Mapping) and 'outputs' in dep_value:
                        mapping[str(dep_key)] = dep_value.get('outputs') or {}
                    else:
                        mapping[str(dep_key)] = dep_value
                mapping[str(decision_result.get('key') or '')] = (
                    decision_result.get('outputs') or {})
                approval_decision_context = mapping
        else:
            approval_decision_context = decision_definition
    result['approval'] = dry_run_approval(
        object_type, record or {}, policies=policies,
        trigger_action=trigger_action, now=now,
        decision_context=approval_decision_context,
        customization_context=customization_context,
    )
    if decision_table is not None:
        result['decision_table'] = dry_run_decision_table(
            decision_table, record or {}, now=now,
            customization_context=customization_context)
    if field_id:
        state = field_state if field_state is not None else (record or {}).get('status')
        result['field_policy'] = dry_run_field_policy(
            object_type, field_id, state=state, row=record,
        )
    return result


__all__ = [
    'E_DRY_RUN_SNAPSHOT_INCOMPLETE', 'E_NUMBERING_NOT_DECLARED',
    'E_NUMBERING_PREVIEW_FAILED', 'dry_run_approval', 'dry_run_decision_table',
    'dry_run_decision_definition',
    'dry_run_deletion', 'dry_run_field_policy', 'dry_run_numbering',
    'dry_run_transition', 'dry_run_validation', 'simulate',
]
