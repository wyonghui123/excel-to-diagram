# -*- coding: utf-8 -*-
"""D 系列（P2 扩展域）验收测试：D1–D6。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_work_execution_d_series.py

用例：
  D5 资产作业 2 例 · D3 上门服务 2 例 · D4 采集/检验 3 例
  D1 生产任务 3 例 · D2 生产报工 4 例 · D6 任务依赖 2 例 · wo_pair 守卫 1 例
  B5 作业层事件广播 1 例
"""
import json
from pathlib import Path

import pytest
import yaml

from meta.core.asset_rule_codes import (
    PRODUCTION_CONSUMPTION_OVER_TOLERANCE, PRODUCTION_DISPOSITION_REQUIRED,
    PRODUCTION_MEASUREMENT_REQUIRED, PRODUCTION_OUTPUT_ALREADY_REPORTED,
    PRODUCTION_OVER_TOLERANCE, PRODUCTION_REWORK_BATCH_REQUIRED,
    PRODUCTION_SCRAP_REASON_REQUIRED, PRODUCTION_UNDER_TOLERANCE, RULES,
    WO_OP_SEQUENCE_VIOLATION)
from meta.core.asset_rule_params import (
    PARAM_PRODUCTION_OVER_TOLERANCE_PCT, PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT,
    PARAM_PRODUCTION_TOLERANCE_MODE, PARAM_PRODUCTION_UNDER_TOLERANCE_PCT)
from meta.services.asset_task_service import AssetTaskService
from meta.services.inventory_guard_service import InventoryError
from meta.services.production_reporting_service import (
    ProductionReportingService, derive_in_range)
from meta.services.operation_status_projection import operation_ids_for_row
from meta.services.task_dependency_service import TaskDependencyService
from meta.services.work_execution_service import (
    SERVICE_ORDER_TYPES, WorkExecutionService)
from meta.tests.inventory_test_doubles import (
    BATCH_ID, ITEM_ID, LOCATION_ID, ORG_ID, UOM_ID)
from meta.tests.shared.batch_allocation_fixtures import (
    enable_batch_allocation)
from meta.tests.shared.work_execution_fixtures import add_task_evidence_item
from meta.tests.shared.work_execution_d_fixtures import (
    ASSET_TASK_ID, COLLECT_TASK_ID, COMPONENT_ITEM_ID, DEF_OPERATION_ID,
    DEF_OPERATION_TWO_ID, OUTPUT_PRIMARY_ID, PROD_TASK_ID, SEQ_OPERATION_ID,
    SERVICE_TASK_ID, STORAGE_LOCATION_ID, WORK_OPERATION_ID,
    WORK_ORDER_ID, add_asset_task, add_collection_task, add_component_row,
    add_confirmed_move_task, add_dependency_tasks, add_inspection_task,
    add_process_instruction, add_production_task, add_rework_source_task,
    add_sequence_operation, add_service_task, add_service_work_order,
    add_storage_location,
    balance_rows, batch_policy_of_definition, build_d_series_db,
    clear_definition_base_qty, detach_definition_operation,
    equipment_state, latest_measurement, link_sequence, measurement_count,
    measurement_rows, new_ds, open_task_exception, operation_qty_confirmed,
    output_rows, production_header, reverse_measurement, rule_trace_rows,
    seed_output_row, seed_parameter, serial_txn_rows,
    SERVICE_OPERATION_1_ID, SERVICE_OPERATION_2_ID, SERVICE_WORK_ORDER_ID,
    set_flushing_principle, set_task_status, set_work_operation, task_deps,
    task_status,
    track_serials, txn_count, txn_rows)

CONSUMED_BATCH_ID = BATCH_ID + COMPONENT_ITEM_ID


def _service_confirm(ds, task_id, token, lines, **extra):
    payload = {'client_token': token, 'lines': lines}
    payload.update(extra)
    return WorkExecutionService(ds).confirm_task(task_id, payload, 'tester')


# ----------------------------------------------------------------------
# D5 资产作业
# ----------------------------------------------------------------------
def test_d5_asset_move_updates_equipment_without_inventory():
    """D5：资产移位只改 equipment.location_id，0 库存事务、0 warehouse_task。"""
    conn = build_d_series_db()
    add_asset_task(conn)
    result = AssetTaskService(new_ds(conn)).confirm(
        ASSET_TASK_ID, {'client_token': 'asset-1'}, 'tester')
    assert result['task_status'] == 'done'
    assert equipment_state(conn)['location_id'] == 9
    assert txn_count(conn) == 0
    assert conn.execute('SELECT COUNT(*) FROM warehouse_tasks').fetchone()[0] == 0


def test_d5_asset_missing_fact_rejected():
    """D5 负向：任务缺少 asset_tasks 事实行必须被拒。"""
    conn = build_d_series_db()
    pred, _succ = add_dependency_tasks(conn)
    with pytest.raises(InventoryError) as error:
        AssetTaskService(new_ds(conn)).confirm(pred, {'client_token': 'a-x'})
    assert error.value.code == 'ASSET_TASK_NOT_FOUND'


# ----------------------------------------------------------------------
# D3 上门服务
# ----------------------------------------------------------------------
def test_d3_service_visit_spare_issue_only():
    """D3：备件只写 ISSUE_TO_WO；不产生 MOVE、不建 warehouse_task。"""
    conn = build_d_series_db()
    add_service_task(conn)
    evidence = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')]
    result = _service_confirm(
        new_ds(conn), SERVICE_TASK_ID, 'svc-1',
        [{'seq': 1, 'item_id': COMPONENT_ITEM_ID, 'qty': 3,
          'location_id': LOCATION_ID, 'uom_id': UOM_ID,
          'batch_id': CONSUMED_BATCH_ID}], evidence=evidence)
    assert result['task_status'] == 'done'
    rows = txn_rows(conn)
    assert [row['code'] for row in rows] == ['ISSUE_TO_WO']
    assert rows[0]['direction'] == 'out' and rows[0]['qty'] == 3.0
    assert conn.execute('SELECT COUNT(*) FROM warehouse_tasks').fetchone()[0] == 0


def test_d3_service_visit_replay_idempotent():
    """D3：同一 client_token 重放不新增事务。"""
    conn = build_d_series_db()
    add_service_task(conn)
    evidence = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')]
    ds = new_ds(conn)
    lines = [{'seq': 1, 'item_id': COMPONENT_ITEM_ID, 'qty': 2,
              'location_id': LOCATION_ID, 'uom_id': UOM_ID,
              'batch_id': CONSUMED_BATCH_ID}]
    _service_confirm(ds, SERVICE_TASK_ID, 'svc-2', lines, evidence=evidence)
    _service_confirm(ds, SERVICE_TASK_ID, 'svc-2', lines, evidence=evidence)
    assert txn_count(conn) == 1


