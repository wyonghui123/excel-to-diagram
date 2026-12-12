# -*- coding: utf-8 -*-
"""读数冲销服务验收：M-1 ~ M-4（A15 §5 / SOT-E33）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_measurement_reverse.py

ALLOW_RAW_SQL: 夹具模块直接造 DML。
"""
import os
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.services.inventory_guard_service import InventoryError
from meta.services.production_reporting_service import (
    ProductionReportingService, derive_in_range)
from meta.services.work_execution_service import WorkExecutionService
from meta.tests.inventory_test_doubles import (
    BATCH_ID, LOCATION_ID, ORG_ID, UOM_ID)
from meta.tests.shared.work_execution_d_fixtures import (
    COMPONENT_ITEM_ID, DEF_OPERATION_ID, DEP_PRED_ID, OUTPUT_COPRODUCT_ID,
    OUTPUT_PRIMARY_ID, PROD_TASK_ID, WORK_OPERATION_ID, add_dependency_tasks,
    add_process_instruction, add_production_task, build_d_series_db,
    latest_measurement, measurement_count, measurement_row, new_ds, txn_count)

CONSUMED_BATCH_ID = BATCH_ID + COMPONENT_ITEM_ID


def _report(ds, token, lines, measurements=None):
    payload = {
        'client_token': token,
        'org_id': ORG_ID,
        'uom_id': UOM_ID,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
    }
    if measurements is not None:
        payload['measurements'] = measurements
    payload['lines'] = lines
    return ProductionReportingService(ds).report(PROD_TASK_ID, payload, 'tester')


def _seed_measurement(conn):
    """建生产任务事实 + 报工一条带读数的产出行，返回读数 id。"""
    add_production_task(conn)
    ds = new_ds(conn)
    ProductionReportingService(ds).create_production_task(
        PROD_TASK_ID, WORK_OPERATION_ID, actor='tester')
    _report(ds, 'seed-1', [
        {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
         'location_id': LOCATION_ID}],
        measurements=[{'measuring_point_id': 1, 'value_num': 25}])
    row = latest_measurement(conn, 'work_order_operation:%s' % WORK_OPERATION_ID)
    assert row is not None
    return row['id']


def test_m1_reverse_writes_reversal_row_and_flag_zero_txn():
    """M-1：冲销成功 → 新增反向行 + 原行 is_reversed=1；0 库存事务。"""
    conn = build_d_series_db()
    record_id = _seed_measurement(conn)
    before_txn = txn_count(conn)
    ds = new_ds(conn)

    result = WorkExecutionService(ds).reverse_measurement(
        PROD_TASK_ID, record_id, {'reason': '复测'}, 'tester')

    original = measurement_row(conn, record_id)
    assert original['is_reversed'] == 1
    reversal = measurement_row(conn, result['reversal_id'])
    assert reversal['reversal_of_id'] == record_id
    assert reversal['is_reversed'] == 0
    assert measurement_count(conn) == 2
    assert txn_count(conn) == before_txn
    assert result['inventory_transaction_ids'] == []
    event = conn.execute(
        "SELECT payload FROM task_events WHERE task_id = ? "
        "AND event_type = 'measurement_reversed'", [PROD_TASK_ID]).fetchone()
    assert event is not None
    assert '"record_id"' in event[0]


def test_m2_second_reverse_rejected_without_new_rows():
    """M-2：二次冲销 → 409 MEASUREMENT_ALREADY_REVERSED，行数不变。"""
    conn = build_d_series_db()
    record_id = _seed_measurement(conn)
    ds = new_ds(conn)
    service = WorkExecutionService(ds)
    service.reverse_measurement(PROD_TASK_ID, record_id, {}, 'tester')
    count = measurement_count(conn)
    with pytest.raises(InventoryError) as error:
        service.reverse_measurement(PROD_TASK_ID, record_id, {}, 'tester')
    assert error.value.code == 'MEASUREMENT_ALREADY_REVERSED'
    assert measurement_count(conn) == count


def test_m3_reversed_reading_not_in_range_nor_counted():
    """M-3：冲销后派生 in_range=None，且反向行不计入必填参数累计。"""
    conn = build_d_series_db()
    add_process_instruction(conn, code='TEMP', data_type='numeric',
                            min_value='20', max_value='30', is_required=1)
    add_production_task(conn)
    ds = new_ds(conn)
    service = ProductionReportingService(ds)
    service.create_production_task(PROD_TASK_ID, WORK_OPERATION_ID,
                                   actor='tester')
    _report(ds, 'm3-1', [
        {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
         'location_id': LOCATION_ID}],
        measurements=[{'parameter_code': 'TEMP', 'value_num': 25}])
    record_id = latest_measurement(
        conn, 'work_order_operation:%s' % WORK_OPERATION_ID)['id']
    assert service.in_range_of(record_id) is True

    WorkExecutionService(ds).reverse_measurement(
        PROD_TASK_ID, record_id, {'reason': '越界'}, 'tester')
    assert service.in_range_of(record_id) is None
    assert derive_in_range(25, '20', '30') is True

    # 冲销后同一工序再报工且不采集 → 必填参数缺失被阻断
    with pytest.raises(InventoryError) as error:
        _report(ds, 'm3-2', [
            {'output_line_id': OUTPUT_COPRODUCT_ID, 'qty_good': 1,
             'location_id': LOCATION_ID}])
    assert error.value.code == 'PRODUCTION_PARAMETER_REQUIRED'


def test_m4_cross_task_reverse_rejected():
    """M-4：跨任务冲销 → 409 MEASUREMENT_TASK_MISMATCH，行数不变。"""
    conn = build_d_series_db()
    record_id = _seed_measurement(conn)
    add_dependency_tasks(conn)
    count = measurement_count(conn)
    with pytest.raises(InventoryError) as error:
        WorkExecutionService(new_ds(conn)).reverse_measurement(
            DEP_PRED_ID, record_id, {}, 'tester')
    assert error.value.code == 'MEASUREMENT_TASK_MISMATCH'
    assert measurement_count(conn) == count


def _measurement_conflict(*args, **kwargs):
    """模拟 uk_mr_obs 冲突：同测点同观测时间重复采集。"""
    raise sqlite3.IntegrityError(
        'UNIQUE constraint failed: measurement_records.tenant_id, '
        'measurement_records.observed_at')


def test_p2_3_report_measurement_conflict_maps_to_duplicate(monkeypatch):
    """P2-3-b：报工路径重复采集 → MEASUREMENT_DUPLICATE（422，不静默覆盖）。"""
    conn = build_d_series_db()
    ds = new_ds(conn)
    monkeypatch.setattr(
        ProductionReportingService, '_report', _measurement_conflict)
    with pytest.raises(InventoryError) as error:
        _report(ds, 'dup-r1', [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
             'location_id': LOCATION_ID}])
    assert error.value.code == 'MEASUREMENT_DUPLICATE'
    assert error.value.details['constraint'] == 'uk_mr_obs'


def test_p2_3_report_replay_precedes_duplicate_check(monkeypatch):
    """P2-3-b：已过账 token 重放优先于重复采集判定，返回摘要而非 422。"""
    conn = build_d_series_db()
    _seed_measurement(conn)  # 已过账 token 'seed-1'
    ds = new_ds(conn)
    monkeypatch.setattr(
        ProductionReportingService, '_report', _measurement_conflict)
    replay = _report(ds, 'seed-1', [
        {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
         'location_id': LOCATION_ID}])
    assert replay['client_token'] == 'seed-1'
    assert measurement_count(conn) == 1

