# -*- coding: utf-8 -*-
"""单据规则推导服务（FR-015 / IF-003 / IF-007）。

职责：给定业务对象 + 单据实例，按场景组合现有 Resolver / Explainer，
返回统一信封列表（spec §9.6.2）。只读，不落库、不改变数据。

场景分工：
    - default            -> meta.core.rule_explainer（属性确定）
    - permission         -> meta.core.rule_explainer（权限拒绝 / 放行）
    - state_transition   -> meta.core.rule_explainer（状态流转）
    - approval           -> meta.core.rule_explainer（审批命中）
    - control_parameter  -> ControlParameterResolver.explain（控制参数命中链）
    - line_type          -> LineTypeResolver.explain（行类型命中链）
    - doc_flow           -> doc_flow_rule_store（单据流声明）
"""

import logging
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional

from meta.core.models import registry
from meta.core.rule_keys import (
    DIMENSION_FIELDS,
    control_parameter_codes_key,
    line_type_key,
    sourcing_key,
)
from meta.core.rule_scenarios import (
    SCENARIO_FACTOR_KEYS,
    SCENARIOS,
    TRACE_SCENARIO_HANDLERS,
    TRACE_SCENARIOS,
    TRACE_STAGES,
)

logger = logging.getLogger(__name__)

# 场景清单唯一声明在 meta.core.rule_scenarios（spec 2026-11-09 FR-001）
# 未接入场景（如 sourcing 灰度期）不在 trace 白名单内，避免产生假节点。
# [v1.8 2026-11-07] permission 场景依赖 user_id，单据推导接口不传该入参，
# 纳入白名单只会产生"永远跳过"的假场景，故从核心场景集移除。
_CORE_SCENARIOS = ('default', 'state_transition', 'approval')
#: 已实现的场景 handler（F-3）：场景声明了 handler 却无实现时必须 import 期失败，
#: 禁止静默回落到 _doc_flow。
_IMPLEMENTED_HANDLERS = frozenset({
    'core', 'control_parameter', 'line_type', 'sourcing',
    'notification', 'integration', 'doc_flow', 'contract_clause',
    'decision_table', 'decision_definition',
})
_MISSING_HANDLERS = {
    spec.handler for spec in SCENARIOS if spec.handler
} - _IMPLEMENTED_HANDLERS
assert not _MISSING_HANDLERS, f'场景 handler 未实现: {sorted(_MISSING_HANDLERS)}'
# 因子轴由 meta.core.rule_keys.DIMENSION_FIELDS 唯一声明（spec §13.1 / F-13-12）
# 控制参数命中链的取值来源（视图元数据 trace.source_types 同源，spec §13.4）
SOURCE_TYPES = ('value', 'default', 'missing')

# [v1.8 2026-11-07] 决策归一：decision 保留场景细分词（applied/allowed/...），
# kind 统一为 hit / miss / skip / info，供前端着色与汇总，避免每个场景各自造词。
DECISION_KINDS = {
    'applied': 'hit',
    'granted': 'hit',
    'allowed': 'hit',
    'matched': 'hit',
    'resolved': 'hit',
    'declared': 'hit',
    'rejected': 'miss',
    'denied': 'miss',
    'not_matched': 'miss',
    'missing': 'miss',
    'not_declared': 'miss',
    'skipped': 'skip',
    'not_instrumented': 'skip',
    # sourcing 三段解释的结论词（spec §9.3.3）
    'hit': 'hit',
    'miss': 'miss',
}

# [L1 2026-11-08] 运行期节点上限（spec §11.4）：超出只截断返回体积，不影响求值；
# 截断标记与 kind 计数挂在返回体侧（`truncated` / `kind_counts`）。
MAX_TRACE_NODES = 200

# 场景 → 执行阶段（spec §11.3 stage 枚举）：只用于展示分组，不参与求值。
# 由场景注册表派生，禁止在本模块另写场景清单。
STAGE_MAP = {
    spec.scenario: spec.stage for spec in SCENARIOS if spec.stage
}

# sourcing 来源行淘汰原因 → 冻结原因码（spec §9.3.4 TBD-004）；
# 未知原因归 other，原始原因保留在 detail.raw_reason。
_SOURCING_REASON_CODES = {
    'blocked': 'blocked',
    'line_expired': 'not_effective',
    'org_not_found': 'inactive',
    'mode_mismatch': 'mode_conflict',
    'usage_mismatch': 'usage_mismatch',
    'missing_source_ref': 'not_qualified',
    'cross_legal_entity': 'not_qualified',
    'supplier_not_vendor': 'not_qualified',
}


