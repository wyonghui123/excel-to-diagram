# -*- coding: utf-8 -*-
"""运输域（TM）规则模型测试（spec-tm-rule-model P0 基座 + P1 接线行为）。

P0（基座）:
  - 34 个 TM_* 规则码全部入册，rule_key 可解析且来源合法
  - 15 个 asset.transport.* 参数已登记，typed_default 可往返
  - P0 播种的 7 个参数默认值维持现状（off / true / 0）
  - dims_for_shipment 四条组织解析链 + 失败兜底

P1（接线，默认 off 零行为突变）:
  - 预约：时间 / 重复号 / 状态机 / 时段冲突 off-warn-block / 单点 / 自排除 / 窗口容差
  - 交接：序号 / 集货阶段 / 封条开关 / 差异校验开关
  - 断言 rule_traces 的 violation_code / decision / parameter_code / object_type
"""

import pytest

from meta.core.asset_rule_codes import RULES
from meta.core.asset_rule_params import (
    PARAMETERS, PARAM_TM_APPOINTMENT_CONFLICT_MODE,
    PARAM_TM_APPOINTMENT_WINDOW_MINUTES, PARAM_TM_DISCREPANCY_REASON_REQUIRED,
    PARAM_TM_SEAL_REQUIRED, typed_default,
)
from meta.core.rule_keys import split_key
from meta.core.rule_scenarios import SOURCES
from meta.core import asset_rule_params as params_mod
from meta.services.transport_appointment_service import (
    AppointmentError, TransportAppointmentService)
from meta.services.transport_dims import dims_for_shipment
from meta.services.transport_execution_service import (
    TransportExecutionError, TransportExecutionService)
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.shared.transport_execution_fixtures import (
    DOC_ID, DOC_TYPE, add_reason_code, add_stage_task, build_transport_db,
    count_rows)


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


# ----------------------------------------------------------------------
# P1 接线行为
# ----------------------------------------------------------------------
def _services(conn):
    ds = MemDS(conn)
    return (ds, TransportAppointmentService(ds), TransportExecutionService(ds))


def _set_param(ds, code, value, value_type='string', org_id=None):
    """把参数默认值改成指定值（并写一条通配值行），让接线可被触发。"""
    rows = ds.query(
        'SELECT id FROM control_parameter_defs WHERE code = ?', [code])
    if rows:
        def_id = rows[0]['id']
        ds.update('control_parameter_defs', def_id,
                  {'value_type': value_type, 'default_value': str(value)})
    else:
        def_id = ds.insert('control_parameter_defs', {
            'code': code, 'name': code, 'domain': 'tolerance',
            'value_type': value_type, 'default_value': str(value),
            'status': 'active'})
    ds.insert('control_parameter_values', {
        'control_parameter_id': def_id, 'value': str(value),
        'org_id': org_id, 'status': 'active'})


def _traces(ds, code=None):
    if code is None:
        return ds.query('SELECT * FROM rule_traces')
    return ds.query(
        'SELECT * FROM rule_traces WHERE violation_code = ?', [code])


def _appointment(ds, no, start, end=None, dock=11, org=1):
    payload = {
        'appointment_no': no, 'doc_ref_type': DOC_TYPE, 'doc_ref_id': DOC_ID,
        'handover_type': 'unload', 'dock_resource_id': dock,
        'scheduled_start_at': start, 'org_id': org}
    if end is not None:
        payload['scheduled_end_at'] = end
    return TransportAppointmentService(ds).create(payload)


def test_p1_appointment_window_off_no_trace():
    """默认 off：时段重叠也放行，且不写任何 rule_traces。"""
    ds, _appointment_svc, _exec = _services(build_transport_db())
    _appointment(ds, 'APT-OFF-1', '2026-11-25 08:00:00',
                 '2026-11-25 09:00:00')
    second = _appointment(ds, 'APT-OFF-2', '2026-11-25 08:30:00',
                          '2026-11-25 09:30:00')
    assert second['id']
    assert _traces(ds) == []


