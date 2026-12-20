# -*- coding: utf-8 -*-
"""质量抽样策略服务（P2-1 / T-Q8 P2-A：全检 / 固定样本 / 百分比）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.3 / §11.6

唯一入口（禁止在守卫 / 服务 / API 各写一份）:
  · effective_sampling_methods()  当前启用的抽样方式（控制参数 ∩ UD 枚举）
  · resolve_sampling()            三级优先级解析 + 样本量计算
  · validate_line_sampling()      计划行抽样字段校验（守卫 / 审批共用）
  · validate_plan_sampling()      计划头抽样字段校验（守卫 / 审批共用）

口径:
  · 优先级：显式入参 / 计划行覆盖 > 计划头默认 > 控制参数
    （字段为空 = 继承下一级，禁用 0 / 空串哨兵）。
  · full：sample_size = lot_qty、sample_qty_per_unit = 1；
  · fixed：sample_size 正整数，按 over_lot_policy 夹紧/拒绝；
  · percentage：sample_size = ceil(lot_qty * pct / 100) 夹紧 [1, lot_qty]；
  · aql：P2-A 不在 enabled_methods 内，统一抛 QUALITY_SAMPLING_NOT_SUPPORTED；
  · sampling_quantity 由 inspection.yaml computation.formula 派生（虚拟列），
    本模块 / 服务不计算、不落库。
  · 参数默认值唯一真源 = control_parameter_defs（本模块只读注册表）；
    _FALLBACK_DEFS 仅在精简测试夹具缺参数表时兜底（与 no_plan_policy 同口径）。
"""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core.parameter_reader import parameter_data_source, read_parameter
from meta.services.quality_decision import QualityError

logger = logging.getLogger(__name__)

SAMPLING_METHOD_ENUM = 'quality_sampling_method'
INSPECTION_TYPE_ENUM = 'quality_inspection_type'

PARAM_ENABLED_METHODS = 'quality.sampling.enabled_methods'
PARAM_DEFAULT_METHOD = 'quality.sampling.default_method'
PARAM_DEFAULT_SAMPLE_SIZE = 'quality.sampling.default_sample_size'
PARAM_DEFAULT_QTY_PER_UNIT = 'quality.sampling.default_sample_qty_per_unit'
PARAM_DEFAULT_PERCENTAGE = 'quality.sampling.default_percentage'
PARAM_OVER_LOT_POLICY = 'quality.sampling.over_lot_policy'
PARAM_ALLOWED_TYPES = 'quality.sampling.allowed_inspection_types'
PARAM_DISALLOWED_TYPE_POLICY = 'quality.sampling.disallowed_type_policy'

#: 抽样字段（计划头 / 计划行 / 解析结果同名）
SAMPLING_FIELDS: Tuple[str, ...] = (
    'sampling_method', 'sample_size', 'sample_qty_per_unit', 'sampling_percentage',
)

_OVER_LOT_POLICIES = ('clamp', 'reject')
_DISALLOWED_TYPE_POLICIES = ('force_full', 'reject')

#: 仅精简夹具（缺 control_parameter_defs / enum_values 表）兜底；真实库一律读注册表。
_FALLBACK_DEFS = {
    PARAM_ENABLED_METHODS: 'full,fixed,percentage',
    PARAM_DEFAULT_METHOD: 'full',
    PARAM_DEFAULT_SAMPLE_SIZE: '1',
    PARAM_DEFAULT_QTY_PER_UNIT: '1',
    PARAM_DEFAULT_PERCENTAGE: '10',
    PARAM_OVER_LOT_POLICY: 'clamp',
    PARAM_ALLOWED_TYPES: 'receiving,inventory,production',
    PARAM_DISALLOWED_TYPE_POLICY: 'force_full',
}
_FALLBACK_METHODS: Tuple[str, ...] = ('full', 'fixed', 'percentage', 'aql')

_INVALID = 'QUALITY_SAMPLING_INVALID'
_NOT_SUPPORTED = 'QUALITY_SAMPLING_NOT_SUPPORTED'
_NOT_ALLOWED_TYPE = 'QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE'


# ──────────────────────────────────────────────────────────────
# 基础读取
# ──────────────────────────────────────────────────────────────

def _present(value: Any) -> bool:
    return value not in (None, '')


