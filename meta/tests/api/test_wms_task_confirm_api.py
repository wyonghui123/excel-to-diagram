# -*- coding: utf-8 -*-
"""作业确认 API（A15 §2）验收：API-1 ~ API-6。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/api/test_wms_task_confirm_api.py

ALLOW_RAW_SQL: 夹具模块直接造 DML（Factory 无对应支持）。
"""
import os
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

import meta.services.auth_middleware as auth_mw
import meta.api.wms_task_confirm_api as confirm_api
from meta.core.feature_flags import set_flag
from meta.services.production_reporting_service import ProductionReportingService
from meta.tests.inventory_test_doubles import (
    BATCH_ID, LOCATION_ID, MemDS, ORG_ID, UOM_ID)
from meta.tests.shared.work_execution_d_fixtures import (
    ASSET_TASK_ID, COMPONENT_ITEM_ID, EQUIPMENT_ID, OUTPUT_PRIMARY_ID,
    PROD_TASK_ID, SERVICE_TASK_ID, TO_LOCATION_ID, WORK_OPERATION_ID,
    add_asset_task, add_production_task, add_service_task, build_d_series_db,
    equipment_state, new_ds, txn_rows)
from meta.tests.shared.work_execution_fixtures import (
    ACCEPTANCE_TASK_ID, COUNT_LINE_ID, COUNT_TASK_ID, INSTALLATION_ID, TASK_ID,
    add_count_line, add_equipment, add_equipment_installation, add_item_barcode,
    add_non_move_task, add_task_evidence, add_task_evidence_item,
    build_non_move_db, build_work_execution_db,
    count_line_state, enable_serial_tracking, installation_state,
    set_profile_mobile, set_task_assignee, serial_txn_count)

COUNT_BARCODE = '690000000001'

PERM_CONFIRM = 'warehouse_task:confirm'
PERM_REVERSE = 'measurement_record:reverse'
CONSUMED_BATCH_ID = BATCH_ID + COMPONENT_ITEM_ID


class _FakeBlacklist:
    def is_blacklisted(self, token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'tester'}


@pytest.fixture()
def api(monkeypatch):
    """绕过登录 / 权限查库，用 permitted 集合控制权限码。"""
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)

    permitted = set()
    monkeypatch.setattr(
        auth_mw, 'evaluate_code', lambda user, code: code in permitted)

    def build(conn, allowed=(PERM_CONFIRM, PERM_REVERSE)):
        permitted.clear()
        permitted.update(allowed)
        confirm_api.init_wms_task_confirm_data_source(MemDS(conn))
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_blueprint(confirm_api.wms_task_confirm_bp)
        return app.test_client()

    return build


def _pending_confirm(client, task_id=TASK_ID, payload=None):
    return client.post('/api/v1/tasks/%s/confirm' % task_id,
                       json=payload or {})


def _txn_count(conn):
    return conn.execute(
        'SELECT COUNT(*) FROM inventory_transactions').fetchone()[0]