def test_p1_appointment_time_invalid_traces_block():
    """计划结束早于开始：TM_APPOINTMENT_TIME_INVALID + block 留痕。"""
    ds, appointment, _exec = _services(build_transport_db())
    with pytest.raises(AppointmentError) as error:
        appointment.create({
            'appointment_no': 'APT-T-1', 'doc_ref_type': DOC_TYPE,
            'doc_ref_id': DOC_ID, 'handover_type': 'unload',
            'scheduled_start_at': '2026-11-25 10:00:00',
            'scheduled_end_at': '2026-11-25 09:00:00', 'org_id': 1})
    assert error.value.code == 'TM_APPOINTMENT_TIME_INVALID'
    rows = _traces(ds, 'TM_APPOINTMENT_TIME_INVALID')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'block'
    assert rows[0]['object_type'] == 'transport_appointment'


def test_p1_appointment_duplicate_traces_block():
    """重复预约号：TM_APPOINTMENT_DUPLICATE + block 留痕。"""
    ds, appointment, _exec = _services(build_transport_db())
    _appointment(ds, 'APT-DUP-1', '2026-11-25 08:00:00')
    with pytest.raises(AppointmentError) as error:
        _appointment(ds, 'APT-DUP-1', '2026-11-25 10:00:00')
    assert error.value.code == 'TM_APPOINTMENT_DUPLICATE'
    rows = _traces(ds, 'TM_APPOINTMENT_DUPLICATE')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'block'


def test_p1_appointment_state_invalid_traces_block_with_object_id():
    """非法状态流转：TM_APPOINTMENT_STATE_INVALID + object_id 指向预约。"""
    ds, appointment, _exec = _services(build_transport_db())
    row = _appointment(ds, 'APT-S-1', '2026-11-25 08:00:00')
    appointment.confirm(row['id'])
    appointment.check_in(row['id'])
    appointment.complete(row['id'])
    with pytest.raises(AppointmentError) as error:
        appointment.complete(row['id'])
    assert error.value.code == 'TM_APPOINTMENT_STATE_INVALID'
    rows = _traces(ds, 'TM_APPOINTMENT_STATE_INVALID')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'block'
    assert rows[0]['object_id'] == row['id']


def test_p1_appointment_window_block_intercepts_and_traces():
    """block 模式：时段重叠拦截 + block 留痕（记录模式参数）。"""
    conn = build_transport_db()
    ds, _appointment_svc, _exec = _services(conn)
    _set_param(ds, PARAM_TM_APPOINTMENT_CONFLICT_MODE, 'block')
    _appointment(ds, 'APT-B-1', '2026-11-25 08:00:00',
                 '2026-11-25 09:00:00')
    with pytest.raises(AppointmentError) as error:
        _appointment(ds, 'APT-B-2', '2026-11-25 08:30:00',
                     '2026-11-25 09:30:00')
    assert error.value.code == 'TM_APPOINTMENT_WINDOW_CONFLICT'
    assert count_rows(conn, 'transport_appointments') == 1
    rows = _traces(ds, 'TM_APPOINTMENT_WINDOW_CONFLICT')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'block'
    assert rows[0]['parameter_code'] == PARAM_TM_APPOINTMENT_CONFLICT_MODE
    assert rows[0]['parameter_value'] == 'block'


def test_p1_appointment_window_warn_allows_and_traces_override():
    """warn 模式：时段重叠放行 + override 留痕。"""
    ds, _appointment_svc, _exec = _services(build_transport_db())
    _set_param(ds, PARAM_TM_APPOINTMENT_CONFLICT_MODE, 'warn')
    _appointment(ds, 'APT-W-1', '2026-11-25 08:00:00',
                 '2026-11-25 09:00:00')
    second = _appointment(ds, 'APT-W-2', '2026-11-25 08:30:00',
                          '2026-11-25 09:30:00')
    assert second['status'] == 'requested'
    rows = _traces(ds, 'TM_APPOINTMENT_WINDOW_CONFLICT')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'override'
    assert rows[0]['parameter_value'] == 'warn'


