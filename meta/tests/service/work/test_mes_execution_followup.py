# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走 :memory:
# ALLOW_RAW_SQL: 本文件为内存 SQLite 夹具/服务测试，不触碰真实库
# -*- coding: utf-8 -*-
"""生产执行（MES）主数据 followup 服务测试（PE-M1/M2/M3/M4/M6/M7）。"""
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.tests import test_db_support as _tds

from meta.core.reason_code_ref import (  # noqa: E402
    PRODUCTION_SCRAP_SCOPES, check_reason_code)
from meta.services.equipment_masterdata_service import (  # noqa: E402
    EquipmentMasterdataError, compute_calibration_status,
    get_equipment_dispatch_state, record_life_usage,
    refresh_calibration_status, resolve_calibration_status)
from meta.services.work_definition_inspection_resolver import (  # noqa: E402
    resolve_plan_lines_for_operation)
from meta.services.production_reporting_definition_snapshot import (  # noqa: E402
    ProductionSnapshotError, capture_operation_snapshot, queue_wait_minutes)
from meta.services.production_reporting_service import (  # noqa: E402
    ProductionReportingService)
from meta.services.resource_matching_service import (  # noqa: E402
    ResourceMatchingError, _assert_resource_availability,
    create_validated_assignment, validate_assignment)
from meta.tests.inventory_test_doubles import (  # noqa: E402
    BATCH_ID, ITEM_ID, LOCATION_ID, ORG_ID, UOM_ID)
from meta.tests.shared.schema_subset import create_tables  # noqa: E402
from meta.tests.shared.work_execution_d_fixtures import (  # noqa: E402
    OUTPUT_PRIMARY_ID, PROD_TASK_ID, WORK_OPERATION_ID, add_production_task,
    build_d_series_db, new_ds)
from meta.services.inventory_guard_service import InventoryError  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402


# ════════════════════════════════════════
# PE-M1 原因码
# ════════════════════════════════════════
@pytest.fixture(autouse=True)
def _tenant_guard_relaxed(monkeypatch):
    """最小夹具表缺 tenant_id/上下文时避免 PG strict 误报。"""
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '0')


def _memory_conn():
    if _tds.is_backend('pg'):
        return _tds.new_compat_conn()
    return sqlite3.connect(':memory:', isolation_level=None)


def _reason_conn(with_table=True):
    conn = _memory_conn()
    if with_table:
        conn.execute(
            'CREATE TABLE reason_codes (id INTEGER PRIMARY KEY, scope TEXT, '
            'code TEXT, name TEXT, is_active INTEGER DEFAULT 1)')
        conn.executemany(
            'INSERT INTO reason_codes (scope, code, name, is_active) '
            'VALUES (?, ?, ?, ?)', [
                ('production', 'SCRAP_MATERIAL', '材料报废', 1),
                ('wms', 'SCRAP_DAMAGED', '破损', 1),
                ('common', 'OTHER', '其他', 1),
                ('production', 'SCRAP_OFF', '已停用', 0),
                ('quality', 'QUALITY_ONLY', '质量域', 1),
            ])
    return conn


def test_check_reason_code_statuses_and_table_missing_fail_open():
    conn = _reason_conn()
    try:
        assert check_reason_code(conn, 'SCRAP_MATERIAL')['status'] == 'ok'
        assert check_reason_code(conn, 'SCRAP_DAMAGED')['status'] == 'ok'
        assert check_reason_code(conn, 'OTHER')['status'] == 'ok'
        assert check_reason_code(conn, 'SCRAP_OFF')['status'] == 'inactive'
        assert check_reason_code(conn, 'QUALITY_ONLY')['status'] == 'scope'
        assert check_reason_code(conn, 'NOPE')['status'] == 'unknown'
        assert check_reason_code(conn, '')['valid'] is False
        assert check_reason_code(conn, 'OTHER', scopes=('production',))['status'] == 'scope'
    finally:
        conn.close()
    empty = _reason_conn(with_table=False)
    try:
        result = check_reason_code(empty, 'ANY')
        assert result == {'valid': True, 'status': 'table_missing'}
    finally:
        empty.close()
    assert PRODUCTION_SCRAP_SCOPES == ('production', 'wms', 'common')


