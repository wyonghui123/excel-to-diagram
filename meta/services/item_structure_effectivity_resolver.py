# -*- coding: utf-8 -*-
"""统一 effectivity 解析器 —— 日期闸门 + 非日期区间 + 上下文 + 原因码。

依据: docs/specs/spec-plm-config-effectivity-mbom-recon-2026-12-06.md
      FR-D5-01 / FR-D5-02 / FR-D5-03 / FR-D5-04 / FR-D5-05 / §9.3.1

定位: 展开、选配校验、规则引擎、配置求解、结构对账与只读解析接口共用的
      单一判定口径；不写库、不反向依赖上述服务（避免循环导入）。

口径（消费方不得自行解释）:
  1. 日期闸门：行 `valid_from/valid_to` 不覆盖 `as_of` → 不生效 `DATE_GATE_FAILED`，
     并附 `OUT_DATE_WINDOW` 告警（原因码常量同时保留 `OUT_DATE_WINDOW`）。
  2. 非日期类型（serial / msn / block / lot / variant）：
     - 同类型多区间为 OR，不同类型之间为 AND；
     - 某类型有行数据但上下文缺失 → 不生效 + `CONTEXT_MISSING` 告警，不报错；
     - 上下文有值但无区间命中 → `NO_MATCHING_WINDOW`。
  3. 区间比较：两端与上下文值先 trim；均为纯数字文本时按数值比较，否则按
     大小写不敏感字典序比较；闭区间；`range_to` 为空表示无上限。
  4. R19：同一 `line_id + effectivity_type` 闭区间不得重叠；解析遇存量重叠
     抛 `EFF_RANGE_OVERLAP`（保存侧由守卫转 422）。
  5. R20：同一组件在相同父级/相同匹配键下同一上下文命中多行 → `EFF_AMBIGUOUS`。
     默认仅日期上下文不触发，保持 NFR-002 向后兼容。
  6. 结构头多版本同时命中沿用 `item_structure_version_ambiguous`。

数据源查询失败 / 子表不存在一律 fail-open（视为无 effectivity 行），
不阻断只读链路；写入侧守卫另行 fail-open。
"""

import json
import logging
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core.metadata_resolver import MetadataResolver
from meta.core.sql_predicates import in_clause
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

#: 非日期 effectivity 类型（与 YAML enum_values 同源）
EFFECTIVITY_TYPES = ('serial', 'msn', 'block', 'lot', 'variant')

#: 上下文键 → effectivity_type
CONTEXT_KEY_BY_TYPE = {
    'serial': 'serial_no',
    'msn': 'msn_no',
    'block': 'block_no',
    'lot': 'lot_no',
}

CONTEXT_KEYS = ('as_of', 'serial_no', 'msn_no', 'block_no', 'lot_no',
                'variant_values')

#: 机器可读原因码（NFR-003；前端不硬编码文案）
REASON_IN_DATE_WINDOW = 'IN_DATE_WINDOW'
REASON_OUT_DATE_WINDOW = 'OUT_DATE_WINDOW'
REASON_CONTEXT_MISSING = 'CONTEXT_MISSING'
REASON_NO_MATCHING_WINDOW = 'NO_MATCHING_WINDOW'
REASON_DATE_GATE_FAILED = 'DATE_GATE_FAILED'
REASON_CODES = (
    REASON_IN_DATE_WINDOW,
    REASON_OUT_DATE_WINDOW,
    REASON_CONTEXT_MISSING,
    REASON_NO_MATCHING_WINDOW,
    REASON_DATE_GATE_FAILED,
)

#: 错误码（与 Spec IF-001 / FR-D5-04 对齐）
CODE_CONTEXT_INVALID = 'EFF_CONTEXT_INVALID'
CODE_AMBIGUOUS = 'EFF_AMBIGUOUS'
CODE_RANGE_OVERLAP = 'EFF_RANGE_OVERLAP'
CODE_VERSION_AMBIGUOUS = 'item_structure_version_ambiguous'

_FAR_FUTURE = '9999-12-31'
_NUMERIC_PATTERN = re.compile(r'^[+-]?\d+(?:\.\d+)?$')
_DATE_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')

