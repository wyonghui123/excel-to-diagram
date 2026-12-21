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
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.services.quality_decision import QualityError

logger = logging.getLogger(__name__)

CYCLE_UNITS = ('day', 'week', 'month', 'year')
SPEC_STATUSES = ('active', 'inactive')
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
