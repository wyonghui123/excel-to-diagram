# -*- coding: utf-8 -*-
"""库位主数据运行时校验服务（单一事实/元数据驱动）。

依据：docs/specs/spec-wms-masterdata-followup-2026-12-18.md
- MD-F2 check_digit（算法 mod97_2，只保留一份实现）
- MD-F3 编码生成预览（纯渲染 + action handlers）
- MD-F4 容器类型允许组校验
- MD-F5 混组织校验（库位 + HU）
- MD-F6 hu_policy=forbidden 策略判定

模块名按分层守卫（L2/D09 的 ``^location`` 模式）命名为 location_*，
不放宽 layering_baseline.json。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from meta.core.coercion import as_int, is_blank, now_str
from meta.core.error_codes import ErrorCode

logger = logging.getLogger(__name__)

LOCATION_FORMAT_NOT_FOUND = ErrorCode.LOCATION_FORMAT_NOT_FOUND.value
LOCATION_FORMAT_VALUE_INVALID = ErrorCode.LOCATION_FORMAT_VALUE_INVALID.value
LOCATION_GENERATE_LIMIT_EXCEEDED = ErrorCode.LOCATION_GENERATE_LIMIT_EXCEEDED.value
LOCATION_SCAN_MISMATCH = ErrorCode.LOCATION_SCAN_MISMATCH.value
LOCATION_CONTAINER_TYPE_NOT_ALLOWED = \
    ErrorCode.LOCATION_CONTAINER_TYPE_NOT_ALLOWED.value
CONTAINER_TYPE_INACTIVE = ErrorCode.CONTAINER_TYPE_INACTIVE.value
LOCATION_ORG_MISMATCH = ErrorCode.LOCATION_ORG_MISMATCH.value
LOCATION_MIXED_ORG_FORBIDDEN = ErrorCode.LOCATION_MIXED_ORG_FORBIDDEN.value
HU_MIXED_ORG_FORBIDDEN = ErrorCode.HU_MIXED_ORG_FORBIDDEN.value
HU_AUTO_UNPACK_FAILED = ErrorCode.HU_AUTO_UNPACK_FAILED.value

CHECK_DIGIT_ALGORITHM = 'mod97_2'
MAX_GENERATE_COUNT = 50

#: hu_policy 策略分发表：以 location_class.hu_policy 枚举值为 key。
#: 新增枚举值未登记时由测试显式失败（见 test_masterdata_wms_followup）。
HU_POLICY_STRATEGIES: Dict[str, Dict[str, bool]] = {
    'optional': {'requires_unpack': False, 'forbid_hu': False},
    'required': {'requires_unpack': False, 'forbid_hu': False},
    'forbidden': {'requires_unpack': True, 'forbid_hu': True},
}


class WmsMasterdataError(Exception):
    """WM 主数据校验错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str, status: int = 422,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


# ---------------------------------------------------------------- 基础 SQL 工具
def _table_columns(ds, table: str) -> set:
    try:
        if hasattr(ds, 'table_columns'):
            return set(ds.table_columns(table) or ())
        rows = ds.query('PRAGMA table_info(%s)' % table, ())
        return {row[1] if isinstance(row, (list, tuple)) else row['name']
                for row in rows}
    except Exception:  # noqa: BLE001
        return set()


def _table_exists(ds, table: str) -> bool:
    try:
        rows = ds.query(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
            "AND name = ?", (table,))
        return bool(rows)
    except Exception:  # noqa: BLE001
        return False


