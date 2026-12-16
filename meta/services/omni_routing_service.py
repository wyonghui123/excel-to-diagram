# -*- coding: utf-8 -*-
"""全渠道 O2 · 门店履约路由服务（硬过滤 + 5 维打分 + tie-break + 拆单/仓回落）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §3.2 / §4.3 / O2-T2
纪律:
  · 不得硬编码门店/平台/停发；候选与权重来自库存策略/门店档案/route 规则；
  · preview 不落事实；decide 仅写 fulfillment_order_lines 决策列与 rule_hit_log；
  · 无可行门店 → 拆单 → 中心仓回落 → hold_order + task（不静默失败）。
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

from meta.services.omni_atp_service import OmniAtpService
from meta.services.omni_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, now, parse_date, rows,
    scoped_rows, table_has_column, tenant_id, today,
)
from meta.services.omni_policy_service import OmniPolicyService

DEFAULT_WEIGHTS = {'time': 0.30, 'stock': 0.25, 'cost': 0.20,
                   'capacity': 0.15, 'strategy': 0.10}
CAPABILITY_BY_MODE = {
    'ship': ('is_ship_from_store_enabled', 'ship_from_store_enabled'),
    'pickup': ('is_bopis_enabled', 'bopis_enabled'),
    'instant': ('is_instant_delivery_enabled', 'instant_delivery_enabled'),
}


class OmniRoutingService:
    def __init__(self, data_source, policy_service=None, atp_service=None):
        self.ds = data_source
        self.policy = policy_service or OmniPolicyService(data_source)
        self.atp = atp_service or OmniAtpService(
            data_source, policy_service=self.policy)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _flag(row: Dict[str, Any], mode: str) -> bool:
        names = CAPABILITY_BY_MODE.get(mode, CAPABILITY_BY_MODE['ship'])
        for name in names:
            if name in row and row.get(name) is not None:
                return as_bool(row.get(name))
        return False

    def _active_profiles(self, day: str) -> List[Dict[str, Any]]:
        profiles = scoped_rows(
            self.ds,
            "SELECT * FROM location_fulfillment_profiles WHERE status = 'active' "
            "AND share_policy = 'shared' ORDER BY priority, id",
            [], 'location_fulfillment_profiles')
        result = []
        for row in profiles:
            effective_from = parse_date(row.get('effective_from'))
            effective_to = parse_date(row.get('effective_to'))
            if effective_from and effective_from > day:
                continue
            if effective_to and effective_to < day:
                continue
            result.append(row)
        return result

    def _capacity_used(self, location_id: int, day: str) -> int:
        if not table_has_column(self.ds, 'fulfillment_order_lines',
                                'location_id'):
            return 0
        try:
            found = rows(
                self.ds,
                'SELECT COUNT(*) AS c FROM fulfillment_order_lines '
                'WHERE location_id = ? AND date(created_at) = ? '
                "AND COALESCE(status, 'open') NOT IN "
                "('cancelled', 'closed', 'completed')",
                [location_id, day])
            return as_int(found[0].get('c')) if found else 0
        except Exception:  # noqa: BLE001
            return 0

    def _open_orders(self, location_id: int) -> int:
        if not table_has_column(self.ds, 'fulfillment_orders', 'location_id'):
            return 0
        try:
            found = rows(
                self.ds,
                'SELECT COUNT(*) AS c FROM fulfillment_orders '
                'WHERE location_id = ? AND COALESCE(status, \'open\') NOT IN '
                "('completed', 'cancelled', 'closed')",
                [location_id])
            return as_int(found[0].get('c')) if found else 0
        except Exception:  # noqa: BLE001
            return 0

    def _restricted(self, location_id: int, order: Dict[str, Any]) -> bool:
        if not table_has_column(self.ds, 'delivery_restrictions', 'id'):
            return False
        try:
            region = str(order.get('region') or order.get('province') or '')
            carrier_id = as_int(order.get('carrier_id'))
            found = rows(
                self.ds,
                "SELECT 1 FROM delivery_restrictions WHERE is_enabled = 1 "
                "AND (location_id IS NULL OR location_id = ?) "
                "AND (region_code IS NULL OR region_code = '' OR region_code = ?) "
                "AND (carrier_id IS NULL OR carrier_id = ?)",
                [location_id, region, carrier_id])
            return bool(found)
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _promised_dates(profile: Dict[str, Any], order: Dict[str, Any],
                        moment: str, delivery_minutes: float) -> Dict[str, str]:
        day = date.fromisoformat(moment[:10])
        time_part = moment[11:16] if len(moment) >= 16 else '00:00'
        cutoff = str(profile.get('cutoff_time') or '')
        base_day = day
        if cutoff and time_part > cutoff:
            base_day = day + timedelta(days=1)
        promised_ship = base_day.isoformat()
        extra_days = int(max(0.0, delivery_minutes - 1) // 1440)
        promised_delivery = (base_day + timedelta(days=extra_days)).isoformat()
        return {'promised_ship_date': promised_ship,
                'promised_delivery_date': promised_delivery}

    def _route_rule(self, order: Dict[str, Any], trace_key: str) -> Dict[str, Any]:
        context = dict(order)
        result = self.policy.evaluate_rules(
            'route', context, channel=order.get('channel') or 'all',
            shop_id=order.get('shop_id'),
            biz_object_type=order.get('biz_object_type') or 'fulfillment_order_line',
            biz_object_id=order.get('biz_object_id') or order.get('order_id') or 0,
            trace_key=trace_key, persist=False,
            at=order.get('now'))
        if result.get('matched'):
            hit = result['hits'][0]
            action = hit.get('action') or {}
            return {
                'matched': True, 'rule_id': hit.get('rule_id'),
                'rule_version': hit.get('rule_version'),
                'action': action, 'params': action.get('params') or {},
                'evaluated_rules': result.get('evaluated_rules'),
            }
        return {
            'matched': False, 'rule_id': 0, 'rule_version': 0,
            'action': {'type': 'select_store', 'params': {}},
            'params': {},
            'evaluated_rules': result.get('evaluated_rules'),
        }

    def _demand_by_item(self, lines: List[Dict[str, Any]]) -> Dict[int, float]:
        demand: Dict[int, float] = {}
        for line in lines:
            item_id = as_int(line.get('item_id'))
            demand[item_id] = demand.get(item_id, 0.0) + as_float(line.get('qty'))
        return demand

    def _evaluate_candidate(self, profile: Dict[str, Any], order: Dict[str, Any],
                            lines: List[Dict[str, Any]], params: Dict[str, Any],
                            day: str, moment: str,
                            distance_km: float = 0.0,
                            allow_missing_profile: bool = False
                            ) -> Dict[str, Any]:
        location_id = as_int(profile.get('location_id')) or as_int(profile.get('id'))
        mode = str(order.get('delivery_mode') or (
            'instant' if as_bool(order.get('is_instant')) else 'ship'))
        reasons: List[str] = []
        if not allow_missing_profile:
            if str(profile.get('status') or '') != 'active':
                reasons.append('PROFILE_NOT_ACTIVE')
            if str(profile.get('share_policy') or '') != 'shared':
                reasons.append('PROFILE_NOT_SHARED')
            if str(profile.get('ownership_type') or 'direct') != 'direct':
                reasons.append('OWNERSHIP_NOT_SHARED')
            if not self._flag(profile, mode):
                reasons.append('CAPABILITY_NOT_ENABLED')
        elif str(profile.get('status') or 'active') != 'active':
            reasons.append('LOCATION_INACTIVE')
        max_distance = params.get('max_distance_km')
        if max_distance is not None and as_float(distance_km) > as_float(max_distance):
            reasons.append('DISTANCE_EXCEEDED')
        if order.get('carrier_id') and self._restricted(location_id, order):
            reasons.append('DELIVERY_RESTRICTED')
        handling = as_int(profile.get('handling_time_minutes'), 60)
        avg_speed = max(1.0, as_float(params.get('avg_speed_kmh'), 30.0))
        travel_minutes = (as_float(distance_km) / avg_speed) * 60.0
        delivery_minutes = handling + travel_minutes
        dates = self._promised_dates(profile, order, moment, delivery_minutes)
        need_by = parse_date(order.get('need_by'))
        if need_by:
            if dates['promised_ship_date'] > need_by and mode == 'ship':
                reasons.append('CUTOFF_OR_NEED_BY_MISSED')
            if dates['promised_delivery_date'] > need_by:
                reasons.append('SLA_NEED_BY_EXCEEDED')
        sla_hours = params.get('sla_ship_hours')
        if sla_hours is not None and mode != 'pickup':
            if delivery_minutes > as_float(sla_hours) * 60.0:
                reasons.append('SLA_SHIP_EXCEEDED')
        used = self._capacity_used(location_id, day)
        line_count = max(1, len(lines))
        daily_cap = profile.get('daily_capacity_qty')
        if daily_cap is not None and as_int(daily_cap) > 0:
            if used + line_count > as_int(daily_cap):
                reasons.append('CAPACITY_EXCEEDED')
        max_open = profile.get('max_open_orders')
        if max_open is not None and as_int(max_open) >= 0:
            if self._open_orders(location_id) + 1 > as_int(max_open):
                reasons.append('MAX_OPEN_ORDERS_EXCEEDED')
        best_atp = None
        for item_id, qty in self._demand_by_item(lines).items():
            try:
                atp = self.atp.compute_atp(
                    location_id, item_id,
                    channel=order.get('channel') or 'all',
                    on_date=day, moment=moment)
            except OmniError:
                reasons.append('ATP_UNAVAILABLE')
                continue
            if atp.get('atp_base', 0) + 1e-9 < qty:
                reasons.append('ATP_INSUFFICIENT')
            if best_atp is None or atp.get('atp_base', 0) < best_atp:
                best_atp = as_float(atp.get('atp_base'), 0.0)
        if best_atp is None:
            best_atp = 0.0
        demand_total = max(1.0, sum(self._demand_by_item(lines).values()))
        weights = dict(DEFAULT_WEIGHTS)
        weights.update(params.get('weights') or {})
        max_delivery = max(1.0, as_float(params.get('max_delivery_minutes'), 240.0))
        time_score = 100.0 * max(0.0, 1.0 - min(1.0, delivery_minutes / max_delivery))
        stock_score = 100.0 * max(0.0, min(1.0, (best_atp - demand_total) /
                                      max(demand_total * 2.0, 1.0)))
        cost = (as_float(distance_km) * as_float(params.get('cost_per_km'), 1.0)
                + handling * as_float(params.get('cost_per_min'), 0.1)
                + as_float(params.get('packing_cost'), 2.0))
        max_cost = max(1.0, as_float(params.get('max_cost'), 100.0))
        cost_score = 100.0 * max(0.0, 1.0 - min(1.0, cost / max_cost))
        if daily_cap is not None and as_int(daily_cap) > 0:
            cap_ratio = min(1.0, used / float(max(1, as_int(daily_cap))))
        else:
            cap_ratio = 0.0
        capacity_score = 100.0 * max(0.0, 1.0 - cap_ratio)
        priority = as_int(profile.get('priority'), 100) or 100
        strategy_score = 100.0 * max(0.0, 1.0 - min(1.0, (priority - 1) / 999.0))
        dims = {'time': round(time_score, 4),
                'stock': round(stock_score, 4),
                'cost': round(cost_score, 4),
                'capacity': round(capacity_score, 4),
                'strategy': round(strategy_score, 4)}
        total = round(sum(as_float(weights.get(key), 0.0) * value
                          for key, value in dims.items()), 4)
        return {
            'location_id': location_id,
            'feasible': not reasons,
            'infeasible_reasons': reasons,
            'distance_km': round(as_float(distance_km), 4),
            'score': total,
            'score_breakdown': dims,
            'estimated_cost': round(cost, 4),
            'currency': 'CNY',
            'weights': weights,
            'atp_base': best_atp,
            'handling_time_minutes': handling,
            'delivery_minutes': round(delivery_minutes, 2),
            'promised_ship_date': dates['promised_ship_date'],
            'promised_delivery_date': dates['promised_delivery_date'],
            'priority': priority,
        }

    def _candidate_specs(self, params: Dict[str, Any],
                         order: Dict[str, Any]) -> List[Dict[str, Any]]:
        candidates = params.get('candidate_locations') or \
            order.get('candidate_locations')
        distance_map = order.get('distance_by_location') or {}
        if candidates:
            specs = []
            for entry in candidates:
                if isinstance(entry, dict):
                    loc_id = as_int(entry.get('location_id'))
                    dist = entry.get('distance_km', distance_map.get(loc_id, 0))
                else:
                    loc_id = as_int(entry)
                    dist = distance_map.get(loc_id, 0)
                if loc_id:
                    specs.append({'location_id': loc_id,
                                  'distance_km': as_float(dist)})
            return specs
        profiles = self._active_profiles(parse_date(order.get('now')) or today())
        return [{'location_id': as_int(row.get('location_id')),
                 'distance_km': as_float(distance_map.get(
                     as_int(row.get('location_id')), 0)),
                 'profile': row} for row in profiles]

    def _evaluate_all(self, order: Dict[str, Any], lines: List[Dict[str, Any]],
                      params: Dict[str, Any], day: str, moment: str,
                      profiles_by_loc: Optional[Dict[int, Dict[str, Any]]] = None
                      ) -> List[Dict[str, Any]]:
        if profiles_by_loc is None:
            profiles_by_loc = {}
            for row in scoped_rows(
                    self.ds,
                    'SELECT * FROM location_fulfillment_profiles ORDER BY id',
                    [], 'location_fulfillment_profiles'):
                profiles_by_loc[as_int(row.get('location_id'))] = row
        results = []
        for spec in self._candidate_specs(params, order):
            loc_id = as_int(spec['location_id'])
            profile = spec.get('profile') or profiles_by_loc.get(loc_id)
            if not profile:
                results.append({
                    'location_id': loc_id, 'feasible': False,
                    'infeasible_reasons': ['PROFILE_NOT_FOUND'],
                    'distance_km': spec.get('distance_km', 0.0),
                    'score': 0.0, 'score_breakdown': {},
                    'atp_base': 0.0})
                continue
            results.append(self._evaluate_candidate(
                profile, order, lines, params, day, moment,
                distance_km=spec.get('distance_km', 0.0)))
        return results

    @staticmethod
    def _choose(candidates: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        feasible = [item for item in candidates if item.get('feasible')]
        if not feasible:
            return None
        feasible.sort(key=lambda item: (
            -as_float(item.get('score')), as_float(item.get('distance_km')),
            as_int(item.get('location_id'))))
        return feasible[0]

    @staticmethod
    def _rank_key(item: Dict[str, Any]):
        return (-as_float(item.get('score')),
                as_float(item.get('distance_km')),
                as_int(item.get('location_id')))

    @staticmethod
    def _policy_reason(chosen: Optional[Dict[str, Any]],
                       excluded_best: Optional[Dict[str, Any]],
                       candidates: List[Dict[str, Any]]) -> str:
        if not chosen:
            reasons = sorted({
                reason for item in candidates if not item.get('feasible')
                for reason in (item.get('infeasible_reasons') or [])})
            if reasons:
                return '无可行候选：' + '/'.join(reasons[:5])
            return '无可行候选'
        if excluded_best is None:
            return '唯一可行候选，综合得分最高'
        labels = {'time': '时效', 'stock': '库存深度', 'cost': '成本',
                  'capacity': '产能', 'strategy': '策略'}
        chosen_dims = chosen.get('score_breakdown') or {}
        best_dims = excluded_best.get('score_breakdown') or {}
        better = [labels[key] for key in labels
                  if as_float(chosen_dims.get(key))
                  > as_float(best_dims.get(key))]
        worse = [labels[key] for key in labels
                 if as_float(chosen_dims.get(key))
                 < as_float(best_dims.get(key))]
        prefix = ''
        if as_float(chosen.get('estimated_cost')) \
                > as_float(excluded_best.get('estimated_cost')):
            prefix = '成本非最低原因：'
        parts = prefix + ('/'.join(better) if better else '综合得分')
        if worse:
            parts += '（牺牲：' + '/'.join(worse) + '）'
        return parts

    @classmethod
    def _attribute(cls, candidates: List[Dict[str, Any]],
                   selected_location_ids: set,
                   chosen: Optional[Dict[str, Any]]):
        eligible = sorted([item for item in candidates if item.get('feasible')],
                          key=cls._rank_key)
        for index, item in enumerate(eligible, start=1):
            item['rank'] = index
        for item in candidates:
            item['eligible'] = bool(item.get('feasible'))
            item['excluded_reasons'] = list(
                item.get('infeasible_reasons') or [])
            item.setdefault('rank', None)
        others = [item for item in eligible if as_int(
            item.get('location_id')) not in selected_location_ids]
        excluded_best = others[0] if others else None
        if excluded_best is not None and chosen:
            gap_amount = round(
                as_float(chosen.get('estimated_cost'))
                - as_float(excluded_best.get('estimated_cost')), 4)
            decision_cost_gap = {
                'amount': gap_amount, 'currency': 'CNY',
                'basis': 'estimated_cost_chosen_minus_excluded_best'}
        else:
            decision_cost_gap = {
                'amount': 0.0, 'currency': 'CNY',
                'basis': 'no_alternative_candidate'}
        policy_reason = cls._policy_reason(chosen, excluded_best, candidates)
        return excluded_best, decision_cost_gap, policy_reason

    @staticmethod
    def _attribution_summary(item: Optional[Dict[str, Any]]
                             ) -> Optional[Dict[str, Any]]:
        if not item:
            return None
        return {
            'location_id': item.get('location_id'),
            'eligible': bool(item.get('feasible')),
            'score': item.get('score'),
            'score_breakdown': item.get('score_breakdown'),
            'estimated_cost': item.get('estimated_cost'),
            'distance_km': item.get('distance_km'),
            'rank': item.get('rank'),
        }

    def _create_task(self, order: Dict[str, Any], title: str,
                     description: str) -> Optional[str]:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return None
        task_id = 'OMNI-%s-%s' % (as_int(order.get('order_id')) or 0,
                                  int(time.time() * 1000) % 1000000)
        try:
            row = {'id': task_id, 'code': task_id, 'title': title[:200],
                   'description': description, 'type': 'exception',
                   'status': 'pending', 'priority': 'P1',
                   'executor_type': 'human',
                   'inputs': dumps_json({'order_id': order.get('order_id')})}
            cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
            self.ds.execute(
                'INSERT INTO tasks (%s) VALUES (%s)'
                % (', '.join(cols), ', '.join('?' for _ in cols)),
                [row[key] for key in cols])
        except Exception:  # noqa: BLE001
            return None
        return task_id

    def _decision_key(self, rule: Dict[str, Any], location_id: int) -> str:
        return 'rule:%s:v%s:%s' % (
            as_int(rule.get('rule_id')), as_int(rule.get('rule_version')),
            as_int(location_id))

    def _write_line_decision(self, line: Dict[str, Any], chosen: Dict[str, Any],
                             rule: Dict[str, Any], moment: str,
                             split_reason: Optional[str] = None) -> bool:
        line_id = as_int(line.get('fulfillment_line_id') or line.get('id'))
        if not line_id or not table_has_column(
                self.ds, 'fulfillment_order_lines', 'id'):
            return False
        columns = {
            (row.get('name') if isinstance(row, dict) else row[1])
            for row in self.ds.query(
                'PRAGMA table_info("fulfillment_order_lines")')}
        updates = {
            'location_id': as_int(chosen['location_id']),
            'decision_key': self._decision_key(rule, chosen['location_id']),
            'decided_at': moment,
            'promised_ship_date': chosen.get('promised_ship_date'),
            'promised_delivery_date': chosen.get('promised_delivery_date'),
        }
        if split_reason:
            updates['split_reason'] = split_reason
        if 'parent_line_id' in columns and line.get('parent_line_id'):
            updates['parent_line_id'] = as_int(line.get('parent_line_id'))
        if 'updated_at' in columns:
            updates['updated_at'] = moment
        fields = {key: value for key, value in updates.items()
                  if key in columns}
        if not fields:
            return False
        set_clause = ', '.join('%s = ?' % key for key in fields)
        self.ds.execute(
            'UPDATE fulfillment_order_lines SET %s WHERE id = ?' % set_clause,
            list(fields.values()) + [line_id])
        return True

    def _log_decision(self, order: Dict[str, Any], rule: Dict[str, Any],
                      trace_key: str, outcome: str,
                      action_result: Dict[str, Any], moment: str) -> int:
        return self.policy.log_rule_hit(
            as_int(rule.get('rule_id')), as_int(rule.get('rule_version')),
            'route',
            order.get('biz_object_type') or 'fulfillment_order_line',
            order.get('biz_object_id') or order.get('order_id') or 0,
            order.get('biz_line_id'), trace_key,
            rule.get('matched', False), outcome, action_result,
            decided_at=moment)

    def _run(self, order: Dict[str, Any], lines: List[Dict[str, Any]],
             commit: bool, write_lines: bool = False,
             options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = dict(options or {})
        if not lines:
            raise OmniError('ROUTE_LINES_REQUIRED', '路由需要至少一行订单行')
        force_location_id = as_int(options.get('force_location_id'))
        simulate = bool(options.get('preview')) or bool(
            options.get('dry_run'))
        effective_commit = bool(commit and not simulate)
        allowed_locations = options.get('allowed_location_ids')
        if force_location_id and allowed_locations is not None:
            allowed = [as_int(item) for item in allowed_locations
                       if as_int(item)]
            if force_location_id not in allowed:
                raise OmniError(
                    'OMNI_DATA_SCOPE_DENIED', '无权强制指定该门店',
                    details={'location_id': force_location_id},
                    http_status=403)
        moment = str(order.get('now') or now())
        day = parse_date(moment) or today()
        trace_key = order.get('trace_key') or 'so:%s:route' % (
            as_int(order.get('order_id')) or as_int(
                lines[0].get('fulfillment_line_id') or lines[0].get('id')))
        rule = self._route_rule(order, trace_key)
        params = dict(rule.get('params') or {})
        candidates = self._evaluate_all(order, lines, params, day, moment)
        if force_location_id:
            forced = next((item for item in candidates if as_int(
                item.get('location_id')) == force_location_id), None)
            if forced is None:
                raise OmniError(
                    'ROUTE_FORCE_LOCATION_INFEASIBLE',
                    '强制门店不在候选范围内',
                    details={'location_id': force_location_id,
                             'excluded_reasons': ['LOCATION_NOT_CANDIDATE']},
                    http_status=422)
            if not forced.get('feasible'):
                raise OmniError(
                    'ROUTE_FORCE_LOCATION_INFEASIBLE',
                    '强制门店未通过硬过滤',
                    details={
                        'location_id': force_location_id,
                        'excluded_reasons': list(
                            forced.get('infeasible_reasons') or [])},
                    http_status=422)
            chosen = forced
        else:
            chosen = self._choose(candidates)
        status = 'selected'
        line_decisions: List[Dict[str, Any]] = []
        split_reason = None

        if chosen is not None:
            for line in lines:
                line_decisions.append({
                    'line_id': as_int(line.get('fulfillment_line_id') or line.get('id')),
                    'location_id': as_int(chosen['location_id']),
                    'chosen': chosen,
                })
        else:
            allow_split = as_bool(params.get('allow_split'), True)
            if allow_split and len(lines) > 1:
                for line in lines:
                    line_candidates = self._evaluate_all(
                        order, [line], params, day, moment)
                    line_chosen = self._choose(line_candidates)
                    if line_chosen is None:
                        line_decisions = []
                        break
                    line_decisions.append({
                        'line_id': as_int(line.get('fulfillment_line_id')
                                          or line.get('id')),
                        'location_id': as_int(line_chosen['location_id']),
                        'chosen': line_chosen,
                    })
                if len(line_decisions) == len(lines):
                    status = 'split'
                    split_reason = 'split_by_location'
            if status == 'selected':
                fallback_id = as_int(params.get('fallback_location_id'))
                if fallback_id:
                    found = rows(
                        self.ds,
                        'SELECT id, org_id, status FROM locations WHERE id = ?',
                        [fallback_id])
                    if found and str(found[0].get('status') or '') == 'active':
                        fallback_profile = {
                            'location_id': fallback_id,
                            'status': 'active', 'share_policy': 'shared',
                            'ownership_type': 'direct',
                            'is_ship_from_store_enabled': 1,
                            'effective_from': day,
                        }
                        fallback_eval = self._evaluate_candidate(
                            fallback_profile, order, lines, params, day, moment,
                            allow_missing_profile=True)
                        if fallback_eval['feasible']:
                            chosen = fallback_eval
                            status = 'fallback_warehouse'
                            line_decisions = [{
                                'line_id': as_int(line.get('fulfillment_line_id')
                                                  or line.get('id')),
                                'location_id': fallback_id,
                                'chosen': fallback_eval} for line in lines]
                if status == 'selected':
                    status = 'hold_order'

        task_id = None
        if status == 'hold_order' and effective_commit:
            task_id = self._create_task(
                order, '全渠道路由无可行门店，需人工选店/取消',
                '订单 %s 无可行候选门店' % (as_int(order.get('order_id')) or 0))
        selected_ids = {as_int(entry['location_id'])
                        for entry in line_decisions}
        if chosen is not None:
            selected_ids.add(as_int(chosen.get('location_id')))
        attribution_chosen = chosen or (
            line_decisions[0]['chosen'] if line_decisions else None)
        excluded_best, decision_cost_gap, policy_reason = self._attribute(
            candidates, selected_ids, attribution_chosen)
        outcome = 'blocked' if status == 'hold_order' else 'applied'
        action_result = {
            'status': status,
            'selected_location_id': (chosen or {}).get('location_id'),
            'score_breakdown': (chosen or {}).get('score_breakdown'),
            'candidates': [
                {'location_id': item.get('location_id'),
                 'feasible': item.get('feasible'),
                 'eligible': item.get('eligible'),
                 'score': item.get('score'),
                 'score_breakdown': item.get('score_breakdown'),
                 'excluded_reasons': item.get('excluded_reasons'),
                 'reasons': item.get('infeasible_reasons'),
                 'estimated_cost': item.get('estimated_cost'),
                 'rank': item.get('rank')}
                for item in candidates],
            'excluded_best': self._attribution_summary(excluded_best),
            'decision_cost_gap': decision_cost_gap,
            'policy_reason': policy_reason,
            'task_id': task_id,
        }
        if effective_commit:
            hit_trace = trace_key if outcome == 'applied' else trace_key + ':hold'
            self._log_decision(order, rule, hit_trace, outcome,
                               action_result, moment)
            if write_lines:
                for entry in line_decisions:
                    line = next((item for item in lines if as_int(
                        item.get('fulfillment_line_id') or item.get('id'))
                        == entry['line_id']), None)
                    if line is not None:
                        self._write_line_decision(
                            line, entry['chosen'], rule, moment, split_reason)
        selected_location = (chosen or {}).get('location_id')
        return {
            'status': status,
            'path': 'route',
            'evaluated_rules': rule.get('evaluated_rules'),
            'rule': {
                'id': rule.get('rule_id'),
                'version': rule.get('rule_version'),
                'matched': rule.get('matched'),
                'action': rule.get('action'),
            },
            'decision_key': (self._decision_key(rule, selected_location)
                             if selected_location else None),
            'selected_location_id': as_int(selected_location)
            if selected_location else None,
            'selected': chosen,
            'candidates': candidates,
            'excluded_best': self._attribution_summary(excluded_best),
            'decision_cost_gap': decision_cost_gap,
            'policy_reason': policy_reason,
            'plan': [
                {'line_id': entry['line_id'],
                 'location_id': entry['location_id'],
                 'promised_ship_date': entry['chosen'].get(
                     'promised_ship_date'),
                 'promised_delivery_date': entry['chosen'].get(
                     'promised_delivery_date'),
                 'score_breakdown': entry['chosen'].get('score_breakdown'),
                 'rule_id': rule.get('rule_id'),
                 'rule_version': rule.get('rule_version'),
                 'policy_reason': policy_reason}
                for entry in line_decisions],
            'split': status == 'split',
            'fallback': status == 'fallback_warehouse',
            'hit_log_trace_key': trace_key if effective_commit else None,
            'line_decisions': [
                {'line_id': entry['line_id'],
                 'location_id': entry['location_id'],
                 'decision_key': self._decision_key(rule, entry['location_id']),
                 'score': entry['chosen'].get('score'),
                 'promised_ship_date': entry['chosen'].get('promised_ship_date'),
                 'promised_delivery_date': entry['chosen'].get('promised_delivery_date')}
                for entry in line_decisions],
            'split_reason': split_reason,
            'task_id': task_id,
            'trace_key': trace_key,
            'action_result': action_result,
            'decided_at': moment,
            'dry_run': simulate,
            'force_location_id': force_location_id or None,
        }

    def preview(self, order: Dict[str, Any],
                lines: List[Dict[str, Any]],
                options: Optional[Dict[str, Any]] = None
                ) -> Dict[str, Any]:
        """只读路由预览（不落决策列、不写 rule_hit_log）。"""
        merged = dict(options or {})
        merged['preview'] = True
        return self._run(order, lines, commit=False, write_lines=False,
                         options=merged)

    def decide(self, order: Dict[str, Any],
               lines: List[Dict[str, Any]],
               options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """落库路由决策：写 fulfillment_order_lines 决策列 + rule_hit_log。

        ``options`` 支持 ``preview`` / ``dry_run``（两者均零副作用）、
        ``force_location_id``（强制指定门店，未通过硬过滤报错且不落库）、
        ``allowed_location_ids``（强制指定门店的数据范围校验）。
        """
        return self._run(order, lines, commit=True, write_lines=True,
                         options=options)
