# -*- coding: utf-8 -*-
"""质量判定纯函数单测（T6）。

覆盖 spec §17.15.11 / §17.15.14：
  · 4 种 data_type 的归一与判定
  · 6 种处置的合法性矩阵
  · 必填 / 理由 / 汇总
"""

import pytest

pytestmark = pytest.mark.unit

from meta.services import quality_decision as qd
from meta.services.quality_decision import QualityError


# ── 结果归一化 ──────────────────────────────────────────────────────

@pytest.mark.parametrize('raw,expected', [
    ('true', 'true'), ('1', 'true'), ('是', 'true'),
    ('false', 'false'), ('0', 'false'), ('否', 'false'),
])
def test_normalize_boolean(raw, expected):
    assert qd.normalize_result('boolean', raw) == expected


def test_normalize_boolean_rejects_other_value():
    with pytest.raises(QualityError) as exc:
        qd.normalize_result('boolean', 'maybe')
    assert exc.value.code == 'QUALITY_RESULT_INVALID'


def test_normalize_date_requires_iso():
    assert qd.normalize_result('date', '2026-11-22') == '2026-11-22'
    with pytest.raises(QualityError):
        qd.normalize_result('date', '2026/11/22')


def test_normalize_numeric_rejects_text():
    with pytest.raises(QualityError):
        qd.normalize_result('numeric', 'abc')


# ── 单项判定 ────────────────────────────────────────────────────────

@pytest.mark.parametrize('value,expected', [
    (5, 'pass'), ('5.000', 'pass'), ('5.000000', 'pass'),
    (4.999999, 'fail'), (4.99, 'fail'), (5.01, 'fail'), (-1, 'fail'),
])
def test_evaluate_numeric_limits(value, expected):
    assert qd.evaluate_line('numeric', value, lower_limit=5,
                            upper_limit=5) == expected


def test_evaluate_numeric_missing_limits_pass():
    assert qd.evaluate_line('numeric', 123.45) == 'pass'
    assert qd.evaluate_line('numeric', 123.45, lower_limit=100) == 'pass'
    assert qd.evaluate_line('numeric', 99, lower_limit=100) == 'fail'


def test_evaluate_numeric_precision_guard():
    assert qd.evaluate_line('numeric', '1.234', precision=3) == 'pass'
    with pytest.raises(QualityError) as exc:
        qd.evaluate_line('numeric', '1.2345', precision=3)
    assert exc.value.code == 'QUALITY_RESULT_INVALID'


@pytest.mark.parametrize('data_type,value', [
    ('text', 'CoA-001'), ('boolean', 'true'), ('date', '2026-11-22'),
])
def test_evaluate_non_numeric_returns_none(data_type, value):
    assert qd.evaluate_line(data_type, value) is None


# ── 汇总 ────────────────────────────────────────────────────────────

def test_aggregate_any_fail_wins():
    assert qd.aggregate_result(['pass', 'pass']) == 'pass'
    assert qd.aggregate_result(['pass', 'fail']) == 'fail'


def test_aggregate_rejects_unjudged_or_empty():
    with pytest.raises(QualityError):
        qd.aggregate_result([])
    with pytest.raises(QualityError):
        qd.aggregate_result(['pass', None])


# ── 处置矩阵 ────────────────────────────────────────────────────────

def test_pass_only_accept():
    assert qd.map_disposition('pass', 'accept') == 'accept'
    for code in qd.FAIL_DISPOSITIONS:
        with pytest.raises(QualityError):
            qd.map_disposition('pass', code)


@pytest.mark.parametrize('code', qd.FAIL_DISPOSITIONS)
def test_fail_allows_non_accept_dispositions(code):
    assert qd.map_disposition('fail', code) == code


def test_fail_rejects_accept_and_unknown():
    with pytest.raises(QualityError):
        qd.map_disposition('fail', 'accept')
    with pytest.raises(QualityError):
        qd.map_disposition('fail', 'whatever')
    with pytest.raises(QualityError):
        qd.map_disposition('unknown', 'accept')


def test_targets_released():
    assert qd.targets_released('pass', 'accept') is True
    assert qd.targets_released('fail', 'use_as_is') is True
    assert qd.targets_released('fail', 'scrap') is False


# ── 完成校验 ────────────────────────────────────────────────────────

def _line(**overrides):
    row = {
        'seq': 10, 'data_type': 'numeric', 'is_required': 1,
        'result_value': '5', 'result_state': None,
        'target_value': '5', 'lower_limit': 5, 'upper_limit': 5, 'precision': 3,
    }
    row.update(overrides)
    return row


def test_validate_complete_pass():
    verdict = qd.validate_complete([_line()], 'accept')
    assert verdict == {'result': 'pass', 'disposition': 'accept', 'states': ['pass']}


def test_validate_complete_requires_disposition_note_for_non_accept():
    with pytest.raises(QualityError) as exc:
        qd.validate_complete([_line(result_value='9')], 'scrap', '太短')
    assert exc.value.code == 'QUALITY_DISPOSITION_INVALID'
    verdict = qd.validate_complete([_line(result_value='9')], 'scrap', '尺寸超差报废')
    assert verdict['result'] == 'fail'
    assert verdict['disposition'] == 'scrap'


def test_validate_complete_missing_required_line():
    with pytest.raises(QualityError) as exc:
        qd.validate_complete([_line(result_value=None)], 'accept')
    assert exc.value.code == 'QUALITY_LINE_INCOMPLETE'
    assert exc.value.details['seqs'] == [10]


def test_validate_complete_non_required_blank_is_skipped():
    verdict = qd.validate_complete(
        [_line(), _line(seq=20, is_required=0, result_value=None)], 'accept')
    assert verdict['result'] == 'pass'


def test_validate_complete_manual_state_for_text():
    verdict = qd.validate_complete(
        [_line(data_type='text', result_value='CoA-001', result_state='pass')],
        'accept')
    assert verdict['result'] == 'pass'
    with pytest.raises(QualityError):
        qd.validate_complete(
            [_line(data_type='text', result_value='CoA-001', result_state=None)],
            'accept')
