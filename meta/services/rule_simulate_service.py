# -*- coding: utf-8 -*-
"""规则试算（FR-017 / IF-008）。

对给定因子快照，返回某场景的候选集、命中规则、最终值与解释；可选 ``config_mode``
做 baseline（仅 active）与 draft（active + draft）对照。全程只读：不落库、不改变业务数据。

场景接入程度：
    control_parameter   完整（复用 ControlParameterResolver 的匹配，暴露完整候选集）
    line_type           完整（复用 LineTypeResolver）
    integration_route   完整（样例事件直接走 integration_route_evaluator，不落库不发请求）
    其余场景             需 record_id / data，委托 RuleTraceService 单场景推导；
                        缺上下文时如实返回 ``not_instrumented``，不伪造结果。

缓存：进程内 30 秒，发布流调用 ``invalidate_simulate_cache`` 立即失效。
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.rule_keys import (
    CONTROL_PARAMETER_DIM_FIELDS,
    control_parameter_codes_key,
    control_parameter_scope_key,
    line_type_key,
)
from meta.core.rule_scenarios import get_scenario, source_capability
from meta.core.rule_trace_service import (
    DIMENSION_FIELDS,
    TRACE_SCENARIOS,
    RuleTraceError,
    RuleTraceNotFound,
    RuleTraceService,
    get_rule_trace_service,
)

logger = logging.getLogger(__name__)

CONFIG_MODES = ('baseline', 'draft', 'both')
MAX_CODES = 20
MAX_CANDIDATES = 500
CACHE_TTL_SECONDS = 30.0

_COMPLETED_SCENARIOS = ('control_parameter', 'line_type')

_cache: Dict[Tuple[Any, ...], Tuple[float, Dict[str, Any]]] = {}
_generation = 0


class RuleSimulateError(ValueError):
    """试算入参非法（API 层转 400）。"""


def invalidate_simulate_cache() -> None:
    """配置变更后调用：清空试算缓存。"""
    global _generation
    _generation += 1
    _cache.clear()


class RuleSimulateService:
    """规则试算（只读）。"""

    def __init__(self, data_source: Any = None):
        self._data_source = data_source

    def simulate(self, scenario: str, *,
                 factors: Optional[Dict[str, Any]] = None,
                 record_id: Any = None,
                 codes: Optional[Iterable[str]] = None,
                 config_mode: str = 'baseline',
                 object_type: Optional[str] = None,
                 data: Optional[Dict[str, Any]] = None,
                 event: Optional[Dict[str, Any]] = None,
                 from_state: Any = None,
                 to_state: Any = None,
                 table_code: Optional[str] = None,
                 decision_key: Optional[str] = None,
                 customization_context: Any = None,
                 now: Any = None) -> Dict[str, Any]:
        started = time.perf_counter()
        if not scenario:
            raise RuleSimulateError('scenario 不能为空')
        if scenario not in TRACE_SCENARIOS:
            capability = source_capability(scenario)
            if (capability is not None
                    and capability.get('simulate_status') == 'unsupported'):
                return self._structured_result(
                    scenario, status='unsupported',
                    reason=str(capability.get('simulate_reason') or 'unsupported'),
                    config_mode=config_mode, started=started)
            raise RuleSimulateError(
                'scenario 非法: {0}；可选 {1}'.format(scenario, list(TRACE_SCENARIOS)))
        spec = get_scenario(scenario)
        if spec is not None and not spec.simulate_supported:
            return self._structured_result(
                scenario, status='unsupported',
                reason=spec.simulate_reason or 'unsupported',
                config_mode=config_mode, started=started)

        mode = str(config_mode or 'baseline').lower()
        if mode not in CONFIG_MODES:
            raise RuleSimulateError(
                'config_mode 非法: {0}；可选 {1}'.format(config_mode, list(CONFIG_MODES)))
        if scenario == 'integration_route' and mode != 'baseline':
            raise RuleSimulateError(
                'integration_route 试算只支持 baseline（规则承载文件无草稿态）')

        if scenario == 'decision_table':
            code = table_code or (factors or {}).get('table_code') or (
                factors or {}).get('code')
            if not code:
                raise RuleSimulateError('决策表试算必须提供 table_code')
            from meta.core.rule_keys import decision_table_key
            from meta.services.decision_table_service import (
                DecisionTableError,
                DecisionTableNotFound,
                DecisionTableService,
            )
            simulate_kwargs: Dict[str, Any] = {
                'record': dict(data or {}), 'config_mode': mode, 'now': now}
            if customization_context is not None:
                simulate_kwargs['customization_context'] = customization_context
            try:
                detail = DecisionTableService(self._data_source).simulate(
                    str(code), **simulate_kwargs)
            except DecisionTableNotFound as exc:
                raise RuleSimulateError(str(exc)) from exc
            except DecisionTableError as exc:
                raise RuleSimulateError(str(exc)) from exc
            elapsed = (time.perf_counter() - started) * 1000
            resolved_table_code = str(detail.get('table_code') or code)
            result = {
                'ok': True,
                'status': 'ok',
                'scenario': 'decision_table',
                'config_mode': mode,
                'source': 'db:decision_tables',
                'table_code': resolved_table_code,
                'rule_id': decision_table_key(resolved_table_code),
                'reason': detail.get('unmatched_reason') or '',
                'factors': dict(factors or {}),
                'candidates': detail.get('candidates') or [],
                'selected': detail.get('selected') or [],
                'decisions': detail.get('decisions') or [],
                'explain': detail.get('explain') or [],
                'unmatched_reason': detail.get('unmatched_reason') or '',
                'source_version': detail.get('source_version') or '',
                'cached_at': detail.get('cached_at') or _now_text(),
                'final': detail.get('final'),
                'results': [],
                'elapsed_ms': round(elapsed, 3),
                'trace_id': _trace_id(),
                'cached': False,
                'decision': detail.get('decision'),
                'baseline': detail.get('baseline') if mode == 'both' else (
                    detail if mode == 'baseline' else None),
                'draft': detail.get('draft') if mode == 'both' else (
                    detail if mode == 'draft' else None),
                'diff': detail.get('diff') or [],
            }
            if detail.get('customization') is not None:
                result['customization'] = detail.get('customization')
                result['requested_table_code'] = detail.get(
                    'requested_table_code', str(code))
            return result

        if scenario == 'decision_definition':
            key = decision_key or (factors or {}).get('decision_key') or (
                factors or {}).get('key')
            if key:
                if mode != 'baseline':
                    raise RuleSimulateError(
                        'decision_definition 按 key 试算仅支持 baseline')
                from meta.core.decision_runtime import (
                    DecisionRuntime,
                    DecisionRuntimeError,
                    default_meta_data_source,
                )
                from meta.core.rule_keys import decision_definition_key
                runtime = DecisionRuntime(
                    ds=self._data_source or default_meta_data_source())
                runtime_kwargs: Dict[str, Any] = {'now': now}
                if customization_context is not None:
                    runtime_kwargs['customization_context'] = (
                        customization_context)
                try:
                    evaluated = runtime.evaluate(
                        str(key), dict(data or {}), **runtime_kwargs)
                except DecisionRuntimeError as exc:
                    raise RuleSimulateError(
                        '[%s] %s' % (exc.code, exc.message)) from exc
                outputs = evaluated.get('outputs') or {}
                matched = bool(evaluated.get('matched'))
                elapsed = (time.perf_counter() - started) * 1000
                summary = {
                    'key': str(key),
                    'decision': evaluated.get('decision'),
                    'matched': matched,
                    'outputs': outputs,
                    'unmatched_reason': evaluated.get('unmatched_reason'),
                    'warnings': evaluated.get('warnings') or [],
                }
                result = {
                    'ok': True,
                    'status': 'ok',
                    'scenario': 'decision_definition',
                    'config_mode': mode,
                    'source': 'db:decision_definitions',
                    'rule_id': decision_definition_key(str(key)),
                    'reason': evaluated.get('unmatched_reason') or '',
                    'factors': dict(factors or {}),
                    'candidates': [summary],
                    'selected': [summary] if matched else [],
                    'decisions': [{
                        'decision_key': str(key),
                        'decision': evaluated.get('decision'),
                        'matched': matched,
                        'outputs': outputs,
                    }],
                    'explain': evaluated.get('warnings') or [
                        {'decision': evaluated.get('decision'),
                         'outputs': outputs}],
                    'unmatched_reason': evaluated.get('unmatched_reason') or '',
                    'source_version': '',
                    'cached_at': _now_text(),
                    'final': outputs,
                    'results': [evaluated.get('results') or {}],
                    'elapsed_ms': round(elapsed, 3),
                    'trace_id': _trace_id(),
                    'cached': False,
                    'decision': evaluated.get('decision') or 'not_matched',
                    'baseline': None,
                    'draft': None,
                    'diff': [],
                }
                if evaluated.get('customization') is not None:
                    result['customization'] = evaluated.get('customization')
                return result

        delegated = scenario not in (
            'control_parameter', 'line_type', 'integration_route')
        if delegated:
            if not object_type:
                raise RuleSimulateError('该场景试算必须提供 object_type')
            if data is None and record_id is None:
                return self._structured_result(
                    scenario, status='missing_context',
                    reason='缺少单据上下文：需提供 data 或 record_id',
                    required=['object_type', 'data|record_id'],
                    config_mode=mode, started=started)

        resolved = self._resolve_factors(factors, record_id, object_type, data)
        dims = {f: resolved[f] for f in DIMENSION_FIELDS if resolved.get(f) is not None}
        context_snapshot: Optional[Dict[str, Any]] = None
        context_dims: Dict[str, Any] = {}
        if scenario == 'control_parameter' and customization_context is not None:
            from meta.core.rule_customization import (
                control_parameter_dims,
                masked_context_snapshot,
            )
            context_dims = control_parameter_dims(customization_context)
            dims = {**context_dims, **dims}
            context_snapshot = masked_context_snapshot(customization_context)
        code_list = self._normalize_codes(codes)
        if scenario == 'control_parameter' and not code_list:
            raise RuleSimulateError('控制参数试算必须提供 codes')

        key = (scenario, mode, object_type, record_id,
               tuple(sorted((k, str(v)) for k, v in dims.items())),
               tuple(sorted((k, str(v))
                            for k, v in (context_snapshot or {}).items())),
               tuple(code_list or ()), self._event_key(event),
               str(from_state), str(to_state), _generation)
        cached = _cache.get(key)
        if cached and (time.time() - cached[0]) < CACHE_TTL_SECONDS:
            result = dict(cached[1])
            result['cached'] = True
            return result

        if scenario == 'control_parameter':
            payload = self._with_modes(
                lambda include_draft: self._control_parameter(code_list, dims, include_draft),
                mode)
        elif scenario == 'line_type':
            payload = self._with_modes(
                lambda include_draft: self._line_type(dims, include_draft),
                mode)
        elif scenario == 'integration_route':
            payload = self._integration_event(event)
        else:
            payload = self._delegate(scenario, dims, record_id, object_type, data,
                                     from_state=from_state, to_state=to_state)

        elapsed = (time.perf_counter() - started) * 1000
        candidates = payload.get('candidates') or []
        decision = payload.get('decision') or 'unknown'
        reason = payload.get('reason') or ''
        result = {
            'ok': True,
            'status': 'ok',
            'scenario': scenario,
            'config_mode': mode,
            'source': payload.get('source') or 'code',
            'rule_id': payload.get('rule_id'),
            'reason': reason,
            'factors': resolved,
            'candidates': candidates,
            'selected': self._selected_of(payload, candidates, decision),
            'decisions': self._decisions_of(payload, decision, reason),
            'explain': self._explain_of(payload, scenario, decision, reason),
            'unmatched_reason': self._unmatched_of(payload, decision, reason),
            'source_version': payload.get('source_version') or '',
            'cached_at': _now_text(),
            'final': payload.get('final'),
            'results': payload.get('results') or [],
            'elapsed_ms': round(elapsed, 3),
            'trace_id': _trace_id(),
            'cached': False,
        }
        if 'baseline' in payload:
            result['decision'] = payload['draft']['decision']
            result['baseline'] = payload['baseline']
            result['draft'] = payload['draft']
            result['diff'] = payload['diff']
        else:
            result['decision'] = decision
            result['baseline'] = payload if mode == 'baseline' else None
            result['draft'] = payload if mode == 'draft' else None
            result['diff'] = []
        if context_snapshot is not None:
            result['customization_context'] = context_snapshot
            result['context_dims'] = context_dims

        _cache[key] = (time.time(), result)
        return result

    def _structured_result(self, scenario: str, *, status: str, reason: str,
                           config_mode: str = 'baseline',
                           required: Optional[Iterable[str]] = None,
                           started: Optional[float] = None) -> Dict[str, Any]:
        elapsed = ((time.perf_counter() - started) * 1000) if started else 0.0
        return {
            'ok': False,
            'status': status,
            'scenario': scenario,
            'config_mode': config_mode,
            'source': 'code',
            'rule_id': None,
            'reason': reason,
            'factors': {},
            'candidates': [],
            'selected': [],
            'decisions': [],
            'explain': [],
            'unmatched_reason': reason,
            'source_version': '',
            'cached_at': _now_text(),
            'final': None,
            'results': [],
            'elapsed_ms': round(elapsed, 3),
            'trace_id': _trace_id(),
            'cached': False,
            'decision': status,
            'baseline': None,
            'draft': None,
            'diff': [],
            'required': list(required or []),
        }

    @staticmethod
    def _selected_of(payload: Dict[str, Any], candidates: List[Any],
                     decision: str) -> List[Any]:
        if payload.get('selected') is not None:
            return list(payload.get('selected') or [])
        selected = [
            row for row in candidates
            if isinstance(row, dict) and (
                row.get('hit') or row.get('matched') or row.get('selected'))
        ]
        if not selected and decision in ('hit', 'applied', 'matched'):
            if payload.get('final') is not None:
                selected = [payload.get('final')]
        return selected

    @staticmethod
    def _decisions_of(payload: Dict[str, Any], decision: str,
                      reason: str) -> List[Any]:
        if payload.get('decisions') is not None:
            return list(payload.get('decisions') or [])
        results = payload.get('results') or []
        if results:
            return [{
                'code': item.get('code'),
                'decision': item.get('decision'),
                'reason': item.get('reason') or '',
                'value': item.get('value'),
            } for item in results]
        return [{
            'decision': decision,
            'rule_id': payload.get('rule_id'),
            'reason': reason,
        }]

    @staticmethod
    def _explain_of(payload: Dict[str, Any], scenario: str,
                    decision: str, reason: str) -> List[Any]:
        if payload.get('explain') is not None:
            return list(payload.get('explain') or [])
        candidates = payload.get('candidates') or []
        if candidates:
            return [
                {'hit': bool(row.get('hit')),
                 'reason': (row.get('reason') if isinstance(row, dict) else ''),
                 'candidate': row}
                for row in candidates
            ]
        return [{'decision': decision, 'reason': reason}]

    @staticmethod
    def _unmatched_of(payload: Dict[str, Any], decision: str,
                      reason: str) -> str:
        if payload.get('unmatched_reason') is not None:
            return str(payload.get('unmatched_reason') or '')
        if decision in ('hit', 'applied', 'matched', 'default', 'mixed'):
            return ''
        return reason

    # ------------------------------------------------------------------
    # 场景实现
    # ------------------------------------------------------------------

    def _with_modes(self, runner, mode: str) -> Dict[str, Any]:
        if mode == 'baseline':
            return runner(False)
        if mode == 'draft':
            return runner(True)
        baseline = runner(False)
        draft = runner(True)
        return {
            'source': draft.get('source'),
            'rule_id': draft.get('rule_id'),
            'reason': draft.get('reason'),
            'candidates': draft.get('candidates') or [],
            'selected': draft.get('selected'),
            'decisions': draft.get('decisions'),
            'explain': draft.get('explain') or [],
            'unmatched_reason': draft.get('unmatched_reason') or '',
            'source_version': draft.get('source_version') or '',
            'final': draft.get('final'),
            'results': draft.get('results') or [],
            'baseline': baseline,
            'draft': draft,
            'diff': _diff(baseline, draft),
        }

    def _control_parameter(self, codes: List[str], dims: Dict[str, Any],
                           include_draft: bool) -> Dict[str, Any]:
        from meta.services.control_parameter_service import (
            get_control_parameter_resolver,
        )

        resolver = get_control_parameter_resolver()
        results: List[Dict[str, Any]] = []
        candidates: List[Dict[str, Any]] = []

        for code in codes:
            info = resolver.candidates(code, dims, include_draft)
            rows = info.get('rows') or []
            hit = info.get('hit')
            if len(rows) > MAX_CANDIDATES:
                raise RuleSimulateError(
                    f'参数 {code} 候选过多（{len(rows)} > {MAX_CANDIDATES}），请收窄因子')

            annotated = []
            for row in rows:
                is_hit = hit is not None and row.get('id') == hit.get('id')
                if is_hit:
                    reason = '命中（首个匹配，specificity_rank 最小）'
                elif resolver._matches(row, dims):
                    reason = '维度匹配但被更具体规则覆盖'
                else:
                    reason = '维度不匹配'
                annotated.append({
                    'code': code,
                    'value_id': row.get('id'),
                    'specificity_rank': row.get('specificity_rank'),
                    'scope_key': control_parameter_scope_key(row),
                    'specificity': sum(1 for f in CONTROL_PARAMETER_DIM_FIELDS
                                       if row.get(f) is not None),
                    'dims': {f: row.get(f) for f in CONTROL_PARAMETER_DIM_FIELDS},
                    'value': row.get('value'),
                    'status': row.get('status') or 'active',
                    'hit': bool(is_hit),
                    'reason': reason,
                })
            candidates.extend(annotated)

            if not info.get('defined'):
                results.append({
                    'code': code, 'decision': 'not_instrumented',
                    'reason': f'参数 {code} 未定义', 'value': None,
                    'from': 'missing', 'fallback': False, 'value_id': None,
                    'candidates': annotated,
                })
                continue

            definition = info.get('definition') or {}
            if hit is not None:
                results.append({
                    'code': code, 'decision': 'hit',
                    'reason': '命中更具体取值',
                    'value': resolver._convert(definition, hit.get('value')),
                    'raw_value': hit.get('value'),
                    'from': 'specific', 'fallback': False,
                    'value_id': hit.get('id'),
                    'specificity_rank': hit.get('specificity_rank'),
                    'candidates': annotated,
                })
                continue

            default_raw = info.get('default_value')
            if default_raw is None:
                results.append({
                    'code': code, 'decision': 'missing',
                    'reason': '无匹配取值且未配置默认值', 'value': None,
                    'from': 'default', 'fallback': True, 'value_id': None,
                    'candidates': annotated,
                })
            else:
                results.append({
                    'code': code, 'decision': 'default',
                    'reason': '无匹配取值，回落默认值',
                    'value': resolver._convert(definition, default_raw),
                    'raw_value': default_raw,
                    'from': 'default', 'fallback': True, 'value_id': None,
                    'candidates': annotated,
                })

        decisions = {r['decision'] for r in results}
        if decisions == {'hit'}:
            decision = 'hit'
        elif 'hit' in decisions:
            decision = 'mixed'
        elif decisions == {'default'}:
            decision = 'default'
        elif decisions == {'missing'}:
            decision = 'missing'
        else:
            decision = 'not_instrumented'

        return {
            'decision': decision,
            'source': 'db:control_parameter_values',
            'rule_id': control_parameter_codes_key(codes),
            'reason': '' if decision == 'hit' else '部分或全部参数未命中具体取值',
            'candidates': candidates,
            'explain': [{
                'code': item['code'],
                'decision': item['decision'],
                'reason': item.get('reason') or '',
                'value': item.get('value'),
            } for item in results],
            'final': _final_of_control_parameter(results),
            'results': results,
        }

    def _line_type(self, dims: Dict[str, Any], include_draft: bool) -> Dict[str, Any]:
        from meta.services.line_type_service import get_line_type_resolver

        resolver = get_line_type_resolver()
        doc_type_id = dims.get('document_type_id')
        item_group_id = dims.get('item_group_id')
        info = resolver.candidates(doc_type_id, item_group_id, include_draft)
        rows = info.get('rows') or []
        hit = info.get('hit')
        if len(rows) > MAX_CANDIDATES:
            raise RuleSimulateError(
                f'行类型候选过多（{len(rows)} > {MAX_CANDIDATES}），请收窄因子')

        candidates = []
        for row in rows:
            is_hit = hit is not None and row.get('id') == hit.get('id')
            if is_hit:
                reason = '命中（首个匹配，specificity_rank 最小）'
            elif _line_type_matches(row, item_group_id):
                reason = '物料组匹配但被更具体规则覆盖'
            else:
                reason = '物料组不匹配'
            candidates.append({
                'assignment_id': row.get('id'),
                'document_type_id': row.get('document_type_id'),
                'item_group_id': row.get('item_group_id'),
                'specificity_rank': row.get('specificity_rank'),
                'specificity': 1 if row.get('item_group_id') is not None else 0,
                'line_type_id': row.get('line_type_id'),
                'status': row.get('status') or 'active',
                'hit': bool(is_hit),
                'reason': reason,
            })

        resolved = resolver.resolve(doc_type_id, item_group_id, include_draft)
        if not info.get('doc_type_exists'):
            decision = 'not_instrumented'
            reason = f'单据类型 {doc_type_id!r} 不存在或已停用'
        elif resolved.get('source') == 'assignment':
            decision = 'hit'
            reason = '命中行类型确定规则'
        elif resolved.get('source') == 'default':
            decision = 'default'
            reason = '未命中确定规则，回落单据类型默认行类型'
        else:
            decision = 'missing'
            reason = '未命中确定规则且单据类型未配置默认行类型'

        rule_key = line_type_key(doc_type_id, item_group_id)
        final = {
            'line_type_id': resolved.get('line_type_id'),
            'from': resolved.get('source'),
            'fallback': resolved.get('source') == 'default',
            'assignment_id': resolved.get('assignment_id'),
            'doc_type_id': doc_type_id,
            'item_group_id': item_group_id,
        }
        return {
            'decision': decision,
            'source': 'db:line_type_assignments',
            'rule_id': rule_key,
            'reason': reason,
            'candidates': candidates,
            'explain': [{
                'decision': decision,
                'reason': reason,
                'line_type_id': final['line_type_id'],
                'from': final['from'],
            }],
            'final': final,
            'results': [{'code': 'line_type_id', 'decision': decision,
                         'value': final['line_type_id'], 'from': final['from'],
                         'fallback': final['fallback'],
                         'assignment_id': final['assignment_id'],
                         'candidates': candidates}],
        }

    @staticmethod
    def _event_key(event: Optional[Dict[str, Any]]) -> str:
        """样例事件参与缓存键，避免不同事件命中同一试算结果。"""
        if not event:
            return ''
        return json.dumps(event, sort_keys=True, default=str)

    def _integration_event(self, event: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """样例事件试算：直接调 integration_route_evaluator（纯读，不发请求）。"""
        from meta.core.integration_route_evaluator import (
            DECISION_ROUTE,
            evaluate,
        )
        from meta.core.rule_trace_service import _default_data_source

        if not isinstance(event, dict) or not event:
            raise RuleSimulateError(
                'integration_route 试算必须提供 event（样例事件对象）')
        if not (event.get('event_name') or event.get('event_type')):
            raise RuleSimulateError('样例事件必须包含 event_name')

        plan = evaluate(event, data_source=_default_data_source())
        # mapping_incomplete 等终态失败时 matched 仍为 True 但没有目标：按无路由呈现
        hit = bool(plan.targets) and not plan.skip_reason
        decision_dicts = [asdict(item) for item in plan.decisions]
        snapshot: Dict[str, Any] = {
            'decision': DECISION_ROUTE if hit else 'no_route',
            'source': 'integration',
            'rule_id': plan.targets[0].get('rule_id') if plan.targets else None,
            'reason': plan.skip_reason or '',
            'candidates': plan.evaluations,
            'selected': plan.targets,
            'decisions': decision_dicts,
            'explain': decision_dicts,
            'unmatched_reason': '' if hit else (plan.skip_reason or 'no_route'),
            'final': {
                'matched': hit,
                'skip_reason': plan.skip_reason,
                'targets': plan.targets,
                'decisions': decision_dicts,
                'duplicates': plan.duplicates,
            },
            'results': [],
        }
        # 规则承载文件无草稿态：baseline 与 draft 同值，diff 恒为空
        base = dict(snapshot)
        snapshot['baseline'] = base
        snapshot['draft'] = dict(base)
        snapshot['diff'] = []
        return snapshot

    def _delegate(self, scenario: str, dims: Dict[str, Any], record_id: Any,
                  object_type: Optional[str],
                  data: Optional[Dict[str, Any]],
                  from_state: Any = None,
                  to_state: Any = None) -> Dict[str, Any]:
        if not object_type:
            raise RuleSimulateError('该场景试算必须提供 object_type')
        try:
            trace = get_rule_trace_service().build(
                object_type, record_id=record_id, data=data,
                scenarios=[scenario], dims=dims,
                from_state=from_state, to_state=to_state)
        except RuleTraceNotFound:
            raise
        except RuleTraceError as e:
            raise RuleSimulateError(str(e)) from e

        step = (trace.get('scenarios') or [{}])[0]
        decision = step.get('decision') or 'not_instrumented'
        detail = step.get('detail') or {}
        return {
            'decision': decision,
            'source': step.get('source') or 'code',
            'rule_id': step.get('rule_id'),
            'reason': step.get('reason') or '',
            'candidates': detail.get('candidates') or [],
            'explain': [{
                'decision': decision,
                'reason': step.get('reason') or '',
                'detail': detail,
            }],
            'final': detail.get('result'),
            'results': [],
        }

    # ------------------------------------------------------------------
    # 因子解析
    # ------------------------------------------------------------------

    def _resolve_factors(self, factors: Optional[Dict[str, Any]], record_id: Any,
                         object_type: Optional[str],
                         data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        resolved = {f: (factors or {}).get(f) for f in DIMENSION_FIELDS}
        record = dict(data) if data else None
        if record_id is not None:
            if not object_type:
                raise RuleSimulateError('使用 record_id 时必须提供 object_type')
            if record is None:
                record = RuleTraceService._load_record(object_type, record_id)
        if record:
            for field in DIMENSION_FIELDS:
                if resolved.get(field) is None and record.get(field) is not None:
                    resolved[field] = record.get(field)
        resolved['missing'] = [f for f in DIMENSION_FIELDS if resolved.get(f) is None]
        return resolved

    @staticmethod
    def _normalize_codes(codes: Optional[Iterable[str]]) -> List[str]:
        if not codes:
            return []
        if isinstance(codes, str):
            codes = [item.strip() for item in codes.split(',') if item.strip()]
        items: List[str] = []
        for code in codes:
            text = str(code or '').strip()
            if text and text not in items:
                items.append(text)
        if len(items) > MAX_CODES:
            raise RuleSimulateError(f'codes 数量超限（{len(items)} > {MAX_CODES}）')
        return items


def _line_type_matches(row: Dict[str, Any], item_group_id: Any) -> bool:
    expected = row.get('item_group_id')
    if expected is None:
        return True
    if item_group_id is None:
        return False
    return str(expected) == str(item_group_id)


def _final_of_control_parameter(results: List[Dict[str, Any]]) -> Any:
    simplified = {
        r['code']: {
            'value': r.get('value'),
            'from': r.get('from'),
            'fallback': r.get('fallback'),
            'value_id': r.get('value_id'),
        }
        for r in results
    }
    if len(results) == 1:
        item = dict(simplified[results[0]['code']])
        item['code'] = results[0]['code']
        return item
    return {'codes': simplified}


def _diff(baseline: Dict[str, Any], draft: Dict[str, Any]) -> List[Dict[str, Any]]:
    """对照差异：仅返回取值发生变化的项。"""
    changes: List[Dict[str, Any]] = []
    base_results = {r.get('code'): r for r in baseline.get('results') or []}
    draft_results = {r.get('code'): r for r in draft.get('results') or []}
    for code in sorted(set(base_results) | set(draft_results)):
        before = (base_results.get(code) or {}).get('value')
        after = (draft_results.get(code) or {}).get('value')
        if before != after:
            changes.append({'code': code, 'baseline': before, 'draft': after})
    return changes


def _now_text() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime())


_trace_counter = 0


def _trace_id() -> str:
    """试算无副作用，trace_id 仅用于前端串联一次请求的展示。"""
    global _trace_counter
    _trace_counter += 1
    return 'sim-{0}-{1}'.format(int(time.time() * 1000), _trace_counter)


_simulator: Optional[RuleSimulateService] = None


def get_rule_simulate_service(data_source: Any = None) -> RuleSimulateService:
    global _simulator
    if data_source is not None:
        return RuleSimulateService(data_source=data_source)
    if _simulator is None:
        _simulator = RuleSimulateService()
    return _simulator