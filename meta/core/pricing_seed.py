# -*- coding: utf-8 -*-
"""[Spec §16 / §17.7] pricing 域种子：声明校验、只读清点、check 与迁移生成

pricing 是 19 个 BO 组成的业务域，没有单一 schema YAML，声明落在
`meta/seeds/pricing.yaml`（按对象分节，records 形状）。

用法:

    python -m meta.core.pricing_seed --inventory [--json]
    python -m meta.core.pricing_seed --check [--json]
    python -m meta.core.pricing_seed --emit-migration --out meta/migrations/vXXX.py

口径（§17.7）:
  1. 只生成配置面 13 对象；A 结构 / B 有效期设置 / C 业务数据 / D 运行时；
  2. rate_record 仅做引用完整性（items 存在性），永不生成价格；
  3. 结果/交易表永不声明、永不生成；
  4. 生成物只 INSERT，按自然键先查后插；引用一律 {bo, code} 解析为 id；
  5. 日期唯一来源 = declared_at + 显式 valid_from，禁用 date.today()。
"""
from __future__ import annotations

import argparse
import json
import pprint
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import yaml

from meta.core.bo_completeness import ERROR, WARN, _issue, format_issues
from meta.core.tenant_sql_guard import has_tenant_column
from meta.core.db_path import get_meta_db_path

#: 声明文件唯一位置（pricing 域，非单对象 schema YAML）
DECLARATION_PATH = Path(__file__).resolve().parents[1] / 'seeds' / 'pricing.yaml'

DOMAIN = 'pricing'

#: 平台配置面种子固定归属的模板租户（不随运行时租户上下文/开关漂移）
TEMPLATE_TENANT_ID = 1

#: 配置面 13 对象（§17.2）
CONFIG_OBJECTS = (
    'factor_catalog',
    'key_schema',
    'lookup_sequence',
    'rate_type',
    'exclusion_group',
    'rate_table',
    'calc_procedure',
    'calc_procedure_step',
    'pricing_determination',
    'allocation_rule',
    'usage_group',
    'pricing_period',
    'external_rate_source',
)
BUSINESS_OBJECTS = ('rate_record',)
RESULT_OBJECTS = (
    'calc_result',
    'calc_detail',
    'adjustment',
    'allocation_result',
    'cumulative_usage',
)

#: 19 对象 → 物理表
TABLE_BY_OBJECT: Dict[str, str] = {
    'factor_catalog': 'factor_catalogs',
    'key_schema': 'key_schemas',
    'lookup_sequence': 'lookup_sequences',
    'rate_type': 'rate_types',
    'exclusion_group': 'exclusion_groups',
    'rate_table': 'rate_tables',
    'calc_procedure': 'calc_procedures',
    'calc_procedure_step': 'calc_procedure_steps',
    'pricing_determination': 'pricing_determinations',
    'allocation_rule': 'allocation_rules',
    'usage_group': 'usage_groups',
    'pricing_period': 'pricing_periods',
    'external_rate_source': 'external_rate_sources',
    'rate_record': 'rate_records',
    'calc_result': 'calc_results',
    'calc_detail': 'calc_details',
    'adjustment': 'adjustments',
    'allocation_result': 'allocation_results',
    'cumulative_usage': 'cumulative_usages',
}

LAYER_BY_OBJECT: Dict[str, str] = {}
LAYER_BY_OBJECT.update({bo: 'config' for bo in CONFIG_OBJECTS})
LAYER_BY_OBJECT.update({bo: 'business' for bo in BUSINESS_OBJECTS})
LAYER_BY_OBJECT.update({bo: 'result' for bo in RESULT_OBJECTS})

#: rate_type 字段枚举（与 meta/schemas/rate_type.yaml 保持同步）
RATE_CLASSES = frozenset(
    {'price', 'discount_surcharge', 'tax', 'freight', 'statistical'})
CALC_TYPES = frozenset({'percent', 'fixed', 'quantity', 'formula'})
RATE_SOURCES = frozenset({'rate_record', 'external_quote', 'formula'})
SIGNS = frozenset({'+', '-'})
ROUNDINGS = frozenset({
    'none', 'round', 'ceil', 'floor',
    'half_up', 'half_even', 'toward_zero', 'away_from_zero',
})


@dataclass(frozen=True)
class ObjectSpec:
    """一个配置对象的声明契约（字段名 = YAML 字段名 = 物理列名）。"""

    bo: str
    table: str
    seed_class: str                      # A / B / C / D
    natural_key: Tuple[str, ...]
    allowed: Tuple[str, ...] = ()
    required: Tuple[str, ...] = ()
    defaults: Dict[str, Any] = field(default_factory=dict)
    json_fields: Tuple[str, ...] = ()
    refs: Dict[str, str] = field(default_factory=dict)  # 字段别名 → 目标 BO
    empty_only: bool = False
    empty_reason: str = ''

    def column(self, name: str) -> str:
        """声明字段名 → 物理列名（引用字段统一补 `_id`）。"""
        return name + '_id' if name in self.refs else name


