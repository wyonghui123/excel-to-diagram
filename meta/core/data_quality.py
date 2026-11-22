# -*- coding: utf-8 -*-
"""数据质量（DQ）只读扫描（MDM-P1 / FR-6）。

契约（spec-master-data-governance-2026-11-22 §3.4 / §4.6）：
    - 声明真源：``meta/quality/rules/*.yaml``（独立 loader，不进 ``parse_meta_object``）；
    - ``check`` 闭集，禁止自由表达式 / 脚本；
    - **只读**：只发 ``SELECT``，不写业务表、不落表；
    - 报告写文件（``meta/exports/dq/``），不进入数据库。

明确不复活 ``MetaField.data_quality_rules``（死字段），也不复用
``constraint_engine`` / ``record_validations``（保存期阻断与批量报告语义不同）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

#: 闭集检查器（新增 check 必须改这里并走评审）
ALLOWED_CHECKS = frozenset({
    'required',
    'unique',
    'regex',
    'range',
    'enum_membership',
    'referential_exists',
    'not_null_rate',
    'xref_snapshot_mismatch',
})
SEVERITIES = frozenset({'error', 'warning', 'info'})

#: 报告样本上限（计数不受上限影响）
MAX_SAMPLES = 5

_META_DIR = Path(__file__).resolve().parents[1]
RULES_DIR = _META_DIR / 'quality' / 'rules'
EXPORT_DIR = _META_DIR / 'exports' / 'dq'
LATEST_REPORT_NAME = 'latest.json'

_RULE_KEYS = frozenset({'id', 'object', 'severity', 'check', 'field', 'params'})
_PARAM_KEYS: Dict[str, frozenset] = {
    'required': frozenset(),
    'unique': frozenset({'group'}),
    'regex': frozenset({'pattern'}),
    'range': frozenset({'min', 'max', 'exclusive_min', 'exclusive_max'}),
    'enum_membership': frozenset({'enum_type'}),
    'referential_exists': frozenset({'target_object', 'target_field'}),
    'not_null_rate': frozenset({'threshold'}),
    'xref_snapshot_mismatch': frozenset({
        'item_field', 'partner_type', 'partner_type_field',
        'target_object', 'target_field', 'exempt',
    }),
}
_REQUIRED_PARAMS: Dict[str, frozenset] = {
    'regex': frozenset({'pattern'}),
    'referential_exists': frozenset({'target_object', 'target_field'}),
    'not_null_rate': frozenset({'threshold'}),
    'xref_snapshot_mismatch': frozenset({
        'item_field', 'partner_type', 'target_object', 'target_field',
    }),
}
_EXEMPT_KEYS = frozenset({'field', 'values'})
_DEFAULT_PARTNER_TYPE_FIELD = 'partner_type'


class DqRuleError(ValueError):
    """规则加载 / 校验失败（AC-MDM-12）。"""


@dataclass
class DqRule:
    """一条已校验的 DQ 规则。"""

    id: str
    object: str
    severity: str
    check: str
    field: str
    params: Dict[str, Any] = field(default_factory=dict)
    db_column: str = ''
    source_file: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'object': self.object,
            'severity': self.severity,
            'check': self.check,
            'field': self.field,
            'params': dict(self.params),
        }


@dataclass
class DqRuleResult:
    """单条规则的扫描结果（对齐 §4.6 输出结构）。"""

    rule_id: str
    object: str
    severity: str
    scanned: int = 0
    failed: int = 0
    samples: List[Dict[str, Any]] = field(default_factory=list)
    run_at: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {
            'rule_id': self.rule_id,
            'object': self.object,
            'scanned': self.scanned,
            'failed': self.failed,
            'samples': list(self.samples),
            'severity': self.severity,
            'run_at': self.run_at,
        }


@dataclass
class DqReport:
    """一次扫描的完整报告。"""

    run_at: str
    rules: List[DqRuleResult] = field(default_factory=list)

    @property
    def totals(self) -> Dict[str, int]:
        return {
            'rules': len(self.rules),
            'failed': sum(item.failed for item in self.rules),
            'error': sum(1 for item in self.rules if item.severity == 'error'),
            'warning': sum(1 for item in self.rules if item.severity == 'warning'),
        }

    def as_dict(self) -> Dict[str, Any]:
        return {
            'run_at': self.run_at,
            'totals': self.totals,
            'rules': [item.as_dict() for item in self.rules],
        }


# ─── 规则加载 ───────────────────────────────────────────────────────────

def load_rules(*, rules_dir=None, registry_get=None) -> List[DqRule]:
    """加载并校验全部 DQ 规则；任一非法声明 → ``DqRuleError``。"""
    directory = Path(rules_dir) if rules_dir else RULES_DIR
    if not directory.is_dir():
        raise DqRuleError('DQ 规则目录不存在: {0}'.format(directory))

    resolver = registry_get or _registry_get
    rules: List[DqRule] = []
    seen: Dict[str, str] = {}

    for path in sorted(directory.glob('*.yaml')):
        payload = _read_yaml(path)
        if not isinstance(payload, dict):
            raise DqRuleError('{0}: 顶层必须是映射'.format(path.name))
        if payload.get('version') != 1:
            raise DqRuleError('{0}: 仅支持 version: 1'.format(path.name))
        raw_rules = payload.get('rules')
        if not isinstance(raw_rules, list):
            raise DqRuleError('{0}: rules 必须是列表'.format(path.name))

        for raw in raw_rules:
            rule = _parse_rule(raw, path.name, resolver)
            if rule.id in seen:
                raise DqRuleError('规则 id 重复: {0}（{1} / {2}）'.format(
                    rule.id, seen[rule.id], path.name))
            seen[rule.id] = path.name
            rules.append(rule)

    return rules


def _read_yaml(path: Path) -> Any:
    try:
        with path.open('r', encoding='utf-8') as handle:
            return yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        raise DqRuleError('{0}: YAML 解析失败: {1}'.format(path.name, exc))


def _parse_rule(raw: Any, source: str, registry_get) -> DqRule:
    if not isinstance(raw, dict):
        raise DqRuleError('{0}: rules[] 必须是映射'.format(source))
    unknown = set(raw) - _RULE_KEYS
    if unknown:
        raise DqRuleError('{0}: 未知规则键 {1}'.format(source, sorted(unknown)))

    for key in ('id', 'object', 'severity', 'check', 'field'):
        if not isinstance(raw.get(key), str) or not raw.get(key):
            raise DqRuleError('{0}: 缺少必填键 {1}'.format(source, key))

    rule_id = raw['id']
    check = raw['check']
    severity = raw['severity']
    if check not in ALLOWED_CHECKS:
        raise DqRuleError(
            '{0}: 规则 {1} 的 check={2!r} 不在闭集内'.format(source, rule_id, check))
    if severity not in SEVERITIES:
        raise DqRuleError(
            '{0}: 规则 {1} 的 severity={2!r} 非法'.format(source, rule_id, severity))

    params = _validate_params(raw.get('params'), check, source, rule_id)
    meta_obj = _require_object(raw['object'], registry_get, source, rule_id)
    _field, db_column = _require_field(
        meta_obj, raw['field'], source, rule_id)

    _validate_check_params(check, params, meta_obj, registry_get, source, rule_id)

    return DqRule(
        id=rule_id,
        object=raw['object'],
        severity=severity,
        check=check,
        field=raw['field'],
        params=params,
        db_column=db_column,
        source_file=source,
    )


def _validate_params(raw: Any, check: str, source: str, rule_id: str) -> Dict[str, Any]:
    if raw is None:
        params: Dict[str, Any] = {}
    elif isinstance(raw, dict):
        params = dict(raw)
    else:
        raise DqRuleError('{0}: 规则 {1} 的 params 必须是映射'.format(source, rule_id))

    unknown = set(params) - _PARAM_KEYS[check]
    if unknown:
        raise DqRuleError('{0}: 规则 {1} 的 params 含未知键 {2}'.format(
            source, rule_id, sorted(unknown)))
    missing = _REQUIRED_PARAMS.get(check, frozenset()) - set(params)
    if missing:
        raise DqRuleError('{0}: 规则 {1} 缺 params {2}'.format(
            source, rule_id, sorted(missing)))
    return params


def _validate_check_params(check: str, params: Dict[str, Any], meta_obj,
                           registry_get, source: str, rule_id: str) -> None:
    if check == 'unique' and 'group' in params:
        group = params['group']
        if not isinstance(group, list) or not group:
            raise DqRuleError('{0}: 规则 {1} 的 group 必须是非空列表'.format(source, rule_id))
        for field_id in group:
            _require_field(meta_obj, field_id, source, rule_id)

    if check == 'regex':
        pattern = params.get('pattern')
        try:
            re.compile(str(pattern))
        except re.error as exc:
            raise DqRuleError('{0}: 规则 {1} 的正则非法: {2}'.format(
                source, rule_id, exc))

    if check == 'range':
        if not ({'min', 'max'} & set(params)):
            raise DqRuleError('{0}: 规则 {1} 的 range 至少需要 min 或 max'.format(
                source, rule_id))
        for key in ('min', 'max'):
            if key in params and not _is_number(params[key]):
                raise DqRuleError('{0}: 规则 {1} 的 {2} 必须是数值'.format(
                    source, rule_id, key))

    if check == 'not_null_rate':
        threshold = params.get('threshold')
        if not _is_number(threshold) or not 0 <= float(threshold) <= 1:
            raise DqRuleError('{0}: 规则 {1} 的 threshold 必须在 [0,1]'.format(
                source, rule_id))

    if check == 'referential_exists':
        target_meta = _require_object(
            params['target_object'], registry_get, source, rule_id)
        _require_field(target_meta, params['target_field'], source, rule_id)

    if check == 'xref_snapshot_mismatch':
        item_field = params['item_field']
        _require_field(meta_obj, item_field, source, rule_id)
        target_meta = _require_object(
            params['target_object'], registry_get, source, rule_id)
        _require_field(target_meta, item_field, source, rule_id)
        _require_field(target_meta, params['target_field'], source, rule_id)
        partner_field = params.get(
            'partner_type_field', _DEFAULT_PARTNER_TYPE_FIELD)
        _require_field(target_meta, partner_field, source, rule_id)
        if 'exempt' in params:
            _validate_exempt(params['exempt'], meta_obj, source, rule_id)


def _validate_exempt(raw: Any, meta_obj, source: str, rule_id: str) -> None:
    if not isinstance(raw, dict):
        raise DqRuleError('{0}: 规则 {1} 的 exempt 必须是映射'.format(source, rule_id))
    unknown = set(raw) - _EXEMPT_KEYS
    if unknown:
        raise DqRuleError('{0}: 规则 {1} 的 exempt 含未知键 {2}'.format(
            source, rule_id, sorted(unknown)))
    if 'field' not in raw or 'values' not in raw:
        raise DqRuleError('{0}: 规则 {1} 的 exempt 需要 field / values'.format(
            source, rule_id))
    values = raw['values']
    if not isinstance(values, list) or not values:
        raise DqRuleError('{0}: 规则 {1} 的 exempt.values 必须是非空列表'.format(
            source, rule_id))
    _require_field(meta_obj, raw['field'], source, rule_id)


def _require_object(object_id: str, registry_get, source: str, rule_id: str):
    meta_obj = registry_get(object_id)
    if meta_obj is None:
        raise DqRuleError('{0}: 规则 {1} 的对象 {2} 不存在'.format(
            source, rule_id, object_id))
    return meta_obj


def _require_field(meta_obj, field_id: str, source: str, rule_id: str):
    field = _get_field(meta_obj, field_id)
    if field is None:
        raise DqRuleError('{0}: 规则 {1} 的字段 {2} 不存在于 {3}'.format(
            source, rule_id, field_id, getattr(meta_obj, 'id', '?')))
    if getattr(field, 'computed', False):
        raise DqRuleError('{0}: 规则 {1} 的字段 {2} 是计算字段，不能扫描'.format(
            source, rule_id, field_id))
    storage = getattr(field, 'storage', None)
    storage_value = getattr(storage, 'value', storage)
    if storage_value not in (None, 'stored'):
        raise DqRuleError('{0}: 规则 {1} 的字段 {2} 不是 STORED 列'.format(
            source, rule_id, field_id))
    column = getattr(field, 'db_column', '') or ''
    if not column:
        raise DqRuleError('{0}: 规则 {1} 的字段 {2} 未声明 db_column'.format(
            source, rule_id, field_id))
    return field, column


def _get_field(meta_obj, field_id: str):
    getter = getattr(meta_obj, 'get_field', None)
    if callable(getter):
        return getter(field_id)
    for item in getattr(meta_obj, 'fields', []) or []:
        if getattr(item, 'id', None) == field_id:
            return item
    return None


# ─── 扫描 ───────────────────────────────────────────────────────────────

def scan_data_quality(object_type: Optional[str] = None,
                      rule_id: Optional[str] = None, *,
                      rules: Optional[List[DqRule]] = None,
                      rules_dir=None, data_source=None, output_dir=None,
                      registry_get=None, write_report: bool = True) -> DqReport:
    """只读扫描；默认加载 ``meta/quality/rules/*.yaml`` 并写报告文件。"""
    if rules is None:
        rules = load_rules(rules_dir=rules_dir, registry_get=registry_get)

    selected = [
        rule for rule in rules
        if (not object_type or rule.object == object_type)
        and (not rule_id or rule.id == rule_id)
    ]

    ds = data_source or _default_data_source()
    if ds is None:
        raise DqRuleError('数据源不可用，无法执行 DQ 扫描')

    resolver = registry_get or _registry_get
    run_at = datetime.now().isoformat(timespec='seconds')
    results: List[DqRuleResult] = []
    for rule in selected:
        meta_obj = resolver(rule.object)
        if meta_obj is None:
            raise DqRuleError('对象不存在: {0}'.format(rule.object))
        results.append(_run_rule(rule, ds, meta_obj, run_at, resolver))

    report = DqReport(run_at=run_at, rules=results)
    if write_report:
        _write_report(report, output_dir)
    return report


def _run_rule(rule: DqRule, ds, meta_obj, run_at: str, resolver) -> DqRuleResult:
    table = getattr(meta_obj, 'table_name', '') or ''
    if not table:
        raise DqRuleError('规则 {0} 的对象 {1} 未声明表名'.format(rule.id, rule.object))

    if rule.check == 'required':
        scanned, failed, samples = _check_required(ds, table, rule.db_column)
    elif rule.check == 'unique':
        scanned, failed, samples = _check_unique(ds, table, rule, meta_obj)
    elif rule.check == 'regex':
        scanned, failed, samples = _check_regex(ds, table, rule.db_column,
                                                rule.params['pattern'])
    elif rule.check == 'range':
        scanned, failed, samples = _check_range(ds, table, rule)
    elif rule.check == 'enum_membership':
        scanned, failed, samples = _check_enum(
            ds, table, rule, meta_obj, rule.params)
    elif rule.check == 'referential_exists':
        scanned, failed, samples = _check_referential(ds, table, rule, resolver)
    elif rule.check == 'not_null_rate':
        scanned, failed, samples = _check_not_null_rate(
            ds, table, rule.db_column, float(rule.params['threshold']))
    elif rule.check == 'xref_snapshot_mismatch':
        scanned, failed, samples = _check_xref_snapshot(
            ds, table, rule, meta_obj, resolver)
    else:  # pragma: no cover - load_rules 已拦截
        raise DqRuleError('未实现的 check: {0}'.format(rule.check))

    return DqRuleResult(
        rule_id=rule.id, object=rule.object, severity=rule.severity,
        scanned=scanned, failed=failed, samples=samples[:MAX_SAMPLES],
        run_at=run_at,
    )


def _check_required(ds, table: str, column: str):
    sql = (
        'SELECT COUNT(*) AS scanned, '
        "SUM(CASE WHEN {col} IS NULL OR {col} = '' THEN 1 ELSE 0 END) AS failed "
        'FROM {table}'
    ).format(col=column, table=table)
    row = _first(ds.query(sql, []))
    scanned = _as_int(row.get('scanned')) or 0
    failed = _as_int(row.get('failed')) or 0

    samples_sql = (
        "SELECT id, {col} AS value FROM {table} "
        "WHERE {col} IS NULL OR {col} = '' LIMIT ?"
    ).format(col=column, table=table)
    samples = _rows(ds.query(samples_sql, [MAX_SAMPLES]))
    return scanned, failed, samples


def _check_unique(ds, table: str, rule: DqRule, meta_obj):
    group_columns = [
        _require_field(meta_obj, field_id, rule.source_file or 'rule', rule.id)[1]
        for field_id in (rule.params.get('group') or [])
    ]
    group_columns.append(rule.db_column)
    group_sql = ', '.join(group_columns)

    scanned_sql = (
        "SELECT COUNT(*) AS scanned FROM {table} "
        "WHERE {col} IS NOT NULL AND {col} <> ''"
    ).format(table=table, col=rule.db_column)
    scanned = _as_int(_first(ds.query(scanned_sql, [])).get('scanned')) or 0

    failed_sql = (
        'SELECT COUNT(*) AS failed FROM ('
        'SELECT 1 FROM {table} '
        "WHERE {col} IS NOT NULL AND {col} <> '' "
        'GROUP BY {group} HAVING COUNT(*) > 1) dup'
    ).format(table=table, col=rule.db_column, group=group_sql)
    failed = _as_int(_first(ds.query(failed_sql, [])).get('failed')) or 0

    samples_sql = (
        'SELECT {col} AS value, COUNT(*) AS n FROM {table} '
        "WHERE {col} IS NOT NULL AND {col} <> '' "
        'GROUP BY {group} HAVING COUNT(*) > 1 ORDER BY n DESC LIMIT ?'
    ).format(col=rule.db_column, table=table, group=group_sql)
    samples = _rows(ds.query(samples_sql, [MAX_SAMPLES]))
    return scanned, failed, samples


def _check_regex(ds, table: str, column: str, pattern: str):
    total_sql = 'SELECT COUNT(*) AS scanned FROM {table}'.format(table=table)
    scanned = _as_int(_first(ds.query(total_sql, [])).get('scanned')) or 0

    rows_sql = (
        "SELECT id, {col} AS value FROM {table} "
        "WHERE {col} IS NOT NULL AND {col} <> ''"
    ).format(col=column, table=table)
    regex = re.compile(str(pattern))
    failed = 0
    samples: List[Dict[str, Any]] = []
    for row in _rows(ds.query(rows_sql, [])):
        if regex.fullmatch(str(row.get('value'))) is None:
            failed += 1
            if len(samples) < MAX_SAMPLES:
                samples.append({'id': row.get('id'), 'value': row.get('value')})
    return scanned, failed, samples


def _check_range(ds, table: str, rule: DqRule):
    conditions: List[str] = []
    params: List[Any] = []
    if 'min' in rule.params:
        operator = '<=' if rule.params.get('exclusive_min') else '<'
        conditions.append('{col} {op} ?'.format(col=rule.db_column, op=operator))
        params.append(rule.params['min'])
    if 'max' in rule.params:
        operator = '>=' if rule.params.get('exclusive_max') else '>'
        conditions.append('{col} {op} ?'.format(col=rule.db_column, op=operator))
        params.append(rule.params['max'])
    condition = ' OR '.join(conditions)

    count_sql = (
        'SELECT COUNT(*) AS scanned, '
        'SUM(CASE WHEN {col} IS NOT NULL AND ({cond}) THEN 1 ELSE 0 END) AS failed '
        'FROM {table}'
    ).format(col=rule.db_column, cond=condition, table=table)
    row = _first(ds.query(count_sql, list(params)))
    scanned = _as_int(row.get('scanned')) or 0
    failed = _as_int(row.get('failed')) or 0

    samples_sql = (
        'SELECT id, {col} AS value FROM {table} '
        'WHERE {col} IS NOT NULL AND ({cond}) LIMIT ?'
    ).format(col=rule.db_column, cond=condition, table=table)
    samples = _rows(ds.query(samples_sql, list(params) + [MAX_SAMPLES]))
    return scanned, failed, samples


def _check_enum(ds, table: str, rule: DqRule, meta_obj, params: Dict[str, Any]):
    from meta.core.enum_resolver import get_enum_map, get_enum_type_id

    meta_field = _get_field(meta_obj, rule.field)
    enum_map = get_enum_map(meta_field, ds)
    if not enum_map:
        raise DqRuleError(
            '规则 {0} 的字段 {1} 没有可解析的枚举值域'.format(rule.id, rule.field))
    declared_type = params.get('enum_type')
    actual_type = get_enum_type_id(meta_field)
    if declared_type and actual_type and declared_type != actual_type:
        raise DqRuleError('规则 {0} 的 enum_type={1} 与字段声明 {2} 不一致'.format(
            rule.id, declared_type, actual_type))

    allowed = sorted(enum_map)
    placeholders = ', '.join('?' for _ in allowed)
    count_sql = (
        'SELECT COUNT(*) AS scanned, '
        'SUM(CASE WHEN {col} IS NOT NULL AND {col} NOT IN ({ph}) '
        'THEN 1 ELSE 0 END) AS failed FROM {table}'
    ).format(col=rule.db_column, ph=placeholders, table=table)
    row = _first(ds.query(count_sql, list(allowed)))
    scanned = _as_int(row.get('scanned')) or 0
    failed = _as_int(row.get('failed')) or 0

    samples_sql = (
        'SELECT id, {col} AS value FROM {table} '
        'WHERE {col} IS NOT NULL AND {col} NOT IN ({ph}) LIMIT ?'
    ).format(col=rule.db_column, ph=placeholders, table=table)
    samples = _rows(ds.query(samples_sql, list(allowed) + [MAX_SAMPLES]))
    return scanned, failed, samples


def _check_referential(ds, table: str, rule: DqRule, resolver):
    target_meta = resolver(rule.params['target_object'])
    if target_meta is None:
        raise DqRuleError('规则 {0} 的目标对象不存在'.format(rule.id))
    _field, target_column = _require_field(
        target_meta, rule.params['target_field'], 'scan', rule.id)
    target_table = getattr(target_meta, 'table_name', '') or ''

    condition = (
        "s.{col} IS NOT NULL AND s.{col} <> '' AND NOT EXISTS ("
        'SELECT 1 FROM {target} t WHERE t.{target_col} = s.{col})'
    ).format(col=rule.db_column, target=target_table, target_col=target_column)

    count_sql = (
        'SELECT COUNT(*) AS scanned, '
        'SUM(CASE WHEN {cond} THEN 1 ELSE 0 END) AS failed '
        'FROM {table} s'
    ).format(cond=condition, table=table)
    row = _first(ds.query(count_sql, []))
    scanned = _as_int(row.get('scanned')) or 0
    failed = _as_int(row.get('failed')) or 0

    samples_sql = (
        'SELECT s.id, s.{col} AS value FROM {table} s '
        'WHERE {cond} LIMIT ?'
    ).format(col=rule.db_column, cond=condition, table=table)
    samples = _rows(ds.query(samples_sql, [MAX_SAMPLES]))
    return scanned, failed, samples


def _check_not_null_rate(ds, table: str, column: str, threshold: float):
    sql = (
        'SELECT COUNT(*) AS scanned, '
        "SUM(CASE WHEN {col} IS NULL OR {col} = '' THEN 1 ELSE 0 END) AS nulls "
        'FROM {table}'
    ).format(col=column, table=table)
    row = _first(ds.query(sql, []))
    scanned = _as_int(row.get('scanned')) or 0
    nulls = _as_int(row.get('nulls')) or 0

    non_null_rate = 1.0 if scanned == 0 else (scanned - nulls) / scanned
    if non_null_rate >= threshold:
        return scanned, 0, []

    samples_sql = (
        "SELECT id, {col} AS value FROM {table} "
        "WHERE {col} IS NULL OR {col} = '' LIMIT ?"
    ).format(col=column, table=table)
    samples = _rows(ds.query(samples_sql, [MAX_SAMPLES]))
    return scanned, nulls, samples


def _check_xref_snapshot(ds, table: str, rule: DqRule, meta_obj, resolver):
    _field, item_column = _require_field(
        meta_obj, rule.params['item_field'], 'scan', rule.id)

    target_meta = resolver(rule.params['target_object'])
    if target_meta is None:
        raise DqRuleError('规则 {0} 的目标对象不存在'.format(rule.id))
    _tfield, target_item_column = _require_field(
        target_meta, rule.params['item_field'], 'scan', rule.id)
    _tfield, target_value_column = _require_field(
        target_meta, rule.params['target_field'], 'scan', rule.id)
    partner_field = rule.params.get(
        'partner_type_field', _DEFAULT_PARTNER_TYPE_FIELD)
    _tfield, partner_column = _require_field(
        target_meta, partner_field, 'scan', rule.id)
    target_table = getattr(target_meta, 'table_name', '') or ''

    conditions = [
        's.{col} IS NOT NULL'.format(col=rule.db_column),
        "s.{col} <> ''".format(col=rule.db_column),
        's.{col} IS NOT NULL'.format(col=item_column),
    ]
    params: List[Any] = [rule.params['partner_type']]
    conditions.append(
        'NOT EXISTS (SELECT 1 FROM {target} x '
        'WHERE x.{target_item} = s.{item} '
        'AND x.{partner} = ? '
        'AND x.{target_value} = s.{snapshot})'.format(
            target=target_table, target_item=target_item_column,
            item=item_column, partner=partner_column,
            target_value=target_value_column, snapshot=rule.db_column))

    exempt = rule.params.get('exempt')
    if exempt:
        _field, exempt_column = _require_field(
            meta_obj, exempt['field'], 'scan', rule.id)
        placeholders = ', '.join('?' for _ in exempt['values'])
        conditions.append(
            '(s.{col} IS NULL OR s.{col} NOT IN ({ph}))'.format(
                col=exempt_column, ph=placeholders))
        params.extend(exempt['values'])

    condition = ' AND '.join(conditions)
    count_sql = (
        'SELECT COUNT(*) AS scanned, '
        'SUM(CASE WHEN {cond} THEN 1 ELSE 0 END) AS failed '
        'FROM {table} s'
    ).format(cond=condition, table=table)
    row = _first(ds.query(count_sql, list(params)))
    scanned = _as_int(row.get('scanned')) or 0
    failed = _as_int(row.get('failed')) or 0

    samples_sql = (
        'SELECT s.id, s.{col} AS value FROM {table} s '
        'WHERE {cond} LIMIT ?'
    ).format(col=rule.db_column, cond=condition, table=table)
    samples = _rows(ds.query(samples_sql, list(params) + [MAX_SAMPLES]))
    return scanned, failed, samples


# ─── 报告输出 ───────────────────────────────────────────────────────────

def _write_report(report: DqReport, output_dir=None) -> Path:
    directory = Path(output_dir) if output_dir else EXPORT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report.as_dict(), ensure_ascii=False, indent=2)

    latest = directory / LATEST_REPORT_NAME
    latest.write_text(payload, encoding='utf-8')

    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    (directory / 'dq_{0}.json'.format(stamp)).write_text(payload, encoding='utf-8')
    return latest


# ─── 小工具 ─────────────────────────────────────────────────────────────

def _first(rows) -> Dict[str, Any]:
    rows = rows or []
    if not rows:
        return {}
    return rows[0] or {}


def _rows(rows) -> List[Dict[str, Any]]:
    return [dict(row) for row in (rows or [])]


def _as_int(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def _registry_get(object_id: str):
    try:
        from meta.core.models import registry
        return registry.get(object_id)
    except Exception:
        return None


def _default_data_source():
    try:
        from meta.services.query_service import _get_data_source
        return _get_data_source()
    except Exception:
        return None