# ----------------------------------------------------------------------
# P2-4 服务工单回写与自动完成（S11-S13）
# ----------------------------------------------------------------------
def _op_status(conn, operation_id):
    return conn.execute(
        'SELECT status FROM work_order_operations WHERE id = ?',
        [operation_id]).fetchone()[0]


def _wo_status(conn, work_order_id=WORK_ORDER_ID):
    return conn.execute(
        'SELECT status FROM work_orders WHERE id = ?',
        [work_order_id]).fetchone()[0]


def _service_event_count(conn, work_order_id):
    return conn.execute(
        'SELECT COUNT(*) FROM service_events WHERE work_order_id = ?',
        [work_order_id]).fetchone()[0]


def test_p2_4_doc_ref_only_writes_operation_status():
    """P2-4：服务任务只带 doc_ref（无 line_refs）也回写工序状态且不动 qty。"""
    conn = build_d_series_db()
    add_service_work_order(conn, operation_statuses=('pending', 'pending'))
    add_service_task(conn, doc_ref_id=SERVICE_OPERATION_1_ID)
    evidence = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')]
    result = _service_confirm(new_ds(conn), SERVICE_TASK_ID, 'svc-docref', [],
                              evidence=evidence)
    assert result['task_status'] == 'done'
    assert _op_status(conn, SERVICE_OPERATION_1_ID) == 'completed'
    assert _op_status(conn, SERVICE_OPERATION_2_ID) == 'pending'
    assert operation_qty_confirmed(conn, SERVICE_OPERATION_1_ID) == 0.0


def test_p2_4_auto_resolve_on_by_default():
    """P2-4：服务族工单工序全终态 → 默认自动 resolve 一次。"""
    conn = build_d_series_db()
    add_service_work_order(conn)
    add_service_task(conn, doc_ref_id=SERVICE_OPERATION_1_ID)
    evidence = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')]
    _service_confirm(new_ds(conn), SERVICE_TASK_ID, 'svc-auto-on', [],
                     evidence=evidence)
    assert _op_status(conn, SERVICE_OPERATION_1_ID) == 'completed'
    assert _wo_status(conn, SERVICE_WORK_ORDER_ID) == 'Resolved'
    assert _service_event_count(conn, SERVICE_WORK_ORDER_ID) == 1


def test_p2_4_auto_resolve_disabled_by_parameter():
    """P2-4：work_order_auto_resolve=false 时不推进工单。"""
    conn = build_d_series_db()
    seed_parameter(conn, 'work_order_auto_resolve', False, 'bool')
    add_service_work_order(conn)
    add_service_task(conn, doc_ref_id=SERVICE_OPERATION_1_ID)
    evidence = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')]
    _service_confirm(new_ds(conn), SERVICE_TASK_ID, 'svc-auto-off', [],
                     evidence=evidence)
    assert _op_status(conn, SERVICE_OPERATION_1_ID) == 'completed'
    assert _wo_status(conn, SERVICE_WORK_ORDER_ID) == 'In Progress'
    assert _service_event_count(conn, SERVICE_WORK_ORDER_ID) == 0


def test_p2_4_auto_resolve_skips_non_service_order():
    """P2-4：非服务族工单工序全终态也不自动 resolve。"""
    conn = build_d_series_db()
    add_service_work_order(conn, order_type='production')
    add_service_task(conn, doc_ref_id=SERVICE_OPERATION_1_ID)
    evidence = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')]
    _service_confirm(new_ds(conn), SERVICE_TASK_ID, 'svc-auto-prod', [],
                     evidence=evidence)
    assert _wo_status(conn, SERVICE_WORK_ORDER_ID) == 'In Progress'
    assert _service_event_count(conn, SERVICE_WORK_ORDER_ID) == 0


def test_p2_4_auto_resolve_idempotent_when_resolved():
    """P2-4：工单已 Resolved 时重复确认不再推进（幂等）。"""
    conn = build_d_series_db()
    add_service_work_order(conn, status='Resolved',
                           operation_statuses=('pending', 'completed'))
    add_service_task(conn, doc_ref_id=SERVICE_OPERATION_1_ID)
    evidence = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')]
    _service_confirm(new_ds(conn), SERVICE_TASK_ID, 'svc-auto-done', [],
                     evidence=evidence)
    assert _wo_status(conn, SERVICE_WORK_ORDER_ID) == 'Resolved'
    assert _service_event_count(conn, SERVICE_WORK_ORDER_ID) == 0


def test_p2_4_operation_ids_union_and_dedupe():
    """P2-4：line_refs ∪ doc_ref（仅 work_order_operation）且去重。"""
    assert operation_ids_for_row({'line_refs': '[9721]'}) == [9721]
    assert operation_ids_for_row({
        'line_refs': '[]', 'doc_ref_type': 'work_order_operation',
        'doc_ref_id': 9721}) == [9721]
    assert operation_ids_for_row({
        'line_refs': '[9721]', 'doc_ref_type': 'work_order_operation',
        'doc_ref_id': 9721}) == [9721]
    assert operation_ids_for_row({
        'line_refs': '[9721]', 'doc_ref_type': 'equipment_installation',
        'doc_ref_id': 12}) == [9721]


def test_p2_4_service_order_types_match_schema():
    """P2-4 drift：SERVICE_ORDER_TYPES 四值均在 work_order.yaml 枚举内。"""
    schema_path = (Path(__file__).resolve().parents[2]
                   / 'schemas' / 'work_order.yaml')
    schema = yaml.safe_load(schema_path.read_text(encoding='utf-8'))
    field = next(item for item in schema['fields']
                 if item.get('id') == 'order_type')
    enum_values = {option['value'] for option in field['enum_values']}
    assert set(SERVICE_ORDER_TYPES) <= enum_values


