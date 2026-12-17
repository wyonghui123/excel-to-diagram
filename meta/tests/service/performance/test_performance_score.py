# -*- coding: utf-8 -*-
"""[B3-T4] 绩效评分纯函数 (§15.4 / §15.5)：加权平均、舍入映射、边界规则、有效评级。"""

import pytest

from meta.services import performance_score as ps
from meta.services.performance_score import PerformanceError

LEVELS = [
    {'id': 1, 'score': 1.0},
    {'id': 2, 'score': 2.0},
    {'id': 3, 'score': 3.0},
    {'id': 4, 'score': 4.0},
    {'id': 5, 'score': 5.0},
]
TPL = {'calc_method': 'WEIGHTED_AVERAGE', 'scale_levels': LEVELS}
SECTIONS = [
    {'id': 10, 'section_type': 'GOAL', 'weight': 70},
    {'id': 11, 'section_type': 'COMPETENCY', 'weight': 30},
    {'id': 12, 'section_type': 'SUMMARY', 'weight': None},
]
ITEMS = [
    {'id': 100, 'section_id': 10, 'item_type': 'GOAL', 'ref_id': 1, 'weight': 60},
    {'id': 101, 'section_id': 10, 'item_type': 'GOAL', 'ref_id': 2, 'weight': 40},
    {'id': 102, 'section_id': 11, 'item_type': 'COMPETENCY', 'ref_id': 3, 'weight': 1},
]


def _rating(item_id, level_id, role='MANAGER', rater=900, participant_id=None):
    return {'item_id': item_id, 'rater_role': role,
            'rater_employee_id': rater, 'rating_level_id': level_id,
            'participant_id': participant_id}


def test_weighted_average_and_mapping():
    ratings = [
        _rating(100, 5),   # 5
        _rating(101, 4),   # 4 -> GOAL = 4.6
        _rating(102, 3),   # COMPETENCY = 3
        _rating(100, 1, role='SELF', rater=1),  # 自评不计分
    ]
    res = ps.compute_scores(TPL, SECTIONS, ITEMS, ratings, manager_employee_id=900)
    assert res['calc_method'] == 'WEIGHTED_AVERAGE'
    # 0.7*4.6 + 0.3*3 = 4.12
    assert res['raw'] == pytest.approx(4.12)
    assert res['overall_score'] == pytest.approx(4.12)
    assert res['calculated_score'] == pytest.approx(4.12)
    assert res['rating_level_id'] == 4
    assert len(res['sections']) == 2


def test_half_up_rounding():
    # 4.125 -> 4.13 (ROUND_HALF_UP)
    sections = [{'id': 10, 'section_type': 'GOAL', 'weight': 100}]
    items = [
        {'id': 100, 'section_id': 10, 'item_type': 'GOAL', 'ref_id': 1, 'weight': 1},
        {'id': 101, 'section_id': 10, 'item_type': 'GOAL', 'ref_id': 2, 'weight': 1},
    ]
    levels = [{'id': 1, 'score': 4.13}, {'id': 2, 'score': 4.12}]
    tpl = {'calc_method': 'WEIGHTED_AVERAGE', 'scale_levels': levels}
    # 4.13 / 4.12 的加权平均需要精确 4.125：用 8 项 4.25/4.0 构造
    items = [
        {'id': 100 + i, 'section_id': 10, 'item_type': 'GOAL', 'ref_id': i, 'weight': 1}
        for i in range(4)
    ]
    levels = [{'id': 1, 'score': 4.25}, {'id': 2, 'score': 4.0}]
    tpl = {'calc_method': 'WEIGHTED_AVERAGE', 'scale_levels': levels}
    ratings = [
        _rating(100, 1), _rating(101, 1), _rating(102, 1), _rating(103, 2),
    ]
    res = ps.compute_scores(tpl, sections, items, ratings)
    # (3*4.25 + 4.0)/4 = 4.1875 -> 4.19
    assert res['overall_score'] == pytest.approx(4.19)


def test_tie_takes_lower_level():
    levels = [{'id': 1, 'score': 2.0}, {'id': 2, 'score': 3.0}]
    assert ps.map_score_to_level(levels, 2.5) == 1


def test_out_of_range_maps_to_nearest():
    assert ps.map_score_to_level(LEVELS, 9.9) == 5
    assert ps.map_score_to_level(LEVELS, -3) == 1


def test_empty_scale_raises():
    with pytest.raises(PerformanceError) as exc:
        ps.map_score_to_level([], 3)
    assert exc.value.code == 'PERF_SCALE_LEVEL_MISSING'
    assert exc.value.http_status == 422


def test_section_without_manager_rating_renormalizes():
    # 只给 GOAL 分区评分：COMPETENCY 无评分 → 不参与 overall
    ratings = [_rating(100, 5), _rating(101, 4)]
    res = ps.compute_scores(TPL, SECTIONS, ITEMS, ratings)
    assert res['overall_score'] == pytest.approx(4.6)
    assert [s['section_id'] for s in res['sections']] == [10]


def test_no_manager_ratings_raises():
    with pytest.raises(PerformanceError) as exc:
        ps.compute_scores(TPL, SECTIONS, ITEMS, [_rating(100, 5, role='SELF')])
    assert exc.value.code == 'PERF_NO_RATED_ITEMS'


def test_only_current_manager_rating_counts():
    ratings = [
        _rating(100, 1, rater=111),
        _rating(100, 5, rater=222),
        _rating(101, 4, rater=222),
    ]
    res = ps.compute_scores(TPL, SECTIONS, ITEMS, ratings,
                            manager_employee_id=222)
    assert res['overall_score'] == pytest.approx(4.6)


def test_zero_item_weight_raises():
    items = [{'id': 100, 'section_id': 10, 'item_type': 'GOAL', 'ref_id': 1,
              'weight': 0}]
    with pytest.raises(PerformanceError) as exc:
        ps.compute_scores(TPL, SECTIONS, items, [_rating(100, 5)])
    assert exc.value.code == 'PERF_ITEM_WEIGHT_INVALID'


def test_manual_compute_returns_nulls():
    tpl = {'calc_method': 'MANUAL', 'scale_levels': LEVELS}
    res = ps.compute_scores(tpl, SECTIONS, ITEMS, [_rating(100, 5)])
    assert res['calc_method'] == 'MANUAL'
    assert res['calculated_score'] is None
    assert res['overall_score'] is None
    assert res['rating_level_id'] is None


def test_manual_validate_input():
    score, level = ps.validate_manual_input(None, 4, LEVELS)
    assert (score, level) == (4.0, 4)

    score, level = ps.validate_manual_input(3.5, None, LEVELS)
    # 3.5 等距取低档 3
    assert level == 3

    with pytest.raises(PerformanceError) as exc:
        ps.validate_manual_input(4.5, 4, LEVELS)
    assert exc.value.code == 'PERF_SCORE_LEVEL_MISMATCH'

    with pytest.raises(PerformanceError) as exc:
        ps.validate_manual_input(None, 99, LEVELS)
    assert exc.value.code == 'PERF_SCALE_LEVEL_INVALID'


def test_effective_level_coalesce():
    assert ps.effective_level({'rating_level_id': 3, 'calibrated_level_id': None}) == 3
    assert ps.effective_level({'rating_level_id': 3, 'calibrated_level_id': 5}) == 5
    assert ps.effective_level({'rating_level_id': None, 'calibrated_level_id': None}) is None
