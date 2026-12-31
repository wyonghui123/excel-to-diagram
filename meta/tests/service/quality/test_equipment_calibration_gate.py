# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件在临时库用原始 SQL 构造设备校准门禁场景。
"""P2-4b 设备校准门禁接线测试。

覆盖:
  · 开关关闭不阻断（含无 instrument_id）零行为变化
  · gate_target 四值（instrument / equipment / both / none）组合
  · 有效校准通过、过期/失败/仅 fail 记录/无记录/仅 void 记录/规格缺失拒绝
  · at_date 边界（next_due_at 当日有效、次日失效）
  · block（409）/ warn（仅告警）行为
  · 检验单快照 instrument_id/equipment_id 写入、计划变更不影响快照判定
  · 计划保存/批准守卫接入（inspection_plan_scope_valid / approve_plan）
  · 控制参数种子（v646）幂等/verify/rollback
"""
from __future__ import annotations

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.guard_registry import GuardContext, inspection_plan_scope_valid
from meta.services import equipment_calibration_service as calibration
from meta.services.quality_decision import QualityError
from meta.services.quality_inspection_service import QualityInspectionService
from meta.tests import test_db_support as _tds
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    manual_payload,
    receipt_line,
    seed_quality_fixture,
)
from meta.tests.shared.schema_subset import create_tables

TABLES = tuple(QUALITY_TABLES) + (
    'equipment', 'equipment_calibration_specs', 'equipment_calibrations',
    'enum_types', 'enum_values',
)

PARAM_IDS = {
    calibration.PARAM_REQUIRE: 201,
    calibration.PARAM_BLOCK_MODE: 202,
    calibration.PARAM_GATE_TARGET: 203,
    calibration.PARAM_REQUIRE_SPEC: 204,
    calibration.PARAM_INSTRUMENT_KINDS: 205,
}
PARAM_DEFAULTS = {
    calibration.PARAM_REQUIRE: 'false',
    calibration.PARAM_BLOCK_MODE: 'block',
    calibration.PARAM_GATE_TARGET: 'instrument',
    calibration.PARAM_REQUIRE_SPEC: 'true',
    calibration.PARAM_INSTRUMENT_KINDS: 'INSPECTION',
}


class _GuardDS:
    dialect = 'sqlite'

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql, tuple(params or ()))

    def query(self, sql, params=()):
        cursor = self.conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cursor.description or [])]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def conn():
    connection = _tds.new_compat_conn()
    create_tables(connection, TABLES)
    seed_quality_fixture(connection)
    connection.execute(
        "INSERT INTO equipment (id, equipment_no, name, asset_class, "
        "equipment_kind, org_id, tenant_id) VALUES "
        "(101, 'INS-001', '数显卡尺', 'PRODUCTION', 'INSPECTION', 1, 1), "
        "(102, 'EQ-002', '输送线', 'PRODUCTION', 'OTHER', 1, 1), "
        "(103, 'INS-002', '千分尺', 'PRODUCTION', 'INSPECTION', 1, 1)")
    for code, param_id in PARAM_IDS.items():
        connection.execute(
            'INSERT INTO control_parameter_defs (id, code, name, domain, '
            "value_type, enum_type_id, default_value, status) "
            "VALUES (?, ?, ?, 'inventory', 'string', NULL, ?, 'active')",
            (param_id, code, code, PARAM_DEFAULTS[code]))
        connection.execute(
            'INSERT INTO control_parameter_values (id, control_parameter_id, '
            'org_id, specificity_rank, value, status) VALUES (?, ?, NULL, 100, ?, ?)',
            (param_id, param_id, PARAM_DEFAULTS[code], 'active'))
    connection.commit()
    yield connection
    connection.close()


def _set_param(conn, code, value):
    conn.execute(
        'UPDATE control_parameter_values SET value=? WHERE control_parameter_id=?',
        (str(value), PARAM_IDS[code]))
    conn.commit()