# ----------------------------------------------------------------------
# D4 采集 / 检验
# ----------------------------------------------------------------------
def test_d4_data_collection_writes_measurement():
    """D4：采集结果写 measurement_records，回链 inspection_line。"""
    conn = build_d_series_db()
    add_collection_task(conn)
    result = _service_confirm(
        new_ds(conn), COLLECT_TASK_ID, 'col-1', [{'seq': 1, 'qty': 1}],
        measurements=[{'item_id': ITEM_ID, 'characteristic_id': 41,
                       'value_num': 12.5, 'uom_id': UOM_ID}])
    assert result['task_status'] == 'done'
    assert measurement_count(conn) == 1
    row = measurement_rows(conn)[0]
    assert row['subject_type'] == 'ITEM' and row['subject_id'] == ITEM_ID
    assert row['source'] == 'INSPECTION'
    assert row['source_ref'] == 'inspection_line:9801'
    assert row['value_num'] == 12.5
    assert txn_count(conn) == 0


def test_d4_data_collection_requires_measurement():
    """D4 负向：数据采集无读数必须被拒（强制采集）。"""
    conn = build_d_series_db()
    add_collection_task(conn)
    with pytest.raises(InventoryError) as error:
        _service_confirm(new_ds(conn), COLLECT_TASK_ID, 'col-2',
                         [{'seq': 1, 'qty': 1}])
    assert error.value.code == 'TASK_MEASUREMENT_REQUIRED'


def test_d4_inspection_status_pair_unchanged():
    """D4 回归：检验改库存状态仍写 STS_OUT / STS_IN 对。

    AC-07：余额按 stock_status 投影——源状态减、目标状态增、总量不变。
    """
    conn = build_d_series_db()
    add_inspection_task(conn)
    before = balance_rows(conn)
    assert len(before) == 1
    assert before[0]['stock_status'] == 'unrestricted'
    assert before[0]['qty_on_hand'] == pytest.approx(1000.0)

    result = _service_confirm(
        new_ds(conn), 't-insp-0001', 'insp-1',
        [{'seq': 1, 'item_id': ITEM_ID, 'qty': 5,
          'location_id': LOCATION_ID, 'uom_id': UOM_ID, 'batch_id': BATCH_ID}],
        from_stock_status='unrestricted', to_stock_status='blocked')
    assert result['task_status'] == 'done'
    assert [row['code'] for row in txn_rows(conn)] == ['STS_OUT', 'STS_IN']

    after = {row['stock_status']: row['qty_on_hand']
             for row in balance_rows(conn)}
    assert after['unrestricted'] == pytest.approx(995.0)
    assert after['blocked'] == pytest.approx(5.0)
    assert sum(after.values()) == pytest.approx(1000.0)


def test_confirm_publishes_execution_events():
    """B5：确认后广播任务状态变更 + 异常创建（change_events 旁路）。"""
    conn = build_d_series_db()
    add_inspection_task(conn)
    result = _service_confirm(
        new_ds(conn), 't-insp-0001', 'insp-evt',
        [{'seq': 1, 'item_id': ITEM_ID, 'qty': 5,
          'location_id': LOCATION_ID, 'uom_id': UOM_ID, 'batch_id': BATCH_ID}],
        from_stock_status='unrestricted', to_stock_status='blocked',
        exception={'type': 'qty_mismatch', 'resolution': 'manual_review'})
    assert result['task_status'] == 'blocked'
    assert len(result['exception_ids']) == 1

    rows = conn.execute(
        'SELECT object_type, event_type, payload FROM change_events '
        'ORDER BY id').fetchall()
    assert [(row[0], row[1]) for row in rows] == [
        ('task', 'state_changed'), ('task_exception', 'created')]
    task_payload = json.loads(rows[0][2])
    assert task_payload['previous_status'] == 'ready'
    assert task_payload['status'] == 'blocked'
    assert json.loads(rows[1][2])['exception_id'] == result['exception_ids'][0]


# ----------------------------------------------------------------------
# D1 生产任务
# ----------------------------------------------------------------------
def test_d1_create_snapshots_batch_policy():
    """D1：创建任务时快照 work_definition.batch_policy。"""
    conn = build_d_series_db(batch_policy='same_number_as_primary')
    add_production_task(conn)
    header = ProductionReportingService(new_ds(conn)).create_production_task(
        PROD_TASK_ID, WORK_OPERATION_ID, actor='tester')
    assert batch_policy_of_definition(conn) == 'same_number_as_primary'
    assert header['batch_policy'] == 'same_number_as_primary'


def test_d1_receipt_links_output_line_and_projects_qty():
    """D1：RCV_WO 回链 output 行（G6）；三量与工序投影可重算。"""
    conn = build_d_series_db()
    add_production_task(conn)
    ds = new_ds(conn)
    service = ProductionReportingService(ds)
    service.create_production_task(PROD_TASK_ID, WORK_OPERATION_ID,
                                   actor='tester')
    service.report(PROD_TASK_ID, {
        'client_token': 'prod-1', 'org_id': ORG_ID, 'uom_id': UOM_ID,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                   'location_id': LOCATION_ID}]}, 'tester')

    receipts = [row for row in txn_rows(conn) if row['code'] == 'RCV_WO']
    assert len(receipts) == 1
    assert receipts[0]['source_doc_type'] == 'production_task_output'
    assert receipts[0]['source_line_id'] == OUTPUT_PRIMARY_ID
    detail = output_rows(conn)[0]
    assert receipts[0]['source_doc_id'] != OUTPUT_PRIMARY_ID
    # 三量 = 明细合计（零漂移）
    header = production_header(conn)
    assert header['qty_good'] == detail['qty_good'] == 10.0
    # 工序 qty_confirmed = 生产任务合格量合计（SOT-E9 投影）
    assert operation_qty_confirmed(conn) == 10.0
    # XD-6：任务进入 in_progress，工序状态投影由唯一写入口 recompute 更新
    operation_status = conn.execute(
        'SELECT status FROM work_order_operations WHERE id = ?',
        [WORK_OPERATION_ID]).fetchone()[0]
    assert operation_status == 'running'


def test_d1_no_work_center_column():
    """D1：全表无 work_center_id，工作中心用 resource_group_id。"""
    conn = build_d_series_db()
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(production_tasks)')]
    assert 'work_center_id' not in columns
    assert 'resource_group_id' in columns


# ----------------------------------------------------------------------
# D2 生产报工
# ----------------------------------------------------------------------
def _production_report(conn, payload, token='prod-x', inspection_id=None):
    ds = new_ds(conn)
    service = ProductionReportingService(ds)
    service.create_production_task(PROD_TASK_ID, WORK_OPERATION_ID,
                                   inspection_id=inspection_id, actor='tester')
    payload = dict(payload)
    payload.setdefault('client_token', token)
    payload.setdefault('org_id', ORG_ID)
    payload.setdefault('uom_id', UOM_ID)
    return service.report(PROD_TASK_ID, payload, 'tester')