#: 原因码人类可读消息（NFR-003）
REASON_MESSAGES = {
    REASON_IN_DATE_WINDOW: '日期窗口覆盖 as_of，且无非日期 effectivity 限制',
    REASON_OUT_DATE_WINDOW: '日期窗口未覆盖 as_of',
    REASON_CONTEXT_MISSING: '该行声明了 effectivity，但请求未提供对应上下文值',
    REASON_NO_MATCHING_WINDOW: '上下文值未命中该行任一 effectivity 区间',
    REASON_DATE_GATE_FAILED: '日期窗口未覆盖 as_of，未进入非日期 effectivity 判定',
}


class EffectivityError(ValueError):
    """effectivity 判定 / 守卫失败。`code` 供 API 映射 HTTP 状态。"""

    def __init__(self, message: str, code: str = CODE_CONTEXT_INVALID,
                 details: Optional[Dict[str, Any]] = None,
                 rule: str = '', field_name: str = ''):
        super().__init__(message)
        self.code = code
        self.details = details or {}
        self.rule = rule or code
        self.field_name = field_name

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'message': str(self),
            'details': self.details,
            'rule': self.rule,
            'field_name': self.field_name,
        }


# ---------- 基础归一 ----------

def _text(value: Any) -> str:
    if value is None:
        return ''
    return str(value).strip()


def to_date_text(value: Any) -> str:
    """把 DATETIME / date / str 截断为 yyyy-mm-dd 文本。"""
    if value is None:
        return ''
    return str(value).strip()[:10]


def normalize_as_of(value: Any, *, default_today: bool = True) -> str:
    """校验并归一 as_of；非法格式抛 `EFF_CONTEXT_INVALID`。"""
    text = _text(value)
    if not text:
        return date.today().isoformat() if default_today else ''
    text = text[:10]
    if not _DATE_PATTERN.match(text):
        raise EffectivityError(
            f'as_of 必须是 YYYY-MM-DD 日期: {value!r}',
            code=CODE_CONTEXT_INVALID, field_name='as_of')
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise EffectivityError(
            f'as_of 不是合法日期: {value!r}',
            code=CODE_CONTEXT_INVALID, field_name='as_of') from exc
    return text


def covers(as_of: Any, valid_from: Any, valid_to: Any) -> bool:
    """闭区间日期闸门：valid_from/valid_to 覆盖 as_of 即通过（空表示无界）。"""
    as_of_text = to_date_text(as_of)
    if not as_of_text:
        return True
    start = to_date_text(valid_from)
    end = to_date_text(valid_to) or _FAR_FUTURE
    if start and start > as_of_text:
        return False
    if end < as_of_text:
        return False
    return True


# ---------- 上下文 ----------

def _normalize_context_scalar(value: Any, field_name: str) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple, set)):
        raise EffectivityError(
            f'{field_name} 必须是标量值',
            code=CODE_CONTEXT_INVALID, field_name=field_name)
    text = _text(value)
    return text or None


def normalize_variant_values(value: Any) -> Dict[str, List[str]]:
    """归一 `variant_values`：{特征编码: 标量或列表} → {code: [文本...]}。"""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise EffectivityError(
            'variant_values 必须是对象',
            code=CODE_CONTEXT_INVALID, field_name='variant_values')
    normalized: Dict[str, List[str]] = {}
    for raw_code, raw_value in value.items():
        code = _text(raw_code)
        if not code:
            raise EffectivityError(
                'variant_values 的特征编码不能为空',
                code=CODE_CONTEXT_INVALID, field_name='variant_values')
        if isinstance(raw_value, Mapping):
            raise EffectivityError(
                f'variant_values[{code}] 不能是对象',
                code=CODE_CONTEXT_INVALID, field_name='variant_values')
        values = raw_value if isinstance(raw_value, (list, tuple, set)) \
            else [raw_value]
        items: List[str] = []
        for item in values:
            if isinstance(item, (Mapping, list, tuple, set)):
                raise EffectivityError(
                    f'variant_values[{code}] 的取值必须是标量',
                    code=CODE_CONTEXT_INVALID, field_name='variant_values')
            text = _text(item)
            if text:
                items.append(text)
        normalized[code] = items
    return normalized