def _cell(row: Any, key: str, index: int) -> Any:
    if row is None:
        return None
    if hasattr(row, 'keys'):
        try:
            return row[key]
        except Exception:  # noqa: BLE001 - sqlite3.Row 缺键
            return None
    try:
        return row[index]
    except Exception:  # noqa: BLE001
        return None


def _fetch_all(conn: Any, sql: str, params: Sequence[Any] = ()) -> list:
    if conn is None:
        return []
    try:
        query = getattr(conn, 'query', None)
        if callable(query):
            try:
                return list(query(sql, list(params)) or [])
            except TypeError:
                return list(query(sql, tuple(params)) or [])
        cur = conn.execute(sql, tuple(params)) if params else conn.execute(sql)
        return list(cur.fetchall() or [])
    except Exception as exc:  # noqa: BLE001 - 精简夹具缺表/列：降级
        logger.debug('[sampling] 查询降级: %s', exc)
        return []


def _enum_codes(conn: Any, enum_type_id: str) -> Optional[List[str]]:
    """读取 UD 枚举值域（按 sort_order）；表/枚举不存在返回 None。"""
    try:
        query = getattr(conn, 'query', None)
        if callable(query):
            rows = _fetch_all(
                conn,
                'SELECT code FROM enum_values WHERE enum_type_id=? '
                'AND is_active=1 ORDER BY sort_order, id', (enum_type_id,))
        else:
            cur = conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=? '
                'AND is_active=1 ORDER BY sort_order, id', (enum_type_id,))
            rows = list(cur.fetchall() or [])
    except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
        logger.debug('[sampling] 枚举 %s 不可读: %s', enum_type_id, exc)
        return None
    codes = [str(_cell(row, 'code', 0) or '').strip() for row in rows]
    codes = [code for code in codes if code]
    return codes or None


def _all_method_values(conn: Any) -> Tuple[str, ...]:
    codes = _enum_codes(conn, SAMPLING_METHOD_ENUM)
    if codes:
        return tuple(codes)
    return _FALLBACK_METHODS


def _registry_default(conn: Any, code: str) -> str:
    """参数默认值读 control_parameter_defs 注册表；缺表回落夹具兜底。"""
    rows = _fetch_all(
        conn,
        "SELECT default_value FROM control_parameter_defs "
        "WHERE code=? AND status='active'", (code,))
    if rows:
        value = _cell(rows[0], 'default_value', 0)
        if _present(value):
            return str(value).strip()
    return str(_FALLBACK_DEFS.get(code, ''))


def _param(conn: Any, code: str, org_id: Any = None) -> str:
    default = _registry_default(conn, code)
    try:
        raw = read_parameter(
            parameter_data_source(conn), code, default,
            org_id=org_id, empty_as_default=True)
    except Exception as exc:  # noqa: BLE001 - 参数不可读不得打断业务
        logger.debug('[sampling] 参数 %s 读取失败，回落默认 %r: %s', code, default, exc)
        raw = default
    value = default if raw is None or (isinstance(raw, str) and not raw.strip()) else raw
    return str(value).strip()


def _parse_csv(raw: str) -> List[str]:
    result = []
    for part in str(raw or '').split(','):
        code = part.strip().lower()
        if code and code not in result:
            result.append(code)
    return result


def _decimal(value: Any, field: str) -> Decimal:
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise QualityError(_INVALID, '不是合法数值: {0!r}'.format(value), field)
    if not number.is_finite():
        raise QualityError(_INVALID, '不允许 NaN/Infinity', field)
    return number


# ──────────────────────────────────────────────────────────────
# 可用方法 / 类型白名单
# ──────────────────────────────────────────────────────────────

def effective_sampling_methods(conn: Any = None, *,
                               org_id: Any = None) -> Tuple[str, ...]:
    """当前启用的抽样方式（参数 ∩ UD 枚举值域），唯一可用性判定入口。"""
    enum_values = _all_method_values(conn)
    raw = _param(conn, PARAM_ENABLED_METHODS, org_id)
    methods: List[str] = []
    for code in _parse_csv(raw):
        if code not in enum_values:
            logger.warning('[sampling] enabled_methods 含未知枚举值 %r，忽略', code)
            continue
        if code not in methods:
            methods.append(code)
    if not methods:
        default_method = _param(conn, PARAM_DEFAULT_METHOD, org_id).lower()
        if default_method in enum_values:
            methods = [default_method]
        elif 'full' in enum_values:
            methods = ['full']
        else:
            methods = [enum_values[0]]
    return tuple(methods)


