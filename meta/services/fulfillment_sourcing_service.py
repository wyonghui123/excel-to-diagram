# -*- coding: utf-8 -*-
"""履约寻源决策 —— 规则求值 + 决策依据留痕（T16）。

依据: docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
      §0.8（与工作流模板选择解耦）、§6.5（寻源决策新增服务）、§9.2 T16。

口径:
  · 输入：需求（履约计划行/订单行数量）+ 候选地点 + 实时可用量 +
    运输成本/时效 + 渠道优先级。
  · 规则优先级（§6.5）:
      1. 单点满足整单优先；
      2. 可用量充足优先；
      3. 距离/时效最优；
      4. 成本最优；
      5. 拆单仅在收益大于新增运费与体验损失时发生。
  · 输出：履约行 → 地点/数量分配；`apply_decision` 经 T15
    `create_fulfillment_lines` 建行（幂等键 = 决策摘要），再按履约行写预留，
    **不直接写库存余额**。
  · 决策留痕：`record_decision` / `apply_decision` 写 `audit_logs`（business），
    载荷含规则轨迹、候选排序、分配结果与解释文本，供审计回放。
  · 与 `fulfillment_routing_service`（工作流模板选择）解耦：本服务只决定
    「从哪个库位、分配多少」，不选择流程模板。
"""

import hashlib
import json
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DECISION_SINGLE = 'single'
DECISION_SPLIT = 'split'
DECISION_UNFULFILLABLE = 'unfulfillable'

SPLIT_REASON_MULTI_LOCATION = 'multi_location'
AUDIT_OBJECT_TYPE = 'fulfillment_order_line'
AUDIT_ACTION = 'SOURCING_DECISION'

QTY_EPS = 1e-6