def test_api_1_move_confirm_done_with_pairs(api):
    """API-1：移动类确认 → done，事务数 = 计划展开数（进出成对）。"""
    conn = build_work_execution_db(planned=10.0)
    client = api(conn)
    resp = _pending_confirm(client, payload={
        'client_token': 'api-1', 'lines': [{'seq': 1, 'qty': 10}]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['success'] is True
    assert body['data']['task_status'] == 'done'
    assert body['data']['confirmed_qty'] == 10
    assert _txn_count(conn) == 2


def test_api_2_replay_same_token_is_idempotent(api):
    """API-2：同 token 重放 → idempotent_replay=true，事务数不变。"""
    conn = build_work_execution_db(planned=10.0)
    client = api(conn)
    payload = {'client_token': 'api-2', 'lines': [{'seq': 1, 'qty': 10}]}
    assert _pending_confirm(client, payload=payload).status_code == 200
    count = _txn_count(conn)
    replay = _pending_confirm(client, payload=payload).get_json()
    assert replay['data']['idempotent_replay'] is True
    assert replay['data']['transaction_ids'] == []
    assert _txn_count(conn) == count


def test_api_3_production_routed_to_reporting(api):
    """API-3：生产工序任务分流到 report，产生 RCV_WO，不经通用确认。"""
    conn = build_d_series_db()
    add_production_task(conn)
    ProductionReportingService(new_ds(conn)).create_production_task(
        PROD_TASK_ID, WORK_OPERATION_ID, actor='tester')
    client = api(conn)
    resp = _pending_confirm(client, task_id=PROD_TASK_ID, payload={
        'client_token': 'api-prod-1',
        'org_id': ORG_ID,
        'uom_id': UOM_ID,
        'line_side_location_id': LOCATION_ID,
        'consumed_batch_id': CONSUMED_BATCH_ID,
        'lines': [{'output_line_id': OUTPUT_PRIMARY_ID, 'qty_good': 10,
                   'location_id': LOCATION_ID}]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    receipts = [row for row in txn_rows(conn) if row['code'] == 'RCV_WO']
    assert len(receipts) == 1 and receipts[0]['qty'] == 10.0


def test_api_4_feature_disabled_returns_403(api):
    """API-4：作业层特性关闭 → 403 TASK_FEATURE_DISABLED。"""
    conn = build_work_execution_db(planned=10.0)
    client = api(conn)
    set_flag('ENABLE_WMS_WORK_EXECUTION', False)
    try:
        resp = _pending_confirm(client, payload={
            'client_token': 'api-4', 'lines': [{'seq': 1, 'qty': 1}]})
    finally:
        set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    body = resp.get_json()
    assert resp.status_code == 403, body
    assert body['code'] == 'TASK_FEATURE_DISABLED'


def test_api_5_without_confirm_permission_returns_403(api):
    """API-5：无确认权限 → 403（权限入口 fail-closed）。"""
    conn = build_work_execution_db(planned=10.0)
    client = api(conn, allowed=())
    resp = _pending_confirm(client, payload={
        'client_token': 'api-5', 'lines': [{'seq': 1, 'qty': 1}]})
    body = resp.get_json()
    assert resp.status_code == 403, body
    assert body['code'] == 'forbidden'
    assert _txn_count(conn) == 0


def test_api_6_invalid_exception_matrix_returns_422(api):
    """API-6：异常载荷不在矩阵 → 422 TASK_EXCEPTION_MATRIX_INVALID。"""
    conn = build_work_execution_db(planned=10.0)
    client = api(conn)
    resp = _pending_confirm(client, payload={
        'client_token': 'api-6',
        'lines': [{'seq': 1, 'qty': 10}],
        'exception': {'type': 'damage', 'resolution': 'reallocate'}})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EXCEPTION_MATRIX_INVALID'
    assert _txn_count(conn) == 0


def _serial_evidence(serials):
    return {
        'location_code': 'LOC7', 'item_code': 'ITEM900', 'batch_no': 'B001',
        'serial_no_list': list(serials)
    }


def test_api_7_serial_scan_evidence_pass(api):
    """API-7：序列号证据逐件齐全 → 确认通过并登记序列台账。"""
    conn = build_work_execution_db(planned=2.0)
    enable_serial_tracking(conn)
    client = api(conn)
    resp = _pending_confirm(client, payload={
        'client_token': 'api-7',
        'lines': [{'seq': 1, 'qty': 2}],
        'scan_evidence': _serial_evidence(['SN-EXC-1', 'SN-EXC-2'])})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert _txn_count(conn) == 2
    assert serial_txn_count(conn, TASK_ID) == 4


def test_api_8_serial_duplicate_rejected(api):
    """API-8：同一序列号重复扫描 → 409 TASK_SERIAL_DUPLICATE，不过账。"""
    conn = build_work_execution_db(planned=2.0)
    enable_serial_tracking(conn)
    client = api(conn)
    resp = _pending_confirm(client, payload={
        'client_token': 'api-8',
        'lines': [{'seq': 1, 'qty': 2}],
        'scan_evidence': _serial_evidence(['SN-EXC-1', 'SN-EXC-1'])})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_SERIAL_DUPLICATE'
    assert _txn_count(conn) == 0
    assert serial_txn_count(conn) == 0


def test_api_9_serial_not_found_rejected(api):
    """API-9：序列号不属于该物料/组织 → 409 TASK_SERIAL_NOT_FOUND。"""
    conn = build_work_execution_db(planned=2.0)
    enable_serial_tracking(conn)
    client = api(conn)
    resp = _pending_confirm(client, payload={
        'client_token': 'api-9',
        'lines': [{'seq': 1, 'qty': 2}],
        'scan_evidence': _serial_evidence(['SN-EXC-1', 'SN-UNKNOWN'])})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_SERIAL_NOT_FOUND'
    assert _txn_count(conn) == 0


def test_api_10_serial_qty_mismatch_rejected(api):
    """API-10：序列号数量与确认数量不一致 → 409 TASK_SERIAL_MISMATCH。"""
    conn = build_work_execution_db(planned=2.0)
    enable_serial_tracking(conn)
    client = api(conn)
    resp = _pending_confirm(client, payload={
        'client_token': 'api-10',
        'lines': [{'seq': 1, 'qty': 2}],
        'scan_evidence': _serial_evidence(['SN-EXC-1'])})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_SERIAL_MISMATCH'
    assert _txn_count(conn) == 0


def test_api_11_single_serial_evidence_pass(api):
    """API-11：单件序列号（serial_no）同样通过并入 serial_nos。"""
    conn = build_work_execution_db(planned=1.0)
    enable_serial_tracking(conn, serial_nos=('SN-ONE',))
    client = api(conn)
    resp = _pending_confirm(client, payload={
        'client_token': 'api-11',
        'lines': [{'seq': 1, 'qty': 1}],
        'scan_evidence': {
            'location_code': 'LOC7', 'item_code': 'ITEM900', 'batch_no': 'B001',
            'serial_no': 'SN-ONE'
        }})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert serial_txn_count(conn, TASK_ID) == 2

# ----------------------------------------------------------------------
# P1-1：资产作业经统一确认入口（/tasks/<id>/confirm）
# ----------------------------------------------------------------------
ASSET_KIND = 'asset_operation'


def _force_asset_kind(conn, task_id=ASSET_TASK_ID):
    """把任务 kind 回填为 asset_operation（generated_schema.sql 已含该枚举）。"""
    conn.execute('UPDATE tasks SET task_kind = ? WHERE id = ?',
                 [ASSET_KIND, task_id])
    conn.commit()


def _seed_asset_profile(conn, result_profile='asset_result',
                        mobile_profile='asset_default'):
    conn.execute(
        'INSERT INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, is_mobile_enabled, mobile_profile, '
        'is_offline_allowed, created_at, tenant_id) '
        "VALUES (?, '资产作业', 'move', 0, 'none', 'any', ?, 'P1', 1, 1, ?, 0, "
        "datetime('now'), 1)",
        [ASSET_KIND, result_profile, mobile_profile])
    conn.commit()


def test_asset_1_legacy_blank_kind_confirm_moves_equipment(api):
    """资产确认：空 kind + asset_tasks 行 → 统一入口确认，设备位置投影更新。"""
    conn = build_d_series_db()
    add_asset_task(conn)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ASSET_TASK_ID, payload={
        'client_token': 'asset-1', 'lines': [{'seq': 1, 'qty': 0}]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert body['data']['inventory_transactions'] == 0
    assert equipment_state(conn)['location_id'] == TO_LOCATION_ID
    assert _txn_count(conn) == 0


def test_asset_2_asset_operation_kind_routes_by_result_profile(api):
    """回填后 kind=asset_operation：按 result_profile=asset_result 路由。"""
    conn = build_d_series_db()
    add_asset_task(conn)
    _force_asset_kind(conn)
    _seed_asset_profile(conn)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ASSET_TASK_ID, payload={
        'client_token': 'asset-2', 'lines': [{'seq': 1, 'qty': 0}]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert body['data']['confirmed_qty'] == 0
    assert equipment_state(conn)['location_id'] == TO_LOCATION_ID
    assert _txn_count(conn) == 0


def test_asset_3_unknown_mobile_profile_fail_closed(api):
    """未知移动模板：确认前拒绝 409 MOBILE_PROFILE_INVALID（I4）。"""
    conn = build_d_series_db()
    add_asset_task(conn)
    _force_asset_kind(conn)
    _seed_asset_profile(conn, mobile_profile='bogus_profile')
    client = api(conn)
    resp = _pending_confirm(client, task_id=ASSET_TASK_ID, payload={
        'client_token': 'asset-3', 'lines': [{'seq': 1, 'qty': 0}]})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'MOBILE_PROFILE_INVALID'
    assert equipment_state(conn)['location_id'] == LOCATION_ID


# ----------------------------------------------------------------------
# P1-2：盘点作业（wms_count / count_default）经统一确认入口
# ----------------------------------------------------------------------
def _count_conn():
    conn = build_non_move_db()
    add_item_barcode(conn, COUNT_BARCODE)
    add_count_line(conn, snapshot_qty=10.0)
    add_non_move_task(conn, 'wms_count', COUNT_TASK_ID,
                      doc_ref_type='inventory_count_line',
                      doc_ref_id=COUNT_LINE_ID)
    set_task_assignee(conn, COUNT_TASK_ID, 'tester')
    set_profile_mobile(conn, 'wms_count', True, 'count_default', True)
    conn.commit()
    return conn


def test_count_1_confirm_with_scan_evidence(api):
    """盘点确认：扫码证据校验通过 → 落结果行，盘盈入账。"""
    conn = _count_conn()
    client = api(conn)
    resp = _pending_confirm(client, task_id=COUNT_TASK_ID, payload={
        'client_token': 'count-1',
        'lines': [{'seq': 1, 'qty': 12}],
        'scan_evidence': {'location_code': 'LOC7', 'item_code': COUNT_BARCODE,
                          'batch_no': 'B001'}})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert count_line_state(conn)['counted_qty'] == 12.0
    assert _txn_count(conn) == 1


def test_count_2_wrong_location_rejected_without_posting(api):
    """盘点扫码库位不符 → 409，且不落结果行、不入账。"""
    conn = _count_conn()
    client = api(conn)
    resp = _pending_confirm(client, task_id=COUNT_TASK_ID, payload={
        'client_token': 'count-2',
        'lines': [{'seq': 1, 'qty': 12}],
        'scan_evidence': {'location_code': 'LOC9', 'item_code': COUNT_BARCODE}})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_SCAN_LOCATION_MISMATCH'
    assert count_line_state(conn)['counted_qty'] is None
    assert _txn_count(conn) == 0


def test_asset_4_blank_kind_without_asset_row_is_not_work_task(api):
    """空 kind 且无 asset_tasks → 仍按 TASK_NOT_WORK_TASK 拒绝（C3 第 1 步）。"""
    conn = build_d_series_db()
    conn.execute(
        "INSERT INTO tasks (id, title, type, status, executor_type, created_at) "
        "VALUES ('t-plain-1', '普通任务', 'story', 'ready', 'human', datetime('now'))")
    conn.commit()
    client = api(conn)
    resp = _pending_confirm(client, task_id='t-plain-1', payload={
        'client_token': 'plain-1', 'lines': [{'seq': 1, 'qty': 1}]})
    body = resp.get_json()
    # 确认入口对该错误码未在 _HTTP_STATUS 显式登记 → 默认 422（既有映射）。
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_NOT_WORK_TASK'


# ----------------------------------------------------------------------
# P2-1：验收作业（acceptance_default）零行确认 + 结论/备注
# ----------------------------------------------------------------------
def _acceptance_conn():
    conn = build_non_move_db()
    add_equipment(conn)
    add_equipment_installation(conn)
    add_non_move_task(conn, 'acceptance', ACCEPTANCE_TASK_ID,
                      doc_ref_type='equipment_installation',
                      doc_ref_id=INSTALLATION_ID)
    set_task_assignee(conn, ACCEPTANCE_TASK_ID, 'tester')
    set_profile_mobile(conn, 'acceptance', True, 'acceptance_default', False)
    conn.commit()
    return conn


def _confirm_event(conn, task_id=ACCEPTANCE_TASK_ID):
    row = conn.execute(
        'SELECT payload FROM task_events WHERE task_id = ? '
        "AND event_type = 'confirm' ORDER BY occurred_at DESC, id DESC LIMIT 1",
        [task_id]).fetchone()
    return json.loads(row[0]) if row else None


def test_acceptance_1_zero_lines_conclusion_pass(api):
    """零行契约：验收无物料行也可确认，结论 PASS 落库且不产生库存事务。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'accept-1', 'conclusion': 'PASS',
        'evidence': [photo]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert body['data']['transaction_ids'] == []
    assert _txn_count(conn) == 0
    assert installation_state(conn) == {
        'commission_result': 'PASS', 'commission_note': None}
    snapshot = _confirm_event(conn)
    assert snapshot['result_profile'] == 'acceptance_result'
    assert snapshot['result']['conclusion'] == 'PASS'
    evidence_row = snapshot['result']['evidence'][0]
    assert evidence_row['attachment_id'] == photo['attachment_id']
    assert evidence_row['kind'] == 'photo'
    assert evidence_row['sha256'] == 'sha-photo-%s' % photo['attachment_id']
    assert evidence_row['captured_at']


def test_acceptance_2_conditional_requires_note(api):
    """CONDITIONAL 必须带备注；缺备注 → 422，且不写结果、不落审计。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'accept-2', 'conclusion': 'CONDITIONAL',
        'evidence': [photo]})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_NOTE_REQUIRED'
    assert installation_state(conn) == {
        'commission_result': None, 'commission_note': None}
    assert _txn_count(conn) == 0
    assert _confirm_event(conn) is None


def test_acceptance_3_conditional_with_note(api):
    """CONDITIONAL + 备注 → 结论与备注同时落库并写入结果审计。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'accept-3', 'conclusion': 'CONDITIONAL',
        'note': '需复验后再确认', 'evidence': [photo]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert installation_state(conn) == {
        'commission_result': 'CONDITIONAL',
        'commission_note': '需复验后再确认'}
    snapshot = _confirm_event(conn)
    assert snapshot['result']['conclusion'] == 'CONDITIONAL'
    assert snapshot['result']['note'] == '需复验后再确认'
    assert snapshot['result']['evidence'][0]['attachment_id'] == \
        photo['attachment_id']


def test_acceptance_4_invalid_conclusion_rejected(api):
    """结论不在 DB 枚举镜像内 → 422，且不写结果。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'accept-4', 'conclusion': 'pass',
        'evidence': [photo]})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_CONCLUSION_INVALID'
    assert installation_state(conn)['commission_result'] is None
    assert _txn_count(conn) == 0


def test_acceptance_5_missing_conclusion_rejected(api):
    """缺少结论 → 422，且不写结果。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'accept-5', 'evidence': [photo]})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_CONCLUSION_REQUIRED'
    assert installation_state(conn)['commission_result'] is None


def test_acceptance_6_scan_equipment_mismatch_on_confirm(api):
    """确认时提供设备扫码证据且不符 → 409，不写结果。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'accept-6', 'conclusion': 'PASS',
        'scan_evidence': {'equipment_code': 'EQ-9999'},
        'evidence': [photo]})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_SCAN_EQUIPMENT_MISMATCH'
    assert installation_state(conn)['commission_result'] is None


