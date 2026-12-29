# -*- coding: utf-8 -*-
"""供应商分级只读投影（SEG-R01~SEG-R05）。

提供四类派生结果，全部**只读**、不落库、不写入 vendor_account：

  - ABC 花费分层：近 12 个月采购金额降序累计，默认 A ≤ 80%、B ≤ 95%、其余 C；
    无交易 = ``unrated``。阈值可用控制参数
    ``supplier.segmentation.abc_a_threshold`` / ``..._b_threshold`` 覆盖。
  - Kraljic 象限：花费分位 × 供应风险分位；任一输入缺失返回 ``unknown``。
  - 绩效等级：只消费绩效对象确认结果（经 evaluation_plan_subject 关联，
    取最近确认结果）；无确认结果 → ``None``。
  - 风险等级：资质到期、生命周期、黑名单信号 → low / medium / high。

所有输出都带 ``as_of`` 与计算版本号 ``version``，便于复现（SEG-R05）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.parameter_reader import read_parameter
from meta.core.tenant_sql_guard import apply_tenant_scope

VERSION = 'seg-1'

RELATION_TABLE = 'party_relations'
PO_TABLE = 'purchase_orders'
QUALIFICATION_TABLE = 'supplier_qualifications'

ABC_A_PARAM = 'supplier.segmentation.abc_a_threshold'
ABC_B_PARAM = 'supplier.segmentation.abc_b_threshold'
DEFAULT_ABC_A = 0.8
DEFAULT_ABC_B = 0.95

SPEND_MONTHS = 12
SPEND_EXCLUDED_STATUSES = ('draft', 'cancelled')

ERROR_RELATION_NOT_FOUND = 'SUPPLIER_SEGMENTATION_RELATION_NOT_FOUND'

#: 生命周期阶段 → 供应风险分（0~1）
STAGE_RISK_SCORE = {
    'blacklisted': 1.0,
    'suspended': 0.7,
    'exited': 0.6,
    'prospective': 0.4,
    'temporary': 0.4,
    'registered': 0.3,
    'qualified': 0.1,
    'active': 0.1,
}

QUALIFICATION_RISK_SCORE = {'expired': 0.8, 'expiring': 0.5}


class SupplierSegmentationError(ValueError):
    """分级投影入参错误（带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.rule = code