def normalize_context(effectivity_context: Any = None,
                      as_of: Any = None) -> Dict[str, Any]:
    """归一 effectivity 上下文；未知键忽略（兼容 configuration.context_json）。"""
    if effectivity_context is None:
        raw: Mapping[str, Any] = {}
    elif isinstance(effectivity_context, Mapping):
        raw = effectivity_context
    else:
        raise EffectivityError(
            'effectivity_context 必须是对象',
            code=CODE_CONTEXT_INVALID, field_name='effectivity_context')

    explicit_as_of = _text(as_of)
    context_as_of = raw.get('as_of')
    chosen_as_of = explicit_as_of or context_as_of
    as_of_text = normalize_as_of(chosen_as_of)

    context: Dict[str, Any] = {
        'as_of': as_of_text,
        'serial_no': _normalize_context_scalar(raw.get('serial_no'), 'serial_no'),
        'msn_no': _normalize_context_scalar(raw.get('msn_no'), 'msn_no'),
        'block_no': _normalize_context_scalar(raw.get('block_no'), 'block_no'),
        'lot_no': _normalize_context_scalar(raw.get('lot_no'), 'lot_no'),
        'variant_values': normalize_variant_values(raw.get('variant_values')),
    }
    return context


def context_has_non_date(context: Optional[Mapping[str, Any]]) -> bool:
    """是否提供了任一非日期上下文（serial/msn/block/lot/variant）。"""
    if not context:
        return False
    for key in ('serial_no', 'msn_no', 'block_no', 'lot_no'):
        if _text(context.get(key)):
            return True
    variant_values = context.get('variant_values') or {}
    return any(v for v in variant_values.values()) if isinstance(
        variant_values, Mapping) else bool(variant_values)


# ---------- 区间比较 ----------

def _is_numeric_text(value: str) -> bool:
    return bool(value) and bool(_NUMERIC_PATTERN.match(value))


def _decimal(value: str) -> Decimal:
    try:
        return Decimal(value)
    except (InvalidOperation, ValueError):
        return Decimal('0')


def compare_range_value(left: Any, right: Any, *, numeric: bool = False) -> int:
    """按统一口径比较两个区间值；返回 -1 / 0 / 1。"""
    left_text = _text(left)
    right_text = _text(right)
    if numeric and _is_numeric_text(left_text) and _is_numeric_text(right_text):
        a, b = _decimal(left_text), _decimal(right_text)
    else:
        a, b = left_text.casefold(), right_text.casefold()
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


def _numeric_mode(values: Sequence[str]) -> bool:
    return all(_is_numeric_text(v) for v in values if v)


def normalize_range_bounds(effectivity_type: str, range_from: Any,
                           range_to: Any) -> Tuple[str, str]:
    """校验区间起止（trim + 闭区间起点必填 + 起止顺序）。"""
    start = _text(range_from)
    end = _text(range_to)
    if effectivity_type == 'variant':
        return start, end
    if not start:
        raise EffectivityError(
            f'{effectivity_type} effectivity 的区间起点 range_from 必填',
            code=CODE_CONTEXT_INVALID, field_name='range_from')
    if end:
        numeric = _numeric_mode([start, end])
        if compare_range_value(start, end, numeric=numeric) > 0:
            raise EffectivityError(
                f'effectivity 区间起点 {start} 大于终点 {end}',
                code=CODE_CONTEXT_INVALID, field_name='range_from')
    return start, end


def range_contains(value: Any, range_from: Any, range_to: Any) -> bool:
    """闭区间判定：value 是否落在 [range_from, range_to]。"""
    val = _text(value)
    if not val:
        return False
    start = _text(range_from)
    end = _text(range_to)
    if not start:
        return False
    numeric = _numeric_mode([val, start, end])
    if compare_range_value(val, start, numeric=numeric) < 0:
        return False
    if end and compare_range_value(val, end, numeric=numeric) > 0:
        return False
    return True


def ranges_overlap(a_from: Any, a_to: Any, b_from: Any,
                   b_to: Any) -> bool:
    """两个闭区间是否重叠；空终点表示无上限。"""
    a_start, a_end = _text(a_from), _text(a_to)
    b_start, b_end = _text(b_from), _text(b_to)
    if not a_start or not b_start:
        return False
    numeric = _numeric_mode([a_start, a_end, b_start, b_end])
    # a 的终点必须 >= b 的起点（或 a 无上限）
    if a_end and compare_range_value(a_end, b_start, numeric=numeric) < 0:
        return False
    # b 的终点必须 >= a 的起点（或 b 无上限）
    if b_end and compare_range_value(b_end, a_start, numeric=numeric) < 0:
        return False
    return True