def test_d2_scrap_requires_reason():
    """D2：报废量 > 0 必须有报废原因码。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
             'qty_scrapped': 1, 'location_id': LOCATION_ID}]})
    assert error.value.code == 'PRODUCTION_SCRAP_REASON_REQUIRED'


def test_d2_rework_requires_batch_and_posts():
    """D2：返工必须给目标批并产生事务（G2）。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {
            'disposition': 'rework',
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                       'qty_rejected': 2, 'location_id': LOCATION_ID}]})
    assert error.value.code == 'PRODUCTION_REWORK_BATCH_REQUIRED'

    conn = build_d_series_db()
    add_production_task(conn)
    _production_report(conn, {
        'disposition': 'rework',
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                   'qty_rejected': 2, 'to_batch_no': 'RW-1',
                   'location_id': LOCATION_ID}]})
    receipts = [row for row in txn_rows(conn) if row['code'] == 'RCV_WO']
    assert len(receipts) == 1 and receipts[0]['qty'] == 2.0
    assert receipts[0]['batch_id'] is not None


def test_d2_pull_backflush_only_for_pull():
    """D2：pull 报工自动倒冲 ISSUE_TO_WO；push 不产生独立领料。"""
    conn = build_d_series_db()
    add_production_task(conn)
    _production_report(conn, {
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                   'location_id': LOCATION_ID}]})
    issues = [row for row in txn_rows(conn) if row['code'] == 'ISSUE_TO_WO']
    assert len(issues) == 1
    assert issues[0]['qty'] == 20.0  # qty_per=2 × 10
    pushes = [row for row in txn_rows(conn)
              if row['code'] == 'ISSUE_TO_WO' and row['source_doc_type']
              != 'production_task']
    assert pushes == []


def test_d2_backflush_requires_line_side_location():
    """Gap-10：倒冲库位必须是线边/暂存库位，普通存储库位被拒。"""
    conn = build_d_series_db()
    add_storage_location(conn)
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {
            'line_side_location_id': STORAGE_LOCATION_ID,
            'consumed_batch_id': CONSUMED_BATCH_ID,
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                       'location_id': LOCATION_ID}]})
    assert error.value.code == 'PRODUCTION_LINE_SIDE_INVALID'
    issues = [row for row in txn_rows(conn) if row['code'] == 'ISSUE_TO_WO']
    assert issues == []


def test_d2_backflush_selects_batch_when_missing():
    """P3-3：倒冲未给 consumed_batch_id 时按策略选批写 ISSUE_TO_WO。"""
    conn = build_d_series_db()
    add_production_task(conn)
    enable_batch_allocation(conn, {COMPONENT_ITEM_ID: 'ITEM901'})
    _production_report(conn, {
        'line_side_location_id': LOCATION_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                   'location_id': LOCATION_ID}]})
    issues = [row for row in txn_rows(conn) if row['code'] == 'ISSUE_TO_WO']
    assert len(issues) == 1
    assert issues[0]['batch_id'] == CONSUMED_BATCH_ID


# ----------------------------------------------------------------------
# D2 / §11.1 倒冲原则 flushing_principle
# ----------------------------------------------------------------------
def _backflush_payload():
    return {'line_side_location_id': LOCATION_ID,
            'consumed_batch_id': CONSUMED_BATCH_ID,
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                       'location_id': LOCATION_ID}]}


@pytest.mark.parametrize('principle', [None, 'start', 'finish'])
def test_d2_flushing_principle_auto_posts(principle):
    """FL-2：空值/start/finish 均在报工时自动倒冲（qty_per=2 × 10）。"""
    conn = build_d_series_db()
    add_production_task(conn)
    set_flushing_principle(conn, principle)
    _production_report(conn, _backflush_payload())
    issues = [row for row in txn_rows(conn) if row['code'] == 'ISSUE_TO_WO']
    assert len(issues) == 1 and issues[0]['qty'] == 20.0


def test_d2_flushing_principle_manual_skips():
    """FL-1：manual 不随报工过账，只产成品入库。"""
    conn = build_d_series_db()
    add_production_task(conn)
    set_flushing_principle(conn, 'manual')
    _production_report(conn, _backflush_payload())
    codes = [row['code'] for row in txn_rows(conn)]
    assert 'ISSUE_TO_WO' not in codes
    assert codes.count('RCV_WO') == 1


def test_d2_flushing_available_requires_confirmed_move():
    """FL-3：available_at_location 且线边无已确认移入 → 拒绝且不落账。"""
    conn = build_d_series_db()
    add_production_task(conn)
    set_flushing_principle(conn, 'available_at_location')
    with pytest.raises(InventoryError) as error:
        _production_report(conn, _backflush_payload())
    assert error.value.code == 'PRODUCTION_FLUSH_NOT_AVAILABLE'
    assert txn_count(conn) == 0


def test_d2_flushing_available_uses_confirmed_qty():
    """FL-4：线边已确认移入足量时按计划量倒冲。"""
    conn = build_d_series_db()
    add_production_task(conn)
    set_flushing_principle(conn, 'available_at_location')
    add_confirmed_move_task(conn, qty=50)
    _production_report(conn, _backflush_payload())
    issues = [row for row in txn_rows(conn) if row['code'] == 'ISSUE_TO_WO']
    assert len(issues) == 1 and issues[0]['qty'] == 20.0


def test_d2_flushing_available_rejects_short_qty():
    """FL-5：线边已确认移入不足 → 拒绝并给出 required/available。"""
    conn = build_d_series_db()
    add_production_task(conn)
    set_flushing_principle(conn, 'available_at_location')
    add_confirmed_move_task(conn, qty=15)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, _backflush_payload())
    assert error.value.code == 'PRODUCTION_FLUSH_QTY_MISMATCH'
    assert error.value.details['required'] == 20.0
    assert error.value.details['available'] == 15.0
    assert txn_count(conn) == 0


def test_d2_rework_and_good_same_line_both_post():
    """D2 / SOT-E27：同一产出行同时报合格与返工，两笔事务不得互相去重。"""
    conn = build_d_series_db()
    add_production_task(conn)
    _production_report(conn, {
        'disposition': 'rework',
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 2,
                   'qty_rejected': 1, 'to_batch_no': 'RW-2',
                   'location_id': LOCATION_ID}]})
    receipts = [row for row in txn_rows(conn) if row['code'] == 'RCV_WO']
    assert len(receipts) == 2
    assert sorted(row['qty'] for row in receipts) == [1.0, 2.0]


