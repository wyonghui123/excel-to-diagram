# -*- coding: utf-8 -*-
"""运输域（TM）规则模型基座测试（spec-tm-rule-model P0-1/P0-2/P0-3）。

本文件只验证「基座」是否就位，不含行为断言（P1 接线后另加）：
  - 34 个 TM_* 规则码全部入册，rule_key 可解析且来源合法
  - 15 个 asset.transport.* 参数已登记，typed_default 可往返
  - P0 播种的 7 个参数默认值维持现状（off / true / 0）
  - dims_for_shipment 四条组织解析链 + 失败兜底
"""

import pytest

from meta.core.asset_rule_codes import RULES
from meta.core.asset_rule_params import PARAMETERS, typed_default
from meta.core.rule_keys import split_key
from meta.core.rule_scenarios import SOURCES
from meta.core import asset_rule_params as params_mod
from meta.services.transport_dims import dims_for_shipment


# ----------------------------------------------------------------------
# P0-1 规则码
# ----------------------------------------------------------------------
EXPECTED_TM_CODES = {
    # G1 状态机
    'TM_APPOINTMENT_STATE_INVALID', 'TM_HANDOVER_SEQ_INVALID',
    'TM_SHIPMENT_STATE_INVALID', 'TM_TRANSFER_STATE_INVALID',
    # G2 预约资源
    'TM_APPOINTMENT_TIME_INVALID', 'TM_APPOINTMENT_DUPLICATE',
    'TM_APPOINTMENT_WINDOW_CONFLICT', 'TM_APPOINTMENT_DOC_DUPLICATED',
    'TM_DOCK_CAPACITY_EXCEEDED',
    # G3 装载 / 交接
    'TM_LOAD_STAGE_INCOMPLETE', 'TM_LOAD_SEAL_REQUIRED',
    'TM_HANDOVER_DISCREPANCY_INVALID', 'TM_HANDOVER_DISCREPANCY_TOLERANCE',
    # G4 组合不相容
    'TM_LOAD_INCOMPATIBLE', 'TM_TEMP_CONTROL_MISMATCH',
    # G5 寻源 / 配额
    'TM_CARRIER_NOT_ELIGIBLE', 'TM_REBID_THRESHOLD_EXCEEDED',
    'TM_QUOTA_SHARE_DEVIATION',
    # G6 数量 / 金额容差
    'TM_SHIP_QTY_OVER_TOLERANCE', 'TM_POD_QTY_DIFF_TOLERANCE',
    'TM_FREIGHT_AMOUNT_TOLERANCE',
    # G7 变更重算
    'TM_CHANGE_REPLAN_REQUIRED',
    # G8 计费顺序
    'TM_RATE_SEQUENCE_INVALID', 'TM_MIN_CHARGE_VIOLATED', 'TM_RATE_MISSING',
    # G9 单证合规
    'TM_DOC_NOT_PRINTABLE',
    # G10 主数据
    'TM_CARRIER_PARTY_INVALID', 'TM_CARRIER_EXTERNAL_CODE_PRIMARY',
    'TM_CARRIER_SCAC_DUPLICATE', 'TM_CARRIER_MODE_UNSUPPORTED',
    'TM_LANE_ENDPOINT_INVALID', 'TM_LANE_MODE_MISMATCH', 'TM_LANE_DUPLICATE',
    'TM_SERVICE_TRANSIT_INVALID',
}


def test_tm_codes_registered_exactly():
    registered = {code for code in RULES if code.startswith('TM_')}
    assert registered == EXPECTED_TM_CODES
    assert len(registered) == 34


def test_tm_rule_entries_complete():
    for code in EXPECTED_TM_CODES:
        meta = RULES[code]
        assert meta.get('rule_key'), code
        parsed = split_key(meta['rule_key'])
        assert parsed is not None, (code, meta['rule_key'])
        assert parsed[0] in SOURCES, (code, parsed[0])
        assert meta.get('severity') in ('block', 'warn', 'info'), code
        assert meta.get('message'), code


def test_tm_rule_key_sources():
    """规则键来源按族分配，不允许一律塞 state_machine。"""
    expected = {
        'TM_APPOINTMENT_STATE_INVALID': 'state_machine',
        'TM_HANDOVER_SEQ_INVALID': 'state_machine',
        'TM_SHIPMENT_STATE_INVALID': 'state_machine',
        'TM_TRANSFER_STATE_INVALID': 'state_machine',
        'TM_APPOINTMENT_WINDOW_CONFLICT': 'control_parameter',
        'TM_SHIP_QTY_OVER_TOLERANCE': 'control_parameter',
        'TM_CARRIER_NOT_ELIGIBLE': 'sourcing',
        'TM_QUOTA_SHARE_DEVIATION': 'sourcing',
        'TM_RATE_MISSING': 'bo_yaml',
        'TM_CARRIER_SCAC_DUPLICATE': 'bo_yaml',
    }
    for code, source in expected.items():
        parsed = split_key(RULES[code]['rule_key'])
        assert parsed[0] == source, (code, parsed)