def _reason_payload(reason):
    return {
        'client_token': 'm1-' + str(reason), 'org_id': ORG_ID,
        'uom_id': UOM_ID, 'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': BATCH_ID + ITEM_ID,
        'scrap_reason_code': reason,
        'disposition': 'scrap',
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                   'qty_scrapped': 1, 'location_id': LOCATION_ID}],
    }


def test_report_blocks_invalid_scrap_reason_and_accepts_valid():
    conn = build_d_series_db()
    add_production_task(conn)
    create_tables(conn, ['reason_codes'])
    conn.executemany(
        'INSERT INTO reason_codes (scope, code, name, is_active) '
        'VALUES (?, ?, ?, ?)', [
            ('production', 'SCRAP_MATERIAL', '材料报废', 1),
            ('production', 'SCRAP_OFF', '已停用', 0),
            ('quality', 'QUALITY_ONLY', '质量域', 1),
        ])
    conn.commit()
    ds = new_ds(conn)
    service = ProductionReportingService(ds)
    service.create_production_task(PROD_TASK_ID, WORK_OPERATION_ID,
                                   actor='tester')
    with pytest.raises(InventoryError) as invalid:
        service.report(PROD_TASK_ID, _reason_payload('NOPE'), 'tester')
    assert invalid.value.code == 'PRODUCTION_SCRAP_REASON_INVALID'
    with pytest.raises(InventoryError) as inactive:
        service.report(PROD_TASK_ID, _reason_payload('SCRAP_OFF'), 'tester')
    assert inactive.value.code == 'PRODUCTION_SCRAP_REASON_INVALID'
    with pytest.raises(InventoryError) as scope:
        service.report(PROD_TASK_ID, _reason_payload('QUALITY_ONLY'), 'tester')
    assert scope.value.code == 'PRODUCTION_SCRAP_REASON_INVALID'
    result = service.report(
        PROD_TASK_ID, _reason_payload('SCRAP_MATERIAL'), 'tester')
    assert result


# ════════════════════════════════════════
# PE-M2 设备校准/寿命
# ════════════════════════════════════════
def test_calibration_status_boundaries_and_resolve():
    assert compute_calibration_status(None) == 'not_required'
    assert compute_calibration_status('2026-12-17 08:00:00',
                                      as_of='2026-12-18') == 'overdue'
    assert compute_calibration_status('2026-12-18 08:00:00',
                                      as_of='2026-12-18') == 'due_soon'
    assert compute_calibration_status('2027-01-17 00:00:00',
                                      as_of='2026-12-18') == 'due_soon'
    assert compute_calibration_status('2027-01-18 00:00:00',
                                      as_of='2026-12-18') == 'valid'
    assert resolve_calibration_status(
        {'calibration_due_at': '2026-12-01', 'calibration_status': 'valid'},
        as_of='2026-12-18') == 'overdue'


def _equipment_conn():
    conn = _memory_conn()
    conn.execute(
        'CREATE TABLE equipment (id INTEGER PRIMARY KEY, equipment_no TEXT, '
        'asset_class TEXT, resource_id INTEGER, calibration_due_at TEXT, '
        'calibration_status TEXT, life_limit INTEGER, life_warn_pct REAL '
        'DEFAULT 80, life_used INTEGER DEFAULT 0)')
    conn.execute(
        'INSERT INTO equipment (id, equipment_no, asset_class, resource_id, '
        'calibration_due_at, calibration_status, life_limit, life_warn_pct, '
        "life_used) VALUES (1, 'EQ1', 'TOOL', 9, '2026-12-01', 'valid', "
        '10, 80, 0)')
    conn.execute(
        'INSERT INTO equipment (id, equipment_no, asset_class, resource_id, '
        "life_limit, life_warn_pct, life_used) VALUES (2, 'EQ2', 'METER', "
        '10, 10, 80, 3)')
    return conn


