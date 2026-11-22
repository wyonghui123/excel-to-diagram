# -*- coding: utf-8 -*-
"""出站统一校验（MDM-P1 / FR-5）。

契约（spec-master-data-governance-2026-11-22 §4.5 / AC-MDM-15）：

- **一份声明**：复用 ``meta/quality/rules/*.yaml`` 中 ``severity=error`` 的 DQ 规则
  + schema 必填声明；不新建规则库。
- **只读**：只发 ``SELECT`` / ``ds.find`` / ``ds.query``，不改业务表、不改水位。
- **无绕过入口**：函数签名不含 ``force/skip/bypass`` 参数。
- 校验结论 fail-closed；基础设施异常（规则加载失败 / 元数据缺失 / 表不存在 /
  记录查不到）fail-open，避免阻断存量非 MDM 事件与旧库。

``disputed`` 结论落在异常事件 payload（``business_state='disputed'``），
与 ``collab_receiver._write_exception`` 同口径；不新增表 / 列 / 迁移。

聚合类规则（``not_null_rate``）面向整表，单记录不适用，直接跳过。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.core.event_names import MDM_OUTBOUND_VALIDATION_FAILED

logger = logging.getLogger(__name__)

#: 平台异常事件不再校验（否则会针对同一不合格对象无限写证据事件）
EXEMPT_EVENT_TYPES = frozenset({
    'collab.inbound_exception',
    MDM_OUTBOUND_VALIDATION_FAILED,
})

#: 规则文件签名的进程内缓存（dispatch 逐事件调用，避免每次重读 YAML）
_RULES_CACHE: Dict[str, Any] = {'signature': None, 'rules': []}


@dataclass
class OutboundViolation:
    """一条出站校验违规。"""

    source: str      # 'dq' | 'schema'
    rule_id: str     # DQ 规则 id；schema 违约为空串
    field: str       # 字段 id（不是 db_column）
    message: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            'source': self.source,
            'rule_id': self.rule_id,
            'field': self.field,
            'message': self.message,
        }


@dataclass
class OutboundValidationResult:
    """出站校验结论。"""

    ok: bool = True
    violations: List[OutboundViolation] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            'ok': self.ok,
            'violations': [item.as_dict() for item in self.violations],
        }


def validate_outbound(ds, event: Dict[str, Any], *, rules=None,
                      registry_get=None) -> OutboundValidationResult:
    """对事件对应的业务记录做只读出站校验。

    Args:
        ds: 数据源（只读使用）。
        event: ``change_events`` 行（normalize 后）。
        rules: 显式注入的 ``DqRule`` 列表（测试用）；``None`` 时加载同一批 YAML。
        registry_get: 元数据解析函数（默认 ``meta.get_meta_object``）。

    Returns:
        ``OutboundValidationResult``；基础设施异常一律返回 ``ok=True``。
    """
    event = event or {}
    if str(event.get('event_type') or '') in EXEMPT_EVENT_TYPES:
        return OutboundValidationResult()

    object_type = str(event.get('object_type') or '')
    object_id = event.get('object_id')
    if not object_type or object_id in (None, ''):
        return OutboundValidationResult()

    resolver = registry_get or _registry_get
    try:
        meta_obj = resolver(object_type)
    except Exception as exc:  # noqa: BLE001 - 元数据失败 fail-open
        logger.warning('[outbound_validation] 元数据解析失败 object=%s: %s',
                       object_type, exc)
        return OutboundValidationResult()
    if meta_obj is None:
        return OutboundValidationResult()

    table = getattr(meta_obj, 'table_name', '') or ''
    if not table:
        return OutboundValidationResult()

    record = _fetch_record(ds, table, object_id, event.get('uid'))
    if record is None:
        return OutboundValidationResult()

    try:
        all_rules = rules if rules is not None else _load_error_rules()
    except Exception as exc:  # noqa: BLE001 - 规则加载失败 fail-open
        logger.warning('[outbound_validation] DQ 规则加载失败，放行: %s', exc)
        return OutboundValidationResult()

    selected = [
        rule for rule in all_rules
        if getattr(rule, 'severity', '') == 'error'
        and getattr(rule, 'object', '') == object_type
    ]

    violations: List[OutboundViolation] = []
    for rule in selected:
        try:
            message = _evaluate_rule(rule, record, meta_obj, ds, resolver)
        except Exception as exc:  # noqa: BLE001 - 单条规则失败不阻断整体
            logger.warning('[outbound_validation] 规则求值失败 rule=%s: %s',
                           getattr(rule, 'id', ''), exc)
            continue
        if message:
            violations.append(OutboundViolation(
                source='dq',
                rule_id=getattr(rule, 'id', ''),
                field=getattr(rule, 'field', ''),
                message=message,
            ))

    violations.extend(_schema_required_violations(meta_obj, record))
    return OutboundValidationResult(ok=not violations, violations=violations)


# ─── 规则与记录加载 ─────────────────────────────────────────────────────

def _registry_get(object_type: str):
    from meta import get_meta_object
    return get_meta_object(object_type)


def _load_error_rules():
    """加载同一批 DQ 声明；按文件签名缓存。"""
    from meta.core import data_quality

    directory = Path(data_quality.RULES_DIR)
    signature = _rules_signature(directory)
    if _RULES_CACHE['signature'] != signature:
        _RULES_CACHE['rules'] = data_quality.load_rules(rules_dir=directory)
        _RULES_CACHE['signature'] = signature
    return _RULES_CACHE['rules']


def _rules_signature(directory: Path):
    if not directory.is_dir():
        return None
    return tuple(
        (path.name, path.stat().st_mtime_ns, path.stat().st_size)
        for path in sorted(directory.glob('*.yaml'))
    )


def _fetch_record(ds, table: str, object_id: Any,
                  uid: Any) -> Optional[Dict[str, Any]]:
    try:
        rows = ds.find(table, filters={'id': object_id}, limit=1) or []
    except Exception:  # noqa: BLE001 - 表不存在 / 旧库 fail-open
        rows = []
    if not rows and uid:
        try:
            rows = ds.find(table, filters={'uid': uid}, limit=1) or []
        except Exception:  # noqa: BLE001
            rows = []
    if not rows:
        return None
    return dict(rows[0])


# ─── 单记录检查器（闭集，与 data_quality 同语义）────────────────────────

def _evaluate_rule(rule, record: Dict[str, Any], meta_obj, ds,
                   resolver) -> Optional[str]:
    check = getattr(rule, 'check', '')
    column = getattr(rule, 'db_column', '') or ''
    value = record.get(column)

    if check == 'required':
        return '必填字段为空' if _is_empty(value) else None

    if check == 'not_null_rate':
        # 整表聚合规则，单记录不适用
        return None

    if check == 'unique':
        return _check_unique(rule, record, meta_obj, ds)

    if check == 'regex':
        if _is_empty(value):
            return None
        pattern = (rule.params or {}).get('pattern')
        if re.fullmatch(str(pattern), str(value)) is None:
            return '取值不符合格式 {0}'.format(pattern)
        return None

    if check == 'range':
        return _check_range(rule, value)

    if check == 'enum_membership':
        return _check_enum(rule, value, meta_obj, ds)

    if check == 'referential_exists':
        return _check_referential(rule, value, resolver, ds)

    if check == 'xref_snapshot_mismatch':
        return _check_xref_snapshot(rule, record, meta_obj, resolver, ds)

    return None


def _check_unique(rule, record: Dict[str, Any], meta_obj,
                  ds) -> Optional[str]:
    column = rule.db_column
    value = record.get(column)
    if _is_empty(value):
        return None

    conditions = ['{0} = ?'.format(column)]
    params: List[Any] = [value]
    for field_id in (rule.params or {}).get('group') or []:
        _field_obj, group_column = _require_column(meta_obj, field_id, rule.id)
        group_value = record.get(group_column)
        conditions.append(
            '({0} = ? OR ({0} IS NULL AND ? IS NULL))'.format(group_column))
        params.extend([group_value, group_value])

    row_id = record.get('id')
    if row_id is not None:
        conditions.append('id <> ?')
        params.append(row_id)

    sql = 'SELECT COUNT(*) AS n FROM {table} WHERE {cond}'.format(
        table=_table(meta_obj), cond=' AND '.join(conditions))
    if _scalar(ds, sql, params):
        return '取值重复: {0}'.format(value)
    return None


def _check_range(rule, value) -> Optional[str]:
    if _is_empty(value) or not _is_number(value):
        if _is_empty(value):
            return None
        return '取值不是数值: {0}'.format(value)

    number = float(value)
    params = rule.params or {}
    if 'min' in params:
        limit = float(params['min'])
        if (number <= limit) if params.get('exclusive_min') else (number < limit):
            return '取值小于下限 {0}'.format(params['min'])
    if 'max' in params:
        limit = float(params['max'])
        if (number >= limit) if params.get('exclusive_max') else (number > limit):
            return '取值大于上限 {0}'.format(params['max'])
    return None


def _check_enum(rule, value, meta_obj, ds) -> Optional[str]:
    if _is_empty(value):
        return None
    from meta.core.enum_resolver import get_enum_map

    meta_field = _meta_field(meta_obj, rule.field)
    if meta_field is None:
        return None
    enum_map = get_enum_map(meta_field, ds)
    if not enum_map:
        return None
    allowed = {str(item) for item in enum_map}
    if str(value) not in allowed:
        return '取值不在枚举值域: {0}'.format(value)
    return None


def _check_referential(rule, value, resolver, ds) -> Optional[str]:
    if _is_empty(value):
        return None
    target_meta = resolver((rule.params or {}).get('target_object'))
    if target_meta is None:
        return None
    _field_obj, target_column = _require_column(
        target_meta, (rule.params or {}).get('target_field'), rule.id)
    sql = 'SELECT COUNT(*) AS n FROM {table} WHERE {column} = ?'.format(
        table=_table(target_meta), column=target_column)
    if not _scalar(ds, sql, [value]):
        return '引用不存在: {0}'.format(value)
    return None


def _check_xref_snapshot(rule, record: Dict[str, Any], meta_obj, resolver,
                         ds) -> Optional[str]:
    params = rule.params or {}
    snapshot = record.get(rule.db_column)
    if _is_empty(snapshot):
        return None

    _field_obj, item_column = _require_column(meta_obj, params.get('item_field'), rule.id)
    item_value = record.get(item_column)
    if _is_empty(item_value):
        return None

    target_meta = resolver(params.get('target_object'))
    if target_meta is None:
        return None
    _field_obj, target_item_column = _require_column(
        target_meta, params.get('item_field'), rule.id)
    _field_obj, target_value_column = _require_column(
        target_meta, params.get('target_field'), rule.id)
    partner_field = params.get('partner_type_field') or 'partner_type'
    _field_obj, partner_column = _require_column(target_meta, partner_field, rule.id)

    exempt = params.get('exempt')
    if exempt:
        _field_obj, exempt_column = _require_column(meta_obj, exempt.get('field'), rule.id)
        if str(record.get(exempt_column)) in {str(v) for v in exempt.get('values') or []}:
            return None

    sql = (
        'SELECT COUNT(*) AS n FROM {table} s WHERE s.id = ? '
        'AND NOT EXISTS (SELECT 1 FROM {target} x '
        'WHERE x.{target_item} = ? AND x.{partner} = ? AND x.{target_value} = ?)'
    ).format(
        table=_table(meta_obj), target=_table(target_meta),
        target_item=target_item_column, partner=partner_column,
        target_value=target_value_column,
    )
    values = [record.get('id'), item_value, params.get('partner_type'), snapshot]
    if _scalar(ds, sql, values):
        return '快照与当前对照不一致: {0}'.format(snapshot)
    return None


# ─── schema 必填 ───────────────────────────────────────────────────────

def _schema_required_violations(meta_obj,
                                record: Dict[str, Any]) -> List[OutboundViolation]:
    violations: List[OutboundViolation] = []
    for meta_field in getattr(meta_obj, 'fields', None) or []:
        if not getattr(meta_field, 'required', False):
            continue
        if getattr(meta_field, 'computed', False):
            continue
        if getattr(meta_field, 'default', None) not in (None, ''):
            continue
        column = getattr(meta_field, 'db_column', '') or ''
        if not column:
            continue
        if _is_empty(record.get(column)):
            violations.append(OutboundViolation(
                source='schema',
                rule_id='',
                field=str(getattr(meta_field, 'id', '')),
                message='必填字段为空: {0}'.format(
                    getattr(meta_field, 'name', '')
                    or getattr(meta_field, 'id', '')),
            ))
    return violations


# ─── 小工具 ─────────────────────────────────────────────────────────────

def _meta_field(meta_obj, field_id):
    for meta_field in getattr(meta_obj, 'fields', None) or []:
        if getattr(meta_field, 'id', None) == field_id:
            return meta_field
    return None


def _require_column(meta_obj, field_id, rule_id):
    meta_field = _meta_field(meta_obj, field_id)
    column = getattr(meta_field, 'db_column', '') if meta_field is not None else ''
    if not column:
        raise ValueError('规则 {0} 的字段 {1} 不存在或无物理列'.format(
            rule_id, field_id))
    return meta_field, column


def _table(meta_obj) -> str:
    table = getattr(meta_obj, 'table_name', '') or ''
    if not table:
        raise ValueError('对象 {0} 未声明表名'.format(
            getattr(meta_obj, 'id', '')))
    return table


def _scalar(ds, sql: str, params) -> int:
    rows = ds.query(sql, list(params)) or []
    if not rows:
        return 0
    row = rows[0]
    if hasattr(row, 'keys'):
        value = row.get('n')
    else:  # pragma: no cover - 游标行兜底
        value = row[0] if row else None
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False