# ----------------------------------------------------------------------
# P2-2：服务作业（service_default）零行确认 + 可选备注
# ----------------------------------------------------------------------
def _service_conn():
    conn = build_d_series_db()
    add_service_task(conn)
    set_task_assignee(conn, SERVICE_TASK_ID, 'tester')
    set_profile_mobile(conn, 'service_visit', True, 'service_default', False)
    conn.commit()
    return conn


def test_service_1_zero_lines_with_note(api):
    """零行契约：服务无物料行也可确认，备注进审计、任务完成、不产库存事务。"""
    conn = _service_conn()
    signature = add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-1', 'note': '已更换滤芯',
        'evidence': [signature]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert body['data']['transaction_ids'] == []
    assert _txn_count(conn) == 0
    snapshot = _confirm_event(conn, SERVICE_TASK_ID)
    assert snapshot['result_profile'] == 'service_result'
    assert snapshot['result']['note'] == '已更换滤芯'
    assert snapshot['result']['evidence'][0]['kind'] == 'signature'


def test_service_2_zero_lines_without_note(api):
    """服务备注可选：零行且无备注仍可完成，审计结果为空对象。"""
    conn = _service_conn()
    signature = add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-2', 'evidence': [signature]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    assert _txn_count(conn) == 0
    result = _confirm_event(conn, SERVICE_TASK_ID)['result']
    assert 'note' not in result
    assert result['evidence'][0]['kind'] == 'signature'