def test_p1_appointment_window_single_point_and_self_exclusion():
    """空结束时间按单点判断；改窗时排除自身。"""
    ds, appointment, _exec = _services(build_transport_db())
    _set_param(ds, PARAM_TM_APPOINTMENT_CONFLICT_MODE, 'block')
    first = _appointment(ds, 'APT-P-1', '2026-11-25 08:00:00')
    _appointment(ds, 'APT-P-2', '2026-11-25 10:00:00')

    moved = appointment.reschedule(first['id'], '2026-11-25 08:00:00')
    assert moved['scheduled_start_at'] == '2026-11-25 08:00:00'

    with pytest.raises(AppointmentError) as error:
        appointment.reschedule(first['id'], '2026-11-25 10:00:00')
    assert error.value.code == 'TM_APPOINTMENT_WINDOW_CONFLICT'
    rows = _traces(ds, 'TM_APPOINTMENT_WINDOW_CONFLICT')
    assert len(rows) == 1
    assert rows[0]['object_id'] == first['id']


def test_p1_appointment_window_tolerance_minutes():
    """窗口容差 5 分钟：2 分钟重叠不判冲突，10 分钟重叠判冲突。"""
    ds, _appointment_svc, _exec = _services(build_transport_db())
    _set_param(ds, PARAM_TM_APPOINTMENT_CONFLICT_MODE, 'block')
    _set_param(ds, PARAM_TM_APPOINTMENT_WINDOW_MINUTES, '5',
               value_type='int')
    _appointment(ds, 'APT-TOL-1', '2026-11-25 08:00:00',
                 '2026-11-25 09:00:00')

    near = _appointment(ds, 'APT-TOL-2', '2026-11-25 08:58:00',
                        '2026-11-25 09:30:00')
    assert near['id']

    with pytest.raises(AppointmentError) as error:
        _appointment(ds, 'APT-TOL-3', '2026-11-25 08:50:00',
                     '2026-11-25 09:20:00')
    assert error.value.code == 'TM_APPOINTMENT_WINDOW_CONFLICT'


def test_p1_handover_seq_invalid_traces_block():
    """交接序号非法：TM_HANDOVER_SEQ_INVALID + block 留痕。"""
    ds, _appointment_svc, execution = _services(build_transport_db())
    with pytest.raises(TransportExecutionError) as error:
        execution.record_handover(DOC_TYPE, DOC_ID, 'unload', 0, {})
    assert error.value.code == 'TM_HANDOVER_SEQ_INVALID'
    rows = _traces(ds, 'TM_HANDOVER_SEQ_INVALID')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'block'
    assert rows[0]['object_type'] == 'transport_handover'


def test_p1_load_stage_incomplete_traces_block():
    """集货阶段未完成禁止装车：TM_LOAD_STAGE_INCOMPLETE + block 留痕。"""
    conn = build_transport_db()
    ds, _appointment_svc, execution = _services(conn)
    add_stage_task(conn, status='ready')
    with pytest.raises(TransportExecutionError) as error:
        execution.record_handover(DOC_TYPE, DOC_ID, 'load', 1, {})
    assert error.value.code == 'TM_LOAD_STAGE_INCOMPLETE'
    rows = _traces(ds, 'TM_LOAD_STAGE_INCOMPLETE')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'block'


def test_p1_seal_required_off_allows_external_without_seal():
    """seal_required=false：外协无封条放行，且不写封条留痕。"""
    conn = build_transport_db()
    ds, _appointment_svc, execution = _services(conn)
    _set_param(ds, PARAM_TM_SEAL_REQUIRED, 'false', value_type='bool')
    add_stage_task(conn, status='done')
    row = execution.record_handover(
        DOC_TYPE, DOC_ID, 'load', 1, {'carrier_ownership': 'external'})
    assert row['seal_no'] is None
    assert _traces(ds, 'TM_LOAD_SEAL_REQUIRED') == []


def test_p1_discrepancy_required_off_allows_unknown_code():
    """discrepancy_reason_required=false：未知差异码放行。"""
    conn = build_transport_db()
    ds, _appointment_svc, execution = _services(conn)
    _set_param(ds, PARAM_TM_DISCREPANCY_REASON_REQUIRED, 'false',
               value_type='bool')
    row = execution.record_handover(
        DOC_TYPE, DOC_ID, 'unload', 1, {'discrepancy_code': 'UNKNOWN-X'})
    assert row['discrepancy_code'] == 'UNKNOWN-X'
    assert _traces(ds, 'TM_HANDOVER_DISCREPANCY_INVALID') == []


