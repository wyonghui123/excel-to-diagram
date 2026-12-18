# -*- coding: utf-8 -*-
"""命名决策运行期（spec-rule-model-evolution §9.5 / FR-006 / M5）。

口径:
  - 定义图显式：``decision_definitions`` + 子表 ``decision_dependencies``；
  - 校验并线性化一次：缺 key / 停用 / 成环 → 稳定错误码失败；
  - 拓扑序稳定：入度为 0 的节点按 key 升序；
  - 请求级缓存（``DecisionContext``）只活在同一请求内，不跨请求缓存可变数据；
  - 结果以受控事实路径 ``decisions.<key>.<field>`` 暴露给 rule_predicate；
    未声明输出字段 / 不存在键 → 返回未命中并记录 ``DECISION_FACT_UNKNOWN``。
"""
from __future__ import annotations

import copy
import dataclasses
import heapq
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from meta.core.models import registry

DECISION_DEP_UNKNOWN = 'DECISION_DEP_UNKNOWN'
DECISION_DEP_CYCLE = 'DECISION_DEP_CYCLE'
DECISION_DEP_DISABLED = 'DECISION_DEP_DISABLED'
DECISION_DEF_NOT_FOUND = 'DECISION_DEF_NOT_FOUND'
DECISION_DEF_DISABLED = 'DECISION_DEF_DISABLED'
DECISION_FACT_UNKNOWN = 'DECISION_FACT_UNKNOWN'
DECISION_RUNTIME_SOURCE_UNKNOWN = 'DECISION_RUNTIME_SOURCE_UNKNOWN'
DECISION_RUNTIME_SOURCE_UNSUPPORTED = 'DECISION_RUNTIME_SOURCE_UNSUPPORTED'

VALID_SOURCE_KINDS = ('decision_table', 'rule_set')

#: rule_set 来源按规则类型声明的输出字段（封闭集合）
RULE_SET_OUTPUT_FIELDS: Dict[str, Set[str]] = {
    'validation': {'matched', 'decision', 'ok', 'findings'},
    'default': {'matched', 'decision', 'ok', 'fields'},
}
RULE_SET_DEFAULT_OUTPUT_FIELDS: Set[str] = {'matched', 'decision', 'ok', 'value'}

_RESULT_SENTINEL = object()


