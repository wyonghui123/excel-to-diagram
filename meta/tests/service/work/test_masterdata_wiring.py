# ALLOW_RAW_SQL: 内存 SQLite 夹具/服务测试，不触碰真实库
# -*- coding: utf-8 -*-
"""EM-P1-2 / EM-P1-3 接线测试。

覆盖：
  · resource_assignment BO 守卫：技能/校准/寿命/可用性/停机阻断，
    update 排除自身、仅改状态短路、单次委托 validate_assignment；
  · 生产报工成功自动累计设备 COUNT 寿命（TIME 跳过、缺表/缺列 fail-open）。
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from meta.core.exceptions import FieldPolicyViolationError
from meta.services import production_reporting_service as reporting_module
from meta.services import resource_matching_service as matching
from meta.services.production_reporting_service import ProductionReportingService
from meta.services.resource_matching_service import (
    ResourceAssignmentGuardInterceptor,
    ResourceAssignmentGuardViolation,
)
from meta.tests.inventory_test_doubles import (
    BATCH_ID, LOCATION_ID, ORG_ID, UOM_ID,
)
from meta.tests.shared.work_execution_d_fixtures import (
    COMPONENT_ITEM_ID, OUTPUT_COPRODUCT_ID, OUTPUT_PRIMARY_ID, PROD_TASK_ID,
    WORK_OPERATION_ID, add_production_task, build_d_series_db, new_ds,
)
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

# ── EM-P1-2 资源分配守卫 ────────────────────────────────────────────

_ASSIGN_SCHEMA = """
CREATE TABLE calendars (
    id INTEGER PRIMARY KEY, status TEXT DEFAULT 'active',
    day_mask_mon INTEGER DEFAULT 1, day_mask_tue INTEGER DEFAULT 1,
    day_mask_wed INTEGER DEFAULT 1, day_mask_thu INTEGER DEFAULT 1,
    day_mask_fri INTEGER DEFAULT 1, day_mask_sat INTEGER DEFAULT 1,
    day_mask_sun INTEGER DEFAULT 1);
CREATE TABLE calendar_days (
    id INTEGER PRIMARY KEY, calendar_id INTEGER, date TEXT, day_type TEXT);
CREATE TABLE shifts (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT, start_time TEXT,
    end_time TEXT, crosses_midnight INTEGER DEFAULT 0,
    break_minutes INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1,
    valid_from TEXT, valid_to TEXT);
CREATE TABLE calendar_shifts (
    id INTEGER PRIMARY KEY, calendar_id INTEGER, shift_id INTEGER,
    seq INTEGER DEFAULT 1, capacity_factor REAL DEFAULT 1.0,
    valid_from TEXT, valid_to TEXT);
CREATE TABLE locations (
    id INTEGER PRIMARY KEY, calendar_id INTEGER, org_id INTEGER);
CREATE TABLE resources (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT,
    resource_kind TEXT DEFAULT 'machine', person_ref INTEGER,
    calendar_id INTEGER, location_id INTEGER, capacity_units REAL DEFAULT 1,
    utilization_pct REAL DEFAULT 100, capacity_per_day REAL,
    capacity_uom_id INTEGER, is_active INTEGER DEFAULT 1,
    valid_from TEXT, valid_to TEXT);
CREATE TABLE resource_groups (
    id INTEGER PRIMARY KEY, code TEXT, calendar_id INTEGER,
    is_active INTEGER DEFAULT 1);
CREATE TABLE resource_group_members (
    id INTEGER PRIMARY KEY, group_id INTEGER, resource_id INTEGER,
    priority INTEGER, valid_from TEXT, valid_to TEXT);
CREATE TABLE resource_assignments (
    id INTEGER PRIMARY KEY, work_order_operation_id INTEGER,
    resource_id INTEGER, planned_start TEXT, planned_end TEXT,
    planned_qty REAL, status TEXT DEFAULT 'planned',
    source TEXT DEFAULT 'manual');