# ----------------------------------------------------------------------
# W1 预约组织单源核验（SOT-E32）：规则只认 transport_appointments.org_id
# ----------------------------------------------------------------------
def _ensure_mode_def(ds, default='off'):
    """确保冲突模式参数定义存在并设定全局默认值；返回定义 id。"""
    rows = ds.query(
        'SELECT id FROM control_parameter_defs WHERE code = ?',
        [PARAM_TM_APPOINTMENT_CONFLICT_MODE])
    if rows:
        ds.update('control_parameter_defs', rows[0]['id'],
                  {'value_type': 'string', 'default_value': str(default)})
        return rows[0]['id']
    ds.insert('control_parameter_defs', {
        'code': PARAM_TM_APPOINTMENT_CONFLICT_MODE,
        'name': PARAM_TM_APPOINTMENT_CONFLICT_MODE,
        'domain': 'tolerance', 'value_type': 'string',
        'default_value': str(default), 'status': 'active'})
    return ds.query(
        'SELECT id FROM control_parameter_defs WHERE code = ?',
        [PARAM_TM_APPOINTMENT_CONFLICT_MODE])[0]['id']


def _add_scoped_mode(ds, def_id, value, org_id):
    """只追加组织维度取值行，不改全局默认值。"""
    ds.insert('control_parameter_values', {
        'control_parameter_id': def_id, 'value': str(value),
        'org_id': org_id, 'status': 'active'})


def test_p1_appointment_mode_resolved_by_appointment_org_only():
    """资源 org≠预约 org 时，规则按预约 org 命参数。"""
    ds, _appointment_svc, _exec = _services(build_transport_db())
    def_id = _ensure_mode_def(ds, 'off')
    _add_scoped_mode(ds, def_id, 'block', org_id=1)  # 预约组织
    _add_scoped_mode(ds, def_id, 'off', org_id=2)    # 门资源组织（不得参与）
    _appointment(ds, 'APT-ORG-1', '2026-11-25 08:00:00',
                 '2026-11-25 09:00:00', org=1)
    with pytest.raises(AppointmentError) as error:
        _appointment(ds, 'APT-ORG-2', '2026-11-25 08:30:00',
                     '2026-11-25 09:30:00', org=1)
    assert error.value.code == 'TM_APPOINTMENT_WINDOW_CONFLICT'
    rows = _traces(ds, 'TM_APPOINTMENT_WINDOW_CONFLICT')
    assert len(rows) == 1
    assert rows[0]['parameter_value'] == 'block'


def test_p1_appointment_open_org_falls_back_to_global_value():
    """预约 org 为空时回退全局值（不借用任何资源 org）。"""
    ds, appointment, _exec = _services(build_transport_db())
    _ensure_mode_def(ds, 'block')  # 只设全局默认，不写组织维度行
    _appointment(ds, 'APT-GLB-1', '2026-11-25 08:00:00',
                 '2026-11-25 09:00:00', org=1)
    with pytest.raises(AppointmentError) as error:
        appointment._guard_window(
            dock_resource_id=11, start_at='2026-11-25 08:30:00',
            end_at='2026-11-25 09:30:00', org_id=None,
            trace_id='t-open-org')
    assert error.value.code == 'TM_APPOINTMENT_WINDOW_CONFLICT'


def test_appointment_rule_path_never_reads_resource_org():
    """静态证明：预约规则路径没有 resources.org_id 读取。"""
    import inspect
    from meta.services import transport_appointment_service as module
    assert 'resources' not in inspect.getsource(module)


def test_p1_discrepancy_invalid_traces_block():
    """差异码不在字典：TM_HANDOVER_DISCREPANCY_INVALID + block 留痕。"""
    conn = build_transport_db()
    ds, _appointment_svc, execution = _services(conn)
    add_reason_code(conn, code='WMS_ONLY', scope='wms')
    with pytest.raises(TransportExecutionError) as error:
        execution.record_handover(
            DOC_TYPE, DOC_ID, 'unload', 1, {'discrepancy_code': 'WMS_ONLY'})
    assert error.value.code == 'TM_HANDOVER_DISCREPANCY_INVALID'
    rows = _traces(ds, 'TM_HANDOVER_DISCREPANCY_INVALID')
    assert len(rows) == 1
    assert rows[0]['decision'] == 'block'
