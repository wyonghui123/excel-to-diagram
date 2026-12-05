# -*- coding: utf-8 -*-
"""P3-B2：RF/移动端只读执行视图 + 扫码证据守卫 + 独立异常上报。

覆盖:
- `GET /tasks/<id>/work` 投影（含 scan_targets 推导 / 剩余量 / 能力位）
- 可见性 fail-closed（404）与非作业类任务（409）
- `assert_scan_evidence` 六项校验（库位/物料/批次/效期/冻结）与「提供即校验」
- `report_exception` 状态迁移 + `client_token` 幂等 + 类型白名单

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_wms_mobile_api.py
"""
import pytest

from meta.api.wms_mobile_api import allowed_exception_types, work_detail
from meta.services.inventory_guard_service import InventoryError
from meta.services.work_execution_service import WorkExecutionService
from meta.tests.inventory_test_doubles import LOCATION_ID, MemDS
from meta.tests.shared.schema_subset import create_tables
from meta.tests.shared.work_execution_fixtures import (
    ACCEPTANCE_TASK_ID, BATCH_ID, COUNT_LINE_ID, COUNT_TASK_ID, INSTALLATION_ID,
    TASK_ID, add_count_line, add_equipment, add_equipment_installation,
    add_item_barcode, add_non_move_task, add_plain_task, build_non_move_db,
    build_work_execution_db, enable_serial_tracking, force_task_kind,
    set_profile_mobile, set_task_assignee, set_task_doc_ref,
    set_task_stock_status,
)
from meta.tests.shared.work_execution_d_fixtures import (
    ASSET_TASK_ID, PROD_TASK_ID, SERVICE_TASK_ID, TO_LOCATION_ID,
    WORK_OPERATION_ID, add_asset_task, add_production_task,
    add_service_equipment, add_service_task, build_d_series_db,
)

pytestmark = pytest.mark.unit

ADMIN = {'user_id': 'tester', 'permissions': ['*']}
OTHER = {'user_id': 'u-other', 'permissions': []}

BARCODE = '690000000001'


def _setup(planned=10.0):
    conn = build_work_execution_db(planned)
    # 异常上报幂等锚落在 task_events（精简库默认不建该表）
    create_tables(conn, ['task_events'])
    add_item_barcode(conn, BARCODE)
    set_task_assignee(conn, TASK_ID, 'tester')
    conn.commit()
    return conn, MemDS(conn)


def _evidence(**over):
    base = {'location_code': 'LOC7', 'item_code': BARCODE,
            'batch_no': 'B001', 'hu_no': None}
    base.update(over)
    return base


def _serial_service(serials=('SN-API-1', 'SN-API-2'), planned=2.0):
    """启用序列追踪的作业服务（序列号落在来源库位）。"""
    conn = build_work_execution_db(planned)
    add_item_barcode(conn, BARCODE)
    enable_serial_tracking(conn, serial_nos=serials)
    conn.commit()
    return WorkExecutionService(MemDS(conn))