CREATE TABLE resource_capabilities (
    id INTEGER PRIMARY KEY, resource_id INTEGER, skill_id INTEGER,
    level INTEGER, valid_from TEXT, valid_to TEXT);
CREATE TABLE operation_resource_requirements (
    id INTEGER PRIMARY KEY, operation_id INTEGER, required_skill_id INTEGER,
    min_level INTEGER);
CREATE TABLE resource_availabilities (
    id INTEGER PRIMARY KEY, resource_id INTEGER,
    availability_type TEXT DEFAULT 'unavailable', start_at TEXT,
    end_at TEXT, reason TEXT, source TEXT DEFAULT 'manual');
CREATE TABLE equipment (
    id INTEGER PRIMARY KEY, equipment_no TEXT, asset_class TEXT,
    resource_id INTEGER, lifecycle_status TEXT DEFAULT 'in_service',
    calibration_due_at TEXT, calibration_status TEXT, life_limit INTEGER,
    life_warn_pct REAL DEFAULT 80, life_used INTEGER DEFAULT 0);
CREATE TABLE equipment_downtimes (
    id INTEGER PRIMARY KEY, equipment_id INTEGER, start_at TEXT,
    end_at TEXT, downtime_reason_code TEXT);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY, employee_no TEXT, name TEXT,
    person_profile_id INTEGER, user_id INTEGER, org_id INTEGER,
    location_id INTEGER, status TEXT DEFAULT 'active');
CREATE TABLE employee_shift_assignments (
    id INTEGER PRIMARY KEY, employee_id INTEGER, shift_id INTEGER,
    day_mask_mon INTEGER DEFAULT 1, day_mask_tue INTEGER DEFAULT 1,
    day_mask_wed INTEGER DEFAULT 1, day_mask_thu INTEGER DEFAULT 1,
    day_mask_fri INTEGER DEFAULT 1, day_mask_sat INTEGER DEFAULT 1,
    day_mask_sun INTEGER DEFAULT 1, seq INTEGER DEFAULT 1,
    effective_from TEXT, effective_to TEXT, resource_group_id INTEGER,
    work_center_id INTEGER, note TEXT);
CREATE TABLE work_order_operations (
    id INTEGER PRIMARY KEY, work_order_id INTEGER,
    resource_group_id INTEGER, required_skill_id INTEGER,
    work_definition_operation_id INTEGER);