class SourcingDecisionError(ValueError):
    """寻源决策拒绝。`rule` 供调用方与前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.details = details or {}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == '':
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _opt_num(value: Any) -> Optional[float]:
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> Optional[int]:
    try:
        if value is None or value == '':
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _fmt(value: Any) -> str:
    number = _opt_num(value)
    return '%g' % number if number is not None else '-'


class FulfillmentSourcingService:
    """履约寻源决策服务（单点优先 / 多库位拆单 / 决策留痕）。"""

    def __init__(self, data_source, availability_service=None,
                 reservation_service=None, fulfillment_service=None):
        self.ds = data_source
        self._availability = availability_service
        self._reservations = reservation_service
        self._fulfillment = fulfillment_service

    # ------------------------------------------------------------------
    # 决策求值
    # ------------------------------------------------------------------
    def decide(self, demand: Dict[str, Any],
               candidates: Optional[List[Dict[str, Any]]] = None, *,
               location_profiles: Optional[Dict[Any, Dict[str, Any]]] = None,
               split_config: Optional[Dict[str, Any]] = None,
               audit: bool = False,
               user_id: Any = None) -> Dict[str, Any]:
        """按 §6.5 规则求值，返回可解释的分配结果。

        `demand` 必填: `qty`；候选为实时可用量时还需 `org_id` / `item_id`。
        `candidates` 为空时经 `stock_availability_service.eligible_locations`
        取候选，并用 `location_profiles` 补充时效/距离/运费/渠道优先级。
        """
        normalized = self._normalize_demand(demand)
        requested = normalized['qty']
        split_cfg = dict(split_config or {})

        if candidates is None:
            raw_candidates = self._load_candidates(normalized)
        else:
            raw_candidates = candidates
        pool = self._normalize_candidates(raw_candidates, location_profiles)

        trace: List[Dict[str, Any]] = []
        allocations: List[Dict[str, Any]] = []
        decision = DECISION_UNFULFILLABLE
        explanation = ''
        split_economics: Dict[str, Any] = {}

        if not pool:
            trace.append({
                'rule': 1, 'name': 'single_point_preference', 'passed': False,
                'candidate_location_ids': [],
                'note': '无可用候选地点',
            })
            explanation = '所有候选地点可用量为 0，无法寻源。'
        else:
            singles = [c for c in pool if c['available_qty'] + QTY_EPS >= requested]
            trace.append({
                'rule': 1, 'name': 'single_point_preference',
                'passed': bool(singles),
                'candidate_location_ids': [c['location_id'] for c in singles],
            })
            if singles:
                ranked = sorted(singles, key=self._rank_key)
                trace.append({
                    'rule': 2, 'name': 'sufficient_availability', 'passed': True,
                    'requested_qty': requested,
                    'candidate_location_ids': [c['location_id'] for c in ranked],
                    'note': '单点候选均满足整单，进入时效/成本排序',
                })
                trace.append({
                    'rule': 3, 'name': 'lead_time_distance',
                    'ranking': self._attribute_ranking(ranked, (
                        'lead_time_hours', 'distance_km'))})
                trace.append({
                    'rule': 4, 'name': 'cost',
                    'ranking': self._attribute_ranking(ranked, ('shipping_cost',))})
                trace.append({
                    'rule': 5, 'name': 'split_economics', 'applicable': False,
                    'passed': None,
                    'note': '单点已满足整单，不进入拆单判定',
                })
                chosen = ranked[0]
                allocations = [self._allocation(chosen, requested)]
                decision = DECISION_SINGLE
                explanation = (
                    '单点满足整单：库位 %s 可用 %s ≥ 需求 %s，'
                    '时效 %sh、距离 %skm、运费 %s 最优。'
                    % (chosen['location_id'], _fmt(chosen['available_qty']),
                       _fmt(requested), _fmt(chosen['lead_time_hours']),
                       _fmt(chosen['distance_km']),
                       _fmt(chosen['shipping_cost'])))
            else:
                ordered = sorted(pool, key=self._greedy_key)
                trace.append({
                    'rule': 2, 'name': 'sufficient_availability', 'passed': False,
                    'requested_qty': requested,
                    'ranking': [{'location_id': c['location_id'],
                                 'available_qty': c['available_qty']}
                                for c in ordered],
                    'note': '无单点满足整单，按可用量降序累计覆盖',
                })
                allocations, remaining = self._greedy_fill(ordered, requested)
                covered = requested - remaining
                trace.append({
                    'rule': 3, 'name': 'lead_time_distance',
                    'ranking': self._attribute_ranking(ordered, (
                        'lead_time_hours', 'distance_km'))})
                trace.append({
                    'rule': 4, 'name': 'cost',
                    'ranking': self._attribute_ranking(ordered, (
                        'shipping_cost',))})
                split_economics = self._evaluate_split_economics(
                    requested, ordered, allocations, remaining, split_cfg)
                trace.append({
                    'rule': 5, 'name': 'split_economics', 'applicable': True,
                    **split_economics,
                })
                if allocations and split_economics['passed']:
                    decision = DECISION_SPLIT if len(allocations) > 1 else DECISION_SINGLE
                    explanation = self._split_explanation(
                        allocations, split_economics, requested, covered)
                elif allocations:
                    best = sorted(
                        pool,
                        key=lambda c: (-c['available_qty'], self._rank_key(c)))[0]
                    qty = min(requested, best['available_qty'])
                    allocations = [self._allocation(best, qty)]
                    decision = DECISION_SINGLE
                    shortfall = requested - qty
                    explanation = (
                        '无单点满足且拆单收益未覆盖新增成本：按库位 %s 分配 %s，'
                        '欠量 %s。%s'
                        % (best['location_id'], _fmt(qty), _fmt(shortfall),
                           split_economics.get('note', '')))
                else:
                    decision = DECISION_UNFULFILLABLE
                    explanation = '所有候选地点可用量为 0，无法寻源。'

        allocated = sum(a['qty'] for a in allocations)
        shortfall = max(0.0, requested - allocated)
        result = {
            'decision': decision,
            'single_point': len(allocations) == 1,
            'split_reason': (SPLIT_REASON_MULTI_LOCATION
                             if decision == DECISION_SPLIT else None),
            'requested_qty': requested,
            'allocated_qty': allocated,
            'shortfall_qty': shortfall,
            'allocations': allocations,
            'rule_trace': trace,
            'split_economics': split_economics if decision == DECISION_SPLIT else {},
            'explanation': explanation,
            'demand': normalized,
            'inputs_digest': self._digest(normalized, pool),
        }
        if audit:
            result['audit_written'] = self.record_decision(
                result, object_id=normalized.get('schedule_line_id'),
                user_id=user_id)
        return result

    # ------------------------------------------------------------------
    # 决策留痕
    # ------------------------------------------------------------------
    def record_decision(self, decision: Dict[str, Any], *,
                        object_id: Any = None,
                        user_id: Any = None,
                        extra_fields: Optional[Dict[str, Any]] = None) -> bool:
        """把决策依据写入业务审计；审计失败不影响业务结果。"""
        if not isinstance(decision, dict) or 'decision' not in decision:
            raise SourcingDecisionError(
                '待留痕的决策结果非法', field_name='decision',
                rule='SRC_DECISION_INVALID')
        demand = decision.get('demand') or {}
        oid = object_id if object_id is not None else demand.get('schedule_line_id')
        extra = {
            'decision': decision.get('decision'),
            'requested_qty': decision.get('requested_qty'),
            'allocated_qty': decision.get('allocated_qty'),
            'shortfall_qty': decision.get('shortfall_qty'),
            'allocations': decision.get('allocations'),
            'rule_trace': decision.get('rule_trace'),
            'explanation': decision.get('explanation'),
            'inputs_digest': decision.get('inputs_digest'),
        }
        if extra_fields:
            extra.update(extra_fields)
        try:
            from meta.core.audit_service import write_business_audit
            return bool(write_business_audit(
                self.ds, AUDIT_OBJECT_TYPE, oid if oid is not None else 0,
                AUDIT_ACTION, user_id=user_id, extra=extra))
        except Exception as exc:  # noqa: BLE001 审计失败不得阻断业务
            logger.warning('[sourcing] 决策审计写入失败: %s', exc)
            return False

    # ------------------------------------------------------------------
    # 落执行：建履约行 + 写预留
    # ------------------------------------------------------------------
    def apply_decision(self, schedule_line_id: Any,
                       decision: Dict[str, Any], *,
                       decision_key: Any = None,
                       reserve: bool = True,
                       user_id: Any = None,
                       audit: bool = True) -> Dict[str, Any]:
        """把决策落到 T15 履约行，并按行写预留（不写库存余额）。"""
        allocations = list(decision.get('allocations') or [])
        if decision.get('decision') == DECISION_UNFULFILLABLE or not allocations:
            raise SourcingDecisionError(
                '寻源决策无可执行分配', field_name='decision',
                rule='SRC_NO_ALLOCATION',
                details={'decision': decision.get('decision')})
        key = str(decision_key or '').strip()
        if not key:
            digest = str(decision.get('inputs_digest') or '').strip()
            key = ('sourcing-%s' % digest) if digest else ''
        if not key:
            raise SourcingDecisionError(
                '落执行必须提供决策键或决策摘要', field_name='decision_key',
                rule='SRC_DECISION_KEY_REQUIRED')

        split_reason = (SPLIT_REASON_MULTI_LOCATION
                        if decision.get('decision') == DECISION_SPLIT else None)
        lines = []
        for alloc in allocations:
            qty = _num(alloc.get('qty'))
            if qty <= QTY_EPS:
                continue
            lines.append({
                'location_id': alloc.get('location_id'),
                'qty_requested': qty,
                'allocated_available_qty': alloc.get('available_qty'),
                'split_reason': split_reason,
            })
        if not lines:
            raise SourcingDecisionError(
                '寻源分配数量均为 0', field_name='allocations',
                rule='SRC_NO_ALLOCATION')

        result = self._fulfillment_service().create_fulfillment_lines(
            schedule_line_id, key, lines)
        created_lines = list(result.get('lines') or [])

        reservations: List[Dict[str, Any]] = []
        if reserve and self._reservations is not None:
            demand = decision.get('demand') or {}
            for line in created_lines:
                reservations.append(self._reservations.create_reservation(
                    self._reservation_payload(demand, line, key, user_id)))

        audit_written = False
        if audit and not result.get('replayed'):
            audit_written = self.record_decision(
                decision, object_id=schedule_line_id, user_id=user_id,
                extra_fields={
                    'decision_key': key,
                    'fulfillment_line_ids': [line.get('id') for line in created_lines],
                })
        return {
            'decision_key': key,
            'replayed': bool(result.get('replayed')),
            'lines': created_lines,
            'reservations': reservations,
            'audit_written': audit_written,
        }

    # ------------------------------------------------------------------
    # 内部：输入归一
    # ------------------------------------------------------------------
    def _normalize_demand(self, demand: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(demand or {})
        qty = _num(data.get('qty'))
        if qty <= QTY_EPS:
            raise SourcingDecisionError(
                '寻源需求数量必须大于 0', field_name='qty',
                rule='SRC_QTY_INVALID', details={'qty': data.get('qty')})
        normalized = {
            'qty': qty,
            'org_id': _to_int(data.get('org_id')),
            'item_id': _to_int(data.get('item_id')),
            'uom_id': _to_int(data.get('uom_id')),
            'schedule_line_id': data.get('schedule_line_id'),
            'sales_order_line_id': data.get('sales_order_line_id'),
            'order_id': data.get('order_id'),
            'channel': data.get('channel'),
            'peg_type': data.get('peg_type') or 'hard',
            'stock_segment_type': data.get('stock_segment_type'),
            'project_id': data.get('project_id'),
            'project_task_id': data.get('project_task_id'),
            'owner_party_id': data.get('owner_party_id'),
            'reservation_valid_from': data.get('reservation_valid_from'),
            'reservation_valid_to': data.get('reservation_valid_to'),
        }
        return normalized

    def _load_candidates(self, demand: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not demand.get('org_id') or not demand.get('item_id'):
            raise SourcingDecisionError(
                '未提供候选地点时必须指定 org_id / item_id 以取实时可用量',
                field_name='candidates', rule='SRC_CANDIDATES_REQUIRED')
        segment = {}
        for field in ('stock_segment_type', 'project_id', 'project_task_id',
                      'sales_order_line_id', 'owner_party_id'):
            if demand.get(field) is not None:
                segment[field] = demand[field]
        return self._availability_service().eligible_locations(
            demand['org_id'], demand['item_id'], segment=segment or None) or []

    def _normalize_candidates(self, candidates: Any,
                              location_profiles: Optional[Dict[Any, Dict[str, Any]]]
                              ) -> List[Dict[str, Any]]:
        profiles = {}
        for key, value in (location_profiles or {}).items():
            profiles[str(key)] = dict(value or {})
        merged: Dict[str, Dict[str, Any]] = {}
        for raw in candidates or []:
            if not isinstance(raw, dict):
                continue
            location_id = raw.get('location_id')
            if location_id is None:
                continue
            key = str(location_id)
            profile = profiles.get(key, {})
            source = dict(profile)
            source.update({k: v for k, v in raw.items() if v is not None})
            available = _num(source.get('available_qty',
                                       source.get('available', 0)))
            item = merged.get(key)
            if item is None:
                merged[key] = {
                    'location_id': location_id,
                    'available_qty': available,
                    'lead_time_hours': _opt_num(source.get('lead_time_hours')),
                    'distance_km': _opt_num(source.get('distance_km')),
                    'shipping_cost': _num(source.get('shipping_cost')),
                    'priority': _opt_num(source.get('priority')),
                }
            else:
                item['available_qty'] += available
        return [c for c in merged.values() if c['available_qty'] > QTY_EPS]

    @staticmethod
    def _rank_key(candidate: Dict[str, Any]):
        """规则 3（时效→距离）→ 规则 4（成本）→ 渠道优先级 → 稳定 id。"""
        inf = float('inf')
        return (
            candidate['lead_time_hours'] if candidate['lead_time_hours'] is not None else inf,
            candidate['distance_km'] if candidate['distance_km'] is not None else inf,
            candidate['shipping_cost'],
            candidate['priority'] if candidate['priority'] is not None else inf,
            str(candidate['location_id']),
        )

    @staticmethod
    def _greedy_key(candidate: Dict[str, Any]):
        """拆单累计：可用量优先（规则 2），其余同 `_rank_key`。"""
        return (-candidate['available_qty'],) + FulfillmentSourcingService._rank_key(candidate)

    @staticmethod
    def _greedy_fill(candidates: List[Dict[str, Any]], requested: float):
        remaining = requested
        allocations: List[Dict[str, Any]] = []
        for candidate in candidates:
            if remaining <= QTY_EPS:
                break
            qty = min(remaining, candidate['available_qty'])
            if qty <= QTY_EPS:
                continue
            allocations.append(FulfillmentSourcingService._allocation(candidate, qty))
            remaining -= qty
        return allocations, max(0.0, remaining)

    @staticmethod
    def _allocation(candidate: Dict[str, Any], qty: float) -> Dict[str, Any]:
        return {
            'location_id': candidate['location_id'],
            'qty': qty,
            'available_qty': candidate['available_qty'],
            'lead_time_hours': candidate['lead_time_hours'],
            'distance_km': candidate['distance_km'],
            'shipping_cost': candidate['shipping_cost'],
            'priority': candidate['priority'],
        }

    @staticmethod
    def _attribute_ranking(candidates: List[Dict[str, Any]],
                           fields) -> List[Dict[str, Any]]:
        return [dict({'location_id': c['location_id']},
                     **{field: c.get(field) for field in fields})
                for c in candidates]

    @staticmethod
    def _evaluate_split_economics(requested: float,
                                  candidates: List[Dict[str, Any]],
                                  allocations: List[Dict[str, Any]],
                                  remaining: float,
                                  config: Dict[str, Any]) -> Dict[str, Any]:
        penalty_per_unit = _num(config.get('shortfall_penalty_per_unit'))
        freight_per_location = _num(config.get('freight_per_extra_location'))
        experience_penalty = _num(config.get('split_experience_penalty'))
        best_single_available = max(
            (c['available_qty'] for c in candidates), default=0.0)
        single_shortfall = max(0.0, requested - best_single_available)
        shortfall_avoided = max(0.0, single_shortfall - remaining)
        benefit = shortfall_avoided * penalty_per_unit
        extra_freight = (sum(a['shipping_cost'] for a in allocations[1:])
                         + max(0, len(allocations) - 1) * freight_per_location)
        extra_cost = extra_freight + experience_penalty
        if penalty_per_unit <= 0:
            passed = True
            note = '未配置欠量惩罚，按履约优先允许拆单'
        else:
            passed = benefit > extra_cost
            note = ('拆单收益 %s %s 新增运费 %s + 体验损失 %s'
                    % (_fmt(benefit), '>' if passed else '<=',
                       _fmt(extra_freight), _fmt(experience_penalty)))
        return {
            'passed': passed,
            'shortfall_avoided': shortfall_avoided,
            'benefit': benefit,
            'extra_freight': extra_freight,
            'experience_penalty': experience_penalty,
            'extra_cost': extra_cost,
            'note': note,
        }

    @staticmethod
    def _split_explanation(allocations: List[Dict[str, Any]],
                           economics: Dict[str, Any],
                           requested: float, covered: float) -> str:
        legs = '、'.join('%s×%s' % (a['location_id'], _fmt(a['qty']))
                        for a in allocations)
        return (
            '无单点满足整单，按可用量优先拆 %s 个库位（%s），合计 %s/%s；%s。'
            % (len(allocations), legs, _fmt(covered), _fmt(requested),
               economics.get('note', '')))

    @staticmethod
    def _digest(demand: Dict[str, Any],
                candidates: List[Dict[str, Any]]) -> str:
        payload = {'demand': demand, 'candidates': candidates}
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                         default=str)
        return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]

    # ------------------------------------------------------------------
    # 内部：协作服务惰性装配（避免循环导入 / 测试注入）
    # ------------------------------------------------------------------
    def _availability_service(self):
        if self._availability is None:
            from meta.services.stock_availability_service import (
                StockAvailabilityService,
            )
            self._availability = StockAvailabilityService(self.ds)
        return self._availability

    def _fulfillment_service(self):
        if self._fulfillment is None:
            from meta.services.sales_order_fulfillment_service import (
                SalesOrderFulfillmentService,
            )
            self._fulfillment = SalesOrderFulfillmentService(self.ds)
        return self._fulfillment

    @staticmethod
    def _reservation_payload(demand: Dict[str, Any], line: Dict[str, Any],
                             key: str, user_id: Any) -> Dict[str, Any]:
        line_id = line.get('id')
        return {
            'reservation_key': 'sourcing:%s:%s' % (key, line_id),
            'org_id': demand.get('org_id'),
            'item_id': demand.get('item_id'),
            'uom_id': demand.get('uom_id'),
            'demand_object_type': 'fulfillment_line',
            'demand_object_id': line_id,
            'sales_order_line_id': (demand.get('sales_order_line_id')
                                    or line.get('order_line_id')),
            'location_id': line.get('location_id'),
            'qty_reserved': line.get('qty_requested'),
            'peg_type': demand.get('peg_type') or 'hard',
            'stock_segment_type': demand.get('stock_segment_type'),
            'project_id': demand.get('project_id'),
            'project_task_id': demand.get('project_task_id'),
            'owner_party_id': demand.get('owner_party_id'),
            'valid_from': demand.get('reservation_valid_from'),
            'valid_to': demand.get('reservation_valid_to'),
            'source_doc_type': 'sales_order',
            'source_doc_id': demand.get('order_id'),
            'remark': 'sourcing_decision:%s' % key,
            'created_by': user_id,
        }