# ----------------------------------------------------------------------
# work 详情
# ----------------------------------------------------------------------
class TestWorkDetail:
    def test_投影包含物理事实与剩余量(self):
        _, ds = _setup(planned=10.0)
        payload, code = work_detail(TASK_ID, user=ADMIN, data_source=ds)
        assert code == 200 and payload['success'] is True
        data = payload['data']
        work = data['work']
        assert work['qty_planned'] == 10.0
        assert work['qty_confirmed'] == 0.0
        assert work['qty_remaining'] == 10.0
        assert work['from_location']['code'] == 'LOC7'
        assert work['item']['code'] == 'ITEM900'
        assert work['item']['barcode'] == BARCODE
        assert work['batch']['batch_no'] == 'B001'
        assert work['uom_code'] == 'UOM3'
        assert work['stock_status'] == 'unrestricted'

    def test_scan_targets由物理事实推导(self):
        _, ds = _setup()
        payload, _ = work_detail(TASK_ID, user=ADMIN, data_source=ds)
        targets = payload['data']['scan_targets']
        assert targets['location'] == {'role': 'from', 'required': True}
        assert targets['item'] == {'required': True}
        assert targets['batch'] == {'required': True}
        assert targets['handling_unit'] == {'required': False}
        assert targets['serial'] == {'required': False}

    def test_能力位按权限与状态(self):
        _, ds = _setup()
        payload, _ = work_detail(TASK_ID, user=ADMIN, data_source=ds)
        assert payload['data']['capabilities']['can_confirm'] is True
        denied, _ = work_detail(TASK_ID, user=OTHER, data_source=ds)
        # 无可见性 → 404，不会泄露能力位
        assert denied['error_code'] == 'TASK_NOT_FOUND'

    def test_终端形态默认pda(self):
        from meta.api.wms_mobile_api import DEFAULT_UI_PROFILE, UI_PROFILES
        _, ds = _setup()
        payload, _ = work_detail(TASK_ID, user=ADMIN, data_source=ds)
        profile = payload['data']['capabilities']['ui_profile']
        assert profile == DEFAULT_UI_PROFILE == 'pda'
        assert profile in UI_PROFILES

    def test_不可见返回404(self):
        _, ds = _setup()
        payload, code = work_detail(TASK_ID, user=OTHER, data_source=ds)
        assert code == 404
        assert payload['error_code'] == 'TASK_NOT_FOUND'

    def test_非作业类任务返回409(self):
        conn, ds = _setup()
        add_plain_task(conn)
        set_task_assignee(conn, 't-plain-0001', 'tester')
        payload, code = work_detail('t-plain-0001', user=ADMIN, data_source=ds)
        assert code == 409
        assert payload['error_code'] == 'TASK_NOT_WORK_TASK'

    def test_异常类型白名单从矩阵派生(self):
        types = allowed_exception_types()
        assert types == sorted(types)
        assert 'damage' in types and 'hu_mismatch' in types
        assert 'short_pick' in types   # 允许 manual_review 即出现在白名单


# ----------------------------------------------------------------------
# 执行配置（P0-1：profile 驱动终端准入）
# ----------------------------------------------------------------------
class TestExecutionProfile:
    def test_读取profile三个字段(self):
        conn, ds = _setup()
        set_profile_mobile(conn, 'wms_pick', True, profile='wms_default',
                           offline=True)
        payload, code = work_detail(TASK_ID, user=ADMIN, data_source=ds)
        assert code == 200
        assert payload['data']['execution'] == {
            'mobile_enabled': True,
            'mobile_profile': 'wms_default',
            'offline_allowed': True,
            'offline_ttl_minutes': 4320,
        }

    def test_profile缺失时安全默认(self):
        conn, ds = _setup()
        force_task_kind(conn, 'wms_putaway')   # 合法枚举，但夹具无该 profile 行
        payload, code = work_detail(TASK_ID, user=ADMIN, data_source=ds)
        assert code == 200
        assert payload['data']['execution'] == {
            'mobile_enabled': False,
            'mobile_profile': 'none',
            'offline_allowed': False,
            'offline_ttl_minutes': 0,
        }


# ----------------------------------------------------------------------
# 盘点作业（T16 / P1-2：count_default）
# ----------------------------------------------------------------------
def _count_setup(inputs=None, snapshot_qty=10.0, counted_qty=None,
                 stock_status='unrestricted', batch_id=BATCH_ID):
    conn = build_non_move_db()
    add_item_barcode(conn, BARCODE)
    add_count_line(conn, snapshot_qty=snapshot_qty, counted_qty=counted_qty,
                   stock_status=stock_status, batch_id=batch_id)
    add_non_move_task(conn, 'wms_count', COUNT_TASK_ID,
                      doc_ref_type='inventory_count_line',
                      doc_ref_id=COUNT_LINE_ID, inputs=inputs)
    set_task_assignee(conn, COUNT_TASK_ID, 'tester')
    set_profile_mobile(conn, 'wms_count', True, 'count_default', True)
    conn.commit()
    return conn, MemDS(conn)