#: 拓扑顺序（§17.4）：因子 → 键 → 序列 → 类型 → 排斥组 → 价目表 → 过程 → 步骤 → 确定
OBJECT_SPECS: Tuple[ObjectSpec, ...] = (
    ObjectSpec(
        bo='factor_catalog', table='factor_catalogs', seed_class='A',
        natural_key=('object_type', 'field_id'),
        allowed=('object_type', 'field_id', 'source_type', 'is_price_relevant',
                 'description'),
        required=('object_type', 'field_id'),
        defaults={'source_type': 'master', 'is_price_relevant': True},
    ),
    ObjectSpec(
        bo='key_schema', table='key_schemas', seed_class='A',
        natural_key=('code',),
        allowed=('code', 'name', 'key_fields', 'description'),
        required=('code', 'name', 'key_fields'),
        json_fields=('key_fields',),
    ),
    ObjectSpec(
        bo='lookup_sequence', table='lookup_sequences', seed_class='A',
        natural_key=('code',),
        allowed=('code', 'name', 'steps', 'description'),
        required=('code', 'name', 'steps'),
        json_fields=('steps',),
    ),
    ObjectSpec(
        bo='rate_type', table='rate_types', seed_class='A',
        natural_key=('code',),
        allowed=('code', 'name', 'rate_class', 'calc_type', 'rate_source',
                 'sign', 'rounding', 'numeric_field', 'display_scale',
                 'manual_allowed', 'mandatory', 'statistical', 'description',
                 'lookup_sequence', 'exclusion_group'),
        required=('code', 'name', 'rate_class'),
        defaults={'calc_type': 'percent', 'rate_source': 'rate_record',
                  'sign': '+', 'manual_allowed': False, 'mandatory': False,
                  'statistical': False},
        refs={'lookup_sequence': 'lookup_sequence',
              'exclusion_group': 'exclusion_group'},
    ),
    ObjectSpec(
        bo='exclusion_group', table='exclusion_groups', seed_class='A',
        natural_key=('code',),
        allowed=('code', 'name', 'members', 'resolution', 'description'),
        required=('code', 'name', 'members', 'resolution'),
        json_fields=('members',),
    ),
    ObjectSpec(
        bo='rate_table', table='rate_tables', seed_class='B',
        natural_key=('code',),
        allowed=('code', 'name', 'type', 'currency', 'owner_org_id', 'status',
                 'description'),
        required=('code', 'name', 'currency', 'status'),
    ),
    ObjectSpec(
        bo='calc_procedure', table='calc_procedures', seed_class='A',
        natural_key=('code',),
        allowed=('code', 'name', 'procedure_type', 'result_semantic', 'currency',
                 'subtotal_keys', 'description', 'steps'),
        required=('code', 'name'),
        defaults={'procedure_type': 'pricing', 'result_semantic': 'price',
                  'subtotal_keys': []},
        json_fields=('subtotal_keys',),
    ),
    ObjectSpec(
        bo='calc_procedure_step', table='calc_procedure_steps', seed_class='A',
        natural_key=('calc_procedure', 'seq'),
        allowed=('seq', 'element_type', 'rate_type', 'condition', 'params',
                 'rolling', 'base_step', 'subtotal_key', 'description'),
        required=('seq', 'element_type'),
        defaults={'rolling': False},
        json_fields=('params',),
        refs={'rate_type': 'rate_type'},
    ),
    ObjectSpec(
        bo='pricing_determination', table='pricing_determinations', seed_class='B',
        natural_key=('code',),
        allowed=('code', 'name', 'sales_org_id', 'order_type_id', 'rate_table',
                 'calc_procedure', 'lookup_sequence', 'currency', 'seq',
                 'valid_from', 'valid_to', 'status', 'description'),
        required=('code', 'name', 'calc_procedure', 'seq', 'valid_from', 'status'),
        refs={'rate_table': 'rate_table',
              'calc_procedure': 'calc_procedure',
              'lookup_sequence': 'lookup_sequence'},
    ),
    ObjectSpec(
        bo='allocation_rule', table='allocation_rules', seed_class='A',
        natural_key=('code',), empty_only=True,
        empty_reason='M8 未开工',
    ),
    ObjectSpec(
        bo='usage_group', table='usage_groups', seed_class='A',
        natural_key=('code',), empty_only=True,
        empty_reason='M8 未开工',
    ),
    ObjectSpec(
        bo='pricing_period', table='pricing_periods', seed_class='A',
        natural_key=('code',), empty_only=True,
        empty_reason='M8 未开工',
    ),
    ObjectSpec(
        bo='external_rate_source', table='external_rate_sources', seed_class='A',
        natural_key=('code',), empty_only=True,
        empty_reason='M8 未开工',
    ),
)

STEP_SPEC = next(s for s in OBJECT_SPECS if s.bo == 'calc_procedure_step')


@dataclass(frozen=True)
class PricingDeclaration:
    """pricing 域声明（校验通过后的结构化结果）。"""

    domain: str
    declared_at: str
    source: str
    records: Dict[str, Tuple[Dict[str, Any], ...]]
    steps: Tuple[Dict[str, Any], ...] = ()

    def rows(self, bo: str) -> Tuple[Dict[str, Any], ...]:
        return self.records.get(bo, ())

    def declared_bos(self) -> Tuple[str, ...]:
        return tuple(self.records)


