# -*- coding: utf-8 -*-
"""规则化配置主数据语义守卫（D4）。

定位：规则化配置主数据（`pricing_determinations`、`sourcing_rules*`、
`control_parameter_values` 等）的**写入前公共校验**，不改表结构、不加迁移。

四类语义：
  1) 命中唯一性 / 优先级：同维度键且生效期重叠的 active 行不得歧义并存；
     `seq` / `specificity_rank` 必须为可排序的非负整数，且在重叠作用域内唯一。
  2) 引用完整性：pricing determination 引用的过程 / 查找序列 / 价目表存在，
     价目表须为 approved（usable）；sourcing 目标组织 / 仓库 / 供应商有效；
     参数值引用的参数定义（active）与单据类型 / 行类型 / 物料组有效。
  3) 生效期与状态：`[valid_from, valid_to)` 半开区间（起始含、截止不含），
     起止倒置或缺省语义非法时拒绝；仅 active 行参与歧义判定，停用
     （inactive）≠ 删除，停用行可保留但不参与命中、不阻塞新 active 行。
  4) 解析确定性：命中口径由 `is_effective` / 既有 resolve 保证同一输入
     重复调用结果一致（见对应测试）。

[边界] 与 `sourcing_guard_interceptor` / `sales_config_guard_service` 同口径：
拦截器链只覆盖 bo_api 写路径；manage_api 与 Excel 导入绕过拦截器链，
本模块作为公共校验函数供服务写路径显式调用。
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.guard_support import is_blank as _is_blank
from meta.core.rule_keys import (
    control_parameter_combo_key,
    control_parameter_scope_key,
    normalize_control_parameter_rank,
)
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

#: 同维度键生效期内歧义重叠
SEMANTIC_DIMENSION_CONFLICT = 'dimension_conflict'
#: 优先级（seq / specificity_rank）重复
SEMANTIC_DUPLICATE_PRIORITY = 'duplicate_priority'
#: 优先级不可排序（非整数 / 负数）
SEMANTIC_INVALID_PRIORITY = 'invalid_priority'
#: 生效期区间非法（起止倒置 / 日期无法解析）
SEMANTIC_INVALID_EFFECTIVITY = 'invalid_effectivity_range'
#: 引用缺失
SEMANTIC_REF_MISSING = 'ref_missing'
#: 引用存在但非可用态（inactive / draft）
SEMANTIC_REF_INACTIVE = 'ref_inactive'
#: 来源类型 / 作用域类型非法
SEMANTIC_INVALID_TYPE = 'invalid_type'
#: 写路径语义校验查询不可用（fail-closed 发布 / 导入路径使用）
SEMANTIC_VALIDATION_UNAVAILABLE = 'validation_unavailable'

SEMANTIC_ERROR_CODES: Tuple[str, ...] = (
    SEMANTIC_DIMENSION_CONFLICT,
    SEMANTIC_DUPLICATE_PRIORITY,
    SEMANTIC_INVALID_PRIORITY,
    SEMANTIC_INVALID_EFFECTIVITY,
    SEMANTIC_REF_MISSING,
    SEMANTIC_REF_INACTIVE,
    SEMANTIC_INVALID_TYPE,
    SEMANTIC_VALIDATION_UNAVAILABLE,
)

_INT_RE = re.compile(r'^-?\d+$')

#: 价目表可用态（与 PricingDeterminationService 的 approved 口径一致）
_RATE_TABLE_USABLE = ('approved',)
#: 参数定义可用态
_PARAM_DEF_USABLE = ('active',)
#: 来源类型 → 必填引用字段（与 SourcingResolver 同口径）
_SOURCE_REF_FIELD = {
    'internal_org': 'source_org_id',
    'production': 'source_org_id',
    'internal_location': 'source_location_id',
    'supplier': 'supplier_party_id',
}
_SOURCE_TYPES = tuple(_SOURCE_REF_FIELD)
_SCOPES = ('global', 'item_group', 'item')


class RuleConfigSemanticError(ValueError):
    """配置语义校验失败。携带机器可读 code 与字段名，便于调用方定位。"""

    def __init__(self, code: str, message: str, *, field: str = '',
                 rule: str = ''):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field
        self.rule = rule

    def to_dict(self) -> Dict[str, str]:
        return {'code': self.code, 'message': self.message,
                'field': self.field, 'rule': self.rule}


# ---------------------------------------------------------------------------
# 生效期 / 优先级公共函数
# ---------------------------------------------------------------------------


def normalize_date(value: Any, *, field: str = 'date') -> Optional[str]:
    """日期统一为 'YYYY-MM-DD'；空值返回 None；非法日期抛语义错误。"""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as exc:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_EFFECTIVITY,
            f'{field} 日期格式非法: {value!r}',
            field=field, rule='invalid_date',
        ) from exc


def validate_effectivity_range(valid_from: Any, valid_to: Any, *,
                               start_field: str = 'valid_from',
                               end_field: str = 'valid_to'
                               ) -> Tuple[Optional[str], Optional[str]]:
    """规范化并校验半开区间 `[valid_from, valid_to)`；起止倒置即拒绝。"""
    start = normalize_date(valid_from, field=start_field)
    end = normalize_date(valid_to, field=end_field)
    if start is not None and end is not None and start >= end:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_EFFECTIVITY,
            f'生效期区间非法: {start_field}={start} 必须早于 {end_field}={end}',
            field=end_field, rule='invalid_effectivity_range',
        )
    return start, end


def ranges_overlap(start_a: Optional[str], end_a: Optional[str],
                   start_b: Optional[str], end_b: Optional[str]) -> bool:
    """半开区间重叠判定；None 表示该侧无界，恰在边界相接不算重叠。"""
    later_start = max([v for v in (start_a, start_b) if v is not None],
                      default=None)
    earlier_end = min([v for v in (end_a, end_b) if v is not None],
                      default=None)
    if later_start is not None and earlier_end is not None:
        return later_start < earlier_end
    return True


def is_effective(valid_from: Any, valid_to: Any, on_date: Any) -> bool:
    """边界日语义：起始日含（`valid_from <= on_date`）、截止日不含（`on_date < valid_to`）。"""
    start, end = validate_effectivity_range(valid_from, valid_to)
    target = normalize_date(on_date, field='on_date') or date.today().isoformat()
    if start is not None and target < start:
        return False
    if end is not None and target >= end:
        return False
    return True


def _parse_priority(value: Any, *, field: str) -> int:
    """优先级必须为可排序的非负整数（拒绝 bool / 小数 / 负值 / 非数字串）。"""
    if isinstance(value, bool):
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_PRIORITY, f'{field} 不能为布尔值',
            field=field, rule='invalid_priority')
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and _INT_RE.match(value.strip()):
        number = int(value.strip())
    else:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_PRIORITY, f'{field} 必须为整数: {value!r}',
            field=field, rule='invalid_priority')
    if number < 0:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_PRIORITY, f'{field} 不能为负: {number}',
            field=field, rule='invalid_priority')
    return number


def _status(value: Any, *, default: str) -> str:
    if _is_blank(value):
        return default
    return str(value).strip().lower()


def _is_blank_ref(value: Any) -> bool:
    if _is_blank(value):
        return True
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value == 0
    return False


def _rows(ds, sql: str, params: Optional[List[Any]], table: str
          ) -> List[Dict[str, Any]]:
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, list(params or []), table, data_source=ds)
    cursor = ds.execute(scoped_sql, scoped_params)
    columns = [desc[0] for desc in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _require_ref(ds, table: str, ref_id: Any, field: str, *,
                 statuses: Optional[Tuple[str, ...]] = None,
                 status_field: str = 'status') -> Dict[str, Any]:
    if _is_blank_ref(ref_id):
        raise RuleConfigSemanticError(
            SEMANTIC_REF_MISSING, f'{field} 不能为空',
            field=field, rule='ref_missing')
    rows = _rows(ds, f'SELECT * FROM {table} WHERE id = ?', [ref_id], table)
    if not rows:
        raise RuleConfigSemanticError(
            SEMANTIC_REF_MISSING, f'{field} 引用的 {table}#{ref_id} 不存在',
            field=field, rule='ref_missing')
    row = rows[0]
    if statuses is not None:
        status = str(row.get(status_field) or '').strip().lower()
        if status not in statuses:
            raise RuleConfigSemanticError(
                SEMANTIC_REF_INACTIVE,
                f'{field} 引用的 {table}#{ref_id} 状态为 {status or "空"}，'
                f'需为 {" / ".join(statuses)}',
                field=field, rule='ref_inactive')
    return row


# ---------------------------------------------------------------------------
# 1) 定价确定 pricing_determinations
# ---------------------------------------------------------------------------


def validate_pricing_determination(ds, data: Dict[str, Any], *,
                                   exclude_id: Any = None) -> None:
    """定价确定规则写入前校验：引用完整性 + 生效期 + seq 唯一 + 维度不重叠。"""
    data = dict(data or {})

    # ② 引用完整性：过程必填；序列可选；价目表可选但须 approved
    _require_ref(ds, 'calc_procedures', data.get('calc_procedure_id'),
                 'calc_procedure_id')
    if not _is_blank_ref(data.get('lookup_sequence_id')):
        _require_ref(ds, 'lookup_sequences', data.get('lookup_sequence_id'),
                     'lookup_sequence_id')
    if not _is_blank_ref(data.get('rate_table_id')):
        _require_ref(ds, 'rate_tables', data.get('rate_table_id'),
                     'rate_table_id', statuses=_RATE_TABLE_USABLE)

    # ③ 生效期半开区间
    start, end = validate_effectivity_range(
        data.get('valid_from'), data.get('valid_to'))

    # ① 优先级：seq 可排序且非负
    seq: Optional[int] = None
    if not _is_blank(data.get('seq')):
        seq = _parse_priority(data.get('seq'), field='seq')

    # 仅 active 行参与歧义判定；draft / inactive 允许与 active 重叠（停用≠删除）
    if _status(data.get('status'), default='draft') != 'active':
        return

    sql = (
        "SELECT id, code, seq, valid_from, valid_to FROM pricing_determinations"
        " WHERE status = 'active'"
        "   AND COALESCE(sales_org_id, 0) = COALESCE(?, 0)"
        "   AND COALESCE(order_type_id, 0) = COALESCE(?, 0)"
    )
    params: List[Any] = [data.get('sales_org_id'), data.get('order_type_id')]
    if not _is_blank_ref(exclude_id):
        sql += ' AND id <> ?'
        params.append(exclude_id)
    for row in _rows(ds, sql, params, 'pricing_determinations'):
        row_start = normalize_date(row.get('valid_from'), field='valid_from')
        row_end = normalize_date(row.get('valid_to'), field='valid_to')
        if not ranges_overlap(start, end, row_start, row_end):
            continue
        row_seq: Optional[int] = None
        if not _is_blank(row.get('seq')):
            try:
                row_seq = int(row.get('seq'))
            except (TypeError, ValueError):
                row_seq = None
        if seq is not None and row_seq == seq:
            raise RuleConfigSemanticError(
                SEMANTIC_DUPLICATE_PRIORITY,
                f'同维度生效期重叠的 active 规则 seq={seq} 重复: '
                f'{row.get("code") or row.get("id")}',
                field='seq', rule='duplicate_priority')
        raise RuleConfigSemanticError(
            SEMANTIC_DIMENSION_CONFLICT,
            f'同维度（sales_org_id={data.get("sales_org_id")}, '
            f'order_type_id={data.get("order_type_id")}）生效期重叠的 active '
            f'定价确定规则已存在: {row.get("code") or row.get("id")}',
            field='valid_from', rule='dimension_conflict')


# ---------------------------------------------------------------------------
# 2) 寻源规则 sourcing_rules / assignments / lines
# ---------------------------------------------------------------------------


def validate_sourcing_rule(ds, data: Dict[str, Any], *,
                           exclude_id: Any = None) -> None:
    """寻源规则头：生效期合法；active 且同用途（含 all）重叠即歧义。"""
    data = dict(data or {})
    start, end = validate_effectivity_range(
        data.get('effectivity_start'), data.get('effectivity_end'),
        start_field='effectivity_start', end_field='effectivity_end')
    if _status(data.get('status'), default='draft') != 'active':
        return

    usage = str(data.get('rule_usage') or '').strip().lower()
    sql = "SELECT id, code, rule_usage, effectivity_start, effectivity_end" \
          " FROM sourcing_rules WHERE status = 'active'"
    params: List[Any] = []
    if not _is_blank_ref(exclude_id):
        sql += ' AND id <> ?'
        params.append(exclude_id)
    for row in _rows(ds, sql, params, 'sourcing_rules'):
        row_usage = str(row.get('rule_usage') or '').strip().lower()
        if usage and row_usage and 'all' not in (usage, row_usage) \
                and usage != row_usage:
            continue
        row_start = normalize_date(row.get('effectivity_start'),
                                   field='effectivity_start')
        row_end = normalize_date(row.get('effectivity_end'),
                                 field='effectivity_end')
        if ranges_overlap(start, end, row_start, row_end):
            raise RuleConfigSemanticError(
                SEMANTIC_DIMENSION_CONFLICT,
                f'同用途（{usage or "未指定"}）生效期重叠的 active 寻源规则已存在: '
                f'{row.get("code") or row.get("id")}',
                field='effectivity_start', rule='dimension_conflict')


def validate_sourcing_assignment(ds, data: Dict[str, Any], *,
                                  exclude_id: Any = None) -> None:
    """寻源分配：规则 / 作用域 / 目标组织 / 目标仓库引用有效；active 作用域不重叠。"""
    data = dict(data or {})
    _require_ref(ds, 'sourcing_rules', data.get('rule_id'), 'rule_id')

    scope_type = str(data.get('scope_type') or '').strip().lower()
    if scope_type not in _SCOPES:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_TYPE, f'scope_type 非法: {data.get("scope_type")!r}',
            field='scope_type', rule='invalid_scope_type')
    if scope_type == 'item_group':
        _require_ref(ds, 'item_groups', data.get('scope_ref_id'), 'scope_ref_id')
    elif scope_type == 'item':
        _require_ref(ds, 'items', data.get('scope_ref_id'), 'scope_ref_id')

    if not _is_blank_ref(data.get('dest_org_id')):
        _require_ref(ds, 'orgs', data.get('dest_org_id'), 'dest_org_id')
    if not _is_blank_ref(data.get('dest_location_id')):
        _require_ref(ds, 'locations', data.get('dest_location_id'),
                     'dest_location_id')

    for field in ('specificity_rank', 'seq'):
        if not _is_blank(data.get(field)):
            _parse_priority(data.get(field), field=field)

    start, end = validate_effectivity_range(
        data.get('effectivity_start'), data.get('effectivity_end'),
        start_field='effectivity_start', end_field='effectivity_end')
    if _status(data.get('status'), default='active') != 'active':
        return

    sql = (
        "SELECT id, scope_type, scope_ref_id, dest_org_id, dest_location_id,"
        "       effectivity_start, effectivity_end FROM sourcing_rule_assignments"
        " WHERE status = 'active'"
        "   AND scope_type = ?"
        "   AND COALESCE(scope_ref_id, 0) = COALESCE(?, 0)"
        "   AND COALESCE(dest_org_id, 0) = COALESCE(?, 0)"
        "   AND COALESCE(dest_location_id, 0) = COALESCE(?, 0)"
    )
    params: List[Any] = [scope_type, data.get('scope_ref_id'),
                         data.get('dest_org_id'), data.get('dest_location_id')]
    if not _is_blank_ref(exclude_id):
        sql += ' AND id <> ?'
        params.append(exclude_id)
    for row in _rows(ds, sql, params, 'sourcing_rule_assignments'):
        row_start = normalize_date(row.get('effectivity_start'),
                                   field='effectivity_start')
        row_end = normalize_date(row.get('effectivity_end'),
                                 field='effectivity_end')
        if ranges_overlap(start, end, row_start, row_end):
            raise RuleConfigSemanticError(
                SEMANTIC_DIMENSION_CONFLICT,
                f'同作用域生效期重叠的 active 寻源分配已存在: {row.get("id")}',
                field='effectivity_start', rule='dimension_conflict')


def validate_sourcing_rule_line(ds, data: Dict[str, Any], *,
                                 exclude_id: Any = None) -> None:
    """寻源来源行：来源类型—引用一致、组织/仓库/供应商有效、rank 可排序。

    同一 rank 允许多行（分摊比例合计 100，由 sourcing_guard_interceptor 校验），
    因此 rank 只要求可排序非负整数，不要求唯一。
    """
    del exclude_id
    data = dict(data or {})
    _require_ref(ds, 'sourcing_rules', data.get('rule_id'), 'rule_id')

    source_type = str(data.get('source_type') or '').strip().lower()
    if source_type not in _SOURCE_TYPES:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_TYPE,
            f'source_type 非法: {data.get("source_type")!r}',
            field='source_type', rule='invalid_source_type')
    ref_field = _SOURCE_REF_FIELD[source_type]
    if _is_blank_ref(data.get(ref_field)):
        raise RuleConfigSemanticError(
            SEMANTIC_REF_MISSING,
            f'来源类型 {source_type} 必须填写 {ref_field}',
            field=ref_field, rule='ref_missing')
    if ref_field == 'source_org_id':
        _require_ref(ds, 'orgs', data.get(ref_field), ref_field)
    elif ref_field == 'source_location_id':
        _require_ref(ds, 'locations', data.get(ref_field), ref_field)
    else:
        party_id = data.get(ref_field)
        rows = _rows(
            ds,
            "SELECT COUNT(*) AS cnt FROM party_relations "
            "WHERE role = 'vendor' AND COALESCE(status, 'active') = 'active' "
            "AND (party1_id = ? OR party2_id = ?)",
            [party_id, party_id], 'party_relations')
        if not rows or int(rows[0].get('cnt') or 0) == 0:
            raise RuleConfigSemanticError(
                SEMANTIC_REF_MISSING,
                f'供应商 #{party_id} 不存在有效的 vendor 关系',
                field=ref_field, rule='ref_missing')

    for field in ('rank', 'seq'):
        if not _is_blank(data.get(field)):
            _parse_priority(data.get(field), field=field)

    validate_effectivity_range(
        data.get('effectivity_start'), data.get('effectivity_end'),
        start_field='effectivity_start', end_field='effectivity_end')


# ---------------------------------------------------------------------------
# 3) 控制参数取值 control_parameter_values
# ---------------------------------------------------------------------------


def control_parameter_scope_conflict(
        rows: Iterable[Dict[str, Any]], data: Dict[str, Any], *,
        exclude_ids: Iterable[Any] = (),
        tenant_id: Any = None) -> Optional[RuleConfigSemanticError]:
    """控制参数取值的唯一性语义 owner（M9d-2）。

    同一租户 + 同一参数 + 同一 scope_key 的 active 行唯一（忽略 rank）：
      - rank 相同 → ``duplicate_priority``；
      - rank 不同 → ``dimension_conflict``。
    返回首个冲突错误（按调用方给定行序），无冲突返回 None。
    """
    data = dict(data or {})
    param_id = data.get('control_parameter_id')
    if tenant_id is None:
        from meta.core.tenant_context import current_tenant_id
        tenant_id = current_tenant_id()
    scope_key = control_parameter_scope_key(data)
    data_combo = control_parameter_combo_key(tenant_id, param_id, data)
    try:
        data_rank = normalize_control_parameter_rank(
            data.get('specificity_rank'))
    except ValueError as exc:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_PRIORITY, str(exc),
            field='specificity_rank', rule='invalid_priority') from exc
    excluded = {str(item) for item in (exclude_ids or ())
                if item is not None}
    for row in rows or []:
        if str(row.get('id')) in excluded:
            continue
        row_param = row.get('control_parameter_id')
        row_tenant = row.get('tenant_id')
        if row_tenant is None:
            row_tenant = tenant_id
        row_combo = control_parameter_combo_key(row_tenant, row_param, row)
        if row_combo[0] != data_combo[0] or row_combo[1] != data_combo[1] \
                or row_combo[2] != scope_key:
            continue
        try:
            row_rank: Optional[int] = normalize_control_parameter_rank(
                row.get('specificity_rank'))
        except ValueError:
            row_rank = None
        if row_rank == data_rank:
            return RuleConfigSemanticError(
                SEMANTIC_DUPLICATE_PRIORITY,
                f'同参数同维度已存在 active 取值（id={row.get("id")}），'
                f'specificity_rank={data_rank} 歧义',
                field='specificity_rank', rule='duplicate_priority')
        return RuleConfigSemanticError(
            SEMANTIC_DIMENSION_CONFLICT,
            f'同参数同维度已存在 active 取值（id={row.get("id")}），'
            f'同一作用域只允许一条',
            field='control_parameter_id', rule='dimension_conflict')
    return None


def _bo_table_name(target_bo: str) -> Optional[str]:
    try:
        from meta.core.models import registry
        meta = registry.get(target_bo)
        return getattr(meta, 'table_name', None) if meta else None
    except Exception:  # noqa: BLE001 - 未注册 / registry 未加载
        return None


def _validate_control_parameter_typed(ds, definition: Dict[str, Any],
                                      raw: Any) -> None:
    """写入前类型 + 引用目标 / 枚举值存在性校验（复用类型 owner）。"""
    from meta.core.control_parameter_service import (
        ControlParameterValueError,
        validate_typed_value,
    )
    from meta.core.guard_support import is_blank

    if is_blank(raw):
        return
    try:
        parsed = validate_typed_value(definition, raw)
    except ControlParameterValueError as exc:
        raise RuleConfigSemanticError(
            SEMANTIC_INVALID_TYPE, str(exc),
            field='value', rule='invalid_value') from exc
    value_type = str(definition.get('value_type') or 'string').strip().lower()
    if value_type == 'ref':
        target_bo = str(definition.get('target_bo') or '').strip()
        table = _bo_table_name(target_bo)
        if not table:
            raise RuleConfigSemanticError(
                SEMANTIC_REF_MISSING,
                f'引用对象 {target_bo} 未注册，无法校验取值',
                field='value', rule='ref_not_found')
        found = _rows(ds, f'SELECT id FROM {table} WHERE id = ?',
                      [parsed], table)
        if not found:
            raise RuleConfigSemanticError(
                SEMANTIC_REF_MISSING,
                f'引用对象 {target_bo} #{parsed} 不存在',
                field='value', rule='ref_not_found')
    elif value_type == 'enum':
        found = _rows(
            ds,
            "SELECT code FROM enum_values WHERE enum_type_id = ? "
            "AND code = ? AND COALESCE(is_active, 1) = 1",
            [definition.get('enum_type_id'), str(raw).strip()],
            'enum_values')
        if not found:
            raise RuleConfigSemanticError(
                SEMANTIC_REF_MISSING,
                f'取值「{raw}」不在该枚举类型的值集中',
                field='value', rule='enum_value_not_found')


def _validate_control_parameter_value_inner(
        ds, data: Dict[str, Any], *, exclude_id: Any,
        exclude_ids: Iterable[Any], check_uniqueness: bool,
        tenant_id: Any) -> None:
    definition = _require_ref(
        ds, 'control_parameter_defs', data.get('control_parameter_id'),
        'control_parameter_id', statuses=_PARAM_DEF_USABLE)

    if not _is_blank_ref(data.get('org_id')):
        _require_ref(ds, 'orgs', data.get('org_id'), 'org_id')
    for field in ('document_type_id', 'line_type_id'):
        if not _is_blank_ref(data.get(field)):
            _require_ref(ds, 'type_definitions', data.get(field), field)
    if not _is_blank_ref(data.get('item_group_id')):
        _require_ref(ds, 'item_groups', data.get('item_group_id'),
                     'item_group_id')

    rank: Optional[int] = None
    if not _is_blank(data.get('specificity_rank')):
        rank = _parse_priority(data.get('specificity_rank'),
                               field='specificity_rank')
    _validate_control_parameter_typed(ds, definition, data.get('value'))

    if _status(data.get('status'), default='active') != 'active':
        return
    if not check_uniqueness:
        return

    rows = [
        row for row in _rows(
            ds,
            "SELECT * FROM control_parameter_values"
            " WHERE control_parameter_id = ?",
            [data.get('control_parameter_id')], 'control_parameter_values')
        if _status(row.get('status'), default='active') == 'active'
    ]
    excluded: List[Any] = []
    if not _is_blank_ref(exclude_id):
        excluded.append(exclude_id)
    excluded.extend(item for item in (exclude_ids or ())
                    if not _is_blank_ref(item))
    check = dict(data)
    if rank is not None:
        check['specificity_rank'] = rank
    conflict = control_parameter_scope_conflict(
        rows, check, exclude_ids=excluded, tenant_id=tenant_id)
    if conflict is not None:
        raise conflict


def validate_control_parameter_value(
        ds, data: Dict[str, Any], *, exclude_id: Any = None,
        exclude_ids: Optional[Iterable[Any]] = None,
        check_uniqueness: bool = True, fail_closed: bool = False,
        tenant_id: Any = None) -> None:
    """参数取值写入校验（唯一语义 owner）。

    - 引用完整性（参数定义 active / 组织 / 单据类型 / 行类型 / 物料组）；
    - 值类型与引用目标 / 枚举值（复用 control_parameter_service 类型 owner）；
    - active 唯一性：同租户 + 同参数 + 同 scope_key 仅一条；同 rank 报
      ``duplicate_priority``，不同 rank 报 ``dimension_conflict``；
    - ``fail_closed=False``（交互 CRUD）：查询失败 fail-open + WARNING；
      ``fail_closed=True``（发布 / 导入）：查询失败阻断并返回稳定语义码。
    """
    data = dict(data or {})
    try:
        _validate_control_parameter_value_inner(
            ds, data, exclude_id=exclude_id,
            exclude_ids=exclude_ids or (), check_uniqueness=check_uniqueness,
            tenant_id=tenant_id)
    except RuleConfigSemanticError:
        raise
    except Exception as exc:  # noqa: BLE001 - 查询失败按调用方模式处置
        if fail_closed:
            raise RuleConfigSemanticError(
                SEMANTIC_VALIDATION_UNAVAILABLE,
                f'控制参数取值语义校验查询失败: {exc}',
                field='', rule='validation_unavailable') from exc
        logger.warning(
            '[rule_config_semantic_guard] 控制参数取值语义校验查询失败，已跳过: %s',
            exc)


def validate_control_parameter_write_record(
        ds, object_type: str, data: Dict[str, Any], *,
        old_data: Optional[Dict[str, Any]] = None, exclude_id: Any = None,
        fail_closed: bool = False) -> None:
    """manage_api / Excel 导入等非拦截器写路径的统一入口（M9d-2）。

    control_parameter_value 走唯一语义 owner；control_parameter_def 复用
    sales legacy 守卫的 D1-D4 并映射为同一语义错误类型。
    """
    merged = dict(old_data or {})
    merged.update(dict(data or {}))
    if object_type == 'control_parameter_value':
        validate_control_parameter_value(
            ds, merged, exclude_id=exclude_id, fail_closed=fail_closed)
        return
    if object_type == 'control_parameter_def':
        from meta.services.sales_config_guard_service import (
            SalesConfigGuardError,
            SalesConfigGuardService,
        )
        try:
            SalesConfigGuardService(ds).validate_parameter_def_write(
                merged, exclude_id=exclude_id)
        except SalesConfigGuardError as exc:
            code_map = {
                'invalid_value': SEMANTIC_INVALID_TYPE,
                'ref_not_found': SEMANTIC_REF_MISSING,
                'enum_value_not_found': SEMANTIC_REF_MISSING,
            }
            raise RuleConfigSemanticError(
                exc.code or code_map.get(exc.rule, SEMANTIC_INVALID_TYPE),
                str(exc), field=exc.field_name, rule=exc.rule) from exc


class RuleConfigSemanticGuardService:
    """语义守卫服务封装（绑定 data_source，便于写路径直接注入）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def validate_pricing_determination(self, data, exclude_id=None) -> None:
        validate_pricing_determination(self.ds, data, exclude_id=exclude_id)

    def validate_sourcing_rule(self, data, exclude_id=None) -> None:
        validate_sourcing_rule(self.ds, data, exclude_id=exclude_id)

    def validate_sourcing_assignment(self, data, exclude_id=None) -> None:
        validate_sourcing_assignment(self.ds, data, exclude_id=exclude_id)

    def validate_sourcing_rule_line(self, data, exclude_id=None) -> None:
        validate_sourcing_rule_line(self.ds, data, exclude_id=exclude_id)

    def validate_control_parameter_value(
            self, data, exclude_id=None, *, exclude_ids=None,
            check_uniqueness=True, fail_closed=False, tenant_id=None) -> None:
        validate_control_parameter_value(
            self.ds, data, exclude_id=exclude_id, exclude_ids=exclude_ids,
            check_uniqueness=check_uniqueness, fail_closed=fail_closed,
            tenant_id=tenant_id)