class TestCountWorkDetail:
    def test_盲盘投影不暴露账面量(self):
        _, ds = _count_setup()
        payload, code = work_detail(COUNT_TASK_ID, user=ADMIN, data_source=ds)
        assert code == 200
        work = payload['data']['work']
        assert work['qty_planned'] is None          # 盲盘
        assert work['qty_confirmed'] == 0.0
        assert work['qty_remaining'] is None
        assert work['result_entry'] == {'qty_field': 'counted_qty', 'blind': True}
        assert work['from_location']['code'] == 'LOC7'
        assert work['item']['code'] == 'ITEM900'
        assert work['count_line_id'] == COUNT_LINE_ID

    def test_scan_targets按盘点行推导(self):
        _, ds = _count_setup()
        payload, _ = work_detail(COUNT_TASK_ID, user=ADMIN, data_source=ds)
        targets = payload['data']['scan_targets']
        assert targets['location'] == {'role': 'from', 'required': True}
        assert targets['item'] == {'required': True}
        assert targets['batch'] == {'required': True}

    def test_非盲盘返回账面量(self):
        _, ds = _count_setup(inputs={'blind_count': False}, snapshot_qty=8.5)
        payload, _ = work_detail(COUNT_TASK_ID, user=ADMIN, data_source=ds)
        work = payload['data']['work']
        assert work['qty_planned'] == 8.5
        assert work['result_entry']['blind'] is False

    def test_已盘数量回显(self):
        _, ds = _count_setup(counted_qty=7.0)
        payload, _ = work_detail(COUNT_TASK_ID, user=ADMIN, data_source=ds)
        assert payload['data']['work']['qty_confirmed'] == 7.0

    def test_盘点执行配置放开(self):
        _, ds = _count_setup()
        payload, _ = work_detail(COUNT_TASK_ID, user=ADMIN, data_source=ds)
        assert payload['data']['execution'] == {
            'mobile_enabled': True,
            'mobile_profile': 'count_default',
            'offline_allowed': True,
            'offline_ttl_minutes': 4320,
        }


class TestCountScanEvidence:
    def _service(self, **kwargs):
        return WorkExecutionService(_count_setup(**kwargs)[1])

    def test_库位物料批次匹配(self):
        out = self._service().assert_scan_evidence(COUNT_TASK_ID, {
            'scan_evidence': {'location_code': 'loc7', 'item_code': BARCODE,
                              'batch_no': 'B001'}})
        assert out['location_code'] == 'LOC7'
        assert out['item_code'] == BARCODE
        assert out['batch_no'] == 'B001'

    def test_库位不符(self):
        with pytest.raises(InventoryError) as exc:
            self._service().assert_scan_evidence(COUNT_TASK_ID, {
                'scan_evidence': {'location_code': 'LOC9',
                                  'item_code': BARCODE}})
        assert exc.value.code == 'TASK_SCAN_LOCATION_MISMATCH'

    def test_物料不符(self):
        with pytest.raises(InventoryError) as exc:
            self._service().assert_scan_evidence(COUNT_TASK_ID, {
                'scan_evidence': {'location_code': 'LOC7',
                                  'item_code': '690999'}})
        assert exc.value.code == 'TASK_SCAN_ITEM_MISMATCH'

    def test_冻结库存不阻断盘点(self):
        out = self._service(stock_status='blocked').assert_scan_evidence(
            COUNT_TASK_ID, {'scan_evidence': {'location_code': 'LOC7',
                                              'item_code': BARCODE,
                                              'batch_no': 'B001'}})
        assert out['location_code'] == 'LOC7'


