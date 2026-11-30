# -*- coding: utf-8 -*-
"""设备运行时只读看板 API（设备运行时 P1 / v414）。

    GET /api/v2/equipment-runtime/board?org_id=&from=&to=   按设备一行的 KPI
    GET /api/v2/equipment-runtime/kpi?equipment_id=&from=&to= 单设备 KPI

口径（`formula_version='p1'`，与 spec §7.2 一致）：
  · 事件区间裁剪到 [from, to]，进行中事件按 min(now, to) 截断；
  · downtime_minutes 按类型拆三块（unplanned / planned / changeover）；
  · mttr = unplanned_minutes / unplanned_events（0 事件 → null）；
  · mtbf = (observed_minutes - unplanned_minutes) / unplanned_events（0 → null）；
  · availability_pct = 1 - unplanned_minutes / observed_minutes（observed ≤ 0 → null）。

只读：不写库，聚合在应用层完成（P1 不做物化）。
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, jsonify, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import require_permission

logger = logging.getLogger(__name__)

equipment_runtime_bp = Blueprint(
    'equipment_runtime', __name__, url_prefix='/api/v2/equipment-runtime')

FORMULA_VERSION = 'p1'

_ds = None


def init_equipment_runtime_ds(data_source=None):
    """测试注入临时数据源；生产懒取 meta 库。"""
    global _ds
    if data_source is not None:
        _ds = data_source
    elif _ds is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        _ds = get_data_source('sqlite', database=get_meta_db_path())
    return _ds


def _get_ds():
    return init_equipment_runtime_ds()


# --------------------------------------------------------------------- 时间
def _parse_dt(value: Any, field: str) -> datetime:
    """解析 `YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM:SS`；非法值抛 ValueError。"""
    if value is None or str(value).strip() == '':
        raise ValueError('缺少 {0}'.format(field))
    text = str(value).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError('{0} 格式非法：{1}（应为 YYYY-MM-DD[ HH:MM:SS]）'.format(field, text))


def _window() -> Tuple[datetime, datetime]:
    """默认当月 1 日 00:00 至当前时刻。"""
    now = datetime.now().replace(microsecond=0)
    raw_from = request.args.get('from')
    raw_to = request.args.get('to')
    start = _parse_dt(raw_from, 'from') if raw_from else \
        datetime(now.year, now.month, 1)
    end = _parse_dt(raw_to, 'to') if raw_to else now
    if end < start:
        raise ValueError('to 不能早于 from')
    return start, end


def _fmt(dt: datetime) -> str:
    return dt.strftime('%Y-%m-%d %H:%M:%S')


# --------------------------------------------------------------------- 聚合
def _clip_minutes(start_at: Any, end_at: Any, window_from: datetime,
                  window_to: datetime) -> Optional[float]:
    """事件与窗口交集分钟数；无交集返回 None。"""
    if not start_at:
        return None
    try:
        start = _parse_dt(start_at, 'start_at')
    except ValueError:
        return None
    end = None
    if end_at:
        try:
            end = _parse_dt(end_at, 'end_at')
        except ValueError:
            return None
    else:
        end = datetime.now().replace(microsecond=0)
    left = max(start, window_from)
    right = min(end, window_to)
    if right <= left:
        return None
    return (right - left).total_seconds() / 60.0


def _empty_kpi(observed_minutes: float) -> Dict[str, Any]:
    return {
        'downtime_minutes': 0.0,
        'unplanned_minutes': 0.0,
        'planned_minutes': 0.0,
        'changeover_minutes': 0.0,
        'event_count': 0,
        'unplanned_events': 0,
        'mttr_minutes': None,
        'mtbf_minutes': None,
        'availability_pct': None,
        'observed_minutes': round(observed_minutes, 2),
    }


def _compute_kpi(rows: List[Dict[str, Any]], window_from: datetime,
                 window_to: datetime) -> Dict[str, Any]:
    observed = (window_to - window_from).total_seconds() / 60.0
    kpi = _empty_kpi(observed)
    for row in rows:
        minutes = _clip_minutes(row.get('start_at'), row.get('end_at'),
                                window_from, window_to)
        if minutes is None:
            continue
        kpi['event_count'] += 1
        kpi['downtime_minutes'] += minutes
        kind = row.get('downtime_type')
        if kind == 'unplanned':
            kpi['unplanned_minutes'] += minutes
            kpi['unplanned_events'] += 1
        elif kind == 'planned':
            kpi['planned_minutes'] += minutes
        elif kind == 'changeover':
            kpi['changeover_minutes'] += minutes

    events = kpi['unplanned_events']
    if events:
        kpi['mttr_minutes'] = round(kpi['unplanned_minutes'] / events, 2)
        kpi['mtbf_minutes'] = round(
            (observed - kpi['unplanned_minutes']) / events, 2)
    if observed > 0:
        kpi['availability_pct'] = round(
            (1 - kpi['unplanned_minutes'] / observed) * 100, 2)
    for key in ('downtime_minutes', 'unplanned_minutes',
                'planned_minutes', 'changeover_minutes'):
        kpi[key] = round(kpi[key], 2)
    return kpi


def _downtime_rows(equipment_ids: List[Any], window_from: datetime,
                   window_to: datetime) -> Dict[Any, List[Dict[str, Any]]]:
    """窗口内与设备相关的停机事件（含进行中），按 equipment_id 分组。"""
    if not equipment_ids:
        return {}
    placeholders = ','.join('?' for _ in equipment_ids)
    sql = (
        'SELECT id, downtime_no, equipment_id, start_at, end_at, '
        'downtime_type, reason_code, reason_name, source, work_order_id '
        'FROM equipment_downtimes '
        'WHERE equipment_id IN ({0}) '
        '  AND start_at < ? '
        '  AND (end_at IS NULL OR end_at > ?) '
        'ORDER BY start_at ASC'
    ).format(placeholders)
    params = list(equipment_ids) + [_fmt(window_to), _fmt(window_from)]
    grouped: Dict[Any, List[Dict[str, Any]]] = {eq: [] for eq in equipment_ids}
    for row in _get_ds().query(sql, params):
        grouped.setdefault(row.get('equipment_id'), []).append(row)
    return grouped


def _open_downtime(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """取当前进行中的停机（end_at 为空），带已持续分钟。"""
    for row in rows:
        if not row.get('end_at'):
            minutes = _clip_minutes(row.get('start_at'), None,
                                    _parse_dt(row.get('start_at'), 'start_at'),
                                    datetime.now().replace(microsecond=0))
            item = dict(row)
            item['elapsed_minutes'] = round(minutes or 0.0, 2)
            return item
    return None


def _equipment_rows(org_id: Optional[Any],
                    equipment_id: Optional[Any] = None) -> List[Dict[str, Any]]:
    sql = ('SELECT id, equipment_no, name, operational_status, org_id '
           'FROM equipment')
    clauses: List[str] = []
    params: List[Any] = []
    if equipment_id is not None:
        clauses.append('id = ?')
        params.append(equipment_id)
    if org_id is not None and str(org_id).strip() != '':
        clauses.append('org_id = ?')
        params.append(org_id)
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    sql += ' ORDER BY equipment_no ASC'
    return _get_ds().query(sql, params)


# --------------------------------------------------------------------- 路由
@equipment_runtime_bp.route('/board', methods=['GET'])
@require_permission('equipment_runtime:read')
def equipment_runtime_board():
    """按设备一行：当前状态 / 进行中停机 / 区间 KPI。"""
    try:
        window_from, window_to = _window()
    except ValueError as error:
        return error_response(str(error), code='INVALID_ARGUMENT')

    org_id = request.args.get('org_id')
    try:
        equipments = _equipment_rows(org_id)
    except Exception:  # noqa: BLE001 - 表未就绪时返回空列表，不阻断页面
        logger.warning('设备运行时看板查询失败', exc_info=True)
        return jsonify({'success': True, 'data': {
            'items': [], 'total': 0, 'from': _fmt(window_from),
            'to': _fmt(window_to), 'formula_version': FORMULA_VERSION}})

    grouped = _downtime_rows([row['id'] for row in equipments],
                             window_from, window_to)
    items: List[Dict[str, Any]] = []
    for equipment in equipments:
        rows = grouped.get(equipment['id'], [])
        kpi = _compute_kpi(rows, window_from, window_to)
        item = {
            'equipment_id': equipment['id'],
            'equipment_no': equipment.get('equipment_no'),
            'name': equipment.get('name'),
            'org_id': equipment.get('org_id'),
            'operational_status': equipment.get('operational_status'),
            'open_downtime': _open_downtime(rows),
        }
        item.update(kpi)
        items.append(item)

    return jsonify({'success': True, 'data': {
        'items': items,
        'total': len(items),
        'from': _fmt(window_from),
        'to': _fmt(window_to),
        'formula_version': FORMULA_VERSION,
    }})


@equipment_runtime_bp.route('/kpi', methods=['GET'])
@require_permission('equipment_runtime:read')
def equipment_runtime_kpi():
    """单设备 KPI（空设备 → INVALID_ARGUMENT；设备不存在 → 404）。"""
    try:
        window_from, window_to = _window()
    except ValueError as error:
        return error_response(str(error), code='INVALID_ARGUMENT')

    raw_id = request.args.get('equipment_id')
    if raw_id is None or str(raw_id).strip() == '':
        return error_response('缺少 equipment_id', code='INVALID_ARGUMENT')
    try:
        equipment_id = int(raw_id)
    except (TypeError, ValueError):
        return error_response('equipment_id 必须是整数', code='INVALID_ARGUMENT')

    try:
        equipments = _equipment_rows(None, equipment_id)
    except Exception:  # noqa: BLE001 - 表未就绪时按不存在处理
        logger.warning('设备运行时 KPI 查询失败', exc_info=True)
        return error_response('设备不存在：{0}'.format(equipment_id),
                              code='EQUIPMENT_NOT_FOUND', status=404)
    if not equipments:
        return error_response('设备不存在：{0}'.format(equipment_id),
                              code='EQUIPMENT_NOT_FOUND', status=404)

    equipment = equipments[0]
    rows = _downtime_rows([equipment_id], window_from, window_to).get(
        equipment_id, [])
    data = {
        'equipment_id': equipment_id,
        'equipment_no': equipment.get('equipment_no'),
        'name': equipment.get('name'),
        'operational_status': equipment.get('operational_status'),
        'open_downtime': _open_downtime(rows),
        'from': _fmt(window_from),
        'to': _fmt(window_to),
        'formula_version': FORMULA_VERSION,
    }
    data.update(_compute_kpi(rows, window_from, window_to))
    return ok(data)


@equipment_runtime_bp.route('/groups/<int:group_id>/kpi', methods=['GET'])
@require_permission('equipment_runtime:read')
def equipment_group_kpi(group_id):
    """资源组（产线/工作中心）区间并集可用率（P2 §5.4，formula_version=p2_group）。"""
    try:
        window_from, window_to = _window()
    except ValueError as error:
        return error_response(str(error), code='INVALID_ARGUMENT')

    from meta.services.equipment_group_runtime_service import (
        EquipmentGroupRuntimeService,
        GroupRuntimeError,
    )

    service = EquipmentGroupRuntimeService(_get_ds())
    try:
        data = service.kpi(group_id, _fmt(window_from), _fmt(window_to))
    except GroupRuntimeError as error:
        return error_response(str(error), code=error.code,
                              status=error.status,
                              details=error.details or None)
    return ok(data)