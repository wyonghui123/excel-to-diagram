# -*- coding: utf-8 -*-
"""设备校准主数据服务（P2-4a / P2-4b 共用单一真源）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.2

职责（守卫 / 服务 / 测试共用，禁止各自复制规则）:
  · compute_next_due()                  下次到期日计算（月/年按月末截断）
  · resolve_active_spec()               取生效规格（设备专用优先，其次设备类型通用）
  · build_calibration_defaults()        校准记录保存前预填（规格/周期/标准/方法）
  · validate_equipment_calibration()    门禁判定（取最新 active 记录）
  · validate_spec_scope()               规格守卫：二选一 / 枚举值域 / 唯一 active 强制规格
  · validate_calibration_dates()        记录守卫：日期有效 / 规格匹配 / 同日唯一

口径:
  · 校准记录不落 expired 状态：到期由 next_due_at < at_date 实时派生；
  · 唯一 active 规格仅约束 status='active' 且 is_required=true 的行；
  · 校准归属质量域，组织随 equipment 继承（不设 org_scope）。
"""
from __future__ import annotations

import calendar
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core.parameter_reader import parameter_data_source, read_parameter
from meta.services.quality_decision import QualityError

logger = logging.getLogger(__name__)

CYCLE_UNITS = ('day', 'week', 'month', 'year')
_SPEC_ACTIVE = 'active'
_SPEC_INACTIVE = 'inactive'
SPEC_STATUSES = (_SPEC_ACTIVE, _SPEC_INACTIVE)
CALIBRATION_RESULTS = ('pass', 'fail', 'limited')
CALIBRATION_STATUSES = ('active', 'void')

EQUIPMENT_KIND_ENUM = 'equipment_kind'

#: 门禁失败码（§11.2）
CODE_REQUIRED = 'QUALITY_EQUIPMENT_CALIBRATION_REQUIRED'
CODE_EXPIRED = 'QUALITY_EQUIPMENT_CALIBRATION_EXPIRED'
CODE_FAILED = 'QUALITY_EQUIPMENT_CALIBRATION_FAILED'
CODE_SPEC_MISSING = 'QUALITY_EQUIPMENT_CALIBRATION_SPEC_MISSING'

#: 主数据校验错误码
CODE_SPEC_SCOPE_INVALID = 'EQUIPMENT_CALIBRATION_SPEC_SCOPE_INVALID'
CODE_SPEC_INVALID = 'EQUIPMENT_CALIBRATION_SPEC_INVALID'
CODE_SPEC_CONFLICT = 'EQUIPMENT_CALIBRATION_SPEC_CONFLICT'
CODE_DATES_INVALID = 'EQUIPMENT_CALIBRATION_DATES_INVALID'
CODE_DUPLICATE = 'EQUIPMENT_CALIBRATION_DUPLICATE'
CODE_SPEC_MISMATCH = 'EQUIPMENT_CALIBRATION_SPEC_MISMATCH'
CODE_EQUIPMENT_NOT_FOUND = 'EQUIPMENT_CALIBRATION_EQUIPMENT_NOT_FOUND'

_SPEC_COLUMNS = (
    'id', 'spec_no', 'equipment_id', 'equipment_kind', 'cycle_value',
    'cycle_unit', 'first_due_days', 'standard_ref', 'method', 'tolerance',
    'is_required', 'status', 'note',
)

_RECORD_COLUMNS = (
    'id', 'calibration_no', 'equipment_id', 'calibration_spec_id',
    'calibrated_at', 'next_due_at', 'result', 'certificate_no', 'agency',
    'standard_ref', 'method', 'performed_by', 'environment', 'status',
    'evidence_ref', 'note',
)


# ──────────────────────────────────────────────────────────────
# 基础读取
# ──────────────────────────────────────────────────────────────

def _present(value: Any) -> bool:
    return value not in (None, '')


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None or value == '':
        return default
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on', 'y'):
        return True
    if text in ('0', 'false', 'no', 'off', 'n', ''):
        return False
    return default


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
    query = getattr(conn, 'query', None)
    if callable(query):
        try:
            return list(query(sql, list(params)) or [])
        except TypeError:
            return list(query(sql, tuple(params)) or [])
    cur = conn.execute(sql, tuple(params)) if params else conn.execute(sql)
    return list(cur.fetchall() or [])