# ----------------------------------------------------------------------
# 扫码证据守卫
# ----------------------------------------------------------------------
class TestScanEvidence:
    def _service(self):
        return WorkExecutionService(_setup()[1])

    def test_不提供证据则不校验(self):
        service = self._service()
        assert service.assert_scan_evidence(TASK_ID, {}) == {}

    def test_证据正确返回规范化值(self):
        service = self._service()
        out = service.assert_scan_evidence(
            TASK_ID, {'scan_evidence': _evidence(location_code=' loc7 ')})
        assert out['location_code'] == 'LOC7'
        assert out['item_code'] == BARCODE
        assert out['batch_no'] == 'B001'
        assert out['hu_no'] is None

    def test_库位不符(self):
        service = self._service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(
                TASK_ID, {'scan_evidence': _evidence(location_code='LOC9')})
        assert exc.value.code == 'TASK_SCAN_LOCATION_MISMATCH'

    def test_物料不符(self):
        service = self._service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(
                TASK_ID, {'scan_evidence': _evidence(item_code='690999')})
        assert exc.value.code == 'TASK_SCAN_ITEM_MISMATCH'

    def test_物料码兼容items_code(self):
        service = self._service()
        out = service.assert_scan_evidence(
            TASK_ID, {'scan_evidence': _evidence(item_code='ITEM900')})
        assert out['item_code'] == 'ITEM900'

    def test_批次不符(self):
        service = self._service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(
                TASK_ID, {'scan_evidence': _evidence(batch_no='B999')})
        assert exc.value.code == 'TASK_SCAN_BATCH_MISMATCH'

    def test_缺必填证据(self):
        service = self._service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(
                TASK_ID, {'scan_evidence': {'location_code': 'LOC7'}})
        assert exc.value.code == 'TASK_SCAN_EVIDENCE_INCOMPLETE'

    def test_批次必填但未扫(self):
        service = self._service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(
                TASK_ID, {'scan_evidence': _evidence(batch_no='')})
        assert exc.value.code == 'TASK_SCAN_EVIDENCE_INCOMPLETE'

    def test_库存冻结阻断(self):
        conn, ds = _setup()
        set_task_stock_status(conn, 'frozen')
        with pytest.raises(InventoryError) as exc:
            WorkExecutionService(ds).assert_scan_evidence(
                TASK_ID, {'scan_evidence': _evidence()})
        assert exc.value.code == 'TASK_STOCK_FROZEN'

    def test_序列号列表通过并规范化(self):
        service = _serial_service()
        out = service.assert_scan_evidence(TASK_ID, {
            'scan_evidence': _evidence(serial_no_list=['sn-api-1', 'SN-API-2']),
            'lines': [{'seq': 1, 'qty': 2}]})
        assert out['serial_no_list'] == ['SN-API-1', 'SN-API-2']

    def test_单件序列号写入serial_no(self):
        service = _serial_service(serials=('SN-API-1',), planned=1.0)
        out = service.assert_scan_evidence(TASK_ID, {
            'scan_evidence': _evidence(serial_no='sn-api-1'),
            'lines': [{'seq': 1, 'qty': 1}]})
        assert out['serial_no'] == 'SN-API-1'
        assert 'serial_no_list' not in out

    def test_序列号重复拒绝(self):
        service = _serial_service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(TASK_ID, {
                'scan_evidence': _evidence(serial_no_list=['SN-API-1', 'SN-API-1']),
                'lines': [{'seq': 1, 'qty': 2}]})
        assert exc.value.code == 'TASK_SERIAL_DUPLICATE'

    def test_序列号不属于该物料拒绝(self):
        service = _serial_service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(TASK_ID, {
                'scan_evidence': _evidence(serial_no_list=['SN-API-1', 'SN-NOPE']),
                'lines': [{'seq': 1, 'qty': 2}]})
        assert exc.value.code == 'TASK_SERIAL_NOT_FOUND'

    def test_序列号数量与确认数量不一致拒绝(self):
        service = _serial_service()
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(TASK_ID, {
                'scan_evidence': _evidence(serial_no_list=['SN-API-1']),
                'lines': [{'seq': 1, 'qty': 2}]})
        assert exc.value.code == 'TASK_SERIAL_MISMATCH'

    def test_未启用序列追踪时忽略序列号证据(self):
        service = self._service()
        out = service.assert_scan_evidence(TASK_ID, {
            'scan_evidence': _evidence(serial_no='SN-ANY')})
        assert 'serial_no' not in out


