# -*- coding: utf-8 -*-
"""TM 运价取价适配器（复用定价引擎，不新增 rate 守卫）。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T5。
单一事实（SSOT S4/S5）：
  · 最低收费唯一真源 = RT_MIN_FREIGHT rate_record（经 PRICE_MIN_FREIGHT 取数比对）；
  · 主数据/路线窗口闭区间；运价记录半开 [valid_from, valid_to)；
  · 日期窗口比较统一走 meta.core.date_windows。
"""
from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from meta.core.date_windows import is_within, normalize_date, windows_overlap
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.pricing_service import (
    PricingError,
    PricingService,
)
from meta.core.lookup_resolver import ResolutionError
from meta.core.calc_procedure_executor import CalculationError

logger = logging.getLogger(__name__)

TRANSPORT_RATE_TYPES = (
    'RT_FREIGHT', 'RT_FUEL', 'RT_WAITING', 'RT_LIFTING', 'RT_ACCESSORIAL')
MIN_FREIGHT_CODE = 'RT_MIN_FREIGHT'
FREIGHT_CODE = 'RT_FREIGHT'
LOOKUP_SEQUENCE_CODE = 'LK_TRANSPORT'


class TransportPricingError(ValueError):
    """运输取价错误（鉴权/参数/缺失/不匹配）。"""

    def __init__(self, code: str, message: str = '',
                 field_name: str = '') -> None:
        self.code = code
        self.field_name = field_name
        text = message or code
        if field_name and field_name not in text:
            text = '%s (%s)' % (text, field_name)
        super().__init__(text)