def test_d2_duplicate_output_line_rejected():
    """D2：同一产出行重复报工必须给领域错误，不能落裸 SQL 唯一约束异常。"""
    conn = build_d_series_db()
    add_production_task(conn)
    ds = new_ds(conn)
    service = ProductionReportingService(ds)
    service.create_production_task(PROD_TASK_ID, WORK_OPERATION_ID,
                                   actor='tester')
    service.report(PROD_TASK_ID, {
        'client_token': 'prod-dup-1', 'org_id': ORG_ID, 'uom_id': UOM_ID,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
                   'location_id': LOCATION_ID}]}, 'tester')
    with pytest.raises(InventoryError) as error:
        service.report(PROD_TASK_ID, {
            'client_token': 'prod-dup-2', 'org_id': ORG_ID, 'uom_id': UOM_ID,
            'line_side_location_id': LOCATION_ID,
            'consumed_batch_id': CONSUMED_BATCH_ID,
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
                       'location_id': LOCATION_ID}]}, 'tester')
    assert error.value.code == 'PRODUCTION_OUTPUT_ALREADY_REPORTED'
    assert txn_count(conn) == 2  # RCV + 倒冲，仅第一笔


def test_d2_complete_blocked_by_open_exception():
    """D2 / EX-12：存在未处置异常时不得完成任务，且整笔回滚。"""
    conn = build_d_series_db()
    add_production_task(conn)
    open_task_exception(conn, PROD_TASK_ID)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {
            'complete': True,
            'line_side_location_id': LOCATION_ID,
            'consumed_batch_id': CONSUMED_BATCH_ID,
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
                       'location_id': LOCATION_ID}]})
    assert error.value.code == 'TASK_EXCEPTION_OPEN'
    assert txn_count(conn) == 0


def test_d2_reverse_to_ready_no_posting_and_cannot_complete():
    """D2：转回可用只回 WIP、不过账；且与“完成”互斥。"""
    conn = build_d_series_db()
    add_production_task(conn)
    _production_report(conn, {
        'disposition': 'reverse_to_ready',
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                   'qty_rejected': 2}]})
    assert txn_count(conn) == 0
    assert output_rows(conn)[0]['qty_rejected'] == 2.0

    conn2 = build_d_series_db()
    add_production_task(conn2)
    with pytest.raises(InventoryError) as error:
        _production_report(conn2, {
            'complete': True, 'disposition': 'reverse_to_ready',
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                       'qty_rejected': 1}]})
    assert error.value.code == 'PRODUCTION_REVERSE_TO_READY_CANNOT_COMPLETE'


def test_d2_measurement_required_when_inspection_bound():
    """D2 / SOT-E10：检验绑定工序强制采集，读数落 measurement_records。"""
    conn = build_d_series_db()
    add_production_task(conn)
    ds = new_ds(conn)
    service = ProductionReportingService(ds)
    service.create_production_task(PROD_TASK_ID, WORK_OPERATION_ID,
                                   inspection_id=9901, actor='tester')
    base = {
        'org_id': ORG_ID, 'uom_id': UOM_ID,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
                   'location_id': LOCATION_ID}]}
    with pytest.raises(InventoryError) as error:
        service.report(PROD_TASK_ID, dict(base, client_token='pm-1'), 'tester')
    assert error.value.code == 'PRODUCTION_MEASUREMENT_REQUIRED'
    assert measurement_count(conn) == 0

    service.report(PROD_TASK_ID, dict(
        base, client_token='pm-2',
        measurements=[{'characteristic_id': 41, 'value_num': 22.5,
                       'uom_id': UOM_ID}]), 'tester')
    assert measurement_count(conn) == 1
    row = measurement_rows(conn)[0]
    assert row['subject_type'] == 'WORK_ORDER'
    assert row['subject_id'] == WORK_ORDER_ID
    assert row['source'] == 'WORK_ORDER'
    assert row['source_ref'] == 'work_order_operation:%s' % WORK_OPERATION_ID


def test_d2_disposition_required_for_rejected_qty():
    """D2 / Opcenter 口径：有返工/拒收量必须先给处置方式。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
             'qty_rejected': 1, 'location_id': LOCATION_ID}]})
    assert error.value.code == 'PRODUCTION_DISPOSITION_REQUIRED'


def test_d2_rework_task_links_source():
    """D2 / R9：返工任务回链原任务（SAP CO07 口径），源必须有返工量。"""
    conn = build_d_series_db()
    add_production_task(conn)
    _production_report(conn, {
        'disposition': 'rework',
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                   'qty_rejected': 2, 'to_batch_no': 'RW-9',
                   'location_id': LOCATION_ID}]})

    add_production_task(conn, task_id='t-prod-0002')
    ds = new_ds(conn)
    rework = ProductionReportingService(ds).create_production_task(
        't-prod-0002', WORK_OPERATION_ID, source_task_id=PROD_TASK_ID,
        actor='tester')
    assert rework['source_task_id'] == PROD_TASK_ID

    add_production_task(conn, task_id='t-prod-0003')
    ProductionReportingService(new_ds(conn)).create_production_task(
        't-prod-0003', WORK_OPERATION_ID, actor='tester')
    add_production_task(conn, task_id='t-prod-0004')
    with pytest.raises(InventoryError) as error:
        ProductionReportingService(new_ds(conn)).create_production_task(
            't-prod-0004', WORK_OPERATION_ID, source_task_id='t-prod-0003',
            actor='tester')
    assert error.value.code == 'PRODUCTION_REWORK_SOURCE_INVALID'


def test_d2_serial_count_must_match_good_qty():
    """D2 / G3：序列号条数必须等于合格量；相等则写 serial_transactions。"""
    conn = build_d_series_db()
    add_production_task(conn)
    track_serials(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 2,
             'location_id': LOCATION_ID, 'serials': ['SN-D-1']}]})
    assert error.value.code == 'PRODUCTION_SERIAL_COUNT_MISMATCH'

    conn = build_d_series_db()
    add_production_task(conn)
    track_serials(conn)
    _production_report(conn, {
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 2,
             'location_id': LOCATION_ID, 'serials': ['SN-D-1', 'SN-D-2']}]})
    serials = serial_txn_rows(conn)
    assert len(serials) == 2
    assert {row['txn_type'] for row in serials} == {'receive'}
    assert {row['doc_type'] for row in serials} == {'production_task_output'}
    receipt = [row for row in txn_rows(conn) if row['code'] == 'RCV_WO'][0]
    assert {row['inventory_transaction_id'] for row in serials} == {receipt['id']}


# ----------------------------------------------------------------------
# P1-1 报工规则码入册与留痕
# ----------------------------------------------------------------------
def _assert_block_traced(error, conn, code):
    """block 判定：details 四元组齐备 + rule_traces 恰好 1 条。"""
    details = error.value.details
    assert details['rule'] == code
    assert details['object_type'] == 'production_task'
    assert details['object_id'] == PROD_TASK_ID
    traces = rule_trace_rows(conn)
    assert len(traces) == 1
    trace = traces[0]
    assert trace['violation_code'] == code
    assert trace['rule_key'] == RULES[code]['rule_key']
    assert trace['decision'] == 'block'
    assert trace['object_type'] == 'production_task'
    assert trace['trace_id'] == details['trace_id']


def test_p1_scrap_reason_blocked_and_traced():
    """P1-1：报废原因缺失 → 入册错误码 + 轨迹留痕。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
             'qty_scrapped': 1, 'location_id': LOCATION_ID}]})
    assert error.value.code == PRODUCTION_SCRAP_REASON_REQUIRED
    _assert_block_traced(error, conn, PRODUCTION_SCRAP_REASON_REQUIRED)