# ----------------------------------------------------------------------
# 独立异常上报
# ----------------------------------------------------------------------
class TestReportException:
    def _payload(self, token='ex-1', exc_type='damage'):
        return {'client_token': token, 'type': exc_type,
                'reason_code': 'BROKEN', 'note': '外箱破损'}

    def test_上报后任务blocked且落异常行(self):
        conn, ds = _setup()
        result = WorkExecutionService(ds).report_exception(
            TASK_ID, self._payload(), 'tester')
        assert result['task_status'] == 'blocked'
        assert result['exception_id']
        row = ds.query(
            'SELECT status, resolution, exception_type FROM task_exceptions '
            'WHERE task_id = ?', [TASK_ID])[0]
        assert row['status'] == 'pending_review'
        assert row['resolution'] == 'manual_review'
        assert row['exception_type'] == 'damage'
        status = ds.query('SELECT status FROM tasks WHERE id = ?',
                          [TASK_ID])[0]['status']
        assert status == 'blocked'

    def test_同token重放幂等(self):
        conn, ds = _setup()
        service = WorkExecutionService(ds)
        first = service.report_exception(TASK_ID, self._payload(), 'tester')
        second = service.report_exception(TASK_ID, self._payload(), 'tester')
        assert second['idempotent_replay'] is True
        assert second['exception_id'] == first['exception_id']
        count = ds.query('SELECT COUNT(*) AS n FROM task_exceptions '
                         'WHERE task_id = ?', [TASK_ID])[0]['n']
        assert count == 1

    def test_未知类型拒绝(self):
        _, ds = _setup()
        with pytest.raises(InventoryError) as exc:
            WorkExecutionService(ds).report_exception(
                TASK_ID, self._payload(exc_type='not_a_type'), 'tester')
        assert exc.value.code == 'TASK_EXCEPTION_TYPE_INVALID'

    def test_缺少client_token拒绝(self):
        _, ds = _setup()
        payload = {'type': 'damage'}
        with pytest.raises(InventoryError) as exc:
            WorkExecutionService(ds).report_exception(TASK_ID, payload, 'tester')
        assert exc.value.code == 'TASK_TOKEN_REQUIRED'

    def test_终态任务不可上报(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester', status='done')
        with pytest.raises(InventoryError) as exc:
            WorkExecutionService(ds).report_exception(
                TASK_ID, self._payload(), 'tester')
        assert exc.value.code == 'TASK_STATUS_INVALID'

    def test_不产生库存事务(self):
        conn, ds = _setup()
        before = conn.execute(
            'SELECT COUNT(*) FROM inventory_transactions').fetchone()[0]
        WorkExecutionService(ds).report_exception(
            TASK_ID, self._payload(), 'tester')
        after = conn.execute(
            'SELECT COUNT(*) FROM inventory_transactions').fetchone()[0]
        assert after == before


# ----------------------------------------------------------------------
# P1-1：资产作业只读投影
# ----------------------------------------------------------------------
class TestAssetWorkDetail:
    def test_资产任务投影来自asset_tasks(self):
        conn = build_d_series_db()
        add_asset_task(conn)
        set_task_assignee(conn, ASSET_TASK_ID, 'tester')
        ds = MemDS(conn)
        payload, code = work_detail(ASSET_TASK_ID, user=ADMIN, data_source=ds)
        assert code == 200, payload
        data = payload['data']
        work = data['work']
        assert work['asset_action'] == 'move'
        assert work['item']['code'] == 'EQ-D1'
        assert work['from_location']['code'] == 'LOC7'
        assert work['to_location']['id'] == TO_LOCATION_ID
        assert work['qty_planned'] is None
        assert work['qty_confirmed'] == 0
        assert data['scan_targets']['asset'] == {'required': True}
        assert data['scan_targets']['location'] == {'role': 'to', 'required': True}


# ----------------------------------------------------------------------
# P2-1：验收作业投影（acceptance_default / 结论录入 / 设备扫码）
# ----------------------------------------------------------------------
def _acceptance_setup(doc_ref_type='equipment_installation',
                      doc_ref_id=INSTALLATION_ID,
                      task_id=ACCEPTANCE_TASK_ID):
    conn = build_non_move_db()
    add_equipment(conn)
    add_equipment_installation(conn)
    add_non_move_task(conn, 'acceptance', task_id,
                      doc_ref_type=doc_ref_type, doc_ref_id=doc_ref_id)
    set_task_assignee(conn, task_id, 'tester')
    set_profile_mobile(conn, 'acceptance', True, 'acceptance_default', False)
    conn.commit()
    return conn, MemDS(conn)


class TestAcceptanceWorkDetail:
    def test_投影设备事实与结论契约(self):
        _, ds = _acceptance_setup()
        payload, code = work_detail(ACCEPTANCE_TASK_ID, user=ADMIN,
                                    data_source=ds)
        assert code == 200, payload
        work = payload['data']['work']
        assert work['doc']['equipment_no'] == 'EQ-0007'
        assert work['doc']['equipment_name'] == '立体库堆垛机'
        assert work['doc']['installed_at']
        assert work['qty_planned'] is None
        assert work['qty_confirmed'] == 0.0
        assert work['result_entry'] == {
            'kind': 'conclusion',
            'field': 'conclusion',
            'options': ['PASS', 'CONDITIONAL', 'FAIL'],
            'note_field': 'note',
            'note_required_for': ['CONDITIONAL', 'FAIL'],
            'evidence': {
                'photo': {'min': 1, 'max': 6},
                'signature': {'required': False},
            },
        }

    def test_scan_targets只要求设备码(self):
        _, ds = _acceptance_setup()
        payload, _ = work_detail(ACCEPTANCE_TASK_ID, user=ADMIN,
                                 data_source=ds)
        assert payload['data']['scan_targets'] == {
            'equipment': {'required': True}}

    def test_执行配置放开且离线关闭(self):
        _, ds = _acceptance_setup()
        payload, _ = work_detail(ACCEPTANCE_TASK_ID, user=ADMIN,
                                 data_source=ds)
        assert payload['data']['execution'] == {
            'mobile_enabled': True,
            'mobile_profile': 'acceptance_default',
            'offline_allowed': False,
            'offline_ttl_minutes': 4320,
        }

    def test_非设备安装单据fail_closed(self):
        _, ds = _acceptance_setup(doc_ref_type='delivery', doc_ref_id=1)
        payload, code = work_detail(ACCEPTANCE_TASK_ID, user=ADMIN,
                                    data_source=ds)
        assert code == 409
        assert payload['error_code'] == 'TASK_NOT_WORK_TASK'


class TestAcceptanceScanEvidence:
    def _service(self, **kwargs):
        return WorkExecutionService(_acceptance_setup(**kwargs)[1])

    def test_设备码匹配(self):
        out = self._service().assert_scan_evidence(ACCEPTANCE_TASK_ID, {
            'scan_evidence': {'equipment_code': 'eq-0007'}})
        assert out['equipment_code'] == 'EQ-0007'

    def test_设备码不符(self):
        with pytest.raises(InventoryError) as exc:
            self._service().assert_scan_evidence(ACCEPTANCE_TASK_ID, {
                'scan_evidence': {'equipment_code': 'EQ-9999'}})
        assert exc.value.code == 'TASK_SCAN_EQUIPMENT_MISMATCH'

    def test_缺少设备码(self):
        with pytest.raises(InventoryError) as exc:
            self._service().assert_scan_evidence(ACCEPTANCE_TASK_ID, {
                'scan_evidence': {}})
        assert exc.value.code == 'TASK_SCAN_EVIDENCE_INCOMPLETE'

    def test_未知来源单据fail_closed(self):
        service = self._service(doc_ref_type='delivery', doc_ref_id=1)
        with pytest.raises(InventoryError) as exc:
            service.assert_scan_evidence(ACCEPTANCE_TASK_ID, {
                'scan_evidence': {'equipment_code': 'EQ-0007'}})
        assert exc.value.code == 'TASK_SCAN_CONTEXT_UNSUPPORTED'


# ----------------------------------------------------------------------
# P2-2：服务作业投影（service_default / 完成备注 / 无扫码校验项）
# ----------------------------------------------------------------------
def _service_setup(task_id=SERVICE_TASK_ID,
                   doc_ref_type='work_order_operation',
                   doc_ref_id=WORK_OPERATION_ID):
    conn = build_d_series_db()
    add_service_equipment(conn)
    add_service_task(conn, task_id, doc_ref_type=doc_ref_type,
                     doc_ref_id=doc_ref_id)
    set_task_assignee(conn, task_id, 'tester')
    set_profile_mobile(conn, 'service_visit', True, 'service_default', False)
    conn.commit()
    return conn, MemDS(conn)


class TestServiceWorkDetail:
    def test_投影工单工序事实与完成契约(self):
        _, ds = _service_setup()
        payload, code = work_detail(SERVICE_TASK_ID, user=ADMIN,
                                    data_source=ds)
        assert code == 200, payload
        data = payload['data']
        work = data['work']
        assert work['doc']['work_order_no'] == 'WO-D'
        assert work['doc']['operation_name'] == '组装'
        assert work['doc']['planned_duration_minutes'] == 90
        assert work['location'] == {'id': LOCATION_ID, 'code': 'LOC7'}
        assert work['qty_planned'] is None
        assert work['qty_confirmed'] == 0.0
        assert work['result_entry'] == {
            'kind': 'completion',
            'note_field': 'note',
            'evidence': {
                'photo': {'min': 0, 'max': 6},
                'signature': {'required': True},
            },
        }
        assert data['scan_targets'] == {}

    def test_执行配置为service_default且离线关闭(self):
        _, ds = _service_setup()
        payload, _ = work_detail(SERVICE_TASK_ID, user=ADMIN, data_source=ds)
        assert payload['data']['execution'] == {
            'mobile_enabled': True,
            'mobile_profile': 'service_default',
            'offline_allowed': False,
            'offline_ttl_minutes': 4320,
        }

    def test_来源非工单工序fail_closed(self):
        _, ds = _service_setup(doc_ref_type='delivery', doc_ref_id=1)
        payload, code = work_detail(SERVICE_TASK_ID, user=ADMIN,
                                    data_source=ds)
        assert code == 409
        assert payload['error_code'] == 'TASK_NOT_WORK_TASK'

    def test_工序缺失fail_closed(self):
        _, ds = _service_setup(doc_ref_id=999999)
        payload, code = work_detail(SERVICE_TASK_ID, user=ADMIN,
                                    data_source=ds)
        assert code == 409
        assert payload['error_code'] == 'TASK_NOT_WORK_TASK'


class TestServiceScanEvidence:
    def test_无扫码项时显式证据被丢弃(self):
        _, ds = _service_setup()
        out = WorkExecutionService(ds).assert_scan_evidence(
            SERVICE_TASK_ID, {
                'scan_evidence': {'location_code': 'LOC7',
                                  'item_code': 'ITEM900'}})
        assert out == {}

    def test_生产工序共用来源不影子通过(self):
        conn = build_d_series_db()
        add_production_task(conn)
        set_task_doc_ref(conn, 'work_order_operation', WORK_OPERATION_ID,
                         task_id=PROD_TASK_ID)
        with pytest.raises(InventoryError) as exc:
            WorkExecutionService(MemDS(conn)).assert_scan_evidence(
                PROD_TASK_ID, {'scan_evidence': {'location_code': 'LOC7'}})
        assert exc.value.code == 'TASK_SCAN_CONTEXT_UNSUPPORTED'


# ----------------------------------------------------------------------
# S5：scan_targets 词表守卫（投影下发的扫码目标必须可被已注册校验器消费）
# ----------------------------------------------------------------------
#: 容器在投影里沿用 UI 键 handling_unit，库存校验器注册名为 hu。
SCAN_TARGET_ALIASES = {'handling_unit': 'hu'}


class TestScanTargetsVocabulary:
    """`scan_targets` 只允许出现 SCAN_VALIDATORS 已注册的校验项。"""

    @staticmethod
    def _validator_keys(scan_targets):
        return {SCAN_TARGET_ALIASES.get(key, key) for key in scan_targets}

    def test_四类投影的词表守卫(self):
        from meta.services.work_execution_service import SCAN_VALIDATORS
        registered = set(SCAN_VALIDATORS)
        cases = (
            ('wms_pick', TASK_ID, _setup()[1]),
            ('wms_count', COUNT_TASK_ID, _count_setup()[1]),
            ('acceptance', ACCEPTANCE_TASK_ID, _acceptance_setup()[1]),
            ('service', SERVICE_TASK_ID, _service_setup()[1]),
        )
        for label, task_id, ds in cases:
            payload, code = work_detail(task_id, user=ADMIN, data_source=ds)
            assert code == 200, (label, payload)
            keys = self._validator_keys(payload['data']['scan_targets'])
            assert keys <= registered, (label, keys - registered)