def test_equipment_life_and_dispatch_state():
    conn = _equipment_conn()
    try:
        result = record_life_usage(conn, 1, 8)
        assert result['life_used'] == 8
        assert result['life_warning'] is True
        assert result['life_exceeded'] is False
        result = record_life_usage(conn, 1, 2)
        assert result['life_used'] == 10
        assert result['life_exceeded'] is True
        with pytest.raises(EquipmentMasterdataError) as err:
            record_life_usage(conn, 1, 0)
        assert err.value.code == 'EQUIPMENT_LIFE_DELTA_INVALID'
        with pytest.raises(EquipmentMasterdataError) as err2:
            record_life_usage(conn, 999, 1)
        assert err2.value.code == 'EQUIPMENT_NOT_FOUND'

        state = get_equipment_dispatch_state(
            conn, 9, as_of='2026-12-18')
        assert state['calibration_status'] == 'overdue'
        assert state['calibration_block'] is True
        assert state['life_block'] is True
        no_equipment = get_equipment_dispatch_state(
            conn, 12345, as_of='2026-12-18')
        assert no_equipment['calibration_block'] is False
        assert no_equipment['life_block'] is False

        updated = refresh_calibration_status(conn, as_of='2026-12-18')
        assert updated == 2
        status_values = {
            row[0] for row in conn.execute(
                'SELECT calibration_status FROM equipment').fetchall()}
        assert 'overdue' in status_values
        assert 'not_required' in status_values
    finally:
        conn.close()


# ════════════════════════════════════════
# PE-M3 快照 + 排队
# ════════════════════════════════════════
def _snapshot_conn():
    conn = _memory_conn()
    conn.execute(
        'CREATE TABLE work_definitions (id INTEGER PRIMARY KEY, revision INTEGER)')
    conn.execute(
        'CREATE TABLE work_definition_operations (id INTEGER PRIMARY KEY, '
        'work_definition_id INTEGER, min_queue_minutes REAL, '
        'max_queue_minutes REAL)')
    conn.execute("INSERT INTO work_definitions VALUES (5, 3)")
    conn.execute(
        'INSERT INTO work_definition_operations VALUES (11, 5, 20, 90)')
    return conn


def test_capture_operation_snapshot_and_mismatch():
    conn = _snapshot_conn()
    try:
        out = capture_operation_snapshot(
            conn, {'work_definition_operation_id': 11})
        assert out['work_definition_id'] == 5
        assert out['work_definition_revision'] == 3
        assert out['min_queue_minutes'] == 20
        assert out['max_queue_minutes'] == 90

        manual = capture_operation_snapshot(conn, {'operation_name': '手填'})
        assert 'work_definition_revision' not in manual

        with pytest.raises(ProductionSnapshotError) as err:
            capture_operation_snapshot(
                conn, {'work_definition_operation_id': 11,
                       'work_definition_revision': 99})
        assert err.value.code == 'PRODUCTION_SNAPSHOT_MISMATCH'

        with pytest.raises(ProductionSnapshotError) as err2:
            capture_operation_snapshot(
                conn, {'work_definition_operation_id': 404})
        assert err2.value.code == 'PRODUCTION_DEFINITION_NOT_FOUND'
    finally:
        conn.close()


def test_queue_wait_minutes_pure_function():
    assert queue_wait_minutes(
        '2026-12-18 10:00:00', '2026-12-18 10:45:00') == 45.0
    assert queue_wait_minutes('2026-12-18 10:00:00', None) is None
    assert queue_wait_minutes('bad', '2026-12-18 10:00:00') is None