class DecisionRuntimeError(ValueError):
    """命名决策运行期错误（携带稳定 code）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__('[%s] %s' % (code, message))


@dataclass
class DecisionContext:
    """请求级决策结果缓存（不跨请求共享）。"""
    results: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    events: List[Dict[str, Any]] = field(default_factory=list)

    def has(self, key: str) -> bool:
        return key in self.results

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        return self.results.get(key)

    def set(self, key: str, value: Mapping[str, Any]) -> None:
        self.results[key] = dict(value)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _status(definition: Any) -> str:
    return str(_get(definition, 'status', 'active') or 'active').strip().lower()


def _key(definition: Any) -> str:
    return str(_get(definition, 'key', '') or '').strip()


def _fingerprint(definition: Any) -> str:
    return '|'.join([
        str(_get(definition, 'id', '') or ''),
        str(_get(definition, 'version', '') or ''),
        str(_get(definition, 'status', '') or ''),
    ])


def normalize_definitions(definitions: Iterable[Any]) -> Dict[str, Any]:
    """把定义列表归一为 key → 定义（同 key 优先 active，其次 draft，再取末条）。"""
    chosen: Dict[str, Any] = {}
    rank = {'active': 3, 'draft': 2, 'inactive': 1}
    for item in definitions:
        key = _key(item)
        if not key:
            continue
        current = chosen.get(key)
        if current is None:
            chosen[key] = item
            continue
        if rank.get(_status(item), 0) > rank.get(_status(current), 0):
            chosen[key] = item
    return chosen


def normalize_dependencies(dependencies: Any) -> Dict[str, List[str]]:
    """接受 {key: [dep,...]} 或 [{'decision_key', 'depends_on_key', 'seq'}]。"""
    graph: Dict[str, List[str]] = {}
    if isinstance(dependencies, Mapping):
        for key, deps in dependencies.items():
            ordered = []
            for dep in deps or []:
                if isinstance(dep, Mapping):
                    dep_key = str(dep.get('depends_on_key') or '').strip()
                    seq = dep.get('seq') or 0
                else:
                    dep_key = str(dep or '').strip()
                    seq = 0
                if dep_key:
                    ordered.append((int(seq or 0), dep_key))
            ordered.sort(key=lambda item: (item[0], item[1]))
            graph[str(key)] = [dep for _, dep in ordered]
        return graph
    for row in dependencies or []:
        if not isinstance(row, Mapping):
            continue
        owner = str(row.get('decision_key') or row.get('key') or '').strip()
        dep_key = str(row.get('depends_on_key') or '').strip()
        if not owner or not dep_key:
            continue
        graph.setdefault(owner, []).append(dep_key)
    return graph


def linearize(
        definitions: Mapping[str, Any],
        dependencies: Mapping[str, Sequence[str]],
        *, allow_statuses: Sequence[str] = ('active',),
        require_dep_active: bool = True) -> List[str]:
    """校验定义图并返回稳定拓扑序（入度 0 按 key 升序）。

    Raises:
        DecisionRuntimeError: DECISION_DEP_UNKNOWN / DECISION_DEP_DISABLED /
            DECISION_DEP_CYCLE
    """
    keys = sorted(definitions.keys())
    deps_map: Dict[str, List[str]] = {}
    for key in keys:
        deps: List[str] = []
        for dep in dependencies.get(key) or []:
            dep = str(dep or '').strip()
            if not dep or dep in deps:
                continue
            if dep == key:
                raise DecisionRuntimeError(
                    DECISION_DEP_CYCLE, '命名决策 %s 不能依赖自身' % key)
            if dep not in definitions:
                raise DecisionRuntimeError(
                    DECISION_DEP_UNKNOWN,
                    '命名决策 %s 依赖的 %s 不存在' % (key, dep))
            if require_dep_active and dep not in allow_statuses:
                if _status(definitions.get(dep)) not in allow_statuses:
                    raise DecisionRuntimeError(
                        DECISION_DEP_DISABLED,
                        '命名决策 %s 依赖的 %s 状态不可用(%s)'
                        % (key, dep, _status(definitions.get(dep))))
            deps.append(dep)
        deps_map[key] = deps

    indegree = {key: len(deps_map[key]) for key in keys}
    dependents: Dict[str, List[str]] = {key: [] for key in keys}
    for key in keys:
        for dep in deps_map[key]:
            dependents[dep].append(key)
    ready = [key for key in keys if indegree[key] == 0]
    heapq.heapify(ready)
    order: List[str] = []
    while ready:
        node = heapq.heappop(ready)
        order.append(node)
        for nxt in sorted(dependents.get(node) or []):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(ready, nxt)
    if len(order) != len(keys):
        leftover = sorted(key for key in keys if indegree[key] > 0)
        raise DecisionRuntimeError(
            DECISION_DEP_CYCLE,
            '命名决策依赖成环: %s' % ', '.join(leftover))
    return order


def validate_definition_graph(definitions: Iterable[Any],
                              dependencies: Any) -> List[str]:
    """对外静态校验入口（发布门禁 / 审计工具 / 启动加载共用）。"""
    normalized = normalize_definitions(definitions)
    deps_graph = normalize_dependencies(dependencies)
    return linearize(
        normalized, deps_graph,
        allow_statuses=('active', 'draft'), require_dep_active=True)


def _to_jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _to_jsonable(dataclasses.asdict(value))
    if isinstance(value, Mapping):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_jsonable(item) for item in value]
    if hasattr(value, 'to_dict'):
        try:
            return _to_jsonable(value.to_dict())
        except Exception:  # noqa: BLE001
            return str(value)
    if hasattr(value, '__dict__'):
        return _to_jsonable(vars(value))
    return str(value)


def _extract_decisions_fields(node: Any, refs: Set[str]) -> None:
    if isinstance(node, Mapping):
        children = node.get('children')
        if children is None:
            children = node.get('conditions')
        if isinstance(children, (list, tuple)):
            for child in children:
                _extract_decisions_fields(child, refs)
            return
        field_id = node.get('field_id', node.get('field'))
        if isinstance(field_id, str) and field_id.startswith('decisions.'):
            refs.add(field_id)
    elif isinstance(node, (list, tuple)):
        for child in node:
            _extract_decisions_fields(child, refs)


def _split_decision_field(field_id: str,
                          known_keys: Iterable[str]) -> Tuple[Optional[str], Tuple[str, ...]]:
    rest = field_id[len('decisions.'):] if field_id.startswith('decisions.') else field_id
    parts = rest.split('.') if rest else []
    known = set(known_keys)
    for split in range(len(parts), 0, -1):
        key = '.'.join(parts[:split])
        if key in known:
            return key, tuple(parts[split:])
    return None, tuple(parts)


def _output_fields_for_table(compiled: Mapping[str, Any]) -> Set[str]:
    decision_type = (compiled.get('table') or {}).get('decision_type')
    base = {'matched', 'decision'}
    if decision_type == 'validation':
        base |= {'ok', 'findings'}
        for entry in compiled.get('entries') or []:
            output = entry.get('output') or {}
            for key in ('code', 'severity', 'disposition', 'message', 'field'):
                if key in output:
                    base.add(key)
    elif decision_type == 'default':
        base |= {'fields'}
        for entry in compiled.get('entries') or []:
            for field_id in (entry.get('output') or {}).get('fields', {}) or {}:
                base.add(str(field_id))
    elif decision_type == 'integration_route':
        base |= {'rule_key', 'targets', 'payload_keys', 'failure_action',
                 'idempotency', 'explain'}
        for entry in compiled.get('entries') or []:
            output = entry.get('output') or {}
            base.update(output.keys())
    return base


def _outputs_from_table(compiled: Mapping[str, Any],
                        raw: Mapping[str, Any]) -> Dict[str, Any]:
    decision_type = (compiled.get('table') or {}).get('decision_type')
    final = raw.get('final') or {}
    matched = bool(raw.get('selected'))
    decision = raw.get('decision') or 'not_matched'
    if decision_type == 'validation':
        findings = list(final.get('findings') or [])
        ok = not any(item.get('severity') == 'error' for item in findings)
        outputs: Dict[str, Any] = {
            'matched': matched,
            'decision': decision,
            'ok': ok,
            'findings': findings,
        }
        if findings:
            first = findings[0]
            for key in ('code', 'severity', 'message', 'field'):
                if first.get(key) is not None:
                    outputs[key] = first.get(key)
            for entry in raw.get('selected') or []:
                output = entry.get('output') or {}
                for key in ('disposition', 'code', 'severity', 'message', 'field'):
                    if key in output and key not in outputs:
                        outputs[key] = output.get(key)
        return outputs
    if decision_type == 'default':
        fields = dict(final.get('fields') or {})
        outputs = {'matched': matched, 'decision': decision, 'fields': fields}
        outputs.update(fields)
        return outputs
    selected_outputs = [
        (entry.get('output') or {})
        for entry in (raw.get('selected') or [])
        if isinstance(entry, Mapping)
    ]
    first_output = selected_outputs[0] if selected_outputs else {}
    return {
        'matched': matched,
        'decision': decision,
        'rule_key': (first_output.get('rule_key')
                     or final.get('rule_key') or ''),
        'targets': list(final.get('targets') or []),
        'payload_keys': list(final.get('payload_keys') or []),
        'failure_action': final.get('failure_action') or '',
        'idempotency': (first_output.get('idempotency')
                        if 'idempotency' in first_output
                        else final.get('idempotency')),
        'explain': list(first_output.get('explain') or []),
    }


class DecisionRuntime:
    """命名决策 DAG 运行期（可注入定义图 / 服务便于单测）。"""

    def __init__(self, *, ds=None, definitions: Optional[Iterable[Any]] = None,
                 dependencies: Any = None, table_service=None,
                 rule_engine=None):
        self._ds = ds
        self._injected = definitions is not None
        if definitions is not None:
            self._definitions = normalize_definitions(definitions)
            self._dependencies = normalize_dependencies(dependencies)
        else:
            self._definitions = {}
            self._dependencies = {}
            self._load_from_db()
        self._table_service = table_service
        self._rule_engine = rule_engine
        self._aliases = self._build_aliases()
        self._graph_order: Optional[List[str]] = None
        self._graph_error: Optional[DecisionRuntimeError] = None

    # ------------------------------------------------------------------
    # 数据加载
    # ------------------------------------------------------------------
    def _load_from_db(self) -> None:
        if self._ds is None:
            return
        from meta.core.tenant_sql_guard import tenant_scoped_query
        try:
            rows = tenant_scoped_query(
                self._ds,
                'SELECT * FROM decision_definitions ORDER BY key ASC, id DESC',
                ()) or []
        except Exception:  # noqa: BLE001 - 旧库/未迁移时按无定义处理
            rows = []
        # 运行时只接受 active 定义；保留 inactive 记录以便区分「缺失 vs 停用」
        by_key: Dict[str, Dict[str, Any]] = {}
        ranked: Dict[str, int] = {}
        for row in rows:
            key = _key(row)
            if not key:
                continue
            rank = {'active': 3, 'draft': 2, 'inactive': 1}.get(_status(row), 0)
            if key not in by_key or rank > ranked[key]:
                by_key[key] = row
                ranked[key] = rank
        self._definitions = by_key
        self._aliases = self._build_aliases()
        deps: Dict[str, List[Tuple[int, str]]] = {}
        if by_key:
            id_to_key = {row.get('id'): key for key, row in by_key.items()}
            try:
                dep_rows = tenant_scoped_query(
                    self._ds,
                    'SELECT decision_id, depends_on_key, seq FROM decision_dependencies '
                    'ORDER BY decision_id ASC, seq ASC, id ASC', ()) or []
            except Exception:  # noqa: BLE001
                dep_rows = []
            for row in dep_rows:
                owner = id_to_key.get(row.get('decision_id'))
                dep_key = str(row.get('depends_on_key') or '').strip()
                dep_key = self._aliases.get(dep_key, dep_key)
                if owner and dep_key:
                    deps.setdefault(owner, []).append(
                        (int(row.get('seq') or 0), dep_key))
        self._dependencies = {
            key: [dep for _, dep in sorted(items)]
            for key, items in deps.items()
        }
        for key in by_key:
            self._dependencies.setdefault(key, [])

    def _build_aliases(self) -> Dict[str, str]:
        """建立 previous_ids 旧键 → 当前键别名映射（旧键不得复用）。"""
        from meta.core.rule_keys import normalize_previous_ids
        aliases: Dict[str, str] = {}
        for key, definition in self._definitions.items():
            raw = _get(definition, 'previous_ids', None)
            try:
                previous_ids = normalize_previous_ids(raw)
            except ValueError:
                continue
            for alias in previous_ids:
                if not alias or alias == key:
                    continue
                existing = self._definitions.get(alias)
                if existing is not None and _status(existing) == 'active':
                    continue
                aliases.setdefault(alias, key)
        return aliases

    def resolve_key(self, key: str) -> str:
        """解析曾用键别名；未命中返回原键。"""
        text = str(key or '').strip()
        return self._aliases.get(text, text)

    def _table_service_instance(self):
        if self._table_service is None:
            from meta.services.decision_table_service import DecisionTableService
            self._table_service = DecisionTableService(self._ds)
        return self._table_service

    # ------------------------------------------------------------------
    # 图校验
    # ------------------------------------------------------------------
    def _ensure_graph(self, *, allow_statuses: Sequence[str] = ('active',)) -> List[str]:
        if self._graph_order is not None:
            return self._graph_order
        if self._graph_error is not None:
            raise self._graph_error
        try:
            self._graph_order = linearize(
                self._definitions, self._dependencies,
                allow_statuses=allow_statuses, require_dep_active=True)
        except DecisionRuntimeError as exc:
            self._graph_error = exc
            raise
        return self._graph_order

    def _reachable_order(self, target: str) -> List[str]:
        order = self._ensure_graph()
        needed: Set[str] = set()
        stack = [target]
        while stack:
            node = stack.pop()
            if node in needed:
                continue
            needed.add(node)
            for dep in self._dependencies.get(node) or []:
                if dep not in needed:
                    stack.append(dep)
        return [key for key in order if key in needed]

    # ------------------------------------------------------------------
    # 声明输出字段与条件事实检查
    # ------------------------------------------------------------------
    def _compiled_for_definition(self, definition: Any) -> Dict[str, Any]:
        table_code = str(_get(definition, 'source_table_code', '') or '').strip()
        if not table_code:
            raise DecisionRuntimeError(
                DECISION_RUNTIME_SOURCE_UNKNOWN,
                '命名决策 %s 缺少 source_table_code' % _key(definition))
        return self._table_service_instance().get_compiled(table_code)

    def declared_output_fields(self, key: str) -> Set[str]:
        key = self.resolve_key(key)
        definition = self._definitions.get(key)
        if definition is None:
            raise DecisionRuntimeError(
                DECISION_DEF_NOT_FOUND, '命名决策不存在: %s' % key)
        source_kind = str(_get(definition, 'source_kind', '') or '').strip()
        if source_kind == 'decision_table':
            compiled = self._compiled_for_definition(definition)
            return _output_fields_for_table(compiled)
        rule_type = str(_get(definition, 'source_rule_type', '') or '').strip()
        return set(RULE_SET_OUTPUT_FIELDS.get(
            rule_type, RULE_SET_DEFAULT_OUTPUT_FIELDS))

    def _check_condition_facts(self, definition: Any, compiled: Mapping[str, Any],
                               reachable: Sequence[str]) -> List[Dict[str, Any]]:
        warnings: List[Dict[str, Any]] = []
        refs: Set[str] = set()
        for entry in compiled.get('entries') or []:
            _extract_decisions_fields(entry.get('condition'), refs)
        if not refs:
            return warnings
        declared: Dict[str, Set[str]] = {}
        for key in reachable:
            try:
                declared[key] = self.declared_output_fields(key)
            except DecisionRuntimeError:
                declared[key] = set()
        known_keys = set(declared)
        for field_id in sorted(refs):
            key, remainder = _split_decision_field(field_id, known_keys)
            if key is None:
                warnings.append({
                    'code': DECISION_FACT_UNKNOWN,
                    'field': field_id,
                    'message': '条件引用了未声明/未依赖的命名决策: %s' % field_id,
                })
                continue
            if remainder and remainder[0] not in declared.get(key, set()):
                warnings.append({
                    'code': DECISION_FACT_UNKNOWN,
                    'field': field_id,
                    'message': '字段 %s 不在命名决策 %s 的声明输出字段内'
                               % ('.'.join(remainder), key),
                })
        return warnings

    # ------------------------------------------------------------------
    # 求值入口
    # ------------------------------------------------------------------
    def evaluate(self, key: str, record: Mapping[str, Any], *,
                 context: Any = None,
                 decision_context: Optional[DecisionContext] = None,
                 now: Any = None,
                 customization_context: Any = None) -> Dict[str, Any]:
        requested_key = self.resolve_key(str(key or '').strip())
        key = requested_key
        resolution = None
        if customization_context is not None and self._ds is not None:
            from meta.core.rule_customization import (
                VariantResolutionError,
                resolve_variant,
            )
            try:
                resolution = resolve_variant(
                    'decision_definition', requested_key, customization_context,
                    data_source=self._ds)
            except VariantResolutionError as exc:
                raise DecisionRuntimeError(exc.code, exc.message) from exc
            key = resolution.resolved_key
        order = self._reachable_order(key)
        definition = self._definitions.get(key)
        if definition is None:
            raise DecisionRuntimeError(
                DECISION_DEF_NOT_FOUND, '命名决策不存在: %s' % key)
        if _status(definition) != 'active':
            raise DecisionRuntimeError(
                DECISION_DEF_DISABLED,
                '命名决策 %s 状态不可用(%s)' % (key, _status(definition)))
        dc = decision_context or DecisionContext()
        warnings: List[Dict[str, Any]] = []
        failures: Dict[str, str] = {}

        def _decision_resolver(field_id: str):
            fields = dc.results
            decision_key, remainder = _split_decision_field(field_id, fields)
            if decision_key is None:
                failures.setdefault(field_id, DECISION_FACT_UNKNOWN)
                return None
            current: Any = fields.get(decision_key) or {}
            for part in remainder:
                if isinstance(current, Mapping) and part in current:
                    current = current[part]
                else:
                    failures.setdefault(field_id, DECISION_FACT_UNKNOWN)
                    return None
            return current

        eval_record = dict(record or {})
        eval_record_not_nested = eval_record
        eval_context: Dict[str, Any] = {}
        if isinstance(context, Mapping):
            eval_context.update(context)
        if customization_context is not None:
            eval_context.setdefault('customization_context',
                                    customization_context)
        eval_context['decision_resolver'] = _decision_resolver

        evaluated: List[str] = []
        for node in order:
            if node in dc.results:
                continue
            node_def = self._definitions.get(node)
            if node_def is None:
                raise DecisionRuntimeError(
                    DECISION_DEP_UNKNOWN, '依赖的命名决策不存在: %s' % node)
            node_status = _status(node_def)
            if node_status != 'active':
                if node == key:
                    raise DecisionRuntimeError(
                        DECISION_DEF_DISABLED,
                        '命名决策 %s 已停用' % node)
                raise DecisionRuntimeError(
                    DECISION_DEP_DISABLED,
                    '依赖的命名决策 %s 已停用' % node)
            outputs = self._evaluate_one(
                node_def, eval_record_not_nested, eval_context, now=now,
                reachable=[item for item in order if item != node],
                warnings=warnings, dc=dc, resolver=_decision_resolver)
            dc.results[node] = outputs
            evaluated.append(node)

        outputs = dc.results.get(key) or {}
        result_warnings = warnings + [
            {'code': code, 'field': field_id,
             'message': '命名决策事实未命中: %s' % field_id}
            for field_id, code in failures.items()
        ]
        unmatched = ''
        if not outputs.get('matched'):
            if any(item.get('code') == DECISION_FACT_UNKNOWN for item in result_warnings):
                unmatched = DECISION_FACT_UNKNOWN
            else:
                unmatched = outputs.get('unmatched_reason') or 'not_matched'
        result = {
            'ok': True,
            'status': 'ok',
            'decision_key': key,
            'outputs': outputs,
            'matched': bool(outputs.get('matched')),
            'decision': outputs.get('decision') or 'not_matched',
            'unmatched_reason': unmatched,
            'results': {node: dc.results.get(node) or {} for node in order if node in dc.results},
            'evaluated': evaluated,
            'warnings': result_warnings,
        }
        if resolution is not None:
            result['requested_key'] = requested_key
            result['customization'] = resolution.to_dict()
        return result

    def _unmatched_outputs(self, source_kind: str, rule_type: str,
                           warnings: List[Dict[str, Any]]) -> Dict[str, Any]:
        if source_kind == 'decision_table':
            # 具体形状交给装配器；先构造通用字段
            return {
                'matched': False,
                'decision': 'not_matched',
                'unmatched_reason': DECISION_FACT_UNKNOWN,
                'decision_type_warnings': warnings,
            }
        if rule_type == 'validation':
            return {
                'matched': False,
                'decision': 'not_matched',
                'ok': True,
                'findings': [],
                'unmatched_reason': DECISION_FACT_UNKNOWN,
            }
        if rule_type == 'default':
            return {
                'matched': False,
                'decision': 'not_matched',
                'ok': True,
                'fields': {},
                'unmatched_reason': DECISION_FACT_UNKNOWN,
            }
        return {
            'matched': False,
            'decision': 'not_matched',
            'ok': True,
            'value': None,
            'unmatched_reason': DECISION_FACT_UNKNOWN,
        }

    def _evaluate_one(self, definition: Any, record: Mapping[str, Any],
                      context: Dict[str, Any], *, now: Any,
                      reachable: Sequence[str],
                      warnings: List[Dict[str, Any]],
                      dc: DecisionContext,
                      resolver: Callable[[str], Any]) -> Dict[str, Any]:
        source_kind = str(_get(definition, 'source_kind', '') or '').strip()
        if source_kind == 'decision_table':
            compiled = self._compiled_for_definition(definition)
            fact_warnings = self._check_condition_facts(
                definition, compiled, reachable)
            if fact_warnings:
                warnings.extend(fact_warnings)
                outputs = self._unmatched_outputs(
                    source_kind, (compiled.get('table') or {}).get('decision_type') or '',
                    fact_warnings)
                if (compiled.get('table') or {}).get('decision_type') == 'validation':
                    outputs.setdefault('ok', True)
                    outputs.setdefault('findings', [])
                elif (compiled.get('table') or {}).get('decision_type') == 'default':
                    outputs.setdefault('fields', {})
                return outputs
            raw = self._table_service_instance().evaluate_compiled(
                compiled, record, context=context, now=now)
            outputs = _outputs_from_table(compiled, raw)
            outputs['warnings'] = []
            outputs['unmatched_reason'] = raw.get('unmatched_reason') or ''
            return outputs
        if source_kind == 'rule_set':
            return self._evaluate_rule_set(definition, record, context, now)
        raise DecisionRuntimeError(
            DECISION_RUNTIME_SOURCE_UNSUPPORTED,
            '命名决策 %s 来源类型不支持: %s' % (_key(definition), source_kind))

    def _evaluate_rule_set(self, definition: Any, record: Mapping[str, Any],
                           context: Dict[str, Any], now: Any) -> Dict[str, Any]:
        from meta.core.rule_executor import RuleEngine
        from meta.core.rule_provider import get_rule_provider

        object_id = str(_get(definition, 'source_object_id', '') or '').strip()
        meta_object = registry.get(object_id)
        if meta_object is None:
            raise DecisionRuntimeError(
                DECISION_RUNTIME_SOURCE_UNKNOWN,
                '命名决策 %s 来源对象不存在: %s' % (_key(definition), object_id))
        rule_type = str(_get(definition, 'source_rule_type', '') or '').strip()
        prefix = str(_get(definition, 'source_rule_key_prefix', '') or '').strip()
        provider = get_rule_provider()
        rules = list(provider.get_enabled_rules(meta_object))
        effective_type = rule_type or 'validation'
        filtered = []
        for rule in rules:
            actual = getattr(rule, 'rule_type', None)
            actual_text = str(getattr(actual, 'value', actual) or '')
            if rule_type:
                if actual_text != rule_type:
                    continue
            elif actual_text and actual_text != effective_type:
                continue
            if prefix:
                rule_key = str(getattr(rule, 'rule_key', None)
                               or getattr(rule, 'id', '') or '')
                if not rule_key.startswith(prefix):
                    continue
            filtered.append(rule)
        proxy = _with_rules(meta_object, filtered)
        engine = self._rule_engine or RuleEngine()
        if effective_type == 'validation':
            report = engine.validate(proxy, dict(record))
            results = [_to_jsonable(item) for item in (getattr(report, 'results', None) or [])]
            ok = bool(getattr(report, 'success', True))
            matched = bool(results) or not ok
            return {
                'matched': matched,
                'decision': 'blocked' if not ok else ('passed' if matched else 'not_matched'),
                'ok': ok,
                'findings': results,
                'warnings': [],
                'unmatched_reason': '' if matched else 'no_rule_matched',
            }
        if effective_type == 'default':
            new_data, logs = engine.apply_defaults(proxy, dict(record))
            changed = {
                key: value for key, value in (new_data or {}).items()
                if (record or {}).get(key) != value
            }
            return {
                'matched': bool(changed),
                'decision': 'applied' if changed else 'not_matched',
                'ok': True,
                'fields': changed,
                'warnings': [],
                'unmatched_reason': '' if changed else 'no_default_applied',
            }
        return {
            'matched': False,
            'decision': 'not_matched',
            'ok': True,
            'value': None,
            'warnings': [{
                'code': DECISION_RUNTIME_SOURCE_UNSUPPORTED,
                'message': 'rule_set 输出类型尚未提供结构化输出: %s' % effective_type,
            }],
            'unmatched_reason': 'source_rule_type_unsupported',
        }

    # ------------------------------------------------------------------
    # 目录/追踪辅助
    # ------------------------------------------------------------------
    def active_definition_keys(self) -> List[str]:
        return [key for key, definition in sorted(self._definitions.items())
                if _status(definition) == 'active']

    def definition(self, key: str) -> Optional[Any]:
        return self._definitions.get(self.resolve_key(key))

    def dependencies_for(self, key: str) -> List[str]:
        key = self.resolve_key(key)
        return [self._aliases.get(dep, dep)
                for dep in (self._dependencies.get(key) or [])]


class DecisionService:
    """M5 调用门面：包装 DecisionRuntime，供审批/校验/路由按需显式接入。"""

    def __init__(self, data_source: Any = None):
        self.runtime = DecisionRuntime(ds=data_source)

    def evaluate(self, key: str, record: Mapping[str, Any],
                 context: Optional[DecisionContext] = None,
                 now: Any = None,
                 customization_context: Any = None) -> Dict[str, Any]:
        return self.runtime.evaluate(
            key, record, decision_context=context, now=now,
            customization_context=customization_context)

    def evaluate_many(self, keys: Sequence[str],
                      record: Mapping[str, Any],
                      context: Optional[DecisionContext] = None,
                      now: Any = None,
                      customization_context: Any = None) -> Dict[str, Dict[str, Any]]:
        dc = context or DecisionContext()
        results: Dict[str, Dict[str, Any]] = {}
        for key in keys:
            results[key] = self.runtime.evaluate(
                key, record, decision_context=dc, now=now,
                customization_context=customization_context)
        return results


def get_decision_service(data_source: Any = None) -> DecisionService:
    return DecisionService(data_source=data_source)


def default_meta_data_source():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=str(get_meta_db_path()))


def _with_rules(meta_object: Any, rules: List[Any]) -> Any:
    if dataclasses.is_dataclass(meta_object):
        try:
            return dataclasses.replace(meta_object, rules=rules)
        except TypeError:
            pass
    clone = copy.copy(meta_object)
    try:
        clone.rules = rules
    except Exception:  # noqa: BLE001
        pass
    return clone


def fact_value_from_results(results: Mapping[str, Any], field_id: str,
                            known_keys: Optional[Iterable[str]] = None) -> Any:
    """按 ``decisions.<key>.<field>`` 读取已求值输出（受控路径）。"""
    keys = known_keys if known_keys is not None else results.keys()
    key, remainder = _split_decision_field(field_id, keys)
    if key is None:
        return None
    current: Any = results.get(key)
    for part in remainder:
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            return None
    return current