def _insert_spec(conn, spec_id, **kw):
    payload = {
        'equipment_id': 101, 'equipment_kind': None, 'cycle_value': 12,
        'cycle_unit': 'month', 'is_required': 1, 'status': 'active',
    }
    payload.update(kw)
    conn.execute(
        'INSERT INTO equipment_calibration_specs (id, spec_no, equipment_id, '
        'equipment_kind, cycle_value, cycle_unit, is_required, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)',
        (spec_id, 'CSP-202612-%04d' % spec_id, payload['equipment_id'],
         payload['equipment_kind'], payload['cycle_value'],
         payload['cycle_unit'], payload['is_required'], payload['status']))


def _insert_cal(conn, cal_id, **kw):
    payload = {
        'equipment_id': 101, 'calibrated_at': '2026-11-01',
        'next_due_at': '2026-11-22', 'result': 'pass', 'status': 'active',
    }
    payload.update(kw)
    conn.execute(
        'INSERT INTO equipment_calibrations (id, calibration_no, equipment_id, '
        'calibrated_at, next_due_at, result, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1)',
        (cal_id, 'CAL-202611-%04d' % cal_id, payload['equipment_id'],
         payload['calibrated_at'], payload['next_due_at'], payload['result'],
         payload['status']))


def _enable_gate(conn, **overrides):
    _set_param(conn, calibration.PARAM_REQUIRE, 'true')
    for code, value in overrides.items():
        _set_param(conn, code, value)


def _plan_data(**kw):
    data = {
        'org_id': 1, 'item_id': 1, 'inspection_type': 'receiving',
        'instrument_id': 101, 'equipment_id': None,
    }
    data.update(kw)
    return data


# ── v646 参数种子 ───────────────────────────────────────────────────

def test_v646_params_seed_idempotent_verify_rollback(tmp_path):
    from meta.migrations import v646__quality_calibration_gate_params as v646

    connection = _tds.new_compat_conn('v646.db', tmp_path=tmp_path)
    try:
        create_tables(connection, ('control_parameter_defs',
                                   'control_parameter_values'))
        connection.commit()
        assert v646.verify_conn(connection) is False
        assert v646.migrate_conn(connection) is True
        connection.commit()
        assert v646.verify_conn(connection) is True
        assert v646.migrate_conn(connection) is True
        connection.commit()
        assert v646.verify_conn(connection) is True
        assert v646.rollback_conn(connection) is True
        connection.commit()
        assert v646.verify_conn(connection) is False
    finally:
        connection.close()


# ── 开关关闭零回归 ──────────────────────────────────────────────────

def test_switch_off_no_block(conn):
    service = QualityInspectionService(conn)
    # 无校准数据：开关关闭时不阻断手工建单（instrument_id 入参被忽略）
    conn.execute(
        "INSERT INTO inspection_plans (id, plan_no, name, inspection_type, "
        "org_id, equipment_id, instrument_id, priority, version, status) "
        "VALUES (50, 'QPL-202611-000050', '草稿计划', 'receiving', 1, 102, 101, "
        "100, 1, 'draft')")
    conn.execute(
        'INSERT INTO inspection_plan_lines (id, plan_id, line_no, characteristic_id, '
        'is_required) VALUES (50, 50, 10, 1, NULL)')
    conn.commit()
    # 计划守卫：开关关闭不阻断
    ctx = GuardContext(object_id='inspection_plan', action='crud_update',
                       params=_plan_data(equipment_id=102),
                       data_source=_GuardDS(conn))
    assert inspection_plan_scope_valid(ctx).ok
    # 批准计划：开关关闭不阻断
    service.approve_plan(50, user_id=7)
    # 建检：开关关闭不阻断，且快照写入
    result = service.create_manual(manual_payload(instrument_id=101))
    inspection = service._require_inspection(result['inspection_id'])
    assert inspection['instrument_id'] == 101


# ── gate_target 四值组合 ────────────────────────────────────────────