def _queue_report_env():
    conn = _memory_conn()
    conn.executescript("""
        CREATE TABLE work_order_operations (
            id INTEGER PRIMARY KEY, work_order_id INTEGER, seq INTEGER,
            status TEXT, count_point BOOLEAN DEFAULT TRUE,
            is_outside_processing BOOLEAN DEFAULT FALSE,
            min_queue_minutes REAL, max_queue_minutes REAL);
        CREATE TABLE production_tasks (
            id INTEGER PRIMARY KEY, task_id INTEGER, operation_id INTEGER);
        CREATE TABLE tasks (
            id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT);
        CREATE TABLE production_task_outputs (
            id INTEGER PRIMARY KEY, task_id INTEGER);
    """)
    conn.execute(
        "INSERT INTO work_order_operations VALUES (10, 1, 10, 'completed', TRUE, FALSE, NULL, NULL)")
    conn.execute(
        "INSERT INTO work_order_operations VALUES (20, 1, 20, 'in_progress', TRUE, FALSE, 30, 60)")
    conn.execute('INSERT INTO production_tasks VALUES (1, 1000, 10)')
    conn.execute('INSERT INTO production_tasks VALUES (2, 2000, 20)')
    conn.execute("INSERT INTO tasks VALUES (1000, '2026-12-18 09:00:00', "
                 "'2026-12-18 10:00:00')")
    conn.execute("INSERT INTO tasks VALUES (2000, NULL, NULL)")
    return conn


def test_reporting_queue_time_validation():
    conn = _queue_report_env()
    ds = MemDataSource(conn)
    service = ProductionReportingService(ds)
    operation = {'id': 20, 'work_order_id': 1, 'seq': 20,
                 'min_queue_minutes': 30, 'max_queue_minutes': 60}
    header = {'source_task_id': None}
    task_ok = {'id': 2000, 'started_at': '2026-12-18 10:45:00'}
    service._assert_queue_time(operation, header, task_ok, 't', 2000)

    task_short = {'id': 2000, 'started_at': '2026-12-18 10:20:00'}
    with pytest.raises(InventoryError) as short:
        service._assert_queue_time(operation, header, task_short, 't', 2000)
    assert short.value.code == 'PRODUCTION_QUEUE_TIME_BELOW_MIN'

    task_long = {'id': 2000, 'started_at': '2026-12-18 11:10:00'}
    with pytest.raises(InventoryError) as over:
        service._assert_queue_time(operation, header, task_long, 't', 2000)
    assert over.value.code == 'PRODUCTION_QUEUE_TIME_EXCEEDED'

    # 返工豁免
    service._assert_queue_time(operation, {'source_task_id': 55},
                               task_short, 't', 2000)
    # 非首次报工跳过
    conn.execute('INSERT INTO production_task_outputs VALUES (1, 2000)')
    service._assert_queue_time(operation, header, task_short, 't', 2000)
    conn.close()


# ════════════════════════════════════════
# PE-M4 检验计划 resolver
# ════════════════════════════════════════
def test_inspection_plan_resolver_filters_approved_and_splits():
    conn = _memory_conn()
    conn.executescript("""
        CREATE TABLE inspection_plans (id INTEGER PRIMARY KEY, status TEXT);
        CREATE TABLE inspection_plan_lines (
            id INTEGER PRIMARY KEY, plan_id INTEGER, line_no INTEGER,
            work_definition_id INTEGER, operation_id INTEGER,
            characteristic_id INTEGER);
        CREATE TABLE work_definition_operations (
            id INTEGER PRIMARY KEY, work_definition_id INTEGER);
        INSERT INTO inspection_plans VALUES (1, 'approved');
        INSERT INTO inspection_plans VALUES (2, 'draft');
        INSERT INTO work_definition_operations VALUES (11, 5);
        INSERT INTO inspection_plan_lines VALUES (101, 1, 2, 5, 11, 7);
        INSERT INTO inspection_plan_lines VALUES (102, 1, 1, 5, NULL, 8);
        INSERT INTO inspection_plan_lines VALUES (103, 2, 1, 5, 11, 9);
    """)
    source = MemDataSource(conn)
    result = resolve_plan_lines_for_operation(source, 11)
    assert result['work_definition_id'] == 5
    assert result['operation_id'] == 11
    assert [row['id'] for row in result['operation_lines']] == [101]
    assert [row['id'] for row in result['definition_lines']] == [102]
    assert result['plan_ids'] == [1]
    missing = resolve_plan_lines_for_operation(source, 999)
    assert missing['operation_lines'] == []
    conn.close()


