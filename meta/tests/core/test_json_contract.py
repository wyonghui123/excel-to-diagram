# -*- coding: utf-8 -*-
"""[P1 H4] 考勤 / 假勤 JSON 字段结构契约单元测试（spec §12.3）。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.json_contract import (  # noqa: E402
    sanitize_raw_payload,
    validate_allowance_rules,
    validate_eligibility_scope,
    validate_object_json,
    validate_ot_rates,
    validate_pattern_json,
    validate_punch_methods,
    validate_string_set,
    validate_tenure_bands,
)


# ── methods / 字符串集合 ────────────────────────────────────────────────────

def test_punch_methods_ok():
    validate_punch_methods(['GPS', 'WIFI'])
    validate_punch_methods(['GPS', 'FACE'], is_face_required=True)


def test_punch_methods_face_only_rejected_when_required():
    with pytest.raises(ValueError, match='PUNCH_METHODS_INVALID'):
        validate_punch_methods(['FACE'], is_face_required=True)


def test_punch_methods_unknown_value():
    with pytest.raises(ValueError, match='PUNCH_METHODS_INVALID'):
        validate_punch_methods(['GPS', 'NFC'])


def test_string_set_duplicate_and_length():
    validate_string_set(['AA:BB', 'CC:DD'], 'wifi_bssids')
    with pytest.raises(ValueError, match='WIFI_BSSIDS_INVALID'):
        validate_string_set(['AA', 'AA'], 'wifi_bssids')
    with pytest.raises(ValueError, match='DEVICE_IDS_INVALID'):
        validate_string_set(['x' * 65], 'device_ids')


# ── ot_rates / allowance_rules ─────────────────────────────────────────────

def test_ot_rates_ok():
    validate_ot_rates({'WEEKDAY': 1.5, 'REST_DAY': 2, 'HOLIDAY': 3})


def test_ot_rates_missing_or_non_positive():
    with pytest.raises(ValueError, match='OT_RATES_INVALID'):
        validate_ot_rates({'WEEKDAY': 1.5, 'REST_DAY': 2})
    with pytest.raises(ValueError, match='OT_RATES_INVALID'):
        validate_ot_rates({'WEEKDAY': 0, 'REST_DAY': 2, 'HOLIDAY': 3})
    with pytest.raises(ValueError, match='OT_RATES_INVALID'):
        validate_ot_rates({'WEEKDAY': 1.5, 'REST_DAY': 2, 'HOLIDAY': 3, 'NIGHT': 1})


def test_allowance_rules_ok_and_duplicate_code():
    validate_allowance_rules([
        {'code': 'MEAL', 'basis': 'SHIFT', 'amount': 20, 'effective_from': '2026-01-01'},
    ])
    with pytest.raises(ValueError, match='ALLOWANCE_RULES_INVALID'):
        validate_allowance_rules([
            {'code': 'MEAL', 'basis': 'SHIFT', 'amount': 20, 'effective_from': '2026-01-01'},
            {'code': 'MEAL', 'basis': 'DAY', 'amount': 10, 'effective_from': '2026-01-01'},
        ])


# ── pattern_json ───────────────────────────────────────────────────────────

def test_pattern_json_ok():
    validate_pattern_json([
        {'day_index': 0, 'shift_id': 1},
        {'day_index': 1, 'is_rest': True},
    ], 2)


def test_pattern_json_missing_day():
    with pytest.raises(ValueError, match='missing day_index'):
        validate_pattern_json([{'day_index': 0, 'shift_id': 1}], 2)


# ── 假勤配置 ───────────────────────────────────────────────────────────────

def test_eligibility_scope_ok_and_unknown_key():
    validate_eligibility_scope({'org_ids': [1, 2], 'min_service_days': 0})
    with pytest.raises(ValueError, match='ELIGIBILITY_SCOPE_INVALID'):
        validate_eligibility_scope({'org_id': [1]})


def test_eligibility_scope_rejects_unimplemented_keys():
    # S35：契约即读者集合，未实现键保存即拒（避免「存了不生效」）
    for key, value in (('position_ids', [1]), ('employment_types', ['FULL_TIME'])):
        with pytest.raises(ValueError, match='未实现键'):
            validate_eligibility_scope({key: value})


def test_tenure_bands_ascending():
    validate_tenure_bands([{'min_years': 0, 'amount': 5}, {'min_years': 5, 'amount': 10}])
    with pytest.raises(ValueError, match='TENURE_BANDS_INVALID'):
        validate_tenure_bands([{'min_years': 5, 'amount': 10}, {'min_years': 0, 'amount': 5}])


# ── raw_payload 脱敏 / 大小 ────────────────────────────────────────────────

def test_sanitize_masks_phone_and_id():
    out = sanitize_raw_payload({
        'phone': '13812341234',
        'id_card': '110101199003071234',
    })
    assert '13812341234' not in out
    assert '110101199003071234' not in out
    assert '138****1234' in out
    assert '110***********1234' in out


def test_sanitize_rejects_oversize():
    with pytest.raises(ValueError, match='RAW_PAYLOAD_TOO_LARGE'):
        sanitize_raw_payload({'blob': 'x' * (64 * 1024)})


def test_sanitize_none():
    assert sanitize_raw_payload(None) is None


# ── 通用 CRUD 入口 ─────────────────────────────────────────────────────────

def test_validate_object_json_collects_errors():
    errors = validate_object_json(
        'attendance_work_time_system',
        {'ot_rates': {'WEEKDAY': 1.5}},
    )
    assert errors and 'OT_RATES_INVALID' in errors[0]


def test_validate_object_json_ignores_unmapped_object():
    assert validate_object_json('sales_order', {'methods': ['BAD']}) == []


def test_validate_object_json_skips_absent_or_empty_fields():
    assert validate_object_json('attendance_punch_rule', {'methods': None}) == []
    assert validate_object_json('attendance_punch_rule', {'name': 'x'}) == []