def _rows(ds, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
    if ds is None:
        return []
    try:
        return list(tenant_scoped_query(ds, sql, list(params)) or [])
    except Exception:  # noqa: BLE001 - 表缺失 fail-open
        return []


def _rate_table_effective_details(
        ds, rate_table_id: Any) -> Tuple[Optional[str], Optional[str], int]:
    rows = _rows(
        ds,
        'SELECT COUNT(*) AS total, '
        'SUM(CASE WHEN valid_from IS NULL THEN 1 ELSE 0 END) AS from_nulls, '
        'SUM(CASE WHEN valid_to IS NULL THEN 1 ELSE 0 END) AS to_nulls, '
        'MIN(valid_from) AS min_from, MAX(valid_to) AS max_to '
        'FROM rate_records WHERE rate_table_id = ?', [rate_table_id])
    if not rows:
        return None, None, 0
    row = rows[0]
    total = int(row.get('total') or 0)
    if total <= 0:
        return None, None, 0
    start = (None if int(row.get('from_nulls') or 0) > 0
             else normalize_date(row.get('min_from')))
    end = (None if int(row.get('to_nulls') or 0) > 0
           else normalize_date(row.get('max_to')))
    return start, end, total


def get_rate_table_effective_range(
        ds, rate_table_id: Any) -> Tuple[Optional[str], Optional[str]]:
    """聚合价目表下所有 rate_records 的有效期（null 表开放端）。"""
    start, end, _ = _rate_table_effective_details(ds, rate_table_id)
    return start, end


def _normalize_keys(keys: Any) -> str:
    if isinstance(keys, str):
        try:
            data = json.loads(keys)
        except Exception:  # noqa: BLE001
            data = keys
    else:
        data = keys
    if data is None:
        data = {}
    return json.dumps(data, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False)


def assert_rate_record_period_valid(
        ds, payload: Dict[str, Any], exclude_id: Any = None) -> None:
    """同价目表 + 同费率类型 + 同 key schema + 同 keys 的半开有效期不重叠。"""
    rate_table_id = payload.get('rate_table_id')
    rate_type_id = payload.get('rate_type_id')
    if rate_table_id in (None, '') or rate_type_id in (None, ''):
        raise TransportPricingError(
            'RATE_RECORD_PERIOD_OVERLAP',
            '运价记录必须指定 rate_table_id 与 rate_type_id',
            field_name='rate_table_id' if rate_table_id in (None, '')
            else 'rate_type_id')
    if 'keys' not in payload or payload.get('keys') in (None, ''):
        raise TransportPricingError(
            'RATE_RECORD_PERIOD_OVERLAP',
            '运价记录必须指定 keys', field_name='keys')
    valid_from = normalize_date(payload.get('valid_from'))
    valid_to = normalize_date(payload.get('valid_to'))
    if valid_from is not None and valid_to is not None \
            and valid_from > valid_to:
        raise TransportPricingError(
            'RATE_RECORD_PERIOD_OVERLAP',
            '运价记录有效期起始日不能晚于截止日', field_name='valid_to')

    sql = ('SELECT id, key_schema_id, keys, valid_from, valid_to '
           'FROM rate_records WHERE rate_table_id = ? AND rate_type_id = ? '
           "AND status = 'active'")
    params: List[Any] = [rate_table_id, rate_type_id]
    if exclude_id not in (None, ''):
        sql += ' AND id <> ?'
        params.append(exclude_id)
    try:
        rows = list(tenant_scoped_query(ds, sql, params) or [])
    except Exception:  # noqa: BLE001 - 表缺失 round 直接放行
        return
    new_keys = _normalize_keys(payload.get('keys'))
    new_schema = payload.get('key_schema_id')
    new_schema_key = ('' if new_schema in (None, '')
                      else str(new_schema))
    for row in rows:
        existing_schema = row.get('key_schema_id')
        existing_schema_key = ('' if existing_schema in (None, '')
                               else str(existing_schema))
        if existing_schema_key != new_schema_key:
            continue
        if _normalize_keys(row.get('keys')) != new_keys:
            continue
        if not windows_overlap(
                row.get('valid_from'), row.get('valid_to'),
                valid_from, valid_to, end_inclusive=False):
            continue
        raise TransportPricingError(
            'RATE_RECORD_PERIOD_OVERLAP',
            '同价目表/费率类型/keys 的运价记录有效期重叠（id=%s）'
            % row.get('id'),
            field_name='valid_from')


class TransportPricingService:
    """运输运价取价适配器（内部 service API，不新增 BO/路由）。"""

    def __init__(self, data_source, pricing_service=None):
        self.ds = data_source
        self._pricing = pricing_service

    # ------------------------------------------------------------ 工具
    @property
    def pricing(self) -> PricingService:
        if self._pricing is None:
            self._pricing = PricingService(self.ds)
        return self._pricing

    def get_rate_table_effective_range(
            self, rate_table_id: Any) -> Tuple[Optional[str], Optional[str]]:
        return get_rate_table_effective_range(self.ds, rate_table_id)

    def assert_rate_record_period_valid(
            self, payload: Dict[str, Any], exclude_id: Any = None) -> None:
        assert_rate_record_period_valid(self.ds, payload, exclude_id)

    def save_rate_record(self, payload: Dict[str, Any],
                         record_id: Any = None) -> Any:
        values = dict(payload or {})
        self.assert_rate_record_period_valid(values, exclude_id=record_id)
        if isinstance(values.get('keys'), (dict, list)):
            values['keys'] = _normalize_keys(values['keys'])
        if record_id not in (None, ''):
            ok = self.ds.update('rate_records', record_id, values)
            return record_id if ok is not False else None
        return self.ds.insert('rate_records', values)

    # ------------------------------------------------------------ 内部
    def _slots(self, carrier_id: Any, lane_id: Any) -> List[Dict[str, Any]]:
        seq_rows = _rows(
            self.ds,
            'SELECT steps FROM lookup_sequences WHERE code = ?',
            [LOOKUP_SEQUENCE_CODE])
        if not seq_rows:
            raise TransportPricingError(
                'TM_RATE_SEQUENCE_INVALID',
                '缺少查找序列 %s' % LOOKUP_SEQUENCE_CODE,
                field_name='slot_keys')
        raw_steps = seq_rows[0].get('steps')
        if isinstance(raw_steps, str):
            try:
                steps = json.loads(raw_steps)
            except Exception:  # noqa: BLE001
                steps = []
        else:
            steps = raw_steps or []
        if not steps:
            raise TransportPricingError(
                'TM_RATE_SEQUENCE_INVALID',
                '查找序列 %s 未配置槽位' % LOOKUP_SEQUENCE_CODE,
                field_name='slot_keys')
        values = {'carrier_id': carrier_id, 'lane_id': lane_id}
        slots: List[Dict[str, Any]] = []
        for step in sorted(steps, key=lambda item: item.get('seq') or 0):
            schema_id = (step or {}).get('key_schema_id')
            schema_rows = _rows(
                self.ds,
                'SELECT key_fields FROM key_schemas WHERE id = ?',
                [schema_id])
            if not schema_rows:
                raise TransportPricingError(
                    'TM_RATE_SEQUENCE_INVALID',
                    '查找序列槽位缺少 key_schema %s' % schema_id,
                    field_name='slot_keys')
            raw_fields = schema_rows[0].get('key_fields')
            if isinstance(raw_fields, str):
                try:
                    fields = json.loads(raw_fields)
                except Exception:  # noqa: BLE001
                    fields = []
            else:
                fields = raw_fields or []
            keys: Dict[str, Any] = {}
            for field in fields:
                value = values.get(field)
                if value in (None, ''):
                    raise TransportPricingError(
                        'TM_RATE_MISSING',
                        '槽位缺少因子 %s' % field, field_name=field)
                keys[field] = value
            slots.append(keys)
        return slots

    def _rate_type_id(self, code: str) -> Optional[int]:
        rows = _rows(
            self.ds, 'SELECT id FROM rate_types WHERE code = ?', [code])
        return rows[0].get('id') if rows else None

    def _rate_type_hit(self, pricing, table_id: int, code: str,
                       carrier_id: Any, lane_id: Any, base: float,
                       service_date: str) -> bool:
        rt_id = self._rate_type_id(code)
        if not rt_id:
            return False
        lookup_fn = getattr(pricing, '_lookup_for_rate_type', None)
        if not callable(lookup_fn):
            # stub 注入：无法验证命中，由上层 price_line 结果决定
            return True
        try:
            slk = lookup_fn(
                rate_type_id=rt_id, rate_table_id=table_id,
                values={'carrier_id': carrier_id, 'lane_id': lane_id},
                base=base, valid_on=service_date,
                resolution='precedence', measure=None)
        except Exception:  # noqa: BLE001 - 缺配置视为未命中
            return False
        hit_ids = getattr(slk, 'hit_ids', None) if slk is not None else None
        return bool(hit_ids)

    def _candidate_tables(self, carrier: Dict[str, Any], currency: str,
                          on_date: str) -> List[Dict[str, Any]]:
        rows = _rows(
            self.ds,
            'SELECT * FROM rate_tables WHERE status = ? AND currency = ? '
            "AND COALESCE(type, 'agreement') = 'agreement' ORDER BY id ASC",
            ['approved', currency])
        carrier_party = carrier.get('party_id')
        matched: List[Dict[str, Any]] = []
        null_party: List[Dict[str, Any]] = []
        other_party: List[Dict[str, Any]] = []
        for table in rows:
            party_id = table.get('party_id')
            if party_id in (None, ''):
                null_party.append(table)
            elif carrier_party not in (None, '') \
                    and str(party_id) == str(carrier_party):
                matched.append(table)
            else:
                other_party.append(table)
        ordered = matched + null_party
        result: List[Dict[str, Any]] = []
        for table in ordered:
            start, end, total = _rate_table_effective_details(
                self.ds, table.get('id'))
            if total <= 0:
                continue
            if not is_within(on_date, start, end, end_inclusive=False):
                continue
            result.append(table)
        # 没有可用候选但存在属于其他 party 的协议 → 明确报不匹配
        if not result and other_party:
            table = other_party[0]
            from meta.services.transport_masterdata_service import (
                TransportMasterdataService)
            try:
                TransportMasterdataService(
                    self.ds).validate_rate_carrier_party_consistency(
                        table.get('party_id'), carrier.get('id'))
            except ValueError as exc:
                raise TransportPricingError(
                    'RATE_PARTY_MISMATCH', str(exc),
                    field_name='party_id') from exc
            raise TransportPricingError(
                'RATE_PARTY_MISMATCH',
                '运价协议 party_id=%s 与承运商 %s 不一致'
                % (table.get('party_id'), carrier.get('id')),
                field_name='party_id')
        return result

    def resolve_rate_table(self, carrier: Dict[str, Any], currency: str,
                           on_date: Any) -> Dict[str, Any]:
        day = normalize_date(on_date) or date.today().isoformat()
        tables = self._candidate_tables(carrier, currency, day)
        if not tables:
            raise TransportPricingError(
                'TM_RATE_MISSING',
                '无可用价目表（currency=%s, date=%s）' % (currency, day),
                field_name='rate_table_id')
        return tables[0]

    def _validate_lane(self, lane_id: Any, context: Dict[str, Any],
                       service_date: str, master=None) -> Dict[str, Any]:
        rows = _rows(
            self.ds, 'SELECT * FROM transport_lanes WHERE id = ?', [lane_id])
        if not rows:
            raise TransportPricingError(
                'TM_RATE_MISSING', '运输线路 %s 不存在' % lane_id,
                field_name='lane_id')
        lane = rows[0]
        if str(lane.get('status') or '') != 'active':
            raise TransportPricingError(
                'TM_RATE_MISSING', '运输线路 %s 未启用' % lane_id,
                field_name='lane_id')
        if not is_within(service_date, lane.get('valid_from'),
                         lane.get('valid_to'), end_inclusive=True):
            raise TransportPricingError(
                'TM_RATE_MISSING', '运输线路 %s 在 %s 不在有效期'
                % (lane_id, service_date), field_name='lane_id')
        mode_id = context.get('transport_mode_id')
        if mode_id not in (None, ''):
            if master is not None:
                mode = master.get_active_mode(mode_id=mode_id)
                if mode is None:
                    table_exists = True
                    try:
                        self.ds.query(
                            'SELECT 1 FROM transport_modes LIMIT 1', [])
                    except Exception:  # noqa: BLE001 - 旧库缺表 fail-open
                        table_exists = False
                    if table_exists:
                        raise TransportPricingError(
                            'TM_RATE_MISSING',
                            '运输方式 %s 不存在或未启用' % mode_id,
                            field_name='transport_mode_id')
            if str(mode_id) != str(lane.get('transport_mode_id')):
                raise TransportPricingError(
                    'TM_RATE_MISSING', '运输线路 %s 与运输方式 %s 不一致'
                    % (lane_id, mode_id), field_name='transport_mode_id')
        service_id = context.get('service_id')
        if service_id not in (None, '') \
                and str(service_id) != str(lane.get('service_id') or ''):
            raise TransportPricingError(
                'TM_RATE_MISSING', '运输线路 %s 与时效服务 %s 不一致'
                % (lane_id, service_id), field_name='service_id')
        return lane

    # ------------------------------------------------------------ 公开 API
    def price(self, context: Dict[str, Any]) -> Dict[str, Any]:
        ctx = dict(context or {})
        lane_id = ctx.get('lane_id')
        currency = ctx.get('currency')
        if currency in (None, ''):
            raise TransportPricingError(
                'TM_RATE_MISSING', '缺少 currency', field_name='currency')
        service_date = normalize_date(ctx.get('service_date'))
        if service_date is None:
            service_date = date.today().isoformat()

        from meta.services.transport_masterdata_service import (
            TransportMasterdataService)
        master = TransportMasterdataService(self.ds)
        if lane_id in (None, ''):
            from_location_id = ctx.get('from_location_id')
            to_location_id = ctx.get('to_location_id')
            if from_location_id not in (None, '') \
                    and to_location_id not in (None, ''):
                lane = master.resolve_lane(
                    from_location_id, to_location_id,
                    on_date=service_date,
                    transport_mode_id=ctx.get('transport_mode_id'),
                    service_id=ctx.get('service_id'))
                if lane:
                    lane_id = lane.get('id')
            if lane_id in (None, ''):
                raise TransportPricingError(
                    'TM_RATE_MISSING', '缺少 lane_id（且无法按起止地点解析线路）',
                    field_name='lane_id')
        carrier = None
        if ctx.get('carrier_id') not in (None, ''):
            carrier = master.resolve_carrier(
                carrier_id=ctx.get('carrier_id'), require_active=True)
        elif ctx.get('carrier_party_id') not in (None, ''):
            carrier = master.resolve_carrier(
                party_id=ctx.get('carrier_party_id'), require_active=True)
        if not carrier:
            raise TransportPricingError(
                'TM_RATE_MISSING', '无法解析承运商',
                field_name=('carrier_id' if ctx.get('carrier_id')
                            not in (None, '') else 'carrier_party_id'))

        self._validate_lane(lane_id, ctx, service_date, master)
        try:
            slots = self._slots(carrier['id'], lane_id)
        except TransportPricingError:
            raise
        base = float(ctx.get('base') if ctx.get('base') not in (None, '')
                     else 1.0)
        pricing = self.pricing

        tables = self._candidate_tables(carrier, currency, service_date)
        if not tables:
            raise TransportPricingError(
                'TM_RATE_MISSING',
                '无可用价目表（currency=%s, date=%s）'
                % (currency, service_date), field_name='rate_table_id')

        chosen = None
        freight_result = None
        last_error = None
        for table in tables:
            try:
                master.validate_rate_carrier_party_consistency(
                    table.get('party_id'), carrier['id'])
            except ValueError as exc:
                raise TransportPricingError(
                    'RATE_PARTY_MISMATCH', str(exc),
                    field_name='party_id') from exc
            if not self._rate_type_hit(
                    pricing, table['id'], FREIGHT_CODE, carrier['id'],
                    lane_id, base, service_date):
                continue
            try:
                result = pricing.price_line(
                    'PRICE_TRANSPORT', table['id'], slots, base,
                    sequence_code=LOOKUP_SEQUENCE_CODE,
                    valid_on=service_date, persist=False)
            except (PricingError, ResolutionError, CalculationError) as exc:
                last_error = exc
                if isinstance(exc, PricingError):
                    continue  # 该表过程缺失/未发布，尝试下一张
                raise TransportPricingError(
                    'TM_RATE_SEQUENCE_INVALID', str(exc),
                    field_name='slot_keys') from exc
            chosen = table
            freight_result = result
            break
        if chosen is None:
            raise TransportPricingError(
                'TM_RATE_MISSING',
                '价目表无有效运输费率（carrier_id=%s, lane_id=%s, date=%s）%s'
                % (carrier['id'], lane_id, service_date,
                   (': %s' % last_error) if last_error else ''),
                field_name='rate_table_id')

        step_results = freight_result.get('step_results') or []
        lines: List[Dict[str, Any]] = []
        for step in step_results:
            rate_code = step.get('rate_type') or step.get('rt_code')
            if not rate_code:
                continue
            lines.append({
                'rate_type': rate_code,
                'amount': round(float(step.get('amount') or 0), 2),
                'seq': step.get('seq'),
            })
        base_total = round(float(freight_result.get('net_amount') or 0), 2)
        total = base_total
        min_applied = False

        if self._rate_type_hit(
                pricing, chosen['id'], MIN_FREIGHT_CODE, carrier['id'],
                lane_id, base, service_date):
            try:
                min_result = pricing.price_line(
                    'PRICE_MIN_FREIGHT', chosen['id'], slots, base,
                    sequence_code=LOOKUP_SEQUENCE_CODE,
                    valid_on=service_date, persist=False)
            except (PricingError, ResolutionError, CalculationError):
                min_result = None
            if min_result is not None:
                min_total = round(float(min_result.get('net_amount') or 0), 2)
                if min_total > base_total:
                    adjustment = round(min_total - base_total, 2)
                    lines.append({
                        'rate_type': MIN_FREIGHT_CODE,
                        'amount': adjustment,
                        'kind': 'min_charge_adjustment',
                    })
                    total = min_total
                    min_applied = True

        return {
            'carrier_id': carrier['id'],
            'lane_id': lane_id,
            'rate_table_id': chosen['id'],
            'currency': currency,
            'service_date': service_date,
            'slot_keys': slots,
            'lines': lines,
            'base_amount': base_total,
            'min_charge_applied': min_applied,
            'total': total,
            'result': freight_result,
        }

    def explain(self, document_type: str, document_id: Any,
                document_line_id: Any = None) -> Dict[str, Any]:
        return self.pricing.explain(
            document_type, document_id, document_line_id)