def _allowed_inspection_types(conn: Any, org_id: Any = None) -> List[str]:
    raw = _parse_csv(_param(conn, PARAM_ALLOWED_TYPES, org_id))
    enum_types = _enum_codes(conn, INSPECTION_TYPE_ENUM)
    if enum_types:
        unknown = [code for code in raw if code not in enum_types]
        if unknown:
            logger.warning('[sampling] allowed_inspection_types 含非枚举值 %s，忽略', unknown)
        raw = [code for code in raw if code in enum_types]
    return raw


def _over_lot_policy(conn: Any, org_id: Any = None) -> str:
    policy = _param(conn, PARAM_OVER_LOT_POLICY, org_id).lower()
    if policy not in _OVER_LOT_POLICIES:
        logger.warning('[sampling] 非法 over_lot_policy=%r，回落 clamp', policy)
        return 'clamp'
    return policy


def _disallowed_type_policy(conn: Any, org_id: Any = None) -> str:
    policy = _param(conn, PARAM_DISALLOWED_TYPE_POLICY, org_id).lower()
    if policy not in _DISALLOWED_TYPE_POLICIES:
        logger.warning('[sampling] 非法 disallowed_type_policy=%r，回落 force_full', policy)
        return 'force_full'
    return policy


# ──────────────────────────────────────────────────────────────
# 解析（三级优先级 + 计算）
# ──────────────────────────────────────────────────────────────