# ════════════════════════════════════════
# PE-M6 / PE-M7 派工校验
# ════════════════════════════════════════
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
CREATE TABLE person_skills (
    id INTEGER PRIMARY KEY, holder_party_id INTEGER, skill_id INTEGER,
    level INTEGER, acquired_date TEXT, expiry_date TEXT, status TEXT,
    verification_status TEXT, evidence_ref TEXT);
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
"""


def _assign_conn():
    conn = _memory_conn()
    conn.executescript(_ASSIGN_SCHEMA)
    conn.execute(
        'CREATE TABLE work_order_operations (id INTEGER PRIMARY KEY, '
        'work_order_id INTEGER, resource_group_id INTEGER, '
        'required_skill_id INTEGER, work_definition_operation_id INTEGER)')
    conn.execute('INSERT INTO resources (id, code, resource_kind, is_active) '
                 "VALUES (1, 'R1', 'machine', 1)")
    conn.execute('INSERT INTO resources (id, code, resource_kind, is_active) '
                 "VALUES (2, 'R2', 'machine', 1)")
    conn.execute('INSERT INTO work_order_operations VALUES (10, 1, NULL, 7, 100)')
    conn.execute('INSERT INTO operation_resource_requirements VALUES (1, 100, 7, 3)')
    conn.execute('INSERT INTO resource_capabilities (resource_id, skill_id, '
                 'level, valid_from, valid_to) '
                 "VALUES (1, 7, 2, '2026-01-01', '2026-12-31')")
    conn.execute('INSERT INTO resource_capabilities (resource_id, skill_id, '
                 'level, valid_from, valid_to) '
                 "VALUES (2, 7, 4, '2026-01-01', '2026-12-31')")
    return conn


def test_assignment_skill_min_level_warn_and_block():
    conn = _assign_conn()
    try:
        ok = validate_assignment(conn, 10, 2, '2026-12-18 09:00:00',
                                 '2026-12-18 10:00:00')
        assert ok['warnings'] == []
        assert ok['required_min_level'] == 3
        low = validate_assignment(conn, 10, 1, '2026-12-18 09:00:00',
                                  '2026-12-18 10:00:00')
        assert 'SKILL_BELOW_MIN_LEVEL' in low['warnings']
        with pytest.raises(ResourceMatchingError) as err:
            validate_assignment(conn, 10, 1, '2026-12-18 09:00:00',
                                '2026-12-18 10:00:00', skill_policy='block')
        assert err.value.code == 'SKILL_BELOW_MIN_LEVEL'
        # 过期技能 -> 未验证
        conn.execute("DELETE FROM resource_capabilities WHERE resource_id = 2")
        conn.execute('INSERT INTO resource_capabilities (resource_id, skill_id, '
                     'level, valid_from, valid_to) '
                     "VALUES (2, 7, 4, '2025-01-01', '2025-12-31')")
        missing = validate_assignment(conn, 10, 2, '2026-12-18 09:00:00',
                                      '2026-12-18 10:00:00')
        assert 'SKILL_NOT_VERIFIED' in missing['warnings']
        with pytest.raises(ResourceMatchingError) as err2:
            validate_assignment(conn, 10, 2, '2026-12-18 09:00:00',
                                '2026-12-18 10:00:00', skill_policy='block')
        assert err2.value.code == 'SKILL_NOT_VERIFIED'
    finally:
        conn.close()


def test_create_validated_assignment_blocks_and_inserts():
    conn = _assign_conn()
    try:
        with pytest.raises(ResourceMatchingError) as err:
            create_validated_assignment(
                conn, 10, 1, '2026-12-18 09:00:00',
                '2026-12-18 10:00:00')
        assert err.value.code == 'SKILL_BELOW_MIN_LEVEL'
        created = create_validated_assignment(
            conn, 10, 2, '2026-12-18 09:00:00', '2026-12-18 10:00:00')
        assert created['ok'] is True
        assert created['id']
        row = conn.execute(
            'SELECT work_order_operation_id, resource_id, status, source '
            'FROM resource_assignments WHERE id = ?', [created['id']]).fetchone()
        assert tuple(row) == (10, 2, 'planned', 'manual')
    finally:
        conn.close()


def test_assignment_equipment_calibration_and_life_block():
    conn = _assign_conn()
    try:
        conn.execute(
            "INSERT INTO equipment (id, equipment_no, asset_class, resource_id, "
            "calibration_due_at) VALUES (1, 'EQ1', 'TOOL', 2, '2026-12-01')")
        with pytest.raises(ResourceMatchingError) as err:
            validate_assignment(conn, 10, 2, '2026-12-18 09:00:00',
                                '2026-12-18 10:00:00')
        assert err.value.code == 'EQUIPMENT_CALIBRATION_OVERDUE'
        conn.execute("UPDATE equipment SET calibration_due_at = '2027-06-01', "
                     'life_limit = 10, life_used = 10 WHERE id = 1')
        with pytest.raises(ResourceMatchingError) as err2:
            validate_assignment(conn, 10, 2, '2026-12-18 09:00:00',
                                '2026-12-18 10:00:00')
        assert err2.value.code == 'EQUIPMENT_LIFE_EXCEEDED'
        # 关掉设备约束 -> 通过
        validate_assignment(conn, 10, 2, '2026-12-18 09:00:00',
                            '2026-12-18 10:00:00', enforce_equipment=False)
    finally:
        conn.close()


def test_assignment_availability_and_downtime():
    conn = _assign_conn()
    try:
        # 配置 2026-12-18 白班 08:00-17:00，但 10:00-11:00 不可用
        conn.execute('INSERT INTO calendars (id) VALUES (1)')
        conn.execute("INSERT INTO shifts (id, code, name, start_time, end_time, "
                     "is_active) VALUES (1, 'DAY', '白班', '08:00', '17:00', 1)")
        conn.execute('INSERT INTO calendar_shifts (id, calendar_id, shift_id) '
                     'VALUES (1, 1, 1)')
        conn.execute("UPDATE resources SET calendar_id = 1 WHERE id = 1")
        conn.execute(
            "INSERT INTO resource_availabilities (id, resource_id, "
            "availability_type, start_at, end_at) VALUES "
            "(1, 1, 'unavailable', '2026-12-18 10:00:00', "
            "'2026-12-18 11:00:00')")
        with pytest.raises(ResourceMatchingError) as err:
            validate_assignment(conn, 10, 1, '2026-12-18 09:00:00',
                                '2026-12-18 10:30:00')
        assert err.value.code == 'ASSIGNMENT_OUTSIDE_AVAILABILITY'
        # 完全在班次与可用窗口内 -> 通过
        validate_assignment(conn, 10, 1, '2026-12-18 08:00:00',
                            '2026-12-18 09:00:00')
        # 班次外（06:00-07:00）-> 阻断
        with pytest.raises(ResourceMatchingError) as outside:
            validate_assignment(conn, 10, 1, '2026-12-18 06:00:00',
                                '2026-12-18 07:00:00')
        assert outside.value.code == 'ASSIGNMENT_OUTSIDE_AVAILABILITY'
        # 无日历资源不限制
        validate_assignment(conn, 10, 2, '2026-12-18 01:00:00',
                            '2026-12-18 02:00:00')

        # 设备停机重叠阻断；边界相接不阻断
        conn.execute(
            "INSERT INTO equipment (id, equipment_no, asset_class, resource_id) "
            "VALUES (1, 'EQ1', 'TOOL', 2)")
        conn.execute(
            "INSERT INTO equipment_downtimes (id, equipment_id, start_at, end_at) "
            "VALUES (1, 1, '2026-12-18 08:30:00', '2026-12-18 09:30:00')")
        with pytest.raises(ResourceMatchingError) as down:
            validate_assignment(conn, 10, 2, '2026-12-18 09:00:00',
                                '2026-12-18 10:00:00')
        assert down.value.code == 'EQUIPMENT_DOWNTIME_CONFLICT'
        validate_assignment(conn, 10, 2, '2026-12-18 09:30:00',
                            '2026-12-18 10:30:00')
        # 开放停机区间也阻断
        conn.execute("UPDATE equipment_downtimes SET end_at = NULL WHERE id = 1")
        with pytest.raises(ResourceMatchingError):
            validate_assignment(conn, 10, 2, '2026-12-18 15:00:00',
                                '2026-12-18 16:00:00')
    finally:
        conn.close()
