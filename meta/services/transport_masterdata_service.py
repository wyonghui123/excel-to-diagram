# -*- coding: utf-8 -*-
"""TM 主数据读取/解析唯一服务（SSOT S1/S3）。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md §2.7 / MD-T3~MD-T9。

所有权（增量扩展，不新建第二个同职责模块）：
  MD-T3：resolve_carrier / resolve_carrier_fields /
         validate_rate_carrier_party_consistency
  MD-T4：resolve_lane
  MD-T6：get_equipment_group
  MD-T7：get_carrier_eligibility
  MD-T9：get_active_mode / resolve_service / assert_carrier_supports_mode
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from meta.core import carrier_ref
from meta.core.date_windows import is_within, normalize_date
from meta.core.tenant_sql_guard import tenant_scoped_query

logger = logging.getLogger(__name__)

#: 线路解析层级权重（SSOT：固定常量，越小越优先）
LANE_LEVEL_RANK = {
    'location': 1,
    'postal5': 2,
    'postal3': 3,
    'city': 4,
    'state': 5,
    'zone': 6,
    'country': 7,
}

LANE_FIELDS = (
    'id', 'code', 'from_level', 'from_code', 'to_level', 'to_code',
    'transport_mode_id', 'service_id', 'distance_km', 'distance_source',
    'valid_from', 'valid_to', 'status')

MODE_FIELDS = (
    'id', 'code', 'name', 'mode_group', 'status', 'sort_order', 'description')

SERVICE_FIELDS = (
    'id', 'code', 'name', 'transport_mode_id', 'carrier_id', 'transit_days',
    'transit_hours', 'cutoff_time', 'calendar_id', 'status', 'description')


def _safe_query(ds, sql: str, params: list):
    if ds is None:
        return []
    try:
        return list(tenant_scoped_query(ds, sql, params) or [])
    except Exception:  # noqa: BLE001 - 表缺失/精简夹具 fail-open
        return []


class TransportMasterdataService:
    """运输主数据解析 / 校验服务（唯一入口）。"""

    def __init__(self, data_source=None):
        self.ds = data_source

    # ------------------------------------------------------------ MD-T3
    def resolve_carrier(self, *, carrier_id: Any = None, party_id: Any = None,
                        carrier_name: Any = None,
                        require_active: bool = True) -> Optional[Dict[str, Any]]:
        """按优先级解析唯一承运商（carrier_id → party_id → carrier_name）。"""
        return carrier_ref.resolve_carrier(
            self.ds, carrier_id=carrier_id, party_id=party_id,
            carrier_name=carrier_name, require_active=require_active)

    def resolve_carrier_fields(self, *, carrier_id: Any = None,
                               party_id: Any = None, carrier_name: Any = None,
                               require_active: bool = False) -> Dict[str, Any]:
        """解析并返回权威承运商三字段快照（唯一 helper）。"""
        return carrier_ref.resolve_carrier_fields(
            self.ds, carrier_id=carrier_id, party_id=party_id,
            carrier_name=carrier_name, require_active=require_active)

    def validate_rate_carrier_party_consistency(
            self, rate_table_party_id: Any, carrier_id: Any) -> None:
        """校验 rate_tables.party_id 与运价键 carrier_id 一致（不一致抛 ValueError）。"""
        carrier_ref.validate_rate_carrier_party_consistency(
            self.ds, rate_table_party_id, carrier_id)

    # ------------------------------------------------------------ MD-T6
    def get_equipment_group(self, *, group_id: Any = None,
                            code: Any = None) -> Optional[Dict[str, Any]]:
        """按 id 或 code 读取 active 设备组。"""
        if group_id in (None, '') and not code:
            return None
        fields = (
            'id', 'code', 'name', 'transport_mode_id', 'status', 'max_weight',
            'weight_uom_id', 'max_volume', 'volume_uom_id', 'usable_length',
            'usable_width', 'usable_height', 'length_uom_id',
            'is_temp_controlled', 'temp_min', 'temp_max', 'description')
        sql = ('SELECT %s FROM transport_equipment_groups '
               "WHERE status = 'active'" % ', '.join(fields))
        params = []
        if group_id not in (None, ''):
            sql += ' AND id = ?'
            params.append(group_id)
        else:
            sql += ' AND code = ?'
            params.append(str(code).strip())
        rows = _safe_query(self.ds, sql, params)
        return dict(rows[0]) if rows else None

    # ------------------------------------------------------------ MD-T7
    def get_carrier_eligibility(self, carrier_id: Any, on_date: Any = None,
                                required_types: Any = None) -> Dict[str, Any]:
        """承运商资质有效期/状态判定（闭区间，按 type 归类）。

        规则：
        - 单条有效：status='active' 且 valid_from <= on_date <= valid_to（空端开放）；
        - valid_from > 未来 → not_yet_valid；valid_to < on_date → expired；
        - suspended/revoked → suspended_or_revoked（阻断 eligible）；
        - required_types 传入时每类型至少一条有效记录，否则 missing_types；
        - required_types 为空时仅 suspended/revoked 阻断，过期记录不阻断。
        """
        day = normalize_date(on_date) or date.today().isoformat()
        if isinstance(required_types, str):
            required = (required_types.strip(),)
        else:
            required = tuple(
                str(item).strip() for item in (required_types or ())
                if str(item or '').strip())
        rows = _safe_query(
            self.ds,
            'SELECT id, carrier_id, qualification_type, cert_no, '
            'valid_from, valid_to, status FROM carrier_qualifications '
            'WHERE carrier_id = ? ORDER BY id',
            [carrier_id])
        checked = []
        valid_types = set()
        expired = []
        not_yet_valid = []
        suspended_or_revoked = []
        for row in rows:
            qtype = str(row.get('qualification_type') or '').strip()
            status = str(row.get('status') or '').strip()
            vf = normalize_date(row.get('valid_from'))
            vt = normalize_date(row.get('valid_to'))
            state = ''
            if status == 'suspended':
                suspended_or_revoked.append(qtype)
                state = 'suspended_or_revoked'
            elif status == 'revoked':
                suspended_or_revoked.append(qtype)
                state = 'suspended_or_revoked'
            elif status != 'active':
                state = 'inactive'
            elif vf and day < vf:
                not_yet_valid.append(qtype)
                state = 'not_yet_valid'
            elif vt and day > vt:
                expired.append(qtype)
                state = 'expired'
            else:
                valid_types.add(qtype)
                state = 'valid'
            checked.append({
                'id': row.get('id'),
                'qualification_type': qtype,
                'cert_no': row.get('cert_no'),
                'valid_from': vf,
                'valid_to': vt,
                'status': status,
                'state': state,
            })
        missing_types = [item for item in required
                         if item not in valid_types]
        eligible = bool(not suspended_or_revoked
                        and not missing_types)
        return {
            'eligible': eligible,
            'has_any': bool(valid_types),
            'checked': checked,
            'missing_types': missing_types,
            'expired': expired,
            'not_yet_valid': not_yet_valid,
            'suspended_or_revoked': suspended_or_revoked,
        }

    # ------------------------------------------------------------ MD-T9
    def get_active_mode(self, *, mode_id: Any = None,
                        code: Any = None) -> Optional[Dict[str, Any]]:
        """按 id 或 code 读取 active 运输方式。"""
        if mode_id in (None, '') and not code:
            return None
        sql = ('SELECT %s FROM transport_modes WHERE status = %s'
               % (', '.join(MODE_FIELDS), "'active'"))
        params = []
        if mode_id not in (None, ''):
            sql += ' AND id = ?'
            params.append(mode_id)
        else:
            sql += ' AND code = ?'
            params.append(str(code).strip())
        rows = _safe_query(self.ds, sql, params)
        return dict(rows[0]) if rows else None

    def resolve_service(self, *, service_id: Any = None, code: Any = None,
                        require_active: bool = True,
                        on_date: Any = None) -> Optional[Dict[str, Any]]:
        """按 id 或 code 解析运输服务（本期无服务有效期列，on_date 仅保留接口）。"""
        del on_date
        if service_id in (None, '') and not code:
            return None
        sql = 'SELECT %s FROM transport_services WHERE 1 = 1' \
            % ', '.join(SERVICE_FIELDS)
        params = []
        if require_active:
            sql += " AND status = 'active'"
        if service_id not in (None, ''):
            sql += ' AND id = ?'
            params.append(service_id)
        else:
            sql += ' AND code = ?'
            params.append(str(code).strip())
        rows = _safe_query(self.ds, sql, params)
        return dict(rows[0]) if rows else None

    def assert_carrier_supports_mode(self, carrier_id: Any,
                                     mode_id: Any) -> None:
        """校验承运商支持指定运输方式；无记录抛 ValueError，表缺失 fail-open。"""
        if self.ds is None:
            logger.warning(
                '[transport_masterdata] 无数据源，跳过承运商方式校验')
            return
        try:
            rows = list(tenant_scoped_query(
                self.ds,
                'SELECT id FROM carrier_transport_modes '
                'WHERE carrier_id = ? AND transport_mode_id = ?',
                [carrier_id, mode_id]) or [])
        except Exception as exc:  # noqa: BLE001 - 旧库缺表 fail-open
            logger.warning(
                '[transport_masterdata] 承运商方式表不可用，跳过校验: %s', exc)
            return
        if not rows:
            raise ValueError(
                '承运商 %s 不支持运输方式 %s' % (carrier_id, mode_id))

    # ------------------------------------------------------------ MD-T4
    def _location_candidates(
            self, location_id: Any) -> List[Tuple[str, str]]:
        """location → 端点候选 (level, code) 列表（去重，保留优先级顺序）。"""
        if location_id in (None, ''):
            return []
        rows = _safe_query(
            self.ds,
            'SELECT id, code, address_id FROM locations WHERE id = ?',
            [location_id])
        if not rows:
            return []
        loc = rows[0]
        candidates: List[Tuple[str, str]] = []

        def add(level: str, code: Any) -> None:
            text = str(code or '').strip()
            if not text:
                return
            item = (level, text)
            if item not in candidates:
                candidates.append(item)

        add('location', loc.get('code'))
        address_id = loc.get('address_id')
        if address_id not in (None, ''):
            addr_rows = _safe_query(
                self.ds,
                'SELECT postal_code, city_id, province_id, country_id '
                'FROM addresses WHERE id = ?', [address_id])
            if addr_rows:
                addr = addr_rows[0]
                postal = str(addr.get('postal_code') or '').strip()
                if len(postal) == 5 and postal.isdigit():
                    add('postal5', postal)
                if len(postal) >= 3 and postal[:3].isdigit():
                    add('postal3', postal[:3])
                for level, column in (('city', 'city_id'),
                                      ('state', 'province_id'),
                                      ('country', 'country_id')):
                    region_id = addr.get(column)
                    if region_id in (None, ''):
                        continue
                    region_rows = _safe_query(
                        self.ds,
                        'SELECT code FROM regions WHERE id = ?',
                        [region_id])
                    if region_rows:
                        add(level, region_rows[0].get('code'))

        # zone：由 active 区域的成员反查
        for level, code in list(candidates):
            member_rows = _safe_query(
                self.ds,
                'SELECT zone_id FROM transport_zone_members '
                'WHERE member_level = ? AND member_code = ?',
                [level, code])
            for member in member_rows:
                zone_id = member.get('zone_id')
                zone_rows = _safe_query(
                    self.ds,
                    "SELECT code FROM transport_zones "
                    "WHERE id = ? AND status = 'active'", [zone_id])
                if zone_rows:
                    add('zone', zone_rows[0].get('code'))
        return candidates

    def resolve_lane(self, from_location_id: Any, to_location_id: Any, *,
                     on_date: Any = None, transport_mode_id: Any = None,
                     service_id: Any = None) -> Optional[Dict[str, Any]]:
        """按固定 7 级权重解析唯一有效线路（闭区间有效期）。"""
        from_candidates = self._location_candidates(from_location_id)
        to_candidates = self._location_candidates(to_location_id)
        if not from_candidates or not to_candidates:
            return None
        day = str(on_date or date.today().isoformat())[:10]
        sql = ('SELECT %s FROM transport_lanes WHERE status = %s'
               % (', '.join(LANE_FIELDS), "'active'"))
        lanes = _safe_query(self.ds, sql, [])
        if not lanes:
            return None
        from_set = set(from_candidates)
        to_set = set(to_candidates)
        best = None
        for lane in lanes:
            from_key = (str(lane.get('from_level') or ''),
                        str(lane.get('from_code') or ''))
            to_key = (str(lane.get('to_level') or ''),
                      str(lane.get('to_code') or ''))
            if from_key not in from_set:
                continue
            if to_key not in to_set:
                continue
            if transport_mode_id not in (None, '') \
                    and str(lane.get('transport_mode_id')) \
                    != str(transport_mode_id):
                continue
            if service_id not in (None, '') \
                    and str(lane.get('service_id')) != str(service_id):
                continue
            if not is_within(day, lane.get('valid_from'), lane.get('valid_to'),
                             end_inclusive=True):
                continue
            from_rank = LANE_LEVEL_RANK.get(from_key[0], 99)
            to_rank = LANE_LEVEL_RANK.get(to_key[0], 99)
            lane_id = int(lane.get('id') or 0)
            rank = (from_rank + to_rank, from_rank, to_rank, lane_id)
            if best is None or rank < best[0]:
                best = (rank, dict(lane))
        return best[1] if best else None