# ─────────────────────────────────────────────────────────────────────────────
# 规范化与校验
# ─────────────────────────────────────────────────────────────────────────────

def _iso(value: Any) -> Any:
    """YAML 的 date/datetime → ISO 字符串；其余原样返回。"""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _is_iso_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _normalize_row(spec: ObjectSpec, raw: Dict[str, Any]) -> Dict[str, Any]:
    row: Dict[str, Any] = {}
    for key, value in spec.defaults.items():
        row[key] = list(value) if isinstance(value, list) else value
    for key, value in raw.items():
        row[key] = _iso(value)
    return row


def _operators() -> Optional[set]:
    """算子注册表；导入失败时返回 None（跳过该检查，不阻断声明解析）。"""
    try:
        from meta.core.calc_procedure_executor import registered_operators
        return set(registered_operators())
    except Exception:  # noqa: BLE001 - 校验降级，不影响生成
        return None


def _check_ref(where: str, value: Any, target: str,
               declared: Dict[Tuple[str, str], bool]) -> List[str]:
    if not isinstance(value, dict) or not value.get('code'):
        return ['%s 引用必须为 {bo, code}' % where]
    if value.get('bo') != target:
        return ['%s 的 bo 应为 %s（实际 %r）' % (where, target, value.get('bo'))]
    if (target, value['code']) not in declared:
        return ['%s 指向未声明的 %s.code=%s' % (where, target, value['code'])]
    return []


def _validate_row(spec: ObjectSpec, raw: Dict[str, Any],
                  operators: Optional[set]) -> Tuple[List[str], Dict[str, Any]]:
    problems: List[str] = []
    for key, value in raw.items():
        if spec.bo == 'calc_procedure' and key == 'steps':
            continue
        if key not in spec.allowed:
            problems.append('未知字段 %s' % key)
            continue
        if key == 'id':
            problems.append('禁止声明技术主键 id')
        elif (key.endswith('_id') and isinstance(value, int)
              and not isinstance(value, bool)):
            problems.append('%s 必须用 {bo, code} 引用（禁止数字主键）' % key)

    row = _normalize_row(spec, raw)
    if spec.bo == 'calc_procedure':
        row.pop('steps', None)

    for key in spec.required:
        value = row.get(key)
        if value in (None, '', []):
            problems.append('缺少必填字段 %s' % key)

    if spec.bo == 'factor_catalog':
        if row.get('is_price_relevant') is None:
            problems.append('is_price_relevant 不能为空')
    elif spec.bo == 'key_schema':
        fields = row.get('key_fields')
        if not isinstance(fields, list) or not fields or not all(
                isinstance(item, str) and item for item in fields):
            problems.append('key_fields 必须是非空字符串数组')
    elif spec.bo == 'lookup_sequence':
        steps = row.get('steps')
        if not isinstance(steps, list) or not steps:
            problems.append('steps 必须是非空数组')
        else:
            for idx, slot in enumerate(steps):
                if not isinstance(slot, dict) or not isinstance(slot.get('seq'), int):
                    problems.append('steps[%d] 必须含整数 seq' % idx)
    elif spec.bo == 'rate_type':
        if row.get('rate_class') not in RATE_CLASSES:
            problems.append('rate_class=%r 不在枚举内（F6: 本期无 cost）'
                            % row.get('rate_class'))
        if row.get('calc_type') not in CALC_TYPES:
            problems.append('calc_type=%r 不在枚举内' % row.get('calc_type'))
        if row.get('rate_source') not in RATE_SOURCES:
            problems.append('rate_source=%r 不在枚举内' % row.get('rate_source'))
        if row.get('sign') not in SIGNS:
            problems.append('sign 必须是 + 或 -')
        rounding = row.get('rounding')
        if rounding is not None and rounding not in ROUNDINGS:
            problems.append('rounding=%r 不在枚举内' % rounding)
    elif spec.bo == 'rate_table':
        if row.get('status') != 'approved':
            problems.append('status 必须为 approved（draft 会让取价返回 NO_RATE_TABLE）')
    elif spec.bo == 'calc_procedure':
        if not isinstance(row.get('subtotal_keys'), list):
            problems.append('subtotal_keys 必须是数组')
    elif spec.bo == 'calc_procedure_step':
        element = row.get('element_type')
        if operators is not None and element not in operators:
            problems.append('element_type=%r 未在算子注册表中' % element)
    elif spec.bo == 'pricing_determination':
        if row.get('status') != 'active':
            problems.append('status 必须为 active')
        valid_from = row.get('valid_from')
        valid_to = row.get('valid_to')
        if not _is_iso_date(valid_from):
            problems.append('valid_from 必填且为 ISO 日期')
        if valid_to is not None and not _is_iso_date(valid_to):
            problems.append('valid_to 必须是 ISO 日期')
        if _is_iso_date(valid_from) and _is_iso_date(valid_to) and valid_to < valid_from:
            problems.append('valid_to 不能早于 valid_from')
    return problems, row