def resolve_sampling(conn: Any, *, lot_qty: Any,
                     method: Any = None, sample_size: Any = None,
                     sample_qty_per_unit: Any = None, percentage: Any = None,
                     org_id: Any = None, inspection_type: Any = None,
                     line: Optional[Mapping] = None,
                     header: Optional[Mapping] = None,
                     source_level: Optional[str] = None) -> dict:
    """解析抽样方式与样本量（显式入参/行覆盖 > 计划头默认 > 控制参数）。

    Returns:
        {
          'sampling_method': str,
          'sample_size': Decimal,
          'sample_qty_per_unit': Decimal,
          'sampling_percentage': Decimal | None,
          'source_level': 'line' | 'header' | 'parameter',
          'forced_full': bool,
        }
    """
    line = dict(line or {})
    header = dict(header or {})

    def pick(field: str, explicit: Any) -> Tuple[Any, Optional[str]]:
        if _present(explicit):
            return explicit, 'line'
        if _present(line.get(field)):
            return line.get(field), 'line'
        if _present(header.get(field)):
            return header.get(field), 'header'
        return None, None

    raw_method, level = pick('sampling_method', method)
    if raw_method is None:
        raw_method = _param(conn, PARAM_DEFAULT_METHOD, org_id)
        level = 'parameter'
    sampling_method = str(raw_method).strip().lower()
    if sampling_method not in _all_method_values(conn):
        raise QualityError(
            _INVALID, '非法抽样方式: {0!r}'.format(raw_method), 'sampling_method')
    enabled = effective_sampling_methods(conn, org_id=org_id)
    if sampling_method not in enabled:
        raise QualityError(
            _NOT_SUPPORTED,
            '抽样方式 {0!r} 当前未启用（enabled_methods={1}）'.format(
                sampling_method, ','.join(enabled)),
            'sampling_method')

    lot = _decimal(lot_qty, 'lot_qty')
    if lot <= 0:
        raise QualityError(_INVALID, '抽样批量必须大于 0', 'lot_qty')

    forced_full = False
    if _present(inspection_type):
        inspection_key = str(inspection_type).strip().lower()
        allowed_types = _allowed_inspection_types(conn, org_id)
        if inspection_key not in allowed_types:
            policy = _disallowed_type_policy(conn, org_id)
            if policy == 'reject':
                raise QualityError(
                    _NOT_ALLOWED_TYPE,
                    '检验类型 {0!r} 不允许抽样（disallowed_type_policy=reject）'.format(
                        inspection_key),
                    'inspection_type')
            forced_full = True
            logger.info('[sampling] 检验类型 %s 不在白名单，强制 full', inspection_key)
    if forced_full:
        sampling_method = 'full'

    if sampling_method == 'full':
        result = {
            'sampling_method': 'full',
            'sample_size': lot,
            'sample_qty_per_unit': Decimal('1'),
            'sampling_percentage': None,
        }
    else:
        raw_qpu, _qpu_level = pick('sample_qty_per_unit', sample_qty_per_unit)
        if raw_qpu is None:
            raw_qpu = _param(conn, PARAM_DEFAULT_QTY_PER_UNIT, org_id)
        qpu = _decimal(raw_qpu, 'sample_qty_per_unit')
        if qpu <= 0:
            raise QualityError(
                _INVALID, 'sample_qty_per_unit 必须大于 0', 'sample_qty_per_unit')

        max_units = int(lot.to_integral_value(rounding=ROUND_FLOOR))
        if max_units < 1:
            max_units = 1
        if sampling_method == 'fixed':
            raw_size, _size_level = pick('sample_size', sample_size)
            if raw_size is None:
                raw_size = _param(conn, PARAM_DEFAULT_SAMPLE_SIZE, org_id)
            size = _decimal(raw_size, 'sample_size')
            if size != size.to_integral_value() or size < 1:
                raise QualityError(
                    _INVALID, '固定抽样 sample_size 必须为正整数: {0!r}'.format(raw_size),
                    'sample_size')
            units = int(size)
            if Decimal(units) > lot:
                if _over_lot_policy(conn, org_id) == 'reject':
                    raise QualityError(
                        _INVALID,
                        '抽样单元数 {0} 超过批量 {1}（over_lot_policy=reject）'.format(
                            units, lot),
                        'sample_size')
                logger.info('[sampling] fixed 样本量 %s 超过批量 %s，夹紧到 %s',
                            units, lot, max_units)
                units = max_units
            result = {
                'sampling_method': 'fixed',
                'sample_size': Decimal(units),
                'sample_qty_per_unit': qpu,
                'sampling_percentage': None,
            }
        elif sampling_method == 'percentage':
            raw_pct, _pct_level = pick('sampling_percentage', percentage)
            if raw_pct is None:
                raw_pct = _param(conn, PARAM_DEFAULT_PERCENTAGE, org_id)
            pct = _decimal(raw_pct, 'sampling_percentage')
            if pct <= 0 or pct > Decimal('100'):
                raise QualityError(
                    _INVALID,
                    '百分比抽样比例须满足 0 < pct <= 100: {0!r}'.format(raw_pct),
                    'sampling_percentage')
            units = int((lot * pct / Decimal('100')).to_integral_value(
                rounding=ROUND_CEILING))
            if units < 1:
                units = 1
            if units > max_units:
                units = max_units
            result = {
                'sampling_method': 'percentage',
                'sample_size': Decimal(units),
                'sample_qty_per_unit': qpu,
                'sampling_percentage': pct,
            }
        else:  # aql 或其他未启用方法由上方 enabled 校验拦截
            raise QualityError(
                _NOT_SUPPORTED,
                '抽样方式 {0!r} 当前未启用'.format(sampling_method),
                'sampling_method')

    result['source_level'] = source_level or level or 'parameter'
    result['forced_full'] = forced_full
    return result


# ──────────────────────────────────────────────────────────────
# 字段校验（守卫 / 审批共用）
# ──────────────────────────────────────────────────────────────

def _validate_types(conn: Any, row: Mapping) -> None:
    if _present(row.get('sample_size')):
        size = _decimal(row.get('sample_size'), 'sample_size')
        if size != size.to_integral_value() or size < 1:
            raise QualityError(
                _INVALID,
                'sample_size 必须为正整数: {0!r}'.format(row.get('sample_size')),
                'sample_size')
    if _present(row.get('sample_qty_per_unit')):
        qpu = _decimal(row.get('sample_qty_per_unit'), 'sample_qty_per_unit')
        if qpu <= 0:
            raise QualityError(
                _INVALID,
                'sample_qty_per_unit 必须大于 0: {0!r}'.format(
                    row.get('sample_qty_per_unit')),
                'sample_qty_per_unit')
    if _present(row.get('sampling_percentage')):
        pct = _decimal(row.get('sampling_percentage'), 'sampling_percentage')
        if pct <= 0 or pct > Decimal('100'):
            raise QualityError(
                _INVALID,
                'sampling_percentage 须满足 0 < pct <= 100: {0!r}'.format(
                    row.get('sampling_percentage')),
                'sampling_percentage')


