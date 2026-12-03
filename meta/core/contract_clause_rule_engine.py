# -*- coding: utf-8 -*-
"""[M2 2026-12-03] 合同条款规则求值引擎（spec-rule-model-scope §9.3.3 / FR-002）。

职责：
  · 读取 ``contract_clause_rules`` 的 active 行（平台 tenant 0 + 当前租户 N）；
  · 按 ``rule_key`` 合并：租户行覆盖平台行，``enabled=false`` 显式禁用，
    租户新增直接加入；
  · 按合同类型与有效期过滤，按 ``priority, rule_key`` 排序；
  · 用统一谓词求值器（``rule_predicate``）解释每条规则的命中，
    禁止在本模块复制比较逻辑。

分层：本模块位于 ``meta/core``，不得 import ``meta.services``；
运行期缓存与默认数据源由 ``meta/services/contract_clause_rule_service.py`` 负责。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from meta.core import rule_predicate
from meta.core.tenancy import PLATFORM_TENANT_ID

logger = logging.getLogger(__name__)

#: 条款规则支持的比较符（与种子/配置校验保持同一闭集）
OPS: Tuple[str, ...] = ('>=', '>', '<=', '<', '==', '!=', 'in')

_SELECT_SQL = (
    'SELECT tenant_id, rule_key, contract_type_id, when_json, '
    'required_clause_codes_json, priority, enabled, version, '
    'effective_from, effective_to '
    'FROM contract_clause_rules '
    "WHERE status = 'active' AND tenant_id IN (?, ?) "
    'ORDER BY tenant_id ASC, priority ASC, rule_key ASC'
)


@dataclass(frozen=True)
class EffectiveClauseRule:
    """一条对当前租户生效的条款规则（已解析 JSON、已标注来源层）。"""

    rule_key: str
    contract_type_id: Optional[int]
    when: Dict[str, Any]
    required_clause_codes: Tuple[str, ...]
    priority: int
    version: str
    effective_from: Optional[str]
    effective_to: Optional[str]
    tenant_id: int
    enabled: bool
    source_layer: str
    overridden: bool

    def to_rule_dict(self) -> Dict[str, Any]:
        """投影为运行期求值/兼容旧接口使用的规则字典。"""
        return {
            'id': self.rule_key,
            'rule_key': self.rule_key,
            'contract_type_id': self.contract_type_id,
            'when': dict(self.when),
            'required_clause_codes': list(self.required_clause_codes),
            'priority': self.priority,
            'enabled': self.enabled,
            'version': self.version,
            'effective_from': self.effective_from,
            'effective_to': self.effective_to,
            'tenant_id': self.tenant_id,
            'source_layer': self.source_layer,
            'overridden': self.overridden,
        }


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


def _as_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_date(value: Any) -> Optional[date]:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:10]).date()
    except ValueError:
        return None


def _parse_json(raw: Any, default: Any) -> Any:
    if raw is None or raw == '':
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _parse_row(row: Mapping[str, Any],
               source_layer: str) -> Optional[EffectiveClauseRule]:
    """解析一行 DB 记录；形状非法时返回 None（运行期跳过并 warning）。"""
    rule_key = str(row.get('rule_key') or '').strip()
    if not rule_key:
        return None
    when = _parse_json(row.get('when_json'), None)
    if not isinstance(when, dict) or not str(when.get('field') or '').strip():
        logger.warning('跳过非法条款规则 %s: when 缺失或字段为空', rule_key)
        return None
    if str(when.get('op') or '').strip() not in OPS:
        logger.warning('跳过非法条款规则 %s: op=%r 不在闭集', rule_key,
                       when.get('op'))
        return None
    codes = _parse_json(row.get('required_clause_codes_json'), None)
    if not isinstance(codes, (list, tuple)) or not codes:
        logger.warning('跳过非法条款规则 %s: required_clause_codes 为空',
                       rule_key)
        return None
    clean_codes = tuple(str(code).strip() for code in codes
                        if str(code).strip())
    if not clean_codes:
        logger.warning('跳过非法条款规则 %s: required_clause_codes 为空',
                       rule_key)
        return None
    tenant_id = _as_int(row.get('tenant_id')) or PLATFORM_TENANT_ID
    return EffectiveClauseRule(
        rule_key=rule_key,
        contract_type_id=_as_int(row.get('contract_type_id')),
        when=dict(when),
        required_clause_codes=clean_codes,
        priority=_as_int(row.get('priority')) if _as_int(row.get('priority'))
        is not None else 100,
        version=str(row.get('version') or ''),
        effective_from=(str(row.get('effective_from'))
                        if row.get('effective_from') else None),
        effective_to=(str(row.get('effective_to'))
                      if row.get('effective_to') else None),
        tenant_id=tenant_id,
        enabled=_truthy(row.get('enabled')),
        source_layer=source_layer,
        overridden=False,
    )


def merge_rows(rows: Iterable[Mapping[str, Any]],
               tenant_id: int) -> List[EffectiveClauseRule]:
    """平台/租户按 rule_key 合并：租户覆盖平台，租户可新增或禁用。"""
    current = int(tenant_id)
    platform: Dict[str, EffectiveClauseRule] = {}
    tenant: Dict[str, EffectiveClauseRule] = {}
    for row in rows or []:
        row_tenant = _as_int(row.get('tenant_id')) or PLATFORM_TENANT_ID
        layer = 'tenant' if row_tenant == current and current != PLATFORM_TENANT_ID \
            else 'platform'
        parsed = _parse_row(row, layer)
        if parsed is None:
            continue
        bucket = tenant if layer == 'tenant' else platform
        bucket.setdefault(parsed.rule_key, parsed)

    merged: Dict[str, EffectiveClauseRule] = dict(platform)
    for key, rule in tenant.items():
        merged[key] = replace(rule, overridden=key in platform)
    return list(merged.values())


def filter_rules(rules: Iterable[EffectiveClauseRule],
                 contract_type_id: Any = None,
                 on_date: Any = None) -> List[EffectiveClauseRule]:
    """按启用状态、合同类型、有效期过滤，并按 priority / rule_key 排序。"""
    wanted_type = _as_int(contract_type_id)
    target_date = _as_date(on_date) or date.today()
    result: List[EffectiveClauseRule] = []
    for rule in rules or []:
        if not rule.enabled:
            continue
        if rule.contract_type_id is not None and \
                rule.contract_type_id != wanted_type:
            continue
        start = _as_date(rule.effective_from)
        if start is not None and target_date < start:
            continue
        end = _as_date(rule.effective_to)
        if end is not None and target_date > end:
            continue
        result.append(rule)
    result.sort(key=lambda item: (item.priority, item.rule_key))
    return result


def load_active_rows(data_source: Any,
                     tenant_id: int) -> List[Dict[str, Any]]:
    """读取平台 + 当前租户的 active 行；表缺失等异常降级为空。"""
    if data_source is None:
        return []
    try:
        return list(data_source.query(
            _SELECT_SQL, [PLATFORM_TENANT_ID, int(tenant_id)]) or [])
    except Exception as error:  # noqa: BLE001 - 配置缺失不得阻断发布
        logger.warning('读取合同条款规则失败（按空规则处理）: %s', error)
        return []


def effective_rules(tenant_id: int, contract_type_id: Any = None,
                    on_date: Any = None,
                    data_source: Any = None) -> List[EffectiveClauseRule]:
    """租户合并后的生效规则（无缓存；缓存在 service 层）。"""
    rows = load_active_rows(data_source, tenant_id)
    merged = merge_rows(rows, tenant_id)
    return filter_rules(merged, contract_type_id, on_date)


def to_predicate_condition(when: Mapping[str, Any]) -> Dict[str, Any]:
    """把种子/配置形状 ``{field, op, value}`` 适配为统一谓词条件。

    已是谓词 AST 形状（``operator`` / ``value_number`` / ``value_json`` /
    ``value_text``）时原样透传。
    """
    condition = dict(when or {})
    if any(key in condition for key in
           ('operator', 'value_number', 'value_json', 'value_text',
            'field_id')):
        return condition
    value = condition.pop('value', None)
    if isinstance(value, bool):
        condition['value_text'] = 'true' if value else 'false'
    elif isinstance(value, (int, float)):
        condition['value_number'] = value
    elif isinstance(value, (list, tuple, dict)):
        condition['value_json'] = json.dumps(
            value, ensure_ascii=False, sort_keys=True)
    else:
        condition['value_text'] = '' if value is None else str(value)
    return condition


def _as_rule_dict(rule: Any) -> Dict[str, Any]:
    if isinstance(rule, EffectiveClauseRule):
        return rule.to_rule_dict()
    if isinstance(rule, Mapping):
        return dict(rule)
    return {}


def match_rule(contract: Mapping[str, Any], rule: Any) -> Dict[str, Any]:
    """求值单条规则并输出 explain 口径。

    ``field`` 缺失或实际值为 ``None`` 时不命中（与旧比较器一致）。
    """
    data = _as_rule_dict(rule)
    when = data.get('when') if isinstance(data.get('when'), Mapping) else {}
    field = str(when.get('field') or '').strip()
    outcome: Dict[str, Any] = {
        'rule_key': str(data.get('rule_key') or data.get('id') or ''),
        'source_layer': data.get('source_layer') or 'platform',
        'overridden': bool(data.get('overridden')),
        'version': data.get('version'),
        'required_clause_codes': list(data.get('required_clause_codes') or []),
        'matched': False,
        'skipped': False,
        'reason': '',
        'conditions': [],
    }
    if not field:
        outcome.update(skipped=True, reason='invalid_condition')
        return outcome
    record = contract or {}
    if field not in record:
        outcome.update(skipped=True, reason='field_missing')
        return outcome
    actual = record.get(field)
    if actual is None:
        outcome.update(skipped=True, reason='field_null')
        return outcome
    condition = to_predicate_condition(when)
    if isinstance(actual, bool) or isinstance(when.get('value'), bool):
        # 与旧比较器口径对齐：bool 双方转 0/1 真值后再比较
        # （统一谓词不把 1 == True 视为相等）。
        actual = 1 if _truthy(actual) else 0
        condition = dict(condition)
        condition.pop('value_text', None)
        condition.pop('value_json', None)
        condition['value_number'] = 1 if _truthy(when.get('value')) else 0
    result = rule_predicate.evaluate({field: actual}, condition)
    outcome['conditions'] = result.explain
    outcome['matched'] = result.passed
    if not result.passed:
        outcome['reason'] = 'condition_not_met'
    return outcome


def evaluate_codes(contract: Mapping[str, Any],
                   rules: Iterable[Any]) -> List[str]:
    """返回命中规则要求的条款编码（去重升序）。"""
    codes = set()
    for rule in rules or []:
        outcome = match_rule(contract, rule)
        if outcome['matched']:
            codes.update(str(code).strip()
                         for code in outcome['required_clause_codes']
                         if str(code).strip())
    return sorted(codes)


def explain_rules(contract: Mapping[str, Any],
                  rules: Iterable[Any]) -> List[Dict[str, Any]]:
    """逐条规则输出命中解释（trace / explain 共用）。"""
    return [match_rule(contract, rule) for rule in rules or []]