def test_p1_disposition_blocked_and_traced():
    """P1-1：有拒收量未给处置 → 入册错误码 + 轨迹留痕。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
             'qty_rejected': 1, 'location_id': LOCATION_ID}]})
    assert error.value.code == PRODUCTION_DISPOSITION_REQUIRED
    _assert_block_traced(error, conn, PRODUCTION_DISPOSITION_REQUIRED)


def test_p1_rework_batch_blocked_and_traced():
    """P1-1：返工未给目标批 → 入册错误码 + 轨迹留痕。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {
            'disposition': 'rework',
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                       'qty_rejected': 1, 'location_id': LOCATION_ID}]})
    assert error.value.code == PRODUCTION_REWORK_BATCH_REQUIRED
    _assert_block_traced(error, conn, PRODUCTION_REWORK_BATCH_REQUIRED)


def test_p1_duplicate_output_blocked_and_traced():
    """P1-1：同一产出行重复报工 → 入册错误码 + 轨迹留痕。"""
    conn = build_d_series_db()
    add_production_task(conn)
    seed_output_row(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
             'location_id': LOCATION_ID}]})
    assert error.value.code == PRODUCTION_OUTPUT_ALREADY_REPORTED
    _assert_block_traced(error, conn, PRODUCTION_OUTPUT_ALREADY_REPORTED)


def test_p1_measurement_blocked_and_traced():
    """P1-1：检验绑定工序缺读数 → 入册错误码 + 轨迹留痕。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
             'location_id': LOCATION_ID}]}, inspection_id=9901)
    assert error.value.code == PRODUCTION_MEASUREMENT_REQUIRED
    _assert_block_traced(error, conn, PRODUCTION_MEASUREMENT_REQUIRED)


def test_p1_successful_report_writes_no_trace():
    """P1-1：正常报工（转回可用，不过账）不落规则轨迹。"""
    conn = build_d_series_db()
    add_production_task(conn)
    _production_report(conn, {
        'disposition': 'reverse_to_ready',
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 0,
                   'qty_rejected': 1}]})
    assert rule_trace_rows(conn) == []


# ----------------------------------------------------------------------
# P1-2 产出超/欠产容差
# ----------------------------------------------------------------------
def test_p1_over_tolerance_off_passes():
    """P1-2：容差模式默认 off，超产不判定、不留痕。"""
    conn = build_d_series_db()
    add_production_task(conn)
    _production_report(conn, {
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 150,
                   'location_id': LOCATION_ID}]})
    assert rule_trace_rows(conn) == []


def test_p1_over_tolerance_warn_traces_override():
    """P1-2：warn 档超产放行，落 override 轨迹。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_TOLERANCE_MODE, 'warn')
    seed_parameter(conn, PARAM_PRODUCTION_OVER_TOLERANCE_PCT, 10, 'decimal')
    add_production_task(conn)
    _production_report(conn, {
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 120,
                   'location_id': LOCATION_ID}]})
    traces = rule_trace_rows(conn)
    assert len(traces) == 1
    assert traces[0]['violation_code'] == PRODUCTION_OVER_TOLERANCE
    assert traces[0]['decision'] == 'override'
    assert traces[0]['rule_key'] == RULES[PRODUCTION_OVER_TOLERANCE]['rule_key']


def test_p1_over_tolerance_block_rolls_back():
    """P1-2：block 档超产直接拒绝报工，产出事实行随事务回滚。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_TOLERANCE_MODE, 'block')
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {'lines': [
            {'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 101,
             'location_id': LOCATION_ID}]})
    assert error.value.code == PRODUCTION_OVER_TOLERANCE
    assert output_rows(conn) == []
    _assert_block_traced(error, conn, PRODUCTION_OVER_TOLERANCE)


def test_p1_under_tolerance_warn_on_complete():
    """P1-2：warn 档终报欠产放行，落 override 轨迹。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_TOLERANCE_MODE, 'warn')
    seed_parameter(conn, PARAM_PRODUCTION_UNDER_TOLERANCE_PCT, 10, 'decimal')
    add_production_task(conn)
    _production_report(conn, {
        'complete': True,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 80,
                   'location_id': LOCATION_ID}]})
    traces = rule_trace_rows(conn)
    assert len(traces) == 1
    assert traces[0]['violation_code'] == PRODUCTION_UNDER_TOLERANCE
    assert traces[0]['decision'] == 'override'


def test_p1_under_tolerance_block():
    """P1-2：block 档终报欠产直接拒绝报工。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_TOLERANCE_MODE, 'block')
    seed_parameter(conn, PARAM_PRODUCTION_UNDER_TOLERANCE_PCT, 10, 'decimal')
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {
            'complete': True,
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 80,
                       'location_id': LOCATION_ID}]})
    assert error.value.code == PRODUCTION_UNDER_TOLERANCE
    _assert_block_traced(error, conn, PRODUCTION_UNDER_TOLERANCE)


def test_p1_tolerance_skipped_without_expected_qty():
    """P1-2：应产出基准量缺失（产出行定额为空）时跳过容差判定。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_TOLERANCE_MODE, 'block')
    add_production_task(conn)
    clear_definition_base_qty(conn)
    _production_report(conn, {
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 150,
                   'location_id': LOCATION_ID}]})
    assert rule_trace_rows(conn) == []