# ---------- 变型表达式 ----------

def normalize_variant_expr(expr: Any) -> Dict[str, List[str]]:
    """归一 `{attribute_code: [value...]}` 表达式；支持 JSON 文本。"""
    if expr is None:
        return {}
    if isinstance(expr, str):
        text = expr.strip()
        if not text:
            return {}
        try:
            expr = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise EffectivityError(
                f'variant_expr 不是合法 JSON: {exc}',
                code=CODE_CONTEXT_INVALID, field_name='variant_expr') from exc
    if not isinstance(expr, Mapping):
        raise EffectivityError(
            'variant_expr 必须是 {特征编码: [取值...]} 对象',
            code=CODE_CONTEXT_INVALID, field_name='variant_expr')
    normalized: Dict[str, List[str]] = {}
    for raw_code, raw_value in expr.items():
        code = _text(raw_code)
        if not code:
            raise EffectivityError(
                'variant_expr 的特征编码不能为空',
                code=CODE_CONTEXT_INVALID, field_name='variant_expr')
        if isinstance(raw_value, Mapping):
            raise EffectivityError(
                f'variant_expr[{code}] 不能是对象',
                code=CODE_CONTEXT_INVALID, field_name='variant_expr')
        values = raw_value if isinstance(raw_value, (list, tuple, set)) \
            else [raw_value]
        items: List[str] = []
        for item in values:
            if isinstance(item, (Mapping, list, tuple, set)):
                raise EffectivityError(
                    f'variant_expr[{code}] 的取值必须是标量',
                    code=CODE_CONTEXT_INVALID, field_name='variant_expr')
            text = _text(item)
            if text:
                items.append(text)
        normalized[code] = items
    return normalized


def variant_matches(expr: Any, variant_values: Any) -> bool:
    """变型表达式判定：特征间 AND，特征内多值 OR。"""
    normalized_expr = normalize_variant_expr(expr)
    if not normalized_expr:
        return True
    if not isinstance(variant_values, Mapping) or not variant_values:
        return False
    actual_by_code: Dict[str, List[str]] = {}
    for raw_code, raw_value in variant_values.items():
        code = _text(raw_code)
        values = raw_value if isinstance(raw_value, (list, tuple, set)) \
            else [raw_value]
        actual_by_code[code] = [_text(v) for v in values if _text(v)]
    for code, expected in normalized_expr.items():
        actual = actual_by_code.get(code) or []
        if not actual:
            return False
        if not any(value in actual for value in expected):
            return False
    return True


# ---------- R19 行内区间校验 ----------

def _row_type(row: Mapping[str, Any]) -> str:
    return _text(row.get('effectivity_type'))


def validate_line_effectivity_rows(rows: Iterable[Mapping[str, Any]],
                                   line_id: Any = None) -> None:
    """R19：校验同一行同一类型区间不重叠、区间起止合法、变型表达式合法。"""
    grouped: Dict[str, List[Mapping[str, Any]]] = {}
    for row in rows or []:
        etype = _row_type(row)
        if etype not in EFFECTIVITY_TYPES:
            raise EffectivityError(
                f'不支持的 effectivity_type: {etype!r}',
                code=CODE_CONTEXT_INVALID,
                details={'line_id': line_id, 'effectivity_type': etype},
                field_name='effectivity_type')
        if etype == 'variant':
            normalize_variant_expr(row.get('variant_expr'))
            continue
        normalize_range_bounds(etype, row.get('range_from'), row.get('range_to'))
        grouped.setdefault(etype, []).append(row)

    for etype, items in grouped.items():
        ordered = sorted(
            items,
            key=lambda r: (_text(r.get('range_from')).casefold(),
                           _text(r.get('range_to')).casefold()))
        for index, left in enumerate(ordered):
            for right in ordered[index + 1:]:
                if ranges_overlap(left.get('range_from'), left.get('range_to'),
                                  right.get('range_from'), right.get('range_to')):
                    raise EffectivityError(
                        f'同一结构行的 {etype} effectivity 区间重叠: '
                        f"{left.get('range_from')}~{left.get('range_to') or '∞'} 与 "
                        f"{right.get('range_from')}~{right.get('range_to') or '∞'}",
                        code=CODE_RANGE_OVERLAP,
                        details={
                            'line_id': line_id,
                            'effectivity_type': etype,
                            'row_ids': [left.get('id'), right.get('id')],
                            'ranges': [
                                {'range_from': left.get('range_from'),
                                 'range_to': left.get('range_to')},
                                {'range_from': right.get('range_from'),
                                 'range_to': right.get('range_to')},
                            ],
                        },
                        field_name='range_from')