def test_service_3_non_spare_lines_do_not_post(api):
    """工时/里程等非备件行（无 item_id）不产生库存事务。"""
    conn = _service_conn()
    signature = add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-3',
        'lines': [{'seq': 1, 'qty': 8}],
        'evidence': [signature]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['transaction_ids'] == []
    assert _txn_count(conn) == 0


def test_service_4_result_profile_routes_generic_confirm():
    """服务结果不走生产报工；工序报工仍按 operation_qty 分流。"""
    assert confirm_api._use_production_reporting(
        {'result_profile': 'service_result'}) is False
    assert confirm_api._use_production_reporting(
        {'result_profile': 'operation_qty'}) is True


# ----------------------------------------------------------------------
# P2-5：离线回放复核（S14，service_visit）
# ----------------------------------------------------------------------
def _client_time(delta_minutes=0):
    at = datetime.now(timezone.utc) + timedelta(minutes=delta_minutes)
    return at.isoformat().replace('+00:00', 'Z')


def _offline_conn(offline=True, ttl=4320, assignee='1',
                  status='claimed'):
    conn = build_d_series_db()
    add_service_task(conn)
    set_task_assignee(conn, SERVICE_TASK_ID, assignee)
    conn.execute('UPDATE tasks SET status = ? WHERE id = ?',
                 [status, SERVICE_TASK_ID])
    set_profile_mobile(conn, 'service_visit', True, 'service_default', offline)
    conn.execute(
        'UPDATE task_kind_profiles SET offline_ttl_minutes = ? '
        'WHERE tenant_id = 1 AND kind = ?', [ttl, 'service_visit'])
    conn.commit()
    return conn