def validate(data: Dict[str, Any], specs: Sequence[ObjectSpec] = OBJECT_SPECS,
             operators: Optional[set] = None) -> None:
    """校验 pricing.yaml；任何问题聚合后一次抛出 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError('pricing 声明必须是 mapping')
    operators = _operators() if operators is None else operators
    problems: List[str] = []

    if data.get('domain') != DOMAIN:
        problems.append("domain 必须为 'pricing'")
    if not _is_iso_date(_iso(data.get('declared_at'))):
        problems.append('declared_at 必填且为 ISO 日期')

    records = data.get('records')
    if not isinstance(records, dict):
        problems.append('records 必须是 mapping')
        records = {}

    known = {spec.bo for spec in specs}
    for bo in records:
        if bo == 'rate_record':
            problems.append('rate_record 属业务数据（C 类）：只做引用完整性，禁止声明')
        elif bo in RESULT_OBJECTS:
            problems.append('%s 属运行时结果（D 类）：禁止声明' % bo)
        elif bo == 'calc_procedure_step':
            problems.append('calc_procedure_step 必须内嵌在 calc_procedure.steps 中')
        elif bo not in known:
            problems.append('未知对象 %s' % bo)

    for spec in specs:
        rows = records.get(spec.bo)
        if rows is None:
            continue
        if not isinstance(rows, list):
            problems.append('%s 必须是列表' % spec.bo)
            continue
        if spec.empty_only and rows:
            problems.append('%s 本期显式空（%s），禁止声明记录'
                            % (spec.bo, spec.empty_reason))
            continue
        seen = set()
        for idx, raw in enumerate(rows):
            where = '%s[%d]' % (spec.bo, idx)
            if not isinstance(raw, dict):
                problems.append('%s 必须是 mapping' % where)
                continue
            row_problems, row = _validate_row(spec, raw, operators)
            problems += ['%s: %s' % (where, p) for p in row_problems]
            key = tuple(row.get(name) for name in spec.natural_key)
            if all(value is not None for value in key):
                if key in seen:
                    problems.append('%s: 自然键重复 %s' % (where, key))
                seen.add(key)
            if spec.bo == 'calc_procedure':
                steps = raw.get('steps') or []
                if not isinstance(steps, list):
                    problems.append('%s: steps 必须是列表' % where)
                    continue
                for sidx, step in enumerate(steps):
                    swhere = '%s.steps[%d]' % (where, sidx)
                    if not isinstance(step, dict):
                        problems.append('%s: 必须是 mapping' % swhere)
                        continue
                    step_problems, _ = _validate_row(STEP_SPEC, step, operators)
                    problems += ['%s: %s' % (swhere, p) for p in step_problems]

    declared = {
        (spec.bo, row['code'])
        for spec in specs
        for row in records.get(spec.bo) or ()
        if isinstance(row, dict) and row.get('code')
    }
    for spec in specs:
        for idx, raw in enumerate(records.get(spec.bo) or ()):
            if not isinstance(raw, dict):
                continue
            for alias, target in spec.refs.items():
                value = raw.get(alias)
                if value is not None:
                    problems += _check_ref(
                        '%s[%d].%s' % (spec.bo, idx, alias), value, target, declared)
            if spec.bo == 'lookup_sequence':
                for sidx, slot in enumerate(raw.get('steps') or ()):
                    if not isinstance(slot, dict):
                        continue
                    problems += _check_ref(
                        'lookup_sequence[%d].steps[%d].key_schema' % (idx, sidx),
                        slot.get('key_schema'), 'key_schema', declared)
            if spec.bo == 'calc_procedure':
                for sidx, step in enumerate(raw.get('steps') or ()):
                    if not isinstance(step, dict) or step.get('rate_type') is None:
                        continue
                    problems += _check_ref(
                        'calc_procedure[%d].steps[%d].rate_type' % (idx, sidx),
                        step['rate_type'], 'rate_type', declared)

    if problems:
        raise ValueError('pricing 声明校验失败:\n- ' + '\n- '.join(problems))


# ─────────────────────────────────────────────────────────────────────────────
# 加载
# ─────────────────────────────────────────────────────────────────────────────

def load_declaration(path: Optional[Path] = None) -> PricingDeclaration:
    """读取并校验 pricing.yaml，返回结构化声明。"""
    source = Path(path) if path else DECLARATION_PATH
    data = yaml.safe_load(source.read_text(encoding='utf-8')) or {}
    validate(data)

    records: Dict[str, Tuple[Dict[str, Any], ...]] = {}
    for spec in OBJECT_SPECS:
        raw_rows = (data.get('records') or {}).get(spec.bo)
        if raw_rows is None:
            continue
        rows = []
        for raw in raw_rows:
            row = _normalize_row(spec, raw)
            if spec.bo == 'calc_procedure':
                row.pop('steps', None)
            rows.append(row)
        records[spec.bo] = tuple(rows)

    steps: List[Dict[str, Any]] = []
    for raw in (data.get('records') or {}).get('calc_procedure') or ():
        for step in raw.get('steps') or ():
            item = _normalize_row(STEP_SPEC, step)
            item['calc_procedure'] = raw['code']
            steps.append(item)

    return PricingDeclaration(
        domain=DOMAIN,
        declared_at=_iso(data['declared_at']),
        source=str(source),
        records=records,
        steps=tuple(steps),
    )


# ─────────────────────────────────────────────────────────────────────────────
# 只读 check
# ─────────────────────────────────────────────────────────────────────────────

def _table_exists(handle, table: str) -> bool:
    return handle.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _tenant_template_scope(handle, table: str, sql: str, params: Sequence[Any] = ()):
    """配置面模板种子查询固定只读模板租户（表无 tenant_id 列时降级不加谓词）。"""
    if not has_tenant_column(handle, table) or 'tenant_id' in sql:
        return sql, list(params)
    connector = ' AND ' if ' WHERE ' in sql else ' WHERE '
    return ('%s%stenant_id = %d' % (sql, connector, TEMPLATE_TENANT_ID),
            list(params))


def _lookup_id(handle, table: str, code: str):
    sql, params = _tenant_template_scope(handle, table, 'SELECT id FROM %s WHERE code=?' % table,
                                  (code,))
    row = handle.execute(sql, params).fetchone()
    return row[0] if row else None


def _fetch_declared(handle, spec: ObjectSpec, row: Dict[str, Any]):
    columns = [spec.column(name) for name in row]
    where = ' AND '.join('%s=?' % name for name in spec.natural_key)
    values = [row[name] for name in spec.natural_key]
    sql, params = _tenant_template_scope(
        handle, spec.table,
        'SELECT %s FROM %s WHERE %s' % (', '.join(columns), spec.table, where),
        values)
    db = handle.execute(sql, params).fetchone()
    return dict(zip(columns, db)) if db else None


def _expected_value(handle, spec: ObjectSpec, name: str, value: Any):
    if value is None:
        return None
    if name in spec.refs:
        return _lookup_id(handle, TABLE_BY_OBJECT[spec.refs[name]], value['code'])
    if name == 'steps' and spec.bo == 'lookup_sequence':
        slots = []
        for slot in value:
            slot = dict(slot)
            ref = slot.pop('key_schema', None)
            if ref:
                slot['key_schema_id'] = _lookup_id(handle, 'key_schemas', ref['code'])
            slots.append(slot)
        return slots
    if isinstance(value, bool):
        return int(value)
    return value


def _drift_issues(handle, spec: ObjectSpec, row: Dict[str, Any],
                  db_row: Dict[str, Any]) -> List[Any]:
    issues: List[Any] = []
    for name, value in row.items():
        column = spec.column(name)
        if column not in db_row:
            continue
        expected = _expected_value(handle, spec, name, value)
        actual = db_row[column]
        if name in spec.json_fields:
            try:
                actual = json.loads(actual) if actual is not None else None
            except (TypeError, ValueError):
                pass
        if expected != actual:
            issues.append(_issue(
                WARN, spec.bo, 'record.%s.%s' % (row.get('code') or row.get('field_id'), name),
                '字段漂移：声明=%r 库=%r' % (expected, actual),
                '确认以哪边为准后同步（生成器不回写已存在行）'))
    return issues


def check_rate_record_references(handle) -> List[Any]:
    """rate_record 仅做引用完整性：keys.item_id 必须存在于 items。"""
    if not (_table_exists(handle, 'rate_records') and _table_exists(handle, 'items')):
        return []
    issues: List[Any] = []
    sql, params = _tenant_template_scope(handle, 'rate_records',
                                  'SELECT code, keys FROM rate_records')
    for code, raw_keys in handle.execute(sql, params).fetchall():
        try:
            keys = json.loads(raw_keys or '{}')
        except (TypeError, ValueError):
            continue
        if not isinstance(keys, dict):
            continue
        item_id = keys.get('item_id')
        if item_id is None:
            continue
        item_sql, item_params = _tenant_template_scope(
            handle, 'items', 'SELECT 1 FROM items WHERE id=?', (item_id,))
        if handle.execute(item_sql, item_params).fetchone() is None:
            issues.append(_issue(
                ERROR, 'rate_record', 'keys.%s' % code,
                '引用物料 %s 不存在' % item_id,
                '补物料主数据，或删除该费率记录'))
    return issues


def check_pricing(handle, decl: Optional[PricingDeclaration] = None) -> List[Any]:
    """声明 vs 库只读比对；返回 bo_completeness.Issue 列表。"""
    decl = decl or load_declaration()
    issues: List[Any] = []

    for spec in OBJECT_SPECS:
        rows = decl.records.get(spec.bo) or ()
        if not rows:
            continue
        if not _table_exists(handle, spec.table):
            issues.append(_issue(
                ERROR, spec.bo, 'table', '表 %s 不存在' % spec.table,
                '先执行 DDL 迁移补齐平台基础表'))
            continue
        for row in rows:
            db_row = _fetch_declared(handle, spec, row)
            label = '/'.join(str(row.get(name)) for name in spec.natural_key)
            if db_row is None:
                issues.append(_issue(
                    ERROR, spec.bo, 'record.%s' % label,
                    'YAML 已声明但库中缺少该记录',
                    '执行 --emit-migration 生成迁移'))
                continue
            issues += _drift_issues(handle, spec, row, db_row)

    for step in decl.steps:
        procedure_id = _lookup_id(handle, 'calc_procedures', step['calc_procedure'])
        where = '%s/seq=%s' % (step['calc_procedure'], step['seq'])
        if procedure_id is None:
            # 父过程缺失已由 calc_procedure 记录检查报错，这里不重复
            continue
        step_sql, step_params = _tenant_template_scope(
            handle, 'calc_procedure_steps',
            'SELECT element_type, rate_type_id, params, rolling FROM '
            'calc_procedure_steps WHERE calc_procedure_id=? AND seq=?',
            (procedure_id, step['seq']))
        found = handle.execute(step_sql, step_params).fetchone()
        if found is None:
            issues.append(_issue(
                ERROR, 'calc_procedure_step', 'record.%s' % where,
                'YAML 已声明但库中缺少该步骤',
                '执行 --emit-migration 生成迁移'))
            continue
        element, rate_type_id, raw_params, rolling = found
        if element != step.get('element_type'):
            issues.append(_issue(
                WARN, 'calc_procedure_step', 'record.%s.element_type' % where,
                '字段漂移：声明=%r 库=%r' % (step.get('element_type'), element), ''))
        expected_rate = (_lookup_id(handle, 'rate_types', step['rate_type']['code'])
                         if step.get('rate_type') else None)
        if expected_rate != rate_type_id:
            issues.append(_issue(
                WARN, 'calc_procedure_step', 'record.%s.rate_type_id' % where,
                '字段漂移：声明=%r 库=%r' % (expected_rate, rate_type_id), ''))
        try:
            actual_params = json.loads(raw_params) if raw_params else None
        except (TypeError, ValueError):
            actual_params = raw_params
        if (step.get('params') or None) != actual_params:
            issues.append(_issue(
                WARN, 'calc_procedure_step', 'record.%s.params' % where,
                '字段漂移：声明=%r 库=%r' % (step.get('params'), actual_params), ''))
        if int(step.get('rolling') or 0) != int(rolling or 0):
            issues.append(_issue(
                WARN, 'calc_procedure_step', 'record.%s.rolling' % where,
                '字段漂移：声明=%r 库=%r' % (step.get('rolling'), rolling), ''))

    issues += check_rate_record_references(handle)
    return issues


# ─────────────────────────────────────────────────────────────────────────────
# P0 只读清点
# ─────────────────────────────────────────────────────────────────────────────

def inventory(handle=None,
              decl: Optional[PricingDeclaration] = None) -> List[Dict[str, Any]]:
    """19 对象分层清点：声明条数 / 库中行数 / 表是否存在。"""
    decl = decl or load_declaration()
    close = False
    if handle is None:
        path = Path(get_meta_db_path())
        if path.exists():
            handle = sqlite3.connect(str(path))
            close = True
    try:
        rows: List[Dict[str, Any]] = []
        for spec in OBJECT_SPECS + (
                ObjectSpec('rate_record', 'rate_records', 'C', ('code',)),) + tuple(
                ObjectSpec(bo, TABLE_BY_OBJECT[bo], 'D', ('id',))
                for bo in RESULT_OBJECTS):
            declared: Optional[int]
            if spec.bo == 'calc_procedure_step':
                declared = len(decl.steps) if 'calc_procedure' in decl.records else None
            elif spec.bo in decl.records:
                declared = len(decl.records[spec.bo])
            else:
                declared = None
            exists = bool(handle is not None and _table_exists(handle, spec.table))
            db_rows = None
            if exists:
                count_sql, count_params = _tenant_template_scope(
                    handle, spec.table, 'SELECT COUNT(*) FROM %s' % spec.table)
                db_rows = handle.execute(count_sql, count_params).fetchone()[0]
            rows.append({
                'bo': spec.bo,
                'layer': LAYER_BY_OBJECT[spec.bo],
                'seed_class': spec.seed_class,
                'table': spec.table,
                'declared': declared,
                'table_exists': exists,
                'db_rows': db_rows,
            })
        return rows
    finally:
        if close and handle is not None:
            handle.close()


# ─────────────────────────────────────────────────────────────────────────────
# P2 生成迁移（create-only）
# ─────────────────────────────────────────────────────────────────────────────

_BODY = r'''
# tenant_id: 生成物只写模板租户（TEMPLATE_TENANT_ID=1）；查重/插值/引用均按模板租户限定，
# 客户租户同码定义不阻塞模板缺省补回，也不被改写。
def _table_exists(conn, table):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _exists(conn, table, key, row):
    where = ' AND '.join('%s=?' % name for name in key)
    sql = 'SELECT 1 FROM %s WHERE %s AND tenant_id = 1' % (table, where)
    return conn.execute(sql, [row[name] for name in key]).fetchone() is not None


def _ref_id(conn, table, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE code=? AND tenant_id = 1' % table,
        (code,)).fetchone()
    if row is None:
        raise LookupError('引用未找到: %s.code=%s' % (table, code))
    return row[0]


def _json_value(conn, bo, column, value):
    if bo == 'lookup_sequence' and column == 'steps':
        slots = []
        for slot in value:
            slot = dict(slot)
            ref = slot.pop('key_schema', None)
            if ref:
                slot['key_schema_id'] = _ref_id(conn, 'key_schemas', ref['code'])
            slots.append(slot)
        return slots
    return value


def _value(conn, spec, column, value):
    if value is None:
        return None
    if column in spec['refs']:
        return _ref_id(conn, spec['refs'][column], value)
    if column in spec['json']:
        return json.dumps(
            _json_value(conn, spec['bo'], column, value), ensure_ascii=False)
    if isinstance(value, bool):
        return 1 if value else 0
    return value


STEP_COLUMNS = (
    'calc_procedure_id', 'seq', 'element_type', 'rate_type_id', 'condition',
    'params', 'rolling', 'base_step', 'subtotal_key', 'description',
)


def _step_exists(conn, procedure_id, seq):
    return conn.execute(
        'SELECT 1 FROM calc_procedure_steps '
        'WHERE calc_procedure_id=? AND seq=? AND tenant_id = 1',
        (procedure_id, seq)).fetchone() is not None


def migrate(db_path, skip_backup=False):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[pricing-seed] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for spec in OBJECTS:
            if not _table_exists(conn, spec['table']):
                print('[pricing-seed] 缺少表 %s，终止' % spec['table'])
                return False
            for row in spec['rows']:
                label = [row[name] for name in spec['key']]
                if _exists(conn, spec['table'], spec['key'], row):
                    print('  SKIP %s %s' % (spec['bo'], label))
                    continue
                columns = [name for name in spec['columns'] if name in row]
                values = [_value(conn, spec, name, row[name]) for name in columns]
                sql = (
                    'INSERT INTO %s (%s, tenant_id, created_at, updated_at) '
                    "VALUES (%s, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    % (spec['table'], ', '.join(columns),
                       ', '.join('?' for _ in columns)))
                conn.execute(sql, values)
                print('  + INSERT %s %s' % (spec['bo'], label))

        for step in STEPS:
            procedure_id = _ref_id(conn, 'calc_procedures', step['calc_procedure'])
            if _step_exists(conn, procedure_id, step['seq']):
                print('  SKIP calc_procedure_step %s/seq=%s'
                      % (step['calc_procedure'], step['seq']))
                continue
            values = {
                'calc_procedure_id': procedure_id,
                'seq': step['seq'],
                'element_type': step['element_type'],
                'rate_type_id': (_ref_id(conn, 'rate_types', step['rate_type'])
                                 if step.get('rate_type') else None),
                'condition': step.get('condition'),
                'params': (json.dumps(step['params'], ensure_ascii=False)
                           if step.get('params') is not None else None),
                'rolling': 1 if step.get('rolling') else 0,
                'base_step': step.get('base_step'),
                'subtotal_key': step.get('subtotal_key'),
                'description': step.get('description'),
            }
            sql = (
                'INSERT INTO calc_procedure_steps '
                '(%s, tenant_id, created_at, updated_at) '
                "VALUES (%s, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                % (', '.join(STEP_COLUMNS),
                   ', '.join('?' for _ in STEP_COLUMNS)))
            conn.execute(sql, [values[name] for name in STEP_COLUMNS])
            print('  + INSERT calc_procedure_step %s/seq=%s'
                  % (step['calc_procedure'], step['seq']))

        conn.commit()
        print('[pricing-seed] 完成（声明日期 %s）' % DECLARED_AT)
        return True
    except Exception as error:
        conn.rollback()
        print('[pricing-seed] 失败: %s' % error)
        return False
    finally:
        conn.close()
'''


def render_migration(decl: PricingDeclaration) -> str:
    """生成 create-only 迁移源码（引用在生成期转成 `{bo, code}` → code）。"""
    objects: List[Dict[str, Any]] = []
    for spec in OBJECT_SPECS:
        rows = decl.records.get(spec.bo) or ()
        if not rows:
            continue
        refs = {spec.column(alias): TABLE_BY_OBJECT[target]
                for alias, target in spec.refs.items()}
        columns = sorted(
            spec.column(name) for name in spec.allowed
            if not (spec.bo == 'calc_procedure' and name == 'steps'))
        converted = []
        for row in rows:
            out: Dict[str, Any] = {}
            for name, value in row.items():
                if name in spec.refs:
                    out[spec.column(name)] = value['code'] if value else None
                else:
                    out[name] = value
            converted.append(out)
        objects.append({
            'bo': spec.bo,
            'table': spec.table,
            'key': list(spec.natural_key),
            'columns': columns,
            'refs': refs,
            'json': list(spec.json_fields),
            'rows': converted,
        })

    steps = []
    for step in decl.steps:
        item = {name: value for name, value in step.items()
                if name != 'rate_type'}
        item['rate_type'] = (step['rate_type']['code']
                             if step.get('rate_type') else None)
        steps.append(item)

    empty = sorted(bo for bo, rows in decl.records.items() if not rows)
    header = (
        '# -*- coding: utf-8 -*-\n'
        '"""[generated] pricing 域种子（来源: meta/seeds/pricing.yaml）\n\n'
        '由 meta/core/pricing_seed.py 生成，请勿手工编辑。\n'
        '语义: create-only；按自然键先查后插，整包可重复执行。\n'
        '声明日期: %s（日期唯一来源，生成物不使用运行时日期）\n'
        '"""\n'
        'import json\n'
        'import sqlite3\n'
        'from pathlib import Path\n\n'
        'DECLARED_AT = %r\n\n' % (decl.declared_at, decl.declared_at)
    )
    dump = lambda value: pprint.pformat(value, width=100, sort_dicts=False)
    return ''.join([
        header,
        'OBJECTS = ', dump(objects), '\n\n',
        'STEPS = ', dump(steps), '\n\n',
        'EMPTY = ', dump(tuple(empty)), '\n\n',
        _BODY,
    ])