# ---------- 单行判定 ----------

def _date_window(line: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        'valid_from': to_date_text(line.get('valid_from')) or None,
        'valid_to': to_date_text(line.get('valid_to')) or None,
    }


def _row_summary(row: Mapping[str, Any]) -> Dict[str, Any]:
    variant_expr = row.get('variant_expr')
    if row.get('effectivity_type') == 'variant' and variant_expr is not None:
        try:
            variant_expr = normalize_variant_expr(variant_expr)
        except EffectivityError:
            pass
    return {
        'id': row.get('id'),
        'line_id': row.get('line_id'),
        'effectivity_type': row.get('effectivity_type'),
        'range_from': row.get('range_from'),
        'range_to': row.get('range_to'),
        'variant_expr': variant_expr,
        'seq': row.get('seq'),
    }


def _result(included: bool, reason_code: str, line: Mapping[str, Any],
            matched_effectivity: Optional[List[Dict[str, Any]]] = None,
            warnings: Optional[List[Dict[str, Any]]] = None,
            matched_window: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if matched_window is None and reason_code != REASON_DATE_GATE_FAILED:
        matched_window = {
            'date': _date_window(line),
            'effectivity': matched_effectivity or [],
        }
    return {
        'included': bool(included),
        'reason_code': reason_code,
        'matched_window': matched_window,
        'warnings': warnings or [],
    }


def _warning(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    payload = {'code': code, 'rule': code, 'message': message}
    payload.update(extra)
    return payload


def evaluate_line_effectivity(line: Mapping[str, Any],
                              effectivity_rows: Optional[Iterable[Mapping[str, Any]]] = None,
                              context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """判定单行是否生效，返回 `{included, reason_code, matched_window, warnings}`。"""
    rows = list(effectivity_rows or [])
    normalized_context = context if isinstance(context, Mapping) \
        and 'as_of' in context else normalize_context(context)
    as_of = normalized_context.get('as_of') or date.today().isoformat()

    # 1. 日期粗粒度闸门
    if not covers(as_of, line.get('valid_from'), line.get('valid_to')):
        return _result(
            False, REASON_DATE_GATE_FAILED, line, matched_window=None,
            warnings=[_warning(
                REASON_OUT_DATE_WINDOW,
                f"日期窗口 {_date_window(line)} 未覆盖 as_of {as_of}",
                line_id=line.get('id'),
                reason_code=REASON_DATE_GATE_FAILED,
            )])

    if not rows:
        return _result(True, REASON_IN_DATE_WINDOW, line)

    # R19：存量区间重叠在解析侧报 409
    validate_line_effectivity_rows(rows, line_id=line.get('id'))

    grouped: Dict[str, List[Mapping[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(_row_type(row), []).append(row)

    matched: List[Dict[str, Any]] = []
    for etype in EFFECTIVITY_TYPES:
        type_rows = grouped.get(etype)
        if not type_rows:
            continue
        if etype == 'variant':
            variant_values = normalized_context.get('variant_values') or {}
            if not variant_values:
                return _result(
                    False, REASON_CONTEXT_MISSING, line, matched,
                    warnings=[_warning(
                        REASON_CONTEXT_MISSING,
                        '该行带 variant effectivity，但请求未提供 variant_values',
                        line_id=line.get('id'), effectivity_type=etype,
                        field='variant_values')])
            hits = [row for row in type_rows
                    if variant_matches(row.get('variant_expr'), variant_values)]
            if not hits:
                return _result(False, REASON_NO_MATCHING_WINDOW, line, matched)
            matched.extend(_row_summary(row) for row in hits)
            continue

        context_key = CONTEXT_KEY_BY_TYPE[etype]
        value = normalized_context.get(context_key)
        if not _text(value):
            return _result(
                False, REASON_CONTEXT_MISSING, line, matched,
                warnings=[_warning(
                    REASON_CONTEXT_MISSING,
                    f'该行带 {etype} effectivity，但请求未提供 {context_key}',
                    line_id=line.get('id'), effectivity_type=etype,
                    field=context_key)])
        hits = [row for row in type_rows
                if range_contains(value, row.get('range_from'), row.get('range_to'))]
        if not hits:
            return _result(False, REASON_NO_MATCHING_WINDOW, line, matched)
        matched.extend(_row_summary(row) for row in hits)

    return _result(True, REASON_IN_DATE_WINDOW, line, matched)


# ---------- R20 多行命中歧义 ----------

def _match_key(line: Mapping[str, Any]) -> Tuple[str, str, str]:
    return (
        _text(line.get('component_item_id')),
        _text(line.get('substitute_group_code')),
        _text(line.get('operation_seq')),
    )


def check_component_ambiguity(
        lines: Sequence[Mapping[str, Any]],
        evaluated: Mapping[Any, Mapping[str, Any]],
        effectivity_by_line: Optional[Mapping[Any, Sequence[Mapping[str, Any]]]] = None,
        context: Optional[Mapping[str, Any]] = None) -> None:
    """R20：同一父级 + 相同匹配键下，同一上下文同时命中多行 → EFF_AMBIGUOUS。"""
    effectivity_by_line = effectivity_by_line or {}
    include_plain = context_has_non_date(context)
    groups: Dict[Tuple[str, str, str], List[Mapping[str, Any]]] = {}
    for line in lines:
        line_id = line.get('id')
        result = evaluated.get(line_id) or {}
        if not result.get('included'):
            continue
        groups.setdefault(_match_key(line), []).append(line)

    for key, group in groups.items():
        if len(group) < 2:
            continue
        if not include_plain:
            has_effectivity = any(
                effectivity_by_line.get(line.get('id')) for line in group)
            if not has_effectivity:
                continue
        line_ids = [line.get('id') for line in group]
        candidates = []
        for line in group:
            item = {
                'line_id': line.get('id'),
                'line_no': line.get('line_no'),
                'component_item_id': line.get('component_item_id'),
                'structure_id': line.get('structure_id'),
                'valid_from': line.get('valid_from'),
                'valid_to': line.get('valid_to'),
                'reason_code': (evaluated.get(line.get('id')) or {}).get('reason_code'),
            }
            candidates.append(item)
        raise EffectivityError(
            f"同一组件 {key[0]} 在相同父级/匹配键下同时命中 {len(group)} 行: {line_ids}",
            code=CODE_AMBIGUOUS,
            details={
                'match_key': {
                    'component_item_id': key[0],
                    'substitute_group_code': key[1],
                    'operation_seq': key[2],
                },
                'line_ids': line_ids,
                'candidates': candidates,
            },
            field_name='component_item_id')


# ---------- 解析器（数据源注入） ----------

class EffectivityResolver:
    """带请求级缓存的 effectivity 解析器；查询方法可覆写便于单测。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._effectivity_cache: Dict[Any, List[Dict[str, Any]]] = {}
        self._table_missing = False
        self._structure_cache: Dict[Tuple[Any, ...], Optional[Dict[str, Any]]] = {}

    # ---------- 查询 ----------

    def _effectivity_table(self) -> str:
        return MetadataResolver.table_name(
            'item_structure_line_effectivity',
            'item_structure_line_effectivities')

    def fetch_effectivity_rows(self, line_ids: Sequence[Any]) -> Dict[Any, List[Dict[str, Any]]]:
        """批量读取行 effectivity；子表缺失 / 查询失败 fail-open 返回空。"""
        wanted = []
        seen = set()
        for line_id in line_ids:
            if line_id is None or line_id in seen:
                continue
            seen.add(line_id)
            if line_id not in self._effectivity_cache:
                wanted.append(line_id)
        def _snapshot() -> Dict[Any, List[Dict[str, Any]]]:
            return {line_id: self._effectivity_cache.get(line_id, [])
                    for line_id in line_ids if line_id is not None}

        if not wanted or self._table_missing:
            for line_id in wanted:
                self._effectivity_cache[line_id] = []
            return _snapshot()

        table = self._effectivity_table()
        sql = (f"SELECT id, line_id, effectivity_type, range_from, range_to, "
               f"variant_expr, seq, note FROM {table} "
               f"WHERE {in_clause('line_id', wanted)} "
               f"ORDER BY line_id, effectivity_type, seq, id")
        try:
            sql, params = apply_tenant_scope(
                sql, list(wanted), table, data_source=self.ds)
            rows = self.ds.query(sql, params) or []
        except Exception as e:  # noqa: BLE001 - 子表未迁移 / 桩数据源 → fail-open
            logger.debug('[effectivity_resolver] 读取 effectivity 行失败（按无数据处理）: %s', e)
            self._table_missing = True
            rows = []

        grouped: Dict[Any, List[Dict[str, Any]]] = {line_id: [] for line_id in wanted}
        for row in rows:
            line_id = row.get('line_id')
            if line_id not in grouped:
                grouped[line_id] = []
            grouped[line_id].append(dict(row))
        for line_id, items in grouped.items():
            self._effectivity_cache[line_id] = items
        return _snapshot()

    def fetch_structure(self, structure_id: Any) -> Optional[Dict[str, Any]]:
        sql = ("SELECT * FROM item_structures WHERE id = ?")
        try:
            sql, params = apply_tenant_scope(
                sql, [structure_id], 'item_structures', data_source=self.ds)
            rows = self.ds.query(sql, params) or []
        except Exception as e:
            logger.warning('[effectivity_resolver] 读取结构头失败: %s', e)
            raise
        return dict(rows[0]) if rows else None

    def fetch_structure_lines(self, structure_id: Any) -> List[Dict[str, Any]]:
        sql = ("SELECT * FROM item_structure_lines WHERE structure_id = ? "
               "ORDER BY line_no, id")
        try:
            sql, params = apply_tenant_scope(
                sql, [structure_id], 'item_structure_lines', data_source=self.ds)
            rows = self.ds.query(sql, params) or []
        except Exception as e:
            logger.warning('[effectivity_resolver] 读取结构行失败: %s', e)
            raise
        return [dict(row) for row in rows]

    def find_active_structure(self, item_id: Any, usage: Any,
                              alternative_no: Any, as_of: Any = None) -> Optional[Dict[str, Any]]:
        """按 `status=active + 覆盖日期 + valid_from 倒序` 解析唯一结构版本。"""
        as_of_text = normalize_as_of(as_of)
        cache_key = (_text(item_id), _text(usage), _text(alternative_no), as_of_text)
        if cache_key in self._structure_cache:
            return self._structure_cache[cache_key]
        sql = ("SELECT * FROM item_structures WHERE item_id = ? AND usage = ? "
               "AND alternative_no = ? AND status = 'active' "
               "ORDER BY valid_from DESC, id DESC")
        try:
            sql, params = apply_tenant_scope(
                sql, [item_id, usage, alternative_no], 'item_structures',
                data_source=self.ds)
            rows = self.ds.query(sql, params) or []
        except Exception as e:
            logger.warning('[effectivity_resolver] 解析生效结构失败: %s', e)
            raise
        matched = [dict(row) for row in rows
                   if covers(as_of_text, row.get('valid_from'), row.get('valid_to'))]
        if len(matched) > 1:
            raise EffectivityError(
                f'物料 {item_id} 在 {as_of_text} 命中 {len(matched)} 个生效的 {usage} '
                '结构版本，生效区间重叠（数据异常）',
                code=CODE_VERSION_AMBIGUOUS,
                details={
                    'item_id': item_id,
                    'usage': usage,
                    'alternative_no': alternative_no,
                    'as_of': as_of_text,
                    'candidates': [
                        {'id': row.get('id'), 'revision': row.get('revision'),
                         'valid_from': row.get('valid_from'),
                         'valid_to': row.get('valid_to')}
                        for row in matched
                    ],
                },
                field_name='structure_id')
        result = matched[0] if matched else None
        self._structure_cache[cache_key] = result
        return result

    # ---------- 判定 ----------

    def evaluate_lines(self, lines: Sequence[Mapping[str, Any]],
                       context: Optional[Mapping[str, Any]] = None,
                       check_ambiguity: bool = True) -> Dict[str, Any]:
        """批量判定行；返回 `{'context':..., 'lines':..., 'effectivity_by_line':...}`。"""
        normalized = context if isinstance(context, Mapping) and 'as_of' in context \
            and 'variant_values' in context else normalize_context(context)
        line_ids = [line.get('id') for line in lines]
        effectivity_by_line = self.fetch_effectivity_rows(line_ids)
        evaluated: Dict[Any, Dict[str, Any]] = {}
        output: List[Dict[str, Any]] = []
        for line in lines:
            line_id = line.get('id')
            result = evaluate_line_effectivity(
                line, effectivity_by_line.get(line_id) or [], normalized)
            evaluated[line_id] = result
            output.append({
                'line_id': line_id,
                'line_no': line.get('line_no'),
                'component_item_id': line.get('component_item_id'),
                'included': result['included'],
                'reason_code': result['reason_code'],
                'matched_window': result['matched_window'],
                'warnings': result['warnings'],
            })
        if check_ambiguity:
            check_component_ambiguity(lines, evaluated, effectivity_by_line,
                                      normalized)
        return {
            'context': normalized,
            'lines': output,
            'evaluated': evaluated,
            'effectivity_by_line': effectivity_by_line,
        }

    def resolve_structure(self, structure_id: Any = None, item_id: Any = None,
                          usage: Any = None, alternative_no: Any = None,
                          effectivity_context: Any = None,
                          as_of: Any = None) -> Dict[str, Any]:
        """只读解析视图：结构头摘要 + 每行生效判定。"""
        context = normalize_context(effectivity_context, as_of)
        if _text(structure_id):
            structure = self.fetch_structure(structure_id)
            if not structure:
                raise EffectivityError(
                    f'结构不存在: {structure_id}',
                    code='item_structure_not_found',
                    details={'structure_id': structure_id},
                    field_name='structure_id')
        elif _text(item_id):
            if not _text(usage):
                raise EffectivityError(
                    '按物料解析时必须提供 usage',
                    code=CODE_CONTEXT_INVALID, field_name='usage')
            alt = alternative_no if _text(alternative_no) else 1
            structure = self.find_active_structure(
                item_id, usage, alt, context['as_of'])
            if not structure:
                raise EffectivityError(
                    f"物料 {item_id} 在 {context['as_of']} 没有生效的 {usage} 结构",
                    code='item_structure_no_active_version',
                    details={'item_id': item_id, 'usage': usage,
                             'as_of': context['as_of']},
                    field_name='item_id')
        else:
            raise EffectivityError(
                '必须提供 structure_id 或 item_id + usage',
                code=CODE_CONTEXT_INVALID, field_name='structure_id')

        lines = self.fetch_structure_lines(structure.get('id'))
        evaluated = self.evaluate_lines(lines, context)
        included_count = sum(1 for row in evaluated['lines'] if row['included'])
        return {
            'structure_id': structure.get('id'),
            'item_id': structure.get('item_id'),
            'usage': structure.get('usage'),
            'alternative_no': structure.get('alternative_no'),
            'revision': structure.get('revision'),
            'status': structure.get('status'),
            'valid_from': structure.get('valid_from'),
            'valid_to': structure.get('valid_to'),
            'as_of': context['as_of'],
            'effectivity_context': context,
            'line_count': len(evaluated['lines']),
            'included_count': included_count,
            'excluded_count': len(evaluated['lines']) - included_count,
            'lines': evaluated['lines'],
        }


def filter_effective_lines(lines: Sequence[Mapping[str, Any]],
                           effectivity_by_line: Mapping[Any, Sequence[Mapping[str, Any]]],
                           context: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """按统一解析器过滤生效行（供 explode / select / rule engine 复用）。"""
    result = []
    for line in lines:
        line_id = line.get('id')
        outcome = evaluate_line_effectivity(
            line, effectivity_by_line.get(line_id) or [], context)
        if outcome['included']:
            result.append(line)
    return result