def _first_value(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


class RuleTraceError(ValueError):
    """推导入参非法（API 层转 400）。"""


class RuleTraceNotFound(RuleTraceError):
    """业务对象或单据实例不存在（API 层转 404）。"""


def _envelope(scenario: str, decision: str, *, rule_id: Optional[str] = None,
              source: str = 'code', reason: str = '',
              factors: Optional[Dict[str, Any]] = None,
              detail: Optional[Dict[str, Any]] = None,
              stage: Optional[str] = None,
              skip_reason: Optional[str] = None,
              elapsed_ms: float = 0.0, ok: bool = True) -> Dict[str, Any]:
    envelope = {
        'ok': ok,
        'scenario': scenario,
        'decision': decision,
        'kind': DECISION_KINDS.get(decision, 'info'),
        'rule_id': rule_id,
        'source': source,
        'reason': reason,
        'factors': factors or {},
        'elapsed_ms': round(elapsed_ms, 3),
    }
    if stage is not None:
        envelope['stage'] = stage
    if skip_reason is not None:
        envelope['skip_reason'] = skip_reason
    if detail is not None:
        envelope['detail'] = detail
    return envelope


def _same_value(left: Any, right: Any) -> bool:
    """与 ControlParameterResolver._matches 同口径的宽松比较。"""
    if left is None or right is None:
        return left is None and right is None
    return str(left) == str(right)


def _output_of(step: Dict[str, Any]) -> Dict[str, Any]:
    """节点写出的字段与值（spec §11.3）；无写入时返回空字典。

    只收录已确认写入的值：`default` 取 winner 赋值、`control_parameter`
    取已解析的编码值、`line_type` 取行类型、`state_transition` 取目标状态；
    `approval` / `doc_flow` 只做判定不写字段，保持空字典。
    """
    scenario = step.get('scenario')
    decision = step.get('decision')
    factors = step.get('factors') or {}
    detail = step.get('detail') or {}

    if scenario == 'default':
        target = factors.get('target_field')
        if decision == 'applied' and target and factors.get('value') is not None:
            return {str(target): factors.get('value')}
    elif scenario == 'control_parameter':
        output = {}
        for entry in detail.get('chain') or []:
            if isinstance(entry, dict) and entry.get('value') is not None:
                output[str(entry.get('code'))] = entry.get('value')
        return output
    elif scenario == 'line_type':
        line_type_id = detail.get('line_type_id')
        if line_type_id is not None:
            return {'line_type_id': line_type_id}
    elif scenario == 'state_transition':
        if decision == 'allowed':
            state_field = factors.get('state_field') or 'status'
            return {str(state_field): factors.get('to_state')}
    return {}


def _match_of(step: Dict[str, Any]) -> Dict[str, Any]:
    """判定条件与结果（spec §11.3）。

    只回填可核对的字段对比：状态流转的 from/to、控制参数的维度匹配、
    行类型的 item_group_id。其余场景（default 条件表达式、审批阈值、
    单据流声明）平台侧拿不到期望值，conditions 留空，不臆造比对项。
    """
    scenario = step.get('scenario')
    factors = step.get('factors') or {}
    detail = step.get('detail') or {}
    conditions: List[Dict[str, Any]] = []

    if scenario == 'state_transition':
        states = [str(item) for item in (factors.get('states') or [])]
        from_state = factors.get('from_state')
        if from_state is not None and states:
            conditions.append({
                'field': 'from_state', 'op': 'in',
                'expected': states, 'actual': from_state,
                'passed': str(from_state) in states,
            })
        allowed = [str(item) for item in (factors.get('allowed_to_states') or [])]
        to_state = factors.get('to_state')
        if to_state is not None:
            conditions.append({
                'field': 'to_state', 'op': 'in',
                'expected': allowed, 'actual': to_state,
                'passed': str(to_state) in allowed,
            })
    elif scenario == 'control_parameter':
        for entry in detail.get('chain') or []:
            if not isinstance(entry, dict):
                continue
            candidates = entry.get('candidates') or []
            dims = candidates[0].get('dims') if candidates else {}
            for field in DIMENSION_FIELDS:
                expected = (dims or {}).get(field)
                if expected is None:  # 通配维度不构成条件
                    continue
                actual = factors.get(field)
                conditions.append({
                    'field': field, 'op': '=',
                    'expected': expected, 'actual': actual,
                    'passed': _same_value(actual, expected),
                })
    elif scenario == 'line_type':
        candidates = detail.get('candidates') or []
        expected = candidates[0].get('item_group_id') if candidates else None
        if expected is not None:
            conditions.append({
                'field': 'item_group_id', 'op': '=',
                'expected': expected,
                'actual': factors.get('item_group_id'),
                'passed': _same_value(factors.get('item_group_id'), expected),
            })

    return {'matched': step.get('kind') == 'hit', 'conditions': conditions}


def _kind_counts(steps: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for step in steps:
        kind = step.get('kind') or 'info'
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _inputs_of(node: Dict[str, Any]) -> Dict[str, Any]:
    """节点输入快照（spec FR-008）：factors 固定的因子轴 + 实际读取的输入。

    default 场景的字段 / 属性读取由 ``DefaultLogEntry.inputs`` 从同一次求值
    带出；其余场景目前只回填因子轴，fields/attrs/relations 留空。
    """
    scenario = node.get('scenario') or ''
    factors = node.get('factors') or {}
    buckets: Dict[str, Dict[str, Any]] = {
        'fields': {}, 'attrs': {}, 'relations': {},
    }
    for log in factors.get('logs') or []:
        if not isinstance(log, dict):
            continue
        part = log.get('inputs') or {}
        for bucket, target in buckets.items():
            for item in part.get(bucket) or []:
                if isinstance(item, dict) and item.get('path'):
                    target.setdefault(item['path'], item)
    keys = SCENARIO_FACTOR_KEYS.get(scenario, ())
    return {
        'factors': {key: factors.get(key) for key in keys},
        'fields': list(buckets['fields'].values()),
        'attrs': list(buckets['attrs'].values()),
        'relations': list(buckets['relations'].values()),
    }


# 规则全集归属（spec §11.4）：下游声明 / 条件未命中 / 本次已评估
SCOPE_EVALUATED = 'evaluated'
SCOPE_NOT_TRIGGERED = 'not_triggered'
SCOPE_DOWNSTREAM = 'downstream'


def scope_of(scenario: str, status: Any) -> str:
    """归属判定的唯一真源；渲染层不得再按场景名/状态自行推导。"""
    if scenario == 'doc_flow':
        return SCOPE_DOWNSTREAM
    if status == 'not_matched':
        return SCOPE_NOT_TRIGGERED
    return SCOPE_EVALUATED


def _scope_rules(node: Dict[str, Any]) -> Any:
    """为 detail.rules 每行补 scope，保持节点自身结构不变。"""
    detail = node.get('detail')
    if not isinstance(detail, dict):
        return detail
    rules = detail.get('rules')
    if not isinstance(rules, list):
        return detail
    scenario = node.get('scenario') or ''
    decorated = dict(detail)
    decorated['rules'] = [
        dict(rule, scope=scope_of(scenario, rule.get('status')))
        if isinstance(rule, dict) else rule
        for rule in rules
    ]
    return decorated


def _default_data_source():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=str(get_meta_db_path()))


class RuleTraceService:
    """单据规则推导（只读）。"""

    def build(self, object_type: str, *, record_id: Any = None,
              data: Optional[Dict[str, Any]] = None,
              scenarios: Optional[Iterable[str]] = None,
              dims: Optional[Dict[str, Any]] = None,
              codes: Optional[Iterable[str]] = None,
              from_state: Any = None, to_state: Any = None,
              customization_context: Any = None,
              data_source: Any = None) -> Dict[str, Any]:
        if registry.get(object_type) is None:
            raise RuleTraceNotFound(f'object_type 未注册: {object_type!r}')

        record = dict(data) if data else None
        if record is None and record_id is not None:
            record = self._load_record(object_type, record_id)
        if record is None:
            raise RuleTraceError('data 或 record_id 必须提供其一')

        factors = dict(dims or {})
        factor_sources: Dict[str, str] = {}
        for field in DIMENSION_FIELDS:
            if (dims or {}).get(field) is not None:
                # 请求显式传入的因子优先，快照需标注来源，避免与单据取值混淆
                factor_sources[field] = 'override'
            elif record.get(field) is not None:
                factors[field] = record.get(field)
                factor_sources[field] = 'record'
            else:
                factor_sources[field] = 'missing'

        selected = self._normalize_scenarios(scenarios)
        ds = data_source or _default_data_source()

        steps: List[Dict[str, Any]] = []
        for scenario in selected:
            produced = self._run_scenario(
                scenario, object_type=object_type, record=record,
                record_id=record_id, factors=factors,
                codes=codes, from_state=from_state, to_state=to_state,
                customization_context=customization_context,
                data_source=ds,
            )
            # sourcing 一次求值产出三段（scope/filter/select）节点
            steps.extend(produced if isinstance(produced, list) else [produced])

        trace_id = uuid.uuid4().hex
        # 截断只影响返回体积，不影响求值：kind_counts 按完整结果统计
        kind_counts = _kind_counts(steps)
        nodes = self._decorate_steps(trace_id, steps)
        return {
            'trace_id': trace_id,
            'object_type': object_type,
            'record_id': record_id,
            'factors': factors,
            'factor_sources': factor_sources,
            'scenarios': nodes,
            'truncated': len(steps) > MAX_TRACE_NODES,
            'node_count': len(nodes),
            'kind_counts': kind_counts,
        }

    @staticmethod
    def _decorate_steps(trace_id: str,
                        steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """补齐运行期节点字段（spec §11.3）。

        L1 不跨对象递归，`parent_id` 恒为 null；`seq` 在同一 trace 内从 1 递增。
        """
        decorated: List[Dict[str, Any]] = []
        for index, step in enumerate(steps[:MAX_TRACE_NODES], start=1):
            node = dict(step)
            node['seq'] = index
            node['node_id'] = f'{trace_id}:{index}'
            node['parent_id'] = None
            # sourcing 节点自带段内 stage（scope/filter/select），其余场景用整场景 stage
            node['stage'] = node.get('stage') or STAGE_MAP.get(
                node.get('scenario'), 'validate')
            node['scope'] = scope_of(node.get('scenario') or '', node.get('decision'))
            node['match'] = _match_of(node)
            node['output'] = _output_of(node)
            node['inputs'] = _inputs_of(node)
            node['detail'] = _scope_rules(node)
            decorated.append(node)
        return decorated

    # ------------------------------------------------------------------
    # 场景分发
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_scenarios(scenarios: Optional[Iterable[str]]) -> List[str]:
        if scenarios is None:
            return list(TRACE_SCENARIOS)
        if isinstance(scenarios, str):
            scenarios = [item.strip() for item in scenarios.split(',') if item.strip()]
        selected = list(scenarios)
        invalid = [item for item in selected if item not in TRACE_SCENARIOS]
        if invalid:
            raise RuleTraceError(
                'scenario 非法: {0}；可选 {1}'.format(invalid, list(TRACE_SCENARIOS)))
        return selected or list(TRACE_SCENARIOS)

    def _run_scenario(self, scenario: str, *, object_type: str,
                      record: Dict[str, Any], record_id: Any,
                      factors: Dict[str, Any], codes: Optional[Iterable[str]],
                      from_state: Any, to_state: Any,
                      data_source: Any,
                      customization_context: Any = None) -> Dict[str, Any]:
        started = time.perf_counter()
        try:
            handler = TRACE_SCENARIO_HANDLERS.get(scenario)
            if handler is None:
                # 未声明 handler 的场景（doc_flow 等）才回落到单据流声明；
                # 声明了 handler 的场景必须有实现（F-3，import 期已断言）。
                result = self._doc_flow(object_type, data_source, started)
            else:
                result = self._run_declared_handler(
                    handler, scenario=scenario, object_type=object_type,
                    record=record, record_id=record_id, factors=factors,
                    codes=codes, from_state=from_state, to_state=to_state,
                    customization_context=customization_context,
                    data_source=data_source, started=started,
                )
        except RuleTraceError:
            raise
        except Exception as e:  # noqa: BLE001 - 推导失败不影响其它场景
            logger.warning('[rule_trace] scenario %s 推导失败: %s', scenario, e)
            return _envelope(
                scenario, 'skipped', reason='trace_failed',
                factors={'error': str(e)},
                elapsed_ms=(time.perf_counter() - started) * 1000, ok=False,
            )
        # sourcing 一次求值产出多段节点，不追加 kind（各自已带 decision）
        if isinstance(result, list):
            return result
        # explainer 返回的信封不含 kind，此处统一补齐归一类别
        result['kind'] = DECISION_KINDS.get(result.get('decision'), 'info')
        return result

    def _run_declared_handler(self, handler: str, *, scenario: str,
                              object_type: str, record: Dict[str, Any],
                              record_id: Any,
                              factors: Dict[str, Any],
                              codes: Optional[Iterable[str]],
                              from_state: Any, to_state: Any,
                              data_source: Any, started: float,
                              customization_context: Any = None
                              ) -> Dict[str, Any]:
        """按场景注册表声明的 handler 调度（唯一分发表，F-3）。"""
        if handler == 'core':
            return self._core_scenario(
                scenario, object_type=object_type, record=record,
                record_id=record_id, from_state=from_state,
                to_state=to_state, data_source=data_source,
            )
        if handler == 'control_parameter':
            return self._control_parameter(record, factors, codes, started)
        if handler == 'line_type':
            return self._line_type(factors, started)
        if handler == 'sourcing':
            # sourcing 一次求值产出三段节点，不复制 resolver 的匹配/排序逻辑
            return self._sourcing(record, factors, data_source, started)
        if handler == 'notification':
            # [notification M8-2 2026-11-16] spec §13.3 已知坑：
            # 不补此分支会落到 _doc_flow，通知场景被静默按单据流求值。
            return self._notification(
                object_type, record, factors, data_source, started)
        if handler == 'integration':
            # [integration_route P1-6 2026-11-18] 事件域出站路由，与通知并列
            return self._integration(
                object_type, record, factors, data_source, started)
        if handler == 'contract_clause':
            # [contract_clause M2 2026-12-03] 条款触发：平台 + 租户规则求值
            return self._contract_clause(record, factors, data_source, started)
        if handler == 'decision_table':
            # [spec-rule-model M4/M9a-3 2026-12-18] 通用决策表 + 变体解析场景
            return self._decision_table(
                object_type, record, factors, data_source, started,
                customization_context=customization_context)
        if handler == 'decision_definition':
            # [spec-rule-model M5/M9a-3 2026-12-18] 命名决策 DAG + 变体解析场景
            return self._decision_definition(
                object_type, record, factors, data_source, started,
                customization_context=customization_context)
        if handler == 'doc_flow':
            return self._doc_flow(object_type, data_source, started)
        raise RuleTraceError(f'场景 handler 未实现: {handler!r}')

    def _contract_clause(self, record: Dict[str, Any],
                         factors: Dict[str, Any], data_source: Any,
                         started: float) -> Dict[str, Any]:
        """合同条款触发场景推导（spec §9.3.4）：stage=publish_gate。

        命中全部适用规则后取 ``required_clause_codes`` 并集；
        无命中语义固定为 ``allow``（不阻断发布）。
        """
        from meta.core.contract_clause_rule_engine import (
            effective_rules, evaluate_codes, explain_rules,
        )
        from meta.core.tenant_context import current_tenant_id

        contract = dict(record or {})
        raw_tenant = factors.get('tenant_id')
        if raw_tenant in (None, ''):
            raw_tenant = contract.get('tenant_id')
        try:
            tenant_id = (int(raw_tenant) if raw_tenant not in (None, '')
                         else current_tenant_id())
        except (TypeError, ValueError):
            tenant_id = current_tenant_id()
        contract_type_id = factors.get('contract_type_id')
        if contract_type_id in (None, ''):
            contract_type_id = contract.get('contract_type_id')
        on_date = contract.get('effective_from') or factors.get('on_date')

        rules = effective_rules(tenant_id, contract_type_id, on_date,
                                data_source)
        rule_dicts = [rule.to_rule_dict() for rule in rules]
        evaluations = explain_rules(contract, rule_dicts)
        codes = evaluate_codes(contract, rule_dicts)
        matched = [item for item in evaluations if item.get('matched')]
        detail = {
            'rules': evaluations,
            'required_clause_codes': codes,
            'overridden': [item['rule_key'] for item in evaluations
                           if item.get('overridden')],
            'no_hit_policy': 'allow',
        }
        base_factors = {
            'contract_type_id': contract_type_id,
            'contract_amount': contract.get('amount')
            or factors.get('contract_amount'),
            'currency': contract.get('currency') or factors.get('currency'),
            'org_id': contract.get('org_id') or factors.get('org_id'),
        }
        if matched:
            verdict, reason = 'matched', ''
        elif evaluations:
            verdict, reason = 'not_matched', ''
        else:
            verdict, reason = 'not_matched', 'no_rules'
        return _envelope(
            'contract_clause', verdict,
            rule_id=matched[0]['rule_key'] if matched else None,
            source='contract_clause', reason=reason, factors=base_factors,
            detail=detail, stage='publish_gate',
            elapsed_ms=(time.perf_counter() - started) * 1000)

    def _decision_table(self, object_type: str, record: Dict[str, Any],
                        factors: Dict[str, Any], data_source: Any,
                        started: float,
                        customization_context: Any = None) -> Dict[str, Any]:
        """决策表场景推导（M4/M9a-3）：变体解析 → 候选行 → 命中行 → decisions。"""
        from meta.core.decision_table_compiler import serialize_evaluation
        from meta.core.rule_customization import (
            VariantResolutionError,
            resolve_variant,
        )
        from meta.core.rule_keys import decision_table_key
        from meta.services.decision_table_service import DecisionTableService

        service = DecisionTableService(data_source)
        eval_context = (
            {'customization_context': customization_context}
            if customization_context is not None else None)
        requested = str(
            factors.get('table_code') or factors.get('code') or '').strip()
        items: List[Dict[str, Any]] = []
        skipped_summaries: List[Dict[str, Any]] = []
        customizations: List[Dict[str, Any]] = []
        if requested:
            resolved_code = requested
            resolution_payload = None
            if customization_context is not None:
                try:
                    resolution = resolve_variant(
                        'decision_table', requested, customization_context,
                        data_source=data_source)
                except VariantResolutionError as exc:
                    return _envelope(
                        'decision_table', 'skipped',
                        source='db:decision_tables',
                        reason='[%s] %s' % (exc.code, exc.message),
                        factors=dict(factors),
                        detail={
                            'tables': [], 'candidates': [],
                            'customization': {
                                'error_code': exc.code,
                                'reason': exc.message,
                                'base_key': requested,
                            },
                        },
                        stage='calc',
                        elapsed_ms=(time.perf_counter() - started) * 1000)
                resolved_code = resolution.resolved_key
                resolution_payload = resolution.to_dict()
                customizations.append(resolution_payload)
            try:
                compiled = service.get_compiled(resolved_code)
            except Exception as exc:  # noqa: BLE001
                return _envelope(
                    'decision_table', 'not_declared', source='db:decision_tables',
                    reason=str(exc), factors=dict(factors),
                    detail={'tables': [], 'candidates': []}, stage='calc',
                    elapsed_ms=(time.perf_counter() - started) * 1000)
            items.append({
                'compiled': compiled,
                'requested_table_code': requested,
                'customization': resolution_payload,
            })
        else:
            compiled_list = service.list_active_for_object(object_type)
            if not compiled_list:
                return _envelope(
                    'decision_table', 'not_declared',
                    source='db:decision_tables',
                    reason='no_active_decision_tables', factors=dict(factors),
                    detail={'tables': [], 'candidates': []}, stage='calc',
                    elapsed_ms=(time.perf_counter() - started) * 1000)
            if customization_context is None:
                items = [{
                    'compiled': compiled,
                    'requested_table_code': compiled['table'].get('code'),
                    'customization': None,
                } for compiled in compiled_list]
            else:
                seen = set()
                for compiled in compiled_list:
                    base_code = str(compiled['table'].get('code') or '')
                    try:
                        resolution = resolve_variant(
                            'decision_table', base_code,
                            customization_context,
                            data_source=data_source)
                    except VariantResolutionError as exc:
                        skipped_summaries.append({
                            'table_code': base_code,
                            'decision': 'skipped',
                            'matched': False,
                            'error_code': exc.code,
                            'reason': exc.message,
                            'selected_count': 0,
                        })
                        continue
                    resolved_code = resolution.resolved_key
                    if resolved_code in seen:
                        continue
                    seen.add(resolved_code)
                    customizations.append(resolution.to_dict())
                    try:
                        resolved_compiled = service.get_compiled(resolved_code)
                    except Exception as exc:  # noqa: BLE001
                        skipped_summaries.append({
                            'table_code': base_code,
                            'decision': 'skipped',
                            'matched': False,
                            'reason': str(exc),
                            'selected_count': 0,
                        })
                        continue
                    items.append({
                        'compiled': resolved_compiled,
                        'requested_table_code': base_code,
                        'customization': resolution.to_dict(),
                    })
        table_summaries: List[Dict[str, Any]] = list(skipped_summaries)
        candidates: List[Dict[str, Any]] = []
        decisions: List[Any] = []
        explain: List[Any] = []
        any_hit = False
        for item in items:
            compiled = item['compiled']
            table_code = compiled['table'].get('code')
            try:
                if eval_context is not None:
                    raw = service.evaluate_compiled(
                        compiled, record, context=eval_context)
                else:
                    raw = service.evaluate_compiled(compiled, record)
            except Exception as exc:  # noqa: BLE001
                table_summaries.append({
                    'table_code': table_code, 'decision': 'skipped',
                    'matched': False, 'reason': str(exc), 'selected_count': 0,
                })
                continue
            payload = serialize_evaluation(raw)
            matched = bool(payload.get('selected'))
            any_hit = any_hit or matched
            decisions.extend(payload.get('decisions') or [])
            explain.extend(payload.get('explain') or [])
            for candidate in payload.get('candidates') or []:
                row = dict(candidate)
                row['table_code'] = table_code
                candidates.append(row)
            summary = {
                'table_code': table_code,
                'decision': payload.get('decision'),
                'decision_type': payload.get('decision_type'),
                'matched': matched,
                'selected_count': len(payload.get('selected') or []),
            }
            if item['requested_table_code'] and (
                    item['requested_table_code'] != table_code):
                summary['requested_table_code'] = item['requested_table_code']
            if item['customization'] is not None:
                summary['customization'] = item['customization']
            table_summaries.append(summary)
        first_code = (items[0]['compiled']['table'].get('code')
                      if items else (requested or None))
        detail: Dict[str, Any] = {
            'tables': table_summaries,
            'candidates': candidates,
            'decisions': decisions,
            'explain': explain,
        }
        if customizations:
            detail['customization'] = (
                customizations[0] if len(customizations) == 1
                else customizations)
        return _envelope(
            'decision_table', 'applied' if any_hit else 'not_matched',
            rule_id=decision_table_key(first_code) if first_code else None,
            source='db:decision_tables',
            reason='' if any_hit else 'no_entry_matched',
            factors={'object_type': object_type, **dict(factors or {})},
            detail=detail,
            stage='calc',
            elapsed_ms=(time.perf_counter() - started) * 1000)

    @staticmethod
    def _applicable_definition_keys(runtime: Any, object_type: str,
                                    data_source: Any) -> List[str]:
        from meta.core.tenant_sql_guard import tenant_scoped_query

        table_to_obj: Dict[str, str] = {}
        try:
            rows = tenant_scoped_query(
                data_source,
                'SELECT code, object_id FROM decision_tables', ()) or []
            table_to_obj = {
                str(row.get('code') or ''): str(row.get('object_id') or '')
                for row in rows
            }
        except Exception:  # noqa: BLE001 - 旧库/无表时仅按对象列匹配
            table_to_obj = {}
        keys: List[str] = []
        for key in runtime.active_definition_keys():
            definition = runtime.definition(key) or {}
            if isinstance(definition, dict):
                source_object = definition.get('source_object_id')
                table_code = definition.get('source_table_code')
            else:
                source_object = getattr(definition, 'source_object_id', None)
                table_code = getattr(definition, 'source_table_code', None)
            if source_object == object_type:
                keys.append(key)
            elif table_code and table_to_obj.get(str(table_code)) == object_type:
                keys.append(key)
        return keys

    def _decision_definition(self, object_type: str, record: Dict[str, Any],
                             factors: Dict[str, Any], data_source: Any,
                             started: float,
                             customization_context: Any = None
                             ) -> Dict[str, Any]:
        """命名决策场景推导（M5/M9a-3）：变体解析 + 请求级缓存求值。"""
        from meta.core.decision_runtime import (
            DecisionContext,
            DecisionRuntime,
            DecisionRuntimeError,
        )
        from meta.core.rule_keys import decision_definition_key

        runtime = DecisionRuntime(ds=data_source)
        requested = str(
            factors.get('decision_key') or factors.get('key') or '').strip()
        if requested:
            keys = [requested]
        else:
            keys = self._applicable_definition_keys(
                runtime, object_type, data_source)
        if not keys:
            return _envelope(
                'decision_definition', 'not_declared',
                source='db:decision_definitions',
                reason='no_active_decision_definitions',
                factors={'object_type': object_type, **dict(factors or {})},
                detail={'definitions': [], 'warnings': []}, stage='calc',
                elapsed_ms=(time.perf_counter() - started) * 1000)
        dc = DecisionContext()
        summaries: List[Dict[str, Any]] = []
        errors: List[DecisionRuntimeError] = []
        any_hit = False
        customizations: List[Dict[str, Any]] = []
        for key in keys:
            eval_kwargs: Dict[str, Any] = {'decision_context': dc}
            if customization_context is not None:
                eval_kwargs['customization_context'] = customization_context
            try:
                result = runtime.evaluate(key, record, **eval_kwargs)
            except DecisionRuntimeError as exc:
                errors.append(exc)
                summaries.append({
                    'key': key, 'decision': 'skipped',
                    'matched': False, 'error_code': exc.code,
                    'reason': exc.message,
                })
                continue
            matched = bool(result.get('matched'))
            any_hit = any_hit or matched
            summary = {
                'key': key,
                'decision': result.get('decision'),
                'matched': matched,
                'outputs': result.get('outputs'),
                'unmatched_reason': result.get('unmatched_reason'),
                'warnings': result.get('warnings') or [],
            }
            if result.get('customization') is not None:
                summary['customization'] = result.get('customization')
                summary['resolved_key'] = result.get('decision_key')
                customizations.append(result.get('customization'))
            summaries.append(summary)
        if errors and not any_hit:
            decision = 'skipped'
            reason = errors[0].code
        else:
            decision = 'applied' if any_hit else 'not_matched'
            reason = '' if any_hit else 'no_decision_matched'
        first_resolved = (summaries[0].get('resolved_key')
                          if summaries else None) or keys[0]
        detail: Dict[str, Any] = {
            'definitions': summaries,
            'warnings': [
                warning for item in summaries
                for warning in (item.get('warnings') or [])
            ],
        }
        if customizations:
            detail['customization'] = (
                customizations[0] if len(customizations) == 1
                else customizations)
        return _envelope(
            'decision_definition', decision,
            rule_id=decision_definition_key(first_resolved),
            source='db:decision_definitions', reason=reason,
            factors={'object_type': object_type, **dict(factors or {})},
            detail=detail,
            stage='calc',
            elapsed_ms=(time.perf_counter() - started) * 1000)

    def _core_scenario(self, scenario: str, *, object_type: str,
                       record: Dict[str, Any], record_id: Any,
                       from_state: Any, to_state: Any,
                       data_source: Any) -> Dict[str, Any]:
        from meta.core.rule_explainer import explain

        if scenario == 'default':
            return explain(object_type, 'default', data=record,
                           data_source=data_source)
        if scenario == 'state_transition':
            state_field = factors_state_field(record)
            current_state = from_state if from_state is not None \
                else record.get(state_field)
            if to_state is None:
                # 详情页静态回溯没有目标状态 ⇒ 无流转可推导，按 skipped 呈现，
                # 与 control_parameter 的 no_codes_requested 同口径（不报错）
                return _envelope(
                    'state_transition', 'skipped', source='db',
                    reason='no_transition_context',
                    factors={'state_field': state_field,
                             'from_state': current_state},
                )
            return explain(
                object_type, 'state_transition',
                state_field=state_field,
                from_state=current_state,
                to_state=to_state,
            )
        return explain(object_type, 'approval', record_id=record_id,
                       data_source=data_source)

    def _control_parameter(self, record: Dict[str, Any],
                           factors: Dict[str, Any],
                           codes: Optional[Iterable[str]],
                           started: float) -> Dict[str, Any]:
        from meta.core.control_parameter_service import (
            get_control_parameter_resolver,
        )

        requested = list(codes or [])
        if not requested:
            return _envelope(
                'control_parameter', 'skipped', source='db',
                reason='no_codes_requested', factors=dict(factors),
                elapsed_ms=(time.perf_counter() - started) * 1000,
            )

        resolver = get_control_parameter_resolver()
        chain = [resolver.explain(code, factors) for code in requested]
        missing = [entry['code'] for entry in chain
                   if entry.get('source', {}).get('type') == 'missing']
        # [v1.8 2026-11-07] chain 恒非空，原实现「有请求即 resolved」会误报；
        # 全部编码都没取到值时必须如实报告 missing。
        if missing and len(missing) == len(requested):
            decision, reason = 'missing', 'all_codes_missing'
        elif missing:
            decision, reason = 'resolved', 'partially_resolved'
        else:
            decision, reason = 'resolved', 'resolved'
        return _envelope(
            'control_parameter', decision,
            rule_id=control_parameter_codes_key(requested),
            source='db', reason=reason,
            factors=dict(factors),
            detail={'codes': requested, 'missing': missing, 'chain': chain},
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )

    def _line_type(self, factors: Dict[str, Any], started: float) -> Dict[str, Any]:
        from meta.core.hook_registry import get_hook
        get_line_type_resolver = get_hook('line_type.resolver')

        doc_type_id = factors.get('document_type_id')
        if doc_type_id is None:
            return _envelope(
                'line_type', 'skipped', source='db',
                reason='document_type_id_missing', factors=dict(factors),
                elapsed_ms=(time.perf_counter() - started) * 1000,
            )

        result = get_line_type_resolver().explain(
            doc_type_id, factors.get('item_group_id'))
        return _envelope(
            'line_type', 'resolved' if result.get('line_type_id') is not None
            else 'missing',
            rule_id=line_type_key(doc_type_id, factors.get('item_group_id')),
            source='db', reason=str(result.get('source') or 'missing'),
            factors=dict(factors),
            detail=result,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )

    def _sourcing(self, record: Dict[str, Any], factors: Dict[str, Any],
                  data_source: Any, started: float) -> List[Dict[str, Any]]:
        """sourcing trace 适配器（FR-005）：只映射 explain 三段，不重算匹配。"""
        from meta.core.hook_registry import get_hook

        sourcing = get_hook('sourcing.service')
        item_id = _first_value(factors.get('item_id'), record.get('item_id'))
        dest_org_id = _first_value(
            factors.get('dest_org_id'), record.get('dest_org_id'),
            record.get('org_id'))
        usage = _first_value(factors.get('usage'), record.get('usage'))
        eval_date = _first_value(
            factors.get('eval_date'), record.get('eval_date'), record.get('date'))
        factors_snapshot = {
            'dest_org_id': dest_org_id,
            'item_id': item_id,
            'usage': usage,
            'eval_date': eval_date,
        }
        if item_id is None or dest_org_id is None or usage is None:
            return self._sourcing_skipped_chain(
                'invalid_input', factors_snapshot, started, rule_key=None)

        spec = {
            'item_id': item_id,
            'dest_org_id': dest_org_id,
            'usage': usage,
            'date': eval_date,
            'dest_location_id': _first_value(
                record.get('dest_location_id'), factors.get('dest_location_id')),
        }
        try:
            resolved = sourcing.SourcingResolver(data_source).resolve(spec)
        except sourcing.SourcingError as exc:
            return self._sourcing_failure(exc, factors_snapshot, started)

        elapsed = (time.perf_counter() - started) * 1000
        segments = {
            str(seg.get('step')): seg
            for seg in (resolved.get('explain') or [])
            if isinstance(seg, dict)
        }
        rule_code = resolved.get('rule_code')
        rule_key = sourcing_key(str(rule_code)) if rule_code else None
        scope_seg = segments.get('assignment') or {}
        filter_seg = segments.get('line_filter') or {}
        pick_seg = segments.get('line_pick') or {}
        return [
            _envelope(
                'sourcing', 'matched', rule_id=rule_key, source='db',
                reason='scope_matched', factors=dict(factors_snapshot),
                stage='scope', elapsed_ms=elapsed,
                detail={
                    'stage': 'assignment',
                    'hit': scope_seg.get('hit'),
                    'candidates': scope_seg.get('candidates') or [],
                },
            ),
            _envelope(
                'sourcing', 'matched', rule_id=rule_key, source='db',
                reason='lines_qualified', factors=dict(factors_snapshot),
                stage='filter',
                detail={
                    'stage': 'line_filter',
                    'kept': filter_seg.get('kept') or [],
                    'dropped': filter_seg.get('dropped') or [],
                },
            ),
            _envelope(
                'sourcing', 'hit', rule_id=rule_key, source='db',
                reason='source_selected', factors=dict(factors_snapshot),
                stage='select',
                detail={
                    'stage': 'line_pick',
                    'line_id': resolved.get('line_id'),
                    'fixed': pick_seg.get('fixed'),
                    'rank': pick_seg.get('rank'),
                    'source_type': resolved.get('source_type'),
                    'source_org_id': resolved.get('source_org_id'),
                    'source_location_id': resolved.get('source_location_id'),
                    'supplier_party_id': resolved.get('supplier_party_id'),
                    'supply_mode': resolved.get('supply_mode'),
                    'assignment_id': resolved.get('assignment_id'),
                    'specificity_rank': resolved.get('specificity_rank'),
                    'evaluated_at': resolved.get('evaluated_at'),
                },
            ),
        ]

    def _sourcing_failure(self, exc: Any, factors_snapshot: Dict[str, Any],
                          started: float) -> List[Dict[str, Any]]:
        """SourcingError → 统一信封；原因分类以 resolver 的 explain 为准。"""
        from meta.core.hook_registry import get_hook

        sourcing = get_hook('sourcing.service')

        explain = (exc.extra or {}).get('explain') or []
        segments = {
            str(seg.get('step')): seg
            for seg in explain if isinstance(seg, dict)
        }
        scope_seg = segments.get('assignment') or {}
        assignment = scope_seg.get('hit') or {}
        rule_code = assignment.get('rule_code')
        rule_key = sourcing_key(str(rule_code)) if rule_code else None
        elapsed = (time.perf_counter() - started) * 1000

        if exc.code == sourcing.SOURCING_NO_ASSIGNMENT:
            return [
                _envelope(
                    'sourcing', 'not_matched', source='db',
                    reason='scope_mismatch', skip_reason='scope_mismatch',
                    factors=dict(factors_snapshot), stage='scope',
                    detail={
                        'stage': 'assignment', 'candidates': [],
                        'supply_mode': (exc.extra or {}).get('supply_mode'),
                    },
                    elapsed_ms=elapsed,
                ),
                self._sourcing_skipped(
                    'filter', 'upstream_miss', factors_snapshot, rule_key),
                self._sourcing_skipped(
                    'select', 'upstream_miss', factors_snapshot, rule_key),
            ]

        dropped = (segments.get('line_filter') or {}).get('dropped') or []
        raw_reason = dropped[0].get('reason') if dropped else None
        if exc.code == sourcing.SOURCING_MODE_CONFLICT:
            skip_reason = 'mode_conflict'
        elif dropped:
            skip_reason = _SOURCING_REASON_CODES.get(
                str(raw_reason or ''), 'other')
        else:
            skip_reason = ('invalid_input'
                           if exc.code == sourcing.SOURCING_INVALID_PARAM
                           else 'other')
        return [
            _envelope(
                'sourcing', 'matched' if assignment else 'skipped',
                rule_id=rule_key, source='db',
                reason='scope_matched' if assignment else skip_reason,
                skip_reason=None if assignment else skip_reason,
                factors=dict(factors_snapshot), stage='scope',
                detail={
                    'stage': 'assignment',
                    'hit': assignment or None,
                    'candidates': scope_seg.get('candidates') or [],
                },
                elapsed_ms=elapsed,
            ),
            _envelope(
                'sourcing', 'miss' if dropped else 'skipped',
                rule_id=rule_key, source='db',
                reason=str(raw_reason or skip_reason), skip_reason=skip_reason,
                factors=dict(factors_snapshot), stage='filter',
                detail={
                    'stage': 'line_filter', 'kept': [],
                    'dropped': dropped, 'raw_reason': raw_reason,
                },
            ),
            self._sourcing_skipped(
                'select', 'upstream_skip', factors_snapshot, rule_key),
        ]

    @staticmethod
    def _sourcing_skipped(stage: str, reason: str,
                          factors_snapshot: Dict[str, Any],
                          rule_key: Optional[str]) -> Dict[str, Any]:
        return _envelope(
            'sourcing', 'skipped', rule_id=rule_key, source='db',
            reason=reason, skip_reason=reason,
            factors=dict(factors_snapshot), stage=stage,
        )

    def _sourcing_skipped_chain(self, reason: str,
                                factors_snapshot: Dict[str, Any],
                                started: float,
                                rule_key: Optional[str]) -> List[Dict[str, Any]]:
        """入参不足：三段全部标记跳过，不触碰 resolver。"""
        elapsed = (time.perf_counter() - started) * 1000
        nodes = [
            _envelope(
                'sourcing', 'skipped', rule_id=rule_key, source='db',
                reason=reason, skip_reason=reason,
                factors=dict(factors_snapshot), stage='scope',
                detail={'stage': 'assignment', 'error': reason},
                elapsed_ms=elapsed,
            ),
        ]
        nodes.append(self._sourcing_skipped(
            'filter', 'upstream_skip', factors_snapshot, rule_key))
        nodes.append(self._sourcing_skipped(
            'select', 'upstream_skip', factors_snapshot, rule_key))
        return nodes

    def _notification(self, object_type: str, record: Dict[str, Any],
                      factors: Dict[str, Any], data_source: Any,
                      started: float) -> Dict[str, Any]:
        """通知路由场景推导（spec §13.8）：必须出现 stage=notify 节点。"""
        from meta.core.notification_rule_evaluator import evaluate

        elapsed_ms = (time.perf_counter() - started) * 1000
        event_name = (factors.get('event_name')
                      or record.get('event_name')
                      or record.get('event_type'))
        org_id = factors.get('org_id', record.get('org_id'))
        base_factors = {
            'object_type': object_type,
            'event_name': event_name,
            'org_id': org_id,
        }
        if not event_name:
            return _envelope(
                'notification', 'skipped', source='bo_yaml',
                reason='event_name_missing', factors=base_factors,
                detail={'rules': [], 'routing': None,
                        'suppress_reason': 'event_name_missing'},
                stage='notify', skip_reason='event_name_missing',
                elapsed_ms=elapsed_ms)

        event = dict(record or {})
        event.update(base_factors)
        decision = evaluate(event, object_type=object_type,
                            data_source=data_source)
        detail = {
            'routing': decision.routing,
            'suppress_reason': decision.suppress_reason,
            'rules': decision.evaluations,
        }
        if decision.send:
            verdict, reason = 'matched', ''
        elif decision.matched:
            verdict = 'skipped'
            reason = decision.suppress_reason or 'suppressed'
        else:
            verdict, reason = 'not_matched', (decision.suppress_reason or '')
        return _envelope(
            'notification', verdict, rule_id=decision.rule_key or None,
            source='bo_yaml', reason=reason, factors=base_factors,
            detail=detail, stage='notify', elapsed_ms=elapsed_ms)

    def _integration(self, object_type: str, record: Dict[str, Any],
                     factors: Dict[str, Any], data_source: Any,
                     started: float) -> Dict[str, Any]:
        """集成出站路由场景推导（spec §6.6）：必须出现 stage=route 节点。

        记录按 ``new_values`` / ``payload`` 双重铺平，与派发期事件结构一致；
        未命中原因走 G-5 闭集，映射缺键（G-9）以 ``mapping_incomplete`` 呈现。
        """
        from meta.core.integration_route_evaluator import evaluate

        elapsed_ms = (time.perf_counter() - started) * 1000
        event_name = (factors.get('event_name')
                      or record.get('event_name')
                      or record.get('event_type'))
        base_factors = {
            'object_type': object_type,
            'event_name': event_name,
            'connection_id': factors.get('connection_id'),
        }
        if not event_name:
            return _envelope(
                'integration_route', 'skipped', source='integration',
                reason='event_name_missing', factors=base_factors,
                detail={'rules': [], 'targets': [], 'decisions': [],
                        'skip_reason': 'event_name_missing'},
                stage='route', skip_reason='event_name_missing',
                elapsed_ms=elapsed_ms)

        event = {
            'object_type': object_type,
            'event_type': event_name,
            'changed_fields': factors.get('changed_fields'),
            'new_values': dict(record or {}),
            'payload': dict(record or {}),
        }
        plan = evaluate(event, data_source=data_source)
        detail = {
            'rules': plan.evaluations,
            'targets': plan.targets,
            'decisions': [item.as_dict() for item in plan.decisions],
            'skip_reason': plan.skip_reason,
            'duplicates': plan.duplicates,
        }
        rule_id = plan.decisions[0].rule_key if plan.decisions else None
        if plan.decisions:
            verdict, reason = 'matched', ''
        elif plan.matched:
            verdict, reason = 'skipped', (plan.skip_reason or 'skipped')
        else:
            verdict, reason = 'not_matched', (plan.skip_reason or '')
        return _envelope(
            'integration_route', verdict, rule_id=rule_id,
            source='integration', reason=reason, factors=base_factors,
            detail=detail, stage='route', skip_reason=plan.skip_reason,
            elapsed_ms=elapsed_ms)

    def _doc_flow(self, object_type: str, data_source: Any,
                  started: float) -> Dict[str, Any]:
        from meta.core.doc_flow_node_groups import build_node_groups, node_group_detail
        from meta.core.rule_provider import (
            ensure_doc_flow_rule_table, list_doc_flow_rules,
        )

        # 规则表可能由旧版本建过（缺 target_qty_field 等列）；
        # 启动期未声明 doc_flow 的应用不会触发建表/加列，这里幂等兜底一次。
        ensure_doc_flow_rule_table(data_source)
        all_rules = list_doc_flow_rules(data_source)
        rules = [
            rule for rule in all_rules
            if rule.get('source_bo') == object_type and rule.get('status') == 'active'
        ]
        detail: Dict[str, Any] = {
            'rules': [
                {
                    'rule_id': rule.get('rule_id'),
                    'target_bo': rule.get('target_bo'),
                    'pool': rule.get('pool'),
                    'status': rule.get('status'),
                }
                for rule in rules
            ],
        }
        # FR-013：头/行/计划行都能看到所属节点组；decision/reason 保持原口径。
        node_group = node_group_detail(build_node_groups(all_rules), object_type)
        if node_group:
            detail['node_group'] = node_group

        return _envelope(
            'doc_flow', 'declared' if rules else 'not_declared', source='db',
            reason='doc_flow_declared' if rules else 'no_doc_flow_rule',
            factors={'source_bo': object_type},
            detail=detail,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )

    # ------------------------------------------------------------------
    # 记录装载
    # ------------------------------------------------------------------

    @staticmethod
    def _load_record(object_type: str, record_id: Any) -> Dict[str, Any]:
        from meta.core.bo_framework import bo_framework

        result = bo_framework.read(object_type, record_id)
        if not getattr(result, 'success', False):
            raise RuleTraceNotFound(
                getattr(result, 'message', None) or '记录不存在')
        data = getattr(result, 'data', None)
        if not isinstance(data, dict):
            raise RuleTraceNotFound('记录不存在')
        return data


def factors_state_field(record: Dict[str, Any]) -> str:
    """单据状态字段名（缺省 status，兼容 state / doc_status）。"""
    for candidate in ('status', 'state', 'doc_status'):
        if candidate in record:
            return candidate
    return 'status'


_default_service: Optional[RuleTraceService] = None


def get_rule_trace_service() -> RuleTraceService:
    global _default_service
    if _default_service is None:
        _default_service = RuleTraceService()
    return _default_service