def emit(out_path: Optional[str] = None,
         decl: Optional[PricingDeclaration] = None) -> str:
    """生成并（可选）落盘；返回源码文本。"""
    source = render_migration(decl or load_declaration())
    if out_path:
        Path(out_path).write_text(source, encoding='utf-8')
    return source


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────

def _open_db(path: Optional[str]):
    db_path = Path(path) if path else Path(get_meta_db_path())
    if not db_path.exists():
        raise FileNotFoundError('平台库不存在: %s' % db_path)
    return sqlite3.connect(str(db_path))


def _cli_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='pricing 域种子声明/清点/生成')
    parser.add_argument('--domain', default=DOMAIN, help='仅支持 pricing')
    parser.add_argument('--check', action='store_true', help='只读比对声明与库')
    parser.add_argument('--inventory', action='store_true', help='19 对象分层清点')
    parser.add_argument('--emit-migration', action='store_true',
                        help='生成 create-only 迁移草稿')
    parser.add_argument('--apply', action='store_true',
                        help='直接对 --db 指定的本地/测试库执行（生产禁用）')
    parser.add_argument('--out', default=None, help='生成物输出路径（缺省打印）')
    parser.add_argument('--db', default=None, help='数据库路径（缺省用平台库）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args(argv)

    if args.domain != DOMAIN:
        print('! 仅支持 --domain pricing')
        return 2

    try:
        decl = load_declaration()
    except (OSError, ValueError) as error:
        print('! {0}'.format(error))
        return 2

    if args.inventory:
        handle = None
        try:
            try:
                handle = _open_db(args.db)
            except FileNotFoundError:
                pass
            rows = inventory(handle=handle, decl=decl)
        finally:
            if handle is not None:
                handle.close()
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print('%-26s %-8s %-4s %-6s %-8s %s'
                  % ('BO', 'LAYER', 'CLS', 'DECL', 'DB_ROWS', 'TABLE'))
            for item in rows:
                print('%-26s %-8s %-4s %-6s %-8s %s'
                      % (item['bo'], item['layer'], item['seed_class'],
                         '-' if item['declared'] is None else item['declared'],
                         '-' if item['db_rows'] is None else item['db_rows'],
                         item['table']))
        return 0

    if args.emit_migration:
        source = emit(None if not args.out else args.out, decl=decl)
        if not args.out:
            print(source)
        else:
            print('已生成: {0}'.format(args.out))
        return 0

    if args.apply:
        namespace: Dict[str, Any] = {}
        exec(compile(render_migration(decl), '<pricing-seed>', 'exec'), namespace)
        try:
            handle = _open_db(args.db)
            handle.close()
        except FileNotFoundError as error:
            print('! {0}'.format(error))
            return 2
        return 0 if namespace['migrate'](args.db) else 1

    if args.check:
        try:
            handle = _open_db(args.db)
        except FileNotFoundError as error:
            print('! {0}'.format(error))
            return 2
        try:
            issues = check_pricing(handle, decl)
        finally:
            handle.close()
        errors = [i for i in issues if i.level == ERROR]
        warnings = [i for i in issues if i.level == WARN]
        if args.json:
            print(json.dumps({
                'summary': {'error': len(errors), 'warn': len(warnings)},
                'declaration': {'domain': decl.domain,
                                'declared_at': decl.declared_at,
                                'source': decl.source},
                'issues': [
                    {'level': i.level, 'bo': i.bo, 'item': i.item,
                     'message': i.message, 'fix_hint': i.fix_hint}
                    for i in issues
                ],
            }, ensure_ascii=False, indent=2))
        else:
            if issues:
                print(format_issues(issues))
                print()
            print('=== 汇总 ===')
            print('  ERROR: {0}'.format(len(errors)))
            print('  WARN:  {0}'.format(len(warnings)))
        return 1 if errors else 0

    parser.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(_cli_main())