def _parse_date(value: Any) -> date:
    if value in (None, ''):
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for pattern in ('%Y-%m-%d', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S'):
        try:
            return datetime.strptime(text[:len(pattern)], pattern).date()
        except ValueError:
            continue
    raise ValueError('无法解析日期: %r' % (value,))


def _percentile(value: Optional[float],
                peers: List[Optional[float]]) -> Optional[float]:
    """0~1 分位（并列取中位秩）；无有效 peer 输入时返回 None。"""
    if value is None:
        return None
    valid = [item for item in peers if item is not None]
    if not valid:
        return None
    total = len(valid)
    if total <= 1:
        return 1.0
    less = sum(1 for item in valid if item < value)
    equal = sum(1 for item in valid if item == value)
    return (less + max(equal - 1, 0) / 2.0) / (total - 1)


class SupplierSegmentationService:
    """供应商品类分级读模型（无写操作）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 对外契约
    # ------------------------------------------------------------------
    def get_segmentation(self, vendor_relation_id: Any, *,
                         as_of: Any = None) -> Dict[str, Any]:
        run_date = _parse_date(as_of)
        relation = self._load_relation(vendor_relation_id)
        if relation is None:
            raise SupplierSegmentationError(
                ERROR_RELATION_NOT_FOUND,
                '供应商关系不存在或不是 vendor: %r' % (vendor_relation_id,))

        party_id = relation.get('party2_id')
        spend_by_party = self._spend_by_party(run_date)
        spend = float(spend_by_party.get(party_id, 0.0) or 0.0)

        abc = self._abc(party_id, spend, spend_by_party, as_of=run_date)

        risk_detail = self._risk(relation)
        kraljic = self._kraljic(
            party_id, spend, spend_by_party,
            relation=relation, as_of=run_date)

        return {
            'vendor_relation_id': relation.get('id'),
            'as_of': run_date.isoformat(),
            'version': VERSION,
            'abc': abc,
            'kraljic': kraljic,
            # [SASS B4 2026-12-29] SEG-R04 消费绩效对象确认结果
            'performance': self._load_performance(relation),
            'risk': risk_detail,
        }

    # ------------------------------------------------------------------
    # 数据读取
    # ------------------------------------------------------------------
    def _load_performance(
            self, relation: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """最近一条 confirmed 绩效结果（经 evaluation_plan_subject 关联）。"""
        relation_id = (relation or {}).get('id')
        if relation_id is None:
            return None
        sql = (
            'SELECT er.id AS result_id, er.grade AS grade, '
            '       er.total_score AS normalized_score, '
            '       (SELECT ep.period_end FROM evaluation_plan_subjects eps '
            '          JOIN evaluation_plans ep ON ep.id = eps.plan_id '
            '         WHERE eps.id = er.plan_subject_id) AS period_end '
            'FROM evaluation_results er '
            "WHERE er.status = 'confirmed' "
            '  AND er.plan_subject_id IN ('
            '      SELECT id FROM evaluation_plan_subjects '
            '      WHERE supplier_relation_id = ?) '
            'ORDER BY period_end DESC, er.confirmed_at DESC, '
            '         er.id DESC LIMIT 1'
        )
        sql, params = apply_tenant_scope(
            sql, [relation_id], table='evaluation_results',
            data_source=self.ds)
        try:
            rows = self.ds.query(sql, params)
        except Exception:  # noqa: BLE001 - 缺表按无绩效数据（不猜测）
            return None
        if not rows:
            return None
        row = dict(rows[0])
        return {
            'result_id': row.get('result_id'),
            'grade': row.get('grade'),
            'normalized_score': row.get('normalized_score'),
            'period_end': row.get('period_end'),
        }

    def _load_relation(self, vendor_relation_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            "SELECT id, party2_id, le_org_id, lifecycle_stage "
            "FROM %s WHERE id = ? AND role = 'vendor' LIMIT 1" % RELATION_TABLE,
            [vendor_relation_id])
        return dict(rows[0]) if rows else None

    def _spend_by_party(self, run_date: date) -> Dict[Any, float]:
        """近 12 个月有效采购订单金额，按供应商 party 聚合。"""
        start = (run_date - timedelta(days=SPEND_MONTHS * 30)).isoformat()
        end_exclusive = (run_date + timedelta(days=1)).isoformat()
        placeholders = ', '.join('?' for _ in SPEND_EXCLUDED_STATUSES)
        try:
            rows = self.ds.query(
                'SELECT supplier_party_id AS party_id, '
                '       SUM(COALESCE(gross_amount, 0)) AS spend '
                'FROM %s '
                'WHERE order_date >= ? AND order_date < ? '
                '  AND supplier_party_id IS NOT NULL '
                '  AND status NOT IN (%s) '
                'GROUP BY supplier_party_id' % (PO_TABLE, placeholders),
                [start, end_exclusive, *SPEND_EXCLUDED_STATUSES])
        except Exception:  # noqa: BLE001 - 缺表按无交易处理
            return {}
        result: Dict[Any, float] = {}
        for row in rows or []:
            value = float(row.get('spend') or 0.0)
            if value > 0:
                result[row.get('party_id')] = value
        return result

    def _abc(self, party_id: Any, spend: float,
             spend_by_party: Dict[Any, float], *, as_of: date) -> Dict[str, Any]:
        peer_count = len(spend_by_party)
        ranked = sorted(spend_by_party.items(), key=lambda item: (-item[1], item[0]))
        total = sum(amount for _party, amount in ranked)

        if spend <= 0 or total <= 0 or party_id not in spend_by_party:
            return {
                'level': 'unrated',
                'spend': round(spend, 2),
                'share': None,
                'rank': None,
                'peer_count': peer_count,
            }

        a_threshold, b_threshold = self._abc_thresholds()
        cumulative_before = 0.0
        rank = None
        for index, (peer_party, amount) in enumerate(ranked, start=1):
            if peer_party == party_id:
                rank = index
                break
            cumulative_before += amount
        share_before = cumulative_before / total if total else 0.0

        if share_before < a_threshold:
            level = 'A'
        elif share_before < b_threshold:
            level = 'B'
        else:
            level = 'C'

        return {
            'level': level,
            'spend': round(spend, 2),
            'share': round(spend / total, 4),
            'rank': rank,
            'peer_count': peer_count,
        }

    def _abc_thresholds(self) -> tuple:
        a_value = read_parameter(self.ds, ABC_A_PARAM, DEFAULT_ABC_A)
        b_value = read_parameter(self.ds, ABC_B_PARAM, DEFAULT_ABC_B)
        try:
            a_threshold = float(a_value)
            b_threshold = float(b_value)
        except (TypeError, ValueError):
            return DEFAULT_ABC_A, DEFAULT_ABC_B
        if not 0 < a_threshold < b_threshold <= 1:
            return DEFAULT_ABC_A, DEFAULT_ABC_B
        return a_threshold, b_threshold

    # ------------------------------------------------------------------
    # 风险 / Kraljic
    # ------------------------------------------------------------------
    def _risk(self, relation: Dict[str, Any]) -> Dict[str, Any]:
        signals: List[str] = []
        level = 'low'

        stage = relation.get('lifecycle_stage')
        if stage == 'blacklisted':
            signals.append('BLACKLISTED')
        elif stage in ('suspended', 'exited'):
            signals.append('SUPPLIER_SUSPENDED')
        elif stage in ('prospective', 'temporary', 'registered'):
            signals.append('LIFECYCLE_UNQUALIFIED')

        if self._is_blacklisted(relation):
            if 'BLACKLISTED' not in signals:
                signals.append('BLACKLISTED')

        qual_status = self._qualification_status(relation.get('id'))
        if 'expired' in qual_status:
            signals.append('QUALIFICATION_EXPIRED')
        elif 'expiring' in qual_status:
            signals.append('QUALIFICATION_EXPIRING')

        high = {'BLACKLISTED', 'SUPPLIER_SUSPENDED', 'QUALIFICATION_EXPIRED'}
        if any(item in high for item in signals):
            level = 'high'
        elif signals:
            level = 'medium'

        return {'level': level, 'signals': signals}

    def _is_blacklisted(self, relation: Dict[str, Any]) -> bool:
        try:
            from meta.services.supplier_blacklist_service import (
                SupplierBlacklistService)
            return SupplierBlacklistService(self.ds).is_blacklisted(
                relation.get('party2_id'), le_org_id=relation.get('le_org_id'))
        except Exception:  # noqa: BLE001 - 读侧缺失不造风险
            return False

    def _qualification_status(self, relation_id: Any) -> List[str]:
        try:
            rows = self.ds.query(
                'SELECT status FROM %s WHERE party_relation_id = ?' %
                QUALIFICATION_TABLE, [relation_id])
        except Exception:  # noqa: BLE001 - 缺表视为无资质数据
            return []
        return [row.get('status') for row in rows or [] if row.get('status')]

    def _risk_scores(self) -> Dict[Any, Optional[float]]:
        """按供应商 party 汇总供应风险分；无任何输入 → None。"""
        try:
            relations = self.ds.query(
                "SELECT id, party2_id, lifecycle_stage FROM %s "
                "WHERE role = 'vendor'" % RELATION_TABLE)
        except Exception:  # noqa: BLE001
            return {}

        qual_by_relation: Dict[Any, List[str]] = {}
        try:
            qual_rows = self.ds.query(
                'SELECT party_relation_id, status FROM %s' % QUALIFICATION_TABLE)
            for row in qual_rows or []:
                qual_by_relation.setdefault(
                    row.get('party_relation_id'), []).append(row.get('status'))
        except Exception:  # noqa: BLE001
            qual_by_relation = {}

        scores: Dict[Any, Optional[float]] = {}
        for row in relations or []:
            candidates: List[float] = []
            stage_score = STAGE_RISK_SCORE.get(row.get('lifecycle_stage'))
            if stage_score is not None:
                candidates.append(stage_score)
            for status in qual_by_relation.get(row.get('id'), []):
                score = QUALIFICATION_RISK_SCORE.get(status)
                if score is not None:
                    candidates.append(score)
            party_id = row.get('party2_id')
            if candidates:
                previous = scores.get(party_id)
                best = max(candidates)
                if previous is None or best > previous:
                    scores[party_id] = best
            else:
                scores.setdefault(party_id, None)
        return scores

    def _kraljic(self, party_id: Any, spend: float,
                 spend_by_party: Dict[Any, float], *,
                 relation: Dict[str, Any],
                 as_of: date) -> Dict[str, Any]:
        unknown = {
            'quadrant': 'unknown',
            'spend_percentile': None,
            'risk_percentile': None,
        }
        if spend <= 0:
            return unknown

        risk_scores = self._risk_scores()
        target_risk = risk_scores.get(party_id)
        if target_risk is None:
            # 风险输入缺失：不得猜测（SEG-R03）
            return unknown

        if self._is_blacklisted(relation):
            target_risk = max(target_risk, STAGE_RISK_SCORE['blacklisted'])

        peer_parties = [party for party, amount in spend_by_party.items() if amount > 0]
        spend_peers = [spend_by_party.get(party) for party in peer_parties]
        risk_peers = [risk_scores.get(party) for party in peer_parties]

        spend_percentile = _percentile(spend, spend_peers)
        risk_percentile = _percentile(target_risk, risk_peers)
        if spend_percentile is None or risk_percentile is None:
            return unknown

        high_spend = spend_percentile >= 0.5
        high_risk = risk_percentile >= 0.5
        if high_spend and high_risk:
            quadrant = 'strategic'
        elif high_spend and not high_risk:
            quadrant = 'leverage'
        elif not high_spend and high_risk:
            quadrant = 'bottleneck'
        else:
            quadrant = 'non_critical'

        return {
            'quadrant': quadrant,
            'spend_percentile': round(spend_percentile, 4),
            'risk_percentile': round(risk_percentile, 4),
        }


__all__ = [
    'SupplierSegmentationError',
    'SupplierSegmentationService',
    'ERROR_RELATION_NOT_FOUND',
]