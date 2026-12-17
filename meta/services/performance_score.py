# -*- coding: utf-8 -*-
"""HCM B3 绩效评分纯函数（无 IO）。

依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §15.4（评分计算边界规则）/
      §15.5（有效评级决策表）。
- 只计 MANAGER 评级（可指定 manager_employee_id 过滤：经理转移后只取现任经理那条）。
- 中间精度（section 分 / raw）保留 4 位小数（ROUND_HALF_UP）；
  最终 overall_score / calculated_score 量化 2 位（ROUND_HALF_UP）。
- 评级映射：取 |level.score - score| 最近档，等距取较小 score；超出范围仍取最近档。
- effective_level(review) = COALESCE(calibrated_level_id, rating_level_id)，不落列。
- MANUAL：calculated_score 恒为 NULL；只传 level 则 overall_score=level.score，
  只传 score 则映射 level，两者都传须 |score - level.score| < 0.005。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

Q2 = Decimal('0.01')
Q4 = Decimal('0.0001')


class PerformanceError(Exception):
    """绩效域统一业务错误（code / message / http_status）。"""

    def __init__(self, code: str, message: str = '', http_status: int = 422,
                 detail: Optional[Dict[str, Any]] = None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.http_status = int(http_status)
        self.detail = detail or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'error': {'code': self.code, 'message': self.message,
                          'details': self.detail}}


def _to_decimal(value: Any, code: str = 'PERF_NUMBER_INVALID') -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise PerformanceError(code, '数值格式非法: %r' % (value,), 422)


def _quantize(value: Decimal, q: Decimal = Q2) -> Decimal:
    return value.quantize(q, rounding=ROUND_HALF_UP)


def _row(value: Any) -> Dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    return dict(value)


def effective_level(review: Any) -> Optional[int]:
    """有效评级 = COALESCE(calibrated_level_id, rating_level_id)。"""
    data = _row(review)
    calibrated = data.get('calibrated_level_id')
    if calibrated is not None:
        return int(calibrated)
    rating = data.get('rating_level_id')
    return int(rating) if rating is not None else None


def map_score_to_level(scale_levels: Iterable[Any], score: Any) -> Optional[int]:
    """在量表档位中取与 score 最近者；等距取 score 较小者；空量表 422。"""
    levels = [_row(level) for level in (scale_levels or ())]
    levels = [lvl for lvl in levels
              if lvl.get('id') is not None and lvl.get('score') is not None]
    if not levels:
        raise PerformanceError('PERF_SCALE_LEVEL_MISSING', '评分量表无可用档位', 422)
    target = _to_decimal(score)
    best = None
    best_key = None
    for lvl in levels:
        lvl_score = _to_decimal(lvl['score'])
        key = (abs(lvl_score - target), lvl_score)
        if best_key is None or key < best_key:
            best_key = key
            best = lvl
    return int(best['id'])


def validate_manual_input(
        overall_score: Any = None,
        rating_level_id: Any = None,
        scale_levels: Iterable[Any] = ()) -> Tuple[Decimal, int]:
    """校验 MANUAL / override 的 (overall_score, rating_level_id) 入参。

    返回 (量化后的 overall_score, rating_level_id)。
    """
    levels = [_row(level) for level in (scale_levels or ())]
    by_id = {int(lvl['id']): lvl for lvl in levels if lvl.get('id') is not None}
    if overall_score is None and rating_level_id is None:
        raise PerformanceError('PERF_SCORE_INPUT_REQUIRED',
                               '必须提供 overall_score 或 rating_level_id', 422)
    level = None
    if rating_level_id is not None:
        try:
            level = by_id.get(int(rating_level_id))
        except (TypeError, ValueError):
            level = None
        if level is None:
            raise PerformanceError('PERF_SCALE_LEVEL_INVALID',
                                   '评分档位不属于模板量表', 422)
    if overall_score is None:
        score = _quantize(_to_decimal(level['score']))
        return score, int(level['id'])
    score = _quantize(_to_decimal(overall_score))
    if level is None:
        mapped = map_score_to_level(levels, score)
        return score, int(mapped)
    level_score = _to_decimal(level['score'])
    if abs(score - level_score) >= Decimal('0.005'):
        raise PerformanceError('PERF_SCORE_LEVEL_MISMATCH',
                               'overall_score 与 rating_level_id 不一致', 422)
    return score, int(level['id'])


def compute_scores(template: Any, sections: Iterable[Any], items: Iterable[Any],
                   ratings: Iterable[Any],
                   manager_employee_id: Optional[int] = None) -> Dict[str, Any]:
    """按模板计分方式计算 section 分 / 总分 / 评级档。

    template: dict，需含 calc_method（WEIGHTED_AVERAGE / MANUAL）与
              scale_levels（[{id, score}]）。
    sections: 模板分区 [{id, section_type, weight}]
    items:    评审项 [{id, section_id, item_type, ref_id, weight}]
    ratings:  评分行 [{item_id, rater_role, rater_employee_id, rating_level_id}]
    manager_employee_id: 若提供，只取该经理的 MANAGER 评分（经理转移后口径）。

    返回:
      {
        'calc_method', 'sections': [{section_id, section_type, weight,
          raw_score, item_count}], 'raw', 'overall_score',
        'calculated_score', 'rating_level_id'
      }
    """
    tpl = _row(template)
    calc_method = str(tpl.get('calc_method') or 'WEIGHTED_AVERAGE')
    if calc_method == 'MANUAL':
        return {
            'calc_method': 'MANUAL',
            'sections': [],
            'raw': None,
            'overall_score': None,
            'calculated_score': None,
            'rating_level_id': None,
        }
    if calc_method != 'WEIGHTED_AVERAGE':
        raise PerformanceError('PERF_CALC_METHOD_UNSUPPORTED',
                               '不支持的计分方式: %s' % calc_method, 422)

    scale_levels = [_row(lvl) for lvl in (tpl.get('scale_levels') or ())]
    level_score_by_id: Dict[int, Decimal] = {}
    for lvl in scale_levels:
        if lvl.get('id') is None or lvl.get('score') is None:
            continue
        level_score_by_id[int(lvl['id'])] = _to_decimal(lvl['score'])

    section_rows = {int(sec['id']): _row(sec) for sec in (sections or ())
                    if _row(sec).get('id') is not None}
    item_rows = {int(item['id']): _row(item) for item in (items or ())
                 if _row(item).get('id') is not None}

    # 过滤 MANAGER 评分：仅 rating_level_id 非空，且（若指定）属于现任经理
    manager_rating: Dict[int, int] = {}
    for rating in (ratings or ()):
        row = _row(rating)
        if row.get('rater_role') != 'MANAGER':
            continue
        if row.get('rating_level_id') is None:
            continue
        item_id = row.get('item_id')
        if item_id is None or int(item_id) not in item_rows:
            continue
        if manager_employee_id is not None:
            rater = row.get('rater_employee_id')
            if rater is None or int(rater) != int(manager_employee_id):
                continue
        manager_rating[int(item_id)] = int(row['rating_level_id'])

    section_acc: Dict[int, Dict[str, Any]] = {}
    for item_id, level_id in manager_rating.items():
        item = item_rows[item_id]
        section_id = item.get('section_id')
        if section_id is None or int(section_id) not in section_rows:
            continue
        sec = section_rows[int(section_id)]
        if sec.get('section_type') == 'SUMMARY':
            continue
        level_score = level_score_by_id.get(level_id)
        if level_score is None:
            raise PerformanceError('PERF_SCALE_LEVEL_INVALID',
                                   '评分档位 %s 不属于模板量表' % level_id, 422)
        weight = item.get('weight')
        weight_dec = Decimal('1') if weight is None else _to_decimal(weight)
        if weight_dec <= 0:
            raise PerformanceError('PERF_ITEM_WEIGHT_INVALID',
                                   '评审项权重必须 > 0', 422)
        acc = section_acc.setdefault(int(section_id), {'sum_w': Decimal('0'),
                                                       'sum_ws': Decimal('0'),
                                                       'count': 0})
        acc['sum_w'] += weight_dec
        acc['sum_ws'] += weight_dec * level_score
        acc['count'] += 1

    participating: List[Tuple[Dict[str, Any], Decimal, Decimal]] = []
    for section_id, acc in section_acc.items():
        if acc['sum_w'] <= 0:
            continue
        raw_section = _quantize(acc['sum_ws'] / acc['sum_w'], Q4)
        sec = section_rows[section_id]
        weight = sec.get('weight')
        sec_weight = Decimal('1') if weight is None else _to_decimal(weight)
        if sec_weight <= 0:
            raise PerformanceError('PERF_SECTION_WEIGHT_INVALID',
                                   '参与计分的分区权重必须 > 0', 422)
        participating.append((sec, raw_section, sec_weight))

    if not participating:
        raise PerformanceError('PERF_NO_RATED_ITEMS', '没有可计分的经理评分', 422)

    total_w = sum((w for _sec, _score, w in participating), Decimal('0'))
    weighted = sum((sec_score * w for _sec, sec_score, w in participating),
                   Decimal('0'))
    raw = _quantize(weighted / total_w, Q4)
    overall = _quantize(raw, Q2)
    rating_level_id = map_score_to_level(scale_levels, overall)

    section_results = [
        {
            'section_id': int(sec['id']),
            'section_type': sec.get('section_type'),
            'weight': float(sec_weight),
            'raw_score': float(sec_score),
            'item_count': section_acc[int(sec['id'])]['count'],
        }
        for sec, sec_score, sec_weight in participating
    ]
    return {
        'calc_method': 'WEIGHTED_AVERAGE',
        'sections': section_results,
        'raw': float(raw),
        'overall_score': float(overall),
        'calculated_score': float(overall),
        'rating_level_id': int(rating_level_id),
    }