def test_gate_target_combinations(conn):
    _insert_spec(conn, 301, equipment_id=101)
    _insert_cal(conn, 301, equipment_id=101, calibrated_at='2026-01-01',
                next_due_at='2099-01-01', result='pass')
    conn.commit()
    _enable_gate(conn)

    data = {'org_id': 1, 'instrument_id': 101, 'equipment_id': 102}

    # instrument：仅测仪器（101 有效）→ equipment 102 无校准不影响
    _set_param(conn, calibration.PARAM_GATE_TARGET, 'instrument')
    assert calibration.evaluate_calibration_gate(conn, data)['passed'] is True

    # equipment：仅测被检设备（102 无记录/无规格 → SPEC_MISSING）
    _set_param(conn, calibration.PARAM_GATE_TARGET, 'equipment')
    result = calibration.evaluate_calibration_gate(conn, data)
    assert result['passed'] is False
    assert result['code'] == calibration.CODE_SPEC_MISSING
    assert result['field'] == 'equipment_id'

    # both：设备失败即阻断
    _set_param(conn, calibration.PARAM_GATE_TARGET, 'both')
    result = calibration.evaluate_calibration_gate(conn, data)
    assert result['passed'] is False and result['field'] == 'equipment_id'

    # none：不校验任何目标
    _set_param(conn, calibration.PARAM_GATE_TARGET, 'none')
    result = calibration.evaluate_calibration_gate(conn, data)
    assert result['passed'] is True and result['checks'] == []


# ── 失败区分与日期边界 ──────────────────────────────────────────────

def test_gate_failure_codes_and_boundaries(conn):
    _enable_gate(conn)
    # 有规格、无记录 → REQUIRED；规格缺失 → SPEC_MISSING
    _insert_spec(conn, 301, equipment_id=101)
    conn.commit()
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 101})['code'] == \
        calibration.CODE_REQUIRED
    _set_param(conn, calibration.PARAM_REQUIRE_SPEC, 'false')
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 103})['code'] == \
        calibration.CODE_REQUIRED
    _set_param(conn, calibration.PARAM_REQUIRE_SPEC, 'true')
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 103})['code'] == \
        calibration.CODE_SPEC_MISSING

    # 规格非强制且无记录 → 放行
    _insert_spec(conn, 302, equipment_id=103, is_required=0)
    conn.commit()
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 103})['passed'] is True

    # 有效记录：到期日当日有效、次日过期
    _insert_cal(conn, 301, equipment_id=101, calibrated_at='2026-11-01',
                next_due_at='2026-11-22', result='pass')
    conn.commit()
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 101},
        at_date='2026-11-22')['passed'] is True
    expired = calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 101}, at_date='2026-11-23')
    assert expired['code'] == calibration.CODE_EXPIRED
    assert expired['field'] == 'instrument_id'

    # 最新 active 为 fail / limited → FAILED；void 记录忽略
    _insert_cal(conn, 302, equipment_id=103, calibrated_at='2026-10-01',
                next_due_at='2026-12-01', result='pass')
    _insert_cal(conn, 303, equipment_id=103, calibrated_at='2026-11-01',
                next_due_at='2026-12-01', result='fail')
    conn.commit()
    failed = calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 103})
    assert failed['code'] == calibration.CODE_FAILED
    conn.execute("UPDATE equipment_calibrations SET result='limited' WHERE id=303")
    conn.commit()
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 103})['code'] == \
        calibration.CODE_FAILED
    conn.execute("UPDATE equipment_calibrations SET status='void' "
                 "WHERE id=303")
    conn.commit()
    # void 最新记录忽略后取上一条 pass
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': 103},
        at_date='2026-11-10')['passed'] is True


# ── block / warn 行为 ───────────────────────────────────────────────

def test_block_and_warn_modes(conn, caplog):
    _enable_gate(conn)
    _insert_spec(conn, 301, equipment_id=101)
    conn.commit()
    service = QualityInspectionService(conn)

    # block：create_manual 409 阻断且不产生检验单
    with pytest.raises(QualityError) as exc:
        service.create_manual(manual_payload(instrument_id=101))
    assert exc.value.code == calibration.CODE_REQUIRED
    assert exc.value.status == 409
    assert conn.execute('SELECT COUNT(*) FROM inspections').fetchone()[0] == 0

    # warn：仅告警放行
    _set_param(conn, calibration.PARAM_BLOCK_MODE, 'warn')
    with caplog.at_level('WARNING'):
        result = service.create_manual(manual_payload(instrument_id=101))
    inspection = service._require_inspection(result['inspection_id'])
    assert inspection['instrument_id'] == 101
    assert any('warn 仅记录' in record.message for record in caplog.records)