# ----------------------------------------------------------------------
# P1-3 工序顺序守卫
# ----------------------------------------------------------------------
def _sequence_guard_service(conn):
    return ProductionReportingService(new_ds(conn))


def test_p1_sequence_guard_blocks_pending_predecessor():
    """P1-3：前序工序未完成 → 建任务被拒并留 block 轨迹。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT, 'true', 'bool')
    set_work_operation(conn, status='pending', count_point=1)
    add_sequence_operation(conn)
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _sequence_guard_service(conn).create_production_task(
            PROD_TASK_ID, SEQ_OPERATION_ID)
    assert error.value.code == WO_OP_SEQUENCE_VIOLATION
    assert error.value.details['blocking_operation_seq'] == [1]
    traces = rule_trace_rows(conn)
    assert len(traces) == 1
    assert traces[0]['violation_code'] == WO_OP_SEQUENCE_VIOLATION
    assert traces[0]['decision'] == 'block'


def test_p1_sequence_guard_allows_completed_predecessor():
    """P1-3：前序已完成 → 正常建任务。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT, 'true', 'bool')
    set_work_operation(conn, status='completed', count_point=1)
    add_sequence_operation(conn)
    add_production_task(conn)
    result = _sequence_guard_service(conn).create_production_task(
        PROD_TASK_ID, SEQ_OPERATION_ID)
    assert result['task_id'] == PROD_TASK_ID
    assert rule_trace_rows(conn) == []


def test_p1_sequence_guard_skips_outside_processing():
    """P1-3：外协工序不参与前后顺序约束。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT, 'true', 'bool')
    set_work_operation(conn, status='pending', count_point=1)
    add_sequence_operation(conn, is_outside_processing=1)
    add_production_task(conn)
    result = _sequence_guard_service(conn).create_production_task(
        PROD_TASK_ID, SEQ_OPERATION_ID)
    assert result['task_id'] == PROD_TASK_ID


def test_p1_sequence_guard_parallel_exempt():
    """P1-3：同一并行序列的分支互不阻塞。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT, 'true', 'bool')
    set_work_operation(conn, status='pending', count_point=1)
    add_sequence_operation(conn)
    link_sequence(conn, [DEF_OPERATION_ID, DEF_OPERATION_TWO_ID])
    add_production_task(conn)
    result = _sequence_guard_service(conn).create_production_task(
        PROD_TASK_ID, SEQ_OPERATION_ID)
    assert result['task_id'] == PROD_TASK_ID


def test_p1_sequence_guard_rework_exempt():
    """P1-3：返工任务不受前序未完成约束。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT, 'true', 'bool')
    set_work_operation(conn, status='pending', count_point=1)
    add_sequence_operation(conn)
    source = add_rework_source_task(conn)
    add_production_task(conn)
    result = _sequence_guard_service(conn).create_production_task(
        PROD_TASK_ID, SEQ_OPERATION_ID, source_task_id=source)
    assert result['source_task_id'] == source


# ----------------------------------------------------------------------
# P1-4 倒冲超耗容差
# ----------------------------------------------------------------------
def test_p1_consumption_over_tolerance_warn_traces():
    """P1-4：warn 档倒冲超耗放行并留 override 轨迹。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_TOLERANCE_MODE, 'warn')
    add_component_row(conn, qty_required=2.0, qty_consumed=1.0)
    add_production_task(conn)
    _production_report(conn, {
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                   'location_id': LOCATION_ID}]})
    traces = rule_trace_rows(conn)
    assert len(traces) == 1
    assert traces[0]['violation_code'] == PRODUCTION_CONSUMPTION_OVER_TOLERANCE
    assert traces[0]['decision'] == 'override'
    issues = [row for row in txn_rows(conn) if row['code'] == 'ISSUE_TO_WO']
    assert len(issues) == 1  # warn 放行，倒冲仍过账


def test_p1_consumption_over_tolerance_block():
    """P1-4：block 档倒冲超耗拒绝报工，事务与倒冲全部回滚。"""
    conn = build_d_series_db()
    seed_parameter(conn, PARAM_PRODUCTION_TOLERANCE_MODE, 'block')
    add_component_row(conn, qty_required=2.0, qty_consumed=1.0)
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _production_report(conn, {
            'line_side_location_id': LOCATION_ID,
            'consumed_batch_id': CONSUMED_BATCH_ID,
            'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                       'location_id': LOCATION_ID}]})
    assert error.value.code == PRODUCTION_CONSUMPTION_OVER_TOLERANCE
    assert [row for row in txn_rows(conn)
            if row['code'] == 'ISSUE_TO_WO'] == []
    assert output_rows(conn) == []
    _assert_block_traced(error, conn, PRODUCTION_CONSUMPTION_OVER_TOLERANCE)


# ----------------------------------------------------------------------
# D6 任务依赖
# ----------------------------------------------------------------------
def test_d6_materialize_fs_and_gate():
    """D6：FS 物化到 tasks.deps，前置未完成不可开始。"""
    conn = build_d_series_db()
    pred, succ = add_dependency_tasks(conn)
    service = TaskDependencyService(new_ds(conn))
    service.add(pred, succ)
    deps = service.materialize_deps(succ)
    assert deps == [{'task_id': pred, 'when': 'done'}]
    assert task_deps(conn) == deps
    assert service.can_start(succ) is False
    set_task_status(conn, pred, 'done')
    assert service.can_start(succ) is True


def test_d6_cycle_rejected_and_no_sequence_no():
    """D6：环路被拒；warehouse_tasks 不新增 sequence_no（W-03）。"""
    conn = build_d_series_db()
    pred, succ = add_dependency_tasks(conn)
    service = TaskDependencyService(new_ds(conn))
    service.add(pred, succ)
    with pytest.raises(InventoryError) as error:
        service.add(succ, pred)
    assert error.value.code == 'TASK_DEPENDENCY_CYCLE'
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(warehouse_tasks)')]
    assert 'sequence_no' not in columns


# ----------------------------------------------------------------------
# D2 守卫
# ----------------------------------------------------------------------
def test_d2_wo_pair_task_must_use_reporting_service():
    """D2：生产工序任务不得走通用确认（防止静默绕过报工）。"""
    conn = build_d_series_db()
    add_production_task(conn)
    with pytest.raises(InventoryError) as error:
        _service_confirm(new_ds(conn), PROD_TASK_ID, 'prod-guard',
                         [{'seq': 1, 'qty': 1}])
    assert error.value.code == 'TASK_USE_PRODUCTION_REPORTING'


# ----------------------------------------------------------------------
# §9 工艺参数采集（PP-1 ~ PP-6，SOT-E29~E31）
# ----------------------------------------------------------------------
def _pp_payload(**extra):
    payload = {
        'org_id': ORG_ID, 'uom_id': UOM_ID,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 1,
                   'location_id': LOCATION_ID}],
    }
    payload.update(extra)
    return payload