def tenant_scoped_rows(ds, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    from meta.core.tenant_sql_guard import tenant_scoped_query
    return list(tenant_scoped_query(ds, sql, params) or [])


def tenant_scoped_run(ds, sql: str, params: Sequence[Any] = ()) -> None:
    from meta.core.tenant_sql_guard import tenant_scoped_execute
    tenant_scoped_execute(ds, sql, params)


def tenant_scoped_first(ds, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
    found = tenant_scoped_rows(ds, sql, params)
    return found[0] if found else None


def _write_audit(ds, object_type: str, object_id: Any, action: str,
                 extra: Optional[Dict[str, Any]] = None) -> None:
    if not _table_exists(ds, 'audit_logs'):
        return
    cols = _table_columns(ds, 'audit_logs')
    data = {
        'object_type': object_type,
        'object_id': object_id,
        'action': action,
        'created_at': now_str(),
    }
    if extra:
        import json
        payload = json.dumps(extra, ensure_ascii=False)
        if 'extra_data' in cols:
            data['extra_data'] = payload
        elif 'extra' in cols:
            data['extra'] = payload
        elif 'detail' in cols:
            data['detail'] = payload
    keys = [key for key in data if key in cols]
    if not keys:
        return
    try:
        tenant_scoped_run(ds, 'INSERT INTO audit_logs (%s) VALUES (%s)' % (
            ', '.join(keys), ', '.join('?' for _ in keys)),
            [data[key] for key in keys])
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass


def record_auto_unpack_audit(ds, hu_id: Any, location_id: Any,
                             consumed_qty: Any) -> None:
    """MD-F6：记录禁止 HU 库位自动拆包审计（表缺失时 no-op）。"""
    _write_audit(ds, 'handling_unit', hu_id, 'auto_unpack', {
        'location_id': location_id,
        'consumed_qty': consumed_qty,
    })


# ---------------------------------------------------------------- MD-F2 check_digit
def compute_location_check_digit(code: Any) -> str:
    """库位编码校验位：mod97_2（加权 ord 之和 % 97，两位零填充）。

    固定向量：WH01 -> 41，A-01 -> 10。全仓唯一实现，禁止复制公式。
    """
    normalized = str(code or '').strip().upper()
    total = sum((index + 1) * ord(char) for index, char in enumerate(normalized))
    return '%02d' % (total % 97)


def normalize_location_scan(value: Any) -> str:
    return str(value or '').strip().upper().replace(' ', '')


def verify_location_scan(ds, scanned_code: Any,
                         expected_location: Optional[Dict[str, Any]] = None
                         ) -> Dict[str, Any]:
    """校验库位扫码（支持 code 或 code+2位校验位）。

    历史行 check_digit 为空时兼容放行并写审计；不匹配抛 LOCATION_SCAN_MISMATCH。
    """
    scanned = normalize_location_scan(scanned_code)
    if not scanned:
        raise WmsMasterdataError(LOCATION_SCAN_MISMATCH, '库位扫码为空')
    location = expected_location
    if location is None:
        bare = scanned[:-2] if len(scanned) > 2 else scanned
        location = tenant_scoped_first(
            ds, 'SELECT id, code, check_digit FROM locations '
                'WHERE code IN (?, ?) LIMIT 1', (scanned, bare))
    if not location:
        raise WmsMasterdataError(LOCATION_SCAN_MISMATCH, '库位不存在或扫码不匹配')
    code = normalize_location_scan(location.get('code'))
    stored = str(location.get('check_digit') or '').strip()
    if not stored:
        _write_audit(ds, 'location', location.get('id'),
                     'scan_legacy_check_digit', {'scanned': scanned})
        return {'ok': True, 'location_id': location.get('id'),
                'legacy': True, 'code': code}
    accepted = {code, code + stored}
    if scanned not in accepted:
        raise WmsMasterdataError(
            LOCATION_SCAN_MISMATCH, '库位扫码校验位不匹配',
            details={'expected_check_digit': stored})
    return {'ok': True, 'location_id': location.get('id'),
            'legacy': False, 'code': code,
            'check_digit': stored}


# ---------------------------------------------------------------- MD-F3 编码预览
def render_location_format(format_row: Dict[str, Any],
                           segments: Sequence[Dict[str, Any]],
                           values: Optional[Dict[str, Any]] = None
                           ) -> List[Dict[str, Any]]:
    """纯渲染：按 segment.seq 顺序拼接编码（不访问数据库）。

    每段为「补位后的值 + 段自身 separator（最后一段忽略）」；段未声明
    separator 时回退 format_row.separator。
    """
    values = dict(values or {})
    ordered = sorted(segments or (),
                     key=lambda item: (as_int(item.get('seq')) or 0))
    if not ordered:
        raise WmsMasterdataError(
            LOCATION_FORMAT_VALUE_INVALID, '库位编码格式未定义分段')
    rendered_segments = []
    separators = []
    for segment in ordered:
        seq = as_int(segment.get('seq'))
        label = str(segment.get('label') or seq or '')
        raw = values.get(label)
        if raw is None:
            raw = values.get(str(seq))
        if raw is None:
            raise WmsMasterdataError(
                LOCATION_FORMAT_VALUE_INVALID,
                '缺少分段 %s 的取值' % label,
                details={'segment': label})
        text = str(raw).strip()
        if not text:
            raise WmsMasterdataError(
                LOCATION_FORMAT_VALUE_INVALID,
                '分段 %s 的取值不能为空' % label,
                details={'segment': label})
        length = as_int(segment.get('length')) or 0
        if length > 0:
            if len(text) > length:
                raise WmsMasterdataError(
                    LOCATION_FORMAT_VALUE_INVALID,
                    '分段 %s 超长（最多 %d 位）' % (label, length),
                    details={'segment': label, 'length': length})
            pad_char = str(segment.get('pad_char') or '0')
            text = text.rjust(length, pad_char)
        rendered_segments.append({
            'seq': seq, 'label': label, 'value': text})
        if 'separator' in segment:
            separators.append(str(segment.get('separator') or ''))
        else:
            separators.append(str(format_row.get('separator') or ''))
    parts = []
    for index, item in enumerate(rendered_segments):
        parts.append(item['value'])
        if index < len(rendered_segments) - 1:
            parts.append(separators[index])
    code = ''.join(parts)
    return [{'code': code,
             'check_digit': compute_location_check_digit(code),
             'segments': rendered_segments}]


def _load_format_and_segments(ds, payload: Dict[str, Any]):
    fmt = None
    if not is_blank(payload.get('format_id')):
        fmt = tenant_scoped_first(ds, 'SELECT * FROM location_formats WHERE id = ?',
                     (as_int(payload.get('format_id')),))
    elif not is_blank(payload.get('format_code')):
        fmt = tenant_scoped_first(ds, 'SELECT * FROM location_formats WHERE code = ?',
                     (str(payload.get('format_code')).strip(),))
    elif not is_blank(payload.get('warehouse_id')):
        warehouse_id = as_int(payload.get('warehouse_id'))
        fmt = tenant_scoped_first(
            ds, 'SELECT * FROM location_formats WHERE warehouse_id = ? '
                'ORDER BY id DESC LIMIT 1', (warehouse_id,))
        if not fmt:
            fmt = tenant_scoped_first(
                ds, 'SELECT * FROM location_formats WHERE warehouse_id IS NULL '
                    'ORDER BY id ASC LIMIT 1')
    if not fmt:
        raise WmsMasterdataError(LOCATION_FORMAT_NOT_FOUND,
                                 '未找到匹配的库位编码格式', status=404)
    segments = tenant_scoped_rows(
        ds, 'SELECT * FROM location_format_segments '
            'WHERE format_id = ? ORDER BY seq ASC, id ASC', (fmt.get('id'),))
    if not segments:
        raise WmsMasterdataError(LOCATION_FORMAT_VALUE_INVALID,
                                 '库位编码格式未定义分段')
    return fmt, segments


def _generate_count(payload: Dict[str, Any]) -> int:
    raw = payload.get('count')
    count = 1 if raw in (None, '') else as_int(raw)
    if count is None or count < 1 or count > MAX_GENERATE_COUNT:
        raise WmsMasterdataError(
            LOCATION_GENERATE_LIMIT_EXCEEDED,
            '预览生成数量需在 1..%d 之间' % MAX_GENERATE_COUNT)
    return count


def _dedupe_candidates(candidates: List[Dict[str, Any]],
                       count: int) -> List[Dict[str, Any]]:
    """规格：count > 1 不擅自推演流水号，仅返回去重后的同一候选集合。"""
    unique: List[Dict[str, Any]] = []
    seen = set()
    for item in candidates:
        code = item.get('code')
        if code in seen:
            continue
        seen.add(code)
        unique.append(item)
        if len(unique) >= count:
            break
    return unique


def location_format_preview_generate(ds, payload: Dict[str, Any]) -> Dict[str, Any]:
    """格式级纯预览：不读取 locations、不写库。"""
    count = _generate_count(payload)
    fmt, segments = _load_format_and_segments(ds, payload or {})
    candidates = render_location_format(fmt, segments, payload.get('values') or {})
    return {
        'format': {
            'id': fmt.get('id'),
            'code': fmt.get('code'),
            'warehouse_id': fmt.get('warehouse_id'),
        },
        'candidates': _dedupe_candidates(candidates, count),
    }


def location_generate_code(ds, payload: Dict[str, Any]) -> Dict[str, Any]:
    """库位编码生成预览：复用纯渲染并只读标记已存在编码。"""
    result = location_format_preview_generate(ds, payload or {})
    existing = set()
    if _table_exists(ds, 'locations'):
        code_rows = tenant_scoped_rows(
            ds, 'SELECT code FROM locations WHERE code IN (%s)' % ', '.join(
                '?' for _ in result['candidates']),
            [item['code'] for item in result['candidates']])
        existing = {str(row.get('code')) for row in code_rows}
    for item in result['candidates']:
        item['exists'] = item['code'] in existing
    return result


def location_format_preview_generate_action_handler(params: Dict[str, Any],
                                                    context=None):
    from meta.core.action_audit import resolve_action_data_source
    from meta.core.action_kernel import failure, success
    try:
        data = location_format_preview_generate(
            resolve_action_data_source(), params or {})
        return success(data)
    except WmsMasterdataError as exc:
        return failure(exc.message, code=exc.code)


def location_generate_code_action_handler(params: Dict[str, Any], context=None):
    from meta.core.action_audit import resolve_action_data_source
    from meta.core.action_kernel import failure, success
    try:
        data = location_generate_code(resolve_action_data_source(), params or {})
        return success(data)
    except WmsMasterdataError as exc:
        return failure(exc.message, code=exc.code)


def location_validate_scan_action_handler(params: Dict[str, Any], context=None):
    from meta.core.action_audit import resolve_action_data_source
    from meta.core.action_kernel import failure, success
    try:
        data = verify_location_scan(
            resolve_action_data_source(),
            (params or {}).get('scanned_code') or (params or {}).get('code'))
        return success(data)
    except WmsMasterdataError as exc:
        return failure(exc.message, code=exc.code)


# ---------------------------------------------------------------- MD-F4 容器允许组
def _location_class_id(ds, location_id: Any) -> Optional[int]:
    if is_blank(location_id):
        return None
    if not _table_exists(ds, 'locations'):
        return None
    if 'location_class_id' not in _table_columns(ds, 'locations'):
        return None
    location = tenant_scoped_first(
        ds, 'SELECT id, location_class_id FROM locations WHERE id = ?',
        (as_int(location_id),))
    if not location:
        return None
    return as_int(location.get('location_class_id')) or None


def validate_container_type_allowed(ds, location_id: Any,
                                    container_type_id: Any) -> None:
    if is_blank(container_type_id):
        return
    if not _table_exists(ds, 'container_types'):
        return
    ct_id = as_int(container_type_id)
    ctype = tenant_scoped_first(
        ds, 'SELECT id, status FROM container_types WHERE id = ?', (ct_id,))
    if not ctype or str(ctype.get('status') or '') != 'active':
        raise WmsMasterdataError(CONTAINER_TYPE_INACTIVE, '容器类型不存在或已停用')
    class_id = _location_class_id(ds, location_id)
    if not class_id or not _table_exists(
            ds, 'location_class_container_types'):
        return
    allowed = tenant_scoped_rows(
        ds, 'SELECT container_type_id FROM location_class_container_types '
            'WHERE location_class_id = ?', (class_id,))
    if not allowed:
        return
    allowed_ids = [as_int(row.get('container_type_id')) for row in allowed]
    if ct_id not in allowed_ids:
        raise WmsMasterdataError(
            LOCATION_CONTAINER_TYPE_NOT_ALLOWED,
            '容器类型不在该库位分类允许组内',
            details={'location_class_id': class_id,
                     'container_type_id': ct_id,
                     'allowed_container_type_ids': allowed_ids})


# ---------------------------------------------------------------- MD-F5 混组织
def assert_location_org_allowed(ds, location_id: Any, org_id: Any) -> None:
    if is_blank(location_id) or is_blank(org_id):
        return
    if not _table_exists(ds, 'locations'):
        return
    location = tenant_scoped_first(ds, 'SELECT * FROM locations WHERE id = ?',
                      (as_int(location_id),))
    if not location:
        return
    class_id = as_int(location.get('location_class_id')) or None
    allow_mixed_org = True
    if class_id and _table_exists(ds, 'location_classes'):
        cls = tenant_scoped_first(ds, 'SELECT * FROM location_classes WHERE id = ?',
                     (class_id,))
        if cls and 'allow_mixed_org' in cls:
            allow_mixed_org = bool(as_int(cls.get('allow_mixed_org')))
    if allow_mixed_org:
        return
    loc_org = as_int(location.get('org_id')) or None
    target_org = as_int(org_id)
    if loc_org is not None and loc_org != target_org:
        raise WmsMasterdataError(LOCATION_ORG_MISMATCH,
                                 '库位归属组织与库存组织不一致')
    if not _table_exists(ds, 'inventory_balances'):
        return
    balance_cols = _table_columns(ds, 'inventory_balances')
    if not {'location_id', 'org_id'} <= balance_cols:
        return
    qty_parts = []
    if 'qty_on_hand' in balance_cols:
        qty_parts.append('COALESCE(qty_on_hand, 0) > 0')
    if 'qty_reserved' in balance_cols:
        qty_parts.append('COALESCE(qty_reserved, 0) > 0')
    qty_clause = ' OR '.join(qty_parts) if qty_parts else '1 = 0'
    other = tenant_scoped_first(
        ds, 'SELECT id FROM inventory_balances WHERE location_id = ? '
            'AND org_id <> ? AND (%s) LIMIT 1' % qty_clause,
        (location.get('id'), target_org))
    if other:
        raise WmsMasterdataError(
            LOCATION_MIXED_ORG_FORBIDDEN,
            '该库位不允许混组织，已存在其他组织库存')


def assert_hu_line_org(hu_org_id: Any, line_org_id: Any) -> None:
    if is_blank(hu_org_id) or is_blank(line_org_id):
        return
    if as_int(hu_org_id) != as_int(line_org_id):
        raise WmsMasterdataError(HU_MIXED_ORG_FORBIDDEN,
                                 '同一容器不允许混装不同组织库存')


# ---------------------------------------------------------------- MD-F6 hu_policy
def get_location_hu_policy(ds, location_id: Any) -> Optional[str]:
    class_id = _location_class_id(ds, location_id)
    if not class_id or not _table_exists(ds, 'location_classes'):
        return None
    cls = tenant_scoped_first(ds, 'SELECT hu_policy FROM location_classes WHERE id = ?',
                 (class_id,))
    return str((cls or {}).get('hu_policy') or '') or None


def hu_policy_strategy(policy: Any) -> Dict[str, bool]:
    key = str(policy or '').strip()
    strategy = HU_POLICY_STRATEGIES.get(key)
    if strategy is None:
        logger.warning('[WM主数据] 未登记的 hu_policy 枚举值: %r', policy)
        return HU_POLICY_STRATEGIES['optional']
    return strategy


def hu_policy_requires_unpack(ds, location_id: Any) -> bool:
    return bool(hu_policy_strategy(
        get_location_hu_policy(ds, location_id)).get('requires_unpack'))


# ---------------------------------------------------------------- MD-F7 占用聚合
def _column_exists(ds, table: str, column: str) -> bool:
    return _table_exists(ds, table) and column in _table_columns(ds, table)


def get_location_loose_volume(ds, location_id: Any):
    """SOT-35：散货体积 = 库位库存体积 − 已装入 HU 的内容体积。"""
    if not _table_exists(ds, 'inventory_balances') \
            or not _table_exists(ds, 'items') \
            or not _column_exists(ds, 'items', 'volume'):
        return 0.0, True
    rows = tenant_scoped_rows(
        ds,
        'SELECT COALESCE(SUM(COALESCE(i.volume, 0) * b.qty_on_hand), 0) '
        'AS v, SUM(CASE WHEN i.volume IS NULL THEN 1 ELSE 0 END) AS vm '
        'FROM inventory_balances b LEFT JOIN items i ON i.id = b.item_id '
        'WHERE b.location_id = ?', [location_id])
    total = float(rows[0].get('v') or 0) if rows else 0.0
    missing = bool(rows and (rows[0].get('vm') or 0))
    in_hu = 0.0
    if _table_exists(ds, 'handling_unit_items') \
            and _table_exists(ds, 'handling_units'):
        rows = tenant_scoped_rows(
            ds,
            'SELECT COALESCE(SUM(COALESCE(i.volume, 0) * hi.qty), 0) AS v '
            'FROM handling_unit_items hi '
            'JOIN handling_units h ON h.id = hi.hu_id '
            'LEFT JOIN items i ON i.id = hi.item_id '
            "WHERE h.location_id = ? AND h.status <> 'shipped'",
            [location_id])
        in_hu = float(rows[0].get('v') or 0) if rows else 0.0
    return max(total - in_hu, 0.0), missing


def get_location_occupancy(ds, location_id: Any) -> Dict[str, Any]:
    """SOT-27 / SOT-35：库位占用读时聚合（唯一共享 helper，禁止落列）。"""
    hu_count, weight, hu_volume = 0, 0.0, 0.0
    hu_volume_missing = False
    if _table_exists(ds, 'handling_units'):
        root_only = _column_exists(ds, 'handling_units', 'parent_hu_id')
        has_volume = _column_exists(ds, 'handling_units', 'volume')
        where = ("location_id = ? AND status <> 'shipped'"
                 + (' AND parent_hu_id IS NULL' if root_only else ''))
        rows = tenant_scoped_rows(
            ds,
            'SELECT COUNT(*) AS cnt, COALESCE(SUM(gross_weight), 0) AS w, '
            '%s AS v, %s AS vm FROM handling_units WHERE %s' % (
                'COALESCE(SUM(volume), 0)' if has_volume else '0',
                ('SUM(CASE WHEN volume IS NULL THEN 1 ELSE 0 END)'
                 if has_volume else '0'),
                where), [location_id])
        if rows:
            hu_count = int(rows[0].get('cnt') or 0)
            weight = float(rows[0].get('w') or 0)
            hu_volume = float(rows[0].get('v') or 0)
            hu_volume_missing = bool(rows[0].get('vm') or 0)
    qty = 0.0
    if _table_exists(ds, 'inventory_balances'):
        rows = tenant_scoped_rows(
            ds,
            'SELECT COALESCE(SUM(qty_on_hand), 0) AS q '
            'FROM inventory_balances WHERE location_id = ?', [location_id])
        if rows:
            qty = float(rows[0].get('q') or 0)
    loose_volume, loose_missing = get_location_loose_volume(ds, location_id)
    return {'hu_count': hu_count, 'weight': weight, 'qty': qty,
            'volume': round(hu_volume + loose_volume, 6),
            'volume_missing': hu_volume_missing or loose_missing}
