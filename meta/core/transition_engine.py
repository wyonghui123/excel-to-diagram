# -*- coding: utf-8 -*-
"""[P3-2 2026-11-23] 状态迁移声明引擎（读取 / 索引 / 校验）。

YAML 顶层 `transitions:` 声明「当前状态 from 上执行 action → 进入 to」：

    transitions:
      - action: submit
        from: [draft]
        to: submitted
        permission: sales_quotation:submit

边界：本模块只解析与校验声明，**不访问 DB、不推进状态**。
状态推进与副作用由 TransitionService 在 P3-2b 接入（见 spec-action-kernel-p3 §5）。

与既有 `rules[].type=state_transition` 的分工：
  · `rules` = 字段级「允许的 to 集合」，写库时兜底校验（state_machine_guard）；
  · `transitions` = 动作级「from + action → to」，回答"哪个动作能推到哪个状态"。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

logger = logging.getLogger(__name__)

#: libyaml 可用时用 C 解析器：纯 Python SafeLoader 全量解析 78 个 schema 文档约 6.4s，
#: C 版实测约 0.5s（冷启动一次性成本，配合下方缓存后仅在首例/进程首次生效）。
_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

#: 与 action_runtime_loader 同源（meta/schemas）
SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

#: 单条迁移允许的键；写错键在加载期报错而非静默忽略
ALLOWED_KEYS = frozenset({
    'id', 'action', 'from', 'to', 'permission', 'guards', 'effects',
    'description', 'idempotent',
    # [P4-2 2026-11-23] 通用执行器所需的声明（spec §5 G4 / §9 T1/T2）
    'extra_fields', 'reason_codes', 'reason_required', 'gate',
    # [P4-3 2026-11-23] 校验 / 派生分离（spec §9 T3）
    'validations', 'determinations',
    # [P4-4 2026-11-23] 声明演进与在途数据宽限期（spec §9 T8）
    'deprecated_from', 'deprecated_until',
    # [P4-5c 2026-11-23] 状态机变体：在同 (from, action) 的多条声明中选出唯一一条
    'applies_when',
    # [P2 2026-12-10] 通道/来源过滤：complete 只允许在提货、验收通道使用
    'applies_to',
})

#: gate 条件允许的运算符（受限表达式：只做字段比较，不允许 eval / 函数调用）
GATE_OPS = frozenset({'eq', 'ne', 'in', 'not_in', 'is_null', 'not_null'})

#: [P4-5c] applies_when 只做「判别字段取值」判定，算子限制为等值/包含（可静态证明互斥）
APPLIES_WHEN_OPS = frozenset({'eq', 'in'})

#: [P4-5c] 多条变体同时命中（声明或数据漂移）
CODE_TRANSITION_AMBIGUOUS = 'E_TRANSITION_AMBIGUOUS'
#: [P4-5c] 声明了 applies_when 但调用方未提供记录上下文
CODE_TRANSITION_CONTEXT_MISSING = 'E_TRANSITION_CONTEXT_MISSING'

#: validations（拒绝型）在 gate 运算符基础上增加大小比较
VALIDATION_OPS = GATE_OPS | frozenset({'gt', 'gte', 'lt', 'lte'})

#: determinations（派生型）允许的纯算术算子；不使用表达式字符串，禁止 eval
DETERMINATION_OPS = frozenset({'copy', 'add', 'sub', 'mul', 'div'})


class TransitionError(ValueError):
    """迁移声明非法（缺键 / 重复边 / 未知键 / 状态不在枚举内）。"""


@dataclass(frozen=True)
class Transition:
    """一条「from + action → to」迁移声明。"""

    object_type: str
    action: str
    from_states: Tuple[str, ...]
    to_state: str
    permission: Optional[str] = None
    guards: Tuple[str, ...] = ()
    effects: Tuple[str, ...] = ()
    extra_fields: Tuple[str, ...] = ()
    reason_codes: Tuple[str, ...] = ()
    reason_required: bool = False
    gate: Tuple[Dict[str, Any], ...] = ()
    #: [P4-3 T3] 拒绝型校验：不满足即拒绝（只读 pending 数据，不改库）
    validations: Tuple[Dict[str, Any], ...] = ()
    #: [P4-3 T3] 派生型计算：按序写入 CAS，不允许拒绝
    determinations: Tuple[Dict[str, Any], ...] = ()
    #: [P4-4 T8] 宽限期内仍接受、到期后必须移除的旧起始状态
    deprecated_from: Tuple[str, ...] = ()
    #: [P4-4 T8] 宽限截止日（YYYY-MM-DD）；空 = 未设截止，检查器报 WARN
    deprecated_until: str = ''
    #: [P4-5c] 变体判别条件：同 (from, action) 多条声明时用于选出唯一一条
    applies_when: Tuple[Dict[str, Any], ...] = ()
    #: [P2] 通道过滤：调用方记录的 `execution_channel` 必须命中（空 = 不限）
    applies_to_channels: Tuple[str, ...] = ()
    #: [P2] 来源过滤：调用方记录的 `source_object_type` 必须命中（空 = 不限）
    applies_to_source_types: Tuple[str, ...] = ()
    source: str = ''

    def matches(self, from_state: Any, action: str) -> bool:
        return action == self.action and str(from_state) in self.from_states


def _as_tuple(value: Any) -> Tuple[str, ...]:
    if value is None or value == '':
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if item not in (None, ''))
    return (str(value),)


def _parse_conditions(where: str, raw: Any, key: str,
                      ops: frozenset) -> Tuple[Dict[str, Any], ...]:
    """解析声明式条件（受限表达式）：只允许 `{field, op, value}` 的合取。

    刻意不支持任意表达式字符串：条件必须能被静态校验、可被 UI 解释，
    并且不能引入 eval 注入面。gate / validations 共用同一结构。
    """
    if raw in (None, ''):
        return ()
    if not isinstance(raw, (list, tuple)):
        raise TransitionError('{0}: {1} 必须是条件列表'.format(where, key))

    conditions: List[Dict[str, Any]] = []
    for index, condition in enumerate(raw):
        item_where = '{0}.{1}[{2}]'.format(where, key, index)
        if not isinstance(condition, dict):
            raise TransitionError('{0}: 条件必须是映射'.format(item_where))
        unknown = set(condition) - {'field', 'op', 'value'}
        if unknown:
            raise TransitionError('{0}: 未知键 {1}'.format(
                item_where, ', '.join(sorted(unknown))))
        field = str(condition.get('field') or '').strip()
        op = str(condition.get('op') or 'eq').strip()
        if not field:
            raise TransitionError('{0}: 缺少 field'.format(item_where))
        if op not in ops:
            raise TransitionError('{0}: op 取值必须是 {1}'.format(
                item_where, '/'.join(sorted(ops))))
        if op in ('is_null', 'not_null'):
            value = None
        else:
            if 'value' not in condition:
                raise TransitionError('{0}: op={1} 需要 value'.format(item_where, op))
            value = condition['value']
        conditions.append({'field': field, 'op': op, 'value': value})
    return tuple(conditions)


def _parse_gate(where: str, raw: Any) -> Tuple[Dict[str, Any], ...]:
    return _parse_conditions(where, raw, 'gate', GATE_OPS)


def _parse_applies_to(where: str, raw: Any) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """[P2] 解析通道/来源过滤声明：`{channels: [...], source_types: [...]}`。"""
    if raw in (None, ''):
        return (), ()
    if not isinstance(raw, dict):
        raise TransitionError('{0}: applies_to 必须是映射'.format(where))
    unknown = set(raw) - {'channels', 'source_types'}
    if unknown:
        raise TransitionError('{0}: applies_to 含未知键 {1}'.format(
            where, ', '.join(sorted(unknown))))
    channels = _as_tuple(raw.get('channels'))
    source_types = _as_tuple(raw.get('source_types'))
    if not channels and not source_types:
        raise TransitionError(
            '{0}: applies_to 至少声明 channels / source_types 之一'.format(where))
    return channels, source_types


def _parse_determinations(where: str, raw: Any) -> Tuple[Dict[str, Any], ...]:
    """解析派生计算：`{field, op, inputs}`，按声明顺序执行（不用表达式字符串）。"""
    if raw in (None, ''):
        return ()
    if not isinstance(raw, (list, tuple)):
        raise TransitionError('{0}: determinations 必须是列表'.format(where))

    items: List[Dict[str, Any]] = []
    for index, item in enumerate(raw):
        item_where = '{0}.determinations[{1}]'.format(where, index)
        if not isinstance(item, dict):
            raise TransitionError('{0}: 项必须是映射'.format(item_where))
        unknown = set(item) - {'field', 'op', 'inputs'}
        if unknown:
            raise TransitionError('{0}: 未知键 {1}'.format(
                item_where, ', '.join(sorted(unknown))))
        field = str(item.get('field') or '').strip()
        op = str(item.get('op') or '').strip()
        inputs = _as_tuple(item.get('inputs'))
        if not field:
            raise TransitionError('{0}: 缺少 field'.format(item_where))
        if op not in DETERMINATION_OPS:
            raise TransitionError('{0}: op 取值必须是 {1}'.format(
                item_where, '/'.join(sorted(DETERMINATION_OPS))))
        if not inputs:
            raise TransitionError('{0}: inputs 不能为空'.format(item_where))
        if op == 'copy' and len(inputs) != 1:
            raise TransitionError('{0}: copy 只接受 1 个 input'.format(item_where))
        items.append({'field': field, 'op': op, 'inputs': inputs})
    return tuple(items)


def _parse_item(object_id: str, where: str, item: Any) -> Transition:
    if not isinstance(item, dict):
        raise TransitionError('{0}: transitions 项必须是映射'.format(where))

    unknown = set(item) - ALLOWED_KEYS
    if unknown:
        raise TransitionError('{0}: 未知键 {1}'.format(where, ', '.join(sorted(unknown))))

    action = str(item.get('action') or '')
    to_state = str(item.get('to') or '')
    from_states = _as_tuple(item.get('from'))
    if not action or not to_state:
        raise TransitionError('{0}: 缺少 action / to'.format(where))
    if not from_states:
        raise TransitionError('{0}: from 不能为空（无源状态的动作不属于迁移）'.format(where))

    applies_to_channels, applies_to_source_types = _parse_applies_to(
        where, item.get('applies_to'))
    return Transition(
        object_type=object_id,
        action=action,
        from_states=from_states,
        to_state=to_state,
        permission=str(item['permission']) if item.get('permission') else None,
        guards=_as_tuple(item.get('guards')),
        effects=_as_tuple(item.get('effects')),
        extra_fields=_as_tuple(item.get('extra_fields')),
        reason_codes=_as_tuple(item.get('reason_codes')),
        reason_required=bool(item.get('reason_required')),
        gate=_parse_gate(where, item.get('gate')),
        validations=_parse_conditions(where, item.get('validations'),
                                      'validations', VALIDATION_OPS),
        determinations=_parse_determinations(where, item.get('determinations')),
        deprecated_from=_as_tuple(item.get('deprecated_from')),
        deprecated_until=str(item.get('deprecated_until') or ''),
        applies_when=_parse_conditions(where, item.get('applies_when'),
                                       'applies_when', APPLIES_WHEN_OPS),
        applies_to_channels=applies_to_channels,
        applies_to_source_types=applies_to_source_types,
        source=where,
    )


#: [TEST-EFF 2026-11-25] 解析结果缓存：(目录签名 → {object_id: [Transition]})。
#: 单次 `service.start/submit/post` 会经 TransitionService 反复调本函数，未缓存时
#: 每次全量 yaml.safe_load 78 个 schema 文档（实测 7-8s/次，inventory 域单例
#: 20-30s 全部来自这里）。签名含文件名/mtime/size，临时 schema 目录改动会自动失效。
_TRANSITION_CACHE: Dict[str, Tuple[tuple, Dict[str, List['Transition']]]] = {}
_TRANSITION_CACHE_LIMIT = 8

#: [v5.56] 仓库 schema 目录签名缓存：524 个 yaml 的 stat 合计约 36ms，
#: 而 `apply_state` 每次迁移都会经 `load_transitions` 重算一次签名，编排类流程
#: （数百次迁移）会被放大成秒级。仅缓存仓库固定目录（进程内不会热改 schema，
#: 需要热改时调 `clear_transition_cache`）；测试传入的临时目录仍逐次 stat，
#: 保持「目录改动自动失效」的既有语义。
_SIGNATURE_CACHE: Dict[str, tuple] = {}


def _dir_signature(base: Path) -> tuple:
    fixed = Path(base) == SCHEMA_DIR
    if fixed:
        cached = _SIGNATURE_CACHE.get(str(base))
        if cached is not None:
            return cached
    items = []
    try:
        paths = list(base.glob('*.yaml'))
    except OSError:
        return ()
    for path in paths:
        try:
            st = path.stat()
        except OSError:
            continue
        items.append((path.name, st.st_mtime_ns, st.st_size))
    items.sort()
    signature = tuple(items)
    if fixed:
        _SIGNATURE_CACHE[str(base)] = signature
    return signature


def clear_transition_cache() -> None:
    """清空迁移声明缓存（测试改写 schema 后需要强制重解析时调用）。"""
    _TRANSITION_CACHE.clear()
    _SIGNATURE_CACHE.clear()


def load_transitions(schema_dir: Optional[Path] = None) -> Dict[str, List[Transition]]:
    """按文件升序加载全部 `transitions:` 声明，返回 {object_id: [Transition]}。

    同一 (from, action) 允许多条声明（状态机变体），但只能通过 `applies_when`
    区分；默认边（无 applies_when）与变体边不得混用，变体取值不得重叠。

    结果按目录签名缓存；返回值为浅拷贝（Transition 为 frozen dataclass，
    列表新建，调用方可安全修改容器而不污染缓存）。
    """
    base = Path(schema_dir) if schema_dir else SCHEMA_DIR
    cache_key = str(base)
    signature = _dir_signature(base)
    cached = _TRANSITION_CACHE.get(cache_key)
    if cached is not None and cached[0] == signature:
        return {oid: list(items) for oid, items in cached[1].items()}

    result: Dict[str, List[Transition]] = {}

    for path in sorted(base.glob('*.yaml'), key=lambda p: p.name):
        try:
            text = path.read_text(encoding='utf-8')
        except OSError:
            continue
        if 'transitions:' not in text:
            continue
        data = yaml.load(text, Loader=_YAML_LOADER) or {}
        if not isinstance(data, dict):
            continue
        object_id = data.get('id')
        items = data.get('transitions') or []
        if not object_id or not isinstance(items, list):
            continue

        transitions: List[Transition] = []
        for index, item in enumerate(items):
            transitions.append(_parse_item(
                str(object_id), '{0}[{1}]'.format(path.name, index), item))
        if transitions:
            problems = check_applies_when(str(object_id), data, transitions)
            if problems:
                raise TransitionError('；'.join(problems))
            result[str(object_id)] = transitions

        # [B1 2026-12-15] 行对象状态迁移挂抬头：document.line_object 指定行对象，
        # line_transitions 以行对象 id 纳入同一索引（行 YAML 不再自持 transitions）。
        line_items = data.get('line_transitions')
        if line_items:
            line_object_id = str((data.get('document') or {}).get('line_object') or '')
            if not line_object_id:
                raise TransitionError(
                    '{0}: 声明 line_transitions 必须提供 document.line_object'.format(path.name))
            if not isinstance(line_items, list):
                raise TransitionError('{0}: line_transitions 必须是列表'.format(path.name))
            line_transitions: List[Transition] = []
            for index, item in enumerate(line_items):
                line_transitions.append(_parse_item(
                    line_object_id, '{0}[line_transitions:{1}]'.format(path.name, index), item))
            if line_transitions:
                result[line_object_id] = result.get(line_object_id, []) + line_transitions

    if len(_TRANSITION_CACHE) >= _TRANSITION_CACHE_LIMIT:
        _TRANSITION_CACHE.pop(next(iter(_TRANSITION_CACHE)))
    _TRANSITION_CACHE[cache_key] = (signature, result)
    return {oid: list(items) for oid, items in result.items()}


def build_index(object_id: str,
                transitions: Sequence[Transition]
                ) -> Dict[Tuple[str, str], List[Transition]]:
    """(from_state, action) → 候选 Transition 列表（变体场景可能 > 1）。"""
    index: Dict[Tuple[str, str], List[Transition]] = {}
    for transition in transitions:
        for from_state in transition.from_states:
            index.setdefault((from_state, transition.action), []).append(transition)
    return index


def _variants(transitions: Sequence[Transition]) -> Dict[Tuple[str, str], List[Transition]]:
    """按 (from_state, action) 分组；同一 Transition 只出现一次。"""
    groups: Dict[Tuple[str, str], List[Transition]] = {}
    for transition in transitions:
        for from_state in transition.from_states:
            bucket = groups.setdefault((from_state, transition.action), [])
            if all(transition is not item for item in bucket):
                bucket.append(transition)
    return groups


def _applies_when_values(transition: Transition) -> Optional[set]:
    """返回 applies_when 在判别字段上的取值集合；无谓词返回 None（默认边）。"""
    if not transition.applies_when:
        return None
    values: Optional[set] = None
    for condition in transition.applies_when:
        if condition['op'] == 'eq':
            current = {str(condition['value'])}
        else:  # in
            current = {str(item) for item in (condition['value'] or ())}
        values = current if values is None else values & current
    return values


def _predicate_matches(transition: Transition, record: Any) -> bool:
    """applies_when 是否命中给定记录；无谓词恒为 True。"""
    if not transition.applies_when:
        return True
    if record is None or not hasattr(record, 'get'):
        return False
    for condition in transition.applies_when:
        actual = record.get(condition['field'])
        if condition['op'] == 'eq':
            if str(actual) != str(condition['value']):
                return False
        else:  # in
            if str(actual) not in {str(item) for item in (condition['value'] or ())}:
                return False
    return True


def _applies_to_matches(transition: Transition, record: Any) -> bool:
    """[P2] 通道/来源过滤是否命中；未声明恒为 True，声明但上下文缺失视为不命中。"""
    if not transition.applies_to_channels and not transition.applies_to_source_types:
        return True
    if record is None or not hasattr(record, 'get'):
        return False
    if transition.applies_to_channels:
        channel = record.get('execution_channel')
        if channel in (None, ''):
            channel = record.get('channel')
        if str(channel) not in transition.applies_to_channels:
            return False
    if transition.applies_to_source_types:
        source_type = record.get('source_object_type')
        if str(source_type) not in transition.applies_to_source_types:
            return False
    return True


def check_applies_when(object_id: str, data: Dict[str, Any],
                       transitions: Sequence[Transition]) -> List[str]:
    """[P4-5c] 加载期校验状态机变体声明；返回问题列表（空 = 通过）。

    规则（全部 ERROR）：
      1. applies_when 只允许 eq / in（由 _parse_conditions 保证），字段必须是
         `document.document_type_field`；
      2. 同 (from, action) 的谓词取值不得重叠；
      3. 同 (from, action) 不允许默认边与谓词边混用；
      4. 谓词引用的字段必须在 `fields` 中声明；
      5. 仅 `semantics.category = business_document` 且声明了判别字段的对象可用。
    """
    problems: List[str] = []
    groups = _variants(transitions)
    if not any(transition.applies_when for transition in transitions):
        # 无变体时仍需拦住「重复声明」：同 (from, action) 出现两次以上即重复
        for (from_state, action), bucket in sorted(groups.items()):
            if len(bucket) > 1:
                problems.append(
                    '{0}: 动作 {1} 在状态 {2} 上重复声明（{3}）'.format(
                        object_id, action, from_state,
                        ' 与 '.join(item.source for item in bucket)))
        return problems

    document = data.get('document') or {}
    type_field = ''
    if isinstance(document, dict):
        type_field = str(document.get('document_type_field') or '').strip()
    semantics = data.get('semantics') or {}
    category = str(semantics.get('category') or '').strip() if isinstance(semantics, dict) else ''
    field_ids = {
        str(field.get('id')) for field in (data.get('fields') or [])
        if isinstance(field, dict) and field.get('id')
    }

    if category != 'business_document':
        problems.append(
            '{0}: applies_when 仅允许 business_document 使用（当前 {1!r}）'.format(
                object_id, category))
    if not type_field:
        problems.append(
            '{0}: applies_when 需要 document.document_type_field 声明判别字段'.format(
                object_id))

    for transition in transitions:
        for condition in transition.applies_when:
            if type_field and condition['field'] != type_field:
                problems.append(
                    '{0}: {1} 的 applies_when 只允许判别字段 {2}（实际 {3}）'.format(
                        object_id, transition.source, type_field, condition['field']))
            if field_ids and condition['field'] not in field_ids:
                problems.append(
                    '{0}: {1} 的 applies_when 引用未声明字段 {2}'.format(
                        object_id, transition.source, condition['field']))

    for (from_state, action), bucket in sorted(groups.items()):
        if len(bucket) < 2:
            continue
        defaulted = [item for item in bucket if not item.applies_when]
        if defaulted:
            problems.append(
                '{0}: 动作 {1} 在状态 {2} 上不允许默认边与 applies_when 变体混用（{3}）'.format(
                    object_id, action, from_state,
                    ' 与 '.join(item.source for item in bucket)))
            continue
        value_sets = [_applies_when_values(item) for item in bucket]
        for index in range(len(bucket)):
            for other in range(index + 1, len(bucket)):
                left, right = value_sets[index], value_sets[other]
                if left is None or right is None:
                    continue
                overlap = left & right
                if overlap:
                    problems.append(
                        '{0}: 动作 {1} 在状态 {2} 上的 applies_when 取值重叠 {3}（{4}）'.format(
                            object_id, action, from_state,
                            ', '.join(sorted(overlap)),
                            ' 与 '.join((bucket[index].source, bucket[other].source))))
    return problems


def select_transition(object_type: str, from_state: Any, action: str, record: Any,
                      transitions: Optional[Sequence[Transition]] = None,
                      schema_dir: Optional[Path] = None) -> Optional[Transition]:
    """按记录上下文选择唯一一条迁移；变体场景的唯一实现点。

    0 命中 → None（调用方按「当前状态不允许该动作」拒绝）；
    1 命中 → 该条；
    ≥2 命中 → TransitionConflict(E_TRANSITION_AMBIGUOUS)；
    声明了谓词但未提供记录 → TransitionConflict(E_TRANSITION_CONTEXT_MISSING)。
    """
    if transitions is None:
        transitions = load_transitions(schema_dir).get(object_type, [])
    candidates = build_index(object_type, transitions).get((str(from_state), action)) or []
    if not candidates:
        return None
    if record is None and any(
            item.applies_when or item.applies_to_channels or item.applies_to_source_types
            for item in candidates):
        raise _conflict(
            '动作 {0} 需要记录上下文才能选择迁移变体'.format(action),
            CODE_TRANSITION_CONTEXT_MISSING, action, from_state)
    matched = [item for item in candidates
               if _predicate_matches(item, record) and _applies_to_matches(item, record)]
    if not matched:
        return None
    if len(matched) > 1:
        raise _conflict(
            '动作 {0} 在状态 {1} 上命中 {2} 条迁移声明'.format(
                action, from_state, len(matched)),
            CODE_TRANSITION_AMBIGUOUS, action, from_state)
    return matched[0]


def predicate_fields(object_type: str,
                     transitions: Optional[Sequence[Transition]] = None,
                     schema_dir: Optional[Path] = None) -> Tuple[str, ...]:
    """返回 applies_when 引用的字段（去重保序），供调用方一次性读取。"""
    if transitions is None:
        transitions = load_transitions(schema_dir).get(object_type, [])
    fields: List[str] = []
    for transition in transitions:
        for condition in transition.applies_when:
            if condition['field'] not in fields:
                fields.append(condition['field'])
    return tuple(fields)


def _conflict(message: str, code: str, action: str = '', from_state: Any = ''):
    """延迟导入过渡服务，避免 transition_service ↔ transition_engine 循环依赖。"""
    from meta.core.transition_service import TransitionConflict

    return TransitionConflict(message, code=code, action=action, from_state=from_state)


def find_transition(object_id: str, from_state: Any, action: str,
                    transitions: Optional[Sequence[Transition]] = None,
                    schema_dir: Optional[Path] = None) -> Optional[Transition]:
    """查询单个边；未声明或存在多条变体时返回 None（由 select_transition 决定）。"""
    if transitions is None:
        transitions = load_transitions(schema_dir).get(object_id, [])
    candidates = build_index(object_id, transitions).get((str(from_state), action)) or []
    return candidates[0] if len(candidates) == 1 else None


def validate_schema(object_id: str, transitions: Sequence[Transition],
                    status_values: Optional[Iterable[str]] = None, *,
                    field_ids: Optional[Iterable[str]] = None,
                    effect_names: Optional[Iterable[str]] = None) -> List[str]:
    """校验迁移与状态枚举 / 字段 / effect 取值域的一致性；返回问题列表（空 = 通过）。"""
    problems: List[str] = []
    allowed = set(str(value) for value in status_values) if status_values else None
    allowed_fields = set(str(value) for value in field_ids) if field_ids else None
    allowed_effects = set(str(value) for value in effect_names) if effect_names else None
    for transition in transitions:
        if transition.action.strip() == '':
            problems.append('{0}: action 为空'.format(transition.source))
        if allowed is not None:
            for state in list(transition.from_states) + [transition.to_state]:
                if state not in allowed:
                    problems.append('{0}: 状态 {1} 不在枚举内'.format(
                        transition.source, state))
        if allowed_effects is not None:
            for effect in transition.effects:
                if effect not in allowed_effects:
                    problems.append('{0}: effect {1} 未在 effects.yaml 声明'.format(
                        transition.source, effect))
        if allowed_fields is not None:
            for field in transition.extra_fields:
                if field not in allowed_fields:
                    problems.append('{0}: extra_fields 含未声明字段 {1}'.format(
                        transition.source, field))
            for condition in transition.gate:
                if condition['field'] not in allowed_fields:
                    problems.append('{0}: gate 引用未声明字段 {1}'.format(
                        transition.source, condition['field']))
            for condition in transition.validations:
                if condition['field'] not in allowed_fields:
                    problems.append('{0}: validations 引用未声明字段 {1}'.format(
                        transition.source, condition['field']))
            for item in transition.determinations:
                for field in (item['field'],) + tuple(item['inputs']):
                    if field not in allowed_fields:
                        problems.append('{0}: determinations 引用未声明字段 {1}'.format(
                            transition.source, field))
        # 同一字段既手写又派生会导致静默覆盖，声明期直接拒绝
        derived = {item['field'] for item in transition.determinations}
        for field in transition.extra_fields:
            if field in derived:
                problems.append(
                    '{0}: 字段 {1} 同时出现在 extra_fields 与 determinations'.format(
                        transition.source, field))
        if transition.reason_codes and not transition.reason_required:
            problems.append('{0}: 声明 reason_codes 时必须 reason_required: true'.format(
                transition.source))

        # [P4-4 T8] deprecated_from 宽限期：只允许放宽已有边，到期必须移除
        if transition.deprecated_from:
            unknown = set(transition.deprecated_from) - set(transition.from_states)
            if unknown:
                problems.append('{0}: deprecated_from 不在 from 中: {1}'.format(
                    transition.source, ', '.join(sorted(unknown))))
            if transition.deprecated_until:
                try:
                    until = date.fromisoformat(transition.deprecated_until)
                except ValueError:
                    problems.append('{0}: deprecated_until 必须是 YYYY-MM-DD'.format(
                        transition.source))
                else:
                    if until < date.today():
                        problems.append(
                            '{0}: deprecated_from 宽限期已于 {1} 结束，请移除'.format(
                                transition.source, transition.deprecated_until))
        elif transition.deprecated_until:
            problems.append('{0}: deprecated_until 缺少 deprecated_from 配套'.format(
                transition.source))
    return problems


def deprecation_notices(transitions: Iterable[Transition],
                        today: Optional[date] = None) -> List[str]:
    """返回仍在宽限期内的 deprecated_from 提示（检查器按 WARN 输出）。

    到期或未设截止日的情况分别由 `validate_schema`（ERROR）与调用方处理：
      · 未设 deprecated_until —— 提示补截止日，便于排期清理；
      · 仍在宽限期 —— 提示存量数据需要迁移脚本。
    """
    current = today or date.today()
    notices: List[str] = []
    for transition in transitions:
        if not transition.deprecated_from:
            continue
        if not transition.deprecated_until:
            notices.append('{0}: deprecated_from 未设 deprecated_until（建议尽快排期）'.format(
                transition.source))
            continue
        try:
            until = date.fromisoformat(transition.deprecated_until)
        except ValueError:
            continue
        if until >= current:
            notices.append('{0}: 宽限期内仍接受状态 {1}（至 {2}）'.format(
                transition.source, ', '.join(transition.deprecated_from),
                transition.deprecated_until))
    return notices

# ── [EX-01 2026-12-18] 单一状态图构建器（states + transitions）─────────────
#: 状态图缓存：(schemas_dir_key, object_type, state_field) → StateGraph | None
_STATE_GRAPH_CACHE: Dict[Tuple[str, str, str], Optional['StateGraph']] = {}


@dataclass(frozen=True)
class StateEdge:
    """状态图中一条动作边（from_state + action → to_state）。"""

    action: str
    from_state: str
    to_state: str
    permission: Optional[str] = None
    transition: Optional[Transition] = None


@dataclass(frozen=True)
class StateGraph:
    """由 transitions（+ states 目录）派生的只读状态图。"""

    object_type: str
    state_field: str
    states: Tuple[str, ...]
    transitions: Dict[str, Tuple[str, ...]]
    edges: Tuple[StateEdge, ...]
    terminal: Tuple[str, ...]
    categories: Dict[str, str]
    editable_states: Tuple[str, ...]
    rules: Tuple[Any, ...]
    source: str = 'transitions'

    def allowed(self, from_state: Any) -> Tuple[str, ...]:
        return self.transitions.get(str(from_state), ())

    def can_transition(self, from_state: Any, to_state: Any) -> bool:
        return str(to_state) in self.allowed(from_state)

    def is_terminal(self, state: Any) -> bool:
        return str(state) in self.terminal

    def edges_from(self, from_state: Any, action: Optional[str] = None
                   ) -> Tuple[StateEdge, ...]:
        current = str(from_state)
        result = []
        for edge in self.edges:
            if edge.from_state != current:
                continue
            if action is not None and not action_matches_edge(action, edge):
                continue
            result.append(edge)
        return tuple(result)

    def targets_for_action(self, from_state: Any, action: str) -> Tuple[str, ...]:
        return tuple(dict.fromkeys(
            edge.to_state for edge in self.edges_from(from_state, action)))


def action_matches_edge(action: str, edge: StateEdge) -> bool:
    """动作名匹配：声明 action 本身 / 权限码后缀 / 旧规则 id 后缀。"""
    if not action:
        return False
    text = str(action)
    if edge.action == text:
        return True
    for ref in (edge.permission, edge.action):
        if not ref:
            continue
        if ref == text:
            return True
        if ref.rsplit(':', 1)[-1] == text or ref.rsplit('.', 1)[-1] == text:
            return True
    rule = edge.transition
    rule_id = str(getattr(rule, 'id', '') or '')
    if rule_id and (rule_id == text or rule_id.endswith('_' + text)):
        return True
    return False


def _raw_declaration(object_type: str, schema_dir: Optional[Path]) -> Optional[Dict[str, Any]]:
    if schema_dir is None:
        from meta.core.declaration_loader import load_declaration
        return load_declaration(object_type)
    path = Path(schema_dir) / ('%s.yaml' % object_type)
    if not path.exists():
        return None
    try:
        data = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER)
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def _rules_as_transitions(object_type: str, data: Dict[str, Any],
                          state_field: str) -> List[Transition]:
    """遗留对象（仅声明 rules[state_transition]）派生图边；迁移后自动失效。"""
    from meta.core.yaml_loader import parse_state_transition

    result: List[Transition] = []
    for index, raw in enumerate(data.get('rules') or []):
        if not isinstance(raw, dict):
            continue
        if str(raw.get('type') or raw.get('rule_type') or '').lower() != 'state_transition':
            continue
        if str(raw.get('state_field') or 'status') != state_field:
            continue
        rule = parse_state_transition(raw)
        action = str(getattr(rule, 'action_ref', '') or '').strip()
        if action:
            action = action.rsplit(':', 1)[-1]
        else:
            action = str(getattr(rule, 'id', '') or '')
            suffix = '_' + object_type
            if action.endswith(suffix):
                action = action[:-len(suffix)]
        from_states = tuple(str(s) for s in (getattr(rule, 'from_states', ()) or ()))
        to_state = str(getattr(rule, 'to_state', '') or '')
        if not action or not to_state:
            continue
        result.append(Transition(
            object_type=object_type, action=action,
            from_states=from_states or ('',), to_state=to_state,
            permission=str(getattr(rule, 'action_ref', '') or '') or None,
            source='%s:rules[state_transition:%d]' % (object_type, index)))
    return result


def build_state_graph(object_type: str, state_field: str = 'status',
                      schema_dir: Optional[Path] = None, *,
                      use_cache: bool = True) -> Optional['StateGraph']:
    """唯一状态图构建器：读取 states 目录 + 顶层 transitions 并校验。

    校验口径（TransitionError）：
      · 每条 transition 的 from/to 必须落在 states 目录内（声明了 states 时）；
      · 同 (from, action) 不允许重复声明（变体使用 applies_when 且需互斥）；
      · 终态不允许有出边（除非 states 目录未声明）；
      · 未声明 transitions 的遗留对象由 rules[state_transition] 派生（迁移期只读兜底）。
    """
    base = Path(schema_dir) if schema_dir else SCHEMA_DIR
    cache_key = (str(base), object_type, state_field)
    if use_cache and cache_key in _STATE_GRAPH_CACHE:
        return _STATE_GRAPH_CACHE[cache_key]

    data = _raw_declaration(object_type, schema_dir)
    if data is None:
        if use_cache:
            _STATE_GRAPH_CACHE[cache_key] = None
        return None

    document = data.get('document') or {}
    doc_state_field = (str(document.get('state_field') or 'status')
                       if isinstance(document, dict) else 'status')
    if state_field == 'status' and doc_state_field and doc_state_field != 'status':
        state_field = doc_state_field

    declared = load_transitions(schema_dir).get(object_type) or []
    source = 'transitions'
    if declared:
        transitions = list(declared)
    else:
        transitions = _rules_as_transitions(object_type, data, state_field)
        source = 'rules'
    if not transitions:
        if use_cache:
            _STATE_GRAPH_CACHE[cache_key] = None
        return None

    catalog = [item for item in (data.get('states') or []) if isinstance(item, dict)]
    state_codes: List[str] = [str(item.get('code')) for item in catalog if item.get('code')]
    categories: Dict[str, str] = {
        str(item.get('code')): str(item.get('category') or '')
        for item in catalog if item.get('code')
    }
    state_field_matches = state_field in ('status', doc_state_field or 'status')
    if state_field_matches and not declared and source == 'rules':
        # 遗留非 status 状态字段（如 usage_status）只取对应规则；此时不能用 transitions
        transitions = _rules_as_transitions(object_type, data, state_field)
    if not state_field_matches:
        transitions = _rules_as_transitions(object_type, data, state_field)

    if source == 'transitions' and state_field != (doc_state_field or 'status'):
        # transitions 仅描述 document.state_field，其他字段回落 rules
        transitions = _rules_as_transitions(object_type, data, state_field)
        source = 'rules'
    if not transitions:
        if use_cache:
            _STATE_GRAPH_CACHE[cache_key] = None
        return None

    # 校验 from/to 落在 states 目录 & 终态无出边 & 无重复 (from, action)
    ids = {str(item.get('id') or '') for item in (data.get('fields') or [])
           if isinstance(item, dict)}
    declared_states = set(state_codes)
    terminal_declared = {code for code, cat in categories.items() if cat == 'terminal'}
    seen: Dict[Tuple[str, str], Transition] = {}
    problems: List[str] = []
    for transition in transitions:
        if declared_states:
            for state in list(transition.from_states) + [transition.to_state]:
                if state not in declared_states:
                    problems.append('%s: 状态 %s 未在 states 目录声明' % (
                        transition.source, state))
        if declared_states:
            for from_state in transition.from_states:
                if from_state in terminal_declared and from_state != transition.to_state:
                    problems.append('%s: 终态 %s 不允许出边 → %s' % (
                        transition.source, from_state, transition.to_state))
        for from_state in transition.from_states:
            key = (from_state, transition.action)
            if key in seen and not (transition.applies_when and seen[key].applies_when):
                problems.append('%s: 重复声明 (%s, %s)' % (
                    transition.source, from_state, transition.action))
            seen[key] = transition
    if problems:
        raise TransitionError('；'.join(problems))

    order: List[str] = []
    for code in state_codes:
        if code and code not in order:
            order.append(code)
    edges: List[StateEdge] = []
    targets_by_from: Dict[str, List[str]] = {}
    for transition in transitions:
        for from_state in transition.from_states:
            if from_state not in order:
                order.append(from_state)
            if transition.to_state not in order:
                order.append(transition.to_state)
            target_bucket = targets_by_from.setdefault(from_state, [])
            if transition.to_state not in target_bucket:
                target_bucket.append(transition.to_state)
            edges.append(StateEdge(
                action=transition.action, from_state=from_state,
                to_state=transition.to_state,
                permission=transition.permission, transition=transition))
    for code in order:
        targets_by_from.setdefault(code, [])

    if terminal_declared and declared_states:
        terminal = tuple(code for code in order if code in terminal_declared)
    else:
        terminal = tuple(code for code in order if not targets_by_from.get(code))

    editable_raw = document.get('editable_states') if isinstance(document, dict) else None
    editable = tuple(str(item) for item in (editable_raw or ()))

    graph = StateGraph(
        object_type=object_type, state_field=state_field,
        states=tuple(order),
        transitions={k: tuple(v) for k, v in targets_by_from.items()},
        edges=tuple(edges), terminal=terminal, categories=categories,
        editable_states=editable, rules=tuple(transitions), source=source)
    if use_cache:
        _STATE_GRAPH_CACHE[cache_key] = graph
    return graph


def clear_state_graph_cache() -> None:
    _STATE_GRAPH_CACHE.clear()