"""


def _assign_conn():
    conn = new_compat_conn('masterdata_wiring.db')
    conn.executescript(_ASSIGN_SCHEMA)
    conn.execute(
        "INSERT INTO resources (id, code, resource_kind, is_active) "
        "VALUES (1, 'R1', 'machine', 1)")
    conn.execute(
        "INSERT INTO resources (id, code, resource_kind, is_active) "
        "VALUES (2, 'R2', 'machine', 1)")
    conn.execute('INSERT INTO work_order_operations VALUES (10, 1, NULL, 7, 100)')
    conn.execute('INSERT INTO operation_resource_requirements VALUES (1, 100, 7, 3)')
    conn.execute(
        'INSERT INTO resource_capabilities (resource_id, skill_id, level, '
        "valid_from, valid_to) VALUES (1, 7, 2, '2026-01-01', '2026-12-31')")
    conn.execute(
        'INSERT INTO resource_capabilities (resource_id, skill_id, level, '
        "valid_from, valid_to) VALUES (2, 7, 4, '2026-01-01', '2026-12-31')")
    return conn


def _context(conn, params, *, action='crud_create', old_data=None,
             object_id=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id='resource_assignment'),
        action=action,
        params=params,
        old_data=old_data or {},
        data_source=conn,
        object_id=object_id,
    )


def _submission(**overrides):
    data = {
        'work_order_operation_id': 10,
        'resource_id': 2,
        'planned_start': '2026-12-18 09:00:00',
        'planned_end': '2026-12-18 10:00:00',
        'planned_qty': 1,
    }
    data.update(overrides)
    return data


def test_guard_declares_consistent_metadata_and_blocks_low_skill():
    conn = _assign_conn()
    try:
        interceptor = ResourceAssignmentGuardInterceptor()
        assert interceptor.objects == ('resource_assignment',)
        assert interceptor.guard_priority == 58
        assert issubclass(ResourceAssignmentGuardViolation,
                          FieldPolicyViolationError)
        wiring_source = (
            Path(matching.__file__).resolve().parents[1] / 'api' / 'wiring.py'
        ).read_text(encoding='utf-8')
        assert 'ResourceAssignmentGuardInterceptor' in wiring_source
        with pytest.raises(ResourceAssignmentGuardViolation) as error:
            interceptor.before_action(_context(conn, _submission(resource_id=1)))
        assert error.value.code == 'SKILL_BELOW_MIN_LEVEL'

        # 资源 2 技能达标 -> 合法创建通过（单次委托 validate_assignment）
        calls = []
        original = matching.validate_assignment

        def counted(*args, **kwargs):
            calls.append(kwargs)
            return original(*args, **kwargs)

        matching.validate_assignment = counted
        try:
            interceptor.before_action(_context(conn, _submission(resource_id=2)))
        finally:
            matching.validate_assignment = original
        assert len(calls) == 1
        assert calls[0]['skill_policy'] == 'block'
        assert calls[0]['enforce_equipment'] is True
        assert calls[0]['enforce_availability'] is True
    finally:
        conn.close()


def test_guard_blocks_equipment_calibration_and_life_exceeded():
    conn = _assign_conn()
    try:
        interceptor = ResourceAssignmentGuardInterceptor()
        conn.execute(
            'INSERT INTO equipment (id, equipment_no, asset_class, resource_id, '
            "calibration_due_at) VALUES (1, 'EQ1', 'TOOL', 2, '2026-12-01')")
        with pytest.raises(ResourceAssignmentGuardViolation) as overdue:
            interceptor.before_action(_context(conn, _submission(resource_id=2)))
        assert overdue.value.code == 'EQUIPMENT_CALIBRATION_OVERDUE'

        conn.execute(
            "UPDATE equipment SET calibration_due_at = '2027-06-01', "
            'life_limit = 10, life_used = 10 WHERE id = 1')
        with pytest.raises(ResourceAssignmentGuardViolation) as exceeded:
            interceptor.before_action(_context(conn, _submission(resource_id=2)))
        assert exceeded.value.code == 'EQUIPMENT_LIFE_EXCEEDED'

        conn.execute('UPDATE equipment SET life_used = 0 WHERE id = 1')
        interceptor.before_action(_context(conn, _submission(resource_id=2)))
    finally:
        conn.close()


def test_guard_blocks_availability_gap_and_downtime_overlap():
    conn = _assign_conn()
    try:
        interceptor = ResourceAssignmentGuardInterceptor()
        conn.execute('UPDATE resource_capabilities SET level = 4 WHERE resource_id = 1')
        conn.execute('INSERT INTO calendars (id) VALUES (1)')
        conn.execute(
            "INSERT INTO shifts (id, code, name, start_time, end_time, is_active) "
            "VALUES (1, 'DAY', '白班', '08:00', '17:00', 1)")
        conn.execute(
            'INSERT INTO calendar_shifts (id, calendar_id, shift_id) VALUES (1, 1, 1)')
        conn.execute('UPDATE resources SET calendar_id = 1 WHERE id = 1')
        conn.execute(
            'INSERT INTO resource_availabilities (id, resource_id, '
            "availability_type, start_at, end_at) VALUES (1, 1, 'unavailable', "
            "'2026-12-18 10:00:00', '2026-12-18 11:00:00')")
        with pytest.raises(ResourceAssignmentGuardViolation) as outside:
            interceptor.before_action(_context(conn, _submission(
                resource_id=1,
                planned_start='2026-12-18 09:00:00',
                planned_end='2026-12-18 10:30:00')))
        assert outside.value.code == 'ASSIGNMENT_OUTSIDE_AVAILABILITY'
        interceptor.before_action(_context(conn, _submission(
            resource_id=1,
            planned_start='2026-12-18 08:00:00',
            planned_end='2026-12-18 09:00:00')))

        conn.execute(
            "INSERT INTO equipment (id, equipment_no, asset_class, resource_id) "
            "VALUES (1, 'EQ1', 'TOOL', 2)")
        conn.execute(
            'INSERT INTO equipment_downtimes (id, equipment_id, start_at, end_at) '
            "VALUES (1, 1, '2026-12-18 08:30:00', '2026-12-18 09:30:00')")
        with pytest.raises(ResourceAssignmentGuardViolation) as downtime:
            interceptor.before_action(_context(conn, _submission(
                resource_id=2,
                planned_start='2026-12-18 09:00:00',
                planned_end='2026-12-18 10:00:00')))
        assert downtime.value.code == 'EQUIPMENT_DOWNTIME_CONFLICT'
        interceptor.before_action(_context(conn, _submission(
            resource_id=2,
            planned_start='2026-12-18 09:30:00',
            planned_end='2026-12-18 10:30:00')))
    finally:
        conn.close()


def test_guard_update_skips_status_only_and_excludes_self():
    conn = _assign_conn()
    try:
        conn.execute(
            'INSERT INTO resource_assignments (id, work_order_operation_id, '
            'resource_id, planned_start, planned_end, planned_qty, status, source) '
            "VALUES (5, 10, 2, '2026-12-18 09:00:00', '2026-12-18 10:00:00', "
            "1, 'planned', 'manual')")
        old = {
            'id': 5, 'work_order_operation_id': 10, 'resource_id': 2,
            'planned_start': '2026-12-18 09:00:00',
            'planned_end': '2026-12-18 10:00:00',
            'planned_qty': 1, 'status': 'planned',
        }
        calls = []
        original = matching.validate_assignment

        def counted(*args, **kwargs):
            calls.append(kwargs)
            return original(*args, **kwargs)

        matching.validate_assignment = counted
        try:
            interceptor = ResourceAssignmentGuardInterceptor()
            # 仅改状态：调度字段未变 -> 短路，不调用校验
            interceptor.before_action(_context(
                conn, {'status': 'confirmed'}, action='crud_update',
                old_data=old, object_id=5))
            assert calls == []

            # 改时间窗：与自身旧行重叠，但 exclude_assignment_id=5 -> 通过
            interceptor.before_action(_context(
                conn, {'planned_end': '2026-12-18 11:00:00'},
                action='crud_update', old_data=old, object_id=5))
            assert len(calls) == 1
            assert calls[0]['exclude_assignment_id'] == 5
        finally:
            matching.validate_assignment = original
    finally:
        conn.close()


def test_guard_short_circuits_missing_required_fields():
    conn = _assign_conn()
    try:
        def forbidden(*_args, **_kwargs):
            raise AssertionError('缺少必填字段时不应调用 validate_assignment')

        original = matching.validate_assignment
        matching.validate_assignment = forbidden
        try:
            interceptor = ResourceAssignmentGuardInterceptor()
            interceptor.before_action(_context(conn, {'status': 'planned'}))
        finally:
            matching.validate_assignment = original
    finally:
        conn.close()


# ── EM-P1-3 报工自动累计设备寿命 ────────────────────────────────────

CONSUMED_BATCH_ID = BATCH_ID + COMPONENT_ITEM_ID


def _life_db(group_code='COUNT'):
    conn = build_d_series_db()
    add_production_task(conn)
    conn.execute('ALTER TABLE uoms ADD COLUMN uom_group_id INTEGER')
    conn.execute(
        'CREATE TABLE uom_groups (id INTEGER PRIMARY KEY, code TEXT, '
        'name TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
    conn.execute(
        'INSERT INTO uom_groups (id, code, name) VALUES (1, ?, ?)',
        [group_code, '寿命单位组'])
    conn.execute('UPDATE uoms SET uom_group_id = 1 WHERE id = ?', [UOM_ID])
    conn.execute(
        'INSERT INTO equipment (id, equipment_no, name, asset_class, org_id, '
        'lifecycle_status, resource_id, life_limit, life_uom_id, '
        "life_warn_pct, life_used) VALUES (9501, 'EQ-LIFE', '寿命设备', "
        "'PRODUCTION', ?, 'IN_SERVICE', 555, 100, ?, 80, 0)",
        [ORG_ID, UOM_ID])
    conn.commit()
    return conn


def _report_payload(qty_good=10, token='life-1',
                    output_line_id=OUTPUT_PRIMARY_ID):
    return {
        'client_token': token, 'org_id': ORG_ID, 'uom_id': UOM_ID,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': output_line_id, 'qty_good': qty_good,
                   'location_id': LOCATION_ID}],
    }


@pytest.mark.parametrize('group_code,expected', [
    ('COUNT', 10), ('count', 10), ('TIME', 0),
])
def test_report_accumulates_equipment_life_only_for_count_uom(
        group_code, expected):
    conn = _life_db(group_code)
    try:
        service = ProductionReportingService(new_ds(conn))
        service.create_production_task(
            PROD_TASK_ID, WORK_OPERATION_ID, resource_id=555, actor='tester')
        service.report(PROD_TASK_ID, _report_payload(), 'tester')
        life_used = conn.execute(
            'SELECT life_used FROM equipment WHERE id = 9501').fetchone()[0]
        assert life_used == expected
    finally:
        conn.close()


def test_report_accumulates_across_multiple_reports_without_direct_write():
    conn = _life_db('COUNT')
    try:
        service = ProductionReportingService(new_ds(conn))
        service.create_production_task(
            PROD_TASK_ID, WORK_OPERATION_ID, resource_id=555, actor='tester')
        service.report(PROD_TASK_ID, _report_payload(3, 'life-multi-1'), 'tester')
        service.report(PROD_TASK_ID, _report_payload(
            4, 'life-multi-2', OUTPUT_COPRODUCT_ID), 'tester')
        life_used = conn.execute(
            'SELECT life_used FROM equipment WHERE id = 9501').fetchone()[0]
        assert life_used == 7

        source = Path(reporting_module.__file__).read_text(encoding='utf-8')
        upper = source.upper()
        assert 'UPDATE EQUIPMENT' not in upper
        assert 'INSERT INTO EQUIPMENT' not in upper
    finally:
        conn.close()


def test_life_accumulation_fail_open_when_equipment_table_missing():
    conn = _life_db('COUNT')
    try:
        conn.execute('DROP TABLE equipment')
        conn.commit()
        service = ProductionReportingService(new_ds(conn))
        assert service._accumulate_equipment_life({'resource_id': 555}, 5) is None
    finally:
        conn.close()


def test_life_accumulation_skips_when_uom_columns_missing():
    conn = build_d_series_db()
    try:
        add_production_task(conn)
        conn.execute(
            'INSERT INTO equipment (id, equipment_no, name, asset_class, '
            'org_id, lifecycle_status, resource_id, life_limit, life_uom_id, '
            "life_warn_pct, life_used) VALUES (9501, 'EQ-LIFE', '寿命设备', "
            "'PRODUCTION', ?, 'IN_SERVICE', 555, 100, ?, 80, 0)",
            [ORG_ID, UOM_ID])
        conn.commit()
        service = ProductionReportingService(new_ds(conn))
        assert service._accumulate_equipment_life({'resource_id': 555}, 5) is None
        life_used = conn.execute(
            'SELECT life_used FROM equipment WHERE id = 9501').fetchone()[0]
        assert life_used == 0
    finally:
        conn.close()
