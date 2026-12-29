# -*- coding: utf-8 -*-
"""绩效评估评分内核（spec §7）。

职责（纯计算优先）:
  - 指标归一化：定量线性 / 定性比例 / 门槛项 / 阈值带；
  - 缺失策略：``exclude_renormalize`` / ``zero`` / ``fail`` / ``manual``；
  - 加权汇总：``Σ(normalized × weight) / Σ(weight)``（权重按百分比或小数均可）；
  - 三级否决：``indicator`` / ``dimension`` / ``overall``；
  - 评分落库：``evaluation_scores`` 按 (plan_subject_id, indicator_id) 幂等更新。

口径说明：归一化分固定 0–100；加权分快照 = ``normalized × weight``；
总分除以「入选权重合计」，因此权重合计 100 或 1.0 均得到同一结果。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.parameter_reader import read_parameter
from meta.core.rounding import round_amount

SCORE_TABLE = 'evaluation_scores'
INDICATOR_TABLE = 'evaluation_indicators'

SCORE_DECIMALS = 4
MISSING_POLICY_PARAM = 'evaluation.missing.default_policy'
DEFAULT_MISSING_POLICY = 'exclude_renormalize'

MISSING_POLICIES = ('exclude_renormalize', 'zero', 'fail', 'manual')
QUALITY_FLAGS = ('ok', 'estimated', 'missing', 'out_of_range')

ERROR_MISSING_VALUE = 'EVALUATION_SCORING_MISSING_VALUE'
ERROR_NO_VALID_INDICATOR = 'EVALUATION_SCORING_NO_VALID_INDICATOR'


class EvaluationScoringError(ValueError):
    """评分计算失败（携带稳定错误码）。"""

    def __init__(self, code: str, message: str,
                 field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.rule = code
        self.field_name = field_name


def _num(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _round(value: float) -> float:
    return float(round_amount(value, SCORE_DECIMALS))


def default_missing_policy(ds) -> str:
    """读取控制参数；缺表/None 回落 ``exclude_renormalize``。"""
    value = read_parameter(ds, MISSING_POLICY_PARAM, DEFAULT_MISSING_POLICY)
    policy = str(value or '').strip().lower()
    return policy if policy in MISSING_POLICIES else DEFAULT_MISSING_POLICY


def resolve_missing_policy(indicator: Dict[str, Any],
                           fallback: Optional[str] = None) -> str:
    policy = str(indicator.get('missing_policy') or '').strip().lower()
    if policy in MISSING_POLICIES:
        return policy
    if fallback in MISSING_POLICIES:
        return fallback
    return DEFAULT_MISSING_POLICY


def normalize_value(indicator: Dict[str, Any],
                    raw: Any) -> Optional[float]:
    """把原始值归一化到 0–100；无原始值返回 None。"""
    value = _num(raw)
    if value is None:
        return None
    metric_type = str(indicator.get('metric_type') or 'quantitative')

    if metric_type == 'gate':
        return 100.0 if value else 0.0

    if metric_type == 'qualitative':
        score_max = _num(indicator.get('score_max'))
        if score_max and score_max > 0:
            return _round(_clamp(value / score_max * 100.0))
        return _round(_clamp(value))

    # 定量：优先阈值带，其次线性映射
    bands = (indicator.get('source_params') or {}).get('threshold_bands') \
        if isinstance(indicator.get('source_params'), dict) else None
    if isinstance(bands, list):
        for band in bands:
            low = _num(band.get('min'))
            high = _num(band.get('max'))
            score = _num(band.get('score'))
            if score is None:
                continue
            if (low is None or value >= low) and (high is None or value <= high):
                return _round(_clamp(score))

    score_min = _num(indicator.get('score_min'))
    score_target = _num(indicator.get('score_target'))
    if score_min is None or score_target is None:
        return _round(_clamp(value))

    direction = str(indicator.get('direction') or 'higher_better')
    if direction == 'lower_better':
        if score_min == score_target:
            return 100.0 if value <= score_target else 0.0
        score = (score_min - value) / (score_min - score_target) * 100.0
    else:
        if score_min == score_target:
            return 100.0 if value >= score_target else 0.0
        score = (value - score_min) / (score_target - score_min) * 100.0
    return _round(_clamp(score))


def _extract(values: Dict[Any, Any], indicator_id: Any):
    raw = values.get(indicator_id)
    quality = None
    if isinstance(raw, dict):
        quality = raw.get('quality_flag')
        raw = raw.get('value')
    return raw, (quality or ('ok' if raw is not None else 'missing'))


def score_indicator(indicator: Dict[str, Any], raw_value: Any,
                    quality_flag: Optional[str] = None,
                    fallback_policy: Optional[str] = None) -> Dict[str, Any]:
    """单指标评分（不做否决，只给出基础归一化分）。"""
    quality = str(quality_flag or
                  ('ok' if raw_value is not None else 'missing')).lower()
    if quality not in QUALITY_FLAGS:
        quality = 'ok'
    policy = resolve_missing_policy(indicator, fallback_policy)
    weight = _num(indicator.get('weight')) or 0.0

    if raw_value is None or quality == 'missing':
        if policy == 'fail':
            raise EvaluationScoringError(
                ERROR_MISSING_VALUE,
                '指标 %s 缺失且缺失策略为 fail' % indicator.get('code'),
                str(indicator.get('code') or ''))
        return {
            'indicator_id': indicator.get('id'),
            'dimension': indicator.get('dimension'),
            'normalized_score': 0.0 if policy == 'zero' else None,
            'weight': weight,
            'weighted_score': 0.0 if policy == 'zero' else None,
            'quality_flag': 'missing',
            'missing_policy': policy,
            'included': policy == 'zero',
            'manual_required': policy == 'manual',
            'veto_scope': 'none',
        }

    normalized = normalize_value(indicator, raw_value)
    return {
        'indicator_id': indicator.get('id'),
        'dimension': indicator.get('dimension'),
        'normalized_score': normalized,
        'weight': weight,
        'weighted_score': _round(normalized * weight)
        if normalized is not None else None,
        'quality_flag': quality,
        'missing_policy': policy,
        'included': normalized is not None,
        'manual_required': False,
        'veto_scope': str(indicator.get('veto_scope') or 'none'),
    }


def _veto_hit(indicator: Dict[str, Any], item: Dict[str, Any]) -> bool:
    threshold = _num(indicator.get('veto_threshold'))
    if threshold is None or not item.get('included'):
        return False
    score = item.get('normalized_score')
    return score is not None and score < threshold


def evaluate(indicators: Iterable[Dict[str, Any]],
             values: Dict[Any, Any],
             fallback_policy: Optional[str] = None) -> Dict[str, Any]:
    """汇总一组指标评分。

    Args:
        indicators: 指标定义（含 id / weight / veto_scope / veto_threshold）。
        values: ``{indicator_id: raw}`` 或
            ``{indicator_id: {value, quality_flag}}``。
        fallback_policy: 指标未声明缺失策略时的默认策略。

    Returns:
        含 ``total_score`` / ``scores`` / ``veto`` 等字段的字典。
    """
    scored: List[Dict[str, Any]] = []
    veto_triggers: List[Dict[str, Any]] = []
    veto_dimensions = set()
    veto_overall = False

    for indicator in indicators:
        raw, quality = _extract(values, indicator.get('id'))
        item = score_indicator(indicator, raw, quality, fallback_policy)
        scope = item.get('veto_scope')
        if scope != 'none' and _veto_hit(indicator, item):
            trigger = {
                'indicator_id': indicator.get('id'),
                'dimension': indicator.get('dimension'),
                'scope': scope,
                'threshold': _num(indicator.get('veto_threshold')),
                'normalized_score': item.get('normalized_score'),
            }
            veto_triggers.append(trigger)
            if scope == 'indicator':
                item['normalized_score'] = 0.0
                item['weighted_score'] = 0.0
            elif scope == 'dimension':
                veto_dimensions.add(indicator.get('dimension'))
            elif scope == 'overall':
                veto_overall = True
        scored.append(item)

    if veto_dimensions:
        for item in scored:
            if item.get('dimension') in veto_dimensions:
                item['normalized_score'] = 0.0
                item['weighted_score'] = 0.0
                item['veto_scope'] = 'dimension'

    included = [item for item in scored if item.get('included')]
    weight_total = sum(item.get('weight') or 0.0 for item in included)
    weighted_total = sum(item.get('weighted_score') or 0.0
                         for item in included)

    veto_scope = 'none'
    if veto_overall:
        veto_scope = 'overall'
    elif veto_dimensions:
        veto_scope = 'dimension'
    elif veto_triggers:
        veto_scope = 'indicator'

    if veto_overall:
        total = 0.0
    elif weight_total <= 0:
        raise EvaluationScoringError(
            ERROR_NO_VALID_INDICATOR, '没有可参与计算的指标（权重合计为 0）')
    else:
        total = _round(weighted_total / weight_total)

    return {
        'total_score': total,
        'weights_total': _round(weight_total),
        'scores': scored,
        'excluded': [item['indicator_id'] for item in scored
                     if not item.get('included')],
        'manual_required': [item['indicator_id'] for item in scored
                            if item.get('manual_required')],
        'veto': {
            'vetoed': veto_scope != 'none',
            'scope': veto_scope,
            'triggers': veto_triggers,
            'dimensions': sorted(str(d) for d in veto_dimensions),
        },
    }


class EvaluationScoringService:
    """评分读写服务（纯计算复用上面的模块函数）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def list_indicators(self, template_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, template_id, code, name, dimension, weight, direction, '
            'metric_type, provider_code, source_params, score_min, score_target, '
            'score_max, missing_policy, veto_scope, veto_threshold, sort_order '
            'FROM %s WHERE template_id = ? ORDER BY sort_order, id'
            % INDICATOR_TABLE, [template_id])
        return [dict(row) for row in rows]

    def load_scores(self, plan_subject_id: Any) -> Dict[Any, Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT indicator_id, raw_value, quality_flag FROM %s '
            'WHERE plan_subject_id = ?' % SCORE_TABLE, [plan_subject_id])
        return {
            row['indicator_id']: {
                'value': row['raw_value'],
                'quality_flag': row['quality_flag'],
            }
            for row in rows
        }

    def save_scores(self, plan_subject_id: Any,
                    indicators: Iterable[Dict[str, Any]],
                    values: Dict[Any, Any],
                    value_source: str = 'auto',
                    actor: Any = None,
                    as_of: Optional[str] = None) -> List[Dict[str, Any]]:
        """把指标评分幂等写入 ``evaluation_scores``。"""
        now = as_of or datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        existing = {
            row['indicator_id']: row['id']
            for row in self.ds.query(
                'SELECT id, indicator_id FROM %s WHERE plan_subject_id = ?'
                % SCORE_TABLE, [plan_subject_id])
        }
        saved: List[Dict[str, Any]] = []
        for indicator in indicators:
            raw, quality = _extract(values, indicator.get('id'))
            item = score_indicator(indicator, raw, quality)
            record = {
                'plan_subject_id': plan_subject_id,
                'indicator_id': indicator.get('id'),
                'raw_value': _num(raw),
                'normalized_score': item.get('normalized_score'),
                'weight_snapshot': item.get('weight'),
                'weighted_score': item.get('weighted_score'),
                'value_source': value_source,
                'as_of': now,
                'quality_flag': item.get('quality_flag'),
                'updated_by': actor,
            }
            score_id = existing.get(indicator.get('id'))
            if score_id:
                self.ds.update(SCORE_TABLE, score_id, record)
            else:
                record['created_by'] = actor
                score_id = self.ds.insert(SCORE_TABLE, record)
            record['id'] = score_id
            saved.append(record)
        return saved