def _offline_payload(token, created_at, **extra):
    payload = {'client_token': token, 'client_created_at': created_at}
    payload.update(extra)
    return payload


def test_offline_1_owner_confirm_ok_and_audit_dual_time(api):
    """允许离线 + 本人 + claimed → 确认成功，审计保留客户端时间。"""
    conn = _offline_conn()
    signature = add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')
    client = api(conn)
    created_at = _client_time(-60)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-off-1', 'note': '离线服务',
        'client_created_at': created_at, 'evidence': [signature]})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['task_status'] == 'done'
    snapshot = _confirm_event(conn, SERVICE_TASK_ID)
    assert snapshot['result']['note'] == '离线服务'
    assert snapshot['result']['client_created_at'] == created_at
    server_at = conn.execute(
        'SELECT created_at FROM task_events WHERE task_id = ? '
        "AND event_type = 'confirm' ORDER BY id DESC LIMIT 1",
        [SERVICE_TASK_ID]).fetchone()[0]
    assert server_at


def test_offline_2_not_allowed_rejects(api):
    """profile 未开离线 → 422 TASK_OFFLINE_NOT_ALLOWED，任务状态不变。"""
    conn = _offline_conn(offline=False)
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-off-2', 'client_created_at': _client_time(-5)})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_OFFLINE_NOT_ALLOWED'
    status = conn.execute('SELECT status FROM tasks WHERE id = ?',
                          [SERVICE_TASK_ID]).fetchone()[0]
    assert status == 'claimed'