# ----------------------------------------------------------------------
# P0-2 参数
# ----------------------------------------------------------------------
P0_SEEDED_DEFAULTS = {
    'asset.transport.appointment_conflict_mode': 'off',
    'asset.transport.appointment_window_minutes': 0,
    'asset.transport.seal_required': True,
    'asset.transport.discrepancy_reason_required': True,
    'asset.transport.dock_capacity_mode': 'off',
    'asset.transport.dock_capacity_per_slot': 0,
    'asset.transport.ship_over_tolerance_pct': 0.0,
}

P3_RESERVED_CODES = {
    'asset.transport.discrepancy_tolerance_pct',
    'asset.transport.pod_diff_tolerance_pct',
    'asset.transport.freight_amount_tolerance_pct',
    'asset.transport.freight_amount_tolerance_abs',
    'asset.transport.rebid_max_attempts',
    'asset.transport.rebid_auto_fallback',
    'asset.transport.incompatibility_enforced',
    'asset.transport.change_replan_mode',
}


def _tm_param_constants():
    return {name: value for name, value in vars(params_mod).items()
            if name.startswith('PARAM_TM_') and isinstance(value, str)}


def test_tm_parameters_registered():
    registered = {item[0] for item in PARAMETERS
                  if item[0].startswith('asset.transport.')}
    assert registered == set(P0_SEEDED_DEFAULTS) | P3_RESERVED_CODES
    assert len(registered) == 15
    # 每个 PARAM_TM_* 常量都必须在 PARAMETERS 内
    assert not (set(_tm_param_constants().values()) - registered)


def test_p0_seeded_defaults_unchanged():
    for code, expected in P0_SEEDED_DEFAULTS.items():
        assert typed_default(code) == expected, code


def test_tm_parameter_domains_valid():
    allowed = {'sales', 'procurement', 'inventory', 'tolerance', 'platform',
               'demand', 'billing'}
    for code, _name, domain, value_type, _default, _desc in PARAMETERS:
        if not code.startswith('asset.transport.'):
            continue
        assert domain in allowed, (code, domain)
        # typed_default 不支持 enum，模式参数只能是 string
        assert value_type in ('bool', 'int', 'decimal', 'string'), (code, value_type)


# ----------------------------------------------------------------------
# P0-3 组织维度
# ----------------------------------------------------------------------
class _FakeDS:
    """按 sql 中的表名 + 首个参数取行的最小数据源替身。"""

    def __init__(self, data=None, fail=False):
        self.data = data or {}
        self.fail = fail

    def query(self, sql, params=None):
        if self.fail:
            raise RuntimeError('boom')
        table = sql.split(' FROM ')[1].split(' ')[0]
        rows = self.data.get(table, {})
        row = rows.get((params or [None])[0])
        return [dict(row)] if row else []


def test_dims_appointment_direct():
    ds = _FakeDS()
    assert dims_for_shipment(ds, appointment={'id': 1, 'org_id': 5}) == {
        'org_id': 5}


def test_dims_appointment_by_id():
    ds = _FakeDS({'transport_appointments': {3: {'org_id': 6}}})
    assert dims_for_shipment(ds, appointment=3) == {'org_id': 6}


def test_dims_shipment_via_location():
    ds = _FakeDS({'locations': {11: {'org_id': 7}}})
    dims = dims_for_shipment(
        ds, shipment={'id': 1, 'ship_from_location_id': 11, 'order_id': 22})
    assert dims == {'org_id': 7}


def test_dims_shipment_fallback_to_order():
    ds = _FakeDS({'sales_orders': {22: {'org_id': 8}}})
    dims = dims_for_shipment(
        ds, shipment={'id': 1, 'ship_from_location_id': None, 'order_id': 22})
    assert dims == {'org_id': 8}


def test_dims_transfer_via_transfer_order():
    ds = _FakeDS({'transfer_orders': {33: {'org_id': 9}}})
    assert dims_for_shipment(
        ds, transfer_shipment={'id': 1, 'transfer_order_id': 33}) == {
        'org_id': 9}


def test_dims_handover_via_appointment():
    ds = _FakeDS({'transport_appointments': {3: {'org_id': 6}}})
    assert dims_for_shipment(
        ds, handover={'appointment_id': 3,
                      'actual_dock_resource_id': 44}) == {'org_id': 6}


def test_dims_handover_fallback_to_resource():
    ds = _FakeDS({'resources': {44: {'org_id': 10}}})
    assert dims_for_shipment(
        ds, handover={'appointment_id': None,
                      'actual_dock_resource_id': 44}) == {'org_id': 10}


def test_dims_failure_returns_empty():
    ds = _FakeDS(fail=True)
    assert dims_for_shipment(
        ds, appointment={'id': 1}, shipment={'order_id': 22}) == {}