def _validate_fields(conn: Any, row: Mapping, *,
                     header: Optional[Mapping] = None,
                     check_enabled: bool = True) -> None:
    header = dict(header or {})
    _validate_types(conn, row)

    own_keys = [key for key in SAMPLING_FIELDS if _present(row.get(key))]
    if not own_keys:
        return

    raw_method = row.get('sampling_method')
    method = str(raw_method).strip().lower() if _present(raw_method) else ''
    if method:
        if method not in _all_method_values(conn):
            raise QualityError(
                _INVALID, '非法抽样方式: {0!r}'.format(raw_method), 'sampling_method')
        if check_enabled:
            enabled = effective_sampling_methods(conn)
            if method not in enabled:
                raise QualityError(
                    _NOT_SUPPORTED,
                    '抽样方式 {0!r} 当前未启用（enabled_methods={1}）'.format(
                        method, ','.join(enabled)),
                    'sampling_method')

    inherited_method = str(header.get('sampling_method') or '').strip().lower()
    effective = method or inherited_method
    if not effective:
        # 只填了数值字段但既无本级方式、也无父级计划头方式
        raise QualityError(
            _INVALID,
            '指定抽样参数时必须指定 sampling_method（或父计划已定义）',
            'sampling_method')

    if effective == 'full':
        for key in ('sample_size', 'sample_qty_per_unit', 'sampling_percentage'):
            if _present(row.get(key)):
                raise QualityError(
                    _INVALID,
                    '全检（full）不允许填写 {0} 覆盖'.format(key), key)
        return

    if effective == 'fixed':
        if _present(row.get('sampling_percentage')):
            raise QualityError(
                _INVALID, '固定抽样（fixed）不使用 sampling_percentage',
                'sampling_percentage')
        merged_size = (row.get('sample_size') if _present(row.get('sample_size'))
                       else header.get('sample_size'))
        if not _present(merged_size):
            raise QualityError(
                _INVALID, '固定抽样（fixed）必须填写 sample_size', 'sample_size')
        return

    if effective == 'percentage':
        if _present(row.get('sample_size')):
            raise QualityError(
                _INVALID, '百分比抽样（percentage）不使用 sample_size', 'sample_size')
        merged_pct = (row.get('sampling_percentage')
                      if _present(row.get('sampling_percentage'))
                      else header.get('sampling_percentage'))
        if not _present(merged_pct):
            raise QualityError(
                _INVALID, '百分比抽样（percentage）必须填写 sampling_percentage',
                'sampling_percentage')
        return


def validate_plan_sampling(conn: Any, data: Mapping) -> None:
    """计划头抽样字段校验（CRUD 守卫 + approve_plan 共用）。"""
    row = dict(data or {})
    _validate_fields(conn, row, header=None, check_enabled=True)
    method = str(row.get('sampling_method') or '').strip().lower()
    inspection_type = row.get('inspection_type')
    if _present(inspection_type) and method and method != 'full':
        inspection_key = str(inspection_type).strip().lower()
        if inspection_key not in _allowed_inspection_types(conn):
            if _disallowed_type_policy(conn) == 'reject':
                raise QualityError(
                    _NOT_ALLOWED_TYPE,
                    '检验类型 {0!r} 不允许抽样（disallowed_type_policy=reject）'.format(
                        inspection_key),
                    'inspection_type')


def validate_line_sampling(data: Mapping, *, header: Optional[Mapping] = None,
                           conn: Any = None) -> None:
    """计划行抽样字段校验（CRUD 守卫 + approve_plan 共用）。

    header：所属计划头抽样字段（空 = 独立校验，不继承）；允许行覆盖计划头方式
    （如头 fixed、行 percentage + sampling_percentage）。
    """
    row = dict(data or {})
    _validate_fields(conn, row, header=header, check_enabled=conn is not None)


__all__ = [
    'SAMPLING_FIELDS',
    'effective_sampling_methods',
    'resolve_sampling',
    'validate_plan_sampling',
    'validate_line_sampling',
]