def test_offline_3_not_owner_rejects(api):
    """非任务执行人 → 403 TASK_OFFLINE_NOT_OWNER。"""
    conn = _offline_conn(assignee='other-user')
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-off-3', 'client_created_at': _client_time(-5)})
    body = resp.get_json()
    assert resp.status_code == 403, body
    assert body['code'] == 'TASK_OFFLINE_NOT_OWNER'


def test_offline_4_finished_task_rejects(api):
    """任务已完成 → 409 TASK_OFFLINE_STATUS_INVALID。"""
    conn = _offline_conn(status='done')
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-off-4', 'client_created_at': _client_time(-5)})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_OFFLINE_STATUS_INVALID'


def test_offline_5_expired_rejects(api):
    """超过 offline_ttl_minutes → 422 TASK_OFFLINE_EXPIRED。"""
    conn = _offline_conn(ttl=60)
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-off-5', 'client_created_at': _client_time(-61)})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_OFFLINE_EXPIRED'


def test_offline_6_future_clock_skew_rejects(api):
    """客户端时间超前 > 5 分钟 → 409 TASK_OFFLINE_CLOCK_SKEW。"""
    conn = _offline_conn()
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'svc-off-6', 'client_created_at': _client_time(10)})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_OFFLINE_CLOCK_SKEW'