# ── 计划守卫 / 批准接入 ─────────────────────────────────────────────

def test_plan_guard_and_approve_gate(conn):
    _enable_gate(conn)
    _insert_spec(conn, 301, equipment_id=101)
    conn.commit()
    service = QualityInspectionService(conn)
    conn.execute(
        "INSERT INTO inspection_plans (id, plan_no, name, inspection_type, "
        "org_id, equipment_id, instrument_id, priority, version, status) "
        "VALUES (51, 'QPL-202611-000051', '草稿计划', 'receiving', 1, 102, 101, "
        "100, 1, 'draft')")
    conn.execute(
        'INSERT INTO inspection_plan_lines (id, plan_id, line_no, characteristic_id, '
        'is_required) VALUES (51, 51, 10, 1, NULL)')
    conn.commit()

    ds = _GuardDS(conn)
    ctx = GuardContext(object_id='inspection_plan', action='crud_update',
                       params=_plan_data(equipment_id=102), data_source=ds)
    blocked = inspection_plan_scope_valid(ctx)
    assert not blocked.ok and blocked.rule == calibration.CODE_REQUIRED
    with pytest.raises(QualityError) as exc:
        service.approve_plan(51, user_id=7)
    assert exc.value.code == calibration.CODE_REQUIRED
    assert exc.value.status == 400

    # 有效校准后守卫与批准均通过
    _insert_cal(conn, 301, equipment_id=101, calibrated_at='2026-01-01',
                next_due_at='2099-01-01', result='pass')
    conn.commit()
    assert inspection_plan_scope_valid(ctx).ok
    assert service.approve_plan(51, user_id=7)['status'] == 'approved'


# ── 建检快照与不回读计划 ────────────────────────────────────────────

def test_inspection_snapshot_not_reread_plan(conn):
    _enable_gate(conn)
    _insert_spec(conn, 301, equipment_id=101)
    _insert_cal(conn, 301, equipment_id=101, calibrated_at='2026-01-01',
                next_due_at='2099-01-01', result='pass')
    # 计划 1（收货 approved）挂检验仪器 101
    conn.execute('UPDATE inspection_plans SET instrument_id=101 WHERE id=1')
    conn.execute(
        "INSERT INTO batches (id, batch_no, item_id, org_id, qty, qty_uom_id, "
        "quality_status, source) VALUES "
        "(2, 'B-2', 1, 1, 100, 1, 'unrestricted', 'purchase')")
    conn.commit()
    service = QualityInspectionService(conn)
    result = service.create_from_receipt(
        1, lines=[receipt_line(line_id=12, batch_id=2, receipt_no='GR-2')])
    inspection_id = result['created'][0]
    inspection = service._require_inspection(inspection_id)
    assert inspection['instrument_id'] == 101
    assert inspection['equipment_id'] is None

    # 建检后修改计划仪器为无效设备 103：检验单快照不变，判定只读快照
    conn.execute('UPDATE inspection_plans SET instrument_id=103 WHERE id=1')
    conn.commit()
    snapshot = service._require_inspection(inspection_id)
    assert snapshot['instrument_id'] == 101
    assert calibration.evaluate_calibration_gate(
        conn, {'org_id': 1, 'instrument_id': snapshot['instrument_id']},
        at_date='2026-11-22')['passed'] is True

    # 手工建单：显式 instrument_id/equipment_id 入参覆盖计划头快照
    result2 = service.create_manual(
        manual_payload(instrument_id=101, equipment_id=102))
    inspection2 = service._require_inspection(result2['inspection_id'])
    assert inspection2['instrument_id'] == 101
    assert inspection2['equipment_id'] == 102