def test_pp1_collect_parameter_snapshots_spec():
    """PP-1：采集工艺参数写回链 process_instruction_id + spec_min/max 快照。"""
    conn = build_d_series_db()
    add_production_task(conn)
    instruction_id = add_process_instruction(
        conn, code='TEMP', min_value='20', max_value='30')
    _production_report(conn, _pp_payload(measurements=[
        {'parameter_code': 'TEMP', 'value_num': 22.5}]))
    row = latest_measurement(
        conn, 'work_order_operation:%s' % WORK_OPERATION_ID)
    assert row['process_instruction_id'] == instruction_id
    assert row['spec_min_value'] == '20'
    assert row['spec_max_value'] == '30'
    assert row['subject_type'] == 'WORK_ORDER'
    assert row['source'] == 'WORK_ORDER'
    assert row['value_num'] == 22.5


def test_pp2_in_range_derived_at_read_time():
    """PP-2 / SOT-E31：in_range 读时派生，不落表。"""
    assert derive_in_range(25, '20', '30') is True
    assert derive_in_range(31, '20', '30') is False
    assert derive_in_range(19, '20', '30') is False
    assert derive_in_range(25, None, None) is None
    assert derive_in_range(None, '20', '30') is None

    conn = build_d_series_db()
    add_production_task(conn)
    add_process_instruction(conn, code='TEMP', min_value='20', max_value='30')
    _production_report(conn, _pp_payload(measurements=[
        {'parameter_code': 'TEMP', 'value_num': 25}]))
    row = latest_measurement(conn)
    assert ProductionReportingService(new_ds(conn)).in_range_of(
        row['id']) is True
    columns = [c[1] for c in conn.execute(
        'PRAGMA table_info(measurement_records)')]
    assert 'in_range' not in columns


def test_pp3_required_parameter_blocks_report():
    """PP-3 / W-22：必填 collect 参数未采集 → 阻断报工且 0 事务。"""
    conn = build_d_series_db()
    add_production_task(conn)
    add_process_instruction(conn, code='TEMP', is_required=1)
    service = ProductionReportingService(new_ds(conn))
    service.create_production_task(PROD_TASK_ID, WORK_OPERATION_ID,
                                   actor='tester')
    with pytest.raises(InventoryError) as error:
        service.report(PROD_TASK_ID, dict(_pp_payload(), client_token='pp3-1'),
                       'tester')
    assert error.value.code == 'PRODUCTION_PARAMETER_REQUIRED'
    assert txn_count(conn) == 0
    assert measurement_count(conn) == 0

    service.report(PROD_TASK_ID, dict(
        _pp_payload(measurements=[{'parameter_code': 'TEMP',
                                   'value_num': 25}]),
        client_token='pp3-2'), 'tester')
    assert measurement_count(conn) == 1


def test_pp4_out_of_range_does_not_block():
    """PP-4 / W-23：越界只记录不阻断，报工照常完成。"""
    conn = build_d_series_db()
    add_production_task(conn)
    add_process_instruction(conn, code='TEMP', min_value='20', max_value='30')
    _production_report(conn, _pp_payload(measurements=[
        {'parameter_code': 'TEMP', 'value_num': 99}]))
    assert output_rows(conn)[0]['qty_good'] == 1.0
    row = latest_measurement(conn)
    assert ProductionReportingService(new_ds(conn)).in_range_of(
        row['id']) is False


def test_pp5_reversed_rows_excluded_from_in_range():
    """PP-5：冲销行（is_reversed / 被 reversal_of_id 指向）不参与派生。"""
    conn = build_d_series_db()
    add_production_task(conn)
    add_process_instruction(conn, code='TEMP', min_value='20', max_value='30')
    _production_report(conn, _pp_payload(measurements=[
        {'parameter_code': 'TEMP', 'value_num': 25}]))
    row = latest_measurement(conn)
    service = ProductionReportingService(new_ds(conn))
    assert service.in_range_of(row['id']) is True
    reverse_measurement(conn, row['id'], via='flag')
    assert service.in_range_of(row['id']) is None

    conn2 = build_d_series_db()
    add_production_task(conn2)
    add_process_instruction(conn2, code='TEMP', min_value='20', max_value='30')
    _production_report(conn2, _pp_payload(measurements=[
        {'parameter_code': 'TEMP', 'value_num': 25}]))
    row2 = latest_measurement(conn2)
    reverse_measurement(conn2, row2['id'], via='link')
    assert ProductionReportingService(new_ds(conn2)).in_range_of(
        row2['id']) is None


def test_pp6_parameter_type_and_code_validated():
    """PP-6：data_type 不符或参数码不属于本工序 collect → PRODUCTION_PARAMETER_INVALID。"""
    conn = build_d_series_db()
    add_production_task(conn)
    add_process_instruction(conn, code='TEMP', data_type='numeric')
    with pytest.raises(InventoryError) as error:
        _production_report(conn, _pp_payload(measurements=[
            {'parameter_code': 'TEMP', 'value_text': 'abc'}]))
    assert error.value.code == 'PRODUCTION_PARAMETER_INVALID'
    assert measurement_count(conn) == 0

    conn2 = build_d_series_db()
    add_production_task(conn2)
    add_process_instruction(conn2, code='TEMP')
    with pytest.raises(InventoryError) as error2:
        _production_report(conn2, _pp_payload(measurements=[
            {'parameter_code': 'UNKNOWN', 'value_num': 1}]))
    assert error2.value.code == 'PRODUCTION_PARAMETER_INVALID'


def test_pp7_no_cross_table_fallback_when_unlinked():
    """PP-7 断言：工序未关联定义时不回退到工单工序 id，避免同 id 必填参数误命中。"""
    conn = build_d_series_db()
    add_production_task(conn)
    add_process_instruction(conn, code='TEMP', is_required=1)
    detach_definition_operation(conn)
    _production_report(conn, _pp_payload())
    assert measurement_count(conn) == 0
    assert output_rows(conn)[0]['qty_good'] == 1.0