def test_offline_7_same_token_replay_idempotent(api):
    """同 client_token 重放 2 次 → 仅 1 条结果（幂等优先于离线复核）。"""
    conn = _offline_conn()
    signature = add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')
    client = api(conn)
    payload = _offline_payload('svc-off-7', _client_time(-5), note='一次',
                               evidence=[signature])
    first = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload=payload)
    assert first.status_code == 200, first.get_json()
    replay = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload=payload)
    body = replay.get_json()
    assert replay.status_code == 200, body
    assert body['data']['idempotent_replay'] is True
    count = conn.execute(
        "SELECT COUNT(*) FROM task_events WHERE task_id = ? "
        "AND event_type = 'confirm'", [SERVICE_TASK_ID]).fetchone()[0]
    assert count == 1


def test_line_required_for_non_result_profile(api):
    """S8 反向守卫：非结果型 profile（如 wms_pick）零行仍 422 TASK_LINE_REQUIRED。"""
    conn = build_work_execution_db(planned=10.0)
    set_task_assignee(conn, TASK_ID, 'tester')
    conn.commit()
    client = api(conn)
    resp = _pending_confirm(client, task_id=TASK_ID, payload={
        'client_token': 'line-required-1'})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_LINE_REQUIRED'
    assert _txn_count(conn) == 0


# ----------------------------------------------------------------------
# P2-6：照片/签名证据（S15 / S16）
# ----------------------------------------------------------------------
def test_evidence_1_acceptance_requires_photo(api):
    """验收结果缺少照片 → 422 TASK_EVIDENCE_REQUIRED，任务不变。"""
    conn = _acceptance_conn()
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'ev-req-1', 'conclusion': 'PASS'})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_REQUIRED'
    assert conn.execute('SELECT status FROM tasks WHERE id = ?',
                        [ACCEPTANCE_TASK_ID]).fetchone()[0] == 'ready'
    assert _confirm_event(conn) is None