def _row_dict(conn: Any, sql: str, params: Sequence[Any], columns: Sequence[str]):
    rows = _fetch_all(conn, sql, params)
    if not rows:
        return None
    row = rows[0]
    return {name: _cell(row, name, index) for index, name in enumerate(columns)}


def _parse_date(value: Any, field: str = 'calibrated_at') -> date:
    """解析日期（date / datetime / ISO 字符串）；非法抛 EQUIPMENT_CALIBRATION_DATES_INVALID。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '').strip()
    if not text:
        raise QualityError(CODE_DATES_INVALID, '日期不能为空', field)
    head = text.replace('T', ' ').split(' ')[0]
    try:
        return datetime.strptime(head[:10], '%Y-%m-%d').date()
    except ValueError:
        raise QualityError(CODE_DATES_INVALID,
                           '日期格式非法（需 yyyy-mm-dd）: %r' % value, field)


def _as_positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None or value == '':
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    if str(number) != str(value).strip() and not isinstance(value, int):
        # 允许 "12" / 12，但拒绝 "12.5" / "abc"
        try:
            if float(str(value).strip()) != number:
                return None
        except (TypeError, ValueError):
            return None
    return number


# ──────────────────────────────────────────────────────────────
# 周期计算（单一真源）
# ──────────────────────────────────────────────────────────────

def _add_months(base: date, months: int) -> date:
    total = base.year * 12 + (base.month - 1) + months
    year, month_index = divmod(total, 12)
    month = month_index + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(base.day, last_day))


def compute_next_due(calibrated_at: Any, cycle_value: Any, cycle_unit: Any) -> date:
    """按周期计算下次到期日；月/年按月末截断（1-31 + 1 月 = 2-28/29）。"""
    base = _parse_date(calibrated_at, 'calibrated_at')
    number = _as_positive_int(cycle_value)
    if number is None or number <= 0:
        raise QualityError(CODE_SPEC_INVALID,
                           '校准周期必须为正整数: %r' % (cycle_value,),
                           'cycle_value')
    unit = str(cycle_unit or '').strip()
    if unit not in CYCLE_UNITS:
        raise QualityError(CODE_SPEC_INVALID,
                           '未知校准周期单位: %r' % (cycle_unit,), 'cycle_unit')
    if unit == 'day':
        return base + timedelta(days=number)
    if unit == 'week':
        return base + timedelta(days=7 * number)
    if unit == 'month':
        return _add_months(base, number)
    target_year = base.year + number
    last_day = calendar.monthrange(target_year, base.month)[1]
    return date(target_year, base.month, min(base.day, last_day))


# ──────────────────────────────────────────────────────────────
# 规格解析与记录预填
# ──────────────────────────────────────────────────────────────

def _equipment_kind(conn: Any, equipment_id: Any) -> Optional[str]:
    rows = _fetch_all(
        conn, 'SELECT equipment_kind FROM equipment WHERE id=?', (equipment_id,))
    if not rows:
        return None
    value = _cell(rows[0], 'equipment_kind', 0)
    return str(value).strip() if _present(value) else None


def equipment_exists(conn: Any, equipment_id: Any) -> bool:
    rows = _fetch_all(
        conn, 'SELECT id FROM equipment WHERE id=?', (equipment_id,))
    return bool(rows)


def _get_spec(conn: Any, spec_id: Any) -> Optional[Dict[str, Any]]:
    return _row_dict(
        conn,
        'SELECT %s FROM equipment_calibration_specs WHERE id=?'
        % ', '.join(_SPEC_COLUMNS),
        (spec_id,), _SPEC_COLUMNS)


def resolve_active_spec(conn: Any, equipment_id: Any) -> Optional[Dict[str, Any]]:
    """取生效规格：设备专用优先，其次设备类型通用；仅 status='active'。"""
    if not _present(equipment_id):
        return None
    sql_cols = ', '.join(_SPEC_COLUMNS)
    specific = _row_dict(
        conn,
        "SELECT %s FROM equipment_calibration_specs "
        "WHERE equipment_id=? AND status='active' "
        "ORDER BY is_required DESC, id ASC LIMIT 1" % sql_cols,
        (equipment_id,), _SPEC_COLUMNS)
    if specific is not None:
        return specific
    kind = _equipment_kind(conn, equipment_id)
    if not kind:
        return None
    return _row_dict(
        conn,
        "SELECT %s FROM equipment_calibration_specs "
        "WHERE equipment_kind=? AND equipment_id IS NULL AND status='active' "
        "ORDER BY is_required DESC, id ASC LIMIT 1" % sql_cols,
        (kind,), _SPEC_COLUMNS)


def build_calibration_defaults(conn: Any, data: Dict[str, Any]) -> Dict[str, Any]:
    """校准记录保存前预填：选定/解析规格后补默认值（不覆盖显式入参）。"""
    result = dict(data or {})
    spec = None
    if _present(result.get('calibration_spec_id')):
        spec = _get_spec(conn, result.get('calibration_spec_id'))
    elif _present(result.get('equipment_id')):
        spec = resolve_active_spec(conn, result.get('equipment_id'))
        if spec is not None and not _present(result.get('calibration_spec_id')):
            result['calibration_spec_id'] = spec.get('id')
    if spec is None:
        return result
    for key in ('standard_ref', 'method'):
        if not _present(result.get(key)) and _present(spec.get(key)):
            result[key] = spec.get(key)
    if not _present(result.get('next_due_at')) and _present(result.get('calibrated_at')):
        due = compute_next_due(
            result.get('calibrated_at'), spec.get('cycle_value'),
            spec.get('cycle_unit'))
        result['next_due_at'] = due.isoformat()
    return result


# ──────────────────────────────────────────────────────────────
# 门禁判定（P2-4b 接入）
# ──────────────────────────────────────────────────────────────

def validate_equipment_calibration(
        conn: Any, equipment_id: Any, at_date: Any, *,
        require_spec: bool = True) -> Tuple[bool, str, Optional[str]]:
    """校验设备在 at_date 是否具备有效校准。

    返回 ``(ok, code, due_date)``：
      · 最新 active 记录（calibrated_at DESC, id DESC）：result='pass' 且
        next_due_at >= at_date 才有效；否则 FAILED / EXPIRED；
      · 无 active 记录：有生效规格且 is_required=false → 放行；
        无规格且 require_spec=True → SPEC_MISSING；否则 REQUIRED。
    """
    if not _present(equipment_id) or conn is None:
        return False, CODE_REQUIRED, None
    try:
        at = _parse_date(at_date, 'at_date')
    except QualityError:
        return False, CODE_DATES_INVALID, None
    rows = _fetch_all(
        conn,
        "SELECT result, next_due_at FROM equipment_calibrations "
        "WHERE equipment_id=? AND status='active' "
        "ORDER BY calibrated_at DESC, id DESC LIMIT 1",
        (equipment_id,))
    if rows:
        row = rows[0]
        result = str(_cell(row, 'result', 0) or '').strip()
        raw_due = _cell(row, 'next_due_at', 1)
        due_text = str(raw_due)[:10] if _present(raw_due) else None
        if result != 'pass':
            return False, CODE_FAILED, due_text
        if due_text is None:
            return False, CODE_FAILED, None
        try:
            due = _parse_date(due_text, 'next_due_at')
        except QualityError:
            return False, CODE_FAILED, due_text
        if due < at:
            return False, CODE_EXPIRED, due_text
        return True, '', due_text

    try:
        spec = resolve_active_spec(conn, equipment_id)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表时不阻断
        logger.debug('[equipment_calibration] 规格解析跳过: %s', exc)
        spec = None
    if spec is None:
        if require_spec:
            return False, CODE_SPEC_MISSING, None
        return False, CODE_REQUIRED, None
    if not _as_bool(spec.get('is_required'), True):
        return True, '', None
    return False, CODE_REQUIRED, None


# ──────────────────────────────────────────────────────────────
# 守卫校验（BO crud_create / crud_update）
# ──────────────────────────────────────────────────────────────

def _kind_enum_codes(conn: Any) -> Optional[set]:
    """读取设备域枚举 equipment_kind 值域；缺字典表/缺枚举类型时返回 None（fail-open）。"""
    try:
        rows = _fetch_all(
            conn,
            "SELECT code FROM enum_values WHERE enum_type_id=? AND is_active=1",
            (EQUIPMENT_KIND_ENUM,))
    except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
        logger.debug('[equipment_calibration] equipment_kind 枚举不可读: %s', exc)
        return None
    if not rows:
        return None
    return {str(_cell(row, 'code', 0)) for row in rows}


def validate_spec_scope(conn: Any, data: Dict[str, Any], *,
                        current_id: Any = None) -> None:
    """校准规格守卫：适用范围二选一 / 周期合法 / 设备类型值域 / 唯一 active 强制规格。"""
    payload = dict(data or {})
    equipment_id = payload.get('equipment_id')
    kind = str(payload.get('equipment_kind') or '').strip()
    has_equipment = _present(equipment_id)
    has_kind = bool(kind)
    if has_equipment and has_kind:
        raise QualityError(CODE_SPEC_SCOPE_INVALID,
                           '设备与设备类型只能填写其一', 'equipment_kind')
    if not has_equipment and not has_kind:
        raise QualityError(CODE_SPEC_SCOPE_INVALID,
                           '设备与设备类型必须填写其一', 'equipment_id')

    if has_equipment:
        if not equipment_exists(conn, equipment_id):
            raise QualityError(CODE_SPEC_SCOPE_INVALID,
                               '设备不存在: %r' % (equipment_id,), 'equipment_id')
    else:
        codes = _kind_enum_codes(conn)
        if codes is not None and kind not in codes:
            raise QualityError(
                CODE_SPEC_SCOPE_INVALID,
                '设备类型不在 equipment_kind 枚举值域: %s' % kind,
                'equipment_kind')

    number = _as_positive_int(payload.get('cycle_value'))
    if number is None or number <= 0:
        raise QualityError(CODE_SPEC_INVALID,
                           '校准周期必须为正整数: %r' % (payload.get('cycle_value'),),
                           'cycle_value')
    unit = str(payload.get('cycle_unit') or '').strip()
    if unit not in CYCLE_UNITS:
        raise QualityError(CODE_SPEC_INVALID,
                           '未知校准周期单位: %r' % (payload.get('cycle_unit'),),
                           'cycle_unit')

    first_due = payload.get('first_due_days')
    if _present(first_due):
        days = _as_positive_int(first_due)
        if days is None or days < 0:
            raise QualityError(CODE_SPEC_INVALID,
                               '首次提醒提前天数必须为非负整数: %r' % (first_due,),
                               'first_due_days')

    status = str(payload.get('status') or 'active').strip()
    if status not in SPEC_STATUSES:
        raise QualityError(CODE_SPEC_INVALID,
                           '未知规格状态: %r' % (payload.get('status'),), 'status')

    required = _as_bool(payload.get('is_required'), True)
    if status != 'active' or not required:
        return

    exclude_id = current_id if _present(current_id) else payload.get('id')
    exclude_id = exclude_id if _present(exclude_id) else -1
    if has_equipment:
        rows = _fetch_all(
            conn,
            "SELECT id FROM equipment_calibration_specs "
            "WHERE equipment_id=? AND status='active' AND is_required=1 "
            "AND id<>? LIMIT 1", (equipment_id, exclude_id))
        field = 'equipment_id'
    else:
        rows = _fetch_all(
            conn,
            "SELECT id FROM equipment_calibration_specs "
            "WHERE equipment_kind=? AND equipment_id IS NULL AND status='active' "
            "AND is_required=1 AND id<>? LIMIT 1", (kind, exclude_id))
        field = 'equipment_kind'
    if rows:
        raise QualityError(
            CODE_SPEC_CONFLICT,
            '同一%s已存在启用的强制校准规格' % (
                '设备' if field == 'equipment_id' else '设备类型'),
            field)


def validate_calibration_dates(conn: Any, data: Dict[str, Any], *,
                               current_id: Any = None) -> None:
    """校准记录守卫：日期有效 / 结论与状态合法 / 设备存在 / 规格匹配 / 同日唯一。"""
    payload = dict(data or {})
    calibrated_at = _parse_date(payload.get('calibrated_at'), 'calibrated_at')
    next_due_at = _parse_date(payload.get('next_due_at'), 'next_due_at')
    if next_due_at <= calibrated_at:
        raise QualityError(CODE_DATES_INVALID,
                           '下次到期日必须晚于校准日期', 'next_due_at')

    result = str(payload.get('result') or '').strip()
    if result not in CALIBRATION_RESULTS:
        raise QualityError(CODE_SPEC_INVALID,
                           '未知校准结论: %r' % (payload.get('result'),), 'result')
    status = str(payload.get('status') or 'active').strip()
    if status not in CALIBRATION_STATUSES:
        raise QualityError(CODE_SPEC_INVALID,
                           '未知校准记录状态: %r' % (payload.get('status'),),
                           'status')

    equipment_id = payload.get('equipment_id')
    if not _present(equipment_id):
        raise QualityError(CODE_EQUIPMENT_NOT_FOUND, '校准设备必填', 'equipment_id')
    if not equipment_exists(conn, equipment_id):
        raise QualityError(CODE_EQUIPMENT_NOT_FOUND,
                           '设备不存在: %r' % (equipment_id,), 'equipment_id')

    spec_id = payload.get('calibration_spec_id')
    if _present(spec_id):
        spec = _get_spec(conn, spec_id)
        if spec is None:
            raise QualityError(CODE_SPEC_MISMATCH,
                               '采用的校准规格不存在: %r' % (spec_id,),
                               'calibration_spec_id')
        spec_equipment = spec.get('equipment_id')
        if _present(spec_equipment):
            if str(spec_equipment) != str(equipment_id):
                raise QualityError(
                    CODE_SPEC_MISMATCH,
                    '所选校准规格不适用于该设备（规格设备=%s）' % spec_equipment,
                    'calibration_spec_id')
        else:
            kind = _equipment_kind(conn, equipment_id)
            spec_kind = str(spec.get('equipment_kind') or '').strip()
            if not kind or kind != spec_kind:
                raise QualityError(
                    CODE_SPEC_MISMATCH,
                    '所选校准规格不适用于该设备类型（规格类型=%s）' % spec_kind,
                    'calibration_spec_id')

    exclude_id = current_id if _present(current_id) else payload.get('id')
    exclude_id = exclude_id if _present(exclude_id) else -1
    rows = _fetch_all(
        conn,
        'SELECT id FROM equipment_calibrations '
        'WHERE equipment_id=? AND calibrated_at=? AND id<>? LIMIT 1',
        (equipment_id, calibrated_at.isoformat(), exclude_id))
    if rows:
        raise QualityError(CODE_DUPLICATE,
                           '同一设备同日已有校准记录', 'calibrated_at')


# ──────────────────────────────────────────────────────────────
# 门禁控制参数与接入（P2-4b / T-Q7b）
# ──────────────────────────────────────────────────────────────

PARAM_REQUIRE = 'quality.inspection.require_equipment_calibration'
PARAM_BLOCK_MODE = 'quality.inspection.calibration_block_mode'
PARAM_GATE_TARGET = 'quality.inspection.calibration_gate_target'
PARAM_REQUIRE_SPEC = 'quality.inspection.calibration_require_spec'
PARAM_INSTRUMENT_KINDS = 'quality.calibration.instrument_kinds'

GATE_TARGETS = ('instrument', 'equipment', 'both', 'none')
BLOCK_MODES = ('block', 'warn')

#: 仅精简夹具（缺 control_parameter_defs 表）兜底；真实库一律读注册表。
_FALLBACK_DEFS = {
    PARAM_REQUIRE: 'false',
    PARAM_BLOCK_MODE: 'block',
    PARAM_GATE_TARGET: 'instrument',
    PARAM_REQUIRE_SPEC: 'true',
    PARAM_INSTRUMENT_KINDS: 'INSPECTION',
}


def _registry_default(conn: Any, code: str) -> str:
    rows = []
    try:
        rows = _fetch_all(
            conn,
            "SELECT default_value FROM control_parameter_defs "
            "WHERE code=? AND status='active'", (code,))
    except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
        logger.debug('[calibration] 参数定义不可读 %s: %s', code, exc)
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
    except Exception as exc:  # noqa: BLE001 - 参数不可读不打断业务
        logger.debug('[calibration] 参数 %s 读取失败，回落默认 %r: %s',
                     code, default, exc)
        raw = default
    value = default if raw is None or (isinstance(raw, str) and not raw.strip()) else raw
    return str(value).strip()


def is_calibration_required(conn: Any, org_id: Any = None) -> bool:
    return _as_bool(_param(conn, PARAM_REQUIRE, org_id), False)


def block_mode(conn: Any, org_id: Any = None) -> str:
    mode = _param(conn, PARAM_BLOCK_MODE, org_id).lower()
    if mode not in BLOCK_MODES:
        logger.warning('[calibration] 非法 calibration_block_mode=%r，回落 block', mode)
        return 'block'
    return mode


def gate_target(conn: Any, org_id: Any = None) -> str:
    target = _param(conn, PARAM_GATE_TARGET, org_id).lower()
    if target not in GATE_TARGETS:
        logger.warning('[calibration] 非法 calibration_gate_target=%r，回落 instrument',
                       target)
        return 'instrument'
    return target


def require_spec(conn: Any, org_id: Any = None) -> bool:
    return _as_bool(_param(conn, PARAM_REQUIRE_SPEC, org_id), True)


def instrument_kinds(conn: Any, org_id: Any = None) -> List[str]:
    raw = _param(conn, PARAM_INSTRUMENT_KINDS, org_id)
    return [part.strip() for part in raw.split(',') if part.strip()]


def _normalize_day(at_date: Any) -> str:
    if at_date in (None, ''):
        return date.today().isoformat()
    if isinstance(at_date, datetime):
        return at_date.date().isoformat()
    if isinstance(at_date, date):
        return at_date.isoformat()
    return str(at_date).strip()[:10]


def _target_pairs(data: Mapping, target: str) -> List[Tuple[str, Any]]:
    pairs: List[Tuple[str, Any]] = []
    if target in ('instrument', 'both') and _present(data.get('instrument_id')):
        pairs.append(('instrument_id', data.get('instrument_id')))
    if target in ('equipment', 'both') and _present(data.get('equipment_id')):
        pairs.append(('equipment_id', data.get('equipment_id')))
    return pairs


def _latest_evidence(conn: Any, equipment_id: Any) -> Optional[Dict[str, Any]]:
    return _row_dict(
        conn,
        "SELECT calibration_no, calibrated_at, next_due_at, result, status "
        "FROM equipment_calibrations WHERE equipment_id=? AND status='active' "
        "ORDER BY calibrated_at DESC, id DESC LIMIT 1",
        (equipment_id,),
        ('calibration_no', 'calibrated_at', 'next_due_at', 'result', 'status'))


def _failure_message(code: str, due_date: Optional[str]) -> str:
    if code == CODE_REQUIRED:
        return '设备缺少有效校准记录（需先登记校准）'
    if code == CODE_EXPIRED:
        return '设备校准已过期（下次到期日 %s）' % (due_date or '')
    if code == CODE_FAILED:
        return '设备最新校准结论不合格/限用'
    if code == CODE_SPEC_MISSING:
        return '设备缺少生效校准规格且无有效校准记录'
    return '设备校准校验未通过（%s）' % code


def evaluate_calibration_gate(conn: Any, data: Mapping, *, at_date: Any = None,
                              org_id: Any = None) -> Dict[str, Any]:
    """评估校准门禁（只读，不抛业务错误）：按 gate_target 取目标并逐一校验。"""
    target = gate_target(conn, org_id)
    day = _normalize_day(at_date)
    pairs = _target_pairs(data, target)
    base = {'required': True, 'passed': True, 'target': target,
            'at_date': day, 'checks': []}
    if not pairs:
        return base
    need_spec = require_spec(conn, org_id)
    for field, equipment_id in pairs:
        ok, code, due = validate_equipment_calibration(
            conn, equipment_id, day, require_spec=need_spec)
        evidence = _latest_evidence(conn, equipment_id) or {}
        check = {'field': field, 'equipment_id': equipment_id, 'ok': ok,
                 'code': code, 'due_date': due, 'evidence': evidence}
        base['checks'].append(check)
        if not ok:
            return dict(base, passed=False, code=code, field=field,
                        message=_failure_message(code, due),
                        equipment_id=equipment_id, evidence=evidence,
                        due_date=due)
    return base


def record_calibration_audit(conn: Any, *, object_type: str, object_id: Any,
                             action: str, actor: Any, result: Mapping,
                             event: str, failure_code: Optional[str] = None) -> bool:
    """门禁命中证据（calibration_no/next_due_at/失败码）写领域审计；失败不阻断业务。"""
    payload = {
        'event': event,
        'target': result.get('target'),
        'at_date': result.get('at_date'),
        'passed': result.get('passed'),
        'failure_code': failure_code or result.get('code'),
        'checks': [
            {'field': c.get('field'), 'equipment_id': c.get('equipment_id'),
             'ok': c.get('ok'), 'code': c.get('code'),
             'due_date': c.get('due_date'),
             'evidence': c.get('evidence') or {}}
            for c in (result.get('checks') or [])
        ],
    }
    try:
        from meta.core.domain_audit import write_domain_audit
        return bool(write_domain_audit(
            conn, object_type, object_id if object_id is not None else 0, action,
            actor=actor, reason=None,
            extra_data={'equipment_calibration_gate': payload},
            source='quality'))
    except Exception as exc:  # noqa: BLE001 - 裸夹具/审计不可用不阻断业务
        logger.debug('[calibration] 审计写入跳过: %s', exc)
        return False


def validate_plan_calibration_gate(conn: Any, data: Mapping,
                                   *, at_date: Any = None) -> Dict[str, Any]:
    """计划保存/批准用校准门禁：开关关闭短路；失败抛 QualityError（400 校验）。"""
    org_id = data.get('org_id')
    if not is_calibration_required(conn, org_id):
        return {'required': False, 'passed': True}
    result = evaluate_calibration_gate(conn, data, at_date=at_date, org_id=org_id)
    if result.get('passed'):
        return result
    logger.warning('[calibration] 计划校准门禁未通过 field=%s code=%s evidence=%s',
                   result.get('field'), result.get('code'),
                   result.get('evidence'))
    raise QualityError(result.get('code') or CODE_REQUIRED,
                       result.get('message') or '设备校准校验未通过',
                       result.get('field') or 'instrument_id')


def enforce_inspection_calibration_gate(conn: Any, data: Mapping, *,
                                        at_date: Any = None, actor: Any = None,
                                        inspection_id: Any = None) -> Dict[str, Any]:
    """建检用校准门禁：block→409 阻断；warn→返回 warn_only 并写审计；关闭短路。"""
    org_id = data.get('org_id')
    if not is_calibration_required(conn, org_id):
        return {'required': False, 'passed': True}
    result = evaluate_calibration_gate(conn, data, at_date=at_date, org_id=org_id)
    if result.get('passed'):
        if result.get('checks'):
            record_calibration_audit(
                conn, object_type='inspection', object_id=inspection_id,
                action='create', actor=actor, result=result, event='gate_pass')
        return result
    mode = block_mode(conn, org_id)
    record_calibration_audit(
        conn, object_type='inspection', object_id=inspection_id,
        action='create', actor=actor, result=result, event='gate_fail',
        failure_code=result.get('code'))
    if mode == 'warn':
        logger.warning('[calibration] 建检校准门禁未通过（warn 仅记录）: %s %s',
                       result.get('code'), result.get('message'))
        return dict(result, warn_only=True)
    logger.warning('[calibration] 建检校准门禁阻断: %s %s',
                   result.get('code'), result.get('message'))
    raise QualityError(result.get('code') or CODE_REQUIRED,
                       result.get('message') or '设备校准校验未通过',
                       result.get('field') or 'instrument_id', status=409)