def test_evidence_2_acceptance_photo_too_many(api):
    """照片超过上限 6 → 422 TASK_EVIDENCE_TOO_MANY。"""
    conn = _acceptance_conn()
    photos = [add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
              for _ in range(7)]
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'ev-max-1', 'conclusion': 'PASS',
        'evidence': photos})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_TOO_MANY'


def test_evidence_3_unknown_kind_rejected(api):
    """未知证据类型 → 422 TASK_EVIDENCE_INVALID。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'ev-kind-1', 'conclusion': 'PASS',
        'evidence': [dict(photo, kind='video')]})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_INVALID'


def test_evidence_4_duplicate_attachment_rejected(api):
    """同一 attachment_id 重复引用 → 422 TASK_EVIDENCE_INVALID。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'ev-dup-1', 'conclusion': 'PASS',
        'evidence': [photo, dict(photo)]})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_INVALID'


def test_evidence_5_foreign_task_attachment_rejected(api):
    """附件链接到其它任务 → 422 TASK_EVIDENCE_INVALID。"""
    conn = _acceptance_conn()
    other = add_task_evidence_item(conn, 'task-other-1')
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'ev-own-1', 'conclusion': 'PASS',
        'evidence': [other]})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_INVALID'


def test_evidence_6_non_image_attachment_rejected(api):
    """非图片 MIME → 422 TASK_EVIDENCE_INVALID。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID,
                                   mime_type='application/pdf')
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'ev-mime-1', 'conclusion': 'PASS',
        'evidence': [photo]})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_INVALID'


def test_evidence_7_service_requires_signature(api):
    """服务结果缺签名 → 422 TASK_EVIDENCE_REQUIRED；照片可选。"""
    conn = _service_conn()
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'ev-sig-1'})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_REQUIRED'


def test_evidence_8_signature_too_many(api):
    """签名超过 1 份 → 422 TASK_EVIDENCE_TOO_MANY。"""
    conn = _service_conn()
    signatures = [add_task_evidence_item(conn, SERVICE_TASK_ID, 'signature')
                  for _ in range(2)]
    client = api(conn)
    resp = _pending_confirm(client, task_id=SERVICE_TASK_ID, payload={
        'client_token': 'ev-sig-2', 'evidence': signatures})
    body = resp.get_json()
    assert resp.status_code == 422, body
    assert body['code'] == 'TASK_EVIDENCE_TOO_MANY'


def test_evidence_9_unsupported_profile_rejects_evidence(api):
    """非结果型 profile（wms_pick）提交证据 → 409 TASK_EVIDENCE_UNSUPPORTED。"""
    conn = build_work_execution_db(planned=10.0)
    set_task_assignee(conn, TASK_ID, 'tester')
    conn.commit()
    client = api(conn)
    resp = _pending_confirm(client, task_id=TASK_ID, payload={
        'client_token': 'ev-unsup-1',
        'lines': [{'seq': 1, 'qty': 1}],
        'evidence': [{'attachment_id': 123456, 'kind': 'photo'}]})
    body = resp.get_json()
    assert resp.status_code == 409, body
    assert body['code'] == 'TASK_EVIDENCE_UNSUPPORTED'


def test_evidence_10_audit_whitelist_and_server_sha(api):
    """审计证据只写白名单字段；sha256 取附件表，不采用客户端值。"""
    conn = _acceptance_conn()
    photo = add_task_evidence_item(conn, ACCEPTANCE_TASK_ID)
    client = api(conn)
    resp = _pending_confirm(client, task_id=ACCEPTANCE_TASK_ID, payload={
        'client_token': 'ev-audit-1', 'conclusion': 'PASS',
        'evidence': [dict(photo, sha256='client-forged',
                          captured_at='2026-12-05T08:00:00Z')]})
    assert resp.status_code == 200, resp.get_json()
    row = _confirm_event(conn)['result']['evidence'][0]
    assert set(row) == {'attachment_id', 'kind', 'sha256', 'captured_at'}
    assert row['sha256'] == 'sha-photo-%s' % photo['attachment_id']
    assert row['captured_at'] == '2026-12-05T08:00:00Z'
